"""Tenant schema wave v21 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0021'
down_revision = 't0020'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS audio_lessons (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 "            title TEXT NOT NULL DEFAULT 'Audio lesson',\n"
 "            subtitle TEXT NOT NULL DEFAULT '',\n"
 "            source_kind TEXT NOT NULL DEFAULT 'text' CHECK (source_kind IN "
 "('notes','document','recap','text')),\n"
 "            source_ref TEXT NOT NULL DEFAULT '',\n"
 "            source_label TEXT NOT NULL DEFAULT '',\n"
 "            language TEXT NOT NULL DEFAULT 'en',\n"
 "            status TEXT NOT NULL DEFAULT 'generating' CHECK (status IN "
 "('generating','ready','failed')),\n"
 "            error TEXT NOT NULL DEFAULT '',\n"
 "            script JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            segments JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "            chapters JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "            transcript TEXT NOT NULL DEFAULT '',\n"
 "            exit_questions JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 '            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            progress SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),\n'
 "            voice_a TEXT NOT NULL DEFAULT '',\n"
 "            voice_b TEXT NOT NULL DEFAULT '',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            completed_at TIMESTAMPTZ\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_audio_lessons_updated ON audio_lessons (updated_at DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_audio_lessons_status ON audio_lessons (status)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS language_drill_attempts (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 "            language TEXT NOT NULL DEFAULT 'es',\n"
 "            level TEXT NOT NULL DEFAULT '',\n"
 "            scenario TEXT NOT NULL DEFAULT '',\n"
 "            learner_text TEXT NOT NULL DEFAULT '',\n"
 "            reply_text TEXT NOT NULL DEFAULT '',\n"
 "            correction JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            gloss TEXT NOT NULL DEFAULT '',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_language_drill_attempts_lang ON language_drill_attempts '
 '(language, created_at DESC)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS goal_space_collections (\n'
 '            goal_space_id BIGINT NOT NULL REFERENCES goal_spaces(id) ON DELETE CASCADE,\n'
 '            collection_id BIGINT NOT NULL REFERENCES document_collections(id) ON DELETE '
 'CASCADE,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (goal_space_id, collection_id)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_goal_space_collections_collection ON goal_space_collections '
 '(collection_id)',
 "CREATE INDEX IF NOT EXISTS idx_documents_fts ON documents USING GIN (to_tsvector('english', "
 "coalesce(filename, '') || ' ' || coalesce(text, '')))",
 'CREATE INDEX IF NOT EXISTS idx_notes_sheets_fts ON notes_sheets USING GIN '
 "(to_tsvector('english', coalesce(title, '') || ' ' || coalesce(subtitle, '')))",
 "CREATE INDEX IF NOT EXISTS idx_diagrams_fts ON diagrams USING GIN (to_tsvector('english', "
 "coalesce(title, '') || ' ' || coalesce(prompt, '') || ' ' || coalesce(source_label, '')))",
 "CREATE INDEX IF NOT EXISTS idx_messages_fts ON messages USING GIN (to_tsvector('english', "
 "coalesce(content, '')))",
 '\n'
 '        CREATE TABLE IF NOT EXISTS share_links (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            token_hash TEXT NOT NULL UNIQUE,\n'
 "            kind TEXT NOT NULL CHECK (kind IN ('note','diagram','explain_back')),\n"
 '            item_id BIGINT NOT NULL,\n'
 '            expires_at TIMESTAMPTZ,\n'
 '            revoked_at TIMESTAMPTZ,\n'
 '            view_count INTEGER NOT NULL DEFAULT 0,\n'
 '            last_viewed_at TIMESTAMPTZ,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_share_links_kind_item ON share_links (kind, item_id)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS report_shares (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            token_hash TEXT NOT NULL UNIQUE,\n'
 '            days SMALLINT NOT NULL DEFAULT 30 CHECK (days IN (7,30,90)),\n'
 '            goal_space_id BIGINT REFERENCES goal_spaces(id) ON DELETE SET NULL,\n'
 '            include_reflection BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '            redact_name BOOLEAN NOT NULL DEFAULT TRUE,\n'
 '            expires_at TIMESTAMPTZ NOT NULL,\n'
 '            revoked_at TIMESTAMPTZ,\n'
 '            view_count INTEGER NOT NULL DEFAULT 0,\n'
 '            last_viewed_at TIMESTAMPTZ,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_report_shares_goal ON report_shares (goal_space_id)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS api_tokens (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            prefix TEXT NOT NULL UNIQUE,\n'
 '            token_hash TEXT NOT NULL UNIQUE,\n'
 "            name TEXT NOT NULL DEFAULT '',\n"
 "            scopes TEXT[] NOT NULL DEFAULT ARRAY['read','chat','review','write','automation'],\n"
 '            expires_at TIMESTAMPTZ,\n'
 '            last_used_at TIMESTAMPTZ,\n'
 '            revoked_at TIMESTAMPTZ,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_api_tokens_active ON api_tokens (revoked_at, expires_at)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS webhook_deliveries (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            webhook_id BIGINT NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,\n'
 '            event_name TEXT NOT NULL,\n'
 '            dedupe_key TEXT,\n'
 "            payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN "
 "('pending','delivered','failed','dead')),\n"
 '            http_status INTEGER,\n'
 "            error TEXT NOT NULL DEFAULT '',\n"
 '            attempts INTEGER NOT NULL DEFAULT 0,\n'
 '            max_attempts INTEGER NOT NULL DEFAULT 5,\n'
 '            next_attempt_at TIMESTAMPTZ,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            delivered_at TIMESTAMPTZ\n'
 '        )\n'
 '        ',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_webhook_deliveries_dedupe ON webhook_deliveries '
 '(webhook_id, dedupe_key) WHERE dedupe_key IS NOT NULL',
 'CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_retry ON webhook_deliveries (status, '
 'next_attempt_at)',
 'CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_hook ON webhook_deliveries (webhook_id, '
 'created_at DESC)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS event_marks (\n'
 '            kind TEXT NOT NULL,\n'
 '            dedupe_key TEXT NOT NULL,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (kind, dedupe_key)\n'
 '        )\n'
 '        ',
 '\n'
 '        CREATE TABLE IF NOT EXISTS busy_blocks (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            uid TEXT NOT NULL UNIQUE,\n'
 '            starts_at TIMESTAMPTZ NOT NULL,\n'
 '            ends_at TIMESTAMPTZ NOT NULL,\n'
 '            all_day BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "            source TEXT NOT NULL DEFAULT 'ics_import',\n"
 '            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_busy_blocks_time ON busy_blocks (starts_at, ends_at)',
 "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'ics'",
 'ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS external_id TEXT',
 'ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS failure_count INTEGER NOT NULL DEFAULT 0',
 'ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS next_fetch_at TIMESTAMPTZ',
 "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT ''")


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
