#!/usr/bin/env python3
"""Tests for source_ingest.py: URL canonicalization, fetch, dedupe, rate limits and focus helpers."""
import os
import threading
import time
import unittest
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"

import history_db
import lecture_ingest
import source_ingest as si
import tenant
import web_research


class FakeResponse:
    def __init__(self, data):
        self._data = data
        self.status_code = 200
        self.text = data if isinstance(data, str) else ""

    def json(self):
        return self._data


def ok_web(text="Photosynthesis converts light energy into chemical energy in plants.", title="Plant article", site="example.com",
           url="https://example.com/article", final_url=None):
    final = final_url or url
    return {
        "ok": True, "url": url, "final_url": final,
        "title": title, "site": site, "text": text, "chars": len(text), "format": "html", "published": "2026-01-02",
    }


class CanonicalizeTests(unittest.TestCase):
    def test_canonicalization_rules(self):
        cases = {
            "https://WWW.Example.COM:443/Path/?utm_source=x&b=2&a=1#frag": "https://example.com/Path?b=2&a=1",
            "http://www.example.com:80/": "http://example.com",
            "https://example.com/": "https://example.com",
            "https://example.com/?gclid=1&fbclid=2&ref=home&keep=yes": "https://example.com?keep=yes",
            "https://example.com/a/b//": "https://example.com/a/b",
            "https://example.com:8443/x": "https://example.com:8443/x",
        }
        for raw, want in cases.items():
            self.assertEqual(si.canonicalize_url(raw), want, raw)

    def test_youtube_variants_map_to_watch_url(self):
        vid = "dQw4w9WgXcQ"
        want = "https://www.youtube.com/watch?v=" + vid
        for raw in (
            "https://youtu.be/" + vid + "?si=abc",
            "https://www.youtube.com/watch?v=" + vid + "&utm_source=x&t=42s",
            "https://youtube.com/shorts/" + vid + "?feature=share",
            "https://www.youtube.com/embed/" + vid,
            "https://www.youtube.com/live/" + vid + "?feature=share",
            "https://m.youtube.com/watch?v=" + vid,
            "https://www.youtube-nocookie.com/embed/" + vid,
        ):
            self.assertEqual(si.canonicalize_url(raw), want, raw)
            self.assertEqual(si.youtube_video_id(raw), vid, raw)
            self.assertTrue(si.is_youtube_url(raw), raw)
        self.assertIsNone(si.youtube_video_id("https://example.com/watch?v=" + vid))

    def test_rejects_bad_and_private_urls(self):
        bad = ("", "   ", "ftp://example.com/x", "javascript:alert(1)", "//example.com", "example.com",
               "https://user:pass@example.com/", "http://localhost/x", "http://localhost.localdomain/x",
               "http://service.local/x", "http://box.internal/x", "http://127.0.0.1/x", "http://[::1]/x",
               "http://10.0.0.5/x", "http://192.168.1.4/x", "http://169.254.169.254/latest", "http://0.0.0.0/",
               "https://exa mple.com/", "https://example.com/" + "a" * 2100, "https://example.com/\x01x")
        for raw in bad:
            with self.assertRaises(ValueError, msg=raw):
                si.canonicalize_url(raw)
        with self.assertRaises(ValueError):
            si.canonicalize_url(123)

    def test_sanitize_focus_and_apply_focus(self):
        raw = "  Quasar \u2014 redshift \u2013 values\x00\x07 " + ("z" * 400)
        clean = si.sanitize_focus(raw)
        self.assertLessEqual(len(clean), 300)
        self.assertNotIn("\u2014", clean)
        self.assertNotIn("\u2013", clean)
        self.assertNotIn("\x00", clean)
        self.assertIn("Quasar - redshift - values", clean)
        self.assertEqual(si.sanitize_focus(None), "")
        self.assertEqual(si.sanitize_focus(12), "")
        short = "A short study note about cells."
        self.assertEqual(si.apply_focus(short, "cells", 2000), short)
        marker = "The unique marker about quasar redshift measurement methods appears here."
        paras = ["Routine filler paragraph %d about office hours and room booking." % i for i in range(80)]
        paras[55] = marker
        long_text = "\n\n".join(paras)
        out = si.apply_focus(long_text, "quasar redshift measurement", 2500)
        self.assertLessEqual(len(out), 2600)
        self.assertIn("quasar redshift", out)
        self.assertIn("unique marker", out)
        no_match = si.apply_focus(long_text, "xylophone orchestra", 1500)
        self.assertLessEqual(len(no_match), 1500)
        self.assertTrue(no_match.startswith("Routine filler paragraph 0"))


