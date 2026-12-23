#!/usr/bin/env python3
"""Tests for gentle habits: Today's Three, streak repair, rhythm/schedule suggestion,
focus sessions, adaptive digest scheduling and the weekly review ritual."""
import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import habits
import history_db
import tutor_app


class HabitsPureTests(unittest.TestCase):
    def test_todays_three_is_deterministic_and_rotates_on_repick(self):
        topics = [
            {'topic': 'Genetics', 'quiz_accuracy': 40.0, 'attempts': 5},
            {'topic': 'Cells', 'quiz_accuracy': 70.0, 'attempts': 6},
        ]
        a = habits.today_three('2026-12-18', due_now=4, loose_ends=[], topics=topics, repick=0)
        b = habits.today_three('2026-12-18', due_now=4, loose_ends=[], topics=topics, repick=0)
        self.assertEqual([x['key'] for x in a], [x['key'] for x in b])
        self.assertEqual(len(a), 3)
        self.assertEqual(a[0]['key'], 'review')
        self.assertIn('4 due items', a[0]['detail'])
        self.assertEqual(a[0]['action']['type'], 'review')
        self.assertTrue(a[1]['key'].startswith('weak:Genetics'))
        self.assertEqual(a[2]['kind'], 'curiosity')
        r = habits.today_three('2026-12-18', due_now=4, loose_ends=[], topics=topics, repick=1)
        self.assertTrue(r[1]['key'].startswith('weak:Cells'))
        self.assertNotEqual(r[2]['key'], a[2]['key'])
        self.assertNotEqual(r[2]['detail'], a[2]['detail'])
        # Fallbacks still give three calm, tickable items.
        empty = habits.today_three('2026-12-18', due_now=0, loose_ends=[], topics=[], repick=0)
        self.assertEqual(len(empty), 3)
        self.assertTrue(all(not x['done'] for x in empty))
        self.assertEqual(empty[1]['kind'], 'weak_check')
        # Tidy loose-end fallback when there is no weak topic.
        loose_pick = habits.today_three('2026-12-18', due_now=0, loose_ends=[
            {'kind': 'unanswered_quiz', 'session_id': 's1', 'message_id': 9, 'prompt_preview': 'Unfinished check'}],
            topics=[], repick=0)
        self.assertEqual(loose_pick[1]['kind'], 'tidy')
        self.assertEqual(loose_pick[1]['action']['type'], 'open_chat')

    def test_streak_counts_active_days_and_bridges_one_gap(self):
        today = date(2026, 12, 18)
        # Consecutive including today.
        days = ['2026-12-16', '2026-12-17', '2026-12-18']
        s = habits.compute_streak(days, today)
        self.assertEqual((s['current'], s['best'], s['active_today'], s['repaired_days']), (3, 3, True, []))
        # Today still open: yesterday anchors the run without any pressure.
        s2 = habits.compute_streak(['2026-12-16', '2026-12-17'], today)
        self.assertEqual((s2['current'], s2['active_today']), (2, False))
        # One missed day is bridged once rather than breaking the run.
        s3 = habits.compute_streak(['2026-12-14', '2026-12-15', '2026-12-17', '2026-12-18'], today)
        self.assertEqual(s3['current'], 5)
        self.assertEqual(s3['repaired_days'], ['2026-12-16'])
        self.assertFalse(s3['repair_available'])
        # Two missed days break the run (no shame wording, just zero current).
        s4 = habits.compute_streak(['2026-12-13', '2026-12-14', '2026-12-17', '2026-12-18'], today)
        self.assertEqual(s4['current'], 2)
        self.assertEqual(s4['repaired_days'], [])
        # Empty and future-only stay neutral.
        s5 = habits.compute_streak([], today)
        self.assertEqual((s5['current'], s5['best'], s5['total_active_days']), (0, 0, 0))
        s6 = habits.compute_streak(['2026-12-19', '2026-12-20'], today)
        self.assertEqual(s6['current'], 0)

    def test_rhythm_suggestion_requires_samples_and_uses_busiest_hour(self):
        tz = datetime.now().astimezone().tzinfo
        base = datetime(2026, 12, 18, 21, 15, tzinfo=tz)
        stamps = [base - timedelta(days=i) for i in range(9)]
        low = habits.rhythm_summary(stamps, current_digest_hour=8, current_digest_minute=30, current_plan_start_hour=18)
        self.assertTrue(low['reliable'])
        self.assertEqual(low['peak_hour'], 21)
        self.assertEqual(low['sample_count'], 9)
        self.assertEqual(low['suggested_digest_time'], '21:30')
        self.assertEqual(low['suggested_plan_start_hour'], 21)
        self.assertEqual(len(low['hours']), 24)
        # Too few samples: keep current timing unchanged.
        few = habits.rhythm_summary(stamps[:3], current_digest_hour=7, current_digest_minute=45, current_plan_start_hour=19)
        self.assertFalse(few['reliable'])
        self.assertEqual((few['suggested_digest_hour'], few['suggested_digest_minute'], few['suggested_plan_start_hour']), (7, 45, 19))
        self.assertEqual(habits.rhythm_summary([], current_digest_hour=8)['suggested_digest_time'], '08:30')

    def test_local_scheduler_renderers_removed(self):
        import digest as digest_mod
        self.assertFalse(hasattr(habits, 'render_digest_plist'))
        self.assertFalse(hasattr(digest_mod, 'render_launchagent_plist'))
        self.assertFalse(hasattr(tutor_app, 'render_schedule_plist'))


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)

    def _send_download(self, code, body, ctype, filename):
        self.sent = (code, body, ctype, filename)


class HabitsIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE weekly_reviews, focus_sessions, daily_tasks, daily_state, goal_spaces, learner_profile, learner_memories RESTART IDENTITY CASCADE')
            conn.execute('DELETE FROM study_plan_items')
            conn.execute('UPDATE app_settings SET digest_hour = 8, digest_minute = 30, plan_start_hour = 18 WHERE id = 1')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()

    def tearDown(self):
        try:
            with history_db._connect() as conn:
                conn.execute('TRUNCATE TABLE weekly_reviews, focus_sessions, daily_tasks, daily_state, goal_spaces RESTART IDENTITY CASCADE')
                conn.execute('DELETE FROM study_plan_items')
                conn.execute('UPDATE app_settings SET digest_hour = 8, digest_minute = 30, plan_start_hour = 18 WHERE id = 1')
        except Exception:
            pass

    def _seed_quiz_item(self, sid='habit-chat'):
        saved = history_db.save_turn(sid, 'Quiz question', 'Answer text',
                                     quiz={'question': 'Which organelle makes ATP?',
                                           'options': ['Nucleus', 'Mitochondrion', 'Ribosome', 'Golgi'],
                                           'answer': 1, 'explanation': 'Mitochondria produce ATP.'})
        with history_db._connect() as conn:
            row = conn.execute('SELECT id, topic FROM review_items WHERE source_message_id = %s', (saved['assistant_message_id'],)).fetchone()
        return saved, row

    def test_todays_three_done_flags_repick_and_digest_streak(self):
        initial = history_db.digest()
        self.assertEqual(len(initial['todays_three']), 3)
        key0 = initial['todays_three'][0]['key']
        h = _FakeHandler()
        tutor_app.H.api_today_task(h, {'task_key': key0, 'done': True})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['done'])
        h_bad = _FakeHandler()
        tutor_app.H.api_today_task(h_bad, {'task_key': key0, 'done': 'yes'})
        self.assertEqual(h_bad.sent[0], 400)
        before = history_db.digest()
        self.assertIn('todays_three', before)
        self.assertTrue(before['todays_three'][0]['done'])
        self.assertFalse(before['todays_three'][1]['done'])
        self.assertIn('streak', before)
        self.assertIn('current', before['streak'])
        first_curiosity = before['todays_three'][2]['key']
        h2 = _FakeHandler()
        tutor_app.H.api_today_repick(h2, {})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['repick_count'], 1)
        after = history_db.digest()
        self.assertNotEqual(after['todays_three'][2]['key'], first_curiosity)
        # Fresh task key after repick is not done.
        self.assertFalse(after['todays_three'][2]['done'])

    def test_focus_session_lifecycle_debrief_and_plan_link(self):
        plan = history_db.add_plan_item('Review cell respiration', due_date=date.today().isoformat(), duration_min=25)
        h = _FakeHandler()
        tutor_app.H.api_focus_start(h, {'duration_min': 30})
        self.assertEqual(h.sent[0], 400)
        tutor_app.H.api_focus_start(h, {'duration_min': 25, 'plan_item_id': 999999})
        self.assertEqual(h.sent[0], 400)
        tutor_app.H.api_focus_start(h, {'duration_min': 25, 'plan_item_id': plan['id']})
        self.assertEqual(h.sent[0], 200)
        sess = h.sent[1]['session']
        self.assertTrue(sess['active'])
        self.assertEqual(sess['plan_item_title'], 'Review cell respiration')
        hc = _FakeHandler()
        tutor_app.H.api_focus_current(hc)
        self.assertEqual(hc.sent[0], 200)
        self.assertEqual(hc.sent[1]['session']['id'], sess['id'])
        # One review attempt during the session appears in the debrief.
        saved, qrow = self._seed_quiz_item('focus-chat-seed')
        with history_db._connect() as conn:
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, reviewed_at) "
                "VALUES (%s, 'quiz', 'focus-chat-seed', 0, FALSE, 'again', now())", (int(qrow['id']),))
        h2 = _FakeHandler()
        tutor_app.H.api_focus_end(h2, {'session_id': sess['id'], 'note': 'Focused on cells', 'mark_plan_done': True})
        self.assertEqual(h2.sent[0], 200)
        db = h2.sent[1]['debrief']
        self.assertEqual(db['review_attempts'], 1)
        self.assertEqual(db['correct'], 0)
        self.assertEqual(db['accuracy'], 0.0)
        self.assertEqual(db['note'], 'Focused on cells')
        self.assertTrue(db['plan_item_done'])
        self.assertTrue(db['next_step'])
        self.assertTrue(history_db.get_focus_session(sess['id'])['completed'] is not None)
        # Idempotent second end keeps the same debrief and marks the plan item done.
        prev = [it for it in history_db.list_plan_items() if it['id'] == plan['id']][0]
        self.assertTrue(prev['done'])
        h3 = _FakeHandler()
        tutor_app.H.api_focus_end(h3, {'session_id': sess['id']})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(h3.sent[1]['debrief']['review_attempts'], 1)
        h4 = _FakeHandler()
        tutor_app.H.api_focus_end(h4, {'session_id': 999999})
        self.assertEqual(h4.sent[0], 404)
        # Active session auto-closes when a new one starts.
        h5 = _FakeHandler(); tutor_app.H.api_focus_start(h5, {'duration_min': 50})
        first = h5.sent[1]['session']['id']
        h6 = _FakeHandler(); tutor_app.H.api_focus_start(h6, {'duration_min': 25})
        second = h6.sent[1]['session']['id']
        self.assertNotEqual(first, second)
        self.assertFalse(history_db.get_focus_session(first)['active'])
        self.assertTrue(history_db.get_focus_session(second)['active'])

    def test_schedule_settings_rhythm_apply_and_plan_hour(self):
        with self.assertRaises(ValueError):
            history_db.update_schedule_settings({'digest_hour': 24})
        with self.assertRaises(ValueError):
            history_db.update_schedule_settings({'digest_minute': True})
        self.assertEqual(history_db.update_schedule_settings({'digest_hour': 7, 'digest_minute': 15, 'plan_start_hour': 20})['digest_hour'], 7)
        # Seed 9 user messages at local hour 21 so the busiest hour is 21:00.
        tz = datetime.now().astimezone().tzinfo
        base = datetime.now().astimezone().replace(hour=21, minute=0, second=0, microsecond=0)
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('hour-sess', 'Rhythm')")
            for i in range(9):
                ts = base - timedelta(days=i + 1)
                conn.execute("INSERT INTO messages (session_id, turn_index, role, content, created_at) VALUES ('hour-sess', %s, 'user', 'hi', %s)",
                             (i + 1, ts))
        rhythm = history_db.study_rhythm()
        self.assertEqual(rhythm['sample_count'], 9)
        self.assertEqual(rhythm['peak_hour'], 21)
        self.assertTrue(rhythm['reliable'])
        self.assertEqual(rhythm['suggested_digest_hour'], 21)
        self.assertEqual(rhythm['settings']['digest_hour'], 7)
        h = _FakeHandler()
        tutor_app.H.api_schedule_get(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['rhythm']['peak_hour'], 21)
        # Explicit update via API.
        h2 = _FakeHandler()
        tutor_app.H.api_schedule_apply(h2, {'digest_hour': 9, 'digest_minute': 5, 'plan_start_hour': 19})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['settings']['digest_hour'], 9)
        # Empty apply uses the rhythm suggestion (hour 21, keeping the saved minute 5).
        h3 = _FakeHandler()
        tutor_app.H.api_schedule_apply(h3, {})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual((h3.sent[1]['settings']['digest_hour'], h3.sent[1]['settings']['digest_minute'], h3.sent[1]['settings']['plan_start_hour']), (21, 5, 21))
        h4 = _FakeHandler()
        tutor_app.H.api_schedule_apply(h4, {'digest_hour': 99})
        self.assertEqual(h4.sent[0], 400)
        self.assertFalse(hasattr(tutor_app.H, 'api_schedule_plist'))
        # Generated plans use the saved plan_start_hour for timed blocks.
        plan, items = tutor_app.generate_study_plan_bundle(minutes_per_day=30, days=2, start_date=date.today())
        plan_items = [it for it in items if it.get('source') == 'plan']
        self.assertTrue(plan_items)
        for it in plan_items:
            self.assertIsNotNone(it.get('starts_at'))
            self.assertIn('T21:00:00', str(it['starts_at']))
        # Let other tests schedule suggestions be applied.
        h5 = _FakeHandler()
        tutor_app.H.api_schedule_apply(h5, {'digest_hour': 8, 'digest_minute': 30, 'plan_start_hour': 18})
        self.assertEqual(h5.sent[0], 200)

    def test_weekly_review_pulls_missed_items_and_refreshes_next_plan(self):
        gs = history_db.create_goal_space('Biology final', 'Cells and genetics', '2026-12-31')
        saved, qrow = self._seed_quiz_item('weekly-chat')
        with history_db._connect() as conn:
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, reviewed_at) "
                "VALUES (%s, 'quiz', 'weekly-chat', 0, FALSE, 'again', now())", (int(qrow['id']),))
        missed = history_db.weekly_missed_items()
        self.assertTrue(any(m['item_id'] == int(qrow['id']) for m in missed))
        self.assertIn('organelle', missed[0]['prompt_preview'].lower())
        hg = _FakeHandler('/api/weekly_review?goal_space_id=' + str(gs['id']))
        tutor_app.H.api_weekly_review_get(hg)
        self.assertEqual(hg.sent[0], 200)
        self.assertIsNone(hg.sent[1]['review'])
        self.assertTrue(hg.sent[1]['missed_items'])
        self.assertEqual(hg.sent[1]['goal_spaces'][0]['name'], 'Biology final')
        history_db.update_schedule_settings({'plan_start_hour': 19})
        hs = _FakeHandler()
        tutor_app.H.api_weekly_review_save(hs, {'goal_space_id': gs['id'], 'confidence': 4,
                                                'reflection': 'Cells made sense this week.', 'refresh_plan': True,
                                                'minutes_per_day': 30})
        self.assertEqual(hs.sent[0], 200)
        body = hs.sent[1]
        self.assertEqual(body['review']['confidence'], 4)
        self.assertEqual(body['review']['reflection'], 'Cells made sense this week.')
        self.assertEqual(body['review']['goal_space_id'], gs['id'])
        self.assertEqual(len(body['review']['missed_items']), len(missed))
        self.assertGreaterEqual(body['review']['plan_summary']['item_count'], 1)
        self.assertGreaterEqual(len(body['items']), 1)
        self.assertTrue(all(it['source'] == 'plan' for it in body['items']))
        self.assertTrue(all(it.get('starts_at') for it in body['items']))
        # GET now returns the saved review for this week.
        hg2 = _FakeHandler('/api/weekly_review?goal_space_id=' + str(gs['id']))
        tutor_app.H.api_weekly_review_get(hg2)
        self.assertIsNotNone(hg2.sent[1]['review'])
        self.assertEqual(hg2.sent[1]['review']['confidence'], 4)
        # Validation errors.
        hb = _FakeHandler()
        tutor_app.H.api_weekly_review_save(hb, {'confidence': 9})
        self.assertEqual(hb.sent[0], 400)
        hb2 = _FakeHandler()
        tutor_app.H.api_weekly_review_save(hb2, {'confidence': 3, 'goal_space_id': 999999})
        self.assertEqual(hb2.sent[0], 400)

    def test_cancel_chat_end_to_end_returns_cancelled_without_saving(self):
        sid = 'cancel-chat-e2e'
        calls = {'n': 0}
        holder = {}

        def fake_run(session_id, message, **kwargs):
            calls['n'] += 1
            ev = kwargs.get('cancel_event')
            holder['ev'] = ev
            # Simulate the learner pressing stop while Pi is running.
            hc = _FakeHandler()
            tutor_app.H.api_chat_cancel(hc, {'turn_id': 'tr-cancel-e2e'})
            holder['cancel_reply'] = hc.sent
            raise RuntimeError('Pi tutor turn cancelled by the learner')

        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'A long question', 'turn_id': 'tr-cancel-e2e', 'speak': False})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1].get('cancelled'))
        self.assertEqual(holder['cancel_reply'][0], 200)
        self.assertTrue(holder['cancel_reply'][1]['cancelled'])
        self.assertTrue(holder['ev'].is_set())
        self.assertNotIn('tr-cancel-e2e', tutor_app.active_chat_cancels)
        # Nothing was persisted for the cancelled turn.
        row = history_db.get_session_with_messages(sid)
        self.assertFalse(row)

    def test_digest_cli_remains_available_without_scheduler_file(self):
        import digest as digest_mod
        parser = digest_mod.main
        self.assertTrue(callable(parser))
        with open(digest_mod.__file__, encoding='utf-8') as fh:
            self.assertNotIn('--write-plist', fh.read())


if __name__ == '__main__':
    unittest.main(verbosity=2)
