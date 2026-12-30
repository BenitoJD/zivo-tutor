#!/usr/bin/env python3
"""Unit and API tests for the persistent Keep learning topic mastery engine."""

import json
import os
import unittest
from unittest import mock

import keep_learning
import learning_blocks
import tutor_app


def _photo_init(current='overview', statuses=None):
    st = statuses or {}
    items = [
        ('overview', 'Purpose and overall equation', 'core', 'Walk me through what photosynthesis does and its overall equation.'),
        ('structure', 'Leaf and chloroplast structure', 'core', 'Explain the parts of a leaf and chloroplast where photosynthesis happens.'),
        ('light-reactions', 'Light-dependent reactions', 'core', 'How do the light-dependent reactions make ATP and NADPH?'),
        ('calvin-cycle', 'Calvin cycle', 'core', 'Walk me through the steps of the Calvin cycle.'),
        ('limiting-factors', 'Limiting factors', 'detail', 'What factors limit the rate of photosynthesis and why?'),
        ('misconceptions', 'Common misconceptions', 'misconception', 'What misconceptions do people have about photosynthesis?'),
    ]
    return {
        'action': 'init',
        'topic': 'Photosynthesis',
        'current': current,
        'items': [
            {'id': iid, 'title': title, 'kind': kind, 'prompt': prompt, 'status': st.get(iid, 'covered' if iid == current else 'todo')}
            for iid, title, kind, prompt in items
        ],
    }


