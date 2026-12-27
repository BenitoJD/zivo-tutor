"""Native ETA DAG for audio ingestion: normalize (CPU) -> transcribe & save (IO).

Releases the memory-capped ``zivo-worker-cpu`` slot immediately after ``ffmpeg``
normalization/chunking so Whisper HTTP calls run concurrently on ``zivo-worker-io``.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Any, Dict, List

from eta.context import get_cancel_event, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import finish_legacy_job, mark_legacy_running, update_legacy_progress

NODE_NORMALIZE = "zivo.dag.audio.normalize_cpu"
NODE_TRANSCRIBE = "zivo.dag.audio.transcribe_io"


def handle_audio_normalize_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audio_ingest
    import object_store

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    input_path = str(payload.get("input_path") or "")
    object_key = str(payload.get("object_key") or "").strip()
    filename = str(payload.get("filename") or "audio")
    mime = str(payload.get("mime") or "")
    raw_sha256 = str(payload.get("raw_sha256") or "")

    mark_legacy_running(schema, job_id)
    update_legacy_progress(schema, job_id, 5, stage="preparing_audio")

    err = audio_ingest.audio_availability_error()
    if err:
        finish_legacy_job(schema, job_id, "failed", error=err)
        raise RuntimeError(err)

    workdir = tempfile.mkdtemp(prefix="zivo_dag_audio_")
    src_tmp = ""
    try:
        if object_key and (not input_path or not os.path.isfile(input_path)):
            suffix = os.path.splitext(os.path.basename(filename))[1][:12] or ".bin"
            src_tmp = os.path.join(workdir, "upload" + suffix)
            if not object_store.download_file(object_key, src_tmp):
                raise audio_ingest.AudioError("Audio upload missing from storage.", code="audio_missing", http_status=404)
            input_path = src_tmp

        if not input_path or not os.path.isfile(input_path) or os.path.getsize(input_path) <= 0:
            raise audio_ingest.AudioError("That audio file is empty.", code="audio_empty", http_status=400)

        digest = raw_sha256.strip().lower()
        if len(digest) != 64:
            digest = audio_ingest._sha256_file(input_path)
        file_bytes = int(os.path.getsize(input_path))
        duration = audio_ingest.probe_duration(input_path)
        max_sec = audio_ingest.max_audio_minutes() * 60.0
        if duration > max_sec + 0.5:
            raise audio_ingest.AudioError(
                "That audio is %.1f minutes long; the limit is %s minutes." % (
                    duration / 60.0, "%g" % audio_ingest.max_audio_minutes()),
                code="audio_too_long", http_status=413,
            )

        norm_path = os.path.join(workdir, "normalized.wav")
        audio_ingest.normalize_to_pcm(input_path, norm_path, duration)
        update_legacy_progress(schema, job_id, 20, stage="chunking")
        chunk_rows = audio_ingest.chunk_wav_file(
            norm_path, os.path.join(workdir, "chunks"), audio_ingest.CHUNK_SECONDS,
        )
        if not chunk_rows:
            raise audio_ingest.AudioError("That audio file had no decodable sound.", code="audio_empty", http_status=422)

        uploaded: List[Dict[str, Any]] = []
        prefix = f"dag-tmp/audio/{job_id or digest[:16]}"
        for idx, (chunk_path, offset, chunk_dur) in enumerate(chunk_rows):
            ckey = f"{prefix}/chunk-{idx:04d}.wav"
            object_store.put_file(ckey, chunk_path, content_type="audio/wav")
            uploaded.append({
                "idx": idx,
                "object_key": ckey,
                "offset": float(offset),
                "duration": float(chunk_dur),
            })

        return {
            "schema_name": schema,
            "job_id": job_id,
            "filename": filename,
            "mime": mime,
            "raw_sha256": digest,
            "bytes": file_bytes,
            "duration_sec": round(float(duration), 2),
            "chunks": uploaded,
        }
    except Exception as exc:
        finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        if input_path and input_path != src_tmp:
            try:
                os.remove(input_path)
            except OSError:
                pass
        if object_key:
            try:
                object_store.delete(object_key)
            except Exception:
                pass


def handle_audio_transcribe_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audio_ingest
    import cloud_speech
    import history_db
    import object_store

    parents = get_parent_results()
    norm = next(iter(parents.values()), {}).get("result") or {}
    schema = str(norm.get("schema_name") or payload.get("schema_name") or "public")
    job_id = str(norm.get("job_id") or payload.get("job_id") or "")
    filename = str(norm.get("filename") or payload.get("filename") or "audio")
    mime = str(norm.get("mime") or payload.get("mime") or "")
    digest = str(norm.get("raw_sha256") or "")
    file_bytes = int(norm.get("bytes") or 0)
    duration = float(norm.get("duration_sec") or 0.0)
    chunks = list(norm.get("chunks") or [])
    cancel_event = get_cancel_event()

    try:
        # Check dedupe before spending Whisper quota.
        if digest:
            prior = history_db.find_document_by_sha256(digest, include_text=False)
            if prior and prior.get("id"):
                try:
                    history_db.touch_documents([prior["id"]])
                except Exception:
                    pass
                doc = history_db.get_document(prior["id"], include_text=False) or prior
                res = {
                    "document_id": doc.get("id") or "",
                    "document": audio_ingest._job_result_document(doc),
                    "deduped": True,
                    "duration_sec": duration,
                    "chunks": len(chunks),
                }
                finish_legacy_job(schema, job_id, "ready", result=res)
                return res

        results: List[Dict[str, Any]] = []
        total = max(1, len(chunks))
        for i, ch in enumerate(chunks):
            if cancel_event is not None and cancel_event.is_set():
                raise audio_ingest.AudioCancelled()
            ok_q, q_err = audio_ingest.consume_asr_quota(1)
            if not ok_q:
                raise audio_ingest.AudioQuotaError(str(q_err or "Daily speech recognition limit reached."))
            raw = object_store.get_bytes(str(ch["object_key"]))
            if not raw:
                raise audio_ingest.AudioError("Normalized audio chunk missing from storage.", code="audio_missing", http_status=404)
            asr_res = cloud_speech.transcribe_bytes(raw, fast=False)
            results.append({
                "offset": float(ch.get("offset") or 0.0),
                "duration": float(ch.get("duration") or 0.0),
                "result": asr_res if isinstance(asr_res, dict) else {},
            })
            update_legacy_progress(schema, job_id, 25 + int(65.0 * (i + 1) / total), stage="transcribing")

        text, language, model = audio_ingest._stitch_chunks(results)
        if not text.strip():
            raise audio_ingest.AudioError("No speech was recognized in that audio file.", code="no_speech", http_status=422)
        truncated = False
        if len(text) > audio_ingest.MAX_TRANSCRIPT_CHARS:
            text = text[:audio_ingest.MAX_TRANSCRIPT_CHARS].rstrip()
            truncated = True

        meta = {
            "source": "audio",
            "kind": "audio",
            "original_filename": os.path.basename(filename)[:200],
            "mime": audio_ingest._clean_mime(mime),
            "duration_sec": duration,
            "chunks": len(chunks),
            "language": language or "en",
            "model": model or cloud_speech.asr_model(),
            "asr_provider": "deepinfra",
            "chunk_seconds": audio_ingest.CHUNK_SECONDS,
            "truncated": truncated,
        }
        saved = history_db.save_document(
            audio_ingest._transcript_filename(filename), "txt", text,
            sha256=digest, bytes_len=file_bytes,
            mime=audio_ingest._clean_mime(mime) or "audio/wav",
            meta=meta, truncated=truncated, source="audio",
        )
        doc = (saved or {}).get("document") or {}
        out = {
            "document_id": doc.get("id") or "",
            "document": audio_ingest._job_result_document(doc),
            "deduped": bool((saved or {}).get("deduped")),
            "duration_sec": duration,
            "chunks": len(chunks),
            "language": language or "en",
            "model": model or cloud_speech.asr_model(),
        }
        finish_legacy_job(schema, job_id, "ready", result=out)
        return out
    except Exception as exc:
        finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
        raise
    finally:
        for ch in chunks:
            try:
                object_store.delete(str(ch["object_key"]))
            except Exception:
                pass


def submit_audio_ingest_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None) -> EtaExecution:
    base = dict(payload or {})
    base["schema_name"] = schema
    base["job_id"] = job_id
    spec = EtaDagSpec(
        name=f"audio_ingest:{job_id[:12]}",
        priority=JobPriority.MEDIUM,
        nodes=[
            EtaDagNode(key="normalize", name=NODE_NORMALIZE, payload=base, workload=JobWorkload.cpu, max_attempts=2),
            EtaDagNode(key="transcribe", name=NODE_TRANSCRIBE, payload={"schema_name": schema, "job_id": job_id}, workload=JobWorkload.io, max_attempts=2),
        ],
        edges=[EtaDagEdge("normalize", "transcribe")],
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema)
