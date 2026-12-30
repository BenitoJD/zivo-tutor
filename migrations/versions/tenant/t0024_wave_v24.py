"""Tenant schema wave v24 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0024'
down_revision = 't0023'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS audiobooks (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 "            title TEXT NOT NULL DEFAULT 'Audiobook',\n"
 "            author TEXT NOT NULL DEFAULT '',\n"
 "            source_kind TEXT NOT NULL DEFAULT 'text' CHECK (source_kind IN "
 "('document','text','upload')),\n"
 "            source_ref TEXT NOT NULL DEFAULT '',\n"
 "            source_label TEXT NOT NULL DEFAULT '',\n"
 "            mode TEXT NOT NULL DEFAULT 'verbatim' CHECK (mode IN ('verbatim','study')),\n"
 "            language TEXT NOT NULL DEFAULT 'en',\n"
 "            voice TEXT NOT NULL DEFAULT '',\n"
 "            status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN "
 "('queued','preparing','synthesizing','ready','failed','cancelled')),\n"
 "            error TEXT NOT NULL DEFAULT '',\n"
 "            job_id TEXT NOT NULL DEFAULT '',\n"
 '            total_chapters INTEGER NOT NULL DEFAULT 0,\n'
 '            ready_chapters INTEGER NOT NULL DEFAULT 0,\n'
 '            chars INTEGER NOT NULL DEFAULT 0,\n'
 '            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            progress SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),\n'
 '            position_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 '            chapter_index INTEGER NOT NULL DEFAULT 0,\n'
 "            meta JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            completed_at TIMESTAMPTZ\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_audiobooks_updated ON audiobooks (updated_at DESC, id DESC)',
 'CREATE INDEX IF NOT EXISTS idx_audiobooks_status ON audiobooks (status)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS audiobook_chapters (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            audiobook_id BIGINT NOT NULL REFERENCES audiobooks(id) ON DELETE CASCADE,\n'
 '            idx INTEGER NOT NULL,\n'
 "            title TEXT NOT NULL DEFAULT '',\n"
 "            source_text TEXT NOT NULL DEFAULT '',\n"
 "            narration_text TEXT NOT NULL DEFAULT '',\n"
 "            study JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN "
 "('pending','adapting','synthesizing','ready','failed')),\n"
 "            error TEXT NOT NULL DEFAULT '',\n"
 '            duration_sec DOUBLE PRECISION NOT NULL DEFAULT 0,\n'
 "            audio_file TEXT NOT NULL DEFAULT '',\n"
 "            mime TEXT NOT NULL DEFAULT '',\n"
 '            bytes BIGINT NOT NULL DEFAULT 0,\n'
 '            chars INTEGER NOT NULL DEFAULT 0,\n'
 "            segments JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            completed_at TIMESTAMPTZ,\n'
 '            UNIQUE (audiobook_id, idx)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_audiobook_chapters_book ON audiobook_chapters (audiobook_id, idx)',
 'CREATE INDEX IF NOT EXISTS idx_audiobook_chapters_status ON audiobook_chapters (status)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
