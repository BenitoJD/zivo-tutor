#!/usr/bin/env python3
"""Reading coach tests: Unicode tokenizer, passages, coach persistence and attempts."""
import os
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_c'

import feature_voice
import history_db
import reading_coach
import speech_packs
import tenant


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


class TokenizerAndPassageTests(unittest.TestCase):
    def test_unicode_nfc_apostrophes_and_spans(self):
        spans = reading_coach.tokenize_spans('cafe\u0301 don\'t \u2018stop\u2019')
        self.assertEqual([s['text'] for s in spans], ['café', "don't", 'stop'])
        self.assertEqual(spans[0]['start'], 0)
        self.assertEqual(spans[0]['end'], 4)
        self.assertEqual(reading_coach.tokenize('Cafe\u0301 DON\'T'), ['café', "don't"])
        # Markdown style straight apostrophe is internal only.
        self.assertEqual(reading_coach.tokenize("'quoted' l'école"), ['quoted', "l'école"])

    def test_devanagari_marks_stay_attached(self):
        self.assertEqual(reading_coach.tokenize('नमस्ते दुनिया।'), ['नमस्ते', 'दुनिया'])
        self.assertEqual(reading_coach.tokenize('प्रकाश संश्लेषण होता है।'), ['प्रकाश', 'संश्लेषण', 'होता', 'है'])
        mr = 'सूर्य पूर्वेकडून उगवतो आणि पश्चिमेला मावळतो.'
        self.assertEqual(reading_coach.tokenize(mr), ['सूर्य', 'पूर्वेकडून', 'उगवतो', 'आणि', 'पश्चिमेला', 'मावळतो'])

    def test_scoring_unchanged_and_empty_transcript_safe(self):
        perfect = reading_coach.score_reading('Ice floats on water.', 'Ice floats on water.', 2.4)
        self.assertEqual(perfect['accuracy_percent'], 100.0)
        self.assertEqual(perfect['errors'], 0)
        mis = reading_coach.score_reading('El sol brilla hoy.', 'El sol brilla mucho.', 2.0)
        self.assertEqual(mis['misread'][0]['expected'], 'hoy')
        self.assertEqual(mis['accuracy_percent'], 75.0)
        empty = reading_coach.score_reading('नमस्ते दुनिया।', '', 0.0)
        self.assertEqual(empty['accuracy_percent'], 0.0)
        self.assertEqual(empty['errors'], 2)
        self.assertEqual(len(empty['missing']), 2)
        self.assertEqual(empty['wpm'], 0)
        self.assertEqual(empty['pace_label'], 'unknown')
        deva = reading_coach.score_reading('प्रकाश संश्लेषण होता है।', 'प्रकाश संश्लेषण होता है।', 3.0)
        self.assertEqual(deva['accuracy_percent'], 100.0)
        with self.assertRaises(ValueError):
            reading_coach.score_reading('', 'anything', 1.0)

    def test_passages_keep_ids_and_add_languages(self):
        ids = {p['id'] for p in reading_coach.PASSAGES}
        self.assertTrue({'science-1', 'science-2', 'history-1'}.issubset(ids))
        self.assertTrue(all('language' in p for p in reading_coach.PASSAGES))
        for lang in ('en', 'es', 'hi', 'mr'):
            self.assertTrue(any(p['language'] == lang for p in reading_coach.PASSAGES), lang)
        for lang in ('es', 'hi', 'mr'):
            levels = {p['level'] for p in reading_coach.passages_for_language(lang)}
            self.assertEqual(levels, {'beginner', 'advanced'})
        self.assertEqual(len(reading_coach.passages_for_language('es')), 2)
        self.assertEqual(len(reading_coach.passages_for_language('hi')), 2)

    def test_speech_pack_language_normalization_and_capabilities(self):
        self.assertEqual(speech_packs.normalize_language('es-MX'), 'es')
        self.assertEqual(speech_packs.normalize_language('Hindi'), 'hi')
        self.assertEqual(speech_packs.normalize_language('mr_IN'), 'mr')
        self.assertEqual(speech_packs.normalize_language('xx-YY'), 'en')
        caps = speech_packs.capabilities()
        packs = {p['code']: p for p in caps['packs']}
        self.assertTrue(packs['es']['asr_available'])
        self.assertTrue(packs['es']['asr_hint'])
        self.assertEqual(packs['es']['asr_languages'], ['es'])
        self.assertTrue(packs['es']['tts_available'])
        self.assertFalse(packs['es']['tts_fallback'])
        self.assertIsNone(packs['es']['fallback_voice'])
        self.assertTrue(packs['hi']['tts_fallback'])
        self.assertEqual(packs['hi']['fallback_voice'], 'arthur')
        self.assertEqual(packs['en']['asr_languages'], ['en'])
        self.assertEqual(caps['asr']['languages'], ['en', 'es', 'hi', 'mr'])
        self.assertEqual(caps['asr']['provider'], 'tinyasr')
        self.assertIn('es', caps['asr']['language_hints'])
        es = speech_packs.resolve_voice('es-MX', None)
        self.assertFalse(es['fallback'])
        self.assertEqual(es['voice'], 'javier')
        self.assertEqual(es['lang'], 'es')


class ReadingRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        tenant.activate('public', None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE reading_attempts RESTART IDENTITY')

    def _post(self, path, data, allow_quota=True):
        h = FakeHandler(path, allow_quota=allow_quota)
        if path == '/api/reading/coach':
            self.assertFalse(feature_voice.handle_post_json(h, path, data))
            feature_voice._handle_reading_coach(h, data)
            return h
        self.assertTrue(feature_voice.handle_post_json(h, path, data))
        return h

    def test_passages_filter_and_fallback_hook(self):
        h = FakeHandler('/api/reading/passages?language=es')
        self.assertTrue(feature_voice.handle_get(h, '/api/reading/passages'))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(all(p['language'] == 'es' for p in h.sent[1]['passages']))
        self.assertFalse(feature_voice.handle_get(FakeHandler('/api/reading/passages'), '/api/reading/passages'))
        h2 = FakeHandler('/api/reading/passages?language=mr')
        self.assertTrue(feature_voice.handle_get(h2, '/api/reading/passages'))
        self.assertTrue(all(p['language'] == 'mr' for p in h2.sent[1]['passages']))

    def test_coach_route_requires_language_and_persists_attempt(self):
        self.assertFalse(feature_voice.handle_post_json(FakeHandler(), '/api/reading/coach',
                                                        {'expected': 'Ice floats on water.', 'transcript': 'Ice floats on water.'}))
        self.assertFalse(feature_voice.handle_post_json(FakeHandler('/api/reading/coach'), '/api/reading/coach', {}))
        h = self._post('/api/reading/coach', {
            'language': 'es', 'passage_id': 'es-1',
            'expected': 'El sol sale por el este y se pone por el oeste. Los girasoles siguen la luz durante el día.',
            'transcript': 'El sol sale por el este y se pone por el oeste. Los girasoles siguen la luz durante el dia.',
            'duration_sec': 12.0, 'target_wpm': 120,
        })
        self.assertEqual(h.sent[0], 200)
        b = h.sent[1]
        self.assertTrue(b['ok'])
        self.assertEqual(b['language'], 'es')
        self.assertEqual(b['passage_id'], 'es-1')
        self.assertEqual(b['target_wpm'], 120)
        for key in ('expected_words', 'spoken_words', 'matched_words', 'accuracy_percent', 'errors', 'wpm',
                    'duration_sec', 'pace_label', 'pace_note', 'missing', 'misread', 'extra_words',
                    'feedback', 'passage_echo', 'transcript', 'pi_coach', 'attempt_id'):
            self.assertIn(key, b, key)
        self.assertEqual(b['accuracy_percent'], 95.0)
        with history_db._connect() as conn:
            rows = conn.execute('SELECT * FROM reading_attempts').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['language'], 'es')
        self.assertEqual(rows[0]['passage_id'], 'es-1')
        self.assertAlmostEqual(float(rows[0]['accuracy_percent']), 95.0)
        # Second attempt plus language filter in GET attempts.
        h2 = self._post('/api/reading/coach', {
            'language': 'en', 'expected': 'Ice floats on water.', 'transcript': 'Ice floats on water.',
            'duration_sec': 2.4,
        })
        self.assertEqual(h2.sent[0], 200)
        h3 = self._post('/api/reading/coach', {
            'language': 'es', 'expected': 'El sol sale por el este.', 'transcript': 'El sol sale por el este.',
            'duration_sec': 2.0,
        })
        self.assertEqual(h3.sent[0], 200)
        gl = FakeHandler('/api/reading/attempts?language=es&limit=10')
        self.assertTrue(feature_voice.handle_get(gl, '/api/reading/attempts'))
        self.assertEqual(gl.sent[0], 200)
        data = gl.sent[1]
        self.assertEqual(len(data['attempts']), 2)
        self.assertTrue(all(a['language'] == 'es' for a in data['attempts']))
        self.assertEqual(data['summary']['count'], 2)
        self.assertEqual(len(data['trends']), 2)
        self.assertEqual(data['trends'][0]['created_at'] <= data['trends'][-1]['created_at'], True)
        all_gl = FakeHandler('/api/reading/attempts?limit=10')
        self.assertTrue(feature_voice.handle_get(all_gl, '/api/reading/attempts'))
        self.assertEqual(len(all_gl.sent[1]['attempts']), 3)

    def test_audio_language_hint_quota_and_explain_quota(self):
        calls = []

        def fake_transcribe(audio_b64, mime, language=None):
            calls.append((audio_b64, mime, language))
            return 'El sol sale por el este y se pone por el oeste.', 5.0, 0.1

        import tutor_app
        with mock.patch.object(tutor_app, 'transcribe_upload', side_effect=fake_transcribe):
            h = self._post('/api/reading/coach', {
                'language': 'es', 'expected': 'El sol sale por el este y se pone por el oeste.',
                'audio_b64': 'QUJD', 'mime': 'audio/webm',
            })
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(calls[-1][2], 'es')
        self.assertEqual(h.quota_calls[0][0], 'asr_calls')
        self.assertEqual(h.sent[1]['accuracy_percent'], 100.0)
        # Denied ASR quota never calls transcribe.
        with mock.patch.object(tutor_app, 'transcribe_upload', side_effect=AssertionError('no call')):
            hq = self._post('/api/reading/coach', {
                'language': 'es', 'expected': 'El sol sale.', 'audio_b64': 'QUJD',
            }, allow_quota=False)
        self.assertEqual(hq.sent[0], 429)
        # Optional Pi coach charges chat_turns and stays fail-soft.
        with mock.patch.object(tutor_app, 'pi_reading_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_reading_coach', return_value={'text': 'Nice reading.'}):
            he = self._post('/api/reading/coach', {
                'language': 'en', 'expected': 'Ice floats on water.', 'transcript': 'Ice floats on water.',
                'duration_sec': 2.0, 'explain': True,
            })
        self.assertEqual(he.sent[0], 200)
        self.assertEqual(he.sent[1]['pi_coach'], 'Nice reading.')
        self.assertIn(('chat_turns', 1), he.quota_calls)
        with mock.patch.object(tutor_app, 'pi_reading_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_reading_coach', side_effect=RuntimeError('pi down')):
            hf = self._post('/api/reading/coach', {
                'language': 'en', 'expected': 'Ice floats on water.', 'transcript': 'Ice floats on water.',
                'duration_sec': 2.0, 'explain': True,
            })
        self.assertEqual(hf.sent[0], 200)
        self.assertIsNone(hf.sent[1]['pi_coach'])

    def test_coach_defaults_language_when_omitted(self):
        h = self._post('/api/reading/coach', {
            'expected': 'Ice floats on water.', 'transcript': 'Ice floats on water.', 'duration_sec': 2.0,
        })
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['language'], 'en')

    def test_validation_errors(self):
        cases = [
            ({'language': 'en', 'expected': '', 'transcript': 'x'}, 400),
            ({'language': 'en', 'expected': 'Hello there', 'transcript': ''}, 400),
            ({'language': 'en', 'expected': 'Hello there', 'transcript': 'Hello', 'duration_sec': -1}, 400),
            ({'language': 'en', 'expected': 'Hello there', 'transcript': 'Hello', 'duration_sec': 'abc'}, 400),
            ({'language': 'en', 'expected': 'Hello there', 'transcript': 'Hello', 'target_wpm': 20}, 400),
            ({'language': 'en', 'expected': 'Hello there', 'transcript': 'Hello', 'target_wpm': True}, 400),
        ]
        for payload, code in cases:
            h = self._post('/api/reading/coach', payload)
            self.assertEqual(h.sent[0], code, payload)
            self.assertFalse(h.sent[1]['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
