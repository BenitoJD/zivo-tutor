#!/usr/bin/env python3
"""Cloud TTS word timing alignment tests (no network or database needed)."""
import base64
import io
import os
import tempfile
import unittest
from unittest import mock

import soundfile as sf

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import speech_timing


def wav_b64(seconds=2.0, sr=24000):
    buf = io.BytesIO()
    sf.write(buf, [0.0] * int(seconds * sr), sr, format='WAV', subtype='PCM_16')
    return base64.b64encode(buf.getvalue()).decode('ascii')


def asr_words(tokens, starts, length=0.12):
    return [{'word': tok, 'start': s, 'end': min(starts[-1] + length, s + length)}
            for tok, s in zip(tokens, starts)]


class AlignWordsTests(unittest.TestCase):
    def test_exact_lingering_silence_and_pauses_map_to_display_tokens(self):
        text = ('Zivo reads every word in time with the spoken voice. '
                'Listen closely: each token appears when it is actually said.')
        starts = [0.35, 0.55, 0.80, 1.05, 1.25, 1.45, 1.70, 1.85, 2.05, 2.35,
                  2.95, 3.35, 3.75, 3.95, 4.25, 4.55, 4.75, 4.85, 5.05, 5.35]
        timing = speech_timing.align_words(text, asr_words(text.split(), starts), 6.0,
                                           speed=1.0, voice='arthur', lang='en-us')
        self.assertIsNotNone(timing)
        self.assertEqual(timing['schema'], 'zivo.speech.v1')
        self.assertEqual(timing['version'], 1)
        self.assertEqual(timing['duration'], 6.0)
        self.assertEqual([w['text'] for w in timing['words']], text.split())
        self.assertEqual([w['start'] for w in timing['words']], starts)
        # Leading silence is respected and there is no early lead.
        self.assertEqual(timing['words'][0]['start'], 0.35)
        # Pause between sentences is visible on the previous word and segment.
        self.assertGreater(timing['words'][9]['pause_after'], 0.4)
        self.assertEqual(len(timing['segments']), 2)
        self.assertEqual(timing['segments'][0]['word_count'], 10)
        self.assertEqual(timing['segments'][1]['start'], 2.95)
        self.assertEqual(timing['segments'][1]['text'], 'Listen closely: each token appears when it is actually said.')

    def test_punctuation_contractions_and_extra_asr_words_stay_monotonic(self):
        text = "Don't panic, it's 3.50 dollars. We're ready!"
        words = [
            {'word': 'Dont', 'start': 0.2, 'end': 0.42},
            {'word': 'panic', 'start': 0.45, 'end': 0.8},
            {'word': 'um', 'start': 0.82, 'end': 0.9},
            {'word': 'it', 'start': 0.95, 'end': 1.05},
            {'word': "it's", 'start': 1.05, 'end': 1.35},
            {'word': '3.50', 'start': 1.45, 'end': 1.85},
            {'word': 'dollars', 'start': 1.85, 'end': 2.2},
            {'word': "We're", 'start': 2.4, 'end': 2.75},
            {'word': 'ready', 'start': 2.8, 'end': 3.1},
        ]
        timing = speech_timing.align_words(text, words, 3.4)
        self.assertIsNotNone(timing)
        self.assertEqual([w['text'] for w in timing['words']], text.split())
        starts = [w['start'] for w in timing['words']]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(starts[0], 0.2)
        self.assertTrue(all(w['end'] >= w['start'] for w in timing['words']))
        # The punctuation tokens keep their true display text and stay near spoken time.
        self.assertLess(abs(starts[-1] - 2.8), 0.05)

    def test_speakable_math_expansion_interpolates_unmatched_tokens(self):
        text = 'Compute $x^2$ now. It costs $5 today!'
        words = [
            {'word': 'Compute', 'start': 0.2, 'end': 0.5},
            {'word': 'x', 'start': 0.55, 'end': 0.7},
            {'word': 'squared', 'start': 0.7, 'end': 1.0},
            {'word': 'now', 'start': 1.1, 'end': 1.35},
            {'word': 'It', 'start': 1.6, 'end': 1.75},
            {'word': 'costs', 'start': 1.8, 'end': 2.1},
            {'word': '5', 'start': 2.15, 'end': 2.35},
            {'word': 'dollars', 'start': 2.35, 'end': 2.7},
            {'word': 'today', 'start': 2.8, 'end': 3.1},
        ]
        timing = speech_timing.align_words(text, words, 3.4)
        self.assertIsNotNone(timing)
        starts = [w['start'] for w in timing['words']]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual([w['text'] for w in timing['words']], text.split())
        by_text = {w['text']: w for w in timing['words']}
        self.assertEqual(by_text['Compute']['start'], 0.2)
        self.assertGreaterEqual(by_text['$x^2$']['start'], 0.2)
        self.assertLessEqual(by_text['$x^2$']['start'], 1.1)
        self.assertEqual(by_text['today!']['start'], 2.8)

    def test_unicode_and_devanagari_tokens_align(self):
        text = 'नमस्ते दोस्त कैसे हो'
        words = [{'word': 'नमस्ते', 'start': 0.1, 'end': 0.5},
                 {'word': 'दोस्त', 'start': 0.6, 'end': 0.9},
                 {'word': 'कैसे', 'start': 1.0, 'end': 1.3},
                 {'word': 'हो', 'start': 1.4, 'end': 1.6}]
        timing = speech_timing.align_words(text, words, 1.8)
        self.assertIsNotNone(timing)
        self.assertEqual([w['start'] for w in timing['words']], [0.1, 0.6, 1.0, 1.4])

    def test_no_match_or_empty_returns_none(self):
        self.assertIsNone(speech_timing.align_words('', [{'word': 'hi', 'start': 0, 'end': 1}], 1.0))
        self.assertIsNone(speech_timing.align_words('Hello world', [], 1.0))
        self.assertIsNone(speech_timing.align_words('Hello world', [{'word': 'zzz', 'start': 0, 'end': 1}], 1.0))


