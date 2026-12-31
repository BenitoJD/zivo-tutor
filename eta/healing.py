"""DB-driven self-healing reconciler for ETA workers, jobs, schedules, and executions.

Layers: detect (read-only SQL signals) -> diagnose/classify -> remediate via a
small allowlist of idempotent actuators -> verify after a delay -> audit/learn.

Safety model:
* Runs inside one transaction holding ``pg_try_advisory_xact_lock`` so only one
  reconciler acts at a time; any DB error rolls the whole pass back (no action).
* Modes via ``ETA_HEALING_MODE``: ``off`` | ``dry_run`` (default) | ``enforce``.
  ``ETA_HEALING_ENABLED=0`` is the global kill switch.
* Never touches ``running`` rows owned by the lease reaper, never resets
  ``attempts`` (infra requeues use the separate ``heal_count`` budget), never
  deletes jobs.
* Per-signal verification with a circuit breaker (``public.eta_job_circuits``)
  and per-target cooldown to avoid remediation storms and flapping.
"""
from __future__ import annotations

import logging
import os
import random
import threading
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from psycopg.types.json import Jsonb

from eta.db import eta_connect, notify_workload
from eta.execution_state import cancel_descendants, update_execution_state
from eta.schema import ensure_tables
from eta.scheduler_registry import get_scheduler_definition

logger = logging.getLogger(__name__)

HEALING_LOCK_KEY = 774298700

_METRICS_LOCK = threading.Lock()
_SIGNAL_GAUGES: Dict[str, int] = {}
_ACTION_COUNTS: Dict[Tuple[str, str], int] = {}


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        return max(minimum, min(maximum, float(raw)))
    except (TypeError, ValueError):
        return float(default)


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return int(default)
    try:
        return max(minimum, min(maximum, int(float(raw))))
    except (TypeError, ValueError):
        return int(default)


def normalize_mode(raw: Optional[str]) -> str:
    val = str(raw if raw is not None else "dry_run").strip().lower()
    if val in ("off", "disabled", "0", "false", "no"):
        return "off"
    if val in ("enforce", "on", "live", "true", "1", "yes"):
        return "enforce"
    return "dry_run"


def healing_mode() -> str:
    kill = str(os.environ.get("ETA_HEALING_ENABLED", "1")).strip().lower()
    if kill in ("0", "false", "no", "off", "disabled"):
        return "off"
    return normalize_mode(os.environ.get("ETA_HEALING_MODE", "dry_run"))


def metrics_snapshot() -> Dict[str, Any]:
    with _METRICS_LOCK:
        return {"signals": dict(_SIGNAL_GAUGES), "actions": dict(_ACTION_COUNTS)}


def reset_metrics_for_tests() -> None:
    with _METRICS_LOCK:
        _SIGNAL_GAUGES.clear()
        _ACTION_COUNTS.clear()


def _set_signal_gauges(counts: Dict[str, int]) -> None:
    with _METRICS_LOCK:
        _SIGNAL_GAUGES.clear()
        for key, val in counts.items():
            _SIGNAL_GAUGES[str(key)] = int(val)


def _bump_action(action: str, outcome: str) -> None:
    with _METRICS_LOCK:
        key = (str(action), str(outcome))
        _ACTION_COUNTS[key] = _ACTION_COUNTS.get(key, 0) + 1


