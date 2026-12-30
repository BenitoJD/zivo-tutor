#!/usr/bin/env python3
"""Unit + API tests for live listening: on-device TinyASR interim/final captions."""
import os
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import tutor_app
import local_asr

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
        return {'text': FINAL_TEXT, 'secs': 0.01, 'model': 'TelegramMessenger/TinyASR'}
    return {'text': 'I am a final year computer science student.', 'secs': 0.01,
            'model': 'TelegramMessenger/TinyASR'}


class CloudLiveListeningTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': 'test-key'})
        self.env_patch.start()
        self.asr_avail = mock.patch.object(local_asr, 'asr_available', return_value=True)
        self.asr_avail.start()

    def tearDown(self):
        self.env_patch.stop()
        self.asr_avail.stop()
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

    def test_live_config_defaults(self):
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

    def test_interim_and_final_transcript(self):
        pcm = _load_sample()
        calls = []
        call_kwargs = []

        def mock_transcribe(p, **kw):
            calls.append(len(p))
            call_kwargs.append(dict(kw))
            return _fake_transcribe(p)

        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=mock_transcribe):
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
            self.assertTrue(call_kwargs and all(k.get('fast') is True for k in call_kwargs[:-1]),
                            'interim live ASR should use the fast greedy pass')
            self.assertTrue(call_kwargs and call_kwargs[-1].get('fast') is False,
                            'final live ASR should use the full-context beam pass')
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

        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=fake_final):
            t0 = time.time()
            res = tutor_app.end_live_listen(lid)
            elapsed = time.time() - t0
        self.assertIsNotNone(res)
        self.assertEqual(res['text'], 'Final words from the complete audio.')
        self.assertLess(elapsed, 0.6, 'end_live_listen must not wait for the interim settle window')
        self.assertEqual(res['finish_sec'], round(res['finish_sec'], 3))
        self.assertTrue(calls and calls[0].get('fast') is False)
        self.assertNotIn(lid, tutor_app.listen_streams)
        self.assertTrue(item.get('closed'))

    def test_chunk_api_contract_uses_raw_float32_pcm(self):
        pcm = _load_sample()
        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=_fake_transcribe):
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
        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=AssertionError('cancel must not call ASR')):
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

    def test_missing_local_model_fails_start_cleanly(self):
        with mock.patch.object(local_asr, 'asr_available', return_value=False), \
             mock.patch.object(local_asr, 'unavailable_reason', return_value='TinyASR model files are missing'):
            with self.assertRaises(local_asr.AsrError) as cm:
                tutor_app.start_live_listen()
            self.assertIn('TinyASR', str(cm.exception))

    def test_start_closes_stale_stream(self):
        pcm = _load_sample()
        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=_fake_transcribe):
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

    def test_local_agreement_locks_committed_prefix_and_holds_active_word(self):
        # Active speech (non-silent tail) must keep the last word tentative until confirmed cleanly.
        t = np.linspace(0, 1.0, 16000, endpoint=False, dtype='float32')
        active_pcm = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        item = tutor_app.start_live_listen(language='en')
        lid = item['id']
        self.assertEqual(item['language'], 'en')
        with item['lock']:
            # Pass 1: spurious period on mid-sentence "year." stays tentative.
            tutor_app._apply_live_interim(item, 'I am a final year.', 0, active_pcm)
            self.assertEqual(item['last_committed'], '')
            self.assertEqual(item['last_tentative'], 'I am a final year.')
            # Pass 2: agrees on "I am a final year" (without period) and extends with "computer science web".
            tutor_app._apply_live_interim(item, 'I am a final year computer science web', 0, active_pcm)
            self.assertEqual(item['last_committed'], 'I am a final year')
            self.assertEqual(item['last_tentative'], ' computer science web')
            self.assertEqual(item['last_committed'] + item['last_tentative'], item['partial_text'])
            # Pass 3: even if ASR drifts inside the already-locked prefix ("I'm") and finishes "website",
            # locked words stay unchanged and are neither rewritten nor duplicated.
            tutor_app._apply_live_interim(item, "I'm a final year computer science website", 0, active_pcm)
            self.assertTrue(item['last_committed'].startswith('I am a final year computer science'))
            self.assertNotIn("I'm", item['last_committed'])
            self.assertNotIn('final year final year', item['partial_text'])
            self.assertEqual(item['last_tentative'], ' website')
            self.assertEqual(item['last_committed'] + item['last_tentative'], item['partial_text'])
        tutor_app.cancel_live_listen(lid)

    def test_long_speech_rolls_at_pause_without_dropping_prefix(self):
        sr = 16000
        t3 = np.linspace(0, 3.0, sr * 3, endpoint=False, dtype='float32')
        speech3 = (0.16 * np.sin(2 * np.pi * 240 * t3)).astype('float32')
        pause = np.zeros(int(sr * 0.4), dtype='float32')
        t3b = np.linspace(0, 3.0, sr * 3, endpoint=False, dtype='float32')
        speech3b = (0.16 * np.sin(2 * np.pi * 260 * t3b)).astype('float32')
        audio = np.concatenate([speech3, pause, speech3b])  # 6.4 s with pause at 3.0-3.4 s
        # With window=4 s, crossing 2.8 s sees the 3.0-3.4 s pause and commits phrase 1 cleanly.
        with mock.patch.object(tutor_app, 'LISTEN_CLOUD_INTERIM_WINDOW_SEC', 4.0):
            seg_pcm = audio[:4 * sr]
            split = tutor_app._find_segment_split(seg_pcm, 4 * sr, len(audio))
            self.assertIsNotNone(split)
            cut, next_off, had_overlap = split
            self.assertFalse(had_overlap)
            self.assertGreaterEqual(cut, int(2.9 * sr))
            self.assertLessEqual(cut, int(3.5 * sr))
            self.assertEqual(cut, next_off)
            item = tutor_app.start_live_listen()
            lid = item['id']
            with item['lock']:
                tutor_app._apply_live_interim(
                    item, 'I am a final year student.', 0, seg_pcm[:cut],
                    is_closing=True, next_seg_start=next_off, had_overlap=False,
                )
                self.assertEqual(item['base_committed'], 'I am a final year student.')
                self.assertEqual(item['seg_start'], next_off)
                tutor_app._apply_live_interim(
                    item, 'I have built three projects.', next_off, audio[next_off:],
                )
                self.assertTrue(item['partial_text'].startswith('I am a final year student.'))
                self.assertIn('I have built three projects.', item['partial_text'])
            # If the final cloud ASR call fails, end_live_listen preserves the FULL committed+tentative text.
            with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=local_asr.AsrError('timeout')):
                item['pcm_parts'] = [audio]
                item['samples'] = len(audio)
                res = tutor_app.end_live_listen(lid)
            self.assertEqual(res['text'], 'I am a final year student. I have built three projects.')

    def test_overlap_split_deduplicates_tentative_and_committed_words(self):
        t = np.linspace(0, 1.0, 16000, endpoint=False, dtype='float32')
        active_pcm = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        item = tutor_app.start_live_listen()
        lid = item['id']
        with item['lock']:
            tutor_app._apply_live_interim(
                item, 'ticket booking website', 0, active_pcm,
                is_closing=True, next_seg_start=11200, had_overlap=True,
            )
            tutor_app._apply_live_interim(
                item, 'booking website and I want', 11200, active_pcm,
            )
            self.assertEqual(item['last_committed'], 'ticket booking website')
            self.assertEqual(item['last_tentative'], ' and I want')
            self.assertEqual(item['partial_text'], 'ticket booking website and I want')
        tutor_app.cancel_live_listen(lid)

    def test_locked_alignment_tolerates_asr_insertions_and_deletions(self):
        # Prefix insertions should not re-emit locked words; deleted locked words should not drop new words.
        self.assertEqual(
            tutor_app._align_after_locked(['a', 'b', 'c'], ['x', 'y', 'z', 'a', 'b', 'c', 'd']),
            ['d'],
        )
        self.assertEqual(
            tutor_app._align_after_locked(['a', 'b', 'c', 'd', 'e'], ['a', 'b', 'c', 'f', 'g', 'h']),
            ['f', 'g', 'h'],
        )
        self.assertEqual(tutor_app._align_after_locked(['a', 'b', 'c'], ['a', 'b', 'd']), ['d'])
        self.assertEqual(tutor_app._align_after_locked(['a', 'b', 'c'], ['a', 'c', 'd']), ['d'])
        self.assertEqual(tutor_app._align_after_locked(['a', 'b', 'c'], ['a', 'x', 'c', 'd']), ['d'])
        self.assertEqual(tutor_app._align_after_locked(['a', 'b', 'c'], ['a', 'b']), [])
        self.assertEqual(tutor_app._align_after_locked(['a', 'b', 'c'], ['a', 'b', 'c', 'd']), ['d'])
        self.assertEqual(
            tutor_app._align_after_locked(['very', 'very', 'good'], ['very', 'very', 'very', 'good', 'job']),
            ['job'],
        )

        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False, dtype='float32')
        active_pcm = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        item = tutor_app.start_live_listen(language='en')
        lid = item['id']
        with item['lock']:
            tutor_app._apply_live_interim(item, 'I am a final year computer', 0, active_pcm)
            tutor_app._apply_live_interim(item, 'I am a final year computer science web', 0, active_pcm)
            # ASR copies three pockets of the already-locked prefix on the next pass.
            tutor_app._apply_live_interim(
                item, 'I am a I am a final year computer science website', 0, active_pcm,
            )
            self.assertEqual(item['partial_text'], 'I am a final year computer science website')
            self.assertNotIn('final year computer final year computer', item['partial_text'])
            self.assertEqual(item['last_committed'] + item['last_tentative'], item['partial_text'])
        tutor_app.cancel_live_listen(lid)

        item = tutor_app.start_live_listen(language='en')
        lid = item['id']
        with item['lock']:
            tutor_app._apply_live_interim(item, 'I am a final year computer', 0, active_pcm)
            tutor_app._apply_live_interim(item, 'I am a final year computer science', 0, active_pcm)
            tutor_app._apply_live_interim(item, 'I am a final year computer science project', 0, active_pcm)
            self.assertEqual(item['last_committed'], 'I am a final year computer science')
            # ASR drops the trailing locked word "science" and adds two new words;
            # neither new word may be dropped from the live transcript.
            tutor_app._apply_live_interim(
                item, 'I am a final year computer website please', 0, active_pcm,
            )
            self.assertEqual(item['last_committed'], 'I am a final year computer science')
            self.assertEqual(item['partial_text'], 'I am a final year computer science website please')
            # Same deletion inside a closing rollover snapshot: locked prefix stays and
            # the genuinely new tail is preserved.
            tutor_app._apply_live_interim(
                item, 'I am a final year building things today', 0, active_pcm,
                is_closing=True, next_seg_start=16000, had_overlap=False,
            )
            self.assertEqual(
                item['base_committed'],
                'I am a final year computer science building things today',
            )
            self.assertEqual(item['last_tentative'], '')
            self.assertEqual(item['last_committed'] + item['last_tentative'], item['partial_text'])
        tutor_app.cancel_live_listen(lid)

    def test_stale_and_closed_interim_results_are_ignored(self):
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False, dtype='float32')
        active_pcm = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        item = tutor_app.start_live_listen(language='en')
        lid = item['id']
        with item['lock']:
            tutor_app._apply_live_interim(
                item, 'first segment words', 0, active_pcm,
                is_closing=True, next_seg_start=16000, had_overlap=False,
            )
            expected = 'first segment words'
            self.assertEqual(item['partial_text'], expected)
            self.assertEqual(item['seg_start'], 16000)
            # An out-of-order interim from the old segment is discarded.
            tutor_app._apply_live_interim(item, 'stale old interim words', 0, active_pcm)
            self.assertEqual(item['partial_text'], expected)
            self.assertEqual(item['last_committed'], expected)
            # A stale closing reply must not advance seg_start or rewrite base text.
            tutor_app._apply_live_interim(
                item, 'stale closing words', 0, active_pcm,
                is_closing=True, next_seg_start=32000, had_overlap=False,
            )
            self.assertEqual(item['seg_start'], 16000)
            self.assertEqual(item['partial_text'], expected)
            # The current segment's result is accepted and keeps the API sum invariant.
            tutor_app._apply_live_interim(item, 'second segment', 16000, active_pcm)
            self.assertEqual(item['partial_text'], 'first segment words second segment')
            self.assertEqual(item['last_committed'] + item['last_tentative'], item['partial_text'])
            before_close = item['partial_text']
        tutor_app.cancel_live_listen(lid)
        with item['lock']:
            tutor_app._apply_live_interim(item, 'late result after cancel', 16000, active_pcm)
            self.assertEqual(item['partial_text'], before_close)

    def test_continuous_speech_multiple_rollovers_is_monotonic_and_consistent(self):
        sr = 16000
        duration = 12.0
        t = np.linspace(0, duration, int(sr * duration), endpoint=False, dtype='float32')
        audio = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        clock = [1000.0]
        word_step = 4000

        def fake_time():
            return clock[0]

        def fake_worker(item, lid, pcm_snapshot, snap_start=0, is_closing=False,
                        next_seg_start=None, had_overlap=False):
            try:
                start_idx = (int(snap_start) + word_step - 1) // word_step
                end_idx = (int(snap_start) + int(len(pcm_snapshot)) + word_step - 1) // word_step
                text = ' '.join('w%d' % i for i in range(start_idx, end_idx))
                with item['lock']:
                    tutor_app._apply_live_interim(
                        item, text, snap_start, pcm_snapshot,
                        is_closing=is_closing, next_seg_start=next_seg_start, had_overlap=had_overlap,
                    )
            finally:
                with item['lock']:
                    item['submitting'] = False

        with mock.patch.object(tutor_app.time, 'time', fake_time), \
             mock.patch.object(tutor_app, 'LISTEN_CLOUD_INTERIM_WINDOW_SEC', 4.0), \
             mock.patch.object(tutor_app, '_cloud_interim_worker', side_effect=fake_worker):
            item = tutor_app.start_live_listen()
            lid = item['id']
            last_committed = ''
            for i in range(0, len(audio), word_step):
                clock[0] += 0.25
                out = tutor_app.feed_live_listen(lid, audio[i:i + word_step])
                self.assertIsNotNone(out)
                self.assertEqual(out['committed'] + out['tentative'], out['text'])
                self.assertTrue(out['committed'].startswith(last_committed))
                last_committed = out['committed']
                for _ in range(500):
                    if not item.get('submitting'):
                        break
                    time.sleep(0.001)
                self.assertFalse(item.get('submitting'))
            words = item['partial_text'].split()
            indices = [int(w[1:]) for w in words if w.startswith('w') and w[1:].isdigit()]
            self.assertGreaterEqual(len(indices), int(duration / 0.25) - 4)
            self.assertEqual(len(indices), len(set(indices)), item['partial_text'][:500])
            self.assertEqual(indices, list(range(indices[0], indices[0] + len(indices))))
            tutor_app.cancel_live_listen(lid)

    def test_segment_split_uses_pause_after_locked_audio(self):
        sr = 16000
        t3 = np.linspace(0, 3.0, sr * 3, endpoint=False, dtype='float32')
        speech3 = (0.16 * np.sin(2 * np.pi * 240 * t3)).astype('float32')
        pause = np.zeros(int(sr * 0.4), dtype='float32')
        t1 = np.linspace(0, 1.0, sr, endpoint=False, dtype='float32')
        speech1 = (0.16 * np.sin(2 * np.pi * 260 * t1)).astype('float32')
        audio = np.concatenate([speech3, pause, speech1])
        seg_pcm = audio[:4 * sr]
        with mock.patch.object(tutor_app, 'LISTEN_CLOUD_INTERIM_WINDOW_SEC', 4.0):
            # Locked audio ends before the pause: split cleanly at the pause with no overlap.
            split = tutor_app._find_segment_split(
                seg_pcm, 4 * sr, len(audio), min_cut=int(2.5 * sr),
            )
            self.assertIsNotNone(split)
            cut, next_off, had_overlap = split
            self.assertFalse(had_overlap)
            self.assertEqual(cut, next_off)
            self.assertGreaterEqual(cut, int(3.0 * sr))
            self.assertLessEqual(cut, int(3.4 * sr))
            # The floor falls inside the silent run: use the floor instead of forcing an overlap cut.
            inside_pause = tutor_app._find_segment_split(
                seg_pcm, 4 * sr, len(audio), min_cut=int(3.3 * sr),
            )
            self.assertIsNotNone(inside_pause)
            cut2, next_off2, had_overlap2 = inside_pause
            self.assertFalse(had_overlap2)
            self.assertEqual(cut2, int(3.3 * sr))
            self.assertEqual(next_off2, cut2)

    def test_segment_split_respects_locked_audio_floor(self):
        sr = 16000
        t3 = np.linspace(0, 3.0, sr * 3, endpoint=False, dtype='float32')
        speech3 = (0.16 * np.sin(2 * np.pi * 240 * t3)).astype('float32')
        pause = np.zeros(int(sr * 0.4), dtype='float32')
        t1 = np.linspace(0, 1.0, sr, endpoint=False, dtype='float32')
        speech1 = (0.16 * np.sin(2 * np.pi * 260 * t1)).astype('float32')
        audio = np.concatenate([speech3, pause, speech1])  # pause midpoint ~3.2 s in a 4 s window
        seg_pcm = audio[:4 * sr]
        with mock.patch.object(tutor_app, 'LISTEN_CLOUD_INTERIM_WINDOW_SEC', 4.0):
            # Without a floor the clean pause at ~3.2 s is used.
            split = tutor_app._find_segment_split(seg_pcm, 4 * sr, len(audio))
            self.assertIsNotNone(split)
            self.assertLess(split[0], int(3.4 * sr))
            # When locked words already cover audio through 3.6 s, the pause cut is
            # rejected and the overlap fallback cuts at or after that floor.
            safe = tutor_app._find_segment_split(seg_pcm, 4 * sr, len(audio), min_cut=int(3.6 * sr))
            self.assertIsNotNone(safe)
            cut, next_off, had_overlap = safe
            self.assertGreaterEqual(cut, int(3.6 * sr))
            self.assertTrue(had_overlap)
            self.assertLess(next_off, cut)

    def test_rollover_never_recommits_locked_audio(self):
        sr = 16000
        duration = 9.0
        t = np.linspace(0, duration, int(sr * duration), endpoint=False, dtype='float32')
        audio = (0.15 * np.sin(2 * np.pi * 220 * t)).astype('float32')
        audio[int(3.0 * sr):int(3.4 * sr)] = 0.0  # pause early in the stream, well before the 8 s cap
        clock = [1000.0]
        word_step = 4000  # one synthetic word per 250 ms of absolute stream audio

        def fake_time():
            return clock[0]

        def fake_worker(item, lid, pcm_snapshot, snap_start=0, is_closing=False,
                        next_seg_start=None, had_overlap=False):
            try:
                start_idx = (int(snap_start) + word_step - 1) // word_step
                end_idx = (int(snap_start) + int(len(pcm_snapshot)) + word_step - 1) // word_step
                text = ' '.join('w%d' % i for i in range(start_idx, end_idx))
                with item['lock']:
                    tutor_app._apply_live_interim(
                        item, text, snap_start, pcm_snapshot,
                        is_closing=is_closing, next_seg_start=next_seg_start, had_overlap=had_overlap,
                    )
            finally:
                with item['lock']:
                    item['submitting'] = False

        with mock.patch.object(tutor_app.time, 'time', fake_time), \
             mock.patch.object(tutor_app, '_cloud_interim_worker', side_effect=fake_worker):
            item = tutor_app.start_live_listen()
            lid = item['id']
            for i in range(0, len(audio), 4000):
                clock[0] += 0.25
                tutor_app.feed_live_listen(lid, audio[i:i + 4000])
                for _ in range(500):
                    if not item.get('submitting'):
                        break
                    time.sleep(0.001)
                self.assertFalse(item.get('submitting'))
            words = item['partial_text'].split()
            indices = [int(w[1:]) for w in words if w.startswith('w') and w[1:].isdigit()]
            self.assertTrue(indices)
            # Rollover must keep every spoken word once, in order: no repeating chunks.
            self.assertEqual(len(indices), len(set(indices)), item['partial_text'][:500])
            self.assertEqual(indices, sorted(indices))
            self.assertEqual(indices, list(range(indices[0], indices[0] + len(indices))))
            tutor_app.cancel_live_listen(lid)

    def test_final_query_flag_skips_spawning_interim_worker(self):
        item = tutor_app.start_live_listen()
        lid = item['id']
        pcm = np.zeros(20000, dtype='float32')
        with mock.patch.object(local_asr, 'transcribe_pcm', side_effect=AssertionError('must skip interim on final=1')):
            h = _FakeHandler('/api/listening/chunk?id=' + lid + '&final=1')
            tutor_app.H.api_listen_chunk(h, _pcm_bytes(pcm))
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['samples'], 20000)
        self.assertEqual(item['interim_calls'], 0)
        tutor_app.cancel_live_listen(lid)


if __name__ == '__main__':
    unittest.main(verbosity=2)
