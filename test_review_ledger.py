#!/usr/bin/env python3
"""Learning Ledger + Review Queue tests: schema v8 tables, materialization from quick
checks and flashcards, deterministic scheduling, attempts, mastery, review context,
API handlers and the legacy ``save_quiz_answer`` contract.

Uses the dedicated test database ``zivo_tutor_test`` (never the app database).
"""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import history_db
import review_scheduler
import tutor_app

T0 = datetime.now(timezone.utc).replace(microsecond=0)

QUIZ = {
    'question': 'Why does ice float on water?',
    'options': [
        'Ice is warmer than liquid water',
        'Water expands when it freezes, so ice is less dense',
        'Ice contains trapped air only',
        'Ice has a lower melting point',
    ],
    'answer': 1,
    'explanation': 'Water molecules form an open lattice when freezing, so ice is less dense than liquid water.',
}
QUIZ_2 = {
    'question': 'Which gas do plants absorb for photosynthesis?',
    'options': ['Oxygen', 'Nitrogen', 'Carbon dioxide', 'Hydrogen'],
    'answer': 2,
    'explanation': 'Plants take in carbon dioxide and release oxygen during photosynthesis.',
}
QUIZ_3 = {
    'question': 'What is 7 x 8?',
    'options': ['54', '56', '48', '64'],
    'answer': 1,
    'explanation': 'Seven groups of eight make 56.',
}
FC = {
    'type': 'flashcards',
    'title': 'Water facts',
    'cards': [
        {'front': 'When did India become independent?', 'back': '15 August 1947'},
        {'front': 'When was the Constitution adopted?', 'back': '26 November 1949'},
        {'front': 'When did the Constitution come into force?', 'back': '26 January 1950'},
    ],
}
FC_2 = {
    'type': 'flashcards',
    'title': 'Grammar cues',
    'cards': [
        {'front': 'What does a verb name?', 'back': 'An action or state'},
        {'front': 'What does an adjective describe?', 'back': 'A noun or pronoun'},
    ],
}
CODEREVIEW = {
    'type': 'codereview',
    'title': 'Check this Python function',
    'language': 'Python',
    'prompt': 'This function should return the last item in a non-empty list. Does it meet that contract?',
    'code': 'def last_item(items):\n    return items[len(items)]',
    'task': 'check', 'verdict': 'buggy', 'difficulty': 'core', 'bug_family': 'boundary',
    'line': 2, 'line_end': 2,
    'explanation': 'A list of length n has valid indexes 0 through n-1, so items[len(items)] reads one slot past the end.',
    'key_points': ['len(items) is one past the last valid index', 'valid indexes are 0 through len(items) - 1'],
    'hint': 'Which indexes exist for a list of length n?',
    'fix': 'return items[len(items) - 1]',
    'checks': [{'input': '[1, 2, 3]', 'expected': '3'}],
}


def _turn(raw_reply):
    return {
        'text': raw_reply, 'seconds': 0.5, 'first_sec': 0.2,
        'usage': {'input': 10, 'output': 20, 'cacheRead': 30, 'cacheWrite': 0,
                  'reasoning': 5, 'totalTokens': 60, 'cost': {'total': 0.0001}},
        'cache': {'input_tokens': 10, 'cache_read_tokens': 30, 'cache_write_tokens': 0,
                  'output_tokens': 20, 'reasoning_tokens': 5, 'total_tokens': 60,
                  'cache_hit_rate': 75.0, 'cost_usd': 0.0001},
    }


class _FakeHandler:
    _session_id_from_path = tutor_app.H._session_id_from_path

    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


