#!/usr/bin/env python3
"""PostgreSQL history tests: schema, turn persistence, listing, rename, delete cascade,
quiz answers, diagram updates, chat persistence, Pi context rebuild and API handlers.

Uses the dedicated test database ``zivo_tutor_test`` (never the app database).
"""
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import diagram_harness
import eta_test_support
import history_db
import job_service
import tenant
import tutor_app
import tutor_harness
import tts_cache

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
QUIZ_BLOCK = '[[QUIZ]]\n' + json.dumps(QUIZ) + '\n[[/QUIZ]]'


def assert_quiz_equivalent(tc, actual, expected):
    tc.assertEqual(actual['question'], expected['question'])
    tc.assertEqual(actual['explanation'], expected['explanation'])
    tc.assertEqual(sorted(actual['options']), sorted(expected['options']))
    tc.assertEqual(actual['options'][actual['answer']], expected['options'][expected['answer']])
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
GOOD_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Density">'
            '<title>Density</title><desc>Ice is less dense than water</desc>'
            '<rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/>'
            '<text x="160" y="100" text-anchor="middle" font-size="18" fill="#12224a">Ice floats</text></svg>')


class _FakeHandler:
    _session_id_from_path = tutor_app.H._session_id_from_path
    _writing_selection = tutor_app.H._writing_selection
    _writing_payload = staticmethod(tutor_app.H._writing_payload)
    _memories_response = tutor_app.H._memories_response

    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _turn(raw_reply):
    return {'text': raw_reply, 'seconds': 0.5, 'first_sec': 0.2,
            'usage': {'input': 10, 'output': 20, 'cacheRead': 30, 'cacheWrite': 0,
                      'reasoning': 5, 'totalTokens': 60, 'cost': {'total': 0.0001}},
            'cache': {'input_tokens': 10, 'cache_read_tokens': 30, 'cache_write_tokens': 0,
                      'output_tokens': 20, 'reasoning_tokens': 5, 'total_tokens': 60,
                      'cache_hit_rate': 75.0, 'cost_usd': 0.0001}}


def _wait_job(job_id, timeout=5.0):
    schema = tenant.current_schema()
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = job_service.get(schema, job_id)
        if last and last.get('status') in ('ready', 'failed', 'cancelled'):
            return last
        time.sleep(0.02)
    raise AssertionError('job did not finish: %r' % (last,))


