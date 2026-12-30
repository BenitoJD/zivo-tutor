"""Tenant schema wave v30 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0030'
down_revision = 't0029'
branch_labels = None
depends_on = None

_STATEMENTS = ('DROP TABLE IF EXISTS jobs',
 "ALTER TABLE audio_lessons ADD COLUMN IF NOT EXISTS job_id TEXT NOT NULL DEFAULT ''")


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
