#!/usr/bin/env python3
"""Tests for feature_sources routes, goal binding, citations route, audio upload routes and frontend hooks."""
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"

import audio_ingest
import feature_sources
import history_db
import job_runner
import lecture_ingest
import source_ingest
import tenant
import web_research

ROOT = Path(__file__).resolve().parent


class FakeHandler:
    def __init__(self, path="/", headers=None, body=b""):
        self.path = path
        self.headers = headers or {}
        self.rfile = io.BytesIO(body)
        self.sent = None
        self.calls = []
        self.close_connection = False
        self._send_calls = []

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = (code, body, extra_headers)
        self._send_calls.append((code, body, extra_headers))

    def api_notes_generate(self, data):
        self.calls.append(("notes", data))
        self._send(200, {"ok": True, "note": {"id": 7, "title": "Focused notes", "content": {"title": "Focused notes", "sections": []}}, "seconds": 0.2})

    def api_diagrams_generate(self, data):
        self.calls.append(("diagrams", data))
        self._send(200, {"ok": True, "diagram": {"id": 8, "title": "Focused diagram"}, "seconds": 0.2})


def ok_fetch(url, text="Photosynthesis converts light energy into chemical energy in chloroplasts.", title="Plant energy", site="example.com"):
    return {"ok": True, "url": url, "final_url": url, "title": title, "site": site, "text": text, "chars": len(text), "format": "html"}


class FeatureDbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        os.environ.pop("ZIVO_URL_IMPORT_PER_HOUR", None)
        os.environ.pop("ZIVO_URL_IMPORT_CONCURRENT", None)
        tenant.activate("public", None)
        source_ingest.reset_url_rate_limits()
        audio_ingest.reset_audio_jobs()
        audio_ingest.reset_job_runner_cache()
        try:
            job_runner.reset_for_tests()
        except Exception:
            pass
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, document_collections, goal_spaces, goal_space_collections, doc_citations, chat_sessions, messages, jobs, notes_sheets, diagrams RESTART IDENTITY CASCADE")

    def tearDown(self):
        os.environ.pop("ZIVO_URL_IMPORT_PER_HOUR", None)
        os.environ.pop("ZIVO_URL_IMPORT_CONCURRENT", None)
        source_ingest.reset_url_rate_limits()
        audio_ingest.reset_audio_jobs()
        audio_ingest.reset_job_runner_cache()
        try:
            job_runner.reset_for_tests()
        except Exception:
            pass