class HistoryDbBase(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE writing_reviews RESTART IDENTITY')
            conn.execute('TRUNCATE TABLE learner_profile, learner_memories RESTART IDENTITY')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()

    def tearDown(self):
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE writing_reviews RESTART IDENTITY')
            conn.execute('TRUNCATE TABLE learner_profile, learner_memories RESTART IDENTITY')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()


class HistoryDbLayerTests(HistoryDbBase):
    def test_save_turn_persists_session_messages_and_summary(self):
        r1 = history_db.save_turn(
            'sess-a', 'Why does ice float on water? Please explain simply',
            'Ice floats because water expands when it freezes and becomes less dense than liquid water.',
            quiz=QUIZ, diagram=None, diagram_engine=None, reasoning_effort='max',
            attachments=[{'filename': 'notes.pdf', 'chars': 1200, 'format': 'pdf'}],
            llm_runner='pi', usage={'totalTokens': 60},
        )
        self.assertEqual(r1['turn_index'], 1)
        self.assertIsInstance(r1['user_message_id'], int)
        self.assertIsInstance(r1['assistant_message_id'], int)
        self.assertEqual(r1['title'], 'Why does ice float on water? Please explain simply')
        self.assertEqual(r1['message_count'], 2)
        self.assertIsNotNone(r1['updated_at'])
        data = history_db.get_session_with_messages('sess-a')
        self.assertEqual(data['session']['message_count'], 2)
        self.assertEqual(data['session']['title'], 'Why does ice float on water? Please explain simply')
        self.assertEqual(data['session']['preview'][:20], 'Ice floats because w')
        u, a = data['messages']
        self.assertEqual(u['role'], 'user')
        self.assertEqual(u['content'], 'Why does ice float on water? Please explain simply')
        self.assertEqual(u['attachments'], [{'filename': 'notes.pdf', 'chars': 1200, 'format': 'pdf'}])
        self.assertIsNone(u['quiz'])
        self.assertEqual(a['role'], 'assistant')
        self.assertEqual(a['quiz'], QUIZ)
        self.assertEqual(a['reasoning_effort'], 'max')
        self.assertEqual(a['llm_runner'], 'pi')
        self.assertIsNone(a['quiz_answer'])
        self.assertIsNotNone(a['created_at'])
        # Second turn: same title, next turn index, count and preview updated.
        r2 = history_db.save_turn('sess-a', 'What about a steel ball?', 'A steel ball sinks because steel is denser than water.')
        self.assertEqual(r2['turn_index'], 2)
        self.assertEqual(r2['title'], 'Why does ice float on water? Please explain simply')
        self.assertEqual(r2['message_count'], 4)
        data2 = history_db.get_session_with_messages('sess-a')
        self.assertEqual([m['role'] for m in data2['messages']], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual(data2['session']['preview'], 'A steel ball sinks because steel is denser than water.')
        self.assertGreaterEqual(data2['session']['updated_at'], data['session']['updated_at'])

    def test_followup_suggestions_roundtrip_edit_regen_fork_replay_and_export(self):
        sid = 'sess-followups'
        saved = history_db.save_turn(
            sid, 'How does photosynthesis work?', 'Plants use chlorophyll to turn light into chemical energy.',
            turn_id='follow-turn-1',
            followups=['Why is chlorophyll green?', 'Why is chlorophyll green?',
                       'How do the light reactions work?', 'What happens in the Calvin cycle?'],
        )
        aid = saved['assistant_message_id']
        uid = saved['user_message_id']
        detail = history_db.get_session_with_messages(sid)
        self.assertEqual(detail['messages'][0]['followups'], [])
        self.assertEqual(detail['messages'][1]['followups'], [
            'Why is chlorophyll green?', 'How do the light reactions work?', 'What happens in the Calvin cycle?',
        ])
        replay = history_db.get_turn_replay(sid, 'follow-turn-1')
        self.assertEqual(replay['followups'], detail['messages'][1]['followups'])

        updated = history_db.replace_edited_turn(
            sid, uid, 1, 'How does photosynthesis work in plants?', 'Chlorophyll captures light energy.',
            followups=['What does chlorophyll absorb?', 'How do plants use glucose?'],
        )
        self.assertEqual(updated['assistant_message_id'], aid)
        detail = history_db.get_session_with_messages(sid)
        self.assertEqual(detail['messages'][1]['followups'], ['What does chlorophyll absorb?', 'How do plants use glucose?'])

        regen = history_db.regenerate_assistant_turn(
            sid, aid, 'Chlorophyll captures light and releases electrons.',
            followups=['What is a common mistake here?'],
        )
        self.assertEqual(regen['assistant_message_id'], aid)
        detail = history_db.get_session_with_messages(sid)
        self.assertEqual(detail['messages'][1]['followups'], ['What is a common mistake here?'])

        forked = history_db.fork_session(sid, message_id=aid)
        copied = history_db.get_session_with_messages(forked['session']['id'])['messages']
        self.assertEqual(copied[1]['followups'], ['What is a common mistake here?'])

        exported = history_db.export_all(sid)
        exported_assistant = [m for m in exported['tables']['messages'] if m['role'] == 'assistant'][-1]
        self.assertEqual(exported_assistant['followups'], ['What is a common mistake here?'])

        # Old/omitted followups stay empty instead of carrying stale suggestions.
        history_db.replace_edited_turn(sid, uid, 1, 'Edited again', 'Fresh answer without suggestions.')
        self.assertEqual(history_db.get_session_with_messages(sid)['messages'][1]['followups'], [])

    def test_title_and_preview_derivation(self):
        em = chr(0x2014)
        en = chr(0x2013)
        raw = 'Explain ' + em + ' really clearly ' + en + ' why the sky looks blue during the day and red at sunset please'
        title = history_db.derive_title(raw)
        self.assertNotIn(em, title)
        self.assertNotIn(en, title)
        self.assertLessEqual(len(title), 57)
        self.assertTrue(title.endswith('…'))
        self.assertFalse(title[:-1].endswith(' '))
        self.assertEqual(history_db.derive_title('   '), 'New chat')
        self.assertEqual(history_db.derive_title('Short question?'), 'Short question?')
        long_text = 'word ' * 80
        prev = history_db.derive_preview(long_text, limit=60)
        self.assertLessEqual(len(prev), 61)
        self.assertTrue(prev.endswith('…'))
        saved = history_db.save_turn('sess-title', raw, 'Answer.')
        self.assertEqual(saved['title'], title)

    def test_list_sessions_orders_by_most_recent_activity_and_skips_empty(self):
        history_db.save_turn('s-old', 'First chat question', 'First answer.')
        history_db.save_turn('s-new', 'Second chat question', 'Second answer.')
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title, message_count) VALUES ('s-empty', 'Empty', 0)")
        rows = history_db.list_sessions()
        self.assertEqual([r['id'] for r in rows], ['s-new', 's-old'])
        time.sleep(0.02)
        history_db.save_turn('s-old', 'Follow up in old chat', 'Follow up answer.')
        rows2 = history_db.list_sessions()
        self.assertEqual([r['id'] for r in rows2], ['s-old', 's-new'])
        self.assertEqual(rows2[0]['message_count'], 4)
        self.assertEqual(len(history_db.list_sessions(limit=1)), 1)
        self.assertEqual(len(history_db.list_sessions(limit=1, offset=1)), 1)

    def test_diagram_job_and_final_svg_updates(self):
        r = history_db.save_turn('sess-diag', 'Draw density', 'See the diagram.', diagram='<svg viewBox="0 0 10 10"/>', diagram_engine='pi-pending')
        mid = r['assistant_message_id']
        self.assertTrue(history_db.set_message_diagram_job(mid, 'job-abc'))
        self.assertTrue(history_db.update_message_diagram(mid, GOOD_SVG, 'pi'))
        data = history_db.get_session_with_messages('sess-diag')
        a = data['messages'][1]
        self.assertEqual(a['diagram'], GOOD_SVG)
        self.assertEqual(a['diagram_engine'], 'pi')
        self.assertEqual(a['diagram_job'], 'job-abc')
        self.assertFalse(history_db.update_message_diagram(999999, GOOD_SVG, 'pi'))
        self.assertFalse(history_db.set_message_diagram_job(999999, 'x'))

    def test_quiz_answer_persistence_and_validation(self):
        r = history_db.save_turn('sess-quiz', 'Quiz me', 'Quick check.', quiz=QUIZ)
        mid = r['assistant_message_id']
        uid = r['user_message_id']
        self.assertTrue(history_db.save_quiz_answer('sess-quiz', mid, 2))
        got = history_db.get_session_with_messages('sess-quiz')['messages'][1]
        self.assertEqual(got['quiz_answer'], 2)
        self.assertTrue(history_db.save_quiz_answer('sess-quiz', mid, 0))
        got2 = history_db.get_session_with_messages('sess-quiz')['messages'][1]
        self.assertEqual(got2['quiz_answer'], 0)
        self.assertFalse(history_db.save_quiz_answer('sess-quiz', uid, 1))  # user message has no quiz
        self.assertFalse(history_db.save_quiz_answer('other-sess', mid, 1))
        self.assertFalse(history_db.save_quiz_answer('sess-quiz', 999999, 1))
        for bad in (-1, 4, 99, True, False, '1', None, 1.5):
            with self.assertRaises(ValueError):
                history_db.save_quiz_answer('sess-quiz', mid, bad)
        no_quiz = history_db.save_turn('sess-noquiz', 'Hi', 'Hello.')
        self.assertFalse(history_db.save_quiz_answer('sess-noquiz', no_quiz['assistant_message_id'], 1))

    def test_rename_prevents_auto_title_overwrite(self):
        r = history_db.save_turn('sess-rename', 'Original auto title question', 'Answer one.')
        self.assertEqual(r['title'], 'Original auto title question')
        renamed = history_db.rename_session('sess-rename', 'My custom title')
        self.assertEqual(renamed['title'], 'My custom title')
        r2 = history_db.save_turn('sess-rename', 'Another question', 'Answer two.')
        self.assertEqual(r2['title'], 'My custom title')
        em = chr(0x2014)
        self.assertEqual(history_db.rename_session('sess-rename', 'Renamed ' + em + ' clean')['title'], 'Renamed - clean')
        with self.assertRaises(ValueError):
            history_db.rename_session('sess-rename', '   ')
        self.assertIsNone(history_db.rename_session('missing-id', 'Title'))

    def test_delete_session_cascades_messages(self):
        history_db.save_turn('sess-del', 'Delete me', 'Bye.')
        self.assertTrue(history_db.delete_session('sess-del'))
        self.assertIsNone(history_db.get_session_with_messages('sess-del'))
        self.assertIsNone(history_db.get_session_meta('sess-del'))
        with history_db._connect() as conn:
            left = conn.execute("SELECT count(*) AS n FROM messages WHERE session_id = 'sess-del'").fetchone()['n']
        self.assertEqual(left, 0)
        self.assertFalse(history_db.delete_session('sess-del'))

    def test_metadata_and_prior_messages_roundtrip(self):
        history_db.save_turn('sess-meta', 'Q1', 'A1')
        history_db.save_turn('sess-meta', 'Q2', 'A2')
        meta_in = {'last_effort': 'max', 'last_diagram_turn': 2, 'pending_notes': ['note one', 'note two'], 'turn': 2}
        self.assertTrue(history_db.update_session_meta('sess-meta', meta_in))
        meta = history_db.get_session_meta('sess-meta')
        self.assertEqual(meta['metadata'], meta_in)
        self.assertEqual(meta['last_turn'], 2)
        prior = history_db.get_prior_messages('sess-meta')
        self.assertEqual(prior, [
            {'role': 'user', 'content': 'Q1'},
            {'role': 'assistant', 'content': 'A1'},
            {'role': 'user', 'content': 'Q2'},
            {'role': 'assistant', 'content': 'A2'},
        ])
        self.assertIsNone(history_db.get_session_meta('nope'))
        self.update_content = history_db.update_message_content
        self.assertFalse(history_db.update_message_content(999999, 'x'))

    def test_edit_helpers_update_text_and_replace_turn_in_place(self):
        sid = 'sess-edit-helpers'
        history_db.save_turn(sid, 'First question about orbits', 'First answer.')
        r2 = history_db.save_turn(
            sid, 'I am a final year science student from Pune.', 'Science answer.',
            dictation={'wpm': 150, 'words': 8, 'audio_sec': 3.2, 'finish_sec': 0.05},
        )
        data = history_db.get_session_with_messages(sid)
        u1, a1, u2, a2 = [m['id'] for m in data['messages']]
        self.assertEqual(r2['turn_index'], 2)

        t1 = history_db.get_user_message_for_edit(sid, u1)
        t2 = history_db.get_user_message_for_edit(sid, u2)
        self.assertTrue(t2['is_latest'])
        self.assertFalse(t1['is_latest'])
        self.assertEqual(t2['turn_index'], 2)
        self.assertIsNone(history_db.get_user_message_for_edit(sid, a2))
        self.assertIsNone(history_db.get_user_message_for_edit('other-session', u2))
        prior = history_db.get_prior_messages(sid, exclude_turn_index=2)
        self.assertEqual(prior, [
            {'role': 'user', 'content': 'First question about orbits'},
            {'role': 'assistant', 'content': 'First answer.'},
        ])

        updated = history_db.update_user_message_text(sid, u1, 'Corrected first question about orbits')
        self.assertEqual(updated['message_id'], u1)
        self.assertEqual(updated['title'], 'Corrected first question about orbits')
        self.assertEqual(history_db.get_prior_messages(sid, exclude_turn_index=2)[0]['content'], 'Corrected first question about orbits')
        self.assertEqual(history_db.get_session_with_messages(sid)['session']['message_count'], 4)
        with self.assertRaises(ValueError):
            history_db.update_user_message_text(sid, u1, '   ')
        self.assertIsNone(history_db.update_user_message_text(sid, a1, 'nope'))
        self.assertIsNone(history_db.update_user_message_text(sid, 999999, 'nope'))

        saved = history_db.replace_edited_turn(
            sid, u2, 2, 'I am a final year computer science student from Pune.',
            'Computer science answer.', quiz=QUIZ, reasoning_effort='max', llm_runner='pi',
        )
        self.assertEqual(saved['user_message_id'], u2)
        self.assertEqual(saved['assistant_message_id'], a2)
        data2 = history_db.get_session_with_messages(sid)
        self.assertEqual([m['role'] for m in data2['messages']], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual([m['turn_index'] for m in data2['messages']], [1, 1, 2, 2])
        self.assertEqual(data2['messages'][0]['content'], 'Corrected first question about orbits')
        self.assertEqual(data2['messages'][2]['id'], u2)
        self.assertEqual(data2['messages'][2]['content'], 'I am a final year computer science student from Pune.')
        self.assertEqual(data2['messages'][2]['dictation'], {'wpm': 150, 'words': 8, 'audio_sec': 3.2, 'finish_sec': 0.05})
        self.assertEqual(data2['messages'][3]['content'], 'Computer science answer.')
        self.assertEqual(data2['messages'][3]['quiz'], QUIZ)
        self.assertEqual(data2['session']['message_count'], 4)
        self.assertEqual(data2['session']['preview'], 'Computer science answer.')

        # Editing a first turn that has no assistant reply yet keeps the count consistent, and
        # replace_edited_turn refuses a message from another session or wrong turn index.
        sid3 = 'sess-edit-lone'
        history_db.save_turn(sid3, 'Old first question', 'Old answer')
        lrow = history_db.get_session_with_messages(sid3)['messages'][0]
        with history_db._connect() as conn:
            conn.execute("DELETE FROM messages WHERE session_id = %s AND role = 'assistant'", (sid3,))
            conn.execute("UPDATE chat_sessions SET message_count = 1 WHERE id = %s", (sid3,))
        lone = history_db.replace_edited_turn(sid3, lrow['id'], 1, 'New first question', 'New answer')
        self.assertEqual(lone['title'], 'New first question')
        d3 = history_db.get_session_with_messages(sid3)
        self.assertEqual(d3['session']['message_count'], 2)
        self.assertEqual([m['role'] for m in d3['messages']], ['user', 'assistant'])
        with self.assertRaises(ValueError):
            history_db.replace_edited_turn(sid, u1, 2, 'wrong turn', 'answer')
        with self.assertRaises(ValueError):
            history_db.replace_edited_turn('other-session', u2, 2, 'wrong session', 'answer')

    def test_quiz_followup_returns_and_persists_followup_questions(self):
        sid = 'sess-quiz-followup'
        saved = history_db.save_turn(
            sid, 'Why does ice float on water?',
            'Ice floats because water expands when it freezes and becomes less dense.',
            quiz=QUIZ,
        )
        mid = saved['assistant_message_id']
        questions = ['Why is ice less dense than liquid water?', 'What happens to water molecules as ice melts?']
        raw = ('The tempting wrong option ignores how freezing changes the spacing of water molecules.\n\n'
               '[[FOLLOWUP]]\n' + json.dumps({'questions': questions}) + '\n[[/FOLLOWUP]]')
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn_resilient', return_value=_turn(raw)), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            tutor_app.H.api_quiz_followup(h, {'session_id': sid, 'message_id': mid})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['followups'], questions)
        self.assertNotIn('[[', body['reply'])
        self.assertNotIn('FOLLOWUP', body['reply'])
        stored = history_db.get_session_with_messages(sid)['messages']
        self.assertEqual(stored[-1]['role'], 'assistant')
        self.assertEqual(stored[-1]['followups'], questions)
        self.assertEqual(stored[-1]['content'], body['reply'])

    def test_health_reports_postgres(self):
        h = history_db.health()
        self.assertTrue(h['ok'])
        self.assertEqual(h['engine'], 'postgresql')
        self.assertEqual(h['database'], 'zivo_tutor_test')
        self.assertIn('PostgreSQL', h['server'])
        self.assertEqual(h['sessions'], 0)
        self.assertEqual(h['messages'], 0)
        history_db.save_turn('sess-health', 'Hello', 'Hi there.')
        h2 = history_db.health()
        self.assertEqual(h2['sessions'], 1)
        self.assertEqual(h2['messages'], 2)

    def test_web_sources_are_cleaned_stored_and_exposed(self):
        em = chr(0x2014)
        raw_sources = [
            {'n': 9, 'title': 'Why ice floats ' + em + ' BBC', 'url': 'https://www.bbc.co.uk/news/science/ice?utm_source=x#top',
             'site': 'bbc.co.uk', 'published': '2026-12-01', 'fetched': True, 'chars': 5200, 'excerpted': True},
            {'n': 3, 'title': 'Duplicate copy', 'url': 'https://www.bbc.co.uk/news/science/ice?utm_source=x', 'site': 'bbc.co.uk'},
            {'n': 4, 'title': 'Script link', 'url': 'javascript:alert(1)', 'site': 'evil'},
            {'n': 5, 'title': '', 'url': 'https://sciencefocus.com/ice', 'site': 'sciencefocus.com', 'fetched': False, 'chars': 120},
            'not-a-dict',
            {'n': 6, 'title': 'FTP', 'url': 'ftp://example.com/x'},
        ]
        history_db.save_turn('sess-src', 'Why does ice float?', 'According to the BBC, ice is less dense than water.', sources=raw_sources)
        history_db.save_turn('sess-src', 'And steel?', 'Steel sinks.')
        data = history_db.get_session_with_messages('sess-src')
        first_assistant, second_assistant = data['messages'][1], data['messages'][3]
        src = first_assistant['sources']
        self.assertEqual(len(src), 2)
        self.assertEqual([s['n'] for s in src], [1, 2])
        self.assertEqual(src[0]['title'], 'Why ice floats - BBC')
        self.assertNotIn(em, src[0]['title'])
        self.assertEqual(src[0]['url'], 'https://www.bbc.co.uk/news/science/ice?utm_source=x#top')
        self.assertEqual(src[0]['site'], 'bbc.co.uk')
        self.assertEqual(src[0]['published'], '2026-12-01')
        self.assertTrue(src[0]['fetched'])
        self.assertTrue(src[0]['excerpted'])
        self.assertEqual(src[0]['chars'], 5200)
        self.assertEqual(src[1]['title'], 'sciencefocus.com')
        self.assertFalse(src[1]['fetched'])
        self.assertEqual(src[1]['chars'], 120)
        self.assertEqual(data['messages'][0]['sources'], [])
        self.assertEqual(second_assistant['sources'], [])
        self.assertEqual(history_db.clean_sources(None), [])
        many = [{'title': 'S%d' % i, 'url': 'https://example.com/%d' % i} for i in range(40)]
        self.assertEqual(len(history_db.clean_sources(many)), 24)
        h = _FakeHandler('/api/sessions/sess-src')
        tutor_app.H.api_session_detail(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['messages'][1]['sources'][0]['title'], 'Why ice floats - BBC')
        self.assertEqual(h.sent[1]['messages'][1]['sources'][1]['url'], 'https://sciencefocus.com/ice')

    def test_study_blocks_are_cleaned_stored_and_exposed(self):
        em = chr(0x2014)
        blocks = [
            {'type': 'timeline', 'title': 'Dates', 'events': [{'when': '1947', 'title': 'Independence'}, {'when': '1950', 'title': 'Republic'}]},
            {'type': 'flashcards', 'cards': [{'front': 'Q1', 'back': 'A1'}, {'front': 'Q2', 'back': 'A2'}]},
            {'type': 'bogus', 'x': 1},
            {'type': 'terms', 'items': [{'term': 'T', 'meaning': 'M ' + em + ' ok'}]},
            {'type': 'steps', 'steps': [{'title': 'Extra'}]},
        ]
        history_db.save_turn('sess-blocks', 'Teach me', 'Here we go.', blocks=blocks)
        data = history_db.get_session_with_messages('sess-blocks')
        stored = data['messages'][1]['blocks']
        self.assertEqual([b['type'] for b in stored], ['timeline', 'flashcards', 'terms'])
        self.assertEqual(stored[0]['events'][0]['when'], '1947')
        self.assertEqual(stored[1]['cards'][1]['back'], 'A2')
        self.assertNotIn(em, stored[2]['items'][0]['meaning'])
        self.assertEqual(data['messages'][0]['blocks'], [])
        self.assertEqual(history_db.clean_blocks(None), [])
        self.assertEqual(history_db.clean_blocks([{'no': 'type'}, 'x']), [])
        h = _FakeHandler('/api/sessions/sess-blocks')
        tutor_app.H.api_session_detail(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual([b['type'] for b in h.sent[1]['messages'][1]['blocks']], ['timeline', 'flashcards', 'terms'])



class CodeReviewHistoryTests(HistoryDbBase):
    def test_code_review_state_persists_validates_and_locks(self):
        reason = ' '.join(CODEREVIEW['key_points'])
        r = history_db.save_turn('sess-cr', 'Can I practice reading code?', 'Try this code review.', blocks=[CODEREVIEW])
        mid, uid = r['assistant_message_id'], r['user_message_id']
        got = history_db.get_session_with_messages('sess-cr')['messages'][1]
        self.assertEqual(got['blocks'][0]['type'], 'codereview')
        self.assertNotIn('line', got['blocks'][0])
        self.assertNotIn('explanation', got['blocks'][0])
        self.assertEqual(got['code_reviews'], {})
        self.assertIsNone(history_db.save_code_review('other-sess', mid, 0, [2], reason, 'check', verdict_choice='buggy'))
        self.assertIsNone(history_db.save_code_review('sess-cr', uid, 0, [2], reason, 'check', verdict_choice='buggy'))
        self.assertIsNone(history_db.save_code_review('sess-cr', mid, 1, [2], reason, 'check', verdict_choice='buggy'))
        with self.assertRaises(ValueError):
            history_db.save_code_review('sess-cr', mid, -1, [2], reason, 'check', verdict_choice='buggy')
        wrong = history_db.save_code_review('sess-cr', mid, 0, [1], reason, 'check', verdict_choice='buggy')
        self.assertFalse(wrong['locked'])
        st = wrong['state']
        self.assertEqual((st['status'], st['reason'], st['attempts'], st['marked']), ('wrong', 'wrong', 1, [1]))
        self.assertEqual(st['explanation'], reason)
        self.assertEqual(history_db.get_session_with_messages('sess-cr')['messages'][1]['code_reviews']['0'], st)
        extra = history_db.save_code_review('sess-cr', mid, 0, [1, 2], reason, 'check', verdict_choice='buggy')['state']
        self.assertEqual((extra['status'], extra['reason'], extra['attempts'], extra['marked']), ('wrong', 'extra', 2, [1, 2]))
        solved = history_db.save_code_review('sess-cr', mid, 0, [2], reason, 'check', verdict_choice='buggy')
        self.assertFalse(solved['locked'])
        st3 = solved['state']
        self.assertEqual((st3['status'], st3['reason'], st3['stage']), ('solved', 'exact', 'fix'))
        fixed = history_db.save_code_review('sess-cr', mid, 0, action='fix', fix_mode='edit', fix_input=CODEREVIEW['fix'])
        self.assertTrue(fixed['locked'])
        self.assertEqual((fixed['state']['status'], fixed['state']['stage']), ('solved', 'done'))
        locked = history_db.save_code_review('sess-cr', mid, 0, [1], reason, 'check', verdict_choice='buggy')
        self.assertTrue(locked['locked'])
        self.assertEqual(locked['state'], fixed['state'])
        self.assertEqual(history_db.get_session_with_messages('sess-cr')['messages'][1]['code_reviews']['0'], fixed['state'])
        rv = history_db.save_turn('sess-cr-v', 'Validate this', 'Try this.', blocks=[CODEREVIEW])
        vmid = rv['assistant_message_id']
        for kwargs in ({'marked': [2], 'explanation': reason, 'verdict_choice': 'unsure'},
                       {'marked': [2], 'explanation': reason, 'verdict_choice': ''},
                       {'marked': [2], 'explanation': reason, 'action': 'solve'},
                       {'marked': [0], 'explanation': reason, 'verdict_choice': 'buggy'},
                       {'marked': [3], 'explanation': reason, 'verdict_choice': 'buggy'},
                       {'marked': ['x'], 'explanation': reason, 'verdict_choice': 'buggy'},
                       {'marked': [True], 'explanation': reason, 'verdict_choice': 'buggy'}):
            with self.assertRaises(ValueError):
                history_db.save_code_review('sess-cr-v', vmid, 0, **kwargs)

    def test_code_review_reveal_and_block_index_selection(self):
        reason = ' '.join(CODEREVIEW['key_points'])
        sound = dict(CODEREVIEW, verdict='sound', line=None, line_end=None, fix=None, bug_family='none', title='Check sound code')
        sound.pop('line', None); sound.pop('line_end', None); sound.pop('fix', None)
        r = history_db.save_turn('sess-cr', 'Show me two code reviews', 'Two snippets.', blocks=[
            {'type': 'timeline', 'events': [{'when': 'A', 'title': 'One'}, {'when': 'B', 'title': 'Two'}]},
            CODEREVIEW,
            sound,
        ])
        mid = r['assistant_message_id']
        with self.assertRaises(ValueError):
            history_db.save_code_review('sess-cr', mid, 1, [2], reason, 'nope', verdict_choice='buggy')
        self.assertIsNone(history_db.save_code_review('sess-cr', mid, 0, [2], reason, 'check', verdict_choice='buggy'))
        wrong = history_db.save_code_review('sess-cr', mid, 1, [1], reason, 'check', verdict_choice='buggy')['state']
        self.assertEqual((wrong['status'], wrong['attempts']), ('wrong', 1))
        rev = history_db.save_code_review('sess-cr', mid, 1, [], 'I was not sure.', 'reveal', verdict_choice='buggy')
        self.assertTrue(rev['locked'])
        st = rev['state']
        self.assertEqual((st['status'], st['reason'], st['stage'], st['marked'], st['explanation']), ('revealed', 'revealed', 'done', [], 'I was not sure.'))
        locked = history_db.save_code_review('sess-cr', mid, 1, [2], reason, 'check', verdict_choice='buggy')
        self.assertTrue(locked['locked'])
        self.assertEqual(locked['state'], st)
        solved2 = history_db.save_code_review('sess-cr', mid, 2, [], reason, 'check', verdict_choice='sound')
        self.assertTrue(solved2['locked'])
        self.assertEqual((solved2['state']['status'], solved2['state']['stage']), ('solved', 'done'))
        states = history_db.get_session_with_messages('sess-cr')['messages'][1]['code_reviews']
        self.assertEqual(sorted(states.keys()), ['1', '2'])
        self.assertEqual(states['2']['status'], 'solved')
        cleaned = history_db.clean_code_reviews({
            '0': {'marked': [2, 2, 'x', True, 99], 'explanation': 'ok', 'status': 'wrong', 'reason': 'weird', 'attempts': -3},
            '1': {'marked': [], 'explanation': 'x', 'status': 'nope'},
            'bad': {'status': 'solved'}, '3': 'x',
        })
        self.assertEqual(sorted(cleaned.keys()), ['0'])
        self.assertEqual((cleaned['0']['marked'], cleaned['0']['status'], cleaned['0']['reason'], cleaned['0']['attempts']), ([2, 99], 'wrong', 'wrong', 0))
        self.assertNotIn('v', cleaned['0'])
        self.assertEqual(history_db.clean_code_reviews(None), {})


class HistoryApiTests(HistoryDbBase):
    def test_sessions_list_and_detail_api(self):
        history_db.save_turn('api-sess-1', 'Explain gravity simply', 'Gravity pulls masses together.', quiz=QUIZ)
        h = _FakeHandler('/api/sessions')
        tutor_app.H.api_sessions(h)
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(body['ok'])
        self.assertEqual(len(body['sessions']), 1)
        self.assertEqual(body['sessions'][0]['id'], 'api-sess-1')
        h2 = _FakeHandler('/api/sessions/api-sess-1')
        tutor_app.H.api_session_detail(h2)
        c2, b2 = h2.sent
        self.assertEqual(c2, 200)
        self.assertEqual(b2['session']['title'], 'Explain gravity simply')
        self.assertEqual([m['role'] for m in b2['messages']], ['user', 'assistant'])
        self.assertEqual(b2['messages'][1]['quiz'], QUIZ)
        h3 = _FakeHandler('/api/sessions/missing-session-id')
        tutor_app.H.api_session_detail(h3)
        self.assertEqual(h3.sent[0], 404)
        h4 = _FakeHandler('/api/sessions/bad!')
        tutor_app.H.api_session_detail(h4)
        self.assertEqual(h4.sent[0], 400)

    def test_rename_delete_and_pi_session_cleanup_api(self):
        history_db.save_turn('api-sess-2', 'Old title question', 'Answer.')
        # A Pi session file owned by this chat must be removed when history is deleted.
        tutor_harness.TUTOR_SESSIONS.mkdir(parents=True, exist_ok=True)
        pi_file = tutor_harness.TUTOR_SESSIONS / ('2026-01-01T00-00-00-000Z_' + tutor_harness.pi_session_id('api-sess-2') + '.jsonl')
        pi_file.write_text('{}\n', encoding='utf-8')
        self.assertTrue(tutor_harness.pi_session_exists('api-sess-2'))
        with tutor_app.SESS_LOCK:
            tutor_app.sessions['api-sess-2'] = {'turn': 1}
        hr = _FakeHandler('/api/sessions/api-sess-2')
        tutor_app.H.api_session_rename(hr, {'title': 'Gravity explained'})
        self.assertEqual(hr.sent[0], 200)
        self.assertEqual(hr.sent[1]['session']['title'], 'Gravity explained')
        hr2 = _FakeHandler('/api/sessions/api-sess-2')
        tutor_app.H.api_session_rename(hr2, {'title': '   '})
        self.assertEqual(hr2.sent[0], 400)
        hr3 = _FakeHandler('/api/sessions/does-not-exist')
        tutor_app.H.api_session_rename(hr3, {'title': 'X'})
        self.assertEqual(hr3.sent[0], 404)
        hd = _FakeHandler('/api/sessions/api-sess-2')
        tutor_app.H.api_session_delete(hd)
        self.assertEqual(hd.sent[0], 200)
        self.assertTrue(hd.sent[1]['deleted'])
        self.assertIsNone(history_db.get_session_with_messages('api-sess-2'))
        self.assertFalse(pi_file.exists())
        self.assertFalse(tutor_harness.pi_session_exists('api-sess-2'))
        self.assertNotIn('api-sess-2', tutor_app.sessions)
        hd2 = _FakeHandler('/api/sessions/api-sess-2')
        tutor_app.H.api_session_delete(hd2)
        self.assertEqual(hd2.sent[0], 404)
        hd3 = _FakeHandler('/api/sessions/bad!')
        tutor_app.H.api_session_delete(hd3)
        self.assertEqual(hd3.sent[0], 400)

    def test_quiz_answer_api(self):
        r = history_db.save_turn('api-sess-3', 'Quiz me', 'Quick check.', quiz=QUIZ)
        mid = r['assistant_message_id']
        h = _FakeHandler('/api/quiz_answer')
        tutor_app.H.api_quiz_answer(h, {'session_id': 'api-sess-3', 'message_id': mid, 'answer': 1})
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['answer'], 1)
        got = history_db.get_session_with_messages('api-sess-3')['messages'][1]
        self.assertEqual(got['quiz_answer'], 1)
        for bad in ({'session_id': 'api-sess-3', 'message_id': mid, 'answer': 7},
                    {'session_id': 'api-sess-3', 'message_id': mid, 'answer': '1'},
                    {'session_id': 'api-sess-3', 'message_id': 'x', 'answer': 1},
                    {'session_id': '', 'message_id': mid, 'answer': 1}):
            hb = _FakeHandler()
            tutor_app.H.api_quiz_answer(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h404 = _FakeHandler()
        tutor_app.H.api_quiz_answer(h404, {'session_id': 'api-sess-3', 'message_id': 999999, 'answer': 1})
        self.assertEqual(h404.sent[0], 404)


    def test_code_review_api(self):
        reason = ' '.join(CODEREVIEW['key_points'])
        r = history_db.save_turn('api-cr-1', 'Give me a code review', 'Try this snippet.', blocks=[CODEREVIEW])
        mid = r['assistant_message_id']
        h = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0,
                                        'marked': [1], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['state']['status'], 'wrong')
        self.assertEqual(h.sent[1]['state']['attempts'], 1)
        for bad in ({'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0, 'marked': [1], 'explanation': reason, 'action': 'check', 'verdict_choice': 'unsure'},
                    {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0, 'marked': [1], 'explanation': reason, 'action': 'other', 'verdict_choice': 'buggy'},
                    {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0, 'marked': '2', 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'},
                    {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': -1, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'},
                    {'session_id': 'bad id!', 'message_id': mid, 'block_index': 0, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'},
                    {'session_id': 'api-cr-1', 'message_id': True, 'block_index': 0, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'}):
            hb = _FakeHandler('/api/code_review')
            tutor_app.H.api_code_review(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h2 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h2, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0,
                                         'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h2.sent[0], 200)
        st = h2.sent[1]['state']
        self.assertEqual((st['status'], st['reason'], st['attempts'], st['marked'], st['stage']), ('solved', 'exact', 2, [2], 'fix'))
        h2b = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h2b, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0,
                                          'action': 'fix', 'fix_mode': 'edit', 'fix_input': CODEREVIEW['fix']})
        self.assertEqual(h2b.sent[0], 200)
        self.assertTrue(h2b.sent[1]['locked'])
        fixed_state = h2b.sent[1]['state']
        h3 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h3, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0,
                                         'marked': [1], 'explanation': 'regress', 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h3.sent[0], 200)
        self.assertTrue(h3.sent[1]['locked'])
        self.assertEqual(h3.sent[1]['state'], fixed_state)
        h404 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h404, {'session_id': 'api-cr-1', 'message_id': 999999, 'block_index': 0, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h404.sent[0], 404)
        h404b = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h404b, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 9, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h404b.sent[0], 404)
        with mock.patch.object(history_db, 'save_code_review', side_effect=RuntimeError('db down')):
            h503 = _FakeHandler('/api/code_review')
            tutor_app.H.api_code_review(h503, {'session_id': 'api-cr-1', 'message_id': mid, 'block_index': 0, 'marked': [2], 'explanation': reason, 'action': 'check', 'verdict_choice': 'buggy'})
        self.assertEqual(h503.sent[0], 503)

    def test_chat_persists_turns_and_returns_message_ids(self):
        sid = 'api-chat-persist-1'
        h = _FakeHandler()
        raw_reply = 'Ice floats because water expands when it freezes.\n\n' + QUIZ_BLOCK
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw_reply)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Why does ice float?'})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(body['ok'])
        self.assertIsInstance(body['assistant_message_id'], int)
        self.assertIsInstance(body['user_message_id'], int)
        self.assertEqual(body['session_title'], 'Why does ice float?')
        assert_quiz_equivalent(self, body['quiz'], QUIZ)
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(data['session']['title'], 'Why does ice float?')
        self.assertEqual(len(data['messages']), 2)
        self.assertEqual(data['messages'][0]['content'], 'Why does ice float?')
        self.assertEqual(data['messages'][1]['content'], 'Ice floats because water expands when it freezes.')
        assert_quiz_equivalent(self, data['messages'][1]['quiz'], QUIZ)
        self.assertEqual(data['messages'][1]['id'], body['assistant_message_id'])
        self.assertEqual(data['messages'][1]['reasoning_effort'], 'high')
        self.assertEqual(body['reasoning_effort'], 'high')
        self.assertEqual(body['reasoning_mode'], 'auto')
        self.assertEqual(body['reasoning_why'], 'balanced explanation depth')
        # Persisted quiz answer is accepted against the returned message id.
        hq = _FakeHandler()
        tutor_app.H.api_quiz_answer(hq, {'session_id': sid, 'message_id': body['assistant_message_id'], 'answer': 1})
        self.assertEqual(hq.sent[0], 200)
        # Second turn keeps the title and lands at turn 2.
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Because steel is denser than water.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Why does steel sink?'})
        self.assertEqual(h2.sent[0], 200)
        data2 = history_db.get_session_with_messages(sid)
        self.assertEqual(len(data2['messages']), 4)
        self.assertEqual([m['turn_index'] for m in data2['messages']], [1, 1, 2, 2])
        self.assertEqual(data2['session']['title'], 'Why does ice float?')
        self.assertEqual(data2['messages'][-1]['content'], 'Because steel is denser than water.')

    def test_chat_audio_transcription_failure_returns_400_or_503(self):
        sid = 'api-chat-audio-fail-1'
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'transcribe_upload', side_effect=ValueError('bad audio')), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'audio_b64': 'QUJD', 'mime': 'audio/webm'})
        self.assertEqual(h.sent[0], 400)
        self.assertFalse(h.sent[1]['ok'])
        self.assertIn('recording', h.sent[1]['error'])
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'transcribe_upload', side_effect=RuntimeError('asr unavailable')), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'audio_b64': 'QUJD', 'mime': 'audio/webm'})
        self.assertEqual(h2.sent[0], 503)
        self.assertFalse(h2.sent[1]['ok'])
        self.assertIn('transcribe', h2.sent[1]['error'])
        self.assertIsNone(history_db.get_session_with_messages(sid))

    def test_chat_rebuilds_pi_context_from_postgres_when_pi_session_missing(self):
        sid = 'api-chat-history-1'
        history_db.save_turn(sid, 'Remember the code word MANGO-7391.', 'Got it, the code word is MANGO-7391.')
        self.assertFalse(tutor_harness.pi_session_exists(sid))
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('MANGO-7391.')) as rt, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'What was the code word?'})
        self.assertEqual(h.sent[0], 200)
        sent_message = rt.call_args[0][1]
        self.assertTrue(sent_message.startswith('[Earlier conversation in this chat.'))
        self.assertIn('Learner: Remember the code word MANGO-7391.', sent_message)
        self.assertIn('Zivo: Got it, the code word is MANGO-7391.', sent_message)
        self.assertIn('[Current learner message]\nWhat was the code word?', sent_message)
        self.assertIn('[Learner context - private background for this turn', sent_message)
        self.assertLess(sent_message.index('[Learner context'), sent_message.index('[Current learner message]'))
        self.assertEqual(history_db.get_prior_messages(sid)[-1]['content'], 'MANGO-7391.')
        self.assertEqual(len(history_db.get_session_with_messages(sid)['messages']), 4)
        self.assertEqual(history_db.get_session_meta(sid)['last_turn'], 2)
        # When Pi's own session file exists, no preamble is injected and Pi owns the memory.
        sid2 = 'api-chat-history-2'
        history_db.save_turn(sid2, 'Old turn.', 'Old answer.')
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Fresh answer.')) as rt2, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid2, 'text': 'New question?'})
        self.assertEqual(h2.sent[0], 200)
        sent2 = rt2.call_args[0][1]
        self.assertTrue(sent2.startswith('[Learner context - private background for this turn'))
        self.assertIn('Current date and time: ', sent2)
        self.assertTrue(sent2.endswith('\n\nNew question?'))
        self.assertNotIn('[Earlier conversation in this chat.', sent2)

    def test_chat_hydrates_metadata_and_pending_notes_after_restart(self):
        sid = 'api-chat-meta-1'
        history_db.save_turn(sid, 'Turn one.', 'Reply one.')
        history_db.update_session_meta(sid, {
            'last_effort': 'max', 'last_diagram_turn': 1,
            'pending_notes': ['[Illustrator note from Postgres]'], 'turn': 1,
        })
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(sid, None)
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Reply two.')) as rt, \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Turn two.'})
        self.assertEqual(h.sent[0], 200)
        sent = rt.call_args[0][1]
        self.assertIn('[Illustrator note from Postgres]', sent)
        self.assertIn('[Current learner message]\nTurn two.', sent)
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(len(data['messages']), 4)
        self.assertEqual([m['turn_index'] for m in data['messages']], [1, 1, 2, 2])
        meta = history_db.get_session_meta(sid)['metadata']
        self.assertEqual(meta.get('pending_notes'), [])
        self.assertEqual(meta.get('last_effort'), 'high')
        with tutor_app.SESS_LOCK:
            sess = tutor_app.sessions[sid]
        self.assertEqual(sess['pending_notes'], [])
        self.assertEqual(sess['turn'], 2)
        self.assertEqual(sess['last_effort'], 'high')

    def test_diagram_job_updates_history_message_with_final_svg(self):
        sid = 'api-chat-diag-1'
        saved = history_db.save_turn(sid, 'Draw density.', 'See the diagram.',
                                     diagram='<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>',
                                     diagram_engine='pi-pending')
        mid = saved['assistant_message_id']
        history_db.set_message_diagram_job(mid, 'job-placeholder')
        with tutor_app.SESS_LOCK:
            tutor_app.sessions[sid] = {'created': time.time(), 'last_used': time.time(), 'last_effort': 'max',
                                       'pending_notes': [], 'turn': 1, 'last_diagram_turn': 1}
        def good_pi(workdir, **_kw):
            (Path(workdir) / 'diagram.svg').write_text(GOOD_SVG, encoding='utf-8')
            return {'cancelled': False, 'timed_out': False, 'returncode': 0, 'elapsed': 0.1, 'events': 1}

        def fail_pi(_workdir, **_kw):
            return {'cancelled': False, 'timed_out': False, 'returncode': 1, 'elapsed': 0.1, 'events': 0, 'error': 'boom'}

        stop, threads = eta_test_support.start_workers()
        try:
            with mock.patch.object(diagram_harness, '_diagram_cache_get', return_value=None), \
                 mock.patch.object(diagram_harness, '_diagram_cache_put'), \
                 mock.patch.object(diagram_harness, 'pi_available', return_value=True), \
                 mock.patch.object(diagram_harness, '_run_pi', side_effect=good_pi), \
                 mock.patch.object(diagram_harness, 'check_svg_quality', return_value={'status': 'pass', 'errors': []}), \
                 mock.patch('learning_blocks.validate_diagram', side_effect=lambda t_: (t_, None)):
                jid = tutor_app.start_diagram_job('Draw density.', 'See the diagram.', None,
                                                  '<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>',
                                                  'raw reply', sid, recovery=False, message_id=mid)
                job = _wait_job(jid)
            self.assertEqual(job.get('status'), 'ready')
            msg = history_db.get_session_with_messages(sid)['messages'][1]
            self.assertEqual(msg['diagram'], GOOD_SVG)
            self.assertEqual(msg['diagram_engine'], 'pi')
            self.assertEqual(msg['diagram_job'], 'job-placeholder')
            self.assertTrue(any('redrawn by the illustrator' in n for n in tutor_app.sessions[sid]['pending_notes']))
            # Failed illustration stores the rough fallback on the history message.
            sid2 = 'api-chat-diag-2'
            saved2 = history_db.save_turn(sid2, 'Draw again.', 'See diagram.', diagram=None, diagram_engine='pi-pending')
            with mock.patch.object(diagram_harness, '_diagram_cache_get', return_value=None), \
                 mock.patch.object(diagram_harness, '_diagram_cache_put'), \
                 mock.patch.object(diagram_harness, 'pi_available', return_value=True), \
                 mock.patch.object(diagram_harness, '_run_pi', side_effect=fail_pi):
                jid2 = tutor_app.start_diagram_job('Draw again.', 'See diagram.', None, None, 'raw', sid2, recovery=True, message_id=saved2['assistant_message_id'])
                job2 = _wait_job(jid2)
        finally:
            eta_test_support.stop_workers(stop, threads)
        self.assertEqual(job2.get('status'), 'failed')
        self.assertEqual((job2.get('result') or {}).get('diagram'), None)
        msg2 = history_db.get_session_with_messages(sid2)['messages'][1]
        self.assertIsNone(msg2['diagram'])
        self.assertIsNone(msg2['diagram_engine'])

    def test_database_outage_returns_503_for_history_and_chat_still_works(self):
        with mock.patch.object(history_db, '_ensure_schema', side_effect=RuntimeError('postgres down')):
            h = _FakeHandler('/api/sessions')
            tutor_app.H.api_sessions(h)
            self.assertEqual(h.sent[0], 503)
            self.assertFalse(h.sent[1]['ok'])
            h2 = _FakeHandler('/api/sessions/abc12345')
            tutor_app.H.api_session_detail(h2)
            self.assertEqual(h2.sent[0], 503)
            hd = _FakeHandler('/api/sessions/abc12345')
            tutor_app.H.api_session_delete(hd)
            self.assertEqual(hd.sent[0], 503)
            hq = _FakeHandler()
            tutor_app.H.api_quiz_answer(hq, {'session_id': 'abc12345', 'message_id': 1, 'answer': 1})
            self.assertEqual(hq.sent[0], 503)
            health = history_db.health()
            self.assertFalse(health['ok'])
            self.assertIn('postgres down', health['error'])
            # Chat still answers even though no history persistence is available.
            sid = 'api-chat-dbdown-1'
            hc = _FakeHandler()
            with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
                 mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Still answering.')), \
                 mock.patch.object(tutor_app, 'pi_available', return_value=False), \
                 mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
                 mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
                tutor_app.H.api_chat(hc, {'session_id': sid, 'text': 'Hello there?'})
            self.assertEqual(hc.sent[0], 200)
            self.assertTrue(hc.sent[1]['ok'])
            self.assertEqual(hc.sent[1]['reply'], 'Still answering.')
            self.assertIsNone(hc.sent[1]['assistant_message_id'])

    def test_build_history_context_formats_and_limits(self):
        prior = [
            {'role': 'user', 'content': 'First question'},
            {'role': 'assistant', 'content': 'First answer'},
            {'role': 'user', 'content': 'Second question'},
            {'role': 'assistant', 'content': 'Second answer'},
            {'role': 'system', 'content': 'ignored'},
            {'role': 'user', 'content': '   '},
        ]
        ctx = tutor_app.build_history_context(prior, max_messages=24, max_chars=10000)
        self.assertTrue(ctx.startswith('[Earlier conversation in this chat.'))
        self.assertIn('Learner: First question', ctx)
        self.assertIn('Zivo: First answer', ctx)
        self.assertIn('Learner: Second question', ctx)
        self.assertTrue(ctx.endswith('[End of earlier conversation.]'))
        self.assertNotIn('ignored', ctx)
        small = tutor_app.build_history_context(prior, max_messages=2)
        self.assertNotIn('First question', small)
        self.assertIn('Second question', small)
        self.assertIn('Second answer', small)
        self.assertEqual(tutor_app.build_history_context([]), '')
        self.assertEqual(tutor_app.build_history_context(None), '')
        tiny = tutor_app.build_history_context(prior, max_chars=40)
        self.assertIn('Second answer', tiny)

    def test_chat_passes_turn_attachments_to_tool_and_returns_sources(self):
        sid = 'api-chat-research-1'
        att = {'id': 'att-doc-1', 'filename': 'handbook.pdf', 'text': 'The override code is ZEBRA-4417 for fire drills.',
               'chars': 50, 'truncated': False, 'format': 'pdf', 'created': time.time()}
        turn = _turn('The override code is ZEBRA-4417.\n\nI checked the attached handbook.')
        turn['sources'] = [{'n': 1, 'title': 'Safety handbook', 'url': 'https://example.com/safety?utm_source=x',
                            'site': 'example.com', 'fetched': True, 'chars': 900},
                           {'n': 2, 'title': 'Bad', 'url': 'javascript:alert(1)', 'site': 'evil'}]
        turn['tool_calls'] = [{'name': 'search_documents', 'ok': True, 'elapsed': 0.05, 'args': {'query': 'override code'}}]
        turn['tools_used'] = ['search_documents']
        captured = {}

        def fake_run(*args, **kwargs):
            att_file = kwargs.get('attachments_file')
            captured['attachments_file'] = att_file
            captured['exists'] = bool(att_file and os.path.exists(att_file))
            if att_file and os.path.exists(att_file):
                with open(att_file, encoding='utf-8') as f:
                    captured['payload'] = json.load(f)
            captured['message'] = args[1] if len(args) > 1 else ''
            out = dict(turn)
            if not att_file:
                out.pop('sources', None)
                out.pop('tool_calls', None)
                out.pop('tools_used', None)
            return out

        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'get_attachments', return_value=[att]), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'What is the override code?', 'attachments': ['att-doc-1']})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual([s['url'] for s in body['sources']], ['https://example.com/safety?utm_source=x'])
        self.assertEqual(body['tools_used'], ['search_documents'])
        self.assertTrue(captured['exists'])
        self.assertIn('ZEBRA-4417', captured['payload']['files'][0]['text'])
        self.assertEqual(captured['payload']['files'][0]['filename'], 'handbook.pdf')
        self.assertIn('ZEBRA-4417', captured['message'])
        self.assertIn('[The learner attached the following material.', captured['message'])
        self.assertFalse(os.path.exists(captured['attachments_file']))
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(data['messages'][1]['sources'][0]['title'], 'Safety handbook')
        self.assertEqual(len(data['messages'][1]['sources']), 1)
        # A follow-up without attachments gets no tool file, and missing turn fields stay safe.
        captured.clear()
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Follow up question?'})
        self.assertEqual(h2.sent[0], 200)
        self.assertIsNone(captured.get('attachments_file'))
        self.assertEqual(h2.sent[1]['sources'], [])
        self.assertEqual(h2.sent[1]['tools_used'], [])
        data2 = history_db.get_session_with_messages(sid)
        self.assertEqual(len(data2['messages']), 4)
        self.assertEqual(data2['messages'][1]['sources'][0]['url'], 'https://example.com/safety?utm_source=x')
        self.assertEqual(data2['messages'][3]['sources'], [])

    def test_dictation_stats_are_cleaned_stored_hydrated_and_logged(self):
        self.assertIsNone(history_db.clean_dictation(None))
        self.assertIsNone(history_db.clean_dictation({'wpm': 0, 'words': 10, 'audio_sec': 5}))
        self.assertIsNone(history_db.clean_dictation({'wpm': 120, 'words': 0, 'audio_sec': 5}))
        self.assertIsNone(history_db.clean_dictation({'wpm': 120, 'words': 10, 'audio_sec': 0.1}))
        self.assertIsNone(history_db.clean_dictation({'wpm': 'fast', 'words': 10, 'audio_sec': 5}))
        self.assertIsNone(history_db.clean_dictation({'wpm': float('nan'), 'words': 10, 'audio_sec': 5}))
        clean = history_db.clean_dictation({'wpm': 999, 'words': 28, 'audio_sec': 11.234, 'finish_sec': 0.078})
        self.assertEqual(clean, {'wpm': 600, 'words': 28, 'audio_sec': 11.23, 'finish_sec': 0.078})

        sid = 'sess-dict-1'
        history_db.save_turn(sid, 'I am a final year computer science student.', 'Nice to meet you.',
                             dictation={'wpm': 142, 'words': 8, 'audio_sec': 3.38, 'finish_sec': 0.08})
        history_db.save_turn(sid, 'Typed follow-up without speech.', 'Got it.')
        sid2 = 'sess-dict-2'
        history_db.save_turn(sid2, 'Second spoken turn about orbits.', 'Orbits explained.',
                             dictation={'wpm': 118, 'words': 5, 'audio_sec': 2.54, 'finish_sec': 0.05})
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(data['messages'][0]['dictation'], {'wpm': 142, 'words': 8, 'audio_sec': 3.38, 'finish_sec': 0.08})
        self.assertIsNone(data['messages'][1]['dictation'])
        self.assertIsNone(data['messages'][2]['dictation'])
        h = _FakeHandler('/api/sessions/' + sid)
        tutor_app.H.api_session_detail(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['messages'][0]['dictation']['wpm'], 142)

        log = history_db.dictation_log()
        self.assertEqual([e['wpm'] for e in log['entries']], [118, 142])
        self.assertEqual(log['entries'][0]['preview'], 'Second spoken turn about orbits.')
        self.assertEqual(log['entries'][0]['session_id'], sid2)
        self.assertTrue(log['entries'][0]['created_at'])
        self.assertEqual(log['summary']['count'], 2)
        self.assertEqual(log['summary']['latest_wpm'], 118)
        self.assertEqual(log['summary']['best_wpm'], 142)
        self.assertEqual(log['summary']['avg_wpm'], 130)
        self.assertEqual(log['summary']['total_words'], 13)
        self.assertEqual(log['summary']['total_audio_sec'], 5.9)
        hl = _FakeHandler('/api/dictation?limit=5')
        tutor_app.H.api_dictation_log(hl)
        self.assertEqual(hl.sent[0], 200)
        self.assertTrue(hl.sent[1]['ok'])
        self.assertEqual(len(hl.sent[1]['entries']), 2)
        self.assertEqual(hl.sent[1]['summary']['avg_wpm'], 130)
        with mock.patch.object(history_db, 'dictation_log', side_effect=RuntimeError('db down')):
            hd = _FakeHandler('/api/dictation')
            tutor_app.H.api_dictation_log(hd)
        self.assertEqual(hd.sent[0], 503)

    def test_chat_passes_dictation_stats_to_postgres_and_response(self):
        sid = 'api-chat-dictation-1'
        stats = {'wpm': 156, 'words': 13, 'audio_sec': 5.0, 'finish_sec': 0.09}
        text = 'One two three four five six seven eight nine ten eleven twelve thirteen'
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Spoken answer.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': text, 'voice': True, 'dictation': stats})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['dictation'], stats)
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(data['messages'][0]['dictation'], stats)
        self.assertIsNone(data['messages'][1]['dictation'])
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Second answer.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Typed follow-up', 'dictation': {'wpm': 0}})
        self.assertEqual(h2.sent[0], 200)
        self.assertIsNone(h2.sent[1]['dictation'])
        data2 = history_db.get_session_with_messages(sid)
        self.assertIsNone(data2['messages'][2]['dictation'])

    def test_message_edit_endpoint_saves_corrections_and_updates_auto_title(self):
        sid = 'api-edit-1'
        saved = history_db.save_turn(
            sid, 'Old first voice message about planets', 'Old answer.',
            dictation={'wpm': 130, 'words': 6, 'audio_sec': 2.77, 'finish_sec': 0.07},
        )
        mid = saved['user_message_id']
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'delete_pi_session') as del_pi:
            tutor_app.H.api_message_edit(h, {'session_id': sid, 'message_id': mid, 'text': 'Corrected first message about planets'})
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['message_id'], mid)
        self.assertEqual(h.sent[1]['text'], 'Corrected first message about planets')
        self.assertEqual(h.sent[1]['title'], 'Corrected first message about planets')
        del_pi.assert_called_once_with(sid)
        detail = history_db.get_session_with_messages(sid)
        self.assertEqual(detail['messages'][0]['content'], 'Corrected first message about planets')
        self.assertEqual(detail['messages'][0]['dictation']['wpm'], 130)
        self.assertEqual(detail['session']['title'], 'Corrected first message about planets')
        self.assertEqual(detail['session']['message_count'], 2)
        # Assistant messages cannot be edited; invalid payloads are rejected.
        h2 = _FakeHandler(); tutor_app.H.api_message_edit(h2, {'session_id': sid, 'message_id': saved['assistant_message_id'], 'text': 'x'})
        self.assertEqual(h2.sent[0], 404)
        h3 = _FakeHandler(); tutor_app.H.api_message_edit(h3, {'session_id': sid, 'message_id': mid, 'text': '   '})
        self.assertEqual(h3.sent[0], 400)
        h4 = _FakeHandler(); tutor_app.H.api_message_edit(h4, {'session_id': 'bad id!', 'message_id': mid, 'text': 'x'})
        self.assertEqual(h4.sent[0], 400)
        h5 = _FakeHandler(); tutor_app.H.api_message_edit(h5, {'session_id': sid, 'message_id': 'abc', 'text': 'x'})
        self.assertEqual(h5.sent[0], 400)
        h6 = _FakeHandler(); tutor_app.H.api_message_edit(h6, {'session_id': sid, 'message_id': mid, 'text': 'a' * 20001})
        self.assertEqual(h6.sent[0], 400)
        with mock.patch.object(history_db, 'update_user_message_text', side_effect=RuntimeError('db down')):
            h7 = _FakeHandler(); tutor_app.H.api_message_edit(h7, {'session_id': sid, 'message_id': mid, 'text': 'x'})
        self.assertEqual(h7.sent[0], 503)

    def test_chat_edit_reasks_latest_turn_from_clean_prior_context(self):
        sid = 'api-edit-2'
        r1 = history_db.save_turn(sid, 'First question about chemistry', 'First answer about atoms.')
        r2 = history_db.save_turn(
            sid, 'I am a final year science student from Pune.', 'Old reply for the misheard words.',
            dictation={'wpm': 150, 'words': 8, 'audio_sec': 3.2, 'finish_sec': 0.05},
        )
        u2, old_a2 = r2['user_message_id'], r2['assistant_message_id']
        captured = {}

        def fake_run(session_id, message, **kwargs):
            captured['session_id'] = session_id
            captured['message'] = message
            return _turn('Corrected computer science answer.')

        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'delete_pi_session') as del_pi, \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {
                'session_id': sid, 'text': 'I am a final year computer science student from Pune.',
                'edit_message_id': u2, 'voice': True, 'attachments': ['should-be-ignored'],
            })
        code, body = h.sent
        self.assertEqual(code, 200, body)
        self.assertTrue(body['edited'])
        self.assertEqual(body['edited_message_id'], u2)
        self.assertEqual(body['user_message_id'], u2)
        self.assertEqual(body['assistant_message_id'], old_a2)
        self.assertEqual(body['reply'], 'Corrected computer science answer.')
        self.assertEqual(body['dictation'], {'wpm': 150, 'words': 8, 'audio_sec': 3.2, 'finish_sec': 0.05})
        self.assertEqual(body['session_title'], 'First question about chemistry')
        del_pi.assert_called_once_with(sid)
        self.assertEqual(captured['session_id'], sid)
        self.assertIn('First question about chemistry', captured['message'])
        self.assertIn('First answer about atoms.', captured['message'])
        self.assertNotIn('final year science student', captured['message'])
        self.assertNotIn('Old reply for the misheard words', captured['message'])
        self.assertIn('[Current learner message]\nI am a final year computer science student from Pune.', captured['message'])
        detail = history_db.get_session_with_messages(sid)
        self.assertEqual([m['role'] for m in detail['messages']], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual([m['turn_index'] for m in detail['messages']], [1, 1, 2, 2])
        self.assertEqual(detail['messages'][2]['id'], u2)
        self.assertEqual(detail['messages'][2]['content'], 'I am a final year computer science student from Pune.')
        self.assertEqual(detail['messages'][2]['dictation']['wpm'], 150)
        self.assertEqual(detail['messages'][2]['attachments'], [])
        self.assertEqual(detail['messages'][3]['id'], body['assistant_message_id'])
        self.assertEqual(detail['messages'][3]['content'], 'Corrected computer science answer.')
        self.assertIn(old_a2, [m['id'] for m in detail['messages']])
        self.assertEqual(detail['session']['message_count'], 4)
        self.assertEqual(detail['session']['preview'], 'Corrected computer science answer.')
        self.assertEqual(detail['session']['title'], 'First question about chemistry')
        self.assertEqual(tutor_app.sessions[sid]['turn'], 2)

        # Older turns, missing messages and messages with attachments cannot be re-asked.
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('should not run')):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Change older turn', 'edit_message_id': r1['user_message_id']})
        self.assertEqual(h2.sent[0], 400)
        self.assertIn('latest turn', h2.sent[1]['error'])
        h3 = _FakeHandler()
        tutor_app.H.api_chat(h3, {'session_id': sid, 'text': 'Change nothing', 'edit_message_id': 999999})
        self.assertEqual(h3.sent[0], 404)
        h4 = _FakeHandler()
        with self.assertRaises(ValueError):
            tutor_app.H.api_chat(h4, {'session_id': sid, 'text': 'Bad id', 'edit_message_id': 'abc'})
        sid_att = 'api-edit-att'
        ra = history_db.save_turn(sid_att, 'Summarize the file', 'File summary.', attachments=[{'filename': 'notes.pdf', 'chars': 120, 'format': 'pdf'}])
        h5 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('should not run')):
            tutor_app.H.api_chat(h5, {'session_id': sid_att, 'text': 'New question about file', 'edit_message_id': ra['user_message_id']})
        self.assertEqual(h5.sent[0], 400)
        self.assertIn('attachments', h5.sent[1]['error'])

        # A Pi failure during re-ask leaves the stored turn completely untouched.
        r3 = history_db.save_turn(sid, 'Typed latest question', 'Typed latest answer.')
        before = history_db.get_session_with_messages(sid)['messages'][-2:]
        h6 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=RuntimeError('pi boom')), \
             mock.patch.object(tutor_app, 'delete_pi_session'), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True):
            with self.assertRaises(RuntimeError):
                tutor_app.H.api_chat(h6, {'session_id': sid, 'text': 'Edited typed latest question', 'edit_message_id': r3['user_message_id']})
        after = history_db.get_session_with_messages(sid)['messages'][-2:]
        self.assertEqual(before, after)
        self.assertEqual(after[0]['content'], 'Typed latest question')
        self.assertEqual(after[1]['content'], 'Typed latest answer.')

    def test_chat_default_and_speak_false_skip_tts_and_speak_true_speaks(self):
        sid = 'api-chat-quiet-1'
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Silent default reply.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('default text chat must stay silent')) as tts:
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Hello quietly'})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['reply'], 'Silent default reply.')
        self.assertIsNone(body['audio_b64'])
        self.assertEqual(body['timings']['tts_sec'], 0.0)
        tts.assert_not_called()
        hq = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Silent reply.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('tts should be skipped')) as ttsq:
            tutor_app.H.api_chat(hq, {'session_id': sid, 'text': 'Hello quietly', 'speak': False})
        code, body = hq.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['reply'], 'Silent reply.')
        self.assertIsNone(body['audio_b64'])
        self.assertEqual(body['timings']['tts_sec'], 0.0)
        ttsq.assert_not_called()
        self.assertEqual(history_db.get_session_with_messages(sid)['messages'][1]['content'], 'Silent default reply.')
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Spoken reply.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('QUJD', 0.2, 1.0)) as tts2:
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Hello aloud', 'speak': True})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['audio_b64'], 'QUJD')
        self.assertEqual(h2.sent[1]['timings']['tts_sec'], 0.2)
        tts2.assert_called_once()

    def test_chat_client_tts_skips_server_synthesis_and_returns_segments(self):
        sid = 'api-chat-client-tts-1'
        h = _FakeHandler()
        reply = 'First sentence here. Second sentence here.'
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(reply)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('client TTS must not synthesize on the server')) as tts:
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Hello aloud', 'speak': True, 'client_tts': True, 'voice_speed': 1.5})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertIsNone(body['audio_b64'])
        self.assertIsNone(body['speech_timing'])
        self.assertEqual(body['voice_speed'], 1.0)
        self.assertTrue(body['speech_more'])
        self.assertEqual([s['text'] for s in body['speech_segments']], ['First sentence here.', 'Second sentence here.'])
        tts.assert_not_called()
        # A single-sentence reply still returns one speech segment without server audio.
        h1 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('One short sentence.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('no server synthesis')):
            tutor_app.H.api_chat(h1, {'session_id': sid, 'text': 'One line', 'speak': True, 'client_tts': True})
        body1 = h1.sent[1]
        self.assertIsNone(body1['audio_b64'])
        self.assertFalse(body1['speech_more'])
        self.assertEqual(body1['speech_segments'], [{'i': 0, 'text': 'One short sentence.'}])

    def test_clean_voice_speed_validation(self):
        cc = tutor_app.clean_voice_speed
        self.assertEqual(cc(None), 1.0)
        self.assertEqual(cc(''), 1.0)
        self.assertEqual(cc(True), 1.0)
        self.assertEqual(cc(False), 1.0)
        self.assertEqual(cc('fast'), 1.0)
        self.assertEqual(cc(float('nan')), 1.0)
        self.assertEqual(cc(float('inf')), 1.0)
        self.assertEqual(cc(0.75), 0.75)
        self.assertEqual(cc('1.25'), 1.25)
        self.assertEqual(cc(1.234), 1.23)
        self.assertEqual(cc(0.1), 0.5)
        self.assertEqual(cc(-3), 0.5)
        self.assertEqual(cc(9), 2.0)
        self.assertEqual(cc('1.5'), 1.5)

    def test_chat_voice_speed_is_clamped_passed_to_tts_and_returned(self):
        sid = 'api-chat-speed-1'
        seen = []
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Spoken reply.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=lambda text, speed=1.0: (seen.append((text, speed)) or ('QUJD', 0.2, 1.0))):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Hello aloud', 'voice_speed': 1.5, 'speak': True})
            self.assertEqual(h.sent[0], 200)
            self.assertEqual(h.sent[1]['audio_b64'], 'QUJD')
            self.assertEqual(h.sent[1]['voice_speed'], 1.5)
            self.assertEqual(seen[-1], ('Spoken reply.', 1.5))
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Faster', 'voice_speed': 9, 'speak': True})
            self.assertEqual(h.sent[1]['voice_speed'], 2.0)
            self.assertEqual(seen[-1], ('Spoken reply.', 2.0))
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Bad speed', 'voice_speed': 'zoom', 'speak': True})
            self.assertEqual(h.sent[1]['voice_speed'], 1.0)
            self.assertEqual(seen[-1], ('Spoken reply.', 1.0))
            before = len(seen)
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Quiet slow', 'voice_speed': 0.75, 'speak': False})
            self.assertEqual(h.sent[1]['voice_speed'], 0.75)
            self.assertIsNone(h.sent[1]['audio_b64'])
            self.assertEqual(len(seen), before)

    def test_auto_reasoning_classifier_picks_depth_from_the_question(self):
        cases = [
            ('hi', 'low'),
            ('thanks!', 'low'),
            ('ok', 'low'),
            ('Why does ice float on water?', 'high'),
            ('Explain photosynthesis for a ten year old', 'high'),
            ('What is the capital of France?', 'minimal'),
            ('How many states are in India?', 'minimal'),
            ('Compare DNA and RNA', 'high'),
            ('Solve 2x + 5 = 13.', 'max'),
            ('Prove that the square root of 2 is irrational.', 'max'),
            ('Debug this Python function: def add(a, b): return a - b', 'max'),
            ('Explain how vaccines work, compare mRNA with protein vaccines, and list two common side effects for each.', 'max'),
            ('Explain why the sky is blue. Then explain why sunsets are red. Give two examples for each.', 'max'),
        ]
        for text, want in cases:
            effort, why = tutor_app.choose_reasoning_effort(text)
            self.assertEqual(effort, want, text)
            self.assertTrue(why and len(why) < 80, (text, why))
        self.assertEqual(tutor_app.choose_reasoning_effort('summarize this', has_attachments=True),
                         ('max', 'reading and synthesizing attached documents'))
        self.assertEqual(tutor_app.choose_reasoning_effort('why?', last_effort='max'),
                         ('max', 'short follow-up at max depth'))
        self.assertEqual(tutor_app.choose_reasoning_effort('continue', last_effort='low'),
                         ('low', 'short follow-up at low depth'))
        self.assertEqual(tutor_app.choose_reasoning_effort('thanks', last_effort='max'),
                         ('low', 'quick chat or acknowledgement'))
        self.assertEqual(tutor_app.choose_reasoning_effort('why?'),
                         ('high', 'short follow-up at high depth'))
        self.assertEqual(tutor_app.choose_reasoning_effort(''),
                         ('high', 'balanced explanation depth'))

    def test_chat_auto_reasoning_manual_override_and_progress_effort(self):
        sid = 'api-reason-1'
        captured = []

        def fake_run(session_id, message, **kwargs):
            captured.append({'thinking': kwargs.get('thinking'), 'message': message})
            return _turn('Answer from Pi.')

        def send(payload, trace_id=None):
            h = _FakeHandler()
            data = {'session_id': sid, 'text': payload['text'], 'speak': False}
            if 'reasoning_effort' in payload:
                data['reasoning_effort'] = payload['reasoning_effort']
            if trace_id:
                data['turn_id'] = trace_id
            with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
                 mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
                 mock.patch.object(tutor_app, 'pi_available', return_value=False), \
                 mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
                 mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')) as _t:
                tutor_app.H.api_chat(h, data)
            return h.sent

        code, body = send({'text': 'Solve 2x + 5 = 13 step by step.'}, 'tr-reason-1')
        self.assertEqual(code, 200)
        self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                         ('max', 'auto', 'math, analysis or multi-step reasoning'))
        self.assertEqual(captured[-1]['thinking'], 'max')
        self.assertEqual(tutor_app.progress_jobs['tr-reason-1']['effort'], 'max')
        self.assertEqual(tutor_app.progress_jobs['tr-reason-1']['reasoning_mode'], 'auto')
        hp = _FakeHandler('/api/progress?id=tr-reason-1')
        tutor_app.H.api_progress(hp)
        self.assertEqual(hp.sent[0], 200)
        self.assertEqual(hp.sent[1]['effort'], 'max')
        self.assertEqual(hp.sent[1]['reasoning_why'], 'math, analysis or multi-step reasoning')
        self.assertEqual(hp.sent[1]['reasoning_mode'], 'auto')

        code, body = send({'text': 'thanks!'})
        self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                         ('low', 'auto', 'quick chat or acknowledgement'))
        self.assertEqual(captured[-1]['thinking'], 'low')
        # Short follow-up inherits the previous chosen depth (low here).
        code, body = send({'text': 'continue'})
        self.assertEqual((body['reasoning_effort'], body['reasoning_why']),
                         ('low', 'short follow-up at low depth'))
        # Manual override: hard question at Low is honored and tagged manual.
        code, body = send({'text': 'Prove that the square root of 2 is irrational.', 'reasoning_effort': 'low'})
        self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                         ('low', 'manual', 'manual selection'))
        self.assertEqual(captured[-1]['thinking'], 'low')
        # Invalid manual values fall back to Auto, which picks balanced depth for a new why question.
        code, body = send({'text': 'Explain why ice floats.', 'reasoning_effort': 'ultra'})
        self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                         ('high', 'auto', 'balanced explanation depth'))
        self.assertEqual(captured[-1]['thinking'], 'high')
        # Environment override still applies, and an explicit request beats it.
        with mock.patch.object(tutor_app, 'FORCE_EFFORT', 'high'):
            code, body = send({'text': 'Solve 2x + 5 = 13.'})
            self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                             ('high', 'env', 'REASONING_EFFORT env override'))
            code, body = send({'text': 'Solve 2x + 5 = 13.', 'reasoning_effort': 'max'})
            self.assertEqual((body['reasoning_effort'], body['reasoning_mode'], body['reasoning_why']),
                             ('max', 'manual', 'manual selection'))
        data = history_db.get_session_with_messages(sid)
        self.assertEqual(data['messages'][1]['reasoning_effort'], 'max')
        self.assertEqual(data['messages'][-1]['reasoning_effort'], 'max')
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs.pop('tr-reason-1', None)

    def test_chat_parses_study_blocks_and_persists_them(self):
        sid = 'api-chat-blocks-1'
        study = {'blocks': [
            {'type': 'flowchart', 'title': 'Bill to law', 'nodes': [
                {'id': 'a', 'label': 'Draft', 'kind': 'start'}, {'id': 'b', 'label': 'Vote', 'kind': 'decision'}, {'id': 'c', 'label': 'Law', 'kind': 'end'}],
             'edges': [{'from': 'a', 'to': 'b'}, {'from': 'b', 'to': 'c', 'label': 'Yes'}]},
            {'type': 'flashcards', 'cards': [{'front': 'First step?', 'back': 'Drafting the bill'}, {'front': 'Who votes?', 'back': 'Both houses'}]},
            {'type': 'terms', 'items': [{'term': 'Quorum', 'meaning': 'Minimum members needed to conduct business.'}]},
        ]}
        raw = 'Here is the process.\n\n[[STUDY]]\n' + json.dumps(study) + '\n[[/STUDY]]\n\n' + QUIZ_BLOCK
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'How does a bill become law?'})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['reply'], 'Here is the process.')
        self.assertEqual([b['type'] for b in body['blocks']], ['flowchart', 'flashcards', 'terms'])
        self.assertEqual(body['blocks'][0]['edges'][1]['label'], 'Yes')
        assert_quiz_equivalent(self, body['quiz'], QUIZ)
        data = history_db.get_session_with_messages(sid)
        stored = data['messages'][1]['blocks']
        self.assertEqual([b['type'] for b in stored], ['flowchart', 'flashcards', 'terms'])
        self.assertEqual(stored[1]['cards'][0]['back'], 'Drafting the bill')
        self.assertEqual(stored[0]['nodes'][1]['kind'], 'decision')


    def test_chat_parses_codereview_study_block_and_persists_it(self):
        sid = 'api-chat-cr-1'
        raw = 'Try this code review.\n\n[[STUDY]]\n' + json.dumps({'blocks': [CODEREVIEW]}) + '\n[[/STUDY]]'
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Can I practice finding bugs in code?'})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['reply'], 'Try this code review.')
        self.assertEqual([b['type'] for b in body['blocks']], ['codereview'])
        self.assertNotIn('line', body['blocks'][0])
        self.assertNotIn('explanation', body['blocks'][0])
        data = history_db.get_session_with_messages(sid)
        stored = data['messages'][1]['blocks'][0]
        self.assertEqual(stored['type'], 'codereview')
        self.assertEqual(stored['code'], CODEREVIEW['code'])
        self.assertNotIn('line', stored)
        self.assertNotIn('fix', stored)
        self.assertEqual(data['messages'][1]['code_reviews'], {})
        saved = history_db.save_code_review(
            sid, body['assistant_message_id'], 0, [2],
            'len(items) is one past the last valid index; valid indexes are 0 through len(items) - 1.',
            'check', verdict_choice='buggy')
        self.assertEqual(saved['state']['status'], 'solved')
        # Empty spoken reply with only a codereview block gets the natural fallback.
        sid2 = 'api-chat-cr-2'
        raw_only = '[[STUDY]]\n' + json.dumps({'blocks': [CODEREVIEW]}) + '\n[[/STUDY]]'
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw_only)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid2, 'text': 'Give me a bug to find.'})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['reply'], 'Here is a short code review for you.')
        self.assertEqual(h2.sent[1]['blocks'][0]['type'], 'codereview')

    def test_chat_returns_compactions_and_persists_last_compaction_metadata(self):
        sid = 'api-chat-compact-1'
        turn = _turn('Here is the answer after compacting earlier turns.')
        turn['compactions'] = [{'reason': 'threshold', 'ok': True, 'aborted': False, 'will_retry': False,
                                'tokens_before': 760000, 'tokens_after': 42000, 'saved_tokens': 718000,
                                'summary_chars': 1200, 'elapsed': 4.2}]
        h = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=turn), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Continue our long chat.'})
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(len(body['compactions']), 1)
        self.assertEqual(body['compactions'][0]['tokens_before'], 760000)
        self.assertEqual(body['compactions'][0]['tokens_after'], 42000)
        meta = history_db.get_session_meta(sid)['metadata']
        self.assertEqual(meta['last_compaction']['reason'], 'threshold')
        self.assertEqual(meta['last_compaction']['saved_tokens'], 718000)
        self.assertIn('at', meta['last_compaction'])
        # A later turn without compaction keeps the last compaction in session metadata.
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Short follow-up.')), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Thanks, one more thing?'})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['compactions'], [])
        meta2 = history_db.get_session_meta(sid)['metadata']
        self.assertEqual(meta2['last_compaction']['saved_tokens'], 718000)
        self.assertIsNotNone(tutor_app.sessions[sid].get('last_compaction'))

    def test_build_attachment_context_is_index_free_and_query_aware(self):
        filler = '\n\n'.join(('Section %d covers routine office scheduling, forms and room booking steps. ' % i) * 20 for i in range(1, 26))
        text = filler + '\n\nThe secret launch phrase is BLUE-OTTER-77.'
        item = {'filename': 'manual.txt', 'format': 'txt', 'chars': len(text), 'truncated': False, 'text': text}
        with mock.patch.object(tutor_app, 'DOC_CONTEXT_BUDGET', 2600):
            ctx = tutor_app.build_attachment_context([item], query='secret launch phrase BLUE-OTTER-77')
        self.assertIn('Document map:', ctx)
        self.assertIn('search_documents', ctx)
        self.assertIn('BLUE-OTTER-77', ctx)
        self.assertNotIn(text, ctx)
        self.assertLess(len(ctx), 4200)
        small = tutor_app.build_attachment_context(
            [{'filename': 'small.txt', 'format': 'txt', 'chars': 11, 'text': 'hello world'}], query='hello')
        self.assertIn('===== ATTACHED FILE: small.txt (format txt, 11 chars) =====\nhello world', small)
        self.assertEqual(tutor_app.build_attachment_context([], query='x'), '')


