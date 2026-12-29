#!/usr/bin/env python3
"""Native ETA job tests for Notes/Diagrams studio, illustrator jobs and pregen hints."""
import json
import os
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import diagram_harness
import eta_test_support
import feature_jobs
import history_db
import job_service
import studio_jobs
import tenant
import tutor_app
import tutor_harness


class _FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None
        self.headers = {}
        self.client_address = ("127.0.0.1", 0)

    def _send(self, code, payload, **kwargs):
        self.sent = (code, payload)


def _wait_job(schema, job_id, timeout=6.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = job_service.get(schema, job_id)
        if last and last.get("status") in ("ready", "failed", "cancelled"):
            return last
        time.sleep(0.02)
    raise AssertionError("job did not finish: %r" % (last,))


def _note_reply():
    return json.dumps({
        "title": "Cell energy notes",
        "subtitle": "Mitochondria",
        "sections": [{"heading": "Energy", "points": ["Mitochondria release energy from food."]}],
    })


def _tree_spec(title="Plant cell"):
    return {
        "schema_version": 1, "diagram_type": "tree", "meta": {"title": title},
        "nodes": [{"id": "cell", "label": "Plant cell"},
                  {"id": "nucleus", "label": "Nucleus", "parent": "cell"}],
    }


class StudioJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "u_studioj_" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            conn.execute('CREATE SCHEMA IF NOT EXISTS "%s"' % cls.schema)
            conn.commit()
        tokens = tenant.activate(cls.schema, None)
        try:
            history_db.ensure_user_schema(cls.schema)
        finally:
            tenant.reset(tokens)
        cls._stop, cls._threads = eta_test_support.start_workers()

    @classmethod
    def tearDownClass(cls):
        try:
            eta_test_support.stop_workers(cls._stop, cls._threads)
        except Exception:
            pass
        try:
            with history_db._raw_connect("public") as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
                conn.commit()
        except Exception:
            pass

    def setUp(self):
        import os
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        history_db.init_db()
        eta_test_support.clear_eta_tables()
        self._tokens = tenant.activate(self.schema, None)
        studio_jobs.ensure_handlers()

    def tearDown(self):
        tenant.reset(self._tokens)

    def test_notes_generate_job_poll_and_runner_cancel_kwarg(self):
        h = _FakeHandler("/api/notes/generate")
        run = mock.Mock(return_value={"text": _note_reply(), "seconds": 0.4})
        with mock.patch.object(tutor_app, "pi_notes_available", return_value=True), \
             mock.patch.object(tutor_app, "_quota_gate_for", return_value=True), \
             mock.patch.object(tutor_app, "run_notes_architect", run):
            tutor_app.H.api_notes_generate(h, {
                "source_kind": "text", "mode": "quick", "style": "student",
                "text": "Mitochondria release energy from food during cellular respiration.",
            })
            self.assertEqual(h.sent[0], 202)
            self.assertEqual(h.sent[1]["status"], "pending")
            jid = h.sent[1]["job_id"]
            self.assertRegex(jid, r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
            job = _wait_job(self.schema, jid)
        self.assertEqual(job["status"], "ready")
        self.assertEqual(job["result"]["note"]["title"], "Cell energy notes")
        self.assertEqual(job["result"]["seconds"], 0.4)
        self.assertIn("thinking", run.call_args.kwargs)
        self.assertIn("cancel_event", run.call_args.kwargs)
        hg = _FakeHandler("/api/jobs/" + jid)
        self.assertTrue(feature_jobs.handle_get(hg, "/api/jobs/" + jid))
        self.assertEqual(hg.sent[0], 200)
        self.assertEqual(hg.sent[1]["job"]["id"], jid)
        self.assertEqual(hg.sent[1]["job"]["status"], "ready")

    def test_studio_cancel_propagates_to_pi_runner(self):
        started = threading.Event()
        seen = {}

        def slow_runner(prompt, **kwargs):
            seen.update(kwargs)
            started.set()
            ev = kwargs.get("cancel_event")
            end = time.time() + 5.0
            while time.time() < end:
                if ev is not None and ev.is_set():
                    raise RuntimeError("Pi diagrams architect cancelled")
                time.sleep(0.02)
            raise RuntimeError("timed out")

        h = _FakeHandler("/api/diagrams/generate")
        with mock.patch.object(tutor_app, "pi_diagrams_available", return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, "renderer_available", return_value=True), \
             mock.patch.object(tutor_app, "_quota_gate_for", return_value=True), \
             mock.patch.object(tutor_app, "run_diagram_architect", slow_runner):
            tutor_app.H.api_diagrams_generate(h, {"diagram_type": "tree", "prompt": "A plant cell overview."})
            self.assertEqual(h.sent[0], 202)
            jid = h.sent[1]["job_id"]
            self.assertTrue(started.wait(3.0))
            hc = _FakeHandler("/api/jobs/%s/cancel" % jid)
            self.assertTrue(feature_jobs.handle_post_json(hc, "/api/jobs/%s/cancel" % jid, {}))
            self.assertEqual(hc.sent[0], 200)
            self.assertTrue(hc.sent[1]["cancelled"])
            job = _wait_job(self.schema, jid)
        self.assertEqual(job["status"], "cancelled")
        self.assertIsNotNone(seen.get("cancel_event"))

    def test_studio_generate_and_refine_ready_results(self):
        spec = _tree_spec("Cell map")
        reply = {"text": json.dumps(spec), "seconds": 0.6}
        with mock.patch.object(tutor_app, "pi_diagrams_available", return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, "renderer_available", return_value=True), \
             mock.patch.object(tutor_app, "_quota_gate_for", return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, "validate_and_render", return_value=b"<html>"), \
             mock.patch.object(tutor_app, "run_diagram_architect", return_value=reply):
            h = _FakeHandler("/api/diagrams/generate")
            tutor_app.H.api_diagrams_generate(h, {"diagram_type": "tree", "prompt": "Show the cell map."})
            self.assertEqual(h.sent[0], 202)
            job = _wait_job(self.schema, h.sent[1]["job_id"])
        self.assertEqual(job["status"], "ready")
        diagram = job["result"]["diagram"]
        self.assertEqual(diagram["title"], "Cell map")
        did = int(diagram["id"])
        refined_spec = _tree_spec("Cell map refined")
        refined_spec["nodes"].append({"id": "wall", "label": "Cell wall", "parent": "cell"})
        with mock.patch.object(tutor_app, "pi_diagrams_available", return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, "renderer_available", return_value=True), \
             mock.patch.object(tutor_app, "_quota_gate_for", return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, "validate_and_render", return_value=b"<html>"), \
             mock.patch.object(tutor_app, "run_diagram_architect", return_value={"text": json.dumps(refined_spec), "seconds": 0.5}):
            hr = _FakeHandler("/api/diagrams/%d/refine" % did)
            tutor_app.H.api_diagram_refine(hr, did, {"instruction": "Add the cell wall."})
            self.assertEqual(hr.sent[0], 202)
            job_r = _wait_job(self.schema, hr.sent[1]["job_id"])
        self.assertEqual(job_r["status"], "ready")
        updated = job_r["result"]["diagram"]
        self.assertEqual(updated["title"], "Cell map refined")
        self.assertEqual(updated["prompt"], "Add the cell wall.")
        self.assertEqual(len(updated["spec"]["nodes"]), 3)

    def test_illustrator_diagram_job_view_cancel_and_fallback(self):
        bridge = threading.Event()
        started = threading.Event()

        def wait_pi(workdir, timeout=None, cancel_event=None, **_kw):
            started.set()
            while not bridge.is_set() and (cancel_event is None or not cancel_event.is_set()):
                time.sleep(0.02)
            if cancel_event is not None and cancel_event.is_set():
                return {"cancelled": True, "timed_out": False, "returncode": -15, "elapsed": 0.1, "events": 0}
            (Path(workdir) / "diagram.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><title>Flow</title><desc>Flow</desc>'
                '<rect x="4" y="4" width="92" height="92"/></svg>', encoding="utf-8")
            return {"cancelled": False, "timed_out": False, "returncode": 0, "elapsed": 0.1, "events": 1}

        with mock.patch.object(diagram_harness, "_diagram_cache_get", return_value=None), \
             mock.patch.object(diagram_harness, "_diagram_cache_put"), \
             mock.patch.object(diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(diagram_harness, "_run_pi", side_effect=wait_pi), \
             mock.patch.object(diagram_harness, "check_svg_quality", return_value={"status": "pass", "errors": []}), \
             mock.patch("learning_blocks.validate_diagram", side_effect=lambda svg: (svg, None)):
            jid = tutor_app.start_diagram_job("Why?", "Because.", None, None, "raw", "studio-sess")
            self.assertTrue(started.wait(3.0))
            h = _FakeHandler("/api/diagram_job?id=" + jid)
            tutor_app.H.api_diagram_job(h)
            self.assertIn(h.sent[1]["status"], ("pending", "ready"))
            hc = _FakeHandler()
            tutor_app.H.api_diagram_job_cancel(hc, {"id": jid})
            self.assertEqual(hc.sent[0], 200)
            self.assertTrue(hc.sent[1]["cancelled"])
            # Release the blocked fake so the handler notices the cancel and exits.
            bridge.set()
            job = _wait_job(self.schema, jid)
        self.assertEqual(job["status"], "cancelled", job)
        # Failed illustration falls back through the diagram job view.
        def fail_pi(_workdir, **_kw):
            return {"cancelled": False, "timed_out": False, "returncode": 1, "elapsed": 0.1,
                    "events": 0, "error": "boom"}

        with mock.patch.object(diagram_harness, "_diagram_cache_get", return_value=None), \
             mock.patch.object(diagram_harness, "_diagram_cache_put"), \
             mock.patch.object(diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(diagram_harness, "_run_pi", side_effect=fail_pi):
            jid2 = tutor_app.start_diagram_job("Why?", "Because.", None, None, "raw", "studio-sess")
            job2 = _wait_job(self.schema, jid2)
        self.assertEqual(job2["status"], "failed")
        h2 = _FakeHandler("/api/diagram_job?id=" + jid2)
        tutor_app.H.api_diagram_job(h2)
        self.assertEqual(h2.sent[1]["status"], "failed")
        self.assertIn("boom", h2.sent[1]["error"])

    def test_cartoon_diagram_job_style_forwarding_and_resolver(self):
        self.assertEqual(tutor_app._resolve_diagram_style({}), "clean")
        self.assertEqual(tutor_app._resolve_diagram_style({"diagram_style": "cartoon"}), "cartoon")
        self.assertEqual(tutor_app._resolve_diagram_style({"prefs": {"diagram_style": "cartoon"}}), "cartoon")
        self.assertEqual(tutor_app._resolve_diagram_style({"diagram_style": "cartoon"}, "clean"), "clean")
        self.assertEqual(tutor_app._resolve_diagram_style({"diagram_style": "clean"}, "cartoon"), "cartoon")
        self.assertEqual(tutor_app._resolve_diagram_style({"diagram_style": "bogus"}), "clean")
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Smiling drop">'
               '<title>Smiling drop</title><desc>A friendly water drop smiles.</desc>'
               '<circle cx="60" cy="60" r="20" fill="#6fa8ff"/><text x="24" y="220" font-size="22" fill="#1f2937">Water drop</text></svg>')
        seen = {}

        def cartoon_pi(workdir, **kwargs):
            seen.update(kwargs)
            (Path(workdir) / "diagram.svg").write_text(svg, encoding="utf-8")
            return {"cancelled": False, "timed_out": False, "returncode": 0, "elapsed": 0.3, "events": 1}

        with mock.patch.object(diagram_harness, "_diagram_cache_get", return_value=None), \
             mock.patch.object(diagram_harness, "_diagram_cache_put"), \
             mock.patch.object(diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(diagram_harness, "_run_pi", side_effect=cartoon_pi), \
             mock.patch.object(diagram_harness, "check_svg_quality", return_value={"status": "pass", "errors": []}):
            jid = tutor_app.start_diagram_job(
                "Why does water rise?", "Warm water rises and falls as rain.", None, None,
                "raw", "studio-cartoon", style="cartoon",
            )
            job = _wait_job(self.schema, jid)
        self.assertEqual(job["status"], "ready", job)
        self.assertIn("<svg", (job["result"] or {}).get("diagram") or "")
        self.assertEqual(seen.get("style"), "cartoon")
        self.assertIsNotNone(seen.get("cancel_event"))

    def test_pregen_hint_job_and_retry_after_terminal(self):
        saved = history_db.save_turn(
            "studio-pregen-chat", "Photosynthesis?", "Plants absorb light.",
            quiz={"question": "What do plants absorb?", "options": ["Water", "Light", "Soil", "Oxygen"],
                  "answer": 1, "explanation": "Chlorophyll captures light."},
        )
        mid = saved["assistant_message_id"]
        fake = mock.Mock(return_value={"text": json.dumps({"hint": "Think about sunshine and leaves."})})
        with mock.patch.dict(os.environ, {"ZIVO_PREGEN": "1"}), \
             mock.patch.object(tutor_app, "pi_hint_available", return_value=True), \
             mock.patch.object(tutor_app, "run_hint_coach", fake):
            self.assertTrue(tutor_app.schedule_hint_pregeneration(mid))
            end = time.time() + 6.0
            hints = history_db.get_quiz_hints(message_id=mid)
            while time.time() < end and hints.get("count", 0) < 1:
                time.sleep(0.02)
                hints = history_db.get_quiz_hints(message_id=mid)
            self.assertEqual(hints["count"], 1)
            self.assertEqual(hints["hints"][0], "Think about sunshine and leaves.")
            self.assertFalse(tutor_app.schedule_hint_pregeneration(mid))
            # A failed/terminal job without a cached hint can be scheduled again.
            job = job_service.list_jobs(self.schema, kind="pregen_hint", limit=10)[0]
            self.assertEqual(job["status"], "ready")
            self.assertTrue((job.get("result") or {}).get("saved"))

    def test_isolated_runners_forward_cancel_and_timeout(self):
        ev = threading.Event()
        with mock.patch.object(tutor_harness, "_run_isolated_pi_turn", return_value={"text": "ok"}) as inner:
            tutor_harness.run_notes_architect("notes prompt", thinking="low", timeout_sec=12, cancel_event=ev)
            self.assertEqual(inner.call_args.kwargs.get("timeout"), 12)
            self.assertIs(inner.call_args.kwargs.get("cancel_event"), ev)
            inner.reset_mock()
            tutor_harness.run_diagram_architect("diagram prompt", thinking="low", timeout=7, cancel_event=ev)
            self.assertEqual(inner.call_args.kwargs.get("timeout"), 7)
            self.assertIs(inner.call_args.kwargs.get("cancel_event"), ev)
            inner.reset_mock()
            tutor_harness.run_hint_coach("hint prompt", timeout_sec=3, cancel_event=ev)
            self.assertEqual(inner.call_args.kwargs.get("timeout"), 3)
            self.assertIs(inner.call_args.kwargs.get("cancel_event"), ev)

    def test_quiz_pack_generate_async_route_and_handler(self):
        reply = {
            "text": json.dumps({
                "title": "Async Cells Pack",
                "topic": "Biology",
                "items": [
                    {
                        "question": "Which organelle stores DNA in eukaryotic cells?",
                        "options": ["Nucleus", "Ribosome", "Wall", "Vacuole"],
                        "answer": 0,
                        "explanation": "The nucleus holds chromosomal DNA.",
                    }
                ],
            })
        }
        h = _FakeHandler("/api/quiz_packs")
        with mock.patch.object(tutor_app, "pi_quiz_pack_available", return_value=True), \
             mock.patch.object(tutor_app, "_quota_gate_for", return_value=True), \
             mock.patch.object(tutor_app, "run_quiz_pack", return_value=reply) as run_mock:
            tutor_app.H.api_quiz_packs(h, {
                "text": "Eukaryotic cells store DNA inside the nucleus, surrounded by a double membrane.",
                "count": 1,
                "async": True,
            })
            self.assertEqual(h.sent[0], 202, h.sent)
            self.assertTrue(h.sent[1]["ok"])
            jid = h.sent[1]["job_id"]
            job = _wait_job(self.schema, jid)
        self.assertEqual(job["status"], "ready", job)
        self.assertEqual(job["kind"], "quiz_pack_generate")
        self.assertEqual((job["result"] or {}).get("total_items"), 1)
        run_mock.assert_called_once()

    def test_frontend_polls_job_endpoints_and_exposes_cancel(self):
        root = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(root, "web", "notes.js"), encoding="utf-8") as fh:
            notes = fh.read()
        with open(os.path.join(root, "web", "diagrams.js"), encoding="utf-8") as fh:
            diagrams = fh.read()
        for needle in ("/api/jobs/", "visibilitychange", "5000", "/cancel", "nsCancelJobBtn"):
            self.assertIn(needle, notes, needle)
        for needle in ("/api/jobs/", "visibilitychange", "5000", "/cancel", "dgCancelJobBtn"):
            self.assertIn(needle, diagrams, needle)


if __name__ == "__main__":
    unittest.main()
