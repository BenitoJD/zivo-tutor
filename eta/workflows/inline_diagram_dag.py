"""Native 5-node ETA DAG for inline chat diagrams (pure IO/CPU separation).

Pipeline:
    draft (IO) -> verify (CPU) -> repair_draft (IO) -> repair_verify (CPU) -> finalize (IO)

- Cloud Pi SVG generation and repair run strictly on ``zivo-worker-io`` with
  no browser/checker access; they only author the SVG/spec.
- Headless Chromium ``check_svg_quality`` runs strictly on ``zivo-worker-cpu``.
- When the first draft passes verification (or hits cache / is cancelled),
  ``repair_draft`` and ``repair_verify`` pass through immediately with zero work.
"""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

from eta.context import get_cancel_event, get_deadline_at, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import coerce_execution_id

NODE_DRAFT = "zivo.dag.inline_diagram.draft_io"
NODE_VERIFY = "zivo.dag.inline_diagram.verify_cpu"
NODE_REPAIR_DRAFT = "zivo.dag.inline_diagram.repair_draft_io"
NODE_REPAIR_VERIFY = "zivo.dag.inline_diagram.repair_verify_cpu"
NODE_FINALIZE = "zivo.dag.inline_diagram.finalize_io"


def _parent_result() -> Dict[str, Any]:
    parents = get_parent_results()
    if not parents:
        return {}
    first = next(iter(parents.values()), {})
    val = first.get("result")
    return dict(val) if isinstance(val, dict) else {}


def _run_draft_pass(
    *,
    question: str,
    explanation: str,
    quiz: Optional[Dict[str, Any]],
    rough_svg: Optional[str],
    raw_reply: Optional[str],
    recovery: bool,
    style: str,
    instruction: Optional[str],
    cancel_event: Any,
    previous_svg: Optional[str] = None,
    quality: Optional[Dict[str, Any]] = None,
    round_no: int = 0,
    max_rounds: int = 1,
) -> Dict[str, Any]:
    import diagram_harness

    remaining_timeout = diagram_harness.DEFAULT_TIMEOUT
    deadline_at = get_deadline_at()
    if deadline_at is not None:
        try:
            remaining = max(1.0, float(deadline_at.timestamp()) - time.time())
        except Exception:
            remaining = None
        if remaining is not None:
            remaining_timeout = (
                min(remaining_timeout, remaining)
                if remaining_timeout and remaining_timeout > 0
                else remaining
            )

    with tempfile.TemporaryDirectory(prefix="zivo_diag_io_") as td:
        workdir = Path(td)
        diagram_harness._write_request(
            workdir,
            question,
            explanation,
            quiz,
            rough_svg,
            raw_reply,
            recovery=recovery,
            style=style,
            instruction=instruction,
        )
        if previous_svg and quality:
            (workdir / "previous.svg").write_text(previous_svg, encoding="utf-8")
            diagram_harness._append_quality_feedback(
                workdir, quality, round_no, max_rounds, allow_checker=False
            )
        run = diagram_harness._run_pi(
            workdir,
            timeout=remaining_timeout,
            cancel_event=cancel_event,
            style=style,
            allow_checker=False,
        )
        svg_path = diagram_harness._latest_svg_path(workdir)
        svg = svg_path.read_text(encoding="utf-8", errors="replace") if svg_path else ""
        return {
            "svg": svg,
            "run": {
                "cancelled": bool(run.get("cancelled")),
                "timed_out": bool(run.get("timed_out")),
                "returncode": run.get("returncode"),
                "elapsed": float(run.get("elapsed") or 0.0),
                "events": int(run.get("events") or 0),
                "usage": run.get("usage"),
                "cache": run.get("cache"),
                "error": str(run.get("error") or "")[:400],
            },
        }


def _verify_svg_cpu(svg: str) -> Dict[str, Any]:
    import diagram_harness
    from learning_blocks import strip_long_dashes, validate_diagram

    if not svg:
        return {"valid_svg": None, "err": "no diagram.svg written", "quality": None}
    cleaned = strip_long_dashes(svg)
    valid, err = validate_diagram(cleaned)
    if valid is None:
        return {"valid_svg": None, "err": err or "invalid diagram SVG", "quality": None}
    with tempfile.TemporaryDirectory(prefix="zivo_diag_cpu_") as td:
        svg_path = Path(td) / "diagram.svg"
        svg_path.write_text(valid, encoding="utf-8")
        quality = diagram_harness.check_svg_quality(svg_path)
    return {"valid_svg": valid, "err": None, "quality": quality}


