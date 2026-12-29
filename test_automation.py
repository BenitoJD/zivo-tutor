#!/usr/bin/env python3
"""Tests for local events, webhook hooks, SQL playground, diagram-job create API,
Anki JSON export mode and automation event emission points."""
import base64
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import diagram_harness
import eta_test_support
import event_hub
import history_db
import job_service
import sql_playground
import tenant
import tutor_app


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)

    def _send_download(self, code, body, ctype, filename):
        self.sent = (code, body, ctype, filename)


def _turn(raw_reply):
    return {'text': raw_reply, 'seconds': 0.5, 'first_sec': 0.2,
            'usage': {'input': 10, 'output': 20, 'cacheRead': 30, 'cacheWrite': 0,
                      'reasoning': 5, 'totalTokens': 60, 'cost': {'total': 0.0001}},
            'cache': {'input_tokens': 10, 'cache_read_tokens': 30, 'cache_write_tokens': 0,
                      'output_tokens': 20, 'reasoning_tokens': 5, 'total_tokens': 60,
                      'cache_hit_rate': 75.0, 'cost_usd': 0.0001}}


class _CaptureWebhook(BaseHTTPRequestHandler):
    RECEIVED = []

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        n = int(self.headers.get('Content-Length', '0') or 0)
        raw = self.rfile.read(n) if n else b''
        _CaptureWebhook.RECEIVED.append({
            'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()},
            'raw': raw, 'json': json.loads(raw.decode('utf-8')) if raw else None,
        })
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"ok":true}')


class EventHubAndSqlPureTests(unittest.TestCase):
    def test_event_hub_emit_filter_cursor_and_signature(self):
        hub = event_hub.EventHub(maxlen=10)
        e1 = hub.emit('turn_finished', {'session_id': 's1'}, now=1000.0)
        e2 = hub.emit('review_due', {'due_now': 2}, now=1001.0)
        e3 = hub.emit('backup_done', {'backup': 'b.tar.gz'}, now=1002.0)
        self.assertEqual([e1['id'], e2['id'], e3['id']], [1, 2, 3])
        self.assertEqual(e1['created_at'], '1970-01-01T00:16:40+00:00')
        self.assertEqual(hub.cursor(), 3)
        self.assertEqual([e['id'] for e in hub.list(since=1)], [2, 3])
        self.assertEqual([e['id'] for e in hub.list(since=0, names=['review_due'])], [2])
        self.assertEqual([e['id'] for e in hub.list(limit=1)], [1])
        self.assertEqual(len(hub.list()), 3)
        sig = event_hub.build_signature('secret', b'{"x":1}')
        self.assertEqual(len(sig), 64)
        self.assertNotEqual(sig, event_hub.build_signature('other', b'{"x":1}'))
        bad = event_hub.deliver_webhook('', e1)
        self.assertFalse(bad['ok'])
        # Buffer is bounded.
        small = event_hub.EventHub(maxlen=2)
        for i in range(4):
            small.emit('backup_done', {'i': i})
        self.assertEqual([e['data']['i'] for e in small.list()], [2, 3])

    def test_sql_playground_datasets_read_only_and_limits(self):
        ds = sql_playground.list_datasets()
        names = [d['name'] for d in ds]
        self.assertEqual(names, ['school', 'shop', 'library'])
        school = [d for d in ds if d['name'] == 'school'][0]
        self.assertEqual([t['name'] for t in school['tables']], ['courses', 'enrollments', 'students'])
        res = sql_playground.run_query('school', 'SELECT count(*) AS n FROM students')
        self.assertTrue(res['ok'])
        self.assertEqual(res['columns'], ['n'])
        self.assertEqual(res['rows'], [[5]])
        self.assertFalse(res['truncated'])
        joined = sql_playground.run_query('school', 'SELECT s.name, c.title FROM students s JOIN enrollments e ON e.student_id=s.id JOIN courses c ON c.id=e.course_id ORDER BY s.name, c.title', max_rows=3)
        self.assertEqual(joined['row_count'], 3)
        self.assertTrue(joined['truncated'])
        grouped = sql_playground.run_query('shop', 'SELECT category, count(*) AS n FROM products GROUP BY category ORDER BY category')
        self.assertEqual(grouped['rows'], [['bags', 1], ['home', 2], ['stationery', 2]])
        for bad in ('DROP TABLE students', 'INSERT INTO students VALUES (9,\'X\',1,\'Y\')',
                    'UPDATE students SET name=\'X\'', 'ATTACH DATABASE \'/tmp/x.db\' AS x',
                    'PRAGMA table_info(students)', 'SELECT * FROM sqlite_master WHERE 1=0; DROP TABLE students'):
            with self.assertRaises(sql_playground.SqlError, msg=bad):
                sql_playground.run_query('school', bad)
        with self.assertRaises(sql_playground.SqlError):
            sql_playground.run_query('unknown', 'SELECT 1')
        with self.assertRaises(sql_playground.SqlError):
            sql_playground.run_query('school', '   ')
        with self.assertRaises(sql_playground.SqlError):
            sql_playground.run_query('school', 'SELECT nope FROM students')
        # API wrappers.
        h = _FakeHandler()
        tutor_app.H.api_sql_datasets(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(len(h.sent[1]['datasets']), 3)
        h2 = _FakeHandler()
        tutor_app.H.api_sql_run(h2, {'dataset': 'library', 'sql': 'SELECT count(*) AS n FROM books'})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['rows'], [[4]])
        h3 = _FakeHandler()
        tutor_app.H.api_sql_run(h3, {'dataset': 'library', 'sql': 'DELETE FROM books'})
        self.assertEqual(h3.sent[0], 400)
        self.assertIn('read-only', h3.sent[1]['error'].lower())


class AutomationIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        event_hub.HUB.clear()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE webhook_deliveries, webhook_endpoints RESTART IDENTITY')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()
        tutor_app._review_due_last_sig = None
        _CaptureWebhook.RECEIVED.clear()

    def tearDown(self):
        event_hub.HUB.clear()
        try:
            with history_db._connect() as conn:
                conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
                conn.execute('TRUNCATE TABLE webhook_deliveries, webhook_endpoints RESTART IDENTITY')
        except Exception:
            pass

    def test_review_due_event_dedupe_force_and_reset(self):
        summary = {'due_now': 3, 'due_reviews': 2, 'new': 1, 'next_due_at': '2026-12-19T00:00:00+00:00', 'total_items': 7, 'mastered': 1}
        with mock.patch.object(history_db, 'review_summary', return_value=summary), \
             mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
            ev1 = tutor_app.check_review_due_event()
            self.assertIsNotNone(ev1)
            self.assertEqual((ev1['name'], ev1['data']['due_now'], ev1['data']['new']), ('review_due', 3, 1))
            self.assertIsNone(tutor_app.check_review_due_event())
            forced = tutor_app.check_review_due_event(force=True)
            self.assertIsNotNone(forced)
            self.assertEqual(len([e for e in event_hub.HUB.list(names=['review_due'])]), 2)
        with mock.patch.object(history_db, 'review_summary', return_value={'due_now': 0}), \
             mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
            self.assertIsNone(tutor_app.check_review_due_event())
            self.assertIsNone(tutor_app._review_due_last_sig)
        with mock.patch.object(history_db, 'review_summary', return_value={'due_now': 2, 'due_reviews': 2, 'new': 0}), \
             mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
            ev_reset = tutor_app.check_review_due_event()
            self.assertIsNotNone(ev_reset)
            self.assertEqual(ev_reset['data']['due_now'], 2)
        # events API filters and returns cursor.
        h = _FakeHandler('/api/events?since=%d&limit=2&name=review_due' % ev1['id'])
        with mock.patch.object(history_db, 'review_summary', side_effect=RuntimeError('skip')):
            tutor_app.H.api_events(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual([e['id'] for e in h.sent[1]['events']], [forced['id'], ev_reset['id']])
        self.assertGreaterEqual(h.sent[1]['cursor'], ev_reset['id'])
        hb = _FakeHandler('/api/events?since=-1')
        tutor_app.H.api_events(hb)
        self.assertEqual(hb.sent[0], 400)
        hb2 = _FakeHandler('/api/events?limit=0')
        tutor_app.H.api_events(hb2)
        self.assertEqual(hb2.sent[0], 400)

    def test_webhook_crud_delivery_signature_and_backup_event(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), _CaptureWebhook)
        server.daemon_threads = True
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        eta_stop, eta_thread = eta_test_support.start_io_worker(clear_pending=True)
        url = 'http://127.0.0.1:%d/zivo-hook' % port
        try:
            # Validation before HTTP/DB.
            hb = _FakeHandler()
            tutor_app.H.api_hook_create(hb, {'url': 'ftp://example.org/x'})
            self.assertEqual(hb.sent[0], 400)
            hb2 = _FakeHandler()
            tutor_app.H.api_hook_create(hb2, {'url': url, 'events': ['not_an_event']})
            self.assertEqual(hb2.sent[0], 400)
            # Create via API with secret; secret is never echoed, only secret_set.
            h = _FakeHandler()
            tutor_app.H.api_hook_create(h, {'url': url, 'events': ['turn_finished', 'backup_done'], 'secret': 's3cret'})
            self.assertEqual(h.sent[0], 200)
            hook = h.sent[1]['hook']
            self.assertTrue(hook['secret_set'])
            self.assertNotIn('secret', hook)
            self.assertEqual(hook['events'], ['turn_finished', 'backup_done'])
            hl = _FakeHandler()
            tutor_app.H.api_hooks_list(hl)
            self.assertEqual(hl.sent[0], 200)
            self.assertEqual(len(hl.sent[1]['hooks']), 1)
            self.assertIn('turn_finished', hl.sent[1]['events'])
            # Emit event; scheduler drains the outbox and ETA IO delivers with HMAC signature.
            ev = tutor_app.emit_event('turn_finished', {'session_id': 'abc', 'reply_chars': 12})
            self.assertEqual(ev['name'], 'turn_finished')
            from eta.schedules.maintenance import enqueue_due_webhooks_once
            deadline = time.time() + 5.0
            while time.time() < deadline and not _CaptureWebhook.RECEIVED:
                enqueue_due_webhooks_once(limit=10)
                time.sleep(0.05)
            self.assertEqual(len(_CaptureWebhook.RECEIVED), 1)
            got = _CaptureWebhook.RECEIVED[0]
            self.assertEqual(got['path'], '/zivo-hook')
            self.assertEqual(got['json']['name'], 'turn_finished')
            self.assertEqual(got['json']['data'], {'session_id': 'abc', 'reply_chars': 12})
            self.assertEqual(got['headers'].get('x-zivo-event'), 'turn_finished')
            self.assertEqual(got['headers'].get('x-zivo-signature'), event_hub.build_signature('s3cret', got['raw']))
            # Non-matching event is not delivered.
            with mock.patch.object(history_db, 'review_summary', return_value={'due_now': 1, 'due_reviews': 1, 'new': 0}), \
                 mock.patch.object(history_db, 'list_webhooks_with_secrets', side_effect=history_db.list_webhooks_with_secrets):
                tutor_app.emit_event('review_due', {'due_now': 1})
            time.sleep(0.25)
            self.assertEqual(len(_CaptureWebhook.RECEIVED), 1)
            # Test endpoint delivers synchronous test event.
            ht = _FakeHandler()
            tutor_app.H.api_hook_test(ht, {'webhook_id': hook['id']})
            self.assertEqual(ht.sent[0], 200)
            self.assertTrue(ht.sent[1]['delivered'])
            self.assertEqual(_CaptureWebhook.RECEIVED[-1]['json']['name'], 'test')
            self.assertEqual(_CaptureWebhook.RECEIVED[-1]['json']['data'], {'message': 'Zivo webhook test'})
            # Update disables the hook (then emit gets no new delivery); delete removes it.
            hu = _FakeHandler()
            tutor_app.H.api_hook_update(hu, int(hook['id']), {'enabled': False})
            self.assertEqual(hu.sent[0], 200)
            self.assertFalse(hu.sent[1]['hook']['enabled'])
            before = len(_CaptureWebhook.RECEIVED)
            tutor_app.emit_event('backup_done', {'backup': 'x.tar.gz'})
            time.sleep(0.25)
            self.assertEqual(len(_CaptureWebhook.RECEIVED), before)
            hd = _FakeHandler()
            tutor_app.H.api_hook_delete(hd, int(hook['id']))
            self.assertEqual(hd.sent[0], 200)
            hd2 = _FakeHandler()
            tutor_app.H.api_hook_delete(hd2, int(hook['id']))
            self.assertEqual(hd2.sent[0], 404)
            # backup_done event emitted by /api/data/backup.
            event_hub.HUB.clear()
            with mock.patch.object(history_db, 'write_backup', return_value={'name': 'zivo-b.tar.gz', 'bytes': 99, 'counts': {'sessions': 1}, 'created_at': 'now'}), \
                 mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
                hbk = _FakeHandler()
                tutor_app.H.api_data_backup(hbk)
            self.assertEqual(hbk.sent[0], 200)
            evs = event_hub.HUB.list(names=['backup_done'])
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0]['data']['backup'], 'zivo-b.tar.gz')
        finally:
            eta_test_support.stop_io_worker(eta_stop, eta_thread)
            server.shutdown()
            server.server_close()
            th.join(timeout=2)

    def test_api_chat_and_diagram_jobs_emit_events(self):
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Plants use light.')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')), \
             mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
            tutor_app.H.api_chat(h, {'session_id': 'event-chat-1', 'text': 'How do plants eat?', 'speak': False})
        self.assertEqual(h.sent[0], 200)
        evs = event_hub.HUB.list(names=['turn_finished'])
        self.assertEqual(len(evs), 1)
        data = evs[0]['data']
        self.assertEqual(data['session_id'], 'event-chat-1')
        self.assertEqual(data['assistant_message_id'], h.sent[1]['assistant_message_id'])
        self.assertGreater(data['reply_chars'], 0)
        self.assertFalse(data['has_quiz'])
        # Diagram job create endpoint + diagram_finished event.
        hc = _FakeHandler()
        with mock.patch.object(tutor_app, 'start_diagram_job', return_value='job-created-1') as sj:
            tutor_app.H.api_diagram_job_create(hc, {'question': 'Why?', 'explanation': 'Because.'})
        self.assertEqual(hc.sent[0], 200)
        self.assertEqual(hc.sent[1]['job_id'], 'job-created-1')
        self.assertEqual(sj.call_args[0][0], 'Why?')
        hcb = _FakeHandler()
        tutor_app.H.api_diagram_job_create(hcb, {'question': '', 'explanation': 'x'})
        self.assertEqual(hcb.sent[0], 400)
        # Real native ETA DAG with mocked illustrator emits diagram_finished.
        good_svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                    '<title>Flow</title><desc>Simple flow</desc>'
                    '<rect x="4" y="4" width="92" height="92"/></svg>')

        def fake_run(workdir, **_kw):
            (Path(workdir) / 'diagram.svg').write_text(good_svg, encoding='utf-8')
            return {'cancelled': False, 'timed_out': False, 'returncode': 0, 'elapsed': 0.1, 'events': 1}

        stop, threads = eta_test_support.start_workers(clear_pending=False)
        try:
            with mock.patch.object(diagram_harness, '_diagram_cache_get', return_value=None), \
                 mock.patch.object(diagram_harness, '_diagram_cache_put'), \
                 mock.patch.object(diagram_harness, 'pi_available', return_value=True), \
                 mock.patch.object(diagram_harness, '_run_pi', side_effect=fake_run), \
                 mock.patch.object(diagram_harness, 'check_svg_quality', return_value={'status': 'pass', 'errors': []}), \
                 mock.patch('learning_blocks.validate_diagram', side_effect=lambda s: (s, None)), \
                 mock.patch.object(history_db, 'list_webhooks_with_secrets', return_value=[]):
                jid = tutor_app.start_diagram_job('Why?', 'Because.', None, None, 'raw', 'ev-diag-sess')
                deadline = time.time() + 5.0
                job = None
                while time.time() < deadline:
                    job = job_service.get(tenant.current_schema(), jid)
                    if job and job.get('status') in ('ready', 'failed', 'cancelled'):
                        break
                    time.sleep(0.02)
        finally:
            eta_test_support.stop_workers(stop, threads)
        self.assertEqual((job or {}).get('status'), 'ready', job)
        devs = event_hub.HUB.list(names=['diagram_finished'])
        self.assertTrue(any(e['data'].get('job_id') == jid and e['data'].get('status') == 'ready' for e in devs))

    def test_anki_json_export_mode(self):
        h = _FakeHandler('/api/export/anki?format=tsv&json=1&scope=all')
        with mock.patch.object(history_db, 'export_anki_items', return_value=[{'front': 'F', 'back': 'B'}]), \
             mock.patch.object(tutor_app.study_kit, 'build_tsv', return_value='front\tback\n'):
            tutor_app.H.api_export_anki(h)
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['format'], 'tsv')
        self.assertEqual(body['filename'], 'zivo-anki-all.tsv')
        self.assertEqual(base64.b64decode(body['content_b64']), b'front\tback\n')
        self.assertEqual(body['bytes'], len(b'front\tback\n'))
        # Normal download path stays binary/text download.
        h2 = _FakeHandler('/api/export/anki?format=tsv&scope=all')
        with mock.patch.object(history_db, 'export_anki_items', return_value=[]), \
             mock.patch.object(tutor_app.study_kit, 'build_tsv', return_value='a\tb\n'):
            tutor_app.H.api_export_anki(h2)
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1], 'a\tb\n')


if __name__ == '__main__':
    unittest.main(verbosity=2)
