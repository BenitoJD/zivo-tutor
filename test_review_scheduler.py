#!/usr/bin/env python3
"""Unit tests for review_scheduler.py.  Run: python -m unittest -v test_review_scheduler"""

import unittest
from datetime import datetime, timedelta, timezone

from review_scheduler import (
    AGAIN_DELAY_MINUTES,
    GRADES,
    LEECH_THRESHOLD,
    MAX_EASE,
    MAX_INTERVAL_DAYS,
    MIN_EASE,
    apply_rescue,
    format_interval,
    is_due,
    is_leech,
    item_status,
    quiz_grade,
    schedule,
)

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
NEW = {}


def s(state, grade, now=NOW):
    return schedule(state, grade, now=now)


class ScheduleTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(GRADES, ("again", "hard", "good", "easy"))
        self.assertEqual(AGAIN_DELAY_MINUTES, 10)
        self.assertEqual(MIN_EASE, 1.3)
        self.assertEqual(MAX_EASE, 2.8)
        self.assertEqual(MAX_INTERVAL_DAYS, 3650)

    def test_first_good(self):
        out = s(NEW, "good")
        self.assertEqual(out, {
            "interval_days": 1.0, "ease": 2.5, "reps": 1, "lapses": 0, "streak": 1,
            "due_at": NOW + timedelta(days=1), "last_grade": "good",
            "last_reviewed_at": NOW,
        })

    def test_first_hard(self):
        out = s(NEW, "hard")
        self.assertEqual(out["interval_days"], 1.0)
        self.assertEqual(out["ease"], 2.35)
        self.assertEqual((out["reps"], out["lapses"], out["streak"]), (1, 0, 0))
        self.assertEqual(out["due_at"], NOW + timedelta(days=1))
        self.assertEqual(out["last_grade"], "hard")

    def test_first_easy(self):
        out = s(NEW, "easy")
        self.assertEqual(out["interval_days"], 3.0)
        self.assertEqual(out["ease"], 2.65)
        self.assertEqual((out["reps"], out["lapses"], out["streak"]), (1, 0, 1))
        self.assertEqual(out["due_at"], NOW + timedelta(days=3))

    def test_again_lapse_ease_floor_and_delay(self):
        state = {"interval_days": 8.0, "ease": 2.5, "reps": 3, "lapses": 0, "streak": 4}
        out = s(state, "again")
        self.assertEqual(out["interval_days"], 0.0)
        self.assertEqual(out["ease"], 2.3)
        self.assertEqual((out["reps"], out["lapses"], out["streak"]), (4, 1, 0))
        self.assertEqual(out["due_at"], NOW + timedelta(minutes=10))
        self.assertEqual(out["last_reviewed_at"], NOW)
        self.assertEqual(s(out, "again")["ease"], 2.1)
        self.assertEqual(s({"ease": 1.4}, "again")["ease"], 1.3)
        self.assertEqual(s({"ease": 1.3}, "again")["ease"], 1.3)
        self.assertEqual(s({"ease": 1.35}, "again")["ease"], 1.3)

    def test_good_sequence_growth(self):
        st = s(NEW, "good")
        days = [st["interval_days"]]
        for _ in range(3):
            st = s(st, "good")
            days.append(st["interval_days"])
        self.assertEqual(days, [1.0, 3.0, 8.0, 20.0])  # 3*2.5=7.5 -> 8; 8*2.5=20
        self.assertEqual(st["reps"], 4)
        self.assertEqual(st["streak"], 4)
        self.assertEqual(st["ease"], 2.5)
        self.assertEqual(st["due_at"], NOW + timedelta(days=20))

    def test_good_minimum_growth_and_fractional_interval(self):
        # ease floor 1.3 would give 4*1.3=5.2 -> 5, but prev + 1 = 5 wins here
        self.assertEqual(s({"interval_days": 4, "ease": 1.3, "reps": 2}, "good")["interval_days"], 5.0)
        # 5 * 1.3 = 6.5 -> 7 beats 6
        self.assertEqual(s({"interval_days": 5, "ease": 1.3, "reps": 2}, "good")["interval_days"], 7.0)
        # prev + 1 = 4.2 beats rounded 3.2 * 1.3 = 4.16 -> 4
        self.assertEqual(s({"interval_days": 3.2, "ease": 1.3, "reps": 2}, "good")["interval_days"], 4.2)
        # previous interval under 1 or zero reps uses the 1-day step
        self.assertEqual(s({"interval_days": 0.5, "reps": 5}, "good")["interval_days"], 1.0)
        self.assertEqual(s({"interval_days": 12, "reps": 0}, "good")["interval_days"], 1.0)
        # 1 <= prev < 3 -> 3 days
        self.assertEqual(s({"interval_days": 2.99, "reps": 1}, "good")["interval_days"], 3.0)

    def test_easy_growth_and_ease_cap(self):
        st = s({"interval_days": 8, "ease": 2.5, "reps": 2}, "easy")
        # 8 * 2.65 * 1.3 = 27.56 -> 28
        self.assertEqual(st["interval_days"], 28.0)
        self.assertEqual(st["ease"], 2.65)
        st2 = s(st, "easy")
        # 28 * 2.8 * 1.3 = 101.92 -> 102
        self.assertEqual(st2["ease"], 2.8)
        self.assertEqual(st2["interval_days"], 102.0)
        self.assertEqual(s(st2, "easy")["ease"], 2.8)  # capped
        self.assertEqual(s({"ease": 2.75}, "easy")["ease"], 2.8)
        self.assertEqual(s({"ease": 2.7}, "easy")["ease"], 2.8)
        self.assertEqual(s({"interval_days": 0.5, "ease": 2.5, "reps": 3}, "easy")["interval_days"], 3.0)
        self.assertEqual(s({"interval_days": 50, "ease": 2.5, "reps": 0}, "easy")["interval_days"], 3.0)

    def test_hard_interval_growth_and_ease_floor(self):
        st = s({"interval_days": 4, "ease": 2.5, "reps": 2, "streak": 3}, "hard")
        self.assertEqual(st["interval_days"], 5.0)  # 4 * 1.2 = 4.8 -> 5
        self.assertEqual(st["ease"], 2.35)
        self.assertEqual(st["streak"], 0)
        self.assertEqual(st["reps"], 3)
        self.assertEqual(st["due_at"], NOW + timedelta(days=5))
        self.assertEqual(s({"interval_days": 2.5, "ease": 2.0, "reps": 1}, "hard")["interval_days"], 3.0)
        self.assertEqual(s({"interval_days": 0.5, "reps": 2}, "hard")["interval_days"], 1.0)
        self.assertEqual(s({"interval_days": 10, "reps": 0}, "hard")["interval_days"], 1.0)
        self.assertEqual(s({"ease": 1.4}, "hard")["ease"], 1.3)
        self.assertEqual(s({"ease": 1.3}, "hard")["ease"], 1.3)
        self.assertEqual(s({"ease": 2.0}, "hard")["ease"], 1.85)

    def test_rounding_half_up(self):
        # hard: 3.75 * 1.2 = 4.5 -> 5 (banker's round would give 4)
        self.assertEqual(s({"interval_days": 3.75, "reps": 1}, "hard")["interval_days"], 5.0)
        # hard: 1.25 * 1.2 = 1.5 -> 2
        self.assertEqual(s({"interval_days": 1.25, "reps": 1}, "hard")["interval_days"], 2.0)
        # good: 3.4 * 2.5 = 8.5 -> 9 (banker's round would give 8)
        self.assertEqual(s({"interval_days": 3.4, "ease": 2.5, "reps": 1}, "good")["interval_days"], 9.0)
        # easy: ease 2.35 + 0.15 = 2.5; 2 * 2.5 * 1.3 = 6.5 -> 7 (banker's would give 6)
        self.assertEqual(s({"interval_days": 2, "ease": 2.35, "reps": 1}, "easy")["interval_days"], 7.0)
        # ease rounds half up to 2 decimals and is then used in the formula
        self.assertEqual(s({"ease": 2.555}, "good")["ease"], 2.56)
        self.assertEqual(s({"ease": 2.554}, "good")["ease"], 2.55)

    def test_interval_clamp(self):
        out = s({"interval_days": 3000, "ease": 2.8, "reps": 2}, "easy")
        self.assertEqual(out["interval_days"], 3650.0)
        self.assertEqual(out["due_at"], NOW + timedelta(days=3650))
        self.assertEqual(s({"interval_days": 5000, "ease": 1.3, "reps": 2}, "good")["interval_days"], 3650.0)
        self.assertLessEqual(s({"interval_days": 3650, "ease": 2.8, "reps": 2}, "easy")["interval_days"], 3650.0)

    def test_streak_and_reps(self):
        st = NEW
        expected = [
            ("good", 1, 1), ("good", 2, 2), ("easy", 3, 3),
            ("hard", 4, 0), ("good", 5, 1), ("again", 6, 0), ("easy", 7, 1),
        ]
        for grade, reps, streak in expected:
            st = s(st, grade)
            self.assertEqual(st["reps"], reps)
            self.assertEqual(st["streak"], streak)
        self.assertEqual(st["lapses"], 1)  # only the single 'again'
        self.assertEqual(s(NEW, "again")["lapses"], 1)
        self.assertEqual(s(NEW, "hard")["lapses"], 0)
        self.assertEqual(s({"lapses": 4}, "good")["lapses"], 4)

    def test_state_not_mutated_and_extra_keys_ignored(self):
        state = {"interval_days": 3, "ease": 2.5, "reps": 1, "lapses": 0, "streak": 1,
                 "due_at": NOW, "last_grade": "good", "last_reviewed_at": NOW}
        snapshot = dict(state)
        out = s(state, "good")
        self.assertEqual(state, snapshot)
        self.assertEqual(set(out), {
            "interval_days", "ease", "reps", "lapses", "streak",
            "due_at", "last_grade", "last_reviewed_at",
        })
        self.assertEqual(out["lapses"], 0)
        self.assertEqual(out["last_grade"], "good")

    def test_naive_and_aware_now(self):
        naive = datetime(2026, 1, 1, 12, 0, 0)
        out_naive = schedule({}, "good", now=naive)
        self.assertIs(out_naive["due_at"].tzinfo, timezone.utc)
        self.assertIs(out_naive["last_reviewed_at"].tzinfo, timezone.utc)
        self.assertEqual(out_naive["last_reviewed_at"], NOW)
        self.assertEqual(out_naive["due_at"], NOW + timedelta(days=1))

        plus530 = timezone(timedelta(hours=5, minutes=30))
        aware = datetime(2026, 1, 1, 17, 30, 0, tzinfo=plus530)
        out_aware = schedule({}, "good", now=aware)
        self.assertEqual(out_aware["last_reviewed_at"], NOW)
        self.assertEqual(out_aware["due_at"], NOW + timedelta(days=1))
        self.assertEqual(out_aware["last_reviewed_at"].utcoffset(), timedelta(0))

        out_again = schedule({}, "again", now=naive)
        self.assertEqual(out_again["due_at"], NOW + timedelta(minutes=10))
        self.assertEqual(out_again["last_reviewed_at"], NOW)

    def test_default_now_is_aware_utc(self):
        before = datetime.now(timezone.utc)
        out = schedule({}, "good")
        after = datetime.now(timezone.utc)
        self.assertIs(out["last_reviewed_at"].tzinfo, timezone.utc)
        self.assertIs(out["due_at"].tzinfo, timezone.utc)
        self.assertLessEqual(before, out["last_reviewed_at"])
        self.assertLessEqual(out["last_reviewed_at"], after)
        self.assertEqual(out["due_at"] - out["last_reviewed_at"], timedelta(days=1))

    def test_invalid_grade(self):
        for bad in ("Good", "bad", "", None, 1, "AGAIN"):
            with self.assertRaises(ValueError):
                schedule({}, bad, now=NOW)


    def test_exam_deadline_compression_caps_only_long_intervals(self):
        deadline = NOW + timedelta(days=10)
        long_state = {"interval_days": 20, "ease": 2.5, "reps": 5, "lapses": 0, "streak": 5}
        normal = schedule(long_state, "easy", now=NOW)
        self.assertGreater(normal["interval_days"], 30)
        compressed = schedule(long_state, "easy", now=NOW, deadline_at=deadline)
        self.assertLessEqual(compressed["interval_days"], 5.0)
        self.assertLessEqual(compressed["due_at"], deadline)
        self.assertEqual(compressed["reps"], normal["reps"])
        self.assertEqual(compressed["ease"], normal["ease"])
        # Short first-review intervals and Again are untouched by compression.
        first = schedule({}, "easy", now=NOW, deadline_at=deadline)
        self.assertEqual(first["interval_days"], 3.0)
        again = schedule(long_state, "again", now=NOW, deadline_at=deadline)
        self.assertEqual(again["interval_days"], 0.0)
        self.assertEqual(again["due_at"], NOW + timedelta(minutes=AGAIN_DELAY_MINUTES))


