"""Self-healing control plane for ETA workers, jobs, schedules, and executions.

Adds additive, idempotent tables/columns used by the ETA self-healing reconciler:

* ``public.eta_workers`` - per-process worker presence heartbeats.
* ``public.eta_healing_actions`` - audit log of every detected signal, proposed
  or applied remediation, and its verification outcome.
* ``public.eta_dead_letters`` - quarantined poison jobs.
* ``public.eta_job_circuits`` - per-signature circuit breaker for remediation.
* ``public.eta_jobs.heal_count`` - separate infra-requeue budget (attempts are
  never reset by healing).
* ``public.eta_schedules.lease_owner/lease_expires_at`` - scheduler reservation
  lease so ``next_run_at`` advances only after a schedule finishes.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0034_eta_self_healing'
down_revision = 'p0033'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS public.eta_workers (
        worker_id TEXT PRIMARY KEY,
        role TEXT NOT NULL DEFAULT '',
        workload TEXT NOT NULL DEFAULT '',
        concurrency INTEGER NOT NULL DEFAULT 1,
        active_jobs INTEGER NOT NULL DEFAULT 0,
        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_heartbeat TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_workers_workload_heartbeat ON public.eta_workers (workload, last_heartbeat DESC)",
    "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS heal_count INTEGER NOT NULL DEFAULT 0",
    """
    CREATE TABLE IF NOT EXISTS public.eta_healing_actions (
        id BIGSERIAL PRIMARY KEY,
        signal TEXT NOT NULL,
        failure_class TEXT NOT NULL DEFAULT '',
        target_type TEXT NOT NULL DEFAULT '',
        target_id TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
        dry_run BOOLEAN NOT NULL DEFAULT TRUE,
        outcome TEXT NOT NULL DEFAULT 'proposed',
        circuit_key TEXT NOT NULL DEFAULT '',
        verify_after TIMESTAMPTZ,
        verified_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_healing_actions_created ON public.eta_healing_actions (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_eta_healing_actions_target ON public.eta_healing_actions (signal, target_type, target_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_eta_healing_actions_verify ON public.eta_healing_actions (verify_after) WHERE verified_at IS NULL",
    """
    CREATE TABLE IF NOT EXISTS public.eta_dead_letters (
        job_id UUID PRIMARY KEY REFERENCES public.eta_jobs(id) ON DELETE CASCADE,
        signature TEXT NOT NULL DEFAULT '',
        job_name TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_eta_dead_letters_signature ON public.eta_dead_letters (signature, created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS public.eta_job_circuits (
        signature TEXT PRIMARY KEY,
        state TEXT NOT NULL DEFAULT 'closed' CHECK (state IN ('closed', 'open', 'half_open')),
        failure_count INTEGER NOT NULL DEFAULT 0,
        opened_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE public.eta_schedules ADD COLUMN IF NOT EXISTS lease_owner TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE public.eta_schedules ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
