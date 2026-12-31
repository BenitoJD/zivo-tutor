#!/usr/bin/env python3
"""Zivo MCP server: let MCP-capable LLM clients operate Zivo.

Zivo is a hosted, voice-first AI tutor. This server exposes Zivo's hosted HTTP API
(default https://zivo.fyi) to MCP clients such as Claude Desktop, Cursor, Codex or any
other Model Context Protocol host.

Transports:
  stdio              default; launch by the MCP client (no network listener).
  streamable-http    optional loopback listener at http://127.0.0.1:8788/mcp.

Environment:
  ZIVO_MCP_URL / ZIVO_URL   Zivo app origin (default https://zivo.fyi)
  ZIVO_TOKEN                scoped API token sent as Authorization: Bearer on every request
  ZIVO_MCP_TIMEOUT          default timeout in seconds for normal API reads (120)
  ZIVO_MCP_CHAT_TIMEOUT     timeout for tutor turns (900)
  ZIVO_MCP_UPLOAD_TIMEOUT   timeout for file uploads (600)
  ZIVO_MCP_MAX_UPLOAD_MB    local upload cap through MCP (default 100; Zivo itself allows 1 GB)
  ZIVO_MCP_ALLOWED_ROOTS    optional os.pathsep-separated allowlist for attachment paths
  ZIVO_MCP_TRANSPORT        stdio | streamable-http (CLI --transport overrides)
  ZIVO_MCP_HOST / ZIVO_MCP_PORT / ZIVO_MCP_PATH   HTTP transport options

The MCP server never calls an LLM provider directly and never touches Postgres or
the filesystem beyond optional attachment uploads. Every tutor turn is executed by
the Zivo server through Pi, Zivo's only LLM runtime. Chat turns are text-only: the
server sends ``speak: false`` and strips audio blobs from responses.

Hosted Zivo requires a scoped API token in ``ZIVO_TOKEN`` (raw tokens start with
``zvp_``). When ``ZIVO_TOKEN`` is set the base URL must use https unless it points
at localhost / loopback. API 401 and 403 responses surface as readable errors that
include the server message and any required scope.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import http.client
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError, ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

VERSION = "1.0.0"
DEFAULT_ZIVO_URL = "https://zivo.fyi"
DEFAULT_MAX_UPLOAD_MB = 100
HARD_MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # Zivo's own raw upload limit
LIBRARY_TYPES = ("flowchart", "mindmap", "timeline", "compare", "terms", "steps", "flashcards", "codereview", "cloze", "shortanswer", "worked", "quiz", "diagram")
MEMORY_KINDS = ("fact", "preference", "goal", "identity")
PROFILE_LIMITS = {"name": 80, "location": 120, "profession": 120, "about": 800}
MEMORY_TEXT_LIMIT = 240
LIBRARY_QUIZ_PREVIEW = "Quick check - explanation hidden until the learner attempts it."
SESSIONS_SERVER_CAP = 200
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")

INSTRUCTIONS = (
    "Zivo is a hosted, voice-first AI tutor at https://zivo.fyi. This server lets you operate Zivo through its hosted HTTP API. "
    "Read the zivo://guide resource before your first workflow. Use zivo_chat to ask Zivo to teach, explain, quiz or draw; "
    "continue the same chat by passing the returned session_id. For review, call zivo_review_summary and zivo_review_queue, "
    "present ONE item at a time, wait for the learner's answer, then submit it through zivo_review_answer (quick checks, server graded) "
    "or zivo_review_grade (flashcards, self-rated Again/Hard/Good/Easy). Never reveal a quiz's correct option or a flashcard's back "
    "before the learner attempts it. Use zivo_list_sessions / zivo_get_session to inspect history and zivo_attach_file + zivo_chat "
    "to study files. All chat turns run through Pi, Zivo's only LLM runtime; MCP chat is text-only (no audio is generated or returned). "
    "If Zivo is unreachable, tell the user to check their connection and ZIVO_MCP_URL / ZIVO_URL. "
    "Zivo uses a scoped API token in ZIVO_TOKEN; when it is set, HTTPS is required for non-loopback URLs. "
    "If a request fails with HTTP 401 or 403, show the server message and check the token, expiry and required scope."
)

GUIDE_MARKDOWN = """# Zivo MCP operating guide

Zivo is a hosted, single-learner AI tutor at https://zivo.fyi. This MCP server is a thin, stateless bridge to the Zivo app; every tutor turn executes through Pi, Zivo's only LLM runtime. Zivo's data (history, review items, attempts, profile, memories) lives in the account's PostgreSQL workspace on the Zivo server.

## Recommended workflows

### 1. Teach a topic
1. Call `zivo_chat` with a clear learner question and optional `reasoning_effort` (`low`, `high`, `max`; omit for Auto).
2. Read the returned `reply`, `quiz`, `diagram`, `blocks` and `sources`. Keep the returned `session_id` for follow-ups.
3. If a quick check is present, show the question and options A-D to the learner WITHOUT the answer. When they answer, call `zivo_quiz_answer` with `{session_id, message_id, answer}` and report the returned correctness and explanation. Never invent a verdict.
4. Use `zivo_get_session` to revisit an earlier chat and `zivo_list_sessions` to find it.

### 2. Study the learner's own file
1. Upload with `zivo_attach_file({path})` to get an `attachment_id` (attachments live in Zivo server memory for about 6 hours) and a `document_id` when the upload was saved to the Source Shelf.
2. Call `zivo_chat` with `attachment_ids: [id]` (or `attachment_paths: [path]` to upload inline) and ask Zivo to explain, quiz or make flashcards from the file.
3. Saved shelf documents stay across chats and restarts. Find them with `zivo_list_documents` (optional query/collection filter), read one with `zivo_get_document`, and pass `document_ids: [id]` to `zivo_chat`. Remove one with `zivo_delete_document` only when the learner asks.
4. Pass the same attachment/document ids on follow-up turns while they are still valid. `zivo_chat` does not accept attachments or document ids on `edit_message_id` re-asks.

### 3. Run a review session
1. `zivo_review_summary` gives due counts and 7-day accuracy. `zivo_review_queue({mode:"due", limit:10})` returns topic-interleaved items. Quiz items deliberately omit the answer and explanation; flashcards include `prompt` and `answer_text`.
2. Present ONE item at a time.
   - Quick check: ask the learner to choose A-D, then call `zivo_review_answer({item_id, selected, elapsed_ms?})`. Report whether it was correct, the correct answer, and the explanation.
   - Flashcard: show `prompt`, let the learner recall, reveal `answer_text`, ask Again / Hard / Good / Easy, then call `zivo_review_grade({item_id, grade, elapsed_ms?})` (or `{message_id, block_index, card_index, grade}`).
3. After each rating, report the next due interval from the response `item`. Finish with `zivo_mastery` for the topic breakdown and `zivo_review_queue` to see what remains.

### 4. Review mistakes and plan
- `zivo_mastery` lists topics, mastery, quiz accuracy, recent attempts and selected/correct answer text.
- `zivo_get_session` returns stored messages with `quiz_answer`, `blocks`, `code_reviews` and `review_items`.
- Ask Zivo to re-teach missed ideas with `zivo_chat`, then create a fresh check via the chat (Zivo decides whether to emit a quiz/study block).

## Spoiler and honesty rules
- Never reveal a quiz's correct option, a flashcard's back, or a code review's bug line/fix before the learner has attempted it. `zivo_review_queue` omits spoilers for you, and `zivo_list_library` / `zivo://library` redact quiz answer explanations from preview fields; `zivo_get_session` may contain stored answers, so do not quote them prematurely.
- Submit answers through the server tools so attempts and schedules are recorded. Do not claim a score or due date the tool did not return.
- Zivo can be wrong. Encourage the learner to verify important facts, and cite sources from the reply's `sources` when present.

