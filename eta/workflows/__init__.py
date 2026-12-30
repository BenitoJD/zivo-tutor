"""Native multi-step ETA CPU/IO DAG workflows for Zivo."""
from eta.workflows.async_ops import submit_oral_recall_grade_job, submit_tts_job
from eta.workflows.audio_ingest_dag import submit_audio_ingest_dag
from eta.workflows.audio_lesson_dag import submit_audio_lesson_dag
from eta.workflows.audiobook_dag import submit_audiobook_dag
from eta.workflows.blog_publish import submit_blog_publish_job
from eta.workflows.chat_turn import submit_chat_turn_job
from eta.workflows.diagram_dag import submit_diagram_studio_dag
from eta.workflows.diagram_refine_dag import submit_diagram_refine_dag
from eta.workflows.file_share_upload import submit_file_share_upload_job
from eta.workflows.inline_diagram_dag import submit_inline_diagram_dag
from eta.workflows.learning_action import submit_learning_action_job
from eta.workflows.llm_tasks import submit_llm_task_job
from eta.workflows.mcq_group import submit_mcq_dag
from eta.workflows.ops_and_ingest import (
    submit_asr_dag,
    submit_file_extract_job,
    submit_ops_task_job,
    submit_url_ingest_job,
)
from eta.workflows.research_dag import submit_deep_research_dag
from eta.workflows.prewarm import submit_prewarm_job
from eta.workflows.review_say_back import submit_say_back_job

__all__ = [
    "submit_asr_dag",
    "submit_audio_ingest_dag",
    "submit_audio_lesson_dag",
    "submit_audiobook_dag",
    "submit_blog_publish_job",
    "submit_chat_turn_job",
    "submit_deep_research_dag",
    "submit_diagram_refine_dag",
    "submit_diagram_studio_dag",
    "submit_file_extract_job",
    "submit_file_share_upload_job",
    "submit_inline_diagram_dag",
    "submit_learning_action_job",
    "submit_prewarm_job",
    "submit_llm_task_job",
    "submit_mcq_dag",
    "submit_ops_task_job",
    "submit_oral_recall_grade_job",
    "submit_say_back_job",
    "submit_tts_job",
    "submit_url_ingest_job",
]
