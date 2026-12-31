#!/usr/bin/env python3
"""Owner-only read model for the MCQ generation admin console.

The console answers three questions without touching production state:

* What is the catalog generation doing right now (queue, active tasks, ETA jobs)?
* How far along is every active topic, and what is left to cook?
* If generation is paused, slow or failing, why?

Every query is read-only and lives in the shared ``catalog`` schema plus the
global ``public.eta_*`` tables. Missing optional tables degrade one section
with a warning instead of failing the whole snapshot.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import catalog_content
import catalog_news
import catalog_ops
import catalog_supply
import catalog_verify
import flags
import history_db
import item_content

TASK_KINDS = ("refill", "news_refresh", "report_triage", "item_verify", "topic_content", "item_passage")
ACTIVE_TASK_STATUSES = ("queued", "submitted", "running")
MCQ_ETA_NAMES = (
    catalog_supply.NODE_REFILL,
    catalog_news.NODE_NEWS_REFRESH,
    catalog_ops.NODE_REPORT_TRIAGE,
    "zivo.catalog.verify",
    "zivo.catalog.topic_content",
    item_content.NODE_PASSAGE,
    "zivo.dag.mcq.batch_io",
    "zivo.dag.mcq.finalize_io",
    "zivo.mcq.analyze_cpu",
)
CATALOG_SCHEDULE_KEY = "zivo.catalog.ops"
SCHEDULER_STALE_SEC = 900
PIPELINE_STALE_SEC = 7200


# ── Helpers ──────────────────────────────────────────────────────────────────

def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _json_obj(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _round(value: Any, places: int = 1) -> float:
    return round(_num(value), places)


def _config() -> Dict[str, Any]:
    return {
        "prep_enabled": bool(flags.flag("ZIVO_PREP", True)),
        "supply_enabled": bool(catalog_supply.supply_enabled()),
        "news_enabled": bool(catalog_news.enabled()),
        "web_research_enabled": bool(catalog_supply.web_research_enabled()),
        "target_pool": catalog_supply.target_pool_size(),
        "coverage_enabled": catalog_supply.coverage_enabled(),
        "coverage_angles": catalog_supply.coverage_angles(),
        "batch": catalog_supply.refill_batch(),
        "per_tick": catalog_supply.refill_per_tick(),
        "daily_cap": catalog_supply.refill_daily_cap(),
        "max_active": catalog_supply.max_active_tasks(),
        "cooldown_sec": catalog_supply.cooldown_seconds(),
        "retry_base_sec": catalog_supply.retry_base_seconds(),
        "breaker_fails": catalog_supply.breaker_failure_threshold(),
        "breaker_window_sec": catalog_supply.breaker_window_seconds(),
        "stale_running_sec": catalog_supply.stale_running_seconds(),
        "news_max_docs": catalog_news.max_docs(),
        "news_max_age_days": catalog_news.max_age_days(),
        "news_retry_cooldown_sec": catalog_news.retry_cooldown_seconds(),
        "verify_enabled": bool(catalog_verify.verify_enabled()),
        "verify_audit_enabled": bool(catalog_verify.audit_enabled()),
        "verify_min_score": catalog_verify.verify_min_score(),
        "verify_batch": catalog_verify.verify_batch_size(),
        "verify_per_tick": catalog_verify.verify_per_tick(),
        "verify_max_active": catalog_verify.verify_max_active(),
        "verify_breaker_fails": catalog_verify.verify_breaker_fails(),
        "verify_breaker_window_sec": catalog_verify.verify_breaker_window_seconds(),
        "content_enabled": bool(catalog_content.content_enabled()),
        "content_per_tick": catalog_content.content_per_tick(),
        "content_max_active": catalog_content.content_max_active(),
        "passages_enabled": bool(item_content.passage_enabled()),
        "passages_per_tick": item_content.passage_per_tick(),
        "passages_max_active": item_content.passage_max_active(),
        "eta_tick_minutes": 2,
    }


def _task_topic_id(target: Any) -> Optional[int]:
    tgt = _json_obj(target)
    scope = _json_obj(tgt.get("scope"))
    for raw in (tgt.get("topic_id"), scope.get("topic_id")):
        if raw is None or raw == "" or isinstance(raw, bool):
            continue
        try:
            value = int(raw)
            if value > 0:
                return value
        except (TypeError, ValueError):
            continue
    return None


def _task_topic_label(target: Any, topics_by_id: Dict[int, Dict[str, Any]]) -> Tuple[Optional[int], str, str]:
    tid = _task_topic_id(target)
    if tid is None:
        return None, "", ""
    topic = topics_by_id.get(tid) or {}
    scope = _json_obj(_json_obj(target).get("scope"))
    title = str(topic.get("title") or scope.get("title") or _json_obj(target).get("title") or "")
    slug = str(topic.get("slug") or scope.get("slug") or _json_obj(target).get("slug") or "")
    return tid, title, slug


def _compact_task(row: Dict[str, Any], topics_by_id: Optional[Dict[int, Dict[str, Any]]] = None) -> Dict[str, Any]:
    topics = topics_by_id or {}
    target = _json_obj(row.get("target"))
    result = _json_obj(row.get("result"))
    topic_id, topic_title, topic_slug = _task_topic_label(target, topics)
    if not topic_slug:
        topic_slug = str(result.get("topic_slug") or "")
    if not topic_title:
        topic_title = topic_slug.replace("-", " ").title() if topic_slug else ""
    eta = None
    if row.get("eta_id") is not None:
        eta = {
            "id": str(row.get("eta_id")),
            "name": str(row.get("eta_name") or ""),
            "status": str(row.get("eta_status") or ""),
            "attempts": _int(row.get("eta_attempts")),
            "error": str(row.get("eta_error") or "")[:400],
            "progress": _int(row.get("eta_progress")),
            "stage": str(row.get("eta_stage") or "")[:120],
            "started_at": _iso(row.get("eta_started_at")),
            "updated_at": _iso(row.get("eta_updated_at")),
        }
    saved = result.get("saved")
    return {
        "id": _int(row.get("id")),
        "kind": str(row.get("kind") or ""),
        "status": str(row.get("status") or ""),
        "priority": _int(row.get("priority")),
        "attempts": _int(row.get("attempts")),
        "max_attempts": _int(row.get("max_attempts"), 3),
        "dedupe_key": str(row.get("dedupe_key") or ""),
        "topic_id": topic_id,
        "topic_title": topic_title,
        "topic_slug": topic_slug,
        "error_code": str(result.get("error_code") or ""),
        "reason": str(result.get("reason") or ""),
        "saved": _int(saved) if saved is not None and not isinstance(saved, bool) else 0,
        "last_error": str(row.get("last_error") or "")[:600],
        "result": result,
        "target": target,
        "eta_job": eta,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "available_at": _iso(row.get("available_at")),
        "age_sec": _round(row.get("age_sec")) if row.get("age_sec") is not None else None,
        "idle_sec": _round(row.get("idle_sec")) if row.get("idle_sec") is not None else None,
    }


def _latest_task_summary(task: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not task:
        return None
    return {
        "id": task.get("id"),
        "status": task.get("status"),
        "attempts": task.get("attempts"),
        "max_attempts": task.get("max_attempts"),
        "saved": task.get("saved"),
        "reason": task.get("reason"),
        "error_code": task.get("error_code"),
        "last_error": (task.get("last_error") or "")[:240],
        "updated_at": task.get("updated_at"),
        "age_sec": task.get("age_sec"),
        "idle_sec": task.get("idle_sec"),
    }


# ── Section queries ──────────────────────────────────────────────────────────

def _load_pipelines(conn: Any) -> Dict[str, Dict[str, Any]]:
    rows = conn.execute(
        "SELECT pipeline, last_ok_at, EXTRACT(EPOCH FROM (now() - last_ok_at)) AS age_sec, "
        "detail, updated_at FROM catalog.pipeline_heartbeats ORDER BY pipeline"
    ).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("pipeline") or "")
        age = _round(row.get("age_sec"))
        if name == catalog_ops.SCHEDULE_PIPELINE:
            threshold = SCHEDULER_STALE_SEC
            stale = age > threshold
        elif name == catalog_ops.NODE_REPORT_TRIAGE:
            threshold = 0
            stale = False
        else:
            threshold = PIPELINE_STALE_SEC
            stale = age > threshold
        out[name] = {
            "pipeline": name,
            "last_ok_at": _iso(row.get("last_ok_at")),
            "updated_at": _iso(row.get("updated_at")),
            "age_sec": age,
            "threshold_sec": threshold,
            "stale": stale,
            "detail": _json_obj(row.get("detail")),
        }
    return out


def _load_schedule(conn: Any) -> Optional[Dict[str, Any]]:
    try:
        row = conn.execute(
            "SELECT schedule_key, enabled, is_orphaned, next_run_at, last_run_at, last_error, "
            "EXTRACT(EPOCH FROM (now() - next_run_at)) AS overdue_sec "
            "FROM public.eta_schedules WHERE schedule_key = %s",
            (CATALOG_SCHEDULE_KEY,),
        ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    overdue = _round(row.get("overdue_sec"))
    return {
        "schedule_key": str(row.get("schedule_key") or ""),
        "enabled": bool(row.get("enabled")),
        "is_orphaned": bool(row.get("is_orphaned")),
        "next_run_at": _iso(row.get("next_run_at")),
        "last_run_at": _iso(row.get("last_run_at")),
        "last_error": str(row.get("last_error") or "")[:300],
        "overdue_sec": overdue,
        "overdue": overdue > 180,
    }


def _load_task_stats(conn: Any) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT kind, status, count(*)::int AS c, max(updated_at) AS last_at, "
        "min(created_at) FILTER (WHERE status = 'queued') AS oldest_queued_at, "
        "count(*) FILTER (WHERE status IN ('submitted', 'running') "
        "  AND updated_at < now() - interval '10 minutes')::int AS stalled "
        "FROM catalog.agent_tasks GROUP BY kind, status"
    ).fetchall()
    by_kind: Dict[str, Dict[str, int]] = {}
    by_status: Dict[str, int] = {}
    stalled = 0
    last_at: Dict[str, Any] = {}
    oldest_queued: Dict[str, Any] = {}
    for row in rows:
        kind = str(row.get("kind") or "")
        status = str(row.get("status") or "")
        count = _int(row.get("c"))
        by_kind.setdefault(kind, {})[status] = count
        by_status[status] = by_status.get(status, 0) + count
        stalled += _int(row.get("stalled"))
        if row.get("last_at") is not None:
            prior = last_at.get(kind)
            cur = row.get("last_at")
            if prior is None or cur > prior:
                last_at[kind] = cur
        if row.get("oldest_queued_at") is not None:
            prior_q = oldest_queued.get(kind)
            cur_q = row.get("oldest_queued_at")
            if prior_q is None or cur_q < prior_q:
                oldest_queued[kind] = cur_q
    queued_due = conn.execute(
        "SELECT count(*)::int AS c FROM catalog.agent_tasks "
        "WHERE status = 'queued' AND kind = ANY(%s::text[]) AND available_at <= now()",
        (list(TASK_KINDS),),
    ).fetchone()
    refill_today = conn.execute(
        "SELECT count(*)::int AS c FROM catalog.agent_tasks "
        "WHERE kind = %s AND created_at >= date_trunc('day', now())",
        (catalog_supply.REFILL_KIND,),
    ).fetchone()
    return {
        "by_kind": by_kind,
        "by_status": by_status,
        "stalled": stalled,
        "queued_due": _int((queued_due or {}).get("c")),
        "refill_created_today": _int((refill_today or {}).get("c")),
        "last_at": {k: _iso(v) for k, v in last_at.items()},
        "oldest_queued_at": {k: _iso(v) for k, v in oldest_queued.items()},
    }


def _load_topic_lookup(conn: Any) -> Dict[int, Dict[str, str]]:
    rows = conn.execute("SELECT id, title, slug FROM catalog.topics").fetchall()
    return {
        _int(r.get("id")): {"title": str(r.get("title") or ""), "slug": str(r.get("slug") or "")}
        for r in rows if _int(r.get("id")) > 0
    }


def _fetch_tasks(conn: Any, *, active_only: bool, limit: int,
                 topics_by_id: Optional[Dict[int, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    where = "t.status IN ('queued', 'submitted', 'running')" if active_only else "TRUE"
    order = (
        "CASE t.status WHEN 'running' THEN 0 WHEN 'submitted' THEN 1 ELSE 2 END, "
        "t.priority DESC, t.id ASC" if active_only else "t.updated_at DESC, t.id DESC"
    )
    try:
        rows = conn.execute(
            "SELECT t.id, t.kind, t.target, t.priority, t.status, t.attempts, t.max_attempts, "
            "t.last_error, t.result, t.dedupe_key, t.available_at, t.created_at, t.updated_at, "
            "EXTRACT(EPOCH FROM (now() - t.created_at)) AS age_sec, "
            "EXTRACT(EPOCH FROM (now() - t.updated_at)) AS idle_sec, "
            "e.id AS eta_id, e.name AS eta_name, e.status AS eta_status, e.attempts AS eta_attempts, "
            "e.error AS eta_error, e.progress AS eta_progress, e.stage AS eta_stage, "
            "e.started_at AS eta_started_at, e.updated_at AS eta_updated_at "
            "FROM catalog.agent_tasks t "
            "LEFT JOIN LATERAL ("
            "  SELECT id, name, status, attempts, error, progress, stage, started_at, updated_at "
            "  FROM public.eta_jobs WHERE dedupe_key = 'catalog_task:' || t.id::text "
            "  ORDER BY created_at DESC LIMIT 1"
            ") e ON TRUE "
            "WHERE " + where + " ORDER BY " + order + " LIMIT %s",
            (int(limit),),
        ).fetchall()
    except Exception:
        rows = conn.execute(
            "SELECT t.id, t.kind, t.target, t.priority, t.status, t.attempts, t.max_attempts, "
            "t.last_error, t.result, t.dedupe_key, t.available_at, t.created_at, t.updated_at, "
            "EXTRACT(EPOCH FROM (now() - t.created_at)) AS age_sec, "
            "EXTRACT(EPOCH FROM (now() - t.updated_at)) AS idle_sec "
            "FROM catalog.agent_tasks t WHERE " + where + " ORDER BY " + order + " LIMIT %s",
            (int(limit),),
        ).fetchall()
    return [_compact_task(dict(r), topics_by_id) for r in rows]


def _load_items(conn: Any) -> Dict[str, Any]:
    pool = conn.execute(
        "SELECT count(*) FILTER (WHERE status = 'approved')::int AS approved, "
        "count(*) FILTER (WHERE status = 'approved' AND format = 'single_best')::int AS approved_single_best, "
        "count(*) FILTER (WHERE status = 'approved' AND format <> 'single_best')::int AS approved_other, "
        "count(*) FILTER (WHERE status = 'quarantined')::int AS quarantined, "
        "count(*) FILTER (WHERE status = 'retired')::int AS retired, "
        "count(*) FILTER (WHERE status = 'draft')::int AS draft, "
        "count(*)::int AS total FROM catalog.items"
    ).fetchone()
    windows = conn.execute(
        "SELECT "
        "count(*) FILTER (WHERE created_at >= date_trunc('day', now()))::int AS created_today, "
        "count(*) FILTER (WHERE status = 'approved' AND created_at >= date_trunc('day', now()))::int AS approved_today, "
        "count(*) FILTER (WHERE created_at >= now() - interval '1 hour')::int AS created_1h, "
        "count(*) FILTER (WHERE created_at >= now() - interval '24 hours')::int AS created_24h, "
        "count(*) FILTER (WHERE status = 'approved' AND created_at >= now() - interval '24 hours')::int AS approved_24h, "
        "count(*) FILTER (WHERE created_at >= now() - interval '7 days')::int AS created_7d, "
        "max(created_at) FILTER (WHERE status = 'approved') AS last_item_at "
        "FROM catalog.items"
    ).fetchone()
    out = {k: _int((pool or {}).get(k)) for k in (
        "approved", "approved_single_best", "approved_other", "quarantined", "retired", "draft", "total"
    )}
    for k in ("created_today", "approved_today", "created_1h", "created_24h", "approved_24h", "created_7d"):
        out[k] = _int((windows or {}).get(k))
    out["last_item_at"] = _iso((windows or {}).get("last_item_at"))
    return out


def _load_throughput(conn: Any) -> Dict[str, Any]:
    row = conn.execute(
        "SELECT "
        "count(*) FILTER (WHERE status = 'done' AND updated_at >= now() - interval '1 hour')::int AS done_1h, "
        "count(*) FILTER (WHERE status = 'failed' AND updated_at >= now() - interval '1 hour')::int AS failed_1h, "
        "count(*) FILTER (WHERE status = 'done' AND updated_at >= now() - interval '24 hours')::int AS done_24h, "
        "count(*) FILTER (WHERE status = 'failed' AND updated_at >= now() - interval '24 hours')::int AS failed_24h, "
        "count(*) FILTER (WHERE status = 'done' AND updated_at >= date_trunc('day', now()))::int AS done_today, "
        "count(*) FILTER (WHERE status = 'failed' AND updated_at >= date_trunc('day', now()))::int AS failed_today, "
        "COALESCE(sum(CASE WHEN status = 'done' AND updated_at >= now() - interval '1 hour' "
        "  AND (result->>'saved') ~ '^[0-9]+$' THEN (result->>'saved')::int ELSE 0 END), 0)::int AS saved_1h, "
        "COALESCE(sum(CASE WHEN status = 'done' AND updated_at >= now() - interval '24 hours' "
        "  AND (result->>'saved') ~ '^[0-9]+$' THEN (result->>'saved')::int ELSE 0 END), 0)::int AS saved_24h, "
        "COALESCE(sum(CASE WHEN status = 'done' AND updated_at >= date_trunc('day', now()) "
        "  AND (result->>'saved') ~ '^[0-9]+$' THEN (result->>'saved')::int ELSE 0 END), 0)::int AS saved_today, "
        "COALESCE(sum(CASE WHEN updated_at >= now() - interval '24 hours' "
        "  AND (result->'usage'->>'total_tokens') ~ '^[0-9]+$' "
        "  THEN (result->'usage'->>'total_tokens')::bigint ELSE 0 END), 0)::bigint AS tokens_24h, "
        "COALESCE(sum(CASE WHEN updated_at >= now() - interval '24 hours' "
        "  AND (result->'usage'->>'cost_usd') ~ '^[0-9]+([.][0-9]+)?$' "
        "  THEN (result->'usage'->>'cost_usd')::float8 ELSE 0 END), 0)::float8 AS cost_24h, "
        "avg(EXTRACT(EPOCH FROM (updated_at - created_at))) "
        "  FILTER (WHERE status = 'done' AND updated_at >= now() - interval '24 hours') AS avg_sec_24h "
        "FROM catalog.agent_tasks WHERE kind = %s",
        (catalog_supply.REFILL_KIND,),
    ).fetchone()
    out: Dict[str, Any] = {}
    for k in ("done_1h", "failed_1h", "done_24h", "failed_24h", "done_today", "failed_today",
              "saved_1h", "saved_24h", "saved_today", "tokens_24h"):
        out[k] = _int((row or {}).get(k))
    out["cost_24h"] = round(_num((row or {}).get("cost_24h")), 4)
    out["avg_sec_24h"] = round(_num((row or {}).get("avg_sec_24h")), 1)
    return out


def _load_failures(conn: Any) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT COALESCE(NULLIF(result->>'error_code', ''), 'unknown') AS error_code, kind, "
        "count(*)::int AS total, "
        "count(*) FILTER (WHERE updated_at >= now() - interval '24 hours')::int AS count_24h, "
        "max(updated_at) AS last_at, "
        "(array_agg(COALESCE(NULLIF(last_error, ''), NULLIF(result->>'error', ''), '') "
        "  ORDER BY updated_at DESC))[1] AS sample_error "
        "FROM catalog.agent_tasks "
        "WHERE (status = 'failed' OR result->>'ok' = 'false') "
        "  AND updated_at >= now() - interval '7 days' "
        "GROUP BY 1, 2 ORDER BY total DESC, last_at DESC LIMIT 25"
    ).fetchall()
    return [{
        "error_code": str(r.get("error_code") or "unknown"),
        "kind": str(r.get("kind") or ""),
        "total": _int(r.get("total")),
        "count_24h": _int(r.get("count_24h")),
        "last_at": _iso(r.get("last_at")),
        "sample_error": str(r.get("sample_error") or "")[:400],
    } for r in rows]


def _load_latest_topic_tasks(conn: Any) -> Dict[int, Dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT DISTINCT ON (tid) tid, id, kind, target, priority, status, attempts, max_attempts, "
            "last_error, result, dedupe_key, created_at, updated_at, "
            "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec, "
            "EXTRACT(EPOCH FROM (now() - updated_at)) AS idle_sec "
            "FROM ("
            "  SELECT COALESCE(NULLIF(target->>'topic_id', ''), "
            "                  NULLIF(target->'scope'->>'topic_id', ''))::bigint AS tid, "
            "         id, kind, target, priority, status, attempts, max_attempts, last_error, "
            "         result, dedupe_key, created_at, updated_at "
            "  FROM catalog.agent_tasks WHERE kind = %s"
            ") tagged WHERE tid IS NOT NULL ORDER BY tid, id DESC",
            (catalog_supply.REFILL_KIND,),
        ).fetchall()
    except Exception:
        return {}
    out: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        data = dict(row)
        tid = _int(data.pop("tid", None))
        if tid > 0:
            out[tid] = data
    return out


def _topic_state(approved: int, target: int, source_docs: int, active_task: Optional[Dict[str, Any]],
                 last_task: Optional[Dict[str, Any]]) -> str:
    if approved >= target:
        return "complete"
    if active_task:
        return "cooking"
    if source_docs <= 0:
        return "no_source"
    if last_task:
        status = str(last_task.get("status") or "")
        code = str(_json_obj(last_task.get("result")).get("error_code") or "")
        if status == "failed" and code in ("no_sources", "source_too_short"):
            return "waiting_source"
        if status == "failed":
            return "failed"
        if status == "done" and _int(_json_obj(last_task.get("result")).get("saved")) <= 0:
            return "no_progress"
        if status == "queued":
            return "queued"
    return "pending"


def _load_topics(conn: Any, *, target: int, active_tasks: Sequence[Dict[str, Any]],
                 latest_tasks: Dict[int, Dict[str, Any]], angles: int = 1,
                 exhaustive: bool = True) -> List[Dict[str, Any]]:
    today = catalog_news.today_iso()
    rows = conn.execute(
        "SELECT t.id, t.slug, t.title, t.subject_id, s.title AS subject_title, "
        "count(i.id) FILTER (WHERE i.status = 'approved' AND i.format = 'single_best')::int AS approved, "
        "count(i.id) FILTER (WHERE i.status = 'approved')::int AS approved_all, "
        "count(i.id) FILTER (WHERE i.status = 'quarantined')::int AS quarantined, "
        "max(i.created_at) FILTER (WHERE i.status = 'approved') AS last_item_at, "
        "(SELECT count(*) FROM catalog.source_docs sd "
        "  WHERE sd.topic_id = t.id AND sd.active)::int AS source_docs, "
        "(SELECT max(sd.updated_at) FROM catalog.source_docs sd "
        "  WHERE sd.topic_id = t.id AND sd.active) AS latest_source_at, "
        "(SELECT count(*) FROM catalog.source_points sp "
        "  WHERE sp.topic_id = t.id AND sp.active)::int AS points_total, "
        "(SELECT count(*) FROM catalog.source_points sp "
        "  WHERE sp.topic_id = t.id AND sp.active AND ("
        "    SELECT count(DISTINCT i2.id) FROM catalog.item_points ip "
        "    JOIN catalog.items i2 ON i2.id = ip.item_id "
        "    WHERE ip.point_id = sp.id AND i2.status = 'approved' "
        "      AND (t.slug <> %s OR i2.as_of_date >= %s::date)"
        "  ) >= %s)::int AS points_covered "
        "FROM catalog.topics t "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        "LEFT JOIN catalog.items i ON i.topic_id = t.id "
        "WHERE t.status = 'active' "
        "GROUP BY t.id, t.slug, t.title, t.subject_id, s.title, t.ord "
        "ORDER BY t.ord, t.id",
        (catalog_news.TOPIC_SLUG, today, max(1, int(angles or 1))),
    ).fetchall()
    active_by_topic: Dict[int, Dict[str, Any]] = {}
    for task in active_tasks:
        if task.get("kind") != catalog_supply.REFILL_KIND:
            continue
        tid = task.get("topic_id")
        if tid and tid not in active_by_topic:
            active_by_topic[int(tid)] = task
    out: List[Dict[str, Any]] = []
    for row in rows:
        tid = _int(row.get("id"))
        approved = _int(row.get("approved"))
        source_docs = _int(row.get("source_docs"))
        points_total = _int(row.get("points_total"))
        points_covered = _int(row.get("points_covered"))
        used_angles = max(1, int(angles or 1))
        if exhaustive and points_total > 0:
            topic_target = points_total * used_angles
            effective_done = points_covered * used_angles
            gap = max(0, points_total - points_covered) * used_angles
            pct = round(min(100.0, 100.0 * points_covered / points_total), 1)
        else:
            topic_target = target
            effective_done = approved
            gap = max(0, target - approved)
            pct = round(min(100.0, (100.0 * approved / target) if target else 0.0), 1)
        active_task = active_by_topic.get(tid)
        last_raw = latest_tasks.get(tid)
        last_task = None
        if last_raw:
            last_task = _compact_task(dict(last_raw), {tid: {"title": row.get("title"), "slug": row.get("slug")}})
        state = _topic_state(effective_done, topic_target, source_docs, active_task, last_raw)
        out.append({
            "id": tid,
            "slug": str(row.get("slug") or ""),
            "title": str(row.get("title") or ""),
            "subject_id": _int(row.get("subject_id")),
            "subject": str(row.get("subject_title") or ""),
            "approved": approved,
            "approved_all": _int(row.get("approved_all")),
            "quarantined": _int(row.get("quarantined")),
            "points_total": points_total,
            "points_covered": points_covered,
            "coverage_pct": round(min(100.0, (100.0 * points_covered / points_total) if points_total else 0.0), 1),
            "coverage_angles": used_angles,
            "target": topic_target,
            "gap": gap,
            "pct": pct,
            "source_docs": source_docs,
            "has_source": source_docs > 0,
            "latest_source_at": _iso(row.get("latest_source_at")),
            "last_item_at": _iso(row.get("last_item_at")),
            "state": state,
            "active_task": _latest_task_summary(active_task),
            "last_task": _latest_task_summary(last_task),
        })
    out.sort(key=lambda t: (t["state"] == "complete", t["pct"], t["subject"], t["title"]))
    return out


def _load_news(conn: Any) -> Dict[str, Any]:
    today = catalog_news.today_iso()
    topic = conn.execute(
        "SELECT id FROM catalog.topics WHERE slug = %s", (catalog_news.TOPIC_SLUG,)
    ).fetchone()
    topic_id = _int((topic or {}).get("id"))
    stats = {"active_docs": 0, "today_docs": 0, "latest_date": None}
    docs: List[Dict[str, Any]] = []
    approved = 0
    today_items = 0
    if topic_id > 0:
        row = conn.execute(
            "SELECT count(*) FILTER (WHERE active)::int AS active_docs, "
            "count(*) FILTER (WHERE active AND metadata->>'date' = %s)::int AS today_docs, "
            "max(metadata->>'date') FILTER (WHERE active) AS latest_date "
            "FROM catalog.source_docs WHERE topic_id = %s",
            (today, topic_id),
        ).fetchone()
        stats = {
            "active_docs": _int((row or {}).get("active_docs")),
            "today_docs": _int((row or {}).get("today_docs")),
            "latest_date": (row or {}).get("latest_date"),
        }
        doc_rows = conn.execute(
            "SELECT slug, title, active, metadata, updated_at FROM catalog.source_docs "
            "WHERE topic_id = %s AND active ORDER BY updated_at DESC, id DESC LIMIT 12",
            (topic_id,),
        ).fetchall()
        for dr in doc_rows:
            meta = _json_obj(dr.get("metadata"))
            docs.append({
                "slug": str(dr.get("slug") or ""),
                "title": str(dr.get("title") or ""),
                "url": str(meta.get("url") or ""),
                "site": str(meta.get("site") or ""),
                "published": str(meta.get("published") or ""),
                "date": str(meta.get("date") or ""),
                "updated_at": _iso(dr.get("updated_at")),
            })
        item_row = conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'approved')::int AS approved, "
            "count(*) FILTER (WHERE status = 'approved' AND as_of_date = %s)::int AS today_items "
            "FROM catalog.items WHERE topic_id = %s",
            (today, topic_id),
        ).fetchone()
        approved = _int((item_row or {}).get("approved"))
        today_items = _int((item_row or {}).get("today_items"))
    task_row = conn.execute(
        "SELECT id, kind, target, priority, status, attempts, max_attempts, last_error, result, "
        "dedupe_key, created_at, updated_at, "
        "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec, "
        "EXTRACT(EPOCH FROM (now() - updated_at)) AS idle_sec "
        "FROM catalog.agent_tasks WHERE kind = %s ORDER BY id DESC LIMIT 1",
        (catalog_news.KIND_REFRESH,),
    ).fetchone()
    task = _compact_task(dict(task_row)) if task_row else None
    return {
        "enabled": catalog_news.enabled(),
        "date": today,
        "topic_id": topic_id,
        "topic_slug": catalog_news.TOPIC_SLUG,
        "active_docs": stats["active_docs"],
        "today_docs": stats["today_docs"],
        "latest_date": stats["latest_date"],
        "fresh_today": stats["today_docs"] > 0,
        "approved_items": approved,
        "today_items": today_items,
        "last_task": task,
        "last_status": str((task or {}).get("status") or ""),
        "last_error": str((task or {}).get("last_error") or "")[:300],
        "last_updated": _iso(task.get("updated_at")) if task else None,
        "docs": docs,
    }


def _load_reports(conn: Any) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT status, count(*)::int AS c FROM catalog.item_reports GROUP BY status"
    ).fetchall()
    counts = {str(r.get("status") or ""): _int(r.get("c")) for r in rows}
    open_rows = conn.execute(
        "SELECT r.id, r.item_id, r.reason_code, r.status, r.note, r.created_at, "
        "EXTRACT(EPOCH FROM (now() - r.created_at)) AS age_sec, "
        "left(i.stem, 160) AS stem, i.status AS item_status "
        "FROM catalog.item_reports r JOIN catalog.items i ON i.id = r.item_id "
        "WHERE r.status = 'open' ORDER BY r.created_at DESC, r.id DESC LIMIT 12"
    ).fetchall()
    stale_row = conn.execute(
        "SELECT count(*)::int AS c FROM catalog.item_reports "
        "WHERE status = 'open' AND created_at < now() - interval '15 minutes'"
    ).fetchone()
    resolved_rows = conn.execute(
        "SELECT r.id, r.item_id, r.reason_code, r.status, r.resolution, r.created_at, r.resolved_at, "
        "left(i.stem, 160) AS stem, i.status AS item_status, "
        "COALESCE(rv.action, '') AS action, COALESCE(rv.issue, '') AS issue, "
        "COALESCE(rv.confidence, 0) AS confidence, COALESCE(rv.summary, '') AS summary "
        "FROM catalog.item_reports r JOIN catalog.items i ON i.id = r.item_id "
        "LEFT JOIN LATERAL ("
        "  SELECT action, issue, confidence, summary FROM catalog.item_revisions "
        "  WHERE report_id = r.id ORDER BY id DESC LIMIT 1"
        ") rv ON TRUE "
        "WHERE r.status <> 'open' ORDER BY r.resolved_at DESC NULLS LAST, r.id DESC LIMIT 12"
    ).fetchall()
    try:
        import catalog_repair

        repair = catalog_repair.repair_health(conn)
    except Exception:
        repair = {}
    return {
        "counts": counts,
        "open": _int(counts.get("open")),
        "open_stale": _int((stale_row or {}).get("c")),
        "recent_open": [{
            "id": _int(r.get("id")),
            "item_id": _int(r.get("item_id")),
            "reason_code": str(r.get("reason_code") or ""),
            "note": str(r.get("note") or "")[:240],
            "stem": str(r.get("stem") or ""),
            "item_status": str(r.get("item_status") or ""),
            "created_at": _iso(r.get("created_at")),
            "age_sec": _round(r.get("age_sec")),
        } for r in open_rows],
        "recent_resolved": [{
            "id": _int(r.get("id")),
            "item_id": _int(r.get("item_id")),
            "reason_code": str(r.get("reason_code") or ""),
            "status": str(r.get("status") or ""),
            "resolution": str(r.get("resolution") or ""),
            "stem": str(r.get("stem") or ""),
            "item_status": str(r.get("item_status") or ""),
            "action": str(r.get("action") or ""),
            "issue": str(r.get("issue") or ""),
            "confidence": _round(r.get("confidence"), 2),
            "summary": str(r.get("summary") or "")[:240],
            "created_at": _iso(r.get("created_at")),
            "resolved_at": _iso(r.get("resolved_at")),
        } for r in resolved_rows],
        "repair": repair,
    }

def _load_eta(conn: Any) -> Dict[str, Any]:
    try:
        counts_rows = conn.execute(
            "SELECT name, status, count(*)::int AS c FROM public.eta_jobs "
            "WHERE name = ANY(%s::text[]) AND created_at >= now() - interval '24 hours' "
            "GROUP BY 1, 2",
            (list(MCQ_ETA_NAMES),),
        ).fetchall()
        counts: Dict[str, Dict[str, int]] = {}
        for row in counts_rows:
            name = str(row.get("name") or "")
            counts.setdefault(name, {})[str(row.get("status") or "")] = _int(row.get("c"))
        active_rows = conn.execute(
            "SELECT id, name, status, workload, priority, schema_name, dedupe_key, attempts, "
            "max_attempts, progress, stage, error, created_at, started_at, updated_at, "
            "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec "
            "FROM public.eta_jobs WHERE status IN ('queued', 'running') "
            "AND (name = ANY(%s::text[]) OR name LIKE 'zivo.mcq_generate:%%') "
            "ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, created_at ASC LIMIT 40",
            (list(MCQ_ETA_NAMES),),
        ).fetchall()
        recent_rows = conn.execute(
            "SELECT id, name, status, workload, priority, schema_name, dedupe_key, attempts, "
            "max_attempts, progress, stage, error, created_at, started_at, finished_at, updated_at, "
            "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec "
            "FROM public.eta_jobs WHERE name = ANY(%s::text[]) "
            "ORDER BY updated_at DESC, created_at DESC LIMIT 40",
            (list(MCQ_ETA_NAMES),),
        ).fetchall()
        active_exec_rows = conn.execute(
            "SELECT id, name, mode, status, schema_name, total_jobs, queued_jobs, running_jobs, "
            "succeeded_jobs, failed_jobs, cancelled_jobs, error, created_at, updated_at, completed_at, "
            "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec "
            "FROM public.eta_executions WHERE name LIKE 'zivo.mcq_generate:%%' "
            "AND status IN ('queued', 'running') ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        recent_exec_rows = conn.execute(
            "SELECT id, name, mode, status, schema_name, total_jobs, queued_jobs, running_jobs, "
            "succeeded_jobs, failed_jobs, cancelled_jobs, error, created_at, updated_at, completed_at, "
            "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec "
            "FROM public.eta_executions WHERE name LIKE 'zivo.mcq_generate:%%' "
            "ORDER BY updated_at DESC LIMIT 20"
        ).fetchall()
    except Exception:
        return {
            "available": False, "counts_24h": {}, "active_jobs": [], "recent_jobs": [],
            "active_executions": [], "recent_executions": [],
            "queued": 0, "running": 0,
        }
    return {
        "available": True,
        "counts_24h": counts,
        "active_jobs": [_eta_job(dict(r)) for r in active_rows],
        "recent_jobs": [_eta_job(dict(r)) for r in recent_rows],
        "active_executions": [_eta_execution(dict(r)) for r in active_exec_rows],
        "recent_executions": [_eta_execution(dict(r)) for r in recent_exec_rows],
        "queued": sum(1 for r in active_rows if str(r.get("status")) == "queued"),
        "running": sum(1 for r in active_rows if str(r.get("status")) == "running"),
    }


def _eta_job(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "status": str(row.get("status") or ""),
        "workload": str(row.get("workload") or ""),
        "priority": str(row.get("priority") or ""),
        "schema_name": str(row.get("schema_name") or ""),
        "dedupe_key": str(row.get("dedupe_key") or ""),
        "attempts": _int(row.get("attempts")),
        "max_attempts": _int(row.get("max_attempts"), 3),
        "progress": _int(row.get("progress")),
        "stage": str(row.get("stage") or "")[:120],
        "error": str(row.get("error") or "")[:400],
        "created_at": _iso(row.get("created_at")),
        "started_at": _iso(row.get("started_at")),
        "finished_at": _iso(row.get("finished_at")),
        "updated_at": _iso(row.get("updated_at")),
        "age_sec": _round(row.get("age_sec")),
    }


def _eta_execution(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "mode": str(row.get("mode") or ""),
        "status": str(row.get("status") or ""),
        "schema_name": str(row.get("schema_name") or ""),
        "total_jobs": _int(row.get("total_jobs")),
        "queued_jobs": _int(row.get("queued_jobs")),
        "running_jobs": _int(row.get("running_jobs")),
        "succeeded_jobs": _int(row.get("succeeded_jobs")),
        "failed_jobs": _int(row.get("failed_jobs")),
        "cancelled_jobs": _int(row.get("cancelled_jobs")),
        "error": str(row.get("error") or "")[:300],
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "completed_at": _iso(row.get("completed_at")),
        "age_sec": _round(row.get("age_sec")),
    }


# ── Diagnosis ────────────────────────────────────────────────────────────────

def _diagnose(*, config: Dict[str, Any], pipelines: Dict[str, Dict[str, Any]],
              schedule: Optional[Dict[str, Any]], stats: Dict[str, Any],
              throughput: Dict[str, Any], failures: Sequence[Dict[str, Any]],
              coverage: Dict[str, Any], topics: Sequence[Dict[str, Any]],
              daily: Dict[str, Any], news: Dict[str, Any], eta: Dict[str, Any],
              reports: Dict[str, Any],
              planner: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], str, str]:
    issues: List[Dict[str, Any]] = []
    blocking = False

    def add(level: str, code: str, title: str, detail: str = "") -> None:
        issues.append({"level": level, "code": code, "title": title, "detail": detail})

    ops = pipelines.get(catalog_ops.SCHEDULE_PIPELINE)
    ops_age = _num((ops or {}).get("age_sec"), -1) if ops else -1
    if not config["prep_enabled"]:
        blocking = True
        add("critical", "prep_off", "Prep is disabled by feature flag",
            "ZIVO_PREP is off, so the catalog ops schedule returns before planning or claiming tasks.")
    if not config["supply_enabled"]:
        blocking = True
        add("critical", "supply_off", "Catalog generation is switched off",
            "ZIVO_CATALOG_AGENT is off. Existing tasks are not claimed and no new refill tasks are planned.")
    if ops is None:
        blocking = True
        add("critical", "scheduler_missing", "Catalog scheduler has never reported a heartbeat",
            "catalog.ops_tick has no row in catalog.pipeline_heartbeats. Check the ETA scheduler container.")
    elif ops_age > SCHEDULER_STALE_SEC:
        blocking = True
        add("critical", "scheduler_stale", "Catalog scheduler heartbeat is stale",
            "catalog.ops_tick last succeeded %.0fs ago (limit %ds). The scheduler container may be down."
            % (ops_age, SCHEDULER_STALE_SEC))

    if schedule is not None:
        if schedule.get("is_orphaned") or not schedule.get("enabled"):
            blocking = True
            add("critical", "schedule_disabled", "Catalog ops schedule is disabled or orphaned",
                "Schedule zivo.catalog.ops is enabled=%s orphaned=%s." % (schedule.get("enabled"), schedule.get("is_orphaned")))
        elif schedule.get("overdue"):
            add("warn", "schedule_overdue", "Catalog ops schedule is overdue",
                "Next run was due %.0fs ago; the scheduler may be stalled or restarting." % _num(schedule.get("overdue_sec")))
        if schedule.get("last_error"):
            add("warn", "schedule_error", "Last catalog ops schedule run raised an error",
                str(schedule.get("last_error"))[:300])

    refill_paused = str((_json_obj((ops or {}).get("detail")).get("refill_paused")) or "")
    if refill_paused == "provider_unhealthy":
        blocking = True
        add("critical", "refill_paused", "Refill planner paused by the failure circuit breaker",
            "The planner saw too many recent non-source refill failures (threshold %d in %ds). New planning pauses until the failure rate drops; active tasks and their retries continue."
            % (config["breaker_fails"], config["breaker_window_sec"]))
    elif refill_paused == "planner_error":
        blocking = True
        add("critical", "planner_error", "Refill planner raised an error on the last tick",
            "The scheduler heartbeat recorded refill_paused=planner_error. Check scheduler logs for the traceback.")
    elif refill_paused:
        blocking = True
        add("critical", "refill_paused", "Refill planner is paused",
            "Scheduler heartbeat recorded refill_paused=%s." % refill_paused)

    stalled = _int(stats.get("stalled"))
    if stalled > 0:
        add("critical", "stalled_tasks", "%d catalog task(s) are stalled" % stalled,
            "Submitted or running tasks have not updated for more than 10 minutes. "
            "The next ops tick reconciles them against their ETA job and retries or fails them.")

    queued_due = _int(stats.get("queued_due"))
    if queued_due > 0 and _int(eta.get("running")) == 0 and _int(eta.get("queued")) > 0:
        add("warn", "eta_backlog", "Catalog tasks are waiting on ETA workers",
            "%d due task(s) are queued and %d ETA job(s) are queued with none running. Check the worker-io container."
            % (queued_due, _int(eta.get("queued"))))

    active_refill = _int(daily.get("active"))
    cookable = _int(coverage.get("cookable"))
    without_source = _int(coverage.get("without_source"))
    planner = _json_obj(planner)
    last_enqueued = _int(planner.get("last_enqueued"))
    last_submitted = _int(planner.get("last_submitted"))
    raw_next = planner.get("next_tick_in_sec")
    next_tick_in = _num(raw_next) if raw_next is not None else None
    tick_seconds = _int(planner.get("tick_seconds"), int(config.get("eta_tick_minutes") or 2) * 60)
    if cookable > 0 and config["daily_cap"] > 0 and _int(daily.get("created_today")) >= config["daily_cap"]:
        add("warn", "daily_cap", "Daily refill task budget is used up",
            "%d of %d refill tasks have been created today. New planning resumes when the database day rolls over; active tasks continue."
            % (_int(daily.get("created_today")), config["daily_cap"]))
    elif cookable > 0 and config["max_active"] > 0 and active_refill >= config["max_active"]:
        add("info", "active_capacity", "Active refill slots are full",
            "%d of %d active task slots are in use. The planner will enqueue more as tasks finish."
            % (active_refill, config["max_active"]))
    waiting_source_topics = [t for t in topics if t.get("state") in ("waiting_source", "no_source")]
    cooling_topics = [t for t in topics if t.get("state") == "failed"]
    no_progress_topics = [t for t in topics if t.get("state") == "no_progress"]
    pending_topics = [t for t in topics if t.get("state") == "pending"]

    if (not blocking and config["supply_enabled"] and queued_due == 0 and active_refill == 0
            and cookable > 0 and not refill_paused):
        if last_enqueued > 0 or last_submitted > 0:
            if next_tick_in is not None and next_tick_in > 0:
                next_text = "the next tick is due in about %ds" % int(round(next_tick_in))
            elif next_tick_in is not None:
                next_text = "the next tick is due now"
            else:
                next_text = "the scheduler runs every %ds" % tick_seconds
            add("info", "between_ticks",
                "Between batches: last tick dispatched %d task(s)" % (last_enqueued or last_submitted),
                "Those tasks finished and the batch gap is normal. The planner runs every %ds; %s."
                % (tick_seconds, next_text))
        elif pending_topics:
            names = ", ".join(t["title"] for t in pending_topics[:4])
            add("warn", "planner_stalled", "Planner tick did not enqueue work for eligible topics",
                "The last ops tick %s enqueued 0 refill tasks while %d topic(s) are below target and eligible (for example: %s). Check catalog_supply.plan_refills and the scheduler logs."
                % (("about %.0fs ago" % ops_age) if ops_age >= 0 else "has not reported", len(pending_topics), names))
        else:
            detail = ("%d cookable topic(s) are below target and no refill task is active or queued." % cookable)
            if cooling_topics:
                detail += " %d topic(s) last failed." % len(cooling_topics)
            if no_progress_topics:
                detail += " %d topic(s) stopped after a zero-item run." % len(no_progress_topics)
            detail += " They are waiting on cooldowns or more source material."
            add("info", "topics_waiting", "No eligible topics are ready to enqueue right now", detail)

    failed_24h = _int(throughput.get("failed_24h"))
    if failed_24h > 0:
        done_24h = _int(throughput.get("done_24h"))
        total_24h = failed_24h + done_24h
        source_codes = ("no_sources", "source_too_short")
        recent_failures = [f for f in failures if _int(f.get("count_24h")) > 0]
        provider_failures = sum(_int(f.get("count_24h")) for f in recent_failures if f.get("error_code") not in source_codes)
        top = next((f for f in recent_failures if f.get("error_code") not in source_codes), None)
        if not refill_paused and provider_failures > 0:
            severity = "warn" if (provider_failures >= max(3, done_24h) or (total_24h >= 3 and provider_failures * 2 >= total_24h)) else "info"
            sample = (top or {}).get("sample_error") or ""
            add(severity, "refill_failures", "%d refill task(s) failed in the last 24h" % failed_24h,
                "Top error: %s. %s" % ((top or {}).get("error_code") or "unknown", sample))
        elif provider_failures == 0:
            add("info", "source_failures", "%d source-limited refill failure(s) in the last 24h" % failed_24h,
                "Errors are no_sources or source_too_short; the circuit breaker ignores these. Topics need richer source material.")

    if without_source > 0:
        add("warn", "no_source_topics", "%d active topic(s) have no source material" % without_source,
            "They are below target and cannot be cooked until an active catalog.source_docs row is added.")
    if waiting_source_topics:
        names = ", ".join(t["title"] for t in waiting_source_topics[:4])
        add("warn", "waiting_source", "%d topic(s) are waiting on more source material" % len(waiting_source_topics),
            "Their last refill hit a source dead end (no_sources, source_too_short or zero saved items): " + names)
    if no_progress_topics:
        names = ", ".join(t["title"] for t in no_progress_topics[:4])
        add("info", "no_progress_topics", "%d topic(s) saved zero items on their last refill" % len(no_progress_topics),
            "Recent runs produced no new items (duplicates or selection): " + names)
    if cooling_topics:
        names = ", ".join(t["title"] for t in cooling_topics[:4])
        add("info", "failed_topics", "%d topic(s) have a failed last refill task" % len(cooling_topics),
            "The planner retries after a %ds cooldown when slots allow: %s" % (config["cooldown_sec"], names))

    if news.get("enabled"):
        if not news.get("fresh_today"):
            add("warn", "news_stale", "Today's current affairs docs are not refreshed yet",
                "Edition %s has 0 active source docs (latest source date: %s). Last refresh task: %s %s."
                % (news.get("date"), news.get("latest_date") or "none",
                   news.get("last_status") or "none", ("- " + str(news.get("last_error"))) if news.get("last_error") else ""))
        task = news.get("last_task") or {}
        if task and task.get("status") == "failed" and task.get("last_error") and news.get("fresh_today"):
            add("info", "news_last_failed", "Latest current affairs refresh task failed",
                str(task.get("last_error"))[:300])
    else:
        add("info", "news_disabled", "Daily current affairs refresh is disabled",
            "ZIVO_CATALOG_NEWS is off or catalog supply is disabled.")

    open_reports = _int(reports.get("open"))
    if open_reports > 0:
        add("info", "reports_open", "%d item report(s) are waiting for automatic repair" % open_reports,
            "Report repair runs as high-priority ETA tasks; open reports do not block generation.")
    repair_stats = reports.get("repair") if isinstance(reports.get("repair"), dict) else {}
    failed_repairs = _int((repair_stats or {}).get("failed_24h"))
    if failed_repairs > 0:
        add("warn", "repair_failed", "%d automatic repair attempt(s) failed in the last 24h" % failed_repairs,
            "Reported items stay hidden and their reports stay open for manual review.")
    stale_reports = _int(reports.get("open_stale"))
    if stale_reports > 0:
        add("warn", "reports_stale", "%d item report(s) have waited more than 15 minutes" % stale_reports,
            "Check the report_triage ETA jobs and catalog.report_triage heartbeat.")

    if not blocking and not any(i["level"] in ("critical", "warn") for i in issues):
        saved_24h = _int(throughput.get("saved_24h"))
        done_24h = _int(throughput.get("done_24h"))
        failed_24h = _int(throughput.get("failed_24h"))
        if _int(coverage.get("below_target")) == 0 and _int(coverage.get("topics")) > 0:
            detail = ("All %d active topics meet the %d-item target; %d item(s) saved in the last 24h."
                      % (_int(coverage.get("topics")), config["target_pool"], saved_24h))
        else:
            active_n = sum(1 for t in topics if t.get("state") == "cooking")
            detail = ("%d topic(s) cooking now; %d refill task(s) done and %d item(s) saved in the last 24h (%d failed); coverage is %.1f%% of the active target."
                      % (active_n, done_24h, saved_24h, failed_24h, _num(coverage.get("pct"))))
        add("ok", "healthy", "MCQ generation is healthy", detail)

    order = {"critical": 0, "warn": 1, "info": 2, "ok": 3}
    issues.sort(key=lambda x: order.get(x["level"], 9))

    if blocking:
        state = "blocked"
        first = next((i for i in issues if i["level"] == "critical"), issues[0])
        headline = first["title"]
    elif any(i["level"] in ("critical", "warn") for i in issues):
        state = "attention"
        first = next(i for i in issues if i["level"] in ("critical", "warn"))
        headline = first["title"]
    else:
        state = "ok"
        headline = "MCQ generation is healthy"
    return issues, state, headline


def snapshot(*, recent_limit: int = 100, active_limit: int = 100) -> Dict[str, Any]:
    """Build the complete read-only admin snapshot."""
    started = time.time()
    generated_at = datetime.now(timezone.utc).isoformat()
    try:
        recent_n = max(1, min(int(recent_limit), 300))
    except (TypeError, ValueError):
        recent_n = 100
    try:
        active_n = max(1, min(int(active_limit), 300))
    except (TypeError, ValueError):
        active_n = 100
    config = _config()
    warnings: List[str] = []
    out: Dict[str, Any] = {
        "ok": True,
        "generated_at": generated_at,
        "config": config,
        "warnings": warnings,
    }
    try:
        with history_db._raw_connect("public") as conn:
            pipelines = _load_pipelines(conn)
            schedule = _load_schedule(conn)
            stats = _load_task_stats(conn)
            items = _load_items(conn)
            throughput = _load_throughput(conn)
            failures = _load_failures(conn)
            topic_lookup = _load_topic_lookup(conn)
            latest_tasks = _load_latest_topic_tasks(conn)
            target = config["target_pool"]
            active_tasks = _fetch_tasks(conn, active_only=True, limit=active_n, topics_by_id=topic_lookup)
            recent_tasks = _fetch_tasks(conn, active_only=False, limit=recent_n, topics_by_id=topic_lookup)
            topics = _load_topics(
                conn, target=target, active_tasks=active_tasks, latest_tasks=latest_tasks,
                angles=config["coverage_angles"], exhaustive=bool(config["coverage_enabled"]),
            )
            news = _load_news(conn)
            reports = _load_reports(conn)
            eta = _load_eta(conn)
    except Exception as exc:
        out.update({
            "ok": False,
            "error": str(exc)[:300],
            "state": "error",
            "headline": "Could not read the catalog database",
            "issues": [{"level": "critical", "code": "db_error",
                        "title": "Could not read the catalog database", "detail": str(exc)[:300]}],
        })
        return out

    active_topics = len(topics)
    at_target = sum(1 for t in topics if t["state"] == "complete")
    below_target = active_topics - at_target
    without_source = sum(1 for t in topics if t["state"] != "complete" and not t["has_source"])
    cookable = sum(1 for t in topics if t["state"] != "complete" and t["has_source"])
    cooking = sum(1 for t in topics if t["state"] == "cooking")
    waiting_source = sum(1 for t in topics if t["state"] == "waiting_source")
    no_progress = sum(1 for t in topics if t["state"] == "no_progress")
    failed_topics = sum(1 for t in topics if t["state"] == "failed")
    goal_all = sum(_int(t.get("target")) for t in topics)
    goal_cookable = sum(_int(t.get("target")) for t in topics if t.get("has_source"))
    approved_single_best = _int(items.get("approved_single_best"))
    points_total = sum(_int(t.get("points_total")) for t in topics)
    points_covered = sum(_int(t.get("points_covered")) for t in topics)
    remaining_items = sum(_int(t.get("gap")) for t in topics
                          if t["state"] != "complete" and t["has_source"]
                          and t["state"] not in ("waiting_source", "no_progress"))
    batch = max(1, config["batch"])
    est_tasks = int(math.ceil(remaining_items / batch)) if remaining_items > 0 else 0
    tick_minutes = int(config.get("eta_tick_minutes") or 2)
    per_tick = max(0, config["per_tick"])
    est_minutes = int(math.ceil(est_tasks / per_tick) * tick_minutes) if est_tasks and per_tick > 0 else 0
    est_days = round(est_tasks / config["daily_cap"], 1) if est_tasks and config["daily_cap"] > 0 else 0.0
    if bool(config.get("coverage_enabled")) and points_total > 0:
        coverage_pct = round(min(100.0, 100.0 * points_covered / points_total), 1)
        cookable_pct = coverage_pct
    else:
        coverage_pct = round(min(100.0, (100.0 * approved_single_best / goal_all) if goal_all else 0.0), 1)
        cookable_pct = round(min(100.0, (100.0 * approved_single_best / goal_cookable) if goal_cookable else 0.0), 1)
    coverage = {
        "topics": active_topics,
        "at_target": at_target,
        "below_target": below_target,
        "cookable": cookable,
        "without_source": without_source,
        "cooking": cooking,
        "waiting_source": waiting_source,
        "no_progress": no_progress,
        "failed": failed_topics,
        "target_per_topic": target,
        "coverage_enabled": bool(config.get("coverage_enabled")),
        "coverage_angles": int(config.get("coverage_angles") or 1),
        "points_total": points_total,
        "points_covered": points_covered,
        "coverage_pct": coverage_pct,
        "goal_all": goal_all,
        "goal_cookable": goal_cookable,
        "approved_single_best": approved_single_best,
        "pct": coverage_pct,
        "cookable_pct": cookable_pct,
        "remaining_items_cookable": remaining_items,
        "estimated_remaining_tasks": est_tasks,
        "estimated_minutes": est_minutes,
        "estimated_days": est_days,
    }
    active_refill = sum(1 for t in active_tasks if t.get("kind") == catalog_supply.REFILL_KIND)
    daily = {
        "created_today": _int(stats.get("refill_created_today")),
        "cap": config["daily_cap"],
        "remaining": max(0, config["daily_cap"] - _int(stats.get("refill_created_today"))),
        "active": active_refill,
        "max_active": config["max_active"],
        "slots_free": max(0, config["max_active"] - active_refill),
        "per_tick": config["per_tick"],
        "queued_due": _int(stats.get("queued_due")),
    }
    pipeline_view = sorted(pipelines.values(), key=lambda p: p["pipeline"])
    ops = pipelines.get(catalog_ops.SCHEDULE_PIPELINE) or {}
    ops_age = _round(ops.get("age_sec"), 1) if ops.get("age_sec") is not None else None
    ops_detail = _json_obj(ops.get("detail"))
    next_tick_in: Optional[float] = None
    if schedule and schedule.get("next_run_at") and schedule.get("overdue_sec") is not None:
        next_tick_in = round(max(0.0, -_num(schedule.get("overdue_sec"))), 1)
    elif ops_age is not None:
        next_tick_in = round(max(0.0, float(int(config.get("eta_tick_minutes") or 2) * 60) - ops_age), 1)
    planner = {
        "last_tick_at": ops.get("last_ok_at"),
        "last_tick_age_sec": ops_age,
        "next_tick_at": (schedule or {}).get("next_run_at"),
        "next_tick_in_sec": next_tick_in,
        "last_enqueued": _int(ops_detail.get("refill_enqueued")),
        "last_submitted": _int(ops_detail.get("submitted")),
        "last_paused": str(ops_detail.get("refill_paused") or ""),
        "tick_seconds": int(config.get("eta_tick_minutes") or 2) * 60,
        "last_refill": pipelines.get(catalog_supply.PIPELINE_REFILL) or None,
    }
    issues, state, headline = _diagnose(
        config=config, pipelines=pipelines, schedule=schedule, stats=stats,
        throughput=throughput, failures=failures, coverage=coverage, topics=topics,
        daily=daily, news=news, eta=eta, reports=reports, planner=planner,
    )

    out.update({
        "state": state,
        "headline": headline,
        "issues": issues,
        "progress": coverage,
        "items": items,
        "pool": {k: items[k] for k in ("approved", "quarantined", "retired", "draft", "total")},
        "throughput": throughput,
        "daily": daily,
        "planner": planner,
        "queue": {
            "by_kind": stats["by_kind"],
            "by_status": stats["by_status"],
            "stalled": _int(stats.get("stalled")),
            "queued_due": _int(stats.get("queued_due")),
            "oldest_queued_at": stats.get("oldest_queued_at") or {},
            "last_at": stats.get("last_at") or {},
            "active": len(active_tasks),
        },
        "pipelines": pipeline_view,
        "schedule": schedule,
        "active_tasks": active_tasks,
        "recent_tasks": recent_tasks,
        "failures": failures,
        "topics": topics,
        "news": news,
        "reports": reports,
        "eta": eta,
        "elapsed_ms": round((time.time() - started) * 1000.0, 1),
    })
    return out


def list_tasks(*, status: str = "", kind: str = "", limit: int = 100) -> Dict[str, Any]:
    """Filtered task list for the admin API (and future paging in the console)."""
    try:
        lim = max(1, min(int(limit), 300))
    except (TypeError, ValueError):
        lim = 100
    kinds = [k for k in TASK_KINDS]
    where: List[str] = []
    params: List[Any] = []
    st = str(status or "").strip().lower()
    if st:
        if st == "active":
            where.append("status IN ('queued', 'submitted', 'running')")
        elif st in ("queued", "submitted", "running", "done", "failed"):
            where.append("status = %s")
            params.append(st)
        else:
            raise ValueError("status must be queued, submitted, running, done, failed or active")
    kd = str(kind or "").strip().lower()
    if kd:
        if kd not in kinds:
            raise ValueError("kind must be refill, news_refresh or report_triage")
        where.append("kind = %s")
        params.append(kd)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    try:
        with history_db._raw_connect("public") as conn:
            topic_rows = conn.execute("SELECT id, title, slug FROM catalog.topics WHERE status = 'active'").fetchall()
            topics_by_id = {_int(r.get("id")): {"title": r.get("title"), "slug": r.get("slug")} for r in topic_rows}
            rows = conn.execute(
                "SELECT id, kind, target, priority, status, attempts, max_attempts, last_error, result, "
                "dedupe_key, available_at, created_at, updated_at, "
                "EXTRACT(EPOCH FROM (now() - created_at)) AS age_sec, "
                "EXTRACT(EPOCH FROM (now() - updated_at)) AS idle_sec "
                "FROM catalog.agent_tasks " + clause + " ORDER BY updated_at DESC, id DESC LIMIT %s",
                tuple(params) + (lim,),
            ).fetchall()
    except ValueError:
        raise
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300], "tasks": [], "count": 0}
    tasks = [_compact_task(dict(r), topics_by_id) for r in rows]
    return {"ok": True, "tasks": tasks, "count": len(tasks), "limit": lim,
            "status": st or "all", "kind": kd or "all"}
