#!/usr/bin/env python3
"""Durable bounded in-process job runner over each tenant's ``jobs`` table.

Public API (callable from feature modules and tutor_app):

    register_handler(kind, fn)   fn(schema, payload, ctx) -> result dict
    unregister_handler(kind)
    has_handler(kind)
    submit(schema, kind, payload, *, session_id=None, message_id=None,
           dedupe_key=None, priority=0, deadline_sec=None, max_attempts=1,
           start=True) -> public job dict
    get(schema, job_id) -> public job dict or None
    cancel(schema, job_id) -> public job dict or None
    list(schema, kind=None, status=None, limit=50) -> list of public job dicts
    reconcile_on_startup() -> {"ok": True, "failed": n, "schemas": {...}}
    wake()                        ensure workers exist and wake them

Handler context ``ctx`` exposes ``update_progress(percent)``, ``cancel_event``
(threading.Event), ``job_id``, ``deadline_at`` (aware datetime or None),
``kind``, ``schema``, ``attempts`` and ``max_attempts``.

Environment knobs (read lazily so tests and operators can override):
    ZIVO_PI_MAX_CONCURRENT        worker threads / global concurrent jobs (4)
    ZIVO_PI_MAX_PER_TENANT        running jobs per tenant schema (2)
    ZIVO_JOB_PENDING_MAX_TENANT   pending rows per tenant (25)
    ZIVO_JOB_PENDING_MAX_GLOBAL   pending rows across all tenants (500)
    ZIVO_JOB_POLL_INTERVAL        idle poll seconds (0.5)
    ZIVO_JOB_DIAGRAM_TIMEOUT      diagram deadline seconds (900)
    ZIVO_JOB_STUDIO_TIMEOUT       studio/notes deadline seconds (300)
    ZIVO_JOB_PREGEN_TIMEOUT       pregen hint deadline seconds (60)
    ZIVO_JOB_AUDIO_TIMEOUT        audio job deadline seconds (900)
    ZIVO_JOB_MCQ_TIMEOUT          bulk MCQ job deadline seconds (1800)
    ZIVO_JOB_MAX_RESUMES          resumable job restart requeue cap (5)
    ZIVO_JOB_LEASE_SEC            worker lease heartbeat window (120)
    ZIVO_JOB_TIMEOUT_GRACE        extra seconds before an uncooperative handler
                                  is abandoned and marked failed/cancelled (2.0)
    ZIVO_ROLE=web                 disable local job workers (run ETA workers)
    ZIVO_RUN_JOB_WORKERS=0        same as web role for the local process

Design notes:
- Threads are daemon threads started lazily on the first submit/get (or wake).
  Importing this module never starts a thread.
- Exactly ``ZIVO_PI_MAX_CONCURRENT`` worker threads exist; each claims at most
  one job at a time, so the global running cap equals the worker count. Claims
  are serialized by a lock, pick schemas round-robin (fairness), and respect
  the per-tenant running cap. Each claim uses ``FOR UPDATE SKIP LOCKED``.
- Handlers run in a dedicated child thread so a handler that ignores
  ``ctx.cancel_event`` can still be timed out (abandoned) after the deadline
  plus grace; its late result is discarded and never overwrites terminal state.
- Cancel signals are local (``threading.Event`` keyed by schema + job id);
  a lightweight DB poll also notices ``cancel_requested`` written by another
  process or test.
- For tests: ``pause_for_tests()`` / ``resume_for_tests()`` gate claims and
  lazy start; ``reset_for_tests()`` stops workers, clears handlers and caches,
  and leaves the DB rows untouched.
"""
from __future__ import annotations

import builtins
import copy
import json
import math
import os
import select
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import history_db
import tenant

try:  # psycopg is a runtime dependency; keep import defensive for tooling.
    from psycopg import sql as _pg_sql
except Exception:  # pragma: no cover
    _pg_sql = None

BOOT_ID = uuid.uuid4().hex

ALLOWED_KINDS = (
    "diagram",
    "notes_generate",
    "diagram_studio_generate",
    "diagram_studio_refine",
    "pregen_hint",
    "audio_ingest",
    "audio_lesson",
    "mcq_generate",
    "audiobook_build",
    "quiz_pack_generate",
    "mnemonic_weave",
)
ALLOWED_STATUSES = ("pending", "running", "ready", "failed", "cancelled")
TERMINAL_STATUSES = ("ready", "failed", "cancelled")
RESUMABLE_KINDS = ("mcq_generate", "audiobook_build", "audio_lesson")

LANES = ("fast", "media", "bulk")
KIND_LANE = {
    "diagram": "fast",
    "diagram_studio_generate": "fast",
    "diagram_studio_refine": "fast",
    "notes_generate": "fast",
    "pregen_hint": "fast",
    "quiz_pack_generate": "fast",
    "mnemonic_weave": "fast",
    "audio_ingest": "media",
    "audio_lesson": "media",
    "audiobook_build": "media",
    "mcq_generate": "bulk",
}
NOTIFY_CHANNEL = "zivo_job_queue"

# Default queue priority by kind (higher runs first). Callers may pass an
# explicit non-zero priority to override.
DEFAULT_PRIORITY = {
    "diagram_studio_generate": 20,
    "diagram_studio_refine": 20,
    "diagram": 10,
    "notes_generate": 10,
    "quiz_pack_generate": 10,
    "mnemonic_weave": 10,
    "audio_ingest": 5,
    "audio_lesson": 5,
    "audiobook_build": 5,
    "pregen_hint": 0,
    "mcq_generate": -10,
}

PAYLOAD_MAX_BYTES = 512 * 1024
RESULT_MAX_BYTES = 256 * 1024
ERROR_MAX_CHARS = 300
MAX_DEADLINE_SEC = 7 * 24 * 3600.0

ACTIVE_POLL_TTL = 1.0
TERMINAL_POLL_TTL = 10.0
POLL_CACHE_MAX = 2048

# ---------------------------------------------------------------------------
# Module state
# ---------------------------------------------------------------------------
_lock = threading.RLock()
_claim_lock = threading.Lock()
_cond = threading.Condition()
_submit_lock = threading.Lock()

_HANDLERS: Dict[str, Callable[..., Any]] = {}
_HANDLERS_LOCK = threading.Lock()


class JobFailed(RuntimeError):
    """Handler-raised failure that may carry a bounded public result payload."""

    def __init__(self, message: Any = "job failed", *, result: Optional[Dict[str, Any]] = None):
        super().__init__(str(message or "job failed"))
        self.result = result if isinstance(result, dict) else None

_workers: List[threading.Thread] = []
_listener_thread: Optional[threading.Thread] = None
_listen_healthy = False
_active_jobs = 0
_stop_event: Optional[threading.Event] = None
_paused = False
_reconciled_once = False
_wake_seq = 0
_last_schema: Optional[str] = None
_discovery_cache = {"schemas_at": 0.0, "schemas": [], "pending_at": 0.0, "pending": []}


def _invalidate_discovery_cache() -> None:
    _discovery_cache["schemas_at"] = 0.0
    _discovery_cache["pending_at"] = 0.0

# (schema, job_id) -> {"event": Event, "cancel": bool}
_cancel_signals: Dict[Tuple[str, str], Dict[str, Any]] = {}

# (schema, job_id) -> (expires_monotonic, public_job_dict)
_POLL_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(val):
        return float(default)
    return max(minimum, min(maximum, val))


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        val = int(float(raw))
    except (TypeError, ValueError):
        return int(default)
    return max(minimum, min(maximum, val))


def _max_concurrent() -> int:
    return _env_int("ZIVO_PI_MAX_CONCURRENT", 4, 1, 16)


def _max_per_tenant() -> int:
    return _env_int("ZIVO_PI_MAX_PER_TENANT", 2, 1, 16)


def _pending_max_tenant() -> int:
    return _env_int("ZIVO_JOB_PENDING_MAX_TENANT", 25, 0, 10000)


def _pending_max_global() -> int:
    return _env_int("ZIVO_JOB_PENDING_MAX_GLOBAL", 500, 0, 100000)


def _poll_interval() -> float:
    return _env_float("ZIVO_JOB_POLL_INTERVAL", 0.5, 0.01, 30.0)


def _timeout_grace() -> float:
    return _env_float("ZIVO_JOB_TIMEOUT_GRACE", 2.0, 0.0, 120.0)


def _shutdown_grace() -> float:
    return _env_float("ZIVO_JOB_SHUTDOWN_GRACE", 15.0, 0.05, 120.0)


def _cancel_poll_interval() -> float:
    base = _poll_interval()
    if base < 0.25:
        return max(0.02, base)
    return _env_float("ZIVO_JOB_CANCEL_POLL_INTERVAL", 1.0, 0.05, 10.0)


def _retry_backoff_base() -> float:
    return _env_float("ZIVO_JOB_RETRY_BACKOFF_SEC", 5.0, 0.05, 120.0)


