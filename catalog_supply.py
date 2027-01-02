#!/usr/bin/env python3
"""Durable MCQ supply plane: coverage planner, refill authoring and publish gate.

Background work is driven by ``catalog.agent_tasks`` rows (kind ``refill``):

1. ``catalog_ops.ops_tick`` claims due refill tasks and submits one native ETA IO job
   per task (``zivo.catalog.refill``). It also runs a coverage planner that enqueues
   topic refills when a topic pool is below its target.
2. ``handle_refill_task`` runs on an ETA IO worker: it selects a topic, picks the
   least-used curated source chunk for that topic, authors single-best MCQs with the
   existing Pi MCQ writer (``mcq_studio``), validates/grounds them against the source
   chunk, deduplicates against the global catalog and publishes approved rows into
   ``catalog.items`` atomically.
3. Failures are retried through the durable task queue with exponential backoff until
   ``max_attempts``; terminal failures stay visible in ``catalog.agent_tasks`` and the
   scheduler heartbeats.

Source material lives in ``catalog.source_docs`` (seeded from ``catalog_sources.json``)
so new books, official notes or daily news fact sheets can be added without changing
the generation pipeline. The pipeline deliberately publishes only ``single_best``
4-option items because that is the shape the Prep desk serves today.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import flags
import history_db
import mcq_coverage
import mcq_eval
import mcq_formats
import mcq_jobs
import mcq_standalone
import mcq_studio
import mcq_uniqueness
import quiz_packs

NODE_REFILL = "zivo.catalog.refill"
PIPELINE_REFILL = "catalog.refill"
REFILL_KIND = "refill"
SOURCE_CHUNK_MAX_CHARS = 6000
DEFAULT_TARGET_POOL = 12
DEFAULT_BATCH = 3
DEFAULT_PER_TICK = 4
DEFAULT_DAILY_CAP = 360
DEFAULT_MAX_ACTIVE = 16
DEFAULT_COOLDOWN_SEC = 21600
DEFAULT_RETRY_BASE_SEC = 60
DEFAULT_WORDS_PER_MCQ = 75
DEFAULT_MIN_QUALITY = 50
DEFAULT_BREAKER_FAILS = 5
DEFAULT_BREAKER_WINDOW_SEC = 900
DEFAULT_RUNNING_STALE_SEC = 900
DEFAULT_COVERAGE_ANGLES = 1

EXAM_PROFILE_MAP = {
    "upsc-cse-prelims": "upsc-cse-prelims",
    "state-psc": "psc-general",
    "ssc-cgl": "ssc-cgl-chsl-tier1",
    "banking-po": "banking-po-prelims",
    "rrb-ntpc": "rrb-ntpc",
    "jee-main": "jee-main",
    "neet-ug": "neet-ug",
    "cuet-ug": "cuet-ug",
    "school-boards": "school-9-10",
    "ctet-tet": "teaching-ctet-tet",
    "software-engineering": "professional-cert",
    "aptitude": "ssc-cgl-chsl-tier1",
    "defence-cds-nda": "defence-cds-nda",
}

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")


class SupplyError(RuntimeError):
    """Retryable refill failure."""

    code = "supply_failed"
    terminal = False


class SupplyTerminalError(SupplyError):
    """Terminal refill failure; do not retry."""

    terminal = True


class NoSourceMaterial(SupplyTerminalError):
    code = "no_sources"


class _InsufficientSource(SupplyTerminalError):
    code = "source_too_short"


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def supply_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_AGENT", True)


def coverage_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_COVERAGE", True)


def coverage_angles() -> int:
    return _env_int("ZIVO_CATALOG_COVERAGE_ANGLES", DEFAULT_COVERAGE_ANGLES, 1, 5)


def target_pool_size() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_TARGET", DEFAULT_TARGET_POOL, 1, 500)


def refill_batch() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BATCH", DEFAULT_BATCH, 1, mcq_studio.MAX_ITEMS_PER_CALL)


def refill_per_tick() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_PER_TICK", DEFAULT_PER_TICK, 0, 20)


def refill_daily_cap() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_DAILY", DEFAULT_DAILY_CAP, 0, 5000)


def max_active_tasks() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_MAX_ACTIVE", DEFAULT_MAX_ACTIVE, 1, 200)


def cooldown_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_COOLDOWN_SEC", DEFAULT_COOLDOWN_SEC, 0, 7 * 86400)


def retry_base_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_RETRY_SEC", DEFAULT_RETRY_BASE_SEC, 1, 3600)


def retry_delay_seconds(attempts: int, task_id: Optional[int] = None) -> int:
    try:
        n = max(1, int(attempts or 1))
    except (TypeError, ValueError):
        n = 1
    delay = min(3600, retry_base_seconds() * (2 ** min(6, n - 1)))
    if task_id is not None:
        try:
            bucket = ((int(task_id) * 2654435761) % 1000) / 1000.0
            delay = max(1, int(round(delay * (0.8 + 0.4 * bucket))))
        except (TypeError, ValueError):
            pass
    return max(1, int(delay))


def breaker_failure_threshold() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BREAKER_FAILS", DEFAULT_BREAKER_FAILS, 1, 100)


def breaker_window_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BREAKER_WINDOW_SEC", DEFAULT_BREAKER_WINDOW_SEC, 60, 86400)


def stale_running_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_RUNNING_STALE_SEC", DEFAULT_RUNNING_STALE_SEC, 60, 3600)


def _dash_clean(value: Any) -> str:
    return _LONG_DASH_RE.sub("-", str(value if value is not None else ""))


def _narrow(value: Any, limit: int) -> str:
    return _WS_RE.sub(" ", _dash_clean(value)).strip()[: int(limit)]


# ── Exhaustive source-point coverage ledger ─────────────────────────────────


def sync_topic_points(conn: Any, topic_id: int) -> int:
    """Extract and upsert atomic source points for every active doc of a topic."""
    rows = conn.execute(
        "SELECT id, slug, title, text, checksum, points_checksum "
        "FROM catalog.source_docs WHERE topic_id = %s AND active ORDER BY id",
        (int(topic_id),),
    ).fetchall()
    synced = 0
    for row in rows:
        doc = dict(row)
        doc_id = int(doc["id"])
        checksum = str(doc.get("checksum") or "")
        has_points = conn.execute(
            "SELECT 1 FROM catalog.source_points WHERE source_doc_id = %s AND active LIMIT 1",
            (doc_id,),
        ).fetchone()
        if checksum and str(doc.get("points_checksum") or "") == checksum and has_points:
            continue
        points = mcq_coverage.extract_doc_points(doc)
        keys = [str(p["point_key"]) for p in points]
        for point in points:
            conn.execute(
                "INSERT INTO catalog.source_points (source_doc_id, topic_id, point_key, ord, text, "
                "char_start, char_end, active, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, now()) "
                "ON CONFLICT (source_doc_id, point_key) DO UPDATE SET topic_id = EXCLUDED.topic_id, "
                "ord = EXCLUDED.ord, text = EXCLUDED.text, char_start = EXCLUDED.char_start, "
                "char_end = EXCLUDED.char_end, active = TRUE, updated_at = now()",
                (
                    doc_id, int(topic_id), str(point["point_key"]), int(point["ord"]),
                    str(point["text"]), int(point["char_start"]), int(point["char_end"]),
                ),
            )
        if keys:
            conn.execute(
                "UPDATE catalog.source_points SET active = FALSE, updated_at = now() "
                "WHERE source_doc_id = %s AND active AND NOT (point_key = ANY(%s::text[]))",
                (doc_id, keys),
            )
        else:
            conn.execute(
                "UPDATE catalog.source_points SET active = FALSE, updated_at = now() "
                "WHERE source_doc_id = %s AND active",
                (doc_id,),
            )
        conn.execute(
            "UPDATE catalog.source_docs SET points_checksum = %s WHERE id = %s",
            (checksum, doc_id),
        )
        synced += 1
    conn.execute(
        "UPDATE catalog.source_points sp SET active = FALSE, updated_at = now() "
        "FROM catalog.source_docs sd WHERE sp.source_doc_id = sd.id "
        "AND sd.topic_id = %s AND NOT sd.active AND sp.active",
        (int(topic_id),),
    )
    return synced


def sync_stale_topic_points(conn: Any) -> int:
    """Sync topics whose active source docs changed, are new or have no points."""
    rows = conn.execute(
        "SELECT DISTINCT sd.topic_id FROM catalog.source_docs sd "
        "WHERE (sd.active AND (sd.points_checksum = '' OR sd.points_checksum IS DISTINCT FROM sd.checksum "
        "       OR NOT EXISTS (SELECT 1 FROM catalog.source_points sp "
        "                      WHERE sp.source_doc_id = sd.id AND sp.active))) "
        "   OR (NOT sd.active AND EXISTS (SELECT 1 FROM catalog.source_points sp "
        "                                 WHERE sp.source_doc_id = sd.id AND sp.active))"
    ).fetchall()
    count = 0
    for row in rows:
        try:
            with conn.transaction():
                sync_topic_points(conn, int(row["topic_id"]))
            count += 1
        except Exception:
            continue
    return count


def coverage_points(conn: Any, topic_id: int, *, angles: Optional[int] = None,
                    topic_slug: Optional[str] = None) -> List[Dict[str, Any]]:
    """List active source points with approved-item coverage counts and formats."""
    angles = coverage_angles() if angles is None else max(1, int(angles))
    slug = topic_slug
    if slug is None:
        row = conn.execute("SELECT slug FROM catalog.topics WHERE id = %s", (int(topic_id),)).fetchone()
        slug = str((row or {}).get("slug") or "")
    cutoff = None
    import catalog_news

    if slug == catalog_news.TOPIC_SLUG:
        cutoff = catalog_news.today_iso()
    rows = conn.execute(
        "SELECT sp.id, sp.source_doc_id, sp.point_key, sp.ord, sp.text, sp.char_start, sp.char_end, "
        "COALESCE(c.cnt, 0)::int AS covered_count, COALESCE(c.formats, '[]'::jsonb) AS formats "
        "FROM catalog.source_points sp "
        "LEFT JOIN LATERAL ("
        "  SELECT count(DISTINCT i.id)::int AS cnt, "
        "         COALESCE(jsonb_agg(DISTINCT i.format), '[]'::jsonb) AS formats "
        "  FROM catalog.item_points ip JOIN catalog.items i ON i.id = ip.item_id "
        "  WHERE ip.point_id = sp.id AND i.status = 'approved' "
        "    AND (%s::text IS NULL OR i.as_of_date >= %s::date)"
        ") c ON TRUE "
        "WHERE sp.topic_id = %s AND sp.active "
        "ORDER BY sp.source_doc_id, sp.ord, sp.id",
        (cutoff, cutoff, int(topic_id)),
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        formats = item.get("formats")
        if isinstance(formats, str):
            try:
                formats = json.loads(formats)
            except Exception:
                formats = []
        if not isinstance(formats, list):
            formats = []
        item["formats"] = [str(f) for f in formats]
        item["id"] = int(item["id"])
        item["source_doc_id"] = int(item["source_doc_id"])
        item["ord"] = int(item.get("ord") or 0)
        item["covered_count"] = int(item.get("covered_count") or 0)
        item["needed"] = max(0, angles - item["covered_count"])
        out.append(item)
    return out


def _linked_exam_profiles(conn: Any, topic: Dict[str, Any]) -> List[str]:
    try:
        rows = conn.execute(
            "SELECT ex.slug, ed.profile_id AS directory_profile FROM catalog.exam_subjects es "
            "JOIN catalog.exams ex ON ex.id = es.exam_id "
            "LEFT JOIN catalog.exam_directory ed ON ed.slug = ex.slug "
            "WHERE es.subject_id = %s ORDER BY ex.ord, ex.id",
            (int(topic.get("subject_id") or 0),),
        ).fetchall()
    except Exception:
        try:
            rows = conn.execute(
                "SELECT ex.slug FROM catalog.exam_subjects es "
                "JOIN catalog.exams ex ON ex.id = es.exam_id "
                "WHERE es.subject_id = %s ORDER BY ex.ord, ex.id",
                (int(topic.get("subject_id") or 0),),
            ).fetchall()
        except Exception:
            rows = []
    out: List[str] = []
    for row in rows:
        slug = str(row.get("slug") or "")
        pid = EXAM_PROFILE_MAP.get(slug) or str(row.get("directory_profile") or "")
        try:
            import exam_blueprints

            pid = exam_blueprints.profile_for_exam(slug, pid) or pid
        except Exception:
            pass
        if pid and pid not in out:
            out.append(pid)
    return out


def _resolve_exam_profile_id(conn: Any, topic: Dict[str, Any], *, offset: int = 0,
                             preferred_exam: str = "") -> str:
    preferred = str(preferred_exam or "").strip().lower()
    if preferred:
        try:
            import exam_directory

            pid = exam_directory.profile_for_slug(conn, preferred)
            if pid:
                return pid
        except Exception:
            pid = EXAM_PROFILE_MAP.get(preferred)
            if pid:
                return pid
    profiles = _linked_exam_profiles(conn, topic)
    if not profiles:
        return "custom"
    return profiles[int(offset or 0) % len(profiles)]


def _build_coverage_chunk(doc: Dict[str, Any], points: Sequence[Dict[str, Any]]
                          ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    text = str(doc.get("text") or "")
    ordered = sorted(
        [dict(p) for p in points],
        key=lambda p: (int(p.get("char_start") or 0), int(p.get("ord") or 0), int(p.get("id") or 0)),
    )
    chunk_text = text
    chosen = ordered
    if len(text) > SOURCE_CHUNK_MAX_CHARS and ordered:
        first = ordered[0]
        first_start = int(first.get("char_start") or 0)
        first_end = int(first.get("char_end") or first_start)
        start = max(0, first_start - 300)
        end = min(len(text), start + SOURCE_CHUNK_MAX_CHARS)
        if end < first_end:
            end = min(len(text), first_end)
            start = max(0, end - SOURCE_CHUNK_MAX_CHARS)
        chunk_text = text[start:end]
        chosen = [p for p in ordered
                  if int(p.get("char_start") or 0) >= start and int(p.get("char_end") or 0) <= end]
        if not chosen:
            chosen = [first]
    if not chunk_text:
        chunk_text = text
    digest = hashlib.sha256(
        ("%s:%s" % (doc.get("slug") or doc.get("id") or "", chunk_text)).encode("utf-8")
    ).hexdigest()[:10]
    title = str(doc.get("title") or "")
    locator = {"label": title, "section": title}
    chunk = {
        "chunk_id": "cov-doc%d-%s" % (int(doc.get("id") or 0), digest),
        "text": chunk_text,
        "kind": "prose",
        "units": mcq_studio.count_units(chunk_text),
        "primary_locator": locator,
        "provenance": [{
            "unit_id": "point:%s" % str(p.get("point_key") or ""),
            "label": title,
            "locator": locator,
        } for p in chosen],
        "_doc": doc,
        "_chunk_index": 0,
    }
    return chunk, chosen


# ── Coverage planner (called inside ops_tick transaction) ────────────────────


def plan_refills(conn: Any) -> Dict[str, Any]:
    """Enqueue topic refill tasks for under-target pools that have active sources."""
    out: Dict[str, Any] = {"enabled": supply_enabled(), "created": 0, "considered": 0, "topics": []}
    if not out["enabled"]:
        return out
    per_tick = refill_per_tick()
    if per_tick <= 0:
        return out
    daily_cap = refill_daily_cap()
    if daily_cap <= 0:
        return out
    target = target_pool_size()
    active = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.agent_tasks "
        "WHERE kind = %s AND status IN ('queued', 'submitted', 'running')",
        (REFILL_KIND,),
    ).fetchone()["c"] or 0)
    slots = min(per_tick, max(0, max_active_tasks() - active))
    if slots <= 0:
        return out
    breaker_window = breaker_window_seconds()
    breaker_rows = conn.execute(
        "WITH last_ok AS ("
        "  SELECT max(updated_at) AS at FROM catalog.agent_tasks "
        "  WHERE kind = %s AND status = 'done' "
        "  AND COALESCE(result->>'saved', '') ~ '^[0-9]+$' "
        "  AND (result->>'saved')::int > 0"
        ") "
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE (t.status = 'failed' OR COALESCE(t.result->>'ok', '') = 'false') "
        "AND COALESCE(t.result->>'error_code', '') NOT IN ("
        "'no_sources', 'source_too_short', 'web_research_failed', 'web_research_unavailable')) AS failures "
        "FROM catalog.agent_tasks t CROSS JOIN last_ok "
        "WHERE t.kind = %s AND t.updated_at >= now() - make_interval(secs => %s) "
        "AND (last_ok.at IS NULL OR t.updated_at > last_ok.at)",
        (REFILL_KIND, REFILL_KIND, breaker_window),
    ).fetchone()
    breaker_total = int((breaker_rows or {}).get("total") or 0)
    breaker_failures = int((breaker_rows or {}).get("failures") or 0)
    if breaker_failures >= breaker_failure_threshold() and breaker_failures * 2 >= max(1, breaker_total):
        out["paused"] = "provider_unhealthy"
        out["recent_failures"] = breaker_failures
        out["recent_total"] = breaker_total
        return out
    created_today = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.agent_tasks "
        "WHERE kind = %s AND created_at >= date_trunc('day', now())",
        (REFILL_KIND,),
    ).fetchone()["c"] or 0)
    slots = min(slots, max(0, daily_cap - created_today))
    if slots <= 0:
        return out

    import catalog_news

    today = catalog_news.today_iso()
    exhaustive = coverage_enabled()
    angles = coverage_angles()
    out["coverage"] = exhaustive
    out["angles"] = angles
    web_enabled = web_research_enabled()
    out["web_research"] = web_enabled
    if exhaustive:
        sync_stale_topic_points(conn)
        rows = conn.execute(
            """
            WITH point_counts AS (
                SELECT sp.topic_id, sp.id AS point_id,
                       count(DISTINCT i.id) FILTER (
                           WHERE i.status = 'approved'
                           AND (t.slug <> %s OR i.as_of_date >= %s::date)
                       )::int AS n
                FROM catalog.source_points sp
                JOIN catalog.topics t ON t.id = sp.topic_id
                LEFT JOIN catalog.item_points ip ON ip.point_id = sp.id
                LEFT JOIN catalog.items i ON i.id = ip.item_id
                WHERE sp.active
                GROUP BY sp.topic_id, sp.id, t.slug
            ), per_topic AS (
                SELECT topic_id, count(*)::int AS total,
                       count(*) FILTER (WHERE n >= %s)::int AS covered
                FROM point_counts GROUP BY topic_id
            ), approved AS (
                SELECT i.topic_id,
                       count(*) FILTER (
                           WHERE i.status = 'approved' AND i.format = 'single_best'
                           AND (t.slug <> %s OR i.as_of_date >= %s::date)
                       )::int AS approved
                FROM catalog.items i
                JOIN catalog.topics t ON t.id = i.topic_id
                GROUP BY i.topic_id
            ), pool AS (
                SELECT t.id, t.slug, t.title, t.subject_id,
                       COALESCE(pt.total, 0)::int AS points_total,
                       COALESCE(pt.covered, 0)::int AS points_covered,
                       COALESCE(ap.approved, 0)::int AS approved,
                       EXISTS (
                           SELECT 1 FROM catalog.source_docs sd
                           WHERE sd.topic_id = t.id AND sd.active
                       ) AS has_source
                FROM catalog.topics t
                LEFT JOIN per_topic pt ON pt.topic_id = t.id
                LEFT JOIN approved ap ON ap.topic_id = t.id
                WHERE t.status = 'active'
            )
            SELECT * FROM pool
            WHERE (has_source OR %s) AND (
                (points_total > 0 AND points_covered < points_total)
                OR (points_total = 0 AND approved < %s)
            )
            ORDER BY CASE WHEN has_source THEN 0 ELSE 1 END,
                     CASE WHEN points_total > 0
                          THEN points_covered::float / points_total ELSE 1 END ASC, id ASC
            LIMIT 500
            """,
            (catalog_news.TOPIC_SLUG, today, angles, catalog_news.TOPIC_SLUG, today,
             web_enabled, target),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            WITH pool AS (
                SELECT t.id, t.slug, t.title, t.subject_id,
                       count(i.id) FILTER (
                           WHERE i.status = 'approved' AND i.format = 'single_best'
                           AND (t.slug <> %s OR i.as_of_date >= %s::date)
                       )::int AS approved,
                       EXISTS (
                           SELECT 1 FROM catalog.source_docs sd
                           WHERE sd.topic_id = t.id AND sd.active
                       ) AS has_source
                FROM catalog.topics t
                LEFT JOIN catalog.items i ON i.topic_id = t.id
                WHERE t.status = 'active'
                GROUP BY t.id, t.slug, t.title, t.subject_id
            )
            SELECT * FROM pool
            WHERE (has_source OR %s) AND approved < %s
            ORDER BY CASE WHEN has_source THEN 0 ELSE 1 END, approved ASC, id ASC
            LIMIT 500
            """,
            (catalog_news.TOPIC_SLUG, today, web_enabled, target),
        ).fetchall()
    out["considered"] = len(rows)
    if web_enabled:
        source_rows = [r for r in rows if r.get("has_source")]
        research_rows = [r for r in rows if not r.get("has_source")]
        if research_rows:
            # Interleave research-needed topics with sourced topics so missing
            # content gets a guaranteed share of the per-tick slots instead of
            # starving behind every sourced topic.
            ordered: List[Dict[str, Any]] = []
            si = ri = 0
            while si < len(source_rows) or ri < len(research_rows):
                if ri < len(research_rows):
                    ordered.append(research_rows[ri])
                    ri += 1
                if si < len(source_rows):
                    ordered.append(source_rows[si])
                    si += 1
            rows = ordered
    cooldown = cooldown_seconds()
    for row in rows:
        if slots <= 0:
            break
        tid = int(row["id"])
        dedupe_key = "refill:topic:%d" % tid
        existing = conn.execute(
            "SELECT id, status FROM catalog.agent_tasks WHERE dedupe_key = %s "
            "AND status IN ('queued', 'submitted', 'running') LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        if existing:
            continue
        recent = conn.execute(
            "SELECT status, result, updated_at, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
            "FROM catalog.agent_tasks WHERE dedupe_key = %s ORDER BY id DESC LIMIT 5",
            (dedupe_key,),
        ).fetchall()
        if recent:
            last = recent[0]
            last_status = str(last.get("status") or "")
            result = last.get("result") if isinstance(last.get("result"), dict) else {}
            saved = int(result.get("saved") or 0)
            error_code = str(result.get("error_code") or "")
            try:
                age_sec = float(last.get("age_sec") or 0.0)
            except (TypeError, ValueError):
                age_sec = 0.0
            no_progress_streak = 0
            for prev in recent:
                prev_status = str(prev.get("status") or "")
                prev_result = prev.get("result") if isinstance(prev.get("result"), dict) else {}
                prev_code = str(prev_result.get("error_code") or "")
                if prev_status == "done" and int(prev_result.get("saved") or 0) == 0:
                    no_progress_streak += 1
                    continue
                if prev_status == "failed" and prev_code in (
                    "no_sources", "source_too_short", "web_research_failed",
                    "web_research_unavailable",
                ):
                    no_progress_streak += 1
                    continue
                break
            missing_source = last_status == "failed" and error_code in ("no_sources", "source_too_short")
            web_failed = last_status == "failed" and error_code in (
                "web_research_failed", "web_research_unavailable",
            )
            zero_progress = last_status == "done" and saved == 0
            if missing_source or web_failed or zero_progress:
                newer = conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM catalog.source_docs sd "
                    "WHERE sd.topic_id = %s AND sd.active AND sd.updated_at > %s) AS newer",
                    (tid, last.get("updated_at")),
                ).fetchone()
                has_newer = bool(newer and newer.get("newer"))
                if not has_newer:
                    if web_enabled and (missing_source or web_failed):
                        # Web research gets a fresh attempt after the cooldown window.
                        if age_sec < cooldown:
                            continue
                    elif missing_source or no_progress_streak >= 3 or age_sec < cooldown:
                        continue
            elif last_status == "failed" and age_sec < cooldown:
                continue
        try:
            import catalog_ops

            task_target = {
                "scope": {
                    "kind": "topic",
                    "topic_id": tid,
                    "title": row["title"],
                    "subject_id": int(row["subject_id"]),
                },
                "reason": "coverage",
                "topic_id": tid,
                "requested": refill_batch(),
            }
            if exhaustive:
                try:
                    task_target["points_total"] = int(row.get("points_total") or 0)
                    task_target["points_covered"] = int(row.get("points_covered") or 0)
                except (TypeError, ValueError, AttributeError):
                    pass
                task_target["angles"] = angles
            catalog_ops.enqueue_task(
                kind=REFILL_KIND,
                target=task_target,
                priority=40,
                dedupe_key=dedupe_key,
                conn=conn,
            )
            slots -= 1
            out["created"] += 1
            out["topics"].append(tid)
        except Exception:
            continue
    return out


