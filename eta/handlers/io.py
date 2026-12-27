"""ETA IO workload handlers (high concurrency, cloud LLM / API wait)."""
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


class WebhookDeliverPayload(BaseModel):
    schema_name: str = "public"
    delivery_id: int


def _register_io_bridge_handlers() -> None:
    for kind, wl in ZIVO_KIND_WORKLOAD.items():
        if wl != JobWorkload.io:
            continue
        name = eta_job_name_for_zivo_kind(kind)
        prio = ZIVO_KIND_PRIORITY.get(kind)
        lease = ZIVO_KIND_LEASE_SEC.get(kind)

        @eta(
            name=name,
            workload=JobWorkload.io,
            priority=prio,
            input_model=ZivoLegacyJobPayload,
            max_attempts=2,
            lease_sec=lease,
        )
        def _handler(payload: ZivoLegacyJobPayload) -> dict:
            return run_bridged_zivo_job(payload.model_dump())

    @eta(
        name="zivo.webhook.deliver",
        workload=JobWorkload.io,
        input_model=WebhookDeliverPayload,
        max_attempts=3,
        lease_sec=60.0,
    )
    def _webhook_deliver(payload: WebhookDeliverPayload) -> dict:
        import webhook_queue

        res = webhook_queue.deliver_one(payload.delivery_id, schema=payload.schema_name)
        return {"ok": res is not None, "delivery_id": payload.delivery_id, "result": res}

    from eta.workflows import audio_ingest_dag, audiobook_dag, diagram_dag, mcq_group

    @eta(name=audio_ingest_dag.NODE_TRANSCRIBE, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0)
    def _audio_transcribe(payload: dict) -> dict:
        return audio_ingest_dag.handle_audio_transcribe_io(payload)

    @eta(name=audiobook_dag.NODE_PREPARE, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0)
    def _audiobook_prepare(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_prepare_io(payload)

    @eta(name=audiobook_dag.NODE_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=600.0)
    def _audiobook_synth(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_synth_io(payload)

    @eta(name=audiobook_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _audiobook_finalize(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_finalize_io(payload)

    @eta(name=diagram_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0)
    def _diagram_draft(payload: dict) -> dict:
        return diagram_dag.handle_diagram_draft_io(payload)

    @eta(name=diagram_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _diagram_finalize(payload: dict) -> dict:
        return diagram_dag.handle_diagram_finalize_io(payload)

    @eta(name=mcq_group.NODE_BATCH, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0)
    def _mcq_batch(payload: dict) -> dict:
        return mcq_group.handle_mcq_batch_io(payload)

    @eta(name=mcq_group.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _mcq_finalize(payload: dict) -> dict:
        return mcq_group.handle_mcq_finalize_io(payload)

    from eta.workflows import async_ops, chat_turn, learning_action, prewarm, research_dag

    @eta(name=learning_action.NODE_LEARNING_ACTION, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0)
    def _learning_action(payload: dict) -> dict:
        return learning_action.handle_learning_action_io(payload)

    @eta(name=prewarm.NODE_PREWARM, workload=JobWorkload.io, max_attempts=1, lease_sec=30.0)
    def _prewarm_tutor(payload: dict) -> dict:
        return prewarm.handle_prewarm_io(payload)

    @eta(name=async_ops.NODE_TTS_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _tts_synthesize(payload: dict) -> dict:
        return async_ops.handle_tts_synthesize_io(payload)

    @eta(name=async_ops.NODE_ORAL_RECALL_GRADE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _oral_recall_grade(payload: dict) -> dict:
        return async_ops.handle_oral_recall_grade_io(payload)

    @eta(name=research_dag.NODE_FETCH, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0)
    def _research_fetch(payload: dict) -> dict:
        return research_dag.handle_research_fetch_io(payload)

    @eta(name=research_dag.NODE_SUMMARIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0)
    def _research_summarize(payload: dict) -> dict:
        return research_dag.handle_research_summarize_io(payload)

    @eta(name=research_dag.NODE_SAVE, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0)
    def _research_save(payload: dict) -> dict:
        return research_dag.handle_research_save_io(payload)

    @eta(name=chat_turn.NODE_CHAT_TURN, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0)
    def _chat_turn(payload: dict) -> dict:
        return chat_turn.handle_chat_turn_io(payload)

    from eta.workflows import audio_lesson_dag, diagram_refine_dag

    @eta(name=diagram_refine_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0)
    def _diagram_refine_draft(payload: dict) -> dict:
        return diagram_refine_dag.handle_diagram_refine_draft_io(payload)

    @eta(name=diagram_refine_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _diagram_refine_finalize(payload: dict) -> dict:
        return diagram_refine_dag.handle_diagram_refine_finalize_io(payload)

    @eta(name=audio_lesson_dag.NODE_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0)
    def _audio_lesson_synth(payload: dict) -> dict:
        return audio_lesson_dag.handle_audio_lesson_synth_io(payload)

    @eta(name=audio_lesson_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _audio_lesson_finalize(payload: dict) -> dict:
        return audio_lesson_dag.handle_audio_lesson_finalize_io(payload)

    from eta.workflows import inline_diagram_dag, llm_tasks

    @eta(name=inline_diagram_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0)
    def _inline_diagram_draft(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_draft_io(payload)

    @eta(name=inline_diagram_dag.NODE_REPAIR_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0)
    def _inline_diagram_repair_draft(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_repair_draft_io(payload)

    @eta(name=inline_diagram_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0)
    def _inline_diagram_finalize(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_finalize_io(payload)

    @eta(name=llm_tasks.NODE_LLM_TASK, workload=JobWorkload.io, max_attempts=1, lease_sec=240.0)
    def _llm_task(payload: dict) -> dict:
        return llm_tasks.handle_llm_task_io(payload)

    from eta.workflows import blog_publish

    @eta(name=blog_publish.NODE_BLOG_PUBLISH, workload=JobWorkload.io, max_attempts=1, lease_sec=900.0)
    def _blog_publish(payload: dict) -> dict:
        return blog_publish.handle_blog_publish_io(payload)

    from eta.workflows import ops_and_ingest

    @eta(name=ops_and_ingest.NODE_ASR_TRANSCRIBE, workload=JobWorkload.io, max_attempts=2, lease_sec=180.0)
    def _asr_transcribe(payload: dict) -> dict:
        return ops_and_ingest.handle_asr_transcribe_io(payload)

    @eta(name=ops_and_ingest.NODE_URL_INGEST, workload=JobWorkload.io, max_attempts=1, lease_sec=180.0)
    def _url_ingest(payload: dict) -> dict:
        return ops_and_ingest.handle_url_ingest_io(payload)

    @eta(name=ops_and_ingest.NODE_OPS_TASK, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0)
    def _ops_task(payload: dict) -> dict:
        return ops_and_ingest.handle_ops_task_io(payload)


_register_io_bridge_handlers()
