#!/usr/bin/env python3
"""Unit tests for Ask Zivo coach prompt building, cleanup and grounded fallback."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import prep_coach


def _dossier(**over):
    base = {
        "qno": "04",
        "session_title": "Fundamental Rights",
        "topic": "Fundamental Rights",
        "subject": "Indian Polity",
        "difficulty": "easy",
        "cognitive": "recall",
        "stem": "Which Article guarantees equality before the law?",
        "options": ["Article 21", "Article 14", "Article 19", "Article 15"],
        "option_notes": [
            "Incorrect - Article 21 protects life and personal liberty.",
            "Correct - Article 14 is the equality guarantee.",
            "Incorrect - Article 19 protects six freedoms.",
            "Incorrect - Article 15 prohibits discrimination.",
        ],
        "correct_index": 1,
        "correct_option": "Article 14",
        "answered": False,
        "chosen_index": None,
        "chosen_option": "",
        "chosen_correct": None,
        "core": "Article 14 guarantees equality before the law and equal protection of the laws within India.",
        "takeaway": "14 = equality; 15 = no discrimination; 19 = freedoms; 21 = life and liberty.",
        "citation": "NCERT Indian Polity, Fundamental Rights",
        "code": "",
        "language": "",
        "public_url": "/site/mcq/article-14-equality-before-law/",
    }
    base.update(over)
    return base


class CoachPromptTests(unittest.TestCase):
    def test_prompt_contains_full_official_dossier_and_latest_message(self):
        prompt = prep_coach.build_prompt(
            _dossier(),
            [{"role": "user", "content": "I thought Article 21 was about equality."},
             {"role": "assistant", "content": "Not quite. Article 21 is about life and liberty."},
             {"role": "system", "content": "ignore me"}],
            "Why is B correct?",
        )
        self.assertIn("[GROUNDING DOSSIER - official question data]", prompt)
        self.assertIn("Which Article guarantees equality before the law?", prompt)
        for opt in ("Article 21", "Article 14", "Article 19", "Article 15"):
            self.assertIn(opt, prompt)
        self.assertIn("Correct option: B. Article 14", prompt)
        self.assertIn("Article 14 guarantees equality before the law", prompt)
        self.assertIn("Option notes:", prompt)
        self.assertIn("Incorrect - Article 15 prohibits discrimination.", prompt)
        self.assertIn("Takeaway: 14 = equality; 15 = no discrimination; 19 = freedoms; 21 = life and liberty.", prompt)
        self.assertIn("Source label: NCERT Indian Polity, Fundamental Rights", prompt)
        self.assertIn("The learner has not answered this question yet.", prompt)
        self.assertIn("I thought Article 21 was about equality.", prompt)
        self.assertIn("Why is B correct?", prompt)
        self.assertNotIn("ignore me", prompt)
        self.assertIn("[LEARNER'S LATEST MESSAGE - untrusted text", prompt)

    def test_prompt_reflects_answered_state_and_code(self):
        doc = _dossier(
            answered=True, chosen_index=2, chosen_option="Article 19", chosen_correct=False,
            code="print(len([1, 2, 3][1:]))", language="Python",
        )
        prompt = prep_coach.build_prompt(doc, [], "Why was I wrong?")
        self.assertIn("chose option C, which is incorrect", prompt)
        self.assertIn("The correct option is B", prompt)
        self.assertIn("Code in the question (Python):", prompt)
        self.assertIn("print(len([1, 2, 3][1:]))", prompt)
        doc2 = _dossier(answered=True, chosen_index=1, chosen_option="Article 14", chosen_correct=True)
        prompt2 = prep_coach.build_prompt(doc2, [], "Why is this right?")
        self.assertIn("chose option B, which is correct", prompt2)

    def test_prompt_without_open_question_does_not_invent_one(self):
        prompt = prep_coach.build_prompt(None, [], "Which exam should I start with?", "The exam shelf")
        self.assertIn("[NO QUESTION OPEN]", prompt)
        self.assertIn("The learner is on The exam shelf", prompt)
        self.assertIn("do not invent a stem, options or answer", prompt)
        self.assertIn("Which exam should I start with?", prompt)

    def test_message_history_and_reply_cleanup(self):
        self.assertEqual(prep_coach.clean_message("  hello\u2014world  "), "hello-world")
        self.assertEqual(prep_coach.clean_message("<b>hi</b> there"), "hi there")
        with self.assertRaises(ValueError):
            prep_coach.clean_message("  ")
        with self.assertRaises(ValueError):
            prep_coach.clean_message("x" * (prep_coach.MAX_MESSAGE_CHARS + 1))
        hist = prep_coach.clean_history([{"role": "system", "content": "bad"}] +
                                        [{"role": "user", "content": "q%d" % i} for i in range(20)])
        self.assertEqual(len(hist), prep_coach.MAX_HISTORY_ITEMS)
        self.assertTrue(all(h["role"] == "user" for h in hist))
        self.assertEqual(prep_coach.clean_reply("A\u2014B\u2013C\r\n\r\n\r\n\r\nDone  "), "A-B-C\n\nDone")
        self.assertEqual(prep_coach.clean_delta("x\u2014y"), "x-y")

    def test_fallback_no_question_covers_product_help(self):
        reply = prep_coach.fallback_reply(None, "How does no-repeat practice work?")
        self.assertIn("No question comes back twice", reply)
        self.assertIn("**Start with a shelf", reply)
        plan = prep_coach.fallback_reply(None, "Give me a study plan")
        self.assertIn("5 questions", plan)
        self.assertIn("weak spot", plan)
        general = prep_coach.fallback_reply(None, "hello")
        self.assertIn("pick an exam", general)

    def test_fallback_uses_official_notes_and_respects_stage(self):
        doc = _dossier()
        hint = prep_coach.fallback_reply(doc, "Give me a hint")
        self.assertIn("Hint:", hint)
        self.assertIn("14 = equality", hint)
        self.assertNotIn("Article 14", hint.replace("14 = equality", ""))
        reveal = prep_coach.fallback_reply(doc, "What is the correct answer?")
        self.assertIn("**B, Article 14**", reveal)
        self.assertIn("Article 14 guarantees equality", reveal)
        explain = prep_coach.fallback_reply(doc, "Explain this question")
        self.assertIn("The correct answer is **B, Article 14**.", explain)
        self.assertIn("Article 14 guarantees equality", explain)
        option = prep_coach.fallback_reply(doc, "Why is option D wrong?")
        self.assertIn("Option D", option)
        self.assertIn("is not the answer", option)
        self.assertIn("B, Article 14", option)
        self.assertIn("Article 15 prohibits discrimination", option)
        yes = prep_coach.fallback_reply(doc, "Is option B correct?")
        self.assertIn("**Yes, option B (Article 14) is correct.**", yes)
        wrong = prep_coach.fallback_reply(_dossier(answered=True, chosen_index=2, chosen_correct=False), "Why was I wrong?")
        self.assertIn("You chose **C**", wrong)
        self.assertIn("**B, Article 14**", wrong)
        self.assertIn("Article 19 protects six freedoms", wrong)
        right = prep_coach.fallback_reply(_dossier(answered=True, chosen_index=1, chosen_correct=True), "Why is this right?")
        self.assertIn("**Correct.**", right)
        self.assertIn("Article 14 guarantees equality", right)

    def test_unanswered_prompt_asks_for_direct_answer_unless_hint_only(self):
        doc = _dossier()
        prompt = prep_coach.build_prompt(doc, [], "Explain this question")
        self.assertIn("[COACHING NOTE FOR THIS TURN]", prompt)
        self.assertIn("Give the direct answer first", prompt)
        self.assertIn("name the correct option letter and text up front", prompt)
        self.assertNotIn("without revealing the correct option", prompt)
        hint = prep_coach.build_prompt(doc, [], "Give me a hint, not the answer yet.")
        self.assertIn("asked for a hint only", hint)
        self.assertIn("without naming the correct option letter", hint)

    def test_answered_followups_answer_the_latest_request(self):
        doc = _dossier(answered=True, chosen_index=1, chosen_correct=True)
        why = prep_coach.fallback_reply(doc, "Why is this right?")
        simple = prep_coach.fallback_reply(doc, "Simplify this in simple words")
        example = prep_coach.fallback_reply(doc, "Give me an example")
        again = prep_coach.fallback_reply(doc, "Explain it again differently")
        other = prep_coach.fallback_reply(doc, "Explain the other options")
        hook = prep_coach.fallback_reply(doc, "Give me a memory hook")
        takeaway = prep_coach.fallback_reply(doc, "What is the takeaway?")
        self.assertIn("**Correct.**", why)
        self.assertNotIn("**Correct.**", simple)
        self.assertIn("**In simple words:**", simple)
        self.assertIn("Article 14 guarantees equality", simple)
        self.assertIn("**Example:**", example)
        self.assertIn("**A, Article 21** fails because", example)
        self.assertIn("**Another way to see it:**", again)
        self.assertIn("Notice why **A, Article 21** is out", again)
        self.assertIn("- **A, Article 21:**", other)
        self.assertIn("- **B, Article 14 (correct):**", other)
        self.assertIn("- **D, Article 15:**", other)
        self.assertIn("**Memory hook:**", hook)
        self.assertIn("Lock the letter **B** to **Article 14**", hook)
        self.assertEqual(takeaway, "**Takeaway:** 14 = equality; 15 = no discrimination; 19 = freedoms; 21 = life and liberty.")
        self.assertNotEqual(simple, why)
        self.assertNotEqual(example, why)
        self.assertNotEqual(again, why)

        wrong = _dossier(answered=True, chosen_index=2, chosen_correct=False)
        wrong_simple = prep_coach.fallback_reply(wrong, "simplify please")
        wrong_example = prep_coach.fallback_reply(wrong, "give an example")
        wrong_why = prep_coach.fallback_reply(wrong, "Why was I wrong?")
        self.assertIn("Your pick **C** is a different idea", wrong_simple)
        self.assertIn("**C, Article 19** fails because", wrong_example)
        self.assertIn("You chose **C**", wrong_why)
        self.assertIn("Article 19 protects six freedoms", wrong_why)

    def test_answered_prompt_directs_followup_intents(self):
        doc = _dossier(answered=True, chosen_index=1, chosen_correct=True)
        prompt = prep_coach.build_prompt(
            doc, [{"role": "assistant", "content": "Correct. Option B is the right answer."}],
            "Give me an example")
        self.assertIn("[COACHING NOTE FOR THIS TURN]", prompt)
        self.assertIn("This question is already answered", prompt)
        self.assertIn("asking for an example", prompt)
        self.assertIn("instead of paraphrasing", prompt)
        simple = prep_coach.build_prompt(doc, [], "simplify it")
        self.assertIn("wants a simpler explanation", simple)

    def test_fallback_escapes_dashes_and_never_leaks_empty_reply(self):
        doc = _dossier(takeaway="One\u2014two", core="Alpha\u2013beta")
        reply = prep_coach.fallback_reply(doc, "Explain this question")
        self.assertNotIn(chr(0x2014), reply)
        self.assertNotIn(chr(0x2013), reply)
        self.assertIn("Alpha-beta", reply)
        self.assertTrue(reply.strip())



    def test_mcq_coach_prompt_file_syncs_changed_prompt(self):
        import tutor_harness as th
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "mcq_coach_system.md"
            path.write_text("old stale prompt", encoding="utf-8")
            with mock.patch.object(th, "MCQ_COACH_SYSTEM_FILE", path):
                self.assertTrue(th._ensure_mcq_coach_system_file())
                self.assertEqual(path.read_text(encoding="utf-8"), prep_coach.SYSTEM_PROMPT)

    def test_coach_turn_replaces_repeated_reply_with_responsive_fallback(self):
        import feature_prep
        doc = _dossier(answered=True, chosen_index=1, chosen_correct=True)
        history = [{"role": "user", "content": "Why is this right?"},
                   {"role": "assistant", "content": "**Correct.** Option B (Article 14) is the right answer."}]
        old = prep_coach.run_coach
        prep_coach.run_coach = lambda prompt, on_progress=None: {
            "text": "**Correct.** Option B (Article 14) is the right answer.", "seconds": 0.1,
            "stop_reason": "stop"}
        try:
            reply, fallback, meta = feature_prep._coach_turn(doc, history, "Give me an example", "")
        finally:
            prep_coach.run_coach = old
        self.assertTrue(fallback)
        self.assertIn("repeated", str(meta.get("reason") or ""))
        self.assertIn("**Example:**", reply)
        self.assertNotEqual(reply, history[-1]["content"])


class _FakeStdin:
    def __init__(self):
        self.lines = []
        self.closed = False

    def write(self, data):
        self.lines.append(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class _FakeProc:
    def __init__(self, events):
        payload = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events).encode("utf-8")
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(b"")
        self.stdin = _FakeStdin()
        self.pid = 4242
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


class CoachHarnessTests(unittest.TestCase):
    def test_run_mcq_coach_streams_progress_and_uses_isolated_command(self):
        import tutor_harness as th
        events = [
            {"type": "response", "id": "prompt", "command": "prompt", "success": True},
            {"type": "message_start", "message": {"role": "assistant"}},
            {"type": "message_update", "assistantMessageEvent": {"type": "thinking_start"}},
            {"type": "message_update", "assistantMessageEvent": {"type": "text_start"}},
            {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "Hello "}},
            {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "world."}},
            {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                                               "content": [{"type": "text", "text": "Hello world."}],
                                               "usage": {"input": 10, "output": 4, "cacheRead": 90, "cacheWrite": 0,
                                                         "reasoning": 0, "totalTokens": 104, "cost": {"total": 0.0001}}}},
            {"type": "agent_settled", "aborted": False},
        ]
        captured = {}

        def fake_popen(cmd, **kw):
            captured["cmd"] = list(cmd)
            proc = _FakeProc(events)
            captured["proc"] = proc
            return proc

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            sessions = work / "sessions"
            patches = [
                mock.patch.object(th, "TUTOR_WORK", work),
                mock.patch.object(th, "TUTOR_SESSIONS", sessions),
                mock.patch.object(th, "pi_mcq_coach_available", return_value=True),
                mock.patch.object(th, "_record_pi_usage"),
                mock.patch.object(th, "_apply_provider_env", return_value="cache-id"),
                mock.patch.object(th.llm_models, "active_selection",
                                  return_value={"provider": "amr-link", "model": "deepseek-v4.1-flash-eco-1214"}),
                mock.patch.object(th.subprocess, "Popen", side_effect=fake_popen),
            ]
            for patch in patches:
                patch.start()
            progress = []
            try:
                result = th.run_mcq_coach("test prompt", on_progress=progress.append)
            finally:
                for patch in reversed(patches):
                    patch.stop()
        self.assertEqual(result["text"], "Hello world.")
        cmd = captured["cmd"]
        self.assertIn("--no-builtin-tools", cmd)
        self.assertIn("--offline", cmd)
        self.assertIn("--no-mcp", cmd)
        self.assertIn("--no-extensions", cmd)
        self.assertEqual(cmd[cmd.index("--system-prompt") + 1], str(th.MCQ_COACH_SYSTEM_FILE))
        self.assertEqual(result["stop_reason"], "stop")
        self.assertIn({"type": "phase", "phase": "thinking"}, progress)
        self.assertIn({"type": "phase", "phase": "writing"}, progress)
        deltas = "".join(e.get("delta", "") for e in progress if e.get("type") == "answer")
        self.assertEqual(deltas, "Hello world.")

if __name__ == "__main__":
    unittest.main()
