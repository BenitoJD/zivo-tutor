#!/usr/bin/env python3
"""Unit tests for learning_blocks.py.  Run: python -m unittest -v test_learning_blocks"""

import json
import random
import unittest

from learning_blocks import (
    DIAGRAM_CLOSE,
    DIAGRAM_OPEN,
    FALLBACK_FOLLOWUPS,
    FOLLOWUP_CLOSE,
    FOLLOWUP_OPEN,
    MAX_FOLLOWUPS,
    MAX_STUDY_BLOCKS,
    QUIZ_CLOSE,
    QUIZ_OPEN,
    STUDY_CLOSE,
    STUDY_OPEN,
    STUDY_TYPES,
    block_instructions,
    ensure_followups,
    evaluate_code_review,
    fallback_followups,
    history_content,
    normalize_followups,
    normalize_quiz,
    normalize_study_block,
    normalize_study_payload,
    shuffle_quiz_options,
    split_sql_refs,
    parse_blocks,
    parse_blocks_with_issues,
    validate_diagram,
)

FENCE = chr(96) * 3

GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" role="img" '
    'aria-label="Water cycle">'
    '<title>Water cycle</title>'
    '<rect x="10" y="10" width="620" height="340" rx="16" fill="#eef5ff"/>'
    '<circle cx="160" cy="100" r="40" fill="#ffd166"/>'
    '<text x="160" y="105" text-anchor="middle" font-size="18" fill="#222">Sun</text>'
    '<path d="M200 200 C300 120 400 120 500 200" fill="none" stroke="#2c6fbb" stroke-width="4"/>'
    '</svg>'
)

GOOD_QUIZ = {
    'question': 'Which statement is correct?',
    'options': ['Option A', 'Option B', 'Option C (correct)', 'Option D'],
    'answer': 2,
    'explanation': 'Option C is right because X; Option B is the tempting misconception because Y.',
}



CODEREVIEW = {
    'type': 'codereview',
    'title': 'Find the off-by-one bug',
    'language': 'Python',
    'prompt': 'This function should return the last item in the list. It crashes on every call. Find the buggy line.',
    'code': 'def last_item(items):\n    return items[len(items)]',
    'line': 2,
    'explanation': 'A list of length n has valid indexes 0 through n-1, so items[len(items)] reads one slot past the end.',
    'hint': 'Which indexes exist for a list of length n?',
    'fix': 'return items[len(items) - 1]',
}

def quiz_body(**overrides):
    data = dict(GOOD_QUIZ)
    data.update(overrides)
    return json.dumps(data)


def quiz_block(**overrides):
    return QUIZ_OPEN + '\n' + quiz_body(**overrides) + '\n' + QUIZ_CLOSE


def diagram_block(svg=GOOD_SVG):
    return DIAGRAM_OPEN + '\n' + svg + '\n' + DIAGRAM_CLOSE


def assert_no_block_markup(test, text):
    test.assertNotIn('[[', text)
    test.assertNotIn(']]', text)
    test.assertNotIn('"question"', text)
    test.assertNotIn('"options"', text)
    test.assertNotIn('<svg', text)


class PlainTextTests(unittest.TestCase):
    def test_plain_text_is_untouched(self):
        raw = 'Gravity pulls masses together.\n\nDoes that make sense?'
        self.assertEqual(parse_blocks(raw), {'text': raw, 'quiz': None, 'diagram': None, 'blocks': []})

    def test_empty_and_non_string_inputs_are_safe(self):
        self.assertEqual(parse_blocks(''), {'text': '', 'quiz': None, 'diagram': None, 'blocks': []})
        self.assertEqual(parse_blocks('   \n  '), {'text': '', 'quiz': None, 'diagram': None, 'blocks': []})
        for value in (None, 123, ['x']):
            out, issues = parse_blocks_with_issues(value)
            self.assertEqual(out['text'], '')
            self.assertIsNone(out['quiz'])
            self.assertIsNone(out['diagram'])
            self.assertTrue(issues)

    def test_crlf_is_normalized(self):
        out = parse_blocks('Line one.\r\n\r\nLine two.\r\n')
        self.assertEqual(out['text'], 'Line one.\n\nLine two.')

    def test_markdown_like_text_without_markers_passes_through(self):
        raw = 'Use 1 < 2 and a { brace } carefully.'
        self.assertEqual(parse_blocks(raw)['text'], raw)

    def test_parse_blocks_is_idempotent_on_clean_text(self):
        raw = 'Intro.\n\n' + quiz_block() + '\n\n' + diagram_block() + '\n\nOutro.'
        once = parse_blocks(raw)
        twice = parse_blocks(once['text'])
        self.assertEqual(twice, {'text': once['text'], 'quiz': None, 'diagram': None, 'blocks': []})


class QuizTests(unittest.TestCase):
    def test_valid_quiz_with_integer_answer(self):
        raw = 'Let us check that.\n\n' + quiz_block()
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Let us check that.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertIsNone(out['diagram'])

    def test_answer_letter_and_digit_string_forms_normalize_to_zero_based_int(self):
        forms = {'A': 0, 'b': 1, 'C.': 2, '(D)': 3, '2': 2, ' 3 ': 3}
        for answer, expected in forms.items():
            with self.subTest(answer=answer):
                out = parse_blocks('Spoken.\n\n' + quiz_block(answer=answer))
                self.assertIsNotNone(out['quiz'])
                self.assertEqual(out['quiz']['answer'], expected)

    def test_quiz_fields_are_stripped_and_extra_keys_ignored(self):
        data = dict(GOOD_QUIZ)
        data['question'] = '  Which statement is correct?  '
        data['options'] = ['  Option A ', 'Option B', 'Option C (correct)', 'Option D  ']
        data['explanation'] = '  Because.  '
        data['extra'] = 'ignored'
        out = parse_blocks('Spoken.\n' + QUIZ_OPEN + '\n' + json.dumps(data) + '\n' + QUIZ_CLOSE)
        self.assertEqual(out['quiz']['question'], 'Which statement is correct?')
        self.assertEqual(out['quiz']['options'], ['Option A', 'Option B', 'Option C (correct)', 'Option D'])
        self.assertEqual(out['quiz']['explanation'], 'Because.')
        self.assertEqual(set(out['quiz']), {'question', 'options', 'answer', 'explanation'})

    def test_malformed_json_is_dropped_and_never_spoken(self):
        raw = 'Real explanation.\n\n[[QUIZ]]\n{"question": "Whoops",}\n[[/QUIZ]]'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Real explanation.')
        self.assertIsNone(out['quiz'])
        assert_no_block_markup(self, out['text'])
        self.assertTrue(any('invalid JSON' in i for i in issues), issues)

    def test_bad_quiz_fields_are_rejected(self):
        bad_cases = {
            'answer 4': {'answer': 4},
            'answer -1': {'answer': -1},
            'answer True': {'answer': True},
            'answer float': {'answer': 2.0},
            'answer E': {'answer': 'E'},
            'answer empty': {'answer': ''},
            'answer missing': {'answer': None},
            'three options': {'options': ['a', 'b', 'c']},
            'five options': {'options': ['a', 'b', 'c', 'd', 'e']},
            'empty option': {'options': ['a', '', 'c', 'd']},
            'non-string option': {'options': ['a', 2, 'c', 'd']},
            'options not list': {'options': 'abcd'},
            'empty question': {'question': '   '},
            'empty explanation': {'explanation': ' '},
            'non-string explanation': {'explanation': 3},
        }
        for name, override in bad_cases.items():
            with self.subTest(name=name):
                data = dict(GOOD_QUIZ)
                data.update(override)
                if name == 'answer missing':
                    data.pop('answer')
                raw = 'Spoken.\n\n[[QUIZ]]\n' + json.dumps(data) + '\n[[/QUIZ]]\n\nAfter.'
                out = parse_blocks(raw)
                self.assertIsNone(out['quiz'], name)
                self.assertEqual(out['text'], 'Spoken.\n\nAfter.')
                assert_no_block_markup(self, out['text'])

    def test_missing_question_and_missing_options_are_rejected(self):
        for field in ('question', 'options', 'explanation'):
            with self.subTest(field=field):
                data = dict(GOOD_QUIZ)
                data.pop(field)
                out = parse_blocks('Spoken.\n\n[[QUIZ]]\n' + json.dumps(data) + '\n[[/QUIZ]]')
                self.assertIsNone(out['quiz'])
                self.assertEqual(out['text'], 'Spoken.')

    def test_top_level_json_array_is_rejected(self):
        out = parse_blocks('Spoken.\n\n[[QUIZ]]\n[1, 2, 3, 4]\n[[/QUIZ]]')
        self.assertIsNone(out['quiz'])
        self.assertEqual(out['text'], 'Spoken.')

    def test_only_first_valid_quiz_is_kept(self):
        raw = ('Hi.\n\n' + quiz_block(question='First?') + '\n\n'
               + quiz_block(question='Second?'))
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Hi.')
        self.assertEqual(out['quiz']['question'], 'First?')
        self.assertTrue(any('extra quiz' in i for i in issues), issues)

    def test_invalid_first_quiz_does_not_block_second_valid_one(self):
        raw = ('Hi.\n[[QUIZ]]\n{not valid json\n[[/QUIZ]]\n'
               + quiz_block(question='Second?') + '\n[[/QUIZ]]')
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['quiz']['question'], 'Second?')
        self.assertEqual(out['text'], 'Hi.')
        self.assertTrue(any('invalid JSON' in i for i in issues), issues)

    def test_quiz_block_only_reply_has_empty_text(self):
        out = parse_blocks(quiz_block())
        self.assertEqual(out['text'], '')
        self.assertEqual(out['quiz'], GOOD_QUIZ)

    def test_text_after_quiz_block_is_preserved_when_quiz_is_valid(self):
        raw = 'Intro.\n\n' + quiz_block() + '\n\nOutro.'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Intro.\n\nOutro.')
        self.assertIsNotNone(out['quiz'])

    def test_quiz_with_code_fenced_json_is_accepted(self):
        raw = ('Text.\n\n[[QUIZ]]\n' + FENCE + 'json\n' + quiz_body() + '\n' + FENCE
               + '\n[[/QUIZ]]')
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Text.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)

    def test_marker_like_text_inside_quiz_string_does_not_break_parsing(self):
        raw = ('Text.\n\n[[QUIZ]]\n'
               + quiz_body(question='Why is [[QUIZ]] not a problem here?')
               + '\n[[/QUIZ]]')
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Text.')
        self.assertIsNotNone(out['quiz'])
        self.assertEqual(out['quiz']['question'], 'Why is [[QUIZ]] not a problem here?')
        assert_no_block_markup(self, out['text'])

    def test_lowercase_and_spaced_markers_are_tolerated(self):
        raw = 'Text.\n\n[[ quiz ]]\n' + quiz_body() + '\n[[ / quiz ]]'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Text.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)

    def test_missing_quiz_closing_marker_recovers_valid_quiz(self):
        raw = 'Spoken.\n[[QUIZ]]\n' + quiz_body() + '\n'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Spoken.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertTrue(any('missing closing marker' in i for i in issues), issues)

    def test_unmatched_quiz_marker_drops_its_tail(self):
        raw = 'Keep this.\n\n[[QUIZ]]\nnot json {"question": "..."'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Keep this.')
        self.assertIsNone(out['quiz'])
        assert_no_block_markup(self, out['text'])

    def test_stray_closing_marker_is_removed(self):
        out, issues = parse_blocks_with_issues('Hello [[/QUIZ]] world.')
        assert_no_block_markup(self, out['text'])
        self.assertIn('Hello', out['text'])
        self.assertIn('world.', out['text'])
        self.assertTrue(any('stray block marker' in i for i in issues), issues)

    def test_normalize_quiz_directly_accepts_letter_answer(self):
        quiz, error = normalize_quiz(dict(GOOD_QUIZ, answer='B'))
        self.assertIsNone(error)
        self.assertEqual(quiz['answer'], 1)
        quiz, error = normalize_quiz([])
        self.assertIsNone(quiz)
        self.assertIsNotNone(error)

    def test_shuffle_quiz_options_remaps_answer_and_preserves_original(self):
        original = dict(GOOD_QUIZ)
        shuffled = shuffle_quiz_options(original, rng=random.Random(7))
        self.assertEqual(original, GOOD_QUIZ)
        self.assertEqual(shuffled['question'], GOOD_QUIZ['question'])
        self.assertEqual(shuffled['explanation'], GOOD_QUIZ['explanation'])
        self.assertEqual(sorted(shuffled['options']), sorted(GOOD_QUIZ['options']))
        self.assertEqual(shuffled['options'][shuffled['answer']], GOOD_QUIZ['options'][GOOD_QUIZ['answer']])
        self.assertEqual(shuffle_quiz_options('not a quiz'), 'not a quiz')
        self.assertEqual(shuffle_quiz_options({'options': ['a', 'b', 'c', 'd'], 'answer': 9}), {'options': ['a', 'b', 'c', 'd'], 'answer': 9})

    def test_shuffle_quiz_options_spreads_correct_answer_across_all_positions(self):
        rng = random.Random(20261224)
        counts = [0, 0, 0, 0]
        for _ in range(400):
            shuffled = shuffle_quiz_options(dict(GOOD_QUIZ), rng=rng)
            counts[shuffled['answer']] += 1
        self.assertEqual([c > 0 for c in counts], [True, True, True, True])
        self.assertTrue(all(c < 150 for c in counts), counts)

    def test_instruction_tells_model_to_vary_answer_position_and_avoid_letters(self):
        low = block_instructions().lower()
        self.assertIn('vary the correct answer position', low)
        self.assertIn('shuffles option order', low)
        self.assertIn('by their content', low)