class BuildTimingTests(unittest.TestCase):
    def test_build_timing_gates_and_parses_mocked_asr(self):
        wav = wav_b64(1.2)
        out = {'words': [{'word': 'Hello', 'start': 0.1, 'end': 0.4},
                         {'word': 'world', 'start': 0.5, 'end': 0.9}]}
        with mock.patch.dict(os.environ, {'ZIVO_SPEECH_TIMING': '0'}):
            self.assertIsNone(speech_timing.build_timing('Hello world', wav))
        with mock.patch.dict(os.environ, {'ZIVO_SPEECH_TIMING': '1'}):
            with mock.patch.object(speech_timing.local_asr, 'asr_available', return_value=False):
                self.assertIsNone(speech_timing.build_timing('Hello world', wav))
            with mock.patch.object(speech_timing.local_asr, 'asr_available', return_value=True), \
                 mock.patch.object(speech_timing.local_asr, 'transcribe_bytes', return_value=out) as tr:
                timing = speech_timing.build_timing('Hello world', wav, speed=1.25, voice='arthur', lang='en-us')
            self.assertIsNotNone(timing)
            args, kwargs = tr.call_args
            self.assertEqual(kwargs['language'], 'en')
            self.assertEqual(kwargs['filename'], 'zivo_tts.wav')
            self.assertEqual(timing['speed'], 1.25)
            self.assertEqual(timing['voice'], 'arthur')
            self.assertAlmostEqual(timing['duration'], 1.2, places=2)
            self.assertEqual([w['text'] for w in timing['words']], ['Hello', 'world'])

    def test_build_timing_failures_are_silent_and_return_none(self):
        wav = wav_b64(0.5)
        with mock.patch.object(speech_timing.local_asr, 'asr_available', return_value=True), \
             mock.patch.object(speech_timing.local_asr, 'transcribe_bytes', side_effect=RuntimeError('down')):
            self.assertIsNone(speech_timing.build_timing('Hello world', wav))
        self.assertIsNone(speech_timing.build_timing('Hello world', 'QUJD'))
        tiny = wav_b64(0.1)
        with mock.patch.object(speech_timing.local_asr, 'asr_available', return_value=True), \
             mock.patch.object(speech_timing.local_asr, 'transcribe_bytes', side_effect=AssertionError('must not run')):
            self.assertIsNone(speech_timing.build_timing('Hello world', tiny))

    def test_aligner_injection(self):
        wav = wav_b64(1.0)
        calls = []

        def aligner(raw, lang):
            calls.append((len(raw), lang))
            return {'words': [{'word': 'Hi', 'start': 0.05, 'end': 0.3}]}

        timing = speech_timing.build_timing('Hi', wav, lang='en-gb', aligner=aligner)
        self.assertIsNotNone(timing)
        self.assertEqual(calls[0][1], 'en')
        self.assertEqual(timing['words'][0]['start'], 0.05)


