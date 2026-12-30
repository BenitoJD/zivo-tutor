"""Tenant schema wave v19 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0019'
down_revision = 't0018'
branch_labels = None
depends_on = None

_STATEMENTS = ("ALTER TABLE review_items ADD COLUMN IF NOT EXISTS card_type TEXT NOT NULL DEFAULT 'choice'",
 "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fingerprint TEXT',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS leech BOOLEAN NOT NULL DEFAULT FALSE',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS relearn_step SMALLINT NOT NULL DEFAULT 0',
 'CREATE INDEX IF NOT EXISTS idx_review_items_fingerprint ON review_items (fingerprint)',
 'CREATE INDEX IF NOT EXISTS idx_review_items_leech ON review_items (leech, relearn_step, due_at)',
 'DO $$\n'
 '        DECLARE c record;\n'
 '        BEGIN\n'
 '            IF NOT EXISTS (\n'
 '                SELECT 1 FROM pg_constraint\n'
 "                WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_kind_v19'\n"
 '            ) THEN\n'
 '                FOR c IN\n'
 '                    SELECT conname FROM pg_constraint\n'
 "                    WHERE conrelid = 'review_items'::regclass AND contype = 'c'\n"
 "                      AND pg_get_constraintdef(oid) LIKE '%kind%'\n"
 '                LOOP\n'
 "                    EXECUTE format('ALTER TABLE review_items DROP CONSTRAINT %I', c.conname);\n"
 '                END LOOP;\n'
 '                ALTER TABLE review_items ADD CONSTRAINT review_items_kind_v19\n'
 '                    CHECK (kind IN '
 "('quiz','flashcard','cloze','shortanswer','worked','codereview','oral'));\n"
 '            END IF;\n'
 '            IF NOT EXISTS (\n'
 '                SELECT 1 FROM pg_constraint\n'
 "                WHERE conrelid = 'review_items'::regclass AND conname = "
 "'review_items_relearn_step_check'\n"
 '            ) THEN\n'
 '                ALTER TABLE review_items ADD CONSTRAINT review_items_relearn_step_check\n'
 '                    CHECK (relearn_step BETWEEN 0 AND 2);\n'
 '            END IF;\n'
 '        END $$',
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS response JSONB',
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS detail JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS op_id TEXT',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_review_attempts_item_op ON review_attempts (item_id, '
 'op_id) WHERE op_id IS NOT NULL',
 'ALTER TABLE review_sync_state ADD COLUMN IF NOT EXISTS v19_backfilled_at TIMESTAMPTZ',
 'ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0',
 'ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS correct INTEGER NOT NULL DEFAULT 0',
 'ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS wrong_counts JSONB NOT NULL DEFAULT '
 "'[0,0,0,0]'::jsonb",
 'ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS last_attempted_at TIMESTAMPTZ',
 'ALTER TABLE exam_sessions ADD COLUMN IF NOT EXISTS shuffle BOOLEAN NOT NULL DEFAULT TRUE',
 'ALTER TABLE exam_sessions ADD COLUMN IF NOT EXISTS shuffle_seed BIGINT',
 'ALTER TABLE study_plan_items ADD COLUMN IF NOT EXISTS plan_key TEXT',
 'CREATE INDEX IF NOT EXISTS idx_study_plan_items_plan_key ON study_plan_items (plan_key)',
 'ALTER TABLE messages ADD COLUMN IF NOT EXISTS turn_id TEXT',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_session_turn_id ON messages (session_id, turn_id) '
 "WHERE turn_id IS NOT NULL AND role = 'user'",
 "ALTER TABLE documents ADD COLUMN IF NOT EXISTS canonical_url TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE documents ADD COLUMN IF NOT EXISTS url TEXT NOT NULL DEFAULT ''",
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_canonical_url ON documents (canonical_url) WHERE '
 "canonical_url <> ''",
 'ALTER TABLE learner_memories ADD COLUMN IF NOT EXISTS paused BOOLEAN NOT NULL DEFAULT FALSE',
 '\n'
 '        CREATE TABLE IF NOT EXISTS safety_reports (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            message_id BIGINT NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,\n'
 "            session_id TEXT NOT NULL DEFAULT '',\n"
 "            reason TEXT NOT NULL CHECK (reason IN ('wrong','unsafe','injected','other')),\n"
 "            note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),\n"
 "            excerpt TEXT NOT NULL DEFAULT '' CHECK (char_length(excerpt) <= 4000),\n"
 '            include_excerpt BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN "
 "('open','reviewed','dismissed')),\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_safety_reports_status ON safety_reports (status, created_at DESC)',
 'CREATE INDEX IF NOT EXISTS idx_safety_reports_session ON safety_reports (session_id)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