## What runs where
- `zivo_chat` runs a real Pi tutor turn on the hosted Zivo server. It can take seconds to minutes depending on reasoning effort and tools. It is text-only here (`speak:false`); audio is never returned.
- Uploads are extracted locally (PDF, DOCX, TXT, Markdown, CSV, JSON, HTML, images with OCR) and attachments are held in Zivo server memory for about 6 hours. `ZIVO_MCP_ALLOWED_ROOTS` can restrict which local paths may be uploaded.
- `zivo_list_sessions`, `zivo_get_session`, review tools, mastery, library, insights, profile and writing coach are read/write operations against the same account state the Zivo web app uses.
- MCP configuration variables: `ZIVO_URL` or `ZIVO_MCP_URL` (default https://zivo.fyi), `ZIVO_TOKEN` (scoped API token), `ZIVO_MCP_TIMEOUT` (120s), `ZIVO_MCP_CHAT_TIMEOUT` (900s), `ZIVO_MCP_UPLOAD_TIMEOUT` (600s), `ZIVO_MCP_MAX_UPLOAD_MB` (100), `ZIVO_MCP_ALLOWED_ROOTS`.
- The optional HTTP transport binds loopback only by default: `python zivo_mcp.py --transport streamable-http --port 8788` exposes `http://127.0.0.1:8788/mcp`. Remote binding requires `ZIVO_MCP_ALLOW_REMOTE=1` plus `ZIVO_MCP_ALLOWED_HOSTS` and is not authenticated by itself.

## Authentication and hosted MCP
- Hosted Zivo requires an API token created in Account > API tokens and MCP. Create the token in the browser, copy it once, then set `ZIVO_TOKEN` in the MCP client environment.
- When `ZIVO_TOKEN` is set, every request sends `Authorization: Bearer <token>`. Tokens are scoped to read, chat, review, write and automation. Unknown routes and routes outside the token scopes are denied with HTTP 403 `insufficient_scope`; missing, expired or revoked tokens get HTTP 401.
- A token must use an `https://` base URL unless the host is localhost or loopback. `ZIVO_MCP_URL` or `ZIVO_URL` may point at the hosted origin such as `https://zivo.fyi`.
- Token management, account, data backup/restore and Google integration routes are cookie-only and are not reachable with a bearer token. On HTTP 401 check that the token was copied completely and is not revoked or expired. On HTTP 403 check that the token includes the required scope. The MCP server surfaces these server messages verbatim.

## Tools at a glance
- Tutor: `zivo_chat`, `zivo_attach_file`, `zivo_health`
- Source Shelf: `zivo_list_documents`, `zivo_get_document`, `zivo_delete_document`
- History: `zivo_list_sessions`, `zivo_get_session`, `zivo_rename_session`, `zivo_delete_session`, `zivo_list_library`, `zivo_get_insights`
- Practice: `zivo_quiz_answer`, `zivo_code_review`, `zivo_review_queue`, `zivo_review_summary`, `zivo_review_answer`, `zivo_review_grade`, `zivo_mastery`
- Authoring & plan: `zivo_make_quiz_pack`, `zivo_batch_quiz_packs`, `zivo_make_diagram`, `zivo_job_status`, `zivo_list_plan`, `zivo_generate_plan`, `zivo_add_plan_item`, `zivo_update_plan_item`, `zivo_delete_plan_item`
- Automation: `zivo_events_since`, `zivo_backup_create`, `zivo_export_anki`, `zivo_list_sql_datasets`, `zivo_sql_query`
- Local events: turn_finished, review_due, backup_done, diagram_finished (poll `zivo_events_since`; push webhook endpoints via `/api/hooks`).
- Learner: `zivo_get_profile`, `zivo_update_profile`, `zivo_remember`, `zivo_forget_memory`
- Writing: `zivo_writing_coach`

## Resources at a glance
`zivo://guide`, `zivo://health`, `zivo://documents`, `zivo://review/summary`, `zivo://review/queue`, `zivo://mastery`, `zivo://profile`, `zivo://sessions/recent`, `zivo://library`, `zivo://insights`, `zivo://events`, `zivo://sessions/{session_id}`.

## Prompts at a glance
`tutor_me`, `quiz_me`, `daily_review`, `review_my_mistakes`, `study_from_file`, `plan_my_learning`, `study_session_runner`.
"""


# ── Errors and HTTP bridge ─────────────────────────────────────────────────
class ZivoApiError(Exception):
    """A failed request to the Zivo HTTP API."""

    def __init__(self, message: str, *, status: Optional[int] = None, method: str = "", path: str = ""):
        super().__init__(message)
        self.status = status
        self.method = method
        self.path = path

    def __str__(self) -> str:
        base = super().__str__()
        if self.status is not None:
            return "Zivo API %s %s failed (HTTP %s): %s" % (self.method, self.path, self.status, base)
        return base


def zivo_token() -> str:
    """Return the configured bearer token ('' when unset) after light validation."""
    raw = str(os.environ.get("ZIVO_TOKEN") or "").strip()
    if not raw:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", raw):
        raise ZivoApiError(
            "invalid ZIVO_TOKEN; use the raw token shown once when the API token was created"
        )
    return raw


def _is_loopback_host(host: Any) -> bool:
    """True for localhost, *.localhost and loopback IP literals."""
    import ipaddress

    name = str(host or "").strip().lower().strip("[]")
    if not name:
        return False
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return bool(ipaddress.ip_address(name).is_loopback)
    except ValueError:
        return False


def zivo_base_url() -> str:
    raw = (os.environ.get("ZIVO_MCP_URL") or os.environ.get("ZIVO_URL") or DEFAULT_ZIVO_URL).strip().rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        parsed = None
    if (parsed is None or parsed.scheme not in ("http", "https") or not parsed.netloc
            or parsed.query or parsed.fragment or parsed.username or parsed.password
            or re.search(r"\s", raw)):
        raise ZivoApiError(
            "invalid Zivo URL %r; set ZIVO_MCP_URL or ZIVO_URL to an absolute http(s) URL without query, fragment or credentials" % raw
        )
    if zivo_token() and parsed.scheme != "https" and not _is_loopback_host(parsed.hostname):
        raise ZivoApiError(
            "ZIVO_TOKEN requires an https ZIVO_MCP_URL or ZIVO_URL for non-loopback hosts; "
            "use an https:// URL or point at localhost"
        )
    return raw


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


def _api_timeout(kind: str = "default") -> float:
    if kind == "chat":
        return float(_env_int("ZIVO_MCP_CHAT_TIMEOUT", 900))
    if kind == "upload":
        return float(_env_int("ZIVO_MCP_UPLOAD_TIMEOUT", 600))
    return float(_env_int("ZIVO_MCP_TIMEOUT", 120))


def _api_request(method: str, path: str, payload: Any = None, *, raw: Optional[bytes] = None,
                 headers: Optional[dict[str, str]] = None, timeout: Optional[float] = None) -> Any:
    """Synchronous JSON request to the running Zivo server (run in a worker thread)."""
    base = zivo_base_url()
    token = zivo_token()
    if not path.startswith("/"):
        path = "/" + path
    url = base + path
    hdrs: dict[str, str] = {"Accept": "application/json", "User-Agent": "zivo-mcp/%s" % VERSION}
    if token:
        hdrs["Authorization"] = "Bearer " + token
    data: Optional[bytes] = None
    if raw is not None:
        data = bytes(raw)
        if headers:
            hdrs.update(headers)
    elif payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
    elif method.upper() in ("POST", "PATCH", "PUT", "DELETE") and headers:
        hdrs.update(headers)
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    wait = timeout if timeout is not None else _api_timeout("default")
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            status = int(getattr(response, "status", 200) or 200)
            body = response.read()
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read() or b""
        except Exception:
            pass
        code = int(exc.code or 0)
        message = ""
        parsed_error = None
        try:
            parsed_error = json.loads(body.decode("utf-8", "replace")) if body else None
            if isinstance(parsed_error, dict):
                message = str(parsed_error.get("error") or parsed_error.get("message") or "")
        except Exception:
            parsed_error = None
        if not message:
            message = body.decode("utf-8", "replace").strip()[:300] or str(exc.reason or "request failed")
        clean_path = path.split("?", 1)[0]
        if code == 401:
            raise ZivoApiError(
                "Zivo API authentication failed (HTTP 401): %s. Check ZIVO_TOKEN and create a new token if it was revoked or expired."
                % message[:480], status=code, method=method.upper(), path=clean_path)
        if code == 403:
            err_code = ""
            required = ""
            if isinstance(parsed_error, dict):
                err_code = str(parsed_error.get("error_code") or parsed_error.get("code") or "")
                req_val = (parsed_error.get("required_scope") or parsed_error.get("scope")
                           or parsed_error.get("required_scopes") or "")
                if isinstance(req_val, (list, tuple)):
                    required = ", ".join(str(x) for x in req_val)
                elif req_val:
                    required = str(req_val)
            scope_hit = ("scope" in message.lower() or "scope" in err_code.lower() or bool(required))
            if scope_hit:
                detail = "Zivo API insufficient scope (HTTP 403): %s" % message[:460]
                if required and required not in message:
                    detail += " (required scope: %s)" % required[:120]
                elif err_code and err_code not in message:
                    detail += " (%s)" % err_code[:80]
                raise ZivoApiError(detail, status=code, method=method.upper(), path=clean_path)
            raise ZivoApiError(
                "Zivo API access denied (HTTP 403): %s" % message[:520],
                status=code, method=method.upper(), path=clean_path)
        raise ZivoApiError(message[:600], status=code, method=method.upper(), path=clean_path)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ZivoApiError(
            "Zivo server is not reachable at %s (%s). Check your network connection and "
            "ZIVO_MCP_URL / ZIVO_URL, then try again."
            % (base, reason), status=None, method=method.upper(), path=path.split("?", 1)[0])
    text = body.decode("utf-8", "replace")
    clean_path = path.split("?", 1)[0]
    if not text.strip():
        raise ZivoApiError("empty response body; expected JSON from the Zivo server", status=status, method=method.upper(), path=clean_path)
    try:
        parsed = json.loads(text)
    except ValueError:
        snippet = " ".join(text.strip().split())[:200]
        raise ZivoApiError("expected JSON but got: %s" % snippet, status=status, method=method.upper(), path=clean_path)
    if not isinstance(parsed, dict):
        raise ZivoApiError("expected a JSON object from the Zivo server, got %s" % type(parsed).__name__,
                           status=status, method=method.upper(), path=clean_path)
    return parsed


async def _tool_api(method: str, path: str, payload: Any = None, *, raw: Optional[bytes] = None,
                    headers: Optional[dict[str, str]] = None, timeout: Optional[float] = None) -> Any:
    try:
        return await asyncio.to_thread(_api_request, method, path, payload, raw=raw, headers=headers, timeout=timeout)
    except ZivoApiError as exc:
        raise ToolError(str(exc))


def _background_poll_path(job_id: Any, kind: str) -> str:
    jid = urllib.parse.quote(str(job_id or ""), safe="")
    if kind == "eta":
        return "/api/eta/jobs/" + jid
    if kind == "ingest":
        return "/api/ingest/jobs/" + jid
    return "/api/jobs/" + jid


def _extract_background_result(job: dict[str, Any], kind: str) -> dict[str, Any]:
    status = str(job.get("status") or "")
    if kind == "eta":
        if status != "succeeded":
            raise ToolError(str(job.get("error") or "Zivo background task failed."))
        wrapped = job.get("result") or {}
        response = wrapped.get("response") if isinstance(wrapped, dict) and isinstance(wrapped.get("response"), dict) else {}
        if isinstance(wrapped, dict) and (wrapped.get("ok") is False or response.get("ok") is False):
            raise ToolError(str(response.get("error") or "Zivo background task failed."))
        return response if response else (wrapped if isinstance(wrapped, dict) else {})
    if status not in ("ready", "succeeded"):
        raise ToolError(str(job.get("error") or "Zivo background task failed."))
    result = job.get("result") or {}
    if isinstance(result, dict) and result.get("ok") is False:
        raise ToolError(str(result.get("error") or "Zivo background task failed."))
    return result if isinstance(result, dict) else {}


async def _tool_background(submit_path: str, payload: Any, *, timeout: Optional[float] = None,
                           kind: str = "eta") -> dict[str, Any]:
    wait_s = float(timeout or _api_timeout("chat"))
    submitted = await _tool_api("POST", submit_path, payload, timeout=wait_s)
    if not isinstance(submitted, dict):
        raise ToolError("unexpected response from Zivo")
    if not submitted.get("ok"):
        raise ToolError(str(submitted.get("error") or "Zivo request failed."))
    job_id = submitted.get("job_id")
    if not job_id:
        return submitted
    deadline = time.monotonic() + wait_s
    interval = 0.35
    terminal = {"succeeded", "failed", "cancelled"} if kind == "eta" else {"ready", "failed", "cancelled"}
    while True:
        body = await _tool_api("GET", _background_poll_path(job_id, kind))
        job = body.get("job") if isinstance(body, dict) and isinstance(body.get("job"), dict) else body
        if not isinstance(job, dict):
            raise ToolError("unexpected background job response from Zivo")
        status = str(job.get("status") or "")
        if status in terminal:
            return _extract_background_result(job, kind)
        if time.monotonic() >= deadline:
            raise ToolError("Timed out waiting for Zivo to finish the background task.")
        await asyncio.sleep(min(interval, 2.0))
        interval = min(2.0, interval * 1.5)


async def _resource_api(method: str, path: str, payload: Any = None) -> Any:
    try:
        return await asyncio.to_thread(_api_request, method, path, payload)
    except ZivoApiError as exc:
        if exc.status == 404:
            raise ResourceNotFoundError(str(exc))
        raise ResourceError(str(exc))


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


# ── Argument and upload helpers ────────────────────────────────────────────
def _strict_int(value: Any, name: str, minimum: Optional[int] = None, maximum: Optional[int] = None,
                required: bool = True) -> Optional[int]:
    if value is None:
        if required:
            raise ToolError("%s is required" % name)
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError("%s must be an integer" % name)
    if minimum is not None and value < minimum:
        raise ToolError("%s must be >= %d" % (name, minimum))
    if maximum is not None and value > maximum:
        raise ToolError("%s must be <= %d" % (name, maximum))
    return value


def _valid_session_id(value: Any) -> str:
    sid = str(value or "").strip()
    if not SESSION_ID_RE.fullmatch(sid):
        raise ValueError("session_id must be 4-80 characters: letters, digits, underscores or hyphens")
    return sid


def _session_id(value: Any) -> str:
    try:
        return _valid_session_id(value)
    except ValueError as exc:
        raise ToolError(str(exc))


def _document_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,80}", value.strip()):
        raise ToolError("document_id must be 4-80 letters, digits, underscores or hyphens")
    return value.strip()


def _text(value: Any, name: str, *, required: bool = True, max_len: int = 4000) -> Optional[str]:
    if value is None:
        if required:
            raise ToolError("%s is required" % name)
        return None
    if not isinstance(value, str):
        raise ToolError("%s must be a string" % name)
    text = value.strip()
    if required and not text:
        raise ToolError("%s cannot be empty" % name)
    if len(text) > max_len:
        raise ToolError("%s is too long (max %d characters)" % (name, max_len))
    return text


def _max_upload_bytes() -> int:
    max_mb = _env_int("ZIVO_MCP_MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB)
    return min(max_mb * 1024 * 1024, HARD_MAX_UPLOAD_BYTES)


def _resolve_upload_path(path: Any) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise ToolError("path is required")
    candidate = Path(os.path.expanduser(raw)).resolve()
    allowed = (os.environ.get("ZIVO_MCP_ALLOWED_ROOTS") or "").strip()
    if allowed:
        roots = []
        for part in allowed.split(os.pathsep):
            part = part.strip()
            if part:
                try:
                    roots.append(Path(os.path.expanduser(part)).resolve())
                except OSError:
                    continue
        if not roots or not any(candidate == root or root in candidate.parents for root in roots):
            raise ToolError("path is outside ZIVO_MCP_ALLOWED_ROOTS")
    if not candidate.is_file():
        raise ToolError("file not found or not a regular file: %s" % candidate)
    try:
        size = candidate.stat().st_size
    except OSError as exc:
        raise ToolError("could not read file %s: %s" % (candidate, exc))
    max_bytes = _max_upload_bytes()
    if size > max_bytes:
        raise ToolError("file is %.1f MB; MCP uploads are capped at %d MB (set ZIVO_MCP_MAX_UPLOAD_MB to raise it, up to 1024 MB)" % (size / 1048576.0, max_bytes // (1024 * 1024)))
    return candidate


def _wait_api_job(job_id: Any, *, timeout: Optional[float] = None, kind: str = "eta") -> dict[str, Any]:
    """Poll an ETA or ingest job until it reaches a terminal state; returns its job dict."""
    jid = urllib.parse.quote(str(job_id or ""), safe="")
    path = ("/api/eta/jobs/" if kind == "eta" else "/api/ingest/jobs/") + jid
    deadline = time.monotonic() + float(timeout or _api_timeout("upload"))
    interval = 0.25
    terminal = {"succeeded", "failed", "cancelled"} if kind == "eta" else {"ready", "failed", "cancelled"}
    while True:
        body = _api_request("GET", path)
        job = body.get("job") if isinstance(body, dict) and isinstance(body.get("job"), dict) else body
        if not isinstance(job, dict):
            raise ZivoApiError("unexpected job status response from Zivo")
        status = str(job.get("status") or "")
        if status in terminal:
            return job
        if time.monotonic() >= deadline:
            raise ZivoApiError("Timed out waiting for Zivo to finish the background job.")
        time.sleep(min(interval, 2.0))
        interval = min(2.0, interval * 1.5)


def _upload_candidate(candidate: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read a validated file with a bounded read and upload its raw bytes to Zivo."""
    max_bytes = _max_upload_bytes()
    try:
        with candidate.open("rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError as exc:
        raise ZivoApiError("could not read file %s: %s" % (candidate, exc))
    if len(data) > max_bytes:
        raise ZivoApiError("file %s exceeds the %d MB MCP upload cap" % (candidate.name, max_bytes // (1024 * 1024)))
    filename = candidate.name
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    query = urllib.parse.urlencode({"filename": filename, "mime": mime})
    try:
        result = _api_request("POST", "/api/upload?" + query, raw=data, headers={"Content-Type": mime}, timeout=_api_timeout("upload"))
    except ZivoApiError as exc:
        raise ToolError(str(exc))
    if isinstance(result, dict) and result.get("ok") and result.get("job_id") and result.get("status") != "ready":
        try:
            if result.get("kind") == "audio":
                job = _wait_api_job(result.get("job_id"), timeout=_api_timeout("upload"), kind="ingest")
                if job.get("status") != "ready":
                    raise ZivoApiError(str(job.get("error") or "Audio upload failed."))
                r = job.get("result") or {}
                doc = job.get("document") or r.get("document") or {}
                doc_id = job.get("document_id") or r.get("document_id") or doc.get("id")
                result = {
                    "ok": bool(doc_id), "id": doc_id, "document_id": doc_id,
                    "filename": doc.get("filename") or filename, "chars": doc.get("chars"),
                    "truncated": bool(doc.get("truncated")), "format": doc.get("format") or "txt",
                    "bytes": doc.get("bytes"), "preview": doc.get("preview") or "",
                    "durable": True, "deduped": bool(r.get("deduped")),
                }
            else:
                job = _wait_api_job(result.get("job_id"), timeout=_api_timeout("upload"), kind="eta")
                if job.get("status") != "succeeded":
                    raise ZivoApiError(str(job.get("error") or "Upload failed."))
                wrapped = job.get("result") or {}
                response = wrapped.get("response") if isinstance(wrapped.get("response"), dict) else {}
                if wrapped.get("ok") is False or response.get("ok") is False:
                    raise ZivoApiError(str(response.get("error") or job.get("error") or "Upload failed."))
                result = response
        except ZivoApiError as exc:
            raise ToolError(str(exc))
    if not isinstance(result, dict) or not result.get("ok") or not result.get("id"):
        raise ToolError("Zivo upload failed: %s" % (result.get("error") if isinstance(result, dict) else "unexpected response"))
    info = {
        "attachment_id": result.get("id"), "filename": result.get("filename") or filename,
        "chars": result.get("chars"), "truncated": bool(result.get("truncated")),
        "format": result.get("format"), "bytes": result.get("bytes"), "preview": result.get("preview") or "",
        "durable": bool(result.get("durable")), "deduped": bool(result.get("deduped")),
    }
    if result.get("document_id"):
        info["document_id"] = result.get("document_id")
    if result.get("pages") is not None:
        info["pages"] = result.get("pages")
    if result.get("ocr_confidence") is not None:
        info["ocr_confidence"] = result.get("ocr_confidence")
    if result.get("collection_id") is not None:
        info["collection_id"] = result.get("collection_id")
    return result, info


def _upload_from_path(path: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve, validate and upload a local file through Zivo's raw upload endpoint."""
    return _upload_candidate(_resolve_upload_path(path))


def _ann(*, read_only: bool = False, destructive: bool = False, idempotent: bool = False,
         open_world: bool = False) -> ToolAnnotations:
    return ToolAnnotations(title=None, read_only_hint=read_only, destructive_hint=destructive,
                           idempotent_hint=idempotent, open_world_hint=open_world)


def _health_summary(data: dict[str, Any]) -> dict[str, Any]:
    keys = ("ok", "llm_runner", "llm", "reasoning", "reasoning_levels", "reasoning_modes", "pi_tutor", "pi_diagram",
            "web_research", "review_queue", "history", "live_listening", "live_asr", "asr", "tts", "uploads",
            "code_review", "document_search", "compaction", "database", "voice_speed", "writing_coach",
            "cache", "pi_cache")
    return {k: data.get(k) for k in keys if k in data}


def _redact_library_item(item: Any) -> Any:
    """Hide quiz answer explanations that Zivo's library payload carries in `preview`."""
    if not isinstance(item, dict):
        return item
    clean = dict(item)
    t = str(clean.get("type") or "").lower()
    if t == "quiz":
        clean["preview"] = LIBRARY_QUIZ_PREVIEW
        clean["spoiler_redacted"] = True
    elif t in ("cloze", "shortanswer", "worked"):
        clean["preview"] = "Practice block (%s). Answer and explanation redacted from previews." % t
        clean["spoiler_redacted"] = True
    elif t == "codereview":
        clean["preview"] = "Verification check. Verdict, line numbers, explanation and fix redacted from previews."
        clean["spoiler_redacted"] = True
    elif t == "flashcards":
        clean["preview"] = "Flashcard deck. Card backs redacted from previews."
        clean["spoiler_redacted"] = True
    elif t == "mnemonic":
        clean["preview"] = "Mnemonic story. Peg details redacted from previews."
        clean["spoiler_redacted"] = True
    return clean


# ── MCP server ─────────────────────────────────────────────────────────────
_TOOL_PARAM_NAMES: Optional[dict[str, tuple[str, ...]]] = None


async def _allowed_tool_arguments() -> dict[str, tuple[str, ...]]:
    global _TOOL_PARAM_NAMES
    if _TOOL_PARAM_NAMES is None:
        tools = await mcp.list_tools()
        _TOOL_PARAM_NAMES = {
            tool.name: tuple(((tool.input_schema or {}).get("properties") or {}).keys())
            for tool in tools
        }
    return _TOOL_PARAM_NAMES


async def _reject_unknown_tool_arguments(ctx: Any, call_next: Any) -> Any:
    """Return a readable tool error for unknown/misspelled arguments (the SDK otherwise ignores them)."""
    if getattr(ctx, "method", None) == "tools/call" and isinstance(getattr(ctx, "params", None), Mapping):
        params = ctx.params
        name = params.get("name")
        args = params.get("arguments")
        if isinstance(name, str) and isinstance(args, Mapping):
            allowed = (await _allowed_tool_arguments()).get(name)
            if allowed is not None:
                unknown = sorted(str(key) for key in args.keys() if key not in allowed)
                if unknown:
                    allowed_text = ", ".join(allowed) if allowed else "none (this tool takes no arguments)"
                    return CallToolResult(
                        content=[TextContent(
                            type="text",
                            text="Unknown argument%s for %s: %s. Allowed arguments: %s." % (
                                "s" if len(unknown) != 1 else "", name, ", ".join(unknown), allowed_text),
                        )],
                        is_error=True,
                    )
    return await call_next(ctx)


mcp = MCPServer(
    name="zivo",
    title="Zivo Tutor",
    description="Operate Zivo, a hosted voice-first AI tutor: tutor turns, study library, history, spaced review queue, mastery map, profile and writing coach.",
    instructions=INSTRUCTIONS,
    version=VERSION,
    middleware=[_reject_unknown_tool_arguments],
)


# ── Tutor tools ────────────────────────────────────────────────────────────
@mcp.tool(
    name="zivo_chat",
    title="Ask Zivo to teach",
    description=(
        "Run a real tutor turn through Zivo (via Pi, Zivo's only LLM runtime). Returns Zivo's explanation, optional quiz, "
        "study blocks (flashcards, flowchart, mind map, timeline, compare, terms, steps, code review), sources and review items. "
        "Continue the same chat by passing the returned session_id. Text-only here (no audio). Use attachment_ids from zivo_attach_file, "
        "attachment_paths for local files, or document_ids from the persistent Source Shelf; for edit_message_id, re-ask a corrected latest learner message without attachments or documents."
    ),
    annotations=_ann(open_world=True),
)
async def zivo_chat(
    text: Annotated[str, Field(description="Learner message or instruction for Zivo. May be empty only when attachments provide the material.")] = "",
    session_id: Annotated[Optional[str], Field(description="Existing Zivo chat session id to continue. Omit to start a new chat.")] = None,
    attachment_ids: Annotated[Optional[list[str]], Field(description="Attachment ids previously returned by zivo_attach_file (valid about 6 hours).")] = None,
    attachment_paths: Annotated[Optional[list[str]], Field(description="Local file paths to upload and attach inline for this turn.")] = None,
    document_ids: Annotated[Optional[list[str]], Field(description="Ids of documents already saved on the Zivo Source Shelf (from zivo_list_documents or zivo_attach_file) to attach to this turn.")] = None,
    edit_message_id: Annotated[Optional[int], Field(description="Saved user message id to correct and re-ask (latest turn only, no attachments).", strict=True)] = None,
    reasoning_effort: Annotated[Optional[str], Field(description="Optional manual reasoning depth: low, high or max. Omit (or auto) for smart Auto.")] = None,
) -> str:
    """Ask Zivo to teach, explain, quiz, draw or review material."""
    message = str(text or "").strip()
    if len(message) > 40000:
        raise ToolError("text is too long (max 40000 characters)")
    ids: list[str] = []
    if attachment_ids is not None:
        if not isinstance(attachment_ids, list):
            raise ToolError("attachment_ids must be a list of strings")
        ids.extend(str(x).strip() for x in attachment_ids if str(x).strip())
    if attachment_paths is not None and not isinstance(attachment_paths, list):
        raise ToolError("attachment_paths must be a list of local file paths")
    doc_ids: list[str] = []
    if document_ids is not None:
        if not isinstance(document_ids, list):
            raise ToolError("document_ids must be a list of strings")
        for raw_doc in document_ids:
            doc_ids.append(_document_id(raw_doc))
    has_paths = bool(attachment_paths)
    payload: dict[str, Any] = {"text": message, "speak": False}
    if session_id is not None and str(session_id).strip():
        payload["session_id"] = _session_id(session_id)
    if edit_message_id is not None:
        edit_id = _strict_int(edit_message_id, "edit_message_id", minimum=1)
        if ids or has_paths or doc_ids:
            raise ToolError("edit_message_id cannot be combined with attachments")
        if not payload.get("session_id"):
            raise ToolError("session_id is required when edit_message_id is set")
        payload["edit_message_id"] = edit_id
    if reasoning_effort is not None and str(reasoning_effort).strip().lower() not in ("", "auto"):
        effort = str(reasoning_effort).strip().lower()
        if effort not in ("low", "high", "max"):
            raise ToolError("reasoning_effort must be low, high, max or auto")
        payload["reasoning_effort"] = effort
    resolved_uploads: list[Path] = []
    if has_paths:
        # Validate every path (allowlist, regular file, size cap) before uploading any of them.
        resolved_uploads = [_resolve_upload_path(raw_path) for raw_path in attachment_paths]
    uploaded: list[dict[str, Any]] = []
    for candidate in resolved_uploads:
        try:
            _res, info = await asyncio.to_thread(_upload_candidate, candidate)
        except ZivoApiError as exc:
            raise ToolError(str(exc))
        ids.append(str(info["attachment_id"]))
        uploaded.append(info)
    if not message and not ids and not doc_ids:
        raise ToolError("text is required unless attachment_ids, attachment_paths or document_ids are provided")
    if ids:
        payload["attachments"] = ids
    if doc_ids:
        payload["document_ids"] = doc_ids
    response = await _tool_background("/api/chat/async", dict(payload, full=True), timeout=_api_timeout("chat"))
    if not isinstance(response, dict):
        raise ToolError("unexpected response from Zivo /api/chat")
    if response.get("empty"):
        return _json({"ok": True, "empty": True, "session_id": response.get("session_id", payload.get("session_id"))})
    out: dict[str, Any] = {"ok": bool(response.get("ok", True))}
    for key in ("session_id", "user_message_id", "assistant_message_id", "session_title", "reply", "quiz", "blocks",
                "sources", "review_items", "reasoning_effort", "reasoning_why", "reasoning_mode", "edited",
                "edited_message_id", "tools_used", "compactions", "dictation", "timings", "usage", "memory",
                "visual_guard", "diagram", "diagram_engine", "diagram_job", "diagram_recovery"):
        if key in response:
            out[key] = response[key]
    out["audio_returned"] = False
    if uploaded:
        out["uploaded_attachments"] = uploaded
    return _json(out)


@mcp.tool(
    name="zivo_attach_file",
    title="Upload a study file to Zivo",
    description=(
        "Upload a local file (PDF, DOCX, TXT, Markdown, CSV, TSV, JSON, HTML, or an image for OCR) to the running Zivo server and "
        "return an attachment_id, preview and (when saved to the persistent Source Shelf) a document_id plus ocr_confidence. "
        "Attachment ids live in Zivo server memory for about 6 hours; shelf document ids persist across restarts and can be passed to zivo_chat document_ids."
    ),
    annotations=_ann(open_world=False),
)
async def zivo_attach_file(
    path: Annotated[str, Field(description="Local path to the file to upload (relative paths resolve from the MCP server working directory).")],
) -> str:
    """Upload a local file and return its attachment id."""
    try:
        _result, info = await asyncio.to_thread(_upload_from_path, path)
    except ZivoApiError as exc:
        raise ToolError(str(exc))
    return _json({"ok": True, **info})


@mcp.tool(
    name="zivo_list_documents",
    title="List your Source Shelf",
    description=(
        "List documents saved on Zivo's persistent Source Shelf (filename, format, size, collection, pin state, OCR confidence and preview; no full text). "
        "Shelf documents survive server restarts and can be attached to any chat with zivo_chat document_ids."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_list_documents(
    query: Annotated[Optional[str], Field(description="Optional search text matched against filenames and extracted text.")] = None,
    collection_id: Annotated[Optional[int], Field(description="Optional collection id to filter the shelf.", strict=True)] = None,
    limit: Annotated[int, Field(description="Maximum documents to return (1-200, default 50).", strict=True)] = 50,
) -> str:
    """List Zivo Source Shelf documents."""
    lim = _strict_int(limit, "limit", minimum=1, maximum=200)
    qs = ["limit=%d" % lim]
    if query is not None and str(query).strip():
        qs.append("query=" + urllib.parse.quote(str(query).strip()[:200], safe=""))
    if collection_id is not None:
        qs.append("collection_id=%d" % _strict_int(collection_id, "collection_id", minimum=1))
    data = await _tool_api("GET", "/api/documents?" + "&".join(qs))
    return _json(data if isinstance(data, dict) else {"ok": True, "documents": []})


@mcp.tool(
    name="zivo_get_document",
    title="Read a saved Zivo document",
    description=(
        "Read one Source Shelf document by id, including its extracted text. Text returned here is capped at 40000 characters "
        "(text_truncated marks the cut); the full text stays on the computer for Zivo's own search."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_get_document(
    document_id: Annotated[str, Field(description="Source Shelf document id (from zivo_list_documents or a zivo_attach_file upload).")],
) -> str:
    """Read one saved document with its extracted text."""
    did = _document_id(document_id)
    data = await _tool_api("GET", "/api/documents/" + urllib.parse.quote(did, safe="") + "?include_text=1")
    doc = data.get("document") if isinstance(data, dict) else None
    if isinstance(doc, dict):
        doc = dict(doc)
        text = str(doc.get("text") or "")
        if len(text) > 40000:
            doc["text"] = text[:40000]
            doc["text_truncated"] = True
            doc["text_total_chars"] = len(text)
        return _json({"ok": True, "document": doc})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_delete_document",
    title="Delete a saved Zivo document",
    description="Permanently delete one document from Zivo's persistent Source Shelf. This removes the stored text and cannot be undone unless a backup exists.",
    annotations=_ann(destructive=True, idempotent=True),
)
async def zivo_delete_document(
    document_id: Annotated[str, Field(description="Source Shelf document id to delete.")],
) -> str:
    """Delete one saved document from the Source Shelf."""
    did = _document_id(document_id)
    data = await _tool_api("DELETE", "/api/documents/" + urllib.parse.quote(did, safe=""))
    return _json(data if isinstance(data, dict) else {"ok": True, "id": did, "deleted": True})


@mcp.tool(
    name="zivo_health",
    title="Check Zivo server health",
    description="Check whether the Zivo server is reachable and return its capability flags (Pi runtime, review queue, database, models).",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_health() -> str:
    """Check the Zivo server and summarize its capabilities."""
    try:
        data = await _tool_api("GET", "/api/health")
    except ToolError:
        raise
    return _json({"ok": True, "server": zivo_base_url(), "zivo": _health_summary(data if isinstance(data, dict) else {})})


# ── History and library tools ──────────────────────────────────────────────
@mcp.tool(
    name="zivo_list_sessions",
    title="List Zivo chats",
    description="List saved Zivo conversations, newest activity first. Zivo returns at most the 200 newest sessions; use limit and offset to page within that list.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_list_sessions(
    limit: Annotated[int, Field(description="Maximum sessions to return (1-200, default 20).", strict=True)] = 20,
    offset: Annotated[int, Field(description="Number of sessions to skip (default 0).", strict=True)] = 0,
) -> str:
    """List recent Zivo chat sessions."""
    lim = _strict_int(limit, "limit", minimum=1, maximum=200)
    off = _strict_int(offset, "offset", minimum=0, maximum=100000)
    data = await _tool_api("GET", "/api/sessions")
    sessions = data.get("sessions") if isinstance(data, dict) and isinstance(data.get("sessions"), list) else []
    count = len(sessions)
    page = sessions[off:off + lim]
    out: dict[str, Any] = {
        "ok": True, "total": count, "offset": off, "limit": lim,
        "server_cap": SESSIONS_SERVER_CAP, "capped": count >= SESSIONS_SERVER_CAP,
        "sessions": page,
    }
    if count >= SESSIONS_SERVER_CAP:
        out["note"] = "Zivo returned the maximum of 200 newest sessions; older sessions may exist and are not included by /api/sessions."
    return _json(out)


@mcp.tool(
    name="zivo_get_session",
    title="Read a Zivo chat",
    description=(
        "Read one saved Zivo chat: session metadata plus messages in order, including quiz data, quiz_answer, study blocks, "
        "code_reviews, sources, dictation and review_items. Use last_messages to return only the newest N messages. "
        "Stored answers are included: do not reveal them to the learner before an attempt."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_get_session(
    session_id: Annotated[str, Field(description="Zivo chat session id.")],
    last_messages: Annotated[int, Field(description="Return only the last N messages when > 0; 0 returns all messages.", strict=True)] = 0,
) -> str:
    """Read a saved Zivo chat and its messages."""
    sid = _session_id(session_id)
    tail = _strict_int(last_messages, "last_messages", minimum=0, maximum=500)
    data = await _tool_api("GET", "/api/sessions/" + urllib.parse.quote(sid, safe="") + "?redact=1")
    if not isinstance(data, dict):
        raise ToolError("unexpected response from Zivo session endpoint")
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    total = len(messages)
    truncated = False
    if tail and total > tail:
        messages = messages[-tail:]
        truncated = True
    return _json({"ok": True, "session": data.get("session"), "total_messages": total,
                  "returned_messages": len(messages), "truncated": truncated, "messages": messages})


@mcp.tool(
    name="zivo_rename_session",
    title="Rename a Zivo chat",
    description="Rename a saved Zivo conversation. The new title is manual and will not be overwritten by auto-titling.",
    annotations=_ann(),
)
async def zivo_rename_session(
    session_id: Annotated[str, Field(description="Zivo chat session id.")],
    title: Annotated[str, Field(description="New conversation title (1-120 characters).")],
) -> str:
    """Rename a Zivo chat session."""
    sid = _session_id(session_id)
    clean = _text(title, "title", max_len=120)
    data = await _tool_api("PATCH", "/api/sessions/" + urllib.parse.quote(sid, safe=""), {"title": clean})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_delete_session",
    title="Delete a Zivo chat",
    description="Permanently delete a saved Zivo conversation, its messages, review items, Pi session files and in-memory state. This cannot be undone.",
    annotations=_ann(destructive=True),
)
async def zivo_delete_session(
    session_id: Annotated[str, Field(description="Zivo chat session id to delete permanently.")],
) -> str:
    """Permanently delete a Zivo chat session."""
    sid = _session_id(session_id)
    data = await _tool_api("DELETE", "/api/sessions/" + urllib.parse.quote(sid, safe=""))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_list_library",
    title="Browse Zivo study library",
    description="Browse or filter saved study aids across all chats: flowcharts, mind maps, timelines, compare tables, key terms, steps, flashcards, code reviews, cloze, short answer, worked solutions, quizzes and diagrams. Quiz answers and practice answers/explanations are redacted from preview fields so you can ask the learner before revealing anything.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_list_library(
    type: Annotated[Optional[str], Field(description="Optional type filter: flowchart, mindmap, timeline, compare, terms, steps, flashcards, codereview, cloze, shortanswer, worked, quiz or diagram.")] = None,
    query: Annotated[Optional[str], Field(description="Optional case-insensitive text filter over title, preview, meta and session title.")] = None,
    limit: Annotated[int, Field(description="Maximum items to return (1-160, default 40).", strict=True)] = 40,
) -> str:
    """Browse, filter or search the Zivo study library."""
    lim = _strict_int(limit, "limit", minimum=1, maximum=160)
    type_filter = str(type).strip().lower() if type else ""
    if type_filter and type_filter not in LIBRARY_TYPES:
        raise ToolError("type must be one of: " + ", ".join(LIBRARY_TYPES))
    needle = str(query or "").strip().lower()
    data = await _tool_api("GET", "/api/library")
    items = data.get("items") if isinstance(data, dict) and isinstance(data.get("items"), list) else []
    filtered = []
    for raw_item in items:
        item = _redact_library_item(raw_item)
        if not isinstance(item, dict):
            continue
        if type_filter and str(item.get("type") or "").lower() != type_filter:
            continue
        if needle:
            hay = " ".join(str(item.get(k) or "") for k in ("title", "preview", "meta", "session_title", "label", "type")).lower()
            if needle not in hay:
                continue
        filtered.append(item)
    return _json({"ok": True, "total_matches": len(filtered), "returned": len(filtered[:lim]),
                  "counts": data.get("counts") if isinstance(data, dict) else {}, "items": filtered[:lim]})


@mcp.tool(
    name="zivo_get_insights",
    title="Get Zivo progress insights",
    description="Return Zivo's progress aggregates: message and study-aid totals, quiz and code-review counts, dictation stats, 7-day activity buckets and recent chats.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_get_insights() -> str:
    """Return Zivo progress/insights totals."""
    data = await _tool_api("GET", "/api/insights")
    return _json(data if isinstance(data, dict) else {"ok": True})


# ── Practice and Learning Ledger tools ─────────────────────────────────────
@mcp.tool(
    name="zivo_quiz_answer",
    title="Submit an in-chat quick-check answer",
    description=(
        "Record a learner's answer to a quick check stored in a Zivo message (0=A, 1=B, 2=C, 3=D). Returns whether it is correct, "
        "the correct answer and explanation, attempt counts, the new review schedule and updated review_summary. "
        "Call only after the learner has chosen; never submit an answer on their behalf without asking."
    ),
    annotations=_ann(open_world=False),
)
async def zivo_quiz_answer(
    session_id: Annotated[str, Field(description="Chat session containing the quick check.")],
    message_id: Annotated[int, Field(description="Assistant message id containing the quiz.", strict=True)],
    answer: Annotated[int, Field(description="Chosen option index: 0=A, 1=B, 2=C, 3=D.", strict=True)],
    elapsed_ms: Annotated[int, Field(description="Optional elapsed time in milliseconds before answering.", strict=True)] = 0,
) -> str:
    """Submit a learner's quick-check answer and record the attempt."""
    sid = _session_id(session_id)
    mid = _strict_int(message_id, "message_id", minimum=1)
    choice = _strict_int(answer, "answer", minimum=0, maximum=3)
    ms = _strict_int(elapsed_ms, "elapsed_ms", minimum=0, maximum=600000)
    payload = {"session_id": sid, "message_id": mid, "answer": choice, "elapsed_ms": ms}
    data = await _tool_api("POST", "/api/quiz_answer", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_code_review",
    title="Check or reveal a Spot-the-bug code review",
    description=(
        "Evaluate a learner's attempt on a Zivo code-review block: for code-review cards they choose Looks right or Has a bug, mark root-cause lines when buggy, explain why, and can complete a repair task. "
        "action='check' grades the attempt (solved/wrong with hint and attempts); action='reveal' shows the reference answer and locks it. "
        "Use check for learner attempts; only use reveal when the learner asks to see the answer."
    ),
    annotations=_ann(open_world=False),
)
async def zivo_code_review(
    session_id: Annotated[str, Field(description="Chat session containing the code review block.")],
    message_id: Annotated[int, Field(description="Assistant message id containing the code review block.", strict=True)],
    block_index: Annotated[int, Field(description="Zero-based study block index in that message.", strict=True)] = 0,
    marked: Annotated[Optional[list[int]], Field(description="Buggy line numbers marked by the learner (1-based).")] = None,
    explanation: Annotated[str, Field(description="Learner's explanation of what goes wrong or why the code is sound.")] = "",
    action: Annotated[str, Field(description="'check' to grade the verdict, 'fix' to grade a repair, 'reveal' to show and lock the answer, or 'report' to flag a wrong snippet.")] = "check",
    verdict_choice: Annotated[Optional[str], Field(description="For code-review checks: 'sound' (Looks right) or 'buggy' (Has a bug).")] = None,
    confidence: Annotated[str, Field(description="Optional confidence: sure, mostly or guess.")] = "",
    fix_mode: Annotated[str, Field(description="For fix tasks: 'choice', 'edit' or 'say'.")] = "",
    fix_choice: Annotated[Optional[str], Field(description="For fix choice mode: option id A-D.")] = None,
    fix_input: Annotated[str, Field(description="For fix edit or say mode: the corrected line or spoken reason.")] = "",
    fix_explanation: Annotated[str, Field(description="Optional one-line why the fix works.")] = "",
    report_kind: Annotated[str, Field(description="For report action: wrong_snippet, fix_dispute or other.")] = "wrong_snippet",
) -> str:
    """Grade, fix, reveal or report a code-review study block."""
    sid = _session_id(session_id)
    mid = _strict_int(message_id, "message_id", minimum=1)
    bidx = _strict_int(block_index, "block_index", minimum=0, maximum=100)
    act = str(action or "check").strip().lower()
    if act not in ("check", "fix", "reveal", "report"):
        raise ToolError("action must be check, fix, reveal or report")
    lines = []
    if marked is not None:
        if not isinstance(marked, list):
            raise ToolError("marked must be a list of line numbers")
        for value in marked:
            lines.append(_strict_int(value, "marked line", minimum=1, maximum=500))
    expl = str(explanation or "")
    if len(expl) > 4000:
        raise ToolError("explanation is too long (max 4000 characters)")
    payload = {"session_id": sid, "message_id": mid, "block_index": bidx, "marked": lines,
               "explanation": expl, "action": act}
    if verdict_choice is not None:
        payload["verdict_choice"] = str(verdict_choice)
    if confidence:
        payload["confidence"] = str(confidence)
    if fix_mode:
        payload["fix_mode"] = str(fix_mode)
    if fix_choice is not None:
        payload["fix_choice"] = str(fix_choice)
    if fix_input:
        if len(str(fix_input)) > 4000:
            raise ToolError("fix_input is too long")
        payload["fix_input"] = str(fix_input)
    if fix_explanation:
        payload["fix_explanation"] = str(fix_explanation)[:2000]
    if act == "report":
        payload["report_kind"] = str(report_kind or "wrong_snippet")[:24]
    data = await _tool_background("/api/code_review/async", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})

@mcp.tool(
    name="zivo_review_queue",
    title="Get the Zivo review queue",
    description=(
        "Return the mixed review queue for the Learning Ledger. mode='due' (default) returns due items interleaved by topic; "
        "mode='all' includes scheduled items too. Quick-check items include prompt and options but omit answer/explanation so you "
        "can ask the learner first; flashcard items include prompt and answer_text. Use zivo_review_answer / zivo_review_grade to record attempts."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_review_queue(
    mode: Annotated[str, Field(description="'due' for items due now, or 'all' for every saved review item.")] = "due",
    kind: Annotated[Optional[str], Field(description="Optional filter: 'quiz' or 'flashcard'.")] = None,
    limit: Annotated[int, Field(description="Maximum items (1-100, default 30).", strict=True)] = 30,
) -> str:
    """Return due or all review items without quiz answer spoilers."""
    m = str(mode or "due").strip().lower()
    if m not in ("due", "all"):
        raise ToolError("mode must be due or all")
    k = str(kind or "").strip().lower() or None
    if k is not None and k not in ("quiz", "flashcard"):
        raise ToolError("kind must be quiz or flashcard")
    lim = _strict_int(limit, "limit", minimum=1, maximum=100)
    query = {"mode": m, "limit": str(lim)}
    if k:
        query["kind"] = k
    data = await _tool_api("GET", "/api/review?" + urllib.parse.urlencode(query))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_review_summary",
    title="Get review counts and due totals",
    description="Return Learning Ledger summary counts: due now, new/learning/familiar/mastered, quiz and flashcard totals, attempts today, 7-day accuracy, next due time.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_review_summary() -> str:
    """Return the review queue summary."""
    data = await _tool_api("GET", "/api/review/summary")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_review_answer",
    title="Answer a review-room quick check",
    description=(
        "Submit a learner's selected option (0=A..3=D) for a quiz review item from zivo_review_queue. The server grades it, logs an attempt, "
        "reschedules the item and returns correctness, the correct answer, explanation and updated summary. Ask the learner before submitting."
    ),
    annotations=_ann(open_world=False),
)
async def zivo_review_answer(
    item_id: Annotated[int, Field(description="Review item id from zivo_review_queue.", strict=True)],
    selected: Annotated[int, Field(description="Chosen option index: 0=A, 1=B, 2=C, 3=D.", strict=True)],
    elapsed_ms: Annotated[int, Field(description="Optional elapsed time in milliseconds.", strict=True)] = 0,
) -> str:
    """Grade a quiz review item and record the attempt."""
    iid = _strict_int(item_id, "item_id", minimum=1)
    choice = _strict_int(selected, "selected", minimum=0, maximum=3)
    ms = _strict_int(elapsed_ms, "elapsed_ms", minimum=0, maximum=600000)
    data = await _tool_api("POST", "/api/review/answer", {"item_id": iid, "selected": choice, "elapsed_ms": ms})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_review_grade",
    title="Rate a flashcard review item",
    description=(
        "Record a flashcard self-rating in the Learning Ledger: again (10 minutes), hard (1 day or x1.2), good (1 -> 3 days -> x ease) or easy. "
        "Pass item_id from zivo_review_queue (or message_id, block_index, card_index for a stored chat block). Returns the updated item and summary."
    ),
    annotations=_ann(open_world=False),
)
async def zivo_review_grade(
    grade: Annotated[str, Field(description="Self-rating: again, hard, good or easy.")],
    item_id: Annotated[Optional[int], Field(description="Review item id from zivo_review_queue; preferred.", strict=True)] = None,
    message_id: Annotated[Optional[int], Field(description="Assistant message id if locating a flashcard by block instead of item_id.", strict=True)] = None,
    block_index: Annotated[Optional[int], Field(description="Zero-based flashcard block index when using message_id.", strict=True)] = None,
    card_index: Annotated[Optional[int], Field(description="Zero-based card index within the flashcard block.", strict=True)] = None,
    elapsed_ms: Annotated[int, Field(description="Optional elapsed time in milliseconds.", strict=True)] = 0,
) -> str:
    """Record an Again/Hard/Good/Easy flashcard rating."""
    g = str(grade or "").strip().lower()
    if g not in ("again", "hard", "good", "easy"):
        raise ToolError("grade must be one of again, hard, good, easy")
    ms = _strict_int(elapsed_ms, "elapsed_ms", minimum=0, maximum=600000)
    payload: dict[str, Any] = {"grade": g, "elapsed_ms": ms}
    if item_id is not None:
        payload["item_id"] = _strict_int(item_id, "item_id", minimum=1)
    else:
        if message_id is None or block_index is None or card_index is None:
            raise ToolError("item_id is required, or provide message_id, block_index and card_index")
        payload["message_id"] = _strict_int(message_id, "message_id", minimum=1)
        payload["block_index"] = _strict_int(block_index, "block_index", minimum=0, maximum=1000)
        payload["card_index"] = _strict_int(card_index, "card_index", minimum=0, maximum=1000)
    data = await _tool_api("POST", "/api/review/grade", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_mastery",
    title="Get the Learning Map / mastery ledger",
    description="Return mastery grouped by topic: total items, quiz/flashcard counts, due counts, new/learning/familiar/mastered buckets, quiz accuracy, recent attempts with selected/correct text, and summary.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_mastery() -> str:
    """Return the mastery ledger and recent review attempts."""
    data = await _tool_api("GET", "/api/mastery")
    return _json(data if isinstance(data, dict) else {"ok": True})


# ── Learner profile, memory and writing tools ──────────────────────────────
@mcp.tool(
    name="zivo_get_profile",
    title="Read learner profile and saved memories",
    description="Return the learner's profile fields (name, location, profession, about) and saved durable memories.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_get_profile() -> str:
    """Return the learner profile and saved memories."""
    data = await _tool_api("GET", "/api/profile")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_update_profile",
    title="Update the learner profile",
    description="Update learner profile fields (name, location, profession, about). Only provided non-empty fields are sent. Use when the learner asks Zivo to remember profile details.",
    annotations=_ann(),
)
async def zivo_update_profile(
    name: Annotated[Optional[str], Field(description="Learner's name or nickname.")] = None,
    location: Annotated[Optional[str], Field(description="Learner's city/region.")] = None,
    profession: Annotated[Optional[str], Field(description="What the learner does.")] = None,
    about: Annotated[Optional[str], Field(description="Short additional context about the learner.")] = None,
) -> str:
    """Update the learner's profile."""
    fields: dict[str, str] = {}
    for key, value in (("name", name), ("location", location), ("profession", profession), ("about", about)):
        if value is not None:
            text = _text(value, key, required=False, max_len=PROFILE_LIMITS[key])
            if text:
                fields[key] = text
    if not fields:
        raise ToolError("provide at least one non-empty field: name, location, profession or about")
    data = await _tool_api("POST", "/api/profile", fields)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_remember",
    title="Save a durable learner memory",
    description="Save a durable fact, preference, goal or identity detail about the learner in Zivo's local memory (max 240 characters). Duplicate text is deduplicated by the server. Do not save passwords or sensitive secrets.",
    annotations=_ann(),
)
async def zivo_remember(
    text: Annotated[str, Field(description="Short durable detail, e.g. 'Prefers short answers with one example'.")],
    kind: Annotated[str, Field(description="Memory kind: fact, preference, goal or identity.")] = "fact",
) -> str:
    """Save a durable learner memory."""
    clean = _text(text, "text", max_len=MEMORY_TEXT_LIMIT)
    k = str(kind or "fact").strip().lower()
    if k not in MEMORY_KINDS:
        raise ToolError("kind must be one of fact, preference, goal, identity")
    data = await _tool_api("POST", "/api/memories", {"text": clean, "kind": k})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_forget_memory",
    title="Delete a saved learner memory",
    description="Permanently delete one saved learner memory by id (get ids from zivo_get_profile).",
    annotations=_ann(destructive=True),
)
async def zivo_forget_memory(
    memory_id: Annotated[int, Field(description="Memory id from zivo_get_profile.", strict=True)],
) -> str:
    """Delete one saved memory."""
    mid = _strict_int(memory_id, "memory_id", minimum=1)
    data = await _tool_api("DELETE", "/api/memories/%d" % mid)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_writing_coach",
    title="Get or run the Zivo writing coach",
    description=(
        "Read the Writing coach panel for the learner's recent messages, or run a new analysis through Pi. Set analyze=true to call Pi "
        "(can take ~20-30s); set force=true to ignore the cached review and re-analyze. Returns originals, overall feedback and per-message corrections."
    ),
    annotations=_ann(read_only=False, open_world=True),
)
async def zivo_writing_coach(
    analyze: Annotated[bool, Field(description="True to run a Pi writing review; false to read the cached/current panel.")] = False,
    force: Annotated[bool, Field(description="True to refresh the review even if the message fingerprint matches the cached review.")] = False,
) -> str:
    """Read or refresh the Zivo writing coach review."""
    if analyze or force:
        data = await _tool_background("/api/writing/analyze/async", {"force": bool(force)}, timeout=_api_timeout("chat"))
    else:
        data = await _tool_api("GET", "/api/writing")
    return _json(data if isinstance(data, dict) else {"ok": True})


# ── Authoring, planning, automation, events and SQL playground tools ───────
def _resolve_export_path(path: Any) -> Path:
    raw = str(path or "").strip()
    if not raw:
        raise ToolError("save_to is required")
    candidate = Path(os.path.expanduser(raw)).resolve()
    allowed = (os.environ.get("ZIVO_MCP_ALLOWED_ROOTS") or "").strip()
    if allowed:
        roots = []
        for part in allowed.split(os.pathsep):
            part = part.strip()
            if part:
                try:
                    roots.append(Path(os.path.expanduser(part)).resolve())
                except OSError:
                    continue
        if not roots or not any(candidate == root or root in candidate.parents for root in roots):
            raise ToolError("save_to is outside ZIVO_MCP_ALLOWED_ROOTS")
    if not candidate.parent.exists():
        raise ToolError("save_to parent directory does not exist: %s" % candidate.parent)
    if candidate.exists() and candidate.is_dir():
        raise ToolError("save_to must be a file path, not a directory")
    return candidate


@mcp.tool(
    name="zivo_make_quiz_pack",
    title="Author a quiz pack with Zivo",
    description=(
        "Generate a grounded multiple-choice quiz pack with Zivo (Pi runs one isolated quiz-pack turn) from shelf document ids "
        "and/or pasted study text. Returns the saved pack, dropped count and validation errors. Questions are grounded in the supplied material; "
        "they are saved to Zivo's question bank and Practice hub."
    ),
    annotations=_ann(open_world=True),
)
async def zivo_make_quiz_pack(
    topic: Annotated[str, Field(description="Topic label for the pack (max 100 characters).")] = "",
    document_ids: Annotated[Optional[list[str]], Field(description="Source Shelf document ids to ground the pack in.")] = None,
    text: Annotated[str, Field(description="Optional pasted study text (max 20000 characters) when no document is attached.")] = "",
    count: Annotated[int, Field(description="Number of questions, 1-12 (default 5).", strict=True)] = 5,
    title: Annotated[str, Field(description="Optional pack title (max 120 characters).")] = "",
    difficulty: Annotated[str, Field(description="Difficulty hint: easy, standard or hard.")] = "standard",
) -> str:
    """Generate and save a quiz pack from shelf documents or study text."""
    n = _strict_int(count, "count", minimum=1, maximum=12)
    diff = str(difficulty or "standard").strip().lower()
    if diff not in ("easy", "standard", "hard"):
        raise ToolError("difficulty must be easy, standard or hard")
    ids: list[str] = []
    if document_ids is not None:
        if not isinstance(document_ids, list):
            raise ToolError("document_ids must be a list of document ids")
        for raw_id in document_ids:
            doc_id = _document_id(raw_id)
            if doc_id not in ids:
                ids.append(doc_id)
    clean_text = _text(text, "text", required=False, max_len=20000) or ""
    topic_s = _text(topic, "topic", required=False, max_len=100) or ""
    title_s = _text(title, "title", required=False, max_len=120) or ""
    if not ids and not clean_text:
        raise ToolError("provide at least one of document_ids or text")
    payload: dict[str, Any] = {"count": n, "difficulty": diff}
    if ids:
        payload["document_ids"] = ids
    if clean_text:
        payload["text"] = clean_text
    if topic_s:
        payload["topic"] = topic_s
    if title_s:
        payload["title"] = title_s
    data = await _tool_background("/api/quiz_packs", payload, timeout=_api_timeout("chat"), kind="jobs")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_make_diagram",
    title="Create a refined diagram job",
    description=(
        "Run Zivo's Pi diagram illustrator as an asynchronous job from a question, explanation and optional rough SVG/reply. "
        "Returns a job_id immediately; poll it with zivo_job_status to get the validated SVG, engine, error and timing/usage."
    ),
    annotations=_ann(open_world=True),
)
async def zivo_make_diagram(
    question: Annotated[str, Field(description="Learner question the diagram should answer.")],
    explanation: Annotated[str, Field(description="Zivo's explanation the diagram must support.")],
    rough_svg: Annotated[str, Field(description="Optional rough SVG draft used as a content guide.")] = "",
    raw_reply: Annotated[str, Field(description="Optional raw tutor reply when no rough_svg is available.")] = "",
) -> str:
    """Start an asynchronous refined-diagram job."""
    q = _text(question, "question", max_len=4000)
    exp = _text(explanation, "explanation", max_len=12000)
    rough = str(rough_svg or "")
    raw = str(raw_reply or "")
    if len(rough) > 30000:
        raise ToolError("rough_svg is too long (max 30000 characters)")
    if len(raw) > 20000:
        raise ToolError("raw_reply is too long (max 20000 characters)")
    payload = {"question": q, "explanation": exp, "rough_svg": rough, "raw_reply": raw}
    data = await _tool_api("POST", "/api/diagram_job", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_list_plan",
    title="List the Zivo study plan",
    description="List saved study plan items (generated and manual), LMS feeds/events and the private calendar feed link.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_list_plan(
    include_done: Annotated[bool, Field(description="Include completed items when true.")] = True,
    limit: Annotated[int, Field(description="Maximum items to return (1-500).", strict=True)] = 500,
) -> str:
    """List study plan items."""
    lim = _strict_int(limit, "limit", minimum=1, maximum=500)
    data = await _tool_api("GET", "/api/plan")
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        items = data["items"]
        if not include_done:
            items = [it for it in items if isinstance(it, dict) and not it.get("done")]
        out = dict(data)
        out["items_total"] = len(data["items"])
        out["items"] = items[:lim]
        out["returned"] = len(out["items"])
        return _json(out)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_generate_plan",
    title="Generate a study plan",
    description="Deterministically build and save a study plan from due reviews, mastery gaps and loose ends for the given days/minutes. Replaces earlier generated items while keeping manual items.",
    annotations=_ann(open_world=False),
)
async def zivo_generate_plan(
    minutes_per_day: Annotated[int, Field(description="Minutes per day, 5-600 (default 30).", strict=True)] = 30,
    days: Annotated[int, Field(description="Number of days, 1-60 (default 7).", strict=True)] = 7,
    start_date: Annotated[Optional[str], Field(description="Optional start date YYYY-MM-DD.")] = None,
) -> str:
    """Generate and persist a study plan."""
    minutes = _strict_int(minutes_per_day, "minutes_per_day", minimum=5, maximum=600)
    n_days = _strict_int(days, "days", minimum=1, maximum=60)
    payload: dict[str, Any] = {"minutes_per_day": minutes, "days": n_days}
    if start_date:
        sd = str(start_date).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", sd):
            raise ToolError("start_date must be YYYY-MM-DD")
        payload["start_date"] = sd
    data = await _tool_background("/api/plan/generate/async", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_add_plan_item",
    title="Add a manual plan item",
    description="Add one manual study plan item (title, optional due_date or starts_at, duration_min, topic, notes). Either due_date or starts_at is required.",
    annotations=_ann(),
)
async def zivo_add_plan_item(
    title: Annotated[str, Field(description="Plan item title (max 120 characters).")],
    due_date: Annotated[Optional[str], Field(description="Optional due date YYYY-MM-DD.")] = None,
    starts_at: Annotated[Optional[str], Field(description="Optional start time (ISO-like YYYY-MM-DD HH:MM or ISO 8601).")] = None,
    duration_min: Annotated[int, Field(description="Minutes, 5-600 (default 30).", strict=True)] = 30,
    topic: Annotated[str, Field(description="Optional topic label (max 80 characters).")] = "",
    notes: Annotated[str, Field(description="Optional notes (max 600 characters).")] = "",
) -> str:
    """Add a manual study plan item."""
    t = _text(title, "title", max_len=120)
    dur = _strict_int(duration_min, "duration_min", minimum=5, maximum=600)
    due = (str(due_date).strip() if due_date is not None else "") or None
    starts = (str(starts_at).strip() if starts_at is not None else "") or None
    if not due and not starts:
        raise ToolError("due_date or starts_at is required")
    if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        raise ToolError("due_date must be YYYY-MM-DD")
    payload: dict[str, Any] = {"title": t, "duration_min": dur, "kind": "session", "source": "manual"}
    if due:
        payload["due_date"] = due
    if starts:
        if len(starts) > 40:
            raise ToolError("starts_at is too long")
        payload["starts_at"] = starts
    top = _text(topic, "topic", required=False, max_len=80) or ""
    note = _text(notes, "notes", required=False, max_len=600) or ""
    if top:
        payload["topic"] = top
    if note:
        payload["notes"] = note
    data = await _tool_api("POST", "/api/plan", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_update_plan_item",
    title="Update a plan item",
    description="Update a study plan item by id (title, topic, starts_at, due_date, duration_min, notes or done). Only provided fields change.",
    annotations=_ann(),
)
async def zivo_update_plan_item(
    item_id: Annotated[int, Field(description="Plan item id from zivo_list_plan.", strict=True)],
    done: Annotated[Optional[bool], Field(description="Mark the item done or not done.")] = None,
    title: Annotated[Optional[str], Field(description="New title (max 120 characters).")] = None,
    topic: Annotated[Optional[str], Field(description="New topic (max 80 characters).")] = None,
    starts_at: Annotated[Optional[str], Field(description="New ISO datetime for the calendar block.")] = None,
    due_date: Annotated[Optional[str], Field(description="New due date YYYY-MM-DD.")] = None,
    notes: Annotated[Optional[str], Field(description="New notes (max 600 characters).")] = None,
    duration_min: Annotated[Optional[int], Field(description="New duration in minutes, 5-600.", strict=True)] = None,
) -> str:
    """Update a plan item (title, topic, starts_at, due_date, notes, duration_min or done)."""
    pid = _strict_int(item_id, "item_id", minimum=1)
    payload: dict[str, Any] = {}
    if done is not None:
        if not isinstance(done, bool):
            raise ToolError("done must be a boolean")
        payload["done"] = done
    if title is not None:
        payload["title"] = _text(title, "title", max_len=120)
    if topic is not None:
        payload["topic"] = _text(topic, "topic", max_len=80)
    if starts_at is not None and str(starts_at).strip():
        from datetime import datetime as _dt
        raw_t = str(starts_at).strip().replace("Z", "+00:00")
        try:
            _dt.fromisoformat(raw_t)
        except ValueError:
            raise ToolError("starts_at must be an ISO date-time")
        payload["starts_at"] = raw_t
    if due_date is not None and str(due_date).strip():
        from datetime import date as _date
        try:
            _date.fromisoformat(str(due_date).strip()[:10])
        except ValueError:
            raise ToolError("due_date must be YYYY-MM-DD")
        payload["due_date"] = str(due_date).strip()[:10]
    if notes is not None:
        payload["notes"] = _text(notes, "notes", max_len=600)
    if duration_min is not None:
        payload["duration_min"] = _strict_int(duration_min, "duration_min", minimum=5, maximum=600)
    if not payload:
        raise ToolError("provide at least one field to update")
    data = await _tool_api("PATCH", "/api/plan/%d" % pid, payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_delete_plan_item",
    title="Delete a plan item",
    description="Permanently delete one study plan item by id.",
    annotations=_ann(destructive=True),
)
async def zivo_delete_plan_item(
    item_id: Annotated[int, Field(description="Plan item id from zivo_list_plan.", strict=True)],
) -> str:
    """Delete a study plan item."""
    pid = _strict_int(item_id, "item_id", minimum=1)
    data = await _tool_api("DELETE", "/api/plan/%d" % pid)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_backup_create",
    title="Create a verified Zivo backup",
    description="Create a verified gzip tar backup of Zivo's database, profile, documents, review ledger and Pi session files, saved in Zivo's local backup folder.",
    annotations=_ann(),
)
async def zivo_backup_create() -> str:
    """Create a local verified backup via the scoped automation endpoint."""
    data = await _tool_background("/api/ops/backup", {}, timeout=_api_timeout("chat"))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_export_anki",
    title="Export Anki cards from Zivo",
    description=(
        "Export review items as real Anki .apkg (default) or TSV. Optionally write the file to save_to (within ZIVO_MCP_ALLOWED_ROOTS when set) "
        "and get saved_to metadata; otherwise returns base64 content plus filename and byte count."
    ),
    annotations=_ann(read_only=True),
)
async def zivo_export_anki(
    format: Annotated[str, Field(description="Export format: apkg or tsv.")] = "apkg",
    scope: Annotated[str, Field(description="Export scope: all, reviews or bank; topic/session are accepted as aliases for all when the matching filter is provided.")] = "all",
    topic: Annotated[Optional[str], Field(description="Optional topic filter.")] = None,
    session_id: Annotated[Optional[str], Field(description="Optional chat session id filter (reviews scope).")] = None,
    save_to: Annotated[Optional[str], Field(description="Optional local file path to write the exported bytes to.")] = None,
) -> str:
    """Export an Anki deck as apkg or TSV."""
    fmt = str(format or "apkg").strip().lower()
    if fmt not in ("apkg", "tsv"):
        raise ToolError("format must be apkg or tsv")
    sc = str(scope or "all").strip().lower()[:24] or "all"
    if sc in ("topic", "session"):
        if sc == "topic" and not topic:
            raise ToolError("topic scope requires a topic filter")
        if sc == "session" and not session_id:
            raise ToolError("session scope requires a session_id filter")
        sc = "all"
    elif sc not in ("all", "reviews", "review", "bank", "question_bank"):
        raise ToolError("scope must be all, reviews or bank (or topic/session with a filter)")
    q: dict[str, str] = {"format": fmt, "scope": sc, "json": "1"}
    if topic:
        t = _text(topic, "topic", max_len=100)
        q["topic"] = t or ""
    if session_id is not None and str(session_id).strip():
        q["session_id"] = _session_id(session_id)
    dest = _resolve_export_path(save_to) if save_to else None
    data = await _tool_api("GET", "/api/export/anki?" + urllib.parse.urlencode(q))
    if not isinstance(data, dict) or not data.get("ok"):
        raise ToolError(str((data or {}).get("error") if isinstance(data, dict) else "Anki export failed"))
    b64 = data.get("content_b64")
    if not isinstance(b64, str):
        raise ToolError("Zivo export endpoint returned no content")
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        raise ToolError("Zivo export returned invalid base64 content")
    result: dict[str, Any] = {"ok": True, "format": data.get("format") or fmt, "filename": data.get("filename") or ("zivo-anki.%s" % fmt),
                              "bytes": len(raw), "scope": sc}
    if dest is not None:
        try:
            dest.write_bytes(raw)
        except OSError as exc:
            raise ToolError("could not write export to %s: %s" % (dest, exc))
        result["saved_to"] = str(dest)
    else:
        result["content_base64"] = b64
    return _json(result)


@mcp.tool(
    name="zivo_batch_quiz_packs",
    title="Batch quiz packs across shelf documents",
    description=(
        "Create one quiz pack per Source Shelf document (up to max_docs, default 5) in a single call. Omit document_ids to use the newest shelf documents. "
        "Runs each document sequentially through Pi and returns per-document success, pack ids and errors."
    ),
    annotations=_ann(open_world=True),
)
async def zivo_batch_quiz_packs(
    document_ids: Annotated[Optional[list[str]], Field(description="Shelf document ids to batch; omit to use the newest shelf documents.")] = None,
    count_per_doc: Annotated[int, Field(description="Questions per document, 1-12.", strict=True)] = 5,
    max_docs: Annotated[int, Field(description="Maximum documents to process, 1-10.", strict=True)] = 5,
    difficulty: Annotated[str, Field(description="Difficulty hint: easy, standard or hard.")] = "standard",
    topic: Annotated[str, Field(description="Optional shared topic label.")] = "",
) -> str:
    """Generate one quiz pack for each selected shelf document."""
    n = _strict_int(count_per_doc, "count_per_doc", minimum=1, maximum=12)
    max_d = _strict_int(max_docs, "max_docs", minimum=1, maximum=10)
    diff = str(difficulty or "standard").strip().lower()
    if diff not in ("easy", "standard", "hard"):
        raise ToolError("difficulty must be easy, standard or hard")
    top = _text(topic, "topic", required=False, max_len=100) or ""
    ids: list[str] = []
    if document_ids is not None:
        if not isinstance(document_ids, list):
            raise ToolError("document_ids must be a list of document ids")
        for raw_id in document_ids:
            did = _document_id(raw_id)
            if did not in ids:
                ids.append(did)
            if len(ids) > max_d:
                raise ToolError("document_ids has more entries than max_docs (%d)" % max_d)
    if not ids:
        shelf = await _tool_api("GET", "/api/documents?limit=%d" % max_d)
        docs = shelf.get("documents") if isinstance(shelf, dict) and isinstance(shelf.get("documents"), list) else []
        for d in docs[:max_d]:
            if isinstance(d, dict) and d.get("id"):
                ids.append(str(d["id"]))
    if not ids:
        raise ToolError("no Source Shelf documents found to batch")
    results: list[dict[str, Any]] = []
    completed = 0
    for did in ids:
        payload: dict[str, Any] = {"document_ids": [did], "count": n, "difficulty": diff}
        if top:
            payload["topic"] = top
        try:
            res = await _tool_background("/api/quiz_packs", payload, timeout=_api_timeout("chat"), kind="jobs")
            entry: dict[str, Any] = {"document_id": did, "ok": bool(res.get("ok", True)) if isinstance(res, dict) else False}
            if isinstance(res, dict) and entry["ok"]:
                completed += 1
                pack = res.get("pack") if isinstance(res.get("pack"), dict) else {}
                for key in ("id", "pack_id", "title", "topic", "item_count", "dropped", "errors", "items"):
                    if key in res and key not in ("items",):
                        entry[key] = res[key]
                for key in ("id", "title", "topic", "item_count"):
                    if key in pack and key not in entry:
                        entry[("pack_id" if key == "id" else key)] = pack[key]
                if "item_count" not in entry:
                    entry["item_count"] = len(pack.get("items") or res.get("items") or []) if isinstance(res.get("items"), list) or pack.get("items") else None
            else:
                entry["error"] = str((res or {}).get("error") if isinstance(res, dict) else "quiz pack failed")[:240]
            results.append(entry)
        except ToolError as exc:
            results.append({"document_id": did, "ok": False, "error": str(exc)[:240]})
    return _json({"ok": completed > 0, "requested": len(ids), "completed": completed, "failed": len(ids) - completed,
                  "results": results})


@mcp.tool(
    name="zivo_events_since",
    title="Poll Zivo local events",
    description=(
        "Poll the local event stream for new events since an event id (turn_finished, review_due, backup_done, diagram_finished). "
        "Use the returned next_since/cursor on the next call. Never contains full chat transcripts."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_events_since(
    since_id: Annotated[int, Field(description="Last seen event id; 0 to fetch from the start of the buffer.", strict=True)] = 0,
    name: Annotated[Optional[str], Field(description="Optional event name filter, e.g. review_due.")] = None,
    limit: Annotated[int, Field(description="Maximum events to return (1-100).", strict=True)] = 50,
) -> str:
    """Return new Zivo events since a cursor."""
    since = _strict_int(since_id, "since_id", minimum=0)
    lim = _strict_int(limit, "limit", minimum=1, maximum=100)
    q: dict[str, str] = {"since": str(since), "limit": str(lim)}
    if name:
        nm = _text(name, "name", max_len=40)
        if not re.fullmatch(r"[a-zA-Z0-9_*, -]+", nm or ""):
            raise ToolError("name must be an event name")
        q["name"] = nm or ""
    data = await _tool_api("GET", "/api/events?" + urllib.parse.urlencode(q))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_job_status",
    title="Poll a diagram job",
    description="Read the status and result of an asynchronous Zivo diagram job created by zivo_make_diagram (status pending/ready/failed/cancelled, validated SVG, engine, error, elapsed, usage, cache).",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_job_status(
    job_id: Annotated[str, Field(description="Diagram job id returned by zivo_make_diagram.")],
) -> str:
    """Return the status of one diagram job."""
    jid = str(job_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", jid):
        raise ToolError("job_id must be 4-64 letters, digits, underscores or hyphens")
    data = await _tool_api("GET", "/api/diagram_job?" + urllib.parse.urlencode({"id": jid}))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_list_sql_datasets",
    title="List SQL Playground datasets",
    description="List bundled read-only SQLite practice datasets, tables and row counts for the local SQL Playground.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_list_sql_datasets() -> str:
    """List SQL Playground datasets."""
    data = await _tool_api("GET", "/api/sql/datasets")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_sql_query",
    title="Run a read-only SQL Playground query",
    description="Run one read-only SELECT query against a bundled SQLite dataset (school, shop or library) on the Zivo server. Returns columns, rows (bounded), row_count and truncated flag.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_sql_query(
    dataset: Annotated[str, Field(description="Dataset name from zivo_list_sql_datasets (default school).")] = "school",
    sql: Annotated[str, Field(description="One read-only SELECT query (max 4000 characters).")] = "",
    max_rows: Annotated[int, Field(description="Maximum rows to return (1-500, default 50).", strict=True)] = 50,
) -> str:
    """Execute a read-only SQL Playground query."""
    ds = str(dataset or "school").strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{2,24}", ds):
        raise ToolError("dataset must be a short dataset name")
    query = _text(sql, "sql", max_len=4000)
    lim = _strict_int(max_rows, "max_rows", minimum=1, maximum=500)
    data = await _tool_api("POST", "/api/sql/run", {"dataset": ds, "sql": query, "max_rows": lim})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_learning_lesson",
    title="Get a Lesson Contract plan for any question",
    description=(
        "Run the Tutor Protocol: turn any learner question or topic into a structured learning-only lesson plan "
        "(objective, teaching steps, check, teach-back prompt and hint ladder) instead of a raw answer. "
        "Use this when another app or agent wants Zivo's pedagogy for a question."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_learning_lesson(
    question: Annotated[str, Field(description="The learner question or topic (max 2000 characters).")] = "",
    mode: Annotated[str, Field(description="Lesson mode: lesson, explain, coach, quiz, socratic, feynman or exam.")] = "lesson",
    topic: Annotated[str, Field(description="Optional short topic label.")] = "",
) -> str:
    """Return a structured Lesson Contract plan for a question."""
    q = _text(question, "question", max_len=2000)
    m = str(mode or "lesson").strip().lower()
    if m not in ("lesson", "explain", "coach", "quiz", "socratic", "feynman", "exam"):
        raise ToolError("mode must be lesson, explain, coach, quiz, socratic, feynman or exam")
    payload = {"question": q, "mode": m, "topic": str(topic or "").strip()[:80]}
    data = await _tool_api("POST", "/api/learning/lesson", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


_CORE_LEARNING_ACTIONS = (
    "teachback", "viva_start", "viva_answer", "hint_next", "cloze_check",
    "pretest_guess", "microscope_answer", "recall_answer", "lost_triage",
)


@mcp.tool(
    name="zivo_learning_state",
    title="Read learning state for a session",
    description="Return the learner's current Lesson Contract state (mode, hints, recall, teachbacks, active viva) for one session.",
    annotations=_ann(read_only=True),
)
async def zivo_learning_state(
    session_id: Annotated[str, Field(description="Session id from zivo_list_sessions.")] = "",
) -> str:
    sid = _valid_session_id(session_id)
    data = await _tool_api("GET", "/api/learning/state?session_id=" + urllib.parse.quote(sid, safe=""))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_knowledge_spine",
    title="Read the Knowledge Spine and misconception graph",
    description="Return the learner's Knowledge Spine graph (mastery nodes, shaky areas, proofs, and recurring misconceptions).",
    annotations=_ann(read_only=True),
)
async def zivo_knowledge_spine(
    session_id: Annotated[str, Field(description="Session id from zivo_list_sessions.")] = "",
) -> str:
    sid = _valid_session_id(session_id)
    data = await _tool_api("GET", "/api/learning/spine?session_id=" + urllib.parse.quote(sid, safe=""))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_calibration_insights",
    title="Read calibration metrics, leeches, and 14-day forecast",
    description=(
        "Return metacognitive calibration (Sure/Unsure/Guess accuracy, sure_but_wrong_count, Brier score, ECE, "
        "excluding synthetic 'mark known' skips), leech counts, kind counts, and 14-day due forecast."
    ),
    annotations=_ann(read_only=True),
)
async def zivo_calibration_insights() -> str:
    data = await _tool_api("GET", "/api/review/insights")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_proofs_passport",
    title="List signed understanding proofs and learning passport",
    description="Return cryptographically signed understanding_proofs (with live FSRS freshness decay) and legacy passport entries.",
    annotations=_ann(read_only=True),
)
async def zivo_proofs_passport() -> str:
    signed = await _tool_api("GET", "/api/proofs")
    legacy = await _tool_api("GET", "/api/learning/proofs")
    return _json({
        "ok": True,
        "signed_proofs": (signed or {}).get("proofs", []) if isinstance(signed, dict) else [],
        "legacy_proofs": (legacy or {}).get("proofs", []) if isinstance(legacy, dict) else [],
        "passport": (legacy or {}).get("passport", []) if isinstance(legacy, dict) else [],
    })


@mcp.tool(
    name="zivo_verify_schema",
    title="Describe Check-the-AI verification domains and defect families",
    description="Return the unified zivo.verify schema covering code, claim_citation, and math_derivation domains.",
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_verify_schema() -> str:
    data = await _tool_api("GET", "/api/learning/verify_schema")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_verify_deck",
    title="Fetch spoiler-safe Check-the-AI cards by domain",
    description="Return curated verification cards with answers, rationales and explanations withheld. Code cards are Code Sense option drills; pass drill=true for a balanced 5-card session.",
    annotations=_ann(read_only=True),
)
async def zivo_verify_deck(
    domain: Annotated[str, Field(description="Verification domain: code, claim_citation, math_derivation, chart_data, contract_policy, or agent_output.")] = "code",
    difficulty: Annotated[str, Field(description="Optional difficulty filter: intro, core, or stretch.")] = "",
    verdict: Annotated[str, Field(description="Optional verdict filter: sound or flawed.")] = "",
    drill: Annotated[bool, Field(description="For code: return a balanced Code Sense session instead of the full deck.")] = False,
    count: Annotated[int, Field(description="For drill=true: session size from 1 to 10.", strict=True)] = 5,
    lang: Annotated[str, Field(description="For code: Python, JavaScript, SQL, or mix.")] = "",
) -> str:
    dom = str(domain or "code").strip().lower()
    if dom not in ("code", "claim_citation", "math_derivation", "chart_data", "contract_policy", "agent_output"):
        raise ToolError("domain must be code, claim_citation, math_derivation, chart_data, contract_policy, or agent_output")
    params = {"domain": dom}
    diff = str(difficulty or "").strip().lower()
    if diff:
        if diff not in ("intro", "core", "stretch"):
            raise ToolError("difficulty must be intro, core, or stretch")
        params["difficulty"] = diff
    verd = str(verdict or "").strip().lower()
    if verd:
        if verd not in ("sound", "flawed", "buggy"):
            raise ToolError("verdict must be sound or flawed")
        params["verdict"] = verd
    if drill:
        if dom != "code":
            raise ToolError("drill sessions are available for the code domain only")
        n = _strict_int(count, "count", minimum=1, maximum=10)
        params["drill"] = "1"
        params["count"] = str(n)
        language = str(lang or "").strip()
        if language:
            if language.lower() not in ("python", "py", "javascript", "js", "sql", "sqlite", "mix"):
                raise ToolError("lang must be Python, JavaScript, SQL, or mix")
            params["lang"] = language
    data = await _tool_api("GET", "/api/learning/verify_deck?" + urllib.parse.urlencode(params))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_review_attempt",
    title="Submit a typed review attempt (cloze, shortanswer, worked, codereview)",
    description="Grade and schedule any typed Learning Ledger item with optional confidence (sure/unsure/guess) and idempotent op_id.",
    annotations=_ann(),
)
async def zivo_review_attempt(
    item_id: Annotated[int, Field(description="Review item id.", strict=True)] = 0,
    response: Annotated[dict[str, Any], Field(description="Response payload matching the item kind.")] = {},  # noqa: B006
    confidence: Annotated[str, Field(description="Optional pre-reveal confidence: sure, unsure, or guess.")] = "",
    elapsed_ms: Annotated[int, Field(description="Optional response time in milliseconds.", strict=True)] = 0,
    op_id: Annotated[str, Field(description="Optional idempotency key.")] = "",
) -> str:
    iid = _strict_int(item_id, "item_id", minimum=1)
    if not isinstance(response, dict):
        raise ToolError("response must be a JSON object")
    payload: dict[str, Any] = {"item_id": iid, "response": response, "elapsed_ms": _strict_int(elapsed_ms, "elapsed_ms", minimum=0)}
    conf = str(confidence or "").strip().lower()
    if conf:
        if conf not in ("sure", "unsure", "guess"):
            raise ToolError("confidence must be sure, unsure, or guess")
        payload["confidence"] = conf
    if op_id:
        payload["op_id"] = str(op_id).strip()[:120]
    data = await _tool_api("POST", "/api/review/attempt", payload)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_oral_recall_grade",
    title="Grade a closed-book spoken or written explanation",
    description="Grade a learner's say-it-back recall attempt against a rubric via /api/oral_recall/grade/async.",
    annotations=_ann(open_world=True),
)
async def zivo_oral_recall_grade(
    topic: Annotated[str, Field(description="Topic being recalled (max 140 characters).")] = "",
    rubric: Annotated[list[str], Field(description="Key concepts the learner should cover (1-8 items).")] = [],  # noqa: B006
    transcript: Annotated[str, Field(description="Learner's spoken or typed explanation (max 6000 characters).")] = "",
) -> str:
    t = _text(topic, "topic", max_len=140)
    tr = _text(transcript, "transcript", max_len=6000)
    if not isinstance(rubric, list) or not (1 <= len(rubric) <= 8):
        raise ToolError("rubric must be a list of 1 to 8 items")
    data = await _tool_background(
        "/api/oral_recall/grade/async",
        {"topic": t, "rubric": [str(r)[:160] for r in rubric], "transcript": tr},
        timeout=_api_timeout("chat"),
    )
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_learning_action",
    title="Run a core pedagogy move (teach-back, viva, hint, pretest, triage)",
    description="Invoke a curated core learning action on /api/learning/action/async: " + ", ".join(_CORE_LEARNING_ACTIONS) + ".",
    annotations=_ann(open_world=True),
)
async def zivo_learning_action(
    action: Annotated[str, Field(description="One of: " + ", ".join(_CORE_LEARNING_ACTIONS))] = "",
    session_id: Annotated[str, Field(description="Optional session id.")] = "",
    payload: Annotated[dict[str, Any], Field(description="Action parameters.")] = {},  # noqa: B006
) -> str:
    act = str(action or "").strip().lower()
    if act not in _CORE_LEARNING_ACTIONS:
        raise ToolError("action must be one of: " + ", ".join(_CORE_LEARNING_ACTIONS))
    if not isinstance(payload, dict):
        raise ToolError("payload must be a JSON object")
    body: dict[str, Any] = {"action": act, **payload}
    if session_id:
        body["session_id"] = _valid_session_id(session_id)
    data = await _tool_background("/api/learning/action/async", body, timeout=_api_timeout("chat"))
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_say_back_attempt",
    title="Record a say-it-back review attempt",
    description="Grade and schedule a spoken/typed explanation for an existing oral review item.",
    annotations=_ann(),
)
async def zivo_say_back_attempt(
    item_id: Annotated[int, Field(description="Oral review item id.", strict=True)] = 0,
    text: Annotated[str, Field(description="Learner's explanation (max 6000 characters).")] = "",
    confidence: Annotated[str, Field(description="Optional confidence: sure, unsure, or guess.")] = "",
) -> str:
    iid = _strict_int(item_id, "item_id", minimum=1)
    txt = _text(text, "text", max_len=6000)
    body: dict[str, Any] = {"item_id": iid, "text": txt}
    conf = str(confidence or "").strip().lower()
    if conf:
        if conf not in ("sure", "unsure", "guess"):
            raise ToolError("confidence must be sure, unsure, or guess")
        body["confidence"] = conf
    data = await _tool_api("POST", "/api/review/say_back/attempt", body)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_exam_review_misses",
    title="Send submitted mock-exam misses into spaced review",
    description="Idempotently add wrong and unanswered questions from a submitted exam into the Learning Ledger.",
    annotations=_ann(),
)
async def zivo_exam_review_misses(
    exam_id: Annotated[int, Field(description="Submitted exam session id.", strict=True)] = 0,
) -> str:
    eid = _strict_int(exam_id, "exam_id", minimum=1)
    data = await _tool_api("POST", "/api/exams/%d/review-misses" % eid, {})
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_issue_challenge",
    title="Issue a server-stamped closed-book review challenge nonce",
    description="Start a timed, server-stamped challenge nonce so response latency is measured server-side.",
    annotations=_ann(),
)
async def zivo_issue_challenge(
    item_id: Annotated[Optional[int], Field(description="Optional review item id.", strict=True)] = None,
    mode: Annotated[str, Field(description="Challenge mode (default closed_book).")] = "closed_book",
    prompt: Annotated[str, Field(description="Optional prompt text to hash.")] = "",
) -> str:
    body: dict[str, Any] = {"mode": str(mode or "closed_book").strip()[:32], "prompt": str(prompt or "")[:4000]}
    if item_id is not None:
        body["item_id"] = _strict_int(item_id, "item_id", minimum=1)
    data = await _tool_api("POST", "/api/proofs/challenge", body)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_verify_chain",
    title="Verify review attempt hash-chain integrity",
    description="Verify SHA-256 prev_hash -> attempt_hash chain integrity across immutable review attempts.",
    annotations=_ann(read_only=True),
)
async def zivo_verify_chain() -> str:
    data = await _tool_api("GET", "/api/proofs/chain")
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_verify_check",
    title="Grade any multi-domain Check-the-AI card and mint signed proof",
    description=(
        "Submit an option_choice (A-D) for Code Sense option cards, or a verdict (sound/flawed), marked unit ids, "
        "and causal explanation for other cards. Runs the deterministic oracle and mints an Ed25519-signed proof "
        "only for solved non-option cards; option cards return targeted feedback and never mint a proof."
    ),
    annotations=_ann(),
)
async def zivo_verify_check(
    domain: Annotated[str, Field(description="code, claim_citation, math_derivation, chart_data, contract_policy, or agent_output.")] = "claim_citation",
    fp: Annotated[str, Field(description="Card fingerprint from zivo_verify_deck.")] = "",
    card_index: Annotated[Optional[int], Field(description="Optional 0-based curated card index.", strict=True)] = None,
    verdict_choice: Annotated[str, Field(description="sound or flawed for non-option cards.")] = "",
    marked_units: Annotated[list[int], Field(description="1-based unit IDs (empty for sound).")] = [],  # noqa: B006
    explanation: Annotated[str, Field(description="Causal explanation in learner's words (max 1000 chars).")] = "",
    confidence: Annotated[str, Field(description="Optional pre-reveal confidence: sure, unsure, or guess.")] = "",
    action: Annotated[str, Field(description="check, repair, reveal, or report (option cards).")] = "check",
    repair_input: Annotated[str, Field(description="Optional repair submission.")] = "",
    option_choice: Annotated[str, Field(description="Option id A-D for Code Sense option cards.")] = "",
) -> str:
    dom = str(domain or "").strip().lower()
    if dom not in ("code", "claim_citation", "math_derivation", "chart_data", "contract_policy", "agent_output"):
        raise ToolError("invalid verification domain: " + dom)
    act = str(action or "check").strip().lower()
    if act not in ("check", "repair", "reveal", "report"):
        raise ToolError("action must be check, repair, reveal, or report")
    body: dict[str, Any] = {
        "domain": dom,
        "action": act,
        "verdict_choice": str(verdict_choice or "").strip().lower(),
        "marked_units": [int(x) for x in (marked_units or []) if isinstance(x, int) and not isinstance(x, bool)],
        "explanation": str(explanation or "")[:1000],
        "confidence": str(confidence or "").strip().lower(),
        "repair_input": str(repair_input or "")[:1000],
    }
    choice = str(option_choice or "").strip().upper()
    if choice:
        if choice not in ("A", "B", "C", "D"):
            raise ToolError("option_choice must be A, B, C, or D")
        body["option_choice"] = choice
    if fp:
        body["fp"] = str(fp).strip()[:64]
    if card_index is not None:
        body["card_index"] = _strict_int(card_index, "card_index", minimum=0)
    data = await _tool_api("POST", "/api/learning/verify_check", body)
    return _json(data if isinstance(data, dict) else {"ok": True})


