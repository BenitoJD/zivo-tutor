"""Small stdlib connection pool for Zivo's per-tenant PostgreSQL connections.

`history_db._raw_connect(schema)` returns a pooled wrapper whose context manager commits or
rolls back on exit and returns the connection to the pool instead of closing it. Each checkout
resets `search_path` to the validated tenant schema so a pooled connection can never leak one
tenant's tables to another. Set `ZIVO_DB_POOL=0` to fall back to direct connections.
"""
from __future__ import annotations

import atexit
import os
import threading
import time
import weakref

import tenant

_LOCK = threading.Lock()
_COND = threading.Condition(_LOCK)
_IDLE: dict = {}          # (url, schema) -> list[(conn, last_used_monotonic)]
_CHECKED_OUT: dict = {}   # (url, schema) -> int
_STATS = {"created": 0, "reused": 0, "released": 0, "closed_idle": 0, "errors": 0, "waited": 0}


def enabled() -> bool:
    try:
        import flags
        return flags.flag("ZIVO_DB_POOL", True)
    except Exception:
        return str(os.environ.get("ZIVO_DB_POOL", "1")).strip() != "0"


def _max_active() -> int:
    try:
        val = int(str(os.environ.get("ZIVO_DB_POOL_MAX_ACTIVE", "64")).strip() or "64")
    except (TypeError, ValueError):
        val = 64
    return max(1, min(val, 2000))


def _max_wait_sec() -> float:
    try:
        val = float(str(os.environ.get("ZIVO_DB_POOL_WAIT_SEC", "20")).strip() or "20")
    except (TypeError, ValueError):
        val = 20.0
    return max(0.1, min(val, 300.0))


def _max_total_idle() -> int:
    try:
        return max(0, int(os.environ.get("ZIVO_DB_POOL_MAX_IDLE", "12")))
    except (TypeError, ValueError):
        return 12


def _idle_ttl() -> float:
    try:
        return max(10.0, float(os.environ.get("ZIVO_DB_POOL_IDLE_TTL_SEC", "240")))
    except (TypeError, ValueError):
        return 240.0


def _new_conn(url: str, schema: str):
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(url, connect_timeout=3, row_factory=dict_row,
                           options=("-c search_path=%s" % schema))


def _close_quiet(conn) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _drop_dead_idle_locked() -> None:
    now = time.monotonic()
    ttl = _idle_ttl()
    total = 0
    for key in list(_IDLE.keys()):
        keep = []
        for conn, ts in _IDLE[key]:
            if getattr(conn, "closed", False) or (now - ts) > ttl:
                _close_quiet(conn)
                _STATS["closed_idle"] += 1
            else:
                keep.append((conn, ts))
                total += 1
        if keep:
            _IDLE[key] = keep
        else:
            _IDLE.pop(key, None)
    limit = _max_total_idle()
    while total > limit:
        # Close the oldest idle connection across all schemas.
        oldest_key = None
        oldest_idx = -1
        oldest_ts = None
        for key, items in _IDLE.items():
            for idx, (_conn, ts) in enumerate(items):
                if oldest_ts is None or ts < oldest_ts:
                    oldest_key, oldest_idx, oldest_ts = key, idx, ts
        if oldest_key is None:
            break
        conn, _ts = _IDLE[oldest_key].pop(oldest_idx)
        _close_quiet(conn)
        _STATS["closed_idle"] += 1
        total -= 1
        if not _IDLE[oldest_key]:
            _IDLE.pop(oldest_key, None)


