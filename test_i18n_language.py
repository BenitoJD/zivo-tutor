#!/usr/bin/env python3
"""Tests for i18n bundles/DOM hooks, vocabulary notebook SRS, transliteration and
pluggable speech packs + language-practice mode."""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import history_db
import learner_style
import speech_packs
import translit
import tutor_app


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


class LanguagePureTests(unittest.TestCase):
    def test_transliteration_candidates_and_unicode_composition(self):
        self.assertEqual(translit.to_devanagari("namaste"), "नमस्ते")
        self.assertEqual(translit.to_devanagari("dhanyavaad"), "धन्यवाद")
        self.assertEqual(translit.to_devanagari("bharat"), "भरत")
        cands = translit.candidates("mera naam")
        texts = [c["text"] for c in cands]
        self.assertIn("मेर नाम", texts)
        self.assertIn("मेरा नाम", texts)
        self.assertEqual(cands[0]["script"], "Deva")
        self.assertEqual(cands[-1]["script"], "Latn")
        # Accented Latin is NFC-composed; punctuation and existing Devanagari stay.
        self.assertEqual(translit.compose_safely("cafe\u0301"), "café")
        cand = translit.candidates("नमस्ते")
        self.assertEqual(cand[0]["text"], "नमस्ते")
        self.assertEqual(len(cand), 1)
        self.assertEqual(translit.to_devanagari("mera naam!"), "मेर नाम!")

    def test_speech_pack_registry_and_fallbacks(self):
        en = speech_packs.resolve_voice("en", None)
        self.assertEqual((en["voice"], en["lang"], en["fallback"]), ("arthur", "en-us", False))
        hi = speech_packs.resolve_voice("hi", None)
        self.assertEqual((hi["voice"], hi["lang"], hi["language"], hi["fallback"]), ("arthur", "en-us", "en", True))
        self.assertEqual(hi["requested_language"], "hi")
        hi_m = speech_packs.resolve_voice("hi", "Milo")
        self.assertEqual(hi_m["voice"], "arthur")
        self.assertTrue(hi_m["fallback"])
        mr = speech_packs.resolve_voice("mr", None)
        self.assertEqual((mr["language"], mr["requested_language"], mr["fallback"]), ("en", "mr", True))
        es = speech_packs.resolve_voice("es", None)
        self.assertFalse(es["fallback"])
        self.assertEqual((es["voice"], es["language"], es["requested_language"]), ("javier", "es", "es"))
        es_v = speech_packs.resolve_voice("es-MX", "Valeria")
        self.assertEqual((es_v["voice"], es_v["lang"], es_v["fallback"]), ("valeria", "es", False))
        unk = speech_packs.resolve_voice("xx", None)
        self.assertEqual(unk["voice"], "arthur")
        caps = speech_packs.capabilities()
        self.assertEqual({p["code"] for p in caps["packs"]}, {"en", "hi", "mr", "es"})
        self.assertEqual([v["id"] for v in caps["voices"]], ["arthur", "nora", "javier", "valeria"])
        self.assertEqual(caps["asr"]["languages"], ["en", "es", "hi", "mr"])
        self.assertEqual(caps["asr"]["provider"], "tinyasr")
        self.assertEqual(caps["asr"]["model"], "TelegramMessenger/TinyASR")
        self.assertTrue(caps["asr"]["on_device"])
        self.assertEqual(caps["tts"]["provider"], "neutts")
        self.assertTrue(caps["tts"]["on_device"])
        self.assertNotIn("whisper_fallback", caps["asr"])
        self.assertIn("neutts-mini-1", caps["tts"]["engine"])
        h = _FakeHandler()
        tutor_app.H.api_speech_packs(h)
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["ok"])
        self.assertEqual(len(h.sent[1]["packs"]), 4)
        # Async TTS request resolves language and voice and reports the English fallback honestly.
        def _tts_async(data, prefs=None):
            import feature_eta_async
            import eta.workflows.async_ops as async_ops
            h = _FakeHandler('/api/tts/async')
            captured = {}

            class _Job:
                id = 'tts-job-1'
                status = type('_St', (), {'value': 'queued'})()

            def _submit(**kw):
                captured.update(kw)
                req = async_ops.normalize_tts_request(
                    kw['text'], speed=kw['speed'], voice=kw['voice'], lang=kw['lang'])
                return None, _Job(), req

            with mock.patch.object(feature_eta_async.tts_cache, 'get_cached', return_value=None), \
                 mock.patch.object(feature_eta_async, 'submit_tts_job', side_effect=_submit), \
                 mock.patch.object(tutor_app, '_profile_voice_prefs', return_value=prefs or (None, None)):
                self.assertTrue(feature_eta_async.handle_post_json(h, '/api/tts/async', data))
            return h.sent, captured

        h2, cap2 = _tts_async({'text': 'Hola', 'language': 'es'})
        self.assertEqual(h2[0], 202)
        self.assertEqual(cap2['lang'], 'es')
        self.assertEqual(h2[1]['voice'], 'javier')
        self.assertFalse(h2[1]['voice_fallback'])
        h3, cap3 = _tts_async({'text': 'Hello', 'language': 'hi', 'voice': 'arthur'})
        self.assertEqual(h3[1]['voice'], 'arthur')
        self.assertEqual(cap3['voice'], 'arthur')
        # The raw request keeps its language tag; submit_tts_job normalizes it to en-us/en.
        self.assertEqual(cap3['lang'], 'hi')
        self.assertEqual(h3[1]['language'], 'en')
        self.assertTrue(h3[1]['voice_fallback'])
        # Saved profile voice pref from the Settings picker drives async TTS when no override is sent.
        h4, cap4 = _tts_async({'text': 'Hello'}, prefs=('en', 'nora'))
        self.assertEqual(h4[0], 202)
        self.assertEqual(h4[1]['voice'], 'nora')
        self.assertEqual(cap4['voice'], 'nora')
        # Legacy cloud voice preferences still resolve to the matching on-device speaker.
        h5, cap5 = _tts_async({'text': 'Hello'}, prefs=('en', 'Dean'))
        self.assertEqual(h5[1]['voice'], 'arthur')
        self.assertFalse(h5[1]['voice_fallback'])

    def test_language_learning_mode_notes_and_style_context(self):
        self.assertEqual(learner_style.language_mode_note({'target_language': ''}), '')
        note = learner_style.language_mode_note({'target_language': 'Spanish', 'language_level': 'intermediate'})
        self.assertIn('Spanish', note)
        self.assertIn('intermediate', note)
        self.assertIn('English', note)
        ctx = learner_style.build_style_context({'target_language': 'French', 'language_level': 'beginner', 'tone': 'warm'}, persona='simple')
        self.assertTrue(any('French' in line for line in ctx))
        self.assertEqual(learner_style.clean_target_language('<b>Hindi</b>'), 'bHindi/b')
        self.assertIn('&lt;', '&lt;')  # sanity for test file text
        with self.assertRaises(ValueError):
            learner_style.clean_ui_language('xx')
        with self.assertRaises(ValueError):
            learner_style.clean_voice_language('fr')

    def test_i18n_bundles_and_dom_hooks_are_complete(self):
        root = Path(__file__).resolve().parent
        en = json.loads((root / 'web' / 'locales' / 'en.json').read_text(encoding='utf-8'))
        for code in ('hi', 'mr', 'es'):
            data = json.loads((root / 'web' / 'locales' / f'{code}.json').read_text(encoding='utf-8'))
            self.assertEqual(set(data.keys()), set(en.keys()), code)
            self.assertTrue(all(str(v).strip() for v in data.values()), code)
        js = (root / 'web' / 'i18n.js').read_text(encoding='utf-8')
        for needle in ('data-i18n', 'data-i18n-placeholder', 'data-i18n-aria', 'dirFor', 'zivo-i18n-ready', 'RTL'):
            self.assertIn(needle, js)
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('data-i18n="nav.tutor"', html)
        self.assertIn('html[dir="rtl"] .topbar-left', html)
        self.assertIn('<script defer src="/i18n.js"></script>', html)
        # Manifest language follows saved profile UI language; default remains English.
        self.assertIn('renderSettingsLanguageCard', html)
        self.assertIn('renderVocabularyCard', html)
        self.assertIn('vocabQuickBar', html)
        self.assertIn('/api/vocab', html)
        self.assertIn('/api/translit', html)
        self.assertIn('translit-bar', html)
        self.assertIn('settingUILanguage', html)
        self.assertIn('settingTargetLanguage', html)
        self.assertIn('settingVoiceLanguage', html)
        self.assertIn('setVoiceRow', html)
        self.assertIn('data-voice-choice', html)
        self.assertIn('chooseSpokenVoice', html)
        self.assertIn('/api/speech/packs', html)
        with mock.patch.object(tutor_app.history_db, 'get_learner_profile', return_value={'prefs': {'ui_language': 'hi'}}):
            m = json.loads(tutor_app.render_manifest_bytes().decode('utf-8'))
            self.assertEqual((m['lang'], m['dir']), ('hi', 'ltr'))
        with mock.patch.object(tutor_app.history_db, 'get_learner_profile', return_value={'prefs': {}}):
            m0 = json.loads(tutor_app.render_manifest_bytes().decode('utf-8'))
            self.assertEqual((m0['lang'], m0['dir']), ('en', 'ltr'))
        with mock.patch.object(tutor_app.history_db, 'get_learner_profile', side_effect=RuntimeError('db down')):
            m2 = json.loads(tutor_app.render_manifest_bytes().decode('utf-8'))
            self.assertEqual(m2['lang'], 'en')
        h = _FakeHandler()
        tutor_app.H.api_translit(h, {'text': 'mera naam', 'target': 'hi'})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(any(c['text'] == 'मेरा नाम' for c in h.sent[1]['candidates']))
        hb = _FakeHandler()
        tutor_app.H.api_translit(hb, {'text': ''})
        self.assertEqual(hb.sent[0], 400)


