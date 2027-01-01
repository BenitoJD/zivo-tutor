#!/usr/bin/env python3
"""Entrypoint for Zivo's dedicated ETA Scheduler worker pod."""
from __future__ import annotations

import logging
import os

os.environ.setdefault("ZIVO_ROLE", "scheduler")

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


def main() -> int:
    import central_scheduler
    import history_db
    import eta.schedules  # noqa: F401  (register @eta_scheduler definitions)
    from eta.schedules.maintenance import eta_webhook_enqueue_loop
    from eta.scheduler_runtime import run_eta_scheduler
    from eta.schema import ensure_tables

    history_db.init_db()
    ensure_tables()
    central_scheduler.ensure_tables()
    try:
        import upload_service

        upload_service.cleanup_temp_objects()
        upload_service.cleanup_local_upload_temp_files()
    except Exception:
        pass
    if str(os.environ.get("ZIVO_WORKER_BACKFILL", "1")).strip().lower() not in ("0", "false", "no", "off"):
        central_scheduler.backfill_all()
    # Push-woken fan-out: enqueue zivo.webhook.deliver onto eta-io (no HTTP inside scheduler).
    return run_eta_scheduler(
        enable_metrics_server=True,
        extra_threads=(("eta-webhook-listener", eta_webhook_enqueue_loop),),
    )


if __name__ == "__main__":
    raise SystemExit(main())
