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
from eta.workflows.common import is_terminal_attempt

NODE_ASR_CONVERT = "zivo.dag.asr.convert_cpu"
NODE_ASR_TRANSCRIBE = "zivo.dag.asr.transcribe_io"
NODE_FILE_EXTRACT = "zivo.ingest.extract_cpu"
NODE_UPLOAD_DOC = "zivo.ingest.upload_cpu"
NODE_URL_INGEST = "zivo.ingest.url"
NODE_OPS_TASK = "zivo.ops.task"
NODE_DATA_TASK_CPU = "zivo.ops.data_task_cpu"

DATA_OPS_TASKS = (
    "data_backup",
    "data_restore",
    "data_delete",
    "data_prune",
)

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
    audio_object_key = str(payload.get("audio_object_key") or "").strip()
    if not audio_b64 and audio_object_key:
        stored = object_store.get_bytes(audio_object_key)
        if stored is None:
            raise RuntimeError("Staged audio payload was missing from object storage")
        audio_b64 = stored.decode("utf-8", errors="replace").strip()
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
            out = {"ok": True, "skip": True, "text": "", "duration_sec": dur, "language": language}
            if audio_object_key:
                out["input_object_key"] = audio_object_key
            return out
        with open(wavpath, "rb") as wf:
            wav_raw = wf.read()

    key = f"asr-tmp/{uuid.uuid4().hex}.wav"
    object_store.put_bytes(key, wav_raw, content_type="audio/wav")
    out = {"ok": True, "skip": False, "object_key": key, "duration_sec": dur, "language": language}
    if audio_object_key:
        out["input_object_key"] = audio_object_key
    return out


def handle_asr_transcribe_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch normalized WAV from object_store and transcribe with on-device TinyASR on ``eta-io``."""
    import local_asr
    import object_store
    import speech_packs

    parents = get_parent_results()
    conv = next(iter(parents.values()), {}).get("result") or {}
    dur = float(conv.get("duration_sec") or 0.0)
    input_object_key = str(conv.get("input_object_key") or "").strip()
    if conv.get("skip"):
        if input_object_key:
            try:
                object_store.delete(input_object_key)
            except Exception:
                pass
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
    completed = False
    try:
        wav_raw = object_store.get_bytes(key)
        if not wav_raw:
            raise RuntimeError("Normalized WAV object missing in store")
        t0 = time.time()
        if lang_hint:
            res = local_asr.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav", language=lang_hint)
        else:
            res = local_asr.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav")
        asr_sec = round(time.time() - t0, 3)
        completed = True
        return {
            "ok": True,
            "text": str((res or {}).get("text") or "").strip(),
            "duration_sec": dur,
            "asr_sec": asr_sec,
        }
    finally:
        if completed or is_terminal_attempt():
            try:
                object_store.delete(key)
            except Exception:
                pass
            if input_object_key:
                try:
                    object_store.delete(input_object_key)
                except Exception:
                    pass


def submit_asr_dag(
    *,
    audio_b64: str,
    mime: str = "audio/webm",
    language: Optional[str] = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    audio_object_key: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaExecution:
    import eta.handlers  # noqa: F401

    obj_key = str(audio_object_key or "").strip()
    if not obj_key and not str(audio_b64 or "").strip():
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
                payload={
                    "audio_b64": "" if obj_key else str(audio_b64),
                    "audio_object_key": obj_key,
                    "mime": str(mime or "audio/webm"),
                    "language": language,
                },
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
    completed = False
    try:
        raw = object_store.get_bytes(key)
        if raw is None:
            raise RuntimeError("Uploaded object missing in store")
        out = dict(file_ingest.extract_text(filename, mime, raw, max_chars=max_chars) or {})
        completed = True
        return out
    finally:
        if cleanup and (completed or is_terminal_attempt()):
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

    import object_store

    key = str(payload.get("object_key") or "").strip()
    cleanup = bool(payload.get("cleanup", True))
    finished = False
    try:
        status, body = finish_upload_object(
            key,
            payload.get("filename") or "file",
            payload.get("mime") or "",
            cleanup=False,
            max_chars=int(payload.get("max_chars") or 200000),
        )
        finished = True
        return {"ok": int(status) < 300, "status": int(status), "response": body}
    finally:
        if cleanup and key and (finished or is_terminal_attempt()):
            try:
                object_store.delete(key)
            except Exception:
                pass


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


def handle_data_task_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run archive/backup/mass-delete ops on the memory-capped CPU pool."""
    task = str((payload if isinstance(payload, dict) else {}).get("task") or "").strip()
    if task not in DATA_OPS_TASKS:
        raise ValueError(f"Unsupported CPU data task: {task}")
    return handle_ops_task_io(payload)


def handle_ops_task_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run outbound HTTP, backup/restore/prune, and voice reading coach ops on ``eta-io``."""
    import tutor_app
    from eta.workflows.llm_tasks import EtaHandlerProxy

    task = str(payload.get("task") or "").strip()
    if task not in OPS_TASKS:
        raise ValueError(f"Unsupported ops task: {task}")
    from eta.payload_store import cleanup_staged_audio, load_staged_audio

    raw_params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    params, audio_key = load_staged_audio(raw_params)
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    proxy = EtaHandlerProxy(path=f"/api/ops/{task}", user=user)

    try:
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
    finally:
        cleanup_staged_audio(audio_key)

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
    payload = {
        "task": clean_task,
        "params": dict(params or {}),
        "user": dict(user) if isinstance(user, dict) else None,
    }
    is_data_task = clean_task in DATA_OPS_TASKS
    return submit_job(
        name=NODE_DATA_TASK_CPU if is_data_task else NODE_OPS_TASK,
        payload=payload,
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.cpu if is_data_task else JobWorkload.io,
        priority=priority,
        max_attempts=1,
    )
