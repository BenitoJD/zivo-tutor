#!/usr/bin/env python3
"""Audio lessons tests: deterministic script bounds, segments, persistence and worker."""
import base64
import os
import struct
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_c'

import audio_lessons
import eta_test_support
import feature_voice
import history_db
import job_service
import tenant

DASHES = ('\u2012', '\u2013', '\u2014', '\u2015', '\u2212')


def wav_b64(samples=120):
    data = b'\x00\x00' * samples
    hdr = (b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE' + b'fmt ' +
           struct.pack('<IHHIIHH', 16, 1, 1, 16000, 32000, 2, 16) + b'data' + struct.pack('<I', len(data)))
    return base64.b64encode(hdr + data).decode('ascii')


class FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None
        self.headers = {}
        self.rfile = None

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body)

    def _quota_gate(self, kind, amount=1):
        return True


def script_stats(script):
    words = sum(audio_lessons.count_words(t['text']) for c in script['chapters'] for t in c['turns'])
    chars = sum(len(t['text']) for c in script['chapters'] for t in c['turns'])
    return words, chars


class AudioLessonPureTests(unittest.TestCase):
    def test_build_script_bounds_determinism_and_dashes(self):
        sources = [
            'Ice floats on water because its crystal lattice is less dense than liquid water.',
            ' '.join(['Photosynthesis converts light energy into glucose inside plant cells.'] * 30),
            'Cells store genetic material in the nucleus and use membranes to control what enters and leaves.',
        ]
        for src in sources:
            script = audio_lessons.build_lesson_script(src, title_hint='Cells')
            self.assertEqual(script['title'], 'Cells')
            self.assertTrue(3 <= len(script['chapters']) <= 5)
            self.assertTrue(2 <= len(script['exit_questions']) <= 5)
            words, chars = script_stats(script)
            self.assertGreaterEqual(words, 520)
            self.assertLessEqual(words, 1150)
            self.assertLessEqual(chars, 7500)
            for ch in script['chapters']:
                self.assertTrue(ch['turns'])
                for turn in ch['turns']:
                    self.assertIn(turn['speaker'], ('host', 'guest'))
                    self.assertTrue(turn['text'])
                    for dash in DASHES:
                        self.assertNotIn(dash, turn['text'])
            for q in script['exit_questions']:
                self.assertTrue(q['question'])
                self.assertTrue(q['answer'])
            again = audio_lessons.build_lesson_script(src, title_hint='Cells')
            self.assertEqual(script, again)
            # Validated output round-trips.
            self.assertEqual(audio_lessons.validate_script(script), script)

    def test_build_script_other_languages_and_default_title(self):
        for lang in ('es', 'hi', 'mr'):
            script = audio_lessons.build_lesson_script(
                'El agua circula por el planeta y cambia de estado con la temperatura. ' * 2,
                language=lang)
            words, chars = script_stats(script)
            self.assertGreaterEqual(words, 520, lang)
            self.assertLessEqual(words, 1150, lang)
            self.assertLessEqual(chars, 7500, lang)
            for section in script['chapters']:
                for turn in section['turns']:
                    for dash in DASHES:
                        self.assertNotIn(dash, turn['text'])
        with self.assertRaises(ValueError):
            audio_lessons.build_lesson_script('too short')
        with self.assertRaises(ValueError):
            audio_lessons.build_lesson_script('')

    def test_validate_script_rejects_bounds_and_strips_long_dashes(self):
        good = audio_lessons.build_lesson_script('Ice floats on water because its crystal lattice is less dense than liquid water.')
        with_dash = {'title': 'T', 'subtitle': 'S', 'chapters': [dict(c) for c in good['chapters']],
                     'exit_questions': list(good['exit_questions'])}
        with_dash['chapters'][0]['turns'][0]['text'] = good['chapters'][0]['turns'][0]['text'] + ' extra \u2014 detail'
        cleaned = audio_lessons.validate_script(with_dash)
        for ch in cleaned['chapters']:
            for turn in ch['turns']:
                self.assertNotIn('\u2014', turn['text'])
        bad_chapters = dict(with_dash); bad_chapters['chapters'] = good['chapters'][:2]
        with self.assertRaises(ValueError):
            audio_lessons.validate_script(bad_chapters)
        few_words = {'title': 'T', 'subtitle': 'S', 'exit_questions': good['exit_questions'],
                     'chapters': [{'title': 'A', 'turns': [{'speaker': 'host', 'text': 'tiny text'}]},
                                  {'title': 'B', 'turns': [{'speaker': 'guest', 'text': 'more tiny text'}]},
                                  {'title': 'C', 'turns': [{'speaker': 'host', 'text': 'last tiny text'}]}]}
        with self.assertRaises(ValueError):
            audio_lessons.validate_script(few_words)
        bad_speaker = {'title': 'T', 'subtitle': 'S', 'exit_questions': good['exit_questions'],
                       'chapters': [dict(c) for c in good['chapters']]}
        bad_speaker['chapters'][0]['turns'][0]['speaker'] = 'robot'
        with self.assertRaises(ValueError):
            audio_lessons.validate_script(bad_speaker)
        bad_q = {'title': 'T', 'subtitle': 'S', 'chapters': good['chapters'], 'exit_questions': good['exit_questions'][:1]}
        with self.assertRaises(ValueError):
            audio_lessons.validate_script(bad_q)
        huge = {'title': 'T', 'subtitle': 'S', 'exit_questions': good['exit_questions'],
                'chapters': [{'title': 'A', 'turns': [{'speaker': 'host', 'text': 'word ' * 170} for _ in range(4)]},
                             {'title': 'B', 'turns': [{'speaker': 'guest', 'text': 'word ' * 170} for _ in range(4)]},
                             {'title': 'C', 'turns': [{'speaker': 'host', 'text': 'word ' * 170} for _ in range(4)]}]}
        with self.assertRaises(ValueError):
            audio_lessons.validate_script(huge)

    def test_segment_builder_and_voices(self):
        script = audio_lessons.build_lesson_script('Cells store genetic material in the nucleus.')
        a, b = audio_lessons.default_voices('en')
        segs = audio_lessons.build_tts_segments(script, a, b, 'en')
        expected = sum(len(c['turns']) for c in script['chapters'])
        self.assertEqual(len(segs), expected)
        self.assertEqual([s['i'] for s in segs], list(range(expected)))
        first = segs[0]
        self.assertEqual(first['speaker'], 'host')
        self.assertEqual(first['voice'], a)
        self.assertIn('guest', {s['speaker'] for s in segs})
        self.assertTrue(any(s['voice'] == b for s in segs if s['speaker'] == 'guest'))
        self.assertTrue(all(s['audio_b64'] is None for s in segs))
        self.assertIn('Host:', audio_lessons.build_transcript(script))


class AudioLessonRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        tenant.activate('public', None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE audio_lessons RESTART IDENTITY')

    def _post(self, path, data):
        h = FakeHandler(path)
        self.assertTrue(feature_voice.handle_post_json(h, path, data))
        return h

    def _get(self, path):
        h = FakeHandler(path)
        self.assertTrue(feature_voice.handle_get(h, path.split('?', 1)[0]))
        return h

    def test_create_worker_ready_retry_delete_lifecycle(self):
        synth_calls = []
        def fake_synth(text, *, voice, lang, speed=1.0):
            synth_calls.append((text, voice, lang))
            return {'audio_b64': wav_b64(), 'adur': 1.5, 'secs': 0.01, 'key': 'k%d' % len(synth_calls), 'timing': None}
        with mock.patch.object(audio_lessons, 'start_background_synthesis', return_value=None) as starter:
            h = self._post('/api/audio_lessons', {
                'source_kind': 'text', 'text': 'Cells store genetic material in the nucleus and use membranes to control transport.',
                'source_label': 'Cell biology', 'language': 'en', 'voices': ['arthur', 'nora'],
            })
        self.assertEqual(h.sent[0], 202)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['status'], 'generating')
        lesson = body['lesson']
        lid = lesson['id']
        self.assertEqual(lesson['title'], 'Cell biology')
        self.assertTrue(any(lesson['script'].get('chapters')))
        starter.assert_called_once_with(lid)
        # Synchronous worker pass with mocked synthesis.
        with mock.patch.object(audio_lessons, 'synthesize_text', side_effect=fake_synth):
            ready = audio_lessons.synthesize_lesson(lid)
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['progress'], 100)
        self.assertTrue(ready['segments'])
        self.assertTrue(all(s['audio_b64'] for s in ready['segments']))
        self.assertAlmostEqual(ready['duration_sec'], 1.5 * len(ready['segments']), places=2)
        self.assertEqual(len(ready['chapters']), 3)
        first_mark = ready['chapters'][0]
        self.assertIn('first_segment', first_mark)
        self.assertIn('start_sec', first_mark)
        self.assertLess(first_mark['start_sec'], first_mark['end_sec'])
        self.assertEqual(len(ready['exit_questions']), 3)
        self.assertTrue(ready['completed_at'])
        # GET detail and list expose the ready lesson.
        hg = self._get('/api/audio_lessons/%d' % lid)
        self.assertEqual(hg.sent[0], 200)
        self.assertEqual(hg.sent[1]['lesson']['status'], 'ready')
        hl = self._get('/api/audio_lessons?limit=5')
        self.assertEqual(hl.sent[0], 200)
        self.assertEqual(hl.sent[1]['lessons'][0]['id'], lid)
        # Retry resets to generating and restarts the worker.
        with mock.patch.object(audio_lessons, 'start_background_synthesis', return_value=None) as starter2:
            hr = self._post('/api/audio_lessons/%d/retry' % lid, {})
        self.assertEqual(hr.sent[0], 202)
        self.assertEqual(hr.sent[1]['lesson']['status'], 'generating')
        starter2.assert_called_once_with(lid)
        # Failure path records a clear error.
        with mock.patch.object(audio_lessons, 'synthesize_text', side_effect=RuntimeError('On-device speech synthesis is unavailable.')):
            failed = audio_lessons.synthesize_lesson(lid)
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('speech synthesis is unavailable', failed['error'])
        # Retry again then delete.
        with mock.patch.object(audio_lessons, 'start_background_synthesis', return_value=None):
            self._post('/api/audio_lessons/%d/retry' % lid, {})
        hd = FakeHandler('/api/audio_lessons/%d' % lid)
        self.assertTrue(feature_voice.handle_delete(hd, '/api/audio_lessons/%d' % lid))
        self.assertEqual(hd.sent[0], 200)
        self.assertTrue(hd.sent[1]['deleted'])
        hg2 = self._get('/api/audio_lessons/%d' % lid)
        self.assertEqual(hg2.sent[0], 404)
        hd2 = FakeHandler('/api/audio_lessons/%d' % lid)
        self.assertTrue(feature_voice.handle_delete(hd2, '/api/audio_lessons/%d' % lid))
        self.assertEqual(hd2.sent[0], 404)

    def test_sources_validation_and_errors(self):
        with mock.patch.object(audio_lessons, 'start_background_synthesis', return_value=None):
            # Notes source pulls plain text via history_db.get_note.
            note = history_db.save_note(
                title='Cell notes', subtitle='Biology',
                content={'title': 'Cell notes', 'subtitle': 'Biology', 'sections': [
                    {'heading': 'Cells', 'points': [
                        'Cells are the basic unit of life and contain genetic material in the nucleus.',
                        'The cell membrane controls which substances enter and leave the cell.',
                        'Mitochondria release energy from glucose through cellular respiration.',
                    ]}
                ]})
            hn = self._post('/api/audio_lessons', {'source_kind': 'notes', 'source_ref': note['id'], 'language': 'en'})
            self.assertEqual(hn.sent[0], 202)
            self.assertTrue(hn.sent[1]['lesson']['script']['chapters'])
            # Pasted text can override saved notes (unsaved edits).
            hnt = self._post('/api/audio_lessons', {
                'source_kind': 'notes', 'source_ref': note['id'],
                'text': 'Edited notes about cells and energy with enough words to build a lesson.',
            })
            self.assertEqual(hnt.sent[0], 202)
            # Recap source.
            rec = history_db.save_session_recap(
                'We decided to review osmosis tomorrow. Remember that ATP is energy currency in cells. '
                'I am still unsure about mitosis and the cell cycle. Great session overall with many notes.',
                duration_sec=10.0)
            hrc = self._post('/api/audio_lessons', {'source_kind': 'recap', 'source_ref': rec['id']})
            self.assertEqual(hrc.sent[0], 202)
            # Document source.
            doc = history_db.save_document(
                'cells.txt', 'txt', 'Photosynthesis converts light energy, water and carbon dioxide into glucose and oxygen inside plant cells. ' * 2,
                sha256='a' * 64, bytes_len=120, mime='text/plain')
            doc_id = (doc.get('document') or doc).get('id')
            hdoc = self._post('/api/audio_lessons', {'source_kind': 'document', 'source_ref': doc_id})
            self.assertEqual(hdoc.sent[0], 202)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'notes', 'source_ref': 999999}).sent[0], 404)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'recap', 'source_ref': 999999}).sent[0], 404)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'document', 'source_ref': 'doc-missing'}).sent[0], 404)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'text', 'text': ''}).sent[0], 400)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'text', 'text': 'short'}).sent[0], 400)
        self.assertEqual(self._post('/api/audio_lessons', {'source_kind': 'bad', 'text': 'x' * 100}).sent[0], 400)
        self.assertEqual(self._post('/api/audio_lessons/999999/retry', {}).sent[0], 404)

    def test_audio_lesson_eta_and_resume_skips_completed_segments(self):
        eta_test_support.clear_eta_tables()
        stop, threads = eta_test_support.start_workers(clear_pending=False)
        synth_calls = []

        def fake_synth(text, *, voice, lang, speed=1.0):
            synth_calls.append(text)
            return {'audio_b64': wav_b64(), 'adur': 1.0, 'secs': 0.01, 'key': 'k%d' % len(synth_calls), 'timing': None}

        self.addCleanup(eta_test_support.stop_workers, stop, threads)
        # Create a lesson via API without mocking start_background_synthesis so it queues via native ETA.
        with mock.patch.object(audio_lessons, 'synthesize_text', side_effect=fake_synth):
            h = self._post('/api/audio_lessons', {
                'source_kind': 'text',
                'text': 'Cells store genetic material in the nucleus and use membranes to control transport.',
                'source_label': 'Cell biology job', 'language': 'en', 'voices': ['arthur', 'nora'],
            })
            self.assertEqual(h.sent[0], 202)
            lid = h.sent[1]['lesson']['id']
            deadline = __import__('time').time() + 10.0
            lesson = None
            while __import__('time').time() < deadline:
                lesson = audio_lessons.get_lesson(lid)
                if lesson and lesson.get('status') in ('ready', 'failed'):
                    break
                __import__('time').sleep(0.05)
        self.assertIsNotNone(lesson)
        self.assertEqual(lesson['status'], 'ready', lesson)
        self.assertTrue(synth_calls)
        jobs = job_service.list_jobs('public', kind='audio_lesson', limit=5)
        self.assertTrue(any(j['status'] == 'ready' and (j.get('result') or {}).get('lesson_id') == lid for j in jobs), jobs)

        # Resume path: mark back to generating with first segment already populated, ensure no duplicate TTS call.
        first_only = [lesson['segments'][0]]
        audio_lessons._update_row(lid, status='generating', segments=first_only, progress=10)
        resumed_calls = []

        def fake_resume_synth(text, *, voice, lang, speed=1.0):
            resumed_calls.append(text)
            return {'audio_b64': wav_b64(), 'adur': 1.0, 'secs': 0.01, 'key': 'rk%d' % len(resumed_calls), 'timing': None}

        with mock.patch.object(audio_lessons, 'synthesize_text', side_effect=fake_resume_synth):
            resumed = audio_lessons.synthesize_lesson(lid)
        self.assertEqual(resumed['status'], 'ready')
        self.assertEqual(len(resumed_calls), len(lesson['segments']) - 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