class DiagramTests(unittest.TestCase):
    def test_valid_diagram_returned_raw_and_markers_stripped(self):
        raw = 'Picture this.\n\n' + diagram_block()
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Picture this.')
        self.assertEqual(out['diagram'], GOOD_SVG)
        self.assertIsNone(out['quiz'])

    def test_internal_fragment_references_are_allowed(self):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'viewBox="0 0 640 360">'
            '<defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient>'
            '<marker id="arrow"><path d="M0 0L10 5L0 10Z"/></marker></defs>'
            '<rect width="100" height="50" fill="url(#g)"/>'
            '<use xlink:href="#arrow" x="20" y="20"/>'
            '<a href="#part"><text x="20" y="40" font-size="18">go</text></a>'
            '</svg>'
        )
        out = parse_blocks(diagram_block(svg))
        self.assertEqual(out['diagram'], svg)

    def _assert_rejected(self, svg, fragment=None):
        raw = 'Spoken text.\n\n' + diagram_block(svg)
        out, issues = parse_blocks_with_issues(raw)
        self.assertIsNone(out['diagram'], svg[:100])
        self.assertEqual(out['text'], 'Spoken text.')
        assert_no_block_markup(self, out['text'])
        self.assertTrue(any('diagram block rejected' in i for i in issues), issues)
        if fragment is not None:
            self.assertTrue(any(fragment in i for i in issues), issues)
        return issues

    def test_unsafe_or_invalid_diagrams_are_rejected(self):
        bad = {
            'script': ('<svg viewBox="0 0 10 10"><script>alert(1)</script></svg>', 'script'),
            'uppercase script': ('<svg viewBox="0 0 10 10"><SCRIPT>alert(1)</SCRIPT></svg>', 'script'),
            'foreignObject': ('<svg viewBox="0 0 10 10"><foreignObject width="10" height="10">'
                              '<div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject></svg>', 'foreignobject'),
            'onclick': ('<svg viewBox="0 0 10 10"><rect onclick="alert(1)" width="5" height="5"/></svg>', 'event handler'),
            'onload': ('<svg viewBox="0 0 10 10" onload="alert(1)"></svg>', 'event handler'),
            'javascript href': ('<svg viewBox="0 0 10 10"><a href="javascript:alert(1)"><text>x</text></a></svg>', 'script URL'),
            'external href': ('<svg viewBox="0 0 10 10"><a href="https://example.com">x</a></svg>', 'only internal #fragment'),
            'external use': ('<svg xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10">'
                             '<use xlink:href="https://example.com/a.svg#x"/></svg>', 'only internal #fragment'),
            'external image': ('<svg viewBox="0 0 10 10"><image href="https://example.com/a.png" width="5" height="5"/></svg>', 'only internal #fragment'),
            'data image': ('<svg viewBox="0 0 10 10"><image href="data:image/png;base64,AAAA" width="5" height="5"/></svg>', 'only internal #fragment'),
            'css url http': ('<svg viewBox="0 0 10 10"><rect width="5" height="5" style="fill:url(https://example.com/x)"/></svg>', 'url()'),
            'fill url http': ('<svg viewBox="0 0 10 10"><rect width="5" height="5" fill="url(http://example.com/x)"/></svg>', 'url()'),
            'style element': ('<svg viewBox="0 0 10 10"><style>@import url(https://example.com/x.css);</style></svg>', 'style'),
            'doctype': ('<!DOCTYPE svg [<!ENTITY x "y">]><svg viewBox="0 0 10 10"></svg>', 'DOCTYPE'),
            'processing instruction': ('<?xml-stylesheet href="https://example.com/x.css"?><svg viewBox="0 0 10 10"></svg>', 'processing'),
            'empty': ('', 'empty'),
            'not svg': ('<div viewBox="0 0 10 10">hi</div>', 'start with <svg'),
            'missing viewBox': ('<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5"/></svg>', 'viewBox'),
            'viewBox three numbers': ('<svg viewBox="0 0 10"></svg>', '4 numbers'),
            'viewBox nonnumeric': ('<svg viewBox="0 0 ten 10"></svg>', 'numeric'),
            'viewBox zero height': ('<svg viewBox="0 0 10 0"></svg>', 'positive'),
            'malformed xml': ('<svg viewBox="0 0 10 10"><rect width="5"></svg>', 'well-formed'),
            'trailing text': ('<svg viewBox="0 0 10 10"></svg> extra', 'end with </svg>'),
            'iframe': ('<svg viewBox="0 0 10 10"><iframe src="https://example.com"></iframe></svg>', 'iframe'),
            'smil animate': ('<svg viewBox="0 0 10 10"><rect width="5" height="5"><animate attributeName="x" to="20"/></rect></svg>', 'animate'),
            'css expression': ('<svg viewBox="0 0 10 10"><rect style="width:expression(alert(1))" width="5" height="5"/></svg>', 'CSS'),
        }
        for name, (svg, fragment) in bad.items():
            with self.subTest(name=name):
                self._assert_rejected(svg, fragment)

    def test_css_escapes_and_srcdoc_are_rejected(self):
        self._assert_rejected(
            '<svg viewBox="0 0 10 10"><rect style="fill: ' + chr(92) + '75rl(https://example.com/x)" width="5" height="5"/></svg>',
            'CSS escapes',
        )
        self._assert_rejected('<svg viewBox="0 0 10 10" srcdoc="x"></svg>', 'srcdoc')

    def test_too_large_svg_is_rejected(self):
        svg = '<svg viewBox="0 0 10 10"><text>' + ('x' * 30001) + '</text></svg>'
        self._assert_rejected(svg, 'too large')

    def test_too_many_elements_are_rejected(self):
        svg = '<svg viewBox="0 0 10 10">' + ('<rect width="1" height="1"/>' * 201) + '</svg>'
        self._assert_rejected(svg, 'too many elements')

    def test_duplicate_diagrams_keep_only_the_first(self):
        svg2 = '<svg viewBox="0 0 640 360"><rect width="10" height="10"/></svg>'
        raw = 'Look.\n\n' + diagram_block() + '\n\n' + diagram_block(svg2)
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Look.')
        self.assertEqual(out['diagram'], GOOD_SVG)
        self.assertTrue(any('extra diagram' in i for i in issues), issues)

    def test_invalid_first_diagram_does_not_block_second_valid_one(self):
        raw = ('Look.\n[[DIAGRAM]]\n<svg viewBox="0 0 10 10"><script>x</script></svg>\n[[/DIAGRAM]]\n'
               + diagram_block() + '\n[[/DIAGRAM]]')
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Look.')
        self.assertEqual(out['diagram'], GOOD_SVG)
        self.assertTrue(any('diagram block rejected' in i for i in issues), issues)

    def test_missing_diagram_closing_marker_recovers_valid_svg(self):
        raw = 'Spoken.\n[[DIAGRAM]]\n' + GOOD_SVG + '\n'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Spoken.')
        self.assertEqual(out['diagram'], GOOD_SVG)
        self.assertTrue(any('missing closing marker' in i for i in issues), issues)

    def test_code_fenced_diagram_is_accepted(self):
        raw = 'Text.\n\n[[DIAGRAM]]\n' + FENCE + 'svg\n' + GOOD_SVG + '\n' + FENCE + '\n[[/DIAGRAM]]'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Text.')
        self.assertEqual(out['diagram'], GOOD_SVG)

    def test_validate_diagram_directly(self):
        svg, error = validate_diagram(GOOD_SVG)
        self.assertEqual(svg, GOOD_SVG)
        self.assertIsNone(error)
        svg, error = validate_diagram('<svg viewBox="0 0 10 10"><script>x</script></svg>')
        self.assertIsNone(svg)
        self.assertIsNotNone(error)


