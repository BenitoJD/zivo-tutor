#!/usr/bin/env python3
"""Request-scoped tenant context for per-Google-account Zivo workspaces.

Each authenticated Google account maps to its own PostgreSQL schema (the owner
account maps to `public` so existing single-learner data stays in place). The
context variables below are set per HTTP request (and propagated to background
threads) so `history_db._connect()` opens connections with the matching
`search_path`.
"""
from __future__ import annotations

import contextvars
import hashlib
import os
import re
from typing import Any, Dict, Optional, Tuple

_SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_schema_var: contextvars.ContextVar[str] = contextvars.ContextVar("zivo_schema", default="public")
_user_var: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar("zivo_user", default=None)


def valid_schema(name: Any) -> bool:
    return isinstance(name, str) and bool(_SCHEMA_RE.fullmatch(name))


def current_schema() -> str:
    value = _schema_var.get()
    return value if valid_schema(value) else "public"


def current_user() -> Optional[Dict[str, Any]]:
    return _user_var.get()


_CHILD_ENV_KEYS = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TMP", "TEMP",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "NO_COLOR", "FORCE_COLOR", "COLORTERM",
    "PYTHONUNBUFFERED", "PYTHONIOENCODING", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
    "ZIVO_REPO_ROOT", "ZIVO_PYTHON", "ZIVO_CHROME", "ZIVO_WEB_RESEARCH",
    "ZIVO_ATTACHMENTS_FILE", "ZIVO_MEMORY_SPOOL", "ZIVO_ACTION_SPOOL",
    "ZIVO_CONTEXT_FILE", "ZIVO_SEARX_BASES",
)


def safe_child_env() -> Dict[str, str]:
    """Minimal environment for Pi child processes; never inherits server secrets.

    Parent process credentials (DB URL/password, OAuth/session secrets, speech keys and
    the other LLM provider's key) stay in the server process. Each child gets only the
    runtime basics needed to launch Node/Python plus the active provider key injected by
    the harness `_apply_provider_env`.
    """
    env: Dict[str, str] = {}
    for key in _CHILD_ENV_KEYS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    return env


def owner_emails():
    raw = str(os.environ.get("ZIVO_OWNER_EMAILS") or "").strip()
    if raw:
        return {x.strip().lower() for x in raw.split(",") if x.strip()}
    # Backwards-compatible deployment bootstrap: a single-account allowlist means
    # that account owns the existing public workspace. With multiple allowed
    # emails, owner mapping must be explicit via ZIVO_OWNER_EMAILS.
    allowed = {x.strip().lower() for x in str(os.environ.get("ZIVO_ALLOWED_EMAILS") or "").split(",") if x.strip()}
    if len(allowed) == 1:
        return allowed
    return set()


def _owner_file_matches(email: str, sub: str) -> bool:
    """True when the first-run owner-bootstrap file names this identity."""
    if not email:
        return False
    raw = str(os.environ.get("ZIVO_AUTH_OWNER_FILE") or "").strip()
    path = os.path.expanduser(raw) if raw else os.path.join(os.path.expanduser("~"), ".config", "zivo", "auth_owner.json")
    try:
        import json
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return False
        owner_email = str(data.get("email") or "").strip().lower()
        owner_sub = str(data.get("sub") or "").strip()
        if owner_email != email:
            return False
        return bool(not owner_sub or not sub or owner_sub == sub)
    except Exception:
        return False


def schema_for_identity(identity: Any) -> str:
    """Deterministic tenant schema for a Google identity; owner account stays on public."""
    if not isinstance(identity, dict):
        return "u_" + hashlib.sha256(b"anonymous").hexdigest()[:16]
    email = str(identity.get("email") or "").strip().lower()
    sub = str(identity.get("sub") or "").strip()
    if email and (email in owner_emails() or _owner_file_matches(email, sub)):
        return "public"
    basis = sub.encode("utf-8") if sub else email.encode("utf-8")
    if not basis:
        basis = b"anonymous"
    return "u_" + hashlib.sha256(basis).hexdigest()[:16]


def schema_for_guest(guest_id: Any) -> Optional[str]:
    """Deterministic isolated schema for a signed guest preview (never public)."""
    import re as _re
    gid = str(guest_id or "").strip()
    if not _re.fullmatch(r"[A-Za-z0-9_-]{16,80}", gid):
        return None
    return "g_" + hashlib.sha256(("guest:" + gid).encode("utf-8")).hexdigest()[:16]


def activate(schema: Any, user: Optional[Dict[str, Any]] = None):
    chosen = schema if valid_schema(schema) else "public"
    return (_schema_var.set(chosen), _user_var.set(user if isinstance(user, dict) else None))


def reset(tokens: Tuple[Any, Any]) -> None:
    try:
        _schema_var.reset(tokens[0])
        _user_var.reset(tokens[1])
    except Exception:
        pass


def activate_for(schema: Any, user: Optional[Dict[str, Any]] = None):
    return activate(schema, user)


def sid_key(value: Any) -> str:
    """Namespace an in-memory/client-supplied id by the current tenant schema.

    The owner/local `public` schema keeps raw ids for backwards compatibility;
    every other tenant gets an unambiguous `schema|id` key.
    """
    sc = current_schema()
    text = str(value)
    return text if sc == "public" else sc + "|" + text


def pi_session_prefix(schema: Optional[str] = None) -> str:
    """Filename prefix for Pi session files owned by a tenant schema."""
    sc = schema or current_schema()
    if sc == "public":
        return "zivo_"
    return "zivo_" + hashlib.sha256(sc.encode("utf-8")).hexdigest()[:8] + "_"


_PI_PUBLIC_NAME_RE = re.compile(r"^(?:.*_)?zivo_[0-9a-f]{32}\.jsonl$")
_PI_TENANT_NAME_RE = re.compile(r"^(?:.*_)?zivo_[0-9a-f]{8}_[0-9a-f]{32}\.jsonl$")


def is_public_pi_filename(name: str) -> bool:
    return bool(_PI_PUBLIC_NAME_RE.fullmatch(name) and not _PI_TENANT_NAME_RE.fullmatch(name))


def is_tenant_pi_filename(name: str) -> bool:
    return bool(_PI_TENANT_NAME_RE.fullmatch(name))


def temp_tag() -> str:
    """Short unambiguous tag for per-tenant temporary/work files ('' for public)."""
    sc = current_schema()
    if sc == "public":
        return ""
    return "t" + hashlib.sha256(sc.encode("utf-8")).hexdigest()[:8]


def temp_prefix(base: str) -> str:
    tag = temp_tag()
    return base if not tag else base + "-" + tag


def owns_temp_name(name: str, base: str) -> bool:
    """True when a temp file/dir named with `base` belongs to the current tenant.

    Public (owner/local) owns untagged names and never tenant-tagged ones; each
    other schema owns only names tagged with its own 8-hex digest.
    """
    text = str(name or "")
    base = str(base or "")
    if not base or not text.startswith(base):
        return False
    rest = text[len(base):]
    if rest and rest[0] not in ("-", "_"):
        return False
    rest = rest[1:]
    m = re.search(r"(?:^|[-_])t([0-9a-f]{8})[-_]", rest)
    tag = temp_tag()
    if not tag:
        return not m
    return bool(m and ("t" + m.group(1)) == tag)
