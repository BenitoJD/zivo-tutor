"""Tenant schema prep tables: endless MCQ sessions, no-repeat ledger and per-learner reports."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0031'
down_revision = 't0030'
branch_labels = None
depends_on = None

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS prep_sessions (
        id UUID PRIMARY KEY,
        scope JSONB NOT NULL DEFAULT '{}'::jsonb,
        scope_kind TEXT NOT NULL DEFAULT 'mixed',
        title TEXT NOT NULL DEFAULT '',
        exam_slug TEXT NOT NULL DEFAULT '',
        subject_id BIGINT,
        topic_id BIGINT,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'ended')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        last_active_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        ended_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_prep_sessions_active ON prep_sessions (status, last_active_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS prep_session_items (
        id BIGSERIAL PRIMARY KEY,
        session_id UUID NOT NULL REFERENCES prep_sessions(id) ON DELETE CASCADE,
        ord INTEGER NOT NULL,
        catalog_item_id BIGINT NOT NULL,
        option_order JSONB NOT NULL DEFAULT '[0, 1, 2, 3]'::jsonb,
        correct_display_idx SMALLINT NOT NULL CHECK (correct_display_idx BETWEEN 0 AND 3),
        served_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        response_idx SMALLINT CHECK (response_idx BETWEEN 0 AND 3),
        correct BOOLEAN,
        answered_at TIMESTAMPTZ,
        elapsed_ms INTEGER,
        UNIQUE (session_id, ord)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_prep_session_items_unanswered ON prep_session_items (session_id, ord) WHERE answered_at IS NULL",
    """
    CREATE TABLE IF NOT EXISTS prep_item_history (
        catalog_item_id BIGINT PRIMARY KEY,
        session_id UUID REFERENCES prep_sessions(id) ON DELETE SET NULL,
        state TEXT NOT NULL DEFAULT 'served' CHECK (state IN ('served', 'answered')),
        served_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        answered_at TIMESTAMPTZ,
        correct BOOLEAN,
        wrong_count INTEGER NOT NULL DEFAULT 0,
        correct_count INTEGER NOT NULL DEFAULT 0,
        last_response SMALLINT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_prep_item_history_wrong ON prep_item_history (wrong_count, catalog_item_id) WHERE wrong_count > 0",
    "CREATE INDEX IF NOT EXISTS idx_prep_item_history_session ON prep_item_history (session_id)",
    """
    CREATE TABLE IF NOT EXISTS prep_reports (
        id BIGSERIAL PRIMARY KEY,
        catalog_report_id BIGINT,
        catalog_item_id BIGINT NOT NULL,
        session_id UUID REFERENCES prep_sessions(id) ON DELETE SET NULL,
        reason_code TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_prep_reports_item ON prep_reports (catalog_item_id, created_at DESC)",
)


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
