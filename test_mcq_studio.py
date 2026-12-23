#!/usr/bin/env python3
"""Tests for MCQ Studio core: profiles, formats, capacity, content map, persistence, API/job flow."""
import hashlib
import io
import json
import os
import time
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_ws_i")

import content_map
import exam_profiles
import feature_mcq
import history_db
import job_runner
import mcq_formats
import mcq_jobs
import mcq_studio
import sharing
import tenant
import tutor_harness


ROOT = Path(__file__).resolve().parent
GOOD_QUOTE = "Photosynthesis converts light energy into chemical energy in chloroplasts."
GOOD_TEXT = "[Page 1]\n" + (GOOD_QUOTE + " Mitochondria produce ATP through cellular respiration. "
                            "Cells are the basic unit of life and all living things are made of cells. ") * 30


def _reply(count=2, option_count=4):
    items = []
    questions = [
        ("What does photosynthesis convert light energy into?", {"question": "What does photosynthesis convert light energy into?", "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy", "Thermal energy"], "answer": 0, "explanation": "The source says photosynthesis converts light energy into chemical energy, while the other options are wrong."}),
        ("Which organelle produces ATP?", {"question": "Which organelle produces ATP through cellular respiration?", "options": ["Chloroplast", "Mitochondria", "Nucleus", "Ribosome", "Golgi body"], "answer": 1, "explanation": "The source states mitochondria produce ATP through cellular respiration, not the other options."}),
        ("What is the basic unit of life?", {"question": "What is described as the basic unit of life?", "options": ["The cell", "The atom", "The organ", "The tissue", "The molecule"], "answer": 0, "explanation": "The source says cells are the basic unit of life, so the other options are wrong."}),
    ]
    for i in range(max(1, min(int(count), len(questions)))):
        q = dict(questions[i][1])
        q["options"] = list(q["options"])[:int(option_count)]
        q["concept_id"] = "c%d" % (i + 1)
        q["topic"] = "Biology"
        q["difficulty"] = "medium"
        q["question_format"] = "single_best"
        q["cognitive_level"] = "recall"
        q["source_quote"] = GOOD_QUOTE if i < 2 else "Cells are the basic unit of life"
        items.append(q)
    return json.dumps({"concepts": [{"id": "c1", "label": "photosynthesis"}, {"id": "c2", "label": "respiration"}], "items": items})


class FakeHandler:
    def __init__(self, path, body=None, headers=None):
        self.path = path
        self.headers = dict(headers or {})
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        self.headers.setdefault("Content-Length", str(len(raw)))
        self.rfile = io.BytesIO(raw)
        self.sent = []
        self.close_connection = False

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent.append({"code": code, "body": body, "headers": extra_headers or {}})


class MCQStudioFrontendTests(unittest.TestCase):
    def test_map_next_button_tracks_selection_and_zero_item_result_offers_resume(self):
        src = (ROOT / "web" / "features" / "mcq_studio.js").read_text(encoding="utf-8")
        self.assertIn("if (next) next.disabled = !!S.analysisStale || selectedCount() < 1;", src)
        self.assertIn("S.selectedUnits[did][sid] = cb.checked; updateSummary();", src)
        self.assertIn("if (pid && status !== 'ready') {", src)
        self.assertNotIn("if (pid && saved > 0 && status !== 'ready') {", src)


