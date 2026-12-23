#!/usr/bin/env python3
"""Feature routes for activation, growth, progress follow-through and wellbeing.

Routes handled (returning True when handled):
  POST /api/access-request         public, auth-exempt waitlist / higher-limits request
  GET  /api/weekly_review/history  saved weekly reviews, newest week first
  GET  /api/weekly_review/extras   weekly follow-through plus review history
  GET  /api/report/extras          focus / plan / Today's Three series for 7, 30 or 90 days
  GET  /api/digest                 optional merge of recent recap loose ends (same shape as base)
  POST /api/review/snooze          pause one item or the due queue for 1 or 3 days
  POST /api/review/unsnooze        clear a snooze for one item or the whole queue
"""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import growth_db
import history_db

ACCESS_RATE_LIMIT = 5
ACCESS_RATE_WINDOW_SEC = 3600
_ACCESS_LOCK = threading.Lock()
_ACCESS_BUCKETS: Dict[str, list] = {}


def _client_ip(handler: Any) -> str:
    peer = ""
    try:
        addr = getattr(handler, "client_address", None)
        if isinstance(addr, (tuple, list)) and addr:
            peer = str(addr[0] or "").strip()
        elif addr:
            peer = str(addr).strip()
    except Exception:
        peer = ""
    headers = getattr(handler, "headers", None)
    if headers is not None:
        try:
            fwd = str(headers.get("X-Forwarded-For") or "").strip()
        except Exception:
            fwd = ""
        if fwd and peer in ("", "127.0.0.1", "::1", "localhost"):
            peer = fwd.split(",", 1)[0].strip()
    return peer or "unknown"


def _rate_key(handler: Any) -> str:
    return hashlib.sha256(("access:" + _client_ip(handler)).encode("utf-8")).hexdigest()[:32]


def _reset_access_limits() -> None:
    """Test helper: clear the in-memory access-request rate buckets."""
    with _ACCESS_LOCK:
        _ACCESS_BUCKETS.clear()


def _check_access_rate(handler: Any) -> Tuple[bool, int]:
    now = time.time()
    key = _rate_key(handler)
    with _ACCESS_LOCK:
        if len(_ACCESS_BUCKETS) > 2048:
            for stale in list(_ACCESS_BUCKETS.keys()):
                if not any(now - ts < ACCESS_RATE_WINDOW_SEC for ts in _ACCESS_BUCKETS.get(stale, [])):
                    _ACCESS_BUCKETS.pop(stale, None)
        hits = [ts for ts in _ACCESS_BUCKETS.get(key, []) if now - ts < ACCESS_RATE_WINDOW_SEC]
        if len(hits) >= ACCESS_RATE_LIMIT:
            retry = int(max(1, ACCESS_RATE_WINDOW_SEC - (now - hits[0])))
            _ACCESS_BUCKETS[key] = hits
            return False, retry
        hits.append(now)
        _ACCESS_BUCKETS[key] = hits
        return True, 0


def _send(handler: Any, code: int, body: Any, headers: Optional[Dict[str, str]] = None) -> None:
    if headers:
        try:
            handler._send(code, body, extra_headers=headers)
            return
        except TypeError:
            pass
    handler._send(code, body)


def _query(handler: Any) -> Dict[str, Any]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _qfirst(q: Dict[str, Any], key: str) -> Optional[str]:
    values = q.get(key)
    if not isinstance(values, list) or not values:
        return None
    return values[0]


def _parse_gid(raw: Any) -> Optional[int]:
    if raw in (None, ""):
        return None
    if isinstance(raw, bool):
        raise ValueError("goal_space_id must be a positive integer")
    try:
        gid = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("goal_space_id must be a positive integer")
    if gid <= 0:
        raise ValueError("goal_space_id must be a positive integer")
    return gid


def _parse_limit(raw: Any) -> int:
    if raw in (None, ""):
        return 12
    try:
        lim = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if lim < 1:
        raise ValueError("limit must be positive")
    return min(lim, 50)


