#!/usr/bin/env python3
"""Tests for turn_id idempotency DB helpers (idempotency_db.py).

Uses the dedicated local database ``zivo_ws_i`` and unique per-class schemas
that are dropped afterwards.
"""
import os
import unittest
import uuid

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_i"

import history_db
import idempotency_db
import tenant


def _as(schema, fn):
    tokens = tenant.activate(schema, None)
    try:
        return fn()
    finally:
        tenant.reset(tokens)


def _turn_id_of(schema, message_id):
    with history_db._raw_connect(schema) as conn:
        row = conn.execute("SELECT turn_id FROM messages WHERE id = %s", (message_id,)).fetchone()
    return row["turn_id"] if row else None


class IdempotencyDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas = ["u_ws_" + uuid.uuid4().hex[:10], "u_ws_" + uuid.uuid4().hex[:10]]
        for sc in cls.schemas:
            _as(sc, lambda sc=sc: history_db.ensure_user_schema(sc))

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect("public") as conn:
                for sc in cls.schemas:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                conn.commit()
        except Exception:
            pass
        for sc in cls.schemas:
            history_db._SCHEMA_READY.discard((history_db.database_url(), sc))

    def setUp(self):
        for sc in self.schemas:
            try:
                with history_db._raw_connect(sc) as conn:
                    conn.execute("DELETE FROM doc_citations")
                    conn.execute("DELETE FROM review_attempts")
                    conn.execute("DELETE FROM review_items")
                    conn.execute("DELETE FROM messages")
                    conn.execute("DELETE FROM chat_sessions")
                    conn.commit()
            except Exception:
                pass

    def _save(self, schema, sid, user_text, reply, **kw):
        return _as(schema, lambda: history_db.save_turn(sid, user_text, reply, **kw))

    # ------------------------------------------------------------------
    def test_attach_existing_and_find_saved_turn_shapes(self):
        a, b = self.schemas
        quiz = {"question": "What is 2 + 2?", "options": ["3", "4"], "answer": 1}
        saved = self._save(a, "sess-1", "Hello there", "The reply text", quiz=quiz,
                           sources=[{"title": "Example", "url": "https://example.com"}])
        uid = saved["user_message_id"]
        aid = saved["assistant_message_id"]
        tid = "turn-abc_123-XYZ"

        att = _as(a, lambda: idempotency_db.attach_turn_id(uid, tid, session_id="sess-1"))
        self.assertTrue(att["ok"])
        self.assertTrue(att["attached"])
        self.assertFalse(att["duplicate"])
        self.assertEqual(att["user_message_id"], uid)
        self.assertEqual(att["session_id"], "sess-1")
        self.assertEqual(att["turn_id"], tid)
        self.assertEqual(_turn_id_of(a, uid), tid)

        minimum = _as(a, lambda: idempotency_db.existing_turn("sess-1", tid))
        self.assertIsNotNone(minimum)
        self.assertEqual(minimum["user_message_id"], uid)
        self.assertEqual(minimum["assistant_message_id"], aid)
        self.assertEqual(minimum["user_id"], uid)
        self.assertEqual(minimum["assistant_id"], aid)
        self.assertEqual(minimum["reply"], "The reply text")
        self.assertEqual(minimum["transcript"], "Hello there")
        self.assertEqual(minimum["turn_index"], 1)
        self.assertIsNone(_as(a, lambda: idempotency_db.existing_turn("sess-1", "other-turn")))
        self.assertIsNone(_as(a, lambda: idempotency_db.existing_turn("other-sess", tid)))
        self.assertIsNone(_as(a, lambda: idempotency_db.existing_turn("sess-1", "bad turn id")))
        self.assertIsNone(_as(a, lambda: idempotency_db.existing_turn("sess-1", "")))

        full = idempotency_db.find_saved_turn(a, "sess-1", tid)
        self.assertTrue(full["ok"])
        self.assertTrue(full["replay"])
        self.assertEqual(full["session_id"], "sess-1")
        self.assertEqual(full["turn_id"], tid)
        self.assertEqual(full["user_message_id"], uid)
        self.assertEqual(full["assistant_message_id"], aid)
        self.assertEqual(full["turn_index"], 1)
        self.assertEqual(full["reply"], "The reply text")
        self.assertEqual(full["transcript"], "Hello there")
        self.assertEqual(full["quiz"]["answer"], 1)
        self.assertEqual(full["sources"][0]["title"], "Example")
        self.assertIsInstance(full["blocks"], list)
        self.assertEqual(full["user_message"]["id"], uid)
        self.assertEqual(full["user_message"]["content"], "Hello there")
        self.assertEqual(full["assistant_message"]["id"], aid)
        self.assertEqual(full["assistant_message"]["content"], "The reply text")
        self.assertEqual(full["assistant_message"]["quiz"]["answer"], 1)
        self.assertIsInstance(full["assistant_message"]["review_items"], list)
        self.assertIsInstance(full["review_items"], list)
        self.assertEqual(full["title"], "Hello there")
        self.assertEqual(full["session_title"], "Hello there")
        self.assertEqual(full["message_count"], 2)
        self.assertIsNotNone(full["updated_at"])
        for key in ("diagram", "diagram_engine", "diagram_job", "reasoning_effort",
                    "dictation", "llm_runner", "usage"):
            self.assertIn(key, full)

        # Other tenant and shorthand forms plus caller tenant context preservation.
        self.assertIsNone(idempotency_db.find_saved_turn(b, "sess-1", tid))

        def inside_a():
            self.assertEqual(idempotency_db.find_saved_turn(None, "sess-1", tid)["assistant_message_id"], aid)
            self.assertEqual(idempotency_db.find_saved_turn("sess-1", tid)["assistant_message_id"], aid)
            self.assertEqual(idempotency_db.find_saved_turn(a, "sess-1", tid)["assistant_message_id"], aid)
            # Explicit other tenant does not leak and restores the active tenant.
            self.assertIsNone(idempotency_db.find_saved_turn(b, "sess-1", tid))
            self.assertEqual(tenant.current_schema(), a)
            return True

        self.assertTrue(_as(a, inside_a))
        self.assertEqual(tenant.current_schema(), "public")
        self.assertEqual(idempotency_db.find_saved_turn("sess-1", tid), None)
        with self.assertRaises(ValueError):
            idempotency_db.find_saved_turn("bad schema!", "sess-1", tid)

    def test_attach_idempotent_conflict_and_unique_index(self):
        a = self.schemas[0]
        s1 = self._save(a, "sess-c", "First", "Reply one")
        s2 = self._save(a, "sess-c", "Second", "Reply two")
        uid1, uid2 = s1["user_message_id"], s2["user_message_id"]
        tid = "turn-conflict-1"

        res = _as(a, lambda: idempotency_db.attach_turn_id(uid1, tid))
        self.assertTrue(res["attached"])
        again = _as(a, lambda: idempotency_db.attach_turn_id(uid1, tid))
        self.assertTrue(again["ok"])
        self.assertFalse(again["attached"])
        self.assertTrue(again["already"])
        self.assertFalse(again["duplicate"])

        conflict = _as(a, lambda: idempotency_db.attach_turn_id(uid2, tid))
        self.assertTrue(conflict["ok"])
        self.assertFalse(conflict["attached"])
        self.assertTrue(conflict["duplicate"])
        self.assertTrue(conflict["conflict"])
        self.assertEqual(conflict["existing_user_message_id"], uid1)
        self.assertIsNone(_turn_id_of(a, uid2))

        # Same turn id in a different session is allowed by the partial index.
        other_session = self._save(a, "sess-other", "Third", "Reply three")
        ok_other = _as(a, lambda: idempotency_db.attach_turn_id(other_session["user_message_id"], tid))
        self.assertTrue(ok_other["attached"])
        self.assertIsNotNone(_as(a, lambda: idempotency_db.existing_turn("sess-other", tid)))

        # Attaching to an assistant message or unknown id is rejected.
        not_user = _as(a, lambda: idempotency_db.attach_turn_id(s1["assistant_message_id"], "turn-x"))
        self.assertFalse(not_user["ok"])
        missing = _as(a, lambda: idempotency_db.attach_turn_id(99999999, "turn-x"))
        self.assertFalse(missing["ok"])
        wrong_session = _as(a, lambda: idempotency_db.attach_turn_id(uid2, "turn-y", session_id="sess-other"))
        self.assertFalse(wrong_session["ok"])

        # The DB unique partial index backs the helper.
        import psycopg
        with self.assertRaises(psycopg.errors.UniqueViolation) as unique_ctx:
            with history_db._raw_connect(a) as conn:
                conn.execute(
                    "INSERT INTO messages (session_id, turn_index, role, content, turn_id) "
                    "VALUES ('sess-c', 99, 'user', 'dup', %s)",
                    (tid,),
                )
        self.assertTrue(idempotency_db.is_turn_conflict(unique_ctx.exception))
        self.assertFalse(idempotency_db.is_turn_conflict(ValueError("x")))

        # Invalid inputs.
        with self.assertRaises(ValueError):
            idempotency_db.attach_turn_id(uid1, "bad turn id")
        with self.assertRaises(ValueError):
            idempotency_db.attach_turn_id(uid1, "")
        with self.assertRaises(ValueError):
            idempotency_db.attach_turn_id(uid1, "x" * 97)
        with self.assertRaises(ValueError):
            idempotency_db.attach_turn_id(0, "turn-ok")
        with self.assertRaises(ValueError):
            idempotency_db.attach_turn_id(True, "turn-ok")

    def test_set_latest_and_record_turn_id(self):
        a = self.schemas[0]
        s1 = self._save(a, "sess-l", "First q", "First a")
        s2 = self._save(a, "sess-l", "Second q", "Second a")
        r = _as(a, lambda: idempotency_db.set_user_turn_id_for_latest("sess-l", "turn-latest-1"))
        self.assertTrue(r["attached"])
        self.assertEqual(r["user_message_id"], s2["user_message_id"])
        self.assertEqual(_turn_id_of(a, s2["user_message_id"]), "turn-latest-1")
        self.assertIsNone(_turn_id_of(a, s1["user_message_id"]))

        again = _as(a, lambda: idempotency_db.set_user_turn_id_for_latest("sess-l", "turn-latest-1"))
        self.assertTrue(again["already"])
        self.assertFalse(again["attached"])

        other = _as(a, lambda: idempotency_db.set_user_turn_id_for_latest("sess-l", "turn-latest-2"))
        self.assertFalse(other["ok"])
        self.assertFalse(other["attached"])
        self.assertIsNone(_turn_id_of(a, s1["user_message_id"]))

        # Conflict: turn id already belongs to another user message in the session.
        conflict = _as(a, lambda: idempotency_db.set_user_turn_id_for_latest("sess-l", "turn-latest-1"))
        self.assertTrue(conflict["already"])

        missing = _as(a, lambda: idempotency_db.set_user_turn_id_for_latest("no-such-session", "turn-x"))
        self.assertFalse(missing["ok"])
        with self.assertRaises(ValueError):
            idempotency_db.set_user_turn_id_for_latest("", "turn-x")
        with self.assertRaises(ValueError):
            idempotency_db.set_user_turn_id_for_latest("sess-l", "bad id")

        # record_turn_id dispatches to attach or latest.
        s_other = self._save(a, "sess-r", "Q", "A")
        rec = _as(a, lambda: idempotency_db.record_turn_id("sess-r", "turn-rec-1",
                                                          user_message_id=s_other["user_message_id"]))
        self.assertTrue(rec["attached"])
        self.assertEqual(rec["user_message_id"], s_other["user_message_id"])
        rec2 = _as(a, lambda: idempotency_db.record_turn_id("sess-r", "turn-rec-2"))
        self.assertFalse(rec2["ok"])
        self.assertIn("different turn_id", rec2["error"])
        self.assertIsNotNone(_as(a, lambda: idempotency_db.existing_turn("sess-r", "turn-rec-1")))

        # Conflict path in set_latest: insert a new latest user row with NULL turn_id
        # while the turn id is already used by an earlier row in a rerun scenario is
        # covered by attach conflict; here verify set_latest against another row's id.
        s3 = self._save(a, "sess-r", "Q2", "A2")
        self.assertIsNone(_turn_id_of(a, s3["user_message_id"]))
        # Force a conflict by manually inserting a row with turn-rec-1 in another
        # session is allowed; the unique index is per (session_id, turn_id).

    def test_external_conn_savepoint_rollback_and_commit(self):
        a = self.schemas[0]
        tokens = tenant.activate(a, None)
        try:
            rollback_uid = None
            with self.assertRaises(RuntimeError):
                with history_db._connect() as conn:
                    with conn.transaction():
                        conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('tx-roll', 't')")
                        rollback_uid = conn.execute(
                            "INSERT INTO messages (session_id, turn_index, role, content) "
                            "VALUES ('tx-roll', 1, 'user', 'hi') RETURNING id"
                        ).fetchone()["id"]
                        res = idempotency_db.attach_turn_id(rollback_uid, "turn-roll-1", conn=conn)
                        self.assertTrue(res["attached"])
                        raise RuntimeError("rollback")
            self.assertIsNone(_turn_id_of(a, rollback_uid))
            with history_db._connect() as conn:
                self.assertIsNone(conn.execute(
                    "SELECT id FROM chat_sessions WHERE id = 'tx-roll'"
                ).fetchone())

            commit_uid = None
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('tx-ok', 't')")
                    commit_uid = conn.execute(
                        "INSERT INTO messages (session_id, turn_index, role, content) "
                        "VALUES ('tx-ok', 1, 'user', 'hi') RETURNING id"
                    ).fetchone()["id"]
                    res = idempotency_db.attach_turn_id(commit_uid, "turn-ok-1", conn=conn)
                    self.assertTrue(res["attached"])
            self.assertEqual(_turn_id_of(a, commit_uid), "turn-ok-1")

            # Unique conflict inside an external transaction uses a savepoint and
            # leaves the outer transaction usable.
            saved = history_db.save_turn("sess-sv", "first", "reply")
            idempotency_db.attach_turn_id(saved["user_message_id"], "turn-conflict-1", session_id="sess-sv")
            dup_uid = None
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('sess-sv', 't') ON CONFLICT (id) DO NOTHING")
                    dup_uid = conn.execute(
                        "INSERT INTO messages (session_id, turn_index, role, content) "
                        "VALUES ('sess-sv', 5, 'user', 'dup') RETURNING id"
                    ).fetchone()["id"]
                    res = idempotency_db.attach_turn_id(dup_uid, "turn-conflict-1", conn=conn)
                    self.assertTrue(res["ok"])
                    self.assertTrue(res["duplicate"])
                    self.assertEqual(res["existing_user_message_id"], saved["user_message_id"])
                    conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('sess-after', 't')")
                    conn.execute(
                        "INSERT INTO messages (session_id, turn_index, role, content) "
                        "VALUES ('sess-after', 1, 'user', 'after')"
                    )
            self.assertIsNone(_turn_id_of(a, dup_uid))
            with history_db._raw_connect(a) as conn:
                row = conn.execute("SELECT count(*) AS n FROM messages WHERE session_id = 'sess-after'").fetchone()
            self.assertEqual(row["n"], 1)

            # set_user_turn_id_for_latest also handles a conflict with its savepoint.
            conn = history_db._connect()
            try:
                with conn.transaction():
                    conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('sess-sv2', 't')")
                    conn.execute("INSERT INTO messages (session_id, turn_index, role, content, turn_id) "
                                 "VALUES ('sess-sv2', 1, 'user', 'has id', 'turn-taken')")
                    latest = conn.execute(
                        "INSERT INTO messages (session_id, turn_index, role, content) "
                        "VALUES ('sess-sv2', 2, 'user', 'latest') RETURNING id"
                    ).fetchone()["id"]
                    res2 = idempotency_db.set_user_turn_id_for_latest("sess-sv2", "turn-taken", conn=conn)
                    self.assertTrue(res2["duplicate"])
                    self.assertNotEqual(res2["existing_user_message_id"], latest)
                    # Outer transaction still alive after savepoint rollback.
                    conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('sess-sv3', 't')")
            finally:
                conn.close()
            with history_db._raw_connect(a) as conn:
                row = conn.execute("SELECT id FROM chat_sessions WHERE id = 'sess-sv3'").fetchone()
                self.assertIsNotNone(row)
                latest_tid = conn.execute("SELECT turn_id FROM messages WHERE id = %s", (latest,)).fetchone()["turn_id"]
                self.assertIsNone(latest_tid)
        finally:
            tenant.reset(tokens)

    def test_incomplete_turn_returns_none_until_assistant_saved(self):
        a = self.schemas[0]
        tid = "turn-incomplete-1"
        with history_db._raw_connect(a) as conn:
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('sess-inc', 't')")
            uid = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, turn_id) "
                "VALUES ('sess-inc', 1, 'user', 'pending question', %s) RETURNING id",
                (tid,),
            ).fetchone()["id"]
            conn.commit()
        self.assertIsNone(_as(a, lambda: idempotency_db.existing_turn("sess-inc", tid)))
        self.assertIsNone(idempotency_db.find_saved_turn(a, "sess-inc", tid))
        with history_db._raw_connect(a) as conn:
            aid = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content) "
                "VALUES ('sess-inc', 1, 'assistant', 'saved answer') RETURNING id"
            ).fetchone()["id"]
            conn.commit()
        ex = _as(a, lambda: idempotency_db.existing_turn("sess-inc", tid))
        self.assertIsNotNone(ex)
        self.assertEqual(ex["user_message_id"], uid)
        self.assertEqual(ex["assistant_message_id"], aid)
        self.assertEqual(ex["reply"], "saved answer")
        full = idempotency_db.find_saved_turn(a, "sess-inc", tid)
        self.assertEqual(full["reply"], "saved answer")
        self.assertEqual(full["transcript"], "pending question")


if __name__ == "__main__":
    unittest.main()
