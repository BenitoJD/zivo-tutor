#!/usr/bin/env python3
"""Dedicated background worker entrypoint for all durable Zivo background work.

Run the web server with ``ZIVO_ROLE=web`` (or ``ZIVO_RUN_JOB_WORKERS=0``) and run
one or more worker processes with this script. Workers claim jobs through the
shared PostgreSQL queue/leases (``public.job_queue`` + tenant ``jobs`` tables),
and run periodic loops solely through central indexed tables
(``public.webhook_outbox`` and ``public.tenant_schedules``), so steady-state
workers never scan every tenant schema even at thousands of tenants.

In addition to all ``job_runner`` lanes (``fast``, ``media``, ``bulk``), this
worker runs:
- ``reaper``: expired-lease recovery, queue pruning, stale worker & upload cleanup
- ``webhooks``: LISTEN/NOTIFY + indexed outbox drainer (``public.webhook_outbox``)
- ``maintenance``: due ``review_due`` events (fleet-deduped) and staggered ``retention``
- ``lms``: due ``lms_feed`` syncs and ``lms_deadlines`` checks (``public.tenant_schedules``)
"""
from __future__ import annotations

import os
import select
import signal
import threading
import time
from typing import Optional

os.environ.setdefault("ZIVO_ROLE", "worker")


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        val = int(float(raw))
    except (TypeError, ValueError):
        return int(default)
    return max(minimum, min(maximum, val))