# ── Source library helpers ──────────────────────────────────────────────────


def _split_text(text: str, max_chars: int = SOURCE_CHUNK_MAX_CHARS) -> List[str]:
    clean = str(text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]
    chunks: List[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            words = para.split()
            line = ""
            for word in words:
                if line and len(line) + 1 + len(word) > max_chars:
                    chunks.append(line)
                    line = word
                else:
                    line = (line + " " + word).strip()
            if line:
                chunks.append(line)
            continue
        candidate = (buf + "\n\n" + para).strip() if buf else para
        if len(candidate) > max_chars:
            if buf:
                chunks.append(buf)
            buf = para
        else:
            buf = candidate
    if buf:
        chunks.append(buf)
    return chunks


def _doc_chunks(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    pieces = _split_text(str(doc.get("text") or ""))
    for idx, piece in enumerate(pieces):
        sha = hashlib.sha256(piece.encode("utf-8")).hexdigest()[:10]
        chunk_id = "doc%d-c%d-%s" % (int(doc["id"]), idx, sha)
        locator = {"label": doc.get("title") or "", "section": doc.get("title") or ""}
        out.append({
            "chunk_id": chunk_id,
            "text": piece,
            "kind": "prose",
            "units": mcq_studio.count_units(piece),
            "primary_locator": locator,
            "provenance": [{
                "unit_id": "source:%s:%d" % (doc.get("slug") or doc["id"], idx),
                "label": doc.get("title") or "",
                "locator": locator,
            }],
            "_doc": doc,
            "_chunk_index": idx,
        })
    return out


def _pick_chunk(chunks: Sequence[Dict[str, Any]], usage: Dict[str, int], task_id: int) -> Optional[Dict[str, Any]]:
    if not chunks:
        return None
    def sort_key(chunk: Dict[str, Any]) -> Tuple[int, str]:
        cid = str(chunk.get("chunk_id") or "")
        digest = hashlib.sha256(("%s:%s" % (task_id, cid)).encode("utf-8")).hexdigest()
        return (int(usage.get(cid, 0)), digest)
    return sorted(chunks, key=sort_key)[0]


# ── Topic resolution / profile ──────────────────────────────────────────────


def _resolve_topic(conn: Any, scope: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    kind = str(scope.get("kind") or "").strip().lower()
    if kind == "topic":
        tid = scope.get("topic_id")
        try:
            tid_i = int(tid) if tid is not None else 0
        except (TypeError, ValueError):
            tid_i = 0
        if tid_i > 0:
            row = conn.execute(
                "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
                "FROM catalog.topics t WHERE t.id = %s", (tid_i,),
            ).fetchone()
            if row and row.get("status") == "active":
                return dict(row)
        slug = str(scope.get("slug") or scope.get("topic_slug") or "").strip()
        if slug:
            row = conn.execute(
                "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
                "FROM catalog.topics t WHERE t.slug = %s", (slug,),
            ).fetchone()
            if row and row.get("status") == "active":
                return dict(row)
        return None

    where = [
        "t.status = 'active'",
        "EXISTS (SELECT 1 FROM catalog.source_docs sd WHERE sd.topic_id = t.id AND sd.active)",
    ]
    params: List[Any] = []
    if kind == "subject":
        try:
            sid = int(scope.get("subject_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        if sid > 0:
            where.append("t.subject_id = %s")
            params.append(sid)
    elif kind == "exam":
        slug = str(scope.get("exam_slug") or "").strip()
        if slug:
            where.append(
                "t.subject_id IN (SELECT es.subject_id FROM catalog.exam_subjects es "
                "JOIN catalog.exams ex ON ex.id = es.exam_id WHERE ex.slug = %s)"
            )
            params.append(slug)
    elif kind == "current_affairs":
        where.append("s.slug = 'current-affairs'")
    row = conn.execute(
        "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status, "
        "count(i.id) FILTER (WHERE i.status = 'approved')::int AS approved "
        "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
        "LEFT JOIN catalog.items i ON i.topic_id = t.id "
        "WHERE " + " AND ".join(where) + " "
        "GROUP BY t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
        "ORDER BY approved ASC, t.id ASC LIMIT 1",
        tuple(params),
    ).fetchone()
    return dict(row) if row else None


def _load_source_docs(conn: Any, topic_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, slug, title, text, source_label, source_url, license, checksum, metadata "
        "FROM catalog.source_docs WHERE topic_id = %s AND active ORDER BY id",
        (int(topic_id),),
    ).fetchall()
    return [dict(r) for r in rows]


def _catalog_profile(topic: Dict[str, Any], profile_id: Optional[str] = None,
                     exam_slug: str = "") -> Dict[str, Any]:
    import exam_profiles

    if profile_id:
        base = exam_profiles.load_profile(profile_id)
        prof = dict(base)
        prof["label"] = "%s - catalog coverage" % str(prof.get("label") or prof.get("id") or "exam")
        prof["words_per_mcq"] = _env_int("ZIVO_CATALOG_WORDS_PER_MCQ", DEFAULT_WORDS_PER_MCQ, 30, 600)
        prof["min_quality"] = max(
            int(base.get("min_quality") or 45),
            _env_int("ZIVO_CATALOG_MIN_QUALITY", DEFAULT_MIN_QUALITY, 0, 100),
        )
        directives = [str(d) for d in (base.get("directives") or []) if str(d).strip()]
        extra = [
            "Cover every assigned source point with exactly one exam-style item and quote the point verbatim.",
            "Every item must be complete without the source: embed all facts, statements, lists, passages, "
            "tables and data inside the stem and never mention the source, passage, book, chapter or extract "
            "in stems, options or explanations.",
        ]
        for item in extra:
            if item not in directives and len(directives) < 8:
                directives.append(item)
        prof["directives"] = directives[:8]
    else:
        base = exam_profiles.load_profile("custom")
        prof = dict(base)
        prof["id"] = "catalog-supply"
        prof["label"] = "Zivo MCQ Machine"
        prof["words_per_mcq"] = _env_int("ZIVO_CATALOG_WORDS_PER_MCQ", DEFAULT_WORDS_PER_MCQ, 30, 600)
        prof["grounding"] = "S"
        prof["formats"] = {"single_best": 1.0}
        prof["cognitive"] = dict(base.get("cognitive") or {})
        prof["difficulty"] = dict(base.get("difficulty") or {})
        prof["min_quality"] = max(
            int(base.get("min_quality") or 45),
            _env_int("ZIVO_CATALOG_MIN_QUALITY", DEFAULT_MIN_QUALITY, 0, 100),
        )
        directives = [str(d) for d in (base.get("directives") or []) if str(d).strip()]
        extra = [
            "Write only single_best questions with exactly four options; return one clearly correct answer.",
            "Every question must be answerable from the source chunk alone; quote the source verbatim.",
            "Every question must be complete without the source: embed all facts, statements, lists, passages, "
            "tables and data inside the stem and never mention the source, passage, book, chapter or extract "
            "in stems, options or explanations.",
        ]
        for item in extra:
            if item not in directives:
                directives.append(item)
        prof["directives"] = directives[:8]
    if exam_slug:
        try:
            import exam_blueprints

            prof = exam_blueprints.apply_to_profile(prof, exam_slug)
        except Exception:
            pass
    digest_payload = {k: v for k, v in prof.items() if k != "digest"}
    prof["digest"] = hashlib.sha256(
        json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return prof


def _content_tokens(text: Any) -> set:
    words = re.findall(r"[a-z0-9]+", str(text or "").casefold())
    return {w for w in words if len(w) >= 2}


_EXPLANATION_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_EXPLANATION_STOPWORDS = frozenset((
    "the", "a", "an", "and", "or", "but", "for", "nor", "so", "yet", "of", "to",
    "in", "on", "at", "by", "as", "is", "are", "was", "were", "be", "been",
    "being", "that", "this", "these", "those", "it", "its", "they", "them",
    "their", "there", "which", "what", "when", "where", "how", "who", "whom",
    "whose", "with", "from", "into", "onto", "over", "under", "about", "above",
    "below", "between", "during", "through", "before", "after", "than", "then",
    "not", "no", "yes", "only", "just", "also", "too", "even", "very", "more",
    "most", "some", "such", "any", "all", "each", "both", "either", "neither",
    "can", "could", "may", "might", "will", "would", "shall", "should", "do",
    "does", "did", "has", "have", "had", "having", "if", "because", "since",
    "while", "whereas", "option", "options", "choice", "choices", "answer",
    "correct", "incorrect", "statement", "statements", "following",
))
_EXPLANATION_FRAGMENT_RE = re.compile(
    r"^(?:and|but|or|while|whereas|yet|so|as|which|who|whom|whose|where|when|"
    r"that|because|if|unless|although|though|after|before|during|until|since|"
    r"nor|then|than)\b",
    re.I,
)


def _explanation_stem(word: str) -> str:
    value = str(word or "").casefold()
    for _pass in range(2):
        if len(value) <= 4:
            break
        before = value
        if value.endswith("ies") and len(value) > 5:
            value = value[:-3] + "y"
        elif value.endswith("ing") and len(value) > 5:
            value = value[:-3]
        elif value.endswith("ed") and len(value) > 4:
            value = value[:-2]
        elif value.endswith("ion") and len(value) > 5:
            value = value[:-3]
        elif value.endswith("es") and len(value) > 4:
            value = value[:-2]
        elif value.endswith("s") and not value.endswith(("ss", "us", "is")) and len(value) > 3:
            value = value[:-1]
        if len(value) > 4 and value.endswith("e"):
            value = value[:-1]
        if value == before:
            break
    return value


_EXPLANATION_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "100",
}


def _explanation_token(value: str) -> set:
    low = str(value or "").casefold()
    out = {_explanation_stem(low)}
    mapped = _EXPLANATION_NUMBER_WORDS.get(low)
    if mapped:
        out.add(mapped)
    return out


def _explanation_raw_tokens(text: Any) -> set:
    out: set = set()
    for word in _EXPLANATION_WORD_RE.findall(str(text or "")):
        out |= _explanation_token(word)
    return out


def _explanation_tokens(text: Any) -> set:
    out: set = set()
    for word in _EXPLANATION_WORD_RE.findall(str(text or "")):
        low = word.casefold()
        if low in _EXPLANATION_STOPWORDS and not (len(word) > 1 and word.isupper()):
            continue
        out |= _explanation_token(word)
    return out


def _explanation_option_tokens(text: Any) -> set:
    out: set = set()
    for word in _EXPLANATION_WORD_RE.findall(str(text or "")):
        low = word.casefold()
        if low in _EXPLANATION_STOPWORDS and not (len(word) > 1 and word.isupper()):
            continue
        out |= _explanation_token(word)
    if out:
        return out
    return _explanation_raw_tokens(text)


def _explanation_fragment(text: Any) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return True
    word = raw.split()[0]
    if word.isupper() and len(word) > 1:
        return False
    return bool(_EXPLANATION_FRAGMENT_RE.match(raw))


def _explanation_capitalize(part: str) -> str:
    value = re.sub(r"\s+", " ", str(part or "")).strip(" ,;:")
    if not value:
        return ""
    if value[0].islower():
        value = value[0].upper() + value[1:]
    if not re.search(r"[.!?]$", value):
        value += "."
    if len(value) > 600:
        return ""
    return value


def _explanation_candidates(core: str, options: Sequence[str] = ()) -> List[str]:
    candidates: List[str] = []
    phrase_options = sorted(
        {str(o).strip() for o in options if str(o).strip() and ("," in str(o) or ";" in str(o))},
        key=len, reverse=True,
    )

    def protect(text: str) -> str:
        out = text
        for phrase in phrase_options:
            out = re.sub(
                re.escape(phrase),
                lambda m: m.group(0).replace(",", "\x1f").replace(";", "\x1e"),
                out, flags=re.I,
            )
        return out

    def restore(text: str) -> str:
        return text.replace("\x1f", ",").replace("\x1e", ";")

    def add(part: str) -> None:
        value = _explanation_capitalize(restore(part))
        if value and len(value.split()) >= 3:
            candidates.append(value)

    for sentence in mcq_eval.split_sentences(core):
        sentence = sentence.strip()
        if not sentence:
            continue
        add(sentence)
        safe = protect(sentence)
        for semi in re.split(r";\s+", safe):
            semi = semi.strip()
            if semi and semi != safe:
                add(semi)
        comma_parts = [p.strip() for p in re.split(r",\s+", safe) if p.strip()]
        if len(comma_parts) > 1:
            for part in comma_parts:
                cleaned = re.sub(
                    r"^(?:and|but|or|while|whereas|yet|so|then)\s+", "", part, flags=re.I,
                )
                if cleaned and cleaned != safe:
                    add(cleaned)
    seen: set = set()
    out: List[str] = []
    for candidate in candidates:
        key = re.sub(r"[^a-z0-9]+", " ", candidate.casefold()).strip()
        if key and key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def _explanation_note_ok(note: str, option: str, correct: bool) -> bool:
    return mcq_eval.option_note_issue(note, option, correct=correct) is None


def _safe_option_phrase(option: Any) -> str:
    text = re.sub(
        r"\boptions?\s+(?:[A-E]|[0-9])\b", "choice", str(option or ""), flags=re.I,
    )
    return re.sub(r"\s+", " ", text).strip(" ,;:")


def _join_phrases(values: Sequence[Any], conjunction: str = "and") -> str:
    parts = [str(v) for v in values]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0] + " " + conjunction + " " + parts[1]
    return ", ".join(parts[:-1]) + ", " + conjunction + " " + parts[-1]


def _statement_total(stem: Any, options: Sequence[str]) -> int:
    numbered = {
        int(m.group(1)) for m in re.finditer(
            r"(?:^|\s)\(?([1-6])[.)]\s+\S", str(stem or ""),
        )
    }
    if numbered:
        return max(numbered)
    found = set()
    for option in options:
        for num in re.findall(r"\b([1-6])\b", str(option or "")):
            found.add(int(num))
    return max(found) if found else 0


_COUNT_WORDS = {
    "zero": 0, "none": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6,
}


def _parse_statement_choice(text: Any, total: int) -> Tuple[Optional[str], Any]:
    low = re.sub(r"\s+", " ", str(text or "").casefold()).strip()
    if not low:
        return None, None
    nums = sorted({int(n) for n in re.findall(r"\b([1-6])\b", low)})
    if nums:
        if "neither" in low:
            return "set", frozenset()
        if re.search(r"\ball\b", low):
            return "count", int(total or max(nums))
        return "set", frozenset(nums)
    if re.search(r"\bnone\b", low):
        return "count", 0
    match = re.search(r"\b(zero|none|one|two|three|four|five|six)\b", low)
    if re.search(r"\ball\b", low):
        if total:
            return "count", int(total)
        if match:
            return "count", int(_COUNT_WORDS[match.group(1)])
        return "count", 0
    if "both" in low:
        return "count", 2
    if match:
        return "count", int(_COUNT_WORDS[match.group(1)])
    return None, None


def _statement_note_for_choice(text: str, correct_text: str, total: int,
                               is_correct: bool) -> Optional[str]:
    ckind, cval = _parse_statement_choice(correct_text, total)
    okind, oval = _parse_statement_choice(text, total)
    if ckind is None or okind is None:
        return None
    if ckind == "set":
        correct_set = set(cval)
        correct_n = len(correct_set)
        if okind == "set":
            option_set = set(oval)
            if option_set == correct_set:
                correct_list = _join_phrases(sorted(correct_set))
                false_set = sorted(set(range(1, total + 1)) - correct_set) if total else []
                if len(correct_set) == 1:
                    body = "Statement %s is correct" % correct_list
                else:
                    body = "Statements %s are correct" % correct_list
                if false_set:
                    if len(false_set) == 1:
                        body += ", while statement %s is not." % _join_phrases(false_set)
                    else:
                        body += ", while statements %s are not." % _join_phrases(false_set)
                else:
                    body += "."
                return "Correct - " + body
            includes = sorted(option_set - correct_set)
            omits = sorted(correct_set - option_set)
            clauses = []
            if includes:
                clauses.append("includes statement%s %s, which %s not correct" % (
                    "s" if len(includes) != 1 else "", _join_phrases(includes),
                    "are" if len(includes) != 1 else "is",
                ))
            if omits:
                clauses.append("omits statement%s %s, which %s correct" % (
                    "s" if len(omits) != 1 else "", _join_phrases(omits),
                    "are" if len(omits) != 1 else "is",
                ))
            if not clauses:
                return None
            return "Incorrect - " + ", and ".join(clauses) + "."
        opt_count = int(oval)
        if opt_count == correct_n:
            return "Correct - exactly %d statement%s %s correct." % (
                correct_n, "s" if correct_n != 1 else "", "are" if correct_n != 1 else "is",
            )
        return "Incorrect - exactly %d statement%s %s correct, not %d." % (
            correct_n, "s" if correct_n != 1 else "", "are" if correct_n != 1 else "is",
            opt_count,
        )
    correct_n = int(cval)
    if okind == "count":
        opt_count = int(oval)
        if opt_count == correct_n:
            return "Correct - exactly %d statement%s %s correct." % (
                correct_n, "s" if correct_n != 1 else "", "are" if correct_n != 1 else "is",
            )
        return "Incorrect - exactly %d statement%s %s correct, not %d." % (
            correct_n, "s" if correct_n != 1 else "", "are" if correct_n != 1 else "is",
            opt_count,
        )
    return "Incorrect - this combination does not contain exactly %d correct statement%s." % (
        correct_n, "s" if correct_n != 1 else "",
    )


def _statement_option_notes(stem: str, options: Sequence[str], answer: Any) -> Optional[List[str]]:
    total = _statement_total(stem, options)
    correct_idx = set(mcq_formats.answer_indices(answer))
    if len(correct_idx) != 1:
        return None
    correct_i = next(iter(correct_idx))
    if not 0 <= correct_i < len(options):
        return None
    if _parse_statement_choice(options[correct_i], total)[0] is None:
        return None
    notes: List[str] = []
    for idx, option in enumerate(options):
        note = _statement_note_for_choice(
            str(option), str(options[correct_i]), total, idx == correct_i,
        )
        if not note:
            if idx == correct_i:
                return None
            note = (
                "Incorrect - %s is not one of the numbered statement combinations and is "
                "not supported by the explanation." % _safe_option_phrase(option)
            )
        if not _explanation_note_ok(note, str(option), idx == correct_i):
            return None
        notes.append(note)
    if len({re.sub(r"[^a-z0-9]+", " ", mcq_eval.note_body(n).casefold()) for n in notes}) != len(notes):
        return None
    return notes


def _parse_match_code(text: Any) -> Optional[Dict[str, int]]:
    raw = str(text or "")
    pairs: Dict[str, int] = {}
    for match in re.finditer(r"\b([A-Za-z])\s*[-:=]\s*(\d+)\b", raw):
        pairs[match.group(1).upper()] = int(match.group(2))
    if not pairs:
        for match in re.finditer(r"\b(\d+)\s*[-:=]\s*([A-Za-z])\b", raw):
            pairs[match.group(2).upper()] = int(match.group(1))
    return pairs or None


def _match_list_option_notes(options: Sequence[str], answer: Any) -> Optional[List[str]]:
    correct_idx = set(mcq_formats.answer_indices(answer))
    if len(correct_idx) != 1:
        return None
    correct_i = next(iter(correct_idx))
    if not 0 <= correct_i < len(options):
        return None
    parsed = [_parse_match_code(o) for o in options]
    if any(not p for p in parsed):
        return None
    correct_map = parsed[correct_i]
    if not correct_map:
        return None
    notes: List[str] = []
    keys = sorted(correct_map.keys())
    for idx, (option, mapping) in enumerate(zip(options, parsed)):
        assert mapping is not None
        if idx == correct_i:
            matches = ["%s matches %d" % (key, correct_map[key]) for key in keys]
            note = "Correct - " + _join_phrases(matches) + "."
        else:
            diffs = []
            for key in keys:
                got = mapping.get(key)
                want = correct_map[key]
                if got != want:
                    if got is None:
                        diffs.append("%s is left unmatched instead of %d" % (key, want))
                    else:
                        diffs.append("%s is matched with %d instead of %d" % (key, got, want))
            if not diffs:
                return None
            note = "Incorrect - " + _join_phrases(diffs) + "."
        if not _explanation_note_ok(note, str(option), idx == correct_i):
            return None
        notes.append(note)
    return notes


_ASSERTION_CLAIMS = {
    "both_true_explanation": "both A and R are true, and R correctly explains A",
    "both_true_not_explanation": "both A and R are true, but R does not explain A",
    "a_true_r_false": "A is true while R is false",
    "a_false_r_true": "A is false while R is true",
    "unknown": "the truth of A and R cannot be settled from the facts",
}


def _parse_assertion_choice(text: Any) -> Optional[str]:
    low = re.sub(r"\s+", " ", str(text or "").casefold()).strip()
    if not low:
        return None
    if "not known" in low or "cannot be determined" in low or "unknown" in low:
        return "unknown"
    if re.search(r"\ba\b.{0,30}\bfalse\b", low) and re.search(r"\br\b.{0,30}\btrue\b", low):
        return "a_false_r_true"
    if re.search(r"\ba\b.{0,30}\btrue\b", low) and re.search(r"\br\b.{0,30}\bfalse\b", low):
        return "a_true_r_false"
    if re.search(r"\bboth\b", low) and re.search(r"\btrue\b", low):
        if re.search(r"\bnot\b.{0,60}\bcorrect explanation\b", low) or "not the correct explanation" in low:
            return "both_true_not_explanation"
        if "correct explanation" in low:
            return "both_true_explanation"
    return None


def _assertion_reason_option_notes(options: Sequence[str], answer: Any) -> Optional[List[str]]:
    correct_idx = set(mcq_formats.answer_indices(answer))
    if len(correct_idx) != 1:
        return None
    correct_i = next(iter(correct_idx))
    if not 0 <= correct_i < len(options):
        return None
    cats = [_parse_assertion_choice(o) for o in options]
    if any(not c for c in cats) or not cats[correct_i]:
        return None
    correct_cat = str(cats[correct_i])
    correct_claim = _ASSERTION_CLAIMS.get(correct_cat)
    if not correct_claim:
        return None
    notes: List[str] = []
    for idx, (option, cat) in enumerate(zip(options, cats)):
        if idx == correct_i:
            note = "Correct - %s." % correct_claim
        else:
            claim = _ASSERTION_CLAIMS.get(str(cat), "this combination is not supported")
            note = "Incorrect - this combination claims that %s; in fact %s." % (
                claim, correct_claim,
            )
        if not _explanation_note_ok(note, str(option), idx == correct_i):
            return None
        notes.append(note)
    return notes


def _parse_ordering(text: Any) -> Optional[List[str]]:
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return None
    compact = re.sub(r"[\s,;/\-\u2012-\u2015>\u2192]+", "", raw)
    if re.fullmatch(r"\d{3,8}", compact):
        return list(compact) if len(set(compact)) == len(compact) else None
    if re.fullmatch(r"[A-Za-z]{3,8}", compact) and len(set(compact.upper())) == len(compact):
        return list(compact.upper())
    parts = [
        p.strip(" .")
        for p in re.split(r"\s*(?:->|\u2192|>|\bthen\b|,|;|/|\-)\s*", raw, flags=re.I)
        if p.strip(" .")
    ]
    if 3 <= len(parts) <= 8 and len({p.casefold() for p in parts}) == len(parts):
        return parts
    return None


def _ordering_option_notes(options: Sequence[str], answer: Any) -> Optional[List[str]]:
    correct_idx = set(mcq_formats.answer_indices(answer))
    if len(correct_idx) != 1:
        return None
    correct_i = next(iter(correct_idx))
    if not 0 <= correct_i < len(options):
        return None
    seqs = [_parse_ordering(o) for o in options]
    if any(not seq for seq in seqs):
        return None
    correct_seq = list(seqs[correct_i] or [])
    if len(correct_seq) < 3:
        return None
    notes: List[str] = []
    for idx, (option, seq) in enumerate(zip(options, seqs)):
        cur = list(seq or [])
        if idx == correct_i:
            note = "Correct - the order %s is the required sequence." % ", ".join(correct_seq)
        else:
            pos = next((i for i in range(min(len(cur), len(correct_seq))) if cur[i] != correct_seq[i]), None)
            if pos is None:
                return None
            note = "Incorrect - the order %s puts %s in position %d, where %s belongs." % (
                ", ".join(cur), cur[pos], pos + 1, correct_seq[pos],
            )
        if not _explanation_note_ok(note, str(option), idx == correct_i):
            return None
        notes.append(note)
    if len({re.sub(r"[^a-z0-9]+", " ", mcq_eval.note_body(n).casefold()) for n in notes}) != len(notes):
        return None
    return notes


_ERROR_PART_RE = re.compile(r"^\s*(?:part\s*)?\(?([0-9A-E])\)?[.)]?\s*$", re.I)


def _error_spotting_option_notes(options: Sequence[str], answer: Any) -> Optional[List[str]]:
    correct_idx = set(mcq_formats.answer_indices(answer))
    if len(correct_idx) != 1:
        return None
    correct_i = next(iter(correct_idx))
    if not 0 <= correct_i < len(options):
        return None
    labels = []
    for option in options:
        match = _ERROR_PART_RE.match(str(option))
        if not match:
            return None
        labels.append(match.group(1).upper())
    notes: List[str] = []
    for idx, (option, label) in enumerate(zip(options, labels)):
        if idx == correct_i:
            note = "Correct - part %s contains the error, while the other parts are correct." % label
        else:
            note = "Incorrect - part %s is grammatically and factually correct in this sentence." % label
        if not _explanation_note_ok(note, str(option), idx == correct_i):
            return None
        notes.append(note)
    return notes


def _takeaway_from_core(core: str, sentences: Sequence[str]) -> str:
    if not sentences:
        return _narrow(core, 240)
    def usable(sentence: str) -> bool:
        return 4 <= len(sentence.split()) and len(sentence) <= 480
    conclusion_markers = re.compile(
        r"\b(?:therefore|thus|hence|correct answer|correct combination|is the answer|"
        r"best explains|in conclusion|overall)\b",
        re.I,
    )
    for sentence in reversed(list(sentences)):
        if usable(sentence) and conclusion_markers.search(sentence):
            return sentence.strip()
    for sentence in list(sentences):
        if usable(sentence):
            return sentence.strip()
    return _narrow(core, 240)


def _option_phrase_match(option: Any, text: str) -> bool:
    raw = re.sub(r"\s+", " ", str(option or "")).strip()
    if not raw:
        return False
    alnum = re.findall(r"[A-Za-z0-9]", raw)
    if len(alnum) <= 2 or raw.isdigit():
        flags = 0 if (len(raw) == 1 and raw.isupper()) else re.I
        return bool(re.search(
            r"(?<![A-Za-z0-9])" + re.escape(raw) + r"(?![A-Za-z0-9])",
            str(text or ""), flags,
        ))
    return raw.casefold() in str(text or "").casefold()


def _generic_option_notes(core: str, options: Sequence[str], answer: Any,
                          fmt: str) -> List[str]:
    correct_indices = set(mcq_formats.answer_indices(answer))
    option_texts = [str(o) for o in options]
    option_tokens: List[set] = []
    for option in option_texts:
        tokens = _explanation_tokens(option)
        option_tokens.append(tokens or _explanation_raw_tokens(option))
    units = _explanation_candidates(core, option_texts)
    if not units:
        return ["" for _ in option_texts]
    unit_tokens = [_explanation_tokens(u) or _explanation_raw_tokens(u) for u in units]
    phrase_hits = [
        [_option_phrase_match(option, unit) for option in option_texts]
        for unit in units
    ]
    pairs: List[Tuple[float, int, int]] = []
    for oi, opt_tokens in enumerate(option_tokens):
        if not opt_tokens:
            continue
        correct = oi in correct_indices
        for ui, unit in enumerate(units):
            u_tokens = unit_tokens[ui]
            shared = len(opt_tokens & u_tokens)
            hits = phrase_hits[ui]
            exact = bool(hits[oi])
            if shared <= 0 and not exact:
                continue
            if any(hits[k] for k in range(len(option_texts)) if k != oi) and not exact:
                continue
            prefix = "Correct - " if correct else "Incorrect - "
            note = prefix + unit
            if not _explanation_note_ok(note, option_texts[oi], correct):
                continue
            other_shared = max(
                (len(option_tokens[k] & u_tokens) for k in range(len(option_tokens)) if k != oi),
                default=0,
            )
            if other_shared > shared:
                continue
            coverage = shared / float(max(1, len(opt_tokens)))
            precision = shared / float(max(1, len(u_tokens)))
            text_bonus = 4.0 if exact else 0.0
            other_hits = sum(1 for k in range(len(option_texts)) if k != oi and hits[k])
            cue_bonus = 0.0
            if correct and re.search(r"\b(?:is correct|are correct|correct pair|correct answer|gives?)\b", unit, re.I):
                cue_bonus = 1.0
            if (not correct) and re.search(
                r"\b(?:fails?|wrong|incorrect|not|instead|rather|ignores?|confus\w*|"
                r"rejects?|contradict\w*|excluded?|does not|do not|cannot|overcount\w*)\b",
                unit, re.I,
            ):
                cue_bonus = 1.0
            score = (
                shared * 2.0 + coverage * 2.0 + precision * 1.5 + text_bonus
                + cue_bonus - other_hits * 1.5
            )
            pairs.append((score, oi, ui))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))
    assigned: Dict[int, int] = {}
    used_units: set = set()
    used_bodies: set = set()
    for _score, oi, ui in pairs:
        if oi in assigned or ui in used_units:
            continue
        correct = oi in correct_indices
        note = ("Correct - " if correct else "Incorrect - ") + units[ui]
        body_key = re.sub(r"[^a-z0-9]+", " ", mcq_eval.note_body(note).casefold()).strip()
        if not body_key or body_key in used_bodies:
            continue
        assigned[oi] = ui
        used_units.add(ui)
        used_bodies.add(body_key)
    notes: List[str] = []
    for oi, option in enumerate(option_texts):
        ui = assigned.get(oi)
        correct = oi in correct_indices
        prefix = "Correct - " if correct else "Incorrect - "
        if ui is not None:
            note = prefix + units[ui]
            if _explanation_note_ok(note, option, correct):
                notes.append(note)
                continue
        # Fallback: attach the closest core sentence to this option explicitly.
        added = False
        if units:
            scored = sorted(
                range(len(units)),
                key=lambda u: (
                    -int(phrase_hits[u][oi]),
                    -len(option_tokens[oi] & unit_tokens[u]),
                    len(units[u]),
                ),
            )
            for chosen in scored:
                if not phrase_hits[chosen][oi] and not (option_tokens[oi] & unit_tokens[chosen]):
                    continue
                unit = units[chosen]
                safe_option = _safe_option_phrase(option)
                for candidate_body in (
                    (("%s is supported here: " % safe_option) if correct
                     else ("%s does not fit: " % safe_option)) + unit,
                    (("This confirms %s: " % safe_option) if correct
                     else ("This rules out %s: " % safe_option)) + unit,
                ):
                    note = prefix + candidate_body
                    body_key = re.sub(r"[^a-z0-9]+", " ", mcq_eval.note_body(note).casefold()).strip()
                    if _explanation_note_ok(note, option, correct) and body_key not in used_bodies:
                        used_bodies.add(body_key)
                        notes.append(note)
                        added = True
                        break
                if added:
                    break
        if not added:
            notes.append("")
    return notes


def _explanation_for_catalog(core: str, options: Sequence[str], answer: Any,
                             fmt: str = "single_best", *, stem: str = "") -> Dict[str, Any]:
    clean_core = re.sub(
        r"\s+", " ", mcq_standalone.strip_source_attribution(str(core or "")),
    ).strip()
    if len(clean_core) > 1400:
        sentences = [s for s in mcq_eval.split_sentences(clean_core) if s.strip()]
        kept: List[str] = []
        total = 0
        for sentence in sentences:
            if total + len(sentence) + 1 > 1400:
                break
            kept.append(sentence)
            total += len(sentence) + 1
        clean_core = " ".join(kept) if kept else clean_core[:1400].rsplit(" ", 1)[0].rstrip(" ,;:") + "."
    sentences = [s.strip() for s in mcq_eval.split_sentences(clean_core) if s.strip()]
    takeaway = _takeaway_from_core(clean_core, sentences)
    kind = mcq_formats.answer_kind(fmt)
    if kind == "numeric" or not options:
        return {"core": clean_core, "option_notes": [], "takeaway": takeaway}
    option_texts = [str(o) for o in options]
    notes: Optional[List[str]] = None
    if fmt == "statement_based":
        notes = _statement_option_notes(str(stem or ""), option_texts, answer)
    elif fmt == "match_list":
        notes = _match_list_option_notes(option_texts, answer)
    elif fmt == "assertion_reason":
        notes = _assertion_reason_option_notes(option_texts, answer)
    elif fmt in ("sequence_order", "sentence_rearrangement"):
        notes = _ordering_option_notes(option_texts, answer)
    elif fmt == "error_spotting":
        notes = _error_spotting_option_notes(option_texts, answer)
    if notes is not None:
        return {"core": clean_core, "option_notes": notes, "takeaway": takeaway}
    return {
        "core": clean_core,
        "option_notes": _generic_option_notes(clean_core, option_texts, answer, fmt),
        "takeaway": takeaway,
    }


def _explanation_parts(payload: Any) -> List[str]:
    if isinstance(payload, dict):
        parts = [str(payload.get("core") or ""), str(payload.get("takeaway") or "")]
        notes = payload.get("option_notes")
        if isinstance(notes, list):
            parts.extend(str(n or "") for n in notes)
        return [p for p in parts if p]
    return [str(payload or "")] if payload else []


def _explanation_is_standalone(payload: Any, fmt: str) -> bool:
    parts = _explanation_parts(payload)
    if not parts:
        return False
    return not any(mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
                   for part in parts)


def _item_is_standalone(item: Dict[str, Any], fmt: str) -> bool:
    if mcq_standalone.item_artifact_issue(item):
        return False
    stem = str(item.get("stem") or item.get("question") or "")
    if mcq_standalone.standalone_issue(stem, role="stem", format_id=fmt):
        return False
    options = item.get("options") if isinstance(item.get("options"), list) else []
    if any(mcq_standalone.standalone_issue(o, role="option", format_id=fmt) for o in options):
        return False
    return _explanation_is_standalone(item.get("explanation"), fmt)


def _prepare_catalog_item(
    item: Dict[str, Any],
    *,
    doc: Dict[str, Any],
    chunk: Dict[str, Any],
    profile: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    try:
        option_count = int(profile.get("options_count") or 4)
        fmt = str(item.get("question_format") or item.get("format") or "single_best").strip().lower()
        spec = mcq_formats.get_format(fmt)
        if spec is None or not spec.enabled:
            return None
        clean, err = spec.validate({
            "question": item.get("question") or item.get("prompt") or "",
            "options": item.get("options") if item.get("options") is not None else [],
            "answer": item.get("answer"),
            "tolerance": item.get("tolerance"),
            "explanation": item.get("explanation") or "",
        }, option_count=option_count)
        if clean is None:
            return None
        kind = mcq_formats.answer_kind(fmt)
        options = [_narrow(o, 500) for o in clean["options"]]
        if kind == "numeric":
            options = []
        elif len(options) != option_count or any(not o for o in options):
            return None
        answer = clean["answer"]
        if kind == "single":
            try:
                answer_idx = int(answer)
            except (TypeError, ValueError):
                return None
            if not 0 <= answer_idx < option_count:
                return None
            answer = answer_idx
        elif kind == "multi":
            answer = mcq_formats.answer_indices(answer)
            if not answer or any(not 0 <= idx < option_count for idx in answer):
                return None
        else:
            pair = mcq_formats.numeric_answer(answer)
            if pair is None:
                return None
            answer = {"value": pair[0], "tolerance": pair[1]}
        stem = _narrow(clean["question"], 1200)
        if not stem:
            return None
        core = _narrow(clean["explanation"], 1500)
        if not core:
            return None
        import item_content
        passage = item_content.clean_passage(
            item.get("passage"), stem=stem, options=options,
        )
        if not passage:
            return None
        if mcq_standalone.standalone_issue(stem, role="stem", format_id=fmt):
            return None
        if any(mcq_standalone.standalone_issue(o, role="option", format_id=fmt) for o in options):
            return None
        explanation_payload = _explanation_for_catalog(core, options, answer, fmt=fmt, stem=stem)
        if not _explanation_is_standalone(explanation_payload, fmt):
            return None
        try:
            import mcq_eval

            evaluation = mcq_eval.evaluate_item({
                "question": stem, "options": options, "answer": answer,
                "explanation": explanation_payload, "question_format": fmt,
                "tolerance": item.get("tolerance", 0), "passage": passage,
            }, require_passage=True)
            blocking = list(evaluation.get("blocking_issues") or [])
        except Exception:
            blocking = ["quality_evaluation_error"]
        if blocking:
            return None
        core = str(explanation_payload.get("core") or core)
        point_ids: List[int] = []
        for raw_pid in item.get("_coverage_point_ids") or []:
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                continue
            if pid > 0 and pid not in point_ids:
                point_ids.append(pid)
        fingerprint = str(item.get("fingerprint") or "") or quiz_packs.fingerprint(
            {"question": stem, "options": options}
        )
        quality = int(item.get("quality") or 70)
        quality = max(0, min(100, quality))
        label = _narrow(
            "%s - %s" % (doc.get("title") or "", doc.get("source_label") or ""), 300
        ) or str(doc.get("title") or "")
        citation = _narrow(doc.get("source_label") or doc.get("title") or "", 300)
        source_ref = {
            "label": label,
            "citation": citation,
            "source": "catalog_supply",
            "source_doc_id": int(doc["id"]),
            "source_doc_slug": str(doc.get("slug") or ""),
            "chunk_id": str(chunk.get("chunk_id") or ""),
            "quote": _narrow(item.get("source_quote") or "", 600),
            "quote_start": item.get("quote_start"),
            "quote_end": item.get("quote_end"),
            "license": _narrow(doc.get("license") or "", 160),
            "source_url": _narrow(doc.get("source_url") or "", 400),
            "exam_profile": str(item.get("exam_profile") or profile.get("id") or "catalog-supply"),
            "question_format": fmt,
            "cognitive_level": str(item.get("cognitive_level") or "recall"),
            "difficulty": str(item.get("difficulty") or "medium"),
            "grounding_mode": str(item.get("grounding_mode") or "S"),
        }
        if point_ids:
            source_ref["coverage_point_ids"] = point_ids
        if item.get("point_id"):
            source_ref["coverage_point_id"] = str(item.get("point_id"))[:40]
        if item.get("point_text"):
            source_ref["coverage_point_text"] = _narrow(item.get("point_text"), 500)
        if item.get("_coverage_point_key"):
            source_ref["coverage_point_key"] = str(item.get("_coverage_point_key"))[:60]
        meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
        if str(meta.get("source") or "") == "web_research":
            source_ref["source_kind"] = "web_research"
            source_ref["web_sources"] = [
                {
                    "title": _narrow(s.get("title") or "", 200),
                    "url": _narrow(s.get("url") or "", 400),
                    "site": _narrow(s.get("site") or "", 100),
                }
                for s in (meta.get("sources") or [])[:4] if isinstance(s, dict)
            ]
        as_of = str(meta.get("date") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
            as_of = None
        verification = item.get("verification") if isinstance(item.get("verification"), dict) else None
        return {
            "fingerprint": fingerprint,
            "format": fmt,
            "stem": stem,
            "options": options,
            "answer": answer,
            "passage": passage,
            "core": core,
            "quality": quality,
            "explanation": explanation_payload,
            "source_ref": source_ref,
            "difficulty": str(item.get("difficulty") or "medium"),
            "cognitive": str(item.get("cognitive_level") or ""),
            "as_of_date": as_of,
            "coverage_point_ids": point_ids,
            "verification": verification,
        }
    except (TypeError, ValueError):
        return None


def _publish_items(
    conn: Any,
    *,
    topic: Dict[str, Any],
    doc: Dict[str, Any],
    chunk: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    profile: Dict[str, Any],
) -> Tuple[List[int], int]:
    """Publish validated items under a per-topic lock, rechecking near-duplicates."""
    tid = int(topic["id"])
    prepared: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = _prepare_catalog_item(item, doc=doc, chunk=chunk, profile=profile)
        if row is not None:
            prepared.append(row)
    if not prepared:
        return [], 0
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        ("catalog_topic_publish:%d" % tid,),
    )
    source_row = conn.execute(
        "SELECT active FROM catalog.source_docs WHERE id = %s",
        (int(doc.get("id") or 0),),
    ).fetchone()
    if source_row is not None and not source_row.get("active"):
        raise SupplyError("Source document was retired before publish")
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        ("catalog_mcq_uniqueness",),
    )
    catalog_existing = mcq_uniqueness.catalog_items_for_uniqueness(conn)
    uniqueness_res = mcq_uniqueness.filter_candidates(
        prepared, existing_items=catalog_existing,
        config=mcq_uniqueness.config_from_env(),
    )
    accepted_rows = [
        row for row in uniqueness_res["accepted"]
        if _item_is_standalone(row, str(row.get("format") or "single_best"))
    ]
    duplicates = len(uniqueness_res["rejected"]) + (len(uniqueness_res["accepted"]) - len(accepted_rows))
    ids: List[int] = []
    for row in accepted_rows:
        uniqueness_meta = row.get("uniqueness") if isinstance(row.get("uniqueness"), dict) else {}
        payload: Dict[str, Any] = {"uniqueness": uniqueness_meta} if uniqueness_meta else {}
        if isinstance(row.get("verification"), dict):
            payload["verification"] = row["verification"]
        if row.get("passage"):
            payload["passage"] = str(row["passage"])[:1250]
        inserted = conn.execute(
            "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
            "explanation, payload, source_ref, difficulty, cognitive, language, status, quality, as_of_date) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'en', 'approved', %s, %s) "
            "ON CONFLICT (fingerprint) DO NOTHING RETURNING id",
            (
                row["fingerprint"], tid, row.get("format") or "single_best", row["stem"],
                _jsonb(row["options"]), _jsonb(row["answer"]),
                _jsonb(row["explanation"]), _jsonb(payload), _jsonb(row["source_ref"]),
                row["difficulty"], row["cognitive"], row["quality"], row.get("as_of_date"),
            ),
        ).fetchone()
        if inserted:
            new_id = int(inserted["id"])
            for point_id in row.get("coverage_point_ids") or []:
                conn.execute(
                    "INSERT INTO catalog.item_points (item_id, point_id, format) VALUES (%s, %s, %s) "
                    "ON CONFLICT (item_id, point_id) DO NOTHING",
                    (new_id, int(point_id), row.get("format") or "single_best"),
                )
            ids.append(new_id)
        else:
            duplicates += 1
    return ids, duplicates


# ── ETA handler ─────────────────────────────────────────────────────────────


def _mark_task_failed(task_id: int, task: Dict[str, Any], exc: Exception) -> None:
    code = str(getattr(exc, "code", "supply_failed") or "supply_failed")
    message = str(exc or "refill failed")[:400]
    attempts = int(task.get("attempts") or 1)
    max_attempts = int(task.get("max_attempts") or 3)
    terminal = bool(getattr(exc, "terminal", False)) or attempts >= max_attempts
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    payload = {"ok": False, "error": message, "error_code": code,
               "topic_id": target.get("topic_id")}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if terminal:
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'failed', last_error = %s, result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(task_id)),
                )
            else:
                delay = retry_delay_seconds(attempts, task_id)
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, result = %s, "
                    "available_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(delay), int(task_id)),
                )


