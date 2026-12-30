"""Public schema wave v30 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0030'
down_revision = 'p0029'
branch_labels = None
depends_on = None

_STATEMENTS = ('DROP TABLE IF EXISTS public.job_queue', 'DROP TABLE IF EXISTS public.worker_heartbeats')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
