"""Public schema wave v22 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0022'
down_revision = 'p0021'
branch_labels = None
depends_on = None

_STATEMENTS = ('ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS mcq_calls INTEGER NOT NULL DEFAULT 0',
 '\n'
 '        CREATE TABLE IF NOT EXISTS public.rate_limits (\n'
 '            bucket TEXT NOT NULL,\n'
 '            scope_key TEXT NOT NULL,\n'
 '            window_start TIMESTAMPTZ NOT NULL,\n'
 '            hits INTEGER NOT NULL DEFAULT 0,\n'
 '            PRIMARY KEY (bucket, scope_key, window_start)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_rate_limits_window ON public.rate_limits (window_start)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
