"""ETA CPU workflow for MCQ analyze content-map computation."""
from __future__ import annotations

from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_MCQ_ANALYZE_CPU = "zivo.mcq.analyze_cpu"


def handle_mcq_analyze_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    import feature_mcq

    data = payload.get("data") if isinstance(payload, dict) else None
    try:
        result = feature_mcq._analyze(data)
    except feature_mcq.ApiError as exc:
        return {
            "ok": False,
            "status": int(exc.status),
            "code": str(exc.code or "invalid_request"),
            "error": str(exc.message or "Invalid request")[:300],
            "extra": dict(exc.extra or {}),
            "headers": dict(exc.headers or {}),
        }
    except Exception as exc:
        import traceback

        traceback.print_exc()
        return {
            "ok": False,
            "status": 503,
            "code": "unavailable",
            "error": "MCQ Studio is unavailable right now.",
            "detail": str(exc)[:300],
        }
    return {"ok": True, "status": 200, "result": result}


def submit_mcq_analyze_job(
    *,
    data: Dict[str, Any],
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    return submit_job(
        name=NODE_MCQ_ANALYZE_CPU,
        payload={"data": dict(data or {})},
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.cpu,
        priority=priority,
        max_attempts=1,
    )
