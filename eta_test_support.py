"""In-process ETA IO worker helpers for HTTP integration tests."""
from __future__ import annotations

import threading
import time

import eta
from eta.schema import ensure_tables


def start_io_worker(clear_pending: bool = False):
    ensure_tables()
    if clear_pending:
        from eta.db import eta_connect

        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.eta_jobs WHERE status IN ('queued', 'running')")
                conn.execute("DELETE FROM public.eta_executions WHERE status IN ('queued', 'running')")
    import importlib

    import eta.handlers.io as io_handlers

    if eta.get_handler("zivo.chat.turn") is None:
        importlib.reload(io_handlers)
    from eta.handlers.zivo_bridge import ensure_zivo_handlers_registered
    from eta.worker_io import run_eta_worker_io

    ensure_zivo_handlers_registered()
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
