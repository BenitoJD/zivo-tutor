#!/usr/bin/env python3
"""Unit tests for cache-safe personalization helpers (learner_style.py)."""
import unittest

import learner_style as ls


class StyleTests(unittest.TestCase):
    def test_whitelists_and_cleaners(self):
        self.assertEqual(set(ls.STYLE_CHOICES), {'reading_level', 'explanation_style', 'tone', 'answer_length', 'diagram_style'})
        for field, choices in ls.STYLE_CHOICES.items():
            for c in choices:
                self.assertEqual(ls.clean_style_value(field, c.upper()), c)
                self.assertIn(c, ls.STYLE_LABELS[field])
            self.assertEqual(ls.clean_style_value(field, ''), '')
            self.assertEqual(ls.clean_style_value(field, None), '')
            with self.assertRaises(ValueError):
                ls.clean_style_value(field, 'nonsense')
            with self.assertRaises(ValueError):
                ls.clean_style_value(field, 3)
        with self.assertRaises(ValueError):
            ls.clean_style_value('unknown', 'simple')
        self.assertEqual(ls.clean_persona(None), 'default')
        self.assertEqual(ls.clean_persona('  SOCRATIC '), 'socratic')
        with self.assertRaises(ValueError):
            ls.clean_persona('pirate')
        with self.assertRaises(ValueError):
            ls.clean_persona(3)
        self.assertEqual(ls.PERSONA_KEYS, ('default', 'socratic', 'exam', 'simple', 'teachback'))

    def test_defaults_emit_nothing(self):
        self.assertEqual(ls.style_note({}), '')
        self.assertEqual(ls.style_note({'reading_level': '', 'explanation_style': '', 'tone': '', 'answer_length': ''}), '')
        self.assertEqual(ls.style_note(None), '')
        self.assertEqual(ls.diagram_style_note({}), '')
        self.assertEqual(ls.diagram_style_note({'diagram_style': 'clean'}), '')
        self.assertTrue(ls.diagram_style_note({'diagram_style': 'cartoon'}).startswith('Diagram style: cartoon.'))
        self.assertIn('DIAGRAM block', ls.diagram_style_note({'diagram_style': 'cartoon'}))
        self.assertEqual(ls.persona_note('default'), '')
        self.assertEqual(ls.persona_note(None), '')
        self.assertEqual(ls.goal_space_note(None), '')
        self.assertEqual(ls.goal_space_note({}), '')
        self.assertEqual(ls.build_style_context({}, 'default', None), [])
        self.assertEqual(ls.persona_label('default'), 'Default Zivo')
        self.assertEqual(ls.persona_label('bad'), 'Default Zivo')

    def test_style_note_variants(self):
        profile = {'reading_level': 'simple', 'explanation_style': 'analogy', 'tone': 'warm', 'answer_length': 'brief'}
        note = ls.style_note(profile)
        self.assertTrue(note.startswith('How I learn:'))
        for phrase in ('simple everyday words', 'concrete analogy', 'warm encouraging tone', 'keep answers brief'):
            self.assertIn(phrase, note)
        self.assertIn('never override accuracy', note)
        self.assertLessEqual(len(note), 520)
        n2 = ls.style_note({'reading_level': 'expert', 'explanation_style': 'steps', 'tone': 'playful', 'answer_length': 'full'})
        for phrase in ('precise expert terminology', 'numbered steps', 'light playful tone', 'worked example'):
            self.assertIn(phrase, n2)
        n3 = ls.style_note({'reading_level': 'standard', 'explanation_style': 'direct', 'tone': 'neutral'})
        self.assertIn('clear standard explanations', n3)
        self.assertIn('get to the point', n3)
        self.assertIn('calm neutral tone', n3)
        n4 = ls.style_note({'explanation_style': 'exam', 'tone': 'direct'})
        self.assertIn('exam traps', n4); self.assertIn('direct concise tone', n4)
        n5 = ls.style_note({'explanation_style': 'socratic'})
        self.assertIn('guiding question', n5)
        zoom = ls.style_note({'reading_level': 'expert', 'explanation_style': 'zoomout', 'tone': 'playful', 'answer_length': 'full'})
        for phrase in ('zoom-out bridge', 'explicit analogy', 'larger system', '(even cosmic)', 'compare/mindmap block', 'where it breaks', 'brainstorm question in the caption', 'not a quiz', 'worked example'):
            self.assertIn(phrase, zoom, phrase)
        self.assertTrue(zoom.endswith('.'))
        self.assertLessEqual(len(zoom), 520)
        self.assertEqual(ls.STYLE_LABELS['explanation_style']['zoomout'], 'Zoom out')
        n6 = ls.style_note({'reading_level': 'bogus', 'tone': ''})
        self.assertEqual(n6, '')

    def test_persona_and_goal_space_notes(self):
        for key in ('socratic', 'exam', 'simple', 'teachback'):
            note = ls.persona_note(key)
            self.assertTrue(note.startswith('Teaching mode: '), key)
            self.assertIn(ls.persona_label(key), note)
        space = {'name': 'Physics exam', 'description': 'Master mechanics', 'target_date': '2026-12-31'}
        gn = ls.goal_space_note(space)
        self.assertIn('Goal space: Physics exam', gn)
        self.assertIn('Master mechanics', gn)
        self.assertIn('target date 2026-12-31', gn)
        self.assertIn('Tie examples and practice back', gn)
        self.assertEqual(ls.goal_space_note({'name': '  ', 'description': 'x'}), '')
        self.assertEqual(ls.goal_space_note({'name': 'Only'}), 'Goal space: Only. Tie examples and practice back to this goal when relevant.')
        lines = ls.build_style_context({'tone': 'warm'}, 'exam', {'name': 'Physics', 'target_date': '2026-12-31'})
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith('How I learn:'))
        self.assertTrue(lines[1].startswith('Teaching mode: Exam coach'))
        self.assertTrue(lines[2].startswith('Goal space: Physics'))
        for line in lines:
            self.assertNotIn('\u2014', line)
            self.assertNotIn('\u2013', line)
        cartoon_lines = ls.build_style_context({'diagram_style': 'cartoon'})
        self.assertEqual(len(cartoon_lines), 1)
        self.assertIn('Diagram style: cartoon', cartoon_lines[0])
        self.assertIn('kid-friendly cartoon storybook illustration', cartoon_lines[0])
        self.assertNotIn('\u2014', cartoon_lines[0])
        self.assertNotIn('\u2013', cartoon_lines[0])


if __name__ == '__main__':
    unittest.main(verbosity=2)