class LibrarySearchRouteTests(FeatureDbBase):
    def _seed(self):
        doc = history_db.save_document(
            "bio.txt", "txt", "Photosynthesis converts light energy into chemical energy inside chloroplasts.",
            sha256="1" * 64, source="upload",
        )["document"]
        note = history_db.save_note(
            title="Photosynthesis notes", subtitle="Bio 101", source_kind="text", source_label="Lecture",
            content={"title": "Photosynthesis notes", "subtitle": "Bio 101",
                     "sections": [{"heading": "Light reactions", "points": ["Chloroplasts capture light energy during photosynthesis."]}]},
        )
        diagram = history_db.save_diagram(
            title="Photosynthesis map", diagram_type="flowchart", preset="classic",
            prompt="Show photosynthesis light reactions and the Calvin cycle", source_kind="prompt",
            source_label="Photosynthesis prompt", spec={"meta": {"title": "Photosynthesis map"}, "nodes": []},
        )
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title, message_count) VALUES ('s-lib', 'Biology chat', 1)")
            row = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content) VALUES ('s-lib', 1, 'user', 'Explain how photosynthesis works in plants.') RETURNING id"
            ).fetchone()
        return doc, note, diagram, int(row["id"])

    def test_grouped_search_shape_and_validation(self):
        doc, note, diagram, mid = self._seed()
        h = FakeHandler("/api/library/search?q=photosynthesis")
        self.assertTrue(feature_sources.handle_get(h, "/api/library/search"))
        code, body, _headers = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["q"], "photosynthesis")
        groups = body["groups"]
        self.assertEqual(set(groups.keys()), {"documents", "notes", "diagrams", "chats"})
        for key in groups:
            self.assertIn("hits", groups[key])
            self.assertIn("total", groups[key])
            self.assertGreaterEqual(groups[key]["total"], 1, key)
            self.assertGreaterEqual(len(groups[key]["hits"]), 1, key)
        dhit = groups["documents"]["hits"][0]
        self.assertEqual(set(("type", "id", "title", "snippet", "updated_at")).issubset(dhit.keys()), True)
        self.assertEqual(dhit["type"], "document")
        self.assertEqual(dhit["id"], doc["id"])
        self.assertEqual(dhit["title"], "bio.txt")
        self.assertIn("Photosynthesis", dhit["snippet"])
        nhit = groups["notes"]["hits"][0]
        self.assertEqual(nhit["type"], "note")
        self.assertEqual(nhit["id"], note["id"])
        self.assertEqual(nhit["title"], "Photosynthesis notes")
        self.assertIn("Chloroplasts", nhit["snippet"])
        ghit = groups["diagrams"]["hits"][0]
        self.assertEqual(ghit["type"], "diagram")
        self.assertEqual(ghit["id"], diagram["id"])
        self.assertIn("Calvin cycle", ghit["snippet"])
        chit = groups["chats"]["hits"][0]
        self.assertEqual(chit["type"], "chat")
        self.assertEqual(chit["session_id"], "s-lib")
        self.assertEqual(chit["message_id"], mid)
        self.assertIn("photosynthesis", chit["snippet"].lower())
        self.assertIn("updated_at", chit)
        self.assertNotIn("<script", json.dumps(body))
        # Case-insensitive and limit handling.
        h2 = FakeHandler("/api/library/search?q=PHOTOSYNTHESIS&limit=1")
        self.assertTrue(feature_sources.handle_get(h2, "/api/library/search"))
        self.assertEqual(h2.sent[0], 200)
        self.assertLessEqual(len(h2.sent[1]["groups"]["documents"]["hits"]), 1)
        # No matches is a clean 200 with empty groups.
        h3 = FakeHandler("/api/library/search?q=zzzznotfound")
        self.assertTrue(feature_sources.handle_get(h3, "/api/library/search"))
        self.assertEqual(h3.sent[0], 200)
        self.assertEqual(sum(len(h3.sent[1]["groups"][k]["hits"]) for k in h3.sent[1]["groups"]), 0)

    def test_search_validation_errors(self):
        for path in ("/api/library/search", "/api/library/search?q=a", "/api/library/search?q=%20%20",
                     "/api/library/search?q=ok&limit=0", "/api/library/search?q=ok&limit=abc"):
            h = FakeHandler(path)
            self.assertTrue(feature_sources.handle_get(h, "/api/library/search"))
            self.assertEqual(h.sent[0], 400, path)
            self.assertFalse(h.sent[1]["ok"])
        h = FakeHandler("/api/library/search?q=ok&limit=99")
        self.assertTrue(feature_sources.handle_get(h, "/api/library/search"))
        self.assertIn(h.sent[0], (200, 400))
        self.assertEqual(h.sent[0], 200)

    def test_search_is_tenant_scoped(self):
        tenant.activate("public", None)
        history_db.save_document("public.txt", "txt", "Public photosynthesis notes for everyone.", sha256="2" * 64)
        schema = "u_ws_src_test"
        history_db.ensure_user_schema(schema)
        try:
            tenant.activate(schema, None)
            history_db.save_document("private.txt", "txt", "Private photosynthesis notes for tenant only.", sha256="3" * 64)
            h = FakeHandler("/api/library/search?q=photosynthesis")
            self.assertTrue(feature_sources.handle_get(h, "/api/library/search"))
            docs = h.sent[1]["groups"]["documents"]["hits"]
            self.assertEqual([d["title"] for d in docs], ["private.txt"])
            tenant.activate("public", None)
            h2 = FakeHandler("/api/library/search?q=photosynthesis")
            self.assertTrue(feature_sources.handle_get(h2, "/api/library/search"))
            docs2 = h2.sent[1]["groups"]["documents"]["hits"]
            self.assertEqual([d["title"] for d in docs2], ["public.txt"])
        finally:
            tenant.activate("public", None)
            with history_db._raw_connect("public") as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % schema)
            try:
                history_db._SCHEMA_READY.discard(("postgresql:///zivo_ws_d", schema))
            except Exception:
                pass