class CacheTimingIntegrationTests(unittest.TestCase):
    def test_update_cached_timing_attaches_without_rewriting_wav(self):
        import tts_cache
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}):
            key = tts_cache.cache_key('Hello world.', 1.0, voice='arthur')
            wav = wav_b64(0.5)
            self.assertTrue(tts_cache.put_cached(key, wav, text='Hello world.', speed=1.0, duration=0.5, voice='arthur'))
            timing = {'schema': 'zivo.speech.v1', 'duration': 0.5, 'words': []}
            self.assertTrue(tts_cache.update_cached_timing(key, timing))
            got = tts_cache.get_cached(key)
            self.assertEqual(got['speech_timing'], timing)
            self.assertEqual(got['audio_b64'], wav)

    def test_synthesize_cached_returns_and_reuses_aligned_timing(self):
        import tutor_app
        import tts_cache
        timing = {'schema': 'zivo.speech.v1', 'duration': 1.2, 'words': [], 'segments': []}
        wav = wav_b64(1.2)
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=(wav, 0.05, 1.2)) as synth, \
             mock.patch.object(tutor_app.speech_timing, 'build_timing', return_value=timing) as align:
            out = tutor_app.synthesize_cached('Hello world.', 1.0)
            self.assertFalse(out['cached'])
            self.assertEqual(out['timing'], timing)
            self.assertEqual(synth.call_count, 1)
            self.assertEqual(align.call_count, 1)
            args, kwargs = align.call_args
            self.assertEqual(args[0], 'Hello world.')
            self.assertEqual(kwargs['duration'], 1.2)
            # Cached replay returns the stored schedule without another synthesis or ASR call.
            again = tutor_app.synthesize_cached('Hello world.', 1.0)
            self.assertTrue(again['cached'])
            self.assertEqual(again['timing'], timing)
            self.assertEqual(synth.call_count, 1)
            self.assertEqual(align.call_count, 1)
            key = tts_cache.cache_key('Hello world.', 1.0, voice='arthur')
            self.assertEqual(tts_cache.get_cached(key)['speech_timing'], timing)

    def test_cached_wav_without_timing_is_upgraded_on_replay(self):
        import tutor_app
        import tts_cache
        timing = {'schema': 'zivo.speech.v1', 'duration': 1.2, 'words': []}
        wav = wav_b64(1.2)
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('must not synthesize')) as synth, \
             mock.patch.object(tutor_app.speech_timing, 'build_timing', return_value=timing) as align:
            key = tts_cache.cache_key('Old cached reply.', 1.0, voice='arthur')
            self.assertTrue(tts_cache.put_cached(key, wav, text='Old cached reply.', speed=1.0, duration=1.2, voice='arthur'))
            out = tutor_app.synthesize_cached('Old cached reply.', 1.0)
            self.assertTrue(out['cached'])
            self.assertEqual(out['timing'], timing)
            self.assertEqual(synth.call_count, 0)
            self.assertEqual(align.call_count, 1)
            self.assertEqual(tts_cache.get_cached(key)['speech_timing'], timing)


if __name__ == '__main__':
    unittest.main(verbosity=2)
