#!/usr/bin/env python3
"""Per-account workspace isolation tests (PostgreSQL schema per Google identity)."""
import os
import tempfile
import uuid
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import backup_kit
import history_db
import tenant
import tutor_app
import tutor_harness


def _run_as(schema, fn):
    tokens = tenant.activate(schema, {'email': schema + '@example.com', 'sub': schema})
    try:
        return fn()
    finally:
        tenant.reset(tokens)


class TenantSchemaIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas = ['u_t' + uuid.uuid4().hex[:8], 'u_t' + uuid.uuid4().hex[:8]]
        cls.subs = ['sub-' + uuid.uuid4().hex[:8], 'sub-' + uuid.uuid4().hex[:8]]
        for sc in cls.schemas:
            _run_as(sc, lambda sc=sc: history_db.ensure_user_schema(sc))

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect('public') as conn:
                for sc in cls.schemas:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                for sub in cls.subs:
                    conn.execute("DELETE FROM public.auth_users WHERE google_sub = %s", (sub,))
                for sc in cls.schemas:
                    conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
        except Exception:
            pass

    def test_schema_identity_mapping_and_owner_public(self):
        with mock.patch.dict(os.environ, {'ZIVO_OWNER_EMAILS': 'owner@example.com'}):
            self.assertEqual(tenant.schema_for_identity({'sub': 's1', 'email': 'owner@example.com'}), 'public')
            a = tenant.schema_for_identity({'sub': 's2', 'email': 'a@example.com'})
            b = tenant.schema_for_identity({'sub': 's2', 'email': 'changed@example.com'})
            self.assertEqual(a, b)
            self.assertTrue(a.startswith('u_') and len(a) == 18)
            self.assertNotEqual(a, tenant.schema_for_identity({'sub': 's3', 'email': 'a@example.com'}))
        self.assertEqual(tenant.sid_key('id1'), 'id1')
        tokens = tenant.activate(self.schemas[0], None)
        try:
            self.assertEqual(tenant.sid_key('id1'), self.schemas[0] + '|id1')
        finally:
            tenant.reset(tokens)
        self.assertEqual(tenant.sid_key('id1'), 'id1')

    def test_chats_profile_and_settings_are_isolated(self):
        sa, sb = self.schemas
        def write_a():
            history_db.save_turn('same-chat-id', 'Hello A', 'Reply A')
            history_db.update_learner_profile({'name': 'Alice', 'about': 'Isolated A'})
            history_db.update_learner_profile({'prefs': {'tone': 'warm'}})
            return history_db.list_sessions(), history_db.get_learner_profile()
        def write_b():
            before = (history_db.list_sessions(), history_db.get_learner_profile())
            history_db.save_turn('same-chat-id', 'Hello B', 'Reply B')
            history_db.update_learner_profile({'name': 'Bob'})
            return before, history_db.list_sessions(), history_db.get_learner_profile()
        a_sessions, a_profile = _run_as(sa, write_a)
        self.assertEqual(len(a_sessions), 1)
        self.assertEqual(a_profile['name'], 'Alice')
        b_before, b_sessions, b_profile = _run_as(sb, write_b)
        self.assertEqual(len(b_before[0]), 0)
        self.assertEqual(b_before[1]['name'], '')
        self.assertEqual(len(b_sessions), 1)
        self.assertEqual(b_profile['name'], 'Bob')
        # Same session id in two workspaces does not collide or leak.
        a_detail = _run_as(sa, lambda: history_db.get_session_with_messages('same-chat-id'))
        b_detail = _run_as(sb, lambda: history_db.get_session_with_messages('same-chat-id'))
        self.assertEqual(a_detail['messages'][0]['content'], 'Hello A')
        self.assertEqual(b_detail['messages'][0]['content'], 'Hello B')
        # In-memory session keys are namespaced outside public.
        def mem_keys():
            tutor_app.sessions.clear()
            tutor_app.sessions[tutor_app._tkey('sid')] = {'turn': 1}
            return list(tutor_app.sessions.keys())
        ka = _run_as(sa, mem_keys)
        kb = _run_as(sb, mem_keys)
        self.assertTrue(ka[0].startswith(sa + '|'))
        self.assertTrue(kb[0].startswith(sb + '|'))
        tutor_app.sessions.clear()

    def test_documents_review_and_backups_isolated(self):
        sa, sb = self.schemas
        def doc_a():
            doc = history_db.save_document('a.txt', 'txt', 'Tenant A secret', sha256='a' * 64, bytes_len=14, mime='text/plain')
            return doc.get('document', {}).get('id')
        def doc_b():
            doc = history_db.save_document('b.txt', 'txt', 'Tenant B data', sha256='b' * 64, bytes_len=12, mime='text/plain')
            return doc.get('document', {}).get('id')
        da = _run_as(sa, doc_a)
        db_ = _run_as(sb, doc_b)
        self.assertTrue(da and db_ and da != db_)
        self.assertEqual(_run_as(sa, lambda: len(history_db.list_documents().get('documents', []))), 1)
        self.assertEqual(_run_as(sb, lambda: len(history_db.list_documents().get('documents', []))), 1)
        self.assertEqual(_run_as(sa, lambda: [d['filename'] for d in history_db.list_documents().get('documents', [])]), ['a.txt'])
        self.assertEqual(_run_as(sb, lambda: [d['filename'] for d in history_db.list_documents().get('documents', [])]), ['b.txt'])
        # Backups scoped to schema subdirectory.
        pa = _run_as(sa, lambda: str(history_db.backup_dir()))
        pb = _run_as(sb, lambda: str(history_db.backup_dir()))
        self.assertNotEqual(pa, pb)
        self.assertTrue(pa.endswith(sa))
        self.assertTrue(pb.endswith(sb))

    def test_auth_users_and_daily_quotas(self):
        sa = self.schemas[0]
        row = history_db.upsert_auth_user({'sub': self.subs[0], 'email': 'tenant-a@example.com', 'name': 'A'}, sa)
        self.assertEqual(row['user_schema'], sa)
        self.assertIn(sa, history_db.list_user_schemas())
        with mock.patch.dict(os.environ, {'ZIVO_DAILY_CHAT_TURNS': '1'}):
            first = _run_as(sa, lambda: history_db.bump_usage('chat_turns', 1))
            second = _run_as(sa, lambda: history_db.bump_usage('chat_turns', 1))
        self.assertTrue(first['ok'])
        self.assertFalse(second['ok'])
        self.assertEqual(second['limit'], 1)
        self.assertGreaterEqual(second['used'], 2)
        # Another tenant still has its own quota counter.
        with mock.patch.dict(os.environ, {'ZIVO_DAILY_CHAT_TURNS': '1'}):
            other = _run_as(self.schemas[1], lambda: history_db.bump_usage('chat_turns', 1))
        self.assertTrue(other['ok'])

    def test_quota_gate_disabled_without_oauth(self):
        h = tutor_app.H.__new__(tutor_app.H)
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=False):
            self.assertTrue(h._quota_gate('api_calls', 1))
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'bump_usage', return_value={'ok': False, 'used': 2, 'limit': 1, 'error': 'limit'}):
            h._send = lambda code, payload: setattr(h, 'sent', (code, payload))
            self.assertFalse(h._quota_gate('api_calls', 1))
            self.assertEqual(h.sent[0], 429)

    def test_async_tts_route_quota_blocks_cloud_synthesis(self):
        import feature_eta_async
        import tts_cache

        class _Handler:
            def __init__(self):
                self.sent = None
                self._user = None

            def _send(self, code, body, extra_headers=None):
                self.sent = (code, body)

            def _quota_gate(self, kind, amount=1):
                return tutor_app._quota_gate_for(self, kind, amount)

            def _current_user(self):
                return None

            def _guest_error_payload(self):
                return {}

        h = _Handler()
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'bump_usage',
                               return_value={'ok': False, 'used': 10, 'limit': 5, 'error': 'Daily tts_chars limit reached'}), \
             mock.patch.object(tutor_app.history_db, '_usage_reset_info', return_value={}), \
             mock.patch.object(tts_cache, 'get_cached', return_value=None), \
             mock.patch.object(feature_eta_async, 'submit_tts_job', side_effect=AssertionError('should not enqueue')):
            _run_as(self.schemas[0], lambda: feature_eta_async.handle_post_json(
                h, '/api/tts/async', {'text': 'Hello learner', 'speed': 1.0}))
        self.assertEqual(h.sent[0], 429)
        self.assertEqual(h.sent[1]['quota']['kind'], 'tts_chars')

    def test_get_usage_reports_limits_without_incrementing(self):
        sa = self.schemas[0]
        with mock.patch.dict(os.environ, {'ZIVO_DAILY_CHAT_TURNS': '7'}):
            first = _run_as(sa, lambda: history_db.get_usage(sa))
            second = _run_as(sa, lambda: history_db.get_usage(sa))
        self.assertTrue(first['day'])
        self.assertEqual(first['metrics']['chat_turns']['limit'], 7)
        self.assertEqual(first['metrics']['chat_turns']['used'], second['metrics']['chat_turns']['used'])
        self.assertFalse(first['metrics']['chat_turns']['unlimited'])
        h = tutor_app.H.__new__(tutor_app.H)
        h._send = lambda code, payload: setattr(h, 'sent', (code, payload))
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'get_usage', return_value=first):
            _run_as(sa, h.api_account_usage)
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['workspace'], sa)
        self.assertIn('api_calls', h.sent[1]['metrics'])

    def test_pi_sessions_backups_and_deletes_are_tenant_scoped(self):
        sa, sb = self.schemas
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            with mock.patch.object(tutor_harness, 'TUTOR_SESSIONS', tdp):
                pub = tdp / ('2026-01-01T00-00-00-000Z_zivo_' + '1' * 32 + '.jsonl')
                stale = tdp / 'stale.jsonl'
                pub.write_text('public', encoding='utf-8')
                stale.write_text('stale', encoding='utf-8')

                def make_file(schema, sid, label):
                    def write():
                        psid = tutor_harness.pi_session_id(sid)
                        fp = tdp / ('2026-01-01T00-00-00-000Z_' + psid + '.jsonl')
                        fp.write_text(label, encoding='utf-8')
                        return fp
                    return _run_as(schema, write)

                fa = make_file(sa, 'shared-chat', 'tenant A')
                fb = make_file(sb, 'shared-chat', 'tenant B')
                self.assertNotEqual(fa.name, fb.name)
                self.assertEqual(fa.read_text(encoding='utf-8'), 'tenant A')
                self.assertEqual(fb.read_text(encoding='utf-8'), 'tenant B')
                self.assertEqual(_run_as(sa, lambda: [p.name for p in history_db._own_pi_session_files(tdp)]), [fa.name])
                self.assertEqual(_run_as(sb, lambda: [p.name for p in history_db._own_pi_session_files(tdp)]), [fb.name])
                self.assertEqual(_run_as('public', lambda: [p.name for p in history_db._own_pi_session_files(tdp)]), [pub.name])
                backup_a = _run_as(sa, history_db._pi_sessions_for_backup)
                self.assertEqual(list(backup_a.keys()), ['pi_sessions/' + fa.name])
                self.assertEqual(backup_a['pi_sessions/' + fa.name], b'tenant A')
                # Deleting tenant A sessions removes only A's prefix.
                self.assertEqual(_run_as(sa, tutor_harness.delete_all_pi_sessions), 1)
                self.assertFalse(fa.exists())
                self.assertTrue(fb.exists())
                self.assertTrue(pub.exists())
                # Public replace/delete removes legacy/public/stale files but never tenant files.
                self.assertEqual(_run_as('public', tutor_harness.delete_all_pi_sessions), 2)
                self.assertFalse(pub.exists())
                self.assertFalse(stale.exists())
                self.assertTrue(fb.exists())

    def test_restore_only_restores_current_tenant_pi_files(self):
        sc = 'u_t' + uuid.uuid4().hex[:8]
        other = self.schemas[0]
        try:
            _run_as(sc, lambda: history_db.ensure_user_schema(sc))
            with tempfile.TemporaryDirectory() as td:
                tdp = Path(td)
                arch = tdp / 'tenant-restore.zivo.tar.gz'

                def build():
                    export = history_db.export_all()
                    prefix = tenant.pi_session_prefix(sc)
                    own = '2026-02-01T00-00-00-000Z_' + prefix + 'a' * 32 + '.jsonl'
                    evil_public = '2026-02-01T00-00-00-000Z_zivo_' + 'b' * 32 + '.jsonl'
                    evil_other = '2026-02-01T00-00-00-000Z_' + tenant.pi_session_prefix(other) + 'c' * 32 + '.jsonl'
                    extra = {
                        'pi_sessions/' + own: b'own session\n',
                        'pi_sessions/' + evil_public: b'evil public\n',
                        'pi_sessions/' + evil_other: b'evil other\n',
                    }
                    backup_kit.write_archive(arch, export, extra, schema_version=history_db.SCHEMA_VERSION)
                    return own, evil_public, evil_other

                own, evil_public, evil_other = _run_as(sc, build)

                def restore():
                    with mock.patch.object(tutor_harness, 'TUTOR_SESSIONS', tdp):
                        res = history_db.restore_backup(arch, merge=False, pre_snapshot=False)
                        return res, (tdp / own).exists(), (tdp / evil_public).exists(), (tdp / evil_other).exists()

                res, own_ok, evil_pub_ok, evil_other_ok = _run_as(sc, restore)
                self.assertTrue(res['ok'])
                self.assertEqual(res['restored_pi_sessions'], 1)
                self.assertTrue(own_ok)
                self.assertFalse(evil_pub_ok)
                self.assertFalse(evil_other_ok)
        finally:
            try:
                with history_db._raw_connect('public') as conn:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
            except Exception:
                pass

    def test_shell_capable_diagram_illustrator_blocked_for_non_owner(self):
        sa = self.schemas[0]
        self.assertTrue(_run_as('public', tutor_app.pi_diagram_allowed_here))
        self.assertFalse(_run_as(sa, tutor_app.pi_diagram_allowed_here))
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM_ANY_TENANT': '1'}):
            self.assertTrue(_run_as(sa, tutor_app.pi_diagram_allowed_here))
        h = tutor_app.H.__new__(tutor_app.H)
        h._send = lambda code, payload: setattr(h, 'sent', (code, payload))
        payload = {'question': 'q', 'explanation': 'e', 'rough_svg': '<svg/>'}
        _run_as(sa, lambda: h.api_diagram_job_create(payload))
        self.assertEqual(h.sent[0], 403)

    def test_work_residue_cleanup_is_tenant_scoped(self):
        sa, sb = self.schemas
        with tempfile.TemporaryDirectory() as tw, tempfile.TemporaryDirectory() as rr, tempfile.TemporaryDirectory() as tt:
            work = Path(tw)
            pub = work / 'attachments-public.json'
            pub.write_text('{}', encoding='utf-8')
            name_a = 'attachments-' + _run_as(sa, lambda: tenant.temp_prefix('attachments')) + '-a.json'
            name_b = 'attachments-' + _run_as(sb, lambda: tenant.temp_prefix('attachments')) + '-b.json'
            fa = work / name_a
            fb = work / name_b
            fa.write_text('{}', encoding='utf-8')
            fb.write_text('{}', encoding='utf-8')
            with mock.patch.object(tutor_harness, 'TUTOR_WORK', work), \
                 mock.patch.object(tutor_harness, 'TUTOR_REPO_ROOT', Path(rr)), \
                 mock.patch.object(tutor_harness.tempfile, 'gettempdir', return_value=tt):
                self.assertEqual(_run_as(sa, tutor_harness.work_residue_report), {'files': 1, 'dirs': 0, 'total': 1})
                self.assertEqual(_run_as(sb, tutor_harness.work_residue_report), {'files': 1, 'dirs': 0, 'total': 1})
                self.assertEqual(_run_as('public', tutor_harness.work_residue_report), {'files': 1, 'dirs': 0, 'total': 1})
                removed = _run_as(sa, lambda: tutor_harness.purge_work_residue(0))
                self.assertEqual(removed['files'], 1)
                self.assertFalse(fa.exists())
                self.assertTrue(fb.exists())
                self.assertTrue(pub.exists())
                self.assertEqual(_run_as('public', tutor_harness.work_residue_report), {'files': 1, 'dirs': 0, 'total': 1})


if __name__ == '__main__':
    unittest.main(verbosity=2)
