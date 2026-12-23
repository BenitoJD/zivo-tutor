#!/usr/bin/env python3
"""Progress report renderers (CSV, print HTML) and Today digest text helpers."""
import csv
import io
import unittest

import progress_report as pr

WINDOW = {
    "from": "2026-12-12", "to": "2026-12-18", "active_days": 3, "sessions": 2, "messages": 10,
    "learner_messages": 5, "assistant_messages": 5, "study_blocks": 2, "quizzes_served": 2,
    "quizzes_answered": 1, "quiz_correct": 1, "quiz_accuracy": 100.0, "review_attempts": 2,
    "review_quiz_attempts": 2, "review_quiz_correct": 1, "review_accuracy": 50.0,
    "flashcard_attempts": 1, "flashcard_recalls": 1, "spoken_turns": 2, "spoken_sec": 12.5,
    "avg_wpm": 140, "items_reviewed": 2, "items_mastered": 1,
    "daily": [{"date": "2026-12-17", "user_messages": 1, "assistant_messages": 1, "quiz_answered": 1, "review_attempts": 1, "spoken_sec": 0.0}],
}
REPORT = {
    "generated_at": "2026-12-18T10:00:00+00:00", "timezone": "Asia/Kolkata", "learner": {"name": "Asha"},
    "range": {"from": "2026-12-12", "to": "2026-12-18", "days": 7},
    "windows": {"7": WINDOW, "30": dict(WINDOW, from_="x"), "90": dict(WINDOW)},
    "mastery_now": {"total_items": 5, "new": 1, "learning": 2, "familiar": 1, "mastered": 1, "due_now": 2, "next_due_at": "2026-12-19T02:00:00+00:00"},
    "topics": [{"topic": "Cells", "total": 3, "quiz_attempts": 2, "quiz_correct": 1, "quiz_accuracy": 50.0,
                "flashcard_attempts": 1, "flashcard_recalls": 1, "mastered": 1, "due": 2}],
    "daily": WINDOW["daily"],
    "notes": ["Not enough quiz data yet in this range."],
}
DIGEST = {
    "date": "2026-12-18", "timezone": "Asia/Kolkata", "has_activity": True,
    "due": {"due_now": 2, "new": 1, "due_reviews": 2, "next_due_at": None},
    "today": {"sessions": [{"id": "s1"}], "learner_messages": 2, "assistant_messages": 2, "study_blocks": {"total": 2},
              "checks": {"answered": 1, "correct": 1, "wrong": 0, "accuracy": 100.0},
              "dictation": {"turns": 1, "spoken_sec": 18.0, "words": 40, "avg_wpm": 133, "best_wpm": 133}},
    "loose_ends": [{"kind": "unanswered_quiz", "session_title": "Cells", "prompt_preview": "Which organelle makes ATP?"}],
    "next_step": "Review 2 due items.",
}


class ProgressReportRenderTests(unittest.TestCase):
    def test_csv_contains_meta_windows_daily_and_notes(self):
        text = pr.report_csv(REPORT)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertTrue(rows)
        sections = {r["section"] for r in rows}
        self.assertTrue({"meta", "window", "mastery_now", "topic", "daily", "note"} <= sections)
        qa = [r for r in rows if r["section"] == "window" and r["key"] == "quiz_accuracy" and r["window"] == "7"]
        self.assertEqual(len(qa), 1)
        self.assertEqual(qa[0]["value"], "100")
        self.assertEqual(qa[0]["unit"], "%")
        self.assertEqual(rows[0]["section"], "meta")
        note = [r for r in rows if r["section"] == "note"][0]
        self.assertIn("Not enough quiz data", note["value"])
        self.assertTrue(text.startswith("section,key,label"))
        self.assertTrue(pr.report_csv({}).startswith("section,key,label"))

    def test_html_is_self_contained_and_escaped(self):
        rep = dict(REPORT, learner={"name": "<Asha & Co>"})
        html = pr.report_html(rep)
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("Zivo progress report", html)
        self.assertIn("2026-12-12", html)
        self.assertIn("&lt;Asha &amp; Co&gt;", html)
        self.assertNotIn("<Asha & Co>", html)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("http://", html)
        self.assertIn("Quiz accuracy", html)
        self.assertIn("Review accuracy", html)
        self.assertIn("Daily activity", html)
        self.assertIn("Cells", html)

    def test_digest_reminder_line_and_quiet(self):
        line = pr.digest_reminder_text(DIGEST, now="2026-12-18T08:00:00+00:00")
        self.assertIn("Today: 1 chat", line)
        self.assertIn("1 quick check right", line)
        self.assertIn("1 min spoken", line)
        self.assertIn("2 review items due.", line)
        self.assertEqual(pr.digest_reminder_text(dict(DIGEST, has_activity=False)), "")
        quiet = dict(DIGEST, today=dict(DIGEST["today"], sessions=[], checks={"answered": 0}, dictation={"spoken_sec": 0}))
        self.assertEqual(pr.digest_reminder_text(quiet), "")

    def test_digest_text_lists_next_step_and_loose_ends(self):
        text = pr.format_digest_text(DIGEST)
        self.assertIn("Zivo digest for 2026-12-18", text)
        self.assertIn("Due reviews: 2 now", text)
        self.assertIn("Next step: Review 2 due items.", text)
        self.assertIn("unanswered_quiz", text)
        self.assertIn("Which organelle makes ATP?", text)
        self.assertEqual(pr.format_digest_text(None), "")


if __name__ == "__main__":
    unittest.main()