# ---------------------------------------------------------------------------
# Audit + circuit helpers
# ---------------------------------------------------------------------------
def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _audit(
    conn: Any,
    *,
    signal: str,
    failure_class: str,
    target_type: str,
    target_id: str,
    action: str,
    reason: str,
    evidence: Optional[dict] = None,
    mode: str,
    outcome: str,
    circuit_key: str = "",
    verify_after_sec: Optional[float] = None,
) -> Optional[int]:
    dry_run = mode != "enforce"
    verify_arg = None if (dry_run or verify_after_sec is None) else float(verify_after_sec)
    row = conn.execute(
        """
        INSERT INTO public.eta_healing_actions (
            signal, failure_class, target_type, target_id, action, reason,
            evidence, dry_run, outcome, circuit_key, verify_after
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
            CASE WHEN %s::double precision IS NULL THEN NULL
                 ELSE now() + make_interval(secs => %s::double precision) END
        )
        RETURNING id
        """,
        (
            str(signal)[:80],
            str(failure_class)[:120],
            str(target_type)[:60],
            str(target_id)[:300],
            str(action)[:120],
            str(reason)[:1000],
            Jsonb(_json_safe(evidence or {})),
            dry_run,
            str(outcome)[:40],
            str(circuit_key)[:300],
            verify_arg,
            verify_arg,
        ),
    ).fetchone()
    _bump_action(action, outcome)
    return int(row["id"]) if row else None


