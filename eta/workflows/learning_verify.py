"""ETA CPU workflow for deterministic learning verification / lesson protocol routes."""
from __future__ import annotations

from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_LEARNING_VERIFY_CPU = "zivo.learning.verify_cpu"
VERIFY_PATHS = frozenset({
    "/api/learning/verify_audit",
    "/api/learning/verify_check",
    "/api/learning/lesson",
})


def handle_learning_verify_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    import feature_learning_chat
    from eta.workflows.llm_tasks import EtaHandlerProxy

    path = str((payload or {}).get("path") or "").strip()
    if path not in VERIFY_PATHS:
        raise ValueError("Unsupported learning verification route: " + path)
    proxy = EtaHandlerProxy(path=path)
    feature_learning_chat.handle_post_json(proxy, path, (payload or {}).get("data"))
    return {
        "ok": 200 <= int(proxy.status) < 300,
        "status": int(proxy.status),
        "response": proxy.body,
        "headers": dict(proxy.extra_headers or {}),
    }


def submit_learning_verify_job(
    *,
    path: str,
    data: Any,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    clean_path = str(path or "").strip()
    if clean_path not in VERIFY_PATHS:
        raise ValueError("Unsupported learning verification route: " + clean_path)
    return submit_job(
        name=NODE_LEARNING_VERIFY_CPU,
        payload={"path": clean_path, "data": data if isinstance(data, dict) else data},
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.cpu,
        priority=priority,
        max_attempts=1,
    )
