#!/usr/bin/env python3
"""Scoped API tokens for hosted Zivo MCP and automation clients.

Raw token format: ``zvp_<tag>_<prefix>_<secret>``. The tag encodes the tenant
schema (``p`` for the public schema, otherwise the schema name), the prefix is a
10 character public lookup id and the secret is a 256-bit URL-safe value. Only
the SHA-256 hash of the raw token is stored. Tokens live inside each tenant
schema and are excluded from exports and backups.

Bearer verification opens a raw connection to the token's schema without
running migrations: the schema must already be at version 21 or newer.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import google_auth
import tenant

try:
    import history_db
except Exception:  # pragma: no cover - history_db is always present in the app
    history_db = None

ALLOWED_SCOPES = ("read", "chat", "review", "write", "automation")
DEFAULT_EXPIRY_DAYS = 90
MIN_EXPIRY_DAYS = 1
MAX_EXPIRY_DAYS = 365
MAX_ACTIVE_TOKENS = 20
MAX_NAME_LEN = 80
TOKEN_PREFIX_LEN = 10
TOKEN_MIN_SCHEMA_VERSION = 21
LAST_USED_THROTTLE_SEC = 60
_PREFIX_ALPHABET = string.ascii_letters + string.digits
_TOKEN_TAG_RE = re.compile(r"^(?:p|u_[0-9a-f]{16}|[a-z][a-z0-9_]{0,62})$")
_TOKEN_PREFIX_RE = re.compile(r"^[A-Za-z0-9-]{10}$")
_TOKEN_SECRET_RE = re.compile(r"^[A-Za-z0-9-]{20,128}$")
_TOKEN_CREATE_LOCK_KEY = 774123458
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


class TokenLimitError(ValueError):
    """Raised when a tenant already has the maximum number of active tokens."""


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def generate_token(schema: Any) -> Dict[str, str]:
    """Return a fresh raw token, prefix, SHA-256 hash and schema tag."""
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema")
    tag = "p" if schema == "public" else str(schema)
    prefix = "".join(secrets.choice(_PREFIX_ALPHABET) for _ in range(TOKEN_PREFIX_LEN))
    secret = secrets.token_urlsafe(32).replace("_", "-")
    raw = "zvp_%s_%s_%s" % (tag, prefix, secret)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return {"token": raw, "prefix": prefix, "hash": digest, "tag": tag}


def parse_token(raw: Any) -> Dict[str, str]:
    """Validate a raw token and derive its schema, prefix and hash.

    Raises ``ValueError`` when the value is not a canonical Zivo API token.
    """
    if not isinstance(raw, str):
        raise ValueError("invalid token")
    if not raw or len(raw) > 512 or any(ch.isspace() for ch in raw):
        raise ValueError("invalid token")
    # Split from the right: prefix and secret never contain '_' while schema tags can.
    parts = raw.rsplit("_", 2)
    if len(parts) != 3:
        raise ValueError("invalid token")
    head, prefix, secret = parts
    if not head.startswith("zvp_"):
        raise ValueError("invalid token")
    tag = head[4:]
    if not _TOKEN_TAG_RE.fullmatch(tag) or tag == "public":
        raise ValueError("invalid token")
    if not _TOKEN_PREFIX_RE.fullmatch(prefix) or not _TOKEN_SECRET_RE.fullmatch(secret):
        raise ValueError("invalid token")
    schema = "public" if tag == "p" else tag
    if not tenant.valid_schema(schema):
        raise ValueError("invalid token")
    return {
        "schema": schema,
        "prefix": prefix,
        "token_hash": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }


def clean_scopes(scopes: Any) -> List[str]:
    """Validate a scope list and return unique scopes in request order."""
    if scopes is None:
        return list(ALLOWED_SCOPES)
    if isinstance(scopes, (str, bytes)) or not isinstance(scopes, (list, tuple)):
        raise ValueError("scopes must be a list")
    out: List[str] = []
    for item in scopes:
        if not isinstance(item, str):
            raise ValueError("scopes must be strings")
        scope = item.strip()
        if not scope:
            continue
        if scope not in ALLOWED_SCOPES:
            raise ValueError("unknown scope: %s" % scope[:40])
        if scope not in out:
            out.append(scope)
    if not out:
        raise ValueError("at least one scope is required")
    return out


def clean_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("token name is required")
    clean = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", name)).strip()
    if not clean:
        raise ValueError("token name is required")
    if len(clean) > MAX_NAME_LEN:
        raise ValueError("token name must be %d characters or fewer" % MAX_NAME_LEN)
    return clean


def clean_expiry_days(value: Any) -> int:
    if value is None or value == "":
        return DEFAULT_EXPIRY_DAYS
    if isinstance(value, bool):
        raise ValueError("expires_days must be an integer from 1 to 365")
    if isinstance(value, int):
        days = value
    elif isinstance(value, str) and value.strip().isdigit():
        days = int(value.strip())
    else:
        raise ValueError("expires_days must be an integer from 1 to 365")
    if days < MIN_EXPIRY_DAYS or days > MAX_EXPIRY_DAYS:
        raise ValueError("expires_days must be between %d and %d" % (MIN_EXPIRY_DAYS, MAX_EXPIRY_DAYS))
    return days


def _token_public(row: Dict[str, Any]) -> Dict[str, Any]:
    scopes = row.get("scopes") or []
    if isinstance(scopes, str):
        scopes = [s.strip() for s in scopes.strip("{}").split(",") if s.strip()]
    return {
        "id": int(row.get("id") or 0),
        "prefix": str(row.get("prefix") or ""),
        "name": str(row.get("name") or ""),
        "scopes": [str(s) for s in scopes],
        "expires_at": _iso(row.get("expires_at")),
        "last_used_at": _iso(row.get("last_used_at")),
        "revoked_at": _iso(row.get("revoked_at")),
        "created_at": _iso(row.get("created_at")),
    }


def create_token(user_schema: Any, name: Any, scopes: Any = None,
                 expires_days: Any = None) -> Dict[str, Any]:
    """Create a token in the current tenant schema and return raw token + metadata once."""
    if not tenant.valid_schema(user_schema):
        raise ValueError("invalid tenant schema")
    clean = clean_name(name)
    scope_list = clean_scopes(scopes)
    days = clean_expiry_days(expires_days)
    if history_db is None:
        raise RuntimeError("database module unavailable")

    last_error: Optional[Exception] = None
    for _attempt in range(5):
        generated = generate_token(user_schema)
        try:
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_TOKEN_CREATE_LOCK_KEY,))
                    active_row = conn.execute(
                        "SELECT count(*) AS c FROM api_tokens WHERE revoked_at IS NULL "
                        "AND (expires_at IS NULL OR expires_at > now())"
                    ).fetchone()
                    active = int((active_row or {}).get("c") or 0)
                    if active >= MAX_ACTIVE_TOKENS:
                        raise TokenLimitError("maximum of %d active tokens reached" % MAX_ACTIVE_TOKENS)
                    row = conn.execute(
                        "INSERT INTO api_tokens (prefix, token_hash, name, scopes, expires_at) "
                        "VALUES (%s, %s, %s, %s, now() + make_interval(days => %s)) RETURNING *",
                        (generated["prefix"], generated["hash"], clean, scope_list, days),
                    ).fetchone()
            if not row:
                raise RuntimeError("token insert failed")
            return {"token": generated["token"], "token_meta": _token_public(row)}
        except TokenLimitError:
            raise
        except Exception as exc:
            last_error = exc
            if isinstance(exc, ValueError):
                raise
            # Prefix/hash collisions are astronomically unlikely; retry only on duplicate key.
            if "duplicate key" in str(exc).lower():
                continue
            raise
    raise RuntimeError("could not allocate a unique token prefix") from last_error


def list_tokens() -> List[Dict[str, Any]]:
    """List tokens in the current tenant schema without hashes or raw values."""
    if history_db is None:
        return []
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT id, prefix, name, scopes, expires_at, last_used_at, revoked_at, created_at "
            "FROM api_tokens ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [_token_public(r) for r in rows]


def revoke_token(token_id: Any) -> Optional[Dict[str, Any]]:
    """Mark one token revoked in the current tenant schema; return metadata or None."""
    if isinstance(token_id, bool):
        return None
    try:
        tid = int(token_id)
    except (TypeError, ValueError):
        return None
    if tid <= 0 or history_db is None:
        return None
    with history_db._connect() as conn:
        row = conn.execute(
            "UPDATE api_tokens SET revoked_at = COALESCE(revoked_at, now()) WHERE id = %s RETURNING *",
            (tid,),
        ).fetchone()
    return _token_public(row) if row else None


def _local_user(schema: str) -> Optional[Dict[str, Any]]:
    try:
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT google_sub, email, name, picture FROM public.auth_users "
                "WHERE user_schema = %s ORDER BY last_login_at DESC NULLS LAST, id ASC LIMIT 1",
                (schema,),
            ).fetchone()
    except Exception:
        row = None
    if row:
        return {
            "sub": str(row.get("google_sub") or ""),
            "email": str(row.get("email") or "").lower(),
            "name": str(row.get("name") or ""),
            "picture": str(row.get("picture") or ""),
        }
    if schema == "public":
        return {"sub": "", "email": "", "name": "Local workspace", "picture": ""}
    return None


def verify_bearer(authorization_header: Any) -> Optional[Dict[str, Any]]:
    """Validate an Authorization header and return auth context or None.

    Never consults cookies. Opens the token schema with a raw connection (no
    migrations, no DDL); schemas missing schema_state or older than v21 are
    rejected. Returns {user, schema, scopes, token_id, via: 'bearer'}.
    """
    if isinstance(authorization_header, (bytes, bytearray)):
        try:
            authorization_header = bytes(authorization_header).decode("utf-8")
        except Exception:
            return None
    if not isinstance(authorization_header, str):
        return None
    header = authorization_header.strip()
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    raw = parts[1].strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    try:
        parsed = parse_token(raw)
    except ValueError:
        return None
    schema = parsed["schema"]
    if history_db is None:
        return None
    try:
        with history_db._raw_connect(schema) as conn:
            state = conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()
            if not state or int(state.get("version") or 0) < TOKEN_MIN_SCHEMA_VERSION:
                return None
            row = conn.execute(
                "SELECT *, now() AS zivo_now FROM api_tokens WHERE prefix = %s",
                (parsed["prefix"],),
            ).fetchone()
            if not row:
                return None
            stored_hash = str(row.get("token_hash") or "")
            if not stored_hash or not hmac.compare_digest(stored_hash, parsed["token_hash"]):
                return None
            if row.get("revoked_at") is not None:
                return None
            db_now = row.get("zivo_now")
            if not isinstance(db_now, datetime):
                db_now = datetime.now(timezone.utc)
            expires_at = row.get("expires_at")
            if expires_at is not None:
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= db_now:
                    return None

            auth_enabled = bool(google_auth.enabled())
            if not auth_enabled and schema == "public":
                user = _local_user(schema)
                if user is None:
                    return None
            else:
                urow = conn.execute(
                    "SELECT google_sub, email, name, picture FROM public.auth_users "
                    "WHERE user_schema = %s ORDER BY last_login_at DESC NULLS LAST, id ASC LIMIT 1",
                    (schema,),
                ).fetchone()
                if not urow:
                    return None
                user = {
                    "sub": str(urow.get("google_sub") or ""),
                    "email": str(urow.get("email") or "").lower(),
                    "name": str(urow.get("name") or ""),
                    "picture": str(urow.get("picture") or ""),
                }
            if auth_enabled:
                try:
                    if not google_auth.admit(user):
                        return None
                except Exception:
                    return None

            last_used = row.get("last_used_at")
            if last_used is not None and last_used.tzinfo is None:
                last_used = last_used.replace(tzinfo=timezone.utc)
            if last_used is None or (db_now - last_used).total_seconds() >= LAST_USED_THROTTLE_SEC:
                conn.execute(
                    "UPDATE api_tokens SET last_used_at = now() WHERE id = %s "
                    "AND (last_used_at IS NULL OR last_used_at <= now() - interval '60 seconds')",
                    (int(row["id"]),),
                )
            scopes = row.get("scopes") or []
            if isinstance(scopes, str):
                scopes = [s.strip() for s in scopes.strip("{}").split(",") if s.strip()]
            return {
                "user": user,
                "schema": schema,
                "scopes": [str(s) for s in scopes],
                "token_id": int(row["id"]),
                "via": "bearer",
            }
    except Exception:
        return None


_COOKIE_ONLY_PREFIXES = (
    "/api/tokens",
    "/api/auth",
    "/api/account",
    "/api/data",
    "/api/google",
    "/api/classroom",
)


def _cookie_only_path(path: str) -> bool:
    for prefix in _COOKIE_ONLY_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


_ROUTE_RULES: List[Tuple[Tuple[str, ...], re.Pattern, Tuple[str, ...]]] = [
    # Core reads
    (("GET",), re.compile(r"/api/health"), ("read",)),
    (("GET",), re.compile(r"/api/ready"), ("read",)),
    (("GET",), re.compile(r"/api/cache_stats"), ("read",)),
    (("GET",), re.compile(r"/api/events"), ("read",)),
    (("GET",), re.compile(r"/api/sql/datasets"), ("read",)),
    (("POST",), re.compile(r"/api/sql/run"), ("read",)),
    (("GET",), re.compile(r"/api/progress"), ("read",)),
    (("GET",), re.compile(r"/api/diagram_job"), ("read", "write")),
    (("POST",), re.compile(r"/api/diagram_job"), ("write",)),
    (("POST",), re.compile(r"/api/diagram_job/cancel"), ("write",)),
    (("GET",), re.compile(r"/api/tts"), ("read",)),
    (("GET",), re.compile(r"/api/speech/packs"), ("read",)),
    (("GET",), re.compile(r"/api/llm/options"), ("read",)),
    (("POST",), re.compile(r"/api/llm/select"), ("write",)),
    # Sessions
    (("GET",), re.compile(r"/api/sessions"), ("read",)),
    (("GET",), re.compile(r"/api/sessions/[A-Za-z0-9_-]{4,80}"), ("read",)),
    (("PATCH",), re.compile(r"/api/sessions/[A-Za-z0-9_-]{4,80}"), ("write",)),
    (("DELETE",), re.compile(r"/api/sessions/[A-Za-z0-9_-]{4,80}"), ("write",)),
    (("POST",), re.compile(r"/api/sessions/[A-Za-z0-9_-]{4,80}/fork"), ("write",)),
    (("POST",), re.compile(r"/api/sessions/[A-Za-z0-9_-]{4,80}/learning_path"), ("write",)),
    # Chat and voice input
    (("POST",), re.compile(r"/api/chat/cancel"), ("chat",)),
    (("POST",), re.compile(r"/api/listening/(?:start|chunk|end|cancel)"), ("chat",)),
    (("POST",), re.compile(r"/api/voice/command"), ("chat",)),
    (("POST",), re.compile(r"/api/message_edit"), ("chat", "write")),
    (("POST",), re.compile(r"/api/translit"), ("read", "chat")),
    # Dictation
    (("GET",), re.compile(r"/api/dictation"), ("read",)),
    (("GET",), re.compile(r"/api/dictation/vocab"), ("read",)),
    (("DELETE",), re.compile(r"/api/dictation/vocab/\d{1,12}"), ("write",)),
    # Reading, writing, recaps
    (("GET",), re.compile(r"/api/reading/passages"), ("read",)),
    (("GET",), re.compile(r"/api/recaps"), ("read",)),
    (("DELETE",), re.compile(r"/api/recaps/\d{1,12}"), ("write",)),
    (("GET",), re.compile(r"/api/writing"), ("read",)),
    # Profile, memories, profile library
    (("GET",), re.compile(r"/api/profile"), ("read",)),
    (("POST",), re.compile(r"/api/profile"), ("write",)),
    (("GET",), re.compile(r"/api/library"), ("read",)),
    (("GET",), re.compile(r"/api/insights"), ("read",)),
    (("GET",), re.compile(r"/api/search"), ("read",)),
    (("GET",), re.compile(r"/api/digest"), ("read",)),
    (("GET",), re.compile(r"/api/report"), ("read",)),
    (("GET",), re.compile(r"/api/mastery"), ("read", "review")),
    (("POST",), re.compile(r"/api/memories"), ("write",)),
    (("PATCH",), re.compile(r"/api/memories/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/memories/\d{1,12}"), ("write",)),
    # Notes
    (("GET",), re.compile(r"/api/notes"), ("read",)),
    (("GET",), re.compile(r"/api/notes/\d{1,12}"), ("read",)),
    (("POST",), re.compile(r"/api/notes/generate"), ("write", "chat")),
    (("PATCH",), re.compile(r"/api/notes/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/notes/\d{1,12}"), ("write",)),
    (("POST",), re.compile(r"/api/notes/\d{1,12}/study"), ("read", "review")),
    # Diagrams
    (("GET",), re.compile(r"/api/diagrams"), ("read",)),
    (("GET",), re.compile(r"/api/diagrams/\d{1,12}(?:/(?:view|download))?"), ("read",)),
    (("POST",), re.compile(r"/api/diagrams/generate"), ("write",)),
    (("POST",), re.compile(r"/api/diagrams/\d{1,12}/(?:refine|study)"), ("write",)),
    (("PATCH",), re.compile(r"/api/diagrams/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/diagrams/\d{1,12}"), ("write",)),
    # Review, quizzes, exams, vocabulary
    (("GET",), re.compile(r"/api/review"), ("read", "review")),
    (("GET",), re.compile(r"/api/review/summary"), ("read", "review")),
    (("GET",), re.compile(r"/api/review/(?:insights|forecast)"), ("read", "review")),
    (("POST",), re.compile(r"/api/review/answer"), ("review",)),
    (("POST",), re.compile(r"/api/review/grade"), ("review",)),
    (("POST",), re.compile(r"/api/review/attempt"), ("review",)),
    (("POST",), re.compile(r"/api/review/(?:snooze|unsnooze|known)"), ("review",)),
    (("POST",), re.compile(r"/api/review/say_back/(?:start|attempt)"), ("review", "chat")),
    (("POST",), re.compile(r"/api/quiz_answer"), ("review",)),
    (("POST",), re.compile(r"/api/quiz_confidence"), ("review",)),
    (("GET",), re.compile(r"/api/learning/(?:state|prefs|spine|proofs|lesson|code_languages|verify_schema|verify_deck)"), ("read",)),
    (("POST",), re.compile(r"/api/learning/lesson"), ("read", "write", "review")),
    (("POST",), re.compile(r"/api/learning/verify_check"), ("review", "chat")),
    (("POST",), re.compile(r"/api/learning/verify_audit"), ("read", "review", "chat")),
    (("GET",), re.compile(r"/api/voice/capabilities"), ("read",)),
    (("POST",), re.compile(r"/api/ops/backup"), ("automation",)),
    (("GET",), re.compile(r"/api/proofs(?:/chain)?"), ("read",)),
    (("POST",), re.compile(r"/api/proofs/challenge"), ("review", "chat")),
    (("POST",), re.compile(r"/api/proofs/\d{1,12}/share"), ("write",)),
    (("GET",), re.compile(r"/api/ingest/jobs/[0-9a-fA-F\-]{32,36}"), ("read", "write", "automation")),
    (("GET",), re.compile(r"/api/banks/enriched"), ("read", "review")),
    (("POST",), re.compile(r"/api/exams/\d{1,12}/review-misses"), ("review", "write")),
    (("POST",), re.compile(r"/api/code_review"), ("review",)),
    (("POST",), re.compile(r"/api/voice_quiz/(?:start|answer|repeat|stop)"), ("review",)),
    (("POST",), re.compile(r"/api/practice_block"), ("review", "chat")),
    (("POST",), re.compile(r"/api/quiz_packs"), ("write", "chat")),
    (("GET",), re.compile(r"/api/quiz_packs"), ("read",)),
    (("GET",), re.compile(r"/api/quiz_packs/\d{1,12}(?:/items)?"), ("read",)),
    (("GET",), re.compile(r"/api/quiz_packs/\d{1,12}/export"), ("read", "review")),
    (("POST",), re.compile(r"/api/quiz_packs/import"), ("write",)),
    # MCQ Studio and generic job polling/cancel
    (("GET",), re.compile(r"/api/jobs"), ("read", "automation")),
    (("GET",), re.compile(r"/api/jobs/[0-9a-fA-F\-]{32,36}"), ("read", "automation")),
    (("POST",), re.compile(r"/api/jobs/[0-9a-fA-F\-]{32,36}/cancel"), ("write", "automation")),
    (("GET",), re.compile(r"/api/documents/[A-Za-z0-9_-]{4,80}/content-map"), ("read",)),
    (("POST",), re.compile(r"/api/mcq/analyze"), ("read", "write")),
    (("POST",), re.compile(r"/api/mcq/jobs"), ("write", "automation")),
    (("GET",), re.compile(r"/api/mcq/jobs"), ("read", "automation")),
    (("GET",), re.compile(r"/api/mcq/jobs/[0-9a-fA-F\-]{32,36}"), ("read", "automation")),
    (("POST",), re.compile(r"/api/mcq/jobs/[0-9a-fA-F\-]{32,36}/cancel"), ("write", "automation")),
    (("POST",), re.compile(r"/api/mcq/packs/\d{1,12}/resume"), ("write", "automation")),
    (("GET",), re.compile(r"/api/banks"), ("read", "review")),
    (("DELETE",), re.compile(r"/api/banks/\d{1,12}"), ("write", "review")),
    (("GET",), re.compile(r"/api/prep/(?:home|search|current-affairs|health|exams/[a-z0-9-]{1,80}|sessions/[0-9a-fA-F-]{32,36}/current)"), ("read", "review")),
    (("GET",), re.compile(r"/api/admin/mcq/(?:status|tasks|uniqueness)"), ("read", "automation")),
    (("POST",), re.compile(r"/api/prep/sessions(?:/[0-9a-fA-F-]{32,36}/(?:next|answer|end|continue))?"), ("read", "write", "review")),
    (("POST",), re.compile(r"/api/prep/items/\d{1,18}/report"), ("write", "review")),
    (("GET",), re.compile(r"/api/exams"), ("read",)),
    (("GET",), re.compile(r"/api/exams/\d{1,12}"), ("read",)),
    (("POST",), re.compile(r"/api/exams"), ("write", "review")),
    (("POST",), re.compile(r"/api/exams/\d{1,12}/(?:answer|submit)"), ("review", "write")),
    (("GET",), re.compile(r"/api/export/anki"), ("read",)),
    (("GET",), re.compile(r"/api/vocab"), ("read",)),
    (("POST",), re.compile(r"/api/vocab"), ("write", "review")),
    (("POST",), re.compile(r"/api/vocab/grade"), ("review",)),
    (("DELETE",), re.compile(r"/api/vocab/\d{1,12}"), ("write",)),
    # Documents and collections
    (("GET",), re.compile(r"/api/documents"), ("read",)),
    (("GET",), re.compile(r"/api/documents/[A-Za-z0-9_-]{4,80}"), ("read",)),
    (("PATCH",), re.compile(r"/api/documents/[A-Za-z0-9_-]{4,80}"), ("write",)),
    (("DELETE",), re.compile(r"/api/documents/[A-Za-z0-9_-]{4,80}"), ("write",)),
    (("POST",), re.compile(r"/api/upload"), ("write",)),
    (("GET",), re.compile(r"/api/document_collections"), ("read",)),
    (("POST",), re.compile(r"/api/document_collections"), ("write",)),
    (("PATCH",), re.compile(r"/api/document_collections/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/document_collections/\d{1,12}"), ("write",)),
    (("GET",), re.compile(r"/api/goal_spaces"), ("read",)),
    (("POST",), re.compile(r"/api/goal_spaces"), ("write",)),
    (("PATCH",), re.compile(r"/api/goal_spaces/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/goal_spaces/\d{1,12}"), ("write",)),
    # Selections
    (("GET",), re.compile(r"/api/selections"), ("read",)),
    (("POST",), re.compile(r"/api/selections"), ("write", "chat")),
    (("PATCH",), re.compile(r"/api/selections/\d{1,12}"), ("write",)),
    (("DELETE",), re.compile(r"/api/selections/\d{1,12}"), ("write",)),
    # Schedule, plan, focus, weekly review
    (("GET",), re.compile(r"/api/schedule"), ("read",)),
    (("POST",), re.compile(r"/api/schedule/apply"), ("write", "automation")),
    (("GET",), re.compile(r"/api/focus/current"), ("read",)),
    (("POST",), re.compile(r"/api/focus/start"), ("automation", "write")),
    (("POST",), re.compile(r"/api/focus/end"), ("automation", "write")),
    (("GET",), re.compile(r"/api/weekly_review"), ("read",)),
    (("POST",), re.compile(r"/api/weekly_review"), ("write",)),
    (("GET",), re.compile(r"/api/plan/feed"), ("read",)),
    (("GET",), re.compile(r"/api/plan"), ("read",)),
    (("POST",), re.compile(r"/api/plan"), ("write", "automation")),
    (("PATCH",), re.compile(r"/api/plan/\d{1,12}"), ("write", "automation")),
    (("DELETE",), re.compile(r"/api/plan/\d{1,12}"), ("write", "automation")),
    (("POST",), re.compile(r"/api/today/task"), ("write", "automation")),
    (("POST",), re.compile(r"/api/today/repick"), ("write", "automation")),
    # LMS feeds and busy calendar
    (("GET",), re.compile(r"/api/lms/feeds"), ("read", "automation")),
    (("POST",), re.compile(r"/api/lms/feeds"), ("automation", "write")),
    (("DELETE",), re.compile(r"/api/lms/feeds/\d{1,12}"), ("automation", "write")),
    (("GET",), re.compile(r"/api/calendar/busy"), ("read", "automation")),
    (("POST",), re.compile(r"/api/calendar/busy"), ("automation", "write")),
    (("DELETE",), re.compile(r"/api/calendar/busy"), ("automation", "write")),
    # Webhooks and delivery console
    (("GET",), re.compile(r"/api/hooks"), ("read", "automation")),
    (("POST",), re.compile(r"/api/hooks"), ("automation",)),
    (("PATCH",), re.compile(r"/api/hooks/\d{1,12}"), ("automation",)),
    (("DELETE",), re.compile(r"/api/hooks/\d{1,12}"), ("automation",)),
    (("GET",), re.compile(r"/api/hooks/\d{1,12}/deliveries"), ("read", "automation")),
    (("GET",), re.compile(r"/api/hook_deliveries"), ("read", "automation")),
    (("POST",), re.compile(r"/api/hook_deliveries/\d{1,12}/retry"), ("automation",)),
    # ETA durable async endpoints (/api/data/*/async and /api/ops/async stay cookie-only)
    (("GET",), re.compile(r"/api/eta/jobs/[0-9a-fA-F\-]{32,36}"), ("read", "automation")),
    (("GET",), re.compile(r"/api/eta/executions/[0-9a-fA-F\-]{32,36}"), ("read", "automation")),
    (("GET",), re.compile(r"/api/chat/events"), ("chat", "read")),
    (("POST",), re.compile(r"/api/chat/async"), ("chat",)),
    (("POST",), re.compile(r"/api/prewarm"), ("chat",)),
    (("POST",), re.compile(r"/api/learning/action/async"), ("chat", "write")),
    (("POST",), re.compile(r"/api/tts/async"), ("chat", "write", "review")),
    (("POST",), re.compile(r"/api/oral_recall/grade/async"), ("review", "chat")),
    (("POST",), re.compile(r"/api/research/deep"), ("chat", "write")),
    (("POST",), re.compile(r"/api/asr/async"), ("write", "chat", "review")),
    (("POST",), re.compile(r"/api/upload/extract/async"), ("write",)),
    (("POST",), re.compile(r"/api/documents/from_url/async"), ("write",)),
    (("POST",), re.compile(r"/api/llm/async"), ("chat", "write", "review")),
    (("POST",), re.compile(r"/api/selection_action/async"), ("chat", "write")),
    (("POST",), re.compile(r"/api/writing/analyze/async"), ("chat", "write")),
    (("POST",), re.compile(r"/api/code_review/async"), ("review",)),
    (("POST",), re.compile(r"/api/reading/coach/async"), ("review", "chat")),
    (("POST",), re.compile(r"/api/quiz_hint/async"), ("review", "chat")),
    (("POST",), re.compile(r"/api/quiz_followup/async"), ("review", "chat")),
    (("POST",), re.compile(r"/api/practice_block/async"), ("review", "chat")),
    (("POST",), re.compile(r"/api/plan/generate/async"), ("write", "automation")),
    (("POST",), re.compile(r"/api/recap/async"), ("write", "review")),
    (("POST",), re.compile(r"/api/hooks/test/async"), ("automation",)),
    (("POST",), re.compile(r"/api/lms/feeds/\d{1,12}/refresh/async"), ("automation", "write")),
    (("POST",), re.compile(r"/api/blog/publish/async"), ("automation",)),
]


def scope_allows(method: Any, path: Any, scopes: Any) -> bool:
    """Default-deny bearer scope check for an HTTP method and API path.

    Cookie-only prefixes are always denied for bearer tokens. Unknown routes and
    paths outside /api/ are denied. Returns True only when one of the token's
    valid scopes is listed for the matched method and route.
    """
    if not isinstance(method, str) or not isinstance(path, str):
        return False
    verb = method.strip().upper()
    if verb not in ("GET", "POST", "PATCH", "DELETE"):
        return False
    raw_path = path.strip()
    if not raw_path:
        return False
    raw_path = raw_path.split("?", 1)[0].split("#", 1)[0]
    if not raw_path.startswith("/api/"):
        return False
    if ("\\" in raw_path or "//" in raw_path or "%" in raw_path or ".." in raw_path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path)):
        return False
    if _cookie_only_path(raw_path):
        return False
    if isinstance(scopes, str) or not isinstance(scopes, Iterable):
        scope_set = set()
    else:
        scope_set = {s for s in scopes if isinstance(s, str) and s in ALLOWED_SCOPES}
    if not scope_set:
        return False
    for methods, pattern, allowed in _ROUTE_RULES:
        if verb not in methods:
            continue
        if pattern.fullmatch(raw_path):
            return any(scope in scope_set for scope in allowed)
    return False
