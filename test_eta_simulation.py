#!/usr/bin/env python3
"""Mixed-workload ETA simulation: DAG fan-out, priority, retry, timeout, dedupe, cancel, metrics."""
from __future__ import annotations

import os
import threading
import time
import unittest

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("ETA_RETRY_DELAY_SECONDS", "0.03")

import eta  # noqa: E402
import history_db  # noqa: E402
from eta import (  # noqa: E402
    EtaDagEdge,
    EtaDagNode,
    EtaDagSpec,
    EtaExecutionStatus,
    JobPriority,
    JobStatus,
    JobWorkload,
    cancel_execution,
    ensure_tables,
    eta as eta_decorator,
    get_execution,
    get_job,
    get_parent_results,
    list_execution_jobs,
    submit_dag,
    submit_job,
)
from eta.db import eta_connect  # noqa: E402
from eta.metrics import WorkerMetrics  # noqa: E402
from eta.registry import clear_handlers_for_tests  # noqa: E402
from eta.schema import reset_schema_cache  # noqa: E402
from eta.worker_cpu import run_eta_worker_cpu  # noqa: E402
from eta.worker_io import run_eta_worker_io  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class EtaSimulationTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_schema_cache()
        clear_handlers_for_tests()
        ensure_tables()
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE"
                )
        self._failed_once: set[str] = set()
        self._lock = threading.Lock()
        self._timed_out = threading.Event()
        self._metrics = {
            "cpu": WorkerMetrics(role="sim-cpu"),
            "io": WorkerMetrics(role="sim-io"),
        }

        @eta_decorator(name="sim.prep_cpu", workload=JobWorkload.cpu, max_attempts=2)
        def prep_cpu(payload: dict) -> dict:
            time.sleep(0.01)
            return {"seed": payload["seed"], "prep": True}

        @eta_decorator(name="sim.fanout_io", workload=JobWorkload.io, max_attempts=2)
        def fanout_io(payload: dict) -> dict:
            seed = payload["seed"]
            if payload.get("fail_once"):
                with self._lock:
                    if seed not in self._failed_once:
                        self._failed_once.add(seed)
                        raise RuntimeError("simulated transient 503")
            return {"seed": seed, "value": payload["value"], "slot": payload["slot"]}

        @eta_decorator(name="sim.merge_cpu", workload=JobWorkload.cpu, max_attempts=1)
        def merge_cpu(_payload: dict) -> dict:
            parents = get_parent_results()
            total = sum(int((p.get("result") or {}).get("value") or 0) for p in parents.values())
            return {"ok": True, "total": total, "parents": len(parents)}

        @eta_decorator(name="sim.timeout_io", workload=JobWorkload.io, max_attempts=2, timeout_sec=0.15)
        def timeout_io(_payload: dict) -> dict:
            from eta.context import get_cancel_event, is_timed_out

            ev = get_cancel_event()
            if ev is not None:
                ev.wait(timeout=1.0)
            if is_timed_out():
                self._timed_out.set()
            return {"ok": True}

        @eta_decorator(name="sim.cancel_io", workload=JobWorkload.io, max_attempts=1)
        def cancel_io(_payload: dict) -> dict:
            return {"ok": True}

    def tearDown(self) -> None:
        clear_handlers_for_tests()

    def test_mixed_workload_simulation(self) -> None:
        dag_ids: list[str] = []
        expected_totals: list[int] = []
        for idx in range(6):
            seed = f"sim-{idx}"
            expected_totals.append((idx + 1) + (idx + 10))
            ex = submit_dag(spec=EtaDagSpec(
                name=f"sim.dag:{seed}",
                priority=JobPriority.HIGH if idx % 2 == 0 else JobPriority.LOW,
                nodes=[
                    EtaDagNode(key="prep", name="sim.prep_cpu", payload={"seed": seed}),
                    EtaDagNode(key="a", name="sim.fanout_io", payload={
                        "seed": seed, "slot": "a", "value": idx + 1,
                        "fail_once": idx == 3,
                    }),
                    EtaDagNode(key="b", name="sim.fanout_io", payload={
                        "seed": seed, "slot": "b", "value": idx + 10,
                    }),
                    EtaDagNode(key="merge", name="sim.merge_cpu", payload={"seed": seed}),
                ],
                edges=[
                    EtaDagEdge("prep", "a"),
                    EtaDagEdge("prep", "b"),
                    EtaDagEdge("a", "merge"),
                    EtaDagEdge("b", "merge"),
                ],
            ))
            dag_ids.append(ex.id)

        dedupe1 = submit_job(name="sim.fanout_io", payload={"seed": "dedupe", "slot": "a", "value": 7}, dedupe_key="sim:dedupe")
        dedupe2 = submit_job(name="sim.fanout_io", payload={"seed": "dedupe", "slot": "a", "value": 99}, dedupe_key="sim:dedupe")
        self.assertEqual(dedupe1.id, dedupe2.id)
        dedupe_job_id = dedupe1.id

        timeout_job = submit_job(name="sim.timeout_io", payload={})

        cancel_ex = submit_dag(spec=EtaDagSpec(
            name="sim.cancel",
            nodes=[
                EtaDagNode(key="first", name="sim.prep_cpu", payload={"seed": "cancel"}),
                EtaDagNode(key="second", name="sim.cancel_io", payload={}),
            ],
            edges=[EtaDagEdge("first", "second")],
        ))
        cancelled = cancel_execution(cancel_ex.id)
        self.assertEqual(cancelled.status, EtaExecutionStatus.cancelled)

        stop = threading.Event()
        threads = [
            threading.Thread(
                target=run_eta_worker_io,
                kwargs={
                    "stop_event": stop, "register_signals": False, "poll_interval": 0.03,
                    "max_workers": 4, "lease_sec": 30.0, "heartbeat_interval": 0.3,
                    "metrics": self._metrics["io"], "enable_metrics_server": False,
                },
                daemon=True,
            ),
            threading.Thread(
                target=run_eta_worker_cpu,
                kwargs={
                    "stop_event": stop, "register_signals": False, "poll_interval": 0.03,
                    "max_workers": 2, "lease_sec": 30.0, "heartbeat_interval": 0.3,
                    "metrics": self._metrics["cpu"], "enable_metrics_server": False,
                },
                daemon=True,
            ),
        ]
        for t in threads:
            t.start()
        try:
            deadline = time.monotonic() + 12.0
            final_execs = {}
            timeout_final = None
            dedupe_final = None
            while time.monotonic() < deadline:
                final_execs = {eid: get_execution(eid) for eid in dag_ids}
                timeout_final = get_job(timeout_job.id)
                dedupe_final = get_job(dedupe_job_id)
                execs_done = all(
                    ex is not None and ex.status in (
                        EtaExecutionStatus.succeeded, EtaExecutionStatus.failed,
                        EtaExecutionStatus.partial_failed, EtaExecutionStatus.cancelled,
                    )
                    for ex in final_execs.values()
                )
                timeout_done = timeout_final is not None and timeout_final.status.value in ("failed", "succeeded", "cancelled")
                dedupe_done = dedupe_final is not None and dedupe_final.status.value in ("failed", "succeeded", "cancelled")
                if execs_done and timeout_done and dedupe_done:
                    break
                time.sleep(0.03)
        finally:
            stop.set()
            for t in threads:
                t.join(timeout=5.0)

        # Every DAG completes, including the shapecase whose fan-out node retried once.
        for ex_index, eid in enumerate(dag_ids):
            ex = get_execution(eid)
            self.assertIsNotNone(ex)
            self.assertEqual(ex.status, EtaExecutionStatus.succeeded, eid)
            jobs = list_execution_jobs(eid)
            by_key = {j.node_key: j for j in jobs}
            merge = by_key["merge"].result or {}
            self.assertEqual(merge.get("parents"), 2)
            self.assertEqual(merge.get("total"), expected_totals[ex_index])
            self.assertEqual(by_key["merge"].status, JobStatus.succeeded)
        self.assertEqual(len(self._failed_once), 1)
        retried_job = None
        for eid in dag_ids:
            jobs = list_execution_jobs(eid)
            by_key = {j.node_key: j for j in jobs}
            if by_key["a"].attempts == 2:
                retried_job = by_key["a"]
        self.assertIsNotNone(retried_job, "expected one retried fan-out node")
        self.assertEqual(retried_job.status, JobStatus.succeeded)

        self.assertIsNotNone(dedupe_final)
        self.assertEqual(dedupe_final.status, JobStatus.succeeded)
        self.assertEqual((dedupe_final.result or {}).get("value"), 7)

        self.assertIsNotNone(timeout_final)
        self.assertEqual(timeout_final.status, JobStatus.failed)
        self.assertIn("timed out", str(timeout_final.error or "").lower())
        self.assertEqual(timeout_final.attempts, 1)
        self.assertTrue(self._timed_out.is_set())

        cancelled_final = get_execution(cancel_ex.id)
        self.assertEqual(cancelled_final.status, EtaExecutionStatus.cancelled)
        self.assertEqual(cancelled_final.cancelled_jobs, 2)

        with eta_connect() as conn:
            active = conn.execute(
                "SELECT count(*) AS n FROM public.eta_jobs WHERE status IN ('queued', 'running')"
            ).fetchone()
        self.assertEqual(int(active["n"]), 0)
        # Metrics recorded real work on both workload pools and no lost leases.
        self.assertGreater(len(self._metrics["io"].render_prometheus()), 100)
        self.assertIn('eta_jobs_total', self._metrics["io"].render_prometheus())
        self.assertIn('eta_jobs_total', self._metrics["cpu"].render_prometheus())
        self.assertEqual(self._metrics["io"]._lease_lost, 0)
        self.assertEqual(self._metrics["cpu"]._lease_lost, 0)


if __name__ == "__main__":
    unittest.main()
