"""Shared helpers for native multi-step ETA DAG workflows."""
from __future__ import annotations

import uuid
from typing import Any, Optional


def coerce_execution_id(job_id: Any = None, execution_id: Any = None) -> Optional[uuid.UUID]:
    raw = execution_id if execution_id is not None else job_id
    if raw is None:
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw).strip())
    except (TypeError, ValueError, AttributeError):
        return None


def is_terminal_attempt() -> bool:
    """Return True when the active ETA job has exhausted ``max_attempts``."""
    try:
        from eta.context import get_current_job_id
        from eta.db import eta_connect

        jid = get_current_job_id()
        if jid is None:
            return True
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM public.eta_jobs WHERE id = %s",
                (jid,),
            ).fetchone()
        if not row:
            return True
        return int(row.get("attempts") or 0) >= int(row.get("max_attempts") or 1)
    except Exception:
        return True
