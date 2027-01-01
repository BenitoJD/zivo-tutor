#!/usr/bin/env python3
"""Feature routes for Workstream E: public share pages, share link APIs and
quiz pack export / import.

Pre-auth GET routes (public, no session):
    /share/report/<token>
    /s/<token>
    /s/<token>/diagram
    /share.css, /share.js
    /share/og/<token>.svg (generated flat Open Graph card)

Authenticated JSON routes:
    POST   /api/report/shares
    GET    /api/report/shares
    DELETE /api/report/shares/<id>
    POST   /api/share
    GET    /api/share?kind=&item_id=
    DELETE /api/share/<id>
    GET    /api/quiz_packs/<id>/export
    POST   /api/quiz_packs/import
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import sharing
import tenant

PRIORITY = 50

_REPORT_PAGE_RE = re.compile(r"^/share/report/([^/]+)$")
_ARTIFACT_PAGE_RE = re.compile(r"^/s/([^/]+)$")
_DIAGRAM_IFRAME_RE = re.compile(r"^/s/([^/]+)/diagram$")
_VERIFY_PAGE_RE = re.compile(r"^/verify/([^/]+)$")
_PROOF_SHARE_RE = re.compile(r"^/api/proofs/(\d{1,12})/share$")
_OG_CARD_RE = re.compile(r"^/share/og/([^/]+)\.svg$")
_REPORT_SHARE_DELETE_RE = re.compile(r"^/api/report/shares/(\d{1,12})$")
_ARTIFACT_SHARE_DELETE_RE = re.compile(r"^/api/share/(\d{1,12})$")
_QUIZ_EXPORT_RE = re.compile(r"^/api/quiz_packs/(\d{1,12})/export$")


def _query(handler: Any) -> Dict[str, Any]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _client_ip(handler: Any) -> str:
    addr = getattr(handler, "client_address", None)
    try:
        if isinstance(addr, (tuple, list)) and addr:
            return str(addr[0])[:80]
    except Exception:
        pass
    return "unknown"


def _pos_int(value: Any, name: str = "id") -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError("%s must be a positive integer" % name)
    if isinstance(value, int):
        n = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError("%s must be a positive integer" % name)
        n = int(value)
    elif isinstance(value, str) and re.fullmatch(r"\d{1,12}", value.strip()):
        n = int(value.strip())
    else:
        raise ValueError("%s must be a positive integer" % name)
    if n <= 0:
        raise ValueError("%s must be a positive integer" % name)
    return n


def _json(handler: Any, code: int, body: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> None:
    handler._send(code, body, extra_headers=extra or None)


def _send_public_html(handler: Any, code: int, body: Any, *, allow_self_frame: bool = False,
                      iframe_viewer: bool = False) -> None:
    raw = body.encode("utf-8") if isinstance(body, str) else bytes(body or b"")
    csp = sharing.DIAGRAM_IFRAME_CSP if iframe_viewer else (
        sharing.PUBLIC_CSP_FRAMED if allow_self_frame else sharing.PUBLIC_CSP
    )
    frame = "SAMEORIGIN" if iframe_viewer else sharing.X_FRAME_OPTIONS_PUBLIC
    extra = {"X-Robots-Tag": sharing.X_ROBOTS_TAG, "Content-Security-Policy": csp}
    if code == 200 and hasattr(handler, "_send_web_bytes"):
        handler._send_web_bytes(
            raw, "text/html; charset=utf-8", cache="no-store",
            extra_headers=extra, frame_options=frame,
        )
        return
    handler._send(code, raw, "text/html; charset=utf-8", extra_headers=extra)


def _send_public_404(handler: Any) -> None:
    body = sharing.render_public_error_html("Not found", "This link is not available.")
    _send_public_html(handler, 404, body)


def _send_public_429(handler: Any, retry_after: int) -> None:
    body = sharing.render_public_error_html("Too many requests", "Please wait a moment and try again.")
    handler._send(
        429, body, "text/html; charset=utf-8",
        extra_headers={
            "Retry-After": str(max(1, int(retry_after))),
            "X-Robots-Tag": sharing.X_ROBOTS_TAG,
            "Content-Security-Policy": sharing.PUBLIC_CSP,
        },
    )


def _api_rate_check(handler: Any, scope: str, key: str) -> bool:
    allowed, retry = sharing.allow(scope, key)
    if allowed:
        return True
    _json(
        handler, 429, {"ok": False, "error": "Too many requests. Try again shortly."},
        extra={"Retry-After": str(max(1, int(retry)))},
    )
    return False


# ---------------------------------------------------------------------------
# Pre-auth public GET pages
# ---------------------------------------------------------------------------
def _public_base_url(handler: Any) -> str:
    for key in ("ZIVO_APP_URL", "ZIVO_PUBLIC_URL"):
        raw = str(os.environ.get(key) or "").strip().rstrip("/")
        if re.match(r"^https?://[A-Za-z0-9.\-]+(?::\d{1,5})?$", raw):
            return raw
    headers = getattr(handler, "headers", None)
    if headers is None:
        return ""
    try:
        host = str(headers.get("X-Forwarded-Host") or headers.get("Host") or "").split(",", 1)[0].strip()
    except Exception:
        host = ""
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,120}", host):
        return ""
    try:
        proto = str(headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
    except Exception:
        proto = ""
    if proto not in ("http", "https"):
        proto = "https" if str(getattr(handler, "headers", {}).get("X-Forwarded-Ssl") or "").lower() == "on" else "http"
    return proto + "://" + host


def _send_public_asset(handler: Any, body: bytes, ctype: str) -> None:
    extra = {"X-Robots-Tag": sharing.X_ROBOTS_TAG, "Content-Security-Policy": sharing.PUBLIC_CSP}
    if hasattr(handler, "_send_web_bytes"):
        try:
            handler._send_web_bytes(body, ctype, cache="no-store", extra_headers=extra)
            return
        except Exception:
            pass
    try:
        handler._send(200, body, ctype, extra_headers=dict(extra, **{"X-Content-Type-Options": "nosniff"}))
    except TypeError:
        handler._send(200, body, ctype)


def handle_pre_auth_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    if path == "/share.css":
        _send_public_asset(handler, sharing.share_css().encode("utf-8"), "text/css; charset=utf-8")
        return True
    if path == "/share.js":
        _send_public_asset(handler, sharing.share_js().encode("utf-8"), "application/javascript; charset=utf-8")
        return True
    og_m = _OG_CARD_RE.fullmatch(path)
    if og_m:
        token = og_m.group(1)
        if not sharing.validate_token_format(token):
            _send_public_404(handler)
            return True
        card = sharing.public_og_card(token)
        if not card:
            _send_public_404(handler)
            return True
        _send_public_asset(handler, str(card.get("svg") or "").encode("utf-8"), "image/svg+xml; charset=utf-8")
        return True
    if path == "/.well-known/jwks.json":
        import proof_crypto
        _json(handler, 200, proof_crypto.jwks())
        return True
    verify_m = _VERIFY_PAGE_RE.fullmatch(path)
    if verify_m:
        import proof_service
        allowed, retry = proof_service.db_rate_allow("token_get", _client_ip(handler), 120, 60.0)
        if not allowed:
            _send_public_429(handler, retry or 1)
            return True
        token = verify_m.group(1)
        if not sharing.validate_token_format(token):
            _send_public_404(handler)
            return True
        res = proof_service.verify_public_token(token, client_ip=_client_ip(handler))
        if not res:
            _send_public_404(handler)
            return True
        q = _query(handler)
        wants_json = ((q.get("format") or [""])[0].lower() == "json")
        if not wants_json:
            hdrs = getattr(handler, "headers", None)
            accept = str(hdrs.get("Accept") or "") if hdrs is not None else ""
            wants_json = "application/json" in accept and "text/html" not in accept
        if wants_json:
            _json(handler, 200 if res.get("valid") else 404, res)
        else:
            _send_public_html(handler, 200 if res.get("valid") else 404, proof_service.render_verify_html(res))
        return True
    report_m = _REPORT_PAGE_RE.fullmatch(path)
    artifact_m = _ARTIFACT_PAGE_RE.fullmatch(path)
    diagram_m = _DIAGRAM_IFRAME_RE.fullmatch(path)
    if not (report_m or artifact_m or diagram_m):
        return False
    allowed, retry = sharing.allow("token_get", _client_ip(handler))
    if not allowed:
        _send_public_429(handler, retry or 1)
        return True
    token = (report_m or artifact_m or diagram_m).group(1)
    if not sharing.validate_token_format(token):
        _send_public_404(handler)
        return True
    base_url = _public_base_url(handler)
    if report_m:
        html_text = sharing.public_report_html(token, base_url=base_url)
        if html_text is None:
            _send_public_404(handler)
            return True
        _send_public_html(handler, 200, html_text)
        return True
    if artifact_m:
        page = sharing.public_artifact_page(token, base_url=base_url)
        if not page:
            _send_public_404(handler)
            return True
        _send_public_html(handler, 200, page.get("html") or "", allow_self_frame=bool(page.get("allow_self_frame")))
        return True
    page = sharing.public_diagram_iframe(token)
    if not page:
        _send_public_404(handler)
        return True
    _send_public_html(handler, 200, page.get("html") or b"", iframe_viewer=True)
    return True


# ---------------------------------------------------------------------------
# Authenticated JSON GET routes
# ---------------------------------------------------------------------------
def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    schema = tenant.current_schema()
    if path == "/api/proofs":
        import proof_service
        try:
            _json(handler, 200, {"ok": True, "proofs": proof_service.list_understanding_proofs()})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not load proofs."})
        return True
    if path == "/api/proofs/chain":
        import proof_service
        try:
            _json(handler, 200, proof_service.check_attempt_chain())
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not verify attempt chain."})
        return True
    if path == "/api/shares":
        if not _api_rate_check(handler, "share_list", schema):
            return True
        try:
            shares = sharing.list_artifact_shares(include_inactive=True)
            reports = sharing.list_report_shares(include_inactive=True)
            _json(handler, 200, {"ok": True, "shares": shares, "reports": reports})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not load share links."})
        return True
    if path == "/api/report/shares":
        if not _api_rate_check(handler, "share_list", schema):
            return True
        try:
            shares = sharing.list_report_shares()
            _json(handler, 200, {"ok": True, "shares": shares})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not load share links."})
        return True
    if path == "/api/share":
        if not _api_rate_check(handler, "share_list", schema):
            return True
        q = _query(handler)
        try:
            kind = str((q.get("kind") or [""])[0] or "").strip().lower()
            if kind not in sharing.SHAREABLE_KINDS:
                raise ValueError("kind must be note or diagram")
            item_id = _pos_int((q.get("item_id") or [""])[0], "item_id")
            shares = sharing.list_artifact_shares(kind=kind, item_id=item_id)
            _json(handler, 200, {"ok": True, "kind": kind, "item_id": item_id, "shares": shares})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not load share links."})
        return True
    export_m = _QUIZ_EXPORT_RE.fullmatch(path)
    if export_m:
        pid = int(export_m.group(1))
        try:
            pack = sharing.export_quiz_pack(pid)
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
            return True
        except RuntimeError:
            _json(handler, 503, {"ok": False, "error": "Workspace database unavailable."})
            return True
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not export that quiz pack."})
            return True
        if pack is None:
            _json(handler, 404, {"ok": False, "error": "Quiz pack not found"})
            return True
        filename = "zivo-quizpack-%d.json" % pid
        handler._send(
            200, pack,
            extra_headers={"Content-Disposition": 'attachment; filename="%s"' % filename},
        )
        return True
    return False


# ---------------------------------------------------------------------------
# Authenticated JSON POST routes
# ---------------------------------------------------------------------------
def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path = str(path or "")
    schema = tenant.current_schema()
    if path == "/api/proofs/challenge":
        import proof_service
        if not isinstance(data, dict):
            data = {}
        try:
            item_id = _pos_int(data.get("item_id"), "item_id") if data.get("item_id") is not None else None
            ch = proof_service.issue_challenge(
                item_id=item_id,
                mode=str(data.get("mode") or "closed_book"),
                prompt_text=str(data.get("prompt") or ""),
                ttl_sec=int(data.get("ttl_sec") or 600),
            )
            _json(handler, 200, {"ok": True, "challenge": ch})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not issue challenge."})
        return True
    pshare_m = _PROOF_SHARE_RE.fullmatch(path)
    if pshare_m:
        import proof_service
        if not _api_rate_check(handler, "share_create", schema):
            return True
        if not isinstance(data, dict):
            data = {}
        try:
            share = proof_service.create_proof_share(
                int(pshare_m.group(1)),
                expires_days=int(data.get("expires_days") or 90),
                disclosure_level=str(data.get("disclosure_level") or "summary"),
            )
            _json(handler, 200, {"ok": True, "share": share})
        except PermissionError as exc:
            _json(handler, 403, {"ok": False, "error": str(exc)[:300]})
        except LookupError:
            _json(handler, 404, {"ok": False, "error": "Proof not found."})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not create verification link."})
        return True
    if path == "/api/report/shares":
        if not _api_rate_check(handler, "share_create", schema):
            return True
        if not isinstance(data, dict):
            _json(handler, 400, {"ok": False, "error": "Share payload must be an object"})
            return True
        try:
            share = sharing.create_report_share(
                days=data.get("days", 30),
                expires_days=data.get("expires_days", 30),
                goal_space_id=data.get("goal_space_id"),
                include_reflection=data.get("include_reflection", False),
                redact_name=data.get("redact_name", True),
            )
            _json(handler, 200, {"ok": True, "share": share})
        except LookupError as exc:
            _json(handler, 404, {"ok": False, "error": str(exc)[:200] or "Goal space not found"})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not create the share link."})
        return True
    if path == "/api/share":
        if not _api_rate_check(handler, "share_create", schema):
            return True
        if not isinstance(data, dict):
            _json(handler, 400, {"ok": False, "error": "Share payload must be an object"})
            return True
        try:
            kind = str(data.get("kind") or "").strip().lower()
            if kind not in sharing.SHAREABLE_KINDS:
                raise ValueError("kind must be note or diagram")
            item_id = _pos_int(data.get("item_id"), "item_id")
            share = sharing.create_artifact_share(kind, item_id, data.get("expires_days", 30))
            _json(handler, 200, {"ok": True, "share": share})
        except LookupError:
            _json(handler, 404, {"ok": False, "error": "That item was not found in your workspace."})
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not create the share link."})
        return True
    if path == "/api/quiz_packs/import":
        if not isinstance(data, dict):
            _json(handler, 400, {"ok": False, "error": "Quiz pack must be a JSON object."})
            return True
        try:
            result = sharing.import_quiz_pack(data)
            _json(handler, 200, result)
        except ValueError as exc:
            msg = str(exc)[:300] or "Invalid quiz pack."
            code = 413 if "too large" in msg.lower() else 400
            _json(handler, code, {"ok": False, "error": msg})
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not import that quiz pack."})
        return True
    return False


# ---------------------------------------------------------------------------
# Authenticated DELETE routes
# ---------------------------------------------------------------------------
def handle_delete(handler: Any, path: str) -> bool:
    path = str(path or "")
    report_m = _REPORT_SHARE_DELETE_RE.fullmatch(path)
    if report_m:
        sid = int(report_m.group(1))
        try:
            revoked = sharing.revoke_report_share(sid)
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
            return True
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not revoke that share link."})
            return True
        if not revoked:
            _json(handler, 404, {"ok": False, "error": "Share link not found"})
            return True
        _json(handler, 200, {"ok": True, "revoked": True, "id": sid})
        return True
    artifact_m = _ARTIFACT_SHARE_DELETE_RE.fullmatch(path)
    if artifact_m:
        sid = int(artifact_m.group(1))
        try:
            revoked = sharing.revoke_artifact_share(sid)
        except ValueError as exc:
            _json(handler, 400, {"ok": False, "error": str(exc)[:300]})
            return True
        except Exception:
            _json(handler, 503, {"ok": False, "error": "Could not revoke that share link."})
            return True
        if not revoked:
            _json(handler, 404, {"ok": False, "error": "Share link not found"})
            return True
        _json(handler, 200, {"ok": True, "revoked": True, "id": sid})
        return True
    return False
