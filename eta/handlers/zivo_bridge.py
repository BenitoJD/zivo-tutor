"""Canonical mapping of Zivo job kinds to ETA workloads (CPU vs IO) + bridge runner."""
from __future__ import annotations

import logging
from typing import Dict

from eta.context import get_cancel_event
from eta.models import JobPriority, JobWorkload

logger = logging.getLogger(__name__)

# Heavy subprocess workloads (headless Chromium for diagram checking, ffmpeg for
# audio/audiobook conversion & stitching) MUST run on the memory-capped CPU pool.
ZIVO_KIND_WORKLOAD: Dict[str, JobWorkload] = {
    # IO-bound cloud LLM / API / TTS jobs -> zivo-worker-io
    "notes_generate": JobWorkload.io,
    "pregen_hint": JobWorkload.io,
    "quiz_pack_generate": JobWorkload.io,
    "mnemonic_weave": JobWorkload.io,
    "mcq_generate": JobWorkload.io,
    "audio_lesson": JobWorkload.io,
    # CPU / subprocess jobs (Chromium, ffmpeg, WAV assembly) -> zivo-worker-cpu
    "diagram": JobWorkload.cpu,
    "diagram_studio_generate": JobWorkload.cpu,
    "diagram_studio_refine": JobWorkload.cpu,
    "audio_ingest": JobWorkload.cpu,
    "audiobook_build": JobWorkload.cpu,
}

ZIVO_KIND_PRIORITY: Dict[str, JobPriority] = {
    "diagram_studio_generate": JobPriority.HIGH,
    "diagram_studio_refine": JobPriority.HIGH,
    "diagram": JobPriority.HIGH,
    "notes_generate": JobPriority.MEDIUM,
    "quiz_pack_generate": JobPriority.MEDIUM,
    "mnemonic_weave": JobPriority.MEDIUM,
    "pregen_hint": JobPriority.MEDIUM,
    "audio_ingest": JobPriority.MEDIUM,
    "audio_lesson": JobPriority.MEDIUM,
    "audiobook_build": JobPriority.LOW,
    "mcq_generate": JobPriority.LOW,
}

ZIVO_KIND_LEASE_SEC: Dict[str, float] = {
    "diagram": 180.0,
    "diagram_studio_generate": 180.0,
    "diagram_studio_refine": 180.0,
    "audio_ingest": 300.0,
    "audio_lesson": 300.0,
    "audiobook_build": 600.0,
    "mcq_generate": 300.0,
}


def eta_job_name_for_zivo_kind(kind: str) -> str:
    return f"zivo.job.{str(kind or '').strip()}"


def workload_for_zivo_kind(kind: str) -> JobWorkload:
    return ZIVO_KIND_WORKLOAD.get(str(kind or "").strip(), JobWorkload.io)


def priority_for_zivo_kind(kind: str) -> JobPriority:
    return ZIVO_KIND_PRIORITY.get(str(kind or "").strip(), JobPriority.MEDIUM)


def ensure_zivo_handlers_registered() -> None:
    """Register Zivo's studio, MCQ, audio, and audiobook handlers in ``job_runner``."""
    import mcq_jobs
    import mcq_studio
    import studio_jobs
    import tutor_harness

    tutor_harness.set_mcq_studio_system_prompt(mcq_studio.MCQ_STUDIO_SYSTEM)
    studio_jobs.ensure_handlers()
    mcq_jobs.ensure_handlers()


def dispatch_to_eta(schema: str, kind: str, row: dict, payload: dict, *, dedupe_key: str = "", conn=None):
    """Route every submitted Zivo job to its native multi-step ETA DAG when applicable."""
    import eta

    job_id = str(row["id"])
    clean_kind = str(kind or "").strip()
    if clean_kind == "diagram":
        from eta.workflows.inline_diagram_dag import submit_inline_diagram_dag
        return submit_inline_diagram_dag(schema, job_id, payload, conn=conn)
    if clean_kind == "audio_ingest":
        from eta.workflows.audio_ingest_dag import submit_audio_ingest_dag
        return submit_audio_ingest_dag(schema, job_id, payload, conn=conn)
    if clean_kind == "audiobook_build":
        from eta.workflows.audiobook_dag import submit_audiobook_dag
        ex = submit_audiobook_dag(schema, job_id, payload, conn=conn)
        if ex is not None:
            return ex
    if clean_kind == "diagram_studio_generate":
        from eta.workflows.diagram_dag import submit_diagram_studio_dag
        return submit_diagram_studio_dag(schema, job_id, payload, conn=conn)
    if clean_kind == "diagram_studio_refine":
        from eta.workflows.diagram_refine_dag import submit_diagram_refine_dag
        return submit_diagram_refine_dag(schema, job_id, payload, conn=conn)
    if clean_kind == "audio_lesson":
        from eta.workflows.audio_lesson_dag import submit_audio_lesson_dag
        ex = submit_audio_lesson_dag(schema, job_id, payload, conn=conn)
        if ex is not None:
            return ex
    if clean_kind == "mcq_generate":
        from eta.workflows.mcq_group import submit_mcq_dag
        ex = submit_mcq_dag(schema, job_id, payload, dedupe_key=dedupe_key, conn=conn)
        if ex is not None:
            return ex

    return eta.submit_job(
        name=eta_job_name_for_zivo_kind(clean_kind),
        payload={"schema_name": schema, "job_id": job_id, "kind": clean_kind},
        conn=conn,
        schema_name=schema,
        workload=workload_for_zivo_kind(clean_kind),
        priority=priority_for_zivo_kind(clean_kind),
        dedupe_key=f"legacy:{job_id}",
    )


def run_bridged_zivo_job(payload: dict) -> dict:
    """Execute one tenant ``jobs`` row inside the active ETA worker slot.

    Enforces ``ZIVO_PI_MAX_PER_TENANT`` by deferring (without burning an
    attempt) when the tenant already hit its concurrency cap, and mirrors
    terminal tenant ``jobs`` failures onto ``eta_jobs``.
    """
    import threading
    import job_runner
    from eta.worker_core import EtaDeferredError, EtaTerminalError

    schema = str(payload.get("schema_name") or payload.get("schema") or "public").strip()
    job_id = str(payload.get("job_id") or "").strip()
    if not job_id:
        raise ValueError("Missing job_id in bridged Zivo job payload")
    ensure_zivo_handlers_registered()
    cancel_event = get_cancel_event() or threading.Event()
    if job_runner.running_count(schema) >= job_runner._max_per_tenant():
        raise EtaDeferredError(f"Tenant {schema} at concurrency cap", delay_sec=2.0)
    row = job_runner.claim_by_id(schema, job_id, enforce_tenant_cap=True)
    if row is None:
        existing = job_runner.get(schema, job_id)
        if existing and str(existing.get("status") or "") == "pending" and not existing.get("cancel_requested"):
            raise EtaDeferredError(f"Tenant {schema} at concurrency cap", delay_sec=2.0)
        return {"ok": True, "skipped": True, "schema": schema, "job_id": job_id}
    job_runner.run_claimed_job(schema, row, cancel_event)
    final = job_runner.get(schema, job_id) or {}
    final_status = str(final.get("status") or "")
    if final_status == "failed":
        raise EtaTerminalError(str(final.get("error") or "Tenant job failed"))
    return {
        "ok": final_status != "failed",
        "skipped": False,
        "status": final_status,
        "schema": schema,
        "job_id": job_id,
        "kind": str(row.get("kind") or ""),
    }
