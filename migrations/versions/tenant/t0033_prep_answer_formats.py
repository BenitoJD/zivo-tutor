"""Generalize tenant answer snapshots for multiple-select and numeric-entry items.

``prep_session_items.correct_display`` and ``response`` are JSONB values in the
same canonical shape as ``catalog.items.answer``. ``prep_item_history.last_response``
is also JSONB. ``question_bank`` gains its own ``format`` column and stores
``answer`` as the canonical JSONB shape so Studio packs preserve all formats.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0033'
down_revision = 't0032'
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
            ALTER TABLE prep_session_items ADD COLUMN IF NOT EXISTS correct_display JSONB;
            UPDATE prep_session_items SET correct_display = to_jsonb(correct_display_idx) WHERE correct_display IS NULL;
            ALTER TABLE prep_session_items ALTER COLUMN correct_display SET NOT NULL;
            ALTER TABLE prep_session_items DROP CONSTRAINT IF EXISTS prep_session_items_correct_display_idx_check;
            ALTER TABLE prep_session_items DROP COLUMN correct_display_idx;
        ELSE
            ALTER TABLE prep_session_items ADD COLUMN IF NOT EXISTS correct_display JSONB NOT NULL DEFAULT '0'::jsonb;
            ALTER TABLE prep_session_items ALTER COLUMN correct_display DROP DEFAULT;
        END IF;
    END $$
    """,
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'prep_session_items'
              AND column_name = 'response_idx'
        ) THEN
            ALTER TABLE prep_session_items ADD COLUMN IF NOT EXISTS response JSONB;
            UPDATE prep_session_items SET response = to_jsonb(response_idx) WHERE response_idx IS NOT NULL;
            ALTER TABLE prep_session_items DROP CONSTRAINT IF EXISTS prep_session_items_response_idx_check;
            ALTER TABLE prep_session_items DROP COLUMN response_idx;
        ELSE
            ALTER TABLE prep_session_items ADD COLUMN IF NOT EXISTS response JSONB;
        END IF;
    END $$
    """,
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'prep_item_history'
              AND column_name = 'last_response' AND data_type <> 'jsonb'
        ) THEN
            ALTER TABLE prep_item_history ALTER COLUMN last_response TYPE JSONB USING to_jsonb(last_response);
        END IF;
    END $$
    """,
    "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS format TEXT NOT NULL DEFAULT 'single_best'",
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = 'question_bank'
              AND column_name = 'answer' AND data_type <> 'jsonb'
        ) THEN
            ALTER TABLE question_bank ALTER COLUMN answer TYPE JSONB USING to_jsonb(answer);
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
