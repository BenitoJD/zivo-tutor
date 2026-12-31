"""Automatic MCQ repair audit trail for reported catalog items."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0037'
down_revision = 'p0034_eta_self_healing'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.item_revisions (
        id BIGSERIAL PRIMARY KEY,
        item_id BIGINT NOT NULL REFERENCES catalog.items(id) ON DELETE CASCADE,
        report_id BIGINT REFERENCES catalog.item_reports(id) ON DELETE SET NULL,
        task_id BIGINT,
        action TEXT NOT NULL DEFAULT '',
        issue TEXT NOT NULL DEFAULT '',
        confidence REAL NOT NULL DEFAULT 0,
        summary TEXT NOT NULL DEFAULT '',
        reasoning TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        before_state JSONB NOT NULL DEFAULT '{}'::jsonb,
        after_state JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_item_revisions_item ON catalog.item_revisions (item_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_item_revisions_report ON catalog.item_revisions (report_id, id DESC) WHERE report_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_catalog_item_revisions_action ON catalog.item_revisions (action, created_at DESC)",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
