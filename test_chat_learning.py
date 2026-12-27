#!/usr/bin/env python3
"""Unit tests for the learning-only chat v2 server brain (chat_learning.py)."""

import copy
import json
import unittest
from datetime import date, timedelta
from unittest import mock

import chat_learning as cl
import history_db


EM = chr(0x2014)
EN = chr(0x2013)


PATH = {
    'topic': 'Photosynthesis',
    'current_id': 'light',
    'items': [
        {'id': 'overview', 'title': 'Purpose and equation', 'status': 'mastered',
         'prompt': 'Explain what photosynthesis does.', 'kind': 'core'},
        {'id': 'light', 'title': 'Light reactions', 'status': 'needs_review',
         'prompt': 'Explain the light reactions step by step.', 'kind': 'core'},
        {'id': 'calvin', 'title': 'Calvin cycle', 'status': 'todo',
         'prompt': 'Teach me the Calvin cycle.', 'kind': 'detail'},
    ],
}

MASTERY = {
    'topics': [
        {'topic': 'Maths', 'total': 10, 'mastered': 4, 'due': 2, 'attempts': 10,
         'quiz_attempts': 8, 'quiz_correct': 6, 'quiz_accuracy': 75.0},
        {'topic': 'Biology', 'total': 8, 'mastered': 2, 'due': 3, 'attempts': 4,
         'quiz_attempts': 4, 'quiz_correct': 1, 'quiz_accuracy': 25.0},
    ],
    'summary': {},
}


class _Result:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _Tx:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeDBConn:
    def __init__(self, prefs_value=None):
        self.prefs_row = copy.deepcopy(prefs_value or {})
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def transaction(self):
        return _Tx()

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        upper = sql.strip().upper()
        if upper.startswith('SELECT PREFS'):
            return _Result({'prefs': copy.deepcopy(self.prefs_row)})
        return _Result(None)


def _fake_db_patch(conn):
    return mock.patch.object(history_db, '_connect', return_value=conn)


def _jsonb_identity():
    return mock.patch.object(history_db, '_jsonb', side_effect=lambda value: value)


class ConstantsAndPromptTests(unittest.TestCase):
    def test_public_constants(self):
        self.assertEqual(cl.MODES, ('explain', 'lesson', 'coach', 'quiz', 'homework', 'socratic', 'feynman', 'exam', 'spec'))
        for mode in cl.MODES:
            self.assertTrue(cl.MODE_LABELS.get(mode))
        self.assertEqual(cl.LESSON_OPEN, '[[LESSON]]')
        self.assertEqual(cl.LESSON_CLOSE, '[[/LESSON]]')
        self.assertEqual(cl.MAX_LESSON_JSON_CHARS, 9000)

    def test_coach_system_prompt_and_mirror_file(self):
        prompt = cl.LEARNING_COACH_SYSTEM
        self.assertGreater(len(prompt), 2000)
        self.assertIn('strict json', prompt.lower())
        self.assertIn('double-quoted', prompt.lower())
        self.assertIn('no markdown fences', prompt.lower())
        self.assertIn('em dashes or en dashes', prompt)
        for kind in ('teachback', 'feynman', 'defend', 'viva', 'viva_next', 'step', 'flaw',
                     'mark', 'straight_talk', 'hotspot', 'swap_grade', 'jot',
                     'wrap', 'recap', 'topic_watch'):
            self.assertIn(kind, prompt)
        self.assertTrue(all(ord(c) < 128 for c in prompt))
        with open('harness/prompts/learning_coach_system.md', encoding='utf-8') as fh:
            mirror = fh.read()
        self.assertEqual(mirror, prompt)

    def test_lesson_prompt_helpers(self):
        policy = cl.lesson_contract_policy()
        self.assertIn('Lesson Contract', policy)
        self.assertIn('[[LESSON]]', policy)
        instr = cl.lesson_instructions()
        for key in ('objective', 'cloze', 'teach_back', 'misconception', 'transfer', 'prereq',
                    'detour', 'hotspot', 'visual', 'math_steps', 'scrub', 'whatif', 'mnemonic',
                    'plate', 'lab', 'figure', 'marks', 'whiteboard_notes', 'explain_prompt'):
            self.assertIn(key, instr)
        for text in (policy, instr):
            self.assertTrue(all(ord(c) < 128 for c in text))
            self.assertNotIn(EM, text)
            self.assertNotIn(EN, text)


