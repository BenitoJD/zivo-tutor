#!/usr/bin/env python3
"""Deterministic learner companion tests: snapshot, actions, handoff, closing, routes."""

import copy
import unittest
from pathlib import Path
from unittest import mock

import chat_learning
import companion
import feature_companion
import history_db
import keep_learning


SID = "sess-comp-1"
PATH = {
    "topic": "Fractions",
    "current_id": "compare",
    "items": [
        {"id": "add", "title": "Add fractions", "status": "mastered",
         "prompt": "Teach me adding fractions.", "kind": "core"},
        {"id": "compare", "title": "Compare fractions", "status": "covered",
         "prompt": "Compare 2/3 and 3/4.", "kind": "core"},
        {"id": "multiply", "title": "Multiply fractions", "status": "todo",
         "prompt": "Teach me multiplying fractions.", "kind": "core"},
    ],
}


class FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


class CompanionTest(unittest.TestCase):
    def setUp(self):
        self.prefs = {}
        self.sessions = {
            SID: {
                "title": "Fractions chat",
                "metadata": {
                    "learning_path": copy.deepcopy(PATH),
                    "learning_paths_archive": [],
                    "learning_chat": {
                        "exit_ticket": {},
                        "teachbacks": [],
                    },
                },
            }
        }
        self.profile = {"name": "Ana"}
        self.summary = {"due_now": 0, "due_reviews": 0, "total_items": 2}
        self.memories = []
        self._patches = []

        def start(target, attr, new):
            p = mock.patch.object(target, attr, new=new)
            p.start()
            self._patches.append(p)

        start(chat_learning, "load_prefs", self._load_prefs)
        start(chat_learning, "save_prefs", self._save_prefs)
        start(chat_learning, "get_state", self._get_state)
        start(chat_learning, "save_state", self._save_state)
        start(history_db, "get_session_meta", self._get_session_meta)
        start(history_db, "update_session_meta", self._update_session_meta)
        start(history_db, "get_learner_profile", lambda: copy.deepcopy(self.profile))
        start(history_db, "review_summary", lambda now=None: copy.deepcopy(self.summary))
        start(history_db, "list_learner_memories", lambda limit=8, **kw: list(self.memories[-limit:]))
        start(history_db, "add_learner_memory", self._add_memory)
        start(history_db, "list_sessions", lambda limit=8, offset=0: [])

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()

    # --- fakes -----------------------------------------------------------
    def _load_prefs(self):
        return chat_learning.normalize_prefs(copy.deepcopy(self.prefs))

    def _save_prefs(self, updater):
        cur = chat_learning.normalize_prefs(copy.deepcopy(self.prefs))
        out = updater(copy.deepcopy(cur)) if callable(updater) else dict(cur)
        self.prefs = chat_learning.normalize_prefs(out if isinstance(out, dict) else cur)
        return copy.deepcopy(self.prefs)

    def _get_state(self, sid):
        meta = (self.sessions.get(sid) or {}).get("metadata") or {}
        return chat_learning.normalize_state(copy.deepcopy(meta.get("learning_chat") or {}))

    def _save_state(self, sid, state):
        row = self.sessions.setdefault(sid, {"title": "Fractions chat", "metadata": {}})
        row.setdefault("metadata", {})["learning_chat"] = chat_learning.normalize_state(copy.deepcopy(state))

    def _get_session_meta(self, sid):
        row = self.sessions.get(sid)
        if not row:
            return None
        return {"id": sid, "title": row.get("title") or "", "metadata": copy.deepcopy(row.get("metadata") or {})}

    def _update_session_meta(self, sid, upd):
        row = self.sessions.setdefault(sid, {"title": "Fractions chat", "metadata": {}})
        row.setdefault("metadata", {}).update(copy.deepcopy(upd or {}))
        return True

    def _add_memory(self, text, kind="fact", source="manual"):
        item = {"id": "m%d" % (len(self.memories) + 1), "text": text, "kind": kind}
        self.memories.append(item)
        return item

    # --- helpers ---------------------------------------------------------
    def checkin(self, energy="steady", minutes=10):
        return companion.handle_action({"action": "checkin", "energy": energy, "minutes": minutes, "session_id": SID})

    def test_snapshot_falls_back_to_existing_path_and_bookmark(self):
        snap = companion.build_snapshot()
        self.assertTrue(snap["ok"])
        self.assertTrue(snap["empty"])
        self.assertEqual(snap["greeting"], "Welcome")
        self.assertEqual(snap["name"], "Ana")
        self.assertEqual(snap["last_session"]["session_id"], "")

        companion.sync_last_session(SID, path=PATH, lesson={"objective": "Compare fractions"})
        snap1 = companion.build_snapshot()
        self.assertFalse(snap1["empty"])
        self.assertEqual(snap1["greeting"], "Welcome back")
        self.assertEqual(snap1["last_session"]["session_id"], SID)
        self.assertEqual(snap1["last_session"]["topic"], "Fractions")
        self.assertEqual(snap1["last_session"]["can_now"], "We worked through Compare fractions.")
        self.assertEqual(snap1["next_step"]["title"], "Multiply fractions")

        saved = companion.record_bookmark(
            SID, path=PATH, lines=["I can compare fractions.", "Denominators still trip me up.", "Next: multiply fractions."],
        )
        snap2 = companion.build_snapshot()
        self.assertFalse(snap2["empty"])
        ls = snap2["last_session"]
        self.assertEqual(ls["can_now"], "I can compare fractions.")
        self.assertEqual(ls["still_shaky"], "Denominators still trip me up.")
        self.assertEqual(ls["next_title"], "Multiply fractions")
        self.assertEqual(snap2["our_notes"]["next_time"], "Next: multiply fractions.")
        self.assertTrue(snap2["our_notes"]["bookmarks"])
        self.assertIn("Fractions", saved["last_session"]["path"]["topic"])
        self.assertGreaterEqual(saved["last_session"]["path"]["total"], 3)

    def test_checkin_today_and_callbacks(self):
        out = self.checkin("fumes", 2)
        snap = out["companion"]
        self.assertTrue(snap["checkin"]["done"])
        self.assertEqual(snap["checkin"]["energy"], "fumes")
        self.assertEqual(snap["checkin"]["minutes"], 2)
        with self.assertRaises(ValueError):
            self.checkin("tired", 10)
        with self.assertRaises(ValueError):
            self.checkin("steady", 999)

    def test_self_assessment_marks_not_yet_and_creates_callback(self):
        out = companion.handle_action({
            "action": "self_assess", "session_id": SID, "message_id": "101",
            "topic": "Fractions", "title": "Compare fractions", "status": "not_yet",
        })
        snap = out["companion"]
        self.assertTrue(any(a["status"] == "not_yet" for a in snap["our_notes"]["self_assessments"]))
        self.assertIsNotNone(snap["callback"])
        self.assertEqual(snap["callback"]["kind"], "callback")
        state = self._get_state(SID)
        self.assertEqual(state["self_assessment"]["status"], "not_yet")
        self.assertEqual(state["self_assessment"]["message_id"], "101")
        with self.assertRaises(ValueError):
            companion.handle_action({"action": "self_assess", "status": "mastered"})

    def test_callback_dismiss_and_snooze_clear_nudge(self):
        self.summary = {"due_now": 2, "due_reviews": 2, "total_items": 2}
        snap = companion.build_snapshot()
        self.assertEqual(snap["callback"]["kind"], "review")
        companion.handle_action({"action": "nudge_seen", "key": "review"})
        self.assertIsNone(companion.build_snapshot()["callback"])
        companion.handle_action({"action": "event", "kind": "nudge_dismissed", "ref": "review"})
        self.assertIsNone(companion.build_snapshot()["callback"])

        self.prefs["companion"]["muted_days"] = []
        companion.handle_action({
            "action": "callback", "id": "cb-warm", "topic": "Fractions",
            "title": "Compare fractions", "prompt": "Quiz me on comparing fractions.",
        })
        snap2 = companion.build_snapshot()
        self.assertEqual(snap2["callback"]["id"], "cb-warm")
        companion.handle_action({"action": "callback_action", "id": "cb-warm", "op": "done"})
        self.assertIsNone(companion.build_snapshot()["callback"])

    def test_park_and_forget_and_remember(self):
        companion.handle_action({"action": "park", "id": "p1", "question": "Why common denominators?", "session_id": SID})
        snap = companion.build_snapshot()
        self.assertEqual(snap["our_notes"]["parked"][0]["question"], "Why common denominators?")
        companion.handle_action({"action": "park_action", "id": "p1", "op": "done"})
        self.assertEqual(companion.build_snapshot()["our_notes"]["parked"], [])

        self.prefs = {
            "proofs": [{"id": "pr1", "topic": "Fractions", "quote": "A fraction is a share of a whole.", "date": "2026-01-02"}],
            "phrases": ["common denominator"],
            "misconceptions": [{"id": "mc1", "wrong": "Add tops and bottoms", "right": "Find a common denominator"}],
        }
        self.prefs = chat_learning.normalize_prefs(self.prefs)
        companion.handle_action({"action": "forget", "kind": "proof", "id": "pr1"})
        self.assertEqual(chat_learning.load_prefs()["proofs"], [])
        out = companion.handle_action({"action": "remember", "text": "Class 10, exam in March"})
        self.assertTrue(any(m["text"].startswith("Class 10") for m in out["companion"]["our_notes"]["memories"]))

    def test_build_closing_truthful_and_proof_rules(self):
        lesson = {
            "objective": "Compare fractions with unlike denominators",
            "key_points": ["Make denominators match", "Compare numerators"],
            "misconception": {"wrong": "Bigger denominator means bigger fraction"},
        }
        closing = companion.build_closing(lesson, {}, PATH, message_id=101)
        self.assertEqual(closing["title"], "Take this with you")
        self.assertIn("We worked through", closing["line"])
        self.assertNotIn("you now know", closing["line"].lower())
        self.assertEqual(closing["know"][0], "Make denominators match")
        self.assertTrue(closing["shaky"][0].startswith("Watch out:"))
        self.assertEqual(closing["next"]["action"], "path-next")

        # A teach-back from another message never becomes the closing quote for this reply.
        state = {"teachbacks": [{"message_id": 99, "score": 90, "text": "Older explanation", "at": "2026-01-01"}]}
        stale = companion.build_closing(lesson, state, PATH, message_id=101)
        self.assertFalse(stale["proved"])
        state["teachbacks"].append({"message_id": 101, "score": 88, "text": "Fractions compare by matching denominators.", "at": "2026-01-02"})
        proved = companion.build_closing(lesson, state, PATH, message_id=101)
        self.assertTrue(proved["proved"])
        self.assertEqual(proved["title"], "In your words")
        self.assertEqual(proved["quote"], "Fractions compare by matching denominators.")
        explicit = companion.build_closing(lesson, {}, PATH, proof={"quote": "My own sentence.", "date": "2026-02-03"})
        self.assertEqual(explicit["quote"], "My own sentence.")
        self.assertEqual(explicit["date"], "2026-02-03")

    def test_build_handoff_priority(self):
        lesson = {"objective": "Fractions", "cloze": {"before": "Ice ", "answer": "x"}}
        h = companion.build_handoff(lesson, {}, PATH)
        self.assertEqual(h["primary"]["action"], "focus-check")
        self.assertEqual(h["secondary"]["action"], "path-next")

        no_check = {"objective": "Fractions"}
        h2 = companion.build_handoff(no_check, {}, PATH)
        self.assertEqual(h2["primary"]["action"], "path-next")
        self.assertIn("Multiply fractions", h2["primary"]["label"])
        h3 = companion.build_handoff(no_check, {}, None)
        self.assertEqual(h3["primary"]["action"], "example")

    def test_path_pointer_counts_match_summary_and_actions(self):
        ptr = companion._path_pointer(PATH, session_id=SID)
        self.assertEqual(ptr["total"], 3)
        self.assertEqual(ptr["solid"], 1)
        self.assertEqual(ptr["learning"], 1)
        self.assertEqual(ptr["up_next"], 1)
        self.assertEqual(ptr["next_title"], "Multiply fractions")

        updated = companion.handle_action({"action": "park", "question": "Q", "id": "p2"})
        self.assertTrue(updated["ok"])
        snap = companion.handle_action({"action": "checkin", "energy": "sharp", "minutes": 25, "session_id": SID})
        self.assertTrue(snap["ok"])

    def test_feature_routes(self):
        h = FakeHandler("/api/companion")
        self.assertTrue(feature_companion.handle_get(h, "/api/companion"))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["ok"])

        h2 = FakeHandler("/api/companion/path?session_id=" + SID)
        self.assertTrue(feature_companion.handle_get(h2, "/api/companion/path"))
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]["learning_path"]["topic"], "Fractions")

        h3 = FakeHandler("/api/companion/path?session_id=bad")
        self.assertTrue(feature_companion.handle_get(h3, "/api/companion/path"))
        self.assertEqual(h3.sent[0], 400)

        h4 = FakeHandler("/api/companion")
        self.assertTrue(feature_companion.handle_post_json(
            h4, "/api/companion", {"action": "checkin", "energy": "steady", "minutes": 10, "session_id": SID}))
        self.assertEqual(h4.sent[0], 200)
        self.assertTrue(h4.sent[1]["companion"]["checkin"]["done"])

        with self.assertRaises(ValueError):
            companion.handle_action({"action": "nope"})
        with self.assertRaises(ValueError):
            companion.handle_action({"action": "checkin", "energy": "bogus"})


class CompanionFrontendTests(unittest.TestCase):
    def test_welcome_companion_card_is_not_rendered_on_tutor_home(self):
        src = (Path(__file__).resolve().parent / "web" / "features" / "companion.js").read_text(encoding="utf-8")
        self.assertNotIn("mountWelcome", src)
        self.assertNotIn("cp-welcome-card", src)
        self.assertNotIn("cpWelcomeCard", src)
        self.assertIn("function mountToday", src)
        self.assertIn("mountToday()", src)


if __name__ == "__main__":
    unittest.main()
