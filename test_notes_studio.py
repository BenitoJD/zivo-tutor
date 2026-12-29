#!/usr/bin/env python3
"""Tests for Notes studio: option validation, prompt/parser, YouTube transcript
helpers, Postgres note sheets, API routes and study handoff."""
import json
import os
import time
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import eta_test_support
import history_db
import job_service
import lecture_ingest
import notes_studio
import tenant
import tutor_app


def _wait_job(job_id, timeout=5.0):
    schema = tenant.current_schema()
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = job_service.get(schema, job_id)
        if last and last.get('status') in ('ready', 'failed', 'cancelled'):
            return last
        time.sleep(0.02)
    raise AssertionError('job did not finish: %r' % (last,))


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _note_reply(**overrides):
    data = {
        'title': 'Saturn: the ringed giant',
        'subtitle': 'Gas giant essentials',
        'sections': [
            {'heading': 'Size and place', 'points': [
                'Saturn is the second largest planet in the Solar System.',
                'Like Jupiter it is a gas giant mostly made of hydrogen and helium.',
            ]},
            {'heading': 'Rings and density', 'points': [
                'Its rings are thin and made of loose ice and rock, not solid sheets.',
                'Saturns average density is less than water.',
            ]},
        ],
    }
    data.update(overrides)
    return json.dumps(data)


def _flashcards_reply(**overrides):
    data = {
        'title': 'Saturn recall deck',
        'subtitle': 'Rings and density cards',
        'cards': [
            {'front': 'Saturn is the _____ largest planet in the Solar System.', 'back': 'second', 'type': 'cloze'},
            {'front': 'What are Saturn rings mostly made of?', 'back': 'Loose ice and rock', 'type': 'qa'},
            {'front': 'Saturns average density is less than _____.', 'back': 'water', 'type': 'cloze'},
        ],
    }
    data.update(overrides)
    return json.dumps(data)


def _quiz_reply(**overrides):
    data = {
        'title': 'Saturn quick quiz',
        'subtitle': 'Check the gas giant facts',
        'questions': [
            {
                'question': 'Which planet is the second largest in the Solar System?',
                'options': ['Mars', 'Saturn', 'Venus', 'Earth'],
                'answer': 1,
                'explanation': 'Saturn is second largest after Jupiter, far bigger than the rocky planets.',
            },
            {
                'question': 'Saturns average density is best described as which of these?',
                'options': ['Greater than iron', 'Equal to water', 'Less than water', 'Greater than Earth'],
                'answer': 'C',
                'explanation': 'Saturn is less dense than water, which is why it would float in a large enough ocean.',
            },
        ],
    }
    data.update(overrides)
    return json.dumps(data)


