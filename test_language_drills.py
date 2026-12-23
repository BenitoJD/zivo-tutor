#!/usr/bin/env python3
"""Language roleplay drill tests: deterministic replies, corrections, persistence and routes."""
import os
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_c'

import feature_voice
import history_db
import language_drills
import tenant

DASHES = ('\u2012', '\u2013', '\u2014', '\u2015', '\u2212')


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


class DrillPureTests(unittest.TestCase):
    def test_build_reply_all_languages_bounded_and_deterministic(self):
        for lang in ('en', 'es', 'hi', 'mr'):
            out = language_drills.build_drill_reply(lang, 'beginner', 'cafe', 'Hola, quiero un cafe')
            self.assertIn('reply', out)
            self.assertIn('correction', out)
            self.assertIn('gloss', out)
            self.assertTrue(out['reply'])
            self.assertLessEqual(len(out['reply']), 500)
            self.assertTrue(out['gloss'])
            self.assertIsInstance(out['correction'], dict)
            self.assertIn('corrected', out['correction'])
            self.assertIn('notes', out['correction'])
            for dash in DASHES:
                self.assertNotIn(dash, out['reply'])
                self.assertNotIn(dash, out['gloss'])
            again = language_drills.build_drill_reply(lang, 'beginner', 'cafe', 'Hola, quiero un cafe')
            self.assertEqual(out['reply'], again['reply'])
            self.assertEqual(out['gloss'], again['gloss'])
            self.assertEqual(out['correction'], again['correction'])
        es = language_drills.build_drill_reply('es-ES', 'A1', 'cafe', 'I want cafe')
        self.assertEqual(es['language'], 'es')
        self.assertEqual(es['level'], 'beginner')
        self.assertTrue(any('Spanish' in n for n in es['correction']['notes']))
        hi = language_drills.build_drill_reply('hi', 'advanced', 'market', 'mujhe pani chahiye')
        self.assertTrue(any('Devanagari' in n for n in hi['correction']['notes']))
        self.assertGreaterEqual(len(hi['reply']), 5)

    def test_validation_and_opening(self):
        with self.assertRaises(ValueError):
            language_drills.build_drill_reply('en', 'beginner', 'cafe', '')
        with self.assertRaises(ValueError):
            language_drills.build_drill_reply('en', 'beginner', 'cafe', 123)
        with self.assertRaises(ValueError):
            language_drills.build_drill_reply('en', 'beginner', 'cafe', 'a' * 1001)
        for lang in ('en', 'es', 'hi', 'mr'):
            opening = language_drills.opening_line(lang, 'A2', None)
            self.assertTrue(opening['opening'])
            self.assertEqual(opening['level'], 'beginner')
            self.assertEqual(opening['language'], lang)
        self.assertEqual(language_drills.normalize_level('C1'), 'advanced')
        self.assertEqual(language_drills.normalize_level('b1'), 'intermediate')
        self.assertEqual(language_drills.normalize_level('unknown'), 'beginner')
        self.assertLessEqual(len(language_drills.extract_topic('hola ' * 200, 'es')), 48)


class DrillRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        tenant.activate('public', None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE language_drill_attempts RESTART IDENTITY')

    def _post(self, path, data, allow_quota=True):
        h = FakeHandler(path, allow_quota=allow_quota)
        self.assertTrue(feature_voice.handle_post_json(h, path, data))
        return h

    def test_start_answer_attempts_and_audio(self):
        hs = self._post('/api/language/drill/start', {'language': 'es', 'level': 'beginner', 'scenario': 'cafe'})
        self.assertEqual(hs.sent[0], 200)
        body = hs.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['language'], 'es')
        self.assertEqual(body['level'], 'beginner')
        self.assertEqual(body['scenario'], 'cafe')
        self.assertTrue(body['opening'])
        drill_id = body['drill_id']
        ha = self._post('/api/language/drill/answer', {
            'drill_id': drill_id, 'language': 'es', 'level': 'beginner', 'scenario': 'cafe',
            'learner_text': 'Hola, quiero un cafe por favor.',
        })
        self.assertEqual(ha.sent[0], 200)
        ab = ha.sent[1]
        self.assertTrue(ab['ok'])
        self.assertTrue(ab['reply'])
        self.assertTrue(ab['gloss'])
        self.assertIn('corrected', ab['correction'])
        self.assertTrue(ab['attempt_id'])
        self.assertEqual(ab['drill_id'], drill_id)
        with history_db._connect() as conn:
            rows = conn.execute('SELECT * FROM language_drill_attempts').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['language'], 'es')
        self.assertEqual(rows[0]['learner_text'], 'Hola, quiero un cafe por favor.')
        # Attempts endpoint filters by language.
        gl = FakeHandler('/api/language/drill/attempts?language=es')
        self.assertTrue(feature_voice.handle_get(gl, '/api/language/drill/attempts'))
        self.assertEqual(gl.sent[0], 200)
        self.assertEqual(len(gl.sent[1]['attempts']), 1)
        self.assertEqual(gl.sent[1]['attempts'][0]['reply_text'], ab['reply'])
        self.assertEqual(gl.sent[1]['language'], 'es')
        ghi = FakeHandler('/api/language/drill/attempts?language=hi')
        self.assertTrue(feature_voice.handle_get(ghi, '/api/language/drill/attempts'))
        self.assertEqual(ghi.sent[1]['attempts'], [])
        # Audio input charges asr_calls, uses language hint and persists the attempt.
        calls = []

        def fake_transcribe(audio_b64, mime, language=None):
            calls.append((audio_b64, mime, language))
            return 'नमस्ते, मुझे पानी चाहिए।', 1.2, 0.1

        import tutor_app
        with mock.patch.object(tutor_app, 'transcribe_upload', side_effect=fake_transcribe):
            hmic = self._post('/api/language/drill/answer', {
                'language': 'hi', 'level': 'beginner', 'audio_b64': 'QUJD', 'mime': 'audio/webm',
            })
        self.assertEqual(hmic.sent[0], 200)
        self.assertEqual(calls[-1][2], 'hi')
        self.assertEqual(hmic.quota_calls[0][0], 'asr_calls')
        self.assertEqual(hmic.sent[1]['language'], 'hi')
        self.assertIn('reply', hmic.sent[1])
        # Denied audio quota and empty input fail cleanly.
        hq = self._post('/api/language/drill/answer', {
            'language': 'hi', 'audio_b64': 'QUJD',
        }, allow_quota=False)
        self.assertEqual(hq.sent[0], 429)
        self.assertEqual(self._post('/api/language/drill/answer', {'language': 'en', 'learner_text': '  '}).sent[0], 400)
        self.assertEqual(self._post('/api/language/drill/answer', {'language': 'en'}).sent[0], 400)
        self.assertEqual(self._post('/api/language/drill/answer', {
            'language': 'en', 'learner_text': 'x' * 1001}).sent[0], 400)
        gl2 = FakeHandler('/api/language/drill/attempts?limit=10')
        self.assertTrue(feature_voice.handle_get(gl2, '/api/language/drill/attempts'))
        self.assertEqual(len(gl2.sent[1]['attempts']), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
