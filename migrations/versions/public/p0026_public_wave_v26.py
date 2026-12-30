"""Public schema wave v26 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0026'
down_revision = 'p0022'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS public.webhook_outbox (\n'
 '            schema_name TEXT NOT NULL,\n'
 '            delivery_id BIGINT NOT NULL,\n'
 '            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (schema_name, delivery_id)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_webhook_outbox_due ON public.webhook_outbox (next_attempt_at ASC, '
 'schema_name, delivery_id)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS public.tenant_schedules (\n'
 '            schema_name TEXT NOT NULL,\n'
 '            task_kind TEXT NOT NULL,\n'
 "            target_id TEXT NOT NULL DEFAULT '',\n"
 '            next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 "            lease_owner TEXT NOT NULL DEFAULT '',\n"
 '            lease_expires_at TIMESTAMPTZ,\n'
 "            last_sig TEXT NOT NULL DEFAULT '',\n"
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (schema_name, task_kind, target_id)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_tenant_schedules_due ON public.tenant_schedules (task_kind, '
 'next_run_at ASC, schema_name, target_id)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
