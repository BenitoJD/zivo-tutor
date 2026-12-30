"""Frozen v18 tenant baseline schema (all core workspace tables and indexes)."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0018'
down_revision = None
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '    CREATE TABLE IF NOT EXISTS chat_sessions (\n'
 '        id TEXT PRIMARY KEY,\n'
 "        title TEXT NOT NULL DEFAULT 'New chat',\n"
 '        title_auto BOOLEAN NOT NULL DEFAULT TRUE,\n'
 "        preview TEXT NOT NULL DEFAULT '',\n"
 '        message_count INTEGER NOT NULL DEFAULT 0,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 "        metadata JSONB NOT NULL DEFAULT '{}'::jsonb\n"
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS messages (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,\n'
 '        turn_index INTEGER NOT NULL,\n'
 "        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),\n"
 "        content TEXT NOT NULL DEFAULT '',\n"
 '        quiz JSONB,\n'
 '        diagram TEXT,\n'
 '        diagram_engine TEXT,\n'
 '        diagram_job TEXT,\n'
 '        reasoning_effort TEXT,\n'
 "        attachments JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "        sources JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "        blocks JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "        code_reviews JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        dictation JSONB,\n'
 '        llm_runner TEXT,\n'
 '        usage JSONB,\n'
 '        quiz_answer SMALLINT CHECK (quiz_answer IS NULL OR (quiz_answer >= 0 AND quiz_answer <= '
 '3)),\n'
 '        quiz_answered_at TIMESTAMPTZ,\n'
 "        context_refs JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS saved_selections (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        session_id TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,\n'
 '        source_message_id BIGINT REFERENCES messages(id) ON DELETE SET NULL,\n'
 "        action TEXT NOT NULL DEFAULT 'note',\n"
 "        source TEXT NOT NULL DEFAULT 'reply',\n"
 '        quote TEXT NOT NULL,\n'
 "        note TEXT NOT NULL DEFAULT '',\n"
 "        context JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "        result JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS writing_reviews (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        fingerprint TEXT NOT NULL UNIQUE,\n'
 '        message_count INTEGER NOT NULL DEFAULT 0,\n'
 '        result JSONB NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS learner_profile (\n'
 '        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),\n'
 "        name TEXT NOT NULL DEFAULT '',\n"
 "        location TEXT NOT NULL DEFAULT '',\n"
 "        profession TEXT NOT NULL DEFAULT '',\n"
 "        about TEXT NOT NULL DEFAULT '',\n"
 '        onboarded BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS learner_memories (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        text TEXT NOT NULL,\n'
 "        kind TEXT NOT NULL DEFAULT 'fact',\n"
 "        source TEXT NOT NULL DEFAULT 'chat',\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS review_items (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        item_key TEXT NOT NULL UNIQUE,\n'
 "        kind TEXT NOT NULL CHECK (kind IN ('quiz', 'flashcard')),\n"
 '        source_session_id TEXT REFERENCES chat_sessions(id) ON DELETE CASCADE,\n'
 '        source_message_id BIGINT REFERENCES messages(id) ON DELETE CASCADE,\n'
 '        source_selection_id BIGINT REFERENCES saved_selections(id) ON DELETE CASCADE,\n'
 '        block_index INTEGER,\n'
 '        card_index INTEGER,\n'
 "        topic TEXT NOT NULL DEFAULT '',\n"
 '        prompt TEXT NOT NULL,\n'
 "        answer_text TEXT NOT NULL DEFAULT '',\n"
 '        options JSONB,\n'
 '        answer SMALLINT,\n'
 "        explanation TEXT NOT NULL DEFAULT '',\n"
 '        due_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        interval_days DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '        ease DOUBLE PRECISION NOT NULL DEFAULT 2.5,\n'
 '        reps INTEGER NOT NULL DEFAULT 0,\n'
 '        lapses INTEGER NOT NULL DEFAULT 0,\n'
 '        streak INTEGER NOT NULL DEFAULT 0,\n'
 '        last_grade TEXT,\n'
 '        last_result SMALLINT,\n'
 '        last_reviewed_at TIMESTAMPTZ,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS review_attempts (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        item_id BIGINT NOT NULL REFERENCES review_items(id) ON DELETE CASCADE,\n'
 '        item_kind TEXT NOT NULL,\n'
 '        session_id TEXT,\n'
 '        selected SMALLINT,\n'
 '        is_correct BOOLEAN,\n'
 '        grade TEXT NOT NULL,\n'
 '        elapsed_ms INTEGER NOT NULL DEFAULT 0,\n'
 '        reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS review_sync_state (\n'
 '        id SMALLINT PRIMARY KEY CHECK (id = 1),\n'
 '        backfilled_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_review_items_due ON review_items (due_at ASC, id ASC)',
 'CREATE INDEX IF NOT EXISTS idx_review_items_source_message ON review_items (source_message_id)',
 'CREATE INDEX IF NOT EXISTS idx_review_items_source_session ON review_items (source_session_id, '
 'block_index, card_index)',
 'CREATE INDEX IF NOT EXISTS idx_review_attempts_item ON review_attempts (item_id, reviewed_at '
 'DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_review_attempts_reviewed ON review_attempts (reviewed_at DESC, id '
 'DESC)',
 'CREATE INDEX IF NOT EXISTS idx_messages_session_turn ON messages (session_id, turn_index, id)',
 'CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions (updated_at DESC, '
 'created_at DESC)',
 'CREATE INDEX IF NOT EXISTS idx_writing_reviews_created ON writing_reviews (created_at DESC, id '
 'DESC)',
 'CREATE INDEX IF NOT EXISTS idx_learner_memories_created ON learner_memories (created_at DESC, id '
 'DESC)',
 'ALTER TABLE messages ADD COLUMN IF NOT EXISTS quiz_answer SMALLINT',
 'ALTER TABLE messages ADD COLUMN IF NOT EXISTS quiz_answered_at TIMESTAMPTZ',
 "ALTER TABLE messages ADD COLUMN IF NOT EXISTS sources JSONB NOT NULL DEFAULT '[]'::jsonb",
 "ALTER TABLE messages ADD COLUMN IF NOT EXISTS blocks JSONB NOT NULL DEFAULT '[]'::jsonb",
 "ALTER TABLE messages ADD COLUMN IF NOT EXISTS code_reviews JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE messages ADD COLUMN IF NOT EXISTS dictation JSONB',
 'ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMPTZ',
 'ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS parent_session_id TEXT',
 'ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS fork_turn_index INTEGER',
 "ALTER TABLE messages ADD COLUMN IF NOT EXISTS practice_states JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS confidence TEXT',
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS hints_used SMALLINT NOT NULL DEFAULT 0',
 "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS hints JSONB NOT NULL DEFAULT '[]'::jsonb",
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS last_confidence TEXT',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS hints_revealed SMALLINT NOT NULL DEFAULT 0',
 "ALTER TABLE learner_profile ADD COLUMN IF NOT EXISTS prefs JSONB NOT NULL DEFAULT '{}'::jsonb",
 '\n'
 '    CREATE TABLE IF NOT EXISTS goal_spaces (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        name TEXT NOT NULL,\n'
 "        description TEXT NOT NULL DEFAULT '',\n"
 "        target_date TEXT NOT NULL DEFAULT '',\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS goal_space_id BIGINT REFERENCES '
 'goal_spaces(id) ON DELETE SET NULL',
 '\n'
 '    CREATE TABLE IF NOT EXISTS app_settings (\n'
 '        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),\n'
 '        history_retention_days INTEGER NOT NULL DEFAULT 0 CHECK (history_retention_days >= 0),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS document_collections (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        name TEXT NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_document_collections_name ON document_collections '
 '(lower(name))',
 '\n'
 '    CREATE TABLE IF NOT EXISTS documents (\n'
 '        id TEXT PRIMARY KEY,\n'
 '        sha256 TEXT NOT NULL UNIQUE,\n'
 '        filename TEXT NOT NULL,\n'
 "        mime TEXT NOT NULL DEFAULT '',\n"
 "        format TEXT NOT NULL DEFAULT '',\n"
 '        bytes BIGINT NOT NULL DEFAULT 0,\n'
 '        chars INTEGER NOT NULL DEFAULT 0,\n'
 '        truncated BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "        text TEXT NOT NULL DEFAULT '',\n"
 "        meta JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        collection_id BIGINT REFERENCES document_collections(id) ON DELETE SET NULL,\n'
 '        pinned BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "        source TEXT NOT NULL DEFAULT 'upload',\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        use_count INTEGER NOT NULL DEFAULT 0\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_documents_last_used ON documents (last_used_at ASC)',
 'CREATE INDEX IF NOT EXISTS idx_documents_collection ON documents (collection_id)',
 'CREATE INDEX IF NOT EXISTS idx_documents_created ON documents (created_at DESC)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS session_documents (\n'
 '        session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,\n'
 '        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,\n'
 '        added_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (session_id, document_id)\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS quiz_packs (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 "        title TEXT NOT NULL DEFAULT 'Quiz pack',\n"
 "        topic TEXT NOT NULL DEFAULT 'General',\n"
 "        source_name TEXT NOT NULL DEFAULT '',\n"
 "        status TEXT NOT NULL DEFAULT 'ready',\n"
 '        item_count INTEGER NOT NULL DEFAULT 0,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS question_bank (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        fingerprint TEXT NOT NULL UNIQUE,\n'
 "        kind TEXT NOT NULL DEFAULT 'quiz',\n"
 "        topic TEXT NOT NULL DEFAULT 'General',\n"
 '        prompt TEXT NOT NULL,\n'
 '        options JSONB,\n'
 '        answer SMALLINT,\n'
 "        explanation TEXT NOT NULL DEFAULT '',\n"
 "        answer_text TEXT NOT NULL DEFAULT '',\n"
 "        source TEXT NOT NULL DEFAULT 'chat',\n"
 '        source_session_id TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,\n'
 '        pack_id BIGINT REFERENCES quiz_packs(id) ON DELETE SET NULL,\n'
 "        tags JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_question_bank_created ON question_bank (created_at DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_question_bank_topic ON question_bank (topic)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS exam_sessions (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        session_id TEXT,\n'
 "        title TEXT NOT NULL DEFAULT 'Mock exam',\n"
 "        status TEXT NOT NULL DEFAULT 'active',\n"
 '        time_limit_sec INTEGER NOT NULL DEFAULT 900,\n'
 '        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        deadline_at TIMESTAMPTZ NOT NULL,\n'
 '        submitted_at TIMESTAMPTZ,\n'
 '        score JSONB,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS exam_items (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        exam_id BIGINT NOT NULL REFERENCES exam_sessions(id) ON DELETE CASCADE,\n'
 '        ord INTEGER NOT NULL,\n'
 '        bank_id BIGINT REFERENCES question_bank(id) ON DELETE SET NULL,\n'
 "        topic TEXT NOT NULL DEFAULT '',\n"
 '        prompt TEXT NOT NULL,\n'
 '        options JSONB,\n'
 '        answer SMALLINT,\n'
 "        explanation TEXT NOT NULL DEFAULT '',\n"
 '        response SMALLINT,\n'
 '        is_correct BOOLEAN,\n'
 '        answered_at TIMESTAMPTZ,\n'
 '        elapsed_ms INTEGER,\n'
 '        flagged BOOLEAN NOT NULL DEFAULT FALSE\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_exam_items_exam ON exam_items (exam_id, ord)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS study_plan_items (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        title TEXT NOT NULL,\n'
 "        topic TEXT NOT NULL DEFAULT '',\n"
 "        kind TEXT NOT NULL DEFAULT 'session',\n"
 '        starts_at TIMESTAMPTZ,\n'
 '        duration_min INTEGER NOT NULL DEFAULT 30,\n'
 '        due_date DATE,\n'
 "        notes TEXT NOT NULL DEFAULT '',\n"
 "        source TEXT NOT NULL DEFAULT 'manual',\n"
 '        done BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS lms_feeds (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        name TEXT NOT NULL,\n'
 '        url TEXT NOT NULL,\n'
 '        enabled BOOLEAN NOT NULL DEFAULT TRUE,\n'
 '        etag TEXT,\n'
 '        last_fetched_at TIMESTAMPTZ,\n'
 '        last_status TEXT,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS lms_events (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        feed_id BIGINT NOT NULL REFERENCES lms_feeds(id) ON DELETE CASCADE,\n'
 '        uid TEXT NOT NULL,\n'
 '        title TEXT NOT NULL,\n'
 '        starts_at TIMESTAMPTZ,\n'
 '        ends_at TIMESTAMPTZ,\n'
 '        all_day BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "        description TEXT NOT NULL DEFAULT '',\n"
 "        location TEXT NOT NULL DEFAULT '',\n"
 '        fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        UNIQUE (feed_id, uid)\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_lms_events_start ON lms_events (starts_at ASC)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS calendar_feed (\n'
 '        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),\n'
 '        token TEXT NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_messages_created ON messages (created_at ASC)',
 'CREATE INDEX IF NOT EXISTS idx_chat_sessions_pinned ON chat_sessions (pinned_at DESC NULLS LAST) '
 'WHERE pinned_at IS NOT NULL',
 'ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS question_bank_backfilled BOOLEAN NOT NULL '
 'DEFAULT FALSE',
 '\n'
 '    CREATE TABLE IF NOT EXISTS answer_cache (\n'
 '        cache_key TEXT PRIMARY KEY,\n'
 '        session_id TEXT,\n'
 "        question TEXT NOT NULL DEFAULT '',\n"
 '        reply TEXT NOT NULL,\n'
 '        quiz JSONB,\n'
 '        diagram TEXT,\n'
 '        diagram_engine TEXT,\n'
 '        blocks JSONB,\n'
 '        reasoning_effort TEXT,\n'
 '        source_hashes JSONB,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        hits INTEGER NOT NULL DEFAULT 0\n'
 '    )\n'
 '    ',
 'ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS digest_hour INTEGER NOT NULL DEFAULT 8',
 'ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS digest_minute INTEGER NOT NULL DEFAULT 30',
 'ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS plan_start_hour INTEGER NOT NULL DEFAULT 18',
 '\n'
 '    CREATE TABLE IF NOT EXISTS daily_tasks (\n'
 '        day DATE NOT NULL,\n'
 '        task_key TEXT NOT NULL,\n'
 '        done BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (day, task_key)\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS daily_state (\n'
 '        day DATE PRIMARY KEY,\n'
 '        repick_count INTEGER NOT NULL DEFAULT 0,\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS focus_sessions (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        plan_item_id BIGINT REFERENCES study_plan_items(id) ON DELETE SET NULL,\n'
 '        duration_min INTEGER NOT NULL DEFAULT 25,\n'
 '        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        ended_at TIMESTAMPTZ,\n'
 '        completed BOOLEAN NOT NULL DEFAULT FALSE,\n'
 "        note TEXT NOT NULL DEFAULT ''\n"
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS vocabulary_entries (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        term TEXT NOT NULL,\n'
 "        meaning TEXT NOT NULL DEFAULT '',\n"
 "        language TEXT NOT NULL DEFAULT 'en',\n"
 "        source TEXT NOT NULL DEFAULT 'manual',\n"
 '        source_session_id TEXT,\n'
 '        source_message_id BIGINT,\n'
 '        document_id TEXT,\n'
 '        due_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        interval_days DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '        ease DOUBLE PRECISION NOT NULL DEFAULT 2.5,\n'
 '        reps INTEGER NOT NULL DEFAULT 0,\n'
 '        lapses INTEGER NOT NULL DEFAULT 0,\n'
 '        streak INTEGER NOT NULL DEFAULT 0,\n'
 '        last_grade TEXT,\n'
 '        last_result SMALLINT,\n'
 '        last_reviewed_at TIMESTAMPTZ,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'DROP INDEX IF EXISTS idx_vocabulary_term_lower',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_vocabulary_term_lang_lower ON vocabulary_entries '
 '(lower(term), lower(language))',
 'CREATE INDEX IF NOT EXISTS idx_vocabulary_due ON vocabulary_entries (due_at ASC, id ASC)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS webhook_endpoints (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        url TEXT NOT NULL,\n'
 '        events JSONB NOT NULL DEFAULT '
 '\'["turn_finished","review_due","backup_done","diagram_finished"]\'::jsonb,\n'
 "        secret TEXT NOT NULL DEFAULT '',\n"
 '        enabled BOOLEAN NOT NULL DEFAULT TRUE,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS dictation_vocab (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        wrong TEXT NOT NULL,\n'
 '        "right" TEXT NOT NULL,\n'
 '        hits INTEGER NOT NULL DEFAULT 1,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_dictation_vocab_wrong_lower ON dictation_vocab '
 '(lower(wrong))',
 '\n'
 '    CREATE TABLE IF NOT EXISTS session_recaps (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        session_id TEXT,\n'
 "        title TEXT NOT NULL DEFAULT 'Session recap',\n"
 "        transcript TEXT NOT NULL DEFAULT '',\n"
 "        structured JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '        wpm INTEGER NOT NULL DEFAULT 0,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS weekly_reviews (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        goal_space_id BIGINT REFERENCES goal_spaces(id) ON DELETE SET NULL,\n'
 '        week_start DATE NOT NULL,\n'
 '        confidence INTEGER NOT NULL DEFAULT 3 CHECK (confidence >= 1 AND confidence <= 5),\n'
 "        reflection TEXT NOT NULL DEFAULT '',\n"
 "        missed_items JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 '        plan_summary JSONB,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 "ALTER TABLE messages ADD COLUMN IF NOT EXISTS context_refs JSONB NOT NULL DEFAULT '[]'::jsonb",
 'ALTER TABLE review_items ALTER COLUMN source_session_id DROP NOT NULL',
 'ALTER TABLE review_items ALTER COLUMN source_message_id DROP NOT NULL',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS source_selection_id BIGINT REFERENCES '
 'saved_selections(id) ON DELETE CASCADE',
 'CREATE INDEX IF NOT EXISTS idx_review_items_source_selection ON review_items '
 '(source_selection_id)',
 'CREATE INDEX IF NOT EXISTS idx_saved_selections_created ON saved_selections (created_at DESC, id '
 'DESC)',
 'CREATE INDEX IF NOT EXISTS idx_saved_selections_session ON saved_selections (session_id, '
 'created_at DESC)',
 'CREATE INDEX IF NOT EXISTS idx_saved_selections_message ON saved_selections (source_message_id)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS notes_sheets (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 "        title TEXT NOT NULL DEFAULT 'Untitled notes',\n"
 "        subtitle TEXT NOT NULL DEFAULT '',\n"
 "        source_kind TEXT NOT NULL DEFAULT 'text',\n"
 "        source_label TEXT NOT NULL DEFAULT '',\n"
 "        source_url TEXT NOT NULL DEFAULT '',\n"
 '        source_document_id TEXT,\n'
 "        mode TEXT NOT NULL DEFAULT 'detailed',\n"
 "        style TEXT NOT NULL DEFAULT 'student',\n"
 "        paper TEXT NOT NULL DEFAULT 'ruled',\n"
 "        kind TEXT NOT NULL DEFAULT 'notes',\n"
 "        content JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_notes_sheets_updated ON notes_sheets (updated_at DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_notes_sheets_kind ON notes_sheets (kind, updated_at DESC)',
 '\n'
 '    CREATE TABLE IF NOT EXISTS diagrams (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 "        title TEXT NOT NULL DEFAULT 'Untitled diagram',\n"
 "        diagram_type TEXT NOT NULL DEFAULT 'architecture',\n"
 "        preset TEXT NOT NULL DEFAULT 'classic',\n"
 "        prompt TEXT NOT NULL DEFAULT '',\n"
 "        source_kind TEXT NOT NULL DEFAULT 'prompt',\n"
 "        source_label TEXT NOT NULL DEFAULT '',\n"
 "        source_ref TEXT NOT NULL DEFAULT '',\n"
 "        spec JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_diagrams_updated ON diagrams (updated_at DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_diagrams_type ON diagrams (diagram_type, updated_at DESC)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
