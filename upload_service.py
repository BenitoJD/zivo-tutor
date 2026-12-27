"""Durable document upload extraction and persistence run on ETA CPU workers."""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Dict, Tuple

import file_ingest
import history_db

logger = logging.getLogger(__name__)

UPLOAD_EXTRACT_CHARS = 200000


def _store_attachment(filename: str, text: str, meta: Dict[str, Any], fmt: str, *,
                      doc_id: Any = None, sha256: str = "", bytes_len: int = 0,
                      truncated: bool = False) -> Dict[str, Any]:
    from tutor_app import store_attachment

    return store_attachment(
        filename,
        text,
        meta,
        fmt,
        doc_id=doc_id,
        sha256=sha256,
        bytes_len=bytes_len,
        truncated=truncated,
    )


def finish_upload_record(
    filename: Any,
    mime: Any,
    raw: bytes,
    *,
    t0: float | None = None,
    max_chars: int = UPLOAD_EXTRACT_CHARS,
) -> Tuple[int, Dict[str, Any]]:
    """Extract, dedupe and persist one uploaded document; returns (status, response body)."""
    started = time.time() if t0 is None else float(t0)
    clean_name = str(filename or "file")
    clean_mime = str(mime or "")
    payload = bytes(raw or b"")
    sha = hashlib.sha256(payload).hexdigest()
    existing = None
    try:
        existing = history_db.find_document_by_sha256(sha, include_text=True)
    except Exception as exc:
        logger.warning("[upload] document dedupe lookup unavailable: %r", exc)
    if existing:
        try:
            history_db.touch_documents([existing["id"]])
        except Exception:
            pass
        meta = existing.get("meta") if isinstance(existing.get("meta"), dict) else {}
        rec = _store_attachment(
            existing.get("filename") or clean_name,
            existing.get("text") or "",
            meta,
            existing.get("format") or meta.get("format") or "",
            doc_id=existing["id"],
            sha256=sha,
            bytes_len=existing.get("bytes") or len(payload),
            truncated=bool(existing.get("truncated")),
        )
        body_text = str(rec.get("text") or "")
        preview = body_text[:280] + ("…" if len(body_text) > 280 else "")
        logger.info(
            "[upload] deduped document %s id=%s chars=%d bytes=%d in %.2fs",
            clean_name, rec["id"], rec["chars"], len(payload), time.time() - started,
        )
        return 200, {
            "ok": True,
            "id": rec["id"],
            "document_id": existing["id"],
            "filename": rec["filename"],
            "chars": rec["chars"],
            "preview": preview,
            "truncated": bool(existing.get("truncated")),
            "format": rec["format"],
            "bytes": int(existing.get("bytes") or len(payload)),
            "pages": meta.get("pages"),
            "ocr_confidence": meta.get("ocr_confidence"),
            "deduped": True,
            "durable": True,
            "collection_id": existing.get("collection_id"),
        }

    extracted = file_ingest.extract_text(clean_name, clean_mime, payload, max_chars=max_chars)
    if not extracted.get("ok"):
        logger.info("[upload] rejected %s: %s", clean_name, extracted.get("error_code"))
        status = 413 if extracted.get("error_code") == "too_large" else 400
        return status, {
            "ok": False,
            "error": extracted.get("error") or "Could not read that file",
            "error_code": extracted.get("error_code"),
        }
    meta = extracted.get("meta") if isinstance(extracted.get("meta"), dict) else {}
    fmt = meta.get("format") or ""
    doc_row = None
    durable = False
    try:
        saved = history_db.save_document(
            clean_name,
            fmt,
            extracted.get("text") or "",
            sha256=sha,
            bytes_len=len(payload),
            mime=clean_mime,
            meta=meta,
            truncated=bool(extracted.get("truncated")),
        )
        doc_row = saved.get("document") if isinstance(saved, dict) else None
        durable = bool(doc_row and doc_row.get("id"))
    except Exception as exc:
        logger.warning("[upload] persistent document save failed: %r", exc)
        doc_row = None
    rec = _store_attachment(
        clean_name,
        extracted["text"],
        meta,
        fmt,
        doc_id=(doc_row or {}).get("id"),
        sha256=sha,
        bytes_len=len(payload),
        truncated=bool(extracted.get("truncated")),
    )
    preview = extracted["text"][:280] + ("…" if len(extracted["text"]) > 280 else "")
    doc_id = (doc_row or {}).get("id")
    logger.info(
        "[upload] session-file %s id=%s chars=%d truncated=%s bytes=%d in %.2fs",
        clean_name, rec["id"], rec["chars"], rec["truncated"], len(payload), time.time() - started,
    )
    return 200, {
        "ok": True,
        "id": rec["id"],
        "document_id": doc_id,
        "filename": clean_name,
        "chars": rec["chars"],
        "preview": preview,
        "truncated": rec["truncated"],
        "format": rec["format"],
        "bytes": len(payload),
        "pages": meta.get("pages"),
        "ocr_confidence": meta.get("ocr_confidence"),
        "deduped": False,
        "durable": durable,
        "collection_id": (doc_row or {}).get("collection_id"),
    }


def finish_upload_object(
    object_key: Any,
    filename: Any,
    mime: Any,
    *,
    cleanup: bool = True,
    max_chars: int = UPLOAD_EXTRACT_CHARS,
) -> Tuple[int, Dict[str, Any]]:
    """Download a staged upload object, finalize it, and optionally delete the object."""
    import object_store

    key = str(object_key or "").strip()
    if not key:
        raise ValueError("object_key is required")
    raw = object_store.get_bytes(key)
    if raw is None:
        raise RuntimeError("Uploaded object missing in store")
    try:
        return finish_upload_record(filename, mime, raw, max_chars=max_chars)
    finally:
        if cleanup:
            try:
                object_store.delete(key)
            except Exception:
                pass
