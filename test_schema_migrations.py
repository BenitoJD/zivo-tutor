#!/usr/bin/env python3
"""Wave 0 tests: versioned tenant/public schema waves and registry completeness."""
import os
import unittest
import uuid

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import history_db
import tenant


def _drop_schema(name):
    try:
        with history_db._raw_connect('public') as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % name)
    except Exception:
        pass


class SchemaWaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
        cls.schema = 'wave_t_' + uuid.uuid4().hex[:10]
        _drop_schema(cls.schema)
        with history_db._raw_connect('public') as base:
            base.execute('CREATE SCHEMA "%s"' % cls.schema)
            base.commit()
        # Build a frozen v18 baseline: baseline statements only, with schema_state=18.
        tokens = tenant.activate(cls.schema, None)
        try:
            with history_db._raw_connect(cls.schema) as conn:
                with conn.transaction():
                    for stmt in history_db._SCHEMA_STATEMENTS:
                        conn.execute(stmt)
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS schema_state ("
                        "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, "
                        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                    )
                    conn.execute(
                        "INSERT INTO schema_state (id, version) VALUES (1, 18) "
                        "ON CONFLICT (id) DO UPDATE SET version = 18"
                    )
            history_db._SCHEMA_READY.discard((history_db.database_url(), cls.schema))
            history_db._ensure_schema()
        finally:
            tenant.reset(tokens)

    @classmethod
    def tearDownClass(cls):
        _drop_schema(cls.schema)

    def test_v18_upgrades_to_current_and_reruns_idempotently(self):
        tokens = tenant.activate(self.schema, None)
        try:
            with history_db._raw_connect(self.schema) as conn:
                row = conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()
                self.assertEqual(int(row['version']), history_db.SCHEMA_VERSION)
                rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()
                self.assertEqual(rev['version_num'], 't0031')
                cols = {r['column_name'] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'review_items'", (self.schema,)
                ).fetchall()}
                for col in ('card_type', 'payload', 'fingerprint', 'leech', 'relearn_step', 'snoozed_until'):
                    self.assertIn(col, cols)
                msg_cols = {r['column_name'] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'messages'", (self.schema,)
                ).fetchall()}
                for col in ('turn_id', 'sql_refs'):
                    self.assertIn(col, msg_cols)
                tables = {r['tablename'] for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s", (self.schema,)
                ).fetchall()}
                for table in ('doc_citations', 'reading_attempts', 'client_ops',
                              'audio_lessons', 'language_drill_attempts', 'goal_space_collections',
                              'share_links', 'report_shares', 'api_tokens', 'webhook_deliveries',
                              'event_marks', 'busy_blocks', 'safety_reports',
                              'mnemonic_sets', 'mnemonic_pegs', 'mnemonic_stories',
                              'prep_sessions', 'prep_session_items', 'prep_item_history', 'prep_reports'):
                    self.assertIn(table, tables, table)
                self.assertNotIn('jobs', tables)
                constraint = conn.execute(
                    "SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
                    "WHERE conrelid = 'review_items'::regclass AND conname = 'review_items_kind_v28'"
                ).fetchone()
                self.assertIsNotNone(constraint)
                self.assertIn('cloze', constraint['d'])
                self.assertIn('oral', constraint['d'])
                self.assertIn('mnemonic', constraint['d'])
                # The widened CHECK accepts new kinds and rejects unknown ones.
                conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt) VALUES (%s, 'cloze', 'x')",
                    ('wave-check-ok-' + uuid.uuid4().hex,),
                )
                conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt) VALUES (%s, 'mnemonic', '48')",
                    ('wave-check-mnemonic-' + uuid.uuid4().hex,),
                )
                with self.assertRaises(Exception):
                    conn.execute(
                        "INSERT INTO review_items (item_key, kind, prompt) VALUES (%s, 'bogus', 'x')",
                        ('wave-check-bad-' + uuid.uuid4().hex,),
                    )
                conn.rollback()
            # Second run with existing state is a no-op and remains healthy.
            history_db._ensure_schema(force=True)
            with history_db._raw_connect(self.schema) as conn:
                row = conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()
                self.assertEqual(int(row['version']), history_db.SCHEMA_VERSION)
        finally:
            tenant.reset(tokens)

    def test_registry_covers_every_tenant_table(self):
        tokens = tenant.activate(self.schema, None)
        try:
            with history_db._raw_connect(self.schema) as conn:
                existing = set(history_db._existing_tables(conn))
            exempt = {'schema_state', 'answer_cache', 'api_tokens', 'alembic_version'}
            exported = set(history_db._EXPORT_TABLES)
            self.assertEqual(len(history_db._EXPORT_TABLES), len(exported), 'duplicate export table')
            for table in sorted(existing - exempt):
                self.assertIn(table, exported, 'tenant table missing from _EXPORT_TABLES: ' + table)
            for table in ('safety_reports', 'doc_citations', 'reading_attempts', 'audio_lessons',
                          'language_drill_attempts', 'share_links', 'report_shares', 'webhook_deliveries',
                          'busy_blocks', 'goal_space_collections', 'client_ops', 'event_marks',
                          'mnemonic_sets', 'mnemonic_pegs', 'mnemonic_stories'):
                self.assertIn(table, exported, table)
            serial = set(history_db._SERIAL_TABLES)
            for table in ('safety_reports', 'doc_citations', 'reading_attempts', 'audio_lessons',
                          'language_drill_attempts', 'share_links', 'report_shares', 'webhook_deliveries',
                          'busy_blocks'):
                self.assertIn(table, serial, table)
            self.assertNotIn('api_tokens', exported, 'api_tokens must stay out of export/backup')
            self.assertNotIn('jobs', exported, 'legacy jobs table must stay removed')
        finally:
            tenant.reset(tokens)

    def test_public_schema_waves_apply(self):
        history_db._ensure_auth_tables(force=True)
        with history_db._raw_connect('public') as conn:
            state = conn.execute("SELECT version FROM public.auth_schema_state WHERE id = 1").fetchone()
            self.assertEqual(int(state['version']), history_db.SCHEMA_VERSION)
            prew = conn.execute("SELECT version_num FROM public.alembic_version_public").fetchone()
            self.assertEqual(prew['version_num'], 'p0034_eta_self_healing')
            cols = {r['column_name'] for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'auth_users'"
            ).fetchall()}
            self.assertIn('session_epoch', cols)
            for table in ('access_requests', 'share_registry'):
                row = conn.execute("SELECT to_regclass(%s) AS t", ('public.' + table,)).fetchone()
                self.assertIsNotNone(row['t'], table)


if __name__ == '__main__':
    unittest.main()
