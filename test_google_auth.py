#!/usr/bin/env python3
"""Unit tests for Google OAuth login helpers and session cookies (mocked HTTP)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import google_auth


class _FakeCtx:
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


_ENV = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REDIRECT_URI",
        "ZIVO_SESSION_SECRET", "ZIVO_ALLOWED_EMAILS", "ZIVO_ALLOWED_EMAIL_DOMAINS", "ZIVO_AUTH_OWNER_FILE")


class _Resp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class GoogleAuthTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = {"GOOGLE_OAUTH_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
                     "GOOGLE_OAUTH_CLIENT_SECRET": "test-secret",
                     "GOOGLE_OAUTH_REDIRECT_URI": "https://zivo.fyi/api/auth/google/callback",
                     "ZIVO_SESSION_SECRET": "s" * 40,
                     "ZIVO_ALLOWED_EMAILS": "owner@example.com,second@example.com",
                     "ZIVO_AUTH_OWNER_FILE": str(Path(self._tmp.name) / "owner.json")}

    def tearDown(self):
        self._tmp.cleanup()

    def test_enabled_and_auth_url(self):
        with _FakeCtx({}, clear=_ENV):
            self.assertFalse(google_auth.enabled())
        with _FakeCtx(self.base, clear=_ENV):
            self.assertTrue(google_auth.enabled())
            url = google_auth.build_auth_url("state123")
            for needle in ("https://accounts.google.com/o/oauth2/v2/auth", "client_id=test-client-id",
                           "response_type=code", "scope=openid+email+profile", "state=state123",
                           "redirect_uri=https%3A%2F%2Fzivo.fyi%2Fapi%2Fauth%2Fgoogle%2Fcallback",
                           "prompt=select_account"):
                self.assertIn(needle, url)

    def test_exchange_code_and_userinfo(self):
        with _FakeCtx(self.base, clear=_ENV):
            with mock.patch.object(google_auth.requests, "post",
                                   return_value=_Resp(200, {"access_token": "tok", "id_token": "x"})) as post:
                tokens = google_auth.exchange_code("code123")
            self.assertEqual(tokens["access_token"], "tok")
            args, kwargs = post.call_args
            self.assertEqual(args[0], google_auth.TOKEN_URL)
            self.assertEqual(kwargs["data"]["code"], "code123")
            self.assertEqual(kwargs["data"]["client_id"], "test-client-id.apps.googleusercontent.com")
            self.assertEqual(kwargs["data"]["client_secret"], "test-secret")
            self.assertEqual(kwargs["data"]["redirect_uri"], self.base["GOOGLE_OAUTH_REDIRECT_URI"])
            self.assertEqual(kwargs["data"]["grant_type"], "authorization_code")
            with mock.patch.object(google_auth.requests, "get",
                                   return_value=_Resp(200, {"sub": "123", "email": "Owner@Example.com",
                                                            "email_verified": True, "name": "Owner",
                                                            "picture": "https://img"})) as get:
                ident = google_auth.fetch_userinfo("tok")
            self.assertEqual(ident["email"], "owner@example.com")
            self.assertEqual(ident["sub"], "123")
            self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer tok")
            # Unverified email must be rejected.
            with mock.patch.object(google_auth.requests, "get",
                                   return_value=_Resp(200, {"email": "x@example.com", "email_verified": False})):
                with self.assertRaises(google_auth.GoogleAuthError):
                    google_auth.fetch_userinfo("tok")
            # Token endpoint errors become readable errors without secrets.
            with mock.patch.object(google_auth.requests, "post", return_value=_Resp(400, {"error": "invalid_grant"})):
                with self.assertRaises(google_auth.GoogleAuthError) as cm:
                    google_auth.exchange_code("bad")
            self.assertNotIn("test-secret", str(cm.exception))

    def test_admit_allowlist_domains_and_owner_bootstrap(self):
        with _FakeCtx(self.base, clear=_ENV):
            self.assertTrue(google_auth.admit({"email": "owner@example.com"}))
            self.assertTrue(google_auth.admit({"email": "SECOND@example.com"}))
            self.assertFalse(google_auth.admit({"email": "stranger@example.com"}))
            self.assertFalse(google_auth.admit({"email": ""}))
        any_cfg = dict(self.base)
        any_cfg.update({"ZIVO_ALLOW_ANY_GOOGLE": "1", "ZIVO_ALLOWED_EMAILS": ""})
        with _FakeCtx(any_cfg, clear=_ENV):
            self.assertTrue(google_auth.admit({"email": "anyone@gmail.com"}))
            self.assertTrue(google_auth.admit({"email": "another@outlook.com"}))
        cfg = dict(self.base)
        cfg.update({"ZIVO_ALLOWED_EMAILS": "", "ZIVO_ALLOWED_EMAIL_DOMAINS": "example.org"})
        with _FakeCtx(cfg, clear=_ENV):
            self.assertTrue(google_auth.admit({"sub": "1", "email": "a@example.org"}))
            self.assertFalse(google_auth.admit({"sub": "2", "email": "b@other.org"}))
        cfg2 = dict(self.base)
        cfg2.update({"ZIVO_ALLOWED_EMAILS": "", "ZIVO_ALLOWED_EMAIL_DOMAINS": ""})
        with _FakeCtx(cfg2, clear=_ENV):
            self.assertTrue(google_auth.admit({"sub": "9", "email": "first@gmail.com", "name": "First"}))
            self.assertTrue(google_auth.admit({"sub": "9", "email": "first@gmail.com"}))
            self.assertFalse(google_auth.admit({"sub": "10", "email": "other@gmail.com"}))
            self.assertTrue(google_auth.owner_file().is_file())

    def test_session_cookie_sign_verify_tamper_expiry(self):
        with _FakeCtx(self.base, clear=_ENV):
            token = google_auth.make_session({"sub": "123", "email": "owner@example.com", "name": "Owner"}, ttl=3600)
            user = google_auth.verify_session(token)
            self.assertEqual(user["email"], "owner@example.com")
            self.assertEqual(user["name"], "Owner")
            self.assertIsNone(google_auth.verify_session(token + "x"))
            self.assertIsNone(google_auth.verify_session("not-a-token"))
            body, sig = token.split(".", 1)
            forged = google_auth._b64u(json.dumps({"email": "evil@example.com", "exp": 9999999999}).encode()) + "." + sig
            self.assertIsNone(google_auth.verify_session(forged))
            expired = google_auth.sign_session({"email": "owner@example.com", "exp": 1})
            self.assertIsNone(google_auth.verify_session(expired))
        with _FakeCtx({}, clear=_ENV):
            self.assertIsNone(google_auth.verify_session(token))

    def test_state_matching_and_login_page_hooks(self):
        self.assertTrue(google_auth.state_matches("abc", "abc"))
        self.assertFalse(google_auth.state_matches("abc", "abd"))
        self.assertFalse(google_auth.state_matches("", "abc"))
        self.assertNotEqual(google_auth.new_state(), google_auth.new_state())
        root = Path(__file__).resolve().parent
        login = (root / "web" / "login.html").read_text(encoding="utf-8")
        self.assertIn('href="/auth/google"', login)
        self.assertIn("Continue with Google", login)
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        for needle in ("/api/auth/me", "setAccountRow", "Sign out", "/api/auth/logout"):
            self.assertIn(needle, html)
        app = (root / "tutor_app.py").read_text(encoding="utf-8")
        for needle in ("/auth/google", "/api/auth/google/callback", "/api/auth/logout", "/api/auth/me"):
            self.assertIn(needle, app)


if __name__ == "__main__":
    unittest.main(verbosity=2)
