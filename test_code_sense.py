#!/usr/bin/env python3
"""Tests for Code Sense: curated option deck, grading, progress, session builder, API and MCP."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import unittest
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import chat_learning
import feature_learning_chat
import proof_service
import sharing
import tenant
import verification_core
import zivo_mcp
from verification_core import drill


class _FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = (code, body, ctype, extra_headers or {})


def _card_by_language(cards, lang, verdict=None):
    for c in cards:
        if (c.get("source_context") or {}).get("language") != lang:
            continue
        if verdict and c.get("verdict") != verdict:
            continue
        return copy.deepcopy(c)
    raise AssertionError("missing card %s %s" % (lang, verdict))


class CodeSenseDeckTests(unittest.TestCase):
    def test_deck_validation_passes(self):
        self.assertEqual(drill.validate_deck(), [])
        self.assertGreaterEqual(len(drill.load_cards()), 30)

    def test_deck_balance_and_coverage(self):
        cards = drill.load_cards()
        langs = {}
        levels = {}
        types = {}
        positions = {}
        sound = 0
        for card in cards:
            langs[card["source_context"]["language"]] = langs.get(card["source_context"]["language"], 0) + 1
            levels[card["difficulty"]] = levels.get(card["difficulty"], 0) + 1
            types[card["question_type"]] = types.get(card["question_type"], 0) + 1
            positions[card["answer"]] = positions.get(card["answer"], 0) + 1
            if card["verdict"] == "sound":
                sound += 1
        self.assertGreaterEqual(langs.get("Python", 0), 6)
        self.assertGreaterEqual(langs.get("JavaScript", 0), 6)
        self.assertGreaterEqual(langs.get("SQL", 0), 6)
        for level in ("intro", "core", "stretch"):
            self.assertGreaterEqual(levels.get(level, 0), 4)
        for qtype in ("verdict", "root_cause", "failing_input", "minimal_fix", "bug_or_nit"):
            self.assertGreaterEqual(types.get(qtype, 0), 3)
        self.assertTrue(0.35 <= sound / len(cards) <= 0.5)
        for pos in ("A", "B", "C", "D"):
            self.assertGreaterEqual(positions.get(pos, 0), 6)

    def test_every_option_has_a_rationale_and_no_longest_correct_cue(self):
        for card in drill.load_cards():
            opts = card["options"]
            self.assertEqual([o["id"] for o in opts], ["A", "B", "C", "D"], card["title"])
            self.assertIn(card["answer"], [o["id"] for o in opts])
            for opt in opts:
                self.assertTrue(opt["why"], (card["title"], opt["id"]))
                self.assertGreaterEqual(len(opt["why"]), 12)
            correct = next(o for o in opts if o["id"] == card["answer"])
            wrongs = [o for o in opts if o["id"] != card["answer"]]
            avg_wrong = sum(len(o["text"]) for o in wrongs) / 3.0
            self.assertLessEqual(len(correct["text"]), 1.45 * max(1.0, avg_wrong), card["title"])
            raw = json.dumps(card)
            for bad in (chr(0x2014), chr(0x2013), "find the bug", "spot the bug"):
                self.assertNotIn(bad, raw.lower())

    def test_public_projection_withholds_answer_why_explanation_and_checks(self):
        for card in drill.load_cards():
            pub = verification_core.project_card(card, None)
            self.assertNotIn("answer", pub)
            self.assertNotIn("explanation", pub)
            self.assertNotIn("verdict", pub)
            self.assertNotIn("checks", pub)
            self.assertNotIn("repair_canonical", pub)
            self.assertEqual(pub["question_type"], card["question_type"])
            for opt in pub["options"]:
                self.assertEqual(sorted(opt.keys()), sorted(["id", "text"] + (["mono"] if opt.get("mono") else [])))
            self.assertIn("code", pub)
            self.assertIn("question", pub)
            self.assertIn("fp", pub)
            self.assertFalse(pub["check_meta"].get("source") != "curated")


class CodeSenseGradingTests(unittest.TestCase):
    def setUp(self):
        self.cards = drill.load_cards()
        self.buggy = _card_by_language(self.cards, "Python", "flawed")
        self.sound = _card_by_language(self.cards, "Python", "sound")

    def _wrong(self, card):
        return next(o["id"] for o in card["options"] if o["id"] != card["answer"])

    def test_correct_option_solves_and_unlocks_full_card(self):
        state = verification_core.evaluate_card(
            self.buggy, action="check", option_choice=self.buggy["answer"], confidence="sure",
        )
        self.assertEqual((state["status"], state["stage"], state["first_try"], state["option_correct"]), ("solved", "done", True, True))
        pub = verification_core.project_card(self.buggy, state)
        self.assertEqual(pub["answer"], self.buggy["answer"])
        self.assertEqual(pub["verdict"], "flawed")
        self.assertTrue(pub["explanation"])
        self.assertTrue(pub["checks"])
        self.assertTrue(any(o.get("why") for o in pub["options"]))
        self.assertTrue(any(o.get("correct") for o in pub["options"]))

    def test_wrong_option_returns_only_targeted_feedback_then_allows_retry(self):
        wrong = self._wrong(self.buggy)
        wrong_why = next(o["why"] for o in self.buggy["options"] if o["id"] == wrong)
        state = verification_core.evaluate_card(self.buggy, action="check", option_choice=wrong, confidence="mostly")
        self.assertEqual((state["status"], state["stage"], state["option_correct"], state["attempts"]), ("wrong", "judge", False, 1))
        self.assertEqual(state["reason"], "wrong_option")
        self.assertEqual(state["confidence"], "unsure")
        self.assertEqual(state["option_choices"], [wrong])
        pub = verification_core.project_card(self.buggy, state)
        self.assertEqual(pub["feedback"], {"choice": wrong, "why": wrong_why})
        self.assertNotIn("answer", pub)
        self.assertNotIn("verdict", pub)
        self.assertNotIn("explanation", pub)
        self.assertEqual(pub["attempted"], [wrong])
        for opt in pub["options"]:
            self.assertNotIn("why", opt)
            self.assertNotIn("correct", opt)
        # Retry with the right option solves, but is not a first-try solve.
        solved = verification_core.evaluate_card(self.buggy, prev_state=state, action="check", option_choice=self.buggy["answer"])
        self.assertEqual((solved["status"], solved["stage"], solved["first_try"], solved["attempts"]), ("solved", "done", False, 2))
        self.assertEqual(solved["option_choices"], [wrong, self.buggy["answer"]])

    def test_sound_card_wrong_option_uses_neutral_reason(self):
        wrong = self._wrong(self.sound)
        state = verification_core.evaluate_card(self.sound, action="check", option_choice=wrong)
        # The wire response must not reveal that this card is a sound card.
        self.assertEqual((state["status"], state["reason"], state["stage"]), ("wrong", "wrong_option", "judge"))
        pub = verification_core.project_card(self.sound, state)
        self.assertNotIn("verdict", pub)
        self.assertIn("feedback", pub)
        solved = verification_core.evaluate_card(self.sound, prev_state=state, action="check", option_choice=self.sound["answer"])
        self.assertEqual((solved["status"], solved["first_try"]), ("solved", False))

    def test_invalid_or_missing_choice_and_repair_are_rejected(self):
        with self.assertRaises(ValueError):
            verification_core.evaluate_card(self.buggy, action="check", option_choice="")
        with self.assertRaises(ValueError):
            verification_core.evaluate_card(self.buggy, action="check", option_choice="Z")
        with self.assertRaises(ValueError):
            verification_core.evaluate_card(self.buggy, action="repair", repair_input="x = 1")
        state = verification_core.evaluate_card(self.buggy, action="check", option_choice=self._wrong(self.buggy))
        with self.assertRaises(ValueError):
            verification_core.evaluate_card(self.buggy, prev_state=state, action="check", option_choice=self.buggy["answer"].lower() + "x")

    def test_reveal_locks_and_unlocks(self):
        state = verification_core.evaluate_card(self.sound, action="reveal")
        self.assertEqual((state["status"], state["stage"], state["first_try"], state["attempts"]), ("revealed", "done", False, 0))
        pub = verification_core.project_card(self.sound, state)
        self.assertEqual(pub["answer"], self.sound["answer"])
        self.assertIn("explanation", pub)
        # Done states are immutable on later checks.
        again = verification_core.evaluate_card(self.sound, prev_state=state, action="check", option_choice=self.sound["answer"])
        self.assertEqual(again["status"], "revealed")

    def test_fingerprint_includes_options_and_answer(self):
        base = verification_core.grading.card_fingerprint(self.buggy)
        changed_text = copy.deepcopy(self.buggy)
        changed_text["options"][0]["text"] += " extra"
        self.assertNotEqual(base, verification_core.grading.card_fingerprint(changed_text))
        changed_answer = copy.deepcopy(self.buggy)
        wrong = self._wrong(self.buggy)
        changed_answer["answer"] = wrong
        self.assertNotEqual(base, verification_core.grading.card_fingerprint(changed_answer))
        # Rationale-only edits do not change the fingerprint.
        changed_why = copy.deepcopy(self.buggy)
        changed_why["options"][0]["why"] += " clarified"
        self.assertEqual(base, verification_core.grading.card_fingerprint(changed_why))

    def test_legacy_card_fingerprint_is_unchanged(self):
        legacy = {"domain": "code", "title": "T", "prompt": "P", "units": [{"id": 1, "text": "x"}]}
        expected = verification_core.grading.card_fingerprint(legacy)
        self.assertEqual(expected, verification_core.grading.card_fingerprint(copy.deepcopy(legacy)))
        self.assertEqual(len(expected), 24)

    def test_code_plugin_deterministic_verify_labels_options_curated(self):
        plugin = verification_core.get_plugin("code")
        res = plugin.deterministic_verify(self.buggy)
        self.assertIsNone(res.ok)
        self.assertEqual(res.method, "curated")
        self.assertIn("not executed", res.reason.lower())
        # Raw cards still use static syntax checks.
        raw = plugin.deterministic_verify({"language": "Python", "code": "def f(x):\n    return x"})
        self.assertIs(raw.ok, True)


class CodeSenseProgressTests(unittest.TestCase):
    def setUp(self):
        self.cards = drill.load_cards()
        # cards[0] is a sound card; use a flawed card as "first" so the two
        # progress histories in the tests below never collide.
        self.first = next(c for c in self.cards if c["verdict"] == "flawed")
        self.second = next(c for c in self.cards if c["fp"] not in (self.first["fp"], self.cards[0]["fp"]))

    def _solve(self, card, attempts=1, confidence="sure"):
        state = None
        wrong_opts = [o["id"] for o in card["options"] if o["id"] != card["answer"]]
        for _ in range(max(0, attempts - 1)):
            state = verification_core.evaluate_card(card, prev_state=state, action="check", option_choice=wrong_opts[0])
        return verification_core.evaluate_card(card, prev_state=state, action="check", option_choice=card["answer"], confidence=confidence)

    def test_normalize_progress_roundtrip_and_bounds(self):
        raw = {
            "items": {
                self.first["fp"]: {
                    "language": "Python", "difficulty": "core", "question_type": "verdict",
                    "family": "boundary", "verdict": "flawed", "first_try": True,
                    "solved": True, "revealed": False, "attempts": 1,
                    "confidence": "sure", "last_at": "2026-12-30T10:00:00Z",
                },
                "bogus-key": {"first_try": True},
            },
            "reported": [self.second["fp"], self.second["fp"], "bad"],
            "updated_at": "2026-12-30T10:00:00Z",
        }
        norm = drill.normalize_progress(raw)
        self.assertEqual(list(norm["items"].keys()), [self.first["fp"]])
        self.assertEqual(norm["reported"], [self.second["fp"]])
        self.assertEqual(drill.normalize_progress(norm), norm)
        prefs = chat_learning.normalize_prefs({"verify_drill": norm})
        self.assertEqual(prefs["verify_drill"], norm)
        self.assertEqual(chat_learning.normalize_prefs(prefs), prefs)

    def test_record_attempt_first_try_false_alarm_reveal_and_report(self):
        sound = next(c for c in self.cards if c["verdict"] == "sound" and c["fp"] != self.first["fp"])
        prog = drill.empty_progress()
        wp = self._solve(self.first, attempts=1, confidence="sure")
        prog = drill.record_attempt(prog, self.first, wp, confidence="sure")
        item = prog["items"][self.first["fp"]]
        self.assertTrue(item["first_try"] and item["solved"] and not item["revealed"])
        self.assertEqual(item["confidence"], "sure")
        # A later first-try solve in a new session does not erase an earlier miss.
        wrong_id = next(o["id"] for o in sound["options"] if o["id"] != sound["answer"])
        st_wrong = verification_core.evaluate_card(sound, action="check", option_choice=wrong_id, confidence="guess")
        self.assertEqual(st_wrong["reason"], "wrong_option")
        prog = drill.record_attempt(prog, sound, st_wrong, confidence="guess")
        # Pending wrong attempts are invisible in public progress: no verdict,
        # family, false-alarm or attempt-state leak before the card is completed.
        pending_pub = drill.public_progress(prog)
        self.assertNotIn(sound["fp"], pending_pub["items"])
        self.assertNotIn("states", pending_pub)
        self.assertEqual(pending_pub["counts"]["checked"], 1)
        self.assertEqual(pending_pub["counts"]["false_alarms"], 0)
        self.assertNotIn("sound", json.dumps(pending_pub["items"]))
        self.assertNotIn("null_type", json.dumps(pending_pub["items"]))
        st_done = verification_core.evaluate_card(sound, prev_state=st_wrong, action="check", option_choice=sound["answer"])
        prog = drill.record_attempt(prog, sound, st_done, confidence="guess")
        sound_item = prog["items"][sound["fp"]]
        self.assertFalse(sound_item["first_try"])
        self.assertTrue(sound_item["solved"])
        self.assertEqual(sound_item["confidence"], "guess")
        again = drill.record_attempt(prog, sound, verification_core.evaluate_card(sound, action="check", option_choice=sound["answer"]), confidence="sure")
        self.assertFalse(again["items"][sound["fp"]]["first_try"])
        # Reveal and report.
        revealed = drill.record_attempt(prog, self.second, {"status": "revealed", "attempts": 0}, action="reveal")
        self.assertTrue(revealed["items"][self.second["fp"]]["revealed"])
        self.assertFalse(revealed["items"][self.second["fp"]]["first_try"])
        reported = drill.record_attempt(revealed, self.second, {}, action="report")
        self.assertIn(self.second["fp"], reported["reported"])
        # Public aggregate.
        pub = drill.public_progress(prog)
        self.assertEqual(pub["counts"]["checked"], 2)
        self.assertEqual(pub["counts"]["solved"], 2)
        self.assertEqual(pub["counts"]["first_try"], 1)
        self.assertEqual(pub["counts"]["false_alarms"], 1)
        self.assertEqual(pub["confidence"]["sure"]["seen"], 1)
        self.assertEqual(pub["confidence"]["guess"]["seen"], 1)
        self.assertEqual(pub["families"]["none"]["false_alarms"], 1)

    def test_progress_is_bounded(self):
        prog = drill.empty_progress()
        for i in range(drill.MAX_OPTION_CARDS + 15):
            fp = ("%024x" % (i + 1))
            prog["items"][fp] = {
                "language": "Python", "difficulty": "core", "question_type": "verdict",
                "family": "boundary", "verdict": "flawed", "first_try": True,
                "solved": True, "revealed": False, "attempts": 1,
                "confidence": "sure", "last_at": "2026-12-30T10:%02d:%02dZ" % (i // 60, i % 60),
            }
        prog["reported"] = ["%024x" % (i + 1) for i in range(drill.MAX_REPORTED + 10)]
        norm = drill.normalize_progress(prog)
        self.assertEqual(len(norm["items"]), drill.MAX_OPTION_CARDS)
        self.assertEqual(len(norm["reported"]), drill.MAX_REPORTED)


class CodeSenseSessionTests(unittest.TestCase):
    def setUp(self):
        self.cards = drill.load_cards()

    def test_sound_bounds(self):
        self.assertEqual(drill.sound_bounds(5), (2, 2))
        self.assertEqual(drill.sound_bounds(6), (3, 3))
        self.assertEqual(drill.sound_bounds(4), (2, 2))
        self.assertEqual(drill.sound_bounds(3), (1, 1))
        self.assertEqual(drill.sound_bounds(1), (0, 1))

    def test_five_card_sessions_are_balanced_and_varied(self):
        for seed in range(80):
            picked = drill.build_session(self.cards, seed=seed)
            self.assertEqual(len(picked), 5)
            self.assertEqual(len({c["fp"] for c in picked}), 5)
            verdicts = ["sound" if c["verdict"] == "sound" else "buggy" for c in picked]
            self.assertEqual(verdicts.count("sound"), 2, (seed, verdicts))
            self.assertFalse(any(verdicts[i] == verdicts[i + 1] == verdicts[i + 2] for i in range(3)), verdicts)
            types = [c["question_type"] for c in picked]
            self.assertGreaterEqual(types.count("minimal_fix"), 1, (seed, types))
            self.assertLessEqual(max(types.count(t) for t in set(types)), 2, (seed, types))
            self.assertGreaterEqual(len(set(c["source_context"]["language"] for c in picked)), 2, seed)

    def test_language_and_level_filters(self):
        for lang in ("Python", "JavaScript", "SQL"):
            picked = drill.build_session(self.cards, count=5, language=lang, seed=7)
            self.assertEqual(len(picked), 5)
            self.assertTrue(all(c["source_context"]["language"] == lang for c in picked))
            self.assertTrue(all(c["difficulty"] == "intro" for c in drill.build_session(self.cards, count=3, language=lang, level="intro", seed=2)))
        self.assertEqual(drill.canonical_language_filter("js"), "JavaScript")
        self.assertEqual(drill.canonical_language_filter("mix"), "")
        # Small pool returns what exists rather than duplicating cards.
        small = drill.build_session(self.cards, count=5, language="SQL", level="intro", seed=1)
        self.assertLessEqual(len(small), len({c["fp"] for c in small}))
        self.assertGreaterEqual(len(small), 1)

    def test_reported_cards_are_excluded_and_unseen_cards_preferred(self):
        progress = drill.empty_progress()
        progress["reported"] = [self.cards[0]["fp"]]
        # Mark every card as a seen first-try solve except cards we want to check.
        for c in self.cards:
            progress["items"][c["fp"]] = {
                "language": c["source_context"]["language"], "difficulty": c["difficulty"],
                "question_type": c["question_type"], "family": c["defect_family"],
                "verdict": c["verdict"], "first_try": True, "solved": True,
                "revealed": False, "attempts": 1, "confidence": "sure",
                "last_at": "2026-12-30T10:00:00Z",
            }
        for seed in range(10):
            picked = drill.build_session(self.cards, progress, seed=seed)
            self.assertNotIn(self.cards[0]["fp"], [c["fp"] for c in picked])
        # Make one unseen and one weak-family card and confirm they rise.
        weak = next(c for c in self.cards if c["defect_family"] == "security")
        progress["items"][weak["fp"]]["first_try"] = False
        fresh = next(c for c in self.cards if c["fp"] not in (weak["fp"], self.cards[0]["fp"]))
        progress["items"].pop(fresh["fp"], None)
        picked = drill.build_session(self.cards, progress, seed=3)
        fps = [c["fp"] for c in picked]
        self.assertIn(fresh["fp"], fps)
        self.assertIn(weak["fp"], fps)

    def test_session_does_not_mutate_cards_and_handles_bad_input(self):
        original = copy.deepcopy(self.cards)
        picked = drill.build_session(self.cards, count=99, seed=1)
        self.assertEqual(len(picked), 10)
        self.assertEqual(self.cards, original)
        self.assertFalse(any("_priority" in c for c in self.cards))
        self.assertEqual(drill.build_session(self.cards, count=0, seed=1)[0]["fp"] in [c["fp"] for c in self.cards], True)
        self.assertEqual(drill.build_session([], count=5), [])
        self.assertEqual(drill.build_session(self.cards, count=2, language="Ruby", seed=1), [])

    def test_all_reported_cards_returns_empty(self):
        progress = drill.empty_progress()
        progress["reported"] = [c["fp"] for c in self.cards]
        self.assertEqual(drill.build_session(self.cards, progress, seed=1), [])


class CodeSenseApiTests(unittest.TestCase):
    def setUp(self):
        self.cards = drill.load_cards()
        self.buggy = _card_by_language(self.cards, "Python", "flawed")
        self.sound = _card_by_language(self.cards, "Python", "sound")
        self.prefs = chat_learning.normalize_prefs(None)
        self.prefs_patch = mock.patch.object(feature_learning_chat, "_load_prefs", side_effect=self._load_prefs)
        self.mutate_patch = mock.patch.object(feature_learning_chat, "_mutate_prefs", side_effect=self._mutate_prefs)
        self.rate_patch = mock.patch.object(proof_service, "db_rate_allow", return_value=sharing.RateDecision(True, 0))
        self.tenant_patch = mock.patch.object(tenant, "current_schema", return_value="public")
        self.prefs_patch.start()
        self.mutate_patch.start()
        self.rate_patch.start()
        self.tenant_patch.start()

    def tearDown(self):
        self.prefs_patch.stop()
        self.mutate_patch.stop()
        self.rate_patch.stop()
        self.tenant_patch.stop()

    def _load_prefs(self):
        return copy.deepcopy(self.prefs)

    def _mutate_prefs(self, fn):
        self.prefs = fn(copy.deepcopy(self.prefs))
        return self.prefs

    def _get(self, path):
        h = _FakeHandler(path)
        handled = feature_learning_chat.handle_get(h, path.split("?")[0])
        self.assertTrue(handled)
        return h.sent

    def _post(self, data):
        h = _FakeHandler("/api/learning/verify_check")
        handled = feature_learning_chat.handle_post_json(h, "/api/learning/verify_check", data)
        self.assertTrue(handled)
        return h.sent

    def test_deck_drill_endpoint_is_spoiler_free_and_validates_filters(self):
        code, body, _, _ = self._get("/api/learning/verify_deck?domain=code&drill=1&count=5&lang=Python")
        self.assertEqual(code, 200)
        self.assertTrue(body["drill"])
        self.assertEqual(body["count"], 5)
        self.assertIn("progress", body)
        self.assertTrue(all(c["source_context"]["language"] == "Python" for c in body["cards"]))
        by_fp = {c["fp"]: c for c in drill.load_cards()}
        sound = sum(1 for c in body["cards"] if by_fp.get(c["fp"], {}).get("verdict") == "sound")
        self.assertEqual(sound, 2)
        self.assertEqual(body["progress"]["counts"]["checked"], 0)
        joined = json.dumps(body)
        self.assertNotIn('"answer"', joined)
        self.assertNotIn('"why"', joined)
        self.assertNotIn("explanation", joined.replace("explanation is", ""))
        self.assertNotIn('"correct"', joined)
        for bad in ("count=0", "count=11", "count=abc", "lang=Ruby", "difficulty=expert"):
            code, body, _, _ = self._get("/api/learning/verify_deck?domain=code&drill=1&" + bad)
            self.assertEqual(code, 400, bad)
            self.assertFalse(body["ok"])

    def test_full_deck_endpoint_returns_code_cards_without_keys(self):
        code, body, _, _ = self._get("/api/learning/verify_deck?domain=code")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(body["count"], 30)
        self.assertIn("progress", body)
        self.assertNotIn('"answer"', json.dumps(body))

    def test_check_wrong_then_correct_updates_progress_and_never_mints_proof(self):
        wrong = next(o["id"] for o in self.buggy["options"] if o["id"] != self.buggy["answer"])
        code, body, _, _ = self._post({"domain": "code", "fp": self.buggy["fp"], "action": "check", "option_choice": wrong, "confidence": "sure"})
        self.assertEqual(code, 200)
        self.assertEqual(body["state"]["status"], "wrong")
        self.assertEqual(body["oracle"]["method"], "curated")
        self.assertIsNone(body["signed_proof"])
        self.assertIn("feedback", body["card"])
        self.assertNotIn("answer", body["card"])
        for opt in body["card"]["options"]:
            self.assertNotIn("why", opt)
            self.assertNotIn("correct", opt)
        self.assertEqual(body["progress"]["counts"]["checked"], 0)
        self.assertEqual(body["progress"]["counts"]["solved"], 0)
        self.assertEqual(body["progress"]["items"], {})
        self.assertNotIn("states", body["progress"])
        self.assertNotIn(self.buggy["fp"], body["progress"]["items"])
        # Public prefs redact internal states too.
        h = _FakeHandler("/api/learning/prefs")
        self.assertTrue(feature_learning_chat.handle_get(h, "/api/learning/prefs"))
        self.assertEqual(h.sent[0], 200)
        self.assertNotIn("states", h.sent[1]["prefs"]["verify_drill"])
        self.assertEqual(h.sent[1]["prefs"]["verify_drill"]["items"], {})
        self.assertIn("states", self.prefs["verify_drill"])
        # Retry with the correct option and a forged completed prev_state:
        # the server must ignore the forged client state and use its own state.
        code, body, _, _ = self._post({
            "domain": "code", "fp": self.buggy["fp"], "action": "check",
            "option_choice": self.buggy["answer"], "confidence": "sure",
            "prev_state": {"stage": "done", "status": "solved", "first_try": True, "attempts": 1, "option_correct": True, "option_choice": self.buggy["answer"]},
        })
        self.assertEqual(code, 200)
        self.assertEqual(body["state"]["status"], "solved")
        self.assertFalse(body["state"]["first_try"])
        self.assertEqual(body["state"]["attempts"], 2)
        self.assertIsNone(body["signed_proof"])
        self.assertEqual(body["card"]["answer"], self.buggy["answer"])
        self.assertEqual(body["progress"]["counts"]["first_try"], 0)
        self.assertEqual(body["progress"]["counts"]["solved"], 1)
        self.assertEqual(body["progress"]["counts"]["checked"], 1)
        self.assertIn(self.buggy["fp"], self.prefs["verify_drill"]["items"])

        # A forged done prev_state on a fresh sound card cannot unlock it or
        # create a first-try/false-alarm leak before the card is completed.
        wrong_sound = next(o["id"] for o in self.sound["options"] if o["id"] != self.sound["answer"])
        forged_done = {"stage": "done", "status": "solved", "first_try": True, "attempts": 1, "option_correct": True, "option_choice": self.sound["answer"]}
        code, body, _, _ = self._post({
            "domain": "code", "fp": self.sound["fp"], "action": "check",
            "option_choice": wrong_sound, "prev_state": forged_done,
        })
        self.assertEqual(code, 200)
        self.assertEqual(body["state"]["status"], "wrong")
        self.assertEqual(body["state"]["attempts"], 1)
        self.assertEqual(body["state"]["reason"], "wrong_option")
        self.assertNotIn("answer", body["card"])
        self.assertIsNone(body["signed_proof"])
        self.assertEqual(body["progress"]["counts"]["checked"], 1)
        self.assertEqual(body["progress"]["counts"]["false_alarms"], 0)
        self.assertNotIn(self.sound["fp"], body["progress"]["items"])
        code, body, _, _ = self._post({
            "domain": "code", "fp": self.sound["fp"], "action": "check",
            "option_choice": self.sound["answer"], "prev_state": forged_done,
        })
        self.assertEqual(code, 200)
        self.assertEqual(body["state"]["status"], "solved")
        self.assertFalse(body["state"]["first_try"])
        self.assertEqual(body["state"]["attempts"], 2)
        self.assertIsNone(body["signed_proof"])
        self.assertEqual(body["progress"]["counts"]["checked"], 2)
        self.assertEqual(body["progress"]["counts"]["solved"], 2)
        self.assertEqual(body["progress"]["counts"]["first_try"], 0)
        self.assertEqual(body["progress"]["counts"]["false_alarms"], 1)

    def test_sound_cards_reveal_report_and_bad_inputs(self):
        result = self._post({"domain": "code", "fp": self.sound["fp"], "action": "reveal"})
        self.assertEqual(result[0], 200)
        self.assertEqual(result[1]["state"]["status"], "revealed")
        self.assertEqual(result[1]["card"]["answer"], self.sound["answer"])
        self.assertIsNone(result[1]["signed_proof"])
        self.assertEqual(result[1]["progress"]["counts"]["false_alarms"], 0)
        reported = self._post({"domain": "code", "fp": self.sound["fp"], "action": "report"})
        self.assertEqual(reported[0], 200)
        self.assertTrue(reported[1]["reported"])
        self.assertIn(self.sound["fp"], self.prefs["verify_drill"]["reported"])
        # Invalid inputs are 400, missing cards are 404.
        bad_choice = self._post({"domain": "code", "fp": self.sound["fp"], "action": "check", "option_choice": "Z"})
        self.assertEqual(bad_choice[0], 400)
        missing_choice = self._post({"domain": "code", "fp": self.sound["fp"], "action": "check"})
        self.assertEqual(missing_choice[0], 400)
        repair = self._post({"domain": "code", "fp": self.sound["fp"], "action": "repair", "repair_input": "x"})
        self.assertEqual(repair[0], 400)
        forged = self._post({"domain": "code", "card": {"title": "Forged", "options": self.sound["options"], "answer": "A", "prompt": "p", "code": "x"}})
        self.assertEqual(forged[0], 400)
        not_found = self._post({"domain": "code", "fp": "0" * 24, "action": "check", "option_choice": "A"})
        self.assertEqual(not_found[0], 404)

    def test_option_choice_is_rejected_for_non_option_cards(self):
        code, body, _, _ = self._post({"domain": "chart_data", "card_index": 0, "action": "check", "option_choice": "A"})
        self.assertEqual(code, 400)
        self.assertIn("option_choice", body["error"])

    def test_forged_completed_prev_state_is_rejected_for_non_option_cards(self):
        code, body, _, _ = self._post({
            "domain": "chart_data", "card_index": 0, "action": "check",
            "verdict_choice": "flawed", "marked_units": [3],
            "explanation": "A forged state should not be accepted.",
            "prev_state": {"stage": "done", "status": "solved", "attempts": 1},
        })
        self.assertEqual(code, 400)
        self.assertIn("prev_state", body["error"])


class CodeSenseMcpTests(unittest.TestCase):
    def test_mcp_verify_deck_drill_and_option_choice_params(self):
        captured = []

        async def fake_api(method, path, payload=None, **kwargs):
            captured.append((method, path, payload))
            return {"ok": True}

        with mock.patch.object(zivo_mcp, "_tool_api", side_effect=fake_api):
            asyncio.run(zivo_mcp.zivo_verify_deck(domain="code", drill=True, count=5, lang="Python"))
            asyncio.run(zivo_mcp.zivo_verify_check(
                domain="code", fp="a" * 24, action="check", option_choice="c", confidence="sure",
            ))
        self.assertTrue(captured[0][0] == "GET" and "drill=1" in captured[0][1] and "count=5" in captured[0][1] and "lang=Python" in captured[0][1])
        self.assertEqual(captured[1][0], "POST")
        self.assertEqual(captured[1][2]["option_choice"], "C")
        self.assertEqual(captured[1][2]["confidence"], "sure")
        self.assertEqual(captured[1][2]["domain"], "code")

    def test_mcp_verify_deck_rejects_bad_drill_params(self):
        async def fake_api(method, path, payload=None, **kwargs):
            return {"ok": True}
        with mock.patch.object(zivo_mcp, "_tool_api", side_effect=fake_api):
            with self.assertRaises(Exception):
                asyncio.run(zivo_mcp.zivo_verify_deck(domain="chart_data", drill=True))
            with self.assertRaises(Exception):
                asyncio.run(zivo_mcp.zivo_verify_deck(domain="code", drill=True, count=11))
            with self.assertRaises(Exception):
                asyncio.run(zivo_mcp.zivo_verify_deck(domain="code", drill=True, lang="Ruby"))
            with self.assertRaises(Exception):
                asyncio.run(zivo_mcp.zivo_verify_check(domain="code", option_choice="E"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
