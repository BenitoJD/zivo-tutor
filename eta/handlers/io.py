"""ETA IO workload handlers (high concurrency, cloud LLM / API wait)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from eta.models import JobPriority, JobWorkload
from eta.registry import eta


class WebhookDeliverPayload(BaseModel):
    schema_name: str = "public"
    delivery_id: int


def _studio_ctx() -> Any:
    from eta.context import (
        get_cancel_event,
        get_current_job_id,
        get_deadline_at,
        get_timeout_event,
        update_progress,
    )

    cancel_event = get_cancel_event()
    deadline_at = get_deadline_at()
    timeout_event = get_timeout_event()

    class _Ctx:
        shutting_down = False

        def __init__(self) -> None:
            self.cancel_event = cancel_event
            self.deadline_at = deadline_at
            self.job_id = str(get_current_job_id() or "")

        @property
        def timed_out(self) -> bool:
            return bool(timeout_event is not None and timeout_event.is_set())

        def update_progress(self, percent: int, *, stage: str = "", detail: Any = None) -> None:
            update_progress(percent, stage=stage, detail=detail if isinstance(detail, dict) else None)

    return _Ctx()


def _register_io_bridge_handlers() -> None:
    import studio_jobs
    from eta.context import get_current_schema

    @eta(
        name="zivo.studio.notes_generate",
        workload=JobWorkload.io,
        priority=JobPriority.MEDIUM,
        max_attempts=1,
        lease_sec=300.0,
        timeout_sec=300.0,
    )
    def _studio_notes(payload: dict) -> dict:
        return studio_jobs._handle_notes(get_current_schema(), payload, _studio_ctx())

    @eta(
        name="zivo.studio.pregen_hint",
        workload=JobWorkload.io,
        priority=JobPriority.MEDIUM,
        max_attempts=1,
        lease_sec=60.0,
        timeout_sec=60.0,
    )
    def _studio_pregen_hint(payload: dict) -> dict:
        return studio_jobs._handle_pregen_hint(get_current_schema(), payload, _studio_ctx())

    @eta(
        name="zivo.studio.quiz_pack_generate",
        workload=JobWorkload.io,
        priority=JobPriority.MEDIUM,
        max_attempts=2,
        lease_sec=300.0,
        timeout_sec=300.0,
    )
    def _studio_quiz_pack(payload: dict) -> dict:
        return studio_jobs._handle_quiz_pack_generate(get_current_schema(), payload, _studio_ctx())

    @eta(
        name="zivo.studio.mnemonic_weave",
        workload=JobWorkload.io,
        priority=JobPriority.MEDIUM,
        max_attempts=2,
        lease_sec=300.0,
        timeout_sec=300.0,
    )
    def _studio_mnemonic_weave(payload: dict) -> dict:
        return studio_jobs._handle_mnemonic_weave(get_current_schema(), payload, _studio_ctx())

    @eta(
        name="zivo.webhook.deliver",
        workload=JobWorkload.io,
        input_model=WebhookDeliverPayload,
        max_attempts=3,
        lease_sec=60.0,
        timeout_sec=60.0,
    )
    def _webhook_deliver(payload: WebhookDeliverPayload) -> dict:
        import webhook_queue

        res = webhook_queue.deliver_one(payload.delivery_id, schema=payload.schema_name)
        return {"ok": res is not None, "delivery_id": payload.delivery_id, "result": res}

    from eta.workflows import audio_ingest_dag, audiobook_dag, diagram_dag, mcq_group

    @eta(name=audio_ingest_dag.NODE_TRANSCRIBE, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0, timeout_sec=900.0)
    def _audio_transcribe(payload: dict) -> dict:
        return audio_ingest_dag.handle_audio_transcribe_io(payload)

    @eta(name=audiobook_dag.NODE_PREPARE, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0, timeout_sec=900.0)
    def _audiobook_prepare(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_prepare_io(payload)

    @eta(name=audiobook_dag.NODE_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=600.0, timeout_sec=1800.0)
    def _audiobook_synth(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_synth_io(payload)

    @eta(name=audiobook_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=300.0)
    def _audiobook_finalize(payload: dict) -> dict:
        return audiobook_dag.handle_audiobook_finalize_io(payload)

    @eta(name=diagram_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=900.0)
    def _diagram_draft(payload: dict) -> dict:
        return diagram_dag.handle_diagram_draft_io(payload)

    @eta(name=diagram_dag.NODE_REPAIR, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=900.0)
    def _diagram_repair(payload: dict) -> dict:
        return diagram_dag.handle_diagram_repair_io(payload)

    @eta(name=diagram_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _diagram_finalize(payload: dict) -> dict:
        return diagram_dag.handle_diagram_finalize_io(payload)

    @eta(name=mcq_group.NODE_BATCH, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=300.0)
    def _mcq_batch(payload: dict) -> dict:
        return mcq_group.handle_mcq_batch_io(payload)

    @eta(name=mcq_group.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _mcq_finalize(payload: dict) -> dict:
        return mcq_group.handle_mcq_finalize_io(payload)

    from eta.workflows import async_ops, chat_turn, learning_action, prewarm, research_dag

    from eta.workflows import file_share_upload

    @eta(
        name=file_share_upload.NODE_FILE_SHARE_UPLOAD,
        workload=JobWorkload.io,
        priority=JobPriority.HIGH,
        max_attempts=2,
        lease_sec=300.0,
        timeout_sec=600.0,
    )
    def _file_share_upload(payload: dict) -> dict:
        return file_share_upload.handle_file_share_upload_io(payload)

    @eta(name=learning_action.NODE_LEARNING_ACTION, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0, timeout_sec=300.0)
    def _learning_action(payload: dict) -> dict:
        return learning_action.handle_learning_action_io(payload)

    @eta(name=prewarm.NODE_PREWARM, workload=JobWorkload.io, max_attempts=1, lease_sec=30.0, timeout_sec=30.0)
    def _prewarm_tutor(payload: dict) -> dict:
        return prewarm.handle_prewarm_io(payload)

    @eta(name=async_ops.NODE_TTS_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=120.0)
    def _tts_synthesize(payload: dict) -> dict:
        return async_ops.handle_tts_synthesize_io(payload)

    @eta(name=async_ops.NODE_ORAL_RECALL_GRADE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=120.0)
    def _oral_recall_grade(payload: dict) -> dict:
        return async_ops.handle_oral_recall_grade_io(payload)

    @eta(name=research_dag.NODE_FETCH, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0, timeout_sec=90.0)
    def _research_fetch(payload: dict) -> dict:
        return research_dag.handle_research_fetch_io(payload)

    @eta(name=research_dag.NODE_SUMMARIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0, timeout_sec=120.0)
    def _research_summarize(payload: dict) -> dict:
        return research_dag.handle_research_summarize_io(payload)

    @eta(name=research_dag.NODE_SAVE, workload=JobWorkload.io, max_attempts=2, lease_sec=60.0, timeout_sec=60.0)
    def _research_save(payload: dict) -> dict:
        return research_dag.handle_research_save_io(payload)

    @eta(name=chat_turn.NODE_CHAT_TURN, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0, timeout_sec=600.0)
    def _chat_turn(payload: dict) -> dict:
        return chat_turn.handle_chat_turn_io(payload)

    from eta.workflows import audio_lesson_dag, diagram_refine_dag

    @eta(name=diagram_refine_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=900.0)
    def _diagram_refine_draft(payload: dict) -> dict:
        return diagram_refine_dag.handle_diagram_refine_draft_io(payload)

    @eta(name=diagram_refine_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _diagram_refine_finalize(payload: dict) -> dict:
        return diagram_refine_dag.handle_diagram_refine_finalize_io(payload)

    @eta(name=audio_lesson_dag.NODE_SYNTH, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0, timeout_sec=300.0)
    def _audio_lesson_synth(payload: dict) -> dict:
        return audio_lesson_dag.handle_audio_lesson_synth_io(payload)

    @eta(name=audio_lesson_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _audio_lesson_finalize(payload: dict) -> dict:
        return audio_lesson_dag.handle_audio_lesson_finalize_io(payload)

    from eta.workflows import inline_diagram_dag, llm_tasks

    @eta(name=inline_diagram_dag.NODE_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=900.0)
    def _inline_diagram_draft(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_draft_io(payload)

    @eta(name=inline_diagram_dag.NODE_REPAIR_DRAFT, workload=JobWorkload.io, max_attempts=2, lease_sec=240.0, timeout_sec=900.0)
    def _inline_diagram_repair_draft(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_repair_draft_io(payload)

    @eta(name=inline_diagram_dag.NODE_FINALIZE, workload=JobWorkload.io, max_attempts=2, lease_sec=120.0, timeout_sec=180.0)
    def _inline_diagram_finalize(payload: dict) -> dict:
        return inline_diagram_dag.handle_inline_diagram_finalize_io(payload)

    @eta(name=llm_tasks.NODE_LLM_TASK, workload=JobWorkload.io, max_attempts=1, lease_sec=240.0, timeout_sec=240.0)
    def _llm_task(payload: dict) -> dict:
        return llm_tasks.handle_llm_task_io(payload)

    from eta.workflows import blog_publish

    @eta(name=blog_publish.NODE_BLOG_PUBLISH, workload=JobWorkload.io, max_attempts=1, lease_sec=900.0, timeout_sec=900.0)
    def _blog_publish(payload: dict) -> dict:
        return blog_publish.handle_blog_publish_io(payload)

    from eta.workflows import ops_and_ingest

    @eta(name=ops_and_ingest.NODE_ASR_TRANSCRIBE, workload=JobWorkload.io, max_attempts=2, lease_sec=180.0, timeout_sec=600.0)
    def _asr_transcribe(payload: dict) -> dict:
        return ops_and_ingest.handle_asr_transcribe_io(payload)

    @eta(name=ops_and_ingest.NODE_URL_INGEST, workload=JobWorkload.io, max_attempts=1, lease_sec=180.0, timeout_sec=300.0)
    def _url_ingest(payload: dict) -> dict:
        return ops_and_ingest.handle_url_ingest_io(payload)

    @eta(name=ops_and_ingest.NODE_OPS_TASK, workload=JobWorkload.io, max_attempts=1, lease_sec=300.0, timeout_sec=600.0)
    def _ops_task(payload: dict) -> dict:
        return ops_and_ingest.handle_ops_task_io(payload)

    from eta.workflows import review_say_back

    @eta(name=review_say_back.NODE_REVIEW_SAY_BACK, workload=JobWorkload.io, max_attempts=1, lease_sec=240.0, timeout_sec=240.0)
    def _review_say_back(payload: dict) -> dict:
        return review_say_back.handle_review_say_back_io(payload)

    from eta.workflows import lms_sync_feed

    @eta(name=lms_sync_feed.NODE_LMS_FEED_SYNC, workload=JobWorkload.io, max_attempts=2, lease_sec=300.0, timeout_sec=300.0)
    def _lms_feed_sync(payload: dict) -> dict:
        return lms_sync_feed.handle_lms_feed_sync_io(payload)

    import catalog_content
    import catalog_news
    import catalog_ops
    import catalog_papers
    import catalog_supply
    import catalog_verify
    import item_content
    import pyq_research

    @eta(name=catalog_ops.NODE_REPORT_TRIAGE, workload=JobWorkload.io, priority=JobPriority.HIGH,
         max_attempts=1, lease_sec=300.0, timeout_sec=300.0)
    def _catalog_report_triage(payload: dict) -> dict:
        return catalog_ops.handle_report_triage(payload)

    @eta(name=catalog_verify.NODE_VERIFY, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=480.0, timeout_sec=540.0)
    def _catalog_item_verify(payload: dict) -> dict:
        return catalog_verify.handle_item_verify_task(payload)

    @eta(name=catalog_content.NODE_CONTENT, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=360.0, timeout_sec=420.0)
    def _catalog_topic_content(payload: dict) -> dict:
        return catalog_content.handle_topic_content_task(payload)

    @eta(name=item_content.NODE_PASSAGE, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=300.0, timeout_sec=360.0)
    def _catalog_item_passage(payload: dict) -> dict:
        return item_content.handle_item_passage_task(payload)

    @eta(name=catalog_supply.NODE_REFILL, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=780.0, timeout_sec=840.0)
    def _catalog_refill(payload: dict) -> dict:
        return catalog_supply.handle_refill_task(payload)

    @eta(name=catalog_news.NODE_NEWS_REFRESH, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=360.0, timeout_sec=420.0)
    def _catalog_news_refresh(payload: dict) -> dict:
        return catalog_news.handle_news_refresh_task(payload)

    @eta(name=catalog_papers.NODE_PAPERS_REFRESH, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=420.0, timeout_sec=480.0)
    def _catalog_papers_refresh(payload: dict) -> dict:
        return catalog_papers.handle_papers_refresh_task(payload)

    @eta(name=pyq_research.NODE_RESEARCH, workload=JobWorkload.io, priority=JobPriority.MEDIUM,
         max_attempts=1, lease_sec=360.0, timeout_sec=420.0)
    def _catalog_pyq_research(payload: dict) -> dict:
        return pyq_research.handle_question_research_task(payload)


_register_io_bridge_handlers()
