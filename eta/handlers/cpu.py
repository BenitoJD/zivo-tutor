"""ETA CPU workload handlers (bounded concurrency, Chromium / ffmpeg / audio)."""
from __future__ import annotations

from pydantic import BaseModel

from eta.models import JobWorkload
from eta.registry import eta


def _register_cpu_bridge_handlers() -> None:
    from eta.workflows import audio_ingest_dag, audiobook_dag, diagram_dag, inline_diagram_dag

    @eta(name=audio_ingest_dag.NODE_NORMALIZE, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0, timeout_sec=600.0)
    def _audio_normalize(payload: dict) -> dict:
        return audio_ingest_dag.handle_audio_normalize_cpu(payload)

    @eta(name=audiobook_dag.NODE_ENCODE, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0, timeout_sec=600.0)
    def _audiobook_encode(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_encode_cpu(payload)

    @eta(name=diagram_dag.NODE_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=180.0, timeout_sec=300.0)
    def _diagram_verify(payload: dict) -> dict:
        return diagram_dag.handle_diagram_verify_cpu(payload)

    @eta(name=inline_diagram_dag.NODE_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _inline_diagram_verify(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_verify_cpu(payload)

    @eta(name=inline_diagram_dag.NODE_REPAIR_VERIFY, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _inline_diagram_repair_verify(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_repair_verify_cpu(payload)

    from eta.workflows import ops_and_ingest

    @eta(name=ops_and_ingest.NODE_DATA_TASK_CPU, workload=JobWorkload.cpu, max_attempts=1, lease_sec=900.0, timeout_sec=900.0)
    def _data_task_cpu(payload: dict) -> dict:
        return ops_and_ingest.handle_data_task_cpu(payload)

    from eta.workflows import mcq_analyze

    @eta(name=mcq_analyze.NODE_MCQ_ANALYZE_CPU, workload=JobWorkload.cpu, max_attempts=1, lease_sec=180.0, timeout_sec=300.0)
    def _mcq_analyze_cpu(payload: dict) -> dict:
        return mcq_analyze.handle_mcq_analyze_cpu(payload)

    from eta.workflows import learning_verify

    @eta(name=learning_verify.NODE_LEARNING_VERIFY_CPU, workload=JobWorkload.cpu, max_attempts=1, lease_sec=120.0, timeout_sec=180.0)
    def _learning_verify_cpu(payload: dict) -> dict:
        return learning_verify.handle_learning_verify_cpu(payload)

    from eta.workflows import blog_publish

    @eta(name=blog_publish.NODE_BLOG_PUBLISH_CPU, workload=JobWorkload.cpu, max_attempts=1, lease_sec=900.0, timeout_sec=900.0)
    def _blog_publish_cpu(payload: dict) -> dict:
        return blog_publish.handle_blog_publish_cpu(payload)

    @eta(name=ops_and_ingest.NODE_ASR_CONVERT, workload=JobWorkload.cpu, max_attempts=2, lease_sec=120.0, timeout_sec=300.0)
    def _asr_convert(payload: dict) -> dict:
        return ops_and_ingest.handle_asr_convert_cpu(payload)

    @eta(name=ops_and_ingest.NODE_FILE_EXTRACT, workload=JobWorkload.cpu, max_attempts=2, lease_sec=180.0, timeout_sec=300.0)
    def _file_extract(payload: dict) -> dict:
        return ops_and_ingest.handle_file_extract_cpu(payload)

    @eta(name=ops_and_ingest.NODE_UPLOAD_DOC, workload=JobWorkload.cpu, max_attempts=2, lease_sec=300.0, timeout_sec=600.0)
    def _upload_doc(payload: dict) -> dict:
        return ops_and_ingest.handle_upload_doc_cpu(payload)


_register_cpu_bridge_handlers()
