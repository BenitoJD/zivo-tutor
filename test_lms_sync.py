#!/usr/bin/env python3
"""Tests for Workstream G LMS sync, deadlines and busy-block ICS import."""
import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_g'

import feature_integrations
import history_db
import lms_sync
import tenant

SCHEMA_L = 'u_0000000000000011'
SCHEMA_M = 'u_0000000000000012'
CLEAN_TABLES = (
    'lms_events', 'lms_feeds', 'busy_blocks', 'event_marks', 'exam_sessions',
    'exam_items', 'learner_profile',
)


class FakeHandler:
    def __init__(self, path='/', auth_via='cookie'):
        self.path = path
        self._auth_via = auth_via
        self.headers = {}
        self.sent = None

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body, extra_headers or {})

    def _current_user(self):
        return {'sub': 'sub-l', 'email': 'l@example.com'}

    def _quota_gate(self, kind, amount=1):
        return True


def _ics(events):
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Test//Zivo Test//EN']
    for ev in events:
        lines.append('BEGIN:VEVENT')
        if ev.get('uid'):
            lines.append('UID:' + ev['uid'])
        lines.append('DTSTART' + ev.get('start_params', '') + ':' + ev['start'])
        if ev.get('end'):
            lines.append('DTEND' + ev.get('end_params', '') + ':' + ev['end'])
        if ev.get('summary'):
            lines.append('SUMMARY:' + ev['summary'])
        if ev.get('description'):
            lines.append('DESCRIPTION:' + ev['description'])
        if ev.get('location'):
            lines.append('LOCATION:' + ev['location'])
        lines.append('END:VEVENT')
    lines.append('END:VCALENDAR')
    return '\r\n'.join(lines) + '\r\n'


class BusyIcsPureTests(unittest.TestCase):
    SAMPLE = _ics([
        {'uid': 'busy-1', 'start': '20261220T090000Z', 'end': '20261220T100000Z',
         'summary': 'Secret class title', 'description': 'secret notes', 'location': 'Room 9'},
        {'uid': 'busy-2', 'start': '20261221', 'start_params': ';VALUE=DATE', 'summary': 'Holiday title'},
        {'start': '20261222T080000Z', 'summary': 'No uid and no end'},
        {'uid': 'busy-tz', 'start': '20261223T090000', 'start_params': ';TZID=America/New_York',
         'end': '20261223T100000', 'end_params': ';TZID=America/New_York', 'summary': 'TZ event'},
    ])

    def test_parse_busy_ics_drops_titles_and_normalizes(self):
        blocks = lms_sync.parse_busy_ics(self.SAMPLE)
        self.assertEqual(len(blocks), 4)
        by_uid = {b['uid']: b for b in blocks}
        for block in blocks:
            self.assertEqual(set(block.keys()), {'uid', 'starts_at', 'ends_at', 'all_day'})
            self.assertIsInstance(block['starts_at'], datetime)
            self.assertIsInstance(block['ends_at'], datetime)
            self.assertEqual(block['starts_at'].utcoffset(), timedelta(0))
            self.assertEqual(block['ends_at'].utcoffset(), timedelta(0))
        self.assertEqual(by_uid['busy-1']['starts_at'], datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(by_uid['busy-1']['ends_at'], datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc))
        self.assertFalse(by_uid['busy-1']['all_day'])
        self.assertEqual(by_uid['busy-2']['starts_at'], datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(by_uid['busy-2']['ends_at'], datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc))
        self.assertTrue(by_uid['busy-2']['all_day'])
        hashed_uid = [u for u in by_uid if u.startswith('busy-')][0]
        derived = [b for b in blocks if b['uid'] not in ('busy-1', 'busy-2', 'busy-tz')]
        self.assertEqual(len(derived), 1)
        self.assertTrue(derived[0]['uid'].startswith('busy-') or len(derived[0]['uid']) == 24)
        self.assertTrue(derived[0]['uid'].startswith('busy-'))
        self.assertEqual(derived[0]['ends_at'] - derived[0]['starts_at'], timedelta(minutes=30))
        self.assertEqual(by_uid['busy-tz']['starts_at'], datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc))
        self.assertNotIn('Secret class title', json.dumps(blocks, default=str))
        self.assertNotIn('secret notes', json.dumps(blocks, default=str))
        self.assertNotIn('Room 9', json.dumps(blocks, default=str))
        self.assertTrue(hashed_uid)

    def test_parse_busy_ics_duplicates_and_invalid(self):
        dup = _ics([
            {'uid': 'same', 'start': '20261220T090000Z', 'end': '20261220T100000Z', 'summary': 'One'},
            {'uid': 'same', 'start': '20261220T110000Z', 'end': '20261220T120000Z', 'summary': 'Two'},
        ])
        blocks = lms_sync.parse_busy_ics(dup)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]['starts_at'], datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc))
        for bad in ('', '   ', 'not a calendar', 'BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n', None, 123):
            with self.assertRaises(ValueError, msg=repr(bad)):
                lms_sync.parse_busy_ics(bad)
        with self.assertRaises(lms_sync.IcsTooLargeError):
            lms_sync.parse_busy_ics(self.SAMPLE + (' ' * (lms_sync.MAX_BUSY_ICS_BYTES + 1)))


class LmsDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        history_db.ensure_user_schema(SCHEMA_L)
        history_db.ensure_user_schema(SCHEMA_M)
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'ZIVO_LMS_SYNC_INTERVAL': '10800'}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for schema in (SCHEMA_L, SCHEMA_M):
            with history_db._raw_connect(schema) as conn:
                conn.execute('TRUNCATE TABLE ' + ', '.join(CLEAN_TABLES) + ' RESTART IDENTITY CASCADE')
        tenant.activate(SCHEMA_L, None)
        self.addCleanup(lambda: tenant.reset(tenant.activate('public', None)))

    def _sync(self, feed_id):
        with history_db._connect() as conn:
            return lms_sync.sync_feed(conn, feed_id)

    def test_sync_feed_add_move_remove_304_and_empty(self):
        feed = history_db.add_lms_feed('Class', 'https://example.edu/cal.ics')
        self.assertEqual(feed['event_count'], 0)
        ics1 = _ics([
            {'uid': 'e1', 'start': '20270301T090000Z', 'end': '20270301T100000Z',
             'summary': 'Essay', 'description': 'Bring draft', 'location': 'Room 1'},
            {'uid': 'e2', 'start': '20270302T100000Z', 'summary': 'Quiz'},
            {'uid': 'e3', 'start': '20270303', 'start_params': ';VALUE=DATE', 'summary': 'Holiday'},
        ])
        mock_fetch = mock.Mock(return_value={'ok': True, 'status': 200, 'text': ics1, 'etag': 'W/"1"',
                                              'final_url': feed['id'], 'error': ''})
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', mock_fetch):
            res = self._sync(feed['id'])
        self.assertTrue(res['ok'])
        self.assertFalse(res.get('not_modified', False))
        self.assertEqual(len(res['added']), 3)
        self.assertEqual(res['moved'], [])
        self.assertEqual(res['removed'], [])
        self.assertEqual(len(res['events']), 3)
        mock_fetch.assert_called_once_with('https://example.edu/cal.ics', etag=None)
        expected_keys = {'id', 'feed_id', 'feed_name', 'uid', 'title', 'starts_at', 'ends_at',
                         'all_day', 'description', 'location'}
        for ev in res['events']:
            self.assertEqual(set(ev.keys()), expected_keys)
            self.assertEqual(ev['feed_name'], 'Class')
            self.assertEqual(ev['feed_id'], feed['id'])
        by_uid = {e['uid']: e for e in res['events']}
        self.assertEqual(by_uid['e1']['title'], 'Essay')
        self.assertEqual(by_uid['e1']['description'], 'Bring draft')
        self.assertEqual(by_uid['e1']['location'], 'Room 1')
        self.assertFalse(by_uid['e1']['all_day'])
        self.assertEqual(by_uid['e2']['starts_at'], '2027-03-02T10:00:00+00:00')
        self.assertTrue(by_uid['e3']['all_day'])
        self.assertTrue(by_uid['e3']['starts_at'].startswith('2027-03-03'))
        f = res['feed']
        self.assertEqual(f['event_count'], 3)
        self.assertEqual(f['etag'], 'W/"1"')
        self.assertEqual(f['last_status'], 'ok')
        self.assertEqual(f['failure_count'], 0)
        self.assertEqual(f['last_error'], '')
        self.assertIsNotNone(f['last_fetched_at'])
        self.assertIsNotNone(f['next_fetch_at'])
        self.assertNotIn('secret', json.dumps(f))
        with history_db._raw_connect(SCHEMA_L) as conn:
            cnt = conn.execute('SELECT count(*) AS c FROM lms_events WHERE feed_id = %s', (feed['id'],)).fetchone()['c']
        self.assertEqual(cnt, 3)

        # 304 not modified preserves events and etag.
        mock_304 = mock.Mock(return_value={'ok': True, 'status': 304, 'text': '', 'etag': 'W/"1"',
                                            'final_url': 'https://example.edu/cal.ics', 'error': ''})
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', mock_304):
            res304 = self._sync(feed['id'])
        self.assertTrue(res304['ok'])
        self.assertTrue(res304['not_modified'])
        self.assertEqual(len(res304['events']), 3)
        self.assertEqual(res304['added'], [])
        self.assertEqual(res304['moved'], [])
        self.assertEqual(res304['removed'], [])
        self.assertEqual(res304['feed']['last_status'], 'not_modified')
        self.assertEqual(res304['feed']['etag'], 'W/"1"')
        mock_304.assert_called_once_with('https://example.edu/cal.ics', etag='W/"1"')

        # Update: e1 same, e2 moved, e4 added, e3 removed.
        ics2 = _ics([
            {'uid': 'e1', 'start': '20270301T090000Z', 'end': '20270301T100000Z', 'summary': 'Essay'},
            {'uid': 'e2', 'start': '20270302T110000Z', 'summary': 'Quiz moved'},
            {'uid': 'e4', 'start': '20270304T120000Z', 'end': '20270304T130000Z', 'summary': 'Lab'},
        ])
        mock2 = mock.Mock(return_value={'ok': True, 'status': 200, 'text': ics2, 'etag': 'W/"2"',
                                         'final_url': 'https://example.edu/cal.ics', 'error': ''})
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', mock2):
            res2 = self._sync(feed['id'])
        self.assertTrue(res2['ok'])
        self.assertEqual([e['uid'] for e in res2['added']], ['e4'])
        self.assertEqual([e['uid'] for e in res2['removed']], ['e3'])
        self.assertEqual([e['uid'] for e in res2['moved']], ['e2'])
        moved = res2['moved'][0]
        self.assertEqual(moved['starts_at'], '2027-03-02T11:00:00+00:00')
        self.assertTrue(moved['previous_starts_at'].startswith('2027-03-02T10:00:00'))
        self.assertEqual(len(res2['events']), 3)
        self.assertEqual(res2['feed']['etag'], 'W/"2"')
        self.assertEqual(res2['feed']['event_count'], 3)
        mock2.assert_called_once_with('https://example.edu/cal.ics', etag='W/"1"')
        with history_db._raw_connect(SCHEMA_L) as conn:
            uids = [r['uid'] for r in conn.execute('SELECT uid FROM lms_events WHERE feed_id = %s ORDER BY uid',
                                                   (feed['id'],)).fetchall()]
        self.assertEqual(uids, ['e1', 'e2', 'e4'])

        # Empty calendar removes all events.
        empty = _ics([])
        mock3 = mock.Mock(return_value={'ok': True, 'status': 200, 'text': empty, 'etag': 'W/"3"',
                                         'final_url': 'https://example.edu/cal.ics', 'error': ''})
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', mock3):
            res3 = self._sync(feed['id'])
        self.assertTrue(res3['ok'])
        self.assertEqual(res3['events'], [])
        self.assertEqual(sorted(e['uid'] for e in res3['removed']), ['e1', 'e2', 'e4'])
        self.assertEqual(res3['feed']['event_count'], 0)
        self.assertIsNone(self._sync(999999))
        self.assertIsNone(self._sync('nope'))

    def test_sync_feed_failure_backoff_and_recovery(self):
        feed = history_db.add_lms_feed('Class', 'https://example.edu/cal.ics')
        ics1 = _ics([{'uid': 'e1', 'start': '20270301T090000Z', 'end': '20270301T100000Z', 'summary': 'Essay'}])
        ok_fetch = {'ok': True, 'status': 200, 'text': ics1, 'etag': 'W/"a"',
                    'final_url': 'https://example.edu/cal.ics', 'error': ''}
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=ok_fetch):
            first = self._sync(feed['id'])
        self.assertTrue(first['ok'])
        fail = {'ok': False, 'status': 0, 'text': '', 'etag': None,
                'final_url': 'https://example.edu/cal.ics', 'error': 'boom'}
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=fail):
            r1 = self._sync(feed['id'])
        self.assertFalse(r1['ok'])
        self.assertEqual(r1['error'], 'boom')
        self.assertEqual(len(r1['events']), 1)
        self.assertEqual(r1['added'], [])
        self.assertEqual(r1['moved'], [])
        self.assertEqual(r1['removed'], [])
        self.assertEqual(r1['feed']['failure_count'], 1)
        self.assertEqual(r1['feed']['last_error'], 'boom')
        self.assertTrue(r1['feed']['last_status'].startswith('error:'))
        self.assertEqual(r1['feed']['etag'], 'W/"a"')
        with history_db._raw_connect(SCHEMA_L) as conn:
            delta1 = float(conn.execute(
                'SELECT extract(epoch FROM next_fetch_at - now()) AS d FROM lms_feeds WHERE id = %s',
                (feed['id'],)).fetchone()['d'])
        self.assertTrue(1190 <= delta1 <= 1210, delta1)
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=fail):
            r2 = self._sync(feed['id'])
        self.assertEqual(r2['feed']['failure_count'], 2)
        with history_db._raw_connect(SCHEMA_L) as conn:
            delta2 = float(conn.execute(
                'SELECT extract(epoch FROM next_fetch_at - now()) AS d FROM lms_feeds WHERE id = %s',
                (feed['id'],)).fetchone()['d'])
        self.assertTrue(2390 <= delta2 <= 2410, delta2)
        # Backoff cap at 6 hours.
        with history_db._raw_connect(SCHEMA_L) as conn:
            conn.execute('UPDATE lms_feeds SET failure_count = 20 WHERE id = %s', (feed['id'],))
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=fail):
            rcap = self._sync(feed['id'])
        self.assertEqual(rcap['feed']['failure_count'], 21)
        with history_db._raw_connect(SCHEMA_L) as conn:
            deltacap = float(conn.execute(
                'SELECT extract(epoch FROM next_fetch_at - now()) AS d FROM lms_feeds WHERE id = %s',
                (feed['id'],)).fetchone()['d'])
        self.assertTrue(21400 <= deltacap <= 21601, deltacap)
        # Recovery resets failure_count and uses the sync interval.
        ics2 = _ics([{'uid': 'e2', 'start': '20270305T090000Z', 'summary': 'New'}])
        recover = {'ok': True, 'status': 200, 'text': ics2, 'etag': 'W/"b"',
                   'final_url': 'https://example.edu/cal.ics', 'error': ''}
        with mock.patch.dict(os.environ, {'ZIVO_LMS_SYNC_INTERVAL': '1200'}, clear=False), \
             mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=recover):
            rr = self._sync(feed['id'])
        self.assertTrue(rr['ok'])
        self.assertEqual(rr['feed']['failure_count'], 0)
        self.assertEqual(rr['feed']['last_error'], '')
        self.assertEqual(rr['feed']['last_status'], 'ok')
        self.assertEqual(rr['feed']['etag'], 'W/"b"')
        self.assertEqual([e['uid'] for e in rr['added']], ['e2'])
        self.assertEqual([e['uid'] for e in rr['removed']], ['e1'])
        with history_db._raw_connect(SCHEMA_L) as conn:
            deltaok = float(conn.execute(
                'SELECT extract(epoch FROM next_fetch_at - now()) AS d FROM lms_feeds WHERE id = %s',
                (feed['id'],)).fetchone()['d'])
        self.assertTrue(1190 <= deltaok <= 1210, deltaok)

    def test_sync_route(self):
        feed = history_db.add_lms_feed('Class', 'https://example.edu/cal.ics')
        ics1 = _ics([{'uid': 'e1', 'start': '20270301T090000Z', 'summary': 'Essay'}])
        ret = {'ok': True, 'status': 200, 'text': ics1, 'etag': 'W/"r"',
               'final_url': 'https://example.edu/cal.ics', 'error': ''}
        h = FakeHandler('/api/lms/feeds/%d/sync' % feed['id'])
        with mock.patch.object(lms_sync.feed_fetch, 'fetch_feed_text', return_value=ret):
            handled = feature_integrations.handle_post_json(h, '/api/lms/feeds/%d/sync' % feed['id'], {})
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['ok'])
        self.assertEqual(len(h.sent[1]['events']), 1)
        self.assertEqual(len(h.sent[1]['added']), 1)
        h404 = FakeHandler('/api/lms/feeds/999999/sync')
        self.assertTrue(feature_integrations.handle_post_json(h404, '/api/lms/feeds/999999/sync', {}))
        self.assertEqual(h404.sent[0], 404)
        self.assertFalse(feature_integrations.handle_post_json(FakeHandler(), '/api/not-a-route', {}))

    def test_upcoming_deadlines(self):
        feed = history_db.add_lms_feed('Canvas', 'https://example.edu/canvas.ics')
        with history_db._raw_connect(SCHEMA_L) as conn:
            for uid, title, start_sql, end_sql, all_day in [
                ('past', 'Past deadline', "now() - interval '1 day'", "now() - interval '1 day'", False),
                ('soon', 'Soon deadline', "now() + interval '2 days'", "now() + interval '2 days'", False),
                ('later', 'Later deadline', "now() + interval '20 days'", "now() + interval '20 days'", False),
                ('nextmonth', 'Next month', "now() + interval '30 days'", "now() + interval '30 days'", False),
                ('allday', 'All day soon', "date_trunc('day', now()) + interval '1 day'", "date_trunc('day', now()) + interval '2 days'", True),
            ]:
                conn.execute(
                    'INSERT INTO lms_events (feed_id, uid, title, starts_at, ends_at, all_day) '
                    'VALUES (%s, %s, %s, ' + start_sql + ', ' + end_sql + ', %s)',
                    (feed['id'], uid, title, all_day),
                )
            for title, status, deadline_sql in [
                ('Mock one', 'active', "now() + interval '1 day'"),
                ('Mock two', 'active', "now() + interval '5 days'"),
                ('Submitted exam', 'submitted', "now() + interval '1 hour'"),
                ('Expired exam', 'active', "now() - interval '1 day'"),
            ]:
                conn.execute(
                    'INSERT INTO exam_sessions (title, status, deadline_at) VALUES (%s, %s, ' + deadline_sql + ')',
                    (title, status),
                )
        items = lms_sync.upcoming_deadlines(days=14, limit=10)
        titles = [i['title'] for i in items]
        self.assertIn('Mock one', titles)
        self.assertIn('Soon deadline', titles)
        self.assertIn('All day soon', titles)
        self.assertIn('Mock two', titles)
        self.assertNotIn('Past deadline', titles)
        self.assertNotIn('Later deadline', titles)
        self.assertNotIn('Next month', titles)
        self.assertNotIn('Submitted exam', titles)
        self.assertNotIn('Expired exam', titles)
        dues = [i['due_at'] for i in items]
        self.assertEqual(dues, sorted(dues))
        by_title = {i['title']: i for i in items}
        self.assertEqual(by_title['Mock one']['kind'], 'exam')
        self.assertEqual(by_title['Mock one']['source'], 'exam')
        self.assertEqual(by_title['Soon deadline']['kind'], 'lms')
        self.assertEqual(by_title['Soon deadline']['source'], 'lms')
        self.assertEqual(by_title['Soon deadline']['feed_name'], 'Canvas')
        self.assertTrue(by_title['All day soon']['all_day'])
        self.assertEqual(lms_sync.upcoming_deadlines(days=14, limit=2), items[:2])
        fewer = lms_sync.upcoming_deadlines(days=3, limit=10)
        self.assertNotIn('Mock two', [i['title'] for i in fewer])
        self.assertIn('Soon deadline', [i['title'] for i in fewer])
        # Schema argument works even when the active tenant is different.
        tenant.activate('public', None)
        same = lms_sync.upcoming_deadlines(schema=SCHEMA_L, days=14, limit=10)
        self.assertEqual([i['title'] for i in same], titles)
        with self.assertRaises(ValueError):
            lms_sync.upcoming_deadlines(schema='bad schema!')

    def test_fire_due_deadlines_dedupe_timezone_and_allday(self):
        history_db.update_learner_profile({'prefs': {'timezone': 'Asia/Kolkata'}})
        feed = history_db.add_lms_feed('Canvas', 'https://example.edu/canvas.ics')
        fixed_now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        with history_db._raw_connect(SCHEMA_L) as conn:
            rows = [
                ('due1', 'Due soon', datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc), False),
                ('far', 'Far away', datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc), False),
                ('allday', 'All day today', datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc), True),
            ]
            for uid, title, starts, all_day in rows:
                conn.execute(
                    'INSERT INTO lms_events (feed_id, uid, title, starts_at, all_day) VALUES (%s, %s, %s, %s, %s)',
                    (feed['id'], uid, title, starts, all_day),
                )
        emitted = []
        with history_db._connect() as conn:
            fired = lms_sync.fire_due_deadlines(
                conn, emit=lambda name, payload, key: emitted.append((name, payload, key)), now=fixed_now)
        self.assertEqual({p['uid'] for p in fired}, {'due1', 'allday'})
        self.assertEqual(len(emitted), 2)
        by_uid = {p['uid']: p for p in fired}
        self.assertEqual(by_uid['due1']['due_at'], '2026-12-21T12:00:00+00:00')
        # 23:59 Asia/Kolkata on 2026-12-21 is 18:29 UTC.
        self.assertEqual(by_uid['allday']['due_at'], '2026-12-21T18:29:00+00:00')
        self.assertIn('due1|2026-12-21T12:00:00+00:00', by_uid['due1']['dedupe_key'])
        with history_db._connect() as conn:
            again = lms_sync.fire_due_deadlines(conn, emit=lambda *a: emitted.append(a), now=fixed_now)
            marks = conn.execute('SELECT kind, dedupe_key FROM event_marks ORDER BY dedupe_key').fetchall()
        self.assertEqual(again, [])
        self.assertEqual(len(marks), 2)

    def test_busy_routes_import_list_clear_validation_and_isolation(self):
        now = datetime.now(timezone.utc)
        e1s = (now + timedelta(days=1)).strftime('%Y%m%dT%H%M%SZ')
        e1e = (now + timedelta(days=1, hours=1)).strftime('%Y%m%dT%H%M%SZ')
        e2 = (now + timedelta(days=2)).strftime('%Y%m%d')
        e3s = (now + timedelta(days=60)).strftime('%Y%m%dT%H%M%SZ')
        e3e = (now + timedelta(days=60, hours=1)).strftime('%Y%m%dT%H%M%SZ')
        ics_text = _ics([
            {'uid': 'up1', 'start': e1s, 'end': e1e, 'summary': 'Private class'},
            {'uid': 'up2', 'start': e2, 'start_params': ';VALUE=DATE', 'summary': 'Private all day'},
            {'uid': 'far', 'start': e3s, 'end': e3e, 'summary': 'Far event'},
        ])
        h = FakeHandler('/api/calendar/busy')
        handled = feature_integrations.handle_post_json(h, '/api/calendar/busy', {'ics': ics_text})
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['imported'], 3)
        self.assertEqual(h.sent[1]['count'], 3)
        hg = FakeHandler('/api/calendar/busy?days=30')
        self.assertTrue(feature_integrations.handle_get(hg, '/api/calendar/busy'))
        self.assertEqual(hg.sent[0], 200)
        self.assertEqual(hg.sent[1]['count'], 2)
        self.assertEqual(len(hg.sent[1]['blocks']), 2)
        for block in hg.sent[1]['blocks']:
            self.assertNotIn('title', block)
            self.assertNotIn('summary', block)
            self.assertNotIn('description', block)
            self.assertEqual(set(block.keys()), {'id', 'uid', 'starts_at', 'ends_at', 'all_day', 'source'})
            self.assertEqual(block['source'], 'ics_import')
        # Invalid payloads.
        hbad = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_post_json(hbad, '/api/calendar/busy', {})
        self.assertEqual(hbad.sent[0], 400)
        hbad2 = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_post_json(hbad2, '/api/calendar/busy', {'ics': 'not a calendar'})
        self.assertEqual(hbad2.sent[0], 400)
        hbad3 = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_post_json(hbad3, '/api/calendar/busy', {'ics': 'BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n'})
        self.assertEqual(hbad3.sent[0], 400)
        hbig = FakeHandler('/api/calendar/busy')
        big = 'BEGIN:VCALENDAR\r\n' + ('A' * (lms_sync.MAX_BUSY_ICS_BYTES + 100))
        feature_integrations.handle_post_json(hbig, '/api/calendar/busy', {'ics': big})
        self.assertEqual(hbig.sent[0], 413)
        self.assertEqual(hbig.sent[1]['error_code'], 'too_large')
        hdays = FakeHandler('/api/calendar/busy?days=0')
        feature_integrations.handle_get(hdays, '/api/calendar/busy')
        self.assertEqual(hdays.sent[0], 400)
        hdays2 = FakeHandler('/api/calendar/busy?days=abc')
        feature_integrations.handle_get(hdays2, '/api/calendar/busy')
        self.assertEqual(hdays2.sent[0], 400)
        # Tenant isolation: schema M sees no blocks and cannot clear schema L's blocks.
        tenant.activate(SCHEMA_M, None)
        hm = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_get(hm, '/api/calendar/busy')
        self.assertEqual(hm.sent[0], 200)
        self.assertEqual(hm.sent[1]['count'], 0)
        hmd = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_delete(hmd, '/api/calendar/busy')
        self.assertEqual(hmd.sent[0], 200)
        self.assertEqual(hmd.sent[1]['deleted'], 0)
        # Schema L still has its blocks and can clear them.
        tenant.activate(SCHEMA_L, None)
        hd = FakeHandler('/api/calendar/busy')
        self.assertTrue(feature_integrations.handle_delete(hd, '/api/calendar/busy'))
        self.assertEqual(hd.sent[0], 200)
        self.assertEqual(hd.sent[1]['deleted'], 3)
        self.assertTrue(hd.sent[1]['cleared'])
        hg2 = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_get(hg2, '/api/calendar/busy')
        self.assertEqual(hg2.sent[1]['count'], 0)
        # Re-import replaces stale ICS blocks rather than duplicating them.
        h2 = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_post_json(h2, '/api/calendar/busy', {'ics': ics_text})
        self.assertEqual(h2.sent[1]['count'], 3)
        ics_small = _ics([{'uid': 'only', 'start': e1s, 'end': e1e, 'summary': 'Only'}])
        h3 = FakeHandler('/api/calendar/busy')
        feature_integrations.handle_post_json(h3, '/api/calendar/busy', {'ics': ics_small})
        self.assertEqual(h3.sent[1]['imported'], 1)
        self.assertEqual(h3.sent[1]['count'], 1)
        self.assertFalse(feature_integrations.handle_get(FakeHandler(), '/api/not-a-busy-route'))
        self.assertFalse(feature_integrations.handle_delete(FakeHandler(), '/api/not-a-busy-route'))


if __name__ == '__main__':
    unittest.main()
