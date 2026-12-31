"""Shared claiming, execution, CAS completion, and LISTEN/NOTIFY primitives."""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import random
import select
import signal
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Tuple

import tenant
from psycopg.types.json import Jsonb
from eta.context import reset_job_context, set_job_context
from eta.db import NOTIFY_CHANNEL, eta_connect, listen_database_url, notify_workload
from eta.execution_state import (
    cancel_descendants,
    notify_unblocked_children,
    update_execution_state,
)
from eta.lease import LeaseHeartbeat, LeaseLostError, default_lease_seconds
from eta.metrics import WorkerMetrics
from eta.models import EtaJob, JobWorkload
from eta.priority import priority_rank_expr
from eta.registry import get_handler, normalize_result
from eta.schema import ensure_tables
from eta.workers import WorkerPresence

logger = logging.getLogger(__name__)


class EtaDeferredError(Exception):
    """Raised by a handler to release its slot and retry later without burning an attempt."""

    def __init__(self, message: str = "Deferred", *, delay_sec: float = 2.0) -> None:
        super().__init__(message)
        self.delay_sec = max(0.2, float(delay_sec))


class EtaTerminalError(RuntimeError):
    """Raised by a handler to mark the ETA job terminally failed with no further retries."""


def retry_delay_seconds() -> float:
    raw = os.environ.get("ETA_RETRY_DELAY_SECONDS", "5.0")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 5.0


def retry_delay_for_attempt(attempts: int) -> float:
    """Exponential backoff with jitter for handler retries (never lowers max_attempts)."""
    base = retry_delay_seconds()
    if base <= 0.0:
        return 0.0
    enabled = str(os.environ.get("ETA_RETRY_BACKOFF", "1")).strip().lower() not in ("0", "false", "no", "off")
    if not enabled:
        return base
    raw_max = os.environ.get("ETA_RETRY_MAX_SECONDS", "300")
    try:
        max_delay = max(base, float(raw_max))
    except (TypeError, ValueError):
        max_delay = max(base, 300.0)
    exponent = max(0, min(int(attempts or 1) - 1, 6))
    backoff = min(max_delay, base * (2 ** exponent))
    return backoff * random.uniform(0.5, 1.0)


def drop_webhook_outbox_for_job(conn: Any, *, job_name: str, payload: Any) -> None:
    """Delete a terminally failed webhook delivery from the central outbox."""
    if str(job_name or "") != "zivo.webhook.deliver":
        return
    data = payload if isinstance(payload, dict) else {}
    schema = str(data.get("schema_name") or "").strip()
    delivery_id = data.get("delivery_id")
    if not schema or delivery_id is None:
        return
    try:
        conn.execute(
            "DELETE FROM public.webhook_outbox WHERE schema_name = %s AND delivery_id = %s",
            (schema, int(delivery_id)),
        )
    except Exception:
        pass


def poll_interval_seconds() -> float:
    raw = os.environ.get("ETA_POLL_INTERVAL_SECONDS", "2.0")
    try:
        return max(0.05, float(raw))
    except (TypeError, ValueError):
        return 2.0


def shutdown_grace_seconds() -> float:
    raw = os.environ.get("ETA_SHUTDOWN_GRACE_SECONDS", "45.0")
    try:
        return max(0.5, float(raw))
    except (TypeError, ValueError):
        return 45.0


def install_signal_handlers(stop_event: threading.Event, metrics: Optional[WorkerMetrics] = None) -> None:
    def _handle(_signum, _frame):
        if metrics is not None:
            metrics.set_draining(True)
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handle)
        except Exception:
            pass


