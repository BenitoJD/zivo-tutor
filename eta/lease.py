"""Batched lease heartbeats (CAS on lease_id) and stale-lease reaper for ETA."""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Dict, List, Set, Tuple

from eta.db import eta_connect, notify_workload
from eta.execution_state import cancel_descendants, update_execution_state
from eta.schema import ensure_tables

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return max(minimum, min(maximum, val))


def default_lease_seconds() -> float:
    return _env_float("ETA_LEASE_SECONDS", 120.0, 10.0, 3600.0)


def heartbeat_interval_seconds() -> float:
    return _env_float("ETA_HEARTBEAT_SECONDS", 20.0, 0.2, 300.0)


class LeaseLostError(RuntimeError):
    """Raised when the DB no longer honors this worker's lease for a job."""


class LeaseHeartbeat:
    """Beats all in-flight leases for this worker in a single batched UPDATE."""

    def __init__(self, *, interval_sec: float | None = None, lease_sec: float | None = None):
        self._lock = threading.Lock()
        self._leases: Dict[uuid.UUID, Tuple[uuid.UUID, float, threading.Event]] = {}
        self._interval = interval_sec
        self._lease_sec = lease_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="eta-lease-heartbeat",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout=timeout)
            self._thread = None

    def register(
        self,
        job_id: uuid.UUID,
        lease_id: uuid.UUID,
        cancel_event: threading.Event,
        lease_sec: float | None = None,
    ) -> None:
        ttl = float(lease_sec if lease_sec is not None else (self._lease_sec or default_lease_seconds()))
        with self._lock:
            self._leases[job_id] = (lease_id, ttl, cancel_event)

    def unregister(self, job_id: uuid.UUID) -> None:
        with self._lock:
            self._leases.pop(job_id, None)

    def poll_cancellations(self) -> None:
        """Signal in-flight handlers when their row was cancelled or lease was revoked."""
        with self._lock:
            items = list(self._leases.items())
        if not items:
            return
        job_ids = [jid for jid, _ in items]
        try:
            with eta_connect() as conn:
                rows = conn.execute(
                    "SELECT id, lease_id, status, cancel_requested FROM public.eta_jobs "
                    "WHERE id = ANY(%s::uuid[])",
                    (job_ids,),
                ).fetchall()
        except Exception:
            return
        by_id = {uuid.UUID(str(r["id"])): r for r in rows}
        with self._lock:
            for jid, (lid, _ttl, ev) in items:
                row = by_id.get(jid)
                current = self._leases.get(jid)
                if current is None or current[0] != lid:
                    continue
                if row is None:
                    ev.set()
                    self._leases.pop(jid, None)
                    continue
                lease_ok = row.get("lease_id") is not None and uuid.UUID(str(row["lease_id"])) == lid
                if not lease_ok or str(row.get("status") or "") != "running":
                    ev.set()
                    self._leases.pop(jid, None)
                elif bool(row.get("cancel_requested")):
                    ev.set()

    def beat_once(self) -> Set[uuid.UUID]:
        """Extend all registered leases in one UPDATE; signal cancel_event on lost leases."""
        with self._lock:
            items = list(self._leases.items())
        if not items:
            return set()
        job_ids = [jid for jid, _ in items]
        lease_ids = [meta[0] for _, meta in items]
        ttls = [meta[1] for _, meta in items]
        accepted: Set[uuid.UUID] = set()
        with eta_connect() as conn:
            with conn.transaction():
                rows = conn.execute(
                    """
                    UPDATE public.eta_jobs j
                    SET lease_expires_at = now() + make_interval(secs => v.ttl),
                        updated_at = now()
                    FROM unnest(%s::uuid[], %s::uuid[], %s::double precision[])
                         AS v(job_id, lease_id, ttl)
                    WHERE j.id = v.job_id
                      AND j.lease_id = v.lease_id
                      AND j.status = 'running'
                    RETURNING j.id
                    """,
                    (job_ids, lease_ids, ttls),
                ).fetchall()
                accepted = {uuid.UUID(str(r["id"])) for r in rows}

        lost: Set[uuid.UUID] = set()
        with self._lock:
            for jid, (lid, _ttl, ev) in items:
                if jid not in accepted:
                    current = self._leases.get(jid)
                    # Only flag if the job is still registered under the same lease.
                    if current is not None and current[0] == lid:
                        lost.add(jid)
                        ev.set()
                        self._leases.pop(jid, None)
        if lost:
            logger.warning("ETA lease lost for %d job(s): %s", len(lost), [str(x) for x in lost])
        return lost

    def _run(self) -> None:
        while not self._stop.is_set():
            interval = self._interval if self._interval is not None else heartbeat_interval_seconds()
            if self._stop.wait(timeout=interval):
                return
            try:
                self.beat_once()
            except Exception as exc:
                logger.warning("ETA lease heartbeat tick failed: %r", exc)


