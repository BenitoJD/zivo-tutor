"""Opt-in async ETA API routes and SSE turn-event relay.

Auto-discovered by ``feature_routes.py`` after auth, bearer-scope checks, and
tenant schema activation. All heavy work is executed by ETA workers.

Routes:
    GET  /api/tts?key=<sha256>
    GET  /api/eta/jobs/<uuid>
    GET  /api/eta/executions/<uuid>
    GET  /api/chat/events?turn_id=<id>&after=<seq>
    POST /api/prewarm
    POST /api/upload
    POST /api/learning/action/async
    POST /api/tts/async
    POST /api/oral_recall/grade/async
    POST /api/research/deep
    POST /api/chat/async
"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import uuid
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import eta
import tenant
import tts_cache
from eta.payload_store import stage_audio_payload
from eta.models import EtaExecution, EtaJob
from eta.workflows.async_ops import normalize_tts_request, submit_oral_recall_grade_job, submit_tts_job
from eta.workflows.blog_publish import submit_blog_publish_job
from eta.workflows.chat_turn import stream_turn_events, submit_chat_turn_job, turn_exists
from eta.workflows.learning_action import submit_learning_action_job
from eta.workflows.llm_tasks import quota_kind_for_task, submit_llm_task_job
from eta.workflows.ops_and_ingest import (
    submit_asr_dag,
    submit_file_extract_job,
    submit_ops_task_job,
    submit_upload_doc_job,
    submit_url_ingest_job,
)
from eta.workflows.prewarm import submit_prewarm_job
from eta.workflows.research_dag import submit_deep_research_dag

PRIORITY = 40

_UPLOAD_CHUNK_BYTES = 1024 * 1024
_LMS_REFRESH_ASYNC_RE = re.compile(r"^/api/lms/feeds/(\d{1,12})/refresh/async$")
_ASYNC_OPS_ROUTES = {
    "/api/hooks/test/async": "hook_test",
    "/api/data/backup/async": "data_backup",
    "/api/data/restore/async": "data_restore",
    "/api/data/delete/async": "data_delete",
    "/api/data/prune/async": "data_prune",
    "/api/reading/coach/async": "voice_reading_coach",
}

_ASYNC_LLM_ROUTES = {
    "/api/selection_action/async": "selection_action",
    "/api/writing/analyze/async": "writing_analyze",
    "/api/code_review/async": "code_review",
    "/api/quiz_hint/async": "quiz_hint",
    "/api/quiz_followup/async": "quiz_followup",
    "/api/practice_block/async": "practice_block",
    "/api/plan/generate/async": "plan_generate",
    "/api/recap/async": "recap",
}

_JOB_PATH_RE = re.compile(r"^/api/eta/jobs/([0-9a-fA-F\-]{32,36})$")
_EXEC_PATH_RE = re.compile(r"^/api/eta/executions/([0-9a-fA-F\-]{32,36})$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _quota_gate(handler: Any, kind: str, amount: int = 1) -> bool:
    gate = getattr(handler, "_quota_gate", None)
    if callable(gate):
        return bool(gate(kind, amount))
    return True


def _user_obj(handler: Any) -> Optional[Dict[str, Any]]:
    try:
        user = handler._current_user()
    except Exception:
        return None
    return dict(user) if isinstance(user, dict) else None


def _user_id(handler: Any) -> Optional[str]:
    user = _user_obj(handler)
    if not user:
        return None
    for key in ("sub", "google_sub", "id", "email"):
        val = str(user.get(key) or "").strip()
        if val:
            return val
    return None


def _job_to_dict(job: EtaJob) -> Dict[str, Any]:
    return {
        "id": job.id,
        "name": job.name,
        "status": job.status.value,
        "workload": job.workload.value,
        "priority": job.priority.value,
        "schema_name": job.schema_name,
        "execution_id": job.execution_id,
        "node_key": job.node_key,
        "dedupe_key": job.dedupe_key,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "result": job.result,
        "error": job.error,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
    }


def _execution_to_dict(ex: EtaExecution) -> Dict[str, Any]:
    return {
        "id": ex.id,
        "name": ex.name,
        "mode": ex.mode.value,
        "status": ex.status.value,
        "priority": ex.priority.value,
        "schema_name": ex.schema_name,
        "total_jobs": ex.total_jobs,
        "queued_jobs": ex.queued_jobs,
        "running_jobs": ex.running_jobs,
        "succeeded_jobs": ex.succeeded_jobs,
        "failed_jobs": ex.failed_jobs,
        "cancelled_jobs": ex.cancelled_jobs,
        "error": ex.error,
        "created_at": _iso(ex.created_at),
        "updated_at": _iso(ex.updated_at),
        "completed_at": _iso(ex.completed_at),
    }


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("invalid identifier")


def _parse_after_seq(handler: Any, query: Dict[str, list]) -> int:
    raw = (query.get("after") or [""])[0].strip()
    if not raw:
        headers = getattr(handler, "headers", None)
        if headers is not None:
            raw = str(headers.get("Last-Event-ID") or "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        raise ValueError("after must be a non-negative integer")


def _stream_chat_events(handler: Any, turn_id: str, schema: str, after_seq: int) -> None:
    handler.protocol_version = "HTTP/1.1"
    handler.close_connection = True
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store, no-cache, no-transform")
    handler.send_header("Connection", "close")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    try:
        handler.wfile.flush()
    except OSError:
        return

    def _write_chunk(raw: bytes) -> bool:
        chunk = ("%x\r\n" % len(raw)).encode("ascii") + raw + b"\r\n"
        try:
            handler.wfile.write(chunk)
            handler.wfile.flush()
            return True
        except OSError:
            return False

    try:
        for ev in stream_turn_events(turn_id, schema_name=schema, after_seq=after_seq):
            if ev is None:
                if not _write_chunk(b": keepalive\n\n"):
                    break
                continue
            body = json.dumps(ev["payload"], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            frame = f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {body}\n\n".encode("utf-8")
            if not _write_chunk(frame):
                break
    finally:
        try:
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
        except OSError:
            pass


def _clean_upload_name(value: Any, fallback: str = "file") -> str:
    import os

    name = os.path.basename(str(value or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
    return name[:200] or fallback


def _upload_mime(path_query: Dict[str, list], headers: Any = None) -> str:
    q_mime = str((path_query.get("mime") or [""])[0] or "")
    header_mime = ""
    if headers is not None:
        try:
            header_mime = str(headers.get("Content-Type") or "")
        except Exception:
            header_mime = ""
    if q_mime:
        return q_mime
    if header_mime.lower().startswith("application/octet-stream"):
        return ""
    return header_mime


def _submit_document_upload(
    handler: Any,
    *,
    filename: str,
    mime: str,
    object_key: str,
    bytes_len: int,
    schema: str,
) -> None:
    try:
        from eta.models import JobPriority

        job = submit_upload_doc_job(
            filename=filename,
            mime=mime,
            object_key=object_key,
            schema_name=schema,
            user_id=_user_id(handler),
            priority=JobPriority.HIGH,
        )
    except Exception as exc:
        try:
            import object_store

            object_store.delete(object_key)
        except Exception:
            pass
        raise ValueError("Could not queue that upload: " + str(exc)[:200])
    handler._send(202, {
        "ok": True,
        "kind": "document",
        "job_id": job.id,
        "status": job.status.value,
        "filename": filename,
        "bytes": int(bytes_len),
    })


def _handle_restore_upload_raw(handler: Any, path: str) -> bool:
    if path != "/api/data/restore/async":
        return False
    ctype = str(getattr(handler, "headers", {}).get("Content-Type", "") or "")
    if "json" in ctype.lower():
        return False
    q = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
    mode = ((q.get("mode") or ["replace"])[0] or "replace").strip().lower()
    confirm = (q.get("confirm") or [""])[0].strip()
    if mode not in ("replace", "merge"):
        handler._send(400, {"ok": False, "error": "mode must be replace or merge"})
        return True
    if mode == "replace" and confirm != "replace-all":
        try:
            handler.close_connection = True
        except Exception:
            pass
        handler._send(400, {"ok": False, "error": "confirm=replace-all is required to replace all data"})
        return True
    try:
        n = int(str(getattr(handler, "headers", {}).get("Content-Length", "0") or "0"))
    except (TypeError, ValueError):
        n = 0
    if n <= 0 or n > 512 * 1024 * 1024:
        try:
            handler.close_connection = True
        except Exception:
            pass
        handler._send(413, {"ok": False, "error": "backup archive is empty or too large"})
        return True
    import object_store

    schema = tenant.current_schema()
    fd, tmp_path = tempfile.mkstemp(prefix=tenant.temp_prefix("zivo-restore") + "-", suffix=".zivo.tar.gz")
    total = 0
    object_key = ""
    try:
        remaining = n
        with os.fdopen(fd, "wb") as fh:
            while remaining > 0:
                chunk = handler.rfile.read(min(_UPLOAD_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
                remaining -= len(chunk)
        if total != n:
            handler._send(400, {"ok": False, "error": "upload was interrupted before the whole backup arrived"})
            return True
        object_key = f"restore-tmp/{schema}/{uuid.uuid4().hex}.zivo.tar.gz"
        try:
            object_store.put_file(object_key, tmp_path, content_type="application/gzip")
        except Exception as exc:
            object_key = ""
            handler._send(503, {"ok": False, "error": "Could not store that backup: " + str(exc)[:200]})
            return True
        job = submit_ops_task_job(
            task="data_restore",
            params={"object_key": object_key, "mode": mode, "confirm": confirm},
            schema_name=schema,
            user_id=_user_id(handler),
            user=_user_obj(handler),
        )
        handler._send(202, {
            "ok": True,
            "task": "data_restore",
            "job_id": job.id,
            "status": job.status.value,
        })
        return True
    except Exception:
        if object_key:
            try:
                object_store.delete(object_key)
            except Exception:
                pass
        raise
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def handle_post_raw(handler: Any, path: str) -> bool:
    if path == "/api/data/restore/async":
        return _handle_restore_upload_raw(handler, path)
    if path != "/api/upload":
        return False
    q = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
    if "filename" not in q and "mime" not in q:
        return False
    raw_name = (q.get("filename") or [""])[0]
    filename = _clean_upload_name(raw_name, "file")
    mime = _upload_mime(q, getattr(handler, "headers", None))
    try:
        import audio_ingest

        if audio_ingest.detect_audio(filename if raw_name else "", mime):
            return False
    except Exception:
        pass
    try:
        n = int(str(getattr(handler, "headers", {}).get("Content-Length", "0") or "0"))
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        handler._send(400, {"ok": False, "error": "That upload was empty.", "error_code": "empty_file"})
        return True
    import file_ingest

    limit = int(file_ingest.MAX_UPLOAD_BYTES)
    if n > limit:
        try:
            handler.close_connection = True
        except Exception:
            pass
        handler._send(413, {"ok": False, "error": "That file is too large (%.2f GB). The upload limit is %.2f GB." % (n / 1073741824.0, limit / 1073741824.0), "error_code": "too_large"})
        return True
    import object_store

    schema = tenant.current_schema()
    fd, tmp_path = tempfile.mkstemp(prefix=tenant.temp_prefix("zivo-upload") + "-", suffix=".bin")
    total = 0
    try:
        remaining = n
        with os.fdopen(fd, "wb") as fh:
            while remaining > 0:
                chunk = handler.rfile.read(min(_UPLOAD_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
                remaining -= len(chunk)
        if total != n:
            handler._send(400, {"ok": False, "error": "Upload was interrupted before the whole file arrived."})
            return True
        safe_obj = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:80] or "file"
        object_key = f"upload-tmp/{schema}/{uuid.uuid4().hex}-{safe_obj}"
        try:
            object_store.put_file(object_key, tmp_path, content_type=mime or "application/octet-stream")
        except Exception as exc:
            handler._send(503, {"ok": False, "error": "Could not store that file: " + str(exc)[:200]})
            return True
        _submit_document_upload(handler, filename=filename, mime=mime, object_key=object_key, bytes_len=total, schema=schema)
        return True
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def handle_get(handler: Any, path: str) -> bool:
    schema = tenant.current_schema()

    if path == "/api/tts":
        q = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
        raw_key = (q.get("key") or [""])[0].strip().lower()
        if not raw_key:
            handler._send(400, {"ok": False, "error": "key is required"})
            return True
        if not _HEX64_RE.fullmatch(raw_key):
            handler._send(400, {"ok": False, "error": "key must be a 64-character hex digest"})
            return True
        cached = tts_cache.get_cached(raw_key)
        if not cached:
            handler._send(404, {"ok": False, "error": "cached audio not found"})
            return True
        handler._send(200, {
            "ok": True,
            "key": raw_key,
            "cached": True,
            "audio_b64": cached["audio_b64"],
            "audio_sec": round(float(cached.get("duration") or 0.0), 3),
            "bytes": int(cached.get("bytes") or 0),
            "speed": float(cached.get("speed") or 1.0),
            "voice": str(cached.get("voice") or ""),
            "timing": cached.get("speech_timing"),
        })
        return True

    m_job = _JOB_PATH_RE.match(path)
    if m_job:
        jid = _parse_uuid(m_job.group(1))
        job = eta.get_job(jid, schema_name=schema)
        if job is None:
            handler._send(404, {"ok": False, "error": "job not found"})
            return True
        handler._send(200, {"ok": True, "job": _job_to_dict(job)})
        return True

    m_exec = _EXEC_PATH_RE.match(path)
    if m_exec:
        eid = _parse_uuid(m_exec.group(1))
        ex = eta.get_execution(eid, schema_name=schema)
        if ex is None:
            handler._send(404, {"ok": False, "error": "execution not found"})
            return True
        jobs = eta.list_execution_jobs(eid, schema_name=schema)
        handler._send(200, {
            "ok": True,
            "execution": _execution_to_dict(ex),
            "jobs": [_job_to_dict(j) for j in jobs],
        })
        return True

    if path == "/api/chat/events":
        q = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
        turn_id = (q.get("turn_id") or [""])[0].strip()
        if not turn_id:
            handler._send(400, {"ok": False, "error": "turn_id is required"})
            return True
        after_seq = _parse_after_seq(handler, q)
        if not turn_exists(turn_id, schema_name=schema):
            handler._send(404, {"ok": False, "error": "turn not found"})
            return True
        _stream_chat_events(handler, turn_id, schema, after_seq)
        return True

    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    schema = tenant.current_schema()
    uid = _user_id(handler)

    if path == "/api/upload":
        if not isinstance(data, dict):
            raise ValueError("upload payload must be an object")
        filename = _clean_upload_name(data.get("filename") or "file", "file")
        mime = str(data.get("mime") or "")
        try:
            import audio_ingest

            if audio_ingest.detect_audio(filename, mime):
                return False
        except Exception:
            pass
        raw_b64 = data.get("b64")
        if not isinstance(raw_b64, str) or not raw_b64.strip():
            raise ValueError("missing file data")
        if raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(raw_b64, validate=False)
        except Exception:
            raise ValueError("invalid base64 file data")
        if not raw:
            raise ValueError("That upload was empty.")
        import file_ingest

        if len(raw) > int(file_ingest.MAX_UPLOAD_BYTES):
            handler._send(413, {"ok": False, "error": "That file is too large. The upload limit is 1 GB.", "error_code": "too_large"})
            return True
        import object_store

        object_key = f"upload-tmp/{schema}/{uuid.uuid4().hex}"
        try:
            object_store.put_bytes(object_key, raw, content_type=mime or "application/octet-stream")
        except Exception as exc:
            handler._send(503, {"ok": False, "error": "Could not store that file: " + str(exc)[:200]})
            return True
        _submit_document_upload(handler, filename=filename, mime=mime, object_key=object_key, bytes_len=len(raw), schema=schema)
        return True

    if path == "/api/learning/action/async":
        if not isinstance(data, dict):
            raise ValueError("learning action payload must be an object")
        params = stage_audio_payload(data, prefix="learning", schema_name=schema)
        job = submit_learning_action_job(
            params=params,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    if path == "/api/prewarm":
        if not isinstance(data, dict):
            raise ValueError("prewarm payload must be an object")
        job = submit_prewarm_job(
            session_id=data.get("session_id"),
            schema_name=schema,
            user_id=uid,
        )
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    if path == "/api/tts/async":
        if not isinstance(data, dict):
            raise ValueError("tts payload must be an object")
        tts_text = data.get("text")
        if (tts_text is None or not str(tts_text).strip()) and data.get("message_id") is not None:
            import history_db

            try:
                mid = int(data.get("message_id"))
            except (TypeError, ValueError):
                raise ValueError("message_id must be an integer")
            if mid <= 0:
                raise ValueError("message_id must be positive")
            msg = history_db.get_message_for_tts(mid)
            if not msg:
                handler._send(404, {"ok": False, "error": "assistant message not found"})
                return True
            tts_text = str(msg.get("content") or "").strip()
            if not tts_text:
                raise ValueError("message has no text to speak")
        voice_in = data.get("voice")
        lang_in = data.get("language") or data.get("lang")
        if voice_in is None or lang_in is None:
            try:
                import tutor_app

                p_lang, p_voice = tutor_app._profile_voice_prefs()
            except Exception:
                p_lang, p_voice = None, None
            if lang_in is None:
                lang_in = p_lang
            if voice_in is None:
                voice_in = p_voice
        probe_req = normalize_tts_request(
            tts_text,
            speed=data.get("speed", 1.0),
            voice=voice_in,
            lang=lang_in,
        )
        probe_cached = tts_cache.get_cached(probe_req["key"])
        if probe_cached is not None:
            handler._send(200, {
                "ok": True,
                "key": probe_req["key"],
                "status": "succeeded",
                "cached": True,
                "audio_url": f"/api/tts?key={probe_req['key']}",
                "audio_b64": probe_cached["audio_b64"],
                "audio_sec": round(float(probe_cached.get("duration") or 0.0), 3),
                "speed": probe_req["speed"],
                "voice": probe_req["voice"],
                "language": probe_req["language"],
                "voice_fallback": bool(probe_req.get("voice_fallback")),
                "note": probe_req.get("note") or "",
                "timing": probe_cached.get("speech_timing"),
            })
            return True
        if not _quota_gate(handler, "tts_chars", max(1, len(probe_req["text"]))):
            return True
        cached, job, req = submit_tts_job(
            text=probe_req["text"],
            speed=probe_req["speed"],
            voice=voice_in,
            lang=lang_in,
            schema_name=schema,
            user_id=uid,
        )
        if cached is not None:
            handler._send(200, {
                "ok": True,
                "key": req["key"],
                "status": "succeeded",
                "cached": True,
                "audio_url": f"/api/tts?key={req['key']}",
                "audio_b64": cached["audio_b64"],
                "audio_sec": round(float(cached.get("duration") or 0.0), 3),
                "speed": req["speed"],
                "voice": req["voice"],
                "language": req["language"],
                "voice_fallback": bool(req.get("voice_fallback")),
                "note": req.get("note") or "",
                "timing": cached.get("speech_timing"),
            })
            return True
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "key": req["key"],
            "status": job.status.value,
            "cached": False,
            "voice": req["voice"],
            "language": req["language"],
            "voice_fallback": bool(req.get("voice_fallback")),
            "note": req.get("note") or "",
            "audio_url": f"/api/tts?key={req['key']}",
        })
        return True

    if path == "/api/oral_recall/grade/async":
        if not isinstance(data, dict):
            raise ValueError("oral recall payload must be an object")
        job = submit_oral_recall_grade_job(
            item=data.get("item"),
            rubric=data.get("rubric"),
            text=data.get("text"),
            thinking=data.get("thinking"),
            enabled=data.get("enabled"),
            timeout=data.get("timeout"),
            schema_name=schema,
            user_id=uid,
        )
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    if path == "/api/research/deep":
        if not isinstance(data, dict):
            raise ValueError("research payload must be an object")
        raw_urls = data.get("urls")
        if raw_urls is not None and not isinstance(raw_urls, list):
            raise ValueError("urls must be a list")
        ex = submit_deep_research_dag(
            query=str(data.get("query") or ""),
            urls=raw_urls,
            max_pages=data.get("max_pages", 6),
            total_chars=data.get("total_chars", 38000),
            save=bool(data.get("save", True)),
            schema_name=schema,
            user_id=uid,
        )
        handler._send(202, {
            "ok": True,
            "execution_id": ex.id,
            "status": ex.status.value,
            "total_jobs": ex.total_jobs,
        })
        return True

    if path == "/api/chat/async":
        if not isinstance(data, dict):
            raise ValueError("chat payload must be an object")
        if not _quota_gate(handler, "chat_turns", 1):
            return True
        chat_data = stage_audio_payload(data, prefix="chat", schema_name=schema)
        turn_id, job = submit_chat_turn_job(
            session_id=str(data.get("session_id") or ""),
            text=str(data.get("text") or ""),
            turn_id=str(data.get("turn_id") or "") or None,
            thinking=str(data.get("thinking") or "max"),
            web_research=data.get("web_research"),
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
            chat_data=chat_data,
        )
        handler._send(202, {
            "ok": True,
            "turn_id": turn_id,
            "job_id": job.id,
            "status": job.status.value,
            "stream_url": f"/api/chat/events?turn_id={turn_id}",
        })
        return True

    if path == "/api/asr/async":
        if not isinstance(data, dict):
            raise ValueError("asr payload must be an object")
        asr_payload = stage_audio_payload(data, prefix="asr", schema_name=schema)
        ex = submit_asr_dag(
            audio_b64=str(asr_payload.get("audio_b64") or ""),
            mime=str(data.get("mime") or "audio/webm"),
            language=data.get("language"),
            schema_name=schema,
            user_id=uid,
            audio_object_key=asr_payload.get("audio_object_key"),
        )
        handler._send(202, {
            "ok": True,
            "execution_id": ex.id,
            "status": ex.status.value,
            "total_jobs": ex.total_jobs,
        })
        return True

    if path == "/api/upload/extract/async":
        if not isinstance(data, dict):
            raise ValueError("extract payload must be an object")
        job = submit_file_extract_job(
            filename=str(data.get("filename") or "document"),
            mime=str(data.get("mime") or ""),
            content_b64=data.get("content_b64"),
            object_key=data.get("object_key"),
            max_chars=int(data.get("max_chars") or 180000),
            schema_name=schema,
            user_id=uid,
        )
        handler._send(202, {"ok": True, "job_id": job.id, "status": job.status.value})
        return True

    if path == "/api/documents/from_url/async":
        if not isinstance(data, dict):
            raise ValueError("url ingest payload must be an object")
        job = submit_url_ingest_job(
            params=data,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {"ok": True, "job_id": job.id, "status": job.status.value})
        return True

    if path == "/api/ops/backup":
        # Scoped backup-only endpoint usable with automation API tokens.
        job = submit_ops_task_job(
            task="data_backup",
            params={},
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {"ok": True, "task": "data_backup", "job_id": job.id, "status": job.status.value})
        return True

    if path == "/api/ops/async":
        if not isinstance(data, dict):
            raise ValueError("ops payload must be an object")
        task = str(data.get("task") or "").strip()
        params = data.get("params") if data.get("params") is not None else {}
        params = stage_audio_payload(params, prefix="ops", schema_name=schema)
        job = submit_ops_task_job(
            task=task,
            params=params,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {"ok": True, "task": task, "job_id": job.id, "status": job.status.value})
        return True

    if path in _ASYNC_OPS_ROUTES:
        task = _ASYNC_OPS_ROUTES[path]
        params = stage_audio_payload(data if isinstance(data, dict) else {}, prefix="ops", schema_name=schema)
        job = submit_ops_task_job(
            task=task,
            params=params,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {"ok": True, "task": task, "job_id": job.id, "status": job.status.value})
        return True

    m_lms = _LMS_REFRESH_ASYNC_RE.match(path)
    if m_lms:
        job = submit_ops_task_job(
            task="lms_refresh",
            params={"feed_id": int(m_lms.group(1))},
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {"ok": True, "task": "lms_refresh", "job_id": job.id, "status": job.status.value})
        return True

    if path == "/api/blog/publish/async":
        if not isinstance(data, dict):
            raise ValueError("blog payload must be an object")
        job = submit_blog_publish_job(
            slot=data.get("slot"),
            count=data.get("count", 1),
            force=bool(data.get("force", False)),
            mock=bool(data.get("mock", False)),
            topic=data.get("topic"),
            open_discovery=bool(data.get("open_discovery", False)),
            schema_name="public",
            user_id=uid,
        )
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    if path == "/api/llm/async":
        if not isinstance(data, dict):
            raise ValueError("llm payload must be an object")
        task = str(data.get("task") or "").strip()
        params = data.get("params") if data.get("params") is not None else {}
        params = stage_audio_payload(params, prefix="llm", schema_name=schema)
        quota_kind = quota_kind_for_task(task)
        if quota_kind and not _quota_gate(handler, quota_kind, 1):
            return True
        job = submit_llm_task_job(
            task=task,
            params=params,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {
            "ok": True,
            "task": task,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    if path in _ASYNC_LLM_ROUTES:
        if not isinstance(data, dict):
            raise ValueError("payload must be an object")
        task = _ASYNC_LLM_ROUTES[path]
        params = stage_audio_payload(data, prefix="llm", schema_name=schema)
        quota_kind = quota_kind_for_task(task)
        if quota_kind and not _quota_gate(handler, quota_kind, 1):
            return True
        job = submit_llm_task_job(
            task=task,
            params=params,
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
        )
        handler._send(202, {
            "ok": True,
            "task": task,
            "job_id": job.id,
            "status": job.status.value,
        })
        return True

    return False
