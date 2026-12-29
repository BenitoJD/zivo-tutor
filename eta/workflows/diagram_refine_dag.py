"""Native ETA DAG for Diagrams Studio refine: draft (IO) -> render check (CPU) -> save (IO).

Reuses ``zivo.dag.diagram.verify_cpu`` so headless Chromium verification stays
strictly inside ``zivo-worker-cpu`` while cloud LLM refinement and DB writes run
on ``zivo-worker-io``.
"""
from __future__ import annotations

from typing import Any, Dict

from eta.context import get_cancel_event, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import coerce_execution_id
from eta.workflows.diagram_dag import NODE_VERIFY, _simple_ctx

NODE_DRAFT = "zivo.dag.diagram_refine.draft_io"
NODE_FINALIZE = "zivo.dag.diagram_refine.finalize_io"


def handle_diagram_refine_draft_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagrams_studio
    import history_db
    import studio_jobs

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    diagram_id = payload.get("diagram_id")
    instruction = str(payload.get("instruction") or "")
    prompt = str(payload.get("prompt") or "")
    diagram_type = str(payload.get("diagram_type") or "architecture")
    preset = str(payload.get("preset") or "classic")
    fallback_title = str(payload.get("fallback_title") or "Untitled diagram")
    thinking = str(payload.get("thinking") or "") or None

    try:
        existing = history_db.get_diagram(diagram_id)
        if not existing:
            raise RuntimeError("diagram not found")
        app = studio_jobs._app()
        ctx = _simple_ctx(get_cancel_event())
        is_cartoon_existing = diagrams_studio.is_cartoon_diagram(existing) or preset == "cartoon"
        if is_cartoon_existing:
            existing_spec = existing.get("spec") if isinstance(existing.get("spec"), dict) else {}
            prev_svg = str(existing_spec.get("svg") or "")
            original_prompt = str(
                payload.get("original_prompt")
                or existing_spec.get("prompt")
                or existing.get("prompt")
                or ""
            )
            c_question = str(payload.get("cartoon_question") or instruction or "Refine this cartoon explainer")
            c_explanation = str(
                payload.get("cartoon_explanation")
                or (
                    "Revise the previous cartoon explainer illustration for the learner refinement request. "
                    "Keep its good idea, accurate facts and friendly characters, and change only what the learner asks for."
                )
            )
            spec, seconds = studio_jobs._diagram_cartoon_call(
                app,
                question=c_question,
                explanation=c_explanation,
                fallback_title=fallback_title,
                ctx=ctx,
                stored_prompt=original_prompt or instruction,
                instruction=instruction,
                rough_svg=prev_svg or None,
                check_quality=False,
            )
            preset_out = "cartoon"
        else:
            spec, seconds = studio_jobs._diagram_pi_call(
                app,
                prompt,
                diagram_type=diagram_type,
                preset=preset,
                fallback_title=fallback_title,
                thinking=thinking,
                ctx=ctx,
                validate_render=False,
            )
            preset_out = existing.get("preset") or "classic"
        return {
            "ok": True,
            "schema_name": schema,
            "job_id": job_id,
            "diagram_id": diagram_id,
            "instruction": instruction,
            "preset": preset_out,
            "diagram_type": diagram_type,
            "spec": spec,
            "seconds": round(float(seconds or 0.0), 2),
        }
    except Exception as exc:
        raise


def handle_diagram_refine_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import history_db

    parents = get_parent_results()
    verified = next(iter(parents.values()), {}).get("result") or {}
    schema = str(verified.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(verified.get("job_id") or payload.get("job_id") or "")
    diagram_id = verified.get("diagram_id")
    spec = verified.get("spec") if isinstance(verified.get("spec"), dict) else {}
    preset_out = str(verified.get("preset") or "classic")
    instruction = str(verified.get("instruction") or "")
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
        updated = history_db.update_diagram(
            diagram_id,
            title=spec["meta"]["title"],
            preset=preset_out,
            prompt=instruction,
            spec=spec,
        )
        if not updated:
            raise RuntimeError("diagram not found")
        res = {
            "ok": True,
            "diagram": updated,
            "seconds": verified.get("seconds", 0.0),
            "render_check": verified.get("render_check"),
        }
        return res
    except Exception as exc:
        raise RuntimeError("History database unavailable: " + str(exc)[:220])


def submit_diagram_refine_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None,
                             execution_id: Any = None, dedupe_key: str = "") -> EtaExecution:
    base = dict(payload or {})
    base["schema_name"] = schema
    base["job_id"] = job_id
    spec = EtaDagSpec(
        name=f"zivo.diagram_studio_refine:{job_id[:12]}",
        priority=JobPriority.HIGH,
        nodes=[
            EtaDagNode(key="draft", name=NODE_DRAFT, payload=base, workload=JobWorkload.io, max_attempts=1),
            EtaDagNode(
                key="verify",
                name=NODE_VERIFY,
                payload={"schema_name": schema, "job_id": job_id},
                workload=JobWorkload.cpu,
                max_attempts=2,
            ),
            EtaDagNode(
                key="finalize",
                name=NODE_FINALIZE,
                payload={"schema_name": schema, "job_id": job_id},
                workload=JobWorkload.io,
                max_attempts=2,
                dedupe_key=dedupe_key or None,
            ),
        ],
        edges=[
            EtaDagEdge("draft", "verify"),
            EtaDagEdge("verify", "finalize"),
        ],
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