class WritingCoachDbAndApiTests(HistoryDbBase):
    @staticmethod
    def _review_text(panel_messages, overall='Clear ideas. Practice past tense next.'):
        items = []
        for m in panel_messages:
            items.append({
                'message_id': m['id'],
                'corrected': 'Corrected: ' + m['text'],
                'improved': 'Better: ' + m['text'],
                'mistakes': [{'wrong': 'I has went', 'right': 'I went',
                              'why': 'Use the past tense of go (went), not has went.'}],
                'tips': ['Keep verbs in the past tense.'],
            })
        return json.dumps({'overall': overall, 'items': items})

    def test_learner_messages_and_writing_review_cache(self):
        r1 = history_db.save_turn('sess-w1', 'I has went to the store and buyed apples.', 'Noted.')
        r2 = history_db.save_turn('sess-w1', 'Why is the sky blue?', 'Scattering.')
        r3 = history_db.save_turn('sess-w2', 'Me and him goes to school.', 'Try again.')
        with history_db._connect() as conn:
            conn.execute("INSERT INTO messages (session_id, turn_index, role, content) "
                         "VALUES ('sess-w1', 99, 'user', %s)", ('   ',))
        data = history_db.learner_messages(limit=10)
        self.assertEqual(data['total'], 3)
        self.assertEqual([m['id'] for m in data['messages']],
                         [r3['user_message_id'], r2['user_message_id'], r1['user_message_id']])
        self.assertEqual([m['content'] for m in data['messages']],
                         ['Me and him goes to school.', 'Why is the sky blue?',
                          'I has went to the store and buyed apples.'])
        self.assertEqual(data['messages'][0]['session_id'], 'sess-w2')
        self.assertTrue(data['messages'][0]['session_title'])
        self.assertNotIn(r1['assistant_message_id'], [m['id'] for m in data['messages']])
        self.assertTrue(data['messages'][0]['created_at'])
        limited = history_db.learner_messages(limit=2)
        self.assertEqual(limited['total'], 3)
        self.assertEqual(len(limited['messages']), 2)
        self.assertEqual(limited['messages'][0]['id'], r3['user_message_id'])

        self.assertIsNone(history_db.get_writing_review('writing-missing'))
        self.assertIsNone(history_db.get_writing_review(''))
        review = {'overall': 'Good start\u2014keep going.', 'items': [
            {'message_id': r3['user_message_id'], 'original': 'Me and him goes to school.',
             'corrected': 'He and I go to school.', 'improved': 'He and I go to school together.',
             'mistakes': [], 'tips': [], 'reviewed': True}]}
        saved = history_db.save_writing_review('writing-fp-a', review, 3)
        self.assertEqual(saved['fingerprint'], 'writing-fp-a')
        self.assertEqual(saved['message_count'], 3)
        self.assertTrue(saved['created_at'])
        self.assertEqual(saved['result']['overall'], 'Good start-keep going.')
        got = history_db.get_writing_review('writing-fp-a')
        self.assertEqual(got['result'], saved['result'])
        self.assertEqual(got['message_count'], 3)
        updated = history_db.save_writing_review('writing-fp-a', {'overall': 'Updated.', 'items': []}, 2)
        self.assertEqual(history_db.get_writing_review('writing-fp-a')['result']['overall'], 'Updated.')
        self.assertEqual(updated['message_count'], 2)
        with self.assertRaises(ValueError):
            history_db.save_writing_review('', {}, 1)
        with self.assertRaises(ValueError):
            history_db.save_writing_review('writing-bad', [], 1)

        for i in range(25):
            history_db.save_writing_review('writing-bulk-%02d' % i, {'overall': 'Review %d.' % i, 'items': []}, 1)
        with history_db._connect() as conn:
            row = conn.execute('SELECT COUNT(*) AS n FROM writing_reviews').fetchone()
        self.assertEqual(int(row['n']), history_db.WRITING_REVIEW_LIMIT)
        self.assertIsNone(history_db.get_writing_review('writing-fp-a'))
        self.assertIsNone(history_db.get_writing_review('writing-bulk-00'))
        self.assertIsNotNone(history_db.get_writing_review('writing-bulk-24'))

    def test_writing_api_panel_analyze_cache_force_and_errors(self):
        h = _FakeHandler('/api/writing')
        with mock.patch.object(tutor_app, 'run_writing_review') as pi:
            tutor_app.H.api_writing_panel(h)
            self.assertEqual(h.sent[0], 200)
            empty = h.sent[1]
            self.assertTrue(empty['ok'])
            self.assertEqual(empty['messages'], [])
            self.assertEqual(empty['total_messages'], 0)
            self.assertFalse(empty['has_more'])
            self.assertEqual(empty['fingerprint'], '')
            self.assertIsNone(empty['review'])
            self.assertFalse(empty['cached'])
            he = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(he, {})
            self.assertEqual(he.sent[0], 200)
            self.assertIsNone(he.sent[1]['review'])
            pi.assert_not_called()

        history_db.save_turn('api-writing-1', 'I has went to the store and buyed apples.', 'Nice try.')
        history_db.save_turn('api-writing-2', 'Why does ice float on water?', 'Density.')
        panel_h = _FakeHandler('/api/writing')
        tutor_app.H.api_writing_panel(panel_h)
        self.assertEqual(panel_h.sent[0], 200)
        panel = panel_h.sent[1]
        self.assertEqual(len(panel['messages']), 2)
        self.assertEqual(panel['messages'][0]['text'], 'Why does ice float on water?')
        self.assertEqual(panel['messages'][1]['text'], 'I has went to the store and buyed apples.')
        self.assertEqual(panel['total_messages'], 2)
        self.assertFalse(panel['has_more'])
        self.assertTrue(panel['fingerprint'].startswith('writing-'))
        self.assertIsNone(panel['review'])

        with mock.patch.object(tutor_app, 'pi_writing_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_writing_review') as pi:
            text = self._review_text(panel['messages'])
            pi.return_value = {'text': text, 'seconds': 1.25, 'usage': {'totalTokens': 42}}
            h1 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h1, {})
            self.assertEqual(h1.sent[0], 200)
            first = h1.sent[1]
            self.assertFalse(first['cached'])
            self.assertTrue(first['saved'])
            self.assertEqual(first['seconds'], 1.25)
            self.assertEqual(first['usage'], {'totalTokens': 42})
            self.assertEqual(first['review']['overall'], 'Clear ideas. Practice past tense next.')
            self.assertEqual([i['message_id'] for i in first['review']['items']],
                             [m['id'] for m in panel['messages']])
            self.assertEqual(first['review']['items'][0]['original'], 'Why does ice float on water?')
            self.assertEqual(first['review']['items'][0]['mistakes'][0]['right'], 'I went')
            self.assertEqual(pi.call_count, 1)
            sent_prompt = pi.call_args.args[0]
            self.assertIn('Why does ice float on water?', sent_prompt)
            self.assertIn(str(panel['messages'][0]['id']), sent_prompt)
            stored = history_db.get_writing_review(panel['fingerprint'])
            self.assertEqual(stored['result'], first['review'])
            self.assertEqual(stored['message_count'], 2)

            # Same messages: second analyze returns the saved review without calling Pi again.
            h2 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h2, {})
            self.assertEqual(h2.sent[0], 200)
            self.assertTrue(h2.sent[1]['cached'])
            self.assertEqual(h2.sent[1]['review'], first['review'])
            self.assertEqual(pi.call_count, 1)

            hp = _FakeHandler('/api/writing')
            tutor_app.H.api_writing_panel(hp)
            self.assertTrue(hp.sent[1]['cached'])
            self.assertEqual(hp.sent[1]['review'], first['review'])
            self.assertTrue(hp.sent[1]['reviewed_at'])

            # Explicit Review again forces a fresh Pi call and updates the saved cache.
            forced = self._review_text(panel['messages'], overall='Forced overall.')
            pi.return_value = {'text': forced, 'seconds': 0.8, 'usage': {}}
            h3 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h3, {'force': True})
            self.assertEqual(h3.sent[0], 200)
            self.assertFalse(h3.sent[1]['cached'])
            self.assertEqual(h3.sent[1]['review']['overall'], 'Forced overall.')
            self.assertEqual(pi.call_count, 2)
            self.assertEqual(history_db.get_writing_review(panel['fingerprint'])['result']['overall'], 'Forced overall.')

            # Bad force type is rejected before any Pi work.
            hb = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(hb, {'force': 'yes'})
            self.assertEqual(hb.sent[0], 400)
            self.assertEqual(pi.call_count, 2)

            # Unusable Pi output never replaces the saved review.
            pi.return_value = {'text': 'not json', 'seconds': 0.2}
            h4 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h4, {'force': True})
            self.assertEqual(h4.sent[0], 502)
            self.assertIn('unusable review', h4.sent[1]['error'])
            self.assertEqual(pi.call_count, 3)
            self.assertEqual(history_db.get_writing_review(panel['fingerprint'])['result']['overall'], 'Forced overall.')

            # Pi runtime failures surface a retryable 502, not a crash.
            pi.side_effect = RuntimeError('Pi exploded')
            h5 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h5, {'force': True})
            self.assertEqual(h5.sent[0], 502)
            self.assertIn('Pi exploded', h5.sent[1]['error'])
            self.assertEqual(pi.call_count, 4)
            pi.side_effect = None

            # A cache write failure still returns the fresh review to the learner.
            pi.return_value = {'text': self._review_text(panel['messages'], overall='Unsaved.'), 'seconds': 0.5}
            h6 = _FakeHandler('/api/writing/analyze')
            with mock.patch.object(history_db, 'save_writing_review', side_effect=RuntimeError('disk full')):
                tutor_app.H.api_writing_analyze(h6, {'force': True})
            self.assertEqual(h6.sent[0], 200)
            self.assertFalse(h6.sent[1]['saved'])
            self.assertEqual(h6.sent[1]['review']['overall'], 'Unsaved.')
            self.assertEqual(history_db.get_writing_review(panel['fingerprint'])['result']['overall'], 'Forced overall.')

        # Pi unavailable is a clear 503.
        with mock.patch.object(tutor_app, 'pi_writing_available', return_value=False):
            h7 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h7, {'force': True})
        self.assertEqual(h7.sent[0], 503)
        self.assertIn('unavailable', h7.sent[1]['error'].lower())

        # Editing a message changes the fingerprint, so the old review is not shown.
        edited = history_db.update_user_message_text('api-writing-2', panel['messages'][0]['id'],
                                                     'Why does ice float on water, really?')
        self.assertTrue(edited)
        old_fp = panel['fingerprint']
        stale_h = _FakeHandler('/api/writing')
        tutor_app.H.api_writing_panel(stale_h)
        self.assertEqual(stale_h.sent[0], 200)
        self.assertIsNone(stale_h.sent[1]['review'])
        self.assertFalse(stale_h.sent[1]['cached'])
        self.assertNotEqual(stale_h.sent[1]['fingerprint'], old_fp)
        self.assertEqual(history_db.get_writing_review(old_fp)['result']['overall'], 'Forced overall.')

        # Database outages return 503 on both endpoints.
        with mock.patch.object(history_db, 'learner_messages', side_effect=RuntimeError('db down')):
            h8 = _FakeHandler('/api/writing')
            tutor_app.H.api_writing_panel(h8)
            h9 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h9, {})
        self.assertEqual(h8.sent[0], 503)
        self.assertEqual(h9.sent[0], 503)
        with mock.patch.object(tutor_app, 'pi_writing_available', return_value=True), \
             mock.patch.object(history_db, 'get_writing_review', side_effect=RuntimeError('db down')):
            h10 = _FakeHandler('/api/writing/analyze')
            tutor_app.H.api_writing_analyze(h10, {})
        self.assertEqual(h10.sent[0], 503)


