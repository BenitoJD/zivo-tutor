"""Single-job submission API for the ETA engine."""
from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Sequence

from psycopg.types.json import Jsonb

import tenant
from eta.db import eta_session, notify_workload
from eta.models import EtaJob, JobPriority, JobStatus, JobWorkload
from eta.registry import get_handler, normalize_payload
from eta.schema import ensure_tables


def merge_parent_job_ids(
    payload: Dict[str, Any],
    parent_job_ids: Optional[Sequence[str]],
) -> Dict[str, Any]:
    if not parent_job_ids:
        return payload
    merged = dict(payload)
    existing = merged.get("parent_job_ids") or []
    if existing and not isinstance(existing, list):
        raise ValueError("payload.parent_job_ids must be a list when present")
    combined = sorted({str(pid) for pid in [*existing, *parent_job_ids]})
    if combined:
        merged["parent_job_ids"] = combined
    return merged


def resolve_schema(schema_name: Optional[str]) -> str:
    if schema_name and tenant.valid_schema(schema_name):
        return str(schema_name)
    cur = tenant.current_schema()
    return cur if tenant.valid_schema(cur) else "public"


def prepare_job_values(
    *,
    name: str,
    payload: Any,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    workload: Optional[JobWorkload] = None,
    priority: Optional[JobPriority] = None,
    run_after: Optional[datetime] = None,
    max_attempts: Optional[int] = None,
    execution_id: Optional[uuid.UUID] = None,
    node_key: Optional[str] = None,
    dedupe_key: Optional[str] = None,
    parent_job_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("ETA job name is required")
    handler = get_handler(clean_name)
    norm_payload = normalize_payload(handler, payload)
    norm_payload = merge_parent_job_ids(norm_payload, parent_job_ids)
    resolved_wl = JobWorkload(workload) if workload is not None else (handler.workload if handler else JobWorkload.io)
    resolved_prio = JobPriority(priority) if priority is not None else (handler.priority if handler else JobPriority.MEDIUM)
    resolved_attempts = int(max_attempts) if max_attempts is not None else (handler.max_attempts if handler else 3)
    if resolved_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    return {
        "id": uuid.uuid4(),
        "name": clean_name,
        "status": JobStatus.queued.value,
        "workload": resolved_wl.value,
        "priority": resolved_prio.value,
        "schema_name": resolve_schema(schema_name),
        "user_id": user_id,
        "execution_id": execution_id,
        "node_key": node_key,
        "dedupe_key": str(dedupe_key).strip() if dedupe_key else None,
        "payload": norm_payload,
        "run_after": run_after,
        "max_attempts": resolved_attempts,
    }


def insert_job(conn: Any, values: Dict[str, Any]) -> Dict[str, Any]:
    return conn.execute(
        """
        INSERT INTO public.eta_jobs (
            id, name, status, workload, priority, schema_name, user_id,
            execution_id, node_key, dedupe_key, payload, run_after, max_attempts
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            values["id"],
            values["name"],
            values["status"],
            values["workload"],
            values["priority"],
            values["schema_name"],
            values["user_id"],
            values["execution_id"],
            values["node_key"],
            values["dedupe_key"],
            Jsonb(values["payload"]),
            values["run_after"],
            values["max_attempts"],
        ),
    ).fetchone()


def submit_job(
    *,
    name: str,
    payload: Any,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    workload: Optional[JobWorkload] = None,
    priority: Optional[JobPriority] = None,
    run_after: Optional[datetime] = None,
    max_attempts: Optional[int] = None,
    execution_id: Optional[uuid.UUID] = None,
    node_key: Optional[str] = None,
    dedupe_key: Optional[str] = None,
    parent_job_ids: Optional[Sequence[str]] = None,
    notify: bool = True,
) -> EtaJob:
    ensure_tables()
    values = prepare_job_values(
        name=name,
        payload=payload,
        schema_name=schema_name,
        user_id=user_id,
        workload=workload,
        priority=priority,
        run_after=run_after,
        max_attempts=max_attempts,
        execution_id=execution_id,
        node_key=node_key,
        dedupe_key=dedupe_key,
        parent_job_ids=parent_job_ids,
    )
    with eta_session(conn) as active:
        with active.transaction():
            row = None
            if values["dedupe_key"]:
                row = active.execute(
                    """
                    SELECT * FROM public.eta_jobs
                    WHERE schema_name = %s AND name = %s AND dedupe_key = %s
                      AND status IN ('queued', 'running')
                    LIMIT 1
                    """,
                    (values["schema_name"], values["name"], values["dedupe_key"]),
                ).fetchone()
            if row is None:
                row = insert_job(active, values)
                if notify:
                    notify_workload(active, values["workload"])
        return EtaJob.from_row(row)


def get_job(job_id: str | uuid.UUID, *, conn: Any = None, schema_name: Optional[str] = None) -> Optional[EtaJob]:
    ensure_tables()
    jid = uuid.UUID(str(job_id))
    with eta_session(conn) as active:
        if schema_name is not None:
            row = active.execute(
                "SELECT * FROM public.eta_jobs WHERE id = %s AND schema_name = %s",
                (jid, schema_name),
            ).fetchone()
        else:
            row = active.execute(
                "SELECT * FROM public.eta_jobs WHERE id = %s",
                (jid,),
            ).fetchone()
    return EtaJob.from_row(row) if row else None


def wait_for_job(
    job_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
    timeout_sec: float = 180.0,
    poll_interval: float = 0.1,
    cancel_event: Any = None,
) -> Optional[EtaJob]:
    """Poll one ETA job until it reaches a terminal status or the timeout expires."""
    jid = uuid.UUID(str(job_id))
    deadline = time.monotonic() + max(0.1, float(timeout_sec))
    interval = max(0.02, min(2.0, float(poll_interval)))
    while True:
        job = get_job(jid, conn=conn, schema_name=schema_name)
        if job is not None and job.status.value in ("succeeded", "failed", "cancelled"):
            return job
        if cancel_event is not None and cancel_event.is_set():
            return job
        if time.monotonic() >= deadline:
            return job
        time.sleep(min(interval, max(0.02, deadline - time.monotonic())))
