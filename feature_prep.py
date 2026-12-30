#!/usr/bin/env python3
"""HTTP feature routes for the MCQ Machine (Prep).

Authenticated routes (tenant-scoped by tutor_app before dispatch):

    GET  /api/prep/home
    GET  /api/prep/search?q=
    GET  /api/prep/exams/<slug>
    GET  /api/prep/sessions/<uuid>/current
    GET  /api/prep/health
    POST /api/prep/sessions                  {scope, limit?}
    POST /api/prep/sessions/<uuid>/next      {limit?}
    POST /api/prep/sessions/<uuid>/answer    {ord, choice, elapsed_ms?}
    POST /api/prep/sessions/<uuid>/end
    POST /api/prep/sessions/<uuid>/continue
    POST /api/prep/items/<id>/report         {reason_code, note?, session_id?}

All foreground routes are PostgreSQL-only; they never call an LLM or ETA worker.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import flags
import history_db
import prep_service
import tenant

PRIORITY = 30

_SESSION_RE = re.compile(r"^/api/prep/sessions/([0-9a-fA-F-]{32,36})/(current|next|answer|end|continue)$")
_EXAM_RE = re.compile(r"^/api/prep/exams/([a-z0-9][a-z0-9-]{0,80})$")
_ITEM_REPORT_RE = re.compile(r"^/api/prep/items/([0-9]{1,18})/report$")


def _flag_on() -> bool:
    return flags.flag("ZIVO_PREP", True)


def _send(handler: Any, code: int, body: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> None:
    try:
        handler._send(code, body, extra_headers=headers or None)
    except TypeError:
        handler._send(code, body)


def _send_error(handler: Any, status: int, code: str, message: str,
                extra: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> None:
    body: Dict[str, Any] = {"ok": False, "error": message, "error_code": code}
    if extra:
        body.update(extra)
    _send(handler, status, body, headers)


def _query(handler: Any) -> Dict[str, Any]:
    try:
        raw = str(getattr(handler, "path", "") or "")
        return parse_qs(urlparse(raw).query)
    except Exception:
        return {}


def _first(q: Dict[str, Any], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    return str(vals[0]) if vals else default


def _rate_limit(bucket: str, limit_default: int, env_name: str, window_sec: int = 60) -> None:
    raw = str(os.environ.get(env_name) or "").strip()
    try:
        limit = int(raw) if raw else int(limit_default)
    except (TypeError, ValueError):
        limit = int(limit_default)
    res = history_db.consume_rate_limit(bucket, tenant.current_schema(), limit, window_sec)
    if not res.get("ok"):
        raise prep_service.PrepError(
            429, "rate_limited", "Too many requests. Wait a moment and try again.",
            {"retry_after": res.get("retry_after_sec") or window_sec},
        )


def _handle_errors(handler: Any, fn: Any) -> None:
    try:
        body = fn()
        _send(handler, 200, body)
    except prep_service.PrepError as exc:
        _send_error(handler, exc.status, exc.code, exc.message, exc.extra)
    except ValueError as exc:
        _send_error(handler, 400, "invalid_request", str(exc)[:300])
    except Exception as exc:
        print("[prep] route failed: %r" % (exc,), flush=True)
        _send_error(handler, 503, "unavailable", "Practice is unavailable right now.")


def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    if not path.startswith("/api/prep"):
        return False
    if not _flag_on():
        _send_error(handler, 404, "feature_disabled", "Practice is disabled.")
        return True
    q = _query(handler)
    if path in ("/api/prep/home", "/api/prep/home/"):
        _handle_errors(handler, prep_service.home)
        return True
    if path == "/api/prep/search":
        _handle_errors(handler, lambda: prep_service.search(_first(q, "q", "")))
        return True
    if path == "/api/prep/health":
        _handle_errors(handler, prep_service.health)
        return True
    m = _EXAM_RE.fullmatch(path)
    if m:
        _handle_errors(handler, lambda: prep_service.exam_detail(m.group(1)))
        return True
    m = _SESSION_RE.fullmatch(path)
    if m and m.group(2) == "current":
        _handle_errors(handler, lambda: prep_service.current_session(m.group(1)))
        return True
    _send_error(handler, 404, "not_found", "Route not found.")
    return True


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path = str(path or "")
    if not path.startswith("/api/prep"):
        return False
    if not _flag_on():
        _send_error(handler, 404, "feature_disabled", "Practice is disabled.")
        return True
    if path in ("/api/prep/sessions", "/api/prep/sessions/"):
        if not isinstance(data, dict):
            _send_error(handler, 400, "invalid_request", "Body must be an object.")
            return True
        scope = data.get("scope") if isinstance(data.get("scope"), dict) else data
        _handle_errors(handler, lambda: prep_service.start_session(scope, data.get("limit")))
        return True
    m = _SESSION_RE.fullmatch(path)
    if m:
        sid, action = m.group(1), m.group(2)
        if action == "next":
            limit = data.get("limit") if isinstance(data, dict) else None
            _handle_errors(handler, lambda: prep_service.next_batch(sid, limit))
        elif action == "answer":
            _handle_errors(handler, lambda: prep_service.answer_question(sid, data))
        elif action == "end":
            _handle_errors(handler, lambda: prep_service.end_session(sid))
        elif action == "continue":
            _handle_errors(handler, lambda: prep_service.continue_session(sid))
        return True
    m = _ITEM_REPORT_RE.fullmatch(path)
    if m:
        try:
            _rate_limit("prep_report", 30, "ZIVO_PREP_REPORT_PER_MIN", 60)
            _handle_errors(handler, lambda: prep_service.report_item(m.group(1), data))
        except prep_service.PrepError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra)
        return True
    _send_error(handler, 404, "not_found", "Route not found.")
    return True