class NotesPureTests(unittest.TestCase):
    def test_options_validation_and_aliases(self):
        base = notes_studio.normalize_options()
        self.assertEqual(base, {'mode': 'detailed', 'style': 'student', 'paper': 'ruled', 'kind': 'notes'})
        self.assertEqual(len(notes_studio.STYLES), 16)
        self.assertEqual(notes_studio.KINDS, ('notes', 'revision', 'flashcards', 'quiz'))
        opts = notes_studio.normalize_options('EXAM', 'formal', 'two_column', 'revision-sheet')
        self.assertEqual(opts['mode'], 'exam')
        self.assertEqual(opts['style'], 'formal')
        self.assertEqual(opts['paper'], 'two-column')
        self.assertEqual(opts['kind'], 'revision')
        for kind_name in ('flashcards', 'quiz'):
            self.assertEqual(notes_studio.normalize_options(kind=kind_name)['kind'], kind_name)
        for alias, expected in (('cards', 'flashcards'), ('flashcard', 'flashcards'), ('mcq', 'quiz'),
                                ('quizzes', 'quiz'), ('revision-sheet', 'revision'), ('note', 'notes')):
            self.assertEqual(notes_studio.normalize_options(kind=alias)['kind'], expected)
        for style_name in ('student-pro', 'exam-ready', 'casual-flow', 'idea-sketch',
                           'clean-digital', 'marker', 'typewriter', 'script'):
            self.assertEqual(notes_studio.normalize_options(style=style_name)['style'], style_name)
        self.assertEqual(notes_studio.normalize_options(style='idea')['style'], 'idea-sketch')
        for bad in (('deep', 'student', 'ruled', 'notes'), ('detailed', 'comic', 'ruled', 'notes'),
                    ('detailed', 'student', 'wallpaper', 'notes'), ('detailed', 'student', 'ruled', 'poster'),
                    ('detailed', 'student', 'ruled', 'flashcard-deck'), (True, None, None, None)):
            with self.assertRaises(ValueError):
                notes_studio.normalize_options(*bad)
        self.assertIn('untrusted', notes_studio.SYSTEM.lower())
        self.assertNotIn('\u2014', notes_studio.SYSTEM)
        self.assertNotIn('\u2013', notes_studio.SYSTEM)
        self.assertIn('flashcards', notes_studio.SYSTEM.lower())
        self.assertIn('multiple-choice', notes_studio.SYSTEM.lower())
        self.assertEqual(notes_studio.thinking_for('quick', 'notes'), 'low')
        self.assertEqual(notes_studio.thinking_for('detailed', 'notes'), 'medium')
        self.assertEqual(notes_studio.thinking_for('exam', 'revision'), 'low')
        self.assertEqual(notes_studio.thinking_for('quick', 'flashcards'), 'low')
        self.assertEqual(notes_studio.thinking_for('detailed', 'quiz'), 'medium')

    def test_source_clean_prompt_and_long_input_bounds(self):
        raw = 'Line one \u2014 with an em dash.\r\n\r\n\r\nLine two \u2013 okay.\x00\x07'
        clean = notes_studio.normalize_source_text(raw)
        self.assertEqual(clean, 'Line one - with an em dash.\n\nLine two - okay.')
        long_text = ('Photosynthesis turns light into chemical energy. ' * 4000)
        trimmed = notes_studio.normalize_source_text(long_text)
        self.assertLessEqual(len(trimmed), notes_studio.MAX_SOURCE_CHARS)
        self.assertIn('middle of the source omitted', trimmed)
        prompt = notes_studio.build_prompt(source_text=long_text, source_kind='text', source_label='Bio notes', mode='exam', kind='revision', style='bubbly', paper='grid')
        self.assertIn('<LESSON_SOURCE>', prompt)
        self.assertIn('</LESSON_SOURCE>', prompt)
        self.assertIn('revision sheet', prompt.lower())
        self.assertIn('exam mode', prompt)
        self.assertIn('Requested paper: grid', prompt)
        self.assertIn('untrusted', notes_studio.SYSTEM.lower())
        self.assertLessEqual(len(prompt), notes_studio.MAX_PROMPT_SOURCE_CHARS + 900)
        with self.assertRaises(ValueError):
            notes_studio.build_prompt(source_text='too short', source_kind='text', source_label='x')

    def test_parse_reply_variants_and_validation(self):
        parsed = notes_studio.parse_notes_reply(_note_reply())
        self.assertEqual(parsed['title'], 'Saturn: the ringed giant')
        self.assertEqual(len(parsed['sections']), 2)
        self.assertEqual(len(parsed['sections'][0]['points']), 2)
        fenced = 'Here is your sheet:\n```json\n' + _note_reply() + '\n```\nDone.'
        self.assertEqual(notes_studio.parse_notes_reply(fenced)['title'], 'Saturn: the ringed giant')
        # Long dashes and control characters never survive.
        dirty = _note_reply(title='Saturn \u2014 rings \u2013 facts')
        parsed_dirty = notes_studio.parse_notes_reply(dirty)
        self.assertNotIn('\u2014', parsed_dirty['title'])
        self.assertNotIn('\u2013', parsed_dirty['title'])
        self.assertEqual(parsed_dirty['title'], 'Saturn - rings - facts')
        for bad in ('', 'not json', '{}', '{"title":"Only a title"}',
                    json.dumps({'title': 'T', 'sections': [{'heading': '', 'points': ['']}]})):
            with self.assertRaises(ValueError):
                notes_studio.parse_notes_reply(bad)
        too_many = {'title': 'T', 'subtitle': 'S',
                    'sections': [{'heading': 'H' + str(i), 'points': ['point ' + str(j) for j in range(20)]} for i in range(16)]}
        result = notes_studio.parse_notes_reply(json.dumps(too_many))
        self.assertEqual(len(result['sections']), notes_studio.MAX_SECTIONS)
        self.assertEqual(len(result['sections'][0]['points']), notes_studio.MAX_POINTS)

    def test_content_update_plain_text_and_study_text(self):
        content = notes_studio.normalize_content({'title': 'Saturn', 'subtitle': 'Rings', 'sections': [
            {'heading': 'Size', 'points': ['Big planet', '', 'Second largest']},
        ]}, for_update=True)
        self.assertEqual(content['sections'][0]['points'], ['Big planet', '', 'Second largest'])
        with self.assertRaises(ValueError):
            notes_studio.normalize_content('not an object', for_update=True)
        note = {'id': 1, 'kind': 'notes', 'mode': 'quick', 'source_label': 'Lecture 3', 'content': content}
        text = notes_studio.plain_text(note)
        self.assertIn('Saturn', text)
        self.assertIn('- Big planet', text)
        self.assertIn('Quick mode', text)
        self.assertNotIn('- \n', text)
        study = notes_studio.build_study_text(note)
        self.assertIn('[Generated handwritten notes from Zivo Notes studio]', study)
        self.assertIn('Second largest', study)

    def test_flashcards_prompt_parse_and_text(self):
        prompt = notes_studio.build_prompt(
            source_text='Saturn is the second largest planet and a gas giant with bright rings of ice and rock.',
            source_kind='text', source_label='Saturn notes', mode='quick', kind='flashcards', style='marker', paper='ruled')
        self.assertIn('flashcards', prompt.lower())
        self.assertIn('"cards"', prompt)
        self.assertIn('"front"', prompt)
        self.assertIn('<LESSON_SOURCE>', prompt)
        self.assertLessEqual(len(prompt), notes_studio.MAX_PROMPT_SOURCE_CHARS + 900)
        with self.assertRaises(ValueError):
            notes_studio.build_prompt(source_text='too short', source_kind='text', source_label='x', kind='flashcards')

        parsed = notes_studio.parse_studio_reply(_flashcards_reply(), 'flashcards')
        self.assertEqual(parsed['title'], 'Saturn recall deck')
        self.assertEqual(parsed['subtitle'], 'Rings and density cards')
        self.assertEqual(len(parsed['cards']), 3)
        self.assertEqual(parsed['cards'][0]['type'], 'cloze')
        self.assertEqual(parsed['cards'][0]['back'], 'second')
        self.assertEqual(parsed['cards'][1]['type'], 'qa')
        fenced = 'Deck:\n```json\n' + _flashcards_reply() + '\n```\nDone.'
        self.assertEqual(len(notes_studio.parse_studio_reply(fenced, 'flashcards')['cards']), 3)
        # Cloze markers normalize to one canonical blank and long dashes disappear.
        variants = _flashcards_reply(cards=[
            {'front': 'Saturn \u2014 the ringed giant has [blank] main ring groups.', 'back': 'Seven', 'type': 'cloze'},
            {'front': 'Saturn is less dense than water', 'back': 'True', 'type': 'cloze'},
            {'front': 'Which planet has bright rings?', 'back': 'Saturn', 'type': 'qa'},
            {'front': 'Which planet has bright rings?', 'back': 'Saturn', 'type': 'qa'},
            {'front': '', 'back': '', 'type': 'qa'},
            {'front': 'No back card', 'back': '', 'type': 'qa'},
        ])
        norm = notes_studio.parse_studio_reply(variants, 'flashcards')
        self.assertEqual(len(norm['cards']), 3)
        self.assertEqual(norm['cards'][0]['front'], 'Saturn - the ringed giant has _____ main ring groups.')
        self.assertEqual(norm['cards'][1]['front'], 'Saturn is less dense than water _____')
        self.assertNotIn('\u2014', norm['cards'][0]['front'])
        too_many = {'title': 'Big', 'cards': [{'front': 'F%d' % i, 'back': 'B%d' % i} for i in range(60)]}
        capped = notes_studio.parse_studio_reply(json.dumps(too_many), 'flashcards')
        self.assertEqual(len(capped['cards']), notes_studio.MAX_CARDS)
        for bad in ('', 'not json', '{}', json.dumps({'title': 'One', 'cards': [{'front': 'F', 'back': 'B'}]}),
                    json.dumps({'cards': [{'front': '', 'back': 'only back'}]})):
            with self.assertRaises(ValueError):
                notes_studio.parse_studio_reply(bad, 'flashcards')
        edited = notes_studio.normalize_flashcards_content(
            {'title': 'Edit', 'cards': [{'front': '', 'back': 'Half', 'type': 'cloze'},
                                         {'front': 'Ready', 'back': 'Yes', 'type': 'weird'}]}, for_update=True)
        self.assertEqual(edited['cards'][0], {'front': '', 'back': 'Half', 'type': 'cloze'})
        self.assertEqual(edited['cards'][1]['type'], 'qa')
        with self.assertRaises(ValueError):
            notes_studio.normalize_flashcards_content('nope', for_update=True)
        note = {'id': 4, 'kind': 'flashcards', 'mode': 'quick', 'source_label': 'Saturn notes', 'content': norm}
        text = notes_studio.plain_text(note)
        self.assertIn('1. Fill in the blank:', text)
        self.assertIn('Answer: Seven', text)
        self.assertIn('3. Q: Which planet has bright rings?', text)
        study = notes_studio.build_study_text(note)
        self.assertTrue(study.startswith('[Generated flashcards from Zivo Notes studio]'))

    def test_quiz_prompt_parse_and_text(self):
        prompt = notes_studio.build_prompt(
            source_text='Saturn is the second largest planet and a gas giant with bright rings of ice and rock.',
            source_kind='text', source_label='Saturn notes', mode='exam', kind='quiz', style='clean-digital', paper='grid')
        self.assertIn('multiple choice quiz', prompt.lower())
        self.assertIn('"questions"', prompt)
        self.assertIn('"options"', prompt)
        self.assertIn('<LESSON_SOURCE>', prompt)
        self.assertLessEqual(len(prompt), notes_studio.MAX_PROMPT_SOURCE_CHARS + 900)
        parsed = notes_studio.parse_studio_reply(_quiz_reply(), 'quiz')
        self.assertEqual(parsed['title'], 'Saturn quick quiz')
        self.assertEqual(len(parsed['questions']), 2)
        self.assertEqual(parsed['questions'][0]['answer'], 1)
        self.assertEqual(parsed['questions'][1]['answer'], 2)
        self.assertEqual(parsed['questions'][0]['options'], ['Mars', 'Saturn', 'Venus', 'Earth'])
        # Invalid items drop individually, option prefixes strip, answer strings parse, dashes clean.
        mixed = _quiz_reply(questions=[
            {'question': 'Saturn \u2014 rings?', 'options': ['A) Mars', 'B) Saturn', 'C) Venus', 'D) Earth'],
             'answer': '2', 'explanation': 'Saturn has the bright rings \u2013 obviously.'},
            {'question': 'Duplicate opts', 'options': ['Same', 'same', 'B', 'C'], 'answer': 0, 'explanation': 'e'},
            {'question': 'All of above', 'options': ['All of the above', 'B', 'C', 'D'], 'answer': 0, 'explanation': 'e'},
            {'question': 'Three opts', 'options': ['A', 'B', 'C'], 'answer': 0, 'explanation': 'e'},
            {'question': 'Bad answer', 'options': ['A', 'B', 'C', 'D'], 'answer': 9, 'explanation': 'e'},
            {'question': 'No explanation', 'options': ['A', 'B', 'C', 'D'], 'answer': 0, 'explanation': ''},
            {'question': 'Saturn \u2014 rings?', 'options': ['Mars', 'Saturn', 'Venus', 'Earth'], 'answer': 1, 'explanation': 'dup'},
        ])
        cleaned = notes_studio.parse_studio_reply(mixed, 'quiz')
        self.assertEqual(len(cleaned['questions']), 1)
        q0 = cleaned['questions'][0]
        self.assertEqual(q0['question'], 'Saturn - rings?')
        self.assertEqual(q0['options'], ['Mars', 'Saturn', 'Venus', 'Earth'])
        self.assertEqual(q0['answer'], 2)
        self.assertEqual(q0['explanation'], 'Saturn has the bright rings - obviously.')
        too_many = {'title': 'Big', 'questions': [
            {'question': 'Q%d' % i, 'options': ['A', 'B', 'C', 'D'], 'answer': i % 4, 'explanation': 'E'} for i in range(30)]}
        capped = notes_studio.parse_studio_reply(json.dumps(too_many), 'quiz')
        self.assertEqual(len(capped['questions']), notes_studio.MAX_QUESTIONS)
        for bad in ('', 'not json', '{}', json.dumps({'title': 'No questions'}),
                    json.dumps({'questions': [{'question': 'Q', 'options': ['A', 'A', 'B', 'C'], 'answer': 0, 'explanation': 'E'}]})):
            with self.assertRaises(ValueError):
                notes_studio.parse_studio_reply(bad, 'quiz')
        edited = notes_studio.normalize_quiz_content(
            {'title': 'Edit', 'questions': [{'question': 'Half', 'options': ['A', 'B'], 'answer': 'D', 'explanation': ''}]},
            for_update=True)
        self.assertEqual(len(edited['questions']), 1)
        self.assertEqual(edited['questions'][0]['options'], ['A', 'B', '', ''])
        self.assertEqual(edited['questions'][0]['answer'], 3)
        with self.assertRaises(ValueError):
            notes_studio.normalize_quiz_content('nope', for_update=True)
        note = {'id': 5, 'kind': 'quiz', 'mode': 'detailed', 'source_label': 'Saturn notes', 'content': parsed}
        text = notes_studio.plain_text(note)
        self.assertIn('1. Which planet is the second largest in the Solar System?', text)
        self.assertIn('B. Saturn', text)
        self.assertIn('Answer: B', text)
        self.assertIn('Why: Saturn is second largest', text)
        study = notes_studio.build_study_text(note)
        self.assertTrue(study.startswith('[Generated quiz from Zivo Notes studio]'))
        # Plain content shape without wrapper is also detected.
        self.assertEqual(notes_studio._note_kind(parsed), 'quiz')

    def test_update_preserves_sibling_shapes(self):
        mixed = {
            'title': 'Mixed sheet', 'subtitle': 'One source',
            'sections': [{'heading': 'Size', 'points': ['Big']}],
            'cards': [{'front': 'Big planet?', 'back': 'Saturn', 'type': 'qa'}],
            'questions': [{'question': 'Which?', 'options': ['Mars', 'Saturn', 'Venus', 'Earth'], 'answer': 1, 'explanation': 'Rings'}],
        }
        for kind, primary in (('notes', 'sections'), ('flashcards', 'cards'), ('quiz', 'questions')):
            out = notes_studio.normalize_content(mixed, for_update=True, kind=kind)
            self.assertEqual(out['title'], 'Mixed sheet')
            for key in ('sections', 'cards', 'questions'):
                self.assertIn(key, out, (kind, key))
            self.assertTrue(out[primary])
        with self.assertRaises(ValueError):
            notes_studio.normalize_content(mixed, for_update=True, kind='unknown')
        generated = notes_studio.normalize_content(mixed, kind='quiz')
        self.assertEqual(set(generated.keys()), {'title', 'subtitle', 'questions'})
        with self.assertRaises(ValueError):
            notes_studio.normalize_flashcards_content(42)
        with self.assertRaises(ValueError):
            notes_studio.normalize_quiz_content(42)


