#!/usr/bin/env python3
"""Catalog operations: heartbeats, durable task queue, ETA handlers and stats rollup.

The global ``catalog`` schema is written here by background workers. Every call is
idempotent and safe with multiple scheduler/worker replicas.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import history_db

NODE_REPORT_TRIAGE = "zivo.catalog.report_triage"
SCHEDULE_PIPELINE = "catalog.ops_tick"
CRITICAL_REASONS = frozenset(("wrong_answer", "multiple_correct", "explanation_wrong", "duplicate", "inappropriate"))


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _public_conn(conn: Any = None):
    if conn is not None:
        return conn
    return history_db._raw_connect("public")


def _one(conn: Any, sql: str, params: Tuple[Any, ...] = ()) -> Optional[Dict[str, Any]]:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def set_heartbeat(pipeline: str, detail: Optional[Dict[str, Any]] = None, *, conn: Any = None) -> None:
    name = str(pipeline or "").strip()
    if not name:
        raise ValueError("pipeline name is required")
    sql = (
        "INSERT INTO catalog.pipeline_heartbeats (pipeline, last_ok_at, detail, updated_at) "
        "VALUES (%s, now(), %s, now()) "
        "ON CONFLICT (pipeline) DO UPDATE SET last_ok_at = now(), detail = EXCLUDED.detail, updated_at = now()"
    )
    params = (name, _jsonb(detail or {}))
    if conn is not None:
        conn.execute(sql, params)
        return
    with history_db._raw_connect("public") as active:
        with active.transaction():
            active.execute(sql, params)


def enqueue_task(*, kind: str, target: Optional[Dict[str, Any]] = None, priority: int = 50,
                 dedupe_key: Optional[str] = None, conn: Any = None) -> Dict[str, Any]:
    """Insert a durable catalog task; returns the active row (idempotent by dedupe_key)."""
    clean_kind = str(kind or "").strip()
    if not clean_kind:
        raise ValueError("task kind is required")
    key = str(dedupe_key).strip() if dedupe_key else None
    params = (clean_kind, _jsonb(target or {}), int(priority), key)
    insert_sql = (
        "INSERT INTO catalog.agent_tasks (kind, target, priority, dedupe_key) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'submitted', 'running') "
        "DO NOTHING RETURNING *"
    )
    lookup_sql = (
        "SELECT * FROM catalog.agent_tasks WHERE dedupe_key = %s "
        "AND status IN ('queued', 'submitted', 'running') ORDER BY id DESC LIMIT 1"
    )

    def _do(active: Any) -> Dict[str, Any]:
        row = active.execute(insert_sql, params).fetchone()
        if row is None and key:
            row = active.execute(lookup_sql, (key,)).fetchone()
        if row is None:
            raise RuntimeError("could not enqueue catalog task")
        return dict(row)

    if conn is not None:
        return _do(conn)
    with history_db._raw_connect("public") as active:
        with active.transaction():
            return _do(active)


def aggregate_item_events(conn: Any, *, limit: int = 5000) -> int:
    """Roll unaggregated answer events into catalog.item_stats exactly once."""
    rows = conn.execute(
        "SELECT id, item_id, correct FROM catalog.item_events "
        "WHERE aggregated_at IS NULL ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED",
        (int(limit),),
    ).fetchall()
    if not rows:
        return 0
    counts: Dict[int, List[int]] = {}
    ids: List[int] = []
    for row in rows:
        item_id = int(row["item_id"])
        bucket = counts.setdefault(item_id, [0, 0])
        bucket[0] += 1
        if row["correct"]:
            bucket[1] += 1
        ids.append(int(row["id"]))
    for item_id, (attempts, correct) in counts.items():
        conn.execute(
            "INSERT INTO catalog.item_stats (item_id, attempts, correct, updated_at) "
            "VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (item_id) DO UPDATE SET attempts = catalog.item_stats.attempts + EXCLUDED.attempts, "
            "correct = catalog.item_stats.correct + EXCLUDED.correct, updated_at = now()",
            (item_id, attempts, correct),
        )
    conn.execute(
        "UPDATE catalog.item_events SET aggregated_at = now() WHERE id = ANY(%s)",
        (ids,),
    )
    return len(ids)


def ops_tick() -> Dict[str, Any]:
    """Scheduler tick: roll stats, claim due tasks and submit ETA jobs, write heartbeat."""
    import eta
    from eta.models import JobPriority, JobWorkload

    summary = {"events": 0, "submitted": 0, "tasks_failed": 0, "queued": 0}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('catalog.item_stats'))")
            summary["events"] = aggregate_item_events(conn)
            due = conn.execute(
                "SELECT id, kind FROM catalog.agent_tasks "
                "WHERE kind = 'report_triage' AND status = 'queued' AND available_at <= now() "
                "ORDER BY priority DESC, id LIMIT 20 FOR UPDATE SKIP LOCKED"
            ).fetchall()
            claimed = []
            for row in due:
                upd = conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'submitted', updated_at = now() "
                    "WHERE id = %s AND status = 'queued' RETURNING id, kind, target",
                    (int(row["id"]),),
                ).fetchone()
                if upd:
                    claimed.append(dict(upd))
            summary["queued"] = int(
                conn.execute("SELECT count(*) AS c FROM catalog.agent_tasks WHERE status = 'queued'").fetchone()["c"] or 0
            )
    for task in claimed:
        task_id = int(task["id"])
        target = task.get("target") if isinstance(task.get("target"), dict) else {}
        payload = {"task_id": task_id, "report_id": target.get("report_id"), "item_id": target.get("item_id")}
        try:
            eta.submit_job(
                name=NODE_REPORT_TRIAGE,
                payload=payload,
                schema_name="public",
                workload=JobWorkload.io,
                priority=JobPriority.HIGH,
                max_attempts=2,
                dedupe_key=f"catalog_task:{task_id}",
            )
            summary["submitted"] += 1
        except Exception as exc:
            summary["tasks_failed"] += 1
            try:
                with history_db._raw_connect("public") as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, updated_at = now() "
                            "WHERE id = %s AND status = 'submitted'",
                            (str(exc)[:400], task_id),
                        )
            except Exception:
                pass
    try:
        set_heartbeat(SCHEDULE_PIPELINE, summary)
    except Exception:
        pass
    return summary


def handle_report_triage(payload: Dict[str, Any]) -> Dict[str, Any]:
    """ETA IO handler: deterministic triage outcome for a submitted report task."""
    task_id = int(payload.get("task_id") or 0)
    if task_id <= 0:
        raise ValueError("task_id is required")
    result: Dict[str, Any] = {"ok": True, "task_id": task_id}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            task = conn.execute(
                "SELECT * FROM catalog.agent_tasks WHERE id = %s FOR UPDATE", (task_id,)
            ).fetchone()
            if not task:
                raise ValueError("catalog task not found")
            conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'running', attempts = attempts + 1, updated_at = now() "
                "WHERE id = %s",
                (task_id,),
            )
            target = task.get("target") if isinstance(task.get("target"), dict) else {}
            report_id = int(target.get("report_id") or 0)
            report = conn.execute("SELECT * FROM catalog.item_reports WHERE id = %s FOR UPDATE", (report_id,)).fetchone()
            if not report:
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', last_error = 'report not found', "
                    "result = %s, updated_at = now() WHERE id = %s",
                    (_jsonb({"ok": False, "error": "report_not_found"}), task_id),
                )
                result.update({"status": "done", "report_status": "missing"})
            else:
                item_id = int(report["item_id"])
                reason = str(report.get("reason_code") or "").strip().lower()
                critical = reason in CRITICAL_REASONS
                if critical:
                    conn.execute(
                        "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                        "WHERE id = %s AND status = 'approved'",
                        (item_id,),
                    )
                    report_status = "confirmed"
                    resolution = "auto_quarantined"
                else:
                    conn.execute(
                        "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                        "WHERE id = %s AND status = 'approved' AND %s IN ('unclear', 'other')",
                        (item_id, reason),
                    )
                    report_status = "reviewed"
                    resolution = "recorded_for_audit"
                conn.execute(
                    "UPDATE catalog.item_reports SET status = %s, resolution = %s, updated_at = now(), "
                    "resolved_at = now() WHERE id = %s",
                    (report_status, resolution, report_id),
                )
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', result = %s, last_error = '', updated_at = now() "
                    "WHERE id = %s",
                    (_jsonb({"ok": True, "report_id": report_id, "report_status": report_status, "resolution": resolution}), task_id),
                )
                result.update({"status": "done", "report_id": report_id, "report_status": report_status,
                               "resolution": resolution, "item_id": item_id})
    try:
        set_heartbeat("catalog.report_triage", result)
    except Exception:
        pass
    return result


def catalog_health() -> Dict[str, Any]:
    """Small health view over catalog heartbeats, backlog, pool and reports."""
    out: Dict[str, Any] = {"ok": True}
    try:
        with history_db._raw_connect("public") as conn:
            hb = conn.execute(
                "SELECT pipeline, last_ok_at, detail FROM catalog.pipeline_heartbeats ORDER BY pipeline"
            ).fetchall()
            pipelines = {}
            fresh = True
            for row in hb:
                last = row.get("last_ok_at")
                age = None
                if last is not None:
                    age = max(0.0, time.time() - last.timestamp())
                if row["pipeline"] == SCHEDULE_PIPELINE and (age is None or age > 900):
                    fresh = False
                pipelines[row["pipeline"]] = {"last_ok_at": last.isoformat() if last else None,
                                              "age_sec": round(age, 1) if age is not None else None,
                                              "detail": row.get("detail") or {}}
            if not hb:
                fresh = False
            pool = conn.execute(
                "SELECT count(*) FILTER (WHERE status = 'approved') AS approved, "
                "count(*) FILTER (WHERE status = 'quarantined') AS quarantined, "
                "count(*) AS total FROM catalog.items"
            ).fetchone()
            tasks = conn.execute(
                "SELECT status, count(*) AS c FROM catalog.agent_tasks GROUP BY status"
            ).fetchall()
            reports = conn.execute(
                "SELECT status, count(*) AS c FROM catalog.item_reports GROUP BY status"
            ).fetchall()
            out["fresh"] = fresh
            out["status"] = "ok" if fresh else "degraded"
            out["pipelines"] = pipelines
            out["pool"] = {k: int(pool[k] or 0) for k in ("approved", "quarantined", "total")}
            out["tasks"] = {r["status"]: int(r["c"] or 0) for r in tasks}
            out["reports"] = {r["status"]: int(r["c"] or 0) for r in reports}
    except Exception as exc:
        out["ok"] = False
        out["status"] = "error"
        out["error"] = str(exc)[:200]
    return out
