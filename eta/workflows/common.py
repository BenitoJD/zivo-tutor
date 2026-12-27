"""Shared helper for native multi-step ETA DAG workflows backing Zivo jobs."""
from __future__ import annotations

from typing import Any, Dict, Optional


def update_legacy_progress(schema: str, job_id: str, percent: int, *, stage: str = "") -> None:
    if not job_id:
        return
    try:
        import history_db
        import tenant

        tokens = tenant.activate(schema, None)
        try:
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE jobs SET progress = %s, stage = %s, updated_at = now() "
                        "WHERE id = %s AND status IN ('pending', 'running')",
                        (max(0, min(99, int(percent))), str(stage or "")[:80], str(job_id)),
                    )
        finally:
            tenant.reset(tokens)
    except Exception:
        pass


def mark_legacy_running(schema: str, job_id: str) -> None:
    if not job_id:
        return
    try:
        import history_db
        import tenant

        tokens = tenant.activate(schema, None)
        try:
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE jobs SET status = 'running', started_at = COALESCE(started_at, now()), "
                        "updated_at = now() WHERE id = %s AND status = 'pending'",
                        (str(job_id),),
                    )
                    try:
                        conn.execute(
                            "UPDATE public.job_queue SET status = 'running', updated_at = now() WHERE job_id = %s",
                            (str(job_id),),
                        )
                    except Exception:
                        pass
        finally:
            tenant.reset(tokens)
    except Exception:
        pass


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


def finish_legacy_job(
    schema: str,
    job_id: str,
    status: str,
    *,
    result: Optional[Dict[str, Any]] = None,
    error: str = "",
) -> None:
    if not job_id:
        return
    import job_runner

    job_runner.finish_external_job(
        schema,
        job_id,
        status=status,
        result=result,
        error=error,
    )
