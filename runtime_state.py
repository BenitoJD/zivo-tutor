"""Shared PostgreSQL + LISTEN/NOTIFY coordination state for stateless web pods.

Replaces pod-local in-memory state so multiple ``zivo-app`` replicas and
rolling-update overlap windows behave identically:
- ``public.revoked_sessions`` + ``NOTIFY zivo_session_revoked`` (global logout)
- ``public.turn_progress`` (cross-pod ``/api/progress`` polling)
- ``public.voice_quiz_sessions`` (cross-pod voice quiz state)
- ``NOTIFY zivo_chat_cancel`` (cross-pod active chat turn cancellation)
- ``NOTIFY zivo_warm_evict`` (cross-pod warm Pi worker eviction)
"""
from __future__ import annotations

import logging
import os
import select
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from psycopg.types.json import Jsonb

import history_db

logger = logging.getLogger(__name__)

CHANNEL_SESSION_REVOKED = "zivo_session_revoked"
CHANNEL_CHAT_CANCEL = "zivo_chat_cancel"
CHANNEL_WARM_EVICT = "zivo_warm_evict"

_SCHEMA_LOCK_KEY = 774298399
_READY_URLS: Set[str] = set()
_READY_LOCK = threading.Lock()

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS public.revoked_sessions (
        jti TEXT PRIMARY KEY,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_revoked_sessions_exp ON public.revoked_sessions (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS public.turn_progress (
        tenant_key TEXT PRIMARY KEY,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_turn_progress_exp ON public.turn_progress (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS public.voice_quiz_sessions (
        tenant_key TEXT PRIMARY KEY,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        expires_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_voice_quiz_exp ON public.voice_quiz_sessions (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS public.voice_review_sessions (
        tenant_key TEXT PRIMARY KEY,
        schema_name TEXT NOT NULL,
        review_id TEXT NOT NULL,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_voice_review_exp ON public.voice_review_sessions (expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_voice_review_schema ON public.voice_review_sessions (schema_name)",
    """
    CREATE TABLE IF NOT EXISTS public.shared_events (
        id BIGSERIAL PRIMARY KEY,
        schema_name TEXT NOT NULL,
        name TEXT NOT NULL,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_ts DOUBLE PRECISION NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_shared_events_schema_id ON public.shared_events (schema_name, id)",
    "CREATE INDEX IF NOT EXISTS idx_shared_events_created ON public.shared_events (created_at)",
)


def enabled() -> bool:
    raw = str(os.environ.get("ZIVO_SHARED_STATE") or "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def ensure_tables(force: bool = False) -> None:
    url = history_db.database_url()
    if not force and url in _READY_URLS:
        return
    with _READY_LOCK:
        if not force and url in _READY_URLS:
            return
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_KEY,))
                for stmt in _STATEMENTS:
                    conn.execute(stmt)
        _READY_URLS.add(url)


def reset_cache() -> None:
    with _READY_LOCK:
        _READY_URLS.clear()


def _listen_url() -> str:
    direct = str(os.environ.get("ZIVO_LISTEN_DATABASE_URL") or "").strip()
    return direct if direct else history_db.database_url()


# ---------------------------------------------------------------------------
# Revoked sessions (logout across all pods)
# ---------------------------------------------------------------------------
def revoke_session_jti(jti: str, expires_at_epoch: int) -> None:
    if not jti:
        return
    exp_dt = datetime.fromtimestamp(int(expires_at_epoch), tz=timezone.utc)
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO public.revoked_sessions (jti, expires_at)
                VALUES (%s, %s)
                ON CONFLICT (jti) DO UPDATE SET expires_at = GREATEST(public.revoked_sessions.expires_at, EXCLUDED.expires_at)
                """,
                (str(jti), exp_dt),
            )
            conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL_SESSION_REVOKED, str(jti)))


def is_session_revoked(jti: str) -> bool:
    if not jti:
        return False
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT 1 FROM public.revoked_sessions WHERE jti = %s AND expires_at > now()",
            (str(jti),),
        ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Turn progress (/api/progress across pods)
# ---------------------------------------------------------------------------
def put_progress(tenant_key: str, payload: Dict[str, Any], ttl_sec: float = 600.0) -> None:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO public.turn_progress (tenant_key, payload, updated_at, expires_at)
                VALUES (%s, %s, now(), now() + make_interval(secs => %s))
                ON CONFLICT (tenant_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = now(),
                    expires_at = EXCLUDED.expires_at
                """,
                (str(tenant_key), Jsonb(payload), max(10.0, float(ttl_sec))),
            )


def get_progress(tenant_key: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT payload FROM public.turn_progress WHERE tenant_key = %s AND expires_at > now()",
            (str(tenant_key),),
        ).fetchone()
    if not row:
        return None
    val = row.get("payload")
    return dict(val) if isinstance(val, dict) else None


def delete_progress_prefix(prefix: str) -> int:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if not prefix:
                cur = conn.execute("DELETE FROM public.turn_progress WHERE tenant_key NOT LIKE '%|%'")
            else:
                cur = conn.execute(
                    "DELETE FROM public.turn_progress WHERE starts_with(tenant_key, %s)",
                    (prefix,),
                )
    return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
# Voice quiz sessions (cross-pod)
# ---------------------------------------------------------------------------
def put_voice_quiz(tenant_key: str, payload: Dict[str, Any], ttl_sec: float = 3600.0) -> None:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO public.voice_quiz_sessions (tenant_key, payload, expires_at, updated_at)
                VALUES (%s, %s, now() + make_interval(secs => %s), now())
                ON CONFLICT (tenant_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = now()
                """,
                (str(tenant_key), Jsonb(payload), max(30.0, float(ttl_sec))),
            )


def get_voice_quiz(tenant_key: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT payload FROM public.voice_quiz_sessions WHERE tenant_key = %s AND expires_at > now()",
            (str(tenant_key),),
        ).fetchone()
    if not row:
        return None
    val = row.get("payload")
    return dict(val) if isinstance(val, dict) else None


def delete_voice_quiz(tenant_key: str) -> bool:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            cur = conn.execute(
                "DELETE FROM public.voice_quiz_sessions WHERE tenant_key = %s", (str(tenant_key),)
            )
    return int(cur.rowcount or 0) > 0


def clear_voice_quiz_schema(schema: str) -> int:
    """Delete voice quiz rows owned by ``schema`` (public stores raw keys)."""
    ensure_tables()
    sc = str(schema or "public")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if sc == "public":
                cur = conn.execute(
                    "DELETE FROM public.voice_quiz_sessions WHERE strpos(tenant_key, '|') = 0"
                )
            else:
                cur = conn.execute(
                    "DELETE FROM public.voice_quiz_sessions WHERE starts_with(tenant_key, %s)",
                    (sc + "|",),
                )
    return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
# Voice review sessions (cross-pod)
# ---------------------------------------------------------------------------
def put_voice_review(
    tenant_key: str,
    schema_name: str,
    review_id: str,
    payload: Dict[str, Any],
    ttl_sec: float = 3600.0,
    *,
    updated_ts: Optional[float] = None,
) -> None:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO public.voice_review_sessions (
                    tenant_key, schema_name, review_id, payload, expires_at, updated_at
                )
                VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s), now())
                ON CONFLICT (tenant_key) DO UPDATE SET
                    schema_name = EXCLUDED.schema_name,
                    review_id = EXCLUDED.review_id,
                    payload = EXCLUDED.payload,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = now()
                """,
                (
                    str(tenant_key),
                    str(schema_name),
                    str(review_id),
                    Jsonb(payload),
                    max(30.0, float(ttl_sec)),
                ),
            )


def get_voice_review(tenant_key: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT payload FROM public.voice_review_sessions "
            "WHERE tenant_key = %s AND expires_at > now()",
            (str(tenant_key),),
        ).fetchone()
    if not row:
        return None
    val = row.get("payload")
    return dict(val) if isinstance(val, dict) else None


def delete_voice_review(tenant_key: str) -> bool:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            cur = conn.execute(
                "DELETE FROM public.voice_review_sessions WHERE tenant_key = %s",
                (str(tenant_key),),
            )
    return int(cur.rowcount or 0) > 0


def list_voice_review_keys(prefix: str, limit: int = 256) -> List[tuple[str, float]]:
    """Return (tenant_key, updated_epoch) rows for one schema prefix, oldest first."""
    ensure_tables()
    lim = max(1, min(int(limit or 256), 1000))
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            "SELECT tenant_key, EXTRACT(EPOCH FROM updated_at) AS updated_epoch "
            "FROM public.voice_review_sessions "
            "WHERE starts_with(tenant_key, %s) AND expires_at > now() "
            "ORDER BY updated_at ASC, tenant_key ASC LIMIT %s",
            (str(prefix), lim),
        ).fetchall()
    return [(str(r.get("tenant_key") or ""), float(r.get("updated_epoch") or 0.0)) for r in rows]


def count_voice_review_prefix(prefix: str) -> int:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM public.voice_review_sessions "
            "WHERE starts_with(tenant_key, %s) AND expires_at > now()",
            (str(prefix),),
        ).fetchone()
    return int((row or {}).get("n") or 0)


def clear_voice_review_prefix(prefix: str) -> int:
    """Delete all voice review rows matching ``prefix`` ('' clears every row)."""
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if prefix:
                cur = conn.execute(
                    "DELETE FROM public.voice_review_sessions WHERE starts_with(tenant_key, %s)",
                    (str(prefix),),
                )
            else:
                cur = conn.execute("DELETE FROM public.voice_review_sessions")
    return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
# Shared event log (cross-pod /api/events)
# ---------------------------------------------------------------------------
def append_event(schema_name: str, name: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    ensure_tables()
    sc = str(schema_name or "public").strip() or "public"
    ev_name = str(name or "").strip()[:64] or "event"
    data = payload if isinstance(payload, dict) else {}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO public.shared_events (schema_name, name, payload, created_ts)
                VALUES (%s, %s, %s, EXTRACT(EPOCH FROM clock_timestamp()))
                RETURNING id, name, created_ts, payload, created_at
                """,
                (sc, ev_name, Jsonb(data)),
            ).fetchone()
    ts = float((row or {}).get("created_ts") or 0.0)
    created_at = (row or {}).get("created_at")
    return {
        "id": int((row or {}).get("id") or 0),
        "name": str((row or {}).get("name") or ev_name),
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
        "created_ts": round(ts, 3),
        "data": dict((row or {}).get("payload") or data),
    }


def list_events(
    schema_name: str,
    *,
    since: int = 0,
    names: Optional[Sequence[str]] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    ensure_tables()
    sc = str(schema_name or "public").strip() or "public"
    since_id = max(0, int(since or 0))
    lim = max(1, min(int(limit or 100), 500))
    wanted = [str(n).strip() for n in (names or []) if str(n).strip()]
    clauses = ["schema_name = %s", "id > %s"]
    params: List[Any] = [sc, since_id]
    if wanted:
        clauses.append("name = ANY(%s)")
        params.append(wanted)
    params.append(lim)
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            "SELECT id, name, created_ts, payload, created_at FROM public.shared_events "
            "WHERE " + " AND ".join(clauses) + " ORDER BY id ASC LIMIT %s",
            tuple(params),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        created_at = row.get("created_at")
        out.append({
            "id": int(row.get("id") or 0),
            "name": str(row.get("name") or "event"),
            "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
            "created_ts": round(float(row.get("created_ts") or 0.0), 3),
            "data": dict(row.get("payload") or {}),
        })
    return out


def events_cursor(schema_name: str) -> int:
    ensure_tables()
    sc = str(schema_name or "public").strip() or "public"
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS cursor FROM public.shared_events WHERE schema_name = %s",
            (sc,),
        ).fetchone()
    return int((row or {}).get("cursor") or 0)


def clear_events_schema(schema: str) -> int:
    ensure_tables()
    sc = str(schema or "public")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            cur = conn.execute(
                "DELETE FROM public.shared_events WHERE schema_name = %s",
                (sc,),
            )
    return int(cur.rowcount or 0)


def clear_events_prefix(prefix: str = "") -> int:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if prefix:
                cur = conn.execute(
                    "DELETE FROM public.shared_events WHERE starts_with(schema_name, %s)",
                    (str(prefix),),
                )
            else:
                cur = conn.execute("DELETE FROM public.shared_events")
    return int(cur.rowcount or 0)


# ---------------------------------------------------------------------------
# Cross-pod instant signals via NOTIFY
# ---------------------------------------------------------------------------
def broadcast_chat_cancel(tenant_key: str) -> None:
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL_CHAT_CANCEL, str(tenant_key)))


