"""Database connection and LISTEN/NOTIFY helpers for the ETA engine."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

import history_db

NOTIFY_CHANNEL = "eta_job_queue"


def database_url() -> str:
    return history_db.database_url()


def listen_database_url() -> str:
    """Direct Postgres URL for LISTEN/NOTIFY (bypasses PgBouncer/CNPG Pooler)."""
    direct = str(os.environ.get("ZIVO_LISTEN_DATABASE_URL") or "").strip()
    return direct if direct else history_db.database_url()


@contextmanager
def eta_connect() -> Iterator[Any]:
    """Pooled connection anchored on ``public`` where ETA tables live."""
    with history_db._raw_connect("public") as conn:
        yield conn


@contextmanager
def eta_session(conn: Any = None) -> Iterator[Any]:
    if conn is not None:
        yield conn
        return
    with eta_connect() as owned:
        yield owned


def notify_workload(conn: Any, workload: str) -> None:
    """Push-wake listening ETA workers for ``workload`` (best-effort)."""
    wl = str(workload or "io").strip().lower()
    if wl not in ("io", "cpu"):
        wl = "io"
    try:
        conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, wl))
    except Exception:
        pass
