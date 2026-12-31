#!/usr/bin/env python3
"""Integration tests for ETA self-healing: signals, actuators, verification, circuits, watchdog."""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import eta  # noqa: E402
import history_db  # noqa: E402
from eta import JobStatus, JobWorkload, eta_scheduler, submit_job  # noqa: E402
from eta.db import eta_connect  # noqa: E402
from eta.healing import (  # noqa: E402
    detect_orphan_children,
    detect_stuck_queues,
    healing_mode,
    reset_metrics_for_tests,
    run_healing_pass,
)
from eta.lease import reap_expired_leases  # noqa: E402
from eta.metrics import WorkerMetrics  # noqa: E402
from eta.registry import clear_handlers_for_tests, list_handlers  # noqa: E402
from eta.scheduler_registry import clear_schedules_for_tests, list_scheduler_definitions  # noqa: E402
from eta.scheduler_runtime import (  # noqa: E402
    SCHEDULER_OWNER_ID,
    _reserve_due_schedules,
    reconcile_scheduler_definitions,
    run_due_schedules,
)
from eta.schema import ensure_tables, reset_schema_cache  # noqa: E402
from eta.worker_core import retry_delay_for_attempt  # noqa: E402
from eta.workers import WorkerPresence, list_fresh_workers, prune_stale_workers  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _truncate_all() -> None:
    ensure_tables()
    with eta_connect() as conn:
        with conn.transaction():
            conn.execute(
                "TRUNCATE TABLE public.eta_dead_letters, public.eta_healing_actions, "
                "public.eta_job_circuits, public.eta_workers, public.eta_job_dependencies, "
                "public.eta_jobs, public.eta_executions, public.eta_schedules CASCADE"
            )
            conn.execute("DELETE FROM public.tenant_schedules")
            conn.execute("DELETE FROM public.webhook_outbox")


def _insert_execution(conn, *, status: str = "running") -> str:
    eid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO public.eta_executions (id, name, mode, status, priority, schema_name) "
        "VALUES (%s, 'heal.exec', 'dag', %s, 'MEDIUM', 'public')",
        (eid, status),
    )
    return eid