def _access_request_response(handler: Any, data: Any) -> None:
    ok, retry = _check_access_rate(handler)
    if not ok:
        _send(handler, 429, {
            "ok": False,
            "error": "Too many access requests from this network. Please try again later.",
            "retry_after": retry,
        }, headers={"Retry-After": str(retry)})
        return
    if not isinstance(data, dict):
        _send(handler, 400, {"ok": False, "error": "request payload must be an object"})
        return
    honeypot = data.get("website")
    if honeypot is not None and str(honeypot).strip() != "":
        _send(handler, 200, {"ok": True})
        return
    try:
        growth_db.access_request(
            kind=data.get("kind") if data.get("kind") not in (None, "") else "waitlist",
            email=data.get("email"),
            name=data.get("name"),
            note=data.get("note"),
            source=data.get("source") if data.get("source") not in (None, "") else "web",
        )
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
        return
    except Exception as exc:
        print("[growth] access request failed: %s" % type(exc).__name__, flush=True)
        _send(handler, 503, {"ok": False, "error": "Access request is unavailable right now. Please try again later."})
        return
    _send(handler, 200, {"ok": True})


def handle_public_post(handler: Any, path: str, data: Any) -> bool:
    if path != "/api/access-request":
        return False
    _access_request_response(handler, data)
    return True


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == "/api/access-request":
        _access_request_response(handler, data)
        return True
    if path in ("/api/review/snooze", "/api/review/unsnooze"):
        if not isinstance(data, dict):
            _send(handler, 400, {"ok": False, "error": "payload must be an object"})
            return True
        try:
            if path == "/api/review/snooze":
                result = growth_db.snooze_review(
                    days=data.get("days"),
                    item_id=data.get("item_id"),
                    queue=data.get("queue", False),
                )
            else:
                result = growth_db.unsnooze_review(
                    item_id=data.get("item_id"),
                    queue=data.get("queue", False),
                )
        except LookupError as exc:
            _send(handler, 404, {"ok": False, "error": str(exc)[:220]})
            return True
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[growth] review snooze failed: %s" % type(exc).__name__, flush=True)
            _send(handler, 503, {"ok": False, "error": "Review updates are unavailable right now."})
            return True
        _send(handler, 200, result)
        return True
    return False


def handle_get(handler: Any, path: str) -> bool:
    q = _query(handler)
    if path == "/api/weekly_review/history":
        try:
            gid = _parse_gid(_qfirst(q, "goal_space_id"))
            lim = _parse_limit(_qfirst(q, "limit"))
            result = growth_db.list_weekly_reviews(limit=lim, goal_space_id=gid)
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[growth] weekly review history failed: %s" % type(exc).__name__, flush=True)
            _send(handler, 503, {"ok": False, "error": "Weekly review history is unavailable right now."})
            return True
        _send(handler, 200, result)
        return True
    if path == "/api/weekly_review/extras":
        try:
            gid = _parse_gid(_qfirst(q, "goal_space_id"))
            follow = growth_db.weekly_followthrough(goal_space_id=gid)
            hist = growth_db.list_weekly_reviews(limit=12, goal_space_id=gid)
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[growth] weekly review extras failed: %s" % type(exc).__name__, flush=True)
            _send(handler, 503, {"ok": False, "error": "Weekly review extras are unavailable right now."})
            return True
        _send(handler, 200, {
            "ok": True,
            "week_start": follow.get("week_start"),
            "goal_space_id": gid,
            "followthrough": follow,
            "history": hist,
        })
        return True
    if path == "/api/report/extras":
        raw_days = _qfirst(q, "days")
        try:
            if raw_days in (None, ""):
                days = 7
            else:
                if not str(raw_days).strip().lstrip("-").isdigit():
                    raise ValueError("days must be 7, 30 or 90")
                days = int(str(raw_days).strip())
            result = growth_db.report_window_extras(days=days)
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[growth] report extras failed: %s" % type(exc).__name__, flush=True)
            _send(handler, 503, {"ok": False, "error": "Report extras are unavailable right now."})
            return True
        _send(handler, 200, result)
        return True
    if path == "/api/digest":
        day = _qfirst(q, "date")
        try:
            data = history_db.digest(day)
            merged = growth_db.merge_digest_recap_loose_ends(data)
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[growth] digest extras failed: %s" % type(exc).__name__, flush=True)
            _send(handler, 503, {"ok": False, "error": "History database unavailable right now."})
            return True
        _send(handler, 200, {"ok": True, **merged})
        return True
    return False
