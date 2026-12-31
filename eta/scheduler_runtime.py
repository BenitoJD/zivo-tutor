"""ETA Scheduler runtime: reconciled, SKIP LOCKED periodic task runner."""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Sequence, Tuple

from eta.db import eta_connect
from eta.metrics import WorkerMetrics
from eta.schema import ensure_tables
from eta.scheduler_registry import EtaSchedulerDefinition, list_scheduler_definitions
from eta.worker_core import install_signal_handlers
from eta.workers import WorkerPresence

logger = logging.getLogger(__name__)

SCHEDULER_OWNER_ID = "eta-scheduler-" + uuid.uuid4().hex[:12]


def scheduler_lease_seconds() -> float:
    raw = os.environ.get("ETA_SCHEDULER_LEASE_SECONDS", "300")
    try:
        return max(30.0, min(3600.0, float(raw)))
    except (TypeError, ValueError):
        return 300.0


@dataclass(frozen=True)
class ReservedEtaSchedule:
    schedule_id: uuid.UUID
    schedule_key: str
    definition: EtaSchedulerDefinition


def _now_utc(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def reconcile_scheduler_definitions(
    *,
    now: Optional[datetime] = None,
    definitions: Optional[Sequence[EtaSchedulerDefinition]] = None,
) -> dict:
    """Sync in-code ``@eta_scheduler`` definitions into ``public.eta_schedules``.

    - New schedules are inserted enabled with ``next_run_at = now + interval``.
    - Removed schedules are marked ``is_orphaned = TRUE`` and ``enabled = FALSE``.
    - Previously orphaned schedules that return are re-enabled cleanly.
    """
    ensure_tables()
    resolved_now = _now_utc(now)
    defs = list(definitions) if definitions is not None else list(list_scheduler_definitions().values())
    active_keys = {d.key for d in defs}
    inserted = 0
    restored = 0
    orphaned = 0

    with eta_connect() as conn:
        with conn.transaction():
            rows = conn.execute("SELECT * FROM public.eta_schedules FOR UPDATE").fetchall()
            existing = {str(r["schedule_key"]): r for r in rows}

            for d in defs:
                row = existing.get(d.key)
                if row is None:
                    conn.execute(
                        """
                        INSERT INTO public.eta_schedules (
                            id, schedule_key, enabled, is_orphaned, next_run_at, last_error
                        )
                        VALUES (%s, %s, TRUE, FALSE, %s, NULL)
                        """,
                        (uuid.uuid4(), d.key, d.next_run_after(resolved_now)),
                    )
                    inserted += 1
                else:
                    was_orphaned = bool(row.get("is_orphaned"))
                    next_at = row.get("next_run_at")
                    if was_orphaned or next_at is None:
                        next_at = d.next_run_after(resolved_now)
                    if was_orphaned:
                        conn.execute(
                            """
                            UPDATE public.eta_schedules
                            SET is_orphaned = FALSE,
                                enabled = TRUE,
                                next_run_at = %s,
                                last_error = NULL,
                                updated_at = now()
                            WHERE id = %s
                            """,
                            (next_at, row["id"]),
                        )
                        restored += 1
                    elif row.get("next_run_at") is None:
                        conn.execute(
                            "UPDATE public.eta_schedules SET next_run_at = %s, updated_at = now() WHERE id = %s",
                            (next_at, row["id"]),
                        )

            for key, row in existing.items():
                if key not in active_keys and (not row.get("is_orphaned") or row.get("enabled")):
                    conn.execute(
                        """
                        UPDATE public.eta_schedules
                        SET enabled = FALSE, is_orphaned = TRUE, updated_at = now()
                        WHERE id = %s
                        """,
                        (row["id"],),
                    )
                    orphaned += 1

    return {"inserted": inserted, "restored": restored, "orphaned": orphaned}


def _reserve_due_schedules(resolved_now: datetime) -> Tuple[List[ReservedEtaSchedule], int]:
    defs_by_key = list_scheduler_definitions()
    reserved: List[ReservedEtaSchedule] = []
    lease_owner = SCHEDULER_OWNER_ID
    lease_until = resolved_now + timedelta(seconds=scheduler_lease_seconds())
    with eta_connect() as conn:
        with conn.transaction():
            rows = conn.execute(
                """
                SELECT * FROM public.eta_schedules
                WHERE enabled = TRUE
                  AND is_orphaned = FALSE
                  AND next_run_at <= %s
                  AND (lease_expires_at IS NULL OR lease_expires_at <= %s)
                ORDER BY next_run_at ASC
                FOR UPDATE SKIP LOCKED
                """,
                (resolved_now, resolved_now),
            ).fetchall()
            for row in rows:
                key = str(row["schedule_key"])
                definition = defs_by_key.get(key)
                if definition is None:
                    conn.execute(
                        """
                        UPDATE public.eta_schedules
                        SET enabled = FALSE,
                            is_orphaned = TRUE,
                            last_error = 'Scheduler definition no longer exists',
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (row["id"],),
                    )
                    continue
                # Reserve with a lease; next_run_at advances only after the run is recorded,
                # so a crash mid-run is retried once the lease expires instead of skipping a tick.
                conn.execute(
                    """
                    UPDATE public.eta_schedules
                    SET lease_owner = %s,
                        lease_expires_at = %s,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (lease_owner, lease_until, row["id"]),
                )
                reserved.append(
                    ReservedEtaSchedule(
                        schedule_id=uuid.UUID(str(row["id"])),
                        schedule_key=key,
                        definition=definition,
                    )
                )
    return reserved, len(reserved)


def _record_schedule_result(reserved: ReservedEtaSchedule, resolved_now: datetime, error: Optional[str]) -> None:
    next_at = reserved.definition.next_run_after(resolved_now)
    with eta_connect() as conn:
        with conn.transaction():
            if error is None:
                cur = conn.execute(
                    """
                    UPDATE public.eta_schedules
                    SET last_run_at = %s,
                        next_run_at = %s,
                        last_error = NULL,
                        lease_owner = '',
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE id = %s AND lease_owner = %s
                    """,
                    (resolved_now, next_at, reserved.schedule_id, SCHEDULER_OWNER_ID),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE public.eta_schedules
                    SET next_run_at = %s,
                        last_error = %s,
                        lease_owner = '',
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE id = %s AND lease_owner = %s
                    """,
                    (next_at, str(error)[:2000], reserved.schedule_id, SCHEDULER_OWNER_ID),
                )
            if int(getattr(cur, "rowcount", 0) or 0) == 0:
                logger.warning(
                    "[eta-scheduler] lost lease while recording schedule key=%s",
                    reserved.schedule_key,
                )


def run_due_schedules(*, now: Optional[datetime] = None) -> int:
    """Claim due schedules in a short DB tx, run functions with NO open DB tx, record result."""
    ensure_tables()
    resolved_now = _now_utc(now)
    reserved, count = _reserve_due_schedules(resolved_now)
    for item in reserved:
        err: Optional[str] = None
        try:
            item.definition.fn()
        except Exception as exc:
            err = str(exc)
            logger.exception("[eta-scheduler] schedule failed key=%s", item.schedule_key)
        try:
            _record_schedule_result(item, resolved_now, err)
        except Exception as rec_exc:
            logger.warning("[eta-scheduler] failed to record result key=%s: %r", item.schedule_key, rec_exc)
    return count


def poll_interval_seconds() -> float:
    raw = os.environ.get("ETA_SCHEDULER_POLL_INTERVAL_SECONDS", "5.0")
    try:
        return max(0.2, float(raw))
    except (TypeError, ValueError):
        return 5.0


def run_eta_scheduler(
    *,
    stop_event: Optional[threading.Event] = None,
    metrics: Optional[WorkerMetrics] = None,
    enable_metrics_server: bool = False,
    register_signals: bool = True,
    poll_interval: Optional[float] = None,
    extra_threads: Optional[Sequence[tuple[str, object]]] = None,
) -> int:
    """Run the dedicated ETA scheduler worker loop until SIGTERM/SIGINT."""
    ensure_tables()
    stop = stop_event or threading.Event()
    met = metrics or WorkerMetrics(role="eta-scheduler")
    if register_signals:
        install_signal_handlers(stop, met)
    interval = poll_interval_seconds() if poll_interval is None else max(0.2, float(poll_interval))

    presence = WorkerPresence(
        worker_id=SCHEDULER_OWNER_ID,
        role="eta-scheduler",
        workload="scheduler",
        concurrency=1,
    )
    met.start_watchdog()
    if enable_metrics_server:
        port = met.start_http_server()
        logger.info("[eta-scheduler] metrics listening on :%d", port)

    try:
        rec = reconcile_scheduler_definitions()
        met.record_db_health(True)
        logger.info("[eta-scheduler] reconciled schedules: %s", rec)
    except Exception as exc:
        met.record_db_health(False)
        logger.exception("[eta-scheduler] startup reconcile failed: %r", exc)

    bg_threads: List[threading.Thread] = []
    for name, fn in (extra_threads or ()):
        t = threading.Thread(target=fn, args=(stop,), name=name, daemon=True)
        t.start()
        bg_threads.append(t)

    logger.info("[eta-scheduler] started (poll=%.2fs, schedules=%d)", interval, len(list_scheduler_definitions()))
    try:
        while not stop.is_set():
            met.beat_loop()
            presence.beat(active_jobs=1)
            try:
                fired = run_due_schedules()
                met.record_db_health(True)
                if fired:
                    logger.info("[eta-scheduler] dispatched %d schedule(s)", fired)
            except Exception as exc:
                met.record_db_health(False)
                logger.exception("[eta-scheduler] loop error: %r", exc)
            stop.wait(timeout=interval)
    finally:
        met.set_draining(True)
        stop.set()
        for t in bg_threads:
            t.join(timeout=3.0)
        met.stop()
        logger.info("[eta-scheduler] stopped")
    return 0