class FromUrlRouteTests(FeatureDbBase):
    def test_from_url_validation_success_dedupe_and_errors(self):
        for payload in ("bad", {}, {"url": ""}, {"url": 123}, {"url": "ftp://example.com/x"}, {"url": "http://127.0.0.1/x"}):
            h = FakeHandler("/api/documents/from_url")
            data = payload if isinstance(payload, dict) else payload
            self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", data))
            self.assertEqual(h.sent[0], 400, repr(payload))
            self.assertFalse(h.sent[1]["ok"])
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=lambda url, max_chars=190000: ok_fetch(url)):
            h = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", {"url": "https://www.example.com/plant/?utm_source=x"}))
            self.assertEqual(h.sent[0], 200)
            body = h.sent[1]
            self.assertTrue(body["ok"])
            self.assertTrue(body["created"])
            self.assertFalse(body["deduped"])
            self.assertEqual(body["document"]["source"], "web")
            self.assertEqual(body["document"]["filename"], "Plant energy.txt")
            h2 = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h2, "/api/documents/from_url", {"url": "https://example.com/plant"}))
            self.assertEqual(h2.sent[0], 200)
            self.assertTrue(h2.sent[1]["deduped"])
            self.assertFalse(h2.sent[1]["created"])
            self.assertEqual(h2.sent[1]["document"]["id"], body["document"]["id"])
        # Invalid collection id -> 400.
        h = FakeHandler("/api/documents/from_url")
        self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", {"url": "https://example.com/x", "collection_id": 99999}))
        self.assertEqual(h.sent[0], 400)
        # 422 when the page has no readable text.
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "error": "page had too little readable text (3 chars)"}):
            h = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", {"url": "https://example.com/empty"}))
            self.assertEqual(h.sent[0], 422)
            self.assertEqual(h.sent[1]["error_code"], "no_text")
        # 502 for upstream failures.
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "status": 503, "error": "HTTP 503"}):
            h = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", {"url": "https://example.com/down"}))
            self.assertEqual(h.sent[0], 502)
            self.assertEqual(h.sent[1]["error_code"], "upstream_error")
        # 400 for unsafe redirect target classification from fetch_url.
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", return_value={"ok": False, "error": "unsafe URL: private address"}):
            h = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h, "/api/documents/from_url", {"url": "https://example.com/redir"}))
            self.assertEqual(h.sent[0], 400)

    def test_from_url_rate_limit_429_with_retry_after(self):
        os.environ["ZIVO_URL_IMPORT_PER_HOUR"] = "1"
        with mock.patch.object(web_research, "validate_public_url", side_effect=lambda u: u), \
             mock.patch.object(web_research, "fetch_url", side_effect=lambda url, max_chars=190000: ok_fetch(url, text="Unique page text for %s about rivers and mountains." % url, title="Rate page")):
            h1 = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h1, "/api/documents/from_url", {"url": "https://example.com/r1"}))
            self.assertEqual(h1.sent[0], 200)
            h2 = FakeHandler("/api/documents/from_url")
            self.assertTrue(feature_sources.handle_post_json(h2, "/api/documents/from_url", {"url": "https://example.com/r2"}))
            self.assertEqual(h2.sent[0], 429)
            self.assertTrue(h2.sent[1]["ok"] is False)
            self.assertGreater(h2.sent[1]["retry_after"], 0)
            self.assertEqual(h2.sent[2].get("Retry-After"), str(h2.sent[1]["retry_after"]))

    def test_focus_route_sanitizes_and_focuses_text_source(self):
        long_text = "\n\n".join("Routine filler paragraph %d about office hours and room booking." % i for i in range(700))
        long_text += "\n\nThe unique quasar redshift marker explains how hydrogen emission lines measure distance."
        self.assertGreater(len(long_text), 40000)
        data = {"source_kind": "text", "text": long_text, "focus": "  Quasar \u2014 redshift \x00\x07 " + "x" * 400, "mode": "quick"}
        h = FakeHandler("/api/notes/generate")
        self.assertTrue(feature_sources.handle_post_json(h, "/api/notes/generate", data))
        self.assertEqual(len(h.calls), 1)
        kind, captured = h.calls[0]
        self.assertEqual(kind, "notes")
        self.assertLessEqual(len(captured["focus"]), 300)
        self.assertNotIn("\u2014", captured["focus"])
        self.assertNotIn("\x00", captured["focus"])
        self.assertTrue(captured["focus"].startswith("Quasar - redshift"))
        self.assertNotEqual(captured["text"], long_text)
        self.assertIn("quasar redshift marker", captured["text"])
        self.assertLessEqual(len(captured["text"]), 42000)
        self.assertEqual(h.sent[0], 200)

        # Non-text notes source delegates to the existing handler (returns False) but sanitizes focus.
        data2 = {"source_kind": "document", "document_id": "abc12345", "focus": "Cells \u2014 energy \x01"}
        h2 = FakeHandler("/api/notes/generate")
        self.assertFalse(feature_sources.handle_post_json(h2, "/api/notes/generate", data2))
        self.assertEqual(data2["focus"], "Cells - energy")
        self.assertEqual(h2.calls, [])

        # Diagrams sources are left to the existing handler after sanitizing focus.
        data3 = {"source_kind": "note", "note_id": "5", "focus": "Main flow \u2013 errors"}
        h3 = FakeHandler("/api/diagrams/generate")
        self.assertFalse(feature_sources.handle_post_json(h3, "/api/diagrams/generate", data3))
        self.assertEqual(data3["focus"], "Main flow - errors")

        # Missing focus and non-dict payloads are untouched.
        data4 = {"source_kind": "text", "text": "Short text about cells."}
        h4 = FakeHandler("/api/notes/generate")
        self.assertFalse(feature_sources.handle_post_json(h4, "/api/notes/generate", data4))
        self.assertFalse(feature_sources.handle_post_json(FakeHandler(), "/api/notes/generate", ["bad"]))
        self.assertNotIn("focus", data4)


