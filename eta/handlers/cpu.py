"""ETA CPU workload handlers (bounded concurrency, Chromium / ffmpeg / audio)."""
from __future__ import annotations

from pydantic import BaseModel

from eta.handlers.zivo_bridge import (
    ZIVO_KIND_LEASE_SEC,
    ZIVO_KIND_PRIORITY,
    ZIVO_KIND_WORKLOAD,
    eta_job_name_for_zivo_kind,
    run_bridged_zivo_job,
)
from eta.models import JobWorkload
from eta.registry import eta


class ZivoLegacyJobPayload(BaseModel):
    schema_name: str = "public"
    job_id: str
    kind: str = ""


def _register_cpu_bridge_handlers() -> None:
    for kind, wl in ZIVO_KIND_WORKLOAD.items():
        if wl != JobWorkload.cpu:
            continue
        name = eta_job_name_for_zivo_kind(kind)
        prio = ZIVO_KIND_PRIORITY.get(kind)
        lease = ZIVO_KIND_LEASE_SEC.get(kind)

        @eta(
            name=name,
            workload=JobWorkload.cpu,
            priority=prio,
            input_model=ZivoLegacyJobPayload,
            max_attempts=2,
            lease_sec=lease,
        )
        def _handler(payload: ZivoLegacyJobPayload) -> dict:
            return run_bridged_zivo_job(payload.model_dump())

    from eta.workflows import audio_ingest_dag, audiobook_dag, diagram_dag, inline_diagram_dag

    @eta(name=audio_ingest_dag.NODE_NORMALIZE, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0)
    def _audio_normalize(payload: dict) -> dict:
        return audio_ingest_dag.handle_audio_normalize_cpu(payload)

    @eta(name=audiobook_dag.NODE_ENCODE, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0)
    def _audiobook_encode(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_encode_cpu(payload)

    @eta(name=diagram_dag.NODE_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=180.0)
    def _diagram_verify(payload: dict) -> dict:
        return diagram_dag.handle_diagram_verify_cpu(payload)

    @eta(name=inline_diagram_dag.NODE_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0)
    def _inline_diagram_verify(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_verify_cpu(payload)

    @eta(name=inline_diagram_dag.NODE_REPAIR_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0)
    def _inline_diagram_repair_verify(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_repair_verify_cpu(payload)

    from eta.workflows import ops_and_ingest

    @eta(name=ops_and_ingest.NODE_ASR_CONVERT, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0)
    def _asr_convert(payload: dict) -> dict:
        return ops_and_ingest.handle_asr_convert_cpu(payload)

    @eta(name=ops_and_ingest.NODE_FILE_EXTRACT, workload=JobWorkload.cpu, max_attempts=2, lease_sec=180.0)
    def _file_extract(payload: dict) -> dict:
        return ops_and_ingest.handle_file_extract_cpu(payload)

    @eta(name=ops_and_ingest.NODE_UPLOAD_DOC, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0)
    def _upload_doc(payload: dict) -> dict:
        return ops_and_ingest.handle_upload_doc_cpu(payload)


_register_cpu_bridge_handlers()
