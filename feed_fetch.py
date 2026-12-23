#!/usr/bin/env python3
"""SSRF-safe iCalendar feed fetch for the LMS Deadline Radar.

Only public http(s) URLs are fetched by default (https recommended). Each DNS
result and redirect target is validated against loopback/private/link-local/
reserved ranges. Set ZIVO_ALLOW_PRIVATE_FEEDS=1 for local testing only.
"""
from __future__ import annotations

import functools
import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

MAX_FEED_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 10
MAX_REDIRECTS = 3
USER_AGENT = "Zivo/1.0 (local study planner)"
_ALLOW_PRIVATE_ENV = "ZIVO_ALLOW_PRIVATE_FEEDS"


class FeedError(ValueError):
    """Invalid or blocked feed URL/response."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _allow_private() -> bool:
    return str(os.environ.get(_ALLOW_PRIVATE_ENV, "")).strip() == "1"


def _is_blocked_ip(ip_obj: Any) -> bool:
    # is_global is False for private, loopback, link-local, multicast, reserved,
    # unspecified, documentation ranges and shared/CGNAT space (100.64.0.0/10).
    return not bool(getattr(ip_obj, "is_global", False)) or bool(
        ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast
        or ip_obj.is_reserved or ip_obj.is_unspecified
    )


def _url_port(parts: urllib.parse.SplitResult) -> int:
    try:
        return int(parts.port or (443 if parts.scheme == "https" else 80))
    except (ValueError, TypeError):
        raise FeedError("feed URL has an invalid port")


def _resolve_public_ips(host: str, port: int) -> List[str]:
    """Resolve a hostname and return only globally routable IP strings."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise FeedError("could not resolve feed host")
    if not infos:
        raise FeedError("could not resolve feed host")
    ips: List[str] = []
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        try:
            resolved = ipaddress.ip_address(addr)
        except ValueError:
            raise FeedError("feed host resolved to an invalid address")
        if _is_blocked_ip(resolved):
            raise FeedError("feed URL must be a public address")
        if addr not in ips:
            ips.append(addr)
    return ips


def validate_feed_url(url: Any, *, allow_private: Optional[bool] = None) -> str:
    """Validate a feed URL and return it stripped; raises FeedError when unsafe."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 2000:
        raise FeedError("feed URL is required (max 2000 characters)")
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        raise FeedError("invalid feed URL")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FeedError("feed URL must start with http:// or https://")
    if parts.username or parts.password:
        raise FeedError("feed URL must not include credentials")
    priv_ok = _allow_private() if allow_private is None else bool(allow_private)
    host = parts.hostname.strip().lower().rstrip(".")
    if not host:
        raise FeedError("feed URL has no host")
    port = _url_port(parts)
    if not priv_ok:
        if host in ("localhost",) or host.endswith(".localhost") or host.endswith(".local"):
            raise FeedError("feed URL must be a public address")
        # If host is an IP literal, check it directly; otherwise resolve and validate every address.
        try:
            ip_obj = ipaddress.ip_address(host.strip("[]"))
            if _is_blocked_ip(ip_obj):
                raise FeedError("feed URL must be a public address")
        except ValueError:
            _resolve_public_ips(host, port)
    return raw


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that always dials the validated IP, keeping Host as the hostname."""

    def __init__(self, host, port=None, *, pinned_ip=None, **kwargs):
        self._pinned_ip = pinned_ip
        super().__init__(host, port, **kwargs)

    def connect(self):
        if not self._pinned_ip:
            return super().connect()
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to the validated IP (SNI and cert checks use the hostname)."""

    def __init__(self, host, port=None, *, pinned_ip=None, **kwargs):
        self._pinned_ip = pinned_ip
        super().__init__(host, port, **kwargs)

    def connect(self):
        if not self._pinned_ip:
            return super().connect()
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
            server_hostname = self._tunnel_host
        else:
            server_hostname = self.host
        self.sock = self._context.wrap_socket(sock, server_hostname=server_hostname)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, pinned_ip: str):
        super().__init__()
        self._pinned_ip = pinned_ip

    def http_open(self, req):
        conn = functools.partial(_PinnedHTTPConnection, pinned_ip=self._pinned_ip)
        return self.do_open(conn, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_ip: str):
        super().__init__()
        self._pinned_ip = pinned_ip

    def https_open(self, req):
        conn = functools.partial(_PinnedHTTPSConnection, pinned_ip=self._pinned_ip)
        return self.do_open(conn, req, context=self._context)


def _pinned_ip_for(url: str) -> Optional[str]:
    """Pick the validated IP to connect to for a public URL (None when private feeds are allowed)."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").strip().lower().rstrip(".")
    port = _url_port(parts)
    try:
        return str(ipaddress.ip_address(host.strip("[]")))
    except ValueError:
        pass
    return _resolve_public_ips(host, port)[0]


def _open_url(req: urllib.request.Request, timeout: float):
    pinned_ip = getattr(req, "_zivo_pinned_ip", None)
    handlers = [_NoRedirect]
    if pinned_ip:
        handlers.extend([_PinnedHTTPHandler(pinned_ip), _PinnedHTTPSHandler(pinned_ip)])
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=timeout)


