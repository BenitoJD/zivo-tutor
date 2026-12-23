#!/usr/bin/env python3
"""Feature routes for Workstream G: API tokens, webhook console, LMS sync and busy blocks.

Routes are dispatched by feature_routes after tutor_app auth and tenant activation
(or before auth for public routes). Token routes are cookie-only and reject any
request marked as bearer via ``handler._auth_via``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

import api_tokens
import history_db
import lms_sync
import tenant
import webhook_queue

PRIORITY = 80


def _send(handler, code: int, body: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None):
    try:
        handler._send(code, body, extra_headers=extra_headers)
    except TypeError:
        handler._send(code, body)


def _is_bearer(handler) -> bool:
    via = getattr(handler, "_auth_via", None)
    if not via:
        auth = getattr(handler, "_auth", None)
        if isinstance(auth, dict):
            via = auth.get("via")
    if not via:
        via = getattr(handler, "auth_via", None)
    return isinstance(via, str) and via.strip().lower() == "bearer"


def _reject_bearer(handler) -> bool:
    if _is_bearer(handler):
        _send(handler, 403, {
            "ok": False,
            "error": "This route requires a signed-in browser session and does not accept API tokens",
            "error_code": "cookie_required",
        })
        return True
    return False


def _query(handler) -> Dict[str, list]:
    try:
        return parse_qs(urlsplit(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _q_int(q: Dict[str, list], name: str, default: int, low: int, high: int) -> int:
    raw = (q.get(name) or [None])[0]
    try:
        value = int(raw) if raw is not None and raw != "" else default
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name)
    if value < low or value > high:
        raise ValueError("%s must be between %d and %d" % (name, low, high))
    return value


def _db_error(handler, where: str, exc: Exception):
    print("[integrations] %s failed: %r" % (where, exc), flush=True)
    _send(handler, 503, {"ok": False, "error": "History database unavailable: " + str(exc)[:200]})


def handle_get(handler, path: str) -> bool:
    try:
        if path == "/api/tokens":
            if _reject_bearer(handler):
                return True
            tokens = api_tokens.list_tokens()
            _send(handler, 200, {"ok": True, "tokens": tokens, "scopes": list(api_tokens.ALLOWED_SCOPES)})
            return True

        m = re.fullmatch(r"/api/hooks/(\d{1,12})/deliveries", path)
        if m:
            try:
                hid = int(m.group(1))
                limit = _q_int(_query(handler), "limit", 50, 1, 200)
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:200]})
                return True
            rows = webhook_queue.list_deliveries(hid, limit=limit)
            if rows is None:
                _send(handler, 404, {"ok": False, "error": "webhook not found"})
                return True
            _send(handler, 200, {"ok": True, "hook_id": hid, "deliveries": rows, "limit": limit})
            return True

        if path == "/api/hook_deliveries":
            try:
                q = _query(handler)
                limit = _q_int(q, "limit", 100, 1, 200)
                status_raw = (q.get("status") or [""])[0]
                status = str(status_raw).strip().lower() or None
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:200]})
                return True
            rows = webhook_queue.list_all_deliveries(status=status, limit=limit)
            _send(handler, 200, {"ok": True, "deliveries": rows})
            return True

        if path == "/api/calendar/busy":
            try:
                days = _q_int(_query(handler), "days", 30, 1, 365)
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:200]})
                return True
            with history_db._connect() as conn:
                blocks = lms_sync.list_busy_blocks(conn, days=days)
            _send(handler, 200, {"ok": True, "days": days, "blocks": blocks, "count": len(blocks)})
            return True
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
        return True
    except Exception as exc:
        _db_error(handler, "get " + path, exc)
        return True
    return False


def handle_post_json(handler, path: str, data: Any) -> bool:
    try:
        if path == "/api/tokens":
            if _reject_bearer(handler):
                return True
            if not isinstance(data, dict):
                _send(handler, 400, {"ok": False, "error": "token payload must be an object"})
                return True
            try:
                created = api_tokens.create_token(
                    tenant.current_schema(),
                    data.get("name"),
                    data.get("scopes"),
                    data.get("expires_days"),
                )
            except api_tokens.TokenLimitError as exc:
                _send(handler, 429, {"ok": False, "error": str(exc)[:240], "error_code": "token_limit"})
                return True
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
                return True
            _send(handler, 200, {
                "ok": True, "token": created["token"], "token_meta": created["token_meta"],
            }, extra_headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
            return True

        m = re.fullmatch(r"/api/hook_deliveries/(\d{1,12})/retry", path)
        if m:
            did = int(m.group(1))
            try:
                updated = webhook_queue.retry_delivery(did)
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
                return True
            if updated is None:
                _send(handler, 404, {"ok": False, "error": "delivery not found"})
                return True
            _send(handler, 200, {"ok": True, "delivery": updated})
            return True

        m = re.fullmatch(r"/api/lms/feeds/(\d{1,12})/sync", path)
        if m:
            fid = int(m.group(1))
            with history_db._connect() as conn:
                result = lms_sync.sync_feed(conn, fid)
            if result is None:
                _send(handler, 404, {"ok": False, "error": "feed not found"})
                return True
            _send(handler, 200, result)
            return True

        if path == "/api/calendar/busy":
            if not isinstance(data, dict):
                _send(handler, 400, {"ok": False, "error": "busy calendar payload must be an object"})
                return True
            ics = data.get("ics")
            if not isinstance(ics, str) or not ics.strip():
                _send(handler, 400, {"ok": False, "error": "ics text is required"})
                return True
            try:
                size = len(ics.encode("utf-8"))
            except Exception:
                _send(handler, 400, {"ok": False, "error": "ics text is invalid"})
                return True
            if size > lms_sync.MAX_BUSY_ICS_BYTES:
                _send(handler, 413, {
                    "ok": False, "error": "ICS calendar is larger than 400 KB",
                    "error_code": "too_large",
                })
                return True
            try:
                blocks = lms_sync.parse_busy_ics(ics)
            except lms_sync.IcsTooLargeError as exc:
                _send(handler, 413, {"ok": False, "error": str(exc)[:200], "error_code": "too_large"})
                return True
            except ValueError as exc:
                _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
                return True
            with history_db._connect() as conn:
                imported = lms_sync.import_busy_blocks(conn, blocks)
            _send(handler, 200, {
                "ok": True, "imported": imported["imported"], "count": imported["count"],
            })
            return True
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
        return True
    except Exception as exc:
        _db_error(handler, "post " + path, exc)
        return True
    return False


def handle_delete(handler, path: str) -> bool:
    try:
        m = re.fullmatch(r"/api/tokens/(\d{1,12})", path)
        if m:
            if _reject_bearer(handler):
                return True
            tid = int(m.group(1))
            meta = api_tokens.revoke_token(tid)
            if meta is None:
                _send(handler, 404, {"ok": False, "error": "token not found"})
                return True
            _send(handler, 200, {"ok": True, "id": tid, "revoked": True, "token": meta})
            return True

        if path == "/api/calendar/busy":
            with history_db._connect() as conn:
                deleted = lms_sync.clear_busy_blocks(conn)
            _send(handler, 200, {"ok": True, "deleted": deleted, "cleared": True})
            return True
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": str(exc)[:240]})
        return True
    except Exception as exc:
        _db_error(handler, "delete " + path, exc)
        return True
    return False
