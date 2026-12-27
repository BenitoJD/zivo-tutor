#!/usr/bin/env python3
"""Tests for Workstream G API tokens, bearer scope map, webhook queue and MCP auth."""
import hashlib
import io
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_g'

import api_tokens
import event_hub
import feature_integrations
import google_auth
import history_db
import tenant
import webhook_queue
import zivo_mcp

SCHEMA_A = 'u_0000000000000001'
SCHEMA_B = 'u_0000000000000002'
CLEAN_TABLES = (
    'webhook_deliveries', 'webhook_endpoints', 'api_tokens', 'lms_events', 'lms_feeds',
    'busy_blocks', 'event_marks', 'exam_sessions',
)


class FakeHandler:
    def __init__(self, path='/', auth_via='cookie'):
        self.path = path
        self._auth_via = auth_via
        self.headers = {}
        self.sent = None

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body, extra_headers or {})

    def _current_user(self):
        return {'sub': 'sub-a', 'email': 'a@example.com'}

    def _quota_gate(self, kind, amount=1):
        return True


def _auth_env(extra=None):
    env = {
        'GOOGLE_OAUTH_CLIENT_ID': '', 'GOOGLE_OAUTH_CLIENT_SECRET': '',
        'ZIVO_SESSION_SECRET': '', 'ZIVO_ALLOWED_EMAILS': '',
        'ZIVO_ALLOWED_EMAIL_DOMAINS': '', 'ZIVO_ALLOW_ANY_GOOGLE': '',
        'ZIVO_AUTH_OWNER_FILE': '', 'ZIVO_TOKEN': '',
    }
    if extra:
        env.update(extra)
    return mock.patch.dict(os.environ, env, clear=False)


class TokenUnitTests(unittest.TestCase):
    def test_generate_and_parse_roundtrip(self):
        for schema, tag in [('public', 'p'), ('u_0123456789abcdef', 'u_0123456789abcdef'),
                            ('u_custom_schema', 'u_custom_schema')]:
            gen = api_tokens.generate_token(schema)
            self.assertEqual(set(gen.keys()), {'token', 'prefix', 'hash', 'tag'})
            self.assertEqual(gen['tag'], tag)
            self.assertRegex(gen['token'], r'^zvp_' + tag + r'_[A-Za-z0-9]{10}_[A-Za-z0-9-]{20,}$')
            self.assertEqual(len(gen['prefix']), 10)
            self.assertEqual(gen['hash'], hashlib.sha256(gen['token'].encode('utf-8')).hexdigest())
            parsed = api_tokens.parse_token(gen['token'])
            self.assertEqual(parsed, {
                'schema': schema, 'prefix': gen['prefix'], 'token_hash': gen['hash'],
            })
        for bad_schema in ('', 'BadCase', '../public', 'x' * 64, None, 123):
            with self.assertRaises(ValueError):
                api_tokens.generate_token(bad_schema)

    def test_parse_token_rejects_malformed_and_detects_tamper(self):
        gen = api_tokens.generate_token('public')
        bad_tokens = [
            '', None, 123, 'not-a-token',
            'zvp_p_short_' + 'a' * 43, 'zvp_public_' + gen['prefix'] + '_' + 'a' * 43,
            'zvp_p_' + gen['prefix'] + '_short', 'zvp_p_' + gen['prefix'] + '_' + 'a' * 43 + '!',
            'zvp_bad!_abc_abcdefghijk', 'Bearer ' + gen['token'], gen['token'] + ' ',
        ]
        for bad in bad_tokens:
            with self.assertRaises(ValueError, msg=repr(bad)):
                api_tokens.parse_token(bad)
        tampered = gen['token'][:-1] + ('A' if gen['token'][-1] != 'A' else 'B')
        parsed = api_tokens.parse_token(tampered)
        self.assertNotEqual(parsed['token_hash'], gen['hash'])
        self.assertEqual(parsed['prefix'], gen['prefix'])

    def test_clean_helpers(self):
        self.assertEqual(api_tokens.clean_scopes(None), list(api_tokens.ALLOWED_SCOPES))
        self.assertEqual(api_tokens.clean_scopes(['read', 'read', 'chat']), ['read', 'chat'])
        for bad in ([], ['root'], ['read', 1], 'read', {'read': 1}):
            with self.assertRaises(ValueError):
                api_tokens.clean_scopes(bad)
        self.assertEqual(api_tokens.clean_expiry_days(None), 90)
        self.assertEqual(api_tokens.clean_expiry_days('30'), 30)
        for bad in (0, 366, -1, 'abc', True, 1.5):
            with self.assertRaises(ValueError):
                api_tokens.clean_expiry_days(bad)
        self.assertEqual(api_tokens.clean_name('  My  token '), 'My token')
        for bad in ('', '   ', 'x' * 81, None):
            with self.assertRaises(ValueError):
                api_tokens.clean_name(bad)

    def test_scope_allows_allow_and_default_deny(self):
        allow = [
            ('GET', '/api/sessions', ['read']),
            ('GET', '/api/sessions/abcd-1234', ['read']),
            ('POST', '/api/chat/async', ['chat']),
            ('POST', '/api/review/answer', ['review']),
            ('POST', '/api/review/grade', ['review']),
            ('PATCH', '/api/sessions/abcd', ['write']),
            ('DELETE', '/api/sessions/abcd', ['write']),
            ('POST', '/api/upload', ['write']),
            ('POST', '/api/hooks', ['automation']),
            ('POST', '/api/hooks/test/async', ['automation']),
            ('GET', '/api/hooks', ['read']),
            ('GET', '/api/hooks/4/deliveries', ['automation']),
            ('GET', '/api/hook_deliveries?status=pending', ['read']),
            ('POST', '/api/hook_deliveries/9/retry', ['automation']),
            ('POST', '/api/lms/feeds/3/refresh/async', ['automation']),
            ('POST', '/api/calendar/busy', ['write']),
            ('GET', '/api/calendar/busy', ['read']),
            ('POST', '/api/sql/run', ['read']),
            ('GET', '/api/sessions?limit=5', ['read']),
            ('GET', '/api/plan', ['read', 'chat']),
        ]
        for method, path, scopes in allow:
            self.assertTrue(api_tokens.scope_allows(method, path, scopes), (method, path, scopes))
        deny = [
            ('POST', '/api/chat/async', ['read']),
            ('GET', '/api/sessions', ['write']),
            ('POST', '/api/review/answer', ['read']),
            ('PATCH', '/api/sessions/abcd', ['read']),
            ('POST', '/api/upload', ['chat']),
            ('POST', '/api/hooks', ['read']),
            ('GET', '/api/hooks', ['write']),
            ('POST', '/api/hook_deliveries/9/retry', ['read']),
            ('POST', '/api/lms/feeds/3/refresh/async', ['read']),
            ('GET', '/api/tokens', ['read', 'write', 'automation']),
            ('POST', '/api/tokens', ['automation']),
            ('DELETE', '/api/tokens/1', ['automation']),
            ('GET', '/api/auth/me', ['read']),
            ('POST', '/api/auth/logout', ['automation']),
            ('GET', '/api/account/usage', ['read']),
            ('POST', '/api/data/backup', ['automation', 'write']),
            ('GET', '/api/data/export', ['read']),
            ('POST', '/api/data/restore/async', ['automation']),
            ('GET', '/api/google/status', ['read']),
            ('POST', '/api/classroom/sync', ['automation']),
            ('GET', '/api/unknown', ['read', 'automation']),
            ('POST', '/api/new/route', ['write']),
            ('POST', '/api/selection_action', ['chat']),
            ('POST', '/api/writing/analyze', ['chat']),
            ('POST', '/api/data/delete/async', ['automation', 'write']),
            ('GET', '/api/sessions/../api/tokens', ['read']),
            ('GET', '/api/sessions/%2e%2e', ['read']),
            ('GET', '/api//sessions', ['read']),
            ('PUT', '/api/sessions', ['write']),
            ('GET', '/', ['read']),
            ('GET', '/api/sessions', []),
            ('GET', '/api/sessions', ['root']),
            ('GET', '/api/sessions', 'read'),
            ('GET', '', ['read']),
        ]
        for method, path, scopes in deny:
            self.assertFalse(api_tokens.scope_allows(method, path, scopes), (method, path, scopes))


