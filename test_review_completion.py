#!/usr/bin/env python3
"""Learning Ledger completion tests: backfill, typed seeding, quiz packs, attempt
grading, idempotency, leech rescue, insights, forecast, enriched bank, exam misses
and feature routes. Uses the dedicated local database zivo_ws_a."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_a"

import feature_ledger
import history_db
import ledger_db
import review_scheduler
import tenant

SCHEMA = "ws_a_review_test"

QUIZ = {
    "question": "Why does ice float on water?",
    "options": [
        "Ice is warmer than liquid water",
        "Water expands when it freezes, so ice is less dense",
        "Ice contains trapped air only",
        "Ice has a lower melting point",
    ],
    "answer": 1,
    "explanation": "Water molecules form an open lattice when freezing, so ice is less dense than liquid water.",
}
QUIZ_2 = {
    "question": "Which gas do plants absorb for photosynthesis?",
    "options": ["Oxygen", "Nitrogen", "Carbon dioxide", "Hydrogen"],
    "answer": 2,
    "explanation": "Plants take in carbon dioxide and release oxygen during photosynthesis.",
}
FC = {
    "type": "flashcards",
    "title": "Water facts",
    "cards": [
        {"front": "When did India become independent?", "back": "15 August 1947"},
        {"front": "When was the Constitution adopted?", "back": "26 November 1949"},
        {"front": "When did the Constitution come into force?", "back": "26 January 1950"},
    ],
}
CLOZE = {
    "type": "cloze",
    "items": [
        {"text": "The capital of France is {{Paris|City of Paris}} and the river is the {{Seine|River Seine}}."},
    ],
}
SHORT = {
    "type": "shortanswer",
    "prompt": "How many states are in India?",
    "accepted": ["28", "twenty eight", "twenty-eight"],
    "explanation": "India has 28 states.",
}
WORKED = {
    "type": "worked",
    "problem": "A car travels 100 m in 10 s. Find its speed.",
    "steps": [
        {"title": "Identify values", "detail": "distance = 100 m, time = 10 s"},
        {"title": "Divide", "detail": "100 / 10"},
    ],
    "answer": {"value": 10, "unit": "m/s", "tolerance": 0.05},
    "explanation": "10 m/s.",
}
CR = {
    "type": "codereview",
    "title": "Check this Python function",
    "language": "Python",
    "prompt": "This function should return the last item in a non-empty list. Does it meet that contract?",
    "code": "def last_item(items):\n    return items[len(items)]",
    "task": "check", "verdict": "buggy", "difficulty": "core", "bug_family": "boundary",
    "line": 2, "line_end": 2,
    "explanation": "A list of length n has valid indexes 0 through n-1, so items[len(items)] reads one slot past the end.",
    "key_points": ["len(items) is one past the last valid index", "valid indexes are 0 through len(items) - 1"],
    "fix": "return items[len(items) - 1]",
    "checks": [{"input": "[1, 2, 3]", "expected": "3"}],
}
CR2 = {
    "type": "codereview",
    "title": "Check this Python function",
    "language": "Python",
    "prompt": "This function should greet a name. Does it meet that contract?",
    "code": "def greet(name):\n    return name",
    "task": "check", "verdict": "buggy", "difficulty": "core", "bug_family": "control_logic",
    "line": 1, "line_end": 1,
    "explanation": "The function returns the name instead of greeting it.",
    "key_points": ["the function should return a greeting", "returning name alone does not greet"],
    "fix": "return 'Hello ' + name",
    "checks": [{"input": "Ada", "expected": "Hello Ada"}],
}


class _FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, payload, ctype="application/json", extra_headers=None):
        self.sent = (code, payload)


class LedgerBase(unittest.TestCase):
    def setUp(self):
        self._tokens = tenant.activate(SCHEMA, None)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % SCHEMA)
        history_db._SCHEMA_READY.discard((history_db.database_url(), SCHEMA))
        history_db.init_db(force=True)

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % SCHEMA)
        history_db._SCHEMA_READY.discard((history_db.database_url(), SCHEMA))
        tenant.reset(self._tokens)

    def _q(self, sql, params=()):
        with history_db._connect() as conn:
            return conn.execute(sql, params).fetchall()

    def _one(self, sql, params=()):
        with history_db._connect() as conn:
            return conn.execute(sql, params).fetchone()

    def _exec(self, sql, params=()):
        with history_db._connect() as conn:
            with conn.transaction():
                conn.execute(sql, params)

    def _item_by_key(self, key):
        return self._one("SELECT * FROM review_items WHERE item_key = %s", (key,))

    def _seed_message(self, sid, text, reply, **kw):
        saved = history_db.save_turn(sid, text, reply, **kw)
        items = ledger_db.seed_for_message(saved["assistant_message_id"])
        return saved, items


class BackfillAndSeedTests(LedgerBase):
    def test_backfill_marks_core_metadata_seeds_typed_and_preserves_schedules(self):
        saved = history_db.save_turn("bf-core", "Why does ice float?", "Density.", quiz=QUIZ, blocks=[FC])
        mid = saved["assistant_message_id"]
        q_item = self._item_by_key("q:%d" % mid)
        self.assertTrue(q_item["fingerprint"])
        future = datetime.now(timezone.utc) + timedelta(days=5)
        self._exec(
            "UPDATE review_items SET reps = 3, interval_days = 8, ease = 2.3, due_at = %s WHERE id = %s",
            (future, q_item["id"]),
        )
        s2 = history_db.save_turn("bf-typed", "Practice", "Try these.", blocks=[CLOZE, SHORT, CR])
        mid2 = s2["assistant_message_id"]
        self._exec(
            "UPDATE messages SET code_reviews = %s WHERE id = %s",
            (history_db._jsonb({"2": {"status": "wrong", "marked": [1], "explanation": "wrong line", "reason": "wrong", "attempts": 1}}), mid2),
        )
        s3 = history_db.save_turn("bf-cr-solved", "Bug", "Solved.", blocks=[CR2])
        mid3 = s3["assistant_message_id"]
        self._exec(
            "UPDATE messages SET code_reviews = %s WHERE id = %s",
            (history_db._jsonb({"0": {"status": "solved", "marked": [1], "explanation": "exact fix", "reason": "exact", "attempts": 1}}), mid3),
        )
        self.assertTrue(ledger_db.ensure_ledger_backfill())
        self.assertFalse(ledger_db.ensure_ledger_backfill())
        marker = self._one("SELECT v19_backfilled_at FROM review_sync_state WHERE id = 1")
        self.assertIsNotNone(marker["v19_backfilled_at"])

        q_after = self._item_by_key("q:%d" % mid)
        self.assertEqual(q_after["reps"], 3)
        self.assertEqual(q_after["interval_days"], 8.0)
        self.assertEqual(q_after["ease"], 2.3)
        self.assertEqual(q_after["due_at"], future)
        self.assertTrue(q_after["fingerprint"])
        self.assertEqual(q_after["card_type"], "choice")
        fc_items = self._q("SELECT * FROM review_items WHERE item_key LIKE %s", ("f:%d:%%" % mid,))
        self.assertEqual(len(fc_items), 3)
        for row in fc_items:
            self.assertTrue(row["fingerprint"])
            self.assertEqual(row["card_type"], "basic")

        cloze_item = self._item_by_key("p:%d:0" % mid2)
        short_item = self._item_by_key("p:%d:1" % mid2)
        cr_item = self._item_by_key("cr:%d:2" % mid2)
        self.assertEqual(cloze_item["kind"], "cloze")
        self.assertEqual(short_item["kind"], "shortanswer")
        self.assertEqual(cr_item["kind"], "codereview")
        self.assertEqual(cr_item["card_type"], "bug")
        payload_text = json.dumps(cloze_item["payload"])
        self.assertNotIn("Paris", payload_text)
        self.assertNotIn("Seine", payload_text)
        self.assertNotIn("answers", payload_text)
        self.assertNotIn("accepted", json.dumps(short_item["payload"]))
        self.assertNotIn("line", cr_item["payload"])
        self.assertNotIn("fix", cr_item["payload"])
        self.assertIsNone(self._item_by_key("cr:%d:0" % mid3))
        # A second backfill call is idempotent and never duplicates rows.
        before = self._one("SELECT count(*) AS n FROM review_items")["n"]
        ledger_db.ensure_ledger_backfill()
        self.assertEqual(self._one("SELECT count(*) AS n FROM review_items")["n"], before)

    def test_seed_for_message_is_idempotent_and_sets_public_payloads(self):
        saved = history_db.save_turn(
            "seed-msg", "Practice", "Here you go.", quiz=QUIZ, blocks=[FC, CLOZE, SHORT],
        )
        mid = saved["assistant_message_id"]
        rows = ledger_db.seed_for_message(mid)
        keys = {r["item_key"]: r for r in rows}
        self.assertIn("q:%d" % mid, keys)
        self.assertIn("f:%d:0:0" % mid, keys)
        self.assertIn("p:%d:1" % mid, keys)
        self.assertIn("p:%d:2" % mid, keys)
        q = self._item_by_key("q:%d" % mid)
        self.assertEqual(q["card_type"], "choice")
        self.assertTrue(q["fingerprint"])
        cloze = self._item_by_key("p:%d:1" % mid)
        self.assertEqual(cloze["source_session_id"], "seed-msg")
        self.assertEqual(cloze["source_message_id"], mid)
        self.assertEqual(cloze["topic"], "Practice")
        self.assertTrue(cloze["payload"]["items"])
        self.assertNotIn("Paris", json.dumps(cloze["payload"]))
        short = self._item_by_key("p:%d:2" % mid)
        self.assertEqual(short["payload"]["prompt"], SHORT["prompt"])
        self.assertNotIn("accepted", short["payload"])

        saved2 = history_db.save_turn("seed-w", "Work", "Worked.", blocks=[WORKED, CR])
        mid2 = saved2["assistant_message_id"]
        self._exec(
            "UPDATE messages SET code_reviews = %s WHERE id = %s",
            (history_db._jsonb({"1": {"status": "wrong", "marked": [1], "explanation": "bad", "reason": "wrong", "attempts": 1}}), mid2),
        )
        ledger_db.seed_for_message(mid2)
        worked = self._item_by_key("p:%d:0" % mid2)
        self.assertEqual(worked["kind"], "worked")
        self.assertEqual(worked["payload"]["problem"], WORKED["problem"])
        self.assertNotIn("answer", json.dumps(worked["payload"]).lower())
        cr = self._item_by_key("cr:%d:1" % mid2)
        self.assertEqual(cr["kind"], "codereview")
        self.assertEqual(cr["payload"]["code"], CR["code"])
        self.assertNotIn("line", cr["payload"])
        self.assertNotIn("explanation", cr["payload"])

        self._exec("UPDATE review_items SET reps = 2, due_at = now() + interval '3 days' WHERE id = %s", (q["id"],))
        ids_before = {r["item_key"]: r["id"] for r in self._q("SELECT id, item_key FROM review_items")}
        ledger_db.seed_for_message(mid)
        ledger_db.seed_for_message(mid2)
        ids_after = {r["item_key"]: r["id"] for r in self._q("SELECT id, item_key FROM review_items")}
        self.assertEqual(ids_before, ids_after)
        q2 = self._item_by_key("q:%d" % mid)
        self.assertEqual(q2["reps"], 2)
        self.assertEqual(ledger_db.seed_for_message(999999), [])

        expected = ledger_db.expected_review_item_keys(mid, QUIZ, [FC, CLOZE, SHORT], {})
        self.assertIn("p:%d:1" % mid, expected)
        self.assertIn("f:%d:0:0" % mid, expected)
        self.assertEqual(
            sorted(expected),
            sorted(k for k in ids_after if k.startswith(("q:%d" % mid, "f:%d" % mid, "p:%d" % mid))),
        )

    def test_seed_quiz_pack_items_idempotent_without_resetting_schedule(self):
        pack = history_db.create_quiz_pack("Pack", "Biology", "notes", [
            {"question": "Q1?", "options": ["a", "b", "c", "d"], "answer": 1, "explanation": "e1"},
            {"question": "Q2?", "options": ["a", "b", "c", "d"], "answer": 2, "explanation": "e2"},
        ])
        # create_quiz_pack already seeds the ledger; calling the seeder again is a no-op.
        rows = self._q("SELECT * FROM review_items WHERE item_key LIKE %s", ("b:%",))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["kind"] for r in rows}, {"quiz"})
        self.assertEqual({r["card_type"] for r in rows}, {"choice"})
        self.assertTrue(all(r["fingerprint"] and r["item_key"] == "b:" + r["fingerprint"] for r in rows))
        first = ledger_db.seed_quiz_pack_items(pack["pack_id"])
        self.assertEqual(first["added"], 0)
        self.assertEqual(first["existing"], 2)
        target = rows[0]
        due = datetime.now(timezone.utc) + timedelta(days=9)
        self._exec("UPDATE review_items SET reps = 4, due_at = %s WHERE id = %s", (due, target["id"]))
        second = ledger_db.seed_quiz_pack_items(pack["pack_id"])
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["existing"], 2)
        again = self._one("SELECT reps, due_at FROM review_items WHERE id = %s", (target["id"],))
        self.assertEqual(again["reps"], 4)
        self.assertEqual(again["due_at"], due)
        self.assertEqual(ledger_db.seed_quiz_pack_items(999999)["total"], 0)


class AttemptTests(LedgerBase):
    def test_quiz_attempt_stats_idempotency_and_validation(self):
        saved, _rows = self._seed_message("att-quiz", "Why does ice float?", "Because density.", quiz=QUIZ)
        mid = saved["assistant_message_id"]
        q = self._item_by_key("q:%d" % mid)
        t0 = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)
        wrong = ledger_db.attempt(q["id"], 0, confidence="sure", hints_used=1, elapsed_ms=1250,
                                  op_id="op_quiz_0001", now=t0)
        self.assertTrue(wrong["ok"])
        self.assertFalse(wrong["correct"])
        self.assertEqual(wrong["grade"], "again")
        self.assertTrue(wrong["sure_but_wrong"])
        self.assertTrue(wrong["show_remediation"])
        self.assertEqual(wrong["item"]["kind"], "quiz")
        self.assertEqual(wrong["item"]["card_type"], "choice")
        self.assertEqual(wrong["item"]["last_grade"], "again")
        self.assertEqual(datetime.fromisoformat(wrong["item"]["due_at"]), t0 + timedelta(minutes=10))
        self.assertEqual(wrong["summary"]["attempts_total"], 1)
        self.assertEqual(wrong["summary_counts"]["total_items"], 1)
        self.assertIn("correct_answer", wrong["detail"])

        bank = self._one("SELECT * FROM question_bank WHERE fingerprint = %s", (q["fingerprint"],))
        self.assertIsNotNone(bank)
        self.assertEqual(bank["attempts"], 1)
        self.assertEqual(bank["correct"], 0)
        self.assertEqual(bank["wrong_counts"], [1, 0, 0, 0])
        self.assertIsNotNone(bank["last_attempted_at"])

        dup = ledger_db.attempt(q["id"], 0, confidence="sure", hints_used=1, elapsed_ms=1250,
                                op_id="op_quiz_0001", now=t0)
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["attempt_id"], wrong["attempt_id"])
        self.assertEqual(len(self._q("SELECT * FROM review_attempts WHERE item_id = %s", (q["id"],))), 1)
        self.assertEqual(self._one("SELECT attempts FROM question_bank WHERE id = %s", (bank["id"],))["attempts"], 1)
        with history_db._connect() as conn:
            ops = conn.execute("SELECT * FROM client_ops WHERE op_id = 'op_quiz_0001'").fetchall()
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0]["kind"], "review_attempt")

        right = ledger_db.attempt(q["id"], 1, confidence="unsure", elapsed_ms=500,
                                  op_id="op_quiz_0002", now=t0 + timedelta(minutes=1))
        self.assertTrue(right["correct"])
        self.assertEqual(right["grade"], "good")
        self.assertFalse(right["sure_but_wrong"])
        self.assertFalse(right["show_remediation"])
        bank2 = self._one("SELECT * FROM question_bank WHERE id = %s", (bank["id"],))
        self.assertEqual(bank2["attempts"], 2)
        self.assertEqual(bank2["correct"], 1)
        self.assertEqual(bank2["wrong_counts"], [1, 0, 0, 0])

        self.assertIsNone(ledger_db.attempt(999999, 0))
        for bad in (None, True, "1", -1, 4, 1.5):
            with self.assertRaises(ValueError):
                ledger_db.attempt(q["id"], bad)
        with self.assertRaises(ValueError):
            ledger_db.attempt(q["id"], 1, confidence="purple")
        with self.assertRaises(ValueError):
            ledger_db.attempt(q["id"], 1, hints_used=99)
        with self.assertRaises(ValueError):
            ledger_db.attempt(q["id"], 1, hints_used=True)
        with self.assertRaises(ValueError):
            ledger_db.attempt(q["id"], 1, elapsed_ms="slow")
        with self.assertRaises(ValueError):
            ledger_db.attempt(q["id"], 1, op_id="short")
        saved_fc = history_db.save_turn("att-fc", "Cards", "Here.", blocks=[FC])
        ledger_db.seed_for_message(saved_fc["assistant_message_id"])
        fc = self._item_by_key("f:%d:0:0" % saved_fc["assistant_message_id"])
        with self.assertRaises(ValueError):
            ledger_db.attempt(fc["id"], 1)

    def test_typed_attempts_grade_and_store_details(self):
        saved, _ = self._seed_message("att-typed", "Practice", "Here.", blocks=[CLOZE, SHORT, WORKED])
        mid = saved["assistant_message_id"]
        cloze = self._item_by_key("p:%d:0" % mid)
        short = self._item_by_key("p:%d:1" % mid)
        worked = self._item_by_key("p:%d:2" % mid)

        all_right = ledger_db.attempt(cloze["id"], ["Paris", "Seine"])
        self.assertTrue(all_right["correct"])
        self.assertEqual(all_right["grade"], "good")
        self.assertEqual(all_right["score"], 1.0)
        self.assertEqual(all_right["detail"]["grade"]["score"], 2)
        self.assertEqual(all_right["detail"]["grade"]["total"], 2)
        partial = ledger_db.attempt(cloze["id"], ["Paris", ""])
        self.assertFalse(partial["correct"])
        self.assertEqual(partial["grade"], "hard")
        self.assertEqual(partial["score"], 0.5)
        zero = ledger_db.attempt(cloze["id"], ["", ""])
        self.assertEqual(zero["grade"], "again")
        self.assertEqual(zero["score"], 0.0)
        for bad in ("Paris", [1, 2], {"a": 1}, [True], None):
            with self.assertRaises(ValueError):
                ledger_db.attempt(cloze["id"], bad)

        self.assertTrue(ledger_db.attempt(short["id"], "28")["correct"])
        wrong_short = ledger_db.attempt(short["id"], "29")
        self.assertFalse(wrong_short["correct"])
        self.assertEqual(wrong_short["grade"], "again")
        for bad in ("", "   ", 28, None, ["28"]):
            with self.assertRaises(ValueError):
                ledger_db.attempt(short["id"], bad)

        self.assertTrue(ledger_db.attempt(worked["id"], "10 m/s")["correct"])
        self.assertFalse(ledger_db.attempt(worked["id"], "12 m/s")["correct"])
        with self.assertRaises(ValueError):
            ledger_db.attempt(worked["id"], "")

        row = self._one("SELECT response, detail FROM review_attempts WHERE item_id = %s ORDER BY id DESC LIMIT 1", (cloze["id"],))
        self.assertEqual(row["response"], ["", ""])
        self.assertEqual(row["detail"]["kind"], "cloze")

    def test_codereview_attempt_updates_message_state(self):
        saved = history_db.save_turn("att-cr", "Find bug", "Try this.", blocks=[CR])
        mid = saved["assistant_message_id"]
        self._exec(
            "UPDATE messages SET code_reviews = %s WHERE id = %s",
            (history_db._jsonb({"0": {"status": "wrong", "marked": [1], "explanation": "first try", "reason": "wrong", "attempts": 1}}), mid),
        )
        ledger_db.seed_for_message(mid)
        cr = self._item_by_key("cr:%d:0" % mid)
        self.assertIsNotNone(cr)
        wrong = ledger_db.attempt(cr["id"], {"marked": [1], "explanation": "It reads one past the end.", "action": "check", "verdict_choice": "buggy"})
        self.assertFalse(wrong["correct"])
        self.assertEqual(wrong["grade"], "again")
        self.assertEqual(wrong["detail"]["status"], "wrong")
        solved = ledger_db.attempt(cr["id"], {"marked": [2], "explanation": "len(items) is one past the last valid index; valid indexes are 0 through len(items) - 1.", "action": "check", "verdict_choice": "buggy"})
        self.assertTrue(solved["correct"])
        self.assertEqual(solved["grade"], "good")
        self.assertEqual(solved["detail"]["status"], "solved")
        msg = self._one("SELECT code_reviews FROM messages WHERE id = %s", (mid,))
        self.assertEqual(msg["code_reviews"]["0"]["status"], "solved")
        fixed = ledger_db.attempt(cr["id"], {"action": "fix", "fix_mode": "edit", "fix_input": "    return items[len(items) - 1]"})
        self.assertTrue(fixed["correct"])
        self.assertEqual(fixed["detail"]["state"]["stage"], "done")
        msg2 = self._one("SELECT code_reviews FROM messages WHERE id = %s", (mid,))
        self.assertEqual(msg2["code_reviews"]["0"]["stage"], "done")
        for bad in ("line 2", [], {"marked": [2]}, {"marked": [99], "explanation": "bad", "verdict_choice": "buggy"}, {"marked": [2], "explanation": "len(items) is one past the last valid index.", "verdict_choice": "unsure"}):
            with self.assertRaises(ValueError):
                ledger_db.attempt(cr["id"], bad)

    def test_leech_threshold_and_two_step_rescue(self):
        saved, _ = self._seed_message("att-leech", "Why does ice float?", "Density.", quiz=QUIZ)
        mid = saved["assistant_message_id"]
        q = self._item_by_key("q:%d" % mid)
        t0 = datetime(2026, 1, 3, 9, 0, tzinfo=timezone.utc)
        for i in range(3):
            res = ledger_db.attempt(q["id"], 0, now=t0 + timedelta(minutes=i))
            self.assertFalse(res["item"]["leech"])
            self.assertEqual(res["item"]["relearn_step"], 0)
        fourth = ledger_db.attempt(q["id"], 0, now=t0 + timedelta(minutes=3))
        self.assertTrue(fourth["item"]["leech"])
        self.assertEqual(fourth["item"]["relearn_step"], 1)
        self.assertEqual(datetime.fromisoformat(fourth["item"]["due_at"]), t0 + timedelta(minutes=3))
        step2 = ledger_db.attempt(q["id"], 1, now=t0 + timedelta(minutes=4))
        self.assertTrue(step2["item"]["leech"])
        self.assertEqual(step2["item"]["relearn_step"], 2)
        self.assertEqual(datetime.fromisoformat(step2["item"]["due_at"]), t0 + timedelta(minutes=14))
        hard = ledger_db.attempt(q["id"], 1, confidence="sure", now=t0 + timedelta(minutes=5))
        # Correct grade good while at step 2 clears the rescue.
        self.assertFalse(hard["item"]["leech"])
        self.assertEqual(hard["item"]["relearn_step"], 0)
        self.assertEqual(hard["item"]["interval_days"], 1.0)
        self.assertEqual(datetime.fromisoformat(hard["item"]["due_at"]), t0 + timedelta(days=1, minutes=5))
        self.assertTrue(review_scheduler.is_leech({"leech": hard["item"]["leech"], "lapses": hard["item"]["lapses"]}) is False)


class InsightsForecastBankTests(LedgerBase):
    def test_insights_calibration_leech_due_kind_counts_and_forecast(self):
        now = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
        s1 = history_db.save_turn("ins-1", "Why does ice float?", "Density.", quiz=QUIZ, blocks=[CLOZE])
        mid1 = s1["assistant_message_id"]
        ledger_db.seed_for_message(mid1)
        s2 = history_db.save_turn("ins-2", "Cards", "Here.", blocks=[FC])
        mid2 = s2["assistant_message_id"]
        ledger_db.seed_for_message(mid2)
        q = self._item_by_key("q:%d" % mid1)
        cloze = self._item_by_key("p:%d:0" % mid1)
        self._exec("UPDATE review_items SET due_at = %s WHERE id = %s", (now - timedelta(days=1), q["id"]))
        self._exec("UPDATE review_items SET due_at = %s WHERE id = %s", (now + timedelta(days=2), cloze["id"]))
        ledger_db.attempt(q["id"], 0, confidence="sure", now=now - timedelta(hours=2))
        ledger_db.attempt(q["id"], 1, confidence="sure", now=now - timedelta(hours=1))
        ledger_db.attempt(q["id"], 0, confidence="guess", now=now - timedelta(minutes=50))
        ledger_db.attempt(q["id"], 0, confidence="sure", now=now - timedelta(minutes=40))
        ledger_db.attempt(q["id"], 0, confidence="sure", now=now - timedelta(minutes=30))
        ledger_db.attempt(q["id"], 0, confidence="sure", now=now - timedelta(minutes=20))
        data = ledger_db.insights(now=now)
        cal = data["calibration"]
        self.assertEqual(cal["sure"]["attempts"], 5)
        self.assertEqual(cal["sure"]["correct"], 1)
        self.assertEqual(cal["sure"]["accuracy"], 20.0)
        self.assertEqual(cal["guess"]["attempts"], 1)
        self.assertEqual(cal["guess"]["correct"], 0)
        self.assertEqual(cal["guess"]["accuracy"], 0.0)
        self.assertEqual(cal["unsure"]["attempts"], 0)
        self.assertIsNone(cal["unsure"]["accuracy"])
        self.assertEqual(data["sure_but_wrong_count"], 4)
        self.assertEqual(data["leech_count"], 1)
        self.assertGreaterEqual(data["needs_reteach_count"], 1)
        self.assertEqual(data["kind_counts"]["quiz"]["total"], 1)
        self.assertIn("cloze", data["kind_counts"])
        self.assertEqual(data["kind_counts"]["flashcard"]["total"], 3)
        self.assertEqual(data["forecast"]["days"], 14)
        self.assertTrue(data["forecast"]["estimated"])
        self.assertEqual(data["due_counts"]["total"], 5)
        self.assertEqual(data["summary"]["total_items"], 5)
        cal2 = ledger_db.calibration()
        self.assertEqual(cal2["sure_but_wrong_count"], 4)

    def test_forecast_buckets_and_validation(self):
        now = datetime(2026, 2, 1, 8, 0, tzinfo=timezone.utc)
        saved, _ = self._seed_message("fc-1", "Why does ice float?", "Density.", quiz=QUIZ)
        mid = saved["assistant_message_id"]
        q = self._item_by_key("q:%d" % mid)
        self._exec("UPDATE review_items SET due_at = %s WHERE id = %s", (now - timedelta(days=2), q["id"]))
        s2, _ = self._seed_message("fc-2", "Cards", "Here.", blocks=[FC])
        fc = self._item_by_key("f:%d:0:0" % s2["assistant_message_id"])
        self._exec("UPDATE review_items SET due_at = %s WHERE id = %s", (now + timedelta(days=3), fc["id"]))
        fc_data = ledger_db.forecast(7, now=now)
        self.assertEqual(fc_data["days"], 7)
        self.assertEqual(len(fc_data["buckets"]), 7)
        self.assertEqual(fc_data["buckets"][0]["due"], 1)
        self.assertEqual(fc_data["buckets"][0]["overdue"], 1)
        self.assertEqual(fc_data["buckets"][3]["due"], 1)
        self.assertTrue(fc_data["estimated"])
        self.assertIn("estimated_retention", fc_data)
        self.assertEqual(ledger_db.forecast(14, now=now)["days"], 14)
        self.assertEqual(ledger_db.forecast(30, now=now)["days"], 30)
        for bad in (0, -1, 61, True, "x"):
            with self.assertRaises(ValueError):
                ledger_db.forecast(bad, now=now)

    def test_review_queue_ext_and_enriched_bank(self):
        saved, _ = self._seed_message("qe-1", "Why does ice float?", "Density.", quiz=QUIZ, blocks=[CLOZE, SHORT])
        mid = saved["assistant_message_id"]
        q = self._item_by_key("q:%d" % mid)
        ledger_db.attempt(q["id"], 0)
        ledger_db.attempt(q["id"], 1)
        allq = ledger_db.review_queue_ext(mode="all")
        self.assertTrue(allq["items"])
        kinds = {i["kind"] for i in allq["items"]}
        self.assertIn("quiz", kinds)
        self.assertIn("cloze", kinds)
        self.assertIn("shortanswer", kinds)
        for item in allq["items"]:
            self.assertIn("card_type", item)
            self.assertIn("payload", item)
            self.assertNotIn("answer", item)
            self.assertNotIn("explanation", item)
            if item["kind"] == "cloze":
                self.assertNotIn("answers", json.dumps(item["payload"]))
                self.assertNotIn("Paris", json.dumps(item["payload"]))
        only_cloze = ledger_db.review_queue_ext(mode="all", kind="cloze")
        self.assertEqual({i["kind"] for i in only_cloze["items"]}, {"cloze"})
        both = ledger_db.review_queue_ext(mode="all", kinds="cloze,shortanswer")
        self.assertEqual({i["kind"] for i in both["items"]}, {"cloze", "shortanswer"})
        with self.assertRaises(ValueError):
            ledger_db.review_queue_ext(mode="bad")
        with self.assertRaises(ValueError):
            ledger_db.review_queue_ext(kind="diagram")
        with self.assertRaises(ValueError):
            ledger_db.review_queue_ext(filter="weird")
        # Four lapses produce a leech filter hit.
        for _ in range(3):
            ledger_db.attempt(q["id"], 0)
        self.assertTrue(ledger_db.review_queue_ext(mode="all", filter="leech")["items"])
        self.assertTrue(ledger_db.review_queue_ext(mode="all", filter="wobbly")["items"])

        bank = self._one("SELECT id FROM question_bank WHERE fingerprint = %s", (q["fingerprint"],))
        enriched = ledger_db.enriched_bank(kind="quiz", q="ice float")
        row = [it for it in enriched["items"] if it["id"] == bank["id"]][0]
        self.assertEqual(row["attempts"], 5)
        self.assertEqual(row["correct"], 1)
        self.assertEqual(row["percent_correct"], 20.0)
        self.assertEqual(row["wrong_counts"][0], 4)
        self.assertEqual(row["top_wrong"]["index"], 0)
        self.assertEqual(row["top_wrong"]["count"], 4)
        self.assertEqual(row["top_wrong"]["text"], QUIZ["options"][0])
        self.assertIsNotNone(row["last_attempted_at"])
        self.assertIn("total", enriched)


class ExamMissRouteTests(LedgerBase):
    def _make_exam(self, pack_items, count=2, now=None, time_limit_sec=900):
        pack = history_db.create_quiz_pack("Pack", "Topic", "notes", pack_items)
        ledger_db.seed_quiz_pack_items(pack["pack_id"])
        exam = history_db.create_exam("Exam", count=count, time_limit_sec=time_limit_sec,
                                      bank_ids=[it["id"] for it in pack["items"]], now=now)
        eid = exam["exam"]["id"]
        its = self._q("SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC", (eid,))
        return pack, eid, its

    def test_exam_misses_requires_completed_exam_and_is_idempotent(self):
        items_def = [
            {"question": "Q1?", "options": ["a", "b", "c", "d"], "answer": 2, "explanation": "e1"},
            {"question": "Q2?", "options": ["a", "b", "c", "d"], "answer": 0, "explanation": "e2"},
        ]
        pack, eid, its = self._make_exam(items_def)
        with self.assertRaises(ledger_db.LedgerConflict):
            ledger_db.exam_misses(eid)
        self.assertIsNone(ledger_db.exam_misses(999999))
        first_item = its[0]
        wrong_choice = 0 if int(first_item["answer"]) != 0 else 1
        history_db.record_exam_response(eid, first_item["id"], wrong_choice)
        history_db.submit_exam(eid)
        stats_before = {r["id"]: (r["attempts"], r["correct"]) for r in
                        self._q("SELECT id, attempts, correct FROM question_bank WHERE id = ANY(%s)",
                                ([it["id"] for it in pack["items"]],))}
        out = ledger_db.exam_misses(eid)
        self.assertTrue(out["ok"])
        self.assertEqual(out["added"], 2)
        self.assertEqual(out["existing"], 0)
        self.assertEqual(len(out["items"]), 2)
        by_item = {x["exam_item_id"]: x for x in out["items"]}
        first = by_item[int(first_item["id"])]
        second = by_item[int(its[1]["id"])]
        self.assertEqual(first["status"], "added")
        self.assertEqual(first["selected"], wrong_choice)
        self.assertFalse(first["unanswered"])
        self.assertIsNone(second["selected"])
        self.assertTrue(second["unanswered"])
        self.assertEqual(first["op_id"], "exam:%d:%d" % (eid, int(first_item["id"])))
        attempts = self._q("SELECT * FROM review_attempts WHERE op_id LIKE %s", ("exam:%d:%%" % eid,))
        self.assertEqual(len(attempts), 2)
        for att in attempts:
            self.assertEqual(att["detail"]["origin"], "exam")
            self.assertEqual(att["grade"], "again")
            self.assertFalse(att["is_correct"])
        orphan = [a for a in attempts if a["selected"] is None]
        self.assertEqual(len(orphan), 1)
        ledger_items = self._q("SELECT * FROM review_items WHERE item_key LIKE %s", ("b:%",))
        self.assertEqual(len(ledger_items), 2)
        stats_after = {r["id"]: (r["attempts"], r["correct"]) for r in
                       self._q("SELECT id, attempts, correct FROM question_bank WHERE id = ANY(%s)",
                               ([it["id"] for it in pack["items"]],))}
        self.assertEqual(stats_before, stats_after)
        again = ledger_db.exam_misses(eid)
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["existing"], 2)
        self.assertTrue(all(x["status"] == "existing" for x in again["items"]))
        self.assertEqual(len(self._q("SELECT * FROM review_attempts WHERE op_id LIKE %s", ("exam:%d:%%" % eid,))), 2)

    def test_exam_question_stat_helper_updates_stats_once_for_answered_items(self):
        items_def = [
            {"question": "Stat Q1?", "options": ["a", "b", "c", "d"], "answer": 1, "explanation": "e1"},
        ]
        pack, eid, its = self._make_exam(items_def, count=1)
        item = its[0]
        with history_db._connect() as conn:
            with conn.transaction():
                updated = conn.execute(
                    "UPDATE exam_items SET response = 0, is_correct = FALSE WHERE id = %s RETURNING *",
                    (int(item["id"]),),
                ).fetchone()
                ok = ledger_db.record_exam_question_stat_conn(conn, updated, is_correct=False)
        self.assertTrue(ok)
        bank = self._one("SELECT * FROM question_bank WHERE id = %s", (int(item["bank_id"]),))
        self.assertEqual(bank["attempts"], 1)
        self.assertEqual(bank["correct"], 0)
        self.assertEqual(bank["wrong_counts"], [1, 0, 0, 0])
        with history_db._connect() as conn:
            with conn.transaction():
                # Unanswered items are skipped by the helper.
                unanswered = conn.execute(
                    "UPDATE exam_items SET response = NULL, is_correct = NULL WHERE id = %s RETURNING *",
                    (int(item["id"]),),
                ).fetchone()
                self.assertFalse(ledger_db.record_exam_question_stat_conn(conn, unanswered, is_correct=False))
        self.assertEqual(self._one("SELECT attempts FROM question_bank WHERE id = %s", (int(item["bank_id"]),))["attempts"], 1)
        self.assertTrue(pack and eid)

    def test_expired_active_exam_finalizes_before_adding_misses(self):
        now = datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc)
        items_def = [
            {"question": "Q1?", "options": ["a", "b", "c", "d"], "answer": 1, "explanation": "e1"},
            {"question": "Q2?", "options": ["a", "b", "c", "d"], "answer": 2, "explanation": "e2"},
        ]
        _pack, eid, _its = self._make_exam(items_def, now=now, time_limit_sec=60)
        out = ledger_db.exam_misses(eid, now=now + timedelta(seconds=120))
        self.assertEqual(out["added"], 2)
        self.assertEqual(out["existing"], 0)
        exam = self._one("SELECT status, score FROM exam_sessions WHERE id = %s", (eid,))
        self.assertEqual(exam["status"], "submitted")
        self.assertTrue(exam["score"]["timed_out"])
        attempts = self._q("SELECT * FROM review_attempts WHERE op_id LIKE %s", ("exam:%d:%%" % eid,))
        self.assertTrue(all(a["selected"] is None for a in attempts))

    def test_feature_ledger_routes(self):
        saved, _ = self._seed_message("route-1", "Why does ice float?", "Density.", quiz=QUIZ, blocks=[CLOZE])
        mid = saved["assistant_message_id"]
        q = self._item_by_key("q:%d" % mid)
        cloze = self._item_by_key("p:%d:0" % mid)

        h = _FakeHandler("/api/review/forecast?days=7")
        self.assertTrue(feature_ledger.handle_get(h, "/api/review/forecast"))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["ok"])
        self.assertEqual(len(h.sent[1]["buckets"]), 7)
        self.assertTrue(h.sent[1]["estimated"])
        for bad in ("8", "abc", ""):
            hb = _FakeHandler("/api/review/forecast?days=" + bad)
            self.assertTrue(feature_ledger.handle_get(hb, "/api/review/forecast"))
            self.assertEqual(hb.sent[0], 400)
        hd = _FakeHandler("/api/review/forecast")
        self.assertEqual(feature_ledger.handle_get(hd, "/api/review/forecast") and hd.sent[0], 200)
        self.assertEqual(hd.sent[1]["days"], 14)

        hi = _FakeHandler("/api/review/insights")
        self.assertTrue(feature_ledger.handle_get(hi, "/api/review/insights"))
        self.assertEqual(hi.sent[0], 200)
        self.assertIn("calibration", hi.sent[1])
        self.assertIn("forecast", hi.sent[1])
        self.assertIn("leech_count", hi.sent[1])
        self.assertIn("kind_counts", hi.sent[1])

        ha = _FakeHandler("/api/review/attempt")
        self.assertTrue(feature_ledger.handle_post_json(ha, "/api/review/attempt", {
            "item_id": q["id"], "response": 0, "confidence": "sure", "elapsed_ms": 400,
            "op_id": "route_op_0001",
        }))
        self.assertEqual(ha.sent[0], 200)
        self.assertFalse(ha.sent[1]["correct"])
        self.assertTrue(ha.sent[1]["sure_but_wrong"])
        hdup = _FakeHandler("/api/review/attempt")
        feature_ledger.handle_post_json(hdup, "/api/review/attempt", {
            "item_id": q["id"], "response": 0, "confidence": "sure", "op_id": "route_op_0001",
        })
        self.assertEqual(hdup.sent[0], 200)
        self.assertTrue(hdup.sent[1]["duplicate"])
        hbad = _FakeHandler()
        feature_ledger.handle_post_json(hbad, "/api/review/attempt", "bad")
        self.assertEqual(hbad.sent[0], 400)
        hbad2 = _FakeHandler()
        feature_ledger.handle_post_json(hbad2, "/api/review/attempt", {"item_id": q["id"], "response": 9})
        self.assertEqual(hbad2.sent[0], 400)
        h404 = _FakeHandler()
        feature_ledger.handle_post_json(h404, "/api/review/attempt", {"item_id": 999999, "response": 1})
        self.assertEqual(h404.sent[0], 404)
        hcl = _FakeHandler()
        feature_ledger.handle_post_json(hcl, "/api/review/attempt", {"item_id": cloze["id"], "response": ["Paris", "Seine"]})
        self.assertEqual(hcl.sent[0], 200)
        self.assertTrue(hcl.sent[1]["correct"])

        hb = _FakeHandler("/api/banks/enriched?kind=quiz")
        self.assertTrue(feature_ledger.handle_get(hb, "/api/banks/enriched"))
        self.assertEqual(hb.sent[0], 200)
        self.assertTrue(hb.sent[1]["items"])
        row = [it for it in hb.sent[1]["items"] if it["id"] == self._one("SELECT id FROM question_bank WHERE fingerprint = %s", (q["fingerprint"],))["id"]][0]
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["percent_correct"], 0.0)
        self.assertEqual(row["top_wrong"]["index"], 0)

        hq = _FakeHandler("/api/review?mode=all&limit=50")
        self.assertTrue(feature_ledger.handle_get(hq, "/api/review"))
        self.assertEqual(hq.sent[0], 200)
        self.assertEqual(hq.sent[1]["mode"], "all")
        self.assertIn("summary", hq.sent[1])
        self.assertTrue(any(i["kind"] == "cloze" for i in hq.sent[1]["items"]))
        hq2 = _FakeHandler("/api/review?mode=all&kind=cloze")
        feature_ledger.handle_get(hq2, "/api/review")
        self.assertEqual({i["kind"] for i in hq2.sent[1]["items"]}, {"cloze"})
        hqbad = _FakeHandler("/api/review?mode=all&kind=diagram")
        feature_ledger.handle_get(hqbad, "/api/review")
        self.assertEqual(hqbad.sent[0], 400)
        hqbad2 = _FakeHandler("/api/review?mode=never")
        feature_ledger.handle_get(hqbad2, "/api/review")
        self.assertEqual(hqbad2.sent[0], 400)

        pack = history_db.create_quiz_pack("RoutePack", "T", "n", [
            {"question": "RQ1?", "options": ["a", "b", "c", "d"], "answer": 1, "explanation": "e"},
        ])
        exam = history_db.create_exam("RouteExam", count=1, bank_ids=[it["id"] for it in pack["items"]])
        eid = exam["exam"]["id"]
        he_active = _FakeHandler()
        self.assertTrue(feature_ledger.handle_post_json(he_active, "/api/exams/%d/review-misses" % eid, {}))
        self.assertEqual(he_active.sent[0], 409)
        history_db.submit_exam(eid)
        he_ok = _FakeHandler()
        feature_ledger.handle_post_json(he_ok, "/api/exams/%d/review-misses" % eid, {})
        self.assertEqual(he_ok.sent[0], 200)
        self.assertEqual(he_ok.sent[1]["added"], 1)
        he_404 = _FakeHandler()
        feature_ledger.handle_post_json(he_404, "/api/exams/999999/review-misses", {})
        self.assertEqual(he_404.sent[0], 404)


if __name__ == "__main__":
    unittest.main()