class GoalRoutesTests(FeatureDbBase):
    def _seed(self):
        g = history_db.create_goal_space("NEET Biology", "Exam prep", "2027-05-01")
        c1 = history_db.create_document_collection("Cell Biology")
        c2 = history_db.create_document_collection("Physics")
        d1 = history_db.save_document("cell.txt", "txt", "Cells are the basic unit of life with organelles.", sha256="4" * 64, collection_id=c1["id"])["document"]
        d2 = history_db.save_document("laws.txt", "txt", "Newton laws describe motion and forces.", sha256="5" * 64, collection_id=c2["id"])["document"]
        d3 = history_db.save_document("unfiled.txt", "txt", "This unfiled document is not in any collection.", sha256="6" * 64)["document"]
        return g, c1, c2, d1, d2, d3

    def test_bind_list_sources_unbind_and_helpers(self):
        g, c1, c2, d1, d2, d3 = self._seed()
        gid = g["id"]
        h = FakeHandler(f"/api/goal_spaces/{gid}/collections")
        self.assertTrue(feature_sources.handle_get(h, f"/api/goal_spaces/{gid}/collections"))
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]["collections"], [])
        # Bind single.
        h = FakeHandler(f"/api/goal_spaces/{gid}/collections")
        self.assertTrue(feature_sources.handle_post_json(h, f"/api/goal_spaces/{gid}/collections", {"collection_id": c1["id"]}))
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(h.sent[1]["collection_ids"], [c1["id"]])
        self.assertEqual(h.sent[1]["bound"], [c1["id"]])
        # Bind duplicate + second via collection_ids.
        h = FakeHandler(f"/api/goal_spaces/{gid}/collections")
        self.assertTrue(feature_sources.handle_post_json(h, f"/api/goal_spaces/{gid}/collections", {"collection_ids": [c1["id"], c2["id"], c2["id"]]}))
        self.assertEqual(h.sent[0], 200)
        self.assertEqual(sorted(h.sent[1]["collection_ids"]), sorted([c1["id"], c2["id"]]))
        # GET collections includes counts.
        h = FakeHandler(f"/api/goal_spaces/{gid}/collections")
        self.assertTrue(feature_sources.handle_get(h, f"/api/goal_spaces/{gid}/collections"))
        cols = h.sent[1]["collections"]
        self.assertEqual({c["name"]: c["document_count"] for c in cols}, {"Cell Biology": 1, "Physics": 1})
        # GET sources ordering newest used first and summaries.
        with mock.patch("time.sleep", return_value=None):
            pass
        history_db.touch_documents([d1["id"]])
        h = FakeHandler(f"/api/goal_spaces/{gid}/sources")
        self.assertTrue(feature_sources.handle_get(h, f"/api/goal_spaces/{gid}/sources"))
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertEqual(body["goal_space_id"], gid)
        self.assertEqual(set(body["document_ids"]), {d1["id"], d2["id"]})
        self.assertNotIn(d3["id"], body["document_ids"])
        self.assertEqual([d["id"] for d in body["documents"]], body["document_ids"])
        self.assertNotIn("text", body["documents"][0])
        self.assertEqual(feature_sources.goal_document_ids(gid, [d1["id"]]), [d2["id"]])
        self.assertEqual(feature_sources.goal_document_ids(gid, None, limit=1), body["document_ids"][:1])
        self.assertEqual(source_ingest.goal_document_ids(gid, [d2["id"]]), [d1["id"]])
        # Unbind.
        h = FakeHandler(f"/api/goal_spaces/{gid}/collections/{c1['id']}")
        self.assertTrue(feature_sources.handle_delete(h, f"/api/goal_spaces/{gid}/collections/{c1['id']}"))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["removed"])
        self.assertEqual(h.sent[1]["collection_ids"], [c2["id"]])
        self.assertEqual(feature_sources.goal_document_ids(gid), [d2["id"]])
        h2 = FakeHandler(f"/api/goal_spaces/{gid}/collections/{c1['id']}")
        self.assertTrue(feature_sources.handle_delete(h2, f"/api/goal_spaces/{gid}/collections/{c1['id']}"))
        self.assertFalse(h2.sent[1]["removed"])
        # Binding a collection from another goal still allowed; deleting goal cascades.
        self.assertEqual(history_db.list_document_collections()[0]["document_count"], 1)

    def test_goal_route_errors_and_validation(self):
        g, c1, c2, d1, d2, d3 = self._seed()
        gid = g["id"]
        # Missing goal -> 404.
        for method, path in (("get", "/api/goal_spaces/99999/collections"), ("get", "/api/goal_spaces/99999/sources")):
            h = FakeHandler(path)
            self.assertTrue(getattr(feature_sources, "handle_" + method)(h, path))
            self.assertEqual(h.sent[0], 404)
        h = FakeHandler("/api/goal_spaces/99999/collections")
        self.assertTrue(feature_sources.handle_post_json(h, "/api/goal_spaces/99999/collections", {"collection_id": c1["id"]}))
        self.assertEqual(h.sent[0], 404)
        h = FakeHandler("/api/goal_spaces/99999/collections/1")
        self.assertTrue(feature_sources.handle_delete(h, "/api/goal_spaces/99999/collections/1"))
        self.assertEqual(h.sent[0], 404)
        # Bad payloads.
        for payload in (None, "x", {}, {"collection_id": "abc"}, {"collection_id": True}, {"collection_id": 0},
                        {"collection_id": 999999}, {"collection_ids": "1"}, {"collection_ids": []}):
            h = FakeHandler(f"/api/goal_spaces/{gid}/collections")
            self.assertTrue(feature_sources.handle_post_json(h, f"/api/goal_spaces/{gid}/collections", payload))
            self.assertIn(h.sent[0], (400, 404), repr(payload))
            self.assertFalse(h.sent[1]["ok"])
        h = FakeHandler("/api/goal_spaces/1/other")
        self.assertFalse(feature_sources.handle_get(h, "/api/goal_spaces/1/other"))
        self.assertFalse(feature_sources.handle_delete(FakeHandler(), "/api/goal_spaces/1/other"))


