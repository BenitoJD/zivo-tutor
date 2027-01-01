#!/usr/bin/env python3
"""Unit tests for quiz pack prompt/parse/dedupe helpers (quiz_packs.py)."""
import json
import unittest

import quiz_packs

GOOD = {
    'title': 'Cell biology basics', 'topic': 'Cells',
    'items': [
        {'question': 'Which organelle makes ATP?', 'options': ['Nucleus', 'Mitochondrion', 'Ribosome', 'Golgi body'], 'answer': 1,
         'explanation': 'Mitochondria produce ATP through cellular respiration.'},
        {'question': 'Where is DNA stored in a eukaryote?', 'options': ['Cytoplasm', 'Cell wall', 'Nucleus', 'Lysosome'], 'answer': 2,
         'explanation': 'The nucleus contains the cell\'s DNA.'},
    ],
}


class QuizPackTests(unittest.TestCase):
    def test_build_prompt_bounds(self):
        prompt = quiz_packs.build_pack_prompt('Cells are the basic unit of life. ' * 5000, count=99, topic='Cells', difficulty='hard')
        self.assertIn('up to 12 multiple-choice items', prompt)
        self.assertIn('Difficulty: hard.', prompt)
        self.assertIn('Topic focus: Cells', prompt)
        self.assertIn('STUDY MATERIAL:', prompt)
        self.assertLessEqual(len(prompt), quiz_packs.MAX_SOURCE_CHARS + 800)
        p2 = quiz_packs.build_pack_prompt('', count=0, topic='', difficulty='weird')
        self.assertIn('up to 1 multiple-choice items', p2)
        self.assertIn('Difficulty: standard.', p2)
        self.assertNotIn('Topic focus', p2)
        self.assertIn('(No material provided.)', p2)
        self.assertEqual(quiz_packs.MAX_PACK_ITEMS, 12)
        self.assertNotIn('\u2014', quiz_packs.QUIZ_PACK_SYSTEM)
        self.assertNotIn('\u2013', quiz_packs.QUIZ_PACK_SYSTEM)

    def test_parse_valid_pack_and_wrappers(self):
        res = quiz_packs.parse_pack(json.dumps(GOOD), default_title='Fallback', default_topic='General')
        self.assertEqual(res['title'], 'Cell biology basics')
        self.assertEqual(res['topic'], 'Cells')
        self.assertEqual(len(res['items']), 2)
        self.assertEqual(res['items'][0]['topic'], 'Cells')
        for got, raw in zip(res['items'], GOOD['items']):
            self.assertEqual(got['options'][got['answer']], raw['options'][raw['answer']])
        self.assertEqual(res['dropped'], 0)
        self.assertEqual(res['errors'], [])
        # Raw list + fenced JSON + wrapper text + alternative questions key.
        wrapped = '```json\n' + json.dumps({'questions': GOOD['items']}) + '\n```'
        r2 = quiz_packs.parse_pack('Here is the pack:\n' + wrapped + '\nEnjoy!', default_title='T', default_topic='General')
        self.assertEqual(len(r2['items']), 2)
        self.assertEqual(r2['title'], 'T')
        self.assertEqual(r2['items'][0]['topic'], 'General')
        r3 = quiz_packs.parse_pack(GOOD['items'])
        self.assertEqual(len(r3['items']), 2)
        r4 = quiz_packs.parse_pack({'title': 'Only title'})
        self.assertEqual(r4['items'], [])
        self.assertTrue(r4['errors'])

    def test_parse_drops_invalid_and_duplicates_and_caps(self):
        raw_items = [
            GOOD['items'][0],
            GOOD['items'][0],  # duplicate
            {'question': 'Bad options', 'options': ['a', 'b'], 'answer': 0, 'explanation': 'x'},
            {'question': 'Bad answer', 'options': ['a', 'b', 'c', 'd'], 'answer': 9, 'explanation': 'x'},
            {'question': 'No explanation', 'options': ['a', 'b', 'c', 'd'], 'answer': 0},
            'not a dict',
            GOOD['items'][1],
        ]
        res = quiz_packs.parse_pack({'title': 'T', 'items': raw_items})
        self.assertEqual(len(res['items']), 2)
        self.assertEqual(res['dropped'], 5)
        self.assertEqual(res['raw_items'], 7)
        self.assertTrue(res['errors'])
        # Duplicate detection normalizes case/punctuation.
        near = {'question': 'which organelle makes atp', 'options': ['NUCLEUS', 'mitochondrion', 'ribosome', 'golgi body'], 'answer': 1, 'explanation': 'x'}
        r2 = quiz_packs.parse_pack([GOOD['items'][0], near])
        self.assertEqual(len(r2['items']), 1)
        # Cap max_items and hard max 12.
        many = [{'question': 'Question %d?' % i, 'options': ['a%d' % i, 'b%d' % i, 'c%d' % i, 'd%d' % i], 'answer': i % 4, 'explanation': 'Because %d.' % i} for i in range(20)]
        capped = quiz_packs.parse_pack({'items': many}, max_items=3)
        self.assertEqual(len(capped['items']), 3)
        self.assertEqual(capped['dropped'], 17)
        hard = quiz_packs.parse_pack({'items': many}, max_items=99)
        self.assertEqual(len(hard['items']), 12)
        # Invalid raw reply types.
        self.assertEqual(quiz_packs.parse_pack('not json')[0] if False else quiz_packs.parse_pack('not json')['items'], [])
        self.assertEqual(quiz_packs.parse_pack(None)['items'], [])
        self.assertEqual(quiz_packs.parse_pack(42)['items'], [])

    def test_fingerprint_and_dedupe(self):
        fp1 = quiz_packs.fingerprint(GOOD['items'][0])
        fp2 = quiz_packs.fingerprint({'question': '  which organelle makes ATP?! ', 'options': ['nucleus', 'Mitochondrion', 'ribosome', 'golgi body']})
        self.assertEqual(fp1, fp2)
        self.assertEqual(len(fp1), 64)
        # Option order doesn't change fingerprint (sorted).
        self.assertNotEqual(fp1, quiz_packs.fingerprint(GOOD['items'][1]))
        self.assertEqual(quiz_packs.fingerprint({}), quiz_packs.fingerprint({'question': '', 'options': []}))
        new, dupes = quiz_packs.dedupe_against([GOOD['items'][0], GOOD['items'][1]], [fp1])
        self.assertEqual(len(new), 1)
        self.assertEqual(dupes, 1)
        self.assertEqual(new[0]['question'], GOOD['items'][1]['question'])
        new2, d2 = quiz_packs.dedupe_against([GOOD['items'][0], GOOD['items'][0]], [])
        self.assertEqual(len(new2), 1); self.assertEqual(d2, 1)
        new3, d3 = quiz_packs.dedupe_against([], ['x'])
        self.assertEqual((new3, d3), ([], 0))
        new4, d4 = quiz_packs.dedupe_against(['bad', None], [])
        self.assertEqual((new4, d4), ([], 0))

    def test_parse_pack_can_randomize_option_order_for_generated_packs(self):
        res = quiz_packs.parse_pack(GOOD, shuffle=True)
        self.assertEqual(len(res['items']), 2)
        for got, expected in zip(res['items'], GOOD['items']):
            self.assertEqual(got['question'], expected['question'])
            self.assertEqual(sorted(got['options']), sorted(expected['options']))
            self.assertEqual(got['options'][got['answer']], expected['options'][expected['answer']])

    def test_parse_pack_randomizes_by_default_across_positions_and_keeps_fixed_formats(self):
        base = {'question': 'Which value is two?', 'options': ['One', 'Two', 'Three', 'Four'],
                'answer': 1, 'explanation': 'Two is the second number while the others differ.'}
        counts = [0, 0, 0, 0]
        for _ in range(160):
            item = quiz_packs.parse_pack({'items': [base]})['items'][0]
            self.assertEqual(item['options'][item['answer']], 'Two')
            counts[item['answer']] += 1
        self.assertEqual([c > 0 for c in counts], [True, True, True, True], counts)
        five = {'question': 'Pick the fifth label.', 'options': ['A', 'B', 'C', 'D', 'E'],
                'answer': 4, 'explanation': 'E is the fifth label while A to D are earlier labels.',
                'question_format': 'single_best'}
        for _ in range(120):
            item = quiz_packs.parse_pack({'items': [five]})['items'][0]
            self.assertEqual(item['options'][item['answer']], 'E')
        fixed = {'question': 'Consider the following statements:\n1. Two is even.\n2. Three is even.\nWhich statement is correct?',
                 'options': ['1 only', '2 only', 'Both 1 and 2', 'Neither 1 nor 2'],
                 'answer': 0, 'explanation': 'Statement 1 is correct because two is even, while statement 2 is wrong because three is odd.',
                 'question_format': 'statement_based'}
        for _ in range(5):
            item = quiz_packs.parse_pack({'items': [fixed]})['items'][0]
            self.assertEqual(item['options'], fixed['options'])
            self.assertEqual(item['answer'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
