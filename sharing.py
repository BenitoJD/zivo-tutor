#!/usr/bin/env python3
"""Sharing primitives for Zivo (Workstream E, Wave 1 quiz pack portability and
Wave 3 report / note / diagram share links).

Design notes:
- Only SHA-256 token hashes are stored. Raw tokens are returned once at creation.
- Token lookup reads only public.share_registry on a no-migrate raw connection.
- Public tenant reads use a raw connection with search_path set and verify
  schema_state.version >= 21 before touching any table. No DDL and no
  history_db._ensure_schema calls run on public lookup paths.
- Public pages are flat, escaped server HTML with strict CSP headers.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import secrets
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from psycopg import sql as psql

import mcq_formats
import notes_studio
import quiz_packs
import review_scheduler
import tenant

MIN_SHARE_SCHEMA_VERSION = 21
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
SHAREABLE_KINDS = ("note", "diagram")
SHARE_TABLES = {"note": "notes_sheets", "diagram": "diagrams"}
REPORT_DAYS = (7, 30, 90)
MAX_REPORT_EXPIRY_DAYS = 90
MAX_LINK_EXPIRY_DAYS = 365
MAX_QUIZ_IMPORT_BYTES = 64 * 1024
MAX_MCQ_QUIZ_IMPORT_BYTES = 2 * 1024 * 1024
QUIZ_PACK_FORMAT = "zivo.quizpack"

X_ROBOTS_TAG = "noindex, nofollow, noarchive"
X_FRAME_OPTIONS_PUBLIC = "DENY"
PUBLIC_CSP = (
    "default-src 'none'; style-src 'unsafe-inline' 'self'; font-src 'self'; img-src data:; script-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# Diagram wrapper pages embed /s/<token>/diagram in a same-origin iframe; scripts stay disabled.
PUBLIC_CSP_FRAMED = (
    "default-src 'none'; style-src 'unsafe-inline' 'self'; font-src 'self'; img-src data:; script-src 'none'; "
    "frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
DIAGRAM_IFRAME_CSP = (
    "frame-ancestors 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; connect-src 'none'; base-uri 'none'; form-action 'none'"
)

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]+")


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------
def generate_token() -> str:
    """Return a 32-byte URL-safe share token (43 characters)."""
    return secrets.token_urlsafe(32)


def token_hash(token: Any) -> str:
    """SHA-256 hex digest used for storage and registry lookup."""
    if not isinstance(token, str):
        return ""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_token_format(token: Any) -> bool:
    """Tokens must be 32 to 64 URL-safe characters."""
    return isinstance(token, str) and bool(TOKEN_RE.fullmatch(token))


# ---------------------------------------------------------------------------
# Rate limits (in-memory token buckets, no external dependencies)
# ---------------------------------------------------------------------------
RATE_LIMIT_RULES = {
    "token_get": (120, 60.0),
    "share_list": (60, 60.0),
    "share_create": (20, 3600.0),
}


class RateDecision(tuple):
    """Rate limit decision that behaves as (allowed, retry_after) and as a bool."""

    def __new__(cls, allowed: bool, retry_after: int):
        return tuple.__new__(cls, (bool(allowed), int(retry_after)))

    def __bool__(self) -> bool:
        return bool(self[0])

    @property
    def allowed(self) -> bool:
        return bool(self[0])

    @property
    def retry_after(self) -> int:
        return int(self[1])


class _TokenBucketLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: Dict[str, Tuple[float, float]] = {}

    def allow(self, scope: str, key: str, limit: Optional[int] = None, window_sec: Optional[float] = None) -> RateDecision:
        default_limit, default_window = RATE_LIMIT_RULES.get(str(scope), (60, 60.0))
        try:
            lim = int(limit if limit is not None else default_limit)
        except (TypeError, ValueError):
            lim = int(default_limit)
        try:
            win = float(window_sec if window_sec is not None else default_window)
        except (TypeError, ValueError):
            win = float(default_window)
        lim = max(1, lim)
        win = max(1.0, win)
        bucket_key = "%s|%s" % (scope, str(key or "anonymous")[:300])
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > 4096:
                cutoff = now - 7200.0
                self._buckets = {k: v for k, v in self._buckets.items() if v[1] >= cutoff}
            entry = self._buckets.get(bucket_key)
            if entry is None:
                tokens = float(lim)
            else:
                tokens = min(float(lim), entry[0] + max(0.0, now - entry[1]) * (lim / win))
            if tokens >= 1.0:
                self._buckets[bucket_key] = (tokens - 1.0, now)
                return RateDecision(True, 0)
            self._buckets[bucket_key] = (tokens, now)
            deficit = 1.0 - tokens
            retry = max(1, int(math.ceil(deficit * (win / lim))))
            return RateDecision(False, retry)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


_LIMITER = _TokenBucketLimiter()


def allow(scope: str, key: str, limit: Optional[int] = None, window_sec: Optional[float] = None) -> RateDecision:
    """Check one rate limit unit. Truthy when allowed; unpacks as (allowed, retry_after)."""
    return _LIMITER.allow(scope, key, limit=limit, window_sec=window_sec)


def reset_rate_limits() -> None:
    _LIMITER.reset()


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------
def _clean_text(value: Any, limit: int = 500) -> str:
    s = _CONTROL_RE.sub("", str(value if value is not None else ""))
    s = _LONG_DASH_RE.sub("-", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t\f\v]+", " ", s)
    return s.strip()[:limit]


def _clean_line(value: Any, limit: int = 500) -> str:
    return re.sub(r"\s+", " ", _clean_text(value, limit + 64)).strip()[:limit]


def _esc(value: Any, limit: int = 500) -> str:
    return html.escape(_clean_text(value, limit), quote=True)


def _esc_line(value: Any, limit: int = 500) -> str:
    return html.escape(_clean_line(value, limit), quote=True)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        try:
            return value.astimezone(timezone.utc).isoformat()
        except Exception:
            return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _positive_int(value: Any, name: str = "id") -> int:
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
    if n <= 0 or n > 10 ** 12:
        raise ValueError("%s must be a positive integer" % name)
    return n


def _to_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "1", "yes", "on"):
            return True
        if v in ("false", "0", "no", "off"):
            return False
    raise ValueError("expected true or false")


def _require_schema(user_schema: Optional[str] = None) -> str:
    schema = user_schema if user_schema is not None else tenant.current_schema()
    if not tenant.valid_schema(schema):
        raise ValueError("invalid workspace schema")
    return schema


def _qtable(schema: str, table: str):
    if not tenant.valid_schema(schema):
        raise ValueError("invalid workspace schema")
    return psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(table))


def _raw_public():
    import history_db
    return history_db._raw_connect("public")


class _PublicConnection:
    """Context manager that always closes a raw public connection."""

    def __enter__(self):
        self.conn = _raw_public()
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        _close_quietly(getattr(self, "conn", None))
        return False


def _public_conn():
    return _PublicConnection()


def _close_quietly(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


def _expiry_value(expires_days: Any, expiry: Any, max_days: int) -> datetime:
    if expires_days is None:
        expires_days = 30
    days = _positive_int(expires_days, "expires_days")
    if days > max_days:
        raise ValueError("expires_days must be between 1 and %d" % max_days)
    if expiry is not None:
        if isinstance(expiry, str):
            try:
                expiry = datetime.fromisoformat(expiry.strip().replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("expiry must be an ISO timestamp")
        if not isinstance(expiry, datetime):
            raise ValueError("expiry must be a timestamp")
        exp = _as_utc(expiry)
        if exp <= datetime.now(timezone.utc):
            raise ValueError("expiry must be in the future")
        return exp
    return datetime.now(timezone.utc) + timedelta(days=days)


# ---------------------------------------------------------------------------
# Tenant readonly connection for public token pages (never migrates)
# ---------------------------------------------------------------------------
def open_tenant_readonly(schema: Any):
    """Open a raw connection to one tenant schema after verifying schema v21+.

    Returns None when the schema name is invalid, the schema/state table is
    missing, the version is older than 21, or the database is unreachable.
    This function never runs DDL or history_db._ensure_schema.
    """
    if not tenant.valid_schema(schema):
        return None
    try:
        import history_db
        conn = history_db._raw_connect(schema)
    except Exception:
        return None
    try:
        has_state = conn.execute("SELECT to_regclass('schema_state') AS t").fetchone()
        if not has_state or not has_state.get("t"):
            _close_quietly(conn)
            return None
        row = conn.execute("SELECT version FROM schema_state WHERE id = 1").fetchone()
        if not row or int(row.get("version") or 0) < MIN_SHARE_SCHEMA_VERSION:
            _close_quietly(conn)
            return None
        conn.rollback()
        return conn
    except Exception:
        _close_quietly(conn)
        return None


# ---------------------------------------------------------------------------
# Registry and row projections
# ---------------------------------------------------------------------------
def _link_public(row: Dict[str, Any], kind: str, token: Optional[str] = None) -> Dict[str, Any]:
    expires_at = row.get("expires_at")
    revoked_at = row.get("revoked_at")
    active = bool(row.get("active")) if "active" in row and row.get("active") is not None else (
        revoked_at is None and (expires_at is None or _as_utc(expires_at) > datetime.now(timezone.utc))
    )
    out = {
        "id": int(row["id"]),
        "kind": kind,
        "item_id": int(row.get("item_id") or 0),
        "expires_at": _iso(expires_at),
        "revoked_at": _iso(revoked_at),
        "view_count": int(row.get("view_count") or 0),
        "last_viewed_at": _iso(row.get("last_viewed_at")),
        "created_at": _iso(row.get("created_at")),
        "active": active,
    }
    if token:
        out["token"] = token
        out["url"] = "/s/" + token
    return out


def _report_share_public(row: Dict[str, Any], token: Optional[str] = None) -> Dict[str, Any]:
    expires_at = row.get("expires_at")
    revoked_at = row.get("revoked_at")
    active = bool(row.get("active")) if "active" in row and row.get("active") is not None else (
        revoked_at is None and expires_at is not None and _as_utc(expires_at) > datetime.now(timezone.utc)
    )
    out = {
        "id": int(row["id"]),
        "kind": "report",
        "days": int(row.get("days") or 30),
        "goal_space_id": int(row["goal_space_id"]) if row.get("goal_space_id") is not None else None,
        "include_reflection": bool(row.get("include_reflection")),
        "redact_name": bool(row.get("redact_name", True)),
        "expires_at": _iso(expires_at),
        "revoked_at": _iso(revoked_at),
        "view_count": int(row.get("view_count") or 0),
        "last_viewed_at": _iso(row.get("last_viewed_at")),
        "created_at": _iso(row.get("created_at")),
        "active": active,
    }
    if token:
        out["token"] = token
        out["url"] = "/share/report/" + token
    return out


# ---------------------------------------------------------------------------
# Artifact share links (note / diagram)
# ---------------------------------------------------------------------------
def create_share_link(kind: Any, item_id: Any, user_schema: Optional[str] = None,
                      expires_days: Any = 30, expiry: Any = None) -> Dict[str, Any]:
    """Write a tenant share_links row and public.share_registry row atomically."""
    k = str(kind or "").strip().lower()
    if k not in SHAREABLE_KINDS:
        raise ValueError("kind must be note or diagram")
    iid = _positive_int(item_id, "item_id")
    schema = _require_schema(user_schema)
    exp = _expiry_value(expires_days, expiry, MAX_LINK_EXPIRY_DAYS)
    token = generate_token()
    th = token_hash(token)
    table = SHARE_TABLES[k]
    with _public_conn() as conn:
        with conn.transaction():
            exists = conn.execute(
                psql.SQL("SELECT id FROM {} WHERE id = %s").format(_qtable(schema, table)),
                (iid,),
            ).fetchone()
            if not exists:
                raise LookupError("shared item not found")
            row = conn.execute(
                psql.SQL(
                    "INSERT INTO {}.share_links (token_hash, kind, item_id, expires_at) "
                    "VALUES (%s, %s, %s, %s) "
                    "RETURNING id, token_hash, kind, item_id, expires_at, revoked_at, view_count, last_viewed_at, created_at"
                ).format(psql.Identifier(schema)),
                (th, k, iid, exp),
            ).fetchone()
            conn.execute(
                "INSERT INTO public.share_registry (token_hash, user_schema, kind, link_id, expires_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (th, schema, k, int(row["id"]), exp),
            )
    out = _link_public(row, k, token=token)
    out["token_hash"] = th
    return out


def create_artifact_share(kind: Any, item_id: Any, expires_days: Any = 30,
                          user_schema: Optional[str] = None) -> Dict[str, Any]:
    """Create a note or diagram share link for the active tenant after ownership check."""
    schema = _require_schema(user_schema)
    return create_share_link(kind, item_id, schema, expires_days=expires_days)


def list_artifact_shares(kind: Any = None, item_id: Any = None, user_schema: Optional[str] = None,
                         include_inactive: bool = False) -> List[Dict[str, Any]]:
    schema = _require_schema(user_schema)
    where: List[str] = []
    params: List[Any] = []
    k = None
    if kind not in (None, ""):
        k = str(kind).strip().lower()
        if k not in SHAREABLE_KINDS:
            raise ValueError("kind must be note or diagram")
        where.append("kind = %s")
        params.append(k)
    if item_id is not None and item_id != "":
        where.append("item_id = %s")
        params.append(_positive_int(item_id, "item_id"))
    if not include_inactive:
        where.append("revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())")
    sql_text = (
        "SELECT id, kind, item_id, expires_at, revoked_at, view_count, last_viewed_at, created_at, "
        "(revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())) AS active "
        "FROM {}.share_links"
    )
    if where:
        sql_text += " WHERE " + " AND ".join(where)
    sql_text += " ORDER BY created_at DESC, id DESC LIMIT 200"
    with _public_conn() as conn:
        rows = conn.execute(psql.SQL(sql_text).format(psql.Identifier(schema)), tuple(params)).fetchall()
    return [_link_public(r, str(r.get("kind") or "")) for r in rows]


def list_shares(kind: Any = None, item_id: Any = None, user_schema: Optional[str] = None,
                include_inactive: bool = False) -> List[Dict[str, Any]]:
    return list_artifact_shares(kind=kind, item_id=item_id, user_schema=user_schema,
                                include_inactive=include_inactive)


def revoke_artifact_share(share_id: Any, user_schema: Optional[str] = None) -> bool:
    sid = _positive_int(share_id, "share id")
    schema = _require_schema(user_schema)
    with _public_conn() as conn:
        with conn.transaction():
            row = conn.execute(
                psql.SQL(
                    "UPDATE {}.share_links SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE id = %s RETURNING id, token_hash"
                ).format(psql.Identifier(schema)),
                (sid,),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE public.share_registry SET revoked_at = COALESCE(revoked_at, now()) "
                "WHERE token_hash = %s AND user_schema = %s AND link_id = %s",
                (row["token_hash"], schema, sid),
            )
    return True


def revoke_share(share_id: Any, user_schema: Optional[str] = None) -> bool:
    return revoke_artifact_share(share_id, user_schema=user_schema)


def revoke_share_link(share_id: Any, user_schema: Optional[str] = None) -> bool:
    return revoke_artifact_share(share_id, user_schema=user_schema)


def revoke_links_for_item(kind: Any, item_id: Any, user_schema: Optional[str] = None) -> int:
    """Revoke every share link for one note or diagram in tenant + registry tables."""
    k = str(kind or "").strip().lower()
    if k not in SHAREABLE_KINDS:
        raise ValueError("kind must be note or diagram")
    iid = _positive_int(item_id, "item_id")
    schema = _require_schema(user_schema)
    count = 0
    with _public_conn() as conn:
        with conn.transaction():
            rows = conn.execute(
                psql.SQL(
                    "UPDATE {}.share_links SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE kind = %s AND item_id = %s AND revoked_at IS NULL RETURNING token_hash"
                ).format(psql.Identifier(schema)),
                (k, iid),
            ).fetchall()
            count = len(rows)
            for r in rows:
                conn.execute(
                    "UPDATE public.share_registry SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE token_hash = %s AND user_schema = %s",
                    (r["token_hash"], schema),
                )
            if count == 0:
                # Heal any registry-only leftovers for this item.
                conn.execute(
                    psql.SQL(
                        "UPDATE public.share_registry r SET revoked_at = COALESCE(r.revoked_at, now()) "
                        "WHERE r.user_schema = %s AND r.kind = %s AND r.link_id IN "
                        "(SELECT id FROM {}.share_links WHERE kind = %s AND item_id = %s)"
                    ).format(psql.Identifier(schema)),
                    (schema, k, k, iid),
                )
    return count


def revoke_for_item(kind: Any, item_id: Any, user_schema: Optional[str] = None) -> int:
    return revoke_links_for_item(kind, item_id, user_schema=user_schema)


def sync_share_registry(user_schema: Optional[str] = None) -> Dict[str, int]:
    """Rebuild public.share_registry rows for one tenant schema from tenant tables."""
    schema = _require_schema(user_schema)
    links: List[Dict[str, Any]] = []
    reports: List[Dict[str, Any]] = []
    with _public_conn() as conn:
        with conn.transaction():
            has_links = conn.execute("SELECT to_regclass(%s) AS t", (schema + ".share_links",)).fetchone()
            if has_links and has_links.get("t"):
                links = conn.execute(
                    psql.SQL(
                        "SELECT token_hash, kind, id, expires_at, revoked_at, created_at FROM {}.share_links"
                    ).format(psql.Identifier(schema))
                ).fetchall()
            has_reports = conn.execute("SELECT to_regclass(%s) AS t", (schema + ".report_shares",)).fetchone()
            if has_reports and has_reports.get("t"):
                reports = conn.execute(
                    psql.SQL(
                        "SELECT token_hash, id, expires_at, revoked_at, created_at FROM {}.report_shares"
                    ).format(psql.Identifier(schema))
                ).fetchall()
            present = set()
            for r in links:
                th = str(r["token_hash"])
                present.add(th)
                conn.execute(
                    "INSERT INTO public.share_registry "
                    "(token_hash, user_schema, kind, link_id, expires_at, revoked_at, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, now())) "
                    "ON CONFLICT (token_hash) DO UPDATE SET user_schema = EXCLUDED.user_schema, "
                    "kind = EXCLUDED.kind, link_id = EXCLUDED.link_id, expires_at = EXCLUDED.expires_at, "
                    "revoked_at = EXCLUDED.revoked_at",
                    (th, schema, str(r.get("kind") or ""), int(r["id"]), r.get("expires_at"),
                     r.get("revoked_at"), r.get("created_at")),
                )
            for r in reports:
                th = str(r["token_hash"])
                present.add(th)
                conn.execute(
                    "INSERT INTO public.share_registry "
                    "(token_hash, user_schema, kind, link_id, expires_at, revoked_at, created_at) "
                    "VALUES (%s, %s, 'report', %s, %s, %s, COALESCE(%s, now())) "
                    "ON CONFLICT (token_hash) DO UPDATE SET user_schema = EXCLUDED.user_schema, "
                    "kind = EXCLUDED.kind, link_id = EXCLUDED.link_id, expires_at = EXCLUDED.expires_at, "
                    "revoked_at = EXCLUDED.revoked_at",
                    (th, schema, int(r["id"]), r.get("expires_at"), r.get("revoked_at"), r.get("created_at")),
                )
            existing = conn.execute(
                "SELECT token_hash FROM public.share_registry WHERE user_schema = %s", (schema,)
            ).fetchall()
            removed = 0
            for r in existing:
                if str(r["token_hash"]) not in present:
                    conn.execute("DELETE FROM public.share_registry WHERE token_hash = %s", (r["token_hash"],))
                    removed += 1
    return {"synced": len(present), "removed": removed}


# ---------------------------------------------------------------------------
# Public token resolution (registry only, no DDL)
# ---------------------------------------------------------------------------
def resolve_public_token(token: Any) -> Optional[Dict[str, Any]]:
    """Resolve an active public token using only public.share_registry."""
    if not validate_token_format(token):
        return None
    th = token_hash(token)
    try:
        with _public_conn() as conn:
            row = conn.execute(
                "SELECT token_hash, user_schema, kind, link_id, expires_at, revoked_at "
                "FROM public.share_registry WHERE token_hash = %s",
                (th,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    if row.get("revoked_at") is not None:
        return None
    exp = row.get("expires_at")
    if exp is not None and _as_utc(exp) <= datetime.now(timezone.utc):
        return None
    schema = row.get("user_schema")
    if not tenant.valid_schema(schema):
        return None
    kind = str(row.get("kind") or "").strip().lower()
    if kind not in ("report",) + SHAREABLE_KINDS:
        return None
    try:
        link_id = int(row.get("link_id"))
    except (TypeError, ValueError):
        return None
    return {"schema": schema, "kind": kind, "link_id": link_id, "token_hash": th}


# ---------------------------------------------------------------------------
# Report shares
# ---------------------------------------------------------------------------
def create_report_share(days: Any = 30, expires_days: Any = 30, goal_space_id: Any = None,
                        include_reflection: Any = False, redact_name: Any = True,
                        user_schema: Optional[str] = None) -> Dict[str, Any]:
    day_count = _positive_int(30 if days is None else days, "days")
    if day_count not in REPORT_DAYS:
        raise ValueError("days must be 7, 30 or 90")
    exp = _expiry_value(expires_days, None, MAX_REPORT_EXPIRY_DAYS)
    schema = _require_schema(user_schema)
    gid = None
    if goal_space_id not in (None, "", 0):
        gid = _positive_int(goal_space_id, "goal_space_id")
    inc_ref = _to_bool(include_reflection, False)
    redact = _to_bool(redact_name, True)
    token = generate_token()
    th = token_hash(token)
    snap_json = None
    snap_sha = ""
    jws_env = ""
    signing_kid = ""
    with _public_conn() as conn:
        with conn.transaction():
            if gid is not None:
                g_row = conn.execute(
                    psql.SQL("SELECT id FROM {} WHERE id = %s").format(_qtable(schema, "goal_spaces")),
                    (gid,),
                ).fetchone()
                if not g_row:
                    raise LookupError("goal space not found")
            try:
                import json as _json
                import proof_crypto as _pc
                tconn = open_tenant_readonly(schema)
                if tconn is not None:
                    try:
                        report_snap = build_report_projection(
                            tconn, days=day_count, goal_space_id=gid,
                            include_reflection=inc_ref, redact_name=redact,
                        )
                    finally:
                        _close_quietly(tconn)
                    safe_snap = _json.loads(_json.dumps(report_snap, default=str))
                    snap_sha = _pc.sha256_hex(safe_snap)
                    jws_env, signing_kid = _pc.sign_jws({
                        "schema": "zivo.report_share",
                        "days": day_count,
                        "snapshot_sha256": snap_sha,
                        "expires_at": exp.isoformat(),
                    })
                    snap_json = _json.dumps(safe_snap, ensure_ascii=True)
            except Exception:
                snap_json, snap_sha, jws_env, signing_kid = None, "", "", ""
            if snap_json is not None:
                row = conn.execute(
                    psql.SQL(
                        "INSERT INTO {}.report_shares "
                        "(token_hash, days, goal_space_id, include_reflection, redact_name, expires_at, "
                        "snapshot_json, snapshot_sha256, jws_envelope, signing_kid, disclosure_level) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, 'summary') "
                        "RETURNING id, token_hash, days, goal_space_id, include_reflection, redact_name, "
                        "expires_at, revoked_at, view_count, last_viewed_at, created_at"
                    ).format(psql.Identifier(schema)),
                    (th, day_count, gid, inc_ref, redact, exp, snap_json, snap_sha, jws_env, signing_kid),
                ).fetchone()
            else:
                row = conn.execute(
                    psql.SQL(
                        "INSERT INTO {}.report_shares "
                        "(token_hash, days, goal_space_id, include_reflection, redact_name, expires_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s) "
                        "RETURNING id, token_hash, days, goal_space_id, include_reflection, redact_name, "
                        "expires_at, revoked_at, view_count, last_viewed_at, created_at"
                    ).format(psql.Identifier(schema)),
                    (th, day_count, gid, inc_ref, redact, exp),
                ).fetchone()
            conn.execute(
                "INSERT INTO public.share_registry (token_hash, user_schema, kind, link_id, expires_at) "
                "VALUES (%s, %s, 'report', %s, %s)",
                (th, schema, int(row["id"]), exp),
            )
    out = _report_share_public(row, token=token)
    out["token_hash"] = th
    if snap_sha:
        out["snapshot_sha256"] = snap_sha
        out["signing_kid"] = signing_kid
        out["jws_envelope"] = jws_env
    return out


def list_report_shares(user_schema: Optional[str] = None, include_inactive: bool = False) -> List[Dict[str, Any]]:
    schema = _require_schema(user_schema)
    where = "" if include_inactive else " WHERE revoked_at IS NULL AND expires_at > now()"
    sql_text = (
        "SELECT id, days, goal_space_id, include_reflection, redact_name, expires_at, revoked_at, "
        "view_count, last_viewed_at, created_at, "
        "(revoked_at IS NULL AND expires_at > now()) AS active "
        "FROM {}.report_shares" + where + " ORDER BY created_at DESC, id DESC LIMIT 200"
    )
    with _public_conn() as conn:
        rows = conn.execute(psql.SQL(sql_text).format(psql.Identifier(schema))).fetchall()
    return [_report_share_public(r) for r in rows]


def revoke_report_share(share_id: Any, user_schema: Optional[str] = None) -> bool:
    sid = _positive_int(share_id, "share id")
    schema = _require_schema(user_schema)
    with _public_conn() as conn:
        with conn.transaction():
            row = conn.execute(
                psql.SQL(
                    "UPDATE {}.report_shares SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE id = %s RETURNING id, token_hash"
                ).format(psql.Identifier(schema)),
                (sid,),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE public.share_registry SET revoked_at = COALESCE(revoked_at, now()) "
                "WHERE token_hash = %s AND user_schema = %s AND kind = 'report' AND link_id = %s",
                (row["token_hash"], schema, sid),
            )
    return True


# ---------------------------------------------------------------------------
# Public report projection (direct reads on the verified tenant connection)
# ---------------------------------------------------------------------------
def _window_metrics_ro(conn, start: datetime, end: datetime, local_now: datetime,
                       goal_space_id: Optional[int] = None) -> Dict[str, Any]:
    if goal_space_id is None:
        rows = conn.execute(
            "SELECT m.id, m.session_id, m.role, m.quiz, m.quiz_answer, m.quiz_answered_at, m.blocks, "
            "m.dictation, m.code_reviews, m.created_at FROM messages m "
            "WHERE m.created_at >= %s AND m.created_at < %s ORDER BY m.created_at ASC",
            (start, end),
        ).fetchall()
        attempts = conn.execute(
            "SELECT ra.item_id, ra.item_kind, ra.is_correct, ra.grade, ra.reviewed_at, ra.session_id "
            "FROM review_attempts ra WHERE ra.reviewed_at >= %s AND ra.reviewed_at < %s "
            "ORDER BY ra.reviewed_at ASC",
            (start, end),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT m.id, m.session_id, m.role, m.quiz, m.quiz_answer, m.quiz_answered_at, m.blocks, "
            "m.dictation, m.code_reviews, m.created_at FROM messages m "
            "JOIN chat_sessions s ON s.id = m.session_id "
            "WHERE m.created_at >= %s AND m.created_at < %s AND s.goal_space_id = %s "
            "ORDER BY m.created_at ASC",
            (start, end, goal_space_id),
        ).fetchall()
        attempts = conn.execute(
            "SELECT ra.item_id, ra.item_kind, ra.is_correct, ra.grade, ra.reviewed_at, ra.session_id "
            "FROM review_attempts ra JOIN chat_sessions s ON s.id = ra.session_id "
            "WHERE ra.reviewed_at >= %s AND ra.reviewed_at < %s AND s.goal_space_id = %s "
            "ORDER BY ra.reviewed_at ASC",
            (start, end, goal_space_id),
        ).fetchall()
    sessions_set = set()
    active_days = set()
    learner_msgs = assistant_msgs = 0
    blocks_total = quiz_served = quiz_answered = quiz_correct = 0
    cr = {"solved": 0, "wrong": 0, "revealed": 0, "total": 0}
    spoken_turns = 0
    spoken_sec = 0.0
    spoken_words = 0
    wpms: List[int] = []
    tz = local_now.tzinfo
    for r in rows:
        if r.get("session_id"):
            sessions_set.add(r["session_id"])
        ca = r.get("created_at")
        if isinstance(ca, datetime):
            try:
                active_days.add(ca.astimezone(tz).date().isoformat())
            except Exception:
                pass
        if r.get("role") == "user":
            learner_msgs += 1
        elif r.get("role") == "assistant":
            assistant_msgs += 1
            blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
            blocks_total += len([b for b in blocks if isinstance(b, dict)])
            if isinstance(r.get("quiz"), dict) and r.get("quiz"):
                quiz_served += 1
            crs = r.get("code_reviews") if isinstance(r.get("code_reviews"), dict) else {}
            for st in crs.values():
                if not isinstance(st, dict):
                    continue
                status = str(st.get("status") or "")
                cr["total"] += 1
                if status in cr:
                    cr[status] += 1
        d = r.get("dictation") if isinstance(r.get("dictation"), dict) else None
        if d:
            try:
                spoken_turns += 1
                spoken_words += int(d.get("words") or 0)
                spoken_sec += float(d.get("audio_sec") or 0.0)
                if d.get("wpm") is not None:
                    wpms.append(int(round(float(d.get("wpm")))))
            except (TypeError, ValueError):
                pass
    for r in rows:
        if r.get("role") == "assistant" and r.get("quiz_answered_at") is not None and isinstance(r.get("quiz"), dict):
            qa = r.get("quiz_answer")
            if qa is None:
                continue
            quiz_answered += 1
            try:
                if int(qa) == int(r["quiz"].get("answer")):
                    quiz_correct += 1
            except (TypeError, ValueError):
                pass
    quiz_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "quiz"]
    flash_attempts = [a for a in attempts if str(a.get("item_kind") or "") == "flashcard"]
    rq_ans = len(quiz_attempts)
    rq_corr = sum(1 for a in quiz_attempts if a.get("is_correct"))
    f_recalls = sum(1 for a in flash_attempts if str(a.get("grade") or "") in ("good", "easy"))
    items_reviewed = len({int(a["item_id"]) for a in attempts if a.get("item_id") is not None})
    daily_map: Dict[str, Dict[str, Any]] = {}
    d0 = start.astimezone(tz).date()
    d1 = (end - timedelta(microseconds=1)).astimezone(tz).date()
    cur = d0
    while cur <= d1 and len(daily_map) < 400:
        daily_map[cur.isoformat()] = {
            "date": cur.isoformat(), "user_messages": 0, "assistant_messages": 0,
            "quiz_answered": 0, "quiz_correct": 0, "review_attempts": 0, "spoken_sec": 0.0,
        }
        cur += timedelta(days=1)
    for r in rows:
        ca = r.get("created_at")
        if not isinstance(ca, datetime):
            continue
        key = ca.astimezone(tz).date().isoformat()
        if key not in daily_map:
            continue
        if r.get("role") == "user":
            daily_map[key]["user_messages"] += 1
        elif r.get("role") == "assistant":
            daily_map[key]["assistant_messages"] += 1
            if r.get("quiz_answered_at") is not None and r.get("quiz_answer") is not None and isinstance(r.get("quiz"), dict):
                daily_map[key]["quiz_answered"] += 1
                try:
                    if int(r["quiz_answer"]) == int(r["quiz"].get("answer")):
                        daily_map[key]["quiz_correct"] += 1
                except (TypeError, ValueError):
                    pass
        d = r.get("dictation") if isinstance(r.get("dictation"), dict) else None
        if d:
            try:
                daily_map[key]["spoken_sec"] = round(daily_map[key]["spoken_sec"] + float(d.get("audio_sec") or 0.0), 2)
            except (TypeError, ValueError):
                pass
    for a in attempts:
        ra = a.get("reviewed_at")
        if not isinstance(ra, datetime):
            continue
        key = ra.astimezone(tz).date().isoformat()
        if key in daily_map:
            daily_map[key]["review_attempts"] += 1
    return {
        "from": d0.isoformat(), "to": d1.isoformat(), "active_days": len(active_days),
        "sessions": len(sessions_set), "messages": len(rows), "learner_messages": learner_msgs,
        "assistant_messages": assistant_msgs, "study_blocks": blocks_total,
        "quizzes_served": quiz_served, "quizzes_answered": quiz_answered, "quiz_correct": quiz_correct,
        "quiz_accuracy": round(quiz_correct * 100.0 / quiz_answered, 1) if quiz_answered else None,
        "review_attempts": len(attempts), "review_quiz_attempts": rq_ans, "review_quiz_correct": rq_corr,
        "review_accuracy": round(rq_corr * 100.0 / rq_ans, 1) if rq_ans else None,
        "flashcard_attempts": len(flash_attempts), "flashcard_recalls": f_recalls,
        "code_reviews_solved": cr["solved"], "code_reviews_wrong": cr["wrong"],
        "code_reviews_revealed": cr["revealed"], "code_reviews_total": cr["total"],
        "spoken_turns": spoken_turns, "spoken_sec": round(spoken_sec, 1), "spoken_words": spoken_words,
        "avg_wpm": round(sum(wpms) / len(wpms)) if wpms else None,
        "items_reviewed": items_reviewed,
        "enough_data": bool(quiz_answered or len(attempts) or spoken_turns),
        "daily": list(daily_map.values()),
    }


def _mastery_ro(conn, when: datetime, goal_space_id: Optional[int] = None) -> Dict[str, Any]:
    if goal_space_id is None:
        item_rows = conn.execute(
            "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_reviewed_at "
            "FROM review_items"
        ).fetchall()
        attempt_rows = conn.execute(
            "SELECT a.item_kind, a.is_correct, a.grade, ri.topic FROM review_attempts a "
            "JOIN review_items ri ON ri.id = a.item_id"
        ).fetchall()
    else:
        item_rows = conn.execute(
            "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_reviewed_at "
            "FROM review_items WHERE source_session_id IN "
            "(SELECT id FROM chat_sessions WHERE goal_space_id = %s)",
            (goal_space_id,),
        ).fetchall()
        attempt_rows = conn.execute(
            "SELECT a.item_kind, a.is_correct, a.grade, ri.topic FROM review_attempts a "
            "JOIN review_items ri ON ri.id = a.item_id "
            "JOIN chat_sessions s ON s.id = a.session_id WHERE s.goal_space_id = %s",
            (goal_space_id,),
        ).fetchall()
    summary = {"total_items": 0, "new": 0, "learning": 0, "familiar": 0, "mastered": 0,
               "due_now": 0, "next_due_at": None}
    topics: Dict[str, Dict[str, Any]] = {}
    next_due = None

    def topic_row(name: str) -> Dict[str, Any]:
        return topics.setdefault(name, {
            "topic": name, "total": 0, "due": 0, "new": 0, "mastered": 0, "learning": 0, "familiar": 0,
            "quiz_attempts": 0, "quiz_correct": 0, "flashcard_attempts": 0, "flashcard_recalls": 0,
        })

    for row in item_rows:
        name = str(row.get("topic") or "General").strip() or "General"
        t = topic_row(name)
        t["total"] += 1
        summary["total_items"] += 1
        status = review_scheduler.item_status({
            "reps": row.get("reps"), "interval_days": row.get("interval_days"),
            "last_reviewed_at": row.get("last_reviewed_at"),
        })
        if status in ("new", "learning", "familiar", "mastered"):
            t[status] += 1
            summary[status] += 1
        due_at = row.get("due_at")
        if due_at is None or _as_utc(due_at) <= when:
            t["due"] += 1
            summary["due_now"] += 1
        elif next_due is None or _as_utc(due_at) < next_due:
            next_due = _as_utc(due_at)
    for a in attempt_rows:
        name = str(a.get("topic") or "General").strip() or "General"
        t = topic_row(name)
        if str(a.get("item_kind") or "") == "quiz":
            t["quiz_attempts"] += 1
            if a.get("is_correct"):
                t["quiz_correct"] += 1
        else:
            t["flashcard_attempts"] += 1
            if str(a.get("grade") or "") in ("good", "easy"):
                t["flashcard_recalls"] += 1
    topic_list = []
    for t in topics.values():
        t["quiz_accuracy"] = (
            round(t["quiz_correct"] * 100.0 / t["quiz_attempts"], 1) if t["quiz_attempts"] else None
        )
        topic_list.append(t)
    topic_list.sort(key=lambda x: (-x["due"], -x["total"], x["topic"].lower()))
    summary["next_due_at"] = _iso(next_due) if next_due is not None else None
    return {"summary": summary, "topics": topic_list[:30]}


def build_report_projection(conn, *, days: int = 30, goal_space_id: Optional[int] = None,
                            include_reflection: bool = False, redact_name: bool = True,
                            now: Optional[datetime] = None) -> Dict[str, Any]:
    """Build the shareable report dict from direct read-only SQL queries."""
    day_count = _positive_int(days, "days")
    if day_count not in REPORT_DAYS:
        raise ValueError("days must be 7, 30 or 90")
    when_utc = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    local_now = when_utc.astimezone()
    tz = local_now.tzinfo
    today = local_now.date()
    windows: Dict[str, Any] = {}
    for w in (7, 30, 90):
        start = datetime.combine(today - timedelta(days=w - 1), dt_time.min, tzinfo=tz).astimezone(timezone.utc)
        end = (datetime.combine(today, dt_time.min, tzinfo=tz) + timedelta(days=1)).astimezone(timezone.utc)
        windows[str(w)] = _window_metrics_ro(conn, start, end, local_now, goal_space_id=goal_space_id)
    primary = windows[str(day_count)]
    mastery = _mastery_ro(conn, when_utc, goal_space_id=goal_space_id)
    if redact_name:
        learner_name = "Learner"
    else:
        try:
            row = conn.execute("SELECT name FROM learner_profile WHERE id = 1").fetchone()
            learner_name = _clean_line((row or {}).get("name") or "", 100) or "Learner"
        except Exception:
            learner_name = "Learner"
    notes: List[str] = []
    if primary["quiz_accuracy"] is None:
        notes.append("Not enough quiz data yet in this range.")
    if primary["review_accuracy"] is None:
        notes.append("No review-room quiz attempts yet in this range.")
    if not primary["messages"]:
        notes.append("No messages in this range.")
    report: Dict[str, Any] = {
        "generated_at": _iso(when_utc),
        "timezone": getattr(tz, "key", None) or str(tz),
        "learner": {"name": learner_name},
        "redacted": bool(redact_name),
        "range": {"from": primary["from"], "to": primary["to"], "days": day_count},
        "windows": windows,
        "mastery_now": mastery["summary"],
        "topics": mastery["topics"],
        "daily": primary["daily"][-90:],
        "definitions": {
            "quiz_accuracy": "correct quiz answers divided by quizzes answered",
            "review_accuracy": "correct review-room quiz answers divided by review-room quiz attempts",
            "mastered": "items with an interval of 21 days or more",
        },
        "notes": notes,
    }
    if goal_space_id is not None:
        report["goal_space_id"] = int(goal_space_id)
    if include_reflection:
        reflection = None
        try:
            row = None
            if goal_space_id is not None:
                row = conn.execute(
                    "SELECT reflection, week_start FROM weekly_reviews "
                    "WHERE goal_space_id = %s AND btrim(reflection) <> '' "
                    "ORDER BY week_start DESC, id DESC LIMIT 1",
                    (goal_space_id,),
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "SELECT reflection, week_start FROM weekly_reviews "
                        "WHERE goal_space_id IS NULL AND btrim(reflection) <> '' "
                        "ORDER BY week_start DESC, id DESC LIMIT 1"
                    ).fetchone()
            else:
                row = conn.execute(
                    "SELECT reflection, week_start FROM weekly_reviews "
                    "WHERE btrim(reflection) <> '' ORDER BY week_start DESC, id DESC LIMIT 1"
                ).fetchone()
            if row:
                reflection = {
                    "text": _clean_text(row.get("reflection") or "", 1200),
                    "week_start": _iso(row.get("week_start")),
                }
        except Exception:
            reflection = None
        report["reflection"] = reflection
    return report


# ---------------------------------------------------------------------------
# Public HTML rendering (flat, escaped, no scripts)
# ---------------------------------------------------------------------------
_SHARE_CSS = """
@font-face{font-family:"Inter";font-style:normal;font-weight:100 900;font-display:swap;src:url("/fonts/inter-latin-var.woff2") format("woff2")}
@font-face{font-family:"Instrument Serif";font-style:italic;font-weight:400;font-display:swap;src:url("/fonts/instrument-serif-italic.woff2") format("woff2")}
:root{color-scheme:light dark;--sh-bg:#f6f5f0;--sh-card:#ffffff;--sh-soft:#f2f1ec;--sh-ink:#172317;--sh-muted:#5d625a;--sh-faint:#676c62;--sh-line:rgba(23,35,23,.10);--sh-line-soft:rgba(23,35,23,.06);--sh-clay:#c75f38;--sh-clay-ink:#8d3f1f;--sh-clay-soft:#fbe3d9;--sh-font:"Inter",ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;--sh-serif:"Instrument Serif",Georgia,serif}
@media(prefers-color-scheme:dark){:root{--sh-bg:#111310;--sh-card:#1a1d18;--sh-soft:#22261f;--sh-ink:#f2f1ea;--sh-muted:#a6a79d;--sh-faint:#9a9c91;--sh-line:rgba(255,255,255,.10);--sh-line-soft:rgba(255,255,255,.06);--sh-clay:#e07a4f;--sh-clay-ink:#f5b99b;--sh-clay-soft:rgba(224,122,79,.16)}}
*{box-sizing:border-box}
body{margin:0;background:var(--sh-bg);color:var(--sh-ink);font-family:var(--sh-font);line-height:1.58;-webkit-font-smoothing:antialiased}
a{color:var(--sh-clay-ink);text-underline-offset:3px}
.zsh-page{max-width:900px;margin:0 auto;padding:42px 24px 72px}
.zsh-head{border-bottom:1px solid var(--sh-line);padding-bottom:22px;margin-bottom:24px}
.zsh-kicker{font-size:11.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--sh-clay-ink);font-weight:650}
h1{font-size:clamp(28px,4.2vw,42px);line-height:1.06;letter-spacing:-.04em;font-weight:500;margin:10px 0 12px;color:var(--sh-ink);text-wrap:balance}
h1 em{font-family:var(--sh-serif);font-style:italic;font-weight:400;font-size:1.08em;letter-spacing:-.01em;color:var(--sh-clay)}
h2{font-size:18px;letter-spacing:-.022em;font-weight:600;margin:26px 0 10px;color:var(--sh-ink)}
p{margin:8px 0}
.zsh-muted{color:var(--sh-muted);font-size:14.5px;line-height:1.55}
.zsh-chips{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0 0}
.zsh-chip{border:1px solid var(--sh-line);background:var(--sh-card);border-radius:999px;padding:4px 12px;font-size:12px;font-weight:500;color:var(--sh-muted)}
.zsh-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:16px 0 18px}
.zsh-card{border:1px solid var(--sh-line);border-radius:20px;background:var(--sh-card);padding:18px 20px}
.zsh-card b{display:block;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--sh-faint);font-weight:600;margin-bottom:6px}
.zsh-big{font-size:28px;font-weight:550;letter-spacing:-.04em;line-height:1.05;color:var(--sh-ink);font-variant-numeric:tabular-nums}
.zsh-table-wrap{overflow-x:auto;border:1px solid var(--sh-line);border-radius:20px;background:var(--sh-card)}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{padding:11px 16px;border-bottom:1px solid var(--sh-line-soft);text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}
th{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.06em;color:var(--sh-muted);background:var(--sh-soft)}
td.zsh-num,th.zsh-num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
tr.zsh-selected td{background:var(--sh-clay-soft)}
.zsh-note{border:1px solid var(--sh-line);border-radius:20px;background:var(--sh-card);padding:16px 20px;margin:12px 0;font-size:13.5px}
.zsh-foot{margin-top:36px;border-top:1px solid var(--sh-line);padding-top:16px;color:var(--sh-faint);font-size:12.5px}
.zsh-sheet{border:1px solid var(--sh-line);border-radius:26px;background:var(--sh-card);color:var(--sh-ink);padding:32px 34px 38px;box-shadow:0 1px 2px rgba(23,35,23,.04),0 24px 56px -28px rgba(23,35,23,.16)}
.zsh-paper-ruled,.zsh-paper-grid,.zsh-paper-dotted,.zsh-paper-cornell,.zsh-paper-legal,.zsh-paper-two-column,.zsh-paper-kraft{--sh-ink:#172317;--sh-muted:#545952;--sh-faint:#676c62;--sh-line:rgba(23,35,23,.12);--sh-line-soft:rgba(23,35,23,.08);color:#172317;border-color:rgba(23,35,23,.14)}
@media(prefers-color-scheme:dark){.zsh-paper-ruled,.zsh-paper-grid,.zsh-paper-dotted,.zsh-paper-cornell,.zsh-paper-legal,.zsh-paper-two-column,.zsh-paper-kraft{box-shadow:0 2px 6px rgba(0,0,0,.28),0 26px 60px -24px rgba(0,0,0,.62)}}
.zsh-paper-ruled{background:#fffdf7}
.zsh-paper-grid{background:#fbfbf8}
.zsh-paper-dotted{background:#fcfcfa}
.zsh-paper-cornell{background:#fdfcf8}
.zsh-paper-legal{background:#fffbe8}
.zsh-paper-blank{background:var(--sh-card)}
.zsh-paper-two-column{background:#fcfcfa}
.zsh-paper-kraft{background:#f6efe2}
.zsh-sheet-head{border-bottom:1px solid var(--sh-line);padding-bottom:16px;margin-bottom:20px}
.zsh-sheet-title{font-size:clamp(24px,3.2vw,30px);font-weight:550;letter-spacing:-.035em;line-height:1.15;margin:0 0 6px;color:var(--sh-ink)}
.zsh-sheet-sub{font-size:15px;line-height:1.55;color:var(--sh-muted);margin:0}
.zsh-section{margin:22px 0 0;padding-top:16px;border-top:1px solid var(--sh-line-soft)}
.zsh-section:first-of-type{border-top:0;padding-top:0}
.zsh-section h2{font-size:17px;font-weight:600;letter-spacing:-.02em;margin:0 0 8px;color:var(--sh-ink)}
.zsh-points{margin:0;padding-left:20px;color:var(--sh-ink)}
.zsh-points li{margin:6px 0;font-size:15px;line-height:1.6}
.zsh-diagram-bar{border-bottom:1px solid var(--sh-line);padding:14px 22px;background:var(--sh-card)}
.zsh-diagram-title{font-size:18px;font-weight:600;letter-spacing:-.02em;margin:0;color:var(--sh-ink)}
.zsh-diagram-frame{width:100%;height:calc(100vh - 88px);min-height:360px;background:var(--sh-card)}
.zsh-diagram-frame iframe{display:block;width:100%;height:100%;border:0}
.zsh-error{border:1px solid var(--sh-line);border-radius:20px;background:var(--sh-card);padding:20px}
@media(max-width:640px){.zsh-page{padding:22px 14px 48px}.zsh-cards{grid-template-columns:1fr}.zsh-sheet{padding:22px 18px 26px;border-radius:22px}}
@media print{body{background:#ffffff;color:#172317}.zsh-page{max-width:none;padding:0}.zsh-sheet{box-shadow:none;border-color:#d8d6ce}}
"""


def share_css() -> str:
    """CSS served at the pre-auth /share.css route (linked by every public share page)."""
    return _SHARE_CSS


def share_js() -> str:
    """Static placeholder at the pre-auth /share.js route; share pages need no scripts."""
    return "/* Zivo public share pages are server-rendered and need no client scripts. */\n"


def _og_asset_path(token: Any, base_url: Optional[str] = None) -> str:
    import os
    path = "/share/og/" + str(token or "") + ".svg"
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        for key in ("ZIVO_APP_URL", "ZIVO_PUBLIC_URL"):
            raw = str(os.environ.get(key) or "").strip().rstrip("/")
            if raw:
                base = raw
                break
    if base and re.match(r"^https?://[A-Za-z0-9.\-]+(?::\d{1,5})?$", base):
        return base + path
    return path


def _wrap_card_lines(text: Any, max_chars: int, max_lines: int) -> List[str]:
    clean = _clean_line(text, 400)
    words = clean.split()
    lines: List[str] = []
    cur = ""
    for word in words:
        cand = (cur + " " + word).strip()
        if len(cand) <= max_chars:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = word[:max_chars]
            while len(cur) > max_chars:
                lines.append(cur[:max_chars])
                cur = cur[max_chars:]
        if len(lines) >= max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if not lines:
        lines = [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
    if len(lines) == max_lines and len(clean) > sum(len(x) for x in lines) + max_lines - 1:
        last = lines[-1]
        lines[-1] = (last[:max_chars - 3].rstrip() + "...") if len(last) > max_chars - 3 else (last + "...")
    return lines


def render_og_card_svg(card: Dict[str, Any]) -> str:
    """Render one flat 1200x630 Open Graph share card as standalone SVG (no scripts or external assets)."""
    data = card if isinstance(card, dict) else {}
    kind = str(data.get("kind") or "share")
    kicker_map = {
        "report": "Shared progress report",
        "note": "Shared study notes",
        "diagram": "Shared diagram",
    }
    kicker = _clean_line(data.get("kicker") or kicker_map.get(kind) or "Shared from Zivo", 60)
    title = _clean_line(data.get("title") or "Shared from Zivo", 140) or "Shared from Zivo"
    subtitle = _clean_line(data.get("subtitle") or "A study artifact shared from Zivo.", 200)
    stats = [str(x) for x in (data.get("stats") or []) if str(x).strip()][:3]
    esc = lambda v: html.escape(str(v), quote=True)
    title_lines = _wrap_card_lines(title, 26, 3)
    sub_lines = _wrap_card_lines(subtitle, 64, 2)
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630" '
        'role="img" aria-label="%s">' % esc(title),
        "<title>%s</title>" % esc(title),
        "<desc>%s</desc>" % esc(subtitle or title),
        "<rect width=\"1200\" height=\"630\" fill=\"#f6f5f0\"/>",
        "<rect x=\"36\" y=\"36\" width=\"1128\" height=\"558\" rx=\"28\" fill=\"#ffffff\" "
        "stroke=\"rgba(23,35,23,0.12)\" stroke-width=\"2\"/>",
        "<rect x=\"84\" y=\"68\" width=\"84\" height=\"6\" rx=\"3\" fill=\"#c75f38\"/>",
        "<text x=\"84\" y=\"132\" font-family=\"Inter, -apple-system, BlinkMacSystemFont, Arial, sans-serif\" "
        "font-size=\"44\" font-weight=\"600\" letter-spacing=\"-1.5\" fill=\"#172317\">zivo"
        "<tspan fill=\"#c75f38\">.</tspan></text>",
        "<text x=\"1116\" y=\"130\" text-anchor=\"end\" font-family=\"Inter, Arial, Helvetica, sans-serif\" "
        "font-size=\"22\" font-weight=\"700\" letter-spacing=\"2\" fill=\"#c75f38\">%s</text>" % esc(kicker.upper()),
    ]
    y = 228
    for line in title_lines:
        parts.append(
            "<text x=\"84\" y=\"%d\" font-family=\"Inter, -apple-system, BlinkMacSystemFont, Arial, sans-serif\" "
            "font-size=\"54\" font-weight=\"600\" letter-spacing=\"-1.6\" fill=\"#172317\">%s</text>" % (y, esc(line))
        )
        y += 66
    y += 4
    for line in sub_lines:
        parts.append(
            "<text x=\"84\" y=\"%d\" font-family=\"Inter, Arial, Helvetica, sans-serif\" font-size=\"27\" "
            "fill=\"#5d625a\">%s</text>" % (y, esc(line))
        )
        y += 36
    stat_y = 442
    x = 84
    for stat in stats:
        label = _clean_line(stat, 40)
        width = min(340, max(140, 26 + len(label) * 13))
        if x + width > 1116:
            break
        parts.append(
            "<rect x=\"%d\" y=\"%d\" width=\"%d\" height=\"52\" rx=\"26\" fill=\"#efeddc\" "
            "stroke=\"rgba(23,35,23,0.10)\" stroke-width=\"1\"/>" % (x, stat_y, width)
        )
        parts.append(
            "<text x=\"%d\" y=\"%d\" font-family=\"Inter, Arial, Helvetica, sans-serif\" font-size=\"20\" "
            "font-weight=\"600\" fill=\"#172317\">%s</text>" % (x + 20, stat_y + 33, esc(label))
        )
        x += width + 16
    parts.append(
        "<text x=\"84\" y=\"548\" font-family=\"Inter, Arial, Helvetica, sans-serif\" font-size=\"18\" "
        "fill=\"#7b8077\">Shared from Zivo. The owner can revoke this link at any time.</text>"
    )
    parts.append("</svg>")
    return "".join(parts)


def _html_head(title: str, description: str, *, og_image: Optional[str] = None) -> str:
    safe_title = html.escape(_clean_line(title, 160), quote=True)
    safe_desc = html.escape(_clean_line(description, 240), quote=True)
    extra = ""
    if og_image:
        safe_img = html.escape(str(og_image), quote=True)
        extra = (
            "<meta property=\"og:image\" content=\"%s\">"
            "<meta property=\"og:image:width\" content=\"1200\">"
            "<meta property=\"og:image:height\" content=\"630\">"
            "<meta property=\"og:image:alt\" content=\"%s\">"
            "<meta name=\"twitter:card\" content=\"summary_large_image\">"
            "<meta name=\"twitter:image\" content=\"%s\">"
        ) % (safe_img, safe_title, safe_img)
    else:
        extra = "<meta name=\"twitter:card\" content=\"summary\">"
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex, nofollow, noarchive\">"
        "<title>%s</title>"
        "<meta property=\"og:title\" content=\"%s\">"
        "<meta property=\"og:description\" content=\"%s\">"
        "<meta property=\"og:type\" content=\"website\">"
        "<meta property=\"og:site_name\" content=\"Zivo\">"
        "%s<link rel=\"stylesheet\" href=\"/share.css\"></head>"
    ) % (safe_title, safe_title, safe_desc, extra)


def _fmt_num(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return ("%.2f" % value).rstrip("0").rstrip(".")
    return str(value)


def _acc_text(accuracy: Any, correct: Any, answered: Any) -> str:
    if accuracy is None:
        return "Not enough data"
    return "%s%% (%s of %s)" % (_fmt_num(accuracy), _fmt_num(correct), _fmt_num(answered))


def render_report_share_html(report: Dict[str, Any], *, days: Optional[int] = None,
                             og_image: Optional[str] = None) -> str:
    """Render one public progress report as flat escaped HTML with no scripts."""
    report = report if isinstance(report, dict) else {}
    rng = report.get("range") if isinstance(report.get("range"), dict) else {}
    selected_days = int(days or rng.get("days") or 30)
    learner = report.get("learner") if isinstance(report.get("learner"), dict) else {}
    learner_name = _esc_line(learner.get("name") or "Learner", 100)
    redacted = bool(report.get("redacted"))
    generated = _clean_line(str(report.get("generated_at") or "")[:19].replace("T", " "), 30)
    title = "Zivo progress report"
    parts: List[str] = [
        _html_head(title, "A shared learning progress summary with 7, 30 and 90 day windows.",
                   og_image=og_image),
        "<body><main class=\"zsh-page\">",
        "<header class=\"zsh-head\"><div class=\"zsh-kicker\">Shared progress report</div>",
        "<h1>%s</h1>" % _esc_line(title, 120),
        "<p class=\"zsh-muted\">%s - %s to %s (%s days) - generated %s</p>" % (
            ("Prepared for a Zivo learner (name hidden)" if redacted else "Prepared for " + learner_name),
            _esc_line(rng.get("from") or "", 20), _esc_line(rng.get("to") or "", 20),
            _esc_line(str(selected_days), 6), _esc_line(generated, 30),
        ),
        "</header>",
    ]
    windows = report.get("windows") if isinstance(report.get("windows"), dict) else {}
    parts.append("<h2>At a glance</h2><div class=\"zsh-table-wrap\"><table><thead><tr>"
                 "<th>Window</th><th class=\"zsh-num\">Active days</th><th class=\"zsh-num\">Messages</th>"
                 "<th class=\"zsh-num\">Quick checks answered</th><th>Quiz accuracy</th>"
                 "<th>Review accuracy</th><th class=\"zsh-num\">Items reviewed</th>"
                 "<th class=\"zsh-num\">Spoken time</th></tr></thead><tbody>")
    for wname, label in (("7", "Last 7 days"), ("30", "Last 30 days"), ("90", "Last 90 days")):
        w = windows.get(wname) if isinstance(windows.get(wname), dict) else {}
        spoken = w.get("spoken_sec")
        spoken_txt = ("%s min" % _fmt_num(round(float(spoken) / 60.0, 1))) if spoken else "0 min"
        sel = " class=\"zsh-selected\"" if str(wname) == str(selected_days) else ""
        parts.append(
            "<tr%s><td><b>%s</b><div class=\"zsh-muted\">%s to %s</div></td>"
            "<td class=\"zsh-num\">%s</td><td class=\"zsh-num\">%s</td><td class=\"zsh-num\">%s</td>"
            "<td>%s</td><td>%s</td><td class=\"zsh-num\">%s</td><td class=\"zsh-num\">%s</td></tr>" % (
                sel, _esc_line(label, 30), _esc_line(w.get("from") or "", 20), _esc_line(w.get("to") or "", 20),
                _esc_line(_fmt_num(w.get("active_days", 0)), 12),
                _esc_line(_fmt_num(w.get("messages", 0)), 12),
                _esc_line(_fmt_num(w.get("quizzes_answered", 0)), 12),
                _esc(_acc_text(w.get("quiz_accuracy"), w.get("quiz_correct"), w.get("quizzes_answered")), 80),
                _esc(_acc_text(w.get("review_accuracy"), w.get("review_quiz_correct"), w.get("review_quiz_attempts")), 80),
                _esc_line(_fmt_num(w.get("items_reviewed", 0)), 12), _esc_line(spoken_txt, 30),
            )
        )
    parts.append("</tbody></table></div>")
    mn = report.get("mastery_now") if isinstance(report.get("mastery_now"), dict) else {}
    parts.append("<h2>Learning map now</h2><div class=\"zsh-cards\">")
    for label, key in (("Total review items", "total_items"), ("Due now", "due_now"), ("Mastered", "mastered")):
        parts.append("<div class=\"zsh-card\"><b>%s</b><div class=\"zsh-big\">%s</div></div>" % (
            _esc_line(label, 40), _esc_line(_fmt_num(mn.get(key, 0)), 20)))
    parts.append("</div>")
    reflection = report.get("reflection") if isinstance(report.get("reflection"), dict) else None
    if reflection and str(reflection.get("text") or "").strip():
        parts.append("<h2>Weekly reflection</h2><div class=\"zsh-note\">")
        wk = _clean_line(reflection.get("week_start") or "", 20)
        if wk:
            parts.append("<p class=\"zsh-muted\">Week of %s</p>" % _esc_line(wk[:10], 20))
        for line in _clean_text(reflection.get("text") or "", 1200).split("\n"):
            if line.strip():
                parts.append("<p>%s</p>" % _esc(line, 1200))
        parts.append("</div>")
    topics = [t for t in (report.get("topics") or []) if isinstance(t, dict) and int(t.get("total") or 0) > 0]
    parts.append("<h2>Topics</h2>")
    if topics:
        parts.append("<div class=\"zsh-table-wrap\"><table><thead><tr><th>Topic</th>"
                     "<th class=\"zsh-num\">Items</th><th class=\"zsh-num\">Due</th>"
                     "<th class=\"zsh-num\">Mastered</th><th>Quiz accuracy</th>"
                     "<th class=\"zsh-num\">Flashcard ratings</th></tr></thead><tbody>")
        for t in topics[:30]:
            parts.append(
                "<tr><td>%s</td><td class=\"zsh-num\">%s</td><td class=\"zsh-num\">%s</td>"
                "<td class=\"zsh-num\">%s</td><td>%s</td><td class=\"zsh-num\">%s</td></tr>" % (
                    _esc_line(t.get("topic") or "General", 100),
                    _esc_line(_fmt_num(t.get("total", 0)), 12),
                    _esc_line(_fmt_num(t.get("due", 0)), 12),
                    _esc_line(_fmt_num(t.get("mastered", 0)), 12),
                    _esc(_acc_text(t.get("quiz_accuracy"), t.get("quiz_correct"), t.get("quiz_attempts")), 80),
                    _esc_line(_fmt_num(t.get("flashcard_attempts", 0)), 12),
                )
            )
        parts.append("</tbody></table></div>")
    else:
        parts.append("<div class=\"zsh-note\">No topic practice data yet in this range.</div>")
    notes = [n for n in (report.get("notes") or []) if str(n).strip()]
    if notes:
        parts.append("<h2>Notes</h2><ul class=\"zsh-points\">")
        for n in notes[:8]:
            parts.append("<li>%s</li>" % _esc_line(n, 300))
        parts.append("</ul>")
    defs = report.get("definitions") if isinstance(report.get("definitions"), dict) else {}
    if defs:
        parts.append("<h2>How these numbers are counted</h2><ul class=\"zsh-points\">")
        for k, v in list(defs.items())[:8]:
            parts.append("<li><b>%s:</b> %s</li>" % (_esc_line(str(k).replace("_", " "), 60), _esc_line(v, 300)))
        parts.append("</ul>")
    parts.append("<footer class=\"zsh-foot\">Shared from Zivo. The owner can revoke this link at any time.</footer>")
    parts.append("</main></body></html>")
    return "".join(parts)


def render_note_share_html(note: Dict[str, Any], *, og_image: Optional[str] = None) -> str:
    """Render a shared note sheet as escaped read-only HTML (no scripts or editing)."""
    note = note if isinstance(note, dict) else {}
    raw_content = note.get("content") if isinstance(note.get("content"), dict) else {}

    def pick(value: Any, allowed: tuple, default: str) -> str:
        v = str(value or "").strip().lower().replace("_", "-")
        return v if v in allowed else default

    kind = pick(note.get("kind"), notes_studio.KINDS, "notes")
    try:
        content = notes_studio.normalize_content(raw_content, kind=kind)
    except Exception:
        content = {"title": _clean_line(note.get("title") or "Untitled notes", 120), "subtitle": _clean_line(note.get("subtitle") or "", 220)}
    title = _clean_line(content.get("title") or note.get("title") or "Untitled notes", 120) or "Untitled notes"
    subtitle = _clean_line(content.get("subtitle") or note.get("subtitle") or "", 220)

    style = pick(note.get("style"), notes_studio.STYLES, "student")
    mode = pick(note.get("mode"), notes_studio.MODES, "detailed")
    paper = pick(note.get("paper"), notes_studio.PAPERS, "ruled")
    mode_label = {"quick": "Quick mode", "detailed": "Detailed mode", "exam": "Exam mode"}.get(mode, mode)
    kind_label = {
        "notes": "Study notes", "revision": "Revision sheet",
        "flashcards": "Flashcards", "quiz": "Quiz",
    }.get(kind, "Study notes")
    parts: List[str] = [
        _html_head(title + " - Zivo notes", "A shared study note sheet from Zivo.", og_image=og_image),
        "<body><main class=\"zsh-page\">",
        "<article class=\"zsh-sheet zsh-style-%s zsh-mode-%s zsh-paper-%s zsh-kind-%s\">" % (style, mode, paper, kind),
        "<header class=\"zsh-sheet-head\">",
        "<div class=\"zsh-kicker\">Shared from Zivo</div>",
        "<h1 class=\"zsh-sheet-title\">%s</h1>" % _esc_line(title, 120),
    ]
    if subtitle:
        parts.append("<p class=\"zsh-sheet-sub\">%s</p>" % _esc_line(subtitle, 220))
    chips = [kind_label, mode_label, _clean_line(note.get("source_label") or "", 80)]
    if note.get("updated_at"):
        chips.append("Updated " + str(_iso(note.get("updated_at")) or "")[:10])
    parts.append("<div class=\"zsh-chips\">")
    for chip in chips:
        if str(chip).strip():
            parts.append("<span class=\"zsh-chip\">%s</span>" % _esc_line(chip, 80))
    parts.append("</div></header>")
    rendered_sections = 0
    if kind == "flashcards":
        cards = content.get("cards") if isinstance(content.get("cards"), list) else []
        for idx, card in enumerate(cards[:notes_studio.MAX_CARDS]):
            if not isinstance(card, dict):
                continue
            front = _clean_line(card.get("front") or "", 520)
            back = _clean_line(card.get("back") or "", 520)
            if not front and not back:
                continue
            rendered_sections += 1
            card_type = "Fill in the blank" if str(card.get("type") or "") == "cloze" else "Question"
            parts.append("<section class=\"zsh-section\">")
            parts.append("<h2>Card %d - %s</h2>" % (idx + 1, card_type))
            if front:
                parts.append("<p class=\"zsh-card-front\">%s</p>" % _esc_line(front, 520))
            if back:
                parts.append("<p class=\"zsh-card-back\"><b>Answer:</b> %s</p>" % _esc_line(back, 520))
            parts.append("</section>")
    elif kind == "quiz":
        questions = content.get("questions") if isinstance(content.get("questions"), list) else []
        for idx, question in enumerate(questions[:notes_studio.MAX_QUESTIONS]):
            if not isinstance(question, dict):
                continue
            stem = _clean_line(question.get("question") or "", 520)
            options = [str(o).strip() for o in (question.get("options") or [])[:4] if str(o).strip()]
            if not stem and not options:
                continue
            rendered_sections += 1
            parts.append("<section class=\"zsh-section\">")
            parts.append("<h2>Question %d</h2>" % (idx + 1))
            if stem:
                parts.append("<p>%s</p>" % _esc_line(stem, 520))
            if options:
                parts.append("<ul class=\"zsh-points\">")
                for oi, opt in enumerate(options):
                    parts.append("<li><b>%s.</b> %s</li>" % (notes_studio._OPTION_LETTERS[oi], _esc_line(opt, 240)))
                parts.append("</ul>")
            ans = notes_studio._option_index(question.get("answer"), 4)
            if ans is not None:
                parts.append("<p><b>Answer:</b> %s</p>" % notes_studio._OPTION_LETTERS[ans])
            explanation = _clean_line(question.get("explanation") or "", 900)
            if explanation:
                parts.append("<p class=\"zsh-card-back\"><b>Why:</b> %s</p>" % _esc_line(explanation, 900))
            parts.append("</section>")
    else:
        sections = content.get("sections") if isinstance(content.get("sections"), list) else []
        for sec in sections:
            if not isinstance(sec, dict):
                continue
            heading = _clean_line(sec.get("heading") or "", 110)
            points = [str(p).strip() for p in (sec.get("points") or []) if isinstance(p, (str, int, float)) and str(p).strip()]
            if not heading and not points:
                continue
            rendered_sections += 1
            parts.append("<section class=\"zsh-section\">")
            if heading:
                parts.append("<h2>%s</h2>" % _esc_line(heading, 110))
            if points:
                parts.append("<ul class=\"zsh-points\">")
                for p in points[:10]:
                    parts.append("<li>%s</li>" % _esc_line(p, 520))
                parts.append("</ul>")
            parts.append("</section>")
    if not rendered_sections:
        parts.append("<div class=\"zsh-note\">This note sheet has no text yet.</div>")
    parts.append("</article>")
    parts.append("<footer class=\"zsh-foot\">Shared from Zivo. The owner can revoke this link at any time.</footer>")
    parts.append("</main></body></html>")
    return "".join(parts)


def render_diagram_wrapper_html(token: str, title: Any = None, *, og_image: Optional[str] = None) -> str:
    """Render the public wrapper page containing a sandboxed iframe for one diagram."""
    if not validate_token_format(token):
        raise ValueError("invalid share token")
    safe_title = _clean_line(title or "Untitled diagram", 120) or "Untitled diagram"
    src = "/s/%s/diagram" % token
    parts: List[str] = [
        _html_head(safe_title + " - Zivo diagram", "A shared interactive diagram from Zivo.",
                   og_image=og_image),
        "<body><header class=\"zsh-diagram-bar\"><div class=\"zsh-kicker\">Shared from Zivo</div>"
        "<h1 class=\"zsh-diagram-title\">%s</h1></header>" % _esc_line(safe_title, 120),
        "<div class=\"zsh-diagram-frame\">",
        "<iframe src=\"%s\" title=\"Shared diagram viewer\" sandbox=\"allow-scripts allow-downloads\" "
        "referrerpolicy=\"no-referrer\"></iframe>" % html.escape(src, quote=True),
        "</div></body></html>",
    ]
    return "".join(parts)


_DIAGRAM_ERROR_HTML = (
    "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
    "<meta name=\"robots\" content=\"noindex, nofollow, noarchive\">"
    "<title>Diagram unavailable</title><style>%s</style></head>"
    "<body><main class=\"zsh-page\"><div class=\"zsh-error\">"
    "<h1>Diagram unavailable</h1>"
    "<p>This diagram could not be rendered right now. Try again later or ask the owner for a new link.</p>"
    "</div></main></body></html>"
) % _SHARE_CSS


def render_public_error_html(title: Any = "Not found", message: Any = "This link is not available.") -> str:
    """Uniform public error page for unknown, expired, revoked and missing shares."""
    safe_title = _clean_line(title or "Not found", 80) or "Not found"
    safe_msg = _clean_line(message or "This link is not available.", 240)
    return (
        _html_head(safe_title + " - Zivo", safe_msg)
        + "<body><main class=\"zsh-page\"><div class=\"zsh-error\"><h1>%s</h1><p>%s</p></div></main></body></html>"
        % (_esc_line(safe_title, 80), _esc_line(safe_msg, 240))
    )


def public_headers(*, allow_self_frame: bool = False, iframe_viewer: bool = False) -> Dict[str, str]:
    """Headers every public share response must carry (Cache-Control and frame options included)."""
    if iframe_viewer:
        csp = DIAGRAM_IFRAME_CSP
        frame = "SAMEORIGIN"
    elif allow_self_frame:
        csp = PUBLIC_CSP_FRAMED
        frame = X_FRAME_OPTIONS_PUBLIC
    else:
        csp = PUBLIC_CSP
        frame = X_FRAME_OPTIONS_PUBLIC
    return {
        "Cache-Control": "no-store",
        "X-Robots-Tag": X_ROBOTS_TAG,
        "Content-Security-Policy": csp,
        "X-Frame-Options": frame,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


# ---------------------------------------------------------------------------
# Public page loaders
# ---------------------------------------------------------------------------
def _render_diagram_iframe(spec: Dict[str, Any]) -> Tuple[bytes, bool]:
    try:
        import diagrams_studio
        render = getattr(diagrams_studio, "render_diagram_html", None)
        decorate = getattr(diagrams_studio, "decorate_viewer_html", None)
        if not callable(render) or not callable(decorate):
            raise RuntimeError("diagram renderer unavailable")
        raw = render(spec if isinstance(spec, dict) else {})
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            raise RuntimeError("empty render")
        out = decorate(bytes(raw))
        if not isinstance(out, (bytes, bytearray)) or not out:
            raise RuntimeError("empty render")
        return bytes(out), True
    except Exception:
        return _DIAGRAM_ERROR_HTML.encode("utf-8"), False


def load_public_report(token: Any, *, now: Optional[datetime] = None,
                       base_url: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Resolve a report share token and return its projection and HTML (or None)."""
    resolved = resolve_public_token(token)
    if not resolved or resolved.get("kind") != "report":
        return None
    conn = open_tenant_readonly(resolved["schema"])
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT id, token_hash, days, goal_space_id, include_reflection, redact_name, expires_at, "
            "revoked_at, view_count, last_viewed_at, created_at, "
            "snapshot_json, snapshot_sha256, jws_envelope, signing_kid FROM report_shares "
            "WHERE id = %s AND token_hash = %s AND revoked_at IS NULL AND expires_at > now()",
            (resolved["link_id"], resolved["token_hash"]),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE report_shares SET view_count = view_count + 1, last_viewed_at = now() WHERE id = %s",
            (int(row["id"]),),
        )
        conn.commit()
        day_count = int(row.get("days") or 30)
        frozen = row.get("snapshot_json")
        if isinstance(frozen, str) and frozen.strip():
            try:
                frozen = json.loads(frozen)
            except Exception:
                frozen = None
        if isinstance(frozen, dict) and frozen:
            report = frozen
        else:
            report = build_report_projection(
                conn, days=day_count, goal_space_id=row.get("goal_space_id"),
                include_reflection=bool(row.get("include_reflection")),
                redact_name=bool(row.get("redact_name")), now=now,
            )
        page_html = render_report_share_html(
            report, days=day_count, og_image=_og_asset_path(token, base_url))
        return {"kind": "report", "html": page_html, "report": report,
                "snapshot_sha256": str(row.get("snapshot_sha256") or ""),
                "signing_kid": str(row.get("signing_kid") or ""),
                "jws_envelope": str(row.get("jws_envelope") or ""),
                "link": _report_share_public(dict(row), token=None)}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None
    finally:
        _close_quietly(conn)


def public_report_html(token: Any, *, base_url: Optional[str] = None) -> Optional[str]:
    data = load_public_report(token, base_url=base_url)
    return data.get("html") if data else None


def load_public_artifact(token: Any, *, base_url: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Resolve a note or diagram share token and return the public page payload."""
    resolved = resolve_public_token(token)
    if not resolved:
        return None
    kind = resolved.get("kind")
    if kind not in SHAREABLE_KINDS:
        return None
    conn = open_tenant_readonly(resolved["schema"])
    if conn is None:
        return None
    try:
        link = conn.execute(
            "SELECT id, item_id FROM share_links WHERE id = %s AND token_hash = %s AND kind = %s "
            "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())",
            (resolved["link_id"], resolved["token_hash"], kind),
        ).fetchone()
        if not link:
            return None
        item_id = int(link["item_id"])
        if kind == "note":
            note = conn.execute(
                "SELECT id, title, subtitle, source_kind, source_label, mode, style, paper, kind, content, updated_at "
                "FROM notes_sheets WHERE id = %s",
                (item_id,),
            ).fetchone()
            if not note:
                return None
            conn.execute(
                "UPDATE share_links SET view_count = view_count + 1, last_viewed_at = now() WHERE id = %s",
                (int(link["id"]),),
            )
            conn.commit()
            title = _clean_line((note.get("content") or {}).get("title") if isinstance(note.get("content"), dict) else note.get("title"), 120) or "Untitled notes"
            return {"kind": "note", "title": title,
                    "html": render_note_share_html(note, og_image=_og_asset_path(token, base_url)),
                    "allow_self_frame": False}
        diagram = conn.execute(
            "SELECT id, title, spec FROM diagrams WHERE id = %s", (item_id,)
        ).fetchone()
        if not diagram:
            return None
        conn.execute(
            "UPDATE share_links SET view_count = view_count + 1, last_viewed_at = now() WHERE id = %s",
            (int(link["id"]),),
        )
        conn.commit()
        title = _clean_line(diagram.get("title") or "Untitled diagram", 120) or "Untitled diagram"
        return {"kind": "diagram", "title": title,
                "html": render_diagram_wrapper_html(token, title, og_image=_og_asset_path(token, base_url)),
                "allow_self_frame": True}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None
    finally:
        _close_quietly(conn)


def public_artifact_page(token: Any, *, base_url: Optional[str] = None) -> Optional[Dict[str, Any]]:
    return load_public_artifact(token, base_url=base_url)


def load_public_diagram_iframe(token: Any) -> Optional[Dict[str, Any]]:
    """Resolve a diagram share token and render the sandboxed viewer HTML."""
    resolved = resolve_public_token(token)
    if not resolved or resolved.get("kind") != "diagram":
        return None
    conn = open_tenant_readonly(resolved["schema"])
    if conn is None:
        return None
    try:
        link = conn.execute(
            "SELECT item_id FROM share_links WHERE id = %s AND token_hash = %s AND kind = 'diagram' "
            "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())",
            (resolved["link_id"], resolved["token_hash"]),
        ).fetchone()
        if not link:
            return None
        diagram = conn.execute(
            "SELECT id, title, spec FROM diagrams WHERE id = %s", (int(link["item_id"]),)
        ).fetchone()
        if not diagram:
            return None
        spec = diagram.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except Exception:
                spec = {}
        if not isinstance(spec, dict):
            spec = {}
        raw_html, ok = _render_diagram_iframe(spec)
        return {"html": raw_html, "ok": ok, "title": _clean_line(diagram.get("title") or "Shared diagram", 120) or "Shared diagram"}
    except Exception:
        return None
    finally:
        _close_quietly(conn)


def public_diagram_iframe(token: Any) -> Optional[Dict[str, Any]]:
    return load_public_diagram_iframe(token)


def public_og_card(token: Any, *, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Resolve one active token and render its public Open Graph SVG card without mutating view counts."""
    resolved = resolve_public_token(token)
    if not resolved:
        return None
    kind = resolved.get("kind")
    if kind not in ("report",) + SHAREABLE_KINDS:
        return None
    conn = open_tenant_readonly(resolved["schema"])
    if conn is None:
        return None
    try:
        if kind == "report":
            row = conn.execute(
                "SELECT id, token_hash, days, goal_space_id, include_reflection, redact_name, expires_at, revoked_at "
                "FROM report_shares WHERE id = %s AND token_hash = %s AND revoked_at IS NULL AND expires_at > now()",
                (resolved["link_id"], resolved["token_hash"]),
            ).fetchone()
            if not row:
                return None
            day_count = int(row.get("days") or 30)
            report = build_report_projection(
                conn, days=day_count, goal_space_id=row.get("goal_space_id"),
                include_reflection=bool(row.get("include_reflection")),
                redact_name=bool(row.get("redact_name")), now=now,
            )
            win = (report.get("windows") or {}).get(str(day_count)) or {}
            stats = []
            if win:
                stats.append("%s active days" % _fmt_num(win.get("active_days", 0)))
                if win.get("quiz_accuracy") is not None:
                    stats.append("Quiz accuracy %s%%" % _fmt_num(win.get("quiz_accuracy")))
                if win.get("review_accuracy") is not None:
                    stats.append("Review accuracy %s%%" % _fmt_num(win.get("review_accuracy")))
            card = {
                "kind": "report",
                "title": "Zivo progress report",
                "subtitle": "Learning summary for %s to %s (%s days)" % (
                    (report.get("range") or {}).get("from") or "", (report.get("range") or {}).get("to") or "",
                    day_count),
                "stats": stats,
            }
        elif kind == "note":
            link = conn.execute(
                "SELECT id, item_id FROM share_links WHERE id = %s AND token_hash = %s AND kind = 'note' "
                "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())",
                (resolved["link_id"], resolved["token_hash"]),
            ).fetchone()
            if not link:
                return None
            note = conn.execute(
                "SELECT id, title, subtitle, source_label, style, paper, kind, content, updated_at "
                "FROM notes_sheets WHERE id = %s", (int(link["item_id"]),)
            ).fetchone()
            if not note:
                return None
            content = note.get("content") if isinstance(note.get("content"), dict) else {}
            title = _clean_line(content.get("title") or note.get("title") or "Untitled notes", 120) or "Untitled notes"
            subtitle = _clean_line(content.get("subtitle") or note.get("subtitle") or "Study notes shared from Zivo", 200)
            kind_label = {"revision": "Revision sheet", "flashcards": "Flashcards", "quiz": "Quiz"}.get(
                str(note.get("kind") or ""), "Study notes")
            card = {"kind": "note", "title": title, "subtitle": subtitle or "Study notes shared from Zivo",
                    "stats": [kind_label, "Shared from Zivo"]}
        else:
            link = conn.execute(
                "SELECT id, item_id FROM share_links WHERE id = %s AND token_hash = %s AND kind = 'diagram' "
                "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())",
                (resolved["link_id"], resolved["token_hash"]),
            ).fetchone()
            if not link:
                return None
            diagram = conn.execute(
                "SELECT id, title FROM diagrams WHERE id = %s", (int(link["item_id"]),)
            ).fetchone()
            if not diagram:
                return None
            title = _clean_line(diagram.get("title") or "Untitled diagram", 120) or "Untitled diagram"
            card = {"kind": "diagram", "title": title, "subtitle": "Shared interactive diagram from Zivo",
                    "stats": ["Diagram", "View online"]}
        return {"kind": kind, "title": card.get("title") or "Shared from Zivo",
                "svg": render_og_card_svg(card)}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None
    finally:
        _close_quietly(conn)


# ---------------------------------------------------------------------------
# Quiz pack export / import (no Pi calls)
# ---------------------------------------------------------------------------
def export_quiz_pack(pack_id: Any, user_schema: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Export one saved quiz pack in the portable zivo.quizpack shape."""
    pid = _positive_int(pack_id, "pack_id")
    schema = _require_schema(user_schema)
    conn = open_tenant_readonly(schema)
    if conn is None:
        raise RuntimeError("workspace schema is not ready")
    try:
        pack = conn.execute(
            psql.SQL("SELECT id, title, topic, request_key, exam_profile, meta FROM {} WHERE id = %s").format(_qtable(schema, "quiz_packs")),
            (pid,),
        ).fetchone()
        if not pack:
            return None
        meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
        is_bulk = bool(str(pack.get("exam_profile") or "").strip() or str(pack.get("request_key") or "").strip()
                       or (isinstance(meta, dict) and (meta.get("mcq") or meta.get("plan"))))
        cap = quiz_packs.MAX_MCQ_PACK_ITEMS if is_bulk else quiz_packs.MAX_PACK_ITEMS
        if is_bulk:
            rows = conn.execute(
                psql.SQL(
                    "SELECT b.prompt, b.options, b.answer, b.format, b.explanation, b.topic FROM {} i "
                    "JOIN {} b ON b.id = i.bank_id WHERE i.pack_id = %s AND b.kind = 'quiz' "
                    "ORDER BY i.ord ASC, i.id ASC LIMIT %s"
                ).format(_qtable(schema, "quiz_pack_items"), _qtable(schema, "question_bank")),
                (pid, cap),
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    psql.SQL(
                        "SELECT prompt, options, answer, format, explanation, topic FROM {} "
                        "WHERE pack_id = %s AND kind = 'quiz' ORDER BY id ASC LIMIT %s"
                    ).format(_qtable(schema, "question_bank")),
                    (pid, cap),
                ).fetchall()
        else:
            rows = conn.execute(
                psql.SQL(
                    "SELECT prompt, options, answer, format, explanation, topic FROM {} "
                    "WHERE pack_id = %s AND kind = 'quiz' ORDER BY id ASC LIMIT %s"
                ).format(_qtable(schema, "question_bank")),
                (pid, cap),
            ).fetchall()
        pack_topic = _clean_line(pack.get("topic") or "General", 80) or "General"
        items: List[Dict[str, Any]] = []
        for r in rows:
            opts = r.get("options")
            if isinstance(opts, str):
                try:
                    opts = json.loads(opts)
                except Exception:
                    opts = None
            fmt = str(r.get("format") or "single_best").strip().lower() or "single_best"
            kind = mcq_formats.answer_kind(fmt) if is_bulk else "single"
            question = _clean_line(r.get("prompt") or "", 1000)
            if not question:
                continue
            explanation = _clean_text(r.get("explanation") or "", 2000)
            topic = _clean_line(r.get("topic") or pack_topic, 80) or pack_topic
            if not is_bulk:
                if not isinstance(opts, list) or len(opts) != 4:
                    continue
                ans = r.get("answer")
                if isinstance(ans, bool) or ans is None:
                    continue
                try:
                    ans_i = int(ans)
                except (TypeError, ValueError):
                    continue
                if ans_i < 0 or ans_i >= len(opts):
                    continue
                items.append({
                    "question": question,
                    "options": [_clean_line(o, 500) for o in opts],
                    "answer": ans_i,
                    "explanation": explanation,
                    "topic": topic,
                })
            else:
                raw_opts = opts if isinstance(opts, list) else []
                if kind == "numeric":
                    raw_opts = []
                elif len(raw_opts) not in (4, 5):
                    continue
                clean, err = mcq_formats.validate_item(
                    {
                        "question": question,
                        "options": raw_opts,
                        "answer": r.get("answer"),
                        "tolerance": r.get("tolerance"),
                        "explanation": explanation,
                    },
                    fmt, option_count=len(raw_opts) if raw_opts else 4,
                )
                if clean is None:
                    continue
                items.append({
                    "question": _clean_line(clean["question"], 1000),
                    "options": [_clean_line(o, 500) for o in clean["options"]],
                    "answer": clean["answer"],
                    "format": fmt,
                    "explanation": _clean_text(clean["explanation"] or "", 2000),
                    "topic": topic,
                })
            if len(items) >= cap:
                break
        out = {
            "format": QUIZ_PACK_FORMAT,
            "title": _clean_line(pack.get("title") or "Quiz pack", 120) or "Quiz pack",
            "topic": pack_topic,
            "items": items,
        }
        if is_bulk:
            out["bulk"] = True
            out["exam_profile"] = str(pack.get("exam_profile") or "custom")
        return out
    finally:
        _close_quietly(conn)


def import_quiz_pack(data: Any) -> Dict[str, Any]:
    """Validate an imported quiz pack JSON object and persist it for the current tenant."""
    payload = data
    if isinstance(payload, (bytes, bytearray)):
        if len(payload) > MAX_MCQ_QUIZ_IMPORT_BYTES:
            raise ValueError("Quiz pack is too large (2 MB max for bulk packs, 64 KB for quick packs).")
        try:
            payload = json.loads(bytes(payload).decode("utf-8"))
        except Exception:
            raise ValueError("Quiz pack is not valid JSON.")
    if isinstance(payload, str):
        if len(payload.encode("utf-8")) > MAX_MCQ_QUIZ_IMPORT_BYTES:
            raise ValueError("Quiz pack is too large (2 MB max for bulk packs, 64 KB for quick packs).")
        try:
            payload = json.loads(payload)
        except Exception:
            raise ValueError("Quiz pack is not valid JSON.")
    if not isinstance(payload, dict):
        raise ValueError("Quiz pack must be a JSON object.")
    obj: Any = payload
    for key in ("pack", "json", "content"):
        if key in obj and isinstance(obj.get(key), (dict, str)):
            inner = obj.get(key)
            if isinstance(inner, str):
                if len(inner.encode("utf-8")) > MAX_MCQ_QUIZ_IMPORT_BYTES:
                    raise ValueError("Quiz pack is too large (2 MB max for bulk packs, 64 KB for quick packs).")
                try:
                    inner = json.loads(inner)
                except Exception:
                    raise ValueError("Quiz pack is not valid JSON.")
            obj = inner
            break
    if not isinstance(obj, dict):
        raise ValueError("Quiz pack must be a JSON object.")
    is_bulk = bool(obj.get("bulk")) or bool(str(obj.get("exam_profile") or "").strip())
    byte_cap = MAX_MCQ_QUIZ_IMPORT_BYTES if is_bulk else MAX_QUIZ_IMPORT_BYTES
    try:
        encoded = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except Exception:
        raise ValueError("Quiz pack could not be read.")
    if len(encoded) > byte_cap:
        raise ValueError("Quiz pack is too large (%s max)." % ("2 MB" if is_bulk else "64 KB"))
    fmt = obj.get("format")
    if fmt is not None and str(fmt).strip() != QUIZ_PACK_FORMAT:
        raise ValueError("Unsupported quiz pack format.")
    item_cap = quiz_packs.MAX_MCQ_PACK_ITEMS if is_bulk else quiz_packs.MAX_PACK_ITEMS
    parsed = quiz_packs.parse_pack(
        obj, default_title="Imported quiz pack", default_topic="General",
        max_items=item_cap, limit_cap=item_cap,
    )
    items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
    if not items:
        errs = parsed.get("errors") or []
        msg = "No valid quiz questions found"
        if errs:
            msg += ": " + _clean_line(errs[0], 160)
        raise ValueError(msg)
    title = _clean_line(parsed.get("title") or "Imported quiz pack", 120) or "Imported quiz pack"
    topic = _clean_line(parsed.get("topic") or "General", 80) or "General"
    clean_items: List[Dict[str, Any]] = []
    allowed_option_counts = (4, 5) if is_bulk else (4,)
    for raw in items[:item_cap]:
        if not isinstance(raw, dict):
            continue
        question = _clean_line(raw.get("question") or raw.get("prompt") or "", 1000)
        if not question:
            continue
        fmt = str(raw.get("question_format") or raw.get("format") or "single_best").strip().lower() or "single_best"
        kind = mcq_formats.answer_kind(fmt) if is_bulk else "single"
        opts = raw.get("options") if isinstance(raw.get("options"), list) else []
        if is_bulk:
            raw_opts = [] if kind == "numeric" else opts
            if kind != "numeric" and len(raw_opts) not in allowed_option_counts:
                continue
            if kind == "numeric" and opts:
                continue
            clean, err = mcq_formats.validate_item(
                {
                    "question": question,
                    "options": raw_opts,
                    "answer": raw.get("answer"),
                    "tolerance": raw.get("tolerance"),
                    "explanation": _clean_text(raw.get("explanation") or "", 2000),
                },
                fmt, option_count=len(raw_opts) if raw_opts else 4,
            )
            if clean is None:
                continue
            clean_items.append({
                "question": _clean_line(clean["question"], 1000),
                "options": [_clean_line(o, 500) for o in clean["options"]],
                "answer": clean["answer"],
                "format": fmt,
                "explanation": _clean_text(clean["explanation"] or "", 2000),
                "topic": _clean_line(raw.get("topic") or topic, 100) or topic,
            })
        else:
            if len(opts) not in allowed_option_counts:
                continue
            clean_items.append({
                "question": question,
                "options": [_clean_line(o, 500) for o in opts],
                "answer": raw.get("answer"),
                "explanation": _clean_text(raw.get("explanation") or "", 2000),
                "topic": _clean_line(raw.get("topic") or topic, 100) or topic,
            })
    if not clean_items:
        raise ValueError("No valid quiz questions found")
    import history_db
    if is_bulk:
        created = history_db.create_mcq_pack(title, topic, "Imported pack", status="generating",
                                             exam_profile=str(obj.get("exam_profile") or "custom"),
                                             difficulty="standard")
        pid = int((created.get("pack") or {}).get("id") or 0)
        appended = history_db.append_quiz_pack_items(pid, clean_items, max_items=item_cap)
        history_db.finalize_mcq_pack(pid, status="ready" if appended.get("total_items") else "failed")
        result = {"pack_id": pid, "title": title, "topic": topic, "source_name": "Imported pack",
                  "added": appended.get("added") or 0, "duplicates": appended.get("duplicates") or 0,
                  "total_items": appended.get("total_items") or 0}
    else:
        result = history_db.create_quiz_pack(title, topic, "Imported pack", clean_items)
    pack_id = int(result.get("pack_id") or 0)
    pack = {
        "id": pack_id,
        "pack_id": pack_id,
        "title": result.get("title") or title,
        "topic": result.get("topic") or topic,
        "source_name": result.get("source_name") or "Imported pack",
        "item_count": int(result.get("total_items") or len(clean_items)),
    }
    return {
        "ok": True,
        "added": int(result.get("added") or 0),
        "duplicates": int(result.get("duplicates") or 0),
        "total_items": int(result.get("total_items") or 0),
        "pack": pack,
    }


def import_quiz_pack_json(text: Any) -> Dict[str, Any]:
    return import_quiz_pack(text)
