#!/usr/bin/env python3
"""Wave 1 core tests: OAuth next validation, session epochs, quota reset info, turn replay."""
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import flags
import google_auth
import history_db
import tenant
import tutor_app


class WaveCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
        cls.schema = 'wave_c_' + uuid.uuid4().hex[:10]
        cls.sub = 'sub-wave-' + uuid.uuid4().hex[:8]
        with history_db._raw_connect('public') as conn:
            conn.execute('CREATE SCHEMA IF NOT EXISTS "%s"' % cls.schema)
            conn.commit()
        tokens = tenant.activate(cls.schema, None)
        try:
            history_db.ensure_user_schema(cls.schema)
        finally:
            tenant.reset(tokens)
        history_db.upsert_auth_user({'sub': cls.sub, 'email': 'wave@example.com', 'name': 'Wave'}, cls.schema)

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect('public') as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
                conn.execute('DELETE FROM public.auth_users WHERE google_sub = %s', (cls.sub,))
                conn.commit()
        except Exception:
            pass

    def test_safe_next_path(self):
        self.assertEqual(google_auth.safe_next_path('/review?x=1'), '/review?x=1')
        self.assertEqual(google_auth.safe_next_path('/share'), '/share')
        self.assertEqual(google_auth.safe_next_path('/?capture=abc'), '/?capture=abc')
        for bad in ('//evil.com/x', 'https://evil.com', '/\\evil', '/login', '/login?x=1',
                    '/api/auth/me', '/auth/google', 'javascript:alert(1)', '', None, '/a\r\nb'):
            self.assertEqual(google_auth.safe_next_path(bad), '', repr(bad))

    def test_flags_and_public_asset_table(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {'ZIVO_TEST_FLAG': 'yes'}, clear=False):
            self.assertTrue(flags.flag('ZIVO_TEST_FLAG', False))
        with mock.patch.dict(os.environ, {'ZIVO_TEST_FLAG': 'off'}, clear=False):
            self.assertFalse(flags.flag('ZIVO_TEST_FLAG', True))
        with mock.patch.dict(os.environ, {'ZIVO_TEST_FLAG': ''}, clear=False):
            self.assertTrue(flags.flag('ZIVO_TEST_FLAG', True))
            self.assertFalse(flags.flag('ZIVO_TEST_FLAG', False))
        self.assertIn('/upload.js', tutor_app.WEB_PUBLIC_ASSET_PATHS)
        self.assertIn('/manifest.webmanifest', tutor_app.WEB_PUBLIC_ASSET_PATHS)
        self.assertTrue(all(isinstance(v, tuple) and len(v) == 4 for v in tutor_app.WEB_PUBLIC_ASSETS.values()))

    def test_session_epoch_claim_and_check(self):
        old = {'sub': self.sub, 'email': 'wave@example.com', 'name': 'Wave'}
        with mock.patch.dict(os.environ, {'ZIVO_SESSION_SECRET': 's' * 40}):
            token = google_auth.make_session(old)
            parsed = google_auth.verify_session(token)
            self.assertEqual(parsed.get('epoch'), 0)
            self.assertTrue(tutor_app._session_epoch_allowed(parsed))
            with history_db._raw_connect('public') as conn:
                conn.execute("UPDATE public.auth_users SET session_epoch = session_epoch + 1 WHERE google_sub = %s", (self.sub,))
                conn.commit()
            try:
                import trust_db
                trust_db.clear_epoch_cache()
            except Exception:
                pass
            # Old cookie is rejected, freshly minted cookie with current epoch passes.
            self.assertFalse(tutor_app._session_epoch_allowed(parsed))
            cur = tutor_app._auth_session_epoch(self.sub)
            self.assertGreaterEqual(cur, 1)
            fresh = google_auth.verify_session(google_auth.make_session(old, epoch=cur))
            self.assertTrue(tutor_app._session_epoch_allowed(fresh))
        # Mocked users without an epoch key keep backward compatibility.
        self.assertTrue(tutor_app._session_epoch_allowed({'sub': self.sub, 'email': 'wave@example.com'}))
        # Missing auth row allows legacy epoch 0 only.
        self.assertTrue(tutor_app._session_epoch_allowed({'sub': 'missing-' + uuid.uuid4().hex, 'epoch': 0}))
        self.assertFalse(tutor_app._session_epoch_allowed({'sub': 'missing-' + uuid.uuid4().hex, 'epoch': 2}))

    def test_quota_reset_info_present(self):
        info = history_db._usage_reset_info()
        self.assertTrue(info.get('reset_at'))
        self.assertIsInstance(info.get('retry_after_sec'), int)
        self.assertGreater(info['retry_after_sec'], 0)
        tokens = tenant.activate(self.schema, None)
        try:
            with mock.patch.dict(os.environ, {'ZIVO_DAILY_CHAT_TURNS': '1'}):
                ok1 = history_db.bump_usage('chat_turns', 1)
                ok2 = history_db.bump_usage('chat_turns', 1)
            self.assertTrue(ok1['ok'])
            self.assertFalse(ok2['ok'])
            self.assertIn('reset_at', ok2)
            self.assertIn('retry_after_sec', ok2)
            usage = history_db.get_usage(self.schema)
            self.assertIn('reset_at', usage)
            self.assertIn('retry_after_sec', usage.get('metrics', {}).get('chat_turns', {}))
        finally:
            tenant.reset(tokens)

    def test_turn_replay_roundtrip(self):
        tokens = tenant.activate(self.schema, None)
        try:
            sid = 'wave-replay-' + uuid.uuid4().hex[:8]
            tid = 'turn-' + uuid.uuid4().hex
            self.assertIsNone(history_db.get_turn_replay(sid, tid))
            saved = history_db.save_turn(
                sid, 'What is 2+2?', 'It is 4.', turn_id=tid,
                quiz={'question': 'Two plus two?', 'options': ['3', '4', '5', '6'], 'answer': 1, 'explanation': '2+2=4'},
                blocks=[{'type': 'steps', 'title': 'Work', 'items': ['Add']}],
            )
            replay = history_db.get_turn_replay(sid, tid)
            self.assertIsNotNone(replay)
            self.assertEqual(replay['assistant_message_id'], saved['assistant_message_id'])
            self.assertEqual(replay['user_message_id'], saved['user_message_id'])
            self.assertEqual(replay['reply'], 'It is 4.')
            self.assertEqual(replay['transcript'], 'What is 2+2?')
            self.assertEqual((replay.get('quiz') or {}).get('answer'), 1)
            self.assertEqual(len(replay.get('blocks') or []), 1)
            self.assertIsNone(history_db.get_turn_replay(sid, 'other-turn'))
        finally:
            tenant.reset(tokens)


if __name__ == '__main__':
    unittest.main()
