#!/usr/bin/env python3
"""Pure unit tests for retention.py (no database)."""
import math
import unittest
from datetime import datetime, timedelta, timezone

import retention

NOW = datetime(2026, 1, 10, 15, 30, 0, tzinfo=timezone.utc)


class RetentionMathTests(unittest.TestCase):
    def test_probability_formula_and_floor(self):
        self.assertAlmostEqual(retention.retention_probability(0, 10), 1.0, places=6)
        self.assertAlmostEqual(retention.retention_probability(10, 10), 0.5, places=6)
        self.assertAlmostEqual(retention.retention_probability(5, 10), math.sqrt(0.5), places=6)
        # interval is clamped to at least 0.5 days and negative elapsed clamps to 0.
        self.assertAlmostEqual(retention.retention_probability(0.5, 0), 0.5, places=6)
        self.assertAlmostEqual(retention.retention_probability(-5, 10), 1.0, places=6)
        self.assertAlmostEqual(retention.retention_probability(2, 0.1), 0.0625, places=6)

    def test_estimate_retention_averages_reviewed_items_only(self):
        items = [
            {"last_reviewed_at": NOW - timedelta(days=10), "interval_days": 10},  # 0.5
            {"last_reviewed_at": NOW, "interval_days": 10},  # 1.0
            {"last_reviewed_at": NOW, "interval_days": 0},  # 1.0
            {"last_reviewed_at": None, "interval_days": 10},  # ignored
        ]
        out = retention.estimate_retention(items, now=NOW)
        expected = (0.5 + 1.0 + 1.0) / 3.0
        self.assertEqual(out["reviewed_items"], 3)
        self.assertAlmostEqual(out["estimated_retention"], round(expected, 4), places=4)
        self.assertAlmostEqual(out["estimated_retention_percent"], round(expected * 100, 1), places=1)
        empty = retention.estimate_retention([{"last_reviewed_at": None}], now=NOW)
        self.assertIsNone(empty["estimated_retention"])
        self.assertIsNone(empty["estimated_retention_percent"])
        self.assertEqual(empty["reviewed_items"], 0)


class ForecastBucketTests(unittest.TestCase):
    def test_day0_includes_overdue_and_today_and_no_other_merges(self):
        items = [
            {"due_at": NOW - timedelta(days=3), "leech": True},
            {"due_at": NOW - timedelta(hours=1), "reps": 1},
            {"due_at": datetime(2026, 1, 10, 23, 0, tzinfo=timezone.utc), "reps": 0},
            {"due_at": datetime(2026, 1, 11, 0, 0, tzinfo=timezone.utc), "reps": 0},
            {"due_at": datetime(2026, 1, 12, 12, 0, tzinfo=timezone.utc), "leech": True},
            {"due_at": datetime(2026, 1, 25, 12, 0, tzinfo=timezone.utc)},  # beyond 14 days
        ]
        buckets = retention.build_due_buckets(items, days=14, now=NOW)
        self.assertEqual(len(buckets), 14)
        self.assertEqual(buckets[0]["day"], 0)
        self.assertEqual(buckets[0]["date"], "2026-01-10")
        self.assertEqual(buckets[0]["due"], 3)
        self.assertEqual(buckets[0]["overdue"], 1)
        self.assertEqual(buckets[0]["leech"], 1)
        self.assertEqual(buckets[0]["new"], 2)
        self.assertEqual(buckets[1]["due"], 1)
        self.assertEqual(buckets[2]["due"], 1)
        self.assertEqual(buckets[2]["leech"], 1)
        self.assertEqual(sum(b["due"] for b in buckets), 5)
        self.assertEqual(buckets[13]["date"], "2026-01-23")

    def test_buckets_accept_iso_strings_and_naive_datetimes_as_utc(self):
        items = [
            {"due_at": "2026-01-10T20:00:00"},  # naive treated as UTC, still today
            {"due_at": "2026-01-12T05:00:00+05:30"},  # 2026-01-11T23:30Z -> day 1
        ]
        buckets = retention.build_due_buckets(items, days=7, now=NOW)
        self.assertEqual(buckets[0]["due"], 1)
        self.assertEqual(buckets[1]["due"], 1)

    def test_build_forecast_shape_and_estimated_flag(self):
        items = [
            {"due_at": NOW, "reps": 1, "lapses": 4, "leech": True, "relearn_step": 1,
             "last_reviewed_at": NOW - timedelta(days=5), "interval_days": 5},
            {"due_at": NOW + timedelta(days=3), "reps": 2, "leech": False, "relearn_step": 0,
             "last_reviewed_at": NOW, "interval_days": 5},
        ]
        fc = retention.build_forecast(items, days=7, now=NOW)
        self.assertTrue(fc["estimated"])
        self.assertEqual(fc["days"], 7)
        self.assertEqual(len(fc["buckets"]), 7)
        self.assertEqual(fc["total_due"], 2)
        self.assertEqual(fc["leech_due"], 1)
        self.assertEqual(fc["leech_total"], 1)
        self.assertEqual(fc["reviewed_items"], 2)
        self.assertAlmostEqual(fc["estimated_retention"], round((0.5 + 1.0) / 2.0, 4), places=4)
        self.assertIn("not changed", fc["note"])

    def test_invalid_days(self):
        for bad in (0, -1, 61, True, "7", None):
            with self.assertRaises(ValueError):
                retention.build_due_buckets([], days=bad, now=NOW)
        with self.assertRaises(ValueError):
            retention.build_forecast([], days=100, now=NOW)


if __name__ == "__main__":
    unittest.main()
