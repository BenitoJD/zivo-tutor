#!/usr/bin/env python3
"""Durable webhook delivery queue for Zivo.

Events are stored as pending rows in each tenant's ``webhook_deliveries`` table
for matching enabled endpoints. Delivery reuses ``event_hub`` signature, SSRF
validation, pinned connections and redirect rejection. Retries use exponential
backoff capped at 6 hours; after 5 attempts a delivery becomes dead.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import event_hub
import history_db
import tenant

MAX_PAYLOAD_BYTES = 4096
DEFAULT_MAX_ATTEMPTS = 5
DELIVER_TIMEOUT = 4.0
BASE_BACKOFF_SEC = 30
MAX_BACKOFF_SEC = 6 * 3600
RETRY_LEASE_SEC = 120
VALID_STATUSES = ("pending", "delivered", "failed", "dead")


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def _json_safe(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return value
    if depth >= 6:
        return str(value)[:200]
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= 50:
                break
            out[str(key)[:80]] = _json_safe(item, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        try:
            items = list(value)[:50]
        except Exception:
            items = []
        return [_json_safe(item, depth + 1) for item in items]
    return str(value)[:500]


def _trim_strings(value: Any, limit: int) -> Any:
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, list):
        return [_trim_strings(item, limit) for item in value]
    if isinstance(value, dict):
        return {str(k)[:80]: _trim_strings(v, limit) for k, v in value.items()}
    return value


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def cap_payload(payload: Any, max_bytes: int = MAX_PAYLOAD_BYTES) -> Any:
    """Return a JSON-safe payload whose serialized form stays under ~4 KB."""
    clean = _json_safe(payload if isinstance(payload, dict) else {"value": payload})
    try:
        if len(_dump(clean).encode("utf-8")) <= max_bytes:
            return clean
    except Exception:
        clean = {}
    for limit in (200, 100, 50, 20):
        trimmed = _trim_strings(clean, limit)
        try:
            if len(_dump(trimmed).encode("utf-8")) <= max_bytes:
                return trimmed
        except Exception:
            continue
        if isinstance(trimmed, dict):
            keys = list(trimmed.keys())
            while keys and len(_dump(trimmed).encode("utf-8")) > max_bytes:
                trimmed.pop(keys.pop(), None)
            try:
                if len(_dump(trimmed).encode("utf-8")) <= max_bytes:
                    return trimmed
            except Exception:
                pass
    try:
        raw = _dump(clean)
    except Exception:
        raw = "{}"
    preview = raw[: max(0, max_bytes - 64)]
    out = {"truncated": True, "preview": preview}
    while len(preview) > 0:
        try:
            if len(_dump(out).encode("utf-8")) <= max_bytes:
                return out
        except Exception:
            pass
        preview = preview[: max(0, len(preview) // 2)]
        out = {"truncated": True, "preview": preview}
    return {"truncated": True}


def _hook_events(raw: Any) -> List[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = []
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if isinstance(x, str)]


def enqueue_event(conn, event_name: Any, payload: Any = None, dedupe_key: Any = None) -> int:
    """Insert pending deliveries for matching enabled webhooks; return inserted count."""
    name = str(event_name or "").strip()[:64]
    if not name:
        return 0
    dkey: Optional[str] = None
    if dedupe_key is not None:
        dkey = str(dedupe_key).strip()[:200] or None
    safe_payload = cap_payload(payload if payload is not None else {})
    hooks = conn.execute(
        "SELECT id, events FROM webhook_endpoints WHERE enabled = TRUE ORDER BY id ASC"
    ).fetchall()
    inserted = 0
    for hook in hooks:
        events = _hook_events(hook.get("events"))
        if "*" not in events and name not in events:
            continue
        row = conn.execute(
            "INSERT INTO webhook_deliveries (webhook_id, event_name, dedupe_key, payload, status, next_attempt_at) "
            "VALUES (%s, %s, %s, %s, 'pending', now()) "
            "ON CONFLICT (webhook_id, dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING "
            "RETURNING id",
            (int(hook["id"]), name, dkey, history_db._jsonb(safe_payload)),
        ).fetchone()
        if row:
            inserted += 1
            try:
                import central_scheduler
                central_scheduler.upsert_webhook_due(conn, int(row["id"]), delay_sec=0.0, notify=True)
            except Exception:
                pass
    return inserted


def emit_event(conn, event_name: Any, payload: Any = None, dedupe_key: Any = None) -> int:
    """Alias for enqueue_event used by event dispatch hooks."""
    return enqueue_event(conn, event_name, payload, dedupe_key=dedupe_key)


def event_mark_once(conn, kind: Any, dedupe_key: Any) -> bool:
    """Atomically claim an event_marks key; True when newly inserted."""
    k = str(kind or "").strip()[:64]
    key = str(dedupe_key or "").strip()[:200]
    if not k or not key:
        return False
    row = conn.execute(
        "INSERT INTO event_marks (kind, dedupe_key) VALUES (%s, %s) "
        "ON CONFLICT (kind, dedupe_key) DO NOTHING RETURNING dedupe_key",
        (k, key),
    ).fetchone()
    return row is not None


def _delivery_public(row: Dict[str, Any]) -> Dict[str, Any]:
    payload = row.get("payload")
    if not isinstance(payload, (dict, list)):
        payload = {}
    out = {
        "id": int(row.get("id") or 0),
        "webhook_id": int(row.get("webhook_id") or 0),
        "event_name": str(row.get("event_name") or ""),
        "dedupe_key": row.get("dedupe_key"),
        "payload": payload,
        "status": str(row.get("status") or "pending"),
        "http_status": int(row["http_status"]) if row.get("http_status") is not None else None,
        "error": str(row.get("error") or ""),
        "attempts": int(row.get("attempts") or 0),
        "max_attempts": int(row.get("max_attempts") or DEFAULT_MAX_ATTEMPTS),
        "next_attempt_at": _iso(row.get("next_attempt_at")),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "delivered_at": _iso(row.get("delivered_at")),
    }
    if row.get("hook_url") is not None:
        out["url"] = str(row.get("hook_url") or "")
    return out


def _validate_id(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("invalid delivery id")
    try:
        ident = int(value)
    except (TypeError, ValueError):
        raise ValueError("invalid delivery id")
    if ident <= 0:
        raise ValueError("invalid delivery id")
    return ident


def list_deliveries(hook_id: Any, limit: Any = 50) -> Optional[List[Dict[str, Any]]]:
    """List deliveries for one hook in the current tenant; None when hook is missing."""
    hid = _validate_id(hook_id)
    try:
        lim = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        lim = 50
    with history_db._raw_connect(tenant.current_schema()) as conn:
        hook = conn.execute("SELECT id FROM webhook_endpoints WHERE id = %s", (hid,)).fetchone()
        if not hook:
            return None
        rows = conn.execute(
            "SELECT * FROM webhook_deliveries WHERE webhook_id = %s ORDER BY created_at DESC, id DESC LIMIT %s",
            (hid, lim),
        ).fetchall()
    return [_delivery_public(r) for r in rows]


def list_all_deliveries(status: Any = None, limit: Any = 100) -> List[Dict[str, Any]]:
    """List deliveries across hooks in the current tenant, optionally by status."""
    clean_status: Optional[str] = None
    if status is not None and str(status).strip():
        clean_status = str(status).strip().lower()
        if clean_status not in VALID_STATUSES:
            raise ValueError("status must be one of: %s" % ", ".join(VALID_STATUSES))
    try:
        lim = max(1, min(int(limit or 100), 200))
    except (TypeError, ValueError):
        lim = 100
    with history_db._raw_connect(tenant.current_schema()) as conn:
        if clean_status:
            rows = conn.execute(
                "SELECT d.*, w.url AS hook_url FROM webhook_deliveries d "
                "JOIN webhook_endpoints w ON w.id = d.webhook_id "
                "WHERE d.status = %s ORDER BY d.created_at DESC, d.id DESC LIMIT %s",
                (clean_status, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT d.*, w.url AS hook_url FROM webhook_deliveries d "
                "JOIN webhook_endpoints w ON w.id = d.webhook_id "
                "ORDER BY d.created_at DESC, d.id DESC LIMIT %s",
                (lim,),
            ).fetchall()
    return [_delivery_public(r) for r in rows]


def retry_delivery(delivery_id: Any) -> Optional[Dict[str, Any]]:
    """Reset a non-delivered row to pending with a fresh retry budget."""
    did = _validate_id(delivery_id)
    with history_db._raw_connect(tenant.current_schema()) as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT d.* FROM webhook_deliveries d JOIN webhook_endpoints w ON w.id = d.webhook_id "
                "WHERE d.id = %s FOR UPDATE OF d",
                (did,),
            ).fetchone()
            if not row:
                return None
            if row.get("status") == "delivered":
                raise ValueError("delivery already delivered")
            updated = conn.execute(
                "UPDATE webhook_deliveries SET status = 'pending', attempts = 0, error = '', "
                "http_status = NULL, next_attempt_at = now(), delivered_at = NULL, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (did,),
            ).fetchone()
            if updated:
                try:
                    import central_scheduler
                    central_scheduler.upsert_webhook_due(conn, did, delay_sec=0.0, notify=True)
                except Exception:
                    pass
    return _delivery_public(updated) if updated else None


def _delivery_result(updated: Optional[Dict[str, Any]], ok: bool, error: Any = None,
                     skipped: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": bool(ok),
        "delivery": _delivery_public(updated) if updated else None,
        "http_status": int(updated["http_status"]) if updated and updated.get("http_status") is not None else None,
        "error": None if ok else (str(error) if error else ((updated or {}).get("error") or "delivery failed")),
    }
    if skipped:
        out["skipped"] = True
    return out


def _resolve_schema(schema: Any = None) -> str:
    if isinstance(schema, str) and tenant.valid_schema(schema):
        return schema
    return tenant.current_schema()


def deliver_one(delivery_id: Any, schema: Any = None) -> Optional[Dict[str, Any]]:
    """Deliver one queued row, updating status, attempts, headers result and backoff."""
    try:
        did = _validate_id(delivery_id)
    except ValueError:
        return None
    sc = _resolve_schema(schema)
    with history_db._raw_connect(sc) as conn:
        row = conn.execute(
            "SELECT d.*, w.url AS hook_url, w.secret AS hook_secret, w.enabled AS hook_enabled "
            "FROM webhook_deliveries d JOIN webhook_endpoints w ON w.id = d.webhook_id WHERE d.id = %s",
            (did,),
        ).fetchone()
        if not row:
            try:
                import central_scheduler
                central_scheduler.delete_webhook_outbox(conn, did, schema=sc)
            except Exception:
                pass
            return None
        status = str(row.get("status") or "pending")
        if status in ("delivered", "dead"):
            try:
                import central_scheduler
                central_scheduler.delete_webhook_outbox(conn, did, schema=sc)
            except Exception:
                pass
            return _delivery_result(row, status == "delivered", row.get("error"), skipped=True)
        if not bool(row.get("hook_enabled")):
            updated = conn.execute(
                "UPDATE webhook_deliveries SET error = %s, next_attempt_at = now() + interval '60 seconds', "
                "updated_at = now() WHERE id = %s RETURNING *",
                ("webhook endpoint is disabled", did),
            ).fetchone()
            try:
                import central_scheduler
                central_scheduler.upsert_webhook_due(conn, did, schema=sc, delay_sec=60.0)
            except Exception:
                pass
            return _delivery_result(updated, False, "webhook endpoint is disabled", skipped=True)
        hook_url = row.get("hook_url") or ""
        hook_secret = row.get("hook_secret") or ""
        attempts_prev = int(row.get("attempts") or 0)
        max_attempts = int(row.get("max_attempts") or DEFAULT_MAX_ATTEMPTS) or DEFAULT_MAX_ATTEMPTS
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        event = {
            "id": int(row["id"]),
            "name": str(row.get("event_name") or ""),
            "created_at": _iso(row.get("created_at")) or datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
    # Perform outbound HTTP delivery outside any database transaction/connection.
    try:
        result = event_hub.deliver_webhook(hook_url, event, hook_secret, timeout=DELIVER_TIMEOUT)
    except Exception as exc:
        result = {"ok": False, "status": None, "error": str(exc)[:160]}
    ok = bool(result.get("ok"))
    http_raw = result.get("status")
    http_status = int(http_raw) if isinstance(http_raw, int) and not isinstance(http_raw, bool) else None
    attempts_new = attempts_prev + 1
    with history_db._raw_connect(sc) as conn:
        if ok:
            updated = conn.execute(
                "UPDATE webhook_deliveries SET status = 'delivered', attempts = %s, http_status = %s, "
                "error = '', delivered_at = now(), next_attempt_at = NULL, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts_new, http_status, did),
            ).fetchone()
            try:
                import central_scheduler
                central_scheduler.delete_webhook_outbox(conn, did, schema=sc)
            except Exception:
                pass
            return _delivery_result(updated, True)
        err = str(result.get("error") or (("HTTP %s" % http_status) if http_status else "delivery failed"))[:300]
        if attempts_new >= max_attempts:
            updated = conn.execute(
                "UPDATE webhook_deliveries SET status = 'dead', attempts = %s, http_status = %s, "
                "error = %s, next_attempt_at = NULL, updated_at = now() WHERE id = %s RETURNING *",
                (attempts_new, http_status, err, did),
            ).fetchone()
            try:
                import central_scheduler
                central_scheduler.delete_webhook_outbox(conn, did, schema=sc)
            except Exception:
                pass
        else:
            delay = min(MAX_BACKOFF_SEC, BASE_BACKOFF_SEC * (2 ** min(attempts_new, 20)))
            updated = conn.execute(
                "UPDATE webhook_deliveries SET status = 'failed', attempts = %s, http_status = %s, "
                "error = %s, next_attempt_at = now() + make_interval(secs => %s), updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts_new, http_status, err, delay, did),
            ).fetchone()
            try:
                import central_scheduler
                central_scheduler.upsert_webhook_due(conn, did, schema=sc, delay_sec=float(delay))
            except Exception:
                pass
        return _delivery_result(updated, False, err)


def process_due(limit: Any = 10, schema: Any = None) -> List[Dict[str, Any]]:
    """Claim due pending/failed rows with SKIP LOCKED and deliver them."""
    try:
        lim = max(1, min(int(limit or 10), 100))
    except (TypeError, ValueError):
        lim = 10
    sc = _resolve_schema(schema)
    with history_db._raw_connect(sc) as conn:
        with conn.transaction():
            rows = conn.execute(
                "SELECT id FROM webhook_deliveries "
                "WHERE status IN ('pending', 'failed') AND attempts < max_attempts "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= now()) "
                "ORDER BY next_attempt_at ASC NULLS FIRST, id ASC LIMIT %s FOR UPDATE SKIP LOCKED",
                (lim,),
            ).fetchall()
            ids = [int(r["id"]) for r in rows]
            if ids:
                conn.execute(
                    "UPDATE webhook_deliveries SET next_attempt_at = now() + make_interval(secs => %s), "
                    "updated_at = now() WHERE id = ANY(%s)",
                    (RETRY_LEASE_SEC, ids),
                )
                try:
                    import central_scheduler
                    for did in ids:
                        central_scheduler.upsert_webhook_due(conn, did, schema=sc, delay_sec=RETRY_LEASE_SEC)
                except Exception:
                    pass
    results: List[Dict[str, Any]] = []
    for did in ids:
        try:
            res = deliver_one(did, schema=sc)
        except Exception as exc:
            res = {"ok": False, "error": str(exc)[:200], "delivery": None}
        if res is not None:
            results.append(res)
    return results


def deliver_pending(limit: Any = 10, schema: Any = None) -> List[Dict[str, Any]]:
    """Worker entry point: deliver due queued webhook rows for one tenant schema."""
    return process_due(limit=limit, schema=schema)


def _run_with_conn(conn, fn):
    if conn is not None:
        return fn(conn)
    with history_db._raw_connect(tenant.current_schema()) as own:
        return fn(own)


def prune_deliveries(days: Any = 30, per_hook: Any = 200, conn=None) -> int:
    """Delete deliveries older than ``days`` and beyond ``per_hook`` newest per endpoint."""
    try:
        d = max(1, int(days or 30))
    except (TypeError, ValueError):
        d = 30
    try:
        cap = max(1, int(per_hook or 200))
    except (TypeError, ValueError):
        cap = 200

    def _run(c):
        r1 = c.execute(
            "DELETE FROM webhook_deliveries WHERE created_at < now() - make_interval(days => %s)",
            (d,),
        )
        r2 = c.execute(
            "DELETE FROM webhook_deliveries d USING ("
            "SELECT id FROM ("
            "SELECT id, row_number() OVER (PARTITION BY webhook_id ORDER BY created_at DESC, id DESC) AS rn "
            "FROM webhook_deliveries"
            ") ranked WHERE rn > %s"
            ") old WHERE d.id = old.id",
            (cap,),
        )
        return int(r1.rowcount or 0) + int(r2.rowcount or 0)

    return int(_run_with_conn(conn, _run))


def prune_event_marks(days: Any = 60, conn=None) -> int:
    """Delete event_marks rows older than ``days``."""
    try:
        d = max(1, int(days or 60))
    except (TypeError, ValueError):
        d = 60

    def _run(c):
        res = c.execute(
            "DELETE FROM event_marks WHERE created_at < now() - make_interval(days => %s)",
            (d,),
        )
        return int(res.rowcount or 0)

    return int(_run_with_conn(conn, _run))
