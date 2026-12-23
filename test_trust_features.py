#!/usr/bin/env python3
"""Tests for Workstream H Wave 1: session epoch, report-this-reply and backup deletion.

Runs against the dedicated PostgreSQL database ``zivo_ws_h`` and a throwaway tenant
schema. It never touches zivo_tutor_test or any other workspace database.
"""
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

DB_URL = "postgresql:///zivo_ws_h"
os.environ["ZIVO_DATABASE_URL"] = DB_URL

import feature_trust
import history_db
import tenant
import trust_db

ROOT = Path(__file__).resolve().parent
TENANT_SCHEMA = "u_zivo_ws_h_trust"
OTHER_SCHEMA = "u_zivo_ws_h_other"
SUB_A = "ws-h-sub-a"
SUB_B = "ws-h-sub-b"
SUB_C = "ws-h-sub-c"
SUBS = (SUB_A, SUB_B, SUB_C)
LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


def _ensure_database():
    import psycopg
    try:
        with psycopg.connect(DB_URL, connect_timeout=3):
            return
    except Exception:
        pass
    with psycopg.connect("postgresql:///postgres", connect_timeout=3, autocommit=True) as conn:
        try:
            conn.execute("CREATE DATABASE zivo_ws_h")
        except Exception:
            pass


def _drop_schema(schema):
    with history_db._raw_connect("public") as conn:
        conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % schema)


class FakeHandler:
    def __init__(self, path="/", user=None, cookie_header=True):
        self.path = path
        self.user = user
        self.sent = None
        self.extra_headers = None
        self.cookie_calls = []
        self._has_cookie_header = cookie_header

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = (code, body)
        self.extra_headers = dict(extra_headers or {})

    def _current_user(self):
        return self.user

    def __getattr__(self, name):
        if name == "_cookie_header" and self._has_cookie_header:
            def _header(cookie_name, value, *, max_age, path="/", secure=None, same_site="Lax"):
                self.cookie_calls.append((cookie_name, value, max_age))
                return "%s=%s; Path=%s; Max-Age=%d; HttpOnly; SameSite=%s" % (
                    cookie_name, value, path, int(max_age), same_site)
            return _header
        raise AttributeError(name)


class TrustDbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_database()
        os.environ["ZIVO_DATABASE_URL"] = DB_URL
        history_db._ensure_auth_tables(force=True)
        with history_db._raw_connect("public") as conn:
            conn.execute(
                "ALTER TABLE public.auth_users ADD COLUMN IF NOT EXISTS session_epoch "
                "INTEGER NOT NULL DEFAULT 0")
            conn.execute("DELETE FROM public.auth_users WHERE google_sub = ANY(%s)", (list(SUBS),))
        _drop_schema(TENANT_SCHEMA)
        _drop_schema(OTHER_SCHEMA)
        history_db._SCHEMA_READY.discard((history_db.database_url(), TENANT_SCHEMA))
        history_db.ensure_user_schema(TENANT_SCHEMA)
        for sub, email in ((SUB_A, "ws-h-a@example.com"), (SUB_B, "ws-h-b@example.com"),
                           (SUB_C, "ws-h-c@example.com")):
            history_db.upsert_auth_user({"sub": sub, "email": email, "name": sub}, TENANT_SCHEMA)

    @classmethod
    def tearDownClass(cls):
        _drop_schema(TENANT_SCHEMA)
        _drop_schema(OTHER_SCHEMA)
        with history_db._raw_connect("public") as conn:
            conn.execute("DELETE FROM public.auth_users WHERE google_sub = ANY(%s)", (list(SUBS),))
        trust_db.clear_epoch_cache()

    def setUp(self):
        os.environ["ZIVO_DATABASE_URL"] = DB_URL
        self._tokens = tenant.activate(TENANT_SCHEMA, None)
        trust_db.clear_epoch_cache()
        feature_trust.reset_rate_limits()
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE")
        with history_db._raw_connect("public") as conn:
            conn.execute(
                "UPDATE public.auth_users SET session_epoch = 0 WHERE google_sub = ANY(%s)",
                (list(SUBS),))

    def tearDown(self):
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE")
        tenant.reset(self._tokens)
        trust_db.clear_epoch_cache()
        feature_trust.reset_rate_limits()


