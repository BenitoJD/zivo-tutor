"""Public schema wave v21 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0021'
down_revision = 'p0019'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS public.share_registry (\n'
 '            token_hash TEXT PRIMARY KEY,\n'
 '            user_schema TEXT NOT NULL,\n'
 '            kind TEXT NOT NULL,\n'
 '            link_id BIGINT NOT NULL,\n'
 '            expires_at TIMESTAMPTZ,\n'
 '            revoked_at TIMESTAMPTZ,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_share_registry_schema ON public.share_registry (user_schema, '
 'kind, link_id)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
