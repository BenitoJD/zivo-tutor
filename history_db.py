#!/usr/bin/env python3
"""PostgreSQL persistence for Zivo conversation history.

Database layout (created automatically on first use, or via ``python3 history_db.py init``):

  chat_sessions  one row per conversation: id, title, preview, message_count,
                 created_at, updated_at, metadata (last_effort, last_diagram_turn, pending_notes)
  messages       every user / assistant turn in order: content, quiz JSONB, diagram SVG,
                 diagram_engine, diagram_job, reasoning_effort, attachments JSONB,
                 sources JSONB (web sources cited by an assistant reply), blocks JSONB
                 (study blocks: flowchart, mindmap, timeline, compare, terms, steps,
                 flashcards, codereview), followups JSONB (2-3 suggested next
                 questions from the assistant reply), code_reviews JSONB (per-block learner state
                 for code review blocks: marked lines, explanation, status, reason,
                 attempts keyed by study block index), dictation JSONB (speech speed
                 stats for a spoken user turn: wpm, words, audio_sec, finish_sec),
                 llm_runner, usage JSONB, quiz_answer, created_at
  writing_reviews  cached Writing coach reviews keyed by a fingerprint of the
                 selected learner messages: result JSONB, message_count, created_at
  learner_profile  single-row learner profile for system memory: name, location,
                 profession, about, onboarded, created_at, updated_at
  learner_memories durable facts/preferences/goals Zivo remembers across chats:
                 text, kind, source (chat / manual), created_at, updated_at
  review_items   learning ledger items materialized from stored quick checks and
                 flashcard blocks: durable identity, topic, question/options/answer or
                 front/back, and deterministic spaced-repetition state (due_at, interval,
                 ease, reps, lapses, streak, last_grade, last_result)
  review_attempts append-only attempt log for every in-chat quiz pick, review-room quiz
                 answer and flashcard self-rating (selected, is_correct, grade, timing)

Connection string: ``ZIVO_DATABASE_URL`` (or ``DATABASE_URL``) if set, otherwise the local
Unix-socket database ``postgresql:///zivo_tutor`` (current OS user, no password).
The app keeps working if Postgres is down (calls raise; handlers catch and log), while
history endpoints return a clear 503. All helper functions are thread-safe: each call
opens its own short-lived connection (local socket) and the schema is initialised once.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import math
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import learner_style
import review_scheduler
import habits
import vocab
import speech_packs
import event_hub
import dictation_vocab
import recap
import llm_models
import tenant
import selection_actions

DEFAULT_DATABASE_URL = "postgresql:///zivo_tutor"
SCHEMA_VERSION = 33
DOC_MAX_ITEMS_DEFAULT = 200
DOC_MAX_CHARS_DEFAULT = 20_000_000
BLOCK_TYPES = ("flowchart", "mindmap", "timeline", "compare", "terms", "steps", "flashcards", "codereview", "cloze", "shortanswer", "worked", "graph", "sql", "mnemonic")
MAX_STORED_BLOCKS = 3
DICTATION_LOG_LIMIT = 60
LEARNER_MESSAGES_LIMIT = 80
WRITING_REVIEW_LIMIT = 20

_INIT_LOCK = threading.Lock()
_SCHEMA_READY = set()

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


def database_url() -> str:
    return (os.environ.get("ZIVO_DATABASE_URL") or os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL).strip()


def _raw_connect(schema: str = "public"):
    safe = schema if tenant.valid_schema(schema) else "public"
    try:
        import db_pool
        if db_pool.enabled():
            return db_pool.connect(database_url(), safe)
    except Exception as _pool_err:
        print('[db] pool unavailable (%r); using direct connection' % (_pool_err,), flush=True)
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(database_url(), connect_timeout=3, row_factory=dict_row,
                           options=("-c search_path=%s" % safe))


def _connect():
    schema = tenant.current_schema()
    _ensure_schema()
    return _raw_connect(schema)


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS chat_sessions (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT 'New chat',
        title_auto BOOLEAN NOT NULL DEFAULT TRUE,
        preview TEXT NOT NULL DEFAULT '',
        message_count INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id BIGSERIAL PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
        turn_index INTEGER NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL DEFAULT '',
        quiz JSONB,
        diagram TEXT,
        diagram_engine TEXT,
        diagram_job TEXT,
        reasoning_effort TEXT,
        attachments JSONB NOT NULL DEFAULT '[]'::jsonb,
        sources JSONB NOT NULL DEFAULT '[]'::jsonb,
        blocks JSONB NOT NULL DEFAULT '[]'::jsonb,
        code_reviews JSONB NOT NULL DEFAULT '{}'::jsonb,
        dictation JSONB,
        llm_runner TEXT,
        usage JSONB,
        quiz_answer SMALLINT CHECK (quiz_answer IS NULL OR (quiz_answer >= 0 AND quiz_answer <= 3)),
        quiz_answered_at TIMESTAMPTZ,
        context_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS saved_selections (
        id BIGSERIAL PRIMARY KEY,
        session_id TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,
        source_message_id BIGINT REFERENCES messages(id) ON DELETE SET NULL,
        action TEXT NOT NULL DEFAULT 'note',
        source TEXT NOT NULL DEFAULT 'reply',
        quote TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        context JSONB NOT NULL DEFAULT '{}'::jsonb,
        result JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS writing_reviews (
        id BIGSERIAL PRIMARY KEY,
        fingerprint TEXT NOT NULL UNIQUE,
        message_count INTEGER NOT NULL DEFAULT 0,
        result JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS learner_profile (
        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        name TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        profession TEXT NOT NULL DEFAULT '',
        about TEXT NOT NULL DEFAULT '',
        onboarded BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS learner_memories (
        id BIGSERIAL PRIMARY KEY,
        text TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'fact',
        source TEXT NOT NULL DEFAULT 'chat',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_items (
        id BIGSERIAL PRIMARY KEY,
        item_key TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL CHECK (kind IN ('quiz', 'flashcard')),
        source_session_id TEXT REFERENCES chat_sessions(id) ON DELETE CASCADE,
        source_message_id BIGINT REFERENCES messages(id) ON DELETE CASCADE,
        source_selection_id BIGINT REFERENCES saved_selections(id) ON DELETE CASCADE,
        block_index INTEGER,
        card_index INTEGER,
        topic TEXT NOT NULL DEFAULT '',
        prompt TEXT NOT NULL,
        answer_text TEXT NOT NULL DEFAULT '',
        options JSONB,
        answer SMALLINT,
        explanation TEXT NOT NULL DEFAULT '',
        due_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        interval_days DOUBLE PRECISION NOT NULL DEFAULT 0,
        ease DOUBLE PRECISION NOT NULL DEFAULT 2.5,
        reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0,
        streak INTEGER NOT NULL DEFAULT 0,
        last_grade TEXT,
        last_result SMALLINT,
        last_reviewed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_attempts (
        id BIGSERIAL PRIMARY KEY,
        item_id BIGINT NOT NULL REFERENCES review_items(id) ON DELETE CASCADE,
        item_kind TEXT NOT NULL,
        session_id TEXT,
        selected SMALLINT,
        is_correct BOOLEAN,
        grade TEXT NOT NULL,
        elapsed_ms INTEGER NOT NULL DEFAULT 0,
        reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_sync_state (
        id SMALLINT PRIMARY KEY CHECK (id = 1),
        backfilled_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_review_items_due ON review_items (due_at ASC, id ASC)",
    "CREATE INDEX IF NOT EXISTS idx_review_items_source_message ON review_items (source_message_id)",
    "CREATE INDEX IF NOT EXISTS idx_review_items_source_session ON review_items (source_session_id, block_index, card_index)",
    "CREATE INDEX IF NOT EXISTS idx_review_attempts_item ON review_attempts (item_id, reviewed_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_review_attempts_reviewed ON review_attempts (reviewed_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_session_turn ON messages (session_id, turn_index, id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions (updated_at DESC, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_writing_reviews_created ON writing_reviews (created_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_learner_memories_created ON learner_memories (created_at DESC, id DESC)",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS quiz_answer SMALLINT",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS quiz_answered_at TIMESTAMPTZ",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS sources JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS blocks JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS code_reviews JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS dictation JSONB",
    # ── Schema v9 additions: pins/forks, practice blocks, hints, library, banks, exams, planner ──
    "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMPTZ",
    "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS parent_session_id TEXT",
    "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS fork_turn_index INTEGER",
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS practice_states JSONB NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS confidence TEXT",
    "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS hints_used SMALLINT NOT NULL DEFAULT 0",
    "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS hints JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS last_confidence TEXT",
    "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS hints_revealed SMALLINT NOT NULL DEFAULT 0",
    "ALTER TABLE learner_profile ADD COLUMN IF NOT EXISTS prefs JSONB NOT NULL DEFAULT '{}'::jsonb",
    """
    CREATE TABLE IF NOT EXISTS goal_spaces (
        id BIGSERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        target_date TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS goal_space_id BIGINT REFERENCES goal_spaces(id) ON DELETE SET NULL",
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        history_retention_days INTEGER NOT NULL DEFAULT 0 CHECK (history_retention_days >= 0),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS document_collections (
        id BIGSERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_document_collections_name ON document_collections (lower(name))",
    """
    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY,
        sha256 TEXT NOT NULL UNIQUE,
        filename TEXT NOT NULL,
        mime TEXT NOT NULL DEFAULT '',
        format TEXT NOT NULL DEFAULT '',
        bytes BIGINT NOT NULL DEFAULT 0,
        chars INTEGER NOT NULL DEFAULT 0,
        truncated BOOLEAN NOT NULL DEFAULT FALSE,
        text TEXT NOT NULL DEFAULT '',
        meta JSONB NOT NULL DEFAULT '{}'::jsonb,
        collection_id BIGINT REFERENCES document_collections(id) ON DELETE SET NULL,
        pinned BOOLEAN NOT NULL DEFAULT FALSE,
        source TEXT NOT NULL DEFAULT 'upload',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        use_count INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_documents_last_used ON documents (last_used_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_documents_collection ON documents (collection_id)",
    "CREATE INDEX IF NOT EXISTS idx_documents_created ON documents (created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS session_documents (
        session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (session_id, document_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS quiz_packs (
        id BIGSERIAL PRIMARY KEY,
        title TEXT NOT NULL DEFAULT 'Quiz pack',
        topic TEXT NOT NULL DEFAULT 'General',
        source_name TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'ready',
        item_count INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS question_bank (
        id BIGSERIAL PRIMARY KEY,
        fingerprint TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL DEFAULT 'quiz',
        topic TEXT NOT NULL DEFAULT 'General',
        prompt TEXT NOT NULL,
        options JSONB,
        answer SMALLINT,
        explanation TEXT NOT NULL DEFAULT '',
        answer_text TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'chat',
        source_session_id TEXT REFERENCES chat_sessions(id) ON DELETE SET NULL,
        pack_id BIGINT REFERENCES quiz_packs(id) ON DELETE SET NULL,
        tags JSONB NOT NULL DEFAULT '[]'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_question_bank_created ON question_bank (created_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_question_bank_topic ON question_bank (topic)",
    """
    CREATE TABLE IF NOT EXISTS exam_sessions (
        id BIGSERIAL PRIMARY KEY,
        session_id TEXT,
        title TEXT NOT NULL DEFAULT 'Mock exam',
        status TEXT NOT NULL DEFAULT 'active',
        time_limit_sec INTEGER NOT NULL DEFAULT 900,
        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        deadline_at TIMESTAMPTZ NOT NULL,
        submitted_at TIMESTAMPTZ,
        score JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS exam_items (
        id BIGSERIAL PRIMARY KEY,
        exam_id BIGINT NOT NULL REFERENCES exam_sessions(id) ON DELETE CASCADE,
        ord INTEGER NOT NULL,
        bank_id BIGINT REFERENCES question_bank(id) ON DELETE SET NULL,
        topic TEXT NOT NULL DEFAULT '',
        prompt TEXT NOT NULL,
        options JSONB,
        answer SMALLINT,
        explanation TEXT NOT NULL DEFAULT '',
        response SMALLINT,
        is_correct BOOLEAN,
        answered_at TIMESTAMPTZ,
        elapsed_ms INTEGER,
        flagged BOOLEAN NOT NULL DEFAULT FALSE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_exam_items_exam ON exam_items (exam_id, ord)",
    """
    CREATE TABLE IF NOT EXISTS study_plan_items (
        id BIGSERIAL PRIMARY KEY,
        title TEXT NOT NULL,
        topic TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'session',
        starts_at TIMESTAMPTZ,
        duration_min INTEGER NOT NULL DEFAULT 30,
        due_date DATE,
        notes TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'manual',
        done BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lms_feeds (
        id BIGSERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        etag TEXT,
        last_fetched_at TIMESTAMPTZ,
        last_status TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lms_events (
        id BIGSERIAL PRIMARY KEY,
        feed_id BIGINT NOT NULL REFERENCES lms_feeds(id) ON DELETE CASCADE,
        uid TEXT NOT NULL,
        title TEXT NOT NULL,
        starts_at TIMESTAMPTZ,
        ends_at TIMESTAMPTZ,
        all_day BOOLEAN NOT NULL DEFAULT FALSE,
        description TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (feed_id, uid)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_lms_events_start ON lms_events (starts_at ASC)",
    """
    CREATE TABLE IF NOT EXISTS calendar_feed (
        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        token TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_messages_created ON messages (created_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_chat_sessions_pinned ON chat_sessions (pinned_at DESC NULLS LAST) WHERE pinned_at IS NOT NULL",
    "ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS question_bank_backfilled BOOLEAN NOT NULL DEFAULT FALSE",
    """
    CREATE TABLE IF NOT EXISTS answer_cache (
        cache_key TEXT PRIMARY KEY,
        session_id TEXT,
        question TEXT NOT NULL DEFAULT '',
        reply TEXT NOT NULL,
        quiz JSONB,
        diagram TEXT,
        diagram_engine TEXT,
        blocks JSONB,
        reasoning_effort TEXT,
        source_hashes JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        hits INTEGER NOT NULL DEFAULT 0
    )
    """,
    "ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS digest_hour INTEGER NOT NULL DEFAULT 8",
    "ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS digest_minute INTEGER NOT NULL DEFAULT 30",
    "ALTER TABLE app_settings ADD COLUMN IF NOT EXISTS plan_start_hour INTEGER NOT NULL DEFAULT 18",
    """
    CREATE TABLE IF NOT EXISTS daily_tasks (
        day DATE NOT NULL,
        task_key TEXT NOT NULL,
        done BOOLEAN NOT NULL DEFAULT FALSE,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (day, task_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_state (
        day DATE PRIMARY KEY,
        repick_count INTEGER NOT NULL DEFAULT 0,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS focus_sessions (
        id BIGSERIAL PRIMARY KEY,
        plan_item_id BIGINT REFERENCES study_plan_items(id) ON DELETE SET NULL,
        duration_min INTEGER NOT NULL DEFAULT 25,
        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        ended_at TIMESTAMPTZ,
        completed BOOLEAN NOT NULL DEFAULT FALSE,
        note TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vocabulary_entries (
        id BIGSERIAL PRIMARY KEY,
        term TEXT NOT NULL,
        meaning TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT 'en',
        source TEXT NOT NULL DEFAULT 'manual',
        source_session_id TEXT,
        source_message_id BIGINT,
        document_id TEXT,
        due_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        interval_days DOUBLE PRECISION NOT NULL DEFAULT 0,
        ease DOUBLE PRECISION NOT NULL DEFAULT 2.5,
        reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0,
        streak INTEGER NOT NULL DEFAULT 0,
        last_grade TEXT,
        last_result SMALLINT,
        last_reviewed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "DROP INDEX IF EXISTS idx_vocabulary_term_lower",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_vocabulary_term_lang_lower ON vocabulary_entries (lower(term), lower(language))",
    "CREATE INDEX IF NOT EXISTS idx_vocabulary_due ON vocabulary_entries (due_at ASC, id ASC)",
    """
    CREATE TABLE IF NOT EXISTS webhook_endpoints (
        id BIGSERIAL PRIMARY KEY,
        url TEXT NOT NULL,
        events JSONB NOT NULL DEFAULT '["turn_finished","review_due","backup_done","diagram_finished"]'::jsonb,
        secret TEXT NOT NULL DEFAULT '',
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dictation_vocab (
        id BIGSERIAL PRIMARY KEY,
        wrong TEXT NOT NULL,
        "right" TEXT NOT NULL,
        hits INTEGER NOT NULL DEFAULT 1,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_dictation_vocab_wrong_lower ON dictation_vocab (lower(wrong))",
    """
    CREATE TABLE IF NOT EXISTS session_recaps (
        id BIGSERIAL PRIMARY KEY,
        session_id TEXT,
        title TEXT NOT NULL DEFAULT 'Session recap',
        transcript TEXT NOT NULL DEFAULT '',
        structured JSONB NOT NULL DEFAULT '{}'::jsonb,
        duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
        wpm INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS weekly_reviews (
        id BIGSERIAL PRIMARY KEY,
        goal_space_id BIGINT REFERENCES goal_spaces(id) ON DELETE SET NULL,
        week_start DATE NOT NULL,
        confidence INTEGER NOT NULL DEFAULT 3 CHECK (confidence >= 1 AND confidence <= 5),
        reflection TEXT NOT NULL DEFAULT '',
        missed_items JSONB NOT NULL DEFAULT '[]'::jsonb,
        plan_summary JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    # ── Schema v16 additions: selection toolbar quotes, saved notes and standalone decks ──
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS context_refs JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE review_items ALTER COLUMN source_session_id DROP NOT NULL",
    "ALTER TABLE review_items ALTER COLUMN source_message_id DROP NOT NULL",
    "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS source_selection_id BIGINT REFERENCES saved_selections(id) ON DELETE CASCADE",
    "CREATE INDEX IF NOT EXISTS idx_review_items_source_selection ON review_items (source_selection_id)",
    "CREATE INDEX IF NOT EXISTS idx_saved_selections_created ON saved_selections (created_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_saved_selections_session ON saved_selections (session_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_saved_selections_message ON saved_selections (source_message_id)",
    # ── Schema v17 additions: Notes studio sheets ──
    """
    CREATE TABLE IF NOT EXISTS notes_sheets (
        id BIGSERIAL PRIMARY KEY,
        title TEXT NOT NULL DEFAULT 'Untitled notes',
        subtitle TEXT NOT NULL DEFAULT '',
        source_kind TEXT NOT NULL DEFAULT 'text',
        source_label TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL DEFAULT '',
        source_document_id TEXT,
        mode TEXT NOT NULL DEFAULT 'detailed',
        style TEXT NOT NULL DEFAULT 'student',
        paper TEXT NOT NULL DEFAULT 'ruled',
        kind TEXT NOT NULL DEFAULT 'notes',
        content JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_notes_sheets_updated ON notes_sheets (updated_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_notes_sheets_kind ON notes_sheets (kind, updated_at DESC)",
    # ── Schema v18 additions: Diagrams studio ──
    """
    CREATE TABLE IF NOT EXISTS diagrams (
        id BIGSERIAL PRIMARY KEY,
        title TEXT NOT NULL DEFAULT 'Untitled diagram',
        diagram_type TEXT NOT NULL DEFAULT 'architecture',
        preset TEXT NOT NULL DEFAULT 'classic',
        prompt TEXT NOT NULL DEFAULT '',
        source_kind TEXT NOT NULL DEFAULT 'prompt',
        source_label TEXT NOT NULL DEFAULT '',
        source_ref TEXT NOT NULL DEFAULT '',
        spec JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_diagrams_updated ON diagrams (updated_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_diagrams_type ON diagrams (diagram_type, updated_at DESC)",
)


# ── Versioned schema waves ──────────────────────────────────────────────────
# Legacy frozen DDL constants retained for compatibility tests. Live schema
# upgrades now run through the Alembic revisions in migrations/ (schema_migrations.py);
# schema_state.version is kept in sync as a compatibility stamp for sharing/tokens.
_SCHEMA_WAVES = (
    (19, (
        # Review ledger coverage, exam stats and idempotency
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS card_type TEXT NOT NULL DEFAULT 'choice'",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fingerprint TEXT",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS leech BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS relearn_step SMALLINT NOT NULL DEFAULT 0",
        "CREATE INDEX IF NOT EXISTS idx_review_items_fingerprint ON review_items (fingerprint)",
        "CREATE INDEX IF NOT EXISTS idx_review_items_leech ON review_items (leech, relearn_step, due_at)",
        """DO $$
        DECLARE c record;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_kind_v19'
            ) THEN
                FOR c IN
                    SELECT conname FROM pg_constraint
                    WHERE conrelid = 'review_items'::regclass AND contype = 'c'
                      AND pg_get_constraintdef(oid) LIKE '%kind%'
                LOOP
                    EXECUTE format('ALTER TABLE review_items DROP CONSTRAINT %I', c.conname);
                END LOOP;
                ALTER TABLE review_items ADD CONSTRAINT review_items_kind_v19
                    CHECK (kind IN ('quiz','flashcard','cloze','shortanswer','worked','codereview','oral'));
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_relearn_step_check'
            ) THEN
                ALTER TABLE review_items ADD CONSTRAINT review_items_relearn_step_check
                    CHECK (relearn_step BETWEEN 0 AND 2);
            END IF;
        END $$""",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS response JSONB",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS detail JSONB NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS op_id TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_review_attempts_item_op ON review_attempts (item_id, op_id) WHERE op_id IS NOT NULL",
        "ALTER TABLE review_sync_state ADD COLUMN IF NOT EXISTS v19_backfilled_at TIMESTAMPTZ",
        "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS correct INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS wrong_counts JSONB NOT NULL DEFAULT '[0,0,0,0]'::jsonb",
        "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS last_attempted_at TIMESTAMPTZ",
        "ALTER TABLE exam_sessions ADD COLUMN IF NOT EXISTS shuffle BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE exam_sessions ADD COLUMN IF NOT EXISTS shuffle_seed BIGINT",
        "ALTER TABLE study_plan_items ADD COLUMN IF NOT EXISTS plan_key TEXT",
        "CREATE INDEX IF NOT EXISTS idx_study_plan_items_plan_key ON study_plan_items (plan_key)",
        # Failed-send idempotency
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS turn_id TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_session_turn_id ON messages (session_id, turn_id) WHERE turn_id IS NOT NULL AND role = 'user'",
        # Source shelf URL metadata
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS canonical_url TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS url TEXT NOT NULL DEFAULT ''",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_canonical_url ON documents (canonical_url) WHERE canonical_url <> ''",
        # Memory pause
        "ALTER TABLE learner_memories ADD COLUMN IF NOT EXISTS paused BOOLEAN NOT NULL DEFAULT FALSE",
        # Report-this-reply
        """
        CREATE TABLE IF NOT EXISTS safety_reports (
            id BIGSERIAL PRIMARY KEY,
            message_id BIGINT NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
            session_id TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL CHECK (reason IN ('wrong','unsafe','injected','other')),
            note TEXT NOT NULL DEFAULT '' CHECK (char_length(note) <= 500),
            excerpt TEXT NOT NULL DEFAULT '' CHECK (char_length(excerpt) <= 4000),
            include_excerpt BOOLEAN NOT NULL DEFAULT FALSE,
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','reviewed','dismissed')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_safety_reports_status ON safety_reports (status, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_safety_reports_session ON safety_reports (session_id)",
    )),
    (20, (
        # Practice tools, citations, reading, jobs and offline idempotency
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS sql_refs JSONB NOT NULL DEFAULT '{}'::jsonb",
        """
        CREATE TABLE IF NOT EXISTS reading_attempts (
            id BIGSERIAL PRIMARY KEY,
            passage_id TEXT NOT NULL DEFAULT '',
            language TEXT NOT NULL DEFAULT 'en',
            expected_text TEXT NOT NULL DEFAULT '',
            transcript TEXT NOT NULL DEFAULT '',
            accuracy_percent DOUBLE PRECISION NOT NULL DEFAULT 0,
            wpm DOUBLE PRECISION NOT NULL DEFAULT 0,
            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
            target_wpm DOUBLE PRECISION NOT NULL DEFAULT 0,
            score JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_reading_attempts_lang ON reading_attempts (language, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_reading_attempts_created ON reading_attempts (created_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS doc_citations (
            id BIGSERIAL PRIMARY KEY,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            session_id TEXT REFERENCES chat_sessions(id) ON DELETE CASCADE,
            message_id BIGINT REFERENCES messages(id) ON DELETE CASCADE,
            passage_index INTEGER NOT NULL DEFAULT 0,
            page INTEGER,
            section TEXT NOT NULL DEFAULT '',
            quote TEXT NOT NULL DEFAULT '',
            token TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (message_id, token)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_doc_citations_message ON doc_citations (message_id, id)",
        "CREATE INDEX IF NOT EXISTS idx_doc_citations_session ON doc_citations (session_id, id)",
        "CREATE INDEX IF NOT EXISTS idx_doc_citations_document ON doc_citations (document_id)",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS snoozed_until TIMESTAMPTZ",
        "CREATE INDEX IF NOT EXISTS idx_review_items_snoozed ON review_items (snoozed_until) WHERE snoozed_until IS NOT NULL",
        "ALTER TABLE study_plan_items ADD COLUMN IF NOT EXISTS done_at TIMESTAMPTZ",
        "UPDATE study_plan_items SET done_at = COALESCE(done_at, updated_at) WHERE done = TRUE AND done_at IS NULL",
        "CREATE INDEX IF NOT EXISTS idx_study_plan_items_done_at ON study_plan_items (done_at)",
        "ALTER TABLE daily_state ADD COLUMN IF NOT EXISTS trio_keys JSONB NOT NULL DEFAULT '[]'::jsonb",
        "CREATE INDEX IF NOT EXISTS idx_weekly_reviews_goal_week ON weekly_reviews (goal_space_id, week_start DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_session_recaps_created ON session_recaps (created_at DESC, id DESC)",
        """
        CREATE TABLE IF NOT EXISTS client_ops (
            op_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL DEFAULT '',
            response JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_client_ops_created ON client_ops (created_at)",
    )),
    (21, (
        # Sharing, tokens, automation, audio lessons, search and goal sources
        """
        CREATE TABLE IF NOT EXISTS audio_lessons (
            id BIGSERIAL PRIMARY KEY,
            title TEXT NOT NULL DEFAULT 'Audio lesson',
            subtitle TEXT NOT NULL DEFAULT '',
            source_kind TEXT NOT NULL DEFAULT 'text' CHECK (source_kind IN ('notes','document','recap','text')),
            source_ref TEXT NOT NULL DEFAULT '',
            source_label TEXT NOT NULL DEFAULT '',
            language TEXT NOT NULL DEFAULT 'en',
            status TEXT NOT NULL DEFAULT 'generating' CHECK (status IN ('generating','ready','failed')),
            error TEXT NOT NULL DEFAULT '',
            script JSONB NOT NULL DEFAULT '{}'::jsonb,
            segments JSONB NOT NULL DEFAULT '[]'::jsonb,
            chapters JSONB NOT NULL DEFAULT '[]'::jsonb,
            transcript TEXT NOT NULL DEFAULT '',
            exit_questions JSONB NOT NULL DEFAULT '[]'::jsonb,
            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
            progress SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            voice_a TEXT NOT NULL DEFAULT '',
            voice_b TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_audio_lessons_updated ON audio_lessons (updated_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_audio_lessons_status ON audio_lessons (status)",
        """
        CREATE TABLE IF NOT EXISTS language_drill_attempts (
            id BIGSERIAL PRIMARY KEY,
            language TEXT NOT NULL DEFAULT 'es',
            level TEXT NOT NULL DEFAULT '',
            scenario TEXT NOT NULL DEFAULT '',
            learner_text TEXT NOT NULL DEFAULT '',
            reply_text TEXT NOT NULL DEFAULT '',
            correction JSONB NOT NULL DEFAULT '{}'::jsonb,
            gloss TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_language_drill_attempts_lang ON language_drill_attempts (language, created_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS goal_space_collections (
            goal_space_id BIGINT NOT NULL REFERENCES goal_spaces(id) ON DELETE CASCADE,
            collection_id BIGINT NOT NULL REFERENCES document_collections(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (goal_space_id, collection_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_goal_space_collections_collection ON goal_space_collections (collection_id)",
        "CREATE INDEX IF NOT EXISTS idx_documents_fts ON documents USING GIN (to_tsvector('english', coalesce(filename, '') || ' ' || coalesce(text, '')))",
        "CREATE INDEX IF NOT EXISTS idx_notes_sheets_fts ON notes_sheets USING GIN (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(subtitle, '')))",
        "CREATE INDEX IF NOT EXISTS idx_diagrams_fts ON diagrams USING GIN (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(prompt, '') || ' ' || coalesce(source_label, '')))",
        "CREATE INDEX IF NOT EXISTS idx_messages_fts ON messages USING GIN (to_tsvector('english', coalesce(content, '')))",
        """
        CREATE TABLE IF NOT EXISTS share_links (
            id BIGSERIAL PRIMARY KEY,
            token_hash TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('note','diagram','explain_back')),
            item_id BIGINT NOT NULL,
            expires_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            view_count INTEGER NOT NULL DEFAULT 0,
            last_viewed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_share_links_kind_item ON share_links (kind, item_id)",
        """
        CREATE TABLE IF NOT EXISTS report_shares (
            id BIGSERIAL PRIMARY KEY,
            token_hash TEXT NOT NULL UNIQUE,
            days SMALLINT NOT NULL DEFAULT 30 CHECK (days IN (7,30,90)),
            goal_space_id BIGINT REFERENCES goal_spaces(id) ON DELETE SET NULL,
            include_reflection BOOLEAN NOT NULL DEFAULT FALSE,
            redact_name BOOLEAN NOT NULL DEFAULT TRUE,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            view_count INTEGER NOT NULL DEFAULT 0,
            last_viewed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_report_shares_goal ON report_shares (goal_space_id)",
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id BIGSERIAL PRIMARY KEY,
            prefix TEXT NOT NULL UNIQUE,
            token_hash TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL DEFAULT '',
            scopes TEXT[] NOT NULL DEFAULT ARRAY['read','chat','review','write','automation'],
            expires_at TIMESTAMPTZ,
            last_used_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_api_tokens_active ON api_tokens (revoked_at, expires_at)",
        """
        CREATE TABLE IF NOT EXISTS webhook_deliveries (
            id BIGSERIAL PRIMARY KEY,
            webhook_id BIGINT NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,
            event_name TEXT NOT NULL,
            dedupe_key TEXT,
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','delivered','failed','dead')),
            http_status INTEGER,
            error TEXT NOT NULL DEFAULT '',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            next_attempt_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            delivered_at TIMESTAMPTZ
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_webhook_deliveries_dedupe ON webhook_deliveries (webhook_id, dedupe_key) WHERE dedupe_key IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_retry ON webhook_deliveries (status, next_attempt_at)",
        "CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_hook ON webhook_deliveries (webhook_id, created_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS event_marks (
            kind TEXT NOT NULL,
            dedupe_key TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (kind, dedupe_key)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS busy_blocks (
            id BIGSERIAL PRIMARY KEY,
            uid TEXT NOT NULL UNIQUE,
            starts_at TIMESTAMPTZ NOT NULL,
            ends_at TIMESTAMPTZ NOT NULL,
            all_day BOOLEAN NOT NULL DEFAULT FALSE,
            source TEXT NOT NULL DEFAULT 'ics_import',
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_busy_blocks_time ON busy_blocks (starts_at, ends_at)",
        "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'ics'",
        "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS external_id TEXT",
        "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS failure_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS next_fetch_at TIMESTAMPTZ",
        "ALTER TABLE lms_feeds ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT ''",
    )),
    (22, (
        # MCQ Studio core: structures, pack membership/provenance, batch checkpoints,
        # scalable job fields and quota metric.
        """
        CREATE TABLE IF NOT EXISTS document_structures (
            document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            text_sha256 CHAR(64) NOT NULL,
            map_version SMALLINT NOT NULL DEFAULT 1,
            structure JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS job_id TEXT",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS request_key TEXT",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS exam_profile TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS difficulty TEXT NOT NULL DEFAULT 'standard'",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS scope JSONB NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS meta JSONB NOT NULL DEFAULT '{}'::jsonb",
        "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_quiz_packs_request_key ON quiz_packs (request_key) WHERE request_key IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_quiz_packs_job_id ON quiz_packs (job_id) WHERE job_id IS NOT NULL",
        "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS provenance JSONB NOT NULL DEFAULT '{}'::jsonb",
        "CREATE INDEX IF NOT EXISTS idx_question_bank_pack_id ON question_bank (pack_id) WHERE pack_id IS NOT NULL",
        """
        CREATE TABLE IF NOT EXISTS quiz_pack_items (
            id BIGSERIAL PRIMARY KEY,
            pack_id BIGINT NOT NULL REFERENCES quiz_packs(id) ON DELETE CASCADE,
            bank_id BIGINT NOT NULL REFERENCES question_bank(id) ON DELETE CASCADE,
            ord INTEGER NOT NULL CHECK (ord >= 0),
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (pack_id, ord),
            UNIQUE (pack_id, bank_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_quiz_pack_items_bank ON quiz_pack_items (bank_id)",
        """
        INSERT INTO quiz_pack_items (pack_id, bank_id, ord, provenance, created_at)
        SELECT qb.pack_id, qb.id,
               (row_number() OVER (PARTITION BY qb.pack_id ORDER BY qb.id) - 1)::int,
               jsonb_build_object('v', 1, 'source', 'backfill_v22'),
               qb.created_at
        FROM question_bank qb
        WHERE qb.pack_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM quiz_pack_items i
                          WHERE i.pack_id = qb.pack_id AND i.bank_id = qb.id)
        ON CONFLICT DO NOTHING
        """,
        """
        CREATE TABLE IF NOT EXISTS mcq_job_batches (
            pack_id BIGINT NOT NULL REFERENCES quiz_packs(id) ON DELETE CASCADE,
            run_seq INTEGER NOT NULL,
            batch_index INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','done','failed')),
            saved INTEGER NOT NULL DEFAULT 0,
            duplicates INTEGER NOT NULL DEFAULT 0,
            dropped INTEGER NOT NULL DEFAULT 0,
            calls INTEGER NOT NULL DEFAULT 0,
            usage JSONB NOT NULL DEFAULT '{}'::jsonb,
            error_code TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (pack_id, run_seq, batch_index)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_mcq_job_batches_pack ON mcq_job_batches (pack_id, run_seq)",
    )),
    (23, (
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS followups JSONB NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE answer_cache ADD COLUMN IF NOT EXISTS followups JSONB NOT NULL DEFAULT '[]'::jsonb",
    )),
    (24, (
        # Audiobooks: long-form narration books and their per-chapter script/audio state.
        """
        CREATE TABLE IF NOT EXISTS audiobooks (
            id BIGSERIAL PRIMARY KEY,
            title TEXT NOT NULL DEFAULT 'Audiobook',
            author TEXT NOT NULL DEFAULT '',
            source_kind TEXT NOT NULL DEFAULT 'text' CHECK (source_kind IN ('document','text','upload')),
            source_ref TEXT NOT NULL DEFAULT '',
            source_label TEXT NOT NULL DEFAULT '',
            mode TEXT NOT NULL DEFAULT 'verbatim' CHECK (mode IN ('verbatim','study')),
            language TEXT NOT NULL DEFAULT 'en',
            voice TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','preparing','synthesizing','ready','failed','cancelled')),
            error TEXT NOT NULL DEFAULT '',
            job_id TEXT NOT NULL DEFAULT '',
            total_chapters INTEGER NOT NULL DEFAULT 0,
            ready_chapters INTEGER NOT NULL DEFAULT 0,
            chars INTEGER NOT NULL DEFAULT 0,
            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
            progress SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            position_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
            chapter_index INTEGER NOT NULL DEFAULT 0,
            meta JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_audiobooks_updated ON audiobooks (updated_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_audiobooks_status ON audiobooks (status)",
        """
        CREATE TABLE IF NOT EXISTS audiobook_chapters (
            id BIGSERIAL PRIMARY KEY,
            audiobook_id BIGINT NOT NULL REFERENCES audiobooks(id) ON DELETE CASCADE,
            idx INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            source_text TEXT NOT NULL DEFAULT '',
            narration_text TEXT NOT NULL DEFAULT '',
            study JSONB NOT NULL DEFAULT '{}'::jsonb,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','adapting','synthesizing','ready','failed')),
            error TEXT NOT NULL DEFAULT '',
            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,
            audio_file TEXT NOT NULL DEFAULT '',
            mime TEXT NOT NULL DEFAULT '',
            bytes BIGINT NOT NULL DEFAULT 0,
            chars INTEGER NOT NULL DEFAULT 0,
            segments JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ,
            UNIQUE (audiobook_id, idx)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_audiobook_chapters_book ON audiobook_chapters (audiobook_id, idx)",
        "CREATE INDEX IF NOT EXISTS idx_audiobook_chapters_status ON audiobook_chapters (status)",
    )),
    (27, (
        "ALTER TABLE answer_cache ADD COLUMN IF NOT EXISTS learning_path JSONB",
    )),
    (28, (
        # Number memory: 00-99 peg sets, stories and mnemonic review cards
        """
        CREATE TABLE IF NOT EXISTS mnemonic_sets (
            id BIGSERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            is_default BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_mnemonic_sets_default ON mnemonic_sets (is_default) WHERE is_default = TRUE",
        """
        CREATE TABLE IF NOT EXISTS mnemonic_pegs (
            set_id BIGINT NOT NULL REFERENCES mnemonic_sets(id) ON DELETE CASCADE,
            slot TEXT NOT NULL CHECK (slot ~ '^[0-9]{2}$'),
            initials TEXT NOT NULL DEFAULT '',
            character TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (set_id, slot)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mnemonic_stories (
            id BIGSERIAL PRIMARY KEY,
            set_id BIGINT REFERENCES mnemonic_sets(id) ON DELETE SET NULL,
            number TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            chunk_size SMALLINT NOT NULL DEFAULT 4,
            story TEXT NOT NULL DEFAULT '',
            chunks JSONB NOT NULL DEFAULT '[]'::jsonb,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_mnemonic_stories_updated ON mnemonic_stories (updated_at DESC, id DESC)",
        """DO $$
        DECLARE c record;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_kind_v28'
            ) THEN
                FOR c IN
                    SELECT conname FROM pg_constraint
                    WHERE conrelid = 'review_items'::regclass AND contype = 'c'
                      AND pg_get_constraintdef(oid) LIKE '%kind%'
                LOOP
                    EXECUTE format('ALTER TABLE review_items DROP CONSTRAINT %I', c.conname);
                END LOOP;
                ALTER TABLE review_items ADD CONSTRAINT review_items_kind_v28
                    CHECK (kind IN ('quiz','flashcard','cloze','shortanswer','worked','codereview','oral','mnemonic'));
            END IF;
        END $$""",
    )),
    (29, (
        # Verifiable Proof of Human Understanding: provenance, challenges, proofs, FSRS, signed shares
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'legacy'",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS challenge_id BIGINT",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS grader_type TEXT NOT NULL DEFAULT 'legacy'",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS grader_version TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS rubric_hash TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS evidence_hash TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS server_latency_ms INTEGER",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS prev_hash TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS attempt_hash TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_stability DOUBLE PRECISION",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_difficulty DOUBLE PRECISION",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_state SMALLINT",
        "ALTER TABLE review_items ADD COLUMN IF NOT EXISTS last_retrievability DOUBLE PRECISION",
        "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS snapshot_json JSONB",
        "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS snapshot_sha256 TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS jws_envelope TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS signing_kid TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS disclosure_level TEXT NOT NULL DEFAULT 'summary'",
        "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS snapshot_json JSONB",
        "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS snapshot_sha256 TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS jws_envelope TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS signing_kid TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS disclosure_level TEXT NOT NULL DEFAULT 'summary'",
        """
        CREATE TABLE IF NOT EXISTS attempt_annotations (
            id BIGSERIAL PRIMARY KEY,
            attempt_id BIGINT REFERENCES review_attempts(id) ON DELETE CASCADE,
            item_id BIGINT REFERENCES review_items(id) ON DELETE CASCADE,
            note_kind TEXT NOT NULL DEFAULT 'confidence_reflection',
            value_text TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_attempt_annotations_item ON attempt_annotations (item_id, created_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS review_challenges (
            id BIGSERIAL PRIMARY KEY,
            item_id BIGINT REFERENCES review_items(id) ON DELETE SET NULL,
            mode TEXT NOT NULL DEFAULT 'closed_book',
            nonce TEXT NOT NULL UNIQUE,
            prompt_hash TEXT NOT NULL DEFAULT '',
            issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_review_challenges_expires ON review_challenges (expires_at)",
        """
        CREATE TABLE IF NOT EXISTS understanding_proofs (
            id BIGSERIAL PRIMARY KEY,
            proof_uid TEXT NOT NULL UNIQUE,
            topic TEXT NOT NULL,
            title TEXT NOT NULL,
            claim_kind TEXT NOT NULL DEFAULT 'teachback',
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','revoked','legacy')),
            primary_attempt_id BIGINT REFERENCES review_attempts(id) ON DELETE SET NULL,
            supporting_attempt_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            rubric_hash TEXT NOT NULL DEFAULT '',
            transcript_snapshot TEXT NOT NULL DEFAULT '',
            evidence_digest TEXT NOT NULL DEFAULT '',
            score NUMERIC(5,2),
            grader_type TEXT NOT NULL DEFAULT 'deterministic',
            grader_version TEXT NOT NULL DEFAULT '1',
            stability_days DOUBLE PRECISION NOT NULL DEFAULT 3.0,
            issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_reverified_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ,
            snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            jws_signature TEXT NOT NULL DEFAULT '',
            signing_kid TEXT NOT NULL DEFAULT ''
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_understanding_proofs_topic ON understanding_proofs (topic, status, issued_at DESC)",
        """
        CREATE OR REPLACE FUNCTION zivo_guard_review_attempt_update() RETURNS trigger AS $$
        BEGIN
            IF NEW.item_id IS DISTINCT FROM OLD.item_id
               OR NEW.is_correct IS DISTINCT FROM OLD.is_correct
               OR NEW.grade IS DISTINCT FROM OLD.grade
               OR NEW.selected IS DISTINCT FROM OLD.selected
               OR NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at
               OR (OLD.attempt_hash <> '' AND NEW.attempt_hash IS DISTINCT FROM OLD.attempt_hash)
               OR (OLD.prev_hash <> '' AND NEW.prev_hash IS DISTINCT FROM OLD.prev_hash)
            THEN
                RAISE EXCEPTION 'review_attempts verdict and hash fields are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """,
        """DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger
                WHERE tgname = 'trg_review_attempts_immutable'
                  AND tgrelid = 'review_attempts'::regclass
            ) THEN
                CREATE TRIGGER trg_review_attempts_immutable
                BEFORE UPDATE ON review_attempts
                FOR EACH ROW EXECUTE FUNCTION zivo_guard_review_attempt_update();
            END IF;
        END $$""",
    )),
    (30, (
        # Remove legacy durable jobs table and keep ETA execution ids on audio lessons.
        "DROP TABLE IF EXISTS jobs",
        "ALTER TABLE audio_lessons ADD COLUMN IF NOT EXISTS job_id TEXT NOT NULL DEFAULT ''",
    )),
)


_PUBLIC_SCHEMA_WAVES = (
    (19, (
        "ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS session_epoch INTEGER NOT NULL DEFAULT 0",
        """
        CREATE TABLE IF NOT EXISTS public.access_requests (
            id BIGSERIAL PRIMARY KEY,
            kind TEXT NOT NULL DEFAULT 'waitlist' CHECK (kind IN ('waitlist','higher_limits')),
            email TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','approved','denied','contacted')),
            reviewed_at TIMESTAMPTZ,
            reviewed_by TEXT NOT NULL DEFAULT '',
            review_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_access_requests_pending_email ON public.access_requests (kind, lower(email)) WHERE status = 'new'",
        "CREATE INDEX IF NOT EXISTS idx_access_requests_status ON public.access_requests (status, created_at DESC)",
    )),
    (21, (
        """
        CREATE TABLE IF NOT EXISTS public.share_registry (
            token_hash TEXT PRIMARY KEY,
            user_schema TEXT NOT NULL,
            kind TEXT NOT NULL,
            link_id BIGINT NOT NULL,
            expires_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_share_registry_schema ON public.share_registry (user_schema, kind, link_id)",
    )),
    (22, (
        "ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS mcq_calls INTEGER NOT NULL DEFAULT 0",
        """
        CREATE TABLE IF NOT EXISTS public.rate_limits (
            bucket TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            window_start TIMESTAMPTZ NOT NULL,
            hits INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (bucket, scope_key, window_start)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_rate_limits_window ON public.rate_limits (window_start)",
    )),
    (26, (
        """
        CREATE TABLE IF NOT EXISTS public.webhook_outbox (
            schema_name TEXT NOT NULL,
            delivery_id BIGINT NOT NULL,
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (schema_name, delivery_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_webhook_outbox_due ON public.webhook_outbox (next_attempt_at ASC, schema_name, delivery_id)",
        """
        CREATE TABLE IF NOT EXISTS public.tenant_schedules (
            schema_name TEXT NOT NULL,
            task_kind TEXT NOT NULL,
            target_id TEXT NOT NULL DEFAULT '',
            next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            lease_owner TEXT NOT NULL DEFAULT '',
            lease_expires_at TIMESTAMPTZ,
            last_sig TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (schema_name, task_kind, target_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_tenant_schedules_due ON public.tenant_schedules (task_kind, next_run_at ASC, schema_name, target_id)",
    )),
    (29, (
        "ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS is_minor BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS age_verified_at TIMESTAMPTZ",
        "ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS parental_consent_at TIMESTAMPTZ",
        """
        CREATE TABLE IF NOT EXISTS public.verification_audit (
            id BIGSERIAL PRIMARY KEY,
            token_hash TEXT NOT NULL,
            result TEXT NOT NULL,
            client_ip_hash TEXT NOT NULL DEFAULT '',
            verified_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_verification_audit_token ON public.verification_audit (token_hash, verified_at DESC)",
    )),
    (30, (
        "DROP TABLE IF EXISTS public.job_queue",
        "DROP TABLE IF EXISTS public.worker_heartbeats",
    )),
)


def init_db(force: bool = False) -> Dict[str, Any]:
    """Create tenant and public schemas if needed and return a small health snapshot."""
    url = database_url()
    schema = tenant.current_schema()
    if force:
        _SCHEMA_READY.discard((url, schema))
        _AUTH_TABLES_READY.discard(url)
    _ensure_schema(force=force)
    _ensure_auth_tables(force=force)
    return health()


_SCHEMA_INIT_LOCK_KEY = 774123456  # pg advisory lock: serializes first-run DDL across processes
_AUTH_SCHEMA_LOCK_KEY = 774123457


def _ensure_schema(force: bool = False) -> None:
    url = database_url()
    schema = tenant.current_schema()
    key = (url, schema)
    if not force and key in _SCHEMA_READY:
        return
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema name")
    with _INIT_LOCK:
        if not force and key in _SCHEMA_READY:
            return
        import schema_migrations

        schema_migrations.ensure_tenant_schema(schema, database_url=url)
        _SCHEMA_READY.add(key)

def _tenant_profile_prefs(schema: str) -> Optional[Dict[str, Any]]:
    """Read learner_profile.prefs for one tenant schema (for per-schema LLM selection).

    Returns None on a transient database error so the selector does not cache the env
    default permanently for that tenant.
    """
    if not tenant.valid_schema(schema):
        return {}
    tokens = tenant.activate(schema, None)
    try:
        profile = get_learner_profile()
        prefs = profile.get("prefs") if isinstance(profile, dict) and isinstance(profile.get("prefs"), dict) else {}
        return dict(prefs)
    except Exception:
        return None
    finally:
        tenant.reset(tokens)


def ensure_user_schema(schema: str) -> str:
    """Create (or verify) the per-account schema and all Zivo tables/migrations."""
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema")
    tokens = tenant.activate(schema, None)
    try:
        _ensure_schema()
        try:
            import central_scheduler
            with _raw_connect(schema) as conn:
                with conn.transaction():
                    central_scheduler.upsert_schedule(
                        conn, "retention", "", schema=schema,
                        delay_sec=central_scheduler.retention_jitter_sec(schema),
                        only_if_missing=True,
                    )
        except Exception:
            pass
    finally:
        tenant.reset(tokens)
    return schema


_AUTH_TABLES_SQL = (
    """
    CREATE TABLE IF NOT EXISTS public.auth_users (
        id BIGSERIAL PRIMARY KEY,
        google_sub TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        picture TEXT NOT NULL DEFAULT '',
        user_schema TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_login_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS public.auth_usage (
        user_schema TEXT NOT NULL,
        day DATE NOT NULL DEFAULT CURRENT_DATE,
        api_calls INTEGER NOT NULL DEFAULT 0,
        chat_turns INTEGER NOT NULL DEFAULT 0,
        tts_chars INTEGER NOT NULL DEFAULT 0,
        diagram_jobs INTEGER NOT NULL DEFAULT 0,
        asr_calls INTEGER NOT NULL DEFAULT 0,
        mcq_calls INTEGER NOT NULL DEFAULT 0,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (user_schema, day)
    )
    """,
    "ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS asr_calls INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS mcq_calls INTEGER NOT NULL DEFAULT 0",
    """
    CREATE TABLE IF NOT EXISTS public.guest_sessions (
        guest_id TEXT PRIMARY KEY,
        user_schema TEXT NOT NULL UNIQUE,
        issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at TIMESTAMPTZ NOT NULL,
        created_ip TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_guest_sessions_expires ON public.guest_sessions (expires_at)",
)


_AUTH_TABLES_READY = set()


def _ensure_auth_tables(force: bool = False) -> None:
    url = database_url()
    if not force and url in _AUTH_TABLES_READY:
        return
    with _INIT_LOCK:
        if not force and url in _AUTH_TABLES_READY:
            return
        import schema_migrations

        schema_migrations.ensure_public_schema(database_url=url)
        _AUTH_TABLES_READY.add(url)

def upsert_auth_user(identity: Dict[str, Any], schema: str) -> Dict[str, Any]:
    """Upsert the Google account row in public.auth_users; enforce optional ZIVO_MAX_USERS."""
    if not isinstance(identity, dict):
        raise ValueError("identity must be an object")
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema")
    sub = str(identity.get("sub") or "").strip()[:200]
    email = str(identity.get("email") or "").strip().lower()[:320]
    if not sub or not email:
        raise ValueError("Google identity needs sub and email")
    name = str(identity.get("name") or "").strip()[:120]
    picture = str(identity.get("picture") or "").strip()[:400]
    _ensure_auth_tables()
    with _raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_AUTH_SCHEMA_LOCK_KEY,))
            existing = conn.execute("SELECT * FROM public.auth_users WHERE google_sub = %s", (sub,)).fetchone()
            if not existing:
                raw_max = str(os.environ.get("ZIVO_MAX_USERS") or "0").strip()
                try:
                    max_users = int(raw_max)
                except (TypeError, ValueError):
                    max_users = 0
                if max_users > 0:
                    n = int(conn.execute("SELECT count(*) AS c FROM public.auth_users").fetchone()["c"] or 0)
                    if n >= max_users:
                        raise ValueError("workspace user limit reached")
            row = conn.execute(
                "INSERT INTO public.auth_users (google_sub, email, name, picture, user_schema, last_login_at) "
                "VALUES (%s, %s, %s, %s, %s, now()) "
                "ON CONFLICT (google_sub) DO UPDATE SET email = EXCLUDED.email, name = EXCLUDED.name, "
                "picture = EXCLUDED.picture, user_schema = EXCLUDED.user_schema, last_login_at = now() "
                "RETURNING *",
                (sub, email, name, picture, schema),
            ).fetchone()
    return dict(row) if row else {}


def list_user_schemas() -> List[str]:
    """All tenant schemas known to auth_users, plus public (owner/local)."""
    try:
        _ensure_auth_tables()
        with _raw_connect("public") as conn:
            rows = conn.execute("SELECT DISTINCT user_schema FROM public.auth_users ORDER BY user_schema").fetchall()
        schemas = [str(r["user_schema"]) for r in rows if tenant.valid_schema(r["user_schema"])]
    except Exception:
        schemas = []
    if "public" not in schemas:
        schemas.insert(0, "public")
    return schemas


_USAGE_COLUMNS = {"api_calls", "chat_turns", "tts_chars", "diagram_jobs", "asr_calls", "mcq_calls"}
_USAGE_LIMIT_ENV = {
    "api_calls": ("ZIVO_DAILY_API_CALLS", 1500),
    "chat_turns": ("ZIVO_DAILY_CHAT_TURNS", 150),
    "tts_chars": ("ZIVO_DAILY_TTS_CHARS", 60000),
    "diagram_jobs": ("ZIVO_DAILY_DIAGRAM_JOBS", 20),
    "asr_calls": ("ZIVO_DAILY_ASR_CALLS", 300),
    "mcq_calls": ("ZIVO_DAILY_MCQ_CALLS", 60),
}
_GUEST_USAGE_LIMIT_ENV = {
    "api_calls": ("ZIVO_GUEST_API_CALLS", 120),
    "chat_turns": ("ZIVO_GUEST_CHAT_TURNS", 6),
    "tts_chars": ("ZIVO_GUEST_TTS_CHARS", 4000),
    "diagram_jobs": ("ZIVO_GUEST_DIAGRAM_JOBS", 1),
    "asr_calls": ("ZIVO_GUEST_ASR_CALLS", 20),
    "mcq_calls": ("ZIVO_GUEST_MCQ_CALLS", 2),
}


def _guest_context_active() -> bool:
    user = tenant.current_user()
    return isinstance(user, dict) and bool(user.get("guest"))


def guest_usage_limit(kind: str) -> int:
    """Configured per-kind limit for a temporary guest preview workspace."""
    env_name, default_limit = _GUEST_USAGE_LIMIT_ENV.get(kind, ("", 0))
    raw = str(os.environ.get(env_name) or "").strip()
    try:
        return int(raw) if raw else int(default_limit)
    except (TypeError, ValueError):
        return int(default_limit)


def _usage_limit(kind: str, guest: Optional[bool] = None) -> int:
    if guest is None:
        guest = _guest_context_active()
    env_name, default_limit = (_GUEST_USAGE_LIMIT_ENV if guest else _USAGE_LIMIT_ENV).get(kind, ("", 0))
    raw = str(os.environ.get(env_name) or "").strip()
    try:
        return int(raw) if raw else int(default_limit)
    except (TypeError, ValueError):
        return int(default_limit)


def _usage_reset_info(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Next local midnight (when daily quotas reset) as UTC ISO time + seconds remaining."""
    try:
        local_now = (now or datetime.now().astimezone())
        if local_now.tzinfo is None:
            local_now = local_now.astimezone()
        next_day = (local_now + timedelta(days=1)).date()
        next_local = datetime.combine(next_day, dt_time.min, tzinfo=local_now.tzinfo)
        utc = next_local.astimezone(timezone.utc)
        secs = max(1, int(math.ceil((next_local - local_now).total_seconds())))
        return {"reset_at": utc.isoformat().replace("+00:00", "Z"), "retry_after_sec": secs}
    except Exception:
        return {"reset_at": None, "retry_after_sec": 60}


def get_usage(schema: Optional[str] = None, guest: Optional[bool] = None) -> Dict[str, Any]:
    """Return today's counters and configured limits without incrementing anything."""
    sc = schema if tenant.valid_schema(schema) else tenant.current_schema()
    if guest is None:
        guest = _guest_context_active() if schema is None or sc == tenant.current_schema() else False
    _ensure_auth_tables()
    reset_info = _usage_reset_info()
    with _raw_connect("public") as conn:
        row = conn.execute(
            "SELECT day, api_calls, chat_turns, tts_chars, diagram_jobs, asr_calls, mcq_calls "
            "FROM public.auth_usage WHERE user_schema = %s AND day = CURRENT_DATE",
            (sc,),
        ).fetchone()
        today = conn.execute("SELECT CURRENT_DATE AS d").fetchone()
    day_val = row.get("day") if row else (today.get("d") if today else None)
    metrics: Dict[str, Any] = {}
    for kind in _USAGE_COLUMNS:
        if kind in _USAGE_LIMIT_ENV:
            limit = _usage_limit(kind, guest)
            used = int(row.get(kind) or 0) if row else 0
            metrics[kind] = {
                "used": used,
                "limit": limit,
                "remaining": max(0, limit - used) if limit > 0 else None,
                "percent": min(100, int(round(used * 100.0 / limit))) if limit > 0 else 0,
                "unlimited": limit <= 0,
                "reset_at": reset_info["reset_at"],
                "retry_after_sec": reset_info["retry_after_sec"],
            }
    return {"day": str(day_val) if day_val else None, "metrics": metrics,
            "reset_at": reset_info["reset_at"], "retry_after_sec": reset_info["retry_after_sec"]}


def _guest_limit_error(kind: str, limit: int) -> str:
    if kind == "chat_turns":
        return "Your free guest preview has used all %d messages. Sign in with Google to keep using Zivo." % limit
    return "Your free guest preview limit is reached. Sign in with Google to continue using Zivo."


def bump_usage(kind: str, amount: int = 1) -> Dict[str, Any]:
    """Atomically count a per-user daily usage metric against its configured limit.

    Returns {ok, kind, used, limit, error}. A limit of 0 (or unset env override 0)
    disables that quota. Guest preview workspaces use tighter per-guest limits.
    """
    if kind not in _USAGE_COLUMNS:
        raise ValueError("unknown usage kind")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        amount = 1
    guest = _guest_context_active()
    limit = _usage_limit(kind, guest)
    schema = tenant.current_schema()
    _ensure_auth_tables()
    col = kind
    with _raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO public.auth_usage (user_schema, day, " + col + ") VALUES (%s, CURRENT_DATE, %s) "
                "ON CONFLICT (user_schema, day) DO UPDATE SET " + col + " = public.auth_usage." + col +
                " + EXCLUDED." + col + ", updated_at = now() RETURNING " + col,
                (schema, amount),
            ).fetchone()
    used = int(row.get(col) or 0) if row else 0
    if limit > 0 and used > limit:
        reset_info = _usage_reset_info()
        return {"ok": False, "kind": kind, "used": used, "limit": limit,
                "percent": min(100, int(round(used * 100.0 / limit))),
                "reset_at": reset_info["reset_at"], "retry_after_sec": reset_info["retry_after_sec"],
                "guest_limit": guest,
                "error": _guest_limit_error(kind, limit) if guest else
                ("Daily %s limit reached (%d/day). Try again tomorrow." % (kind.replace("_", " "), limit))}
    reset_info = _usage_reset_info()
    return {"ok": True, "kind": kind, "used": used, "limit": limit, "error": None,
            "reset_at": reset_info["reset_at"], "retry_after_sec": reset_info["retry_after_sec"]}


def consume_usage(kind: str, amount: int = 1) -> Dict[str, Any]:
    """Atomically consume quota only when it fits; a denied call is not counted."""
    if kind not in _USAGE_COLUMNS:
        raise ValueError("unknown usage kind")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        amount = 1
    guest = _guest_context_active()
    limit = _usage_limit(kind, guest)
    schema = tenant.current_schema()
    _ensure_auth_tables()
    col = kind
    with _raw_connect("public") as conn:
        with conn.transaction():
            if limit > 0:
                row = conn.execute(
                    "INSERT INTO public.auth_usage (user_schema, day, " + col + ") VALUES (%s, CURRENT_DATE, %s) "
                    "ON CONFLICT (user_schema, day) DO UPDATE SET " + col + " = public.auth_usage." + col +
                    " + EXCLUDED." + col + ", updated_at = now() "
                    "WHERE public.auth_usage." + col + " + EXCLUDED." + col + " <= %s RETURNING " + col,
                    (schema, amount, limit),
                ).fetchone()
            else:
                row = conn.execute(
                    "INSERT INTO public.auth_usage (user_schema, day, " + col + ") VALUES (%s, CURRENT_DATE, %s) "
                    "ON CONFLICT (user_schema, day) DO UPDATE SET " + col + " = public.auth_usage." + col +
                    " + EXCLUDED." + col + ", updated_at = now() RETURNING " + col,
                    (schema, amount),
                ).fetchone()
            if row is None:
                cur = conn.execute(
                    "SELECT " + col + " FROM public.auth_usage WHERE user_schema = %s AND day = CURRENT_DATE",
                    (schema,),
                ).fetchone()
                used = int((cur or {}).get(col) or 0)
                reset_info = _usage_reset_info()
                return {"ok": False, "kind": kind, "used": used, "limit": limit,
                        "percent": min(100, int(round(used * 100.0 / limit))) if limit > 0 else 0,
                        "reset_at": reset_info["reset_at"], "retry_after_sec": reset_info["retry_after_sec"],
                        "error_code": "quota_exceeded", "guest_limit": guest,
                        "error": _guest_limit_error(kind, limit) if guest else
                        ("Daily %s limit reached (%d/day). Try again tomorrow." % (kind.replace("_", " "), limit))}
    used = int(row.get(col) or 0)
    reset_info = _usage_reset_info()
    return {"ok": True, "kind": kind, "used": used, "limit": limit,
            "percent": min(100, int(round(used * 100.0 / limit))) if limit > 0 else 0,
            "remaining": max(0, limit - used) if limit > 0 else None,
            "error": None, "reset_at": reset_info["reset_at"],
            "retry_after_sec": reset_info["retry_after_sec"]}


_GUEST_PRUNE_LOCK = threading.Lock()
_GUEST_PRUNE_LAST = 0.0


def register_guest_session(guest_id: str, schema: str, issued_at: Optional[int] = None,
                           expires_at: Optional[int] = None, client_ip: str = "") -> Dict[str, Any]:
    """Record a signed guest preview workspace so expired schemas can be pruned."""
    gid = str(guest_id or "").strip()
    sc = str(schema or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", gid):
        raise ValueError("invalid guest id")
    if not tenant.valid_schema(sc) or not sc.startswith("g_"):
        raise ValueError("invalid guest schema")
    _ensure_auth_tables()
    now = int(time.time())
    iat = int(issued_at) if issued_at is not None else now
    exp = int(expires_at) if expires_at is not None else iat + 7 * 86400
    ip_txt = str(client_ip or "")[:120]
    with _raw_connect("public") as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO public.guest_sessions (guest_id, user_schema, issued_at, last_seen_at, expires_at, created_ip) "
                "VALUES (%s, %s, to_timestamp(%s), now(), to_timestamp(%s), %s) "
                "ON CONFLICT (guest_id) DO UPDATE SET last_seen_at = now(), expires_at = EXCLUDED.expires_at, "
                "created_ip = EXCLUDED.created_ip",
                (gid, sc, iat, exp, ip_txt),
            )
    try:
        prune_guest_sessions()
    except Exception as e:
        print('[guest] prune failed: %r' % (e,), flush=True)
    return {"guest_id": gid, "user_schema": sc, "issued_at": iat, "expires_at": exp}


def prune_guest_sessions(force: bool = False, grace_hours: int = 24) -> Dict[str, Any]:
    """Drop expired guest preview schemas and their usage rows (throttled once per hour)."""
    global _GUEST_PRUNE_LAST
    now = time.time()
    with _GUEST_PRUNE_LOCK:
        if not force and (now - _GUEST_PRUNE_LAST) < 3600:
            return {"removed": 0, "skipped": True}
        _ensure_auth_tables()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max(0, int(grace_hours)))
        removed = 0
        with _raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT guest_id, user_schema FROM public.guest_sessions WHERE expires_at < %s",
                (cutoff,),
            ).fetchall()
            with conn.transaction():
                for row in rows:
                    gid = str(row.get("guest_id") or "")
                    sc = str(row.get("user_schema") or "")
                    if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", gid):
                        continue
                    if not tenant.valid_schema(sc) or not sc.startswith("g_"):
                        continue
                    try:
                        conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                    except Exception as e:
                        print('[guest] drop schema failed schema=%s: %r' % (sc, e), flush=True)
                    conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
                    conn.execute("DELETE FROM public.guest_sessions WHERE guest_id = %s", (gid,))
                    removed += 1
        _GUEST_PRUNE_LAST = now
        return {"removed": removed, "skipped": False}


def consume_rate_limit(bucket: str, scope_key: str, limit: int, window_sec: int = 60) -> Dict[str, Any]:
    """DB-backed fixed-window limiter shared safely across web processes."""
    bucket_s = str(bucket or "default").strip()[:40] or "default"
    key_s = str(scope_key or "unknown").strip()[:160] or "unknown"
    try:
        lim = int(limit)
        win = max(1, int(window_sec))
    except (TypeError, ValueError):
        lim, win = 0, 60
    if lim <= 0:
        return {"ok": True, "remaining": None, "retry_after_sec": 0}
    _ensure_auth_tables()
    with _raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO public.rate_limits (bucket, scope_key, window_start, hits) "
                "VALUES (%s, %s, to_timestamp(floor(extract(epoch from now()) / %s) * %s), 1) "
                "ON CONFLICT (bucket, scope_key, window_start) DO UPDATE "
                "SET hits = public.rate_limits.hits + 1 RETURNING hits, window_start",
                (bucket_s, key_s, win, win),
            ).fetchone()
    hits = int((row or {}).get("hits") or 0)
    if hits > lim:
        return {"ok": False, "remaining": 0, "retry_after_sec": win,
                "error_code": "rate_limited"}
    return {"ok": True, "remaining": max(0, lim - hits), "retry_after_sec": 0}


def _jsonb(value: Any):
    from psycopg.types.json import Jsonb
    return Jsonb(value)


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def derive_title(text: str, limit: int = 56) -> str:
    """Short conversation title from the first learner message (no long dashes)."""
    t = _LONG_DASH_RE.sub("-", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return "New chat"
    if len(t) <= limit:
        return t
    cut = t[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,.;:!?-")
    return (cut or t[:limit].rstrip()) + "…"


def derive_preview(text: str, limit: int = 158) -> str:
    t = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(text or ""))).strip()
    if len(t) <= limit:
        return t
    return t[:limit].rstrip() + "…"


def _session_public(row: Dict[str, Any]) -> Dict[str, Any]:
    pinned_at = row.get("pinned_at")
    return {
        "id": row["id"],
        "title": row.get("title") or "New chat",
        "preview": row.get("preview") or "",
        "message_count": int(row.get("message_count") or 0),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "pinned": pinned_at is not None,
        "pinned_at": _iso(pinned_at),
        "parent_session_id": row.get("parent_session_id"),
        "fork_turn_index": int(row["fork_turn_index"]) if row.get("fork_turn_index") is not None else None,
        "goal_space_id": int(row["goal_space_id"]) if row.get("goal_space_id") is not None else None,
    }


def clean_sources(raw: Any) -> List[Dict[str, Any]]:
    """Normalise stored web sources: public URLs only, short strings, max 24."""
    out: List[Dict[str, Any]] = []
    seen = set()
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not re.match(r"^https?://", url, re.I):
            continue
        url = _LONG_DASH_RE.sub("-", url)[:2000]
        key = url.split("#", 1)[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        title = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(item.get("title") or item.get("site") or url))).strip()[:200]
        site = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(item.get("site") or ""))).strip()[:120]
        published = re.sub(r"\s+", " ", str(item.get("published") or "")).strip()[:40]
        try:
            chars = max(0, int(item.get("chars") or 0))
        except Exception:
            chars = 0
        out.append({
            "n": len(out) + 1,
            "title": title,
            "url": url,
            "site": site,
            "published": published,
            "fetched": bool(item.get("fetched", True)),
            "chars": chars,
            "excerpted": bool(item.get("excerpted")),
        })
        if len(out) >= 24:
            break
    return out


def _split_block_refs(blocks: Any, explicit_refs: Any = None) -> tuple:
    """Split SQL reference specs from public blocks; store refs in messages.sql_refs."""
    raw = list(blocks) if isinstance(blocks, (list, tuple)) else []
    refs = dict(explicit_refs) if isinstance(explicit_refs, dict) else {}
    try:
        from learning_blocks import split_sql_refs as _split_sql_refs
        pub, auto = _split_sql_refs(raw)
        if not refs and isinstance(auto, dict):
            refs = dict(auto)
        return pub, refs
    except Exception:
        return raw, refs


def clean_blocks(raw: Any) -> List[Dict[str, Any]]:
    """Normalise stored study blocks: known types only, JSON-safe, max 3, no long dashes."""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        typ = str(item.get("type") or "").strip().lower()
        if typ not in BLOCK_TYPES:
            continue
        try:
            clean = json.loads(json.dumps(item, ensure_ascii=False))
        except Exception:
            continue
        clean["type"] = typ
        out.append(_strip_long_dashes_obj(clean))
        if len(out) >= MAX_STORED_BLOCKS:
            break
    return out



_CR_EXTRA_KEYS = (
    'v', 'task', 'stage', 'language', 'source', 'verdict_choice', 'verdict_ok',
    'explain_score', 'explain_pass', 'confidence', 'fix_mode', 'fix_choice',
    'fix_input', 'fix_pass', 'fix_reason', 'fix_score', 'fix_ok', 'fix_attempts',
    'fix_why_ok', 'fix_why_score', 'fix_hint_rung', 'fix_conf', 'fix_seen', 'alt_ok',
    'first_at', 'last_at', 'first_try', 'hinted', 'reported', 'report_kind',
    'report_note', 'stage_reason', 'fp', 'trail',
)
_CR_REASONS = ('exact', 'missing', 'extra', 'partial', 'wrong', 'revealed',
               'wrong_verdict', 'false_alarm', 'missing_reason', 'unmatched',
               'wrong_fix', 'unrelated', 'wrong_line')
_CR_FIX_REASONS = ('exact', 'equivalent', 'partial', 'wrong_line', 'wrong_fix',
                   'unrelated', 'missing', 'unmatched', 'revealed', '')


def _cr_bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _cr_int(value: Any, default: int, lo: int, hi: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clean_cr_trail(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[-8:]:
        if not isinstance(item, dict):
            continue
        marked = []
        if isinstance(item.get('marked'), list):
            for x in item['marked'][:20]:
                if isinstance(x, bool):
                    continue
                try:
                    n = int(x)
                except (TypeError, ValueError):
                    continue
                if 0 < n <= 500 and n not in marked:
                    marked.append(n)
        marked.sort()
        entry: Dict[str, Any] = {
            'verdict_choice': str(item.get('verdict_choice') or '')[:12],
            'marked': marked,
            'status': str(item.get('status') or '')[:12],
            'reason': str(item.get('reason') or '')[:24],
            'explain_score': _cr_int(item.get('explain_score'), 0, 0, 100),
            'confidence': str(item.get('confidence') or '')[:10],
            'fix_mode': str(item.get('fix_mode') or '')[:10],
            'fix_choice': str(item.get('fix_choice') or '')[:4],
            'fix_pass': item.get('fix_pass') if isinstance(item.get('fix_pass'), bool) else None,
            'fix_reason': str(item.get('fix_reason') or '')[:20],
            'fix_score': _cr_int(item.get('fix_score'), 0, 0, 100),
            'at': str(item.get('at') or '')[:40],
        }
        out.append(entry)
    return out


def clean_code_reviews(raw: Any) -> Dict[str, Dict[str, Any]]:
    """Normalise stored per-block code review state; malformed entries are dropped."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for key, val in raw.items():
        if not re.fullmatch(r"\d{1,2}", str(key)) or not isinstance(val, dict):
            continue
        status = str(val.get("status") or "").strip().lower()
        if status not in ("solved", "wrong", "revealed"):
            continue
        reason = str(val.get("reason") or "").strip().lower()
        if reason not in _CR_REASONS:
            reason = "exact" if status == "solved" else ("revealed" if status == "revealed" else "wrong")
        marked = []
        if isinstance(val.get("marked"), (list, tuple)):
            for x in val["marked"]:
                if isinstance(x, bool):
                    continue
                try:
                    n = int(x)
                except (TypeError, ValueError):
                    continue
                if 0 < n <= 500 and n not in marked:
                    marked.append(n)
        marked.sort()
        expl = _LONG_DASH_RE.sub("-", str(val.get("explanation") or ""))[:600]
        try:
            attempts = max(0, min(1000, int(val.get("attempts") or 0)))
        except (TypeError, ValueError):
            attempts = 0
        task = str(val.get("task") or "check").strip().lower()
        if task not in ("check", "fix"):
            task = "check"
        stage = str(val.get("stage") or "").strip().lower()
        if stage not in ("judge", "fix", "done"):
            if status in ("solved", "revealed"):
                stage = "done" if (task != "fix" or status == "revealed" or not val.get("fix_options")) else "fix"
            else:
                stage = "judge"
        vc = str(val.get("verdict_choice") or "").strip().lower()
        if vc not in ("buggy", "sound"):
            vc = ""
        confidence = str(val.get("confidence") or "").strip().lower()
        if confidence not in ("sure", "mostly", "guess"):
            confidence = ""
        fix_conf = str(val.get("fix_conf") or "").strip().lower()
        if fix_conf not in ("sure", "mostly", "guess"):
            fix_conf = ""
        fix_mode = str(val.get("fix_mode") or "").strip().lower()
        if fix_mode not in ("choice", "edit", "say", "swap", "cloze", ""):
            fix_mode = ""
        fix_reason = str(val.get("fix_reason") or "").strip().lower()
        if fix_reason not in _CR_FIX_REASONS:
            fix_reason = ""
        fix_pass = val.get("fix_pass") if isinstance(val.get("fix_pass"), bool) else None
        source = str(val.get("source") or "").strip().lower()
        if source not in ("curated", "generated", "fallback", "pasted"):
            source = ""
        report_kind = str(val.get("report_kind") or "").strip().lower()
        if report_kind not in ("wrong_snippet", "fix_dispute", "other", ""):
            report_kind = ""
        state: Dict[str, Any] = {
            "task": task,
            "stage": stage,
            "language": str(val.get("language") or "")[:24],
            "source": source,
            "verdict_choice": vc,
            "verdict_ok": val.get("verdict_ok") if isinstance(val.get("verdict_ok"), bool) else None,
            "marked": marked,
            "explanation": expl,
            "explain_score": _cr_int(val.get("explain_score"), 0, 0, 100),
            "explain_pass": _cr_bool(val.get("explain_pass")),
            "status": status,
            "reason": reason,
            "attempts": attempts,
            "confidence": confidence,
            "fix_mode": fix_mode,
            "fix_choice": str(val.get("fix_choice") or "").strip().upper()[:4],
            "fix_input": _LONG_DASH_RE.sub("-", str(val.get("fix_input") or ""))[:1200],
            "fix_pass": fix_pass,
            "fix_reason": fix_reason,
            "fix_score": _cr_int(val.get("fix_score"), 0, 0, 100),
            "fix_ok": _cr_bool(val.get("fix_ok")),
            "fix_attempts": _cr_int(val.get("fix_attempts"), 0, 0, 1000),
            "fix_why_ok": _cr_bool(val.get("fix_why_ok")),
            "fix_why_score": _cr_int(val.get("fix_why_score"), 0, 0, 100),
            "fix_hint_rung": _cr_int(val.get("fix_hint_rung"), 0, 0, 3),
            "fix_conf": fix_conf,
            "fix_seen": _cr_bool(val.get("fix_seen")),
            "alt_ok": _cr_bool(val.get("alt_ok")),
            "first_at": str(val.get("first_at") or "")[:40],
            "last_at": str(val.get("last_at") or "")[:40],
            "first_try": _cr_bool(val.get("first_try")),
            "hinted": _cr_bool(val.get("hinted")),
            "reported": _cr_bool(val.get("reported")),
            "report_kind": report_kind,
            "report_note": _LONG_DASH_RE.sub("-", str(val.get("report_note") or ""))[:300],
            "stage_reason": str(val.get("stage_reason") or "")[:40],
            "fp": str(val.get("fp") or "")[:64],
            "trail": _clean_cr_trail(val.get("trail")),
        }
        out[str(key)] = state
    return out

def clean_dictation(raw: Any) -> Optional[Dict[str, Any]]:
    """Normalise speech speed stats for one spoken turn, or None when unusable."""
    if not isinstance(raw, dict):
        return None
    try:
        words = int(round(float(raw.get("words"))))
        audio_sec = float(raw.get("audio_sec"))
        wpm = int(round(float(raw.get("wpm"))))
        finish_sec = float(raw.get("finish_sec") or 0.0)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (words, audio_sec, wpm, finish_sec)):
        return None
    if words < 1 or audio_sec < 0.25 or wpm < 1:
        return None
    return {
        "wpm": max(1, min(600, wpm)),
        "words": max(1, min(100000, words)),
        "audio_sec": round(max(0.25, min(36000.0, audio_sec)), 2),
        "finish_sec": round(max(0.0, min(600.0, finish_sec)), 3),
    }


def _strip_long_dashes_obj(value: Any) -> Any:
    if isinstance(value, str):
        return _LONG_DASH_RE.sub("-", value)
    if isinstance(value, list):
        return [_strip_long_dashes_obj(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_long_dashes_obj(v) for k, v in value.items()}
    return value


def clean_followups(raw: Any) -> List[str]:
    """Normalize stored suggested follow-up questions (bounded plain strings)."""
    if raw is None:
        return []
    try:
        from learning_blocks import normalize_followups
        out, _err = normalize_followups(raw)
        return out if isinstance(out, list) else []
    except Exception:
        return []


def clean_learning_path(raw: Any) -> Optional[Dict[str, Any]]:
    """Normalize a stored Keep learning topic roadmap (or return None)."""
    if not isinstance(raw, dict):
        return None
    try:
        import keep_learning
        return keep_learning.normalize_path(raw)
    except Exception:
        return None


def _message_public(row: Dict[str, Any]) -> Dict[str, Any]:
    att = row.get("attachments")
    if not isinstance(att, list):
        att = []
    src = row.get("sources")
    if not isinstance(src, list):
        src = []
    blk = row.get("blocks")
    if not isinstance(blk, list):
        blk = []
    dic = row.get("dictation")
    if not isinstance(dic, dict):
        dic = None
    cr = clean_code_reviews(row.get("code_reviews"))
    try:
        import code_verify as _cv
        blk = _cv.project_blocks(blk, cr)
    except Exception:
        pass
    ps = row.get("practice_states")
    if not isinstance(ps, dict):
        ps = {}
    try:
        refs = selection_actions.clean_context_refs(row.get("context_refs"))
    except Exception:
        refs = []
    followups = clean_followups(row.get("followups"))
    return {
        "id": int(row["id"]),
        "turn_index": int(row.get("turn_index") or 0),
        "role": row.get("role") or "user",
        "content": row.get("content") or "",
        "quiz": row.get("quiz"),
        "diagram": row.get("diagram"),
        "diagram_engine": row.get("diagram_engine"),
        "diagram_job": row.get("diagram_job"),
        "reasoning_effort": row.get("reasoning_effort"),
        "attachments": att,
        "sources": src,
        "blocks": blk,
        "code_reviews": cr,
        "practice_states": ps,
        "dictation": dic,
        "llm_runner": row.get("llm_runner"),
        "quiz_answer": (int(row["quiz_answer"]) if row.get("quiz_answer") is not None else None),
        "context_refs": refs,
        "followups": followups,
        "created_at": _iso(row.get("created_at")),
    }


def health() -> Dict[str, Any]:
    """Return a small database snapshot; never raises."""
    try:
        _ensure_schema()
        with _connect() as conn:
            row = conn.execute(
                "SELECT current_database() AS db, current_user AS usr, "
                "(SELECT count(*) FROM chat_sessions) AS sessions, "
                "(SELECT count(*) FROM messages) AS messages, version() AS version"
            ).fetchone()
        ver = " ".join(str(row.get("version") or "").split(" ")[:2])
        return {
            "ok": True,
            "engine": "postgresql",
            "database": row.get("db"),
            "user": row.get("usr"),
            "server": ver,
            "sessions": int(row.get("sessions") or 0),
            "messages": int(row.get("messages") or 0),
        }
    except Exception as e:  # pragma: no cover - depends on local Postgres state
        return {"ok": False, "engine": "postgresql", "error": str(e)[:300]}


def list_sessions(limit: int = 200, offset: int = 0) -> List[Dict[str, Any]]:
    """Conversations with at least one message, newest activity first."""
    _ensure_schema()
    limit = max(1, min(int(limit or 200), 500))
    offset = max(0, int(offset or 0))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id "
            "FROM chat_sessions WHERE message_count > 0 "
            "ORDER BY pinned_at DESC NULLS LAST, updated_at DESC, created_at DESC LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
    return [_session_public(r) for r in rows]


def get_session_meta(sid: str) -> Optional[Dict[str, Any]]:
    """Internal hydration row for one session (includes metadata + last turn index)."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT s.id, s.title, s.preview, s.message_count, s.created_at, s.updated_at, s.metadata, "
            "s.pinned_at, s.parent_session_id, s.fork_turn_index, s.goal_space_id, "
            "COALESCE((SELECT MAX(m.turn_index) FROM messages m WHERE m.session_id = s.id), 0) AS last_turn "
            "FROM chat_sessions s WHERE s.id = %s",
            (sid,),
        ).fetchone()
    if not row:
        return None
    out = _session_public(row)
    meta = row.get("metadata")
    out["metadata"] = meta if isinstance(meta, dict) else {}
    out["last_turn"] = int(row.get("last_turn") or 0)
    return out


def _clean_study_questions(raw: Any) -> List[str]:
    """Normalize stored study helper questions (plain bounded strings, no long dashes)."""
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    seen = set()
    for item in raw[:12]:
        if not isinstance(item, str):
            continue
        text = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", item)).strip()
        if not text or len(text) > 400:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= 8:
            break
    return out


def _study_next_questions_map(meta: Any) -> Dict[int, List[str]]:
    """Map message_id -> stored next questions from chat_sessions.metadata."""
    if not isinstance(meta, dict):
        return {}
    prefix = "study_next_"
    found: List[Tuple[int, List[str]]] = []
    for key, value in meta.items():
        if not isinstance(key, str) or not key.startswith(prefix):
            continue
        suffix = key[len(prefix):]
        if not suffix.isdigit():
            continue
        questions = _clean_study_questions(value)
        if questions:
            found.append((int(suffix), questions))
    found.sort(key=lambda item: item[0])
    return {mid: qs for mid, qs in found}


def get_session_with_messages(sid: str) -> Optional[Dict[str, Any]]:
    """Session metadata plus all messages in turn order (for history rendering)."""
    _ensure_schema()
    with _connect() as conn:
        srow = conn.execute(
            "SELECT id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id, metadata "
            "FROM chat_sessions WHERE id = %s",
            (sid,),
        ).fetchone()
        if not srow:
            return None
        mrows = conn.execute(
            "SELECT id, turn_index, role, content, quiz, diagram, diagram_engine, diagram_job, "
            "reasoning_effort, attachments, sources, blocks, code_reviews, practice_states, dictation, llm_runner, quiz_answer, context_refs, followups, created_at "
            "FROM messages WHERE session_id = %s ORDER BY turn_index ASC, id ASC",
            (sid,),
        ).fetchall()
        _ensure_review_backfill(conn)
        rev_rows = conn.execute(
            "SELECT * FROM review_items WHERE source_session_id = %s "
            "ORDER BY source_message_id ASC, block_index ASC NULLS FIRST, card_index ASC NULLS FIRST, id ASC",
            (sid,),
        ).fetchall()
    by_message: Dict[int, List[Dict[str, Any]]] = {}
    for r in rev_rows:
        pub_rev = _review_state_public(r)
        if str(r.get("kind") or "") == "quiz":
            # Only hints the learner actually revealed are hydrated back into the chat; cached but
            # unseen hints stay on the server until Get a hint is clicked again.
            hs = r.get("hints") if isinstance(r.get("hints"), list) else []
            revealed = max(0, min(4, int(r.get("hints_revealed") or 0)))
            pub_rev["hints_revealed"] = revealed
            pub_rev["hints"] = [str(h)[:300] for h in hs[:revealed] if isinstance(h, str) and h.strip()]
        by_message.setdefault(int(r["source_message_id"]), []).append(pub_rev)
    next_questions_by_message = _study_next_questions_map(srow.get("metadata"))
    messages = []
    for r in mrows:
        pub = _message_public(r)
        pub["review_items"] = by_message.get(pub["id"], [])
        if pub.get("role") == "assistant":
            stored_next = next_questions_by_message.get(pub["id"])
            if stored_next:
                pub["next_questions"] = list(stored_next)
        messages.append(pub)
    try:
        import source_ingest as _source_ingest
        cites = _source_ingest.get_citations_for_messages([m["id"] for m in messages])
        for m in messages:
            m["citations"] = cites.get(str(m["id"]), [])
    except Exception:
        pass
    return {"session": _session_public(srow), "messages": messages}


def get_prior_messages(sid: str, exclude_turn_index: Optional[int] = None) -> List[Dict[str, Any]]:
    """Minimal ordered transcript for rebuilding Pi context if a Pi session file is gone.

    ``exclude_turn_index`` omits one turn (used when re-asking an edited user message so
    the old wording and old assistant reply never enter Pi's context).
    """
    _ensure_schema()
    with _connect() as conn:
        if exclude_turn_index is None:
            rows = conn.execute(
                "SELECT role, content, context_refs FROM messages WHERE session_id = %s ORDER BY turn_index ASC, id ASC",
                (sid,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT role, content, context_refs FROM messages WHERE session_id = %s AND turn_index <> %s "
                "ORDER BY turn_index ASC, id ASC",
                (sid, int(exclude_turn_index)),
            ).fetchall()
    out = []
    for r in rows:
        content = r.get("content") or ""
        refs = selection_actions.clean_context_refs(r.get("context_refs"))
        if refs:
            extra = []
            for ref in refs:
                q = str(ref.get("quote") or "").strip()
                if q:
                    extra.append('[Highlighted excerpt from %s: "%s"]' % (ref.get("source") or "reply", q))
            if extra:
                content = content.rstrip() + "\n" + "\n".join(extra)
        out.append({"role": r.get("role") or "user", "content": content})
    return out


def save_turn(
    session_id: str,
    user_text: str,
    assistant_text: str,
    *,
    turn_index: Optional[int] = None,
    quiz: Optional[Dict[str, Any]] = None,
    diagram: Optional[str] = None,
    diagram_engine: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    attachments: Optional[Iterable[Dict[str, Any]]] = None,
    sources: Optional[Iterable[Dict[str, Any]]] = None,
    blocks: Optional[Iterable[Dict[str, Any]]] = None,
    dictation: Optional[Dict[str, Any]] = None,
    llm_runner: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
    document_ids: Optional[Iterable[str]] = None,
    context_refs: Optional[Iterable[Dict[str, Any]]] = None,
    turn_id: Optional[str] = None,
    sql_refs: Optional[Dict[str, Any]] = None,
    followups: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Persist one complete learner/assistant turn and update the conversation summary."""
    _ensure_schema()
    user_text = str(user_text or "")
    assistant_text = str(assistant_text or "")
    turn_id = str(turn_id or '').strip()
    if not turn_id or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', turn_id):
        turn_id = None
    att_list = [a for a in (attachments or []) if isinstance(a, dict)]
    src_list = clean_sources(list(sources) if sources is not None else [])
    _pub_blocks, _sql_refs = _split_block_refs(blocks, sql_refs)
    blk_list = clean_blocks(list(_pub_blocks) if _pub_blocks is not None else [])
    ref_list = selection_actions.clean_context_refs(list(context_refs) if context_refs is not None else [])
    fu_list = clean_followups(followups)
    dic = clean_dictation(dictation)
    title = derive_title(user_text)
    preview = derive_preview(assistant_text)
    with _connect() as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO chat_sessions (id, title) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                (session_id, title or "New chat"),
            )
            srow = conn.execute(
                "SELECT id, title, title_auto, message_count FROM chat_sessions WHERE id = %s FOR UPDATE",
                (session_id,),
            ).fetchone()
            if turn_index is None:
                trow = conn.execute(
                    "SELECT COALESCE(MAX(turn_index), 0) + 1 AS next FROM messages WHERE session_id = %s",
                    (session_id,),
                ).fetchone()
                turn_index = int(trow["next"])
            turn_index = int(turn_index)
            urow = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, attachments, dictation, context_refs, turn_id) "
                "VALUES (%s, %s, 'user', %s, %s, %s, %s, %s) RETURNING id",
                (session_id, turn_index, user_text, _jsonb(att_list), _jsonb(dic) if dic else None, _jsonb(ref_list), turn_id),
            ).fetchone()
            arow = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, quiz, diagram, diagram_engine, "
                "reasoning_effort, sources, blocks, sql_refs, followups, llm_runner, usage) "
                "VALUES (%s, %s, 'assistant', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    session_id, turn_index, assistant_text,
                    _jsonb(quiz) if quiz is not None else None,
                    diagram, diagram_engine, reasoning_effort,
                    _jsonb(src_list), _jsonb(blk_list), _jsonb(_sql_refs or {}),
                    _jsonb(fu_list),
                    llm_runner,
                    _jsonb(usage) if usage is not None else None,
                ),
            ).fetchone()
            updated = conn.execute(
                "UPDATE chat_sessions SET "
                "title = CASE WHEN title_auto AND (title = '' OR title = 'New chat') AND %s <> '' THEN %s ELSE title END, "
                "preview = %s, message_count = message_count + 2, updated_at = now() "
                "WHERE id = %s RETURNING title, title_auto, message_count, updated_at",
                (title, title, preview, session_id),
            ).fetchone()
            _seed_message_review_items(
                conn, int(arow["id"]), session_id, quiz, blk_list,
                _review_topic(updated.get("title") if updated else title),
            )
            try:
                import ledger_db as _ledger_db
                _ledger_db.seed_for_message_conn(conn, int(arow["id"]))
            except Exception as _ledger_err:
                print('[ledger] seed failed message=%s: %r' % (int(arow["id"]), _ledger_err), flush=True)
            if document_ids:
                for did in document_ids:
                    if not isinstance(did, str) or not did.strip():
                        continue
                    doc_key = did.strip()[:80]
                    # A shelf document can be evicted or deleted between context build and save;
                    # skip missing links so the turn itself still persists.
                    if not conn.execute("SELECT id FROM documents WHERE id = %s", (doc_key,)).fetchone():
                        continue
                    conn.execute(
                        "INSERT INTO session_documents (session_id, document_id) VALUES (%s, %s) "
                        "ON CONFLICT (session_id, document_id) DO UPDATE SET added_at = now()",
                        (session_id, doc_key),
                    )
    return {
        "session_id": session_id,
        "turn_index": turn_index,
        "user_message_id": int(urow["id"]),
        "assistant_message_id": int(arow["id"]),
        "title": updated["title"],
        "message_count": int(updated["message_count"]),
        "updated_at": _iso(updated["updated_at"]),
    }


def get_turn_replay(session_id: str, turn_id: str) -> Optional[Dict[str, Any]]:
    """Return a previously saved turn for idempotent retries (same session + turn_id)."""
    sid = str(session_id or '').strip()
    tid = str(turn_id or '').strip()
    if not sid or not tid:
        return None
    _ensure_schema()
    with _connect() as conn:
        urow = conn.execute(
            "SELECT id, content, turn_index FROM messages WHERE session_id = %s AND role = 'user' AND turn_id = %s LIMIT 1",
            (sid, tid),
        ).fetchone()
        if not urow:
            return None
        arow = conn.execute(
            "SELECT id, content, quiz, diagram, diagram_engine, reasoning_effort, sources, blocks, followups, llm_runner, usage, "
            "practice_states, code_reviews, quiz_answer FROM messages "
            "WHERE session_id = %s AND turn_index = %s AND role = 'assistant' ORDER BY id ASC LIMIT 1",
            (sid, urow["turn_index"]),
        ).fetchone()
        if not arow:
            return None
        srow = conn.execute("SELECT title FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
    return {
        "session_id": sid,
        "user_message_id": int(urow["id"]),
        "assistant_message_id": int(arow["id"]),
        "transcript": urow.get("content") or "",
        "reply": arow.get("content") or "",
        "quiz": arow.get("quiz"),
        "diagram": arow.get("diagram"),
        "diagram_engine": arow.get("diagram_engine"),
        "reasoning_effort": arow.get("reasoning_effort") or "auto",
        "sources": arow.get("sources") or [],
        "blocks": arow.get("blocks") or [],
        "followups": clean_followups(arow.get("followups")),
        "practice_states": arow.get("practice_states") or {},
        "code_reviews": arow.get("code_reviews") or {},
        "quiz_answer": arow.get("quiz_answer"),
        "session_title": (srow or {}).get("title") or "New chat",
    }


def get_user_message_for_edit(session_id: str, message_id: int) -> Optional[Dict[str, Any]]:
    """Look up a stored learner message eligible for editing / re-asking."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, session_id, turn_index, role, content, attachments, dictation "
            "FROM messages WHERE id = %s AND session_id = %s",
            (mid, sid),
        ).fetchone()
        if not row or row.get("role") != "user":
            return None
        max_row = conn.execute(
            "SELECT COALESCE(MAX(turn_index), 0) AS max_turn FROM messages WHERE session_id = %s",
            (sid,),
        ).fetchone()
    att = row.get("attachments") if isinstance(row.get("attachments"), list) else []
    dic = row.get("dictation") if isinstance(row.get("dictation"), dict) else None
    return {
        "id": int(row["id"]),
        "session_id": sid,
        "turn_index": int(row["turn_index"]),
        "content": row.get("content") or "",
        "attachments": att,
        "dictation": dic,
        "is_latest": int(row["turn_index"]) >= int(max_row.get("max_turn") or 0),
    }


def update_user_message_text(session_id: str, message_id: int, text: str) -> Optional[Dict[str, Any]]:
    """Save a correction to a learner message without asking Pi again."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    text = _LONG_DASH_RE.sub("-", str(text or "")).strip()
    if not text:
        raise ValueError("message cannot be empty")
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        raise ValueError("message_id must be an integer")
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT id, turn_index, role FROM messages WHERE id = %s AND session_id = %s FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not row or row.get("role") != "user":
                return None
            turn_index = int(row["turn_index"])
            conn.execute("UPDATE messages SET content = %s WHERE id = %s", (text, mid))
            srow = conn.execute(
                "SELECT title, title_auto FROM chat_sessions WHERE id = %s FOR UPDATE",
                (sid,),
            ).fetchone()
            new_title = srow.get("title") if srow else None
            if srow and turn_index == 1 and srow.get("title_auto"):
                new_title = derive_title(text)
                conn.execute(
                    "UPDATE chat_sessions SET title = %s, updated_at = now() WHERE id = %s",
                    (new_title, sid),
                )
            else:
                conn.execute("UPDATE chat_sessions SET updated_at = now() WHERE id = %s", (sid,))
    return {"message_id": mid, "turn_index": turn_index, "title": new_title}


def _chain_and_fsrs_conn(
    conn,
    *,
    item_id: int,
    origin: str,
    is_correct: bool,
    grade: str,
    confidence: Optional[str],
    grader_type: str,
    rubric_obj: Any,
    evidence_obj: Any,
    prev_stability: Any,
    interval_days: Any,
    when: datetime,
) -> Tuple[str, str, str, str]:
    """Compute SHA-256 chain hashes and update FSRS stability on review_items."""
    import proof_crypto
    prev_row = conn.execute(
        "SELECT attempt_hash FROM review_attempts WHERE attempt_hash <> '' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    prev_hash = str((prev_row or {}).get("attempt_hash") or "")
    rubric_h = proof_crypto.sha256_hex(rubric_obj)[:32]
    evidence_h = proof_crypto.sha256_hex(evidence_obj)[:32]
    att_h = proof_crypto.compute_attempt_hash(
        prev_hash,
        item_id=item_id,
        origin=origin,
        is_correct=is_correct,
        grade=grade,
        confidence=confidence,
        grader_type=grader_type,
        rubric_hash=rubric_h,
        evidence_hash=evidence_h,
        reviewed_at_iso=when.isoformat(),
    )
    next_s = proof_crypto.fsrs_next_stability(prev_stability, grade, float(interval_days or 1.0))
    conn.execute(
        "UPDATE review_items SET fsrs_stability = %s, last_retrievability = 1.0 WHERE id = %s",
        (next_s, int(item_id)),
    )
    return rubric_h, evidence_h, prev_hash, att_h


def _carry_code_reviews(old_blocks: Any, old_reviews: Any, new_blocks: Any) -> Dict[str, Any]:
    """Preserve code_reviews entries across edit/regenerate when a block fingerprint is unchanged."""
    if not isinstance(old_blocks, list) or not isinstance(new_blocks, list):
        return {}
    cr = clean_code_reviews(old_reviews)
    if not cr:
        return {}
    import learning_blocks
    by_fp: Dict[str, Any] = {}
    for idx, blk in enumerate(old_blocks):
        if isinstance(blk, dict) and blk.get("type") == "codereview":
            st = cr.get(str(idx))
            if isinstance(st, dict):
                fp = learning_blocks.code_review_fingerprint(blk)
                if fp:
                    by_fp[fp] = st
    if not by_fp:
        return {}
    out: Dict[str, Any] = {}
    for idx, blk in enumerate(new_blocks):
        if isinstance(blk, dict) and blk.get("type") == "codereview":
            fp = learning_blocks.code_review_fingerprint(blk)
            if fp and fp in by_fp:
                out[str(idx)] = by_fp[fp]
    return out


def replace_edited_turn(
    session_id: str,
    message_id: int,
    turn_index: int,
    user_text: str,
    assistant_text: str,
    *,
    quiz: Optional[Dict[str, Any]] = None,
    diagram: Optional[str] = None,
    diagram_engine: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    sources: Optional[Iterable[Dict[str, Any]]] = None,
    blocks: Optional[Iterable[Dict[str, Any]]] = None,
    llm_runner: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
    sql_refs: Optional[Dict[str, Any]] = None,
    followups: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Update an edited learner message and replace its assistant reply in place."""
    _ensure_schema()
    sid = str(session_id or "")
    user_text = str(user_text or "")
    assistant_text = str(assistant_text or "")
    src_list = clean_sources(list(sources) if sources is not None else [])
    _pub_blocks, _sql_refs = _split_block_refs(blocks, sql_refs)
    blk_list = clean_blocks(list(_pub_blocks) if _pub_blocks is not None else [])
    fu_list = clean_followups(followups)
    mid = int(message_id)
    turn_index = int(turn_index)
    title = derive_title(user_text)
    preview = derive_preview(assistant_text)
    with _connect() as conn:
        with conn.transaction():
            urow = conn.execute(
                "SELECT id, turn_index FROM messages WHERE id = %s AND session_id = %s AND role = 'user' FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not urow or int(urow["turn_index"]) != turn_index:
                raise ValueError("message not found")
            conn.execute("UPDATE messages SET content = %s WHERE id = %s", (user_text, mid))
            old_arow = conn.execute(
                "SELECT id, blocks, code_reviews FROM messages WHERE session_id = %s AND turn_index = %s AND role = 'assistant' ORDER BY id ASC LIMIT 1 FOR UPDATE",
                (sid, turn_index),
            ).fetchone()
            if old_arow:
                # Update the assistant row in place so the message id, quiz answer state and
                # learning-ledger keys/attempt history stay attached to the same turn.
                aid = int(old_arow["id"])
                carried_cr = _carry_code_reviews(old_arow.get("blocks"), old_arow.get("code_reviews"), blk_list)
                conn.execute(
                    "UPDATE messages SET content = %s, quiz = %s, diagram = %s, diagram_engine = %s, "
                    "reasoning_effort = %s, sources = %s, blocks = %s, sql_refs = %s, followups = %s, llm_runner = %s, usage = %s, "
                    "quiz_answer = NULL, quiz_answered_at = NULL, code_reviews = %s, "
                    "practice_states = '{}'::jsonb, diagram_job = NULL WHERE id = %s",
                    (
                        assistant_text,
                        _jsonb(quiz) if quiz is not None else None,
                        diagram, diagram_engine, reasoning_effort,
                        _jsonb(src_list), _jsonb(blk_list), _jsonb(_sql_refs or {}), _jsonb(fu_list),
                        llm_runner,
                        _jsonb(usage) if usage is not None else None,
                        _jsonb(carried_cr),
                        aid,
                    ),
                )
                delta = 0
            else:
                arow = conn.execute(
                    "INSERT INTO messages (session_id, turn_index, role, content, quiz, diagram, diagram_engine, "
                    "reasoning_effort, sources, blocks, sql_refs, followups, llm_runner, usage) "
                    "VALUES (%s, %s, 'assistant', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        sid, turn_index, assistant_text,
                        _jsonb(quiz) if quiz is not None else None,
                        diagram, diagram_engine, reasoning_effort,
                        _jsonb(src_list), _jsonb(blk_list), _jsonb(_sql_refs or {}), _jsonb(fu_list),
                        llm_runner,
                        _jsonb(usage) if usage is not None else None,
                    ),
                ).fetchone()
                aid = int(arow["id"])
                delta = 1
            updated = conn.execute(
                "UPDATE chat_sessions SET "
                "title = CASE WHEN title_auto AND %s = 1 AND %s <> '' THEN %s ELSE title END, "
                "preview = %s, message_count = GREATEST(0, message_count + %s), updated_at = now() "
                "WHERE id = %s RETURNING title, title_auto, message_count, updated_at",
                (turn_index, title, title, preview, delta, sid),
            ).fetchone()
            old_keys = [r["item_key"] for r in conn.execute(
                "SELECT item_key FROM review_items WHERE source_message_id = %s", (aid,)
            ).fetchall()]
            _seed_message_review_items(
                conn, aid, sid, quiz, blk_list,
                _review_topic(updated.get("title") if updated else title),
            )
            new_keys = set(_expected_review_item_keys(aid, quiz, blk_list))
            try:
                import ledger_db as _ledger_db
                _ledger_db.seed_for_message_conn(conn, aid)
                new_keys.update(_ledger_db.expected_review_item_keys(aid, quiz, blk_list, {}))
            except Exception as _ledger_err:
                print('[ledger] edit seed failed message=%s: %r' % (aid, _ledger_err), flush=True)
            stale = [k for k in old_keys if k not in new_keys]
            if stale:
                conn.execute(
                    "DELETE FROM review_items ri WHERE ri.source_message_id = %s AND ri.item_key = ANY(%s) "
                    "AND NOT EXISTS (SELECT 1 FROM review_attempts ra WHERE ra.item_id = ri.id)",
                    (aid, stale),
                )
    return {
        "session_id": sid,
        "turn_index": turn_index,
        "user_message_id": mid,
        "assistant_message_id": aid,
        "title": updated["title"],
        "message_count": int(updated["message_count"]),
        "updated_at": _iso(updated["updated_at"]),
    }


def delete_session(sid: str) -> bool:
    """Delete a conversation, its messages and chat-derived cached content/links."""
    _ensure_schema()
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM chat_sessions WHERE id = %s RETURNING id", (sid,)).fetchone()
            if not row:
                return False
            for stmt, params in (
                ("DELETE FROM answer_cache WHERE session_id = %s", (sid,)),
                ("DELETE FROM session_recaps WHERE session_id = %s", (sid,)),
                ("UPDATE vocabulary_entries SET source_session_id = NULL, source_message_id = NULL WHERE source_session_id = %s", (sid,)),
            ):
                try:
                    conn.execute(stmt, params)
                except Exception:
                    pass
    return True


def rename_session(sid: str, title: str) -> Optional[Dict[str, Any]]:
    """Set a manual title (auto-title no longer overwrites it)."""
    _ensure_schema()
    title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(title or ""))).strip()[:120]
    if not title:
        raise ValueError("title is empty")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE chat_sessions SET title = %s, title_auto = FALSE WHERE id = %s "
            "RETURNING id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id",
            (title, sid),
        ).fetchone()
    return _session_public(row) if row else None


def set_session_pinned(sid: str, pinned: bool) -> Optional[Dict[str, Any]]:
    """Pin or unpin a session without changing updated_at or auto-title."""
    _ensure_schema()
    if not isinstance(pinned, bool):
        raise ValueError("pinned must be a boolean")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE chat_sessions SET pinned_at = CASE WHEN %s THEN COALESCE(pinned_at, now()) ELSE NULL END "
            "WHERE id = %s RETURNING id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id",
            (pinned, str(sid or "").strip()),
        ).fetchone()
    return _session_public(row) if row else None


def set_session_goal_space(sid: str, goal_space_id: Optional[int]) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    gid = None
    if goal_space_id is not None:
        if isinstance(goal_space_id, bool):
            raise ValueError("goal_space_id must be an integer or null")
        try:
            gid = int(goal_space_id)
        except (TypeError, ValueError):
            raise ValueError("goal_space_id must be an integer or null")
        if gid <= 0:
            raise ValueError("goal_space_id must be positive")
    with _connect() as conn:
        if gid is not None:
            exists = conn.execute("SELECT id FROM goal_spaces WHERE id = %s", (gid,)).fetchone()
            if not exists:
                raise ValueError("goal space not found")
        row = conn.execute(
            "UPDATE chat_sessions SET goal_space_id = %s WHERE id = %s "
            "RETURNING id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id",
            (gid, str(sid or "").strip()),
        ).fetchone()
    return _session_public(row) if row else None


def set_message_diagram_job(message_id: int, job_id: str) -> bool:
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "UPDATE messages SET diagram_job = %s WHERE id = %s AND role = 'assistant' RETURNING id",
            (str(job_id), int(message_id)),
        ).fetchone()
    return bool(row)


def update_message_content(message_id: int, content: str) -> bool:
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "UPDATE messages SET content = %s WHERE id = %s AND role = 'assistant' RETURNING id",
            (str(content or ""), int(message_id)),
        ).fetchone()
    return bool(row)


def update_message_diagram(message_id: int, diagram: Optional[str], engine: Optional[str]) -> bool:
    """Store the final (or fallback) Pi illustrator SVG on its assistant message."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "UPDATE messages SET diagram = %s, diagram_engine = %s WHERE id = %s AND role = 'assistant' RETURNING id",
            (diagram, engine, int(message_id)),
        ).fetchone()
    return bool(row)


def _learner_local_tz(conn: Any = None) -> Any:
    """Learner profile IANA timezone when set, else the server's local timezone."""
    try:
        if conn is not None:
            row = conn.execute("SELECT prefs FROM learner_profile WHERE id = 1").fetchone()
        else:
            with _connect() as own:
                row = own.execute("SELECT prefs FROM learner_profile WHERE id = 1").fetchone()
        prefs = row.get("prefs") if isinstance(row, dict) else None
        if isinstance(prefs, dict):
            raw = str(prefs.get("timezone") or "").strip()
            if raw:
                return learner_style.learner_tz({"timezone": raw})
    except Exception:
        pass
    # None lets astimezone() use the platform's local rules (including DST) for the given date.
    return None


def _utc_now(now: Optional[datetime] = None) -> datetime:
    from datetime import timezone
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _clean_elapsed_ms(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError("elapsed_ms must be a number")
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        raise ValueError("elapsed_ms must be a number")
    return max(0, min(600000, n))


def _review_topic(value: Any) -> str:
    text = _LONG_DASH_RE.sub("-", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return (text or "General")[:120]


def _nearest_exam_deadline_at(conn: Any, when: Any = None) -> Optional[datetime]:
    """Nearest future goal-space target date (1 to 60 days out) for interval compression."""
    base = _utc_now(when)
    today = base.date()
    try:
        rows = conn.execute(
            "SELECT target_date FROM goal_spaces WHERE target_date IS NOT NULL AND target_date <> ''"
        ).fetchall()
    except Exception:
        return None
    best = None
    for r in rows:
        raw = str((r.get("target_date") if isinstance(r, dict) else r[0]) or "").strip()
        if len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
            continue
        try:
            due = date.fromisoformat(raw)
        except ValueError:
            continue
        days = (due - today).days
        if 1 <= days <= 60 and (best is None or days < best):
            best = days
    if best is None:
        return None
    return base + timedelta(days=best)


def _review_interval_label(days: Any) -> str:
    try:
        d = float(days or 0)
    except (TypeError, ValueError):
        d = 0.0
    if d <= 0:
        return "in 10 minutes"
    if d < 1:
        return "soon"
    whole = int(round(d))
    return "in %d day%s" % (whole, "" if whole == 1 else "s")


def _review_state_public(row: Dict[str, Any]) -> Dict[str, Any]:
    """Public scheduling state (no quiz answer spoilers) for one review_items row."""
    state = {
        "interval_days": float(row.get("interval_days") or 0.0),
        "ease": float(row.get("ease") if row.get("ease") is not None else 2.5),
        "reps": int(row.get("reps") or 0),
        "lapses": int(row.get("lapses") or 0),
        "streak": int(row.get("streak") or 0),
        "last_reviewed_at": row.get("last_reviewed_at"),
    }
    return {
        "id": int(row["id"]),
        "item_id": int(row["id"]),
        "kind": row.get("kind") or "",
        "source_session_id": row.get("source_session_id") or "",
        "source_message_id": int(row["source_message_id"]) if row.get("source_message_id") is not None else None,
        "source_selection_id": int(row["source_selection_id"]) if row.get("source_selection_id") is not None else None,
        "block_index": int(row["block_index"]) if row.get("block_index") is not None else None,
        "card_index": int(row["card_index"]) if row.get("card_index") is not None else None,
        "topic": row.get("topic") or "General",
        "due_at": _iso(row.get("due_at")),
        "interval_days": round(state["interval_days"], 2),
        "ease": round(state["ease"], 2),
        "reps": state["reps"],
        "lapses": state["lapses"],
        "streak": state["streak"],
        "last_grade": row.get("last_grade"),
        "last_result": int(row["last_result"]) if row.get("last_result") is not None else None,
        "last_reviewed_at": _iso(row.get("last_reviewed_at")),
        "last_confidence": row.get("last_confidence"),
        "hints_available": len(row.get("hints") or []) if isinstance(row.get("hints"), list) else 0,
        "status": review_scheduler.item_status(state),
    }


def _bank_fp_part(text: Any) -> str:
    # Mirrors quiz_packs._norm_for_fp so the same question from a chat quick check and from a
    # generated quiz pack resolves to the same fingerprint (punctuation and case insensitive).
    s = _LONG_DASH_RE.sub("-", str(text or "")).casefold()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"[^\w\s]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def _bank_fingerprint(prompt: Any, options: Any) -> str:
    import hashlib as _hl
    p = _bank_fp_part(prompt)
    opts = options if isinstance(options, list) else []
    o = "|".join(sorted(_bank_fp_part(x) for x in opts if str(x or "").strip()))
    return _hl.sha256((p + "||" + o).encode("utf-8")).hexdigest()


def _bank_upsert(conn, *, kind: str, topic: Any, prompt: Any, options: Any = None, answer: Any = None,
                 explanation: Any = "", answer_text: Any = "", source: str = "chat",
                 source_session_id: Optional[str] = None, pack_id: Optional[int] = None,
                 tags: Optional[List[str]] = None) -> None:
    """Insert one chat quiz/flashcard into question_bank (deduped by stable fingerprint)."""
    text = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(prompt or ""))).strip()[:1200]
    if not text:
        return
    k = "flashcard" if str(kind).lower() == "flashcard" else "quiz"
    opts_clean = None; ans_clean = None
    if k == "quiz":
        if not isinstance(options, list) or len(options) != 4:
            return
        opts_clean = [str(o)[:500] for o in options]
        try:
            ans_clean = int(answer)
        except (TypeError, ValueError):
            return
        if ans_clean < 0 or ans_clean > 3:
            return
    fp = _bank_fingerprint(text, opts_clean)
    conn.execute(
        "INSERT INTO question_bank (fingerprint, kind, topic, prompt, options, answer, explanation, answer_text, source, "
        "source_session_id, pack_id, tags, format) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'single_best') "
        "ON CONFLICT (fingerprint) DO NOTHING",
        (fp, k, (str(topic or "General").strip() or "General")[:100], text,
         _jsonb(opts_clean) if opts_clean is not None else None,
         _jsonb(ans_clean) if ans_clean is not None else None,
         _LONG_DASH_RE.sub("-", str(explanation or ""))[:2000],
         _LONG_DASH_RE.sub("-", str(answer_text or ""))[:1000],
         str(source or "chat")[:24], source_session_id, pack_id, _jsonb([str(t) for t in (tags or [])][:12])),
    )


def _bank_sync_message(conn, message_id: int) -> None:
    """Mirror a message's review_items (quick check + flashcards) into the question bank."""
    rows = conn.execute(
        "SELECT r.kind, r.topic, r.prompt, r.options, r.answer, r.explanation, r.answer_text, r.source_session_id, "
        "COALESCE(NULLIF(btrim(s.title), ''), 'General') AS session_topic "
        "FROM review_items r JOIN chat_sessions s ON s.id = r.source_session_id WHERE r.source_message_id = %s",
        (int(message_id),),
    ).fetchall()
    for r in rows:
        _bank_upsert(conn, kind=r.get("kind"), topic=r.get("session_topic") or r.get("topic"), prompt=r.get("prompt"),
                     options=r.get("options"), answer=r.get("answer"), explanation=r.get("explanation") or "",
                     answer_text=r.get("answer_text") or "", source="chat",
                     source_session_id=r.get("source_session_id"), tags=["chat", r.get("kind") or "quiz"])


def _ensure_question_bank_backfill(conn) -> None:
    """One-time backfill of pre-existing review items into question_bank (never resurrects later deletes)."""
    row = conn.execute("SELECT question_bank_backfilled FROM app_settings WHERE id = 1").fetchone()
    if row is not None and row.get("question_bank_backfilled"):
        return
    items = conn.execute(
        "SELECT r.kind, r.topic, r.prompt, r.options, r.answer, r.explanation, r.answer_text, r.source_session_id, "
        "COALESCE(NULLIF(btrim(s.title), ''), 'General') AS session_topic "
        "FROM review_items r JOIN chat_sessions s ON s.id = r.source_session_id ORDER BY r.id ASC"
    ).fetchall()
    for r in items:
        _bank_upsert(conn, kind=r.get("kind"), topic=r.get("session_topic") or r.get("topic"), prompt=r.get("prompt"),
                     options=r.get("options"), answer=r.get("answer"), explanation=r.get("explanation") or "",
                     answer_text=r.get("answer_text") or "", source="chat",
                     source_session_id=r.get("source_session_id"), tags=["chat", r.get("kind") or "quiz"])
    conn.execute(
        "INSERT INTO app_settings (id, question_bank_backfilled, updated_at) VALUES (1, TRUE, now()) "
        "ON CONFLICT (id) DO UPDATE SET question_bank_backfilled = TRUE, updated_at = now()"
    )


def _seed_message_review_items(conn, message_id: int, session_id: str, quiz: Any, blocks: Any, topic: Any) -> None:
    """Materialize review_items for one assistant message without touching existing schedules."""
    from learning_blocks import normalize_quiz
    mid = int(message_id)
    sid = str(session_id)
    clean_topic = _review_topic(topic)
    if isinstance(quiz, dict) and quiz:
        q, _err = normalize_quiz(quiz)
        if q:
            conn.execute(
                "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, topic, prompt, options, answer, explanation) "
                "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                "options = EXCLUDED.options, answer = EXCLUDED.answer, explanation = EXCLUDED.explanation, updated_at = now() "
                "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                "OR review_items.options IS DISTINCT FROM EXCLUDED.options OR review_items.answer IS DISTINCT FROM EXCLUDED.answer "
                "OR review_items.explanation IS DISTINCT FROM EXCLUDED.explanation",
                ("q:%d" % mid, sid, mid, clean_topic, str(q["question"])[:1000],
                 _jsonb([str(o)[:500] for o in q["options"]]), int(q["answer"]), str(q["explanation"])[:2000]),
            )
    if isinstance(blocks, list):
        for bidx, block in enumerate(blocks):
            if not isinstance(block, dict) or str(block.get("type") or "").strip().lower() != "flashcards":
                continue
            cards = block.get("cards")
            if not isinstance(cards, list):
                continue
            for cidx, card in enumerate(cards[:8]):
                if not isinstance(card, dict):
                    continue
                front = str(card.get("front") or "").strip()
                back = str(card.get("back") or "").strip()
                if not front or not back:
                    continue
                conn.execute(
                    "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, block_index, card_index, topic, prompt, answer_text) "
                    "VALUES (%s, 'flashcard', %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                    "answer_text = EXCLUDED.answer_text, block_index = EXCLUDED.block_index, card_index = EXCLUDED.card_index, updated_at = now() "
                    "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                    "OR review_items.answer_text IS DISTINCT FROM EXCLUDED.answer_text OR review_items.block_index IS DISTINCT FROM EXCLUDED.block_index "
                    "OR review_items.card_index IS DISTINCT FROM EXCLUDED.card_index",
                    ("f:%d:%d:%d" % (mid, bidx, cidx), sid, mid, bidx, cidx, clean_topic,
                     _LONG_DASH_RE.sub("-", front)[:500], _LONG_DASH_RE.sub("-", back)[:1000]),
                )
    try:
        with conn.transaction():
            _bank_sync_message(conn, mid)
    except Exception:
        pass


def _expected_review_item_keys(message_id: int, quiz: Any, blocks: Any) -> List[str]:
    """Item keys the current quiz/blocks will materialize for this assistant message."""
    mid = int(message_id)
    keys: List[str] = []
    if isinstance(quiz, dict) and quiz:
        try:
            from learning_blocks import normalize_quiz
            q, _err = normalize_quiz(quiz)
        except Exception:
            q = None
        if q:
            keys.append("q:%d" % mid)
    if isinstance(blocks, list):
        for bidx, block in enumerate(blocks):
            if not isinstance(block, dict) or str(block.get("type") or "").strip().lower() != "flashcards":
                continue
            cards = block.get("cards")
            if not isinstance(cards, list):
                continue
            for cidx, card in enumerate(cards[:8]):
                if not isinstance(card, dict):
                    continue
                if str(card.get("front") or "").strip() and str(card.get("back") or "").strip():
                    keys.append("f:%d:%d:%d" % (mid, bidx, cidx))
    return keys


def _sync_review_items(conn, session_id: Optional[str] = None, message_id: Optional[int] = None) -> None:
    """Backfill/refresh review items from stored quick checks and flashcard blocks."""
    where = [
        "m.role = 'assistant'",
        "(m.quiz IS NOT NULL OR (CASE WHEN jsonb_typeof(m.blocks) = 'array' THEN jsonb_array_length(m.blocks) ELSE 0 END) > 0)",
    ]
    params: List[Any] = []
    if session_id is not None:
        where.append("m.session_id = %s")
        params.append(str(session_id))
    if message_id is not None:
        where.append("m.id = %s")
        params.append(int(message_id))
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.quiz, m.blocks, COALESCE(NULLIF(btrim(s.title), ''), 'General') AS topic "
        "FROM messages m JOIN chat_sessions s ON s.id = m.session_id WHERE " + " AND ".join(where) + " ORDER BY m.id ASC",
        tuple(params),
    ).fetchall()
    for row in rows:
        _seed_message_review_items(conn, int(row["id"]), row.get("session_id") or "", row.get("quiz"),
                                   row.get("blocks"), row.get("topic"))


def _ensure_review_backfill(conn) -> None:
    """Backfill pre-feature rows once per database; new turns seed their own items on write."""
    marker = conn.execute("SELECT 1 FROM review_sync_state WHERE id = 1").fetchone()
    if marker:
        return
    _sync_review_items(conn)
    conn.execute("INSERT INTO review_sync_state (id, backfilled_at) VALUES (1, now()) ON CONFLICT (id) DO NOTHING")


def record_quiz_answer(session_id: str, message_id: int, answer: int, elapsed_ms: Any = 0,
                       now: Optional[datetime] = None, confidence: Any = None,
                       hints_used: Any = 0) -> Optional[Dict[str, Any]]:
    """Persist a quick-check pick, log an attempt and advance its review schedule.

    Returns None when the assistant message does not exist in this session or has no quiz.
    The legacy ``messages.quiz_answer`` column keeps the latest pick; every pick is also
    appended to ``review_attempts`` and fed into the deterministic scheduler.
    """
    _ensure_schema()
    if not isinstance(answer, int) or isinstance(answer, bool) or answer < 0 or answer > 3:
        raise ValueError("answer must be an integer from 0 to 3")
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        raise ValueError("message_id must be an integer")
    ms = _clean_elapsed_ms(elapsed_ms)
    import remediation as _rem
    conf = _rem.clean_confidence(confidence)
    if confidence is not None and isinstance(confidence, str) and confidence.strip() and conf is None:
        raise ValueError("confidence must be sure, unsure or guess")
    try:
        hints_n = int(0 if hints_used is None else hints_used)
    except (TypeError, ValueError):
        raise ValueError("hints_used must be an integer")
    if isinstance(hints_used, bool) or hints_n < 0 or hints_n > _rem.HINT_RUNGS:
        raise ValueError("hints_used must be an integer from 0 to %d" % _rem.HINT_RUNGS)
    when = _utc_now(now)
    sid = str(session_id or "").strip()
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT m.id, m.session_id, m.quiz, m.blocks, COALESCE(NULLIF(btrim(s.title), ''), 'General') AS topic "
                "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
                "WHERE m.id = %s AND m.session_id = %s AND m.role = 'assistant' FOR UPDATE OF m",
                (mid, sid),
            ).fetchone()
            if not row or row.get("quiz") is None:
                return None
            conn.execute("UPDATE messages SET quiz_answer = %s, quiz_answered_at = now() WHERE id = %s", (int(answer), mid))
            _seed_message_review_items(conn, mid, sid, row.get("quiz"), row.get("blocks"), row.get("topic"))
            item = conn.execute("SELECT * FROM review_items WHERE item_key = %s FOR UPDATE", ("q:%d" % mid,)).fetchone()
            if item is None:
                return {
                    "session_id": sid, "message_id": mid, "answer": int(answer), "correct": None,
                    "first_attempt": True, "attempts": 1, "item": None, "first_answer": int(answer),
                }
            options = item.get("options") if isinstance(item.get("options"), list) else []
            answer_idx = int(item["answer"])
            correct = int(answer) == answer_idx
            grade = review_scheduler.quiz_grade(int(answer), answer_idx)
            prev = conn.execute(
                "SELECT selected FROM review_attempts WHERE item_id = %s ORDER BY id ASC", (int(item["id"]),)
            ).fetchall()
            first_attempt = len(prev) == 0
            first_answer = int(prev[0]["selected"]) if prev and prev[0].get("selected") is not None else int(answer)
            deadline_at = _nearest_exam_deadline_at(conn, when)
            new_state = review_scheduler.schedule({
                "interval_days": item.get("interval_days"), "ease": item.get("ease"),
                "reps": item.get("reps"), "lapses": item.get("lapses"), "streak": item.get("streak"),
            }, grade, now=when, deadline_at=deadline_at)
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, last_confidence = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                 new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if correct else 0,
                 new_state["last_reviewed_at"], conf, int(item["id"])),
            ).fetchone()
            rub_h, ev_h, prev_h, att_h = _chain_and_fsrs_conn(
                conn, item_id=int(item["id"]), origin="quiz", is_correct=bool(correct), grade=grade,
                confidence=conf, grader_type="deterministic", rubric_obj=options,
                evidence_obj={"selected": int(answer)}, prev_stability=item.get("fsrs_stability"),
                interval_days=new_state.get("interval_days"), when=when,
            )
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, elapsed_ms, reviewed_at, confidence, hints_used, origin, grader_type, rubric_hash, evidence_hash, prev_hash, attempt_hash) "
                "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, %s, %s, %s, 'quiz', 'deterministic', %s, %s, %s, %s)",
                (int(item["id"]), sid, int(answer), bool(correct), grade, ms, when, conf, hints_n, rub_h, ev_h, prev_h, att_h),
            )
            try:
                import ledger_db as _ledger_db
                _ledger_db.record_quiz_stat_conn(conn, fingerprint=item.get("fingerprint"), prompt=item.get("prompt"),
                                                 options=options, correct=bool(correct), selected=int(answer), when=when)
            except Exception as _ledger_err:
                print('[ledger] quiz stat failed message=%s: %r' % (mid, _ledger_err), flush=True)
    selected_text = str(options[int(answer)]) if 0 <= int(answer) < len(options) else ""
    correct_text = str(options[answer_idx]) if 0 <= answer_idx < len(options) else ""
    return {
        "session_id": sid,
        "message_id": mid,
        "answer": int(answer),
        "correct": bool(correct),
        "correct_answer": answer_idx,
        "question": str(item.get("prompt") or ""),
        "explanation": str(item.get("explanation") or ""),
        "selected_text": selected_text,
        "correct_text": correct_text,
        "grade": grade,
        "first_attempt": first_attempt,
        "first_answer": first_answer,
        "attempts": len(prev) + 1,
        "confidence": conf,
        "hints_used": hints_n,
        "item": _review_state_public(updated),
    }


def set_quiz_confidence(session_id: str, message_id: int, confidence: Any) -> Optional[Dict[str, Any]]:
    """Update the learner's confidence for an already stored quick check.

    Confidence is metacognitive metadata, not a grade: changing it never touches the
    answer, the review schedule or attempts. Returns None when the assistant message
    has no quick check for this session.
    """
    _ensure_schema()
    import remediation as _rem
    if confidence is None:
        conf = None
    else:
        if isinstance(confidence, bool) or not isinstance(confidence, str):
            raise ValueError("confidence must be sure, unsure or guess")
        raw = confidence.strip()
        if raw and _rem.clean_confidence(raw) is None:
            raise ValueError("confidence must be sure, unsure or guess")
        conf = _rem.clean_confidence(raw) if raw else None
    if isinstance(message_id, bool):
        raise ValueError("message_id must be an integer")
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        raise ValueError("message_id must be an integer")
    sid = str(session_id or "").strip()
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT m.id, m.session_id, m.quiz, m.blocks, COALESCE(NULLIF(btrim(s.title), ''), 'General') AS topic "
                "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
                "WHERE m.id = %s AND m.session_id = %s AND m.role = 'assistant' FOR UPDATE OF m",
                (mid, sid),
            ).fetchone()
            if not row or row.get("quiz") is None:
                return None
            _seed_message_review_items(conn, mid, sid, row.get("quiz"), row.get("blocks"), row.get("topic"))
            item = conn.execute("SELECT * FROM review_items WHERE item_key = %s FOR UPDATE", ("q:%d" % mid,)).fetchone()
            if item is None:
                return None
            updated = conn.execute(
                "UPDATE review_items SET last_confidence = %s, updated_at = now() WHERE id = %s RETURNING *",
                (conf, int(item["id"])),
            ).fetchone()
            last_att = conn.execute(
                "SELECT id FROM review_attempts WHERE item_id = %s ORDER BY id DESC LIMIT 1",
                (int(item["id"]),),
            ).fetchone()
            if last_att:
                conn.execute(
                    "UPDATE review_attempts SET confidence = %s WHERE id = %s",
                    (conf, int(last_att["id"])),
                )
                try:
                    conn.execute(
                        "INSERT INTO attempt_annotations (attempt_id, item_id, note_kind, value_text) "
                        "VALUES (%s, %s, 'post_answer_confidence', %s)",
                        (int(last_att["id"]), int(item["id"]), str(conf or "")),
                    )
                except Exception:
                    pass
    return {
        "session_id": sid,
        "message_id": mid,
        "confidence": conf,
        "item": _review_state_public(updated),
    }


def save_quiz_answer(session_id: str, message_id: int, answer: int) -> bool:
    """Persist which quiz option the learner picked for one assistant message."""
    return record_quiz_answer(session_id, message_id, answer) is not None


def _seed_selection_review_items(conn, selection_id: int, topic: str, result: Any) -> List[Dict[str, Any]]:
    """Materialize a saved selection's flashcard deck into standalone review_items.

    These rows have no source chat or message (both NULL) and cascade from
    saved_selections. Existing schedules survive re-seeding the same deck.
    """
    sid = int(selection_id)
    clean_topic = _review_topic(topic or "Saved selection")
    cards = []
    if isinstance(result, dict) and isinstance(result.get("cards"), list):
        cards = [c for c in result.get("cards") if isinstance(c, dict)]
    keep_keys: List[str] = []
    for idx, card in enumerate(cards[:8]):
        front = _LONG_DASH_RE.sub("-", str(card.get("front") or "")).strip()[:500]
        back = _LONG_DASH_RE.sub("-", str(card.get("back") or "")).strip()[:1000]
        if not front or not back:
            continue
        key = "s:%d:%d" % (sid, idx)
        keep_keys.append(key)
        conn.execute(
            "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, source_selection_id, "
            "block_index, card_index, topic, prompt, answer_text) "
            "VALUES (%s, 'flashcard', NULL, NULL, %s, NULL, %s, %s, %s, %s) "
            "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
            "answer_text = EXCLUDED.answer_text, source_selection_id = EXCLUDED.source_selection_id, updated_at = now() "
            "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
            "OR review_items.answer_text IS DISTINCT FROM EXCLUDED.answer_text OR review_items.source_selection_id IS DISTINCT FROM EXCLUDED.source_selection_id",
            (key, sid, idx, clean_topic, front, back),
        )
    if keep_keys:
        conn.execute(
            "DELETE FROM review_items ri WHERE ri.source_selection_id = %s AND NOT (ri.item_key = ANY(%s)) "
            "AND NOT EXISTS (SELECT 1 FROM review_attempts ra WHERE ra.item_id = ri.id)",
            (sid, keep_keys),
        )
    rows = conn.execute(
        "SELECT * FROM review_items WHERE source_selection_id = %s "
        "ORDER BY card_index ASC NULLS FIRST, id ASC",
        (sid,),
    ).fetchall()
    return [_review_state_public(r) for r in rows]


def _selection_public(row: Dict[str, Any], review_items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    ctx = row.get("context") if isinstance(row.get("context"), dict) else {}
    result = row.get("result") if isinstance(row.get("result"), dict) else {}
    return {
        "id": int(row["id"]),
        "session_id": row.get("session_id") or None,
        "source_message_id": int(row["source_message_id"]) if row.get("source_message_id") is not None else None,
        "action": row.get("action") or "note",
        "source": row.get("source") or "reply",
        "quote": row.get("quote") or "",
        "note": row.get("note") or "",
        "context": ctx,
        "result": result,
        "session_title": row.get("session_title") or "",
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "review_items": list(review_items or []),
    }


def save_selection(*, action: str = "note", source: str = "reply", quote: Any, note: Any = "",
                   session_id: Any = None, source_message_id: Any = None,
                   context: Any = None, result: Any = None, topic: Any = None) -> Dict[str, Any]:
    """Save a learner note or generated selection deck (with standalone review cards)."""
    _ensure_schema()
    act = str(action or "note").strip().lower()
    sel = selection_actions.normalize_selection({
        "quote": quote, "source": source or "reply", "action": act if act in selection_actions.ALL_ACTIONS else "note",
        "session_id": session_id, "message_id": source_message_id,
    })
    act = act if act in selection_actions.ALL_ACTIONS else "note"
    if note is not None and not isinstance(note, str):
        raise ValueError("note must be a string")
    clean_note = selection_actions._clean_block(note or "", 4000)
    ctx = dict(context) if isinstance(context, dict) else {}
    res = dict(result) if isinstance(result, dict) else {}
    try:
        if len(json.dumps(ctx, ensure_ascii=False)) > 16000:
            raise ValueError("selection context is too large")
        if len(json.dumps(res, ensure_ascii=False)) > 16000:
            raise ValueError("selection result is too large")
    except (TypeError, ValueError) as e:
        if isinstance(e, ValueError) and "too large" in str(e):
            raise
        raise ValueError("context and result must be JSON objects")
    if act == "flashcards":
        from learning_blocks import normalize_study_block
        block, err = normalize_study_block({
            "type": "flashcards", "title": res.get("title") or "Saved flashcards",
            "cards": res.get("cards"),
        })
        if block is None:
            raise ValueError(err or "flashcards are invalid")
        res = {
            "title": str(block.get("title") or "Saved flashcards")[:120],
            "topic": selection_actions._clean_inline(res.get("topic"), 80) or "Saved selection",
            "cards": block.get("cards") or [],
        }
    sid = sel.get("session_id")
    mid = sel.get("message_id")
    with _connect() as conn:
        with conn.transaction():
            if sid:
                srow = conn.execute("SELECT id, title FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
                if not srow:
                    raise ValueError("chat not found")
                session_title = str(srow.get("title") or "")
            else:
                session_title = ""
            if mid:
                mrow = conn.execute("SELECT id, session_id FROM messages WHERE id = %s", (mid,)).fetchone()
                if not mrow:
                    raise ValueError("message not found")
                if sid and str(mrow.get("session_id") or "") != sid:
                    raise ValueError("message not found for this chat")
                if not sid:
                    sid = str(mrow.get("session_id") or "") or None
            clean_topic = selection_actions._clean_inline(topic, 120)
            if not clean_topic:
                clean_topic = selection_actions._clean_inline(res.get("topic"), 120) if isinstance(res, dict) else ""
            if not clean_topic:
                clean_topic = session_title.strip() if session_title.strip() else "Saved selection"
            row = conn.execute(
                "INSERT INTO saved_selections (session_id, source_message_id, action, source, quote, note, context, result) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (sid, mid, act, sel["source"], sel["quote"], clean_note,
                 _jsonb(ctx), _jsonb(res)),
            ).fetchone()
            items = []
            if act == "flashcards":
                items = _seed_selection_review_items(conn, int(row["id"]), clean_topic, res)
            row = dict(row)
            row["session_title"] = session_title
    return _selection_public(row, items)


def _selection_review_map(conn, ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT * FROM review_items WHERE source_selection_id = ANY(%s) "
        "ORDER BY source_selection_id ASC, card_index ASC NULLS FIRST, id ASC",
        (ids,),
    ).fetchall()
    out: Dict[int, List[Dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(int(r["source_selection_id"]), []).append(_review_state_public(r))
    return out


def list_selections(limit: Any = 100, action: Optional[str] = None) -> List[Dict[str, Any]]:
    """List saved excerpts and generated flashcard decks, newest first."""
    _ensure_schema()
    try:
        lim = max(1, min(int(limit if limit is not None else 100), 300))
    except (TypeError, ValueError):
        lim = 100
    where: List[str] = []
    params: List[Any] = []
    if action:
        act = str(action).strip().lower()
        if act not in selection_actions.ALL_ACTIONS:
            raise ValueError("unsupported selection action")
        where.append("s.action = %s")
        params.append(act)
    sql = ("SELECT s.*, COALESCE(cs.title, '') AS session_title FROM saved_selections s "
           "LEFT JOIN chat_sessions cs ON cs.id = s.session_id")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY s.created_at DESC, s.id DESC LIMIT %s"
    params.append(lim)
    with _connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        ids = [int(r["id"]) for r in rows]
        rmap = _selection_review_map(conn, ids)
    return [_selection_public(r, rmap.get(int(r["id"]), [])) for r in rows]


def get_selection(selection_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        sid = int(selection_id)
    except (TypeError, ValueError):
        return None
    if isinstance(selection_id, bool) or sid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT s.*, COALESCE(cs.title, '') AS session_title FROM saved_selections s "
            "LEFT JOIN chat_sessions cs ON cs.id = s.session_id WHERE s.id = %s",
            (sid,),
        ).fetchone()
        if not row:
            return None
        rmap = _selection_review_map(conn, [sid])
    return _selection_public(row, rmap.get(sid, []))


def update_selection(selection_id: Any, data: Any) -> Optional[Dict[str, Any]]:
    """Edit a saved selection's personal note (only the note field is learner-editable)."""
    _ensure_schema()
    if not isinstance(data, dict):
        raise ValueError("selection update must be an object")
    try:
        sid = int(selection_id)
    except (TypeError, ValueError):
        raise ValueError("invalid selection id")
    if isinstance(selection_id, bool) or sid <= 0:
        raise ValueError("invalid selection id")
    if "note" not in data or not isinstance(data.get("note"), str):
        raise ValueError("note must be a string")
    note = selection_actions._clean_block(data.get("note"), 4000)
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "UPDATE saved_selections SET note = %s, updated_at = now() WHERE id = %s RETURNING id",
                (note, sid),
            ).fetchone()
            if not row:
                return None
    return get_selection(sid)


def delete_selection(selection_id: Any) -> bool:
    _ensure_schema()
    try:
        sid = int(selection_id)
    except (TypeError, ValueError):
        return False
    if isinstance(selection_id, bool) or sid <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM saved_selections WHERE id = %s RETURNING id", (sid,)).fetchone()
    return bool(row)


def get_message_selection_context(message_id: Any, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Ownership-checked stored message context for one highlighted excerpt."""
    _ensure_schema()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    if isinstance(message_id, bool) or mid <= 0:
        return None
    with _connect() as conn:
        params: List[Any] = [mid]
        sql = ("SELECT m.id, m.session_id, m.role, m.content, m.blocks, m.diagram, "
               "COALESCE(cs.title, '') AS session_title "
               "FROM messages m JOIN chat_sessions cs ON cs.id = m.session_id WHERE m.id = %s")
        if session_id:
            sql += " AND m.session_id = %s"
            params.append(str(session_id))
        row = conn.execute(sql, tuple(params)).fetchone()
    if not row:
        return None
    blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
    return {
        "id": int(row["id"]),
        "session_id": row.get("session_id") or "",
        "role": row.get("role") or "",
        "content": row.get("content") or "",
        "blocks": blocks,
        "diagram": row.get("diagram"),
        "session_title": row.get("session_title") or "",
    }


def _review_queue_public(row: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    pub = _review_state_public(row)
    pub["prompt"] = str(row.get("prompt") or "")
    if pub["kind"] == "quiz":
        opts = row.get("options") if isinstance(row.get("options"), list) else []
        pub["options"] = [str(o) for o in opts]
    else:
        pub["answer_text"] = str(row.get("answer_text") or "")
    due_at = row.get("due_at")
    pub["due"] = True if due_at is None else due_at <= now
    return pub


def _interleave_review_rows(rows: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Round-robin by topic so mixed review never serves a run of one topic."""
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for row in rows:
        key = str(row.get("topic") or "General").strip().lower() or "general"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)
    out: List[Dict[str, Any]] = []
    while len(out) < limit:
        progressed = False
        for key in order:
            if buckets[key] and len(out) < limit:
                out.append(buckets[key].pop(0))
                progressed = True
        if not progressed:
            break
    return out


def _attempt_rows_minimal(conn) -> List[Dict[str, Any]]:
    return conn.execute(
        "SELECT item_kind, is_correct, grade, reviewed_at FROM review_attempts ORDER BY reviewed_at DESC, id DESC"
    ).fetchall()


def _summary_from_rows(item_rows: List[Dict[str, Any]], attempt_rows: List[Dict[str, Any]], now: datetime) -> Dict[str, Any]:
    from datetime import timedelta
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = now - timedelta(days=7)
    out: Dict[str, Any] = {
        "total_items": 0, "due_now": 0, "due_reviews": 0, "new": 0, "learning": 0, "familiar": 0,
        "mastered": 0, "quiz": {"total": 0, "due": 0}, "flashcards": {"total": 0, "due": 0},
        "attempts_total": len(attempt_rows), "attempts_today": 0, "quiz_attempts_7d": 0,
        "quiz_correct_7d": 0, "accuracy_7d": None, "last_reviewed_at": None, "next_due_at": None,
    }
    next_due = None
    for row in item_rows:
        out["total_items"] += 1
        kind = row.get("kind") or ""
        stats = _review_state_public(row)
        due_at = row.get("due_at")
        snoozed = row.get("snoozed_until")
        if isinstance(snoozed, datetime) and snoozed > now:
            due_at = snoozed if due_at is None or snoozed > due_at else due_at
        is_due = True if due_at is None else due_at <= now
        if is_due:
            out["due_now"] += 1
            if int(row.get("reps") or 0) > 0:
                out["due_reviews"] += 1
            if kind == "quiz":
                out["quiz"]["due"] += 1
            elif kind == "flashcard":
                out["flashcards"]["due"] += 1
        elif due_at is not None and (next_due is None or due_at < next_due):
            next_due = due_at
        if kind == "quiz":
            out["quiz"]["total"] += 1
        elif kind == "flashcard":
            out["flashcards"]["total"] += 1
        status = stats["status"]
        if status in ("new", "learning", "familiar", "mastered"):
            out[status] += 1
    last = None
    for a in attempt_rows:
        ra = a.get("reviewed_at")
        if ra is not None:
            if last is None or ra > last:
                last = ra
            if ra >= day_start:
                out["attempts_today"] += 1
            if str(a.get("item_kind") or "") == "quiz" and ra >= week_start:
                out["quiz_attempts_7d"] += 1
                if a.get("is_correct"):
                    out["quiz_correct_7d"] += 1
    if out["quiz_attempts_7d"]:
        out["accuracy_7d"] = round(out["quiz_correct_7d"] * 100.0 / out["quiz_attempts_7d"], 1)
    out["last_reviewed_at"] = _iso(last)
    out["next_due_at"] = _iso(next_due)
    return out


def review_summary(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Counts for the learning ledger and review badge; never raises for empty data."""
    _ensure_schema()
    when = _utc_now(now)
    with _connect() as conn:
        _ensure_review_backfill(conn)
        item_rows = conn.execute(
            "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
            "last_result, last_reviewed_at, snoozed_until FROM review_items"
        ).fetchall()
        attempt_rows = _attempt_rows_minimal(conn)
    return _summary_from_rows(item_rows, attempt_rows, when)


def review_queue(mode: str = "due", kind: Optional[str] = None, limit: int = 30,
                 now: Optional[datetime] = None) -> Dict[str, Any]:
    """Mixed review queue (due first, round-robin by topic) plus its summary."""
    _ensure_schema()
    mode = str(mode or "due").strip().lower()
    if mode not in ("due", "all"):
        raise ValueError("mode must be due or all")
    kind = str(kind or "").strip().lower() or None
    if kind is not None and kind not in ("quiz", "flashcard"):
        raise ValueError("kind must be quiz or flashcard")
    try:
        limit = max(1, min(int(limit if limit is not None else 30), 100))
    except (TypeError, ValueError):
        limit = 30
    when = _utc_now(now)
    where: List[str] = []
    params: List[Any] = []
    if mode == "due":
        where.append("due_at <= %s")
        params.append(when)
        where.append("(snoozed_until IS NULL OR snoozed_until <= %s)")
        params.append(when)
    if kind is not None:
        where.append("kind = %s")
        params.append(kind)
    sql = "SELECT * FROM review_items"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY (reps = 0) ASC, due_at ASC, id ASC"
    with _connect() as conn:
        _ensure_review_backfill(conn)
        rows = conn.execute(sql, tuple(params)).fetchall()
    rows = _interleave_review_rows(rows, limit)
    return {
        "mode": mode, "kind": kind or "", "generated_at": _iso(when),
        "items": [_review_queue_public(r, when) for r in rows],
        "summary": review_summary(now=when),
    }


def review_items_for_message(message_id: int, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Public scheduling states attached to one assistant message (for chat/API hydration)."""
    _ensure_schema()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return []
    with _connect() as conn:
        _ensure_review_backfill(conn)
        rows = conn.execute(
            "SELECT * FROM review_items WHERE source_message_id = %s "
            "ORDER BY block_index ASC NULLS FIRST, card_index ASC NULLS FIRST, id ASC",
            (mid,),
        ).fetchall()
    return [_review_state_public(r) for r in rows]


def record_flashcard_grade(*, item_id: Any = None, message_id: Any = None, block_index: Any = None,
                           card_index: Any = None, grade: str = "good", elapsed_ms: Any = 0,
                           now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Record an Again/Hard/Good/Easy flashcard self-rating and reschedule the card."""
    _ensure_schema()
    grade = str(grade or "").strip().lower()
    if grade not in review_scheduler.GRADES:
        raise ValueError("grade must be one of again, hard, good, easy")
    ms = _clean_elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    iid = None
    if item_id is not None:
        if not isinstance(item_id, int) or isinstance(item_id, bool):
            raise ValueError("item_id must be an integer")
        iid = item_id
        if iid <= 0:
            raise ValueError("item_id must be positive")
    else:
        if message_id is None or block_index is None or card_index is None:
            raise ValueError("item_id or message_id, block_index and card_index are required")
        for val, label in ((message_id, "message_id"), (block_index, "block_index"), (card_index, "card_index")):
            if not isinstance(val, int) or isinstance(val, bool):
                raise ValueError("%s must be an integer" % label)
        mid = message_id; bidx = block_index; cidx = card_index
        if mid <= 0 or bidx < 0 or cidx < 0:
            raise ValueError("message_id must be positive; block_index and card_index must be non-negative integers")
    with _connect() as conn:
        with conn.transaction():
            if iid is not None:
                row = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (iid,)).fetchone()
            else:
                _sync_review_items(conn, message_id=mid)
                row = conn.execute(
                    "SELECT * FROM review_items WHERE item_key = %s FOR UPDATE",
                    ("f:%d:%d:%d" % (mid, bidx, cidx),),
                ).fetchone()
            if row is None:
                return None
            if row.get("kind") != "flashcard":
                raise ValueError("item is not a flashcard")
            deadline_at = _nearest_exam_deadline_at(conn, when)
            new_state = review_scheduler.schedule({
                "interval_days": row.get("interval_days"), "ease": row.get("ease"),
                "reps": row.get("reps"), "lapses": row.get("lapses"), "streak": row.get("streak"),
            }, grade, now=when, deadline_at=deadline_at)
            passed = grade in ("good", "easy")
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                 new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if passed else 0,
                 new_state["last_reviewed_at"], int(row["id"])),
            ).fetchone()
            rub_h, ev_h, prev_h, att_h = _chain_and_fsrs_conn(
                conn, item_id=int(row["id"]), origin="flashcard", is_correct=bool(passed), grade=grade,
                confidence=None, grader_type="self_report", rubric_obj=row.get("answer_text") or "",
                evidence_obj={"grade": grade}, prev_stability=row.get("fsrs_stability"),
                interval_days=new_state.get("interval_days"), when=when,
            )
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, elapsed_ms, reviewed_at, origin, grader_type, rubric_hash, evidence_hash, prev_hash, attempt_hash) "
                "VALUES (%s, 'flashcard', %s, NULL, %s, %s, %s, %s, 'flashcard', 'self_report', %s, %s, %s, %s)",
                (int(row["id"]), row.get("source_session_id"), bool(passed), grade, ms, when, rub_h, ev_h, prev_h, att_h),
            )
            item_key_value = str(row.get("item_key") or "")
            if item_key_value.startswith("v:"):
                try:
                    vid = int(item_key_value[2:])
                except ValueError:
                    vid = 0
                if vid > 0:
                    conn.execute(
                        "UPDATE vocabulary_entries SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                        "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, updated_at = now() WHERE id = %s",
                        (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                         new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if passed else 0,
                         new_state["last_reviewed_at"], vid),
                    )
    return {"item": _review_state_public(updated), "grade": grade, "is_correct": bool(passed)}


def mark_review_item_known(item_id: Any, elapsed_ms: Any = 0, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Fast-forward one review item the learner already knows (placement-style skip).

    Schedules the item with the Easy interval (a spot check returns in a few days)
    and logs a self-reported attempt so mastery and calibration stay honest.
    """
    _ensure_schema()
    if isinstance(item_id, bool):
        raise ValueError("item_id must be an integer")
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        raise ValueError("item_id must be an integer")
    if iid <= 0:
        raise ValueError("item_id must be positive")
    ms = _clean_elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (iid,)).fetchone()
            if row is None:
                return None
            state = {
                "interval_days": row.get("interval_days"), "ease": row.get("ease"),
                "reps": row.get("reps"), "lapses": row.get("lapses"), "streak": row.get("streak"),
                "leech": row.get("leech"), "relearn_step": row.get("relearn_step"),
            }
            scheduled = review_scheduler.schedule(state, "easy", now=when,
                                                  deadline_at=_nearest_exam_deadline_at(conn, when))
            rescued = review_scheduler.apply_rescue(state, scheduled, "easy", now=when)
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = 'easy', last_result = 1, last_reviewed_at = %s, "
                "leech = %s, relearn_step = %s, updated_at = now() WHERE id = %s RETURNING *",
                (rescued["due_at"], rescued["interval_days"], rescued["ease"], rescued["reps"],
                 rescued["lapses"], rescued["streak"], when,
                 bool(rescued.get("leech")), int(rescued.get("relearn_step") or 0), int(row["id"])),
            ).fetchone()
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, "
                "elapsed_ms, reviewed_at, confidence, detail) "
                "VALUES (%s, %s, %s, NULL, TRUE, 'easy', %s, %s, 'sure', %s)",
                (int(row["id"]), str(row.get("kind") or "quiz"), row.get("source_session_id"),
                 ms, when, _jsonb({"origin": "known", "known": True})),
            )
    return {"item": _review_state_public(updated), "grade": "easy", "is_correct": True, "known": True}


def review_quiz_answer(item_id: Any, selected: Any, elapsed_ms: Any = 0,
                       now: Optional[datetime] = None, confidence: Any = None,
                       hints_used: Any = 0) -> Optional[Dict[str, Any]]:
    """Server-grade a quick check in the review room, log the attempt and reschedule it."""
    _ensure_schema()
    if (not isinstance(item_id, int) or isinstance(item_id, bool) or
            not isinstance(selected, int) or isinstance(selected, bool)):
        raise ValueError("item_id and selected must be integers")
    iid, choice = item_id, selected
    if iid <= 0 or choice < 0 or choice > 3:
        raise ValueError("item_id must be positive and selected must be 0 to 3")
    ms = _clean_elapsed_ms(elapsed_ms)
    import remediation as _rem
    conf = _rem.clean_confidence(confidence)
    if confidence is not None and isinstance(confidence, str) and confidence.strip() and conf is None:
        raise ValueError("confidence must be sure, unsure or guess")
    try:
        hints_n = int(0 if hints_used is None else hints_used)
    except (TypeError, ValueError):
        raise ValueError("hints_used must be an integer")
    if isinstance(hints_used, bool) or hints_n < 0 or hints_n > _rem.HINT_RUNGS:
        raise ValueError("hints_used must be an integer from 0 to %d" % _rem.HINT_RUNGS)
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (iid,)).fetchone()
            if row is None:
                return None
            if row.get("kind") != "quiz":
                raise ValueError("item is not a quiz")
            options = row.get("options") if isinstance(row.get("options"), list) else []
            if row.get("answer") is None:
                raise ValueError("quiz item has no answer key")
            answer_idx = int(row["answer"])
            correct = choice == answer_idx
            grade = review_scheduler.quiz_grade(choice, answer_idx)
            deadline_at = _nearest_exam_deadline_at(conn, when)
            new_state = review_scheduler.schedule({
                "interval_days": row.get("interval_days"), "ease": row.get("ease"),
                "reps": row.get("reps"), "lapses": row.get("lapses"), "streak": row.get("streak"),
            }, grade, now=when, deadline_at=deadline_at)
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, last_confidence = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                 new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if correct else 0,
                 new_state["last_reviewed_at"], conf, iid),
            ).fetchone()
            rub_h, ev_h, prev_h, att_h = _chain_and_fsrs_conn(
                conn, item_id=iid, origin="review_room", is_correct=bool(correct), grade=grade,
                confidence=conf, grader_type="deterministic", rubric_obj=row.get("options") or [],
                evidence_obj={"selected": choice}, prev_stability=row.get("fsrs_stability"),
                interval_days=new_state.get("interval_days"), when=when,
            )
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, elapsed_ms, reviewed_at, confidence, hints_used, origin, grader_type, rubric_hash, evidence_hash, prev_hash, attempt_hash) "
                "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, %s, %s, %s, 'review_room', 'deterministic', %s, %s, %s, %s)",
                (iid, row.get("source_session_id"), choice, bool(correct), grade, ms, when, conf, hints_n, rub_h, ev_h, prev_h, att_h),
            )
            # Keep the chat's own quick-check state in sync so the digest, history and
            # loose-ends scan do not treat a review-room answered quiz as unanswered.
            item_key = str(row.get("item_key") or "")
            if item_key.startswith("q:"):
                try:
                    q_mid = int(item_key[2:])
                except (TypeError, ValueError):
                    q_mid = 0
                if q_mid > 0:
                    conn.execute(
                        "UPDATE messages SET quiz_answer = COALESCE(quiz_answer, %s), "
                        "quiz_answered_at = COALESCE(quiz_answered_at, %s) WHERE id = %s AND quiz IS NOT NULL",
                        (choice, when, q_mid),
                    )
    return {
        "item_id": iid,
        "selected": choice,
        "correct": bool(correct),
        "correct_answer": answer_idx,
        "question": str(row.get("prompt") or ""),
        "explanation": str(row.get("explanation") or ""),
        "selected_text": str(options[choice]) if 0 <= choice < len(options) else "",
        "correct_text": str(options[answer_idx]) if 0 <= answer_idx < len(options) else "",
        "grade": grade,
        "confidence": conf,
        "hints_used": hints_n,
        "item": _review_state_public(updated),
    }


def mastery(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Learning ledger grouped by topic plus recent attempts (the Learning map)."""
    _ensure_schema()
    when = _utc_now(now)
    with _connect() as conn:
        _ensure_review_backfill(conn)
        item_rows = conn.execute(
            "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
            "last_result, last_reviewed_at, snoozed_until FROM review_items"
        ).fetchall()
        attempt_rows = conn.execute(
            "SELECT a.id, a.item_id, a.item_kind, a.session_id, a.selected, a.is_correct, a.grade, a.elapsed_ms, "
            "a.reviewed_at, ri.topic, ri.prompt, ri.options, ri.answer, ri.answer_text "
            "FROM review_attempts a JOIN review_items ri ON ri.id = a.item_id "
            "ORDER BY a.reviewed_at DESC, a.id DESC"
        ).fetchall()
    summary = _summary_from_rows(item_rows, attempt_rows, when)

    def new_topic(name: str) -> Dict[str, Any]:
        return {"topic": name, "total": 0, "quiz": 0, "flashcard": 0, "due": 0, "new": 0, "learning": 0,
                "familiar": 0, "mastered": 0, "attempts": 0, "quiz_attempts": 0, "quiz_correct": 0,
                "quiz_accuracy": None, "flashcard_attempts": 0, "flashcard_recalls": 0, "last_reviewed_at": None,
                "elapsed_ms_total": 0, "elapsed_ms_count": 0, "avg_elapsed_sec": None}

    topics: Dict[str, Dict[str, Any]] = {}
    last_seen: Dict[str, datetime] = {}
    for row in item_rows:
        name = str(row.get("topic") or "General").strip() or "General"
        t = topics.setdefault(name, new_topic(name))
        t["total"] += 1
        pub = _review_state_public(row)
        kind = pub["kind"]
        if kind == "quiz":
            t["quiz"] += 1
        elif kind == "flashcard":
            t["flashcard"] += 1
        if row.get("due_at") is None or row.get("due_at") <= when:
            t["due"] += 1
        if pub["status"] in ("new", "learning", "familiar", "mastered"):
            t[pub["status"]] += 1
        ra = row.get("last_reviewed_at")
        if ra is not None and (name not in last_seen or ra > last_seen[name]):
            last_seen[name] = ra
    misconceptions: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for a in attempt_rows:
        name = str(a.get("topic") or "General").strip() or "General"
        t = topics.setdefault(name, new_topic(name))
        t["attempts"] += 1
        elapsed = a.get("elapsed_ms")
        if elapsed is not None:
            try:
                ems = max(0, int(elapsed))
            except (TypeError, ValueError):
                ems = 0
            t["elapsed_ms_total"] += ems
            t["elapsed_ms_count"] += 1
        if str(a.get("item_kind") or "") == "quiz":
            t["quiz_attempts"] += 1
            if a.get("is_correct"):
                t["quiz_correct"] += 1
            else:
                opts = a.get("options") if isinstance(a.get("options"), list) else []
                sel = a.get("selected")
                ans = a.get("answer")
                if sel is not None and 0 <= int(sel) < len(opts) and ans is not None and 0 <= int(ans) < len(opts):
                    sel_text = str(opts[int(sel)])[:160]
                    corr_text = str(opts[int(ans)])[:160]
                    key = (name, sel_text, corr_text)
                    mc = misconceptions.setdefault(key, {
                        "topic": name, "selected_text": sel_text, "correct_text": corr_text,
                        "count": 0, "example_prompt": str(a.get("prompt") or "")[:180],
                    })
                    mc["count"] += 1
        else:
            t["flashcard_attempts"] += 1
            if str(a.get("grade") or "") in ("good", "easy"):
                t["flashcard_recalls"] += 1
        ra = a.get("reviewed_at")
        if ra is not None and (name not in last_seen or ra > last_seen[name]):
            last_seen[name] = ra
    topic_list = []
    for name, t in topics.items():
        t["quiz_accuracy"] = round(t["quiz_correct"] * 100.0 / t["quiz_attempts"], 1) if t["quiz_attempts"] else None
        t["avg_elapsed_sec"] = round(t["elapsed_ms_total"] / 1000.0 / t["elapsed_ms_count"], 1) if t["elapsed_ms_count"] else None
        t["last_reviewed_at"] = _iso(last_seen.get(name))
        topic_list.append(t)
    topic_list.sort(key=lambda t: (-t["due"], -t["attempts"], -t["total"], t["topic"].lower()))
    totals = new_topic("All topics")
    totals["total"] = sum(t["total"] for t in topic_list)
    totals["quiz"] = sum(t["quiz"] for t in topic_list)
    totals["flashcard"] = sum(t["flashcard"] for t in topic_list)
    totals["due"] = sum(t["due"] for t in topic_list)
    for key in ("new", "learning", "familiar", "mastered", "attempts", "quiz_attempts", "quiz_correct",
                "flashcard_attempts", "flashcard_recalls", "elapsed_ms_total", "elapsed_ms_count"):
        totals[key] = sum(t[key] for t in topic_list)
    totals["quiz_accuracy"] = round(totals["quiz_correct"] * 100.0 / totals["quiz_attempts"], 1) if totals["quiz_attempts"] else None
    totals["avg_elapsed_sec"] = round(totals["elapsed_ms_total"] / 1000.0 / totals["elapsed_ms_count"], 1) if totals["elapsed_ms_count"] else None
    last_all = max(last_seen.values()) if last_seen else None
    totals["last_reviewed_at"] = _iso(last_all)
    recent = []
    for a in attempt_rows[:10]:
        opts = a.get("options") if isinstance(a.get("options"), list) else []
        sel = a.get("selected")
        ans = a.get("answer")
        recent.append({
            "item_id": int(a["item_id"]),
            "kind": a.get("item_kind") or "",
            "topic": str(a.get("topic") or "General"),
            "prompt": str(a.get("prompt") or "")[:180],
            "grade": a.get("grade"),
            "selected": int(sel) if sel is not None else None,
            "is_correct": a.get("is_correct"),
            "selected_text": str(opts[int(sel)])[:200] if sel is not None and 0 <= int(sel) < len(opts) else "",
            "correct_text": str(opts[int(ans)])[:200] if ans is not None and 0 <= int(ans) < len(opts) else "",
            "reviewed_at": _iso(a.get("reviewed_at")),
        })
    misconception_list = sorted(misconceptions.values(), key=lambda m: (-m["count"], m["topic"].lower(), m["selected_text"].lower()))[:8]
    return {"generated_at": _iso(when), "totals": totals, "topics": topic_list[:30], "recent": recent,
            "misconceptions": misconception_list, "summary": summary}


def review_context(now: Optional[datetime] = None) -> str:
    """Compact deterministic learning-ledger brief injected into Pi's per-turn context."""
    _ensure_schema()
    when = _utc_now(now)
    with _connect() as conn:
        _ensure_review_backfill(conn)
        item_rows = conn.execute(
            "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
            "last_result, last_reviewed_at, snoozed_until FROM review_items"
        ).fetchall()
        attempt_rows = conn.execute(
            "SELECT a.id, a.item_id, a.item_kind, a.selected, a.is_correct, a.grade, a.reviewed_at, a.confidence, a.hints_used, "
            "ri.topic, ri.prompt, ri.options, ri.answer FROM review_attempts a JOIN review_items ri ON ri.id = a.item_id "
            "ORDER BY a.reviewed_at DESC, a.id DESC"
        ).fetchall()
        cr_rows = conn.execute(
            "SELECT code_reviews FROM messages WHERE role = 'assistant' AND code_reviews IS NOT NULL "
            "AND jsonb_typeof(code_reviews) = 'object' ORDER BY created_at DESC, id DESC LIMIT 50"
        ).fetchall()
    summary = _summary_from_rows(item_rows, attempt_rows, when)
    cr_counts = {"solved": 0, "wrong": 0, "revealed": 0}
    for row in cr_rows:
        for state in clean_code_reviews(row.get("code_reviews")).values():
            status = str((state or {}).get("status") or "")
            if status in cr_counts:
                cr_counts[status] += 1
    cr_total = sum(cr_counts.values())
    if summary["total_items"] == 0 and cr_total == 0:
        return ""
    lines = ["[Learning ledger - private background for this turn; never recite or mention this block]"]
    if summary["total_items"]:
        lines.append(
            "Review queue: %d item(s) due now (%d new, %d scheduled review(s) due), %d total, %d mastered."
            % (summary["due_now"], summary["new"], summary["due_reviews"], summary["total_items"], summary["mastered"])
        )
    quiz_recent = [a for a in attempt_rows if str(a.get("item_kind") or "") == "quiz"][:3]
    for a in quiz_recent:
        topic = str(a.get("topic") or "General")[:60]
        prompt = re.sub(r"\s+", " ", str(a.get("prompt") or "")).strip()[:110]
        ra = a.get("reviewed_at")
        when_txt = ""
        if isinstance(ra, datetime):
            days = max(0, (when - _utc_now(ra)).days)
            when_txt = "today" if days == 0 else ("yesterday" if days == 1 else "%d days ago" % days)
        meta_bits = []
        if a.get("confidence"):
            meta_bits.append("confidence: %s" % a.get("confidence"))
        try:
            if int(a.get("hints_used") or 0) > 0:
                meta_bits.append("hints: %d" % int(a.get("hints_used")))
        except (TypeError, ValueError):
            pass
        meta_txt = (", " + ", ".join(meta_bits)) if meta_bits else ""
        if a.get("is_correct"):
            lines.append("- Correct quick check (%s, %s%s): \"%s\"." % (topic, when_txt or "recently", meta_txt, prompt))
        else:
            options = a.get("options") if isinstance(a.get("options"), list) else []
            sel = a.get("selected")
            ans = a.get("answer")
            chosen = str(options[int(sel)]) if sel is not None and 0 <= int(sel) < len(options) else "an answer"
            right = str(options[int(ans)]) if ans is not None and 0 <= int(ans) < len(options) else "the correct option"
            lines.append(
                "- Missed quick check (%s, %s%s): \"%s\". Chose \"%s\"; correct is \"%s\". If relevant, gently re-teach the idea or offer a fresh check; do not repeat the same question unprompted."
                % (topic, when_txt or "recently", meta_txt, prompt, chosen[:70], right[:70])
            )
    again_cards = []
    seen_cards = set()
    for a in attempt_rows:
        if str(a.get("item_kind") or "") != "flashcard" or str(a.get("grade") or "") != "again":
            continue
        iid = int(a.get("item_id") or 0)
        if iid in seen_cards:
            continue
        seen_cards.add(iid)
        again_cards.append(re.sub(r"\s+", " ", str(a.get("prompt") or "")).strip()[:90])
        if len(again_cards) >= 2:
            break
    if again_cards:
        lines.append("- Flashcards marked Again recently: " + "; ".join("\"%s\"" % c for c in again_cards) + ".")
    if cr_total:
        lines.append("- Code reviews saved: %d solved, %d still to solve, %d revealed."
                     % (cr_counts["solved"], cr_counts["wrong"], cr_counts["revealed"]))
    footer = "Use this only when it helps tailor teaching or when the learner asks what to study. Do not interrupt the current question to run a review."
    header, body_lines = lines[0], lines[1:]
    # Keep whole lines only: drop the oldest lower-priority detail lines, never the footer.
    while body_lines and len("\n".join([header] + body_lines + [footer])) > 1500:
        body_lines.pop()
    return "\n".join([header] + body_lines + [footer])


def save_code_review(
    session_id: str,
    message_id: int,
    block_index: int,
    marked: Any = None,
    explanation: Any = "",
    action: str = "check",
    *,
    verdict_choice: Any = None,
    confidence: Any = "",
    help: Any = None,
    fix_mode: Any = "",
    fix_choice: Any = None,
    fix_input: Any = "",
    fix_explanation: Any = "",
    report_kind: Any = "",
    report_note: Any = "",
    now: Any = None,
) -> Optional[Dict[str, Any]]:
    """Evaluate and persist one learner submission for an assistant codereview block.

    Uses verdict-first checking plus the staged fix task; a fix card is not locked
    after a correct verdict until the fix stage is solved or revealed/skipped.
    """
    _ensure_schema()
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    if isinstance(message_id, bool) or isinstance(block_index, bool):
        raise ValueError("message_id and block_index must be integers")
    try:
        mid = int(message_id)
        bidx = int(block_index)
    except (TypeError, ValueError):
        raise ValueError("message_id and block_index must be integers")
    if bidx < 0:
        raise ValueError("block_index must be 0 or greater")
    from learning_blocks import (
        _now_iso, code_review_fingerprint, evaluate_code_review, normalize_study_block,
    )
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT id, role, blocks, code_reviews FROM messages WHERE id = %s AND session_id = %s FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not row or row.get("role") != "assistant":
                return None
            blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
            if bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
                return None
            if str(blocks[bidx].get("type") or "").strip().lower() != "codereview":
                return None
            block, _err = normalize_study_block(blocks[bidx])
            if block is None:
                return None
            states = clean_code_reviews(row.get("code_reviews"))
            key = str(bidx)
            existing = states.get(key)
            act = str(action or "check").strip().lower()
            if act not in ("check", "fix", "reveal", "report"):
                raise ValueError("action must be check, fix, reveal or report")
            locked = bool(existing and existing.get("stage") == "done"
                          and existing.get("status") in ("solved", "revealed"))
            if act == "report":
                if not existing or not isinstance(existing, dict):
                    raise ValueError("attempt or reveal the code check before reporting it")
                rk = str(report_kind or "other").strip().lower()
                if rk not in ("wrong_snippet", "fix_dispute", "other"):
                    rk = "other"
                note = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(report_note or ""))).strip()[:300]
                updated = dict(existing)
                updated["reported"] = True
                updated["report_kind"] = rk
                updated["report_note"] = note
                updated["last_at"] = _now_iso(now)
                clean_state = clean_code_reviews({key: updated}).get(key, updated)
                states[key] = clean_state
                conn.execute("UPDATE messages SET code_reviews = %s WHERE id = %s", (_jsonb(states), mid))
                _sol = None
                try:
                    import code_verify as _cv
                    _sol = _cv.solution_payload(block, clean_state)
                except Exception:
                    _sol = None
                return {"message_id": mid, "block_index": bidx, "state": clean_state, "locked": locked, "solution": _sol}
            if locked:
                return {"message_id": mid, "block_index": bidx, "state": existing, "locked": True}
            state = evaluate_code_review(
                block,
                prev=existing,
                action=act,
                verdict_choice=verdict_choice,
                marked=marked if marked is not None else [],
                explanation=explanation if explanation is not None else "",
                confidence=confidence,
                help=help,
                fix_mode=fix_mode,
                fix_choice=fix_choice,
                fix_input=fix_input,
                fix_explanation=fix_explanation,
                now=now,
            )
            state = clean_code_reviews({key: state}).get(key, state)
            states[key] = state
            conn.execute("UPDATE messages SET code_reviews = %s WHERE id = %s", (_jsonb(states), mid))
            try:
                import ledger_db as _ledger_db
                _ledger_db.seed_for_message_conn(conn, mid)
            except Exception as _ledger_err:
                print('[ledger] code review seed failed message=%s: %r' % (mid, _ledger_err), flush=True)
            locked_new = bool(state.get("stage") == "done" and state.get("status") in ("solved", "revealed"))
            _sol = None
            _feed = ""
            try:
                import code_verify as _cv
                _sol = _cv.solution_payload(block, state)
                if act == "fix":
                    _feed = _cv.fix_feedback(block, state)
            except Exception:
                _sol, _feed = None, ""
    out = {'message_id': mid, 'block_index': bidx, 'state': state, 'locked': locked_new}
    if _sol is not None:
        out["solution"] = _sol
    if _feed:
        out["fix_feedback"] = _feed
    out["result_meta"] = {
        'bug_family': block.get('bug_family') or '',
        'status': state.get('status') or '',
        'first_attempt': int(state.get('attempts') or 0) == 1,
        'fix_ok': state.get('fix_ok') is True,
        'action': act,
    }
    try:
        import code_verify as _cv
        judge_fb = _cv.judge_feedback(block, state)
        if judge_fb:
            out["judge_feedback"] = judge_fb
        wit = _cv.witness_payload(block, state)
        if wit:
            out["witness"] = wit
    except Exception:
        pass
    return out

def dictation_entries(limit: int = DICTATION_LOG_LIMIT) -> List[Dict[str, Any]]:
    """Recent spoken turns with speech speed stats, newest first (flight log rows)."""
    _ensure_schema()
    limit = max(1, min(int(limit or DICTATION_LOG_LIMIT), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, session_id, content, dictation, created_at FROM messages "
            "WHERE role = 'user' AND dictation IS NOT NULL AND dictation ? 'wpm' "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (limit,),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        stats = clean_dictation(row.get("dictation"))
        if not stats:
            continue
        out.append({
            "id": int(row["id"]),
            "session_id": row.get("session_id"),
            "preview": derive_preview(row.get("content") or "", 130),
            "created_at": _iso(row.get("created_at")),
            **stats,
        })
    return out


def dictation_summary() -> Dict[str, Any]:
    """Aggregate speech speed stats across all persisted dictations."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS count, "
            "COALESCE(SUM((dictation->>'words')::int), 0) AS total_words, "
            "COALESCE(SUM((dictation->>'audio_sec')::numeric), 0) AS total_audio_sec, "
            "COALESCE(MAX((dictation->>'wpm')::int), 0) AS best_wpm, "
            "COALESCE(ROUND(AVG((dictation->>'wpm')::numeric)), 0) AS avg_wpm "
            "FROM messages WHERE role = 'user' AND dictation IS NOT NULL AND dictation ? 'wpm'"
        ).fetchone()
    return {
        "count": int(row.get("count") or 0),
        "avg_wpm": int(row.get("avg_wpm") or 0),
        "best_wpm": int(row.get("best_wpm") or 0),
        "total_words": int(row.get("total_words") or 0),
        "total_audio_sec": round(float(row.get("total_audio_sec") or 0.0), 1),
    }


def dictation_log(limit: int = DICTATION_LOG_LIMIT) -> Dict[str, Any]:
    """Flight log payload: recent dictations plus overall speed summary."""
    entries = dictation_entries(limit)
    summary = dictation_summary()
    summary["latest_wpm"] = entries[0]["wpm"] if entries else 0
    return {"entries": entries, "summary": summary}


def learner_messages(limit: int = LEARNER_MESSAGES_LIMIT) -> Dict[str, Any]:
    """Latest non-empty learner messages across all chats, newest first, plus total count."""
    _ensure_schema()
    limit = max(1, min(int(limit or LEARNER_MESSAGES_LIMIT), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.session_id, m.content, m.created_at, s.title AS session_title, "
            "COUNT(*) OVER() AS total "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.role = 'user' AND btrim(m.content) <> '' "
            "ORDER BY m.created_at DESC, m.id DESC LIMIT %s",
            (limit,),
        ).fetchall()
    total = int(rows[0].get("total") or 0) if rows else 0
    out = [{
        "id": int(r["id"]),
        "session_id": r["session_id"],
        "session_title": r.get("session_title") or "",
        "content": r.get("content") or "",
        "created_at": _iso(r.get("created_at")),
    } for r in rows]
    return {"messages": out, "total": total}


def get_writing_review(fingerprint: str) -> Optional[Dict[str, Any]]:
    """Return the cached Writing coach review for this message fingerprint, if present."""
    _ensure_schema()
    fp = str(fingerprint or "").strip()[:128]
    if not fp:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT fingerprint, message_count, result, created_at FROM writing_reviews WHERE fingerprint = %s",
            (fp,),
        ).fetchone()
    if not row:
        return None
    result = row.get("result")
    if not isinstance(result, dict):
        return None
    return {
        "fingerprint": row["fingerprint"],
        "message_count": int(row.get("message_count") or 0),
        "result": result,
        "created_at": _iso(row.get("created_at")),
    }


def save_writing_review(fingerprint: str, result: Dict[str, Any], message_count: int) -> Dict[str, Any]:
    """Insert or refresh a cached Writing coach review; keep only the latest 20."""
    _ensure_schema()
    fp = str(fingerprint or "").strip()[:128]
    if not fp:
        raise ValueError("fingerprint is required")
    if not isinstance(result, dict):
        raise ValueError("review result must be an object")
    try:
        count = max(0, int(message_count or 0))
    except (TypeError, ValueError):
        count = 0
    clean_result = _strip_long_dashes_obj(result)
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO writing_reviews (fingerprint, message_count, result, created_at) "
            "VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (fingerprint) DO UPDATE SET message_count = EXCLUDED.message_count, "
            "result = EXCLUDED.result, created_at = now() "
            "RETURNING fingerprint, message_count, result, created_at",
            (fp, count, _jsonb(clean_result)),
        ).fetchone()
        conn.execute(
            "DELETE FROM writing_reviews WHERE id NOT IN ("
            "SELECT id FROM writing_reviews ORDER BY created_at DESC, id DESC LIMIT %s)",
            (WRITING_REVIEW_LIMIT,),
        )
    return {
        "fingerprint": row["fingerprint"],
        "message_count": int(row.get("message_count") or 0),
        "result": row.get("result") if isinstance(row.get("result"), dict) else clean_result,
        "created_at": _iso(row.get("created_at")),
    }


LIBRARY_MESSAGE_LIMIT = 80
LIBRARY_ITEM_LIMIT = 160
LIBRARY_LABELS = {
    "flowchart": "Flowchart",
    "mindmap": "Mind map",
    "timeline": "Timeline",
    "compare": "Compare",
    "terms": "Key terms",
    "steps": "Steps",
    "flashcards": "Flashcards",
    "codereview": "Code review",
    "cloze": "Cloze",
    "shortanswer": "Short answer",
    "worked": "Worked solution",
    "graph": "Graph",
    "sql": "SQL query",
    "mnemonic": "Number memory",
    "quiz": "Quick check",
    "diagram": "Diagram",
}


def _lib_text(value: Any, limit: int) -> str:
    text = _LONG_DASH_RE.sub("-", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].strip()


def _block_library_item(block: Dict[str, Any], idx: int, mid: int, base: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    btype = str(block.get("type") or "")
    if btype not in LIBRARY_LABELS:
        return None
    title = _lib_text(block.get("title") or "", 110)
    meta = ""
    preview = ""
    if btype == "flowchart":
        nodes = [n for n in (block.get("nodes") or []) if isinstance(n, dict)]
        edges = [e for e in (block.get("edges") or []) if isinstance(e, dict)]
        title = title or "Flowchart"
        meta = "%d step%s - %d arrow%s" % (len(nodes), "" if len(nodes) == 1 else "s", len(edges), "" if len(edges) == 1 else "s")
        preview = " -> ".join(_lib_text(n.get("label"), 44) for n in nodes[:4] if n.get("label"))
    elif btype == "mindmap":
        branches = [b for b in (block.get("branches") or []) if isinstance(b, dict)]
        title = title or _lib_text(block.get("center"), 110) or "Mind map"
        meta = "%d branch%s" % (len(branches), "" if len(branches) == 1 else "es")
        preview = ", ".join(_lib_text(b.get("label"), 40) for b in branches[:4] if b.get("label"))
    elif btype == "timeline":
        events = [e for e in (block.get("events") or []) if isinstance(e, dict)]
        title = title or "Timeline"
        meta = "%d event%s" % (len(events), "" if len(events) == 1 else "s")
        preview = "; ".join("%s: %s" % (_lib_text(e.get("when"), 24), _lib_text(e.get("title"), 60)) for e in events[:2] if e.get("when") or e.get("title"))
    elif btype == "compare":
        columns = [str(c) for c in (block.get("columns") or []) if str(c).strip()]
        rows = [r for r in (block.get("rows") or []) if isinstance(r, dict)]
        title = title or "Compare"
        meta = "%d row%s across %d column%s" % (len(rows), "" if len(rows) == 1 else "s", len(columns), "" if len(columns) == 1 else "s")
        preview = " vs ".join(_lib_text(c, 50) for c in columns[:4])
    elif btype == "terms":
        items = [i for i in (block.get("items") or []) if isinstance(i, dict)]
        title = title or "Key terms"
        meta = "%d term%s" % (len(items), "" if len(items) == 1 else "s")
        preview = ", ".join(_lib_text(i.get("term"), 40) for i in items[:5] if i.get("term"))
    elif btype == "steps":
        steps = [i for i in (block.get("steps") or []) if isinstance(i, dict)]
        title = title or "Steps"
        meta = "%d step%s" % (len(steps), "" if len(steps) == 1 else "s")
        preview = " -> ".join(_lib_text(i.get("title"), 46) for i in steps[:4] if i.get("title"))
    elif btype == "flashcards":
        cards = [c for c in (block.get("cards") or []) if isinstance(c, dict)]
        title = title or "Flashcards"
        meta = "%d card%s" % (len(cards), "" if len(cards) == 1 else "s")
        preview = _lib_text(cards[0].get("front"), 180) if cards else ""
    elif btype == "mnemonic":
        chunks = [c for c in (block.get("chunks") or []) if isinstance(c, dict)]
        number = _lib_text(block.get("number"), 80)
        title = title or ("Number " + number if number else "Number memory")
        meta = "%s - %d scene%s" % (number or "Digits", len(chunks), "" if len(chunks) == 1 else "s")
        preview = _lib_text(block.get("story"), 180) or ", ".join(_lib_text(c.get("scene"), 60) for c in chunks[:2] if c.get("scene"))
    elif btype == "codereview":
        lines = len(str(block.get("code") or "").splitlines())
        lang = _lib_text(block.get("language"), 30) or "Code"
        title = title or "Check this code"
        meta = "%s - %d line%s" % (lang, lines, "" if lines == 1 else "s")
        preview = _lib_text(block.get("prompt"), 200)
    elif btype == "cloze":
        items = [i for i in (block.get("items") or []) if isinstance(i, dict)]
        blanks = sum(max(1, str(i.get("text") or "").count("{{")) for i in items)
        title = title or "Cloze"
        meta = "%d item%s - %d blank%s" % (len(items), "" if len(items) == 1 else "s", blanks, "" if blanks == 1 else "s")
        preview = _lib_text(re.sub(r"\{\{([^{}]+)\}\}", lambda m: "[" + m.group(1).split("|")[0] + "]", str(items[0].get("text") or "")) if items else "", 200)
    elif btype == "shortanswer":
        title = title or "Short answer"
        accepted = block.get("accepted") if isinstance(block.get("accepted"), list) else []
        meta = "Typed recall - %d accepted" % len(accepted) if accepted else "Typed numeric recall"
        preview = _lib_text(block.get("prompt"), 200)
    elif btype == "worked":
        steps = [i for i in (block.get("steps") or []) if isinstance(i, dict)]
        title = title or "Worked solution"
        meta = "%d step%s" % (len(steps), "" if len(steps) == 1 else "s")
        preview = _lib_text(block.get("problem"), 200)
    elif btype == "graph":
        title = title or "Graph"
        kind = _lib_text(block.get("kind"), 30) or "function"
        meta = "Graph - " + kind
        preview = _lib_text(block.get("prompt") or block.get("title") or block.get("caption") or "Interactive graph", 200)
    elif btype == "sql":
        title = title or "SQL query"
        meta = "SQL lab - " + (_lib_text(block.get("dataset"), 40) or "dataset")
        preview = _lib_text(block.get("prompt"), 200)
    if not preview:
        preview = meta
    return {
        "id": "%d-b%d" % (mid, idx),
        "message_id": mid,
        "session_id": base["session_id"],
        "session_title": base["session_title"],
        "created_at": base["created_at"],
        "category": "study",
        "type": btype,
        "label": LIBRARY_LABELS[btype],
        "title": title or LIBRARY_LABELS[btype],
        "meta": meta[:90],
        "preview": preview[:220],
    }


def study_library(limit: int = LIBRARY_MESSAGE_LIMIT) -> Dict[str, Any]:
    """Study aids, quizzes and diagrams saved across all chats, newest first."""
    _ensure_schema()
    limit = max(1, min(int(limit or LIBRARY_MESSAGE_LIMIT), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.session_id, m.quiz, m.quiz_answer, m.diagram, m.blocks, m.created_at, "
            "s.title AS session_title "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.role = 'assistant' AND ("
            "  (jsonb_typeof(m.blocks) = 'array' AND jsonb_array_length(m.blocks) > 0) OR "
            "  m.quiz IS NOT NULL OR "
            "  (m.diagram IS NOT NULL AND btrim(m.diagram) <> '')) "
            "ORDER BY m.created_at DESC, m.id DESC LIMIT %s",
            (limit,),
        ).fetchall()
    items: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {k: 0 for k in LIBRARY_LABELS}
    for row in rows:
        if len(items) >= LIBRARY_ITEM_LIMIT:
            break
        mid = int(row["id"])
        base = {
            "session_id": row.get("session_id") or "",
            "session_title": _lib_text(row.get("session_title") or "", 140) or "New chat",
            "created_at": _iso(row.get("created_at")),
        }
        blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
        for idx, block in enumerate(blocks):
            if not isinstance(block, dict) or len(items) >= LIBRARY_ITEM_LIMIT:
                continue
            item = _block_library_item(block, idx, mid, base)
            if item:
                items.append(item)
                counts[item["type"]] = counts.get(item["type"], 0) + 1
        quiz = row.get("quiz")
        if isinstance(quiz, dict) and quiz and len(items) < LIBRARY_ITEM_LIMIT:
            question = _lib_text(quiz.get("question"), 160)
            options = [o for o in (quiz.get("options") or []) if isinstance(o, str) and o.strip()]
            meta = "%d choices%s" % (len(options), " - answered" if row.get("quiz_answer") is not None else "")
            items.append({
                "id": "%d-q" % mid,
                "message_id": mid,
                "session_id": base["session_id"],
                "session_title": base["session_title"],
                "created_at": base["created_at"],
                "category": "quiz",
                "type": "quiz",
                "label": LIBRARY_LABELS["quiz"],
                "title": question or "Quick check",
                "meta": meta,
                "preview": _lib_text(quiz.get("explanation"), 200) or "Multiple choice check",
            })
            counts["quiz"] = counts.get("quiz", 0) + 1
        diagram = row.get("diagram")
        if isinstance(diagram, str) and diagram.strip() and len(items) < LIBRARY_ITEM_LIMIT:
            title = ""
            m = re.search(r"<title[^>]*>(.*?)</title>", diagram, re.I | re.S)
            if m:
                title = m.group(1)
            if not title:
                m = re.search(r'aria-label=["\']([^"\']+)["\']', diagram, re.I)
                if m:
                    title = m.group(1)
            title = _lib_text(title, 110) or "Study diagram"
            items.append({
                "id": "%d-d" % mid,
                "message_id": mid,
                "session_id": base["session_id"],
                "session_title": base["session_title"],
                "created_at": base["created_at"],
                "category": "diagram",
                "type": "diagram",
                "label": LIBRARY_LABELS["diagram"],
                "title": title,
                "meta": "Inline SVG diagram",
                "preview": "Saved with the answer",
            })
            counts["diagram"] = counts.get("diagram", 0) + 1
    return {"items": items, "counts": counts, "total_items": len(items)}


def insights() -> Dict[str, Any]:
    """Aggregate learning counts, seven-day activity, practice stats and recent chats."""
    from datetime import datetime, timedelta, timezone
    _ensure_schema()
    with _connect() as conn:
        t = conn.execute(
            "SELECT "
            "(SELECT count(*) FROM chat_sessions WHERE message_count > 0) AS sessions, "
            "(SELECT count(*) FROM messages) AS messages, "
            "(SELECT count(*) FROM messages WHERE role = 'user') AS user_messages, "
            "(SELECT count(*) FROM messages WHERE role = 'assistant') AS assistant_messages, "
            "(SELECT count(*) FROM messages WHERE role = 'assistant' AND quiz IS NOT NULL) AS quizzes, "
            "(SELECT count(*) FROM messages WHERE role = 'assistant' AND quiz_answer IS NOT NULL) AS quizzes_answered, "
            "(SELECT count(*) FROM messages WHERE role = 'assistant' AND diagram IS NOT NULL AND btrim(diagram) <> '') AS diagrams"
        ).fetchone()
        block_rows = conn.execute(
            "SELECT b->>'type' AS type, count(*) AS n FROM messages m "
            "CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(m.blocks) = 'array' THEN m.blocks ELSE '[]'::jsonb END) b "
            "WHERE m.role = 'assistant' GROUP BY 1"
        ).fetchall()
        cr_rows = conn.execute(
            "SELECT e.value->>'status' AS status, count(*) AS n FROM messages m "
            "CROSS JOIN LATERAL jsonb_each(CASE WHEN jsonb_typeof(m.code_reviews) = 'object' THEN m.code_reviews ELSE '{}'::jsonb END) e "
            "WHERE m.role = 'assistant' GROUP BY 1"
        ).fetchall()
        d = conn.execute(
            "SELECT count(*) AS count, "
            "COALESCE(SUM((dictation->>'words')::int), 0) AS total_words, "
            "COALESCE(SUM((dictation->>'audio_sec')::numeric), 0) AS total_audio_sec, "
            "COALESCE(MAX((dictation->>'wpm')::int), 0) AS best_wpm, "
            "COALESCE(ROUND(AVG((dictation->>'wpm')::numeric)), 0) AS avg_wpm "
            "FROM messages WHERE role = 'user' AND dictation IS NOT NULL AND dictation ? 'wpm'"
        ).fetchone()
        latest_d = conn.execute(
            "SELECT (dictation->>'wpm')::int AS wpm FROM messages "
            "WHERE role = 'user' AND dictation IS NOT NULL AND dictation ? 'wpm' "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ).fetchone()
        wr = conn.execute(
            "SELECT count(*) AS reviews, COALESCE(SUM(message_count), 0) AS reviewed_messages, "
            "MAX(created_at) AS last_reviewed_at FROM writing_reviews"
        ).fetchone()
        recent_rows = conn.execute(
            "SELECT id, title, message_count, updated_at FROM chat_sessions "
            "WHERE message_count > 0 ORDER BY updated_at DESC, created_at DESC LIMIT 5"
        ).fetchall()
        act_rows = conn.execute(
            "SELECT ((created_at AT TIME ZONE 'UTC')::date) AS day, "
            "COUNT(*) FILTER (WHERE role = 'user') AS user_messages, "
            "COUNT(*) FILTER (WHERE role = 'assistant') AS assistant_messages, "
            "COUNT(*) FILTER (WHERE dictation IS NOT NULL AND dictation ? 'wpm') AS dictations "
            "FROM messages WHERE created_at >= (now() - interval '7 days') GROUP BY 1"
        ).fetchall()
    study = {k: 0 for k in BLOCK_TYPES}
    for row in block_rows:
        key = str(row.get("type") or "")
        if key in study:
            study[key] = int(row.get("n") or 0)
    cr_status = {"solved": 0, "revealed": 0, "wrong": 0}
    for row in cr_rows:
        key = str(row.get("status") or "")
        if key in cr_status:
            cr_status[key] += int(row.get("n") or 0)
    cr_status["total"] = cr_status["solved"] + cr_status["revealed"] + cr_status["wrong"]
    dictation = {
        "count": int(d.get("count") or 0),
        "avg_wpm": int(d.get("avg_wpm") or 0),
        "best_wpm": int(d.get("best_wpm") or 0),
        "latest_wpm": int(latest_d.get("wpm") or 0) if latest_d else 0,
        "total_words": int(d.get("total_words") or 0),
        "total_audio_sec": round(float(d.get("total_audio_sec") or 0.0), 1),
    }
    writing = {
        "reviews": int(wr.get("reviews") or 0),
        "reviewed_messages": int(wr.get("reviewed_messages") or 0),
        "last_reviewed_at": _iso(wr.get("last_reviewed_at")),
    }
    recent = [{
        "id": row.get("id"),
        "title": _lib_text(row.get("title") or "", 140) or "New chat",
        "message_count": int(row.get("message_count") or 0),
        "updated_at": _iso(row.get("updated_at")),
    } for row in recent_rows]
    today = datetime.now(timezone.utc).date()
    by_day = {str(row.get("day")): row for row in act_rows}
    days = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        row = by_day.get(day.isoformat(), {})
        days.append({
            "date": day.isoformat(),
            "label": day.strftime("%a"),
            "user_messages": int(row.get("user_messages") or 0),
            "assistant_messages": int(row.get("assistant_messages") or 0),
            "dictations": int(row.get("dictations") or 0),
        })
    totals = {
        "sessions": int(t.get("sessions") or 0),
        "messages": int(t.get("messages") or 0),
        "user_messages": int(t.get("user_messages") or 0),
        "assistant_messages": int(t.get("assistant_messages") or 0),
        "study_blocks": sum(study.values()),
        "quizzes": int(t.get("quizzes") or 0),
        "quizzes_answered": int(t.get("quizzes_answered") or 0),
        "diagrams": int(t.get("diagrams") or 0),
        "code_reviews": cr_status["total"],
        "code_reviews_solved": cr_status["solved"],
        "code_reviews_revealed": cr_status["revealed"],
        "dictations": dictation["count"],
        "writing_reviews": writing["reviews"],
    }
    return {
        "totals": totals,
        "study": study,
        "code_review": cr_status,
        "quizzes": {"total": totals["quizzes"], "answered": totals["quizzes_answered"]},
        "dictation": dictation,
        "writing": writing,
        "week": {
            "days": days,
            "total_user_messages": sum(x["user_messages"] for x in days),
            "total_messages": sum(x["user_messages"] + x["assistant_messages"] for x in days),
            "total_dictations": sum(x["dictations"] for x in days),
        },
        "recent_chats": recent,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# ── Learner profile + system memory (schema v7) ─────────────────────────────

LEARNER_PROFILE_LIMITS = {"name": 80, "location": 120, "profession": 120, "about": 800}
LEARNER_PROFILE_FIELDS = ("name", "location", "profession", "about")
LEARNER_MEMORY_MAX = 60
LEARNER_MEMORY_TEXT_LIMIT = 240
LEARNER_MEMORY_KINDS = ("fact", "preference", "goal", "identity")
LEARNER_MEMORY_SOURCES = ("chat", "manual")


def _clean_memory_text(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("memory text must be a string")
    text = _LONG_DASH_RE.sub("-", value)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        raise ValueError("memory text is required")
    return text[:LEARNER_MEMORY_TEXT_LIMIT].strip()


def _clean_memory_kind(value: Any, default: str = "fact") -> str:
    if value is None or value == "":
        return default
    if not isinstance(value, str):
        raise ValueError("memory kind must be a string")
    kind = value.strip().lower()
    if kind not in LEARNER_MEMORY_KINDS:
        raise ValueError("invalid memory kind: %s" % kind[:40])
    return kind


def _clean_memory_source(value: Any) -> str:
    src = str(value or "chat").strip().lower()
    return src if src in LEARNER_MEMORY_SOURCES else "chat"


def _clean_profile_prefs(raw: Any, current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = dict(current) if isinstance(current, dict) else {}
    out = dict(base)
    if raw is not None:
        if not isinstance(raw, dict):
            raise ValueError("prefs must be an object")
        for key in learner_style.STYLE_FIELDS:
            if key in raw:
                out[key] = learner_style.clean_style_value(key, raw[key])
        if 'ui_language' in raw:
            out['ui_language'] = learner_style.clean_ui_language(raw.get('ui_language'))
        if 'target_language' in raw:
            out['target_language'] = learner_style.clean_target_language(raw.get('target_language'))
        if 'language_level' in raw:
            out['language_level'] = learner_style.clean_language_level(raw.get('language_level'))
        if 'voice_language' in raw:
            out['voice_language'] = learner_style.clean_voice_language(raw.get('voice_language'))
        if 'tts_voice' in raw:
            val = str(raw.get('tts_voice') or '').strip()
            canon = speech_packs.canonical_voice(val) if val else None
            if val and not canon:
                raise ValueError('tts_voice is not a supported voice')
            out['tts_voice'] = canon or ''
        if 'llm_provider' in raw or 'llm_model' in raw:
            prov = raw.get('llm_provider') if 'llm_provider' in raw else out.get('llm_provider')
            if 'llm_model' in raw:
                mod = raw.get('llm_model')
            else:
                mod = '' if 'llm_provider' in raw else out.get('llm_model')
            norm = llm_models.normalize(prov, mod)
            if not norm:
                legacy = str(prov or '').strip().lower() in ('command-code', 'opencode-go') or str(mod or '').strip().lower() in (
                    'deepseek/deepseek-v4.1-flash', 'deepseek-v4.1-flash')
                if legacy:
                    norm = (llm_models.DEFAULT_PROVIDER, llm_models.DEFAULT_MODEL)
                else:
                    raise ValueError('unsupported LLM provider or model')
            out['llm_provider'], out['llm_model'] = norm
        if 'starter_dismissed' in raw:
            out['starter_dismissed'] = bool(raw.get('starter_dismissed'))
        if 'starter_goal' in raw:
            val = raw.get('starter_goal')
            out['starter_goal'] = str(val or '').strip()[:120] if isinstance(val, str) else ''
        try:
            out.update(learner_style.clean_personalization_prefs(raw, out))
        except Exception:
            pass
    else:
        # Flat style fields passed alongside the profile fields.
        return out
    return out


def _profile_public(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    row = row or {}
    prefs = row.get("prefs") if isinstance(row.get("prefs"), dict) else {}
    out = {
        "name": str(row.get("name") or ""),
        "location": str(row.get("location") or ""),
        "profession": str(row.get("profession") or ""),
        "about": str(row.get("about") or ""),
        "onboarded": bool(row.get("onboarded")),
        "updated_at": _iso(row.get("updated_at")),
        "reading_level": str(prefs.get("reading_level") or ""),
        "explanation_style": str(prefs.get("explanation_style") or ""),
        "tone": str(prefs.get("tone") or ""),
        "answer_length": str(prefs.get("answer_length") or ""),
        "diagram_style": str(prefs.get("diagram_style") or ""),
        "ui_language": str(prefs.get("ui_language") or "en"),
        "target_language": str(prefs.get("target_language") or ""),
        "language_level": str(prefs.get("language_level") or "beginner"),
        "voice_language": str(prefs.get("voice_language") or "en"),
        "tts_voice": str(prefs.get("tts_voice") or ""),
        "prefs": {k: prefs.get(k) for k in prefs},
    }
    return out


def _memory_public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row.get("id") or 0),
        "text": str(row.get("text") or ""),
        "kind": str(row.get("kind") or "fact"),
        "source": str(row.get("source") or "chat"),
        "paused": bool(row.get("paused")),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def get_learner_profile() -> Dict[str, Any]:
    """Return the single learner profile row (empty defaults when unset)."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM learner_profile WHERE id = 1").fetchone()
    return _profile_public(row)


def update_learner_profile(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Update profile fields (name, location, profession, about, onboarded) plus How I learn prefs."""
    if not isinstance(fields, dict):
        raise ValueError("profile payload must be an object")
    cleaned: Dict[str, str] = {}
    for key in LEARNER_PROFILE_FIELDS:
        if key in fields:
            val = fields[key]
            if val is None:
                val = ""
            if not isinstance(val, str):
                raise ValueError("%s must be a string" % key)
            text = _LONG_DASH_RE.sub("-", val)
            text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            cleaned[key] = text[:LEARNER_PROFILE_LIMITS[key]].strip()
    style_input: Dict[str, Any] = {}
    if "prefs" in fields:
        if fields["prefs"] is not None and not isinstance(fields["prefs"], dict):
            raise ValueError("prefs must be an object")
        if isinstance(fields["prefs"], dict):
            style_input.update(fields["prefs"])
    for key in learner_style.STYLE_FIELDS:
        if key in fields:
            style_input[key] = fields[key]
    style_clean: Dict[str, Any] = _clean_profile_prefs(style_input, {}) if style_input else {}
    onboarded = None
    if "onboarded" in fields:
        if not isinstance(fields["onboarded"], bool):
            raise ValueError("onboarded must be a boolean")
        onboarded = fields["onboarded"]
    if not cleaned and onboarded is None and not style_clean:
        raise ValueError("no profile fields provided")
    _ensure_schema()
    with _connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (774123459,))
            row = conn.execute("SELECT * FROM learner_profile WHERE id = 1 FOR UPDATE").fetchone()
            if row is None:
                row = conn.execute(
                    "INSERT INTO learner_profile (id, name, location, profession, about, onboarded) "
                    "VALUES (1, '', '', '', '', FALSE) RETURNING *"
                ).fetchone()
        new_name = cleaned.get("name", str(row.get("name") or ""))
        new_loc = cleaned.get("location", str(row.get("location") or ""))
        new_prof = cleaned.get("profession", str(row.get("profession") or ""))
        new_about = cleaned.get("about", str(row.get("about") or ""))
        new_onboarded = bool(row.get("onboarded")) if onboarded is None else onboarded
        old_prefs = row.get("prefs") if isinstance(row.get("prefs"), dict) else {}
        new_prefs = dict(old_prefs)
        new_prefs.update(style_clean)
        changed = (new_name != (row.get("name") or "") or new_loc != (row.get("location") or "") or
                   new_prof != (row.get("profession") or "") or new_about != (row.get("about") or "") or
                   new_onboarded != bool(row.get("onboarded")) or new_prefs != old_prefs)
        if not changed:
            return _profile_public(row)
        updated = conn.execute(
            "UPDATE learner_profile SET name = %s, location = %s, profession = %s, about = %s, "
            "onboarded = %s, prefs = %s, updated_at = now() WHERE id = 1 RETURNING *",
            (new_name, new_loc, new_prof, new_about, new_onboarded, _jsonb(new_prefs)),
        ).fetchone()
    return _profile_public(updated)


def list_learner_memories(limit: int = LEARNER_MEMORY_MAX, *, active_only: bool = False) -> List[Dict[str, Any]]:
    """Saved learner memories newest first (bounded); active_only excludes paused entries."""
    _ensure_schema()
    try:
        limit = max(1, min(int(limit or LEARNER_MEMORY_MAX), 200))
    except (TypeError, ValueError):
        limit = LEARNER_MEMORY_MAX
    where = " WHERE paused = FALSE" if active_only else ""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM learner_memories" + where + " ORDER BY created_at DESC, id DESC LIMIT %s", (limit,)
        ).fetchall()
    return [_memory_public(r) for r in rows]


def delete_all_learner_memories() -> int:
    """Forget every saved memory for this learner; returns deleted count."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("DELETE FROM learner_memories RETURNING id").fetchall()
    return len(row or [])


def _insert_memory(text: Any, kind: Any = "fact", source: Any = "chat") -> tuple:
    """Insert one memory unless an identical (case-insensitive) fact exists. Returns (row, created)."""
    clean_text = _clean_memory_text(text)
    clean_kind = _clean_memory_kind(kind)
    clean_source = _clean_memory_source(source)
    _ensure_schema()
    with _connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (774123460,))
            existing = conn.execute(
                "SELECT * FROM learner_memories WHERE lower(text) = lower(%s) ORDER BY id ASC LIMIT 1",
                (clean_text,),
            ).fetchone()
            if existing is not None:
                return _memory_public(existing), False
            row = conn.execute(
                "INSERT INTO learner_memories (text, kind, source) VALUES (%s, %s, %s) RETURNING *",
                (clean_text, clean_kind, clean_source),
            ).fetchone()
            conn.execute(
                "DELETE FROM learner_memories WHERE id NOT IN ("
                "  SELECT id FROM learner_memories ORDER BY created_at DESC, id DESC LIMIT %s"
                ")",
                (LEARNER_MEMORY_MAX,),
            )
    return _memory_public(row), True


def add_learner_memory(text: Any, kind: Any = "fact", source: Any = "manual") -> Dict[str, Any]:
    """Add a memory (deduped) and return the public record."""
    row, _created = _insert_memory(text, kind=kind, source=source)
    return row


def update_learner_memory(memory_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Update a memory's text and/or kind; None when missing."""
    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        raise ValueError("invalid memory id")
    if mid <= 0 or not isinstance(fields, dict):
        raise ValueError("invalid memory update")
    updates: List[str] = []
    params: List[Any] = []
    if "text" in fields:
        clean_text = _clean_memory_text(fields["text"])
        dup = None
        with _connect() as conn:
            dup = conn.execute(
                "SELECT id FROM learner_memories WHERE lower(text) = lower(%s) AND id <> %s LIMIT 1",
                (clean_text, mid),
            ).fetchone()
        if dup is not None:
            raise ValueError("a memory with that text already exists")
        updates.append("text = %s"); params.append(clean_text)
    if "kind" in fields:
        clean_kind = _clean_memory_kind(fields["kind"], default="")
        if not clean_kind:
            raise ValueError("memory kind is required")
        updates.append("kind = %s"); params.append(clean_kind)
    if "paused" in fields:
        if not isinstance(fields["paused"], bool):
            raise ValueError("paused must be a boolean")
        updates.append("paused = %s"); params.append(fields["paused"])
    if not updates:
        raise ValueError("no memory fields provided")
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "UPDATE learner_memories SET " + ", ".join(updates) + ", updated_at = now() "
            "WHERE id = %s RETURNING *",
            tuple(params) + (mid,),
        ).fetchone()
    return _memory_public(row) if row is not None else None


def delete_learner_memory(memory_id: int) -> bool:
    """Delete a memory by id; False when it did not exist."""
    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        return False
    if mid <= 0:
        return False
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("DELETE FROM learner_memories WHERE id = %s RETURNING id", (mid,)).fetchone()
    return row is not None


def apply_learner_memory_updates(profile_updates: Any = None, memories: Any = None) -> Dict[str, Any]:
    """Apply profile/memory updates reported by Pi's remember_learner tool.

    Only provided string fields change; any real profile change marks onboarding done.
    Memory list items may be strings or {text, kind}; duplicates are skipped.
    """
    updated_fields: List[str] = []
    added: List[Dict[str, Any]] = []
    try:
        before = get_learner_profile()
    except Exception:
        before = _profile_public(None)
    fields: Dict[str, Any] = {}
    if isinstance(profile_updates, dict):
        for key in LEARNER_PROFILE_FIELDS:
            if key not in profile_updates or profile_updates[key] is None:
                continue
            val = profile_updates[key]
            if not isinstance(val, str):
                continue
            text = _LONG_DASH_RE.sub("-", val)
            text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
            text = re.sub(r"\s+", " ", text).strip()[:LEARNER_PROFILE_LIMITS[key]].strip()
            if text != before.get(key, ""):
                fields[key] = text
                updated_fields.append(key)
    profile = before
    if fields:
        fields["onboarded"] = True
        profile = update_learner_profile(fields)
    if isinstance(memories, list):
        for item in memories[:10]:
            try:
                if isinstance(item, str):
                    text, kind = item, "fact"
                elif isinstance(item, dict):
                    text = item.get("text") or item.get("memory") or ""
                    kind = item.get("kind") or "fact"
                else:
                    continue
                clean_text = _clean_memory_text(text)
                clean_kind = _clean_memory_kind(kind)
                row, created = _insert_memory(clean_text, kind=clean_kind, source="chat")
                if created:
                    added.append(row)
            except ValueError:
                continue
    return {"profile": profile, "updated_fields": updated_fields, "memories_added": added}


def set_session_persona(sid: str, persona: str) -> bool:
    """Persist the per-chat teaching persona inside chat_sessions.metadata."""
    _ensure_schema()
    sid_clean = str(sid or "").strip()
    if not sid_clean:
        return False
    with _connect() as conn:
        row = conn.execute(
            "UPDATE chat_sessions SET metadata = jsonb_set(COALESCE(metadata, '{}'::jsonb), '{persona}', to_jsonb(%s::text), true) "
            "WHERE id = %s RETURNING id",
            (str(persona or "default"), sid_clean),
        ).fetchone()
    return bool(row)


def update_session_meta(sid: str, metadata: Dict[str, Any]) -> bool:
    """Store small runtime memory notes (pending illustrator notes, last diagram turn, effort)."""
    _ensure_schema()
    if not isinstance(metadata, dict):
        return False
    with _connect() as conn:
        # Merge keys so partial snapshots (for example pending notes) never wipe persona or other metadata.
        row = conn.execute(
            "UPDATE chat_sessions SET metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb WHERE id = %s RETURNING id",
            (_jsonb(metadata), sid),
        ).fetchone()
    return bool(row)



# ═══════════════════════════════════════════════════════════════════════════
# Goal spaces, documents, pins/forks/search/regenerate, hints & practice
# ═══════════════════════════════════════════════════════════════════════════

GOAL_SPACE_LIMIT = 20


def _goal_space_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "name": str(row.get("name") or ""),
        "description": str(row.get("description") or ""),
        "target_date": str(row.get("target_date") or ""),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _clean_goal_fields(name: Any = None, description: Any = None, target_date: Any = None) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if name is not None:
        if not isinstance(name, str):
            raise ValueError("goal name must be a string")
        clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", name)).strip()[:learner_style.GOAL_NAME_LIMIT]
        if not clean:
            raise ValueError("goal name is required")
        out["name"] = clean
    if description is not None:
        if not isinstance(description, str):
            raise ValueError("goal description must be a string")
        clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", description)).strip()[:learner_style.GOAL_DESC_LIMIT]
        out["description"] = clean
    if target_date is not None:
        if isinstance(target_date, bool):
            raise ValueError("target_date must be YYYY-MM-DD")
        raw = str(target_date or "").strip()
        if raw:
            try:
                parsed = date.fromisoformat(raw)
            except ValueError:
                raise ValueError("target_date must be YYYY-MM-DD")
            out["target_date"] = parsed.isoformat()
        else:
            out["target_date"] = ""
    return out


def list_goal_spaces() -> List[Dict[str, Any]]:
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM goal_spaces ORDER BY created_at DESC, id DESC").fetchall()
    return [_goal_space_public(r) for r in rows]


def get_goal_space(goal_space_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        gid = int(goal_space_id)
    except (TypeError, ValueError):
        return None
    if gid <= 0 or isinstance(goal_space_id, bool):
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM goal_spaces WHERE id = %s", (gid,)).fetchone()
    return _goal_space_public(row)


def create_goal_space(name: Any, description: Any = "", target_date: Any = "") -> Dict[str, Any]:
    _ensure_schema()
    fields = _clean_goal_fields(name=name, description=description, target_date=target_date)
    with _connect() as conn:
        with conn.transaction():
            count = conn.execute("SELECT count(*) AS c FROM goal_spaces").fetchone()["c"]
            if int(count) >= GOAL_SPACE_LIMIT:
                raise ValueError("you can keep up to %d goal spaces" % GOAL_SPACE_LIMIT)
            row = conn.execute(
                "INSERT INTO goal_spaces (name, description, target_date) VALUES (%s, %s, %s) RETURNING *",
                (fields["name"], fields.get("description", ""), fields.get("target_date", "")),
            ).fetchone()
    return _goal_space_public(row)


def update_goal_space(goal_space_id: Any, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        gid = int(goal_space_id)
    except (TypeError, ValueError):
        raise ValueError("invalid goal space id")
    if gid <= 0 or isinstance(goal_space_id, bool) or not isinstance(fields, dict):
        raise ValueError("invalid goal space update")
    cleaned = _clean_goal_fields(
        name=fields.get("name") if "name" in fields else None,
        description=fields.get("description") if "description" in fields else None,
        target_date=fields.get("target_date") if "target_date" in fields else None,
    )
    if not cleaned:
        raise ValueError("no goal space fields provided")
    sets = ", ".join("%s = %%s" % k for k in cleaned)
    with _connect() as conn:
        row = conn.execute(
            "UPDATE goal_spaces SET " + sets + ", updated_at = now() WHERE id = %s RETURNING *",
            tuple(cleaned.values()) + (gid,),
        ).fetchone()
    return _goal_space_public(row)


def delete_goal_space(goal_space_id: Any) -> bool:
    _ensure_schema()
    try:
        gid = int(goal_space_id)
    except (TypeError, ValueError):
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM goal_spaces WHERE id = %s RETURNING id", (gid,)).fetchone()
    return bool(row)


# ── Persistent Document Library / Source Shelf ─────────────────────────────
def _doc_quota_limits() -> Tuple[int, int]:
    def env_int(name: str, default: int) -> int:
        try:
            return max(1, int(str(os.environ.get(name, "")).strip()))
        except (TypeError, ValueError):
            return default
    return (env_int("ZIVO_DOC_MAX_DOCS", DOC_MAX_ITEMS_DEFAULT), env_int("ZIVO_DOC_MAX_CHARS", DOC_MAX_CHARS_DEFAULT))


def _document_public(row: Optional[Dict[str, Any]], *, include_text: bool = False) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    text = str(row.get("text") or "")
    out: Dict[str, Any] = {
        "id": row["id"],
        "sha256": row.get("sha256") or "",
        "filename": row.get("filename") or "",
        "mime": row.get("mime") or "",
        "format": row.get("format") or "",
        "bytes": int(row.get("bytes") or 0),
        "chars": int(row.get("chars") or 0),
        "truncated": bool(row.get("truncated")),
        "collection_id": int(row["collection_id"]) if row.get("collection_id") is not None else None,
        "collection_name": row.get("collection_name") or "",
        "pinned": bool(row.get("pinned")),
        "source": row.get("source") or "upload",
        "canonical_url": str(row.get("canonical_url") or ""),
        "url": str(row.get("url") or ""),
        "use_count": int(row.get("use_count") or 0),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "last_used_at": _iso(row.get("last_used_at")),
        "meta": meta,
        "pages": meta.get("pages"),
        "ocr_confidence": meta.get("ocr_confidence"),
        "preview": text[:280],
    }
    if include_text:
        out["text"] = text
    return out


def _doc_quota(conn) -> Dict[str, int]:
    max_docs, max_chars = _doc_quota_limits()
    row = conn.execute("SELECT COALESCE(count(*), 0) AS docs, COALESCE(sum(chars), 0) AS chars FROM documents").fetchone()
    return {"docs": int(row["docs"]), "chars": int(row["chars"]), "max_docs": max_docs, "max_chars": max_chars}


def _document_collection_public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row["id"]), "name": row.get("name") or "",
        "document_count": int(row.get("document_count") or 0),
        "created_at": _iso(row.get("created_at")), "updated_at": _iso(row.get("updated_at")),
    }


def list_document_collections() -> List[Dict[str, Any]]:
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT c.*, (SELECT count(*) FROM documents d WHERE d.collection_id = c.id) AS document_count "
            "FROM document_collections c ORDER BY c.name ASC, c.id ASC"
        ).fetchall()
    return [_document_collection_public(r) for r in rows]


def create_document_collection(name: Any) -> Dict[str, Any]:
    _ensure_schema()
    if not isinstance(name, str):
        raise ValueError("collection name must be a string")
    clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", name)).strip()[:80]
    if not clean:
        raise ValueError("collection name is required")
    try:
        with _connect() as conn:
            row = conn.execute(
                "INSERT INTO document_collections (name) VALUES (%s) RETURNING *", (clean,)
            ).fetchone()
    except Exception as exc:
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise ValueError("a collection with that name already exists")
        raise
    return _document_collection_public(row)


def rename_document_collection(collection_id: Any, name: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        cid = int(collection_id)
    except (TypeError, ValueError):
        return None
    if not isinstance(name, str):
        raise ValueError("collection name must be a string")
    clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", name)).strip()[:80]
    if not clean:
        raise ValueError("collection name is required")
    try:
        with _connect() as conn:
            row = conn.execute(
                "UPDATE document_collections SET name = %s, updated_at = now() WHERE id = %s RETURNING *",
                (clean, cid),
            ).fetchone()
            if row:
                cnt = conn.execute("SELECT count(*) AS c FROM documents WHERE collection_id = %s", (cid,)).fetchone()["c"]
                row = dict(row); row["document_count"] = cnt
    except Exception as exc:
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            raise ValueError("a collection with that name already exists")
        raise
    return _document_collection_public(row) if row else None


def delete_document_collection(collection_id: Any) -> bool:
    _ensure_schema()
    try:
        cid = int(collection_id)
    except (TypeError, ValueError):
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM document_collections WHERE id = %s RETURNING id", (cid,)).fetchone()
    return bool(row)


def find_document_by_sha256(sha256: Any, *, include_text: bool = True) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    digest = str(sha256 or "").strip().lower()
    if not digest:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d LEFT JOIN document_collections c ON c.id = d.collection_id "
            "WHERE d.sha256 = %s",
            (digest,),
        ).fetchone()
    return _document_public(row, include_text=include_text)


def _evict_documents(conn, keep_id: str) -> List[str]:
    max_docs, max_chars = _doc_quota_limits()
    quota = _doc_quota(conn)
    evicted: List[str] = []
    while (quota["docs"] > max_docs or quota["chars"] > max_chars):
        victim = conn.execute(
            "SELECT id, chars FROM documents WHERE pinned = FALSE AND id <> %s ORDER BY last_used_at ASC, id ASC LIMIT 1",
            (keep_id,),
        ).fetchone()
        if not victim:
            break
        conn.execute("DELETE FROM documents WHERE id = %s", (victim["id"],))
        evicted.append(victim["id"])
        quota["docs"] -= 1
        quota["chars"] -= int(victim.get("chars") or 0)
    return evicted


def save_document(filename: Any, fmt: Any, text: Any, *, sha256: Any, bytes_len: Any = 0, mime: Any = "",
                  meta: Optional[Dict[str, Any]] = None, truncated: bool = False,
                  collection_id: Optional[int] = None, source: Any = "upload",
                  canonical_url: Any = "", url: Any = "") -> Dict[str, Any]:
    """Store an extracted document, deduping by SHA-256 and enforcing the local quota/LRU."""
    _ensure_schema()
    clean_name = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(filename or ""))).strip()[:200] or "file"
    digest = str(sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("sha256 must be a 64-character hex digest")
    body = str(text or "")
    if len(body) > 400000:
        raise ValueError("document text is too long")
    meta_obj = _strip_long_dashes_obj(meta) if isinstance(meta, dict) else {}
    fmt_clean = str(fmt or meta_obj.get("format") or "").strip().lower()[:24]
    mime_clean = str(mime or "").strip()[:120]
    try:
        bytes_n = max(0, int(bytes_len or 0))
    except (TypeError, ValueError):
        bytes_n = 0
    cid = None
    if collection_id is not None:
        try:
            cid = int(collection_id)
        except (TypeError, ValueError):
            raise ValueError("collection_id must be an integer")
        if cid <= 0:
            raise ValueError("collection_id must be positive")
    with _connect() as conn:
        with conn.transaction():
            existing = conn.execute(
                "SELECT d.*, c.name AS collection_name FROM documents d LEFT JOIN document_collections c ON c.id = d.collection_id "
                "WHERE d.sha256 = %s FOR UPDATE OF d",
                (digest,),
            ).fetchone()
            if existing:
                touched = conn.execute(
                    "UPDATE documents SET last_used_at = now(), use_count = use_count + 1, updated_at = updated_at "
                    "WHERE id = %s RETURNING *",
                    (existing["id"],),
                ).fetchone()
                touched = dict(touched)
                touched["collection_name"] = existing.get("collection_name") or ""
                return {"document": _document_public(touched, include_text=True), "deduped": True, "created": False, "evicted": []}
            if cid is not None:
                if not conn.execute("SELECT id FROM document_collections WHERE id = %s", (cid,)).fetchone():
                    raise ValueError("collection not found")
            doc_id = uuid.uuid4().hex[:20]
            row = conn.execute(
                "INSERT INTO documents (id, sha256, filename, mime, format, bytes, chars, truncated, text, meta, collection_id, source, canonical_url, url) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (doc_id, digest, clean_name, mime_clean, fmt_clean, bytes_n, len(body), bool(truncated), body,
                 _jsonb(meta_obj), cid, str(source or "upload")[:24],
                 str(canonical_url or "").strip()[:2000], str(url or "").strip()[:2000]),
            ).fetchone()
            evicted = _evict_documents(conn, doc_id)
            row = dict(row)
            row["collection_name"] = ""
    return {"document": _document_public(row, include_text=True), "deduped": False, "created": True, "evicted": evicted}


def get_document(doc_id: Any, *, include_text: bool = False) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    did = str(doc_id or "").strip()
    if not did or len(did) > 80:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d LEFT JOIN document_collections c ON c.id = d.collection_id "
            "WHERE d.id = %s",
            (did,),
        ).fetchone()
    return _document_public(row, include_text=include_text)


def get_documents_by_ids(ids: Any) -> List[Dict[str, Any]]:
    _ensure_schema()
    if not isinstance(ids, (list, tuple)):
        return []
    clean: List[str] = []
    for raw in ids:
        did = str(raw or "").strip()
        if did and did not in clean and len(did) <= 80:
            clean.append(did)
    if not clean:
        return []
    with _connect() as conn:
        rows = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d LEFT JOIN document_collections c ON c.id = d.collection_id "
            "WHERE d.id = ANY(%s)",
            (clean,),
        ).fetchall()
    by_id = {r["id"]: _document_public(r, include_text=True) for r in rows}
    return [by_id[x] for x in clean if x in by_id]


def list_documents(query: Any = None, collection_id: Any = None, limit: int = 100, offset: int = 0) -> Dict[str, Any]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 100), 200))
        off = max(0, int(offset or 0))
    except (TypeError, ValueError):
        lim, off = 100, 0
    where = []
    params: List[Any] = []
    q = str(query or "").strip()[:200]
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(d.filename ILIKE %s OR d.text ILIKE %s OR d.format ILIKE %s)")
        params.extend([like, like, like])
    if collection_id is not None and str(collection_id).strip() != "":
        try:
            cid = int(collection_id)
        except (TypeError, ValueError):
            raise ValueError("collection_id must be an integer")
        where.append("d.collection_id = %s"); params.append(cid)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with _connect() as conn:
        total = conn.execute("SELECT count(*) AS c FROM documents d" + clause, tuple(params)).fetchone()["c"]
        rows = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d LEFT JOIN document_collections c ON c.id = d.collection_id"
            + clause + " ORDER BY d.pinned DESC, d.last_used_at DESC, d.created_at DESC, d.id ASC LIMIT %s OFFSET %s",
            tuple(params) + (lim, off),
        ).fetchall()
        quota = _doc_quota(conn)
        collections = conn.execute(
            "SELECT c.*, (SELECT count(*) FROM documents d WHERE d.collection_id = c.id) AS document_count "
            "FROM document_collections c ORDER BY c.name ASC, c.id ASC"
        ).fetchall()
    return {
        "documents": [_document_public(r, include_text=False) for r in rows],
        "total": int(total), "limit": lim, "offset": off,
        "quota": quota, "collections": [_document_collection_public(c) for c in collections],
    }


def touch_documents(ids: Any) -> int:
    if not isinstance(ids, (list, tuple)):
        return 0
    clean = list(dict.fromkeys(str(x).strip() for x in ids if isinstance(x, str) and str(x).strip()))[:20]
    if not clean:
        return 0
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "UPDATE documents SET last_used_at = now(), use_count = use_count + 1 WHERE id = ANY(%s) RETURNING id",
            (clean,),
        ).fetchall()
    return len(rows)


def delete_document(doc_id: Any) -> bool:
    _ensure_schema()
    did = str(doc_id or "").strip()
    if not did:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM documents WHERE id = %s RETURNING id", (did,)).fetchone()
    return bool(row)


def rename_document(doc_id: Any, filename: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    if not isinstance(filename, str):
        raise ValueError("filename must be a string")
    clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", filename)).strip()[:200]
    if not clean:
        raise ValueError("filename is required")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE documents SET filename = %s, updated_at = now() WHERE id = %s RETURNING *",
            (clean, str(doc_id or "").strip()),
        ).fetchone()
    return _document_public(row, include_text=False) if row else None


def set_document_collection(doc_id: Any, collection_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    cid = None
    if collection_id is not None:
        try:
            cid = int(collection_id)
        except (TypeError, ValueError):
            raise ValueError("collection_id must be an integer or null")
        if cid <= 0:
            raise ValueError("collection_id must be positive")
    with _connect() as conn:
        if cid is not None and not conn.execute("SELECT id FROM document_collections WHERE id = %s", (cid,)).fetchone():
            raise ValueError("collection not found")
        row = conn.execute(
            "UPDATE documents SET collection_id = %s, updated_at = now() WHERE id = %s RETURNING *",
            (cid, str(doc_id or "").strip()),
        ).fetchone()
        if row and cid is not None:
            cname = conn.execute("SELECT name FROM document_collections WHERE id = %s", (cid,)).fetchone()
            row = dict(row); row["collection_name"] = cname["name"] if cname else ""
    return _document_public(row, include_text=False) if row else None


def set_document_pinned(doc_id: Any, pinned: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    if not isinstance(pinned, bool):
        raise ValueError("pinned must be a boolean")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE documents SET pinned = %s, updated_at = now() WHERE id = %s RETURNING *",
            (pinned, str(doc_id or "").strip()),
        ).fetchone()
    return _document_public(row, include_text=False) if row else None


def update_document_text(doc_id: Any, text: Any, meta: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if len(text) > 400000:
        raise ValueError("document text is too long")
    clean_text = _LONG_DASH_RE.sub("-", text).strip()
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM documents WHERE id = %s FOR UPDATE", (str(doc_id or "").strip(),)).fetchone()
            if not row:
                return None
            old_meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            new_meta = dict(old_meta)
            if isinstance(meta, dict):
                new_meta.update(_strip_long_dashes_obj(meta))
            new_meta["text_edited"] = True
            updated = conn.execute(
                "UPDATE documents SET text = %s, chars = %s, meta = %s, updated_at = now() WHERE id = %s RETURNING *",
                (clean_text, len(clean_text), _jsonb(new_meta), row["id"]),
            ).fetchone()
            try:
                conn.execute("DELETE FROM document_structures WHERE document_id = %s", (row["id"],))
            except Exception:
                pass
    return _document_public(updated, include_text=True) if updated else None


def save_document_structure(doc_id: Any, *, text_sha256: Any, structure: Any,
                            map_version: int = 1) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    did = str(doc_id or "").strip()
    sha = str(text_sha256 or "").strip().lower()
    if not did or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("document id and text_sha256 are required")
    if not isinstance(structure, dict):
        raise ValueError("structure must be an object")
    try:
        mv = max(1, int(map_version or 1))
    except (TypeError, ValueError):
        mv = 1
    with _connect() as conn:
        with conn.transaction():
            if not conn.execute("SELECT id FROM documents WHERE id = %s", (did,)).fetchone():
                return None
            row = conn.execute(
                "INSERT INTO document_structures (document_id, text_sha256, map_version, structure) "
                "VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (document_id) DO UPDATE SET text_sha256 = EXCLUDED.text_sha256, "
                "map_version = EXCLUDED.map_version, structure = EXCLUDED.structure, updated_at = now() "
                "RETURNING *",
                (did, sha, mv, _jsonb(structure)),
            ).fetchone()
    return dict(row) if row else None


def get_document_structure(doc_id: Any, *, text_sha256: Optional[str] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    did = str(doc_id or "").strip()
    if not did:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM document_structures WHERE document_id = %s", (did,)).fetchone()
    if not row:
        return None
    if text_sha256 is not None and str(row.get("text_sha256") or "") != str(text_sha256 or "").lower():
        return None
    st = row.get("structure")
    return st if isinstance(st, dict) else None


def delete_document_structure(doc_id: Any) -> bool:
    _ensure_schema()
    did = str(doc_id or "").strip()
    if not did:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM document_structures WHERE document_id = %s RETURNING document_id", (did,)).fetchone()
    return bool(row)


def list_session_documents(session_id: Any) -> List[Dict[str, Any]]:
    _ensure_schema()
    sid = str(session_id or "").strip()
    if not sid:
        return []
    with _connect() as conn:
        rows = conn.execute(
            "SELECT d.*, c.name AS collection_name, sd.added_at FROM session_documents sd "
            "JOIN documents d ON d.id = sd.document_id LEFT JOIN document_collections c ON c.id = d.collection_id "
            "WHERE sd.session_id = %s ORDER BY sd.added_at ASC, d.id ASC",
            (sid,),
        ).fetchall()
    out = []
    for r in rows:
        doc = _document_public(r, include_text=False)
        if doc:
            doc["attached_at"] = _iso(r.get("added_at"))
            out.append(doc)
    return out


def documents_mastery(limit: int = 200) -> Dict[str, Any]:
    """Per-source study mastery from linked quiz packs, bank rows and review items."""
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 200), 500))
    except (TypeError, ValueError):
        lim = 200
    with _connect() as conn:
        docs = conn.execute(
            "SELECT id, filename, format, chars FROM documents ORDER BY updated_at DESC, id DESC LIMIT %s",
            (lim,),
        ).fetchall()
        packs = conn.execute(
            "SELECT id, title, source_name, scope, item_count FROM quiz_packs ORDER BY created_at DESC, id DESC"
        ).fetchall()
        bank_rows = conn.execute(
            "SELECT id, pack_id, fingerprint, kind, attempts, correct FROM question_bank WHERE pack_id IS NOT NULL"
        ).fetchall()
        ri_rows = conn.execute(
            "SELECT fingerprint, kind, interval_days, ease, reps, lapses, streak, last_grade, last_result, leech, relearn_step "
            "FROM review_items WHERE fingerprint IS NOT NULL AND fingerprint <> ''"
        ).fetchall()
    try:
        import review_scheduler as _rs
    except Exception:
        _rs = None
    bank_by_pack: Dict[int, List[Dict[str, Any]]] = {}
    for row in bank_rows:
        pid = row.get("pack_id")
        if pid is None:
            continue
        bank_by_pack.setdefault(int(pid), []).append(dict(row))
    ri_by_fp: Dict[str, List[Dict[str, Any]]] = {}
    for row in ri_rows:
        fp = str(row.get("fingerprint") or "")
        if fp:
            ri_by_fp.setdefault(fp, []).append(dict(row))
    pack_docs: Dict[int, List[str]] = {}
    for pack in packs:
        pid = int(pack["id"])
        linked: List[str] = []
        scope = pack.get("scope") if isinstance(pack.get("scope"), dict) else {}
        raw_ids = scope.get("document_ids") if isinstance(scope.get("document_ids"), list) else []
        linked.extend(str(x) for x in raw_ids if x)
        pack_docs[pid] = linked
    # Fallback link for packs created before scope stored: source_name mentions document filename.
    for doc in docs:
        did = str(doc["id"])
        name = str(doc.get("filename") or "").strip().casefold()
        if not name:
            continue
        for pack in packs:
            pid = int(pack["id"])
            if did in pack_docs.get(pid, []):
                continue
            src = str(pack.get("source_name") or "").casefold()
            if src and name in src:
                pack_docs.setdefault(pid, []).append(did)
    out = []
    totals = {"total_questions": 0, "attempts": 0, "correct": 0, "mastered": 0, "familiar": 0, "learning": 0, "new": 0}
    for doc in docs:
        did = str(doc["id"])
        pids = [pid for pid, linked in pack_docs.items() if did in linked]
        rows = []
        for pid in pids:
            rows.extend(bank_by_pack.get(pid, []))
        questions = len(rows)
        attempts = sum(int(r.get("attempts") or 0) for r in rows)
        correct = sum(int(r.get("correct") or 0) for r in rows)
        fps = {str(r.get("fingerprint") or "") for r in rows if r.get("fingerprint")}
        status_counts = {"mastered": 0, "familiar": 0, "learning": 0, "new": 0}
        seen_ri = set()
        for fp in fps:
            for ri in ri_by_fp.get(fp, []):
                rid = id(ri)
                if rid in seen_ri:
                    continue
                seen_ri.add(rid)
                if _rs is not None:
                    st = _rs.item_status({
                        "interval_days": ri.get("interval_days"), "ease": ri.get("ease"), "reps": ri.get("reps"),
                        "lapses": ri.get("lapses"), "streak": ri.get("streak"), "last_grade": ri.get("last_grade"),
                        "last_result": ri.get("last_result"), "leech": ri.get("leech"),
                        "relearn_step": ri.get("relearn_step"),
                    })
                else:
                    reps = int(ri.get("reps") or 0)
                    days = float(ri.get("interval_days") or 0)
                    st = "mastered" if reps > 0 and days >= 21 else ("familiar" if reps > 0 and days >= 1 else ("learning" if reps > 0 else "new"))
                if st in status_counts:
                    status_counts[st] += 1
        accuracy = round(correct * 100.0 / attempts, 1) if attempts else None
        entry = {
            "document_id": did, "filename": str(doc.get("filename") or "Document")[:200],
            "quiz_sets": len(pids), "total_questions": questions, "attempts": attempts, "correct": correct,
            "accuracy": accuracy, **status_counts,
        }
        for key in totals:
            totals[key] += int(entry.get(key) or 0)
        out.append(entry)
    totals["accuracy"] = round(totals["correct"] * 100.0 / totals["attempts"], 1) if totals["attempts"] else None
    return {"sources": out, "totals": totals}


def documents_health() -> Dict[str, Any]:
    _ensure_schema()
    with _connect() as conn:
        quota = _doc_quota(conn)
        cols = conn.execute("SELECT count(*) AS c FROM document_collections").fetchone()["c"]
    return {"ok": True, **quota, "collections": int(cols)}


def _note_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    content = row.get("content")
    if not isinstance(content, dict):
        content = {}
    return {
        "id": int(row.get("id")),
        "title": str(row.get("title") or "Untitled notes"),
        "subtitle": str(row.get("subtitle") or ""),
        "source_kind": str(row.get("source_kind") or "text"),
        "source_label": str(row.get("source_label") or ""),
        "source_url": str(row.get("source_url") or ""),
        "source_document_id": row.get("source_document_id"),
        "mode": str(row.get("mode") or "detailed"),
        "style": str(row.get("style") or "student"),
        "paper": str(row.get("paper") or "ruled"),
        "kind": str(row.get("kind") or "notes"),
        "content": content,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def save_note(*, title: Any, subtitle: Any = "", source_kind: Any = "text", source_label: Any = "",
              source_url: Any = "", source_document_id: Any = None,
              mode: Any = "detailed", style: Any = "student", paper: Any = "ruled", kind: Any = "notes",
              content: Any) -> Dict[str, Any]:
    """Persist one generated handwritten note sheet."""
    _ensure_schema()
    if not isinstance(content, dict):
        raise ValueError("notes content must be an object")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO notes_sheets (title, subtitle, source_kind, source_label, source_url, source_document_id, "
            "mode, style, paper, kind, content) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                str(title or "Untitled notes")[:200], str(subtitle or "")[:400],
                str(source_kind or "text")[:24], str(source_label or "")[:240],
                str(source_url or "")[:2000], str(source_document_id) if source_document_id else None,
                str(mode or "detailed")[:24], str(style or "student")[:24],
                str(paper or "ruled")[:24], str(kind or "notes")[:24], _jsonb(content),
            ),
        ).fetchone()
    return _note_public(row) or {}


def get_note(note_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    if isinstance(note_id, bool) or nid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM notes_sheets WHERE id = %s", (nid,)).fetchone()
    return _note_public(row)


def list_notes(limit: int = 40) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 40), 100))
    except (TypeError, ValueError):
        lim = 40
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM notes_sheets ORDER BY updated_at DESC, id DESC LIMIT %s", (lim,)
        ).fetchall()
    return [n for n in (_note_public(r) for r in rows) if n]


def update_note(note_id: Any, *, title: Any = None, subtitle: Any = None, mode: Any = None,
                style: Any = None, paper: Any = None, kind: Any = None, content: Any = None) -> Optional[Dict[str, Any]]:
    """Update editable fields on an existing note sheet; omitted/None values stay unchanged."""
    _ensure_schema()
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    if isinstance(note_id, bool) or nid <= 0:
        return None
    sets: List[str] = []
    params: List[Any] = []
    if title is not None:
        sets.append("title = %s"); params.append(str(title)[:200])
    if subtitle is not None:
        sets.append("subtitle = %s"); params.append(str(subtitle)[:400])
    if mode is not None:
        sets.append("mode = %s"); params.append(str(mode)[:24])
    if style is not None:
        sets.append("style = %s"); params.append(str(style)[:24])
    if paper is not None:
        sets.append("paper = %s"); params.append(str(paper)[:24])
    if kind is not None:
        sets.append("kind = %s"); params.append(str(kind)[:24])
    if content is not None:
        if not isinstance(content, dict):
            raise ValueError("notes content must be an object")
        sets.append("content = %s"); params.append(_jsonb(content))
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT id FROM notes_sheets WHERE id = %s FOR UPDATE", (nid,)).fetchone()
            if not row:
                return None
            if sets:
                sets.append("updated_at = now()")
                params.append(nid)
                row = conn.execute(
                    "UPDATE notes_sheets SET " + ", ".join(sets) + " WHERE id = %s RETURNING *", tuple(params)
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM notes_sheets WHERE id = %s", (nid,)).fetchone()
    return _note_public(row)


def seed_note_review_items(note_id: Any) -> Optional[Dict[str, Any]]:
    """Create recountable review_items from a note sheet's flashcards or quiz questions.

    Idempotent by stable note-scoped item keys; edits update wording without resetting
    schedules or attempts. Returns None when the note does not exist.
    """
    _ensure_schema()
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    if isinstance(note_id, bool) or nid <= 0:
        return None
    from learning_blocks import normalize_quiz
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM notes_sheets WHERE id = %s", (nid,)).fetchone()
            if not row:
                return None
            content = row.get("content")
            if not isinstance(content, dict):
                content = {}
            topic = _review_topic(row.get("title") or "Notes")
            entries: List[Dict[str, Any]] = []
            cards = content.get("cards") if isinstance(content.get("cards"), list) else []
            for cidx, card in enumerate(cards[:48]):
                if not isinstance(card, dict):
                    continue
                front = _LONG_DASH_RE.sub("-", str(card.get("front") or "")).strip()
                back = _LONG_DASH_RE.sub("-", str(card.get("back") or "")).strip()
                if not front or not back:
                    continue
                entries.append({
                    "key": "note:%d:flashcard:%d" % (nid, cidx), "kind": "flashcard",
                    "prompt": front[:500], "answer_text": back[:1000],
                })
            questions = content.get("questions") if isinstance(content.get("questions"), list) else []
            for qidx, question in enumerate(questions[:48]):
                if not isinstance(question, dict):
                    continue
                q, _err = normalize_quiz(question)
                if not q:
                    continue
                entries.append({
                    "key": "note:%d:quiz:%d" % (nid, qidx), "kind": "quiz",
                    "prompt": str(q["question"])[:1000], "options": [str(o)[:500] for o in q["options"]],
                    "answer": int(q["answer"]), "explanation": str(q["explanation"])[:2000],
                })
            if not entries:
                return {"note_id": nid, "added": 0, "existing": 0, "total": 0, "items": []}
            keys = [e["key"] for e in entries]
            before = conn.execute(
                "SELECT item_key FROM review_items WHERE item_key = ANY(%s)", (keys,)
            ).fetchall()
            existing_keys = {r["item_key"] for r in before}
            for e in entries:
                if e["kind"] == "flashcard":
                    conn.execute(
                        "INSERT INTO review_items (item_key, kind, topic, prompt, answer_text, card_type, payload) "
                        "VALUES (%s, 'flashcard', %s, %s, %s, 'basic', '{}'::jsonb) "
                        "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                        "answer_text = EXCLUDED.answer_text, updated_at = now() "
                        "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                        "OR review_items.answer_text IS DISTINCT FROM EXCLUDED.answer_text",
                        (e["key"], topic, e["prompt"], e["answer_text"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO review_items (item_key, kind, topic, prompt, options, answer, explanation, card_type) "
                        "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, 'choice') "
                        "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                        "options = EXCLUDED.options, answer = EXCLUDED.answer, explanation = EXCLUDED.explanation, updated_at = now() "
                        "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                        "OR review_items.options IS DISTINCT FROM EXCLUDED.options OR review_items.answer IS DISTINCT FROM EXCLUDED.answer "
                        "OR review_items.explanation IS DISTINCT FROM EXCLUDED.explanation",
                        (e["key"], topic, e["prompt"], _jsonb(e["options"]), e["answer"], e["explanation"]),
                    )
            rows = conn.execute(
                "SELECT id, item_key, kind FROM review_items WHERE item_key = ANY(%s) ORDER BY id ASC", (keys,)
            ).fetchall()
            items = [{"id": int(r["id"]), "item_key": r["item_key"], "kind": r["kind"]} for r in rows]
            return {"note_id": nid, "added": len(entries) - len(existing_keys),
                    "existing": len(existing_keys), "total": len(entries), "items": items}


def save_study_next_questions(session_id: Any, message_id: Any, questions: Any) -> bool:
    """Store one assistant message's study next questions in chat_sessions.metadata.

    Uses jsonb_set on a per-message key (study_next_<message_id>) so concurrent
    metadata keys and earlier message batches are preserved.
    """
    _ensure_schema()
    sid = str(session_id or "").strip()
    if not sid or isinstance(message_id, bool):
        return False
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return False
    if mid <= 0:
        return False
    clean = _clean_study_questions(questions)
    if not clean:
        return False
    path = "{study_next_%d}" % mid
    with _connect() as conn:
        row = conn.execute(
            "UPDATE chat_sessions SET metadata = jsonb_set(COALESCE(metadata, '{}'::jsonb), %s::text[], %s, true), "
            "updated_at = now() WHERE id = %s RETURNING id",
            (path, _jsonb(clean), sid),
        ).fetchone()
    return bool(row)


def get_study_next_questions(session_id: Any, message_id: Any) -> List[str]:
    """Read the study next questions stored for one message (empty list when absent)."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    if not sid or isinstance(message_id, bool):
        return []
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return []
    if mid <= 0:
        return []
    with _connect() as conn:
        row = conn.execute("SELECT metadata FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
    meta = row.get("metadata") if row and isinstance(row.get("metadata"), dict) else {}
    return _clean_study_questions(meta.get("study_next_%d" % mid))


def get_study_questions_history(session_id: Any) -> List[str]:
    """All study next questions previously suggested in one session (oldest first)."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    if not sid:
        return []
    with _connect() as conn:
        row = conn.execute("SELECT metadata FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
    meta = row.get("metadata") if row and isinstance(row.get("metadata"), dict) else {}
    by_message = _study_next_questions_map(meta)
    out: List[str] = []
    seen = set()
    for mid in sorted(by_message):
        for q in by_message[mid]:
            key = q.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(q)
    return out


def _study_source_fks(conn, session_id: Any, message_id: Any) -> Tuple[Optional[str], Optional[int]]:
    """Resolve nullable study source ids to safe FK values (missing rows become NULL)."""
    sid: Optional[str] = None
    mid: Optional[int] = None
    if session_id not in (None, ""):
        raw_sid = str(session_id).strip()[:120]
        if raw_sid and conn.execute("SELECT 1 FROM chat_sessions WHERE id = %s", (raw_sid,)).fetchone():
            sid = raw_sid
    if message_id not in (None, "") and not isinstance(message_id, bool):
        try:
            n = int(message_id)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            row = conn.execute("SELECT session_id FROM messages WHERE id = %s", (n,)).fetchone()
            if row and (sid is None or str(row.get("session_id") or "") == sid):
                mid = n
    return sid, mid


def seed_study_quick_check(session_id: Any, message_id: Any, check_id: Any, topic: Any,
                           question: Any, options: Any, answer: Any, explanation: Any) -> Optional[int]:
    """Upsert one study quick-check review item and return its review_items id."""
    _ensure_schema()
    from learning_blocks import normalize_quiz
    clean_check_id = str(check_id or "").strip()[:80]
    if not clean_check_id:
        raise ValueError("check_id is required")
    quiz, err = normalize_quiz({
        "question": question,
        "options": options,
        "answer": answer,
        "explanation": explanation,
    })
    if quiz is None:
        raise ValueError(err or "invalid quick check")
    sid_key = str(session_id).strip() if session_id not in (None, "") else "na"
    mid_key = str(message_id) if message_id not in (None, "") and not isinstance(message_id, bool) else "na"
    item_key = "studyqc:%s:%s:%s" % (sid_key[:80], mid_key[:32], clean_check_id)
    topic_source = str(topic or "").strip() or str(quiz["question"]).splitlines()[0]
    topic_text = _review_topic(topic_source)
    with _connect() as conn:
        with conn.transaction():
            sid, mid = _study_source_fks(conn, session_id, message_id)
            row = conn.execute(
                "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, topic, prompt, "
                "options, answer, explanation, card_type) "
                "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, %s, %s, 'choice') "
                "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                "options = EXCLUDED.options, answer = EXCLUDED.answer, explanation = EXCLUDED.explanation, "
                "source_session_id = COALESCE(EXCLUDED.source_session_id, review_items.source_session_id), "
                "source_message_id = COALESCE(EXCLUDED.source_message_id, review_items.source_message_id), "
                "updated_at = now() "
                "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                "OR review_items.options IS DISTINCT FROM EXCLUDED.options OR review_items.answer IS DISTINCT FROM EXCLUDED.answer "
                "OR review_items.explanation IS DISTINCT FROM EXCLUDED.explanation "
                "OR review_items.source_session_id IS DISTINCT FROM EXCLUDED.source_session_id "
                "OR review_items.source_message_id IS DISTINCT FROM EXCLUDED.source_message_id "
                "RETURNING id",
                (item_key, sid, mid, topic_text, str(quiz["question"])[:1000],
                 _jsonb([str(o)[:500] for o in quiz["options"]]), int(quiz["answer"]),
                 str(quiz["explanation"])[:2000]),
            ).fetchone()
            if row is None:
                row = conn.execute("SELECT id FROM review_items WHERE item_key = %s", (item_key,)).fetchone()
    return int(row["id"]) if row else None


def seed_study_flashcards(session_id: Any = None, message_id: Any = None,
                          topic: Any = None, cards: Any = None) -> List[int]:
    """Upsert study flashcards into review_items and return ids aligned with cards."""
    _ensure_schema()
    if isinstance(topic, list) and not isinstance(cards, list):
        topic, cards = (cards if isinstance(cards, str) else "Study"), topic
    if not isinstance(cards, list):
        return []
    sid_key = str(session_id).strip() if session_id not in (None, "") else "na"
    mid_key = str(message_id) if message_id not in (None, "") and not isinstance(message_id, bool) else "na"
    clean_cards: List[Tuple[int, str, str]] = []
    for idx, card in enumerate(cards[:8]):
        if not isinstance(card, dict):
            continue
        front = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(card.get("front") or ""))).strip()[:500]
        back = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(card.get("back") or ""))).strip()[:1000]
        if not front or not back:
            continue
        clean_cards.append((idx, front, back))
    if not clean_cards:
        return []
    topic_text = _review_topic(topic or "Study")
    ids: List[int] = []
    with _connect() as conn:
        with conn.transaction():
            sid, mid = _study_source_fks(conn, session_id, message_id)
            for idx, front, back in clean_cards:
                item_key = "studyfc:%s:%s:%d" % (sid_key[:80], mid_key[:32], idx)
                row = conn.execute(
                    "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, "
                    "block_index, card_index, topic, prompt, answer_text, card_type) "
                    "VALUES (%s, 'flashcard', %s, %s, NULL, %s, %s, %s, %s, 'basic') "
                    "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                    "answer_text = EXCLUDED.answer_text, card_index = EXCLUDED.card_index, "
                    "source_session_id = COALESCE(EXCLUDED.source_session_id, review_items.source_session_id), "
                    "source_message_id = COALESCE(EXCLUDED.source_message_id, review_items.source_message_id), "
                    "updated_at = now() "
                    "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
                    "OR review_items.answer_text IS DISTINCT FROM EXCLUDED.answer_text "
                    "OR review_items.card_index IS DISTINCT FROM EXCLUDED.card_index "
                    "OR review_items.source_session_id IS DISTINCT FROM EXCLUDED.source_session_id "
                    "OR review_items.source_message_id IS DISTINCT FROM EXCLUDED.source_message_id "
                    "RETURNING id",
                    (item_key, sid, mid, idx, topic_text, front, back),
                ).fetchone()
                if row is None:
                    row = conn.execute("SELECT id FROM review_items WHERE item_key = %s", (item_key,)).fetchone()
                if row:
                    ids.append(int(row["id"]))
    return ids


def delete_note(note_id: Any) -> bool:
    _ensure_schema()
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return False
    if isinstance(note_id, bool) or nid <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM notes_sheets WHERE id = %s RETURNING id", (nid,)).fetchone()
    if row:
        try:
            import sharing
            sharing.revoke_links_for_item('note', nid)
        except Exception:
            pass
    return bool(row)


MAX_PROMPT_DB_CHARS = 12000


def _diagram_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    spec = row.get("spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except Exception:
            spec = {}
    if not isinstance(spec, dict):
        spec = {}
    return {
        "id": int(row.get("id")),
        "title": str(row.get("title") or "Untitled diagram"),
        "diagram_type": str(row.get("diagram_type") or "architecture"),
        "preset": str(row.get("preset") or "classic"),
        "prompt": str(row.get("prompt") or ""),
        "source_kind": str(row.get("source_kind") or "prompt"),
        "source_label": str(row.get("source_label") or ""),
        "source_ref": str(row.get("source_ref") or ""),
        "spec": spec,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def save_diagram(*, title: Any, diagram_type: Any = "architecture", preset: Any = "classic",
                 prompt: Any = "", source_kind: Any = "prompt", source_label: Any = "",
                 source_ref: Any = "", spec: Any) -> Dict[str, Any]:
    """Persist one generated interactive diagram spec."""
    _ensure_schema()
    if not isinstance(spec, dict):
        raise ValueError("diagram spec must be an object")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO diagrams (title, diagram_type, preset, prompt, source_kind, source_label, source_ref, spec) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                str(title or "Untitled diagram")[:200], str(diagram_type or "architecture")[:32],
                str(preset or "classic")[:32], str(prompt or "")[:MAX_PROMPT_DB_CHARS],
                str(source_kind or "prompt")[:24], str(source_label or "")[:240],
                str(source_ref or "")[:120], _jsonb(spec),
            ),
        ).fetchone()
    return _diagram_public(row) or {}


def get_diagram(diagram_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        did = int(diagram_id)
    except (TypeError, ValueError):
        return None
    if isinstance(diagram_id, bool) or did <= 0:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM diagrams WHERE id = %s", (did,)).fetchone()
    return _diagram_public(row)


def list_diagrams(limit: int = 40) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 40), 100))
    except (TypeError, ValueError):
        lim = 40
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM diagrams ORDER BY updated_at DESC, id DESC LIMIT %s", (lim,)
        ).fetchall()
    return [d for d in (_diagram_public(r) for r in rows) if d]


def update_diagram(diagram_id: Any, *, title: Any = None, preset: Any = None, prompt: Any = None,
                   source_kind: Any = None, source_label: Any = None, source_ref: Any = None,
                   spec: Any = None) -> Optional[Dict[str, Any]]:
    """Update fields on a saved diagram; omitted/None values stay unchanged."""
    _ensure_schema()
    try:
        did = int(diagram_id)
    except (TypeError, ValueError):
        return None
    if isinstance(diagram_id, bool) or did <= 0:
        return None
    sets: List[str] = []
    params: List[Any] = []
    if title is not None:
        sets.append("title = %s"); params.append(str(title)[:200])
    if preset is not None:
        sets.append("preset = %s"); params.append(str(preset)[:32])
    if prompt is not None:
        sets.append("prompt = %s"); params.append(str(prompt)[:MAX_PROMPT_DB_CHARS])
    if source_kind is not None:
        sets.append("source_kind = %s"); params.append(str(source_kind)[:24])
    if source_label is not None:
        sets.append("source_label = %s"); params.append(str(source_label)[:240])
    if source_ref is not None:
        sets.append("source_ref = %s"); params.append(str(source_ref)[:120])
    if spec is not None:
        if not isinstance(spec, dict):
            raise ValueError("diagram spec must be an object")
        sets.append("spec = %s"); params.append(_jsonb(spec))
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT id FROM diagrams WHERE id = %s FOR UPDATE", (did,)).fetchone()
            if not row:
                return None
            if sets:
                sets.append("updated_at = now()")
                params.append(did)
                row = conn.execute(
                    "UPDATE diagrams SET " + ", ".join(sets) + " WHERE id = %s RETURNING *", tuple(params)
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM diagrams WHERE id = %s", (did,)).fetchone()
    return _diagram_public(row)


def delete_diagram(diagram_id: Any) -> bool:
    _ensure_schema()
    try:
        did = int(diagram_id)
    except (TypeError, ValueError):
        return False
    if isinstance(diagram_id, bool) or did <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM diagrams WHERE id = %s RETURNING id", (did,)).fetchone()
    if row:
        try:
            import sharing
            sharing.revoke_links_for_item('diagram', did)
        except Exception:
            pass
    return bool(row)


# ── Fork / regenerate / search ─────────────────────────────────────────────
def fork_session(sid: str, *, turn_index: Optional[int] = None, message_id: Optional[int] = None,
                 title: Optional[str] = None) -> Dict[str, Any]:
    """Fork a conversation into a new session.

    ``turn_index`` copies turns strictly before that number (a boundary). ``message_id``
    copies everything through the turn that message belongs to, so branching from an
    assistant answer keeps the question and that answer. With neither, all turns copy.
    """
    _ensure_schema()
    src_id = str(sid or "").strip()
    with _connect() as conn:
        with conn.transaction():
            orig = conn.execute("SELECT * FROM chat_sessions WHERE id = %s FOR UPDATE", (src_id,)).fetchone()
            if not orig:
                raise ValueError("chat not found")
            k = None
            include_turn = False
            if message_id is not None:
                try:
                    mid = int(message_id)
                except (TypeError, ValueError):
                    raise ValueError("message_id must be an integer")
                mrow = conn.execute(
                    "SELECT turn_index FROM messages WHERE id = %s AND session_id = %s", (mid, src_id)
                ).fetchone()
                if not mrow:
                    raise ValueError("message not found in this chat")
                k = int(mrow["turn_index"])
                include_turn = True
            elif turn_index is not None:
                if isinstance(turn_index, bool):
                    raise ValueError("turn_index must be an integer")
                try:
                    k = int(turn_index)
                except (TypeError, ValueError):
                    raise ValueError("turn_index must be an integer")
            else:
                trow = conn.execute(
                    "SELECT COALESCE(MAX(turn_index), 0) + 1 AS nxt FROM messages WHERE session_id = %s", (src_id,)
                ).fetchone()
                k = int(trow["nxt"])
            if k < 1:
                raise ValueError("turn_index must be 1 or greater")
            rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = %s AND turn_index " + ("<= %s" if include_turn else "< %s") + " ORDER BY turn_index ASC, id ASC",
                (src_id, k),
            ).fetchall()
            new_id = uuid.uuid4().hex
            if title is not None and str(title).strip():
                new_title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(title))).strip()[:120]
                title_auto = False
            else:
                base = str(orig.get("title") or "New chat").strip()
                new_title = (base[:110] + " (branch)") if base and base != "New chat" else "New chat"
                title_auto = bool(orig.get("title_auto", True)) and new_title == "New chat"
            preview = ""
            for r in rows:
                if r.get("role") == "assistant" and r.get("content"):
                    preview = derive_preview(r.get("content"))
            orig_meta = orig.get("metadata") if isinstance(orig.get("metadata"), dict) else {}
            fork_meta: Dict[str, Any] = {}
            if isinstance(orig_meta.get("learning_path"), dict):
                fork_meta["learning_path"] = clean_learning_path(orig_meta.get("learning_path"))
                if fork_meta["learning_path"] is None:
                    fork_meta.pop("learning_path", None)
            if isinstance(orig_meta.get("learning_paths_archive"), list):
                try:
                    import keep_learning as _kl_fork
                    fork_arch = _kl_fork.normalize_archive(orig_meta.get("learning_paths_archive"))
                    if fork_arch:
                        fork_meta["learning_paths_archive"] = fork_arch
                except Exception:
                    pass
            conn.execute(
                "INSERT INTO chat_sessions (id, title, title_auto, preview, message_count, created_at, updated_at, metadata, "
                "parent_session_id, fork_turn_index, goal_space_id) "
                "VALUES (%s, %s, %s, %s, %s, now(), now(), %s::jsonb, %s, %s, %s)",
                (new_id, new_title, title_auto, preview, len(rows), _jsonb(fork_meta), src_id, k, orig.get("goal_space_id")),
            )
            copied = 0
            for r in rows:
                new_row = conn.execute(
                    "INSERT INTO messages (session_id, turn_index, role, content, quiz, diagram, diagram_engine, "
                    "reasoning_effort, attachments, sources, blocks, sql_refs, followups, code_reviews, practice_states, dictation, llm_runner, usage, "
                    "quiz_answer, quiz_answered_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (new_id, r["turn_index"], r["role"], r.get("content") or "",
                     _jsonb(r.get("quiz")) if r.get("quiz") is not None else None, r.get("diagram"),
                     r.get("diagram_engine"), r.get("reasoning_effort"),
                     _jsonb(r.get("attachments") if isinstance(r.get("attachments"), list) else []),
                     _jsonb(r.get("sources") if isinstance(r.get("sources"), list) else []),
                     _jsonb(r.get("blocks") if isinstance(r.get("blocks"), list) else []),
                     _jsonb(r.get("sql_refs") if isinstance(r.get("sql_refs"), dict) else {}),
                     _jsonb(clean_followups(r.get("followups"))),
                     _jsonb(r.get("code_reviews") if isinstance(r.get("code_reviews"), dict) else {}),
                     _jsonb(r.get("practice_states") if isinstance(r.get("practice_states"), dict) else {}),
                     _jsonb(r.get("dictation")) if r.get("dictation") is not None else None,
                     r.get("llm_runner"),
                     _jsonb(r.get("usage")) if r.get("usage") is not None else None,
                     r.get("quiz_answer"), r.get("quiz_answered_at")),
                ).fetchone()
                copied += 1
                if r.get("role") == "assistant":
                    topic = _review_topic(new_title)
                    _seed_message_review_items(conn, int(new_row["id"]), new_id, r.get("quiz"), r.get("blocks"), topic)
            if rows:
                # Copy document links for the copied turns' sessions (best effort).
                conn.execute(
                    "INSERT INTO session_documents (session_id, document_id) SELECT %s, document_id FROM session_documents "
                    "WHERE session_id = %s ON CONFLICT DO NOTHING",
                    (new_id, src_id),
                )
            srow = conn.execute(
                "SELECT id, title, preview, message_count, created_at, updated_at, pinned_at, parent_session_id, fork_turn_index, goal_space_id "
                "FROM chat_sessions WHERE id = %s", (new_id,)
            ).fetchone()
    return {"session": _session_public(srow), "messages_copied": copied, "fork_turn_index": k}


def search_library(q: Any, limit: int = 8) -> Dict[str, Any]:
    """Grouped search across documents, notes, diagrams and chats."""
    import feature_sources
    return feature_sources.search_library(q, limit=limit)


def search_messages(q: Any, *, limit: int = 20, session_id: Optional[str] = None, kind: Optional[str] = None) -> Dict[str, Any]:
    """Global full-text + substring search across chat titles, message content, quiz, blocks, sources, attachments."""
    _ensure_schema()
    query = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(q or ""))).strip()
    if not query:
        raise ValueError("search query is required")
    if len(query) > 200:
        query = query[:200]
    try:
        lim = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        lim = 20
    like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    where = [
        "(to_tsvector('english', concat_ws(' ', s.title, m.content, COALESCE(m.quiz::text, ''), COALESCE(m.blocks::text, ''), COALESCE(m.sources::text, ''), COALESCE(m.attachments::text, ''))) "
        "@@ websearch_to_tsquery('english', %s) OR s.title ILIKE %s OR m.content ILIKE %s "
        "OR COALESCE(m.quiz::text, '') ILIKE %s OR COALESCE(m.blocks::text, '') ILIKE %s "
        "OR COALESCE(m.sources::text, '') ILIKE %s OR COALESCE(m.attachments::text, '') ILIKE %s)"
    ]
    params: List[Any] = [query, like, like, like, like, like, like]
    if session_id:
        where.append("m.session_id = %s"); params.append(str(session_id))
    sql = (
        "SELECT m.id, m.session_id, m.turn_index, m.role, m.content, m.quiz, m.blocks, m.sources, m.attachments, "
        "m.created_at, s.title AS session_title, s.pinned_at IS NOT NULL AS pinned, "
        "ts_rank_cd(to_tsvector('english', concat_ws(' ', s.title, m.content, COALESCE(m.quiz::text, ''), COALESCE(m.blocks::text, ''), COALESCE(m.sources::text, ''), COALESCE(m.attachments::text, ''))), "
        "websearch_to_tsquery('english', %s)) AS rank "
        "FROM messages m JOIN chat_sessions s ON s.id = m.session_id WHERE " + " AND ".join(where) +
        " ORDER BY rank DESC, m.created_at DESC, m.id DESC LIMIT %s"
    )
    # rank param first, then where params, then limit
    with _connect() as conn:
        rows = conn.execute(sql, [query] + params + [lim * 3]).fetchall()
    qlow = query.casefold()
    words = [w for w in re.findall(r"[A-Za-z0-9_]+", qlow) if len(w) >= 2]
    results: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for r in rows:
        content = str(r.get("content") or "")
        title = str(r.get("session_title") or "")
        fields_text = {
            "content": content,
            "quiz": json.dumps(r.get("quiz") or {}, ensure_ascii=False) if r.get("quiz") else "",
            "blocks": json.dumps(r.get("blocks") or [], ensure_ascii=False) if r.get("blocks") else "",
            "sources": " ".join(str(s.get("title") or "") + " " + str(s.get("url") or "") + " " + str(s.get("site") or "") for s in (r.get("sources") or []) if isinstance(s, dict)),
            "attachments": " ".join(str(a.get("filename") or "") for a in (r.get("attachments") or []) if isinstance(a, dict)),
        }
        def has(text: str) -> bool:
            low = text.casefold()
            return qlow in low or any(w in low for w in words)
        match_field = "title" if has(title) else next((k for k in ("content", "quiz", "blocks", "sources", "attachments") if has(fields_text[k])), "")
        # Determine category for result kind and optional filter.
        quiz = r.get("quiz") if isinstance(r.get("quiz"), dict) else None
        blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
        if match_field == "quiz" and quiz:
            rkind = "quiz"
        elif match_field == "blocks" and blocks:
            btype = str((blocks[0] or {}).get("type") or "") if isinstance(blocks[0], dict) else ""
            rkind = "flashcard" if btype == "flashcards" else "study"
        elif match_field == "sources":
            rkind = "source"
        elif match_field == "attachments":
            rkind = "document"
        elif quiz and has(json.dumps(quiz, ensure_ascii=False)):
            rkind = "quiz"
        elif blocks and has(json.dumps(blocks, ensure_ascii=False)):
            btype = str((blocks[0] or {}).get("type") or "") if isinstance(blocks[0], dict) else ""
            rkind = "flashcard" if btype == "flashcards" else "study"
        else:
            rkind = "chat"
        if kind and str(kind).lower() not in ("", "all") and rkind != str(kind).lower():
            continue
        if match_field in ("quiz", "blocks", "sources", "attachments"):
            # Build a readable snippet from the structured field rather than raw JSON.
            base_text = title if match_field == "title" else (
                content if match_field == "content" else
                (str(quiz.get("question") or "") + " " + str(quiz.get("explanation") or "") if quiz else
                 " ".join(str(b.get("title") or b.get("prompt") or b.get("text") or "") for b in blocks if isinstance(b, dict)) if blocks else
                 fields_text["sources"] if match_field == "sources" else fields_text["attachments"])
            )
        else:
            base_text = content or title
        base_text = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(base_text))).strip()
        low_base = base_text.casefold()
        pos = low_base.find(qlow)
        if pos < 0:
            for w in words:
                pos = low_base.find(w)
                if pos >= 0:
                    break
        if pos < 0:
            snippet = base_text[:220]
        else:
            start = max(0, pos - 70)
            end = min(len(base_text), pos + len(query) + 130)
            snippet = ("…" if start > 0 else "") + base_text[start:end] + ("…" if end < len(base_text) else "")
        results.append({
            "message_id": int(r["id"]), "session_id": r["session_id"], "session_title": title,
            "role": r.get("role") or "user", "turn_index": int(r.get("turn_index") or 0),
            "kind": rkind, "field": match_field, "snippet": snippet,
            "rank": float(r.get("rank") or 0), "pinned": bool(r.get("pinned")),
            "created_at": _iso(r.get("created_at")),
        })
        counts[rkind] = counts.get(rkind, 0) + 1
        if len(results) >= lim:
            break
    return {"q": query, "results": results, "counts": counts, "total": len(results)}


def get_turn_for_regenerate(session_id: str, assistant_message_id: Any) -> Optional[Dict[str, Any]]:
    """Inspect an assistant turn before regenerating it in place."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    try:
        mid = int(assistant_message_id)
    except (TypeError, ValueError):
        return None
    with _connect() as conn:
        arow = conn.execute(
            "SELECT * FROM messages WHERE id = %s AND session_id = %s AND role = 'assistant'", (mid, sid)
        ).fetchone()
        if not arow:
            return None
        t = int(arow["turn_index"])
        urow = conn.execute(
            "SELECT * FROM messages WHERE session_id = %s AND turn_index = %s AND role = 'user' ORDER BY id ASC LIMIT 1",
            (sid, t),
        ).fetchone()
        max_t = conn.execute(
            "SELECT COALESCE(MAX(turn_index), 0) AS m FROM messages WHERE session_id = %s", (sid,)
        ).fetchone()["m"]
        srow = conn.execute("SELECT title FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
    if not urow:
        return None
    att = urow.get("attachments") if isinstance(urow.get("attachments"), list) else []
    return {
        "session_id": sid, "assistant_message_id": mid, "user_message_id": int(urow["id"]),
        "turn_index": t, "is_latest": t >= int(max_t or 0), "text": urow.get("content") or "",
        "attachments": att, "has_attachments": bool(att), "dictation": urow.get("dictation"),
        "session_title": srow["title"] if srow else "New chat",
    }


def regenerate_assistant_turn(session_id: str, assistant_message_id: int, reply: str, *,
                              quiz: Optional[Dict[str, Any]] = None, diagram: Optional[str] = None,
                              diagram_engine: Optional[str] = None, reasoning_effort: Optional[str] = None,
                              sources: Optional[Iterable[Dict[str, Any]]] = None,
                              blocks: Optional[Iterable[Dict[str, Any]]] = None,
                              llm_runner: Optional[str] = None,
                              usage: Optional[Dict[str, Any]] = None,
                              sql_refs: Optional[Dict[str, Any]] = None,
                              followups: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Replace an assistant reply in place, keeping the message id and stable review item keys."""
    _ensure_schema()
    sid = str(session_id or "")
    mid = int(assistant_message_id)
    assistant_text = str(reply or "")
    src_list = clean_sources(list(sources) if sources is not None else [])
    _pub_blocks, _sql_refs = _split_block_refs(blocks, sql_refs)
    blk_list = clean_blocks(list(_pub_blocks) if _pub_blocks is not None else [])
    fu_list = clean_followups(followups)
    preview = derive_preview(assistant_text)
    with _connect() as conn:
        with conn.transaction():
            arow = conn.execute(
                "SELECT id, turn_index, blocks, code_reviews FROM messages WHERE id = %s AND session_id = %s AND role = 'assistant' FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not arow:
                raise ValueError("assistant message not found")
            carried_cr = _carry_code_reviews(arow.get("blocks"), arow.get("code_reviews"), blk_list)
            t = int(arow["turn_index"])
            urow = conn.execute(
                "SELECT id FROM messages WHERE session_id = %s AND turn_index = %s AND role = 'user' ORDER BY id ASC LIMIT 1",
                (sid, t),
            ).fetchone()
            updated_row = conn.execute(
                "UPDATE messages SET content = %s, quiz = %s, diagram = %s, diagram_engine = %s, reasoning_effort = %s, "
                "sources = %s, blocks = %s, sql_refs = %s, followups = %s, llm_runner = %s, usage = %s, quiz_answer = NULL, quiz_answered_at = NULL, "
                "code_reviews = %s, practice_states = '{}'::jsonb, diagram_job = NULL WHERE id = %s RETURNING id",
                (assistant_text, _jsonb(quiz) if quiz is not None else None, diagram, diagram_engine, reasoning_effort,
                 _jsonb(src_list), _jsonb(blk_list), _jsonb(_sql_refs or {}), _jsonb(fu_list), llm_runner,
                 _jsonb(usage) if usage is not None else None, _jsonb(carried_cr), mid),
            ).fetchone()
            srow = conn.execute(
                "UPDATE chat_sessions SET preview = %s, updated_at = now() WHERE id = %s RETURNING title",
                (preview, sid),
            ).fetchone()
            old_keys = [r["item_key"] for r in conn.execute(
                "SELECT item_key FROM review_items WHERE source_message_id = %s", (mid,)
            ).fetchall()]
            _seed_message_review_items(conn, mid, sid, quiz, blk_list, _review_topic(srow.get("title") if srow else "General"))
            new_keys = _expected_review_item_keys(mid, quiz, blk_list)
            stale = [k for k in old_keys if k not in new_keys]
            if stale:
                conn.execute(
                    "DELETE FROM review_items ri WHERE ri.source_message_id = %s AND ri.item_key = ANY(%s) "
                    "AND NOT EXISTS (SELECT 1 FROM review_attempts ra WHERE ra.item_id = ri.id)",
                    (mid, stale),
                )
    return {
        "session_id": sid, "assistant_message_id": mid,
        "user_message_id": int(urow["id"]) if urow else None,
        "turn_index": t, "title": srow["title"] if srow else "",
        "preview": preview,
    }


# ── Hints / remediation / practice block state / TTS lookup ────────────────
def _resolve_quiz_item(conn, message_id: Any = None, item_id: Any = None) -> Optional[Dict[str, Any]]:
    if item_id is not None:
        try:
            iid = int(item_id)
        except (TypeError, ValueError):
            return None
        if isinstance(item_id, bool) or iid <= 0:
            return None
        return conn.execute("SELECT * FROM review_items WHERE id = %s AND kind = 'quiz' FOR UPDATE", (iid,)).fetchone()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    if isinstance(message_id, bool) or mid <= 0:
        return None
    return conn.execute("SELECT * FROM review_items WHERE item_key = %s AND kind = 'quiz' FOR UPDATE", ("q:%d" % mid,)).fetchone()


def get_quiz_hints(*, message_id: Any = None, item_id: Any = None) -> Dict[str, Any]:
    """Return cached hints by rung (never includes the answer or explanation)."""
    _ensure_schema()
    with _connect() as conn:
        row = _resolve_quiz_item(conn, message_id=message_id, item_id=item_id)
    if not row:
        return {"hints": [], "cached": [], "count": 0}
    raw = row.get("hints") if isinstance(row.get("hints"), list) else []
    hints = [str(x or "") if x else "" for x in raw]
    while hints and not hints[-1]:
        hints.pop()
    return {"hints": hints, "cached": [hints[i] for i in range(len(hints)) if hints[i]], "count": sum(1 for h in hints if h)}


def save_quiz_hint(*, message_id: Any = None, item_id: Any = None, rung: Any = 1, hint: Any = "") -> Dict[str, Any]:
    """Cache one safe hint string at its rung (1-4). Returns cached + hints_used."""
    _ensure_schema()
    import remediation as _rem
    try:
        ri = int(rung)
    except (TypeError, ValueError):
        raise ValueError("rung must be an integer from 1 to %d" % _rem.HINT_RUNGS)
    if isinstance(rung, bool) or not 1 <= ri <= _rem.HINT_RUNGS:
        raise ValueError("rung must be an integer from 1 to %d" % _rem.HINT_RUNGS)
    text = str(hint or "").strip()
    if not text or len(text) > _rem._HINT_MAX:
        raise ValueError("hint must be 1 to %d characters" % _rem._HINT_MAX)
    with _connect() as conn:
        with conn.transaction():
            row = _resolve_quiz_item(conn, message_id=message_id, item_id=item_id)
            if not row:
                return {"found": False, "hints": [], "hints_used": 0, "cached": False}
            hints = list(row.get("hints") or []) if isinstance(row.get("hints"), list) else []
            while len(hints) < _rem.HINT_RUNGS:
                hints.append("")
            if hints[ri - 1]:
                return {"found": True, "item_id": int(row["id"]), "rung": ri, "hint": hints[ri - 1],
                        "hints": hints, "hints_used": sum(1 for h in hints if h), "cached": True}
            hints[ri - 1] = text
            conn.execute("UPDATE review_items SET hints = %s, updated_at = now() WHERE id = %s", (_jsonb(hints), int(row["id"])))
    return {"found": True, "item_id": int(row["id"]), "rung": ri, "hint": text, "hints": hints,
            "hints_used": sum(1 for h in hints if h), "cached": False}


def mark_quiz_hint_revealed(*, message_id: Any = None, item_id: Any = None, rung: Any = 1) -> Optional[Dict[str, Any]]:
    """Record that the learner has actually seen hints up to ``rung`` (for chat hydration)."""
    _ensure_schema()
    try:
        ri = int(rung)
    except (TypeError, ValueError):
        return None
    if isinstance(rung, bool) or not 1 <= ri <= 4:
        return None
    with _connect() as conn:
        with conn.transaction():
            row = _resolve_quiz_item(conn, message_id=message_id, item_id=item_id)
            if not row:
                return None
            cur = int(row.get("hints_revealed") or 0)
            new_val = max(cur, ri)
            if new_val != cur:
                conn.execute("UPDATE review_items SET hints_revealed = %s, updated_at = now() WHERE id = %s", (new_val, int(row["id"])))
    return {"item_id": int(row["id"]), "hints_revealed": new_val}


def quiz_context_for_followup(session_id: str, message_id: Any) -> Optional[Dict[str, Any]]:
    """Gather stored quiz + attempts + hints for an Explain-my-mistake follow-up."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT m.id, m.session_id, m.turn_index, m.quiz, m.quiz_answer, s.title AS session_title "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.id = %s AND m.session_id = %s AND m.role = 'assistant'", (mid, sid)
        ).fetchone()
        if not row or not isinstance(row.get("quiz"), dict) or not row.get("quiz"):
            return None
        item = conn.execute("SELECT * FROM review_items WHERE item_key = %s", ("q:%d" % mid,)).fetchone()
        attempts = conn.execute(
            "SELECT selected, is_correct, confidence, hints_used, reviewed_at FROM review_attempts ra "
            "JOIN review_items ri ON ri.id = ra.item_id WHERE ri.item_key = %s ORDER BY ra.id DESC LIMIT 10",
            ("q:%d" % mid,),
        ).fetchall() if item else []
    quiz = row["quiz"]
    opts = quiz.get("options") if isinstance(quiz.get("options"), list) else []
    answer = quiz.get("answer")
    selected = row.get("quiz_answer")
    if selected is None and attempts:
        # Most recent wrong/any selected pick from attempts.
        selected = None
        for a in attempts:
            if a.get("selected") is not None:
                selected = int(a["selected"]); break
    if selected is None:
        selected = -1
    try:
        answer_idx = int(answer)
    except (TypeError, ValueError):
        answer_idx = -1
    hints = item.get("hints") if item and isinstance(item.get("hints"), list) else []
    return {
        "session_id": sid, "message_id": mid, "turn_index": int(row.get("turn_index") or 0),
        "topic": _review_topic(row.get("session_title") or "General"),
        "question": str(quiz.get("question") or ""), "options": [str(o) for o in opts[:4]],
        "answer": int(selected), "correct_answer": answer_idx,
        "explanation": str(quiz.get("explanation") or ""),
        "selected_text": str(opts[int(selected)]) if 0 <= int(selected) < len(opts) else "",
        "correct_text": str(opts[answer_idx]) if 0 <= answer_idx < len(opts) else "",
        "attempts": len(attempts), "confidence": (attempts[0].get("confidence") if attempts else (item.get("last_confidence") if item else None)),
        "hints_used": sum(1 for h in hints if h),
        "wrong_pick": int(selected) if 0 <= int(selected) < len(opts) and int(selected) != answer_idx else None,
        "item_id": int(item["id"]) if item else None,
    }


def get_message_for_tts(message_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    if isinstance(message_id, bool) or mid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, session_id, role, content, created_at FROM messages WHERE id = %s AND role = 'assistant'", (mid,)
        ).fetchone()
    if not row:
        return None
    return {"id": int(row["id"]), "session_id": row["session_id"], "role": row["role"],
            "content": str(row.get("content") or ""), "created_at": _iso(row.get("created_at"))}


def save_practice_block(session_id: str, message_id: Any, block_index: Any, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Persist one checked practice block's state under messages.practice_states."""
    _ensure_schema()
    sid = str(session_id or "").strip()
    try:
        mid = int(message_id); bidx = int(block_index)
    except (TypeError, ValueError):
        raise ValueError("message_id and block_index must be integers")
    if isinstance(message_id, bool) or isinstance(block_index, bool) or mid <= 0 or bidx < 0 or bidx > 100:
        raise ValueError("invalid message_id or block_index")
    if not isinstance(state, dict):
        raise ValueError("state must be an object")
    safe_state = _strip_long_dashes_obj(json.loads(json.dumps(state, ensure_ascii=False, default=str)))
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT id, blocks, practice_states FROM messages WHERE id = %s AND session_id = %s AND role = 'assistant' FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not row:
                return None
            blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
            if bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
                raise ValueError("practice block not found")
            if str(blocks[bidx].get("type") or "").lower() not in ("cloze", "shortanswer", "worked", "sql"):
                raise ValueError("block is not a practice block")
            ps = row.get("practice_states") if isinstance(row.get("practice_states"), dict) else {}
            ps = dict(ps)
            ps[str(bidx)] = safe_state
            conn.execute("UPDATE messages SET practice_states = %s WHERE id = %s", (_jsonb(ps), mid))
    return {"session_id": sid, "message_id": mid, "block_index": bidx, "state": safe_state, "practice_states": ps}


# ═══════════════════════════════════════════════════════════════════════════
# Question bank, quiz packs, mock exams, study plan, LMS feeds, calendar
# ═══════════════════════════════════════════════════════════════════════════

def _question_bank_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    opts = row.get("options") if isinstance(row.get("options"), list) else []
    return {
        "id": int(row["id"]),
        "fingerprint": row.get("fingerprint") or "",
        "kind": row.get("kind") or "quiz",
        "format": str(row.get("format") or "single_best"),
        "topic": row.get("topic") or "General",
        "prompt": row.get("prompt") or "",
        "options": [str(o) for o in opts],
        "answer": row.get("answer"),
        "explanation": row.get("explanation") or "",
        "answer_text": row.get("answer_text") or "",
        "source": row.get("source") or "chat",
        "source_session_id": row.get("source_session_id"),
        "pack_id": int(row["pack_id"]) if row.get("pack_id") is not None else None,
        "tags": row.get("tags") if isinstance(row.get("tags"), list) else [],
        "provenance": row.get("provenance") if isinstance(row.get("provenance"), dict) else {},
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def question_bank_fingerprints() -> List[str]:
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute("SELECT fingerprint FROM question_bank").fetchall()
    return [str(r["fingerprint"]) for r in rows if r.get("fingerprint")]


def question_bank_uniqueness_items(limit: int = 5000) -> List[Dict[str, Any]]:
    """Existing generated quiz items for the uniqueness gate (latest first)."""
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 5000), 20000))
    except (TypeError, ValueError):
        lim = 5000
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, pack_id, prompt, options, answer, provenance, source, tags, format "
            "FROM question_bank WHERE kind = 'quiz' ORDER BY id DESC LIMIT %s",
            (lim,),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        prov = data.get("provenance") if isinstance(data.get("provenance"), dict) else {}
        opts = data.get("options") if isinstance(data.get("options"), list) else []
        out.append({
            "id": data.get("id"),
            "pack_id": data.get("pack_id"),
            "question": str(data.get("prompt") or ""),
            "options": opts,
            "answer": data.get("answer"),
            "format": data.get("format") or prov.get("question_format") or "single_best",
            "provenance": prov,
            "source_quote": prov.get("source_quote") or prov.get("quote") or "",
            "question_format": data.get("format") or prov.get("question_format") or "single_best",
            "cognitive_level": prov.get("cognitive_level") or "",
            "coverage_point_ids": prov.get("coverage_point_ids") or [],
        })
    return out


def add_question_bank_item(item: Dict[str, Any], *, source: str = "chat", source_session_id: Optional[str] = None,
                           pack_id: Optional[int] = None, tags: Optional[List[str]] = None) -> Dict[str, Any]:
    """Insert one validated quiz/flashcard item into the bank, deduping by fingerprint."""
    if not isinstance(item, dict):
        raise ValueError("bank item must be an object")
    fp = str(item.get("fingerprint") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", fp):
        import quiz_packs
        fp = quiz_packs.fingerprint(item)
    kind = str(item.get("kind") or "quiz").strip().lower()
    if kind not in ("quiz", "flashcard"):
        kind = "quiz"
    topic = re.sub(r"\s+", " ", str(item.get("topic") or "General")).strip()[:100] or "General"
    prompt = str(item.get("prompt") or item.get("question") or "").strip()[:1200]
    if not prompt:
        raise ValueError("bank item needs a prompt")
    options = item.get("options")
    answer = item.get("answer")
    prov = item.get("provenance") if isinstance(item.get("provenance"), dict) else {}
    fmt = str(
        item.get("question_format") or item.get("format")
        or prov.get("question_format") or "single_best"
    ).strip().lower() or "single_best"
    if kind == "quiz":
        import mcq_formats

        spec = mcq_formats.get_format(fmt)
        if spec is None or not spec.enabled:
            raise ValueError("unsupported quiz format")
        raw_opts = options if isinstance(options, list) else []
        if mcq_formats.answer_kind(fmt) == "numeric":
            option_count = 4
            raw_opts = []
        else:
            if len(raw_opts) not in (4, 5):
                raise ValueError("quiz bank item needs four or five options")
            option_count = len(raw_opts)
        clean, err = mcq_formats.validate_item(
            {
                "question": prompt,
                "options": raw_opts,
                "answer": answer,
                "tolerance": item.get("tolerance"),
                "explanation": str(item.get("explanation") or "") or "Explanation not recorded.",
            },
            fmt, option_count=option_count,
        )
        if clean is None:
            raise ValueError("quiz bank item failed validation: %s" % (err or "invalid_item"))
        prompt = str(clean["question"])[:1200]
        options = list(clean["options"])
        answer = clean["answer"]
    else:
        options = None
        answer = None
        fmt = "single_best"
    explanation = str(item.get("explanation") or "")[:2000]
    answer_text = str(item.get("answer_text") or "")[:1000]
    tag_list = [str(t)[:40] for t in (tags or item.get("tags") or []) if str(t).strip()][:12]
    _ensure_schema()
    with _connect() as conn:
        existing = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
        if existing:
            return {"item": _question_bank_public(existing), "created": False}
        row = conn.execute(
            "INSERT INTO question_bank (fingerprint, kind, topic, prompt, options, answer, explanation, answer_text, source, "
            "source_session_id, pack_id, tags, format, provenance) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (fp, kind, topic, prompt,
             _jsonb(options) if options is not None else None,
             _jsonb(answer) if answer is not None else None,
             explanation, answer_text,
             str(source or "chat")[:24], source_session_id, pack_id, _jsonb(tag_list),
             fmt, _jsonb(prov)),
        ).fetchone()
    return {"item": _question_bank_public(row), "created": True}


def create_quiz_pack(title: Any, topic: Any, source_name: Any, items: List[Dict[str, Any]],
                     scope: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Persist a generated quiz pack and its deduped question_bank rows."""
    import quiz_packs
    if not isinstance(items, list) or not items:
        raise ValueError("quiz pack needs at least one valid item")
    clean_title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(title or "Quiz pack"))).strip()[:120] or "Quiz pack"
    clean_topic = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(topic or "General"))).strip()[:80] or "General"
    clean_source = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(source_name or ""))).strip()[:200]
    accepted: List[Tuple[Dict[str, Any], str]] = []
    for raw in items[:quiz_packs.MAX_PACK_ITEMS]:
        if not isinstance(raw, dict):
            continue
        prompt = str(raw.get("question") or raw.get("prompt") or "").strip()
        options = raw.get("options")
        if not prompt or not isinstance(options, list) or len(options) != 4:
            continue
        try:
            ans = int(raw.get("answer"))
        except (TypeError, ValueError):
            continue
        if ans < 0 or ans > 3:
            continue
        item = {
            "kind": "quiz", "topic": str(raw.get("topic") or clean_topic)[:100] or clean_topic,
            "prompt": prompt[:1000], "options": [str(o)[:500] for o in options],
            "format": "single_best", "answer": ans, "explanation": str(raw.get("explanation") or "")[:2000],
        }
        item["fingerprint"] = quiz_packs.fingerprint({"question": item["prompt"], "options": item["options"]})
        accepted.append((item, item["fingerprint"]))
    if not accepted:
        raise ValueError("quiz pack has no valid items")
    _ensure_schema()
    added = 0; duplicates = 0; out_items = []
    with _connect() as conn:
        with conn.transaction():
            pack = conn.execute(
                "INSERT INTO quiz_packs (title, topic, source_name, item_count, scope) VALUES (%s, %s, %s, %s, %s) RETURNING *",
                (clean_title, clean_topic, clean_source, len(accepted), _jsonb(scope if isinstance(scope, dict) else {})),
            ).fetchone()
            pack_id = int(pack["id"])
            for ord_idx, (item, fp) in enumerate(accepted):
                row = conn.execute(
                    "INSERT INTO question_bank (fingerprint, kind, topic, prompt, options, answer, explanation, source, pack_id, tags, format) "
                    "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, 'quiz_pack', %s, %s, 'single_best') "
                    "ON CONFLICT (fingerprint) DO NOTHING RETURNING *",
                    (fp, item["topic"], item["prompt"], _jsonb(item["options"]), _jsonb(item["answer"]), item["explanation"],
                     pack_id, _jsonb(["quiz_pack"])),
                ).fetchone()
                if row is None:
                    duplicates += 1
                    row = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
                else:
                    added += 1
                try:
                    conn.execute(
                        "INSERT INTO quiz_pack_items (pack_id, bank_id, ord, provenance) VALUES (%s, %s, %s, %s) "
                        "ON CONFLICT (pack_id, bank_id) DO NOTHING",
                        (pack_id, int(row["id"]), ord_idx,
                         _jsonb({"v": 1, "source": "quiz_pack", "fingerprint": fp})),
                    )
                except Exception:
                    pass
                pub = _question_bank_public(row)
                pub["question"] = pub["prompt"]
                out_items.append(pub)
    try:
        import ledger_db as _ledger_db
        with _connect() as _ledger_conn:
            _ledger_db.seed_quiz_pack_items_conn(_ledger_conn, pack_id)
    except Exception as _ledger_err:
        print('[ledger] quiz pack seed failed pack=%s: %r' % (pack_id, _ledger_err), flush=True)
    return {"pack_id": pack_id, "title": clean_title, "topic": clean_topic, "source_name": clean_source,
            "added": added, "duplicates": duplicates, "total_items": len(out_items), "items": out_items}


def _mcq_pack_public(row: Optional[Dict[str, Any]], items: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    out = {
        "id": int(row["id"]),
        "pack_id": int(row["id"]),
        "title": row.get("title") or "Quiz pack",
        "topic": row.get("topic") or "General",
        "source_name": row.get("source_name") or "",
        "status": row.get("status") or "ready",
        "item_count": int(row.get("item_count") or 0),
        "job_id": row.get("job_id") or "",
        "request_key": row.get("request_key") or "",
        "exam_profile": row.get("exam_profile") or "",
        "difficulty": row.get("difficulty") or "standard",
        "scope": row.get("scope") if isinstance(row.get("scope"), dict) else {},
        "meta": row.get("meta") if isinstance(row.get("meta"), dict) else {},
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }
    if items is not None:
        out["items"] = items
        out["total_items"] = len(items)
    return out


def _normalize_mcq_item(raw: Any, default_topic: str = "General") -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    import mcq_formats
    import quiz_packs

    prompt = str(raw.get("question") or raw.get("prompt") or "").strip()
    if not prompt:
        return None
    prov = raw.get("provenance") if isinstance(raw.get("provenance"), dict) else {}
    prov = dict(prov)
    fmt = str(
        raw.get("question_format") or raw.get("format")
        or prov.get("question_format") or "single_best"
    ).strip().lower() or "single_best"
    spec = mcq_formats.get_format(fmt)
    if spec is None or not spec.enabled:
        return None
    kind = mcq_formats.answer_kind(fmt)
    raw_opts = raw.get("options")
    if kind == "numeric":
        opts = []
        option_count = 4
    else:
        if not isinstance(raw_opts, list) or len(raw_opts) not in (4, 5):
            return None
        opts = [str(o).strip()[:500] for o in raw_opts]
        option_count = len(opts)
    clean, err = mcq_formats.validate_item(
        {
            "question": prompt,
            "options": opts,
            "answer": raw.get("answer"),
            "tolerance": raw.get("tolerance"),
            "explanation": str(raw.get("explanation") or ""),
        },
        fmt, option_count=option_count,
    )
    if clean is None:
        return None
    prompt = clean["question"][:1200]
    explanation = str(clean["explanation"] or "").strip()[:2000]
    if not explanation:
        return None
    fp = quiz_packs.fingerprint({"question": prompt, "options": clean["options"]})
    topic = str(raw.get("topic") or default_topic or "General").strip()[:100] or "General"
    prov.setdefault("source", "mcq_generate")
    for key in ("question_format", "cognitive_level", "difficulty", "source_quote",
                "source_page", "source_slide", "source_section", "exam_profile",
                "exam_profile_version", "grounding_mode", "quality", "chunk_id"):
        if key == "question_format":
            prov[key] = fmt
        elif raw.get(key) is not None:
            prov.setdefault(key, raw.get(key))
    return {
        "kind": "quiz",
        "topic": topic,
        "prompt": prompt,
        "format": fmt,
        "options": clean["options"],
        "answer": clean["answer"],
        "explanation": explanation,
        "fingerprint": fp,
        "provenance": prov,
    }


def create_mcq_pack(title: Any, topic: Any, source_name: Any, *,
                    request_key: Optional[str] = None, job_id: Optional[str] = None,
                    exam_profile: str = "", difficulty: str = "standard",
                    scope: Optional[Dict[str, Any]] = None, meta: Optional[Dict[str, Any]] = None,
                    status: str = "generating", item_count: int = 0) -> Dict[str, Any]:
    """Create a bulk MCQ pack idempotently by request_key."""
    _ensure_schema()
    clean_title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(title or "Quiz pack"))).strip()[:120] or "Quiz pack"
    clean_topic = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(topic or "General"))).strip()[:80] or "General"
    clean_source = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(source_name or ""))).strip()[:200]
    rk = None
    if request_key not in (None, ""):
        rk = str(request_key).strip()
        if not rk or len(rk) > 200:
            raise ValueError("request_key is invalid")
    diff = str(difficulty or "standard").strip().lower()[:30] or "standard"
    if diff not in ("easy", "standard", "hard", "mixed"):
        diff = "standard"
    st = str(status or "generating").strip().lower()
    if st not in ("queued", "generating", "ready", "partial", "failed", "cancelled"):
        st = "generating"
    scope_obj = scope if isinstance(scope, dict) else {}
    meta_obj = meta if isinstance(meta, dict) else {}
    with _connect() as conn:
        with conn.transaction():
            if rk:
                existing = conn.execute("SELECT * FROM quiz_packs WHERE request_key = %s", (rk,)).fetchone()
                if existing:
                    return {"pack": _mcq_pack_public(existing), "created": False, "existing": True}
            row = conn.execute(
                "INSERT INTO quiz_packs (title, topic, source_name, status, item_count, job_id, request_key, "
                "exam_profile, difficulty, scope, meta, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()) "
                "ON CONFLICT (request_key) WHERE request_key IS NOT NULL DO NOTHING RETURNING *",
                (clean_title, clean_topic, clean_source, st, max(0, int(item_count or 0)),
                 str(job_id or "")[:64] or None, rk, str(exam_profile or "")[:80], diff,
                 _jsonb(scope_obj), _jsonb(meta_obj)),
            ).fetchone()
            if row is None and rk:
                row = conn.execute("SELECT * FROM quiz_packs WHERE request_key = %s", (rk,)).fetchone()
                if row:
                    return {"pack": _mcq_pack_public(row), "created": False, "existing": True}
            if row is None:
                # request_key was None: retry plain insert (ON CONFLICT clause needs conflict target)
                row = conn.execute(
                    "INSERT INTO quiz_packs (title, topic, source_name, status, item_count, job_id, request_key, "
                    "exam_profile, difficulty, scope, meta, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) RETURNING *",
                    (clean_title, clean_topic, clean_source, st, max(0, int(item_count or 0)),
                     str(job_id or "")[:64] or None, rk, str(exam_profile or "")[:80], diff,
                     _jsonb(scope_obj), _jsonb(meta_obj)),
                ).fetchone()
    return {"pack": _mcq_pack_public(row), "created": True}


def find_quiz_pack_by_request_key(request_key: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    rk = str(request_key or "").strip()
    if not rk:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM quiz_packs WHERE request_key = %s", (rk,)).fetchone()
    return _mcq_pack_public(row) if row else None


def attach_mcq_job(pack_id: Any, job_id: Any) -> Optional[Dict[str, Any]]:
    """Attach a job id and active job pointer without clobbering concurrent handler meta."""
    _ensure_schema()
    try:
        pid = int(pack_id)
    except (TypeError, ValueError):
        return None
    jid = str(job_id or "").strip()[:64]
    if not jid:
        return None
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "UPDATE quiz_packs SET job_id = %s, "
                "meta = jsonb_set(COALESCE(meta, '{}'::jsonb), '{mcq,active_job_id}', to_jsonb(%s::text), true), "
                "updated_at = now() WHERE id = %s RETURNING *",
                (jid, jid, pid),
            ).fetchone()
    return _mcq_pack_public(row) if row else None


def find_quiz_pack_by_job_id(job_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    jid = str(job_id or "").strip()
    if not jid:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM quiz_packs WHERE job_id = %s ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    return _mcq_pack_public(row) if row else None


def get_quiz_pack(pack_id: Any, *, include_items: bool = True) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        pid = int(pack_id)
    except (TypeError, ValueError):
        return None
    if isinstance(pack_id, bool) or pid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM quiz_packs WHERE id = %s", (pid,)).fetchone()
        if not row:
            return None
        items: List[Dict[str, Any]] = []
        if include_items:
            rows = conn.execute(
                "SELECT i.ord, i.provenance AS item_provenance, b.* FROM quiz_pack_items i "
                "JOIN question_bank b ON b.id = i.bank_id WHERE i.pack_id = %s "
                "ORDER BY i.ord ASC, i.id ASC",
                (pid,),
            ).fetchall()
            for r in rows:
                pub = _question_bank_public(r)
                if pub is None:
                    continue
                pub["ord"] = int(r.get("ord") or 0)
                prov = dict(pub.get("provenance") or {})
                if isinstance(r.get("item_provenance"), dict):
                    prov.update(r.get("item_provenance"))
                pub["provenance"] = prov
                pub["question"] = pub["prompt"]
                items.append(pub)
    return _mcq_pack_public(row, items if include_items else None)


def list_quiz_packs(*, status: Optional[str] = None, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 50), 200))
        off = max(0, int(offset or 0))
    except (TypeError, ValueError):
        lim, off = 50, 0
    where: List[str] = []
    params: List[Any] = []
    if status and str(status).strip():
        where.append("status = %s"); params.append(str(status).strip().lower()[:24])
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with _connect() as conn:
        total = int(conn.execute("SELECT count(*) AS c FROM quiz_packs" + clause, tuple(params)).fetchone()["c"] or 0)
        rows = conn.execute(
            "SELECT * FROM quiz_packs" + clause + " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            tuple(params) + (lim, off),
        ).fetchall()
    return {"packs": [_mcq_pack_public(r) for r in rows], "total": total, "limit": lim, "offset": off}


def get_mcq_batches(pack_id: Any, run_seq: int = 1) -> Dict[int, Dict[str, Any]]:
    _ensure_schema()
    try:
        pid = int(pack_id); rs = int(run_seq or 1)
    except (TypeError, ValueError):
        return {}
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM mcq_job_batches WHERE pack_id = %s AND run_seq = %s ORDER BY batch_index ASC",
            (pid, rs),
        ).fetchall()
    return {int(r["batch_index"]): dict(r) for r in rows}


def append_quiz_pack_items(pack_id: Any, items: List[Dict[str, Any]], *,
                           job_id: Optional[str] = None, batch_index: Optional[int] = None,
                           run_seq: int = 1, max_items: int = 300,
                           meta_patch: Optional[Dict[str, Any]] = None,
                           batch_stats: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Append validated items to a bulk pack and checkpoint the batch atomically."""
    _ensure_schema()
    try:
        pid = int(pack_id); rs = max(1, int(run_seq or 1))
    except (TypeError, ValueError):
        raise ValueError("invalid pack_id")
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    cap = max(1, min(int(max_items or 300), 1000))
    with _connect() as conn:
        with conn.transaction():
            pack = conn.execute("SELECT * FROM quiz_packs WHERE id = %s FOR UPDATE", (pid,)).fetchone()
            if not pack:
                raise ValueError("quiz pack not found")
            if str(pack.get("status") or "") not in ("queued", "generating", "partial"):
                raise ValueError("quiz pack is not accepting items")
            meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
            existing_count = int(conn.execute(
                "SELECT count(*) AS c FROM quiz_pack_items WHERE pack_id = %s", (pid,)
            ).fetchone()["c"] or 0)
            next_ord = int(conn.execute(
                "SELECT COALESCE(MAX(ord), -1) + 1 AS n FROM quiz_pack_items WHERE pack_id = %s", (pid,)
            ).fetchone()["n"] or 0)
            default_topic = str(pack.get("topic") or "General")
            import mcq_uniqueness
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                ("question_bank_uniqueness:" + tenant.current_schema(),),
            )
            uniqueness_cfg = mcq_uniqueness.config_from_env()
            bank_rows = conn.execute(
                "SELECT id, pack_id, prompt, options, answer, provenance, format "
                "FROM question_bank WHERE kind = 'quiz' ORDER BY id"
            ).fetchall()
            uniqueness_dna: List[Dict[str, Any]] = []
            uniqueness_records: List[Dict[str, Any]] = []
            for row in bank_rows:
                prior = dict(row)
                uniqueness_dna.append(mcq_uniqueness.build_dna(prior))
                uniqueness_records.append({
                    "item_id": prior.get("id"), "topic_id": None,
                    "question": str(prior.get("prompt") or ""),
                })
            added = duplicates = repeated = dropped = invalid = uniqueness_rejected = 0
            out_items: List[Dict[str, Any]] = []
            for raw in items:
                if existing_count >= cap:
                    dropped += 1; continue
                item = _normalize_mcq_item(raw, default_topic)
                if item is None:
                    invalid += 1; dropped += 1; continue
                dna = mcq_uniqueness.build_dna(item)
                decision = mcq_uniqueness.evaluate_candidate(
                    dna, uniqueness_dna, config=uniqueness_cfg, existing_records=uniqueness_records,
                )
                if not decision.get("unique"):
                    uniqueness_rejected += 1
                    dropped += 1
                    continue
                item = mcq_uniqueness.annotate_item(item, dna, decision)
                prov = dict(item.get("provenance") or {})
                prov["uniqueness"] = item.get("uniqueness")
                item["provenance"] = prov
                uniqueness_dna.append(dna)
                uniqueness_records.append({"item_id": None, "topic_id": None, "question": item.get("prompt") or ""})
                fp = item["fingerprint"]
                bank_row = conn.execute(
                    "INSERT INTO question_bank (fingerprint, kind, topic, prompt, options, answer, explanation, "
                    "source, pack_id, tags, provenance, format) VALUES (%s, 'quiz', %s, %s, %s, %s, %s, 'mcq_generate', %s, %s, %s, %s) "
                    "ON CONFLICT (fingerprint) DO NOTHING RETURNING *",
                    (fp, item["topic"], item["prompt"], _jsonb(item["options"]), _jsonb(item["answer"]),
                     item["explanation"], pid, _jsonb(["mcq_generate", str(pack.get("exam_profile") or "")]),
                     _jsonb(item["provenance"]), item.get("format") or "single_best"),
                ).fetchone()
                new_bank = bank_row is not None
                if bank_row is None:
                    bank_row = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
                    if bank_row is None:
                        dropped += 1; continue
                    try:
                        conn.execute(
                            "UPDATE question_bank SET pack_id = %s WHERE id = %s AND pack_id IS NULL",
                            (pid, int(bank_row["id"])),
                        )
                    except Exception:
                        pass
                mem = conn.execute(
                    "INSERT INTO quiz_pack_items (pack_id, bank_id, ord, provenance) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (pack_id, bank_id) DO NOTHING RETURNING id",
                    (pid, int(bank_row["id"]), next_ord, _jsonb(item["provenance"])),
                ).fetchone()
                if mem is None:
                    repeated += 1
                    continue
                next_ord += 1
                existing_count += 1
                if new_bank:
                    added += 1
                else:
                    duplicates += 1
                pub = _question_bank_public(bank_row)
                if pub is not None:
                    pub["ord"] = next_ord - 1
                    pub["question"] = pub["prompt"]
                    out_items.append(pub)
            new_meta = dict(meta)
            if isinstance(meta_patch, dict):
                new_meta.update(meta_patch)
            updated = conn.execute(
                "UPDATE quiz_packs SET item_count = %s, meta = %s, updated_at = now() WHERE id = %s RETURNING *",
                (existing_count, _jsonb(new_meta), pid),
            ).fetchone()
            if batch_index is not None:
                try:
                    bi = int(batch_index)
                except (TypeError, ValueError):
                    bi = None
                if bi is not None:
                    stats = batch_stats if isinstance(batch_stats, dict) else {}
                    conn.execute(
                        "INSERT INTO mcq_job_batches (pack_id, run_seq, batch_index, status, saved, duplicates, "
                        "dropped, calls, usage, error_code, updated_at) "
                        "VALUES (%s, %s, %s, 'done', %s, %s, %s, %s, %s, '', now()) "
                        "ON CONFLICT (pack_id, run_seq, batch_index) DO UPDATE SET status = 'done', "
                        "saved = EXCLUDED.saved, duplicates = EXCLUDED.duplicates, dropped = EXCLUDED.dropped, "
                        "calls = mcq_job_batches.calls + EXCLUDED.calls, usage = EXCLUDED.usage, error_code = '', updated_at = now()",
                        (pid, rs, bi, added + duplicates, duplicates, dropped,
                         int(stats.get("calls") or 0), _jsonb(stats.get("usage") or {})),
                    )
    return {"pack": _mcq_pack_public(updated), "added": added, "duplicates": duplicates,
            "repeated": repeated, "invalid": invalid, "dropped": dropped,
            "uniqueness_rejected": uniqueness_rejected, "saved": added + duplicates,
            "total_items": existing_count, "items": out_items}


def mark_mcq_batch_failed(pack_id: Any, run_seq: int, batch_index: int, *,
                          error_code: str = "", calls: int = 0,
                          usage: Optional[Dict[str, Any]] = None) -> None:
    _ensure_schema()
    try:
        pid, rs, bi = int(pack_id), max(1, int(run_seq or 1)), int(batch_index)
    except (TypeError, ValueError):
        return
    with _connect() as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO mcq_job_batches (pack_id, run_seq, batch_index, status, calls, usage, error_code, updated_at) "
                "VALUES (%s, %s, %s, 'failed', %s, %s, %s, now()) "
                "ON CONFLICT (pack_id, run_seq, batch_index) DO UPDATE SET status = 'failed', "
                "calls = mcq_job_batches.calls + EXCLUDED.calls, usage = EXCLUDED.usage, "
                "error_code = EXCLUDED.error_code, updated_at = now()",
                (pid, rs, bi, int(calls or 0), _jsonb(usage or {}), str(error_code or "")[:80]),
            )


def update_mcq_pack_checkpoint(pack_id: Any, *, meta_patch: Optional[Dict[str, Any]] = None,
                               status: Optional[str] = None,
                               job_id: Optional[str] = None,
                               scope: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        pid = int(pack_id)
    except (TypeError, ValueError):
        return None
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM quiz_packs WHERE id = %s FOR UPDATE", (pid,)).fetchone()
            if not row:
                return None
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            new_meta = dict(meta)
            if isinstance(meta_patch, dict):
                new_meta.update(meta_patch)
            st = str(status or row.get("status") or "generating")
            jid = row.get("job_id")
            if job_id is not None:
                jid = str(job_id or "")[:64] or None
            sc = row.get("scope") if isinstance(row.get("scope"), dict) else {}
            if isinstance(scope, dict):
                sc = scope
            updated = conn.execute(
                "UPDATE quiz_packs SET meta = %s, status = %s, job_id = %s, scope = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (_jsonb(new_meta), st, jid, _jsonb(sc), pid),
            ).fetchone()
    return _mcq_pack_public(updated)


def finalize_mcq_pack(pack_id: Any, *, status: str = "ready",
                      meta_patch: Optional[Dict[str, Any]] = None,
                      error: str = "") -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        pid = int(pack_id)
    except (TypeError, ValueError):
        return None
    st = str(status or "ready").strip().lower()
    if st not in ("ready", "partial", "failed", "cancelled"):
        st = "partial"
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM quiz_packs WHERE id = %s FOR UPDATE", (pid,)).fetchone()
            if not row:
                return None
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            new_meta = dict(meta)
            if isinstance(meta_patch, dict):
                new_meta.update(meta_patch)
            if error:
                new_meta["error"] = str(error)[:400]
            count = int(conn.execute(
                "SELECT count(*) AS c FROM quiz_pack_items WHERE pack_id = %s", (pid,)
            ).fetchone()["c"] or 0)
            if st == "ready" and count == 0:
                st = "failed"
            updated = conn.execute(
                "UPDATE quiz_packs SET status = %s, item_count = %s, meta = %s, updated_at = now() WHERE id = %s RETURNING *",
                (st, count, _jsonb(new_meta), pid),
            ).fetchone()
    if st in ("ready", "partial"):
        _seed_quiz_pack_items_best_effort(pid)
    return _mcq_pack_public(updated)


def _seed_quiz_pack_items_best_effort(pack_id: int) -> None:
    try:
        import ledger_db as _ledger_db
        with _connect() as conn:
            _ledger_db.seed_quiz_pack_items_conn(conn, pack_id)
    except Exception as exc:
        print('[ledger] mcq pack seed failed pack=%s: %r' % (pack_id, exc), flush=True)


def list_question_bank(kind: Any = None, topic: Any = None, q: Any = None, limit: int = 100, offset: int = 0,
                       pack_id: Any = None) -> Dict[str, Any]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 100), 200))
        off = max(0, int(offset or 0))
    except (TypeError, ValueError):
        lim, off = 100, 0
    where: List[str] = []
    params: List[Any] = []
    if pack_id not in (None, ""):
        try:
            pid = int(pack_id)
        except (TypeError, ValueError):
            raise ValueError("pack_id must be a positive integer")
        if isinstance(pack_id, bool) or pid <= 0:
            raise ValueError("pack_id must be a positive integer")
        where.append("(question_bank.pack_id = %s OR EXISTS (SELECT 1 FROM quiz_pack_items i "
                     "WHERE i.bank_id = question_bank.id AND i.pack_id = %s))")
        params.extend([pid, pid])
    if kind and str(kind).strip().lower() not in ("", "all"):
        k = str(kind).strip().lower()
        if k not in ("quiz", "flashcard"):
            raise ValueError("kind must be quiz or flashcard")
        where.append("kind = %s"); params.append(k)
    if topic and str(topic).strip():
        where.append("topic = %s"); params.append(str(topic).strip()[:100])
    if q and str(q).strip():
        like = "%" + str(q).strip()[:120].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(prompt ILIKE %s OR explanation ILIKE %s)")
        params.extend([like, like])
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with _connect() as conn:
        _ensure_question_bank_backfill(conn)
        total = conn.execute("SELECT count(*) AS c FROM question_bank" + clause, tuple(params)).fetchone()["c"]
        rows = conn.execute(
            "SELECT * FROM question_bank" + clause + " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            tuple(params) + (lim, off),
        ).fetchall()
    return {"items": [_question_bank_public(r) for r in rows], "total": int(total), "limit": lim, "offset": off}


def delete_question_bank_item(item_id: Any) -> bool:
    _ensure_schema()
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        return False
    if isinstance(item_id, bool) or iid <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            pack_rows = conn.execute("SELECT pack_id FROM quiz_pack_items WHERE bank_id = %s", (iid,)).fetchall()
            pack_ids = [int(r["pack_id"]) for r in pack_rows if r.get("pack_id")]
            row = conn.execute("DELETE FROM question_bank WHERE id = %s RETURNING id", (iid,)).fetchone()
            for pid in pack_ids:
                try:
                    conn.execute(
                        "UPDATE quiz_packs SET item_count = (SELECT count(*) FROM quiz_pack_items WHERE pack_id = %s), "
                        "updated_at = now() WHERE id = %s",
                        (pid, pid),
                    )
                except Exception:
                    pass
    return bool(row)


# ── Opt-in Timed Mock Exam Mode ────────────────────────────────────────────
EXAM_MIN_SEC = 60
EXAM_MAX_SEC = 4 * 3600
EXAM_DEFAULT_SEC = 15 * 60
EXAM_MAX_ITEMS = 50


def _exam_item_public(row: Dict[str, Any], *, include_key: bool = False) -> Dict[str, Any]:
    out = {
        "id": int(row["id"]), "ord": int(row.get("ord") or 0), "topic": row.get("topic") or "General",
        "prompt": row.get("prompt") or "", "options": [str(o) for o in (row.get("options") or [])][:5],
        "response": int(row["response"]) if row.get("response") is not None else None,
        "elapsed_ms": int(row["elapsed_ms"]) if row.get("elapsed_ms") is not None else None,
        "flagged": bool(row.get("flagged")), "answered": row.get("response") is not None,
    }
    if include_key:
        # Per-item correctness is part of the answer key: only reveal it after submission.
        out["is_correct"] = row.get("is_correct")
        out["answer"] = int(row["answer"]) if row.get("answer") is not None else None
        out["explanation"] = row.get("explanation") or ""
    return out


def _exam_public(exam: Optional[Dict[str, Any]], items: Optional[List[Dict[str, Any]]] = None, *, include_key: bool = False,
                 now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    if not exam:
        return None
    when = _utc_now(now)
    deadline = exam.get("deadline_at")
    deadline_iso = _iso(deadline)
    remaining = None
    if deadline is not None:
        try:
            remaining = max(0, int((deadline - when).total_seconds()))
        except Exception:
            remaining = None
    out = {
        "id": int(exam["id"]),
        "session_id": exam.get("session_id"),
        "title": exam.get("title") or "Mock exam",
        "status": exam.get("status") or "active",
        "time_limit_sec": int(exam.get("time_limit_sec") or EXAM_DEFAULT_SEC),
        "shuffle": bool(exam.get("shuffle", True)),
        "started_at": _iso(exam.get("started_at")),
        "deadline_at": deadline_iso,
        "submitted_at": _iso(exam.get("submitted_at")),
        "remaining_sec": remaining if (exam.get("status") or "active") == "active" else 0,
        "score": exam.get("score") if isinstance(exam.get("score"), dict) else None,
        "created_at": _iso(exam.get("created_at")),
    }
    if items is not None:
        out["items"] = [_exam_item_public(it, include_key=include_key) for it in items]
        out["item_count"] = len(items)
    return out


def _exam_finalize_conn(conn, exam: Dict[str, Any], now: datetime, *, timed_out: bool = False) -> Dict[str, Any]:
    items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (int(exam["id"]),)).fetchall()
    total = len(items)
    answered = correct = 0
    by_topic: Dict[str, Dict[str, int]] = {}
    for it in items:
        topic = str(it.get("topic") or "General")
        bucket = by_topic.setdefault(topic, {"total": 0, "answered": 0, "correct": 0})
        bucket["total"] += 1
        resp = it.get("response")
        is_correct = bool(resp is not None and it.get("answer") is not None and int(resp) == int(it["answer"]))
        conn.execute("UPDATE exam_items SET is_correct = %s WHERE id = %s", (is_correct, int(it["id"])))
        if resp is not None:
            answered += 1; bucket["answered"] += 1
            if is_correct:
                correct += 1; bucket["correct"] += 1
            try:
                import ledger_db as _ledger_db
                _ledger_db.record_exam_question_stat_conn(conn, it, is_correct=is_correct, when=now)
            except Exception as _ledger_err:
                print('[ledger] exam stat failed item=%s: %r' % (it.get("id"), _ledger_err), flush=True)
    accuracy = round(correct * 100.0 / total, 1) if total else None
    started = exam.get("started_at") or now
    try:
        duration = max(0, int((now - started).total_seconds()))
    except Exception:
        duration = 0
    score = {
        "correct": correct, "total": total, "answered": answered, "unanswered": total - answered,
        "wrong": answered - correct, "accuracy": accuracy, "by_topic": by_topic,
        "duration_sec": duration, "time_limit_sec": int(exam.get("time_limit_sec") or EXAM_DEFAULT_SEC),
        "timed_out": bool(timed_out),
    }
    updated = conn.execute(
        "UPDATE exam_sessions SET status = 'submitted', submitted_at = %s, score = %s WHERE id = %s RETURNING *",
        (now, _jsonb(score), int(exam["id"])),
    ).fetchone()
    return updated


def create_exam(title: Any = None, *, time_limit_sec: Any = EXAM_DEFAULT_SEC, count: Any = 10,
                 source: str = "bank", topic: Optional[str] = None, session_id: Optional[str] = None,
                 bank_ids: Optional[List[Any]] = None, items: Optional[List[Dict[str, Any]]] = None,
                 shuffle: Any = True, shuffle_seed: Optional[Any] = None,
                 seed: Optional[Any] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Create an active exam snapshotting items; active payloads never include the answer key.

    Candidate questions are ranked by least recent exposure (never answered first, then
    oldest last_attempted_at) and, when shuffle is enabled (default), items and each
    question's options are deterministically shuffled from a stored seed with the answer
    index remapped before insert. Explicit items are snapshotted in caller order.
    """
    import random
    import secrets
    _ensure_schema()
    try:
        tl = int(time_limit_sec if time_limit_sec is not None else EXAM_DEFAULT_SEC)
    except (TypeError, ValueError):
        raise ValueError("time_limit_sec must be an integer")
    if isinstance(time_limit_sec, bool) or tl < EXAM_MIN_SEC or tl > EXAM_MAX_SEC:
        raise ValueError("time_limit_sec must be between %d and %d seconds" % (EXAM_MIN_SEC, EXAM_MAX_SEC))
    try:
        cnt = int(count if count is not None else 10)
    except (TypeError, ValueError):
        raise ValueError("count must be an integer")
    if isinstance(count, bool) or cnt < 1 or cnt > EXAM_MAX_ITEMS:
        raise ValueError("count must be between 1 and %d" % EXAM_MAX_ITEMS)
    if session_id is not None and not isinstance(session_id, str):
        raise ValueError("session_id must be a string or null")
    if bank_ids is not None and not isinstance(bank_ids, list):
        raise ValueError("bank_ids must be a list of integers")
    if items is not None and not isinstance(items, list):
        raise ValueError("items must be a list")
    if topic is not None and not isinstance(topic, str):
        raise ValueError("topic must be a string")
    if not isinstance(source, str):
        raise ValueError("source must be a string")
    if shuffle is None:
        shuffle = True
    if not isinstance(shuffle, bool):
        raise ValueError("shuffle must be a boolean")
    seed_in = shuffle_seed if shuffle_seed is not None else seed
    if seed_in is not None:
        if isinstance(seed_in, bool):
            raise ValueError("shuffle_seed must be an integer")
        try:
            seed_val = int(seed_in)
        except (TypeError, ValueError):
            raise ValueError("shuffle_seed must be an integer")
        if seed_val < 0 or seed_val > 9223372036854775807:
            raise ValueError("shuffle_seed must be between 0 and 9223372036854775807")
    else:
        seed_val = secrets.randbits(62)
    when = _utc_now(now)
    deadline = when + timedelta(seconds=tl)
    chosen: List[Dict[str, Any]] = []
    bank_refs: List[Optional[int]] = []
    _ensure_schema()
    with _connect() as conn:
        _ensure_question_bank_backfill(conn)
        if explicit_items := (items if isinstance(items, list) and items else None):
            for raw in explicit_items[:cnt]:
                if not isinstance(raw, dict):
                    continue
                prompt = str(raw.get("prompt") or raw.get("question") or "").strip()
                options = raw.get("options") if isinstance(raw.get("options"), list) else []
                try:
                    ans = int(raw.get("answer"))
                except (TypeError, ValueError):
                    continue
                if not prompt or len(options) != 4 or ans < 0 or ans > 3:
                    continue
                chosen.append({"topic": str(raw.get("topic") or topic or "General")[:100] or "General",
                               "prompt": prompt[:1000], "options": [str(o)[:500] for o in options],
                               "answer": ans, "explanation": str(raw.get("explanation") or "")[:2000]})
                bank_refs.append(None)
        else:
            src = str(source or "bank").strip().lower()
            fetch_lim = min(EXAM_MAX_ITEMS * 2, max(60, cnt * 4))
            if bank_ids:
                wanted = []
                for x in bank_ids[:cnt]:
                    if isinstance(x, bool):
                        continue
                    try:
                        wanted.append(int(x))
                    except (TypeError, ValueError):
                        continue
                rows = conn.execute(
                    "SELECT * FROM question_bank WHERE id = ANY(%s) AND kind = 'quiz' "
                    "ORDER BY last_attempted_at ASC NULLS FIRST, created_at DESC, id DESC",
                    (wanted,),
                ).fetchall()
            elif src == "review":
                qrows = conn.execute(
                    "SELECT id, topic, prompt, options, answer, explanation FROM review_items WHERE kind = 'quiz' "
                    "AND options IS NOT NULL AND answer IS NOT NULL "
                    "ORDER BY last_reviewed_at ASC NULLS FIRST, id DESC LIMIT %s", (fetch_lim,)
                ).fetchall()
                rows = qrows
            else:
                if topic and str(topic).strip():
                    rows = conn.execute(
                        "SELECT * FROM question_bank WHERE kind = 'quiz' AND topic = %s "
                        "ORDER BY last_attempted_at ASC NULLS FIRST, created_at DESC, id DESC LIMIT %s",
                        (str(topic).strip()[:100], fetch_lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM question_bank WHERE kind = 'quiz' "
                        "ORDER BY last_attempted_at ASC NULLS FIRST, created_at DESC, id DESC LIMIT %s", (fetch_lim,)
                    ).fetchall()
                if not rows and src == "bank":
                    # Gentle fallback: use saved review quizzes so the learner can always try exam mode.
                    rows = conn.execute(
                        "SELECT id, topic, prompt, options, answer, explanation FROM review_items WHERE kind = 'quiz' "
                        "AND options IS NOT NULL AND answer IS NOT NULL "
                        "ORDER BY last_reviewed_at ASC NULLS FIRST, id DESC LIMIT %s", (fetch_lim,)
                    ).fetchall()
            for r in rows:
                if len(chosen) >= cnt:
                    break
                if str(r.get("format") or "single_best") != "single_best":
                    continue
                opts = r.get("options") if isinstance(r.get("options"), list) else []
                try:
                    ans = int(r.get("answer"))
                except (TypeError, ValueError):
                    continue
                if len(opts) != 4 or ans < 0 or ans > 3:
                    continue
                chosen.append({"topic": str(r.get("topic") or topic or "General")[:100] or "General",
                               "prompt": str(r.get("prompt") or "")[:1000], "options": [str(o)[:500] for o in opts],
                               "answer": ans, "explanation": str(r.get("explanation") or "")[:2000]})
                bank_refs.append(int(r["id"]) if "fingerprint" in r else None)
        if not chosen:
            raise ValueError("no quiz questions available for an exam; generate a quiz pack first")
        # Apply deterministic seeded shuffle to candidate pools (never to explicit snapshot items).
        apply_shuffle = bool(shuffle) and not (items if isinstance(items, list) and items else None)
        if apply_shuffle:
            rng = random.Random(seed_val)
            order = list(range(len(chosen)))
            rng.shuffle(order)
            chosen = [chosen[i] for i in order]
            bank_refs = [bank_refs[i] for i in order]
            for item in chosen:
                perm = [0, 1, 2, 3]
                rng.shuffle(perm)
                old_opts = item["options"]
                old_ans = int(item["answer"])
                item["options"] = [old_opts[p] for p in perm]
                item["answer"] = perm.index(old_ans)
        clean_title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(title or "Mock exam"))).strip()[:120] or "Mock exam"
        with conn.transaction():
            exam = conn.execute(
                "INSERT INTO exam_sessions (session_id, title, status, time_limit_sec, shuffle, shuffle_seed, "
                "started_at, deadline_at) VALUES (%s, %s, 'active', %s, %s, %s, %s, %s) RETURNING *",
                (session_id, clean_title, tl, bool(shuffle), seed_val, when, deadline),
            ).fetchone()
            for i, item in enumerate(chosen, 1):
                conn.execute(
                    "INSERT INTO exam_items (exam_id, ord, bank_id, topic, prompt, options, answer, explanation) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (int(exam["id"]), i, bank_refs[i - 1], item["topic"], item["prompt"], _jsonb(item["options"]),
                     item["answer"], item["explanation"]),
                )
            exam_items = conn.execute(
                "SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (int(exam["id"]),)
            ).fetchall()
    return {"exam": _exam_public(exam, exam_items, include_key=False, now=when)}


def get_exam(exam_id: Any, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        eid = int(exam_id)
    except (TypeError, ValueError):
        return None
    if isinstance(exam_id, bool) or eid <= 0:
        return None
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            exam = conn.execute("SELECT * FROM exam_sessions WHERE id = %s FOR UPDATE", (eid,)).fetchone()
            if not exam:
                return None
            if exam.get("status") == "active" and exam.get("deadline_at") is not None and when > exam["deadline_at"]:
                exam = _exam_finalize_conn(conn, exam, when, timed_out=True)
            items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)).fetchall()
    include_key = exam.get("status") != "active"
    return _exam_public(exam, items, include_key=include_key, now=when)


def list_exams(limit: int = 20, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        lim = 20
    when = _utc_now(now)
    _ensure_schema()
    out = []
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM exam_sessions ORDER BY created_at DESC, id DESC LIMIT %s", (lim,)).fetchall()
    for exam in rows:
        if exam.get("status") == "active" and exam.get("deadline_at") is not None and when > exam["deadline_at"]:
            pub = get_exam(int(exam["id"]), now=when)
        else:
            pub = _exam_public(exam, None, include_key=False, now=when)
            if pub is not None:
                cnt = None
        if pub:
            out.append(pub)
    return out


def record_exam_response(exam_id: Any, item_id: Any, response: Any, elapsed_ms: Any = 0,
                         now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Record one exam answer. Server clock enforces the deadline; expired exams auto-submit."""
    _ensure_schema()
    try:
        eid = int(exam_id); iid = int(item_id); resp = int(response)
    except (TypeError, ValueError):
        raise ValueError("exam_id, item_id and response must be integers")
    if any(isinstance(x, bool) for x in (exam_id, item_id, response)):
        raise ValueError("exam_id, item_id and response must be integers")
    if eid <= 0 or iid <= 0 or resp < 0 or resp > 3:
        raise ValueError("response must be 0 to 3")
    ms = _clean_elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            exam = conn.execute("SELECT * FROM exam_sessions WHERE id = %s FOR UPDATE", (eid,)).fetchone()
            if not exam:
                return None
            if exam.get("status") != "active":
                items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)).fetchall()
                return {"recorded": False, "submitted": True, "exam": _exam_public(exam, items, include_key=True, now=when)}
            if exam.get("deadline_at") is not None and when > exam["deadline_at"] + timedelta(seconds=5):
                exam = _exam_finalize_conn(conn, exam, when, timed_out=True)
                items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)).fetchall()
                return {"recorded": False, "expired": True, "submitted": True, "exam": _exam_public(exam, items, include_key=True, now=when)}
            item = conn.execute(
                "SELECT * FROM exam_items WHERE id = %s AND exam_id = %s FOR UPDATE", (iid, eid)
            ).fetchone()
            if not item:
                raise ValueError("exam item not found")
            is_correct = item.get("answer") is not None and int(resp) == int(item["answer"])
            conn.execute(
                "UPDATE exam_items SET response = %s, is_correct = %s, answered_at = %s, elapsed_ms = %s WHERE id = %s",
                (resp, bool(is_correct), when, ms, iid),
            )
            items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)).fetchall()
    return {"recorded": True, "submitted": False, "exam": _exam_public(exam, items, include_key=False, now=when)}


def submit_exam(exam_id: Any, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        eid = int(exam_id)
    except (TypeError, ValueError):
        return None
    if isinstance(exam_id, bool) or eid <= 0:
        return None
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            exam = conn.execute("SELECT * FROM exam_sessions WHERE id = %s FOR UPDATE", (eid,)).fetchone()
            if not exam:
                return None
            if exam.get("status") == "active":
                timed_out = bool(exam.get("deadline_at") is not None and when > exam["deadline_at"])
                exam = _exam_finalize_conn(conn, exam, when, timed_out=timed_out)
            items = conn.execute("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)).fetchall()
    return _exam_public(exam, items, include_key=True, now=when)


# ── Study plan, LMS deadline radar, calendar feed ─────────────────────────
def _plan_item_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "id": int(row["id"]), "title": row.get("title") or "", "topic": row.get("topic") or "",
        "kind": row.get("kind") or "session", "starts_at": _iso(row.get("starts_at")),
        "duration_min": int(row.get("duration_min") or 30),
        "due_date": row["due_date"].isoformat() if isinstance(row.get("due_date"), date) and not isinstance(row.get("due_date"), datetime) else _iso(row.get("due_date")),
        "notes": row.get("notes") or "", "source": row.get("source") or "manual", "done": bool(row.get("done")),
        "created_at": _iso(row.get("created_at")), "updated_at": _iso(row.get("updated_at")),
    }


def _clean_plan_datetime(value: Any, tz: Any = None) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            raise ValueError("starts_at must be an ISO date-time")
    else:
        raise ValueError("starts_at must be an ISO date-time")
    if dt.tzinfo is None:
        if tz is not None:
            dt = dt.replace(tzinfo=tz)
        dt = dt.astimezone(timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _clean_due_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            raise ValueError("due_date must be YYYY-MM-DD")
    raise ValueError("due_date must be YYYY-MM-DD")


def list_plan_items(include_done: bool = True, limit: int = 200) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 200), 500))
    except (TypeError, ValueError):
        lim = 200
    where = "" if include_done else " WHERE done = FALSE"
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM study_plan_items" + where + " ORDER BY done ASC, starts_at ASC NULLS LAST, due_date ASC NULLS LAST, id ASC LIMIT %s",
            (lim,),
        ).fetchall()
    return [_plan_item_public(r) for r in rows]


def add_plan_item(title: Any, *, topic: Any = "", kind: Any = "session", starts_at: Any = None,
                  duration_min: Any = 30, due_date: Any = None, notes: Any = "", source: Any = "manual") -> Dict[str, Any]:
    _ensure_schema()
    if not isinstance(title, str) or not title.strip():
        raise ValueError("plan item title is required")
    clean_title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", title)).strip()[:120]
    try:
        dur = int(duration_min if duration_min is not None else 30)
    except (TypeError, ValueError):
        raise ValueError("duration_min must be an integer")
    if isinstance(duration_min, bool) or dur < 5 or dur > 600:
        raise ValueError("duration_min must be between 5 and 600")
    dt = _clean_plan_datetime(starts_at)
    dd = _clean_due_date(due_date)
    if dt is None and dd is None:
        raise ValueError("starts_at or due_date is required")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO study_plan_items (title, topic, kind, starts_at, duration_min, due_date, notes, source) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (clean_title, re.sub(r"\s+", " ", str(topic or "")).strip()[:80], str(kind or "session").strip().lower()[:24] or "session",
             dt, dur, dd, re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(notes or ""))).strip()[:600], str(source or "manual")[:24]),
        ).fetchone()
    return _plan_item_public(row)


def update_plan_item(item_id: Any, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        pid = int(item_id)
    except (TypeError, ValueError):
        raise ValueError("invalid plan item id")
    if isinstance(item_id, bool) or pid <= 0 or not isinstance(fields, dict):
        raise ValueError("invalid plan update")
    updates: List[str] = []
    params: List[Any] = []
    if "title" in fields:
        if not isinstance(fields["title"], str) or not fields["title"].strip():
            raise ValueError("plan item title is required")
        updates.append("title = %s"); params.append(re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", fields["title"])).strip()[:120])
    if "topic" in fields:
        updates.append("topic = %s"); params.append(re.sub(r"\s+", " ", str(fields["topic"] or "")).strip()[:80])
    if "kind" in fields:
        updates.append("kind = %s"); params.append(str(fields["kind"] or "session").strip().lower()[:24] or "session")
    if "starts_at" in fields:
        updates.append("starts_at = %s"); params.append(_clean_plan_datetime(fields["starts_at"]))
    if "due_date" in fields:
        updates.append("due_date = %s"); params.append(_clean_due_date(fields["due_date"]))
    if "duration_min" in fields:
        try:
            dur = int(fields["duration_min"])
        except (TypeError, ValueError):
            raise ValueError("duration_min must be an integer")
        if isinstance(fields["duration_min"], bool) or dur < 5 or dur > 600:
            raise ValueError("duration_min must be between 5 and 600")
        updates.append("duration_min = %s"); params.append(dur)
    if "notes" in fields:
        updates.append("notes = %s"); params.append(re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(fields["notes"] or ""))).strip()[:600])
    if "done" in fields:
        if not isinstance(fields["done"], bool):
            raise ValueError("done must be a boolean")
        updates.append("done = %s"); params.append(fields["done"])
        updates.append("done_at = CASE WHEN %s THEN COALESCE(done_at, now()) ELSE NULL END")
        params.append(fields["done"])
    if not updates:
        raise ValueError("no plan fields provided")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE study_plan_items SET " + ", ".join(updates) + ", updated_at = now() WHERE id = %s RETURNING *",
            tuple(params) + (pid,),
        ).fetchone()
    return _plan_item_public(row)


def delete_plan_item(item_id: Any) -> bool:
    _ensure_schema()
    try:
        pid = int(item_id)
    except (TypeError, ValueError):
        return False
    if isinstance(item_id, bool) or pid <= 0:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM study_plan_items WHERE id = %s RETURNING id", (pid,)).fetchone()
    return bool(row)


def replace_generated_plan(plan: Dict[str, Any], start_hour: Optional[int] = None) -> List[Dict[str, Any]]:
    """Replace source='plan' rows with items built from study_kit.build_study_plan().

    When start_hour (0-23) is given, each generated block also gets a concrete
    starts_at time on its due date so the ICS calendar shows a timed block at the
    learner's chosen study hour instead of an all-day entry.
    """
    _ensure_schema()
    days = plan.get("days") if isinstance(plan, dict) and isinstance(plan.get("days"), list) else []
    hour = None
    if start_hour is not None and not isinstance(start_hour, bool):
        try:
            h = int(start_hour)
            if 0 <= h <= 23:
                hour = h
        except (TypeError, ValueError):
            hour = None
    plan_tz = _learner_local_tz()
    with _connect() as conn:
        with conn.transaction():
            done_keys = {
                str(r["plan_key"]) for r in conn.execute(
                    "SELECT plan_key FROM study_plan_items WHERE source = 'plan' AND done = TRUE AND plan_key IS NOT NULL"
                ).fetchall()
                if r.get("plan_key")
            }
            conn.execute("DELETE FROM study_plan_items WHERE source = 'plan' AND done = FALSE")
            for day in days[:60]:
                if not isinstance(day, dict):
                    continue
                d_raw = str(day.get("date") or "")
                try:
                    dd = date.fromisoformat(d_raw)
                except ValueError:
                    continue
                for block in day.get("blocks") or []:
                    if not isinstance(block, dict):
                        continue
                    title = str(block.get("title") or "Study session")[:120]
                    notes = str(block.get("detail") or "")[:600]
                    kind = str(block.get("kind") or "session")[:24]
                    topic = str(block.get("topic") or (plan.get("topics") or [""])[0] or "")[:80]
                    plan_key = hashlib.sha1(("%s|%s|%s|%s" % (dd.isoformat(), kind, title, topic)).encode("utf-8")).hexdigest()[:24]
                    if plan_key in done_keys:
                        continue
                    try:
                        dur = max(5, min(600, int(block.get("minutes") or 25)))
                    except (TypeError, ValueError):
                        dur = 25
                    starts = None
                    if hour is not None:
                        starts = _clean_plan_datetime(datetime.combine(dd, dt_time(hour=hour, minute=0)), tz=plan_tz)
                    conn.execute(
                        "INSERT INTO study_plan_items (title, topic, kind, starts_at, duration_min, due_date, notes, source, plan_key) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'plan', %s)",
                        (title, topic, kind, starts, dur, dd, notes, plan_key),
                    )
    return list_plan_items(include_done=True, limit=500)


def _mask_feed_url(url: Any) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        from urllib.parse import urlsplit
        parts = urlsplit(raw)
        host = parts.hostname or ""
        if parts.port:
            host += ":" + str(parts.port)
        path_tail = (parts.path or "").rstrip("/").rsplit("/", 1)[-1]
        tail = ("/…/" + path_tail[-6:]) if path_tail else ""
        return "%s://%s%s" % (parts.scheme or "https", host, tail)
    except Exception:
        return "calendar feed"


def _lms_feed_public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row["id"]), "name": row.get("name") or "", "url_masked": _mask_feed_url(row.get("url")),
        "enabled": bool(row.get("enabled")), "etag": row.get("etag"), "last_fetched_at": _iso(row.get("last_fetched_at")),
        "last_status": row.get("last_status") or "", "event_count": int(row.get("event_count") or 0),
        "created_at": _iso(row.get("created_at")),
    }


def list_lms_feeds() -> List[Dict[str, Any]]:
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT f.*, (SELECT count(*) FROM lms_events e WHERE e.feed_id = f.id) AS event_count "
            "FROM lms_feeds f ORDER BY f.created_at DESC, f.id DESC"
        ).fetchall()
    return [_lms_feed_public(r) for r in rows]


def get_lms_feed_raw(feed_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        fid = int(feed_id)
    except (TypeError, ValueError):
        return None
    if isinstance(feed_id, bool) or fid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM lms_feeds WHERE id = %s", (fid,)).fetchone()
    return dict(row) if row else None


def add_lms_feed(name: Any, url: Any) -> Dict[str, Any]:
    _ensure_schema()
    clean_name = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(name or ""))).strip()[:80]
    if not clean_name:
        raise ValueError("feed name is required")
    raw_url = str(url or "").strip()
    if not re.match(r"^https?://[^\s]+$", raw_url, re.I) or len(raw_url) > 2000:
        raise ValueError("feed URL must start with http:// or https://")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO lms_feeds (name, url) VALUES (%s, %s) RETURNING *", (clean_name, raw_url)
        ).fetchone()
        row = dict(row); row["event_count"] = 0
        try:
            import central_scheduler
            central_scheduler.upsert_schedule(conn, "lms_feed", str(int(row["id"])), delay_sec=0.0)
        except Exception:
            pass
    return _lms_feed_public(row)


def delete_lms_feed(feed_id: Any) -> bool:
    _ensure_schema()
    try:
        fid = int(feed_id)
    except (TypeError, ValueError):
        return False
    if isinstance(feed_id, bool) or fid <= 0:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM lms_feeds WHERE id = %s RETURNING id", (fid,)).fetchone()
        if row:
            try:
                import central_scheduler
                central_scheduler.delete_schedule(conn, "lms_feed", str(fid))
            except Exception:
                pass
    return bool(row)


def refresh_lms_feed(feed_id: Any, events: Optional[List[Dict[str, Any]]] = None, *, etag: Optional[str] = None,
                     status: str = "ok", now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Replace one feed's parsed events (events=None keeps existing rows) and update fetch metadata."""
    _ensure_schema()
    try:
        fid = int(feed_id)
    except (TypeError, ValueError):
        return None
    if isinstance(feed_id, bool) or fid <= 0:
        return None
    when = _utc_now(now)
    keep_existing = events is None
    clean_events: List[Dict[str, Any]] = []
    for ev in ([] if keep_existing else (events or []))[:500]:
        if not isinstance(ev, dict):
            continue
        uid = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("uid") or ev.get("id") or ""))).strip()[:200]
        title = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("summary") or ev.get("title") or ""))).strip()[:300]
        if not title:
            continue
        if not uid:
            uid = hashlib.sha1((title + "|" + str(ev.get("start") or "")).encode("utf-8")).hexdigest()[:24]
        def _parse_iso_like(raw: Any) -> Optional[datetime]:
            s = str(raw or "").strip()
            if not s:
                return None
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                try:
                    dt = datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
                except ValueError:
                    return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        starts = _parse_iso_like(ev.get("start"))
        ends = _parse_iso_like(ev.get("end"))
        all_day = bool(ev.get("all_day")) or (starts is not None and len(str(ev.get("start") or "").strip()) <= 8)
        clean_events.append({
            "uid": uid, "title": title, "starts_at": starts, "ends_at": ends, "all_day": all_day,
            "description": re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("description") or ""))).strip()[:1200],
            "location": re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("location") or ""))).strip()[:200],
        })
    with _connect() as conn:
        with conn.transaction():
            feed = conn.execute("SELECT * FROM lms_feeds WHERE id = %s FOR UPDATE", (fid,)).fetchone()
            if not feed:
                return None
            if keep_existing:
                pass
            elif clean_events:
                conn.execute("DELETE FROM lms_events WHERE feed_id = %s AND uid <> ALL(%s)", (fid, [e["uid"] for e in clean_events]))
                for ev in clean_events:
                    exists = conn.execute("SELECT id FROM lms_events WHERE feed_id = %s AND uid = %s", (fid, ev["uid"])).fetchone()
                    if exists:
                        conn.execute(
                            "UPDATE lms_events SET title = %s, starts_at = %s, ends_at = %s, all_day = %s, description = %s, "
                            "location = %s, fetched_at = %s WHERE id = %s",
                            (ev["title"], ev["starts_at"], ev["ends_at"], ev["all_day"], ev["description"], ev["location"], when, exists["id"]),
                        )
                    else:
                        conn.execute(
                            "INSERT INTO lms_events (feed_id, uid, title, starts_at, ends_at, all_day, description, location, fetched_at) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (fid, ev["uid"], ev["title"], ev["starts_at"], ev["ends_at"], ev["all_day"], ev["description"], ev["location"], when),
                        )
            else:
                conn.execute("DELETE FROM lms_events WHERE feed_id = %s", (fid,))
            updated = conn.execute(
                "UPDATE lms_feeds SET etag = COALESCE(%s, etag), last_fetched_at = %s, last_status = %s WHERE id = %s "
                "RETURNING *, (SELECT count(*) FROM lms_events e WHERE e.feed_id = lms_feeds.id) AS event_count",
                (etag, when, str(status or "ok")[:120], fid),
            ).fetchone()
    return _lms_feed_public(updated)


def list_lms_events(feed_id: Optional[int] = None, limit: int = 200) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 200), 500))
    except (TypeError, ValueError):
        lim = 200
    with _connect() as conn:
        if feed_id is not None:
            rows = conn.execute(
                "SELECT e.*, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id "
                "WHERE e.feed_id = %s ORDER BY e.starts_at ASC NULLS LAST, e.id ASC LIMIT %s", (int(feed_id), lim)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT e.*, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id "
                "ORDER BY e.starts_at ASC NULLS LAST, e.id ASC LIMIT %s", (lim,)
            ).fetchall()
    return [{
        "id": int(r["id"]), "feed_id": int(r["feed_id"]), "feed_name": r.get("feed_name") or "",
        "uid": r.get("uid") or "", "title": r.get("title") or "", "starts_at": _iso(r.get("starts_at")),
        "ends_at": _iso(r.get("ends_at")), "all_day": bool(r.get("all_day")),
        "description": r.get("description") or "", "location": r.get("location") or "",
    } for r in rows]


def get_calendar_token(create: bool = True) -> Optional[str]:
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT token FROM calendar_feed WHERE id = 1").fetchone()
        if row:
            return str(row["token"])
        if not create:
            return None
        import secrets
        token = secrets.token_hex(16)
        conn.execute("INSERT INTO calendar_feed (id, token) VALUES (1, %s) ON CONFLICT (id) DO NOTHING", (token,))
        row = conn.execute("SELECT token FROM calendar_feed WHERE id = 1").fetchone()
    return str(row["token"]) if row else None


def resolve_calendar_schema(token: Any) -> Optional[str]:
    """Find the tenant schema whose calendar token matches (for unauthenticated ICS feeds).

    Queries existing calendar_feed tables directly instead of running schema migrations, so
    an arbitrary/invalid token cannot create tables across every tenant schema.
    """
    if not isinstance(token, str) or not token.strip():
        return None
    candidate = token.strip()
    import hmac
    for schema in list_user_schemas():
        try:
            with _raw_connect(schema) as conn:
                has_table = conn.execute("SELECT to_regclass('calendar_feed') AS t").fetchone()
                if not has_table or not has_table.get("t"):
                    continue
                row = conn.execute("SELECT token FROM calendar_feed WHERE id = 1").fetchone()
            if row and hmac.compare_digest(str(row["token"]), candidate):
                return schema
        except Exception:
            continue
    return None


def verify_calendar_token(token: Any) -> bool:
    if not isinstance(token, str) or not token.strip():
        return False
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT token FROM calendar_feed WHERE id = 1").fetchone()
    if not row:
        return False
    import hmac
    return hmac.compare_digest(str(row["token"]), token.strip())


def calendar_events(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Build calendar event dicts from plan items, exams and LMS deadlines."""
    _ensure_schema()
    when = _utc_now(now)
    events: List[Dict[str, Any]] = []
    with _connect() as conn:
        plan_rows = conn.execute(
            "SELECT * FROM study_plan_items WHERE done = FALSE ORDER BY starts_at ASC NULLS LAST, due_date ASC NULLS LAST, id ASC LIMIT 500"
        ).fetchall()
        exam_rows = conn.execute(
            "SELECT id, title, status, deadline_at, time_limit_sec FROM exam_sessions WHERE status = 'active' ORDER BY deadline_at ASC LIMIT 100"
        ).fetchall()
        lms_rows = conn.execute(
            "SELECT e.*, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id WHERE f.enabled = TRUE "
            "ORDER BY e.starts_at ASC NULLS LAST, e.id ASC LIMIT 500"
        ).fetchall()
        settings_row = conn.execute(
            "SELECT digest_hour, digest_minute FROM app_settings WHERE id = 1"
        ).fetchone()
    for r in plan_rows:
        starts = r.get("starts_at")
        due = r.get("due_date")
        if starts is not None:
            start_val = starts
            end_val = starts + timedelta(minutes=int(r.get("duration_min") or 30))
            all_day = False
        elif due is not None:
            start_val = due
            end_val = due + timedelta(days=1)
            all_day = True
        else:
            continue
        desc = str(r.get("notes") or "")
        if r.get("topic"):
            desc = (("Topic: " + str(r["topic"]) + ". ") + desc).strip()
        events.append({
            "uid": "plan-%d@zivo.local" % int(r["id"]), "summary": r.get("title") or "Study session",
            "description": desc[:900], "start": start_val, "end": end_val, "all_day": all_day,
            "categories": "STUDY", "alarm_minutes": 10,
        })
    for r in exam_rows:
        deadline = r.get("deadline_at")
        if deadline is None:
            continue
        if deadline < when - timedelta(days=30):
            continue
        events.append({
            "uid": "exam-%d@zivo.local" % int(r["id"]), "summary": "Mock exam: " + str(r.get("title") or "Exam"),
            "description": "Deadline to submit your timed mock exam in Zivo.", "start": deadline,
            "end": deadline + timedelta(minutes=15), "all_day": False, "categories": "EXAM", "alarm_minutes": 15,
        })
    for r in lms_rows:
        starts = r.get("starts_at")
        ends = r.get("ends_at")
        if starts is None:
            continue
        if starts < when - timedelta(days=90):
            continue
        feed_name = str(r.get("feed_name") or "LMS")
        desc = str(r.get("description") or "")
        if r.get("location"):
            desc = (desc + " Location: " + str(r["location"])).strip()
        events.append({
            "uid": "lms-%d-%s@zivo.local" % (int(r["feed_id"]), hashlib.sha1(str(r.get("uid") or r["id"]).encode("utf-8")).hexdigest()[:12]),
            "summary": feed_name + ": " + str(r.get("title") or "Deadline"),
            "description": desc[:900], "start": starts,
            "end": ends if ends is not None else (starts + timedelta(hours=1)),
            "all_day": bool(r.get("all_day")), "categories": "DEADLINE", "alarm_minutes": 30,
        })
    # Recurring daily check-in reminder at the saved digest hour/minute (floating local time).
    try:
        h_raw = (settings_row or {}).get("digest_hour", 8)
        m_raw = (settings_row or {}).get("digest_minute", 30)
        hour = max(0, min(23, int(h_raw if h_raw is not None else 8)))
        minute = max(0, min(59, int(m_raw if m_raw is not None else 30)))
        local_now = _utc_now().astimezone(_learner_local_tz())
        local_start = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        events.append({
            "uid": "digest@zivo.local", "summary": "Zivo daily check-in",
            "description": "Open Zivo for today's plan, due reviews and quick check.",
            "start": local_start, "end": local_start + timedelta(minutes=10), "all_day": False,
            "categories": "STUDY", "alarm_minutes": 0, "rrule": "FREQ=DAILY",
        })
    except Exception:
        pass
    events.sort(key=lambda e: e["start"].isoformat() if isinstance(e.get("start"), (datetime, date)) else str(e.get("start") or ""))
    return events


# ═══════════════════════════════════════════════════════════════════════════
# Backup / restore, export, privacy, retention, digest and progress reports
# ═══════════════════════════════════════════════════════════════════════════

# Ordered so every referenced parent table is restored before the rows that point at it
# (goal_spaces before chat_sessions, documents before session_documents, quiz_packs before
# question_bank, question_bank before exam_items, lms_feeds before lms_events).
_EXPORT_TABLES = (
    "learner_profile", "learner_memories", "goal_spaces",
    "document_collections", "goal_space_collections", "documents", "document_structures",
    "quiz_packs",
    "prep_sessions", "prep_session_items", "prep_item_history", "prep_reports",
    "chat_sessions", "messages", "saved_selections", "safety_reports", "doc_citations",
    "review_items", "review_attempts", "review_sync_state",
    "writing_reviews", "reading_attempts", "client_ops",
    "audio_lessons", "language_drill_attempts",
    "audiobooks", "audiobook_chapters",
    "session_documents", "question_bank", "quiz_pack_items", "mcq_job_batches",
    "exam_sessions", "exam_items", "study_plan_items", "focus_sessions",
    "lms_feeds", "lms_events", "calendar_feed", "app_settings",
    "daily_tasks", "daily_state", "vocabulary_entries", "webhook_endpoints",
    "webhook_deliveries", "event_marks", "busy_blocks",
    "dictation_vocab", "session_recaps", "weekly_reviews", "share_links", "report_shares",
    "notes_sheets", "diagrams",
    "mnemonic_sets", "mnemonic_pegs", "mnemonic_stories",
    "review_challenges", "attempt_annotations", "understanding_proofs",
)
_EXPORT_PRUNE_TABLES = _EXPORT_TABLES
_SERIAL_TABLES = (
    "messages", "saved_selections", "review_items", "review_attempts", "writing_reviews", "learner_memories",
    "goal_spaces", "document_collections", "quiz_packs", "question_bank", "quiz_pack_items", "exam_sessions",
    "exam_items", "study_plan_items", "focus_sessions", "prep_session_items", "prep_reports",
    "lms_feeds", "lms_events",
    "vocabulary_entries", "webhook_endpoints", "dictation_vocab", "session_recaps", "weekly_reviews", "notes_sheets", "diagrams",
    "safety_reports", "doc_citations", "reading_attempts", "audio_lessons", "language_drill_attempts",
    "audiobooks", "audiobook_chapters",
    "mnemonic_sets", "mnemonic_stories",
    "review_challenges", "attempt_annotations", "understanding_proofs",
    "webhook_deliveries", "busy_blocks", "share_links", "report_shares",
)
_RETENTION_CHOICES = (0, 30, 90, 180, 365)
_RETENTION_LOCK = threading.Lock()
_RETENTION_LAST: Dict[str, float] = {}


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def export_all(session_id: Optional[str] = None) -> Dict[str, Any]:
    """Consistent logical export of Zivo's database tables (for backups and Privacy Hub export)."""
    _ensure_schema()
    sid = str(session_id or "").strip() or None
    with _connect() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            meta_row = conn.execute(
                "SELECT current_database() AS db, version() AS version"
            ).fetchone()
            tables: Dict[str, List[Dict[str, Any]]] = {}
            core = {"chat_sessions", "messages", "saved_selections", "safety_reports", "doc_citations", "review_items", "review_attempts", "session_documents"}
            for table in _EXPORT_TABLES:
                if sid and table not in core:
                    continue
                if sid and table == "chat_sessions":
                    rows = conn.execute("SELECT * FROM chat_sessions WHERE id = %s", (sid,)).fetchall()
                elif sid and table == "messages":
                    rows = conn.execute("SELECT * FROM messages WHERE session_id = %s ORDER BY id ASC", (sid,)).fetchall()
                elif sid and table == "saved_selections":
                    rows = conn.execute("SELECT * FROM saved_selections WHERE session_id = %s ORDER BY id ASC", (sid,)).fetchall()
                elif sid and table == "safety_reports":
                    rows = conn.execute("SELECT * FROM safety_reports WHERE session_id = %s ORDER BY id ASC", (sid,)).fetchall()
                elif sid and table == "doc_citations":
                    rows = conn.execute("SELECT * FROM doc_citations WHERE session_id = %s ORDER BY id ASC", (sid,)).fetchall()
                elif sid and table == "review_items":
                    rows = conn.execute(
                        "SELECT * FROM review_items WHERE source_session_id = %s ORDER BY id ASC", (sid,)
                    ).fetchall()
                elif sid and table == "review_attempts":
                    rows = conn.execute(
                        "SELECT * FROM review_attempts WHERE item_id IN (SELECT id FROM review_items WHERE source_session_id = %s) ORDER BY id ASC",
                        (sid,),
                    ).fetchall()
                elif sid and table == "session_documents":
                    rows = conn.execute("SELECT * FROM session_documents WHERE session_id = %s", (sid,)).fetchall()
                elif sid and table == "session_recaps":
                    rows = conn.execute("SELECT * FROM session_recaps WHERE session_id = %s ORDER BY id ASC", (sid,)).fetchall()
                elif sid and table == "vocabulary_entries":
                    rows = conn.execute(
                        "SELECT * FROM vocabulary_entries WHERE source_session_id = %s ORDER BY id ASC", (sid,)
                    ).fetchall()
                elif table == "session_documents":
                    rows = conn.execute("SELECT * FROM session_documents ORDER BY session_id ASC, document_id ASC").fetchall()
                elif table == "daily_tasks":
                    rows = conn.execute("SELECT * FROM daily_tasks ORDER BY day ASC, task_key ASC").fetchall()
                elif table == "daily_state":
                    rows = conn.execute("SELECT * FROM daily_state ORDER BY day ASC").fetchall()
                elif table in ("schema_state", "learner_profile"):
                    rows = conn.execute('SELECT * FROM "%s" ORDER BY id ASC' % table).fetchall()
                else:
                    cols = _table_columns(conn, table)
                    if "id" in cols:
                        rows = conn.execute('SELECT * FROM "%s" ORDER BY id ASC' % table).fetchall()
                    else:
                        rows = conn.execute('SELECT * FROM "%s"' % table).fetchall()
                tables[table] = [_json_safe(dict(r)) for r in rows]
    return {
        "meta": {
            "app": "zivo", "schema_version": SCHEMA_VERSION,
            "exported_at": _iso(_utc_now()),
            "database": meta_row.get("db") if meta_row else "",
            "server": " ".join(str(meta_row.get("version") or "").split(" ")[:2]) if meta_row else "",
            "session_id": sid or "",
        },
        "tables": tables,
    }


def backup_dir() -> Path:
    from pathlib import Path as _Path
    raw = (os.environ.get("ZIVO_BACKUP_DIR") or "").strip()
    base = _Path(os.path.expanduser(raw)).resolve() if raw else (_Path(__file__).resolve().parent / "backups")
    schema = tenant.current_schema()
    if schema != "public":
        base = base / schema
    return base


def _own_pi_session_files(sessions_dir: Path) -> List[Path]:
    """Pi session JSONL files belonging to the current tenant schema only."""
    schema = tenant.current_schema()
    try:
        if not sessions_dir.is_dir():
            return []
        if schema == "public":
            return sorted(p for p in sessions_dir.glob("*.jsonl")
                          if tenant.is_public_pi_filename(p.name))
        prefix = tenant.pi_session_prefix(schema)
        return sorted(sessions_dir.glob("*_" + prefix + "*.jsonl"))
    except Exception:
        return []


def _pi_sessions_for_backup() -> Dict[str, bytes]:
    files: Dict[str, bytes] = {}
    try:
        import tutor_harness as _th
        sessions_dir = _th.TUTOR_SESSIONS
        if sessions_dir.is_dir():
            for fp in _own_pi_session_files(sessions_dir):
                try:
                    if fp.is_file() and fp.stat().st_size <= 50 * 1024 * 1024:
                        files["pi_sessions/" + fp.name] = fp.read_bytes()
                except OSError:
                    continue
    except Exception:
        pass
    return files


def write_backup(path: Any = None, *, out_dir: Any = None) -> Dict[str, Any]:
    """Write a verified compressed backup archive and return its manifest summary."""
    import backup_kit
    _ensure_schema()
    target = None
    if path:
        from pathlib import Path as _Path
        target = _Path(os.path.expanduser(str(path))).resolve()
    else:
        base = backup_dir()
        if out_dir:
            from pathlib import Path as _Path
            base = _Path(os.path.expanduser(str(out_dir))).resolve()
        base.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(base, 0o700)
        except OSError:
            pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = base / ("zivo-backup-%s.zivo.tar.gz" % stamp)
        n = 2
        while target.exists():
            target = base / ("zivo-backup-%s-%d.zivo.tar.gz" % (stamp, n)); n += 1
    export = export_all()
    extra = _pi_sessions_for_backup()
    manifest = backup_kit.write_archive(target, export, extra, schema_version=SCHEMA_VERSION)
    verified = backup_kit.verify_archive(target)
    if not path and not out_dir:
        try:
            import object_store
            if object_store.s3_enabled():
                sc = tenant.current_schema()
                object_store.put_file(f"backups/{sc}/{target.name}", target, content_type="application/gzip")
        except Exception:
            pass
    return {
        "name": target.name, "path": str(target), "created_at": manifest.get("created_at"),
        "archive_bytes": int(verified.get("archive_bytes") or target.stat().st_size),
        "counts": manifest.get("counts") or {}, "schema_version": SCHEMA_VERSION,
        "files": len(manifest.get("files") or {}), "verified": bool(verified.get("ok")),
    }


def verify_backup(path: Any) -> Dict[str, Any]:
    import backup_kit
    return backup_kit.verify_archive(path)


def list_backups(out_dir: Any = None) -> List[Dict[str, Any]]:
    import backup_kit
    from pathlib import Path as _Path
    base = _Path(os.path.expanduser(str(out_dir))).resolve() if out_dir else backup_dir()
    out: List[Dict[str, Any]] = []
    seen_names = set()
    if base.is_dir():
        for fp in sorted(base.glob("*.zivo.*"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not fp.is_file():
                continue
            seen_names.add(fp.name)
            item = {"name": fp.name, "path": str(fp), "archive_bytes": fp.stat().st_size,
                    "modified_at": datetime.fromtimestamp(fp.stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat(),
                    "verified": False}
            try:
                summary = backup_kit.archive_summary(fp)
                item.update({"verified": True, "created_at": summary.get("created_at"),
                             "counts": summary.get("counts") or {}, "schema_version": summary.get("schema_version")})
            except Exception as exc:
                item["error"] = str(exc)[:160]
            out.append(item)
    if not out_dir:
        try:
            import object_store
            if object_store.s3_enabled():
                sc = tenant.current_schema()
                prefix = f"backups/{sc}/"
                for key in sorted(object_store.list_keys(prefix), reverse=True):
                    name = key.rsplit("/", 1)[-1]
                    if not name or name in seen_names or ".zivo." not in name:
                        continue
                    seen_names.add(name)
                    out.append({"name": name, "path": f"s3://{object_store.bucket_name()}/{key}",
                                "object_key": key, "archive_bytes": 0, "verified": True, "remote": True})
        except Exception:
            pass
    return out


def _table_columns(conn, table: str) -> Dict[str, Dict[str, str]]:
    rows = conn.execute(
        "SELECT column_name, data_type, udt_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
        (table,),
    ).fetchall()
    return {r["column_name"]: {"data_type": r["data_type"], "udt_name": r["udt_name"]} for r in rows}


def _coerce_restore_value(value: Any, col: Dict[str, str]) -> Any:
    if value is None:
        return None
    dt = col.get("data_type") or ""
    udt = col.get("udt_name") or ""
    if udt in ("jsonb", "json") or dt in ("jsonb", "json"):
        return _jsonb(value)
    if dt == "timestamp with time zone":
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed
            except ValueError:
                return value
        return value
    if dt == "date":
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return value
        return value
    if dt in ("smallint", "integer", "bigint"):
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if dt in ("double precision", "real", "numeric"):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if dt == "boolean":
        return bool(value)
    return value


def _insert_rows(conn, table: str, rows: List[Dict[str, Any]], cols: Dict[str, Dict[str, str]]) -> int:
    if not rows:
        return 0
    valid_cols = list(cols.keys())
    inserted = 0
    # Group rows by their subset of known columns (usually identical).
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        keys = [k for k in raw.keys() if k in cols]
        if not keys:
            continue
        vals = [_coerce_restore_value(raw[k], cols[k]) for k in keys]
        placeholders = ", ".join(["%s"] * len(keys))
        col_sql = ", ".join('"%s"' % k for k in keys)
        conn.execute('INSERT INTO "%s" (%s) VALUES (%s)' % (table, col_sql, placeholders), tuple(vals))
        inserted += 1
    return inserted


def _merge_restore_tables(conn, tables: Dict[str, Any]) -> Dict[str, int]:
    """Merge backup rows into the current database with id remapping and FK-safe order.

    Existing rows always win: chats already present are kept untouched, profiles/settings
    stay as they are, and notes/packs/plan items are matched on natural keys so merging the
    same backup twice stays idempotent.
    """
    counts: Dict[str, int] = {}

    def rows(table: str) -> List[Dict[str, Any]]:
        raw = tables.get(table)
        return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []

    def bump(table: str, n: int = 1) -> None:
        if n:
            counts[table] = counts.get(table, 0) + int(n)

    def ins(table: str, vals: Dict[str, Any], *, returning: str = "", conflict: str = ""):
        cols = _table_columns(conn, table)
        keys = [k for k in vals.keys() if k in cols]
        if not keys:
            return None
        sql = 'INSERT INTO "%s" (%s) VALUES (%s)%s' % (
            table, ", ".join('"%s"' % k for k in keys), ", ".join(["%s"] * len(keys)), conflict)
        if returning:
            sql += " RETURNING " + returning
        cur = conn.execute(sql, tuple(_coerce_restore_value(vals[k], cols[k]) for k in keys))
        return cur.fetchone() if returning else cur

    # Single-row tables: profile, memory, goal spaces, collections, documents, packs.
    for row in rows("learner_profile"):
        rid = row.get("id", 1)
        if conn.execute("SELECT id FROM learner_profile WHERE id = %s", (rid,)).fetchone():
            continue
        if ins("learner_profile", dict(row), returning="id", conflict=" ON CONFLICT (id) DO NOTHING"):
            bump("learner_profile")

    for row in rows("learner_memories"):
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        found = conn.execute(
            "SELECT id FROM learner_memories WHERE lower(btrim(text)) = lower(%s) LIMIT 1", (text,)
        ).fetchone()
        if found:
            continue
        ins("learner_memories", {k: v for k, v in row.items() if k != "id"})
        bump("learner_memories")

    goal_map: Dict[Any, Any] = {}
    for row in rows("goal_spaces"):
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        found = conn.execute(
            "SELECT id FROM goal_spaces WHERE lower(name) = lower(%s) ORDER BY id LIMIT 1", (name,)
        ).fetchone()
        if found:
            goal_map[row.get("id")] = found["id"]
            continue
        got = ins("goal_spaces", {k: v for k, v in row.items() if k != "id"}, returning="id")
        if got:
            goal_map[row.get("id")] = got["id"]
            bump("goal_spaces")

    col_map: Dict[Any, Any] = {}
    for row in rows("document_collections"):
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        found = conn.execute(
            "SELECT id FROM document_collections WHERE lower(name) = lower(%s) ORDER BY id LIMIT 1", (name,)
        ).fetchone()
        if found:
            col_map[row.get("id")] = found["id"]
            continue
        got = ins("document_collections", {k: v for k, v in row.items() if k != "id"}, returning="id")
        if got:
            col_map[row.get("id")] = got["id"]
            bump("document_collections")

    doc_map: Dict[Any, Any] = {}
    for row in rows("documents"):
        sha = str(row.get("sha256") or "").strip()
        did = row.get("id")
        if not sha or not did:
            continue
        found = conn.execute(
            "SELECT id FROM documents WHERE sha256 = %s OR id = %s ORDER BY (sha256 = %s) DESC LIMIT 1",
            (sha, did, sha),
        ).fetchone()
        if found:
            doc_map[did] = found["id"]
            continue
        vals = {k: v for k, v in row.items() if k != "id"}
        vals["id"] = did
        if vals.get("collection_id") is not None:
            vals["collection_id"] = col_map.get(vals.get("collection_id"))
        got = ins("documents", vals, returning="id", conflict=" ON CONFLICT DO NOTHING")
        if got:
            doc_map[did] = got["id"]
            bump("documents")

    pack_map: Dict[Any, Any] = {}
    for row in rows("quiz_packs"):
        oid = row.get("id")
        title = str(row.get("title") or "Quiz pack").strip()
        topic = str(row.get("topic") or "General").strip()
        found = None
        rk = str(row.get("request_key") or "").strip()
        if rk:
            found = conn.execute("SELECT id FROM quiz_packs WHERE request_key = %s ORDER BY id LIMIT 1", (rk,)).fetchone()
        if not found:
            found = conn.execute(
                "SELECT id FROM quiz_packs WHERE lower(title) = lower(%s) AND lower(topic) = lower(%s) ORDER BY id LIMIT 1",
                (title, topic),
            ).fetchone()
        if found:
            if oid is not None:
                pack_map[oid] = found["id"]
            continue
        if oid is not None and conn.execute("SELECT id FROM quiz_packs WHERE id = %s", (oid,)).fetchone():
            pack_map[oid] = oid
            continue
        vals_pack = {k: v for k, v in row.items() if k != "id"}
        vals_pack["job_id"] = None
        got = None
        try:
            with conn.transaction():
                got = ins("quiz_packs", vals_pack, returning="id")
        except Exception:
            vals_pack.pop("request_key", None)
            try:
                with conn.transaction():
                    got = ins("quiz_packs", vals_pack, returning="id")
            except Exception:
                got = None
        if got:
            if oid is not None:
                pack_map[oid] = got["id"]
            bump("quiz_packs")

    for row in rows("writing_reviews"):
        if not str(row.get("fingerprint") or ""):
            continue
        got = ins("writing_reviews", {k: v for k, v in row.items() if k != "id"}, returning="id",
                  conflict=" ON CONFLICT (fingerprint) DO NOTHING")
        if got:
            bump("writing_reviews")

    # Chats: copy sessions that are missing, remapping child rows and references.
    session_map: Dict[Any, Any] = {}
    global_msg_map: Dict[Any, Any] = {}
    new_session_ids = set()
    sess_rows = [r for r in rows("chat_sessions") if r.get("id")]
    sess_rows.sort(key=lambda r: (1 if r.get("parent_session_id") else 0, str(r.get("id"))))
    for row in sess_rows:
        sid = str(row["id"])
        if conn.execute("SELECT id FROM chat_sessions WHERE id = %s", (sid,)).fetchone():
            session_map[sid] = sid
            continue
        vals = dict(row)
        old_goal = row.get("goal_space_id")
        vals["goal_space_id"] = goal_map.get(old_goal) if old_goal is not None else None
        old_parent = row.get("parent_session_id")
        if old_parent:
            mapped_parent = session_map.get(old_parent)
            if mapped_parent:
                vals["parent_session_id"] = mapped_parent
            elif not conn.execute("SELECT id FROM chat_sessions WHERE id = %s", (str(old_parent),)).fetchone():
                vals["parent_session_id"] = None
        got = ins("chat_sessions", vals, returning="id")
        if not got:
            session_map[sid] = sid
            continue
        session_map[sid] = sid
        new_session_ids.add(sid)
        bump("chat_sessions")

        msg_map: Dict[Any, Any] = {}
        mcols = _table_columns(conn, "messages")
        for m in rows("messages"):
            if str(m.get("session_id") or "") != sid:
                continue
            vals_m = {k: v for k, v in m.items() if k != "id" and k in mcols}
            vals_m["session_id"] = sid
            got_m = ins("messages", vals_m, returning="id")
            if got_m and m.get("id") is not None:
                msg_map[m.get("id")] = got_m["id"]
                global_msg_map[m.get("id")] = got_m["id"]
                bump("messages")

        item_map: Dict[Any, Any] = {}
        for it in rows("review_items"):
            if str(it.get("source_session_id") or "") != sid:
                continue
            if str(it.get("item_key") or "").startswith("v:"):
                continue  # vocabulary-linked cards are remapped with their vocabulary entry below
            old_msg = it.get("source_message_id")
            if old_msg not in msg_map:
                continue
            new_mid = msg_map[old_msg]
            vals_i = {k: v for k, v in it.items() if k != "id"}
            vals_i["source_session_id"] = sid
            vals_i["source_message_id"] = new_mid
            kind = str(it.get("kind") or "")
            if kind == "quiz":
                vals_i["item_key"] = "q:%d" % new_mid
            elif kind == "flashcard":
                vals_i["item_key"] = "f:%d:%s:%s" % (new_mid, it.get("block_index") or 0, it.get("card_index") or 0)
            got_i = ins("review_items", vals_i, returning="id", conflict=" ON CONFLICT (item_key) DO NOTHING")
            if got_i:
                if it.get("id") is not None:
                    item_map[it.get("id")] = got_i["id"]
                bump("review_items")
            elif it.get("id") is not None:
                ex = conn.execute("SELECT id FROM review_items WHERE item_key = %s", (vals_i.get("item_key"),)).fetchone()
                if ex:
                    item_map[it.get("id")] = ex["id"]
        for at in rows("review_attempts"):
            old_item = at.get("item_id")
            if old_item not in item_map:
                continue
            vals_a = {k: v for k, v in at.items() if k != "id"}
            vals_a["item_id"] = item_map[old_item]
            ins("review_attempts", vals_a)
            bump("review_attempts")
        for sd in rows("session_documents"):
            if str(sd.get("session_id") or "") != sid:
                continue
            new_doc = doc_map.get(sd.get("document_id"))
            if not new_doc:
                continue
            cur = ins("session_documents", {"session_id": sid, "document_id": new_doc, "added_at": sd.get("added_at")},
                      conflict=" ON CONFLICT DO NOTHING")
            if cur is not None and getattr(cur, "rowcount", 0) > 0:
                bump("session_documents")

    # Restore sessionless ledger items (quiz-pack and imported cards) on merge.
    for it in rows("review_items"):
        sid_src = it.get("source_session_id")
        if sid_src and str(sid_src) in session_map:
            continue
        key_i = str(it.get("item_key") or "")
        if not key_i.startswith(("b:", "imp:", "o:", "rc:")):
            continue
        vals_i = {k: v for k, v in it.items() if k != "id"}
        try:
            with conn.transaction():
                got_i = ins("review_items", vals_i, returning="id", conflict=" ON CONFLICT (item_key) DO NOTHING")
            if got_i:
                bump("review_items")
        except Exception:
            continue

    # Second pass for fork chains whose child sorted before its parent.
    for row in sess_rows:
        old_parent = row.get("parent_session_id")
        if not old_parent or old_parent not in session_map:
            continue
        sid = str(row["id"])
        cur = conn.execute("SELECT parent_session_id FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
        if cur is not None and cur.get("parent_session_id") is None and str(session_map[old_parent]) != sid:
            conn.execute("UPDATE chat_sessions SET parent_session_id = %s WHERE id = %s", (session_map[old_parent], sid))

    # Backfill learning-ledger rows for restored messages that came from a pre-ledger backup.
    _sync_review_items(conn)

    # Question bank: dedupe on fingerprint, remap source chat and pack.
    bank_map: Dict[Any, Any] = {}
    for row in rows("question_bank"):
        fp = str(row.get("fingerprint") or "")
        if not fp:
            continue
        vals = {k: v for k, v in row.items() if k != "id"}
        old_sid = row.get("source_session_id")
        if old_sid is not None:
            if old_sid in session_map:
                vals["source_session_id"] = session_map[old_sid]
            elif not conn.execute("SELECT id FROM chat_sessions WHERE id = %s", (str(old_sid),)).fetchone():
                vals["source_session_id"] = None
        old_pack = row.get("pack_id")
        if old_pack is not None:
            vals["pack_id"] = pack_map.get(old_pack)
        got = ins("question_bank", vals, returning="id", conflict=" ON CONFLICT (fingerprint) DO NOTHING")
        if got:
            if row.get("id") is not None:
                bank_map[row.get("id")] = got["id"]
            bump("question_bank")
        elif row.get("id") is not None:
            ex = conn.execute("SELECT id, pack_id FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
            if ex:
                bank_map[row.get("id")] = ex["id"]
                # Relink an existing un-filed bank row to the restored pack so the pack is usable.
                mapped_pack = pack_map.get(row.get("pack_id")) if row.get("pack_id") is not None else None
                if mapped_pack and ex.get("pack_id") is None:
                    conn.execute("UPDATE question_bank SET pack_id = %s WHERE id = %s AND pack_id IS NULL", (mapped_pack, ex["id"]))

    # Document structures: remap document ids using doc_map.
    for row in rows("document_structures"):
        old_doc = row.get("document_id")
        new_doc = doc_map.get(old_doc) if doc_map else old_doc
        if not new_doc:
            continue
        try:
            with conn.transaction():
                ins("document_structures", {
                    "document_id": new_doc,
                    "text_sha256": row.get("text_sha256"),
                    "map_version": row.get("map_version") or 1,
                    "structure": row.get("structure") or {},
                }, conflict=" ON CONFLICT (document_id) DO NOTHING")
            bump("document_structures")
        except Exception:
            continue

    # Quiz pack membership: remap pack and bank ids, preserving order when free.
    touched_packs = set()
    for row in rows("quiz_pack_items"):
        mp = pack_map.get(row.get("pack_id"))
        mb = bank_map.get(row.get("bank_id"))
        if not mp or not mb:
            continue
        try:
            with conn.transaction():
                existing = conn.execute(
                    "SELECT 1 FROM quiz_pack_items WHERE pack_id = %s AND bank_id = %s", (mp, mb)
                ).fetchone()
                if existing:
                    continue
                ord_v = int(row.get("ord") or 0)
                if conn.execute("SELECT 1 FROM quiz_pack_items WHERE pack_id = %s AND ord = %s", (mp, ord_v)).fetchone():
                    ord_v = int(conn.execute(
                        "SELECT COALESCE(MAX(ord), -1) + 1 AS n FROM quiz_pack_items WHERE pack_id = %s", (mp,)
                    ).fetchone()["n"] or 0)
                conn.execute(
                    "INSERT INTO quiz_pack_items (pack_id, bank_id, ord, provenance) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (pack_id, bank_id) DO NOTHING",
                    (mp, mb, ord_v, _jsonb(row.get("provenance") or {"v": 1, "source": "restore"})),
                )
            touched_packs.add(mp)
            bump("quiz_pack_items")
        except Exception:
            continue
    for mp in touched_packs:
        try:
            with conn.transaction():
                conn.execute(
                    "UPDATE quiz_packs SET item_count = (SELECT count(*) FROM quiz_pack_items WHERE pack_id = %s) WHERE id = %s",
                    (mp, mp),
                )
        except Exception:
            continue

    # MCQ batch checkpoints: remap pack ids and keep the latest run rows.
    for row in rows("mcq_job_batches"):
        mp = pack_map.get(row.get("pack_id"))
        if not mp:
            continue
        try:
            with conn.transaction():
                ins("mcq_job_batches", {
                    "pack_id": mp, "run_seq": row.get("run_seq") or 1,
                    "batch_index": row.get("batch_index") or 0, "status": row.get("status") or "pending",
                    "saved": row.get("saved") or 0, "duplicates": row.get("duplicates") or 0,
                    "dropped": row.get("dropped") or 0, "calls": row.get("calls") or 0,
                    "usage": row.get("usage") or {}, "error_code": row.get("error_code") or "",
                }, conflict=" ON CONFLICT (pack_id, run_seq, batch_index) DO NOTHING")
            bump("mcq_job_batches")
        except Exception:
            continue

    # Exams: add missing sessions and their items, remapping chat + bank references.
    for row in rows("exam_sessions"):
        oid = row.get("id")
        title = str(row.get("title") or "Mock exam")
        ecols = _table_columns(conn, "exam_sessions")
        created_v = _coerce_restore_value(row.get("created_at"), ecols.get("created_at") or {"data_type": "timestamp with time zone"}) if row.get("created_at") is not None else None
        if created_v is not None and conn.execute(
            "SELECT id FROM exam_sessions WHERE title = %s AND created_at IS NOT DISTINCT FROM %s LIMIT 1",
            (title, created_v),
        ).fetchone():
            continue
        if oid is not None and conn.execute("SELECT id FROM exam_sessions WHERE id = %s", (oid,)).fetchone():
            continue
        vals = {k: v for k, v in row.items() if k != "id"}
        old_sid = row.get("session_id")
        if old_sid is not None:
            if old_sid in session_map:
                vals["session_id"] = session_map[old_sid]
            elif not conn.execute("SELECT id FROM chat_sessions WHERE id = %s", (str(old_sid),)).fetchone():
                vals["session_id"] = None
        got = ins("exam_sessions", vals, returning="id")
        if not got:
            continue
        new_eid = got["id"]
        bump("exam_sessions")
        for item in rows("exam_items"):
            if item.get("exam_id") != oid:
                continue
            vi = {k: v for k, v in item.items() if k != "id"}
            vi["exam_id"] = new_eid
            old_bank = item.get("bank_id")
            if old_bank is not None:
                vi["bank_id"] = bank_map.get(old_bank)
            ins("exam_items", vi)
            bump("exam_items")

    # Study plan items: natural-key dedupe so repeated merges do not pile up copies.
    scol = _table_columns(conn, "study_plan_items")
    plan_map: Dict[Any, Any] = {}
    for row in rows("study_plan_items"):
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        starts_v = _coerce_restore_value(row.get("starts_at"), scol.get("starts_at") or {"data_type": "timestamp with time zone"}) if row.get("starts_at") is not None else None
        due_v = _coerce_restore_value(row.get("due_date"), scol.get("due_date") or {"data_type": "date"}) if row.get("due_date") is not None else None
        found = conn.execute(
            "SELECT id FROM study_plan_items WHERE title = %s AND COALESCE(topic, '') = %s AND COALESCE(kind, '') = %s "
            "AND starts_at IS NOT DISTINCT FROM %s AND due_date IS NOT DISTINCT FROM %s AND COALESCE(notes, '') = %s LIMIT 1",
            (title, str(row.get("topic") or ""), str(row.get("kind") or ""), starts_v, due_v, str(row.get("notes") or "")),
        ).fetchone()
        if found:
            if row.get("id") is not None:
                plan_map[row.get("id")] = found["id"]
            continue
        got_plan = ins("study_plan_items", {k: v for k, v in row.items() if k != "id"}, returning="id")
        if got_plan:
            if row.get("id") is not None:
                plan_map[row.get("id")] = got_plan["id"]
            bump("study_plan_items")

    # LMS feeds: match on URL; copy events with the remapped feed id.
    feed_map: Dict[Any, Any] = {}
    for row in rows("lms_feeds"):
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        found = conn.execute("SELECT id FROM lms_feeds WHERE url = %s ORDER BY id LIMIT 1", (url,)).fetchone()
        if found:
            feed_map[row.get("id")] = found["id"]
            continue
        oid = row.get("id")
        if oid is not None and conn.execute("SELECT id FROM lms_feeds WHERE id = %s", (oid,)).fetchone():
            feed_map[oid] = oid
            continue
        got = ins("lms_feeds", {k: v for k, v in row.items() if k != "id"}, returning="id")
        if got:
            feed_map[oid] = got["id"]
            bump("lms_feeds")
    for ev in rows("lms_events"):
        new_fid = feed_map.get(ev.get("feed_id"))
        if not new_fid:
            continue
        vals = {k: v for k, v in ev.items() if k != "id"}
        vals["feed_id"] = new_fid
        cur = ins("lms_events", vals, conflict=" ON CONFLICT (feed_id, uid) DO NOTHING")
        if cur is not None and getattr(cur, "rowcount", 0) > 0:
            bump("lms_events")

    # Focus sessions, habits, vocabulary, automation hooks, recaps and weekly reviews.
    fcols = _table_columns(conn, "focus_sessions")
    for row in rows("focus_sessions"):
        started_v = _coerce_restore_value(row.get("started_at"), fcols.get("started_at") or {"data_type": "timestamp with time zone"}) if row.get("started_at") is not None else None
        ended_v = _coerce_restore_value(row.get("ended_at"), fcols.get("ended_at") or {"data_type": "timestamp with time zone"}) if row.get("ended_at") is not None else None
        old_plan = row.get("plan_item_id")
        new_plan = plan_map.get(old_plan) if old_plan is not None else None
        if old_plan is not None and new_plan is None and conn.execute("SELECT id FROM study_plan_items WHERE id = %s", (old_plan,)).fetchone():
            new_plan = old_plan
        found = conn.execute(
            "SELECT id FROM focus_sessions WHERE started_at IS NOT DISTINCT FROM %s AND COALESCE(ended_at, to_timestamp(0)) IS NOT DISTINCT FROM COALESCE(%s::timestamptz, to_timestamp(0)) "
            "AND duration_min = %s AND COALESCE(note, '') = %s AND plan_item_id IS NOT DISTINCT FROM %s LIMIT 1",
            (started_v, ended_v, int(row.get("duration_min") or 25), str(row.get("note") or ""), new_plan),
        ).fetchone()
        if found:
            continue
        ins("focus_sessions", {"plan_item_id": new_plan, "duration_min": row.get("duration_min") or 25,
                               "started_at": started_v, "ended_at": ended_v,
                               "completed": bool(row.get("completed")), "note": str(row.get("note") or "")})
        bump("focus_sessions")

    dcols = _table_columns(conn, "daily_tasks")
    for row in rows("daily_tasks"):
        if row.get("day") is None or not row.get("task_key"):
            continue
        cur = ins("daily_tasks", {k: row.get(k) for k in ("day", "task_key", "done", "updated_at") if k in dcols},
                  conflict=" ON CONFLICT (day, task_key) DO NOTHING")
        if cur is not None and getattr(cur, "rowcount", 0) > 0:
            bump("daily_tasks")
    for row in rows("daily_state"):
        if row.get("day") is None:
            continue
        cur = ins("daily_state", {k: row.get(k) for k in ("day", "repick_count", "updated_at")},
                  conflict=" ON CONFLICT (day) DO NOTHING")
        if cur is not None and getattr(cur, "rowcount", 0) > 0:
            bump("daily_state")

    selection_map: Dict[Any, Any] = {}
    scols = _table_columns(conn, "saved_selections")
    for row in rows("saved_selections"):
        if row.get("id") is None or not str(row.get("quote") or "").strip():
            continue
        old_sid = row.get("session_id")
        new_sid = session_map.get(old_sid, old_sid) if old_sid is not None else None
        if new_sid is not None and not conn.execute("SELECT 1 FROM chat_sessions WHERE id = %s", (new_sid,)).fetchone():
            new_sid = None
        old_mid = row.get("source_message_id")
        new_mid = global_msg_map.get(old_mid, old_mid) if old_mid is not None else None
        if new_mid is not None and not conn.execute("SELECT 1 FROM messages WHERE id = %s", (new_mid,)).fetchone():
            new_mid = None
        found = conn.execute(
            "SELECT id FROM saved_selections WHERE session_id IS NOT DISTINCT FROM %s "
            "AND quote = %s AND action = %s ORDER BY id LIMIT 1",
            (new_sid, row.get("quote"), row.get("action") or "note"),
        ).fetchone()
        if found:
            selection_map[row.get("id")] = found["id"]
            continue
        vals_s = {k: v for k, v in row.items() if k != "id" and k in scols}
        vals_s["session_id"] = new_sid
        vals_s["source_message_id"] = new_mid
        got_s = ins("saved_selections", vals_s, returning="id")
        if got_s:
            selection_map[row.get("id")] = got_s["id"]
            bump("saved_selections")
    for it in rows("review_items"):
        key = str(it.get("item_key") or "")
        if not key.startswith("s:"):
            continue
        parts = key.split(":")
        if len(parts) < 3:
            continue
        try:
            old_sel = int(parts[1])
        except ValueError:
            continue
        new_sel = selection_map.get(old_sel)
        if not new_sel:
            continue
        new_key = "s:%d:%s" % (new_sel, ":".join(parts[2:]))
        if conn.execute("SELECT 1 FROM review_items WHERE item_key = %s", (new_key,)).fetchone():
            continue
        vals_i = {k: v for k, v in it.items() if k not in ("id", "item_key", "source_session_id", "source_message_id", "source_selection_id")}
        vals_i["item_key"] = new_key
        vals_i["source_session_id"] = None
        vals_i["source_message_id"] = None
        vals_i["source_selection_id"] = new_sel
        got_i = ins("review_items", vals_i, returning="id", conflict=" ON CONFLICT (item_key) DO NOTHING")
        if got_i:
            bump("review_items")

    vocab_map: Dict[Any, Any] = {}
    vcols = _table_columns(conn, "vocabulary_entries")
    for row in rows("vocabulary_entries"):
        term = str(row.get("term") or "").strip()
        if not term:
            continue
        lang = str(row.get("language") or "en").strip().lower() or "en"
        found = conn.execute(
            "SELECT id FROM vocabulary_entries WHERE lower(term) = lower(%s) AND lower(language) = lower(%s) LIMIT 1",
            (term, lang),
        ).fetchone()
        if found:
            if row.get("id") is not None:
                vocab_map[row.get("id")] = found["id"]
            continue
        vals_v = {k: v for k, v in row.items() if k != "id"}
        old_sid = row.get("source_session_id")
        if old_sid is not None:
            vals_v["source_session_id"] = session_map.get(old_sid, old_sid)
        old_mid = row.get("source_message_id")
        if old_mid is not None:
            if old_mid in global_msg_map:
                vals_v["source_message_id"] = global_msg_map[old_mid]
            elif str(old_sid or "") in new_session_ids:
                vals_v["source_message_id"] = None
        got_v = ins("vocabulary_entries", {k: v for k, v in vals_v.items() if k in vcols}, returning="id")
        if got_v:
            if row.get("id") is not None:
                vocab_map[row.get("id")] = got_v["id"]
            bump("vocabulary_entries")
    for it in rows("review_items"):
        key = str(it.get("item_key") or "")
        if not key.startswith("v:"):
            continue
        try:
            old_vid = int(key[2:])
        except ValueError:
            continue
        new_vid = vocab_map.get(old_vid)
        if not new_vid:
            continue
        old_sid = it.get("source_session_id")
        new_sid = session_map.get(old_sid, old_sid) if old_sid is not None else None
        if new_sid is not None and not conn.execute("SELECT 1 FROM chat_sessions WHERE id = %s", (new_sid,)).fetchone():
            new_sid = None
        old_mid = it.get("source_message_id")
        new_mid = global_msg_map.get(old_mid, old_mid) if old_mid is not None else None
        if new_mid is not None and not conn.execute("SELECT 1 FROM messages WHERE id = %s", (new_mid,)).fetchone():
            continue
        vals_i = {k: v for k, v in it.items() if k not in ("id", "item_key", "source_session_id", "source_message_id")}
        vals_i["item_key"] = "v:%d" % new_vid
        vals_i["source_session_id"] = new_sid
        vals_i["source_message_id"] = new_mid
        got_i = ins("review_items", vals_i, returning="id", conflict=" ON CONFLICT (item_key) DO NOTHING")
        if got_i:
            bump("review_items")

    for row in rows("webhook_endpoints"):
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        if conn.execute("SELECT id FROM webhook_endpoints WHERE url = %s LIMIT 1", (url,)).fetchone():
            continue
        ins("webhook_endpoints", {k: v for k, v in row.items() if k != "id"})
        bump("webhook_endpoints")
    for row in rows("dictation_vocab"):
        wrong = str(row.get("wrong") or "").strip()
        right = str(row.get("right") or "").strip()
        if not wrong or not right:
            continue
        if conn.execute("SELECT id FROM dictation_vocab WHERE lower(wrong) = lower(%s) LIMIT 1", (wrong,)).fetchone():
            continue
        ins("dictation_vocab", {k: v for k, v in row.items() if k != "id"})
        bump("dictation_vocab")
    for row in rows("session_recaps"):
        transcript = str(row.get("transcript") or "").strip()
        if not transcript:
            continue
        title = str(row.get("title") or "Session recap")
        old_sid = row.get("session_id")
        new_sid = session_map.get(old_sid, old_sid) if old_sid is not None else None
        found = conn.execute(
            "SELECT id FROM session_recaps WHERE session_id IS NOT DISTINCT FROM %s AND title = %s AND transcript = %s LIMIT 1",
            (new_sid, title, transcript),
        ).fetchone()
        if found:
            continue
        vals_r = {k: v for k, v in row.items() if k != "id"}
        vals_r["session_id"] = new_sid
        ins("session_recaps", vals_r)
        bump("session_recaps")
    for row in rows("weekly_reviews"):
        if row.get("week_start") is None:
            continue
        old_gid = row.get("goal_space_id")
        if old_gid is not None:
            new_gid = goal_map.get(old_gid)
            if new_gid is None and conn.execute("SELECT id FROM goal_spaces WHERE id = %s", (old_gid,)).fetchone():
                new_gid = old_gid
        else:
            new_gid = None
        found = conn.execute(
            "SELECT id FROM weekly_reviews WHERE week_start = %s AND goal_space_id IS NOT DISTINCT FROM %s LIMIT 1",
            (row.get("week_start"), new_gid),
        ).fetchone()
        if found:
            continue
        vals_w = {k: v for k, v in row.items() if k != "id"}
        vals_w["goal_space_id"] = new_gid
        ins("weekly_reviews", vals_w)
        bump("weekly_reviews")

    for row in rows("notes_sheets"):
        title_n = str(row.get("title") or "Untitled notes")
        content_n = row.get("content") if isinstance(row.get("content"), dict) else {}
        found = conn.execute(
            "SELECT id FROM notes_sheets WHERE title = %s AND content = %s::jsonb LIMIT 1",
            (title_n, _jsonb(content_n)),
        ).fetchone()
        if found:
            continue
        vals_n = {k: v for k, v in row.items() if k != "id"}
        ins("notes_sheets", vals_n)
        bump("notes_sheets")

    for row in rows("diagrams"):
        title_d = str(row.get("title") or "Untitled diagram")
        spec_d = row.get("spec") if isinstance(row.get("spec"), dict) else {}
        found = conn.execute(
            "SELECT id FROM diagrams WHERE title = %s AND spec = %s::jsonb LIMIT 1",
            (title_d, _jsonb(spec_d)),
        ).fetchone()
        if found:
            continue
        vals_d = {k: v for k, v in row.items() if k != "id"}
        ins("diagrams", vals_d)
        bump("diagrams")

    # Audiobooks: remap the surrogate book id so chapter rows keep their parent.
    book_map: Dict[Any, Any] = {}
    for row in rows("audiobooks"):
        old_id = row.get("id")
        title_b = str(row.get("title") or "Audiobook")
        vals_b = {k: v for k, v in row.items() if k != "id"}
        found = conn.execute(
            "SELECT id FROM audiobooks WHERE title = %s AND source_label = %s AND created_at = %s LIMIT 1",
            (title_b, vals_b.get("source_label"), _coerce_restore_value(vals_b.get("created_at"), {"data_type": "timestamp with time zone", "udt_name": "timestamptz"})),
        ).fetchone()
        if found:
            book_map[old_id] = found["id"]
            continue
        got_b = ins("audiobooks", vals_b, returning="id")
        if got_b:
            book_map[old_id] = got_b["id"]
            bump("audiobooks")
    for row in rows("audiobook_chapters"):
        old_book = row.get("audiobook_id")
        new_book = book_map.get(old_book)
        if not new_book:
            continue
        vals_c = {k: v for k, v in row.items() if k not in ("id", "audiobook_id")}
        vals_c["audiobook_id"] = new_book
        found_c = conn.execute(
            "SELECT id FROM audiobook_chapters WHERE audiobook_id = %s AND idx = %s LIMIT 1",
            (new_book, vals_c.get("idx")),
        ).fetchone()
        if found_c:
            continue
        ins("audiobook_chapters", vals_c)
        bump("audiobook_chapters")

    # Generic fallback for additive tables without custom remapping: insert present
    # columns (minus surrogate id) and let unique constraints dedupe. Explicit handlers
    # above keep their ID-remapping behavior. Each insert runs in its own savepoint so
    # one incompatible row can never poison the surrounding merge transaction.
    handled = {
        "learner_profile", "learner_memories", "goal_spaces", "document_collections", "documents",
        "quiz_packs", "writing_reviews", "chat_sessions", "messages", "review_items",
        "review_attempts", "session_documents", "question_bank", "exam_sessions", "exam_items",
        "study_plan_items", "lms_feeds", "lms_events", "focus_sessions", "daily_tasks",
        "daily_state", "saved_selections", "vocabulary_entries", "webhook_endpoints",
        "dictation_vocab", "session_recaps", "weekly_reviews", "notes_sheets", "diagrams",
        "calendar_feed", "app_settings", "review_sync_state", "document_structures",
        "quiz_pack_items", "mcq_job_batches", "audiobooks", "audiobook_chapters",
    }
    for table in _EXPORT_TABLES:
        if table in handled:
            continue
        rows_t = rows(table)
        if not rows_t:
            continue
        cols = _table_columns(conn, table)
        if not cols:
            continue
        for raw in rows_t:
            if not isinstance(raw, dict):
                continue
            vals = {k: v for k, v in raw.items() if k in cols and k != "id"}
            if not vals:
                continue
            try:
                with conn.transaction():
                    ins(table, vals, conflict=" ON CONFLICT DO NOTHING")
                bump(table)
            except Exception:
                continue

    # Singleton settings rows: keep existing ones; restore only when the target has none.
    for table in ("calendar_feed", "app_settings", "review_sync_state"):
        if conn.execute('SELECT 1 FROM "%s" LIMIT 1' % table).fetchone():
            continue
        for row in rows(table):
            got = ins(table, dict(row), returning="id", conflict=" ON CONFLICT (id) DO NOTHING")
            if got:
                bump(table)

    for table in _SERIAL_TABLES:
        cols = _table_columns(conn, table)
        if "id" in cols:
            conn.execute(
                "SELECT setval(pg_get_serial_sequence(%s, 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM \"%s\"" % ("%s", table),
                (table,),
            )
    return counts


def restore_backup(path: Any, *, merge: bool = False, pre_snapshot: bool = True,
                   no_pre_snapshot: bool = False, pre_snapshot_dir: Any = None) -> Dict[str, Any]:
    """Verify and restore a backup archive (replace by default) with a pre-restore snapshot."""
    import backup_kit
    _ensure_schema()
    export, _extra, manifest = backup_kit.read_archive(path)
    tables = export.get("tables") if isinstance(export, dict) else None
    if not isinstance(tables, dict):
        raise backup_kit.BackupError("backup does not contain a tables object")
    schema_ver = manifest.get("schema_version")
    if schema_ver is not None:
        try:
            if int(schema_ver) > SCHEMA_VERSION:
                raise backup_kit.BackupError("backup was made by a newer Zivo schema (v%s > v%s)" % (schema_ver, SCHEMA_VERSION))
        except (TypeError, ValueError):
            raise backup_kit.BackupError("invalid schema_version in backup manifest")
    pre_info = None
    if not merge and pre_snapshot and not no_pre_snapshot:
        _ensure_schema()
        with _connect() as conn:
            existing = conn.execute("SELECT count(*) AS c FROM chat_sessions").fetchone()["c"]
        if int(existing or 0) > 0:
            pre_info = write_backup(out_dir=pre_snapshot_dir)
    counts: Dict[str, int] = {}
    if merge:
        with _connect() as conn:
            with conn.transaction():
                counts = _merge_restore_tables(conn, tables)
    else:
        with _connect() as conn:
            with conn.transaction():
                conn.execute(
                    "TRUNCATE TABLE " + ", ".join('"%s"' % t for t in _EXPORT_TABLES) + " RESTART IDENTITY CASCADE"
                )
                try:
                    conn.execute("DELETE FROM answer_cache")
                except Exception:
                    pass
                for table in _EXPORT_TABLES:
                    rows = tables.get(table) or []
                    if not isinstance(rows, list):
                        continue
                    cols = _table_columns(conn, table)
                    if not cols:
                        continue
                    counts[table] = _insert_rows(conn, table, rows, cols)
                # Backfill learning-ledger items for backups made before the ledger existed
                # (or that shipped messages but no review_items rows), then mark the backfill.
                _sync_review_items(conn)
                if not counts.get("review_sync_state"):
                    conn.execute(
                        "INSERT INTO review_sync_state (id, backfilled_at) VALUES (1, now()) ON CONFLICT (id) DO NOTHING"
                    )
                for table in _SERIAL_TABLES:
                    cols = _table_columns(conn, table)
                    if "id" not in cols:
                        continue
                    conn.execute(
                        "SELECT setval(pg_get_serial_sequence(%s, 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM \"%s\"" % ("%s", table),
                        (table,),
                    )
    # Audiobook audio binaries live outside Postgres: clear them on replace and flag
    # restored rows whose files are missing so Retry can narrate them again.
    try:
        import audiobooks as _audiobooks
        if not merge:
            _audiobooks.clear_tenant_storage()
        _audiobooks.mark_missing_audio()
    except Exception as exc:
        print("[audiobooks] restore audio sync failed: %r" % (exc,), flush=True)
    # Restore Pi session transcripts that were archived under pi_sessions/.
    restored_pi = 0
    pi_files = {k: v for k, v in (_extra or {}).items()
                if isinstance(k, str) and k.startswith("pi_sessions/") and k.endswith(".jsonl")
                and isinstance(v, (bytes, bytearray))}
    if pi_files:
        try:
            import tutor_harness as _th
            from pathlib import Path as _RestorePath
            pi_dir = _RestorePath(_th.TUTOR_SESSIONS)
            pi_dir.mkdir(parents=True, exist_ok=True)
            if not merge:
                try:
                    _th.delete_all_pi_sessions()
                except Exception:
                    pass
            _pi_schema = tenant.current_schema()
            _pi_prefix = tenant.pi_session_prefix(_pi_schema)
            for name, data in pi_files.items():
                fname = os.path.basename(name)
                if not fname or fname.startswith(".") or not fname.endswith(".jsonl"):
                    continue
                if _pi_schema == "public":
                    # Never let a public restore overwrite another account's Pi files.
                    if tenant.is_tenant_pi_filename(fname):
                        continue
                elif not re.search(r"_" + re.escape(_pi_prefix) + r"[0-9a-f]{32}\.jsonl$", fname):
                    # Non-public tenants may only restore their own session files.
                    continue
                tmp = pi_dir / (".restore-" + fname)
                with open(tmp, "wb") as fh:
                    fh.write(bytes(data))
                    try:
                        os.fsync(fh.fileno())
                    except OSError:
                        pass
                os.replace(tmp, pi_dir / fname)
                restored_pi += 1
        except Exception as exc:  # pragma: no cover - filesystem edge
            print("[restore] Pi session restore skipped: %r" % (exc,), flush=True)
    try:
        import sharing
        sharing.sync_share_registry()
    except Exception:
        pass
    return {
        "ok": True, "mode": "merge" if merge else "replace", "restored": counts,
        "pre_restore_snapshot": pre_info, "schema_version": SCHEMA_VERSION,
        "backup_created_at": manifest.get("created_at"),
        "restored_pi_sessions": restored_pi,
    }

def export_markdown(export: Optional[Dict[str, Any]] = None, *, generated_at: Optional[str] = None) -> str:
    import backup_kit
    if export is None:
        export = export_all()
    return backup_kit.database_to_markdown(export, generated_at=generated_at)


def data_summary() -> Dict[str, Any]:
    """Database counts, sizes and freshness for the Privacy Hub / Your data panel."""
    _ensure_schema()
    with _connect() as conn:
        meta = conn.execute("SELECT current_database() AS db, version() AS version, pg_database_size(current_database()) AS bytes").fetchone()
        counts: Dict[str, int] = {}
        tables: Dict[str, Dict[str, int]] = {}
        for table in _EXPORT_TABLES:
            try:
                row = conn.execute(
                    "SELECT count(*) AS c, COALESCE(pg_total_relation_size(to_regclass(%s)), 0) AS b FROM \"%s\"" % ("%s", table),
                    (table,),
                ).fetchone()
                n = int(row["c"] or 0); b = int(row["b"] or 0)
            except Exception:
                n, b = 0, 0
            counts[table] = n
            tables[table] = {"rows": n, "bytes": b}
        span = conn.execute("SELECT min(created_at) AS oldest, max(created_at) AS newest FROM messages").fetchone()
        quiz_row = conn.execute(
            "SELECT count(*) AS total, count(*) FILTER (WHERE quiz_answer IS NOT NULL) AS answered FROM messages WHERE quiz IS NOT NULL"
        ).fetchone()
        dict_row = conn.execute("SELECT count(*) AS c FROM messages WHERE dictation IS NOT NULL").fetchone()
    schema = tenant.current_schema()
    db_bytes = int(meta.get("bytes") or 0) if meta else 0
    own_bytes = sum(int((t or {}).get("bytes") or 0) for t in tables.values())
    return {
        "ok": True, "schema_version": SCHEMA_VERSION, "database": meta.get("db") if meta else "",
        "server": " ".join(str(meta.get("version") or "").split(" ")[:2]) if meta else "",
        "bytes": db_bytes if schema == "public" else own_bytes, "tables": tables,
        "counts": {
            "sessions": counts.get("chat_sessions", 0), "messages": counts.get("messages", 0),
            "quizzes": int(quiz_row["total"] or 0), "quizzes_answered": int(quiz_row["answered"] or 0),
            "dictations": int(dict_row["c"] or 0), "review_items": counts.get("review_items", 0),
            "review_attempts": counts.get("review_attempts", 0), "writing_reviews": counts.get("writing_reviews", 0),
            "documents": counts.get("documents", 0), "question_bank": counts.get("question_bank", 0),
            "learner_memories": counts.get("learner_memories", 0), "goal_spaces": counts.get("goal_spaces", 0),
            "study_plan_items": counts.get("study_plan_items", 0), "lms_feeds": counts.get("lms_feeds", 0),
            "exam_sessions": counts.get("exam_sessions", 0),
            "focus_sessions": counts.get("focus_sessions", 0), "vocabulary_entries": counts.get("vocabulary_entries", 0),
            "webhook_endpoints": counts.get("webhook_endpoints", 0), "dictation_vocab": counts.get("dictation_vocab", 0),
            "session_recaps": counts.get("session_recaps", 0), "weekly_reviews": counts.get("weekly_reviews", 0),
            "daily_tasks": counts.get("daily_tasks", 0),
            "saved_selections": counts.get("saved_selections", 0),
        },
        "oldest_at": _iso(span.get("oldest")) if span else None,
        "newest_at": _iso(span.get("newest")) if span else None,
    }


def delete_all_sessions() -> Dict[str, int]:
    """Delete every chat plus chat-derived library data (bank, packs, exams, plan, LMS feeds).

    Messages, review items/attempts and session documents cascade from chat_sessions. Documents,
    collections, profile, goal spaces, settings and writing reviews are kept.
    """
    _ensure_schema()
    with _connect() as conn:
        with conn.transaction():
            stats = conn.execute(
                "SELECT (SELECT count(*) FROM chat_sessions) AS s, (SELECT count(*) FROM messages) AS m, "
                "(SELECT count(*) FROM quiz_packs) AS p, (SELECT count(*) FROM question_bank) AS b, "
                "(SELECT count(*) FROM exam_sessions) AS e, (SELECT count(*) FROM study_plan_items) AS pl, "
                "(SELECT count(*) FROM lms_feeds) AS f"
            ).fetchone()
            conn.execute("DELETE FROM chat_sessions")
            for table in ("quiz_pack_items", "mcq_job_batches", "question_bank", "quiz_packs", "exam_sessions",
                          "study_plan_items", "lms_feeds", "answer_cache", "session_recaps", "focus_sessions"):
                try:
                    conn.execute('DELETE FROM "%s"' % table)
                except Exception:
                    pass
            try:
                conn.execute("DELETE FROM review_items WHERE item_key LIKE 'b:%' OR item_key LIKE 'imp:%' "
                             "OR item_key LIKE 'o:%' OR item_key LIKE 'rc:%'")
            except Exception:
                pass
            try:
                conn.execute("UPDATE vocabulary_entries SET source_session_id = NULL, source_message_id = NULL "
                             "WHERE source_session_id IS NOT NULL")
            except Exception:
                pass
    return {"deleted_sessions": int(stats["s"] or 0), "deleted_messages": int(stats["m"] or 0),
            "deleted_quiz_packs": int(stats["p"] or 0), "deleted_question_bank": int(stats["b"] or 0),
            "deleted_exams": int(stats["e"] or 0), "deleted_plan_items": int(stats["pl"] or 0),
            "deleted_lms_feeds": int(stats["f"] or 0)}


def _existing_tables(conn) -> List[str]:
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()").fetchall()
    return [str(r["tablename"]) for r in rows]


def delete_all_data() -> Dict[str, Any]:
    """Delete every local Zivo table row (privacy hub: delete everything)."""
    _ensure_schema()
    with _connect() as conn:
        present = set(_existing_tables(conn))
        tables = [t for t in list(_EXPORT_TABLES) + ["answer_cache", "api_tokens"] if t in present]
        counts: Dict[str, int] = {}
        for t in tables:
            try:
                counts[t] = int(conn.execute('SELECT count(*) AS c FROM "%s"' % t).fetchone()["c"] or 0)
            except Exception:
                counts[t] = 0
        if tables:
            conn.execute("TRUNCATE TABLE " + ", ".join('"%s"' % t for t in tables) + " RESTART IDENTITY CASCADE")
    try:
        import audiobooks
        audiobooks.clear_tenant_storage()
    except Exception:
        pass
    try:
        import sharing
        sharing.sync_share_registry()
    except Exception:
        pass
    return {"ok": True, "counts": counts, "tables": tables}


_ANSWER_CACHE_MAX_ROWS = 500
_ANSWER_CACHE_TTL_DEFAULT_SEC = 7 * 86400


def _answer_cache_ttl_sec() -> int:
    raw = str(os.environ.get("ZIVO_ANSWER_CACHE_TTL_SEC") or "").strip()
    try:
        val = int(raw) if raw else _ANSWER_CACHE_TTL_DEFAULT_SEC
    except (TypeError, ValueError):
        val = _ANSWER_CACHE_TTL_DEFAULT_SEC
    return max(60, min(30 * 86400, val))


def get_answer_cache(cache_key: Any) -> Optional[Dict[str, Any]]:
    """Fetch a cached Pi answer for identical question + source/profile context."""
    _ensure_schema()
    key = str(cache_key or "").strip()
    if not key:
        return None
    ttl = _answer_cache_ttl_sec()
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT cache_key, session_id, question, reply, quiz, diagram, diagram_engine, blocks, followups, learning_path, "
                "reasoning_effort, source_hashes, created_at, last_used_at, hits FROM answer_cache "
                "WHERE cache_key = %s AND created_at >= now() - make_interval(secs => %s)",
                (key, ttl),
            ).fetchone()
            if not row:
                conn.execute(
                    "DELETE FROM answer_cache WHERE cache_key = %s",
                    (key,),
                )
                return None
            conn.execute(
                "UPDATE answer_cache SET hits = hits + 1, last_used_at = now() WHERE cache_key = %s",
                (key,),
            )
    out = dict(row)
    out["hits"] = int(out.get("hits") or 0) + 1
    out["followups"] = clean_followups(out.get("followups"))
    out["learning_path"] = clean_learning_path(out.get("learning_path"))
    out["created_at"] = _iso(out.get("created_at"))
    out["last_used_at"] = _iso(out.get("last_used_at"))
    return out


def put_answer_cache(cache_key: Any, *, session_id: Optional[str], question: Any, reply: Any, quiz: Any = None,
                     diagram: Any = None, diagram_engine: Any = None, blocks: Any = None,
                     reasoning_effort: Any = None, source_hashes: Any = None,
                     followups: Any = None, learning_path: Any = None) -> bool:
    """Store or refresh one answer cache row (bounded LRU by last_used_at)."""
    _ensure_schema()
    key = str(cache_key or "").strip()
    text = str(reply or "").strip()
    if not key or not text:
        return False
    blk = blocks if isinstance(blocks, list) else []
    hashes = source_hashes if isinstance(source_hashes, list) else []
    fus = clean_followups(followups)
    lp = clean_learning_path(learning_path)
    with _connect() as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO answer_cache (cache_key, session_id, question, reply, quiz, diagram, diagram_engine, "
                "blocks, followups, learning_path, reasoning_effort, source_hashes) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (cache_key) DO UPDATE SET session_id = EXCLUDED.session_id, question = EXCLUDED.question, "
                "reply = EXCLUDED.reply, quiz = EXCLUDED.quiz, diagram = EXCLUDED.diagram, "
                "diagram_engine = EXCLUDED.diagram_engine, blocks = EXCLUDED.blocks, followups = EXCLUDED.followups, "
                "learning_path = EXCLUDED.learning_path, reasoning_effort = EXCLUDED.reasoning_effort, source_hashes = EXCLUDED.source_hashes, "
                "last_used_at = now()",
                (key, str(session_id or ""), str(question or "")[:2000], text[:200000],
                 _jsonb(quiz) if quiz is not None else None, diagram, diagram_engine,
                 _jsonb(blk), _jsonb(fus), (_jsonb(lp) if lp is not None else None), reasoning_effort, _jsonb(hashes)),
            )
            conn.execute(
                "DELETE FROM answer_cache WHERE created_at < now() - make_interval(secs => %s)",
                (_answer_cache_ttl_sec(),),
            )
            conn.execute(
                "DELETE FROM answer_cache WHERE cache_key IN ("
                "SELECT cache_key FROM answer_cache ORDER BY last_used_at DESC OFFSET %s)",
                (_ANSWER_CACHE_MAX_ROWS,),
            )
    return True


def clear_answer_cache() -> int:
    """Drop every cached answer (privacy delete-all / restore)."""
    _ensure_schema()
    with _connect() as conn:
        cur = conn.execute("DELETE FROM answer_cache")
        return int(getattr(cur, "rowcount", 0) or 0)


def get_retention() -> Dict[str, Any]:
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT history_retention_days AS history_days, updated_at FROM app_settings WHERE id = 1").fetchone()
    return {"history_days": int(row["history_days"]) if row else 0, "updated_at": _iso(row.get("updated_at")) if row else None}


def set_retention(days: Any) -> Dict[str, Any]:
    _ensure_schema()
    if isinstance(days, bool) or not isinstance(days, int) or days not in _RETENTION_CHOICES:
        raise ValueError("history_days must be one of: %s" % ", ".join(str(x) for x in _RETENTION_CHOICES))
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO app_settings (id, history_retention_days, updated_at) VALUES (1, %s, now()) "
            "ON CONFLICT (id) DO UPDATE SET history_retention_days = EXCLUDED.history_retention_days, updated_at = now() "
            "RETURNING history_retention_days AS history_days, updated_at",
            (days,),
        ).fetchone()
    return {"history_days": int(row["history_days"]), "updated_at": _iso(row.get("updated_at"))}


def prune_history(older_than_days: Optional[int] = None, *, include_pinned: bool = False,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """Delete chats older than the retention window (pinned chats kept unless include_pinned)."""
    _ensure_schema()
    days = get_retention()["history_days"] if older_than_days is None else older_than_days
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise ValueError("older_than_days must be a non-negative integer")
    if days == 0:
        return {"removed": [], "deleted_sessions": 0, "deleted_messages": 0, "history_days": 0, "cutoff": None}
    when = _utc_now(now)
    cutoff = when - timedelta(days=days)
    with _connect() as conn:
        with conn.transaction():
            if include_pinned:
                rows = conn.execute(
                    "SELECT id, message_count FROM chat_sessions WHERE updated_at < %s", (cutoff,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, message_count FROM chat_sessions WHERE updated_at < %s AND pinned_at IS NULL", (cutoff,)
                ).fetchall()
            ids = [r["id"] for r in rows]
            removed_msgs = sum(int(r.get("message_count") or 0) for r in rows)
            if ids:
                conn.execute("DELETE FROM chat_sessions WHERE id = ANY(%s)", (ids,))
                for stmt in (
                    "DELETE FROM answer_cache WHERE session_id = ANY(%s)",
                    "DELETE FROM session_recaps WHERE session_id = ANY(%s)",
                    "UPDATE vocabulary_entries SET source_session_id = NULL, source_message_id = NULL WHERE source_session_id = ANY(%s)",
                ):
                    try:
                        conn.execute(stmt, (ids,))
                    except Exception:
                        pass
    return {"removed": ids, "deleted_sessions": len(ids), "deleted_messages": removed_msgs,
            "history_days": days, "cutoff": _iso(cutoff)}


def apply_retention(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Run configured retention at most hourly per tenant per process; safe to call from /api/health."""
    import time as _time
    schema = tenant.current_schema() or "public"
    with _RETENTION_LOCK:
        last = float(_RETENTION_LAST.get(schema) or 0.0)
        if _time.time() - last < 3600:
            return {"skipped": True}
        _RETENTION_LAST[schema] = _time.time()
    try:
        return prune_history(now=now)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


# ── Today digest and progress report ───────────────────────────────────────
def _local_tz_name(dt: datetime) -> str:
    try:
        return dt.tzname() or "local"
    except Exception:
        return "local"


def _day_bounds_utc(d: date, local_now: datetime) -> Tuple[datetime, datetime]:
    tz = local_now.tzinfo
    start_local = datetime.combine(d, dt_time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


# ── Dictation vocabulary + spoken session recaps ─────────────────────────────
def learn_dictation_corrections(old_text: Any, new_text: Any) -> List[Dict[str, Any]]:
    """Learn wrong->right speech correction pairs from an Edit fix of a spoken turn."""
    _ensure_schema()
    pairs = dictation_vocab.diff_corrections(old_text, new_text)
    if not pairs:
        return []
    out: List[Dict[str, Any]] = []
    with _connect() as conn:
        with conn.transaction():
            for wrong, right in pairs:
                existing = conn.execute("SELECT id FROM dictation_vocab WHERE lower(wrong) = lower(%s) LIMIT 1", (wrong,)).fetchone()
                if existing:
                    row = conn.execute(
                        'UPDATE dictation_vocab SET wrong = %s, "right" = %s, hits = hits + 1, updated_at = now() WHERE id = %s RETURNING *',
                        (wrong, right, int(existing["id"])),
                    ).fetchone()
                else:
                    row = conn.execute(
                        'INSERT INTO dictation_vocab (wrong, "right", hits) VALUES (%s, %s, 1) RETURNING *',
                        (wrong, right),
                    ).fetchone()
                out.append({"id": int(row["id"]), "wrong": row["wrong"], "right": row["right"], "hits": int(row["hits"] or 1)})
    return out


def list_dictation_vocab(limit: int = 50) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        lim = 50
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM dictation_vocab ORDER BY hits DESC, updated_at DESC, id DESC LIMIT %s", (lim,)
        ).fetchall()
    return [{"id": int(r["id"]), "wrong": r.get("wrong") or "", "right": r.get("right") or "",
             "hits": int(r.get("hits") or 1), "created_at": _iso(r.get("created_at")),
             "updated_at": _iso(r.get("updated_at"))} for r in rows]


def delete_dictation_vocab(vocab_id: Any) -> bool:
    _ensure_schema()
    if isinstance(vocab_id, bool):
        return False
    try:
        vid = int(vocab_id)
    except (TypeError, ValueError):
        return False
    if vid <= 0:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM dictation_vocab WHERE id = %s RETURNING id", (vid,)).fetchone()
    return bool(row)


def _recap_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    st = row.get("structured") if isinstance(row.get("structured"), dict) else {}
    return {
        "id": int(row["id"]), "session_id": row.get("session_id"),
        "title": row.get("title") or "Session recap", "transcript": row.get("transcript") or "",
        "summary": st.get("summary") or "", "decisions": st.get("decisions") or [],
        "loose_ends": st.get("loose_ends") or [], "cards": st.get("cards") or [],
        "notes": st.get("notes") or [], "word_count": int(st.get("word_count") or 0),
        "duration_sec": float(row.get("duration_sec") or 0.0), "wpm": int(row.get("wpm") or 0),
        "created_at": _iso(row.get("created_at")),
    }


def save_session_recap(transcript: Any, *, session_id: Any = None, duration_sec: Any = 0.0,
                       structured: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Structure and persist one spoken session recap as notes."""
    _ensure_schema()
    st = structured if isinstance(structured, dict) else recap.structure_recap(transcript, duration_sec)
    title = str(st.get("title") or "Session recap")[:120]
    txt = str(st.get("transcript") or transcript or "")[:12000]
    try:
        dur = max(0.0, float(st.get("duration_sec") if st.get("duration_sec") is not None else (duration_sec or 0.0)))
    except (TypeError, ValueError):
        dur = 0.0
    try:
        wpm = max(0, int(st.get("wpm") or 0))
    except (TypeError, ValueError):
        wpm = 0
    sid = str(session_id).strip()[:80] if session_id not in (None, "") else None
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO session_recaps (session_id, title, transcript, structured, duration_sec, wpm) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (sid, title, txt, _jsonb(st), dur, wpm),
        ).fetchone()
    return _recap_public(row)


def list_session_recaps(limit: int = 30) -> List[Dict[str, Any]]:
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 30), 100))
    except (TypeError, ValueError):
        lim = 30
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM session_recaps ORDER BY created_at DESC, id DESC LIMIT %s", (lim,)).fetchall()
    return [_recap_public(r) for r in rows if r]


def delete_session_recap(recap_id: Any) -> bool:
    _ensure_schema()
    if isinstance(recap_id, bool):
        return False
    try:
        rid = int(recap_id)
    except (TypeError, ValueError):
        return False
    if rid <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM session_recaps WHERE id = %s RETURNING id", (rid,)).fetchone()
            if row:
                try:
                    conn.execute("DELETE FROM review_items WHERE item_key LIKE %s", ("rc:%d:%%" % rid,))
                except Exception:
                    pass
    return bool(row)


# ── Local webhook endpoints ────────────────────────────────────────────────
def _clean_webhook_events(raw: Any) -> List[str]:
    if raw is None:
        return list(event_hub.DEFAULT_WEBHOOK_EVENTS)
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",") if x.strip()]
    if not isinstance(raw, list):
        raise ValueError("events must be a list of event names")
    out: List[str] = []
    for item in raw:
        name = str(item or "").strip()
        if not name:
            continue
        if name != "*" and name not in event_hub.EVENT_NAMES:
            raise ValueError("unknown webhook event: %s (allowed: %s or *)" % (name[:40], ", ".join(event_hub.EVENT_NAMES)))
        if name not in out:
            out.append(name)
        if len(out) >= 12:
            break
    if not out:
        raise ValueError("at least one webhook event is required")
    return out


def _clean_webhook_url(value: Any) -> str:
    return event_hub.validate_webhook_target(value)["url"]


def _webhook_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    events = row.get("events") if isinstance(row.get("events"), list) else []
    return {"id": int(row["id"]), "url": row.get("url") or "", "events": [str(e) for e in events],
            "secret_set": bool(row.get("secret")), "enabled": bool(row.get("enabled")),
            "created_at": _iso(row.get("created_at")), "updated_at": _iso(row.get("updated_at"))}


def list_webhooks(enabled_only: bool = False) -> List[Dict[str, Any]]:
    _ensure_schema()
    sql = "SELECT * FROM webhook_endpoints" + (" WHERE enabled = TRUE" if enabled_only else "") + " ORDER BY id ASC"
    with _connect() as conn:
        rows = conn.execute(sql).fetchall()
    return [_webhook_public(r) for r in rows]


def list_webhooks_with_secrets() -> List[Dict[str, Any]]:
    """Internal delivery view including secrets (never returned by HTTP/MCP)."""
    _ensure_schema()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM webhook_endpoints WHERE enabled = TRUE ORDER BY id ASC").fetchall()
    out = []
    for r in rows:
        pub = _webhook_public(r) or {}
        pub["secret"] = str(r.get("secret") or "")
        out.append(pub)
    return out


def add_webhook(url: Any, events: Any = None, secret: Any = "", enabled: bool = True) -> Dict[str, Any]:
    _ensure_schema()
    clean_url = _clean_webhook_url(url)
    clean_events = _clean_webhook_events(events)
    sec = str(secret or "")[:200]
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO webhook_endpoints (url, events, secret, enabled) VALUES (%s, %s, %s, %s) RETURNING *",
            (clean_url, _jsonb(clean_events), sec, enabled),
        ).fetchone()
        try:
            import central_scheduler
            central_scheduler.sync_webhook_schedules(conn)
        except Exception:
            pass
    return _webhook_public(row)


def update_webhook(webhook_id: Any, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    if isinstance(webhook_id, bool):
        raise ValueError("invalid webhook id")
    try:
        wid = int(webhook_id)
    except (TypeError, ValueError):
        raise ValueError("invalid webhook id")
    if wid <= 0 or not isinstance(fields, dict):
        raise ValueError("invalid webhook update")
    sets: List[str] = []
    params: List[Any] = []
    if "url" in fields:
        sets.append("url = %s"); params.append(_clean_webhook_url(fields["url"]))
    if "events" in fields:
        sets.append("events = %s"); params.append(_jsonb(_clean_webhook_events(fields["events"])))
    if "secret" in fields:
        sets.append("secret = %s"); params.append(str(fields.get("secret") or "")[:200])
    if "enabled" in fields:
        if not isinstance(fields["enabled"], bool):
            raise ValueError("enabled must be a boolean")
        sets.append("enabled = %s"); params.append(fields["enabled"])
    if not sets:
        raise ValueError("no webhook fields provided")
    with _connect() as conn:
        row = conn.execute(
            "UPDATE webhook_endpoints SET " + ", ".join(sets) + ", updated_at = now() WHERE id = %s RETURNING *",
            tuple(params) + (wid,),
        ).fetchone()
        if row:
            try:
                import central_scheduler
                central_scheduler.sync_webhook_schedules(conn)
            except Exception:
                pass
    return _webhook_public(row)


def delete_webhook(webhook_id: Any) -> bool:
    _ensure_schema()
    if isinstance(webhook_id, bool):
        return False
    try:
        wid = int(webhook_id)
    except (TypeError, ValueError):
        return False
    if wid <= 0:
        return False
    with _connect() as conn:
        row = conn.execute("DELETE FROM webhook_endpoints WHERE id = %s RETURNING id", (wid,)).fetchone()
        if row:
            try:
                import central_scheduler
                central_scheduler.sync_webhook_schedules(conn)
            except Exception:
                pass
    return bool(row)


# ── Vocabulary notebook with SRS ────────────────────────────────────────────
def list_vocabulary(limit: int = 300, *, due_only: bool = False, language: Optional[str] = None) -> Dict[str, Any]:
    """List saved vocabulary entries, due state and totals."""
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 300), 500))
    except (TypeError, ValueError):
        lim = 300
    when = _utc_now()
    where = []
    params: List[Any] = []
    if due_only:
        where.append("(due_at IS NULL OR due_at <= %s)")
        params.append(when)
    if language:
        where.append("lower(language) = %s")
        params.append(str(language).strip().lower()[:12])
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    sum_where: List[str] = []
    sum_params: List[Any] = [when]
    if due_only:
        sum_where.append("(due_at IS NULL OR due_at <= %s)")
        sum_params.append(when)
    if language:
        sum_where.append("lower(language) = %s")
        sum_params.append(str(language).strip().lower()[:12])
    sum_clause = (" WHERE " + " AND ".join(sum_where)) if sum_where else ""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM vocabulary_entries" + clause + " ORDER BY (due_at IS NULL OR due_at <= %s) DESC, due_at ASC, id DESC LIMIT %s",
            tuple(params) + (when, lim),
        ).fetchall()
        summary = conn.execute(
            "SELECT count(*) AS total, count(*) FILTER (WHERE due_at IS NULL OR due_at <= %s) AS due_now FROM vocabulary_entries" + sum_clause,
            tuple(sum_params),
        ).fetchone()
    entries = []
    for r in rows:
        pub = vocab.record_public(r)
        if pub is not None:
            due = r.get("due_at")
            pub["due"] = bool(due is None or (isinstance(due, datetime) and due <= when))
            entries.append(pub)
    return {"entries": entries, "total": int(summary.get("total") or 0) if summary else 0,
            "due_now": int(summary.get("due_now") or 0) if summary else 0}


def save_vocabulary(term: Any, meaning: Any = "", *, language: Any = "en", source: Any = "manual",
                    source_session_id: Any = None, source_message_id: Any = None, document_id: Any = None,
                    context: Any = "", push_review: bool = True, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Add/update one vocabulary entry. Missing meaning may be auto-glossed from nearby context.

    When the entry came from a chat reply (session + message present) and push_review is
    on, it is also pushed into review_items as a flashcard keyed v:<id> so the existing
    Learning Ledger can review it alongside other cards.
    """
    _ensure_schema()
    clean_term = vocab.clean_term(term)
    clean_meaning = vocab.clean_meaning(meaning)
    if not clean_meaning:
        clean_meaning = vocab.extract_gloss(clean_term, context)
    if not clean_meaning:
        raise ValueError("meaning is required (or pass context mentioning the term for auto-gloss)")
    lang = re.sub(r"[^A-Za-z-]", "", str(language or "en").strip().lower())[:12] or "en"
    src = str(source or "manual").strip().lower()[:20] or "manual"
    sid = None; mid = None
    if source_session_id not in (None, ""):
        sid = str(source_session_id).strip()[:80] or None
    if source_message_id not in (None, ""):
        if isinstance(source_message_id, bool):
            raise ValueError("source_message_id must be an integer")
        try:
            mid = int(source_message_id)
        except (TypeError, ValueError):
            raise ValueError("source_message_id must be an integer")
        if mid <= 0:
            raise ValueError("source_message_id must be positive")
    did = str(document_id).strip()[:80] if document_id not in (None, "") else None
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            if sid is not None:
                if not conn.execute("SELECT 1 FROM chat_sessions WHERE id = %s", (sid,)).fetchone():
                    raise ValueError("source_session_id was not found")
                if mid is not None and not conn.execute(
                    "SELECT 1 FROM messages WHERE id = %s AND session_id = %s", (mid, sid)
                ).fetchone():
                    raise ValueError("source_message_id does not belong to that session")
            existing = conn.execute(
                "SELECT * FROM vocabulary_entries WHERE lower(term) = lower(%s) AND lower(language) = lower(%s) LIMIT 1",
                (clean_term, lang),
            ).fetchone()
            if existing:
                row = conn.execute(
                    "UPDATE vocabulary_entries SET term = %s, meaning = %s, language = %s, source = %s, "
                    "source_session_id = COALESCE(%s, source_session_id), source_message_id = COALESCE(%s, source_message_id), "
                    "document_id = COALESCE(%s, document_id), updated_at = now() WHERE id = %s RETURNING *",
                    (clean_term, clean_meaning, lang, src, sid, mid, did, int(existing["id"])),
                ).fetchone()
            else:
                row = conn.execute(
                    "INSERT INTO vocabulary_entries (term, meaning, language, source, source_session_id, source_message_id, document_id, due_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                    (clean_term, clean_meaning, lang, src, sid, mid, did, when),
                ).fetchone()
            pushed = False
            linked_sid = row.get("source_session_id")
            linked_mid = row.get("source_message_id")
            if push_review and linked_sid and linked_mid:
                try:
                    # Nested transaction = SAVEPOINT: a failed review push must never poison
                    # the outer transaction and roll back the vocabulary save silently.
                    with conn.transaction():
                        conn.execute(
                            "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, topic, prompt, answer_text) "
                            "VALUES (%s, 'flashcard', %s, %s, 'Vocabulary', %s, %s) "
                            "ON CONFLICT (item_key) DO UPDATE SET prompt = EXCLUDED.prompt, answer_text = EXCLUDED.answer_text, "
                            "topic = EXCLUDED.topic, updated_at = now()",
                            ("v:%d" % int(row["id"]), str(linked_sid), int(linked_mid), clean_term, clean_meaning),
                        )
                    pushed = True
                except Exception as exc:
                    print("[vocab] review push skipped: %r" % (exc,), flush=True)
                    pushed = False
    pub = vocab.record_public(row)
    pub["pushed_review_item"] = pushed
    try:
        da = row.get("due_at")
        pub["due"] = bool(da is None or (isinstance(da, datetime) and da <= when))
    except Exception:
        pub["due"] = True
    return pub


def delete_vocabulary(entry_id: Any) -> bool:
    _ensure_schema()
    if isinstance(entry_id, bool):
        return False
    try:
        eid = int(entry_id)
    except (TypeError, ValueError):
        return False
    if eid <= 0:
        return False
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM vocabulary_entries WHERE id = %s RETURNING id", (eid,)).fetchone()
            if row:
                try:
                    conn.execute("DELETE FROM review_items WHERE item_key = %s", ("v:%d" % eid,))
                except Exception:
                    pass
    return bool(row)


def grade_vocabulary(entry_id: Any, grade: Any, elapsed_ms: Any = 0,
                     now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Grade a vocabulary card with the shared SM-2-lite scheduler; mirrors a linked review item."""
    _ensure_schema()
    grade = str(grade or "").strip().lower()
    if grade not in review_scheduler.GRADES:
        raise ValueError("grade must be one of again, hard, good, easy")
    if isinstance(entry_id, bool):
        raise ValueError("entry_id must be an integer")
    try:
        eid = int(entry_id)
    except (TypeError, ValueError):
        raise ValueError("entry_id must be an integer")
    if eid <= 0:
        raise ValueError("entry_id must be positive")
    ms = _clean_elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    with _connect() as conn:
        with conn.transaction():
            row = conn.execute("SELECT * FROM vocabulary_entries WHERE id = %s FOR UPDATE", (eid,)).fetchone()
            if row is None:
                return None
            linked = conn.execute("SELECT * FROM review_items WHERE item_key = %s FOR UPDATE", ("v:%d" % eid,)).fetchone()
            # The linked review item may have been studied in the review room; use whichever
            # copy has the fresher schedule so one side never overwrites the other's progress.
            base = row
            if linked is not None:
                l_rep = int(linked.get("reps") or 0); v_rep = int(row.get("reps") or 0)
                l_at = linked.get("last_reviewed_at"); v_at = row.get("last_reviewed_at")
                if l_rep > v_rep or (l_rep == v_rep and l_at is not None and (v_at is None or l_at >= v_at)):
                    base = linked
            new_state = review_scheduler.schedule({
                "interval_days": base.get("interval_days"), "ease": base.get("ease"),
                "reps": base.get("reps"), "lapses": base.get("lapses"), "streak": base.get("streak"),
            }, grade, now=when, deadline_at=_nearest_exam_deadline_at(conn, when))
            passed = grade in ("good", "easy")
            updated = conn.execute(
                "UPDATE vocabulary_entries SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, updated_at = now() WHERE id = %s RETURNING *",
                (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                 new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if passed else 0,
                 new_state["last_reviewed_at"], eid),
            ).fetchone()
            if linked:
                conn.execute(
                    "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, streak = %s, "
                    "last_grade = %s, last_result = %s, last_reviewed_at = %s, updated_at = now() WHERE id = %s",
                    (new_state["due_at"], new_state["interval_days"], new_state["ease"], new_state["reps"],
                     new_state["lapses"], new_state["streak"], new_state["last_grade"], 1 if passed else 0,
                     new_state["last_reviewed_at"], int(linked["id"])),
                )
                conn.execute(
                    "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, elapsed_ms, reviewed_at) "
                    "VALUES (%s, 'flashcard', %s, NULL, %s, %s, %s, %s)",
                    (int(linked["id"]), linked.get("source_session_id"), bool(passed), grade, ms, when),
                )
    pub = vocab.record_public(updated)
    try:
        da = updated.get("due_at")
        pub["due"] = bool(da is None or (isinstance(da, datetime) and da <= when))
    except Exception:
        pub["due"] = False
    return {"entry": pub, "grade": grade, "is_correct": bool(passed)}


# ── Gentle habits: Today's Three, streak, rhythm/schedule, focus sessions, weekly review ──
def _today_iso(day: Optional[Any] = None, now: Optional[datetime] = None, tz: Any = None) -> date:
    if day is None:
        return _utc_now(now).astimezone(tz if tz is not None else _learner_local_tz()).date()
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    return date.fromisoformat(str(day).strip())


def set_daily_task_done(task_key: Any, done: Any = True, day: Optional[Any] = None,
                        now: Optional[datetime] = None) -> Dict[str, Any]:
    """Tick or untick one Today's Three item for a local day."""
    _ensure_schema()
    key = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(task_key or ""))).strip()[:160]
    if not key:
        raise ValueError("task_key is required")
    if not isinstance(done, bool):
        raise ValueError("done must be a boolean")
    try:
        d = _today_iso(day, now)
    except ValueError:
        raise ValueError("day must be YYYY-MM-DD")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO daily_tasks (day, task_key, done, updated_at) VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (day, task_key) DO UPDATE SET done = EXCLUDED.done, updated_at = now() "
            "RETURNING day, task_key, done, updated_at",
            (d, key, done),
        ).fetchone()
    return {"day": d.isoformat(), "task_key": key, "done": bool(row.get("done")), "updated_at": _iso(row.get("updated_at"))}


def bump_daily_repick(day: Optional[Any] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Rotate weak-topic and curiosity picks for a day (re-pickable Today's Three)."""
    _ensure_schema()
    try:
        d = _today_iso(day, now)
    except ValueError:
        raise ValueError("day must be YYYY-MM-DD")
    with _connect() as conn:
        row = conn.execute(
            "INSERT INTO daily_state (day, repick_count, updated_at) VALUES (%s, 1, now()) "
            "ON CONFLICT (day) DO UPDATE SET repick_count = daily_state.repick_count + 1, updated_at = now() "
            "RETURNING day, repick_count",
            (d,),
        ).fetchone()
    return {"day": d.isoformat(), "repick_count": int(row.get("repick_count") or 0)}


def get_schedule_settings() -> Dict[str, Any]:
    """Stored schedule preferences used by the digest schedule and plan calendar blocks."""
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT digest_hour, digest_minute, plan_start_hour, updated_at FROM app_settings WHERE id = 1"
        ).fetchone()
    if not row:
        return {"digest_hour": habits.DEFAULT_DIGEST_HOUR, "digest_minute": habits.DEFAULT_DIGEST_MINUTE,
                "plan_start_hour": habits.DEFAULT_PLAN_START_HOUR, "updated_at": None}
    return {
        "digest_hour": int(row.get("digest_hour") if row.get("digest_hour") is not None else habits.DEFAULT_DIGEST_HOUR),
        "digest_minute": int(row.get("digest_minute") if row.get("digest_minute") is not None else habits.DEFAULT_DIGEST_MINUTE),
        "plan_start_hour": int(row.get("plan_start_hour") if row.get("plan_start_hour") is not None else habits.DEFAULT_PLAN_START_HOUR),
        "updated_at": _iso(row.get("updated_at")),
    }


def update_schedule_settings(fields: Any) -> Dict[str, Any]:
    """Validate and save digest hour/minute and plan calendar start hour."""
    _ensure_schema()
    if not isinstance(fields, dict):
        raise ValueError("schedule payload must be an object")
    cur = get_schedule_settings()
    out = {"digest_hour": cur["digest_hour"], "digest_minute": cur["digest_minute"],
           "plan_start_hour": cur["plan_start_hour"]}
    limits = {"digest_hour": (0, 23), "digest_minute": (0, 59), "plan_start_hour": (0, 23)}
    changed = False
    for key, (lo, hi) in limits.items():
        if key in fields and fields[key] is not None:
            val = fields[key]
            if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
                raise ValueError("%s must be an integer from %d to %d" % (key, lo, hi))
            out[key] = val
            changed = True
    if not changed:
        raise ValueError("no schedule fields provided")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO app_settings (id, digest_hour, digest_minute, plan_start_hour, updated_at) "
            "VALUES (1, %s, %s, %s, now()) ON CONFLICT (id) DO UPDATE SET digest_hour = EXCLUDED.digest_hour, "
            "digest_minute = EXCLUDED.digest_minute, plan_start_hour = EXCLUDED.plan_start_hour, updated_at = now()",
            (out["digest_hour"], out["digest_minute"], out["plan_start_hour"]),
        )
    return get_schedule_settings()


def study_rhythm(now: Optional[datetime] = None) -> Dict[str, Any]:
    """24-hour local study heatmap from recent chats, review attempts and focus sessions,
    plus an opt-in schedule suggestion based on the busiest hour."""
    _ensure_schema()
    when = _utc_now(now)
    since = when - timedelta(days=90)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT created_at AS ts FROM messages WHERE role = 'user' AND created_at >= %s AND created_at <= %s "
            "UNION ALL SELECT reviewed_at AS ts FROM review_attempts WHERE reviewed_at >= %s AND reviewed_at <= %s "
            "UNION ALL SELECT started_at AS ts FROM focus_sessions WHERE started_at >= %s AND started_at <= %s",
            (since, when, since, when, since, when),
        ).fetchall()
    timestamps = [r.get("ts") for r in rows if r.get("ts") is not None]
    sched = get_schedule_settings()
    summary = habits.rhythm_summary(
        timestamps, current_digest_hour=sched["digest_hour"], current_digest_minute=sched["digest_minute"],
        current_plan_start_hour=sched["plan_start_hour"], tz=_learner_local_tz())
    summary["settings"] = sched
    return summary


def _focus_public(row: Optional[Dict[str, Any]], plan_title: Optional[str] = None,
                  now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    started = row.get("started_at")
    ended = row.get("ended_at")
    elapsed = 0.0
    if isinstance(started, datetime):
        ref = ended if isinstance(ended, datetime) else _utc_now(now)
        try:
            elapsed = max(0.0, (ref - started).total_seconds())
        except Exception:
            elapsed = 0.0
    return {
        "id": int(row["id"]),
        "plan_item_id": int(row["plan_item_id"]) if row.get("plan_item_id") is not None else None,
        "plan_item_title": plan_title if plan_title is not None else row.get("plan_item_title"),
        "duration_min": int(row.get("duration_min") or 25),
        "started_at": _iso(started),
        "ended_at": _iso(ended),
        "completed": bool(row.get("completed")),
        "note": row.get("note") or "",
        "elapsed_sec": round(elapsed, 1),
        "active": ended is None,
    }


def start_focus_session(duration_min: Any = 25, plan_item_id: Any = None,
                        now: Optional[datetime] = None) -> Dict[str, Any]:
    """Start a calm count-up focus session (5, 10, 15, 25 or 50 minutes), optionally tied to a plan item."""
    _ensure_schema()
    if isinstance(duration_min, bool):
        raise ValueError("duration_min must be 5, 10, 15, 25 or 50")
    try:
        dur = int(duration_min if duration_min is not None else 25)
    except (TypeError, ValueError):
        raise ValueError("duration_min must be 5, 10, 15, 25 or 50")
    if dur not in (5, 10, 15, 25, 50):
        raise ValueError("duration_min must be 5, 10, 15, 25 or 50")
    pid = None
    if plan_item_id not in (None, "", 0):
        if isinstance(plan_item_id, bool):
            raise ValueError("invalid plan item id")
        try:
            pid = int(plan_item_id)
        except (TypeError, ValueError):
            raise ValueError("invalid plan item id")
        if pid <= 0:
            raise ValueError("invalid plan item id")
    when = _utc_now(now)
    with _connect() as conn:
        plan_title = None
        if pid is not None:
            prow = conn.execute("SELECT id, title FROM study_plan_items WHERE id = %s", (pid,)).fetchone()
            if not prow:
                raise ValueError("plan item not found")
            plan_title = prow.get("title") or ""
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (774123457,))
            conn.execute(
                "UPDATE focus_sessions SET ended_at = %s, completed = FALSE WHERE ended_at IS NULL AND started_at <= %s",
                (when, when),
            )
            row = conn.execute(
                "INSERT INTO focus_sessions (plan_item_id, duration_min, started_at) VALUES (%s, %s, %s) RETURNING *",
                (pid, dur, when),
            ).fetchone()
    out = _focus_public(row, plan_title=plan_title, now=when)
    if plan_title is not None and out is not None:
        out["plan_item_title"] = plan_title
    return out


def get_focus_session(session_id: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    try:
        sid = int(session_id)
    except (TypeError, ValueError):
        return None
    if isinstance(session_id, bool) or sid <= 0:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT f.*, p.title AS plan_item_title FROM focus_sessions f "
            "LEFT JOIN study_plan_items p ON p.id = f.plan_item_id WHERE f.id = %s",
            (sid,),
        ).fetchone()
    return _focus_public(row)


def active_focus_session(now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT f.*, p.title AS plan_item_title FROM focus_sessions f "
            "LEFT JOIN study_plan_items p ON p.id = f.plan_item_id WHERE f.ended_at IS NULL "
            "ORDER BY f.started_at DESC, f.id DESC LIMIT 1"
        ).fetchone()
    return _focus_public(row, now=now) if row else None


def get_focus_debrief(session_id: Any, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Deterministic session debrief: elapsed focus time plus review outcomes in that window."""
    _ensure_schema()
    try:
        sid = int(session_id)
    except (TypeError, ValueError):
        return None
    if isinstance(session_id, bool) or sid <= 0:
        return None
    when = _utc_now(now)
    with _connect() as conn:
        row = conn.execute(
            "SELECT f.*, p.title AS plan_item_title, p.done AS plan_item_done FROM focus_sessions f "
            "LEFT JOIN study_plan_items p ON p.id = f.plan_item_id WHERE f.id = %s",
            (sid,),
        ).fetchone()
        if not row:
            return None
        started = row.get("started_at")
        ended = row.get("ended_at") or when
        attempts = conn.execute(
            "SELECT ra.is_correct, ra.grade, ra.item_kind, ra.reviewed_at, ri.topic, ri.prompt "
            "FROM review_attempts ra LEFT JOIN review_items ri ON ri.id = ra.item_id "
            "WHERE ra.reviewed_at >= %s AND ra.reviewed_at <= %s ORDER BY ra.reviewed_at ASC, ra.id ASC",
            (started, ended),
        ).fetchall()
        user_msgs = conn.execute(
            "SELECT count(*) AS c FROM messages WHERE role = 'user' AND created_at >= %s AND created_at <= %s",
            (started, ended),
        ).fetchone()
    topics = set()
    missed_topics = set()
    correct = 0
    for a in attempts:
        topic = str(a.get("topic") or "").strip()
        if topic:
            topics.add(topic)
        ok = bool(a.get("is_correct")) or str(a.get("grade") or "") in ("good", "easy")
        if ok:
            correct += 1
        elif topic:
            missed_topics.add(topic)
    total = len(attempts)
    elapsed = 0.0
    if isinstance(started, datetime):
        try:
            elapsed = max(0.0, (ended - started).total_seconds())
        except Exception:
            elapsed = 0.0
    if total == 0:
        next_step = "Come back for one short review or quick check when you are ready."
    elif total > correct:
        next_step = "One of those did not stick yet. A short review tomorrow will help."
    elif user_msgs and int(user_msgs.get("c") or 0):
        next_step = "Nice focus. Keep the thread going with one follow-up question."
    else:
        next_step = "Nice focus. These ideas are ready for their next spaced review."
    pub = _focus_public(row, plan_title=row.get("plan_item_title"), now=when)
    return {
        "session": pub,
        "minutes": round(elapsed / 60.0, 1),
        "target_min": int(row.get("duration_min") or 25),
        "completed": bool(row.get("completed")),
        "review_attempts": total,
        "correct": correct,
        "accuracy": round(correct * 100.0 / total, 1) if total else None,
        "topics": sorted(topics)[:8],
        "missed_topics": sorted(missed_topics)[:5],
        "learner_messages": int(user_msgs.get("c") or 0) if user_msgs else 0,
        "plan_item_done": bool(row.get("plan_item_done")) if row.get("plan_item_done") is not None else None,
        "next_step": next_step,
        "note": row.get("note") or "",
    }


def end_focus_session(session_id: Any, note: Any = "", mark_plan_done: Any = False,
                      now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Finish a focus session and return its debrief. Calling it twice is safe."""
    _ensure_schema()
    pending = get_focus_session(session_id)
    if not pending:
        return None
    if not pending.get("active"):
        return get_focus_debrief(pending["id"], now=now)
    when = _utc_now(now)
    started = pending.get("started_at")
    try:
        started_dt = datetime.fromisoformat(str(started))
    except Exception:
        started_dt = when
    if started_dt.tzinfo is None:
        started_dt = started_dt.replace(tzinfo=timezone.utc)
    if when < started_dt:
        when = started_dt
    elapsed = (when - started_dt).total_seconds()
    completed = elapsed >= 0.9 * int(pending.get("duration_min") or 25) * 60
    clean_note = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(note or ""))).strip()[:500]
    if not isinstance(mark_plan_done, bool):
        mark_plan_done = False
    with _connect() as conn:
        conn.execute(
            "UPDATE focus_sessions SET ended_at = %s, completed = %s, note = %s WHERE id = %s AND ended_at IS NULL",
            (when, bool(completed), clean_note, pending["id"]),
        )
        if mark_plan_done and pending.get("plan_item_id"):
            conn.execute("UPDATE study_plan_items SET done = TRUE, updated_at = now() WHERE id = %s",
                         (pending["plan_item_id"],))
    return get_focus_debrief(pending["id"], now=when)


def _week_start_local(now: Optional[datetime] = None, tz: Any = None) -> date:
    d = _utc_now(now).astimezone(tz if tz is not None else _learner_local_tz()).date()
    return d - timedelta(days=d.weekday())


def weekly_missed_items(now: Optional[datetime] = None, limit: int = 12) -> List[Dict[str, Any]]:
    """Review items missed or rated hard in the last seven days, newest first."""
    _ensure_schema()
    when = _utc_now(now)
    since = when - timedelta(days=7)
    try:
        lim = max(1, min(int(limit or 12), 50))
    except (TypeError, ValueError):
        lim = 12
    with _connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (ra.item_id) ra.item_id, ra.item_kind, ra.is_correct, ra.grade, ra.reviewed_at, "
            "ri.topic, ri.prompt, ri.source_session_id, ri.source_message_id "
            "FROM review_attempts ra JOIN review_items ri ON ri.id = ra.item_id "
            "WHERE ra.reviewed_at >= %s AND ra.reviewed_at <= %s "
            "AND (ra.is_correct = FALSE OR ra.grade IN ('again', 'hard')) "
            "ORDER BY ra.item_id, ra.reviewed_at DESC, ra.id DESC",
            (since, when),
        ).fetchall()
        counts = conn.execute(
            "SELECT item_id, count(*) AS n FROM review_attempts WHERE reviewed_at >= %s AND reviewed_at <= %s "
            "AND (is_correct = FALSE OR grade IN ('again', 'hard')) GROUP BY item_id",
            (since, when),
        ).fetchall()
    miss_map = {int(c["item_id"]): int(c.get("n") or 0) for c in counts if c.get("item_id") is not None}
    items = []
    for r in rows:
        prompt = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(r.get("prompt") or ""))).strip()
        items.append({
            "item_id": int(r["item_id"]), "kind": "flashcard" if str(r.get("item_kind")) == "flashcard" else "quiz",
            "topic": str(r.get("topic") or "General")[:80],
            "prompt_preview": prompt[:160] or "Review item",
            "missed_count": int(miss_map.get(int(r["item_id"])) or 1),
            "last_reviewed_at": _iso(r.get("reviewed_at")),
            "source_session_id": r.get("source_session_id"),
            "source_message_id": r.get("source_message_id"),
        })
    items.sort(key=lambda x: str(x.get("last_reviewed_at") or ""), reverse=True)
    return items[:lim]


def _weekly_review_public(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "goal_space_id": int(row["goal_space_id"]) if row.get("goal_space_id") is not None else None,
        "week_start": _iso(row.get("week_start"))[:10] if row.get("week_start") is not None else None,
        "confidence": int(row.get("confidence") or 3),
        "reflection": row.get("reflection") or "",
        "missed_items": row.get("missed_items") if isinstance(row.get("missed_items"), list) else [],
        "plan_summary": row.get("plan_summary") if isinstance(row.get("plan_summary"), dict) else None,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def save_weekly_review(*, goal_space_id: Any = None, confidence: Any = 3, reflection: Any = "",
                       missed_items: Any = None, plan_summary: Any = None,
                       now: Optional[datetime] = None) -> Dict[str, Any]:
    """Create or update this week's weekly review ritual entry (optionally per goal space)."""
    _ensure_schema()
    if isinstance(confidence, bool):
        raise ValueError("confidence must be an integer from 1 to 5")
    try:
        conf = int(confidence if confidence is not None else 3)
    except (TypeError, ValueError):
        raise ValueError("confidence must be an integer from 1 to 5")
    if conf < 1 or conf > 5:
        raise ValueError("confidence must be an integer from 1 to 5")
    gid = None
    if goal_space_id not in (None, "", 0):
        if isinstance(goal_space_id, bool):
            raise ValueError("invalid goal space id")
        try:
            gid = int(goal_space_id)
        except (TypeError, ValueError):
            raise ValueError("invalid goal space id")
        if gid <= 0:
            raise ValueError("invalid goal space id")
        if not get_goal_space(gid):
            raise ValueError("goal space not found")
    note = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(reflection or ""))).strip()[:1200]
    missed = []
    for it in (missed_items or []):
        if isinstance(it, dict):
            missed.append({k: it.get(k) for k in ("item_id", "kind", "topic", "prompt_preview", "missed_count",
                                                  "last_reviewed_at", "source_session_id", "source_message_id")
                           if k in it})
        if len(missed) >= 20:
            break
    plan_sum = plan_summary if isinstance(plan_summary, dict) else None
    missed_clean = missed if missed_items is not None else None
    week_start = _week_start_local(now)
    import time as _time
    with _connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (774123458 + (week_start.toordinal() % 100000),))
            found = conn.execute(
                "SELECT id FROM weekly_reviews WHERE week_start = %s AND goal_space_id IS NOT DISTINCT FROM %s "
                "ORDER BY id DESC LIMIT 1",
                (week_start, gid),
            ).fetchone()
            if found:
                row = conn.execute(
                    "UPDATE weekly_reviews SET confidence = %s, reflection = %s, "
                    "missed_items = COALESCE(%s::jsonb, missed_items), "
                    "plan_summary = COALESCE(%s::jsonb, plan_summary), updated_at = now() WHERE id = %s RETURNING *",
                    (conf, note, _jsonb(missed_clean) if missed_clean is not None else None,
                     _jsonb(plan_sum) if plan_sum is not None else None, int(found["id"])),
                ).fetchone()
            else:
                row = conn.execute(
                    "INSERT INTO weekly_reviews (goal_space_id, week_start, confidence, reflection, missed_items, plan_summary) "
                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
                    (gid, week_start, conf, note, _jsonb(missed_clean if missed_clean is not None else []),
                     _jsonb(plan_sum) if plan_sum is not None else None),
                ).fetchone()
    return _weekly_review_public(row)


def get_weekly_review(goal_space_id: Any = None, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Latest saved weekly review for the current week (optionally filtered by goal space)."""
    _ensure_schema()
    gid = None
    if goal_space_id not in (None, "", 0):
        try:
            gid = int(goal_space_id)
        except (TypeError, ValueError):
            return None
    week_start = _week_start_local(now)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM weekly_reviews WHERE week_start = %s AND goal_space_id IS NOT DISTINCT FROM %s "
            "ORDER BY updated_at DESC, id DESC LIMIT 1",
            (week_start, gid),
        ).fetchone()
    return _weekly_review_public(row)


def digest(day: Optional[Any] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Deterministic Today digest: due reviews, today's study mix, loose ends."""
    _ensure_schema()
    when_utc = _utc_now(now)
    local_now = when_utc.astimezone(_learner_local_tz())
    if day is None:
        d = local_now.date()
    elif isinstance(day, datetime):
        d = day.date()
    elif isinstance(day, date):
        d = day
    elif isinstance(day, str):
        try:
            d = date.fromisoformat(day.strip())
        except ValueError:
            raise ValueError("date must be YYYY-MM-DD")
    else:
        raise ValueError("date must be YYYY-MM-DD")
    start, end = _day_bounds_utc(d, local_now)
    activity_rows: List[Any] = []
    repick_count = 0
    done_keys = set()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.session_id, m.turn_index, m.role, m.content, m.quiz, m.blocks, m.dictation, m.quiz_answer, "
            "m.quiz_answered_at, m.code_reviews, m.created_at, s.title AS session_title "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.created_at >= %s AND m.created_at < %s ORDER BY m.created_at ASC, m.id ASC",
            (start, end),
        ).fetchall()
        attempts = conn.execute(
            "SELECT ra.item_id, ra.item_kind, ra.is_correct, ra.grade, ra.elapsed_ms, ra.reviewed_at, ri.topic, ri.prompt "
            "FROM review_attempts ra LEFT JOIN review_items ri ON ri.id = ra.item_id "
            "WHERE ra.reviewed_at >= %s AND ra.reviewed_at < %s ORDER BY ra.reviewed_at ASC, ra.id ASC",
            (start, end),
        ).fetchall()
        # Loose ends: unanswered quizzes and wrong quizzes (newest first).
        loose_rows = conn.execute(
            "SELECT m.id, m.session_id, m.quiz, m.quiz_answer, m.created_at, s.title AS session_title "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.role = 'assistant' AND m.quiz IS NOT NULL AND jsonb_typeof(m.quiz) = 'object' "
            "ORDER BY m.created_at DESC, m.id DESC LIMIT 120"
        ).fetchall()
        cr_rows = conn.execute(
            "SELECT m.id, m.session_id, m.blocks, m.code_reviews, m.created_at, s.title AS session_title "
            "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE jsonb_typeof(m.code_reviews) = 'object' AND m.code_reviews <> '{}'::jsonb "
            "ORDER BY m.created_at DESC, m.id DESC LIMIT 80"
        ).fetchall()
        try:
            since_act = when_utc - timedelta(days=180)
            activity_rows = conn.execute(
                "SELECT created_at AS ts FROM messages WHERE created_at >= %s AND created_at <= %s "
                "UNION ALL SELECT reviewed_at AS ts FROM review_attempts WHERE reviewed_at >= %s AND reviewed_at <= %s "
                "UNION ALL SELECT started_at AS ts FROM focus_sessions WHERE started_at >= %s AND started_at <= %s",
                (since_act, when_utc, since_act, when_utc, since_act, when_utc),
            ).fetchall()
            repick_row = conn.execute("SELECT repick_count FROM daily_state WHERE day = %s", (d,)).fetchone()
            repick_count = int(repick_row.get("repick_count") or 0) if repick_row else 0
            done_keys = {str(r.get("task_key")) for r in conn.execute(
                "SELECT task_key FROM daily_tasks WHERE day = %s AND done = TRUE", (d,)).fetchall()}
        except Exception:
            activity_rows = []
    try:
        due_summary = review_summary(now=when_utc)
    except Exception:
        due_summary = {}
    sessions_map: Dict[str, Dict[str, Any]] = {}
    learner_messages = assistant_messages = 0
    study_by_type: Dict[str, int] = {}
    quiz_served = diagram_count = 0
    dict_turns = 0; dict_words = 0; dict_sec = 0.0; dict_wpms: List[int] = []
    for r in rows:
        sid = str(r.get("session_id") or "")
        if sid:
            ent = sessions_map.setdefault(sid, {"id": sid, "title": r.get("session_title") or "New chat", "messages": 0})
            ent["messages"] += 1
        role = r.get("role")
        if role == "user":
            learner_messages += 1
        elif role == "assistant":
            assistant_messages += 1
        if role == "assistant":
            if isinstance(r.get("quiz"), dict) and r.get("quiz"):
                quiz_served += 1
            if r.get("diagram"):
                diagram_count += 1
            blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
            for b in blocks:
                if isinstance(b, dict) and b.get("type"):
                    t = str(b["type"]).lower()
                    study_by_type[t] = study_by_type.get(t, 0) + 1
        dic = r.get("dictation") if isinstance(r.get("dictation"), dict) else None
        if dic:
            try:
                dict_turns += 1
                dict_words += int(dic.get("words") or 0)
                dict_sec += float(dic.get("audio_sec") or 0.0)
                if dic.get("wpm") is not None:
                    dict_wpms.append(int(round(float(dic.get("wpm")))))
            except (TypeError, ValueError):
                pass
    total_study_blocks = sum(study_by_type.values())
    study_blocks = {"total": total_study_blocks, "by_type": study_by_type, "quiz": quiz_served, "diagram": diagram_count}
    quiz_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "quiz"]
    flash_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "flashcard"]
    q_ans = len(quiz_attempts)
    q_correct = sum(1 for a in quiz_attempts if a.get("is_correct"))
    f_correct = sum(1 for a in flash_attempts if str(a.get("grade") or "") in ("good", "easy"))
    # Fallback to message quiz answers if attempts table has none for the day (legacy rows).
    if q_ans == 0:
        for r in rows:
            if r.get("role") == "assistant" and r.get("quiz_answered_at") is not None and isinstance(r.get("quiz"), dict):
                qa = r.get("quiz_answer")
                try:
                    if qa is not None and int(qa) == int(r["quiz"].get("answer")):
                        q_correct += 1
                    if qa is not None:
                        q_ans += 1
                except (TypeError, ValueError):
                    pass
    # Code reviews touched today (states in today's assistant rows).
    cr_today = {"solved": 0, "wrong": 0, "revealed": 0, "total": 0}
    for r in rows:
        if r.get("role") != "assistant":
            continue
        for st in clean_code_reviews(r.get("code_reviews")).values():
            status = str((st or {}).get("status") or "")
            cr_today["total"] += 1
            if status in cr_today:
                cr_today[status] += 1
    # Loose ends
    loose: List[Dict[str, Any]] = []
    for r in loose_rows:
        quiz = r.get("quiz") if isinstance(r.get("quiz"), dict) else None
        if not quiz:
            continue
        opts = quiz.get("options") if isinstance(quiz.get("options"), list) else []
        qa = r.get("quiz_answer")
        try:
            ans_idx = int(quiz.get("answer"))
        except (TypeError, ValueError):
            ans_idx = -1
        prompt = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(quiz.get("question") or ""))).strip()[:140]
        created = _iso(r.get("created_at"))
        if qa is None:
            loose.append({"kind": "unanswered_quiz", "session_id": r["session_id"], "session_title": r.get("session_title") or "New chat",
                          "message_id": int(r["id"]), "prompt_preview": prompt, "created_at": created})
        elif ans_idx >= 0 and int(qa) != ans_idx and len(loose) < 12:
            sel = str(opts[int(qa)]) if 0 <= int(qa) < len(opts) else ""
            right = str(opts[ans_idx]) if 0 <= ans_idx < len(opts) else ""
            loose.append({"kind": "wrong_quiz", "session_id": r["session_id"], "session_title": r.get("session_title") or "New chat",
                          "message_id": int(r["id"]), "prompt_preview": prompt, "selected_text": sel[:120],
                          "correct_text": right[:120], "created_at": created})
        if len(loose) >= 12:
            break
    for r in cr_rows:
        if len(loose) >= 12:
            break
        blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
        for bidx_s, st in clean_code_reviews(r.get("code_reviews")).items():
            if str((st or {}).get("status") or "") != "revealed":
                continue
            bidx = int(bidx_s)
            preview = ""
            if 0 <= bidx < len(blocks) and isinstance(blocks[bidx], dict):
                preview = str(blocks[bidx].get("title") or blocks[bidx].get("prompt") or "Code review")[:140]
            loose.append({"kind": "revealed_code_review", "session_id": r["session_id"],
                          "session_title": r.get("session_title") or "New chat", "message_id": int(r["id"]),
                          "prompt_preview": preview or "Code review", "created_at": _iso(r.get("created_at"))})
            break
    loose.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    loose = loose[:5]
    study_mix = [{"type": k, "count": v} for k, v in sorted(study_by_type.items(), key=lambda kv: (-kv[1], kv[0]))]
    due = {
        "due_now": int(due_summary.get("due_now") or 0), "due_reviews": int(due_summary.get("due_reviews") or 0),
        "new": int(due_summary.get("new") or 0), "next_due_at": due_summary.get("next_due_at"),
    }
    has_activity = bool(learner_messages or assistant_messages or q_ans or dict_turns or flash_attempts)
    enough_data = bool(q_ans or flash_attempts or len(rows) >= 2)
    today = {
        "sessions": list(sessions_map.values())[:10],
        "learner_messages": learner_messages, "assistant_messages": assistant_messages,
        "study_blocks": study_blocks, "study_mix": study_mix,
        "checks": {"answered": q_ans, "correct": q_correct, "wrong": max(0, q_ans - q_correct),
                   "accuracy": round(q_correct * 100.0 / q_ans, 1) if q_ans else None, "attempts": q_ans},
        "code_reviews": cr_today,
        "reviews": {"attempts": len(attempts), "quiz_attempts": len(quiz_attempts), "quiz_correct": q_correct,
                    "accuracy": round(q_correct * 100.0 / len(quiz_attempts), 1) if quiz_attempts else None,
                    "flashcards_graded": len(flash_attempts), "flashcard_recalls": f_correct},
        "dictation": {"turns": dict_turns, "spoken_sec": round(dict_sec, 1), "words": dict_words,
                      "avg_wpm": round(sum(dict_wpms) / len(dict_wpms)) if dict_wpms else None,
                      "best_wpm": max(dict_wpms) if dict_wpms else None},
    }
    if due["due_now"] > 0:
        next_step = "Review %d due item%s." % (due["due_now"], "" if due["due_now"] == 1 else "s")
    elif loose:
        next_step = "Tidy up one loose end from an earlier chat."
    elif has_activity:
        next_step = "Ask Zivo one follow-up question about what you studied today."
    else:
        next_step = "Ask Zivo a question or upload your notes to begin."
    active_dates = set()
    _local_tzinfo = local_now.tzinfo
    for r in activity_rows:
        ts = r.get("ts")
        if isinstance(ts, datetime):
            try:
                active_dates.add(ts.astimezone(_local_tzinfo).date().isoformat())
            except Exception:
                pass
    streak = habits.compute_streak(active_dates, d)
    try:
        mastery_topics = (mastery() or {}).get("topics") or []
    except Exception:
        mastery_topics = []
    trio = habits.today_three(d.isoformat(), due_now=due["due_now"], loose_ends=loose,
                              topics=mastery_topics, repick=repick_count)
    for _item in trio:
        _item["done"] = _item.get("key") in done_keys
    payload = {
        "date": d.isoformat(), "generated_at": _iso(when_utc), "timezone": _local_tz_name(local_now),
        "has_activity": has_activity, "enough_data": enough_data,
        "due": due, "today": today, "loose_ends": loose, "study_mix": study_mix,
        "next_step": next_step, "todays_three": trio, "streak": streak,
    }
    try:
        import growth_db as _growth_db
        payload = _growth_db.merge_digest_recap_loose_ends(payload, now=when_utc)
    except Exception:
        pass
    try:
        import lms_sync as _lms_sync
        payload['deadlines'] = _lms_sync.upcoming_deadlines(days=14, limit=5)
    except Exception:
        payload['deadlines'] = []
    return payload


def _trio_counts_for_day_conn(conn, day: date) -> Tuple[int, int]:
    """(done, total) for one local day's Today's Three items (shared by reports)."""
    state_row = None
    try:
        state_row = conn.execute("SELECT trio_keys FROM daily_state WHERE day = %s", (day,)).fetchone()
    except Exception:
        state_row = None
    keys: List[str] = []
    raw_keys = state_row.get("trio_keys") if state_row else None
    if isinstance(raw_keys, list):
        seen = set()
        for raw in raw_keys:
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
    task_rows = []
    try:
        task_rows = conn.execute("SELECT task_key, done FROM daily_tasks WHERE day = %s", (day,)).fetchall()
    except Exception:
        task_rows = []
    if keys:
        key_set = set(keys)
        done = sum(1 for row in task_rows if row.get("done") and str(row.get("task_key") or "") in key_set)
        total = len(keys)
    elif task_rows:
        total = 3
        done = min(total, sum(1 for row in task_rows if row.get("done")))
    else:
        return 0, 0
    return min(done, total), total


def _window_metrics(conn, start: datetime, end: datetime, local_now: datetime) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.role, m.quiz, m.quiz_answer, m.quiz_answered_at, m.blocks, m.dictation, "
        "m.code_reviews, m.created_at FROM messages m WHERE m.created_at >= %s AND m.created_at < %s ORDER BY m.created_at ASC",
        (start, end),
    ).fetchall()
    attempts = conn.execute(
        "SELECT ra.item_id, ra.item_kind, ra.is_correct, ra.grade, ra.reviewed_at, ra.session_id, ra.elapsed_ms "
        "FROM review_attempts ra WHERE ra.reviewed_at >= %s AND ra.reviewed_at < %s ORDER BY ra.reviewed_at ASC",
        (start, end),
    ).fetchall()
    sessions_set = set(); active_days = set()
    learner_msgs = assistant_msgs = 0
    blocks_total = 0; quiz_served = 0; quiz_answered = 0; quiz_correct = 0
    cr = {"solved": 0, "wrong": 0, "revealed": 0, "total": 0}
    spoken_turns = 0; spoken_sec = 0.0; spoken_words = 0; wpms: List[int] = []
    tz = local_now.tzinfo
    for r in rows:
        if r.get("session_id"):
            sessions_set.add(r["session_id"])
        ca = r.get("created_at")
        if isinstance(ca, datetime):
            try:
                active_days.add(ca.astimezone(tz).date().isoformat())
            except Exception:
                pass
        if r.get("role") == "user":
            learner_msgs += 1
        elif r.get("role") == "assistant":
            assistant_msgs += 1
            blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
            blocks_total += len([b for b in blocks if isinstance(b, dict)])
            if isinstance(r.get("quiz"), dict) and r.get("quiz"):
                quiz_served += 1
            for st in clean_code_reviews(r.get("code_reviews")).values():
                status = str((st or {}).get("status") or "")
                cr["total"] += 1
                if status in cr:
                    cr[status] += 1
        d = r.get("dictation") if isinstance(r.get("dictation"), dict) else None
        if d:
            try:
                spoken_turns += 1; spoken_words += int(d.get("words") or 0)
                spoken_sec += float(d.get("audio_sec") or 0.0)
                if d.get("wpm") is not None:
                    wpms.append(int(round(float(d.get("wpm")))))
            except (TypeError, ValueError):
                pass
    # Quiz answers: prefer messages.quiz_answered_at in window; fallback attempts for legacy rows.
    for r in rows:
        if r.get("role") == "assistant" and r.get("quiz_answered_at") is not None and isinstance(r.get("quiz"), dict):
            qa = r.get("quiz_answer")
            if qa is None:
                continue
            quiz_answered += 1
            try:
                if int(qa) == int(r["quiz"].get("answer")):
                    quiz_correct += 1
            except (TypeError, ValueError):
                pass
    quiz_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "quiz"]
    flash_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "flashcard"]
    rq_ans = len(quiz_attempts); rq_corr = sum(1 for a in quiz_attempts if a.get("is_correct"))
    f_recalls = sum(1 for a in flash_attempts if str(a.get("grade") or "") in ("good", "easy"))
    items_reviewed = len({int(a["item_id"]) for a in attempts if a.get("item_id") is not None})
    # Daily series in local dates.
    daily_map: Dict[str, Dict[str, Any]] = {}
    d0 = start.astimezone(tz).date()
    d1 = (end - timedelta(microseconds=1)).astimezone(tz).date()
    cur = d0
    while cur <= d1 and len(daily_map) < 400:
        daily_map[cur.isoformat()] = {"date": cur.isoformat(), "user_messages": 0, "assistant_messages": 0,
                                      "quiz_answered": 0, "quiz_correct": 0, "review_attempts": 0, "spoken_sec": 0.0,
                                      "focus_minutes": 0.0, "focus_sessions": 0, "plan_done": 0, "plan_due": 0,
                                      "three_done": 0, "three_total": 0}
        cur += timedelta(days=1)
    for r in rows:
        ca = r.get("created_at")
        if not isinstance(ca, datetime):
            continue
        key = ca.astimezone(tz).date().isoformat()
        if key not in daily_map:
            continue
        if r.get("role") == "user":
            daily_map[key]["user_messages"] += 1
        elif r.get("role") == "assistant":
            daily_map[key]["assistant_messages"] += 1
            if r.get("quiz_answered_at") is not None and r.get("quiz_answer") is not None and isinstance(r.get("quiz"), dict):
                daily_map[key]["quiz_answered"] += 1
                try:
                    if int(r["quiz_answer"]) == int(r["quiz"].get("answer")):
                        daily_map[key]["quiz_correct"] += 1
                except (TypeError, ValueError):
                    pass
        d = r.get("dictation") if isinstance(r.get("dictation"), dict) else None
        if d:
            try:
                daily_map[key]["spoken_sec"] = round(daily_map[key]["spoken_sec"] + float(d.get("audio_sec") or 0.0), 2)
            except (TypeError, ValueError):
                pass
    for a in attempts:
        ra = a.get("reviewed_at")
        if not isinstance(ra, datetime):
            continue
        key = ra.astimezone(tz).date().isoformat()
        if key in daily_map:
            daily_map[key]["review_attempts"] += 1
    # Focus sessions and minutes started in this window (running sessions count up to now).
    focus_rows = conn.execute(
        "SELECT started_at, ended_at FROM focus_sessions WHERE started_at >= %s AND started_at < %s",
        (start, end),
    ).fetchall()
    focus_sessions = 0
    focus_sec = 0.0
    for fr in focus_rows:
        fs = fr.get("started_at")
        if not isinstance(fs, datetime):
            continue
        focus_sessions += 1
        fe = fr.get("ended_at") if isinstance(fr.get("ended_at"), datetime) else local_now
        try:
            fsec = max(0.0, (fe - fs).total_seconds())
        except Exception:
            fsec = 0.0
        focus_sec += fsec
        try:
            fkey = fs.astimezone(tz).date().isoformat()
        except Exception:
            fkey = ""
        fbucket = daily_map.get(fkey)
        if fbucket is not None:
            fbucket["focus_sessions"] += 1
            fbucket["focus_minutes"] = round(fbucket["focus_minutes"] + fsec / 60.0, 1)
    focus_minutes = round(focus_sec / 60.0, 1)
    # Plan items due or completed in this window (date-bucketed like weekly follow-through).
    plan_rows = conn.execute(
        "SELECT due_date, starts_at, done, done_at, updated_at FROM study_plan_items "
        "WHERE (due_date >= %s AND due_date <= %s) "
        "OR (due_date IS NULL AND starts_at >= %s AND starts_at < %s) "
        "OR (done = TRUE AND COALESCE(done_at, updated_at) >= %s AND COALESCE(done_at, updated_at) < %s)",
        (d0, d1, start, end, start, end),
    ).fetchall()
    plan_due = 0
    plan_done = 0
    for pr in plan_rows:
        due_day = pr.get("due_date")
        if isinstance(due_day, datetime):
            due_day = due_day.date()
        if isinstance(due_day, date) and d0 <= due_day <= d1:
            plan_due += 1
            pbucket = daily_map.get(due_day.isoformat())
            if pbucket is not None:
                pbucket["plan_due"] += 1
        if pr.get("done"):
            done_ts = pr.get("done_at") or pr.get("updated_at")
            if isinstance(done_ts, datetime):
                try:
                    done_day = done_ts.astimezone(tz).date()
                    if d0 <= done_day <= d1:
                        plan_done += 1
                        pbucket = daily_map.get(done_day.isoformat())
                        if pbucket is not None:
                            pbucket["plan_done"] += 1
                except Exception:
                    pass
    plan_pct = round(min(100.0, plan_done * 100.0 / plan_due), 1) if plan_due else (100.0 if plan_done else None)
    three_done = 0
    three_total = 0
    _dcur = d0
    while _dcur <= d1 and len(daily_map) < 400:
        _td, _tt = _trio_counts_for_day_conn(conn, _dcur)
        three_done += _td
        three_total += _tt
        tbucket = daily_map.get(_dcur.isoformat())
        if tbucket is not None:
            tbucket["three_done"] = _td
            tbucket["three_total"] = _tt
        _dcur += timedelta(days=1)
    three_pct = round(three_done * 100.0 / three_total, 1) if three_total else None
    return {
        "from": d0.isoformat(), "to": d1.isoformat(), "active_days": len(active_days),
        "sessions": len(sessions_set), "messages": len(rows), "learner_messages": learner_msgs,
        "assistant_messages": assistant_msgs, "study_blocks": blocks_total,
        "quizzes_served": quiz_served, "quizzes_answered": quiz_answered, "quiz_correct": quiz_correct,
        "quiz_accuracy": round(quiz_correct * 100.0 / quiz_answered, 1) if quiz_answered else None,
        "review_attempts": len(attempts), "review_quiz_attempts": rq_ans, "review_quiz_correct": rq_corr,
        "review_accuracy": round(rq_corr * 100.0 / rq_ans, 1) if rq_ans else None,
        "flashcard_attempts": len(flash_attempts), "flashcard_recalls": f_recalls,
        "code_reviews_solved": cr["solved"], "code_reviews_wrong": cr["wrong"],
        "code_reviews_revealed": cr["revealed"], "code_reviews_total": cr["total"],
        "spoken_turns": spoken_turns, "spoken_sec": round(spoken_sec, 1), "spoken_words": spoken_words,
        "avg_wpm": round(sum(wpms) / len(wpms)) if wpms else None,
        "items_reviewed": items_reviewed,
        "focus_sessions": focus_sessions, "focus_minutes": focus_minutes,
        "plan_done": plan_done, "plan_due": plan_due, "plan_pct": plan_pct,
        "three_done": three_done, "three_total": three_total, "three_pct": three_pct,
        "enough_data": bool(quiz_answered or len(attempts) or spoken_turns),
        "daily": list(daily_map.values()),
    }


def progress_report(days: Optional[int] = None, *, date_from: Optional[str] = None, date_to: Optional[str] = None,
                    now: Optional[datetime] = None) -> Dict[str, Any]:
    """Progress report with 7/30/90-day windows, mastery, topics, daily series and denominators."""
    _ensure_schema()
    when_utc = _utc_now(now)
    local_now = when_utc.astimezone(_learner_local_tz())
    tz = local_now.tzinfo
    today = local_now.date()
    if date_from is not None or date_to is not None:
        try:
            d_from = date.fromisoformat(str(date_from)) if date_from else date.fromisoformat(str(date_to))
            d_to = date.fromisoformat(str(date_to)) if date_to else d_from
        except ValueError:
            raise ValueError("from and to must be YYYY-MM-DD")
        if d_from > d_to:
            raise ValueError("from must not be after to")
        if (d_to - d_from).days > 365:
            raise ValueError("date range is too large (max 366 days)")
        primary_days = (d_to - d_from).days + 1
        p_start = datetime.combine(d_from, dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        p_end = (datetime.combine(d_to, dt_time.min, tzinfo=tz) + timedelta(days=1)).astimezone(timezone.utc)
    else:
        try:
            n_days = int(7 if days is None else days)
        except (TypeError, ValueError):
            raise ValueError("days must be an integer")
        if isinstance(days, bool) or n_days < 1 or n_days > 366:
            raise ValueError("days must be between 1 and 366")
        primary_days = n_days
        p_start = datetime.combine(today - timedelta(days=n_days - 1), dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        p_end = (datetime.combine(today, dt_time.min, tzinfo=tz) + timedelta(days=1)).astimezone(timezone.utc)
    with _connect() as conn:
        windows: Dict[str, Any] = {}
        for w in (7, 30, 90):
            w_start = datetime.combine(today - timedelta(days=w - 1), dt_time.min, tzinfo=tz).astimezone(timezone.utc)
            w_end = (datetime.combine(today, dt_time.min, tzinfo=tz) + timedelta(days=1)).astimezone(timezone.utc)
            windows[str(w)] = _window_metrics(conn, w_start, w_end, local_now)
        primary = _window_metrics(conn, p_start, p_end, local_now)
        # Carry forward mastery-in-window counts from review_items updated in primary range.
        mastered_win = conn.execute(
            "SELECT count(*) AS c FROM review_items WHERE last_reviewed_at >= %s AND last_reviewed_at < %s AND reps >= 2 AND streak >= 2",
            (p_start, p_end),
        ).fetchone()["c"]
    try:
        sum_now = review_summary(now=when_utc)
        mast_now = mastery(now=when_utc)
    except Exception:
        sum_now = {}; mast_now = {"topics": [], "summary": {}}
    topics = []
    for t in (mast_now.get("topics") or []):
        if not isinstance(t, dict) or str(t.get("topic") or "").lower() in ("", "all topics"):
            continue
        topics.append({
            "topic": t.get("topic") or "General", "total": int(t.get("total") or 0),
            "quiz_attempts": int(t.get("quiz_attempts") or 0), "quiz_correct": int(t.get("quiz_correct") or 0),
            "quiz_accuracy": t.get("quiz_accuracy"), "flashcard_attempts": int(t.get("flashcard_attempts") or 0),
            "flashcard_recalls": int(t.get("flashcard_recalls") or 0),
            "mastered": int(t.get("mastered") or 0), "due": int(t.get("due") or 0),
            "learning": int(t.get("learning") or 0), "familiar": int(t.get("familiar") or 0),
        })
    # Attach primary window's mastery count.
    primary["items_mastered"] = int(mastered_win or 0)
    notes: List[str] = []
    if primary["quiz_accuracy"] is None:
        notes.append("Not enough quiz data yet in this range.")
    if primary["review_accuracy"] is None:
        notes.append("No review-room quiz attempts yet in this range.")
    if not primary["messages"]:
        notes.append("No messages in this range.")
    # Make daily series match the primary range if days != 7/30/90.
    if primary_days not in (7, 30, 90):
        windows["primary"] = primary
    return {
        "generated_at": _iso(when_utc), "timezone": _local_tz_name(local_now),
        "learner": {"name": (get_learner_profile() or {}).get("name") or ""},
        "range": {"from": primary["from"], "to": primary["to"], "days": primary_days},
        "windows": windows,
        "mastery_now": {
            "total_items": int(sum_now.get("total_items") or 0), "new": int(sum_now.get("new") or 0),
            "learning": int(sum_now.get("learning") or 0), "familiar": int(sum_now.get("familiar") or 0),
            "mastered": int(sum_now.get("mastered") or 0), "due_now": int(sum_now.get("due_now") or 0),
            "next_due_at": sum_now.get("next_due_at"),
        },
        "topics": topics,
        "daily": primary["daily"][-90:],
        "definitions": {
            "quiz_accuracy": "correct quiz answers divided by quizzes answered; unanswered checks are reported separately",
            "review_accuracy": "correct review-room quiz answers divided by review-room quiz attempts",
            "mastered": "items with a strong, stable review streak in the spaced-review ledger",
            "focus_minutes": "minutes logged in focus sessions that started in the window; a running session counts up to now",
            "plan_pct": "plan items marked done in the window divided by plan items due in the window",
            "three_pct": "Today's Three checkmarks ticked divided by the three daily items shown in the window",
        },
        "notes": notes,
    }


# ── Small helpers used by HTTP handlers ─────────────────────────────────────
def get_quiz_item_internal(*, message_id: Any = None, item_id: Any = None) -> Optional[Dict[str, Any]]:
    """Internal quiz review item incl. answer/options (for hint guard + prompt; never returned raw)."""
    _ensure_schema()
    with _connect() as conn:
        row = _resolve_quiz_item(conn, message_id=message_id, item_id=item_id)
        if not row:
            return None
        last = conn.execute(
            "SELECT selected FROM review_attempts WHERE item_id = %s AND selected IS NOT NULL ORDER BY id DESC LIMIT 1",
            (int(row["id"]),),
        ).fetchone()
    opts = row.get("options") if isinstance(row.get("options"), list) else []
    hints = row.get("hints") if isinstance(row.get("hints"), list) else []
    return {
        "id": int(row["id"]), "item_id": int(row["id"]),
        "question": str(row.get("prompt") or ""), "options": [str(o) for o in opts[:4]],
        "answer": int(row["answer"]) if row.get("answer") is not None else -1,
        "explanation": str(row.get("explanation") or ""), "topic": row.get("topic") or "General",
        "source_session_id": row.get("source_session_id"), "source_message_id": row.get("source_message_id"),
        "hints": [str(h or "") for h in hints], "wrong_pick": int(last["selected"]) if last and last.get("selected") is not None else None,
    }


def get_message_practice_block(session_id: str, message_id: Any, block_index: Any) -> Optional[Dict[str, Any]]:
    _ensure_schema()
    sid = str(session_id or "").strip()
    try:
        mid = int(message_id); bidx = int(block_index)
    except (TypeError, ValueError):
        return None
    if isinstance(message_id, bool) or isinstance(block_index, bool) or bidx < 0:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, blocks, practice_states FROM messages WHERE id = %s AND session_id = %s AND role = 'assistant'",
            (mid, sid),
        ).fetchone()
    if not row:
        return None
    blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
    if bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
        return None
    ps = row.get("practice_states") if isinstance(row.get("practice_states"), dict) else {}
    return {"block": blocks[bidx], "state": ps.get(str(bidx)), "block_index": bidx, "message_id": mid}


def export_anki_items(*, scope: str = "all", topic: Optional[str] = None, session_id: Optional[str] = None,
                      limit: int = 500) -> List[Dict[str, Any]]:
    """Collect flashcard + quiz cards from review_items and question_bank for Anki export."""
    _ensure_schema()
    try:
        lim = max(1, min(int(limit or 500), 2000))
    except (TypeError, ValueError):
        lim = 500
    scope = str(scope or "all").strip().lower()
    items: List[Dict[str, Any]] = []
    with _connect() as conn:
        if scope in ("all", "reviews", "review"):
            where = ["kind IN ('quiz', 'flashcard')"]
            params: List[Any] = []
            if topic:
                where.append("lower(topic) = lower(%s)"); params.append(str(topic)[:100])
            if session_id:
                where.append("source_session_id = %s"); params.append(str(session_id))
            rows = conn.execute(
                "SELECT kind, topic, prompt, options, answer, explanation, answer_text FROM review_items WHERE " + " AND ".join(where) +
                " ORDER BY id ASC LIMIT %s", tuple(params) + (lim,)
            ).fetchall()
            for r in rows:
                items.append({
                    "kind": r.get("kind") or "flashcard", "topic": r.get("topic") or "General",
                    "prompt": r.get("prompt") or "", "options": r.get("options"), "answer": r.get("answer"),
                    "explanation": r.get("explanation") or "", "answer_text": r.get("answer_text") or "",
                })
        if scope in ("all", "bank", "question_bank"):
            where_b = ["kind = 'quiz'"]
            params_b: List[Any] = []
            if topic:
                where_b.append("lower(topic) = lower(%s)"); params_b.append(str(topic)[:100])
            rows_b = conn.execute(
                "SELECT kind, topic, prompt, options, answer, explanation FROM question_bank WHERE " + " AND ".join(where_b) +
                " ORDER BY id ASC LIMIT %s", tuple(params_b) + (lim,)
            ).fetchall()
            for r in rows_b:
                items.append({
                    "kind": "quiz", "topic": r.get("topic") or "General", "prompt": r.get("prompt") or "",
                    "options": r.get("options"), "answer": r.get("answer"), "explanation": r.get("explanation") or "",
                })
    return items[:lim]

if __name__ == "__main__":
    import json
    import sys
    args = sys.argv[1:]
    cmd = args[0] if args else "init"
    rest = args[1:]
    def _flag(name):
        return name in rest
    def _opt(name, default=None):
        if name in rest:
            idx = rest.index(name)
            if idx + 1 < len(rest):
                return rest[idx + 1]
        return default
    if cmd == "init":
        print(json.dumps(init_db(force=True), indent=2))
    elif cmd == "health":
        print(json.dumps(health(), indent=2))
    elif cmd == "sessions":
        print(json.dumps(list_sessions(), indent=2))
    elif cmd == "documents":
        print(json.dumps(list_documents(limit=200), indent=2))
    elif cmd == "backup":
        out = _opt("--out")
        out_dir = _opt("--out-dir")
        try:
            info = write_backup(out, out_dir=out_dir)
            if _flag("--json"):
                print(json.dumps(info, indent=2))
            else:
                print("Backup written: %s" % info.get("path"))
                print("Created: %s  Bytes: %s  Verified: %s" % (info.get("created_at"), info.get("archive_bytes"), info.get("verified")))
                print("Counts: " + ", ".join("%s=%s" % (k, v) for k, v in (info.get("counts") or {}).items()))
            sys.exit(0)
        except Exception as exc:
            print("Backup failed: %s" % str(exc)[:300], file=sys.stderr)
            sys.exit(1)
    elif cmd == "verify":
        path = rest[0] if rest else None
        if not path:
            print("usage: history_db.py verify <archive.zivo.tar.gz>", file=sys.stderr); sys.exit(2)
        try:
            info = verify_backup(path)
            print(json.dumps(info, indent=2)); sys.exit(0)
        except Exception as exc:
            print("Verification failed: %s" % str(exc)[:300], file=sys.stderr); sys.exit(1)
    elif cmd == "restore":
        path = rest[0] if rest and not rest[0].startswith("--") else None
        merge = _flag("--merge")
        if not path:
            print("usage: history_db.py restore <archive.zivo.tar.gz> [--merge] [--yes] [--no-pre-snapshot]", file=sys.stderr); sys.exit(2)
        try:
            if _flag("--dry-run"):
                manifest = verify_backup(path)
                print(json.dumps({"ok": True, "dry_run": True, "mode": "merge" if merge else "replace",
                                  "counts": manifest.get("counts") or {}, "created_at": manifest.get("created_at"),
                                  "schema_version": manifest.get("schema_version")}, indent=2)); sys.exit(0)
            if not merge and not _flag("--yes"):
                print("Refusing to replace all data without --yes (or use --merge).", file=sys.stderr); sys.exit(2)
            out = restore_backup(path, merge=merge, no_pre_snapshot=_flag("--no-pre-snapshot"), pre_snapshot_dir=_opt("--pre-snapshot-dir"))
            print(json.dumps(out, indent=2)); sys.exit(0)
        except Exception as exc:
            print("Restore failed: %s" % str(exc)[:300], file=sys.stderr); sys.exit(1)
    elif cmd == "export":
        fmt = (_opt("--format", "json") or "json").strip().lower()
        out = _opt("--out")
        sid = _opt("--session")
        try:
            exp = export_all(session_id=sid)
            if fmt in ("md", "markdown"):
                body = export_markdown(exp)
            elif fmt == "json":
                body = json.dumps(exp, ensure_ascii=False, indent=2)
            else:
                print("format must be json or md", file=sys.stderr); sys.exit(2)
            if out:
                from pathlib import Path as _P
                _P(out).write_text(body, encoding="utf-8")
                print("Export written: %s" % out)
            else:
                print(body)
            sys.exit(0)
        except Exception as exc:
            print("Export failed: %s" % str(exc)[:300], file=sys.stderr); sys.exit(1)
    elif cmd == "retention":
        if "--days" in rest:
            try:
                if not _flag("--yes"):
                    # allow quick set when explicit --days is given; prints result
                    pass
                print(json.dumps(set_retention(int(_opt("--days"))), indent=2)); sys.exit(0)
            except Exception as exc:
                print("Retention update failed: %s" % str(exc)[:200], file=sys.stderr); sys.exit(1)
        print(json.dumps(get_retention(), indent=2))
    elif cmd == "prune":
        days_raw = _opt("--days")
        try:
            days = int(days_raw) if days_raw is not None else None
            if _flag("--dry-run"):
                cur = get_retention()["history_days"] if days is None else days
                print(json.dumps({"ok": True, "dry_run": True, "history_days": cur}, indent=2)); sys.exit(0)
            res = prune_history(days)
            print(json.dumps(res, indent=2)); sys.exit(0)
        except Exception as exc:
            print("Prune failed: %s" % str(exc)[:200], file=sys.stderr); sys.exit(1)
    elif cmd == "digest":
        try:
            import progress_report as _pr
            d = digest(_opt("--date"))
            print(json.dumps(d, indent=2) if _flag("--json") else _pr.format_digest_text(d))
            sys.exit(0)
        except Exception as exc:
            print("Digest failed: %s" % str(exc)[:200], file=sys.stderr); sys.exit(1)
    else:
        print("usage: history_db.py [init|health|sessions|documents|backup|verify|restore|export|retention|prune|digest]")
        sys.exit(2)