def reap_expired_leases(*, limit: int = 100, retry_delay_sec: float = 5.0) -> Dict[str, int]:
    """Recover running jobs whose worker died or OOM'd past ``lease_expires_at``."""
    ensure_tables()
    lim = max(1, min(int(limit), 500))
    delay = max(0.0, float(retry_delay_sec))
    requeued = 0
    failed = 0
    cancelled = 0
    workloads_to_wake: Set[str] = set()
    executions_to_update: List[uuid.UUID] = []

    with eta_connect() as conn:
        with conn.transaction():
            stale = conn.execute(
                """
                SELECT id, name, payload, workload, execution_id, attempts, max_attempts, cancel_requested
                FROM public.eta_jobs
                WHERE status = 'running'
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at < now()
                ORDER BY lease_expires_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT %s
                """,
                (lim,),
            ).fetchall()
            for row in stale:
                jid = row["id"]
                eid = row.get("execution_id")
                attempts = int(row.get("attempts") or 0)
                max_attempts = int(row.get("max_attempts") or 3)
                if bool(row.get("cancel_requested")):
                    # The worker died after cancellation was requested: never requeue.
                    conn.execute(
                        """
                        UPDATE public.eta_jobs
                        SET status = 'cancelled',
                            cancel_requested = TRUE,
                            error = COALESCE(NULLIF(error, ''), 'Cancelled'),
                            progress = 100,
                            locked_by = NULL,
                            locked_at = NULL,
                            lease_id = NULL,
                            lease_expires_at = NULL,
                            finished_at = COALESCE(finished_at, now()),
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (jid,),
                    )
                    cancel_descendants(
                        conn,
                        job_id=jid,
                        error_message=f"Upstream dependency failed: {jid}",
                    )
                    cancelled += 1
                elif attempts < max_attempts:
                    conn.execute(
                        """
                        UPDATE public.eta_jobs
                        SET status = 'queued',
                            locked_by = NULL,
                            locked_at = NULL,
                            lease_id = NULL,
                            lease_expires_at = NULL,
                            run_after = now() + make_interval(secs => %s),
                            error = 'Worker lease expired; requeued for retry',
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (delay, jid),
                    )
                    requeued += 1
                    workloads_to_wake.add(str(row["workload"]))
                else:
                    conn.execute(
                        """
                        UPDATE public.eta_jobs
                        SET status = 'failed',
                            locked_by = NULL,
                            locked_at = NULL,
                            lease_id = NULL,
                            lease_expires_at = NULL,
                            error = COALESCE(error, 'Worker lease expired after max attempts'),
                            progress = 100,
                            finished_at = COALESCE(finished_at, now()),
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (jid,),
                    )
                    cancel_descendants(
                        conn,
                        job_id=jid,
                        error_message=f"Upstream dependency failed: {jid}",
                    )
                    from eta.worker_core import drop_webhook_outbox_for_job

                    drop_webhook_outbox_for_job(
                        conn,
                        job_name=str(row.get("name") or ""),
                        payload=row.get("payload"),
                    )
                    failed += 1
                if eid is not None:
                    executions_to_update.append(eid)

            for eid in dict.fromkeys(executions_to_update):
                update_execution_state(conn, eid)
            for wl in workloads_to_wake:
                notify_workload(conn, wl)

    result = {"requeued": requeued, "failed": failed}
    if cancelled:
        result["cancelled"] = cancelled
    return result
