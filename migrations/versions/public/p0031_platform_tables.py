"""Public platform tables: ETA queue, runtime coordination state, chat turn events, webhook outbox, tenant schedules and proof signing keys."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0031'
down_revision = 'p0030'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '    CREATE TABLE IF NOT EXISTS public.eta_executions (\n'
 '        id UUID PRIMARY KEY,\n'
 '        name TEXT NOT NULL,\n'
 "        mode TEXT NOT NULL DEFAULT 'dag' CHECK (mode IN ('group', 'dag')),\n"
 "        status TEXT NOT NULL DEFAULT 'queued' CHECK (\n"
 "            status IN ('queued', 'running', 'succeeded', 'partial_failed', 'failed', "
 "'cancelled')\n"
 '        ),\n'
 "        priority TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),\n"
 "        schema_name TEXT NOT NULL DEFAULT 'public',\n"
 '        user_id TEXT,\n'
 '        total_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        queued_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        running_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        succeeded_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        failed_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        cancelled_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        error TEXT,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        completed_at TIMESTAMPTZ\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_eta_executions_schema_created ON public.eta_executions '
 '(schema_name, created_at DESC)',
 'CREATE INDEX IF NOT EXISTS idx_eta_executions_status ON public.eta_executions (status)',
 'ALTER TABLE public.eta_executions ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL '
 'DEFAULT FALSE',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.eta_jobs (\n'
 '        id UUID PRIMARY KEY,\n'
 '        name TEXT NOT NULL,\n'
 "        status TEXT NOT NULL DEFAULT 'queued' CHECK (\n"
 "            status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')\n"
 '        ),\n'
 "        workload TEXT NOT NULL DEFAULT 'io' CHECK (workload IN ('io', 'cpu')),\n"
 "        priority TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),\n"
 "        schema_name TEXT NOT NULL DEFAULT 'public',\n"
 '        user_id TEXT,\n'
 '        execution_id UUID REFERENCES public.eta_executions(id) ON DELETE CASCADE,\n'
 '        node_key TEXT,\n'
 '        dedupe_key TEXT,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        result JSONB,\n'
 '        error TEXT,\n'
 '        run_after TIMESTAMPTZ,\n'
 '        attempts INTEGER NOT NULL DEFAULT 0,\n'
 '        max_attempts INTEGER NOT NULL DEFAULT 3,\n'
 '        locked_by TEXT,\n'
 '        locked_at TIMESTAMPTZ,\n'
 '        lease_id UUID,\n'
 '        lease_expires_at TIMESTAMPTZ,\n'
 '        cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        progress SMALLINT NOT NULL DEFAULT 0,\n'
 "        stage TEXT NOT NULL DEFAULT '',\n"
 "        detail JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        started_at TIMESTAMPTZ,\n'
 '        finished_at TIMESTAMPTZ,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        CONSTRAINT uq_eta_jobs_execution_node_key UNIQUE (execution_id, node_key)\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE INDEX IF NOT EXISTS idx_eta_jobs_claim\n'
 '    ON public.eta_jobs (workload, priority, created_at ASC)\n'
 "    WHERE status = 'queued'\n"
 '    ',
 '\n'
 '    CREATE INDEX IF NOT EXISTS idx_eta_jobs_lease_expiry\n'
 '    ON public.eta_jobs (lease_expires_at ASC)\n'
 "    WHERE status = 'running' AND lease_expires_at IS NOT NULL\n"
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_eta_jobs_execution ON public.eta_jobs (execution_id, created_at '
 'ASC)',
 'CREATE INDEX IF NOT EXISTS idx_eta_jobs_schema_status ON public.eta_jobs (schema_name, status, '
 'created_at DESC)',
 'ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT '
 'FALSE',
 'ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS progress SMALLINT NOT NULL DEFAULT 0',
 "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS stage TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS detail JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ',
 'ALTER TABLE public.eta_jobs ADD COLUMN IF NOT EXISTS finished_at TIMESTAMPTZ',
 '\n'
 '    CREATE UNIQUE INDEX IF NOT EXISTS uq_eta_jobs_active_dedupe\n'
 '    ON public.eta_jobs (schema_name, name, dedupe_key)\n'
 "    WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')\n"
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.eta_job_dependencies (\n'
 '        job_id UUID NOT NULL REFERENCES public.eta_jobs(id) ON DELETE CASCADE,\n'
 '        depends_on_job_id UUID NOT NULL REFERENCES public.eta_jobs(id) ON DELETE CASCADE,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (job_id, depends_on_job_id),\n'
 '        CONSTRAINT ck_eta_job_dependencies_no_self CHECK (job_id <> depends_on_job_id)\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_eta_job_dependencies_depends_on ON public.eta_job_dependencies '
 '(depends_on_job_id)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.eta_schedules (\n'
 '        id UUID PRIMARY KEY,\n'
 '        schedule_key TEXT NOT NULL UNIQUE,\n'
 '        enabled BOOLEAN NOT NULL DEFAULT TRUE,\n'
 '        is_orphaned BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        last_run_at TIMESTAMPTZ,\n'
 '        last_error TEXT,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_eta_schedules_due ON public.eta_schedules (enabled, is_orphaned, '
 'next_run_at ASC)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.revoked_sessions (\n'
 '        jti TEXT PRIMARY KEY,\n'
 '        expires_at TIMESTAMPTZ NOT NULL,\n'
 '        revoked_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_revoked_sessions_exp ON public.revoked_sessions (expires_at)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.turn_progress (\n'
 '        tenant_key TEXT PRIMARY KEY,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        expires_at TIMESTAMPTZ NOT NULL\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_turn_progress_exp ON public.turn_progress (expires_at)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.voice_quiz_sessions (\n'
 '        tenant_key TEXT PRIMARY KEY,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        expires_at TIMESTAMPTZ NOT NULL,\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_voice_quiz_exp ON public.voice_quiz_sessions (expires_at)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.voice_review_sessions (\n'
 '        tenant_key TEXT PRIMARY KEY,\n'
 '        schema_name TEXT NOT NULL,\n'
 '        review_id TEXT NOT NULL,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        expires_at TIMESTAMPTZ NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_voice_review_exp ON public.voice_review_sessions (expires_at)',
 'CREATE INDEX IF NOT EXISTS idx_voice_review_schema ON public.voice_review_sessions (schema_name)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.shared_events (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        schema_name TEXT NOT NULL,\n'
 '        name TEXT NOT NULL,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        created_ts DOUBLE PRECISION NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_shared_events_schema_id ON public.shared_events (schema_name, id)',
 'CREATE INDEX IF NOT EXISTS idx_shared_events_created ON public.shared_events (created_at)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.chat_turn_events (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        turn_id TEXT NOT NULL,\n'
 '        schema_name TEXT NOT NULL,\n'
 '        seq INTEGER NOT NULL,\n'
 '        event_type TEXT NOT NULL,\n'
 "        payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        UNIQUE (turn_id, seq)\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_chat_turn_events_turn_seq ON public.chat_turn_events (turn_id, '
 'seq)',
 'CREATE INDEX IF NOT EXISTS idx_chat_turn_events_created ON public.chat_turn_events (created_at)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.webhook_outbox (\n'
 '        schema_name TEXT NOT NULL,\n'
 '        delivery_id BIGINT NOT NULL,\n'
 '        next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (schema_name, delivery_id)\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_webhook_outbox_due ON public.webhook_outbox (next_attempt_at ASC, '
 'schema_name, delivery_id)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.tenant_schedules (\n'
 '        schema_name TEXT NOT NULL,\n'
 '        task_kind TEXT NOT NULL,\n'
 "        target_id TEXT NOT NULL DEFAULT '',\n"
 '        next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 "        lease_owner TEXT NOT NULL DEFAULT '',\n"
 '        lease_expires_at TIMESTAMPTZ,\n'
 "        last_sig TEXT NOT NULL DEFAULT '',\n"
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (schema_name, task_kind, target_id)\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_tenant_schedules_due ON public.tenant_schedules (task_kind, '
 'next_run_at ASC, schema_name, target_id)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.proof_signing_keys (\n'
 '        slot TEXT PRIMARY KEY,\n'
 '        private_pem TEXT NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