def claim_next_job(
    *,
    workload: JobWorkload,
    worker_id: str,
    lease_sec: Optional[float] = None,
) -> Optional[Tuple[EtaJob, float]]:
    """Atomically claim one eligible job for ``workload`` using SKIP LOCKED + lease."""
    ensure_tables()
    wl = JobWorkload(workload).value
    ttl = float(lease_sec if lease_sec is not None else default_lease_seconds())
    lease_id = uuid.uuid4()
    prio_sql = priority_rank_expr("j")

    with eta_connect() as conn:
        with conn.transaction():
            row = conn.execute(
                f"""
                WITH candidate AS (
                    SELECT j.id,
                           GREATEST(0.0, EXTRACT(EPOCH FROM (now() - GREATEST(j.created_at, COALESCE(j.run_after, j.created_at))))) AS wait_sec
                    FROM public.eta_jobs j
                    WHERE j.status = 'queued'
                      AND j.workload = %s
                      AND (j.run_after IS NULL OR j.run_after <= now())
                      AND NOT EXISTS (
                          SELECT 1
                          FROM public.eta_job_dependencies dep
                          JOIN public.eta_jobs parent ON parent.id = dep.depends_on_job_id
                          WHERE dep.job_id = j.id
                            AND parent.status <> 'succeeded'
                      )
                    ORDER BY {prio_sql} DESC, j.created_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE public.eta_jobs target
                SET status = 'running',
                    locked_by = %s,
                    locked_at = now(),
                    lease_id = %s,
                    lease_expires_at = now() + make_interval(secs => %s),
                    attempts = target.attempts + 1,
                    started_at = COALESCE(target.started_at, now()),
                    updated_at = now()
                FROM candidate
                WHERE target.id = candidate.id
                RETURNING target.*, candidate.wait_sec
                """,
                (wl, worker_id, lease_id, ttl),
            ).fetchone()
            if not row:
                return None
            wait_sec = float(row.pop("wait_sec", 0.0) or 0.0)
            eid = row.get("execution_id")
            if eid is not None:
                update_execution_state(conn, eid)
            return EtaJob.from_row(row), wait_sec


def mark_job_succeeded(job: EtaJob, result: dict) -> bool:
    """CAS completion on lease_id; wakes newly unblocked DAG children."""
    from psycopg.types.json import Jsonb

    with eta_connect() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE public.eta_jobs
                SET status = 'succeeded',
                    result = %s,
                    error = NULL,
                    cancel_requested = FALSE,
                    progress = 100,
                    finished_at = COALESCE(finished_at, now()),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s AND lease_id = %s AND status = 'running'
                RETURNING execution_id
                """,
                (Jsonb(result), uuid.UUID(job.id), uuid.UUID(str(job.lease_id))),
            ).fetchone()
            if not row:
                return False
            if row.get("execution_id") is not None:
                update_execution_state(conn, row["execution_id"])
            notify_unblocked_children(conn, uuid.UUID(job.id))
            return True


def mark_job_deferred(job: EtaJob, reason: str, *, delay_sec: float = 2.0) -> bool:
    """Release a claimed job back to queued without consuming an attempt (CAS on lease_id)."""
    delay = max(0.2, float(delay_sec))
    clean_err = str(reason or "Deferred")[:500]
    with eta_connect() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE public.eta_jobs
                SET status = 'queued',
                    error = %s,
                    attempts = GREATEST(0, attempts - 1),
                    run_after = now() + make_interval(secs => %s),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s AND lease_id = %s AND status = 'running'
                RETURNING execution_id
                """,
                (clean_err, delay, uuid.UUID(job.id), uuid.UUID(str(job.lease_id))),
            ).fetchone()
            if not row:
                return False
            if row.get("execution_id") is not None:
                update_execution_state(conn, row["execution_id"])
            return True


