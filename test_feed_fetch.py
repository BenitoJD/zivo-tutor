#!/usr/bin/env python3
"""SSRF-safe calendar feed fetch tests (URL validation, redirects, ETag, size caps)."""
import email.message
import io
import os
import unittest
from unittest import mock

import feed_fetch


class FakeResponse:
    def __init__(self, body=b"", status=200, headers=None):
        self._body = body
        self.status = status
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self.closed = False

    def read(self, n=-1):
        if n is None or n < 0:
            out, self._body = self._body, b""
            return out
        out, self._body = self._body[:n], self._body[n:]
        return out

    def close(self):
        self.closed = True


class FeedValidateTests(unittest.TestCase):
    def test_blocks_private_and_bad_urls(self):
        for bad in ["", "ftp://example.com/cal.ics", "file:///etc/passwd", "http://localhost/cal.ics",
                    "http://127.0.0.1/cal.ics", "http://[::1]/cal.ics", "http://192.168.1.4/cal.ics",
                    "http://10.0.0.5/cal.ics", "http://169.254.169.254/latest", "http://printer.local/cal.ics",
                    "http://user:pass@example.com/cal.ics", "http://example.com/" + "a" * 2001, "not a url"]:
            with self.assertRaises(feed_fetch.FeedError, msg=bad[len("http"):] if bad.startswith("http") else bad):
                feed_fetch.validate_feed_url(bad)
        with mock.patch.object(feed_fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            ok = feed_fetch.validate_feed_url("https://calendar.example.edu/feeds/class.ics?token=abc")
            self.assertEqual(ok, "https://calendar.example.edu/feeds/class.ics?token=abc")
        self.assertEqual(feed_fetch.validate_feed_url("http://127.0.0.1:8787/cal.ics", allow_private=True), "http://127.0.0.1:8787/cal.ics")
        with mock.patch.object(feed_fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            self.assertTrue(feed_fetch.validate_feed_url("https://example.org/cal.ics"))
        with mock.patch.object(feed_fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.1.2.3", 80))]):
            with self.assertRaises(feed_fetch.FeedError):
                feed_fetch.validate_feed_url("https://intranet.example.org/cal.ics")

    def test_fetch_blocks_private_before_network(self):
        res = feed_fetch.fetch_feed_text("http://127.0.0.1/cal.ics")
        self.assertFalse(res["ok"])
        self.assertIn("public address", res["error"])
        res = feed_fetch.fetch_feed_text("ftp://example.org/cal.ics")
        self.assertFalse(res["ok"])
        self.assertIn("http", res["error"])

    def test_fetch_with_validation_patched(self):
        calls = []

        def fake_open(req, timeout):
            calls.append((req.full_url, dict(req.header_items())))
            if req.get_header("If-none-match") == 'W/"new"':
                raise feed_fetch.urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, io.BytesIO(b""))
            return FakeResponse(b"BEGIN:VCALENDAR\nEND:VCALENDAR\n", 200, {"Content-Type": "text/calendar", "ETag": 'W/"new"'})

        with mock.patch.object(feed_fetch, "validate_feed_url", side_effect=lambda u, **kw: str(u)), \
             mock.patch.object(feed_fetch, "_open_url", side_effect=fake_open):
            res = feed_fetch.fetch_feed_text("https://example.org/cal.ics", etag='W/"old"')
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], 200)
            self.assertEqual(res["etag"], 'W/"new"')
            self.assertIn("BEGIN:VCALENDAR", res["text"])
            self.assertEqual(calls[0][1].get("If-none-match"), 'W/"old"')
            cond = feed_fetch.fetch_feed_text("https://example.org/cal.ics", etag='W/"new"')
            self.assertTrue(cond["ok"])
            self.assertEqual(cond["status"], 304)
            self.assertEqual(cond["text"], "")

    def test_redirects_size_cap_and_network_error(self):
        def redirect_to_private(req, timeout):
            raise feed_fetch.urllib.error.HTTPError(req.full_url, 302, "Found", {"Location": "http://127.0.0.1/secret.ics"}, io.BytesIO(b""))

        with mock.patch.object(feed_fetch, "validate_feed_url", side_effect=lambda u, **kw: ("http://127.0.0.1" in str(u)) and (_ for _ in ()).throw(feed_fetch.FeedError("feed URL must be a public address")) or str(u)), \
             mock.patch.object(feed_fetch, "_open_url", side_effect=redirect_to_private):
            res = feed_fetch.fetch_feed_text("https://example.org/cal.ics")
            self.assertFalse(res["ok"])
            self.assertIn("redirect blocked", res["error"])

        def too_big(req, timeout):
            return FakeResponse(b"x" * 5000, 200, {"Content-Type": "text/plain"})

        with mock.patch.object(feed_fetch, "validate_feed_url", side_effect=lambda u, **kw: str(u)), \
             mock.patch.object(feed_fetch, "_open_url", side_effect=too_big):
            res = feed_fetch.fetch_feed_text("https://example.org/cal.ics", max_bytes=2048)
            self.assertFalse(res["ok"])
            self.assertIn("larger than", res["error"])
        with mock.patch.object(feed_fetch, "validate_feed_url", side_effect=lambda u, **kw: str(u)), \
             mock.patch.object(feed_fetch, "_open_url", side_effect=TimeoutError("timed out")):
            res = feed_fetch.fetch_feed_text("https://example.org/cal.ics", timeout=5)
            self.assertFalse(res["ok"])
            self.assertIn("timed out", res["error"].lower())

    def test_allow_private_env(self):
        old = os.environ.get("ZIVO_ALLOW_PRIVATE_FEEDS")
        os.environ["ZIVO_ALLOW_PRIVATE_FEEDS"] = "1"
        try:
            self.assertEqual(feed_fetch.validate_feed_url("http://127.0.0.1:8790/cal.ics"), "http://127.0.0.1:8790/cal.ics")
        finally:
            if old is None:
                os.environ.pop("ZIVO_ALLOW_PRIVATE_FEEDS", None)
            else:
                os.environ["ZIVO_ALLOW_PRIVATE_FEEDS"] = old


if __name__ == "__main__":
    unittest.main()
