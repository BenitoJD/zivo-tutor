"""Atomic execution rollup, recursive failure cascade, and child wakeup."""
from __future__ import annotations

from typing import Any, Dict, List

from eta.db import notify_workload
from eta.models import EtaExecutionStatus, JobStatus


def resolve_execution_status(counts: Dict[str, int], total: int) -> EtaExecutionStatus:
    queued = counts.get(JobStatus.queued.value, 0)
    running = counts.get(JobStatus.running.value, 0)
    succeeded = counts.get(JobStatus.succeeded.value, 0)
    failed = counts.get(JobStatus.failed.value, 0)
    cancelled = counts.get(JobStatus.cancelled.value, 0)

    if total == 0:
        return EtaExecutionStatus.queued
    if running > 0 or queued > 0:
        return EtaExecutionStatus.running
    if succeeded == total:
        return EtaExecutionStatus.succeeded
    if cancelled == total:
        return EtaExecutionStatus.cancelled
    if cancelled > 0 and failed == 0:
        return EtaExecutionStatus.cancelled
    if failed > 0 and succeeded == 0 and cancelled == 0:
        return EtaExecutionStatus.failed
    return EtaExecutionStatus.partial_failed


def update_execution_state(conn: Any, execution_id: Any) -> None:
    """Lock the execution row and recompute job status counters atomically."""
    if not execution_id:
        return
    locked = conn.execute(
        "SELECT id FROM public.eta_executions WHERE id = %s FOR UPDATE",
        (execution_id,),
    ).fetchone()
    if not locked:
        return
    rows = conn.execute(
        "SELECT status, count(*) AS n FROM public.eta_jobs "
        "WHERE execution_id = %s GROUP BY status",
        (execution_id,),
    ).fetchall()
    counts = {s.value: 0 for s in JobStatus}
    for row in rows:
        counts[str(row["status"])] = int(row["n"] or 0)
    total = sum(counts.values())
    status = resolve_execution_status(counts, total)
    is_done = counts[JobStatus.queued.value] == 0 and counts[JobStatus.running.value] == 0
    conn.execute(
        """
        UPDATE public.eta_executions
        SET status = %s,
            total_jobs = %s,
            queued_jobs = %s,
            running_jobs = %s,
            succeeded_jobs = %s,
            failed_jobs = %s,
            cancelled_jobs = %s,
            completed_at = CASE WHEN %s THEN now() ELSE NULL END,
            updated_at = now()
        WHERE id = %s
        """,
        (
            status.value,
            total,
            counts[JobStatus.queued.value],
            counts[JobStatus.running.value],
            counts[JobStatus.succeeded.value],
            counts[JobStatus.failed.value],
            counts[JobStatus.cancelled.value],
            is_done,
            execution_id,
        ),
    )


def cancel_descendants(conn: Any, *, job_id: Any, error_message: str) -> int:
    """Cascade-cancel all queued downstream DAG nodes via recursive CTE."""
    cur = conn.execute(
        """
        WITH RECURSIVE descendants AS (
            SELECT job_id
            FROM public.eta_job_dependencies
            WHERE depends_on_job_id = %s
            UNION
            SELECT d.job_id
            FROM public.eta_job_dependencies d
            JOIN descendants ds ON d.depends_on_job_id = ds.job_id
        )
        UPDATE public.eta_jobs
        SET status = 'cancelled',
            error = COALESCE(error, %s),
            locked_by = NULL,
            locked_at = NULL,
            lease_id = NULL,
            lease_expires_at = NULL,
            updated_at = now()
        WHERE id IN (SELECT job_id FROM descendants)
          AND status = 'queued'
        """,
        (job_id, error_message),
    )
    return int(cur.rowcount or 0)


def notify_unblocked_children(conn: Any, parent_job_id: Any) -> List[str]:
    """Notify worker pools for any queued child nodes whose dependencies all succeeded."""
    rows = conn.execute(
        """
        SELECT DISTINCT child.workload
        FROM public.eta_job_dependencies edge
        JOIN public.eta_jobs child ON child.id = edge.job_id
        WHERE edge.depends_on_job_id = %s
          AND child.status = 'queued'
          AND NOT EXISTS (
              SELECT 1
              FROM public.eta_job_dependencies dep
              JOIN public.eta_jobs p ON p.id = dep.depends_on_job_id
              WHERE dep.job_id = child.id
                AND p.status <> 'succeeded'
          )
        """,
        (parent_job_id,),
    ).fetchall()
    wls = [str(r["workload"]) for r in rows]
    for wl in wls:
        notify_workload(conn, wl)
    return wls