class LessonNormalizationTests(unittest.TestCase):
    def _full_lesson(self):
        return {
            'objective': 'Why ice floats ' + EM + ' density and lattice',
            'hints': ['r1', 'r2', 'r3', 'r4', 'r5'],
            'cloze': {'before': 'Ice floats because ', 'after': '.', 'answer': 'it is less dense',
                      'accept': ['less dense', 'less dense']},
            'pretest': {'question': 'Which is denser?', 'options': ['Ice', 'Water', 'Air', 'Steam', 'Extra'],
                        'answer': 1, 'why': 'Water is denser.'},
            'predict': {'question': 'Float?', 'options': ['Yes', 'No'], 'answer': 0, 'why': 'Less dense.'},
            'teach_back': {'prompt': 'Teach it back', 'key_points': ['a', 'b', 'c', 'd', 'e', 'f', 'g']},
            'defend': {'challenge': 'What if salt is added?', 'ideal': 'Density rises.'},
            'viva': {'topic': 'Density', 'openers': ['Convince me.', 'What if?', 'Where does it break?', 'Extra']},
            'flaw': {'title': 'Find it', 'lines': ['one', 'two', 'three'], 'buggy': 1, 'why': 'Wrong.'},
            'mark': {'prompt': 'Explain', 'criteria': ['claim', 'evidence']},
            'misconception': {'wrong': 'Ice is heavier', 'right': 'Ice is less dense', 'probe': 'Why float?'},
            'transfer': {'question': 'Where else?', 'answer': 'Ship hull', 'key_points': ['density']},
            'remember': {'question': 'Why floats?', 'answer': 'less dense', 'accept': ['density']},
            'prereq': {'checks': [
                {'question': 'q1', 'options': ['a', 'b', 'c', 'd', 'e'], 'answer': 0},
                {'question': 'q2', 'options': ['a', 'b'], 'answer': 1},
                {'question': 'q3', 'options': ['a', 'b'], 'answer': 0},
            ], 'mini_lesson': 'Density is mass per volume.', 'retry': 'Try again.'},
            'detour': {'question': 'Where does it show up?', 'topic': 'Buoyancy', 'answer': 'Ships.'},
            'phrase': 'ice is a loose cage ' + EN + ' so light',
            'why': 'A lattice view shows spacing.',
            'hotspots': {'Open lattice': 'More space per molecule.'},
            'visual': {
                'kind': 'lab',
                'steps': [{'label': 'Open', 'detail': 'Loose lattice'}, {'label': 'Float', 'detail': 'Rises'}],
                'predict': {'question': 'Predict', 'options': ['sink', 'float'], 'answer': 1},
                'whatif': {'question': 'Change salt', 'variable': 'salt', 'unit': 'g', 'min': 10, 'max': 1,
                           'start': 50, 'outcomes': ['low', 'mid', 'high'], 'answer': 1},
                'mnemonic': {'scene': 'Ice cube boat', 'items': [{'label': 'open', 'detail': 'spaces'}],
                             'jingle': ['ice is light', 'floats just right']},
                'plate': {'title': 'Floating field guide', 'pins': [{'label': 'Lattice', 'detail': 'open'}],
                          'mascot': 'Penguin guide'},
                'lab': {'kind': 'slider', 'question': 'Drag salt', 'predict': ['sink', 'float'],
                        'answer': 1, 'items': ['salt', 'ice'], 'variable': 'salt', 'unit': 'g',
                        'min': 0, 'max': 10, 'start': 5},
                'figure': {'see': 'A block in water', 'read': 'Read the line', 'means': 'Less dense',
                           'trap': 'Not to scale', 'regions': [{'label': 'block', 'detail': 'ice'}]},
                'marks': [{'n': 1, 'label': 'Lattice', 'note': 'Open structure'}, {'label': 'Float', 'note': 'Rises'}],
                'whiteboard_notes': ['Draw two lattice cards'],
                'explain_prompt': 'Explain this figure.',
            },
            'math_steps': [{'step': 'rho = m / V', 'why': 'density definition'}],
            'unknown_top': 'drop me',
        }

    def test_full_lesson_normalizes_and_deep_copies(self):
        raw = self._full_lesson()
        original = copy.deepcopy(raw)
        lesson, err = cl.normalize_lesson_block(raw)
        self.assertIsNone(err)
        self.assertIsNotNone(lesson)
        self.assertEqual(raw, original)
        self.assertNotIn('unknown_top', lesson)
        self.assertEqual(lesson['objective'], 'Why ice floats - density and lattice')
        self.assertEqual(lesson['phrase'], 'ice is a loose cage - so light')
        self.assertEqual(len(lesson['hints']), 4)
        self.assertEqual(len(lesson['teach_back']['key_points']), 6)
        self.assertEqual(len(lesson['pretest']['options']), 4)
        self.assertEqual(lesson['cloze']['accept'], ['less dense'])
        self.assertEqual(len(lesson['prereq']['checks']), 3)
        self.assertRegex(lesson['viva']['openers'][0], 'Convince')
        self.assertEqual(len(lesson['viva']['openers']), 4)
        self.assertEqual(lesson['flaw']['buggy'], 1)
        self.assertEqual(lesson['visual']['kind'], 'lab')
        self.assertEqual(lesson['visual']['whatif']['min'], 1.0)
        self.assertEqual(lesson['visual']['whatif']['max'], 10.0)
        self.assertEqual(lesson['visual']['whatif']['start'], 10.0)
        self.assertEqual(lesson['visual']['marks'][1]['n'], 2)
        self.assertEqual(lesson['visual']['whiteboard_notes'], ['Draw two lattice cards'])
        self.assertEqual(lesson['math_steps'][0]['step'], 'rho = m / V')
        # Deep copy: mutating result does not touch input.
        lesson['visual']['steps'][0]['label'] = 'Changed'
        self.assertEqual(raw['visual']['steps'][0]['label'], 'Open')

    def test_lesson_rejections_and_bounds(self):
        self.assertEqual(cl.normalize_lesson_block([]), (None, 'lesson block JSON is not an object'))
        self.assertEqual(cl.normalize_lesson_block('x')[0], None)
        lesson, err = cl.normalize_lesson_block({'unknown': 'x'})
        self.assertIsNone(lesson)
        self.assertIn('no usable fields', err)
        big = {'objective': 'x' * 9500}
        lesson, err = cl.normalize_lesson_block(big)
        self.assertIsNone(lesson)
        self.assertIn('too large', err)
        self.assertEqual(cl.LESSON_OPEN, '[[LESSON]]')

        lesson, err = cl.normalize_lesson_block({
            'objective': 'a' * 300,
            'hints': ['h1', 'h2', 'h3', 'h4', 'h5'],
            'pretest': {'question': 'q', 'options': ['one'], 'answer': 0},
            'predict': {'question': 'q', 'options': ['a', 'b'], 'answer': 5},
            'prereq': {'checks': [{'question': 'q', 'options': ['only'], 'answer': 0}]},
            'flaw': {'lines': ['a', 'b'], 'buggy': 9},
            'visual': {'kind': 'unknown', 'steps': [{'label': 'x'}]},
            'math_steps': [{'step': 's1', 'why': 'w1'}, 's2'],
        })
        self.assertIsNone(err)
        self.assertEqual(len(lesson['objective']), 240)
        self.assertEqual(len(lesson['hints']), 4)
        self.assertNotIn('pretest', lesson)
        self.assertNotIn('predict', lesson)
        self.assertNotIn('prereq', lesson)
        self.assertNotIn('flaw', lesson)
        self.assertNotIn('visual', lesson)
        self.assertEqual(len(lesson['math_steps']), 2)

    def test_visual_subkeys(self):
        cases = [
            {'kind': 'scrub', 'steps': [{'label': 'Step', 'detail': 'Detail'}]},
            {'kind': 'whatif', 'whatif': {'question': 'q', 'variable': 'x', 'unit': 'm', 'min': 0, 'max': 5,
                                          'start': 2, 'outcomes': ['a', 'b'], 'answer': 0}},
            {'kind': 'mnemonic', 'mnemonic': {'scene': 'scene', 'items': [{'label': 'a', 'detail': 'b'}], 'jingle': ['x']}},
            {'kind': 'plate', 'plate': {'title': 't', 'pins': [{'label': 'p', 'detail': 'd'}], 'mascot': 'm'}},
            {'kind': 'lab', 'lab': {'kind': 'ramp', 'question': 'q', 'predict': ['a', 'b'], 'answer': 0, 'items': ['i']}},
            {'kind': 'figure', 'figure': {'see': 's', 'read': 'r', 'means': 'm', 'trap': 't'}},
            {'kind': 'marks', 'marks': [{'n': 1, 'label': 'L', 'note': 'N'}]},
            {'kind': 'board', 'whiteboard_notes': ['note'], 'explain_prompt': 'explain'},
        ]
        for vis in cases:
            with self.subTest(kind=vis['kind']):
                lesson, err = cl.normalize_lesson_block({'visual': vis})
                self.assertIsNone(err)
                self.assertIn('visual', lesson)
                self.assertEqual(lesson['visual']['kind'], vis['kind'])
        for bad_kind in ('slider', 'unknown', ''):
            lesson, err = cl.normalize_lesson_block({'visual': {'kind': bad_kind, 'steps': [{'label': 'a'}]}})
            self.assertIsNone(lesson)
            self.assertIsNotNone(err)


class GradingTests(unittest.TestCase):
    def test_grade_short_text_and_numeric(self):
        r = cl.grade_short('It is less dense.', 'it is less dense')
        self.assertTrue(r['correct'])
        self.assertEqual(r['expected'], 'it is less dense')
        self.assertIn('Correct', r['feedback'])
        self.assertTrue(cl.grade_short('less dense', 'it is less dense', ['less dense'])['correct'])
        self.assertTrue(cl.grade_short('28 states', '28')['correct'])
        self.assertTrue(cl.grade_short('0.50', '0.5')['correct'])
        self.assertTrue(cl.grade_short('10 m/s', '10')['correct'])
        self.assertFalse(cl.grade_short('280', '28')['correct'])
        self.assertFalse(cl.grade_short('denser', 'less dense')['correct'])
        self.assertFalse(cl.grade_short('', 'less dense')['correct'])
        no_key = cl.grade_short('x', '')
        self.assertFalse(no_key['correct'])
        self.assertIn('No answer key', no_key['feedback'])

    def test_grade_cloze(self):
        lesson = {'cloze': {'before': 'Ice floats because ', 'after': '.',
                            'answer': 'it is less dense', 'accept': ['less dense']}}
        ok = cl.grade_cloze('less dense', lesson)
        self.assertTrue(ok['correct'])
        self.assertEqual(ok['expected'], 'it is less dense')
        ok2 = cl.grade_cloze('it is less dense', lesson['cloze'])
        self.assertTrue(ok2['correct'])
        bad = cl.grade_cloze('it is heavy', lesson)
        self.assertFalse(bad['correct'])
        self.assertIn('Expected', bad['feedback'])
        empty = cl.grade_cloze('', lesson)
        self.assertFalse(empty['correct'])
        self.assertIn('Type', empty['feedback'])
        self.assertFalse(cl.grade_cloze('x', {})['correct'])
        self.assertFalse(cl.grade_cloze('x', 'bad')['correct'])

    def test_grade_teachback_local(self):
        local = cl.grade_teachback_local(
            'Ice floats because the open lattice makes it less dense and it floats on water.',
            ['open lattice', 'less dense', 'floats', 'heat capacity'])
        self.assertEqual(local['covered'], ['open lattice', 'less dense', 'floats'])
        self.assertEqual(local['missed'], ['heat capacity'])
        self.assertEqual(local['score'], 75)
        self.assertGreater(local['words'], 10)
        empty = cl.grade_teachback_local('', ['a point'])
        self.assertEqual(empty['score'], 0)
        self.assertEqual(empty['missed'], ['a point'])
        no_points = cl.grade_teachback_local('one two three four five six', [])
        self.assertEqual(no_points['score'], 24)
        self.assertEqual(set(no_points.keys()), {'score', 'covered', 'missed', 'words'})
        plural = cl.grade_teachback_local('the reactions happen', ['reaction'])
        self.assertEqual(plural['covered'], ['reaction'])