class WorkspacePagesDbAndApiTests(HistoryDbBase):
    def _blocks_for_library(self):
        flowchart = {'type': 'flowchart', 'title': 'How a bill becomes law', 'nodes': [
            {'id': 'a', 'label': 'Draft', 'kind': 'start'}, {'id': 'b', 'label': 'Vote', 'kind': 'decision'},
            {'id': 'c', 'label': 'Law', 'kind': 'end'}], 'edges': [{'from': 'a', 'to': 'b'}, {'from': 'b', 'to': 'c', 'label': 'Yes'}]}
        mindmap = {'type': 'mindmap', 'title': 'Photosynthesis', 'center': 'Photosynthesis',
                   'branches': [{'label': 'Inputs', 'items': ['Sunlight', 'Water']}, {'label': 'Outputs', 'items': ['Glucose']}]}
        timeline = {'type': 'timeline', 'title': 'Three dates', 'events': [
            {'when': '1947', 'title': 'Independence'}, {'when': '1950', 'title': 'Republic'}]}
        compare = {'type': 'compare', 'title': 'Mitosis vs meiosis', 'columns': ['Mitosis', 'Meiosis'],
                   'rows': [{'label': 'Divisions', 'cells': ['One', 'Two']}]}
        terms = {'type': 'terms', 'title': 'Key terms', 'items': [{'term': 'Stack', 'meaning': 'LIFO'}]}
        steps = {'type': 'steps', 'title': 'Reverse a list', 'steps': [{'title': 'Slice', 'detail': 'a[::-1]'}, {'title': 'Reversed', 'detail': 'list(reversed(a))'}]}
        cards = {'type': 'flashcards', 'title': 'Key dates', 'cards': [{'front': 'When was the Constitution adopted?', 'back': '1949'}]}
        return flowchart, mindmap, timeline, compare, terms, steps, cards

    def test_study_library_collects_blocks_quiz_and_diagram_newest_first(self):
        flowchart, mindmap, timeline, compare, terms, steps, cards = self._blocks_for_library()
        r1 = history_db.save_turn('lib-1', 'How does a bill become law?', 'A bill is drafted, voted on and signed.',
                                  blocks=[flowchart, mindmap, timeline])
        history_db.save_turn('lib-1', 'Compare mitosis and meiosis with key terms and steps.',
                             'Here is the comparison.', blocks=[compare, terms, steps])
        r3 = history_db.save_turn('lib-1', 'Quiz me on flashcards and spot a code bug.',
                                  'Try this review.', blocks=[cards, CODEREVIEW], quiz=QUIZ, diagram=GOOD_SVG)
        history_db.save_turn('lib-2', 'Plain answer without visual aids.', 'Just a paragraph.')
        lib = history_db.study_library()
        types = [i['type'] for i in lib['items']]
        self.assertEqual(types, ['flashcards', 'codereview', 'quiz', 'diagram',
                                 'compare', 'terms', 'steps', 'flowchart', 'mindmap', 'timeline'])
        self.assertEqual(lib['total_items'], 10)
        for key in ('flowchart', 'mindmap', 'timeline', 'compare', 'terms', 'steps', 'flashcards', 'codereview', 'quiz', 'diagram'):
            self.assertEqual(lib['counts'][key], 1, key)
        newest = lib['items'][0]
        self.assertEqual(newest['session_id'], 'lib-1')
        self.assertEqual(newest['session_title'], 'How does a bill become law?')
        self.assertEqual(newest['label'], 'Flashcards')
        self.assertEqual(newest['meta'], '1 card')
        self.assertIn('Constitution', newest['preview'])
        self.assertTrue(newest['created_at'])
        cr = lib['items'][1]
        self.assertEqual((cr['category'], cr['label'], cr['title']), ('study', 'Code review', 'Check this Python function'))
        self.assertEqual(cr['meta'], 'Python - 2 lines')
        self.assertIn('last item', cr['preview'])
        self.assertNotIn('len(items) - 1', cr['preview'])
        quiz = lib['items'][2]
        self.assertEqual((quiz['category'], quiz['label']), ('quiz', 'Quick check'))
        self.assertEqual(quiz['meta'], '4 choices')
        self.assertIn('Water molecules', quiz['preview'])
        diagram = lib['items'][3]
        self.assertEqual((diagram['category'], diagram['label'], diagram['title']), ('diagram', 'Diagram', 'Density'))
        by_type = {i['type']: i for i in lib['items'][4:]}
        self.assertEqual(by_type['compare']['meta'], '1 row across 2 columns')
        self.assertEqual(by_type['compare']['preview'], 'Mitosis vs Meiosis')
        self.assertEqual(by_type['terms']['meta'], '1 term')
        self.assertEqual(by_type['terms']['preview'], 'Stack')
        self.assertEqual(by_type['steps']['meta'], '2 steps')
        self.assertIn('Slice', by_type['steps']['preview'])
        self.assertEqual(by_type['timeline']['meta'], '2 events')
        self.assertIn('1947: Independence', by_type['timeline']['preview'])
        self.assertEqual(by_type['mindmap']['meta'], '2 branches')
        self.assertIn('Inputs', by_type['mindmap']['preview'])
        self.assertEqual(by_type['flowchart']['meta'], '3 steps - 2 arrows')
        self.assertEqual(by_type['flowchart']['title'], 'How a bill becomes law')
        h = _FakeHandler('/api/library')
        tutor_app.H.api_library(h)
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['ok'])
        self.assertEqual(len(h.sent[1]['items']), 10)
        self.assertEqual(h.sent[1]['counts']['codereview'], 1)
        with mock.patch.object(history_db, 'study_library', side_effect=RuntimeError('db down')):
            hd = _FakeHandler('/api/library')
            tutor_app.H.api_library(hd)
        self.assertEqual(hd.sent[0], 503)

    def test_insights_aggregates_progress_week_and_recent_chats(self):
        flowchart, _, _, _, _, _, cards = self._blocks_for_library()
        r1 = history_db.save_turn('ins-1', 'Teach me how a bill becomes law.', 'A bill is drafted and voted on.',
                                  blocks=[flowchart], quiz=QUIZ, diagram=GOOD_SVG,
                                  dictation={'wpm': 120, 'words': 6, 'audio_sec': 3.0, 'finish_sec': 0.05})
        history_db.save_quiz_answer('ins-1', r1['assistant_message_id'], 1)
        r2 = history_db.save_turn('ins-1', 'Give me a code review.', 'Try this review.',
                                  blocks=[CODEREVIEW, cards], dictation={'wpm': 100, 'words': 4, 'audio_sec': 2.4, 'finish_sec': 0.05})
        saved = history_db.save_code_review(
            'ins-1', r2['assistant_message_id'], 0, [2],
            'len(items) is one past the last valid index; valid indexes are 0 through len(items) - 1.',
            'check', verdict_choice='buggy')
        self.assertEqual(saved['state']['status'], 'solved')
        history_db.save_turn('ins-2', 'Why is the sky blue?', 'Rayleigh scattering.')
        history_db.save_writing_review('writing-ins-fp', {'overall': 'Good.', 'items': []}, 3)

        data = history_db.insights()
        self.assertEqual(data['totals']['sessions'], 2)
        self.assertEqual(data['totals']['messages'], 6)
        self.assertEqual(data['totals']['user_messages'], 3)
        self.assertEqual(data['totals']['assistant_messages'], 3)
        self.assertEqual(data['study']['flowchart'], 1)
        self.assertEqual(data['study']['codereview'], 1)
        self.assertEqual(data['study']['flashcards'], 1)
        self.assertEqual(data['totals']['study_blocks'], 3)
        self.assertEqual(data['quizzes'], {'total': 1, 'answered': 1})
        self.assertEqual(data['totals']['diagrams'], 1)
        self.assertEqual(data['code_review']['solved'], 1)
        self.assertEqual(data['code_review']['total'], 1)
        self.assertEqual(data['dictation']['count'], 2)
        self.assertEqual(data['dictation']['avg_wpm'], 110)
        self.assertEqual(data['dictation']['best_wpm'], 120)
        self.assertEqual(data['dictation']['latest_wpm'], 100)
        self.assertEqual(data['dictation']['total_words'], 10)
        self.assertEqual(data['dictation']['total_audio_sec'], 5.4)
        self.assertEqual(data['writing']['reviews'], 1)
        self.assertEqual(data['writing']['reviewed_messages'], 3)
        self.assertTrue(data['writing']['last_reviewed_at'])
        self.assertEqual(len(data['week']['days']), 7)
        self.assertEqual(data['week']['total_user_messages'], 3)
        self.assertEqual(data['week']['total_messages'], 6)
        self.assertEqual(data['week']['total_dictations'], 2)
        today_cell = data['week']['days'][-1]
        self.assertEqual(today_cell['user_messages'], 3)
        self.assertEqual(today_cell['assistant_messages'], 3)
        self.assertEqual(today_cell['dictations'], 2)
        self.assertEqual(data['recent_chats'][0]['id'], 'ins-2')
        self.assertEqual(len(data['recent_chats']), 2)
        self.assertTrue(data['recent_chats'][0]['title'])
        self.assertTrue(data['generated_at'])
        h = _FakeHandler('/api/insights')
        tutor_app.H.api_insights(h)
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]['ok'])
        self.assertEqual(h.sent[1]['totals']['study_blocks'], 3)
        with mock.patch.object(history_db, 'insights', side_effect=RuntimeError('db down')):
            hd = _FakeHandler('/api/insights')
            tutor_app.H.api_insights(hd)
        self.assertEqual(hd.sent[0], 503)

    def test_library_and_insights_empty_state(self):
        lib = history_db.study_library()
        self.assertEqual(lib['items'], [])
        self.assertEqual(lib['total_items'], 0)
        self.assertEqual(set(lib['counts'].keys()),
                         {'flowchart', 'mindmap', 'timeline', 'compare', 'terms', 'steps', 'flashcards', 'codereview', 'cloze', 'shortanswer', 'worked', 'graph', 'sql', 'mnemonic', 'quiz', 'diagram'})
        data = history_db.insights()
        self.assertEqual(data['totals']['sessions'], 0)
        self.assertEqual(data['totals']['messages'], 0)
        self.assertEqual(data['study']['flashcards'], 0)
        self.assertEqual(data['week']['total_messages'], 0)
        self.assertEqual([d['messages'] if 'messages' in d else d['user_messages'] + d['assistant_messages'] for d in data['week']['days']], [0] * 7)
        self.assertEqual(data['recent_chats'], [])
        h = _FakeHandler('/api/library'); tutor_app.H.api_library(h)
        self.assertEqual((h.sent[0], h.sent[1]['items']), (200, []))
        h2 = _FakeHandler('/api/insights'); tutor_app.H.api_insights(h2)
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['totals']['messages'], 0)


