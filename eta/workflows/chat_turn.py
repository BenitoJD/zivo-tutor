"""Async ETA chat turn workflow with durable Postgres event log + LISTEN/NOTIFY SSE relay."""
from __future__ import annotations

import os
import re
import select
import threading
import time
import uuid
from typing import Any, Dict, Iterator, List, Optional, Set

from psycopg.types.json import Jsonb

import history_db
import tenant
from eta.context import get_cancel_event, get_current_schema
from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_CHAT_TURN = "zivo.chat.turn"
CHANNEL_CHAT_TURN_EVENT = "zivo_chat_turn_event"
TERMINAL_EVENT_TYPES = frozenset({"done", "error"})

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SCHEMA_LOCK_KEY = 774298377
_READY_URLS: Set[str] = set()
_READY_LOCK = threading.Lock()

_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS public.chat_turn_events (
        id BIGSERIAL PRIMARY KEY,
        turn_id TEXT NOT NULL,
        schema_name TEXT NOT NULL,
        seq INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (turn_id, seq)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_chat_turn_events_turn_seq ON public.chat_turn_events (turn_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_chat_turn_events_created ON public.chat_turn_events (created_at)",
)


def _fix_dashes(text: Any) -> str:
    return _LONG_DASH_RE.sub("-", str(text or ""))


def _listen_url() -> str:
    direct = str(os.environ.get("ZIVO_LISTEN_DATABASE_URL") or "").strip()
    return direct if direct else history_db.database_url()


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


def _serialize_event(row: Dict[str, Any]) -> Dict[str, Any]:
    created = row.get("created_at")
    payload = row.get("payload")
    return {
        "id": int(row["id"]),
        "turn_id": str(row["turn_id"]),
        "schema_name": str(row["schema_name"]),
        "seq": int(row["seq"]),
        "event_type": str(row["event_type"]),
        "payload": dict(payload) if isinstance(payload, dict) else {},
        "created_at": created.isoformat() if hasattr(created, "isoformat") else str(created or ""),
    }


def append_turn_event(
    turn_id: str,
    schema_name: str,
    event_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    conn: Any = None,
) -> Dict[str, Any]:
    tid = str(turn_id or "").strip()
    if not tid or len(tid) > 128:
        raise ValueError("invalid turn_id")
    sc = str(schema_name or "public").strip() or "public"
    if not tenant.valid_schema(sc):
        raise ValueError("invalid schema_name")
    ev_type = str(event_type or "progress").strip()[:64] or "progress"
    data = dict(payload) if isinstance(payload, dict) else {}

    def _write(active: Any) -> Dict[str, Any]:
        active.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"zivo-chat-turn:{tid}",))
        owner = active.execute(
            "SELECT schema_name FROM public.chat_turn_events WHERE turn_id = %s ORDER BY seq ASC LIMIT 1",
            (tid,),
        ).fetchone()
        if owner and str(owner["schema_name"]) != sc:
            raise PermissionError("turn_id belongs to a different tenant")
        row = active.execute(
            """
            INSERT INTO public.chat_turn_events (turn_id, schema_name, seq, event_type, payload)
            VALUES (
                %s,
                %s,
                COALESCE((SELECT MAX(seq) FROM public.chat_turn_events WHERE turn_id = %s), 0) + 1,
                %s,
                %s
            )
            RETURNING id, turn_id, schema_name, seq, event_type, payload, created_at
            """,
            (tid, sc, tid, ev_type, Jsonb(data)),
        ).fetchone()
        active.execute("SELECT pg_notify(%s, %s)", (CHANNEL_CHAT_TURN_EVENT, tid))
        return _serialize_event(row)

    ensure_tables()
    if conn is not None:
        return _write(conn)
    with history_db._raw_connect("public") as active:
        with active.transaction():
            return _write(active)


def turn_exists(turn_id: str, *, schema_name: str) -> bool:
    tid = str(turn_id or "").strip()
    if not tid:
        return False
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        row = conn.execute(
            "SELECT 1 FROM public.chat_turn_events WHERE turn_id = %s AND schema_name = %s LIMIT 1",
            (tid, str(schema_name or "public")),
        ).fetchone()
    return row is not None