def _listen_enabled() -> bool:
    raw = str(os.environ.get("ZIVO_JOB_LISTEN", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def _idle_fallback_interval() -> float:
    return _env_float("ZIVO_JOB_IDLE_FALLBACK_SEC", 5.0, 0.05, 60.0)


def lane_for_kind(kind: str) -> str:
    return KIND_LANE.get(str(kind or ""), "fast")


def worker_topology() -> Dict[str, Any]:
    """Resolve worker pool layout: dedicated lanes or unified backwards-compatible pool."""
    raw_lanes = str(os.environ.get("ZIVO_WORKER_LANES") or "").strip().lower()
    if not raw_lanes:
        n = _max_concurrent()
        return {"mode": "unified", "lanes": builtins.list(LANES), "counts": {"all": n}, "concurrency": n}
    if raw_lanes == "all":
        selected = builtins.list(LANES)
    else:
        selected = [x.strip() for x in raw_lanes.split(",") if x.strip() in LANES]
        if not selected:
            selected = builtins.list(LANES)
    counts: Dict[str, int] = {}
    for lane in selected:
        env_name = "ZIVO_WORKER_%s_CONCURRENCY" % lane.upper()
        counts[lane] = _env_int(env_name, 2, 1, 16)
    return {
        "mode": "lanes",
        "lanes": selected,
        "counts": counts,
        "concurrency": sum(counts.values()),
    }


def _default_timeout(kind: str) -> float:
    if kind == "diagram":
        return _env_float("ZIVO_JOB_DIAGRAM_TIMEOUT", 900.0, 0.05, 86400.0)
    if kind == "pregen_hint":
        return _env_float("ZIVO_JOB_PREGEN_TIMEOUT", 60.0, 0.05, 86400.0)
    if kind in ("audio_ingest", "audio_lesson"):
        return _env_float("ZIVO_JOB_AUDIO_TIMEOUT", 900.0, 0.05, 86400.0)
    if kind == "audiobook_build":
        return _env_float("ZIVO_JOB_AUDIOBOOK_TIMEOUT", 7200.0, 0.05, 604800.0)
    if kind == "mcq_generate":
        return _env_float("ZIVO_JOB_MCQ_TIMEOUT", 1800.0, 0.05, 86400.0)
    return _env_float("ZIVO_JOB_STUDIO_TIMEOUT", 300.0, 0.05, 86400.0)


def _lease_seconds() -> float:
    return _env_float("ZIVO_JOB_LEASE_SEC", 120.0, 5.0, 3600.0)


def _max_resumes() -> int:
    return _env_int("ZIVO_JOB_MAX_RESUMES", 5, 0, 100)


def workers_enabled() -> bool:
    """False for web-only / ETA-worker processes in a split deployment."""
    role = str(os.environ.get("ZIVO_ROLE") or "").strip().lower()
    if role in ("web", "api", "worker-cpu", "worker-io", "scheduler"):
        return False
    raw = str(os.environ.get("ZIVO_RUN_JOB_WORKERS") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def eta_dispatch_enabled() -> bool:
    """ETA CPU/IO pools are the single dispatch target."""
    return True


def _valid_schema(schema: Any) -> str:
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema")
    return str(schema)


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _public_job(row: Dict[str, Any]) -> Dict[str, Any]:
    """Flat public job shape; never includes payload."""
    result = row.get("result")
    if isinstance(result, (dict, builtins.list)):
        result = copy.deepcopy(result)
    return {
        "id": str(row.get("id") or ""),
        "kind": row.get("kind"),
        "status": row.get("status"),
        "priority": int(row.get("priority") or 0),
        "progress": int(row.get("progress") or 0),
        "result": result,
        "error": str(row.get("error") or ""),
        "stage": str(row.get("stage") or ""),
        "detail": row.get("detail") if isinstance(row.get("detail"), dict) else {},
        "cancel_requested": bool(row.get("cancel_requested")),
        "attempts": int(row.get("attempts") or 0),
        "max_attempts": int(row.get("max_attempts") or 1),
        "resume_count": int(row.get("resume_count") or 0),
        "owner_boot": str(row.get("owner_boot") or ""),
        "session_id": row.get("session_id"),
        "message_id": int(row["message_id"]) if row.get("message_id") is not None else None,
        "dedupe_key": row.get("dedupe_key"),
        "deadline_at": _iso(row.get("deadline_at")),
        "created_at": _iso(row.get("created_at")),
        "started_at": _iso(row.get("started_at")),
        "finished_at": _iso(row.get("finished_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


_PUBLIC_COLS = (
    "id, kind, status, priority, progress, result, error, stage, detail, cancel_requested, "
    "attempts, max_attempts, resume_count, owner_boot, session_id, message_id, dedupe_key, "
    "deadline_at, created_at, started_at, finished_at, updated_at"
)


def _jsonb_literal(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, allow_nan=False, separators=(",", ":"), ensure_ascii=False)


_QUEUE_READY = set()
_QUEUE_LOCK = threading.Lock()


def _ensure_queue() -> None:
    """Ensure the shared cross-tenant queue table exists (idempotent, once per database)."""
    url = history_db.database_url()
    if url in _QUEUE_READY:
        return
    with _QUEUE_LOCK:
        if url in _QUEUE_READY:
            return
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS public.job_queue ("
                    "job_id TEXT PRIMARY KEY, schema_name TEXT NOT NULL, kind TEXT NOT NULL, "
                    "status TEXT NOT NULL DEFAULT 'pending', priority SMALLINT NOT NULL DEFAULT 0, "
                    "lane TEXT NOT NULL DEFAULT 'fast', available_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "lease_owner TEXT NOT NULL DEFAULT '', lease_expires_at TIMESTAMPTZ, "
                    "payload JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                conn.execute(
                    "ALTER TABLE public.job_queue ADD COLUMN IF NOT EXISTS lane TEXT NOT NULL DEFAULT 'fast'"
                )
                conn.execute(
                    "ALTER TABLE public.job_queue ADD COLUMN IF NOT EXISTS available_at TIMESTAMPTZ NOT NULL DEFAULT now()"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_job_queue_pending ON public.job_queue "
                    "(status, priority DESC, created_at ASC, job_id ASC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_job_queue_pending_active ON public.job_queue "
                    "(priority DESC, created_at ASC, job_id ASC) WHERE status = 'pending'"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_job_queue_lane_claim ON public.job_queue "
                    "(lane, priority DESC, available_at ASC, created_at ASC, job_id ASC) WHERE status = 'pending'"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_job_queue_lease ON public.job_queue (status, lease_expires_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_job_queue_terminal_updated ON public.job_queue "
                    "(updated_at) WHERE status IN ('ready', 'failed', 'cancelled')"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS public.worker_heartbeats ("
                    "worker_id TEXT PRIMARY KEY, hostname TEXT NOT NULL DEFAULT '', "
                    "pid INTEGER NOT NULL DEFAULT 0, lanes TEXT NOT NULL DEFAULT 'all', "
                    "concurrency INTEGER NOT NULL DEFAULT 0, active_jobs INTEGER NOT NULL DEFAULT 0, "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_worker_heartbeats_updated "
                    "ON public.worker_heartbeats (updated_at)"
                )
        _QUEUE_READY.add(url)


def _notify_queue(conn: Any, lane: str = "fast") -> None:
    try:
        conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, str(lane or "fast")))
    except Exception:
        pass


def upsert_worker_heartbeat(worker_id: str, *, lanes: str = "all", concurrency: int = 0) -> None:
    try:
        _ensure_queue()
        with _lock:
            active = int(_active_jobs)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO public.worker_heartbeats "
                    "(worker_id, hostname, pid, lanes, concurrency, active_jobs, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, now()) "
                    "ON CONFLICT (worker_id) DO UPDATE SET "
                    "hostname = EXCLUDED.hostname, pid = EXCLUDED.pid, lanes = EXCLUDED.lanes, "
                    "concurrency = EXCLUDED.concurrency, active_jobs = EXCLUDED.active_jobs, "
                    "updated_at = now()",
                    (str(worker_id)[:120], socket.gethostname()[:120], int(os.getpid()),
                     str(lanes or "all")[:60], int(concurrency), active),
                )
    except Exception:
        pass


def remove_worker_heartbeat(worker_id: str) -> None:
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM public.worker_heartbeats WHERE worker_id = %s", (str(worker_id)[:120],))
    except Exception:
        pass


def prune_stale_workers(max_age_sec: int = 120) -> int:
    ttl = max(15, int(max_age_sec or 120))
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                cur = conn.execute(
                    "DELETE FROM public.worker_heartbeats "
                    "WHERE updated_at < now() - make_interval(secs => %s)",
                    (ttl,),
                )
                return int(cur.rowcount or 0)
    except Exception:
        return 0


def fleet_stats(max_worker_age_sec: int = 60) -> Dict[str, Any]:
    """Queue depth by lane plus live worker fleet counts (no tenant data exposed)."""
    out: Dict[str, Any] = {
        "pending": 0,
        "running": 0,
        "expired_leases": 0,
        "by_lane": {},
        "active_workers": 0,
        "total_concurrency": 0,
        "active_jobs": 0,
    }
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            qrow = conn.execute(
                "SELECT "
                "count(*) FILTER (WHERE status = 'pending') AS pending, "
                "count(*) FILTER (WHERE status = 'running') AS running, "
                "count(*) FILTER (WHERE status = 'running' AND lease_expires_at IS NOT NULL "
                "AND lease_expires_at <= now()) AS expired_leases "
                "FROM public.job_queue"
            ).fetchone()
            out["pending"] = int((qrow or {}).get("pending") or 0)
            out["running"] = int((qrow or {}).get("running") or 0)
            out["expired_leases"] = int((qrow or {}).get("expired_leases") or 0)
            lrows = conn.execute(
                "SELECT lane, "
                "count(*) FILTER (WHERE status = 'pending') AS pending, "
                "count(*) FILTER (WHERE status = 'running') AS running "
                "FROM public.job_queue WHERE status IN ('pending', 'running') GROUP BY lane"
            ).fetchall()
            out["by_lane"] = {
                str(r["lane"]): {"pending": int(r["pending"] or 0), "running": int(r["running"] or 0)}
                for r in lrows
            }
            wrow = conn.execute(
                "SELECT count(*) AS workers, COALESCE(sum(concurrency), 0) AS cap, "
                "COALESCE(sum(active_jobs), 0) AS active "
                "FROM public.worker_heartbeats "
                "WHERE updated_at >= now() - make_interval(secs => %s)",
                (max(15, int(max_worker_age_sec or 60)),),
            ).fetchone()
            out["active_workers"] = int((wrow or {}).get("workers") or 0)
            out["total_concurrency"] = int((wrow or {}).get("cap") or 0)
            out["active_jobs"] = int((wrow or {}).get("active") or 0)
    except Exception:
        pass
    return out


def _queue_update(job_id: str, status: str, *, lease_owner: str = "",
                  lease_seconds: Optional[float] = None) -> None:
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if lease_seconds is not None:
                    conn.execute(
                        "UPDATE public.job_queue SET status = %s, lease_owner = %s, "
                        "lease_expires_at = now() + make_interval(secs => %s), updated_at = now() "
                        "WHERE job_id = %s",
                        (status, lease_owner, float(lease_seconds), job_id),
                    )
                else:
                    conn.execute(
                        "UPDATE public.job_queue SET status = %s, lease_owner = '', lease_expires_at = NULL, "
                        "updated_at = now() WHERE job_id = %s",
                        (status, job_id),
                    )
    except Exception as exc:
        print("[jobs] queue update failed job=%s: %r" % (job_id, exc), flush=True)


def _invalidate(schema: str, job_id: str) -> None:
    with _lock:
        _POLL_CACHE.pop((schema, job_id), None)


def _cache_put_locked(key: Tuple[str, str], expires: float, job: Dict[str, Any]) -> None:
    _POLL_CACHE.pop(key, None)
    _POLL_CACHE[key] = (expires, job)
    while len(_POLL_CACHE) > POLL_CACHE_MAX:
        oldest = next(iter(_POLL_CACHE))
        _POLL_CACHE.pop(oldest, None)


def _wake_all() -> None:
    global _wake_seq
    with _cond:
        _wake_seq += 1
        _cond.notify_all()


# ---------------------------------------------------------------------------
# Handler registry
# ---------------------------------------------------------------------------
def register_handler(kind: str, fn: Callable[..., Any]) -> None:
    if kind not in ALLOWED_KINDS:
        raise ValueError("unknown job kind")
    if not callable(fn):
        raise ValueError("handler must be callable")
    with _HANDLERS_LOCK:
        _HANDLERS[str(kind)] = fn


def unregister_handler(kind: str) -> None:
    with _HANDLERS_LOCK:
        _HANDLERS.pop(str(kind), None)


def has_handler(kind: str) -> bool:
    with _HANDLERS_LOCK:
        return callable(_HANDLERS.get(str(kind)))


def _registered_kinds() -> List[str]:
    with _HANDLERS_LOCK:
        return [k for k, fn in _HANDLERS.items() if callable(fn)]


def _get_handler(kind: str) -> Optional[Callable[..., Any]]:
    with _HANDLERS_LOCK:
        fn = _HANDLERS.get(str(kind))
    return fn if callable(fn) else None


# ---------------------------------------------------------------------------
# Schema discovery and counters
# ---------------------------------------------------------------------------
def _all_job_schemas() -> List[str]:
    """Schemas that currently have a ``jobs`` table: public, auth tenants, u_*."""
    now = time.monotonic()
    if _discovery_cache["schemas_at"] > now:
        return builtins.list(_discovery_cache["schemas"])
    try:
        with history_db._raw_connect("public") as conn:
            auth_schemas = set()
            has_auth = conn.execute("SELECT to_regclass('public.auth_users') AS t").fetchone()
            if has_auth and has_auth.get("t"):
                rows = conn.execute("SELECT DISTINCT user_schema FROM public.auth_users").fetchall()
                for r in rows:
                    sc = r.get("user_schema")
                    if tenant.valid_schema(sc):
                        auth_schemas.add(str(sc))
            rows = conn.execute(
                "SELECT n.nspname AS schema_name FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relname = 'jobs' AND c.relkind = 'r'"
            ).fetchall()
    except Exception:
        return []
    names = set()
    for r in rows:
        sc = r.get("schema_name")
        if not isinstance(sc, str) or not tenant.valid_schema(sc):
            continue
        if sc.startswith("pg_"):
            continue
        if sc == "public" or sc.startswith("u_") or sc in auth_schemas:
            names.add(sc)
    result = sorted(names)
    _discovery_cache["schemas"] = result
    _discovery_cache["schemas_at"] = now + 5.0
    return builtins.list(result)


def _count_pending_all(conn: Any) -> int:
    """O(1) pending count from ``public.job_queue`` with schema-scan fallback."""
    try:
        row = conn.execute("SELECT count(*) AS n FROM public.job_queue WHERE status = 'pending'").fetchone()
        return int((row or {}).get("n") or 0)
    except Exception:
        pass
    if _pg_sql is None:
        return 0
    total = 0
    for sc in _all_job_schemas():
        try:
            with conn.transaction():
                row = conn.execute(
                    _pg_sql.SQL("SELECT count(*) AS n FROM {}.jobs WHERE status = %s").format(_pg_sql.Identifier(sc)),
                    ("pending",),
                ).fetchone()
            total += int((row or {}).get("n") or 0)
        except Exception:
            continue
    return total


def pending_stats() -> Dict[str, int]:
    """Cheap global queue counters from ``public.job_queue`` for readiness and metrics."""
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT "
                "count(*) FILTER (WHERE status = 'pending') AS pending, "
                "count(*) FILTER (WHERE status = 'running') AS running, "
                "count(*) FILTER (WHERE status = 'running' AND lease_expires_at IS NOT NULL "
                "AND lease_expires_at <= now()) AS expired_leases "
                "FROM public.job_queue"
            ).fetchone()
        return {
            "pending": int((row or {}).get("pending") or 0),
            "running": int((row or {}).get("running") or 0),
            "expired_leases": int((row or {}).get("expired_leases") or 0),
        }
    except Exception:
        return {"pending": 0, "running": 0, "expired_leases": 0}


def prune_completed_queue(days: int = 14) -> int:
    """Delete terminal rows older than ``days`` from ``public.job_queue``."""
    keep_days = max(1, min(int(days or 14), 365))
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                cur = conn.execute(
                    "DELETE FROM public.job_queue "
                    "WHERE status IN ('ready', 'failed', 'cancelled') "
                    "AND updated_at < now() - make_interval(days => %s)",
                    (keep_days,),
                )
                return int(cur.rowcount or 0)
    except Exception as exc:
        print("[jobs] queue prune failed: %r" % (exc,), flush=True)
        return 0


def _pending_schemas() -> List[str]:
    now = time.monotonic()
    if _discovery_cache["pending_at"] > now:
        return builtins.list(_discovery_cache["pending"])
    names = _all_job_schemas()
    if not names:
        return []
    if _pg_sql is None:
        return []
    out: List[str] = []
    try:
        with history_db._raw_connect("public") as conn:
            for sc in names:
                try:
                    with conn.transaction():
                        row = conn.execute(
                            _pg_sql.SQL("SELECT count(*) AS n FROM {}.jobs WHERE status = %s").format(_pg_sql.Identifier(sc)),
                            ("pending",),
                        ).fetchone()
                    if int((row or {}).get("n") or 0) > 0:
                        out.append(sc)
                except Exception:
                    continue
    except Exception:
        return []
    _discovery_cache["pending"] = out
    _discovery_cache["pending_at"] = now + 1.0
    return builtins.list(out)


def _rr_schemas(schemas: List[str]) -> List[str]:
    names = sorted(set(schemas))
    with _lock:
        last = _last_schema
    if last in names:
        idx = names.index(last)
        return names[idx + 1:] + names[:idx + 1]
    return names


# ---------------------------------------------------------------------------
# Job context
# ---------------------------------------------------------------------------
class JobContext:
    def __init__(self, schema: str, job_id: str, kind: str, cancel_event: threading.Event,
                 deadline_at: Optional[datetime], attempts: int, max_attempts: int,
                 dedupe_key: str = "", shutdown_event: Optional[threading.Event] = None):
        self.schema = schema
        self.job_id = job_id
        self.kind = kind
        self.cancel_event = cancel_event
        self.shutdown_event = shutdown_event if shutdown_event is not None else threading.Event()
        self.deadline_at = deadline_at
        self.attempts = attempts
        self.max_attempts = max_attempts
        self.dedupe_key = str(dedupe_key or "")
        self.progress = 0
        self.timed_out = False

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    @property
    def shutting_down(self) -> bool:
        return self.shutdown_event.is_set()

    @property
    def deadline_epoch(self) -> Optional[float]:
        if self.deadline_at is None:
            return None
        dt = self.deadline_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()

    def update_progress(self, percent: Any, *, stage: Optional[str] = None,
                        detail: Optional[Dict[str, Any]] = None) -> int:
        if isinstance(percent, bool):
            raise ValueError("progress must be a number")
        try:
            value = int(round(float(percent)))
        except (TypeError, ValueError):
            raise ValueError("progress must be a number")
        value = max(0, min(100, value))
        stage_s = None
        detail_text = None
        if stage is not None:
            stage_s = " ".join(str(stage).split())[:80]
        if detail is not None:
            if not isinstance(detail, dict):
                raise ValueError("detail must be an object")
            try:
                detail_text = _jsonb_literal(detail)
            except (TypeError, ValueError):
                raise ValueError("detail must be JSON serializable")
            if detail_text is None or len(detail_text.encode("utf-8")) > 16384:
                raise ValueError("detail too large")
        timeout_sec = _default_timeout(self.kind)
        tokens = tenant.activate(self.schema, None)
        try:
            with history_db._raw_connect(self.schema) as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE jobs SET progress = %s, "
                        "stage = COALESCE(%s, stage), "
                        "detail = COALESCE(%s::jsonb, detail), "
                        "deadline_at = CASE WHEN deadline_at IS NOT NULL THEN "
                        "GREATEST(deadline_at, now() + make_interval(secs => %s)) ELSE deadline_at END, "
                        "updated_at = now() "
                        "WHERE id = %s AND status = 'running' AND owner_boot = %s",
                        (value, stage_s, detail_text, timeout_sec, self.job_id, BOOT_ID),
                    )
            self.progress = value
            if self.deadline_at is not None:
                self.deadline_at = datetime.now(timezone.utc) + timedelta(seconds=timeout_sec)
            _invalidate(self.schema, self.job_id)
        finally:
            tenant.reset(tokens)
        return value

    def update_stage(self, stage: str, detail: Optional[Dict[str, Any]] = None) -> None:
        tokens = tenant.activate(self.schema, None)
        try:
            detail_text = None
            if detail is not None:
                if not isinstance(detail, dict):
                    raise ValueError("detail must be an object")
                detail_text = _jsonb_literal(detail)
                if detail_text is None or len(detail_text.encode("utf-8")) > 16384:
                    raise ValueError("detail too large")
            with history_db._raw_connect(self.schema) as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE jobs SET stage = %s, detail = COALESCE(%s::jsonb, detail), updated_at = now() "
                        "WHERE id = %s AND status = 'running' AND owner_boot = %s",
                        (" ".join(str(stage or "").split())[:80], detail_text, self.job_id, BOOT_ID),
                    )
            _invalidate(self.schema, self.job_id)
        finally:
            tenant.reset(tokens)


# ---------------------------------------------------------------------------
# Public reads / writes
# ---------------------------------------------------------------------------
def submit(schema: str, kind: str, payload: Any, *, session_id: Optional[str] = None,
           message_id: Optional[int] = None, dedupe_key: Optional[str] = None,
           priority: int = 0, deadline_sec: Optional[float] = None,
           max_attempts: int = 1, start: bool = True) -> Dict[str, Any]:
    schema = _valid_schema(schema)
    if kind not in ALLOWED_KINDS:
        raise ValueError("unknown job kind")
    if not has_handler(kind):
        raise ValueError("no handler registered for job kind")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    try:
        payload_text = _jsonb_literal(payload)
    except (TypeError, ValueError):
        raise ValueError("payload must be JSON serializable")
    if payload_text is None or len(payload_text.encode("utf-8")) > PAYLOAD_MAX_BYTES:
        raise ValueError("payload_too_large")

    if dedupe_key is not None:
        if not isinstance(dedupe_key, str):
            raise ValueError("dedupe_key must be a string")
        dedupe_key = dedupe_key.strip() or None
        if dedupe_key is not None and len(dedupe_key) > 400:
            raise ValueError("dedupe_key too long")
    if session_id is not None:
        if not isinstance(session_id, str):
            raise ValueError("session_id must be a string")
        session_id = session_id.strip()[:128] or None
    if message_id is not None:
        if isinstance(message_id, bool):
            raise ValueError("message_id must be an integer")
        try:
            message_id = int(message_id)
        except (TypeError, ValueError):
            raise ValueError("message_id must be an integer")
        if message_id <= 0:
            raise ValueError("message_id must be positive")
    if max_attempts is None:
        max_attempts = 1
    if isinstance(max_attempts, bool):
        raise ValueError("max_attempts must be an integer")
    try:
        max_attempts_i = int(max_attempts)
    except (TypeError, ValueError):
        raise ValueError("max_attempts must be an integer")
    if max_attempts_i < 1 or max_attempts_i > 10:
        raise ValueError("max_attempts must be between 1 and 10")

    if isinstance(priority, bool):
        raise ValueError("priority must be an integer")
    try:
        prio_in = int(priority or 0)
    except (TypeError, ValueError):
        raise ValueError("priority must be an integer")
    prio = DEFAULT_PRIORITY.get(kind, 0) if prio_in == 0 else prio_in
    prio = max(-32768, min(32767, prio))

    if deadline_sec is None:
        timeout = _default_timeout(kind)
    else:
        if isinstance(deadline_sec, bool):
            raise ValueError("deadline_sec must be a positive number")
        try:
            timeout = float(deadline_sec)
        except (TypeError, ValueError):
            raise ValueError("deadline_sec must be a positive number")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("deadline_sec must be a positive number")
        if timeout > MAX_DEADLINE_SEC:
            raise ValueError("deadline_sec too large")

    if start and not _is_paused() and workers_enabled():
        _ensure_started()
    _ensure_queue()

    row = None
    with _submit_lock:
        tokens = tenant.activate(schema, None)
        try:
            with history_db._connect() as conn:
                with conn.transaction():
                    if dedupe_key is not None:
                        row = conn.execute(
                            "SELECT * FROM jobs WHERE kind = %s AND dedupe_key = %s",
                            (kind, dedupe_key),
                        ).fetchone()
                    if row is None:
                        pending_here = conn.execute(
                            "SELECT count(*) AS n FROM jobs WHERE status = 'pending'"
                        ).fetchone()
                        n_here = int((pending_here or {}).get("n") or 0)
                        if n_here >= _pending_max_tenant():
                            raise RuntimeError("queue_full")
                        if _count_pending_all(conn) >= _pending_max_global():
                            raise RuntimeError("queue_full")
                        job_id = uuid.uuid4().hex
                        # Web-only processes do not own pending rows, so worker startup
                        # reconciliation must not treat freshly queued web jobs as crashed.
                        submit_boot = BOOT_ID if workers_enabled() else ""
                        params = (
                            job_id, kind, payload_text, prio, max_attempts_i, submit_boot,
                            session_id, message_id, dedupe_key, timeout,
                        )
                        if dedupe_key is not None:
                            row = conn.execute(
                                "INSERT INTO jobs (id, kind, payload, priority, max_attempts, owner_boot, "
                                "session_id, message_id, dedupe_key, deadline_at) "
                                "VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, now() + make_interval(secs => %s)) "
                                "ON CONFLICT (kind, dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING "
                                "RETURNING *",
                                params,
                            ).fetchone()
                            if row is None:
                                row = conn.execute(
                                    "SELECT * FROM jobs WHERE kind = %s AND dedupe_key = %s",
                                    (kind, dedupe_key),
                                ).fetchone()
                        else:
                            row = conn.execute(
                                "INSERT INTO jobs (id, kind, payload, priority, max_attempts, owner_boot, "
                                "session_id, message_id, dedupe_key, deadline_at) "
                                "VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, now() + make_interval(secs => %s)) "
                                "RETURNING *",
                                params,
                            ).fetchone()
                        if row is not None:
                            lane = lane_for_kind(kind)
                            try:
                                with conn.transaction():
                                    conn.execute(
                                        "INSERT INTO public.job_queue (job_id, schema_name, kind, status, priority, "
                                        "lane, available_at, payload, created_at, updated_at) "
                                        "VALUES (%s, %s, %s, %s, %s, %s, now(), '{}'::jsonb, %s, now()) "
                                        "ON CONFLICT (job_id) DO NOTHING",
                                        (str(row["id"]), schema, kind, str(row["status"]), int(row["priority"]),
                                         lane, row.get("created_at")),
                                    )
                                    _notify_queue(conn, lane)
                            except Exception as _q_err:
                                print("[jobs] queue index insert failed: %r" % (_q_err,), flush=True)
                        if row is not None and eta_dispatch_enabled():
                            try:
                                from eta.handlers.zivo_bridge import dispatch_to_eta

                                dispatch_to_eta(
                                    schema,
                                    kind,
                                    dict(row),
                                    payload if isinstance(payload, dict) else {},
                                    dedupe_key=str(dedupe_key or ""),
                                    conn=conn,
                                )
                            except Exception as _eta_err:
                                print("[jobs] ETA dispatch failed: %r" % (_eta_err,), flush=True)
        finally:
            tenant.reset(tokens)
    if row is None:
        raise RuntimeError("job insert failed")
    job = _public_job(row)
    _invalidate(schema, job["id"])
    _invalidate_discovery_cache()
    if start and not _is_paused() and workers_enabled():
        _wake_all()
    return job


def get(schema: str, job_id: str) -> Optional[Dict[str, Any]]:
    schema = _valid_schema(schema)
    if not isinstance(job_id, str) or not job_id or len(job_id) > 64:
        return None
    if not _is_paused():
        _ensure_started()
    key = (schema, job_id)
    now = time.monotonic()
    with _lock:
        ent = _POLL_CACHE.get(key)
        if ent is not None:
            if ent[0] > now:
                return copy.deepcopy(ent[1])
            _POLL_CACHE.pop(key, None)
    tokens = tenant.activate(schema, None)
    try:
        with history_db._connect() as conn:
            row = conn.execute(
                "SELECT " + _PUBLIC_COLS + " FROM jobs WHERE id = %s",
                (job_id,),
            ).fetchone()
    finally:
        tenant.reset(tokens)
    if not row:
        return None
    job = _public_job(row)
    ttl = TERMINAL_POLL_TTL if job["status"] in TERMINAL_STATUSES else ACTIVE_POLL_TTL
    with _lock:
        _cache_put_locked(key, time.monotonic() + ttl, job)
    return copy.deepcopy(job)


def list_jobs(schema: str, kind: Optional[str] = None, status: Optional[str] = None,
              limit: int = 50) -> List[Dict[str, Any]]:
    schema = _valid_schema(schema)
    if kind is not None and kind not in ALLOWED_KINDS:
        raise ValueError("unknown job kind")
    if status is not None and status not in ALLOWED_STATUSES:
        raise ValueError("unknown job status")
    if isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    lim = max(1, min(lim, 200))
    tokens = tenant.activate(schema, None)
    try:
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT " + _PUBLIC_COLS + " FROM jobs "
                "WHERE (%s::text IS NULL OR kind = %s) AND (%s::text IS NULL OR status = %s) "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (kind, kind, status, status, lim),
            ).fetchall()
    finally:
        tenant.reset(tokens)
    return [_public_job(r) for r in rows]


# Alias so callers can use either job_runner.list(...) or list_jobs(...).
list = list_jobs  # noqa: A001


def cancel(schema: str, job_id: str) -> Optional[Dict[str, Any]]:
    schema = _valid_schema(schema)
    if not isinstance(job_id, str) or not job_id or len(job_id) > 64:
        return None
    tokens = tenant.activate(schema, None)
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                row = conn.execute(
                    "UPDATE jobs SET status = 'cancelled', cancel_requested = TRUE, result = NULL, "
                    "error = '', payload = '{}'::jsonb, progress = 100, finished_at = now(), updated_at = now() "
                    "WHERE id = %s AND status = 'pending' RETURNING *",
                    (job_id,),
                ).fetchone()
                if row is not None:
                    try:
                        with conn.transaction():
                            conn.execute(
                                "UPDATE public.job_queue SET status = 'cancelled', lease_owner = '', "
                                "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                                (job_id,),
                            )
                    except Exception:
                        pass
                if row is None:
                    row = conn.execute(
                        "UPDATE jobs SET cancel_requested = TRUE, updated_at = now() "
                        "WHERE id = %s AND status = 'running' RETURNING *",
                        (job_id,),
                    ).fetchone()
                if row is None:
                    row = conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()
    finally:
        tenant.reset(tokens)
    if not row:
        return None
    _invalidate(schema, job_id)
    _invalidate_discovery_cache()
    job = _public_job(row)
    sig = None
    with _lock:
        sig = _cancel_signals.get((schema, job_id))
    if sig is not None and job["status"] in ("running", "pending"):
        with _lock:
            sig["cancel"] = True
        try:
            sig["event"].set()
        except Exception:
            pass
    if job["status"] == "running":
        _wake_all()
    return job


# ---------------------------------------------------------------------------
# Startup reconciliation
# ---------------------------------------------------------------------------
def _reconcile_schemas(schemas: List[str], *, require_expired_lease: bool = False) -> Dict[str, Any]:
    """Reclaim stale/expired jobs across ``schemas`` without running DDL per tenant."""
    total = 0
    per_schema: Dict[str, int] = {}
    requeued = 0
    requeued_schemas: Dict[str, int] = {}
    result_text = _jsonb_literal({"error_code": "interrupted"})
    lease_clause = (
        "AND lease_expires_at IS NOT NULL AND lease_expires_at <= now() "
        if require_expired_lease
        else "AND (lease_expires_at IS NULL OR lease_expires_at <= now()) "
    )
    boot_clause = "" if require_expired_lease else "AND owner_boot <> '' AND owner_boot <> %s "
    for schema in schemas:
        if not tenant.valid_schema(schema):
            continue
        tokens = tenant.activate(schema, None)
        try:
            with history_db._raw_connect(schema) as conn:
                with conn.transaction():
                    fail_params: Tuple[Any, ...] = (
                        (result_text, "Interrupted by server restart", builtins.list(RESUMABLE_KINDS))
                        if require_expired_lease
                        else (result_text, "Interrupted by server restart", BOOT_ID, builtins.list(RESUMABLE_KINDS))
                    )
                    rows = conn.execute(
                        "UPDATE jobs SET status = 'failed', result = %s::jsonb, "
                        "error = %s, progress = 100, payload = '{}'::jsonb, "
                        "finished_at = now(), updated_at = now(), lease_owner = '', lease_expires_at = NULL "
                        "WHERE status IN ('pending', 'running') " + boot_clause +
                        "AND kind <> ALL(%s::text[]) " + lease_clause + "RETURNING id",
                        fail_params,
                    ).fetchall()
                    res_params: Tuple[Any, ...] = (
                        (builtins.list(RESUMABLE_KINDS),)
                        if require_expired_lease
                        else (BOOT_ID, builtins.list(RESUMABLE_KINDS))
                    )
                    resumable = conn.execute(
                        "SELECT * FROM jobs WHERE status IN ('pending', 'running') " + boot_clause +
                        "AND kind = ANY(%s::text[]) AND cancel_requested = FALSE " +
                        lease_clause + "FOR UPDATE SKIP LOCKED",
                        res_params,
                    ).fetchall()
                    cancelled_res = conn.execute(
                        "UPDATE jobs SET status = 'cancelled', cancel_requested = TRUE, result = NULL, "
                        "error = '', payload = '{}'::jsonb, progress = 100, finished_at = now(), updated_at = now(), "
                        "lease_owner = '', lease_expires_at = NULL "
                        "WHERE status IN ('pending', 'running') " + boot_clause +
                        "AND kind = ANY(%s::text[]) AND cancel_requested = TRUE " +
                        lease_clause + "RETURNING id",
                        res_params,
                    ).fetchall()
                    for r in rows:
                        jid = str(r["id"])
                        try:
                            with conn.transaction():
                                conn.execute(
                                    "UPDATE public.job_queue SET status = 'failed', lease_owner = '', "
                                    "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                                    (jid,),
                                )
                        except Exception:
                            pass
                        _invalidate(schema, jid)
                    requeued_here = 0
                    for r in resumable:
                        jid = str(r["id"])
                        try:
                            rc = int(r.get("resume_count") or 0)
                        except (TypeError, ValueError):
                            rc = 0
                        if rc >= _max_resumes():
                            conn.execute(
                                "UPDATE jobs SET status = 'failed', result = %s::jsonb, "
                                "error = 'Interrupted by server restart', progress = 100, payload = '{}'::jsonb, "
                                "finished_at = now(), updated_at = now(), lease_owner = '', lease_expires_at = NULL "
                                "WHERE id = %s",
                                (_jsonb_literal({"error_code": "interrupted"}), jid),
                            )
                            try:
                                with conn.transaction():
                                    conn.execute(
                                        "UPDATE public.job_queue SET status = 'failed', lease_owner = '', "
                                        "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                                        (jid,),
                                    )
                            except Exception:
                                pass
                            per_schema[schema] = per_schema.get(schema, 0) + 1
                            total += 1
                            _invalidate(schema, jid)
                            continue
                        timeout_sec = _default_timeout(str(r.get("kind") or "mcq_generate"))
                        conn.execute(
                            "UPDATE jobs SET status = 'pending', owner_boot = '', started_at = NULL, "
                            "finished_at = NULL, error = '', result = NULL, lease_owner = '', "
                            "lease_expires_at = NULL, lease_heartbeat_at = NULL, "
                            "resume_count = resume_count + 1, "
                            "deadline_at = GREATEST(COALESCE(deadline_at, now()), now() + make_interval(secs => %s)), "
                            "updated_at = now() WHERE id = %s",
                            (timeout_sec, jid),
                        )
                        try:
                            with conn.transaction():
                                rk = str(r.get("kind") or "mcq_generate")
                                rlane = lane_for_kind(rk)
                                conn.execute(
                                    "INSERT INTO public.job_queue (job_id, schema_name, kind, status, priority, lane, "
                                    "available_at, payload, created_at, updated_at) "
                                    "VALUES (%s, %s, %s, 'pending', %s, %s, now(), '{}'::jsonb, %s, now()) "
                                    "ON CONFLICT (job_id) DO UPDATE SET status = 'pending', lane = EXCLUDED.lane, "
                                    "available_at = now(), lease_owner = '', lease_expires_at = NULL, updated_at = now()",
                                    (jid, schema, rk, int(r.get("priority") or 0), rlane, r.get("created_at")),
                                )
                                _notify_queue(conn, rlane)
                        except Exception:
                            pass
                        requeued_here += 1
                        _invalidate(schema, jid)
                    for r in cancelled_res:
                        try:
                            with conn.transaction():
                                conn.execute(
                                    "UPDATE public.job_queue SET status = 'cancelled', lease_owner = '', "
                                    "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                                    (str(r["id"]),),
                                )
                        except Exception:
                            pass
                        _invalidate(schema, str(r["id"]))
                    if requeued_here:
                        requeued_schemas[schema] = requeued_here
                        requeued += requeued_here
            if rows:
                per_schema[schema] = per_schema.get(schema, 0) + len(rows)
                total += len(rows)
        except Exception as exc:
            print("[jobs] reconcile failed schema=%s: %r" % (schema, exc), flush=True)
        finally:
            tenant.reset(tokens)
    if total or requeued:
        _invalidate_discovery_cache()
        _wake_all()
    return {"ok": True, "failed": total, "schemas": per_schema,
            "requeued": requeued, "requeued_schemas": requeued_schemas}


def reconcile_on_startup() -> Dict[str, Any]:
    """Recover stale pending/running rows left by older processes or expired leases."""
    _invalidate_discovery_cache()
    try:
        _ensure_queue()
    except Exception:
        pass
    return _reconcile_schemas(_all_job_schemas(), require_expired_lease=False)


def reap_expired_leases() -> Dict[str, Any]:
    """Live reaper for crashed sibling workers whose leases expired.

    Queries ``public.job_queue`` first so idle multi-tenant deployments do not
    scan every tenant schema on each tick.
    """
    try:
        _ensure_queue()
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT DISTINCT schema_name FROM public.job_queue "
                "WHERE status = 'running' AND lease_expires_at IS NOT NULL "
                "AND lease_expires_at <= now()"
            ).fetchall()
        schemas = [str(r["schema_name"]) for r in rows if tenant.valid_schema(r.get("schema_name"))]
    except Exception as exc:
        print("[jobs] lease reaper query failed: %r" % (exc,), flush=True)
        return {"ok": False, "failed": 0, "schemas": {}, "requeued": 0, "requeued_schemas": {}}
    if not schemas:
        return {"ok": True, "failed": 0, "schemas": {}, "requeued": 0, "requeued_schemas": {}}
    return _reconcile_schemas(schemas, require_expired_lease=True)