def fetch_feed_text(url: Any, *, etag: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT,
                    max_bytes: int = MAX_FEED_BYTES, max_redirects: int = MAX_REDIRECTS) -> Dict[str, Any]:
    """Fetch a calendar feed with SSRF checks, manual redirects, size cap and ETag support.

    Returns {ok, status, text, etag, final_url, error}. Never raises for network
    failures (callers check ``ok``); blocked URLs still set ok False and error.
    """
    try:
        current = validate_feed_url(url)
    except FeedError as exc:
        return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": str(url or ""), "error": str(exc)}
    try:
        timeout_f = max(1.0, min(float(timeout or DEFAULT_TIMEOUT), 30.0))
        max_bytes_i = max(1024, min(int(max_bytes or MAX_FEED_BYTES), 8 * 1024 * 1024))
        max_redirects_i = max(0, min(int(max_redirects if max_redirects is not None else MAX_REDIRECTS), 10))
    except (TypeError, ValueError, OverflowError) as exc:
        return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": str(url or ""),
                "error": "invalid feed fetch options: " + str(exc)[:120]}
    timeout = timeout_f
    max_bytes = max_bytes_i
    max_redirects = max_redirects_i
    for _hop in range(max(0, int(max_redirects)) + 1):
        try:
            pinned_ip = None if _allow_private() else _pinned_ip_for(current)
        except FeedError as exc:
            return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": current, "error": str(exc)}
        headers = {"User-Agent": USER_AGENT, "Accept": "text/calendar, text/plain;q=0.8, */*;q=0.5"}
        if etag:
            headers["If-None-Match"] = etag
        req = urllib.request.Request(current, headers=headers, method="GET")
        req._zivo_pinned_ip = pinned_ip
        try:
            resp = _open_url(req, timeout)
        except urllib.error.HTTPError as exc:
            code = int(exc.code or 0)
            if code == 304:
                return {"ok": True, "status": 304, "text": "", "etag": etag, "final_url": current, "error": ""}
            if code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location") if exc.headers else None
                if not location:
                    return {"ok": False, "status": code, "text": "", "etag": etag, "final_url": current, "error": "redirect without a Location header"}
                nxt = urllib.parse.urljoin(current, location)
                try:
                    validate_feed_url(nxt)
                except FeedError as bad:
                    return {"ok": False, "status": code, "text": "", "etag": etag, "final_url": nxt, "error": "redirect blocked: " + str(bad)}
                current = nxt
                continue
            return {"ok": False, "status": code, "text": "", "etag": etag, "final_url": current,
                    "error": "feed returned HTTP %d" % code}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": current,
                    "error": ("feed request timed out" if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower() else "could not reach feed: " + str(reason)[:160])}
        except Exception as exc:
            return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": current, "error": "feed request failed: " + str(exc)[:160]}
        try:
            try:
                status = int(getattr(resp, "status", 200) or 200)
            except Exception:
                status = 200
            if status in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location") if getattr(resp, "headers", None) else None
                if not location:
                    return {"ok": False, "status": status, "text": "", "etag": etag, "final_url": current, "error": "redirect without a Location header"}
                nxt = urllib.parse.urljoin(current, location)
                try:
                    validate_feed_url(nxt)
                except FeedError as bad:
                    return {"ok": False, "status": status, "text": "", "etag": etag, "final_url": nxt, "error": "redirect blocked: " + str(bad)}
                current = nxt
                continue
            try:
                raw = resp.read(max_bytes + 1)
            except (TimeoutError, socket.timeout, OSError, http.client.HTTPException, ValueError) as exc:
                timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in str(exc).lower()
                return {"ok": False, "status": status, "text": "", "etag": etag, "final_url": current,
                        "error": "feed read timed out" if timed_out else ("feed read failed: " + str(exc)[:160])}
            if len(raw) > max_bytes:
                return {"ok": False, "status": status, "text": "", "etag": etag, "final_url": current,
                        "error": "feed is larger than %d MB" % (max_bytes // (1024 * 1024))}
            charset = "utf-8"
            ctype = (resp.headers.get("Content-Type") or "") if getattr(resp, "headers", None) else ""
            if "charset=" in ctype.lower():
                charset = ctype.lower().split("charset=", 1)[1].split(";", 1)[0].strip() or "utf-8"
            try:
                text = raw.decode(charset, "replace")
            except LookupError:
                text = raw.decode("utf-8", "replace")
            new_etag = (resp.headers.get("ETag") if getattr(resp, "headers", None) else None) or etag
            return {"ok": True, "status": 304 if status == 304 else 200, "text": text, "etag": new_etag,
                    "final_url": current, "error": ""}
        except (TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            return {"ok": False, "status": status, "text": "", "etag": etag, "final_url": current,
                    "error": "feed read failed: " + str(exc)[:160]}
        finally:
            try:
                resp.close()
            except Exception:
                pass
    return {"ok": False, "status": 0, "text": "", "etag": etag, "final_url": current,
            "error": "too many redirects"}