def _recently_handled(
    conn: Any,
    *,
    signal: str,
    target_type: str,
    target_id: str,
    action: str,
    cooldown_sec: float,
) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM public.eta_healing_actions
        WHERE signal = %s AND target_type = %s AND target_id = %s AND action = %s
          AND created_at > now() - make_interval(secs => %s)
        LIMIT 1
        """,
        (str(signal)[:80], str(target_type)[:60], str(target_id)[:300], str(action)[:120], float(cooldown_sec)),
    ).fetchone()
    return row is not None


def _circuit_blocked(conn: Any, key: str) -> bool:
    if not key:
        return False
    row = conn.execute(
        """
        SELECT state, EXTRACT(EPOCH FROM (now() - opened_at)) AS opened_age_sec
        FROM public.eta_job_circuits
        WHERE signature = %s
        """,
        (str(key)[:300],),
    ).fetchone()
    if not row or str(row.get("state") or "closed") == "closed":
        return False
    if str(row.get("state")) == "open":
        cooldown = _env_float("ETA_HEALING_CIRCUIT_COOLDOWN_SECONDS", 900.0, 30.0, 86400.0)
        if float(row.get("opened_age_sec") or 0.0) >= cooldown:
            conn.execute(
                "UPDATE public.eta_job_circuits SET state = 'half_open', updated_at = now() "
                "WHERE signature = %s AND state = 'open'",
                (str(key)[:300],),
            )
            return False  # single half-open probe
        return True
    return True  # half-open probe pending verification


def _open_circuit(conn: Any, key: str) -> None:
    if not key:
        return
    conn.execute(
        """
        INSERT INTO public.eta_job_circuits (signature, state, failure_count, opened_at, updated_at)
        VALUES (%s, 'open', 1, now(), now())
        ON CONFLICT (signature) DO UPDATE SET
            state = 'open',
            failure_count = public.eta_job_circuits.failure_count + 1,
            opened_at = now(),
            updated_at = now()
        """,
        (str(key)[:300],),
    )


def _close_circuit(conn: Any, key: str) -> None:
    if not key:
        return
    conn.execute(
        "UPDATE public.eta_job_circuits SET state = 'closed', failure_count = 0, opened_at = NULL, updated_at = now() "
        "WHERE signature = %s",
        (str(key)[:300],),
    )


# ---------------------------------------------------------------------------
# Detection (read-only)
# ---------------------------------------------------------------------------
def detect_execution_drift(conn: Any, *, limit: int = 100) -> List[dict]:
    rows = conn.execute(
        """
        SELECT e.id, e.status, e.total_jobs, e.schema_name
        FROM public.eta_executions e
        WHERE e.status IN ('queued', 'running')
          AND EXISTS (SELECT 1 FROM public.eta_jobs j2 WHERE j2.execution_id = e.id)
          AND NOT EXISTS (
              SELECT 1 FROM public.eta_jobs j
              WHERE j.execution_id = e.id AND j.status IN ('queued', 'running')
          )
        ORDER BY e.updated_at ASC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_orphan_children(conn: Any, *, limit: int = 100) -> List[dict]:
    rows = conn.execute(
        """
        SELECT DISTINCT p.id AS parent_id, p.status AS parent_status, p.execution_id
        FROM public.eta_job_dependencies d
        JOIN public.eta_jobs j ON j.id = d.job_id AND j.status = 'queued'
        JOIN public.eta_jobs p ON p.id = d.depends_on_job_id
        WHERE p.status IN ('failed', 'cancelled')
        ORDER BY p.id
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_expired_schedule_leases(conn: Any, *, limit: int = 100) -> List[dict]:
    rows = conn.execute(
        """
        SELECT schema_name, task_kind, target_id, lease_owner,
               EXTRACT(EPOCH FROM (now() - lease_expires_at)) AS lease_age_sec
        FROM public.tenant_schedules
        WHERE lease_expires_at IS NOT NULL AND lease_expires_at < now()
        ORDER BY lease_expires_at ASC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_poison_groups(conn: Any, *, limit: int = 25) -> List[dict]:
    min_jobs = _env_int("ETA_HEALING_POISON_MIN_JOBS", 2, 1, 100)
    window_sec = _env_float("ETA_HEALING_POISON_WINDOW_SECONDS", 3600.0, 60.0, 86400.0)
    rows = conn.execute(
        """
        SELECT j.name,
               left(coalesce(j.error, ''), 160) AS error_prefix,
               count(*) AS jobs,
               min(j.updated_at) AS first_failed_at,
               array_agg(j.id ORDER BY j.updated_at DESC) AS job_ids
        FROM public.eta_jobs j
        WHERE j.status = 'failed'
          AND j.attempts >= j.max_attempts
          AND coalesce(j.error, '') NOT LIKE 'Worker lease expired%%'
          AND coalesce(j.error, '') NOT LIKE 'Upstream dependency failed:%%'
          AND j.updated_at >= now() - make_interval(secs => %s)
          AND NOT EXISTS (SELECT 1 FROM public.eta_dead_letters dl WHERE dl.job_id = j.id)
        GROUP BY j.name, left(coalesce(j.error, ''), 160)
        HAVING count(*) >= %s
        ORDER BY count(*) DESC
        LIMIT %s
        """,
        (window_sec, min_jobs, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_requeue_candidates(conn: Any, *, limit: int = 50) -> List[dict]:
    max_heals = _env_int("ETA_HEALING_MAX_REQUEUES", 2, 1, 20)
    window_sec = _env_float("ETA_HEALING_REQUEUE_WINDOW_SECONDS", 86400.0, 60.0, 7 * 86400.0)
    rows = conn.execute(
        """
        SELECT j.id, j.name, j.workload, j.execution_id, j.attempts, j.max_attempts,
               j.heal_count, left(coalesce(j.error, ''), 160) AS error_prefix, j.updated_at
        FROM public.eta_jobs j
        WHERE j.status = 'failed'
          AND j.attempts >= j.max_attempts
          AND j.heal_count < %s
          AND coalesce(j.error, '') LIKE 'Worker lease expired%%'
          AND j.updated_at >= now() - make_interval(secs => %s)
          AND NOT EXISTS (SELECT 1 FROM public.eta_dead_letters dl WHERE dl.job_id = j.id)
        ORDER BY j.updated_at ASC
        LIMIT %s
        """,
        (max_heals, window_sec, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_stuck_queues(conn: Any) -> List[dict]:
    queue_stuck_sec = _env_float("ETA_HEALING_QUEUE_STUCK_SECONDS", 120.0, 5.0, 86400.0)
    worker_stale_sec = _env_float("ETA_HEALING_WORKER_STALE_SECONDS", 45.0, 5.0, 3600.0)
    rows = conn.execute(
        """
        SELECT q.workload,
               count(*) AS queued,
               max(EXTRACT(EPOCH FROM (now() - GREATEST(q.created_at, COALESCE(q.run_after, q.created_at))))) AS oldest_wait_sec
        FROM public.eta_jobs q
        WHERE q.status = 'queued'
          AND (q.run_after IS NULL OR q.run_after <= now())
          AND GREATEST(q.created_at, COALESCE(q.run_after, q.created_at)) < now() - make_interval(secs => %s)
          AND NOT EXISTS (
              SELECT 1 FROM public.eta_job_dependencies d
              JOIN public.eta_jobs p ON p.id = d.depends_on_job_id
              WHERE d.job_id = q.id AND p.status <> 'succeeded'
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.eta_workers w
              WHERE w.workload = q.workload
                AND w.last_heartbeat > now() - make_interval(secs => %s)
          )
        GROUP BY q.workload
        """,
        (queue_stuck_sec, worker_stale_sec),
    ).fetchall()
    return [dict(r) for r in rows]


def detect_schedule_drift(conn: Any) -> List[dict]:
    rows = conn.execute(
        """
        SELECT schedule_key, last_error,
               EXTRACT(EPOCH FROM (now() - next_run_at)) AS overdue_sec
        FROM public.eta_schedules
        WHERE enabled = TRUE
          AND is_orphaned = FALSE
          AND next_run_at <= now()
          AND (lease_expires_at IS NULL OR lease_expires_at <= now())
        ORDER BY next_run_at ASC
        LIMIT 100
        """
    ).fetchall()
    out: List[dict] = []
    for row in rows:
        definition = get_scheduler_definition(str(row["schedule_key"]))
        if definition is None:
            continue
        overdue = float(row.get("overdue_sec") or 0.0)
        if overdue > max(120.0, float(definition.interval_seconds) * 2.0):
            item = dict(row)
            item["interval_seconds"] = definition.interval_seconds
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
def _action_resolved(conn: Any, row: dict) -> bool:
    action = str(row.get("action") or "")
    target_id = str(row.get("target_id") or "")
    evidence = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}

    if action == "repair_execution_state":
        r = conn.execute(
            """
            SELECT e.status,
                   EXISTS (SELECT 1 FROM public.eta_jobs j
                           WHERE j.execution_id = e.id AND j.status IN ('queued', 'running')) AS has_active
            FROM public.eta_executions e WHERE e.id::text = %s
            """,
            (target_id,),
        ).fetchone()
        if not r:
            return True
        return bool(r["has_active"]) or str(r["status"]) not in ("queued", "running")

    if action == "cancel_orphan_children":
        r = conn.execute(
            """
            SELECT 1 FROM public.eta_job_dependencies d
            JOIN public.eta_jobs j ON j.id = d.job_id AND j.status = 'queued'
            WHERE d.depends_on_job_id::text = %s
            LIMIT 1
            """,
            (target_id,),
        ).fetchone()
        return r is None

    if action == "release_tenant_schedule_lease":
        r = conn.execute(
            """
            SELECT lease_expires_at, now() AS db_now
            FROM public.tenant_schedules
            WHERE schema_name = %s AND task_kind = %s AND target_id = %s
            """,
            (str(evidence.get("schema_name") or ""), str(evidence.get("task_kind") or ""), str(evidence.get("target_id") or "")),
        ).fetchone()
        if not r:
            return True
        lease = r.get("lease_expires_at")
        return lease is None or lease > r.get("db_now")

    if action == "quarantine_poison_jobs":
        first_job_id = str(evidence.get("first_job_id") or target_id)
        r = conn.execute(
            "SELECT 1 FROM public.eta_dead_letters WHERE job_id::text = %s LIMIT 1",
            (first_job_id,),
        ).fetchone()
        return r is not None

    if action == "requeue_infra_failed_job":
        r = conn.execute("SELECT status FROM public.eta_jobs WHERE id::text = %s", (target_id,)).fetchone()
        if not r:
            return True
        return str(r["status"]) in ("queued", "running", "succeeded")

    return True


def _verify_due_actions(conn: Any) -> Tuple[int, int]:
    rows = conn.execute(
        """
        SELECT id, action, signal, failure_class, target_type, target_id, evidence, circuit_key
        FROM public.eta_healing_actions
        WHERE outcome = 'applied'
          AND verified_at IS NULL
          AND verify_after IS NOT NULL
          AND verify_after <= now()
        ORDER BY verify_after ASC
        LIMIT 100
        """
    ).fetchall()
    verified = 0
    unresolved = 0
    for row in rows:
        ok = _action_resolved(conn, dict(row))
        outcome = "verified" if ok else "unresolved"
        conn.execute(
            "UPDATE public.eta_healing_actions SET outcome = %s, verified_at = now(), updated_at = now() WHERE id = %s",
            (outcome, row["id"]),
        )
        circuit_key = str(row.get("circuit_key") or row.get("failure_class") or "")
        if ok:
            _close_circuit(conn, circuit_key)
            verified += 1
        else:
            _open_circuit(conn, circuit_key)
            unresolved += 1
            logger.warning(
                "[eta-healing] action did not resolve signal=%s action=%s target=%s; circuit opened for %s",
                row.get("signal"),
                row.get("action"),
                row.get("target_id"),
                circuit_key,
            )
    return verified, unresolved


# ---------------------------------------------------------------------------
# Main pass
# ---------------------------------------------------------------------------
def run_healing_pass(*, mode: Optional[str] = None) -> Dict[str, Any]:
    """Run one advisory-locked detect -> remediate -> verify pass."""
    ensure_tables()
    resolved_mode = normalize_mode(mode) if mode is not None else healing_mode()
    summary: Dict[str, Any] = {
        "mode": resolved_mode,
        "signals": {},
        "applied": 0,
        "dry_run": 0,
        "alerts": 0,
        "skipped_circuit": 0,
        "capped": 0,
        "verified": 0,
        "unresolved": 0,
    }
    if resolved_mode == "off":
        return summary

    cooldown = _env_float("ETA_HEALING_COOLDOWN_SECONDS", 300.0, 1.0, 86400.0)
    verify_sec = _env_float("ETA_HEALING_VERIFY_SECONDS", 90.0, 1.0, 3600.0)
    budget = {"left": _env_int("ETA_HEALING_MAX_ACTIONS_PER_PASS", 25, 1, 500)}
    jitter = _env_float("ETA_HEALING_REQUEUE_JITTER_SECONDS", 5.0, 0.0, 300.0)
    max_heals = _env_int("ETA_HEALING_MAX_REQUEUES", 2, 1, 20)

    try:
        with eta_connect() as conn:
            with conn.transaction():
                locked = conn.execute(
                    "SELECT pg_try_advisory_xact_lock(%s) AS ok", (HEALING_LOCK_KEY,)
                ).fetchone()
                if not locked or not locked.get("ok"):
                    summary["skipped"] = "locked"
                    return summary

                summary["verified"], summary["unresolved"] = _verify_due_actions(conn)

                signals = {
                    "execution_drift": detect_execution_drift(conn),
                    "orphan_children": detect_orphan_children(conn),
                    "expired_schedule_leases": detect_expired_schedule_leases(conn),
                    "poison_signatures": detect_poison_groups(conn),
                    "requeue_candidates": detect_requeue_candidates(conn),
                    "stuck_queues": detect_stuck_queues(conn),
                    "schedule_drift": detect_schedule_drift(conn),
                }
                summary["signals"] = {k: len(v) for k, v in signals.items()}
                _set_signal_gauges(summary["signals"])

                # 1. Execution state drift repair.
                for s in signals["execution_drift"]:
                    eid = str(s["id"])
                    action = "repair_execution_state"
                    if _recently_handled(conn, signal="execution_drift", target_type="execution", target_id=eid, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {"status": s.get("status"), "total_jobs": s.get("total_jobs")}
                    reason = "Execution is active with no queued or running jobs"
                    if resolved_mode == "dry_run":
                        _audit(conn, signal="execution_drift", failure_class="execution_state_drift", target_type="execution", target_id=eid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="dry_run")
                        summary["dry_run"] += 1
                        continue
                    if _circuit_blocked(conn, "execution_drift"):
                        _audit(conn, signal="execution_drift", failure_class="execution_state_drift", target_type="execution", target_id=eid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="skipped_circuit", circuit_key="execution_drift")
                        summary["skipped_circuit"] += 1
                        continue
                    if budget["left"] <= 0:
                        summary["capped"] += 1
                        continue
                    update_execution_state(conn, s["id"])
                    _audit(conn, signal="execution_drift", failure_class="execution_state_drift", target_type="execution", target_id=eid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="applied", circuit_key="execution_drift", verify_after_sec=verify_sec)
                    budget["left"] -= 1
                    summary["applied"] += 1

                # 2. Orphan queued DAG children of failed/cancelled parents.
                for s in signals["orphan_children"]:
                    pid = str(s["parent_id"])
                    action = "cancel_orphan_children"
                    if _recently_handled(conn, signal="orphan_children", target_type="job", target_id=pid, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {"parent_status": s.get("parent_status"), "execution_id": str(s.get("execution_id") or "")}
                    reason = f"Queued child still waits on {s.get('parent_status')} parent {pid}"
                    if resolved_mode == "dry_run":
                        _audit(conn, signal="orphan_children", failure_class="orphan_dag_child", target_type="job", target_id=pid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="dry_run")
                        summary["dry_run"] += 1
                        continue
                    if _circuit_blocked(conn, "orphan_dag_children"):
                        _audit(conn, signal="orphan_children", failure_class="orphan_dag_child", target_type="job", target_id=pid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="skipped_circuit", circuit_key="orphan_dag_children")
                        summary["skipped_circuit"] += 1
                        continue
                    if budget["left"] <= 0:
                        summary["capped"] += 1
                        continue
                    cancel_descendants(conn, job_id=s["parent_id"], error_message=f"Upstream dependency failed: {pid}")
                    if s.get("execution_id") is not None:
                        update_execution_state(conn, s["execution_id"])
                    _audit(conn, signal="orphan_children", failure_class="orphan_dag_child", target_type="job", target_id=pid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="applied", circuit_key="orphan_dag_children", verify_after_sec=verify_sec)
                    budget["left"] -= 1
                    summary["applied"] += 1

                # 3. Release leases left behind by a crashed scheduler on tenant_schedules.
                for s in signals["expired_schedule_leases"]:
                    tid = f"{s.get('schema_name')}:{s.get('task_kind')}:{s.get('target_id')}"
                    action = "release_tenant_schedule_lease"
                    if _recently_handled(conn, signal="expired_schedule_leases", target_type="tenant_schedule", target_id=tid, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {
                        "schema_name": s.get("schema_name"),
                        "task_kind": s.get("task_kind"),
                        "target_id": str(s.get("target_id") or ""),
                        "lease_owner": s.get("lease_owner"),
                        "lease_age_sec": s.get("lease_age_sec"),
                    }
                    reason = "Tenant schedule lease expired; releasing for retry"
                    if resolved_mode == "dry_run":
                        _audit(conn, signal="expired_schedule_leases", failure_class="tenant_schedule_lease_expired", target_type="tenant_schedule", target_id=tid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="dry_run")
                        summary["dry_run"] += 1
                        continue
                    if _circuit_blocked(conn, "tenant_schedule_lease"):
                        _audit(conn, signal="expired_schedule_leases", failure_class="tenant_schedule_lease_expired", target_type="tenant_schedule", target_id=tid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="skipped_circuit", circuit_key="tenant_schedule_lease")
                        summary["skipped_circuit"] += 1
                        continue
                    if budget["left"] <= 0:
                        summary["capped"] += 1
                        continue
                    cur = conn.execute(
                        """
                        UPDATE public.tenant_schedules
                        SET lease_owner = '', lease_expires_at = NULL, updated_at = now()
                        WHERE schema_name = %s AND task_kind = %s AND target_id = %s
                          AND lease_expires_at IS NOT NULL AND lease_expires_at < now()
                        """,
                        (str(s.get("schema_name") or ""), str(s.get("task_kind") or ""), str(s.get("target_id") or "")),
                    )
                    if int(cur.rowcount or 0) > 0:
                        _audit(conn, signal="expired_schedule_leases", failure_class="tenant_schedule_lease_expired", target_type="tenant_schedule", target_id=tid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="applied", circuit_key="tenant_schedule_lease", verify_after_sec=verify_sec)
                        budget["left"] -= 1
                        summary["applied"] += 1

                # 4. Quarantine poison job signatures into the dead-letter table.
                for s in signals["poison_signatures"]:
                    name = str(s.get("name") or "")
                    err = str(s.get("error_prefix") or "")
                    signature = f"{name}|{err}"[:300]
                    job_ids = [str(x) for x in (s.get("job_ids") or [])]
                    if not job_ids:
                        continue
                    action = "quarantine_poison_jobs"
                    if _recently_handled(conn, signal="poison_signatures", target_type="job_signature", target_id=signature, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {"job_name": name, "error_prefix": err, "jobs": int(s.get("jobs") or len(job_ids)), "job_ids": job_ids[:25], "first_job_id": job_ids[0]}
                    reason = f"{len(job_ids)} terminally failed job(s) share error signature"
                    circuit_key = f"poison:{signature}"[:300]
                    if resolved_mode == "dry_run":
                        _audit(conn, signal="poison_signatures", failure_class="poison_signature", target_type="job_signature", target_id=signature, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="dry_run")
                        summary["dry_run"] += 1
                        continue
                    if _circuit_blocked(conn, circuit_key):
                        _audit(conn, signal="poison_signatures", failure_class="poison_signature", target_type="job_signature", target_id=signature, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="skipped_circuit", circuit_key=circuit_key)
                        summary["skipped_circuit"] += 1
                        continue
                    if budget["left"] <= 0:
                        summary["capped"] += 1
                        continue
                    inserted = 0
                    for jid in job_ids[:50]:
                        cur = conn.execute(
                            """
                            INSERT INTO public.eta_dead_letters (job_id, signature, job_name, reason, payload)
                            SELECT j.id, %s, j.name, coalesce(j.error, ''), j.payload
                            FROM public.eta_jobs j
                            WHERE j.id = %s AND j.status = 'failed'
                            ON CONFLICT (job_id) DO NOTHING
                            """,
                            (signature, jid),
                        )
                        inserted += int(cur.rowcount or 0)
                    if inserted > 0:
                        _audit(conn, signal="poison_signatures", failure_class="poison_signature", target_type="job_signature", target_id=signature, action=action, reason=reason, evidence={**evidence, "quarantined": inserted}, mode=resolved_mode, outcome="applied", circuit_key=circuit_key, verify_after_sec=verify_sec)
                        budget["left"] -= 1
                        summary["applied"] += 1

                # 5. Bounded infra-only requeue (lease expiry / OOM / deploy kill), CAS-fenced.
                for s in signals["requeue_candidates"]:
                    jid = str(s["id"])
                    action = "requeue_infra_failed_job"
                    name = str(s.get("name") or "")
                    err = str(s.get("error_prefix") or "")
                    signature = f"{name}|{err}"[:300]
                    circuit_key = f"requeue:{signature}"[:300]
                    if _recently_handled(conn, signal="requeue_candidates", target_type="job", target_id=jid, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {
                        "job_name": name,
                        "attempts": int(s.get("attempts") or 0),
                        "max_attempts": int(s.get("max_attempts") or 0),
                        "heal_count": int(s.get("heal_count") or 0),
                        "max_heals": max_heals,
                        "error_prefix": err,
                    }
                    reason = "Infra-class failure (worker lease expired); bounded requeue within heal budget"
                    if resolved_mode == "dry_run":
                        _audit(conn, signal="requeue_candidates", failure_class="infra_transient_failure", target_type="job", target_id=jid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="dry_run")
                        summary["dry_run"] += 1
                        continue
                    if _circuit_blocked(conn, circuit_key):
                        _audit(conn, signal="requeue_candidates", failure_class="infra_transient_failure", target_type="job", target_id=jid, action=action, reason=reason, evidence=evidence, mode=resolved_mode, outcome="skipped_circuit", circuit_key=circuit_key)
                        summary["skipped_circuit"] += 1
                        continue
                    if budget["left"] <= 0:
                        summary["capped"] += 1
                        continue
                    delay = random.uniform(0.0, jitter) if jitter > 0 else 0.0
                    row = conn.execute(
                        """
                        UPDATE public.eta_jobs
                        SET status = 'queued',
                            error = NULL,
                            run_after = now() + make_interval(secs => %s),
                            locked_by = NULL,
                            locked_at = NULL,
                            lease_id = NULL,
                            lease_expires_at = NULL,
                            heal_count = heal_count + 1,
                            updated_at = now()
                        WHERE id = %s
                          AND status = 'failed'
                          AND attempts = %s
                          AND heal_count = %s
                          AND lease_id IS NULL
                        RETURNING workload, execution_id, heal_count
                        """,
                        (delay, s["id"], int(s.get("attempts") or 0), int(s.get("heal_count") or 0)),
                    ).fetchone()
                    if not row:
                        continue
                    if row.get("execution_id") is not None:
                        update_execution_state(conn, row["execution_id"])
                    notify_workload(conn, str(row.get("workload") or "io"))
                    _audit(conn, signal="requeue_candidates", failure_class="infra_transient_failure", target_type="job", target_id=jid, action=action, reason=reason, evidence={**evidence, "new_heal_count": int(row.get("heal_count") or 0)}, mode=resolved_mode, outcome="applied", circuit_key=circuit_key, verify_after_sec=verify_sec)
                    budget["left"] -= 1
                    summary["applied"] += 1

                # 6. Alerts (never mutate): stuck queues with no live worker, overdue schedules.
                for s in signals["stuck_queues"]:
                    wl = str(s.get("workload") or "")
                    action = "alert_no_worker"
                    if _recently_handled(conn, signal="stuck_queues", target_type="workload", target_id=wl, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {"queued": int(s.get("queued") or 0), "oldest_wait_sec": float(s.get("oldest_wait_sec") or 0.0)}
                    _audit(conn, signal="stuck_queues", failure_class="no_worker_presence", target_type="workload", target_id=wl, action=action, reason="Queued jobs aged past threshold with no fresh worker heartbeat for workload", evidence=evidence, mode=resolved_mode, outcome="escalated")
                    summary["alerts"] += 1
                for s in signals["schedule_drift"]:
                    key = str(s.get("schedule_key") or "")
                    action = "alert_schedule_overdue"
                    if _recently_handled(conn, signal="schedule_drift", target_type="schedule", target_id=key, action=action, cooldown_sec=cooldown):
                        continue
                    evidence = {"overdue_sec": float(s.get("overdue_sec") or 0.0), "interval_seconds": int(s.get("interval_seconds") or 0), "last_error": s.get("last_error")}
                    _audit(conn, signal="schedule_drift", failure_class="scheduler_overdue", target_type="schedule", target_id=key, action=action, reason="Schedule overdue beyond two intervals with no active lease", evidence=evidence, mode=resolved_mode, outcome="escalated")
                    summary["alerts"] += 1
    except Exception as exc:
        logger.exception("[eta-healing] pass failed; no action committed")
        summary["error"] = repr(exc)
        return summary

    if summary["applied"] or summary["dry_run"] or summary["alerts"] or summary["unresolved"]:
        logger.info(
            "[eta-healing] mode=%s signals=%s applied=%d dry_run=%d alerts=%d verified=%d unresolved=%d capped=%d skipped_circuit=%d",
            summary["mode"],
            summary["signals"],
            summary["applied"],
            summary["dry_run"],
            summary["alerts"],
            summary["verified"],
            summary["unresolved"],
            summary["capped"],
            summary["skipped_circuit"],
        )
    return summary
