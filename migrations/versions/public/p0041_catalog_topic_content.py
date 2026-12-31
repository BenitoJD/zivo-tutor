"""Topic study content blocks stored before and shown above MCQ questions."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0041'
down_revision = 'p0040'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.topic_content (
        id BIGSERIAL PRIMARY KEY,
        topic_id BIGINT NOT NULL UNIQUE REFERENCES catalog.topics(id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        sections JSONB NOT NULL DEFAULT '[]'::jsonb,
        key_terms JSONB NOT NULL DEFAULT '[]'::jsonb,
        exam_points JSONB NOT NULL DEFAULT '[]'::jsonb,
        source_checksum TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready')),
        model TEXT NOT NULL DEFAULT '',
        source_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_topic_content_updated "
    "ON catalog.topic_content (updated_at DESC)",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
