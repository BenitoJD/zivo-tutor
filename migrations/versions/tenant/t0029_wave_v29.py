"""Tenant schema wave v29 from the legacy Zivo schema history."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 't0029'
down_revision = 't0028'
branch_labels = None
depends_on = None

_STATEMENTS = ("ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'legacy'",
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS challenge_id BIGINT',
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS grader_type TEXT NOT NULL DEFAULT 'legacy'",
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS grader_version TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS rubric_hash TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS evidence_hash TEXT NOT NULL DEFAULT ''",
 'ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS server_latency_ms INTEGER',
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS prev_hash TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE review_attempts ADD COLUMN IF NOT EXISTS attempt_hash TEXT NOT NULL DEFAULT ''",
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_stability DOUBLE PRECISION',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_difficulty DOUBLE PRECISION',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS fsrs_state SMALLINT',
 'ALTER TABLE review_items ADD COLUMN IF NOT EXISTS last_retrievability DOUBLE PRECISION',
 'ALTER TABLE share_links ADD COLUMN IF NOT EXISTS snapshot_json JSONB',
 "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS snapshot_sha256 TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS jws_envelope TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE share_links ADD COLUMN IF NOT EXISTS signing_kid TEXT NOT NULL DEFAULT ''",
 'ALTER TABLE share_links ADD COLUMN IF NOT EXISTS disclosure_level TEXT NOT NULL DEFAULT '
 "'summary'",
 'ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS snapshot_json JSONB',
 "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS snapshot_sha256 TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS jws_envelope TEXT NOT NULL DEFAULT ''",
 "ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS signing_kid TEXT NOT NULL DEFAULT ''",
 'ALTER TABLE report_shares ADD COLUMN IF NOT EXISTS disclosure_level TEXT NOT NULL DEFAULT '
 "'summary'",
 '\n'
 '        CREATE TABLE IF NOT EXISTS attempt_annotations (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            attempt_id BIGINT REFERENCES review_attempts(id) ON DELETE CASCADE,\n'
 '            item_id BIGINT REFERENCES review_items(id) ON DELETE CASCADE,\n'
 "            note_kind TEXT NOT NULL DEFAULT 'confidence_reflection',\n"
 "            value_text TEXT NOT NULL DEFAULT '',\n"
 '            created_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_attempt_annotations_item ON attempt_annotations (item_id, '
 'created_at DESC)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS review_challenges (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            item_id BIGINT REFERENCES review_items(id) ON DELETE SET NULL,\n'
 "            mode TEXT NOT NULL DEFAULT 'closed_book',\n"
 '            nonce TEXT NOT NULL UNIQUE,\n'
 "            prompt_hash TEXT NOT NULL DEFAULT '',\n"
 '            issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            expires_at TIMESTAMPTZ NOT NULL,\n'
 '            consumed_at TIMESTAMPTZ\n'
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_review_challenges_expires ON review_challenges (expires_at)',
 '\n'
 '        CREATE TABLE IF NOT EXISTS understanding_proofs (\n'
 '            id BIGSERIAL PRIMARY KEY,\n'
 '            proof_uid TEXT NOT NULL UNIQUE,\n'
 '            topic TEXT NOT NULL,\n'
 '            title TEXT NOT NULL,\n'
 "            claim_kind TEXT NOT NULL DEFAULT 'teachback',\n"
 "            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN "
 "('active','superseded','revoked','legacy')),\n"
 '            primary_attempt_id BIGINT REFERENCES review_attempts(id) ON DELETE SET NULL,\n'
 "            supporting_attempt_ids JSONB NOT NULL DEFAULT '[]'::jsonb,\n"
 "            rubric_hash TEXT NOT NULL DEFAULT '',\n"
 "            transcript_snapshot TEXT NOT NULL DEFAULT '',\n"
 "            evidence_digest TEXT NOT NULL DEFAULT '',\n"
 '            score NUMERIC(5,2),\n'
 "            grader_type TEXT NOT NULL DEFAULT 'deterministic',\n"
 "            grader_version TEXT NOT NULL DEFAULT '1',\n"
 '            stability_days DOUBLE PRECISION NOT NULL DEFAULT 3.0,\n'
 '            issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            last_reverified_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '            expires_at TIMESTAMPTZ,\n'
 "            snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
 "            jws_signature TEXT NOT NULL DEFAULT '',\n"
 "            signing_kid TEXT NOT NULL DEFAULT ''\n"
 '        )\n'
 '        ',
 'CREATE INDEX IF NOT EXISTS idx_understanding_proofs_topic ON understanding_proofs (topic, '
 'status, issued_at DESC)',
 '\n'
 '        CREATE OR REPLACE FUNCTION zivo_guard_review_attempt_update() RETURNS trigger AS $$\n'
 '        BEGIN\n'
 '            IF NEW.item_id IS DISTINCT FROM OLD.item_id\n'
 '               OR NEW.is_correct IS DISTINCT FROM OLD.is_correct\n'
 '               OR NEW.grade IS DISTINCT FROM OLD.grade\n'
 '               OR NEW.selected IS DISTINCT FROM OLD.selected\n'
 '               OR NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at\n'
 "               OR (OLD.attempt_hash <> '' AND NEW.attempt_hash IS DISTINCT FROM "
 'OLD.attempt_hash)\n'
 "               OR (OLD.prev_hash <> '' AND NEW.prev_hash IS DISTINCT FROM OLD.prev_hash)\n"
 '            THEN\n'
 "                RAISE EXCEPTION 'review_attempts verdict and hash fields are immutable';\n"
 '            END IF;\n'
 '            RETURN NEW;\n'
 '        END;\n'
 '        $$ LANGUAGE plpgsql\n'
 '        ',
 'DO $$\n'
 '        BEGIN\n'
 '            IF NOT EXISTS (\n'
 '                SELECT 1 FROM pg_trigger\n'
 "                WHERE tgname = 'trg_review_attempts_immutable'\n"
 "                  AND tgrelid = 'review_attempts'::regclass\n"
 '            ) THEN\n'
 '                CREATE TRIGGER trg_review_attempts_immutable\n'
 '                BEFORE UPDATE ON review_attempts\n'
 '                FOR EACH ROW EXECUTE FUNCTION zivo_guard_review_attempt_update();\n'
 '            END IF;\n'
 '        END $$')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
