#!/usr/bin/env python3
"""Unit + mocked-handler tests for diagrams as a normal chat output."""
import json
import os
import unittest
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db
import learning_blocks
import tutor_app


class _FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _turn(raw_reply):
    return {'text': raw_reply, 'seconds': 1.1, 'first_sec': 0.4, 'usage': {}, 'cache': None}


EXPLANATION_Q = 'Explain how a bill becomes a law.'
EXPLANATION_A = (
    'A bill is drafted, reviewed in committees, debated and voted on in both chambers, '
    'then sent to the president to sign or veto. Congress can override a veto with a two thirds majority.'
)


class PromptGuidanceTests(unittest.TestCase):
    def test_system_prompt_keeps_visuals_optional_until_truly_needed(self):
        sys = tutor_app.SYSTEM.lower()
        self.assertIn('plain text is the default answer', sys)
        self.assertIn('only when the learner explicitly asks', sys)
        self.assertIn('when an inherently visual idea', sys)
        self.assertIn('never add a diagram, flowchart', sys)
        self.assertIn('most replies should contain no visual or study block', sys)
        for old in ('visual-first', 'diagram is a normal part of your answer',
                    'even if the learner never asked for a diagram',
                    'main part of every substantive answer', 'normal first choice',
                    'not a last resort'):
            self.assertNotIn(old, sys)
        # The visual-coherence contract still holds.
        self.assertIn('never refer to a picture', sys)
        self.assertIn('the picture we just built', sys)

    def test_system_prompt_teaches_zoom_out_bridge_with_guardrail(self):
        sys = tutor_app.SYSTEM.lower()
        for phrase in ('zoom-out bridge', 'small unit', 'much larger system', 'explicit analogy',
                       'compare or mindmap block', 'where the analogy breaks', 'brainstorm question',
                       'open invitation, not a quiz or check question', 'when a quiz block follows',
                       'cosmic or superhuman intelligence', 'imaginative analogy', 'never an established fact',
                       'substantive explanations'):
            self.assertIn(phrase, sys, phrase)
        self.assertNotIn(chr(0x2014), tutor_app.SYSTEM)

    def test_block_instructions_keep_visuals_optional_and_keep_protocol(self):
        text = learning_blocks.block_instructions()
        low = text.lower()
        for phrase in (
            'visuals are optional, not default',
            'most replies should be plain, clear text',
            'explicitly asks for a diagram',
            'never force a visual into every substantive answer',
            'occasional aid, not a normal or default part',
            'never mention or imply a picture',
            'matches the picture',
            'at most one',
            'foreignobject',
            'stand on its own',
            'do not repeat',
            'no scripts',
        ):
            self.assertIn(phrase, low, phrase)
        for old in ('diagrams are a normal output', 'normal first choice',
                    'not a last resort', 'even when the learner never asked for a diagram',
                    'include at least one visual learning block'):
            self.assertNotIn(old, low)
        self.assertNotIn('\u2014', text)
        self.assertNotIn('\u2013', text)


class OpportunityTests(unittest.TestCase):
    def test_explicit_visual_requests_qualify_with_text_only_answers(self):
        cases = (
            'Draw a diagram showing photosynthesis.',
            'Can you sketch how a bill becomes a law?',
            'Visualize the water cycle.',
            'Give me a chart of mitosis vs meiosis.',
            'Show me a flowchart of binary search.',
        )
        for q in cases:
            with self.subTest(q=q):
                self.assertTrue(tutor_app.should_illustrate_reply(q, EXPLANATION_A), q)

    def test_normal_explanations_do_not_auto_queue_diagrams(self):
        cases = (
            'Explain how photosynthesis works.',
            'How does a bill become a law?',
            'Why does ice float on water?',
            'What is the difference between mitosis and meiosis?',
            'Teach me about the water cycle.',
            'Can you show me how binary search works?',
            'I want to learn about how India became a republic.',
            'How do plants grow?',
        )
        for q in cases:
            with self.subTest(q=q):
                self.assertFalse(tutor_app.should_illustrate_reply(q, EXPLANATION_A), q)

    def test_non_explanations_and_short_or_unclear_replies_do_not_qualify(self):
        self.assertFalse(tutor_app.should_illustrate_reply('Quiz me on the Big Bang.', EXPLANATION_A))
        self.assertFalse(tutor_app.should_illustrate_reply('hello', EXPLANATION_A))
        self.assertFalse(tutor_app.should_illustrate_reply('What is the capital of France?', EXPLANATION_A))
        self.assertFalse(tutor_app.should_illustrate_reply('Why did you say that?', EXPLANATION_A))
        self.assertFalse(tutor_app.should_illustrate_reply('Can you clarify what you mean?', EXPLANATION_A))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, 'I am not sure which topic you mean?'))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, 'A bill becomes a law.'))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, EXPLANATION_A, has_diagram=True))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, EXPLANATION_A, has_diagram_marker=True))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, EXPLANATION_A, has_pictorial_block=True))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, EXPLANATION_A, has_attachments=True))
        self.assertFalse(tutor_app.should_illustrate_reply(EXPLANATION_Q, EXPLANATION_A, recent_diagram=True))