class TTSPackSelectionTests(unittest.TestCase):
    def test_synthesize_cached_passes_selected_voice_and_lang(self):
        import tempfile
        calls = []

        def fake_tts(text, speed=1.0, voice=None, lang=None):
            calls.append((text, speed, voice, lang))
            return 'QUJD', 0.05, 0.2

        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {'ZIVO_TTS_CACHE': '1', 'ZIVO_TTS_CACHE_DIR': td}), \
             mock.patch.object(tutor_app, 'tts_b64', side_effect=fake_tts):
            cfg = speech_packs.resolve_voice('es', 'Valeria')
            out = tutor_app.synthesize_cached('Hola', 1.0, voice=cfg['voice'], lang=cfg['lang'])
            self.assertEqual(calls[-1], ('Hola', 1.0, 'valeria', 'es'))
            self.assertEqual(out['key'], __import__('tts_cache').cache_key('Hola', 1.0, voice='valeria'))
            # Default English keeps the two-argument mock contract unchanged.
            tutor_app.synthesize_cached('Hello', 1.0)
            self.assertEqual(calls[-1], ('Hello', 1.0, None, None))


class LanguageIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
            conn.execute('TRUNCATE TABLE learner_profile, learner_memories, vocabulary_entries RESTART IDENTITY CASCADE')

    def tearDown(self):
        try:
            with history_db._connect() as conn:
                conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
                conn.execute('TRUNCATE TABLE learner_profile, learner_memories, vocabulary_entries RESTART IDENTITY CASCADE')
        except Exception:
            pass

    def test_profile_language_prefs_validation_and_public_shape(self):
        prof = history_db.update_learner_profile({'prefs': {
            'ui_language': 'hi', 'target_language': ' Spanish ', 'language_level': 'intermediate',
            'voice_language': 'hi', 'tts_voice': 'nora'}})
        self.assertEqual(prof['ui_language'], 'hi')
        self.assertEqual(prof['target_language'], 'Spanish')
        self.assertEqual(prof['language_level'], 'intermediate')
        self.assertEqual(prof['voice_language'], 'hi')
        self.assertEqual(prof['tts_voice'], 'nora')
        self.assertIn('Language practice mode', learner_style.language_mode_note(prof))
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'prefs': {'ui_language': 'xx'}})
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'prefs': {'voice_language': 'fr'}})
        with self.assertRaises(ValueError):
            history_db.update_learner_profile({'prefs': {'tts_voice': 'nope'}})
        # Existing style prefs remain untouched and merge-safe.
        prof2 = history_db.update_learner_profile({'prefs': {'tone': 'warm'}})
        self.assertEqual(prof2['ui_language'], 'hi')
        self.assertEqual(prof2['tone'], 'warm')

    def test_vocabulary_notebook_crud_auto_gloss_srs_and_review_push(self):
        saved = history_db.save_turn('vocab-chat', 'Bio question', 'Answer text')
        uturn = saved['user_message_id']; aturn = saved['assistant_message_id']
        entry = history_db.save_vocabulary('photosynthesis', 'How plants convert light to food', source='chat',
                                           source_session_id='vocab-chat', source_message_id=aturn, push_review=True)
        self.assertEqual(entry['term'], 'photosynthesis')
        self.assertTrue(entry['pushed_review_item'])
        self.assertTrue(entry['due'])
        with history_db._connect() as conn:
            ri = conn.execute("SELECT * FROM review_items WHERE item_key = %s", ('v:%d' % entry['id'],)).fetchone()
        self.assertIsNotNone(ri)
        self.assertEqual(ri['kind'], 'flashcard')
        self.assertEqual(ri['prompt'], 'photosynthesis')
        self.assertEqual(ri['source_message_id'], aturn)
        # Saving the same term again updates meaning (case-insensitive) instead of duplicating.
        e2 = history_db.save_vocabulary('Photosynthesis', 'Plants make sugar from light', source='manual')
        self.assertEqual(e2['id'], entry['id'])
        self.assertEqual(e2['meaning'], 'Plants make sugar from light')
        # Auto-gloss from a context sentence when meaning is blank.
        auto = history_db.save_vocabulary('mitochondria', '', context='Mitochondria release energy from food in cells. They are organelles.')
        self.assertIn('Mitochondria release energy', auto['meaning'])
        listing = history_db.list_vocabulary()
        self.assertEqual(listing['total'], 2)
        self.assertEqual(listing['due_now'], 2)
        # Grade with the SRS scheduler; linked review item mirrors the state.
        graded = history_db.grade_vocabulary(entry['id'], 'easy')
        self.assertTrue(graded['is_correct'])
        self.assertGreater(graded['entry']['interval_days'], 0)
        self.assertFalse(graded['entry']['due'])
        with history_db._connect() as conn:
            ri2 = conn.execute("SELECT * FROM review_items WHERE item_key = %s", ('v:%d' % entry['id'],)).fetchone()
            att = conn.execute("SELECT * FROM review_attempts WHERE item_id = %s", (int(ri['id']),)).fetchall()
        self.assertGreater(ri2['interval_days'], 0)
        self.assertEqual(len(att), 1)
        self.assertEqual(att[0]['grade'], 'easy')
        with self.assertRaises(ValueError):
            history_db.grade_vocabulary(entry['id'], 'nope')
        self.assertIsNone(history_db.grade_vocabulary(999999, 'good'))
        # API handlers: save (auto-gloss), list due, grade, delete.
        h = _FakeHandler()
        tutor_app.H.api_vocab_save(h, {'term': 'osmosis', 'meaning': '', 'context': 'Osmosis moves water across a membrane.'})
        self.assertEqual(h.sent[0], 200)
        self.assertIn('Osmosis moves water', h.sent[1]['entry']['meaning'])
        hl = _FakeHandler('/api/vocab?due=1')
        tutor_app.H.api_vocab_list(hl)
        self.assertEqual(hl.sent[0], 200)
        self.assertTrue(any(e['term'] == 'osmosis' for e in hl.sent[1]['entries']))
        hg = _FakeHandler()
        tutor_app.H.api_vocab_grade(hg, {'id': h.sent[1]['entry']['id'], 'grade': 'good'})
        self.assertEqual(hg.sent[0], 200)
        hd = _FakeHandler()
        tutor_app.H.api_vocab_delete(hd, int(h.sent[1]['entry']['id']))
        self.assertEqual(hd.sent[0], 200)
        hb = _FakeHandler()
        tutor_app.H.api_vocab_save(hb, {'term': '', 'meaning': 'x'})
        self.assertEqual(hb.sent[0], 400)
        hb2 = _FakeHandler()
        tutor_app.H.api_vocab_save(hb2, {'term': 'mystery', 'meaning': '', 'context': 'no mention here'})
        self.assertEqual(hb2.sent[0], 400)
        hb3 = _FakeHandler()
        tutor_app.H.api_vocab_grade(hb3, {'id': 'abc', 'grade': 'good'})
        self.assertEqual(hb3.sent[0], 400)
        self.assertTrue(history_db.delete_vocabulary(auto['id']))
        self.assertFalse(history_db.delete_vocabulary(auto['id']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
