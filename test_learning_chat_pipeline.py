#!/usr/bin/env python3
"""End-to-end HTTP integration test for the learning-only chat pipeline.

Verifies that a tutor reply carrying a [[LESSON]] block:
- is stripped from the spoken/visible reply,
- comes back on /api/chat/async as a validated lesson plus learning result,
- is persisted in chat_sessions.metadata.learning_chat keyed by assistant message id,
- is served back by GET /api/learning/state and drives follow-up actions.
"""
import http.client
import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import eta_test_support
import history_db
import tutor_app

LESSON = {
    'objective': 'Explain why ice floats on water',
    'hints': [
        'Think about how tightly water molecules pack',
        'Ice forms an open hydrogen-bond lattice',
        'Open spaces make ice less dense than liquid water',
        'Less dense things float on denser fluids',
    ],
    'cloze': {'before': 'Ice floats because ', 'after': '.', 'answer': 'it is less dense than liquid water'},
    'pretest': {
        'question': 'Which is denser: ice or liquid water?',
        'options': ['Ice', 'Liquid water', 'They are equal'],
        'answer': 1,
        'why': 'Liquid water is denser than ice.',
    },
    'teach_back': {'prompt': 'Explain why ice floats in one minute', 'key_points': ['open lattice', 'less dense']},
    'transfer': {
        'question': 'Why does a sealed bottle of water bulge when it freezes?',
        'answer': 'Ice takes more space than the same mass of liquid water.',
        'key_points': ['more volume', 'less dense'],
    },
    'phrase': 'open cage of water molecules',
    'why': 'The open lattice is the core cause.',
    'hotspots': {'Open lattice': 'Water molecules lock into rings with gaps between them.'},
    'visual': {
        'kind': 'scrub',
        'steps': [
            {'label': 'Open lattice', 'detail': 'Molecules hold each other in open rings.'},
            {'label': 'Lower density', 'detail': 'The gaps make ice less dense than water.'},
        ],
        'predict': {'question': 'What happens to density?', 'options': ['Rises', 'Falls'], 'answer': 1},
    },
}
CAPTION = 'Ice floats because its open hydrogen-bond lattice makes it less dense than liquid water.'
RAW_REPLY = CAPTION + '\n\n[[LESSON]]\n' + json.dumps(LESSON) + '\n[[/LESSON]]'


class LearningChatPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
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
        self.sid = 'learn-pipe-' + self._testMethodName[:24]
        env_patch = mock.patch.dict(os.environ, {"ZIVO_EXTENDED_LEARNING_ACTIONS": "1"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute("UPDATE learner_profile SET prefs = COALESCE(prefs, '{}'::jsonb) - 'learning' WHERE id = 1")

    def tearDown(self):
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        try:
            with history_db._connect() as conn:
                conn.execute('DELETE FROM chat_sessions WHERE id = %s', (self.sid,))
                conn.execute("UPDATE learner_profile SET prefs = COALESCE(prefs, '{}'::jsonb) - 'learning' WHERE id = 1")
                conn.commit()
        except Exception:
            pass

    def _post(self, path, body):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        payload = json.dumps(body).encode('utf-8')
        conn.request('POST', path, body=payload, headers={
            'Content-Type': 'application/json', 'Content-Length': str(len(payload)), 'Connection': 'close',
        })
        resp = conn.getresponse()
        raw = resp.read().decode('utf-8', 'replace')
        conn.close()
        return resp.status, raw

    def _get(self, path):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        conn.request('GET', path, headers={'Connection': 'close'})
        resp = conn.getresponse()
        raw = resp.read().decode('utf-8', 'replace')
        conn.close()
        return resp.status, raw

    def _chat_async(self, body):
        status, raw = self._post('/api/chat/async', body)
        if status != 202:
            return status, raw
        submitted = json.loads(raw)
        job = eta_test_support.wait_job(submitted['job_id'])
        if job.status.value != 'succeeded':
            return 502, json.dumps({'ok': False, 'error': str(job.error or 'chat job failed')})
        response = (job.result or {}).get('response') or {}
        return 200, json.dumps(response)

    def _learning_action_async(self, body):
        status, raw = self._post('/api/learning/action/async', body)
        if status != 202:
            return status, raw
        submitted = json.loads(raw)
        job = eta_test_support.wait_job(submitted['job_id'])
        if job.status.value != 'succeeded':
            return 502, json.dumps({'ok': False, 'error': str(job.error or 'learning action failed')})
        wrapped = job.result or {}
        response = wrapped.get('response') if isinstance(wrapped.get('response'), dict) else wrapped
        return int(wrapped.get('status') or 200), json.dumps(response)

    def test_chat_lesson_block_is_returned_stored_and_served_in_state(self):
        seen = {}

        def fake_run(sid, pi_input, *, thinking, on_progress=None, attachments_file=None,
                     context_file=None, rebuild_context=None, cancel_event=None, **_kwargs):
            seen['sid'] = sid
            seen['pi_input'] = pi_input
            return {'text': RAW_REPLY, 'seconds': 0.2, 'first_sec': 0.05, 'usage': {}, 'cache': None,
                    'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                    'memory_updates': {'profile': {}, 'memories': []}}

        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_async({
                'session_id': self.sid, 'text': 'Why does ice float on water?', 'speak': False,
            })
        self.assertEqual(status, 200, raw[:400])
        body = json.loads(raw)
        self.assertTrue(body.get('ok'))
        # The LESSON block never leaks into the visible or spoken reply.
        self.assertEqual(body.get('reply'), CAPTION)
        self.assertNotIn('[[', body['reply'])
        lesson = body.get('lesson')
        self.assertIsInstance(lesson, dict)
        self.assertEqual(lesson.get('objective'), 'Explain why ice floats on water')
        self.assertEqual(len(lesson.get('hints') or []), 4)
        self.assertEqual((lesson.get('cloze') or {}).get('answer'), 'it is less dense than liquid water')
        self.assertEqual((lesson.get('visual') or {}).get('kind'), 'scrub')
        self.assertEqual((lesson.get('hotspots') or {}).get('Open lattice'), 'Water molecules lock into rings with gaps between them.')
        learning = body.get('learning') or {}
        self.assertIsInstance(learning.get('context_used'), list)
        self.assertTrue(any(r.get('kind') == 'mode' for r in learning.get('context_used') or []))
        mid = body.get('assistant_message_id')
        self.assertTrue(mid)
        # The per-turn private context reached the tutor prompt.
        self.assertIn('[Learning chat - private context', seen.get('pi_input', ''))
        # Lesson is persisted in session metadata keyed by assistant message id.
        meta = (history_db.get_session_meta(self.sid) or {}).get('metadata') or {}
        lc = meta.get('learning_chat') or {}
        stored = (lc.get('lessons') or {}).get(str(mid))
        self.assertIsInstance(stored, dict)
        self.assertEqual(stored.get('objective'), 'Explain why ice floats on water')
        self.assertIn('open cage of water molecules', (lc.get('context_used') is not None) and json.dumps(meta) or '')
        # Stored message content is clean too.
        sess = history_db.get_session_with_messages(self.sid)
        assistant = [m for m in sess['messages'] if m['role'] == 'assistant'][-1]
        self.assertEqual(assistant['content'], CAPTION)

        # GET state returns the lesson map and derived session UI data.
        status, raw = self._get('/api/learning/state?session_id=' + self.sid)
        self.assertEqual(status, 200, raw[:400])
        st = json.loads(raw)
        self.assertTrue(st.get('ok'))
        self.assertIn(str(mid), (st.get('lessons') or {}))
        self.assertEqual((st.get('lessons') or {})[str(mid)].get('objective'), 'Explain why ice floats on water')
        state = st.get('state') or {}
        self.assertIn('spine', state)
        self.assertIn('suggestions', state)
        self.assertIn('prefs', state)
        self.assertEqual(state.get('mode'), 'explain')

        # Actions operate on the same persisted session.
        status, raw = self._learning_action_async({'action': 'set_mode', 'session_id': self.sid, 'mode': 'coach'})
        self.assertEqual(status, 200, raw[:300])
        self.assertEqual((json.loads(raw).get('state') or {}).get('mode'), 'coach')

        status, raw = self._learning_action_async({'action': 'hint_next', 'session_id': self.sid, 'message_id': mid})
        self.assertEqual(status, 200, raw[:300])
        hint = json.loads(raw)
        self.assertTrue(hint.get('ok'))
        self.assertEqual(hint.get('rung'), 'Think about how tightly water molecules pack')
        self.assertEqual(hint.get('index'), 0)
        self.assertEqual(hint.get('level'), 1)
        self.assertEqual(hint.get('total'), 4)

        status, raw = self._learning_action_async({
            'action': 'cloze_check', 'session_id': self.sid, 'message_id': mid,
            'answer': 'it is less dense than liquid water',
        })
        self.assertEqual(status, 200, raw[:300])
        self.assertTrue(json.loads(raw).get('correct'))

        status, raw = self._learning_action_async({'action': 'three_things', 'session_id': self.sid, 'auto': True})
        self.assertEqual(status, 200, raw[:300])
        things_state = json.loads(raw).get('state') or {}
        self.assertIsInstance(things_state.get('three_things'), list)

    def test_learning_mode_and_prefs_show_up_in_next_turn_context(self):
        # Save a mode and prefs through the action route, then verify the next tutor prompt carries them.
        status, raw = self._learning_action_async({'action': 'set_mode', 'session_id': self.sid, 'mode': 'coach'})
        self.assertEqual(status, 200, raw[:300])
        status, raw = self._learning_action_async({
            'action': 'prefs_set', 'session_id': self.sid,
            'prefs': {'straight_talk': True, 'tts_lang': 'en-us'},
        })
        self.assertEqual(status, 200, raw[:300])
        seen = {}

        def fake_run(sid, pi_input, *, thinking, on_progress=None, **_kwargs):
            seen['pi_input'] = pi_input
            return {'text': 'Short caption.', 'seconds': 0.1, 'first_sec': 0.02, 'usage': {}, 'cache': None,
                    'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                    'memory_updates': {'profile': {}, 'memories': []}}

        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_async({
                'session_id': self.sid, 'text': 'Explain density simply.', 'speak': False,
            })
        self.assertEqual(status, 200, raw[:300])
        prompt = seen.get('pi_input', '')
        self.assertIn('[Learning chat - private context', prompt)
        self.assertIn('coach', prompt.lower())
        self.assertIn('straight talk', prompt.lower())
        self.assertNotIn('code-switch', prompt.lower())
        self.assertNotIn('two-lane', prompt.lower())
        self.assertNotIn('hindi', prompt.lower())

    def test_rough_patch_phrase_marks_reply_learning_support(self):
        def fake_run(sid, pi_input, *, thinking, on_progress=None, **_kwargs):
            return {'text': 'That feeling is real. Let us shrink the step.', 'seconds': 0.1, 'first_sec': 0.02,
                    'usage': {}, 'cache': None, 'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                    'memory_updates': {'profile': {}, 'memories': []}}

        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn_resilient', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False):
            status, raw = self._chat_async({
                'session_id': self.sid, 'text': 'I am dumb, I will never get this.', 'speak': False,
            })
        self.assertEqual(status, 200, raw[:300])
        learning = (json.loads(raw).get('learning') or {})
        self.assertTrue((learning.get('rough_patch') or {}).get('active'))


if __name__ == '__main__':
    unittest.main()
