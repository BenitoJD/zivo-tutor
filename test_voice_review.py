#!/usr/bin/env python3
"""Spoken review parser, session store, routes and recap card tests."""
import os
import unittest
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_c'

import feature_voice
import history_db
import tenant
import voice_review


class FakeHandler:
    def __init__(self, path='/', allow_quota=True):
        self.path = path
        self.sent = None
        self.headers = {}
        self.rfile = None
        self.allow_quota = allow_quota
        self.quota_calls = []

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body)

    def _quota_gate(self, kind, amount=1):
        self.quota_calls.append((kind, amount))
        if not self.allow_quota:
            self.sent = (429, {'ok': False, 'error': 'quota exceeded'})
            return False
        return True


class ParserTests(unittest.TestCase):
    def test_front_intents(self):
        for text in ('show', 'Show me the answer!', 'reveal answer', 'Please flip the card', 'what is the answer?'):
            self.assertEqual(voice_review.parse_intent(text, 'front')['intent'], 'show', text)
        for text in ('repeat', 'Say that again.', 'again', 'pardon', 'once more'):
            self.assertEqual(voice_review.parse_intent(text, 'front')['intent'], 'repeat', text)
        for text in ('stop', 'Stop listening please', 'quit', 'exit review', 'done'):
            self.assertEqual(voice_review.parse_intent(text, 'front')['intent'], 'stop', text)
        self.assertEqual(voice_review.parse_intent('', 'front')['intent'], 'none')
        self.assertEqual(voice_review.parse_intent('banana', 'front')['intent'], 'unknown')
        self.assertIsNone(voice_review.parse_intent('good', 'front')['grade'])

    def test_back_intents_synonyms_and_confirm(self):
        self.assertEqual(voice_review.parse_intent('Again.', 'back')['intent'], 'again')
        self.assertEqual(voice_review.parse_intent('I missed that', 'back')['grade'], 'again')
        self.assertEqual(voice_review.parse_intent('That was HARD', 'back')['grade'], 'hard')
        self.assertEqual(voice_review.parse_intent('good', 'back')['grade'], 'good')
        self.assertEqual(voice_review.parse_intent('Okay', 'back')['grade'], 'good')
        self.assertEqual(voice_review.parse_intent('too easy!', 'back')['grade'], 'easy')
        # Repeat phrases are not grades on the back.
        for text in ('repeat', 'say again', 'Say that again.', 'Repeat that please'):
            self.assertEqual(voice_review.parse_intent(text, 'back')['intent'], 'repeat', text)
        for text in ('confirm', 'yes', 'Yep!', 'sure', 'save it', 'correct'):
            parsed = voice_review.parse_intent(text, 'back')
            self.assertEqual(parsed['intent'], 'confirm', text)
            self.assertTrue(parsed['confirm'])
        combo = voice_review.parse_intent('yes, good', 'back')
        self.assertEqual((combo['intent'], combo['grade'], combo['confirm']), ('good', 'good', True))
        self.assertEqual(voice_review.parse_intent('stop', 'back')['intent'], 'stop')
        self.assertEqual(voice_review.parse_intent('blah blah', 'back')['intent'], 'unknown')

    def test_phase_tracking(self):
        self.assertEqual(voice_review.next_phase('front', 'show'), 'back')
        self.assertEqual(voice_review.next_phase('front', 'repeat'), 'front')
        self.assertEqual(voice_review.next_phase('front', 'stop'), 'stopped')
        self.assertEqual(voice_review.next_phase('back', 'good'), 'back')
        self.assertEqual(voice_review.next_phase('back', 'confirm'), 'done')
        self.assertEqual(voice_review.next_phase('back', 'stop'), 'stopped')

    def test_session_store_ttl_cap_and_tenant_isolation(self):
        voice_review.clear_voice_review_sessions()
        for i in range(35):
            voice_review.create_session('r%d' % i, [], schema='public', now=1000.0 + i)
        self.assertEqual(voice_review.session_count(schema='public', now=1010.0), voice_review.MAX_SESSIONS_PER_TENANT)
        self.assertIsNone(voice_review.get_session('r0', schema='public', touch=False, now=1010.0))
        last = voice_review.get_session('r34', schema='public', touch=False, now=1010.0)
        self.assertIsNotNone(last)
        self.assertIsNone(voice_review.get_session('r34', schema='other_schema', touch=False, now=1010.0))
        self.assertIsNotNone(voice_review.get_session('r34', schema='public', touch=False,
                                                      now=1010.0 + voice_review.SESSION_TTL_SECONDS + 5))
        self.assertIsNone(voice_review.get_session('r34', schema='public', touch=False,
                                                   now=1000.0 + 34 + voice_review.SESSION_TTL_SECONDS + 5))
        self.assertEqual(voice_review.clear_voice_review_sessions(), 0)
        voice_review.create_session('x1', [], schema='public')
        with voice_review.locked_session('x1', schema='public') as sess:
            self.assertIsNotNone(sess)
            sess['phase'] = 'back'
        self.assertEqual(voice_review.get_session('x1')['phase'], 'back')
        self.assertTrue(voice_review.delete_session('x1', schema='public'))
        self.assertIsNone(voice_review.get_session('x1'))


class VoiceReviewRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tenant.activate('public', None)
        history_db.init_db()

    def setUp(self):
        tenant.activate('public', None)
        voice_review.clear_voice_review_sessions()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions, vocabulary_entries, session_recaps RESTART IDENTITY CASCADE')
            conn.execute("DELETE FROM review_items WHERE item_key IN ('vr:atp', 'vr:cell')")
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('vr-chat', 'Voice review') ON CONFLICT (id) DO NOTHING")
            conn.execute(
                "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, answer_text, due_at) "
                "VALUES ('vr:atp', 'flashcard', 'vr-chat', 'Biology', 'What is ATP?', 'Energy currency of the cell', now() - interval '2 hours'), "
                "('vr:cell', 'flashcard', 'vr-chat', 'Biology', 'What is a cell?', 'Basic unit of life', now() - interval '1 hour') "
                "ON CONFLICT (item_key) DO UPDATE SET due_at = EXCLUDED.due_at, reps = 0, lapses = 0, last_grade = NULL"
            )

    def tearDown(self):
        tenant.activate('public', None)
        voice_review.clear_voice_review_sessions()

    def _post(self, path, data):
        h = FakeHandler(path)
        self.assertTrue(feature_voice.handle_post_json(h, path, data))
        return h

    def test_flashcard_flow_confirmation_and_duplicate_guard(self):
        h = self._post('/api/voice_review/start', {'source': 'flashcards', 'mode': 'due', 'limit': 10})
        self.assertEqual(h.sent[0], 200)
        start = h.sent[1]
        self.assertTrue(start['ok'])
        rid = start['review_id']
        self.assertEqual(start['phase'], 'front')
        self.assertEqual(start['count'], 2)
        self.assertEqual(start['item']['front'], 'What is ATP?')
        # Repeat works on front.
        hr = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'repeat'})
        self.assertEqual(hr.sent[0], 200)
        self.assertEqual(hr.sent[1]['say'], 'What is ATP?')
        # Grade on front is a phase mismatch.
        hm = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'good'})
        self.assertEqual(hm.sent[0], 409)
        # Show moves to back.
        hs = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        self.assertEqual(hs.sent[0], 200)
        self.assertEqual(hs.sent[1]['phase'], 'back')
        self.assertEqual(hs.sent[1]['back'], 'Energy currency of the cell')
        # Stale phase and duplicate show are 409.
        hp = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        self.assertEqual(hp.sent[0], 409)
        hs2 = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'action': 'show'})
        self.assertEqual(hs2.sent[0], 409)
        # Spoken grade requires confirmation and does not commit.
        hg = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'transcript': 'That was hard.'})
        self.assertEqual(hg.sent[0], 200)
        self.assertTrue(hg.sent[1]['needs_confirmation'])
        self.assertEqual(hg.sent[1]['pending_grade'], 'hard')
        with history_db._connect() as conn:
            row = conn.execute("SELECT reps, last_grade FROM review_items WHERE item_key = 'vr:atp'").fetchone()
        self.assertEqual(int(row['reps']), 0)
        self.assertIsNone(row['last_grade'])
        # Confirm commits the pending grade and advances to the next front.
        hc = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'transcript': 'yes confirm'})
        self.assertEqual(hc.sent[0], 200)
        self.assertTrue(hc.sent[1]['committed'])
        self.assertEqual(hc.sent[1]['grade'], 'hard')
        self.assertEqual(hc.sent[1]['phase'], 'front')
        self.assertEqual(hc.sent[1]['index'], 1)
        self.assertEqual(hc.sent[1]['item']['front'], 'What is a cell?')
        self.assertFalse(hc.sent[1]['done'])
        with history_db._connect() as conn:
            row = conn.execute("SELECT reps, last_grade FROM review_items WHERE item_key = 'vr:atp'").fetchone()
        self.assertEqual(int(row['reps']), 1)
        self.assertEqual(row['last_grade'], 'hard')
        # Duplicate confirm after advancing is a phase mismatch.
        hd = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'action': 'confirm'})
        self.assertEqual(hd.sent[0], 409)
        # Second card: show and explicit tap grade commits without confirmation and finishes.
        self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        ht = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'action': 'easy', 'confirm': True})
        self.assertEqual(ht.sent[0], 200)
        self.assertTrue(ht.sent[1]['done'])
        self.assertEqual(ht.sent[1]['phase'], 'done')
        self.assertIsNone(ht.sent[1]['item'])
        # Any further answer on a finished session is 409.
        hz = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        self.assertEqual(hz.sent[0], 409)

    def test_audio_transcript_grade_and_quota(self):
        h = self._post('/api/voice_review/start', {'source': 'flashcards', 'limit': 1})
        rid = h.sent[1]['review_id']
        self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        ha = FakeHandler('/api/voice_review/answer')
        with mock.patch.object(feature_voice, '_transcribe_upload', return_value=('good', 0.8, 0.1)) as tr:
            self.assertTrue(feature_voice.handle_post_json(ha, '/api/voice_review/answer',
                                                           {'review_id': rid, 'phase': 'back', 'audio_b64': 'QUJD', 'mime': 'audio/webm'}))
        self.assertEqual(ha.sent[0], 200)
        self.assertTrue(ha.sent[1]['needs_confirmation'])
        self.assertEqual(ha.quota_calls[0][0], 'asr_calls')
        tr.assert_called_once()
        hq = FakeHandler('/api/voice_review/answer', allow_quota=False)
        self.assertTrue(feature_voice.handle_post_json(hq, '/api/voice_review/answer',
                                                       {'review_id': rid, 'audio_b64': 'QUJD'}))
        self.assertEqual(hq.sent[0], 429)

    def test_vocab_source_grades_vocabulary_and_expired_404(self):
        entry = history_db.save_vocabulary('hola', 'hello', language='es', source='manual', push_review=False)
        h = self._post('/api/voice_review/start', {'source': 'vocab', 'language': 'es', 'limit': 5})
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['item']['front'], 'hola')
        self.assertEqual(h.sent[1]['item']['type'], 'vocab')
        rid = h.sent[1]['review_id']
        self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'front', 'action': 'show'})
        hc = self._post('/api/voice_review/answer', {'review_id': rid, 'phase': 'back', 'action': 'good'})
        self.assertEqual(hc.sent[0], 200)
        self.assertTrue(hc.sent[1]['committed'])
        row = history_db.list_vocabulary(limit=10)['entries'][0]
        self.assertGreaterEqual(int(row['reps']), 1)
        # Stop deletes the session so another call returns 404.
        h2 = self._post('/api/voice_review/start', {'source': 'flashcards', 'limit': 1})
        rid2 = h2.sent[1]['review_id']
        hstop = self._post('/api/voice_review/answer', {'review_id': rid2, 'phase': 'front', 'action': 'stop'})
        self.assertEqual(hstop.sent[0], 200)
        self.assertTrue(hstop.sent[1]['stopped'])
        h404 = self._post('/api/voice_review/answer', {'review_id': rid2, 'phase': 'front', 'action': 'show'})
        self.assertEqual(h404.sent[0], 404)
        self.assertEqual(self._post('/api/voice_review/answer', {'review_id': 'nope', 'action': 'show'}).sent[0], 404)
        self.assertEqual(self._post('/api/voice_review/start', {'source': 'bad'}).sent[0], 400)
        self.assertEqual(self._post('/api/voice_review/start', {'source': 'flashcards', 'limit': 0}).sent[0], 400)

    def test_recap_cards_dedupe_tenant_scope_and_delete_cascade(self):
        transcript = ('We decided to review cells tomorrow. Remember that ATP is energy currency. '
                      'Key idea: osmosis is water movement. I am still unsure about mitosis.')
        rec = history_db.save_session_recap(transcript, duration_sec=12.0)
        rid = rec['id']
        self.assertTrue(rec['cards'])
        h = self._post('/api/recap/%d/cards' % rid, {})
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertTrue(body['ok'])
        self.assertEqual(body['added'], len(rec['cards']))
        self.assertEqual(body['skipped'], 0)
        self.assertTrue(body['items'])
        first = body['items'][0]
        self.assertTrue(first['item_key'].startswith('rc:%d:' % rid))
        import hashlib
        expect_key = 'rc:%d:%s' % (rid, hashlib.sha1((first['front'] + '|' + first['back']).encode('utf-8')).hexdigest()[:16])
        self.assertEqual(first['item_key'], expect_key)
        # Repeat call skips every existing card.
        h2 = self._post('/api/recap/%d/cards' % rid, {})
        self.assertEqual(h2.sent[1]['added'], 0)
        self.assertEqual(h2.sent[1]['skipped'], len(rec['cards']))
        # Other tenant cannot add cards for this recap.
        tenant.activate('u_ws_c_other', None)
        try:
            h_other = self._post('/api/recap/%d/cards' % rid, {})
            self.assertEqual(h_other.sent[0], 404)
        finally:
            tenant.activate('public', None)
        # Recap Listen text endpoint returns the composed spoken text.
        ha = FakeHandler('/api/recap/%d/audio' % rid)
        self.assertTrue(feature_voice.handle_get(ha, '/api/recap/%d/audio' % rid))
        self.assertEqual(ha.sent[0], 200)
        self.assertIn('ATP', ha.sent[1]['text'])
        # Delete recap through the feature hook cascades the rc: items.
        hd = FakeHandler('/api/recaps/%d' % rid)
        self.assertTrue(feature_voice.handle_delete(hd, '/api/recaps/%d' % rid))
        self.assertEqual(hd.sent[0], 200)
        self.assertTrue(hd.sent[1]['deleted'])
        with history_db._connect() as conn:
            left = conn.execute("SELECT count(*) AS c FROM review_items WHERE item_key LIKE %s", ('rc:%d:%%' % rid,)).fetchone()
        self.assertEqual(int(left['c']), 0)
        hd2 = FakeHandler('/api/recaps/%d' % rid)
        self.assertTrue(feature_voice.handle_delete(hd2, '/api/recaps/%d' % rid))
        self.assertEqual(hd2.sent[0], 404)


if __name__ == '__main__':
    unittest.main(verbosity=2)