@mcp.tool(
    name="zivo_verify_audit",
    title="Deterministically audit any pasted AI output (zero LLM cost)",
    description=(
        "Parse and deterministically audit pasted AI output across code (AST/SQL), claim_citation (quotes/numbers), "
        "math_derivation (SymPy), chart_data (numeric recompute), contract_policy (conflict/indemnity lint), "
        "or agent_output (allowlist/args/scopes/DAG order)."
    ),
    annotations=_ann(read_only=True, idempotent=True),
)
async def zivo_verify_audit(
    domain: Annotated[str, Field(description="code, claim_citation, math_derivation, chart_data, contract_policy, or agent_output.")] = "math_derivation",
    text: Annotated[str, Field(description="Raw AI output to audit (max 12000 chars).")] = "",
    source_text: Annotated[str, Field(description="Optional source passage, CSV/JSON series, or tool allowlist JSON.")] = "",
    metadata: Annotated[dict[str, Any], Field(description="Optional metadata (language, title, etc.).")] = {},  # noqa: B006
) -> str:
    dom = str(domain or "").strip().lower()
    if dom not in ("code", "claim_citation", "math_derivation", "chart_data", "contract_policy", "agent_output"):
        raise ToolError("invalid verification domain: " + dom)
    txt = _text(text, "text", max_len=12000)
    body: dict[str, Any] = {"domain": dom, "text": txt, "source_text": str(source_text or "")[:12000]}
    if isinstance(metadata, dict) and metadata:
        body["metadata"] = metadata
    data = await _tool_api("POST", "/api/learning/verify_audit", body)
    return _json(data if isinstance(data, dict) else {"ok": True})