def _insert_job(
    conn,
    *,
    name: str = "heal.job",
    status: str = "failed",
    workload: str = "io",
    error: str | None = "boom",
    attempts: int = 1,
    max_attempts: int = 1,
    heal_count: int = 0,
    execution_id: str | None = None,
    payload: dict | None = None,
    cancel_requested: bool = False,
    created_at_sql: str | None = None,
    updated_at_sql: str | None = None,
    lease_id: str | None = None,
    lease_expired: bool = False,
    locked_by: str | None = None,
    run_after_sql: str | None = None,
) -> str:
    jid = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO public.eta_jobs (
            id, name, status, workload, priority, schema_name, execution_id, payload, error,
            attempts, max_attempts, heal_count, cancel_requested, lease_id, lease_expires_at,
            locked_by, locked_at, run_after, created_at, updated_at
        )
        VALUES (
            %s, %s, %s, %s, 'MEDIUM', 'public', %s, %s, %s,
            %s, %s, %s, %s, %s,
            CASE WHEN %s THEN now() - interval '10 seconds' ELSE NULL END,
            %s, CASE WHEN %s THEN now() - interval '10 seconds' ELSE NULL END,
            """ + (run_after_sql or "NULL") + """,
            COALESCE(""" + (created_at_sql or "NULL") + """, now()),
            COALESCE(""" + (updated_at_sql or "NULL") + """, now())
        )
        """,
        (
            jid, name, status, workload, execution_id, Jsonb(payload or {}), error,
            attempts, max_attempts, heal_count, cancel_requested, lease_id, lease_expired,
            locked_by, locked_by is not None,
        ),
    )
    return jid


def _job_row(job_id: str) -> dict:
    with eta_connect() as conn:
        return dict(conn.execute("SELECT * FROM public.eta_jobs WHERE id = %s", (job_id,)).fetchone())


def _audit_rows(conn, *, signal: str | None = None) -> list[dict]:
    if signal:
        rows = conn.execute(
            "SELECT * FROM public.eta_healing_actions WHERE signal = %s ORDER BY id ASC", (signal,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM public.eta_healing_actions ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def _clear_audit() -> None:
    with eta_connect() as conn:
        with conn.transaction():
            conn.execute("DELETE FROM public.eta_healing_actions")


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class EtaSelfHealingTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
        os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
        for key in (
            "ETA_HEALING_MODE",
            "ETA_HEALING_ENABLED",
            "ETA_HEALING_COOLDOWN_SECONDS",
            "ETA_HEALING_VERIFY_SECONDS",
            "ETA_HEALING_MAX_REQUEUES",
            "ETA_HEALING_QUEUE_STUCK_SECONDS",
            "ETA_HEALING_WORKER_STALE_SECONDS",
            "ETA_WATCHDOG_STALE_SEC",
            "ETA_WATCHDOG_ENABLED",
        ):
            os.environ.pop(key, None)
        reset_schema_cache()
        clear_handlers_for_tests()
        clear_schedules_for_tests()
        reset_metrics_for_tests()
        _truncate_all()

    def tearDown(self) -> None:
        for key in (
            "ETA_HEALING_MODE",
            "ETA_HEALING_ENABLED",
            "ETA_HEALING_COOLDOWN_SECONDS",
            "ETA_HEALING_VERIFY_SECONDS",
            "ETA_HEALING_MAX_REQUEUES",
            "ETA_HEALING_QUEUE_STUCK_SECONDS",
            "ETA_HEALING_WORKER_STALE_SECONDS",
            "ETA_WATCHDOG_STALE_SEC",
            "ETA_WATCHDOG_ENABLED",
            "ETA_RETRY_DELAY_SECONDS",
            "ETA_RETRY_BACKOFF",
        ):
            os.environ.pop(key, None)
        clear_handlers_for_tests()
        clear_schedules_for_tests()

    # ------------------------------------------------------------------
    # Presence, stuck queue, metrics, watchdog
    # ------------------------------------------------------------------
    def test_worker_presence_heartbeat_and_stuck_queue_alert(self) -> None:
        presence = WorkerPresence(worker_id="io-test-1", role="worker-io", workload="io", concurrency=4, interval_sec=60.0)
        self.assertTrue(presence.beat(active_jobs=2, force=True))
        self.assertFalse(presence.beat(active_jobs=2))

        with eta_connect() as conn:
            fresh = list_fresh_workers(conn, stale_sec=60.0)
            self.assertEqual(len(fresh), 1)
            self.assertEqual(fresh[0]["worker_id"], "io-test-1")
            self.assertEqual(fresh[0]["workload"], "io")

            # A queued job older than the threshold with a fresh worker is not "stuck".
            with conn.transaction():
                _insert_job(
                    conn, name="heal.queued", status="queued", attempts=0, max_attempts=3,
                    error=None, created_at_sql="now() - interval '30 minutes'",
                )
            self.assertEqual(detect_stuck_queues(conn), [])

            # Once the worker heartbeat is stale, the queue becomes a stuck-queue signal.
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_workers SET last_heartbeat = now() - interval '2 hours' WHERE worker_id = 'io-test-1'"
                )
            stuck = detect_stuck_queues(conn)
            self.assertEqual(len(stuck), 1)
            self.assertEqual(stuck[0]["workload"], "io")

            with conn.transaction():
                pruned = prune_stale_workers(conn, keep_seconds=60.0)
            self.assertEqual(pruned, 1)

        res = run_healing_pass(mode="enforce")
        self.assertEqual(res["alerts"], 1)
        with eta_connect() as conn:
            rows = _audit_rows(conn, signal="stuck_queues")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "alert_no_worker")
        self.assertEqual(rows[0]["outcome"], "escalated")
        self.assertEqual(rows[0]["target_id"], "io")

        # Cooldown prevents repeated alert rows on the next pass.
        res2 = run_healing_pass(mode="enforce")
        self.assertEqual(res2["alerts"], 0)
        with eta_connect() as conn:
            self.assertEqual(len(_audit_rows(conn, signal="stuck_queues")), 1)

    def test_readyz_reflects_db_health_and_watchdog_exits(self) -> None:
        met = WorkerMetrics(role="eta-heal-test")
        port = met.start_http_server(host="127.0.0.1", port=0, stale_sec=5.0)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read())["db_ready"])

            met.record_db_health(False)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=3)
            self.assertEqual(ctx.exception.code, 503)
            body = json.loads(ctx.exception.read())
            self.assertFalse(body["db_ready"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as resp:
                text = resp.read().decode("utf-8")
            self.assertIn("eta_worker_db_ready", text)
            self.assertIn('eta_worker_db_ready{role="eta-heal-test"} 0', text)

            met.record_db_health(True)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            met.stop()

        # Watchdog triggers exit_fn when the main loop heartbeat is stale.
        os.environ["ETA_WATCHDOG_STALE_SEC"] = "0.15"
        met2 = WorkerMetrics(role="eta-watchdog-test")
        exited = threading.Event()
        codes: list[int] = []

        def _exit(code: int) -> None:
            codes.append(int(code))
            exited.set()

        self.assertTrue(met2.start_watchdog(exit_fn=_exit, check_interval=0.05))
        met2._loop_heartbeat = time.monotonic() - 5.0
        try:
            self.assertTrue(exited.wait(timeout=2.0), "watchdog did not fire on stale loop")
            self.assertEqual(codes, [1])
        finally:
            met2.stop()

        # Kill switch disables the watchdog entirely.
        os.environ["ETA_WATCHDOG_ENABLED"] = "0"
        met3 = WorkerMetrics(role="eta-watchdog-off")
        self.assertFalse(met3.start_watchdog(exit_fn=_exit, check_interval=0.05))

    # ------------------------------------------------------------------
    # Execution drift / orphan DAG children / tenant schedule leases
    # ------------------------------------------------------------------
    def test_execution_drift_dry_run_then_enforce_and_verify(self) -> None:
        with eta_connect() as conn:
            with conn.transaction():
                eid = _insert_execution(conn, status="running")
                _insert_job(conn, name="heal.exec.node", status="failed", error="boom", execution_id=eid)

        dry = run_healing_pass(mode="dry_run")
        self.assertEqual(dry["signals"]["execution_drift"], 1)
        self.assertGreaterEqual(dry["dry_run"], 1)
        with eta_connect() as conn:
            ex = conn.execute("SELECT status FROM public.eta_executions WHERE id = %s", (eid,)).fetchone()
            self.assertEqual(ex["status"], "running")
            rows = _audit_rows(conn, signal="execution_drift")
        self.assertEqual(rows[0]["outcome"], "dry_run")
        self.assertTrue(rows[0]["dry_run"])

        _clear_audit()
        enforced = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(enforced["applied"], 1)
        with eta_connect() as conn:
            ex = conn.execute("SELECT status FROM public.eta_executions WHERE id = %s", (eid,)).fetchone()
            self.assertEqual(ex["status"], "failed")
            rows = _audit_rows(conn, signal="execution_drift")
        self.assertEqual(rows[-1]["outcome"], "applied")
        self.assertFalse(rows[-1]["dry_run"])
        self.assertIsNotNone(rows[-1]["verify_after"])

        # Make verification due: the execution is terminal now, so it verifies.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_healing_actions SET verify_after = now() - interval '1 second' "
                    "WHERE outcome = 'applied'"
                )
        verified = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(verified["verified"], 1)
        with eta_connect() as conn:
            rows = _audit_rows(conn, signal="execution_drift")
        self.assertEqual(rows[-1]["outcome"], "verified")
        self.assertIsNotNone(rows[-1]["verified_at"])

    def test_orphan_child_cancelled_and_tenant_schedule_lease_released(self) -> None:
        schema_name = "u_heal_" + uuid.uuid4().hex[:8]
        with eta_connect() as conn:
            with conn.transaction():
                eid = _insert_execution(conn, status="running")
                parent = _insert_job(conn, name="heal.parent", status="failed", error="root boom", execution_id=eid)
                child = _insert_job(conn, name="heal.child", status="queued", attempts=0, max_attempts=1, error=None, execution_id=eid)
                conn.execute(
                    "INSERT INTO public.eta_job_dependencies (job_id, depends_on_job_id) VALUES (%s, %s)",
                    (child, parent),
                )
                conn.execute(
                    "INSERT INTO public.tenant_schedules (schema_name, task_kind, target_id, next_run_at, lease_owner, lease_expires_at) "
                    "VALUES (%s, 'retention', '', now(), 'dead-scheduler', now() - interval '5 minutes')",
                    (schema_name,),
                )
            self.assertEqual(len(detect_orphan_children(conn)), 1)

        res = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(res["applied"], 2)
        with eta_connect() as conn:
            child_row = conn.execute("SELECT status, error FROM public.eta_jobs WHERE id = %s", (child,)).fetchone()
            self.assertEqual(child_row["status"], "cancelled")
            self.assertIn("Upstream dependency failed", str(child_row["error"] or ""))
            ex = conn.execute("SELECT status FROM public.eta_executions WHERE id = %s", (eid,)).fetchone()
            self.assertNotEqual(ex["status"], "running")
            ts = conn.execute(
                "SELECT lease_owner, lease_expires_at FROM public.tenant_schedules WHERE schema_name = %s",
                (schema_name,),
            ).fetchone()
            self.assertEqual(ts["lease_owner"], "")
            self.assertIsNone(ts["lease_expires_at"])
            self.assertEqual(len(_audit_rows(conn, signal="orphan_children")), 1)
            self.assertEqual(len(_audit_rows(conn, signal="expired_schedule_leases")), 1)

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_healing_actions SET verify_after = now() - interval '1 second' "
                    "WHERE outcome = 'applied'"
                )
                conn.execute("DELETE FROM public.tenant_schedules WHERE schema_name = %s", (schema_name,))
        verified = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(verified["verified"], 2)

    # ------------------------------------------------------------------
    # Poison quarantine, bounded requeue, circuit breaker
    # ------------------------------------------------------------------
    def test_poison_quarantine_and_bounded_infra_requeue(self) -> None:
        with eta_connect() as conn:
            with conn.transaction():
                p1 = _insert_job(conn, name="heal.poison", status="failed", error="ValueError: bad payload", attempts=2, max_attempts=2)
                p2 = _insert_job(conn, name="heal.poison", status="failed", error="ValueError: bad payload", attempts=2, max_attempts=2)
                r1 = _insert_job(
                    conn, name="heal.infra", status="failed", error="Worker lease expired; requeued for retry",
                    attempts=3, max_attempts=3, heal_count=0,
                )
                _insert_job(conn, name="heal.healthy", status="failed", error="deterministic bug", attempts=3, max_attempts=3)

        res = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(res["applied"], 2)
        with eta_connect() as conn:
            dl = conn.execute("SELECT job_id, signature FROM public.eta_dead_letters ORDER BY job_id").fetchall()
            self.assertEqual({str(r["job_id"]) for r in dl}, {p1, p2})
            r1_row = conn.execute(
                "SELECT status, heal_count, attempts, error, run_after FROM public.eta_jobs WHERE id = %s", (r1,)
            ).fetchone()
            self.assertEqual(r1_row["status"], "queued")
            self.assertEqual(int(r1_row["heal_count"]), 1)
            self.assertEqual(int(r1_row["attempts"]), 3)  # attempts are never reset by healing
            self.assertIsNotNone(r1_row["run_after"])
            healthy = conn.execute(
                "SELECT status FROM public.eta_jobs WHERE name = 'heal.healthy'"
            ).fetchone()
            self.assertEqual(healthy["status"], "failed")  # deterministic failures are never requeued
            poison_rows = _audit_rows(conn, signal="poison_signatures")
            self.assertEqual(len(poison_rows), 1)
            self.assertEqual(poison_rows[0]["action"], "quarantine_poison_jobs")
            self.assertEqual(poison_rows[0]["outcome"], "applied")

        # Poison signature no longer appears once quarantined.
        with eta_connect() as conn:
            self.assertEqual(len(conn.execute("SELECT 1 FROM public.eta_dead_letters").fetchall()), 2)

        # Fail the requeued job again; heal budget allows one more bounded requeue.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_jobs SET status = 'failed', error = 'Worker lease expired; requeued for retry', "
                    "attempts = 3, updated_at = now() WHERE id = %s",
                    (r1,),
                )
        _clear_audit()
        res2 = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(res2["applied"], 1)
        self.assertEqual(int(_job_row(r1)["heal_count"]), 2)

        # Third failure exceeds max heals: remains failed, no new applied requeue.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_jobs SET status = 'failed', error = 'Worker lease expired; requeued for retry', "
                    "attempts = 3, updated_at = now() WHERE id = %s",
                    (r1,),
                )
        _clear_audit()
        res3 = run_healing_pass(mode="enforce")
        self.assertEqual(res3["applied"], 0)
        self.assertEqual(_job_row(r1)["status"], "failed")
        self.assertEqual(int(_job_row(r1)["heal_count"]), 2)

    def test_requeue_verification_unresolved_opens_circuit(self) -> None:
        with eta_connect() as conn:
            with conn.transaction():
                j1 = _insert_job(
                    conn, name="heal.circuit", status="failed", error="Worker lease expired; requeued for retry",
                    attempts=3, max_attempts=3, heal_count=0,
                )
        first = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(first["applied"], 1)
        self.assertEqual(_job_row(j1)["status"], "queued")

        # Simulate the infra failure recurring before verification: the resolution check fails.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_jobs SET status = 'failed', error = 'Worker lease expired; requeued for retry', "
                    "attempts = 3, updated_at = now() WHERE id = %s",
                    (j1,),
                )
                conn.execute(
                    "UPDATE public.eta_healing_actions SET verify_after = now() - interval '1 second' "
                    "WHERE outcome = 'applied'"
                )
        verify_pass = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(verify_pass["unresolved"], 1)
        with eta_connect() as conn:
            rows = _audit_rows(conn, signal="requeue_candidates")
            self.assertEqual(rows[-1]["outcome"], "unresolved")
            circuits = conn.execute("SELECT signature, state FROM public.eta_job_circuits").fetchall()
            self.assertTrue(any(str(c["state"]) == "open" and str(c["signature"]).startswith("requeue:heal.circuit|") for c in circuits))

        # A fresh job with the same signature is blocked while the circuit is open.
        with eta_connect() as conn:
            with conn.transaction():
                _insert_job(
                    conn, name="heal.circuit", status="failed", error="Worker lease expired; requeued for retry",
                    attempts=3, max_attempts=3, heal_count=0,
                )
        blocked = run_healing_pass(mode="enforce")
        self.assertGreaterEqual(blocked["skipped_circuit"], 1)
        self.assertEqual(blocked["applied"], 0)

    # ------------------------------------------------------------------
    # Reaper cancel race + webhook outbox cleanup
    # ------------------------------------------------------------------
    def test_reaper_cancels_cancel_requested_job_and_drops_webhook_outbox(self) -> None:
        with eta_connect() as conn:
            with conn.transaction():
                cancelled_job = _insert_job(
                    conn, name="heal.cancel", status="running", workload="io", error=None,
                    attempts=1, max_attempts=3, cancel_requested=True,
                    lease_id=str(uuid.uuid4()), lease_expired=True, locked_by="dead-worker",
                )
                conn.execute(
                    "INSERT INTO public.webhook_outbox (schema_name, delivery_id, next_attempt_at) "
                    "VALUES ('public', 987654, now() - interval '1 second')"
                )
                webhook_job = _insert_job(
                    conn, name="zivo.webhook.deliver", status="running", workload="io", error=None,
                    attempts=3, max_attempts=3, payload={"schema_name": "public", "delivery_id": 987654},
                    lease_id=str(uuid.uuid4()), lease_expired=True, locked_by="dead-worker",
                )
        res = reap_expired_leases(retry_delay_sec=0.0)
        self.assertEqual(res.get("cancelled"), 1)
        self.assertEqual(res.get("failed"), 1)
        c_row = _job_row(cancelled_job)
        self.assertEqual(c_row["status"], "cancelled")
        self.assertEqual(c_row["status"], JobStatus.cancelled.value)
        w_row = _job_row(webhook_job)
        self.assertEqual(w_row["status"], "failed")
        with eta_connect() as conn:
            outbox = conn.execute(
                "SELECT 1 FROM public.webhook_outbox WHERE schema_name = 'public' AND delivery_id = 987654"
            ).fetchone()
        self.assertIsNone(outbox)

    def test_terminal_webhook_failure_drops_outbox_in_mark_job_failed(self) -> None:
        from eta.registry import eta as eta_decorator
        from eta.worker_core import claim_next_job, mark_job_failed

        @eta_decorator(name="zivo.webhook.deliver", workload=JobWorkload.io, max_attempts=1)
        def _handler(_payload: dict) -> dict:
            return {}

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO public.webhook_outbox (schema_name, delivery_id, next_attempt_at) "
                    "VALUES ('public', 123456, now() - interval '1 second')"
                )
        job = submit_job(
            name="zivo.webhook.deliver",
            payload={"schema_name": "public", "delivery_id": 123456},
            workload=JobWorkload.io,
            max_attempts=1,
        )
        claimed, _ = claim_next_job(workload=JobWorkload.io, worker_id="heal-test", lease_sec=30.0)
        self.assertEqual(claimed.id, job.id)
        ok, status = mark_job_failed(claimed, "permanent target error")
        self.assertTrue(ok)
        self.assertEqual(status, "failed")
        with eta_connect() as conn:
            outbox = conn.execute(
                "SELECT 1 FROM public.webhook_outbox WHERE schema_name = 'public' AND delivery_id = 123456"
            ).fetchone()
        self.assertIsNone(outbox)

    # ------------------------------------------------------------------
    # Scheduler lease protocol (crash retry instead of skipped tick)
    # ------------------------------------------------------------------
    def test_scheduler_lease_protocol_retries_after_crash(self) -> None:
        calls = {"n": 0}

        @eta_scheduler(key="test.heal.lease", every_seconds=60)
        def tick() -> None:
            calls["n"] += 1

        reconcile_scheduler_definitions()
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_schedules SET next_run_at = now() - interval '1 minute', "
                    "lease_owner = '', lease_expires_at = NULL"
                )
        now = datetime.now(timezone.utc)
        reserved, count = _reserve_due_schedules(now)
        self.assertEqual(count, 1)
        self.assertEqual(reserved[0].schedule_key, "test.heal.lease")
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT next_run_at, lease_owner, lease_expires_at FROM public.eta_schedules WHERE schedule_key = 'test.heal.lease'"
            ).fetchone()
            self.assertEqual(row["lease_owner"], SCHEDULER_OWNER_ID)
            self.assertIsNotNone(row["lease_expires_at"])
            # Crash before result recording: next_run_at must not have been advanced yet.
            overdue = conn.execute(
                "SELECT next_run_at < now() - interval '50 seconds' AS still_due FROM public.eta_schedules "
                "WHERE schedule_key = 'test.heal.lease'"
            ).fetchone()
            self.assertTrue(overdue["still_due"])

        # While the lease is active, another scheduler does not pick the row up.
        self.assertEqual(run_due_schedules(), 0)
        self.assertEqual(calls["n"], 0)

        # Simulate lease expiry after a crash: the schedule runs exactly once and advances.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_schedules SET lease_expires_at = now() - interval '1 second' "
                    "WHERE schedule_key = 'test.heal.lease'"
                )
        fired = run_due_schedules()
        self.assertEqual(fired, 1)
        self.assertEqual(calls["n"], 1)
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT last_run_at, next_run_at, lease_owner, lease_expires_at, last_error "
                "FROM public.eta_schedules WHERE schedule_key = 'test.heal.lease'"
            ).fetchone()
            self.assertIsNotNone(row["last_run_at"])
            self.assertEqual(row["lease_owner"], "")
            self.assertIsNone(row["lease_expires_at"])
            self.assertIsNone(row["last_error"])
            future = conn.execute(
                "SELECT next_run_at > now() + interval '30 seconds' AS advanced FROM public.eta_schedules "
                "WHERE schedule_key = 'test.heal.lease'"
            ).fetchone()
            self.assertTrue(future["advanced"])
        self.assertEqual(run_due_schedules(), 0)

    # ------------------------------------------------------------------
    # Scheduler registration, mode kill switch, metrics, handler timeouts
    # ------------------------------------------------------------------
    def test_healing_schedule_registration_and_mode_switches(self) -> None:
        os.environ.pop("ETA_HEALING_ENABLED", None)
        os.environ["ETA_HEALING_MODE"] = "dry_run"
        self.assertEqual(healing_mode(), "dry_run")
        os.environ["ETA_HEALING_MODE"] = "enforce"
        self.assertEqual(healing_mode(), "enforce")
        os.environ["ETA_HEALING_ENABLED"] = "0"
        self.assertEqual(healing_mode(), "off")
        off = run_healing_pass()
        self.assertEqual(off["mode"], "off")
        self.assertEqual(off["applied"], 0)
        os.environ.pop("ETA_HEALING_ENABLED", None)
        os.environ.pop("ETA_HEALING_MODE", None)

        import importlib

        import eta.schedules.maintenance

        importlib.reload(eta.schedules.maintenance)
        self.assertIn("eta.self_heal", list_scheduler_definitions())

        # Healing metrics surface through the worker metrics renderer.
        run_healing_pass(mode="dry_run")
        met = WorkerMetrics(role="scheduler")
        body = met.render_prometheus()
        self.assertIn("eta_heal_signals", body)

    def test_retry_backoff_grows_and_all_handlers_have_timeouts(self) -> None:
        os.environ["ETA_RETRY_DELAY_SECONDS"] = "1.0"
        os.environ["ETA_RETRY_BACKOFF"] = "1"
        d1 = retry_delay_for_attempt(1)
        d4 = retry_delay_for_attempt(4)
        self.assertGreater(d1, 0.4)
        self.assertLessEqual(d1, 1.0)
        self.assertGreaterEqual(d4, 4.0)
        self.assertLessEqual(d4, 8.0)
        os.environ["ETA_RETRY_BACKOFF"] = "0"
        self.assertEqual(retry_delay_for_attempt(4), 1.0)

        import importlib

        import eta.handlers.cpu
        import eta.handlers.io

        importlib.reload(eta.handlers.cpu)
        importlib.reload(eta.handlers.io)
        handlers = list_handlers()
        self.assertTrue(handlers)
        missing = [name for name, h in handlers.items() if h.timeout_sec is None]
        self.assertEqual(missing, [], f"handlers without timeout_sec: {missing}")


if __name__ == "__main__":
    unittest.main()