# ---------------------------------------------------------------------------
# Worker plumbing
# ---------------------------------------------------------------------------
def _is_paused() -> bool:
    with _lock:
        return _paused


def pause_for_tests() -> None:
    """Stop workers from claiming new jobs (test helper; safe to call anytime)."""
    global _paused
    with _lock:
        _paused = True
    _wake_all()


def resume_for_tests() -> None:
    """Re-enable claims and lazily start workers (test helper)."""
    global _paused
    with _lock:
        _paused = False
    _ensure_started()
    _wake_all()


def _ensure_started() -> None:
    global _stop_event, _reconciled_once, _workers, _listener_thread
    if not workers_enabled():
        return
    if _is_paused():
        return
    with _lock:
        if _stop_event is not None and not _stop_event.is_set() and any(t.is_alive() for t in _workers):
            return
        need_start = True
    if need_start and not _reconciled_once:
        try:
            reconcile_on_startup()
            _reconciled_once = True
        except Exception as exc:
            print("[jobs] startup reconciliation failed: %r" % (exc,), flush=True)
    with _lock:
        if _paused:
            return
        if _stop_event is not None and not _stop_event.is_set() and any(t.is_alive() for t in _workers):
            return
        stop = threading.Event()
        _stop_event = stop
        topo = worker_topology()
        workers = []
        if topo["mode"] == "lanes":
            for lane, count in topo["counts"].items():
                for i in range(int(count)):
                    t = threading.Thread(
                        target=_worker_loop,
                        args=(stop, lane),
                        daemon=True,
                        name="zivo-job-%s-%d" % (lane, i + 1),
                    )
                    workers.append(t)
        else:
            for i in range(int(topo["concurrency"])):
                t = threading.Thread(
                    target=_worker_loop,
                    args=(stop, None),
                    daemon=True,
                    name="zivo-job-%d" % (i + 1),
                )
                workers.append(t)
        _workers = workers
        if _listen_enabled():
            lt = threading.Thread(target=_listen_loop, args=(stop,), daemon=True, name="zivo-job-listen")
            _listener_thread = lt
            lt.start()
        for t in workers:
            t.start()