class CombinedBlockTests(unittest.TestCase):
    def test_quiz_and_diagram_together(self):
        raw = ('Here is the idea.\n\n' + quiz_block() + '\n\n' + diagram_block() + '\n\nFinal thought.')
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Here is the idea.\n\nFinal thought.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertEqual(out['diagram'], GOOD_SVG)

    def test_diagram_before_quiz_is_also_accepted(self):
        out = parse_blocks('Intro.\n\n' + diagram_block() + '\n\n' + quiz_block())
        self.assertEqual(out['text'], 'Intro.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertEqual(out['diagram'], GOOD_SVG)

    def test_empty_fences_around_blocks_are_cleaned_up(self):
        raw = ('Text.\n\n' + FENCE + 'json\n' + quiz_block() + '\n' + FENCE + '\n\n'
               + FENCE + 'svg\n' + diagram_block() + '\n' + FENCE)
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Text.')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertEqual(out['diagram'], GOOD_SVG)

    def test_blocks_in_middle_keep_both_sides(self):
        raw = 'Before.\n\n[[QUIZ]]\n' + quiz_body() + '\n[[/QUIZ]]\n\nAfter.'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Before.\n\nAfter.')

    def test_many_markers_never_survive_in_clean_text(self):
        raws = [
            'x\n[[QUIZ]]\n{bad}\n[[/QUIZ]]\ny',
            'x\n[[DIAGRAM]]\n<svg viewBox="0 0 10 10"><script>1</script></svg>\n[[/DIAGRAM]]\ny',
            'x\n[[/QUIZ]]\n[[/DIAGRAM]]\ny',
            'x\n[[QUIZ]]\n{"question":"q"}',
        ]
        for raw in raws:
            with self.subTest(raw=raw[:30]):
                out = parse_blocks(raw)
                assert_no_block_markup(self, out['text'])
                self.assertTrue(out['text'].startswith('x'))


class FollowupBlockTests(unittest.TestCase):
    def _followup_block(self, questions):
        return FOLLOWUP_OPEN + '\n' + json.dumps({'questions': questions}, ensure_ascii=False) + '\n' + FOLLOWUP_CLOSE

    def test_valid_followup_block_is_parsed_and_stripped_from_text(self):
        questions = ['How does chlorophyll absorb light?', 'What limits the rate of photosynthesis?', 'How is photosynthesis linked to respiration?']
        raw = 'Photosynthesis turns light energy into chemical energy.\n\n' + self._followup_block(questions)
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Photosynthesis turns light energy into chemical energy.')
        self.assertEqual(out['followups'], questions)
        self.assertEqual(issues, [])
        assert_no_block_markup(self, out['text'])
        # Clean parsed text stays clean and does not invent followups.
        self.assertEqual(parse_blocks(out['text']), {'text': out['text'], 'quiz': None, 'diagram': None, 'blocks': []})

    def test_followups_are_limited_deduped_cleaned_and_dashed(self):
        em = chr(0x2014)
        en = chr(0x2013)
        raw = 'Long explanation.\n[[FOLLOWUP]]\n' + json.dumps({
            'questions': [
                '- **What does chlorophyll do?**',
                'What does chlorophyll do?',
                '<b>What limits the rate?</b>',
                'Why is it ' + em + ' important ' + en + ' here?',
                'x' * 151,
                'Fourth question should be dropped?',
                'Fifth question should be dropped too?',
            ]
        }, ensure_ascii=False) + '\n[[/FOLLOWUP]]'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Long explanation.')
        self.assertEqual(out['followups'], [
            'What does chlorophyll do?',
            'What limits the rate?',
            'Why is it - important - here?',
        ])
        self.assertEqual(len(out['followups']), MAX_FOLLOWUPS)
        for q in out['followups']:
            self.assertNotIn(em, q)
            self.assertNotIn(en, q)
            self.assertNotIn('<b>', q)
            self.assertNotIn('**', q)
        self.assertEqual(issues, [])

    def test_followups_alias_and_bare_array_shapes(self):
        questions = ['Why is the sky blue?', 'What happens at sunset?']
        self.assertEqual(normalize_followups({'followups': questions})[0], questions)
        self.assertEqual(normalize_followups(questions)[0], questions)
        self.assertEqual(normalize_followups({'questions': ['Only one?']})[0], ['Only one?'])
        self.assertEqual(normalize_followups({'questions': 'Not a list'}), ([], 'followup questions must be an array'))
        self.assertEqual(normalize_followups([123, None, {}, '   '])[0], [])
        self.assertEqual(normalize_followups({'questions': [{'question': 'What next?'}]})[0], ['What next?'])

    def test_malformed_or_truncated_followup_never_leaks_markers_or_payload(self):
        cases = [
            'Real explanation.\n[[FOLLOWUP]]\nnot json\n[[/FOLLOWUP]]',
            'Real explanation.\n[[FOLLOWUP]]\n{"questions": "nope"}\n[[/FOLLOWUP]]',
            'Real explanation.\n[[FOLLOWUP]]\n{"questions": []}\n[[/FOLLOWUP]]',
            'Real explanation.\n[[FOO',
        ]
        for raw in cases:
            with self.subTest(raw=raw[:42]):
                out = parse_blocks(raw)
                self.assertEqual(out['text'], 'Real explanation.')
                self.assertFalse(out.get('followups'))
                assert_no_block_markup(self, out['text'])
                self.assertNotIn('questions', out['text'])
                self.assertNotIn('FOLLOWUP', out['text'])

    def test_unclosed_followup_json_is_recovered_without_leaking(self):
        raw = 'Caption here.\n[[FOLLOWUP]]\n{"questions":["What does chlorophyll do?","How does it work?"]}'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Caption here.')
        self.assertEqual(out['followups'], ['What does chlorophyll do?', 'How does it work?'])
        self.assertTrue(any('missing closing marker' in i for i in issues), issues)

    def test_only_first_followup_block_wins_and_other_blocks_still_parse(self):
        raw = ('Explanation.\n\n' + self._followup_block(['First question?']) + '\n\n'
               + QUIZ_OPEN + '\n' + quiz_body() + '\n' + QUIZ_CLOSE + '\n\n'
               + self._followup_block(['Second question?']))
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Explanation.')
        self.assertEqual(out['followups'], ['First question?'])
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertTrue(any('extra followup block ignored' in i for i in issues), issues)

    def test_fallback_followups_appear_only_for_substantive_explanations(self):
        self.assertEqual(fallback_followups('hi', 'Hello! How can I help today?'), [])
        self.assertEqual(fallback_followups('thanks!', 'You are welcome! ' + 'x' * 200), [])
        self.assertEqual(fallback_followups('What is 2+2?', '4.'), [])
        long_reply = 'Photosynthesis is how plants turn light energy into chemical energy using chlorophyll and water. ' * 2
        fb = fallback_followups('Explain photosynthesis', long_reply)
        self.assertEqual(fb, list(FALLBACK_FOLLOWUPS))
        self.assertEqual(len(fb), 3)
        for q in fb:
            self.assertLessEqual(len(q), 150)
            self.assertNotIn(chr(0x2014), q)
            self.assertNotIn(chr(0x2013), q)
        self.assertEqual(fallback_followups('What is density?', 'Short.', quiz=GOOD_QUIZ), list(FALLBACK_FOLLOWUPS))
        paired = ensure_followups(['What does chlorophyll do?'], 'Explain photosynthesis', long_reply)
        self.assertEqual(paired[0], 'What does chlorophyll do?')
        self.assertEqual(len(paired), 3)
        self.assertEqual(ensure_followups(['A?', 'B?'], 'Explain photosynthesis', long_reply), ['A?', 'B?'])
        self.assertEqual(ensure_followups([], 'hi', 'Hello!'), [])
        self.assertEqual(ensure_followups(['A?', 'A?', 'B?'], 'Explain photosynthesis', long_reply), ['A?', 'B?'])

    def test_instructions_request_and_example_followups(self):
        text = block_instructions()
        self.assertIn(FOLLOWUP_OPEN, text)
        self.assertIn(FOLLOWUP_CLOSE, text)
        low = text.lower()
        for phrase in ('2-3 short follow-up questions', "learner's voice", 'generic filler', 'one quiz, one diagram and one followup per reply'):
            self.assertIn(phrase, low, phrase)
        for phrase in ('zoom-out question', 'much larger system', 'openly analogical leap', 'rather than a proven fact', 'honest connection question'):
            self.assertIn(phrase, low, phrase)
        for phrase in ('zoom-out brainstorm question is allowed', 'open brainstorm question of a zoom-out bridge is not a check and may stay'):
            self.assertIn(phrase, low, phrase)
        self.assertIn('what bigger system would work the same way', ' '.join(FALLBACK_FOLLOWUPS).lower())
        start = text.index(FOLLOWUP_OPEN) + len(FOLLOWUP_OPEN)
        end = text.index(FOLLOWUP_CLOSE, start)
        example = json.loads(text[start:end].strip())
        questions, error = normalize_followups(example)
        self.assertIsNone(error)
        self.assertEqual(len(questions), 3)
        self.assertTrue(all('photosynthesis' in q.lower() or 'chlorophyll' in q.lower() or 'light' in q.lower() or 'respiration' in q.lower() for q in questions))


class InstructionAndHistoryTests(unittest.TestCase):
    def test_instructions_contain_contract_and_rules(self):
        text = block_instructions()
        for marker in (QUIZ_OPEN, QUIZ_CLOSE, DIAGRAM_OPEN, DIAGRAM_CLOSE):
            self.assertIn(marker, text)
        low = text.lower()
        for phrase in ('viewbox', 'zero-based', 'misconception', 'at most one',
                       'foreignobject', 'stand on its own', 'do not repeat', 'no scripts'):
            self.assertIn(phrase, low)

    def test_instruction_quiz_example_is_valid_json(self):
        text = block_instructions()
        start = text.index(QUIZ_OPEN) + len(QUIZ_OPEN)
        end = text.index(QUIZ_CLOSE, start)
        example = text[start:end].strip()
        data = json.loads(example)
        quiz, error = normalize_quiz(data)
        self.assertIsNone(error)
        self.assertEqual(len(quiz['options']), 4)

    def test_instruction_diagram_example_is_valid_svg(self):
        text = block_instructions()
        start = text.index(DIAGRAM_OPEN) + len(DIAGRAM_OPEN)
        end = text.index(DIAGRAM_CLOSE, start)
        example = text[start:end].strip()
        self.assertTrue(example.startswith('<svg'))
        svg, error = validate_diagram(example)
        self.assertIsNone(error)
        self.assertEqual(svg, example)

    def test_history_content_roundtrip_remembers_quiz(self):
        history = history_content('Let us check that.', GOOD_QUIZ, GOOD_SVG)
        self.assertIn('Let us check that.', history)
        self.assertIn(GOOD_QUIZ['question'], history)
        self.assertIn('"answer":2', history)
        parsed = parse_blocks(history)
        self.assertEqual(parsed['text'], 'Let us check that.')
        self.assertEqual(parsed['quiz'], GOOD_QUIZ)
        self.assertEqual(parsed['diagram'], GOOD_SVG)

    def test_history_content_without_blocks_is_plain_text(self):
        self.assertEqual(history_content('  Hello.  '), 'Hello.')

    def test_history_content_quiz_only_roundtrips(self):
        parsed = parse_blocks(history_content('', GOOD_QUIZ))
        self.assertEqual(parsed['text'], '')
        self.assertEqual(parsed['quiz'], GOOD_QUIZ)

    def test_instructions_describe_study_blocks_and_examples_are_valid(self):
        text = block_instructions()
        self.assertIn(STUDY_OPEN, text)
        self.assertIn(STUDY_CLOSE, text)
        low = text.lower()
        for phrase in ('flowchart', 'mindmap', 'timeline', 'compare', 'terms', 'steps', 'flashcards',
                       'at most one study', 'up to three study aids', 'choosing:', 'memorize', 'stand on its own'):
            self.assertIn(phrase, low, phrase)
        start = text.index(STUDY_OPEN) + len(STUDY_OPEN)
        end = text.index(STUDY_CLOSE, start)
        example = json.loads(text[start:end].strip())
        blocks, errors = normalize_study_payload(example)
        self.assertEqual(errors, [])
        self.assertEqual([b['type'] for b in blocks], ['timeline'])
        self.assertEqual(len(blocks[0]['events']), 2)
        # Each shape example written in the instruction bullets is valid JSON of that type.
        for typ in STUDY_TYPES:
            marker = '{"type":"' + typ + '"'
            self.assertIn(marker, text, typ)

    def test_history_content_roundtrip_remembers_study_blocks(self):
        history = history_content('Study this.', None, None, [FLOWCHART, FLASHCARDS])
        self.assertIn('Study this.', history)
        self.assertIn(STUDY_OPEN, history)
        self.assertIn('How a bill becomes law', history)
        parsed = parse_blocks(history)
        self.assertEqual(parsed['text'], 'Study this.')
        self.assertEqual([b['type'] for b in parsed['blocks']], ['flowchart', 'flashcards'])
        self.assertEqual(parsed['blocks'][1]['cards'][0]['back'], '15 August 1947')
        # Invalid entries are skipped, duplicates in history_content are bounded to three.
        mixed = history_content('x', None, None, [FLOWCHART, {'type': 'bogus'}, MINDMAP, TIMELINE, FLASHCARDS])
        parsed2 = parse_blocks(mixed)
        self.assertEqual([b['type'] for b in parsed2['blocks']], ['flowchart', 'mindmap', 'timeline'])


FLOWCHART = {
    'type': 'flowchart', 'title': 'How a bill becomes law',
    'nodes': [
        {'id': 'start', 'label': 'Bill is drafted', 'kind': 'start'},
        {'id': 'vote', 'label': 'Both houses vote', 'detail': 'Needs a simple majority in each house.', 'kind': 'decision'},
        {'id': 'law', 'label': 'President assents', 'kind': 'end'},
    ],
    'edges': [{'from': 'start', 'to': 'vote'}, {'from': 'vote', 'to': 'law', 'label': 'Yes'}],
}
MINDMAP = {
    'type': 'mindmap', 'title': 'Photosynthesis', 'center': 'Photosynthesis',
    'branches': [
        {'label': 'Inputs', 'items': ['Sunlight', 'Water', 'Carbon dioxide']},
        {'label': 'Outputs', 'items': ['Glucose', 'Oxygen']},
        {'label': 'Site', 'items': ['Chloroplasts']},
    ],
}
TIMELINE = {
    'type': 'timeline', 'title': 'Three key dates',
    'events': [
        {'when': '15 Aug 1947', 'title': 'Independence', 'detail': 'India becomes independent.'},
        {'when': '26 Nov 1949', 'title': 'Constitution adopted'},
        {'when': '26 Jan 1950', 'title': 'Constitution comes into force'},
    ],
}
COMPARE = {
    'type': 'compare', 'title': 'Mitosis vs meiosis',
    'columns': ['Mitosis', 'Meiosis'],
    'rows': [
        {'label': 'Purpose', 'cells': ['Growth and repair', 'Make gametes']},
        {'label': 'Divisions', 'cells': ['One', 'Two']},
    ],
}
TERMS = {
    'type': 'terms',
    'items': [
        {'term': 'Osmosis', 'meaning': 'Movement of water across a semipermeable membrane.', 'example': 'Water entering a root hair cell.'},
        {'term': 'Diffusion', 'meaning': 'Net movement of particles from high to low concentration.'},
    ],
}
STEPS = {
    'type': 'steps', 'title': 'Reverse a list in Python',
    'steps': [
        {'title': 'Use slicing', 'detail': 'mylist[::-1] returns a reversed copy.', 'tip': 'The original list is unchanged.'},
        'Print or return the result',
    ],
}
FLASHCARDS = {
    'type': 'flashcards', 'title': 'Key dates',
    'cards': [
        {'front': 'When did India become independent?', 'back': '15 August 1947'},
        {'front': 'When did the Constitution come into force?', 'back': '26 January 1950'},
    ],
}


def study_block(*blocks):
    return STUDY_OPEN + '\n' + json.dumps({'blocks': list(blocks)}) + '\n' + STUDY_CLOSE


class StudyBlockNormalizationTests(unittest.TestCase):
    def test_flowchart_is_normalised_and_forgiving(self):
        block, err = normalize_study_block(FLOWCHART)
        self.assertIsNone(err)
        self.assertEqual(block['type'], 'flowchart')
        self.assertEqual(block['title'], 'How a bill becomes law')
        self.assertEqual([n['id'] for n in block['nodes']], ['start', 'vote', 'law'])
        self.assertEqual(block['nodes'][1]['kind'], 'decision')
        self.assertEqual(block['edges'][1]['label'], 'Yes')
        # Auto ids, default kind and invalid/self edges dropped.
        soft, err2 = normalize_study_block({'type': 'flowchart', 'nodes': [
            {'label': 'One'}, {'id': 'b', 'label': 'Two', 'kind': 'weird'}, {'id': 'c', 'label': 'Three'}],
            'edges': [{'from': 'n1', 'to': 'b'}, {'from': 'b', 'to': 'missing'}, {'from': 'b', 'to': 'b'}, {'from': 'b', 'to': 'c'}]})
        self.assertIsNone(err2)
        self.assertEqual([n['id'] for n in soft['nodes']], ['n1', 'b', 'c'])
        self.assertEqual(soft['nodes'][1]['kind'], 'step')
        self.assertEqual(soft['edges'], [{'from': 'n1', 'to': 'b'}, {'from': 'b', 'to': 'c'}])
        self.assertNotIn('title', soft)

    def test_flowchart_rejects_bad_shapes(self):
        cases = [
            {'type': 'flowchart'},
            {'type': 'flowchart', 'nodes': []},
            {'type': 'flowchart', 'nodes': [{'label': 'x'}], 'edges': 'nope'},
            {'type': 'flowchart', 'nodes': [{'id': 'a', 'label': 'A'}, {'id': 'a', 'label': 'B'}]},
            {'type': 'flowchart', 'nodes': [{'label': ''}]},
            {'type': 'flowchart', 'nodes': [{'id': 'a', 'label': 'A'}, {'id': 'b', 'label': 'B'}]},
            {'type': 'flowchart', 'nodes': [{'id': 'n%d' % i, 'label': 'Node %d' % i} for i in range(11)], 'edges': [{'from': 'n0', 'to': 'n1'}]},
            {'type': 'flowchart', 'nodes': 'abc'},
            {'type': 'flowchart', 'nodes': ['x']},
        ]
        for data in cases:
            with self.subTest(data=str(data)[:60]):
                block, err = normalize_study_block(data)
                self.assertIsNone(block)
                self.assertTrue(err)

    def test_mindmap_normalisation(self):
        block, err = normalize_study_block(MINDMAP)
        self.assertIsNone(err)
        self.assertEqual(block['center'], 'Photosynthesis')
        self.assertEqual(len(block['branches']), 3)
        self.assertEqual(block['branches'][0]['items'], ['Sunlight', 'Water', 'Carbon dioxide'])
        soft, err2 = normalize_study_block({'type': 'mindmap', 'center': 'Core', 'branches': [
            'Plain branch', {'label': 'Big', 'items': ['a', 'b', 'c', 'd', 'e', 'f']}, {'label': ''}, 5]})
        self.assertIsNone(err2)
        self.assertEqual(soft['branches'][0], {'label': 'Plain branch', 'items': []})
        self.assertEqual(soft['branches'][1]['items'], ['a', 'b', 'c', 'd'])
        self.assertEqual(len(soft['branches']), 2)
        many, err3 = normalize_study_block({'type': 'mindmap', 'center': 'C', 'branches': ['b%d' % i for i in range(9)]})
        self.assertIsNone(err3)
        self.assertEqual(len(many['branches']), 6)
        for data in ({'type': 'mindmap', 'branches': ['a']}, {'type': 'mindmap', 'center': 'x'},
                     {'type': 'mindmap', 'center': 'x', 'branches': []}, {'type': 'mindmap', 'center': 'x', 'branches': [{'label': ''}, 5]}):
            block, err = normalize_study_block(data)
            self.assertIsNone(block, data)
            self.assertTrue(err)

    def test_timeline_normalisation(self):
        block, err = normalize_study_block(TIMELINE)
        self.assertIsNone(err)
        self.assertEqual(len(block['events']), 3)
        self.assertEqual(block['events'][0]['detail'], 'India becomes independent.')
        self.assertNotIn('detail', block['events'][1])
        soft, err2 = normalize_study_block({'type': 'timeline', 'events': [
            {'when': 'Step 1', 'title': 'Wake up'}, {'when': '', 'title': 'Skipped'}, 'bad', {'when': 'Step 2', 'title': 'Study'},
            {'when': 'Step 3', 'title': 'Review', 'detail': 'Recall the two steps.'}]})
        self.assertIsNone(err2)
        self.assertEqual(len(soft['events']), 3)
        self.assertEqual(soft['events'][1], {'when': 'Step 2', 'title': 'Study'})
        capped, err3 = normalize_study_block({'type': 'timeline', 'events': [{'when': 'S%d' % i, 'title': 'T%d' % i} for i in range(12)]})
        self.assertIsNone(err3)
        self.assertEqual(len(capped['events']), 8)
        for data in ({'type': 'timeline'}, {'type': 'timeline', 'events': [{'when': 'a', 'title': 'b'}]},
                     {'type': 'timeline', 'events': [{'when': 'a'}, {'title': 'b'}, 5]}, {'type': 'timeline', 'events': 'x'}):
            block, err = normalize_study_block(data)
            self.assertIsNone(block, data)
            self.assertTrue(err)

    def test_compare_normalisation(self):
        block, err = normalize_study_block(COMPARE)
        self.assertIsNone(err)
        self.assertEqual(block['columns'], ['Mitosis', 'Meiosis'])
        self.assertEqual(block['rows'][0]['label'], 'Purpose')
        three, err2 = normalize_study_block({'type': 'compare', 'columns': ['A', 'B', 'C'], 'rows': [{'cells': ['1', '2', '3']}, {'label': 'Row', 'cells': ['4', '5', '6']}]})
        self.assertIsNone(err2)
        self.assertNotIn('label', three['rows'][0])
        self.assertEqual(len(three['rows']), 2)
        bad = [
            {'type': 'compare', 'columns': ['Only one'], 'rows': [{'cells': ['x']}]},
            {'type': 'compare', 'columns': ['A', 'B', 'C', 'D', 'E'], 'rows': [{'cells': ['1', '2', '3', '4', '5']}]},
            {'type': 'compare', 'columns': ['A', 'B'], 'rows': []},
            {'type': 'compare', 'columns': ['A', 'B'], 'rows': [{'cells': ['1']}]},
            {'type': 'compare', 'columns': ['A', 'B'], 'rows': [{'cells': ['1', '2', '3']}]},
            {'type': 'compare', 'columns': ['A', ''], 'rows': [{'cells': ['1', '2']}]},
            {'type': 'compare', 'columns': ['A', 'B'], 'rows': [{'cells': ['1', ' ']}]},
            {'type': 'compare', 'columns': ['A', 'B'], 'rows': ['nope']},
        ]
        for data in bad:
            with self.subTest(data=str(data)[:60]):
                block, err = normalize_study_block(data)
                self.assertIsNone(block)
                self.assertTrue(err)

    def test_terms_steps_flashcards_normalisation(self):
        terms, err = normalize_study_block(TERMS)
        self.assertIsNone(err)
        self.assertEqual(terms['items'][0]['example'], 'Water entering a root hair cell.')
        self.assertNotIn('example', terms['items'][1])
        self.assertEqual(len(normalize_study_block({'type': 'terms', 'items': [{'term': 'T%d' % i, 'meaning': 'M'} for i in range(12)]})[0]['items']), 8)
        self.assertIsNone(normalize_study_block({'type': 'terms', 'items': [{'term': 'x'}, 4]})[0])

        steps, err = normalize_study_block(STEPS)
        self.assertIsNone(err)
        self.assertEqual(steps['steps'][0]['tip'], 'The original list is unchanged.')
        self.assertEqual(steps['steps'][1], {'title': 'Print or return the result'})
        self.assertIsNone(normalize_study_block({'type': 'steps', 'steps': []})[0])

        cards, err = normalize_study_block(FLASHCARDS)
        self.assertIsNone(err)
        self.assertEqual(len(cards['cards']), 2)
        self.assertIsNone(normalize_study_block({'type': 'flashcards', 'cards': [{'front': 'Only one', 'back': 'x'}]})[0])
        soft, err2 = normalize_study_block({'type': 'flashcards', 'cards': [{'front': 'Q1', 'back': 'A1'}, {'front': '', 'back': 'x'}, {'front': 'Q2', 'back': 'A2'}, 'bad', {'front': 'Q3', 'back': 'A3'}]})
        self.assertIsNone(err2)
        self.assertEqual([c['front'] for c in soft['cards']], ['Q1', 'Q2', 'Q3'])
        capped, err3 = normalize_study_block({'type': 'flashcards', 'cards': [{'front': 'Q%d' % i, 'back': 'A'} for i in range(12)]})
        self.assertIsNone(err3)
        self.assertEqual(len(capped['cards']), 8)

    def test_unknown_types_and_bad_payloads(self):
        for data in (None, 'x', [], {}, {'type': 'piechart'}, {'type': ''}):
            block, err = normalize_study_block(data)
            self.assertIsNone(block)
            self.assertTrue(err)
        blocks, errors = normalize_study_payload({'blocks': [FLOWCHART, {'type': 'nope'}, TIMELINE]})
        self.assertEqual([b['type'] for b in blocks], ['flowchart', 'timeline'])
        self.assertEqual(len(errors), 1)
        self.assertIn('block 2 rejected', errors[0])
        bare, errs2 = normalize_study_payload([MINDMAP, COMPARE, TERMS, STEPS])
        self.assertEqual([b['type'] for b in bare], ['mindmap', 'compare', 'terms'])
        self.assertEqual(len(bare), MAX_STUDY_BLOCKS)
        self.assertTrue(any('only 3 allowed' in e for e in errs2))
        self.assertEqual(normalize_study_payload({'blocks': []}), ([], ['study block rejected: JSON must contain a non-empty blocks array']))
        self.assertEqual(normalize_study_payload('x')[0], [])

    def test_codereview_normalization_and_defaults(self):
        block, err = normalize_study_block(CODEREVIEW)
        self.assertIsNone(err)
        self.assertEqual(block['type'], 'codereview')
        self.assertEqual(block['line'], 2)
        self.assertEqual(block['line_end'], 2)
        self.assertEqual(block['language'], 'Python')
        self.assertEqual(block['hint'], CODEREVIEW['hint'])
        self.assertEqual(block['fix'], CODEREVIEW['fix'])
        self.assertEqual(block['code'], 'def last_item(items):\n    return items[len(items)]')
        minimal, err2 = normalize_study_block({
            'type': 'codereview', 'prompt': 'Find the bug in this loop.',
            'code': 'for i in range(3):\n    print(items[i + 1])', 'line': '2',
            'explanation': 'The loop reads past the end.',
        })
        self.assertIsNone(err2)
        self.assertEqual(minimal['language'], 'code')
        self.assertEqual(minimal['line'], 2)
        self.assertEqual(minimal['line_end'], 2)
        self.assertNotIn('hint', minimal)
        self.assertNotIn('fix', minimal)
        self.assertNotIn('title', minimal)
        fenced, err3 = normalize_study_block({
            'type': 'codereview', 'prompt': 'Find the bug.', 'language': ' javascript ',
            'code': FENCE + 'js\nconst x = arr.length;\nconsole.log(arr[x]);\n' + FENCE,
            'line': 2, 'line_end': 2, 'explanation': 'x is one past the last index.',
        })
        self.assertIsNone(err3)
        self.assertEqual(fenced['language'], 'javascript')
        self.assertEqual(fenced['code'], 'const x = arr.length;\nconsole.log(arr[x]);')
        multi, err4 = normalize_study_block({
            'type': 'codereview', 'prompt': 'Find the two buggy lines.', 'code': 'a = 1\nb = 2\nc = 3',
            'line': 2, 'line_end': 3, 'explanation': 'b and c are wrong.',
        })
        self.assertIsNone(err4)
        self.assertEqual(multi['line_end'], 3)

    def test_codereview_rejects_bad_shapes(self):
        bad_cases = [
            dict(CODEREVIEW, prompt=''),
            dict(CODEREVIEW, code=''),
            dict(CODEREVIEW, explanation=''),
            dict(CODEREVIEW, line=0),
            dict(CODEREVIEW, line=3),
            dict(CODEREVIEW, line='x'),
            dict(CODEREVIEW, line=True),
            dict(CODEREVIEW, line=2, line_end=1),
            dict(CODEREVIEW, line=2, line_end=6),
            dict(CODEREVIEW, code='\n'.join(['x = 1'] * 21)),
            dict(CODEREVIEW, code='x = 1; ' * 500),
        ]
        for data in bad_cases:
            block, err = normalize_study_block(data)
            self.assertIsNone(block, data.get('prompt', '')[:20] + str(data.get('line')))
            self.assertTrue(err)
        block, err = normalize_study_block(dict(CODEREVIEW, title='  Find the bug  '))
        self.assertIsNone(err)
        self.assertEqual(block['title'], 'Find the bug')

    def test_codereview_long_dashes_are_cleaned(self):
        em = chr(0x2014)
        block, err = normalize_study_block(dict(CODEREVIEW, prompt='Find the bug ' + em + ' the one on the last line.',
                                                explanation='It reads ' + em + ' past the end.'))
        self.assertIsNone(err)
        self.assertNotIn(em, block['prompt'])
        self.assertNotIn(em, block['explanation'])
        self.assertIn(' - ', block['prompt'])

    def test_long_dashes_and_whitespace_cleaned(self):
        em = chr(0x2014)
        en = chr(0x2013)
        block, err = normalize_study_block({'type': 'terms', 'items': [
            {'term': '  Rate   of reaction ', 'meaning': 'Speed ' + em + ' how fast ' + en + ' changes.'}]})
        self.assertIsNone(err)
        self.assertEqual(block['items'][0]['term'], 'Rate of reaction')
        self.assertNotIn(em, block['items'][0]['meaning'])
        self.assertNotIn(en, block['items'][0]['meaning'])
        self.assertIn('Speed - how fast - changes.', block['items'][0]['meaning'])

    def test_every_study_type_has_a_normalizer(self):
        self.assertEqual(set(STUDY_TYPES), {'flowchart', 'mindmap', 'timeline', 'compare', 'terms', 'steps', 'flashcards', 'codereview', 'cloze', 'shortanswer', 'worked', 'graph', 'sql', 'mnemonic'})
        for sample in (FLOWCHART, MINDMAP, TIMELINE, COMPARE, TERMS, STEPS, FLASHCARDS, CODEREVIEW, CLOZE, SHORTANSWER, WORKED):
            block, err = normalize_study_block(sample)
            self.assertIsNone(err, sample['type'])
            self.assertEqual(block['type'], sample['type'])



CLOZE = {
    'type': 'cloze', 'title': 'Capital and river',
    'items': [
        {'text': 'The capital of France is {{Paris}} and the river is the {{Seine|River Seine}}.'},
        {'text': 'Water freezes at {{0|zero}} degrees Celsius.'},
    ],
    'explanation': 'Paris sits on the Seine.',
}
SHORTANSWER = {
    'type': 'shortanswer', 'title': 'States of India', 'prompt': 'How many states are in India?',
    'accepted': ['28', 'twenty-eight', '  Twenty   Eight '], 'explanation': 'India has 28 states.',
    'hint': 'It is more than 25 and less than 30.', 'numeric': {'value': 28, 'tolerance': 0.01},
}
WORKED = {
    'type': 'worked', 'title': 'Speed from distance and time',
    'problem': 'A car travels 100 m in 10 s. Find its speed.',
    'steps': [{'title': 'Identify values', 'detail': 'distance = 100 m, time = 10 s', 'expr': 'd = 100, t = 10'},
              {'title': 'Divide distance by time', 'detail': 'speed = distance / time', 'expr': '100 / 10'}],
    'answer': {'value': 10, 'unit': 'm/s', 'tolerance': 0.05},
    'hints': ['What quantity is distance divided by time?', 'Keep the unit metres per second.'],
    'explanation': '100 m divided by 10 s is 10 m/s.',
}


class PracticeBlockNormalizationTests(unittest.TestCase):
    def test_cloze_normalizer_and_dashes(self):
        block, err = normalize_study_block(CLOZE)
        self.assertIsNone(err)
        self.assertEqual(block['type'], 'cloze')
        self.assertEqual(len(block['items']), 2)
        self.assertEqual(block['items'][0]['answers'], [['Paris'], ['Seine', 'River Seine']])
        self.assertIn('{{Paris}}', block['items'][0]['text'])
        self.assertEqual(block['title'], 'Capital and river')
        em = chr(0x2014)
        dashed, err = normalize_study_block({'type': 'cloze', 'items': [{'text': 'A ' + em + ' {{B}}'}]})
        self.assertIsNone(err)
        self.assertNotIn(em, dashed['items'][0]['text'])
        self.assertEqual(dashed['items'][0]['text'], 'A - {{B}}')
        for bad in [
            {'type': 'cloze', 'items': []},
            {'type': 'cloze', 'items': [{'text': 'no blanks here'}]},
            {'type': 'cloze', 'items': [{'text': '{{}}'}]},
            {'type': 'cloze', 'items': [{'text': '{{a}} {{b}} {{c}} {{d}} {{e}}'}]},
            {'type': 'cloze', 'items': [{'text': 'broken {{blank'}]},
            {'type': 'cloze', 'items': [{'text': '   '}]},
        ]:
            blk, err = normalize_study_block(bad)
            self.assertIsNone(blk, bad)
            self.assertTrue(err)
        # Invalid item is dropped while a valid one survives.
        mixed, err = normalize_study_block({'type': 'cloze', 'items': [{'text': 'no blank'}, {'text': 'Hello {{world}}'}]})
        self.assertIsNone(err)
        self.assertEqual(len(mixed['items']), 1)
        # Cap at 6 items.
        many = {'type': 'cloze', 'items': [{'text': 'Item %d {{ans%d}}' % (i, i)} for i in range(9)]}
        blk, err = normalize_study_block(many)
        self.assertIsNone(err); self.assertEqual(len(blk['items']), 6)

    def test_shortanswer_normalizer(self):
        block, err = normalize_study_block(SHORTANSWER)
        self.assertIsNone(err)
        self.assertEqual(block['prompt'], 'How many states are in India?')
        self.assertEqual(block['accepted'], ['28', 'twenty-eight', 'Twenty Eight'])
        self.assertTrue(block['numeric']['value'] == 28.0)
        self.assertEqual(block['explanation'], 'India has 28 states.')
        self.assertIn('hint', block)
        self.assertNotIn('case_sensitive', block)
        cs, err = normalize_study_block({'type': 'shortanswer', 'prompt': 'Symbol?', 'accepted': ['Na'], 'case_sensitive': True, 'explanation': 'Na.'})
        self.assertIsNone(err); self.assertTrue(cs['case_sensitive'])
        nocase, _ = normalize_study_block({'type': 'shortanswer', 'prompt': 'Symbol?', 'accepted': ['Na'], 'case_sensitive': 'yes', 'explanation': 'Na.'})
        self.assertNotIn('case_sensitive', nocase)
        only_num, err = normalize_study_block({'type': 'shortanswer', 'prompt': '2+2?', 'accepted': [], 'numeric': {'value': 4, 'unit': 'apples'}, 'explanation': 'Four.'})
        self.assertIsNone(err); self.assertEqual(only_num['accepted'], []); self.assertEqual(only_num['numeric']['unit'], 'apples')
        for bad in [
            {'type': 'shortanswer', 'prompt': '', 'accepted': ['a'], 'explanation': 'x'},
            {'type': 'shortanswer', 'prompt': 'p', 'accepted': ['a']},
            {'type': 'shortanswer', 'prompt': 'p', 'accepted': [], 'explanation': 'x'},
            {'type': 'shortanswer', 'prompt': 'p', 'accepted': [True, None], 'explanation': 'x'},
            {'type': 'shortanswer', 'prompt': 'p', 'numeric': {'value': True}, 'explanation': 'x'},
            {'type': 'shortanswer', 'prompt': 'p', 'numeric': {'value': float('nan')}, 'explanation': 'x'},
        ]:
            blk, err = normalize_study_block(bad)
            self.assertIsNone(blk, bad)
            self.assertTrue(err)
        # Accepted cap 12 and dedupe case-insensitive.
        capped, err = normalize_study_block({'type': 'shortanswer', 'prompt': 'p', 'accepted': ['A'] + ['v%d' % i for i in range(20)] + ['a'], 'explanation': 'x'})
        self.assertIsNone(err); self.assertEqual(len(capped['accepted']), 12); self.assertNotIn('a', capped['accepted'][1:])

    def test_worked_normalizer(self):
        block, err = normalize_study_block(WORKED)
        self.assertIsNone(err)
        self.assertEqual(len(block['steps']), 2)
        self.assertEqual(block['steps'][1]['expr'], '100 / 10')
        self.assertEqual(block['answer'], {'value': 10.0, 'tolerance': 0.05, 'unit': 'm/s'})
        self.assertEqual(len(block['hints']), 2)
        accepted, err = normalize_study_block({'type': 'worked', 'problem': 'p', 'steps': [{'title': 'a'}, {'title': 'b'}], 'answer': {'accepted': ['x=5']}})
        self.assertIsNone(err); self.assertEqual(accepted['answer']['accepted'], ['x=5'])
        for bad in [
            {'type': 'worked', 'problem': '', 'steps': [{'title': 'a'}, {'title': 'b'}], 'answer': {'value': 1}},
            {'type': 'worked', 'problem': 'p', 'steps': [{'title': 'only one'}], 'answer': {'value': 1}},
            {'type': 'worked', 'problem': 'p', 'steps': [{'title': 'a'}, {'title': 'b'}]},
            {'type': 'worked', 'problem': 'p', 'steps': [{'title': 'a'}, {'title': 'b'}], 'answer': {}},
            {'type': 'worked', 'problem': 'p', 'steps': [{'title': 'a'}, {'title': 'b'}], 'answer': {'value': float('inf')}},
        ]:
            blk, err = normalize_study_block(bad)
            self.assertIsNone(blk, bad)
            self.assertTrue(err)
        capped, err = normalize_study_block({'type': 'worked', 'problem': 'p', 'steps': [{'title': 's%d' % i} for i in range(12)], 'answer': {'value': 1}, 'hints': ['h%d' % i for i in range(8)]})
        self.assertIsNone(err); self.assertEqual(len(capped['steps']), 8); self.assertEqual(len(capped['hints']), 4); self.assertIn('rel_tolerance', normalize_study_block({'type': 'worked', 'problem': 'p', 'steps': [{'title': 'a'}, {'title': 'b'}], 'answer': {'value': 1, 'rel_tolerance': 0.1}})[0]['answer'])

    def test_new_blocks_roundtrip_and_drop_invalid(self):
        for sample in (CLOZE, SHORTANSWER, WORKED):
            hist = history_content('Practice this.', None, None, [sample])
            parsed = parse_blocks(hist)
            self.assertEqual(parsed['text'], 'Practice this.')
            self.assertEqual(len(parsed['blocks']), 1)
            self.assertEqual(parsed['blocks'][0]['type'], sample['type'])
        # Cap of 3 still applies across new + old blocks.
        hist = history_content('mix', None, None, [CLOZE, SHORTANSWER, WORKED, FLOWCHART])
        self.assertEqual([b['type'] for b in parse_blocks(hist)['blocks']], ['cloze', 'shortanswer', 'worked'])
        # Parsing a wire STUDY block with a bad new block drops only that block.
        wire = 'Hello.\n[[STUDY]]\n{"blocks":[{"type":"cloze","items":[]},{"type":"shortanswer","prompt":"p","accepted":["a"],"explanation":"e"}]}\n[[/STUDY]]'
        parsed = parse_blocks(wire)
        self.assertEqual([b['type'] for b in parsed['blocks']], ['shortanswer'])


class CodeReviewEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.block, err = normalize_study_block(CODEREVIEW)
        self.assertIsNone(err)

    def test_single_line_checks(self):
        wrong = evaluate_code_review(self.block, [1], 'It fails because the list is empty.')
        self.assertEqual((wrong['status'], wrong['reason'], wrong['attempts']), ('wrong', 'wrong', 1))
        self.assertEqual(wrong['marked'], [1])
        extra = evaluate_code_review(self.block, [1, 2], 'It reads one item too far.', prev_attempts=1)
        self.assertEqual((extra['status'], extra['reason'], extra['attempts']), ('wrong', 'extra', 2))
        solved = evaluate_code_review(self.block, [2], 'len(items) is past the last index.', prev_attempts=2)
        self.assertEqual((solved['status'], solved['reason'], solved['attempts']), ('solved', 'exact', 3))
        self.assertEqual(solved['marked'], [2])
        self.assertEqual(solved['explanation'], 'len(items) is past the last index.')

    def test_multi_line_range_checks(self):
        multi, err = normalize_study_block(dict(CODEREVIEW, line=2, line_end=3,
                                                code='def f(xs):\n    n = len(xs)\n    return xs[n]\n# end',
                                                explanation='The last index is n-1, so xs[n] reads past the end.'))
        self.assertIsNone(err)
        partial = evaluate_code_review(multi, [2], 'The return is wrong.')
        self.assertEqual((partial['status'], partial['reason']), ('wrong', 'missing'))
        partial2 = evaluate_code_review(multi, [3], 'The return is wrong.')
        self.assertEqual((partial2['status'], partial2['reason']), ('wrong', 'missing'))
        wrong = evaluate_code_review(multi, [1], 'The return is wrong.')
        self.assertEqual((wrong['status'], wrong['reason']), ('wrong', 'wrong'))
        extra = evaluate_code_review(multi, [1, 2, 3], 'The return is wrong.')
        self.assertEqual((extra['status'], extra['reason']), ('wrong', 'extra'))
        partial = evaluate_code_review(multi, [2, 4], 'The return is wrong.')
        self.assertEqual((partial['status'], partial['reason']), ('wrong', 'partial'))
        solved = evaluate_code_review(multi, [3, 2], 'The return uses an index past the end.')
        self.assertEqual((solved['status'], solved['reason']), ('solved', 'exact'))
        self.assertEqual(solved['marked'], [2, 3])

    def test_reveal_and_validation(self):
        revealed = evaluate_code_review(self.block, [], 'my attempt', action='reveal', prev_attempts=2)
        self.assertEqual((revealed['status'], revealed['reason'], revealed['attempts']), ('revealed', 'revealed', 2))
        self.assertEqual(revealed['marked'], [])
        self.assertEqual(revealed['explanation'], 'my attempt')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [], 'no mark')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [2], '')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [2], 'x')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [0], 'valid explanation')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [3], 'valid explanation')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [True], 'valid explanation')
        with self.assertRaises(ValueError):
            evaluate_code_review(self.block, [2], 'valid explanation', action='solve')
        with self.assertRaises(ValueError):
            evaluate_code_review({'type': 'timeline', 'events': []}, [1], 'valid explanation')

    def test_codereview_parsing_keeps_marker_like_code_and_strips_block(self):
        block = dict(CODEREVIEW, code='print("[[QUIZ]]")\nreturn items[len(items)]', line=2)
        raw = 'Try this code review.\n\n' + study_block(block) + '\n\nAfter.'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Try this code review.\n\nAfter.')
        self.assertEqual([b['type'] for b in out['blocks']], ['codereview'])
        self.assertEqual(out['blocks'][0]['code'], 'print("[[QUIZ]]")\nreturn items[len(items)]')
        self.assertEqual(out['blocks'][0]['line'], 2)
        self.assertNotIn('[[QUIZ]]', out['text'])
        self.assertEqual(issues, [])
        hist = history_content(out['text'], blocks=out['blocks'])
        self.assertIn('[[STUDY]]', hist)
        self.assertIn('"type":"codereview"', hist)
        self.assertIn('"code":"print(', hist)
        self.assertIn('[[QUIZ]]', hist)

    def test_malformed_codereview_never_leaks(self):
        bad = {'blocks': [dict(CODEREVIEW, line=9)]}
        raw = 'Lead.\n\n[[STUDY]]\n' + json.dumps(bad) + '\n[[/STUDY]]\n\nTail.'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['blocks'], [])
        self.assertEqual(out['text'], 'Lead.\n\nTail.')
        self.assertTrue(any('codereview' in i for i in issues), issues)
        self.assertNotIn('"type"', out['text'])
        self.assertIn('codereview', block_instructions())
        self.assertIn('exactly one real bug', block_instructions())
        self.assertIn('Never reveal the buggy line', block_instructions())