class SessionEpochTests(TrustDbBase):
    def _set_epoch(self, sub, value):
        with history_db._raw_connect("public") as conn:
            conn.execute("UPDATE public.auth_users SET session_epoch = %s WHERE google_sub = %s",
                         (value, sub))

    def _read_epoch(self, sub):
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT session_epoch FROM public.auth_users WHERE google_sub = %s",
                               (sub,)).fetchone()
        return int(row["session_epoch"])

    def test_cache_stale_read_fresh_bypass_and_bump(self):
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 0)
        self.assertTrue(trust_db.check_session_epoch(SUB_A, 0))
        # Another process bumps the row; the cached value stays stale until TTL/fresh.
        self._set_epoch(SUB_A, 3)
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 0)
        self.assertEqual(trust_db.get_session_epoch(SUB_A, fresh=True), 3)
        self.assertFalse(trust_db.check_session_epoch(SUB_A, 0))
        self.assertTrue(trust_db.check_session_epoch(SUB_A, 3))
        # bump_session_epoch increments once, clears the cache and returns the new value.
        self.assertEqual(trust_db.bump_session_epoch(SUB_A), 4)
        self.assertEqual(self._read_epoch(SUB_A), 4)
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 4)
        self.assertFalse(trust_db.check_session_epoch(SUB_A, 3))
        self.assertTrue(trust_db.check_session_epoch(SUB_A, 4))
        self.assertEqual(trust_db.bump_session_epoch(SUB_A), 5)
        self.assertEqual(trust_db.bump_session_epoch(SUB_B), 1)
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 5)
        # clear_epoch_cache forces the next read to hit the database.
        self._set_epoch(SUB_A, 9)
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 5)
        trust_db.clear_epoch_cache()
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 9)

    def test_claims_missing_rows_and_invalid_inputs(self):
        self.assertFalse(trust_db.check_session_epoch(SUB_A, 1))
        self.assertTrue(trust_db.check_session_epoch(SUB_A, "0"))
        self.assertTrue(trust_db.check_session_epoch(SUB_A, 0, fresh=True))
        for bad in (None, True, False, 0.0, "abc", -1, [], {}):
            self.assertFalse(trust_db.check_session_epoch(SUB_A, bad))
        for bad_sub in ("", "   ", None, 123, "missing-sub"):
            self.assertIsNone(trust_db.get_session_epoch(bad_sub))
            self.assertIsNone(trust_db.bump_session_epoch(bad_sub))
            self.assertFalse(trust_db.check_session_epoch(bad_sub, 0))
        # Missing rows are never cached.
        self.assertNotIn("missing-sub", trust_db._epoch_cache)

    def test_cache_ttl_expiry_and_bounded_size(self):
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 0)
        self._set_epoch(SUB_A, 2)
        with mock.patch.object(trust_db, "SESSION_EPOCH_CACHE_TTL", 0.05):
            trust_db.clear_epoch_cache()
            self.assertEqual(trust_db.get_session_epoch(SUB_A), 2)
            self._set_epoch(SUB_A, 4)
            self.assertEqual(trust_db.get_session_epoch(SUB_A), 2)
            time.sleep(0.09)
            self.assertEqual(trust_db.get_session_epoch(SUB_A), 4)
        trust_db.clear_epoch_cache()
        with mock.patch.object(trust_db, "SESSION_EPOCH_CACHE_MAX", 2):
            self.assertEqual(trust_db.get_session_epoch(SUB_A), 4)
            self.assertEqual(trust_db.get_session_epoch(SUB_B), 0)
            self.assertEqual(trust_db.get_session_epoch(SUB_C), 0)
            self.assertLessEqual(len(trust_db._epoch_cache), 2)
            self.assertIn(SUB_C, trust_db._epoch_cache)
            self.assertNotIn(SUB_A, trust_db._epoch_cache)
        trust_db.clear_epoch_cache()
        self.assertEqual(len(trust_db._epoch_cache), 0)


