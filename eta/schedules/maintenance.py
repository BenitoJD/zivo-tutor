"""Periodic schedules executed by the dedicated ETA scheduler worker."""
from __future__ import annotations

import logging
import os

from eta.db import eta_connect
from eta.lease import reap_expired_leases
from eta.scheduler_registry import eta_scheduler

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        return max(minimum, min(maximum, int(float(raw))))
    except (TypeError, ValueError):
        return int(default)


def prune_completed_eta_rows(days: int = 14) -> dict:
    keep_days = max(1, min(int(days), 365))
    with eta_connect() as conn:
        with conn.transaction():
            cur_jobs = conn.execute(
                """
                DELETE FROM public.eta_jobs
                WHERE execution_id IS NULL
                  AND status IN ('succeeded', 'failed', 'cancelled')
                  AND updated_at < now() - make_interval(days => %s)
                """,
                (keep_days,),
            )
            cur_execs = conn.execute(
                """
                DELETE FROM public.eta_executions
                WHERE status IN ('succeeded', 'partial_failed', 'failed', 'cancelled')
                  AND completed_at IS NOT NULL
                  AND completed_at < now() - make_interval(days => %s)
                """,
                (keep_days,),
            )
    return {"jobs": int(cur_jobs.rowcount or 0), "executions": int(cur_execs.rowcount or 0)}


@eta_scheduler(key="eta.reap_expired_leases", every_seconds=30)
def schedule_eta_reaper() -> None:
    res = reap_expired_leases()
    if res.get("requeued") or res.get("failed"):
        logger.info("[eta-scheduler] reaped ETA leases: %s", res)


@eta_scheduler(key="zivo.legacy_reap_expired_leases", every_seconds=30)
def schedule_legacy_reaper() -> None:
    import job_runner

    res = job_runner.reap_expired_leases()
    if res.get("requeued") or res.get("failed"):
        logger.info("[eta-scheduler] reaped legacy leases: %s", res)
    job_runner.prune_stale_workers(max_age_sec=120)


def enqueue_due_webhooks_once(*, limit: Optional[int] = None) -> int:
    """Claim due rows from ``public.webhook_outbox`` and enqueue them onto ``eta-io``."""
    import central_scheduler
    import eta
    import webhook_queue
    from eta.models import JobWorkload

    batch = int(limit) if limit is not None else _env_int("ZIVO_WEBHOOK_BATCH", 50, 1, 200)
    enqueued = 0
    while True:
        claimed = central_scheduler.claim_due_webhooks(
            limit=batch,
            lease_sec=float(webhook_queue.RETRY_LEASE_SEC),
        )
        if not claimed:
            break
        for schema, delivery_id in claimed:
            eta.submit_job(
                name="zivo.webhook.deliver",
                payload={"schema_name": schema, "delivery_id": int(delivery_id)},
                schema_name=schema,
                workload=JobWorkload.io,
                dedupe_key=f"webhook:{delivery_id}",
            )
            enqueued += 1
        if len(claimed) < batch:
            break
    return enqueued


def eta_webhook_enqueue_loop(stop_event: Any) -> None:
    """Push-woken webhook fan-out loop: enqueues ``zivo.webhook.deliver`` onto ``eta-io``."""
    import select
    import central_scheduler

    listen_conn = None
    listen_enabled = str(os.environ.get("ZIVO_JOB_LISTEN", "1")).strip().lower() not in ("0", "false", "no", "off")
    backoff = 0.5
    try:
        import psycopg
    except Exception:
        psycopg = None
    try:
        while not stop_event.is_set():
            try:
                enqueue_due_webhooks_once()
            except Exception as exc:
                logger.warning("[eta-scheduler] webhook enqueue loop error: %r", exc)
            interval = _env_int("ZIVO_WEBHOOK_WORKER_INTERVAL", 15, 2, 300)
            if listen_enabled and psycopg is not None:
                if listen_conn is None or getattr(listen_conn, "closed", True):
                    try:
                        listen_conn = psycopg.connect(
                            central_scheduler.listen_database_url(),
                            autocommit=True,
                            connect_timeout=3,
                        )
                        listen_conn.execute("LISTEN " + central_scheduler.WEBHOOK_NOTIFY_CHANNEL)
                        backoff = 0.5
                    except Exception:
                        listen_conn = None
                        stop_event.wait(timeout=min(interval, backoff))
                        backoff = min(10.0, backoff * 2.0)
                        continue
                try:
                    rlist, _, _ = select.select([listen_conn.fileno()], [], [], min(float(interval), 5.0))
                    if rlist:
                        for _n in listen_conn.notifies(timeout=0.0):
                            pass
                except Exception:
                    try:
                        listen_conn.close()
                    except Exception:
                        pass
                    listen_conn = None
            else:
                stop_event.wait(timeout=interval)
    finally:
        if listen_conn is not None:
            try:
                listen_conn.close()
            except Exception:
                pass


