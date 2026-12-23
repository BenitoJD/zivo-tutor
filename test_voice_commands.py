#!/usr/bin/env python3
"""Unit tests for the closed-grammar local voice commands (voice_commands.py)."""
import unittest

import voice_commands


class VoiceCommandTests(unittest.TestCase):
    def parse(self, text):
        return voice_commands.parse_voice_command(text)

    def test_playback_controls(self):
        cases = {
            'stop': 'stop', 'Stop!': 'stop', 'zivo stop': 'stop', 'Zivo, stop please.': 'stop',
            'pause': 'pause', 'resume': 'resume', 'continue': 'resume',
            'repeat that': 'repeat', 'say that again': 'repeat', 'zivo repeat that': 'repeat',
            'slower': 'speed_down', 'slow down please': 'speed_down',
            'faster': 'speed_up', 'speed up': 'speed_up',
            'normal speed': 'speed_reset', 'reset speed': 'speed_reset',
        }
        for text, action in cases.items():
            res = self.parse(text)
            self.assertTrue(res['matched'], text)
            self.assertEqual(res['action'], action, text)
            self.assertTrue(res['say'] or action in ('stop',), text)

    def test_voice_and_handsfree_toggles(self):
        self.assertEqual(self.parse('voice off')['action'], 'voice_off')
        self.assertEqual(self.parse('Turn quiet mode on')['action'], 'voice_off')
        self.assertEqual(self.parse('voice on')['action'], 'voice_on')
        self.assertEqual(self.parse('quiet mode off')['action'], 'voice_on')
        self.assertEqual(self.parse('mute')['action'], 'mute')
        self.assertEqual(self.parse('unmute')['action'], 'unmute')
        self.assertEqual(self.parse('hands free on')['action'], 'handsfree_on')
        self.assertEqual(self.parse('turn off hands free mode')['action'], 'handsfree_off')

    def test_themes_and_navigation(self):
        cases = {
            'dark mode': 'theme_dark', 'switch to dark theme': 'theme_dark', 'zivo dark mode': 'theme_dark',
            'light mode': 'theme_light', 'switch to light': 'theme_light',
            'auto mode': 'theme_auto', 'follow my mac': 'theme_auto',
            'open review': 'open_review', 'start review': 'open_review', 'review room': 'open_review',
            'study library': 'open_library', 'open progress': 'open_progress',
            'settings': 'open_settings', 'open settings': 'open_settings',
            'keyboard shortcuts': 'open_shortcuts', 'writing coach': 'open_writing',
            'speaking lab': 'open_speaking', 'go to tutor': 'open_tutor', 'go home': 'open_tutor',
        }
        for text, action in cases.items():
            res = self.parse(text)
            self.assertTrue(res['matched'], text)
            self.assertEqual(res['action'], action, text)
        self.assertEqual(self.parse('start review')['args'].get('practice_all'), True)

    def test_new_chat_and_quiz_reading(self):
        self.assertEqual(self.parse('new chat')['action'], 'new_chat')
        self.assertEqual(self.parse('Hey Zivo, new conversation please')['action'], 'new_chat')
        self.assertEqual(self.parse('read the quiz')['action'], 'read_quiz')
        self.assertEqual(self.parse('read the question')['action'], 'read_quiz')
        self.assertEqual(self.parse('read the options')['action'], 'read_quiz')
        self.assertEqual(self.parse('show answer')['action'], 'reveal_card')
        self.assertEqual(self.parse('reveal')['action'], 'reveal_card')
        self.assertEqual(self.parse('read the answer')['action'], 'read_answer')

    def test_option_selection(self):
        for text, idx, letter in [('option a', 0, 'A'), ('Option B.', 1, 'B'), ('zivo option c', 2, 'C'),
                                  ('choose d', 3, 'D'), ('answer is 2', 1, 'B'), ('letter bee', 1, 'B'),
                                  ('option three', 2, 'C'), ('second', 1, 'B'), ('pick one', 0, 'A'),
                                  ('b', 1, 'B'), ('zivo, answer b please', 1, 'B')]:
            res = self.parse(text)
            self.assertTrue(res['matched'], text)
            self.assertEqual(res['action'], 'answer_option', text)
            self.assertEqual(res['args']['option'], idx, text)
            self.assertEqual(res['args']['letter'], letter, text)

    def test_speed_numbers(self):
        self.assertEqual(self.parse('speed 1.5')['args'], {'speed': 1.5})
        self.assertEqual(self.parse('voice speed 0.75')['args'], {'speed': 0.75})
        self.assertEqual(self.parse('speed half')['args'], {'speed': 0.5})
        self.assertEqual(self.parse('speed double')['args'], {'speed': 2.0})
        self.assertEqual(self.parse('speed 1.5')['action'], 'set_speed')

    def test_normal_speech_falls_through_to_pi(self):
        for text in ['Explain why the sky is blue', 'stop the loop in this Python code',
                     'What does option B mean in this question?', 'Why is light important for plants?',
                     'How do I repeat a function in JavaScript?', 'Tell me about dark matter',
                     'settings for a binary search tree', 'review my essay about volcanoes',
                     '', '   ', None]:
            res = self.parse(text)
            self.assertFalse(res['matched'], text)
            self.assertEqual(res['action'], '', text)
            self.assertEqual(res['args'], {}, text)
            self.assertEqual(res['echo'], '' if text is None else str(text).strip(), text)
            self.assertFalse(voice_commands.is_voice_command(text), text)

    def test_actions_are_declared(self):
        for text in ['stop', 'repeat that', 'new chat', 'option b', 'dark mode', 'speed 1.5',
                     'voice off', 'hands free on', 'open review', 'open library', 'go home',
                     'read the quiz', 'show answer', 'mute']:
            res = self.parse(text)
            self.assertIn(res['action'], voice_commands.ACTIONS, text)

    def test_all_commands_echo_original_text(self):
        res = self.parse('Zivo, dark mode please.')
        self.assertEqual(res['echo'], 'Zivo, dark mode please.')
        self.assertEqual(res['action'], 'theme_dark')
        self.assertEqual(res['say'], 'Dark mode.')


if __name__ == '__main__':
    unittest.main(verbosity=2)
