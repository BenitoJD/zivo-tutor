#!/usr/bin/env python3
"""Turn idempotency helpers over the tenant ``messages`` table.

Schema v19 added ``messages.turn_id`` plus the unique partial index
``(session_id, turn_id) WHERE turn_id IS NOT NULL AND role = 'user'``.

Public helpers (all scoped to the current tenant unless an explicit schema is
given to ``find_saved_turn``):

    normalize_turn_id(value) -> str or None
    existing_turn(session_id, turn_id, *, conn=None) -> dict or None
    find_saved_turn(schema_or_current, session_id=None, turn_id=None) -> dict or None
        Three-arg form: find_saved_turn(schema, session_id, turn_id), where
        schema=None (or the current schema name) means the current tenant.
        Two-arg form: find_saved_turn(session_id, turn_id) uses the current tenant.
    attach_turn_id(user_message_id, turn_id, *, session_id=None, conn=None) -> dict
    set_user_turn_id_for_latest(session_id, turn_id, *, conn=None) -> dict
    record_turn_id(session_id, turn_id, user_message_id=None, conn=None) -> dict

``attach_turn_id`` and ``set_user_turn_id_for_latest`` are safe under the
unique partial index: an existing attachment of the same turn id is reported
as ``already`` or ``duplicate/conflict`` with ``existing_user_message_id``
rather than raising. A unique conflict inside an external connection is
rolled back to an internal savepoint so the caller's transaction stays usable.

Both helpers accept ``conn`` (a psycopg connection with the tenant search_path
already active) so ``history_db.save_turn`` can attach the turn id inside its
own transaction. They return plain dicts:

    {"ok": True, "attached": True, "duplicate": False, "user_message_id": 12,
     "session_id": "...", "turn_id": "..."}
    {"ok": True, "attached": False, "duplicate": False, "already": True, ...}
    {"ok": True, "attached": False, "duplicate": True, "conflict": True,
     "existing_user_message_id": 9, ...}
    {"ok": False, "attached": False, "error": "...", ...}
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

import history_db
import tenant

_TURN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")


def _is_unique_violation(exc: BaseException) -> bool:
    try:
        from psycopg import errors as pg_errors
        if isinstance(exc, pg_errors.UniqueViolation):
            return True
    except Exception:
        pass
    return type(exc).__name__ == "UniqueViolation"


def is_turn_conflict(exc: BaseException) -> bool:
    """True when ``exc`` is a psycopg UniqueViolation (concurrent duplicate turn)."""
    return _is_unique_violation(exc)


def normalize_turn_id(value: Any) -> Optional[str]:
    """Return the stripped turn id when it matches ``[A-Za-z0-9_-]{1,96}``."""
    if not isinstance(value, str):
        return None
    tid = value.strip()
    if not tid or not _TURN_ID_RE.fullmatch(tid):
        return None
    return tid


def _coerce_message_id(value: Any, label: str = "user_message_id") -> int:
    if isinstance(value, bool):
        raise ValueError("%s must be an integer" % label)
    try:
        mid = int(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % label)
    if mid <= 0:
        raise ValueError("%s must be positive" % label)
    return mid


def _query_existing(conn: Any, sid: str, tid: str) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT u.id AS user_message_id, u.turn_index, u.content AS user_content, "
        "a.id AS assistant_message_id, a.content AS reply, s.title, s.message_count, "
        "s.updated_at AS session_updated_at "
        "FROM messages u "
        "JOIN messages a ON a.session_id = u.session_id AND a.turn_index = u.turn_index "
        "AND a.role = 'assistant' "
        "LEFT JOIN chat_sessions s ON s.id = u.session_id "
        "WHERE u.session_id = %s AND u.turn_id = %s AND u.role = 'user' "
        "ORDER BY u.id ASC, a.id ASC LIMIT 1",
        (sid, tid),
    ).fetchone()
    if not row:
        return None
    uid = int(row["user_message_id"])
    aid = int(row["assistant_message_id"])
    return {
        "user_message_id": uid,
        "assistant_message_id": aid,
        "user_id": uid,
        "assistant_id": aid,
        "reply": row.get("reply") or "",
        "transcript": row.get("user_content") or "",
        "turn_index": int(row.get("turn_index") or 0),
        "session_id": sid,
        "turn_id": tid,
        "title": row.get("title") or "",
        "message_count": int(row.get("message_count") or 0),
        "updated_at": history_db._iso(row.get("session_updated_at")),
    }


def existing_turn(session_id: str, turn_id: str, *, conn: Any = None) -> Optional[Dict[str, Any]]:
    """Completed user+assistant turn saved under ``(session_id, turn_id)`` or None."""
    if not isinstance(session_id, str):
        return None
    sid = session_id.strip()
    tid = normalize_turn_id(turn_id)
    if not sid or not tid:
        return None
    if conn is not None:
        return _query_existing(conn, sid, tid)
    with history_db._connect() as db_conn:
        return _query_existing(db_conn, sid, tid)


def find_saved_turn(schema_or_current: Any, session_id: Any = None, turn_id: Any = None) -> Optional[Dict[str, Any]]:
    """Full replay payload for a previously completed turn, or None.

    Accepts ``(schema, session_id, turn_id)`` or the shorthand
    ``(session_id, turn_id)`` for the current tenant. ``schema=None`` uses the
    current tenant. A user row without its assistant row is treated as
    incomplete and returns None.
    """
    if turn_id is None and session_id is not None:
        turn_id = session_id
        session_id = schema_or_current
        schema = None
    else:
        schema = schema_or_current
    if schema is not None:
        if not isinstance(schema, str) or not tenant.valid_schema(schema):
            raise ValueError("invalid tenant schema")
    if not isinstance(session_id, str):
        return None
    sid = session_id.strip()
    tid = normalize_turn_id(turn_id)
    if not sid or not tid:
        return None
    tokens = tenant.activate(schema, None) if schema is not None else None
    try:
        with history_db._connect() as conn:
            urow = conn.execute(
                "SELECT id, session_id, turn_index, role, content, attachments, dictation, "
                "context_refs, turn_id, created_at FROM messages "
                "WHERE session_id = %s AND turn_id = %s AND role = 'user' "
                "ORDER BY id ASC LIMIT 1",
                (sid, tid),
            ).fetchone()
            if not urow:
                return None
            arow = conn.execute(
                "SELECT id, session_id, turn_index, role, content, quiz, diagram, diagram_engine, "
                "diagram_job, reasoning_effort, attachments, sources, blocks, code_reviews, "
                "practice_states, dictation, llm_runner, usage, quiz_answer, context_refs, created_at "
                "FROM messages WHERE session_id = %s AND turn_index = %s AND role = 'assistant' "
                "ORDER BY id ASC LIMIT 1",
                (sid, urow.get("turn_index")),
            ).fetchone()
            if not arow:
                return None
            srow = conn.execute(
                "SELECT id, title, message_count, updated_at FROM chat_sessions WHERE id = %s",
                (sid,),
            ).fetchone()
        uid = int(urow["id"])
        aid = int(arow["id"])
        pub_user = history_db._message_public(urow)
        pub_assistant = history_db._message_public(arow)
        review_items = []
        try:
            review_items = history_db.review_items_for_message(aid, session_id=sid)
            if not isinstance(review_items, list):
                review_items = []
        except Exception:
            review_items = []
        pub_assistant["review_items"] = review_items
        title = (srow or {}).get("title") or ""
        return {
            "ok": True,
            "replay": True,
            "session_id": sid,
            "turn_id": tid,
            "user_message_id": uid,
            "assistant_message_id": aid,
            "turn_index": int(arow.get("turn_index") or urow.get("turn_index") or 0),
            "reply": arow.get("content") or "",
            "transcript": urow.get("content") or "",
            "quiz": pub_assistant.get("quiz"),
            "diagram": pub_assistant.get("diagram"),
            "diagram_engine": pub_assistant.get("diagram_engine"),
            "diagram_job": pub_assistant.get("diagram_job"),
            "reasoning_effort": arow.get("reasoning_effort"),
            "sources": pub_assistant.get("sources") or [],
            "blocks": pub_assistant.get("blocks") or [],
            "dictation": pub_assistant.get("dictation"),
            "llm_runner": arow.get("llm_runner"),
            "usage": arow.get("usage"),
            "user_message": pub_user,
            "assistant_message": pub_assistant,
            "review_items": review_items,
            "title": title,
            "session_title": title,
            "message_count": int((srow or {}).get("message_count") or 0),
            "updated_at": history_db._iso((srow or {}).get("updated_at")),
        }
    finally:
        if tokens is not None:
            tenant.reset(tokens)


def _attach_with_conn(conn: Any, mid: int, tid: str, session_id: Optional[str] = None) -> Dict[str, Any]:
    sid = str(session_id or "").strip()
    try:
        with conn.transaction():
            if session_id is not None:
                row = conn.execute(
                    "SELECT id, session_id, turn_index, role, turn_id FROM messages "
                    "WHERE id = %s AND session_id = %s FOR UPDATE",
                    (mid, sid),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, session_id, turn_index, role, turn_id FROM messages "
                    "WHERE id = %s FOR UPDATE",
                    (mid,),
                ).fetchone()
            if not row or row.get("role") != "user":
                return {
                    "ok": False, "attached": False, "duplicate": False,
                    "error": "user message not found", "user_message_id": mid,
                    "session_id": sid or None, "turn_id": tid,
                }
            sid = str(row["session_id"])
            current = row.get("turn_id")
            if current == tid:
                return {
                    "ok": True, "attached": False, "duplicate": False, "already": True,
                    "user_message_id": mid, "session_id": sid, "turn_id": tid,
                }
            if current:
                return {
                    "ok": False, "attached": False, "duplicate": False,
                    "error": "user message already has a different turn_id",
                    "user_message_id": mid, "session_id": sid, "turn_id": tid,
                }
            conn.execute(
                "UPDATE messages SET turn_id = %s WHERE id = %s AND role = 'user' AND turn_id IS NULL",
                (tid, mid),
            )
            return {
                "ok": True, "attached": True, "duplicate": False,
                "user_message_id": mid, "session_id": sid, "turn_id": tid,
            }
    except Exception as exc:
        if not _is_unique_violation(exc):
            raise
        existing = conn.execute(
            "SELECT id, session_id FROM messages WHERE session_id = %s AND turn_id = %s AND role = 'user' LIMIT 1",
            (sid, tid),
        ).fetchone()
        existing_uid = int(existing["id"]) if existing else None
        return {
            "ok": True, "attached": False, "duplicate": True, "conflict": True,
            "user_message_id": mid, "existing_user_message_id": existing_uid,
            "session_id": sid, "turn_id": tid,
        }


def attach_turn_id(user_message_id: Any, turn_id: Any, *, session_id: Optional[str] = None,
                   conn: Any = None) -> Dict[str, Any]:
    """Attach ``turn_id`` to one saved user message; safe under unique conflicts."""
    tid = normalize_turn_id(turn_id)
    if not tid:
        raise ValueError("turn_id must be 1 to 96 letters, digits, hyphens or underscores")
    mid = _coerce_message_id(user_message_id)
    if session_id is not None:
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        session_id = session_id.strip()
    if conn is not None:
        return _attach_with_conn(conn, mid, tid, session_id=session_id)
    with history_db._connect() as db_conn:
        with db_conn.transaction():
            return _attach_with_conn(db_conn, mid, tid, session_id=session_id)


def _set_latest_with_conn(conn: Any, sid: str, tid: str) -> Dict[str, Any]:
    try:
        with conn.transaction():
            row = conn.execute(
                "SELECT id, session_id, turn_index, role, turn_id FROM messages "
                "WHERE session_id = %s AND role = 'user' ORDER BY id DESC LIMIT 1 FOR UPDATE",
                (sid,),
            ).fetchone()
            if not row:
                return {
                    "ok": False, "attached": False, "duplicate": False,
                    "error": "no user message in session", "user_message_id": None,
                    "session_id": sid, "turn_id": tid,
                }
            mid = int(row["id"])
            current = row.get("turn_id")
            if current == tid:
                return {
                    "ok": True, "attached": False, "duplicate": False, "already": True,
                    "user_message_id": mid, "session_id": sid, "turn_id": tid,
                }
            if current:
                return {
                    "ok": False, "attached": False, "duplicate": False,
                    "error": "latest user message already has a different turn_id",
                    "user_message_id": mid, "session_id": sid, "turn_id": tid,
                }
            conn.execute(
                "UPDATE messages SET turn_id = %s WHERE id = %s AND role = 'user' AND turn_id IS NULL",
                (tid, mid),
            )
            return {
                "ok": True, "attached": True, "duplicate": False,
                "user_message_id": mid, "session_id": sid, "turn_id": tid,
            }
    except Exception as exc:
        if not _is_unique_violation(exc):
            raise
        existing = conn.execute(
            "SELECT id FROM messages WHERE session_id = %s AND turn_id = %s AND role = 'user' LIMIT 1",
            (sid, tid),
        ).fetchone()
        existing_uid = int(existing["id"]) if existing else None
        return {
            "ok": True, "attached": False, "duplicate": True, "conflict": True,
            "user_message_id": existing_uid, "existing_user_message_id": existing_uid,
            "session_id": sid, "turn_id": tid,
        }


def set_user_turn_id_for_latest(session_id: Any, turn_id: Any, *, conn: Any = None) -> Dict[str, Any]:
    """Attach ``turn_id`` to the newest user message in ``session_id``."""
    tid = normalize_turn_id(turn_id)
    if not tid:
        raise ValueError("turn_id must be 1 to 96 letters, digits, hyphens or underscores")
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("session_id must be a non-empty string")
    sid = session_id.strip()
    if conn is not None:
        return _set_latest_with_conn(conn, sid, tid)
    with history_db._connect() as db_conn:
        with db_conn.transaction():
            return _set_latest_with_conn(db_conn, sid, tid)


def record_turn_id(session_id: Any, turn_id: Any, user_message_id: Any = None,
                   conn: Any = None) -> Dict[str, Any]:
    """Convenience wrapper: attach to a specific user message or the latest one."""
    if user_message_id is not None:
        return attach_turn_id(user_message_id, turn_id, session_id=session_id, conn=conn)
    return set_user_turn_id_for_latest(session_id, turn_id, conn=conn)