class StudyBlockParsingTests(unittest.TestCase):
    def test_valid_study_block_is_stripped_from_spoken_text(self):
        raw = 'Here is the idea.\n\n' + study_block(FLOWCHART, FLASHCARDS) + '\n\nDoes that help?'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Here is the idea.\n\nDoes that help?')
        self.assertEqual([b['type'] for b in out['blocks']], ['flowchart', 'flashcards'])
        self.assertEqual(out['blocks'][0]['nodes'][0]['label'], 'Bill is drafted')
        self.assertIsNone(out['quiz'])
        self.assertIsNone(out['diagram'])
        assert_no_block_markup(self, out['text'])

    def test_multiple_study_blocks_merge_up_to_three(self):
        raw = 'Teach.\n\n' + study_block(FLOWCHART) + '\n\n' + study_block(TIMELINE, FLASHCARDS) + '\n\n' + study_block(TERMS)
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Teach.')
        self.assertEqual([b['type'] for b in out['blocks']], ['flowchart', 'timeline', 'flashcards'])
        self.assertTrue(any('extra study block ignored' in i for i in issues), issues)

    def test_study_quiz_diagram_parse_together(self):
        raw = 'All the formats.\n\n' + quiz_block() + '\n\n' + diagram_block() + '\n\n' + study_block(MINDMAP, COMPARE) + '\n\nEnd?'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'All the formats.\n\nEnd?')
        self.assertEqual(out['quiz'], GOOD_QUIZ)
        self.assertEqual(out['diagram'], GOOD_SVG)
        self.assertEqual([b['type'] for b in out['blocks']], ['mindmap', 'compare'])
        assert_no_block_markup(self, out['text'])

    def test_malformed_study_payload_never_leaks(self):
        cases = [
            'x\n' + STUDY_OPEN + '\n{"blocks": [not json\n' + STUDY_CLOSE + '\ny',
            'x\n' + STUDY_OPEN + '\n{"blocks": [{"type":"flowchart","nodes":[{"id":"a","label":"A"},{"id":"b","label":"B"}]}]}\n' + STUDY_CLOSE + '\ny',
            'x\n' + STUDY_OPEN + '\n[{"type":"unknown","foo":1}]\n' + STUDY_CLOSE + '\ny',
            'x\n' + STUDY_OPEN + '\n{"blocks": [{"type":"nope"}]}\n' + STUDY_CLOSE + '\ny',
            'x\n' + STUDY_OPEN + '\n{"blocks": []}\n' + STUDY_CLOSE + '\ny',
            'x\n' + STUDY_OPEN + '\nnot json at all\n[[/STUDY]]\ny',
        ]
        for raw in cases:
            with self.subTest(raw=raw[:48]):
                out, issues = parse_blocks_with_issues(raw)
                self.assertTrue(out['text'].startswith('x'))
                self.assertTrue(out['text'].endswith('y'))
                self.assertEqual(out['blocks'], [])
                self.assertTrue(issues)
                self.assertNotIn('blocks', out['text'])
                self.assertNotIn('"type"', out['text'])
                self.assertNotIn('STUDY', out['text'])

    def test_missing_close_marker_and_code_fence_are_recovered(self):
        raw = 'Lead.\n\n' + STUDY_OPEN + '\n' + FENCE + 'json\n' + json.dumps({'blocks': [TIMELINE]}) + '\n' + FENCE
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Lead.')
        self.assertEqual([b['type'] for b in out['blocks']], ['timeline'])
        self.assertTrue(any('missing closing marker' in i for i in issues), issues)
        self.assertNotIn(FENCE, out['text'])

    def test_mixed_valid_and_invalid_blocks_keep_the_valid_ones(self):
        payload = {'blocks': [FLOWCHART, {'type': 'timeline', 'events': [{'when': 'only one', 'title': 'x'}]}, FLASHCARDS]}
        raw = 'Keep the good.\n\n' + STUDY_OPEN + '\n' + json.dumps(payload) + '\n' + STUDY_CLOSE
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['text'], 'Keep the good.')
        self.assertEqual([b['type'] for b in out['blocks']], ['flowchart', 'flashcards'])
        self.assertTrue(any('block 2 rejected' in i for i in issues), issues)

    def test_marker_like_text_inside_json_strings_is_safe(self):
        block = {'type': 'timeline', 'events': [
            {'when': 'Day 1', 'title': 'Marker [[/STUDY]] inside a string'},
            {'when': 'Day 2', 'title': 'Second event'}]}
        raw = 'Ok.\n\n' + STUDY_OPEN + '\n' + json.dumps({'blocks': [block]}) + '\n' + STUDY_CLOSE + '\n\nAfter.'
        out = parse_blocks(raw)
        self.assertEqual(out['text'], 'Ok.\n\nAfter.')
        self.assertEqual(out['blocks'][0]['events'][0]['title'], 'Marker [[/STUDY]] inside a string')

    def test_oversized_study_payload_is_rejected_without_leak(self):
        huge = {'blocks': [{'type': 'terms', 'items': [{'term': 'T', 'meaning': 'x' * 20000}]}]}
        raw = 'Before.\n\n' + STUDY_OPEN + '\n' + json.dumps(huge) + '\n' + STUDY_CLOSE + '\n\nAfter.'
        out, issues = parse_blocks_with_issues(raw)
        self.assertEqual(out['blocks'], [])
        self.assertEqual(out['text'], 'Before.\n\nAfter.')
        self.assertTrue(any('too large' in i for i in issues), issues)

    def test_stray_study_markers_removed(self):
        out, issues = parse_blocks_with_issues('Hello [[/STUDY]] world [[STUDY]]')
        self.assertEqual(out['text'], 'Hello  world')
        self.assertEqual(out['blocks'], [])
        self.assertTrue(any('stray block marker' in i for i in issues), issues)