class FetchSourceTests(unittest.TestCase):
    def test_web_fetch_success_and_errors(self):
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value=ok_web()):
            out = si.fetch_ingest_source("https://WWW.Example.com/article/?utm_source=news")
        self.assertTrue(out["ok"])
        self.assertEqual(out["kind"], "web")
        self.assertEqual(out["url"], "https://example.com/article")
        self.assertEqual(out["final_url"], "https://example.com/article")
        self.assertEqual(out["title"], "Plant article")
        self.assertEqual(out["site"], "example.com")
        self.assertEqual(out["meta"]["source"], "web")
        self.assertIn("Photosynthesis", out["text"])

        with mock.patch.object(web_research, "validate_public_url", side_effect=ValueError("private address")):
            out = si.fetch_ingest_source("https://example.com/article")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 400)

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "error": "page had too little readable text (2 chars)"}):
            out = si.fetch_ingest_source("https://example.com/empty")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 422)

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "status": 503, "error": "HTTP 503"}):
            out = si.fetch_ingest_source("https://example.com/down")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 502)
        self.assertEqual(out["upstream_status"], 503)

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=RuntimeError("boom")):
            out = si.fetch_ingest_source("https://example.com/boom")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 502)
        self.assertIn("Could not fetch", out["error"])

    def test_youtube_timed_fetch_and_errors(self):
        transcript = {
            "video_id": "dQw4w9WgXcQ", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Saturn lecture", "author": "Space Class", "duration_sec": 620,
            "language": "en", "automatic": True, "timed": True, "cues": 3, "truncated": False,
            "format": "vtt", "text": "[00:00] Saturn is a gas giant.\n[01:05] It has bright rings and many moons.",
        }
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(lecture_ingest, "fetch_timed_youtube_transcript", return_value=transcript) as fetch:
            out = si.fetch_ingest_source("https://youtu.be/dQw4w9WgXcQ?si=share")
        self.assertTrue(out["ok"])
        self.assertEqual(out["kind"], "lecture")
        self.assertEqual(out["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(out["title"], "Saturn lecture")
        self.assertEqual(out["meta"]["source"], "lecture")
        self.assertEqual(out["meta"]["duration_sec"], 620)
        self.assertEqual(out["meta"]["cues"], 3)
        self.assertTrue(out["meta"]["timed"])
        self.assertIn("[00:00]", out["text"])
        fetch.assert_called_once_with("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(lecture_ingest, "fetch_timed_youtube_transcript", side_effect=lecture_ingest.TranscriptError("This video has no captions or transcript available.")):
            out = si.fetch_ingest_source("https://youtu.be/dQw4w9WgXcQ")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 422)
        self.assertIn("no captions", out["error"])

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(lecture_ingest, "fetch_timed_youtube_transcript", side_effect=RuntimeError("yt-dlp crashed")):
            out = si.fetch_ingest_source("https://youtu.be/dQw4w9WgXcQ")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 502)

        with mock.patch.object(web_research, "validate_public_url", side_effect=ValueError("blocked")):
            out = si.fetch_ingest_source("https://youtu.be/dQw4w9WgXcQ")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 400)


class UrlIngestDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        os.environ.pop("ZIVO_URL_IMPORT_PER_HOUR", None)
        os.environ.pop("ZIVO_URL_IMPORT_CONCURRENT", None)
        tenant.activate("public", None)
        si.reset_url_rate_limits()
        history_db.init_db()
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, document_collections, goal_spaces, goal_space_collections, doc_citations, chat_sessions, messages, jobs, notes_sheets, diagrams RESTART IDENTITY CASCADE")

    def tearDown(self):
        os.environ.pop("ZIVO_URL_IMPORT_PER_HOUR", None)
        os.environ.pop("ZIVO_URL_IMPORT_CONCURRENT", None)
        si.reset_url_rate_limits()

    def test_web_import_metadata_dedupe_and_sha(self):
        calls = []

        def fake_fetch(url, max_chars=190000):
            calls.append(url)
            return ok_web(url=url, site="example.com")

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=fake_fetch):
            first = si.ingest_url_document("https://WWW.Example.com/article/?utm_source=news#top")
            self.assertTrue(first["ok"])
            self.assertTrue(first["created"])
            self.assertFalse(first["deduped"])
            doc = first["document"]
            self.assertEqual(doc["source"], "web")
            self.assertEqual(doc["canonical_url"], "https://example.com/article")
            self.assertEqual(doc["url"], "https://example.com/article")
            self.assertEqual(doc["filename"], "Plant article.txt")
            self.assertEqual(doc["meta"]["source"], "web")
            self.assertEqual(doc["meta"]["site"], "example.com")
            self.assertIn("Photosynthesis", doc["text"])
            self.assertIn("Photosynthesis", doc["preview"])
            # Same canonical URL in another spelling is deduped before any fetch.
            second = si.ingest_url_document("https://example.com/article?utm_campaign=x")
            self.assertTrue(second["ok"])
            self.assertTrue(second["deduped"])
            self.assertFalse(second["created"])
            self.assertEqual(second["document"]["id"], doc["id"])
            self.assertEqual(len(calls), 1)
            # Different URL but identical text dedupes by SHA-256.
            third = si.ingest_url_document("https://example.org/republish")
            self.assertTrue(third["ok"])
            self.assertTrue(third["deduped"])
            self.assertFalse(third["created"])
            self.assertEqual(third["document"]["id"], doc["id"])
            self.assertEqual(len(calls), 2)
        with history_db._connect() as conn:
            rows = conn.execute("SELECT id, canonical_url, url, source FROM documents").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["canonical_url"], "https://example.com/article")
        self.assertEqual(rows[0]["source"], "web")

    def test_redirect_final_url_dedupe(self):
        calls = []

        def fake_fetch(url, max_chars=190000):
            calls.append(url)
            if "short.example" in url:
                return dict(ok_web("Redirect target body with enough unique readable text about rivers and valleys."),
                            url=url, final_url="https://example.com/final-article")
            return ok_web("Redirect target body with enough unique readable text about rivers and valleys.")

        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=fake_fetch):
            first = si.ingest_url_document("https://short.example/go")
            self.assertTrue(first["created"])
            self.assertEqual(first["document"]["canonical_url"], "https://example.com/final-article")
            self.assertEqual(first["document"]["url"], "https://example.com/final-article")
            second = si.ingest_url_document("https://example.com/final-article")
            self.assertTrue(second["deduped"])
            self.assertEqual(len(calls), 1)

    def test_lecture_import_and_collection_validation(self):
        transcript = {
            "video_id": "dQw4w9WgXcQ", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Saturn lecture", "author": "Space Class", "duration_sec": 620,
            "language": "en", "automatic": False, "timed": True, "cues": 2, "truncated": False,
            "text": "[00:00] Saturn is a gas giant.\n[01:05] It has bright rings and moons.",
        }
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(lecture_ingest, "fetch_timed_youtube_transcript", return_value=transcript) as fetch:
            col = history_db.create_document_collection("Astronomy")
            res = si.ingest_url_document("https://youtu.be/dQw4w9WgXcQ?si=x", collection_id=col["id"])
            self.assertTrue(res["created"])
            doc = res["document"]
            self.assertEqual(doc["source"], "lecture")
            self.assertEqual(doc["collection_id"], col["id"])
            self.assertEqual(doc["filename"], "Saturn lecture.txt")
            self.assertEqual(doc["meta"]["duration_sec"], 620)
            self.assertEqual(doc["meta"]["author"], "Space Class")
            self.assertEqual(doc["meta"]["cues"], 2)
            self.assertIn("[00:00]", doc["text"])
            again = si.ingest_url_document("https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share")
            self.assertTrue(again["deduped"])
            self.assertEqual(fetch.call_count, 1)
            with self.assertRaises(ValueError):
                si.ingest_url_document("https://www.youtube.com/watch?v=dQw4w9WgXcQ", collection_id=99999)
            with self.assertRaises(ValueError):
                si.ingest_url_document("https://www.youtube.com/watch?v=dQw4w9WgXcQ", collection_id="bad")

    def test_fetch_failures_and_no_text(self):
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "error": "page had too little readable text (0 chars)"}):
            res = si.ingest_url_document("https://example.com/empty")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], 422)
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": True, "final_url": "https://example.com/x", "text": "   ", "title": "x"}):
            res = si.ingest_url_document("https://example.com/blank")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], 422)
        with self.assertRaises(ValueError):
            si.ingest_url_document("ftp://example.com/x")
        with self.assertRaises(ValueError):
            si.ingest_url_document("https://example.com/x", collection_id=True)

    def test_rate_limits_hourly_and_concurrent(self):
        self.assertEqual(si.url_import_limits(), (20, 2))
        os.environ["ZIVO_URL_IMPORT_PER_HOUR"] = "2"
        os.environ["ZIVO_URL_IMPORT_CONCURRENT"] = "2"
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=lambda url, max_chars=190000: ok_web("Unique text for %s about planets and orbits." % url, title="T", url=url)):
            self.assertTrue(si.ingest_url_document("https://example.com/one")["created"])
            self.assertTrue(si.ingest_url_document("https://example.com/two")["created"])
            with mock.patch.object(web_research, "fetch_url") as fetch:
                with self.assertRaises(si.RateLimitError) as ctx:
                    si.ingest_url_document("https://example.com/three")
                self.assertEqual(ctx.exception.reason, "hourly")
                self.assertGreater(ctx.exception.retry_after, 3000)
                fetch.assert_not_called()
            # Existing document lookup still works without consuming a slot.
            self.assertTrue(si.ingest_url_document("https://example.com/one")["deduped"])
        si.reset_url_rate_limits()
        os.environ["ZIVO_URL_IMPORT_PER_HOUR"] = "10"
        os.environ["ZIVO_URL_IMPORT_CONCURRENT"] = "1"
        entered = threading.Event()
        release = threading.Event()
        results = []

        def slow_fetch(url, max_chars=190000):
            entered.set()
            release.wait(3)
            return ok_web("Slow unique readable text for concurrency checks about oceans and tides.", url=url)

        def worker():
            tenant.activate("public", None)
            with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
                 mock.patch.object(web_research, "fetch_url", side_effect=slow_fetch):
                results.append(si.ingest_url_document("https://example.com/slow"))

        t = threading.Thread(target=worker)
        t.start()
        self.assertTrue(entered.wait(2.0))
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=slow_fetch):
            with self.assertRaises(si.RateLimitError) as ctx2:
                si.ingest_url_document("https://example.com/other")
            self.assertEqual(ctx2.exception.reason, "concurrent")
            self.assertEqual(ctx2.exception.retry_after, 3)
        release.set()
        t.join(4)
        self.assertTrue(results and results[0]["created"])
        self.assertEqual(si.url_rate_snapshot()["active"], 0)
        # After the first fetch completes a new import succeeds.
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=lambda url, max_chars=190000: ok_web("Fresh text for %s about rivers and mountains." % url, title="Fresh", url=url)):
            self.assertTrue(si.ingest_url_document("https://example.com/after")["created"])
        os.environ.pop("ZIVO_URL_IMPORT_PER_HOUR", None)
        os.environ.pop("ZIVO_URL_IMPORT_CONCURRENT", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
