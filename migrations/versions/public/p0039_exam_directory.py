"""India exam directory, discovered exams and syllabus analysis storage."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0039'
down_revision = 'p0038'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS catalog.exam_directory (
        id BIGSERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'exam',
        description TEXT NOT NULL DEFAULT '',
        aliases JSONB NOT NULL DEFAULT '[]'::jsonb,
        subjects JSONB NOT NULL DEFAULT '[]'::jsonb,
        official_domains JSONB NOT NULL DEFAULT '[]'::jsonb,
        profile_id TEXT NOT NULL DEFAULT 'custom',
        language TEXT NOT NULL DEFAULT 'en',
        source TEXT NOT NULL DEFAULT 'curated',
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('candidate', 'active', 'disabled')),
        seen_count INTEGER NOT NULL DEFAULT 1,
        confidence INTEGER NOT NULL DEFAULT 100,
        priority INTEGER NOT NULL DEFAULT 50,
        years_back INTEGER NOT NULL DEFAULT 4,
        evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_exam_directory_status ON catalog.exam_directory (status, source, priority DESC)",
    "CREATE INDEX IF NOT EXISTS idx_exam_directory_category ON catalog.exam_directory (category, title)",
    """
    CREATE TABLE IF NOT EXISTS catalog.exam_syllabi (
        id BIGSERIAL PRIMARY KEY,
        exam_slug TEXT NOT NULL,
        source_url TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL DEFAULT '',
        sections JSONB NOT NULL DEFAULT '[]'::jsonb,
        keywords JSONB NOT NULL DEFAULT '[]'::jsonb,
        subject_hints JSONB NOT NULL DEFAULT '{}'::jsonb,
        checksum TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT 'en',
        active BOOLEAN NOT NULL DEFAULT TRUE,
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (exam_slug, source_url)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_exam_syllabi_exam ON catalog.exam_syllabi (exam_slug, active, updated_at DESC)",
    "ALTER TABLE catalog.paper_sources DROP CONSTRAINT IF EXISTS paper_sources_kind_check",
    "ALTER TABLE catalog.paper_sources ADD CONSTRAINT paper_sources_kind_check "
    "CHECK (kind IN ('paper', 'answer_key', 'index', 'syllabus'))",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
