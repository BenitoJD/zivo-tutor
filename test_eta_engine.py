"""Integration tests for Zivo's ETA engine (DAG, group, leases, scheduler, metrics)."""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import history_db  # noqa: E402
import tenant  # noqa: E402
import eta  # noqa: E402
from eta import (  # noqa: E402
    EtaDagEdge,
    EtaDagNode,
    EtaDagSpec,
    EtaDagValidationError,
    EtaExecutionStatus,
    JobPriority,
    JobStatus,
    JobWorkload,
    cancel_execution,
    ensure_tables,
    eta as eta_decorator,
    eta_scheduler,
    get_execution,
    get_job,
    get_parent_results,
    list_execution_jobs,
    reap_expired_leases,
    retry_failed_jobs,
    submit_dag,
    submit_group,
    submit_job,
)
from eta.db import eta_connect  # noqa: E402
from eta.lease import LeaseHeartbeat  # noqa: E402
from eta.metrics import WorkerMetrics  # noqa: E402
from eta.registry import clear_handlers_for_tests  # noqa: E402
from eta.scheduler_registry import clear_schedules_for_tests  # noqa: E402
from eta.scheduler_runtime import reconcile_scheduler_definitions, run_due_schedules  # noqa: E402
from eta.schema import reset_schema_cache  # noqa: E402
from eta.worker_core import claim_next_job, mark_job_succeeded  # noqa: E402
from eta.worker_cpu import run_eta_worker_cpu  # noqa: E402
from eta.worker_io import run_eta_worker_io  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _truncate_eta() -> None:
    ensure_tables()
    with eta_connect() as conn:
        with conn.transaction():
            conn.execute(
                "TRUNCATE TABLE public.eta_job_dependencies, public.eta_jobs, "
                "public.eta_executions, public.eta_schedules CASCADE"
            )


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class EtaEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
        os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
        reset_schema_cache()
        clear_handlers_for_tests()
        clear_schedules_for_tests()
        _truncate_eta()

    def test_native_zivo_handler_workload_split(self) -> None:
        import importlib

        import eta.handlers.cpu as cpu_handlers
        import eta.handlers.io as io_handlers

        importlib.reload(cpu_handlers)
        importlib.reload(io_handlers)
        handlers = eta.list_handlers()
        self.assertEqual(handlers["zivo.dag.diagram.verify_cpu"].workload, JobWorkload.cpu)
        self.assertEqual(handlers["zivo.dag.audiobook.encode_cpu"].workload, JobWorkload.cpu)
        self.assertEqual(handlers["zivo.dag.audio.normalize_cpu"].workload, JobWorkload.cpu)
        self.assertEqual(handlers["zivo.dag.audio_lesson.synth_io"].workload, JobWorkload.io)
        self.assertEqual(handlers["zivo.dag.mcq.batch_io"].workload, JobWorkload.io)
        self.assertEqual(handlers["zivo.studio.notes_generate"].workload, JobWorkload.io)

    def test_dag_validation_rejects_cycles_self_edges_and_bad_refs(self) -> None:
        from eta.executions import validate_dag

        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(name="", nodes=[EtaDagNode(key="a", name="x", payload={})]))
        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(name="empty", nodes=[]))
        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(
                name="dup",
                nodes=[EtaDagNode(key="a", name="x", payload={}), EtaDagNode(key="a", name="x", payload={})],
            ))
        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(
                name="self",
                nodes=[EtaDagNode(key="a", name="x", payload={})],
                edges=[EtaDagEdge("a", "a")],
            ))
        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(
                name="missing",
                nodes=[EtaDagNode(key="a", name="x", payload={})],
                edges=[EtaDagEdge("a", "ghost")],
            ))
        with self.assertRaises(EtaDagValidationError):
            validate_dag(EtaDagSpec(
                name="cycle",
                nodes=[
                    EtaDagNode(key="a", name="x", payload={}),
                    EtaDagNode(key="b", name="x", payload={}),
                    EtaDagNode(key="c", name="x", payload={}),
                ],
                edges=[EtaDagEdge("a", "b"), EtaDagEdge("b", "c"), EtaDagEdge("c", "a")],
            ))

    def test_pydantic_validation_dedupe_and_priority_order(self) -> None:
        class AddIn(BaseModel):
            x: int

        class AddOut(BaseModel):
            total: int

        @eta_decorator(name="math.add", workload=JobWorkload.io, input_model=AddIn, output_model=AddOut)
        def add_job(payload: AddIn) -> AddOut:
            return AddOut(total=payload.x + 1)

        with self.assertRaises(Exception):
            submit_job(name="math.add", payload={"x": "not-an-int"})

        j1 = submit_job(name="math.add", payload={"x": 1}, priority=JobPriority.LOW, dedupe_key="d1")
        j1_dup = submit_job(name="math.add", payload={"x": 99}, priority=JobPriority.LOW, dedupe_key="d1")
        self.assertEqual(j1.id, j1_dup.id)
        j2 = submit_job(name="math.add", payload={"x": 2}, priority=JobPriority.HIGH)
        j3 = submit_job(name="math.add", payload={"x": 3}, priority=JobPriority.MEDIUM)
        submit_job(
            name="math.add",
            payload={"x": 4},
            priority=JobPriority.HIGH,
            run_after=datetime.now(timezone.utc) + timedelta(minutes=10),
        )

        c1, _ = claim_next_job(workload=JobWorkload.io, worker_id="w1")
        c2, _ = claim_next_job(workload=JobWorkload.io, worker_id="w1")
        c3, _ = claim_next_job(workload=JobWorkload.io, worker_id="w1")
        c4 = claim_next_job(workload=JobWorkload.io, worker_id="w1")
        self.assertEqual([c1.id, c2.id, c3.id], [j2.id, j3.id, j1.id])
        self.assertIsNone(c4)

    def test_skip_locked_multi_worker_no_double_claim(self) -> None:
        @eta_decorator(name="noop.io", workload=JobWorkload.io)
        def noop(_payload: dict) -> dict:
            return {"ok": True}

        for i in range(20):
            submit_job(name="noop.io", payload={"i": i}, notify=False)

        claimed_ids: list[str] = []
        lock = threading.Lock()

        def grab_all(wid: int) -> None:
            while True:
                res = claim_next_job(workload=JobWorkload.io, worker_id=f"w-{wid}")
                if res is None:
                    return
                with lock:
                    claimed_ids.append(res[0].id)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(grab_all, range(4)))

        self.assertEqual(len(claimed_ids), 20)
        self.assertEqual(len(set(claimed_ids)), 20)

    def test_end_to_end_dag_across_cpu_and_io_workers_with_tenant(self) -> None:
        seen_schemas: dict[str, str] = {}

        @eta_decorator(name="pipe.extract_cpu", workload=JobWorkload.cpu)
        def extract(payload: dict) -> dict:
            seen_schemas["extract"] = tenant.current_schema()
            return {"text": payload["raw"].upper()}

        @eta_decorator(name="pipe.analyze_io", workload=JobWorkload.io)
        def analyze(payload: dict) -> dict:
            seen_schemas["analyze"] = tenant.current_schema()
            parents = get_parent_results()
            base_text = next(iter(parents.values()))["result"]["text"]
            return {"part": f"{payload['tag']}:{base_text}"}

        @eta_decorator(name="pipe.stitch_cpu", workload=JobWorkload.cpu)
        def stitch(_payload: dict) -> dict:
            seen_schemas["stitch"] = tenant.current_schema()
            parents = get_parent_results()
            parts = sorted(p["result"]["part"] for p in parents.values())
            return {"final": "|".join(parts)}

        spec = EtaDagSpec(
            name="audio-pipeline",
            priority=JobPriority.HIGH,
            nodes=[
                EtaDagNode(key="extract", name="pipe.extract_cpu", payload={"raw": "hello"}),
                EtaDagNode(key="a1", name="pipe.analyze_io", payload={"tag": "A"}),
                EtaDagNode(key="a2", name="pipe.analyze_io", payload={"tag": "B"}),
                EtaDagNode(key="stitch", name="pipe.stitch_cpu", payload={}),
            ],
            edges=[
                EtaDagEdge("extract", "a1"),
                EtaDagEdge("extract", "a2"),
                EtaDagEdge("a1", "stitch"),
                EtaDagEdge("a2", "stitch"),
            ],
        )
        ex = submit_dag(spec=spec, schema_name="u_testtenant01")

        stop = threading.Event()
        t_cpu = threading.Thread(
            target=run_eta_worker_cpu,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.1, "max_workers": 2},
            daemon=True,
        )
        t_io = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.1, "max_workers": 4},
            daemon=True,
        )
        t_cpu.start()
        t_io.start()

        deadline = time.monotonic() + 10.0
        final_ex = None
        while time.monotonic() < deadline:
            final_ex = get_execution(ex.id, schema_name="u_testtenant01")
            if final_ex and final_ex.status == EtaExecutionStatus.succeeded:
                break
            time.sleep(0.05)

        stop.set()
        t_cpu.join(timeout=3.0)
        t_io.join(timeout=3.0)

        self.assertIsNotNone(final_ex)
        self.assertEqual(final_ex.status, EtaExecutionStatus.succeeded)
        self.assertEqual(final_ex.succeeded_jobs, 4)
        self.assertEqual(seen_schemas, {
            "extract": "u_testtenant01",
            "analyze": "u_testtenant01",
            "stitch": "u_testtenant01",
        })
        jobs_by_key = {j.node_key: j for j in list_execution_jobs(ex.id)}
        self.assertEqual(jobs_by_key["stitch"].result, {"final": "A:HELLO|B:HELLO"})

    def test_failure_cascade_and_retry_with_cancelled_descendants(self) -> None:
        state = {"should_fail": True}

        @eta_decorator(name="dag.root", workload=JobWorkload.io, max_attempts=1)
        def root(_payload: dict) -> dict:
            if state["should_fail"]:
                raise RuntimeError("boom")
            return {"ok": True}

        @eta_decorator(name="dag.child", workload=JobWorkload.io, max_attempts=1)
        def child(_payload: dict) -> dict:
            parents = get_parent_results()
            ok = next(iter(parents.values()))["result"]["ok"]
            return {"child_ok": ok}

        ex = submit_dag(
            spec=EtaDagSpec(
                name="retry-test",
                nodes=[
                    EtaDagNode(key="root", name="dag.root", payload={}),
                    EtaDagNode(key="child", name="dag.child", payload={}),
                ],
                edges=[EtaDagEdge("root", "child")],
            )
        )

        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.1, "max_workers": 2},
            daemon=True,
        )
        t.start()

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            cur = get_execution(ex.id)
            if cur and cur.status == EtaExecutionStatus.partial_failed:
                break
            time.sleep(0.05)

        cur = get_execution(ex.id)
        self.assertEqual(cur.status, EtaExecutionStatus.partial_failed)
        self.assertEqual(cur.failed_jobs, 1)
        self.assertEqual(cur.cancelled_jobs, 1)

        # Flip root to succeed and retry including cascade-cancelled descendants.
        state["should_fail"] = False
        retried_ex, count = retry_failed_jobs(ex.id, retry_cancelled_descendants=True)
        self.assertEqual(count, 2)
        self.assertEqual(retried_ex.queued_jobs, 2)

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            cur = get_execution(ex.id)
            if cur and cur.status == EtaExecutionStatus.succeeded:
                break
            time.sleep(0.05)

        stop.set()
        t.join(timeout=3.0)
        self.assertEqual(cur.status, EtaExecutionStatus.succeeded)
        jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
        self.assertEqual(jobs["child"].result, {"child_ok": True})

    def test_group_and_cancel_execution(self) -> None:
        @eta_decorator(name="grp.item", workload=JobWorkload.io)
        def item(_payload: dict) -> dict:
            return {"ok": True}

        ex = submit_group(name="batch", job_name="grp.item", items=[{"i": i} for i in range(5)])
        self.assertEqual(ex.total_jobs, 5)
        self.assertEqual(ex.queued_jobs, 5)

        cancelled = cancel_execution(ex.id)
        self.assertEqual(cancelled.status, EtaExecutionStatus.cancelled)
        self.assertEqual(cancelled.cancelled_jobs, 5)

    def test_lease_heartbeat_cas_and_expired_reaper(self) -> None:
        @eta_decorator(name="lease.job", workload=JobWorkload.cpu, max_attempts=2)
        def job_fn(_payload: dict) -> dict:
            return {"ok": True}

        j = submit_job(name="lease.job", payload={})
        claimed, _ = claim_next_job(workload=JobWorkload.cpu, worker_id="dead-pod", lease_sec=30.0)
        self.assertEqual(claimed.id, j.id)

        # Heartbeat succeeds for matching lease_id.
        import uuid
        hb = LeaseHeartbeat(interval_sec=60.0, lease_sec=60.0)
        ev = threading.Event()
        hb.register(uuid.UUID(claimed.id), uuid.UUID(claimed.lease_id), ev, lease_sec=60.0)
        self.assertEqual(hb.beat_once(), set())
        self.assertFalse(ev.is_set())

        # Force lease expiration to simulate OOMKill.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_jobs SET lease_expires_at = now() - interval '10 seconds' WHERE id = %s",
                    (uuid.UUID(claimed.id),),
                )

        # Reaper requeues because attempts (1) < max_attempts (2).
        res1 = reap_expired_leases(retry_delay_sec=0.0)
        self.assertEqual(res1, {"requeued": 1, "failed": 0})
        after_requeue = get_job(j.id)
        self.assertEqual(after_requeue.status, JobStatus.queued)

        # Heartbeat now detects lost lease and sets cancel_event; stale completion rejected.
        lost = hb.beat_once()
        self.assertIn(uuid.UUID(claimed.id), lost)
        self.assertTrue(ev.is_set())
        self.assertFalse(mark_job_succeeded(claimed, {"stale": True}))

        # Second claim exhausts attempts (2 == max_attempts); reaper permanently fails.
        claimed2, _ = claim_next_job(workload=JobWorkload.cpu, worker_id="dead-pod-2", lease_sec=30.0)
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.eta_jobs SET lease_expires_at = now() - interval '10 seconds' WHERE id = %s",
                    (uuid.UUID(claimed2.id),),
                )
        res2 = reap_expired_leases()
        self.assertEqual(res2, {"requeued": 0, "failed": 1})
        self.assertEqual(get_job(j.id).status, JobStatus.failed)

    def test_listen_notify_wakes_worker_faster_than_poll(self) -> None:
        done = threading.Event()

        @eta_decorator(name="fast.ping", workload=JobWorkload.io)
        def ping(_payload: dict) -> dict:
            done.set()
            return {"pong": True}

        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 10.0, "max_workers": 1},
            daemon=True,
        )
        t.start()
        time.sleep(0.3)  # let LISTEN connect
        t0 = time.monotonic()
        submit_job(name="fast.ping", payload={})
        self.assertTrue(done.wait(timeout=3.0), "LISTEN/NOTIFY did not wake worker promptly")
        elapsed = time.monotonic() - t0
        stop.set()
        t.join(timeout=3.0)
        self.assertLess(elapsed, 2.0, f"expected push wakeup <2s, got {elapsed:.2f}s")

    def test_scheduler_reconcile_orphan_and_skip_locked(self) -> None:
        calls = {"ok": 0}

        @eta_scheduler(key="test.good", every_seconds=60)
        def good() -> None:
            calls["ok"] += 1

        @eta_scheduler(key="test.fail", every_seconds=60)
        def bad() -> None:
            raise RuntimeError("sched boom")

        r1 = reconcile_scheduler_definitions()
        self.assertEqual(r1["inserted"], 2)

        # Make both due immediately.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("UPDATE public.eta_schedules SET next_run_at = now() - interval '1 second'")

        fired = run_due_schedules()
        self.assertEqual(fired, 2)
        self.assertEqual(calls["ok"], 1)

        with eta_connect() as conn:
            rows = {r["schedule_key"]: r for r in conn.execute("SELECT * FROM public.eta_schedules").fetchall()}
        self.assertIsNotNone(rows["test.good"]["last_run_at"])
        self.assertIsNone(rows["test.good"]["last_error"])
        self.assertIn("sched boom", rows["test.fail"]["last_error"])

        # Remove test.fail -> marked orphaned & disabled; test.good stays active.
        clear_schedules_for_tests()

        @eta_scheduler(key="test.good", every_seconds=60)
        def good_again() -> None:
            calls["ok"] += 1

        r2 = reconcile_scheduler_definitions()
        self.assertEqual(r2["orphaned"], 1)
        with eta_connect() as conn:
            bad_row = conn.execute(
                "SELECT enabled, is_orphaned FROM public.eta_schedules WHERE schedule_key = 'test.fail'"
            ).fetchone()
        self.assertFalse(bad_row["enabled"])
        self.assertTrue(bad_row["is_orphaned"])

    def test_worker_metrics_livez_readyz_and_stall_detection(self) -> None:
        met = WorkerMetrics(role="eta-test")
        port = met.start_http_server(host="127.0.0.1", port=0, stale_sec=0.25)
        try:
            met.beat_loop()
            met.record_queue_depth("io", 3)
            met.record_job_start()
            met.record_job_end("demo", "succeeded", 0.42)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/livez", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read())["ok"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as resp:
                body = resp.read().decode("utf-8")
                self.assertIn('eta_queue_depth{workload="io"} 3', body)
                self.assertIn('eta_jobs_total{role="eta-test",job="demo",status="succeeded"} 1', body)

            met.set_draining(True)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=3)
            self.assertEqual(ctx.exception.code, 503)

            # Simulate wedged main loop -> /livez must return 503.
            time.sleep(0.35)
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/livez", timeout=3)
            self.assertEqual(ctx2.exception.code, 503)
        finally:
            met.stop()

    def test_builtin_handlers_and_schedules_register_cleanly(self) -> None:
        import importlib
        import eta.handlers.cpu
        import eta.handlers.io
        import eta.schedules.maintenance

        # Re-register after setUp cleared registries.
        importlib.reload(eta.handlers.cpu)
        importlib.reload(eta.handlers.io)
        importlib.reload(eta.schedules.maintenance)

        handlers = eta.list_handlers()
        cpu_names = {n for n, h in handlers.items() if h.workload == JobWorkload.cpu}
        io_names = {n for n, h in handlers.items() if h.workload == JobWorkload.io}
        self.assertEqual(cpu_names, {
            "zivo.dag.audio.normalize_cpu",
            "zivo.dag.audiobook.encode_cpu",
            "zivo.dag.diagram.verify_cpu",
            "zivo.dag.inline_diagram.verify_cpu",
            "zivo.dag.inline_diagram.repair_verify_cpu",
            "zivo.dag.asr.convert_cpu",
            "zivo.ingest.extract_cpu",
            "zivo.ingest.upload_cpu",
            "zivo.ops.data_task_cpu",
            "zivo.blog.publish_cpu",
            "zivo.mcq.analyze_cpu",
            "zivo.learning.verify_cpu",
        })
        self.assertEqual(io_names, {
            "zivo.webhook.deliver",
            "zivo.dag.audio.transcribe_io",
            "zivo.dag.audiobook.prepare_io",
            "zivo.dag.audiobook.synth_io",
            "zivo.dag.audiobook.finalize_io",
            "zivo.dag.diagram.draft_io",
            "zivo.dag.diagram.repair_io",
            "zivo.dag.diagram.finalize_io",
            "zivo.dag.diagram_refine.draft_io",
            "zivo.dag.diagram_refine.finalize_io",
            "zivo.dag.audio_lesson.synth_io",
            "zivo.dag.audio_lesson.finalize_io",
            "zivo.dag.inline_diagram.draft_io",
            "zivo.dag.inline_diagram.repair_draft_io",
            "zivo.dag.inline_diagram.finalize_io",
            "zivo.studio.notes_generate",
            "zivo.studio.pregen_hint",
            "zivo.studio.quiz_pack_generate",
            "zivo.studio.mnemonic_weave",
            "zivo.dag.mcq.batch_io",
            "zivo.dag.mcq.finalize_io",
            "zivo.tts.synthesize",
            "zivo.oral_recall.grade",
            "zivo.dag.research.fetch_io",
            "zivo.dag.research.summarize_io",
            "zivo.dag.research.save_io",
            "zivo.chat.turn",
            "zivo.learning.action",
            "zivo.tutor.prewarm",
            "zivo.llm.task",
            "zivo.blog.publish",
            "zivo.dag.asr.transcribe_io",
            "zivo.file_share.upload",
            "zivo.ingest.url",
            "zivo.ops.task",
            "zivo.review.say_back",
            "zivo.lms.feed_sync",
            "zivo.catalog.report_triage",
            "zivo.catalog.refill",
            "zivo.catalog.news_refresh",
            "zivo.catalog.papers_refresh",
            "zivo.catalog.verify",
            "zivo.catalog.topic_content",
            "zivo.catalog.item_passage",
        })
        schedules = set(eta.list_scheduler_definitions().keys())
        self.assertTrue({
            "eta.reap_expired_leases",
            "zivo.webhooks_drain",
            "zivo.review_due_and_retention",
            "zivo.lms_sync",
            "zivo.prune_queues_and_state",
            "zivo.blog_publish",
        }.issubset(schedules))

    def test_worker_graceful_drain_finishes_inflight_job(self) -> None:
        started = threading.Event()
        finished = threading.Event()

        @eta_decorator(name="drain.slow", workload=JobWorkload.cpu)
        def slow(_payload: dict) -> dict:
            started.set()
            time.sleep(0.35)
            finished.set()
            return {"drained": True}

        j = submit_job(name="drain.slow", payload={})
        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_cpu,
            kwargs={
                "stop_event": stop,
                "register_signals": False,
                "poll_interval": 0.1,
                "grace_sec": 5.0,
            },
            daemon=True,
        )
        t.start()
        self.assertTrue(started.wait(timeout=3.0))
        # Request shutdown mid-job: worker must wait for job to succeed before exiting.
        stop.set()
        t.join(timeout=5.0)
        self.assertFalse(t.is_alive())
        self.assertTrue(finished.is_set())
        final_job = get_job(j.id)
        self.assertEqual(final_job.status, JobStatus.succeeded)
        self.assertEqual(final_job.result, {"drained": True})


    def test_handler_timeout_enforced_and_deadline_context_exposed(self) -> None:
        seen: dict = {}

        @eta_decorator(name="timeout.slow", workload=JobWorkload.io, max_attempts=2, timeout_sec=0.15)
        def slow(_payload: dict) -> dict:
            from eta.context import get_cancel_event, get_deadline_at, is_timed_out

            seen["deadline"] = get_deadline_at()
            ev = get_cancel_event()
            end = time.monotonic() + 2.0
            while time.monotonic() < end:
                if ev is not None and ev.is_set():
                    seen["timed_out"] = is_timed_out()
                    raise RuntimeError("stopped by timeout")
                time.sleep(0.02)
            return {"ok": True}

        j = submit_job(name="timeout.slow", payload={})
        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05, "max_workers": 1},
            daemon=True,
        )
        old_grace = os.environ.get("ETA_TIMEOUT_GRACE_SECONDS")
        os.environ["ETA_TIMEOUT_GRACE_SECONDS"] = "0.05"
        t.start()
        try:
            deadline = time.monotonic() + 4.0
            final = None
            while time.monotonic() < deadline:
                final = get_job(j.id)
                if final and final.status.value in ("failed", "succeeded", "cancelled"):
                    break
                time.sleep(0.03)
        finally:
            stop.set()
            t.join(timeout=3.0)
            if old_grace is None:
                os.environ.pop("ETA_TIMEOUT_GRACE_SECONDS", None)
            else:
                os.environ["ETA_TIMEOUT_GRACE_SECONDS"] = old_grace
        self.assertIsNotNone(final)
        self.assertEqual(final.status, JobStatus.failed)
        self.assertIn("timed out", str(final.error or "").lower())
        self.assertEqual(int(final.attempts), 1)
        self.assertIsNotNone(seen.get("deadline"))
        self.assertTrue(seen.get("timed_out"))

    def test_cancel_execution_after_one_node_succeeded_maps_cancelled(self) -> None:
        started = threading.Event()

        @eta_decorator(name="cancel.first", workload=JobWorkload.io, max_attempts=1)
        def first(_payload: dict) -> dict:
            return {"ok": True}

        @eta_decorator(name="cancel.slow", workload=JobWorkload.io, max_attempts=1)
        def slow(_payload: dict) -> dict:
            from eta.context import get_cancel_event

            started.set()
            ev = get_cancel_event()
            end = time.monotonic() + 3.0
            while time.monotonic() < end:
                if ev is not None and ev.is_set():
                    raise RuntimeError("cancelled")
                time.sleep(0.02)
            return {"ok": True}

        ex = submit_dag(spec=EtaDagSpec(
            name="cancel-mid-dag",
            nodes=[
                EtaDagNode(key="first", name="cancel.first", payload={}),
                EtaDagNode(key="slow", name="cancel.slow", payload={}),
            ],
            edges=[EtaDagEdge("first", "slow")],
        ))
        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05, "max_workers": 2},
            daemon=True,
        )
        t.start()
        try:
            self.assertTrue(started.wait(timeout=4.0))
            cancel_execution(ex.id)
            deadline = time.monotonic() + 4.0
            final_ex = None
            while time.monotonic() < deadline:
                final_ex = get_execution(ex.id)
                if final_ex and final_ex.status.value == "cancelled":
                    break
                time.sleep(0.03)
        finally:
            stop.set()
            t.join(timeout=3.0)
        self.assertIsNotNone(final_ex)
        self.assertEqual(final_ex.status, EtaExecutionStatus.cancelled)
        self.assertEqual(final_ex.succeeded_jobs, 1)
        self.assertEqual(final_ex.cancelled_jobs, 1)
        self.assertTrue(final_ex.cancel_requested)


if __name__ == "__main__":
    unittest.main()
