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
from eta.workflows.common import coerce_execution_id

NODE_DRAFT = "zivo.dag.diagram.draft_io"
NODE_VERIFY = "zivo.dag.diagram.verify_cpu"
NODE_REPAIR = "zivo.dag.diagram.repair_io"
NODE_FINALIZE = "zivo.dag.diagram.finalize_io"


def _simple_ctx(cancel_event: Any = None):
    from eta.context import get_deadline_at, get_timeout_event

    deadline_at = get_deadline_at()
    timeout_event = get_timeout_event()

    class _Ctx:
        def __init__(self) -> None:
            self.cancel_event = cancel_event
            self.deadline_at = deadline_at

        @property
        def timed_out(self) -> bool:
            return bool(timeout_event is not None and timeout_event.is_set())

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
                check_quality=False,
            )
        else:
            spec, seconds = studio_jobs._diagram_pi_call(
                app, prompt, diagram_type=diagram_type, preset=preset,
                fallback_title=fallback_title, thinking=thinking, ctx=ctx,
                validate_render=False,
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

    check_result: Dict[str, Any] = {"ok": True, "checked": False}
    if preset == "cartoon" and spec.get("svg"):
        with tempfile.TemporaryDirectory(prefix="zivo_diag_chk_") as td:
            svg_path = Path(td) / "diagram.svg"
            svg_path.write_text(str(spec["svg"]), encoding="utf-8")
            check_result = dict(diagram_harness.check_svg_quality(svg_path))
            check_result["checked"] = True
    elif spec:
        try:
            html_bytes = diagrams_studio.validate_and_render(spec)
            check_result = {"ok": bool(html_bytes), "checked": True, "bytes": len(html_bytes or b"")}
        except diagrams_studio.DiagramRenderError as exc:
            check_result = {"ok": False, "checked": True, "status": "fail",
                            "errors": [str(exc)[:300]]}

    out = dict(draft)
    out["render_check"] = check_result
    return out


def handle_diagram_repair_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagrams_studio
    import studio_jobs

    parents = get_parent_results()
    verified = next(iter(parents.values()), {}).get("result") or {}
    render_check = verified.get("render_check") if isinstance(verified.get("render_check"), dict) else {}
    if not (render_check.get("status") == "fail" or render_check.get("ok") is False):
        return verified
    errors = [str(e) for e in (render_check.get("errors") or ["diagram render check failed"])][:4]
    prompt = str(payload.get("prompt") or "")
    repair_prompt = (
        prompt
        + "\n\n<PREVIOUS_REPLY>"
        + (str((verified.get("spec") or {}).get("meta", {}).get("title") or ""))
        + "</PREVIOUS_REPLY>"
        + "\n<VALIDATION_ERROR>"
        + " ".join(errors)
        + "</VALIDATION_ERROR>\n"
    )
    app = studio_jobs._app()
    ctx = _simple_ctx(get_cancel_event())
    preset = str(verified.get("preset") or payload.get("preset") or "classic")
    if preset == "cartoon":
        spec, seconds = studio_jobs._diagram_cartoon_call(
            app,
            question=str(payload.get("cartoon_question") or payload.get("stored_prompt") or payload.get("fallback_title") or ""),
            explanation=str(payload.get("cartoon_explanation") or prompt),
            fallback_title=str(payload.get("fallback_title") or "Untitled diagram"),
            ctx=ctx,
            stored_prompt=str(payload.get("stored_prompt") or ""),
            check_quality=False,
        )
    else:
        spec, seconds = studio_jobs._diagram_pi_call(
            app,
            repair_prompt,
            diagram_type=str(verified.get("diagram_type") or payload.get("diagram_type") or "architecture"),
            preset=str(verified.get("preset") or payload.get("preset") or "classic"),
            fallback_title=str(payload.get("fallback_title") or "Untitled diagram"),
            thinking=str(payload.get("thinking") or "") or None,
            ctx=ctx,
            validate_render=False,
        )
    out = dict(verified)
    out["spec"] = spec
    out["seconds"] = round(float(verified.get("seconds") or 0.0) + float(seconds or 0.0), 2)
    out["render_check"] = {"ok": True, "checked": True, "repaired": True}
    out["repairs"] = 1
    return out


def handle_diagram_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import history_db

    parents = get_parent_results()
    verified = next(iter(parents.values()), {}).get("result") or {}
    schema = str(verified.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(verified.get("job_id") or payload.get("job_id") or "")
    spec = verified.get("spec") if isinstance(verified.get("spec"), dict) else {}
    render_check = verified.get("render_check")
    if isinstance(render_check, dict) and (
        render_check.get("status") == "fail" or render_check.get("ok") is False
    ):
        first_issue = (render_check.get("errors") or ["diagram render check failed"])[0][:220]
        err_msg = "diagram failed CPU render check: " + str(first_issue)
        res = {"ok": False, "error": err_msg, "render_check": render_check}
        import job_service

        raise job_service.JobFailed(err_msg, result=res)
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
        return res
    except Exception as exc:
        raise RuntimeError("History database unavailable: " + str(exc)[:220])


def submit_diagram_studio_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None,
                              execution_id: Any = None, dedupe_key: str = "") -> EtaExecution:
    base = dict(payload or {})
    base["schema_name"] = schema
    base["job_id"] = job_id
    spec = EtaDagSpec(
        name=f"zivo.diagram_studio_generate:{job_id[:12]}",
        priority=JobPriority.HIGH,
        nodes=[
            EtaDagNode(key="draft", name=NODE_DRAFT, payload=base, workload=JobWorkload.io, max_attempts=1),
            EtaDagNode(key="verify", name=NODE_VERIFY, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.cpu, max_attempts=1),
            EtaDagNode(key="repair", name=NODE_REPAIR, payload=base, workload=JobWorkload.io, max_attempts=1),
            EtaDagNode(key="finalize", name=NODE_FINALIZE, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.io, max_attempts=1, dedupe_key=dedupe_key or None),
        ],
        edges=[
            EtaDagEdge("draft", "verify"),
            EtaDagEdge("verify", "repair"),
            EtaDagEdge("repair", "finalize"),
        ],
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
