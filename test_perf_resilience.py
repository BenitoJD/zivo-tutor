#!/usr/bin/env python3
"""Tests for readiness/degraded-mode contract, gzip web serving, cancel hooks and
frontend resilience wiring (energy guard, lazy vendor, degraded banner, retired offline shell)."""
import gzip
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import diagram_harness as dh
import tutor_app


class _Handler:
    def __init__(self, headers=None):
        self.headers = headers or {}
        self.sent = None
        self.code = None
        self.out_headers = {}
        self.wfile = io.BytesIO()

    def _send(self, code, payload):
        self.sent = (code, payload)

    def send_response(self, code):
        self.code = code

    def send_header(self, k, v):
        self.out_headers[k] = v

    def end_headers(self):
        pass


class ReadinessAndCompressionTests(unittest.TestCase):
    def test_readiness_snapshot_and_api_ready_degraded_then_ready(self):
        with mock.patch.object(tutor_app.history_db, 'health', return_value={'ok': True}), \
             mock.patch.object(tutor_app, 'pi_tutor_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_hint_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_quiz_pack_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_writing_available', return_value=False), \
             mock.patch.object(tutor_app.cloud_speech, 'asr_available', return_value=True), \
             mock.patch.object(tutor_app.cloud_speech, 'tts_available', return_value=True), \
             mock.patch.dict(os.environ, {'ZIVO_WEB_RESEARCH': '0'}):
            snap = tutor_app.readiness_snapshot()
            self.assertFalse(snap['ready'])
            self.assertFalse(snap['ok'])
            self.assertFalse(snap['subsystems']['pi_tutor']['ok'])
            self.assertFalse(snap['subsystems']['pi_diagram']['ok'])
            self.assertFalse(snap['subsystems']['web_research']['ok'])
            self.assertTrue(snap['subsystems']['asr']['ok'])
            self.assertTrue(snap['subsystems']['tts']['ok'])
            self.assertTrue(any('Pi tutor is not ready' in m for m in snap['messages']))
            self.assertIn('Web research is off.', snap['messages'])
            self.assertIn('Diagram illustrator is off.', snap['messages'])
            h = _Handler()
            tutor_app.H.api_ready(h)
            self.assertEqual(h.sent[0], 503)
            self.assertFalse(h.sent[1]['ready'])
        with mock.patch.object(tutor_app.history_db, 'health', return_value={'ok': True}), \
             mock.patch.object(tutor_app, 'pi_tutor_available', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=True), \
             mock.patch.object(tutor_app, 'pi_hint_available', return_value=True), \
             mock.patch.object(tutor_app, 'pi_quiz_pack_available', return_value=True), \
             mock.patch.object(tutor_app, 'pi_writing_available', return_value=True), \
             mock.patch.object(tutor_app.cloud_speech, 'asr_available', return_value=True), \
             mock.patch.object(tutor_app.cloud_speech, 'tts_available', return_value=True), \
             mock.patch.dict(os.environ, {'ZIVO_WEB_RESEARCH': '1', 'ZIVO_PI_DIAGRAM': '1'}):
            h2 = _Handler()
            tutor_app.H.api_ready(h2)
            self.assertEqual(h2.sent[0], 200)
            body = h2.sent[1]
            self.assertTrue(body['ready'])
            self.assertEqual(body['messages'], [])
            self.assertTrue(body['subsystems']['pi_tutor']['ok'])
            self.assertTrue(body['subsystems']['pi_diagram']['ok'])
            self.assertTrue(body['subsystems']['web_research']['ok'])
            self.assertTrue(body['features']['voice'])
        with mock.patch.object(tutor_app.history_db, 'health', side_effect=RuntimeError('db down')), \
             mock.patch.object(tutor_app, 'pi_tutor_available', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=True):
            snap3 = tutor_app.readiness_snapshot()
            self.assertFalse(snap3['ready'])
            self.assertFalse(snap3['subsystems']['database']['ok'])
            self.assertIn('db down', snap3['subsystems']['database']['error'])

    def test_gzip_web_serving_only_for_compressible_text_and_accept_header(self):
        raw = (b'<!doctype html><title>Zivo</title>' + b'x' * 4000)
        fh = _Handler({'Accept-Encoding': 'gzip, deflate'})
        tutor_app.H._send_web_bytes(fh, raw, 'text/html; charset=utf-8', cache='no-cache')
        self.assertEqual(fh.code, 200)
        self.assertEqual(fh.out_headers.get('Content-Encoding'), 'gzip')
        self.assertEqual(fh.out_headers.get('Content-Length'), str(len(fh.wfile.getvalue())))
        self.assertEqual(gzip.decompress(fh.wfile.getvalue()), raw)
        self.assertLess(len(fh.wfile.getvalue()), len(raw))
        plain = _Handler({})
        tutor_app.H._send_web_bytes(plain, raw, 'text/html; charset=utf-8')
        self.assertNotIn('Content-Encoding', plain.out_headers)
        self.assertEqual(plain.wfile.getvalue(), raw)
        png = _Handler({'Accept-Encoding': 'gzip'})
        tutor_app.H._send_web_bytes(png, raw, 'image/png')
        self.assertNotIn('Content-Encoding', png.out_headers)
        self.assertEqual(png.wfile.getvalue(), raw)
        small = _Handler({'Accept-Encoding': 'gzip'})
        tutor_app.H._send_web_bytes(small, b'hi', 'application/javascript')
        self.assertNotIn('Content-Encoding', small.out_headers)


