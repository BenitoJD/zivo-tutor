#!/usr/bin/env python3
"""Guest preview access tests: isolated trial workspaces and sign-in gate contract."""
import http.client
import json
import os
import secrets
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import google_auth
import eta_test_support
import history_db
import tenant
import tutor_app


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


_ENV = (
    'GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET', 'GOOGLE_OAUTH_REDIRECT_URI',
    'ZIVO_SESSION_SECRET', 'ZIVO_ALLOWED_EMAILS', 'ZIVO_ALLOWED_EMAIL_DOMAINS',
    'ZIVO_AUTH_OWNER_FILE', 'ZIVO_ALLOW_ANY_GOOGLE', 'ZIVO_HOST', 'ZIVO_ALLOW_NO_AUTH',
    'ZIVO_OWNER_EMAILS', 'ZIVO_GUEST_ACCESS', 'ZIVO_GUEST_MINUTES', 'ZIVO_GUEST_COOKIE_DAYS',
    'ZIVO_GUEST_STARTS_PER_DAY', 'ZIVO_GUEST_API_CALLS', 'ZIVO_GUEST_CHAT_TURNS',
    'ZIVO_GUEST_TTS_CHARS', 'ZIVO_GUEST_DIAGRAM_JOBS', 'ZIVO_GUEST_ASR_CALLS',
    'ZIVO_GUEST_MCQ_CALLS',
)


class _FakeHandler:
    def __init__(self):
        self.sent = []
        self._guest_ctx = None

    def _send(self, code, body, extra_headers=None):
        self.sent.append((code, body, extra_headers or {}))

    def _guest_error_payload(self):
        return {'guest': {'active': False, 'reason': 'time'}}


class GuestAccessUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = None
        self.base = {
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

    def test_guest_token_signing_and_schema_mapping(self):
        with _EnvCtx(self.base, clear=_ENV):
            gid = secrets.token_urlsafe(24)
            now = int(time.time())
            token = google_auth.make_guest_token(gid, issued_at=now - 5, ttl=3600)
            info = google_auth.verify_guest_token(token)
            self.assertEqual(info['gid'], gid)
            self.assertEqual(info['iat'], now - 5)
            self.assertIsNone(google_auth.verify_guest_token(token + 'x'))
            exp_token = google_auth.make_guest_token(gid, issued_at=now - 120, ttl=60)
            self.assertIsNone(google_auth.verify_guest_token(exp_token))
            session_like = google_auth.make_session({'sub': 's1', 'email': 'owner@example.com'})
            self.assertIsNone(google_auth.verify_guest_token(session_like))
            with self.assertRaises(google_auth.GoogleAuthError):
                google_auth.make_guest_token('short')
        self.assertTrue(tenant.schema_for_guest(gid).startswith('g_'))
        self.assertEqual(len(tenant.schema_for_guest(gid)), 18)
        self.assertEqual(tenant.schema_for_guest(gid), tenant.schema_for_guest(gid))
        self.assertNotEqual(tenant.schema_for_guest(gid), 'public')
        self.assertNotEqual(tenant.schema_for_guest(gid), tenant.schema_for_guest(gid + 'x'))
        self.assertIsNone(tenant.schema_for_guest('bad'))
        self.assertIsNone(tenant.schema_for_guest(''))

    def test_guest_usage_limits_are_tighter_and_configurable(self):
        with mock.patch.dict(os.environ, {'ZIVO_GUEST_CHAT_TURNS': '3', 'ZIVO_GUEST_API_CALLS': '9'}, clear=False):
            self.assertEqual(history_db.guest_usage_limit('chat_turns'), 3)
            self.assertEqual(history_db.guest_usage_limit('api_calls'), 9)
            tokens = tenant.activate('g_0123456789abcdef', {'guest': True, 'guest_id': 'test'})
            try:
                self.assertEqual(history_db._usage_limit('chat_turns'), 3)
                self.assertEqual(history_db._usage_limit('api_calls'), 9)
                self.assertTrue(history_db._guest_context_active())
            finally:
                tenant.reset(tokens)
            self.assertFalse(history_db._guest_context_active())
            self.assertEqual(history_db._usage_limit('chat_turns'), 150)

    def test_quota_gate_returns_guest_signin_401_not_429(self):
        h = _FakeHandler()
        res = {'ok': False, 'kind': 'chat_turns', 'used': 7, 'limit': 6, 'percent': 100,
               'guest_limit': True, 'error': 'Guest preview limit reached. Sign in with Google.'}
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'bump_usage', return_value=res):
            self.assertFalse(tutor_app._quota_gate_for(h, 'chat_turns', 1))
        self.assertEqual(h.sent[-1][0], 401)
        body = h.sent[-1][1]
        self.assertTrue(body.get('auth_required'))
        self.assertTrue(body.get('guest_limit'))
        self.assertEqual(body.get('error_code'), 'guest_limit')
        self.assertIn('guest', body)

        h2 = _FakeHandler()
        h2._guest_ctx = {'guest': True, 'trial_ends_at': int(time.time()) - 5, 'blocked': False,
                         'trial_seconds': 1200}
        with mock.patch.object(tutor_app.google_auth, 'enabled', return_value=True), \
             mock.patch.object(tutor_app.history_db, 'bump_usage') as bump:
            self.assertFalse(tutor_app._quota_gate_for(h2, 'chat_turns', 1))
            bump.assert_not_called()
        self.assertEqual(h2.sent[-1][0], 401)
        self.assertTrue(h2.sent[-1][1].get('guest_limit'))
        self.assertIn('guest preview has ended', h2.sent[-1][1].get('error', '').lower())