class PureCoreTests(unittest.TestCase):
    def test_profiles_and_formats(self):
        profiles = exam_profiles.catalog()
        self.assertGreaterEqual(len(profiles), 18)
        ids = {p["id"] for p in profiles}
        for needed in ("upsc-cse-prelims", "neet-ug", "jee-main", "banking-po-prelims", "school-9-10", "custom"):
            self.assertIn(needed, ids)
        banking = exam_profiles.load_profile("banking-po-prelims")
        self.assertEqual(banking["options_count"], 5)
        self.assertEqual(len(banking["digest"]), 64)
        with self.assertRaises(exam_profiles.ProfileError):
            exam_profiles.load_profile("does-not-exist")
        clean, err = mcq_formats.validate_item(
            {"question": "Q?", "options": ["A", "B", "C", "D", "E"], "answer": "E", "explanation": "Because."},
            "single_best", option_count=5)
        self.assertIsNone(err)
        self.assertEqual(clean["answer"], 4)
        bad, err = mcq_formats.validate_item(
            {"question": "Q?", "options": ["A", "B", "C", "D"], "answer": 0, "explanation": "x"},
            "multi_select")
        self.assertIsNone(bad)
        self.assertEqual(err, "format_disabled")

    def test_capacity_and_allocation(self):
        prof = exam_profiles.load_profile("neet-ug")
        chunks = [{"chunk_id": "c1", "text": "word " * 10000, "kind": "prose"}]
        cap = mcq_studio.estimate_capacity(chunks, prof)
        self.assertAlmostEqual(cap["raw"], 62.5, places=1)
        self.assertEqual(cap["plan"], 46)
        self.assertEqual(cap["target"], 46)
        tiny = mcq_studio.estimate_capacity([{"chunk_id": "c1", "text": "tiny text", "kind": "prose"}], prof)
        self.assertEqual(tiny["target"], 0)
        counts = mcq_studio.allocate_counts(chunks, 10)
        self.assertEqual(sum(counts), 10)
        batches = mcq_studio.build_batches(chunks, prof, [13])
        self.assertEqual([b["target"] for b in batches], [7, 6])
        self.assertEqual(sum(b["target"] for b in batches), 13)
        self.assertEqual(len(mcq_studio.blueprint_targets(prof, 10)["formats"]), 2)
        self.assertEqual(sum(mcq_studio.blueprint_targets(prof, 10)["formats"].values()), 10)

    def test_prompt_parse_grounding_and_selection(self):
        prof = exam_profiles.load_profile("custom")
        chunk = {"chunk_id": "c0001", "document_id": "d1", "filename": "bio.pdf",
                 "text": GOOD_TEXT, "kind": "prose",
                 "primary_locator": {"kind": "page", "page": 1, "label": "Page 1"},
                 "provenance": [{"unit_id": "page:1", "label": "Page 1", "locator": {"kind": "page", "page": 1}}]}
        prompt = mcq_studio.build_chunk_prompt(chunk, prof, 2, nonce="nonce123")
        self.assertIn("nonce123", prompt)
        self.assertIn("SOURCE", prompt)
        parsed = mcq_studio.parse_chunk_reply(_reply(2), chunk, prof)
        self.assertEqual(len(parsed["items"]), 2)
        self.assertEqual(parsed["dropped"], 0)
        self.assertEqual(parsed["items"][0]["provenance"]["page"], 1)
        # Ungrounded quote is rejected.
        bad = json.loads(_reply(1))
        bad["items"][0]["source_quote"] = "A sentence that is not in the source at all."
        bad_res = mcq_studio.parse_chunk_reply(json.dumps(bad), chunk, prof)
        self.assertEqual(bad_res["items"], [])
        self.assertIn("ungrounded_quote", bad_res["errors"])
        # Duplicate/near duplicate candidates dedupe and answer positions balance.
        dup = json.loads(_reply(2))["items"]
        dup.append(json.loads(json.dumps(dup[0])))
        sel = mcq_studio.select_items(parsed["items"] + parsed["items"], 2, prof, seed="test")
        self.assertEqual(len(sel["items"]), 2)
        self.assertEqual(sum(sel["report"]["answer_distribution"].values()), 2)
        self.assertLessEqual(max(sel["report"]["answer_distribution"].values()), 1)


