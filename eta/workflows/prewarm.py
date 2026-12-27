"""ETA IO workflow that pre-warms a tutor Pi worker session on the IO pool."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_PREWARM = "zivo.tutor.prewarm"
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")


def handle_prewarm_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Spawn or refresh the warm Pi worker for one tenant chat session."""
    import tutor_app  # noqa: F401  (registers the per-schema LLM prefs loader)
    import tutor_harness

    sid = str(payload.get("session_id") or "").strip()
    if not _SID_RE.fullmatch(sid):
        raise ValueError("session_id must be 4 to 80 letters, digits, hyphens or underscores")
    warm = bool(tutor_harness.prewarm_tutor_session(sid))
    return {"ok": True, "session_id": sid, "warm": warm}


def submit_prewarm_job(
    *,
    session_id: Any,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    sid = str(session_id or "").strip()
    if not _SID_RE.fullmatch(sid):
        raise ValueError("session_id must be 4 to 80 letters, digits, hyphens or underscores")
    return submit_job(
        name=NODE_PREWARM,
        payload={"session_id": sid},
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
    )
