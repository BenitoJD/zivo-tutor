"""Tenant schema wave v28 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0028'
down_revision = 't0027'
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '        CREATE TABLE IF NOT EXISTS mnemonic_sets (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            name TEXT NOT NULL,\n'
 '            is_default BOOLEAN NOT NULL DEFAULT FALSE,\n'
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE UNIQUE INDEX IF NOT EXISTS idx_mnemonic_sets_default ON mnemonic_sets (is_default) WHERE '
 'is_default = TRUE',
 '\n'
 '        CREATE TABLE IF NOT EXISTS mnemonic_pegs (\n'
 '            set_id BIGINT NOT NULL REFERENCES mnemonic_sets(id) ON DELETE CASCADE,\n'
 "            slot TEXT NOT NULL CHECK (slot ~ '^[0-9]{2}$'),\n"
 "            initials TEXT NOT NULL DEFAULT '',\n"
 "            character TEXT NOT NULL DEFAULT '',\n"
 "            action TEXT NOT NULL DEFAULT '',\n"
 "            note TEXT NOT NULL DEFAULT '',\n"
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            PRIMARY KEY (set_id, slot)\n'
 '        )\n'
 '        ',
 '\n'
 '        CREATE TABLE IF NOT EXISTS mnemonic_stories (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            set_id BIGINT REFERENCES mnemonic_sets(id) ON DELETE SET NULL,\n'
 '            number TEXT NOT NULL,\n'
 "            title TEXT NOT NULL DEFAULT '',\n"
 '            chunk_size SMALLINT NOT NULL DEFAULT 4,\n'
 "            story TEXT NOT NULL DEFAULT '',\n"
 "            chunks JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "            source TEXT NOT NULL DEFAULT 'manual',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_mnemonic_stories_updated ON mnemonic_stories (updated_at DESC, id '
 'DESC)',
 'DO $$\n'
 '        DECLARE c record;\n'
 '        BEGIN\n'
 '            IF NOT EXISTS (\n'
 '                SELECT 1 FROM pg_constraint\n'
 "                WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_kind_v28'\n"
 '            ) THEN\n'
 '                FOR c IN\n'
 '                    SELECT conname FROM pg_constraint\n'
 "                    WHERE conrelid = 'review_items'::regclass AND contype = 'c'\n"
 "                      AND pg_get_constraintdef(oid) LIKE '%kind%'\n"
 '                LOOP\n'
 "                    EXECUTE format('ALTER TABLE review_items DROP CONSTRAINT %I', c.conname);\n"
 '                END LOOP;\n'
 '                ALTER TABLE review_items ADD CONSTRAINT review_items_kind_v28\n'
 '                    CHECK (kind IN '
 "('quiz','flashcard','cloze','shortanswer','worked','codereview','oral','mnemonic'));\n"
 '            END IF;\n'
 '        END $$')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