# ── Resources ──────────────────────────────────────────────────────────────
@mcp.resource("zivo://guide", name="guide", title="Zivo MCP operating guide", description="How LLM clients should operate Zivo: workflows, spoiler rules, tool map and environment notes.", mime_type="text/markdown")
def resource_guide() -> str:
    return GUIDE_MARKDOWN


@mcp.resource("zivo://health", name="health", title="Zivo server health", description="Capability flags and database status for the running Zivo server.", mime_type="application/json")
async def resource_health() -> str:
    data = await _resource_api("GET", "/api/health")
    return _json({"ok": True, "server": zivo_base_url(), "zivo": _health_summary(data if isinstance(data, dict) else {})})


@mcp.resource("zivo://documents", name="documents", title="Source Shelf documents", description="Persistent documents saved on Zivo's Source Shelf: metadata, collection, OCR confidence and previews, no full text.", mime_type="application/json")
async def resource_documents() -> str:
    return _json(await _resource_api("GET", "/api/documents?limit=100"))


@mcp.resource("zivo://review/summary", name="review-summary", title="Review summary", description="Current Learning Ledger summary counts.", mime_type="application/json")
async def resource_review_summary() -> str:
    data = await _resource_api("GET", "/api/review/summary")
    return _json(data.get("summary", data) if isinstance(data, dict) else {"ok": True})


