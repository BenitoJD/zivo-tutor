#!/usr/bin/env python3
"""Unit tests for the Writing coach prompt, bounded selection and strict parser."""
import json
import unittest

import writing_coach as wc


def row(mid, text, session='s1', title='Chat', created='2026-12-18T04:00:00'):
    return {'id': mid, 'session_id': session, 'session_title': title,
            'content': text, 'created_at': created}


class SelectionTests(unittest.TestCase):
    def test_select_messages_orders_skips_blank_and_fingerprints(self):
        rows = [
            row(3, '  I has went to the store.  ', session='b', title='Shopping'),
            row(2, '   ', session='a'),
            row(1, 'Why is the sky blue?', session='a', title='Sky'),
        ]
        out = wc.select_messages(rows, total=7)
        self.assertEqual([m['id'] for m in out['messages']], [3, 1])
        self.assertEqual(out['messages'][0]['text'], 'I has went to the store.')
        self.assertEqual(out['messages'][0]['session_title'], 'Shopping')
        self.assertFalse(out['messages'][0]['truncated'])
        self.assertEqual(out['total_messages'], 7)
        self.assertTrue(out['has_more'])
        self.assertTrue(out['fingerprint'].startswith('writing-'))
        self.assertEqual(out, wc.select_messages(list(rows), total=7))
        # Content edits, ordering changes and total counts change the cache key.
        edited = [dict(rows[0], content='I went to the store.'), rows[1], rows[2]]
        self.assertNotEqual(wc.select_messages(edited, total=7)['fingerprint'], out['fingerprint'])
        # Empty or blank-only input yields no review target.
        empty = wc.select_messages([row(9, '')], total=0)
        self.assertEqual(empty['messages'], [])
        self.assertEqual(empty['fingerprint'], '')
        self.assertEqual(empty['total_messages'], 0)
        self.assertFalse(empty['has_more'])

    def test_select_messages_caps_count_text_and_total_budget(self):
        many = [row(100 + i, 'Message number %d with enough words to count.' % i) for i in range(40)]
        out = wc.select_messages(many, total=40)
        self.assertEqual(len(out['messages']), wc.MAX_MESSAGES)
        self.assertEqual([m['id'] for m in out['messages']], [100 + i for i in range(wc.MAX_MESSAGES)])
        self.assertEqual(out['total_messages'], 40)
        self.assertTrue(out['has_more'])

        long_text = ('word ' * 1000) + 'tail-marker'
        big = [row(200, long_text)]
        capped = wc.select_messages(big, total=1)
        self.assertLessEqual(len(capped['messages'][0]['text']), wc.MAX_MESSAGE_CHARS)
        self.assertGreater(len(capped['messages'][0]['text']), wc.MAX_MESSAGE_CHARS - 5)
        self.assertTrue(capped['messages'][0]['truncated'])
        self.assertFalse(capped['has_more'])

        huge = [row(300 + i, ('A' * (wc.MAX_MESSAGE_CHARS - 20)) + ('x' * (i + 1))) for i in range(10)]
        budget = wc.select_messages(huge, total=10)
        self.assertLessEqual(sum(len(m['text']) for m in budget['messages']), wc.MAX_TOTAL_CHARS)
        self.assertEqual(len(budget['messages']), 6)
        self.assertTrue(budget['has_more'])
        self.assertEqual(budget['total_messages'], 10)

        # A tiny remaining budget stops cleanly instead of appending an unusable sliver.
        near = [row(401, 'A' * wc.MAX_MESSAGE_CHARS), row(402, 'B' * wc.MAX_MESSAGE_CHARS),
                row(403, 'C' * wc.MAX_MESSAGE_CHARS), row(404, 'D' * wc.MAX_MESSAGE_CHARS),
                row(405, 'E' * wc.MAX_MESSAGE_CHARS), row(406, 'F' * (wc.MAX_MESSAGE_CHARS - 30)),
                row(407, 'G' * 100)]
        near_out = wc.select_messages(near, total=7)
        self.assertEqual([m['id'] for m in near_out['messages']], [401, 402, 403, 404, 405, 406])
        self.assertTrue(near_out['has_more'])