class GuestAccessHttpTests(unittest.TestCase):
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
        cls.eta_stop, cls.eta_thread = eta_test_support.start_io_worker(clear_pending=True)
        cls.guest_gids = set()

    @classmethod
    def tearDownClass(cls):
        eta_test_support.stop_io_worker(cls.eta_stop, cls.eta_thread)
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        try:
            with history_db._raw_connect('public') as conn:
                for gid in cls.guest_gids:
                    sc = tenant.schema_for_guest(gid)
                    conn.execute("DELETE FROM public.guest_sessions WHERE guest_id = %s", (gid,))
                    if sc:
                        conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                        conn.execute("DELETE FROM public.auth_usage WHERE user_schema = %s", (sc,))
                conn.execute("DELETE FROM public.rate_limits WHERE bucket = 'guest_start'")
                conn.commit()
        except Exception:
            pass

    def _base_env(self, **extra):
        env = {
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
        env.update(extra)
        return env

    def _request(self, method, path, cookie=None, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
        hdrs = {'Connection': 'close'}
        if cookie:
            hdrs['Cookie'] = cookie
        if headers:
            hdrs.update(headers)
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            hdrs['Content-Type'] = 'application/json'
            hdrs['Content-Length'] = str(len(payload))
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
        out_headers = {}
        for k, v in resp.getheaders():
            if k.lower() == 'set-cookie':
                out_headers['Set-Cookie'] = (out_headers.get('Set-Cookie', '') + '\n' + v) if out_headers.get('Set-Cookie') else v
            else:
                out_headers[k] = v
        conn.close()
        try:
            data = json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            data = {}
        return status, out_headers, raw, data

    def _guest_cookie_from(self, hdrs):
        raw = hdrs.get('Set-Cookie') or hdrs.get('set-cookie') or ''
        for part in raw.split('\n'):
            part = part.strip()
            if part.startswith('zivo_guest='):
                token = part.split(';', 1)[0].split('=', 1)[1]
                info = google_auth.verify_guest_token(token)
                if info:
                    self.guest_gids.add(info['gid'])
                return 'zivo_guest=' + token, (info or {}).get('gid')
        return '', None

    def _start_guest(self, target='/?q=Explain%20gravity%20simply'):
        status, hdrs, raw, _ = self._request('GET', target)
        self.assertEqual(status, 200, raw[:200])
        self.assertIn(b'guestLimitOverlay', raw)
        cookie, gid = self._guest_cookie_from(hdrs)
        self.assertTrue(cookie, target)
        self.assertTrue(gid)
        return cookie, gid

    def _chat_request(self, cookie, body):
        status, hdrs, raw, data = self._request('POST', '/api/chat/async', cookie=cookie, body=body)
        if status == 202 and data.get('job_id'):
            job = eta_test_support.wait_job(data['job_id'], schema_name=None)
            if job.status.value != 'succeeded':
                return 502, hdrs, raw, {'ok': False, 'error': str(job.error or 'chat failed')}
            response = (job.result or {}).get('response') or {}
            return 200, hdrs, json.dumps(response).encode('utf-8'), response
        return status, hdrs, raw, data

    def test_app_intent_starts_guest_preview_and_login_offers_guest_link(self):
        env = self._base_env()
        with _EnvCtx(env, clear=_ENV):
            status, hdrs, _, _ = self._request('GET', '/')
            self.assertEqual(status, 302)
            self.assertEqual(hdrs.get('Location'), '/site/')
            status, _, raw, _ = self._request('GET', '/features/reading_comfort.js')
            self.assertEqual(status, 200)
            self.assertIn(b'zrc-card', raw)
            status, _, raw, _ = self._request('GET', '/login')
            self.assertEqual(status, 200)
            self.assertIn(b'Continue without signing in', raw)
            self.assertIn(b'/auth/guest', raw)
            cookie, gid = self._start_guest('/?q=Explain%20gravity%20simply')
            status, hdrs, _, _ = self._request('GET', '/', cookie=cookie)
            self.assertEqual(status, 200)
            status, _, _, me = self._request('GET', '/api/auth/me', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertFalse(me.get('authenticated'))
            self.assertTrue(me.get('auth_enabled'))
            self.assertTrue(me.get('guest_access'))
            guest = me.get('guest') or {}
            self.assertTrue(guest.get('active'))
            self.assertEqual(guest.get('chat_turns', {}).get('limit'), 6)
            self.assertEqual(guest.get('trial_minutes'), 20)
            self.assertTrue(guest.get('trial_ends_at'))
            status, _, _, anon_me = self._request('GET', '/api/auth/me')
            self.assertEqual(status, 200)
            self.assertIsNone(anon_me.get('guest'))
            self.assertEqual(tenant.schema_for_guest(gid).startswith('g_'), True)
            # /auth/guest creates a different isolated preview and honours safe next.
            status, hdrs, _, _ = self._request('GET', '/auth/guest?next=%2Fsettings')
            self.assertEqual(status, 302)
            self.assertEqual(hdrs.get('Location'), '/settings')
            c2, g2 = self._guest_cookie_from(hdrs)
            self.assertTrue(c2 and g2)
            self.assertNotEqual(g2, gid)
            status, hdrs, _, _ = self._request('GET', '/auth/guest?next=https://evil.example/x')
            self.assertEqual(status, 302)
            self.assertEqual(hdrs.get('Location'), '/')
            self._guest_cookie_from(hdrs)

    def test_guest_disabled_preserves_login_gate(self):
        env = self._base_env(ZIVO_GUEST_ACCESS='0')
        with _EnvCtx(env, clear=_ENV):
            status, hdrs, _, _ = self._request('GET', '/?q=Explain%20gravity')
            self.assertEqual(status, 302)
            self.assertTrue((hdrs.get('Location') or '').startswith('/login?next='))
            status, hdrs, _, _ = self._request('GET', '/auth/guest?next=%2Fsettings')
            self.assertEqual(status, 302)
            self.assertEqual(hdrs.get('Location'), '/login?next=/settings')

    def test_guest_workspace_isolation_limits_and_blocked_features(self):
        env = self._base_env(ZIVO_GUEST_CHAT_TURNS='4')
        with _EnvCtx(env, clear=_ENV):
            cookie, gid = self._start_guest('/?guest=1')
            expected_schema = tenant.schema_for_guest(gid)
            with mock.patch.object(tutor_app.history_db, 'list_sessions',
                                   side_effect=lambda: [{'schema': tenant.current_schema()}]):
                status, _, _, sessions = self._request('GET', '/api/sessions', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertEqual(sessions.get('sessions', [{}])[0].get('schema'), expected_schema)
            self.assertNotEqual(sessions['sessions'][0]['schema'], 'public')
            status, _, _, usage = self._request('GET', '/api/account/usage', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertFalse(usage.get('authenticated'))
            self.assertEqual(usage.get('workspace'), 'guest')
            self.assertEqual(usage.get('metrics', {}).get('chat_turns', {}).get('limit'), 4)
            self.assertTrue(usage.get('guest', {}).get('active'))
            with history_db._raw_connect('public') as conn:
                row = conn.execute("SELECT user_schema FROM public.guest_sessions WHERE guest_id = %s", (gid,)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row['user_schema'], expected_schema)
            for path, method, body in (
                ('/api/data/summary', 'GET', None), ('/api/tokens', 'GET', None),
                ('/api/upload?filename=x.txt', 'POST', {}),
                ('/api/documents/from_url', 'POST', {'url': 'https://example.com'}),
            ):
                status, _, _, data = self._request(method, path, cookie=cookie, body=body)
                self.assertEqual(status, 401, path)
                self.assertTrue(data.get('guest_limit'), path)
                self.assertTrue(data.get('auth_required'), path)
            status, _, _, data = self._request('GET', '/api/sessions')
            self.assertEqual(status, 401)
            self.assertTrue(data.get('auth_required'))
            self.assertFalse(data.get('guest_limit'))

    def test_expired_guest_time_loads_shell_but_blocks_api_with_signin_contract(self):
        now = int(time.time())
        gid = secrets.token_urlsafe(24)
        self.guest_gids.add(gid)
        with _EnvCtx(self._base_env(), clear=_ENV):
            token = google_auth.make_guest_token(gid, issued_at=now - 20 * 60 - 30, ttl=3600)
            cookie = 'zivo_guest=' + token
            status, _, raw, _ = self._request('GET', '/', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertIn(b'Zivo - Learn anything, out loud.', raw)
            status, _, _, data = self._request('GET', '/api/sessions', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertEqual(data.get('sessions'), [])
            status, _, _, me = self._request('GET', '/api/auth/me', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertFalse(me.get('guest', {}).get('active'))
            self.assertEqual(me.get('guest', {}).get('reason'), 'time')
            status, _, _, chat = self._chat_request(cookie, {'text': 'hello'})
            self.assertEqual(status, 401)
            self.assertTrue(chat.get('guest_limit'))
            self.assertIn('guest preview has ended', chat.get('error', '').lower())

    def test_guest_can_chat_for_trial_turns_then_signin_is_required(self):
        env = self._base_env(ZIVO_GUEST_CHAT_TURNS='2')
        turn = {'text': 'Gravity pulls things toward each other.', 'seconds': 0.2,
                'first_sec': 0.1, 'usage': {}, 'cache': None}
        with _EnvCtx(env, clear=_ENV):
            cookie, gid = self._start_guest('/?guest=1')
            with mock.patch.object(tutor_app, 'run_tutor_turn', return_value=turn) as run, \
                 mock.patch.object(tutor_app, 'start_diagram_job', return_value=None):
                for i in range(2):
                    status, _, _, data = self._chat_request(
                        cookie, {'text': 'Explain gravity ' + str(i), 'speak': False, 'session_id': 'guest-chat-1'})
                    self.assertEqual(status, 200, data)
                    self.assertTrue(data.get('ok'))
                    self.assertIn('Gravity pulls things toward each other.', data.get('reply', ''))
                    status, _, _, me = self._request('GET', '/api/auth/me', cookie=cookie)
                    ginfo = me.get('guest') or {}
                    used = i + 1
                    remaining = 2 - used
                    self.assertEqual(ginfo.get('chat_turns', {}).get('used'), used)
                    self.assertEqual(ginfo.get('chat_turns', {}).get('remaining'), remaining)
                    if remaining > 0:
                        self.assertTrue(ginfo.get('active'), me)
                        self.assertEqual(ginfo.get('reason'), '')
                    else:
                        self.assertFalse(ginfo.get('active'), me)
                        self.assertEqual(ginfo.get('reason'), 'messages')
                self.assertEqual(run.call_count, 2)
                status, _, _, data = self._chat_request(
                    cookie, {'text': 'One more question', 'speak': False, 'session_id': 'guest-chat-1'})
                self.assertEqual(status, 401)
                self.assertTrue(data.get('guest_limit'))
                self.assertTrue(data.get('auth_required'))
                self.assertEqual(data.get('error_code'), 'guest_limit')
                self.assertIn('guest preview', data.get('error', '').lower())
                self.assertEqual(data.get('guest', {}).get('reason'), 'messages')
                self.assertFalse(data.get('guest', {}).get('active'))
                self.assertEqual(run.call_count, 2)
            status, _, _, me = self._request('GET', '/api/auth/me', cookie=cookie)
            self.assertFalse(me.get('guest', {}).get('active'))
            self.assertEqual(me.get('guest', {}).get('reason'), 'messages')

    def test_guest_start_rate_limit_blocks_runaway_new_previews(self):
        env = self._base_env(ZIVO_GUEST_STARTS_PER_DAY='1')
        ip = '203.0.113.77'
        with _EnvCtx(env, clear=_ENV):
            status, hdrs, _, _ = self._request('GET', '/auth/guest', headers={'X-Forwarded-For': ip})
            self.assertEqual(status, 302)
            c1, g1 = self._guest_cookie_from(hdrs)
            self.assertTrue(c1)
            status, _, _, me1 = self._request('GET', '/api/auth/me', cookie=c1)
            self.assertTrue(me1.get('guest', {}).get('active'))
            status, hdrs, _, _ = self._request('GET', '/auth/guest', headers={'X-Forwarded-For': ip})
            self.assertEqual(status, 302)
            c2, g2 = self._guest_cookie_from(hdrs)
            self.assertTrue(c2 and g2)
            self.assertNotEqual(g2, g1)
            status, _, _, me2 = self._request('GET', '/api/auth/me', cookie=c2)
            self.assertEqual(status, 200)
            self.assertFalse(me2.get('guest', {}).get('active'))
            self.assertEqual(me2.get('guest', {}).get('reason'), 'time')
            status, _, _, sess = self._request('GET', '/api/sessions', cookie=c2)
            self.assertEqual(status, 200)
            status, _, _, chat = self._chat_request(c2, {'text': 'hello'})
            self.assertEqual(status, 401)
            self.assertTrue(chat.get('guest_limit'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
