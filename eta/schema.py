"""Idempotent PostgreSQL schema setup for ETA tables in ``public``."""
from __future__ import annotations

import threading
from typing import Set

from eta.db import database_url, eta_connect

_SCHEMA_LOCK_KEY = 774298311
_READY_URLS: Set[str] = set()
_READY_LOCK = threading.Lock()

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS public.eta_executions (
        id UUID PRIMARY KEY,
        name TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'dag' CHECK (mode IN ('group', 'dag')),
        status TEXT NOT NULL DEFAULT 'queued' CHECK (
            status IN ('queued', 'running', 'succeeded', 'partial_failed', 'failed', 'cancelled')
        ),
        priority TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),
        schema_name TEXT NOT NULL DEFAULT 'public',
        user_id TEXT,
        total_jobs INTEGER NOT NULL DEFAULT 0,
        queued_jobs INTEGER NOT NULL DEFAULT 0,
        running_jobs INTEGER NOT NULL DEFAULT 0,
        succeeded_jobs INTEGER NOT NULL DEFAULT 0,
        failed_jobs INTEGER NOT NULL DEFAULT 0,
        cancelled_jobs INTEGER NOT NULL DEFAULT 0,
        cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
        error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        completed_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_executions_schema_created ON public.eta_executions (schema_name, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_eta_executions_status ON public.eta_executions (status)",
    "ALTER TABLE public.eta_executions ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE",
    """
    CREATE TABLE IF NOT EXISTS public.eta_jobs (
        id UUID PRIMARY KEY,
        name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued' CHECK (
            status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
        ),
        workload TEXT NOT NULL DEFAULT 'io' CHECK (workload IN ('io', 'cpu')),
        priority TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),
        schema_name TEXT NOT NULL DEFAULT 'public',
        user_id TEXT,
        execution_id UUID REFERENCES public.eta_executions(id) ON DELETE CASCADE,
        node_key TEXT,
        dedupe_key TEXT,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        result JSONB,
        error TEXT,
        run_after TIMESTAMPTZ,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        locked_by TEXT,
        locked_at TIMESTAMPTZ,
        lease_id UUID,
        lease_expires_at TIMESTAMPTZ,
        cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
        progress SMALLINT NOT NULL DEFAULT 0,
        stage TEXT NOT NULL DEFAULT '',
        detail JSONB NOT NULL DEFAULT '{}'::jsonb,
        started_at TIMESTAMPTZ,
        finished_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uq_eta_jobs_execution_node_key UNIQUE (execution_id, node_key)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_eta_jobs_claim
    ON public.eta_jobs (workload, priority, created_at ASC)
    WHERE status = 'queued'
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_eta_jobs_lease_expiry
    ON public.eta_jobs (lease_expires_at ASC)
    WHERE status = 'running' AND lease_expires_at IS NOT NULL
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_jobs_execution ON public.eta_jobs (execution_id, created_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_eta_jobs_schema_status ON public.eta_jobs (schema_name, status, created_at DESC)",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS progress SMALLINT NOT NULL DEFAULT 0",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS stage TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS detail JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS finished_at TIMESTAMPTZ",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_eta_jobs_active_dedupe
    ON public.eta_jobs (schema_name, name, dedupe_key)
    WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')
    """,
    """
    CREATE TABLE IF NOT EXISTS public.eta_job_dependencies (
        job_id UUID NOT NULL REFERENCES public.eta_jobs(id) ON DELETE CASCADE,
        depends_on_job_id UUID NOT NULL REFERENCES public.eta_jobs(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (job_id, depends_on_job_id),
        CONSTRAINT ck_eta_job_dependencies_no_self CHECK (job_id <> depends_on_job_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_job_dependencies_depends_on ON public.eta_job_dependencies (depends_on_job_id)",
    """
    CREATE TABLE IF NOT EXISTS public.eta_schedules (
        id UUID PRIMARY KEY,
        schedule_key TEXT NOT NULL UNIQUE,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        is_orphaned BOOLEAN NOT NULL DEFAULT FALSE,
        next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_run_at TIMESTAMPTZ,
        last_error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_schedules_due ON public.eta_schedules (enabled, is_orphaned, next_run_at ASC)",
)


def ensure_tables(force: bool = False) -> None:
    url = database_url()
    if not force and url in _READY_URLS:
        return
    with _READY_LOCK:
        if not force and url in _READY_URLS:
            return
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_KEY,))
                for stmt in _STATEMENTS:
                    conn.execute(stmt)
        _READY_URLS.add(url)


def reset_schema_cache() -> None:
    with _READY_LOCK:
        _READY_URLS.clear()