class _MockApi(BaseHTTPRequestHandler):
    SEEN = []

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == '/api/health':
            code, body = 200, {'ok': True}
        elif self.path == '/api/denied':
            code, body = 401, {'ok': False, 'error': 'Invalid or expired token'}
        elif self.path == '/api/scope':
            code, body = 403, {'ok': False, 'error': 'insufficient_scope', 'error_code': 'insufficient_scope',
                               'required_scope': 'write'}
        elif self.path == '/api/forbidden':
            code, body = 403, {'ok': False, 'error': 'Workspace access denied'}
        else:
            code, body = 404, {'ok': False, 'error': 'not found'}
        _MockApi.SEEN.append({'path': self.path, 'auth': self.headers.get('Authorization')})
        raw = json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class McpTokenClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), _MockApi)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _MockApi.SEEN.clear()
        self.token = api_tokens.generate_token('public')['token']
        self.base = 'http://127.0.0.1:%d' % self.port

    def test_bearer_header_sent_and_errors_mapped(self):
        with mock.patch.dict(os.environ, {'ZIVO_MCP_URL': self.base, 'ZIVO_TOKEN': self.token, 'ZIVO_URL': ''}, clear=False):
            res = zivo_mcp._api_request('GET', '/api/health')
            self.assertEqual(res, {'ok': True})
            self.assertEqual(_MockApi.SEEN[-1]['auth'], 'Bearer ' + self.token)
            with self.assertRaises(zivo_mcp.ZivoApiError) as ctx401:
                zivo_mcp._api_request('GET', '/api/denied')
            msg401 = str(ctx401.exception)
            self.assertEqual(ctx401.exception.status, 401)
            self.assertIn('Invalid or expired token', msg401)
            self.assertIn('ZIVO_TOKEN', msg401)
            with self.assertRaises(zivo_mcp.ZivoApiError) as ctx403:
                zivo_mcp._api_request('GET', '/api/scope')
            msg403 = str(ctx403.exception)
            self.assertEqual(ctx403.exception.status, 403)
            self.assertIn('insufficient_scope', msg403)
            self.assertIn('scope', msg403.lower())
            self.assertIn('write', msg403)
            with self.assertRaises(zivo_mcp.ZivoApiError) as ctx_forbid:
                zivo_mcp._api_request('GET', '/api/forbidden')
            self.assertEqual(ctx_forbid.exception.status, 403)
            self.assertIn('Workspace access denied', str(ctx_forbid.exception))

    def test_https_required_for_non_loopback_when_token_set(self):
        with mock.patch.dict(os.environ, {'ZIVO_TOKEN': self.token}, clear=False):
            for env, expected in [
                ({'ZIVO_MCP_URL': 'https://zivo.example'}, 'https://zivo.example'),
                ({'ZIVO_MCP_URL': 'http://127.0.0.1:8787'}, 'http://127.0.0.1:8787'),
                ({'ZIVO_MCP_URL': 'http://localhost:8787'}, 'http://localhost:8787'),
                ({'ZIVO_MCP_URL': 'http://[::1]:8787'}, 'http://[::1]:8787'),
            ]:
                with mock.patch.dict(os.environ, {**env, 'ZIVO_URL': ''}, clear=False):
                    self.assertEqual(zivo_mcp.zivo_base_url(), expected)
            with mock.patch.dict(os.environ, {'ZIVO_MCP_URL': 'http://zivo.example', 'ZIVO_URL': ''}, clear=False):
                with self.assertRaises(zivo_mcp.ZivoApiError) as ctx:
                    zivo_mcp.zivo_base_url()
                self.assertIn('https', str(ctx.exception).lower())
                self.assertIn('ZIVO_TOKEN', str(ctx.exception))
            with mock.patch.dict(os.environ, {'ZIVO_MCP_URL': 'http://zivo.example', 'ZIVO_URL': '',
                                              'ZIVO_TOKEN': 'bad token with spaces'}, clear=False):
                with self.assertRaises(zivo_mcp.ZivoApiError) as ctx_bad:
                    zivo_mcp.zivo_base_url()
                self.assertIn('invalid ZIVO_TOKEN', str(ctx_bad.exception))
        with mock.patch.dict(os.environ, {'ZIVO_TOKEN': '', 'ZIVO_MCP_URL': 'http://zivo.example'}, clear=False):
            self.assertEqual(zivo_mcp.zivo_base_url(), 'http://zivo.example')

    def test_guide_and_instructions_document_token_auth(self):
        self.assertIn('ZIVO_TOKEN', zivo_mcp.GUIDE_MARKDOWN)
        self.assertIn('Authorization: Bearer', zivo_mcp.GUIDE_MARKDOWN)
        self.assertIn('insufficient_scope', zivo_mcp.GUIDE_MARKDOWN)
        self.assertIn('ZIVO_TOKEN', zivo_mcp.INSTRUCTIONS)
        for text in (zivo_mcp.GUIDE_MARKDOWN, zivo_mcp.INSTRUCTIONS):
            self.assertFalse(any(ch in text for ch in ('\u2013', '\u2014')))


class GDatabaseTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        history_db.ensure_user_schema(SCHEMA_A)
        history_db.ensure_user_schema(SCHEMA_B)
        tenant.activate('public', None)
        history_db.init_db()
        history_db._ensure_auth_tables()
        history_db.upsert_auth_user(
            {'sub': 'sub-a', 'email': 'a@example.com', 'name': 'Alice A', 'picture': 'https://x/a.png'}, SCHEMA_A)
        history_db.upsert_auth_user(
            {'sub': 'sub-b', 'email': 'b@example.com', 'name': 'Bob B', 'picture': 'https://x/b.png'}, SCHEMA_B)
        tenant.reset(tenant.activate('public', None))

    def setUp(self):
        env = _auth_env()
        env.start()
        self.addCleanup(env.stop)
        for schema in ('public', SCHEMA_A, SCHEMA_B):
            with history_db._raw_connect(schema) as conn:
                conn.execute('TRUNCATE TABLE ' + ', '.join(CLEAN_TABLES) + ' RESTART IDENTITY CASCADE')
        tenant.reset(tenant.activate('public', None))
        self.addCleanup(lambda: tenant.reset(tenant.activate('public', None)))

    def use(self, schema):
        tenant.activate(schema, None)


class TokenDatabaseTests(GDatabaseTestCase):
    def test_create_list_revoke_hash_at_rest_and_isolation(self):
        self.use(SCHEMA_A)
        created = api_tokens.create_token(SCHEMA_A, 'Laptop', ['read', 'chat'], 30)
        raw = created['token']
        meta = created['token_meta']
        self.assertTrue(raw.startswith('zvp_' + SCHEMA_A + '_'))
        self.assertNotIn('token', meta)
        self.assertNotIn('token_hash', meta)
        self.assertEqual(meta['name'], 'Laptop')
        self.assertEqual(meta['scopes'], ['read', 'chat'])
        self.assertEqual(meta['prefix'], api_tokens.parse_token(raw)['prefix'])
        self.assertIsNone(meta['last_used_at'])
        self.assertIsNone(meta['revoked_at'])
        self.assertIsNotNone(meta['expires_at'])
        with history_db._raw_connect(SCHEMA_A) as conn:
            row = conn.execute('SELECT prefix, token_hash, name, scopes FROM api_tokens WHERE id = %s', (meta['id'],)).fetchone()
        self.assertEqual(row['token_hash'], hashlib.sha256(raw.encode('utf-8')).hexdigest())
        self.assertNotEqual(row['token_hash'], raw)
        self.assertNotIn(raw, json.dumps(row, default=str))
        listed = api_tokens.list_tokens()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['id'], meta['id'])
        self.assertNotIn('token_hash', listed[0])
        self.assertNotIn('token', listed[0])
        # Other tenant sees nothing.
        self.use(SCHEMA_B)
        self.assertEqual(api_tokens.list_tokens(), [])
        self.assertIsNone(api_tokens.revoke_token(meta['id']))
        # Revoke in owning tenant.
        self.use(SCHEMA_A)
        revoked = api_tokens.revoke_token(meta['id'])
        self.assertIsNotNone(revoked['revoked_at'])
        self.assertEqual(len(api_tokens.list_tokens()), 1)
        self.assertIsNone(api_tokens.revoke_token(999999))

    def test_validation_defaults_and_active_cap(self):
        self.use(SCHEMA_A)
        for args in [('', ['read'], 30), ('x' * 81, ['read'], 30), ('ok', ['root'], 30),
                     ('ok', [], 30), ('ok', 'read', 30), ('ok', ['read'], 0),
                     ('ok', ['read'], 366), ('ok', ['read'], True), ('ok', ['read'], 'abc')]:
            with self.assertRaises(ValueError, msg=repr(args)):
                api_tokens.create_token(SCHEMA_A, *args)
        default = api_tokens.create_token(SCHEMA_A, 'Defaults', None, None)['token_meta']
        self.assertEqual(default['scopes'], list(api_tokens.ALLOWED_SCOPES))
        with history_db._raw_connect(SCHEMA_A) as conn:
            delta = conn.execute(
                "SELECT extract(epoch FROM expires_at - created_at) AS d FROM api_tokens WHERE id = %s",
                (default['id'],),
            ).fetchone()['d']
        self.assertTrue(89 * 86400 <= float(delta) <= 91 * 86400)
        # 19 more active tokens reach the cap of 20.
        for i in range(19):
            api_tokens.create_token(SCHEMA_A, 't%d' % i, ['read'], 30)
        with self.assertRaises(api_tokens.TokenLimitError):
            api_tokens.create_token(SCHEMA_A, 'overflow', ['read'], 30)
        # Expiring one frees a slot; revoking also frees a slot.
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute("UPDATE api_tokens SET expires_at = now() - interval '1 hour' WHERE id = %s", (default['id'],))
        extra = api_tokens.create_token(SCHEMA_A, 'slot freed', ['read'], 30)['token_meta']
        with self.assertRaises(api_tokens.TokenLimitError):
            api_tokens.create_token(SCHEMA_A, 'overflow2', ['read'], 30)
        api_tokens.revoke_token(extra['id'])
        api_tokens.create_token(SCHEMA_A, 'after revoke', ['read'], 30)

    def test_verify_bearer_success_throttle_rejections_and_admit(self):
        self.use(SCHEMA_A)
        created = api_tokens.create_token(SCHEMA_A, 'MCP', ['read', 'review'], 90)
        raw = created['token']
        res = api_tokens.verify_bearer('Bearer ' + raw)
        self.assertIsNotNone(res)
        self.assertEqual(res['via'], 'bearer')
        self.assertEqual(res['schema'], SCHEMA_A)
        self.assertEqual(res['token_id'], created['token_meta']['id'])
        self.assertEqual(res['scopes'], ['read', 'review'])
        self.assertEqual(res['user'], {'sub': 'sub-a', 'email': 'a@example.com', 'name': 'Alice A',
                                       'picture': 'https://x/a.png'})
        self.assertIsNotNone(api_tokens.verify_bearer('bearer ' + raw))
        with history_db._raw_connect(SCHEMA_A) as conn:
            first_used = conn.execute('SELECT last_used_at FROM api_tokens WHERE id = %s',
                                      (res['token_id'],)).fetchone()['last_used_at']
        self.assertIsNotNone(first_used)
        # Throttle: a use 30 seconds later leaves last_used_at unchanged.
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute("UPDATE api_tokens SET last_used_at = now() - interval '30 seconds' WHERE id = %s",
                         (res['token_id'],))
        with history_db._raw_connect(SCHEMA_A) as conn:
            before = conn.execute('SELECT last_used_at FROM api_tokens WHERE id = %s',
                                  (res['token_id'],)).fetchone()['last_used_at']
        self.assertIsNotNone(api_tokens.verify_bearer('Bearer ' + raw))
        with history_db._raw_connect(SCHEMA_A) as conn:
            after = conn.execute('SELECT last_used_at FROM api_tokens WHERE id = %s',
                                 (res['token_id'],)).fetchone()['last_used_at']
        self.assertEqual(before, after)
        # A use older than 60 seconds updates last_used_at.
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute("UPDATE api_tokens SET last_used_at = now() - interval '90 seconds' WHERE id = %s",
                         (res['token_id'],))
        self.assertIsNotNone(api_tokens.verify_bearer('Bearer ' + raw))
        with history_db._raw_connect(SCHEMA_A) as conn:
            newer = conn.execute('SELECT last_used_at FROM api_tokens WHERE id = %s',
                                 (res['token_id'],)).fetchone()['last_used_at']
        self.assertGreater(newer, after)

        # Invalid headers and tokens never fall back to cookies or other schemes.
        for header in (None, '', 'Bearer', 'Basic abc', 'Bearer not-a-token', 'Token ' + raw,
                       'Bearer ' + raw[:-1] + ('A' if raw[-1] != 'A' else 'B')):
            self.assertIsNone(api_tokens.verify_bearer(header), repr(header))
        # Revoked rejects.
        api_tokens.revoke_token(res['token_id'])
        self.assertIsNone(api_tokens.verify_bearer('Bearer ' + raw))
        # Expired rejects.
        created2 = api_tokens.create_token(SCHEMA_A, 'Exp', ['read'], 1)
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute("UPDATE api_tokens SET expires_at = now() - interval '1 second' WHERE id = %s",
                         (created2['token_meta']['id'],))
        self.assertIsNone(api_tokens.verify_bearer('Bearer ' + created2['token']))
        # Wrong tenant path: the token resolves only by its tag, so a row copied
        # into another schema but missing from its own schema never validates.
        created3 = api_tokens.create_token(SCHEMA_A, 'Move', ['read'], 30)
        par = api_tokens.parse_token(created3['token'])
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute('DELETE FROM api_tokens WHERE id = %s', (created3['token_meta']['id'],))
        self.use(SCHEMA_B)
        with history_db._raw_connect(SCHEMA_B) as conn:
            conn.execute('INSERT INTO api_tokens (prefix, token_hash, name, scopes, expires_at) '
                         "VALUES (%s, %s, 'moved', ARRAY['read'], now() + interval '1 day')",
                         (par['prefix'], par['token_hash']))
        self.assertIsNone(api_tokens.verify_bearer('Bearer ' + created3['token']))
        # Admission is rechecked when Google auth is enabled.
        self.use(SCHEMA_A)
        created4 = api_tokens.create_token(SCHEMA_A, 'Admit', ['read'], 30)
        with mock.patch.object(google_auth, 'enabled', return_value=True), \
             mock.patch.object(google_auth, 'admit', return_value=False):
            self.assertIsNone(api_tokens.verify_bearer('Bearer ' + created4['token']))
        with mock.patch.object(google_auth, 'enabled', return_value=True), \
             mock.patch.object(google_auth, 'admit', return_value=True):
            self.assertIsNotNone(api_tokens.verify_bearer('Bearer ' + created4['token']))

    def test_verify_bearer_schema_state_checks_without_ddl(self):
        # Missing schema_state and missing tables: reject and create nothing.
        sc_missing = 'u_00000000000000b2'
        gen = api_tokens.generate_token(sc_missing)
        with history_db._raw_connect('public') as conn:
            conn.execute('DROP SCHEMA IF EXISTS ' + sc_missing + ' CASCADE')
        self.addCleanup(lambda: self._drop_schema(sc_missing))
        self.assertIsNone(api_tokens.verify_bearer('Bearer ' + gen['token']))
        with history_db._raw_connect('public') as conn:
            t = conn.execute("SELECT to_regclass(%s) AS t", (sc_missing + '.schema_state',)).fetchone()['t']
        self.assertIsNone(t)
        # Version 20 schema with an api_tokens row still rejects.
        sc_old = 'u_00000000000000a1'
        gen_old = api_tokens.generate_token(sc_old)
        with history_db._raw_connect('public') as conn:
            conn.execute('DROP SCHEMA IF EXISTS ' + sc_old + ' CASCADE')
            conn.execute('CREATE SCHEMA ' + sc_old)
        self.addCleanup(lambda: self._drop_schema(sc_old))
        with history_db._raw_connect(sc_old) as conn:
            conn.execute('CREATE TABLE schema_state (id INTEGER PRIMARY KEY, version INTEGER NOT NULL)')
            conn.execute('INSERT INTO schema_state (id, version) VALUES (1, 20)')
            conn.execute('CREATE TABLE api_tokens (id BIGSERIAL PRIMARY KEY, prefix TEXT UNIQUE, '
                         'token_hash TEXT UNIQUE, name TEXT, scopes TEXT[], expires_at TIMESTAMPTZ, '
                         "last_used_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT now())")
            conn.execute('INSERT INTO api_tokens (prefix, token_hash, scopes, expires_at) '
                         "VALUES (%s, %s, ARRAY['read'], now() + interval '1 day')",
                         (gen_old['prefix'], gen_old['hash']))
        self.assertIsNone(api_tokens.verify_bearer('Bearer ' + gen_old['token']))

    def _drop_schema(self, schema):
        try:
            with history_db._raw_connect('public') as conn:
                conn.execute('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE')
        except Exception:
            pass

    def test_local_public_token_works_without_google_auth(self):
        self.use('public')
        created = api_tokens.create_token('public', 'Local', ['read', 'automation'], 30)
        self.assertTrue(created['token'].startswith('zvp_p_'))
        res = api_tokens.verify_bearer('Bearer ' + created['token'])
        self.assertIsNotNone(res)
        self.assertEqual(res['schema'], 'public')
        self.assertEqual(res['via'], 'bearer')
        self.assertEqual(res['scopes'], ['read', 'automation'])

    def test_feature_token_routes_and_cookie_only(self):
        self.use(SCHEMA_A)
        h = FakeHandler('/api/tokens')
        feature_integrations.handle_get(h, '/api/tokens')
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]['tokens'], [])
        self.assertEqual(h.sent[1]['scopes'], list(api_tokens.ALLOWED_SCOPES))
        h2 = FakeHandler('/api/tokens')
        feature_integrations.handle_post_json(h2, '/api/tokens', {'name': 'Route token', 'scopes': ['read'], 'expires_days': 30})
        self.assertEqual(h2.sent[0], 200)
        self.assertTrue(h2.sent[1]['ok'])
        self.assertTrue(h2.sent[1]['token'].startswith('zvp_' + SCHEMA_A + '_'))
        self.assertIn('Cache-Control', h2.sent[2])
        tid = h2.sent[1]['token_meta']['id']
        h3 = FakeHandler('/api/tokens')
        feature_integrations.handle_post_json(h3, '/api/tokens', {'name': '', 'scopes': ['read']})
        self.assertEqual(h3.sent[0], 400)
        h4 = FakeHandler('/api/tokens')
        feature_integrations.handle_post_json(h4, '/api/tokens', {'name': 'Bad scope', 'scopes': ['root']})
        self.assertEqual(h4.sent[0], 400)
        # Cookie-only enforcement for bearer-marked handlers.
        for fn, path, data in [
            (feature_integrations.handle_get, '/api/tokens', None),
            (feature_integrations.handle_post_json, '/api/tokens', {'name': 'x', 'scopes': ['read']}),
            (feature_integrations.handle_delete, '/api/tokens/%d' % tid, None),
        ]:
            hb = FakeHandler(path, auth_via='bearer')
            if data is None:
                fn(hb, path)
            else:
                fn(hb, path, data)
            self.assertEqual(hb.sent[0], 403)
            self.assertEqual(hb.sent[1]['error_code'], 'cookie_required')
            hb2 = FakeHandler(path, auth_via='cookie')
            hb2._auth_via = ''
            hb2._auth = {'via': 'bearer'}
            if data is None:
                fn(hb2, path)
            else:
                fn(hb2, path, data)
            self.assertEqual(hb2.sent[0], 403)
            self.assertEqual(hb2.sent[1]['error_code'], 'cookie_required')
        hdel = FakeHandler('/api/tokens/%d' % tid)
        feature_integrations.handle_delete(hdel, '/api/tokens/%d' % tid)
        self.assertEqual(hdel.sent[0], 200)
        self.assertTrue(hdel.sent[1]['revoked'])
        self.assertIsNotNone(hdel.sent[1]['token']['revoked_at'])
        hdel2 = FakeHandler('/api/tokens/999999')
        feature_integrations.handle_delete(hdel2, '/api/tokens/999999')
        self.assertEqual(hdel2.sent[0], 404)
        # Cap maps to 429 on the route.
        for i in range(20):
            api_tokens.create_token(SCHEMA_A, 'cap%d' % i, ['read'], 30)
        hcap = FakeHandler('/api/tokens')
        feature_integrations.handle_post_json(hcap, '/api/tokens', {'name': 'over', 'scopes': ['read']})
        self.assertEqual(hcap.sent[0], 429)
        self.assertEqual(hcap.sent[1]['error_code'], 'token_limit')


