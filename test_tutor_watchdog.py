#!/usr/bin/env python3
"""Regression tests for stalled turn recovery: Pi watchdogs, 504 payload and Stop UI."""
import os
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db
import tutor_app
import tutor_harness

ROOT = Path(__file__).resolve().parent


class _FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


class StalledTurnTests(unittest.TestCase):
    def setUp(self):
        self.sid = 'stall-chat-test-1'
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs.pop('stall-turn-1', None)

    def tearDown(self):
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs.pop('stall-turn-1', None)
        try:
            history_db.delete_session(self.sid)
        except Exception:
            pass

    def test_stalled_turn_returns_retryable_504_without_saving_or_tts(self):
        h = _FakeHandler()
        stall = RuntimeError('Pi tutor stalled: timed out waiting for the model (no model response for 60s; ZIVO_TUTOR_FIRST_TIMEOUT=60)')
        self.assertTrue(tutor_app.is_tutor_stall_error(stall))
        self.assertFalse(tutor_app.is_tutor_stall_error('connection refused'))
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=stall), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('no TTS on stall')):
            tutor_app.H.api_chat(h, {'session_id': self.sid, 'text': 'Explain why ice floats.', 'turn_id': 'stall-turn-1', 'speak': False})
        code, body = h.sent
        self.assertEqual(code, 504)
        self.assertFalse(body['ok'])
        self.assertEqual(body['error_code'], 'tutor_timeout')
        self.assertTrue(body['retryable'])
        self.assertIn('took too long', body['error'])
        self.assertIn('Nothing was saved', body['error'])
        self.assertIsNone(history_db.get_session_with_messages(self.sid))
        with tutor_app.SESS_LOCK:
            self.assertEqual(tutor_app.sessions[self.sid]['turn'], 0)
        with tutor_app.PROGRESS_LOCK:
            p = tutor_app.progress_jobs['stall-turn-1']
            self.assertTrue(p['done'])
            self.assertEqual(p['phase'], 'error')
            self.assertIn('stalled', p['error'].lower())

    def test_worker_timeout_limits_are_documented_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ('ZIVO_TUTOR_FIRST_TIMEOUT', 'ZIVO_TUTOR_IDLE_TIMEOUT', 'ZIVO_TUTOR_TIMEOUT'):
                os.environ.pop(key, None)
            self.assertEqual(tutor_harness.tutor_watchdog_limits(), (60.0, 120.0, 600.0))
        with mock.patch.dict(os.environ, {'ZIVO_TUTOR_FIRST_TIMEOUT': '9', 'ZIVO_TUTOR_IDLE_TIMEOUT': '0', 'ZIVO_TUTOR_TIMEOUT': '120'}):
            self.assertEqual(tutor_harness.tutor_watchdog_limits(), (9.0, 0.0, 120.0))

    def test_failed_turn_resets_pi_session_so_next_turn_works(self):
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=RuntimeError('Pi tutor turn failed: provider boom')), \
             mock.patch.object(tutor_app, 'delete_pi_session', return_value=1) as reset:
            with self.assertRaises(RuntimeError):
                tutor_app.H.api_chat(h, {'session_id': self.sid, 'text': 'Explain tides.', 'turn_id': 'stall-turn-1', 'speak': False})
        reset.assert_called_with(self.sid)
        self.assertIsNone(history_db.get_session_with_messages(self.sid))
        with tutor_app.SESS_LOCK:
            self.assertEqual(tutor_app.sessions[self.sid]['turn'], 0)

    def test_progress_poll_touches_active_trace_without_keeping_expired_done_traces(self):
        tid = 'touch-progress-1'
        tutor_app._start_progress(tid)
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs[tid]['updated'] = time.time() - (tutor_app.PROGRESS_TTL_SEC - 20)
        h = _FakeHandler()
        h.path = '/api/progress?id=' + tid
        tutor_app.H.api_progress(h)
        self.assertEqual(h.sent[0], 200)
        with tutor_app.PROGRESS_LOCK:
            self.assertGreater(tutor_app.progress_jobs[tid]['updated'], time.time() - 5)
        tutor_app._finish_progress(tid)
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs[tid]['updated'] = time.time() - tutor_app.PROGRESS_TTL_SEC - 5
            tutor_app._prune_progress()
            self.assertNotIn(tid, tutor_app.progress_jobs)


class StopAndTimeoutUiContractTests(unittest.TestCase):
    def test_chat_stop_button_and_timeout_restore_contract(self):
        html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in (
            'id="chatStopBtn"',
            'class="send chat-stop"',
            'aria-label="Stop replying"',
            '.composer .send.chat-stop{display:none!important}',
            'body[data-state="thinking"]:not(.voice-open) .composer .send.chat-stop:not(:disabled){display:grid!important}',
            "if (chatStopBtn) chatStopBtn.disabled = !(state === 'thinking' && !voiceMode);",
            "sendBtn.addEventListener('click', submitFromInput);",
            "if (chatStopBtn) chatStopBtn.addEventListener('click'",
            "stopActiveWork();",
            "err.errorCode = (j && j.error_code) || '';",
            "err.status = respStatus;",
            "err.retryable = j.retryable === true || respStatus === 408 || (respStatus >= 500 && respStatus <= 599);",
            "if (e && e.errorCode === 'tutor_timeout')",
            "input.value = payload.text;",
            "if (state === 'thinking') { try { setState('idle'); } catch (err) {} }",
            "let historyOpenSeq = 0;",
            "const requestEpoch = ++historyOpenSeq;",
            "if (requestEpoch !== historyOpenSeq) return;",
            "Zivo took too long to reply. Nothing was saved. Your question is back in the box, ready to send again.",
        ):
            self.assertIn(needle, html, needle)
        retry_js = (ROOT / 'web' / 'features' / 'retry.js').read_text(encoding='utf-8')
        self.assertIn('function isRetryable(turnId, outcome)', retry_js)
        self.assertIn('if (outcome && outcome.retryable) return true;', retry_js)
        self.assertIn('isRetryable(record.turnId, outcome)', retry_js)


if __name__ == '__main__':
    unittest.main(verbosity=2)