class KeepLearningEngineTests(unittest.TestCase):
    def test_social_turns_never_trigger_generic_followups(self):
        cases = [
            ('Hi, how are you?', "I'm doing well! Anything on your mind today, Terraform, a work problem, or a new topic you want to learn about?"),
            ('Hey Zivo, how is it going?', "Hey! I'm doing great and ready whenever you are. What would you like to work on today?"),
            ('Good morning!', 'Good morning! I am here to help you study anything you want today, from biology to history to math.'),
            ('Thanks so much!', 'Happy to help! Let me know what you would like to tackle next whenever you are ready to keep going.'),
        ]
        for q, r in cases:
            with self.subTest(q=q):
                self.assertTrue(keep_learning.is_social_turn(q, r))
                self.assertEqual(learning_blocks.fallback_followups(q, r), [])

        # Real learning questions stay substantive.
        self.assertFalse(keep_learning.is_social_turn(
            'photosynthesis',
            'Photosynthesis turns light energy into chemical energy inside chloroplasts using water and carbon dioxide to produce glucose and oxygen.',
        ))
        self.assertEqual(len(learning_blocks.fallback_followups(
            'photosynthesis',
            'Photosynthesis turns light energy into chemical energy inside chloroplasts using water and carbon dioxide to produce glucose and oxygen.',
        )), 3)

    def test_parse_path_block_init_update_and_malformed_stripping(self):
        init_payload = _photo_init()
        raw = (
            'Photosynthesis converts light into chemical energy.\n\n'
            '[[PATH]]\n' + json.dumps(init_payload) + '\n[[/PATH]]\n\n'
            '[[FOLLOWUP]]\n' + json.dumps({'questions': ['Explain leaf and chloroplast structure.']}) + '\n[[/FOLLOWUP]]'
        )
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertEqual(parsed['text'], 'Photosynthesis converts light into chemical energy.')
        self.assertEqual(parsed['learning_path']['action'], 'init')
        self.assertEqual(parsed['learning_path']['topic'], 'Photosynthesis')
        self.assertEqual(len(parsed['learning_path']['items']), 6)
        self.assertNotIn('[[PATH]]', parsed['text'])
        self.assertEqual(issues, [])

        # Unclosed PATH recovers without leaking JSON.
        unclosed = 'Short caption.\n[[PATH]]\n{"topic":"Photosynthesis","action":"update","current":"structure","updates":[{"id":"structure","status":"covered"}]}'
        parsed2, issues2 = learning_blocks.parse_blocks_with_issues(unclosed)
        self.assertEqual(parsed2['text'], 'Short caption.')
        self.assertEqual(parsed2['learning_path']['action'], 'update')
        self.assertTrue(any('missing closing marker' in i for i in issues2))

        # Malformed PATH never leaks into spoken text.
        bad = 'Clean explanation.\n[[PATH]]\n{not json\n[[/PATH]]'
        parsed3 = learning_blocks.parse_blocks(bad)
        self.assertEqual(parsed3['text'], 'Clean explanation.')
        self.assertNotIn('learning_path', parsed3)
        self.assertNotIn('PATH', parsed3['text'])

        # Partial streaming marker never flashes.
        for tail in ('[[P', '[[PA', '[[PAT', '[[PATH', '[[/PA', '[[/PATH]'):
            self.assertEqual(tutor_app._visible_stream_text('Hello world. ' + tail), 'Hello world.')

    def test_full_topic_progression_from_init_to_mastery_and_completion(self):
        block, err = keep_learning.normalize_path_block(_photo_init())
        self.assertIsNone(err)
        path, arch = keep_learning.apply_turn(None, [], block, user_text='photosynthesis', reply='Overview...', turn_index=1)
        self.assertEqual(arch, [])
        self.assertEqual(path['status'], 'learning')
        self.assertEqual(path['summary']['total'], 6)
        self.assertEqual(path['summary']['covered'], 1)
        self.assertEqual(path['summary']['remaining'], 5)

        # Followups must point at remaining uncovered items, never generic filler or covered overview.
        fus, fu_items = keep_learning.ensure_path_followups(
            ['Can you give me a concrete example of this?', 'Tell me more'],
            path,
        )
        self.assertEqual(len(fus), 3)
        self.assertEqual([x['item_id'] for x in fu_items], ['structure', 'light-reactions', 'calvin-cycle'])
        self.assertTrue(all(x['role'] == 'next' for x in fu_items))

        # Turn 2: model omits [[PATH]] when learner clicks structure chip -> deterministic advancement!
        path, arch = keep_learning.apply_turn(
            path, arch, None,
            user_text='Explain the parts of a leaf and chloroplast where photosynthesis happens.',
            reply='Stomata let CO2 in and thylakoids hold chlorophyll.',
            turn_index=2,
            clicked_item_id='structure',
        )
        self.assertEqual(path['summary']['covered'], 2)
        self.assertEqual(next(x for x in path['items'] if x['id'] == 'structure')['status'], 'covered')

        # Quiz on structure answered WRONG -> demoted to needs_review and prioritized FIRST!
        path = keep_learning.record_assessment(path, correct=False, text='Which organelle houses the thylakoids in a leaf?')
        self.assertEqual(next(x for x in path['items'] if x['id'] == 'structure')['status'], 'needs_review')
        self.assertEqual(path['summary']['needs_review'], 1)
        _, fu_items_rev = keep_learning.ensure_path_followups([], path)
        self.assertEqual(fu_items_rev[0]['item_id'], 'structure')
        self.assertEqual(fu_items_rev[0]['role'], 'review')

        # Quiz answered RIGHT -> promoted to mastered!
        path = keep_learning.record_assessment(path, correct=True, text='Which organelle houses the thylakoids in a leaf?')
        self.assertEqual(next(x for x in path['items'] if x['id'] == 'structure')['status'], 'mastered')
        self.assertEqual(path['summary']['needs_review'], 0)
        self.assertEqual(path['summary']['mastered'], 1)

        # Cover all remaining subtopics via delta update + add a new one.
        upd, err = keep_learning.normalize_path_block({
            'action': 'update',
            'topic': 'Photosynthesis',
            'current': 'misconceptions',
            'updates': [
                {'id': 'light-reactions', 'status': 'covered'},
                {'id': 'calvin-cycle', 'status': 'covered'},
                {'id': 'limiting-factors', 'status': 'covered'},
                {'id': 'misconceptions', 'status': 'covered'},
                # Attempted regression on mastered item is blocked!
                {'id': 'structure', 'status': 'todo'},
            ],
            'add': [{'id': 'c3-c4-cam', 'title': 'C3, C4 and CAM plants', 'status': 'todo', 'kind': 'application'}],
        })
        self.assertIsNone(err)
        path, arch = keep_learning.apply_turn(path, arch, upd, turn_index=3)
        self.assertEqual(path['summary']['total'], 7)
        self.assertEqual(path['summary']['remaining'], 1)
        self.assertEqual(next(x for x in path['items'] if x['id'] == 'structure')['status'], 'mastered')

        # Mark remaining covered then check: status becomes 'covered', chips switch to 'check'.
        for iid in ('overview', 'light-reactions', 'calvin-cycle', 'limiting-factors', 'misconceptions', 'c3-c4-cam'):
            path, arch = keep_learning.apply_user_action(path, arch, 'set_status', {'item_id': iid, 'status': 'covered'})
        self.assertEqual(path['status'], 'covered')
        self.assertTrue(path['summary']['all_covered'])
        self.assertFalse(path['summary']['all_mastered'])
        _, check_items = keep_learning.ensure_path_followups([], path)
        self.assertTrue(all(x['role'] == 'check' for x in check_items))

        # Mark all mastered -> complete with recap + extension chips!
        for iid in ('overview', 'light-reactions', 'calvin-cycle', 'limiting-factors', 'misconceptions', 'c3-c4-cam'):
            path, arch = keep_learning.apply_user_action(path, arch, 'set_status', {'item_id': iid, 'status': 'mastered'})
        self.assertEqual(path['status'], 'complete')
        self.assertTrue(path['summary']['all_mastered'])
        recap_fus, recap_items = keep_learning.ensure_path_followups(['How does ATP synthase spin?'], path)
        self.assertEqual(len(recap_fus), 3)
        self.assertEqual(recap_items[0]['role'], 'recap')
        self.assertIn('How does ATP synthase spin?', recap_fus)

    def test_same_topic_reinit_preserves_progress_and_new_topic_archives(self):
        init_b, _ = keep_learning.normalize_path_block(_photo_init(statuses={'overview': 'mastered', 'structure': 'covered'}))
        path, arch = keep_learning.apply_turn(None, [], init_b, turn_index=1)

        # Accidental re-init of same topic mid-chat preserves progress.
        reinit_b, _ = keep_learning.normalize_path_block(_photo_init(statuses={'overview': 'todo', 'structure': 'todo'}))
        path2, arch2 = keep_learning.apply_turn(path, arch, reinit_b, turn_index=4)
        self.assertEqual(next(x for x in path2['items'] if x['id'] == 'overview')['status'], 'mastered')
        self.assertEqual(next(x for x in path2['items'] if x['id'] == 'structure')['status'], 'covered')
        self.assertEqual(arch2, [])

        # Switching to a brand-new topic archives Photosynthesis!
        grav_b, _ = keep_learning.normalize_path_block({
            'action': 'init',
            'topic': 'Gravity',
            'current': 'newton-law',
            'items': [
                {'id': 'newton-law', 'title': 'Newton law of gravitation', 'status': 'covered'},
                {'id': 'orbits', 'title': 'How orbits work', 'status': 'todo'},
                {'id': 'relativity', 'title': 'Spacetime curvature', 'status': 'todo'},
            ],
        })
        path3, arch3 = keep_learning.apply_turn(path2, arch2, grav_b, turn_index=5)
        self.assertEqual(path3['topic'], 'Gravity')
        self.assertEqual(len(arch3), 1)
        self.assertEqual(arch3[0]['topic'], 'Photosynthesis')

        # Learner can restore Photosynthesis from archive!
        restored, arch4 = keep_learning.apply_user_action(path3, arch3, 'restore', {'topic': 'Photosynthesis'})
        self.assertEqual(restored['topic'], 'Photosynthesis')
        self.assertEqual(arch4[0]['topic'], 'Gravity')

    def test_ack_turn_keeps_roadmap_and_next_steps_visible(self):
        block, _ = keep_learning.normalize_path_block(_photo_init())
        path, arch = keep_learning.apply_turn(None, [], block, turn_index=1)
        path2, _ = keep_learning.apply_turn(path, arch, None, user_text='Got it, thanks!', reply='Awesome!', turn_index=2)
        self.assertEqual(path2['summary']['covered'], 1)
        fus, items = keep_learning.ensure_path_followups([], path2)
        self.assertEqual(len(fus), 3)
        self.assertEqual(items[0]['item_id'], 'structure')

    def test_user_actions_add_and_reset_and_validation(self):
        block, _ = keep_learning.normalize_path_block(_photo_init())
        path, arch = keep_learning.apply_turn(None, [], block, turn_index=1)
        path, arch = keep_learning.apply_user_action(path, arch, 'add_item', {'title': 'Photorespiration'})
        self.assertEqual(path['summary']['total'], 7)
        with self.assertRaises(ValueError):
            keep_learning.apply_user_action(path, arch, 'add_item', {'title': 'Photorespiration'})
        path, arch = keep_learning.apply_user_action(path, arch, 'reset', {})
        self.assertEqual(path['summary']['covered'], 0)
        self.assertEqual(path['summary']['remaining'], 7)

    def test_roadmap_items_are_unlimited(self):
        # Init can carry far more than the old 10/12-item cap.
        items = [{'id': 'topic-%02d' % i, 'title': 'Subtopic %02d' % i, 'status': 'todo'}
                 for i in range(1, 31)]
        block, err = keep_learning.normalize_path_block({
            'topic': 'Indian independence', 'action': 'init', 'items': items,
        })
        self.assertIsNone(err)
        path, arch = keep_learning.apply_turn(None, [], block, turn_index=1)
        self.assertEqual(len(path['items']), 30)
        self.assertEqual(path['summary']['total'], 30)
        # Update can add many items in one turn and user add_item never hits a cap.
        add = [{'id': 'extra-%02d' % i, 'title': 'Extra subtopic %02d' % i, 'status': 'todo'}
               for i in range(1, 16)]
        upd, err = keep_learning.normalize_path_block({
            'topic': 'Indian independence', 'action': 'update', 'add': add,
        })
        self.assertIsNone(err)
        self.assertEqual(len(upd['add']), 15)
        path, arch = keep_learning.apply_turn(path, arch, upd, turn_index=2)
        self.assertEqual(len(path['items']), 45)
        for i in range(1, 20):
            path, arch = keep_learning.apply_user_action(path, arch, 'add_item', {'title': 'Manual subtopic %02d' % i})
        self.assertEqual(len(path['items']), 64)
        # Very large PATH JSON is parsed instead of rejected by a fixed size cap.
        big = {
            'topic': 'Big topic', 'action': 'init',
            'items': [{'id': 'step-%02d' % i, 'title': 'A sufficiently long subtopic title number %02d' % i,
                       'prompt': 'Walk me through subtopic %02d in detail, with a concrete example and one check.' % i,
                       'status': 'todo'} for i in range(1, 80)],
        }
        raw = '[[PATH]]' + json.dumps(big) + '[[/PATH]]'
        self.assertGreater(len(json.dumps(big)), 8000)
        parsed, issues = learning_blocks.parse_blocks_with_issues(raw)
        self.assertIsNotNone(parsed.get('learning_path'), issues)
        self.assertEqual(len(parsed['learning_path']['items']), 79)
        self.assertEqual(parsed.get('text'), '')

    def test_build_context_empty_and_active(self):
        empty_ctx = keep_learning.build_context(None)
        self.assertIn('[[PATH]]', empty_ctx)
        self.assertIn('as many ordered subtopics as needed', empty_ctx)
        self.assertNotIn('6-10 ordered subtopics', empty_ctx)
        block, _ = keep_learning.normalize_path_block(_photo_init())
        path, _ = keep_learning.apply_turn(None, [], block, turn_index=1)
        active_ctx = keep_learning.build_context(path, clicked_item_id='structure')
        self.assertIn('Topic: Photosynthesis', active_ctx)
        self.assertIn('[structure] (todo) Leaf and chloroplast structure', active_ctx)
        self.assertIn('Learner selected roadmap item id: structure', active_ctx)


