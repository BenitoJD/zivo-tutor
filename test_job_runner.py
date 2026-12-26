#!/usr/bin/env python3
"""Tests for the durable bounded job runner, feature_jobs routes and startup reconciliation.

Uses the dedicated local database ``zivo_ws_i`` (create with ``createdb zivo_ws_i``)
and unique per-class schemas that are dropped afterwards.
"""
import json
import os
import threading
import time
import unittest
import uuid
from datetime import datetime

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_i"

import feature_jobs
import history_db
import job_runner
import tenant


def _as(schema, fn):
    tokens = tenant.activate(schema, None)
    try:
        return fn()
    finally:
        tenant.reset(tokens)


def _row(schema, job_id):
    with history_db._raw_connect(schema) as conn:
        return conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()


class _FakeHandler:
    def __init__(self, path):
        self.path = path
        self.code = None
        self.body = None
        self.headers = {}

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.code = code
        self.body = body

    def _current_user(self):
        return None


class JobRunnerTests(unittest.TestCase):
    ENV_KEYS = (
        "ZIVO_PI_MAX_CONCURRENT",
        "ZIVO_PI_MAX_PER_TENANT",
        "ZIVO_JOB_PENDING_MAX_TENANT",
        "ZIVO_JOB_PENDING_MAX_GLOBAL",
        "ZIVO_JOB_POLL_INTERVAL",
        "ZIVO_JOB_DIAGRAM_TIMEOUT",
        "ZIVO_JOB_STUDIO_TIMEOUT",
        "ZIVO_JOB_PREGEN_TIMEOUT",
        "ZIVO_JOB_AUDIO_TIMEOUT",
        "ZIVO_JOB_TIMEOUT_GRACE",
    )

    @classmethod
    def setUpClass(cls):
        cls.schemas = ["u_ws_" + uuid.uuid4().hex[:10], "u_ws_" + uuid.uuid4().hex[:10]]
        for sc in cls.schemas:
            _as(sc, lambda sc=sc: history_db.ensure_user_schema(sc))

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect("public") as conn:
                for sc in cls.schemas:
                    conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
                conn.commit()
        except Exception:
            pass
        for sc in cls.schemas:
            history_db._SCHEMA_READY.discard((history_db.database_url(), sc))

    def setUp(self):
        job_runner.reset_for_tests()
        self._saved_env = {k: os.environ.get(k) for k in self.ENV_KEYS}
        self._set_env(
            ZIVO_JOB_POLL_INTERVAL="0.03",
            ZIVO_JOB_TIMEOUT_GRACE="0.15",
            ZIVO_PI_MAX_CONCURRENT="2",
            ZIVO_PI_MAX_PER_TENANT="1",
            ZIVO_JOB_PENDING_MAX_TENANT="10",
            ZIVO_JOB_PENDING_MAX_GLOBAL="200",
        )
        self._clean()

    def tearDown(self):
        job_runner.reset_for_tests()
        self._clean()
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _set_env(self, **kw):
        for k, v in kw.items():
            os.environ[k] = str(v)

    def _clean(self):
        for sc in self.schemas:
            try:
                with history_db._raw_connect(sc) as conn:
                    conn.execute("DELETE FROM jobs")
                    conn.commit()
            except Exception:
                pass

    def _wait(self, pred, timeout=6.0, msg="condition"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pred():
                return True
            time.sleep(0.01)
        self.fail("timed out waiting for " + msg)

    def _wait_status(self, schema, job_id, status, timeout=6.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = job_runner.get(schema, job_id)
            if last and last["status"] == status:
                return last
            time.sleep(0.01)
        self.fail("job %s did not reach %s (last=%r)" % (job_id, status, last))

    # ------------------------------------------------------------------
    def test_submit_get_list_dedupe_and_validation(self):
        job_runner.pause_for_tests()
        job_runner.register_handler("diagram", lambda s, p, c: {"echo": p.get("x")})
        job_runner.register_handler("notes_generate", lambda s, p, c: {"ok": True})
        job_runner.register_handler("diagram_studio_generate", lambda s, p, c: {"ok": True})
        job_runner.register_handler("pregen_hint", lambda s, p, c: {"ok": True})
        a, b = self.schemas

        job = job_runner.submit(a, "diagram", {"x": 1}, session_id="sess-1", message_id=7, dedupe_key="d1")
        self.assertEqual(len(job["id"]), 32)
        int(job["id"], 16)
        self.assertEqual(job["kind"], "diagram")
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["priority"], 10)
        self.assertEqual(job["progress"], 0)
        self.assertEqual(job["attempts"], 0)
        self.assertEqual(job["max_attempts"], 1)
        self.assertIsNone(job["result"])
        self.assertEqual(job["error"], "")
        self.assertFalse(job["cancel_requested"])
        self.assertEqual(job["owner_boot"], job_runner.BOOT_ID)
        self.assertEqual(job["session_id"], "sess-1")
        self.assertEqual(job["message_id"], 7)
        self.assertEqual(job["dedupe_key"], "d1")
        self.assertIsNotNone(job["deadline_at"])
        self.assertIsNotNone(job["created_at"])
        self.assertIsNotNone(job["updated_at"])
        self.assertNotIn("payload", job)

        got = job_runner.get(a, job["id"])
        self.assertEqual(got["id"], job["id"])
        self.assertEqual(got["status"], "pending")
        self.assertNotIn("payload", got)
        self.assertIsNone(job_runner.get(b, job["id"]))
        self.assertIsNone(job_runner.get(a, "0" * 32))

        dup = job_runner.submit(a, "diagram", {"x": 999}, dedupe_key="d1")
        self.assertEqual(dup["id"], job["id"])
        self.assertEqual(_row(a, job["id"])["payload"], {"x": 1})

        other = job_runner.submit(a, "notes_generate", {"y": 2}, dedupe_key="d1", priority=5)
        self.assertNotEqual(other["id"], job["id"])
        self.assertEqual(other["priority"], 5)
        studio = job_runner.submit(a, "diagram_studio_generate", {})
        self.assertEqual(studio["priority"], 20)
        pregen = job_runner.submit(a, "pregen_hint", {})
        self.assertEqual(pregen["priority"], 0)

        self.assertEqual(len(job_runner.list_jobs(a)), 4)
        self.assertEqual([j["id"] for j in job_runner.list_jobs(a, kind="diagram")], [job["id"]])
        self.assertEqual(len(job_runner.list_jobs(a, status="pending")), 4)
        self.assertEqual(job_runner.list_jobs(a, status="ready"), [])
        self.assertEqual(len(job_runner.list_jobs(a, limit=2)), 2)
        self.assertEqual(job_runner.list_jobs(b), [])
        with self.assertRaises(ValueError):
            job_runner.list_jobs(a, kind="bogus")
        with self.assertRaises(ValueError):
            job_runner.list_jobs(a, status="bogus")
        with self.assertRaises(ValueError):
            job_runner.list_jobs(a, limit="nope")

        with self.assertRaises(ValueError):
            job_runner.submit(a, "bogus", {})
        with self.assertRaises(ValueError):
            job_runner.submit(a, "audio_ingest", {})  # no handler registered
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", ["not", "a", "dict"])
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {"blob": "x" * (512 * 1024 + 10)})
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {"x": float("nan")})
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {}, deadline_sec=-1)
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {}, deadline_sec=float("inf"))
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {}, max_attempts=0)
        with self.assertRaises(ValueError):
            job_runner.submit(a, "diagram", {}, message_id=True)
        with self.assertRaises(ValueError):
            job_runner.submit("bad schema!", "diagram", {})

        # Custom deadline_sec controls deadline_at.
        short = job_runner.submit(a, "diagram", {}, deadline_sec=30)
        row = _row(a, short["id"])
        delta = (row["deadline_at"] - row["created_at"]).total_seconds()
        self.assertAlmostEqual(delta, 30.0, delta=2.0)

    def test_worker_runs_handler_progress_ready_and_clears_payload(self):
        seen = {}

        def handler(schema, payload, ctx):
            seen["schema"] = schema
            seen["payload"] = payload
            seen["job_id"] = ctx.job_id
            seen["tenant_inside"] = tenant.current_schema()
            seen["deadline_is_dt"] = isinstance(ctx.deadline_at, datetime)
            seen["cancel_is_event"] = isinstance(ctx.cancel_event, threading.Event)
            seen["kind"] = ctx.kind
            seen["attempts"] = ctx.attempts
            ctx.update_progress(45)
            seen["progress_inside"] = job_runner.get(schema, ctx.job_id)["progress"]
            ctx.update_progress(250)  # clamped, still running
            return {"answer": payload["q"] * 2}

        job_runner.register_handler("notes_generate", handler)
        a = self.schemas[0]
        job = job_runner.submit(a, "notes_generate", {"q": 21}, session_id="s1", message_id=3)
        final = self._wait_status(a, job["id"], "ready")
        self.assertEqual(final["progress"], 100)
        self.assertEqual(final["result"], {"answer": 42})
        self.assertEqual(final["error"], "")
        self.assertEqual(final["attempts"], 1)
        self.assertIsNotNone(final["started_at"])
        self.assertIsNotNone(final["finished_at"])
        self.assertFalse(final["cancel_requested"])
        self.assertEqual(seen["schema"], a)
        self.assertEqual(seen["tenant_inside"], a)
        self.assertEqual(seen["payload"], {"q": 21})
        self.assertEqual(seen["job_id"], job["id"])
        self.assertTrue(seen["deadline_is_dt"])
        self.assertTrue(seen["cancel_is_event"])
        self.assertEqual(seen["kind"], "notes_generate")
        self.assertEqual(seen["attempts"], 1)
        self.assertEqual(seen["progress_inside"], 45)
        row = _row(a, job["id"])
        self.assertEqual(row["payload"], {})
        self.assertEqual(row["result"], {"answer": 42})
        self.assertEqual(tenant.current_schema(), "public")

    def test_poll_cache_ttl_invalidation_and_tenant_keying(self):
        job_runner.pause_for_tests()
        job_runner.register_handler("diagram", lambda s, p, c: {"ok": True})
        a, b = self.schemas

        job = job_runner.submit(a, "diagram", {"n": 1})
        jid = job["id"]
        self.assertEqual(job_runner.get(a, jid)["status"], "pending")

        # Direct DB mutation bypasses runner invalidation; active cache stays for 1s.
        with history_db._raw_connect(a) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'ready', result = '{\"ok\": true}'::jsonb, "
                "finished_at = now(), updated_at = now() WHERE id = %s",
                (jid,),
            )
            conn.commit()
        self.assertEqual(job_runner.get(a, jid)["status"], "pending")
        with history_db._raw_connect(a) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'pending', result = NULL, finished_at = NULL, progress = 0 WHERE id = %s",
                (jid,),
            )
            conn.commit()
        # cancel() invalidates the cached pending entry immediately.
        cancelled = job_runner.cancel(a, jid)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(job_runner.get(a, jid)["status"], "cancelled")

        # Active TTL expiry after 1s.
        job2 = job_runner.submit(a, "diagram", {"n": 2})
        jid2 = job2["id"]
        self.assertEqual(job_runner.get(a, jid2)["status"], "pending")
        with history_db._raw_connect(a) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'ready', result = '{\"from\": \"db\"}'::jsonb, "
                "finished_at = now(), updated_at = now() WHERE id = %s",
                (jid2,),
            )
            conn.commit()
        self.assertEqual(job_runner.get(a, jid2)["status"], "pending")
        time.sleep(1.08)
        fresh = job_runner.get(a, jid2)
        self.assertEqual(fresh["status"], "ready")
        self.assertEqual(fresh["result"], {"from": "db"})
        # Terminal entries are cached for 10s even if the row changes underneath.
        with history_db._raw_connect(a) as conn:
            conn.execute("UPDATE jobs SET status = 'failed', error = 'x' WHERE id = %s", (jid2,))
            conn.commit()
        self.assertEqual(job_runner.get(a, jid2)["status"], "ready")

        # Cache is tenant-keyed: the same id in schema B is independent.
        with history_db._raw_connect(b) as conn:
            conn.execute(
                "INSERT INTO jobs (id, kind, status, priority, progress, payload, error, "
                "cancel_requested, attempts, max_attempts, owner_boot, created_at, updated_at) "
                "VALUES (%s, 'diagram', 'pending', 0, 0, '{}'::jsonb, '', FALSE, 0, 1, 'otherboot', now(), now())",
                (jid,),
            )
            conn.commit()
        jb = job_runner.get(b, jid)
        self.assertEqual(jb["status"], "pending")
        self.assertEqual(jb["owner_boot"], "otherboot")
        self.assertEqual(job_runner.get(a, jid)["status"], "cancelled")

    def test_queue_caps_per_tenant_and_global_with_dedupe_bypass(self):
        job_runner.pause_for_tests()
        job_runner.register_handler("diagram", lambda s, p, c: {"ok": True})
        a, b = self.schemas
        self._set_env(ZIVO_JOB_PENDING_MAX_TENANT="2", ZIVO_JOB_PENDING_MAX_GLOBAL="200")
        j1 = job_runner.submit(a, "diagram", {"i": 1}, dedupe_key="d1")
        job_runner.submit(a, "diagram", {"i": 2})
        with self.assertRaises(RuntimeError) as ctx:
            job_runner.submit(a, "diagram", {"i": 3})
        self.assertEqual(str(ctx.exception), "queue_full")
        # Existing dedupe key returns the existing row even when the tenant queue is full.
        dup = job_runner.submit(a, "diagram", {"i": 99}, dedupe_key="d1")
        self.assertEqual(dup["id"], j1["id"])
        # Another tenant still has its own pending allowance.
        job_runner.submit(b, "diagram", {"i": 1})
        # Global cap: A has 2 pending, B has 1 pending.
        self._set_env(ZIVO_JOB_PENDING_MAX_GLOBAL="3")
        with self.assertRaises(RuntimeError) as ctx2:
            job_runner.submit(b, "diagram", {"i": 2})
        self.assertEqual(str(ctx2.exception), "queue_full")
        # Per-tenant cap on B too (after raising tenant cap, global still blocks).
        with self.assertRaises(RuntimeError):
            job_runner.submit(a, "diagram", {"i": 4})

    def test_priority_order_by_kind(self):
        job_runner.pause_for_tests()
        for kind in ("diagram_studio_generate", "diagram", "pregen_hint"):
            job_runner.register_handler(kind, lambda s, p, c: {"ok": True})
        a = self.schemas[0]
        low = job_runner.submit(a, "pregen_hint", {"n": 1})
        mid = job_runner.submit(a, "diagram", {"n": 2})
        high = job_runner.submit(a, "diagram_studio_generate", {"n": 3})
        boosted = job_runner.submit(a, "diagram", {"n": 4}, priority=50)
        with history_db._raw_connect(a) as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE status = 'pending' ORDER BY priority DESC, created_at ASC, id ASC"
            ).fetchall()
        self.assertEqual([r["id"] for r in rows], [boosted["id"], high["id"], mid["id"], low["id"]])

    def test_fairness_and_concurrency_caps(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="2", ZIVO_PI_MAX_PER_TENANT="1", ZIVO_JOB_POLL_INTERVAL="0.02")
        a, b = self.schemas
        lock = threading.Lock()
        started = []
        state = {"active": 0, "max": 0}
        releases = {}

        def handler(schema, payload, ctx):
            name = payload["name"]
            ev = releases[name]
            with lock:
                started.append((schema, name))
                state["active"] += 1
                state["max"] = max(state["max"], state["active"])
            try:
                ev.wait(5.0)
                return {"name": name}
            finally:
                with lock:
                    state["active"] -= 1

        job_runner.register_handler("diagram", handler)
        for name in ("A1", "A2", "A3", "B1", "B2"):
            releases[name] = threading.Event()
        ids = {}
        ids["A1"] = job_runner.submit(a, "diagram", {"name": "A1"})["id"]
        ids["B1"] = job_runner.submit(b, "diagram", {"name": "B1"})["id"]
        ids["B2"] = job_runner.submit(b, "diagram", {"name": "B2"})["id"]
        ids["A2"] = job_runner.submit(a, "diagram", {"name": "A2"})["id"]
        ids["A3"] = job_runner.submit(a, "diagram", {"name": "A3"})["id"]

        self._wait(lambda: len(started) == 2, msg="first two jobs to start")
        self.assertEqual(sorted(n for _, n in started), ["A1", "B1"])
        self.assertEqual(state["max"], 2)
        time.sleep(0.12)
        self.assertEqual(len(started), 2, "per-tenant cap must hold the third job back")

        releases["A1"].set()
        self._wait(lambda: any(n == "A2" for _, n in started), msg="A2 to start after A1")
        self.assertNotIn("B2", [n for _, n in started])

        releases["B1"].set()
        self._wait(lambda: any(n == "B2" for _, n in started), msg="B2 to start after B1")

        releases["A2"].set()
        self._wait(lambda: any(n == "A3" for _, n in started), msg="A3 to start after A2")
        releases["B2"].set()
        releases["A3"].set()
        for name, jid in ids.items():
            sc = a if name.startswith("A") else b
            final = self._wait_status(sc, jid, "ready")
            self.assertEqual(final["result"], {"name": name})
        self.assertEqual(state["max"], 2)

    def test_cancel_pending_running_and_db_signal(self):
        job_runner.pause_for_tests()
        called = []
        started_ev = threading.Event()
        saw_cancel = threading.Event()

        def handler(schema, payload, ctx):
            called.append(payload.get("name"))
            if payload.get("block"):
                started_ev.set()
                if ctx.cancel_event.wait(5.0):
                    saw_cancel.set()
                    return {"late": True}
            return {"ok": True}

        job_runner.register_handler("diagram", handler)
        a, b = self.schemas

        pending_job = job_runner.submit(a, "diagram", {"name": "pending"})
        c = job_runner.cancel(a, pending_job["id"])
        self.assertEqual(c["status"], "cancelled")
        self.assertTrue(c["cancel_requested"])
        row = _row(a, pending_job["id"])
        self.assertEqual(row["payload"], {})
        self.assertTrue(row["cancel_requested"])
        self.assertIsNotNone(row["finished_at"])
        self.assertEqual(job_runner.cancel(a, pending_job["id"])["status"], "cancelled")
        self.assertIsNone(job_runner.cancel(a, "0" * 32))
        self.assertIsNone(job_runner.cancel(b, pending_job["id"]))
        job_runner.resume_for_tests()
        time.sleep(0.15)
        self.assertNotIn("pending", called)

        # Running cancel through the API.
        self._set_env(ZIVO_PI_MAX_CONCURRENT="1", ZIVO_PI_MAX_PER_TENANT="1",
                      ZIVO_JOB_POLL_INTERVAL="0.02", ZIVO_JOB_TIMEOUT_GRACE="0.3")
        job_runner.reset_for_tests()
        job_runner.register_handler("diagram", handler)
        running = job_runner.submit(a, "diagram", {"name": "running", "block": True})
        self.assertTrue(started_ev.wait(3.0))
        c2 = job_runner.cancel(a, running["id"])
        self.assertEqual(c2["status"], "running")
        self.assertTrue(c2["cancel_requested"])
        final = self._wait_status(a, running["id"], "cancelled")
        self.assertIsNone(final["result"])
        self.assertEqual(final["error"], "")
        self.assertEqual(final["progress"], 100)
        self.assertTrue(final["cancel_requested"])
        self.assertTrue(saw_cancel.is_set())
        self.assertEqual(job_runner.cancel(a, running["id"])["status"], "cancelled")

        # DB-only cancel flag (simulates another process writing cancel_requested).
        started_ev.clear()
        saw_cancel.clear()
        job_runner.reset_for_tests()
        job_runner.register_handler("diagram", handler)
        running2 = job_runner.submit(a, "diagram", {"name": "dbsignal", "block": True})
        self.assertTrue(started_ev.wait(3.0))
        with history_db._raw_connect(a) as conn:
            conn.execute("UPDATE jobs SET cancel_requested = TRUE, updated_at = now() WHERE id = %s", (running2["id"],))
            conn.commit()
        final2 = self._wait_status(a, running2["id"], "cancelled")
        self.assertIsNone(final2["result"])
        self.assertTrue(saw_cancel.is_set())

    def test_uncooperative_handler_cancel_is_abandoned_after_grace(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="1", ZIVO_PI_MAX_PER_TENANT="1",
                      ZIVO_JOB_POLL_INTERVAL="0.02", ZIVO_JOB_TIMEOUT_GRACE="0.12")
        started = threading.Event()

        def handler(schema, payload, ctx):
            started.set()
            time.sleep(3.0)
            return {"late": True}

        job_runner.register_handler("diagram", handler)
        a = self.schemas[0]
        job = job_runner.submit(a, "diagram", {}, deadline_sec=20)
        self.assertTrue(started.wait(3.0))
        t0 = time.time()
        job_runner.cancel(a, job["id"])
        final = self._wait_status(a, job["id"], "cancelled", timeout=3.0)
        elapsed = time.time() - t0
        self.assertLess(elapsed, 1.5)
        self.assertIsNone(final["result"])
        self.assertTrue(final["cancel_requested"])

    def test_deadline_timeout_cooperative_uncooperative_and_expired_pending(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="1", ZIVO_PI_MAX_PER_TENANT="1",
                      ZIVO_JOB_POLL_INTERVAL="0.02", ZIVO_JOB_TIMEOUT_GRACE="0.12")
        a = self.schemas[0]
        coop_saw = threading.Event()

        def handler(schema, payload, ctx):
            mode = payload.get("mode")
            if mode == "coop":
                ctx.cancel_event.wait(5.0)
                coop_saw.set()
                return {"ignored": True}
            if mode == "sleep":
                time.sleep(3.0)
                return {"late": True}
            return {"ok": True}

        job_runner.register_handler("diagram", handler)
        j1 = job_runner.submit(a, "diagram", {"mode": "coop"}, deadline_sec=0.2)
        f1 = self._wait_status(a, j1["id"], "failed", timeout=4.0)
        self.assertIn("timed out", f1["error"].lower())
        self.assertEqual(f1["result"], {"error_code": "timeout"})
        self.assertEqual(f1["progress"], 100)
        self.assertEqual(f1["attempts"], 1)
        self.assertIsNotNone(f1["finished_at"])
        self.assertEqual(_row(a, j1["id"])["payload"], {})
        self.assertTrue(coop_saw.wait(1.0))

        t0 = time.time()
        j2 = job_runner.submit(a, "diagram", {"mode": "sleep"}, deadline_sec=0.2)
        f2 = self._wait_status(a, j2["id"], "failed", timeout=4.0)
        elapsed = time.time() - t0
        self.assertIn("timed out", f2["error"].lower())
        self.assertEqual(f2["result"], {"error_code": "timeout"})
        self.assertLess(elapsed, 2.0, "uncooperative handler should be abandoned after deadline + grace")

        # Pending job whose deadline passes before it can start is swept to failed timeout.
        job_runner.pause_for_tests()
        j3 = job_runner.submit(a, "diagram", {"mode": "ok"}, deadline_sec=0.08)
        time.sleep(0.12)
        job_runner.resume_for_tests()
        f3 = self._wait_status(a, j3["id"], "failed", timeout=3.0)
        self.assertIn("timed out", f3["error"].lower())
        self.assertEqual(f3["result"], {"error_code": "timeout"})
        self.assertEqual(f3["attempts"], 0)

    def test_progress_extends_audiobook_deadline_while_work_continues(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="1", ZIVO_PI_MAX_PER_TENANT="1",
                      ZIVO_JOB_POLL_INTERVAL="0.02", ZIVO_JOB_TIMEOUT_GRACE="0.12")
        a = self.schemas[0]

        def handler(schema, payload, ctx):
            for pct in (10, 40, 70, 95):
                ctx.update_progress(pct)
                time.sleep(0.12)
            return {"finished": True}

        job_runner.register_handler("diagram", handler)
        job = job_runner.submit(a, "diagram", {}, deadline_sec=0.25)
        final = self._wait_status(a, job["id"], "ready", timeout=4.0)
        self.assertEqual(final["result"], {"finished": True})
        row = _row(a, job["id"])
        self.assertIsNotNone(row["deadline_at"])
        self.assertGreater(row["deadline_at"], row["created_at"])

    def test_result_cap_domain_errors_and_no_handler(self):
        self._set_env(ZIVO_JOB_POLL_INTERVAL="0.02")
        job_runner.pause_for_tests()

        def handler(schema, payload, ctx):
            mode = payload.get("mode")
            if mode == "big":
                return {"blob": "x" * (256 * 1024 + 50)}
            if mode == "bad":
                return {"bad": {1, 2}}
            if mode == "non_dict":
                return ["not", "dict"]
            if mode == "runtime":
                raise RuntimeError("boom\nsecond line")
            if mode == "key":
                raise KeyError("secret-key-detail")
            if mode == "none":
                return None
            return {"ok": True}

        job_runner.register_handler("diagram", handler)
        a = self.schemas[0]
        job_runner.resume_for_tests()

        big = job_runner.submit(a, "diagram", {"mode": "big"})
        f = self._wait_status(a, big["id"], "failed")
        self.assertIn("result_too_large", f["error"])
        self.assertEqual(f["result"], {"error_code": "result_too_large"})
        self.assertEqual(_row(a, big["id"])["payload"], {})

        bad = job_runner.submit(a, "diagram", {"mode": "bad"})
        f = self._wait_status(a, bad["id"], "failed")
        self.assertEqual(f["result"], {"error_code": "result_invalid"})
        self.assertIn("result_invalid", f["error"])

        nd = job_runner.submit(a, "diagram", {"mode": "non_dict"})
        f = self._wait_status(a, nd["id"], "failed")
        self.assertEqual(f["result"], {"error_code": "result_invalid"})

        rt = job_runner.submit(a, "diagram", {"mode": "runtime"})
        f = self._wait_status(a, rt["id"], "failed")
        self.assertIn("boom second line", f["error"])
        self.assertEqual(f["result"], {"error_code": "error"})
        self.assertNotIn("Traceback", f["error"])

        ky = job_runner.submit(a, "diagram", {"mode": "key"})
        f = self._wait_status(a, ky["id"], "failed")
        self.assertIn("Job failed", f["error"])
        self.assertNotIn("secret-key-detail", f["error"])
        self.assertEqual(f["result"], {"error_code": "error"})

        nn = job_runner.submit(a, "diagram", {"mode": "none"})
        f = self._wait_status(a, nn["id"], "ready")
        self.assertEqual(f["result"], {})

        # Handler unregistered between submit and execution -> failed no_handler.
        job_runner.pause_for_tests()
        job_runner.register_handler("pregen_hint", lambda s, p, c: {"ok": True})
        nh = job_runner.submit(a, "pregen_hint", {"x": 1})
        job_runner.unregister_handler("pregen_hint")
        job_runner.resume_for_tests()
        f = self._wait_status(a, nh["id"], "failed")
        self.assertEqual(f["result"], {"error_code": "no_handler"})
        self.assertIn("no handler", f["error"].lower())

    def test_startup_reconciliation_across_schemas_and_lazy_once(self):
        job_runner.pause_for_tests()
        a, b = self.schemas

        def seed(schema, jid, status, boot):
            with history_db._raw_connect(schema) as conn:
                conn.execute(
                    "INSERT INTO jobs (id, kind, status, priority, progress, payload, result, error, "
                    "cancel_requested, attempts, max_attempts, owner_boot, created_at, updated_at, started_at) "
                    "VALUES (%s, 'diagram', %s, 0, 10, '{\"x\": 1}'::jsonb, NULL, '', FALSE, 1, 1, %s, "
                    "now(), now(), CASE WHEN %s = 'running' THEN now() ELSE NULL END)",
                    (jid, status, boot, status),
                )
                conn.commit()

        old_pending_a = uuid.uuid4().hex
        old_running_a = uuid.uuid4().hex
        old_running_b = uuid.uuid4().hex
        cur_pending_a = uuid.uuid4().hex
        old_ready_a = uuid.uuid4().hex
        seed(a, old_pending_a, "pending", "oldboot")
        seed(a, old_running_a, "running", "oldboot")
        seed(b, old_running_b, "running", "oldboot")
        seed(a, cur_pending_a, "pending", job_runner.BOOT_ID)
        seed(a, old_ready_a, "ready", "oldboot")

        res = job_runner.reconcile_on_startup()
        self.assertTrue(res["ok"])
        self.assertEqual(res["failed"], 3)
        self.assertEqual(res["schemas"].get(a), 2)
        self.assertEqual(res["schemas"].get(b), 1)
        for sc, jid in ((a, old_pending_a), (a, old_running_a), (b, old_running_b)):
            row = _row(sc, jid)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["error"], "Interrupted by server restart")
            self.assertEqual(row["result"], {"error_code": "interrupted"})
            self.assertEqual(row["payload"], {})
            self.assertEqual(row["progress"], 100)
            self.assertIsNotNone(row["finished_at"])
        self.assertEqual(_row(a, cur_pending_a)["status"], "pending")
        self.assertEqual(_row(a, old_ready_a)["status"], "ready")
        self.assertEqual(job_runner.reconcile_on_startup()["failed"], 0)

        # Lazy reconciliation runs once per process on worker start.
        lazy_old = uuid.uuid4().hex
        seed(b, lazy_old, "running", "olderboot")
        job_runner.reset_for_tests(clear_handlers=False)
        job_runner.pause_for_tests()
        job_runner.resume_for_tests()
        self._wait(lambda: _row(b, lazy_old)["status"] == "failed", msg="lazy reconciliation")
        self.assertEqual(_row(b, lazy_old)["error"], "Interrupted by server restart")

    def test_feature_jobs_routes_and_tenant_isolation(self):
        job_runner.pause_for_tests()
        job_runner.register_handler("diagram", lambda s, p, c: {"ok": True})
        a, b = self.schemas
        j1 = job_runner.submit(a, "diagram", {"n": 1}, session_id="sess", message_id=2)
        j2 = job_runner.submit(a, "diagram", {"n": 2})

        def routes():
            h = _FakeHandler("/api/jobs?kind=diagram&limit=5")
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

            h = _FakeHandler("/api/jobs/" + "0" * 32)
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/" + "0" * 32))
            self.assertEqual(h.code, 404)
            self.assertFalse(h.body["ok"])

            h = _FakeHandler("/api/jobs/not-a-valid-id")
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/not-a-valid-id"))
            self.assertEqual(h.code, 404)

            h = _FakeHandler("/api/jobs/" + j1["id"] + "/cancel")
            self.assertFalse(feature_jobs.handle_get(h, "/api/jobs/" + j1["id"] + "/cancel"))

            h = _FakeHandler("/api/diagram_job")
            self.assertFalse(feature_jobs.handle_get(h, "/api/diagram_job"))
            self.assertFalse(feature_jobs.handle_get(h, "/api/diagram_job/x"))

            # Cancel pending (idempotent).
            path = "/api/jobs/" + j1["id"] + "/cancel"
            h = _FakeHandler(path)
            self.assertTrue(feature_jobs.handle_post_json(h, path, {}))
            self.assertEqual(h.code, 200)
            self.assertEqual(h.body, {"ok": True, "id": j1["id"], "status": "cancelled", "cancelled": True})
            h = _FakeHandler(path)
            self.assertTrue(feature_jobs.handle_post_json(h, path, {}))
            self.assertEqual(h.body, {"ok": True, "id": j1["id"], "status": "cancelled", "cancelled": True})

            h = _FakeHandler("/api/jobs/" + "0" * 32 + "/cancel")
            self.assertTrue(feature_jobs.handle_post_json(h, "/api/jobs/" + "0" * 32 + "/cancel", {}))
            self.assertEqual(h.code, 404)

            h = _FakeHandler("/api/jobs/zzz/cancel")
            self.assertTrue(feature_jobs.handle_post_json(h, "/api/jobs/zzz/cancel", {}))
            self.assertEqual(h.code, 404)

            h = _FakeHandler("/api/jobs")
            self.assertFalse(feature_jobs.handle_post_json(h, "/api/jobs", {"kind": "diagram"}))
            self.assertFalse(feature_jobs.handle_post_json(h, "/api/diagram_job", {}))
            self.assertFalse(feature_jobs.handle_post_json(h, "/api/diagram_job/cancel", {}))

        _as(a, routes)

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

        _as(b, routes_b)

        # Run the remaining job so the route can return a ready job too.
        job_runner.resume_for_tests()
        final = self._wait_status(a, j2["id"], "ready")
        self.assertEqual(final["result"], {"ok": True})

        def ready_route():
            h = _FakeHandler("/api/jobs/" + j2["id"])
            self.assertTrue(feature_jobs.handle_get(h, "/api/jobs/" + j2["id"]))
            self.assertEqual(h.code, 200)
            self.assertEqual(h.body["job"]["status"], "ready")
            self.assertEqual(h.body["job"]["result"], {"ok": True})

        _as(a, ready_route)

    def test_central_queue_indexes_all_kinds_and_skips_capped_tenant(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="2", ZIVO_PI_MAX_PER_TENANT="1", ZIVO_JOB_POLL_INTERVAL="0.02")
        a, b = self.schemas
        job_runner.pause_for_tests()
        both_started = threading.Event()
        gate = threading.Event()
        active_schemas = []
        lock = threading.Lock()

        def handler(schema, payload, ctx):
            with lock:
                active_schemas.append(schema)
                if len(active_schemas) >= 2:
                    both_started.set()
            gate.wait(4.0)
            return {"ok": True, "schema": schema}

        job_runner.register_handler("notes_generate", handler)
        # Seed an orphan queue row that points to a missing job to ensure cleanup.
        orphan_id = uuid.uuid4().hex
        with history_db._raw_connect("public") as conn:
            conn.execute(
                "INSERT INTO public.job_queue (job_id, schema_name, kind, status, priority, payload) "
                "VALUES (%s, %s, 'notes_generate', 'pending', 99, '{}'::jsonb)",
                (orphan_id, a),
            )
            conn.commit()
        a1 = job_runner.submit(a, "notes_generate", {"n": 1})
        a2 = job_runner.submit(a, "notes_generate", {"n": 2})
        a3 = job_runner.submit(a, "notes_generate", {"n": 3})
        b1 = job_runner.submit(b, "notes_generate", {"n": 4})

        with history_db._raw_connect("public") as conn:
            qrows = conn.execute(
                "SELECT job_id, kind, status FROM public.job_queue WHERE job_id = ANY(%s)",
                ([a1["id"], a2["id"], a3["id"], b1["id"]],),
            ).fetchall()
        self.assertEqual(len(qrows), 4)
        self.assertTrue(all(r["kind"] == "notes_generate" and r["status"] == "pending" for r in qrows))

        job_runner.resume_for_tests()
        self.assertTrue(both_started.wait(4.0), "tenant B must not be starved behind capped tenant A")
        self.assertEqual(sorted(active_schemas[:2]), sorted([a, b]))
        gate.set()
        for sc, jid in ((a, a1["id"]), (a, a2["id"]), (a, a3["id"]), (b, b1["id"])):
            self.assertEqual(self._wait_status(sc, jid, "ready")["status"], "ready")
        with history_db._raw_connect("public") as conn:
            orphan = conn.execute("SELECT job_id FROM public.job_queue WHERE job_id = %s", (orphan_id,)).fetchone()
        self.assertIsNone(orphan)

    def test_graceful_shutdown_requeues_resumable_and_fails_legacy(self):
        self._set_env(ZIVO_PI_MAX_CONCURRENT="2", ZIVO_PI_MAX_PER_TENANT="2", ZIVO_JOB_POLL_INTERVAL="0.02")
        a = self.schemas[0]
        started_res = threading.Event()
        started_leg = threading.Event()
        saw_shutdown = {"res": False}

        def res_handler(schema, payload, ctx):
            started_res.set()
            ctx.cancel_event.wait(5.0)
            saw_shutdown["res"] = bool(getattr(ctx, "shutting_down", False))
            return {"ok": False, "interrupted": True}

        def leg_handler(schema, payload, ctx):
            started_leg.set()
            ctx.cancel_event.wait(5.0)
            return {"ok": False}

        job_runner.register_handler("audio_lesson", res_handler)
        job_runner.register_handler("diagram", leg_handler)
        rj = job_runner.submit(a, "audio_lesson", {"lesson_id": 42})
        lj = job_runner.submit(a, "diagram", {"question": "Why?"})
        self.assertTrue(started_res.wait(4.0))
        self.assertTrue(started_leg.wait(4.0))

        job_runner.graceful_shutdown(timeout=5.0)
        self.assertTrue(saw_shutdown["res"], "handler should distinguish shutdown from user cancel")

        rrow = _row(a, rj["id"])
        self.assertEqual(rrow["status"], "pending")
        self.assertEqual(rrow["payload"], {"lesson_id": 42})
        self.assertEqual(rrow["resume_count"], 1)
        with history_db._raw_connect("public") as conn:
            qrow = conn.execute("SELECT status FROM public.job_queue WHERE job_id = %s", (rj["id"],)).fetchone()
        self.assertEqual(qrow["status"], "pending")

        lrow = _row(a, lj["id"])
        self.assertEqual(lrow["status"], "failed")
        self.assertEqual(lrow["result"], {"error_code": "interrupted"})
        self.assertEqual(lrow["error"], "Interrupted by server restart")

    def test_reap_expired_leases_and_prune_queue(self):
        job_runner.pause_for_tests()
        a = self.schemas[0]
        job_runner.register_handler("audio_lesson", lambda s, p, c: {"ok": True})
        job_runner.register_handler("diagram", lambda s, p, c: {"ok": True})
        expired_res = job_runner.submit(a, "audio_lesson", {"lesson_id": 9})
        expired_leg = job_runner.submit(a, "diagram", {"x": 1})
        live_res = job_runner.submit(a, "audio_lesson", {"lesson_id": 10})
        old_done = job_runner.submit(a, "diagram", {"x": 2})

        with history_db._raw_connect(a) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', owner_boot = 'dead-1', lease_owner = 'dead-1', "
                "lease_expires_at = now() - interval '30 seconds' WHERE id = ANY(%s)",
                ([expired_res["id"], expired_leg["id"]],),
            )
            conn.execute(
                "UPDATE jobs SET status = 'running', owner_boot = 'live-1', lease_owner = 'live-1', "
                "lease_expires_at = now() + interval '5 minutes' WHERE id = %s",
                (live_res["id"],),
            )
            conn.execute("UPDATE jobs SET status = 'ready' WHERE id = %s", (old_done["id"],))
            conn.execute(
                "UPDATE public.job_queue SET status = 'running', lease_owner = 'dead-1', "
                "lease_expires_at = now() - interval '30 seconds' WHERE job_id = ANY(%s)",
                ([expired_res["id"], expired_leg["id"]],),
            )
            conn.execute(
                "UPDATE public.job_queue SET status = 'running', lease_owner = 'live-1', "
                "lease_expires_at = now() + interval '5 minutes' WHERE job_id = %s",
                (live_res["id"],),
            )
            conn.execute(
                "UPDATE public.job_queue SET status = 'ready', updated_at = now() - interval '30 days' "
                "WHERE job_id = %s",
                (old_done["id"],),
            )
            conn.commit()

        stats = job_runner.pending_stats()
        self.assertGreaterEqual(stats["running"], 3)
        self.assertGreaterEqual(stats["expired_leases"], 2)

        reaped = job_runner.reap_expired_leases()
        self.assertTrue(reaped["ok"])
        self.assertEqual(reaped["requeued"], 1)
        self.assertEqual(reaped["failed"], 1)
        self.assertEqual(_row(a, expired_res["id"])["status"], "pending")
        self.assertEqual(_row(a, expired_leg["id"])["status"], "failed")
        self.assertEqual(_row(a, live_res["id"])["status"], "running")

        pruned = job_runner.prune_completed_queue(days=14)
        self.assertGreaterEqual(pruned, 1)
        with history_db._raw_connect("public") as conn:
            self.assertIsNone(
                conn.execute("SELECT job_id FROM public.job_queue WHERE job_id = %s", (old_done["id"],)).fetchone()
            )
            self.assertIsNotNone(
                conn.execute("SELECT job_id FROM public.job_queue WHERE job_id = %s", (expired_res["id"],)).fetchone()
            )

    def test_lanes_prevent_bulk_jobs_from_starving_fast_jobs(self):
        saved_lanes = {k: os.environ.get(k) for k in (
            "ZIVO_WORKER_LANES", "ZIVO_WORKER_FAST_CONCURRENCY",
            "ZIVO_WORKER_MEDIA_CONCURRENCY", "ZIVO_WORKER_BULK_CONCURRENCY",
        )}
        try:
            self._set_env(
                ZIVO_WORKER_LANES="all",
                ZIVO_WORKER_FAST_CONCURRENCY="1",
                ZIVO_WORKER_MEDIA_CONCURRENCY="1",
                ZIVO_WORKER_BULK_CONCURRENCY="1",
                ZIVO_PI_MAX_PER_TENANT="2",
                ZIVO_JOB_POLL_INTERVAL="0.02",
            )
            a = self.schemas[0]
            bulk_started = threading.Event()
            release_bulk = threading.Event()

            def bulk_handler(schema, payload, ctx):
                bulk_started.set()
                release_bulk.wait(5.0)
                return {"ok": True, "lane": "bulk"}

            def fast_handler(schema, payload, ctx):
                return {"ok": True, "lane": "fast"}

            job_runner.register_handler("mcq_generate", bulk_handler)
            job_runner.register_handler("diagram", fast_handler)
            bulk = job_runner.submit(a, "mcq_generate", {"pack_id": 1})
            self.assertTrue(bulk_started.wait(4.0))

            fast = job_runner.submit(a, "diagram", {"q": "fast"})
            fast_done = self._wait_status(a, fast["id"], "ready", timeout=3.0)
            self.assertEqual(fast_done["result"], {"ok": True, "lane": "fast"})
            self.assertEqual(job_runner.get(a, bulk["id"])["status"], "running")

            release_bulk.set()
            self.assertEqual(self._wait_status(a, bulk["id"], "ready", timeout=3.0)["status"], "ready")
        finally:
            job_runner.reset_for_tests()
            for k, v in saved_lanes.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_transient_failure_retries_with_backoff_and_succeeds(self):
        saved = os.environ.get("ZIVO_JOB_RETRY_BACKOFF_SEC")
        saved_idle = os.environ.get("ZIVO_JOB_IDLE_FALLBACK_SEC")
        try:
            self._set_env(ZIVO_JOB_RETRY_BACKOFF_SEC="0.08", ZIVO_JOB_POLL_INTERVAL="0.02",
                          ZIVO_JOB_IDLE_FALLBACK_SEC="0.05")
            a = self.schemas[0]
            seen = {"n": 0}

            def flaky_handler(schema, payload, ctx):
                seen["n"] += 1
                if seen["n"] < 3:
                    raise RuntimeError("temporary upstream blip %d" % seen["n"])
                return {"ok": True, "attempt": ctx.attempts}

            job_runner.register_handler("notes_generate", flaky_handler)
            job = job_runner.submit(a, "notes_generate", {"x": 1}, max_attempts=3)
            final = self._wait_status(a, job["id"], "ready", timeout=8.0)
            self.assertEqual(seen["n"], 3)
            self.assertEqual(final["attempts"], 3)
            self.assertEqual(final["result"], {"ok": True, "attempt": 3})
        finally:
            if saved is None:
                os.environ.pop("ZIVO_JOB_RETRY_BACKOFF_SEC", None)
            else:
                os.environ["ZIVO_JOB_RETRY_BACKOFF_SEC"] = saved
            if saved_idle is None:
                os.environ.pop("ZIVO_JOB_IDLE_FALLBACK_SEC", None)
            else:
                os.environ["ZIVO_JOB_IDLE_FALLBACK_SEC"] = saved_idle

    def test_worker_heartbeats_and_fleet_stats(self):
        wid = "test-worker-" + uuid.uuid4().hex[:8]
        job_runner.upsert_worker_heartbeat(wid, lanes="fast,media,bulk", concurrency=6)
        try:
            stats = job_runner.fleet_stats(max_worker_age_sec=60)
            self.assertGreaterEqual(stats["active_workers"], 1)
            self.assertGreaterEqual(stats["total_concurrency"], 6)
            self.assertIn("by_lane", stats)
        finally:
            job_runner.remove_worker_heartbeat(wid)
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT worker_id FROM public.worker_heartbeats WHERE worker_id = %s",
                (wid,),
            ).fetchone()
        self.assertIsNone(row)

    def test_reset_for_tests_stops_worker_threads(self):
        job_runner.register_handler("diagram", lambda s, p, c: {"ok": True})
        job_runner.submit(self.schemas[0], "diagram", {})
        self._wait(lambda: any(t.name.startswith("zivo-job-") for t in threading.enumerate()),
                   msg="worker threads to start")
        job_runner.reset_for_tests()
        alive = [t.name for t in threading.enumerate()
                 if t.name.startswith("zivo-job-") and "run-" not in t.name and t.is_alive()]
        self.assertEqual(alive, [])


if __name__ == "__main__":
    unittest.main()
