#!/usr/bin/env python3
"""Oral recall prompt/rubric and fallback grading tests plus say-back route tests.

Uses the dedicated local database zivo_ws_a and a throwaway tenant schema.
"""
import os
import unittest

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_a"

import feature_ledger
import history_db
import ledger_db
import oral_recall
import tenant

SCHEMA = "ws_a_oral_test"


class _FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, payload, ctype="application/json", extra_headers=None):
        self.sent = (code, payload)


class OralPureTests(unittest.TestCase):
    def setUp(self):
        self.item = {
            "kind": "quiz",
            "prompt": "Why does ice float on water?",
            "options": ["It is warmer", "Water expands when it freezes so ice is less dense", "It has air", "None"],
            "answer": 1,
            "explanation": "Water molecules form an open lattice when freezing. The lattice takes more space than liquid water. So ice is less dense and floats.",
            "topic": "Density",
        }

    def test_build_prompt_and_rubric_is_deterministic_with_3_to_4_points(self):
        a = oral_recall.build_prompt_and_rubric(self.item)
        b = oral_recall.build_prompt_and_rubric(dict(self.item))
        self.assertEqual(a, b)
        self.assertIn("Why does ice float on water?", a["prompt"])
        self.assertTrue(3 <= len(a["rubric"]) <= 4)
        for point in a["rubric"]:
            self.assertTrue(point["label"])
            self.assertTrue(point["keywords"])
        joined = " ".join(p["label"] for p in a["rubric"]).casefold()
        # Fallback labels do not list private keywords.
        self.assertNotIn("include key terms", joined)
        self.assertNotIn("connect the idea using", joined)

    def test_build_rubric_handles_short_sources_and_flashcards(self):
        card = {"kind": "flashcard", "prompt": "Capital of France?", "answer_text": "Paris",
                "explanation": "Paris is the capital of France.", "topic": "Geography"}
        out = oral_recall.build_prompt_and_rubric(card)
        self.assertTrue(3 <= len(out["rubric"]) <= 4)
        self.assertTrue(any("paris" in p["keywords"] for p in out["rubric"]))
        tiny = {"kind": "flashcard", "prompt": "2+2?", "answer_text": "4", "explanation": "4"}
        out2 = oral_recall.build_prompt_and_rubric(tiny)
        self.assertEqual(len(out2["rubric"]), 3)

    def test_grade_keywords_covered_missed_score_percent(self):
        rubric = oral_recall.build_prompt_and_rubric(self.item)["rubric"]
        full = "Water expands when it freezes, forming an open lattice that takes more space than liquid water, so ice is less dense and floats."
        res_full = oral_recall.grade_keywords(rubric, full)
        self.assertEqual(res_full["missed"], [])
        self.assertEqual(len(res_full["covered"]), len(rubric))
        self.assertEqual(res_full["score"], 1.0)
        self.assertEqual(res_full["percent"], 100.0)
        # One isolated keyword must not cover a multi-keyword point.
        one_word = oral_recall.grade_keywords(rubric, "water")
        self.assertLess(one_word["percent"], 40.0)

        empty = oral_recall.grade_keywords(rubric, "")
        self.assertEqual(empty["covered"], [])
        self.assertEqual(len(empty["missed"]), len(rubric))
        self.assertEqual(empty["score"], 0.0)
        self.assertEqual(empty["percent"], 0.0)

        partial = oral_recall.grade_keywords(rubric, "It has air in it and is warm.")
        self.assertLess(partial["percent"], 40.0)
        self.assertTrue(partial["missed"])

        single = oral_recall.grade_keywords(
            [{"label": "A", "keywords": ["photosynthesis"]},
             {"label": "B", "keywords": ["chlorophyll"]},
             {"label": "C", "keywords": ["glucose"]},
             {"label": "D", "keywords": ["oxygen"]}],
            "Plants use chlorophyll to make glucose and release oxygen.",
        )
        self.assertEqual(single["percent"], 75.0)
        self.assertEqual(len(single["covered"]), 3)
        # Mild prefix tolerance: expand matches expands.
        prefix = oral_recall.grade_keywords([{"label": "P", "keywords": ["expand"]}], "water expands")
        self.assertEqual(prefix["percent"], 100.0)

    def test_grade_for_percent_thresholds(self):
        self.assertEqual(oral_recall.grade_for_percent(100), "good")
        self.assertEqual(oral_recall.grade_for_percent(75), "good")
        self.assertEqual(oral_recall.grade_for_percent(74.9), "hard")
        self.assertEqual(oral_recall.grade_for_percent(40), "hard")
        self.assertEqual(oral_recall.grade_for_percent(39.9), "again")
        self.assertEqual(oral_recall.grade_for_percent("bad"), "again")