def list_turn_events(
    turn_id: str,
    *,
    schema_name: str,
    after_seq: int = 0,
    limit: int = 500,
    conn: Any = None,
) -> List[Dict[str, Any]]:
    tid = str(turn_id or "").strip()
    if not tid:
        return []
    after = max(0, int(after_seq or 0))
    lim = max(1, min(2000, int(limit or 500)))
    ensure_tables()

    def _query(active: Any) -> List[Dict[str, Any]]:
        rows = active.execute(
            """
            SELECT id, turn_id, schema_name, seq, event_type, payload, created_at
            FROM public.chat_turn_events
            WHERE turn_id = %s AND schema_name = %s AND seq > %s
            ORDER BY seq ASC
            LIMIT %s
            """,
            (tid, str(schema_name or "public"), after, lim),
        ).fetchall()
        return [_serialize_event(r) for r in rows]

    if conn is not None:
        return _query(conn)
    with history_db._raw_connect("public") as active:
        return _query(active)


def prune_turn_events(hours: int = 24) -> int:
    keep_hours = max(1, min(int(hours or 24), 24 * 30))
    ensure_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            cur = conn.execute(
                "DELETE FROM public.chat_turn_events WHERE created_at < now() - make_interval(hours => %s)",
                (keep_hours,),
            )
    return int(cur.rowcount or 0)


def stream_turn_events(
    turn_id: str,
    *,
    schema_name: str,
    after_seq: int = 0,
    poll_timeout: float = 15.0,
    max_wait_sec: float = 300.0,
    stop_event: Optional[threading.Event] = None,
) -> Iterator[Optional[Dict[str, Any]]]:
    """Yield durable turn events starting after ``after_seq``, subscribing before replay."""
    import psycopg

    tid = str(turn_id or "").strip()
    sc = str(schema_name or "public")
    cursor = max(0, int(after_seq or 0))
    deadline = time.monotonic() + max(1.0, float(max_wait_sec))
    wait_sec = max(0.05, min(float(poll_timeout), 30.0))

    ensure_tables()
    listen_conn = None
    try:
        try:
            listen_conn = psycopg.connect(_listen_url(), autocommit=True, connect_timeout=3)
            listen_conn.execute(f"LISTEN {CHANNEL_CHAT_TURN_EVENT}")
        except Exception:
            listen_conn = None

        while time.monotonic() < deadline:
            if stop_event is not None and stop_event.is_set():
                return
            rows = list_turn_events(tid, schema_name=sc, after_seq=cursor)
            if rows:
                for ev in rows:
                    cursor = max(cursor, int(ev["seq"]))
                    yield ev
                    if ev["event_type"] in TERMINAL_EVENT_TYPES:
                        return
                continue

            if listen_conn is None or getattr(listen_conn, "closed", True):
                try:
                    listen_conn = psycopg.connect(_listen_url(), autocommit=True, connect_timeout=3)
                    listen_conn.execute(f"LISTEN {CHANNEL_CHAT_TURN_EVENT}")
                except Exception:
                    listen_conn = None
                    time.sleep(min(0.5, wait_sec))
                    yield None
                    continue

            try:
                rlist, _, _ = select.select([listen_conn.fileno()], [], [], wait_sec)
                if rlist:
                    # Drain notifications; DB query on next iteration is the source of truth.
                    list(listen_conn.notifies(timeout=0.0))
                else:
                    yield None
            except Exception:
                try:
                    listen_conn.close()
                except Exception:
                    pass
                listen_conn = None
                yield None
    finally:
        if listen_conn is not None:
            try:
                listen_conn.close()
            except Exception:
                pass