@mcp.resource("zivo://review/queue", name="review-queue", title="Due review queue", description="Due review items (up to 30), interleaved by topic, without quiz answer spoilers.", mime_type="application/json")
async def resource_review_queue() -> str:
    return _json(await _resource_api("GET", "/api/review?mode=due&limit=30"))


@mcp.resource("zivo://mastery", name="mastery", title="Learning map / mastery", description="Mastery by topic and recent review attempts.", mime_type="application/json")
async def resource_mastery() -> str:
    return _json(await _resource_api("GET", "/api/mastery"))


@mcp.resource("zivo://profile", name="profile", title="Learner profile and memories", description="The learner's profile and saved durable memories.", mime_type="application/json")
async def resource_profile() -> str:
    return _json(await _resource_api("GET", "/api/profile"))


@mcp.resource("zivo://sessions/recent", name="recent-sessions", title="Recent Zivo chats", description="The 10 most recently updated Zivo conversations.", mime_type="application/json")
async def resource_recent_sessions() -> str:
    data = await _resource_api("GET", "/api/sessions")
    sessions = data.get("sessions") if isinstance(data, dict) and isinstance(data.get("sessions"), list) else []
    return _json({"ok": True, "total": len(sessions), "sessions": sessions[:10]})


@mcp.resource("zivo://library", name="library", title="Study library", description="Saved study aids, quick checks and diagrams across all chats. Quiz answer explanations are redacted from preview fields.", mime_type="application/json")
async def resource_library() -> str:
    data = await _resource_api("GET", "/api/library")
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        data = {**data, "items": [_redact_library_item(item) for item in data["items"]]}
    return _json(data)


