#!/usr/bin/env python3
"""Central indexed outbox and scheduler tables for O(1) multi-tenant worker loops.

Replaces per-tick ``list_user_schemas()`` scanning across all tenants with two
indexed tables in ``public``:

- ``public.webhook_outbox``: every due/retrying row in any tenant's
  ``webhook_deliveries`` table, claimed with ``FOR UPDATE SKIP LOCKED``.
- ``public.tenant_schedules``: due periodic work (``lms_feed``, ``lms_deadlines``,
  ``review_due``, ``retention``) across all tenants, with lease ownership and
  DB-persisted dedupe signature (``last_sig``) so multiple worker replicas never
  emit duplicate events.

All mutators are safe to call inside an existing tenant transaction and degrade
cleanly if the central tables are temporarily unavailable during isolated tests.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import history_db
import tenant

WEBHOOK_NOTIFY_CHANNEL = "zivo_webhook_outbox"
_READY_URLS = set()
_READY_LOCK = threading.Lock()


def listen_database_url() -> str:
    """Direct Postgres URL for LISTEN/NOTIFY (bypasses PgBouncer when configured)."""
    direct = str(os.environ.get("ZIVO_LISTEN_DATABASE_URL") or "").strip()
    return direct if direct else history_db.database_url()


def ensure_tables() -> None:
    """Idempotently ensure ``public.webhook_outbox`` and ``public.tenant_schedules`` exist."""
    url = history_db.database_url()
    if url in _READY_URLS:
        return
    with _READY_LOCK:
        if url in _READY_URLS:
            return
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS public.webhook_outbox ("
                    "schema_name TEXT NOT NULL, "
                    "delivery_id BIGINT NOT NULL, "
                    "next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "PRIMARY KEY (schema_name, delivery_id))"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_webhook_outbox_due "
                    "ON public.webhook_outbox (next_attempt_at ASC, schema_name, delivery_id)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS public.tenant_schedules ("
                    "schema_name TEXT NOT NULL, "
                    "task_kind TEXT NOT NULL, "
                    "target_id TEXT NOT NULL DEFAULT '', "
                    "next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "lease_owner TEXT NOT NULL DEFAULT '', "
                    "lease_expires_at TIMESTAMPTZ, "
                    "last_sig TEXT NOT NULL DEFAULT '', "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "PRIMARY KEY (schema_name, task_kind, target_id))"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tenant_schedules_due "
                    "ON public.tenant_schedules (task_kind, next_run_at ASC, schema_name, target_id)"
                )
        _READY_URLS.add(url)


def reset_cache() -> None:
    with _READY_LOCK:
        _READY_URLS.clear()


def _schema_from_conn(conn: Any, fallback: Optional[str] = None) -> str:
    if isinstance(fallback, str) and tenant.valid_schema(fallback):
        return fallback
    try:
        row = conn.execute("SELECT current_schema() AS sc").fetchone()
        sc = row.get("sc") if isinstance(row, dict) else None
        if isinstance(sc, str) and tenant.valid_schema(sc):
            return sc
    except Exception:
        pass
    cur = tenant.current_schema()
    return cur if tenant.valid_schema(cur) else "public"


def _webhook_events_list(raw: Any) -> List[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = []
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if isinstance(x, str)]


# ---------------------------------------------------------------------------
# Webhook outbox
# ---------------------------------------------------------------------------
def upsert_webhook_due(conn: Any, delivery_id: Any, *, schema: Optional[str] = None,
                       delay_sec: float = 0.0, notify: bool = False) -> None:
    try:
        did = int(delivery_id)
    except (TypeError, ValueError):
        return
    if did <= 0:
        return
    try:
        ensure_tables()
        sc = _schema_from_conn(conn, schema)
        delay = max(0.0, float(delay_sec or 0.0))
        with conn.transaction():
            conn.execute(
                "INSERT INTO public.webhook_outbox (schema_name, delivery_id, next_attempt_at, updated_at) "
                "VALUES (%s, %s, now() + make_interval(secs => %s), now()) "
                "ON CONFLICT (schema_name, delivery_id) DO UPDATE SET "
                "next_attempt_at = EXCLUDED.next_attempt_at, updated_at = now()",
                (sc, did, delay),
            )
            if notify:
                conn.execute("SELECT pg_notify(%s, %s)", (WEBHOOK_NOTIFY_CHANNEL, sc))
    except Exception:
        pass


def delete_webhook_outbox(conn: Any, delivery_id: Any, *, schema: Optional[str] = None) -> None:
    try:
        did = int(delivery_id)
    except (TypeError, ValueError):
        return
    if did <= 0:
        return
    try:
        ensure_tables()
        sc = _schema_from_conn(conn, schema)
        with conn.transaction():
            conn.execute(
                "DELETE FROM public.webhook_outbox WHERE schema_name = %s AND delivery_id = %s",
                (sc, did),
            )
    except Exception:
        pass


def claim_due_webhooks(limit: int = 50, lease_sec: float = 120.0) -> List[Tuple[str, int]]:
    """Atomically claim due webhook deliveries across all tenants in O(log N)."""
    lim = max(1, min(int(limit or 50), 200))
    lease = max(10.0, float(lease_sec or 120.0))
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            rows = conn.execute(
                "WITH due AS ("
                "  SELECT schema_name, delivery_id FROM public.webhook_outbox "
                "  WHERE next_attempt_at <= now() "
                "  ORDER BY next_attempt_at ASC, schema_name ASC, delivery_id ASC "
                "  FOR UPDATE SKIP LOCKED LIMIT %s"
                ") "
                "UPDATE public.webhook_outbox o "
                "SET next_attempt_at = now() + make_interval(secs => %s), updated_at = now() "
                "FROM due "
                "WHERE o.schema_name = due.schema_name AND o.delivery_id = due.delivery_id "
                "RETURNING o.schema_name, o.delivery_id",
                (lim, lease),
            ).fetchall()
    return [(str(r["schema_name"]), int(r["delivery_id"])) for r in rows if tenant.valid_schema(r.get("schema_name"))]


def outbox_count() -> int:
    try:
        ensure_tables()
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT count(*) AS n FROM public.webhook_outbox").fetchone()
        return int((row or {}).get("n") or 0)
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Tenant schedules (lms_feed, lms_deadlines, review_due, retention)
# ---------------------------------------------------------------------------
def upsert_schedule(conn: Any, task_kind: str, target_id: Any = "", *,
                    schema: Optional[str] = None, delay_sec: float = 0.0,
                    only_if_missing: bool = False) -> None:
    try:
        ensure_tables()
        sc = _schema_from_conn(conn, schema)
        tk = str(task_kind or "").strip()[:40]
        tid = str(target_id if target_id is not None else "")[:80]
        delay = max(0.0, float(delay_sec or 0.0))
        if not tk:
            return
        with conn.transaction():
            if only_if_missing:
                conn.execute(
                    "INSERT INTO public.tenant_schedules (schema_name, task_kind, target_id, next_run_at, updated_at) "
                    "VALUES (%s, %s, %s, now() + make_interval(secs => %s), now()) "
                    "ON CONFLICT (schema_name, task_kind, target_id) DO NOTHING",
                    (sc, tk, tid, delay),
                )
            else:
                conn.execute(
                    "INSERT INTO public.tenant_schedules (schema_name, task_kind, target_id, next_run_at, updated_at) "
                    "VALUES (%s, %s, %s, now() + make_interval(secs => %s), now()) "
                    "ON CONFLICT (schema_name, task_kind, target_id) DO UPDATE SET "
                    "next_run_at = LEAST(public.tenant_schedules.next_run_at, EXCLUDED.next_run_at), "
                    "lease_owner = '', lease_expires_at = NULL, updated_at = now()",
                    (sc, tk, tid, delay),
                )
    except Exception:
        pass


def delete_schedule(conn: Any, task_kind: str, target_id: Any = "", *,
                    schema: Optional[str] = None) -> None:
    try:
        ensure_tables()
        sc = _schema_from_conn(conn, schema)
        with conn.transaction():
            conn.execute(
                "DELETE FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = %s AND target_id = %s",
                (sc, str(task_kind or "").strip()[:40], str(target_id if target_id is not None else "")[:80]),
            )
    except Exception:
        pass


def sync_webhook_schedules(conn: Any, *, schema: Optional[str] = None) -> None:
    """Keep ``review_due`` and ``lms_deadlines`` schedules registered iff matching webhooks exist."""
    try:
        ensure_tables()
        sc = _schema_from_conn(conn, schema)
        with conn.transaction():
            hooks = conn.execute(
                "SELECT events FROM webhook_endpoints WHERE enabled = TRUE"
            ).fetchall()
        wants_review = False
        wants_deadline = False
        for h in hooks:
            evs = _webhook_events_list(h.get("events"))
            if "*" in evs or "review_due" in evs:
                wants_review = True
            if "*" in evs or "deadline_due" in evs or "deadline_changed" in evs:
                wants_deadline = True
        if wants_review:
            upsert_schedule(conn, "review_due", "", schema=sc, delay_sec=0.0, only_if_missing=True)
        else:
            delete_schedule(conn, "review_due", "", schema=sc)
        if wants_deadline:
            upsert_schedule(conn, "lms_deadlines", "", schema=sc, delay_sec=0.0, only_if_missing=True)
        else:
            delete_schedule(conn, "lms_deadlines", "", schema=sc)
    except Exception:
        pass


def claim_due_schedules(task_kind: str, limit: int = 25, lease_sec: float = 300.0,
                        worker_id: str = "") -> List[Dict[str, Any]]:
    """Atomically claim due scheduled tasks across all tenants without scanning schemas."""
    lim = max(1, min(int(limit or 25), 200))
    lease = max(10.0, float(lease_sec or 300.0))
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            rows = conn.execute(
                "WITH due AS ("
                "  SELECT schema_name, task_kind, target_id FROM public.tenant_schedules "
                "  WHERE task_kind = %s AND next_run_at <= now() "
                "  AND (lease_expires_at IS NULL OR lease_expires_at <= now()) "
                "  ORDER BY next_run_at ASC, schema_name ASC, target_id ASC "
                "  FOR UPDATE SKIP LOCKED LIMIT %s"
                ") "
                "UPDATE public.tenant_schedules s "
                "SET lease_owner = %s, lease_expires_at = now() + make_interval(secs => %s), "
                "updated_at = now() "
                "FROM due "
                "WHERE s.schema_name = due.schema_name AND s.task_kind = due.task_kind "
                "AND s.target_id = due.target_id "
                "RETURNING s.schema_name, s.task_kind, s.target_id, s.last_sig",
                (str(task_kind), lim, str(worker_id or "")[:80], lease),
            ).fetchall()
    return [dict(r) for r in rows if tenant.valid_schema(r.get("schema_name"))]


def finish_schedule(schema: str, task_kind: str, target_id: Any = "", *,
                    delay_sec: float = 60.0, next_run_at: Any = None,
                    last_sig: Optional[str] = None, lease_owner: Optional[str] = None) -> None:
    if not tenant.valid_schema(schema):
        return
    try:
        ensure_tables()
        owner_clause = " AND lease_owner = %s" if lease_owner is not None else ""
        owner_args: Tuple[Any, ...] = (str(lease_owner),) if lease_owner is not None else ()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if next_run_at is not None:
                    if last_sig is not None:
                        conn.execute(
                            "UPDATE public.tenant_schedules "
                            "SET next_run_at = %s, last_sig = %s, lease_owner = '', lease_expires_at = NULL, "
                            "updated_at = now() "
                            "WHERE schema_name = %s AND task_kind = %s AND target_id = %s" + owner_clause,
                            (next_run_at, str(last_sig)[:120], schema, str(task_kind), str(target_id or "")) + owner_args,
                        )
                    else:
                        conn.execute(
                            "UPDATE public.tenant_schedules "
                            "SET next_run_at = %s, lease_owner = '', lease_expires_at = NULL, updated_at = now() "
                            "WHERE schema_name = %s AND task_kind = %s AND target_id = %s" + owner_clause,
                            (next_run_at, schema, str(task_kind), str(target_id or "")) + owner_args,
                        )
                else:
                    delay = max(1.0, float(delay_sec or 60.0))
                    if last_sig is not None:
                        conn.execute(
                            "UPDATE public.tenant_schedules "
                            "SET next_run_at = now() + make_interval(secs => %s), last_sig = %s, "
                            "lease_owner = '', lease_expires_at = NULL, updated_at = now() "
                            "WHERE schema_name = %s AND task_kind = %s AND target_id = %s" + owner_clause,
                            (delay, str(last_sig)[:120], schema, str(task_kind), str(target_id or "")) + owner_args,
                        )
                    else:
                        conn.execute(
                            "UPDATE public.tenant_schedules "
                            "SET next_run_at = now() + make_interval(secs => %s), "
                            "lease_owner = '', lease_expires_at = NULL, updated_at = now() "
                            "WHERE schema_name = %s AND task_kind = %s AND target_id = %s" + owner_clause,
                            (delay, schema, str(task_kind), str(target_id or "")) + owner_args,
                        )
    except Exception:
        pass


def drop_schedule(schema: str, task_kind: str, target_id: Any = "") -> None:
    try:
        ensure_tables()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "DELETE FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = %s AND target_id = %s",
                    (str(schema), str(task_kind), str(target_id or "")),
                )
    except Exception:
        pass


def retention_jitter_sec(schema: str, window_sec: int = 21600) -> float:
    """Deterministic per-tenant stagger so thousands of tenants do not prune simultaneously."""
    digest = hashlib.sha256(str(schema or "public").encode("utf-8")).digest()
    frac = int.from_bytes(digest[:4], "big") / float(2 ** 32)
    return max(30.0, frac * float(max(60, window_sec)))


def backfill_all() -> Dict[str, int]:
    """One-time idempotent startup sync for existing schemas into central index tables."""
    ensure_tables()
    counts = {"schemas": 0, "webhooks": 0, "feeds": 0, "schedules": 0}
    try:
        schemas = set(history_db.list_user_schemas())
    except Exception:
        schemas = {"public"}
    try:
        with history_db._raw_connect("public") as pconn:
            srows = pconn.execute(
                "SELECT DISTINCT n.nspname AS sc FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relname IN ('lms_feeds', 'webhook_endpoints', 'webhook_deliveries') "
                "AND c.relkind = 'r' AND (n.nspname = 'public' OR n.nspname LIKE 'u\\_%')"
            ).fetchall()
            for r in srows:
                sc = r.get("sc")
                if isinstance(sc, str) and tenant.valid_schema(sc):
                    schemas.add(sc)
    except Exception:
        pass
    for schema in sorted(schemas):
        if not tenant.valid_schema(schema):
            continue
        counts["schemas"] += 1
        tokens = tenant.activate(schema, None)
        try:
            with history_db._raw_connect(schema) as conn:
                with conn.transaction():
                    # Retention schedule with deterministic jitter (no thundering herd).
                    upsert_schedule(
                        conn, "retention", "", schema=schema,
                        delay_sec=retention_jitter_sec(schema), only_if_missing=True,
                    )
                    counts["schedules"] += 1
                    # Enabled webhook subscriptions -> review_due / lms_deadlines schedules.
                    try:
                        sync_webhook_schedules(conn, schema=schema)
                    except Exception:
                        pass
                    # Pending/failed webhook deliveries -> public.webhook_outbox.
                    try:
                        drows = conn.execute(
                            "SELECT id, GREATEST(0, EXTRACT(EPOCH FROM (COALESCE(next_attempt_at, now()) - now()))) AS delay "
                            "FROM webhook_deliveries "
                            "WHERE status IN ('pending', 'failed') AND attempts < max_attempts"
                        ).fetchall()
                        for dr in drows:
                            upsert_webhook_due(
                                conn, int(dr["id"]), schema=schema, delay_sec=float(dr.get("delay") or 0.0)
                            )
                            counts["webhooks"] += 1
                    except Exception:
                        pass
                    # Enabled LMS ICS feeds -> public.tenant_schedules.
                    try:
                        frows = conn.execute(
                            "SELECT id, GREATEST(0, EXTRACT(EPOCH FROM (COALESCE(next_fetch_at, now()) - now()))) AS delay "
                            "FROM lms_feeds WHERE enabled = TRUE AND source = 'ics'"
                        ).fetchall()
                        for fr in frows:
                            upsert_schedule(
                                conn, "lms_feed", str(int(fr["id"])), schema=schema,
                                delay_sec=float(fr.get("delay") or 0.0), only_if_missing=True,
                            )
                            counts["feeds"] += 1
                    except Exception:
                        pass
        except Exception:
            continue
        finally:
            tenant.reset(tokens)
    return counts
