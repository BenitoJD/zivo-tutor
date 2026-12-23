#!/usr/bin/env python3
"""Regression tests for the Dec 20 production-readiness fixes."""
import os
import tempfile
import unittest
from datetime import datetime, timezone

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import dictation_vocab
import event_hub
import history_db as h
import practice_blocks
import sql_playground
import stem_calc
import voice_quiz

QUIZ = {
    'question': 'Why does ice float on water?',
    'options': ['Warmer', 'Less dense', 'Air', 'Salty'],
    'answer': 1,
    'explanation': 'Ice is less dense than liquid water.',
}

ALL_TABLES = [
    'chat_sessions', 'documents', 'document_collections', 'goal_spaces', 'quiz_packs',
    'question_bank', 'exam_sessions', 'study_plan_items', 'lms_feeds', 'calendar_feed',
    'app_settings', 'review_sync_state', 'writing_reviews', 'learner_profile', 'learner_memories',
    'vocabulary_entries', 'dictation_vocab', 'session_recaps', 'daily_tasks', 'daily_state',
    'focus_sessions', 'weekly_reviews', 'webhook_endpoints', 'answer_cache',
    'review_items', 'review_attempts', 'review_sync_state', 'notes_sheets', 'diagrams',
    'safety_reports', 'doc_citations', 'reading_attempts', 'jobs', 'client_ops',
    'audio_lessons', 'language_drill_attempts', 'goal_space_collections',
    'share_links', 'report_shares', 'api_tokens', 'webhook_deliveries', 'event_marks', 'busy_blocks',
]