class ContentMapTests(unittest.TestCase):
    def test_pdf_pages_scope_and_chunks_are_exact_slices(self):
        text = ("Intro\n[Page 1]\n" + (GOOD_QUOTE + " Extra detail about cells and energy. ") * 20
                + "\n[Page 2]\n" + ("Mitochondria produce ATP through cellular respiration. " * 20))
        doc = {"id": "d1", "filename": "bio.pdf", "format": "pdf", "source": "upload", "text": text,
               "meta": {"pages": 3}, "truncated": False}
        cm = content_map.build_content_map(doc)
        self.assertEqual(cm["primary_axis"], "pages")
        self.assertEqual(cm["status"], "partial")
        self.assertIn(3, cm["coverage"]["missing_pages"])
        self.assertEqual([u["locator"].get("page") for u in cm["units"] if u["kind"] == "page"], [1, 2])
        res = content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[1, 2]]}]}]})
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(len(res["chunks"]), 1)
        for ch in res["chunks"]:
            self.assertEqual(ch["text"], text[ch["char_start"]:ch["char_end"]])
            self.assertLessEqual(len(ch["text"]), content_map.DEFAULT_MAX_CHARS)
        with self.assertRaises(content_map.ScopeError) as ctx:
            content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[3, 3]]}]}]})
        self.assertEqual(ctx.exception.code, "scope_unavailable")
        partial = content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[2, 3]]}]}], "allow_partial": True})
        self.assertEqual(partial["status"], "partial")
        self.assertIn("not_mapped", [i.get("code") for i in partial["issues"]])

    def test_marker_collisions_and_focus(self):
        txt = "Chapter notes mention [Page 99] literally inside the paragraph.\n" + (GOOD_QUOTE + " ") * 20
        doc = {"id": "t1", "filename": "notes.txt", "format": "txt", "source": "upload", "text": txt, "meta": {}}
        cm = content_map.build_content_map(doc)
        self.assertEqual(len(cm["units"]), 1)
        self.assertEqual(cm["units"][0]["kind"], "chunk")
        res = content_map.resolve_scope([doc], {"document_ids": ["t1"], "focus": "chloroplasts"})
        self.assertEqual(res["focus"]["status"], "matched")
        res2 = content_map.resolve_scope([doc], {"document_ids": ["t1"], "focus": "zzzznotfound"})
        self.assertEqual(res2["focus"]["status"], "no_match")
        self.assertIn("focus_no_match", [i.get("code") for i in res2["issues"]])

    def test_timestamp_and_slide_units(self):
        ttxt = "[00:00] Intro about cells and energy.\n[01:00] More about chloroplasts and ATP.\n[06:00] Next window about mitochondria.\n"
        tdoc = {"id": "a1", "filename": "lecture.txt", "format": "txt", "source": "audio", "text": ttxt, "meta": {}}
        tcm = content_map.build_content_map(tdoc)
        self.assertEqual(tcm["primary_axis"], "time")
        self.assertEqual(len([u for u in tcm["units"] if u["kind"] == "timestamp"]), 2)
        stxt = "[Slide 1]\nCells are basic units.\n[Slide 3]\nMitochondria make ATP.\n"
        sdoc = {"id": "s1", "filename": "deck.pptx", "format": "pptx", "source": "upload", "text": stxt, "meta": {}}
        scm = content_map.build_content_map(sdoc)
        self.assertEqual(scm["primary_axis"], "slides")
        self.assertEqual([u["locator"]["slide"] for u in scm["units"]], [1, 3])


