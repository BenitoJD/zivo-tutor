"""Tenant schema wave v27 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0027'
down_revision = 't0024'
branch_labels = None
depends_on = None

_STATEMENTS = ('ALTER TABLE answer_cache ADD COLUMN IF NOT EXISTS learning_path JSONB',)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
