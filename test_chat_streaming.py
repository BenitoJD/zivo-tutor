#!/usr/bin/env python3
"""Unit and HTTP integration tests for streamed chat replies (SSE)."""
import http.client
import json
import os
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import eta_test_support
import history_db
import tutor_app
from learning_blocks import FALLBACK_FOLLOWUPS

QUIZ = {
    'question': 'Why does air scatter blue light more than red light?',
    'options': [
        'Blue light has a shorter wavelength, so it scatters more strongly.',
        'Blue light travels faster than red light.',
        'Air absorbs red light and re-emits blue light.',
        'The Sun only sends blue light toward Earth.',
    ],
    'answer': 0,
    'explanation': 'Shorter wavelengths scatter more strongly in air, which is why the sky looks blue.',
}
CAPTION = 'The sky looks blue because air scatters short blue light.'
RAW_REPLY = CAPTION + '\n\n[[QUIZ]]\n' + json.dumps(QUIZ, ensure_ascii=False) + '\n[[/QUIZ]]'


class StreamTextTests(unittest.TestCase):
    def test_partial_markers_and_blocks_never_leak_into_visible_text(self):
        em_dash = chr(0x2014)
        cases = [
            ('The idea is simple' + em_dash + 'really.', 'The idea is simple - really.'),
            ('Visible answer.\n[[QU', 'Visible answer.'),
            ('Visible answer.\n[[QUIZ]]\n{"question":"half', 'Visible answer.'),
            ('Visible answer.\n[[DIAGRAM]]\n<svg xmlns="http://www.w3.org/2000/svg"><rect x="0"', 'Visible answer.'),
            ('Visible answer.\n[[STUDY]]\n{"blocks":[{"type":"terms"', 'Visible answer.'),
            ('Visible answer.\n[[FO', 'Visible answer.'),
            ('Visible answer.\n[[/FOLL', 'Visible answer.'),
            ('Visible answer.\n[[FOLLOWUP]]\n{"questions":["What next?"', 'Visible answer.'),
            ('Visible answer.\n[[QUIZ] broken', 'Visible answer.'),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw[:24]):
                out = tutor_app._visible_stream_text(raw)
                self.assertEqual(out, expected)
                self.assertNotIn('[[', out)
                self.assertNotIn('FOLLOWUP', out)
                self.assertNotIn(em_dash, out)

    def test_partial_text_keeps_normal_brackets_and_strips_citation_tokens(self):
        out = tutor_app._visible_stream_text('The list uses [a, b] and a note [S1:P2].')
        self.assertEqual(out, 'The list uses [a, b] and a note.')
        self.assertEqual(tutor_app._visible_stream_text(''), '')
        self.assertEqual(tutor_app._visible_stream_text('  Plain text  '), 'Plain text')


class ChatStreamHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        os.environ['ZIVO_LISTEN_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), tutor_app.H)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.eta_stop, cls.eta_thread = eta_test_support.start_io_worker(clear_pending=True)

    @classmethod
    def tearDownClass(cls):
        eta_test_support.stop_io_worker(cls.eta_stop, cls.eta_thread)
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.sid = 'stream-chat-' + self._testMethodName[:28]
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
        with history_db._raw_connect('public') as conn:
            conn.execute('DELETE FROM public.chat_turn_events')
        self.cleanup_ids = [self.sid]

    def tearDown(self):
        if self.cleanup_ids:
            for sid in set(self.cleanup_ids):
                with tutor_app.SESS_LOCK:
                    tutor_app.sessions.pop(sid, None)
            try:
                with history_db._connect() as conn:
                    for sid in set(self.cleanup_ids):
                        conn.execute('DELETE FROM chat_sessions WHERE id = %s', (sid,))
                    conn.commit()
            except Exception:
                pass

    def _submit(self, body):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        payload = json.dumps(body).encode('utf-8')
        conn.request('POST', '/api/chat/async', body=payload, headers={
            'Content-Type': 'application/json', 'Content-Length': str(len(payload)),
            'Connection': 'close',
        })
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
        conn.close()
        return status, raw

    def _open_stream(self, body):
        status, raw = self._submit(body)
        if status != 202:
            raise AssertionError('expected 202, got %s: %r' % (status, raw[:300]))
        submitted = json.loads(raw.decode('utf-8'))
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        conn.request('GET', submitted.get('stream_url') or ('/api/chat/events?turn_id=' + submitted['turn_id']),
                     headers={'Connection': 'close'})
        return conn, conn.getresponse(), submitted

    def _chat_json(self, body):
        status, raw = self._submit(body)
        if status != 202:
            return status, raw
        submitted = json.loads(raw.decode('utf-8'))
        job = eta_test_support.wait_job(submitted['job_id'])
        if job.status.value != 'succeeded':
            return 502, json.dumps({'ok': False, 'error': str(job.error or 'chat job failed')}).encode('utf-8')
        result = job.result or {}
        response = result.get('response') or {}
        return int(result.get('status') or 200), json.dumps(response).encode('utf-8')

    def _fake_turn_factory(self, timing):
        chunks = []
        raw = RAW_REPLY
        for i in range(0, len(raw), 7):
            chunks.append(raw[i:i + 7])

        def fake_run(sid, pi_input, *, thinking, on_progress=None, attachments_file=None,
                     context_file=None, rebuild_context=None, cancel_event=None, **_kwargs):
            if on_progress:
                on_progress({'type': 'phase', 'phase': 'thinking'})
                on_progress({'type': 'thinking', 'delta': 'Checking how air scatters light.'})
                on_progress({'type': 'answer', 'chars': 14, 'delta': 'Let me check. '})
                on_progress({'type': 'answer', 'chars': 0, 'delta': '', 'reset': True})
                on_progress({'type': 'phase', 'phase': 'writing'})
                for i, chunk in enumerate(chunks):
                    on_progress({'type': 'answer', 'chars': len(chunk), 'delta': chunk})
                    if i == 4:
                        time.sleep(0.28)
            timing['finished'] = time.time()
            return {'text': raw, 'seconds': 0.4, 'first_sec': 0.05, 'usage': {}, 'cache': None,
                    'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                    'memory_updates': {'profile': {}, 'memories': []}}

        return fake_run

    def test_stream_endpoint_emits_visible_progress_before_final_structured_payload(self):
        timing = {}
        seen = {}
        fake_run = self._fake_turn_factory(timing)

        def spy_run(*args, **kwargs):
            seen['sid'] = args[0]
            return fake_run(*args, **kwargs)

        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=spy_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            conn, resp, _submitted = self._open_stream({
                'session_id': self.sid, 'text': 'Why is the sky blue?', 'speak': False,
                'stream': True, 'turn_id': 'stream-turn-1',
            })
            try:
                self.assertEqual(resp.status, 200)
                self.assertIn('text/event-stream', resp.getheader('Content-Type', ''))
                self.assertIn('no-transform', resp.getheader('Cache-Control', ''))
                self.assertEqual(resp.getheader('X-Accel-Buffering'), 'no')
                events = []
                event_name = ''
                data_lines = []
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    text = line.decode('utf-8', 'replace').rstrip('\r\n')
                    if text.startswith('event:'):
                        event_name = text[6:].strip()
                    elif text.startswith('data:'):
                        data_lines.append(text[5:].lstrip())
                    elif text == '':
                        if event_name:
                            events.append((time.time(), event_name, json.loads('\n'.join(data_lines) or '{}')))
                        event_name = ''
                        data_lines = []
            finally:
                conn.close()

        self.assertEqual(seen.get('sid'), self.sid)
        names = [name for _at, name, _payload in events]
        self.assertIn('queued', names)
        self.assertIn('meta', names)
        self.assertIn('phase', names)
        self.assertIn('answer', names)
        self.assertEqual(names[-1], 'done')
        answers = [(at, payload) for at, name, payload in events if name == 'answer']
        visible_answers = [(at, payload) for at, payload in answers if payload.get('text')]
        self.assertTrue(visible_answers)
        self.assertTrue(any(payload.get('reset') and payload.get('text') == '' for _at, payload in answers))
        # Nothing raw from the QUIZ block or a partial marker reached the live answer.
        for _at, payload in answers:
            text = payload.get('text') or ''
            self.assertNotIn('[[', text)
            self.assertNotIn('QUIZ', text)
            self.assertNotIn('"question"', text)
        final_stream_text = visible_answers[-1][1]['text']
        self.assertEqual(final_stream_text, CAPTION)
        self.assertNotIn('Let me check', final_stream_text)
        # The caption started arriving while the Pi turn was still running.
        caption_at = next(at for at, payload in visible_answers if CAPTION.startswith(payload['text'][:12]) and payload['text'].startswith('The sky'))
        self.assertLess(caption_at, timing['finished'] - 0.08,
                        'expected streamed answer before the turn finished')
        done = [payload for _at, name, payload in events if name == 'done'][-1]
        self.assertTrue(done['ok'])
        self.assertEqual(done['reply'], CAPTION)
        self.assertEqual(done['quiz']['question'], QUIZ['question'])
        self.assertEqual(sorted(done['quiz']['options']), sorted(QUIZ['options']))
        self.assertEqual(done['quiz']['options'][done['quiz']['answer']], QUIZ['options'][QUIZ['answer']])
        self.assertTrue(done['assistant_message_id'])
        self.assertEqual(done['session_id'], self.sid)
        stored = history_db.get_session_with_messages(self.sid)
        assistant = [m for m in stored['messages'] if m['role'] == 'assistant'][-1]
        self.assertEqual(assistant['content'], CAPTION)
        self.assertEqual(assistant['quiz'], done['quiz'])
        self.assertEqual(done['followups'], list(FALLBACK_FOLLOWUPS))
        self.assertEqual(assistant['followups'], list(FALLBACK_FOLLOWUPS))

    def test_stream_errors_arrive_as_sse_error_events_not_corrupt_frames(self):
        def stalled(*args, **kwargs):
            raise RuntimeError('Pi tutor stalled: timed out waiting for the model (first; ZIVO_TUTOR_FIRST_TIMEOUT=60s)')

        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=stalled), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            conn, resp, _submitted = self._open_stream({
                'session_id': self.sid, 'text': 'Explain gravity.', 'speak': False,
                'stream': True, 'turn_id': 'stream-stall-1',
            })
            try:
                self.assertEqual(resp.status, 200)
                raw = resp.read().decode('utf-8', 'replace')
            finally:
                conn.close()
        parsed = []
        event_name = ''
        data_lines = []
        for line in raw.splitlines():
            if line.startswith('event:'):
                event_name = line[6:].strip()
            elif line.startswith('data:'):
                data_lines.append(line[5:].lstrip())
            elif line == '':
                if event_name:
                    parsed.append((event_name, json.loads('\n'.join(data_lines) or '{}')))
                event_name = ''
                data_lines = []
        names = [name for name, _payload in parsed]
        self.assertIn('queued', names)
        self.assertIn('meta', names)
        self.assertEqual(names[-1], 'error')
        error = parsed[-1][1]
        self.assertEqual(error['status'], 504)
        self.assertEqual(error['payload']['error_code'], 'tutor_timeout')
        self.assertTrue(error['payload']['retryable'])

    def test_without_stream_flag_chat_remains_plain_json(self):
        fake_run = self._fake_turn_factory({})
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_json({
                'session_id': self.sid, 'text': 'Why is the sky blue?', 'speak': False,
            })
            self.assertEqual(status, 200)
            payload = json.loads(raw.decode('utf-8'))
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['reply'], CAPTION)
        self.assertEqual(payload['quiz']['question'], QUIZ['question'])
        self.assertEqual(sorted(payload['quiz']['options']), sorted(QUIZ['options']))
        self.assertEqual(payload['quiz']['options'][payload['quiz']['answer']], QUIZ['options'][QUIZ['answer']])
        self.assertEqual(payload['followups'], list(FALLBACK_FOLLOWUPS))

    def test_chat_reply_followup_block_roundtrips_in_response_history_and_replay(self):
        questions = ['How does chlorophyll absorb light?', 'What limits the rate of photosynthesis?', 'How is photosynthesis linked to respiration?']
        raw = CAPTION + '\n\n[[FOLLOWUP]]\n' + json.dumps({'questions': questions}) + '\n[[/FOLLOWUP]]'
        fake_run = lambda *args, **kwargs: {
            'text': raw, 'seconds': 0.2, 'first_sec': 0.05, 'usage': {}, 'cache': None,
            'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
            'memory_updates': {'profile': {}, 'memories': []},
        }
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0', 'ZIVO_ANSWER_CACHE': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=fake_run) as run, \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_json({
                'session_id': self.sid, 'text': 'How does photosynthesis work?', 'speak': False,
                'turn_id': 'stream-follow-turn-1',
            })
            payload = json.loads(raw.decode('utf-8'))
            self.assertEqual(status, 200)
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['reply'], CAPTION)
        self.assertEqual(payload['followups'], questions)
        self.assertNotIn('FOLLOWUP', payload['reply'])
        self.assertNotIn('[[', payload['reply'])
        self.assertEqual(run.call_count, 1)
        stored = history_db.get_session_with_messages(self.sid)
        assistant = [m for m in stored['messages'] if m['role'] == 'assistant'][-1]
        self.assertEqual(assistant['followups'], questions)
        self.assertEqual(assistant['content'], CAPTION)
        # Idempotent retry returns the stored followups without asking Pi again.
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0', 'ZIVO_ANSWER_CACHE': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=AssertionError('replay should not run Pi')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_json({
                'session_id': self.sid, 'text': 'How does photosynthesis work?', 'speak': False,
                'turn_id': 'stream-follow-turn-1',
            })
            replay_payload = json.loads(raw.decode('utf-8'))
            self.assertEqual(status, 200)
        self.assertTrue(replay_payload.get('replay'))
        self.assertEqual(replay_payload['followups'], questions)
        self.assertEqual(replay_payload['reply'], CAPTION)
        self.assertEqual(replay_payload['assistant_message_id'], payload['assistant_message_id'])
        stored2 = history_db.get_session_with_messages(self.sid)
        self.assertEqual(len(stored2['messages']), 2)


if __name__ == '__main__':
    unittest.main()
