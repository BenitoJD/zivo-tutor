"""In-process ETA IO worker helpers for HTTP integration tests."""
from __future__ import annotations

import os
import threading
import time

import eta
from eta.schema import ensure_tables


def start_io_worker(clear_pending: bool = False):
    os.environ.setdefault("ETA_RETRY_DELAY_SECONDS", "0.2")
    ensure_tables()
    if clear_pending:
        from eta.db import eta_connect

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.eta_jobs WHERE status IN ('queued', 'running')")
                conn.execute("DELETE FROM public.eta_executions WHERE status IN ('queued', 'running')")
    import importlib

    import eta.handlers.io as io_handlers

    if eta.get_handler("zivo.studio.notes_generate") is None:
        importlib.reload(io_handlers)
    from eta.worker_io import run_eta_worker_io

    stop = threading.Event()
    thread = threading.Thread(
        target=run_eta_worker_io,
        kwargs={
            "stop_event": stop,
            "max_workers": 2,
            "poll_interval": 0.05,
            "register_signals": False,
            "enable_metrics_server": False,
            "lease_sec": 60.0,
            "heartbeat_interval": 10.0,
            "grace_sec": 5.0,
        },
        name="test-eta-io",
        daemon=True,
    )
    thread.start()
    return stop, thread


def stop_io_worker(stop, thread) -> None:
    stop.set()
    thread.join(timeout=10.0)


def wait_job(job_id, *, timeout: float = 20.0, schema_name: str | None = "public") -> eta.EtaJob:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = eta.get_job(str(job_id), schema_name=schema_name) if schema_name is not None else None
        if schema_name is None:
            from eta.db import eta_connect
            with eta_connect() as conn:
                row = conn.execute("SELECT * FROM public.eta_jobs WHERE id = %s", (__import__('uuid').UUID(str(job_id)),)).fetchone()
            if row is not None:
                last = eta.EtaJob.from_row(row)
        if last is not None and last.status.value in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError("ETA job did not finish: %s (last=%r)" % (job_id, getattr(last, "status", None)))


def start_cpu_worker(clear_pending: bool = False):
    os.environ.setdefault("ETA_RETRY_DELAY_SECONDS", "0.2")
    ensure_tables()
    if clear_pending:
        from eta.db import eta_connect

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.eta_jobs WHERE status IN ('queued', 'running')")
                conn.execute("DELETE FROM public.eta_executions WHERE status IN ('queued', 'running')")
    import importlib

    import eta.handlers.cpu as cpu_handlers

    if eta.get_handler("zivo.dag.audio.normalize_cpu") is None:
        importlib.reload(cpu_handlers)
    from eta.worker_cpu import run_eta_worker_cpu

    stop = threading.Event()
    thread = threading.Thread(
        target=run_eta_worker_cpu,
        kwargs={
            "stop_event": stop,
            "max_workers": 2,
            "poll_interval": 0.05,
            "register_signals": False,
            "enable_metrics_server": False,
            "lease_sec": 60.0,
            "heartbeat_interval": 10.0,
            "grace_sec": 5.0,
        },
        name="test-eta-cpu",
        daemon=True,
    )
    thread.start()
    return stop, thread


def stop_worker(stop, thread) -> None:
    stop.set()
    thread.join(timeout=10.0)


def start_workers(clear_pending: bool = True):
    os.environ.setdefault("ETA_RETRY_DELAY_SECONDS", "0.2")
    """Start lightweight in-process IO + CPU ETA workers for integration tests."""
    ensure_tables()
    if clear_pending:
        from eta.db import eta_connect

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.eta_jobs WHERE status IN ('queued', 'running')")
                conn.execute("DELETE FROM public.eta_executions WHERE status IN ('queued', 'running')")
    import importlib

    import eta.handlers.cpu as cpu_handlers
    import eta.handlers.io as io_handlers

    if eta.get_handler("zivo.studio.notes_generate") is None:
        importlib.reload(io_handlers)
    if eta.get_handler("zivo.dag.audio.normalize_cpu") is None:
        importlib.reload(cpu_handlers)
    from eta.worker_cpu import run_eta_worker_cpu
    from eta.worker_io import run_eta_worker_io

    stop = threading.Event()
    threads = []
    for role, fn, max_w in (("test-eta-io", run_eta_worker_io, 4), ("test-eta-cpu", run_eta_worker_cpu, 2)):
        t = threading.Thread(
            target=fn,
            kwargs={
                "stop_event": stop,
                "max_workers": max_w,
                "poll_interval": 0.03,
                "register_signals": False,
                "enable_metrics_server": False,
                "lease_sec": 60.0,
                "heartbeat_interval": 0.5,
                "grace_sec": 5.0,
            },
            name=role,
            daemon=True,
        )
        t.start()
        threads.append(t)
    return stop, threads


def stop_workers(stop, threads=None) -> None:
    stop.set()
    for t in list(threads or []):
        t.join(timeout=10.0)


def clear_eta_tables(attempts: int = 6) -> None:
    ensure_tables()
    from eta.db import eta_connect

    last_exc: Exception | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            with eta_connect() as conn:
                with conn.transaction():
                    conn.execute(
                        "TRUNCATE public.eta_job_dependencies, public.eta_jobs, "
                        "public.eta_executions CASCADE"
                    )
            return
        except Exception as exc:
            last_exc = exc
            text = str(exc).lower()
            if "deadlock" not in text and "could not serialize" not in text:
                raise
            time.sleep(0.05 * (attempt + 1))
    if last_exc is not None:
        raise last_exc
