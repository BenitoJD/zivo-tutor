"""Tenant schema wave v20 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0020'
down_revision = 't0019'
branch_labels = None
depends_on = None

_STATEMENTS = ("ALTER TABLE messages ADD COLUMN IF NOT EXISTS sql_refs JSONB NOT NULL DEFAULT '{}'::jsonb",
 '\n'
 '        CREATE TABLE IF NOT EXISTS reading_attempts (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 "            passage_id TEXT NOT NULL DEFAULT '',\n"
 "            language TEXT NOT NULL DEFAULT 'en',\n"
 "            expected_text TEXT NOT NULL DEFAULT '',\n"
 "            transcript TEXT NOT NULL DEFAULT '',\n"
 '            accuracy_percent DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            wpm DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            target_wpm DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 "            score JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_reading_attempts_lang ON reading_attempts (language, created_at '
 'DESC)',
 'CREATE INDEX IF NOT EXISTS idx_reading_attempts_created ON reading_attempts (created_at DESC)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS doc_citations (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,\n'
 '            session_id TEXT REFERENCES chat_sessions(id) ON DELETE CASCADE,\n'
 '            message_id BIGINT REFERENCES messages(id) ON DELETE CASCADE,\n'
 '            passage_index INTEGER NOT NULL DEFAULT 0,\n'
 '            page INTEGER,\n'
 "            section TEXT NOT NULL DEFAULT '',\n"
 "            quote TEXT NOT NULL DEFAULT '',\n"
 "            token TEXT NOT NULL DEFAULT '',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            UNIQUE (message_id, token)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_doc_citations_message ON doc_citations (message_id, id)',
 'CREATE INDEX IF NOT EXISTS idx_doc_citations_session ON doc_citations (session_id, id)',
 'CREATE INDEX IF NOT EXISTS idx_doc_citations_document ON doc_citations (document_id)',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS snoozed_until TIMESTAMPTZ',
 'CREATE INDEX IF NOT EXISTS idx_review_items_snoozed ON review_items (snoozed_until) WHERE '
 'snoozed_until IS NOT NULL',
 'ALTER TABLE study_plan_items ADD COLUMN IF NOT EXISTS done_at TIMESTAMPTZ',
 'UPDATE study_plan_items SET done_at = COALESCE(done_at, updated_at) WHERE done = TRUE AND '
 'done_at IS NULL',
 'CREATE INDEX IF NOT EXISTS idx_study_plan_items_done_at ON study_plan_items (done_at)',
 "ALTER TABLE daily_state ADD COLUMN IF NOT EXISTS trio_keys JSONB NOT NULL DEFAULT '[]'::jsonb",
 'CREATE INDEX IF NOT EXISTS idx_weekly_reviews_goal_week ON weekly_reviews (goal_space_id, '
 'week_start DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_session_recaps_created ON session_recaps (created_at DESC, id '
 'DESC)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS client_ops (\n'
 '            op_id TEXT PRIMARY KEY,\n'
 "            kind TEXT NOT NULL DEFAULT '',\n"
 "            response JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_client_ops_created ON client_ops (created_at)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
