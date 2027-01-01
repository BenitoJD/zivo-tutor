"""Repair the catalog coverage ledger on databases that skipped revision p0035.

Production databases migrated through an older revision graph reached p0039
without running the coverage migration that creates catalog.source_points and
catalog.item_points. This revision repeats the coverage DDL idempotently so the
existing schema always has the full ledger, whether p0035 ran or was skipped.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0040'
down_revision = 'p0039'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.source_points (
        id BIGSERIAL PRIMARY KEY,
        source_doc_id BIGINT NOT NULL REFERENCES catalog.source_docs(id) ON DELETE CASCADE,
        topic_id BIGINT NOT NULL REFERENCES catalog.topics(id) ON DELETE CASCADE,
        point_key TEXT NOT NULL,
        ord INTEGER NOT NULL DEFAULT 0,
        text TEXT NOT NULL,
        char_start INTEGER NOT NULL DEFAULT 0,
        char_end INTEGER NOT NULL DEFAULT 0,
        active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (source_doc_id, point_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_source_points_topic ON catalog.source_points (topic_id, active, ord, id)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_source_points_doc ON catalog.source_points (source_doc_id, active)",
    """
    CREATE TABLE IF NOT EXISTS catalog.item_points (
        item_id BIGINT NOT NULL REFERENCES catalog.items(id) ON DELETE CASCADE,
        point_id BIGINT NOT NULL REFERENCES catalog.source_points(id) ON DELETE CASCADE,
        format TEXT NOT NULL DEFAULT 'single_best',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (item_id, point_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_item_points_point ON catalog.item_points (point_id)",
    "ALTER TABLE catalog.source_docs ADD COLUMN IF NOT EXISTS points_checksum TEXT NOT NULL DEFAULT ''",
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'catalog' AND table_name = 'items' AND column_name = 'answer_idx'
        ) THEN
            ALTER TABLE catalog.items DROP CONSTRAINT IF EXISTS items_answer_idx_check;
            ALTER TABLE catalog.items ADD CONSTRAINT items_answer_idx_check CHECK (answer_idx BETWEEN 0 AND 4);
        END IF;
    END $$
    """,
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
