"""Tenant schema wave v23 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0023'
down_revision = 't0022'
branch_labels = None
depends_on = None

_STATEMENTS = ("ALTER TABLE messages ADD COLUMN IF NOT EXISTS followups JSONB NOT NULL DEFAULT '[]'::jsonb",
 "ALTER TABLE answer_cache ADD COLUMN IF NOT EXISTS followups JSONB NOT NULL DEFAULT '[]'::jsonb")


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
