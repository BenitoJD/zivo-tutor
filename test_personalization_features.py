#!/usr/bin/env python3
"""Tests for personalization cleaners, curriculum/vocab routes and preference helpers.

DB-backed routes use the dedicated PostgreSQL database zivo_ws_j only.
"""
import json
import os
import unittest
from datetime import datetime, timezone
from unittest import mock
from zoneinfo import ZoneInfo

import curriculum
import feature_personalize
import history_db
import learner_style as ls
import tenant
import vocab

TEST_DB_URL = 'postgresql:///zivo_ws_j'
LONG_DASHES = (chr(0x2012), chr(0x2013), chr(0x2014), chr(0x2015))


class _Handler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None
        self.headers = {}

    def _send(self, code, payload):
        self.sent = (code, payload)

    def _current_user(self):
        return None


def _get(path):
    h = _Handler(path)
    handled = feature_personalize.handle_get(h, path.split('?', 1)[0])
    return handled, h


def _post(path, data):
    h = _Handler(path)
    handled = feature_personalize.handle_post_json(h, path, data)
    return handled, h


def _delete(path):
    h = _Handler(path)
    handled = feature_personalize.handle_delete(h, path)
    return handled, h


class PersonalizationCleanerTests(unittest.TestCase):
    def test_new_pref_cleaners_valid_and_invalid(self):
        self.assertEqual(set(ls.PERSONALIZATION_PREF_KEYS), {
            'reading_size', 'reading_line_height', 'reading_letter_spacing', 'reading_word_spacing',
            'reading_measure', 'reading_font', 'reading_contrast', 'reduce_motion', 'timezone', 'locale',
        })
        for field, choices, cleaner in (
            ('reading_size', ls.READING_SIZES, ls.clean_reading_size),
            ('reading_line_height', ls.READING_LINE_HEIGHTS, ls.clean_reading_line_height),
            ('reading_letter_spacing', ls.READING_LETTER_SPACINGS, ls.clean_reading_letter_spacing),
            ('reading_word_spacing', ls.READING_WORD_SPACINGS, ls.clean_reading_word_spacing),
            ('reading_measure', ls.READING_MEASURES, ls.clean_reading_measure),
            ('reading_font', ls.READING_FONTS, ls.clean_reading_font),
            ('reduce_motion', ls.REDUCE_MOTION_VALUES, ls.clean_reduce_motion),
        ):
            for c in choices:
                self.assertEqual(cleaner(c.upper()), c, field)
            self.assertEqual(cleaner(''), '')
            self.assertEqual(cleaner(None), '')
            self.assertEqual(cleaner('  '), '')
            with self.assertRaises(ValueError, msg=field):
                cleaner('nonsense')
            with self.assertRaises(ValueError, msg=field):
                cleaner(7)
        for truthy in (True, 'true', 'TRUE', '1', 'yes', 'on'):
            self.assertIs(ls.clean_reading_contrast(truthy), True)
        for falsy in (False, 'false', '0', 'no', 'off', '', None):
            self.assertIs(ls.clean_reading_contrast(falsy), False)
        with self.assertRaises(ValueError):
            ls.clean_reading_contrast('maybe')
        with self.assertRaises(ValueError):
            ls.clean_reading_contrast(3)

    def test_timezone_and_locale_cleaners(self):
        for tz in ('Asia/Kolkata', 'America/Los_Angeles', 'UTC', 'Europe/London', 'Asia/Calcutta', 'US/Pacific'):
            self.assertEqual(ls.clean_timezone(tz), tz)
        self.assertEqual(ls.clean_timezone(' Asia/Kolkata '), 'Asia/Kolkata')
        for bad in ('', '   ', None, 'Mars/Phobos', 'not a timezone', 'x' * 65, '../etc/passwd',
                    '/etc/localtime', 'Asia//Kolkata', 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ls.clean_timezone(bad)
        self.assertEqual(ls.clean_locale('en'), 'en')
        self.assertEqual(ls.clean_locale('en-in'), 'en-IN')
        self.assertEqual(ls.clean_locale(' EN-us '), 'en-US')
        self.assertEqual(ls.clean_locale('hi-in'), 'hi-IN')
        self.assertEqual(ls.clean_locale('mr-IN'), 'mr-IN')
        self.assertEqual(ls.clean_locale('es-es'), 'es-ES')
        self.assertEqual(ls.clean_locale('es-MX'), 'es-MX')
        self.assertEqual(ls.clean_locale('AR'), 'ar')
        self.assertEqual(ls.clean_locale(''), '')
        self.assertEqual(ls.clean_locale(None), '')
        for bad in ('fr-FR', 'fr', 'xx', 'en-UK', 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ls.clean_locale(bad)

    def test_clean_personalization_prefs_merges_and_ignores_invalid(self):
        current = {
            'tone': 'warm', 'reading_size': 'sm', 'reduce_motion': 'on', 'locale': 'en',
            'timezone': 'Asia/Kolkata',
        }
        raw = {
            'reading_size': 'lg',
            'reading_line_height': 'relaxed',
            'reading_letter_spacing': 'wide',
            'reading_word_spacing': 'wide',
            'reading_measure': 'narrow',
            'reading_font': 'serif',
            'reading_contrast': True,
            'reduce_motion': 'nonsense',
            'timezone': 'Mars/Phobos',
            'locale': 'fr-FR',
            'unknown_key': 'ignored',
        }
        out = ls.clean_personalization_prefs(raw, current)
        self.assertEqual(out['reading_size'], 'lg')
        self.assertEqual(out['reading_line_height'], 'relaxed')
        self.assertEqual(out['reading_letter_spacing'], 'wide')
        self.assertEqual(out['reading_word_spacing'], 'wide')
        self.assertEqual(out['reading_measure'], 'narrow')
        self.assertEqual(out['reading_font'], 'serif')
        self.assertIs(out['reading_contrast'], True)
        # Invalid raw values never wipe existing valid values.
        self.assertEqual(out['reduce_motion'], 'on')
        self.assertEqual(out['timezone'], 'Asia/Kolkata')
        self.assertEqual(out['locale'], 'en')
        self.assertNotIn('tone', out)
        self.assertNotIn('unknown_key', out)
        # Valid empty string explicitly clears an enum preference.
        cleared = ls.clean_personalization_prefs({'reading_size': ''}, {'reading_size': 'sm'})
        self.assertEqual(cleared['reading_size'], '')
        # Current invalid values are omitted; invalid raw only is omitted.
        self.assertEqual(ls.clean_personalization_prefs({'reading_size': 'huge'}, {'timezone': 'bad', 'reading_font': 'ui'}),
                         {'reading_font': 'ui'})
        self.assertEqual(ls.clean_personalization_prefs({'reading_size': 'xl'}), {'reading_size': 'xl'})
        self.assertEqual(ls.clean_personalization_prefs(None, {'locale': 'hi-IN', 'tone': 'warm'}), {'locale': 'hi-IN'})
        self.assertEqual(ls.clean_personalization_prefs(None), {})
        with self.assertRaises(ValueError):
            ls.clean_personalization_prefs('not-a-dict')
        # Existing style cleaners are untouched.
        self.assertEqual(set(ls.STYLE_CHOICES), {'reading_level', 'explanation_style', 'tone', 'answer_length', 'diagram_style'})
        self.assertEqual(ls.clean_style_value('tone', 'WARM'), 'warm')

    def test_language_codes_ui_languages_and_tz_helpers(self):
        self.assertIn('ar', ls.UI_LANGUAGES)
        self.assertIn('ar', ls.RTL_LANGUAGES)
        self.assertEqual(ls.clean_ui_language('ar'), 'ar')
        self.assertEqual(ls.clean_ui_language('EN'), 'en')
        with self.assertRaises(ValueError):
            ls.clean_ui_language('xx')
        # Existing target_language cleaning stays backwards compatible (free text, tags stripped).
        self.assertEqual(ls.clean_target_language('<b>Hindi</b>'), 'bHindi/b')
        self.assertEqual(ls.clean_target_language('  Spanish  '), 'Spanish')
        self.assertEqual(ls.clean_target_language(None), '')
        codes = ls.language_code_map()
        self.assertEqual((codes['en'], codes['en']), ('en', 'en'))
        for code in ('en', 'es', 'hi', 'mr', 'ar'):
            self.assertEqual(codes[code], code)
        self.assertEqual(ls.target_language_code('English'), 'en')
        self.assertEqual(ls.target_language_code(''), 'en')
        self.assertEqual(ls.target_language_code(None), 'en')
        self.assertEqual(ls.target_language_code('Spanish'), 'es')
        self.assertEqual(ls.target_language_code('espa\u00f1ol'), 'es')
        self.assertEqual(ls.target_language_code('es-MX'), 'es')
        self.assertEqual(ls.target_language_code('Hindi'), 'hi')
        self.assertEqual(ls.target_language_code('हिंदी'), 'hi')
        self.assertEqual(ls.target_language_code('Marathi'), 'mr')
        self.assertEqual(ls.target_language_code('Arabic'), 'ar')
        self.assertEqual(ls.target_language_code('ar-EG'), 'ar')
        self.assertEqual(ls.target_language_code('French'), 'en')
        self.assertEqual(ls.target_language_code({'target_language': 'Spanish'}), 'es')
        self.assertEqual(ls.target_language_code({'prefs': {'target_language': 'Marathi'}}), 'mr')
        self.assertEqual(vocab.language_code_for('Spanish'), 'es')
        self.assertEqual(vocab.language_code_for({'target_language': 'Arabic'}), 'ar')
        tz = ls.learner_tz({'timezone': 'Asia/Kolkata'})
        self.assertIsInstance(tz, ZoneInfo)
        self.assertEqual(tz.key, 'Asia/Kolkata')
        self.assertEqual(tz.utcoffset(datetime(2026, 6, 1, tzinfo=timezone.utc)).total_seconds(), 19800)
        la = ls.learner_tz({'timezone': 'America/Los_Angeles'})
        self.assertEqual(la.utcoffset(datetime(2026, 1, 15, tzinfo=timezone.utc)).total_seconds(), -8 * 3600)
        self.assertEqual(la.utcoffset(datetime(2026, 7, 15, tzinfo=timezone.utc)).total_seconds(), -7 * 3600)
        self.assertEqual(ls.learner_tz({'timezone': 'Asia/Calcutta'}), ZoneInfo('Asia/Calcutta'))
        self.assertEqual(ls.learner_tz(None), timezone.utc)
        self.assertEqual(ls.learner_tz({}), timezone.utc)
        self.assertEqual(ls.learner_tz({'timezone': 'Nope/Nope'}), timezone.utc)
        self.assertEqual(ls.learner_tz({'prefs': {'timezone': 'UTC'}}), ZoneInfo('UTC'))

    def test_goal_space_note_with_coverage_stays_capped_and_clean(self):
        base = ls.goal_space_note({'name': 'Physics exam', 'description': 'Master mechanics',
                                   'target_date': '2026-12-31'})
        self.assertIn('Goal space: Physics exam', base)
        self.assertNotIn('next uncovered', base)
        self.assertLessEqual(len(base), 420)
        cov_note = ls.goal_space_note({
            'name': 'CBSE Science', 'target_date': '2027-03-01',
            'coverage': {'current': {'id': 'electricity', 'title': 'Electricity'},
                         'next': {'id': 'light', 'title': 'Light: Reflection and Refraction'}},
        })
        self.assertIn('current focus Electricity', cov_note)
        self.assertIn('next uncovered topic Light: Reflection and Refraction', cov_note)
        self.assertIn('Tie examples and practice back', cov_note)
        self.assertLessEqual(len(cov_note), 560)
        for ch in LONG_DASHES:
            self.assertNotIn(ch, cov_note)
        direct = ls.goal_space_note({'name': 'Maths', 'current_topic': 'Circles', 'next_topic': 'Statistics'})
        self.assertIn('current focus Circles', direct)
        self.assertIn('next uncovered topic Statistics', direct)


class VocabContextPureTests(unittest.TestCase):
    def test_context_line_format_caps_and_sanitizing(self):
        self.assertEqual(vocab.context_line([]), '')
        self.assertEqual(vocab.context_line(None), '')
        entries = [
            {'term': 'photosynthesis', 'meaning': 'plants make food from light', 'language': 'en'},
            {'term': 'osmosis', 'meaning': '', 'language': 'en'},
            {'term': 'hola', 'meaning': 'hello', 'language': 'es'},
        ]
        line = vocab.context_line(entries)
        self.assertTrue(line.startswith('Vocabulary to practice: '))
        self.assertIn('photosynthesis (plants make food from light) [en]', line)
        self.assertIn('osmosis [en]', line)
        self.assertIn('hola (hello) [es]', line)
        self.assertEqual(line.count(';'), 2)
        self.assertEqual(vocab.context_line(entries, limit=1), 'Vocabulary to practice: photosynthesis (plants make food from light) [en]')
        self.assertIn('osmosis [en]', vocab.context_line(entries, limit=2))
        self.assertNotIn('hola', vocab.context_line(entries, limit=2))
        tricky = [
            {'term': 'bad\x00term\n', 'meaning': 'line one\x07 line two \u2014 dash', 'language': 'hi'},
            'not-a-dict',
            {'term': '', 'meaning': 'orphan'},
            {'term': 'نص', 'meaning': 'عربي \u200f test', 'language': 'ar'},
        ]
        out = vocab.context_line(tricky)
        self.assertIn('bad term', out)
        self.assertIn('line one line two - dash', out)
        self.assertNotIn('\x00', out)
        self.assertNotIn('\x07', out)
        self.assertNotIn('\u200f', out)
        self.assertIn('[ar]', out)
        self.assertNotIn('orphan', out)
        for ch in LONG_DASHES:
            self.assertNotIn(ch, out)
        long_entries = [{'term': 'word%d' % i, 'meaning': 'm' * 400, 'language': 'en'} for i in range(30)]
        capped = vocab.context_line(long_entries)
        self.assertLessEqual(len(capped), 500)
        self.assertTrue(capped.startswith('Vocabulary to practice: '))
        # Many short entries obey the limit.
        short = [{'term': 'w%d' % i, 'meaning': 'x', 'language': 'en'} for i in range(30)]
        self.assertEqual(vocab.context_line(short, limit=12).count(';'), 11)
        self.assertEqual(vocab.context_line(entries, limit='bad').count(';'), 2)
        self.assertEqual(vocab.language_code_for('Spanish'), 'es')
        self.assertEqual(vocab.language_code_for(''), 'en')


class FeatureRouteDBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_db_url = os.environ.get('ZIVO_DATABASE_URL')
        os.environ['ZIVO_DATABASE_URL'] = TEST_DB_URL
        try:
            history_db.init_db()
        except Exception as exc:
            if cls._orig_db_url is None:
                os.environ.pop('ZIVO_DATABASE_URL', None)
            else:
                os.environ['ZIVO_DATABASE_URL'] = cls._orig_db_url
            raise unittest.SkipTest('PostgreSQL zivo_ws_j unavailable: %r' % (exc,))

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, '_orig_db_url', None) is None:
            os.environ.pop('ZIVO_DATABASE_URL', None)
        else:
            os.environ['ZIVO_DATABASE_URL'] = cls._orig_db_url

    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = TEST_DB_URL
        self._tokens = tenant.activate('public', None)
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE review_items, question_bank, vocabulary_entries, learner_profile RESTART IDENTITY CASCADE')

    def tearDown(self):
        try:
            os.environ['ZIVO_DATABASE_URL'] = TEST_DB_URL
            with history_db._connect() as conn:
                conn.execute('TRUNCATE TABLE review_items, question_bank, vocabulary_entries, learner_profile RESTART IDENTITY CASCADE')
        except Exception:
            pass
        tenant.reset(self._tokens)
        if getattr(type(self), '_orig_db_url', None) is None:
            os.environ.pop('ZIVO_DATABASE_URL', None)
        else:
            os.environ['ZIVO_DATABASE_URL'] = self._orig_db_url

    def _seed_evidence(self):
        with history_db._connect() as conn:
            conn.execute(
                "INSERT INTO review_items (item_key, kind, topic, prompt, answer_text) "
                "VALUES ('t:chem', 'flashcard', 'Chemical Reactions and Equations', 'Balance equation', 'x')"
            )
            conn.execute(
                "INSERT INTO review_items (item_key, kind, topic, prompt, answer_text) "
                "VALUES ('t:elec', 'flashcard', 'Electricity', 'State Ohm law', 'x')"
            )
            conn.execute(
                "INSERT INTO question_bank (fingerprint, kind, topic, prompt) "
                "VALUES ('qb:1', 'quiz', %s, 'Question about current?')",
                ("Ohm's law",),
            )
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at) "
                "VALUES ('photosynthesis', 'plants make food from light', 'en', now())"
            )

    def test_curriculum_routes_selection_storage_and_coverage(self):
        h = _Handler('/api/curriculum')
        self.assertTrue(feature_personalize.handle_get(h, '/api/curriculum'))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['ok'])
        self.assertEqual({p['id'] for p in h.sent[1]['packs']},
                         {'cbse-class10-science', 'cbse-class10-maths'})

        # No saved selection yet.
        handled, h = _get('/api/curriculum/coverage')
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 404)

        self._seed_evidence()
        history_db.update_learner_profile({'prefs': {'tone': 'warm'}})

        handled, h = _post('/api/curriculum/selection', {
            'pack_id': 'cbse-class10-science', 'subject': 'science', 'grade': 10,
        })
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        selection = body['selection']
        self.assertEqual(selection, {
            'pack_id': 'cbse-class10-science', 'subject': 'Science', 'grade': '10', 'topics': [],
        })
        cov = body['coverage']
        self.assertEqual(cov['pack_id'], 'cbse-class10-science')
        self.assertEqual((cov['total'], cov['covered']), (14, 3))
        self.assertEqual(cov['percent'], 21)
        self.assertEqual(cov['current'], {'id': 'acids-bases-and-salts', 'title': 'Acids, Bases and Salts'})
        self.assertEqual(cov['next'], {'id': 'metals-and-non-metals', 'title': 'Metals and Non-metals'})
        by_id = {t['id']: t for t in cov['topics']}
        self.assertEqual(by_id['electricity']['evidence_count'], 2)
        self.assertEqual(by_id['electricity']['sources'], ['review_items', 'question_bank'])
        self.assertEqual(by_id['life-processes']['sources'], ['vocabulary_entries'])
        json.dumps(body)

        profile = history_db.get_learner_profile()
        self.assertEqual(profile['prefs']['curriculum'], selection)
        self.assertEqual(profile['prefs']['tone'], 'warm')

        # Saved selection is used when no pack_id query param is given.
        handled, h = _get('/api/curriculum/coverage')
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['coverage']['covered'], 3)

        # Explicit query params override the saved selection.
        handled, h = _get('/api/curriculum/coverage?pack_id=cbse-class10-science&topics=electricity,chemical-reactions-and-equations')
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        c2 = h.sent[1]['coverage']
        self.assertEqual((c2['total'], c2['covered'], c2['percent']), (2, 2, 100))
        self.assertIsNone(c2['current'])
        self.assertIsNone(c2['next'])

        # Saving a restricted topic list persists and restricts coverage.
        handled, h = _post('/api/curriculum/selection', {
            'pack_id': 'cbse-class10-science', 'subject': 'Science', 'grade': '10',
            'topics': ['electricity', 'bogus'],
        })
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['selection']['topics'], ['electricity'])
        self.assertEqual(h.sent[1]['coverage']['total'], 1)
        self.assertEqual(h.sent[1]['coverage']['covered'], 1)
        handled, h = _get('/api/curriculum/coverage')
        self.assertEqual(h.sent[1]['coverage']['total'], 1)

        # Validation errors.
        for payload, code in (
            ({'pack_id': 'nope'}, 404),
            ({}, 400),
            ('not-a-dict', 400),
            ({'pack_id': 'cbse-class10-science', 'subject': 'Maths'}, 400),
            ({'pack_id': 'cbse-class10-science', 'grade': '9'}, 400),
            ({'pack_id': 'cbse-class10-science', 'topics': 5}, 400),
        ):
            handled, h = _post('/api/curriculum/selection', payload)
            self.assertTrue(handled)
            self.assertEqual(h.sent[0], code, repr(payload))
            self.assertFalse(h.sent[1]['ok'])
        handled, h = _get('/api/curriculum/coverage?pack_id=nope')
        self.assertEqual(h.sent[0], 404)
        handled, h = _get('/api/curriculum/coverage?pack_id=cbse-class10-science&grade=9')
        self.assertEqual(h.sent[0], 400)

        # DELETE clears only prefs.curriculum and leaves other prefs intact.
        handled, h = _delete('/api/curriculum/selection')
        self.assertTrue(handled)
        self.assertEqual(h.sent, (200, {'ok': True}))
        prefs = history_db.get_learner_profile()['prefs']
        self.assertNotIn('curriculum', prefs)
        self.assertEqual(prefs['tone'], 'warm')
        handled, h = _get('/api/curriculum/coverage')
        self.assertEqual(h.sent[0], 404)

    def test_vocab_context_route_due_target_language_and_limit(self):
        with history_db._connect() as conn:
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at, lapses) "
                "VALUES ('hola', 'hello', 'es', now() - interval '2 hours', 1)"
            )
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at, lapses) "
                "VALUES ('gracias', 'thank you', 'es', now() - interval '1 hour', 0)"
            )
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at) "
                "VALUES ('futuro', 'future', 'es', now() + interval '2 days')"
            )
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at) "
                "VALUES ('apple', 'a fruit', 'en', now() - interval '1 hour')"
            )
            conn.execute(
                "INSERT INTO vocabulary_entries (term, meaning, language, due_at) "
                "VALUES ('namaste', 'hello in Hindi', 'hi', now() - interval '1 hour')"
            )
        history_db.update_learner_profile({'prefs': {'target_language': 'Spanish'}})
        handled, h = _get('/api/vocab/context')
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['language'], 'es')
        terms = [e['term'] for e in body['entries']]
        self.assertEqual(sorted(terms), ['gracias', 'hola'])
        self.assertNotIn('futuro', terms)
        self.assertNotIn('apple', terms)
        self.assertTrue(all(e['due'] for e in body['entries']))
        self.assertIn('hola (hello) [es]', body['line'])
        self.assertTrue(body['line'].startswith('Vocabulary to practice: '))
        self.assertEqual(body['line'], vocab.context_line(body['entries']))
        json.dumps(body)
        # Limit query param caps entries and context line.
        handled, h = _get('/api/vocab/context?limit=1')
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(len(h.sent[1]['entries']), 1)
        self.assertEqual(h.sent[1]['limit'], 1)
        self.assertEqual(h.sent[1]['line'].count(';'), 0)
        # Hindi profile target language.
        history_db.update_learner_profile({'prefs': {'target_language': 'Hindi'}})
        handled, h = _get('/api/vocab/context')
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['language'], 'hi')
        self.assertEqual([e['term'] for e in h.sent[1]['entries']], ['namaste'])
        self.assertIn('namaste (hello in Hindi) [hi]', h.sent[1]['line'])
        # Empty target language defaults to English entries.
        history_db.update_learner_profile({'prefs': {'target_language': ''}})
        handled, h = _get('/api/vocab/context')
        self.assertEqual(h.sent[1]['language'], 'en')
        self.assertEqual([e['term'] for e in h.sent[1]['entries']], ['apple'])
        # Public helper used by the tutor context follows the same rules.
        es_entries = feature_personalize.due_vocab_for_context('Spanish', limit=5)
        self.assertEqual({e['term'] for e in es_entries}, {'hola', 'gracias'})
        self.assertIn('hola (hello) [es]', feature_personalize.vocab_context_line('Spanish', limit=5))
        # No entries for an unused language yields empty line.
        self.assertEqual(feature_personalize.vocab_context_line('Arabic', limit=5), '')

    def test_db_down_returns_503_and_unknown_paths_unhandled(self):
        self._seed_evidence()
        handled, h = _get('/api/nope')
        self.assertFalse(handled)
        h = _Handler('/api/nope')
        self.assertFalse(feature_personalize.handle_post_json(h, '/api/nope', {}))
        self.assertFalse(feature_personalize.handle_delete(h, '/api/nope'))
        with mock.patch.object(history_db, '_connect', side_effect=RuntimeError('db down')):
            for path in ('/api/vocab/context', '/api/curriculum/coverage?pack_id=cbse-class10-science',
                         '/api/curriculum/coverage'):
                handled, h = _get(path)
                self.assertTrue(handled)
                self.assertEqual(h.sent[0], 503, path)
                self.assertFalse(h.sent[1]['ok'])
            handled, h = _post('/api/curriculum/selection', {'pack_id': 'cbse-class10-science'})
            self.assertTrue(handled)
            self.assertEqual(h.sent[0], 503)
            handled, h = _delete('/api/curriculum/selection')
            self.assertTrue(handled)
            self.assertEqual(h.sent[0], 503)
            # Listing packs never touches the DB.
            handled, h = _get('/api/curriculum')
            self.assertEqual(h.sent[0], 200)


if __name__ == '__main__':
    unittest.main(verbosity=2)
