"""Opt-in async ETA API routes and SSE turn-event relay.

Auto-discovered by ``feature_routes.py`` after auth, bearer-scope checks, and
tenant schema activation. Existing synchronous endpoints (/api/tts, /api/chat)
remain unchanged for backwards compatibility.

Routes:
    GET  /api/tts?key=<sha256>
    GET  /api/eta/jobs/<uuid>
    GET  /api/eta/executions/<uuid>
    GET  /api/chat/events?turn_id=<id>&after=<seq>
    POST /api/tts/async
    POST /api/oral_recall/grade/async
    POST /api/research/deep
    POST /api/chat/async
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import eta
import tenant
import tts_cache
from eta.models import EtaExecution, EtaJob
from eta.workflows.async_ops import normalize_tts_request, submit_oral_recall_grade_job, submit_tts_job
from eta.workflows.blog_publish import submit_blog_publish_job
from eta.workflows.chat_turn import stream_turn_events, submit_chat_turn_job, turn_exists
from eta.workflows.llm_tasks import quota_kind_for_task, submit_llm_task_job
from eta.workflows.ops_and_ingest import (
    submit_asr_dag,
    submit_file_extract_job,
    submit_ops_task_job,
    submit_url_ingest_job,
)
from eta.workflows.research_dag import submit_deep_research_dag

PRIORITY = 40

_LMS_REFRESH_ASYNC_RE = re.compile(r"^/api/lms/feeds/(\d{1,12})/refresh/async$")
_ASYNC_OPS_ROUTES = {
    "/api/hooks/test/async": "hook_test",
    "/api/data/backup/async": "data_backup",
    "/api/data/restore/async": "data_restore",
    "/api/data/prune/async": "data_prune",
    "/api/reading/coach/voice/async": "voice_reading_coach",
}

_ASYNC_LLM_ROUTES = {
    "/api/selection_action/async": "selection_action",
    "/api/writing/analyze/async": "writing_analyze",
    "/api/code_review/async": "code_review",
    "/api/reading/coach/async": "reading_coach",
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


def handle_get(handler: Any, path: str) -> bool:
    schema = tenant.current_schema()

    if path == "/api/tts":
        q = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
        raw_key = (q.get("key") or [""])[0].strip().lower()
        if not raw_key:
            return False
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
        probe_req = normalize_tts_request(
            tts_text,
            speed=data.get("speed", 1.0),
            voice=data.get("voice"),
            lang=data.get("language") or data.get("lang"),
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
                "timing": probe_cached.get("speech_timing"),
            })
            return True
        if not _quota_gate(handler, "tts_chars", max(1, len(probe_req["text"]))):
            return True
        cached, job, req = submit_tts_job(
            text=probe_req["text"],
            speed=probe_req["speed"],
            voice=probe_req["voice"],
            lang=probe_req["lang"],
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
                "timing": cached.get("speech_timing"),
            })
            return True
        handler._send(202, {
            "ok": True,
            "job_id": job.id,
            "key": req["key"],
            "status": job.status.value,
            "cached": False,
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
        turn_id, job = submit_chat_turn_job(
            session_id=str(data.get("session_id") or ""),
            text=str(data.get("text") or ""),
            turn_id=str(data.get("turn_id") or "") or None,
            thinking=str(data.get("thinking") or "max"),
            web_research=data.get("web_research"),
            schema_name=schema,
            user_id=uid,
            user=_user_obj(handler),
            chat_data=data,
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
        ex = submit_asr_dag(
            audio_b64=str(data.get("audio_b64") or ""),
            mime=str(data.get("mime") or "audio/webm"),
            language=data.get("language"),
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

    if path == "/api/ops/async":
        if not isinstance(data, dict):
            raise ValueError("ops payload must be an object")
        task = str(data.get("task") or "").strip()
        params = data.get("params") if data.get("params") is not None else {}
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
        params = data if isinstance(data, dict) else {}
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
        quota_kind = quota_kind_for_task(task)
        if quota_kind and not _quota_gate(handler, quota_kind, 1):
            return True
        job = submit_llm_task_job(
            task=task,
            params=data,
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