def _listen_loop(stop_event: threading.Event) -> None:
    """Dedicated autocommit LISTEN connection for sub-10ms push wakeup."""
    global _listen_healthy
    try:
        import psycopg
    except Exception:
        return
    backoff = 0.5
    while not stop_event.is_set():
        conn = None
        try:
            url = str(os.environ.get("ZIVO_LISTEN_DATABASE_URL") or "").strip() or history_db.database_url()
            conn = psycopg.connect(url, autocommit=True, connect_timeout=3)
            conn.execute("LISTEN " + NOTIFY_CHANNEL)
            _listen_healthy = True
            backoff = 0.5
            while not stop_event.is_set():
                rlist, _, _ = select.select([conn.fileno()], [], [], 1.0)
                if rlist:
                    woke = False
                    for _notify in conn.notifies(timeout=0.0):
                        woke = True
                    if woke:
                        _wake_all()
        except Exception:
            _listen_healthy = False
            if stop_event.wait(timeout=backoff):
                break
            backoff = min(10.0, backoff * 2.0)
        finally:
            _listen_healthy = False
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def wake() -> None:
    """Start workers if needed and wake them after external inserts."""
    if not workers_enabled():
        return
    if not _is_paused():
        _ensure_started()
        _wake_all()


def graceful_shutdown(timeout: Optional[float] = None) -> None:
    """Stop claiming new work and wait for running handlers to checkpoint or requeue."""
    global _workers, _stop_event, _paused, _listener_thread, _listen_healthy
    grace = _shutdown_grace() if timeout is None else max(0.05, float(timeout))
    with _lock:
        _paused = True
        stop = _stop_event
        workers = [w for w in _workers]
        listener = _listener_thread
        _stop_event = None
        _workers = []
        _listener_thread = None
        _listen_healthy = False
        for sig in _cancel_signals.values():
            try:
                sig["shutdown"] = True
                if "shutdown_event" in sig and sig["shutdown_event"] is not None:
                    sig["shutdown_event"].set()
                sig["event"].set()
            except Exception:
                pass
    if stop is not None:
        stop.set()
    _wake_all()
    deadline = time.monotonic() + grace
    for t in workers:
        if t is threading.current_thread():
            continue
        remaining = max(0.05, deadline - time.monotonic())
        try:
            t.join(timeout=remaining)
        except Exception:
            pass
    if listener is not None and listener is not threading.current_thread():
        try:
            listener.join(timeout=2.0)
        except Exception:
            pass
    with _lock:
        _cancel_signals.clear()


