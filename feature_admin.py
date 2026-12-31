#!/usr/bin/env python3
"""Owner-only admin console for MCQ catalog generation.

Routes (owner workspace only, after normal authentication):

    GET /admin                     -> /admin/mcq console HTML
    GET /admin/mcq                 -> MCQ generation status console
    GET /admin/assets/<asset>      -> console CSS and JS
    GET /api/admin/mcq/status      -> complete read-only generation snapshot
    GET /api/admin/mcq/tasks       -> filterable task list (status, kind, limit)
    GET /api/admin/mcq/uniqueness  -> on-demand uniqueness audit of catalog items

The owner is the Google account mapped to the ``public`` workspace. Every other
workspace, guest preview or unauthenticated request gets no access to the data.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

import admin_mcq
import mcq_uniqueness
import tenant

PRIORITY = 20

ROOT = Path(__file__).resolve().parent
ADMIN_DIR = ROOT / "web" / "admin"
ASSETS = {
    "/admin/assets/mcq-admin.css": ("mcq-admin.css", "text/css; charset=utf-8"),
    "/admin/assets/mcq-admin.js": ("mcq-admin.js", "application/javascript; charset=utf-8"),
}
NOINDEX = {"X-Robots-Tag": "noindex, nofollow"}
PAGE_ROUTES = frozenset(("/admin", "/admin/", "/admin/mcq", "/admin/mcq/"))


def _send_json(handler: Any, code: int, body: Dict[str, Any],
               extra: Optional[Dict[str, str]] = None) -> None:
    headers = dict(NOINDEX)
    headers["Cache-Control"] = "no-store"
    if extra:
        headers.update(extra)
    try:
        handler._send(code, body, extra_headers=headers)
    except TypeError:
        handler._send(code, body)


def _send_html(handler: Any, code: int, html: str) -> None:
    raw = html.encode("utf-8")
    headers = dict(NOINDEX)
    headers["Cache-Control"] = "no-store"
    if hasattr(handler, "_send_web_bytes"):
        try:
            handler._send_web_bytes(
                raw, "text/html; charset=utf-8", cache="no-store",
                extra_headers=headers, status=code,
            )
            return
        except TypeError:
            pass
    try:
        handler._send(code, raw, "text/html; charset=utf-8", extra_headers=headers)
    except TypeError:
        handler._send(code, raw, "text/html; charset=utf-8")


def _forbidden_page() -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex,nofollow\">"
        "<title>Owner access only | Zivo Admin</title>"
        "<style>body{margin:0;min-height:100vh;display:grid;place-items:center;"
        "background:#f6f5f0;color:#172317;font:15px/1.55 Inter,system-ui,sans-serif}"
        ".card{max-width:420px;padding:34px 32px;border:1px solid rgba(23,35,23,.1);"
        "border-radius:22px;background:#fff;box-shadow:0 18px 40px -22px rgba(23,35,23,.28)}"
        "h1{margin:0 0 10px;font-size:22px;letter-spacing:-.02em}p{margin:0 0 18px;color:#5d625a}"
        "a{color:#a8542c;text-decoration:none;font-weight:600}a:hover{text-decoration:underline}</style>"
        "</head><body><main class=\"card\"><h1>Owner access only</h1>"
        "<p>The MCQ generation console is limited to the owner workspace. "
        "Sign in with the owner Google account to view it.</p>"
        "<a href=\"/mcq/\">Back to Practice</a></main></body></html>"
    )


def _not_found_page() -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex,nofollow\">"
        "<title>Not found | Zivo Admin</title></head>"
        "<body style=\"font-family:system-ui,sans-serif;padding:40px\">"
        "<h1>Page not found</h1><p><a href=\"/admin/mcq\">Open the MCQ admin console</a></p></body></html>"
    )


def _is_admin(handler: Any) -> bool:
    """True only for the owner workspace (the public schema under Google auth)."""
    if tenant.current_schema() != "public":
        return False
    try:
        import google_auth

        if not google_auth.enabled():
            return True
        user = tenant.current_user()
        if not user:
            fn = getattr(handler, "_current_user", None)
            if callable(fn):
                try:
                    user = fn()
                except Exception:
                    user = None
        if not isinstance(user, dict) or not user:
            return False
        return tenant.schema_for_identity(user) == "public"
    except Exception:
        return False


def _query(handler: Any) -> Dict[str, list]:
    try:
        if getattr(handler, "path", None):
            return parse_qs(urlsplit(str(handler.path)).query)
        return {}
    except Exception:
        return {}


def _q_first(q: Dict[str, list], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    return str(vals[0]) if vals else default


def _q_int(q: Dict[str, list], key: str, default: int, low: int, high: int) -> int:
    raw = _q_first(q, key, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % key)
    if value < low or value > high:
        raise ValueError("%s must be between %d and %d" % (key, low, high))
    return value


def _serve_page(handler: Any, path: str) -> None:
    if not _is_admin(handler):
        _send_html(handler, 403, _forbidden_page())
        return
    page = ADMIN_DIR / "mcq.html"
    try:
        html = page.read_text(encoding="utf-8")
    except OSError:
        _send_html(handler, 503, "<h1>MCQ admin console is unavailable</h1>")
        return
    _send_html(handler, 200, html)


def _serve_asset(handler: Any, path: str) -> None:
    if not _is_admin(handler):
        _send_json(handler, 403, {"ok": False, "error": "Owner workspace required.",
                                  "error_code": "admin_only"})
        return
    name, ctype = ASSETS[path]
    target = (ADMIN_DIR / name).resolve()
    if ADMIN_DIR.resolve() not in target.parents or not target.is_file():
        _send_json(handler, 404, {"ok": False, "error": "not found"})
        return
    serve = getattr(handler, "_serve_web_file", None)
    if callable(serve):
        headers = dict(NOINDEX)
        headers["Cache-Control"] = "no-store"
        try:
            serve(target, ctype, cache="no-store", extra_headers=headers)
            return
        except Exception:
            pass
    try:
        raw = target.read_bytes()
    except OSError:
        _send_json(handler, 404, {"ok": False, "error": "not found"})
        return
    headers = dict(NOINDEX)
    headers["Cache-Control"] = "no-store"
    try:
        handler._send(200, raw, ctype, extra_headers=headers)
    except TypeError:
        handler._send(200, raw, ctype)


def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    if not (path == "/admin" or path.startswith("/admin/") or path.startswith("/api/admin/")):
        return False

    if path in PAGE_ROUTES:
        _serve_page(handler, path)
        return True
    if path in ASSETS:
        _serve_asset(handler, path)
        return True
    if path in ("/api/admin/mcq/status", "/api/admin/mcq/status/"):
        if not _is_admin(handler):
            _send_json(handler, 403, {"ok": False, "error": "Owner workspace required.",
                                      "error_code": "admin_only"})
            return True
        q = _query(handler)
        try:
            recent = _q_int(q, "recent", 100, 1, 300)
            active = _q_int(q, "active", 100, 1, 300)
            snap = admin_mcq.snapshot(recent_limit=recent, active_limit=active)
        except ValueError as exc:
            _send_json(handler, 400, {"ok": False, "error": str(exc)[:200],
                                      "error_code": "invalid_request"})
            return True
        except Exception as exc:
            print("[admin] mcq status failed: %r" % (exc,), flush=True)
            _send_json(handler, 503, {"ok": False, "error": "MCQ status is unavailable right now.",
                                      "error_code": "unavailable"})
            return True
        _send_json(handler, 200 if snap.get("ok") else 503, snap)
        return True
    if path in ("/api/admin/mcq/tasks", "/api/admin/mcq/tasks/"):
        if not _is_admin(handler):
            _send_json(handler, 403, {"ok": False, "error": "Owner workspace required.",
                                      "error_code": "admin_only"})
            return True
        q = _query(handler)
        try:
            limit = _q_int(q, "limit", 100, 1, 300)
            status = _q_first(q, "status", "").strip().lower()
            kind = _q_first(q, "kind", "").strip().lower()
            result = admin_mcq.list_tasks(status=status, kind=kind, limit=limit)
        except ValueError as exc:
            _send_json(handler, 400, {"ok": False, "error": str(exc)[:200],
                                      "error_code": "invalid_request"})
            return True
        except Exception as exc:
            print("[admin] mcq tasks failed: %r" % (exc,), flush=True)
            _send_json(handler, 503, {"ok": False, "error": "MCQ tasks are unavailable right now.",
                                      "error_code": "unavailable"})
            return True
        _send_json(handler, 200 if result.get("ok") else 503, result)
        return True

    if path in ("/api/admin/mcq/uniqueness", "/api/admin/mcq/uniqueness/"):
        if not _is_admin(handler):
            _send_json(handler, 403, {"ok": False, "error": "Owner workspace required.",
                                      "error_code": "admin_only"})
            return True
        q = _query(handler)
        try:
            limit = _q_int(q, "limit", 5000, 1, 20000)
        except ValueError as exc:
            _send_json(handler, 400, {"ok": False, "error": str(exc)[:200],
                                      "error_code": "invalid_request"})
            return True
        try:
            report = mcq_uniqueness.catalog_uniqueness_report(limit=limit)
        except Exception as exc:
            print("[admin] mcq uniqueness failed: %r" % (exc,), flush=True)
            _send_json(handler, 503, {"ok": False, "error": "Uniqueness audit is unavailable right now.",
                                      "error_code": "unavailable"})
            return True
        _send_json(handler, 200 if report.get("ok") else 503, report)
        return True

    if path.startswith("/api/admin/"):
        _send_json(handler, 404, {"ok": False, "error": "Route not found.",
                                  "error_code": "not_found"})
        return True
    _send_html(handler, 404, _not_found_page())
    return True