def web_research_enabled() -> bool:
    import catalog_research

    return catalog_research.web_research_enabled()


def review_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_REVIEW", False)


def review_timeout_seconds() -> float:
    return float(_env_int("ZIVO_CATALOG_REVIEW_TIMEOUT", 120, 5, 600))


def _web_summary(result: Any) -> Dict[str, Any]:
    if not isinstance(result, dict) or not result:
        return {}
    doc = result.get("doc") if isinstance(result.get("doc"), dict) else {}
    return {
        "status": str(result.get("status") or ""),
        "doc_id": int(doc.get("id") or 0),
        "query": str(result.get("query") or "")[:200],
        "pages_read": int(result.get("pages_read") or 0),
        "sources": len(result.get("sources") or []),
    }


def _research_topic_source(topic: Dict[str, Any], *, task_id: int = 0) -> Dict[str, Any]:
    import catalog_research

    return catalog_research.ensure_topic_source(topic, task_id=task_id)


def _ensure_topic_content(topic: Dict[str, Any], *, task_id: int = 0
                         ) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Write the topic study content block before authoring its MCQs."""
    import catalog_content

    if not catalog_content.content_enabled():
        return None, {"status": "disabled"}
    try:
        result = catalog_content.ensure_topic_content(topic, task_id=task_id)
    except Exception as exc:
        return None, {
            "status": "error",
            "code": str(getattr(exc, "code", "content_failed") or "content_failed"),
            "error": str(exc)[:240],
        }
    content = result.get("content") if isinstance(result.get("content"), dict) else None
    pub = catalog_content.public_content(content) if content else None
    info: Dict[str, Any] = {
        "status": str(result.get("status") or ""),
        "title": str((pub or {}).get("title") or "")[:160],
    }
    if isinstance(result.get("web_research"), dict):
        info["web_research"] = _web_summary(result.get("web_research"))
    return pub, info


def _review_candidates(items: Sequence[Dict[str, Any]], chunk: Dict[str, Any],
                       profile: Dict[str, Any], *,
                       existing_fps: Sequence[str] = ()) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Second-pass exam expert review; returns items unchanged when the reviewer is unavailable."""
    import tutor_harness

    candidates = [dict(i) for i in items if isinstance(i, dict)]
    if not candidates:
        return [], {"review": "empty"}
    if not review_enabled():
        return candidates, {"review": "disabled"}
    if not tutor_harness.pi_mcq_review_available():
        raise SupplyError("MCQ expert reviewer is unavailable right now")
    prompt = mcq_studio.build_review_prompt(candidates, chunk, profile)
    timeout = review_timeout_seconds()
    cancel_event = None
    deadline = None
    try:
        from eta.context import get_cancel_event, get_deadline_at

        cancel_event = get_cancel_event()
        deadline = get_deadline_at()
    except Exception:
        pass
    if deadline is not None:
        try:
            timeout = min(timeout, max(1.0, float(deadline.timestamp()) - time.time()))
        except Exception:
            pass
    try:
        reply = tutor_harness.run_mcq_review(prompt, timeout=timeout, cancel_event=cancel_event) or {}
    except Exception as exc:
        raise SupplyError("MCQ expert reviewer failed: %s" % str(exc)[:240])
    result = mcq_studio.apply_review_reply(
        str(reply.get("text") or ""), candidates, chunk, profile,
        existing_fps=existing_fps,
    )
    kept = list(result.get("items") or [])
    stats = {
        "review": "ran",
        "reviewed": int(result.get("reviewed") or 0),
        "fixed": int(result.get("fixed") or 0),
        "rejected": len(result.get("rejected") or []),
        "kept": len(kept),
    }
    if not kept and candidates:
        raise SupplyError("MCQ expert reviewer rejected every candidate item")
    return kept, stats