def mark_job_failed(
    job: EtaJob,
    error: str,
    *,
    delay_sec: Optional[float] = None,
    force_terminal: bool = False,
    result: Optional[dict] = None,
) -> Tuple[bool, str]:
    """CAS failure/retry on lease_id; cascades cancel on permanent failure."""
    delay = retry_delay_for_attempt(job.attempts) if delay_sec is None else max(0.0, float(delay_sec))
    terminal = bool(force_terminal) or (job.attempts >= job.max_attempts)
    new_status = "failed" if terminal else "queued"
    clean_err = str(error or "Job failed")[:2000]
    store_result = result is not None and terminal
    result_value = Jsonb(result) if store_result else None

    with eta_connect() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE public.eta_jobs
                SET status = %s,
                    error = %s,
                    result = CASE WHEN %s THEN %s ELSE result END,
                    run_after = CASE WHEN %s THEN NULL ELSE now() + make_interval(secs => %s) END,
                    progress = CASE WHEN %s THEN 100 ELSE progress END,
                    finished_at = CASE WHEN %s THEN COALESCE(finished_at, now()) ELSE finished_at END,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s AND lease_id = %s AND status = 'running'
                RETURNING execution_id
                """,
                (new_status, clean_err, store_result, result_value,
                 terminal, delay, terminal, terminal,
                 uuid.UUID(job.id), uuid.UUID(str(job.lease_id))),
            ).fetchone()
            if not row:
                return False, "lease_lost"
            if terminal:
                cancel_descendants(
                    conn,
                    job_id=uuid.UUID(job.id),
                    error_message=f"Upstream dependency failed: {job.id}",
                )
                drop_webhook_outbox_for_job(conn, job_name=job.name, payload=job.payload)
            else:
                notify_workload(conn, job.workload.value)
            if row.get("execution_id") is not None:
                update_execution_state(conn, row["execution_id"])
            return True, new_status


def mark_job_cancelled(job: EtaJob, error: str = "Cancelled") -> bool:
    """CAS-cancel a running job after its handler observed cancellation."""
    clean_err = str(error or "Cancelled")[:2000]
    with eta_connect() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE public.eta_jobs
                SET status = 'cancelled',
                    error = CASE WHEN cancel_requested THEN '' ELSE COALESCE(error, '') END,
                    cancel_requested = TRUE,
                    progress = 100,
                    finished_at = COALESCE(finished_at, now()),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s AND lease_id = %s AND status = 'running'
                RETURNING execution_id
                """,
                (uuid.UUID(job.id), uuid.UUID(str(job.lease_id))),
            ).fetchone()
            if not row:
                return False
            cancel_descendants(
                conn,
                job_id=uuid.UUID(job.id),
                error_message=f"Upstream dependency cancelled: {job.id}",
            )
            if row.get("execution_id") is not None:
                update_execution_state(conn, row["execution_id"])
            return True


def _job_cancel_requested(job_id: uuid.UUID) -> bool:
    try:
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT status, cancel_requested FROM public.eta_jobs WHERE id = %s",
                (job_id,),
            ).fetchone()
        if not row:
            return False
        return bool(row.get("cancel_requested")) or str(row.get("status") or "") == "cancelled"
    except Exception:
        return False


def sample_workload_depth(workload: JobWorkload) -> int:
    ensure_tables()
    with eta_connect() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM public.eta_jobs WHERE status = 'queued' AND workload = %s",
            (JobWorkload(workload).value,),
        ).fetchone()
    return int((row or {}).get("n") or 0)


def timeout_grace_seconds() -> float:
    raw = os.environ.get("ETA_TIMEOUT_GRACE_SECONDS", "2.0")
    try:
        return max(0.0, min(60.0, float(raw)))
    except (TypeError, ValueError):
        return 2.0