@mcp.resource("zivo://insights", name="insights", title="Progress insights", description="Progress totals, seven-day activity, study mix and recent chats.", mime_type="application/json")
async def resource_insights() -> str:
    return _json(await _resource_api("GET", "/api/insights"))


@mcp.resource("zivo://events", name="events", title="Zivo events", description="Recent event stream entries (turn_finished, review_due, backup_done, diagram_finished) for polling based automation.", mime_type="application/json")
async def resource_events() -> str:
    return _json(await _resource_api("GET", "/api/events?since=0&limit=100"))


@mcp.resource("zivo://calibration", name="calibration", title="Metacognitive calibration and forecast", description="Calibration buckets, Brier score, ECE, sure-but-wrong count, leeches, and 14-day review forecast.", mime_type="application/json")
async def resource_calibration() -> str:
    return _json(await _resource_api("GET", "/api/review/insights"))


@mcp.resource("zivo://verify/schema", name="verify-schema", title="Check-the-AI verification schema", description="Unified zivo.verify domains (code, claim_citation, math_derivation), defect families, and contracts.", mime_type="application/json")
async def resource_verify_schema() -> str:
    return _json(await _resource_api("GET", "/api/learning/verify_schema"))


@mcp.resource("zivo://sessions/{session_id}", name="session", title="Zivo chat session", description="Read one Zivo conversation and its stored messages (may include stored answers; do not spoil them).", mime_type="application/json")
async def resource_session(session_id: str) -> str:
    try:
        sid = _valid_session_id(session_id)
    except ValueError as exc:
        raise ResourceError(str(exc))
    return _json(await _resource_api("GET", "/api/sessions/" + urllib.parse.quote(sid, safe="") + "?redact=1"))