class PromptAndParseTests(unittest.TestCase):
    def messages(self):
        return wc.select_messages([
            row(12, 'I has went to the store and buyed apples.', title='Groceries'),
            row(11, 'Why does ice float on water?', title='Science'),
        ], total=2)['messages']

    def test_system_prompt_and_user_prompt_carry_contract(self):
        sys = wc.WRITING_SYSTEM
        for needle in ('writing coach', 'message_id', 'corrected', 'improved', 'mistakes', 'tips',
                       'overall', 'Never use em dashes or en dashes', 'strict JSON object', 'grammar'):
            self.assertIn(needle, sys, needle)
        self.assertNotIn('\u2014', sys)
        self.assertNotIn('\u2013', sys)
        prompt = wc.build_prompt(self.messages())
        self.assertIn('"message_id": 12', prompt)
        self.assertIn('I has went to the store and buyed apples.', prompt)
        self.assertIn('Why does ice float on water?', prompt)
        self.assertIn('newest first', prompt.lower())
        self.assertNotIn('\u2014', prompt)

    def test_parse_review_cleans_bounds_and_orders_items(self):
        msgs = self.messages() + wc.select_messages([row(10, 'Thanks!', title='Small talk')], total=1)['messages']
        raw = 'Here is the review you asked for:\n```json\n' + json.dumps({
            'overall': 'You explain ideas clearly\u2014now practice verb tense.',
            'items': [
                {'message_id': '10', 'corrected': 'Thanks!', 'improved': 'Thank you!',
                 'mistakes': [], 'tips': ['Name what you found useful.']},
                {'message_id': 12, 'corrected': 'I went to the store and bought apples\u2014fresh ones.',
                 'improved': 'I went to the store and bought fresh apples.',
                 'mistakes': [
                     {'wrong': 'I has went', 'right': 'I went', 'why': 'Use the past tense of go (went), not has went.'},
                     {'wrong': 'buyed', 'right': 'bought', 'why': 'Buy is an irregular verb; its past tense is bought.'},
                     {'wrong': 'I has went', 'right': 'I went', 'why': 'Duplicate should be dropped.'},
                     {'wrong': '', 'right': 'x', 'why': 'Incomplete should be dropped.'},
                     {'wrong': 'a', 'right': 'b', 'why': 'c'}, {'wrong': 'd', 'right': 'e', 'why': 'f'},
                     {'wrong': 'g', 'right': 'h', 'why': 'i'}, {'wrong': 'j', 'right': 'k', 'why': 'l'},
                     {'wrong': 'm', 'right': 'n', 'why': 'o'}],
                 'tips': ['Keep sentences short.', 'Use past tense for finished actions.', 'Keep sentences short.',
                          'Read it aloud.', 'Extra tip should be dropped.']},
                {'message_id': 12, 'corrected': 'Duplicate id must be ignored.', 'improved': 'Nope', 'mistakes': [], 'tips': []},
                {'message_id': 999, 'corrected': 'Unknown id must be ignored.', 'improved': '', 'mistakes': [], 'tips': []},
                {'message_id': True, 'corrected': 'Bool id must be ignored.', 'improved': '', 'mistakes': [], 'tips': []},
                {'message_id': 11, 'corrected': '', 'improved': '', 'mistakes': [], 'tips': []},
                'bad item',
            ],
        }, ensure_ascii=False) + '\n```'
        out = wc.parse_review(raw, msgs)
        self.assertEqual(out['overall'], 'You explain ideas clearly - now practice verb tense.')
        self.assertEqual([i['message_id'] for i in out['items']], [12, 11, 10])
        first, second, third = out['items']
        self.assertTrue(first['reviewed'])
        self.assertEqual(first['original'], 'I has went to the store and buyed apples.')
        self.assertEqual(first['corrected'], 'I went to the store and bought apples - fresh ones.')
        self.assertIn('bought', first['improved'])
        self.assertEqual(len(first['mistakes']), wc.MAX_MISTAKES_PER_ITEM)
        self.assertEqual(first['mistakes'][0], {'wrong': 'I has went', 'right': 'I went',
                                                'why': 'Use the past tense of go (went), not has went.'})
        self.assertEqual(len(first['tips']), wc.MAX_TIPS_PER_ITEM)
        self.assertEqual(first['tips'][0], 'Keep sentences short.')
        # Missing/empty items stay visible as unreviewed originals rather than vanishing.
        self.assertFalse(second['reviewed'])
        self.assertEqual(second['original'], 'Why does ice float on water?')
        self.assertEqual(second['corrected'], 'Why does ice float on water?')
        self.assertEqual(second['mistakes'], [])
        self.assertTrue(third['reviewed'])
        self.assertEqual(third['improved'], 'Thank you!')
        self.assertEqual(third['tips'], ['Name what you found useful.'])

    def test_parse_review_accepts_plain_json_and_fallbacks(self):
        msgs = self.messages()
        plain = json.dumps({'overall': '', 'items': [
            {'message_id': 12, 'corrected': 'I went to the store and bought apples.',
             'improved': 'I went to the store and bought apples.', 'mistakes': [], 'tips': []},
            {'message_id': 11, 'improved': 'Why does ice float?',
             'mistakes': [{'wrong': 'x', 'right': 'y', 'why': 'z'}], 'tips': []},
        ]})
        out = wc.parse_review(plain, msgs)
        self.assertEqual(out['overall'], wc.FALLBACK_OVERALL)
        self.assertEqual(out['items'][0]['original'], 'I has went to the store and buyed apples.')
        self.assertEqual(out['items'][0]['corrected'], 'I went to the store and bought apples.')
        self.assertEqual(out['items'][1]['corrected'], 'Why does ice float on water?')
        self.assertEqual(out['items'][1]['improved'], 'Why does ice float?')
        # HTML-looking learner text stays as plain text for the UI to display with textContent.
        html_msgs = wc.select_messages([row(50, '<img src=x onerror=alert(1)> I has a pen.')], total=1)['messages']
        html_out = wc.parse_review(json.dumps({'overall': 'Good start.', 'items': [
            {'message_id': 50, 'corrected': '<img src=x onerror=alert(1)> I have a pen.', 'improved': 'I have a pen.',
             'mistakes': [{'wrong': '<b>I has</b>', 'right': 'I have', 'why': 'Use have with I.'}], 'tips': []}
        ]}), html_msgs)
        self.assertEqual(html_out['items'][0]['original'], '<img src=x onerror=alert(1)> I has a pen.')
        self.assertIn('<img', html_out['items'][0]['corrected'])

    def test_parse_review_rejects_malformed_or_unusable_output(self):
        msgs = self.messages()
        bad = [
            '',
            'not json at all',
            '[]',
            '{"overall": "x", "items": "nope"}',
            '{"overall": "x", "items": []}',
            '{"overall": "x", "items": [{"message_id": 999, "corrected": "x"}]}',
            '{"overall": "x", "items": [{"message_id": 12}]}',
            '{"overall": "x", "items": [{"message_id": 12, "corrected": "   "}]}',
            '{"overall": "x", "items": [',
        ]
        for raw in bad:
            with self.assertRaises(ValueError, msg=raw):
                wc.parse_review(raw, msgs)
        with self.assertRaises(ValueError):
            wc.parse_review('{"overall":"x","items":[]}', [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
