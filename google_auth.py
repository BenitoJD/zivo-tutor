#!/usr/bin/env python3
"""Google OAuth 2.0 sign-in for Zivo (authorization code + userinfo + signed session cookie).

Configuration (environment / /opt/zivo/.env):
  GOOGLE_OAUTH_CLIENT_ID       OAuth 2.0 Web client id
  GOOGLE_OAUTH_CLIENT_SECRET   OAuth 2.0 Web client secret
  GOOGLE_OAUTH_REDIRECT_URI    exact callback URI registered in Google Cloud
                               (e.g. https://zivo.fyi/api/auth/google/callback)
  ZIVO_SESSION_SECRET          >=32 char random secret for HMAC-SHA256 session cookies
  ZIVO_ALLOWED_EMAILS          comma-separated allowlist (lowercase), optional
  ZIVO_ALLOWED_EMAIL_DOMAINS   comma-separated domain allowlist, optional
  ZIVO_AUTH_OWNER_FILE         optional owner-bootstrap file when no allowlists are set

Only Google accounts with verified email addresses and matching allowlist are admitted.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import requests

COOKIE_SESSION = "zivo_session"
COOKIE_GUEST = "zivo_guest"
COOKIE_STATE = "zivo_oauth_state"
COOKIE_NEXT = "zivo_oauth_next"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
_SESSION_TTL_SEC = 30 * 24 * 3600
_GUEST_TTL_SEC = 7 * 24 * 3600
_GUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,80}$")
_OWNER_LOCK = threading.Lock()
_REVOKED_LOCK = threading.Lock()
_REVOKED_SESSIONS: Dict[str, int] = {}


class GoogleAuthError(RuntimeError):
    """Readable OAuth failure (never includes client secret or tokens)."""


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name) or default).strip()


def client_id() -> str:
    return _env("GOOGLE_OAUTH_CLIENT_ID")


def client_secret() -> str:
    return _env("GOOGLE_OAUTH_CLIENT_SECRET")


def redirect_uri() -> str:
    return _env("GOOGLE_OAUTH_REDIRECT_URI") or "http://localhost:3000/api/auth/google/callback"


def session_secret() -> str:
    return _env("ZIVO_SESSION_SECRET")


def enabled() -> bool:
    return bool(client_id() and client_secret() and session_secret())


def allowed_emails():
    return {x.strip().lower() for x in _env("ZIVO_ALLOWED_EMAILS").split(",") if x.strip()}


def allowed_domains():
    return {x.strip().lower().lstrip("@") for x in _env("ZIVO_ALLOWED_EMAIL_DOMAINS").split(",") if x.strip()}


def owner_file() -> Path:
    raw = _env("ZIVO_AUTH_OWNER_FILE") or str(Path.home() / ".config" / "zivo" / "auth_owner.json")
    return Path(raw)


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64u(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def new_state() -> str:
    return secrets.token_urlsafe(32)


def build_auth_url(state: str, redirect: Optional[str] = None) -> str:
    """Google authorization URL for the web client (redirect must match console exactly)."""
    params = {
        "client_id": client_id(),
        "redirect_uri": redirect or redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
        "access_type": "online",
        "include_granted_scopes": "true",
    }
    return AUTH_URL + "?" + urlencode(params)


def _post_form(url: str, data: Dict[str, str], timeout: float = 15.0):
    try:
        resp = requests.post(url, data=data, timeout=timeout,
                             headers={"Accept": "application/json"})
    except requests.RequestException as e:
        raise GoogleAuthError("Google token request failed: %s" % type(e).__name__)
    if resp.status_code >= 400:
        raise GoogleAuthError("Google token exchange failed (HTTP %d)" % resp.status_code)
    try:
        body = resp.json()
    except Exception:
        raise GoogleAuthError("Google token response was not JSON")
    if not isinstance(body, dict):
        raise GoogleAuthError("Google token response was invalid")
    return body


def exchange_code(code: str, redirect: Optional[str] = None) -> Dict[str, Any]:
    if not code or not isinstance(code, str):
        raise GoogleAuthError("missing authorization code")
    if not client_id() or not client_secret():
        raise GoogleAuthError("Google OAuth client is not configured")
    body = _post_form(TOKEN_URL, {
        "code": code,
        "client_id": client_id(),
        "client_secret": client_secret(),
        "redirect_uri": redirect or redirect_uri(),
        "grant_type": "authorization_code",
    })
    token = str(body.get("access_token") or "").strip()
    if not token:
        raise GoogleAuthError("Google token response did not include an access token")
    return body


def fetch_userinfo(access_token: str) -> Dict[str, Any]:
    if not access_token:
        raise GoogleAuthError("missing access token")
    try:
        resp = requests.get(USERINFO_URL, timeout=15.0,
                            headers={"Authorization": "Bearer " + access_token,
                                     "Accept": "application/json"})
    except requests.RequestException as e:
        raise GoogleAuthError("Google userinfo request failed: %s" % type(e).__name__)
    if resp.status_code >= 400:
        raise GoogleAuthError("Google userinfo failed (HTTP %d)" % resp.status_code)
    try:
        body = resp.json()
    except Exception:
        raise GoogleAuthError("Google userinfo response was not JSON")
    if not isinstance(body, dict):
        raise GoogleAuthError("Google userinfo response was invalid")
    email = str(body.get("email") or "").strip().lower()
    verified = body.get("email_verified")
    verified = verified is True or str(verified).strip().lower() == "true"
    if not email or "@" not in email or not verified:
        raise GoogleAuthError("Google account has no verified email address")
    return {
        "sub": str(body.get("sub") or "").strip(),
        "email": email,
        "name": str(body.get("name") or "").strip()[:120],
        "picture": str(body.get("picture") or "").strip()[:400],
    }


def _claim_or_check_owner(identity: Dict[str, Any]) -> bool:
    """Fallback when no allowlist env is configured: first verified Google user becomes owner."""
    path = owner_file()
    email = identity.get("email", "")
    sub = identity.get("sub", "")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    with _OWNER_LOCK:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                return bool(data.get("email") == email and (not data.get("sub") or not sub or data.get("sub") == sub))
        except Exception:
            pass
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"email": email, "sub": sub, "name": identity.get("name", ""), "claimed_at": int(time.time())}, f)
            return True
        except FileExistsError:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return bool(data.get("email") == email and (not data.get("sub") or not sub or data.get("sub") == sub))
            except Exception:
                return False
        except Exception:
            return False


def allow_any_google() -> bool:
    return _env("ZIVO_ALLOW_ANY_GOOGLE").lower() in ("1", "true", "yes", "on")


def admit(identity: Dict[str, Any]) -> bool:
    """Allow only verified, allowlisted Google accounts (or any account if opened)."""
    if not isinstance(identity, dict):
        return False
    email = str(identity.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return False
    if allow_any_google():
        return True
    emails = allowed_emails()
    domains = allowed_domains()
    if emails or domains:
        if email in emails:
            return True
        domain = email.rsplit("@", 1)[-1]
        return bool(domain in domains)
    return _claim_or_check_owner(identity)


def sign_session(payload: Dict[str, Any]) -> str:
    secret = session_secret()
    if not secret:
        raise GoogleAuthError("ZIVO_SESSION_SECRET is not configured")
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = _b64u(raw)
    sig = _b64u(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
    return body + "." + sig


def safe_next_path(value: Any) -> str:
    """Return a safe same-origin relative redirect target (path + optional query), else ''."""
    if not isinstance(value, str):
        return ''
    raw = value.strip()
    if not raw or len(raw) > 512:
        return ''
    if not raw.startswith('/') or raw.startswith('//'):
        return ''
    if '\\' in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ''
    path_only = raw.split('?', 1)[0].split('#', 1)[0]
    if not path_only.startswith('/') or '//' in path_only:
        return ''
    if path_only in ('/login', '/login/') or path_only.startswith('/login/') or path_only.startswith('/auth/') or path_only.startswith('/api/auth/'):
        return ''
    if ':' in raw.split('/', 1)[0]:
        return ''
    return raw


def make_session(identity: Dict[str, Any], ttl: int = _SESSION_TTL_SEC, epoch: int = 0) -> str:
    now = int(time.time())
    try:
        epoch_val = max(0, int(epoch or 0))
    except (TypeError, ValueError):
        epoch_val = 0
    payload = {
        "sub": str(identity.get("sub") or ""),
        "email": str(identity.get("email") or "").lower(),
        "name": str(identity.get("name") or "")[:120],
        "picture": str(identity.get("picture") or "")[:400],
        "epoch": epoch_val,
        "iat": now,
        "exp": now + max(60, int(ttl)),
        "jti": secrets.token_urlsafe(16),
    }
    return sign_session(payload)


def verify_session(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or not isinstance(token, str) or "." not in token:
        return None
    secret = session_secret()
    if not secret:
        return None
    try:
        body, sig = token.split(".", 1)
        expected = _b64u(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64u(body).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp") or 0) <= int(time.time()):
            return None
        email = str(payload.get("email") or "").lower()
        if not email:
            return None
        jti = str(payload.get("jti") or "")
        if jti:
            with _REVOKED_LOCK:
                revoked_until = _REVOKED_SESSIONS.get(jti)
            if revoked_until is not None and int(revoked_until) > int(time.time()):
                return None
            try:
                import runtime_state
                if runtime_state.enabled() and runtime_state.is_session_revoked(jti):
                    with _REVOKED_LOCK:
                        _REVOKED_SESSIONS[jti] = int(payload.get("exp") or (int(time.time()) + 3600))
                    return None
            except Exception:
                pass
        try:
            payload_epoch = int(payload.get("epoch") or 0)
        except (TypeError, ValueError):
            payload_epoch = 0
        return {"sub": str(payload.get("sub") or ""), "email": email,
                "name": str(payload.get("name") or ""), "picture": str(payload.get("picture") or ""),
                "epoch": max(0, payload_epoch)}
    except Exception:
        return None


def make_guest_token(guest_id: str, issued_at: Optional[int] = None, ttl: Optional[int] = None) -> str:
    """Signed cookie token for a temporary guest preview workspace (never a Google session)."""
    gid = str(guest_id or "").strip()
    if not _GUEST_ID_RE.fullmatch(gid):
        raise GoogleAuthError("invalid guest id")
    now = int(time.time()) if issued_at is None else int(issued_at)
    life = max(60, int(ttl if ttl is not None else _GUEST_TTL_SEC))
    payload = {
        "typ": "guest",
        "gid": gid,
        "iat": now,
        "exp": now + life,
        "jti": secrets.token_urlsafe(16),
    }
    return sign_session(payload)


def verify_guest_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Return {gid, iat, exp} for a valid signed guest cookie, else None."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    secret = session_secret()
    if not secret:
        return None
    try:
        body, sig = token.split(".", 1)
        expected = _b64u(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64u(body).decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("typ") != "guest":
            return None
        gid = str(payload.get("gid") or "")
        if not _GUEST_ID_RE.fullmatch(gid):
            return None
        now = int(time.time())
        exp = int(payload.get("exp") or 0)
        iat = int(payload.get("iat") or 0)
        if exp <= now or iat <= 0 or iat > now + 300:
            return None
        return {"gid": gid, "iat": iat, "exp": exp}
    except Exception:
        return None


def revoke_session(token: Optional[str]) -> bool:
    """Invalidate one signed session cookie until its expiry (called on logout)."""
    if not token or not isinstance(token, str) or "." not in token:
        return False
    secret = session_secret()
    if not secret:
        return False
    try:
        body, sig = token.split(".", 1)
        expected = _b64u(hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return False
        payload = json.loads(_unb64u(body).decode("utf-8"))
        if not isinstance(payload, dict):
            return False
        jti = str(payload.get("jti") or "")
        exp = int(payload.get("exp") or 0)
        now = int(time.time())
        if not jti or exp <= now:
            return False
        with _REVOKED_LOCK:
            for key in [k for k, until in _REVOKED_SESSIONS.items() if int(until) <= now]:
                _REVOKED_SESSIONS.pop(key, None)
            if len(_REVOKED_SESSIONS) > 5000:
                _REVOKED_SESSIONS.clear()
            _REVOKED_SESSIONS[jti] = exp
        try:
            import runtime_state
            if runtime_state.enabled():
                runtime_state.revoke_session_jti(jti, exp)
        except Exception:
            pass
        return True
    except Exception:
        return False


def mark_revoked_local(jti: str, ttl_sec: int = _SESSION_TTL_SEC) -> None:
    """Cache a cross-pod revocation notification received via LISTEN/NOTIFY."""
    clean = str(jti or "").strip()
    if not clean:
        return
    exp = int(time.time()) + max(60, int(ttl_sec))
    with _REVOKED_LOCK:
        _REVOKED_SESSIONS[clean] = exp


def state_matches(cookie_value: Optional[str], query_state: Optional[str]) -> bool:
    if not cookie_value or not query_state:
        return False
    try:
        return hmac.compare_digest(str(cookie_value), str(query_state))
    except Exception:
        return False