def reset_for_tests(clear_handlers: bool = True) -> None:
    """Stop worker threads and clear in-memory state. Safe to call repeatedly."""
    global _workers, _stop_event, _paused, _reconciled_once, _last_schema, _listener_thread, _listen_healthy
    with _lock:
        stop = _stop_event
        workers = [w for w in _workers]
        listener = _listener_thread
        _stop_event = None
        _workers = []
        _listener_thread = None
        _listen_healthy = False
        _paused = False
        _reconciled_once = False
        _last_schema = None
        _invalidate_discovery_cache()
        _POLL_CACHE.clear()
        sigs = [s for s in _cancel_signals.values()]
        for sig in sigs:
            try:
                sig["cancel"] = True
                sig["event"].set()
            except Exception:
                pass
        # Keep _cancel_signals entries until workers notice the stop flag.
        if clear_handlers:
            with _HANDLERS_LOCK:
                _HANDLERS.clear()
    if stop is not None:
        stop.set()
    _wake_all()
    for t in workers:
        if t is threading.current_thread():
            continue
        try:
            t.join(timeout=5.0)
        except Exception:
            pass
    if listener is not None and listener is not threading.current_thread():
        try:
            listener.join(timeout=2.0)
        except Exception:
            pass
    with _lock:
        _cancel_signals.clear()


