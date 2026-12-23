#!/usr/bin/env python3
"""Trust helpers for Zivo account sessions and reply reports (Workstream H, Wave 1).

Session epoch contract (used by google_auth and tutor_app):

- ``public.auth_users.session_epoch`` is an integer that starts at 0.
- ``get_session_epoch(sub, fresh=False)`` returns the stored epoch as an int, or
  None when no auth row exists for ``sub``. A small bounded in-memory cache
  (10 seconds, at most 2048 entries) fronts the query. Pass ``fresh=True`` to
  bypass the cache for sensitive calls. Missing rows are never cached.
- ``check_session_epoch(sub, epoch, fresh=False)`` returns True only when the
  auth row exists and its epoch matches the signed session claim. Database
  failures return False (fail closed).
- ``bump_session_epoch(sub)`` increments the epoch in one UPDATE ... RETURNING,
  clears the cache entry and returns the new epoch, or None when the row is
  missing. Any session cookie issued before the bump carries the old claim and
  stops verifying.
- ``clear_epoch_cache()`` drops every cached epoch.

The signed session payload stores the claim under the key
``trust_db.SESSION_EPOCH_CLAIM`` (``"epoch"``), matching
``google_auth.make_session`` / ``verify_session`` and the ``epoch`` field
returned by ``_current_user``. Cookies minted before the claim existed default
to 0, matching the column default. ``feature_trust`` also reads the longer
``session_epoch`` key defensively when present.

Reply reports live in the tenant ``safety_reports`` table (one row per message,
upserted on repeat reports). All database access uses the active tenant schema
through ``history_db._connect()`` so a message id can only resolve inside the
caller's own workspace.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

SESSION_EPOCH_CLAIM = "epoch"
SESSION_EPOCH_CACHE_TTL = 10.0
SESSION_EPOCH_CACHE_MAX = 2048

REPORT_REASONS = ("wrong", "unsafe", "injected", "other")
REPORT_NOTE_MAX = 500
REPORT_EXCERPT_MAX = 4000
REPORT_STATUSES = ("open", "reviewed", "dismissed")

_epoch_lock = threading.Lock()
_epoch_cache: Dict[str, Tuple[int, float]] = {}

_SUB_MAX = 200
_MESSAGE_ID_RE = re.compile(r"^\d{1,12}$")
# C0 controls plus DEL/C1, except tab and newline which are normalized separately.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


# ── Session epoch cache and queries ──────────────────────────────────────

def _norm_sub(sub: Any) -> str:
    if not isinstance(sub, str):
        return ""
    return sub.strip()[:_SUB_MAX]


def clear_epoch_cache(sub: Optional[str] = None) -> None:
    """Drop cached epochs (all entries, or just one subject when given)."""
    with _epoch_lock:
        if sub is None:
            _epoch_cache.clear()
            return
        key = _norm_sub(sub)
        if key:
            _epoch_cache.pop(key, None)


def _cache_get(sub: str, now: float) -> Optional[int]:
    with _epoch_lock:
        item = _epoch_cache.get(sub)
        if item is None:
            return None
        epoch, expires = item
        if expires <= now:
            _epoch_cache.pop(sub, None)
            return None
        return int(epoch)


def _cache_put(sub: str, epoch: int, now: float) -> None:
    with _epoch_lock:
        if len(_epoch_cache) >= SESSION_EPOCH_CACHE_MAX and sub not in _epoch_cache:
            expired = [k for k, (_, exp) in _epoch_cache.items() if exp <= now]
            for key in expired:
                _epoch_cache.pop(key, None)
            while len(_epoch_cache) >= SESSION_EPOCH_CACHE_MAX and _epoch_cache:
                oldest = next(iter(_epoch_cache))
                _epoch_cache.pop(oldest, None)
        _epoch_cache.pop(sub, None)
        _epoch_cache[sub] = (int(epoch), now + float(SESSION_EPOCH_CACHE_TTL))


def get_session_epoch(sub: Any, fresh: bool = False) -> Optional[int]:
    """Return the stored session epoch for a Google subject, or None if missing."""
    key = _norm_sub(sub)
    if not key:
        return None
    now = time.monotonic()
    if not fresh:
        cached = _cache_get(key, now)
        if cached is not None:
            return cached
    import history_db
    history_db._ensure_auth_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT session_epoch FROM public.auth_users WHERE google_sub = %s",
            (key,),
        ).fetchone()
    if not row:
        clear_epoch_cache(key)
        return None
    try:
        epoch = int(row.get("session_epoch") or 0)
    except (TypeError, ValueError):
        epoch = 0
    if epoch < 0:
        epoch = 0
    _cache_put(key, epoch, time.monotonic())
    return epoch


def check_session_epoch(sub: Any, epoch: Any, fresh: bool = False) -> bool:
    """True only when the auth row exists and its epoch matches the claim."""
    if isinstance(epoch, bool) or isinstance(epoch, float) or epoch is None:
        return False
    try:
        claim = int(epoch)
    except (TypeError, ValueError):
        return False
    if claim < 0:
        return False
    try:
        current = get_session_epoch(sub, fresh=fresh)
    except Exception:
        return False
    return current is not None and int(current) == claim


def bump_session_epoch(sub: Any) -> Optional[int]:
    """Increment the subject's epoch atomically and clear its cache entry."""
    key = _norm_sub(sub)
    if not key:
        return None
    epoch: Optional[int] = None
    try:
        import history_db
        history_db._ensure_auth_tables()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "UPDATE public.auth_users SET session_epoch = session_epoch + 1 "
                    "WHERE google_sub = %s RETURNING session_epoch",
                    (key,),
                ).fetchone()
        if row:
            epoch = int(row.get("session_epoch"))
    finally:
        clear_epoch_cache(key)
    return epoch


