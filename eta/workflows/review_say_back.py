"""ETA IO workflow executing Learning Ledger say-it-back grading on eta-io."""
from __future__ import annotations

from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_REVIEW_SAY_BACK = "zivo.review.say_back"


def handle_review_say_back_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import ledger_db

    data = payload if isinstance(payload, dict) else {}
    try:
        out = ledger_db.attempt_say_back(
            data.get("item_id"),
            data.get("text"),
            confidence=data.get("confidence"),
            elapsed_ms=data.get("elapsed_ms", 0),
            op_id=data.get("op_id"),
        )
    except ValueError as exc:
        return {"ok": False, "status": 400, "error": str(exc)[:300]}
    except LookupError as exc:
        return {"ok": False, "status": 404, "error": str(exc)[:300]}
    except ledger_db.LedgerConflict as exc:
        return {"ok": False, "status": 409, "error": str(exc)[:300]}
    except Exception as exc:
        import traceback

        traceback.print_exc()
        return {"ok": False, "status": 503, "error": "Review ledger unavailable right now", "detail": str(exc)[:300]}
    if out is None:
        return {"ok": False, "status": 404, "error": "review item not found"}
    return {"ok": True, "status": 200, "result": out}


def submit_say_back_job(
    *,
    item_id: Any,
    text: Any,
    confidence: Any = None,
    elapsed_ms: Any = 0,
    op_id: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401  (register handlers on web/API pods)

    clean_op = str(op_id or "").strip()
    dedupe_key = f"sayback:{clean_op}" if clean_op else None
    return submit_job(
        name=NODE_REVIEW_SAY_BACK,
        payload={
            "item_id": item_id,
            "text": text,
            "confidence": confidence,
            "elapsed_ms": elapsed_ms,
            "op_id": op_id,
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
        dedupe_key=dedupe_key,
    )
