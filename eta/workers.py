"""Worker presence heartbeats for ETA workers and the scheduler."""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Optional

from eta.db import eta_connect
from eta.schema import ensure_tables

logger = logging.getLogger(__name__)


def heartbeat_interval_seconds() -> float:
    raw = os.environ.get("ETA_WORKER_HEARTBEAT_SECONDS", "5.0")
    try:
        return max(1.0, min(60.0, float(raw)))
    except (TypeError, ValueError):
        return 5.0


class WorkerPresence:
    """Throttled upsert of this worker's row in ``public.eta_workers``.

    Heartbeats are best-effort: a DB failure is logged at debug level and never
    interrupts the worker loop. The next tick simply retries.
    """

    def __init__(
        self,
        *,
        worker_id: str,
        role: str,
        workload: str,
        concurrency: int = 1,
        interval_sec: Optional[float] = None,
    ) -> None:
        self.worker_id = str(worker_id or f"{role}-unknown")[:160]
        self.role = str(role or "")[:80]
        self.workload = str(workload or "")[:40]
        self.concurrency = max(1, int(concurrency or 1))
        self._interval = heartbeat_interval_seconds() if interval_sec is None else max(0.0, float(interval_sec))
        self._last_beat = 0.0
        self._warned = False

    def beat(self, active_jobs: int = 0, *, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and (now - self._last_beat) < self._interval:
            return False
        self._last_beat = now
        try:
            ensure_tables()
            with eta_connect() as conn:
                with conn.transaction():
                    conn.execute(
                        """
                        INSERT INTO public.eta_workers (
                            worker_id, role, workload, concurrency, active_jobs, started_at, last_heartbeat
                        )
                        VALUES (%s, %s, %s, %s, %s, now(), now())
                        ON CONFLICT (worker_id) DO UPDATE SET
                            role = EXCLUDED.role,
                            workload = EXCLUDED.workload,
                            concurrency = EXCLUDED.concurrency,
                            active_jobs = EXCLUDED.active_jobs,
                            last_heartbeat = now()
                        """,
                        (
                            self.worker_id,
                            self.role,
                            self.workload,
                            self.concurrency,
                            max(0, int(active_jobs or 0)),
                        ),
                    )
            self._warned = False
            return True
        except Exception as exc:
            if not self._warned:
                logger.debug("[%s] worker heartbeat failed: %r", self.role, exc)
                self._warned = True
            return False


def list_fresh_workers(conn: Any, *, stale_sec: float = 45.0) -> list[dict]:
    """Return workers whose heartbeat is fresher than ``stale_sec``."""
    rows = conn.execute(
        """
        SELECT worker_id, role, workload, concurrency, active_jobs,
               EXTRACT(EPOCH FROM (now() - last_heartbeat)) AS heartbeat_age_sec
        FROM public.eta_workers
        WHERE last_heartbeat > now() - make_interval(secs => %s)
        ORDER BY workload ASC, worker_id ASC
        """,
        (max(1.0, float(stale_sec)),),
    ).fetchall()
    return [dict(r) for r in rows]


def prune_stale_workers(conn: Any, *, keep_seconds: float = 3600.0) -> int:
    """Delete worker rows that have not beaten for ``keep_seconds``."""
    cur = conn.execute(
        "DELETE FROM public.eta_workers WHERE last_heartbeat < now() - make_interval(secs => %s)",
        (max(60.0, float(keep_seconds)),),
    )
    return int(cur.rowcount or 0)