class CitationsRouteTests(FeatureDbBase):
    def test_message_citations_get_route(self):
        doc = history_db.save_document("bio.txt", "txt", "Cells are the basic unit of life.", sha256="7" * 64)["document"]
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('s-cite', 'Cite route')")
            mid = int(conn.execute("INSERT INTO messages (session_id, turn_index, role, content) VALUES ('s-cite', 1, 'assistant', 'Reply') RETURNING id").fetchone()["id"])
        saved = source_ingest.save_citations(mid, "s-cite", [{
            "document_id": doc["id"], "passage_index": 1, "page": 1, "section": "Cells",
            "quote": "Cells are the basic unit of life.", "token": "[S1:P1]",
        }])
        self.assertEqual(len(saved), 1)
        h = FakeHandler(f"/api/messages/{mid}/citations")
        self.assertTrue(feature_sources.handle_get(h, f"/api/messages/{mid}/citations"))
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["ok"])
        self.assertEqual(h.sent[1]["message_id"], mid)
        self.assertEqual(len(h.sent[1]["citations"]), 1)
        self.assertEqual(h.sent[1]["citations"][0]["token"], "[S1:P1]")
        h2 = FakeHandler("/api/messages/99999/citations")
        self.assertTrue(feature_sources.handle_get(h2, "/api/messages/99999/citations"))
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(h2.sent[1]["citations"], [])
        self.assertFalse(feature_sources.handle_get(FakeHandler(), "/api/messages/abc/citations"))