def execute_claimed_job(
    job: EtaJob,
    *,
    heartbeat: LeaseHeartbeat,
    metrics: WorkerMetrics,
    role: str,
) -> None:
    """Run one claimed job under tenant context, lease heartbeat, and CAS finalization."""
    jid = uuid.UUID(job.id)
    lid = uuid.UUID(str(job.lease_id))
    cancel_event = threading.Event()
    timeout_event = threading.Event()
    handler = get_handler(job.name)
    lease_ttl = handler.lease_sec if (handler and handler.lease_sec is not None) else None
    heartbeat.register(jid, lid, cancel_event, lease_sec=lease_ttl)
    metrics.record_job_start()
    started = time.monotonic()
    final_status = "failed"
    timeout_sec = None
    if handler is not None and handler.timeout_sec is not None:
        try:
            timeout_sec = float(handler.timeout_sec)
        except (TypeError, ValueError):
            timeout_sec = None
    deadline_at = None
    deadline_mono = None
    if timeout_sec is not None and timeout_sec > 0:
        deadline_at = datetime.now(timezone.utc) + timedelta(seconds=timeout_sec)
        deadline_mono = started + timeout_sec

    box: dict[str, Any] = {}

    def _run_handler() -> None:
        schema_name = job.schema_name if tenant.valid_schema(job.schema_name) else "public"
        tenant_tokens = tenant.activate(schema_name, None)
        ctx_tokens = set_job_context(
            job_id=jid,
            lease_id=lid,
            schema_name=schema_name,
            cancel_event=cancel_event,
            deadline_at=deadline_at,
            timeout_event=timeout_event,
        )
        try:
            try:
                if handler is None:
                    raise RuntimeError(f"Unknown ETA job handler: {job.name}")
                payload: Any = job.payload
                if handler.input_model is not None:
                    payload = handler.input_model.model_validate(payload)
                if inspect.iscoroutinefunction(handler.fn):
                    box["raw_result"] = asyncio.run(handler.fn(payload))
                else:
                    box["raw_result"] = handler.fn(payload)
            except BaseException as exc:  # carried to the executor thread for CAS finalization
                box["exc"] = exc
        finally:
            reset_job_context(ctx_tokens)
            tenant.reset(tenant_tokens)

    hthread = threading.Thread(
        target=_run_handler,
        name=f"{threading.current_thread().name}-handler-{job.id[:8]}",
        daemon=True,
    )
    hthread.start()
    grace = timeout_grace_seconds()

    try:
        timeout_started: Optional[float] = None
        cancel_started: Optional[float] = None
        abandoned_reason: Optional[str] = None
        while hthread.is_alive():
            now = time.monotonic()
            if (
                deadline_mono is not None
                and timeout_started is None
                and now >= deadline_mono
                and not cancel_event.is_set()
                and not _job_cancel_requested(jid)
            ):
                timeout_event.set()
                timeout_started = now
                cancel_event.set()
            if timeout_started is not None and now >= timeout_started + grace:
                abandoned_reason = "timeout"
                break
            if cancel_event.is_set() and timeout_started is None:
                if cancel_started is None:
                    cancel_started = now
                elif now >= cancel_started + grace:
                    abandoned_reason = "cancel"
                    break
            else:
                cancel_started = None
            hthread.join(timeout=0.05)

        if abandoned_reason == "timeout":
            heartbeat.unregister(jid)
            ok, _ = mark_job_failed(job, "Job timed out", force_terminal=True)
            if not ok:
                metrics.record_lease_lost()
                final_status = "lease_lost"
            else:
                final_status = "failed"
            logger.warning("[%s] timed out job=%s name=%s after %.1fs", role, job.id, job.name, timeout_sec)
            return
        if abandoned_reason == "cancel":
            heartbeat.unregister(jid)
            raise LeaseLostError(f"ETA job abandoned after cancellation grace: {job.id}")

        if _job_cancel_requested(jid) and cancel_event.is_set():
            heartbeat.unregister(jid)
            if mark_job_cancelled(job):
                final_status = "cancelled"
                logger.info("[%s] cancelled job=%s name=%s", role, job.id, job.name)
                return
            raise LeaseLostError(f"ETA lease lost or job cancelled: {job.id}")
        if timeout_event.is_set():
            heartbeat.unregister(jid)
            ok, _ = mark_job_failed(job, "Job timed out", force_terminal=True)
            if not ok:
                metrics.record_lease_lost()
                final_status = "lease_lost"
            else:
                final_status = "failed"
            logger.warning("[%s] timed out job=%s name=%s after %.1fs", role, job.id, job.name, timeout_sec)
            return
        if cancel_event.is_set():
            if _job_cancel_requested(jid):
                heartbeat.unregister(jid)
                if mark_job_cancelled(job):
                    final_status = "cancelled"
                    logger.info("[%s] cancelled job=%s name=%s", role, job.id, job.name)
                    return
            raise LeaseLostError(f"ETA lease lost or job cancelled: {job.id}")
        if "exc" in box:
            raise box["exc"]
        if handler is None:
            raise RuntimeError(f"Unknown ETA job handler: {job.name}")
        result = normalize_result(handler, box.get("raw_result"))
        heartbeat.unregister(jid)
        if _job_cancel_requested(jid) and mark_job_cancelled(job):
            final_status = "cancelled"
            logger.info("[%s] cancelled job=%s name=%s", role, job.id, job.name)
            return
        ok = mark_job_succeeded(job, result)
        if not ok:
            metrics.record_lease_lost()
            final_status = "lease_lost"
        else:
            final_status = "succeeded"
    except LeaseLostError:
        heartbeat.unregister(jid)
        if cancel_event.is_set() and _job_cancel_requested(jid) and mark_job_cancelled(job):
            final_status = "cancelled"
            logger.info("[%s] cancelled job=%s name=%s", role, job.id, job.name)
        else:
            metrics.record_lease_lost()
            final_status = "lease_lost"
            logger.warning("[%s] aborted after lease loss job=%s name=%s", role, job.id, job.name)
    except EtaDeferredError as defer_exc:
        heartbeat.unregister(jid)
        ok = mark_job_deferred(job, str(defer_exc), delay_sec=defer_exc.delay_sec)
        final_status = "deferred" if ok else "lease_lost"
        logger.info("[%s] deferred job=%s name=%s delay=%.1fs", role, job.id, job.name, defer_exc.delay_sec)
    except EtaTerminalError as term_exc:
        heartbeat.unregister(jid)
        ok, _ = mark_job_failed(job, str(term_exc), force_terminal=True)
        final_status = "failed" if ok else "lease_lost"
        logger.warning("[%s] terminal failure job=%s name=%s: %s", role, job.id, job.name, str(term_exc)[:240])
    except Exception as exc:
        heartbeat.unregister(jid)
        if cancel_event.is_set() and _job_cancel_requested(jid):
            ok_c = mark_job_cancelled(job)
            final_status = "cancelled" if ok_c else "lease_lost"
            if not ok_c:
                metrics.record_lease_lost()
            logger.info("[%s] cancelled job=%s name=%s", role, job.id, job.name)
        else:
            try:
                from job_service import JobFailed
            except Exception:
                JobFailed = ()  # type: ignore[assignment]
            failure_result = getattr(exc, "result", None) if isinstance(exc, JobFailed) else None
            force_terminal = isinstance(failure_result, dict)
            ok, new_status = mark_job_failed(
                job,
                str(exc),
                force_terminal=force_terminal,
                result=failure_result if force_terminal else None,
            )
            if not ok:
                metrics.record_lease_lost()
                final_status = "lease_lost"
            else:
                final_status = "retried" if new_status == "queued" else "failed"
            logger.exception("[%s] job failed job=%s name=%s status=%s", role, job.id, job.name, final_status)
    finally:
        heartbeat.unregister(jid)
        metrics.record_job_end(job.name, final_status, time.monotonic() - started)


