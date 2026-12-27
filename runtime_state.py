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
from typing import Any, Callable, Dict, Optional, Set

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


def delete_voice_quiz(tenant_key: str) -> None:
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("DELETE FROM public.voice_quiz_sessions WHERE tenant_key = %s", (str(tenant_key),))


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
    return {
        "revoked_sessions": int(r1.rowcount or 0),
        "turn_progress": int(r2.rowcount or 0),
        "voice_quiz_sessions": int(r3.rowcount or 0),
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
