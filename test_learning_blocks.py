#!/usr/bin/env python3
"""Unit tests for learning_blocks.py.  Run: python -m unittest -v test_learning_blocks"""

import json
import unittest

from learning_blocks import (
    DIAGRAM_CLOSE,
    DIAGRAM_OPEN,
    QUIZ_CLOSE,
    QUIZ_OPEN,
    block_instructions,
    history_content,
    normalize_quiz,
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
        self.assertEqual(parse_blocks(raw), {'text': raw, 'quiz': None, 'diagram': None})

    def test_empty_and_non_string_inputs_are_safe(self):
        self.assertEqual(parse_blocks(''), {'text': '', 'quiz': None, 'diagram': None})
        self.assertEqual(parse_blocks('   \n  '), {'text': '', 'quiz': None, 'diagram': None})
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
        self.assertEqual(twice, {'text': once['text'], 'quiz': None, 'diagram': None})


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


if __name__ == '__main__':
    unittest.main(verbosity=2)