def _background_loops_enabled() -> bool:
    raw = str(os.environ.get("ZIVO_WORKER_BACKGROUND_LOOPS", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def _touch_heartbeat(path: str) -> None:
    if not path:
        return
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("%.3f\n" % time.time())
        os.replace(tmp, path)
    except Exception:
        pass


def _remove_heartbeat(path: str) -> None:
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def drain_webhooks_once(limit: int = 50, **_kwargs) -> int:
    """Deliver due webhook rows across all tenants via ``public.webhook_outbox`` (O(log N))."""
    import central_scheduler
    import webhook_queue

    claimed = central_scheduler.claim_due_webhooks(
        limit=limit,
        lease_sec=float(webhook_queue.RETRY_LEASE_SEC),
    )
    delivered = 0
    for schema, delivery_id in claimed:
        try:
            res = webhook_queue.deliver_one(delivery_id, schema=schema)
            if res is None:
                import history_db
                with history_db._raw_connect("public") as conn:
                    with conn.transaction():
                        central_scheduler.delete_webhook_outbox(conn, delivery_id, schema=schema)
            else:
                delivered += 1
        except Exception as exc:
            print("[worker] webhook drain failed schema=%s id=%s: %r" % (schema, delivery_id, exc), flush=True)
    return delivered


def _webhook_loop(stop_event: threading.Event) -> None:
    """Push-woken webhook drainer using LISTEN zivo_webhook_outbox + indexed fallback."""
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
                batch = _env_int("ZIVO_WEBHOOK_BATCH", 50, 1, 200)
                while not stop_event.is_set():
                    count = drain_webhooks_once(limit=batch)
                    if count < batch:
                        break
            except Exception as exc:
                print("[worker] webhook loop error: %r" % (exc,), flush=True)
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


def _enqueue_worker_event(conn, name: str, payload: dict, dedupe_key: Optional[str] = None) -> int:
    import webhook_queue

    return webhook_queue.enqueue_event(conn, name, payload, dedupe_key=dedupe_key)


def _maintenance_loop(stop_event: threading.Event) -> None:
    """O(log N) due review_due (fleet-deduped) and staggered retention via ``public.tenant_schedules``."""
    import central_scheduler
    import history_db
    import job_runner
    import tenant

    first_delay = min(10, _env_int("ZIVO_EVENT_INTERVAL", 60, 10, 3600))
    if stop_event.wait(timeout=first_delay):
        return
    while not stop_event.is_set():
        event_interval = _env_int("ZIVO_EVENT_INTERVAL", 60, 10, 3600)
        retention_interval = _env_int("ZIVO_RETENTION_INTERVAL", 21600, 300, 86400)
        batch = _env_int("ZIVO_SCHEDULE_BATCH", 25, 1, 200)
        worked = False
        try:
            due_reviews = central_scheduler.claim_due_schedules(
                "review_due", limit=batch, lease_sec=120.0, worker_id=job_runner.BOOT_ID,
            )
            for item in due_reviews:
                if stop_event.is_set():
                    break
                worked = True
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
                        sig = "%d:%d:%d" % (
                            due,
                            int(summary.get("due_reviews") or 0),
                            int(summary.get("new") or 0),
                        )
                        new_sig = sig
                        if sig != prev_sig:
                            payload = {
                                "due_now": due,
                                "due_reviews": int(summary.get("due_reviews") or 0),
                                "new": int(summary.get("new") or 0),
                                "next_due_at": summary.get("next_due_at"),
                                "summary": {
                                    k: summary.get(k)
                                    for k in ("due_now", "due_reviews", "new", "total_items", "mastered")
                                    if k in summary
                                },
                            }
                            with history_db._connect() as conn:
                                _enqueue_worker_event(conn, "review_due", payload)
                except Exception:
                    pass
                finally:
                    tenant.reset(tokens)
                central_scheduler.finish_schedule(
                    schema, "review_due", "", delay_sec=event_interval, last_sig=new_sig,
                )
        except Exception as exc:
            print("[worker] review_due loop error: %r" % (exc,), flush=True)

        try:
            due_ret = central_scheduler.claim_due_schedules(
                "retention", limit=batch, lease_sec=300.0, worker_id=job_runner.BOOT_ID,
            )
            for item in due_ret:
                if stop_event.is_set():
                    break
                worked = True
                schema = item["schema_name"]
                tokens = tenant.activate(schema, None)
                try:
                    history_db.apply_retention()
                except Exception:
                    pass
                finally:
                    tenant.reset(tokens)
                central_scheduler.finish_schedule(schema, "retention", "", delay_sec=retention_interval)
        except Exception as exc:
            print("[worker] retention loop error: %r" % (exc,), flush=True)

        stop_event.wait(timeout=1.0 if worked else min(15.0, float(event_interval)))


def _lms_sync_loop(stop_event: threading.Event) -> None:
    """O(log N) LMS ICS feed sync and deadline events via ``public.tenant_schedules``."""
    import central_scheduler
    import history_db
    import job_runner
    import lms_sync
    import tenant

    initial = min(15, max(2, _env_int("ZIVO_EVENT_INTERVAL", 60, 2, 3600)))
    if stop_event.wait(timeout=initial):
        return
    while not stop_event.is_set():
        default_interval = _env_int("ZIVO_LMS_SYNC_INTERVAL", 10800, 60, 86400)
        deadline_interval = _env_int("ZIVO_LMS_DEADLINE_INTERVAL", 900, 60, 86400)
        batch = _env_int("ZIVO_LMS_SYNC_MAX_FEEDS", 10, 1, 50)
        worked = False
        try:
            due_feeds = central_scheduler.claim_due_schedules(
                "lms_feed", limit=batch, lease_sec=300.0, worker_id=job_runner.BOOT_ID,
            )
            for item in due_feeds:
                if stop_event.is_set():
                    break
                worked = True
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
                                _enqueue_worker_event(conn, "deadline_changed", {
                                    "feed_id": fid,
                                    "added": len(res.get("added") or []),
                                    "moved": len(res.get("moved") or []),
                                    "removed": len(res.get("removed") or []),
                                })
                            updated = conn.execute(
                                "SELECT next_fetch_at FROM lms_feeds WHERE id = %s", (fid,)
                            ).fetchone()
                            next_at = (updated or {}).get("next_fetch_at")
                            try:
                                lms_sync.fire_due_deadlines(
                                    conn,
                                    emit=lambda n, p, k: _enqueue_worker_event(conn, n, p, dedupe_key=k),
                                )
                            except Exception as dexc:
                                print("[worker] lms deadline check failed: %r" % (dexc,), flush=True)
                except Exception as fexc:
                    print("[worker] lms feed %s schema=%s sync failed: %r" % (fid, schema, fexc), flush=True)
                finally:
                    tenant.reset(tokens)
                if drop:
                    central_scheduler.drop_schedule(schema, "lms_feed", target_id)
                else:
                    central_scheduler.finish_schedule(
                        schema, "lms_feed", target_id,
                        delay_sec=default_interval, next_run_at=next_at,
                    )
        except Exception as exc:
            print("[worker] lms feed loop error: %r" % (exc,), flush=True)

        try:
            due_dl = central_scheduler.claim_due_schedules(
                "lms_deadlines", limit=batch, lease_sec=180.0, worker_id=job_runner.BOOT_ID,
            )
            for item in due_dl:
                if stop_event.is_set():
                    break
                worked = True
                schema = item["schema_name"]
                tokens = tenant.activate(schema, None)
                try:
                    with history_db._connect() as conn:
                        lms_sync.fire_due_deadlines(
                            conn,
                            emit=lambda n, p, k: _enqueue_worker_event(conn, n, p, dedupe_key=k),
                        )
                except Exception as dexc:
                    print("[worker] lms deadline check failed schema=%s: %r" % (schema, dexc), flush=True)
                finally:
                    tenant.reset(tokens)
                central_scheduler.finish_schedule(schema, "lms_deadlines", "", delay_sec=deadline_interval)
        except Exception as exc:
            print("[worker] lms deadline loop error: %r" % (exc,), flush=True)

        stop_event.wait(timeout=1.0 if worked else 30.0)


def _reaper_loop(stop_event: threading.Event) -> None:
    """Reap expired worker leases and periodically prune old queue rows / stale uploads."""
    import audio_ingest
    import job_runner

    next_prune = time.monotonic() + _env_int("ZIVO_JOB_PRUNE_INTERVAL", 3600, 60, 86400)
    while not stop_event.is_set():
        interval = _env_int("ZIVO_JOB_REAP_INTERVAL", 30, 5, 300)
        if stop_event.wait(timeout=interval):
            return
        try:
            res = job_runner.reap_expired_leases()
            if res.get("requeued") or res.get("failed"):
                print("[worker] reaped expired leases requeued=%d failed=%d" % (
                    int(res.get("requeued") or 0), int(res.get("failed") or 0)), flush=True)
            job_runner.prune_stale_workers(max_age_sec=120)
        except Exception as exc:
            print("[worker] lease reaper error: %r" % (exc,), flush=True)
        if time.monotonic() >= next_prune:
            next_prune = time.monotonic() + _env_int("ZIVO_JOB_PRUNE_INTERVAL", 3600, 60, 86400)
            try:
                pruned_q = job_runner.prune_completed_queue(
                    days=_env_int("ZIVO_JOB_QUEUE_RETENTION_DAYS", 14, 1, 365)
                )
                pruned_u = audio_ingest.prune_stale_uploads()
                if pruned_q or pruned_u:
                    print("[worker] pruned queue_rows=%d stale_uploads=%d" % (pruned_q, pruned_u), flush=True)
            except Exception as exc:
                print("[worker] prune error: %r" % (exc,), flush=True)


def main() -> int:
    import central_scheduler
    import history_db
    import job_runner
    import mcq_jobs
    import mcq_studio
    import studio_jobs
    import tutor_harness

    try:
        history_db.init_db()
    except Exception as exc:
        print("[worker] database init failed: %r" % (exc,), flush=True)
    try:
        central_scheduler.ensure_tables()
        if str(os.environ.get("ZIVO_WORKER_BACKFILL", "1")).strip().lower() not in ("0", "false", "no", "off"):
            central_scheduler.backfill_all()
    except Exception as exc:
        print("[worker] central scheduler init failed: %r" % (exc,), flush=True)
    tutor_harness.set_mcq_studio_system_prompt(mcq_studio.MCQ_STUDIO_SYSTEM)
    try:
        studio_jobs.ensure_handlers()
    except Exception as exc:
        print("[worker] studio handler registration failed: %r" % (exc,), flush=True)
    mcq_jobs.ensure_handlers()
    job_runner.wake()

    stop_event = threading.Event()
    bg_threads = []
    if _background_loops_enabled():
        for name, target in (
            ("zivo-worker-reaper", _reaper_loop),
            ("zivo-worker-webhooks", _webhook_loop),
            ("zivo-worker-maintenance", _maintenance_loop),
            ("zivo-worker-lms", _lms_sync_loop),
        ):
            t = threading.Thread(target=target, args=(stop_event,), daemon=True, name=name)
            t.start()
            bg_threads.append(t)

    topo = job_runner.worker_topology()
    lanes_label = ",".join(topo["lanes"]) if topo["mode"] == "lanes" else "all"
    worker_id = job_runner.BOOT_ID
    heartbeat_path = str(os.environ.get("ZIVO_WORKER_HEARTBEAT_FILE") or "").strip()
    _touch_heartbeat(heartbeat_path)
    job_runner.upsert_worker_heartbeat(worker_id, lanes=lanes_label, concurrency=topo["concurrency"])
    print(
        "[worker] Zivo job worker ready (pid=%d, mode=%s, lanes=%s, concurrency=%d, per_tenant=%d, handlers=%s, loops=%d)" % (
            os.getpid(),
            topo["mode"],
            lanes_label,
            topo["concurrency"],
            job_runner._max_per_tenant(),
            ",".join(sorted(job_runner._registered_kinds())),
            len(bg_threads),
        ),
        flush=True,
    )

    def _stop(*_args):
        stop_event.set()

    try:
        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
    except Exception:
        pass
    next_db_hb = time.monotonic() + 10.0
    while not stop_event.is_set():
        _touch_heartbeat(heartbeat_path)
        if time.monotonic() >= next_db_hb:
            next_db_hb = time.monotonic() + 10.0
            job_runner.upsert_worker_heartbeat(worker_id, lanes=lanes_label, concurrency=topo["concurrency"])
        stop_event.wait(timeout=0.5)
    stop_event.set()
    for t in bg_threads:
        try:
            t.join(timeout=3.0)
        except Exception:
            pass
    try:
        job_runner.graceful_shutdown()
        job_runner.reset_for_tests(clear_handlers=False)
    except Exception:
        pass
    job_runner.remove_worker_heartbeat(worker_id)
    _remove_heartbeat(heartbeat_path)
    print("[worker] stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
