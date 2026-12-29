#!/usr/bin/env python3
"""User-facing Zivo background jobs backed exclusively by native ETA executions.

Every public job is one ETA execution whose name carries its logical kind
(``zivo.<kind>:<suffix>``). Single-step jobs are one-node DAGs, while audio,
audiobook, MCQ and diagram workflows keep their multi-step CPU/IO DAGs.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import tenant
from eta.db import eta_connect
from eta.executions import (
    cancel_execution,
    get_execution,
    list_execution_jobs,
    submit_dag,
)
from eta.models import EtaExecution, EtaExecutionStatus, EtaJob, JobPriority, JobStatus, JobWorkload
from eta.spec import EtaDagNode, EtaDagSpec

ALLOWED_KINDS = (
    "diagram",
    "notes_generate",
    "diagram_studio_generate",
    "diagram_studio_refine",
    "pregen_hint",
    "quiz_pack_generate",
    "mnemonic_weave",
    "mcq_generate",
    "audio_ingest",
    "audio_lesson",
    "audiobook_build",
)
ALLOWED_STATUSES = ("pending", "running", "ready", "failed", "cancelled")
TERMINAL_STATUSES = ("ready", "failed", "cancelled")

_SINGLE_STEP_HANDLERS = {
    "notes_generate": "zivo.studio.notes_generate",
    "pregen_hint": "zivo.studio.pregen_hint",
    "quiz_pack_generate": "zivo.studio.quiz_pack_generate",
    "mnemonic_weave": "zivo.studio.mnemonic_weave",
}
_SINGLE_STEP_PRIORITY = {
    "notes_generate": JobPriority.MEDIUM,
    "pregen_hint": JobPriority.MEDIUM,
    "quiz_pack_generate": JobPriority.MEDIUM,
    "mnemonic_weave": JobPriority.MEDIUM,
}
_DEFAULT_MAX_ATTEMPTS = {
    "notes_generate": 1,
    "pregen_hint": 1,
    "quiz_pack_generate": 2,
    "mnemonic_weave": 2,
}

_STATUS_ALIASES = {
    "pending": "pending",
    "queued": "pending",
    "running": "running",
    "ready": "ready",
    "succeeded": "ready",
    "failed": "failed",
    "partial_failed": "failed",
    "cancelled": "cancelled",
}


class JobFailed(RuntimeError):
    """Handler-raised job failure marker with an optional bounded result payload."""

    def __init__(self, message: Any = "job failed", *, result: Optional[Dict[str, Any]] = None):
        super().__init__(str(message or "job failed"))
        self.result = result if isinstance(result, dict) else None


def _resolve_schema(schema: Optional[str]) -> str:
    if schema and tenant.valid_schema(schema):
        return str(schema)
    cur = tenant.current_schema()
    return cur if tenant.valid_schema(cur) else "public"


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.isoformat()
        return value.isoformat()
    return str(value)


def _execution_kind(name: Any) -> Optional[str]:
    raw = str(name or "")
    if not raw.startswith("zivo.") or ":" not in raw:
        return None
    prefix = raw.split(":", 1)[0]
    kind = prefix[len("zivo."):]
    return kind if kind in ALLOWED_KINDS else None


def _parse_uuid(value: Any) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None


def _final_job(jobs: Sequence[EtaJob]) -> Optional[EtaJob]:
    if not jobs:
        return None
    by_key = {str(j.node_key or ""): j for j in jobs}
    for key in ("finalize", "run", "transcribe"):
        if key in by_key:
            return by_key[key]
    return list(jobs)[-1]


def _public_status(ex: EtaExecution, final: Optional[EtaJob]) -> str:
    native = ex.status.value
    result = final.result if final is not None and isinstance(final.result, dict) else {}
    if bool(getattr(ex, "cancel_requested", False)) and native in ("cancelled", "partial_failed", "failed", "succeeded"):
        if str(result.get("error_code") or "") == "timeout":
            return "failed"
        return "cancelled"
    if native == "queued":
        return "pending"
    if native == "running":
        return "running"
    if native == "cancelled":
        return "cancelled"
    if native == "failed":
        if result.get("cancelled"):
            return "cancelled"
        return "failed"
    if native == "partial_failed":
        if final is not None and final.status == JobStatus.succeeded:
            if result.get("cancelled"):
                return "cancelled"
            if result.get("ok") is False or str(result.get("status") or "").lower() == "failed":
                return "failed"
            return "ready"
        return "failed"
    if native == "succeeded":
        if result.get("cancelled"):
            return "cancelled"
        if result.get("ok") is False or str(result.get("status") or "").lower() == "failed":
            return "failed"
        return "ready"
    return "failed"


def _public_error(ex: EtaExecution, jobs: Sequence[EtaJob], final: Optional[EtaJob], status: str) -> str:
    result = final.result if final is not None and isinstance(final.result, dict) else {}
    if status == "failed":
        for candidate in (result.get("error"), ex.error):
            if candidate:
                return str(candidate)
        for job in jobs:
            if job.status == JobStatus.failed and job.error:
                return str(job.error)
        if final is not None and final.status == JobStatus.cancelled and final.error:
            return str(final.error)
        if final is not None and final.error:
            return str(final.error)
        return "Job failed"
    if status == "cancelled":
        return str(result.get("error") or "Cancelled") if result.get("error") else ""
    for candidate in (result.get("error"), ex.error, final.error if final is not None else None):
        if candidate:
            return str(candidate)
    return ""


def _public_progress(ex: EtaExecution, jobs: Sequence[EtaJob], status: str) -> int:
    if status in TERMINAL_STATUSES:
        return 100
    if status == "pending":
        return 0
    if not jobs:
        return 0
    total = len(jobs)
    values: List[float] = []
    for job in jobs:
        native = job.status.value
        if native in ("succeeded", "failed", "cancelled"):
            values.append(100.0)
        elif native == "running":
            values.append(float(max(1, min(99, int(job.progress or 0) or 5))))
        else:
            values.append(float(max(0, min(99, int(job.progress or 0)))))
    pct = int(round(sum(values) / max(1, total)))
    return max(0, min(99, pct))


def _public_stage(jobs: Sequence[EtaJob], status: str) -> str:
    if status in TERMINAL_STATUSES:
        return ""
    if status == "pending":
        return "queued"
    for job in jobs:
        if job.status == JobStatus.running:
            if job.stage:
                return str(job.stage)[:80]
            key = str(job.node_key or job.name or "running")
            return "finalizing" if key in ("finalize", "run") else key[:80]
    return "running"


def _public_detail(jobs: Sequence[EtaJob]) -> Dict[str, Any]:
    for job in jobs:
        if job.status == JobStatus.running and isinstance(job.detail, dict) and job.detail:
            return dict(job.detail)
    return {}


def _to_public(ex: EtaExecution, jobs: Sequence[EtaJob]) -> Optional[Dict[str, Any]]:
    kind = _execution_kind(ex.name)
    if kind is None:
        return None
    final = _final_job(jobs)
    status = _public_status(ex, final)
    result = final.result if final is not None and isinstance(final.result, dict) else None
    cancel_requested = bool(
        getattr(ex, "cancel_requested", False)
        or ex.status == EtaExecutionStatus.cancelled
        or any(bool(j.cancel_requested) for j in jobs)
    )
    started_values = [j.started_at for j in jobs if j.started_at is not None]
    finished_values = [j.finished_at for j in jobs if j.finished_at is not None]
    started_at = min(started_values) if started_values else None
    finished_at = ex.completed_at or (max(finished_values) if finished_values else None)
    attempts = max((int(j.attempts or 0) for j in jobs), default=0)
    max_attempts = max((int(j.max_attempts or 1) for j in jobs), default=1)
    dedupe_key = next((str(j.dedupe_key) for j in jobs if j.dedupe_key), None)
    return {
        "id": str(ex.id),
        "kind": kind,
        "status": status,
        "progress": _public_progress(ex, jobs, status),
        "result": result,
        "error": _public_error(ex, jobs, final, status),
        "stage": _public_stage(jobs, status),
        "detail": _public_detail(jobs),
        "cancel_requested": cancel_requested,
        "attempts": attempts,
        "max_attempts": max_attempts,
        "dedupe_key": dedupe_key,
        "created_at": _iso(ex.created_at),
        "started_at": _iso(started_at),
        "finished_at": _iso(finished_at),
        "updated_at": _iso(ex.updated_at),
    }


def _load_view(schema: str, execution_id: str | uuid.UUID) -> Optional[Dict[str, Any]]:
    eid = _parse_uuid(execution_id)
    if eid is None:
        return None
    ex = get_execution(eid, schema_name=schema)
    if ex is None or _execution_kind(ex.name) is None:
        return None
    jobs = list_execution_jobs(eid, schema_name=schema)
    return _to_public(ex, jobs)


def get(schema: Optional[str], job_id: Any) -> Optional[Dict[str, Any]]:
    return _load_view(_resolve_schema(schema), job_id)


def _active_execution_by_dedupe(schema: str, dedupe_key: str, kind: Optional[str] = None) -> Optional[str]:
    if not dedupe_key:
        return None
    try:
        from eta.schema import ensure_tables

        ensure_tables()
        with eta_connect() as conn:
            if kind:
                row = conn.execute(
                    "SELECT j.execution_id FROM public.eta_jobs j "
                    "JOIN public.eta_executions e ON e.id = j.execution_id "
                    "WHERE e.schema_name = %s AND j.dedupe_key = %s "
                    "AND e.name LIKE %s "
                    "AND j.status IN ('queued', 'running') "
                    "ORDER BY j.created_at ASC LIMIT 1",
                    (schema, str(dedupe_key).strip(), f"zivo.{kind}:%"),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT execution_id FROM public.eta_jobs "
                    "WHERE schema_name = %s AND dedupe_key = %s "
                    "AND status IN ('queued', 'running') AND execution_id IS NOT NULL "
                    "ORDER BY created_at ASC LIMIT 1",
                    (schema, str(dedupe_key).strip()),
                ).fetchone()
        return str(row["execution_id"]) if row and row.get("execution_id") is not None else None
    except Exception:
        return None


def list_jobs(
    schema: Optional[str],
    *,
    kind: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    schema = _resolve_schema(schema)
    if kind is not None and kind not in ALLOWED_KINDS:
        raise ValueError("unknown job kind")
    public_status_filter: Optional[str] = None
    if status is not None:
        key = str(status).strip().lower()
        if key not in _STATUS_ALIASES:
            raise ValueError("unknown job status")
        public_status_filter = _STATUS_ALIASES[key]
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if lim < 1 or lim > 500:
        raise ValueError("limit must be between 1 and 500")
    patterns = (
        [f"zivo.{kind}:%"]
        if kind
        else [f"zivo.{k}:%" for k in ALLOWED_KINDS]
    )
    from eta.schema import ensure_tables

    ensure_tables()
    out: List[Dict[str, Any]] = []
    batch = max(200, min(2000, lim * 8))
    cursor_created = None
    cursor_id = None
    with eta_connect() as conn:
        while len(out) < lim:
            base_clauses = ["schema_name = %s", "name LIKE ANY(%s::text[])"]
            base_params: List[Any] = [schema, patterns]
            if cursor_created is not None and cursor_id is not None:
                base_clauses.append("(created_at, id) < (%s, %s)")
                base_params.extend([cursor_created, cursor_id])
            base_params.append(batch)
            rows = conn.execute(
                "SELECT * FROM public.eta_executions WHERE " + " AND ".join(base_clauses)
                + " ORDER BY created_at DESC, id DESC LIMIT %s",
                tuple(base_params),
            ).fetchall()
            if not rows:
                break
            last = rows[-1]
            cursor_created = last.get("created_at")
            cursor_id = last.get("id")
            for row in rows:
                ex = EtaExecution.from_row(row)
                jobs = list_execution_jobs(ex.id, schema_name=schema)
                view = _to_public(ex, jobs)
                if view is None:
                    continue
                if kind is not None and view.get("kind") != kind:
                    continue
                if public_status_filter is not None and view.get("status") != public_status_filter:
                    continue
                out.append(view)
                if len(out) >= lim:
                    break
            if len(rows) < batch:
                break
    return out


def cancel(schema: Optional[str], job_id: Any) -> Optional[Dict[str, Any]]:
    schema = _resolve_schema(schema)
    eid = _parse_uuid(job_id)
    if eid is None:
        return None
    ex = get_execution(eid, schema_name=schema)
    if ex is None or _execution_kind(ex.name) is None:
        return None
    cancelled = cancel_execution(eid, schema_name=schema)
    if cancelled is None:
        return None
    return _load_view(schema, eid)


def active_for_item(schema: Optional[str], kind: str, item_id: Any) -> Optional[str]:
    """Find an active single-step job execution for one payload item id."""
    schema = _resolve_schema(schema)
    if kind not in ALLOWED_KINDS:
        return None
    try:
        from eta.schema import ensure_tables

        ensure_tables()
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT e.id FROM public.eta_executions e "
                "JOIN public.eta_jobs j ON j.execution_id = e.id "
                "WHERE e.schema_name = %s AND e.name LIKE %s "
                "AND e.status IN ('queued', 'running') "
                "AND j.node_key = 'run' AND (j.payload->>'item_id') = %s "
                "ORDER BY e.created_at DESC LIMIT 1",
                (schema, f"zivo.{kind}:%", str(item_id)),
            ).fetchone()
        return str(row["id"]) if row else None
    except Exception:
        return None


def _submit_single(
    schema: str,
    kind: str,
    payload: Dict[str, Any],
    *,
    dedupe_key: Optional[str] = None,
    priority: Optional[JobPriority] = None,
    max_attempts: Optional[int] = None,
    execution_id: Optional[uuid.UUID] = None,
) -> EtaExecution:
    eid = execution_id or uuid.uuid4()
    handler_name = _SINGLE_STEP_HANDLERS[kind]
    node_name = handler_name
    try:
        max_att = int(max_attempts) if max_attempts is not None else _DEFAULT_MAX_ATTEMPTS.get(kind, 1)
    except (TypeError, ValueError):
        max_att = 1
    spec = EtaDagSpec(
        name=f"zivo.{kind}:{eid.hex[:12]}",
        priority=priority or _SINGLE_STEP_PRIORITY.get(kind, JobPriority.MEDIUM),
        nodes=[
            EtaDagNode(
                key="run",
                name=node_name,
                payload=payload,
                workload=JobWorkload.io,
                priority=priority or _SINGLE_STEP_PRIORITY.get(kind, JobPriority.MEDIUM),
                max_attempts=max(1, max_att),
                dedupe_key=dedupe_key or None,
            )
        ],
        edges=[],
    )
    return submit_dag(spec=spec, schema_name=schema, execution_id=eid)


def submit(
    kind: str,
    payload: Any,
    *,
    schema: Optional[str] = None,
    dedupe_key: str = "",
    priority: Optional[JobPriority] = None,
    max_attempts: Optional[int] = None,
    session_id: Optional[str] = None,
    message_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Submit one user-facing Zivo job as a native ETA execution."""
    if kind not in ALLOWED_KINDS:
        raise ValueError("unknown job kind")
    if not isinstance(payload, dict):
        raise ValueError("job payload must be a JSON object")
    schema_name = _resolve_schema(schema)
    clean_payload = dict(payload)
    clean_dedupe = str(dedupe_key or "").strip()
    if clean_dedupe:
        existing_id = _active_execution_by_dedupe(schema_name, clean_dedupe, kind)
        if existing_id:
            existing = _load_view(schema_name, existing_id)
            if existing:
                return existing
    eid = uuid.uuid4()
    try:
        if kind in _SINGLE_STEP_HANDLERS:
            ex = _submit_single(
                schema_name,
                kind,
                clean_payload,
                dedupe_key=clean_dedupe or None,
                priority=priority,
                max_attempts=max_attempts,
                execution_id=eid,
            )
        elif kind == "diagram":
            from eta.workflows.inline_diagram_dag import submit_inline_diagram_dag

            ex = submit_inline_diagram_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "diagram_studio_generate":
            from eta.workflows.diagram_dag import submit_diagram_studio_dag

            ex = submit_diagram_studio_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "diagram_studio_refine":
            from eta.workflows.diagram_refine_dag import submit_diagram_refine_dag

            ex = submit_diagram_refine_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "audio_ingest":
            from eta.workflows.audio_ingest_dag import submit_audio_ingest_dag

            ex = submit_audio_ingest_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "audio_lesson":
            from eta.workflows.audio_lesson_dag import submit_audio_lesson_dag

            ex = submit_audio_lesson_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "audiobook_build":
            from eta.workflows.audiobook_dag import submit_audiobook_dag

            ex = submit_audiobook_dag(schema_name, str(eid), clean_payload, execution_id=eid, dedupe_key=clean_dedupe)
        elif kind == "mcq_generate":
            from eta.workflows.mcq_group import submit_mcq_dag

            ex = submit_mcq_dag(
                schema_name,
                str(eid),
                clean_payload,
                dedupe_key=clean_dedupe,
                execution_id=eid,
            )
        else:  # pragma: no cover - guarded by ALLOWED_KINDS
            raise ValueError("unknown job kind")
    except Exception as exc:
        if clean_dedupe and (
            getattr(exc, "sqlstate", None) == "23505"
            or exc.__class__.__name__ == "UniqueViolation"
        ):
            existing_id = _active_execution_by_dedupe(schema_name, clean_dedupe, kind)
            if existing_id:
                existing = _load_view(schema_name, existing_id)
                if existing:
                    return existing
        raise
    if ex is None:
        raise RuntimeError("Could not queue %s job" % kind)
    view = _load_view(schema_name, ex.id)
    if view is None:
        raise RuntimeError("Could not read queued %s job" % kind)
    return view


