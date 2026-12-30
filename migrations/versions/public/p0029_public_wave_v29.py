"""Public schema wave v29 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0029'
down_revision = 'p0026'
branch_labels = None
depends_on = None

_STATEMENTS = ('ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS is_minor BOOLEAN NOT NULL DEFAULT FALSE',
 'ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS age_verified_at TIMESTAMPTZ',
 'ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS parental_consent_at TIMESTAMPTZ',
 '\n'
 '        CREATE TABLE IF NOT EXISTS public.verification_audit (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            token_hash TEXT NOT NULL,\n'
 '            result TEXT NOT NULL,\n'
 "            client_ip_hash TEXT NOT NULL DEFAULT '',\n"
 '            verified_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_verification_audit_token ON public.verification_audit '
 '(token_hash, verified_at DESC)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
