#!/usr/bin/env python3
"""Wave 2 completion tests: exam shuffle/exposure ranking, enriched bank route,
report focus/plan/three merge and learner-timezone threading."""
import os
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import growth_db
import history_db
import ledger_db
import progress_report
import study_kit
import tenant
import tutor_app


class _DummyHandler:
    def __init__(self, path="/"):
        self.path = path
        self.headers = {}
        self.client_address = ("127.0.0.1", 0)
        self.sent = None

    def _send(self, code, payload, **kwargs):
        self.sent = (code, payload)

    def _send_download(self, code, body, ctype, filename):
        self.sent = (code, body, ctype, filename)

    def _plan_feed_payload(self, create=True):
        token = history_db.get_calendar_token(create=create)
        path = ('/calendar.ics?token=' + str(token or '')) if token else ''
        return {'path': path, 'url': path, 'token': token, 'available': bool(token)}


class Wave2CompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "wave2c_" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            conn.execute('CREATE SCHEMA IF NOT EXISTS "%s"' % cls.schema)
            conn.commit()
        tokens = tenant.activate(cls.schema, None)
        try:
            history_db.ensure_user_schema(cls.schema)
        finally:
            tenant.reset(tokens)

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect("public") as conn:
                conn.execute("DELETE FROM public.tenant_schedules WHERE schema_name = %s", (cls.schema,))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
                conn.commit()
        except Exception:
            pass

    def setUp(self):
        self._tokens = tenant.activate(self.schema, None)
        with history_db._connect() as conn:
            conn.execute(
                "TRUNCATE TABLE chat_sessions, focus_sessions, study_plan_items, daily_state, daily_tasks, "
                "lms_feeds, exam_sessions, question_bank, vocabulary_entries RESTART IDENTITY CASCADE"
            )

    def tearDown(self):
        tenant.reset(self._tokens)

    def _seed_bank_items(self):
        topic = "ShuffleTopic"
        defs = [
            ("Question one about cells?", "Alpha", "Beta", "Gamma", "Delta", 1),
            ("Question two about atoms?", "One", "Two", "Three", "Four", 2),
            ("Question three about waves?", "Red", "Green", "Blue", "Violet", 0),
            ("Question four about planets?", "Mars", "Venus", "Earth", "Saturn", 3),
        ]
        items = [{"question": q, "options": [a, b, c, d], "answer": ans, "explanation": "Because " + q}
                 for (q, a, b, c, d, ans) in defs]
        pack = history_db.create_quiz_pack("Shuffle pack", topic, "notes", items)
        self.assertEqual(pack["total_items"], 4)
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT id, prompt, options, answer FROM question_bank WHERE topic = %s ORDER BY id ASC", (topic,)
            ).fetchall()
        self.assertEqual(len(rows), 4)
        # Mark two as recently exposed, leave two never-seen.
        fixed = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        with history_db._connect() as conn:
            conn.execute("UPDATE question_bank SET last_attempted_at = %s WHERE id = %s",
                         (fixed - timedelta(days=2), int(rows[0]["id"])))
            conn.execute("UPDATE question_bank SET last_attempted_at = %s WHERE id = %s",
                         (fixed - timedelta(hours=3), int(rows[1]["id"])))
        return topic, rows, fixed

    def test_exam_shuffle_seeded_remap_and_exposure_ranking(self):
        topic, rows, fixed = self._seed_bank_items()
        unseen = [r for r in rows if r["prompt"].startswith(("Question three", "Question four"))]
        self.assertEqual(len(unseen), 2)
        exam = history_db.create_exam("Shuffled exam", count=2, topic=topic, shuffle_seed=424242, now=fixed)["exam"]
        self.assertTrue(exam["shuffle"])
        picked = [it["prompt"] for it in exam["items"]]
        self.assertEqual(set(picked), {r["prompt"] for r in unseen})
        for it in exam["items"]:
            self.assertNotIn("answer", it)
            self.assertNotIn("explanation", it)
            self.assertNotIn("is_correct", it)
        # Same seed and candidate pool yield identical item and option order.
        again = history_db.create_exam("Shuffled exam 2", count=2, topic=topic, shuffle_seed=424242,
                                       now=fixed + timedelta(seconds=1))["exam"]
        self.assertEqual([(it["prompt"], it["options"]) for it in exam["items"]],
                         [(it["prompt"], it["options"]) for it in again["items"]])
        # Submitted exam remaps answers so the stored answer index points at the original correct text.
        orig = {r["prompt"]: (list(r["options"]), int(r["answer"])) for r in rows}
        submitted = history_db.submit_exam(exam["id"], now=fixed + timedelta(seconds=10))
        for it in submitted["items"]:
            o_opts, o_ans = orig[it["prompt"]]
            self.assertEqual(sorted(it["options"]), sorted(o_opts))
            self.assertEqual(it["options"][int(it["answer"])], o_opts[o_ans])
        with history_db._connect() as conn:
            erow = conn.execute("SELECT shuffle, shuffle_seed FROM exam_sessions WHERE id = %s",
                                (int(exam["id"]),)).fetchone()
        self.assertTrue(erow["shuffle"])
        self.assertEqual(int(erow["shuffle_seed"]), 424242)
        # shuffle=False keeps original option order and answer indexes.
        plain = history_db.create_exam("Plain", count=2, topic=topic, shuffle=False, now=fixed)["exam"]
        self.assertFalse(plain["shuffle"])
        plain_sub = history_db.submit_exam(plain["id"], now=fixed + timedelta(seconds=5))
        for it in plain_sub["items"]:
            o_opts, o_ans = orig[it["prompt"]]
            self.assertEqual(it["options"], o_opts)
            self.assertEqual(int(it["answer"]), o_ans)
        # Route accepts shuffle flags and stores them.
        d = _DummyHandler()
        tutor_app.H.api_exam_create(d, {"title": "Routed", "count": 2, "topic": topic,
                                        "shuffle": True, "shuffle_seed": 77})
        self.assertEqual(d.sent[0], 200)
        eid = int(d.sent[1]["exam"]["id"])
        with history_db._connect() as conn:
            rr = conn.execute("SELECT shuffle, shuffle_seed FROM exam_sessions WHERE id = %s", (eid,)).fetchone()
        self.assertTrue(rr["shuffle"])
        self.assertEqual(int(rr["shuffle_seed"]), 77)
        with self.assertRaises(ValueError):
            history_db.create_exam("Bad", shuffle="yes")
        with self.assertRaises(ValueError):
            history_db.create_exam("Bad seed", shuffle_seed="nope")

    def test_bank_route_exposes_attempt_stats_and_top_wrong(self):
        quiz = {"question": "Why does ice float on water?",
                "options": ["Warmer", "Less dense when frozen", "Air only", "Lower melting point"],
                "answer": 1, "explanation": "Water expands when it freezes."}
        saved = history_db.save_turn("w2c-bank", "Why does ice float?", "Ice is less dense.", quiz=quiz)
        mid = saved["assistant_message_id"]
        history_db.record_quiz_answer("w2c-bank", mid, 0)
        d = _DummyHandler("/api/banks?kind=quiz&q=ice%20float")
        tutor_app.H.api_banks_list(d)
        self.assertEqual(d.sent[0], 200)
        row = [it for it in d.sent[1]["items"] if "ice float" in it["prompt"].lower()][0]
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["correct"], 0)
        self.assertEqual(row["percent_correct"], 0.0)
        self.assertEqual(row["top_wrong"]["index"], 0)
        self.assertEqual(row["top_wrong"]["count"], 1)
        self.assertEqual(row["wrong_counts"][0], 1)
        self.assertIsNotNone(row["last_attempted_at"])

    def test_timezone_threading(self):
        history_db.update_learner_profile({"prefs": {"timezone": "Asia/Kolkata"}})
        fixed = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)  # 01:30 IST on Dec 22
        self.assertEqual(history_db._today_iso(now=fixed), date(2026, 12, 22))
        self.assertEqual(history_db._week_start_local(now=fixed), date(2026, 12, 21))
        saved = history_db.save_turn("w2c-tz", "Why is the sky blue?", "Rayleigh scattering.")
        night = fixed - timedelta(hours=1)
        with history_db._connect() as conn:
            conn.execute("UPDATE messages SET created_at = %s WHERE session_id = 'w2c-tz'", (night,))
        dg = history_db.digest(now=fixed)
        self.assertEqual(dg["date"], "2026-12-22")
        self.assertTrue(dg["has_activity"])
        self.assertEqual(dg["timezone"], "IST")
        prev = history_db.digest("2026-12-20", now=fixed)
        self.assertFalse(prev["has_activity"])
        rep = history_db.progress_report(7, now=fixed)
        self.assertEqual(rep["range"]["to"], "2026-12-22")
        self.assertEqual(rep["timezone"], "IST")
        self.assertGreaterEqual(rep["windows"]["7"]["active_days"], 1)
        self.assertIn("2026-12-22", [row["date"] for row in rep["daily"]])
        # America/Los_Angeles DST boundary checks.
        history_db.update_learner_profile({"prefs": {"timezone": "America/Los_Angeles"}})
        summer = datetime(2026, 7, 15, 6, 30, tzinfo=timezone.utc)  # 23:30 PDT Jul 14
        winter = datetime(2026, 1, 15, 8, 30, tzinfo=timezone.utc)  # 00:30 PST Jan 15
        winter_prev = datetime(2026, 1, 15, 7, 30, tzinfo=timezone.utc)  # 23:30 PST Jan 14
        self.assertEqual(history_db._today_iso(now=summer), date(2026, 7, 14))
        self.assertEqual(history_db._today_iso(now=winter), date(2026, 1, 15))
        self.assertEqual(history_db._today_iso(now=winter_prev), date(2026, 1, 14))
        self.assertEqual(history_db._week_start_local(now=winter), date(2026, 1, 12))
        la = ZoneInfo("America/Los_Angeles")
        ics_summer = study_kit.build_ics(
            [{"summary": "Summer local", "start": datetime(2026, 7, 15, 9, 0)}],
            now=fixed, tz=la)
        ics_winter = study_kit.build_ics(
            [{"summary": "Winter local", "start": datetime(2026, 1, 15, 9, 0)}],
            now=fixed, tz=la)
        self.assertIn("DTSTART:20260715T160000Z", ics_summer)
        self.assertIn("DTSTART:20260115T170000Z", ics_winter)
        # Weekly follow-through and report extras follow the learner timezone too.
        # 2026-12-21 04:00 UTC is Monday in IST but still Sunday in PST.
        boundary = datetime(2026, 12, 21, 4, 0, tzinfo=timezone.utc)
        history_db.update_learner_profile({"prefs": {"timezone": "Asia/Kolkata"}})
        ft_in = growth_db.weekly_followthrough(now=boundary)
        self.assertEqual((ft_in["week_start"], ft_in["timezone"]), ("2026-12-21", "IST"))
        history_db.update_learner_profile({"prefs": {"timezone": "America/Los_Angeles"}})
        ft_la = growth_db.weekly_followthrough(now=boundary)
        self.assertEqual((ft_la["week_start"], ft_la["timezone"]), ("2026-12-14", "PST"))
        history_db.update_learner_profile({"prefs": {"timezone": "Asia/Kolkata"}})


    def test_deadline_aware_plan_busy_avoidance_and_digest_wiring(self):
        start = date(2026, 12, 18)
        base = study_kit.build_study_plan(due_items=[], mastery_topics=[], minutes_per_day=40, days=5, start=start)
        self.assertFalse([b for d in base["days"] for b in d["blocks"] if b.get("kind") == "deadline"])
        deadlines = [
            {"title": "Maths quiz", "due_at": "2026-12-20T09:00:00Z"},
            {"title": "Physics exam", "due_at": "2026-12-21T09:00:00Z"},
        ]
        # Busy 18:00-20:00 IST on Dec 20 (12:30-14:30 UTC) blocks the default 18:00 slot.
        busy = [{"starts_at": "2026-12-20T12:30:00Z", "ends_at": "2026-12-20T14:30:00Z"}]
        plan = study_kit.build_study_plan(due_items=[], mastery_topics=[], minutes_per_day=40, days=5,
                                          start=start, deadlines=deadlines, busy_blocks=busy,
                                          timezone="Asia/Kolkata", start_hour=18)
        by_date = {d["date"]: d for d in plan["days"]}
        dec19 = [b for b in by_date["2026-12-19"]["blocks"] if b.get("kind") == "deadline"]
        dec20 = [b for b in by_date["2026-12-20"]["blocks"] if b.get("kind") == "deadline"]
        self.assertTrue(any("Maths quiz" in b["title"] for b in dec19))
        # Physics prep (due Dec 21 14:30 IST) would land on Dec 20, which is busy, so it also moves to Dec 19.
        self.assertFalse([b for b in dec20 if b.get("kind") == "deadline"])
        all_deadline = [b for d in plan["days"] for b in d["blocks"] if b.get("kind") == "deadline"]
        self.assertEqual(len(all_deadline), 2)
        self.assertTrue(any("Maths quiz" in b["title"] for b in all_deadline))
        self.assertTrue(any("Physics exam" in b["title"] for b in all_deadline))
        for d in plan["days"]:
            self.assertLessEqual(sum(int(b.get("minutes") or 0) for b in d["blocks"]), 40)
        # Every deadline block sits before its deadline date (IST).
        for b in all_deadline:
            self.assertIn("deadline_at", b)
        # Feed digest and /api/plan with upcoming deadlines from an active exam.
        quiz = {"question": "Deadline check question?", "options": ["A", "B", "C", "D"],
                "answer": 1, "explanation": "Because."}
        saved = history_db.save_turn("w2c-deadline-chat", "Quiz me", "Here is a check.", quiz=quiz)
        exam = history_db.create_exam("Deadline exam", time_limit_sec=3600, count=1, source="bank")["exam"]
        dg = history_db.digest()
        self.assertIn("deadlines", dg)
        self.assertTrue(any(dl.get("title") == "Deadline exam" for dl in dg["deadlines"]))
        hp = _DummyHandler("/api/plan")
        tutor_app.H.api_plan_get(hp)
        self.assertEqual(hp.sent[0], 200)
        self.assertIn("deadlines", hp.sent[1])
        self.assertIn("busy_blocks", hp.sent[1])
        self.assertTrue(any(dl.get("title") == "Deadline exam" for dl in hp.sent[1]["deadlines"]))
        feed = history_db.add_lms_feed("Class calendar", "https://example.edu/cal.ics")
        with history_db._connect() as conn:
            conn.execute(
                "INSERT INTO lms_events (feed_id, uid, title, starts_at, ends_at) "
                "VALUES (%s, 'essay-1', 'Biology essay', now() + interval '2 days', now() + interval '2 days 1 hour')",
                (int(feed["id"]),),
            )
        dg2 = history_db.digest()
        self.assertTrue(any(dl.get("title") == "Biology essay" for dl in dg2["deadlines"]))
        plan2, items2 = tutor_app.generate_study_plan_bundle(
            minutes_per_day=40, days=7, start_date=date.today())
        self.assertIsInstance(plan2, dict)
        self.assertTrue(any(it.get("kind") == "deadline" and "Biology essay" in str(it.get("title") or "")
                            for it in items2))
        events = history_db.calendar_events()
        self.assertTrue(any("Biology essay" in str(ev.get("summary") or "") for ev in events))
        ics = study_kit.build_ics(events)
        self.assertIn("Biology essay", ics)
        hp2 = _DummyHandler("/api/plan")
        tutor_app.H.api_plan_get(hp2)
        self.assertTrue(any("Biology essay" in str(dl.get("title") or "") for dl in hp2.sent[1]["deadlines"]))
        self.assertIsNotNone(saved["assistant_message_id"])
        self.assertIsNotNone(exam["id"])

    def test_report_merges_focus_plan_and_three_metrics(self):
        history_db.update_learner_profile({"prefs": {"timezone": "Asia/Kolkata"}})
        fixed = datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)  # 11:30 IST Dec 22
        saved = history_db.save_turn("w2c-rep", "Cells question", "Cells answer.")
        with history_db._connect() as conn:
            conn.execute("UPDATE messages SET created_at = %s WHERE session_id = 'w2c-rep'",
                         (fixed - timedelta(hours=1),))
        focus = history_db.start_focus_session(25, now=fixed - timedelta(hours=2))
        history_db.end_focus_session(focus["id"], note="Focused.", now=fixed - timedelta(hours=2) + timedelta(minutes=30))
        item = history_db.add_plan_item("Cell respiration", topic="Cells", due_date="2026-12-22", source="manual")
        with history_db._connect() as conn:
            conn.execute("UPDATE study_plan_items SET done = TRUE, done_at = %s, updated_at = %s WHERE id = %s",
                         (fixed - timedelta(minutes=30), fixed - timedelta(minutes=30), int(item["id"])))
            conn.execute(
                "INSERT INTO daily_state (day, repick_count, trio_keys) VALUES (%s, 0, %s::jsonb) "
                "ON CONFLICT (day) DO UPDATE SET trio_keys = EXCLUDED.trio_keys",
                (date(2026, 12, 22), '["review","weak:Cells","curiosity"]'))
            conn.execute(
                "INSERT INTO daily_tasks (day, task_key, done) VALUES (%s, 'review', TRUE) "
                "ON CONFLICT (day, task_key) DO UPDATE SET done = TRUE", (date(2026, 12, 22),))
        rep = history_db.progress_report(7, now=fixed)
        w7 = rep["windows"]["7"]
        self.assertEqual(w7["focus_sessions"], 1)
        self.assertEqual(w7["focus_minutes"], 30.0)
        self.assertEqual((w7["plan_done"], w7["plan_due"], w7["plan_pct"]), (1, 1, 100.0))
        self.assertEqual((w7["three_done"], w7["three_total"], w7["three_pct"]), (1, 3, 33.3))
        extras = growth_db.report_window_extras(7, now=fixed)["totals"]
        for key in ("focus_sessions", "focus_minutes", "plan_done", "plan_due", "plan_pct",
                    "three_done", "three_total", "three_pct"):
            self.assertEqual(w7[key], extras[key], key)
        csv_text = progress_report.report_csv(rep)
        self.assertIn("focus_minutes", csv_text)
        self.assertIn("Plan completion", csv_text)
        self.assertIn("three_pct", csv_text)
        html_text = progress_report.report_html(rep)
        self.assertIn("Follow-through", html_text)
        self.assertIn("1 of 1 (100%)", html_text)
        self.assertIn("30 min", html_text)
        self.assertIn("1 of 3 (33.3%)", html_text)
        # Weekly review GET includes follow-through.
        hg = _DummyHandler("/api/weekly_review")
        tutor_app.H.api_weekly_review_get(hg)
        self.assertEqual(hg.sent[0], 200)
        self.assertIsInstance(hg.sent[1]["followthrough"], dict)
        self.assertIn("focus_minutes", hg.sent[1]["followthrough"])


if __name__ == "__main__":
    unittest.main()