def handle_inline_diagram_draft_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagram_harness
    from learning_blocks import strip_long_dashes, validate_diagram

    t0 = time.time()
    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    question = str(payload.get("question") or "")
    explanation = str(payload.get("explanation") or "")
    quiz = payload.get("quiz") if isinstance(payload.get("quiz"), dict) else None
    rough_svg = payload.get("rough_svg") if isinstance(payload.get("rough_svg"), str) else None
    raw_reply = payload.get("raw_reply") if isinstance(payload.get("raw_reply"), str) else None
    recovery = bool(payload.get("recovery"))
    style = diagram_harness.normalize_style(str(payload.get("style") or "clean"))
    instruction = payload.get("instruction") if isinstance(payload.get("instruction"), str) else None
    cancel_event = get_cancel_event()

    cache_key = diagram_harness.diagram_cache_key(
        question, explanation, quiz, rough_svg, raw_reply,
        recovery=recovery, style=style, instruction=instruction,
    )
    state: Dict[str, Any] = {
        "schema_name": schema,
        "job_id": job_id,
        "sid": str(payload.get("sid") or ""),
        "message_id": payload.get("message_id"),
        "rough_svg": rough_svg,
        "raw_reply": raw_reply,
        "question": question,
        "explanation": explanation,
        "quiz": quiz,
        "recovery": recovery,
        "style": style,
        "instruction": instruction,
        "cache_key": cache_key,
        "started_at": t0,
        "cached": False,
        "cancelled": False,
        "svg": "",
        "valid_svg": None,
        "err": None,
        "quality": None,
        "repairs": 0,
        "usage": None,
        "cache": None,
        "agent_sec": 0.0,
        "events": 0,
        "run": {},
    }

    cached_svg = diagram_harness._diagram_cache_get(cache_key)
    if cached_svg:
        cleaned = strip_long_dashes(cached_svg)
        valid_cached, _ = validate_diagram(cleaned)
        if valid_cached is not None:
            state["cached"] = True
            state["valid_svg"] = valid_cached
            state["svg"] = valid_cached
            return state

    if cancel_event is not None and cancel_event.is_set():
        state["cancelled"] = True
        state["err"] = "cancelled"
        return state

    if not diagram_harness.pi_available(style):
        state["err"] = "Pi harness unavailable (binary, skill, prompt, or auth missing)"
        return state

    draft = _run_draft_pass(
        question=question,
        explanation=explanation,
        quiz=quiz,
        rough_svg=rough_svg,
        raw_reply=raw_reply,
        recovery=recovery,
        style=style,
        instruction=instruction,
        cancel_event=cancel_event,
    )
    run = draft["run"]
    state["svg"] = draft["svg"]
    state["run"] = run
    state["cancelled"] = bool(run.get("cancelled")) or bool(cancel_event is not None and cancel_event.is_set())
    state["usage"] = run.get("usage")
    state["cache"] = run.get("cache")
    state["agent_sec"] = float(run.get("elapsed") or 0.0)
    state["events"] = int(run.get("events") or 0)
    if run.get("timed_out"):
        state["err"] = "Pi diagram agent timed out"
    elif run.get("error"):
        state["err"] = run.get("error")
    return state