class ReportDbTests(TrustDbBase):
    def _seed(self, sid="ws-h-sess-1"):
        return history_db.save_turn(sid, "Explain the water cycle.", "Water evaporates, condenses and falls as rain.")

    def test_report_validation_upsert_and_cascade(self):
        turn = self._seed()
        mid = turn["assistant_message_id"]
        user_mid = turn["user_message_id"]
        rep = trust_db.report_message(mid, "wrong", "  Missing the runoff step.  ", False, "ignored excerpt",
                                      {"sub": SUB_A, "email": "ws-h-a@example.com"})
        self.assertEqual(rep["message_id"], mid)
        self.assertEqual(rep["session_id"], "ws-h-sess-1")
        self.assertEqual(rep["reason"], "wrong")
        self.assertEqual(rep["note"], "Missing the runoff step.")
        self.assertEqual(rep["excerpt"], "")
        self.assertFalse(rep["include_excerpt"])
        self.assertEqual(rep["status"], "open")
        self.assertTrue(rep["created_at"])
        self.assertTrue(rep["updated_at"])
        first_id = rep["id"]

        # Re-reporting the same message updates the row and reopens it.
        rep2 = trust_db.report_message(str(mid), " UNSAFE ", "line one\x00\x07\nline two", True,
                                       "Short excerpt \x01text", None)
        self.assertEqual(rep2["id"], first_id)
        self.assertEqual(rep2["reason"], "unsafe")
        self.assertEqual(rep2["note"], "line one\nline two")
        self.assertEqual(rep2["excerpt"], "Short excerpt text")
        self.assertTrue(rep2["include_excerpt"])
        self.assertEqual(rep2["status"], "open")

        # Opting in without a client excerpt attaches the stored reply text.
        rep3 = trust_db.report_message(mid, "injected", "", True, "", None)
        self.assertEqual(rep3["id"], first_id)
        self.assertEqual(rep3["excerpt"], "Water evaporates, condenses and falls as rain.")

        # Opting out clears any stored excerpt.
        rep4 = trust_db.report_message(mid, "other", "", False, "dropped", None)
        self.assertEqual(rep4["excerpt"], "")
        self.assertFalse(rep4["include_excerpt"])
        self.assertEqual(len(trust_db.list_reports()), 1)
        self.assertEqual(len(trust_db.list_reports(status="open")), 1)
        self.assertEqual(trust_db.list_reports(status="reviewed"), [])

        # Invalid payloads.
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "spam", "", False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "", "", False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, 3, "", False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "wrong", "x" * 501, False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "wrong", 12, False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "wrong", "", True, "y" * 4001, None)
        with self.assertRaises(ValueError):
            trust_db.report_message(mid, "wrong", "", "yes", "", None)
        for bad_id in (0, -1, True, None, "abc", "1; DROP TABLE messages", 1.5):
            with self.assertRaises(ValueError):
                trust_db.report_message(bad_id, "wrong", "", False, "", None)
        # Missing message and user-authored message.
        with self.assertRaises(LookupError):
            trust_db.report_message(mid + 9999, "wrong", "", False, "", None)
        with self.assertRaises(ValueError):
            trust_db.report_message(user_mid, "wrong", "", False, "", None)
        with self.assertRaises(ValueError):
            trust_db.list_reports(status="bogus")

        # Deleting the chat cascades to the report row.
        self.assertTrue(history_db.delete_session("ws-h-sess-1"))
        self.assertEqual(trust_db.list_reports(), [])

    def test_report_is_scoped_to_current_tenant_schema(self):
        history_db._SCHEMA_READY.discard((history_db.database_url(), OTHER_SCHEMA))
        history_db.ensure_user_schema(OTHER_SCHEMA)
        tokens = tenant.activate(OTHER_SCHEMA, None)
        try:
            with history_db._connect() as conn:
                conn.execute("TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE")
            other_turn = history_db.save_turn("ws-h-other", "Other tenant question", "Other tenant answer.")
            other_mid = other_turn["assistant_message_id"]
        finally:
            tenant.reset(tokens)
        # The main tenant has no message with that id yet (empty messages table).
        with self.assertRaises(LookupError):
            trust_db.report_message(other_mid, "wrong", "", False, "", None)
        self.assertEqual(trust_db.list_reports(), [])
        # The owning schema resolves it.
        tokens = tenant.activate(OTHER_SCHEMA, None)
        try:
            rep = trust_db.report_message(other_mid, "wrong", "other", False, "", None)
            self.assertEqual(rep["message_id"], other_mid)
            self.assertEqual(len(trust_db.list_reports()), 1)
        finally:
            tenant.reset(tokens)
        _drop_schema(OTHER_SCHEMA)