class _FakeHandler:
    def __init__(self, path='/api/sessions/lp-sess-1/learning_path'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


class KeepLearningEndpointTests(unittest.TestCase):
    def test_api_session_learning_path_set_add_reset(self):
        block, _ = keep_learning.normalize_path_block(_photo_init())
        init_path, _ = keep_learning.apply_turn(None, [], block, turn_index=1)
        store = {'metadata': {'learning_path': init_path, 'learning_paths_archive': []}}

        def _fake_meta(_sid):
            return {'id': 'lp-sess-1', 'metadata': dict(store['metadata'])}

        def _fake_update(_sid, meta):
            store['metadata'].update(meta)
            return True

        with mock.patch.object(tutor_app.history_db, 'get_session_meta', side_effect=_fake_meta), \
             mock.patch.object(tutor_app.history_db, 'update_session_meta', side_effect=_fake_update):
            h = _FakeHandler()
            tutor_app.H.api_session_learning_path(h, {'action': 'set_status', 'item_id': 'structure', 'status': 'mastered'}, sid='lp-sess-1')
            self.assertEqual(h.sent[0], 200)
            body = h.sent[1]
            self.assertTrue(body['ok'])
            self.assertEqual(body['learning_path']['summary']['mastered'], 1)
            self.assertEqual(len(body['followups']), 3)

            h2 = _FakeHandler()
            tutor_app.H.api_session_learning_path(h2, {'action': 'add_item', 'title': 'Action spectrum'}, sid='lp-sess-1')
            self.assertEqual(h2.sent[0], 200)
            self.assertEqual(h2.sent[1]['learning_path']['summary']['total'], 7)

            h3 = _FakeHandler()
            tutor_app.H.api_session_learning_path(h3, {'action': 'bad_action'}, sid='lp-sess-1')
            self.assertEqual(h3.sent[0], 400)


if __name__ == '__main__':
    unittest.main()