class LearnerMemoryDbAndApiTests(HistoryDbBase):
    def test_profile_defaults_partial_update_skip_and_validation(self):
        p0 = history_db.get_learner_profile()
        self.assertEqual(p0['name'], '')
        self.assertEqual(p0['location'], '')
        self.assertEqual(p0['profession'], '')
        self.assertEqual(p0['about'], '')
        self.assertFalse(p0['onboarded'])
        self.assertIsNone(p0['updated_at'])
        p1 = history_db.update_learner_profile({'name': '  Asha  ', 'location': 'Pune, India', 'profession': 'Teacher', 'about': 'Loves\nphysics'})
        self.assertEqual(p1['name'], 'Asha')
        self.assertEqual(p1['location'], 'Pune, India')
        self.assertEqual(p1['profession'], 'Teacher')
        self.assertEqual(p1['about'], 'Loves physics')
        self.assertFalse(p1['onboarded'])
        self.assertTrue(p1['updated_at'])
        p2 = history_db.update_learner_profile({'location': 'Mumbai', 'onboarded': True})
        self.assertEqual(p2['name'], 'Asha')
        self.assertEqual(p2['location'], 'Mumbai')
        self.assertTrue(p2['onboarded'])
        self.assertEqual(p2['profession'], 'Teacher')
        # Same values with no onboarding change returns the row unchanged.
        p2b = history_db.update_learner_profile({'name': 'Asha'})
        self.assertEqual(p2b['updated_at'], p2['updated_at'])
        long_name = 'A' * 150
        p3 = history_db.update_learner_profile({'name': long_name, 'about': 'Uses ' + chr(0x2014) + ' a lot'})
        self.assertEqual(len(p3['name']), 80)
        self.assertEqual(p3['about'], 'Uses - a lot')
        p3b = history_db.update_learner_profile({'diagram_style': 'cartoon'})
        self.assertEqual(p3b['diagram_style'], 'cartoon')
        self.assertEqual(p3b['prefs']['diagram_style'], 'cartoon')
        p3c = history_db.update_learner_profile({'prefs': {'diagram_style': 'clean'}})
        self.assertEqual(p3c['diagram_style'], 'clean')
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'diagram_style': 'sketchy'})
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'name': 123})
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'onboarded': 'yes'})
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({})
        # Skip onboarding with no fields through the API stores onboarded true only.
        sid = 'memory-skip'
        h0 = _FakeHandler('/api/profile')
        tutor_app.H.api_profile(h0)
        self.assertEqual(h0.sent[0], 200)
        self.assertEqual(h0.sent[1]['profile']['name'], 'A' * 80)
        self.assertEqual(h0.sent[1]['profile']['diagram_style'], 'clean')
        self.assertTrue(h0.sent[1]['profile']['onboarded'])
        hs_style = _FakeHandler('/api/profile')
        tutor_app.H.api_profile_save(hs_style, {'diagram_style': 'cartoon'})
        self.assertEqual(hs_style.sent[0], 200)
        self.assertEqual(hs_style.sent[1]['profile']['diagram_style'], 'cartoon')
        hb_style = _FakeHandler('/api/profile')
        with self.assertRaises(ValueError):
            tutor_app.H.api_profile_save(hb_style, {'diagram_style': 'bogus'})
        h_skip = _FakeHandler('/api/profile')
        tutor_app.H.api_profile_save(h_skip, {'onboarded': True})
        self.assertEqual(h_skip.sent[0], 200)
        self.assertTrue(h_skip.sent[1]['profile']['onboarded'])

    def test_memories_add_dedupe_update_delete_cap_and_validation(self):
        m1 = history_db.add_learner_memory('  Prepares for exams  ', kind='goal', source='manual')
        self.assertTrue(m1['id'] > 0)
        self.assertEqual(m1['text'], 'Prepares for exams')
        self.assertEqual(m1['kind'], 'goal')
        self.assertEqual(m1['source'], 'manual')
        dup = history_db.add_learner_memory('prepares   FOR exams', kind='fact', source='chat')
        self.assertEqual(dup['id'], m1['id'])
        self.assertEqual(dup['kind'], 'goal')
        self.assertEqual(len(history_db.list_learner_memories()), 1)
        long_text = 'B' * 300
        m2 = history_db.add_learner_memory(long_text, kind='preference')
        self.assertEqual(len(m2['text']), history_db.LEARNER_MEMORY_TEXT_LIMIT)
        m3 = history_db.add_learner_memory('Uses em ' + chr(0x2014) + ' dash' if False else 'Likes ' + chr(0x2014) + ' short answers')
        self.assertEqual(m3['text'], 'Likes - short answers')
        self.assertEqual(m3['source'], 'manual')
        listed = history_db.list_learner_memories()
        self.assertEqual([m['id'] for m in listed], [m3['id'], m2['id'], m1['id']])
        with self.assertRaises(ValueError):
            history_db.add_learner_memory('   ')
        with self.assertRaises(ValueError):
            history_db.add_learner_memory('Valid', kind='secret')
        with self.assertRaises(ValueError):
            history_db.add_learner_memory(42)
        up = history_db.update_learner_memory(m1['id'], {'text': 'Prepares for final exams', 'kind': 'identity'})
        self.assertEqual(up['text'], 'Prepares for final exams')
        self.assertEqual(up['kind'], 'identity')
        self.assertIsNone(history_db.update_learner_memory(999999, {'text': 'Nope'}))
        with self.assertRaises(ValueError):
            history_db.update_learner_memory(m1['id'], {'text': 'Likes - short answers'})
        with self.assertRaises(ValueError):
            history_db.update_learner_memory(m1['id'], {})
        self.assertTrue(history_db.delete_learner_memory(m1['id']))
        self.assertFalse(history_db.delete_learner_memory(m1['id']))
        self.assertFalse(history_db.delete_learner_memory('bad'))
        with mock.patch.object(history_db, 'LEARNER_MEMORY_MAX', 4):
            for i in range(6):
                history_db.add_learner_memory('Memory number %d' % i)
        kept = [m['text'] for m in history_db.list_learner_memories(limit=20)]
        self.assertEqual(len(kept), 4)
        self.assertEqual(kept[0], 'Memory number 5')
        self.assertNotIn('Memory number 0', kept)

    def test_apply_pi_updates_and_context_block(self):
        res = history_db.apply_learner_memory_updates(
            {'name': 'Benito', 'location': 'Pune', 'profession': '', 'about': 5},
            [{'text': 'Builds Python projects.', 'kind': 'goal'}, 'Prefers one short example first.',
             {'text': ''}, {'nope': True}, 17],
        )
        self.assertEqual(res['updated_fields'], ['name', 'location'])
        self.assertEqual(res['profile']['name'], 'Benito')
        self.assertEqual(res['profile']['location'], 'Pune')
        self.assertTrue(res['profile']['onboarded'])
        self.assertEqual([m['text'] for m in res['memories_added']],
                         ['Builds Python projects.', 'Prefers one short example first.'])
        self.assertEqual([m['kind'] for m in res['memories_added']], ['goal', 'fact'])
        self.assertEqual([m['source'] for m in res['memories_added']], ['chat', 'chat'])
        res2 = history_db.apply_learner_memory_updates(
            {'name': 'Benito', 'location': 'Mumbai'},
            ['builds python projects.', {'text': 'New goal: finish portfolio.', 'kind': 'goal'}],
        )
        self.assertEqual(res2['updated_fields'], ['location'])
        self.assertEqual(len(res2['memories_added']), 1)
        self.assertEqual(res2['profile']['location'], 'Mumbai')
        res3 = history_db.apply_learner_memory_updates({'name': 'Benito'}, ['PREFERS one short example first.'])
        self.assertEqual(res3['updated_fields'], [])
        self.assertEqual(res3['memories_added'], [])
        from datetime import datetime, timezone, timedelta
        now = datetime(2026, 12, 18, 7, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        ctx = tutor_app.build_learner_context(res2['profile'], history_db.list_learner_memories(), now=now)
        self.assertIn('Current date and time: Friday, 18 December 2026, 07:15', ctx)
        self.assertIn('UTC+05:30', ctx)
        self.assertIn('Name: Benito', ctx)
        self.assertIn('Location: Mumbai', ctx)
        self.assertIn('[goal] New goal: finish portfolio.', ctx)
        self.assertIn('[fact] Prefers one short example first.', ctx)
        self.assertIn('[goal] Builds Python projects.', ctx)
        self.assertNotIn('UTC+05:30, UTC+05:30', ctx)
        self.assertIn('remember_learner', ctx)
        self.assertIn('get_current_datetime', ctx)
        empty_ctx = tutor_app.build_learner_context({}, [], now=now)
        self.assertIn('About the learner: (not shared yet)', empty_ctx)
        self.assertIn('has not shared profile details', empty_ctx)
        self.assertIn('Current date and time:', empty_ctx)

    def test_profile_and_memory_api_ok_bad_and_503(self):
        h = _FakeHandler('/api/profile')
        tutor_app.H.api_profile(h)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['profile']['name'], '')
        self.assertEqual(h.sent[1]['memories'], [])
        hs = _FakeHandler('/api/profile')
        tutor_app.H.api_profile_save(hs, {'name': 'Benito', 'location': 'Pune', 'profession': 'CS student', 'about': 'Final year'})
        self.assertEqual(hs.sent[0], 200)
        self.assertEqual(hs.sent[1]['profile']['name'], 'Benito')
        self.assertTrue(hs.sent[1]['profile']['onboarded'])
        with self.assertRaises(ValueError):
            tutor_app.H.api_profile_save(_FakeHandler('/api/profile'), {'name': 42})
        with self.assertRaises(ValueError):
            tutor_app.H.api_profile_save(_FakeHandler('/api/profile'), {'onboarded': 'yes'})
        with self.assertRaises(ValueError):
            tutor_app.H.api_profile_save(_FakeHandler('/api/profile'), {'unknown': 'x'})
        with mock.patch.object(history_db, 'get_learner_profile', side_effect=RuntimeError('db down')):
            hd = _FakeHandler('/api/profile')
            tutor_app.H.api_profile(hd)
        self.assertEqual(hd.sent[0], 503)
        with mock.patch.object(history_db, 'update_learner_profile', side_effect=RuntimeError('db down')):
            hs2 = _FakeHandler('/api/profile')
            tutor_app.H.api_profile_save(hs2, {'name': 'X'})
        self.assertEqual(hs2.sent[0], 503)
        ha = _FakeHandler('/api/memories')
        tutor_app.H.api_memory_add(ha, {'text': 'Prefers short answers.'})
        self.assertEqual(ha.sent[0], 200)
        self.assertTrue(ha.sent[1]['created'])
        mid = ha.sent[1]['memory']['id']
        self.assertEqual(ha.sent[1]['memory']['kind'], 'fact')
        self.assertEqual(ha.sent[1]['memory']['source'], 'manual')
        ha2 = _FakeHandler('/api/memories')
        tutor_app.H.api_memory_add(ha2, {'text': 'prefers short answers.', 'kind': 'preference'})
        self.assertEqual(ha2.sent[0], 200)
        self.assertFalse(ha2.sent[1]['created'])
        self.assertEqual(ha2.sent[1]['memory']['id'], mid)
        with self.assertRaises(ValueError):
            tutor_app.H.api_memory_add(_FakeHandler('/api/memories'), {'text': '   '})
        with self.assertRaises(ValueError):
            tutor_app.H.api_memory_add(_FakeHandler('/api/memories'), {'text': 'Hello', 'kind': 'bogus'})
        with self.assertRaises(ValueError):
            tutor_app.H.api_memory_add(_FakeHandler('/api/memories'), {'kind': 'fact'})
        hu = _FakeHandler('/api/memories/1')
        tutor_app.H.api_memory_update(hu, mid, {'text': 'Prefers one short example.', 'kind': 'preference'})
        self.assertEqual(hu.sent[0], 200)
        self.assertEqual(hu.sent[1]['memory']['text'], 'Prefers one short example.')
        self.assertEqual(hu.sent[1]['memory']['kind'], 'preference')
        hum = _FakeHandler('/api/memories/999')
        tutor_app.H.api_memory_update(hum, 999999, {'text': 'Missing'})
        self.assertEqual(hum.sent[0], 404)
        with self.assertRaises(ValueError):
            tutor_app.H.api_memory_update(_FakeHandler('/api/memories/1'), mid, {})
        hd1 = _FakeHandler('/api/memories/1')
        tutor_app.H.api_memory_delete(hd1, mid)
        self.assertEqual(hd1.sent[0], 200)
        self.assertTrue(hd1.sent[1]['deleted'])
        self.assertEqual(hd1.sent[1]['memories'], [])
        hd2 = _FakeHandler('/api/memories/1')
        tutor_app.H.api_memory_delete(hd2, mid)
        self.assertEqual(hd2.sent[0], 404)
        with mock.patch.object(history_db, '_insert_memory', side_effect=RuntimeError('db down')):
            hdb = _FakeHandler('/api/memories')
            tutor_app.H.api_memory_add(hdb, {'text': 'Will fail'})
        self.assertEqual(hdb.sent[0], 503)
        with mock.patch.object(history_db, 'delete_learner_memory', side_effect=RuntimeError('db down')):
            hdb2 = _FakeHandler('/api/memories/1')
            tutor_app.H.api_memory_delete(hdb2, 1)
        self.assertEqual(hdb2.sent[0], 503)

    def test_chat_injects_learner_context_and_applies_pi_memory_updates(self):
        sid = 'memory-chat-1'
        profile = {'name': 'Benito', 'location': 'Pune', 'profession': 'CS student', 'about': '', 'onboarded': True, 'updated_at': 'x'}
        mem = {'id': 7, 'text': 'Prefers short answers with one example.', 'kind': 'preference', 'source': 'chat', 'created_at': 'x', 'updated_at': 'x'}
        turn = dict(_turn('Hi Benito!'))
        turn['memory_updates'] = {
            'profile': {'name': 'Benito', 'location': 'Pune'},
            'memories': [{'text': 'Builds a Python project.', 'kind': 'goal'}],
        }
        h = _FakeHandler()
        with mock.patch.object(tutor_app.history_db, 'get_learner_profile', return_value=profile), \
             mock.patch.object(tutor_app.history_db, 'list_learner_memories', side_effect=[
                 [mem], [mem], [mem, {'id': 8, 'text': 'Builds a Python project.', 'kind': 'goal', 'source': 'chat', 'created_at': 'y', 'updated_at': 'y'}]]), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=turn) as rt, \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)), \
             mock.patch.object(tutor_app.history_db, 'apply_learner_memory_updates', return_value={
                 'profile': profile, 'updated_fields': ['name', 'location'],
                 'memories_added': [{'id': 8, 'text': 'Builds a Python project.', 'kind': 'goal', 'source': 'chat', 'created_at': 'y', 'updated_at': 'y'}]}) as apply_mu:
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': "I'm Benito from Pune."})
        self.assertEqual(h.sent[0], 200)
        sent = rt.call_args[0][1]
        self.assertTrue(sent.startswith('[Learner context - private background for this turn'))
        self.assertIn('Name: Benito', sent)
        self.assertIn('Location: Pune', sent)
        self.assertIn('[preference] Prefers short answers with one example.', sent)
        self.assertIn('Current date and time: ', sent)
        self.assertTrue(sent.endswith("\n\nI'm Benito from Pune."))
        apply_mu.assert_called_once()
        body = h.sent[1]
        self.assertEqual(body['reply'], 'Hi Benito!')
        self.assertEqual(body['memory']['profile_updated'], ['name', 'location'])
        self.assertEqual(len(body['memory']['memories_added']), 1)
        self.assertEqual(body['memory']['memories_added'][0]['id'], 8)
        self.assertEqual(len(body['memory']['memories']), 2)
        self.assertEqual(body['memory']['profile']['name'], 'Benito')
        # DB-backed run applies the real updates too.
        sid2 = 'memory-chat-2'
        turn2 = dict(_turn('Great to meet you, Asha.'))
        turn2['memory_updates'] = {'profile': {'name': 'Asha', 'location': 'Pune', 'profession': 'Teacher'},
                                  'memories': [{'text': 'Teaches physics.', 'kind': 'fact'}]}
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=turn2), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h2, {'session_id': sid2, 'text': 'I am Asha from Pune, a teacher.'})
        self.assertEqual(h2.sent[0], 200)
        body2 = h2.sent[1]
        self.assertEqual(body2['memory']['profile_updated'], ['name', 'location', 'profession'])
        self.assertEqual(body2['memory']['memories_added'][0]['text'], 'Teaches physics.')
        self.assertEqual(history_db.get_learner_profile()['name'], 'Asha')
        self.assertTrue(history_db.get_learner_profile()['onboarded'])
        self.assertEqual([m['text'] for m in history_db.list_learner_memories()], ['Teaches physics.'])
        # A plain turn with no memory updates reports empty memory lists.
        h3 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('Plain reply.')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)):
            tutor_app.H.api_chat(h3, {'session_id': 'memory-chat-3', 'text': 'Explain gravity.'})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(h3.sent[1]['memory']['profile_updated'], [])
        self.assertEqual(h3.sent[1]['memory']['memories_added'], [])
        self.assertEqual(history_db.get_learner_profile()['name'], 'Asha')


