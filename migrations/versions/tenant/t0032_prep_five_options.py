"""Widen prep session answer indexes for five-option exam MCQs."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0032'
down_revision = 't0031'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'prep_session_items'
              AND column_name = 'correct_display_idx'
        ) THEN
            ALTER TABLE prep_session_items DROP CONSTRAINT IF EXISTS prep_session_items_correct_display_idx_check;
            ALTER TABLE prep_session_items ADD CONSTRAINT prep_session_items_correct_display_idx_check
                CHECK (correct_display_idx BETWEEN 0 AND 4);
        END IF;
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'prep_session_items'
              AND column_name = 'response_idx'
        ) THEN
            ALTER TABLE prep_session_items DROP CONSTRAINT IF EXISTS prep_session_items_response_idx_check;
            ALTER TABLE prep_session_items ADD CONSTRAINT prep_session_items_response_idx_check
                CHECK (response_idx BETWEEN 0 AND 4);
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