class QueueNotifier:
    """Dedicated autocommit LISTEN connection for sub-10ms push wakeup."""

    def __init__(self, target_workload: JobWorkload) -> None:
        self._wl = JobWorkload(target_workload).value
        self._conn = None
        self._enabled = str(os.environ.get("ETA_LISTEN", "1")).strip().lower() not in ("0", "false", "no", "off")
        self._backoff = 0.25

    def wait(self, stop_event: threading.Event, timeout: float) -> None:
        if not self._enabled:
            stop_event.wait(timeout=timeout)
            return
        try:
            import psycopg
        except Exception:
            stop_event.wait(timeout=timeout)
            return
        if self._conn is None or getattr(self._conn, "closed", True):
            try:
                self._conn = psycopg.connect(
                    listen_database_url(),
                    autocommit=True,
                    connect_timeout=3,
                )
                self._conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                self._backoff = 0.25
            except Exception:
                self._conn = None
                stop_event.wait(timeout=min(timeout, self._backoff))
                self._backoff = min(5.0, self._backoff * 2.0)
                return
        deadline = time.monotonic() + max(0.05, float(timeout))
        while not stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                rlist, _, _ = select.select([self._conn.fileno()], [], [], min(0.25, remaining))
                if rlist:
                    woke = False
                    for note in self._conn.notifies(timeout=0.0):
                        payload = str(getattr(note, "payload", "") or "").strip().lower()
                        if not payload or payload == self._wl:
                            woke = True
                    if woke:
                        return
            except Exception:
                self.close()
                return

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None