def _worker_loop(stop_event: threading.Event, lane: Optional[str] = None) -> None:
    while not stop_event.is_set():
        if _is_paused():
            with _cond:
                if not stop_event.is_set():
                    _cond.wait(timeout=0.05)
            continue
        with _cond:
            seq = _wake_seq
        worked = False
        try:
            worked = _claim_and_run_one(stop_event, lane=lane)
        except Exception as exc:
            print("[jobs] worker loop error lane=%s: %r" % (lane or "all", exc), flush=True)
        if stop_event.is_set():
            break
        if not worked:
            wait_sec = _idle_fallback_interval() if _listen_healthy else _poll_interval()
            with _cond:
                if (not stop_event.is_set() and not _is_paused()
                        and _wake_seq == seq):
                    _cond.wait(timeout=wait_sec)


def running_count(schema: str) -> int:
    """Count currently running jobs for ``schema``."""
    return _running_count(_valid_schema(schema))


def claim_by_id(schema: str, job_id: str, *, enforce_tenant_cap: bool = True) -> Optional[Dict[str, Any]]:
    """Atomically claim one specific pending tenant job row (used by ETA bridge)."""
    schema = _valid_schema(schema)
    jid = str(job_id or "").strip()
    if not jid:
        return None
    lease_sec = _lease_seconds()
    cap = _max_per_tenant()
    tokens = tenant.activate(schema, None)
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                if enforce_tenant_cap:
                    # Serialize per-tenant running-count check inside this transaction.
                    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"zivo-eta-cap:{schema}",))
                    cnt_row = conn.execute("SELECT count(*) AS n FROM jobs WHERE status = 'running'").fetchone()
                    if int((cnt_row or {}).get("n") or 0) >= cap:
                        return None
                row = conn.execute(
                    "UPDATE jobs SET status = 'running', started_at = now(), attempts = attempts + 1, "
                    "owner_boot = %s, lease_owner = %s, "
                    "lease_expires_at = now() + make_interval(secs => %s), "
                    "lease_heartbeat_at = now(), updated_at = now() "
                    "WHERE id = %s AND status = 'pending' AND cancel_requested = FALSE "
                    "AND (deadline_at IS NULL OR deadline_at > now()) RETURNING *",
                    (BOOT_ID, BOOT_ID, lease_sec, jid),
                ).fetchone()
                if row is not None:
                    try:
                        conn.execute(
                            "UPDATE public.job_queue SET status = 'running', updated_at = now() WHERE job_id = %s",
                            (jid,),
                        )
                    except Exception:
                        pass
                return dict(row) if row is not None else None
    finally:
        tenant.reset(tokens)


def finish_external_job(
    schema: str,
    job_id: str,
    *,
    status: str,
    result: Optional[Dict[str, Any]] = None,
    error: str = "",
) -> None:
    """Finalize a tenant ``jobs`` row driven by a native multi-step ETA DAG."""
    schema = _valid_schema(schema)
    jid = str(job_id or "").strip()
    if not jid:
        return
    st = "ready" if status == "ready" else ("cancelled" if status == "cancelled" else "failed")
    res_text = json.dumps(result if isinstance(result, dict) else {}, ensure_ascii=False)
    err_text = str(error or "")[:500]
    tokens = tenant.activate(schema, None)
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE jobs SET status = %s, result = %s::jsonb, error = %s, "
                    "progress = 100, lease_owner = '', lease_expires_at = NULL, "
                    "finished_at = now(), updated_at = now() WHERE id = %s",
                    (st, res_text, err_text, jid),
                )
                try:
                    conn.execute(
                        "UPDATE public.job_queue SET status = %s, lease_owner = '', "
                        "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                        (st, jid),
                    )
                except Exception:
                    pass
    finally:
        tenant.reset(tokens)
    _invalidate(schema, jid)


def run_claimed_job(schema: str, row: Dict[str, Any], stop_event: threading.Event) -> None:
    """Public wrapper executing an already-claimed tenant job row."""
    _run_claimed(schema, row, stop_event)


def _claim_and_run_one(stop_event: threading.Event, *, lane: Optional[str] = None) -> bool:
    claimed_schema = None
    row = None
    with _claim_lock:
        if stop_event.is_set() or _is_paused():
            return False
        kinds = _registered_kinds()
        if lane is not None:
            kinds = [k for k in kinds if lane_for_kind(k) == lane]
        if kinds:
            try:
                central = _claim_central(kinds, lane=lane)
            except Exception as exc:
                print("[jobs] central claim failed: %r" % (exc,), flush=True)
                central = None
            if central:
                claimed_schema, row = central
        if row is None and lane is None:
            pending = _pending_schemas()
            if not pending:
                return False
            ordered = _rr_schemas(pending)
            cap = _max_per_tenant()
            for schema in ordered:
                if stop_event.is_set() or _is_paused():
                    return False
                try:
                    if _running_count(schema) >= cap:
                        continue
                    row = _claim_one(schema)
                except Exception as exc:
                    print("[jobs] claim failed schema=%s: %r" % (schema, exc), flush=True)
                    continue
                if row:
                    claimed_schema = schema
                    with _lock:
                        _last_schema = schema
                    break
            if not row:
                _sweep_expired_pending(ordered)
                return False
        elif row is not None:
            with _lock:
                _last_schema = claimed_schema
    if row and claimed_schema:
        try:
            _run_claimed(claimed_schema, row, stop_event)
        finally:
            _wake_all()
        return True
    return False