class CancelHookTests(unittest.TestCase):
    def test_chat_cancel_endpoint_and_resilient_turn_propagation(self):
        tid = 'cancel-endpoint-test-1'
        ev = threading.Event()
        with tutor_app.CHAT_CANCEL_LOCK:
            tutor_app.active_chat_cancels[tid] = ev
        h = _Handler()
        tutor_app.H.api_chat_cancel(h, {'turn_id': tid})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['cancelled'])
        self.assertTrue(ev.is_set())
        h2 = _Handler()
        tutor_app.H.api_chat_cancel(h2, {'turn_id': tid})
        self.assertEqual(h2.sent[0], 200)
        # Event already set so still present; unknown id is a calm no-op.
        with tutor_app.CHAT_CANCEL_LOCK:
            tutor_app.active_chat_cancels.pop(tid, None)
        h3 = _Handler()
        tutor_app.H.api_chat_cancel(h3, {'turn_id': tid})
        self.assertFalse(h3.sent[1]['cancelled'])
        h4 = _Handler()
        tutor_app.H.api_chat_cancel(h4, {'turn_id': '../bad id'})
        self.assertEqual(h4.sent[0], 400)
        seen = {}
        def fake_run(sid, msg, **kwargs):
            seen['cancel_event'] = kwargs.get('cancel_event')
            return {'text': 'ok', 'seconds': 0.1}
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run):
            res = tutor_app.run_tutor_turn_resilient('s1', 'hello', thinking='low', cancel_event=ev)
        self.assertEqual(res['text'], 'ok')
        self.assertIs(seen['cancel_event'], ev)

    def test_diagram_cancel_event_and_queued_job_cancel(self):
        ev = threading.Event(); ev.set()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / 'SKILL.md').write_text('skill', encoding='utf-8')
            prompt = td / 'prompt.md'; prompt.write_text('prompt', encoding='utf-8')
            (td / 'pi').write_text('', encoding='utf-8')
            with mock.patch.object(dh, 'PI_BIN', td / 'pi'), mock.patch.object(dh, 'SKILL_DIR', td), \
                 mock.patch.object(dh, 'PROMPT_FILE', prompt), mock.patch.object(dh, 'WORK_ROOT', td / 'work'):
                run = dh._run_pi(td, cancel_event=ev)
                self.assertFalse(run['ok'])
                self.assertTrue(run['cancelled'])
                # generate_diagram also short-circuits immediately on a set cancel event.
                with mock.patch.object(dh, 'pi_available', return_value=True):
                    gen = dh.generate_diagram('Unique cancel question', 'explanation', cancel_event=ev)
                self.assertFalse(gen['ok'])
                self.assertTrue(gen.get('cancelled'))
        import uuid as _uuid
        import job_runner as _jr
        import tenant as _tenant
        import history_db as _h
        cancel_ev = threading.Event()
        jid = _uuid.uuid4().hex
        schema = _tenant.current_schema()
        with _h._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, kind, status, payload, priority, max_attempts, owner_boot, deadline_at) "
                "VALUES (%s, 'diagram', 'pending', '{}'::jsonb, 10, 1, %s, now() + interval '1 hour')",
                (jid, _jr.BOOT_ID),
            )
        h = _Handler()
        tutor_app.H.api_diagram_job_cancel(h, {'id': jid})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['cancelled'])
        row = _jr.get(schema, jid)
        self.assertEqual((row or {}).get('status'), 'cancelled')
        h2 = _Handler()
        tutor_app.H.api_diagram_job_cancel(h2, {'id': 'ffffffffffffffff'})
        self.assertEqual(h2.sent[0], 404)
        # Remove the synthetic terminal row so it does not leak between tests.
        with _h._connect() as conn:
            conn.execute("DELETE FROM jobs WHERE id = %s", (jid,))


class FrontendResilienceWiringTests(unittest.TestCase):
    def test_frontend_resilience_hooks_and_offline_shell_retired(self):
        root = Path(__file__).resolve().parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in ('orb-low-power', 'startOrbLoop', 'orbInView', 'degradedBanner',
                       'zivo-vendor-ready', '/api/ready', '/api/chat/cancel', 'clearOfflineCache',
                       '<script defer src="/vendor/katex/katex.min.js"></script>',
                       '<script defer src="/math.js"></script>', '<script defer src="/upload.js"></script>',
                       'live-edit-btn', 'beginLiveTranscriptEdit', 'currentLiveTranscript',
                       'stopLiveCaptureForEdit', 'currentLiveTranscript(row)'):
            self.assertIn(needle, html, needle)
        for retired in ('offlineBanner', 'offlineGlossaryPanel', 'mergeOfflineGlossaryFrom',
                        'installOfflineFetchCache', "serviceWorker.register('/sw.js'", 'navigator.serviceWorker.ready'):
            self.assertNotIn(retired, html, retired)
        self.assertIn("media=\"print\" onload=\"this.media='all'\"", html)
        self.assertFalse((root / 'web' / 'sw.js').exists())
        self.assertFalse((root / 'web' / 'offline.html').exists())
        self.assertFalse((root / 'web' / 'features' / 'offline_outbox.js').exists())
        loader = (root / 'web' / 'features' / 'loader.js').read_text(encoding='utf-8')
        self.assertNotIn('offline_outbox.js', loader)
        self.assertNotIn('ZivoOffline', loader)
        self.assertIn("data-i18n-aria=\"topbar.searchChats\"", html)
        self.assertIn('/i18n.js', html)
        mathjs = (root / 'web' / 'math.js').read_text(encoding='utf-8')
        upload = (root / 'web' / 'upload.js').read_text(encoding='utf-8')
        self.assertIn('zivo-vendor-ready', mathjs)
        self.assertIn('zivo-vendor-ready', upload)
        self.assertNotIn('applyNode(node)', mathjs[:10])


if __name__ == '__main__':
    unittest.main(verbosity=2)
