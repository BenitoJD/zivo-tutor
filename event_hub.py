#!/usr/bin/env python3
"""Local Zivo event hub and webhook delivery primitives.

Events are kept in a bounded in-memory ring buffer (poll with GET /api/events or
MCP zivo_events_since) and can be pushed to local webhook endpoints registered in
Postgres (n8n, Shortcuts, scripts). Pure stdlib; delivery is opt-in per endpoint.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

EVENT_NAMES = (
    "turn_finished", "review_due", "backup_done", "diagram_finished",
    "deadline_changed", "deadline_due", "exam_submitted", "plan_generated", "focus_ended", "backup_failed",
)
DEFAULT_WEBHOOK_EVENTS = ["turn_finished", "review_due", "backup_done", "diagram_finished"]
MAX_EVENTS = 500
MAX_WEBHOOK_TIMEOUT = 4.0


def build_signature(secret: str, body: bytes) -> str:
    """Hex HMAC-SHA256 signature for X-Zivo-Signature when a webhook secret is set."""
    return hmac.new(str(secret or "").encode("utf-8"), bytes(body or b""), hashlib.sha256).hexdigest()


class EventHub:
    def __init__(self, maxlen: int = MAX_EVENTS):
        self._lock = threading.Lock()
        self._events: deque = deque(maxlen=max(1, int(maxlen or MAX_EVENTS)))
        self._next_id = 1

    def emit(self, name: str, payload: Optional[Dict[str, Any]] = None, *, now: Optional[float] = None) -> Dict[str, Any]:
        name = str(name or "").strip()[:64] or "event"
        ts = now if now is not None else time.time()
        event = {
            "id": 0,
            "name": name,
            "created_at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
            "created_ts": round(float(ts), 3),
            "data": payload if isinstance(payload, dict) else {},
        }
        with self._lock:
            event["id"] = self._next_id
            self._next_id += 1
            self._events.append(event)
        return dict(event)

    def list(self, *, since: int = 0, names: Optional[Iterable[str]] = None,
             limit: int = 100) -> List[Dict[str, Any]]:
        try:
            since_id = max(0, int(since or 0))
        except (TypeError, ValueError):
            since_id = 0
        try:
            lim = max(1, min(int(limit or 100), MAX_EVENTS))
        except (TypeError, ValueError):
            lim = 100
        wanted = {str(n).strip() for n in (names or []) if str(n).strip()}
        with self._lock:
            rows = [dict(e) for e in self._events if int(e["id"]) > since_id]
        if wanted:
            rows = [e for e in rows if e.get("name") in wanted]
        return rows[:lim]

    def cursor(self) -> int:
        with self._lock:
            return self._next_id - 1

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


HUB = EventHub()


def validate_webhook_target(url: str) -> Dict[str, Any]:
    """Validate a webhook URL and return {url, host, port, pinned_ip, loopback}.

    Loopback targets are allowed for local automations (n8n, Shortcuts, scripts) but may
    not point at Zivo's own /api/* routes. Private LAN, link-local, metadata, reserved and
    multicast addresses are rejected, every DNS answer is checked, and callers pin the
    connection to the validated IP with redirects disabled.
    """
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    raw = str(url or "").strip()
    if not raw or len(raw) > 1000:
        raise ValueError("url is required (max 1000 characters)")
    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError("url must not contain whitespace or control characters")
    try:
        parts = urlsplit(raw)
        port = int(parts.port or (443 if parts.scheme == "https" else 80))
    except ValueError:
        raise ValueError("url has an invalid port")
    if parts.scheme not in ("http", "https") or not parts.netloc or not parts.hostname:
        raise ValueError("url must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise ValueError("url must be an http(s) URL without embedded credentials")
    host = parts.hostname.strip().lower().rstrip(".")
    if not host:
        raise ValueError("url must be an http(s) URL with a host")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (str(literal), port))]
    except ValueError:
        literal = None
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError, OSError):
            raise ValueError("could not resolve webhook host")
    if not infos:
        raise ValueError("could not resolve webhook host")
    ips: List[str] = []
    loopback = True
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(addr)
        except ValueError:
            raise ValueError("webhook host resolved to an invalid address")
        is_loop = bool(ip_obj.is_loopback)
        if not is_loop:
            loopback = False
            if (not getattr(ip_obj, "is_global", False) or ip_obj.is_private or ip_obj.is_link_local
                    or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified):
                raise ValueError("webhook URL must target a public address or localhost")
        if addr not in ips:
            ips.append(addr)
    loopback = all(ipaddress.ip_address(a).is_loopback for a in ips)
    path = parts.path or "/"
    if loopback and (path.startswith("/api/") or path == "/calendar.ics"):
        raise ValueError("local webhook URLs may not call Zivo's own /api routes")
    return {"url": raw, "host": host, "port": port, "pinned_ip": ips[0], "loopback": loopback}


def deliver_webhook(url: str, event: Dict[str, Any], secret: str = "", *, timeout: float = 3.0) -> Dict[str, Any]:
    """POST one event JSON to a webhook URL. Returns a small delivery result (never raises)."""
    raw_url = str(url or "").strip()
    if not raw_url:
        return {"ok": False, "status": None, "error": "webhook url is required"}
    try:
        target = validate_webhook_target(raw_url)
    except ValueError as exc:
        return {"ok": False, "status": None, "error": str(exc)[:160]}
    body = json.dumps(event if isinstance(event, dict) else {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "zivo-webhook/1.0",
        "X-Zivo-Event": str((event or {}).get("name") or "")[:64],
        "X-Zivo-Delivery": str((event or {}).get("id") or ""),
    }
    if secret:
        headers["X-Zivo-Signature"] = build_signature(str(secret), body)
    req = urllib.request.Request(raw_url, data=body, headers=headers, method="POST")
    try:
        wait = min(MAX_WEBHOOK_TIMEOUT, max(0.2, float(timeout or 3.0)))
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "status": None, "error": "invalid webhook timeout"}
    try:
        # Reuse the feed fetch pinned-connection + no-redirect handlers so a hostname
        # cannot rebind between validation and connect, and redirects cannot bounce to
        # loopback/metadata targets.
        import feed_fetch as _ff
        opener = urllib.request.build_opener(_ff._NoRedirect(), _ff._PinnedHTTPHandler(target["pinned_ip"]),
                                             _ff._PinnedHTTPSHandler(target["pinned_ip"]))
        with opener.open(req, timeout=wait) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            try:
                resp.read(1024)
            except Exception:
                pass
        return {"ok": 200 <= status < 300, "status": status, "error": None}
    except urllib.error.HTTPError as exc:
        try:
            exc.read(256)
        except Exception:
            pass
        if int(exc.code or 0) in (301, 302, 303, 307, 308):
            return {"ok": False, "status": int(exc.code or 0), "error": "webhook redirects are not followed"}
        return {"ok": False, "status": int(exc.code or 0), "error": str(exc.reason or "HTTP error")[:160]}
    except Exception as exc:
        return {"ok": False, "status": None, "error": str(exc)[:160]}
