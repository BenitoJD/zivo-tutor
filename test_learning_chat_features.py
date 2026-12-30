#!/usr/bin/env python3
"""Mock-based unit tests for feature_learning_chat HTTP routes.

No database or Pi process is required: history_db, tutor_harness and prefs I/O
are patched. Covers GET state/prefs/spine/proofs/lesson, Tutor Protocol POST,
and every learning action with a happy path, a validation error and LLM
unavailability fallbacks.
"""
import copy
import os
import unittest
from unittest import mock

import chat_learning
import feature_learning_chat as flc
import history_db
import tutor_harness


EXPECTED_ACTIONS = {
    "set_mode", "stuck", "three_things", "three_thing_toggle", "checkin", "energy",
    "hint_next", "hint_reset", "cloze_check", "pretest_guess", "recall_answer",
    "recall_snooze", "exit_get", "exit_save", "rough_choice", "park_add", "park_action",
    "teachback", "viva_start", "viva_answer", "step_check", "fading_check", "rung_start",
    "rung_answer", "lost_triage", "microscope_answer", "hotspot_explain", "visual_answer",
    "mnemonic_save", "mnemonic_check", "label_quiz_result", "margin_add", "margin_delete",
    "margin_list", "tricky_add", "tricky_list", "tricky_clear", "swap_create", "swap_grade",
    "postcard", "prefs_set", "verify_set", "spec_set", "why_this", "lookback", "rewrite",
    "autopilot_reset", "block_get", "block_step", "proof_list", "proof_award",
    "course_forge", "monday_schedule", "monday_start", "monday_answer", "monday_status",
    "class_create", "class_assign", "class_record", "class_results", "class_digest",
    "class_delete", "topic_watch_add", "topic_watch_brief", "topic_watch_delete",
    "shadow", "say_exam", "recap", "jot_clean", "walk_queue", "capture_action",
    "transcribe",
}

SID = "sess-0001"


class FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _default_lesson():
    return {
        "objective": "Add fractions with unlike denominators",
        "hints": [
            "Notice the denominators differ.",
            "First move: find a common denominator.",
            "Partial frame: rewrite each fraction with the common denominator.",
            "Full solve: add the numerators and simplify.",
        ],
        "cloze": {
            "before": "Ice floats because ", "after": ".",
            "answer": "it is less dense", "accept": ["less dense"],
        },
        "pretest": {
            "question": "Which is denser: ice or water?",
            "options": ["ice", "water", "same"], "answer": 1,
            "why": "Water is denser than ice.",
        },
        "predict": {
            "question": "What happens to ice when you add heat?",
            "options": ["melts", "freezes", "stays"], "answer": 0,
            "why": "Heat melts ice.",
        },
        "prereq": {
            "checks": [
                {"question": "What is 1/2 + 1/4?", "options": ["3/4", "1/2", "2/6"], "answer": 0}
            ],
            "mini_lesson": "Find a common denominator.",
            "retry": "Try 1/3 + 1/6.",
        },
        "teach_back": {
            "prompt": "Teach fractions in one minute",
            "key_points": ["same denominator", "add numerators", "simplify"],
        },
        "defend": {
            "challenge": "What if denominators are different?",
            "ideal": "Find a common denominator before adding.",
        },
        "viva": {
            "topic": "fractions",
            "openers": [
                "Convince me fractions add cleanly.",
                "What if denominators differ?",
                "Where does the rule break?",
            ],
        },
        "flaw": {
            "title": "Fraction addition",
            "lines": ["1/2 + 1/3", "2/5", "That is the final answer."],
            "buggy": 1,
            "why": "You must use a common denominator before adding.",
        },
        "mark": {
            "prompt": "Explain adding fractions",
            "criteria": ["common denominator", "add numerators", "simplify"],
        },
        "misconception": {
            "wrong": "Add tops and bottoms",
            "right": "Use a common denominator first",
            "probe": "What do you do first?",
        },
        "remember": {"question": "What is 1/2 + 1/4?", "answer": "3/4", "accept": ["three quarters"]},
        "visual": {
            "kind": "whatif",
            "steps": [{"label": "Numerator", "detail": "Start"}],
            "hotspots": {"Numerator": "The top number of a fraction."},
            "predict": {"question": "What happens to ice when you add heat?", "options": ["melts", "freezes", "stays"], "answer": 0, "why": "Heat melts ice."},
            "whatif": {"question": "What happens as the value rises?", "variable": "temp", "unit": "C", "min": 0, "max": 100, "start": 50, "outcomes": ["cold", "warm", "hot"], "answer": 1},
            "lab": {"kind": "order", "question": "Order the steps", "items": ["first", "second", "third"], "predict": ["A", "B", "C"], "answer": 0},
        },
        "phrase": "same denominator first",
    }


class LearningFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.sessions = {
            SID: {
                "learning_path": {
                    "topic": "Fractions",
                    "items": [
                        {"id": "i1", "title": "Add fractions", "status": "in_progress",
                         "prompt": "Teach me adding fractions."},
                        {"id": "i2", "title": "Compare fractions", "status": "todo",
                         "prompt": "Compare 2/3 and 3/4."},
                        {"id": "i3", "title": "Multiply fractions", "status": "mastered",
                         "prompt": "Teach me multiplying fractions."},
                    ],
                },
                "learning_chat": {
                    "mode": "explain",
                    "lessons": {"101": _default_lesson()},
                    "recall": {
                        "question": "What is 1/2 + 1/4?",
                        "answer": "3/4",
                        "accept": ["three quarters"],
                        "topic": "Fractions",
                    },
                    "context_used": [
                        {"kind": "path", "label": "Fractions",
                         "detail": "Active learning path: Add fractions"}
                    ],
                    "context_by_message": {
                        "101": [{"kind": "lesson", "label": "Lesson card",
                                 "detail": "Objective from the last reply"}]
                    },
                },
            }
        }
        self.prefs = {"heard_confirm": False}
        self.review_due = []
        self.review_all = []
        self.review_flashcards = [
            {"id": 7, "item_id": 7, "kind": "flashcard",
             "prompt": "What is 1/2 + 1/4? Slide 1", "answer_text": "3/4",
             "topic": "Fractions"}
        ]
        self.saved_meta_calls = []
        self.llm_calls = []
        self.set_prompt_calls = []

        self._patches = []

        def start(target, attr, new):
            p = mock.patch.object(target, attr, new=new)
            p.start()
            self._patches.append(p)

        env_patch = mock.patch.dict(os.environ, {"ZIVO_EXTENDED_LEARNING_ACTIONS": "1"})
        env_patch.start()
        self._patches.append(env_patch)
        start(history_db, "get_session_meta", self._get_session_meta)
        start(history_db, "update_session_meta", self._update_session_meta)
        start(history_db, "mastery", self._mastery)
        start(history_db, "review_queue", self._review_queue)
        start(history_db, "get_session_with_messages", self._session_with_messages)
        start(history_db, "get_prior_messages", self._prior_messages)
        start(history_db, "review_quiz_answer", self._review_quiz_answer)
        start(history_db, "record_flashcard_grade", self._record_flashcard_grade)
        start(chat_learning, "load_prefs", self._load_prefs)
        if hasattr(chat_learning, "save_prefs"):
            start(chat_learning, "save_prefs", self._save_prefs)
        start(tutor_harness, "run_learning_coach", self._run_learning_coach)
        if hasattr(tutor_harness, "set_learning_coach_system_prompt"):
            start(tutor_harness, "set_learning_coach_system_prompt", self._set_learning_prompt)

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()

    # --- fake persistence -------------------------------------------------
    def _get_session_meta(self, sid):
        md = self.sessions.get(sid)
        if md is None:
            return None
        return {"id": sid, "metadata": copy.deepcopy(md)}

    def _update_session_meta(self, sid, metadata):
        if not isinstance(metadata, dict):
            return False
        self.saved_meta_calls.append((sid, copy.deepcopy(metadata)))
        row = self.sessions.setdefault(sid, {})
        row.update(copy.deepcopy(metadata))
        return True

    def _mastery(self, now=None):
        return {
            "topics": [
                {"topic": "Fractions", "total": 3, "mastered": 1, "due": 1,
                 "quiz_accuracy": 80.0, "quiz_attempts": 5, "attempts": 5},
            ],
            "totals": {"total": 3, "due": 1, "mastered": 1, "quiz_accuracy": 80.0},
            "recent": [],
        }

    def _review_queue(self, mode="due", kind=None, limit=30, now=None):
        if kind == "flashcard":
            items = list(self.review_flashcards)
        elif mode == "all":
            items = list(self.review_all)
        else:
            items = list(self.review_due)
        return {"mode": mode, "kind": kind or "", "items": items[:limit], "summary": {}}

    def _session_with_messages(self, sid):
        return {
            "session": {"id": sid, "title": "Fractions"},
            "messages": [
                {"id": 1, "role": "user", "content": "How do I add fractions?"},
                {"id": 2, "role": "assistant",
                 "content": "Find a common denominator, then add the numerators."},
            ],
        }

    def _prior_messages(self, sid, exclude_turn_index=None):
        return [{"role": "user", "content": "How do I add fractions?"}]

    def _review_quiz_answer(self, item_id, selected, elapsed_ms=0, **kwargs):
        correct = int(selected) == 1
        return {
            "item_id": int(item_id), "selected": int(selected), "correct": correct,
            "correct_answer": 1, "correct_text": "water",
            "explanation": "Water is denser than ice.",
        }

    def _record_flashcard_grade(self, **kwargs):
        return {"item": {"id": kwargs.get("item_id", 7)}, "grade": kwargs.get("grade", "good")}

    def _load_prefs(self):
        try:
            return chat_learning.normalize_prefs(copy.deepcopy(self.prefs))
        except Exception:
            return copy.deepcopy(self.prefs)

    def _save_prefs(self, updater):
        try:
            cur = chat_learning.normalize_prefs(copy.deepcopy(self.prefs))
        except Exception:
            cur = copy.deepcopy(self.prefs)
        if callable(updater):
            out = updater(cur)
        else:
            out = dict(cur)
            if isinstance(updater, dict):
                out.update(updater)
        if isinstance(out, dict):
            self.prefs = copy.deepcopy(out)
        else:
            self.prefs = cur
        try:
            return chat_learning.normalize_prefs(copy.deepcopy(self.prefs))
        except Exception:
            return copy.deepcopy(self.prefs)

    def _run_learning_coach(self, prompt, *args, **kwargs):
        self.llm_calls.append(prompt)
        return None

    def _set_learning_prompt(self, text):
        self.set_prompt_calls.append(text)

    # --- request helpers --------------------------------------------------
    def get(self, path, query="", expect=200):
        handler = FakeHandler(path + query)
        handled = flc.handle_get(handler, path)
        self.assertTrue(handled, path)
        self.assertIsNotNone(handler.sent, path)
        code, body = handler.sent
        self.assertEqual(code, expect, "%s -> %s" % (path, body))
        if expect == 200:
            self.assertIsInstance(body, dict)
            self.assertTrue(body.get("ok"), body)
        else:
            self.assertFalse(body.get("ok", False))
            self.assertTrue(body.get("error"))
        return body

    def post_lesson(self, data, expect=200):
        handler = FakeHandler("/api/learning/lesson")
        handled = flc.handle_post_json(handler, "/api/learning/lesson", data)
        self.assertTrue(handled)
        code, body = handler.sent
        self.assertEqual(code, expect, body)
        if expect == 200:
            self.assertTrue(body.get("ok"), body)
        else:
            self.assertFalse(body.get("ok", False))
            self.assertTrue(body.get("error"))
        return body

    def action(self, action, payload=None, sid=SID, expect=200):
        data = {"action": action}
        if sid is not None:
            data["session_id"] = sid
        if payload:
            data.update(payload)
        handler = FakeHandler("/api/learning/action")
        flc.execute_action(handler, data)
        code, body = handler.sent
        self.assertEqual(code, expect, "%s -> %s" % (action, body))
        if expect == 200:
            self.assertIsInstance(body, dict)
            self.assertTrue(body.get("ok"), body)
        else:
            self.assertFalse(body.get("ok", False))
            self.assertTrue(body.get("error"))
        return body

    def bad(self, action, payload=None, sid=SID, expect=400):
        return self.action(action, payload=payload, sid=sid, expect=expect)

    # --- GET routes -------------------------------------------------------
    def test_route_ownership(self):
        h = FakeHandler("/api/other")
        self.assertFalse(flc.handle_get(h, "/api/other"))
        self.assertIsNone(h.sent)
        self.assertFalse(flc.handle_post_json(h, "/api/other", {}))
        self.assertIsNone(h.sent)

    def test_get_state_happy_and_fallback(self):
        body = self.get("/api/learning/state", "?session_id=" + SID)
        self.assertIn("state", body)
        self.assertIsInstance(body["state"], dict)
        self.assertIsInstance(body["lessons"], dict)
        self.assertIn("mode", body["state"])
        # DB failures degrade gracefully to a usable state.
        with mock.patch.object(history_db, "get_session_meta", side_effect=RuntimeError("db down")), \
                mock.patch.object(chat_learning, "get_state", side_effect=RuntimeError("db down")), \
                mock.patch.object(history_db, "mastery", side_effect=RuntimeError("db down")):
            body2 = self.get("/api/learning/state", "?session_id=fallback-1")
        self.assertIsInstance(body2["state"], dict)
        self.assertIsInstance(body2["lessons"], dict)

    def test_get_state_validation(self):
        self.get("/api/learning/state", "", expect=400)
        self.get("/api/learning/state", "?session_id=bad%20id!", expect=400)
        self.get("/api/learning/state", "?session_id=abc", expect=400)

    def test_get_prefs(self):
        body = self.get("/api/learning/prefs")
        self.assertIsInstance(body["prefs"], dict)
        self.assertIn("heard_confirm", body["prefs"])
        self.assertFalse(body["prefs"]["heard_confirm"])

    def test_get_spine_happy_and_validation(self):
        body = self.get("/api/learning/spine", "?session_id=" + SID)
        self.assertIn("spine", body)
        self.assertIsInstance(body["spine"], dict)
        self.get("/api/learning/spine", "", expect=400)
        self.get("/api/learning/spine", "?session_id=bad%20id!", expect=400)
        with mock.patch.object(history_db, "mastery", side_effect=RuntimeError("db down")):
            body2 = self.get("/api/learning/spine", "?session_id=" + SID)
        self.assertIsInstance(body2["spine"], dict)

    def test_get_proofs(self):
        body = self.get("/api/learning/proofs")
        self.assertIsInstance(body["proofs"], list)
        self.assertIsInstance(body["passport"], list)
        self.action("proof_award", {"topic": "Fractions", "title": "Transfer proof",
                                    "quote": "Fractions are just equal parts."})
        body2 = self.get("/api/learning/proofs")
        self.assertTrue(any(p.get("title") == "Transfer proof" for p in body2["proofs"]))
        self.assertTrue(any(p.get("topic") == "Fractions" for p in body2["passport"]))

    def test_get_lesson_protocol_and_validation(self):
        body = self.get("/api/learning/lesson",
                        "?question=Add%201/2%20and%201/3&mode=lesson&topic=Fractions")
        self.assertIn("plan", body)
        plan = body["plan"]
        self.assertIsInstance(plan, dict)
        for key in ("contract_version", "question", "objective", "lesson_steps",
                    "check", "teach_back", "hint_rungs"):
            self.assertIn(key, plan)
        self.get("/api/learning/lesson", "?mode=lesson", expect=400)
        self.get("/api/learning/lesson", "?question=Add&mode=bogus", expect=400)

    def test_post_lesson_protocol_and_validation(self):
        body = self.post_lesson({"question": "Add 1/2 and 1/3", "mode": "coach",
                                 "topic": "Fractions"})
        for key in ("ok", "plan", "contract_version", "prompt", "lesson_steps",
                    "check", "teach_back", "hint_rungs"):
            self.assertIn(key, body)
        self.assertIsInstance(body["lesson_steps"], list)
        self.assertIsInstance(body["hint_rungs"], list)
        self.assertTrue(body["prompt"])
        self.post_lesson({"mode": "lesson"}, expect=400)
        self.post_lesson({"question": "Add fractions", "mode": "nope"}, expect=400)
        self.post_lesson("not-an-object", expect=400)

    # --- action registry and dispatcher errors ---------------------------
    def test_all_actions_registered(self):
        all_names = set(flc._ACTIONS.keys()) | set(flc._OPT_IN_ACTIONS.keys())
        self.assertEqual(all_names, EXPECTED_ACTIONS)
        self.assertEqual(set(flc._ACTIONS.keys()), set(flc.CORE_ACTIONS))
        self.assertEqual(len(flc._ACTIONS), 20)
        for name, fn in list(flc._ACTIONS.items()) + list(flc._OPT_IN_ACTIONS.items()):
            self.assertTrue(callable(fn), name)

    def test_default_surface_exposes_only_core_daily_loop_actions(self):
        with mock.patch.dict(os.environ, {"ZIVO_EXTENDED_LEARNING_ACTIONS": "0"}):
            handler = FakeHandler("/api/learning/action")
            flc.execute_action(handler, {"action": "visual_answer", "kind": "predict", "answer": 0, "session_id": SID})
            self.assertEqual(handler.sent[0], 403)
            self.assertFalse(handler.sent[1]["ok"])
            body = self.action("set_mode", {"mode": "coach"})
            self.assertEqual(body.get("mode"), "coach")

    def test_action_dispatcher_validation_errors(self):
        h = FakeHandler("/api/learning/action")
        flc.execute_action(h, "nope")
        self.assertEqual(h.sent[0], 400)
        safe = self.bad("set_mode", {"mode": "nope"})
        self.assertIn("error", safe)
        missing = self.bad("set_mode", {"mode": "coach"}, sid="bad id!")
        self.assertIn("error", missing)
        h = FakeHandler("/api/learning/action")
        flc.execute_action(h, {"session_id": SID})
        self.assertEqual(h.sent[0], 400)
        h = FakeHandler("/api/learning/action")
        flc.execute_action(h, {"action": "not_real", "session_id": SID})
        self.assertEqual(h.sent[0], 400)
        self.assertFalse(h.sent[1]["ok"])
        self.assertIn("error", h.sent[1])

    # --- session and contract actions ------------------------------------
    def test_set_mode(self):
        body = self.action("set_mode", {"mode": "coach"})
        self.assertEqual(body.get("mode"), "coach")
        self.assertIn("state", body)
        self.bad("set_mode", {"mode": "bogus"})
        self.bad("set_mode", {})

    def test_stuck(self):
        body = self.action("stuck", {"message_id": "101", "objective": "Add fractions"})
        self.assertIn("prompt", body)
        self.assertIn("Add fractions", body["prompt"])
        self.assertEqual(body.get("stuck"), 1)
        self.bad("stuck", {"message_id": "bad id!"})

    def test_three_things_and_toggle(self):
        body = self.action("three_things", {"items": ["Explain fractions", "Add fractions", "Teach it back"]})
        self.assertEqual(len(body.get("three_things") or []), 3)
        body2 = self.action("three_thing_toggle", {"index": 0})
        self.assertTrue(body2["three_things"][0]["done"])
        self.assertIn("state", body2)
        self.action("three_thing_toggle", {"index": 0})
        body3 = self.action("three_things", {"auto": True})
        self.assertGreaterEqual(len(body3.get("three_things") or []), 1)
        self.bad("three_things", {"items": "not-a-list"})
        self.action("three_things", {"items": ["One"]})
        self.bad("three_thing_toggle", {"index": 9})
        self.bad("three_thing_toggle", {"index": "x"})

    def test_checkin_and_energy_alias(self):
        body = self.action("checkin", {"energy": "steady"})
        self.assertEqual(body.get("energy"), "steady")
        self.bad("checkin", {"energy": "hyper"})
        self.bad("checkin", {})
        body2 = self.action("energy", {"energy": "sharp"})
        self.assertEqual(body2.get("energy"), "sharp")
        body3 = self.action("energy", {"energy": ""})
        self.assertEqual(body3.get("energy"), "")
        self.bad("energy", {"energy": "amped"})

    def test_hint_ladder_and_reset(self):
        b1 = self.action("hint_next", {"message_id": "101"})
        self.assertIn("rung", b1)
        self.assertEqual(b1.get("index"), 0)
        self.assertEqual(b1.get("total"), 4)
        b2 = self.action("hint_next", {"message_id": "101"})
        self.assertEqual(b2.get("index"), 1)
        for _ in range(4):
            b_more = self.action("hint_next", {"message_id": "101"})
        self.assertEqual(b_more.get("index"), 3)
        reset = self.action("hint_reset", {"message_id": "101"})
        self.assertEqual(reset.get("level"), 0)
        b_again = self.action("hint_next", {"message_id": "101"})
        self.assertEqual(b_again.get("index"), 0)
        # Derived hints when no lesson hints are present.
        b_derived = self.action("hint_next", {"objective": "Explain density"}, sid="sess-fresh-hint")
        self.assertIn("density", b_derived.get("rung", ""))
        self.bad("hint_next", {"message_id": "bad id!"})
        self.bad("hint_reset", {"message_id": "bad id!"})

    def test_cloze_check(self):
        body = self.action("cloze_check", {"message_id": "101", "answer": "it is less dense"})
        self.assertTrue(body.get("correct"))
        self.assertEqual(body.get("expected"), "it is less dense")
        self.assertTrue(body.get("feedback"))
        wrong = self.action("cloze_check", {"message_id": "101", "answer": "it is heavy"})
        self.assertFalse(wrong.get("correct"))
        explicit = self.action("cloze_check", {"cloze": {"answer": "x", "accept": ["x"]}, "answer": "x"})
        self.assertTrue(explicit.get("correct"))
        self.bad("cloze_check", {"message_id": "101"})
        self.bad("cloze_check", {"message_id": "101", "answer": "x", "cloze": "nope"})

    def test_pretest_guess(self):
        body = self.action("pretest_guess", {"message_id": "101", "kind": "pretest", "guess": 1})
        self.assertTrue(body.get("correct"))
        self.assertEqual(body.get("answer"), 1)
        self.assertIn("why", body)
        body2 = self.action("pretest_guess", {"message_id": "101", "kind": "predict", "guess": "stays"})
        self.assertFalse(body2.get("correct"))
        body3 = self.action("pretest_guess", {"message_id": "101", "kind": "prereq", "q_index": 0, "guess": "3/4"})
        self.assertTrue(body3.get("correct"))
        body4 = self.action("pretest_guess", {"kind": "prereq", "q_index": 5, "guess": "no options here"})
        self.assertTrue(body4.get("saved"))
        flat = self.action("pretest_guess", {
            "kind": "predict", "guess": 0,
            "options": ["melts", "freezes", "stays"], "answer": 0, "why": "Heat melts ice.",
        })
        self.assertTrue(flat.get("correct"))
        self.assertEqual(flat.get("why"), "Heat melts ice.")
        self.bad("pretest_guess", {"message_id": "101", "kind": "bogus", "guess": 0})
        self.bad("pretest_guess", {"message_id": "101", "kind": "predict"})
        self.bad("pretest_guess", {"message_id": "101", "kind": "predict", "guess": True})

    def test_recall_answer_and_snooze(self):
        body = self.action("recall_answer", {"answer": "three quarters"})
        self.assertTrue(body.get("correct"))
        self.assertEqual(body.get("expected"), "3/4")
        # no active recall is graceful
        body_none = self.action("recall_answer", {"answer": "3/4"})
        self.assertIn("correct", body_none)
        self.assertEqual(body_none.get("status"), "none")
        body_snooze = self.action("recall_snooze", {})
        self.assertTrue(body_snooze.get("snoozed"))
        self.bad("recall_answer", {})
        self.bad("recall_snooze", {}, sid="bad id!")

    def test_exit_get_and_save(self):
        body = self.action("exit_get", {})
        self.assertIn("ticket", body)
        self.assertIsInstance(body["ticket"].get("lines"), list)
        saved = self.action("exit_save", {
            "lines": ["You can now add fractions.", "Still shaky: mixed numbers.",
                      "Next time start with one example."]
        })
        self.assertEqual(len(saved.get("lines") or []), 3)
        self.assertEqual(saved["ticket"]["lines"][0], "You can now add fractions.")
        body2 = self.action("exit_get", {})
        self.assertEqual(body2["ticket"]["lines"][0], "You can now add fractions.")
        self.bad("exit_save", {"lines": []})
        self.bad("exit_save", {"lines": "nope"})
        self.bad("exit_get", {}, sid="bad id!")

    def test_rough_choice(self):
        for choice in ("breathe", "hint", "easier"):
            body = self.action("rough_choice", {"choice": choice})
            self.assertEqual(body.get("choice"), choice)
            self.assertTrue(body.get("followup"))
        self.bad("rough_choice", {"choice": "run"})
        self.bad("rough_choice", {})

    def test_parked_questions(self):
        add = self.action("park_add", {"question": "Why not add denominators?", "why": "Tangent"})
        pid = add.get("id")
        self.assertTrue(pid)
        body = self.action("park_action", {"id": pid, "sub_action": "answer"})
        self.assertEqual(body.get("question"), "Why not add denominators?")
        add2 = self.action("park_add", {"question": "Another tangent"})
        done = self.action("park_action", {"id": add2.get("id"), "sub_action": "dismiss"})
        self.assertEqual(done.get("action"), "dismiss")
        self.action("park_action", {"id": "missing-id", "sub_action": "done"}, expect=404)
        self.bad("park_add", {"question": ""})
        self.bad("park_add", {"question": "x", "why": 5})
        self.bad("park_action", {"id": "x", "sub_action": "explode"})
        self.bad("park_action", {"sub_action": "done"})

    # --- teach-back and grading ------------------------------------------
    def test_teachback_teachback_kind_fallback(self):
        body = self.action("teachback", {
            "message_id": "101", "kind": "teachback",
            "text": "Use the same denominator, add the numerators and simplify the answer.",
        })
        for key in ("kind", "score", "verdict", "rows", "covered", "missed", "gap",
                    "question", "model", "strengths", "next", "fallback", "proof_awarded"):
            self.assertIn(key, body)
        self.assertEqual(body.get("kind"), "teachback")
        self.assertIsInstance(body.get("score"), int)
        self.assertTrue(body.get("fallback"))
        self.assertGreaterEqual(body.get("score"), 70)
        self.assertTrue(body.get("proof_awarded"))
        self.assertEqual(len(self.llm_calls), 1)
        self.assertEqual(len(self.set_prompt_calls), 1)
        self.assertTrue(self.set_prompt_calls[0])
        self.bad("teachback", {"message_id": "101", "kind": "teachback", "text": ""})
        self.bad("teachback", {"message_id": "101", "kind": "bogus", "text": "x"})

    def test_teachback_other_kinds_fallback(self):
        cases = [
            ("feynman", {"text": "Fractions are like cutting pizza into equal slices with a common size."}),
            ("defend", {"text": "Find a common denominator before adding because the parts must be equal."}),
            ("viva", {"text": "You need equal sized parts before you can add them together."}),
            ("flaw", {"text": "Line two is wrong because it adds tops and bottoms.", "choice": 1}),
            ("flaw", {"text": "The second line forgot a common denominator.", "choice": 0}),
            ("mark", {"text": "First find a common denominator. Then add the numerators and simplify."}),
            ("mark", {"text": "Fractions are numbers."}),
        ]
        for kind, extra in cases:
            payload = {"message_id": "101", "kind": kind}
            payload.update(extra)
            with self.subTest(kind=kind, extra=extra):
                body = self.action("teachback", payload)
                self.assertEqual(body.get("kind"), kind)
                self.assertTrue(body.get("fallback"))
                self.assertIsInstance(body.get("rows"), list)
                self.assertGreater(len(body["rows"]), 0)
        self.bad("teachback", {"kind": "flaw", "text": "x", "choice": "first"})

    def test_teachback_llm_success_merges_json(self):
        payload = {"message_id": "101", "kind": "teachback",
                   "text": "Same denominator then add numerators then simplify"}
        raw_json = ('{"score": 88, "verdict": "solid", "rows": [{"label": "same denominator", '
                    '"ok": true, "note": "clear"}], "gap": "add one example", '
                    '"question": "What example fits?", "next": "Try 1/3 + 1/6."}')
        with mock.patch.object(tutor_harness, "run_learning_coach", return_value={"text": raw_json}):
            body = self.action("teachback", payload)
        self.assertFalse(body.get("fallback"))
        self.assertEqual(body.get("score"), 88)
        self.assertEqual(body.get("gap"), "add one example")

    def test_viva_flow_and_fallback(self):
        start = self.action("viva_start", {"message_id": "101"})
        self.assertIn("question", start)
        self.assertEqual(len(start.get("openers") or []), 3)
        self.assertFalse(start.get("done"))
        a1 = self.action("viva_answer", {"text": "Fractions need equal parts first."})
        self.assertFalse(a1.get("done"))
        self.assertTrue(a1.get("next_question"))
        self.assertTrue(a1.get("fallback"))
        a2 = self.action("viva_answer", {"text": "If denominators differ we rewrite both fractions."})
        self.assertFalse(a2.get("done"))
        a3 = self.action("viva_answer", {"text": "The rule breaks when the denominator is zero."})
        self.assertTrue(a3.get("done"))
        self.assertIn("final_verdict", a3)
        self.assertIn("accuracy", a3["final_verdict"])
        # viva_start without a lesson still works through the coach fallback.
        start2 = self.action("viva_start", {"topic": "Density"}, sid="sess-fresh-viva")
        self.assertIn("question", start2)
        self.assertTrue(start2.get("fallback"))
        self.bad("viva_start", {"message_id": "bad id!"})
        self.bad("viva_answer", {"text": ""})

    def test_step_check_and_fallback(self):
        body = self.action("step_check", {
            "message_id": "101", "problem": "Add 1/2 + 1/3",
            "step": "Find a common denominator of 6", "previous": [], "current_index": 0,
        })
        self.assertIn("accepted", body)
        self.assertTrue(body.get("accepted"))
        self.assertTrue(body.get("feedback"))
        self.assertIn("why", body)
        self.assertTrue(body.get("next"))
        self.assertTrue(body.get("fallback"))
        expected = self.action("step_check", {
            "problem": "Add 1/2 + 1/3", "step": "1/3", "previous": [],
            "expected": "Find a common denominator of 6",
        })
        self.assertFalse(expected.get("accepted"))
        self.bad("step_check", {"problem": "Add", "step": ""})
        self.bad("step_check", {"problem": "Add", "step": "x", "previous": "nope"})
        self.bad("step_check", {"problem": "Add", "step": "x", "current_index": -1})

    def test_fading_check(self):
        body = self.action("fading_check", {"answer": "3/4", "expected": "3/4"})
        self.assertTrue(body.get("correct"))
        body2 = self.action("fading_check", {"answer": "three quarters", "expected": "3/4",
                                             "accept": ["three quarters"]})
        self.assertTrue(body2.get("correct"))
        self.bad("fading_check", {"answer": "3/4"})
        self.bad("fading_check", {"answer": "3/4", "expected": "3/4", "accept": "three quarters"})

    def test_rung_ladder_start_and_answer(self):
        start = self.action("rung_start", {"topic": "Fractions"})
        self.assertEqual(start.get("level"), 1)
        self.assertEqual(start.get("streak"), 0)
        self.assertIn("question", start)
        q = start["question"]
        self.assertIn("prompt", q)
        self.assertNotIn("answer", q)
        self.assertNotIn("correct_answer", q)
        ans = 1 if q.get("options") else "common denominator fractions"
        b1 = self.action("rung_answer", {"index": 0, "answer": ans})
        self.assertIn("correct", b1)
        self.assertIn("level", b1)
        self.assertIn("streak", b1)
        self.assertIn("micro_reteach", b1)
        idx = 1
        b2 = self.action("rung_answer", {"index": idx, "answer": "definitely wrong"})
        self.assertIn("next", b2)
        self.bad("rung_start", {"topic": 123})
        self.bad("rung_answer", {"index": 0})
        self.bad("rung_answer", {"index": 99, "answer": "x"})
        self.bad("rung_answer", {"index": "zero", "answer": "x"})

    def test_rung_answer_source_db_quiz(self):
        self.review_all = [
            {"id": 11, "item_id": 11, "kind": "quiz", "topic": "Fractions",
             "prompt": "Which is denser: ice or water?",
             "options": ["ice", "water", "same"]},
        ]
        start = self.action("rung_start", {"topic": "Fractions"})
        self.assertEqual(start["question"].get("item_id"), 11)
        res = self.action("rung_answer", {"index": 0, "answer": 1})
        self.assertTrue(res.get("correct"))
        self.assertEqual(res.get("correct_answer"), "water")
        self.assertEqual(res.get("explanation"), "Water is denser than ice.")

    def test_lost_triage(self):
        body = self.action("lost_triage", {
            "text": "First find a common denominator. Then add the numerators. Finally simplify the result."
        })
        beats = body.get("beats") or []
        self.assertGreaterEqual(len(beats), 2)
        self.assertLessEqual(len(beats), 5)
        self.assertTrue(all(len(b) <= 80 for b in beats))
        short = self.action("lost_triage", {"text": "One short line"})
        self.assertGreaterEqual(len(short.get("beats") or []), 2)
        self.bad("lost_triage", {"text": ""})

    def test_microscope_answer(self):
        resolved = self.action("microscope_answer", {
            "answer": True, "probe": "What do you do first?",
        })
        self.assertTrue(resolved.get("resolved"))
        self.assertGreaterEqual(resolved.get("ledger_count"), 1)
        active = self.action("microscope_answer", {
            "answer": False, "probe": "What do you do first?",
        })
        self.assertFalse(active.get("resolved"))
        self.assertIn("ledger_count", active)
        text_answer = self.action("microscope_answer", {"answer": "yes", "probe": "Use common denominator"})
        self.assertTrue(text_answer.get("resolved"))
        self.bad("microscope_answer", {"probe": "x"})
        self.bad("microscope_answer", {"answer": True, "correct": "maybe"})

    # --- visual learning ------------------------------------------------
    def test_hotspot_explain_and_fallback(self):
        body = self.action("hotspot_explain", {
            "part": "Numerator", "context": "A fraction has a top number and a bottom number.",
        })
        self.assertEqual(body.get("title"), "Numerator")
        self.assertTrue(body.get("explanation"))
        self.assertTrue(body.get("why"))
        self.assertTrue(body.get("fallback"))
        self.bad("hotspot_explain", {"context": "no part"})
        self.bad("hotspot_explain", {"part": "Numerator", "context": 5})

    def test_visual_answer(self):
        # Client-supplied correct flags are ignored; correctness comes from the stored lesson.
        body = self.action("visual_answer", {
            "kind": "predict", "answer": 0, "correct": False,
            "detail": "scrub",
        })
        self.assertTrue(body.get("correct"))
        self.assertTrue(body.get("recorded"))
        self.assertTrue(body.get("proof_awarded"))
        self.assertTrue(any(p.get("trust_tier") == "server_graded" and p.get("verified") for p in self.prefs.get("proofs") or []))
        spoof = self.action("visual_answer", {
            "kind": "predict", "answer": 1, "correct": True,
            "detail": "scrub",
        })
        self.assertFalse(spoof.get("correct"))
        self.assertFalse(spoof.get("proof_awarded"))
        whatif_ok = self.action("visual_answer", {"kind": "whatif", "answer": 1, "correct": False, "detail": "temp"})
        self.assertTrue(whatif_ok.get("correct"))
        scrub_ok = self.action("visual_answer", {"kind": "scrub", "answer": "completed", "correct": False})
        self.assertTrue(scrub_ok.get("correct"))
        order_ok = self.action("visual_answer", {"kind": "lab", "answer": "order: first > second > third", "detail": "order"})
        self.assertTrue(order_ok.get("correct"))
        order_ui = self.action("visual_answer", {
            "kind": "lab", "answer": "order: FIRST > second > third",
            "detail": "order: Order the steps | order", "correct": True,
        })
        self.assertTrue(order_ui.get("correct"))
        for kind in ("whatif", "scrub", "lab"):
            r = self.action("visual_answer", {"kind": kind, "answer": "mid", "correct": True})
            self.assertFalse(r.get("correct"))
            self.assertTrue(r.get("recorded"))
        self.bad("visual_answer", {"kind": "guess", "answer": 1})
        self.bad("visual_answer", {"kind": "whatif"})
        self.bad("visual_answer", {"kind": "whatif", "answer": 1, "correct": "maybe"})

    def test_mnemonic_save_and_check(self):
        saved = self.action("mnemonic_save", {
            "scene": "A fraction family shares one big denominator table.",
            "items": ["common denominator", {"label": "add numerators", "detail": "top numbers"}],
        })
        self.assertIsInstance(saved.get("saved"), list)
        self.assertEqual(len(saved["saved"]), 1)
        check = self.action("mnemonic_check", {
            "terms": ["common denominator", "add numerators", "simplify"],
            "said": "First find a common denominator, then add numerators and simplify.",
        })
        self.assertEqual(check.get("score"), 100)
        self.assertEqual(len(check.get("covered") or []), 3)
        check2 = self.action("mnemonic_check", {
            "terms": ["common denominator", "simplify"],
            "said": "common denominator only",
        })
        self.assertEqual(check2.get("missed"), ["simplify"])
        self.bad("mnemonic_save", {"scene": "x", "items": []})
        self.bad("mnemonic_save", {"scene": "", "items": ["a"]})
        self.bad("mnemonic_check", {"terms": [], "said": "x"})
        self.bad("mnemonic_check", {"terms": ["a"]})

    def test_label_quiz_result(self):
        body = self.action("label_quiz_result", {"correct": 7, "total": 10, "missed": ["Numerator"]})
        self.assertEqual(body.get("accuracy"), 70.0)
        self.assertIn("stats", body)
        self.bad("label_quiz_result", {"correct": 11, "total": 10})
        self.bad("label_quiz_result", {"correct": 1, "total": 0})
        self.bad("label_quiz_result", {"correct": "x", "total": 10})

    def test_margin_layer(self):
        added = self.action("margin_add", {"quote": "Ice floats because it is less dense.", "note": "Check density."})
        mid = added.get("id")
        self.assertTrue(mid)
        listed = self.action("margin_list", {})
        self.assertTrue(any(m.get("id") == mid for m in listed.get("margins") or []))
        deleted = self.action("margin_delete", {"id": mid})
        self.assertTrue(deleted.get("deleted"))
        self.action("margin_delete", {"id": mid}, expect=404)
        self.bad("margin_add", {"quote": "", "note": "x"})
        self.bad("margin_add", {"quote": "x", "note": 4})
        self.bad("margin_delete", {"id": ""})
        self.bad("margin_list", {}, sid="bad id!")

    def test_tricky_words(self):
        added = self.action("tricky_add", {"word": "denominator"})
        self.assertEqual(added.get("tricky_words"), ["denominator"])
        self.action("tricky_add", {"word": "DENOMINATOR"})
        listed = self.action("tricky_list", {})
        self.assertEqual(listed.get("tricky_words"), ["denominator"])
        cleared = self.action("tricky_clear", {})
        self.assertEqual(cleared.get("tricky_words"), [])
        self.bad("tricky_add", {"word": ""})
        self.bad("tricky_add", {"word": 3})
        self.bad("tricky_list", {}, sid="bad id!")
        self.bad("tricky_clear", {}, sid="bad id!")

    def test_swap_create_and_grade(self):
        created = self.action("swap_create", {
            "topic": "Fractions",
            "questions": ["Add 1/2 + 1/3", "Compare 2/3 and 3/4"],
        })
        code = created.get("code")
        self.assertTrue(code)
        self.assertEqual(created.get("link"), "#zl-swap=" + code)
        graded = self.action("swap_grade", {
            "topic": "Fractions",
            "questions": ["Add 1/2 + 1/3"],
            "answers": ["Find a common denominator of 6 and add numerators to get 5/6."],
        })
        self.assertEqual(len(graded.get("results") or []), 1)
        self.assertTrue(graded.get("feedback"))
        self.assertTrue(graded.get("fallback"))
        graded_expected = self.action("swap_grade", {
            "topic": "Fractions",
            "questions": [{"prompt": "Add 1/2 + 1/4", "answer": "3/4"}],
            "answers": ["3/4"],
        })
        self.assertEqual(graded_expected["results"][0]["score"], 100)
        self.bad("swap_create", {"topic": "Fractions", "questions": []})
        self.bad("swap_create", {"topic": "", "questions": ["q"]})
        self.bad("swap_grade", {"questions": ["q"], "answers": []})
        self.bad("swap_grade", {"questions": ["q", "q2"], "answers": ["one"]})

    def test_postcard(self):
        body = self.action("postcard", {
            "text": "Fractions need the same denominator first.", "source": "teachback",
        })
        self.assertTrue(body.get("link", "").startswith("#zl-postcard="))
        self.assertTrue(body.get("saved"))
        payload = body.get("payload") or {}
        self.assertEqual(payload.get("v"), "zlpostcard1")
        self.assertIn("text", payload)
        self.bad("postcard", {"text": ""})
        self.bad("postcard", {"text": "x", "source": 9})

    # --- memory, prefs and spec -----------------------------------------
    def test_prefs_set(self):
        body = self.action("prefs_set", {
            "prefs": {
                "straight_talk": True, "heard_confirm": True,
                "kids_mode": False,
                "autopilot": {"enabled": False},
            }
        })
        prefs = body.get("prefs") or {}
        self.assertTrue(prefs.get("straight_talk"))
        self.assertEqual(prefs.get("heard_confirm"), True)
        self.assertIn("heard_confirm", prefs)
        self.assertNotIn("two_lane_lang", prefs)
        self.assertNotIn("code_switch_lang", prefs)
        self.bad("prefs_set", {"prefs": "nope"})
        self.bad("prefs_set", {"prefs": {"unknown_key": True}})
        self.bad("prefs_set", {"prefs": {"two_lane_lang": "hi"}})
        self.bad("prefs_set", {"prefs": {"straight_talk": "yes"}})
        self.bad("prefs_set", {"prefs": {"spec": "not-an-object"}})

    def test_spec_set(self):
        body = self.action("spec_set", {
            "board": "CBSE", "subject": "Maths", "tier": "Class 10", "date": "2027-03-01",
        })
        self.assertEqual(body.get("spec", {}).get("board"), "CBSE")
        self.assertIn("predicted_pct", body)
        self.assertIn("grade", body)
        self.bad("spec_set", {"board": "", "subject": "Maths"})
        self.bad("spec_set", {"board": "CBSE", "subject": "Maths", "date": "01-03-2027"})
        self.bad("spec_set", {"board": "CBSE"})

    def test_why_this(self):
        body = self.action("why_this", {"message_id": "101"})
        ctx = body.get("context_used") or []
        self.assertEqual(len(ctx), 1)
        self.assertEqual(ctx[0].get("kind"), "lesson")
        latest = self.action("why_this", {})
        self.assertEqual(len(latest.get("context_used") or []), 1)
        self.bad("why_this", {"message_id": "bad id!"})

    def test_lookback(self):
        self.action("teachback", {
            "message_id": "101", "kind": "teachback",
            "text": "Use a common denominator and add the numerators.",
        })
        self.action("teachback", {
            "message_id": "101", "kind": "teachback",
            "text": "Use a common denominator, add the numerators, simplify, and give one example.",
        })
        body = self.action("lookback", {"topic": "Fractions"})
        self.assertIn("before", body)
        self.assertIn("after", body)
        self.assertIn("changed", body)
        self.assertIn("message", body)
        empty = self.action("lookback", {})
        self.assertIn("message", empty)
        self.bad("lookback", {"topic": 123})

    def test_rewrite_straight_talk_fallback(self):
        st = self.action("rewrite", {
            "kind": "straight_talk",
            "text": "Fractions are a piece of cake. Just add the tops and bottoms!",
        })
        self.assertEqual(st.get("kind"), "straight_talk")
        self.assertTrue(st.get("result"))
        self.assertIsInstance(st.get("lines"), list)
        self.assertEqual(st.get("original"), "Fractions are a piece of cake. Just add the tops and bottoms!")
        self.assertTrue(st.get("fallback"))
        self.bad("rewrite", {"kind": "two_lane", "text": "Fractions need a common denominator.", "lang": "hi"})
        self.bad("rewrite", {"kind": "bogus", "text": "x"})
        self.bad("rewrite", {"kind": "straight_talk", "text": ""})

    def test_rewrite_straight_talk_llm_success(self):
        raw = '{"result": "1. Fractions are not easy. 2. Add numerators only after a common denominator.", "lines": ["Fractions are not easy.", "Add numerators only after a common denominator."], "flagged": ["piece of cake"]}'
        with mock.patch.object(tutor_harness, "run_learning_coach", return_value={"text": raw}):
            body = self.action("rewrite", {"kind": "straight_talk", "text": "Fractions are a piece of cake."})
        self.assertFalse(body.get("fallback"))
        self.assertEqual(len(body.get("lines") or []), 2)
        self.assertEqual(body.get("flagged"), ["piece of cake"])

    def test_autopilot_reset(self):
        self.action("prefs_set", {"prefs": {"autopilot": {"enabled": True, "stats": {"math": {"wins": 3}}}}})
        body = self.action("autopilot_reset", {})
        ap = body.get("prefs", {}).get("autopilot") or {}
        self.assertEqual(ap.get("stats"), {})
        self.bad("autopilot_reset", {}, sid="bad id!")

    # --- motivation and structures --------------------------------------
    def test_block_get_and_step(self):
        body = self.action("block_get", {"auto": True})
        block = body.get("block") or {}
        self.assertIn("steps", block)
        self.assertGreaterEqual(len(block.get("steps") or []), 1)
        self.assertIn("minutes", block)
        step = self.action("block_step", {"index": 0})
        self.assertEqual(step.get("index"), 0)
        self.assertIn("step", step)
        self.assertIn("prompt", step)
        self.bad("block_get", {"auto": "yes"})
        self.bad("block_step", {"index": 99})
        self.bad("block_step", {"index": -1})
        self.bad("block_step", {})

    def test_proof_list_and_award(self):
        listed = self.action("proof_list", {})
        self.assertIsInstance(listed.get("proofs"), list)
        self.assertIsInstance(listed.get("passport"), list)
        awarded = self.action("proof_award", {
            "topic": "Fractions", "title": "Teach-back proof", "quote": "Same denominator first.",
        })
        self.assertTrue(awarded.get("awarded"))
        self.assertTrue(awarded.get("proof"))
        again = self.action("proof_award", {
            "topic": "Fractions", "title": "Teach-back proof", "quote": "Same denominator first.",
        })
        self.assertFalse(again.get("awarded"))
        self.bad("proof_award", {"topic": "", "title": "x"})
        self.bad("proof_award", {"topic": "Fractions", "title": ""})
        self.bad("proof_list", {}, sid="bad id!")

    def test_course_forge_create_list_resume(self):
        created = self.action("course_forge", {"sub_action": "create", "topic": "Fractions"})
        course = created.get("course") or {}
        self.assertTrue(course.get("id"))
        self.assertIsInstance(course.get("lessons"), list)
        self.assertGreaterEqual(len(course.get("lessons") or []), 1)
        listed = self.action("course_forge", {"sub_action": "list"})
        self.assertTrue(any(c.get("id") == course.get("id") for c in listed.get("courses") or []))
        resumed = self.action("course_forge", {"sub_action": "resume", "course_id": course.get("id")})
        self.assertEqual(resumed.get("course", {}).get("id"), course.get("id"))
        self.action("course_forge", {"sub_action": "resume", "course_id": "missing"}, expect=404)
        self.bad("course_forge", {"sub_action": "explode"})
        self.bad("course_forge", {"sub_action": "create", "topic": 5})

    def test_monday_schedule_status_and_call(self):
        sched = self.action("monday_schedule", {"enabled": True, "weekday": 0, "hour": 18})
        self.assertEqual(sched.get("weekday"), 0)
        self.assertEqual(sched.get("hour"), 18)
        status = self.action("monday_status", {})
        self.assertIn("due", status)
        self.assertIn("enabled", status)
        self.assertTrue(status.get("enabled"))
        started = self.action("monday_start", {})
        questions = started.get("questions") or []
        self.assertGreaterEqual(len(questions), 1)
        for q in questions:
            self.assertIn("item_id", q)
            self.assertNotIn("answer", q)
            self.assertNotIn("answer_text", q)
        target = questions[0]
        if target.get("options") and len(target["options"]) > 1:
            ans = target["options"][1]
        else:
            ans = "Fractions share a common denominator."
        answered = self.action("monday_answer", {"item_id": target.get("item_id"), "answer": ans})
        self.assertIn("correct", answered)
        self.assertIn("feedback", answered)
        self.assertIn("done", answered)
        self.bad("monday_schedule", {"enabled": True})
        self.bad("monday_schedule", {"enabled": "yes", "weekday": 0, "hour": 18})
        self.bad("monday_schedule", {"enabled": True, "weekday": 9, "hour": 18})
        self.bad("monday_answer", {"item_id": "x"})
        self.bad("monday_answer", {"answer": "x"})
        self.bad("monday_status", {}, sid="bad id!")
        self.bad("monday_start", {}, sid="bad id!")

    def test_class_flow(self):
        created = self.action("class_create", {"name": "Class 10 Maths"})
        cid = (created.get("class") or {}).get("id")
        self.assertTrue(cid)
        assigned = self.action("class_assign", {
            "class_id": cid, "title": "Fractions lesson",
            "prompt": "Teach adding fractions.", "due": "2027-01-10",
        })
        self.assertTrue(assigned.get("assignment"))
        recorded = self.action("class_record", {
            "class_id": cid, "student": "Asha", "mastery": 72,
            "weak": ["common denominator"],
        })
        self.assertEqual(recorded.get("mastery_pct"), 72)
        recorded2 = self.action("class_record", {
            "class_id": cid, "student": "Ben", "mastery": 48, "weak": "common denominator, simplify",
        })
        self.assertTrue(recorded2.get("ok"))
        results = self.action("class_results", {"class_id": cid})
        self.assertIn("results", results)
        digest = self.action("class_digest", {"class_id": cid})
        self.assertTrue(digest.get("digest"))
        deleted = self.action("class_delete", {"class_id": cid})
        self.assertTrue(deleted.get("deleted"))
        self.action("class_results", {"class_id": cid}, expect=404)
        self.bad("class_create", {"name": ""})
        self.bad("class_assign", {"class_id": cid, "title": "x", "prompt": ""})
        self.bad("class_record", {"class_id": cid, "student": "Asha", "mastery": 140})
        self.bad("class_record", {"class_id": cid, "student": "", "mastery": 50})
        self.bad("class_results", {})
        self.bad("class_digest", {})
        self.bad("class_delete", {})

    def test_topic_watch_flow_and_fallback(self):
        added = self.action("topic_watch_add", {"topic": "Fractions in everyday life"})
        wid = added.get("id")
        self.assertTrue(wid)
        brief = self.action("topic_watch_brief", {"id": wid})
        self.assertTrue(brief.get("brief"))
        self.assertEqual(brief.get("topic"), "Fractions in everyday life")
        self.assertIsInstance(brief.get("items"), list)
        self.assertTrue(brief.get("at"))
        self.assertTrue(brief.get("fallback"))
        deleted = self.action("topic_watch_delete", {"id": wid})
        self.assertTrue(deleted.get("deleted"))
        self.bad("topic_watch_add", {"topic": ""})
        self.bad("topic_watch_add", {"topic": "x", "url": "ftp://example.com/feed"})
        self.bad("topic_watch_brief", {"id": True})
        self.bad("topic_watch_brief", {})  # no subscriptions left
        self.bad("topic_watch_delete", {"id": ""})

    def test_topic_watch_brief_ids_and_missing(self):
        a = self.action("topic_watch_add", {"topic": "Algebra"})
        b = self.action("topic_watch_add", {"topic": "Geometry"})
        brief = self.action("topic_watch_brief", {})
        self.assertEqual(brief.get("topic"), "Geometry")
        brief_a = self.action("topic_watch_brief", {"id": a["id"]})
        self.assertEqual(brief_a.get("topic"), "Algebra")
        self.bad("topic_watch_brief", {"id": "missing"}, expect=404)

    # --- voice helpers --------------------------------------------------
    def test_shadow(self):
        body = self.action("shadow", {"target": "photosynthesis", "heard": "photo synthesis"})
        self.assertIn("words", body)
        self.assertIn("accuracy", body)
        self.assertIn("missed", body)
        self.assertIn("tip", body)
        self.bad("shadow", {"target": "", "heard": "x"})
        self.bad("shadow", {"target": "x"})

    def test_say_exam_and_fallback(self):
        body = self.action("say_exam", {
            "transcript": "Fractions need a common denominator before you add the numerators.",
            "seconds": 12.0, "pauses": [0.5, 2.5],
            "prompt": "Explain adding fractions",
            "lesson": {"defend": {"ideal": "Find a common denominator before adding."}},
        })
        for key in ("wpm", "words", "fillers", "filler_count", "long_pauses",
                    "pause_ratio", "clarity", "rubric", "sample_answer", "fallback"):
            self.assertIn(key, body)
        self.assertTrue(body.get("fallback"))
        self.assertTrue(body.get("sample_answer"))
        self.bad("say_exam", {"transcript": "x", "seconds": 0})
        self.bad("say_exam", {"transcript": "x", "seconds": 10, "pauses": "nope"})
        self.bad("say_exam", {"seconds": 10})

    def test_recap_and_fallback(self):
        body = self.action("recap", {"session_id": SID})
        lines = body.get("lines") or []
        self.assertGreaterEqual(len(lines), 2)
        self.assertLessEqual(len(lines), 14)
        for line in lines:
            self.assertIn(line.get("speaker"), ("coach", "student"))
            self.assertEqual(line.get("voice"), "nora" if line["speaker"] == "coach" else "arthur")
            self.assertTrue(line.get("text"))
        self.assertTrue(body.get("title"))
        self.assertTrue(body.get("fallback"))
        self.bad("recap", {}, sid=None)
        self.bad("recap", {}, sid="bad id!")

    def test_jot_clean_and_fallback(self):
        body = self.action("jot_clean", {
            "text": "um so like i was thinking about why fractions need a common denominator?",
        })
        self.assertIn("original", body)
        self.assertTrue(body.get("question"))
        self.assertTrue(body.get("suggestion"))
        self.assertTrue(body.get("fallback"))
        self.assertTrue(body["question"].endswith("?"))
        self.bad("jot_clean", {"text": ""})
        self.bad("jot_clean", {"text": 5})

    def test_walk_queue(self):
        body = self.action("walk_queue", {})
        items = body.get("items") or []
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].get("item_id"), 7)
        self.assertEqual(items[0].get("prompt"), "What is 1/2 + 1/4? Slide 1")
        self.assertEqual(items[0].get("answer_text"), "3/4")
        with mock.patch.object(history_db, "review_queue", side_effect=RuntimeError("db down")):
            body2 = self.action("walk_queue", {})
        self.assertEqual(body2.get("items"), [])
        self.bad("walk_queue", {}, sid="bad id!")

    def test_capture_action_all_kinds(self):
        for kind in ("snap", "figure", "page", "ink", "syllabus", "past_paper", "lecture", "label"):
            body = self.action("capture_action", {"kind": kind})
            self.assertTrue(body.get("prompt"), kind)
            self.assertTrue(body.get("mode"), kind)
            self.assertEqual(body.get("kind"), kind)
        self.bad("capture_action", {"kind": "selfie"})
        self.bad("capture_action", {})

    def test_transcribe_action_local_asr_paths(self):
        import base64
        audio = base64.b64encode(b"RIFF" + b"x" * 1400).decode()
        with mock.patch.object(flc, "_transcribe_audio", return_value={"text": "why do we have seasons", "duration_sec": 2.4, "asr_sec": 0.8}) as tr:
            body = self.action("transcribe", {"audio_b64": audio, "mime": "audio/webm", "language": "en-US"})
        self.assertTrue(body.get("ok"))
        self.assertEqual(body.get("text"), "why do we have seasons")
        self.assertEqual(body.get("duration_sec"), 2.4)
        self.assertEqual(body.get("provider"), "tinyasr")
        tr.assert_called_once()
        with mock.patch.object(flc, "_transcribe_audio", return_value={"text": "", "duration_sec": 1.0, "asr_sec": 0.2}):
            empty = self.action("transcribe", {"audio_b64": audio, "mime": "audio/webm"})
        self.assertTrue(empty.get("ok"))
        self.assertTrue(empty.get("empty"))
        with mock.patch.object(flc, "_transcribe_audio", return_value=None):
            down = self.bad("transcribe", {"audio_b64": audio, "mime": "audio/webm"}, expect=503)
        self.assertEqual(down.get("error_code"), "asr_unavailable")
        # Validation paths.
        self.bad("transcribe", {"audio_b64": "short", "mime": "audio/webm"})
        self.bad("transcribe", {"audio_b64": "not base64 !!!", "mime": "audio/webm"})
        self.bad("transcribe", {"audio_b64": base64.b64encode(b"x" * 200).decode(), "mime": "audio/webm"})
        self.bad("transcribe", {"audio_b64": audio, "mime": "video/mp4"})
        self.bad("transcribe", {"mime": "audio/webm"})


if __name__ == "__main__":
    unittest.main()
