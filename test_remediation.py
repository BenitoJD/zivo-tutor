#!/usr/bin/env python3
"""Unit tests for wrong-answer remediation helpers (remediation.py)."""
import json
import unittest

import remediation

QUIZ = {
    'question': 'Which structure removes the most recently added item first?',
    'options': ['Queue', 'Stack', 'Tree', 'Graph'],
    'answer': 1,
    'explanation': 'A stack is last in, first out, so the newest item leaves first.',
}


class HintGuardTests(unittest.TestCase):
    def test_clean_hints_pass(self):
        good = 'Think about what happens when you add a new plate to the top of a pile.'
        self.assertEqual(remediation.clean_hint(good, QUIZ, 1), good)
        self.assertEqual(remediation.safe_hint(good, QUIZ, 1), good)
        parsed = remediation.parse_hint(json.dumps({'hint': good}), QUIZ, 1)
        self.assertTrue(parsed['safe']); self.assertFalse(parsed['fallback'])
        self.assertEqual(parsed['hint'], good)
        # Short but usable after cleanup
        parsed2 = remediation.parse_hint('```json\n{"hint": "Hint: Focus on the order items leave in."}\n```', QUIZ, 1)
        self.assertTrue(parsed2['safe'])
        self.assertEqual(parsed2['hint'], 'Focus on the order items leave in.')

    def test_leak_guard_blocks_answer_letter_explanation_and_short_options(self):
        leaks = [
            'The answer is Stack because it removes the newest item.',
            'Pick option B.',
            'Option b is the right one.',
            'The correct answer is b.',
            'It is simply: Stack.',
            'A stack is last in, first out, so the newest item leaves first.',
            'Remember it is last in, first out, so the newest item leaves first.',
            'Choose B please.',
        ]
        for leak in leaks:
            self.assertIsNone(remediation.clean_hint(leak, QUIZ, 2), leak)
            parsed = remediation.parse_hint(json.dumps({'hint': leak}), QUIZ, 2)
            self.assertTrue(parsed['fallback'], leak)
            self.assertFalse(parsed['safe'], leak)
            self.assertTrue(parsed['hint'], leak)
            self.assertNotIn('stack', parsed['hint'].lower(), leak)
            self.assertNotEqual(parsed['hint'].lower(), leak.lower(), leak)
        # Correct option "B" alone is not a leak when embedded in ordinary words? still blocked as letter guidance.
        quiz_tf = {'question': 'Is the sky blue?', 'options': ['True', 'False'], 'answer': 0, 'explanation': 'Rayleigh scattering makes the sky look blue.'}
        self.assertIsNone(remediation.clean_hint('The answer is True.', quiz_tf, 1))
        # Generic short option words like "Up" are only leaks when quoted as option; long text with "up" is fine.
        quiz_up = {'question': 'Which direction?', 'options': ['Up', 'Down'], 'answer': 0, 'explanation': 'The ball goes up because of lift.'}
        ok = remediation.clean_hint('Look at which way the moving air pushes the wing.', quiz_up, 1)
        self.assertIsNotNone(ok)

    def test_clean_hint_limits_and_cleanup(self):
        long = 'word ' * 100
        self.assertIsNone(remediation.clean_hint(long, QUIZ, 1))
        self.assertIsNone(remediation.clean_hint('', QUIZ, 1))
        self.assertIsNone(remediation.clean_hint('   ', QUIZ, 1))
        self.assertIsNone(remediation.clean_hint('short', QUIZ, 1))
        self.assertEqual(remediation.clean_hint('Focus - on the order-items leave in.', QUIZ, 1), 'Focus - on the order-items leave in.')
        self.assertEqual(remediation.clean_hint('```\nPair the question with the everyday example.\n```', QUIZ, 1), 'Pair the question with the everyday example.')
        self.assertIn('hint', remediation.hint_prompt(QUIZ, 1).lower())
        self.assertEqual(remediation.safe_hint('', QUIZ, 1), remediation.fallback_hint(QUIZ, 1))
        self.assertEqual(remediation.safe_hint(None, QUIZ, 99), remediation.fallback_hint(QUIZ, 4))

    def test_fallback_hints_are_safe_and_distinct(self):
        hints = [remediation.fallback_hint(QUIZ, r) for r in range(1, 5)]
        self.assertEqual(len(set(hints)), 4)
        for h in hints:
            self.assertIsNotNone(remediation.clean_hint(h, QUIZ, 1))
            self.assertLessEqual(len(h), 240)
        self.assertEqual(remediation.fallback_hint(QUIZ, 0), remediation.fallback_hint(QUIZ, 1))
        self.assertEqual(remediation.fallback_hint(QUIZ, 10), remediation.fallback_hint(QUIZ, 4))

    def test_parse_hint_variants(self):
        parsed = remediation.parse_hint('{"hint": "Think about the top of a pile of plates when you add a new one."}', QUIZ, 1)
        self.assertEqual(parsed['hint'], 'Think about the top of a pile of plates when you add a new one.')
        parsed = remediation.parse_hint('Here you go:\n{"hint": "Consider which item leaves first when you add one more."}\nThanks', QUIZ, 1)
        self.assertTrue(parsed['safe'])
        parsed = remediation.parse_hint('Focus on which item must leave first in this situation.', QUIZ, 2)
        self.assertTrue(parsed['safe'])
        parsed = remediation.parse_hint('{"not_hint": 1}', QUIZ, 2)
        self.assertTrue(parsed['fallback'])
        parsed = remediation.parse_hint('', QUIZ, 3)
        self.assertTrue(parsed['fallback'])
        parsed = remediation.parse_hint('{"hint": 42}', QUIZ, 3)
        self.assertTrue(parsed['fallback'])

    def test_hint_prompt_never_includes_answer_or_explanation(self):
        prompt = remediation.hint_prompt(QUIZ, 2, wrong_pick=0, prior_hints=['Look at the order items leave in.'])
        self.assertIn('Which structure removes the most recently added item first?', prompt)
        self.assertIn('A. Queue', prompt)
        self.assertIn('B. Stack', prompt)
        self.assertIn('rung 2 of 4', prompt)
        self.assertIn('option A', prompt)
        self.assertNotIn('Correct answer', prompt)
        self.assertNotIn('Stored explanation', prompt)
        self.assertNotIn('last in, first out', prompt)
        self.assertIn('Look at the order items leave in.', prompt)
        self.assertNotIn('\u2014', prompt)
        self.assertNotIn('\u2013', prompt)
        self.assertIn('"hint"', prompt)