class ChatAutoDiagramTests(unittest.TestCase):
    def setUp(self):
        self.sid = 'adg-' + self._testMethodName[-50:]
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)

    def tearDown(self):
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        try:
            history_db.delete_session(self.sid)
        except Exception:
            pass

    def _call(self, question, raw_reply, *, auto='1', extra=None, patches=()):
        handler = _FakeHandler()
        data = {'session_id': self.sid, 'text': question, 'speak': False}
        if extra:
            data.update(extra)
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1', 'ZIVO_AUTO_DIAGRAM': auto}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw_reply)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)) as tts:
            for p in patches:
                p.start()
            try:
                with mock.patch.object(tutor_app, 'start_diagram_job', return_value='job-auto-1') as job:
                    tutor_app.H.api_chat(handler, data)
            finally:
                for p in reversed(patches):
                    p.stop()
        self.assertEqual(handler.sent[0], 200)
        return handler.sent[1], job, tts

    def test_text_only_explanation_stays_plain_text_without_auto_diagram(self):
        payload, job, tts = self._call(EXPLANATION_Q, EXPLANATION_A)
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['reply'], EXPLANATION_A)
        self.assertIsNone(payload['diagram'])
        self.assertIsNone(payload['diagram_job'])
        self.assertIsNone(payload['diagram_engine'])
        self.assertFalse(payload['diagram_recovery'])
        self.assertEqual(payload['visual_guard'], [])
        job.assert_not_called()
        tts.assert_not_called()

    def test_explicit_visual_request_queues_auto_diagram(self):
        question = 'Draw a diagram showing how a bill becomes a law.'
        payload, job, _ = self._call(question, EXPLANATION_A)
        self.assertTrue(payload['ok'])
        self.assertIsNone(payload['diagram'])
        self.assertEqual(payload['diagram_job'], 'job-auto-1')
        self.assertEqual(payload['diagram_engine'], 'pi-pending')
        args, kwargs = job.call_args
        self.assertEqual(args[0], question)
        self.assertEqual(args[1], EXPLANATION_A)
        self.assertFalse(kwargs.get('recovery'))
        self.assertEqual(job.call_count, 1)
        saved = history_db.get_session_with_messages(self.sid)
        assistant = [m for m in saved['messages'] if m['role'] == 'assistant'][-1]
        self.assertEqual(assistant['diagram_engine'], 'pi-pending')
        self.assertEqual(assistant['diagram_job'], 'job-auto-1')
        self.assertEqual(tutor_app.sessions[self.sid]['last_diagram_turn'], 1)

    def test_auto_diagram_flag_off_keeps_plain_text_reply(self):
        payload, job, _ = self._call(EXPLANATION_Q, EXPLANATION_A, auto='0')
        self.assertEqual(payload['reply'], EXPLANATION_A)
        self.assertIsNone(payload['diagram'])
        self.assertIsNone(payload['diagram_job'])
        self.assertIsNone(payload['diagram_engine'])
        job.assert_not_called()

    def test_pictorial_study_block_skips_duplicate_auto_diagram(self):
        study = {'blocks': [{'type': 'timeline', 'title': 'How a bill becomes law', 'events': [
            {'when': 'Draft', 'title': 'A member drafts a bill'},
            {'when': 'Vote', 'title': 'Both chambers vote'}]}]}
        raw = EXPLANATION_A + '\n\n[[STUDY]]\n' + json.dumps(study) + '\n[[/STUDY]]'
        payload, job, _ = self._call('Draw a diagram of how a bill becomes a law.', raw)
        self.assertEqual([b['type'] for b in payload['blocks']], ['timeline'])
        self.assertIsNone(payload['diagram_job'])
        self.assertIsNone(payload['diagram_engine'])
        job.assert_not_called()

    def test_daily_diagram_quota_exhaustion_keeps_reply_without_job(self):
        orig = tutor_app._quota_ok_for

        def fake_quota(handler, kind, amount=1):
            if kind == 'diagram_jobs':
                return {'ok': False, 'error': 'Daily diagram limit reached'}
            return orig(handler, kind, amount)

        with mock.patch.object(tutor_app, '_quota_ok_for', side_effect=fake_quota):
            payload, job, _ = self._call('Draw a diagram of how a bill becomes a law.', EXPLANATION_A)
        self.assertEqual(payload['reply'], EXPLANATION_A)
        self.assertIsNone(payload['diagram_job'])
        self.assertIsNone(payload['diagram_engine'])
        job.assert_not_called()

    def test_model_emitted_diagram_still_uses_the_normal_illustrator_job(self):
        good_svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Bill steps">'
                    '<title>Bill steps</title><desc>Draft, vote, sign</desc>'
                    '<rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/>'
                    '<text x="160" y="100" text-anchor="middle" font-size="18" fill="#12224a">Draft to law</text></svg>')
        raw = EXPLANATION_A + '\n\n[[DIAGRAM]]\n' + good_svg + '\n[[/DIAGRAM]]'
        payload, job, _ = self._call(EXPLANATION_Q, raw)
        self.assertIsNotNone(payload['diagram'])
        self.assertIn('<svg', payload['diagram'])
        self.assertEqual(payload['diagram_job'], 'job-auto-1')
        self.assertEqual(payload['diagram_engine'], 'pi-pending')
        job.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)
