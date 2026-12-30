"""Public schema wave v19 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0019'
down_revision = 'p0018'
branch_labels = None
depends_on = None

_STATEMENTS = ('ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS session_epoch INTEGER NOT NULL DEFAULT 0',
 '\n'
 '        CREATE TABLE IF NOT EXISTS public.access_requests (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 "            kind TEXT NOT NULL DEFAULT 'waitlist' CHECK (kind IN ('waitlist','higher_limits')),\n"
 '            email TEXT NOT NULL,\n'
 "            name TEXT NOT NULL DEFAULT '',\n"
 "            note TEXT NOT NULL DEFAULT '',\n"
 "            source TEXT NOT NULL DEFAULT '',\n"
 "            status TEXT NOT NULL DEFAULT 'new' CHECK (status IN "
 "('new','approved','denied','contacted')),\n"
 '            reviewed_at TIMESTAMPTZ,\n'
 "            reviewed_by TEXT NOT NULL DEFAULT '',\n"
 "            review_note TEXT NOT NULL DEFAULT '',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_access_requests_pending_email ON public.access_requests '
 "(kind, lower(email)) WHERE status = 'new'",
 'CREATE INDEX IF NOT EXISTS idx_access_requests_status ON public.access_requests (status, '
 'created_at DESC)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