class StatusAndUtilityTests(unittest.TestCase):
    def test_item_status(self):
        self.assertEqual(item_status({}), "new")
        self.assertEqual(item_status(None), "new")
        self.assertEqual(item_status({"reps": 0, "interval_days": 30}), "new")
        self.assertEqual(item_status({"reps": 0, "last_reviewed_at": None, "interval_days": 21}), "new")
        self.assertEqual(item_status({"reps": 1}), "learning")
        self.assertEqual(item_status({"reps": 0, "last_reviewed_at": NOW}), "learning")
        self.assertEqual(item_status({"reps": 1, "interval_days": 6.99}), "learning")
        self.assertEqual(item_status({"reps": 1, "interval_days": 7}), "familiar")
        self.assertEqual(item_status({"reps": 2, "interval_days": 20.99}), "familiar")
        self.assertEqual(item_status({"reps": 3, "interval_days": 21}), "mastered")
        self.assertEqual(item_status({"reps": 1, "interval_days": 7, "last_reviewed_at": NOW}), "familiar")
        # works directly on scheduler output
        st = s(NEW, "again")
        self.assertEqual(item_status(st), "learning")
        st = s(NEW, "good")
        self.assertEqual(item_status(st), "learning")
        st = s(s(s(NEW, "good"), "good"), "good")  # 8 days
        self.assertEqual(item_status(st), "familiar")
        st = s(st, "good")  # 20 days
        self.assertEqual(st["interval_days"], 20.0)
        self.assertEqual(item_status(st), "familiar")
        st = s(st, "good")  # 50 days
        self.assertEqual(st["interval_days"], 50.0)
        self.assertEqual(item_status(st), "mastered")

    def test_is_due(self):
        self.assertTrue(is_due(None))
        self.assertTrue(is_due(None, now=NOW))
        self.assertTrue(is_due(NOW - timedelta(seconds=1), now=NOW))
        self.assertTrue(is_due(NOW, now=NOW))  # due exactly at now
        self.assertFalse(is_due(NOW + timedelta(seconds=1), now=NOW))
        # naive due_at is treated as UTC
        naive_due = datetime(2026, 1, 1, 12, 0, 0)
        self.assertTrue(is_due(naive_due, now=NOW))
        self.assertTrue(is_due(naive_due, now=NOW + timedelta(hours=1)))
        self.assertFalse(is_due(naive_due, now=NOW - timedelta(hours=1)))
        # naive now against aware due_at
        self.assertTrue(is_due(NOW, now=datetime(2026, 1, 1, 12, 0, 0)))
        self.assertFalse(is_due(NOW + timedelta(hours=1), now=datetime(2026, 1, 1, 12, 0, 0)))
        # aware non-UTC values are converted properly
        plus2 = timezone(timedelta(hours=2))
        self.assertTrue(is_due(NOW, now=datetime(2026, 1, 1, 14, 0, tzinfo=plus2)))
        self.assertFalse(is_due(NOW, now=datetime(2026, 1, 1, 13, 59, tzinfo=plus2)))
        self.assertTrue(is_due(datetime(2026, 1, 1, 14, 0, tzinfo=plus2), now=NOW))
        self.assertFalse(is_due(datetime(2026, 1, 1, 14, 1, tzinfo=plus2), now=NOW))
        # default now
        self.assertTrue(is_due(datetime.now(timezone.utc) - timedelta(minutes=1)))
        self.assertFalse(is_due(datetime.now(timezone.utc) + timedelta(hours=1)))

    def test_quiz_grade(self):
        for value in range(4):
            self.assertEqual(quiz_grade(value, value), "good")
        self.assertEqual(quiz_grade(0, 3), "again")
        self.assertEqual(quiz_grade(1, 2), "again")
        self.assertEqual(quiz_grade(3, 0), "again")
        for bad in (True, False, -1, 4, 1.0, "1", None, [1]):
            with self.assertRaises(ValueError):
                quiz_grade(bad, 1)
            with self.assertRaises(ValueError):
                quiz_grade(1, bad)

    def test_format_interval(self):
        self.assertEqual(format_interval(0), "10 min")
        self.assertEqual(format_interval(0.0), "10 min")
        self.assertEqual(format_interval(None), "10 min")
        self.assertEqual(format_interval(-1), "10 min")
        self.assertEqual(format_interval(1), "1 day")
        self.assertEqual(format_interval(1.0), "1 day")
        self.assertEqual(format_interval(3), "3 days")
        self.assertEqual(format_interval(3.0), "3 days")
        self.assertEqual(format_interval(7.5), "7.5 days")
        self.assertEqual(format_interval(3650), "3650 days")


