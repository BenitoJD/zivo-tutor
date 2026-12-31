"""Durable source library and task-queue indexes for the MCQ supply pipeline."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0033'
down_revision = 'p0032'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.source_docs (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        topic_id BIGINT NOT NULL REFERENCES catalog.topics(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        text TEXT NOT NULL,
        source_label TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL DEFAULT '',
        license TEXT NOT NULL DEFAULT '',
        checksum TEXT NOT NULL UNIQUE,
        active BOOLEAN NOT NULL DEFAULT TRUE,
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_source_docs_topic ON catalog.source_docs (topic_id, active, id)",
    """
    CREATE INDEX IF NOT EXISTS idx_catalog_agent_tasks_kind_due
    ON catalog.agent_tasks (kind, status, priority DESC, id)
    """,
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
