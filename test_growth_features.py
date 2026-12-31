#!/usr/bin/env python3
"""Tests for Workstream F growth features on the dedicated zivo_ws_f Postgres DB."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_f'

import feature_growth
import feature_routes
import growth_db
import history_db
import tenant

ROOT = Path(__file__).resolve().parent
TEST_EMAIL_DOMAIN = 'growth-test.example'
LONG_DASH_RE = re.compile(r'[\u2012\u2013\u2014\u2015]')


def _run_as(schema, fn):
    tokens = tenant.activate(schema, {'email': schema + '@' + TEST_EMAIL_DOMAIN, 'sub': schema})
    try:
        return fn()
    finally:
        tenant.reset(tokens)


def _local_noon(day=date(2026, 12, 16)):
    tz = datetime.now().astimezone().tzinfo
    return datetime(day.year, day.month, day.day, 12, 0, tzinfo=tz)


class _FakeHandler:
    def __init__(self, path='/', ip='203.0.113.7', headers=None):
        self.path = path
        self.headers = headers or {}
        self.client_address = (ip, 54321)
        self.sent = None
        self.extra_headers = None

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body)
        self.extra_headers = extra_headers or {}


class GrowthDbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema_a = 'u_gf' + uuid.uuid4().hex[:10]
        cls.schema_b = 'u_gf' + uuid.uuid4().hex[:10]
        tokens = tenant.activate('public', None)
        try:
            history_db.init_db(force=True)
            history_db._ensure_auth_tables(force=True)
        finally:
            tenant.reset(tokens)
        for sc in (cls.schema_a, cls.schema_b):
            history_db.ensure_user_schema(sc)

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect('public') as conn:
                for sc in (cls.schema_a, cls.schema_b):
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                conn.execute('DELETE FROM public.access_requests WHERE email LIKE %s', ('%@' + TEST_EMAIL_DOMAIN,))
        except Exception:
            pass

    def setUp(self):
        feature_growth._reset_access_limits()
        for sc in (self.schema_a, self.schema_b):
            def _truncate():
                with history_db._connect() as conn:
                    conn.execute(
                        'TRUNCATE TABLE review_items, review_attempts, focus_sessions, study_plan_items, '
                        'daily_tasks, daily_state, weekly_reviews, goal_spaces, session_recaps, chat_sessions '
                        'RESTART IDENTITY CASCADE'
                    )
            _run_as(sc, _truncate)
        with history_db._raw_connect('public') as conn:
            conn.execute('DELETE FROM public.access_requests WHERE email LIKE %s', ('%@' + TEST_EMAIL_DOMAIN,))

    def _seed_week(self, schema, now):
        local_now = now.astimezone()
        tz = local_now.tzinfo
        ws = history_db._week_start_local(now)
        ws_start = growth_db._day_start_utc(ws, tz)

        def _seed():
            gid = history_db.create_goal_space('Forces and motion')['id']
            r1 = history_db.save_weekly_review(
                confidence=4, reflection='Good week on forces and motion.', now=now,
            )
            r2 = history_db.save_weekly_review(
                goal_space_id=gid, confidence=2,
                reflection='Wobbly on circuits but improving every day.', now=now - timedelta(days=7),
            )
            with history_db._connect() as conn:
                s1 = ws_start + timedelta(hours=9)
                conn.execute(
                    'INSERT INTO focus_sessions (duration_min, started_at, ended_at, completed) '
                    'VALUES (25, %s, %s, TRUE)',
                    (s1, s1 + timedelta(minutes=30)),
                )
                conn.execute(
                    'INSERT INTO focus_sessions (duration_min, started_at, ended_at, completed) '
                    'VALUES (50, %s, NULL, FALSE)',
                    (now - timedelta(minutes=20),),
                )
                p1 = history_db.add_plan_item('Review force diagrams', due_date=ws.isoformat(), duration_min=25)
                p2 = history_db.add_plan_item('Practice motion graphs', due_date=(ws + timedelta(days=1)).isoformat(),
                                              duration_min=30)
                history_db.add_plan_item('Next week preview', due_date=(ws + timedelta(days=8)).isoformat(),
                                         duration_min=20)
                conn.execute(
                    'UPDATE study_plan_items SET done = TRUE, done_at = %s WHERE id = %s',
                    (ws_start + timedelta(hours=10), p1['id']),
                )
                day0 = ws
                day1 = ws + timedelta(days=1)
                conn.execute(
                    'INSERT INTO daily_state (day, trio_keys) VALUES (%s, %s)',
                    (day0, history_db._jsonb(['review', 'curiosity:1', 'weak:forces'])),
                )
                conn.execute(
                    "INSERT INTO daily_tasks (day, task_key, done) VALUES (%s, 'review', TRUE), "
                    "(%s, 'curiosity:1', FALSE), (%s, 'weak:forces', TRUE)",
                    (day0, day0, day0),
                )
                conn.execute(
                    "INSERT INTO daily_tasks (day, task_key, done) VALUES (%s, 'a', TRUE), (%s, 'b', FALSE)",
                    (day1, day1),
                )
            return {'ws': ws, 'gid': gid, 'r1': r1, 'r2': r2, 'p1': p1['id'], 'p2': p2['id']}
        return _run_as(schema, _seed)


class GrowthDbTests(GrowthDbBase):
    def test_list_weekly_reviews_order_filter_limit_and_meta(self):
        now = _local_noon().astimezone(timezone.utc)
        seeded = self._seed_week(self.schema_a, now)
        gid = seeded['gid']

        def _read():
            full = growth_db.list_weekly_reviews(now=now)
            limited = growth_db.list_weekly_reviews(limit=1, now=now)
            filtered = growth_db.list_weekly_reviews(goal_space_id=gid, now=now)
            return full, limited, filtered
        full, limited, filtered = _run_as(self.schema_a, _read)
        self.assertTrue(full['ok'])
        self.assertEqual(full['meta']['count'], 2)
        self.assertEqual(len(full['reviews']), 2)
        self.assertEqual(len(full['weeks']), 2)
        self.assertEqual(full['reviews'][0]['week_start'], seeded['ws'].isoformat())
        self.assertGreater(full['reviews'][0]['week_start'], full['reviews'][1]['week_start'])
        self.assertEqual(full['weeks'][0]['confidence'], 4)
        self.assertLessEqual(len(full['weeks'][0]['reflection_excerpt']), 163)
        self.assertIn('Good week', full['weeks'][0]['reflection_excerpt'])
        self.assertEqual(full['current_week_start'], seeded['ws'].isoformat())
        self.assertEqual(len(limited['reviews']), 1)
        self.assertEqual(limited['meta']['count'], 1)
        self.assertEqual(len(filtered['reviews']), 1)
        self.assertEqual(filtered['reviews'][0]['goal_space_id'], gid)
        self.assertEqual(filtered['meta']['goal_space_id'], gid)

        def _bad():
            with self.assertRaises(ValueError):
                growth_db.list_weekly_reviews(limit=0)
            with self.assertRaises(ValueError):
                growth_db.list_weekly_reviews(limit='abc')
            with self.assertRaises(ValueError):
                growth_db.list_weekly_reviews(limit=True)
            with self.assertRaises(ValueError):
                growth_db.list_weekly_reviews(goal_space_id='abc')
            with self.assertRaises(ValueError):
                growth_db.list_weekly_reviews(goal_space_id=-2)
        _run_as(self.schema_a, _bad)

        def _other():
            return growth_db.list_weekly_reviews(now=now)
        other = _run_as(self.schema_b, _other)
        self.assertEqual(other['reviews'], [])
        self.assertEqual(other['meta']['count'], 0)

    def test_weekly_followthrough_metrics_and_validation(self):
        now = _local_noon().astimezone(timezone.utc)
        seeded = self._seed_week(self.schema_a, now)
        ws = seeded['ws']

        def _read():
            ft = growth_db.weekly_followthrough(week_start=ws.isoformat(), now=now)
            gf = growth_db.weekly_followthrough(goal_space_id=seeded['gid'], now=now)
            other = growth_db.weekly_followthrough(now=now)
            return ft, gf, other
        ft, gf, _ = _run_as(self.schema_a, _read)
        self.assertTrue(ft['ok'])
        self.assertEqual(ft['week_start'], ws.isoformat())
        self.assertEqual(ft['focus_sessions'], 2)
        self.assertAlmostEqual(ft['focus_minutes'], 50.0, places=1)
        self.assertEqual(ft['plan_done'], 1)
        self.assertEqual(ft['plan_total'], 2)
        self.assertEqual(ft['plan_pct'], 50.0)
        self.assertEqual(ft['three_done'], 3)
        self.assertEqual(ft['three_total'], 6)
        self.assertEqual(ft['three_pct'], 50.0)
        self.assertIsInstance(ft['notes'], list)
        self.assertIn('workspace-wide', ' '.join(gf['notes']))

        def _other():
            return growth_db.weekly_followthrough(now=now)
        other = _run_as(self.schema_b, _other)
        self.assertEqual(other['focus_sessions'], 0)
        self.assertEqual(other['focus_minutes'], 0.0)
        self.assertEqual(other['plan_total'], 0)
        self.assertEqual(other['three_total'], 0)
        self.assertIsNone(other['three_pct'])
        self.assertTrue(other['notes'])

        def _bad():
            with self.assertRaises(ValueError):
                growth_db.weekly_followthrough(week_start='2026/12/01', now=now)
            with self.assertRaises(ValueError):
                growth_db.weekly_followthrough(goal_space_id='nope', now=now)
        _run_as(self.schema_a, _bad)

    def test_report_window_extras_series_totals_and_errors(self):
        now = _local_noon().astimezone(timezone.utc)
        self._seed_week(self.schema_a, now)
        local_today = now.astimezone().date()

        def _read():
            return growth_db.report_window_extras(days=7, now=now)
        data = _run_as(self.schema_a, _read)
        self.assertTrue(data['ok'])
        self.assertEqual(data['days'], 7)
        self.assertEqual(len(data['daily']), 7)
        self.assertEqual(data['daily'][-1]['date'], local_today.isoformat())
        self.assertEqual(data['from'], (local_today - timedelta(days=6)).isoformat())
        self.assertEqual(data['to'], local_today.isoformat())
        self.assertEqual(data['totals']['focus_sessions'], 2)
        self.assertAlmostEqual(data['totals']['focus_minutes'], 50.0, places=1)
        self.assertEqual(data['totals']['plan_done'], 1)
        self.assertEqual(data['totals']['plan_due'], 2)
        self.assertEqual(data['totals']['three_done'], 3)
        self.assertEqual(data['totals']['three_total'], 6)
        self.assertEqual(data['totals']['three_pct'], 50.0)
        for day in data['daily']:
            for key in ('date', 'focus_minutes', 'focus_sessions', 'plan_done', 'plan_due', 'three_done', 'three_total'):
                self.assertIn(key, day)
        self.assertEqual(json.loads(json.dumps(data)), data)
        data30 = _run_as(self.schema_a, lambda: growth_db.report_window_extras(days=30, now=now))
        self.assertEqual(len(data30['daily']), 30)
        data90 = _run_as(self.schema_a, lambda: growth_db.report_window_extras(days=90, now=now))
        self.assertEqual(len(data90['daily']), 90)

        def _bad():
            for bad in (14, 0, -7, True, None, 'abc', 7.5):
                with self.assertRaises(ValueError):
                    growth_db.report_window_extras(days=bad, now=now)
        _run_as(self.schema_a, _bad)

        def _other():
            return growth_db.report_window_extras(days=7, now=now)
        other = _run_as(self.schema_b, _other)
        self.assertEqual(other['totals']['focus_sessions'], 0)
        self.assertEqual(other['totals']['three_total'], 0)

    def test_snooze_and_unsnooze_respect_schedule_due_counts_and_tenancy(self):
        now = _local_noon().astimezone(timezone.utc)

        def _seed():
            with history_db._connect() as conn:
                due1 = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, options, answer, due_at) "
                    "VALUES ('gf:due1', 'quiz', 'Which force opposes motion?', %s, 0, %s) RETURNING id",
                    (history_db._jsonb(['Friction', 'Gravity', 'Tension', 'Lift']), now - timedelta(hours=1)),
                ).fetchone()['id']
                due2 = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, due_at) "
                    "VALUES ('gf:due2', 'flashcard', 'Define velocity.', %s) RETURNING id",
                    (now - timedelta(hours=3),),
                ).fetchone()['id']
                later = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, due_at) "
                    "VALUES ('gf:later', 'flashcard', 'Define inertia.', %s) RETURNING id",
                    (now + timedelta(days=3),),
                ).fetchone()['id']
                pre = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, due_at, snoozed_until) "
                    "VALUES ('gf:pre', 'flashcard', 'Define momentum.', %s, %s) RETURNING id",
                    (now - timedelta(hours=2), now + timedelta(days=1)),
                ).fetchone()['id']
            return int(due1), int(due2), int(later), int(pre)
        due1, due2, later, pre = _run_as(self.schema_a, _seed)

        def _check_initial():
            summary = growth_db.review_summary_excluding_snoozed(now=now)
            with history_db._connect() as conn:
                row = conn.execute('SELECT * FROM review_items WHERE id = %s', (due1,)).fetchone()
            return summary, row
        summary, before_row = _run_as(self.schema_a, _check_initial)
        self.assertEqual(summary['due_now'], 2)
        self.assertEqual(summary['total_items'], 4)

        def _snooze_one():
            return growth_db.snooze_review(days=1, item_id=due1, now=now)
        res = _run_as(self.schema_a, _snooze_one)
        self.assertTrue(res['ok'])
        self.assertEqual(res['updated'], 1)
        self.assertEqual(res['days'], 1)
        self.assertEqual(res['summary']['due_now'], 1)
        self.assertEqual(res['summary']['total_items'], 4)

        def _after_one():
            with history_db._connect() as conn:
                row = conn.execute('SELECT * FROM review_items WHERE id = %s', (due1,)).fetchone()
                attempts = conn.execute('SELECT count(*) AS c FROM review_attempts').fetchone()['c']
            return row, int(attempts)
        after_row, attempts = _run_as(self.schema_a, _after_one)
        self.assertEqual(attempts, 0)
        self.assertIsNotNone(after_row['snoozed_until'])
        self.assertAlmostEqual((after_row['snoozed_until'] - now).total_seconds(), 86400, delta=5)
        for key in ('due_at', 'interval_days', 'ease', 'reps', 'lapses', 'streak', 'last_grade', 'last_result'):
            self.assertEqual(after_row[key], before_row[key], key)

        def _unsnooze_one():
            return growth_db.unsnooze_review(item_id=due1, now=now)
        one_back = _run_as(self.schema_a, _unsnooze_one)
        self.assertEqual(one_back['updated'], 1)
        self.assertEqual(one_back['summary']['due_now'], 2)

        def _snooze_queue():
            res_q = growth_db.snooze_review(days=3, queue=True, now=now)
            with history_db._connect() as conn:
                rows = {int(r['id']): r for r in conn.execute(
                    'SELECT id, snoozed_until FROM review_items WHERE id = ANY(%s)', ([due1, due2, later, pre],)
                ).fetchall()}
            return res_q, rows
        qres, qrows = _run_as(self.schema_a, _snooze_queue)
        self.assertEqual(qres['updated'], 2)
        self.assertEqual(qres['summary']['due_now'], 0)
        self.assertIsNone(qrows[later]['snoozed_until'])
        self.assertAlmostEqual((qrows[pre]['snoozed_until'] - now).total_seconds(), 86400, delta=5)
        self.assertAlmostEqual((qrows[due2]['snoozed_until'] - now).total_seconds(), 3 * 86400, delta=5)

        def _unsnooze_all():
            return growth_db.unsnooze_review(queue=True, now=now)
        ures = _run_as(self.schema_a, _unsnooze_all)
        self.assertEqual(ures['updated'], 3)
        self.assertEqual(ures['summary']['due_now'], 3)
        self.assertEqual(ures['summary']['total_items'], 4)

        def _item_missing():
            with self.assertRaises(LookupError):
                growth_db.snooze_review(days=1, item_id=999999, now=now)
            with self.assertRaises(ValueError):
                growth_db.snooze_review(days=2, queue=True, now=now)
            with self.assertRaises(ValueError):
                growth_db.snooze_review(days=1, now=now)
            with self.assertRaises(ValueError):
                growth_db.snooze_review(days=1, item_id=due1, queue=True, now=now)
            with self.assertRaises(ValueError):
                growth_db.snooze_review(days=1, queue='yes', now=now)
            with self.assertRaises(ValueError):
                growth_db.snooze_review(days=True, queue=True, now=now)
            with self.assertRaises(ValueError):
                growth_db.unsnooze_review(now=now)
        _run_as(self.schema_a, _item_missing)

        def _tenant_b():
            with self.assertRaises(LookupError):
                growth_db.snooze_review(days=1, item_id=due1, now=now)
            res_b = growth_db.snooze_review(days=1, queue=True, now=now)
            return res_b
        bres = _run_as(self.schema_b, _tenant_b)
        self.assertEqual(bres['updated'], 0)

        def _check_a():
            with history_db._connect() as conn:
                return conn.execute('SELECT snoozed_until FROM review_items WHERE id = %s', (later,)).fetchone()['snoozed_until']
        self.assertIsNone(_run_as(self.schema_a, _check_a))

    def test_access_request_validation_upsert_and_normalization(self):
        email = 'Growth.User+' + uuid.uuid4().hex[:6] + '@' + TEST_EMAIL_DOMAIN
        long_dash = chr(0x2014)

        def _first():
            return growth_db.access_request(
                kind='waitlist', email='  ' + email.upper() + ' ', name=' Ada  Lovelace ',
                note='Please add me ' + long_dash + ' I am learning physics.', source=' Login ',
            )
        rec = _run_as('public', _first)
        self.assertGreater(rec['id'], 0)
        self.assertEqual(rec['kind'], 'waitlist')
        self.assertEqual(rec['email'], email.lower())
        self.assertEqual(rec['name'], 'Ada Lovelace')
        self.assertEqual(rec['note'], 'Please add me - I am learning physics.')
        self.assertEqual(rec['source'], 'login')
        self.assertEqual(rec['status'], 'new')
        self.assertTrue(rec['created_at'])

        def _upsert():
            return growth_db.access_request(kind='waitlist', email=email, name='Ada', note='Updated note', source='login')
        rec2 = _run_as('public', _upsert)
        self.assertEqual(rec2['id'], rec['id'])
        self.assertEqual(rec2['name'], 'Ada')
        self.assertEqual(rec2['note'], 'Updated note')

        def _other_kind():
            return growth_db.access_request(kind='higher_limits', email=email, name='Ada', note='More turns', source='login')
        rec3 = _run_as('public', _other_kind)
        self.assertNotEqual(rec3['id'], rec['id'])
        with history_db._raw_connect('public') as conn:
            count = conn.execute('SELECT count(*) AS c FROM public.access_requests WHERE lower(email) = %s', (email.lower(),)).fetchone()['c']
            self.assertEqual(int(count), 2)

        def _bad():
            bad_cases = [
                {'kind': 'other', 'email': 'a@b.co'},
                {'kind': 'waitlist', 'email': 'not-an-email'},
                {'kind': 'waitlist', 'email': ''},
                {'kind': 'waitlist', 'email': 'a' * 315 + '@b.com'},
                {'kind': 'waitlist', 'email': 'ok@example.com', 'name': 'x' * 121},
                {'kind': 'waitlist', 'email': 'ok@example.com', 'note': 'x' * 501},
            ]
            for case in bad_cases:
                with self.assertRaises(ValueError, msg=repr(case)[:120]):
                    growth_db.access_request(**case)
        _run_as('public', _bad)

    def test_digest_recap_loose_ends_bounds_dedupe_and_merge(self):
        now = _local_noon().astimezone(timezone.utc)

        def _seed():
            with history_db._connect() as conn:
                def ins(title, structured, created, sid='sess-r'):
                    return int(conn.execute(
                        'INSERT INTO session_recaps (session_id, title, transcript, structured, created_at) '
                        'VALUES (%s, %s, %s, %s, %s) RETURNING id',
                        (sid, title, 'recap transcript', history_db._jsonb(structured), created),
                    ).fetchone()['id'])
                r1 = ins('Cell division recap', {
                    'loose_ends': [
                        'Still not sure how mitosis stages connect.',
                        'short',
                        'Still not sure how mitosis stages connect.',
                    ],
                    'decisions': ['We decided to review photosynthesis tomorrow morning.'],
                }, now - timedelta(hours=1), 'sess-r1')
                r2 = ins('Energy recap', {
                    'loose_ends': [
                        'STILL NOT SURE HOW MITOSIS STAGES CONNECT!',
                        'Need to check the Calvin cycle steps.',
                    ],
                    'decisions': ['I will redo the practice quiz on Friday afternoon.'],
                }, now - timedelta(days=1), 'sess-r2')
                ins('Old recap', {'loose_ends': ['This old loose end should never appear.']},
                    now - timedelta(days=20), 'sess-old')
            return r1, r2
        r1, r2 = _run_as(self.schema_a, _seed)

        def _items():
            return growth_db.digest_recap_loose_ends(now=now)
        items = _run_as(self.schema_a, _items)
        self.assertEqual(len(items), 3)
        self.assertEqual({k for k in items[0]}, {'recap_id', 'session_id', 'title', 'text', 'created_at'})
        self.assertEqual(items[0]['recap_id'], r1)
        self.assertEqual(items[0]['session_id'], 'sess-r1')
        self.assertEqual(items[0]['title'], 'Cell division recap')
        self.assertEqual(items[1]['recap_id'], r1)
        self.assertEqual(items[2]['recap_id'], r2)
        texts = [it['text'].lower() for it in items]
        self.assertEqual(len(set(texts)), 3)
        self.assertTrue(all(len(it['text']) >= 12 for it in items))
        self.assertFalse(any('old loose end' in it['text'].lower() for it in items))
        # Max two per recap and overall cap are respected.
        self.assertEqual(sum(1 for it in items if it['recap_id'] == r1), 2)

        def _merged():
            base = {'date': '2026-12-16', 'loose_ends': [
                {'kind': 'unanswered_quiz', 'prompt_preview': 'Existing unanswered check', 'created_at': '2026-12-16T10:00:00+00:00'},
            ]}
            merged = growth_db.merge_digest_recap_loose_ends(base, now=now)
            again = growth_db.merge_digest_recap_loose_ends(merged, now=now)
            full_base = {'loose_ends': [
                {'kind': 'unanswered_quiz', 'prompt_preview': 'One', 'created_at': '2026-12-16T10:00:00+00:00'},
                {'kind': 'unanswered_quiz', 'prompt_preview': 'Two', 'created_at': '2026-12-16T09:00:00+00:00'},
                {'kind': 'unanswered_quiz', 'prompt_preview': 'Three', 'created_at': '2026-12-16T08:00:00+00:00'},
                {'kind': 'unanswered_quiz', 'prompt_preview': 'Four', 'created_at': '2026-12-16T07:00:00+00:00'},
            ]}
            capped = growth_db.merge_digest_recap_loose_ends(full_base, now=now)
            return merged, again, capped
        merged, again, capped = _run_as(self.schema_a, _merged)
        self.assertEqual(len(merged['loose_ends']), 4)
        self.assertEqual(len([x for x in merged['loose_ends'] if x.get('kind') == 'recap_loose_end']), 3)
        self.assertEqual(merged['loose_ends'][0]['recap_id'], r1)
        self.assertTrue(all('prompt_preview' in x and 'recap_id' in x for x in merged['loose_ends'] if x.get('kind') == 'recap_loose_end'))
        self.assertEqual(len(again['loose_ends']), 4)
        self.assertEqual(len(capped['loose_ends']), 5)
        self.assertEqual(len(capped['recap_loose_ends']), 1)

        def _other():
            return growth_db.digest_recap_loose_ends(now=now)
        self.assertEqual(_run_as(self.schema_b, _other), [])


class GrowthRouteTests(GrowthDbBase):
    def test_access_request_route_rate_limit_honeypot_and_generic_body(self):
        h = _FakeHandler('/api/access-request', ip='198.51.100.10')
        email = 'route.' + uuid.uuid4().hex[:6] + '@' + TEST_EMAIL_DOMAIN
        _run_as('public', lambda: feature_growth.handle_public_post(h, '/api/access-request', {
            'kind': 'waitlist', 'email': email, 'name': 'Route Tester', 'note': 'Hello there', 'source': 'login',
            'website': '',
        }))
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1], {'ok': True})
        self.assertNotIn(email, json.dumps(h.sent[1]))
        with history_db._raw_connect('public') as conn:
            row = conn.execute('SELECT * FROM public.access_requests WHERE lower(email) = %s', (email.lower(),)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['source'], 'login')

        hp_email = 'hp.' + uuid.uuid4().hex[:6] + '@' + TEST_EMAIL_DOMAIN
        hp = _FakeHandler('/api/access-request', ip='198.51.100.11')
        _run_as('public', lambda: feature_growth.handle_public_post(hp, '/api/access-request', {
            'kind': 'waitlist', 'email': hp_email, 'website': 'https://spam.example',
        }))
        self.assertEqual(hp.sent[0], 200)
        self.assertEqual(hp.sent[1], {'ok': True})
        with history_db._raw_connect('public') as conn:
            self.assertIsNone(conn.execute('SELECT id FROM public.access_requests WHERE lower(email) = %s', (hp_email.lower(),)).fetchone())

        bad = _FakeHandler('/api/access-request', ip='198.51.100.12')
        _run_as('public', lambda: feature_growth.handle_public_post(bad, '/api/access-request', {
            'kind': 'waitlist', 'email': 'not-an-email',
        }))
        self.assertEqual(bad.sent[0], 400)
        self.assertFalse(bad.sent[1]['ok'])

        feature_growth._reset_access_limits()
        for i in range(5):
            hh = _FakeHandler('/api/access-request', ip='198.51.100.99')
            _run_as('public', lambda hh=hh: feature_growth.handle_public_post(hh, '/api/access-request', {
                'kind': 'waitlist', 'email': 'bad' + str(i),
            }))
            self.assertEqual(hh.sent[0], 400)
        limited = _FakeHandler('/api/access-request', ip='198.51.100.99')
        _run_as('public', lambda: feature_growth.handle_public_post(limited, '/api/access-request', {
            'kind': 'waitlist', 'email': 'another@example.com',
        }))
        self.assertEqual(limited.sent[0], 429)
        self.assertFalse(limited.sent[1]['ok'])
        retry = limited.sent[1]['retry_after']
        self.assertGreater(retry, 0)
        self.assertEqual(limited.extra_headers.get('Retry-After'), str(retry))
        self.assertFalse(feature_growth.handle_public_post(_FakeHandler('/api/other'), '/api/other', {}))
        self.assertFalse(feature_growth.handle_post_json(_FakeHandler('/api/other'), '/api/other', {}))

    def test_get_routes_history_extras_report_and_digest(self):
        now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        seeded = self._seed_week(self.schema_a, now)

        def _get(path):
            h = _FakeHandler(path)
            handled = feature_growth.handle_get(h, path.split('?', 1)[0])
            return handled, h.sent

        def _call(path):
            return _run_as(self.schema_a, lambda: _get(path))
        handled, sent = _call('/api/weekly_review/history?limit=1')
        self.assertTrue(handled)
        self.assertEqual(sent[0], 200)
        self.assertTrue(sent[1]['ok'])
        self.assertEqual(len(sent[1]['reviews']), 1)
        self.assertEqual(sent[1]['meta']['count'], 1)
        self.assertEqual(sent[1]['meta']['limit'], 1)
        self.assertIn('weeks', sent[1]['meta'])

        _, bad = _call('/api/weekly_review/history?limit=abc')
        self.assertEqual(bad[0], 400)
        _, bad2 = _call('/api/weekly_review/history?goal_space_id=abc')
        self.assertEqual(bad2[0], 400)

        handled, extras = _call('/api/weekly_review/extras')
        self.assertTrue(handled)
        self.assertEqual(extras[0], 200)
        self.assertIn('followthrough', extras[1])
        self.assertIn('history', extras[1])
        self.assertEqual(extras[1]['week_start'], history_db._week_start_local().isoformat())
        self.assertIn('focus_sessions', extras[1]['followthrough'])
        self.assertEqual(extras[1]['history']['meta']['count'], 2)

        handled, rep = _call('/api/report/extras?days=7')
        self.assertTrue(handled)
        self.assertEqual(rep[0], 200)
        self.assertEqual(len(rep[1]['daily']), 7)
        self.assertIn('focus_sessions', rep[1]['totals'])
        _, rep_bad = _call('/api/report/extras?days=14')
        self.assertEqual(rep_bad[0], 400)
        _, rep_bad2 = _call('/api/report/extras?days=abc')
        self.assertEqual(rep_bad2[0], 400)
        _, rep_default = _call('/api/report/extras')
        self.assertEqual(rep_default[0], 200)
        self.assertEqual(rep_default[1]['days'], 7)

        handled, dig = _call('/api/digest')
        self.assertTrue(handled)
        self.assertEqual(dig[0], 200)
        self.assertTrue(dig[1]['ok'])
        self.assertIn('todays_three', dig[1])
        self.assertIn('loose_ends', dig[1])
        self.assertIn('recap_loose_ends', dig[1])
        _, dig_bad = _call('/api/digest?date=not-a-date')
        self.assertEqual(dig_bad[0], 400)

        h = _FakeHandler('/api/not-growth')
        self.assertFalse(feature_growth.handle_get(h, '/api/not-growth'))

    def test_post_snooze_and_unsnooze_routes(self):
        now = _local_noon().astimezone(timezone.utc)

        def _seed():
            with history_db._connect() as conn:
                row = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, due_at) VALUES ('gf:route', 'flashcard', 'Route card', %s) RETURNING id",
                    (now - timedelta(hours=1),),
                ).fetchone()
            return int(row['id'])
        item_id = _run_as(self.schema_a, _seed)

        def _post(path, data):
            h = _FakeHandler(path)
            handled = feature_growth.handle_post_json(h, path, data)
            return handled, h.sent
        handled, sent = _run_as(self.schema_a, lambda: _post('/api/review/snooze', {'days': 1, 'item_id': item_id}))
        self.assertTrue(handled)
        self.assertEqual(sent[0], 200)
        self.assertTrue(sent[1]['ok'])
        self.assertEqual(sent[1]['updated'], 1)
        self.assertIn('summary', sent[1])

        _, missing = _run_as(self.schema_a, lambda: _post('/api/review/snooze', {'days': 1, 'item_id': 999999}))
        self.assertEqual(missing[0], 404)
        _, bad_days = _run_as(self.schema_a, lambda: _post('/api/review/snooze', {'days': 2, 'queue': True}))
        self.assertEqual(bad_days[0], 400)
        _, bad_body = _run_as(self.schema_a, lambda: _post('/api/review/snooze', ['nope']))
        self.assertEqual(bad_body[0], 400)
        _, bad_json = _run_as(self.schema_a, lambda: _post('/api/access-request', {'kind': 'waitlist', 'email': 'x'}))
        self.assertEqual(bad_json[0], 400)

        _, uns = _run_as(self.schema_a, lambda: _post('/api/review/unsnooze', {'item_id': item_id}))
        self.assertEqual(uns[0], 200)
        self.assertEqual(uns[1]['updated'], 1)
        _, uns_q = _run_as(self.schema_a, lambda: _post('/api/review/unsnooze', {'queue': True}))
        self.assertEqual(uns_q[0], 200)

    def test_feature_routes_discovers_growth_module(self):
        feature_routes.reset_cache()
        mods = feature_routes._discover()
        names = [getattr(m, '__name__', '') for m in mods]
        self.assertIn('feature_growth', names)
        h = _FakeHandler('/api/report/extras?days=14')
        feature_routes.dispatch_get(h, '/api/report/extras')
        self.assertEqual(h.sent[0], 400)


class GrowthAssetTests(unittest.TestCase):
    def test_login_page_keeps_existing_hooks_and_adds_access_form(self):
        login = (ROOT / 'web' / 'login.html').read_text(encoding='utf-8')
        for needle in ('href="/auth/google"', 'Continue with Google', "name.indexOf('zivo-offline') === 0",
                       'deleteDatabase(name)', "k.indexOf('zivo-offline') === 0", '/api/access-request',
                       'higher_limits', 'waitlist', 'URLSearchParams', '/auth/google?next='):
            self.assertIn(needle, login)
        self.assertNotRegex(login, LONG_DASH_RE)

    def test_growth_script_syntax_and_feature_markers(self):
        js_path = ROOT / 'web' / 'features' / 'growth.js'
        text = js_path.read_text(encoding='utf-8')
        self.assertNotRegex(text, LONG_DASH_RE)
        for marker in ('zfg-starter', 'zfg-sample', 'zfg-quota-banner', 'zfg-usage-pill',
                       'api/account/usage', 'api/weekly_review/history', 'api/weekly_review/extras',
                       'api/report/extras', 'api/review/snooze', 'zivo-starter-dismissed',
                       'zfg-pacing-chip', 'recap_loose_end', 'sample lesson'):
            self.assertIn(marker, text)
        for name in ('feature_growth.py', 'growth_db.py', 'test_growth_features.py'):
            self.assertNotRegex((ROOT / name).read_text(encoding='utf-8'), LONG_DASH_RE, name)
        node = shutil.which('node')
        if not node:
            self.skipTest('node is not installed')
        proc = subprocess.run([node, '--check', str(js_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        login = (ROOT / 'web' / 'login.html').read_text(encoding='utf-8')
        scripts = re.findall(r'<script>(.*?)</script>', login, flags=re.S)
        self.assertTrue(scripts)
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as fh:
            fh.write('\n'.join(scripts))
            tmp = fh.name
        try:
            proc2 = subprocess.run([node, '--check', tmp], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass


if __name__ == '__main__':
    unittest.main()
