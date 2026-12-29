"""ETA IO workflow: sync one due LMS calendar feed and update its schedule."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

logger = logging.getLogger(__name__)

NODE_LMS_FEED_SYNC = "zivo.lms.feed_sync"


def handle_lms_feed_sync_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import central_scheduler
    import history_db
    import lms_sync
    import tenant
    import webhook_queue
    from eta.context import get_current_schema

    data = payload if isinstance(payload, dict) else {}
    schema = str(data.get("schema_name") or get_current_schema() or tenant.current_schema() or "public")
    target_id = str(data.get("target_id") or "")
    try:
        default_interval = max(60, min(int(data.get("default_interval") or 10800), 86400))
    except (TypeError, ValueError):
        default_interval = 10800
    try:
        feed_id = int(target_id)
    except (TypeError, ValueError):
        central_scheduler.drop_schedule(schema, "lms_feed", target_id)
        return {"ok": False, "dropped": True, "target_id": target_id}

    tokens = tenant.activate(schema, None) if tenant.valid_schema(schema) else None
    drop = False
    next_at = None
    result: Dict[str, Any] = {"ok": True, "feed_id": feed_id}
    try:
        with history_db._connect() as conn:
            row = conn.execute(
                "SELECT id, enabled, source FROM lms_feeds WHERE id = %s",
                (feed_id,),
            ).fetchone()
            if not row or not row.get("enabled") or row.get("source") != "ics":
                drop = True
            else:
                res = lms_sync.sync_feed(conn, feed_id)
                if res and (res.get("added") or res.get("moved") or res.get("removed")):
                    webhook_queue.enqueue_event(conn, "deadline_changed", {
                        "feed_id": feed_id,
                        "added": len(res.get("added") or []),
                        "moved": len(res.get("moved") or []),
                        "removed": len(res.get("removed") or []),
                    })
                updated = conn.execute(
                    "SELECT next_fetch_at FROM lms_feeds WHERE id = %s",
                    (feed_id,),
                ).fetchone()
                next_at = (updated or {}).get("next_fetch_at")
                lms_sync.fire_due_deadlines(
                    conn,
                    emit=lambda n, p, k: webhook_queue.enqueue_event(conn, n, p, dedupe_key=k),
                )
                if isinstance(res, dict):
                    result.update({
                        "feed_id": feed_id,
                        "ok": bool(res.get("ok", True)),
                        "added": len(res.get("added") or []),
                        "moved": len(res.get("moved") or []),
                        "removed": len(res.get("removed") or []),
                        "not_modified": bool(res.get("not_modified")),
                    })
                    if res.get("error"):
                        result["error"] = str(res.get("error"))[:300]
    except Exception as exc:
        logger.warning("[eta-io] lms feed %s schema=%s failed: %r", feed_id, schema, exc)
        result = {"ok": False, "feed_id": feed_id, "error": str(exc)[:300]}
    finally:
        if tokens is not None:
            tenant.reset(tokens)
    if drop:
        central_scheduler.drop_schedule(schema, "lms_feed", target_id)
        result = {"ok": False, "feed_id": feed_id, "dropped": True}
    else:
        central_scheduler.finish_schedule(
            schema, "lms_feed", target_id,
            delay_sec=default_interval,
            next_run_at=next_at,
        )
    return result


def submit_lms_feed_sync_job(
    *,
    feed_id: int,
    target_id: str,
    schema_name: str,
    default_interval: int = 10800,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.LOW,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    return submit_job(
        name=NODE_LMS_FEED_SYNC,
        payload={
            "feed_id": int(feed_id),
            "target_id": str(target_id),
            "schema_name": schema_name,
            "default_interval": int(default_interval),
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=2,
        dedupe_key=f"lms_feed:{schema_name}:{int(feed_id)}",
    )
