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


def _reconcile_stale_tasks(conn: Any) -> int:
    """Recover tasks whose worker or ETA job died before recording a result.

    Normal handler failures update the task row themselves before raising. This
    sweep therefore only touches open submitted/running tasks whose last ETA job
    is terminal (or missing) and whose task row has not moved for a grace period.
    """
    import catalog_content
    import catalog_news
    import catalog_papers
    import catalog_supply
    import catalog_verify
    import item_content
    import pyq_research

    kinds = [NODE_REPORT_TRIAGE_KIND, catalog_supply.REFILL_KIND, catalog_news.KIND_REFRESH,
             catalog_papers.KIND_REFRESH, catalog_verify.VERIFY_KIND, catalog_content.KIND_CONTENT,
             item_content.KIND_PASSAGE, pyq_research.KIND_RESEARCH]
    rows = conn.execute(
        "SELECT id, kind, attempts, max_attempts, last_error FROM catalog.agent_tasks "
        "WHERE kind = ANY(%s::text[]) AND status IN ('submitted', 'running') "
        "AND updated_at < now() - interval '60 seconds' FOR UPDATE SKIP LOCKED",
        (kinds,),
    ).fetchall()
    recovered = 0
    for row in rows:
        task_id = int(row["id"])
        job = conn.execute(
            "SELECT status, result, error FROM public.eta_jobs "
            "WHERE dedupe_key = %s ORDER BY created_at DESC LIMIT 1",
            ("catalog_task:%d" % task_id,),
        ).fetchone()
        if job and str(job.get("status") or "") in ("queued", "running"):
            continue
        if job and str(job.get("status") or "") == "succeeded":
            result = job.get("result") if isinstance(job.get("result"), dict) else {}
            if result.get("skipped"):
                # A duplicate invocation observed a still-running task; leave the original owner alone.
                continue
            result_status = str(result.get("status") or "")
            ok = result.get("ok") is not False and result_status not in ("failed", "running")
            conn.execute(
                "UPDATE catalog.agent_tasks SET status = %s, result = %s, last_error = %s, updated_at = now() "
                "WHERE id = %s",
                ("done" if ok else "failed", _jsonb(result),
                 "" if ok else str(result.get("error") or "Task failed")[:400], task_id),
            )
            recovered += 1
            continue
        error = ""
        if job:
            error = str(job.get("error") or "")
        if not error:
            error = str(row.get("last_error") or "Task abandoned before a worker picked it up")
        attempts = int(row.get("attempts") or 0)
        max_attempts = int(row.get("max_attempts") or 3)
        if attempts >= max_attempts:
            conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'failed', last_error = %s, result = %s, "
                "updated_at = now() WHERE id = %s",
                (error[:400], _jsonb({"ok": False, "error": error[:400], "error_code": "abandoned"}), task_id),
            )
        else:
            delay = catalog_supply.retry_delay_seconds(max(1, attempts), task_id)
            conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, "
                "available_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                (error[:400], int(delay), task_id),
            )
        recovered += 1
    return recovered


NODE_REPORT_TRIAGE_KIND = "report_triage"


