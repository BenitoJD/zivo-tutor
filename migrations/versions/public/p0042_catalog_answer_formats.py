"""Generalize catalog answer storage for multiple-select and numeric-entry items.

Single-answer items already stored their zero-based option index. The canonical
``catalog.items.answer`` JSONB column now holds that integer for single-answer
formats, a sorted list of option indexes for ``multi_select`` and a
``{"value": number, "tolerance": number}`` object for ``numerical_entry``.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0042'
down_revision = 'p0041'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'catalog' AND table_name = 'items' AND column_name = 'answer_idx'
        ) THEN
            ALTER TABLE catalog.items ADD COLUMN IF NOT EXISTS answer JSONB;
            UPDATE catalog.items SET answer = to_jsonb(answer_idx) WHERE answer IS NULL;
            ALTER TABLE catalog.items ALTER COLUMN answer SET NOT NULL;
            ALTER TABLE catalog.items DROP CONSTRAINT IF EXISTS items_answer_idx_check;
            ALTER TABLE catalog.items DROP COLUMN answer_idx;
        ELSE
            ALTER TABLE catalog.items ADD COLUMN IF NOT EXISTS answer JSONB NOT NULL DEFAULT '0'::jsonb;
            ALTER TABLE catalog.items ALTER COLUMN answer DROP DEFAULT;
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