class SignOutAllRouteTests(TrustDbBase):
    def _user(self, epoch=0):
        return {"sub": SUB_A, "email": "ws-h-a@example.com", "name": "A",
                "epoch": epoch}

    def test_sign_out_everywhere_bumps_epoch_and_clears_cookie(self):
        h = FakeHandler("/api/account/sign-out-all", user=self._user(0))
        self.assertTrue(feature_trust.handle_post_json(h, "/api/account/sign-out-all", {}))
        self.assertEqual(h.sent, (200, {"ok": True}))
        self.assertEqual(h.cookie_calls, [("zivo_session", "", 0)])
        self.assertEqual(h.extra_headers.get("Set-Cookie"),
                         "zivo_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 1)
        self.assertFalse(trust_db.check_session_epoch(SUB_A, 0))
        self.assertTrue(trust_db.check_session_epoch(SUB_A, 1))
        # A stale cookie held by another device is rejected and does not bump again.
        stale = FakeHandler("/api/account/sign-out-all", user=self._user(0))
        self.assertTrue(feature_trust.handle_post_json(stale, "/api/account/sign-out-all", {}))
        self.assertEqual(stale.sent[0], 401)
        self.assertTrue(stale.sent[1]["auth_required"])
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 1)
        # A cookie signed after the bump can sign out everywhere again.
        fresh = FakeHandler("/api/account/sign-out-all", user=self._user(1))
        self.assertTrue(feature_trust.handle_post_json(fresh, "/api/account/sign-out-all", {}))
        self.assertEqual(fresh.sent, (200, {"ok": True}))
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 2)

    def test_sign_out_everywhere_auth_errors_and_fallbacks(self):
        anon = FakeHandler("/api/account/sign-out-all", user=None)
        self.assertTrue(feature_trust.handle_post_json(anon, "/api/account/sign-out-all", {}))
        self.assertEqual(anon.sent[0], 401)
        self.assertTrue(anon.sent[1]["auth_required"])
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 0)

        no_sub = FakeHandler("/api/account/sign-out-all", user={"email": "ws-h-a@example.com"})
        self.assertTrue(feature_trust.handle_post_json(no_sub, "/api/account/sign-out-all", {}))
        self.assertEqual(no_sub.sent[0], 401)

        ghost = FakeHandler("/api/account/sign-out-all", user={"sub": "missing-sub", "epoch": 0})
        self.assertTrue(feature_trust.handle_post_json(ghost, "/api/account/sign-out-all", {}))
        self.assertEqual(ghost.sent[0], 401)

        # Legacy session dict without an epoch claim still bumps an existing row.
        legacy = FakeHandler("/api/account/sign-out-all", user={"sub": SUB_B, "email": "ws-h-b@example.com"})
        self.assertTrue(feature_trust.handle_post_json(legacy, "/api/account/sign-out-all", {}))
        self.assertEqual(legacy.sent, (200, {"ok": True}))
        self.assertEqual(trust_db.get_session_epoch(SUB_B), 1)

        # Missing _cookie_header helper falls back to the matching cookie attributes.
        fallback = FakeHandler("/api/account/sign-out-all", user={"sub": SUB_A, "epoch": 0},
                               cookie_header=False)
        self.assertTrue(feature_trust.handle_post_json(fallback, "/api/account/sign-out-all", {}))
        self.assertEqual(fallback.sent, (200, {"ok": True}))
        self.assertEqual(fallback.extra_headers.get("Set-Cookie"),
                         "zivo_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        self.assertEqual(trust_db.get_session_epoch(SUB_A), 1)

        # The longer session_epoch claim key is accepted defensively too.
        alias = FakeHandler("/api/account/sign-out-all", user={"sub": SUB_B, "session_epoch": 1})
        self.assertTrue(feature_trust.handle_post_json(alias, "/api/account/sign-out-all", {}))
        self.assertEqual(alias.sent, (200, {"ok": True}))
        self.assertEqual(trust_db.get_session_epoch(SUB_B), 2)

        with mock.patch.object(trust_db, "get_session_epoch", side_effect=RuntimeError("postgres down")):
            down = FakeHandler("/api/account/sign-out-all", user={"sub": SUB_A, "epoch": 1})
            self.assertTrue(feature_trust.handle_post_json(down, "/api/account/sign-out-all", {}))
            self.assertEqual(down.sent[0], 503)
        with mock.patch.object(trust_db, "bump_session_epoch", side_effect=RuntimeError("postgres down")):
            down2 = FakeHandler("/api/account/sign-out-all", user={"sub": SUB_B, "epoch": 2})
            self.assertTrue(feature_trust.handle_post_json(down2, "/api/account/sign-out-all", {}))
            self.assertEqual(down2.sent[0], 503)


class ReportRouteTests(TrustDbBase):
    def _seed(self, sid="ws-h-report-route"):
        return history_db.save_turn(sid, "Question?", "Answer text for reporting.")

    def _post(self, mid, payload, user=None):
        h = FakeHandler("/api/messages/%s/report" % mid, user=user)
        handled = feature_trust.handle_post_json(h, h.path, payload)
        return h, handled

    def test_report_endpoint_success_upsert_and_errors(self):
        turn = self._seed()
        mid = turn["assistant_message_id"]
        h, handled = self._post(mid, {
            "reason": "wrong", "note": "It skipped a step.", "include_excerpt": True,
            "excerpt": "Answer text for reporting.",
        })
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["ok"])
        report = h.sent[1]["report"]
        self.assertEqual(report["message_id"], mid)
        self.assertEqual(report["reason"], "wrong")
        self.assertTrue(report["include_excerpt"])
        self.assertEqual(report["excerpt"], "Answer text for reporting.")
        # Repeat report upserts the same row.
        h2, _ = self._post(mid, {"reason": "unsafe", "note": "Escalated"})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]["report"]["id"], report["id"])
        self.assertEqual(h2.sent[1]["report"]["reason"], "unsafe")
        self.assertFalse(h2.sent[1]["report"]["include_excerpt"])
        self.assertEqual(h2.sent[1]["report"]["excerpt"], "")

        # 400 invalid payloads.
        for payload in ({"reason": "bogus"}, {"reason": "wrong", "note": "x" * 501},
                        {"reason": "wrong", "include_excerpt": "yes"}, {"note": "no reason"}):
            hb, _ = self._post(mid, payload)
            self.assertEqual(hb.sent[0], 400, payload)
            self.assertFalse(hb.sent[1]["ok"])
        hb2, _ = self._post(mid, ["not", "an", "object"])
        self.assertEqual(hb2.sent[0], 400)
        # 404 missing message; 400 for a user-authored message.
        hm, _ = self._post(mid + 5000, {"reason": "wrong"})
        self.assertEqual(hm.sent[0], 404)
        hu, _ = self._post(turn["user_message_id"], {"reason": "wrong"})
        self.assertEqual(hu.sent[0], 400)
        # 503 database failure.
        feature_trust.reset_rate_limits()
        with mock.patch.object(trust_db, "report_message", side_effect=RuntimeError("postgres down")):
            hd, _ = self._post(mid, {"reason": "wrong"})
            self.assertEqual(hd.sent[0], 503)
            self.assertFalse(hd.sent[1]["ok"])

    def test_report_rate_limit_and_unmatched_paths(self):
        turn = self._seed("ws-h-rate")
        mid = turn["assistant_message_id"]
        feature_trust.reset_rate_limits()
        for _ in range(feature_trust.REPORT_LIMIT):
            h, _ = self._post(mid, {"reason": "wrong"})
            self.assertEqual(h.sent[0], 200)
        over, _ = self._post(mid, {"reason": "wrong"})
        self.assertEqual(over.sent[0], 429)
        self.assertFalse(over.sent[1]["ok"])
        self.assertGreater(over.sent[1]["retry_after"], 0)
        self.assertEqual(over.extra_headers.get("Retry-After"), str(over.sent[1]["retry_after"]))
        # Another tenant schema has its own bucket.
        tokens = tenant.activate(OTHER_SCHEMA, None)
        try:
            self.assertEqual(feature_trust._report_rate_retry(OTHER_SCHEMA), 0)
        finally:
            tenant.reset(tokens)
        # Once the window passes, reports are accepted again.
        with feature_trust._report_lock:
            feature_trust._report_hits[TENANT_SCHEMA] = [time.monotonic() - feature_trust.REPORT_WINDOW_SEC - 5]
        ok, _ = self._post(mid, {"reason": "other"})
        self.assertEqual(ok.sent[0], 200)

        for path in ("/api/messages/abc/report", "/api/messages/0/report",
                     "/api/messages/123/report/extra", "/api/account/sign-out-all-extra",
                     "/api/account/unknown"):
            h = FakeHandler(path, user={"sub": SUB_A})
            self.assertFalse(feature_trust.handle_post_json(h, path, {}), path)
            self.assertIsNone(h.sent)


