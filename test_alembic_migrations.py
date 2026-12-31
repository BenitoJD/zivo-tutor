#!/usr/bin/env python3
"""Alembic migration coverage for tenant workspaces and the public control plane."""
from __future__ import annotations

import os
import uuid
import unittest
from pathlib import Path

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import alembic.config
from alembic.script import ScriptDirectory

import history_db
import schema_migrations
import tenant

ROOT = Path(__file__).resolve().parent


def _drop_schema(name):
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % name)
            conn.commit()
    except Exception:
        pass


class AlembicMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls.schema = "al_fresh_" + uuid.uuid4().hex[:10]
        cls.legacy = "al_v18_" + uuid.uuid4().hex[:10]
        cls.sentinel = "al_v30_" + uuid.uuid4().hex[:10]
        for name in (cls.schema, cls.legacy, cls.sentinel):
            _drop_schema(name)

    @classmethod
    def tearDownClass(cls):
        for name in (cls.schema, cls.legacy, cls.sentinel):
            _drop_schema(name)

    def test_heads_and_configs_are_single_linear_histories(self):
        tenant_head = schema_migrations.head_revision("tenant")
        public_head = schema_migrations.head_revision("public")
        self.assertEqual(tenant_head, "t0031")
        self.assertEqual(public_head, "p0034_eta_self_healing")
        for scope, ini_name in (("tenant", "alembic.ini"), ("public", "alembic-public.ini")):
            cfg = alembic.config.Config(str(ROOT / ini_name))
            cfg.set_main_option("script_location", str(ROOT / "migrations"))
            cfg.set_main_option("version_locations", str(ROOT / "migrations" / "versions" / scope))
            script = ScriptDirectory.from_config(cfg)
            self.assertEqual(script.get_heads(), [schema_migrations.head_revision(scope)])
            self.assertEqual(len(list(script.walk_revisions())), 12 if scope == "tenant" else 11)

    def test_fresh_tenant_schema_upgrades_to_alembic_head(self):
        result = schema_migrations.ensure_tenant_schema(self.schema)
        self.assertTrue(result["ok"])
        self.assertEqual(result["revision"], "t0031")
        tokens = tenant.activate(self.schema, None)
        try:
            with history_db._raw_connect(self.schema) as conn:
                self.assertEqual(int(conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()["version"]), 31)
                self.assertEqual(conn.execute("SELECT version_num FROM alembic_version").fetchone()["version_num"], "t0031")
                cols = {r["column_name"] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'review_items'", (self.schema,)
                ).fetchall()}
                for col in ("card_type", "payload", "leech", "relearn_step", "snoozed_until"):
                    self.assertIn(col, cols)
                msg_cols = {r["column_name"] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'messages'", (self.schema,)
                ).fetchall()}
                for col in ("turn_id", "sql_refs", "followups"):
                    self.assertIn(col, msg_cols)
                tables = {r["tablename"] for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s", (self.schema,)
                ).fetchall()}
                self.assertIn("alembic_version", tables)
                self.assertIn("mnemonic_sets", tables)
                self.assertNotIn("jobs", tables)
        finally:
            tenant.reset(tokens)
        # A second ensure is an idempotent no-op.
        self.assertEqual(schema_migrations.ensure_tenant_schema(self.schema)["revision"], "t0031")
        self.assertEqual(schema_migrations.pending_revisions("tenant", self.schema), ())

    def test_legacy_v18_schema_is_stamped_then_upgraded(self):
        with history_db._raw_connect("public") as conn:
            conn.execute('CREATE SCHEMA "%s"' % self.legacy)
            conn.commit()
        tokens = tenant.activate(self.legacy, None)
        try:
            with history_db._raw_connect(self.legacy) as conn:
                with conn.transaction():
                    for stmt in history_db._SCHEMA_STATEMENTS:
                        conn.execute(stmt)
                    conn.execute(
                        "CREATE TABLE schema_state (id INTEGER PRIMARY KEY CHECK (id = 1), "
                        "version INTEGER NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                    )
                    conn.execute("INSERT INTO schema_state (id, version) VALUES (1, 18)")
            self.assertIsNone(schema_migrations.current_revision(self.legacy, "tenant"))
            result = schema_migrations.ensure_tenant_schema(self.legacy)
            self.assertEqual(result["revision"], "t0031")
            with history_db._raw_connect(self.legacy) as conn:
                self.assertEqual(int(conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()["version"]), 31)
                self.assertEqual(conn.execute("SELECT version_num FROM alembic_version").fetchone()["version_num"], "t0031")
                msg_cols = {r["column_name"] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'messages'", (self.legacy,)
                ).fetchall()}
                self.assertIn("turn_id", msg_cols)
                self.assertIn("sql_refs", msg_cols)
                self.assertIn("review_challenges", {r["tablename"] for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s", (self.legacy,)
                ).fetchall()})
        finally:
            tenant.reset(tokens)

    def test_legacy_v30_schema_stamps_head_without_data_rebuild(self):
        schema_migrations.ensure_tenant_schema(self.sentinel)
        with history_db._raw_connect(self.sentinel) as conn:
            conn.execute("INSERT INTO chat_sessions (id, title, preview) VALUES ('sentinel-chat', 'Keep me', 'preserved')")
            conn.execute("DROP TABLE alembic_version")
            conn.execute("UPDATE schema_state SET version = 30 WHERE id = 1")
            conn.commit()
        result = schema_migrations.ensure_tenant_schema(self.sentinel)
        self.assertEqual(result["revision"], "t0031")
        with history_db._raw_connect(self.sentinel) as conn:
            row = conn.execute("SELECT title, preview FROM chat_sessions WHERE id = 'sentinel-chat'").fetchone()
            self.assertEqual(row["title"], "Keep me")
            self.assertEqual(row["preview"], "preserved")
            self.assertEqual(conn.execute("SELECT version_num FROM alembic_version").fetchone()["version_num"], "t0031")

    def test_public_control_plane_uses_alembic_version_table(self):
        history_db._ensure_auth_tables(force=True)
        self.assertEqual(schema_migrations.current_revision("public", "public"), "p0034_eta_self_healing")
        self.assertEqual(schema_migrations.pending_revisions("public"), ())
        with history_db._raw_connect("public") as conn:
            self.assertEqual(conn.execute("SELECT version_num FROM public.alembic_version_public").fetchone()["version_num"], "p0034_eta_self_healing")
            self.assertEqual(int(conn.execute("SELECT version FROM public.auth_schema_state WHERE id = 1").fetchone()["version"]), history_db.SCHEMA_VERSION)
            tables = {r["tablename"] for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()}
            for table in ("auth_users", "auth_usage", "guest_sessions", "access_requests", "share_registry",
                          "rate_limits", "webhook_outbox", "tenant_schedules", "verification_audit",
                          "eta_executions", "eta_jobs", "eta_job_dependencies", "eta_schedules",
                          "eta_workers", "eta_healing_actions", "eta_dead_letters", "eta_job_circuits",
                          "revoked_sessions", "turn_progress", "voice_quiz_sessions", "voice_review_sessions",
                          "shared_events", "chat_turn_events", "proof_signing_keys", "alembic_version_public"):
                self.assertIn(table, tables, table)


if __name__ == "__main__":
    unittest.main()