class SayBackRouteTests(unittest.TestCase):
    def setUp(self):
        self._tokens = tenant.activate(SCHEMA, None)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % SCHEMA)
        history_db._SCHEMA_READY.discard((history_db.database_url(), SCHEMA))
        history_db.init_db(force=True)
        saved = history_db.save_turn(
            "sb-sess", "Why does ice float?",
            "Ice floats because water expands when it freezes.",
            quiz={
                "question": "Why does ice float on water?",
                "options": ["It is warmer", "Water expands when it freezes so ice is less dense", "Air", "No reason"],
                "answer": 1,
                "explanation": "Water forms an open lattice when it freezes. Ice is less dense than liquid water.",
            },
        )
        self.mid = saved["assistant_message_id"]
        self.source = history_db.review_items_for_message(self.mid)[0]

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % SCHEMA)
        history_db._SCHEMA_READY.discard((history_db.database_url(), SCHEMA))
        tenant.reset(self._tokens)

    def _post(self, path, data):
        h = _FakeHandler(path)
        handled = feature_ledger.handle_post_json(h, path, data)
        self.assertTrue(handled)
        return h.sent

    def test_start_upserts_oral_child_and_attempt_grades_and_schedules(self):
        code, body = self._post("/api/review/say_back/start", {"item_id": self.source["id"]})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["source_item_id"], self.source["id"])
        self.assertIn("prompt", body)
        self.assertTrue(3 <= len(body["rubric"]) <= 4)
        oral_id = body["item"]["id"]
        with history_db._connect() as conn:
            row = conn.execute("SELECT * FROM review_items WHERE id = %s", (oral_id,)).fetchone()
        self.assertEqual(row["item_key"], "o:%d" % self.source["id"])
        self.assertEqual(row["kind"], "oral")
        self.assertEqual(row["card_type"], "say_back")
        self.assertEqual(row["payload"]["source_item_id"], self.source["id"])
        self.assertIn("rubric", row["payload"])
        # Starting again keeps the same child and schedule.
        code2, body2 = self._post("/api/review/say_back/start", {"item_id": self.source["id"]})
        self.assertEqual(code2, 200)
        self.assertEqual(body2["item"]["id"], oral_id)

        good_text = "Water expands when it freezes into an open lattice, so ice is less dense and floats."
        code3, res = self._post("/api/review/say_back/attempt", {
            "item_id": oral_id, "text": good_text, "confidence": "sure", "elapsed_ms": 900,
            "op_id": "sb_good_0001",
        })
        self.assertEqual(code3, 200)
        self.assertEqual(res["grade"], "good")
        self.assertTrue(res["correct"])
        self.assertGreaterEqual(res["percent"], 75)
        self.assertEqual(res["item"]["last_grade"], "good")
        self.assertEqual(res["item"]["interval_days"], 1.0)
        with history_db._connect() as conn:
            attempts = conn.execute("SELECT * FROM review_attempts WHERE item_id = %s", (oral_id,)).fetchall()
            ops = conn.execute("SELECT * FROM client_ops WHERE op_id = 'sb_good_0001'").fetchall()
        self.assertEqual(len(attempts), 1)
        self.assertIsNone(attempts[0]["selected"])
        self.assertEqual(attempts[0]["detail"]["origin"], "say_back")
        self.assertEqual(attempts[0]["detail"]["percent"], res["percent"])
        self.assertEqual(attempts[0]["op_id"], "sb_good_0001")
        self.assertNotIn("audio", attempts[0]["detail"])
        self.assertEqual(len(ops), 1)
        # Duplicate op_id returns saved response and does not reschedule or add attempts.
        code4, dup = self._post("/api/review/say_back/attempt", {
            "item_id": oral_id, "text": good_text, "confidence": "sure", "op_id": "sb_good_0001",
        })
        self.assertEqual(code4, 200)
        self.assertTrue(dup["duplicate"])
        with history_db._connect() as conn:
            n_attempts = conn.execute("SELECT count(*) AS n FROM review_attempts WHERE item_id = %s", (oral_id,)).fetchone()["n"]
        self.assertEqual(n_attempts, 1)

    def test_attempt_thresholds_and_validation(self):
        _, started = self._post("/api/review/say_back/start", {"item_id": self.source["id"]})
        oral_id = started["item"]["id"]
        # Weak answer -> again.
        code, weak = self._post("/api/review/say_back/attempt", {
            "item_id": oral_id, "text": "I do not remember much about that topic at all.",
        })
        self.assertEqual(code, 200)
        self.assertEqual(weak["grade"], "again")
        self.assertFalse(weak["correct"])
        # 40 to 74 percent -> hard.
        hard_text = "Water expands and freezes into ice, so it is less dense."
        code2, hard = self._post("/api/review/say_back/attempt", {"item_id": oral_id, "text": hard_text})
        self.assertEqual(code2, 200)
        self.assertEqual(hard["grade"], "hard")
        self.assertGreaterEqual(hard["percent"], 40)
        self.assertLess(hard["percent"], 75)
        # Validation: text length bounds and non-string.
        for bad in ("short", "x" * 4001, 123, None):
            c, _ = self._post("/api/review/say_back/attempt", {"item_id": oral_id, "text": bad})
            self.assertEqual(c, 400)
        self.assertEqual(self._post("/api/review/say_back/attempt", {"item_id": True, "text": "a" * 30})[0], 400)
        self.assertEqual(self._post("/api/review/say_back/attempt", {"item_id": 999999, "text": "a" * 30})[0], 404)
        self.assertEqual(self._post("/api/review/say_back/start", {"item_id": 999999})[0], 404)
        self.assertEqual(self._post("/api/review/say_back/start", {"item_id": "x"})[0], 400)
        # Attempting with the source id after start resolves the oral child.
        code3, via_source = self._post("/api/review/say_back/attempt", {
            "item_id": self.source["id"], "text": "Water expands when it freezes so ice floats with lower density.",
        })
        self.assertEqual(code3, 200)
        self.assertEqual(via_source["item_id"], oral_id)


if __name__ == "__main__":
    unittest.main()