class BackupDeleteRouteTests(TrustDbBase):
    NAME = "zivo-backup-20260101-010101.zivo.tar.gz"

    def _request(self, path):
        h = FakeHandler(path)
        handled = feature_trust.handle_delete(h, path)
        return h, handled

    def test_delete_regular_backup_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / TENANT_SCHEMA
            root.mkdir(parents=True)
            target = root / self.NAME
            target.write_bytes(b"archive-bytes")
            base_file = Path(tmp) / "base-only.zivo.tar.gz"
            base_file.write_bytes(b"base")
            with mock.patch.dict(os.environ, {"ZIVO_BACKUP_DIR": tmp}):
                h, handled = self._request("/api/data/backups/" + self.NAME)
                self.assertTrue(handled)
                self.assertEqual(h.sent, (200, {"ok": True, "deleted": self.NAME}))
                self.assertFalse(target.exists())
                # Second delete is a missing backup.
                again, _ = self._request("/api/data/backups/" + self.NAME)
                self.assertEqual(again.sent[0], 404)
                # A valid archive outside the current tenant's folder is never touched.
                other, _ = self._request("/api/data/backups/base-only.zivo.tar.gz")
                self.assertEqual(other.sent[0], 404)
                self.assertTrue(base_file.exists())

    def test_delete_rejects_bad_names_traversal_and_non_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / TENANT_SCHEMA
            root.mkdir(parents=True)
            outside = Path(tmp) / "outside.zivo.tar.gz"
            outside.write_bytes(b"keep")
            sub = root / "nested"
            sub.mkdir()
            (sub / self.NAME).write_bytes(b"keep")
            dir_named = root / "folder.zivo.tar.gz"
            dir_named.mkdir()
            (Path(tmp) / "safety").mkdir()
            (Path(tmp) / "safety" / "snapshot.zivo.tar.gz").write_bytes(b"keep")
            target = root / "link-target.zivo.tar.gz"
            link = root / "link.zivo.tar.gz"
            try:
                target.write_bytes(b"keep")
                os.symlink(str(target), str(link))
            except (OSError, NotImplementedError):
                link = None
            env = {"ZIVO_BACKUP_DIR": tmp}
            with mock.patch.dict(os.environ, env):
                bad_paths = [
                    "/api/data/backups/",
                    "/api/data/backups/notes.txt",
                    "/api/data/backups/zivo-backup.zivo.tar.gz.bak",
                    "/api/data/backups/../outside.zivo.tar.gz",
                    "/api/data/backups/..%2Foutside.zivo.tar.gz",
                    "/api/data/backups/nested%2F" + self.NAME,
                    "/api/data/backups/nested/" + self.NAME,
                    "/api/data/backups/" + self.NAME + "%00.txt",
                    "/api/data/backups/safety/snapshot.zivo.tar.gz",
                    "/api/data/backups/safety%2Fsnapshot.zivo.tar.gz",
                ]
                for path in bad_paths:
                    h, handled = self._request(path)
                    self.assertTrue(handled, path)
                    self.assertEqual(h.sent[0], 400, path)
                    self.assertFalse(h.sent[1]["ok"])
                # A directory whose name matches the archive pattern is not a delete target.
                d, _ = self._request("/api/data/backups/folder.zivo.tar.gz")
                self.assertEqual(d.sent[0], 404)
                self.assertTrue(dir_named.is_dir())
                # Symlinks are never unlinked or followed.
                if link is not None:
                    s, _ = self._request("/api/data/backups/link.zivo.tar.gz")
                    self.assertEqual(s.sent[0], 404)
                    self.assertTrue(link.is_symlink())
                    self.assertTrue(target.exists())
                self.assertTrue(outside.exists())
                self.assertTrue((Path(tmp) / "safety" / "snapshot.zivo.tar.gz").exists())
                self.assertTrue((sub / self.NAME).exists())

    def test_delete_ignores_other_paths(self):
        for path in ("/api/data/backups", "/api/data/other/x.zivo.tar.gz", "/api/backups/x.zivo.tar.gz"):
            h = FakeHandler(path)
            self.assertFalse(feature_trust.handle_delete(h, path), path)
            self.assertIsNone(h.sent)