def handle_chat_turn_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run ``tutor_app.H.api_chat`` end-to-end inside ``eta-io`` with full persistence."""
    turn_id = str(payload.get("turn_id") or "").strip()
    session_id = str(payload.get("session_id") or "").strip()
    schema_name = str(payload.get("schema_name") or get_current_schema() or tenant.current_schema() or "public")
    if not turn_id or not session_id:
        raise ValueError("turn_id and session_id are required")
    return _handle_full_chat_turn_io(payload, turn_id=turn_id, session_id=session_id, schema_name=schema_name)


def _handle_full_chat_turn_io(
    payload: Dict[str, Any],
    *,
    turn_id: str,
    session_id: str,
    schema_name: str,
) -> Dict[str, Any]:
    """Run ``tutor_app.H.api_chat`` end-to-end inside ``eta-io`` with full persistence."""
    import tutor_app
    from eta.payload_store import cleanup_staged_audio, load_staged_audio
    from eta.workflows.llm_tasks import EtaHandlerProxy

    chat_data, audio_key = load_staged_audio(dict(payload.get("chat_data") or {}))
    if session_id and not chat_data.get("session_id"):
        chat_data["session_id"] = session_id
    if turn_id and not chat_data.get("turn_id"):
        chat_data["turn_id"] = turn_id
    chat_data["stream"] = True
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    sent_terminal = {"done": False}

    def _emit(ev_type: str, ev_payload: Dict[str, Any]) -> None:
        if ev_type in TERMINAL_EVENT_TYPES:
            sent_terminal["done"] = True
        append_turn_event(turn_id, schema_name, ev_type, ev_payload)

    proxy = EtaHandlerProxy(path="/api/chat", user=user, on_sse_event=_emit, quota_precharged=True)
    try:
        tutor_app.H.api_chat(proxy, chat_data)
    except Exception as exc:
        err_msg = _fix_dashes(str(exc))[:400]
        if not sent_terminal["done"]:
            try:
                append_turn_event(
                    turn_id,
                    schema_name,
                    "error",
                    {"turn_id": turn_id, "session_id": session_id, "status": 500, "error": err_msg},
                )
            except Exception:
                pass
        raise
    finally:
        cleanup_staged_audio(audio_key)

    if not sent_terminal["done"]:
        body = proxy.body if isinstance(proxy.body, dict) else {"ok": 200 <= proxy.status < 300}
        ev_type = "done" if 200 <= proxy.status < 300 else "error"
        append_turn_event(turn_id, schema_name, ev_type, body)
    return {
        "ok": 200 <= proxy.status < 300,
        "status": proxy.status,
        "turn_id": turn_id,
        "session_id": session_id,
        "response": proxy.body if isinstance(proxy.body, dict) else None,
    }


def cancel_chat_turn_job(
    turn_id: str,
    *,
    schema_name: Optional[str] = None,
) -> Optional[EtaJob]:
    """Cancel the active standalone ETA chat-turn job for ``turn_id`` if present."""
    from eta.db import eta_connect
    from eta.executions import cancel_job

    tid = str(turn_id or "").strip()
    if not tid:
        return None
    sc = str(schema_name or tenant.current_schema() or "public").strip() or "public"
    if not tenant.valid_schema(sc):
        sc = "public"
    with eta_connect() as conn:
        row = conn.execute(
            "SELECT id FROM public.eta_jobs "
            "WHERE schema_name = %s AND name = %s AND dedupe_key = %s "
            "AND status IN ('queued', 'running') LIMIT 1",
            (sc, NODE_CHAT_TURN, f"chat:{tid}"),
        ).fetchone()
    if not row or row.get("id") is None:
        return None
    job = cancel_job(uuid.UUID(str(row["id"])), schema_name=sc)
    if job is not None and job.status.value == "cancelled":
        try:
            existing = list_turn_events(tid, schema_name=sc, after_seq=0, limit=1000)
            if not any(ev.get("event_type") in TERMINAL_EVENT_TYPES for ev in existing):
                append_turn_event(
                    tid, sc, "done",
                    {"ok": True, "cancelled": True, "turn_id": tid, "session_id": str(row.get("session_id") or "")},
                )
        except Exception:
            pass
    return job



def submit_chat_turn_job(
    *,
    session_id: str,
    text: str = "",
    turn_id: Optional[str] = None,
    thinking: str = "max",
    web_research: Optional[bool] = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
    chat_data: Optional[Dict[str, Any]] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> tuple[str, EtaJob]:
    import eta.handlers  # noqa: F401

    raw_data = dict(chat_data or {})
    sid = str(session_id or raw_data.get("session_id") or "").strip()
    msg = _fix_dashes(text or raw_data.get("text") or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    if not msg and not raw_data.get("audio_b64") and not raw_data.get("audio_object_key") and not raw_data.get("regenerate") and not raw_data.get("attachments"):
        raise ValueError("text or audio is required")
    if msg and len(msg) > 40000:
        raise ValueError("text is too long")
    tid = str(turn_id or raw_data.get("turn_id") or "").strip() or uuid.uuid4().hex
    if len(tid) > 128:
        raise ValueError("turn_id is too long")
    sc = str(schema_name or tenant.current_schema() or "public")
    if not tenant.valid_schema(sc):
        sc = "public"

    append_turn_event(
        tid,
        sc,
        "queued",
        {"turn_id": tid, "session_id": sid, "status": "queued"},
    )
    raw_data["session_id"] = sid
    raw_data["turn_id"] = tid
    if msg and not raw_data.get("text"):
        raw_data["text"] = msg
    job_payload: Dict[str, Any] = {
        "turn_id": tid,
        "session_id": sid,
        "text": msg,
        "thinking": str(thinking or "max").strip() or "max",
        "web_research": None if web_research is None else bool(web_research),
        "schema_name": sc,
        "chat_data": raw_data,
        "user": dict(user) if isinstance(user, dict) else None,
    }
    job = submit_job(
        name=NODE_CHAT_TURN,
        payload=job_payload,
        schema_name=sc,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
        dedupe_key=f"chat:{tid}",
    )
    return tid, job