def handle_inline_diagram_verify_cpu(_payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _parent_result()
    if state.get("cached") or state.get("cancelled") or (not state.get("svg") and state.get("err")):
        return state
    ver = _verify_svg_cpu(str(state.get("svg") or ""))
    state["valid_svg"] = ver["valid_svg"]
    state["err"] = ver["err"] or state.get("err")
    state["quality"] = ver["quality"]
    return state


def handle_inline_diagram_repair_draft_io(_payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagram_harness

    state = _parent_result()
    state["did_repair"] = False
    quality = state.get("quality") if isinstance(state.get("quality"), dict) else None
    max_repairs = diagram_harness.diagram_repair_rounds()
    if (
        state.get("cached")
        or state.get("cancelled")
        or state.get("valid_svg") is None
        or not quality
        or quality.get("status") != "fail"
        or max_repairs < 1
    ):
        return state

    cancel_event = get_cancel_event()
    if cancel_event is not None and cancel_event.is_set():
        state["cancelled"] = True
        state["err"] = "cancelled"
        return state

    draft = _run_draft_pass(
        question=str(state.get("question") or ""),
        explanation=str(state.get("explanation") or ""),
        quiz=state.get("quiz") if isinstance(state.get("quiz"), dict) else None,
        rough_svg=state.get("rough_svg"),
        raw_reply=state.get("raw_reply"),
        recovery=bool(state.get("recovery")),
        style=str(state.get("style") or "clean"),
        instruction=state.get("instruction"),
        cancel_event=cancel_event,
        previous_svg=str(state.get("valid_svg") or ""),
        quality=quality,
        round_no=1,
        max_rounds=max_repairs,
    )
    run = draft["run"]
    state["did_repair"] = True
    state["repairs"] = 1
    state["svg"] = draft["svg"]
    state["run"] = run
    state["cancelled"] = bool(run.get("cancelled")) or bool(cancel_event is not None and cancel_event.is_set())
    state["usage"] = diagram_harness._sum_raw_usage(state.get("usage"), run.get("usage"))
    state["agent_sec"] = round(float(state.get("agent_sec") or 0.0) + float(run.get("elapsed") or 0.0), 2)
    state["events"] = int(state.get("events") or 0) + int(run.get("events") or 0)
    if run.get("timed_out"):
        state["err"] = "Pi diagram agent timed out"
    return state


def handle_inline_diagram_repair_verify_cpu(_payload: Dict[str, Any]) -> Dict[str, Any]:
    state = _parent_result()
    if not state.get("did_repair") or state.get("cancelled"):
        return state
    ver = _verify_svg_cpu(str(state.get("svg") or ""))
    state["valid_svg"] = ver["valid_svg"]
    state["err"] = ver["err"]
    state["quality"] = ver["quality"]
    return state


def handle_inline_diagram_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import diagram_harness
    import history_db

    state = _parent_result()
    schema = str(state.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(state.get("job_id") or payload.get("job_id") or "")
    rough_svg = state.get("rough_svg")
    raw_mid = state.get("message_id")
    try:
        mid = int(raw_mid) if raw_mid is not None and not isinstance(raw_mid, bool) else None
    except (TypeError, ValueError):
        mid = None
    elapsed = round(max(0.0, time.time() - float(state.get("started_at") or time.time())), 2)
    cancelled = bool(state.get("cancelled"))
    valid_svg = state.get("valid_svg")
    quality = state.get("quality") if isinstance(state.get("quality"), dict) else None
    repairs = int(state.get("repairs") or 0)

    def _emit_finished(status: str, engine: Optional[str]) -> None:
        try:
            import studio_jobs

            studio_jobs._app().emit_event(
                "diagram_finished",
                {
                    "job_id": job_id,
                    "status": status,
                    "engine": engine,
                    "elapsed": elapsed,
                    "message_id": mid,
                },
            )
        except Exception:
            pass

    if cancelled:
        if mid is not None:
            history_db.update_message_diagram(mid, rough_svg, ("llm" if rough_svg else None))
        _emit_finished("cancelled", ("llm" if rough_svg else None))
        res = {
            "ok": False, "cancelled": True, "diagram": rough_svg, "elapsed": elapsed,
            "engine": ("llm" if rough_svg else None),
            "usage": state.get("usage"), "cache": state.get("cache"),
        }
        import job_service

        raise job_service.JobFailed("diagram job cancelled", result=res)

    if valid_svg is not None and quality and quality.get("status") == "fail":
        first_issue = (quality.get("errors") or ["geometry check failed"])[0][:220]
        err_msg = f"diagram failed checker after {repairs} repair round(s): {first_issue}"
        if mid is not None:
            history_db.update_message_diagram(mid, rough_svg, ("llm" if rough_svg else None))
        _emit_finished("fallback", ("llm" if rough_svg else None))
        res = {
            "ok": False, "error": err_msg, "diagram": rough_svg, "elapsed": elapsed,
            "engine": ("llm" if rough_svg else None),
            "usage": state.get("usage"), "cache": state.get("cache"),
            "quality": quality, "repairs": repairs,
        }
        import job_service

        raise job_service.JobFailed(err_msg, result=res)

    if valid_svg is not None:
        if not state.get("cached"):
            try:
                diagram_harness._diagram_cache_put(str(state.get("cache_key") or ""), valid_svg)
            except Exception:
                pass
        if mid is not None:
            history_db.update_message_diagram(mid, valid_svg, "pi")
        sid = str(state.get("sid") or payload.get("sid") or "")
        if sid:
            try:
                import studio_jobs

                app = studio_jobs._app()
                note = ("The diagram in your previous reply was redrawn by the illustrator for display. "
                        "Here is the final SVG shown to the learner; keep follow-up explanations consistent with it:\n"
                        + valid_svg)
                persisted_meta = None
                try:
                    with app.SESS_LOCK:
                        sess = app.sessions.get(app._tkey(sid))
                        if sess is not None:
                            notes = list(sess.get("pending_notes") or []) if isinstance(sess.get("pending_notes"), list) else []
                            notes = (notes + [note])[-8:]
                            sess["pending_notes"] = notes
                            persisted_meta = {
                                "last_effort": sess.get("last_effort"),
                                "last_diagram_turn": sess.get("last_diagram_turn"),
                                "last_compaction": sess.get("last_compaction"),
                                "pending_notes": notes,
                                "turn": sess.get("turn"),
                                "persona": sess.get("persona") or "default",
                            }
                except Exception:
                    pass
                if persisted_meta is None:
                    existing = history_db.get_session_meta(sid)
                    if existing:
                        base = existing.get("metadata") if isinstance(existing.get("metadata"), dict) else {}
                        persisted_meta = dict(base)
                        notes = list(persisted_meta.get("pending_notes") or []) if isinstance(persisted_meta.get("pending_notes"), list) else []
                        persisted_meta["pending_notes"] = (notes + [note])[-8:]
                        persisted_meta.setdefault("persona", "default")
                if persisted_meta is not None:
                    history_db.update_session_meta(sid, persisted_meta)
            except Exception:
                pass
        _emit_finished("ready", "pi")
        res = {
            "ok": True,
            "svg": valid_svg,
            "diagram": valid_svg,
            "elapsed": elapsed,
            "cached": bool(state.get("cached")),
            "agent_sec": round(float(state.get("agent_sec") or 0.0), 2),
            "repairs": repairs,
            "quality": quality,
            "engine": "pi",
            "usage": state.get("usage"),
            "cache": state.get("cache"),
        }
        return res

    err_msg = str(state.get("err") or "no valid SVG produced")[:500]
    if mid is not None:
        history_db.update_message_diagram(mid, rough_svg, ("llm" if rough_svg else None))
    _emit_finished("fallback", ("llm" if rough_svg else None))
    res = {
        "ok": False, "error": err_msg, "diagram": rough_svg, "elapsed": elapsed,
        "engine": ("llm" if rough_svg else None),
        "usage": state.get("usage"), "cache": state.get("cache"),
    }
    import job_service

    raise job_service.JobFailed(err_msg, result=res)


def submit_inline_diagram_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None,
                              execution_id: Any = None, dedupe_key: str = "") -> EtaExecution:
    base = dict(payload or {})
    base["schema_name"] = schema
    base["job_id"] = job_id
    spec = EtaDagSpec(
        name=f"zivo.diagram:{job_id[:12]}",
        priority=JobPriority.HIGH,
        nodes=[
            EtaDagNode(key="draft", name=NODE_DRAFT, payload=base, workload=JobWorkload.io, max_attempts=1),
            EtaDagNode(key="verify", name=NODE_VERIFY, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.cpu, max_attempts=1),
            EtaDagNode(key="repair_draft", name=NODE_REPAIR_DRAFT, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.io, max_attempts=1),
            EtaDagNode(key="repair_verify", name=NODE_REPAIR_VERIFY, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.cpu, max_attempts=1),
            EtaDagNode(key="finalize", name=NODE_FINALIZE, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.io, max_attempts=1, dedupe_key=dedupe_key or None),
        ],
        edges=[
            EtaDagEdge("draft", "verify"),
            EtaDagEdge("verify", "repair_draft"),
            EtaDagEdge("repair_draft", "repair_verify"),
            EtaDagEdge("repair_verify", "finalize"),
        ],
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
