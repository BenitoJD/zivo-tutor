#!/usr/bin/env python3
"""Security and multi-tenant hardening regression tests (auth gates, quotas, caches, child env)."""
import http.client
import json
import os
import tempfile
import threading
import time
import uuid
import unittest
from pathlib import Path
from unittest import mock

ARTICLE_HTML = ('<!DOCTYPE html><html><head><title>Why ice floats</title></head><body><article>'
                '<h1>Why ice floats</h1><p>Ice floats on water because frozen water forms an open '
                'hexagonal lattice that takes up more space than liquid water, lowering its density. '
                'This explanation has enough text to pass the minimum readable page length threshold '
                'used by the web research fetcher.</p></article></body></html>')

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import local_tts
import local_asr
import diagram_harness
import google_auth
import history_db
import llm_models
import tenant
import tutor_app
import tutor_harness


def _run_as(schema, fn):
    tokens = tenant.activate(schema, {'email': schema + '@example.com', 'sub': schema})
    try:
        return fn()
    finally:
        tenant.reset(tokens)


class SecurityHardeningUnitTests(unittest.TestCase):
    def test_child_env_excludes_server_secrets(self):
        secrets = {
            'DEEPINFRA_API_KEY': 'speech-secret', 'CMD_API_KEY': 'cmd-secret',
            'AMR_LINK_API_KEY': 'amr-secret', 'AMR_API_KEY': 'amr-alias-secret',
            'OPENCODE_API_KEY': 'oc-secret', 'ZIVO_DATABASE_URL': 'postgresql://u:pw@db/zivo',
            'POSTGRES_PASSWORD': 'pg-secret', 'GOOGLE_OAUTH_CLIENT_SECRET': 'oauth-secret',
            'ZIVO_SESSION_SECRET': 'session-secret', 'ZIVO_AUTH_OWNER_FILE': '/data/auth_owner.json',
            'ZIVO_REPO_ROOT': '/srv/zivo', 'ZIVO_WEB_RESEARCH': '0', 'ZIVO_SEARX_BASES': 'https://search.example',
        }
        with mock.patch.dict(os.environ, secrets, clear=False):
            env = tenant.safe_child_env()
        for key in ('DEEPINFRA_API_KEY', 'CMD_API_KEY', 'AMR_LINK_API_KEY', 'AMR_API_KEY',
                    'OPENCODE_API_KEY', 'ZIVO_DATABASE_URL',
                    'POSTGRES_PASSWORD', 'GOOGLE_OAUTH_CLIENT_SECRET', 'ZIVO_SESSION_SECRET',
                    'ZIVO_AUTH_OWNER_FILE'):
            self.assertNotIn(key, env)
        self.assertEqual(env.get('ZIVO_REPO_ROOT'), '/srv/zivo')
        self.assertEqual(env.get('ZIVO_WEB_RESEARCH'), '0')
        self.assertEqual(env.get('ZIVO_SEARX_BASES'), 'https://search.example')
        th_src = Path(tutor_harness.__file__).read_text(encoding='utf-8')
        dh_src = Path(diagram_harness.__file__).read_text(encoding='utf-8')
        self.assertNotIn('os.environ.copy()', th_src)
        self.assertNotIn('os.environ.copy()', dh_src)
        self.assertIn('tenant.safe_child_env()', th_src)
        self.assertIn('tenant.safe_child_env()', dh_src)

    def test_models_json_has_no_shared_opencode_session_header(self):
        root = Path(__file__).resolve().parent
        raw = (root / 'harness' / 'agent' / 'models.json').read_text(encoding='utf-8')
        self.assertNotIn('x-opencode-session', raw)
        self.assertNotIn('zivo-pi-cache', raw)
        data = json.loads(raw)
        self.assertEqual(set(data['providers'].keys()), {'amr-link'})
        self.assertEqual(data['providers']['amr-link'].get('headers') or {}, {})
        self.assertEqual(data['providers']['amr-link']['baseUrl'], 'https://amr-link.open-design.ai/v1')
        self.assertIs(data['providers']['amr-link']['compat'].get('supportsStore'), False)
        self.assertEqual(data['providers']['amr-link']['compat']['promptCacheKeyMode'], 'enabled')
        self.assertTrue(data['providers']['amr-link']['compat']['supportsLongCacheRetention'])

    def test_offline_shell_is_removed_and_legacy_cache_is_cleared(self):
        root = Path(__file__).resolve().parent
        html = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in ('zivo-offline', 'clearOfflineCache', 'zivo-legacy-offline-cleaned'):
            self.assertIn(needle, html, needle)
        for retired in ('offlineScopedKey', 'zivo-offline-workspace', 'zivo-offline-ready',
                        'offlineAuthReady', 'offlineBanner', 'installOfflineFetchCache'):
            self.assertNotIn(retired, html, retired)
        self.assertIn('clearOfflineCache().then(function () { location.href = \'/api/auth/logout\'; }', html)
        self.assertIn("name.indexOf('zivo-offline') === 0", html)
        sw_retire = tutor_app.SW_RETIRE_SCRIPT
        self.assertIn('registration.unregister()', sw_retire)
        self.assertIn('caches.delete(name)', sw_retire)
        self.assertNotIn('Zivo is offline', sw_retire)
        self.assertFalse((root / 'web' / 'sw.js').exists())
        login = (root / 'web' / 'login.html').read_text(encoding='utf-8')
        self.assertIn("name.indexOf('zivo-offline') === 0", login)
        self.assertIn('deleteDatabase(name)', login)
        self.assertIn("k.indexOf('zivo-offline') === 0", login)

    def test_warm_pool_keeps_busy_worker_and_scopes_status(self):
        class Proc:
            def __init__(self): self.killed = False
            def poll(self): return None
            def stdin(self): return None

        busy_sid = _run_as('u_warm_a', lambda: tutor_harness.pi_session_id('busy-chat'))
        idle_sid = _run_as('u_warm_a', lambda: tutor_harness.pi_session_id('idle-chat'))
        other_sid = _run_as('u_warm_b', lambda: tutor_harness.pi_session_id('busy-chat'))
        now = time.time()
        w_busy = {'proc': Proc(), 'busy': True, 'last_used': now - 1, 'memory_spool': None,
                  'provider': 'amr-link', 'model': 'deepseek-v4.1-flash-eco-1214', 'schema': 'u_warm_a'}
        w_idle = {'proc': Proc(), 'busy': False, 'last_used': now - 10, 'memory_spool': None,
                  'provider': 'amr-link', 'model': 'deepseek-v4.1-flash-eco-1214', 'schema': 'u_warm_a'}
        w_other = {'proc': Proc(), 'busy': False, 'last_used': now - 5, 'memory_spool': None,
                   'provider': 'amr-link', 'model': 'deepseek-v4.1-flash-eco-1214', 'schema': 'u_warm_b'}
        cleaned = []
        prev_pool = dict(tutor_harness._WARM_POOL)
        prev_max = tutor_harness.WARM_MAX
        try:
            with tutor_harness._WARM_GUARD:
                tutor_harness._WARM_POOL.clear()
                tutor_harness._WARM_POOL.update({busy_sid: w_busy, idle_sid: w_idle, other_sid: w_other})
            tutor_harness.WARM_MAX = 2
            with mock.patch.object(tutor_harness, '_cleanup_worker', side_effect=cleaned.append):
                tutor_harness._prune_warm_pool()
                # One idle worker is evicted for the capacity cap, but the busy worker survives.
                self.assertEqual(len(cleaned), 1)
                self.assertIn(busy_sid, tutor_harness._WARM_POOL)
                self.assertNotIn(idle_sid, tutor_harness._WARM_POOL)
                with mock.patch.object(tutor_harness, '_cleanup_worker', side_effect=cleaned.append):
                    status_a = _run_as('u_warm_a', tutor_harness.warm_pool_status)
                    status_b = _run_as('u_warm_b', tutor_harness.warm_pool_status)
                    self.assertEqual(status_a['sessions'], [busy_sid])
                    self.assertEqual(status_b['sessions'], [other_sid])
                    evicted_a = _run_as('u_warm_a', tutor_harness.evict_warm_for_schema)
                    self.assertEqual(evicted_a, 0)  # busy worker stays on idle-only eviction
                    self.assertIn(busy_sid, tutor_harness._WARM_POOL)
                    evicted_b = _run_as('u_warm_b', tutor_harness.evict_warm_for_schema)
                    self.assertEqual(evicted_b, 1)
                    self.assertNotIn(other_sid, tutor_harness._WARM_POOL)
        finally:
            with tutor_harness._WARM_GUARD:
                tutor_harness._WARM_POOL.clear()
                tutor_harness._WARM_POOL.update(prev_pool)
            tutor_harness.WARM_MAX = prev_max

    def test_live_listening_bounds_interim_window_and_honors_disable(self):
        import numpy as np
        calls = []

        def fake_transcribe(pcm, **_kw):
            calls.append(len(pcm))
            return {'text': 'hello world', 'secs': 0.01, 'model': 'nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b'}

        with mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': 'test-key'}), \
             mock.patch.object(local_asr, 'asr_available', return_value=True):
            with mock.patch.object(tutor_app, 'LISTEN_CLOUD_INTERIM_WINDOW_SEC', 2.0), \
                 mock.patch.object(local_asr, 'transcribe_pcm', side_effect=fake_transcribe):
                item = tutor_app.start_live_listen()
                lid = item['id']
                try:
                    step = 4000
                    # 1 s of chunks triggers the first interim; 0.45 s later enough new audio arrives
                    # for the next interim whose snapshot must be capped to the 2 s window.
                    for i in range(0, 16000, step):
                        tutor_app.feed_live_listen(lid, np.zeros(step, dtype='float32'))
                    time.sleep(0.05)
                    time.sleep(0.45)
                    for i in range(0, 32000, step):
                        tutor_app.feed_live_listen(lid, np.zeros(step, dtype='float32'))
                    deadline = time.time() + 2.0
                    while time.time() < deadline:
                        with item['lock']:
                            if not item.get('submitting'):
                                break
                        time.sleep(0.01)
                    self.assertTrue(calls, 'interim ASR should have run')
                    self.assertLessEqual(max(calls), int(2.0 * 16000))
                    self.assertTrue(any(n <= int(2.0 * 16000) for n in calls))
                    res = tutor_app.end_live_listen(lid)
                    self.assertIsNotNone(res)
                    self.assertGreaterEqual(calls[-1], int(3.0 * 16000) - 16000)
                finally:
                    tutor_app.cancel_live_listen(lid)
            with mock.patch.dict(os.environ, {'ZIVO_LIVE_LISTEN': '0', 'DEEPINFRA_API_KEY': 'test-key'}):
                with self.assertRaises(local_asr.AsrError) as cm:
                    tutor_app.start_live_listen()
                self.assertIn('disabled', str(cm.exception))
                h = tutor_app.H.__new__(tutor_app.H)
                h._send = lambda code, payload: setattr(h, 'sent', (code, payload))
                with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=False):
                    tutor_app.H.api_listen_start(h)
                self.assertEqual(h.sent[0], 503)

    def test_quota_gate_fails_closed_on_database_error(self):
        h = tutor_app.H.__new__(tutor_app.H)
        h._send = lambda code, payload: setattr(h, 'sent', (code, payload))
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'bump_usage', side_effect=RuntimeError('db down')):
            self.assertFalse(h._quota_gate('api_calls', 1))
        self.assertEqual(h.sent[0], 503)
        self.assertIn('unavailable', h.sent[1]['error'].lower())

    def test_tenant_cache_clear_is_scoped(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            tts_base = tdp / 'tts'
            diag_base = tdp / 'diagrams'
            env = {'ZIVO_TTS_CACHE_DIR': str(tts_base), 'ZIVO_DIAGRAM_CACHE_DIR': str(diag_base),
                   'ZIVO_TTS_CACHE': '1', 'ZIVO_DIAGRAM_CACHE': '1'}
            with mock.patch.dict(os.environ, env):
                tts_base.mkdir(parents=True)
                diag_base.mkdir(parents=True)
                pub_tts = tts_base / 'pub.wav'
                pub_wav_side = tts_base / 'pub.json'
                pub_tts.write_bytes(b'RIFF')
                pub_wav_side.write_text('{}')
                ten_tts_dir = tts_base / 'tenants' / 'u_cache_a'
                ten_tts_dir.mkdir(parents=True)
                ten_wav = ten_tts_dir / 'a.wav'
                ten_wav.write_bytes(b'RIFF')
                other_tts_dir = tts_base / 'tenants' / 'u_cache_b'
                other_tts_dir.mkdir(parents=True)
                other_wav = other_tts_dir / 'b.wav'
                other_wav.write_bytes(b'RIFF')
                pub_svg = diag_base / 'pub.svg'
                pub_svg.write_text('<svg/>')
                ten_diag_dir = diag_base / 'tenants' / 'u_cache_a'
                ten_diag_dir.mkdir(parents=True)
                ten_svg = ten_diag_dir / 'a.svg'
                ten_svg.write_text('<svg/>')
                other_diag_dir = diag_base / 'tenants' / 'u_cache_b'
                other_diag_dir.mkdir(parents=True)
                other_svg = other_diag_dir / 'b.svg'
                other_svg.write_text('<svg/>')
                res = _run_as('u_cache_a', tutor_app._clear_tenant_caches)
                self.assertEqual(res.get('tts_cache_cleared'), 1)
                self.assertEqual(res.get('diagram_cache_cleared'), 1)
                self.assertFalse(ten_wav.exists())
                self.assertFalse(ten_svg.exists())
                self.assertTrue(pub_tts.exists() and pub_wav_side.exists())
                self.assertTrue(other_wav.exists())
                self.assertTrue(pub_svg.exists() and other_svg.exists())

    def test_logout_revokes_signed_session_cookie(self):
        with mock.patch.dict(os.environ, {'ZIVO_SESSION_SECRET': 's' * 40}, clear=False):
            token = google_auth.make_session({'sub': 's1', 'email': 'u@example.com', 'name': 'U'})
            self.assertIsNotNone(google_auth.verify_session(token))
            self.assertTrue(google_auth.revoke_session(token))
            self.assertIsNone(google_auth.verify_session(token))
            self.assertFalse(google_auth.revoke_session('bad.token'))

    def test_owner_bootstrap_file_maps_owner_to_public_schema(self):
        with tempfile.TemporaryDirectory() as td:
            owner = Path(td) / 'auth_owner.json'
            owner.write_text(json.dumps({'email': 'first@example.com', 'sub': 'sub-first'}), encoding='utf-8')
            with mock.patch.dict(os.environ, {'ZIVO_AUTH_OWNER_FILE': str(owner),
                                              'ZIVO_OWNER_EMAILS': '', 'ZIVO_ALLOWED_EMAILS': '',
                                              'ZIVO_ALLOWED_EMAIL_DOMAINS': ''}, clear=False):
                self.assertEqual(tenant.schema_for_identity({'email': 'first@example.com', 'sub': 'sub-first'}), 'public')
                self.assertTrue(tenant.schema_for_identity({'email': 'second@example.com', 'sub': 'sub-second'}).startswith('u_'))

    def test_web_research_pins_validated_ip_for_production_fetch(self):
        import socket
        import web_research as wr

        class Resp:
            status = 200
            headers = {'Content-Type': 'text/html; charset=utf-8'}
            def read(self, _n=-1): return ARTICLE_HTML.encode('utf-8')
            def close(self): return None

        opener = mock.MagicMock()
        opener.open.return_value = Resp()
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
        with mock.patch.object(wr.socket, 'getaddrinfo', return_value=infos), \
             mock.patch.object(wr.urllib.request, 'build_opener', return_value=opener) as build:
            res = wr.fetch_url('https://example.com/ice')
        self.assertTrue(res['ok'], res)
        handlers = build.call_args.args
        self.assertTrue(any(getattr(h, '_pinned_ip', None) == '93.184.216.34' for h in handlers))
        # Private targets fail before any connection is attempted.
        opener.reset_mock()
        with mock.patch.object(wr.socket, 'getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]), \
             mock.patch.object(wr.urllib.request, 'build_opener', return_value=opener) as build2:
            bad = wr.fetch_url('https://example.com/private')
        self.assertFalse(bad['ok'])
        self.assertIn('unsafe URL', bad['error'])
        opener.open.assert_not_called()
        build2.assert_not_called()

    def test_legacy_voice_aliases_and_case_insensitive_voice_mapping(self):
        import speech_packs
        self.assertEqual(speech_packs.canonical_voice('hm_omega'), 'arthur')
        self.assertEqual(speech_packs.resolve_voice('hi', 'hm_omega')['voice'], 'arthur')
        self.assertTrue(speech_packs.resolve_voice('hi', 'hm_omega')['fallback'])
        self.assertEqual(speech_packs.resolve_voice('en', 'AF_HEART')['voice'], 'nora')
        self.assertEqual(local_tts.voice_for('chloe', 'en-us'), 'nora')
        self.assertEqual(local_tts.voice_for('MILO', 'hi'), 'arthur')

    def test_current_user_rechecks_admission_and_public_bind_fails_closed(self):
        h = tutor_app.H.__new__(tutor_app.H)
        h._cookies = lambda: {google_auth.COOKIE_SESSION: 'tok'}
        user = {'sub': 's1', 'email': 'user@example.com', 'name': 'U', 'picture': ''}
        with mock.patch.object(tutor_app.google_auth, 'verify_session', return_value=user), \
             mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.google_auth, 'admit', return_value=False):
            self.assertIsNone(tutor_app.H._current_user(h))
        with mock.patch.object(tutor_app.google_auth, 'verify_session', return_value=user), \
             mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.google_auth, 'admit', return_value=True):
            self.assertEqual(tutor_app.H._current_user(h), user)
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=False):
            with mock.patch.dict(os.environ, {'ZIVO_HOST': '0.0.0.0', 'ZIVO_ALLOW_NO_AUTH': ''}, clear=False):
                self.assertTrue(tutor_app.H._auth_unconfigured_external(h))
            with mock.patch.dict(os.environ, {'ZIVO_HOST': '0.0.0.0', 'ZIVO_ALLOW_NO_AUTH': '1'}, clear=False):
                self.assertFalse(tutor_app.H._auth_unconfigured_external(h))
            with mock.patch.dict(os.environ, {'ZIVO_HOST': '127.0.0.1', 'ZIVO_ALLOW_NO_AUTH': ''}, clear=False):
                self.assertFalse(tutor_app.H._auth_unconfigured_external(h))

    def test_after_restore_cleanup_clears_tenant_runtime_state(self):
        sc = 'u_cleanup_a'
        with mock.patch.object(tutor_app, 'delete_all_pi_sessions', return_value=0), \
             mock.patch.object(tutor_app, 'evict_warm_for_schema', return_value=0) as evict, \
             mock.patch.object(tutor_app.llm_models, 'invalidate') as inv:
            def seed_and_clean():
                tutor_app.sessions[tutor_app._tkey('sid')] = {'turn': 1}
                tutor_app.attachments[tutor_app._tkey('aid')] = {'text': 'x'}
                tutor_app.voice_quiz_sessions[tutor_app._tkey('qid')] = {'items': []}
                ev = threading.Event()
                tutor_app.active_chat_cancels[tutor_app._tkey('tid')] = ev
                tutor_app._current_hub().emit('turn_finished', {'secret': 'temp'})
                h = tutor_app.H.__new__(tutor_app.H)
                res = h._after_restore_cleanup(keep_pi=True)
                return res, ev
            res, ev = _run_as(sc, seed_and_clean)
            self.assertTrue(res['cleared_sessions'])
            self.assertTrue(ev.is_set())
            inv.assert_called_with(sc)
            self.assertIn(mock.call(sc, include_busy=True), evict.call_args_list)
            self.assertEqual(_run_as(sc, lambda: len(tutor_app._tenant_keys(tutor_app.sessions))), 0)
            self.assertEqual(_run_as(sc, lambda: len(tutor_app._tenant_keys(tutor_app.voice_quiz_sessions))), 0)
            self.assertEqual(_run_as(sc, lambda: len(tutor_app._tenant_keys(tutor_app.active_chat_cancels))), 0)
            self.assertEqual(_run_as(sc, lambda: tutor_app._current_hub().list()), [])