def _claim_central(kinds: Optional[List[str]] = None, *, lane: Optional[str] = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Claim one pending job across all tenants from ``public.job_queue``.

    Respects lane isolation, delayed ``available_at`` retries, strict priority,
    round-robin fairness across tenant schemas at equal priority, cross-process
    per-tenant caps via ``pg_try_advisory_xact_lock``, and ``FOR UPDATE SKIP LOCKED``.
    """
    if _pg_sql is None:
        return None
    allowed = builtins.list(kinds) if kinds is not None else _registered_kinds()
    if lane is not None:
        allowed = [k for k in allowed if lane_for_kind(k) == lane]
    if not allowed:
        return None
    _ensure_queue()
    cap = _max_per_tenant()
    lease_sec = _lease_seconds()
    with _lock:
        last_schema = _last_schema or ""
    skip_schemas: List[str] = []
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            for _ in range(64):
                if lane is not None:
                    q = conn.execute(
                        "SELECT * FROM public.job_queue "
                        "WHERE status = 'pending' AND lane = %s AND kind = ANY(%s::text[]) "
                        "AND available_at <= now() "
                        "AND NOT (schema_name = ANY(%s::text[])) "
                        "ORDER BY priority DESC, (CASE WHEN schema_name = %s THEN 1 ELSE 0 END), "
                        "created_at ASC, job_id ASC FOR UPDATE SKIP LOCKED LIMIT 1",
                        (lane, allowed, skip_schemas, last_schema),
                    ).fetchone()
                else:
                    q = conn.execute(
                        "SELECT * FROM public.job_queue "
                        "WHERE status = 'pending' AND kind = ANY(%s::text[]) "
                        "AND available_at <= now() "
                        "AND NOT (schema_name = ANY(%s::text[])) "
                        "ORDER BY priority DESC, (CASE WHEN schema_name = %s THEN 1 ELSE 0 END), "
                        "created_at ASC, job_id ASC FOR UPDATE SKIP LOCKED LIMIT 1",
                        (allowed, skip_schemas, last_schema),
                    ).fetchone()
                if not q:
                    return None
                jid = str(q["job_id"])
                schema = str(q.get("schema_name") or "")
                if not tenant.valid_schema(schema):
                    conn.execute("DELETE FROM public.job_queue WHERE job_id = %s", (jid,))
                    continue
                job = None
                at_cap = False
                error = None
                try:
                    with conn.transaction():
                        lock_row = conn.execute(
                            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS ok",
                            ("zivo_job_claim:" + schema,),
                        ).fetchone()
                        if not (lock_row and lock_row.get("ok")):
                            at_cap = True
                        else:
                            run_row = conn.execute(
                                _pg_sql.SQL("SELECT count(*) AS n FROM {}.jobs WHERE status = 'running'").format(
                                    _pg_sql.Identifier(schema))
                            ).fetchone()
                            if int((run_row or {}).get("n") or 0) >= cap:
                                at_cap = True
                            else:
                                job = conn.execute(
                                    _pg_sql.SQL(
                                        "UPDATE {}.jobs SET status = 'running', started_at = now(), attempts = attempts + 1, "
                                        "owner_boot = %s, lease_owner = %s, lease_expires_at = now() + make_interval(secs => %s), "
                                        "lease_heartbeat_at = now(), updated_at = now() "
                                        "WHERE id = %s AND status = 'pending' AND cancel_requested = FALSE "
                                        "AND (deadline_at IS NULL OR deadline_at > now()) RETURNING *"
                                    ).format(_pg_sql.Identifier(schema)),
                                    (BOOT_ID, BOOT_ID, lease_sec, jid),
                                ).fetchone()
                except Exception as exc:
                    error = exc
                if error is not None:
                    # Only prune central queue entries when the tenant schema or jobs table is
                    # genuinely gone; transient lock/DB errors should defer instead of losing work.
                    sqlstate = getattr(error, "sqlstate", None)
                    if sqlstate in ("42P01", "3F000"):
                        conn.execute("DELETE FROM public.job_queue WHERE job_id = %s", (jid,))
                    else:
                        conn.execute(
                            "UPDATE public.job_queue SET available_at = now() + interval '5 seconds', "
                            "updated_at = now() WHERE job_id = %s",
                            (jid,),
                        )
                    continue
                if at_cap:
                    if schema not in skip_schemas:
                        skip_schemas.append(schema)
                    continue
                if job is None:
                    trow = None
                    try:
                        with conn.transaction():
                            trow = conn.execute(
                                _pg_sql.SQL("SELECT status, cancel_requested FROM {}.jobs WHERE id = %s").format(
                                    _pg_sql.Identifier(schema)), (jid,)
                            ).fetchone()
                    except Exception:
                        trow = None
                    if trow is None:
                        conn.execute("DELETE FROM public.job_queue WHERE job_id = %s", (jid,))
                        continue
                    tstatus = str(trow.get("status") or "")
                    if tstatus == "cancelled" or trow.get("cancel_requested"):
                        qstatus = "cancelled"
                    elif tstatus in TERMINAL_STATUSES:
                        qstatus = tstatus
                    elif tstatus == "pending":
                        # Expired deadline before start; mark both failed so queue stays clean.
                        try:
                            with conn.transaction():
                                conn.execute(
                                    _pg_sql.SQL(
                                        "UPDATE {}.jobs SET status = 'failed', result = %s::jsonb, "
                                        "error = %s, progress = 100, payload = '{}'::jsonb, "
                                        "finished_at = now(), updated_at = now() "
                                        "WHERE id = %s AND status = 'pending' "
                                        "AND deadline_at IS NOT NULL AND deadline_at <= now()"
                                    ).format(_pg_sql.Identifier(schema)),
                                    (_jsonb_literal({"error_code": "timeout"}), "Job timed out before it started", jid),
                                )
                        except Exception:
                            pass
                        _invalidate(schema, jid)
                        qstatus = "failed"
                    elif tstatus == "running":
                        conn.execute(
                            "UPDATE public.job_queue SET status = 'running', updated_at = now() WHERE job_id = %s",
                            (jid,),
                        )
                        continue
                    else:
                        qstatus = "failed"
                    conn.execute("UPDATE public.job_queue SET status = %s, lease_owner = '', "
                                 "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s", (qstatus, jid))
                    continue
                conn.execute(
                    "UPDATE public.job_queue SET status = 'running', lease_owner = %s, "
                    "lease_expires_at = now() + make_interval(secs => %s), updated_at = now() WHERE job_id = %s",
                    (BOOT_ID, lease_sec, jid),
                )
                _invalidate(schema, jid)
                return schema, job
    return None


def _claim_central_mcq() -> Optional[Tuple[str, Dict[str, Any]]]:
    """Backwards-compatible alias for claiming only mcq_generate jobs."""
    return _claim_central(["mcq_generate"])


def _running_count(schema: str) -> int:
    tokens = tenant.activate(schema, None)
    try:
        with history_db._raw_connect(schema) as conn:
            row = conn.execute("SELECT count(*) AS n FROM jobs WHERE status = 'running'").fetchone()
        return int((row or {}).get("n") or 0)
    finally:
        tenant.reset(tokens)


def _claim_one(schema: str) -> Optional[Dict[str, Any]]:
    tokens = tenant.activate(schema, None)
    try:
        with history_db._raw_connect(schema) as conn:
            with conn.transaction():
                row = conn.execute(
                    "WITH next_job AS ("
                    " SELECT id FROM jobs"
                    " WHERE status = 'pending' AND cancel_requested = FALSE AND kind <> 'mcq_generate'"
                    " AND (deadline_at IS NULL OR deadline_at > now())"
                    " ORDER BY priority DESC, created_at ASC, id ASC"
                    " FOR UPDATE SKIP LOCKED LIMIT 1"
                    ") "
                    "UPDATE jobs j SET status = 'running', started_at = now(), "
                    "attempts = j.attempts + 1, owner_boot = %s, lease_owner = %s, "
                    "lease_expires_at = now() + make_interval(secs => %s), lease_heartbeat_at = now(), "
                    "updated_at = now() "
                    "FROM next_job WHERE j.id = next_job.id RETURNING j.*",
                    (BOOT_ID, BOOT_ID, _lease_seconds()),
                ).fetchone()
        if row:
            _invalidate(schema, str(row["id"]))
        return row
    finally:
        tenant.reset(tokens)


def _sweep_expired_pending(schemas: List[str]) -> None:
    if not schemas:
        return
    timeout_result = _jsonb_literal({"error_code": "timeout"})
    for schema in schemas:
        tokens = tenant.activate(schema, None)
        try:
            with history_db._raw_connect(schema) as conn:
                with conn.transaction():
                    rows = conn.execute(
                        "UPDATE jobs SET status = 'failed', result = %s::jsonb, "
                        "error = %s, progress = 100, payload = '{}'::jsonb, "
                        "finished_at = now(), updated_at = now() "
                        "WHERE status = 'pending' AND deadline_at IS NOT NULL AND deadline_at <= now() "
                        "RETURNING id",
                        (timeout_result, "Job timed out before it started"),
                    ).fetchall()
                    if rows:
                        try:
                            conn.execute(
                                "UPDATE public.job_queue SET status = 'failed', lease_owner = '', "
                                "lease_expires_at = NULL, updated_at = now() WHERE job_id = ANY(%s)",
                                ([str(r["id"]) for r in rows],),
                            )
                        except Exception:
                            pass
            for r in rows:
                _invalidate(schema, str(r["id"]))
        except Exception:
            pass
        finally:
            tenant.reset(tokens)


def _db_cancel_requested(schema: str, job_id: str) -> bool:
    tokens = tenant.activate(schema, None)
    try:
        with history_db._raw_connect(schema) as conn:
            row = conn.execute("SELECT cancel_requested FROM jobs WHERE id = %s", (job_id,)).fetchone()
        return bool(row and row.get("cancel_requested"))
    except Exception:
        return False
    finally:
        tenant.reset(tokens)


def _safe_error(exc: BaseException) -> str:
    if isinstance(exc, (ValueError, RuntimeError, TimeoutError)):
        try:
            msg = str(exc)
        except Exception:
            msg = ""
        if not msg.strip():
            msg = type(exc).__name__
    else:
        msg = "Job failed (%s)" % type(exc).__name__
    msg = " ".join(str(msg).split())[:ERROR_MAX_CHARS]
    return msg or "Job failed"


def _validated_result(raw: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str], str]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None, "result_invalid", "result_invalid: result must be a JSON object"
    try:
        text = _jsonb_literal(raw)
    except (TypeError, ValueError):
        return None, "result_invalid", "result_invalid: result is not valid JSON"
    if text is None or len(text.encode("utf-8")) > RESULT_MAX_BYTES:
        return None, "result_too_large", "result_too_large: result exceeds 256 KB"
    return raw, None, ""


def _finalize(schema: str, job_id: str, status: str, result: Any = None,
              error: str = "", error_code: Optional[str] = None) -> Optional[Dict[str, Any]]:
    result_obj = result
    if status == "failed" and result_obj is None and error_code:
        result_obj = {"error_code": error_code}
    try:
        result_text = _jsonb_literal(result_obj) if result_obj is not None else None
    except (TypeError, ValueError):
        result_text = _jsonb_literal({"error_code": "result_invalid"})
        error = "result_invalid: result is not valid JSON"
    tokens = tenant.activate(schema, None)
    try:
        with history_db._raw_connect(schema) as conn:
            with conn.transaction():
                row = conn.execute(
                    "UPDATE jobs SET status = %s, result = %s::jsonb, error = %s, "
                    "progress = 100, payload = '{}'::jsonb, finished_at = now(), updated_at = now(), "
                    "lease_owner = '', lease_expires_at = NULL "
                    "WHERE id = %s AND status = 'running' AND owner_boot = %s RETURNING *",
                    (status, result_text, " ".join(str(error or "").split())[:500], job_id, BOOT_ID),
                ).fetchone()
                if row:
                    try:
                        with conn.transaction():
                            conn.execute(
                                "UPDATE public.job_queue SET status = %s, lease_owner = '', "
                                "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                                (status, job_id),
                            )
                    except Exception:
                        pass
    finally:
        tenant.reset(tokens)
    _invalidate(schema, job_id)
    _invalidate_discovery_cache()
    return _public_job(row) if row else None


def _requeue_for_shutdown(schema: str, job_id: str, kind: str) -> bool:
    """Release a running resumable job back to ``pending`` during graceful worker shutdown."""
    tokens = tenant.activate(schema, None)
    requeued = False
    try:
        with history_db._raw_connect(schema) as conn:
            with conn.transaction():
                row = conn.execute(
                    "SELECT id, resume_count, priority, created_at, cancel_requested "
                    "FROM jobs WHERE id = %s AND status = 'running' AND owner_boot = %s FOR UPDATE",
                    (job_id, BOOT_ID),
                ).fetchone()
                if not row:
                    return False
                if row.get("cancel_requested"):
                    conn.execute(
                        "UPDATE jobs SET status = 'cancelled', result = NULL, error = '', "
                        "payload = '{}'::jsonb, progress = 100, finished_at = now(), updated_at = now(), "
                        "lease_owner = '', lease_expires_at = NULL WHERE id = %s",
                        (job_id,),
                    )
                    conn.execute(
                        "UPDATE public.job_queue SET status = 'cancelled', lease_owner = '', "
                        "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                        (job_id,),
                    )
                    return False
                rc = int(row.get("resume_count") or 0)
                if rc >= _max_resumes():
                    conn.execute(
                        "UPDATE jobs SET status = 'failed', result = %s::jsonb, "
                        "error = 'Interrupted by server restart', progress = 100, payload = '{}'::jsonb, "
                        "finished_at = now(), updated_at = now(), lease_owner = '', lease_expires_at = NULL "
                        "WHERE id = %s",
                        (_jsonb_literal({"error_code": "interrupted"}), job_id),
                    )
                    conn.execute(
                        "UPDATE public.job_queue SET status = 'failed', lease_owner = '', "
                        "lease_expires_at = NULL, updated_at = now() WHERE job_id = %s",
                        (job_id,),
                    )
                    return False
                timeout_sec = _default_timeout(kind)
                conn.execute(
                    "UPDATE jobs SET status = 'pending', owner_boot = '', started_at = NULL, "
                    "finished_at = NULL, error = '', result = NULL, lease_owner = '', "
                    "lease_expires_at = NULL, lease_heartbeat_at = NULL, "
                    "resume_count = resume_count + 1, "
                    "deadline_at = GREATEST(COALESCE(deadline_at, now()), now() + make_interval(secs => %s)), "
                    "updated_at = now() WHERE id = %s",
                    (timeout_sec, job_id),
                )
                conn.execute(
                    "INSERT INTO public.job_queue (job_id, schema_name, kind, status, priority, lane, available_at, "
                    "payload, created_at, updated_at) VALUES (%s, %s, %s, 'pending', %s, %s, now(), '{}'::jsonb, %s, now()) "
                    "ON CONFLICT (job_id) DO UPDATE SET status = 'pending', lane = EXCLUDED.lane, "
                    "available_at = now(), lease_owner = '', lease_expires_at = NULL, updated_at = now()",
                    (job_id, schema, kind, int(row.get("priority") or 0), lane_for_kind(kind), row.get("created_at")),
                )
                _notify_queue(conn, lane_for_kind(kind))
                requeued = True
    except Exception as exc:
        print("[jobs] shutdown requeue failed job=%s schema=%s: %r" % (job_id, schema, exc), flush=True)
    finally:
        tenant.reset(tokens)
    _invalidate(schema, job_id)
    _invalidate_discovery_cache()
    return requeued


def _requeue_for_retry(schema: str, job_id: str, kind: str, error_msg: str, attempts: int) -> Optional[float]:
    """Requeue a transiently failed job with exponential backoff via ``available_at``."""
    delay = min(300.0, _retry_backoff_base() * (2 ** max(0, int(attempts) - 1)))
    tokens = tenant.activate(schema, None)
    requeued = False
    try:
        with history_db._raw_connect(schema) as conn:
            with conn.transaction():
                row = conn.execute(
                    "SELECT priority, created_at, cancel_requested FROM jobs "
                    "WHERE id = %s AND status = 'running' AND owner_boot = %s FOR UPDATE",
                    (job_id, BOOT_ID),
                ).fetchone()
                if not row or row.get("cancel_requested"):
                    return None
                conn.execute(
                    "UPDATE jobs SET status = 'pending', owner_boot = '', started_at = NULL, "
                    "finished_at = NULL, error = %s, result = NULL, lease_owner = '', "
                    "lease_expires_at = NULL, lease_heartbeat_at = NULL, updated_at = now() "
                    "WHERE id = %s",
                    (" ".join(str(error_msg or "").split())[:500], job_id),
                )
                conn.execute(
                    "INSERT INTO public.job_queue (job_id, schema_name, kind, status, priority, lane, available_at, "
                    "payload, created_at, updated_at) "
                    "VALUES (%s, %s, %s, 'pending', %s, %s, now() + make_interval(secs => %s), '{}'::jsonb, %s, now()) "
                    "ON CONFLICT (job_id) DO UPDATE SET status = 'pending', lane = EXCLUDED.lane, "
                    "available_at = now() + make_interval(secs => %s), lease_owner = '', "
                    "lease_expires_at = NULL, updated_at = now()",
                    (job_id, schema, kind, int(row.get("priority") or 0), lane_for_kind(kind),
                     delay, row.get("created_at"), delay),
                )
                _notify_queue(conn, lane_for_kind(kind))
                requeued = True
    except Exception as exc:
        print("[jobs] retry requeue failed job=%s schema=%s: %r" % (job_id, schema, exc), flush=True)
    finally:
        tenant.reset(tokens)
    _invalidate(schema, job_id)
    _invalidate_discovery_cache()
    return delay if requeued else None


def _refresh_lease(schema: str, job_id: str) -> None:
    """Renew this worker's lease for a running job in one connection/transaction."""
    lease_sec = _lease_seconds()
    tokens = tenant.activate(schema, None)
    try:
        with history_db._raw_connect(schema) as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE jobs SET lease_expires_at = now() + make_interval(secs => %s), "
                    "lease_heartbeat_at = now(), updated_at = now() "
                    "WHERE id = %s AND status = 'running' AND owner_boot = %s",
                    (lease_sec, job_id, BOOT_ID),
                )
                conn.execute(
                    "UPDATE public.job_queue SET lease_expires_at = now() + make_interval(secs => %s), "
                    "updated_at = now() WHERE job_id = %s AND lease_owner = %s",
                    (lease_sec, job_id, BOOT_ID),
                )
    except Exception:
        pass
    finally:
        tenant.reset(tokens)


