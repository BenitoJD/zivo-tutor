"""Tenant schema wave v22 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0022'
down_revision = 't0021'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS document_structures (\n'
 '            document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,\n'
 '            text_sha256 CHAR(64) NOT NULL,\n'
 '            map_version SMALLINT NOT NULL DEFAULT 1,\n'
 "            structure JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS job_id TEXT',
 'ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS request_key TEXT',
 "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS exam_profile TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS difficulty TEXT NOT NULL DEFAULT 'standard'",
 "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS scope JSONB NOT NULL DEFAULT '{}'::jsonb",
 "ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS meta JSONB NOT NULL DEFAULT '{}'::jsonb",
 'ALTER TABLE quiz_packs ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_quiz_packs_request_key ON quiz_packs (request_key) WHERE '
 'request_key IS NOT NULL',
 'CREATE INDEX IF NOT EXISTS idx_quiz_packs_job_id ON quiz_packs (job_id) WHERE job_id IS NOT NULL',
 "ALTER TABLE question_bank ADD COLUMN IF NOT EXISTS provenance JSONB NOT NULL DEFAULT '{}'::jsonb",
 'CREATE INDEX IF NOT EXISTS idx_question_bank_pack_id ON question_bank (pack_id) WHERE pack_id IS '
 'NOT NULL',
 '\n'
 '        CREATE TABLE IF NOT EXISTS quiz_pack_items (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            pack_id BIGINT NOT NULL REFERENCES quiz_packs(id) ON DELETE CASCADE,\n'
 '            bank_id BIGINT NOT NULL REFERENCES question_bank(id) ON DELETE CASCADE,\n'
 '            ord INTEGER NOT NULL CHECK (ord >= 0),\n'
 "            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            UNIQUE (pack_id, ord),\n'
 '            UNIQUE (pack_id, bank_id)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_quiz_pack_items_bank ON quiz_pack_items (bank_id)',
 '\n'
 '        INSERT INTO quiz_pack_items (pack_id, bank_id, ord, provenance, created_at)\n'
 '        SELECT qb.pack_id, qb.id,\n'
 '               (row_number() OVER (PARTITION BY qb.pack_id ORDER BY qb.id) - 1)::int,\n'
 "               jsonb_build_object('v', 1, 'source', 'backfill_v22'),\n"
 '               qb.created_at\n'
 '        FROM question_bank qb\n'
 '        WHERE qb.pack_id IS NOT NULL\n'
 '          AND NOT EXISTS (SELECT 1 FROM quiz_pack_items i\n'
 '                          WHERE i.pack_id = qb.pack_id AND i.bank_id = qb.id)\n'
 '        ON CONFLICT DO NOTHING\n'
 '        ',
 '\n'
 '        CREATE TABLE IF NOT EXISTS mcq_job_batches (\n'
 '            pack_id BIGINT NOT NULL REFERENCES quiz_packs(id) ON DELETE CASCADE,\n'
 '            run_seq INTEGER NOT NULL,\n'
 '            batch_index INTEGER NOT NULL,\n'
 "            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN "
 "('pending','done','failed')),\n"
 '            saved INTEGER NOT NULL DEFAULT 0,\n'
 '            duplicates INTEGER NOT NULL DEFAULT 0,\n'
 '            dropped INTEGER NOT NULL DEFAULT 0,\n'
 '            calls INTEGER NOT NULL DEFAULT 0,\n'
 "            usage JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            error_code TEXT NOT NULL DEFAULT '',\n"
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (pack_id, run_seq, batch_index)\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_mcq_job_batches_pack ON mcq_job_batches (pack_id, run_seq)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