class PooledConnection:
    """Context-manager wrapper around a pooled psycopg connection."""

    def __init__(self, pool: "Pool", conn, key):
        self._pool = pool
        self._conn = conn
        self._key = key
        self._released = False
        self._finalizer = weakref.finalize(self, pool._reclaim_slot, key, conn)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release(exc_type is not None)
        return False

    def release(self, failed: bool = False) -> None:
        if self._released:
            return
        self._released = True
        self._finalizer.detach()
        conn = self._conn
        ok = True
        try:
            if getattr(conn, "closed", False):
                ok = False
            else:
                if failed:
                    conn.rollback()
                else:
                    conn.commit()
        except Exception:
            ok = False
            try:
                conn.rollback()
            except Exception:
                ok = False
        self._pool.release(self._key, conn if ok else None)

    def close(self):
        self.release(True)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class Pool:
    def _reclaim_slot(self, key, conn) -> None:
        _close_quiet(conn)
        with _COND:
            n = int(_CHECKED_OUT.get(key) or 0)
            _CHECKED_OUT[key] = max(0, n - 1)
            if not _CHECKED_OUT[key]:
                _CHECKED_OUT.pop(key, None)
            _STATS["errors"] += 1
            _COND.notify_all()

    def acquire(self, url: str, schema: str):
        key = (url, schema)
        conn = None
        cap = _max_active()
        deadline = time.monotonic() + _max_wait_sec()
        # Reserve the active slot under _COND before connecting so concurrent bursts
        # can never overshoot ZIVO_DB_POOL_MAX_ACTIVE.
        while True:
            with _COND:
                if sum(int(v or 0) for v in _CHECKED_OUT.values()) < cap:
                    _CHECKED_OUT[key] = int(_CHECKED_OUT.get(key) or 0) + 1
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("database connection pool is busy; try again shortly")
                _STATS["waited"] += 1
                _COND.wait(timeout=min(0.1, remaining))
        try:
            now = time.monotonic()
            with _COND:
                items = _IDLE.get(key)
                while items:
                    cand, ts = items.pop()
                    if getattr(cand, "closed", False) or (now - ts) > _idle_ttl():
                        _close_quiet(cand)
                        _STATS["closed_idle"] += 1
                        continue
                    conn = cand
                    break
                if not items and key in _IDLE:
                    _IDLE.pop(key, None)
            if conn is not None:
                try:
                    conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
                    conn.commit()
                    with _LOCK:
                        _STATS["reused"] += 1
                except Exception:
                    _close_quiet(conn)
                    conn = None
            if conn is None:
                conn = _new_conn(url, schema)
                with _LOCK:
                    _STATS["created"] += 1
            return PooledConnection(self, conn, key)
        except Exception:
            if conn is not None:
                _close_quiet(conn)
            with _COND:
                n = int(_CHECKED_OUT.get(key) or 0)
                _CHECKED_OUT[key] = max(0, n - 1)
                if not _CHECKED_OUT[key]:
                    _CHECKED_OUT.pop(key, None)
                _STATS["errors"] += 1
                _COND.notify_all()
            raise

    def release(self, key, conn) -> None:
        with _COND:
            n = int(_CHECKED_OUT.get(key) or 0)
            _CHECKED_OUT[key] = max(0, n - 1)
            if not _CHECKED_OUT[key]:
                _CHECKED_OUT.pop(key, None)
            if conn is not None and not getattr(conn, "closed", False):
                try:
                    if getattr(conn, "info", None) and conn.info.transaction_status != 0:
                        conn.rollback()
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
            if conn is not None:
                _IDLE.setdefault(key, []).append((conn, time.monotonic()))
                _STATS["released"] += 1
            else:
                _STATS["errors"] += 1
            _drop_dead_idle_locked()
            _COND.notify_all()


_POOL = Pool()


def connect(url: str, schema: str):
    return _POOL.acquire(url, schema)


def stats() -> dict:
    with _LOCK:
        idle = sum(len(v) for v in _IDLE.values())
        return {
            "enabled": enabled(),
            "idle": idle,
            "checked_out": sum(int(v or 0) for v in _CHECKED_OUT.values()),
            "schemas_idle": len(_IDLE),
            **_STATS,
        }


def close_idle() -> int:
    """Close all idle pooled connections (tests, shutdown)."""
    n = 0
    with _LOCK:
        for key in list(_IDLE.keys()):
            for conn, _ts in _IDLE.pop(key, []):
                _close_quiet(conn)
                n += 1
    return n


atexit.register(close_idle)
