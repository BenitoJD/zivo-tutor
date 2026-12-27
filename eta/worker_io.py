"""ETA IO worker: high-concurrency pool for cloud LLM/API/webhook workloads."""
from __future__ import annotations

import os
import threading
from typing import Callable, Optional

from eta.metrics import WorkerMetrics
from eta.models import JobWorkload
from eta.worker_core import run_pool_worker


def max_concurrency() -> int:
    raw = os.environ.get("ETA_IO_CONCURRENCY", "16")
    try:
        return max(1, min(int(raw), 128))
    except (TypeError, ValueError):
        return 16


def run_eta_worker_io(
    *,
    worker_id: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    metrics: Optional[WorkerMetrics] = None,
    enable_metrics_server: bool = False,
    register_signals: bool = True,
    max_workers: Optional[int] = None,
    poll_interval: Optional[float] = None,
    lease_sec: Optional[float] = None,
    heartbeat_interval: Optional[float] = None,
    grace_sec: Optional[float] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> int:
    return run_pool_worker(
        role="eta-io",
        workload=JobWorkload.io,
        max_concurrency=max_workers if max_workers is not None else max_concurrency(),
        worker_id=worker_id,
        stop_event=stop_event,
        metrics=metrics,
        enable_metrics_server=enable_metrics_server,
        register_signals=register_signals,
        poll_interval=poll_interval,
        lease_sec=lease_sec,
        heartbeat_interval=heartbeat_interval,
        grace_sec=grace_sec,
        should_stop=should_stop,
    )
