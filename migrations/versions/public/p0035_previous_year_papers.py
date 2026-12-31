"""Previous-year question paper crawler tables for the MCQ catalog."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0035'
down_revision = 'p0034'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.previous_year_papers (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        exam_slug TEXT NOT NULL,
        exam_title TEXT NOT NULL DEFAULT '',
        exam_category TEXT NOT NULL DEFAULT '',
        year INTEGER NOT NULL,
        paper_title TEXT NOT NULL DEFAULT '',
        paper_code TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL DEFAULT '',
        source_site TEXT NOT NULL DEFAULT '',
        source_kind TEXT NOT NULL DEFAULT 'html',
        answer_key_url TEXT NOT NULL DEFAULT '',
        checksum TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'discovered'
            CHECK (status IN ('discovered', 'parsed', 'needs_key', 'published', 'failed')),
        item_count INTEGER NOT NULL DEFAULT 0,
        question_count INTEGER NOT NULL DEFAULT 0,
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        last_error TEXT NOT NULL DEFAULT '',
        first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        fetched_at TIMESTAMPTZ,
        last_crawled_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_papers_exam_year ON catalog.previous_year_papers (exam_slug, year DESC, id)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_papers_status ON catalog.previous_year_papers (status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_papers_checksum ON catalog.previous_year_papers (checksum) WHERE checksum <> ''",
    """
    CREATE TABLE IF NOT EXISTS catalog.paper_sources (
        id BIGSERIAL PRIMARY KEY,
        url TEXT NOT NULL UNIQUE,
        canonical_url TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'paper'
            CHECK (kind IN ('paper', 'answer_key', 'index')),
        exam_slug TEXT NOT NULL DEFAULT '',
        year INTEGER,
        title TEXT NOT NULL DEFAULT '',
        parent_url TEXT NOT NULL DEFAULT '',
        depth INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'fetched', 'duplicate', 'rejected', 'failed')),
        priority INTEGER NOT NULL DEFAULT 50,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3,
        last_error TEXT NOT NULL DEFAULT '',
        next_check_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_paper_sources_due ON catalog.paper_sources (status, next_check_at, priority DESC, id)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_paper_sources_exam ON catalog.paper_sources (exam_slug, year)",
    """
    CREATE TABLE IF NOT EXISTS catalog.paper_queries (
        id BIGSERIAL PRIMARY KEY,
        query TEXT NOT NULL UNIQUE,
        exam_slug TEXT NOT NULL DEFAULT '',
        year INTEGER,
        template TEXT NOT NULL DEFAULT 'search',
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'running', 'done', 'failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT NOT NULL DEFAULT '',
        discovered INTEGER NOT NULL DEFAULT 0,
        last_run_at TIMESTAMPTZ,
        next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_paper_queries_due ON catalog.paper_queries (next_run_at, attempts, id)",
    """
    CREATE TABLE IF NOT EXISTS catalog.paper_answer_keys (
        id BIGSERIAL PRIMARY KEY,
        exam_slug TEXT NOT NULL,
        year INTEGER NOT NULL,
        source_url TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL DEFAULT '',
        answers JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_paper_answer_keys_exam_year ON catalog.paper_answer_keys (exam_slug, year, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_catalog_items_paper_slug ON catalog.items ((source_ref->>'paper_slug')) WHERE source_ref->>'kind' = 'previous_year'",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