# ── Prompts ────────────────────────────────────────────────────────────────
def _prompt_int(value: Any, default: int, minimum: int, maximum: int, name: str) -> int:
    raw = str(value).strip() if value is not None else ""
    if not raw:
        raw = str(default)
    try:
        parsed = int(raw)
    except ValueError:
        raise MCPError(code=INVALID_PARAMS, message="%s must be an integer" % name)
    return max(minimum, min(parsed, maximum))


@mcp.prompt(name="tutor_me", title="Tutor me with Zivo", description="Coach the learner through a topic using Zivo's tutor turns, quizzes and study blocks.")
def prompt_tutor_me(topic: str, level: str = "beginner", goal: str = "") -> str:
    return (
        "You are the learning coach operating Zivo through MCP. Teach me this topic: %s. My level is %s.%s\n\n"
        "Workflow: first check zivo_health; then call zivo_chat with a clear request for Zivo to explain the topic at my level. "
        "Read the reply, quiz, study blocks and sources. If Zivo returns a quick check, show me the question and options A-D but NOT the answer. "
        "Wait for my answer and submit it with zivo_quiz_answer using the returned session_id and message id, then explain the result. "
        "Continue with follow-up zivo_chat turns using the same session_id. Keep responses concise and conversational; Zivo is the tutor, you are the guide."
        % (topic, level or "beginner", (" My goal is: " + goal + ".") if goal else "")
    )