GRAPH = {
    'type': 'graph', 'kind': 'function', 'title': 'Parabola',
    'x_range': [-4, 4], 'y_range': [-2, 10],
    'curves': [{'expr': 'y=x^2', 'label': 'f'}],
    'points': [{'x': 1, 'y': 1, 'label': 'A'}],
    'x_label': 'x', 'y_label': 'y',
}
SQL_BLOCK = {
    'type': 'sql', 'title': 'Names', 'dataset': 'school',
    'prompt': 'List student names in order.',
    'starter': 'SELECT ...', 'hint': 'Use ORDER BY.',
    'order_matters': True, 'float_tol': 1e-8, 'check_columns': True,
    'explanation': 'One name per row.',
    'reference_sql': 'SELECT name FROM students ORDER BY name',
    'secret_extra': 'hidden',
}


class GraphSqlPracticeTests(unittest.TestCase):
    def test_graph_function_data_and_numberline_normalization(self):
        block, err = normalize_study_block(GRAPH)
        self.assertIsNone(err)
        self.assertEqual(block['type'], 'graph')
        self.assertEqual(block['kind'], 'function')
        self.assertEqual(block['x_range'], [-4.0, 4.0])
        self.assertEqual(block['curves'][0]['expr'], 'y=x^2')
        self.assertEqual(block['points'][0]['label'], 'A')
        for bad in [
            dict(GRAPH, kind='pie'),
            dict(GRAPH, x_range=[5, 5]),
            dict(GRAPH, x_range=[-2e6, 2e6]),
            dict(GRAPH, y_range=[0, float('inf')]),
            dict(GRAPH, curves=[{'expr': 'y + x'}]),
            dict(GRAPH, curves=[{'expr': 'sqrt(-(x^2+1))'}]),
            {'type': 'graph', 'kind': 'function', 'curves': []},
            {'type': 'graph', 'kind': 'numberline', 'min': 5, 'max': 1, 'step': 1},
            {'type': 'graph', 'kind': 'numberline', 'min': 0, 'max': 5, 'step': 0},
        ]:
            blk, err = normalize_study_block(bad)
            self.assertIsNone(blk, bad)
            self.assertTrue(err)
        data, err = normalize_study_block({'type': 'graph', 'kind': 'data',
                                           'curves': [{'points': [{'x': 1, 'y': 2}, [2, 3]], 'label': 's'}],
                                           'points': [{'x': i, 'y': i, 'label': 'p%d' % i} for i in range(40)]})
        self.assertIsNone(err)
        self.assertEqual(len(data['curves'][0]['points']), 2)
        self.assertEqual(len(data['points']), 30)
        line, err = normalize_study_block({'type': 'graph', 'kind': 'numberline', 'min': -5, 'max': 5, 'step': 1,
                                           'marks': [{'value': 2, 'label': 'two'}, 3]})
        self.assertIsNone(err)
        self.assertEqual(line['marks'][0], {'value': 2.0, 'label': 'two'})
        self.assertEqual(len(line['marks']), 2)
        many_marks, err = normalize_study_block({'type': 'graph', 'kind': 'numberline', 'min': 0, 'max': 100, 'step': 1,
                                                 'marks': list(range(40))})
        self.assertIsNone(err)
        self.assertEqual(len(many_marks['marks']), 30)

    def test_sql_normalizer_requires_valid_reference_and_splits_refs(self):
        block, err = normalize_study_block(SQL_BLOCK)
        self.assertIsNone(err)
        self.assertEqual(block['type'], 'sql')
        self.assertEqual(block['dataset'], 'school')
        self.assertTrue(block['order_matters'])
        self.assertTrue(block['check_columns'])
        self.assertAlmostEqual(block['float_tol'], 1e-8)
        self.assertIn('reference_sql', block)
        for bad in [
            dict(SQL_BLOCK, dataset='nope'),
            dict(SQL_BLOCK, prompt=''),
            dict(SQL_BLOCK, explanation=''),
            dict(SQL_BLOCK, reference_sql=''),
            dict(SQL_BLOCK, reference_sql='DELETE FROM students'),
            dict(SQL_BLOCK, reference_sql='SELECT nope FROM students'),
            dict(SQL_BLOCK, reference_sql='SELECT a.id FROM students a, students b, students c, students d'),
        ]:
            blk, err = normalize_study_block(bad)
            self.assertIsNone(blk, bad)
            self.assertTrue(err)
        clamped, err = normalize_study_block(dict(SQL_BLOCK, float_tol=9))
        self.assertIsNone(err)
        self.assertLessEqual(clamped['float_tol'], 1e-3)
        public, refs = split_sql_refs([GRAPH, block])
        self.assertEqual(len(public), 2)
        self.assertEqual(public[0]['type'], 'graph')
        self.assertNotIn('reference_sql', public[1])
        self.assertNotIn('reference_sql', str(public))
        self.assertIn('1', refs)
        self.assertEqual(refs['1']['dataset'], 'school')
        self.assertEqual(refs['1']['reference_sql'], 'SELECT name FROM students ORDER BY name')
        self.assertEqual(set(refs['1']), {'dataset', 'reference_sql', 'order_matters', 'float_tol', 'check_columns', 'max_rows'})
        self.assertEqual(split_sql_refs('nope'), ([], {}))

    def test_worked_step_checks_and_algebra_normalization(self):
        worked, err = normalize_study_block({
            'type': 'worked', 'problem': 'p', 'steps': [
                {'title': 'Step A', 'check': {'numeric': {'value': 5, 'unit': 'm', 'tolerance': 0.1}}},
                {'title': 'Step B', 'check': {'accepted': ['x=2', '2']}},
                {'title': 'Step C', 'check': {'algebra': {'accepted': ['x+1'], 'variables': ['x']}}},
                {'title': 'Step D', 'check': {'bogus': True}},
            ],
            'answer': {'algebra': {'accepted': ['x+1', '1+x'], 'variables': ['x']}},
        })
        self.assertIsNone(err)
        self.assertEqual(worked['steps'][0]['check'], {'numeric': {'value': 5.0, 'tolerance': 0.1, 'unit': 'm'}})
        self.assertEqual(worked['steps'][1]['check'], {'accepted': ['x=2', '2']})
        self.assertEqual(worked['steps'][2]['check']['algebra']['variables'], ['x'])
        self.assertNotIn('check', worked['steps'][3])
        self.assertEqual(worked['answer']['algebra']['accepted'], ['x+1', '1+x'])
        short, err = normalize_study_block({'type': 'shortanswer', 'prompt': 'p', 'explanation': 'e', 'accepted': [],
                                            'algebra': {'accepted': ['x^2'], 'variables': ['x']}})
        self.assertIsNone(err)
        self.assertEqual(short['algebra']['variables'], ['x'])
        bad_alg, err = normalize_study_block({'type': 'shortanswer', 'prompt': 'p', 'explanation': 'e', 'accepted': [],
                                              'algebra': {'accepted': ['x'], 'variables': ['sin']}})
        self.assertIsNone(bad_alg)
        self.assertTrue(err)
        limited, err = normalize_study_block({'type': 'worked', 'problem': 'p', 'steps': [
            {'title': 'a', 'check': {'accepted': ['1', '2', '3', '4', '5', '6', '7', '8']}}, {'title': 'b'}],
            'answer': {'value': 1}})
        self.assertIsNone(err)
        self.assertEqual(len(limited['steps'][0]['check']['accepted']), 6)

    def test_instructions_include_graph_and_sql_examples(self):
        text = block_instructions()
        self.assertIn('{"type":"graph"', text)
        self.assertIn('{"type":"sql"', text)
        self.assertIn('reference_sql', text)
        self.assertNotIn(chr(0x2014), text)
        self.assertNotIn(chr(0x2013), text)

if __name__ == '__main__':
    unittest.main(verbosity=2)
