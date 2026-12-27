#!/usr/bin/env python3
"""Feature routes for Workstream H Wave 1: sign out everywhere, report reply, delete backup.

Routes (discovered through feature_routes.py):
    POST   /api/account/sign-out-all       cookie-authenticated user, bumps session epoch
    POST   /api/messages/<digits>/report   report an assistant reply in the current tenant
    DELETE /api/data/backups/<name>        delete one workspace backup archive

Shared files are intentionally untouched: tutor_app dispatches these hooks after
auth, tenant activation and quota gates.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import unquote

import google_auth
import history_db
import tenant
import trust_db

PRIORITY = 50

_BACKUP_PREFIX = "/api/data/backups/"
_BACKUP_NAME_RE = re.compile(r"[A-Za-z0-9._-]+\.zivo\.tar\.gz")
_REPORT_PATH_RE = re.compile(r"/api/messages/([1-9]\d{0,11})/report")

REPORT_LIMIT = 5
REPORT_WINDOW_SEC = 600
_REPORT_MAX_KEYS = 4096

_report_lock = threading.Lock()
_report_hits: Dict[str, list] = {}


def reset_rate_limits() -> None:
    """Clear the in-memory report rate limiter (tests and tenant cleanup hooks)."""
    with _report_lock:
        _report_hits.clear()


def _report_rate_retry(schema: str) -> int:
    """Record one report attempt for the tenant; return retry seconds when limited."""
    now = time.monotonic()
    key = str(schema or "public")
    with _report_lock:
        hits = [t for t in (_report_hits.get(key) or []) if now - t < REPORT_WINDOW_SEC]
        if len(hits) >= REPORT_LIMIT:
            _report_hits[key] = hits
            oldest = hits[0] if hits else now
            return max(1, int(REPORT_WINDOW_SEC - (now - oldest)) + 1)
        hits.append(now)
        _report_hits[key] = hits
        if len(_report_hits) > _REPORT_MAX_KEYS:
            for stale in [k for k, v in _report_hits.items()
                          if not v or now - v[-1] >= REPORT_WINDOW_SEC]:
                _report_hits.pop(stale, None)
        return 0


def _send(handler: Any, code: int, body: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
    if extra_headers:
        try:
            handler._send(code, body, extra_headers=extra_headers)
            return
        except TypeError:
            pass
    handler._send(code, body)


def _clear_session_cookie(handler: Any) -> str:
    """Expired cookie header matching tutor_app.H._cookie_header in api_google_logout."""
    try:
        fn = getattr(handler, "_cookie_header", None)
        if callable(fn):
            return fn(google_auth.COOKIE_SESSION, "", max_age=0)
    except Exception:
        pass
    secure = ""
    try:
        is_https = getattr(handler, "_is_https_request", None)
        if callable(is_https) and is_https():
            secure = "; Secure"
    except Exception:
        secure = ""
    return "%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax%s" % (google_auth.COOKIE_SESSION, secure)


def _unauthorized(handler: Any, message: str = "Sign in with Google required") -> None:
    handler._send(401, {"ok": False, "error": message, "auth_required": True})


def _epoch_claim(user: Dict[str, Any]):
    """Return (has_claim, claim) from the verified user dict."""
    for key in (trust_db.SESSION_EPOCH_CLAIM, "session_epoch", "epoch"):
        if key in user:
            try:
                return True, int(user.get(key) or 0)
            except (TypeError, ValueError):
                return True, -1
    return False, 0


def _sign_out_all(handler: Any) -> bool:
    try:
        user = handler._current_user()
    except Exception:
        user = None
    if not isinstance(user, dict):
        _unauthorized(handler)
        return True
    sub = str(user.get("sub") or user.get("google_sub") or "").strip()
    if not sub:
        _unauthorized(handler)
        return True
    # Cookies carrying an epoch claim are checked against a fresh DB read before
    # bumping so a stale cookie cannot sign out sessions created after its own bump.
    has_claim, claim = _epoch_claim(user)
    if has_claim:
        try:
            current = trust_db.get_session_epoch(sub, fresh=True)
        except Exception as exc:
            print("[trust] sign-out-all epoch read failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Sign out everywhere is unavailable right now. Try again."})
            return True
        if current is None or claim != int(current):
            _unauthorized(handler, "Session is no longer valid. Sign in again.")
            return True
    try:
        epoch = trust_db.bump_session_epoch(sub)
    except Exception as exc:
        print("[trust] sign-out-all failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Sign out everywhere is unavailable right now. Try again."})
        return True
    if epoch is None:
        _unauthorized(handler, "Session is no longer valid. Sign in again.")
        return True
    _send(handler, 200, {"ok": True}, {"Set-Cookie": _clear_session_cookie(handler)})
    return True


def _report_reply(handler: Any, path: str, data: Any) -> bool:
    match = _REPORT_PATH_RE.fullmatch(path)
    if not match:
        return False
    mid = int(match.group(1))
    if not isinstance(data, dict):
        handler._send(400, {"ok": False, "error": "Report payload must be a JSON object"})
        return True
    try:
        fields = trust_db.normalize_report_payload(
            data.get("reason"),
            data.get("note", ""),
            data.get("include_excerpt", False),
            data.get("excerpt", ""),
        )
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)[:240]})
        return True
    retry = _report_rate_retry(tenant.current_schema())
    if retry:
        _send(handler, 429, {
            "ok": False,
            "error": "Too many reports. Try again later.",
            "retry_after": retry,
        }, {"Retry-After": str(retry)})
        return True
    try:
        get_user = getattr(handler, "_current_user", None)
        user = get_user() if callable(get_user) else None
    except Exception:
        user = None
    try:
        report = trust_db.report_message(
            mid,
            reason=fields["reason"],
            note=fields["note"],
            include_excerpt=fields["include_excerpt"],
            excerpt=fields["excerpt"],
            user=user if isinstance(user, dict) else None,
        )
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)[:240]})
        return True
    except LookupError:
        handler._send(404, {"ok": False, "error": "message not found"})
        return True
    except Exception as exc:
        print("[trust] report failed: %r" % (exc,), flush=True)
        handler._send(503, {"ok": False, "error": "Reporting is unavailable right now. Try again."})
        return True
    handler._send(200, {"ok": True, "report": report})
    return True


def _delete_backup(handler: Any, path: str) -> bool:
    if not path.startswith(_BACKUP_PREFIX):
        return False
    name = unquote(path[len(_BACKUP_PREFIX):])
    if (not name or "/" in name or "\\" in name or "\x00" in name
            or not _BACKUP_NAME_RE.fullmatch(name)):
        handler._send(400, {"ok": False, "error": "invalid backup name"})
        return True
    try:
        root = history_db.backup_dir().resolve()
        candidate = root / name
        target = candidate.resolve()
    except Exception as exc:
        print("[trust] backup delete path failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Could not delete that backup right now."})
        return True
    # Only direct regular files inside the current tenant backup folder. Symlinks,
    # directories (including pre-restore safety folders) and anything resolving
    # outside the folder are treated as not found and never unlinked.
    if target.parent != root or candidate.is_symlink() or target.is_symlink():
        handler._send(404, {"ok": False, "error": "backup not found"})
        return True
    deleted_any = False
    if target.is_file():
        try:
            target.unlink()
            deleted_any = True
        except FileNotFoundError:
            pass
        except OSError as exc:
            print("[trust] backup delete failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Could not delete that backup right now."})
            return True
    try:
        import object_store
        if object_store.s3_enabled():
            key = f"backups/{tenant.current_schema()}/{name}"
            if object_store.exists(key):
                object_store.delete(key)
                deleted_any = True
    except Exception:
        pass
    if not deleted_any:
        handler._send(404, {"ok": False, "error": "backup not found"})
        return True
    _send(handler, 200, {"ok": True, "deleted": name})
    return True


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == "/api/account/sign-out-all":
        return _sign_out_all(handler)
    if _REPORT_PATH_RE.fullmatch(path):
        return _report_reply(handler, path, data)
    return False


def handle_delete(handler: Any, path: str) -> bool:
    if path.startswith(_BACKUP_PREFIX):
        return _delete_backup(handler, path)
    return False
