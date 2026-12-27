"""ETA CPU/IO workflows for ASR, URL/YouTube ingest, document extraction, and ops routes."""
from __future__ import annotations

import base64
import os
import subprocess
import tempfile
import time
import uuid
from typing import Any, Callable, Dict, Optional

from eta.context import get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, EtaJob, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.submit import submit_job

NODE_ASR_CONVERT = "zivo.dag.asr.convert_cpu"
NODE_ASR_TRANSCRIBE = "zivo.dag.asr.transcribe_io"
NODE_FILE_EXTRACT = "zivo.ingest.extract_cpu"
NODE_UPLOAD_DOC = "zivo.ingest.upload_cpu"
NODE_URL_INGEST = "zivo.ingest.url"
NODE_OPS_TASK = "zivo.ops.task"

# Maps ops task names to (loader, needs_params)
OPS_TASKS = (
    "hook_test",
    "lms_refresh",
    "data_backup",
    "data_restore",
    "data_delete",
    "data_prune",
    "voice_reading_coach",
)


def handle_asr_convert_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Decode audio and run ffmpeg strictly on ``eta-cpu``, storing WAV in object_store."""
    import object_store
    import soundfile as sf

    audio_b64 = str(payload.get("audio_b64") or "").strip()
    if not audio_b64:
        raise ValueError("audio_b64 is required")
    mime = str(payload.get("mime") or "audio/webm")
    language = payload.get("language")
    raw = base64.b64decode(audio_b64)
    ext = ".webm"
    if "mp4" in mime:
        ext = ".mp4"
    elif "wav" in mime:
        ext = ".wav"
    elif "ogg" in mime:
        ext = ".ogg"

    with tempfile.TemporaryDirectory(prefix="zivo_asr_cpu_") as td:
        inpath = os.path.join(td, "in" + ext)
        wavpath = os.path.join(td, "out.wav")
        with open(inpath, "wb") as fh:
            fh.write(raw)
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", inpath, "-ar", "16000", "-ac", "1", wavpath],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            raise RuntimeError("ffmpeg: " + (proc.stderr[-300:] or "failed"))
        pcm, _sr = sf.read(wavpath, dtype="float32")
        if pcm.ndim > 1:
            pcm = pcm.mean(axis=1).astype("float32")
        dur = float(len(pcm)) / 16000.0
        if dur < 0.4:
            return {"ok": True, "skip": True, "text": "", "duration_sec": dur, "language": language}
        with open(wavpath, "rb") as wf:
            wav_raw = wf.read()

    key = f"asr-tmp/{uuid.uuid4().hex}.wav"
    object_store.put_bytes(key, wav_raw, content_type="audio/wav")
    return {"ok": True, "skip": False, "object_key": key, "duration_sec": dur, "language": language}


def handle_asr_transcribe_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch normalized WAV from object_store and transcribe via cloud ASR on ``eta-io``."""
    import cloud_speech
    import object_store
    import speech_packs

    parents = get_parent_results()
    conv = next(iter(parents.values()), {}).get("result") or {}
    dur = float(conv.get("duration_sec") or 0.0)
    if conv.get("skip"):
        return {"ok": True, "text": "", "duration_sec": dur, "asr_sec": 0.0}
    key = str(conv.get("object_key") or "").strip()
    if not key:
        raise RuntimeError("Missing normalized WAV object_key from convert stage")
    language = conv.get("language") or payload.get("language")
    lang_hint = None
    if language is not None and str(language).strip():
        try:
            lang_hint = speech_packs.normalize_language(language)
        except Exception:
            lang_hint = str(language).strip().lower()[:8] or None
    try:
        wav_raw = object_store.get_bytes(key)
        if not wav_raw:
            raise RuntimeError("Normalized WAV object missing in store")
        t0 = time.time()
        if lang_hint:
            res = cloud_speech.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav", language=lang_hint)
        else:
            res = cloud_speech.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav")
        asr_sec = round(time.time() - t0, 3)
        return {
            "ok": True,
            "text": str((res or {}).get("text") or "").strip(),
            "duration_sec": dur,
            "asr_sec": asr_sec,
        }
    finally:
        try:
            object_store.delete(key)
        except Exception:
            pass