class ReviewLedgerBase(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE review_sync_state')
            conn.execute('TRUNCATE TABLE writing_reviews RESTART IDENTITY')
            conn.execute('TRUNCATE TABLE learner_profile, learner_memories RESTART IDENTITY')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()

    def tearDown(self):
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE review_sync_state')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()

    def _items(self, message_id, session_id=None):
        return history_db.review_items_for_message(message_id, session_id=session_id)

    def _attempts(self, item_id=None):
        with history_db._connect() as conn:
            if item_id is None:
                return conn.execute('SELECT * FROM review_attempts ORDER BY id ASC').fetchall()
            return conn.execute('SELECT * FROM review_attempts WHERE item_id = %s ORDER BY id ASC', (item_id,)).fetchall()


class ReviewLedgerDbTests(ReviewLedgerBase):
    def test_save_turn_materializes_quiz_and_flashcards_idempotently(self):
        saved = history_db.save_turn('rev-seed-1', 'Why does ice float?', 'Because density.', quiz=QUIZ, blocks=[FC])
        mid = saved['assistant_message_id']
        items = self._items(mid, session_id='rev-seed-1')
        self.assertEqual([i['kind'] for i in items], ['quiz', 'flashcard', 'flashcard', 'flashcard'])
        self.assertEqual(items[0]['topic'], 'Why does ice float?')
        self.assertTrue(all(i['status'] == 'new' and i['reps'] == 0 for i in items))
        self.assertEqual([i['card_index'] for i in items[1:]], [0, 1, 2])
        self.assertEqual([i['block_index'] for i in items[1:]], [0, 0, 0])
        # Repeated sync and summaries never duplicate rows or reset schedules.
        history_db.review_summary()
        history_db.review_queue(mode='all')
        items2 = self._items(mid)
        self.assertEqual([i['id'] for i in items2], [i['id'] for i in items])
        summary = history_db.review_summary()
        self.assertEqual(summary['total_items'], 4)
        self.assertEqual(summary['quiz'], {'total': 1, 'due': 1})
        self.assertEqual(summary['flashcards'], {'total': 3, 'due': 3})
        self.assertEqual(summary['new'], 4)
        self.assertEqual(summary['attempts_total'], 0)
        with history_db._connect() as conn:
            n = conn.execute('SELECT count(*) AS n FROM review_items').fetchone()['n']
            self.assertEqual(n, 4)
        # A second turn in the same session joins the same topic.
        saved2 = history_db.save_turn('rev-seed-1', 'More review', 'Next check.', quiz=QUIZ_2)
        items3 = self._items(saved2['assistant_message_id'])
        self.assertEqual(len(items3), 1)
        self.assertEqual(items3[0]['topic'], 'Why does ice float?')
        self.assertEqual(history_db.review_summary()['total_items'], 5)

    def test_delete_and_replace_clean_up_review_items_and_attempts(self):
        saved = history_db.save_turn('rev-del-1', 'Why does ice float?', 'Because density.', quiz=QUIZ, blocks=[FC])
        mid = saved['assistant_message_id']
        items = self._items(mid)
        res = history_db.record_quiz_answer('rev-del-1', mid, 0, now=T0)
        self.assertTrue(res['item']['id'])
        self.assertEqual(len(self._attempts()), 1)
        self.assertTrue(history_db.delete_session('rev-del-1'))
        self.assertEqual(self._attempts(), [])
        with history_db._connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM review_items').fetchone()['n'], 0)

        # Edit/re-ask updates the assistant row in place so review items keep their ids,
        # schedules and attempt history; only stale unattempted items are pruned.
        saved = history_db.save_turn('rev-replace-1', 'Why does ice float?', 'Because density.', quiz=QUIZ, blocks=[FC])
        mid = saved['assistant_message_id']
        first = self._items(mid)
        history_db.record_quiz_answer('rev-replace-1', mid, 0, now=T0)
        old_ids = [i['id'] for i in first]
        replaced = history_db.replace_edited_turn(
            'rev-replace-1', saved['user_message_id'], saved['turn_index'],
            'Explain why ice floats in simple words.', 'Density changes.', quiz=QUIZ_2, blocks=[FC_2],
        )
        self.assertEqual(replaced['assistant_message_id'], mid)
        new_items = self._items(mid)
        self.assertEqual(len(new_items), 3)  # one quiz + two flashcards
        new_ids = {i['id'] for i in new_items}
        self.assertIn(old_ids[0], new_ids, 'the attempted quiz item keeps its identity and schedule')
        self.assertTrue(set(old_ids).issuperset(new_ids))
        self.assertEqual(len(self._attempts()), 1, 'answer attempts survive an edit/re-ask')
        attempted = [i for i in new_items if i['id'] == old_ids[0]][0]
        self.assertGreaterEqual(attempted['reps'], 1)
        self.assertEqual(len(history_db.get_session_with_messages('rev-replace-1')['messages'][1]['review_items']), 3)

    def test_lazy_backfill_syncs_pre_feature_rows(self):
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title, title_auto) VALUES ('legacy-1', 'Legacy topic', TRUE)")
            conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, quiz, blocks) "
                "VALUES ('legacy-1', 1, 'assistant', 'Old reply', %s, %s)",
                (json.dumps(QUIZ), json.dumps([FC])),
            )
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM review_items').fetchone()['n'], 0)
        summary = history_db.review_summary(now=T0 + timedelta(days=1))
        self.assertEqual(summary['total_items'], 4)
        self.assertEqual(summary['due_now'], 4)
        items = history_db.review_queue(mode='due', now=T0 + timedelta(days=1))['items']
        self.assertEqual(len(items), 4)
        self.assertEqual({i['topic'] for i in items}, {'Legacy topic'})

    def test_record_quiz_answer_schedules_attempts_and_mastery(self):
        saved = history_db.save_turn('rev-quiz-1', 'Why does ice float?', 'Because density.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        first = history_db.record_quiz_answer('rev-quiz-1', mid, 0, elapsed_ms=1234, now=T0)
        self.assertFalse(first['correct'])
        self.assertEqual(first['correct_answer'], 1)
        self.assertTrue(first['first_attempt'])
        self.assertEqual(first['attempts'], 1)
        self.assertEqual(first['first_answer'], 0)
        self.assertEqual(first['selected_text'], QUIZ['options'][0])
        self.assertEqual(first['correct_text'], QUIZ['options'][1])
        self.assertEqual(first['grade'], 'again')
        self.assertEqual(first['item']['status'], 'learning')
        self.assertEqual(first['item']['last_grade'], 'again')
        self.assertEqual(first['item']['last_result'], 0)
        self.assertEqual(first['item']['interval_days'], 0.0)
        self.assertEqual(datetime.fromisoformat(first['item']['due_at']), T0 + timedelta(minutes=10))
        self.assertEqual(self._attempts(first['item']['id'])[0]['elapsed_ms'], 1234)
        self.assertEqual(self._attempts(first['item']['id'])[0]['selected'], 0)
        self.assertEqual(history_db.get_session_with_messages('rev-quiz-1')['messages'][1]['quiz_answer'], 0)

        second = history_db.record_quiz_answer('rev-quiz-1', mid, 1, now=T0 + timedelta(minutes=1))
        self.assertTrue(second['correct'])
        self.assertFalse(second['first_attempt'])
        self.assertEqual(second['first_answer'], 0)
        self.assertEqual(second['attempts'], 2)
        self.assertEqual(second['grade'], 'good')
        self.assertEqual(second['item']['reps'], 2)
        self.assertEqual(second['item']['interval_days'], 1.0)
        self.assertEqual(second['item']['ease'], 2.3)  # again lowered ease by 0.2, good kept it
        self.assertEqual(datetime.fromisoformat(second['item']['due_at']), T0 + timedelta(minutes=1, days=1))
        self.assertEqual(len(self._attempts(second['item']['id'])), 2)
        self.assertEqual(history_db.get_session_with_messages('rev-quiz-1')['messages'][1]['quiz_answer'], 1)

        summary = history_db.review_summary(now=T0 + timedelta(minutes=2))
        self.assertEqual(summary['due_now'], 0)
        self.assertEqual(summary['due_reviews'], 0)
        self.assertEqual(summary['learning'], 1)
        self.assertEqual(summary['attempts_total'], 2)
        self.assertEqual(summary['attempts_today'], 2)
        self.assertEqual(summary['quiz_attempts_7d'], 2)
        self.assertEqual(summary['quiz_correct_7d'], 1)
        self.assertEqual(summary['accuracy_7d'], 50.0)
        self.assertEqual(datetime.fromisoformat(summary['next_due_at']), T0 + timedelta(minutes=1, days=1))
        due_later = history_db.review_summary(now=T0 + timedelta(days=2))
        self.assertEqual(due_later['due_now'], 1)
        self.assertEqual(due_later['due_reviews'], 1)

        m = history_db.mastery(now=T0 + timedelta(minutes=2))
        self.assertEqual(m['totals']['total'], 1)
        self.assertEqual(m['totals']['quiz_attempts'], 2)
        self.assertEqual(m['totals']['quiz_correct'], 1)
        self.assertEqual(m['totals']['quiz_accuracy'], 50.0)
        self.assertEqual(m['topics'][0]['topic'], 'Why does ice float?')
        self.assertEqual([r['is_correct'] for r in m['recent']], [True, False])
        self.assertEqual(m['recent'][1]['selected_text'], QUIZ['options'][0])
        self.assertEqual(m['recent'][1]['correct_text'], QUIZ['options'][1])
        self.assertEqual(m['summary']['total_items'], 1)

    def test_quiz_answer_validation_and_legacy_wrapper(self):
        saved = history_db.save_turn('rev-legacy-1', 'Why does ice float?', 'Because density.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        uid = saved['user_message_id']
        self.assertTrue(history_db.save_quiz_answer('rev-legacy-1', mid, 2))
        self.assertEqual(history_db.get_session_with_messages('rev-legacy-1')['messages'][1]['quiz_answer'], 2)
        self.assertTrue(history_db.save_quiz_answer('rev-legacy-1', mid, 0))
        self.assertEqual(len(history_db.review_queue(mode='all')['items']), 1)
        self.assertEqual(len(self._attempts()), 2)
        self.assertFalse(history_db.save_quiz_answer('rev-legacy-1', uid, 1))
        self.assertFalse(history_db.save_quiz_answer('other-session', mid, 1))
        self.assertFalse(history_db.save_quiz_answer('rev-legacy-1', 999999, 1))
        no_quiz = history_db.save_turn('rev-noquiz', 'Hello', 'Hi there.')
        self.assertFalse(history_db.save_quiz_answer('rev-noquiz', no_quiz['assistant_message_id'], 1))
        for bad in (-1, 4, 99, True, False, '1', None, 1.5):
            with self.assertRaises(ValueError):
                history_db.save_quiz_answer('rev-legacy-1', mid, bad)
        with self.assertRaises(ValueError):
            history_db.record_quiz_answer('rev-legacy-1', mid, 1, elapsed_ms='slow')

    def test_flashcard_grading_locator_history_and_queue_shape(self):
        saved = history_db.save_turn('rev-fc-1', 'India key dates', 'Here are three dates.', blocks=[FC])
        mid = saved['assistant_message_id']
        items = self._items(mid)
        self.assertEqual(len(items), 3)
        self.assertEqual({i['block_index'] for i in items}, {0})
        # History hydration attaches the fresh review states to the assistant message.
        hydrated = history_db.get_session_with_messages('rev-fc-1')['messages'][1]['review_items']
        self.assertEqual([i['status'] for i in hydrated], ['new', 'new', 'new'])

        first = history_db.record_flashcard_grade(message_id=mid, block_index=0, card_index=0, grade='good', now=T0)
        self.assertEqual(first['item']['last_grade'], 'good')
        self.assertEqual(first['item']['interval_days'], 1.0)
        self.assertEqual(first['item']['reps'], 1)
        self.assertEqual(datetime.fromisoformat(first['item']['due_at']), T0 + timedelta(days=1))
        second = history_db.record_flashcard_grade(item_id=items[1]['id'], grade='again', now=T0 + timedelta(minutes=2))
        self.assertEqual(second['item']['lapses'], 1)
        self.assertEqual(second['item']['interval_days'], 0.0)
        self.assertEqual(datetime.fromisoformat(second['item']['due_at']), T0 + timedelta(minutes=12))
        third = history_db.record_flashcard_grade(item_id=items[0]['id'], grade='again', now=T0 + timedelta(minutes=3))
        self.assertEqual(third['item']['ease'], 2.3)
        self.assertEqual(third['item']['lapses'], 1)
        attempts = self._attempts()
        self.assertEqual([a['item_kind'] for a in attempts], ['flashcard', 'flashcard', 'flashcard'])
        self.assertEqual([a['is_correct'] for a in attempts], [True, False, False])
        self.assertTrue(all(a['selected'] is None for a in attempts))

        hydrated2 = history_db.get_session_with_messages('rev-fc-1')['messages'][1]['review_items']
        by_card = {i['card_index']: i for i in hydrated2}
        self.assertEqual(by_card[0]['last_grade'], 'again')
        self.assertEqual(by_card[1]['last_grade'], 'again')
        self.assertEqual(by_card[2]['status'], 'new')
        self.assertEqual({i['reps'] for i in hydrated2}, {0, 1, 2})

        due = history_db.review_queue(mode='due', now=T0 + timedelta(minutes=13))
        self.assertEqual(len(due['items']), 3)  # card 0, card 1 (+12) and untouched card 2
        for pub in due['items']:
            self.assertNotIn('answer', pub)
            self.assertNotIn('explanation', pub)
            self.assertIn('answer_text', pub)
            self.assertIn('options' if pub['kind'] == 'quiz' else 'answer_text', pub)
        all_rows = history_db.review_queue(mode='all', now=T0 + timedelta(minutes=13))['items']
        self.assertEqual(len(all_rows), 3)
        graded = history_db.review_queue(mode='due', kind='flashcard', now=T0 + timedelta(minutes=13))
        self.assertEqual({i['status'] for i in graded['items']}, {'new', 'learning'})

        m = history_db.mastery(now=T0 + timedelta(minutes=13))
        self.assertEqual(m['totals']['flashcard_attempts'], 3)
        self.assertEqual(m['totals']['flashcard_recalls'], 1)
        self.assertIsNone(m['totals']['quiz_accuracy'])
        self.assertEqual(m['topics'][0]['topic'], 'India key dates')

        ctx = history_db.review_context(now=T0 + timedelta(minutes=13))
        self.assertIn('[Learning ledger - private background for this turn', ctx)
        self.assertIn('Review queue:', ctx)
        self.assertIn('Flashcards marked Again recently:', ctx)
        self.assertIn('When did India become independent?', ctx)

    def test_flashcard_grading_validation(self):
        saved = history_db.save_turn('rev-fc-val', 'Quiz me', 'Quick check.', quiz=QUIZ, blocks=[FC])
        mid = saved['assistant_message_id']
        quiz_item = [i for i in self._items(mid) if i['kind'] == 'quiz'][0]
        with self.assertRaises(ValueError):
            history_db.record_flashcard_grade(item_id=quiz_item['id'], grade='good')
        with self.assertRaises(ValueError):
            history_db.record_flashcard_grade(item_id=quiz_item['id'], grade='perfect')
        with self.assertRaises(ValueError):
            history_db.record_flashcard_grade(item_id=True, grade='good')
        with self.assertRaises(ValueError):
            history_db.record_flashcard_grade(message_id=mid, block_index=0, grade='good')
        with self.assertRaises(ValueError):
            history_db.record_flashcard_grade(message_id=mid, block_index=True, card_index=0, grade='good')
        self.assertIsNone(history_db.record_flashcard_grade(message_id=mid, block_index=0, card_index=99, grade='good'))
        self.assertIsNone(history_db.record_flashcard_grade(item_id=999999, grade='good'))
        # Loose numeric coercion is not allowed: floats/strings must never truncate to an id.
        for kwargs in ({'item_id': 1.5, 'grade': 'good'}, {'item_id': '1', 'grade': 'good'},
                       {'message_id': float(mid), 'block_index': 0, 'card_index': 0, 'grade': 'good'},
                       {'message_id': mid, 'block_index': 0.0, 'card_index': 0, 'grade': 'good'},
                       {'message_id': mid, 'block_index': 0, 'card_index': '0', 'grade': 'good'}):
            with self.assertRaises(ValueError, msg=kwargs):
                history_db.record_flashcard_grade(**kwargs)

    def test_review_context_keeps_complete_footer_under_many_misses(self):
        for i in range(5):
            saved = history_db.save_turn(
                'rev-ctx-%d' % i,
                'A very long topic title number %d about a deliberately complicated subject' % i,
                'A short explanation.', quiz={
                    'question': 'Long question %d: %s?' % (i, 'why does this particular physical situation behave this way ' * 3),
                    'options': ['A long first option that describes a tempting misconception ' * 2,
                                'A long second option that is also wrong for a subtle reason ' * 2,
                                'A long third option that is correct for a subtle reason ' * 2,
                                'A long fourth option that is another tempting distractor ' * 2],
                    'answer': 2, 'explanation': 'Because the underlying mechanism is different.',
                })
            history_db.record_quiz_answer('rev-ctx-%d' % i, saved['assistant_message_id'], 0, now=T0)
        ctx = history_db.review_context(now=T0 + timedelta(minutes=1))
        self.assertLessEqual(len(ctx), 1500)
        self.assertTrue(ctx.endswith('Use this only when it helps tailor teaching or when the learner asks what to study. Do not interrupt the current question to run a review.'))
        self.assertTrue(ctx.startswith('[Learning ledger - private background for this turn'))
        self.assertIn('Review queue:', ctx)
        for line in ctx.splitlines():
            if line.startswith('- '):
                self.assertTrue(line.endswith('.') or line.endswith('.'), line[-40:])

    def test_review_queue_interleaves_topics_and_filters(self):
        a = history_db.save_turn('rev-mix-a', 'Alpha topic first', 'Answer A1.', quiz=QUIZ, blocks=[FC])
        history_db.save_turn('rev-mix-a', 'Alpha topic second', 'Answer A2.', quiz=QUIZ_2)
        b = history_db.save_turn('rev-mix-b', 'Beta topic first', 'Answer B1.', quiz=QUIZ_3, blocks=[FC_2])
        now = datetime.now(timezone.utc) + timedelta(hours=1)
        q = history_db.review_queue(mode='due', limit=8, now=now)
        self.assertEqual(len(q['items']), 8)
        topics = [i['topic'] for i in q['items']]
        # The first four picks alternate the two topics rather than serving a run of one.
        self.assertEqual(topics[:4], ['Alpha topic first', 'Beta topic first', 'Alpha topic first', 'Beta topic first'])
        self.assertTrue(all(i['due'] for i in q['items']))
        for item in q['items']:
            if item['kind'] == 'quiz':
                self.assertEqual(len(item['options']), 4)
                self.assertNotIn('answer', item)
                self.assertNotIn('explanation', item)
            else:
                self.assertIn('answer_text', item)
                self.assertNotIn('options', item)
        quizzes = history_db.review_queue(mode='due', kind='quiz', limit=50, now=now)
        self.assertEqual(quizzes['items'][0]['kind'], 'quiz')
        self.assertTrue(all(i['kind'] == 'quiz' for i in quizzes['items']))
        self.assertEqual(len(quizzes['items']), 3)
        cards = history_db.review_queue(mode='due', kind='flashcard', limit=50, now=now)
        self.assertTrue(all(i['kind'] == 'flashcard' for i in cards['items']))
        self.assertEqual(len(cards['items']), 5)
        limited = history_db.review_queue(mode='due', limit=2, now=now)
        self.assertEqual(len(limited['items']), 2)
        with self.assertRaises(ValueError):
            history_db.review_queue(mode='tomorrow')
        with self.assertRaises(ValueError):
            history_db.review_queue(kind='diagram')
        # mode=all still returns graded items; due mode hides them until due_at.
        item = quizzes['items'][0]
        result = history_db.review_quiz_answer(item['id'], 1, now=now)
        self.assertTrue(result['correct'])
        self.assertEqual(len(history_db.review_queue(mode='due', limit=50, now=now + timedelta(minutes=1))['items']), 7)
        self.assertEqual(len(history_db.review_queue(mode='all', limit=50, now=now + timedelta(minutes=1))['items']), 8)
        self.assertTrue(all(t in ('Alpha topic first', 'Beta topic first') for t in topics))
        self.assertTrue(a and b)

    def test_mark_review_item_known_fast_forwards_quiz_and_logs_attempt(self):
        saved = history_db.save_turn('rev-placement-1', 'Why does ice float?', 'Because density.', quiz=QUIZ)
        item = self._items(saved['assistant_message_id'])[0]
        res = history_db.mark_review_item_known(item['id'], elapsed_ms=1500, now=T0)
        self.assertTrue(res['known'])
        self.assertEqual(res['grade'], 'easy')
        self.assertEqual(res['item']['reps'], 1)
        self.assertEqual(res['item']['last_grade'], 'easy')
        self.assertEqual(res['item']['interval_days'], 3.0)
        self.assertEqual(datetime.fromisoformat(res['item']['due_at']), T0 + timedelta(days=3))
        attempts = self._attempts(item['id'])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]['grade'], 'easy')
        self.assertEqual(attempts[0]['item_kind'], 'quiz')
        self.assertIsNone(history_db.mark_review_item_known(999999, now=T0))
        with self.assertRaises(ValueError):
            history_db.mark_review_item_known('bad')

    def test_review_quiz_answer_grades_server_side(self):
        saved = history_db.save_turn('rev-room-1', 'Why does ice float?', 'Because density.', quiz=QUIZ)
        item = self._items(saved['assistant_message_id'])[0]
        due = history_db.review_queue(mode='due', now=datetime.now(timezone.utc) + timedelta(minutes=1))
        self.assertEqual(len(due['items']), 1)
        self.assertNotIn('answer', due['items'][0])
        self.assertNotIn('explanation', due['items'][0])
        wrong = history_db.review_quiz_answer(item['id'], 0, elapsed_ms=2100, now=T0)
        self.assertFalse(wrong['correct'])
        self.assertEqual(wrong['correct_answer'], 1)
        self.assertEqual(wrong['selected_text'], QUIZ['options'][0])
        self.assertEqual(wrong['correct_text'], QUIZ['options'][1])
        self.assertEqual(wrong['explanation'], QUIZ['explanation'])
        self.assertEqual(wrong['grade'], 'again')
        self.assertEqual(wrong['item']['status'], 'learning')
        self.assertEqual(datetime.fromisoformat(wrong['item']['due_at']), T0 + timedelta(minutes=10))
        right = history_db.review_quiz_answer(item['id'], 1, now=T0 + timedelta(minutes=1))
        self.assertTrue(right['correct'])
        self.assertEqual(right['grade'], 'good')
        self.assertEqual(right['item']['reps'], 2)
        self.assertEqual(right['item']['interval_days'], 1.0)
        self.assertEqual(len(self._attempts(item['id'])), 2)
        with self.assertRaises(ValueError):
            history_db.review_quiz_answer(999999, 4)
        self.assertIsNone(history_db.review_quiz_answer(999999, 1))
        with self.assertRaises(ValueError):
            history_db.review_quiz_answer(item['id'], True)
        with self.assertRaises(ValueError):
            history_db.review_quiz_answer(item['id'], 5)

        saved_fc = history_db.save_turn('rev-room-2', 'Flashcards', 'Here you go.', blocks=[FC])
        fc_item = self._items(saved_fc['assistant_message_id'])[0]
        with self.assertRaises(ValueError):
            history_db.review_quiz_answer(fc_item['id'], 1)

    def test_review_context_with_only_code_reviews_and_empty_state(self):
        self.assertEqual(history_db.review_context(), '')
        saved = history_db.save_turn('rev-cr-1', 'Spot the bug', 'Try this.', blocks=[CODEREVIEW])
        mid = saved['assistant_message_id']
        res = history_db.save_code_review('rev-cr-1', mid, 0, marked=[2], explanation='len(items) is one past the last valid index; valid indexes are 0 through len(items) - 1.', action='check', verdict_choice='buggy')
        self.assertEqual(res['state']['status'], 'solved')
        ctx = history_db.review_context(now=T0)
        self.assertIn('Code reviews saved: 1 solved, 0 still to solve, 0 revealed.', ctx)
        self.assertNotIn('Review queue:', ctx)
        self.assertEqual(history_db.review_summary()['total_items'], 0)

    def test_set_quiz_confidence_updates_metadata_without_touching_answer_or_schedule(self):
        sid = 'rev-conf-1'
        saved = history_db.save_turn(sid, 'Why does ice float?', 'Because density.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        answered = history_db.record_quiz_answer(sid, mid, 0, elapsed_ms=700, now=T0, confidence='guess')
        item0 = answered['item']
        attempts0 = self._attempts(item0['id'])
        self.assertEqual(len(attempts0), 1)
        self.assertEqual(attempts0[0]['confidence'], 'guess')
        updated = history_db.set_quiz_confidence(sid, mid, 'Sure')
        self.assertEqual(updated['confidence'], 'sure')
        self.assertEqual(updated['item']['last_confidence'], 'sure')
        self.assertEqual(updated['item']['last_result'], 0)
        self.assertEqual(updated['item']['reps'], item0['reps'])
        self.assertEqual(updated['item']['interval_days'], item0['interval_days'])
        self.assertEqual(updated['item']['due_at'], item0['due_at'])
        attempts1 = self._attempts(item0['id'])
        self.assertEqual(len(attempts1), 1)
        self.assertEqual(attempts1[0]['confidence'], 'sure')
        hist = history_db.get_session_with_messages(sid)
        self.assertEqual(hist['messages'][1]['quiz_answer'], 0)
        self.assertEqual(hist['messages'][1]['review_items'][0]['last_confidence'], 'sure')
        for bad in ('purple', 'very sure', True, False, 3):
            with self.assertRaises(ValueError):
                history_db.set_quiz_confidence(sid, mid, bad)
        with self.assertRaises(ValueError):
            history_db.set_quiz_confidence(sid, True, 'sure')
        with self.assertRaises(ValueError):
            history_db.set_quiz_confidence(sid, 'x', 'sure')
        self.assertIsNone(history_db.set_quiz_confidence('other-session', mid, 'sure'))
        self.assertIsNone(history_db.set_quiz_confidence(sid, 999999, 'sure'))
        no_quiz = history_db.save_turn('rev-conf-noquiz', 'Hi', 'Hello.')
        self.assertIsNone(history_db.set_quiz_confidence('rev-conf-noquiz', no_quiz['assistant_message_id'], 'sure'))
        cleared = history_db.set_quiz_confidence(sid, mid, '')
        self.assertIsNone(cleared['confidence'])
        self.assertIsNone(cleared['item']['last_confidence'])
        self.assertIsNone(self._attempts(item0['id'])[0]['confidence'])
        self.assertIsNone(history_db.get_session_with_messages(sid)['messages'][1]['review_items'][0]['last_confidence'])
        saved2 = history_db.save_turn('rev-conf-2', 'Which gas?', 'Carbon dioxide.', quiz=QUIZ_2)
        pre = history_db.set_quiz_confidence('rev-conf-2', saved2['assistant_message_id'], 'unsure')
        self.assertEqual(pre['confidence'], 'unsure')
        self.assertEqual(pre['item']['last_confidence'], 'unsure')
        self.assertEqual(self._attempts(pre['item']['id']), [])


class ReviewLedgerApiTests(ReviewLedgerBase):
    def test_review_read_endpoints_and_outage_handling(self):
        saved = history_db.save_turn('rev-api-1', 'Why does ice float?', 'Because density.', quiz=QUIZ, blocks=[FC])
        h = _FakeHandler('/api/review?mode=due&limit=2')
        tutor_app.H.api_review_queue(h)
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['mode'], 'due')
        self.assertEqual(len(body['items']), 2)
        self.assertEqual(body['summary']['total_items'], 4)
        h2 = _FakeHandler('/api/review?mode=all&kind=flashcard&limit=50')
        tutor_app.H.api_review_queue(h2)
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(len(h2.sent[1]['items']), 3)
        hbad = _FakeHandler('/api/review?mode=never')
        tutor_app.H.api_review_queue(hbad)
        self.assertEqual(hbad.sent[0], 400)
        hs = _FakeHandler('/api/review/summary')
        tutor_app.H.api_review_summary(hs)
        self.assertEqual(hs.sent[0], 200)
        self.assertEqual(hs.sent[1]['summary']['total_items'], 4)
        hm = _FakeHandler('/api/mastery')
        tutor_app.H.api_mastery(hm)
        self.assertEqual(hm.sent[0], 200)
        self.assertEqual(hm.sent[1]['mastery']['totals']['total'], 4)
        self.assertEqual(hm.sent[1]['mastery']['topics'][0]['topic'], 'Why does ice float?')
        with mock.patch.object(history_db, '_ensure_schema', side_effect=RuntimeError('postgres down')):
            for handler, method in ((_FakeHandler('/api/review'), tutor_app.H.api_review_queue),
                                    (_FakeHandler('/api/review/summary'), tutor_app.H.api_review_summary),
                                    (_FakeHandler('/api/mastery'), tutor_app.H.api_mastery)):
                method(handler)
                self.assertEqual(handler.sent[0], 503)
                self.assertFalse(handler.sent[1]['ok'])
        self.assertTrue(saved)

    def test_review_answer_and_grade_api_contracts(self):
        saved = history_db.save_turn('rev-api-2', 'Why does ice float?', 'Quick check.', quiz=QUIZ, blocks=[FC])
        mid = saved['assistant_message_id']
        items = self._items(mid)
        quiz_item = items[0]
        fc_item = items[1]
        h = _FakeHandler('/api/review/answer')
        tutor_app.H.api_review_answer(h, {'item_id': quiz_item['id'], 'selected': 1, 'elapsed_ms': 1500})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'] and body['correct'])
        self.assertEqual(body['correct_answer'], 1)
        self.assertEqual(body['explanation'], QUIZ['explanation'])
        self.assertEqual(body['item']['last_grade'], 'good')
        self.assertEqual(body['summary']['attempts_total'], 1)
        for bad in ({'item_id': quiz_item['id'], 'selected': 4},
                    {'item_id': quiz_item['id'], 'selected': '1'},
                    {'item_id': True, 'selected': 1},
                    {'item_id': 'x', 'selected': 1},
                    {'item_id': 0, 'selected': 1}):
            hb = _FakeHandler()
            tutor_app.H.api_review_answer(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h404 = _FakeHandler()
        tutor_app.H.api_review_answer(h404, {'item_id': 999999, 'selected': 0})
        self.assertEqual(h404.sent[0], 404)
        hfc = _FakeHandler()
        tutor_app.H.api_review_answer(hfc, {'item_id': fc_item['id'], 'selected': 0})
        self.assertEqual(hfc.sent[0], 400)

        hg = _FakeHandler('/api/review/grade')
        tutor_app.H.api_review_grade(hg, {'message_id': mid, 'block_index': 0, 'card_index': 1, 'grade': 'good', 'elapsed_ms': 900})
        self.assertEqual(hg.sent[0], 200)
        gbody = hg.sent[1]
        self.assertTrue(gbody['ok'])
        self.assertEqual(gbody['grade'], 'good')
        self.assertTrue(gbody['is_correct'])
        self.assertEqual(gbody['item_id'], items[2]['id'])
        self.assertEqual(gbody['item']['last_grade'], 'good')
        self.assertEqual(gbody['summary']['attempts_total'], 2)
        hg2 = _FakeHandler('/api/review/grade')
        tutor_app.H.api_review_grade(hg2, {'item_id': fc_item['id'], 'grade': 'again'})
        self.assertEqual(hg2.sent[0], 200)
        self.assertEqual(hg2.sent[1]['item']['lapses'], 1)
        for bad in ({'item_id': fc_item['id'], 'grade': 'perfect'},
                    {'item_id': fc_item['id']},
                    {'message_id': mid, 'block_index': 0, 'grade': 'good'},
                    {'item_id': True, 'grade': 'good'},
                    'not-an-object'):
            hb = _FakeHandler()
            tutor_app.H.api_review_grade(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        hg404 = _FakeHandler()
        tutor_app.H.api_review_grade(hg404, {'item_id': 999999, 'grade': 'good'})
        self.assertEqual(hg404.sent[0], 404)
        hg400 = _FakeHandler()
        tutor_app.H.api_review_grade(hg400, {'item_id': quiz_item['id'], 'grade': 'good'})
        self.assertEqual(hg400.sent[0], 400)
        for bad_grade in ({'item_id': 2.7, 'grade': 'good'}, {'item_id': '2', 'grade': 'good'},
                          {'message_id': float(mid), 'block_index': 0, 'card_index': 0, 'grade': 'good'}):
            hb = _FakeHandler()
            tutor_app.H.api_review_grade(hb, bad_grade)
            self.assertEqual(hb.sent[0], 400, bad_grade)
        with mock.patch.object(history_db, 'review_quiz_answer', side_effect=RuntimeError('db down')):
            hd = _FakeHandler()
            tutor_app.H.api_review_answer(hd, {'item_id': quiz_item['id'], 'selected': 0})
            self.assertEqual(hd.sent[0], 503)
        with mock.patch.object(history_db, 'record_flashcard_grade', side_effect=RuntimeError('db down')):
            hd2 = _FakeHandler()
            tutor_app.H.api_review_grade(hd2, {'item_id': fc_item['id'], 'grade': 'good'})
            self.assertEqual(hd2.sent[0], 503)

    def test_quiz_answer_api_enriches_and_next_turn_sees_result(self):
        sid = 'rev-api-note-1'
        saved = history_db.save_turn(sid, 'Why does ice float?', 'Because density.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        h = _FakeHandler('/api/quiz_answer')
        tutor_app.H.api_quiz_answer(h, {'session_id': sid, 'message_id': mid, 'answer': 0, 'elapsed_ms': 800})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['answer'], 0)
        self.assertFalse(body['correct'])
        self.assertEqual(body['correct_answer'], 1)
        self.assertTrue(body['first_attempt'])
        self.assertEqual(body['attempts'], 1)
        self.assertEqual(body['last_grade'], 'again')
        self.assertTrue(body['item_id'])
        self.assertEqual(body['review_summary']['total_items'], 1)
        self.assertEqual(body['review_summary']['attempts_total'], 1)
        self.assertEqual(body['selected_text'], QUIZ['options'][0])
        self.assertEqual(body['correct_text'], QUIZ['options'][1])
        meta = history_db.get_session_meta(sid)['metadata']
        self.assertEqual(len(meta['pending_notes']), 1)
        note = meta['pending_notes'][0]
        self.assertIn('Quick-check result', note)
        self.assertIn('chose option A', note)
        self.assertIn('correct answer is option B', note)
        self.assertIn('Water expands when it freezes', note)

        # Next Pi tutor turn receives the pending note + the learning ledger context.
        tutor_app.sessions.pop(sid, None)
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Because water expands when it freezes.')) as rt, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Can you explain that again?', 'speak': False})
        self.assertEqual(h2.sent[0], 200)
        sent = rt.call_args[0][1]
        self.assertIn('Quick-check result', sent)
        self.assertIn('[Learning ledger - private background for this turn', sent)
        self.assertIn('Missed quick check', sent)
        self.assertIn('[Current learner message]\nCan you explain that again?', sent)
        self.assertLess(sent.index('[Learning ledger'), sent.index('[Current learner message]'))
        # The pending note was drained after the turn.
        self.assertEqual(history_db.get_session_meta(sid)['metadata']['pending_notes'], [])
        self.assertIn('review_items', h2.sent[1])
        # The synthetic reply has no quiz/blocks, so it added no review items.
        self.assertEqual(h2.sent[1]['review_items'], [])

        # A second chat reply with a quiz returns its fresh review_items for hydration.
        h3 = _FakeHandler()
        reply = 'Quick check for you.\n[[QUIZ]]\n' + json.dumps(QUIZ_2) + '\n[[/QUIZ]]'
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(reply)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            tutor_app.H.api_chat(h3, {'session_id': sid, 'text': 'Quiz me again', 'speak': False})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(len(h3.sent[1]['review_items']), 1)
        self.assertEqual(h3.sent[1]['review_items'][0]['kind'], 'quiz')
        self.assertEqual(h3.sent[1]['review_items'][0]['status'], 'new')
        # History hydration includes review_items and the quiz pick.
        hist = history_db.get_session_with_messages(sid)
        self.assertTrue(all('review_items' in m for m in hist['messages']))
        self.assertEqual(hist['messages'][1]['quiz_answer'], 0)
        self.assertEqual(hist['messages'][1]['review_items'][0]['last_grade'], 'again')

    def test_quiz_note_survives_failed_pi_turn_and_edit_clears_stale_note(self):
        sid = 'rev-api-note-retry'
        saved = history_db.save_turn(sid, 'Why does ice float?', 'Quick check.', quiz=QUIZ)
        h = _FakeHandler('/api/quiz_answer')
        tutor_app.H.api_quiz_answer(h, {'session_id': sid, 'message_id': saved['assistant_message_id'], 'answer': 0})
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(len(history_db.get_session_meta(sid)['metadata']['pending_notes']), 1)
        tutor_app.sessions.pop(sid, None)
        # First Pi attempt fails: the pending note must not be lost.
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=RuntimeError('Pi down')) as rt_fail, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            with self.assertRaises(RuntimeError):
                tutor_app.H.api_chat(_FakeHandler(), {'session_id': sid, 'text': 'Why?', 'speak': False})
        self.assertIn('Pi down', str(rt_fail.side_effect))
        self.assertEqual(len(history_db.get_session_meta(sid)['metadata']['pending_notes']), 1)
        self.assertIn('Quick-check result', tutor_app.sessions[sid]['pending_notes'][0])
        # The retry succeeds and consumes the note.
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Here is why.')) as rt, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            tutor_app.H.api_chat(_FakeHandler(), {'session_id': sid, 'text': 'Why?', 'speak': False})
        self.assertIn('Quick-check result', rt.call_args[0][1])
        self.assertEqual(history_db.get_session_meta(sid)['metadata']['pending_notes'], [])
        self.assertEqual(tutor_app.sessions[sid]['pending_notes'], [])

        # Queue another note, then edit-and-resend the latest turn: the old assistant
        # message is replaced, so stale pending notes must be cleared instead of leaking
        # into a later turn.
        h2 = _FakeHandler('/api/quiz_answer')
        tutor_app.H.api_quiz_answer(h2, {'session_id': sid, 'message_id': saved['assistant_message_id'], 'answer': 1})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(len(history_db.get_session_meta(sid)['metadata']['pending_notes']), 1)
        user_msg = [m for m in history_db.get_session_with_messages(sid)['messages'] if m['role'] == 'user'][-1]
        h3 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Corrected reply.')) as rt2, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            tutor_app.H.api_chat(h3, {'session_id': sid, 'text': 'Corrected question?', 'edit_message_id': user_msg['id'], 'speak': False})
        self.assertEqual(h3.sent[0], 200)
        self.assertNotIn('Quick-check result', rt2.call_args[0][1])
        self.assertEqual(history_db.get_session_meta(sid)['metadata']['pending_notes'], [])
        self.assertEqual(tutor_app.sessions[sid]['pending_notes'], [])

    def test_quiz_answer_api_errors_and_outage(self):
        saved = history_db.save_turn('rev-api-err', 'Why does ice float?', 'Quick check.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        for bad in ({'session_id': 'rev-api-err', 'message_id': mid, 'answer': 7},
                    {'session_id': 'rev-api-err', 'message_id': mid, 'answer': '1'},
                    {'session_id': 'rev-api-err', 'message_id': 'x', 'answer': 1},
                    {'session_id': '', 'message_id': mid, 'answer': 1}):
            h = _FakeHandler()
            tutor_app.H.api_quiz_answer(h, bad)
            self.assertEqual(h.sent[0], 400, bad)
        h404 = _FakeHandler()
        tutor_app.H.api_quiz_answer(h404, {'session_id': 'rev-api-err', 'message_id': 999999, 'answer': 1})
        self.assertEqual(h404.sent[0], 404)
        with mock.patch.object(history_db, 'record_quiz_answer', side_effect=RuntimeError('db down')):
            hd = _FakeHandler()
            tutor_app.H.api_quiz_answer(hd, {'session_id': 'rev-api-err', 'message_id': mid, 'answer': 1})
            self.assertEqual(hd.sent[0], 503)
        with mock.patch.object(history_db, 'record_quiz_answer', side_effect=ValueError('bad elapsed')):
            hv = _FakeHandler()
            tutor_app.H.api_quiz_answer(hv, {'session_id': 'rev-api-err', 'message_id': mid, 'answer': 1, 'elapsed_ms': 'x'})
            self.assertEqual(hv.sent[0], 400)

    def test_quiz_confidence_api_updates_and_validates(self):
        sid = 'rev-api-conf-1'
        saved = history_db.save_turn(sid, 'Why does ice float?', 'Quick check.', quiz=QUIZ)
        mid = saved['assistant_message_id']
        history_db.record_quiz_answer(sid, mid, 1, confidence='guess')
        h = _FakeHandler('/api/quiz_confidence')
        tutor_app.H.api_quiz_confidence(h, {'session_id': sid, 'message_id': mid, 'confidence': 'sure'})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['session_id'], sid)
        self.assertEqual(body['message_id'], mid)
        self.assertEqual(body['confidence'], 'sure')
        self.assertEqual(body['last_confidence'], 'sure')
        self.assertTrue(body['item_id'])
        self.assertIn('review_summary', body)
        hist = history_db.get_session_with_messages(sid)
        self.assertEqual(hist['messages'][1]['review_items'][0]['last_confidence'], 'sure')
        hc = _FakeHandler('/api/quiz_confidence')
        tutor_app.H.api_quiz_confidence(hc, {'session_id': sid, 'message_id': mid, 'confidence': None})
        self.assertEqual(hc.sent[0], 200)
        self.assertIsNone(hc.sent[1]['confidence'])
        self.assertIsNone(hc.sent[1]['last_confidence'])
        for bad in (None, 'not-an-object',
                    {'session_id': '', 'message_id': mid, 'confidence': 'sure'},
                    {'session_id': sid, 'message_id': 'x', 'confidence': 'sure'},
                    {'session_id': sid, 'message_id': True, 'confidence': 'sure'},
                    {'session_id': sid, 'message_id': mid, 'confidence': 'purple'},
                    {'session_id': sid, 'message_id': mid, 'confidence': 3},
                    {'session_id': sid, 'message_id': mid, 'confidence': True}):
            hb = _FakeHandler()
            tutor_app.H.api_quiz_confidence(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h404 = _FakeHandler()
        tutor_app.H.api_quiz_confidence(h404, {'session_id': 'rev-api-conf-1', 'message_id': 999999, 'confidence': 'sure'})
        self.assertEqual(h404.sent[0], 404)
        with mock.patch.object(history_db, 'set_quiz_confidence', side_effect=RuntimeError('db down')):
            hd = _FakeHandler()
            tutor_app.H.api_quiz_confidence(hd, {'session_id': sid, 'message_id': mid, 'confidence': 'sure'})
            self.assertEqual(hd.sent[0], 503)
        with mock.patch.object(history_db, 'set_quiz_confidence', side_effect=ValueError('bad confidence')):
            hv = _FakeHandler()
            tutor_app.H.api_quiz_confidence(hv, {'session_id': sid, 'message_id': mid, 'confidence': 'sure'})
            self.assertEqual(hv.sent[0], 400)

    def test_quiz_confidence_frontend_hooks(self):
        html = (Path(__file__).resolve().parent / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in ('/api/quiz_confidence', 'persistConfidence', 'confidenceRow.set(savedConfidence)',
                       'if (answered) persistConfidence(v);', 'Confidence saved.', 'Could not save confidence. Try again.'):
            self.assertIn(needle, html, needle)
        self.assertNotIn('if (confidenceRow) confidenceRow.lock(selectedConfidence);', html)

    def test_quiz_attempt_note_helpers(self):
        note = tutor_app.quiz_attempt_note({
            'message_id': 42, 'answer': 2, 'correct': False, 'correct_answer': 1, 'attempts': 2,
            'selected_text': 'C option', 'correct_text': 'B option', 'explanation': 'Because density.',
            'item': {'interval_days': 0.0},
        })
        self.assertIn('chose option C', note)
        self.assertIn('correct answer is option B', note)
        self.assertIn('attempted it 2 time(s)', note)
        self.assertIn('in 10 minutes', note)
        self.assertEqual(tutor_app.quiz_attempt_note({'message_id': 1, 'correct': None, 'item': None}), '')
        self.assertEqual(tutor_app.quiz_attempt_note({'message_id': 1, 'correct': False, 'item': None}), '')
        self.assertTrue(all(ord(ch) not in (0x2012, 0x2013, 0x2014, 0x2015) for ch in note))


if __name__ == '__main__':
    unittest.main(verbosity=2)
