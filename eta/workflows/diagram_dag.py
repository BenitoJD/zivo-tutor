"""Native ETA DAG for Diagrams Studio: draft (IO) -> render check (CPU) -> save/finalize (IO).

Keeps headless Chromium strictly inside the memory-capped ``zivo-worker-cpu``
pool while cloud LLM drafting and DB persistence run on ``zivo-worker-io``.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict

from eta.context import get_cancel_event, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import finish_legacy_job, mark_legacy_running, update_legacy_progress

NODE_DRAFT = "zivo.dag.diagram.draft_io"
NODE_VERIFY = "zivo.dag.diagram.verify_cpu"
NODE_FINALIZE = "zivo.dag.diagram.finalize_io"


def _simple_ctx(cancel_event: Any = None):
    class _Ctx:
        def __init__(self) -> None:
            self.cancel_event = cancel_event
            self.deadline_at = None

    return _Ctx()


def handle_diagram_draft_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import studio_jobs

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    preset = str(payload.get("preset") or "classic")
    diagram_type = str(payload.get("diagram_type") or "architecture")
    prompt = str(payload.get("prompt") or "")
    stored_prompt = str(payload.get("stored_prompt") or "")
    fallback_title = str(payload.get("fallback_title") or "Untitled diagram")
    thinking = str(payload.get("thinking") or "") or None

    mark_legacy_running(schema, job_id)
    update_legacy_progress(schema, job_id, 20, stage="drafting")
    try:
        app = studio_jobs._app()
        ctx = _simple_ctx(get_cancel_event())
        if preset == "cartoon":
            spec, seconds = studio_jobs._diagram_cartoon_call(
                app,
                question=str(payload.get("cartoon_question") or stored_prompt or fallback_title),
                explanation=str(payload.get("cartoon_explanation") or prompt),
                fallback_title=fallback_title,
                ctx=ctx,
                stored_prompt=stored_prompt,
            )
        else:
            spec, seconds = studio_jobs._diagram_pi_call(
                app, prompt, diagram_type=diagram_type, preset=preset,
                fallback_title=fallback_title, thinking=thinking, ctx=ctx,
            )
        return {
            "ok": True,
            "schema_name": schema,
            "job_id": job_id,
            "preset": preset,
            "diagram_type": diagram_type,
            "stored_prompt": stored_prompt,
            "source_kind": str(payload.get("source_kind") or "prompt"),
            "source_label": str(payload.get("source_label") or ""),
            "source_ref": str(payload.get("source_ref") or ""),
            "document_id": payload.get("document_id") or None,
            "spec": spec,
            "seconds": round(float(seconds or 0.0), 2),
        }
    except Exception as exc:
        finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
        raise


def handle_diagram_verify_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagram_harness
    import diagrams_studio

    parents = get_parent_results()
    draft = next(iter(parents.values()), {}).get("result") or {}
    schema = str(draft.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(draft.get("job_id") or payload.get("job_id") or "")
    preset = str(draft.get("preset") or "classic")
    spec = draft.get("spec") if isinstance(draft.get("spec"), dict) else {}
    update_legacy_progress(schema, job_id, 70, stage="checking_render")

    check_result: Dict[str, Any] = {"ok": True, "checked": False}
    if preset == "cartoon" and spec.get("svg"):
        with tempfile.TemporaryDirectory(prefix="zivo_diag_chk_") as td:
            svg_path = Path(td) / "diagram.svg"
            svg_path.write_text(str(spec["svg"]), encoding="utf-8")
            check_result = dict(diagram_harness.check_svg_quality(svg_path))
            check_result["checked"] = True
    elif spec:
        html_bytes = diagrams_studio.render_diagram_html(spec)
        check_result = {"ok": bool(html_bytes), "checked": True, "bytes": len(html_bytes or b"")}

    out = dict(draft)
    out["render_check"] = check_result
    return out


def handle_diagram_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import history_db

    parents = get_parent_results()
    verified = next(iter(parents.values()), {}).get("result") or {}
    schema = str(verified.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(verified.get("job_id") or payload.get("job_id") or "")
    spec = verified.get("spec") if isinstance(verified.get("spec"), dict) else {}
    try:
        diagram = history_db.save_diagram(
            title=spec["meta"]["title"],
            diagram_type=str(verified.get("diagram_type") or "architecture"),
            preset=str(verified.get("preset") or "classic"),
            prompt=str(verified.get("stored_prompt") or ""),
            source_kind=str(verified.get("source_kind") or "prompt"),
            source_label=str(verified.get("source_label") or ""),
            source_ref=str(verified.get("source_ref") or ""),
            spec=spec,
        )
        doc_id = verified.get("document_id")
        if doc_id:
            try:
                history_db.touch_documents([doc_id])
            except Exception:
                pass
        res = {
            "ok": True,
            "diagram": diagram,
            "seconds": verified.get("seconds", 0.0),
            "render_check": verified.get("render_check"),
        }
        finish_legacy_job(schema, job_id, "ready", result=res)
        return res
    except Exception as exc:
        finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
        raise


def submit_diagram_studio_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None) -> EtaExecution:
    base = dict(payload or {})
    base["schema_name"] = schema
    base["job_id"] = job_id
    spec = EtaDagSpec(
        name=f"diagram_studio:{job_id[:12]}",
        priority=JobPriority.HIGH,
        nodes=[
            EtaDagNode(key="draft", name=NODE_DRAFT, payload=base, workload=JobWorkload.io, max_attempts=2),
            EtaDagNode(key="verify", name=NODE_VERIFY, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.cpu, max_attempts=2),
            EtaDagNode(key="finalize", name=NODE_FINALIZE, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.io, max_attempts=2),
        ],
        edges=[
            EtaDagEdge("draft", "verify"),
            EtaDagEdge("verify", "finalize"),
        ],
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema)