class WebhookQueueTests(GDatabaseTestCase):
    ALL_EVENTS = event_hub.EVENT_NAMES + (
        'deadline_changed', 'deadline_due', 'exam_submitted', 'plan_generated', 'focus_ended', 'backup_failed',
    )

    def _add_hook(self, url='https://example.com/hook', events=None, secret='s3cret', enabled=True):
        return history_db.add_webhook(url, events or ['deadline_changed'], secret=secret, enabled=enabled)

    def _insert_delivery(self, hook_id, event_name='deadline_changed', dedupe_key=None, payload=None,
                         status='pending', attempts=0, next_sql='now() - interval \'1 minute\'',
                         created_sql='now()'):
        with history_db._raw_connect(tenant.current_schema()) as conn:
            row = conn.execute(
                'INSERT INTO webhook_deliveries (webhook_id, event_name, dedupe_key, payload, status, attempts, '
                'next_attempt_at, created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, ' + next_sql + ', ' + created_sql + ', now()) '
                'RETURNING id',
                (hook_id, event_name, dedupe_key, history_db._jsonb(payload or {}), status, attempts),
            ).fetchone()
        return int(row['id'])

    def test_enqueue_matching_dedupe_payload_cap(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            h1 = self._add_hook('https://example.com/one', ['deadline_changed'], enabled=True)
            h2 = self._add_hook('https://example.com/two', ['*'], enabled=True)
            self._add_hook('https://example.com/off', ['deadline_changed'], enabled=False)
            self._add_hook('https://example.com/other', ['review_due'], enabled=True)
        huge = {'title': 'Deadline', 'body': 'x' * 6000, 'nested': {'items': [{'n': i, 's': 'y' * 500} for i in range(20)]},
                'nan': float('nan'), 'obj': object()}
        with history_db._raw_connect(SCHEMA_A) as conn:
            n1 = webhook_queue.enqueue_event(conn, 'deadline_changed', huge, dedupe_key='d1')
            n2 = webhook_queue.enqueue_event(conn, 'deadline_changed', huge, dedupe_key='d1')
            rows = conn.execute(
                'SELECT id, webhook_id, dedupe_key, status, payload, event_name FROM webhook_deliveries ORDER BY id'
            ).fetchall()
        self.assertEqual(n1, 2)
        self.assertEqual(n2, 0)
        self.assertEqual(len(rows), 2)
        self.assertEqual({int(r['webhook_id']) for r in rows}, {h1['id'], h2['id']})
        for r in rows:
            self.assertEqual(r['status'], 'pending')
            self.assertEqual(r['dedupe_key'], 'd1')
            text = json.dumps(r['payload'], ensure_ascii=False, separators=(',', ':'))
            self.assertLessEqual(len(text.encode('utf-8')), webhook_queue.MAX_PAYLOAD_BYTES)
            self.assertNotIn('x' * 1000, text)
        with history_db._raw_connect(SCHEMA_A) as conn:
            n3 = webhook_queue.enqueue_event(conn, 'deadline_changed', {'small': 1}, dedupe_key=None)
            n4 = webhook_queue.enqueue_event(conn, 'review_due', {'due': 1})
            n5 = webhook_queue.enqueue_event(conn, '', {'x': 1})
        self.assertEqual(n3, 2)
        self.assertEqual(n4, 2)
        self.assertEqual(n5, 0)
        with history_db._raw_connect(SCHEMA_A) as conn:
            self.assertTrue(webhook_queue.event_mark_once(conn, 'deadline_due', 'k1'))
            self.assertFalse(webhook_queue.event_mark_once(conn, 'deadline_due', 'k1'))

    @staticmethod
    def _fake_result(status=200, error=None):
        class _Resp:
            def __init__(self):
                self.status = status
                self.headers = {}

            def read(self, n=-1):
                return b'{"ok":true}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _Opener:
            def __init__(self, fail=None):
                self.calls = []
                self.fail = fail

            def open(self, req, timeout=None):
                self.calls.append((req, timeout))
                if self.fail:
                    raise self.fail(req)
                return _Resp()

        return _Opener(error)

    def _patch_delivery(self, opener, validate_calls=None):
        target = {'url': 'https://example.com/hook', 'host': 'example.com', 'port': 443,
                  'pinned_ip': '93.184.216.34', 'loopback': False}

        def _validate(url):
            if validate_calls is not None:
                validate_calls.append(url)
            return target

        return mock.patch.object(event_hub, 'validate_webhook_target', side_effect=_validate), \
            mock.patch.object(event_hub.urllib.request, 'build_opener', return_value=opener)

    def test_deliver_one_hmac_delivered_retry(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            hook = self._add_hook('https://example.com/hook', ['deadline_changed'], secret='topsecret')
        event = event_hub.EventHub()
        ev = event.emit('deadline_changed', {'title': 'Essay due'})
        with history_db._raw_connect(SCHEMA_A) as conn:
            n = webhook_queue.enqueue_event(conn, ev['name'], ev['data'], dedupe_key='essay-1')
        self.assertEqual(n, 1)
        with history_db._raw_connect(SCHEMA_A) as conn:
            did = int(conn.execute('SELECT id FROM webhook_deliveries').fetchone()['id'])
        opener = self._fake_result(200)
        validates = []
        p1, p2 = self._patch_delivery(opener, validates)
        with p1, p2:
            res = webhook_queue.deliver_one(did)
        self.assertTrue(res['ok'])
        self.assertEqual(res['http_status'], 200)
        self.assertEqual(res['delivery']['status'], 'delivered')
        self.assertEqual(res['delivery']['attempts'], 1)
        self.assertIsNotNone(res['delivery']['delivered_at'])
        self.assertIsNone(res['delivery']['next_attempt_at'])
        self.assertEqual(len(validates), 1)
        self.assertEqual(len(opener.calls), 1)
        req, timeout = opener.calls[0]
        self.assertLessEqual(timeout, 4.0)
        hdrs = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(hdrs.get('x-zivo-event'), 'deadline_changed')
        self.assertEqual(hdrs.get('x-zivo-delivery'), str(did))
        self.assertEqual(hdrs.get('x-zivo-signature'), event_hub.build_signature('topsecret', req.data))
        body = json.loads(req.data.decode('utf-8'))
        self.assertEqual(body['name'], 'deadline_changed')
        self.assertEqual(body['data'], {'title': 'Essay due'})
        with self.assertRaises(ValueError):
            webhook_queue.retry_delivery(did)
        # A dead delivery also skips direct delivery.
        did2 = self._insert_delivery(hook['id'], status='dead', attempts=5, next_sql='NULL')
        res2 = webhook_queue.deliver_one(did2)
        self.assertTrue(res2.get('skipped'))
        self.assertFalse(res2['ok'])

    def test_deliver_failures_backoff_dead_retry_and_validation(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            hook = self._add_hook('https://example.com/hook', ['deadline_changed'], secret='')
        did = self._insert_delivery(hook['id'])

        def fail500(req):
            return urllib.error.HTTPError(req.full_url, 500, 'Server Error', {}, io.BytesIO(b'boom'))

        opener = self._fake_result(error=fail500)
        validates = []
        p1, p2 = self._patch_delivery(opener, validates)
        with p1, p2:
            r1 = webhook_queue.deliver_one(did)
        self.assertFalse(r1['ok'])
        self.assertEqual(r1['delivery']['status'], 'failed')
        self.assertEqual(r1['delivery']['attempts'], 1)
        self.assertEqual(r1['delivery']['http_status'], 500)
        self.assertIn('Server Error', r1['delivery']['error'])
        with history_db._raw_connect(SCHEMA_A) as conn:
            delta = float(conn.execute(
                "SELECT extract(epoch FROM next_attempt_at - now()) AS d FROM webhook_deliveries WHERE id = %s",
                (did,)).fetchone()['d'])
        self.assertTrue(55 <= delta <= 65, delta)
        # Every attempt revalidates the URL and retries with exponential backoff.
        p1b, p2b = self._patch_delivery(opener, validates)
        with p1b, p2b:
            r2 = webhook_queue.deliver_one(did)
        self.assertEqual(r2['delivery']['attempts'], 2)
        with history_db._raw_connect(SCHEMA_A) as conn:
            delta2 = float(conn.execute(
                "SELECT extract(epoch FROM next_attempt_at - now()) AS d FROM webhook_deliveries WHERE id = %s",
                (did,)).fetchone()['d'])
        self.assertTrue(115 <= delta2 <= 125, delta2)
        for _ in range(3):
            p1c, p2c = self._patch_delivery(opener, validates)
            with p1c, p2c:
                r = webhook_queue.deliver_one(did)
        self.assertEqual(r['delivery']['status'], 'dead')
        self.assertEqual(r['delivery']['attempts'], 5)
        self.assertIsNone(r['delivery']['next_attempt_at'])
        self.assertEqual(len(validates), 5)
        # Manual retry resets a dead row to pending with fresh budget.
        retried = webhook_queue.retry_delivery(did)
        self.assertEqual(retried['status'], 'pending')
        self.assertEqual(retried['attempts'], 0)
        self.assertEqual(retried['error'], '')
        self.assertIsNone(retried['http_status'])
        self.assertIsNotNone(retried['next_attempt_at'])
        # After retry a success delivers.
        ok_opener = self._fake_result(200)
        p1d, p2d = self._patch_delivery(ok_opener)
        with p1d, p2d:
            r3 = webhook_queue.deliver_one(did)
        self.assertTrue(r3['ok'])
        self.assertEqual(r3['delivery']['status'], 'delivered')
        self.assertEqual(r3['delivery']['attempts'], 1)
        # Validation failure (SSRF block) counts as an attempt and makes no request.
        did3 = self._insert_delivery(hook['id'])
        bad_opener = self._fake_result(200)
        with mock.patch.object(event_hub, 'validate_webhook_target', side_effect=ValueError('blocked target')):
            with mock.patch.object(event_hub.urllib.request, 'build_opener', return_value=bad_opener):
                r4 = webhook_queue.deliver_one(did3)
        self.assertFalse(r4['ok'])
        self.assertEqual(r4['delivery']['attempts'], 1)
        self.assertIn('blocked target', r4['delivery']['error'])
        self.assertEqual(bad_opener.calls, [])
        # Redirect responses are rejected without following.
        did_redirect = self._insert_delivery(hook['id'])
        redirect_opener = self._fake_result(error=lambda req: urllib.error.HTTPError(
            req.full_url, 302, 'Found', {'Location': 'http://127.0.0.1:1/secret'}, io.BytesIO(b'')))
        p1r, p2r = self._patch_delivery(redirect_opener)
        with p1r, p2r:
            r_redirect = webhook_queue.deliver_one(did_redirect)
        self.assertFalse(r_redirect['ok'])
        self.assertEqual(r_redirect['delivery']['http_status'], 302)
        self.assertIn('redirect', r_redirect['delivery']['error'].lower())

    def test_process_due_claims_only_due_rows(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            hook = self._add_hook('https://example.com/hook', ['deadline_changed'], secret='')
        due1 = self._insert_delivery(hook['id'])
        due2 = self._insert_delivery(hook['id'])
        future = self._insert_delivery(hook['id'], next_sql="now() + interval '1 hour'")
        dead_hook = self._insert_delivery(hook['id'], status='dead', attempts=5, next_sql='NULL')
        opener = self._fake_result(200)
        p1, p2 = self._patch_delivery(opener)
        with p1, p2:
            results = webhook_queue.deliver_pending(limit=10)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r['ok'] for r in results))
        with history_db._raw_connect(SCHEMA_A) as conn:
            statuses = {int(r['id']): r['status'] for r in conn.execute('SELECT id, status FROM webhook_deliveries').fetchall()}
        self.assertEqual(statuses[due1], 'delivered')
        self.assertEqual(statuses[due2], 'delivered')
        self.assertEqual(statuses[future], 'pending')
        self.assertEqual(statuses[dead_hook], 'dead')
        # Disabled hook leaves the row pending without using an attempt.
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            off = self._add_hook('https://example.com/off', ['deadline_changed'], enabled=False)
        did_off = self._insert_delivery(off['id'])
        p3, p4 = self._patch_delivery(self._fake_result(200))
        with p3, p4:
            r_off = webhook_queue.deliver_one(did_off)
        self.assertFalse(r_off['ok'])
        self.assertTrue(r_off.get('skipped'))
        self.assertEqual(r_off['delivery']['status'], 'pending')
        self.assertEqual(r_off['delivery']['attempts'], 0)

    def test_prune_deliveries_and_event_marks(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            h1 = self._add_hook('https://example.com/a', ['deadline_changed'])
            h2 = self._add_hook('https://example.com/b', ['deadline_changed'])
        old1 = self._insert_delivery(h1['id'], created_sql="now() - interval '40 days'")
        for i in range(4):
            self._insert_delivery(h1['id'], created_sql="now() - interval '%d hours'" % (i + 1))
        for i in range(3):
            self._insert_delivery(h2['id'], created_sql="now() - interval '%d hours'" % (i + 1))
        with history_db._raw_connect(SCHEMA_A) as conn:
            deleted = webhook_queue.prune_deliveries(days=30, per_hook=2)
            remaining = conn.execute('SELECT id, webhook_id FROM webhook_deliveries ORDER BY id').fetchall()
            self.assertEqual(len(remaining), 4)
            self.assertNotIn(old1, [int(r['id']) for r in remaining])
            for hid in (h1['id'], h2['id']):
                self.assertEqual(len([r for r in remaining if int(r['webhook_id']) == hid]), 2)
            self.assertEqual(deleted, 4)
            conn.execute("INSERT INTO event_marks (kind, dedupe_key, created_at) VALUES ('deadline_due', 'old', now() - interval '70 days')")
            conn.execute("INSERT INTO event_marks (kind, dedupe_key) VALUES ('deadline_due', 'new')")
            marks_deleted = webhook_queue.prune_event_marks(days=60, conn=conn)
            left = conn.execute('SELECT dedupe_key FROM event_marks').fetchall()
        self.assertEqual(marks_deleted, 1)
        self.assertEqual([r['dedupe_key'] for r in left], ['new'])

    def test_delivery_routes_ownership_and_retry(self):
        self.use(SCHEMA_A)
        with mock.patch.object(event_hub, 'EVENT_NAMES', self.ALL_EVENTS):
            hook = self._add_hook('https://example.com/hook', ['deadline_changed'])
        with history_db._raw_connect(SCHEMA_A) as conn:
            inserted = webhook_queue.enqueue_event(conn, 'deadline_changed', {'k': 'v'})
        self.assertEqual(inserted, 1)
        with history_db._raw_connect(SCHEMA_A) as conn:
            did = int(conn.execute('SELECT id FROM webhook_deliveries').fetchone()['id'])
        h = FakeHandler('/api/hooks/%d/deliveries?limit=10' % hook['id'])
        feature_integrations.handle_get(h, '/api/hooks/%d/deliveries' % hook['id'])
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(len(h.sent[1]['deliveries']), 1)
        self.assertEqual(h.sent[1]['deliveries'][0]['id'], did)
        hb = FakeHandler('/api/hooks/%d/deliveries?limit=0' % hook['id'])
        feature_integrations.handle_get(hb, '/api/hooks/%d/deliveries' % hook['id'])
        self.assertEqual(hb.sent[0], 400)
        h404 = FakeHandler('/api/hooks/9999/deliveries')
        feature_integrations.handle_get(h404, '/api/hooks/9999/deliveries')
        self.assertEqual(h404.sent[0], 404)
        hall = FakeHandler('/api/hook_deliveries?status=pending')
        feature_integrations.handle_get(hall, '/api/hook_deliveries')
        self.assertEqual(hall.sent[0], 200)
        self.assertEqual(len(hall.sent[1]['deliveries']), 1)
        hbad = FakeHandler('/api/hook_deliveries?status=bogus')
        feature_integrations.handle_get(hbad, '/api/hook_deliveries')
        self.assertEqual(hbad.sent[0], 400)
        hretry = FakeHandler('/api/hook_deliveries/%d/retry' % did)
        feature_integrations.handle_post_json(hretry, '/api/hook_deliveries/%d/retry' % did, {})
        self.assertEqual(hretry.sent[0], 200)
        self.assertEqual(hretry.sent[1]['delivery']['status'], 'pending')
        hretry404 = FakeHandler('/api/hook_deliveries/9999/retry')
        feature_integrations.handle_post_json(hretry404, '/api/hook_deliveries/9999/retry', {})
        self.assertEqual(hretry404.sent[0], 404)
        with history_db._raw_connect(SCHEMA_A) as conn:
            conn.execute("UPDATE webhook_deliveries SET status = 'delivered' WHERE id = %s", (did,))
        hretrydone = FakeHandler('/api/hook_deliveries/%d/retry' % did)
        feature_integrations.handle_post_json(hretrydone, '/api/hook_deliveries/%d/retry' % did, {})
        self.assertEqual(hretrydone.sent[0], 400)
        # Hook from schema A is not visible in schema B.
        self.use(SCHEMA_B)
        hb2 = FakeHandler('/api/hooks/%d/deliveries' % hook['id'])
        feature_integrations.handle_get(hb2, '/api/hooks/%d/deliveries' % hook['id'])
        self.assertEqual(hb2.sent[0], 404)


if __name__ == '__main__':
    unittest.main()
