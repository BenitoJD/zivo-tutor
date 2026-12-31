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
    POST /api/prep/coach                     {message, history?, context?, stream?}

All foreground routes are PostgreSQL-only; they never call an LLM or ETA worker.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import flags
import history_db
import prep_coach
import prep_service
import tenant

PRIORITY = 30

_SESSION_RE = re.compile(r"^/api/prep/sessions/([0-9a-fA-F-]{32,36})/(current|next|answer|end|continue)$")
_EXAM_RE = re.compile(r"^/api/prep/exams/([a-z0-9][a-z0-9-]{0,80})$")
_EXAM_ANALYSIS_RE = re.compile(r"^/api/prep/exams/([a-z0-9][a-z0-9-]{0,80})/analysis$")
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
    if path in ("/api/prep/current-affairs", "/api/prep/current-affairs/"):
        params = {}
        for key in ("period", "date", "day", "week", "week_start", "month", "year", "from", "to"):
            val = _first(q, key, "")
            if val:
                params[key] = val
        _handle_errors(handler, lambda: prep_service.current_affairs_overview(params))
        return True
    if path in ("/api/prep/previous-year", "/api/prep/previous-year/"):
        params = {}
        for key in ("exam_slug", "exam", "year", "paper_slug"):
            val = _first(q, key, "")
            if val:
                params[key] = val
        _handle_errors(handler, lambda: prep_service.previous_year_overview(params))
        return True
    if path == "/api/prep/health":
        _handle_errors(handler, prep_service.health)
        return True
    m = _EXAM_ANALYSIS_RE.fullmatch(path)
    if m:
        _handle_errors(handler, lambda: prep_service.exam_analysis_view(m.group(1)))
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



def _coach_context(data: Dict[str, Any]) -> tuple:
    """Parse the optional open-question reference; only ids come from the browser."""
    raw = data.get("context")
    if not isinstance(raw, dict):
        return None, ""
    if all(raw.get(k) is None for k in ("session_id", "ord", "item_id")):
        return None, prep_coach.clean_inline(raw.get("label") or "", 120)
    if any(raw.get(k) is None or raw.get(k) == "" for k in ("session_id", "ord", "item_id")):
        raise prep_service.PrepError(400, "invalid_context", "Question context is incomplete.")
    dossier = prep_service.coach_dossier(raw.get("session_id"), raw.get("ord"), raw.get("item_id"))
    return dossier, prep_coach.clean_inline(raw.get("label") or "", 120)


def _reply_fingerprint(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _coach_turn(dossier: Optional[Dict[str, Any]], history: Any, message: str,
                desk_label: str, on_progress: Any = None) -> tuple:
    """Run the LLM coach, falling back to a deterministic grounded answer."""
    prompt = prep_coach.build_prompt(dossier, history, message, desk_label=desk_label)
    try:
        result = prep_coach.run_coach(prompt, on_progress=on_progress)
        reply = prep_coach.clean_reply((result or {}).get("text") or "")
        if not reply:
            raise RuntimeError("coach returned an empty reply")
        prev_key = ""
        for row in reversed(history if isinstance(history, list) else []):
            if isinstance(row, dict) and row.get("role") == "assistant" and row.get("content"):
                prev_key = _reply_fingerprint(row.get("content"))
                break
        if prev_key and _reply_fingerprint(reply) == prev_key:
            raise RuntimeError("coach repeated its previous reply")
        return reply, False, {
            "seconds": round(float((result or {}).get("seconds") or 0.0), 2),
            "stop_reason": str((result or {}).get("stop_reason") or "")[:40],
        }
    except Exception as exc:
        print("[prep] coach grounded fallback: %r" % (exc,), flush=True)
        reply = prep_coach.fallback_reply(dossier, message, desk_label=desk_label)
        return reply, True, {"reason": str(exc)[:160]}


def _coach_answer_payload(dossier: Optional[Dict[str, Any]], fallback: bool, meta: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "fallback": bool(fallback),
        "meta": meta if isinstance(meta, dict) else {},
        "question": ({"ord": dossier.get("ord"), "item_id": dossier.get("item_id"),
                      "qno": dossier.get("qno"), "topic": dossier.get("topic")} if dossier else None),
    }


def _handle_coach(handler: Any, data: Any) -> None:
    if not isinstance(data, dict):
        raise prep_service.PrepError(400, "invalid_request", "Body must be an object.")
    message = prep_coach.clean_message(data.get("message"))
    history = prep_coach.clean_history(data.get("history"))
    dossier, desk_label = _coach_context(data)
    _rate_limit("prep_coach", 30, "ZIVO_PREP_COACH_PER_MIN", 60)
    gate = getattr(handler, "_quota_gate", None)
    if callable(gate):
        try:
            if not gate("chat_turns", 1):
                return
        except Exception as exc:
            print("[prep] coach quota gate failed: %r" % (exc,), flush=True)
    stream = data.get("stream") is True
    begin = getattr(handler, "_sse_begin", None)
    emit = getattr(handler, "_sse_emit", None)
    if stream and callable(begin) and callable(emit):
        try:
            begin({"mode": "coach", "fallback": False,
                   "question": ({"qno": dossier.get("qno")} if dossier else None)})
        except Exception as exc:
            print("[prep] coach stream begin failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "The coach is unavailable right now.")
            return
        progress = getattr(handler, "_sse_answer_progress", None)

        def _on_progress(ev: Any) -> None:
            if not isinstance(ev, dict):
                return
            if ev.get("type") == "answer":
                if ev.get("reset"):
                    clean_ev = {"type": "answer", "reset": True}
                else:
                    clean_ev = {"type": "answer", "delta": prep_coach.clean_delta(ev.get("delta") or "")}
                if callable(progress):
                    progress(clean_ev)
            elif callable(progress):
                progress(ev)

        try:
            reply, fallback, meta = _coach_turn(dossier, history, message, desk_label,
                                                 on_progress=_on_progress if callable(progress) else None)
            try:
                emit("answer", {"text": reply, "chars": len(reply), "final": True})
            except Exception:
                pass
            payload = {"ok": True, "reply": reply, "status": 200, "model": "zivo-mcq-coach"}
            payload.update(_coach_answer_payload(dossier, fallback, meta))
            emit("done", payload)
        except Exception as exc:
            print("[prep] coach stream failed: %r" % (exc,), flush=True)
            try:
                emit("error", {"status": 503, "error": "The coach could not reply right now. Try again.",
                               "payload": {"ok": False, "error": "The coach could not reply right now. Try again."}})
            except Exception:
                pass
        finally:
            close = getattr(handler, "_sse_close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        return
    reply, fallback, meta = _coach_turn(dossier, history, message, desk_label, on_progress=None)
    body = {"ok": True, "reply": reply, "model": "zivo-mcq-coach"}
    body.update(_coach_answer_payload(dossier, fallback, meta))
    _send(handler, 200, body)

def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path = str(path or "")
    if not path.startswith("/api/prep"):
        return False
    if not _flag_on():
        _send_error(handler, 404, "feature_disabled", "Practice is disabled.")
        return True
    if path in ("/api/prep/coach", "/api/prep/coach/"):
        try:
            _handle_coach(handler, data)
        except prep_service.PrepError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra)
        except ValueError as exc:
            _send_error(handler, 400, "invalid_request", str(exc)[:300])
        except Exception as exc:
            print("[prep] coach route failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "The coach is unavailable right now.")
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