# ── Reply reports ────────────────────────────────────────────────────────

def _clean_text(value: Any, label: str, max_len: Optional[int] = None) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError("%s must be text" % label)
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub("", text).strip()
    if max_len is not None and len(text) > max_len:
        raise ValueError("%s must be %d characters or fewer" % (label, max_len))
    return text


def _parse_message_id(message_id: Any) -> int:
    if isinstance(message_id, bool) or message_id is None:
        raise ValueError("message id must be a positive integer")
    if isinstance(message_id, int):
        mid = message_id
    elif isinstance(message_id, str) and _MESSAGE_ID_RE.fullmatch(message_id.strip()):
        mid = int(message_id.strip())
    else:
        raise ValueError("message id must be a positive integer")
    if mid <= 0 or mid > 999_999_999_999:
        raise ValueError("message id must be a positive integer")
    return mid


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def _public_report(row: Any) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "id": int(row.get("id") or 0),
        "message_id": int(row.get("message_id") or 0),
        "session_id": str(row.get("session_id") or ""),
        "reason": str(row.get("reason") or ""),
        "note": str(row.get("note") or ""),
        "excerpt": str(row.get("excerpt") or ""),
        "include_excerpt": bool(row.get("include_excerpt")),
        "status": str(row.get("status") or "open"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def normalize_report_payload(reason: Any, note: Any = "", include_excerpt: Any = False,
                             excerpt: Any = "") -> Dict[str, Any]:
    """Validate and clean report fields before rate limiting or any database work."""
    if not isinstance(reason, str):
        raise ValueError("reason must be one of: wrong, unsafe, injected, other")
    reason_norm = reason.strip().lower()
    if reason_norm not in REPORT_REASONS:
        raise ValueError("reason must be one of: wrong, unsafe, injected, other")

    note_text = _clean_text(note, "note", REPORT_NOTE_MAX)

    if include_excerpt is None:
        include = False
    elif isinstance(include_excerpt, bool):
        include = include_excerpt
    elif isinstance(include_excerpt, int) and include_excerpt in (0, 1):
        include = bool(include_excerpt)
    else:
        raise ValueError("include_excerpt must be true or false")

    excerpt_text = _clean_text(excerpt, "excerpt", REPORT_EXCERPT_MAX)
    return {
        "reason": reason_norm,
        "note": note_text,
        "include_excerpt": include,
        "excerpt": excerpt_text,
    }


def report_message(message_id: Any, reason: Any, note: Any = "", include_excerpt: Any = False,
                   excerpt: Any = "", user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Create or replace the report for one assistant message in the active tenant.

    Raises ValueError for invalid fields or a non-assistant message id and
    LookupError when the message does not exist in the current tenant schema.
    ``user`` is accepted for caller context/future audit hooks and is not stored.
    """
    mid = _parse_message_id(message_id)
    fields = normalize_report_payload(reason, note, include_excerpt, excerpt)
    reason_norm = fields["reason"]
    note_text = fields["note"]
    include = fields["include_excerpt"]
    excerpt_text = fields["excerpt"]

    import history_db
    with history_db._connect() as conn:
        with conn.transaction():
            msg = conn.execute(
                "SELECT id, session_id, role, content FROM messages WHERE id = %s",
                (mid,),
            ).fetchone()
            if not msg:
                raise LookupError("message not found")
            if str(msg.get("role") or "") != "assistant":
                raise ValueError("only assistant replies can be reported")
            session_id = str(msg.get("session_id") or "")
            if include:
                stored_excerpt = excerpt_text
                if not stored_excerpt:
                    derived = _clean_text(str(msg.get("content") or ""), "excerpt")
                    stored_excerpt = derived[:REPORT_EXCERPT_MAX]
            else:
                stored_excerpt = ""
            row = conn.execute(
                "INSERT INTO safety_reports "
                "(message_id, session_id, reason, note, excerpt, include_excerpt, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, 'open') "
                "ON CONFLICT (message_id) DO UPDATE SET "
                "session_id = EXCLUDED.session_id, reason = EXCLUDED.reason, note = EXCLUDED.note, "
                "excerpt = EXCLUDED.excerpt, include_excerpt = EXCLUDED.include_excerpt, "
                "status = 'open', updated_at = now() "
                "RETURNING id, message_id, session_id, reason, note, excerpt, include_excerpt, "
                "status, created_at, updated_at",
                (mid, session_id, reason_norm, note_text, stored_excerpt, include),
            ).fetchone()
    report = _public_report(row)
    if report is None:
        raise RuntimeError("report was not saved")
    return report


def list_reports(status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
    """List reports in the active tenant schema, newest first (for tests and CLI)."""
    if status is not None and status not in REPORT_STATUSES:
        raise ValueError("status must be one of: open, reviewed, dismissed")
    try:
        cap = int(limit)
    except (TypeError, ValueError):
        cap = 100
    cap = max(1, min(500, cap))
    import history_db
    with history_db._connect() as conn:
        if status is None:
            rows = conn.execute(
                "SELECT id, message_id, session_id, reason, note, excerpt, include_excerpt, "
                "status, created_at, updated_at FROM safety_reports ORDER BY id DESC LIMIT %s",
                (cap,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, message_id, session_id, reason, note, excerpt, include_excerpt, "
                "status, created_at, updated_at FROM safety_reports WHERE status = %s "
                "ORDER BY id DESC LIMIT %s",
                (status, cap),
            ).fetchall()
    return [r for r in (_public_report(row) for row in rows) if r is not None]