def broadcast_warm_evict(schema_name: str) -> None:
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL_WARM_EVICT, str(schema_name)))


def prune_expired() -> Dict[str, int]:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            r1 = conn.execute("DELETE FROM public.revoked_sessions WHERE expires_at <= now()")
            r2 = conn.execute("DELETE FROM public.turn_progress WHERE expires_at <= now()")
            r3 = conn.execute("DELETE FROM public.voice_quiz_sessions WHERE expires_at <= now()")
            r4 = conn.execute("DELETE FROM public.voice_review_sessions WHERE expires_at <= now()")
            r5 = conn.execute(
                "DELETE FROM public.shared_events WHERE created_at < now() - make_interval(days => %s)",
                (7,),
            )
    return {
        "revoked_sessions": int(r1.rowcount or 0),
        "turn_progress": int(r2.rowcount or 0),
        "voice_quiz_sessions": int(r3.rowcount or 0),
        "voice_review_sessions": int(r4.rowcount or 0),
        "shared_events": int(r5.rowcount or 0),
    }


class CrossPodListener:
    """Subscribes one web pod to session-revocation, cancel, and warm-evict signals."""

    def __init__(
        self,
        *,
        on_session_revoked: Optional[Callable[[str], None]] = None,
        on_chat_cancel: Optional[Callable[[str], None]] = None,
        on_warm_evict: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._on_revoked = on_session_revoked
        self._on_cancel = on_chat_cancel
        self._on_evict = on_warm_evict
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="zivo-cross-pod-listen", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
        import psycopg

        backoff = 0.5
        conn = None
        try:
            while not self._stop.is_set():
                if conn is None or getattr(conn, "closed", True):
                    try:
                        conn = psycopg.connect(_listen_url(), autocommit=True, connect_timeout=3)
                        conn.execute(f"LISTEN {CHANNEL_SESSION_REVOKED}")
                        conn.execute(f"LISTEN {CHANNEL_CHAT_CANCEL}")
                        conn.execute(f"LISTEN {CHANNEL_WARM_EVICT}")
                        backoff = 0.5
                    except Exception:
                        conn = None
                        self._stop.wait(timeout=backoff)
                        backoff = min(10.0, backoff * 2.0)
                        continue
                try:
                    rlist, _, _ = select.select([conn.fileno()], [], [], 0.5)
                    if rlist:
                        for note in conn.notifies(timeout=0.0):
                            ch = str(getattr(note, "channel", "") or "")
                            pl = str(getattr(note, "payload", "") or "")
                            if ch == CHANNEL_SESSION_REVOKED and self._on_revoked:
                                self._on_revoked(pl)
                            elif ch == CHANNEL_CHAT_CANCEL and self._on_cancel:
                                self._on_cancel(pl)
                            elif ch == CHANNEL_WARM_EVICT and self._on_evict:
                                self._on_evict(pl)
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