def run_pool_worker(
    *,
    role: str,
    workload: JobWorkload,
    max_concurrency: int,
    worker_id: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    metrics: Optional[WorkerMetrics] = None,
    enable_metrics_server: bool = False,
    register_signals: bool = True,
    poll_interval: Optional[float] = None,
    lease_sec: Optional[float] = None,
    heartbeat_interval: Optional[float] = None,
    grace_sec: Optional[float] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> int:
    """Shared bounded ThreadPoolExecutor loop for ETA CPU and ETA IO workers."""
    from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

    ensure_tables()
    wl = JobWorkload(workload)
    wid = worker_id or os.environ.get("ETA_WORKER_ID") or f"{role}-{uuid.uuid4().hex[:12]}"
    conc = max(1, int(max_concurrency))
    stop = stop_event or threading.Event()
    met = metrics or WorkerMetrics(role=role)
    if register_signals:
        install_signal_handlers(stop, met)
    poll = poll_interval_seconds() if poll_interval is None else max(0.05, float(poll_interval))
    grace = shutdown_grace_seconds() if grace_sec is None else max(0.5, float(grace_sec))

    heartbeat = LeaseHeartbeat(interval_sec=heartbeat_interval, lease_sec=lease_sec)
    heartbeat.start()
    notifier = QueueNotifier(wl)
    presence = WorkerPresence(worker_id=wid, role=role, workload=wl.value, concurrency=conc)
    met.start_watchdog()
    if enable_metrics_server:
        port = met.start_http_server()
        met.start_sampler_thread(lambda: met.record_queue_depth(wl.value, sample_workload_depth(wl)))
        logger.info("[%s] metrics listening on :%d", role, port)

    def _stopping() -> bool:
        return stop.is_set() or (should_stop is not None and bool(should_stop()))

    running: dict[Future, str] = {}
    logger.info("[%s] ETA %s worker started (worker_id=%s, concurrency=%d)", role, wl.value, wid, conc)

    try:
        with ThreadPoolExecutor(max_workers=conc, thread_name_prefix=f"eta-{wl.value}") as executor:
            drain_deadline: Optional[float] = None
            while True:
                met.beat_loop()
                presence.beat(active_jobs=len(running))
                heartbeat.poll_cancellations()
                # Reap completed futures.
                for fut in [f for f in list(running.keys()) if f.done()]:
                    jid = running.pop(fut, "?")
                    try:
                        fut.result()
                    except Exception as exc:
                        logger.exception("[%s] worker future failed job=%s: %r", role, jid, exc)

                if _stopping():
                    met.set_draining(True)
                    if not running:
                        break
                    if drain_deadline is None:
                        drain_deadline = time.monotonic() + grace
                        logger.info("[%s] draining %d in-flight job(s) (grace=%.1fs)", role, len(running), grace)
                    remaining = drain_deadline - time.monotonic()
                    if remaining <= 0:
                        logger.warning("[%s] grace expired with %d job(s) still running; lease reaper will recover", role, len(running))
                        break
                    wait(set(running.keys()), timeout=min(0.5, remaining), return_when=FIRST_COMPLETED)
                    continue

                if len(running) >= conc:
                    wait(set(running.keys()), timeout=min(0.5, poll), return_when=FIRST_COMPLETED)
                    continue

                try:
                    claimed = claim_next_job(workload=wl, worker_id=wid, lease_sec=lease_sec)
                    met.record_db_health(True)
                except Exception as exc:
                    met.record_db_health(False)
                    logger.exception("[%s] claim loop error: %r", role, exc)
                    if running:
                        wait(set(running.keys()), timeout=min(poll, 1.0), return_when=FIRST_COMPLETED)
                    else:
                        stop.wait(timeout=poll)
                    continue

                if claimed is None:
                    if running:
                        wait(set(running.keys()), timeout=min(0.5, poll), return_when=FIRST_COMPLETED)
                    else:
                        notifier.wait(stop, poll)
                    continue

                job, wait_sec = claimed
                met.record_queue_wait(wl.value, wait_sec)
                fut = executor.submit(
                    execute_claimed_job,
                    job,
                    heartbeat=heartbeat,
                    metrics=met,
                    role=role,
                )
                running[fut] = job.id
    finally:
        notifier.close()
        heartbeat.stop()
        met.stop()
        logger.info("[%s] ETA %s worker stopped", role, wl.value)
    return 0
