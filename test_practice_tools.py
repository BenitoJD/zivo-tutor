#!/usr/bin/env python3
"""Practice tools route tests and frontend asset guards.

DB tests use the dedicated database ``zivo_ws_b`` (never zivo_tutor_test).
"""
import io
import json
import os
import unittest

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_b'

import feature_practice
import history_db
import learning_blocks
import study_kit
import tenant


class FakeHandler:
    def __init__(self, path='/', body=b'', headers=None):
        self.path = path
        self.headers = headers if headers is not None else {}
        self.rfile = io.BytesIO(body)
        self.sent = None
        self.close_connection = False

    def _send(self, code, payload, ctype='application/json', extra_headers=None):
        self.sent = (code, payload)


def _insert_message(sid, blocks, *, sql_refs=None, quiz=None, practice_states=None, code_reviews=None):
    with history_db._connect() as conn:
        conn.execute('INSERT INTO chat_sessions (id, title, title_auto) VALUES (%s, %s, TRUE) ON CONFLICT (id) DO NOTHING', (sid, 'Practice test'))
        row = conn.execute(
            'INSERT INTO messages (session_id, turn_index, role, content, blocks, sql_refs, quiz, practice_states, code_reviews) '
            "VALUES (%s, 1, 'assistant', 'Reply', %s, %s, %s, %s, %s) RETURNING id",
            (sid, history_db._jsonb(blocks),
             history_db._jsonb(sql_refs or {}),
             history_db._jsonb(quiz) if quiz is not None else None,
             history_db._jsonb(practice_states or {}),
             history_db._jsonb(code_reviews or {})),
        ).fetchone()
        conn.execute('UPDATE chat_sessions SET message_count = 2 WHERE id = %s', (sid,))
        return int(row['id'])


WORKED_INPUT = {
    'type': 'worked', 'title': 'Speed', 'problem': 'Find speed.',
    'steps': [
        {'title': 'Write values', 'detail': 'd = 10 m, t = 2 s', 'check': {'numeric': {'value': 10, 'unit': 'm', 'tolerance': 0.1}}},
        {'title': 'Simplify', 'detail': 'x + 1', 'check': {'algebra': {'accepted': ['x+1'], 'variables': ['x']}}},
        {'title': 'Unchecked step'},
    ],
    'answer': {'value': 5, 'unit': 'm/s'},
    'explanation': '10 m divided by 2 s is 5 m/s.',
}

SQL_INPUT = {
    'type': 'sql', 'title': 'Sorted names', 'dataset': 'school',
    'prompt': 'List student names in alphabetical order.',
    'starter': 'SELECT name FROM students',
    'hint': 'Use ORDER BY name.',
    'order_matters': True, 'float_tol': 1e-6, 'check_columns': True,
    'explanation': 'ORDER BY name sorts the rows alphabetically.',
    'reference_sql': 'SELECT students.name AS name FROM students ORDER BY students.name',
}

GRAPH_BLOCK = {
    'type': 'graph', 'kind': 'function', 'title': 'Line', 'x_range': [-5, 5], 'y_range': [-5, 5],
    'curves': [{'expr': 'x', 'label': 'y = x'}], 'points': [{'x': 1, 'y': 1, 'label': 'A'}],
}

QUIZ = {
    'question': 'What is 2 + 2?', 'options': ['3', '4', '5', '6'], 'answer': 1,
    'explanation': 'Two plus two is four.',
}


