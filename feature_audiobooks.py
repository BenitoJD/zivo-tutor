#!/usr/bin/env python3
"""HTTP routes for Zivo Audiobooks (feature module, auto-discovered by feature_routes).

Routes (all tenant-scoped and authenticated by tutor_app before dispatch):

    GET    /api/audiobooks                         list saved audiobooks
    GET    /api/audiobooks/capabilities            modes, languages, voices, limits
    GET    /api/audiobooks/<id>                    one audiobook with chapter summaries
    GET    /api/audiobooks/<id>/chapters/<idx>     chapter transcript, study data and segments
    GET    /api/audiobooks/<id>/chapters/<idx>/audio   Range-capable chapter audio (?download=1)
    GET    /api/audiobooks/<id>/download?format=m4b|zip  whole-book download
    POST   /api/audiobooks                         create from a shelf document or pasted text
    POST   /api/audiobooks/preview                 preview cleaned chapters and listening estimate
    POST   /api/audiobooks/upload?filename=...     create from a raw uploaded file (PDF, DOCX, ...)
    POST   /api/audiobooks/<id>/retry              resume failed/pending chapters (idempotent while active)
    POST   /api/audiobooks/<id>/chapters/<idx>/retry  retry one failed chapter only
    PATCH  /api/audiobooks/<id>                    rename, edit chapter titles or save position
    DELETE /api/audiobooks/<id>                    delete book, files and cached downloads

Guests are blocked from /api/audiobooks by tutor_app._guest_path_allowed. There is
no audiobook usage quota or per-chapter character charge.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

import audiobooks
import cloud_speech
import job_service
import tenant

PRIORITY = 25

_ID_RE = re.compile(r"^[0-9]{1,12}$")
_BOOK_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})$")
_CHAPTER_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})/chapters/([0-9]{1,4})$")
_AUDIO_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})/chapters/([0-9]{1,4})/audio$")
_DOWNLOAD_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})/download$")
_RETRY_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})/retry$")
_CHAPTER_RETRY_RE = re.compile(r"^/api/audiobooks/([0-9]{1,12})/chapters/([0-9]{1,4})/retry$")
DEFAULT_UPLOAD_MAX_BYTES = 300 * 1024 * 1024


def _send(handler: Any, code: int, body: Any) -> None:
    try:
        handler._send(code, body)
    except TypeError:
        handler._send(code, body, "application/json")


def _err(handler: Any, code: int, message: Any, *, error_code: Optional[str] = None, **extra: Any) -> bool:
    body: Dict[str, Any] = {"ok": False, "error": str(message or "Something went wrong.")[:320]}
    if error_code:
        body["error_code"] = error_code
    body.update(extra)
    _send(handler, code, body)
    return True


def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _q1(q: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    return str(vals[0]).strip() if vals else default


def _header(handler: Any, name: str) -> str:
    headers = getattr(handler, "headers", None)
    if headers is None:
        return ""
    try:
        return str(headers.get(name) or "")
    except Exception:
        return ""


def _upload_max_bytes() -> int:
    raw = str(os.environ.get("ZIVO_AUDIOBOOK_UPLOAD_BYTES") or "").strip()
    try:
        val = int(raw) if raw else DEFAULT_UPLOAD_MAX_BYTES
    except (TypeError, ValueError):
        val = DEFAULT_UPLOAD_MAX_BYTES
    return max(1024 * 1024, min(val, 1024 * 1024 * 1024))


def tts_available() -> bool:
    try:
        return bool(cloud_speech.tts_available())
    except Exception:
        return False


def _resolve_capabilities() -> Dict[str, Any]:
    caps = audiobooks.capabilities()
    caps["available"] = tts_available()
    caps["upload_max_bytes"] = _upload_max_bytes()
    try:
        import tutor_app
        fn = getattr(tutor_app, "pi_audiobook_cleanup_available", None)
        caps["ai_cleanup_available"] = bool(fn()) if callable(fn) else False
    except Exception:
        caps["ai_cleanup_available"] = False
    return caps


def _capabilities() -> Dict[str, Any]:
    return _resolve_capabilities()


def _create_from_source(handler: Any, data: Dict[str, Any], source: Dict[str, Any], *, source_kind: str,
                        title_hint: str, source_ref: str = "") -> bool:
    """Validate mode/voice, build chapters, persist and enqueue the build job."""
    try:
        mode = audiobooks.normalize_mode(data.get("mode"))
        cleanup = audiobooks.normalize_cleanup(data.get("cleanup"), default="off")
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    language = str(data.get("language") or "en")
    voice = str(data.get("voice") or "")
    if not tts_available():
        return _err(handler, 503, "Audiobook narration is unavailable right now because speech synthesis is not configured on this server.",
                    error_code="tts_unavailable")
    try:
        built = audiobooks.build_chapters(source["text"], title_hint=title_hint)
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    meta = {
        "format": source.get("format") or "",
        "source_chars": len(str(source.get("text") or "")),
        "chapter_count": len(built.get("chapters") or []),
        "truncated": bool(source.get("truncated")),
        "cleanup": cleanup,
    }
    try:
        book = audiobooks.create_book(
            title=title_hint or built.get("title") or "Audiobook",
            source_kind=source_kind, source_ref=source_ref,
            source_label=source.get("label") or title_hint or "",
            mode=mode, language=language, voice=voice,
            chapters=built.get("chapters") or [], meta=meta,
        )
    except Exception as exc:
        print("[audiobooks] create failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not save that audiobook right now. Try again in a moment.")
    book_id = int(book.get("id") or 0)
    if book_id <= 0:
        return _err(handler, 503, "Could not save that audiobook right now. Try again in a moment.")
    job = None
    try:
        job = audiobooks.start_job_for_book(book_id)
    except Exception as exc:
        print("[audiobooks] job submit failed: %r" % (exc,), flush=True)
        try:
            audiobooks.update_book(book_id, status="failed", error="Could not start audiobook narration. Try Retry.")
        except Exception:
            pass
    fresh = audiobooks.get_book(book_id, include_chapters=True) or book
    if not job:
        _send(handler, 503, {"ok": False, "error": fresh.get("error") or "Audiobook queue is busy. Try again in a moment.",
                             "error_code": "queue_full", "book": fresh})
        return True
    _send(handler, 202, {"ok": True, "book": fresh, "job_id": str(job.get("id") or ""),
                         "status": fresh.get("status") or "queued"})
    return True


def _handle_create_json(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        return _err(handler, 400, "Audiobook payload must be an object.")
    kind = str(data.get("source_kind") or "").strip().lower()
    if not kind:
        kind = "document" if data.get("document_id") else "text"
    title = audiobooks.clean_inline(data.get("title") or "", 120)
    try:
        if kind == "document":
            src = audiobooks.source_from_document(data.get("document_id"))
            hint = title or audiobooks.title_from_filename(src.get("label") or "")
            return _create_from_source(handler, data, src, source_kind="document", title_hint=hint,
                                       source_ref=str(src.get("id") or ""))
        if kind == "text":
            src = audiobooks.source_from_text(data.get("text"), label=data.get("label") or title)
            return _create_from_source(handler, data, src, source_kind="text", title_hint=title)
    except LookupError as exc:
        return _err(handler, 404, str(exc))
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    except Exception as exc:
        print("[audiobooks] source load failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not read that source right now. Try again in a moment.")
    return _err(handler, 400, "Choose a source document or paste text to narrate.")


def _read_raw_body(handler: Any, n: int, max_bytes: int) -> bytes:
    remaining = n
    chunks: List[bytes] = []
    rfile = getattr(handler, "rfile", None)
    if rfile is None:
        raise ValueError("missing upload body")
    while remaining > 0:
        chunk = rfile.read(min(1024 * 1024, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    data = b"".join(chunks)
    if len(data) != n:
        raise ValueError("The upload was interrupted before the whole file arrived.")
    return data


def _handle_upload_raw(handler: Any, path: str) -> bool:
    if path != "/api/audiobooks/upload":
        return False
    q = _query(handler)
    filename = os.path.basename(str(_q1(q, "filename", "file")).replace("\\", "/"))[:200] or "file"
    q_mime = _q1(q, "mime", "")
    ctype = _header(handler, "Content-Type")
    mime = q_mime or ("" if ctype.lower().startswith("application/octet-stream") else ctype)
    try:
        n = int(_header(handler, "Content-Length") or "0")
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return _err(handler, 400, "That upload was empty.", error_code="empty_file")
    limit = _upload_max_bytes()
    if n > limit:
        try:
            handler.close_connection = True
        except Exception:
            pass
        return _err(handler, 413, "That file is too large (%d MB max for audiobooks)." % (limit // (1024 * 1024)),
                    error_code="too_large")
    if not tts_available():
        try:
            handler.close_connection = True
        except Exception:
            pass
        return _err(handler, 503, "Audiobook narration is unavailable right now because speech synthesis is not configured on this server.",
                    error_code="tts_unavailable")
    try:
        raw = _read_raw_body(handler, n, limit)
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    try:
        src = audiobooks.extract_source_text(filename, mime, raw)
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    src["label"] = filename
    title = audiobooks.clean_inline(_q1(q, "title", ""), 120) or audiobooks.title_from_filename(filename)
    data = {"mode": _q1(q, "mode", "verbatim"), "language": _q1(q, "language", "en"),
            "voice": _q1(q, "voice", ""), "cleanup": _q1(q, "cleanup", "off")}
    return _create_from_source(handler, data, src, source_kind="upload", title_hint=title)


def handle_post_raw(handler: Any, path: str) -> bool:
    return _handle_upload_raw(handler, path)


def _start_retry_job(handler: Any, book: Dict[str, Any]) -> bool:
    if not tts_available():
        return _err(handler, 503, "Audiobook narration is unavailable right now because speech synthesis is not configured on this server.",
                    error_code="tts_unavailable")
    job = None
    try:
        job = audiobooks.start_job_for_book(int(book["id"]))
    except Exception as exc:
        print("[audiobooks] retry submit failed: %r" % (exc,), flush=True)
        audiobooks.update_book(int(book["id"]), status="failed", error="Could not start audiobook narration. Try Retry.")
    fresh = audiobooks.get_book(int(book["id"]), include_chapters=True) or book
    if not job:
        _send(handler, 503, {"ok": False, "error": fresh.get("error") or "Audiobook queue is busy. Try again in a moment.",
                             "error_code": "queue_full", "book": fresh})
        return True
    _send(handler, 202, {"ok": True, "book": fresh, "job_id": str(job.get("id") or ""),
                         "status": fresh.get("status") or "queued"})
    return True


def _handle_retry(handler: Any, book_id: str) -> bool:
    try:
        existing = audiobooks.get_book(int(book_id), include_chapters=True)
    except Exception as exc:
        print("[audiobooks] retry lookup failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not retry that audiobook right now.")
    if not existing:
        return _err(handler, 404, "Audiobook not found.")
    if existing.get("status") == "ready":
        _send(handler, 200, {"ok": True, "book": existing, "status": "ready"})
        return True
    # Idempotent retry: an active build keeps running instead of spawning a duplicate.
    if existing.get("status") in ("queued", "preparing", "synthesizing") and existing.get("job_id"):
        try:
            current = job_service.get(tenant.current_schema(), str(existing["job_id"]))
        except Exception:
            current = None
        if current and str(current.get("status") or "") in ("pending", "running"):
            _send(handler, 202, {"ok": True, "book": existing, "job_id": str(existing.get("job_id") or ""),
                                 "status": existing.get("status") or "queued"})
            return True
    try:
        book = audiobooks.reset_for_retry(book_id)
    except Exception as exc:
        print("[audiobooks] retry failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not retry that audiobook right now.")
    if not book:
        return _err(handler, 404, "Audiobook not found.")
    if book.get("status") == "ready":
        _send(handler, 200, {"ok": True, "book": book, "status": "ready"})
        return True
    return _start_retry_job(handler, book)


def _handle_chapter_retry(handler: Any, book_id: str, idx: str) -> bool:
    try:
        existing = audiobooks.get_book(int(book_id), include_chapters=True)
    except Exception as exc:
        print("[audiobooks] chapter retry lookup failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not retry that chapter right now.")
    if not existing:
        return _err(handler, 404, "Audiobook not found.")
    chapter = None
    for ch in existing.get("chapters") or []:
        if int(ch.get("idx", -1)) == int(idx):
            chapter = ch
            break
    if not chapter:
        return _err(handler, 404, "Chapter not found.")
    if chapter.get("skipped"):
        return _err(handler, 400, "That section was skipped by AI clean-up and is not narrated.")
    if chapter.get("status") == "ready":
        _send(handler, 200, {"ok": True, "book": existing, "status": "ready"})
        return True
    if existing.get("status") in ("queued", "preparing", "synthesizing"):
        return _err(handler, 409, "Wait for the current narration to finish, then retry that chapter.",
                    error_code="busy")
    try:
        book = audiobooks.reset_chapter_for_retry(int(book_id), int(idx))
    except LookupError:
        return _err(handler, 404, "Chapter not found.")
    except Exception as exc:
        print("[audiobooks] chapter retry failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not retry that chapter right now.")
    if not book:
        return _err(handler, 404, "Audiobook not found.")
    return _start_retry_job(handler, book)


def _handle_preview_json(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        return _err(handler, 400, "Audiobook payload must be an object.")
    kind = str(data.get("source_kind") or "").strip().lower()
    if not kind:
        kind = "document" if data.get("document_id") else "text"
    title = audiobooks.clean_inline(data.get("title") or "", 120)
    try:
        cleanup = audiobooks.normalize_cleanup(data.get("cleanup"), default="off")
        if kind == "document":
            src = audiobooks.source_from_document(data.get("document_id"))
            hint = title or audiobooks.title_from_filename(src.get("label") or "")
        elif kind == "text":
            src = audiobooks.source_from_text(data.get("text"), label=data.get("label") or title)
            hint = title
        else:
            return _err(handler, 400, "Choose a document or paste text to preview chapters.")
    except LookupError as exc:
        return _err(handler, 404, str(exc))
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    try:
        built = audiobooks.build_chapters(src["text"], title_hint=hint)
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    chapters = [{
        "idx": c.get("idx"), "title": c.get("title"), "chars": c.get("chars"),
        "preview": (str(c.get("text") or "")[:180]).strip(),
    } for c in built.get("chapters") or []]
    _send(handler, 200, {
        "ok": True, "title": built.get("title") or hint or "Audiobook",
        "chapters": chapters, "chars": int(built.get("chars") or 0),
        "estimated_duration_sec": audiobooks.estimate_duration_sec(built.get("chars") or 0),
        "cleanup": cleanup, "truncated": bool(src.get("truncated")),
    })
    return True


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == "/api/audiobooks":
        return _handle_create_json(handler, data)
    if path == "/api/audiobooks/preview":
        return _handle_preview_json(handler, data)
    m = _CHAPTER_RETRY_RE.match(path or "")
    if m:
        return _handle_chapter_retry(handler, m.group(1), m.group(2))
    m = _RETRY_RE.match(path or "")
    if m:
        return _handle_retry(handler, m.group(1))
    return False


def handle_patch(handler: Any, path: str, data: Any) -> bool:
    m = _BOOK_RE.match(path or "")
    if not m:
        return False
    if not isinstance(data, dict):
        return _err(handler, 400, "Audiobook update must be an object.")
    book_id = int(m.group(1))
    try:
        existing = audiobooks.get_book(book_id, include_chapters=False)
    except Exception as exc:
        print("[audiobooks] lookup failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "History database unavailable.")
    if not existing:
        return _err(handler, 404, "Audiobook not found.")
    try:
        changed_meta = False
        if "title" in data:
            title = audiobooks.clean_inline(data.get("title"), 120)
            if not title:
                return _err(handler, 400, "Give the audiobook a title.")
            audiobooks.update_book(book_id, title=title)
            changed_meta = True
        if "author" in data:
            audiobooks.update_book(book_id, author=audiobooks.clean_inline(data.get("author"), 120))
            changed_meta = True
        if isinstance(data.get("chapter_titles"), dict):
            audiobooks.rename_chapters(book_id, data.get("chapter_titles"))
            changed_meta = True
        pos_fields = {}
        if "position_sec" in data:
            pos_fields["position_sec"] = data.get("position_sec")
        if "chapter_index" in data:
            try:
                ci = int(data.get("chapter_index") or 0)
            except (TypeError, ValueError):
                ci = 0
            total = int(existing.get("total_chapters") or 0)
            if total > 0:
                ci = max(0, min(ci, total - 1))
            pos_fields["chapter_index"] = ci
        if pos_fields:
            audiobooks.save_position(book_id, **pos_fields)
        if changed_meta:
            audiobooks.invalidate_downloads(book_id)
        fresh = audiobooks.get_book(book_id, include_chapters=True)
    except Exception as exc:
        print("[audiobooks] update failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not update that audiobook right now.")
    if not fresh:
        return _err(handler, 404, "Audiobook not found.")
    _send(handler, 200, {"ok": True, "book": fresh})
    return True


def handle_delete(handler: Any, path: str) -> bool:
    m = _BOOK_RE.match(path or "")
    if not m:
        return False
    book_id = int(m.group(1))
    try:
        deleted = audiobooks.delete_book(book_id)
    except Exception as exc:
        print("[audiobooks] delete failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not delete that audiobook right now.")
    if not deleted:
        return _err(handler, 404, "Audiobook not found.")
    _send(handler, 200, {"ok": True, "deleted": True, "id": book_id})
    return True


def _safe_download_name(name: str, fallback: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[^A-Za-z0-9._ -]+", "-", base).strip(" .-")
    return (base[:120] or fallback)


def _send_file_range(handler: Any, path: Any, ctype: str, *, filename: Optional[str] = None) -> None:
    """Send a file with single-range HTTP Range support (RFC 7233) and optional attachment name."""
    try:
        size = os.path.getsize(str(path))
    except OSError:
        _send(handler, 404, {"ok": False, "error": "Audio file not found."})
        return
    range_header = _header(handler, "Range").strip()
    start = 0
    end = size - 1 if size > 0 else 0
    status = 200
    m = re.match(r"^bytes=(\d*)-(\d*)$", range_header or "")
    if m and (m.group(1) or m.group(2)):
        try:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                suffix = int(m.group(2))
                start = max(0, size - suffix)
                end = size - 1
            if start > end or start >= size or start < 0:
                handler.send_response(416)
                handler.send_header("Content-Range", "bytes */%d" % size)
                handler.send_header("Content-Length", "0")
                handler.send_header("Accept-Ranges", "bytes")
                handler.end_headers()
                return
            end = min(end, size - 1)
            status = 206
        except Exception:
            start, end, status = 0, size - 1 if size > 0 else 0, 200
    length = max(0, end - start + 1) if size > 0 else 0
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(length))
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "private, max-age=0, no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            handler.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if filename:
            handler.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        handler.end_headers()
        if length <= 0:
            return
        with open(str(path), "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                remaining -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass


def handle_get(handler: Any, path: str) -> bool:
    p = path or ""
    q = _query(handler)
    if p == "/api/audiobooks":
        try:
            lim = int(_q1(q, "limit", "24") or "24")
        except ValueError:
            lim = 24
        try:
            books = audiobooks.list_books(lim)
        except Exception as exc:
            print("[audiobooks] list failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "History database unavailable.")
        _send(handler, 200, {"ok": True, "books": books, "capabilities": _capabilities()})
        return True
    if p == "/api/audiobooks/capabilities":
        _send(handler, 200, {"ok": True, **_capabilities()})
        return True
    m = _BOOK_RE.match(p)
    if m:
        try:
            book = audiobooks.get_book(int(m.group(1)), include_chapters=True)
        except Exception as exc:
            print("[audiobooks] get failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "History database unavailable.")
        if not book:
            return _err(handler, 404, "Audiobook not found.")
        _send(handler, 200, {"ok": True, "book": book})
        return True
    m = _CHAPTER_RE.match(p)
    if m:
        try:
            ch = audiobooks.get_chapter(int(m.group(1)), int(m.group(2)))
        except Exception as exc:
            print("[audiobooks] chapter get failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "History database unavailable.")
        if not ch:
            return _err(handler, 404, "Chapter not found.")
        _send(handler, 200, {"ok": True, "chapter": ch})
        return True
    m = _AUDIO_RE.match(p)
    if m:
        try:
            audio = audiobooks.get_chapter_audio(int(m.group(1)), int(m.group(2)))
        except Exception as exc:
            print("[audiobooks] chapter audio lookup failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "Audiobook storage is unavailable.")
        if not audio:
            return _err(handler, 404, "That chapter audio is not ready.")
        download = _q1(q, "download", "") in ("1", "true", "yes")
        filename = None
        if download:
            base = _safe_download_name("chapter-%02d-%s" % (int(audio.get("idx", 0)) + 1, audio.get("title") or ""),
                                       "chapter")
            filename = base + "." + str(audio.get("ext") or "mp3")
        _send_file_range(handler, audio["path"], audio["mime"], filename=filename)
        return True
    m = _DOWNLOAD_RE.match(p)
    if m:
        fmt = (_q1(q, "format", "m4b") or "m4b").lower()
        if fmt in ("m4b", "m4a", "audio"):
            fmt = "m4b"
        elif fmt in ("zip", "mp3"):
            fmt = "zip"
        else:
            return _err(handler, 400, "format must be m4b or zip")
        book_id = int(m.group(1))
        try:
            if fmt == "m4b":
                out_path = audiobooks.build_m4b(book_id)
                ctype = "audio/mp4"
            else:
                out_path = audiobooks.build_zip(book_id)
                ctype = "application/zip"
        except LookupError:
            return _err(handler, 404, "Audiobook not found.")
        except audiobooks.NotReadyError as exc:
            return _err(handler, 409, str(exc), error_code="not_ready")
        except audiobooks.AudioToolError as exc:
            return _err(handler, 503, str(exc), error_code="export_unavailable")
        except Exception as exc:
            print("[audiobooks] download build failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "Could not prepare that download right now.")
        try:
            book = audiobooks.get_book(book_id, include_chapters=False) or {}
        except Exception:
            book = {}
        base = _safe_download_name(book.get("title") or "audiobook", "audiobook")
        filename = base + (".m4b" if fmt == "m4b" else ".zip")
        _send_file_range(handler, out_path, ctype, filename=filename)
        return True
    return False