class MCQIntegrationTests(unittest.TestCase):
    def setUp(self):
        job_runner.reset_for_tests()
        self.schema = "u_mcq_" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
            conn.commit()
        tokens = tenant.activate(self.schema, None)
        try:
            history_db.ensure_user_schema(self.schema)
            self._saved = history_db.save_document(
                "bio.pdf", "pdf", GOOD_TEXT, sha256=hashlib.sha256(GOOD_TEXT.encode()).hexdigest(),
                bytes_len=len(GOOD_TEXT), mime="application/pdf", meta={"pages": 1})
            self.doc_id = self._saved["document"]["id"]
        finally:
            tenant.reset(tokens)
        self._orig_run = tutor_harness.run_mcq_chunk
        self._orig_avail = tutor_harness.pi_mcq_available
        self.calls = []

        def fake_run(prompt, thinking=None, timeout=None, cancel_event=None, **kw):
            self.calls.append(prompt)
            # Return enough items for the requested target and option count encoded in the prompt.
            want = 1
            opt_count = 4
            for line in prompt.splitlines():
                if line.startswith("TASK: Write up to "):
                    try:
                        want = int(line.split("up to ")[1].split()[0])
                    except Exception:
                        want = 1
                elif line.startswith("OPTION COUNT: exactly "):
                    try:
                        opt_count = int(line.split("exactly ")[1].split()[0])
                    except Exception:
                        opt_count = 4
            return {"text": _reply(max(1, min(3, want)), option_count=opt_count), "seconds": 0.02,
                    "usage": {"input": 100, "output": 60, "cost": {"total": 0.001}}}

        tutor_harness.run_mcq_chunk = fake_run
        tutor_harness.pi_mcq_available = lambda: True
        job_runner.reset_for_tests()
        mcq_jobs.ensure_handlers()
        tokens = tenant.activate(self.schema, None)
        try:
            history_db.ensure_user_schema(self.schema)
        finally:
            tenant.reset(tokens)

    def tearDown(self):
        job_runner.reset_for_tests()
        tutor_harness.run_mcq_chunk = self._orig_run
        tutor_harness.pi_mcq_available = self._orig_avail
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
            conn.commit()
        history_db._SCHEMA_READY.discard((history_db.database_url(), self.schema))
        try:
            tenant.activate("public", None)
        except Exception:
            pass

    def _as_scoped(self, fn):
        tokens = tenant.activate(self.schema, None)
        try:
            return fn()
        finally:
            tenant.reset(tokens)

    def _wait_job(self, job_id, timeout=8.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            def _get():
                h = FakeHandler("/api/mcq/jobs/" + job_id)
                self.assertTrue(feature_mcq.handle_get(h, "/api/mcq/jobs/" + job_id))
                return h.sent[0]
            sent = self._as_scoped(_get)
            last = sent
            if sent["code"] == 200:
                job = sent["body"]["job"]
                if job["status"] in ("ready", "failed", "cancelled"):
                    return sent["body"]
            time.sleep(0.05)
        self.fail("job did not finish: %r" % (last,))

    def test_analyze_create_run_idempotency_and_pack(self):
        def analyze_call():
            h = FakeHandler("/api/mcq/analyze", {"document_ids": [self.doc_id]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/analyze"))
            return h.sent[0]
        sent = self._as_scoped(analyze_call)
        self.assertEqual(sent["code"], 200, sent)
        body = sent["body"]
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["sources"]), 1)
        self.assertEqual(body["sources"][0]["document_id"], self.doc_id)
        self.assertGreaterEqual(len(body["sources"][0]["sections"]), 1)
        self.assertTrue(any(p["id"] == "neet-ug" for p in body["profiles"]))

        req_body = {
            "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
            "profile_id": "neet-ug", "difficulty": "standard",
            "count": {"mode": "fixed", "n": 2}, "title": "Bio pack", "topic": "Biology",
            "client_request_id": "mcq-test-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", req_body, {"Idempotency-Key": req_body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        d = created["body"]
        self.assertTrue(d["ok"]); self.assertFalse(d["replayed"])
        job_id = d["job"]["id"]; pack_id = d["pack"]["id"]
        self.assertEqual(d["plan"]["target"], 2)
        final = self._wait_job(job_id)
        self.assertEqual(final["job"]["status"], "ready", final)
        self.assertEqual(final["job"]["result"]["saved"], 2)
        self.assertEqual(final["pack"]["item_count"], 2)
        self.assertGreaterEqual(len(self.calls), 1)
        # Replay same request key returns the same pack/job without a new job.
        replay = self._as_scoped(create_call)
        self.assertEqual(replay["code"], 202)
        self.assertTrue(replay["body"]["replayed"])
        self.assertEqual(replay["body"]["pack"]["id"], pack_id)
        self.assertEqual(replay["body"]["job"]["id"], job_id)
        def check_pack():
            pack = history_db.get_quiz_pack(pack_id, include_items=True)
            return pack
        pack = self._as_scoped(check_pack)
        self.assertEqual(pack["status"], "ready")
        self.assertEqual(len(pack["items"]), 2)
        self.assertEqual(pack["items"][0]["provenance"].get("page"), 1)
        self.assertTrue(pack["items"][0]["provenance"].get("source_quote"))
        def bank_call():
            return history_db.list_question_bank(kind="quiz", pack_id=pack_id)
        bank = self._as_scoped(bank_call)
        self.assertEqual(bank["total"], 2)
        def export_call():
            return sharing.export_quiz_pack(pack_id)
        exported = self._as_scoped(export_call)
        self.assertTrue(exported.get("bulk"))
        self.assertEqual(len(exported["items"]), 2)
        # Content-map endpoint returns the stored map.
        def cm_call():
            h = FakeHandler("/api/documents/%s/content-map" % self.doc_id)
            self.assertTrue(feature_mcq.handle_get(h, "/api/documents/%s/content-map" % self.doc_id))
            return h.sent[0]
        cm_sent = self._as_scoped(cm_call)
        self.assertEqual(cm_sent["code"], 200)
        self.assertEqual(cm_sent["body"]["content_map"]["primary_axis"], "pages")

    def test_cancel_pending_and_resume(self):
        job_runner.pause_for_tests()
        body = {
            "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
            "profile_id": "custom", "count": {"mode": "fixed", "n": 1},
            "client_request_id": "mcq-cancel-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", body, {"Idempotency-Key": body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        job_id = created["body"]["job"]["id"]; pack_id = created["body"]["pack"]["id"]
        def cancel_call():
            h = FakeHandler("/api/mcq/jobs/%s/cancel" % job_id, {})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs/%s/cancel" % job_id))
            return h.sent[0]
        cancelled = self._as_scoped(cancel_call)
        self.assertEqual(cancelled["code"], 200, cancelled)
        self.assertEqual(cancelled["body"]["status"], "cancelled")
        self.assertEqual(cancelled["body"]["pack"]["status"], "cancelled")
        def resume_call():
            h = FakeHandler("/api/mcq/packs/%d/resume" % pack_id, {})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/packs/%d/resume" % pack_id))
            return h.sent[0]
        job_runner.resume_for_tests()
        resumed = self._as_scoped(resume_call)
        self.assertEqual(resumed["code"], 202, resumed)
        self.assertEqual(resumed["body"]["pack"]["mcq"]["run_seq"], 2)
        final = self._wait_job(resumed["body"]["job"]["id"])
        self.assertEqual(final["job"]["status"], "ready", final)
        self.assertEqual(final["pack"]["item_count"], 1)

    def test_pasted_text_and_banking_five_options(self):
        body = {
            "scope": {"documents": [{"document_id": "text", "select": [{"kind": "all"}]}],
                      "text": GOOD_TEXT},
            "profile_id": "banking-po-prelims", "count": {"mode": "fixed", "n": 1},
            "client_request_id": "mcq-text-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", body, {"Idempotency-Key": body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        job_id = created["body"]["job"]["id"]
        final = self._wait_job(job_id)
        self.assertEqual(final["job"]["status"], "ready", final)
        pack_id = created["body"]["pack"]["id"]
        def load_pack():
            return history_db.get_quiz_pack(pack_id, include_items=True)
        pack = self._as_scoped(load_pack)
        self.assertEqual(len(pack["items"][0]["options"]), 5)

    def test_reconcile_requeues_mcq_and_skips_live_lease(self):
        old_job = uuid.uuid4().hex
        live_job = uuid.uuid4().hex
        def seed():
            with history_db._raw_connect(self.schema) as conn:
                conn.execute(
                    "INSERT INTO jobs (id, kind, status, priority, progress, payload, error, cancel_requested, "
                    "attempts, max_attempts, owner_boot, stage, detail, created_at, updated_at, started_at) "
                    "VALUES (%s, 'mcq_generate', 'running', -10, 40, '{\"pack_id\": 99}'::jsonb, '', FALSE, 1, 3, "
                    "'oldboot', 'writing_batch', '{\"saved\": 2}'::jsonb, now(), now(), now())",
                    (old_job,),
                )
                conn.execute(
                    "INSERT INTO jobs (id, kind, status, priority, progress, payload, error, cancel_requested, "
                    "attempts, max_attempts, owner_boot, lease_owner, lease_expires_at, created_at, updated_at, started_at) "
                    "VALUES (%s, 'mcq_generate', 'running', -10, 40, '{\"pack_id\": 98}'::jsonb, '', FALSE, 1, 3, "
                    "'liveboot', 'liveboot', now() + interval '5 minutes', now(), now(), now())",
                    (live_job,),
                )
                conn.commit()
        self._as_scoped(seed)
        res = job_runner.reconcile_on_startup()
        self.assertGreaterEqual(res.get("requeued", 0), 1)
        def inspect():
            with history_db._raw_connect(self.schema) as conn:
                a = conn.execute("SELECT * FROM jobs WHERE id = %s", (old_job,)).fetchone()
                b = conn.execute("SELECT * FROM jobs WHERE id = %s", (live_job,)).fetchone()
            return a, b
        a, b = self._as_scoped(inspect)
        self.assertEqual(a["status"], "pending")
        self.assertEqual(a["owner_boot"], "")
        self.assertEqual(int(a["resume_count"]), 1)
        self.assertEqual(a["payload"], {"pack_id": 99})
        self.assertEqual(a["progress"], 40)
        self.assertEqual(a["stage"], "writing_batch")
        self.assertEqual(b["status"], "running")
        self.assertEqual(b["owner_boot"], "liveboot")

    def test_token_scopes_and_worker_role(self):
        import api_tokens
        self.assertTrue(api_tokens.scope_allows("GET", "/api/mcq/jobs", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/mcq/jobs/" + "a" * 32, ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/jobs", ["write"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/mcq/jobs", ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/jobs/" + "a" * 32 + "/cancel", ["automation"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/packs/12/resume", ["write"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/documents/abcdef12/content-map", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/jobs", ["read"]))
        self.assertFalse(api_tokens.scope_allows("GET", "/api/mcq/unknown", ["read"]))
        old_role = os.environ.get("ZIVO_ROLE")
        os.environ["ZIVO_ROLE"] = "web"
        try:
            self.assertFalse(job_runner.workers_enabled())
        finally:
            if old_role is None:
                os.environ.pop("ZIVO_ROLE", None)
            else:
                os.environ["ZIVO_ROLE"] = old_role

    def test_quota_exceeded_blocks_create(self):
        old = os.environ.get("ZIVO_DAILY_MCQ_CALLS")
        os.environ["ZIVO_DAILY_MCQ_CALLS"] = "1"
        try:
            def seed_usage():
                with history_db._raw_connect("public") as conn:
                    conn.execute(
                        "INSERT INTO public.auth_usage (user_schema, day, mcq_calls) VALUES (%s, CURRENT_DATE, 1) "
                        "ON CONFLICT (user_schema, day) DO UPDATE SET mcq_calls = 1",
                        (self.schema,),
                    )
                    conn.commit()
            self._as_scoped(seed_usage)
            body = {
                "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
                "profile_id": "custom", "count": {"mode": "fixed", "n": 1},
            }
            def call():
                h = FakeHandler("/api/mcq/jobs", body)
                self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
                return h.sent[0]
            sent = self._as_scoped(call)
            self.assertEqual(sent["code"], 429, sent)
            self.assertEqual(sent["body"]["error_code"], "quota_exceeded")
        finally:
            if old is None:
                os.environ.pop("ZIVO_DAILY_MCQ_CALLS", None)
            else:
                os.environ["ZIVO_DAILY_MCQ_CALLS"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
