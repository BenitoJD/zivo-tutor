"""Execution context variables for running ETA handlers."""
from __future__ import annotations

import threading
import uuid
from contextvars import ContextVar, Token
from typing import Any, Dict, Optional

from eta.db import eta_session

_CurrentJobId: ContextVar[Optional[uuid.UUID]] = ContextVar("eta_current_job_id", default=None)
_CurrentLeaseId: ContextVar[Optional[uuid.UUID]] = ContextVar("eta_current_lease_id", default=None)
_CurrentSchema: ContextVar[str] = ContextVar("eta_current_schema", default="public")
_CurrentCancelEvent: ContextVar[Optional[threading.Event]] = ContextVar("eta_current_cancel_event", default=None)


def coerce_uuid(value: str | uuid.UUID) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def set_job_context(
    *,
    job_id: Optional[str | uuid.UUID],
    lease_id: Optional[str | uuid.UUID] = None,
    schema_name: str = "public",
    cancel_event: Optional[threading.Event] = None,
) -> tuple[Token, Token, Token, Token]:
    t_job = _CurrentJobId.set(coerce_uuid(job_id) if job_id is not None else None)
    t_lease = _CurrentLeaseId.set(coerce_uuid(lease_id) if lease_id is not None else None)
    t_schema = _CurrentSchema.set(str(schema_name or "public"))
    t_cancel = _CurrentCancelEvent.set(cancel_event)
    return (t_job, t_lease, t_schema, t_cancel)


def reset_job_context(tokens: tuple[Token, Token, Token, Token]) -> None:
    t_job, t_lease, t_schema, t_cancel = tokens
    _CurrentJobId.reset(t_job)
    _CurrentLeaseId.reset(t_lease)
    _CurrentSchema.reset(t_schema)
    _CurrentCancelEvent.reset(t_cancel)


def get_current_job_id() -> Optional[uuid.UUID]:
    return _CurrentJobId.get()


def get_current_lease_id() -> Optional[uuid.UUID]:
    return _CurrentLeaseId.get()


def get_current_schema() -> str:
    return _CurrentSchema.get()


def get_cancel_event() -> Optional[threading.Event]:
    return _CurrentCancelEvent.get()


def is_cancelled() -> bool:
    ev = _CurrentCancelEvent.get()
    return bool(ev is not None and ev.is_set())


def get_parent_results(
    job_id: Optional[str | uuid.UUID] = None,
    conn: Any = None,
) -> Dict[str, Dict[str, Any]]:
    """Fetch `{parent_job_id: {status, result, error, name, node_key}}` for a DAG node."""
    resolved_id = coerce_uuid(job_id) if job_id is not None else get_current_job_id()
    if resolved_id is None:
        raise ValueError("No job_id provided and no current ETA job context available")

    with eta_session(conn) as active:
        job_row = active.execute(
            "SELECT payload FROM public.eta_jobs WHERE id = %s",
            (resolved_id,),
        ).fetchone()
        if not job_row:
            raise ValueError(f"Job not found: {resolved_id}")
        payload = job_row.get("payload") if isinstance(job_row.get("payload"), dict) else {}
        parent_ids = payload.get("parent_job_ids") or []
        if not isinstance(parent_ids, list):
            raise ValueError("Job payload field 'parent_job_ids' must be a list")
        if not parent_ids:
            return {}
        parent_uuids = [coerce_uuid(pid) for pid in parent_ids]
        rows = active.execute(
            "SELECT id, name, node_key, status, result, error "
            "FROM public.eta_jobs WHERE id = ANY(%s)",
            (parent_uuids,),
        ).fetchall()
        by_id = {str(r["id"]): r for r in rows}
        out: Dict[str, Dict[str, Any]] = {}
        for puuid in parent_uuids:
            key = str(puuid)
            row = by_id.get(key)
            if row is None:
                out[key] = {
                    "status": None,
                    "result": None,
                    "error": "Parent job not found",
                    "name": None,
                    "node_key": None,
                }
            else:
                out[key] = {
                    "status": row.get("status"),
                    "result": row.get("result"),
                    "error": row.get("error"),
                    "name": row.get("name"),
                    "node_key": row.get("node_key"),
                }
        return out
