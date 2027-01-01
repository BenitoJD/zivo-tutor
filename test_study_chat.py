#!/usr/bin/env python3
"""Tests for study-chat helpers, HTTP routes, persistence and Pi fallback paths."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import feature_routes
import feature_study_chat
import history_db
import study_chat
import tenant
import tutor_harness


SID = "study-sess-1"
QUESTION = "How do plants make food?"
REPLY = (
    "Photosynthesis converts light energy into chemical energy in chloroplasts. "
    "Chlorophyll absorbs red and blue light. "
    "The light reactions produce ATP and NADPH. "
    "The Calvin cycle uses carbon dioxide to build sugars."
)
LONG_DASHES = "\u2012\u2013\u2014\u2015\u2212"


class FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, payload, extra_headers=None):
        self.sent = (code, payload)


def post(path, data):
    handler = FakeHandler(path)
    handled = feature_study_chat.handle_post_json(handler, path, data)
    return handled, handler.sent


def no_long_dashes(text):
    return not any(ch in str(text) for ch in LONG_DASHES)


class StudyHarnessTests(unittest.TestCase):
    def test_study_prompt_and_availability_are_lazy(self):
        self.assertTrue(hasattr(tutor_harness, "STUDY_SYSTEM_FILE"))
        self.assertTrue(hasattr(tutor_harness, "set_study_system_prompt"))
        self.assertTrue(hasattr(tutor_harness, "run_study_helper"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            binp = root / "pi"
            binp.write_text("fake", encoding="utf-8")
            prompt_file = root / "study_system.md"
            with mock.patch.object(tutor_harness, "PI_BIN", binp), \
                 mock.patch.object(tutor_harness, "STUDY_SYSTEM_FILE", prompt_file), \
                 mock.patch.object(tutor_harness, "_api_key", return_value="test-key"):
                self.assertFalse(prompt_file.exists())
                self.assertTrue(tutor_harness.pi_study_available())
                self.assertTrue(prompt_file.exists())
                self.assertEqual(prompt_file.read_text(encoding="utf-8"), study_chat.SYSTEM)
                custom = "A custom study helper prompt that is long enough to satisfy validation."
                tutor_harness.set_study_system_prompt(custom)
                self.assertEqual(prompt_file.read_text(encoding="utf-8"), custom)
                with self.assertRaises(ValueError):
                    tutor_harness.set_study_system_prompt("short")
        self.assertGreaterEqual(len(study_chat.SYSTEM.splitlines()), 6)
        self.assertTrue(no_long_dashes(study_chat.SYSTEM))

    def test_run_study_helper_uses_isolated_turn(self):
        captured = {}

        def fake_turn(system_file, prompt, thinking, **kwargs):
            captured["args"] = (system_file, prompt, thinking)
            captured["kwargs"] = kwargs
            return {"text": "{}"}

        with mock.patch.object(tutor_harness, "_run_isolated_pi_turn", side_effect=fake_turn):
            result = tutor_harness.run_study_helper("hello", thinking="low", timeout_sec=2)
        self.assertEqual(result, {"text": "{}"})
        self.assertEqual(captured["args"], (tutor_harness.STUDY_SYSTEM_FILE, "hello", "low"))
        kwargs = captured["kwargs"]
        self.assertEqual(kwargs.get("prefix"), "study")
        self.assertEqual(kwargs.get("session_prefix"), "study")
        self.assertEqual(kwargs.get("role"), "study")
        self.assertEqual(kwargs.get("label"), "study helper")
        self.assertEqual(kwargs.get("default_thinking"), tutor_harness.STUDY_THINKING)
        self.assertEqual(kwargs.get("require_available"), tutor_harness.pi_study_available)
        self.assertEqual(kwargs.get("timeout"), 2)


class StudyChatPureTests(unittest.TestCase):
    def test_deterministic_fallbacks_are_valid_and_dash_free(self):
        reply = "Ice \u2014 solid water \u2013 floats because it is less dense. Heat \u2014 energy \u2013 melts ice."
        with mock.patch.object(study_chat, "_pi_complete", return_value=None):
            questions, fb = study_chat.next_questions(reply, "Why does ice float?", count=3)
            self.assertTrue(fb)
            self.assertEqual(len(questions), 3)
            self.assertEqual(len(set(q.casefold() for q in questions)), 3)
            for q in questions:
                self.assertIn("?", q)
                self.assertTrue(no_long_dashes(q))

            quiz, fbq = study_chat.quick_check(reply, "Why does ice float?")
            self.assertTrue(fbq)
            self.assertEqual(len(quiz["options"]), 4)
            self.assertEqual(len(set(o.casefold() for o in quiz["options"])), 4)
            self.assertIn(quiz["answer"], range(4))
            self.assertTrue(quiz["question"] and quiz["explanation"])
            self.assertTrue(no_long_dashes(json.dumps(quiz)))

            deck, fbf = study_chat.flashcards(reply, "Why does ice float?", count=4)
            self.assertTrue(fbf)
            self.assertGreaterEqual(len(deck["cards"]), 2)
            self.assertLessEqual(len(deck["cards"]), 8)
            self.assertTrue(deck["title"] and deck["topic"])
            for card in deck["cards"]:
                self.assertTrue(card["front"] and card["back"])
            self.assertTrue(no_long_dashes(json.dumps(deck)))

    def test_quick_check_randomizes_correct_answer_position(self):
        pi_quiz = {
            "question": "What captures light energy in chloroplasts?",
            "options": ["Chlorophyll", "Glucose", "Oxygen", "Nitrogen"],
            "answer": 0,
            "explanation": "Chlorophyll absorbs light energy for photosynthesis.",
        }
        with mock.patch.object(study_chat, "_pi_complete", return_value=json.dumps(pi_quiz)):
            seen = set()
            for _ in range(160):
                quiz, fallback = study_chat.quick_check(REPLY, QUESTION)
                self.assertFalse(fallback)
                self.assertEqual(quiz["options"][quiz["answer"]], "Chlorophyll")
                self.assertEqual(sorted(quiz["options"]), sorted(pi_quiz["options"]))
                seen.add(quiz["answer"])
            self.assertEqual(seen, {0, 1, 2, 3})
        with mock.patch.object(study_chat, "_pi_complete", return_value=None):
            seen = set()
            for _ in range(160):
                quiz, fallback = study_chat.quick_check(REPLY, QUESTION)
                self.assertTrue(fallback)
                self.assertIn(quiz["answer"], range(4))
                seen.add(quiz["answer"])
            self.assertEqual(seen, {0, 1, 2, 3})

    def test_short_reply_still_returns_useful_amounts(self):
        questions, _ = study_chat.next_questions("Water boils at 100 C.", "", count=5)
        self.assertEqual(len(questions), 5)
        quiz, _ = study_chat.quick_check("Water boils at 100 C.")
        self.assertEqual(len(quiz["options"]), 4)
        deck, _ = study_chat.flashcards("Water boils at 100 C.", "", count=4)
        self.assertEqual(len(deck["cards"]), 4)

    def test_exclude_dedupe_and_count_clamp(self):
        exclude = [study_chat.next_questions(REPLY, QUESTION, count=3)[0][0]]
        qs, _ = study_chat.next_questions(REPLY, QUESTION, exclude=exclude, count=5)
        self.assertEqual(len(qs), 5)
        index = study_chat.DedupeIndex(exclude)
        for q in qs:
            self.assertFalse(index.is_repeat(q))
        for q in qs[:3]:
            self.assertNotIn(q.casefold(), {e.casefold() for e in exclude})

    def test_parsers_validate_pi_payloads(self):
        raw_next = "```json\n" + json.dumps({"questions": ["Why does X happen?", "How would you apply X?", "How does X connect?"]}) + "\n```"
        parsed = study_chat.parse_next_questions(raw_next, 3)
        self.assertEqual(len(parsed), 3)
        with self.assertRaises(ValueError):
            study_chat.parse_next_questions({"questions": ["Only one?"]}, 3)
        with self.assertRaises(ValueError):
            study_chat.parse_next_questions("{bad json", 3)
        with self.assertRaises(ValueError):
            study_chat.parse_next_questions({"questions": ["Same?", "Same?", "Other?"]}, 3)

        bad_quiz = json.dumps({"question": "Q?", "options": ["a", "b", "c"], "answer": 0, "explanation": "e"})
        with self.assertRaises(ValueError):
            study_chat.parse_quick_check(bad_quiz)
        good_quiz = json.dumps({
            "question": "Q?", "options": ["a", "b", "c", "d"], "answer": 2, "explanation": "Because a.",
        })
        self.assertEqual(study_chat.parse_quick_check(good_quiz)["answer"], 2)

        bad_cards = json.dumps({"title": "Deck", "cards": [{"front": "Only", "back": "One"}]})
        with self.assertRaises(ValueError):
            study_chat.parse_flashcards(bad_cards)
        good_cards = json.dumps({
            "title": "Deck", "topic": "Topic",
            "cards": [{"front": "F1", "back": "B1"}, {"front": "F2", "back": "B2"}],
        })
        deck = study_chat.parse_flashcards(good_cards)
        self.assertEqual(len(deck["cards"]), 2)


class StudyDbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE chat_sessions, review_items, review_attempts RESTART IDENTITY CASCADE")
        self.pi_patch = mock.patch.object(tutor_harness, "pi_study_available", return_value=False)
        self.pi_patch.start()

    def tearDown(self):
        self.pi_patch.stop()
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE chat_sessions, review_items, review_attempts RESTART IDENTITY CASCADE")

    def seed_chat(self, sid=SID, question=QUESTION, reply=REPLY):
        saved = history_db.save_turn(sid, question, reply)
        return int(saved["assistant_message_id"])


class StudyValidationTests(StudyDbBase):
    def test_unknown_route_and_bad_body(self):
        h = FakeHandler("/api/study/unknown")
        self.assertFalse(feature_study_chat.handle_post_json(h, "/api/study/unknown", {}))
        self.assertIsNone(h.sent)
        for path in (
            "/api/study/next_questions",
            "/api/study/quick_check",
            "/api/study/flashcards",
        ):
            for body in (None, [], "nope"):
                handled, sent = post(path, body)
                self.assertTrue(handled)
                self.assertEqual(sent[0], 400)
                self.assertFalse(sent[1]["ok"])

    def test_request_validation(self):
        sid = "study-val-1"
        mid = self.seed_chat(sid)
        bad_next = [
            {},
            {"reply": ""},
            {"reply": "   "},
            {"reply": 123},
            {"reply": "x" * (study_chat.MAX_REPLY_CHARS + 1)},
            {"reply": "ok", "question": 42},
            {"reply": "ok", "session_id": 123},
            {"reply": "ok", "session_id": "bad id!"},
            {"reply": "ok", "message_id": 0},
            {"reply": "ok", "message_id": True},
            {"reply": "ok", "message_id": "abc"},
            {"reply": "ok", "exclude": "not a list"},
            {"reply": "ok", "exclude": [1, 2]},
            {"reply": "ok", "count": "many"},
            {"reply": "ok", "count": True},
        ]
        for body in bad_next:
            code, payload = post("/api/study/next_questions", body)[1]
            self.assertEqual(code, 400, body)
            self.assertFalse(payload["ok"])
        for path in ("/api/study/quick_check", "/api/study/flashcards"):
            code, payload = post(path, {"reply": ""})[1]
            self.assertEqual(code, 400)
        code, payload = post("/api/study/flashcards", {"reply": "ok", "count": "many"})[1]
        self.assertEqual(code, 400)
        # quick_check_answer validation
        code, _ = post("/api/study/quick_check_answer", {"check_id": "abc", "selected": 0})[1]
        self.assertEqual(code, 400)
        code, _ = post("/api/study/quick_check_answer", {"session_id": sid, "check_id": "abc", "selected": 4})[1]
        self.assertEqual(code, 400)
        code, _ = post("/api/study/quick_check_answer", {"session_id": sid, "selected": 0})[1]
        self.assertEqual(code, 400)
        code, payload = post("/api/study/quick_check_answer", {"session_id": sid, "check_id": "missing123", "selected": 0})[1]
        self.assertEqual(code, 404)
        self.assertFalse(payload["ok"])

    def test_count_clamping(self):
        code, body = post("/api/study/next_questions", {"reply": REPLY, "count": 99})[1]
        self.assertEqual(code, 200)
        self.assertEqual(len(body["questions"]), 5)
        code, body = post("/api/study/next_questions", {"reply": REPLY, "count": 0})[1]
        self.assertEqual(len(body["questions"]), 1)
        code, body = post("/api/study/next_questions", {"reply": REPLY, "count": -4})[1]
        self.assertEqual(len(body["questions"]), 1)
        code, body = post("/api/study/next_questions", {"reply": REPLY, "count": "2"})[1]
        self.assertEqual(len(body["questions"]), 2)
        code, body = post("/api/study/flashcards", {"reply": REPLY, "count": 99})[1]
        self.assertEqual(code, 200)
        self.assertEqual(len(body["cards"]), 4)

    def test_feature_routes_discovers_study_module(self):
        feature_routes.reset_cache()
        try:
            mods = feature_routes._discover()
            names = [getattr(m, "__name__", "") for m in mods]
            self.assertIn("feature_study_chat", names)
            h = FakeHandler("/api/study/next_questions")
            feature_routes.dispatch_post_json(h, "/api/study/next_questions", {"reply": ""})
            self.assertEqual(h.sent[0], 400)
        finally:
            feature_routes.reset_cache()


class StudyNextQuestionsTests(StudyDbBase):
    def test_count_dedupe_history_and_persistence(self):
        sid = "study-next-1"
        first_mid = self.seed_chat(sid)
        history_db.update_session_meta(sid, {"persona": "friendly"})
        excluded = ["Why does energy work the way it does?"]
        code, body = post("/api/study/next_questions", {
            "session_id": sid,
            "message_id": first_mid,
            "question": QUESTION,
            "reply": REPLY,
            "exclude": excluded,
            "count": 3,
        })[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["fallback"])
        first_qs = body["questions"]
        self.assertEqual(len(first_qs), 3)
        for q in first_qs:
            self.assertIn("?", q)
            self.assertTrue(no_long_dashes(q))
            self.assertFalse(study_chat.DedupeIndex(excluded).is_repeat(q))

        self.assertEqual(history_db.get_study_next_questions(sid, first_mid), first_qs)
        meta = history_db.get_session_meta(sid)["metadata"]
        self.assertEqual(meta.get("study_next_%d" % first_mid), first_qs)
        self.assertEqual(meta.get("persona"), "friendly")
        session = history_db.get_session_with_messages(sid)
        by_role = {m["role"]: m for m in session["messages"]}
        self.assertEqual(by_role["assistant"].get("next_questions"), first_qs)
        self.assertNotIn("next_questions", by_role["user"])
        self.assertEqual(history_db.get_study_questions_history(sid), first_qs)

        # A later message excludes stored earlier suggestions automatically.
        second_mid = self.seed_chat(sid, "What does chlorophyll do?", "Chlorophyll absorbs light energy.")
        code, body2 = post("/api/study/next_questions", {
            "session_id": sid,
            "message_id": second_mid,
            "question": "What does chlorophyll do?",
            "reply": "Chlorophyll absorbs light energy.",
            "count": 2,
        })[1]
        self.assertEqual(code, 200)
        second_qs = body2["questions"]
        self.assertEqual(len(second_qs), 2)
        prior_index = study_chat.DedupeIndex(first_qs)
        for q in second_qs:
            self.assertFalse(prior_index.is_repeat(q))
        meta = history_db.get_session_meta(sid)["metadata"]
        self.assertIn("study_next_%d" % first_mid, meta)
        self.assertIn("study_next_%d" % second_mid, meta)
        self.assertEqual(meta.get("persona"), "friendly")
        self.assertEqual(history_db.get_study_next_questions(sid, second_mid), second_qs)
        history_after = history_db.get_study_questions_history(sid)
        for q in first_qs + second_qs:
            self.assertIn(q, history_after)
        session = history_db.get_session_with_messages(sid)
        assistant_msgs = [m for m in session["messages"] if m["role"] == "assistant"]
        self.assertEqual(assistant_msgs[0].get("next_questions"), first_qs)
        self.assertEqual(assistant_msgs[1].get("next_questions"), second_qs)

        # Persistence helper rejects invalid inputs and preserves other metadata keys.
        self.assertFalse(history_db.save_study_next_questions(sid, 0, ["Q?"]))
        self.assertFalse(history_db.save_study_next_questions(sid, first_mid, []))
        self.assertEqual(history_db.get_study_next_questions("missing-sess", first_mid), [])
        self.assertEqual(history_db.get_study_questions_history("missing-sess"), [])

    def test_pi_mocked_next_questions_and_fallbacks(self):
        payload = {"questions": [
            "How would you apply photosynthesis to a farming problem?",
            "Why does chlorophyll matter for capturing light?",
            "How does the Calvin cycle connect to the light reactions?",
        ]}
        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", return_value={"text": json.dumps(payload)}):
            code, body = post("/api/study/next_questions", {
                "session_id": "study-pi-next",
                "message_id": 5,
                "question": QUESTION,
                "reply": REPLY,
                "count": 3,
            })[1]
        self.assertEqual(code, 200)
        self.assertFalse(body["fallback"])
        self.assertEqual(body["questions"], payload["questions"])

        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", side_effect=RuntimeError("Pi down")):
            code, body = post("/api/study/next_questions", {"reply": REPLY, "count": 3})[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["fallback"])
        self.assertEqual(len(body["questions"]), 3)

        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", return_value={"text": "not json"}):
            code, body = post("/api/study/next_questions", {"reply": REPLY, "count": 2})[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["fallback"])
        self.assertEqual(len(body["questions"]), 2)

        # Pi repeating an excluded question is rejected and falls back safely.
        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper",
                               return_value={"text": json.dumps({"questions": [
                                   "Why does energy work the way it does?",
                                   "How would you apply light energy?",
                                   "How does chlorophyll connect to light?",
                               ]})}):
            code, body = post("/api/study/next_questions", {
                "reply": REPLY,
                "exclude": ["Why does energy work the way it does?"],
                "count": 3,
            })[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["fallback"])
        self.assertEqual(len(body["questions"]), 3)


class StudyQuickCheckTests(StudyDbBase):
    def test_quick_check_no_spoiler_and_review_grading(self):
        sid = "study-qc-1"
        mid = self.seed_chat(sid)
        code, body = post("/api/study/quick_check", {
            "session_id": sid,
            "message_id": mid,
            "question": QUESTION,
            "reply": REPLY,
        })[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(set(body.keys()), {"ok", "check_id", "question", "options", "review_item_id", "fallback"})
        self.assertNotIn("answer", body)
        self.assertNotIn("explanation", body)
        self.assertTrue(body["fallback"])
        self.assertIsInstance(body["check_id"], str)
        self.assertIsInstance(body["review_item_id"], int)
        self.assertEqual(len(body["options"]), 4)
        self.assertEqual(len(set(o.casefold() for o in body["options"])), 4)
        self.assertTrue(body["question"])
        check_key = "study_check_" + body["check_id"]
        meta = history_db.get_session_meta(sid)["metadata"]
        state = meta[check_key]
        self.assertIn(state["answer"], range(4))
        self.assertEqual(state["options"], body["options"])
        self.assertEqual(state["review_item_id"], body["review_item_id"])
        self.assertEqual(state["session_id"], sid)
        self.assertEqual(state["message_id"], mid)
        self.assertTrue(state["explanation"])
        self.assertNotIn(state["answer"], body.values())

        item_key = "studyqc:%s:%s:%s" % (sid, mid, body["check_id"])
        with history_db._connect() as conn:
            item = conn.execute("SELECT * FROM review_items WHERE id = %s", (body["review_item_id"],)).fetchone()
        self.assertIsNotNone(item)
        self.assertEqual(item["item_key"], item_key)
        self.assertEqual(item["kind"], "quiz")
        self.assertEqual(item["source_session_id"], sid)
        self.assertEqual(int(item["source_message_id"]), mid)
        self.assertTrue(item["topic"])
        self.assertEqual(item["prompt"], body["question"])
        self.assertEqual(item["options"], body["options"])
        self.assertEqual(int(item["answer"]), state["answer"])
        self.assertEqual(item["explanation"], state["explanation"])

        wrong = (int(state["answer"]) + 1) % 4
        code, ans = post("/api/study/quick_check_answer", {
            "session_id": sid,
            "check_id": body["check_id"],
            "selected": wrong,
            "elapsed_ms": 1234,
        })[1]
        self.assertEqual(code, 200)
        self.assertTrue(ans["ok"])
        self.assertFalse(ans["correct"])
        self.assertEqual(ans["correct_answer"], state["answer"])
        self.assertEqual(ans["explanation"], state["explanation"])
        self.assertIn("review_summary", ans)
        self.assertEqual(ans["review_summary"]["review_item_id"], body["review_item_id"])
        with history_db._connect() as conn:
            attempts = conn.execute(
                "SELECT * FROM review_attempts WHERE item_id = %s", (body["review_item_id"],)
            ).fetchall()
            updated = conn.execute(
                "SELECT * FROM review_items WHERE id = %s", (body["review_item_id"],)
            ).fetchone()
        self.assertEqual(len(attempts), 1)
        self.assertEqual(int(attempts[0]["selected"]), wrong)
        self.assertFalse(bool(attempts[0]["is_correct"]))
        self.assertEqual(int(attempts[0]["elapsed_ms"]), 1234)
        self.assertEqual(int(updated["reps"]), 1)
        self.assertEqual(int(updated["last_result"]), 0)
        self.assertIsNotNone(updated["last_reviewed_at"])
        # Answering again is rejected as expired/used.
        code, again = post("/api/study/quick_check_answer", {
            "session_id": sid, "check_id": body["check_id"], "selected": wrong,
        })[1]
        self.assertEqual(code, 404)
        self.assertFalse(again["ok"])

        # A second check answered correctly.
        code, body2 = post("/api/study/quick_check", {
            "session_id": sid, "message_id": mid, "question": QUESTION, "reply": REPLY,
        })[1]
        state2 = history_db.get_session_meta(sid)["metadata"]["study_check_" + body2["check_id"]]
        code, ans2 = post("/api/study/quick_check_answer", {
            "session_id": sid, "check_id": body2["check_id"], "selected": int(state2["answer"]),
        })[1]
        self.assertEqual(code, 200)
        self.assertTrue(ans2["correct"])
        self.assertEqual(ans2["correct_answer"], state2["answer"])
        with history_db._connect() as conn:
            attempts2 = conn.execute(
                "SELECT * FROM review_attempts WHERE item_id = %s", (body2["review_item_id"],)
            ).fetchall()
        self.assertEqual(len(attempts2), 1)
        self.assertTrue(bool(attempts2[0]["is_correct"]))
        # Check stored in another session is not owned by this one.
        other = "study-qc-other"
        self.seed_chat(other, "Other?", "Other reply sentence here.")
        code, _ = post("/api/study/quick_check_answer", {
            "session_id": other, "check_id": body2["check_id"], "selected": 0,
        })[1]
        self.assertEqual(code, 404)

    def test_quick_check_review_failure_still_grades(self):
        sid = "study-qc-fail"
        mid = self.seed_chat(sid)
        code, body = post("/api/study/quick_check", {
            "session_id": sid, "message_id": mid, "question": QUESTION, "reply": REPLY,
        })[1]
        state = history_db.get_session_meta(sid)["metadata"]["study_check_" + body["check_id"]]
        with mock.patch.object(history_db, "review_quiz_answer", side_effect=RuntimeError("ledger down")):
            code, ans = post("/api/study/quick_check_answer", {
                "session_id": sid, "check_id": body["check_id"], "selected": int(state["answer"]),
                "elapsed_ms": 50,
            })[1]
        self.assertEqual(code, 200)
        self.assertTrue(ans["ok"])
        self.assertTrue(ans["correct"])
        self.assertEqual(ans["correct_answer"], state["answer"])
        self.assertEqual(ans["explanation"], state["explanation"])
        self.assertNotIn("review_summary", ans)
        with history_db._connect() as conn:
            attempts = conn.execute(
                "SELECT * FROM review_attempts WHERE item_id = %s", (body["review_item_id"],)
            ).fetchall()
        self.assertEqual(len(attempts), 0)
        code, _ = post("/api/study/quick_check_answer", {
            "session_id": sid, "check_id": body["check_id"], "selected": 0,
        })[1]
        self.assertEqual(code, 404)

    def test_quick_check_pi_mocked_and_fallbacks(self):
        pi_quiz = {
            "question": "What captures light energy in chloroplasts?",
            "options": ["Chlorophyll", "Glucose", "Oxygen", "Nitrogen"],
            "answer": 0,
            "explanation": "Chlorophyll absorbs light energy for photosynthesis.",
        }
        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", return_value={"text": json.dumps(pi_quiz)}):
            code, body = post("/api/study/quick_check", {"reply": REPLY, "question": QUESTION})[1]
        self.assertEqual(code, 200)
        self.assertFalse(body["fallback"])
        self.assertEqual(body["question"], pi_quiz["question"])
        self.assertEqual(sorted(body["options"]), sorted(pi_quiz["options"]))
        self.assertNotIn("answer", body)
        self.assertNotIn("explanation", body)

        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper",
                               return_value={"text": json.dumps({"question": "Q?", "options": ["a", "b"], "answer": 0, "explanation": "e"})}):
            code, body = post("/api/study/quick_check", {"reply": REPLY})[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["fallback"])
        self.assertEqual(len(body["options"]), 4)
        self.assertTrue(body["question"] and body["review_item_id"])

    def test_quick_check_without_session_uses_nullable_sources(self):
        code, body = post("/api/study/quick_check", {"reply": REPLY, "question": QUESTION})[1]
        self.assertEqual(code, 200)
        self.assertIsInstance(body["review_item_id"], int)
        with history_db._connect() as conn:
            item = conn.execute("SELECT * FROM review_items WHERE id = %s", (body["review_item_id"],)).fetchone()
        self.assertIsNotNone(item)
        self.assertEqual(item["kind"], "quiz")
        self.assertIsNone(item["source_session_id"])
        self.assertIsNone(item["source_message_id"])
        self.assertEqual(item["item_key"], "studyqc:na:na:%s" % body["check_id"])
        code, _ = post("/api/study/quick_check_answer", {
            "session_id": "study-no-store", "check_id": body["check_id"], "selected": 0,
        })[1]
        self.assertEqual(code, 404)


class StudyFlashcardsTests(StudyDbBase):
    def test_flashcards_seed_and_return(self):
        sid = "study-fc-1"
        mid = self.seed_chat(sid)
        code, body = post("/api/study/flashcards", {
            "session_id": sid,
            "message_id": mid,
            "question": QUESTION,
            "reply": REPLY,
        })[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["fallback"])
        self.assertTrue(body["title"])
        self.assertTrue(body["topic"])
        cards = body["cards"]
        self.assertEqual(len(cards), 4)
        ids = []
        for idx, card in enumerate(cards):
            self.assertIsInstance(card["id"], int)
            self.assertTrue(card["front"])
            self.assertTrue(card["back"])
            self.assertTrue(no_long_dashes(card["front"] + card["back"]))
            ids.append(card["id"])
            with history_db._connect() as conn:
                row = conn.execute("SELECT * FROM review_items WHERE id = %s", (card["id"],)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["item_key"], "studyfc:%s:%s:%d" % (sid, mid, idx))
            self.assertEqual(row["kind"], "flashcard")
            self.assertEqual(row["source_session_id"], sid)
            self.assertEqual(int(row["source_message_id"]), mid)
            self.assertEqual(row["prompt"], card["front"])
            self.assertEqual(row["answer_text"], card["back"])
            self.assertEqual(row["card_type"], "basic")
            self.assertEqual(int(row["card_index"]), idx)
            self.assertTrue(row["topic"])
        # Repeating the request is idempotent by stable item key.
        code, body2 = post("/api/study/flashcards", {
            "session_id": sid, "message_id": mid, "question": QUESTION, "reply": REPLY,
        })[1]
        self.assertEqual(code, 200)
        self.assertEqual([c["id"] for c in body2["cards"]], ids)
        # Requested count is honored within validation limits.
        code, body3 = post("/api/study/flashcards", {
            "session_id": sid, "message_id": mid, "reply": REPLY, "count": 3,
        })[1]
        self.assertEqual(code, 200)
        self.assertEqual(len(body3["cards"]), 3)
        code, body4 = post("/api/study/flashcards", {"reply": REPLY, "count": 1})[1]
        self.assertEqual(code, 200)
        self.assertEqual(len(body4["cards"]), 2)
        for card in body4["cards"]:
            self.assertIsInstance(card["id"], int)

    def test_flashcards_pi_mocked_and_fallbacks(self):
        pi_deck = {
            "title": "Plant energy",
            "topic": "Photosynthesis",
            "cards": [
                {"front": "Where does photosynthesis happen?", "back": "In chloroplasts."},
                {"front": "What pigment captures light?", "back": "Chlorophyll."},
                {"front": "What does the Calvin cycle build?", "back": "Sugars from carbon dioxide."},
            ],
        }
        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", return_value={"text": json.dumps(pi_deck)}):
            code, body = post("/api/study/flashcards", {"reply": REPLY, "question": QUESTION})[1]
        self.assertEqual(code, 200)
        self.assertFalse(body["fallback"])
        self.assertEqual(body["title"], pi_deck["title"])
        self.assertEqual(body["topic"], pi_deck["topic"])
        self.assertEqual([c["front"] for c in body["cards"]], [c["front"] for c in pi_deck["cards"]])
        self.assertEqual([c["back"] for c in body["cards"]], [c["back"] for c in pi_deck["cards"]])
        for card in body["cards"]:
            self.assertIsInstance(card["id"], int)

        with mock.patch.object(tutor_harness, "pi_study_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_study_helper", return_value={"text": "not json"}):
            code, body = post("/api/study/flashcards", {"reply": REPLY, "count": 3})[1]
        self.assertEqual(code, 200)
        self.assertTrue(body["fallback"])
        self.assertEqual(len(body["cards"]), 3)

    def test_flashcards_without_session_uses_nullable_sources(self):
        code, body = post("/api/study/flashcards", {"reply": REPLY})[1]
        self.assertEqual(code, 200)
        self.assertEqual(len(body["cards"]), 4)
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM review_items WHERE id = ANY(%s)", ([c["id"] for c in body["cards"]],)
            ).fetchall()
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertIsNone(row["source_session_id"])
            self.assertIsNone(row["source_message_id"])
            self.assertTrue(str(row["item_key"]).startswith("studyfc:na:na:"))

    def test_seed_helpers_direct_nullable(self):
        qid = history_db.seed_study_quick_check(
            None, None, "directcheck", "Topic", "Question?",
            ["A", "B", "C", "D"], 1, "Because B is right.",
        )
        self.assertIsInstance(qid, int)
        fids = history_db.seed_study_flashcards(
            None, None, "Topic",
            [{"front": "F1", "back": "B1"}, {"front": "F2", "back": "B2"}],
        )
        self.assertEqual(len(fids), 2)
        with history_db._connect() as conn:
            qrow = conn.execute("SELECT * FROM review_items WHERE id = %s", (qid,)).fetchone()
            frows = conn.execute("SELECT * FROM review_items WHERE id = ANY(%s) ORDER BY card_index", (fids,)).fetchall()
        self.assertIsNone(qrow["source_session_id"])
        self.assertIsNone(qrow["source_message_id"])
        self.assertEqual(qrow["item_key"], "studyqc:na:na:directcheck")
        self.assertEqual([r["item_key"] for r in frows], ["studyfc:na:na:0", "studyfc:na:na:1"])
        self.assertEqual([r["card_type"] for r in frows], ["basic", "basic"])

    def test_no_long_dashes_in_http_fallbacks(self):
        reply = "Ice \u2014 solid water \u2013 floats because it is less dense. Heat \u2014 energy \u2013 melts ice."
        for path, body in (
            ("/api/study/next_questions", {"reply": reply, "question": "Why \u2014 ice?", "count": 3}),
            ("/api/study/quick_check", {"reply": reply, "question": "Why \u2014 ice?"}),
            ("/api/study/flashcards", {"reply": reply, "question": "Why \u2014 ice?", "count": 3}),
        ):
            code, payload = post(path, body)[1]
            self.assertEqual(code, 200, path)
            self.assertTrue(payload["fallback"])
            self.assertTrue(no_long_dashes(json.dumps(payload)), payload)


if __name__ == "__main__":
    unittest.main()