def submit_asr_dag(
    *,
    audio_b64: str,
    mime: str = "audio/webm",
    language: Optional[str] = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaExecution:
    import eta.handlers  # noqa: F401

    if not str(audio_b64 or "").strip():
        raise ValueError("audio_b64 is required")
    spec = EtaDagSpec(
        name="zivo.asr.transcribe",
        priority=priority,
        nodes=[
            EtaDagNode(
                key="convert",
                name=NODE_ASR_CONVERT,
                workload=JobWorkload.cpu,
                priority=priority,
                max_attempts=2,
                payload={"audio_b64": str(audio_b64), "mime": str(mime or "audio/webm"), "language": language},
            ),
            EtaDagNode(
                key="transcribe",
                name=NODE_ASR_TRANSCRIBE,
                workload=JobWorkload.io,
                priority=priority,
                max_attempts=2,
                payload={"language": language},
            ),
        ],
        edges=[EtaDagEdge("convert", "transcribe")],
    )
    return submit_dag(spec=spec, schema_name=schema_name, user_id=user_id)


def handle_file_extract_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run local document extraction tools strictly on ``eta-cpu``."""
    import file_ingest
    import object_store

    key = str(payload.get("object_key") or "").strip()
    filename = str(payload.get("filename") or "document")
    mime = str(payload.get("mime") or "")
    max_chars = max(1000, min(int(payload.get("max_chars") or 180000), 400000))
    cleanup = bool(payload.get("cleanup", True))
    if not key:
        raise ValueError("object_key is required")
    try:
        raw = object_store.get_bytes(key)
        if raw is None:
            raise RuntimeError("Uploaded object missing in store")
        return dict(file_ingest.extract_text(filename, mime, raw, max_chars=max_chars) or {})
    finally:
        if cleanup:
            try:
                object_store.delete(key)
            except Exception:
                pass


def submit_file_extract_job(
    *,
    filename: str,
    mime: str = "",
    content_b64: Optional[str] = None,
    object_key: Optional[str] = None,
    max_chars: int = 180000,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.MEDIUM,
) -> EtaJob:
    import eta.handlers  # noqa: F401
    import object_store

    key = str(object_key or "").strip()
    cleanup = False
    if not key:
        if not content_b64:
            raise ValueError("object_key or content_b64 is required")
        raw = base64.b64decode(content_b64)
        key = f"ingest-tmp/{uuid.uuid4().hex}"
        object_store.put_bytes(key, raw, content_type=mime or "application/octet-stream")
        cleanup = True
    return submit_job(
        name=NODE_FILE_EXTRACT,
        payload={
            "object_key": key,
            "filename": str(filename or "document"),
            "mime": str(mime or ""),
            "max_chars": int(max_chars or 180000),
            "cleanup": cleanup,
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.cpu,
        priority=priority,
        max_attempts=2,
    )


def handle_upload_doc_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Extract, dedupe and persist an uploaded document strictly on ``eta-cpu``."""
    from upload_service import finish_upload_object

    status, body = finish_upload_object(
        payload.get("object_key"),
        payload.get("filename") or "file",
        payload.get("mime") or "",
        cleanup=bool(payload.get("cleanup", True)),
        max_chars=int(payload.get("max_chars") or 200000),
    )
    return {"ok": int(status) < 300, "status": int(status), "response": body}


def submit_upload_doc_job(
    *,
    filename: str,
    mime: str = "",
    content_b64: Optional[str] = None,
    object_key: Optional[str] = None,
    max_chars: int = 200000,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.MEDIUM,
) -> EtaJob:
    import eta.handlers  # noqa: F401
    import object_store

    key = str(object_key or "").strip()
    cleanup = False
    if not key:
        if not content_b64:
            raise ValueError("object_key or content_b64 is required")
        raw = base64.b64decode(content_b64)
        key = f"upload-tmp/{uuid.uuid4().hex}"
        object_store.put_bytes(key, raw, content_type=mime or "application/octet-stream")
        cleanup = True
    return submit_job(
        name=NODE_UPLOAD_DOC,
        payload={
            "object_key": key,
            "filename": str(filename or "file"),
            "mime": str(mime or ""),
            "cleanup": cleanup,
            "max_chars": int(max_chars or 200000),
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.cpu,
        priority=priority,
        max_attempts=2,
    )


def handle_url_ingest_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run remote URL / YouTube ingest strictly on ``eta-io`` via ``EtaHandlerProxy``."""
    import feature_sources
    from eta.workflows.llm_tasks import EtaHandlerProxy

    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    proxy = EtaHandlerProxy(path="/api/documents/from_url", user=user)
    feature_sources._handle_import_url(proxy, params)
    return {
        "ok": 200 <= proxy.status < 300,
        "status": proxy.status,
        "response": proxy.body,
    }


def submit_url_ingest_job(
    *,
    params: Dict[str, Any],
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
    priority: JobPriority = JobPriority.MEDIUM,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    if not isinstance(params, dict) or not str(params.get("url") or "").strip():
        raise ValueError("url is required")
    return submit_job(
        name=NODE_URL_INGEST,
        payload={"params": dict(params), "user": dict(user) if isinstance(user, dict) else None},
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
    )


def handle_ops_task_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run outbound HTTP, backup/restore/prune, and voice reading coach ops on ``eta-io``."""
    import tutor_app
    from eta.workflows.llm_tasks import EtaHandlerProxy

    task = str(payload.get("task") or "").strip()
    if task not in OPS_TASKS:
        raise ValueError(f"Unsupported ops task: {task}")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    proxy = EtaHandlerProxy(path=f"/api/ops/{task}", user=user)

    if task == "hook_test":
        tutor_app.H.api_hook_test(proxy, params)
    elif task == "lms_refresh":
        fid = params.get("feed_id")
        if fid is None:
            raise ValueError("feed_id is required")
        tutor_app.H.api_lms_feed_refresh(proxy, str(fid))
    elif task == "data_backup":
        tutor_app.H.api_data_backup(proxy)
    elif task == "data_restore":
        tutor_app.H.api_data_restore_json(proxy, params)
    elif task == "data_delete":
        tutor_app.H.api_data_delete(proxy, params)
    elif task == "data_prune":
        tutor_app.H.api_data_prune(proxy)
    elif task == "voice_reading_coach":
        import feature_voice

        feature_voice._handle_reading_coach(proxy, params)

    return {
        "ok": 200 <= proxy.status < 300,
        "task": task,
        "status": proxy.status,
        "response": proxy.body,
    }


def submit_ops_task_job(
    *,
    task: str,
    params: Optional[Dict[str, Any]] = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
    priority: JobPriority = JobPriority.MEDIUM,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    clean_task = str(task or "").strip()
    if clean_task not in OPS_TASKS:
        raise ValueError(f"Unsupported ops task: {clean_task}")
    if params is not None and not isinstance(params, dict):
        raise ValueError("params must be an object")
    return submit_job(
        name=NODE_OPS_TASK,
        payload={
            "task": clean_task,
            "params": dict(params or {}),
            "user": dict(user) if isinstance(user, dict) else None,
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
    )