class AudioRouteTests(FeatureDbBase):
    def _fake_audio_handler(self, body, filename="lecture.wav", mime="audio/wav", headers=None):
        q = "/api/upload?filename=" + __import__("urllib.parse").parse.quote(filename) + "&mime=" + __import__("urllib.parse").parse.quote(mime)
        hdrs = {"Content-Length": str(len(body)), "Content-Type": mime}
        if headers:
            hdrs.update(headers)
        return FakeHandler(q, headers=hdrs, body=body)

    def test_audio_raw_upload_queued_non_audio_falls_through_and_errors(self):
        body = b"RIFFfake audio payload for transcription"
        captured = {}

        def fake_enqueue(input_path, filename, mime="", **kwargs):
            captured["path"] = input_path
            captured["filename"] = filename
            captured["mime"] = mime
            captured["kwargs"] = kwargs
            captured["bytes"] = Path(input_path).read_bytes()
            return {"ok": True, "id": "a" * 32, "job_id": "a" * 32, "status": "queued", "job": {"id": "a" * 32, "status": "pending"}}

        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "enqueue_audio_job", side_effect=fake_enqueue):
            h = self._fake_audio_handler(body)
            self.assertTrue(feature_sources.handle_post_raw(h, "/api/upload"))
        self.assertEqual(h.sent[0], 202)
        resp = h.sent[1]
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["id"], "a" * 32)
        self.assertEqual(resp["job_id"], "a" * 32)
        self.assertEqual(resp["status"], "queued")
        self.assertEqual(captured["filename"], "lecture.wav")
        self.assertEqual(captured["mime"], "audio/wav")
        self.assertEqual(captured["bytes"], body)
        self.assertEqual(captured["kwargs"]["raw_sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(captured["kwargs"]["size_bytes"], len(body))
        try:
            os.remove(captured["path"])
        except OSError:
            pass

        # Non-audio uploads return False and do not consume the body.
        h_non = self._fake_audio_handler(b"plain notes", filename="notes.txt", mime="text/plain")
        self.assertFalse(feature_sources.handle_post_raw(h_non, "/api/upload"))
        self.assertEqual(h_non.rfile.tell(), 0)
        self.assertFalse(feature_sources.handle_post_raw(FakeHandler("/api/other?filename=a.mp3&mime=audio/mpeg"), "/api/other"))

        # Missing ffmpeg or API key -> readable 503 and connection closes.
        with mock.patch.object(audio_ingest, "audio_availability_error", return_value="Audio transcription is unavailable right now because ffmpeg is not installed on this server."), \
             mock.patch.object(audio_ingest, "enqueue_audio_job") as enq:
            h503 = self._fake_audio_handler(body)
            self.assertTrue(feature_sources.handle_post_raw(h503, "/api/upload"))
            self.assertEqual(h503.sent[0], 503)
            self.assertIn("ffmpeg", h503.sent[1]["error"])
            self.assertEqual(h503.sent[1]["error_code"], "audio_unavailable")
            self.assertTrue(h503.close_connection)
            enq.assert_not_called()

        # Too large -> 413; empty -> 400.
        with mock.patch.object(audio_ingest, "max_upload_bytes", return_value=5):
            h413 = self._fake_audio_handler(body)
            self.assertTrue(feature_sources.handle_post_raw(h413, "/api/upload"))
            self.assertEqual(h413.sent[0], 413)
            self.assertEqual(h413.sent[1]["error_code"], "too_large")
        h400 = self._fake_audio_handler(b"")
        self.assertTrue(feature_sources.handle_post_raw(h400, "/api/upload"))
        self.assertEqual(h400.sent[0], 400)

        # Busy -> 429 with Retry-After and temp cleanup.
        seen = {}
        def busy_enqueue(input_path, filename, mime="", **kwargs):
            seen["path"] = input_path
            raise audio_ingest.AudioBusyError("An audio transcription is already running in this workspace.")

        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "enqueue_audio_job", side_effect=busy_enqueue):
            h429 = self._fake_audio_handler(body)
            self.assertTrue(feature_sources.handle_post_raw(h429, "/api/upload"))
        self.assertEqual(h429.sent[0], 429)
        self.assertEqual(h429.sent[2].get("Retry-After"), "3")
        self.assertFalse(os.path.exists(seen["path"]))

    def test_audio_raw_dedupe_by_sha_and_json_upload(self):
        body = b"RIFF duplicate audio bytes"
        sha = hashlib.sha256(body).hexdigest()
        doc = history_db.save_document("existing.txt", "txt", "Existing transcript text.", sha256=sha, meta={"source": "audio", "duration_sec": 12}, source="audio")["document"]
        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "enqueue_audio_job") as enq:
            h = self._fake_audio_handler(body)
            self.assertTrue(feature_sources.handle_post_raw(h, "/api/upload"))
            self.assertEqual(h.sent[0], 200)
            self.assertEqual(h.sent[1]["document_id"], doc["id"])
            self.assertEqual(h.sent[1]["id"], doc["id"])
            self.assertTrue(h.sent[1]["deduped"])
            self.assertEqual(h.sent[1]["status"], "ready")
            enq.assert_not_called()
        # JSON base64 audio upload returns 202 queued; non-audio JSON returns False.
        b64 = base64.b64encode(b"fake mp3 bytes").decode("ascii")
        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "enqueue_audio_job", return_value={"ok": True, "id": "b" * 32, "job_id": "b" * 32, "status": "queued", "job": {"id": "b" * 32}}):
            hj = FakeHandler("/api/upload")
            self.assertTrue(feature_sources.handle_post_json(hj, "/api/upload", {"filename": "memo.mp3", "mime": "audio/mpeg", "b64": b64}))
            self.assertEqual(hj.sent[0], 202)
            self.assertEqual(hj.sent[1]["job_id"], "b" * 32)
        h_non = FakeHandler("/api/upload")
        self.assertFalse(feature_sources.handle_post_json(h_non, "/api/upload", {"filename": "notes.txt", "mime": "text/plain", "b64": base64.b64encode(b"hi").decode()}))
        # Bad base64 for audio -> 400.
        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""):
            hbad = FakeHandler("/api/upload")
            self.assertTrue(feature_sources.handle_post_json(hbad, "/api/upload", {"filename": "x.wav", "mime": "audio/wav", "b64": "!!!not base64***"}))
            self.assertEqual(hbad.sent[0], 400)

    def test_job_cancel_route_pending_cleans_temp_and_is_tenant_scoped(self):
        td = __import__("tempfile").mkdtemp(prefix="zivo_audio_route_")
        try:
            path = os.path.join(td, "pending.wav")
            with open(path, "wb") as fh:
                fh.write(b"RIFF pending audio")
            job_runner.pause_for_tests()
            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""):
                queued = audio_ingest.enqueue_audio_job(path, "pending.wav", "audio/wav", raw_sha256="e" * 64)
            jid = queued["job_id"]
            self.assertTrue(os.path.exists(path))
            h = FakeHandler(f"/api/ingest/jobs/{jid}/cancel")
            self.assertTrue(feature_sources.handle_post_json(h, f"/api/ingest/jobs/{jid}/cancel", {}))
            self.assertEqual(h.sent[0], 200)
            self.assertTrue(h.sent[1]["ok"])
            self.assertEqual(h.sent[1]["status"], "cancelled")
            self.assertTrue(h.sent[1]["cancelled"])
            self.assertFalse(os.path.exists(path))
            # Idempotent cancel still returns 200.
            h2 = FakeHandler(f"/api/ingest/jobs/{jid}/cancel")
            self.assertTrue(feature_sources.handle_post_json(h2, f"/api/ingest/jobs/{jid}/cancel", {}))
            self.assertEqual(h2.sent[0], 200)
            # Status route reports cancelled.
            hs = FakeHandler(f"/api/ingest/jobs/{jid}")
            self.assertTrue(feature_sources.handle_get(hs, f"/api/ingest/jobs/{jid}"))
            self.assertEqual(hs.sent[0], 200)
            self.assertEqual(hs.sent[1]["status"], "cancelled")
            # Unknown id -> 404.
            h404 = FakeHandler("/api/ingest/jobs/" + "f" * 32 + "/cancel")
            self.assertTrue(feature_sources.handle_post_json(h404, "/api/ingest/jobs/" + "f" * 32 + "/cancel", {}))
            self.assertEqual(h404.sent[0], 404)
        finally:
            job_runner.resume_for_tests()
            shutil.rmtree(td, ignore_errors=True)


