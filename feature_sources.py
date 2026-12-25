#!/usr/bin/env python3
"""Feature routes for Workstream D: URL sources, library search, goal collections, citations and audio jobs.

Routes (tenant activated by tutor_app before dispatch):

    POST   /api/documents/from_url                    -> import a URL or YouTube link
    GET    /api/library/search?q=&limit=              -> grouped search (documents, notes, diagrams, chats)
    GET    /api/messages/<id>/citations               -> saved citations for one message
    GET    /api/goal_spaces/<gid>/collections         -> collections bound to a goal space
    POST   /api/goal_spaces/<gid>/collections         -> bind one or more collections
    DELETE /api/goal_spaces/<gid>/collections/<cid>   -> unbind a collection
    GET    /api/goal_spaces/<gid>/sources             -> bound collections, document ids and summaries
    POST   /api/upload                                -> audio uploads (202 queued; non-audio falls through)
    GET    /api/ingest/jobs/<id>                      -> audio transcription job status
    POST   /api/ingest/jobs/<id>/cancel               -> cancel an audio transcription job
    POST   /api/notes/generate, /api/diagrams/generate -> sanitize optional focus and focus text sources
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

import audio_ingest
import history_db
import source_ingest
import tenant

PRIORITY = 40
DEFAULT_LIBRARY_LIMIT = 8
MAX_LIBRARY_LIMIT = 8
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_GOAL_COLS_RE = re.compile(r"^/api/goal_spaces/(\d{1,12})/collections$")
_GOAL_COL_RE = re.compile(r"^/api/goal_spaces/(\d{1,12})/collections/(\d{1,12})$")
_GOAL_SOURCES_RE = re.compile(r"^/api/goal_spaces/(\d{1,12})/sources$")
_CITATIONS_RE = re.compile(r"^/api/messages/(\d{1,12})/citations$")
_INGEST_JOB_RE = re.compile(r"^/api/ingest/jobs/([0-9a-f]{32})$")
_INGEST_CANCEL_RE = re.compile(r"^/api/ingest/jobs/([0-9a-f]{32})/cancel$")


def _send(handler: Any, code: int, body: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None) -> None:
    try:
        handler._send(code, body, extra_headers=extra_headers)
    except TypeError:
        handler._send(code, body)


def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        return parse_qs(urlsplit(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _first(q: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    if not vals:
        return default
    v = vals[0]
    return v if isinstance(v, str) else str(v)


def _iso(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat().replace("+00:00", "Z")
        except Exception:
            return str(value)
    return str(value)


def _like_pattern(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _clean_snippet_text(value: Any) -> str:
    s = _LONG_DASH_RE.sub("-", str(value or ""))
    return re.sub(r"\s+", " ", s).strip()


def _snippet(text: Any, q: str, width: int = 180) -> str:
    s = _clean_snippet_text(text)
    if not s:
        return ""
    if len(s) <= width:
        return s
    low = s.casefold()
    ql = q.casefold()
    pos = low.find(ql)
    if pos < 0:
        for term in re.findall(r"[A-Za-z0-9_]+", q):
            if len(term) >= 2:
                pos = low.find(term.casefold())
                if pos >= 0:
                    break
    if pos < 0:
        return s[:width].rstrip() + "..."
    start = max(0, pos - width // 3)
    end = min(len(s), pos + len(q) + width // 2)
    return ("..." if start > 0 else "") + s[start:end].strip() + ("..." if end < len(s) else "")


def _note_plain(row: Dict[str, Any]) -> str:
    content = row.get("content") if isinstance(row.get("content"), dict) else {}
    parts: List[str] = []
    title = str(row.get("title") or content.get("title") or "").strip()
    subtitle = str(row.get("subtitle") or content.get("subtitle") or "").strip()
    if title:
        parts.append(title)
    if subtitle:
        parts.append(subtitle)
    sections = content.get("sections") if isinstance(content.get("sections"), list) else []
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        heading = str(sec.get("heading") or "").strip()
        if heading:
            parts.append(heading)
        points = sec.get("points") if isinstance(sec.get("points"), list) else []
        for pt in points:
            t = str(pt or "").strip()
            if t:
                parts.append(t)
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Library search
# ---------------------------------------------------------------------------

def search_library(q: Any, limit: int = DEFAULT_LIBRARY_LIMIT) -> Dict[str, Any]:
    """Grouped tenant-scoped library search across documents, notes, diagrams and chats."""
    query = _clean_snippet_text(q)[:160]
    if len(query) < 2:
        raise ValueError("Type at least 2 characters to search.")
    try:
        if isinstance(limit, bool):
            raise ValueError("limit must be an integer")
        lim = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if lim < 1:
        raise ValueError("limit must be between 1 and 8")
    lim = min(lim, MAX_LIBRARY_LIMIT)
    like = _like_pattern(query)
    groups: Dict[str, Dict[str, Any]] = {}
    with history_db._connect() as conn:
        # Documents
        doc_where = (
            "(to_tsvector('english', coalesce(filename, '') || ' ' || coalesce(text, '')) "
            "@@ websearch_to_tsquery('english', %s) OR filename ILIKE %s OR text ILIKE %s)"
        )
        doc_params = (query, like, like)
        doc_total = conn.execute("SELECT count(*) AS c FROM documents WHERE " + doc_where, doc_params).fetchone()
        doc_rows = conn.execute(
            "SELECT id, filename, text, source, updated_at, created_at FROM documents WHERE " + doc_where +
            " ORDER BY CASE WHEN filename ILIKE %s THEN 0 ELSE 1 END, updated_at DESC, id DESC LIMIT %s",
            doc_params + (like, lim),
        ).fetchall()
        doc_hits = []
        for r in doc_rows:
            row = dict(r)
            doc_hits.append({
                "type": "document",
                "id": str(row.get("id") or ""),
                "title": str(row.get("filename") or "Document"),
                "snippet": _snippet(row.get("text") or "", query),
                "updated_at": _iso(row.get("updated_at") or row.get("created_at")),
            })
        groups["documents"] = {"hits": doc_hits, "total": int((doc_total or {}).get("c") or 0)}

        # Notes
        note_where = (
            "(to_tsvector('english', coalesce(title, '') || ' ' || coalesce(subtitle, '')) "
            "@@ websearch_to_tsquery('english', %s) OR title ILIKE %s OR subtitle ILIKE %s OR content::text ILIKE %s)"
        )
        note_params = (query, like, like, like)
        note_total = conn.execute("SELECT count(*) AS c FROM notes_sheets WHERE " + note_where, note_params).fetchone()
        note_rows = conn.execute(
            "SELECT id, title, subtitle, content, updated_at, created_at FROM notes_sheets WHERE " + note_where +
            " ORDER BY updated_at DESC, id DESC LIMIT %s",
            note_params + (lim,),
        ).fetchall()
        note_hits = []
        for r in note_rows:
            row = dict(r)
            plain = _note_plain(row)
            note_hits.append({
                "type": "note",
                "id": int(row["id"]),
                "title": str(row.get("title") or "Untitled notes"),
                "snippet": _snippet(plain, query),
                "updated_at": _iso(row.get("updated_at") or row.get("created_at")),
            })
        groups["notes"] = {"hits": note_hits, "total": int((note_total or {}).get("c") or 0)}

        # Diagrams
        diag_where = (
            "(to_tsvector('english', coalesce(title, '') || ' ' || coalesce(prompt, '') || ' ' || coalesce(source_label, '')) "
            "@@ websearch_to_tsquery('english', %s) OR title ILIKE %s OR prompt ILIKE %s OR source_label ILIKE %s)"
        )
        diag_params = (query, like, like, like)
        diag_total = conn.execute("SELECT count(*) AS c FROM diagrams WHERE " + diag_where, diag_params).fetchone()
        diag_rows = conn.execute(
            "SELECT id, title, prompt, source_label, updated_at, created_at FROM diagrams WHERE " + diag_where +
            " ORDER BY updated_at DESC, id DESC LIMIT %s",
            diag_params + (lim,),
        ).fetchall()
        diag_hits = []
        for r in diag_rows:
            row = dict(r)
            combined = " ".join(x for x in (str(row.get("title") or ""), str(row.get("prompt") or ""),
                                            str(row.get("source_label") or "")) if x)
            diag_hits.append({
                "type": "diagram",
                "id": int(row["id"]),
                "title": str(row.get("title") or "Untitled diagram"),
                "snippet": _snippet(combined, query),
                "updated_at": _iso(row.get("updated_at") or row.get("created_at")),
            })
        groups["diagrams"] = {"hits": diag_hits, "total": int((diag_total or {}).get("c") or 0)}

    # Chats reuse the existing message search (FTS + substring fallback).
    chat_hits: List[Dict[str, Any]] = []
    try:
        msg_res = history_db.search_messages(query, limit=lim)
        for r in (msg_res.get("results") or [])[:lim]:
            if not isinstance(r, dict):
                continue
            chat_hits.append({
                "type": "chat",
                "id": str(r.get("message_id") or ""),
                "title": str(r.get("session_title") or "Chat"),
                "snippet": _snippet(r.get("snippet") or "", query),
                "session_id": str(r.get("session_id") or ""),
                "message_id": int(r.get("message_id") or 0),
                "updated_at": _iso(r.get("created_at")),
            })
    except Exception:
        chat_hits = []
    groups["chats"] = {"hits": chat_hits, "total": len(chat_hits)}
    return {"q": query, "groups": groups}


# ---------------------------------------------------------------------------
# Goal-space helpers (delegates to source_ingest)
# ---------------------------------------------------------------------------

def goal_document_ids(goal_space_id: Any, exclude_ids: Any = None, *, limit: Optional[int] = None) -> List[str]:
    return source_ingest.goal_document_ids(goal_space_id, exclude_ids, limit=limit)


def goal_collections(goal_space_id: Any) -> List[Dict[str, Any]]:
    return source_ingest.goal_collections(goal_space_id)


def _goal_payload(gid: int) -> Dict[str, Any]:
    cols = source_ingest.goal_collections(gid)
    return {"goal_space_id": gid, "collections": cols, "collection_ids": [int(c["id"]) for c in cols]}


def _bind_goal_collections(handler: Any, gid: int, data: Any) -> None:
    if not isinstance(data, dict):
        _send(handler, 400, {"ok": False, "error": "Request body must be a JSON object"})
        return
    if source_ingest.get_goal_space_or_none(gid) is None:
        _send(handler, 404, {"ok": False, "error": "goal space not found"})
        return
    raw_ids: List[Any] = []
    if "collection_ids" in data:
        if not isinstance(data.get("collection_ids"), list):
            _send(handler, 400, {"ok": False, "error": "collection_ids must be a list"})
            return
        raw_ids.extend(data.get("collection_ids") or [])
    elif "collection_id" in data:
        raw_ids.append(data.get("collection_id"))
    else:
        _send(handler, 400, {"ok": False, "error": "collection_id is required"})
        return
    cids: List[int] = []
    for raw in raw_ids:
        if isinstance(raw, bool) or raw is None:
            _send(handler, 400, {"ok": False, "error": "collection_id must be a positive integer"})
            return
        try:
            cid = int(raw)
        except (TypeError, ValueError):
            _send(handler, 400, {"ok": False, "error": "collection_id must be a positive integer"})
            return
        if cid <= 0 or cid not in cids:
            if cid <= 0:
                _send(handler, 400, {"ok": False, "error": "collection_id must be a positive integer"})
                return
            cids.append(cid)
    if not cids:
        _send(handler, 400, {"ok": False, "error": "collection_id is required"})
        return
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                existing = conn.execute("SELECT id FROM document_collections WHERE id = ANY(%s)", (cids,)).fetchall()
                have = {int(r["id"]) for r in existing}
                missing = [c for c in cids if c not in have]
                if missing:
                    _send(handler, 404, {"ok": False, "error": "collection not found"})
                    return
                for cid in cids:
                    conn.execute(
                        "INSERT INTO goal_space_collections (goal_space_id, collection_id) VALUES (%s, %s) "
                        "ON CONFLICT (goal_space_id, collection_id) DO NOTHING",
                        (gid, cid),
                    )
    except Exception as exc:
        print("[sources] goal collection bind failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Could not update goal collections right now."})
        return
    payload = _goal_payload(gid)
    payload["ok"] = True
    payload["bound"] = cids
    _send(handler, 200, payload)


# ---------------------------------------------------------------------------
# Audio job helpers
# ---------------------------------------------------------------------------

def _job_runner():
    try:
        import job_runner  # type: ignore
        return job_runner
    except Exception:
        return None


def _ingest_job_view(job: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(job, dict):
        return None
    out = dict(job)
    if out.get("status") == "pending":
        out["status"] = "queued"
    jid = out.get("id") or out.get("job_id")
    out["id"] = jid
    out["job_id"] = jid
    out["kind"] = out.get("kind") or "audio_ingest"
    out.setdefault("progress", 0)
    out.setdefault("error", "")
    result = out.get("result") if isinstance(out.get("result"), dict) else None
    if result:
        if result.get("document_id"):
            out["document_id"] = result.get("document_id")
        if isinstance(result.get("document"), dict):
            out["document"] = result.get("document")
        for key in ("duration_sec", "chunks", "language", "model", "deduped"):
            if key in result:
                out[key] = result.get(key)
    return out


def _lookup_ingest_job(job_id: str) -> Optional[Dict[str, Any]]:
    local = audio_ingest.get_audio_job(job_id)
    if local:
        return _ingest_job_view(local)
    jr = _job_runner()
    if jr is not None:
        job = jr.get(tenant.current_schema(), job_id)
        if not job or job.get("kind") != "audio_ingest":
            return None
        return _ingest_job_view(job)
    with history_db._connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()
    if not row or row.get("kind") != "audio_ingest":
        return None
    rowd = dict(row)
    # Prefer job_runner public shape view; add id/kind if missing.
    rowd.setdefault("id", job_id)
    return _ingest_job_view(rowd)


def _cancel_ingest_job(job_id: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    local = audio_ingest.get_audio_job(job_id)
    if local:
        job = audio_ingest.cancel_audio_job(job_id)
        view = _ingest_job_view(job or local)
        return view, bool(view and view.get("status") in ("cancelled", "running", "queued"))
    jr = _job_runner()
    if jr is None:
        return None, False
    schema = tenant.current_schema()
    before = jr.get(schema, job_id)
    if not before or before.get("kind") != "audio_ingest":
        return None, False
    payload_path = ""
    prior_status = before.get("status")
    if prior_status in ("pending", "running"):
        try:
            with history_db._connect() as conn:
                prow = conn.execute("SELECT payload FROM jobs WHERE id = %s", (job_id,)).fetchone()
            if prow and isinstance(prow.get("payload"), dict):
                payload_path = str(prow["payload"].get("input_path") or "")
        except Exception:
            payload_path = ""
    job = jr.cancel(schema, job_id)
    if not job:
        return None, False
    if prior_status == "pending" and payload_path and job.get("status") in ("cancelled", "failed"):
        try:
            os.remove(payload_path)
        except OSError:
            pass
    view = _ingest_job_view(job)
    cancelled = bool(job.get("status") == "cancelled" or job.get("cancel_requested"))
    return view, cancelled


def _job_response_body(view: Dict[str, Any]) -> Dict[str, Any]:
    body = {"ok": True, "job": view}
    for k, v in view.items():
        if k not in ("ok", "job"):
            body[k] = v
    return body


# ---------------------------------------------------------------------------
# Audio upload handling
# ---------------------------------------------------------------------------

def _clean_upload_name(value: Any) -> str:
    name = os.path.basename(str(value or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
    return name[:200] or "audio"


def _tmp_audio_path(suffix: str = ".audio") -> str:
    fd, path = tempfile.mkstemp(
        prefix=tenant.temp_prefix("zivo_audio_up") + "_",
        suffix=suffix,
        dir=audio_ingest.upload_dir(),
    )
    os.close(fd)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return path


def _remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _accept_audio_temp(handler: Any, tmp_path: str, filename: str, mime: str, sha: str, total: int) -> None:
    try:
        existing = history_db.find_document_by_sha256(sha, include_text=False)
    except Exception:
        existing = None
    if existing and existing.get("id"):
        _remove_quiet(tmp_path)
        try:
            history_db.touch_documents([existing["id"]])
        except Exception:
            pass
        doc = existing
        _send(handler, 200, {
            "ok": True,
            "id": doc.get("id"),
            "document_id": doc.get("id"),
            "job_id": None,
            "status": "ready",
            "kind": "audio",
            "filename": doc.get("filename") or filename,
            "format": doc.get("format") or "txt",
            "chars": int(doc.get("chars") or 0),
            "preview": doc.get("preview") or "",
            "bytes": int(doc.get("bytes") or total),
            "truncated": bool(doc.get("truncated")),
            "pages": doc.get("pages"),
            "ocr_confidence": doc.get("ocr_confidence"),
            "deduped": True,
            "durable": True,
            "source": "audio",
            "document": doc,
        })
        return
    try:
        queued = audio_ingest.enqueue_audio_job(tmp_path, filename, mime, raw_sha256=sha, size_bytes=total)
    except audio_ingest.AudioBusyError as exc:
        _remove_quiet(tmp_path)
        _send(handler, getattr(exc, "http_status", 429) or 429,
              {"ok": False, "error": str(exc)[:300], "error_code": getattr(exc, "code", "audio_busy")},
              {"Retry-After": "3"})
        return
    except audio_ingest.AudioError as exc:
        _remove_quiet(tmp_path)
        status = int(getattr(exc, "http_status", 422) or 422)
        headers = {"Retry-After": "3"} if status == 429 else None
        _send(handler, status, {"ok": False, "error": str(exc)[:300], "error_code": getattr(exc, "code", "audio_error")}, headers)
        return
    except Exception as exc:
        _remove_quiet(tmp_path)
        print("[sources] audio enqueue failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Could not start audio transcription right now.", "error_code": "audio_queue_failed"})
        return
    job_id = queued.get("job_id") or queued.get("id")
    _send(handler, 202, {
        "ok": True,
        "id": job_id,
        "job_id": job_id,
        "status": "queued",
        "kind": "audio",
        "filename": filename,
        "bytes": total,
        "document_id": None,
        "job": queued.get("job"),
    })


def _handle_audio_upload_raw(handler: Any, path: str) -> bool:
    if path != "/api/upload":
        return False
    q = _query(handler)
    if "filename" not in q and "mime" not in q:
        return False
    raw_name = (q.get("filename") or [""])[0]
    filename = _clean_upload_name(raw_name)
    q_mime = str((q.get("mime") or [""])[0] or "")
    header_mime = str(getattr(handler, "headers", {}).get("Content-Type") or "") if getattr(handler, "headers", None) is not None else ""
    mime = q_mime or ("" if header_mime.lower().startswith("application/octet-stream") else header_mime)
    if not audio_ingest.detect_audio(filename if raw_name else "", mime):
        return False
    try:
        n = int(str(getattr(handler, "headers", {}).get("Content-Length", "0") or "0"))
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        _send(handler, 400, {"ok": False, "error": "That audio upload was empty.", "error_code": "empty_file"})
        return True
    limit = audio_ingest.max_upload_bytes()
    if n > limit:
        try:
            handler.close_connection = True
        except Exception:
            pass
        _send(handler, 413, {"ok": False, "error": "That audio file is too large (%d MB max)." % (limit // (1024 * 1024)), "error_code": "too_large"})
        return True
    err = audio_ingest.audio_availability_error()
    if err:
        try:
            handler.close_connection = True
        except Exception:
            pass
        _send(handler, 503, {"ok": False, "error": err, "error_code": "audio_unavailable"})
        return True
    suffix = "." + (audio_ingest.detect_audio(filename, mime) or "audio")
    tmp_path = _tmp_audio_path(suffix)
    sha = hashlib.sha256()
    total = 0
    try:
        remaining = n
        with open(tmp_path, "wb") as fh:
            while remaining > 0:
                chunk = handler.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                sha.update(chunk)
                total += len(chunk)
                remaining -= len(chunk)
        if total != n:
            _remove_quiet(tmp_path)
            _send(handler, 400, {"ok": False, "error": "The audio upload was interrupted before the whole file arrived."})
            return True
    except Exception:
        _remove_quiet(tmp_path)
        raise
    _accept_audio_temp(handler, tmp_path, filename, mime, sha.hexdigest(), total)
    return True


def _handle_audio_upload_json(handler: Any, path: str, data: Any) -> bool:
    if path != "/api/upload" or not isinstance(data, dict):
        return False
    filename = _clean_upload_name(data.get("filename") or "audio")
    mime = str(data.get("mime") or "")
    raw_b64 = data.get("b64")
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        return False
    if not audio_ingest.detect_audio(filename, mime):
        return False
    err = audio_ingest.audio_availability_error()
    if err:
        _send(handler, 503, {"ok": False, "error": err, "error_code": "audio_unavailable"})
        return True
    b64 = raw_b64.split(",", 1)[-1] if raw_b64.startswith("data:") else raw_b64
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        _send(handler, 400, {"ok": False, "error": "Invalid audio upload data."})
        return True
    if not raw:
        _send(handler, 400, {"ok": False, "error": "That audio upload was empty.", "error_code": "empty_file"})
        return True
    limit = audio_ingest.max_upload_bytes()
    if len(raw) > limit:
        _send(handler, 413, {"ok": False, "error": "That audio file is too large (%d MB max)." % (limit // (1024 * 1024)), "error_code": "too_large"})
        return True
    tmp_path = _tmp_audio_path("." + (audio_ingest.detect_audio(filename, mime) or "audio"))
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(raw)
    except Exception:
        _remove_quiet(tmp_path)
        raise
    _accept_audio_temp(handler, tmp_path, filename, mime, hashlib.sha256(raw).hexdigest(), len(raw))
    return True


# ---------------------------------------------------------------------------
# GET routes
# ---------------------------------------------------------------------------

def handle_get(handler: Any, path: str) -> bool:
    if path == "/api/library/search":
        q = _query(handler)
        term = _first(q, "q")
        limit_raw = _first(q, "limit", "")
        try:
            if len(" ".join(str(term or "").split())) < 2:
                raise ValueError("Type at least 2 characters to search.")
            limit = int(limit_raw) if limit_raw.strip() else DEFAULT_LIBRARY_LIMIT
            data = search_library(term, limit)
        except ValueError as exc:
            _send(handler, 400, {"ok": False, "error": str(exc)[:200]})
            return True
        except Exception as exc:
            print("[sources] library search failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Library search is unavailable right now."})
            return True
        body = {"ok": True}
        body.update(data)
        _send(handler, 200, body)
        return True

    m = _CITATIONS_RE.fullmatch(path or "")
    if m:
        mid = int(m.group(1))
        try:
            cites = source_ingest.get_citations(mid)
        except Exception as exc:
            print("[sources] citations lookup failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Citations are unavailable right now."})
            return True
        _send(handler, 200, {"ok": True, "message_id": mid, "citations": cites})
        return True

    m = _GOAL_COLS_RE.fullmatch(path or "")
    if m:
        gid = int(m.group(1))
        try:
            if source_ingest.get_goal_space_or_none(gid) is None:
                _send(handler, 404, {"ok": False, "error": "goal space not found"})
                return True
            payload = _goal_payload(gid)
        except Exception as exc:
            print("[sources] goal collections load failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Goal collections are unavailable right now."})
            return True
        body = {"ok": True}
        body.update(payload)
        _send(handler, 200, body)
        return True

    m = _GOAL_SOURCES_RE.fullmatch(path or "")
    if m:
        gid = int(m.group(1))
        try:
            if source_ingest.get_goal_space_or_none(gid) is None:
                _send(handler, 404, {"ok": False, "error": "goal space not found"})
                return True
            info = source_ingest.goal_sources(gid)
        except Exception as exc:
            print("[sources] goal sources load failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Goal sources are unavailable right now."})
            return True
        _send(handler, 200, {
            "ok": True,
            "goal_space_id": gid,
            "collections": info.get("collections") or [],
            "collection_ids": [int(c["id"]) for c in (info.get("collections") or [])],
            "document_ids": info.get("document_ids") or [],
            "documents": info.get("documents") or [],
        })
        return True

    m = _INGEST_JOB_RE.fullmatch(path or "")
    if m:
        job_id = m.group(1)
        try:
            view = _lookup_ingest_job(job_id)
        except Exception as exc:
            print("[sources] ingest job lookup failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Jobs are unavailable right now."})
            return True
        if not view:
            _send(handler, 404, {"ok": False, "error": "job not found"})
            return True
        _send(handler, 200, _job_response_body(view))
        return True

    return False


# ---------------------------------------------------------------------------
# POST routes
# ---------------------------------------------------------------------------

def _handle_import_url(handler: Any, data: Any) -> None:
    if not isinstance(data, dict):
        _send(handler, 400, {"ok": False, "error": "Request body must be a JSON object"})
        return
    url = data.get("url")
    if not isinstance(url, str) or not url.strip():
        _send(handler, 400, {"ok": False, "error": "Paste a link to import."})
        return
    collection_id = data.get("collection_id")
    try:
        result = source_ingest.ingest_url_document(url, collection_id)
    except source_ingest.RateLimitError as exc:
        _send(handler, 429, {
            "ok": False, "error": str(exc)[:300], "error_code": "rate_limited",
            "retry_after": exc.retry_after,
        }, {"Retry-After": str(exc.retry_after)})
        return
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": str(exc)[:300]})
        return
    except Exception as exc:
        print("[sources] URL import failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Could not import that link right now."})
        return
    if not result.get("ok"):
        status = int(result.get("status") or 502)
        if status not in (400, 422, 429, 502, 503):
            status = 502
        body = {"ok": False, "error": str(result.get("error") or "Could not read that link.")[:300]}
        if status == 422:
            body["error_code"] = "no_text"
        elif status in (502, 503):
            body["error_code"] = "upstream_error"
        if result.get("upstream_status") is not None:
            body["upstream_status"] = result.get("upstream_status")
        _send(handler, status, body)
        return
    _send(handler, 200, {
        "ok": True,
        "document": result.get("document"),
        "deduped": bool(result.get("deduped")),
        "created": bool(result.get("created")),
    })


def _handle_focus_route(handler: Any, path: str, data: Any) -> bool:
    if path not in ("/api/notes/generate", "/api/diagrams/generate"):
        return False
    if not isinstance(data, dict) or "focus" not in data:
        return False
    clean = source_ingest.sanitize_focus(data.get("focus"))
    data["focus"] = clean
    if path == "/api/notes/generate" and clean and str(data.get("source_kind") or "text").strip().lower() == "text":
        fn = getattr(handler, "api_notes_generate", None)
        if callable(fn) and isinstance(data.get("text"), str):
            focused = dict(data)
            focused["text"] = source_ingest.apply_focus(data.get("text"), clean, budget_chars=40000)
            fn(focused)
            return True
    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == "/api/upload":
        return _handle_audio_upload_json(handler, path, data)

    if path == "/api/documents/from_url":
        _handle_import_url(handler, data)
        return True

    if _handle_focus_route(handler, path, data):
        return True

    m = _GOAL_COLS_RE.fullmatch(path or "")
    if m:
        _bind_goal_collections(handler, int(m.group(1)), data)
        return True

    m = _INGEST_CANCEL_RE.fullmatch(path or "")
    if m:
        job_id = m.group(1)
        try:
            view, cancelled = _cancel_ingest_job(job_id)
        except Exception as exc:
            print("[sources] ingest job cancel failed: %r" % (exc,), flush=True)
            _send(handler, 503, {"ok": False, "error": "Jobs are unavailable right now."})
            return True
        if not view:
            _send(handler, 404, {"ok": False, "error": "job not found"})
            return True
        body = _job_response_body(view)
        body["cancelled"] = bool(cancelled)
        _send(handler, 200, body)
        return True

    return False


def handle_post_raw(handler: Any, path: str) -> bool:
    return _handle_audio_upload_raw(handler, path)


# ---------------------------------------------------------------------------
# DELETE routes
# ---------------------------------------------------------------------------

def handle_delete(handler: Any, path: str) -> bool:
    m = _GOAL_COL_RE.fullmatch(path or "")
    if not m:
        return False
    gid = int(m.group(1))
    cid = int(m.group(2))
    try:
        if source_ingest.get_goal_space_or_none(gid) is None:
            _send(handler, 404, {"ok": False, "error": "goal space not found"})
            return True
        with history_db._connect() as conn:
            row = conn.execute(
                "DELETE FROM goal_space_collections WHERE goal_space_id = %s AND collection_id = %s RETURNING collection_id",
                (gid, cid),
            ).fetchone()
        payload = _goal_payload(gid)
    except Exception as exc:
        print("[sources] goal collection unbind failed: %r" % (exc,), flush=True)
        _send(handler, 503, {"ok": False, "error": "Could not update goal collections right now."})
        return True
    body = {"ok": True, "goal_space_id": gid, "collection_id": cid, "removed": bool(row)}
    body.update(payload)
    _send(handler, 200, body)
    return True