class AIRuntimeIntegrationTests(HistoryDbBase):
    def tearDown(self):
        try:
            history_db.clear_answer_cache()
        except Exception:
            pass
        super().tearDown()

    def test_answer_cache_roundtrip_and_api_chat_hit_skips_pi(self):
        import hashlib
        history_db.clear_answer_cache()
        text_body = 'Photosynthesis converts light energy into chemical energy.'
        sha = 'b' * 64
        aid = tutor_app.store_attachment('biology-notes.txt', text_body, {'format': 'txt'}, 'txt',
                                         sha256=sha, bytes_len=len(text_body))['id']
        sid1 = 'cache-sess-one'
        sid2 = 'cache-sess-two'
        q = 'What does photosynthesis convert light energy into?'
        h1 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn('It stores chemical energy.')) as rt, \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h1, {'session_id': sid1, 'text': q, 'attachments': [aid], 'speak': False})
        self.assertEqual(h1.sent[0], 200)
        body1 = h1.sent[1]
        self.assertEqual(body1['reply'], 'It stores chemical energy.')
        self.assertEqual(body1['answer_cache']['hit'], False)
        self.assertTrue(body1['answer_cache']['stored'])
        self.assertEqual(rt.call_count, 1)
        row = history_db.get_answer_cache(tutor_app.answer_cache_key(
            q, [sha], effort=body1['reasoning_effort'], persona='default', goal_space_id=None,
            profile={}, memories=[]))
        self.assertIsNotNone(row)
        self.assertEqual(row['reply'], 'It stores chemical energy.')
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('should hit cache')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h2, {'session_id': sid2, 'text': '  what does photosynthesis CONVERT light energy into?! ',
                                      'attachments': [aid], 'speak': False})
        self.assertEqual(h2.sent[0], 200)
        body2 = h2.sent[1]
        self.assertEqual(body2['reply'], 'It stores chemical energy.')
        self.assertTrue(body2['answer_cache']['hit'])
        self.assertGreaterEqual(body2['answer_cache']['hits'], 2)
        self.assertFalse(body2['answer_cache']['stored'])
        stored = history_db.get_session_with_messages(sid2)
        self.assertEqual(stored['messages'][1]['content'], 'It stores chemical energy.')

    def test_answer_cache_persists_and_reuses_followup_suggestions(self):
        history_db.clear_answer_cache()
        sid1 = 'cache-follow-one'
        sid2 = 'cache-follow-two'
        q = 'What does chlorophyll do in photosynthesis?'
        questions = ['How does chlorophyll absorb light?', 'What happens to oxygen at night?']
        raw = ('Chlorophyll absorbs light energy so plants can turn carbon dioxide and water into glucose.\n\n'
               '[[FOLLOWUP]]\n' + json.dumps({'questions': questions}) + '\n[[/FOLLOWUP]]')
        h1 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1', 'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw)), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h1, {'session_id': sid1, 'text': q, 'speak': False})
        self.assertEqual(h1.sent[0], 200)
        body1 = h1.sent[1]
        self.assertEqual(body1['reply'], 'Chlorophyll absorbs light energy so plants can turn carbon dioxide and water into glucose.')
        self.assertEqual(body1['followups'], questions)
        self.assertTrue(body1['answer_cache']['stored'])
        row = history_db.get_answer_cache(tutor_app.answer_cache_key(
            q, [], effort=body1['reasoning_effort'], persona='default', goal_space_id=None,
            profile={}, memories=[]))
        self.assertIsNotNone(row)
        self.assertEqual(row['followups'], questions)
        stored1 = history_db.get_session_with_messages(sid1)
        self.assertEqual(stored1['messages'][1]['followups'], questions)

        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1', 'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('should hit cache')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h2, {'session_id': sid2, 'text': '  what does CHLOROPHYLL do in photosynthesis?! ', 'speak': False})
        self.assertEqual(h2.sent[0], 200)
        body2 = h2.sent[1]
        self.assertTrue(body2['answer_cache']['hit'])
        self.assertEqual(body2['followups'], questions)
        stored2 = history_db.get_session_with_messages(sid2)
        self.assertEqual(stored2['messages'][1]['followups'], questions)
        self.assertEqual(stored2['messages'][1]['content'], body1['reply'])

        # A cached row from before followups existed still gets useful fallback prompts.
        history_db.put_answer_cache(tutor_app.answer_cache_key(
            q, [], effort=body1['reasoning_effort'], persona='default', goal_space_id=None,
            profile={}, memories=[]), session_id=sid1, question=q,
            reply='Chlorophyll absorbs light energy so plants can make glucose from carbon dioxide and water in the chloroplast.',
            reasoning_effort=body1['reasoning_effort'])
        h3 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1', 'ZIVO_PI_DIAGRAM': '0', 'ZIVO_AUTO_DIAGRAM': '0'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('should hit cache')), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h3, {'session_id': 'cache-follow-three', 'text': q, 'speak': False})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(len(h3.sent[1]['followups']), 3)

    def test_answer_cache_single_flight_coalesces_identical_concurrent_questions(self):
        import threading as _threading
        history_db.clear_answer_cache()
        q = 'What is the chemical symbol for gold?'
        started = _threading.Event()

        def fake_run(session_id, message, **kwargs):
            started.set()
            time.sleep(0.25)
            return _turn('The symbol for gold is Au.')

        h1 = _FakeHandler()
        h2 = _FakeHandler()
        with mock.patch.dict(os.environ, {'ZIVO_ANSWER_CACHE': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run) as rt, \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            t1 = _threading.Thread(target=lambda: tutor_app.H.api_chat(
                h1, {'session_id': 'singleflight-one', 'text': q, 'speak': False}))
            t1.start()
            self.assertTrue(started.wait(2.0))
            t2 = _threading.Thread(target=lambda: tutor_app.H.api_chat(
                h2, {'session_id': 'singleflight-two', 'text': q, 'speak': False}))
            t2.start()
            t1.join(5.0); t2.join(5.0)
        self.assertEqual(h1.sent[0], 200)
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h1.sent[1]['reply'], 'The symbol for gold is Au.')
        self.assertEqual(h2.sent[1]['reply'], 'The symbol for gold is Au.')
        self.assertEqual(rt.call_count, 1)
        metas = [h1.sent[1]['answer_cache'], h2.sent[1]['answer_cache']]
        self.assertTrue(any(m.get('coalesced') or m.get('hit') for m in metas), metas)
        self.assertEqual(history_db.get_session_with_messages('singleflight-two')['messages'][1]['content'],
                         'The symbol for gold is Au.')

    def test_answer_cache_key_normalizes_question_and_tracks_context(self):
        k1 = tutor_app.answer_cache_key('  What  IS photosynthesis?! ', ['b' * 64], effort='high', persona='default',
                                        goal_space_id=None, profile={'name': 'Asha'}, memories=[{'text': 'Likes examples'}])
        k2 = tutor_app.answer_cache_key('what is photosynthesis', ['b' * 64], effort='high', persona='default',
                                        goal_space_id=None, profile={'name': 'Asha'}, memories=[{'text': 'Likes examples'}])
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, tutor_app.answer_cache_key('what is photosynthesis', ['c' * 64], effort='high', persona='default',
                                                           goal_space_id=None, profile={'name': 'Asha'}, memories=[{'text': 'Likes examples'}]))
        self.assertNotEqual(k1, tutor_app.answer_cache_key('what is photosynthesis', ['b' * 64], effort='high', persona='default',
                                                           goal_space_id=None, profile={'name': 'Benito'}, memories=[{'text': 'Likes examples'}]))
        self.assertNotEqual(k1, tutor_app.answer_cache_key('what is photosynthesis', ['b' * 64], effort='high', persona='socratic',
                                                           goal_space_id=None, profile={'name': 'Asha'}, memories=[{'text': 'Likes examples'}]))

    def test_synthesize_streamed_reply_single_shot_cloud_and_caches(self):
        import base64, io, tempfile, wave

        def wav_b64(duration=0.2, sr=24000):
            n = int(duration * sr)
            buf = io.BytesIO()
            with wave.open(buf, 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                w.writeframes(b'\x00\x00' * n)
            return base64.b64encode(buf.getvalue()).decode('ascii'), duration

        calls = []

        def fake_tts(text, speed=1.0):
            calls.append((text, speed))
            b64, dur = wav_b64(0.2)
            return b64, 0.05, dur

        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=fake_tts):
            out = tutor_app.synthesize_streamed_reply('First sentence. Second sentence.', 1.0,
                                                      prefetched={'First sentence.': {'audio_b64': '', 'adur': 0.1}})
            self.assertFalse(out['streamed'])
            self.assertEqual(out['chunks'], 1)
            self.assertFalse(out['cached'])
            self.assertTrue(tts_cache.is_wav_b64(out['audio_b64']))
            self.assertAlmostEqual(out['adur'], 0.2, places=2)
            self.assertEqual([c[0] for c in calls], ['First sentence. Second sentence.'])
            again = tutor_app.synthesize_streamed_reply('First sentence. Second sentence.', 1.0)
            self.assertTrue(again['cached'])
            self.assertEqual(len(calls), 1)
            plain = tutor_app.synthesize_streamed_reply('Another one. And another.', 1.0)
            self.assertFalse(plain['streamed'])
            self.assertEqual([c[0] for c in calls], ['First sentence. Second sentence.', 'Another one. And another.'])

    def test_overflow_retry_compacts_counts_progress_and_succeeds(self):
        sid = 'overflow-chat-1'
        long_chunk = 'Earlier lesson detail. ' * 420
        for i in range(5):
            history_db.save_turn(sid, 'Prior learner question %d' % i, 'Prior reply %d. %s' % (i, long_chunk),
                                 reasoning_effort='high')
        h = _FakeHandler()
        attempts = []
        calls = {'n': 0}

        def fake_run(session_id, message, **kwargs):
            attempts.append(message)
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('context_length_exceeded: prompt is too long for the model')
            return _turn('Recovered after compacting earlier turns.')

        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=False), \
             mock.patch.object(tutor_app, 'delete_pi_session', return_value=0) as del_sess, \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Follow-up after long chat', 'speak': False,
                                     'turn_id': 'tr-overflow-1'})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertEqual(body['reply'], 'Recovered after compacting earlier turns.')
        self.assertEqual(calls['n'], 2)
        del_sess.assert_called_once_with(sid)
        self.assertLess(len(attempts[1]), len(attempts[0]) - 100)
        self.assertTrue(body['overflow_retry'])
        self.assertTrue(any(c.get('local_retry') for c in body['compactions']))
        p = _FakeHandler('/api/progress?id=tr-overflow-1')
        tutor_app.H.api_progress(p)
        self.assertEqual(p.sent[0], 200)
        trace = p.sent[1].get('trace') or p.sent[1].get('thinking') or ''
        self.assertIn('context limit', str(trace))

    def test_hint_pregeneration_worker_caches_first_rung(self):
        import json as _json, time as _time
        sid = 'pregen-chat-1'
        saved = history_db.save_turn(sid, 'Photosynthesis question', 'Plants absorb light for energy.',
                                     quiz={'question': 'What do plants absorb to make sugar?',
                                           'options': ['Water', 'Light', 'Soil', 'Oxygen'], 'answer': 1,
                                           'explanation': 'Chlorophyll captures light energy.'})
        aid = saved['assistant_message_id']
        calls = []

        def fake_hint(prompt):
            calls.append(prompt)
            return {'text': _json.dumps({'hint': 'Think about what leaves need from sunshine.'})}

        eta_test_support.clear_eta_tables()
        stop, threads = eta_test_support.start_io_worker()
        try:
            with mock.patch.dict(os.environ, {'ZIVO_PREGEN': '1'}), \
                 mock.patch.object(tutor_app, 'pi_hint_available', return_value=True), \
                 mock.patch.object(tutor_app, 'run_hint_coach', side_effect=fake_hint):
                self.assertTrue(tutor_app.schedule_hint_pregeneration(aid))
                t0 = time.time()
                hints = history_db.get_quiz_hints(message_id=aid)
                while time.time() - t0 < 5.0 and hints.get('count', 0) < 1:
                    time.sleep(0.02)
                    hints = history_db.get_quiz_hints(message_id=aid)
                self.assertEqual(hints['count'], 1)
                self.assertEqual(hints['hints'][0], 'Think about what leaves need from sunshine.')
                self.assertFalse(tutor_app.schedule_hint_pregeneration(aid))
        finally:
            eta_test_support.stop_io_worker(stop, threads)
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