@eta_scheduler(key="zivo.webhooks_drain", every_seconds=15)
def schedule_webhooks_drain() -> None:
    enqueue_due_webhooks_once()


@eta_scheduler(key="zivo.review_due_and_retention", every_seconds=60)
def schedule_maintenance() -> None:
    import central_scheduler
    import history_db
    import job_runner
    import tenant
    import webhook_queue

    event_interval = _env_int("ZIVO_EVENT_INTERVAL", 60, 10, 3600)
    retention_interval = _env_int("ZIVO_RETENTION_INTERVAL", 21600, 300, 86400)
    batch = _env_int("ZIVO_SCHEDULE_BATCH", 25, 1, 200)

    due_reviews = central_scheduler.claim_due_schedules(
        "review_due", limit=batch, lease_sec=120.0, worker_id=job_runner.BOOT_ID,
    )
    for item in due_reviews:
        schema = item["schema_name"]
        prev_sig = str(item.get("last_sig") or "")
        new_sig = prev_sig
        tokens = tenant.activate(schema, None)
        try:
            summary = history_db.review_summary()
            due = int(summary.get("due_now") or 0)
            if due <= 0:
                new_sig = ""
            else:
                sig = f"{due}:{int(summary.get('due_reviews') or 0)}:{int(summary.get('new') or 0)}"
                new_sig = sig
                if sig != prev_sig:
                    with history_db._connect() as conn:
                        webhook_queue.enqueue_event(conn, "review_due", {
                            "due_now": due,
                            "due_reviews": int(summary.get("due_reviews") or 0),
                            "new": int(summary.get("new") or 0),
                            "next_due_at": summary.get("next_due_at"),
                            "summary": {
                                k: summary.get(k)
                                for k in ("due_now", "due_reviews", "new", "total_items", "mastered")
                                if k in summary
                            },
                        })
        except Exception:
            pass
        finally:
            tenant.reset(tokens)
        central_scheduler.finish_schedule(schema, "review_due", "", delay_sec=event_interval, last_sig=new_sig)

    due_ret = central_scheduler.claim_due_schedules(
        "retention", limit=batch, lease_sec=300.0, worker_id=job_runner.BOOT_ID,
    )
    for item in due_ret:
        schema = item["schema_name"]
        tokens = tenant.activate(schema, None)
        try:
            history_db.apply_retention()
        except Exception:
            pass
        finally:
            tenant.reset(tokens)
        central_scheduler.finish_schedule(schema, "retention", "", delay_sec=retention_interval)