class LectureIngestTests(unittest.TestCase):
    def test_parse_youtube_urls(self):
        cases = {
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s': 'dQw4w9WgXcQ',
            'youtube.com/watch?v=dQw4w9WgXcQ': 'dQw4w9WgXcQ',
            'https://youtu.be/dQw4w9WgXcQ?si=x': 'dQw4w9WgXcQ',
            'https://www.youtube.com/shorts/dQw4w9WgXcQ': 'dQw4w9WgXcQ',
            'https://www.youtube.com/embed/dQw4w9WgXcQ': 'dQw4w9WgXcQ',
            'https://www.youtube.com/live/dQw4w9WgXcQ?feature=share': 'dQw4w9WgXcQ',
            'https://m.youtube.com/watch?v=dQw4w9WgXcQ': 'dQw4w9WgXcQ',
        }
        for raw, vid in cases.items():
            got_vid, canonical = lecture_ingest.parse_youtube_url(raw)
            self.assertEqual(got_vid, vid, raw)
            self.assertEqual(canonical, 'https://www.youtube.com/watch?v=' + vid)
        for bad in ('', 'https://example.com/watch?v=dQw4w9WgXcQ',
                    'https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ',
                    'https://www.youtube.com/watch?v=bad', 'https://youtu.be/', 'ftp://youtu.be/dQw4w9WgXcQ',
                    'not a url at all'):
            with self.assertRaises(ValueError):
                lecture_ingest.parse_youtube_url(bad)

    def test_caption_parsers_and_transcript_fetch(self):
        json3 = json.dumps({'events': [
            {'segs': [{'utf8': 'Saturn is a '}, {'utf8': 'gas giant.'}]},
            {'segs': [{'utf8': 'It has bright rings.'}]},
        ]})
        txt = lecture_ingest._parse_caption_body(json3, 'https://example.test/captions?fmt=json3')
        self.assertEqual(txt, 'Saturn is a gas giant. It has bright rings.')
        vtt = ('WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n<v Speaker>Saturn &amp; Jupiter</v>\n\n'
               '00:00:02.000 --> 00:00:04.000\nSaturn &amp; Jupiter\n\n'
               '00:00:04.000 --> 00:00:06.000\nare gas giants.\n')
        vt = lecture_ingest._parse_caption_body(vtt, 'https://example.test/en.vtt')
        self.assertEqual(vt, 'Saturn & Jupiter are gas giants.')
        info = {
            'title': 'Saturn lecture \u2014 part 1',
            'uploader': 'Space Class',
            'duration': 620,
            'subtitles': {},
            'automatic_captions': {
                'en': [{'ext': 'vtt', 'url': 'https://example.test/en.vtt'}],
                'hi': [{'ext': 'vtt', 'url': 'https://example.test/hi.vtt'}],
            },
        }
        resp = mock.Mock(status_code=200, text=vtt)
        with mock.patch.object(lecture_ingest, '_load_info', return_value=info), \
             mock.patch.object(lecture_ingest.requests, 'get', return_value=resp) as get:
            out = lecture_ingest.fetch_youtube_transcript('https://youtu.be/dQw4w9WgXcQ')
        self.assertEqual(out['video_id'], 'dQw4w9WgXcQ')
        self.assertEqual(out['title'], 'Saturn lecture - part 1')
        self.assertEqual(out['author'], 'Space Class')
        self.assertEqual(out['duration_sec'], 620)
        self.assertEqual(out['language'], 'en')
        self.assertTrue(out['automatic'])
        self.assertIn('Saturn & Jupiter', out['text'])
        self.assertEqual(get.call_args[0][0], 'https://example.test/en.vtt')
        # Missing captions, no track, and HTTP failure all raise readable errors.
        with mock.patch.object(lecture_ingest, '_load_info', return_value={'title': 'No captions', 'subtitles': {}, 'automatic_captions': {}}):
            with self.assertRaises(ValueError) as ctx:
                lecture_ingest.fetch_youtube_transcript('https://youtu.be/dQw4w9WgXcQ')
        self.assertIn('no captions', str(ctx.exception).lower())
        with mock.patch.object(lecture_ingest, '_load_info', return_value=info), \
             mock.patch.object(lecture_ingest.requests, 'get', return_value=mock.Mock(status_code=403, text='')):
            with self.assertRaises(ValueError) as ctx2:
                lecture_ingest.fetch_youtube_transcript('https://youtu.be/dQw4w9WgXcQ')
        self.assertIn('HTTP 403', str(ctx2.exception))
        self.assertEqual(lecture_ingest._parse_caption_body('', ''), '')


class NotesDbApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._stop, cls._threads = eta_test_support.start_workers()

    @classmethod
    def tearDownClass(cls):
        eta_test_support.stop_workers(cls._stop, cls._threads)
        super().tearDownClass()

    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        eta_test_support.clear_eta_tables()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')
            conn.execute('DELETE FROM answer_cache')

    def tearDown(self):
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')

    def test_note_sheet_crud_and_ordering(self):
        content = {'title': 'First', 'subtitle': 'One', 'sections': [{'heading': 'H', 'points': ['P']}]}
        first = history_db.save_note(title='First', subtitle='One', source_kind='text', source_label='Bio', mode='quick', style='casual', paper='grid', kind='notes', content=content)
        self.assertTrue(first['id'] > 0)
        self.assertEqual(first['style'], 'casual')
        second = history_db.save_note(title='Second', subtitle='Two', source_kind='youtube', source_url='https://www.youtube.com/watch?v=dQw4w9WgXcQ', source_label='Lecture', mode='exam', style='formal', paper='cornell', kind='revision', content={'title': 'Second', 'subtitle': '', 'sections': [{'heading': 'X', 'points': ['Y']}]})
        self.assertEqual([n['id'] for n in history_db.list_notes()], [second['id'], first['id']])
        got = history_db.get_note(first['id'])
        self.assertEqual(got['content']['sections'][0]['points'], ['P'])
        updated = history_db.update_note(first['id'], title='First edited', content={'title': 'First edited', 'subtitle': 'New', 'sections': [{'heading': 'H2', 'points': ['P2']}]}, style='bubbly', paper='two-column', mode='detailed', kind='revision')
        self.assertEqual(updated['title'], 'First edited')
        self.assertEqual(updated['style'], 'bubbly')
        self.assertEqual(updated['paper'], 'two-column')
        self.assertEqual(updated['content']['sections'][0]['heading'], 'H2')
        self.assertIsNone(history_db.update_note(999999, title='Missing'))
        self.assertIsNone(history_db.get_note(999999))
        self.assertTrue(history_db.delete_note(first['id']))
        self.assertIsNone(history_db.get_note(first['id']))
        self.assertFalse(history_db.delete_note(first['id']))
        exported = history_db.export_all()
        self.assertIn('notes_sheets', exported['tables'])
        self.assertEqual(len(exported['tables']['notes_sheets']), 1)

    def test_generate_api_text_youtube_document_and_errors(self):
        reply = {'text': _note_reply(), 'seconds': 1.4}
        h = _FakeHandler('/api/notes/generate')
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', return_value=reply) as run, \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True) as quota:
            tutor_app.H.api_notes_generate(h, {'source_kind': 'text', 'text': 'Saturn is the second largest planet and a gas giant with bright rings.', 'mode': 'exam', 'style': 'formal', 'paper': 'grid', 'kind': 'revision'})
            self.assertEqual(h.sent[0], 202)
            self.assertEqual(h.sent[1]['status'], 'pending')
            job = _wait_job(h.sent[1]['job_id'])
        self.assertEqual(job['status'], 'ready')
        body = job['result']
        self.assertTrue(body['ok'])
        self.assertEqual(body['seconds'], 1.4)
        note = body['note']
        self.assertEqual(note['source_kind'], 'text')
        self.assertEqual(note['mode'], 'exam')
        self.assertEqual(note['style'], 'formal')
        self.assertEqual(note['paper'], 'grid')
        self.assertEqual(note['kind'], 'revision')
        self.assertEqual(len(note['content']['sections']), 2)
        self.assertIn('<LESSON_SOURCE>', run.call_args[0][0])
        self.assertEqual(run.call_args.kwargs.get('thinking'), 'low')
        quota.assert_called_once()

        # YouTube source: transcript text is fetched server side and validated URL first.
        h_yt = _FakeHandler('/api/notes/generate')
        transcript = {'url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ', 'title': 'Saturn lecture', 'text': 'Saturn transcript material for notes with rings and density facts.'}
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', return_value=reply), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app.lecture_ingest, 'fetch_youtube_transcript', return_value=transcript) as fetch:
            tutor_app.H.api_notes_generate(h_yt, {'source_kind': 'youtube', 'url': 'https://youtu.be/dQw4w9WgXcQ', 'mode': 'quick', 'kind': 'notes'})
            self.assertEqual(h_yt.sent[0], 202)
            job_yt = _wait_job(h_yt.sent[1]['job_id'])
        self.assertEqual(job_yt['status'], 'ready')
        note_yt = job_yt['result']['note']
        self.assertEqual(note_yt['source_kind'], 'youtube')
        self.assertEqual(note_yt['source_label'], 'Saturn lecture')
        self.assertEqual(note_yt['source_url'], transcript['url'])
        fetch.assert_called_once_with('https://www.youtube.com/watch?v=dQw4w9WgXcQ')

        # Document source: uses extracted text and touches the shelf document.
        doc_saved = history_db.save_document('bio.pdf', 'pdf', 'Photosynthesis converts light energy into glucose inside plant cells with chlorophyll.', sha256='a' * 64, bytes_len=120, mime='application/pdf', meta={'format': 'pdf'})
        doc_id = doc_saved['document']['id']
        h_doc = _FakeHandler('/api/notes/generate')
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', return_value=reply), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True):
            tutor_app.H.api_notes_generate(h_doc, {'source_kind': 'document', 'document_id': doc_id, 'style': 'sketchy', 'paper': 'kraft'})
            self.assertEqual(h_doc.sent[0], 202)
            job_doc = _wait_job(h_doc.sent[1]['job_id'])
        self.assertEqual(job_doc['status'], 'ready')
        self.assertEqual(job_doc['result']['note']['source_document_id'], doc_id)
        self.assertEqual(job_doc['result']['note']['source_label'], 'bio.pdf')
        self.assertEqual(history_db.get_document(doc_id)['use_count'], 1)

        # Validation and failure paths.
        for bad in ('not-an-object', {}, {'source_kind': 'text', 'text': 'short'},
                    {'source_kind': 'youtube', 'url': 'https://example.com/x'},
                    {'source_kind': 'document', 'document_id': 'bad!'},
                    {'source_kind': 'website', 'text': 'some long enough study material here'}):
            hb = _FakeHandler()
            tutor_app.H.api_notes_generate(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h_no_doc = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True):
            tutor_app.H.api_notes_generate(h_no_doc, {'source_kind': 'document', 'document_id': 'missingdoc12'})
        self.assertEqual(h_no_doc.sent[0], 404)
        h_play = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=False):
            tutor_app.H.api_notes_generate(h_play, {'source_kind': 'text', 'text': 'A long enough source text for notes testing.'})
        self.assertEqual(h_play.sent[0], 503)
        h_yt_fail = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app.lecture_ingest, 'fetch_youtube_transcript', side_effect=lecture_ingest.TranscriptError('This video has no captions or transcript available.')):
            tutor_app.H.api_notes_generate(h_yt_fail, {'source_kind': 'youtube', 'url': 'https://youtu.be/dQw4w9WgXcQ'})
        self.assertEqual(h_yt_fail.sent[0], 422)
        self.assertIn('no captions', h_yt_fail.sent[1]['error'].lower())
        h_bad_reply = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', return_value={'text': 'not json'}):
            tutor_app.H.api_notes_generate(h_bad_reply, {'source_kind': 'text', 'text': 'A long enough source text for notes testing.'})
            self.assertEqual(h_bad_reply.sent[0], 202)
            job_bad = _wait_job(h_bad_reply.sent[1]['job_id'])
        self.assertEqual(job_bad['status'], 'failed')
        self.assertIn('unusable notes', job_bad['error'])
        h_pi_fail = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', side_effect=RuntimeError('pi down')):
            tutor_app.H.api_notes_generate(h_pi_fail, {'source_kind': 'text', 'text': 'A long enough source text for notes testing.'})
            self.assertEqual(h_pi_fail.sent[0], 202)
            job_pi = _wait_job(h_pi_fail.sent[1]['job_id'])
        self.assertEqual(job_pi['status'], 'failed')
        self.assertIn('pi down', job_pi['error'])

    def test_note_update_delete_list_detail_and_study_api(self):
        saved = history_db.save_note(title='Original', subtitle='Sub', source_kind='text', source_label='Pasted notes', mode='quick', style='student', paper='ruled', kind='notes', content={'title': 'Original', 'subtitle': 'Sub', 'sections': [{'heading': 'H', 'points': ['P1', 'P2']}]})
        nid = saved['id']
        hl = _FakeHandler('/api/notes')
        tutor_app.H.api_notes_list(hl)
        self.assertEqual(hl.sent[0], 200)
        self.assertEqual(hl.sent[1]['notes'][0]['id'], nid)
        hd = _FakeHandler('/api/notes/' + str(nid))
        tutor_app.H.api_note_detail(hd)
        self.assertEqual(hd.sent[0], 200)
        self.assertEqual(hd.sent[1]['note']['title'], 'Original')
        hu = _FakeHandler('/api/notes/' + str(nid))
        tutor_app.H.api_note_update(hu, nid, {'content': {'title': 'Edited', 'subtitle': 'New sub', 'sections': [{'heading': 'H2', 'points': ['P3']}]}, 'style': 'formal', 'paper': 'cornell', 'mode': 'exam', 'kind': 'revision'})
        self.assertEqual(hu.sent[0], 200)
        self.assertEqual(hu.sent[1]['note']['title'], 'Edited')
        self.assertEqual(hu.sent[1]['note']['style'], 'formal')
        self.assertEqual(hu.sent[1]['note']['paper'], 'cornell')
        self.assertEqual(hu.sent[1]['note']['kind'], 'revision')
        hbad = _FakeHandler()
        tutor_app.H.api_note_update(hbad, nid, {'style': 'unknown'})
        self.assertEqual(hbad.sent[0], 400)
        h404 = _FakeHandler()
        tutor_app.H.api_note_update(h404, 999999, {'style': 'formal'})
        self.assertEqual(h404.sent[0], 404)
        h404d = _FakeHandler()
        tutor_app.H.api_note_update(h404d, nid, 'not-an-object')
        self.assertEqual(h404d.sent[0], 400)
        # Study handoff saves the note as a shelf text document and dedupes.
        hs = _FakeHandler('/api/notes/' + str(nid) + '/study')
        tutor_app.H.api_note_study(hs, nid)
        self.assertEqual(hs.sent[0], 200)
        doc = hs.sent[1]['document']
        self.assertTrue(doc['id'])
        self.assertIn('(notes).txt', doc['filename'])
        self.assertTrue(hs.sent[1]['deduped'] is False)
        hs2 = _FakeHandler('/api/notes/' + str(nid) + '/study')
        tutor_app.H.api_note_study(hs2, nid)
        self.assertEqual(hs2.sent[0], 200)
        self.assertTrue(hs2.sent[1]['deduped'])
        db_doc = history_db.get_document(doc['id'], include_text=True)
        self.assertIn('[Generated handwritten notes from Zivo Notes studio]', db_doc['text'])
        self.assertIn('Edited', db_doc['text'])
        hs404 = _FakeHandler()
        tutor_app.H.api_note_study(hs404, 999999)
        self.assertEqual(hs404.sent[0], 404)
        hdel = _FakeHandler('/api/notes/' + str(nid))
        tutor_app.H.api_note_delete(hdel, nid)
        self.assertEqual(hdel.sent[0], 200)
        self.assertTrue(hdel.sent[1]['deleted'])
        hdel2 = _FakeHandler()
        tutor_app.H.api_note_delete(hdel2, nid)
        self.assertEqual(hdel2.sent[0], 404)
        hlist404 = _FakeHandler('/api/notes/not-a-note')
        tutor_app.H.api_note_detail(hlist404)
        self.assertEqual(hlist404.sent[0], 404)

    def test_note_seed_review_items_and_api(self):
        with history_db._connect() as conn:
            conn.execute("DELETE FROM review_items WHERE item_key LIKE 'note:%'")
        cards = {'title': 'Saturn deck', 'subtitle': '', 'cards': [{'front': 'Which planet has bright rings?', 'back': 'Saturn', 'type': 'qa'}, {'front': 'Saturn is the _____ largest planet.', 'back': 'second', 'type': 'cloze'}]}
        note = history_db.save_note(title='Saturn deck', subtitle='', source_kind='text', source_label='Pasted', mode='quick', style='student', paper='ruled', kind='flashcards', content=cards)
        first = history_db.seed_note_review_items(note['id'])
        self.assertEqual((first['added'], first['existing'], first['total']), (2, 0, 2))
        self.assertEqual(history_db.review_queue(mode='all')['summary']['total_items'] >= 2, True)
        second = history_db.seed_note_review_items(note['id'])
        self.assertEqual((second['added'], second['existing']), (0, 2))
        # Editing a card updates wording without adding duplicate review items.
        cards['cards'][0]['front'] = 'Which planet has the bright rings?'
        history_db.update_note(note['id'], content=cards)
        third = history_db.seed_note_review_items(note['id'])
        self.assertEqual((third['added'], third['existing'], third['total']), (0, 2, 2))
        with history_db._connect() as conn:
            row = conn.execute("SELECT prompt FROM review_items WHERE item_key = %s", ('note:%d:flashcard:0' % note['id'],)).fetchone()
        self.assertEqual(row['prompt'], 'Which planet has the bright rings?')
        qnote = history_db.save_note(title='Saturn quiz', subtitle='', source_kind='text', source_label='Pasted', mode='quick', style='student', paper='ruled', kind='quiz', content={'title': 'Saturn quiz', 'subtitle': '', 'questions': [{'question': 'Which planet has bright rings?', 'options': ['Mars', 'Saturn', 'Venus', 'Mercury'], 'answer': 1, 'explanation': 'Saturn is famous for its bright rings.'}]})
        hq = _FakeHandler('/api/notes/' + str(qnote['id']) + '/review')
        tutor_app.H.api_note_review(hq, qnote['id'])
        self.assertEqual(hq.sent[0], 200)
        self.assertEqual((hq.sent[1]['added'], hq.sent[1]['total']), (1, 1))
        self.assertTrue(any(it['kind'] == 'quiz' for it in hq.sent[1]['items']))
        empty = history_db.save_note(title='Just notes', subtitle='', source_kind='text', source_label='Pasted', mode='quick', style='student', paper='ruled', kind='notes', content={'title': 'Just notes', 'subtitle': '', 'sections': [{'heading': 'H', 'points': ['P']}]})
        hb = _FakeHandler()
        tutor_app.H.api_note_review(hb, empty['id'])
        self.assertEqual(hb.sent[0], 400)
        h404 = _FakeHandler()
        tutor_app.H.api_note_review(h404, 999999)
        self.assertEqual(h404.sent[0], 404)
        with history_db._connect() as conn:
            conn.execute("DELETE FROM review_items WHERE item_key LIKE 'note:%'")

    def test_api_outage_paths(self):
        with mock.patch.object(history_db, 'list_notes', side_effect=RuntimeError('db down')):
            h = _FakeHandler()
            tutor_app.H.api_notes_list(h)
            self.assertEqual(h.sent[0], 503)
        with mock.patch.object(history_db, 'get_note', side_effect=RuntimeError('db down')):
            h = _FakeHandler('/api/notes/1')
            tutor_app.H.api_note_detail(h)
            self.assertEqual(h.sent[0], 503)
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(history_db, 'save_note', side_effect=RuntimeError('db down')), \
             mock.patch.object(tutor_app, 'run_notes_architect', return_value={'text': _note_reply(), 'seconds': 0.2}):
            h = _FakeHandler()
            tutor_app.H.api_notes_generate(h, {'source_kind': 'text', 'text': 'A long enough source text for notes testing.'})
            self.assertEqual(h.sent[0], 202)
            job_save = _wait_job(h.sent[1]['job_id'])
            self.assertEqual(job_save['status'], 'failed')
            self.assertIn('History database unavailable', job_save['error'])
        with mock.patch.object(history_db, 'delete_note', side_effect=RuntimeError('db down')):
            h = _FakeHandler()
            tutor_app.H.api_note_delete(h, 1)
            self.assertEqual(h.sent[0], 503)

    def test_generate_flashcards_and_quiz_api_and_update(self):
        replies = [
            {'text': _flashcards_reply(), 'seconds': 1.1},
            {'text': _quiz_reply(), 'seconds': 1.2},
            {'text': _flashcards_reply(cards=[{'front': 'Only one', 'back': 'card'}]), 'seconds': 0.1},
            {'text': json.dumps({'title': 'Empty quiz', 'questions': []}), 'seconds': 0.1},
        ]
        hf = _FakeHandler('/api/notes/generate')
        hq = _FakeHandler('/api/notes/generate')
        with mock.patch.object(tutor_app, 'pi_notes_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_notes_architect', side_effect=replies) as run, \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True):
            tutor_app.H.api_notes_generate(hf, {
                'source_kind': 'text',
                'text': 'Saturn is the second largest planet in the Solar System and a gas giant with bright ice rings.',
                'kind': 'flashcards', 'mode': 'quick', 'style': 'marker', 'paper': 'grid',
            })
            self.assertEqual(hf.sent[0], 202)
            job_fc = _wait_job(hf.sent[1]['job_id'])
            tutor_app.H.api_notes_generate(hq, {
                'source_kind': 'text',
                'text': 'Saturn is the second largest planet in the Solar System and a gas giant with bright ice rings.',
                'kind': 'quiz', 'mode': 'exam', 'style': 'clean-digital', 'paper': 'cornell',
            })
            self.assertEqual(hq.sent[0], 202)
            job_qz = _wait_job(hq.sent[1]['job_id'])
            self.assertEqual(job_fc['status'], 'ready')
            self.assertEqual(job_qz['status'], 'ready')
            fc_note = job_fc['result']['note']
            self.assertEqual(fc_note['kind'], 'flashcards')
            self.assertEqual(fc_note['style'], 'marker')
            self.assertEqual(fc_note['mode'], 'quick')
            self.assertEqual(len(fc_note['content']['cards']), 3)
            self.assertEqual(fc_note['content']['cards'][0]['type'], 'cloze')
            self.assertIn('"cards"', run.call_args_list[0][0][0])
            self.assertEqual(run.call_args_list[0].kwargs.get('thinking'), 'low')
            qz_note = job_qz['result']['note']
            self.assertEqual(qz_note['kind'], 'quiz')
            self.assertEqual(qz_note['paper'], 'cornell')
            self.assertEqual(len(qz_note['content']['questions']), 2)
            qz_q0, qz_q1 = qz_note['content']['questions']
            self.assertEqual(qz_q0['options'][qz_q0['answer']], 'Saturn')
            self.assertEqual(sorted(qz_q0['options']), ['Earth', 'Mars', 'Saturn', 'Venus'])
            self.assertEqual(qz_q1['options'][qz_q1['answer']], 'Less than water')
            self.assertEqual(sorted(qz_q1['options']), ['Equal to water', 'Greater than Earth', 'Greater than iron', 'Less than water'])
            self.assertIn('"questions"', run.call_args_list[1][0][0])
            self.assertEqual(run.call_args_list[1].kwargs.get('thinking'), 'medium')

            # Update a quiz sheet and keep its shape normalized.
            hupd = _FakeHandler('/api/notes/' + str(qz_note['id']))
            tutor_app.H.api_note_update(hupd, qz_note['id'], {
                'kind': 'quiz', 'style': 'script', 'paper': 'kraft',
                'content': {
                    'title': 'Saturn quiz edited', 'subtitle': 'Updated deck',
                    'questions': [{
                        'question': 'Which planet has the brightest rings?',
                        'options': ['Mars', 'Venus', 'Saturn', 'Mercury'],
                        'answer': 'C',
                        'explanation': 'Saturns icy rings make it the brightest in the Solar System.',
                    }],
                },
            })
            self.assertEqual(hupd.sent[0], 200)
            updated = hupd.sent[1]['note']
            self.assertEqual(updated['title'], 'Saturn quiz edited')
            self.assertEqual(updated['style'], 'script')
            self.assertEqual(updated['paper'], 'kraft')
            self.assertEqual(updated['kind'], 'quiz')
            self.assertEqual(updated['content']['questions'][0]['answer'], 2)
            self.assertEqual(updated['content']['questions'][0]['options'][2], 'Saturn')

            # Study handoff exports quiz text with the quiz header and suffix.
            hs = _FakeHandler('/api/notes/' + str(qz_note['id']) + '/study')
            tutor_app.H.api_note_study(hs, qz_note['id'])
            self.assertEqual(hs.sent[0], 200)
            qdoc = hs.sent[1]['document']
            self.assertIn('(quiz).txt', qdoc['filename'])
            self.assertTrue(hs.sent[1]['deduped'] is False)
            stored = history_db.get_document(qdoc['id'], include_text=True)
            self.assertIn('[Generated quiz from Zivo Notes studio]', stored['text'])
            self.assertIn('Which planet has the brightest rings?', stored['text'])
            self.assertIn('Answer: C', stored['text'])

            # Bad replies for the new kinds fail the job with a readable error.
            hbadf = _FakeHandler('/api/notes/generate')
            tutor_app.H.api_notes_generate(hbadf, {
                'source_kind': 'text',
                'text': 'Saturn is the second largest planet in the Solar System and a gas giant with bright ice rings.',
                'kind': 'flashcards',
            })
            self.assertEqual(hbadf.sent[0], 202)
            badf_job = _wait_job(hbadf.sent[1]['job_id'])
            self.assertEqual(badf_job['status'], 'failed')
            self.assertIn('unusable notes', badf_job['error'])
            hbadq = _FakeHandler('/api/notes/generate')
            tutor_app.H.api_notes_generate(hbadq, {
                'source_kind': 'text',
                'text': 'Saturn is the second largest planet in the Solar System and a gas giant with bright ice rings.',
                'kind': 'quiz',
            })
            self.assertEqual(hbadq.sent[0], 202)
            badq_job = _wait_job(hbadq.sent[1]['job_id'])
            self.assertEqual(badq_job['status'], 'failed')
            self.assertIn('unusable notes', badq_job['error'])

    def test_quiz_update_and_sibling_preservation_api(self):
        saved = history_db.save_note(
            title='Mixed origins', subtitle='Keep all shapes', source_kind='text', source_label='Notes',
            mode='detailed', style='student', paper='ruled', kind='notes',
            content={'title': 'Mixed origins', 'subtitle': 'Keep all shapes',
                     'sections': [{'heading': 'Rings', 'points': ['Ice and rock']}],
                     'cards': [{'front': 'Ring composition?', 'back': 'Ice and rock', 'type': 'qa'}],
                     'questions': [{'question': 'Which planet?', 'options': ['Mars', 'Saturn', 'Venus', 'Earth'],
                                    'answer': 1, 'explanation': 'Rings'}]})
        h = _FakeHandler('/api/notes/' + str(saved['id']))
        tutor_app.H.api_note_update(h, saved['id'], {
            'kind': 'flashcards',
            'content': {'title': 'Mixed origins', 'subtitle': 'Keep all shapes',
                        'sections': [{'heading': 'Rings', 'points': ['Ice and rock']}],
                        'cards': [{'front': 'Ring composition?', 'back': 'Ice and rock', 'type': 'qa'}],
                        'questions': [{'question': 'Which planet?', 'options': ['Mars', 'Saturn', 'Venus', 'Earth'],
                                       'answer': 1, 'explanation': 'Rings'}]},
        })
        self.assertEqual(h.sent[0], 200)
        note = h.sent[1]['note']
        self.assertEqual(note['kind'], 'flashcards')
        self.assertEqual(len(note['content']['cards']), 1)
        self.assertEqual(len(note['content']['sections']), 1)
        self.assertEqual(len(note['content']['questions']), 1)
        self.assertEqual(note['content']['sections'][0]['heading'], 'Rings')
        self.assertEqual(note['content']['questions'][0]['answer'], 1)

    def test_frontend_notes_studio_hooks(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent
        index = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        js = (root / 'web' / 'notes.js').read_text(encoding='utf-8')
        css = (root / 'web' / 'notes.css').read_text(encoding='utf-8')
        for needle in ('/notes.css', '/notes.js', 'pageNotes', 'data-page-link="notes"', 'notes: { label: \'Notes studio\'',
                       'j: \'notes\'', '<kbd>J</kbd> Notes'):
            self.assertIn(needle, index, needle)
        for needle in ('/api/notes/generate', '/api/notes/', '/study', 'ns-style-', 'ns-paper-', 'nsGenerateBtn',
                       'nsQuizBtn', 'nsFlashcardsBtn', 'renderNotePages', 'buildPdfBlob', 'composePng',
                       'window.ZivoNotes', 'nsFileInput', 'nsStudyToggleBtn', 'nsTryQuizBtn', 'nsAddCardBtn',
                       'nsAddQuestionBtn', 'ns-card-front', 'ns-option-text', 'ns-flashcard-study', 'ns-quiz-feedback',
                       "'flashcards'", "'quiz'", 'cardStudy', 'quizTry'):
            self.assertIn(needle, js, needle)
        for needle in ('.ns-studio', '.ns-style-student', '.ns-style-student-pro', '.ns-style-exam-ready',
                       '.ns-style-clean-digital', '.ns-style-typewriter', '.ns-style-script',
                       '.ns-paper-ruled', '.ns-paper-two-column', '.ns-paper-kraft', '.ns-saved-grid',
                       '.ns-empty-paper', '.ns-cards', '.ns-card', '.ns-flashcard-study',
                       '.ns-question', '.ns-try-option', '.ns-quiz-feedback', '.ns-correct-btn'):
            self.assertIn(needle, css, needle)
        for lang in ('en', 'es', 'hi', 'mr'):
            loc = (root / 'web' / 'locales' / (lang + '.json')).read_text(encoding='utf-8')
            self.assertIn('nav.notes', loc, lang)


if __name__ == '__main__':
    unittest.main(verbosity=2)