class FrontendSourcesFeatureTests(unittest.TestCase):
    def test_sources_js_contract_and_syntax(self):
        js = (ROOT / "web" / "features" / "sources.js").read_text(encoding="utf-8")
        for needle in (
            "/api/documents/from_url", "/api/library/search", "/api/goal_spaces/", "/api/ingest/jobs/",
            "/cancel", "zsAddLinkPanel", "zsAddLinkUrl", "zsAddLinkCollection", "zsLibPanel",
            "exclude_goal_document_ids", "inherit_goal_sources", "From goal", "zs-goal-chip",
            "Open original", "noopener noreferrer", "zs-source-badge", "zs-doc-search",
            "ZivoDocs.syncGoalSources", "syncGoalSources", "renderSourcesPage", "renderDocPreview",
            "renderCmdk", "renderComposerDocs", "openLibraryHit", "zs-status",
        ):
            self.assertIn(needle, js, needle)
        self.assertNotIn("innerHTML", js)
        self.assertIn("textContent", js)
        for dash in ("\u2014", "\u2013"):
            self.assertNotIn(dash, js)
        node = shutil.which("node")
        if node:
            proc = subprocess.run([node, "--check", str(ROOT / "web" / "features" / "sources.js")], capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_notes_diagrams_upload_frontend_hooks_and_syntax(self):
        notes = (ROOT / "web" / "notes.js").read_text(encoding="utf-8")
        diagrams = (ROOT / "web" / "diagrams.js").read_text(encoding="utf-8")
        upload = (ROOT / "web" / "upload.js").read_text(encoding="utf-8")
        self.assertIn("nsFocusInput", notes)
        self.assertIn("state.draftSource.focus", notes)
        self.assertIn("payload.focus", notes)
        self.assertIn("dgFocusInput", diagrams)
        self.assertIn("state.draft.focus", diagrams)
        self.assertIn("payload.focus", diagrams)
        for needle in ("pptx", "xlsx", "epub", "mp3", "m4a", "wav", "webm", "ogg", "AUDIO_EXTENSIONS", "/api/ingest/jobs/"):
            self.assertIn(needle, upload, needle)
        self.assertIn("pollAudioJob", upload)
        node = shutil.which("node")
        if node:
            for rel in ("web/notes.js", "web/diagrams.js", "web/upload.js"):
                proc = subprocess.run([node, "--check", str(ROOT / rel)], capture_output=True, text=True, timeout=20)
                self.assertEqual(proc.returncode, 0, rel + ": " + proc.stderr)

    def test_new_python_files_have_no_long_dashes(self):
        for rel in ("source_ingest.py", "audio_ingest.py", "feature_sources.py",
                    "web/features/sources.js", "test_source_ingest.py", "test_doc_citations.py",
                    "test_audio_ingest.py", "test_sources_features.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, rel)
            self.assertNotIn("\u2013", text, rel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