class PracticeToolsDbTests(unittest.TestCase):
    def setUp(self):
        tenant.activate('public', None)
        history_db.init_db()
        self._truncate()

    def tearDown(self):
        self._truncate()

    def _truncate(self):
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions, question_bank, quiz_packs, review_items, review_attempts RESTART IDENTITY CASCADE')

    def _state_row(self, mid):
        with history_db._connect() as conn:
            row = conn.execute('SELECT practice_states, blocks FROM messages WHERE id = %s', (mid,)).fetchone()
        return row['practice_states'] or {}

    def test_step_checks_persist_and_preserve_final_state(self):
        block, err = learning_blocks.normalize_study_block(WORKED_INPUT)
        self.assertIsNone(err)
        mid = _insert_message('sess-step', [block])
        h = FakeHandler('/api/practice_block')
        data = {'session_id': 'sess-step', 'message_id': mid, 'block_index': 0, 'step_index': 0, 'response': '10.05 m'}
        self.assertTrue(feature_practice.handle_post_json(h, '/api/practice_block', data))
        code, payload = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(payload['ok'])
        self.assertTrue(payload['result']['correct'])
        self.assertEqual(set(payload['result']), {'correct', 'reason', 'step_index', 'matched'})
        self.assertEqual(payload['result']['step_index'], 0)
        self.assertEqual(payload['result']['matched'], 'numeric')
        self.assertEqual(payload['explanation'], '')
        self.assertNotIn('m/s', json.dumps(payload.get('result')))
        self.assertTrue(payload['state']['steps']['0']['correct'])
        # Locked correct step stays correct even if a later request differs.
        h2 = FakeHandler('/api/practice_block')
        data2 = dict(data, response='999 m')
        self.assertTrue(feature_practice.handle_post_json(h2, '/api/practice_block', data2))
        self.assertEqual(h2.sent[0], 200)
        self.assertTrue(h2.sent[1]['result']['correct'])
        # Algebra step.
        h3 = FakeHandler('/api/practice_block')
        data3 = {'session_id': 'sess-step', 'message_id': mid, 'block_index': 0, 'step_index': 1, 'response': '1+x'}
        self.assertTrue(feature_practice.handle_post_json(h3, '/api/practice_block', data3))
        self.assertTrue(h3.sent[1]['result']['correct'])
        self.assertEqual(h3.sent[1]['result']['matched'], 'algebra')
        # Final answer interception preserves saved steps.
        h4 = FakeHandler('/api/practice_block')
        data4 = {'session_id': 'sess-step', 'message_id': mid, 'block_index': 0, 'response': '5 m/s'}
        self.assertTrue(feature_practice.handle_post_json(h4, '/api/practice_block', data4))
        self.assertEqual(h4.sent[0], 200)
        self.assertTrue(h4.sent[1]['result']['correct'])
        state = h4.sent[1]['state']
        self.assertTrue(state['correct'])
        self.assertIn('steps', state)
        self.assertTrue(state['steps']['0']['correct'])
        self.assertTrue(state['steps']['1']['correct'])
        saved = self._state_row(mid)
        self.assertTrue(saved['0']['steps']['0']['correct'])
        self.assertTrue(saved['0']['correct'])

    def test_step_route_validation_and_fallbacks(self):
        block, _ = learning_blocks.normalize_study_block(WORKED_INPUT)
        mid = _insert_message('sess-step-err', [block])
        base = {'session_id': 'sess-step-err', 'message_id': mid, 'block_index': 0, 'response': '10 m'}
        for override in ({'step_index': True}, {'step_index': 99}, {'step_index': 2}, {'step_index': -1}):
            h = FakeHandler('/api/practice_block')
            data = dict(base)
            data.update(override)
            self.assertTrue(feature_practice.handle_post_json(h, '/api/practice_block', data))
            self.assertEqual(h.sent[0], 400, override)
        for override in ({'block_index': 5, 'step_index': 0}, {'message_id': 999999, 'step_index': 0}):
            h = FakeHandler('/api/practice_block')
            data = dict(base)
            data.update(override)
            self.assertTrue(feature_practice.handle_post_json(h, '/api/practice_block', data))
            self.assertEqual(h.sent[0], 404, override)
        h_missing = FakeHandler()
        self.assertTrue(feature_practice.handle_post_json(h_missing, '/api/practice_block', dict(base, step_index=0, response=None)))
        self.assertEqual(h_missing.sent[0], 400)
        # Worked block without saved steps is left to the existing route.
        empty_worked, _ = learning_blocks.normalize_study_block(dict(WORKED_INPUT, steps=[{'title': 'a'}, {'title': 'b'}], answer={'value': 1}))
        mid2 = _insert_message('sess-worked-plain', [empty_worked])
        h_false = FakeHandler()
        self.assertFalse(feature_practice.handle_post_json(h_false, '/api/practice_block', {
            'session_id': 'sess-worked-plain', 'message_id': mid2, 'block_index': 0, 'response': '1'}))
        self.assertIsNone(h_false.sent)
        # Ordinary short answer/cloze are left to the existing route.
        short, _ = learning_blocks.normalize_study_block({'type': 'shortanswer', 'prompt': 'p', 'accepted': ['x'], 'explanation': 'e'})
        mid3 = _insert_message('sess-short', [short])
        h_short = FakeHandler()
        self.assertFalse(feature_practice.handle_post_json(h_short, '/api/practice_block', {
            'session_id': 'sess-short', 'message_id': mid3, 'block_index': 0, 'response': 'x'}))
        self.assertFalse(feature_practice.handle_post_json(FakeHandler(), '/api/practice_block', ['bad']))
        self.assertFalse(feature_practice.handle_post_json(FakeHandler(), '/api/other', {}))

    def test_sql_block_route_grades_and_persists_without_ref_leak(self):
        block, err = learning_blocks.normalize_study_block(SQL_INPUT)
        self.assertIsNone(err)
        public, refs = learning_blocks.split_sql_refs([block])
        self.assertNotIn('reference_sql', public[0])
        mid = _insert_message('sess-sql', public, sql_refs=refs)
        h = FakeHandler('/api/practice_block')
        data = {'session_id': 'sess-sql', 'message_id': mid, 'block_index': 0,
                'response': 'SELECT name FROM students ORDER BY name ASC'}
        self.assertTrue(feature_practice.handle_post_json(h, '/api/practice_block', data))
        code, payload = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(payload['result']['correct'])
        self.assertEqual(payload['result']['columns'], ['name'])
        self.assertEqual(len(payload['result']['rows']), 5)
        self.assertFalse(payload['result']['truncated'])
        self.assertEqual(payload['result']['matched'], 'sql')
        self.assertNotIn('SELECT students.name AS name FROM students ORDER BY students.name', json.dumps(payload))
        self.assertNotIn('reference_sql', json.dumps(payload))
        self.assertIn('ORDER BY name', payload['explanation'])
        self.assertEqual(payload['state']['type'], 'sql')
        self.assertTrue(payload['state']['correct'])
        saved = self._state_row(mid)
        self.assertEqual(saved['0']['response'], 'SELECT name FROM students ORDER BY name ASC')
        # Wrong ordering still returns candidate rows for display and no hidden SQL.
        h2 = FakeHandler('/api/practice_block')
        wrong = dict(data, response='SELECT name FROM students ORDER BY name DESC')
        self.assertTrue(feature_practice.handle_post_json(h2, '/api/practice_block', wrong))
        self.assertEqual(h2.sent[0], 200)
        self.assertFalse(h2.sent[1]['result']['correct'])
        self.assertEqual(len(h2.sent[1]['result']['rows']), 5)
        self.assertEqual(h2.sent[1]['explanation'], '')
        self.assertNotIn('students.name', h2.sent[1]['result']['reason'])
        # SQL error still bounded and does not leak reference SQL.
        h3 = FakeHandler('/api/practice_block')
        bad_sql = dict(data, response='SELECT nope FROM students')
        self.assertTrue(feature_practice.handle_post_json(h3, '/api/practice_block', bad_sql))
        self.assertEqual(h3.sent[0], 200)
        self.assertFalse(h3.sent[1]['result']['correct'])
        self.assertEqual(h3.sent[1]['result']['rows'], [])
        self.assertNotIn('students.name', h3.sent[1]['result']['reason'])
        # Missing hidden reference is rejected cleanly.
        mid2 = _insert_message('sess-sql-missing', public, sql_refs={})
        h4 = FakeHandler()
        self.assertTrue(feature_practice.handle_post_json(h4, '/api/practice_block', {
            'session_id': 'sess-sql-missing', 'message_id': mid2, 'block_index': 0, 'response': 'SELECT name FROM students'}))
        self.assertEqual(h4.sent[0], 400)

    def test_library_block_route_sanitizes_and_returns_state(self):
        leaky_sql = dict(SQL_INPUT, reference_sql='SELECT secret FROM hidden')
        mid = _insert_message(
            'sess-lib', [GRAPH_BLOCK, leaky_sql], quiz=QUIZ,
            practice_states={'0': {'type': 'graph', 'checked': True, 'correct': True}},
            code_reviews={'1': {'status': 'solved', 'reason': 'exact', 'marked': [2], 'explanation': 'ok', 'attempts': 1}},
        )
        h = FakeHandler('/api/library/block?id=%d-b0' % mid)
        self.assertTrue(feature_practice.handle_get(h, '/api/library/block'))
        self.assertEqual(h.sent[0], 200)
        d0 = h.sent[1]
        self.assertEqual(d0['type'], 'graph')
        self.assertEqual(d0['message_id'], mid)
        self.assertEqual(d0['session_id'], 'sess-lib')
        self.assertEqual(d0['block_index'], 0)
        self.assertEqual(d0['block']['kind'], 'function')
        self.assertEqual(d0['state']['correct'], True)
        self.assertEqual(d0['practice_states']['0']['correct'], True)
        h1 = FakeHandler('/api/library/block?id=%d-b1' % mid)
        self.assertTrue(feature_practice.handle_get(h1, '/api/library/block'))
        d1 = h1.sent[1]
        self.assertEqual(d1['type'], 'sql')
        self.assertNotIn('reference_sql', d1['block'])
        self.assertNotIn('SELECT secret FROM hidden', json.dumps(d1))
        self.assertEqual(d1['code_review']['status'], 'solved')
        self.assertNotIn('reference_sql', json.dumps(d1))
        hq = FakeHandler('/api/library/block?id=%d-q' % mid)
        self.assertTrue(feature_practice.handle_get(hq, '/api/library/block'))
        self.assertEqual(hq.sent[0], 200)
        dq = hq.sent[1]
        self.assertEqual(dq['type'], 'quiz')
        self.assertEqual(dq['quiz']['question'], QUIZ['question'])
        self.assertEqual(dq['quiz']['answer'], 1)
        for bad in ('', 'abc', '%d-x' % mid, '0-b0', '-1-q', '1-b' + '9' * 4):
            hb = FakeHandler('/api/library/block?id=' + bad)
            self.assertTrue(feature_practice.handle_get(hb, '/api/library/block'))
            self.assertEqual(hb.sent[0], 400, bad)
        for qid in ('%d-b9' % mid, '%d-b0' % (mid + 1000)):
            hm = FakeHandler('/api/library/block?id=' + qid)
            self.assertTrue(feature_practice.handle_get(hm, '/api/library/block'))
            self.assertEqual(hm.sent[0], 404, qid)
        mid_no_quiz = _insert_message('sess-lib-noquiz', [GRAPH_BLOCK])
        hno = FakeHandler('/api/library/block?id=%d-q' % mid_no_quiz)
        self.assertTrue(feature_practice.handle_get(hno, '/api/library/block'))
        self.assertEqual(hno.sent[0], 404)
        self.assertFalse(feature_practice.handle_get(FakeHandler(), '/api/other'))

    def test_import_anki_tsv_counts_dedupe_modes_and_apkg(self):
        tsv = 'Front\tBack\tTags\tTopic\nQ1\tA1\tt1\tBio\nQ2 <b>bold</b>\tA2\t\tBio\n\nbadline\n'.encode('utf-8')
        path = '/api/import/anki?filename=deck.tsv&mode=both&topic=Bio'
        h = FakeHandler(path, body=tsv, headers={'Content-Length': str(len(tsv))})
        self.assertTrue(feature_practice.handle_post_raw(h, '/api/import/anki'))
        code, payload = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['bank_added'], 2)
        self.assertEqual(payload['bank_duplicates'], 0)
        self.assertEqual(payload['review_added'], 2)
        self.assertEqual(payload['review_duplicates'], 0)
        self.assertEqual(payload['added'], 2)
        self.assertEqual(payload['rows_added'], 4)
        self.assertEqual(len(payload['previews']), 2)
        self.assertEqual(payload['previews'][1]['front'], 'Q2 bold')
        with history_db._connect() as conn:
            bank = conn.execute('SELECT prompt, source, topic FROM question_bank ORDER BY id').fetchall()
            review = conn.execute('SELECT item_key, kind, prompt, answer_text, payload FROM review_items ORDER BY id').fetchall()
        self.assertEqual(len(bank), 2)
        self.assertTrue(all(r['source'] == 'anki' and r['topic'] == 'Bio' for r in bank))
        self.assertEqual(len(review), 2)
        self.assertTrue(all(r['item_key'].startswith('imp:') and len(r['item_key']) == 4 + 64 for r in review))
        self.assertTrue(all(r['kind'] == 'flashcard' for r in review))
        self.assertTrue(all((r['payload'] or {}).get('source') == 'anki' for r in review))
        # Re-import is idempotent.
        h2 = FakeHandler(path, body=tsv, headers={'Content-Length': str(len(tsv))})
        self.assertTrue(feature_practice.handle_post_raw(h2, '/api/import/anki'))
        p2 = h2.sent[1]
        self.assertEqual((p2['bank_added'], p2['bank_duplicates'], p2['review_added'], p2['review_duplicates']), (0, 2, 0, 2))
        self.assertEqual((p2['added'], p2['duplicates']), (0, 2))
        with history_db._connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM question_bank').fetchone()['n'], 2)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM review_items').fetchone()['n'], 2)
        # Bank-only and review-only modes.
        one = 'Front\tBack\nQ3\tA3\n'.encode('utf-8')
        hb = FakeHandler('/api/import/anki?filename=a.tsv&mode=bank', body=one, headers={'Content-Length': str(len(one))})
        self.assertTrue(feature_practice.handle_post_raw(hb, '/api/import/anki'))
        self.assertEqual((hb.sent[1]['bank_added'], hb.sent[1]['review_added']), (1, 0))
        hr = FakeHandler('/api/import/anki?filename=b.tsv&mode=review&topic=Custom', body=one, headers={'Content-Length': str(len(one))})
        self.assertTrue(feature_practice.handle_post_raw(hr, '/api/import/anki'))
        self.assertEqual((hr.sent[1]['bank_added'], hr.sent[1]['review_added']), (0, 1))
        with history_db._connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM review_items WHERE topic = 'Custom'").fetchone()['n'], 1)
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM question_bank WHERE topic = 'Custom'").fetchone()['n'], 0)
        # APKG import.
        apkg = study_kit.build_apkg([{'front': 'Pack Q', 'back': 'Pack A'}], deck_name='Pack Deck')
        ha = FakeHandler('/api/import/anki?filename=pack.apkg&mode=both', body=apkg, headers={'Content-Length': str(len(apkg))})
        self.assertTrue(feature_practice.handle_post_raw(ha, '/api/import/anki'))
        self.assertEqual(ha.sent[0], 200)
        self.assertEqual(ha.sent[1]['bank_added'], 1)
        self.assertEqual(ha.sent[1]['review_added'], 1)
        self.assertEqual(ha.sent[1]['deck'], 'Pack Deck')
        with history_db._connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM question_bank WHERE prompt = 'Pack Q'").fetchone()['n'], 1)

    def test_import_anki_validation_and_limits(self):
        # 413 before reading body.
        big = FakeHandler('/api/import/anki?filename=x.tsv', body=b'', headers={'Content-Length': str(20 * 1024 * 1024 + 1)})
        self.assertTrue(feature_practice.handle_post_raw(big, '/api/import/anki'))
        self.assertEqual(big.sent[0], 413)
        self.assertTrue(big.close_connection)
        bad_mode = FakeHandler('/api/import/anki?mode=nope', body=b'Q\tA\n', headers={'Content-Length': '4'})
        self.assertTrue(feature_practice.handle_post_raw(bad_mode, '/api/import/anki'))
        self.assertEqual(bad_mode.sent[0], 400)
        empty = FakeHandler('/api/import/anki?filename=x.tsv', body=b'', headers={'Content-Length': '0'})
        self.assertTrue(feature_practice.handle_post_raw(empty, '/api/import/anki'))
        self.assertEqual(empty.sent[0], 400)
        bad_zip = b'PK\x03\x04broken'
        hz = FakeHandler('/api/import/anki?filename=x.apkg', body=bad_zip, headers={'Content-Length': str(len(bad_zip))})
        self.assertTrue(feature_practice.handle_post_raw(hz, '/api/import/anki'))
        self.assertEqual(hz.sent[0], 400)
        bad_tsv = b'one column only'
        ht = FakeHandler('/api/import/anki?filename=x.tsv', body=bad_tsv, headers={'Content-Length': str(len(bad_tsv))})
        self.assertTrue(feature_practice.handle_post_raw(ht, '/api/import/anki'))
        self.assertEqual(ht.sent[0], 400)
        with history_db._connect() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM question_bank').fetchone()['n'], 0)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM review_items').fetchone()['n'], 0)
        self.assertFalse(feature_practice.handle_post_raw(FakeHandler(), '/api/other'))
        # Anki21b rejection through the route.
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('collection.anki21b', 'x')
        raw = buf.getvalue()
        hnew = FakeHandler('/api/import/anki?filename=new.apkg', body=raw, headers={'Content-Length': str(len(raw))})
        self.assertTrue(feature_practice.handle_post_raw(hnew, '/api/import/anki'))
        self.assertEqual(hnew.sent[0], 400)
        self.assertIn('legacy', hnew.sent[1]['error'].lower())


class FrontendAssetTests(unittest.TestCase):
    def test_practice_tools_js_is_safe_and_complete(self):
        path = os.path.join(os.path.dirname(__file__), 'web', 'features', 'practice_tools.js')
        with open(path, 'r', encoding='utf-8') as fh:
            text = fh.read()
        for ch in ('\u2012', '\u2013', '\u2014', '\u2015'):
            self.assertNotIn(ch, text)
        self.assertNotIn('eval(', text)
        self.assertNotIn('new Function', text)
        self.assertNotIn('innerHTML', text)
        for needle in ('window.buildStudyBlocks', 'createElementNS', 'role', 'ptSqlLabInput', 'ptImportCard',
                       '/api/sql/run', '/api/import/anki', 'libReplayOverlay', 'ptWorksheetOverlay',
                       'pt-worked-steps', 'startIndex', 'fetch(', 'api-live'):
            if needle == 'api-live':
                continue
            self.assertIn(needle, text, needle)
        self.assertIn('aria-live', text)
        self.assertIn('@media print', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
