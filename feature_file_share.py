#!/usr/bin/env python3
"""Public feature routes for anonymous temporary file sharing.

Pre-auth routes (no sign-in or session required):
    GET  /file-share                                      redirect to the landing
    GET  /file-share/                                     public product landing
    GET  /file-share/app/                                 standalone uploader shell
    GET  /file-share/assets/<file>                        standalone product assets
    GET  /file-share/<token>                              recipient download page
    GET  /file-share/<token>/download/<file_id>           streamed file download
    GET  /api/public/file-share/<token>                   public share status JSON
    GET  /api/public/file-share/<token>/uploads/<job_id>  public ETA upload job status

    POST /api/public/file-share                           create a 2-hour share
    POST /api/public/file-share/<token>/files?filename=   raw streamed file upload
         &mime=...                                        (up to 1 GB total per share)

Raw uploads are staged under the share prefix and committed by the ETA IO worker
(`zivo.file_share.upload`). Files are stored in the tools object-storage bucket
(or ZIVO_FILE_SHARE_BUCKET) and deleted automatically when their 2-hour window ends.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import tempfile
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, quote, urlparse

import file_share
import file_share_surface

PRIORITY = 45

_UPLOAD_PATH_RE = re.compile(r"^/api/public/file-share/([^/]+)/files$")
_UPLOAD_STATUS_RE = re.compile(r"^/api/public/file-share/([^/]+)/uploads/([0-9a-fA-F-]{32,36})$")
_STATUS_PATH_RE = re.compile(r"^/api/public/file-share/([^/]+)$")
_SHARE_PAGE_RE = re.compile(r"^/file-share/([^/]+)$")
_DOWNLOAD_RE = re.compile(r"^/file-share/([^/]+)/download/([0-9a-f]{32})$")
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_MIN_TEMP_FREE_BYTES = 64 * 1024 * 1024


def _query(handler: Any) -> Dict[str, list]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query, keep_blank_values=True)
    except Exception:
        return {}


def _header(handler: Any, name: str, default: str = "") -> str:
    headers = getattr(handler, "headers", None)
    if headers is None:
        return default
    try:
        value = headers.get(name)
        if value is not None:
            return str(value)
    except Exception:
        pass
    return default


def _client_ip(handler: Any) -> str:
    fn = getattr(handler, "_client_ip_addr", None)
    if callable(fn):
        try:
            ip = str(fn() or "").strip()
            if ip:
                return ip[:80]
        except Exception:
            pass
    addr = getattr(handler, "client_address", None)
    try:
        if isinstance(addr, (tuple, list)) and addr:
            return str(addr[0])[:80]
        if addr:
            return str(addr)[:80]
    except Exception:
        pass
    return "unknown"


def _json(handler: Any, code: int, body: Dict[str, Any],
          extra: Optional[Dict[str, str]] = None) -> None:
    headers = dict(extra or {})
    headers.setdefault("X-Robots-Tag", file_share_surface.X_ROBOTS_TAG)
    try:
        handler._send(code, body, extra_headers=headers)
    except TypeError:
        handler._send(code, body)


def _public_html(handler: Any, code: int, body: str) -> None:
    raw = body.encode("utf-8")
    extra = {
        "X-Robots-Tag": file_share_surface.X_ROBOTS_TAG,
        "Content-Security-Policy": file_share_surface.PUBLIC_PAGE_CSP,
    }
    if code == 200 and hasattr(handler, "_send_web_bytes"):
        handler._send_web_bytes(
            raw, "text/html; charset=utf-8", cache="no-store",
            extra_headers=extra, frame_options="DENY",
        )
        return
    headers = dict(extra)
    headers["X-Frame-Options"] = "DENY"
    try:
        handler._send(code, raw, "text/html; charset=utf-8", extra_headers=headers)
    except TypeError:
        handler._send(code, raw, "text/html; charset=utf-8")


def _public_landing(handler: Any, body: str) -> None:
    """Send the indexable public landing without the noindex recipient headers."""
    raw = body.encode("utf-8")
    if hasattr(handler, "_send_web_bytes"):
        handler._send_web_bytes(raw, "text/html; charset=utf-8", cache="no-store", frame_options="DENY")
        return
    try:
        handler._send(200, raw, "text/html; charset=utf-8")
    except TypeError:
        handler._send(200, raw)


def _request_bases(handler: Any) -> tuple:
    try:
        import tutor_app
        port = None
        server = getattr(handler, "server", None)
        if server is not None and getattr(server, "server_address", None):
            port = server.server_address[1]
        return tutor_app._public_bases(getattr(handler, "headers", None), fallback_port=port)
    except Exception:
        return "http://localhost", "http://localhost/site"


def _redirect(handler: Any, location: str) -> None:
    fn = getattr(handler, "_redirect", None)
    if callable(fn):
        fn(location, 302)
        return
    handler.send_response(302)
    handler.send_header("Location", location)
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def _serve_asset(handler: Any, path: str) -> None:
    entry = file_share_surface.FILE_SHARE_ASSETS.get(path)
    if not entry:
        handler._send(404, {"ok": False, "error": "not found"})
        return
    rel, ctype = entry
    root = file_share_surface.ASSET_DIR.resolve()
    target = (file_share_surface.ASSET_DIR / rel).resolve()
    if root not in target.parents or not target.is_file():
        handler._send(404, {"ok": False, "error": "not found"})
        return
    fn = getattr(handler, "_serve_web_file", None)
    if callable(fn):
        fn(target, ctype, cache="no-cache")
        return
    raw = target.read_bytes()
    if hasattr(handler, "_send_web_bytes"):
        handler._send_web_bytes(raw, ctype, cache="no-cache")
    else:
        try:
            handler._send(200, raw, ctype)
        except TypeError:
            handler._send(200, raw)


def _rate_check(handler: Any, scope: str) -> bool:
    allowed, retry = file_share.allow_rate(scope, _client_ip(handler))
    if allowed:
        return True
    _json(handler, 429, {
        "ok": False,
        "error": "Too many requests. Please wait a moment and try again.",
        "retry_after": retry,
    }, {"Retry-After": str(max(1, int(retry)))})
    return False


def _close_unread(handler: Any, size: int) -> None:
    if size > 0:
        try:
            handler.close_connection = True
        except Exception:
            pass


def _submit_upload_job(*, share_hash: str, upload_id: str, filename: str, mime: str, size: int) -> Any:
    from eta.workflows.file_share_upload import submit_file_share_upload_job

    return submit_file_share_upload_job(
        share_hash=share_hash,
        upload_id=upload_id,
        filename=filename,
        mime=mime,
        size=size,
    )


def _content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r'[^A-Za-z0-9._() -]+', "_", ascii_name).strip(" ._")[:120] or "download"
    return 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_name, quote(filename, safe=""))


def _send_download(handler: Any, token: str, file_id: str) -> None:
    if not _rate_check(handler, "read"):
        return
    try:
        meta = file_share.get_file(token, file_id)
    except file_share.ShareExpired as exc:
        _json(handler, 410, {"ok": False, "error": str(exc), "error_code": "expired"})
        return
    except file_share.ShareNotFound as exc:
        _json(handler, 404, {"ok": False, "error": str(exc)})
        return
    except ValueError:
        _json(handler, 404, {"ok": False, "error": "File not found."})
        return
    except Exception:
        _json(handler, 503, {"ok": False, "error": "Could not load that file."})
        return
    storage_key = str(meta.get("storage_key") or "")
    try:
        exists = file_share.object_store.exists(storage_key, bucket=file_share.storage_bucket())
    except Exception:
        exists = False
    if not exists:
        _json(handler, 404, {"ok": False, "error": "File not found."})
        return
    name = meta["name"]
    mime = meta["mime"]
    size = int(meta["size"])
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", mime)
        handler.send_header("Content-Length", str(size))
        handler.send_header("Content-Disposition", _content_disposition(name))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("X-Robots-Tag", file_share_surface.X_ROBOTS_TAG)
        handler.send_header("Content-Security-Policy", "default-src 'none'")
        handler.end_headers()
        if getattr(handler, "_head_only", False):
            return
        wfile = getattr(handler, "wfile", None)
        for chunk in file_share.iter_file_chunks(token, meta):
            if not chunk:
                continue
            if wfile is not None:
                wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        # Headers are already sent here; close instead of trying to send a JSON 500.
        try:
            handler.close_connection = True
        except Exception:
            pass
        return


def _handle_upload_raw(handler: Any, token: str) -> bool:
    if not _rate_check(handler, "upload"):
        return True
    if not file_share.validate_token_format(token):
        _json(handler, 404, {"ok": False, "error": "This share link is not available."})
        return True
    q = _query(handler)
    filename = (q.get("filename") or ["file"])[0]
    mime = (q.get("mime") or [""])[0] or _header(handler, "Content-Type")
    raw_length = _header(handler, "Content-Length", "").strip()
    try:
        size = int(raw_length)
    except (TypeError, ValueError):
        _close_unread(handler, 1)
        _json(handler, 400, {"ok": False, "error": "A Content-Length header is required for file uploads."})
        return True
    if size < 0:
        _close_unread(handler, 1)
        _json(handler, 400, {"ok": False, "error": "Invalid Content-Length header."})
        return True
    try:
        file_share.validate_upload(token, size)
    except file_share.ShareExpired as exc:
        _close_unread(handler, size)
        _json(handler, 410, {"ok": False, "error": str(exc), "error_code": "expired"})
        return True
    except file_share.ShareNotFound as exc:
        _close_unread(handler, size)
        _json(handler, 404, {"ok": False, "error": str(exc)})
        return True
    except file_share.ShareTooLarge as exc:
        _close_unread(handler, size)
        _json(handler, 413, {
            "ok": False,
            "error": str(exc),
            "error_code": "too_large",
            "remaining_bytes": exc.remaining,
            "max_total_bytes": file_share.MAX_TOTAL_BYTES,
        })
        return True
    except ValueError as exc:
        _close_unread(handler, size)
        _json(handler, 400, {"ok": False, "error": str(exc)})
        return True
    except Exception:
        _close_unread(handler, size)
        _json(handler, 503, {"ok": False, "error": "File sharing is unavailable right now."})
        return True
    try:
        free = shutil.disk_usage(tempfile.gettempdir()).free
        if size > 0 and free < size + _MIN_TEMP_FREE_BYTES:
            _close_unread(handler, size)
            _json(handler, 507, {
                "ok": False,
                "error": "Not enough temporary disk space on the server for that file right now. Try again shortly.",
                "error_code": "insufficient_space",
            })
            return True
    except OSError:
        pass

    fd, tmp_path = tempfile.mkstemp(prefix="zivo-fileshare-", suffix=".bin")
    try:
        total = 0
        with os.fdopen(fd, "wb") as fh:
            remaining = size
            reader = getattr(handler, "rfile", None)
            if reader is None and remaining > 0:
                raise RuntimeError("Upload stream unavailable")
            while remaining > 0:
                chunk = reader.read(min(_UPLOAD_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
                remaining -= len(chunk)
        if total != size:
            _close_unread(handler, 1)
            _json(handler, 400, {"ok": False, "error": "Upload was interrupted before the whole file arrived."})
            return True
        share_hash = file_share.token_hash(token)
        upload_id = secrets.token_hex(16)
        try:
            file_share.stage_upload_file(share_hash, upload_id, tmp_path, mime)
        except Exception as exc:
            print("[file-share] staging failed: %r" % (exc,), flush=True)
            _json(handler, 503, {"ok": False, "error": "Could not store that file right now."})
            return True
        try:
            job = _submit_upload_job(
                share_hash=share_hash,
                upload_id=upload_id,
                filename=filename,
                mime=mime,
                size=size,
            )
        except Exception as exc:
            file_share.discard_staged_upload(share_hash, upload_id)
            print("[file-share] upload job submit failed: %r" % (exc,), flush=True)
            _json(handler, 503, {"ok": False, "error": "Could not queue that upload right now. Please try again."})
            return True
        _json(handler, 202, {
            "ok": True,
            "queued": True,
            "status": "queued",
            "job_id": str(getattr(job, "id", "")),
            "upload_id": upload_id,
            "file_id": upload_id,
            "filename": file_share.clean_filename(filename),
            "size": size,
            "mime": file_share.clean_mime(mime),
        })
        return True
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _handle_upload_status(handler: Any, token: str, job_id: str) -> None:
    if not _rate_check(handler, "read"):
        return
    if not file_share.validate_token_format(token):
        _json(handler, 404, {"ok": False, "error": "This upload is not available."})
        return
    try:
        from eta.submit import get_job
    except Exception:
        _json(handler, 503, {"ok": False, "error": "Upload status is unavailable right now."})
        return
    try:
        job = get_job(job_id, schema_name="public")
    except (TypeError, ValueError):
        _json(handler, 404, {"ok": False, "error": "This upload is not available."})
        return
    except Exception:
        _json(handler, 503, {"ok": False, "error": "Upload status is unavailable right now."})
        return
    payload = job.payload if (job is not None and isinstance(job.payload, dict)) else {}
    if (
        job is None
        or job.name != "zivo.file_share.upload"
        or payload.get("share_hash") != file_share.token_hash(token)
    ):
        _json(handler, 404, {"ok": False, "error": "This upload is not available."})
        return
    status = job.status.value
    if status in ("queued", "running"):
        _json(handler, 202, {
            "ok": True,
            "status": status,
            "job_id": str(job.id),
            "progress": int(job.progress or 0),
            "stage": str(job.stage or ""),
        })
        return
    if status == "succeeded":
        result = dict(job.result or {})
        file_meta = dict(result.get("file") or {}) if isinstance(result.get("file"), dict) else {}
        if file_meta.get("id") and file_meta.get("name"):
            file_meta["download_url"] = "/file-share/%s/download/%s" % (token, file_meta["id"])
            result["file"] = file_meta
        body = {"ok": True, "status": "succeeded", "job_id": str(job.id)}
        body.update(result)
        _json(handler, 200, body)
        return
    if status == "cancelled":
        _json(handler, 200, {
            "ok": False,
            "status": "cancelled",
            "job_id": str(job.id),
            "error": "Upload was cancelled.",
            "error_code": "cancelled",
        })
        return
    error = str(job.error or "Upload failed. Please try again.").strip()[:300]
    body_err: Dict[str, Any] = {
        "ok": False,
        "status": "failed",
        "job_id": str(job.id),
        "error": error or "Upload failed. Please try again.",
    }
    if "expired" in error.lower():
        body_err["error_code"] = "expired"
    elif "1 GB limit" in error or "too large" in error.lower():
        body_err["error_code"] = "too_large"
    _json(handler, 200, body_err)


def handle_public_post(handler: Any, path: str, data: Any) -> bool:
    if str(path or "") != "/api/public/file-share":
        return False
    if not _rate_check(handler, "create"):
        return True
    try:
        share = file_share.create_share()
    except Exception as exc:
        print("[file-share] create failed: %r" % (exc,), flush=True)
        _json(handler, 503, {"ok": False, "error": "File sharing is unavailable right now."})
        return True
    _json(handler, 200, {"ok": True, "share": share})
    return True


def handle_pre_auth_post(handler: Any, path: str) -> bool:
    m = _UPLOAD_PATH_RE.fullmatch(str(path or ""))
    if not m:
        return False
    return _handle_upload_raw(handler, m.group(1))


def handle_pre_auth_get(handler: Any, path: str) -> bool:
    p = str(path or "")
    if p == "/file-share":
        _redirect(handler, "/file-share/")
        return True
    if p == "/file-share/app":
        _redirect(handler, "/file-share/app/")
        return True
    if p == "/file-share/":
        if not _rate_check(handler, "read"):
            return True
        app_base, site_base = _request_bases(handler)
        _public_landing(handler, file_share_surface.render_landing(
            app_base=app_base, site_base=site_base))
        return True
    if p == "/file-share/app/":
        if not _rate_check(handler, "read"):
            return True
        app_base, site_base = _request_bases(handler)
        _public_html(handler, 200, file_share_surface.render_app(
            app_base=app_base, site_base=site_base))
        return True
    if p.startswith("/file-share/assets/"):
        _serve_asset(handler, p)
        return True
    m_dl = _DOWNLOAD_RE.fullmatch(p)
    if m_dl:
        _send_download(handler, m_dl.group(1), m_dl.group(2))
        return True
    m_upload_status = _UPLOAD_STATUS_RE.fullmatch(p)
    if m_upload_status:
        _handle_upload_status(handler, m_upload_status.group(1), m_upload_status.group(2))
        return True
    m_page = _SHARE_PAGE_RE.fullmatch(p)
    if m_page and m_page.group(1) not in ("assets", "app"):
        token = m_page.group(1)
        if not _rate_check(handler, "read"):
            return True
        if not file_share.validate_token_format(token):
            _public_html(handler, 404, file_share_surface.render_error_page(
                "Link not found", "This link is invalid or no longer available.", code="Not found"))
            return True
        try:
            share = file_share.get_share(token)
        except file_share.ShareExpired:
            _public_html(handler, 410, file_share_surface.render_error_page(
                "Link expired",
                "This share link has expired. Its files were deleted automatically after 2 hours.",
                code="Expired",
            ))
            return True
        except file_share.ShareNotFound:
            _public_html(handler, 404, file_share_surface.render_error_page(
                "Link not found", "This link is invalid or no longer available.", code="Not found"))
            return True
        except Exception:
            _public_html(handler, 503, file_share_surface.render_error_page(
                "Temporarily unavailable", "File sharing is unavailable right now. Please try again shortly.",
                code="Unavailable"))
            return True
        _public_html(handler, 200, file_share_surface.render_share_page(token, share))
        return True
    m_status = _STATUS_PATH_RE.fullmatch(p)
    if m_status:
        token = m_status.group(1)
        if not _rate_check(handler, "read"):
            return True
        try:
            share = file_share.share_status(token)
        except file_share.ShareExpired as exc:
            _json(handler, 410, {"ok": False, "error": str(exc), "error_code": "expired"})
            return True
        except file_share.ShareNotFound as exc:
            _json(handler, 404, {"ok": False, "error": str(exc)})
            return True
        except ValueError as exc:
            _json(handler, 404, {"ok": False, "error": str(exc)})
            return True
        except Exception:
            _json(handler, 503, {"ok": False, "error": "File sharing is unavailable right now."})
            return True
        _json(handler, 200, {"ok": True, "share": share})
        return True
    return False
