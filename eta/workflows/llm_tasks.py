"""Generic ETA IO handler executing all remaining inline LLM API routes.

Delegates directly to ``tutor_app.H.<method>`` via an in-memory capturing
handler proxy so business logic, parsing, and DB persistence stay single-source
with zero duplication.
"""
from __future__ import annotations

import io
import time
from typing import Any, Callable, Dict, Optional, Tuple

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_LLM_TASK = "zivo.llm.task"

# (tutor_app.H method name, quota_kind or None)
LLM_TASKS: Dict[str, Tuple[str, Optional[str]]] = {
    "selection_action": ("api_selection_action", "chat_turns"),
    "writing_analyze": ("api_writing_analyze", "chat_turns"),
    "code_review": ("api_code_review", None),
    "quiz_hint": ("api_quiz_hint", "chat_turns"),
    "quiz_followup": ("api_quiz_followup", "chat_turns"),
    "practice_block": ("api_practice_block", "chat_turns"),
    "plan_generate": ("api_plan_generate", "chat_turns"),
    "recap": ("api_recap_create", "chat_turns"),
    "whiteboard_check": ("api_whiteboard_check", "chat_turns"),
}


class EtaHandlerProxy:
    """Minimal in-memory stand-in for ``tutor_app.H`` inside ETA IO workers."""

    def __init__(
        self,
        *,
        path: str = "/api/chat",
        headers: Optional[Dict[str, str]] = None,
        user: Optional[Dict[str, Any]] = None,
        on_sse_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        quota_precharged: bool = False,
    ) -> None:
        self._quota_precharged = bool(quota_precharged)
        self.path = path
        self.headers = dict(headers or {})
        self._user = dict(user) if isinstance(user, dict) else None
        self._on_sse_event = on_sse_event
        self.status: int = 200
        self.body: Any = None
        self.extra_headers: Dict[str, str] = {}
        self.wfile = io.BytesIO()
        self.protocol_version = "HTTP/1.1"
        self.close_connection = False
        self._sse_active = False
        self._sse_closed = False
        self._sse_raw_answer = ""
        self._sse_visible_answer = ""
        self._sse_last_answer_at = 0.0
        self._active_answer_flight = None
        self._head_only = False
        self._request_auth_user = self._user

    def _current_user(self) -> Optional[Dict[str, Any]]:
        return self._user

    def _activate_principal(self, _user: Any = None) -> None:
        return None

    def _is_https_request(self) -> bool:
        return str(self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _quota_ok(self, _kind: str, _amount: int = 1) -> Dict[str, Any]:
        return {"ok": True}

    def _quota_gate(self, _kind: str, _amount: int = 1) -> bool:
        # Quota is enforced synchronously before submitting to ETA.
        return True

    def _send(self, code: int, body: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.status = int(code)
        self.body = body
        if extra_headers:
            self.extra_headers.update(extra_headers)
        if self._on_sse_event is not None:
            if 200 <= self.status < 300:
                self._sse_flush_answer(force=True)
                payload = body if isinstance(body, dict) else {"ok": True, "data": body}
                self._on_sse_event("done", payload)
            else:
                err = body.get("error") if isinstance(body, dict) else str(body)
                self._on_sse_event(
                    "error",
                    {
                        "status": self.status,
                        "error": str(err or "Request failed")[:400],
                        "payload": body if isinstance(body, dict) else {"ok": False, "error": str(body)},
                    },
                )

    def _sse_begin(self, meta: Optional[Dict[str, Any]] = None) -> None:
        self._sse_active = True
        self._sse_closed = False
        self._sse_raw_answer = ""
        self._sse_visible_answer = ""
        self._sse_last_answer_at = 0.0
        if isinstance(meta, dict) and meta and self._on_sse_event is not None:
            self._on_sse_event("meta", meta)

    def _sse_emit(self, event: str, payload: Dict[str, Any]) -> bool:
        if self._on_sse_event is not None:
            self._on_sse_event(str(event), dict(payload or {}))
        return True

    def _sse_close(self) -> None:
        self._sse_closed = True
        self._sse_active = False

    def _sse_flush_answer(self, force: bool = False) -> None:
        if not self._sse_active or self._sse_closed:
            return
        import tutor_app

        visible = tutor_app._visible_stream_text(self._sse_raw_answer)
        if visible == self._sse_visible_answer:
            return
        now = time.time()
        if not force and self._sse_last_answer_at and (now - self._sse_last_answer_at) < 0.035 and abs(len(visible) - len(self._sse_visible_answer)) < 28:
            return
        self._sse_visible_answer = visible
        self._sse_last_answer_at = now
        self._sse_emit("answer", {"text": visible, "chars": len(visible)})

    def _sse_answer_progress(self, ev: Any) -> None:
        if not self._sse_active or self._sse_closed or not isinstance(ev, dict):
            return
        typ = ev.get("type")
        if typ == "phase":
            phase = str(ev.get("phase") or "")
            if phase:
                self._sse_emit("phase", {"phase": phase})
            return
        if typ == "compact_start":
            if self._sse_raw_answer:
                self._sse_raw_answer = ""
                self._sse_visible_answer = ""
                self._sse_last_answer_at = 0.0
                self._sse_emit("answer", {"text": "", "chars": 0, "reset": True})
            return
        if typ != "answer":
            return
        if ev.get("reset"):
            self._sse_raw_answer = ""
            self._sse_visible_answer = ""
            self._sse_last_answer_at = 0.0
            self._sse_emit("answer", {"text": "", "chars": 0, "reset": True})
        delta = str(ev.get("delta") or "")
        if delta:
            self._sse_raw_answer += delta
        self._sse_flush_answer(force=False)

    def _send_chat_replay(self, rep: Dict[str, Any], sid: str, _data: Dict[str, Any]) -> bool:
        self._send(200, {"ok": True, "replay": True, "session_id": sid, "replayed": True, **dict(rep or {})})
        return True

    def _request_guest(self) -> Optional[Dict[str, Any]]:
        return None

    def _writing_selection(self) -> Any:
        import tutor_app

        return tutor_app.H._writing_selection(self)

    @staticmethod
    def _writing_payload(selected: Any, review: Any, reviewed_at: Any, cached: Any, extra: Any = None) -> Dict[str, Any]:
        import tutor_app

        return tutor_app.H._writing_payload(selected, review, reviewed_at, cached, extra=extra)

    def _plan_feed_payload(self, create: bool = True) -> Any:
        import tutor_app

        return tutor_app.H._plan_feed_payload(self, create=create)

    def api_data_restore_path(self, path_or_name: Any, *, mode: str = "replace", confirm: str = "") -> Any:
        import tutor_app

        return tutor_app.H.api_data_restore_path(self, path_or_name, mode=mode, confirm=confirm)

    def _after_restore_cleanup(self, keep_pi: bool = False) -> Any:
        import tutor_app

        return tutor_app.H._after_restore_cleanup(self, keep_pi=keep_pi)


def quota_kind_for_task(task: str) -> Optional[str]:
    entry = LLM_TASKS.get(str(task or "").strip())
    return entry[1] if entry else None


def handle_llm_task_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import tutor_app

    task = str(payload.get("task") or "").strip()
    if task not in LLM_TASKS:
        raise ValueError(f"Unsupported LLM task: {task}")
    method_name, _quota = LLM_TASKS[task]
    from eta.payload_store import cleanup_staged_audio, load_staged_audio

    raw_params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    params, audio_key = load_staged_audio(raw_params)
    user = payload.get("user") if isinstance(payload.get("user"), dict) else None
    proxy = EtaHandlerProxy(path=f"/api/{task}", user=user, quota_precharged=True)
    method = getattr(tutor_app.H, method_name)
    try:
        method(proxy, params)
    finally:
        cleanup_staged_audio(audio_key)
    return {
        "ok": 200 <= proxy.status < 300,
        "task": task,
        "status": proxy.status,
        "response": proxy.body,
    }


def submit_llm_task_job(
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
    if clean_task not in LLM_TASKS:
        raise ValueError(f"Unsupported LLM task: {clean_task}")
    if params is not None and not isinstance(params, dict):
        raise ValueError("params must be an object")
    return submit_job(
        name=NODE_LLM_TASK,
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