def fleet_stats(max_worker_age_sec: int = 60) -> Dict[str, Any]:
    """Queue depth summary from the native ETA jobs ledger."""
    out: Dict[str, Any] = {
        "pending": 0,
        "running": 0,
        "expired_leases": 0,
        "by_lane": {},
        "by_workload": {},
        "active_workers": 0,
        "total_concurrency": 0,
        "active_jobs": 0,
    }
    try:
        from eta.schema import ensure_tables

        ensure_tables()
        with eta_connect() as conn:
            row = conn.execute(
                "SELECT "
                "count(*) FILTER (WHERE status = 'queued') AS pending, "
                "count(*) FILTER (WHERE status = 'running') AS running, "
                "count(*) FILTER (WHERE status = 'running' AND lease_expires_at IS NOT NULL "
                "AND lease_expires_at <= now()) AS expired_leases "
                "FROM public.eta_jobs"
            ).fetchone() or {}
            out["pending"] = int(row.get("pending") or 0)
            out["running"] = int(row.get("running") or 0)
            out["expired_leases"] = int(row.get("expired_leases") or 0)
            rows = conn.execute(
                "SELECT workload, count(*) FILTER (WHERE status = 'queued') AS pending, "
                "count(*) FILTER (WHERE status = 'running') AS running "
                "FROM public.eta_jobs WHERE status IN ('queued', 'running') GROUP BY workload"
            ).fetchall()
            out["by_workload"] = {
                str(r["workload"]): {"pending": int(r["pending"] or 0), "running": int(r["running"] or 0)}
                for r in rows
            }
    except Exception:
        pass
    return out