@eta_scheduler(key="zivo.lms_sync", every_minutes=15)
def schedule_lms_sync() -> None:
    import central_scheduler
    import history_db
    import job_runner
    import lms_sync
    import tenant
    import webhook_queue

    default_interval = _env_int("ZIVO_LMS_SYNC_INTERVAL", 10800, 60, 86400)
    deadline_interval = _env_int("ZIVO_LMS_DEADLINE_INTERVAL", 900, 60, 86400)
    batch = _env_int("ZIVO_LMS_SYNC_MAX_FEEDS", 10, 1, 50)

    due_feeds = central_scheduler.claim_due_schedules(
        "lms_feed", limit=batch, lease_sec=300.0, worker_id=job_runner.BOOT_ID,
    )
    for item in due_feeds:
        schema = item["schema_name"]
        target_id = str(item.get("target_id") or "")
        try:
            fid = int(target_id)
        except (TypeError, ValueError):
            central_scheduler.drop_schedule(schema, "lms_feed", target_id)
            continue
        next_at = None
        drop = False
        tokens = tenant.activate(schema, None)
        try:
            with history_db._connect() as conn:
                row = conn.execute(
                    "SELECT id, enabled, source FROM lms_feeds WHERE id = %s",
                    (fid,),
                ).fetchone()
                if not row or not row.get("enabled") or row.get("source") != "ics":
                    drop = True
                else:
                    res = lms_sync.sync_feed(conn, fid)
                    if res and (res.get("added") or res.get("moved") or res.get("removed")):
                        webhook_queue.enqueue_event(conn, "deadline_changed", {
                            "feed_id": fid,
                            "added": len(res.get("added") or []),
                            "moved": len(res.get("moved") or []),
                            "removed": len(res.get("removed") or []),
                        })
                    updated = conn.execute(
                        "SELECT next_fetch_at FROM lms_feeds WHERE id = %s",
                        (fid,),
                    ).fetchone()
                    next_at = (updated or {}).get("next_fetch_at")
                    lms_sync.fire_due_deadlines(
                        conn,
                        emit=lambda n, p, k: webhook_queue.enqueue_event(conn, n, p, dedupe_key=k),
                    )
        except Exception as exc:
            logger.warning("[eta-scheduler] lms feed %s schema=%s failed: %r", fid, schema, exc)
        finally:
            tenant.reset(tokens)
        if drop:
            central_scheduler.drop_schedule(schema, "lms_feed", target_id)
        else:
            central_scheduler.finish_schedule(schema, "lms_feed", target_id, delay_sec=default_interval, next_run_at=next_at)

    due_dl = central_scheduler.claim_due_schedules(
        "lms_deadlines", limit=batch, lease_sec=180.0, worker_id=job_runner.BOOT_ID,
    )
    for item in due_dl:
        schema = item["schema_name"]
        tokens = tenant.activate(schema, None)
        try:
            with history_db._connect() as conn:
                lms_sync.fire_due_deadlines(
                    conn,
                    emit=lambda n, p, k: webhook_queue.enqueue_event(conn, n, p, dedupe_key=k),
                )
        except Exception as exc:
            logger.warning("[eta-scheduler] lms deadlines schema=%s failed: %r", schema, exc)
        finally:
            tenant.reset(tokens)
        central_scheduler.finish_schedule(schema, "lms_deadlines", "", delay_sec=deadline_interval)


@eta_scheduler(key="zivo.prune_queues_and_state", every_minutes=60)
def schedule_prune() -> None:
    import audio_ingest
    import job_runner

    keep_days = _env_int("ZIVO_JOB_QUEUE_RETENTION_DAYS", 14, 1, 365)
    eta_pruned = prune_completed_eta_rows(days=keep_days)
    q_pruned = job_runner.prune_completed_queue(days=keep_days)
    u_pruned = audio_ingest.prune_stale_uploads()
    state_pruned = {}
    try:
        import runtime_state

        state_pruned = runtime_state.prune_expired()
    except Exception:
        pass
    chat_events_pruned = 0
    try:
        from eta.workflows import chat_turn

        keep_hours = _env_int("ZIVO_CHAT_TURN_EVENT_RETENTION_HOURS", 24, 1, 24 * 30)
        chat_events_pruned = chat_turn.prune_turn_events(hours=keep_hours)
    except Exception:
        pass
    if eta_pruned["jobs"] or eta_pruned["executions"] or q_pruned or u_pruned or state_pruned or chat_events_pruned:
        logger.info(
            "[eta-scheduler] pruned eta=%s legacy_queue=%d stale_uploads=%d state=%s chat_events=%d",
            eta_pruned, q_pruned, u_pruned, state_pruned, chat_events_pruned,
        )


@eta_scheduler(key="zivo.blog_publish", every_minutes=30)
def schedule_blog_publish() -> None:
    from eta.workflows.blog_publish import maybe_enqueue_scheduled_blog_publish

    job = maybe_enqueue_scheduled_blog_publish()
    if job is not None:
        logger.info("[eta-scheduler] ensured blog publish job id=%s dedupe=%s", job.id, job.dedupe_key)