class CoachTests(unittest.TestCase):
    KINDS = ('teachback', 'feynman', 'defend', 'viva', 'viva_next', 'step', 'flaw', 'mark',
             'straight_talk', 'hotspot', 'swap_grade', 'jot', 'wrap', 'recap', 'topic_watch')

    def test_coach_prompt_all_kinds(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                prompt = cl.coach_prompt(kind, {'text': 'learner answer', 'topic': 'Ice'})
                self.assertIn(kind, prompt)
                self.assertIn('strict json', prompt.lower())
                self.assertIn('double quotes', prompt.lower())
                self.assertIn('no markdown fences', prompt.lower())
                self.assertIn('em dashes or en dashes', prompt)
                self.assertNotIn(EM, prompt)
                self.assertNotIn(EN, prompt)
                self.assertTrue(all(ord(c) < 128 for c in prompt))
                self.assertIn('learner answer', prompt)
        unknown = cl.coach_prompt('mystery', {})
        self.assertIn('strict json', unknown.lower())

    def test_code_generate_prompt_is_compact_and_task_specific(self):
        base = {'language': 'JavaScript', 'task': 'check', 'level': 'intro',
                'required_verdict': 'buggy', 'max_lines': 12}
        prompt = cl.coach_prompt('code_generate', base)
        self.assertLess(len(prompt), 3200)
        self.assertIn('TASK KIND: code_generate', prompt)
        self.assertIn('JavaScript', prompt)
        self.assertIn('Required keys:', prompt)
        self.assertIn('strict JSON', prompt)
        self.assertIn('double quotes', prompt.lower())
        self.assertIn('no markdown fences', prompt.lower())
        self.assertIn('em dashes or en dashes', prompt)
        self.assertNotIn(EM, prompt)
        self.assertNotIn(EN, prompt)
        self.assertTrue(all(ord(c) < 128 for c in prompt))
        sound = cl.coach_prompt('code_generate', dict(base, required_verdict='sound'))
        self.assertIn('SOUND card', sound)
        fix = cl.coach_prompt('code_generate', dict(base, task='fix', required_verdict='buggy'))
        self.assertIn('fix_options is 3 or 4 objects', fix)
        self.assertIn('"id":"A"', fix)
        self.assertIn('replacement, not code or label', fix)
        self.assertIn('think carefully', prompt.lower())
        self.assertNotIn('Do not deliberate', prompt)

    def test_code_verify_quality_prompts(self):
        core = cl.coach_prompt('code_verify', {'language': 'Python', 'prompt': 'Return the last item.',
                                               'code': 'def last_item(items):\n    return items[len(items)]'})
        self.assertIn('failing_input', core)
        self.assertIn('edge_cases', core)
        self.assertIn('reason carefully', core)
        meta = cl.coach_prompt('code_verify_meta', {'checks': [], 'trace_cases': []})
        self.assertIn('checks_ok', meta)
        self.assertIn('trace_ok', meta)
        self.assertIn('distractors_ok', meta)
        pick = cl.coach_prompt('code_pick', {'candidates': [{'candidate': 1}, {'candidate': 2}]})
        self.assertIn('winner', pick)
        self.assertIn('freshness', pick)
        for prompt in (core, meta, pick):
            self.assertIn('strict json', prompt.lower())
            self.assertIn('double quotes', prompt.lower())
            self.assertIn('no markdown fences', prompt.lower())
            self.assertIn('em dashes or en dashes', prompt)
            self.assertNotIn(EM, prompt)
            self.assertNotIn(EN, prompt)
            self.assertTrue(all(ord(c) < 128 for c in prompt))

    def test_parse_coach_json_robust(self):
        raw = 'prose ```json\n{"score":"82","verdict":"Good ' + EM + ' work","rows":[{"label":"A","ok":"true","note":"' + ('n' * 900) + '"}],"flag":false}\n``` trailing'
        parsed = cl.parse_coach_json(raw, {'score': 1})
        self.assertEqual(parsed['score'], 82)
        self.assertEqual(parsed['verdict'], 'Good - work')
        self.assertTrue(parsed['rows'][0]['ok'])
        self.assertEqual(len(parsed['rows'][0]['note']), 600)
        self.assertFalse(parsed['flag'])
        fallback = {'score': 5, 'rows': []}
        self.assertEqual(cl.parse_coach_json('not json at all', fallback), fallback)
        self.assertEqual(cl.parse_coach_json('', fallback), fallback)
        # Fallback is a copy.
        out = cl.parse_coach_json('broken', fallback)
        out['score'] = 99
        self.assertEqual(fallback['score'], 5)
        # Multiple objects: take first.
        first = cl.parse_coach_json('{"score": 10} {"score": 20}', {})
        self.assertEqual(first['score'], 10)
        # Dict input accepted.
        self.assertEqual(cl.parse_coach_json({'score': '70'}, {})['score'], 70)

    def test_fill_teachback_result_fallback_and_merge(self):
        local = {'score': 67, 'covered': ['less dense', 'floats'], 'missed': ['open lattice'], 'words': 7}
        payload = {'answer': 'Ice floats because it is less dense.', 'probe': 'Why?', 'kind': 'teachback'}
        fb = cl.fill_teachback_result('teachback', local, {}, payload)
        self.assertTrue(fb['fallback'])
        self.assertEqual(fb['score'], 67)
        self.assertEqual(fb['covered'], ['less dense', 'floats'])
        self.assertEqual(fb['missed'], ['open lattice'])
        self.assertEqual(len(fb['rows']), 3)
        self.assertEqual(fb['model'], 'Ice floats because it is less dense.')
        self.assertEqual(set(fb.keys()), {'kind', 'score', 'verdict', 'rows', 'covered', 'missed',
                                          'gap', 'question', 'model', 'strengths', 'next', 'fallback'})
        parsed = {
            'score': 82, 'verdict': 'Strong ' + EM,
            'rows': [{'label': 'less dense', 'ok': True, 'note': 'nice'}],
            'covered': ['density'], 'missed': ['lattice'], 'gap': 'Missing lattice.',
            'question': 'Why lattice?', 'model': 'Model text', 'strengths': ['Clear'], 'next': 'Retry',
        }
        merged = cl.fill_teachback_result('teachback', local, parsed, payload)
        self.assertFalse(merged['fallback'])
        self.assertEqual(merged['score'], 82)
        self.assertEqual(merged['verdict'], 'Strong -')
        self.assertEqual(merged['gap'], 'Missing lattice.')
        self.assertEqual(merged['model'], 'Model text')
        self.assertIn('open lattice', merged['missed'])
        self.assertTrue(any(r['label'] == 'open lattice' and not r['ok'] for r in merged['rows']))
        self.assertIn('density', merged['covered'])
        self.assertEqual(merged['question'], 'Why lattice?')
        self.assertEqual(merged['strengths'], ['Clear'])
        self.assertEqual(merged['next'], 'Retry')


class VoiceAndFigureTests(unittest.TestCase):
    def test_syllable_split(self):
        for word in ('photosynthesis', 'banana', 'apple', 'water', 'happy', 'three', 'cat', 'Photosynthesis'):
            parts = cl.syllable_split(word)
            self.assertGreaterEqual(len(parts), 1)
            self.assertEqual(''.join(parts), word)
        self.assertEqual(cl.syllable_split('Photosynthesis'), ['Pho', 'to', 'syn', 'the', 'sis'])
        self.assertEqual(cl.syllable_split(''), [])
        self.assertEqual(cl.syllable_split(None), [])

    def test_phoneme_hint(self):
        self.assertIn('teeth', cl.phoneme_hint('three'))
        self.assertIn('Curl the tongue', cl.phoneme_hint('red'))
        self.assertIn('lower lip', cl.phoneme_hint('van'))
        self.assertIn('Round both lips', cl.phoneme_hint('wet'))
        self.assertIn('hiss', cl.phoneme_hint('sun'))
        self.assertIn('sh', cl.phoneme_hint('ship'))
        self.assertIn('vowel', cl.phoneme_hint('cat'))
        self.assertTrue(cl.phoneme_hint(''))
        for word in ('three', 'red', 'van', 'ship', 'cat'):
            self.assertTrue(all(ord(c) < 128 for c in cl.phoneme_hint(word)))

    def test_shadow_compare(self):
        perfect = cl.shadow_compare('Three red ships', 'three red ships')
        self.assertEqual(perfect['accuracy'], 100)
        self.assertTrue(all(w['ok'] for w in perfect['words']))
        self.assertEqual(perfect['missed'], [])
        partial = cl.shadow_compare('three red ships', 'red')
        self.assertEqual(partial['accuracy'], 33)
        self.assertEqual(partial['missed'][0]['word'], 'three')
        self.assertEqual(partial['missed'][0]['syllables'], ['three'])
        self.assertIn('teeth', partial['missed'][0]['mouth'])
        self.assertTrue(partial['tip'])
        self.assertEqual(len(partial['words']), 3)
        empty = cl.shadow_compare('', 'hello')
        self.assertEqual(empty['accuracy'], 0)
        self.assertEqual(empty['words'], [])
        no_heard = cl.shadow_compare('hello world', '')
        self.assertEqual(no_heard['accuracy'], 0)
        self.assertEqual(len(no_heard['missed']), 2)

    def test_say_exam_metrics(self):
        m = cl.say_exam_metrics('um so I think, uh, you know, it is good', 30, [1.0, 3.5])
        self.assertEqual(m['words'], 10)
        self.assertEqual(m['wpm'], 20)
        self.assertIn('um', m['fillers'])
        self.assertIn('you know', m['fillers'])
        self.assertGreaterEqual(m['filler_count'], 3)
        self.assertEqual(m['long_pauses'], 1)
        self.assertGreater(m['pause_ratio'], 0)
        self.assertLess(m['clarity'], 100)
        self.assertEqual(set(m.keys()), {'wpm', 'words', 'fillers', 'filler_count',
                                         'long_pauses', 'pause_ratio', 'clarity'})
        clean_text = ' '.join(['This is a clear and steady explanation with concrete detail and no filler words at all'] * 4)
        clean = cl.say_exam_metrics(clean_text, 30, [])
        self.assertEqual(clean['filler_count'], 0)
        self.assertGreater(clean['clarity'], 80)
        zero = cl.say_exam_metrics('', 0)
        self.assertEqual(zero['wpm'], 0)
        self.assertEqual(zero['clarity'], 0)
        dict_pauses = cl.say_exam_metrics('hello world', 10, {'pauses': [1, 2, 3]})
        self.assertEqual(dict_pauses['long_pauses'], 2)


class StatePrefsTests(unittest.TestCase):
    def test_empty_and_normalize_state(self):
        empty = cl.empty_state()
        self.assertEqual(empty['mode'], 'explain')
        self.assertEqual(empty['lessons'], {})
        self.assertIsNone(empty['rough_patch'])
        self.assertEqual(cl.normalize_state(None), empty)
        self.assertEqual(cl.normalize_state({}), empty)
        raw = {
            'mode': 'Coach me',
            'three_things': ['I can explain density', {'text': 'I can solve one', 'done': 'true'}],
            'parked': ['Why is the sky blue?', {'id': 'p1', 'question': 'Why?', 'why': 'later', 'status': 'done'}],
            'energy': 'fumes',
            'rough_patch': {'text': 'hard', 'choices': ['hint']},
            'recall': {'question': 'Why floats?', 'answer': 'less dense'},
            'lessons': {'12': {'objective': 'Ice ' + EM, 'unknown': 1}, 'bad': {'unknown': 2}},
            'stuck': 3,
            'hints': {'12': {'level': 9, 'solved_with': 2}, '13': 1},
            'margins': [{'quote': 'quote', 'note': 'note'}],
            'watch': [{'topic': 'Bio', 'brief': 'brief'}],
            'context_used': [{'kind': 'mode', 'label': 'Mode', 'detail': 'detail'}],
            'active_style': 'Visual',
            'unknown_key': 'drop',
        }
        st = cl.normalize_state(raw)
        self.assertEqual(st['mode'], 'coach')
        self.assertEqual(st['three_things'][0]['text'], 'I can explain density')
        self.assertTrue(st['three_things'][1]['done'])
        self.assertEqual(len(st['parked']), 2)
        self.assertEqual(st['parked'][0]['id'][:3], 'pk-')
        self.assertEqual(st['energy'], 'fumes')
        self.assertEqual(st['rough_patch']['active'], True)
        self.assertEqual(st['recall']['accept'], ['less dense'])
        self.assertEqual(st['lessons']['12']['objective'], 'Ice -')
        self.assertNotIn('bad', st['lessons'])
        self.assertEqual(st['stuck'], 3)
        self.assertEqual(st['hints']['12']['level'], 4)
        self.assertEqual(st['hints']['13']['level'], 1)
        self.assertEqual(st['margins'][0]['quote'], 'quote')
        self.assertEqual(st['watch'][0]['topic'], 'Bio')
        self.assertEqual(st['active_style'], 'visual')
        self.assertEqual(st['context_used'][0]['kind'], 'mode')
        self.assertNotIn('unknown_key', st)
        self.assertEqual(cl.normalize_state(st), st)
        self.assertIsNone(cl.normalize_state({'rough_patch': {'active': False}})['rough_patch'])
        self.assertEqual(cl.normalize_state({'mode': 'nonsense'})['mode'], 'explain')

    def test_normalize_prefs_defaults_and_fields(self):
        p = cl.normalize_prefs(None)
        for key in ('straight_talk', 'focus_lane', 'thread_torch', 'fair_check', 'switch_path',
                    'kids_mode', 'call_mode', 'whisper_mode', 'heard_confirm', 'think_aloud'):
            self.assertFalse(p[key])
        self.assertFalse(p['heard_confirm'])
        self.assertNotIn('code_switch_lang', p)
        self.assertNotIn('two_lane_lang', p)
        self.assertEqual(p['tts_lang'], '')
        self.assertEqual(p['autopilot'], {'enabled': True, 'style': '', 'stats': {}})
        self.assertEqual(p['spec'], {'board': '', 'subject': '', 'tier': '', 'date': ''})
        self.assertEqual(p['monday'], {'enabled': False, 'weekday': 0, 'hour': 9, 'last_call_at': ''})
        self.assertIn('phrases', p)
        self.assertIn('proofs', p)
        self.assertIn('misconceptions', p)
        self.assertIn('courses', p)
        self.assertIn('classes', p)
        self.assertIn('tricky_words', p)

        raw = {
            'straight_talk': 'on',
            'focus_lane': 1,
            'heard_confirm': 'false',
            'code_switch_lang': 'Hindi',
            'two_lane_lang': 'hi',
            'tts_lang': 'en-us',
            'spec': {'board': 'CBSE', 'subject': 'Science', 'tier': 'Class 10',
                     'date': '2026-12-31T10:00:00'},
            'monday': {'enabled': True, 'weekday': 'Monday', 'hour': 99},
            'autopilot': {'enabled': False, 'style': 'VISUAL',
                          'stats': {'visual|maths': {'style': 'visual', 'subject': 'Maths', 'correct': 2, 'total': 3}}},
            'phrases': ['first', 'second', 'first'],
            'tricky_words': ['rhythm', 'rhythm', 'queue'],
            'proofs': [{'topic': 'Maths', 'title': 'Fractions', 'quote': 'I can do it'}],
            'misconceptions': [{'wrong': 'bigger falls faster', 'right': 'mass does not matter', 'count': 2}],
            'unknown_pref': 'drop',
        }
        norm = cl.normalize_prefs(raw)
        self.assertTrue(norm['straight_talk'])
        self.assertTrue(norm['focus_lane'])
        self.assertFalse(norm['heard_confirm'])
        self.assertNotIn('code_switch_lang', norm)
        self.assertNotIn('two_lane_lang', norm)
        self.assertEqual(norm['spec']['date'], '2026-12-31')
        self.assertTrue(norm['monday']['enabled'])
        self.assertEqual(norm['monday']['weekday'], 0)
        self.assertEqual(norm['monday']['hour'], 23)
        self.assertEqual(norm['autopilot']['style'], 'visual')
        self.assertFalse(norm['autopilot']['enabled'])
        self.assertEqual(norm['autopilot']['stats']['visual|maths']['total'], 3)
        self.assertEqual(norm['phrases'], ['first', 'second'])
        self.assertEqual(norm['tricky_words'], ['rhythm', 'queue'])
        self.assertEqual(norm['proofs'][0]['at'], '')
        self.assertEqual(norm['misconceptions'][0]['count'], 2)
        self.assertNotIn('unknown_pref', norm)
        self.assertEqual(cl.normalize_prefs(norm), norm)
        bad_date = cl.normalize_prefs({'spec': {'date': 'not-a-date'}})
        self.assertEqual(bad_date['spec']['date'], '')

    def test_state_db_get_save_mocked(self):
        meta = {'metadata': {'learning_chat': {'mode': 'coach', 'stuck': 2}}}
        with mock.patch.object(history_db, 'get_session_meta', return_value=meta) as gm:
            st = cl.get_state('sess_1234')
        self.assertEqual(st['mode'], 'coach')
        self.assertEqual(st['stuck'], 2)
        gm.assert_called_once_with('sess_1234')
        with mock.patch.object(history_db, 'get_session_meta', side_effect=RuntimeError('db down')):
            self.assertEqual(cl.get_state('sess_1234'), cl.empty_state())
        self.assertEqual(cl.get_state(''), cl.empty_state())
        conn = FakeDBConn()
        seen = {}

        def fake_update(sid, metadata):
            seen['sid'] = sid
            seen['metadata'] = metadata
            seen['insert_seen'] = any('INSERT INTO chat_sessions' in sql for sql, _ in conn.executed)
            return True

        with _fake_db_patch(conn), mock.patch.object(history_db, 'update_session_meta', side_effect=fake_update):
            cl.save_state('sess_1234', {'mode': 'quiz', 'unknown': 'drop'})
        self.assertEqual(seen['sid'], 'sess_1234')
        self.assertEqual(seen['metadata']['learning_chat']['mode'], 'quiz')
        self.assertNotIn('unknown', seen['metadata']['learning_chat'])
        self.assertTrue(seen['insert_seen'])
        insert_sql, insert_params = conn.executed[0]
        self.assertIn('INSERT INTO chat_sessions (id, title) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING', insert_sql)
        self.assertEqual(insert_params, ('sess_1234', 'New chat'))

        # DB failure while ensuring the row is swallowed before update_session_meta.
        with mock.patch.object(history_db, '_connect', side_effect=RuntimeError('db down')), \
                mock.patch.object(history_db, 'update_session_meta') as um:
            self.assertIsNone(cl.save_state('sess_1234', {'mode': 'quiz'}))
        um.assert_not_called()
        conn2 = FakeDBConn()
        with _fake_db_patch(conn2), mock.patch.object(history_db, 'update_session_meta', side_effect=RuntimeError('db down')):
            self.assertIsNone(cl.save_state('sess_1234', {'mode': 'quiz'}))
        self.assertIsNone(cl.save_state('', {'mode': 'quiz'}))

    def test_prefs_db_load_save_mocked(self):
        row = {'target_language': 'hi', 'learning': {'straight_talk': True, 'code_switch_lang': 'Hindi'}}
        conn = FakeDBConn(row)
        with _fake_db_patch(conn):
            loaded = cl.load_prefs()
        self.assertTrue(loaded['straight_talk'])
        self.assertNotIn('code_switch_lang', loaded)
        self.assertIn('SELECT prefs FROM learner_profile', conn.executed[0][0])

        conn = FakeDBConn(row)
        with _fake_db_patch(conn), _jsonb_identity():
            saved = cl.save_prefs({'focus_lane': True})
        self.assertTrue(saved['straight_talk'])
        self.assertTrue(saved['focus_lane'])
        self.assertNotIn('code_switch_lang', saved)
        update_sql, params = conn.executed[-1]
        self.assertIn("COALESCE(prefs, '{}'::jsonb) ||", update_sql)
        self.assertEqual(set(params[0].keys()), {'learning'})
        self.assertIn('pg_advisory_xact_lock', conn.executed[0][0])

        conn = FakeDBConn({'learning': {'straight_talk': False, 'phrases': ['old']}})
        with _fake_db_patch(conn), _jsonb_identity():
            saved2 = cl.save_prefs(lambda p: dict(p, focus_lane=True, phrases=(p['phrases'] or []) + ['new']))
        self.assertTrue(saved2['focus_lane'])
        self.assertFalse(saved2['straight_talk'])
        self.assertEqual(saved2['phrases'], ['old', 'new'])

        with mock.patch.object(history_db, '_connect', side_effect=RuntimeError('down')):
            fallback = cl.load_prefs()
            self.assertEqual(fallback, cl.normalize_prefs(None))
            fallback2 = cl.save_prefs({'kids_mode': True})
        self.assertTrue(fallback2['kids_mode'])

    def test_record_quiz_outcome_updates_autopilot(self):
        state = {'mode': 'coach', 'active_style': 'step-by-step'}
        prefs = cl.normalize_prefs({'autopilot': {'stats': {'step-by-step|maths': {'style': 'step-by-step',
                                                                                'subject': 'Maths', 'correct': 1, 'total': 1}}}})
        captured = {}

        def fake_save(updater):
            captured['called'] = True
            result = updater(copy.deepcopy(prefs))
            return cl.normalize_prefs(result)

        with mock.patch.object(cl, 'get_state', return_value=state), \
                mock.patch.object(cl, 'load_prefs', return_value=prefs), \
                mock.patch.object(cl, 'save_prefs', side_effect=fake_save):
            out = cl.record_quiz_outcome('sess_1234', 'Maths', True)
        self.assertTrue(captured['called'])
        entry = out['autopilot']['stats']['step-by-step|maths']
        self.assertEqual(entry['correct'], 2)
        self.assertEqual(entry['total'], 2)
        self.assertEqual(entry['style'], 'step-by-step')
        self.assertEqual(entry['subject'], 'Maths')
        with mock.patch.object(cl, 'get_state', return_value={'mode': 'quiz'}), \
                mock.patch.object(cl, 'load_prefs', return_value=prefs), \
                mock.patch.object(cl, 'save_prefs', side_effect=lambda u: cl.normalize_prefs(u(copy.deepcopy(prefs)))):
            out2 = cl.record_quiz_outcome('sess_1234', '', 'false', style='visual')
        entry2 = out2['autopilot']['stats']['visual|general']
        self.assertEqual(entry2['correct'], 0)
        self.assertEqual(entry2['total'], 1)


class DerivedAndPlanTests(unittest.TestCase):
    def test_derive_suggestions(self):
        sugg = cl.derive_suggestions(PATH, {}, None)
        self.assertEqual(len(sugg['three_things']), 3)
        self.assertIn('Light reactions', sugg['three_things'][0])
        self.assertIn('Calvin cycle', sugg['three_things'][1])
        self.assertTrue(sugg['next_steps'])
        self.assertEqual(sugg['next_steps'][0]['id'], 'light')
        self.assertIn('kind', sugg['next_steps'][0])
        block = sugg['block']
        self.assertEqual(block['minutes'], 15)
        self.assertEqual([s['minutes'] for s in block['steps']], [3, 8, 4])
        self.assertEqual(len(block['steps']), 3)
        exit_ticket = sugg['exit_ticket']
        self.assertEqual(exit_ticket['title'], 'Where we landed')
        self.assertEqual(len(exit_ticket['lines']), 3)
        self.assertFalse(exit_ticket['saved'])
        self.assertEqual(sugg['autopilot_style'], 'step-by-step')
        override = cl.derive_suggestions(PATH, {'autopilot': {'style': 'visual'}}, None)
        self.assertEqual(override['autopilot_style'], 'visual')
        math_spec = cl.derive_suggestions(None, {'spec': {'subject': 'Maths', 'board': 'AQA', 'tier': 'GCSE'}}, None)
        self.assertEqual(math_spec['autopilot_style'], 'step-by-step')
        self.assertEqual(len(math_spec['three_things']), 3)
        weak_auto = cl.normalize_prefs({
            'spec': {'subject': 'Maths'},
            'autopilot': {'stats': {'visual|maths': {'style': 'visual', 'subject': 'Maths', 'correct': 0, 'total': 3}}},
        })
        switched = cl.derive_suggestions(None, weak_auto, None)
        self.assertEqual(switched['autopilot_style'], 'exam-shaped')
        mastery_only = cl.derive_suggestions(None, {}, MASTERY)
        self.assertTrue(any('Maths' in x for x in mastery_only['three_things']))
        self.assertTrue(mastery_only['next_steps'])

    def test_spec_grade_boards_and_breakdown(self):
        tomorrow = (date.today() + timedelta(days=10)).isoformat()
        gcse = cl.spec_grade({'spec': {'board': 'AQA', 'subject': 'Maths', 'tier': 'GCSE 9-1', 'date': tomorrow}}, MASTERY)
        self.assertEqual(gcse['predicted_pct'], 75)
        self.assertEqual(gcse['predicted_band'], 'Grade 7')
        self.assertEqual(gcse['gap_to_next'], 5)
        self.assertEqual(gcse['days_left'] in (9, 10, 11), True)
        self.assertGreaterEqual(len(gcse['bands']), 9)
        self.assertEqual(gcse['bands'][0]['grade'], '9')
        self.assertTrue(gcse['topic_breakdown'])
        first = gcse['topic_breakdown'][0]
        self.assertEqual(first['topic'], 'Maths')
        self.assertEqual(first['status'], 'solid')
        a_u = cl.spec_grade({'spec': {'board': 'Edexcel', 'subject': 'Maths', 'tier': 'GCSE A*-U'}}, MASTERY)
        self.assertEqual(a_u['predicted_band'], 'B')
        self.assertIn('A*', [b['grade'] for b in a_u['bands']])
        alevel = cl.spec_grade({'spec': {'board': 'AQA', 'subject': 'Maths', 'tier': 'A-level'}}, MASTERY)
        self.assertEqual(alevel['predicted_band'], 'B')
        self.assertIn('U', [b['grade'] for b in alevel['bands']])
        cbse = cl.spec_grade({'spec': {'board': 'CBSE', 'subject': 'Science', 'tier': 'Class 10'}}, MASTERY)
        self.assertEqual(float(cbse['predicted_pct']), 58.3)
        self.assertTrue(cbse['predicted_band'].startswith('C1'))
        generic = cl.spec_grade({'spec': {'board': 'Other', 'subject': 'Art'}}, {})
        self.assertEqual(generic['predicted_pct'], 50)
        self.assertEqual(generic['predicted_band'], '40-59%')
        direct = cl.spec_grade({'board': 'CBSE', 'subject': 'Maths', 'tier': 'Class 10', 'date': ''}, MASTERY)
        self.assertTrue(direct['predicted_band'].startswith('B'))
        self.assertEqual(cl.spec_grade(None)['predicted_pct'], 50)

    def test_spine_data(self):
        prefs = cl.normalize_prefs({
            'proofs': [{'topic': 'Maths', 'title': 'Fractions proof', 'quote': 'I taught fractions'}],
            'misconceptions': [{'wrong': 'bigger falls faster', 'right': 'mass does not matter', 'count': 2}],
            'phrases': ['a catalyst is a matchmaker'],
        })
        state = {'three_things': [{'text': 'x', 'done': False}]}
        spine = cl.spine_data(state, prefs, PATH, MASTERY)
        self.assertEqual(set(spine.keys()), {'nodes', 'edges', 'stats', 'proofs', 'misconceptions'})
        for node in spine['nodes']:
            self.assertEqual(set(node.keys()), {'id', 'label', 'status', 'mastered', 'score', 'topic', 'kind', 'detail'})
        kinds = {n['kind'] for n in spine['nodes']}
        self.assertIn('proof', kinds)
        self.assertIn('misconception', kinds)
        self.assertIn('phrase', kinds)
        self.assertIn('topic', kinds)
        path_nodes = [n for n in spine['nodes'] if n['id'].startswith('path:')]
        self.assertEqual(len(path_nodes), 3)
        self.assertEqual(spine['edges'], [{'from': 'path:overview', 'to': 'path:light'},
                                          {'from': 'path:light', 'to': 'path:calvin'}])
        self.assertTrue(path_nodes[0]['mastered'])
        self.assertEqual(path_nodes[0]['status'], 'solid')
        self.assertEqual(path_nodes[1]['status'], 'shaky')
        self.assertEqual(path_nodes[2]['status'], 'new')
        self.assertEqual(spine['stats']['total'], 5)
        self.assertEqual(spine['stats']['mastered'], 1)
        self.assertGreaterEqual(spine['stats']['shaky'], 2)
        self.assertEqual(spine['stats']['proofs'], 1)
        self.assertEqual(spine['stats']['misconceptions'], 1)
        empty = cl.spine_data({}, {}, None, None)
        self.assertEqual(empty['nodes'], [])
        self.assertEqual(empty['stats']['total'], 0)

    def test_state_public_fields(self):
        prefs = cl.normalize_prefs({
            'spec': {'board': 'CBSE', 'subject': 'Science', 'tier': 'Class 10', 'date': '2027-03-01'},
            'straight_talk': True,
            'tricky_words': ['photosynthesis'],
            'courses': [{'id': 'c1', 'title': 'Bio course', 'topic': 'Bio',
                         'lessons': [{'id': 'l1', 'title': 'Cells', 'prompt': 'Teach cells', 'done': False}],
                         'current': 'l1'}],
            'classes': [{'id': 'cls1', 'name': '10A'}],
            'monday': {'enabled': True, 'weekday': 1, 'hour': 18},
        })
        state = cl.empty_state()
        state['mode'] = 'coach'
        state['lessons'] = {'99': {'objective': 'Why ice floats', 'hints': ['hi']}}
        state['margins'] = [{'id': 'm1', 'quote': 'q', 'note': 'n'}]
        state['watch'] = [{'topic': 'Space', 'brief': 'Brief'}]
        state['monday'] = {'last_call_at': '2026-12-26T10:00:00+00:00', 'bundle': {'questions': []}}
        state['context_used'] = [{'kind': 'mode', 'label': 'Mode: Coach', 'detail': 'd'}]
        pub = cl.state_public(state, prefs, 'sess_1234', PATH, MASTERY)
        required = {'mode', 'three_things', 'parked', 'energy', 'exit_ticket', 'block', 'rough_patch',
                    'recall', 'lessons', 'spine', 'spec', 'prefs', 'model', 'proofs', 'misconceptions',
                    'phrases', 'course', 'classes', 'watch', 'monday', 'margins', 'tricky_words',
                    'suggestions', 'next_steps', 'active_style', 'context_used', 'source', 'learning_path'}
        self.assertTrue(required.issubset(set(pub.keys())))
        self.assertEqual(pub['mode'], 'coach')
        self.assertEqual(pub['lessons']['99']['objective'], 'Why ice floats')
        self.assertEqual(pub['spec']['board'], 'CBSE')
        self.assertEqual(pub['spine']['stats']['total'], 5)
        self.assertEqual(pub['course']['id'], 'c1')
        self.assertEqual(pub['classes'][0]['name'], '10A')
        self.assertEqual(pub['watch'][0]['topic'], 'Space')
        self.assertTrue(pub['monday']['enabled'])
        self.assertEqual(pub['monday']['hour'], 18)
        self.assertEqual(pub['monday']['last_call_at'], '2026-12-26T10:00:00+00:00')
        self.assertEqual(pub['margins'][0]['id'], 'm1')
        self.assertEqual(pub['tricky_words'], ['photosynthesis'])
        self.assertTrue(pub['prefs']['straight_talk'])
        self.assertNotIn('proofs', pub['prefs'])
        self.assertNotIn('courses', pub['prefs'])
        self.assertEqual(pub['source'], 'chat')
        self.assertEqual(pub['learning_path']['topic'], 'Photosynthesis')
        pub_no_path = cl.state_public(state, prefs, 'sess_1234', None, MASTERY)
        self.assertNotIn('learning_path', pub_no_path)

    def test_tutor_protocol_plan(self):
        plan = cl.tutor_protocol_plan('Why does ice float?', 'lesson', 'Density')
        self.assertEqual(set(plan.keys()), {'contract_version', 'question', 'objective', 'lesson_steps',
                                            'check', 'teach_back', 'hint_rungs'})
        self.assertEqual(plan['contract_version'], 1)
        self.assertEqual(plan['question'], 'Why does ice float?')
        self.assertIn('Density', plan['objective'])
        self.assertEqual(len(plan['lesson_steps']), 5)
        self.assertEqual(len(plan['hint_rungs']), 4)
        self.assertIn('Main idea', plan['teach_back']['key_points'])
        self.assertEqual(plan, cl.tutor_protocol_plan('Why does ice float?', 'lesson', 'Density'))
        coach = cl.tutor_protocol_plan('Solve 2x + 3 = 9', 'coach', '')
        self.assertIn('hint rung', ' '.join(coach['lesson_steps']).lower())
        bad_mode = cl.tutor_protocol_plan('Question', 'unknown', '')
        self.assertEqual(bad_mode['contract_version'], 1)
        self.assertTrue(bad_mode['hint_rungs'][0].startswith('Rung 1'))

    def test_monday_bundle_and_postcards_margins(self):
        reviews = {'items': [
            {'item_id': 5, 'prompt': 'What is ATP?', 'kind': 'quiz', 'answer_text': 'SECRET ANSWER', 'answer': 2,
             'options': ['SECRET ANSWER', 'x']},
            {'item_id': 6, 'prompt': 'What is NADPH?', 'kind': 'flashcard', 'answer_text': 'SECRET TWO'},
        ]}
        bundle = cl.monday_bundle(PATH, reviews, {})
        self.assertEqual(set(bundle.keys()), {'questions', 'teach_back', 'preview'})
        self.assertEqual(len(bundle['questions']), 3)
        self.assertEqual(bundle['questions'][0]['item_id'], 5)
        self.assertEqual(bundle['questions'][0]['kind'], 'quiz')
        self.assertNotIn('SECRET', json.dumps(bundle))
        for q in bundle['questions']:
            self.assertNotIn('answer', q)
        self.assertIsInstance(bundle['teach_back'], str)
        self.assertIsInstance(bundle['preview'], str)
        empty_bundle = cl.monday_bundle(None, [], {})
        self.assertEqual(len(empty_bundle['questions']), 3)

        payload = cl.postcard_payload('Ice floats because it is less dense.', 'teachback')
        self.assertEqual(payload['v'], 'zlpostcard1')
        self.assertEqual(payload['text'], 'Ice floats because it is less dense.')
        self.assertTrue(payload['at'])
        token = cl.postcard_encode(payload)
        self.assertTrue(all(c.isalnum() or c in '-_' for c in token))
        decoded = cl.postcard_decode(token)
        self.assertEqual(decoded['text'], payload['text'])
        self.assertEqual(decoded['at'], payload['at'])
        self.assertEqual(cl.postcard_decode('#zl-postcard=' + token)['text'], payload['text'])
        self.assertIsNone(cl.postcard_decode('not-valid-token'))
        self.assertIsNone(cl.postcard_decode(''))
        self.assertEqual(cl.postcard_encode('hello', 'teachback'), cl.encode_postcard('hello', 'teachback'))
        self.assertEqual(cl.postcard_link(payload), '#zl-postcard=' + token)

        state = {'margins': []}
        item = cl.margin_add(state, 'Important quote', 'Remember this')
        self.assertEqual(len(cl.margin_list(state)), 1)
        dup = cl.margin_add(state, 'Important quote', 'Remember this')
        self.assertEqual(dup['id'], item['id'])
        self.assertEqual(len(cl.margin_list(state)), 1)
        self.assertTrue(cl.margin_delete(state, item['id']))
        self.assertFalse(cl.margin_delete(state, item['id']))
        self.assertEqual(cl.margin_list(state), [])


class TurnTests(unittest.TestCase):
    def test_detect_rough_patch(self):
        positives = [
            "I'm dumb", 'i am stupid', "I can't do this", 'this is impossible', 'I give up',
            'i quit', 'I suck at this', 'I will never get this', 'I hate this',
            'i am hopeless', "I'm useless", 'i cannot understand this', 'i don\u2019t get anything',
        ]
        for text in positives:
            with self.subTest(text=text):
                self.assertTrue(cl.detect_rough_patch(text))
        for text in ('', 'I love this lesson', 'this is hard but I will try one step', 'We are done'):
            self.assertFalse(cl.detect_rough_patch(text))
        self.assertFalse(cl.detect_rough_patch(None))

    def test_build_turn_context_covers_all_behaviors(self):
        prefs = cl.normalize_prefs({
            'straight_talk': True, 'focus_lane': True, 'kids_mode': True, 'call_mode': True,
            'whisper_mode': True, 'thread_torch': True, 'fair_check': True, 'switch_path': True,
            'think_aloud': True, 'code_switch_lang': 'Hindi', 'two_lane_lang': 'Hindi',
            'spec': {'board': 'CBSE', 'subject': 'Science', 'tier': 'Class 10', 'date': '2027-03-01'},
            'autopilot': {'style': 'visual', 'stats': {}},
            'phrases': ['a catalyst is a matchmaker'],
            'misconceptions': [{'wrong': 'heavier falls faster', 'right': 'mass does not matter', 'count': 3}],
        })
        state = {
            'mode': 'coach',
            'three_things': [{'text': 'I can explain ice floats', 'done': False}],
            'energy': 'fumes',
            'parked': [{'id': 'p1', 'question': 'Why is the sky blue?'}],
            'recall': {'question': 'Why does ice float?', 'answer': 'less dense', 'accept': ['density']},
            'rough_patch': {'active': True, 'text': 'I am dumb'},
            'hints': {'42': {'level': 2, 'solved_with': None}},
            'lessons': {'42': {'objective': 'Why ice floats', 'hints': ['r1'], 'visual': {'kind': 'scrub'}}},
            'teachbacks': [{'kind': 'teachback', 'score': 78, 'gap': 'open lattice'}],
        }
        ctx, rows = cl.build_turn_context(
            state, prefs, profile={'name': 'Ana'},
            memories=[{'text': 'Plays cricket'}],
            user_text="I'm lost. Quiz me. Still fuzzy? Give me a hint, one block, real world example.",
            path=PATH, review_items=[{'prompt': 'What is ATP?', 'kind': 'quiz'}], subject='Biology')
        self.assertLessEqual(len(ctx), 4000)
        self.assertTrue(ctx.startswith('[Learning chat'))
        for needle in ('Ana', 'Plays cricket', 'Mode: Coach me', 'Learner solves, you hint',
                       'Subject focus: Biology', 'I can explain ice floats', 'tiny chunks',
                       'Why is the sky blue?', 'Why does ice float?', 'heavier falls faster',
                       'Autopilot style: visual', 'Exam radar: CBSE',
                       'Straight Talk', 'Focus Lane', 'Kids Garden',
                       'Call Mode', 'Whisper Class', 'Thread Torch', 'Fair Check', 'Switch Path',
                       'Think-aloud', 'Rough patch', 'rung 2 of 4', 'Why ice floats', 'scrub',
                       'a catalyst is a matchmaker', 'What is ATP?', 'Still fuzzy', 'I am lost',
                       'Quiz request', 'Hint request', 'One Block', 'Example request'):
            self.assertIn(needle, ctx)
        for banned in ('Code-switch', 'Two-lane', 'Hindi'):
            self.assertNotIn(banned, ctx)
        kinds = {r['kind'] for r in rows}
        for kind in ('profile', 'memory', 'mode', 'subject', 'three_things', 'energy', 'parked',
                     'recall', 'misconception', 'autopilot', 'spec', 'accessibility',
                     'rough_patch', 'hint_level', 'lesson', 'phrase', 'review', 'request'):
            self.assertIn(kind, kinds)
        self.assertNotIn('language', kinds)
        for row in rows:
            self.assertEqual(set(row.keys()), {'kind', 'label', 'detail'})
        self.assertLessEqual(len(rows), 30)

    def test_build_turn_context_modes_and_minimal(self):
        for mode in cl.MODES:
            with self.subTest(mode=mode):
                ctx, rows = cl.build_turn_context({'mode': mode}, {})
                self.assertIn('Mode: ' + cl.MODE_LABELS[mode], ctx)
                self.assertIn('mode', {r['kind'] for r in rows})
        ctx, rows = cl.build_turn_context({}, {})
        self.assertIn('[Learning chat', ctx)
        self.assertLess(len(ctx), 500)
        self.assertGreaterEqual(len(rows), 1)
        self.assertIn('mode', {r['kind'] for r in rows})
        # Inputs are not mutated by context build.
        state = {'mode': 'coach', 'three_things': [{'text': 'a b c', 'done': False}]}
        before = copy.deepcopy(state)
        cl.build_turn_context(state, {'straight_talk': True}, user_text="I give up")
        self.assertEqual(state, before)

    def test_apply_turn(self):
        prefs = cl.normalize_prefs({
            'phrases': ['existing phrase', 'existing phrase'],
            'misconceptions': [{'wrong': 'Ice is heavier', 'right': 'old', 'count': 1}],
        })
        state = cl.empty_state()
        state['mode'] = 'coach'
        state['three_things'] = [
            {'text': 'I can explain why ice floats in my own words.', 'done': False},
            {'text': 'I can solve a density sum.', 'done': False},
        ]
        state_before = copy.deepcopy(state)
        prefs_before = copy.deepcopy(prefs)
        lesson = {
            'objective': 'Explain why ice floats',
            'phrase': 'ice is a light cage',
            'misconception': {'wrong': 'Ice is heavier', 'right': 'Ice is less dense', 'probe': 'Compare mass.'},
            'remember': {'question': 'Why does ice float?', 'answer': 'it is less dense', 'accept': ['less dense']},
            'teach_back': {'prompt': 'Teach it back', 'key_points': ['open lattice']},
        }
        ns, np, result = cl.apply_turn(
            state, prefs, lesson=lesson, user_text='I give up, this is impossible', reply='Let us breathe.',
            message_id='77', turn_index=4, path=PATH, quiz={'question': 'Why ice floats?', 'answer': 1})
        self.assertEqual(state, state_before)
        self.assertEqual(prefs, prefs_before)
        self.assertEqual(result['lesson']['objective'], 'Explain why ice floats')
        self.assertEqual(ns['lessons']['77']['objective'], 'Explain why ice floats')
        self.assertTrue(ns['three_things'][0]['done'])
        self.assertFalse(ns['three_things'][1]['done'])
        self.assertIn('ice is a light cage', np['phrases'])
        self.assertTrue(np['misconceptions'][0]['count'] == 2)
        self.assertEqual(result['recurring_misconception'], 'Ice is heavier')
        self.assertTrue(result['rough_patch']['active'])
        self.assertEqual(ns['rough_patch']['text'], 'I give up, this is impossible')
        self.assertEqual(ns['recall']['question'], 'Why does ice float?')
        self.assertEqual(ns['recall']['accept'], ['less dense'])
        self.assertEqual(ns['active_style'], 'step-by-step')
        self.assertEqual(ns['lessons']['77']['misconception']['probe'], 'Compare mass.')
        self.assertTrue(ns['context_used'])
        self.assertEqual(result['context_used'], ns['context_used'])
        self.assertEqual(ns['context_by_message']['77'], ns['context_used'])
        self.assertTrue(any(r['kind'] == 'rough_patch' for r in ns['context_used']))
        self.assertEqual(ns['quiz_log'][0]['question'], 'Why ice floats?')

        # Recall cleared when a later user turn answers it correctly.
        ns2, np2, result2 = cl.apply_turn(ns, np, lesson=None, user_text='ice is less dense', reply='Yes', message_id='78', turn_index=5, path=PATH)
        self.assertIsNone(ns2['recall'])
        self.assertTrue(any(h.get('result') == 'correct' for h in ns2['recall_history']))
        self.assertIn('77', ns2['lessons'])
        self.assertNotIn('78', ns2['lessons'])
        # Phrase dedupe on repeated lesson phrase.
        ns3, np3, _ = cl.apply_turn(ns2, np2, lesson=lesson, user_text='ok', reply='ok', message_id=None, turn_index=3)
        self.assertEqual(np3['phrases'].count('ice is a light cage'), 1)
        self.assertIn('turn:3', ns3['lessons'])
        # Invalid lesson ignored.
        ns4, np4, result4 = cl.apply_turn(state, prefs, lesson={'unknown': 'x'}, user_text='hi', reply='hi', message_id='1')
        self.assertIsNone(result4['lesson'])
        self.assertNotIn('1', ns4['lessons'])
        self.assertIsNone(result4['rough_patch'])


class MemoryStructureTests(unittest.TestCase):
    def test_lookback_data(self):
        msgs = [
            {'role': 'user', 'content': 'ice floats because it is less dense and light'},
            {'role': 'assistant', 'content': 'Great start.'},
            {'role': 'user', 'content': 'ice floats because the open lattice makes it less dense thanks to hydrogen bonds'},
        ]
        with mock.patch.object(history_db, 'get_prior_messages', return_value=msgs):
            res = cl.lookback_data('sess_1234', {}, {})
        self.assertEqual(set(res.keys()), {'before', 'after', 'changed', 'message'})
        self.assertIn('less dense', res['before']['text'])
        self.assertIn('hydrogen bonds', res['after']['text'])
        self.assertTrue(res['changed'])
        self.assertTrue(any(x.startswith('New ideas') for x in res['changed']))
        self.assertIn('changed from', res['message'])
        with mock.patch.object(history_db, 'get_prior_messages', return_value=msgs):
            topic_res = cl.lookback_data('sess_1234', {}, {}, topic='hydrogen')
        self.assertEqual(topic_res['before']['text'], topic_res['after']['text'])
        self.assertIn('first saved explanation', topic_res['message'])
        with mock.patch.object(history_db, 'get_prior_messages', return_value=[]):
            phrase_res = cl.lookback_data('sess_1234', {}, {'phrases': ['first words', 'later much better words']})
        self.assertEqual(phrase_res['before']['text'], 'first words')
        self.assertEqual(phrase_res['after']['text'], 'later much better words')
        with mock.patch.object(history_db, 'get_prior_messages', side_effect=RuntimeError('db down')):
            empty = cl.lookback_data('sess_1234', {}, {})
        self.assertEqual(empty['before']['text'], '')
        self.assertIn('No saved explanation', empty['message'])

    def test_course_forge(self):
        saved = []
        with mock.patch.object(cl, 'save_prefs', side_effect=lambda u: saved.append(u) or cl.normalize_prefs(None)):
            prefs = {'courses': []}
            course = cl.course_forge(PATH, prefs)
        self.assertEqual(course['id'], 'course-photosynthesis')
        self.assertEqual(course['topic'], 'Photosynthesis')
        self.assertEqual(len(course['lessons']), 3)
        self.assertEqual([l['index'] for l in course['lessons']], [0, 1, 2])
        self.assertEqual([l['done'] for l in course['lessons']], [True, False, False])
        self.assertEqual(course['current'], 'light')
        self.assertEqual(prefs['courses'][0]['id'], course['id'])
        self.assertEqual(len(saved), 1)
        updated = saved[0]({'courses': [{'id': 'other'}]})
        self.assertEqual([c['id'] for c in updated['courses']], ['other', course['id']])
        with mock.patch.object(cl, 'save_prefs', return_value={}):
            generic = cl.course_forge(None, {}, 'Fractions')
            self.assertEqual(len(generic['lessons']), 5)
            self.assertEqual(generic['lessons'][0]['title'], 'Overview')
            self.assertIn('Fractions', generic['lessons'][1]['prompt'])
            many_prefs = {}
            for i in range(25):
                cl.course_forge(None, many_prefs, 'Topic %d' % i)
        self.assertEqual(len(many_prefs['courses']), 20)
        self.assertEqual(many_prefs['courses'][-1]['topic'], 'Topic 24')

    def test_class_helpers(self):
        saved = []
        with mock.patch.object(cl, 'save_prefs', side_effect=lambda u: saved.append(u) or cl.normalize_prefs(None)):
            prefs = {'classes': []}
            cls = cl.class_create(prefs, 'Class 10A')
            dup = cl.class_create(prefs, 'class 10a')
            self.assertEqual(cls['id'], dup['id'])
            self.assertEqual(len(prefs['classes']), 1)
            assignment = cl.class_assign(prefs, cls['id'], 'Fractions', 'Teach fractions.', due='2027-01-10')
            self.assertEqual(assignment['title'], 'Fractions')
            self.assertEqual(assignment['due'], '2027-01-10')
            self.assertEqual(assignment['prompt'], 'Teach fractions.')
            updated_asg = cl.class_assign(prefs, cls['id'], 'Fractions', 'Teach equivalent fractions.')
            self.assertEqual(updated_asg['id'], assignment['id'])
            self.assertEqual(len(prefs['classes'][0]['assignments']), 1)
            rec = cl.class_record(prefs, cls['id'], 'Meera', 72, 'denominators, units')
            self.assertEqual(rec['mastery_pct'], 72)
            self.assertEqual(rec['weak'], ['denominators', 'units'])
            rec2 = cl.class_record(prefs, cls['id'], 'Ravi', 45, ['denominators'])
            self.assertEqual(rec2['student'], 'Ravi')
            rec_upd = cl.class_record(prefs, cls['id'], 'Meera', 80, 'units')
            self.assertEqual(rec_upd['mastery_pct'], 80)
            results = cl.class_results(prefs, cls['id'])
            self.assertEqual(results['count'], 2)
            self.assertEqual(results['average_mastery'], 62.5)
            self.assertEqual(results['students'][1]['predicted_band'], '40-59%')
            self.assertEqual(results['common_misconceptions'][0]['weak'], 'denominators')
            self.assertTrue(results['reteach'])
            digest = cl.class_digest(prefs, cls['id'])
            self.assertIn('Class 10A update', digest)
            self.assertIn('2 students recorded', digest)
            self.assertIn('denominators', digest)
            self.assertIn('never includes chat transcripts', digest)
            self.assertTrue(all(ord(c) < 128 for c in digest))
            self.assertTrue(cl.class_delete(prefs, cls['id']))
            self.assertEqual(prefs['classes'], [])
            with self.assertRaises(ValueError):
                cl.class_results(prefs, 'missing')
            with self.assertRaises(ValueError):
                cl.class_create({}, '')
            with self.assertRaises(ValueError):
                cl.class_record(prefs, 'missing', 'X', 50, '')
            cap_prefs = {'classes': []}
            for i in range(11):
                cl.class_create(cap_prefs, 'Class %d' % i)
            self.assertEqual(len(cap_prefs['classes']), 10)
            self.assertEqual(cap_prefs['classes'][0]['name'], 'Class 1')
            self.assertEqual(cap_prefs['classes'][-1]['name'], 'Class 10')


class CoachMergeRegressionTests(unittest.TestCase):
    def test_fill_teachback_result_with_many_parsed_rows_and_local_misses(self):
        local = {
            'kind': 'feynman', 'score': 25, 'verdict': 'needs another pass',
            'rows': [{'label': 'tilt', 'ok': True, 'note': ''}, {'label': 'fixed direction', 'ok': True, 'note': ''}],
            'covered': ['tilt', 'fixed direction'],
            'missed': ['example', 'longer days', 'distance myth'],
            'gap': 'No example.', 'question': '', 'model': '', 'strengths': [], 'next': '',
            'fallback': True,
        }
        parsed = {
            'kind': 'feynman', 'score': 68, 'verdict': 'Mostly right but incomplete.',
            'rows': [
                {'label': 'Accurate', 'ok': True, 'note': 'Core claims are right.'},
                {'label': 'Simple', 'ok': True, 'note': 'Clear chain.'},
                {'label': 'Example', 'ok': False, 'note': 'No concrete example.'},
                {'label': 'Jargon-free', 'ok': False, 'note': 'Hemisphere needs a gloss.'},
                {'label': 'extra one', 'ok': True, 'note': 'detail'},
                {'label': 'extra two', 'ok': True, 'note': 'detail'},
            ],
            'covered': ['tilt'], 'missed': ['example'],
            'gap': 'No concrete example.', 'next': 'Retry with a June example.',
        }
        merged = cl.fill_teachback_result('feynman', local, parsed, {'text': 'Earth is tilted.'})
        self.assertIsInstance(merged, dict)
        self.assertFalse(merged.get('fallback'))
        self.assertEqual(merged.get('score'), 68)
        self.assertEqual(merged.get('verdict'), 'Mostly right but incomplete.')
        self.assertLessEqual(len(merged.get('rows') or []), 8)
        self.assertTrue(any(r.get('label') == 'Example' and r.get('ok') is False for r in merged.get('rows') or []))
        # Unparseable output keeps deterministic fallback flagging.
        merged_fallback = cl.fill_teachback_result('feynman', local, {}, {'text': 'x'})
        self.assertTrue(merged_fallback.get('fallback'))


if __name__ == '__main__':
    unittest.main()
