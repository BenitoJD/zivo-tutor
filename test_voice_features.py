#!/usr/bin/env python3
"""Tests for voice features: voice-only quiz mode, reading coach, dictation vocabulary,
speakable math cleanup and spoken session recaps."""
import base64
import os
import unittest
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = os.environ.get('ZIVO_TEST_DATABASE_URL') or 'postgresql:///zivo_tutor_test'

import dictation_vocab
import history_db
import reading_coach
import recap
import speakable
import tutor_app
import voice_quiz


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


QUIZ = {
    'question': 'Why does ice float on water?',
    'options': ['Ice is warmer than liquid water', 'Water expands when it freezes, so ice is less dense',
                'Ice contains trapped air only', 'Ice has a lower melting point'],
    'answer': 1,
    'explanation': 'Water molecules form an open lattice when freezing, so ice is less dense.',
}


class VoicePureTests(unittest.TestCase):
    def test_speakable_math_units_symbols_acronyms(self):
        plain = 'Plain text stays the same.'
        self.assertEqual(speakable.to_spoken_text(plain), plain)
        self.assertEqual(speakable.to_spoken_text(''), '')
        m = speakable.to_spoken_text(r'Compute $\frac{1}{2}$ and $x^2 + 5 = 13$.')
        self.assertIn('over', m)
        self.assertIn('x squared plus 5 equals 13', m)
        bare = speakable.to_spoken_text('Bare 2x + 5 = 13 here.')
        self.assertIn('2 x plus 5 equals 13', bare)
        self.assertIn('5 kilometers per hour', speakable.to_spoken_text('Speed is 5 km/h.'))
        self.assertIn('25 degrees Celsius', speakable.to_spoken_text('Warm at 25°C.'))
        self.assertIn('sequel', speakable.to_spoken_text('Use SQL.'))
        self.assertIn('max pool size', speakable.to_spoken_text('Set max_pool_size.'))
        self.assertIn('less than or equal to', speakable.to_spoken_text('3 ≤ 5 always.'))
        self.assertIn('square root of 9', speakable.to_spoken_text(r'$\sqrt{9}$ is 3'))
        self.assertIn('leads to', speakable.to_spoken_text('A → B'))
        self.assertIn('5 dollars', speakable.to_spoken_text('It costs $5 today.'))
        self.assertIn('3.50 dollars', speakable.to_spoken_text('Price $3.50 only.'))

    def test_speakable_inline_math_before_currency_and_no_command_residue(self):
        chem = speakable.to_spoken_text(r'Overall: $6CO_2 + 6H_2O \rightarrow C_6H_{12}O_6 + 6O_2$.')
        self.assertNotIn('dollars', chem)
        self.assertNotIn('\\', chem)
        self.assertNotIn('$', chem)
        self.assertIn('leads to', chem)
        self.assertIn('plus', chem)
        prices = speakable.to_spoken_text('It costs $5 and $10 today.')
        self.assertIn('5 dollars and 10 dollars', prices)
        self.assertEqual(speakable.to_spoken_text('It costs $5 and $10 today.'), 'It costs 5 dollars and 10 dollars today.')
        listed = speakable.to_spoken_text('Tickets cost $5, $10, and $15.')
        # Audiobook prose mode keeps titles and acronyms intact and reads ranges naturally.
        caps = 'THE KYBALION AND THE ALL IS IN THE ONE'
        self.assertEqual(speakable.to_spoken_text(caps, prose_friendly=True, lang='en'), caps)
        self.assertIn('3 to 5', speakable.to_spoken_text('Read pages 3-5.', prose_friendly=True, lang='en'))
        self.assertIn('2020 to 2021', speakable.to_spoken_text('Years 2020-2021 were busy.', prose_friendly=True, lang='en'))
        self.assertIn('SQL', speakable.to_spoken_text('Use SQL.', prose_friendly=True, lang='en'))
        self.assertNotIn('COVID minus', speakable.to_spoken_text('COVID-19 spread quickly.', prose_friendly=True, lang='en'))
        self.assertIn('2020 to 2021', speakable.to_spoken_text('Years 2020-2021 were busy.', prose_friendly=True, lang='hi'))
        self.assertIn('5 dollars, 10 dollars, and 15 dollars', listed)
        self.assertIn('x squared 2', speakable.to_spoken_text(r'Compute $x^2$2 now.'))
        for raw in (r'$\ce{6CO2 + 6H2O}$', r'$\xrightarrow{heat}$', r'$\begin{aligned} x &= 2 \\ y &= 3 \end{aligned}$'):
            spoken = speakable.to_spoken_text(raw)
            self.assertNotIn('\\', spoken)
            self.assertNotIn('$', spoken)
            self.assertNotIn('begin aligned', spoken)
            self.assertNotIn('xrightarrow', spoken)

    def test_speakable_integration_before_tts_and_key_uses_original_text(self):
        calls = []
        def fake_tts(text, speed=1.0):
            calls.append((text, speed))
            return 'QUJD', 0.05, 0.2
        import tempfile
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=fake_tts):
            out = tutor_app.synthesize_cached('Compute $x^2$ now.', 1.0)
            self.assertEqual(calls[-1][0], 'Compute x squared now.')
            self.assertEqual(out['key'], __import__('tts_cache').cache_key('Compute $x^2$ now.', 1.0, voice='Mia'))
            out2 = tutor_app.synthesize_cached('Plain sentence.', 1.0)
            self.assertEqual(calls[-1][0], 'Plain sentence.')
            self.assertFalse(out2.get('spoken_text_changed', False))

    def test_voice_quiz_closed_grammar(self):
        opts = ['Alpha', 'Beta', 'Gamma', 'Delta']
        self.assertEqual(voice_quiz.match_option('a', opts), 0)
        self.assertEqual(voice_quiz.match_option('option b', opts), 1)
        self.assertEqual(voice_quiz.match_option('the third one', opts), 2)
        self.assertEqual(voice_quiz.match_option('four', opts), 3)
        self.assertEqual(voice_quiz.match_option('Gamma', opts), 2)
        self.assertEqual(voice_quiz.match_option('my answer is Beta', opts), 1)
        self.assertIsNone(voice_quiz.match_option('banana', opts))
        self.assertIsNone(voice_quiz.match_option('', opts))
        spoken = voice_quiz.spoken_item(0, 3, QUIZ)
        self.assertIn('Question 1 of 3', spoken)
        self.assertIn('A. Ice is warmer', spoken)
        self.assertIn('Say A, B, C, or D', spoken)
        good = voice_quiz.spoken_result(True, 1, 'Because lattice.')
        self.assertIn('Correct.', good)
        self.assertIn('Because lattice.', good)
        bad = voice_quiz.spoken_result(False, 1, 'Because lattice.', done=True, score=1, total=2)
        self.assertIn('The answer is B.', bad)
        self.assertIn('You finished 1 out of 2.', bad)
        item = voice_quiz.item_public(QUIZ)
        self.assertEqual(item['question'], QUIZ['question'])
        self.assertEqual(len(item['options']), 4)
        self.assertNotIn('answer', item)
        self.assertNotIn('explanation', item)

    def test_reading_coach_scoring_and_pace(self):
        perfect = reading_coach.score_reading('Ice floats on water.', 'Ice floats on water.', 2.4)
        self.assertEqual(perfect['accuracy_percent'], 100.0)
        self.assertEqual(perfect['errors'], 0)
        self.assertEqual(perfect['wpm'], 100)
        mis = reading_coach.score_reading('Ice floats on water.', 'Ice float on water.', 2.4)
        self.assertEqual(mis['accuracy_percent'], 75.0)
        self.assertEqual(mis['misread'][0]['expected'], 'floats')
        self.assertEqual(mis['misread'][0]['heard'], 'float')
        self.assertIn('sounded like', mis['feedback'])
        missing = reading_coach.score_reading('Ice floats on water.', 'Ice on water.', 1.6)
        self.assertEqual(missing['missing'][0]['word'], 'floats')
        fast = reading_coach.score_reading('one two three four five six seven eight nine ten', 'one two three four five six seven eight nine ten', 2.0)
        self.assertEqual(fast['pace_label'], 'fast')
        natural = reading_coach.score_reading('one two three four five', 'one two three four five', 2.0)
        self.assertEqual(natural['pace_label'], 'natural')
        slow = reading_coach.score_reading('one two three four five', 'one two three four five', 4.0)
        self.assertEqual(slow['pace_label'], 'slow')
        with self.assertRaises(ValueError):
            reading_coach.score_reading('', 'hello', 1.0)
        self.assertEqual(len(reading_coach.PASSAGES), 9)

    def test_dictation_vocabulary_diff_apply_and_context(self):
        pairs = dictation_vocab.diff_corrections('I use pi tor for models', 'I use PyTorch for models')
        self.assertEqual(pairs, [('pi tor', 'PyTorch')])
        self.assertEqual(dictation_vocab.diff_corrections('same text', 'same text'), [])
        fixed, fixes = dictation_vocab.apply_vocabulary('use pi tor today and pi tor again', [{'wrong': 'pi tor', 'right': 'PyTorch'}])
        self.assertEqual(fixed, 'use PyTorch today and PyTorch again')
        self.assertEqual(fixes, [{'from': 'pi tor', 'to': 'PyTorch'}])
        unchanged, nofix = dictation_vocab.apply_vocabulary('the model', [{'wrong': 'the', 'right': 'a'}])
        self.assertEqual((unchanged, nofix), ('the model', []))
        ctx = dictation_vocab.context_line([{'wrong': 'pi tor', 'right': 'PyTorch'}])
        self.assertIn('Dictation vocabulary', ctx)
        self.assertIn('pi tor', ctx)
        self.assertIn('PyTorch', ctx)
        self.assertEqual(dictation_vocab.context_line([]), '')

    def test_spoken_recap_structure(self):
        transcript = ('We decided to review cells tomorrow. I am still confused about mitosis. '
                      'Remember that ATP is energy currency. Great session overall. Next time I need to check osmosis.')
        r = recap.structure_recap(transcript, 12.0)
        self.assertTrue(r['title'])
        self.assertTrue(any('review cells' in d for d in r['decisions']))
        self.assertTrue(any('mitosis' in l for l in r['loose_ends']))
        self.assertTrue(any('osmosis' in l for l in r['loose_ends']))
        self.assertEqual(r['cards'][0]['front'], 'Remember that ATP')
        self.assertIn('energy currency', r['cards'][0]['back'])
        self.assertIn('Great session overall.', r['notes'])
        self.assertGreater(r['word_count'], 10)
        self.assertGreater(r['wpm'], 0)
        empty = recap.structure_recap('', 0)
        self.assertEqual(empty['title'], 'Session recap')
        self.assertEqual(empty['decisions'], [])

    def test_frontend_contains_voice_feature_hooks(self):
        html = (Path(__file__).resolve().parent / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in ('voiceQuizOverlay', 'renderVoiceLabExtras', '/api/voice_quiz/start', '/api/voice_quiz/answer',
                       '/api/voice_quiz/repeat', '/api/voice_quiz/stop', '/api/reading/coach', '/api/reading/passages',
                       '/api/recap', '/api/recaps', '/api/dictation/vocab', 'toggleVoiceCapture', 'vqMicBtn',
                       'readingRecBtn', 'recapRecBtn', 'recapTextBtn', 'rcPassageSelect',
                       'voiceSkipBtn', 'skipOngoingVoice', 'Skipped the rest of the spoken answer.',
                       'syncVoiceSkipUI', 'voice-playing', 'listenSkip', 'skip: listenSkip'):
            self.assertIn(needle, html, needle)
        self.assertIn('body.voice-playing .voice-skip{display:inline-flex}', html)
        self.assertIn('body.voice-playing .reason-btn{display:none!important}', html)
        self.assertIn('skip: function () { return skipOngoingVoice(); }', html)
        self.assertIn('if (listenIndex + 1 < listenQueue.length) { listenPlayIndex(listenIndex + 1); return; }', html)
        self.assertNotIn("if (listenQueue.length > 1) { listenPlayIndex((listenIndex + 1) % listenQueue.length); return; }", html)
        # Audio/Listen hardening: cancelable answer playback, stale async callbacks ignored,
        # paused inter-segment fetches held until resume, and hands-free blocked while Listen plays.
        for needle in ('function cancelActiveAnswerPlayback()',
                       'if (activeAnswerPlay) { cancelActiveAnswerPlayback(); return; }',
                       'const isCurrent = () => playToken === answerPlaySeq && !settled && !stopped;',
                       'if (paused) { held = { idx: idx, audioB64: d.audio_b64, timing: d.timing || null }; return; }',
                       'if (s === \'speaking\' || activeAnswerPlay) {',
                       'if (token !== listenState.token || listenAudio.ended) return;',
                       'function listenPlaybackBusy()',
                       'if (listenPlaybackBusy()) return;'):
            self.assertIn(needle, html, needle)
        self.assertIn("return !!(typeof listenState !== 'undefined' && listenState && (listenState.playing || listenState.loading));", html)
        self.assertNotIn('(listenState.playing || listenState.loading || listenState.paused)', html)
        # Hands-free/Listen hardening: outcomes gate re-arm, same-state never triggers
        # voice-state scheduling, mic failures hold off retries, loading Listen pauses
        # cancel the pending request, and spoken acks block mic auto-listen.
        for needle in ('if (prev === next) return;',
                       "if (next === 'idle' && prev === 'speaking' && voiceMode && handsFree) maybeHandsFreeListen(850);",
                       'function rearmHandsFreeAfterReply(outcome)',
                       'if (!outcome || !outcome.ok || outcome.aborted || outcome.voice_command) return false;',
                       'function rearmHandsFreeAfterLocalCommand(action)',
                       "if (action === 'handsfree_on' || action === 'voice_on') { maybeHandsFreeListen(700); return true; }",
                       'rearmHandsFreeAfterReply(outcome);',
                       'rearmHandsFreeAfterLocalCommand(lastVoiceCommandAction);',
                       'handsFreeHold = true;\n    if (!voiceMode) setVoiceAudioActive(false);',
                       "if (listenState.loading) {\n    listenState.token++;\n    listenStopAudio();\n    listenState.loading = false;",
                       "if (!listenAudio.getAttribute('src')) { listenState.paused = false; listenPlayIndex(listenIndex); return; }",
                       'if (listenState && (listenState.playing || listenState.loading)) listenPause();',
                       'function ackPlaybackBusy()',
                       'ackPending++;',
                       'if (ackPlaybackBusy()) { maybeHandsFreeListen(350); return; }',
                       "if (handsFree && voiceMode && state === 'idle' && !opts.fromCommand) maybeHandsFreeListen(450);",
                       'fromCommand: true'):
            self.assertIn(needle, html, needle)


class VoiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = os.environ.get('ZIVO_TEST_DATABASE_URL') or 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE dictation_vocab, session_recaps RESTART IDENTITY')
        with tutor_app.VOICE_QUIZ_LOCK:
            tutor_app.voice_quiz_sessions.clear()
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.clear()

    def tearDown(self):
        try:
            with history_db._connect() as conn:
                conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
                conn.execute('TRUNCATE TABLE dictation_vocab, session_recaps RESTART IDENTITY')
        except Exception:
            pass
        with tutor_app.VOICE_QUIZ_LOCK:
            tutor_app.voice_quiz_sessions.clear()

    def _speak_mock(self):
        return {'audio_b64': 'QUJD', 'timing': None, 'secs': 0.05, 'adur': 0.3, 'cached': False, 'key': 'k'}

    def test_voice_quiz_mode_start_answer_grade_next_repeat_stop(self):
        saved = history_db.save_turn('vq-chat', 'Quiz question', 'Answer text', quiz=QUIZ)
        aid = saved['assistant_message_id']
        with mock.patch.object(tutor_app, 'synthesize_cached', return_value=self._speak_mock()):
            h = _FakeHandler()
            tutor_app.H.api_voice_quiz_start(h, {'session_id': 'vq-chat', 'message_id': aid})
            self.assertEqual(h.sent[0], 200)
            body = h.sent[1]
            self.assertTrue(body['ok'])
            self.assertFalse(body['done'])
            self.assertEqual(body['total'], 1)
            self.assertEqual(body['item']['question'], QUIZ['question'])
            self.assertEqual(body['item']['options'], QUIZ['options'])
            self.assertNotIn('answer', body['item'])
            self.assertIn('A. Ice is warmer', body['say'])
            qid = body['quiz_id']
            # Unrecognized speech keeps the question open.
            hu = _FakeHandler()
            tutor_app.H.api_voice_quiz_answer(hu, {'quiz_id': qid, 'transcript': 'banana'})
            self.assertEqual(hu.sent[0], 200)
            self.assertFalse(hu.sent[1]['recognized'])
            self.assertIn('did not catch', hu.sent[1]['say'])
            # Repeat sends the same question.
            hr = _FakeHandler()
            tutor_app.H.api_voice_quiz_repeat(hr, {'quiz_id': qid})
            self.assertEqual(hr.sent[0], 200)
            self.assertTrue(hr.sent[1]['repeated'])
            self.assertEqual(hr.sent[1]['item']['question'], QUIZ['question'])
            # Wrong option is graded, logged to the review ledger, and finishes the single-item quiz.
            hw = _FakeHandler()
            tutor_app.H.api_voice_quiz_answer(hw, {'quiz_id': qid, 'option': 0})
            self.assertEqual(hw.sent[0], 200)
            res = hw.sent[1]
            self.assertTrue(res['recognized'])
            self.assertFalse(res['correct'])
            self.assertEqual((res['correct_index'], res['correct_letter']), (1, 'B'))
            self.assertIn('Not quite. The answer is B.', res['say'])
            self.assertTrue(res['done'])
            self.assertEqual(res['score'], 0)
            self.assertIn('You finished 0 out of 1', res['say'])
            with history_db._connect() as conn:
                item = conn.execute("SELECT id FROM review_items WHERE source_message_id = %s", (aid,)).fetchone()
                atts = conn.execute("SELECT * FROM review_attempts WHERE item_id = %s", (int(item['id']),)).fetchall()
            self.assertEqual(len(atts), 1)
            self.assertFalse(atts[0]['is_correct'])
            h2 = _FakeHandler()
            tutor_app.H.api_voice_quiz_answer(h2, {'quiz_id': qid, 'option': 1})
            self.assertEqual(h2.sent[0], 404)
            # Start from review queue (mode all) and answer by full option text.
            h3 = _FakeHandler()
            tutor_app.H.api_voice_quiz_start(h3, {'mode': 'all', 'limit': 5})
            self.assertEqual(h3.sent[0], 200)
            b3 = h3.sent[1]
            self.assertFalse(b3.get('empty'))
            h4 = _FakeHandler()
            tutor_app.H.api_voice_quiz_answer(h4, {'quiz_id': b3['quiz_id'], 'transcript': QUIZ['options'][1]})
            self.assertEqual(h4.sent[0], 200)
            self.assertTrue(h4.sent[1]['correct'])
            self.assertTrue(h4.sent[1]['done'])
            self.assertEqual(h4.sent[1]['score'], 1)
            # Stop removes an active session; malformed asks fail cleanly.
            h5 = _FakeHandler()
            tutor_app.H.api_voice_quiz_start(h5, {'session_id': 'vq-chat', 'message_id': aid})
            hs = _FakeHandler()
            tutor_app.H.api_voice_quiz_stop(hs, {'quiz_id': h5.sent[1]['quiz_id']})
            self.assertTrue(hs.sent[1]['stopped'])
            h6 = _FakeHandler()
            tutor_app.H.api_voice_quiz_start(h6, {'mode': 'bad-mode'})
            self.assertEqual(h6.sent[0], 200)
            hb = _FakeHandler()
            tutor_app.H.api_voice_quiz_answer(hb, {'quiz_id': 'x'})
            self.assertEqual(hb.sent[0], 400)
            he = _FakeHandler()
            with mock.patch.object(history_db, 'review_queue', return_value={'items': []}):
                tutor_app.H.api_voice_quiz_start(he, {'mode': 'due'})
            self.assertTrue(he.sent[1]['empty'])
            self.assertIn('No quiz items', he.sent[1]['say'])

    def test_reading_coach_api_and_recap_api(self):
        hp = _FakeHandler()
        tutor_app.H.api_reading_passages(hp)
        self.assertEqual(hp.sent[0], 200)
        self.assertEqual(len(hp.sent[1]['passages']), 9)
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_reading_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_reading_coach', return_value={'text': 'Nice reading. Watch floats.'}) as rc:
            tutor_app.H.api_reading_coach(h, {'expected': 'Ice floats on water.', 'transcript': 'Ice float on water.',
                                              'duration_sec': 2.4, 'explain': True, 'passage_id': 'science-1'})
        self.assertEqual(h.sent[0], 200)
        b = h.sent[1]
        self.assertEqual(b['accuracy_percent'], 75.0)
        self.assertEqual(b['wpm'], 100)
        self.assertEqual(b['pi_coach'], 'Nice reading. Watch floats.')
        rc.assert_called_once()
        # Passage id can supply the expected text; Pi explanation failure is fail-soft.
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_reading_available', return_value=True), \
             mock.patch.object(tutor_app, 'run_reading_coach', side_effect=RuntimeError('pi down')):
            tutor_app.H.api_reading_coach(h2, {'passage_id': 'science-1', 'transcript': reading_coach.PASSAGES[0]['text'], 'duration_sec': 5.6, 'explain': True})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]['accuracy_percent'], 100.0)
        self.assertIsNone(h2.sent[1]['pi_coach'])
        hb = _FakeHandler()
        tutor_app.H.api_reading_coach(hb, {'expected': '', 'transcript': 'x'})
        self.assertEqual(hb.sent[0], 400)
        hb2 = _FakeHandler()
        tutor_app.H.api_reading_coach(hb2, {'expected': 'Hello there', 'transcript': ''})
        self.assertEqual(hb2.sent[0], 400)
        # Audio path uses transcribe_upload.
        h3 = _FakeHandler()
        with mock.patch.object(tutor_app, 'transcribe_upload', return_value=('Ice floats on water.', 2.4, 0.1)):
            tutor_app.H.api_reading_coach(h3, {'expected': 'Ice floats on water.', 'audio_b64': 'QUJD', 'mime': 'audio/webm'})
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(h3.sent[1]['accuracy_percent'], 100.0)

        # Session recap API: text, audio, list, delete.
        hr = _FakeHandler()
        tutor_app.H.api_recap_create(hr, {'transcript': 'We decided to review cells. I am still unsure about mitosis. Remember ATP is energy.'})
        self.assertEqual(hr.sent[0], 200)
        rec = hr.sent[1]['recap']
        self.assertTrue(rec['title'])
        self.assertTrue(any('review cells' in d for d in rec['decisions']))
        self.assertTrue(any('mitosis' in l for l in rec['loose_ends']))
        self.assertTrue(rec['cards'])
        hlist = _FakeHandler()
        tutor_app.H.api_recaps_list(hlist)
        self.assertEqual(hlist.sent[0], 200)
        self.assertEqual(len(hlist.sent[1]['recaps']), 1)
        hra = _FakeHandler()
        with mock.patch.object(tutor_app, 'transcribe_upload', return_value=('We decided to rest tomorrow and check osmosis later.', 4.0, 0.1)):
            tutor_app.H.api_recap_create(hra, {'audio_b64': 'QUJD', 'mime': 'audio/webm'})
        self.assertEqual(hra.sent[0], 200)
        self.assertGreater(hra.sent[1]['recap']['wpm'], 0)
        hdel = _FakeHandler()
        tutor_app.H.api_recap_delete(hdel, rec['id'])
        self.assertEqual(hdel.sent[0], 200)
        hdel2 = _FakeHandler()
        tutor_app.H.api_recap_delete(hdel2, rec['id'])
        self.assertEqual(hdel2.sent[0], 404)
        hbe = _FakeHandler()
        tutor_app.H.api_recap_create(hbe, {'transcript': '   '})
        self.assertEqual(hbe.sent[0], 400)

    def test_dictation_vocab_learned_from_edit_and_applied_to_voice_turn(self):
        saved = history_db.save_turn('dict-chat', 'use pi tor for models', 'Pi is a runtime.',
                                     dictation={'wpm': 150, 'words': 5, 'audio_sec': 2.0, 'finish_sec': 0.1})
        uid = saved['user_message_id']
        h = _FakeHandler()
        tutor_app.H.api_message_edit(h, {'session_id': 'dict-chat', 'message_id': uid, 'text': 'use PyTorch for models'})
        self.assertEqual(h.sent[0], 200)
        learned = history_db.list_dictation_vocab()
        self.assertTrue(any(v['wrong'] == 'pi tor' and v['right'] == 'PyTorch' for v in learned))
        hv = _FakeHandler()
        tutor_app.H.api_dictation_vocab_list(hv)
        self.assertEqual(hv.sent[0], 200)
        self.assertEqual(hv.sent[1]['entries'][0]['right'], 'PyTorch')
        # Next spoken turn is corrected before Pi and context includes the vocabulary hint.
        captured = []
        def fake_run(session_id, message, **kwargs):
            captured.append(message)
            return {'text': 'PyTorch reply.', 'seconds': 0.4, 'first_sec': 0.1, 'usage': {}, 'cache': {},
                    'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                    'memory_updates': {'profile': {}, 'memories': []}}
        hc = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=fake_run), \
             mock.patch.object(tutor_app, 'pi_session_exists', return_value=True), \
             mock.patch.object(tutor_app, 'pi_available', return_value=False), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=AssertionError('quiet')):
            tutor_app.H.api_chat(hc, {'session_id': 'dict-chat-2', 'text': 'use pi tor today',
                                      'dictation': {'wpm': 140, 'words': 4, 'audio_sec': 1.8, 'finish_sec': 0.1},
                                      'speak': False})
        self.assertEqual(hc.sent[0], 200)
        sent = captured[0]
        self.assertIn('use PyTorch today', sent)
        self.assertIn('Dictation vocabulary', sent)
        self.assertIn('pi tor', sent)
        self.assertIn('PyTorch', sent)
        # Deleting the learned correction removes it from the API and future context.
        vid = learned[0]['id']
        hd = _FakeHandler()
        tutor_app.H.api_dictation_vocab_delete(hd, vid)
        self.assertEqual(hd.sent[0], 200)
        hd2 = _FakeHandler()
        tutor_app.H.api_dictation_vocab_delete(hd2, vid)
        self.assertEqual(hd2.sent[0], 404)
        self.assertEqual(history_db.list_dictation_vocab(), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