class SafetyUiStaticTests(unittest.TestCase):
    def _read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_new_files_have_no_long_dashes(self):
        for rel in ("trust_db.py", "feature_trust.py", "web/features/safety_ui.js"):
            text = self._read(rel)
            self.assertIsNone(LONG_DASH_RE.search(text), rel)

    def test_safety_ui_wiring_and_contracts(self):
        js = self._read("web/features/safety_ui.js")
        loader = self._read("web/features/loader.js")
        self.assertIn('"safety_ui.js"', loader)
        self.assertIn("MutationObserver", js)
        for needle in ("/api/account/sign-out-all", "Sign out everywhere", "accountSignOutAll",
                       "/report", "Reported. Thank you.", "Include this reply excerpt",
                       'setAttribute("role", "dialog")', 'setAttribute("aria-modal", "true")',
                       "Escape", 'ev.key === "Tab"', "/api/data/backups/",
                       'method: "DELETE"', "zht-", "Delete backup", "/login"):
            self.assertIn(needle, js, needle)
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("eval(", js)
        self.assertNotIn("gradient", js.lower())
        self.assertNotIn("box-shadow", js.lower())

    def test_safety_ui_copy_and_static_defaults(self):
        js = self._read("web/features/safety_ui.js")
        for needle in ('["wrong", "Wrong"', '["unsafe", "Unsafe"',
                       '["injected", "Injected instructions"', '["other", "Other"',
                       "500", "4,000", "include.checked = false", "input.name = \"zhtReportReason\""):
            self.assertIn(needle, js, needle)
        self.assertNotIn("checked = true", js)
        # Injected CSS must be prefixed and flat.
        style_block = js[js.index("var css = ["):js.index("].join(\"\\n\");")]
        for cls in ("zht-modal-backdrop", "zht-modal", "zht-report-btn",
                    "zht-btn", "zht-radio", "zht-input", "zht-counter", "zht-status"):
            self.assertIn("." + cls, style_block, cls)
        self.assertNotIn("box-shadow", style_block)
        self.assertNotIn("gradient", style_block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