@mcp.prompt(name="quiz_me", title="Quiz me from my notes", description="Generate grounded quick checks or flashcards with Zivo and run them one at a time.")
def prompt_quiz_me(topic: str = "", file_path: str = "", count: str = "5") -> str:
    material = ("My attached file: " + file_path) if file_path else ("Topic: " + (topic or "what I studied recently"))
    question_count = _prompt_int(count, 5, 1, 20, "count")
    return (
        "Quiz me using Zivo. Material: %s. Desired number of questions: %d.\n\n"
        "If file_path is provided, call zivo_attach_file first and pass the attachment_ids to zivo_chat. Ask zivo_chat to create a quick check "
        "(and optionally flashcards) from my material. Present one question at a time with options A-D and never reveal the answer before I choose. "
        "After each answer call zivo_quiz_answer (or zivo_review_answer for review items) and tell me the verdict, explanation and what to revisit. "
        "If the questions come back as flashcards, show the front, let me recall, then reveal the back and ask Again/Hard/Good/Easy before calling zivo_review_grade."
        % (material, question_count)
    )


@mcp.prompt(name="daily_review", title="Run my due reviews", description="Run a spaced-review session from Zivo's Learning Ledger, one due item at a time.")
def prompt_daily_review(limit: str = "10") -> str:
    lim = _prompt_int(limit, 10, 1, 50, "limit")
    return (
        "Run my Zivo daily review. First call zivo_review_summary, then zivo_review_queue with mode='due' and limit=%d. "
        "If nothing is due, tell me what is scheduled next and offer zivo_review_queue mode='all' for extra practice. "
        "Otherwise present exactly one item at a time. For a quick check, show the question and options A-D without the answer; after I choose, "
        "call zivo_review_answer with item_id and selected (0=A..3=D) and report correctness, the correct answer and explanation. "
        "For a flashcard, show the prompt, let me recall, reveal answer_text, ask Again/Hard/Good/Easy, then call zivo_review_grade with the item_id and grade. "
        "Report the next due interval after each item. At the end summarize how many were correct/remembered and what remains due."
        % lim
    )


@mcp.prompt(name="review_my_mistakes", title="Review my mistakes with Zivo", description="Inspect recent missed attempts and ask Zivo to re-teach them with a fresh check.")
def prompt_review_my_mistakes() -> str:
    return (
        "Help me learn from my recent Zivo mistakes. Call zivo_mastery and inspect recent attempts where is_correct is false or grade is again/hard. "
        "Pick the most useful one or two topics. Ask Zivo to re-teach them with a fresh example via zivo_chat, then present any fresh quick check "
        "without revealing the answer, submit my answer with zivo_quiz_answer, and explain the result. Do not simply repeat the original question."
    )


@mcp.prompt(name="study_from_file", title="Study a file with Zivo", description="Upload a local document or image to Zivo and build a study loop around it.")
def prompt_study_from_file(file_path: str, goal: str = "") -> str:
    return (
        "Study this local file with Zivo: %s.%s\n\n"
        "Call zivo_attach_file with that path, then call zivo_chat with the attachment_ids and ask Zivo to explain the key ideas for a learner, "
        "name the source file/sections, include one quick check and one study aid that fits the material. Then run the quick check with me: "
        "do not reveal the answer before I respond; submit my choice with zivo_quiz_answer and explain the verdict. "
        "Use follow-up zivo_chat turns with the same session_id and attachment_ids while they are valid."
        % (file_path, (" My goal is: " + goal + ".") if goal else "")
    )


@mcp.prompt(name="study_session_runner", title="Run a guided study session", description="Step-by-step accountable study session loop over Zivo MCP: check readiness, pull due reviews, mix one authoring action, run items one at a time, poll events and summarize.")
def prompt_study_session_runner(topic: str = "", minutes: str = "15", review_limit: str = "6") -> str:
    lim = _prompt_int(review_limit, 6, 1, 30, "review_limit")
    mins = _prompt_int(minutes, 15, 5, 180, "minutes")
    focus = (", focused on " + topic) if topic else ""
    return (
        "Act as my accountable Zivo study-session runner for a %d-minute session%s. Use Zivo MCP tools only for learning state.\n\n"
        "Run this loop and narrate briefly between steps:\n"
        "1. Readiness: call zivo_health and zivo_review_summary. If Pi is not ready, say so clearly and stop.\n"
        "2. Plan: call zivo_review_queue with mode='due' and limit=%d (if empty, call zivo_mastery and choose the weakest topic to ask zivo_chat for a fresh explanation and quick check). "
        "If the learner wants new material, you may call zivo_make_quiz_pack from a shelf document (zivo_list_documents first) or zivo_batch_quiz_packs for several documents (warn it can take a while).\n"
        "3. Run one item at a time: quick checks show options A-D with no answer until the learner replies, then call zivo_review_answer (or zivo_quiz_answer for an in-chat check) and report the verdict and explanation. "
        "Flashcards show only the prompt, reveal answer_text after recall, ask Again/Hard/Good/Easy, then call zivo_review_grade.\n"
        "4. Keep pace calm using a simple count of items completed; never claim a timer or score the tools did not return. If a diagram is useful, call zivo_make_diagram and poll zivo_job_status until ready or failed.\n"
        "5. At the end: call zivo_events_since with since_id=0 to review session events, call zivo_mastery for topic movement, and give a short debrief: what was reviewed, what was missed, what is next due, and one concrete next step. "
        "Do not reveal spoilers early and do not invent due dates or scores."
        % (mins, focus, lim)
    )


@mcp.prompt(name="plan_my_learning", title="Plan my study with Zivo", description="Build a short study plan from due reviews, mastery gaps and available time.")
def prompt_plan_my_learning(available_minutes_per_day: str = "30", days: str = "7") -> str:
    plan_days = _prompt_int(days, 7, 1, 60, "days")
    plan_minutes = _prompt_int(available_minutes_per_day, 30, 5, 600, "available_minutes_per_day")
    return (
        "Build me a realistic %d-day study plan using %d minutes per day, based only on Zivo's real data. "
        "Call zivo_review_summary, zivo_review_queue(mode='due'), zivo_mastery and zivo_get_insights first. "
        "Prioritize due reviews first, then topics with weak accuracy or low mastery. Use Zivo for the learning itself via zivo_chat; "
        "keep the plan concrete and short, and do not invent stats the tools did not return. If you save a goal, use zivo_remember with kind='goal'."
        % (plan_days, plan_minutes)
    )


# ── CLI / transports ───────────────────────────────────────────────────────
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zivo_mcp.py",
        description="MCP server for Zivo, the hosted AI tutor. Exposes Zivo's HTTP API to MCP-capable LLM clients.",
    )
    env_transport = (os.environ.get("ZIVO_MCP_TRANSPORT") or "stdio").strip().lower()
    parser.add_argument("--transport", default=env_transport,
                        help="stdio for local MCP clients (default), or streamable-http for a loopback MCP endpoint.")
    parser.add_argument("--host", default=os.environ.get("ZIVO_MCP_HOST") or "127.0.0.1",
                        help="HTTP bind host for streamable-http (loopback only unless ZIVO_MCP_ALLOW_REMOTE=1).")
    parser.add_argument("--port", default=None,
                        help="HTTP port for streamable-http (default 8788, or ZIVO_MCP_PORT).")
    parser.add_argument("--path", default=os.environ.get("ZIVO_MCP_PATH") or "/mcp",
                        help="HTTP path for streamable-http (default /mcp).")
    parser.add_argument("--version", action="version", version="zivo-mcp " + VERSION)
    return parser


def _resolve_http_port(cli_value: Optional[str]) -> int:
    env_value = (os.environ.get("ZIVO_MCP_PORT") or "").strip()
    if cli_value is not None:
        raw, source = cli_value, "--port"
    elif env_value:
        raw, source = env_value, "ZIVO_MCP_PORT"
    else:
        raw, source = "8788", "default"
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        raise SystemExit("error: port must be an integer between 1 and 65535 (got %r from %s)" % (raw, source))
    if port < 1 or port > 65535:
        raise SystemExit("error: port must be between 1 and 65535 (got %r from %s)" % (raw, source))
    return port


def _transport_security(host: str, port: int):
    """DNS-rebinding protection settings for streamable-http."""
    from mcp.server.transport_security import TransportSecuritySettings
    loopback = {"127.0.0.1", "localhost", "::1"}
    if host in loopback:
        hosts = ["127.0.0.1", "localhost", "[::1]",
                 "127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port]
        origins = ["http://127.0.0.1:%d" % port, "http://localhost:%d" % port, "http://[::1]:%d" % port]
    else:
        hosts = [item.strip() for item in (os.environ.get("ZIVO_MCP_ALLOWED_HOSTS") or "").split(",") if item.strip()]
        origins = [item.strip() for item in (os.environ.get("ZIVO_MCP_ALLOWED_ORIGINS") or "").split(",") if item.strip()]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    transport = str(args.transport or "").strip().lower()
    if transport not in ("stdio", "streamable-http"):
        raise SystemExit("error: --transport / ZIVO_MCP_TRANSPORT must be stdio or streamable-http (got %r)" % args.transport)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return 0
    port = _resolve_http_port(args.port)
    host = str(args.host or "127.0.0.1").strip()
    path = str(args.path or "/mcp").strip() or "/mcp"
    if not path.startswith("/"):
        path = "/" + path
    loopback = {"127.0.0.1", "localhost", "::1"}
    if host not in loopback:
        if os.environ.get("ZIVO_MCP_ALLOW_REMOTE") != "1":
            raise SystemExit(
                "error: streamable-http binds loopback only by default (%s). Set ZIVO_MCP_ALLOW_REMOTE=1 and "
                "ZIVO_MCP_ALLOWED_HOSTS (comma-separated Host values) only behind your own authenticated proxy." % host)
        if not (os.environ.get("ZIVO_MCP_ALLOWED_HOSTS") or "").strip():
            raise SystemExit("error: ZIVO_MCP_ALLOWED_HOSTS is required when ZIVO_MCP_ALLOW_REMOTE=1")
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        streamable_http_path=path,
        transport_security=_transport_security(host, port),
    )
    return 0

if __name__ == "__main__":
    sys.exit(main())
