"""Public catalog schema for the MCQ Machine (shared content, global, no learner PII)."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0032'
down_revision = 'p0031'
branch_labels = None
depends_on = None

_STATEMENTS = (
    'CREATE SCHEMA IF NOT EXISTS catalog',
    """
    CREATE TABLE IF NOT EXISTS catalog.subjects (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        ord INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS catalog.exams (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'exam',
        description TEXT NOT NULL DEFAULT '',
        ord INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS catalog.exam_subjects (
        exam_id BIGINT NOT NULL REFERENCES catalog.exams(id) ON DELETE CASCADE,
        subject_id BIGINT NOT NULL REFERENCES catalog.subjects(id) ON DELETE CASCADE,
        weight INTEGER NOT NULL DEFAULT 1,
        ord INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (exam_id, subject_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS catalog.topics (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        subject_id BIGINT NOT NULL REFERENCES catalog.subjects(id) ON DELETE CASCADE,
        parent_id BIGINT REFERENCES catalog.topics(id) ON DELETE SET NULL,
        scope_summary TEXT NOT NULL DEFAULT '',
        aliases JSONB NOT NULL DEFAULT '[]'::jsonb,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('provisional', 'active', 'merged')),
        ord INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    'CREATE INDEX IF NOT EXISTS idx_catalog_topics_subject ON catalog.topics (subject_id, ord, id)',
    'CREATE INDEX IF NOT EXISTS idx_catalog_topics_parent ON catalog.topics (parent_id, id)',
    """
    CREATE TABLE IF NOT EXISTS catalog.items (
        id BIGSERIAL PRIMARY KEY,
        fingerprint TEXT NOT NULL UNIQUE,
        topic_id BIGINT NOT NULL REFERENCES catalog.topics(id) ON DELETE RESTRICT,
        format TEXT NOT NULL DEFAULT 'single_best',
        stem TEXT NOT NULL,
        options JSONB NOT NULL DEFAULT '[]'::jsonb,
        answer_idx SMALLINT NOT NULL CHECK (answer_idx BETWEEN 0 AND 3),
        explanation JSONB NOT NULL DEFAULT '{}'::jsonb,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        source_ref JSONB NOT NULL DEFAULT '{}'::jsonb,
        difficulty TEXT NOT NULL DEFAULT 'medium',
        cognitive TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT 'en',
        status TEXT NOT NULL DEFAULT 'approved'
            CHECK (status IN ('draft', 'approved', 'quarantined', 'retired')),
        quality SMALLINT NOT NULL DEFAULT 80,
        as_of_date DATE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    'CREATE INDEX IF NOT EXISTS idx_catalog_items_pool ON catalog.items (topic_id, status, id) WHERE status = \'approved\'',
    'CREATE INDEX IF NOT EXISTS idx_catalog_items_topic_format ON catalog.items (topic_id, format, status)',
    'CREATE INDEX IF NOT EXISTS idx_catalog_items_status ON catalog.items (status, id)',
    """
    CREATE TABLE IF NOT EXISTS catalog.item_reports (
        id BIGSERIAL PRIMARY KEY,
        item_id BIGINT NOT NULL REFERENCES catalog.items(id) ON DELETE CASCADE,
        reason_code TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        reporter_ref TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'open'
            CHECK (status IN ('open', 'confirmed', 'reviewed', 'dismissed')),
        resolution TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        resolved_at TIMESTAMPTZ
    )
    """,
    'CREATE INDEX IF NOT EXISTS idx_catalog_item_reports_item ON catalog.item_reports (item_id, id DESC)',
    'CREATE INDEX IF NOT EXISTS idx_catalog_item_reports_status ON catalog.item_reports (status, id)',
    """
    CREATE TABLE IF NOT EXISTS catalog.item_events (
        id BIGSERIAL PRIMARY KEY,
        item_id BIGINT NOT NULL REFERENCES catalog.items(id) ON DELETE CASCADE,
        session_ref UUID,
        correct BOOLEAN NOT NULL,
        elapsed_ms INTEGER NOT NULL DEFAULT 0,
        aggregated_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_item_events_pending ON catalog.item_events (id) WHERE aggregated_at IS NULL",
    """
    CREATE TABLE IF NOT EXISTS catalog.item_stats (
        item_id BIGINT PRIMARY KEY REFERENCES catalog.items(id) ON DELETE CASCADE,
        attempts BIGINT NOT NULL DEFAULT 0,
        correct BIGINT NOT NULL DEFAULT 0,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS catalog.agent_tasks (
        id BIGSERIAL PRIMARY KEY,
        kind TEXT NOT NULL,
        target JSONB NOT NULL DEFAULT '{}'::jsonb,
        priority INTEGER NOT NULL DEFAULT 50,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'submitted', 'running', 'done', 'failed')),
        dedupe_key TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        last_error TEXT NOT NULL DEFAULT '',
        result JSONB NOT NULL DEFAULT '{}'::jsonb,
        available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_catalog_agent_tasks_active ON catalog.agent_tasks (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'submitted', 'running')",
    'CREATE INDEX IF NOT EXISTS idx_catalog_agent_tasks_due ON catalog.agent_tasks (status, priority DESC, id)',
    """
    CREATE TABLE IF NOT EXISTS catalog.pipeline_heartbeats (
        pipeline TEXT PRIMARY KEY,
        last_ok_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        detail JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS catalog.topic_requests (
        id BIGSERIAL PRIMARY KEY,
        query TEXT NOT NULL DEFAULT '',
        scope JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