class _EnvCtx:
    def __init__(self, values=None, clear=()):
        self.values = values or {}
        self.clear = tuple(clear)
        self.old = None

    def __enter__(self):
        self.old = dict(os.environ)
        for k in self.clear:
            os.environ.pop(k, None)
        os.environ.update(self.values)
        return self

    def __exit__(self, *a):
        os.environ.clear()
        os.environ.update(self.old)
        return False


_OAUTH_ENV = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REDIRECT_URI",
              "ZIVO_SESSION_SECRET", "ZIVO_ALLOWED_EMAILS", "ZIVO_ALLOWED_EMAIL_DOMAINS",
              "ZIVO_AUTH_OWNER_FILE", "ZIVO_ALLOW_ANY_GOOGLE", "ZIVO_HOST", "ZIVO_ALLOW_NO_AUTH",
              "ZIVO_OWNER_EMAILS")


class HttpAuthHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Quiet(tutor_app.H):
            def log_message(self, fmt, *args):
                return
        cls.server = tutor_app.ThreadingHTTPServer(('127.0.0.1', 0), Quiet)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def _request(self, method, path, cookie=None, body=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        headers = {'Connection': 'close'}
        if cookie:
            headers['Cookie'] = cookie
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
            headers['Content-Length'] = str(len(payload))
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            data = json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            data = {}
        return resp.status, dict(resp.getheaders()), raw, data

    def _base_env(self):
        return {
            'GOOGLE_OAUTH_CLIENT_ID': 'test-client-id.apps.googleusercontent.com',
            'GOOGLE_OAUTH_CLIENT_SECRET': 'test-secret',
            'GOOGLE_OAUTH_REDIRECT_URI': 'https://zivo.fyi/api/auth/google/callback',
            'ZIVO_SESSION_SECRET': 's' * 40,
            'ZIVO_ALLOWED_EMAILS': 'owner@example.com',
            'ZIVO_OWNER_EMAILS': 'owner@example.com',
            'ZIVO_AUTH_OWNER_FILE': '/tmp/zivo-test-owner-never-created.json',
            'ZIVO_HOST': '127.0.0.1',
            'ZIVO_GUEST_STARTS_PER_DAY': '1000',
        }

    def test_oauth_enabled_blocks_unauth_reads_patch_delete_and_leaks_no_health_stats(self):
        with _EnvCtx(self._base_env(), clear=_OAUTH_ENV):
            status, _, _, data = self._request('GET', '/api/sessions')
            self.assertEqual(status, 401)
            self.assertTrue(data.get('auth_required'))
            status, _, _, data = self._request('PATCH', '/api/sessions/abcd', body={'title': 'x'})
            self.assertEqual(status, 401)
            self.assertTrue(data.get('auth_required'))
            status, _, _, data = self._request('DELETE', '/api/memories/1')
            self.assertEqual(status, 401)
            self.assertTrue(data.get('auth_required'))
            status, _, _, root = self._request('GET', '/')
            self.assertEqual(status, 302)
            status, _, _, health = self._request('GET', '/api/health')
            self.assertEqual(status, 200)
            self.assertTrue(health.get('auth_required'))
            self.assertNotIn('database', health)
            self.assertNotIn('documents', health)
            self.assertNotIn('tts_cache', health)
            with mock.patch.object(tutor_app, 'readiness_snapshot',
                                   return_value={'ok': False, 'ready': False, 'subsystems': {'database': {'error': 'secret-path'}}}):
                status, _, _, ready = self._request('GET', '/api/ready')
            self.assertEqual(status, 503)
            self.assertTrue(ready.get('auth_required'))
            self.assertNotIn('subsystems', ready)
            self.assertNotIn('secret', json.dumps(ready))

    def test_signed_out_root_serves_landing_and_preserves_app_intent(self):
        from urllib.parse import parse_qs, urlparse
        guest_gids = []
        with _EnvCtx(self._base_env(), clear=_OAUTH_ENV):
            try:
                status, hdrs, _, _ = self._request('GET', '/')
                self.assertEqual(status, 302)
                self.assertEqual(hdrs.get('Location'), '/site/')
                status, hdrs, _, _ = self._request('GET', '/?utm_source=newsletter&ref=home')
                self.assertEqual(status, 302)
                self.assertEqual(hdrs.get('Location'), '/site/')
                for target in ('/?q=Explain%20gravity%20simply', '/?page=pricing', '/?capture=abc123', '/?guest=1'):
                    status, hdrs, raw, _ = self._request('GET', target)
                    self.assertEqual(status, 200, target)
                    self.assertIn(b'Zivo - Learn anything, out loud.', raw)
                    set_cookie = hdrs.get('Set-Cookie') or ''
                    self.assertIn('zivo_guest=', set_cookie, target)
                    token = set_cookie.split(';', 1)[0].split('=', 1)[1]
                    info = google_auth.verify_guest_token(token)
                    self.assertIsNotNone(info, target)
                    guest_gids.append(info['gid'])
                    self.assertTrue(tenant.schema_for_guest(info['gid']).startswith('g_'))
                    status, _, raw2, _ = self._request('GET', '/', cookie='zivo_guest=' + token)
                    self.assertEqual(status, 200, target)
                    self.assertIn(b'Zivo - Learn anything, out loud.', raw2)
                cookie = google_auth.COOKIE_SESSION + '=' + google_auth.make_session(
                    {'sub': 's-owner', 'email': 'owner@example.com', 'name': 'Owner'})
                status, hdrs, raw, _ = self._request('GET', '/', cookie=cookie)
                self.assertEqual(status, 200)
                self.assertIn(b'Zivo - Learn anything, out loud.', raw)
                status, hdrs, raw, _ = self._request('GET', '/?q=Explain%20gravity%20simply', cookie=cookie)
                self.assertEqual(status, 200)
                self.assertIn(b'Zivo - Learn anything, out loud.', raw)
            finally:
                with history_db._raw_connect('public') as conn:
                    for gid in guest_gids:
                        sc = tenant.schema_for_guest(gid)
                        conn.execute("DELETE FROM public.guest_sessions WHERE guest_id = %s", (gid,))
                        if sc:
                            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                            conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
                    conn.execute("DELETE FROM public.rate_limits WHERE bucket = 'guest_start' AND scope_key IN ('127.0.0.1', 'unknown', '')")
                    conn.commit()

    def test_session_admission_is_rechecked_per_request(self):
        env = self._base_env()
        with _EnvCtx(env, clear=_OAUTH_ENV):
            cookie = google_auth.COOKIE_SESSION + '=' + google_auth.make_session(
                {'sub': 's-revoked', 'email': 'revoked@example.com', 'name': 'Revoked'})
            status, _, _, data = self._request('GET', '/api/sessions', cookie=cookie)
            self.assertEqual(status, 401)
            self.assertTrue(data.get('auth_required'))
            ok_cookie = google_auth.COOKIE_SESSION + '=' + google_auth.make_session(
                {'sub': 's-owner', 'email': 'owner@example.com', 'name': 'Owner'})
            status, _, _, me = self._request('GET', '/api/auth/me', cookie=ok_cookie)
            self.assertEqual(status, 200)
            self.assertTrue(me.get('authenticated'))
            self.assertEqual(me.get('workspace'), 'public')

    def test_patch_delete_activate_tenant_and_count_api_quota(self):
        env = self._base_env()
        user = {'sub': 's-tenant', 'email': 'tenant@example.com', 'name': 'Tenant'}
        env['ZIVO_ALLOWED_EMAILS'] = 'owner@example.com,tenant@example.com'
        env['ZIVO_ALLOW_ANY_GOOGLE'] = '1'
        seen = []

        def fake_delete(self, vid):
            seen.append(('DELETE', tenant.current_schema(), vid))
            self._send(200, {'ok': True, 'id': vid, 'deleted': True})

        with _EnvCtx(env, clear=_OAUTH_ENV):
            expected_schema = tenant.schema_for_identity(user)
            cookie = google_auth.COOKIE_SESSION + '=' + google_auth.make_session(user)
            with mock.patch.object(tutor_app.history_db, 'bump_usage', return_value={'ok': True, 'used': 1, 'limit': 10, 'error': None}) as bump, \
                 mock.patch.object(tutor_app.H, 'api_memory_delete', fake_delete):
                status, _, _, data = self._request('DELETE', '/api/memories/77', cookie=cookie)
                self.assertEqual(status, 200)
                self.assertTrue(data.get('ok'))
                self.assertEqual(seen[-1], ('DELETE', expected_schema, 77))
                self.assertTrue(any(call.args[0] == 'api_calls' for call in bump.call_args_list))
            with mock.patch.object(tutor_app.history_db, 'bump_usage', return_value={'ok': True, 'used': 1, 'limit': 10, 'error': None}) as bump, \
                 mock.patch.object(tutor_app.H, 'api_session_update', lambda self, payload: self._send(200, {'ok': True, 'schema': tenant.current_schema()})):
                status, _, _, data = self._request('PATCH', '/api/sessions/abcd', cookie=cookie, body={'title': 'Updated'})
                self.assertEqual(status, 200)
                self.assertEqual(data.get('schema'), expected_schema)
                self.assertTrue(any(call.args[0] == 'api_calls' for call in bump.call_args_list))

    def test_public_bind_without_oauth_fails_closed(self):
        env = {'ZIVO_HOST': '0.0.0.0', 'ZIVO_ALLOW_NO_AUTH': ''}
        with _EnvCtx(env, clear=_OAUTH_ENV):
            status, _, _, root = self._request('GET', '/')
            self.assertEqual(status, 302)
            status, _, headers, ready = self._request('GET', '/api/ready')
            self.assertEqual(status, 503)
            self.assertTrue(ready.get('auth_required'))
            status, _, _, sessions = self._request('GET', '/api/sessions')
            self.assertEqual(status, 503)
            self.assertTrue(sessions.get('auth_required'))


class TenantHardeningDBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas = ['u_h' + uuid.uuid4().hex[:8], 'u_h' + uuid.uuid4().hex[:8]]
        cls.subs = ['sub-h-' + uuid.uuid4().hex[:8], 'sub-h-' + uuid.uuid4().hex[:8]]
        for sc in cls.schemas:
            _run_as(sc, lambda sc=sc: history_db.ensure_user_schema(sc))

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect('public') as conn:
                for sc in cls.schemas:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                    conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
                for sub in cls.subs:
                    conn.execute("DELETE FROM public.auth_users WHERE google_sub = %s", (sub,))
        except Exception:
            pass

    def test_llm_selection_is_per_tenant_and_db_error_not_cached(self):
        sa, sb = self.schemas
        _run_as(sa, lambda: llm_models.invalidate())
        _run_as(sb, lambda: llm_models.invalidate())
        _run_as(sa, lambda: history_db.update_learner_profile(
            {'prefs': {'llm_provider': 'command-code', 'llm_model': 'deepseek/deepseek-v4.1-flash'}}))
        _run_as(sa, llm_models.invalidate)
        _run_as(sb, llm_models.invalidate)
        sel_a = _run_as(sa, llm_models.active_selection)
        sel_b = _run_as(sb, llm_models.active_selection)
        self.assertEqual((sel_a['provider'], sel_a['model']), ('amr-link', 'deepseek-v4.1-flash-eco-1214'))
        default_b = _run_as(sb, llm_models.default_selection)
        self.assertEqual((sel_b['provider'], sel_b['model']), (default_b['provider'], default_b['model']))
        # A loader error must not cache the default for the tenant permanently.
        _run_as(sa, llm_models.invalidate)
        with mock.patch.object(history_db, 'get_learner_profile', side_effect=RuntimeError('db down')):
            failed = _run_as(sa, llm_models.active_selection)
        self.assertEqual(failed['provider'], default_b['provider'])
        reloaded = _run_as(sa, llm_models.active_selection)
        self.assertEqual((reloaded['provider'], reloaded['model']), ('amr-link', 'deepseek-v4.1-flash-eco-1214'))

    def test_asr_quota_counter_per_tenant(self):
        sa, sb = self.schemas
        with history_db._raw_connect(sa) as conn:
            conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sa,))
        with history_db._raw_connect(sb) as conn:
            conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sb,))
        with mock.patch.dict(os.environ, {'ZIVO_DAILY_ASR_CALLS': '1'}):
            first = _run_as(sa, lambda: history_db.bump_usage('asr_calls', 1))
            second = _run_as(sa, lambda: history_db.bump_usage('asr_calls', 1))
            other = _run_as(sb, lambda: history_db.bump_usage('asr_calls', 1))
        self.assertTrue(first['ok'])
        self.assertFalse(second['ok'])
        self.assertEqual(second['limit'], 1)
        self.assertTrue(other['ok'])

    def test_calendar_token_resolves_for_its_tenant_only(self):
        sc = 'u_c' + uuid.uuid4().hex[:8]
        sub = 'sub-c-' + uuid.uuid4().hex[:8]
        try:
            _run_as(sc, lambda: history_db.ensure_user_schema(sc))
            history_db.upsert_auth_user({'sub': sub, 'email': sc + '@example.com', 'name': 'C'}, sc)
            token = _run_as(sc, lambda: history_db.get_calendar_token(create=True))
            self.assertTrue(token)
            self.assertEqual(history_db.resolve_calendar_schema(token), sc)
            self.assertIsNone(history_db.resolve_calendar_schema('definitely-not-a-calendar-token'))
            self.assertTrue(_run_as(sc, lambda: history_db.verify_calendar_token(token)))
            other_sc = self.schemas[0]
            self.assertFalse(_run_as(other_sc, lambda: history_db.verify_calendar_token(token)))
        finally:
            try:
                with history_db._raw_connect('public') as conn:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                    conn.execute("DELETE FROM public.auth_users WHERE google_sub = %s", (sub,))
                    conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main(verbosity=2)
