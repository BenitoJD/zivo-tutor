"""Lightweight Prometheus /metrics, /livez, and /readyz server for ETA workers.

Fixes olli's daemon-thread liveness blind spot by tracking the main worker
loop's monotonic heartbeat timestamp and returning 503 from ``/livez`` when the
main loop stalls past ``ETA_LOOP_STALE_SEC``.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        val = int(float(raw))
    except (TypeError, ValueError):
        return int(default)
    return max(minimum, min(maximum, val))


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return max(minimum, min(maximum, val))


class WorkerMetrics:
    def __init__(self, role: str = "worker") -> None:
        self.role = role
        self._lock = threading.Lock()
        self._queue_depth: Dict[str, int] = {}
        self._active_jobs = 0
        self._completed: Dict[Tuple[str, str], int] = {}  # (name, status) -> count
        self._duration_sum: Dict[str, float] = {}
        self._duration_count: Dict[str, int] = {}
        self._wait_sum: Dict[str, float] = {}
        self._wait_count: Dict[str, int] = {}
        self._lease_lost = 0
        self._loop_heartbeat = time.monotonic()
        self._draining = False
        self._server: Optional[ThreadingHTTPServer] = None
        self._server_thread: Optional[threading.Thread] = None
        self._sampler_stop = threading.Event()
        self._sampler_thread: Optional[threading.Thread] = None

    def beat_loop(self) -> None:
        with self._lock:
            self._loop_heartbeat = time.monotonic()

    def loop_age_seconds(self) -> float:
        with self._lock:
            return max(0.0, time.monotonic() - self._loop_heartbeat)

    def set_draining(self, draining: bool = True) -> None:
        with self._lock:
            self._draining = bool(draining)

    def is_draining(self) -> bool:
        with self._lock:
            return self._draining

    def record_job_start(self) -> None:
        with self._lock:
            self._active_jobs += 1

    def record_job_end(self, job_name: str, status: str, duration_sec: float) -> None:
        with self._lock:
            self._active_jobs = max(0, self._active_jobs - 1)
            key = (str(job_name), str(status))
            self._completed[key] = self._completed.get(key, 0) + 1
            self._duration_sum[job_name] = self._duration_sum.get(job_name, 0.0) + max(0.0, float(duration_sec))
            self._duration_count[job_name] = self._duration_count.get(job_name, 0) + 1

    def record_queue_wait(self, workload: str, wait_sec: float) -> None:
        with self._lock:
            wl = str(workload)
            self._wait_sum[wl] = self._wait_sum.get(wl, 0.0) + max(0.0, float(wait_sec))
            self._wait_count[wl] = self._wait_count.get(wl, 0) + 1

    def record_queue_depth(self, workload: str, depth: int) -> None:
        with self._lock:
            self._queue_depth[str(workload)] = max(0, int(depth))

    def record_lease_lost(self) -> None:
        with self._lock:
            self._lease_lost += 1

    def render_prometheus(self) -> str:
        with self._lock:
            age = max(0.0, time.monotonic() - self._loop_heartbeat)
            lines = [
                "# HELP eta_worker_loop_heartbeat_age_seconds Seconds since the main worker loop last ticked.",
                "# TYPE eta_worker_loop_heartbeat_age_seconds gauge",
                f'eta_worker_loop_heartbeat_age_seconds{{role="{self.role}"}} {age:.3f}',
                "# HELP eta_worker_active_jobs Currently executing jobs in this worker process.",
                "# TYPE eta_worker_active_jobs gauge",
                f'eta_worker_active_jobs{{role="{self.role}"}} {self._active_jobs}',
                "# HELP eta_worker_draining Whether this worker is draining for shutdown.",
                "# TYPE eta_worker_draining gauge",
                f'eta_worker_draining{{role="{self.role}"}} {1 if self._draining else 0}',
                "# HELP eta_worker_lease_lost_total Total jobs aborted due to lease loss.",
                "# TYPE eta_worker_lease_lost_total counter",
                f'eta_worker_lease_lost_total{{role="{self.role}"}} {self._lease_lost}',
                "# HELP eta_queue_depth Queued ETA jobs visible to this worker.",
                "# TYPE eta_queue_depth gauge",
            ]
            for wl, depth in sorted(self._queue_depth.items()):
                lines.append(f'eta_queue_depth{{workload="{wl}"}} {depth}')
            lines.append("# HELP eta_jobs_total Finished ETA job executions.")
            lines.append("# TYPE eta_jobs_total counter")
            for (name, status), count in sorted(self._completed.items()):
                lines.append(f'eta_jobs_total{{role="{self.role}",job="{name}",status="{status}"}} {count}')
            lines.append("# HELP eta_job_duration_seconds Total execution duration of ETA jobs.")
            lines.append("# TYPE eta_job_duration_seconds summary")
            for name in sorted(self._duration_count.keys()):
                lines.append(f'eta_job_duration_seconds_sum{{role="{self.role}",job="{name}"}} {self._duration_sum[name]:.6f}')
                lines.append(f'eta_job_duration_seconds_count{{role="{self.role}",job="{name}"}} {self._duration_count[name]}')
            lines.append("# HELP eta_queue_wait_seconds Queue wait time past eligibility before claim.")
            lines.append("# TYPE eta_queue_wait_seconds summary")
            for wl in sorted(self._wait_count.keys()):
                lines.append(f'eta_queue_wait_seconds_sum{{workload="{wl}"}} {self._wait_sum[wl]:.6f}')
                lines.append(f'eta_queue_wait_seconds_count{{workload="{wl}"}} {self._wait_count[wl]}')
        return "\n".join(lines) + "\n"

    def start_http_server(
        self,
        *,
        host: str = "0.0.0.0",
        port: Optional[int] = None,
        stale_sec: Optional[float] = None,
    ) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        bind_port = _env_int("ETA_METRICS_PORT", 9101, 0, 65535) if port is None else int(port)
        max_age = _env_float("ETA_LOOP_STALE_SEC", 60.0, 1.0, 600.0) if stale_sec is None else float(stale_sec)
        metrics_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def _write(self, code: int, body: bytes, content_type: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/metrics":
                    self._write(200, metrics_ref.render_prometheus().encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8")
                elif path in ("/livez", "/healthz"):
                    age = metrics_ref.loop_age_seconds()
                    if age <= max_age:
                        self._write(200, f'{{"ok":true,"loop_age_sec":{age:.3f}}}\n'.encode("utf-8"), "application/json")
                    else:
                        self._write(503, f'{{"ok":false,"loop_age_sec":{age:.3f}}}\n'.encode("utf-8"), "application/json")
                elif path == "/readyz":
                    if metrics_ref.is_draining():
                        self._write(503, b'{"ok":false,"draining":true}\n', "application/json")
                    else:
                        self._write(200, b'{"ok":true,"draining":false}\n', "application/json")
                else:
                    self._write(404, b'{"ok":false}\n', "application/json")

        self._server = ThreadingHTTPServer((host, bind_port), Handler)
        self._server.daemon_threads = True
        actual_port = int(self._server.server_address[1])
        self._server_thread = threading.Thread(
            target=self._server.serve_forever,
            name=f"eta-metrics-{self.role}",
            daemon=True,
        )
        self._server_thread.start()
        return actual_port

    def start_sampler_thread(self, sample_fn: Callable[[], None], interval_sec: float = 15.0) -> None:
        if self._sampler_thread is not None and self._sampler_thread.is_alive():
            return
        self._sampler_stop.clear()

        def _loop() -> None:
            while not self._sampler_stop.is_set():
                try:
                    sample_fn()
                except Exception as exc:
                    logger.debug("ETA queue depth sampler error: %r", exc)
                if self._sampler_stop.wait(timeout=max(1.0, float(interval_sec))):
                    return

        self._sampler_thread = threading.Thread(
            target=_loop,
            name=f"eta-sampler-{self.role}",
            daemon=True,
        )
        self._sampler_thread.start()

    def stop(self) -> None:
        self._sampler_stop.set()
        if self._sampler_thread is not None:
            self._sampler_thread.join(timeout=2.0)
            self._sampler_thread = None
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._server_thread is not None:
            self._server_thread.join(timeout=2.0)
            self._server_thread = None
