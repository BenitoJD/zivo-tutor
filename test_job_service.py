#!/usr/bin/env python3
"""Tests for native ETA-backed public job service and /api/jobs routes."""
from __future__ import annotations

import re
import time
import unittest
import uuid
from unittest import mock

import os

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")

import eta  # noqa: E402
import eta.handlers.io  # noqa: E402,F401
import eta.registry  # noqa: E402
import eta_test_support  # noqa: E402
import feature_jobs  # noqa: E402
import history_db  # noqa: E402
import job_service  # noqa: E402
import tenant  # noqa: E402
from eta.db import eta_connect  # noqa: E402
from eta.models import JobWorkload  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _as(schema, fn):
    tokens = tenant.activate(schema, None)
    try:
        return fn()
    finally:
        tenant.reset(tokens)


class _FakeHandler:
    def __init__(self, path):
        self.path = path
        self.code = None
        self.body = None
        self.headers = {}

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.code = code
        self.body = body


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class JobServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_db = os.environ.get("ZIVO_DATABASE_URL")
        self._old_listen = os.environ.get("ZIVO_LISTEN_DATABASE_URL")
        os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
        os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
        history_db.init_db()
        eta.ensure_tables()
        eta_test_support.clear_eta_tables()
        self.a = "u_jobsvc_" + uuid.uuid4().hex[:10]
        self.b = "u_jobsvc_" + uuid.uuid4().hex[:10]

    def tearDown(self) -> None:
        eta_test_support.clear_eta_tables()
        if self._old_db is None:
            os.environ.pop("ZIVO_DATABASE_URL", None)
        else:
            os.environ["ZIVO_DATABASE_URL"] = self._old_db
        if self._old_listen is None:
            os.environ.pop("ZIVO_LISTEN_DATABASE_URL", None)
        else:
            os.environ["ZIVO_LISTEN_DATABASE_URL"] = self._old_listen

    def test_submit_get_list_dedupe_and_validation(self) -> None:
        job = job_service.submit(
            "notes_generate", {"x": 1}, schema=self.a, dedupe_key="d1",
            session_id="sess-1", message_id=7,
        )
        self.assertRegex(job["id"], r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertEqual(job["kind"], "notes_generate")
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["progress"], 0)
        self.assertEqual(job["attempts"], 0)
        self.assertEqual(job["max_attempts"], 1)
        self.assertIsNone(job["result"])
        self.assertEqual(job["error"], "")
        self.assertFalse(job["cancel_requested"])
        self.assertEqual(job["dedupe_key"], "d1")
        self.assertNotIn("payload", job)
        self.assertIsNotNone(job["created_at"])

        got = job_service.get(self.a, job["id"])
        self.assertEqual(got["id"], job["id"])
        self.assertEqual(got["status"], "pending")
        self.assertNotIn("payload", got)
        self.assertIsNone(job_service.get(self.b, job["id"]))
        self.assertIsNone(job_service.get(self.a, "0" * 32))
        self.assertIsNone(job_service.get(self.a, "not-a-uuid"))

        dup = job_service.submit("notes_generate", {"x": 999}, schema=self.a, dedupe_key="d1")
        self.assertEqual(dup["id"], job["id"])
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT payload FROM public.eta_jobs WHERE execution_id = %s", (job["id"],)
            ).fetchone()
        self.assertEqual(row["payload"], {"x": 1})

        other = job_service.submit("pregen_hint", {"y": 2}, schema=self.a, dedupe_key="d1")
        self.assertNotEqual(other["id"], job["id"])

        studio = job_service.submit("diagram_studio_generate", {}, schema=self.a)
        self.assertEqual(studio["kind"], "diagram_studio_generate")

        self.assertEqual(len(job_service.list_jobs(self.a)), 3)
        self.assertEqual([j["id"] for j in job_service.list_jobs(self.a, kind="notes_generate")], [job["id"]])
        self.assertEqual(len(job_service.list_jobs(self.a, status="pending")), 3)
        self.assertEqual(job_service.list_jobs(self.a, status="ready"), [])
        self.assertEqual(len(job_service.list_jobs(self.a, limit=2)), 2)
        self.assertEqual(job_service.list_jobs(self.b), [])
        with self.assertRaises(ValueError):
            job_service.list_jobs(self.a, kind="bogus")
        with self.assertRaises(ValueError):
            job_service.list_jobs(self.a, status="bogus")
        with self.assertRaises(ValueError):
            job_service.list_jobs(self.a, limit="nope")

        with self.assertRaises(ValueError):
            job_service.submit("bogus", {}, schema=self.a)
        with self.assertRaises(ValueError):
            job_service.submit("notes_generate", ["not", "a", "dict"], schema=self.a)
        # Invalid schema falls back safely to the active/default tenant.
        bad_schema = job_service.submit("notes_generate", {"z": 3}, schema="bad schema!")
        self.assertEqual(bad_schema["kind"], "notes_generate")

    def test_cancel_pending_running_and_tenant_isolation(self) -> None:
        pending = job_service.submit("notes_generate", {"n": 1}, schema=self.a)
        c = job_service.cancel(self.a, pending["id"])
        self.assertEqual(c["status"], "cancelled")
        self.assertEqual(c["progress"], 100)
        self.assertTrue(c["cancel_requested"])
        again = job_service.cancel(self.a, pending["id"])
        self.assertEqual(again["status"], "cancelled")
        self.assertIsNone(job_service.cancel(self.a, "0" * 32))
        self.assertIsNone(job_service.cancel(self.a, "not-a-uuid"))
        self.assertIsNone(job_service.cancel(self.b, pending["id"]))

        # A running job gets a cooperative cancel_requested flag.
        running = job_service.submit("notes_generate", {"n": 2}, schema=self.a)
        from eta.worker_core import claim_next_job
        claimed, _ = claim_next_job(workload=JobWorkload.io, worker_id="test-worker", lease_sec=30.0)
        self.assertEqual(str(claimed.execution_id), running["id"])
        cr = job_service.cancel(self.a, running["id"])
        self.assertEqual(cr["status"], "running")
        self.assertTrue(cr["cancel_requested"])

    def test_feature_jobs_routes_and_tenant_isolation(self) -> None:
        j1 = job_service.submit("notes_generate", {"n": 1}, schema=self.a, session_id="sess", message_id=2)
        j2 = job_service.submit("notes_generate", {"n": 2}, schema=self.a)

        def routes():
            h = _FakeHandler("/api/jobs?kind=notes_generate&limit=5")
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs"))
            self.assertEqual(h.code, 200)
            self.assertTrue(h.body["ok"])
            self.assertEqual(len(h.body["jobs"]), 2)
            for item in h.body["jobs"]:
                self.assertNotIn("payload", item)

            h = _FakeHandler("/api/jobs?status=pending")
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs"))
            self.assertEqual(len(h.body["jobs"]), 2)

            for bad in ("/api/jobs?kind=bogus", "/api/jobs?status=bogus", "/api/jobs?limit=abc"):
                h = _FakeHandler(bad)
                with self.assertRaises(ValueError):
                    feature_jobs.handle_get(h, "/api/jobs")

            h = _FakeHandler("/api/jobs/" + j1["id"])
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/" + j1["id"]))
            self.assertEqual(h.code, 200)
            self.assertEqual(h.body["job"]["id"], j1["id"])
            self.assertNotIn("payload", h.body["job"])

            for bad in ("0" * 32, "not-a-valid-id"):
                h = _FakeHandler("/api/jobs/" + bad)
                self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/" + bad))
                self.assertEqual(h.code, 404)
                self.assertFalse(h.body["ok"])

            h = _FakeHandler("/api/jobs/" + j1["id"] + "/cancel")
            self.assertFalse(feature_jobs.handle_get(h, "/api/jobs/" + j1["id"] + "/cancel"))
            self.assertFalse(feature_jobs.handle_get(_FakeHandler("/api/diagram_job"), "/api/diagram_job"))

            path = "/api/jobs/" + j1["id"] + "/cancel"
            h = _FakeHandler(path)
            self.assertTrue(feature_jobs.handle_post_json(h, path, {}))
            self.assertEqual(h.code, 200)
            self.assertEqual(h.body, {"ok": True, "id": j1["id"], "status": "cancelled", "cancelled": True})
            h = _FakeHandler(path)
            self.assertTrue(feature_jobs.handle_post_json(h, path, {}))
            self.assertEqual(h.body, {"ok": True, "id": j1["id"], "status": "cancelled", "cancelled": True})

            for bad in ("0" * 32 + "/cancel", "zzz/cancel"):
                h = _FakeHandler("/api/jobs/" + bad)
                self.assertTrue(feature_jobs.handle_post_json(h, "/api/jobs/" + bad, {}))
                self.assertEqual(h.code, 404)

            h = _FakeHandler("/api/jobs")
            self.assertFalse(feature_jobs.handle_post_json(h, "/api/jobs", {"kind": "diagram"}))
            self.assertFalse(feature_jobs.handle_post_json(h, "/api/diagram_job/cancel", {}))

        _as(self.a, routes)

        def routes_b():
            h = _FakeHandler("/api/jobs")
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs"))
            self.assertEqual(h.body["jobs"], [])
            h = _FakeHandler("/api/jobs/" + j1["id"])
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/" + j1["id"]))
            self.assertEqual(h.code, 404)
            path = "/api/jobs/" + j1["id"] + "/cancel"
            h = _FakeHandler(path)
            self.assertTrue(feature_jobs.handle_post_json(h, path, {}))
            self.assertEqual(h.code, 404)

        _as(self.b, routes_b)

    def test_fleet_stats_reflects_native_queue(self) -> None:
        job_service.submit("notes_generate", {"n": 1}, schema=self.a)
        stats = job_service.fleet_stats(max_worker_age_sec=60)
        self.assertGreaterEqual(stats["pending"], 1)
        self.assertGreaterEqual(stats["by_workload"]["io"]["pending"], 1)

    def test_worker_runs_native_single_step_handlers(self) -> None:
        import eta.handlers.io  # noqa: F401  (registers builtins before override)
        original = eta.get_handler("zivo.studio.notes_generate")
        try:
            @eta.eta(name="zivo.studio.notes_generate", workload=JobWorkload.io, max_attempts=1)
            def notes(payload):
                return {"ok": True, "answer": payload.get("q")}

            stop, thread = eta_test_support.start_io_worker()
            try:
                job = job_service.submit(
                    "notes_generate", {"q": 21}, schema=self.a,
                    session_id="s1", message_id=3,
                )
                deadline = time.time() + 6.0
                final = None
                while time.time() < deadline:
                    final = job_service.get(self.a, job["id"])
                    if final and final.get("status") == "ready":
                        break
                    time.sleep(0.02)
                self.assertEqual(final["status"], "ready")
                self.assertEqual(final["result"], {"ok": True, "answer": 21})
                self.assertEqual(final["error"], "")
                self.assertEqual(final["attempts"], 1)
                self.assertEqual(final["max_attempts"], 1)
                self.assertIsNotNone(final["started_at"])
                self.assertIsNotNone(final["finished_at"])
                self.assertFalse(final["cancel_requested"])
            finally:
                eta_test_support.stop_io_worker(stop, thread)
        finally:
            if original is not None:
                eta.registry._REGISTRY["zivo.studio.notes_generate"] = original
            else:
                eta.registry._REGISTRY.pop("zivo.studio.notes_generate", None)


if __name__ == "__main__":
    unittest.main()