class LeechRescueTests(unittest.TestCase):
    def test_constants_and_is_leech(self):
        self.assertEqual(LEECH_THRESHOLD, 4)
        self.assertFalse(is_leech(None))
        self.assertFalse(is_leech({}))
        self.assertFalse(is_leech({"lapses": 3}))
        self.assertTrue(is_leech({"lapses": 4}))
        self.assertTrue(is_leech({"leech": True}))
        # An explicit cleared flag wins over historical lapses.
        self.assertFalse(is_leech({"leech": False, "lapses": 4}))
        self.assertTrue(is_leech({"relearn_step": 2}))

    def test_fourth_lapse_sets_leech_and_relearn_step_one_due_now(self):
        state = {"interval_days": 8.0, "ease": 2.5, "reps": 3, "lapses": 3, "streak": 2}
        snap = dict(state)
        scheduled = schedule(state, "again", now=NOW)
        self.assertEqual(set(scheduled), {
            "interval_days", "ease", "reps", "lapses", "streak",
            "due_at", "last_grade", "last_reviewed_at",
        })
        rescued = apply_rescue(state, scheduled, "again", now=NOW)
        self.assertEqual(state, snap)
        self.assertTrue(rescued["leech"])
        self.assertEqual(rescued["relearn_step"], 1)
        self.assertEqual(rescued["lapses"], 4)
        self.assertEqual(rescued["due_at"], NOW)
        self.assertEqual(rescued["interval_days"], 0.0)
        self.assertEqual(rescued["last_grade"], "again")

    def test_lapse_below_threshold_is_unchanged(self):
        state = {"interval_days": 4.0, "ease": 2.5, "reps": 2, "lapses": 2, "streak": 1}
        scheduled = schedule(state, "again", now=NOW)
        rescued = apply_rescue(state, scheduled, "again", now=NOW)
        self.assertFalse(rescued["leech"])
        self.assertEqual(rescued["relearn_step"], 0)
        self.assertEqual(rescued["due_at"], NOW + timedelta(minutes=AGAIN_DELAY_MINUTES))
        self.assertEqual(rescued["lapses"], 3)

    def test_step1_pass_moves_to_step2_due_in_ten_minutes(self):
        state = {"reps": 4, "lapses": 4, "ease": 2.3, "interval_days": 0.0,
                 "leech": True, "relearn_step": 1}
        scheduled = schedule(state, "good", now=NOW)
        rescued = apply_rescue(state, scheduled, "good", now=NOW)
        self.assertTrue(rescued["leech"])
        self.assertEqual(rescued["relearn_step"], 2)
        self.assertEqual(rescued["due_at"], NOW + timedelta(minutes=10))
        self.assertEqual(rescued["interval_days"], 0.0)
        self.assertEqual(rescued["last_grade"], "good")

    def test_step2_pass_clears_leech_and_returns_to_one_day(self):
        state = {"reps": 5, "lapses": 4, "ease": 2.3, "interval_days": 0.0,
                 "leech": True, "relearn_step": 2}
        for grade in ("good", "easy"):
            scheduled = schedule(state, grade, now=NOW)
            rescued = apply_rescue(state, scheduled, grade, now=NOW)
            self.assertFalse(rescued["leech"])
            self.assertEqual(rescued["relearn_step"], 0)
            self.assertEqual(rescued["due_at"], NOW + timedelta(days=1))
            self.assertEqual(rescued["interval_days"], 1.0)
            self.assertEqual(rescued["last_grade"], grade)

    def test_relearn_hard_or_again_stays_step1_due_now(self):
        for step in (1, 2):
            state = {"reps": 5, "lapses": 4, "ease": 2.0, "interval_days": 0.0,
                     "leech": True, "relearn_step": step}
            for grade in ("hard", "again"):
                scheduled = schedule(state, grade, now=NOW)
                rescued = apply_rescue(state, scheduled, grade, now=NOW)
                self.assertTrue(rescued["leech"])
                self.assertEqual(rescued["relearn_step"], 1)
                self.assertEqual(rescued["due_at"], NOW)
                self.assertEqual(rescued["interval_days"], 0.0)

    def test_apply_rescue_rejects_unknown_grade(self):
        with self.assertRaises(ValueError):
            apply_rescue({}, schedule({}, "good", now=NOW), "great", now=NOW)


if __name__ == "__main__":
    unittest.main()
