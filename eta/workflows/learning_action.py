"""ETA IO workflow executing learning-chat actions (including Pi coach calls)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_LEARNING_ACTION = "zivo.learning.action"


def handle_learning_action_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run one learning-chat action inside eta-io via the in-memory HTTP proxy."""
    import feature_learning_chat
    from eta.workflows.llm_tasks import EtaHandlerProxy

    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    proxy = EtaHandlerProxy(path="/api/learning/action", user=user)
    feature_learning_chat.execute_action(proxy, params)
    return {
        "ok": 200 <= proxy.status < 300,
        "status": proxy.status,
        "response": proxy.body,
    }


def submit_learning_action_job(
    *,
    params: Dict[str, Any],
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    return submit_job(
        name=NODE_LEARNING_ACTION,
        payload={
            "params": dict(params),
            "user": dict(user) if isinstance(user, dict) else None,
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
    )