class ConfidenceAndRemediationTests(unittest.TestCase):
    def test_confidence_helpers(self):
        self.assertEqual(remediation.clean_confidence('sure'), 'sure')
        self.assertEqual(remediation.clean_confidence('Not sure'), 'unsure')
        self.assertEqual(remediation.clean_confidence('GUESS!'), 'guess')
        self.assertIsNone(remediation.clean_confidence(''))
        self.assertIsNone(remediation.clean_confidence(None))
        self.assertIsNone(remediation.clean_confidence(True))
        self.assertIsNone(remediation.clean_confidence('very sure'))
        self.assertEqual(remediation.confidence_label('unsure'), 'Not sure')
        self.assertEqual(remediation.confidence_label('bad'), '')
        self.assertEqual(remediation.confidence_note('sure', 2), 'confidence: sure, hints used: 2')
        self.assertEqual(remediation.confidence_note(None, 0), '')
        self.assertEqual(remediation.confidence_note('guess', 9), 'confidence: guess, hints used: 4')

    def test_remediation_prompt_contains_context_and_rules(self):
        result = {
            'session_id': 's1', 'message_id': 4, 'answer': 0, 'correct': False, 'correct_answer': 1,
            'question': QUIZ['question'], 'options': QUIZ['options'], 'explanation': QUIZ['explanation'],
            'selected_text': 'Queue', 'correct_text': 'Stack',
        }
        block = remediation.remediation_prompt(result, confidence='guess', hints_used=2)
        self.assertTrue(block.startswith('[Quick-check remediation.'))
        self.assertIn('Question: Which structure removes', block)
        self.assertIn('A. Queue <- learner\'s wrong choice', block)
        self.assertIn('Correct choice: B. Stack', block)
        self.assertIn('Stored explanation: A stack is last in, first out', block)
        self.assertIn('ONE new QUIZ block', block)
        self.assertIn('Attempt metadata: confidence: guess, hints used: 2', block)
        self.assertIn('different wording, numbers or scenario', block)
        self.assertLessEqual(len(block), 1500)
        # Falls back to nested quiz when top-level fields are absent, and tolerates missing values.
        block2 = remediation.remediation_prompt({'quiz': QUIZ}, None, 0)
        self.assertIn('Correct choice: B. Stack', block2)
        self.assertNotIn('Attempt metadata', block2)
        block3 = remediation.remediation_prompt({}, None, 0)
        self.assertTrue(block3.startswith('[Quick-check remediation.'))
        long_result = dict(result, explanation='x' * 3000, question='q' * 2000)
        self.assertLessEqual(len(remediation.remediation_prompt(long_result)), 1500)
        self.assertIn('hint rung 2 of 4', remediation.hint_metadata(result, 2))
        self.assertEqual(remediation.HINT_RUNGS, 4)


if __name__ == '__main__':
    unittest.main(verbosity=2)