def _verify_candidates(items: Sequence[Dict[str, Any]], chunk: Dict[str, Any],
                       profile: Dict[str, Any], *, topic: Dict[str, Any],
                       doc: Dict[str, Any], existing_fps: Sequence[str] = (),
                       existing_items: Optional[Sequence[Dict[str, Any]]] = None
                       ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Final correctness verification after style review; keeps items unchanged when disabled."""
    import catalog_verify
    import tutor_harness

    candidates = [dict(i) for i in items if isinstance(i, dict)]
    if not candidates:
        return [], {"verify": "empty"}
    if not catalog_verify.verify_enabled():
        return candidates, {"verify": "disabled"}
    if not tutor_harness.pi_mcq_verify_available():
        raise SupplyError("MCQ final verifier is unavailable right now")
    meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    skip_web = str(meta.get("source") or "") == "web_research"
    web = catalog_verify.gather_web_evidence(topic, candidates, skip=skip_web)
    try:
        result = catalog_verify.run_verification(
            candidates,
            source_text=str(chunk.get("text") or ""),
            web_context=str(web.get("context") or ""),
            web_sources=web.get("sources") if web.get("ok") else (),
            topic_title=str(topic.get("title") or ""),
            profile=profile,
            existing_fps=sorted(existing_fps),
            existing_items=existing_items,
        )
    except Exception as exc:
        raise SupplyError("MCQ final verifier failed: %s" % str(exc)[:240])
    kept = list(result.get("items") or [])
    reasons: Dict[str, int] = {}
    for rej in result.get("rejected") or []:
        reason = str((rej or {}).get("reason") or "rejected")
        reasons[reason] = int(reasons.get(reason) or 0) + 1
    stats = {
        "verify": "ran",
        "verified": int(result.get("verified") or 0),
        "fixed": int(result.get("fixed") or 0),
        "rejected": len(result.get("rejected") or []),
        "kept": len(kept),
        "web": bool(web.get("ok") and web.get("context")),
        "web_sources": len(web.get("sources") or []) if web.get("ok") else 0,
        "web_error": str(web.get("error") or ""),
        "issues": reasons,
    }
    if not kept and candidates:
        raise SupplyError("MCQ final verifier rejected every candidate item")
    return kept, stats


def _call_writer(prompt: str) -> Dict[str, Any]:
    import tutor_harness

    if not tutor_harness.pi_mcq_available():
        raise SupplyError("Pi MCQ writer is unavailable right now")
    cancel_event = None
    deadline = None
    try:
        from eta.context import get_cancel_event, get_deadline_at

        cancel_event = get_cancel_event()
        deadline = get_deadline_at()
    except Exception:
        pass
    timeout = float(_env_int("ZIVO_CATALOG_REFILL_TIMEOUT", int(mcq_jobs._chunk_timeout()), 5, 600))
    if deadline is not None:
        try:
            remaining = max(1.0, float(deadline.timestamp()) - time.time())
            timeout = min(timeout, remaining)
        except Exception:
            pass
    return tutor_harness.run_mcq_chunk(prompt, timeout=timeout, cancel_event=cancel_event) or {}


def _process_refill_coverage(task: Dict[str, Any]) -> Dict[str, Any]:
    task_id = int(task["id"])
    attempts = int(task.get("attempts") or 1)
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    scope = target.get("scope") if isinstance(target.get("scope"), dict) else target
    angles = coverage_angles()
    web_result: Dict[str, Any] = {}
    research_attempts = 0
    while True:
        research_needed = False
        with history_db._raw_connect("public") as conn:
            topic = _resolve_topic(conn, scope)
            if not topic:
                raise NoSourceMaterial("No active source material for this scope")
            topic_id = int(topic["id"])
            topic_slug = str(topic.get("slug") or "")
            with conn.transaction():
                sync_topic_points(conn, topic_id)
            docs = _load_source_docs(conn, topic_id)
            doc_map = {int(d["id"]): d for d in docs}
            points = coverage_points(conn, topic_id, angles=angles, topic_slug=topic_slug) if docs else []
            summary = mcq_coverage.summarize_coverage(points, angles=angles)
            if docs and int(summary.get("total_points") or 0) > 0:
                break
            if web_research_enabled() and research_attempts == 0:
                research_needed = True
            elif not docs:
                raise NoSourceMaterial("No active source material for topic %s" % topic_slug)
            else:
                raise _InsufficientSource("Source chunk is too short to author a question")
        if research_needed:
            research_attempts += 1
            web_result = _research_topic_source(topic, task_id=task_id)
            continue

    with history_db._raw_connect("public") as conn:
        remaining = [p for p in points if int(p.get("covered_count") or 0) < angles]
        if not remaining:
            return {
                "ok": True, "saved": 0, "item_ids": [], "reason": "coverage_complete",
                "topic_id": topic_id, "topic_slug": topic_slug, "coverage": True,
                "coverage_angles": angles, "coverage_total": summary["total_points"],
                "coverage_covered": summary["covered_points"],
                "coverage_remaining": summary["remaining_units"],
                "coverage_complete": True,
                "web_research": _web_summary(web_result),
            }
        approved_total_row = conn.execute(
            "SELECT count(*) AS c FROM catalog.items WHERE topic_id = %s AND status = 'approved'",
            (topic_id,),
        ).fetchone()
        approved_total = int((approved_total_row or {}).get("c") or 0)
        preferred_exam = str(scope.get("exam_slug") or "") if str(scope.get("kind") or "") == "exam" else ""
        profile_id = _resolve_exam_profile_id(
            conn, topic, offset=approved_total + max(0, attempts - 1),
            preferred_exam=preferred_exam,
        )
        existing_fps = {
            str(r["fingerprint"])
            for r in conn.execute("SELECT fingerprint FROM catalog.items").fetchall()
        }
        avoid_stems = [str(r["stem"]) for r in conn.execute(
            "SELECT stem FROM catalog.items WHERE topic_id = %s "
            "AND status IN ('approved', 'quarantined') ORDER BY id DESC LIMIT 24",
            (topic_id,),
        ).fetchall()]
        catalog_existing_uniqueness = mcq_uniqueness.catalog_items_for_uniqueness(conn)
        usage_rows = conn.execute(
            "SELECT NULLIF(source_ref->>'source_doc_id', '')::bigint AS doc_id, count(*)::int AS c "
            "FROM catalog.items WHERE topic_id = %s AND status = 'approved' "
            "AND source_ref ? 'source_doc_id' GROUP BY 1",
            (topic_id,),
        ).fetchall()
        usage = {int(r["doc_id"]): int(r["c"] or 0)
                 for r in usage_rows if r.get("doc_id") is not None}

    by_doc: Dict[int, List[Dict[str, Any]]] = {}
    for point in sorted(remaining, key=lambda p: (int(p.get("covered_count") or 0),
                                                  int(p.get("ord") or 0), int(p.get("id") or 0))):
        doc_id = int(point.get("source_doc_id") or 0)
        if doc_id in doc_map:
            by_doc.setdefault(doc_id, []).append(point)
    if not by_doc:
        raise NoSourceMaterial("No usable source chunk for topic %s" % topic_slug)

    def _doc_sort_key(doc_id: int) -> Tuple[int, int, str]:
        digest = hashlib.sha256(("%d:%d" % (task_id, doc_id)).encode("utf-8")).hexdigest()
        return (int(usage.get(doc_id, 0)), -len(by_doc.get(doc_id) or []), digest)

    doc_id = min(by_doc.keys(), key=_doc_sort_key)
    doc = doc_map[doc_id]
    batch = max(1, refill_batch())
    chunk, chosen_points = _build_coverage_chunk(doc, by_doc[doc_id][:batch])
    if not chosen_points:
        raise _InsufficientSource("Source chunk is too short to author a question")
    profile = _catalog_profile(topic, profile_id=profile_id, exam_slug=preferred_exam)
    used_formats: Dict[int, List[str]] = {}
    for point in chosen_points:
        formats = point.get("formats") if isinstance(point.get("formats"), list) else []
        used_formats[int(point["id"])] = [str(f) for f in formats]
    assigned = mcq_coverage.assign_perspectives(
        chosen_points, profile,
        salt="%d:%s" % (task_id, chunk.get("chunk_id") or ""),
        used_formats=used_formats,
    )
    point_map: Dict[str, Dict[str, Any]] = {}
    focus: List[Dict[str, Any]] = []
    for idx, item in enumerate(assigned, 1):
        local_id = "p%d" % idx
        point_map[local_id] = item
        focus.append({
            "point_id": local_id,
            "text": str(item.get("text") or ""),
            "format": str(item.get("format") or "single_best"),
            "cognitive": str(item.get("cognitive") or "conceptual"),
            "difficulty": str(item.get("difficulty") or "medium"),
        })
    blueprint = mcq_studio.blueprint_from_assignments(focus)
    content_pub, content_info = _ensure_topic_content(topic, task_id=task_id)
    prompt = mcq_studio.build_chunk_prompt(
        chunk, profile, len(focus), blueprint=blueprint,
        batch_index=0, total_parts=1, part=1, avoid_stems=avoid_stems,
        coverage_points=focus, topic_content=content_pub,
    )
    reply = _call_writer(prompt)
    raw_text = str(reply.get("text") or "")
    usage_summary = mcq_jobs._usage_summary(reply.get("usage"))
    parsed = mcq_studio.parse_chunk_reply(
        raw_text, chunk, profile, existing_fps=existing_fps, coverage_points=focus,
        require_passage=True,
    )
    parsed_items = list(parsed.get("items") or [])
    if not parsed_items:
        raise SupplyError("MCQ writer returned no valid items")
    uniqueness_res = mcq_uniqueness.filter_candidates(
        parsed_items, existing_items=catalog_existing_uniqueness,
        config=mcq_uniqueness.config_from_env(),
    )
    filtered = uniqueness_res["accepted"]
    near_dup = len(uniqueness_res["rejected"])
    filtered, review_stats = _review_candidates(
        filtered, chunk, profile, existing_fps=sorted(existing_fps),
    )
    filtered, verify_stats = _verify_candidates(
        filtered, chunk, profile, topic=topic, doc=doc,
        existing_fps=sorted(existing_fps), existing_items=catalog_existing_uniqueness,
    )
    base_result: Dict[str, Any] = {
        "topic_id": topic_id,
        "topic_slug": topic_slug,
        "review": review_stats,
        "verify": verify_stats,
        "content": content_info,
        "web_research": _web_summary(web_result),
        "source_doc_id": int(doc["id"]),
        "source_doc_slug": str(doc.get("slug") or ""),
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "target": len(focus),
        "parsed": len(parsed_items),
        "rejected": len(parsed.get("rejected") or []),
        "near_duplicates": near_dup,
        "uniqueness": mcq_uniqueness.compact_report(uniqueness_res["report"]),
        "usage": usage_summary,
        "calls": 1,
        "mode": "coverage",
        "coverage_angles": angles,
        "coverage_total": summary["total_points"],
        "coverage_covered_before": summary["covered_points"],
        "coverage_remaining_before": summary["remaining_units"],
        "exam_profile": profile_id,
    }
    if not filtered:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    selection = mcq_studio.select_items(
        filtered, len(focus), profile,
        seed="%d:%d:%s" % (task_id, attempts, chunk.get("chunk_id") or ""),
        existing_fps=existing_fps,
        existing_items=catalog_existing_uniqueness,
    )
    selected = list(selection.get("items") or [])
    if not selected:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    for item in selected:
        local_id = str(item.get("point_id") or "")
        chosen = point_map.get(local_id)
        if chosen is None:
            for candidate in assigned:
                if mcq_studio.quote_covers_point(item.get("source_quote"), candidate.get("text")):
                    chosen = candidate
                    break
        if chosen is not None:
            item["_coverage_point_ids"] = [int(chosen["id"])]
            item["_coverage_point_key"] = str(chosen.get("point_key") or "")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            ids, duplicates = _publish_items(
                conn, topic=topic, doc=doc, chunk=chunk, items=selected, profile=profile,
            )
    after_summary: Dict[str, Any] = {}
    try:
        with history_db._raw_connect("public") as conn:
            after_points = coverage_points(conn, topic_id, angles=angles, topic_slug=topic_slug)
            after_summary = mcq_coverage.summarize_coverage(after_points, angles=angles)
    except Exception:
        after_summary = {}
    base_result.update({
        "ok": True,
        "saved": len(ids),
        "item_ids": ids,
        "reason": "" if ids else ("duplicate_race" if duplicates else "no_new_items"),
        "selected": len(selected),
        "race_duplicates": duplicates,
        "coverage_covered_after": after_summary.get("covered_points", summary["covered_points"]),
        "coverage_remaining_after": after_summary.get("remaining_units", summary["remaining_units"]),
        "coverage_pct": after_summary.get("pct", summary["pct"]),
        "coverage_complete": bool(after_summary.get("complete")),
    })
    return base_result


def _process_refill(task: Dict[str, Any]) -> Dict[str, Any]:
    if coverage_enabled():
        return _process_refill_coverage(task)
    return _process_refill_legacy(task)


def _process_refill_legacy(task: Dict[str, Any]) -> Dict[str, Any]:
    import tutor_harness

    task_id = int(task["id"])
    attempts = int(task.get("attempts") or 1)
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    scope = target.get("scope") if isinstance(target.get("scope"), dict) else target
    profile_id = None
    web_result: Dict[str, Any] = {}
    research_attempts = 0
    while True:
        research_needed = False
        with history_db._raw_connect("public") as conn:
            topic = _resolve_topic(conn, scope)
            if not topic:
                raise NoSourceMaterial("No active source material for this scope")
            topic_id = int(topic["id"])
            if str(scope.get("kind") or "") == "exam" and scope.get("exam_slug"):
                profile_id = _resolve_exam_profile_id(
                    conn, topic, preferred_exam=str(scope.get("exam_slug") or ""),
                )
            docs = _load_source_docs(conn, topic_id)
            chunks = []
            for doc in docs:
                chunks.extend(_doc_chunks(doc))
            if docs and chunks:
                break
            if web_research_enabled() and research_attempts == 0:
                research_needed = True
            elif not docs:
                raise NoSourceMaterial("No active source material for topic %s" % topic.get("slug"))
            else:
                raise NoSourceMaterial("Source documents for topic %s are empty" % topic.get("slug"))
        if research_needed:
            research_attempts += 1
            web_result = _research_topic_source(topic, task_id=task_id)
            continue

    with history_db._raw_connect("public") as conn:
        usage_rows = conn.execute(
            "SELECT COALESCE(source_ref->>'chunk_id', '') AS chunk_id, count(*) AS c "
            "FROM catalog.items WHERE topic_id = %s AND source_ref ? 'source_doc_id' GROUP BY 1",
            (topic_id,),
        ).fetchall()
        usage = {str(r["chunk_id"]): int(r["c"] or 0) for r in usage_rows}
        chunk = _pick_chunk(chunks, usage, task_id)
        if not chunk:
            raise NoSourceMaterial("No usable source chunk for topic %s" % topic.get("slug"))
        existing_fps = {
            str(r["fingerprint"])
            for r in conn.execute("SELECT fingerprint FROM catalog.items").fetchall()
        }
        catalog_existing_uniqueness = mcq_uniqueness.catalog_items_for_uniqueness(conn)
        avoid_stems = [str(r["stem"]) for r in conn.execute(
            "SELECT stem FROM catalog.items WHERE topic_id = %s "
            "AND status IN ('approved', 'quarantined') ORDER BY id DESC LIMIT 24",
            (topic_id,),
        ).fetchall()]

    doc = chunk["_doc"]
    preferred_exam = str(scope.get("exam_slug") or "") if str(scope.get("kind") or "") == "exam" else ""
    profile = _catalog_profile(topic, profile_id=profile_id, exam_slug=preferred_exam)
    batch = refill_batch()
    plan = mcq_studio.build_plan([chunk], profile, requested_n=batch, max_items=batch)
    target_n = int(plan.get("target") or 0)
    if target_n < 1:
        raise _InsufficientSource("Source chunk is too short to author a question")
    batch_info = next(
        (b for b in (plan.get("batches") or []) if isinstance(b, dict) and int(b.get("target") or 0) > 0),
        None,
    )
    blueprint = batch_info.get("blueprint") if batch_info else None
    content_pub, content_info = _ensure_topic_content(topic, task_id=task_id)
    prompt = mcq_studio.build_chunk_prompt(
        chunk, profile, target_n, blueprint=blueprint,
        batch_index=0, total_parts=1, part=1, avoid_stems=avoid_stems,
        topic_content=content_pub,
    )
    if not tutor_harness.pi_mcq_available():
        raise SupplyError("Pi MCQ writer is unavailable right now")
    cancel_event = None
    deadline = None
    try:
        from eta.context import get_cancel_event, get_deadline_at

        cancel_event = get_cancel_event()
        deadline = get_deadline_at()
    except Exception:
        pass
    timeout = float(_env_int("ZIVO_CATALOG_REFILL_TIMEOUT", int(mcq_jobs._chunk_timeout()), 5, 600))
    if deadline is not None:
        try:
            remaining = max(1.0, float(deadline.timestamp()) - time.time())
            timeout = min(timeout, remaining)
        except Exception:
            pass
    reply = tutor_harness.run_mcq_chunk(prompt, timeout=timeout, cancel_event=cancel_event) or {}
    raw_text = str(reply.get("text") or "")
    usage_summary = mcq_jobs._usage_summary(reply.get("usage"))
    parsed = mcq_studio.parse_chunk_reply(
        raw_text, chunk, profile, existing_fps=existing_fps, require_passage=True,
    )
    parsed_items = list(parsed.get("items") or [])
    if not parsed_items:
        raise SupplyError("MCQ writer returned no valid items")

    uniqueness_res = mcq_uniqueness.filter_candidates(
        parsed_items, existing_items=catalog_existing_uniqueness,
        config=mcq_uniqueness.config_from_env(),
    )
    filtered = uniqueness_res["accepted"]
    near_dup = len(uniqueness_res["rejected"])
    filtered, review_stats = _review_candidates(
        filtered, chunk, profile, existing_fps=sorted(existing_fps),
    )
    filtered, verify_stats = _verify_candidates(
        filtered, chunk, profile, topic=topic, doc=doc,
        existing_fps=sorted(existing_fps), existing_items=catalog_existing_uniqueness,
    )
    base_result: Dict[str, Any] = {
        "topic_id": topic_id,
        "review": review_stats,
        "verify": verify_stats,
        "content": content_info,
        "web_research": _web_summary(web_result),
        "topic_slug": str(topic.get("slug") or ""),
        "source_doc_id": int(doc["id"]),
        "source_doc_slug": str(doc.get("slug") or ""),
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "target": target_n,
        "parsed": len(parsed_items),
        "rejected": len(parsed.get("rejected") or []),
        "near_duplicates": near_dup,
        "uniqueness": mcq_uniqueness.compact_report(uniqueness_res["report"]),
        "usage": usage_summary,
        "calls": 1,
    }
    if not filtered:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    selection = mcq_studio.select_items(
        filtered, target_n, profile,
        seed="%d:%d:%s" % (task_id, attempts, chunk.get("chunk_id") or ""),
        existing_fps=existing_fps,
        existing_items=catalog_existing_uniqueness,
    )
    selected = list(selection.get("items") or [])
    if not selected:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            ids, duplicates = _publish_items(
                conn, topic=topic, doc=doc, chunk=chunk, items=selected, profile=profile,
            )
    base_result.update({
        "ok": True,
        "saved": len(ids),
        "item_ids": ids,
        "reason": "" if ids else ("duplicate_race" if duplicates else "no_new_items"),
        "selected": len(selected),
        "race_duplicates": duplicates,
    })
    return base_result


def handle_refill_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """ETA IO handler: author, validate, dedupe and publish one refill task."""
    task_id = int((payload or {}).get("task_id") or 0)
    if task_id <= 0:
        raise ValueError("task_id is required")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT *, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
                "FROM catalog.agent_tasks WHERE id = %s AND kind = %s FOR UPDATE",
                (task_id, REFILL_KIND),
            ).fetchone()
            if not row:
                raise ValueError("catalog refill task not found")
            if row.get("status") == "done" and isinstance(row.get("result"), dict):
                return dict(row["result"])
            if row.get("status") == "running":
                try:
                    running_age = float(row.get("age_sec") or 0.0)
                except (TypeError, ValueError):
                    running_age = 0.0
                if running_age < stale_running_seconds():
                    return {
                        "ok": True, "task_id": task_id, "status": "running",
                        "skipped": True, "already_running": True,
                    }
            attempts = int(row.get("attempts") or 0) + 1
            task_row = conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'running', attempts = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts, task_id),
            ).fetchone()
            task = dict(task_row)
    try:
        result = _process_refill(task)
        result.update({"ok": True, "task_id": task_id, "status": "done", "attempts": attempts})
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', last_error = '', result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (_jsonb(result), task_id),
                )
        try:
            import catalog_ops

            catalog_ops.set_heartbeat(PIPELINE_REFILL, {
                "task_id": task_id,
                "topic_id": result.get("topic_id"),
                "saved": int(result.get("saved") or 0),
                "reason": result.get("reason") or "",
            })
        except Exception:
            pass
        return result
    except Exception as exc:
        try:
            _mark_task_failed(task_id, task, exc)
        except Exception:
            pass
        raise