class ProductionReadinessTests(unittest.TestCase):
    def setUp(self):
        h.init_db(force=False)
        with h._connect() as conn:
            conn.execute('TRUNCATE TABLE ' + ', '.join(ALL_TABLES) + ' RESTART IDENTITY CASCADE')

    def tearDown(self):
        try:
            with h._connect() as conn:
                conn.execute('TRUNCATE TABLE ' + ', '.join(ALL_TABLES) + ' RESTART IDENTITY CASCADE')
        except Exception:
            pass

    def test_backup_export_restore_keeps_new_tables_and_is_idempotent(self):
        h.update_learner_profile({'name': 'Asha', 'onboarded': True})
        goal = h.create_goal_space('Biology', 'Cells', '2027-01-15')
        plan = h.add_plan_item('Review cells', topic='Cells', starts_at='2027-01-05T18:00:00')
        saved = h.save_turn('backup-chat', 'Why does ice float?', 'Ice is less dense.', quiz=QUIZ)
        h.start_focus_session(25, plan_item_id=plan['id'])
        h.save_vocabulary('osmosis', 'water moves across a membrane', source='chat',
                          source_session_id='backup-chat', source_message_id=saved['assistant_message_id'])
        h.add_webhook('http://127.0.0.1:9999/hook', ['turn_finished'])
        h.learn_dictation_corrections('pie torch', 'PyTorch')
        h.save_session_recap('Today we decided to review cells.', session_id='backup-chat')
        h.save_weekly_review(goal_space_id=goal['id'], confidence=4, reflection='steady week',
                             missed_items=[{'prompt_preview': 'Ice'}], plan_summary={'days': 7})
        h.set_daily_task_done('review', True)
        h.bump_daily_repick()
        h.put_answer_cache('k1', session_id='backup-chat', question='q', reply='r')

        export = h.export_all()
        for table in ('vocabulary_entries', 'webhook_endpoints', 'dictation_vocab', 'session_recaps',
                      'weekly_reviews', 'focus_sessions', 'daily_tasks', 'daily_state'):
            self.assertIn(table, export['tables'], table)
            self.assertGreaterEqual(len(export['tables'][table]), 1, table)
        self.assertNotIn('answer_cache', export['tables'])

        with tempfile.TemporaryDirectory() as td:
            info = h.write_backup(out_dir=td)
            self.assertTrue(info['verified'])
            path = os.path.join(td, info['name'])
            h.delete_all_data()
            restored = h.restore_backup(path, merge=False, pre_snapshot=False)
            self.assertEqual(restored['restored']['vocabulary_entries'], 1)
            self.assertEqual(restored['restored']['session_recaps'], 1)
            self.assertEqual(restored['restored']['weekly_reviews'], 1)
            self.assertEqual(restored['restored']['focus_sessions'], 1)
            self.assertEqual(restored['restored']['daily_tasks'], 1)
            self.assertEqual(restored['restored']['dictation_vocab'], 1)
            self.assertEqual(restored['restored']['webhook_endpoints'], 1)
            self.assertEqual(restored['restored']['review_items'], 2)  # quiz + vocabulary flashcard
            self.assertEqual(restored['restored']['review_attempts'], 0)
            with h._connect() as conn:
                self.assertEqual(conn.execute('SELECT count(*) AS c FROM answer_cache').fetchone()['c'], 0)
                old_plan = conn.execute('SELECT plan_item_id FROM focus_sessions').fetchone()['plan_item_id']
                self.assertIsNotNone(old_plan)
            # Repeating a merge restore must insert no duplicates.
            before = {t: len(v) for t, v in h.export_all()['tables'].items()}
            h.restore_backup(path, merge=True, pre_snapshot=False)
            after = {t: len(v) for t, v in h.export_all()['tables'].items()}
            self.assertEqual(before, after)

    def test_vocab_invalid_source_raises_and_saves_nothing(self):
        h.save_turn('real-chat', 'Hello', 'Hi')
        with self.assertRaises(ValueError):
            h.save_vocabulary('badterm', 'meaning', source='chat', source_session_id='real-chat',
                              source_message_id=999999, push_review=True)
        self.assertEqual(h.list_vocabulary()['total'], 0)

    def test_vocab_and_review_item_schedules_stay_in_sync(self):
        saved = h.save_turn('vocab-sync', 'Bio', 'Answer')
        entry = h.save_vocabulary('photosynthesis', 'how plants make food', source='chat',
                                  source_session_id='vocab-sync', source_message_id=saved['assistant_message_id'])
        item = h.review_queue(mode='all', kind='flashcard')['items'][0]
        for _ in range(3):
            h.record_flashcard_grade(item_id=item['id'], grade='good')
        v = h.list_vocabulary()['entries'][0]
        self.assertEqual(v['reps'], 3)
        self.assertGreater(v['interval_days'], 1)
        r = h.review_queue(mode='all', kind='flashcard')['items'][0]
        self.assertEqual(r['reps'], 3)
        h.grade_vocabulary(entry['id'], 'hard')
        r2 = h.review_queue(mode='all', kind='flashcard')['items'][0]
        self.assertEqual(r2['reps'], 4)
        self.assertEqual(h.list_vocabulary()['entries'][0]['reps'], 4)
        self.assertEqual(int(r2['reps']), 4)

    def test_weekly_review_partial_update_preserves_plan_and_missed(self):
        review = h.save_weekly_review(confidence=4, reflection='first', missed_items=[{'prompt_preview': 'Ice'}],
                                      plan_summary={'days': 7, 'item_count': 3})
        updated = h.save_weekly_review(confidence=4, reflection='edited')
        self.assertEqual(updated['reflection'], 'edited')
        self.assertEqual(updated['plan_summary']['item_count'], 3)
        self.assertEqual(len(updated['missed_items']), 1)

    def test_deleting_chat_clears_cached_answer_recaps_and_vocab_links(self):
        saved = h.save_turn('del-chat', 'Question?', 'Reply.')
        h.put_answer_cache('del-key', session_id='del-chat', question='Question?', reply='Reply.')
        h.save_session_recap('secret recap', session_id='del-chat')
        h.save_vocabulary('secretword', 'meaning', source='chat', source_session_id='del-chat',
                          source_message_id=saved['assistant_message_id'])
        self.assertTrue(h.delete_session('del-chat'))
        with h._connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS c FROM answer_cache WHERE session_id='del-chat'").fetchone()['c'], 0)
            self.assertEqual(conn.execute("SELECT count(*) AS c FROM session_recaps WHERE session_id='del-chat'").fetchone()['c'], 0)
            row = conn.execute("SELECT source_session_id, source_message_id FROM vocabulary_entries WHERE term='secretword'").fetchone()
            self.assertIsNone(row['source_session_id'])
            self.assertIsNone(row['source_message_id'])
        h.save_turn('prune-chat', 'Old?', 'Old.')
        h.put_answer_cache('prune-key', session_id='prune-chat', question='Old?', reply='Old.')
        h.save_session_recap('old recap', session_id='prune-chat')
        with h._connect() as conn:
            conn.execute("UPDATE chat_sessions SET updated_at = now() - interval '90 days' WHERE id='prune-chat'")
        res = h.prune_history(older_than_days=30)
        self.assertEqual(res['removed'], ['prune-chat'])
        with h._connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS c FROM answer_cache WHERE session_id='prune-chat'").fetchone()['c'], 0)
            self.assertEqual(conn.execute("SELECT count(*) AS c FROM session_recaps WHERE session_id='prune-chat'").fetchone()['c'], 0)

    def test_webhook_target_validation_blocks_metadata_and_local_api(self):
        for bad in ('http://169.254.169.254/latest', 'http://127.0.0.1:8787/api/focus/start',
                    'file:///etc/passwd', 'http://user:pass@example.com/x'):
            with self.assertRaises(ValueError, msg=bad):
                event_hub.validate_webhook_target(bad)
        self.assertEqual(event_hub.validate_webhook_target('http://127.0.0.1:9999/zivo-hook')['loopback'], True)
        self.assertFalse(event_hub.deliver_webhook('file:///tmp/x', {'id': 1, 'name': 'x'})['ok'])
        self.assertFalse(event_hub.deliver_webhook('http://127.0.0.1:1/x', {'id': 1}, timeout='abc')['ok'])

    def test_sql_playground_blocks_huge_functions_and_allows_recursive_cte(self):
        with self.assertRaises(sql_playground.SqlError):
            sql_playground.run_query('school', "SELECT printf('%200000000d', 1)", timeout_ms=100)
        with self.assertRaises(sql_playground.SqlError):
            sql_playground.run_query('school', 'SELECT randomblob(200000000)', timeout_ms=100)
        out = sql_playground.run_query('school', 'WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x<4) SELECT count(*) FROM c')
        self.assertEqual(out['rows'], [[4]])

    def test_voice_numeric_options_and_literal_corrections_and_math(self):
        self.assertEqual(voice_quiz.match_option('4', ['3', '4', '5', '6']), 1)
        self.assertEqual(voice_quiz.match_option('four', ['3', '4', '5', '6']), 1)
        self.assertEqual(voice_quiz.match_option('B', ['one', 'two', 'three', 'four']), 1)
        out, fixes = dictation_vocab.apply_vocabulary('i use pi tor daily', [{'wrong': 'pi tor', 'right': r'C:\new\1'}])
        self.assertEqual(out, r'i use C:\new\1 daily')
        self.assertEqual(len(fixes), 1)
        self.assertFalse(stem_calc.numeric_match(111, 100, 0, 0.1))
        self.assertTrue(stem_calc.numeric_match(110, 100, 0, 0.1))
        self.assertEqual(practice_blocks.grade_worked({'type': 'worked', 'answer': {'value': 10, 'unit': 'm'}}, '10 m.')['correct'], True)
        self.assertFalse(practice_blocks.grade_shortanswer({'type': 'shortanswer', 'accepted_answers': 'Paris'}, 'P')['correct'])
        self.assertTrue(practice_blocks.grade_shortanswer({'type': 'shortanswer', 'accepted_answers': 'Paris'}, 'paris')['correct'])


if __name__ == '__main__':
    unittest.main()
