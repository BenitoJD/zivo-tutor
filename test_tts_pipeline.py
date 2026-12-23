#!/usr/bin/env python3
"""Sentence TTS pipeline tests: part endpoint, quota-aware cache charging, passages."""
import base64
import os
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_c'

import cloud_speech
import feature_voice
import history_db
import tenant
import tts_cache


def wav_b64(samples=240):
    data = b'\x00\x00' * samples
    hdr = (b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE' + b'fmt ' +
           struct.pack('<IHHIIHH', 16, 1, 1, 16000, 32000, 2, 16) + b'data' + struct.pack('<I', len(data)))
    return base64.b64encode(hdr + data).decode('ascii')


class FakeHandler:
    def __init__(self, path='/', allow_quota=True):
        self.path = path
        self.sent = None
        self.headers = {}
        self.rfile = None
        self.allow_quota = allow_quota
        self.quota_calls = []

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body)

    def _quota_gate(self, kind, amount=1):
        self.quota_calls.append((kind, amount))
        if not self.allow_quota:
            self.sent = (429, {'ok': False, 'error': 'quota exceeded'})
            return False
        return True


class TtsPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        tenant.activate('public', None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
        self.tmp = tempfile.TemporaryDirectory(prefix='zivo_tts_pipe_')
        self.env = mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _saved_message(self):
        saved = history_db.save_turn('tts-part-chat', 'Question', 'Dr. Rao paid 3.50 dollars. Next one! Third?')
        return saved['assistant_message_id']

    def _fake_synth(self, calls, cached_only=False):
        def fake(text, speed=1.0, **kwargs):
            calls.append((text, speed, kwargs))
            voice = kwargs.get('voice') or 'Mia'
            lang = kwargs.get('lang') or 'en-us'
            effective = cloud_speech.voice_for(voice, lang)
            key = tts_cache.cache_key(text, speed, voice=effective)
            prior = tts_cache.get_cached(key)
            if prior:
                return {'audio_b64': prior['audio_b64'], 'secs': 0.001, 'adur': prior.get('duration') or 1.2,
                        'timing': prior.get('speech_timing'), 'cached': True, 'key': key}
            wav = wav_b64()
            tts_cache.put_cached(key, wav, text=text, speed=speed, duration=1.2, voice=voice)
            return {'audio_b64': wav, 'secs': 0.05, 'adur': 1.2, 'timing': None, 'cached': False, 'key': key}
        return fake

    def test_split_text_sentences_and_key_flight(self):
        self.assertEqual(tts_cache.split_text_sentences('Dr. Rao paid 3.50 dollars. Next one!'),
                         ['Dr. Rao paid 3.50 dollars.', 'Next one!'])
        order = []
        barrier = threading.Event()
        started = threading.Event()

        def worker():
            with tts_cache.key_flight('shared-key'):
                order.append('a-start')
                started.set()
                barrier.wait(timeout=2)
                order.append('a-end')

        t = threading.Thread(target=worker)
        t.start()
        started.wait(timeout=2)
        with tts_cache.key_flight('shared-key'):
            order.append('b-start')
        barrier.set()
        t.join(timeout=2)
        self.assertEqual(order, ['a-start', 'a-end', 'b-start'])
        # Other keys do not block on the first key.
        with tts_cache.key_flight('other-key'):
            pass

    def test_part_endpoint_shapes_errors_and_cache_quota(self):
        mid = self._saved_message()
        calls = []
        import tutor_app
        with mock.patch.object(tutor_app, 'synthesize_cached', side_effect=self._fake_synth(calls)):
            h = FakeHandler('/api/tts?part=0&message_id=%d&speed=1&voice=Mia&lang=en-us' % mid)
            self.assertTrue(feature_voice.handle_get(h, '/api/tts'))
            self.assertEqual(h.sent[0], 200)
            body = h.sent[1]
            self.assertTrue(body['ok'])
            self.assertEqual(body['part'], 0)
            self.assertEqual(body['part_count'], 3)
            self.assertEqual(body['text'], 'Dr. Rao paid 3.50 dollars.')
            self.assertTrue(body['audio_b64'])
            self.assertIn('secs', body); self.assertIn('adur', body)
            self.assertIn('timing', body); self.assertTrue(body['key'])
            self.assertEqual(h.quota_calls, [('tts_chars', len('Dr. Rao paid 3.50 dollars.'))])
            # Second request for the same part is a cache hit and charges zero.
            h2 = FakeHandler('/api/tts?part=0&message_id=%d&speed=1&voice=Mia&lang=en-us' % mid)
            self.assertTrue(feature_voice.handle_get(h2, '/api/tts'))
            self.assertEqual(h2.sent[0], 200)
            self.assertEqual(h2.quota_calls, [])
            # Part 1 is a distinct sentence and charges once.
            h3 = FakeHandler('/api/tts?part=1&message_id=%d&speed=1&voice=Mia&lang=en-us' % mid)
            self.assertTrue(feature_voice.handle_get(h3, '/api/tts'))
            self.assertEqual(h3.sent[0], 200)
            self.assertEqual(h3.sent[1]['text'], 'Next one!')
            self.assertEqual(h3.sent[1]['part_count'], 3)
            self.assertEqual(len(h3.quota_calls), 1)
            # Out of range part is 404 with bounds.
            h4 = FakeHandler('/api/tts?part=9&message_id=%d' % mid)
            self.assertTrue(feature_voice.handle_get(h4, '/api/tts'))
            self.assertEqual(h4.sent[0], 404)
            self.assertEqual(h4.sent[1]['part_count'], 3)
            # Malformed part and message id are 400.
            h5 = FakeHandler('/api/tts?part=-1&message_id=%d' % mid)
            self.assertTrue(feature_voice.handle_get(h5, '/api/tts'))
            self.assertEqual(h5.sent[0], 400)
            h6 = FakeHandler('/api/tts?part=abc&message_id=%d' % mid)
            self.assertTrue(feature_voice.handle_get(h6, '/api/tts'))
            self.assertEqual(h6.sent[0], 400)
            h7 = FakeHandler('/api/tts?part=0&message_id=999999')
            self.assertTrue(feature_voice.handle_get(h7, '/api/tts'))
            self.assertEqual(h7.sent[0], 404)
            # session:message form validates the session prefix.
            sid = history_db.get_message_for_tts(mid)['session_id']
            h8 = FakeHandler('/api/tts?part=2&message_id=%s:%d' % (sid, mid))
            self.assertTrue(feature_voice.handle_get(h8, '/api/tts'))
            self.assertEqual(h8.sent[0], 200)
            self.assertEqual(h8.sent[1]['text'], 'Third?')
            h9 = FakeHandler('/api/tts?part=0&message_id=wrongsid:%d' % mid)
            self.assertTrue(feature_voice.handle_get(h9, '/api/tts'))
            self.assertEqual(h9.sent[0], 404)
            # No part parameter means the legacy GET route handles it.
            hn = FakeHandler('/api/tts?message_id=%d' % mid)
            self.assertFalse(feature_voice.handle_get(hn, '/api/tts'))
        # Quota denial sends the gate response and never synthesizes.
        with mock.patch.object(tutor_app, 'synthesize_cached', side_effect=AssertionError('should not run')):
            hq = FakeHandler('/api/tts?part=0&message_id=%d&speed=2' % mid, allow_quota=False)
            self.assertTrue(feature_voice.handle_get(hq, '/api/tts'))
            self.assertEqual(hq.sent[0], 429)

    def test_part_synthesis_failure_is_503(self):
        mid = self._saved_message()
        import tutor_app
        with mock.patch.object(tutor_app, 'synthesize_cached', side_effect=RuntimeError('tts offline')):
            h = FakeHandler('/api/tts?part=0&message_id=%d&voice=Dean&lang=en-us' % mid)
            self.assertTrue(feature_voice.handle_get(h, '/api/tts'))
            self.assertEqual(h.sent[0], 503)
            self.assertIn('Voice synthesis unavailable', h.sent[1]['error'])

    def test_reading_passages_interception_requires_language(self):
        h = FakeHandler('/api/reading/passages')
        self.assertFalse(feature_voice.handle_get(h, '/api/reading/passages'))
        h2 = FakeHandler('/api/reading/passages?language=es')
        self.assertTrue(feature_voice.handle_get(h2, '/api/reading/passages'))
        self.assertEqual(h2.sent[0], 200)
        self.assertTrue(h2.sent[1]['passages'])
        self.assertTrue(all(p['language'] == 'es' for p in h2.sent[1]['passages']))
        h3 = FakeHandler('/api/reading/passages?language=hi')
        self.assertTrue(feature_voice.handle_get(h3, '/api/reading/passages'))
        self.assertTrue(all(p['language'] == 'hi' for p in h3.sent[1]['passages']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