def _run_claimed(schema: str, row: Dict[str, Any], stop_event: threading.Event) -> None:
    job_id = str(row["id"])
    kind = str(row["kind"])
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    deadline_dt = row.get("deadline_at")
    deadline_epoch = None
    if isinstance(deadline_dt, datetime):
        dt = deadline_dt if deadline_dt.tzinfo is not None else deadline_dt.replace(tzinfo=timezone.utc)
        deadline_epoch = dt.timestamp()

    if row.get("cancel_requested"):
        _finalize(schema, job_id, "cancelled")
        return
    if deadline_epoch is not None and time.time() >= deadline_epoch:
        _finalize(schema, job_id, "failed", error="Job timed out", error_code="timeout")
        return
    handler = _get_handler(kind)
    if handler is None:
        _finalize(schema, job_id, "failed", error="no handler registered for this job kind",
                  error_code="no_handler")
        return

    global _active_jobs
    event = threading.Event()
    shutdown_event = threading.Event()
    sig = {"event": event, "shutdown_event": shutdown_event, "cancel": False, "shutdown": False}
    with _lock:
        _active_jobs += 1
        _cancel_signals[(schema, job_id)] = sig
    ctx = JobContext(
        schema=schema,
        job_id=job_id,
        kind=kind,
        cancel_event=event,
        deadline_at=deadline_dt if isinstance(deadline_dt, datetime) else None,
        attempts=int(row.get("attempts") or 1),
        max_attempts=int(row.get("max_attempts") or 1),
        dedupe_key=str(row.get("dedupe_key") or ""),
        shutdown_event=shutdown_event,
    )
    box: Dict[str, Any] = {}

    def _target() -> None:
        tokens = tenant.activate(schema, None)
        try:
            try:
                res = handler(schema, copy.deepcopy(payload), ctx)
                box["result"] = res
            except BaseException as exc:  # noqa: BLE001 - recorded and reported safely
                box["exc"] = exc
            box["done"] = True
        finally:
            tenant.reset(tokens)

    hthread = threading.Thread(target=_target, daemon=True, name="zivo-job-run-%s" % job_id[:8])
    hthread.start()

    grace = _timeout_grace()
    next_db_check = 0.0
    next_lease_check = 0.0
    cancel_seen_at: Optional[float] = None
    shutdown_seen_at: Optional[float] = None
    abandoned: Optional[str] = None
    try:
        # If immediate cancel or deadline already passed, set the cancel signal
        # before the first wait iteration.
        if deadline_epoch is not None and time.time() >= deadline_epoch:
            ctx.timed_out = True
            event.set()
        while hthread.is_alive():
            now = time.time()
            deadline_epoch = ctx.deadline_epoch
            if now >= next_lease_check:
                next_lease_check = now + max(1.0, _lease_seconds() / 3.0)
                _refresh_lease(schema, job_id)
            if stop_event.is_set() and not sig["shutdown"]:
                sig["shutdown"] = True
                shutdown_event.set()
                event.set()
            if sig["cancel"]:
                if cancel_seen_at is None:
                    cancel_seen_at = now
                elif now >= cancel_seen_at + grace:
                    abandoned = "cancelled"
                    break
            elif sig["shutdown"]:
                if shutdown_seen_at is None:
                    shutdown_seen_at = now
                elif now >= shutdown_seen_at + _shutdown_grace():
                    abandoned = "shutdown"
                    break
            if now >= next_db_check:
                next_db_check = now + _cancel_poll_interval()
                if not sig["cancel"] and _db_cancel_requested(schema, job_id):
                    sig["cancel"] = True
                    event.set()
            if deadline_epoch is not None and now >= deadline_epoch:
                if not sig["cancel"] and not sig["shutdown"]:
                    ctx.timed_out = True
                if not event.is_set():
                    event.set()
                if not sig["cancel"] and not sig["shutdown"] and now >= deadline_epoch + grace:
                    abandoned = "timeout"
                    break
            hthread.join(timeout=0.025)

        deadline_epoch = ctx.deadline_epoch
        now = time.time()
        db_cancel = False
        if not sig["cancel"] and abandoned is None:
            db_cancel = _db_cancel_requested(schema, job_id)
        if abandoned == "cancelled" or sig["cancel"] or db_cancel:
            _finalize(schema, job_id, "cancelled")
            return
        if abandoned == "shutdown" or sig["shutdown"]:
            if kind in RESUMABLE_KINDS:
                if _requeue_for_shutdown(schema, job_id, kind):
                    print("[jobs] requeued resumable job=%s kind=%s schema=%s for restart" % (
                        job_id, kind, schema), flush=True)
                return
            _finalize(schema, job_id, "failed", error="Interrupted by server restart", error_code="interrupted")
            return
        if abandoned == "timeout":
            _finalize(schema, job_id, "failed", error="Job timed out", error_code="timeout")
            return
        if deadline_epoch is not None and now >= deadline_epoch:
            _finalize(schema, job_id, "failed", error="Job timed out", error_code="timeout")
            return
        if "exc" in box:
            exc = box["exc"]
            if isinstance(exc, Exception):
                print("[jobs] handler failed job=%s kind=%s schema=%s: %r" % (
                    job_id, kind, schema, exc), flush=True)
            if isinstance(exc, JobFailed) and isinstance(exc.result, dict):
                result, code, err = _validated_result(exc.result)
                if code == "result_too_large":
                    _finalize(schema, job_id, "failed", error=err, error_code=code)
                else:
                    _finalize(schema, job_id, "failed", result=result or exc.result,
                              error=_safe_error(exc), error_code="error")
                return
            attempts_now = int(row.get("attempts") or 1)
            max_attempts_now = int(row.get("max_attempts") or 1)
            if attempts_now < max_attempts_now and isinstance(exc, Exception):
                delay = _requeue_for_retry(schema, job_id, kind, _safe_error(exc), attempts_now)
                if delay is not None:
                    print("[jobs] scheduled retry job=%s kind=%s attempt=%d/%d in %.1fs" % (
                        job_id, kind, attempts_now + 1, max_attempts_now, delay), flush=True)
                    return
            _finalize(schema, job_id, "failed", error=_safe_error(exc), error_code="error")
            return
        result, code, err = _validated_result(box.get("result"))
        if code:
            _finalize(schema, job_id, "failed", error=err, error_code=code)
            return
        _finalize(schema, job_id, "ready", result=result)
    finally:
        with _lock:
            _active_jobs = max(0, _active_jobs - 1)
            _cancel_signals.pop((schema, job_id), None)