def ops_tick() -> Dict[str, Any]:
    """Scheduler tick: roll stats, reconcile, plan refills, claim tasks, submit ETA jobs."""
    import eta
    from eta.models import JobPriority, JobWorkload

    import catalog_content
    import catalog_news
    import catalog_papers
    import catalog_quality
    import catalog_supply
    import catalog_verify
    import item_content
    import pyq_research

    supply_on = catalog_supply.supply_enabled()
    news_on = catalog_news.enabled()
    papers_on = catalog_papers.enabled()
    research_on = pyq_research.research_enabled()
    verify_on = catalog_verify.audit_enabled()
    content_on = catalog_content.content_enabled()
    passages_on = item_content.passage_enabled()
    kinds = [NODE_REPORT_TRIAGE_KIND] + ([catalog_supply.REFILL_KIND] if supply_on else []) + (
        [catalog_news.KIND_REFRESH] if news_on else []
    ) + ([catalog_papers.KIND_REFRESH] if papers_on else []) + (
        [pyq_research.KIND_RESEARCH] if research_on else []
    ) + ([catalog_verify.VERIFY_KIND] if verify_on else []
    ) + ([catalog_content.KIND_CONTENT] if content_on else []) + (
        [item_content.KIND_PASSAGE] if passages_on else []
    )
    summary = {
        "events": 0, "submitted": 0, "tasks_failed": 0, "queued": 0,
        "reconciled": 0, "refill_enqueued": 0, "refill_paused": "",
        "news_enqueued": 0, "news_paused": "",
        "papers_enqueued": 0, "papers_paused": "",
        "research_enqueued": 0, "research_paused": "",
        "quality_fixed": 0, "quality_enqueued": 0, "quality_paused": "",
        "quality_goal_scanned": 0, "quality_goal_ready": 0,
        "quality_goal_fixed": 0, "quality_goal_quarantined": 0,
        "quality_goal_cycle_complete": False, "quality_goal_paused": "",
        "verify_enqueued": 0, "verify_items": 0, "verify_paused": "",
        "content_enqueued": 0, "content_paused": "",
        "passages_enqueued": 0, "passages_paused": "",
    }
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('catalog.ops_tick'))")
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('catalog.item_stats'))")
            summary["events"] = aggregate_item_events(conn)
            summary["reconciled"] = _reconcile_stale_tasks(conn)
            try:
                planner = catalog_supply.plan_refills(conn)
                summary["refill_enqueued"] = int(planner.get("created") or 0)
                if planner.get("paused"):
                    summary["refill_paused"] = str(planner.get("paused"))
                if planner.get("recent_failures"):
                    summary["refill_recent_failures"] = int(planner.get("recent_failures") or 0)
            except Exception as exc:
                summary["refill_paused"] = "planner_error"
                print("[catalog] refill planner failed: %r" % (exc,), flush=True)
            try:
                news_plan = catalog_news.plan_news_refresh(conn)
                summary["news_enqueued"] = int(news_plan.get("created") or 0)
            except Exception as exc:
                summary["news_paused"] = "planner_error"
                print("[catalog] news planner failed: %r" % (exc,), flush=True)
            try:
                papers_plan = catalog_papers.plan_paper_refresh(conn)
                summary["papers_enqueued"] = int(papers_plan.get("created") or 0)
                if papers_plan.get("error"):
                    summary["papers_paused"] = "planner_error"
            except Exception as exc:
                summary["papers_paused"] = "planner_error"
                print("[catalog] papers planner failed: %r" % (exc,), flush=True)
            try:
                research_plan = pyq_research.plan_question_research(conn)
                summary["research_enqueued"] = int(research_plan.get("enqueued") or 0)
                if research_plan.get("paused"):
                    summary["research_paused"] = str(research_plan.get("paused"))
            except Exception as exc:
                summary["research_paused"] = "planner_error"
                print("[catalog] pyq research planner failed: %r" % (exc,), flush=True)
            try:
                quality_plan = catalog_quality.plan_audit_repairs(conn)
                summary["quality_fixed"] = int(quality_plan.get("fixed") or 0)
                summary["quality_enqueued"] = int(quality_plan.get("enqueued") or 0)
                summary["quality_remaining"] = int(quality_plan.get("remaining") or 0)
            except Exception as exc:
                summary["quality_paused"] = "planner_error"
                print("[catalog] quality planner failed: %r" % (exc,), flush=True)
            try:
                goal_plan = catalog_quality.plan_quality_goal_sweep(conn)
                summary["quality_goal_scanned"] = int(goal_plan.get("scanned") or 0)
                summary["quality_goal_ready"] = int(goal_plan.get("ready") or 0)
                summary["quality_goal_fixed"] = int(goal_plan.get("fixed") or 0)
                summary["quality_goal_quarantined"] = int(goal_plan.get("quarantined") or 0)
                summary["quality_goal_cycle_complete"] = bool(goal_plan.get("cycle_complete"))
            except Exception as exc:
                summary["quality_goal_paused"] = "planner_error"
                print("[catalog] quality goal sweep failed: %r" % (exc,), flush=True)
            try:
                verify_plan = catalog_verify.plan_verification(conn)
                summary["verify_enqueued"] = int(verify_plan.get("enqueued") or 0)
                summary["verify_items"] = int(verify_plan.get("items") or 0)
                if verify_plan.get("paused"):
                    summary["verify_paused"] = str(verify_plan.get("paused"))
            except Exception as exc:
                summary["verify_paused"] = "planner_error"
                print("[catalog] verification planner failed: %r" % (exc,), flush=True)
            try:
                content_plan = catalog_content.plan_topic_content(conn)
                summary["content_enqueued"] = int(content_plan.get("enqueued") or 0)
                if content_plan.get("paused"):
                    summary["content_paused"] = str(content_plan.get("paused"))
            except Exception as exc:
                summary["content_paused"] = "planner_error"
                print("[catalog] content planner failed: %r" % (exc,), flush=True)
            try:
                passage_plan = item_content.plan_item_passages(conn)
                summary["passages_enqueued"] = int(passage_plan.get("enqueued") or 0)
                if passage_plan.get("paused"):
                    summary["passages_paused"] = str(passage_plan.get("paused"))
            except Exception as exc:
                summary["passages_paused"] = "planner_error"
                print("[catalog] passage planner failed: %r" % (exc,), flush=True)
            due = conn.execute(
                "SELECT id, kind, target, priority FROM catalog.agent_tasks "
                "WHERE kind = ANY(%s::text[]) AND status = 'queued' AND available_at <= now() "
                "ORDER BY priority DESC, id LIMIT 20 FOR UPDATE SKIP LOCKED",
                (kinds,),
            ).fetchall()
            claimed = []
            for row in due:
                upd = conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'submitted', updated_at = now() "
                    "WHERE id = %s AND status = 'queued' RETURNING id, kind, target, priority",
                    (int(row["id"]),),
                ).fetchone()
                if upd:
                    claimed.append(dict(upd))
            summary["queued"] = int(
                conn.execute("SELECT count(*) AS c FROM catalog.agent_tasks WHERE status = 'queued'").fetchone()["c"] or 0
            )
    for task in claimed:
        task_id = int(task["id"])
        kind = str(task.get("kind") or "")
        target = task.get("target") if isinstance(task.get("target"), dict) else {}
        if kind == catalog_supply.REFILL_KIND:
            node_name = catalog_supply.NODE_REFILL
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == catalog_news.KIND_REFRESH:
            node_name = catalog_news.NODE_NEWS_REFRESH
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == catalog_papers.KIND_REFRESH:
            node_name = catalog_papers.NODE_PAPERS_REFRESH
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == pyq_research.KIND_RESEARCH:
            node_name = pyq_research.NODE_RESEARCH
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == catalog_verify.VERIFY_KIND:
            node_name = catalog_verify.NODE_VERIFY
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == catalog_content.KIND_CONTENT:
            node_name = catalog_content.NODE_CONTENT
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        elif kind == item_content.KIND_PASSAGE:
            node_name = item_content.NODE_PASSAGE
            payload = {"task_id": task_id}
            max_attempts = 1
            try:
                priority = int(task.get("priority") or 0)
            except (TypeError, ValueError):
                priority = 0
            job_priority = JobPriority.HIGH if priority >= 70 else JobPriority.MEDIUM
        else:
            node_name = NODE_REPORT_TRIAGE
            payload = {"task_id": task_id, "report_id": target.get("report_id"), "item_id": target.get("item_id")}
            max_attempts = 1
            job_priority = JobPriority.HIGH
        try:
            eta.submit_job(
                name=node_name,
                payload=payload,
                schema_name="public",
                workload=JobWorkload.io,
                priority=job_priority,
                max_attempts=max_attempts,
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
    """ETA IO handler: verify a learner report and auto-fix, dismiss or retire the item."""
    import catalog_repair

    return catalog_repair.handle_report_triage(payload)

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
            schedule_seen = False
            for row in hb:
                last = row.get("last_ok_at")
                age = None
                if last is not None:
                    age = max(0.0, time.time() - last.timestamp())
                if row["pipeline"] == SCHEDULE_PIPELINE:
                    schedule_seen = True
                    if age is None or age > 900:
                        fresh = False
                pipelines[row["pipeline"]] = {"last_ok_at": last.isoformat() if last else None,
                                              "age_sec": round(age, 1) if age is not None else None,
                                              "detail": row.get("detail") or {}}
            if not hb or not schedule_seen:
                fresh = False
            ops_detail = (pipelines.get(SCHEDULE_PIPELINE) or {}).get("detail") or {}
            refill_paused = str(ops_detail.get("refill_paused") or "")
            verify_paused = str(ops_detail.get("verify_paused") or "")
            content_paused = str(ops_detail.get("content_paused") or "")
            passages_paused = str(ops_detail.get("passages_paused") or "")
            quality_goal_paused = str(ops_detail.get("quality_goal_paused") or "")
            if refill_paused or verify_paused or content_paused or passages_paused or quality_goal_paused:
                fresh = False
            stalled = conn.execute(
                "SELECT count(*) AS c FROM catalog.agent_tasks "
                "WHERE status IN ('submitted', 'running') AND updated_at < now() - interval '10 minutes'"
            ).fetchone()
            stalled_n = int(stalled["c"] or 0)
            if stalled_n > 0:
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
            out["stalled_tasks"] = stalled_n
            out["refill_paused"] = refill_paused
            out["verify_paused"] = verify_paused
            out["content_paused"] = content_paused
            out["passages_paused"] = passages_paused
            out["quality_goal_paused"] = quality_goal_paused
            try:
                audit_detail = (pipelines.get("catalog.quality_audit") or {}).get("detail") or {}
                if isinstance(audit_detail, dict) and isinstance(audit_detail.get("quality_goal"), dict):
                    out["quality_goal"] = audit_detail["quality_goal"]
            except Exception:
                pass
            try:
                import catalog_verify

                out["verification"] = catalog_verify.verification_health(conn)
            except Exception:
                pass
            try:
                import catalog_content

                out["content"] = catalog_content.content_health(conn)
            except Exception:
                pass
            try:
                import item_content

                out["passages"] = item_content.passage_health(conn)
            except Exception:
                pass
            try:
                import catalog_supply

                target = catalog_supply.target_pool_size()
                angles = catalog_supply.coverage_angles()
                exhaustive = catalog_supply.coverage_enabled()
                if exhaustive:
                    import catalog_news

                    today = catalog_news.today_iso()
                    cov = conn.execute(
                        """
                        WITH pc AS (
                            SELECT sp.topic_id, sp.id,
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
                        ), tp AS (
                            SELECT topic_id, count(*)::int AS total,
                                   count(*) FILTER (WHERE n >= %s)::int AS covered
                            FROM pc GROUP BY topic_id
                        ), appr AS (
                            SELECT i.topic_id,
                                   count(*) FILTER (
                                       WHERE i.status = 'approved' AND i.format = 'single_best'
                                       AND (t.slug <> %s OR i.as_of_date >= %s::date)
                                   )::int AS approved
                            FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id
                            GROUP BY i.topic_id
                        ), p AS (
                            SELECT t.id,
                                   COALESCE(tp.total, 0) AS total,
                                   COALESCE(tp.covered, 0) AS covered,
                                   COALESCE(a.approved, 0) AS approved,
                                   EXISTS (
                                       SELECT 1 FROM catalog.source_docs sd
                                       WHERE sd.topic_id = t.id AND sd.active
                                   ) AS has_source
                            FROM catalog.topics t
                            LEFT JOIN tp ON tp.topic_id = t.id
                            LEFT JOIN appr a ON a.topic_id = t.id
                            WHERE t.status = 'active'
                        )
                        SELECT count(*)::int AS topics,
                               count(*) FILTER (WHERE (total > 0 AND covered < total)
                                                   OR (total = 0 AND approved < %s))::int AS below_target,
                               count(*) FILTER (WHERE has_source AND (
                                                   (total > 0 AND covered < total)
                                                   OR (total = 0 AND approved < %s)))::int AS cookable,
                               count(*) FILTER (WHERE NOT has_source)::int AS without_source,
                               COALESCE(sum(total), 0)::int AS points_total,
                               COALESCE(sum(covered), 0)::int AS points_covered
                        FROM p
                        """,
                        (catalog_news.TOPIC_SLUG, today, angles, catalog_news.TOPIC_SLUG, today,
                         target, target),
                    ).fetchone()
                else:
                    cov = conn.execute(
                        """
                        WITH p AS (
                            SELECT t.id,
                                   count(i.id) FILTER (WHERE i.status = 'approved' AND i.format = 'single_best')::int AS approved,
                                   EXISTS (
                                       SELECT 1 FROM catalog.source_docs sd
                                       WHERE sd.topic_id = t.id AND sd.active
                                   ) AS has_source
                            FROM catalog.topics t
                            LEFT JOIN catalog.items i ON i.topic_id = t.id
                            WHERE t.status = 'active'
                            GROUP BY t.id
                        )
                        SELECT count(*)::int AS topics,
                               count(*) FILTER (WHERE approved < %s)::int AS below_target,
                               count(*) FILTER (WHERE approved < %s AND has_source)::int AS cookable,
                               count(*) FILTER (WHERE NOT has_source)::int AS without_source,
                               0::int AS points_total,
                               0::int AS points_covered
                        FROM p
                        """,
                        (target, target),
                    ).fetchone()
                recent = conn.execute(
                    """
                    SELECT count(*) FILTER (WHERE status = 'done')::int AS done,
                           count(*) FILTER (WHERE status = 'failed')::int AS failed,
                           COALESCE(sum(CASE WHEN status = 'done' AND (result->>'saved') ~ '^[0-9]+$'
                                             THEN (result->>'saved')::int ELSE 0 END), 0)::int AS saved
                    FROM catalog.agent_tasks
                    WHERE kind = 'refill' AND updated_at >= now() - interval '24 hours'
                    """
                ).fetchone()
                points_total = int((cov or {}).get("points_total") or 0)
                points_covered = int((cov or {}).get("points_covered") or 0)
                out["coverage"] = {
                    "target_per_topic": target,
                    "topics": int((cov or {}).get("topics") or 0),
                    "below_target": int((cov or {}).get("below_target") or 0),
                    "cookable": int((cov or {}).get("cookable") or 0),
                    "without_source": int((cov or {}).get("without_source") or 0),
                    "exhaustive": exhaustive,
                    "angles": angles,
                    "points_total": points_total,
                    "points_covered": points_covered,
                    "points_pct": round((100.0 * points_covered / points_total) if points_total else 0.0, 1),
                }
                out["refill_24h"] = {
                    "done": int((recent or {}).get("done") or 0),
                    "failed": int((recent or {}).get("failed") or 0),
                    "saved": int((recent or {}).get("saved") or 0),
                }
                import catalog_news

                today = catalog_news.today_iso()
                news_docs = conn.execute(
                    "SELECT count(*) FILTER (WHERE d.active)::int AS active_docs, "
                    "count(*) FILTER (WHERE d.active AND d.metadata->>'date' = %s)::int AS today_docs, "
                    "max(d.metadata->>'date') FILTER (WHERE d.active) AS latest_date "
                    "FROM catalog.source_docs d WHERE d.topic_id = "
                    "(SELECT id FROM catalog.topics WHERE slug = %s)",
                    (today, catalog_news.TOPIC_SLUG),
                ).fetchone()
                news_task = conn.execute(
                    "SELECT status, updated_at, last_error FROM catalog.agent_tasks "
                    "WHERE kind = %s ORDER BY id DESC LIMIT 1",
                    (catalog_news.KIND_REFRESH,),
                ).fetchone()
                active_docs = int((news_docs or {}).get("active_docs") or 0)
                today_docs = int((news_docs or {}).get("today_docs") or 0)
                out["news"] = {
                    "enabled": catalog_news.enabled(),
                    "date": today,
                    "active_docs": active_docs,
                    "today_docs": today_docs,
                    "latest_date": (news_docs or {}).get("latest_date"),
                    "fresh_today": today_docs > 0,
                    "last_status": (news_task or {}).get("status") or "",
                    "last_error": str((news_task or {}).get("last_error") or "")[:200],
                    "last_updated": (news_task or {}).get("updated_at").isoformat()
                    if (news_task or {}).get("updated_at") else None,
                }
            except Exception:
                pass
            try:
                import catalog_repair

                out["repair"] = catalog_repair.repair_health(conn)
            except Exception:
                pass
            try:
                import catalog_papers

                out["previous_year"] = catalog_papers.previous_year_health(conn)
            except Exception:
                pass
            out["reports"] = {r["status"]: int(r["c"] or 0) for r in reports}
    except Exception as exc:
        out["ok"] = False
        out["status"] = "error"
        out["error"] = str(exc)[:200]
    return out
