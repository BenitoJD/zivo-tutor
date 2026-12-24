#!/usr/bin/env python3
"""Unit + API tests for cloud-only live listening: DeepInfra Nemotron interim/final captions."""
import os
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import tutor_app
import cloud_speech

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / 'sample_answer.wav'
FINAL_TEXT = ('I am a final year computer science student from Pune. I have built three projects '
              'in Python, including a ticket booking website.')


class _FakeHandler:
    _listen_id = tutor_app.H._listen_id

    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _pcm_bytes(samples):
    return np.asarray(samples, dtype='<f4').tobytes()


def _load_sample():
    pcm, sr = sf.read(str(SAMPLE), dtype='float32')
    if pcm.ndim > 1:
        pcm = pcm.mean(axis=1).astype('float32')
    assert sr == 16000
    return pcm.astype('float32')


def _fake_transcribe(pcm, **_kw):
    seconds = len(pcm) / 16000.0
    if seconds >= 10.0:
        return {'text': FINAL_TEXT, 'secs': 0.01, 'model': 'nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b'}
    return {'text': 'I am a final year computer science student.', 'secs': 0.01,
            'model': 'nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b'}


class CloudLiveListeningTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': 'test-key'})
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        with tutor_app.LISTEN_LOCK:
            items = list(tutor_app.listen_streams.values())
            tutor_app.listen_streams.clear()
        for item in items:
            tutor_app._close_live_listen(item, finalize=False)

    def _wait_partial(self, lid, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with tutor_app.LISTEN_LOCK:
                item = tutor_app.listen_streams.get(lid)
            if item is None:
                return ''
            with item['lock']:
                if item.get('partial_text'):
                    return item['partial_text']
            time.sleep(0.01)
        return ''

    def test_live_config_defaults_are_cloud_only(self):
        self.assertTrue(tutor_app.LISTEN_MAX_SAMPLES_PER_CHUNK >= 16000)
        self.assertGreaterEqual(tutor_app.LISTEN_CLOUD_INTERIM_FIRST_SAMPLES, 16000)
        self.assertGreaterEqual(tutor_app.LISTEN_CLOUD_INTERIM_STEP_SAMPLES, 16000)
        self.assertGreaterEqual(tutor_app.LISTEN_IDLE_TTL_SEC, 30.0)
        self.assertGreaterEqual(tutor_app.LISTEN_CLOUD_MAX_SAMPLES, 16000 * 60)

    def test_spoken_word_count_and_speech_wpm_helpers(self):
        self.assertEqual(tutor_app.count_spoken_words('I am a final year computer science student.'), 8)
        self.assertEqual(tutor_app.count_spoken_words('  one, two... three! '), 3)
        self.assertEqual(tutor_app.count_spoken_words(''), 0)
        self.assertEqual(tutor_app.count_spoken_words(' ... '), 0)
        self.assertEqual(tutor_app.speech_wpm(30, 12.0), 150)
        self.assertEqual(tutor_app.speech_wpm(1, 0.6), 100)
        self.assertEqual(tutor_app.speech_wpm(0, 12.0), 0)
        self.assertEqual(tutor_app.speech_wpm(5, 0.1), 0)
        self.assertEqual(tutor_app.speech_wpm('bad', 12.0), 0)

    def test_cloud_interim_and_final_transcript(self):
        pcm = _load_sample()
        calls = []
        call_kwargs = []

        def mock_transcribe(p, **kw):
            calls.append(len(p))
            call_kwargs.append(dict(kw))
            return _fake_transcribe(p)

        with mock.patch.object(cloud_speech, 'transcribe_pcm', side_effect=mock_transcribe):
            item = tutor_app.start_live_listen()
            lid = item['id']
            self.assertIn(lid, tutor_app.listen_streams)
            step = 4000  # 250 ms of 16 kHz audio
            cut = int(4.0 * 16000)
            last = None
            for i in range(0, cut, step):
                last = tutor_app.feed_live_listen(lid, pcm[i:i + step])
                self.assertIsNotNone(last)
            partial = self._wait_partial(lid)
            self.assertTrue(partial)
            # Wait for the interim worker to settle before finalizing.
            time.sleep(0.05)
            for i in range(cut, len(pcm), step):
                out = tutor_app.feed_live_listen(lid, pcm[i:i + step])
                self.assertIsNotNone(out)
            res = tutor_app.end_live_listen(lid)
            self.assertIsNotNone(res)
            self.assertNotIn(lid, tutor_app.listen_streams)
            self.assertEqual(res['text'], FINAL_TEXT)
            self.assertEqual(res['committed'], FINAL_TEXT)
            self.assertEqual(res['tentative'], '')
            self.assertGreaterEqual(res['audio_sec'], 12.0)
            self.assertEqual(res['words'], tutor_app.count_spoken_words(FINAL_TEXT))
            self.assertEqual(res['wpm'], tutor_app.speech_wpm(res['words'], res['audio_sec']))
            self.assertGreaterEqual(res['finish_sec'], 0.0)
            self.assertGreaterEqual(res['asr_sec'], 0.0)
            self.assertTrue(call_kwargs and all(k.get('fast') is True for k in call_kwargs),
                            'interim and final live ASR should request compact JSON')
            self.assertTrue(any(n >= int(10 * 16000) for n in calls), 'final full-utterance call expected')
            self.assertTrue(any(n < int(10 * 16000) for n in calls), 'interim short call expected')

    def test_finalize_does_not_wait_for_stuck_interim_request(self):
        pcm = _load_sample()
        item = tutor_app.start_live_listen()
        lid = item['id']
        # Simulate an in-flight interim request that has not returned yet.
        with item['lock']:
            item['pcm_parts'].append(pcm[:16000].copy())
            item['samples'] = 16000
            item['submitting'] = True
            item['updated'] = time.time()
        calls = []

        def fake_final(p, **kw):
            calls.append(dict(kw))
            return {'text': 'Final words from the complete audio.', 'secs': 0.01}

        with mock.patch.object(cloud_speech, 'transcribe_pcm', side_effect=fake_final):
            t0 = time.time()
            res = tutor_app.end_live_listen(lid)
            elapsed = time.time() - t0
        self.assertIsNotNone(res)
        self.assertEqual(res['text'], 'Final words from the complete audio.')
        self.assertLess(elapsed, 0.6, 'end_live_listen must not wait for the interim settle window')
        self.assertEqual(res['finish_sec'], round(res['finish_sec'], 3))
        self.assertTrue(calls and calls[0].get('fast') is True)
        self.assertNotIn(lid, tutor_app.listen_streams)
        self.assertTrue(item.get('closed'))

    def test_chunk_api_contract_uses_raw_float32_pcm(self):
        pcm = _load_sample()
        with mock.patch.object(cloud_speech, 'transcribe_pcm', side_effect=_fake_transcribe):
            h = _FakeHandler()
            tutor_app.H.api_listen_start(h)
            code, body = h.sent
            self.assertEqual(code, 200)
            self.assertTrue(body['ok'])
            self.assertEqual(body['sample_rate'], 16000)
            self.assertEqual(body['format'], 'f32le')
            lid = body['id']
            last = None
            for i in range(0, 5 * 16000, 4000):
                hc = _FakeHandler('/api/listening/chunk?id=' + lid)
                tutor_app.H.api_listen_chunk(hc, _pcm_bytes(pcm[i:i + 4000]))
                code, chunk = hc.sent
                self.assertEqual(code, 200)
                self.assertTrue(chunk['ok'])
                self.assertEqual(chunk['id'], lid)
                self.assertEqual(chunk['committed'] + chunk['tentative'], chunk['text'])
                self.assertEqual(chunk['words'], tutor_app.count_spoken_words(chunk['text']))
                self.assertEqual(chunk['wpm'], tutor_app.speech_wpm(chunk['words'], chunk['audio_sec']))
                last = chunk
            self.assertGreater(last['audio_sec'], 4.5)
            he = _FakeHandler('/api/listening/end?id=' + lid)
            tutor_app.H.api_listen_end(he)
            code, end = he.sent
            self.assertEqual(code, 200)
            self.assertTrue(end['ok'])
            self.assertTrue(end['text'])
            self.assertEqual(end['words'], tutor_app.count_spoken_words(end['text']))
            self.assertEqual(end['wpm'], tutor_app.speech_wpm(end['words'], end['audio_sec']))
            # Unknown stream -> 404, not a crash.
            h2 = _FakeHandler('/api/listening/end?id=' + lid)
            tutor_app.H.api_listen_end(h2)
            self.assertEqual(h2.sent[0], 404)

    def test_invalid_chunks_are_rejected(self):
        item = tutor_app.start_live_listen()
        lid = item['id']
        h = _FakeHandler('/api/listening/chunk?id=' + lid)
        with self.assertRaises(ValueError):
            tutor_app.H.api_listen_chunk(h, b'abc')
        with self.assertRaises(ValueError):
            tutor_app.H.api_listen_chunk(h, _pcm_bytes([float('nan')] * 8))
        with self.assertRaises(ValueError):
            tutor_app.H.api_listen_chunk(h, _pcm_bytes([0.0] * (tutor_app.LISTEN_MAX_SAMPLES_PER_CHUNK + 1)))
        with self.assertRaises(ValueError):
            bad = _FakeHandler('/api/listening/chunk?id=not-hex!')
            tutor_app.H.api_listen_chunk(bad, b'')
        # Empty chunk is a harmless no-op.
        he = _FakeHandler('/api/listening/chunk?id=' + lid)
        tutor_app.H.api_listen_chunk(he, b'')
        self.assertEqual(he.sent[0], 200)
        self.assertTrue(he.sent[1]['empty'])

    def test_cancel_and_unknown_ids(self):
        self.assertIsNone(tutor_app.feed_live_listen('deadbeefdeadbeef', np.zeros(160, dtype='float32')))
        self.assertIsNone(tutor_app.end_live_listen('deadbeefdeadbeef'))
        self.assertFalse(tutor_app.cancel_live_listen('deadbeefdeadbeef'))
        with mock.patch.object(cloud_speech, 'transcribe_pcm', side_effect=AssertionError('cancel must not call ASR')):
            item = tutor_app.start_live_listen()
            lid = item['id']
            tutor_app.feed_live_listen(lid, np.zeros(4000, dtype='float32'))
            self.assertTrue(tutor_app.cancel_live_listen(lid))
            self.assertNotIn(lid, tutor_app.listen_streams)
            self.assertIsNone(tutor_app.feed_live_listen(lid, np.zeros(160, dtype='float32')))
            self.assertFalse(tutor_app.cancel_live_listen(lid))
        h = _FakeHandler('/api/listening/cancel?id=' + lid)
        tutor_app.H.api_listen_cancel(h)
        self.assertEqual(h.sent[0], 200)
        self.assertFalse(h.sent[1]['cancelled'])

    def test_missing_key_fails_start_cleanly(self):
        with mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': ''}):
            with self.assertRaises(cloud_speech.CloudSpeechError) as cm:
                tutor_app.start_live_listen()
            self.assertIn('DEEPINFRA_API_KEY', str(cm.exception))

    def test_start_closes_stale_stream(self):
        pcm = _load_sample()
        with mock.patch.object(cloud_speech, 'transcribe_pcm', side_effect=_fake_transcribe):
            first = tutor_app.start_live_listen()
            tutor_app.feed_live_listen(first['id'], pcm[:4000])
            second = tutor_app.start_live_listen()
            self.assertNotEqual(first['id'], second['id'])
            self.assertNotIn(first['id'], tutor_app.listen_streams)
            self.assertIsNone(tutor_app.feed_live_listen(first['id'], pcm[:4000]))
            res = tutor_app.end_live_listen(second['id'])
            self.assertIsNotNone(res)
            third = tutor_app.start_live_listen()
            self.assertIn(third['id'], tutor_app.listen_streams)
            tutor_app.cancel_live_listen(third['id'])

    def test_stale_streams_are_pruned(self):
        item = tutor_app.start_live_listen()
        lid = item['id']
        item['updated'] = time.time() - tutor_app.LISTEN_IDLE_TTL_SEC - 5
        removed = tutor_app._prune_listen_streams()
        self.assertGreaterEqual(removed, 1)
        self.assertNotIn(lid, tutor_app.listen_streams)


if __name__ == '__main__':
    unittest.main(verbosity=2)
