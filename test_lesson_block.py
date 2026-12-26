#!/usr/bin/env python3
"""LESSON block parsing tests for the learning-only chat v2 protocol."""

import json
import unittest

import learning_blocks


class LessonBlockParsingTests(unittest.TestCase):
    def _reply(self, lesson, tail=''):
        return (
            'Ice floats because its open hydrogen-bond lattice makes it less dense than liquid water.\n\n'
            '[[LESSON]]\n' + json.dumps(lesson) + '\n[[/LESSON]]' + tail
        )

    def test_valid_lesson_block_is_parsed_and_stripped_from_text(self):
        lesson = {
            'objective': 'Explain why ice floats',
            'hints': ['Think about density', 'Water molecules in ice form a lattice', 'Lattice has open spaces', 'Less dense means it floats'],
            'cloze': {'before': 'Ice floats because ', 'after': '.', 'answer': 'it is less dense than water'},
            'pretest': {'question': 'Which is denser, ice or water?', 'options': ['Ice', 'Water', 'They are equal'], 'answer': 1, 'why': 'Liquid water is denser.'},
            'teach_back': {'prompt': 'Explain it back', 'key_points': ['open lattice', 'less dense']},
            'misconception': {'wrong': 'Cold always sinks', 'right': 'Hydrogen bonds hold an open lattice', 'probe': 'What happens to density when water freezes?'},
            'transfer': {'question': 'Why does a sealed water bottle bulge when frozen?', 'answer': 'Ice takes more space than the same mass of water.', 'key_points': ['more volume']},
            'remember': {'question': 'What makes ice less dense?', 'answer': 'Open lattice'},
            'phrase': 'open cage of water',
            'why': 'The open lattice is the core cause.',
            'hotspots': {'Open lattice': 'Water molecules are held in an open ring.'},
            'visual': {
                'kind': 'scrub',
                'steps': [{'label': 'Open lattice', 'detail': 'Molecules lock into rings'}],
                'predict': {'question': 'What happens to density?', 'options': ['Increases', 'Decreases'], 'answer': 1},
            },
        }
        parsed, issues = learning_blocks.parse_blocks_with_issues(self._reply(lesson))
        self.assertEqual(issues, [])
        self.assertNotIn('LESSON', parsed['text'])
        self.assertNotIn('[[', parsed['text'])
        self.assertIn('Ice floats because its open hydrogen-bond lattice', parsed['text'])
        got = parsed['lesson']
        self.assertEqual(got['objective'], 'Explain why ice floats')
        self.assertEqual(len(got['hints']), 4)
        self.assertEqual(got['cloze']['answer'], 'it is less dense than water')
        self.assertEqual(got['visual']['kind'], 'scrub')
        self.assertEqual(got['hotspots']['Open lattice'], 'Water molecules are held in an open ring.')

    def test_lesson_with_followup_and_path_stays_clean(self):
        raw = (
            'Short caption.\n[[LESSON]]' + json.dumps({'objective': 'Obj', 'hints': ['a', 'b']}) + '[[/LESSON]]\n'
            '[[FOLLOWUP]]' + json.dumps({'questions': ['Why is water special?']}) + '[[/FOLLOWUP]]'
        )
        parsed, _issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertEqual(parsed['text'], 'Short caption.')
        self.assertEqual(parsed['followups'], ['Why is water special?'])
        self.assertEqual(parsed['lesson']['objective'], 'Obj')

    def test_invalid_lesson_json_is_removed_without_leaking(self):
        raw = 'Clean caption.\n[[LESSON]]\n{"objective": "broken", oops\n[[/LESSON]]\n'
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertIsNone(parsed.get('lesson'))
        self.assertEqual(parsed['text'], 'Clean caption.')
        self.assertTrue(any('lesson block rejected' in issue for issue in issues))

    def test_missing_closing_marker_is_recovered(self):
        raw = 'Clean caption.\n[[LESSON]]\n' + json.dumps({'objective': 'Recovered'})
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertEqual(parsed['text'], 'Clean caption.')
        self.assertEqual(parsed['lesson']['objective'], 'Recovered')
        self.assertTrue(any('missing closing marker' in issue for issue in issues))

    def test_oversized_lesson_block_is_rejected(self):
        big = {'objective': 'Big', 'why': 'x' * 12000}
        raw = 'Caption.\n[[LESSON]]' + json.dumps(big) + '[[/LESSON]]'
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertIsNone(parsed.get('lesson'))
        self.assertEqual(parsed['text'], 'Caption.')
        self.assertTrue(any('too large' in issue for issue in issues))

    def test_unknown_lesson_fields_are_dropped_and_dashes_cleaned(self):
        raw = self._reply({'objective': 'A \u2014 B', 'hints': ['h \u2013 i', 'two'], 'unknown': {'x': 1}})
        parsed, _issues = learning_blocks.parse_blocks_with_issues(raw)
        got = parsed['lesson']
        self.assertNotIn('unknown', got)
        self.assertNotIn('\u2014', got['objective'])
        self.assertNotIn('\u2013', json.dumps(got))

    def test_no_lesson_block_keeps_existing_result_shape(self):
        parsed, _issues = learning_blocks.parse_blocks_with_issues('Just a plain reply.')
        self.assertNotIn('lesson', parsed)
        self.assertEqual(parsed['text'], 'Just a plain reply.')

    def test_instruction_text_mentions_lesson_block(self):
        text = learning_blocks.block_instructions()
        self.assertIn('LESSON', text)
        self.assertIn('objective', text)

    def test_board_and_fading_keys_are_normalized(self):
        raw = self._reply({
            'objective': 'Solve 2x + 3 = 11',
            'board': {
                'problem': 'Solve 2x + 3 = 11',
                'steps': [
                    {'prompt': 'Subtract 3 from both sides', 'answer': '2x = 8'},
                    {'prompt': 'Divide by 2', 'answer': 'x = 4', 'accept': ['x=4']},
                ],
                'twin': 'Solve 3x + 1 = 10',
            },
            'fading': {
                'example': '2x + 3 = 11, so 2x = 8, so x = 4.',
                'last_step': {'prompt': 'Finish: 2x = 8, so x = ___', 'answer': '4', 'accept': ['four']},
                'solo': 'Solve 5x - 2 = 18',
            },
        })
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertEqual(issues, [])
        got = parsed['lesson']
        self.assertEqual(got['board']['problem'], 'Solve 2x + 3 = 11')
        self.assertEqual(got['board']['steps'][1]['answer'], 'x = 4')
        self.assertEqual(got['board']['twin'], 'Solve 3x + 1 = 10')
        self.assertEqual(got['fading']['last_step']['answer'], '4')
        self.assertEqual(got['fading']['solo'], 'Solve 5x - 2 = 18')


if __name__ == '__main__':
    unittest.main()
