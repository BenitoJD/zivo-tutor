#!/usr/bin/env python3
"""Source ingestion helpers for Zivo: URL canonicalization, fetching, dedupe, rate limits and citations.

Routes live in ``feature_sources.py``. This module stays importable without a
running server so unit tests can exercise canonicalization, rate limits, URL
ingestion and citation persistence directly.
"""
from __future__ import annotations

import hashlib
import ipaddress
import math
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import doc_retrieval
import history_db
import lecture_ingest
import tenant
import web_research

MAX_URL_LEN = 2000
DOC_TEXT_LIMIT = 380_000
DEFAULT_IMPORTS_PER_HOUR = 20
DEFAULT_CONCURRENT_FETCHES = 2
WINDOW_SECONDS = 3600.0
MAX_FOCUS_CHARS = 300

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]+")

# Query parameters that never change the content of a page.
_TRACKING_EXACT = {
    "gclid", "gclsrc", "dclid", "fbclid", "msclkid", "twclid", "yclid", "srsltid",
    "mc_cid", "mc_eid", "mkt_tok", "_hsenc", "_hsmi", "_ga", "_gl", "igshid",
    "si", "ref", "ref_src", "ref_url", "referrer", "source", "spm", "scm",
    "fb_action_ids", "fb_action_types", "fb_ref", "fb_source", "share", "share_id",
    "wt.mc_id", "vero_id", "oly_enc_id", "oly_anon_id", "trk", "trkcampaign",
}

_YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com",
}


# ---------------------------------------------------------------------------
# URL canonicalization and YouTube detection
# ---------------------------------------------------------------------------

def _is_tracking_param(key: str) -> bool:
    low = str(key or "").strip().lower()
    if not low:
        return False
    return low.startswith("utm_") or low.startswith("utm-") or low in _TRACKING_EXACT


def canonicalize_url(value: Any) -> str:
    """Return a stable canonical http(s) URL or raise ValueError.

    Lowercases the host, drops default ports, fragments, trailing slashes, ``www.``
    and tracking query parameters, sorts remaining query parameters, and maps
    YouTube variants to the canonical watch URL. Private and local hosts are
    rejected before any network fetch.
    """
    if not isinstance(value, str):
        raise ValueError("url must be a string")
    raw = value.strip()
    if not raw:
        raise ValueError("Paste a link first.")
    if len(raw) > MAX_URL_LEN:
        raise ValueError("That link is too long.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("That link contains control characters.")
    if not re.match(r"^https?://", raw, re.I):
        raise ValueError("Only http and https links are supported.")
    try:
        parts = urlsplit(raw)
    except Exception:
        raise ValueError("That does not look like a valid link.")
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Only http and https links are supported.")
    if parts.username or parts.password:
        raise ValueError("Links with credentials are not allowed.")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("That link is missing a website address.")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except Exception:
        raise ValueError("That link has an invalid host name.")
    try:
        port = parts.port
    except Exception:
        raise ValueError("That link has an invalid port.")
    bare_host = host.strip("[]")
    if bare_host in ("localhost", "localhost.localdomain") or bare_host.endswith(".local") or bare_host.endswith(".internal"):
        raise ValueError("Local addresses are not allowed.")
    try:
        ip = ipaddress.ip_address(bare_host)
    except ValueError:
        ip = None
    if ip is not None:
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified or not ip.is_global):
            raise ValueError("Private or local network addresses are not allowed.")
    elif not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*", host):
        raise ValueError("That link has an invalid host name.")
    yt_host = host[4:] if host.startswith("www.") else host
    if yt_host in _YOUTUBE_HOSTS:
        try:
            _vid, watch = lecture_ingest.parse_youtube_url(raw)
            return watch
        except ValueError:
            pass
    if host.startswith("www.") and "." in host[4:]:
        host = host[4:]
    port_part = ""
    if port is not None and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        port_part = ":%d" % port
    netloc = host + port_part
    path = parts.path or ""
    if path:
        path = re.sub(r"/{2,}", "/", path)
        path = "" if path == "/" else path.rstrip("/")
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking_param(k)]
    query = urlencode(kept)
    return urlunsplit((scheme, netloc, path, query, ""))


def youtube_video_id(url: Any) -> Optional[str]:
    """Return the 11-character video id when the URL is a YouTube video link."""
    try:
        canonical = canonicalize_url(url)
        parts = urlsplit(canonical)
        host = (parts.hostname or "").lower()
        if host not in _YOUTUBE_HOSTS:
            return None
        vid, _watch = lecture_ingest.parse_youtube_url(canonical)
        return vid
    except Exception:
        return None


def is_youtube_url(url: Any) -> bool:
    return youtube_video_id(url) is not None


# ---------------------------------------------------------------------------
# Focus helper for studio sources
# ---------------------------------------------------------------------------

def sanitize_focus(value: Any) -> str:
    """Clean an optional focus string (<= 300 characters, no long dashes/control chars)."""
    if not isinstance(value, str):
        return ""
    s = _CONTROL_RE.sub("", value)
    s = _LONG_DASH_RE.sub("-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:MAX_FOCUS_CHARS].strip()


def apply_focus(text: Any, focus: Any = "", budget_chars: int = 48000) -> str:
    """Focus-ranked excerpt wrapper around doc_retrieval.focus_excerpt."""
    try:
        budget = max(500, int(budget_chars or 48000))
    except (TypeError, ValueError):
        budget = 48000
    return doc_retrieval.focus_excerpt(str(text or ""), sanitize_focus(focus), budget)


# ---------------------------------------------------------------------------
# Per-tenant URL import rate limits (in-memory, shared by all tenants)
# ---------------------------------------------------------------------------

class RateLimitError(Exception):
    def __init__(self, message: str, retry_after: int = 60, reason: str = "rate"):
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))
        self.reason = reason


_RATE_LOCK = threading.Lock()
_URL_RATE: Dict[str, Dict[str, Any]] = {}


def _env_positive_int(name: str, default: int, lo: int = 1, hi: int = 100000) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


def url_import_limits() -> Tuple[int, int]:
    per_hour = _env_positive_int("ZIVO_URL_IMPORT_PER_HOUR", DEFAULT_IMPORTS_PER_HOUR, 1, 100000)
    concurrent = _env_positive_int("ZIVO_URL_IMPORT_CONCURRENT", DEFAULT_CONCURRENT_FETCHES, 1, 256)
    return per_hour, concurrent


def reset_url_rate_limits() -> None:
    with _RATE_LOCK:
        _URL_RATE.clear()


def url_rate_snapshot(tenant_key: Optional[str] = None) -> Dict[str, Any]:
    key = tenant_key or tenant.current_schema()
    with _RATE_LOCK:
        st = _URL_RATE.get(key) or {}
        return {"tenant": key, "active": int(st.get("active") or 0), "hits": len(st.get("hits") or [])}


@contextmanager
def url_import_slot(tenant_key: Optional[str] = None, *, now: Optional[float] = None):
    """Reserve one URL import slot: enforces hourly count and concurrent fetch cap."""
    key = tenant_key or tenant.current_schema()
    per_hour, concurrent = url_import_limits()
    now_t = time.monotonic() if now is None else float(now)
    with _RATE_LOCK:
        st = _URL_RATE.get(key)
        if st is None:
            st = {"hits": deque(), "active": 0}
            _URL_RATE[key] = st
        hits = st["hits"]
        while hits and (now_t - hits[0]) >= WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= per_hour:
            oldest = hits[0] if hits else now_t
            retry = WINDOW_SECONDS - (now_t - oldest) if hits else WINDOW_SECONDS
            raise RateLimitError(
                "You have imported %d links in the last hour. Try again later." % per_hour,
                retry_after=math.ceil(max(1.0, retry)),
                reason="hourly",
            )
        if int(st.get("active") or 0) >= concurrent:
            raise RateLimitError(
                "Another link import is already running. Wait for it to finish and try again.",
                retry_after=3,
                reason="concurrent",
            )
        hits.append(now_t)
        st["active"] = int(st.get("active") or 0) + 1
    try:
        yield
    finally:
        with _RATE_LOCK:
            cur = _URL_RATE.get(key)
            if cur is not None:
                cur["active"] = max(0, int(cur.get("active") or 0) - 1)
                if cur["active"] <= 0 and not cur["hits"]:
                    _URL_RATE.pop(key, None)


# ---------------------------------------------------------------------------
# Fetch orchestration
# ---------------------------------------------------------------------------

def _safe_text(value: Any) -> str:
    s = str(value or "")
    s = _LONG_DASH_RE.sub("-", s)
    return s.strip()


def _is_youtube_canonical(canonical: str) -> bool:
    try:
        parts = urlsplit(canonical)
    except Exception:
        return False
    host = (parts.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return False
    try:
        lecture_ingest.parse_youtube_url(canonical)
        return True
    except Exception:
        return False


def fetch_ingest_source(url: Any) -> Dict[str, Any]:
    """Fetch one canonical URL into clean text: timed YouTube transcript or web page."""
    try:
        canonical = canonicalize_url(url)
    except ValueError as exc:
        return {"ok": False, "kind": "web", "url": str(url or "")[:300], "final_url": "", "status": 400,
                "error": str(exc)[:300]}
    if _is_youtube_canonical(canonical):
        return _fetch_lecture_source(canonical)
    return _fetch_web_source(canonical)


def _fetch_lecture_source(canonical: str) -> Dict[str, Any]:
    try:
        web_research.validate_public_url(canonical)
    except Exception as exc:
        return {"ok": False, "kind": "lecture", "url": canonical, "final_url": canonical, "status": 400,
                "error": "That link is not allowed: " + str(exc)[:200]}
    try:
        transcript = lecture_ingest.fetch_timed_youtube_transcript(canonical)
    except lecture_ingest.TranscriptError as exc:
        return {"ok": False, "kind": "lecture", "url": canonical, "final_url": canonical, "status": 422,
                "error": str(exc)[:300]}
    except ValueError as exc:
        return {"ok": False, "kind": "lecture", "url": canonical, "final_url": canonical, "status": 400,
                "error": str(exc)[:300]}
    except Exception as exc:
        return {"ok": False, "kind": "lecture", "url": canonical, "final_url": canonical, "status": 502,
                "error": "Could not read that YouTube video: " + str(exc)[:240]}
    text = _safe_text(transcript.get("text") or "")
    if len(text) < 20:
        return {"ok": False, "kind": "lecture", "url": canonical, "final_url": canonical, "status": 422,
                "error": "That video transcript had too little text to save."}
    final_url = str(transcript.get("url") or canonical)
    try:
        final_canonical = canonicalize_url(final_url)
    except ValueError:
        final_canonical = canonical
    title = _safe_text(transcript.get("title") or "YouTube lecture")[:200] or "YouTube lecture"
    meta = {
        "source": "lecture",
        "kind": "lecture",
        "title": title,
        "site": "youtube.com",
        "video_id": str(transcript.get("video_id") or ""),
        "author": _safe_text(transcript.get("author") or "")[:160],
        "duration_sec": int(transcript.get("duration_sec") or 0),
        "language": str(transcript.get("language") or "en")[:40],
        "automatic": bool(transcript.get("automatic")),
        "timed": bool(transcript.get("timed", True)),
        "cues": int(transcript.get("cues") or 0),
        "caption_format": str(transcript.get("format") or "")[:24],
        "truncated": bool(transcript.get("truncated")),
        "url": final_canonical,
        "canonical_url": final_canonical,
        "requested_url": canonical,
    }
    return {
        "ok": True,
        "kind": "lecture",
        "url": canonical,
        "final_url": final_canonical,
        "title": title,
        "site": "youtube.com",
        "text": text,
        "meta": meta,
        "status": 200,
    }


def _fetch_web_source(canonical: str) -> Dict[str, Any]:
    try:
        web_research.validate_public_url(canonical)
    except Exception as exc:
        return {"ok": False, "kind": "web", "url": canonical, "final_url": canonical, "status": 400,
                "error": "That link is not allowed: " + str(exc)[:200]}
    try:
        result = web_research.fetch_url(canonical, max_chars=190000)
    except Exception as exc:
        return {"ok": False, "kind": "web", "url": canonical, "final_url": canonical, "status": 502,
                "error": "Could not fetch that page: " + str(exc)[:220]}
    if not isinstance(result, dict) or not result.get("ok"):
        res = result if isinstance(result, dict) else {}
        err = _safe_text(res.get("error") or "Could not fetch that page.")[:300]
        low = err.lower()
        if ("too little readable text" in low or "no readable" in low or "unsupported content type" in low
                or "no usable text" in low):
            status = 422
        elif "unsafe url" in low or "not allowed" in low:
            status = 400
        else:
            status = 502
        return {"ok": False, "kind": "web", "url": canonical,
                "final_url": str(res.get("final_url") or canonical), "status": status,
                "upstream_status": res.get("status"), "error": err}
    final_raw = str(result.get("final_url") or canonical)
    try:
        final_canonical = canonicalize_url(final_raw)
    except ValueError:
        final_canonical = canonical
    text = _safe_text(result.get("text") or "")
    if len(text) < 20:
        return {"ok": False, "kind": "web", "url": canonical, "final_url": final_canonical, "status": 422,
                "error": "That page had too little readable text to save."}
    title = _safe_text(result.get("title") or "")[:200]
    site = _safe_text(result.get("site") or "")[:160] or (urlsplit(final_canonical).hostname or "")
    meta = {
        "source": "web",
        "kind": "web",
        "title": title,
        "site": site,
        "published": _safe_text(result.get("published") or "")[:120],
        "fetch_format": str(result.get("format") or "html")[:24],
        "url": final_canonical,
        "canonical_url": final_canonical,
        "requested_url": canonical,
    }
    return {
        "ok": True,
        "kind": "web",
        "url": canonical,
        "final_url": final_canonical,
        "title": title or site or final_canonical,
        "site": site,
        "text": text,
        "meta": meta,
        "status": 200,
    }


# ---------------------------------------------------------------------------
# Document persistence and dedupe
# ---------------------------------------------------------------------------

def _document_row(doc_id: str) -> Optional[Dict[str, Any]]:
    with history_db._connect() as conn:
        row = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d "
            "LEFT JOIN document_collections c ON c.id = d.collection_id WHERE d.id = %s",
            (str(doc_id or ""),),
        ).fetchone()
    return dict(row) if row else None


def _document_public(row: Optional[Dict[str, Any]], *, include_text: bool = True) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    pub = history_db._document_public(row, include_text=include_text) or {}
    pub["canonical_url"] = str(row.get("canonical_url") or "")
    pub["url"] = str(row.get("url") or "")
    pub["source"] = str(row.get("source") or "upload")
    return pub


def find_document_by_canonical_url(canonical_url: Any, *, include_text: bool = True) -> Optional[Dict[str, Any]]:
    canonical = str(canonical_url or "").strip()
    if not canonical:
        return None
    with history_db._connect() as conn:
        row = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d "
            "LEFT JOIN document_collections c ON c.id = d.collection_id WHERE d.canonical_url = %s",
            (canonical,),
        ).fetchone()
    return _document_public(dict(row), include_text=include_text) if row else None


def _collection_exists(collection_id: Any) -> int:
    try:
        cid = int(collection_id)
    except (TypeError, ValueError):
        raise ValueError("collection_id must be an integer")
    if isinstance(collection_id, bool) or cid <= 0:
        raise ValueError("collection_id must be positive")
    with history_db._connect() as conn:
        row = conn.execute("SELECT id FROM document_collections WHERE id = %s", (cid,)).fetchone()
    if not row:
        raise ValueError("collection not found")
    return cid


def _source_filename(src: Dict[str, Any]) -> str:
    title = _safe_text(src.get("title") or "")
    title = re.sub(r"\s+", " ", title).strip(" .")
    if not title:
        title = _safe_text(src.get("site") or "") or "Source"
    base = title[:170].strip(" .") or "Source"
    return base + ".txt"


def _annotate_sha_match(doc_id: str, canonical: str, final_url: str) -> None:
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE documents SET canonical_url = CASE WHEN canonical_url = '' THEN %s ELSE canonical_url END, "
                    "url = CASE WHEN url = '' THEN %s ELSE url END, last_used_at = now(), use_count = use_count + 1 "
                    "WHERE id = %s",
                    (canonical, final_url, doc_id),
                )
    except Exception:
        # Another row may already own this canonical URL; the existing row still dedupes by hash.
        try:
            with history_db._connect() as conn:
                conn.execute(
                    "UPDATE documents SET last_used_at = now(), use_count = use_count + 1 WHERE id = %s",
                    (doc_id,),
                )
        except Exception:
            pass


def _touch_doc(doc_id: str) -> Optional[Dict[str, Any]]:
    try:
        history_db.touch_documents([doc_id])
    except Exception:
        pass
    return _document_row(doc_id)


def _is_unique_violation(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    if "unique" in name:
        return True
    try:
        import psycopg
        return isinstance(exc, psycopg.errors.UniqueViolation)
    except Exception:
        return "unique" in str(exc).lower()


def _set_document_url(doc_id: str, canonical_url: str, url: str, source: str) -> Dict[str, Any]:
    with history_db._connect() as conn:
        conn.execute(
            "UPDATE documents SET canonical_url = %s, url = %s, source = %s WHERE id = %s",
            (canonical_url, url, source, doc_id),
        )
        row = conn.execute(
            "SELECT d.*, c.name AS collection_name FROM documents d "
            "LEFT JOIN document_collections c ON c.id = d.collection_id WHERE d.id = %s",
            (doc_id,),
        ).fetchone()
    return dict(row) if row else {}


def ingest_url_document(url: Any, collection_id: Optional[Any] = None) -> Dict[str, Any]:
    """Fetch a URL or YouTube link and store it on the tenant's source shelf.

    Returns ``{"ok": True, "document", "deduped", "created"}`` on success, or
    ``{"ok": False, "error", "status"}`` for validation/fetch failures. Raises
    ``RateLimitError`` when the per-tenant hourly or concurrent limits are hit.
    """
    canonical = canonicalize_url(url)
    cid: Optional[int] = None
    if collection_id is not None and str(collection_id).strip() != "":
        cid = _collection_exists(collection_id)
    existing = find_document_by_canonical_url(canonical, include_text=True)
    if existing:
        row = _touch_doc(existing["id"])
        return {"ok": True, "document": _document_public(row) if row else existing,
                "deduped": True, "created": False}
    with url_import_slot():
        src = fetch_ingest_source(canonical)
        if not src.get("ok"):
            return {
                "ok": False,
                "error": str(src.get("error") or "Could not read that link.")[:300],
                "status": int(src.get("status") or 502),
                "upstream_status": src.get("upstream_status"),
                "kind": src.get("kind") or "web",
            }
        kind = str(src.get("kind") or "web")
        final_url = str(src.get("final_url") or canonical)
        try:
            final_canonical = canonicalize_url(final_url)
        except ValueError:
            final_canonical = canonical
        if final_canonical and final_canonical != canonical:
            existing = find_document_by_canonical_url(final_canonical, include_text=True)
            if existing:
                row = _touch_doc(existing["id"])
                return {"ok": True, "document": _document_public(row) if row else existing,
                        "deduped": True, "created": False}
        text = _safe_text(src.get("text") or "")
        if not text:
            return {"ok": False, "error": "That link had no readable text to save.", "status": 422}
        meta = dict(src.get("meta") if isinstance(src.get("meta"), dict) else {})
        text_truncated = False
        if len(text) > DOC_TEXT_LIMIT:
            text = text[:DOC_TEXT_LIMIT].rstrip()
            text_truncated = True
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        try:
            existing_sha = history_db.find_document_by_sha256(digest, include_text=False)
        except Exception:
            existing_sha = None
        if existing_sha and existing_sha.get("id"):
            _annotate_sha_match(existing_sha["id"], final_canonical or canonical, final_url)
            row = _document_row(existing_sha["id"])
            return {"ok": True, "document": _document_public(row) if row else existing_sha,
                    "deduped": True, "created": False}
        meta.update({
            "source": kind,
            "kind": kind,
            "url": final_url,
            "canonical_url": final_canonical or canonical,
            "title": str(src.get("title") or "")[:200],
            "site": str(src.get("site") or "")[:160],
            "text_truncated": text_truncated,
        })
        truncated_flag = bool(meta.get("truncated")) or text_truncated
        filename = _source_filename(src)
        try:
            saved = history_db.save_document(
                filename, "txt", text, sha256=digest, bytes_len=len(text.encode("utf-8")),
                mime="text/plain", meta=meta, truncated=truncated_flag,
                collection_id=cid, source=kind,
            )
        except Exception as exc:
            if _is_unique_violation(exc):
                row = None
                existing = find_document_by_canonical_url(final_canonical or canonical, include_text=False)
                if existing:
                    row = _document_row(existing["id"])
                if row is None:
                    existing_sha = history_db.find_document_by_sha256(digest, include_text=False)
                    if existing_sha:
                        row = _document_row(existing_sha["id"])
                if row is not None:
                    return {"ok": True, "document": _document_public(row), "deduped": True, "created": False}
            raise
        saved_doc = saved.get("document") if isinstance(saved, dict) else None
        doc_id = str((saved_doc or {}).get("id") or "")
        if not doc_id:
            return {"ok": False, "error": "Could not store that source document.", "status": 503}
        try:
            row = _set_document_url(doc_id, final_canonical or canonical, final_url, kind)
        except Exception as exc:
            if _is_unique_violation(exc):
                winner = find_document_by_canonical_url(final_canonical or canonical, include_text=True)
                try:
                    with history_db._connect() as conn:
                        conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
                except Exception:
                    pass
                if winner:
                    return {"ok": True, "document": winner, "deduped": True, "created": False}
            raise
        return {"ok": True, "document": _document_public(row) if row else saved_doc,
                "deduped": False, "created": True}


# ---------------------------------------------------------------------------
# Citation persistence
# ---------------------------------------------------------------------------

def _iso_ts(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value or "")


def citation_public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row.get("id") or 0),
        "document_id": str(row.get("document_id") or ""),
        "session_id": str(row.get("session_id") or ""),
        "message_id": int(row.get("message_id")) if row.get("message_id") is not None else None,
        "passage_index": int(row.get("passage_index") or 0),
        "page": int(row.get("page")) if row.get("page") is not None else None,
        "section": str(row.get("section") or ""),
        "quote": str(row.get("quote") or ""),
        "token": str(row.get("token") or ""),
        "created_at": _iso_ts(row.get("created_at")),
    }


def _normalise_citation(c: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(c, dict):
        return None
    doc_id = str(c.get("document_id") or "").strip()
    if not doc_id or len(doc_id) > 80:
        return None
    token = str(c.get("token") or "").strip()[:40]
    if not token:
        return None
    try:
        passage_index = max(0, int(c.get("passage_index") or 0))
    except (TypeError, ValueError):
        passage_index = 0
    page_val = c.get("page")
    page: Optional[int] = None
    if page_val is not None and not isinstance(page_val, bool):
        try:
            page = int(page_val)
        except (TypeError, ValueError):
            page = None
    return {
        "document_id": doc_id,
        "passage_index": passage_index,
        "page": page,
        "section": str(c.get("section") or "")[:200],
        "quote": str(c.get("quote") or "")[:1000],
        "token": token,
    }


def save_citations(message_id: Any, session_id: Any, citations: Any, *, replace: bool = False) -> List[Dict[str, Any]]:
    """Persist validated citations for one assistant message.

    Invalid citations (missing documents or malformed rows) are dropped. When
    ``replace`` is true, existing citations for the message are removed first
    so edits/regenerations never keep stale quotes or tags.
    """
    if isinstance(message_id, bool):
        return []
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return []
    if mid <= 0 or not isinstance(citations, (list, tuple)):
        return []
    rows_in: List[Dict[str, Any]] = []
    seen_tokens = set()
    for raw in citations:
        norm = _normalise_citation(raw)
        if not norm or norm["token"] in seen_tokens:
            continue
        seen_tokens.add(norm["token"])
        rows_in.append(norm)
    if not rows_in and not replace:
        return []
    doc_ids = sorted({r["document_id"] for r in rows_in})
    with history_db._connect() as conn:
        with conn.transaction():
            msg = conn.execute(
                "SELECT id, session_id FROM messages WHERE id = %s", (mid,)
            ).fetchone()
            if not msg:
                return []
            sid = str(msg.get("session_id") or "")
            if isinstance(session_id, str) and session_id.strip():
                sid_ok = conn.execute("SELECT id FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
                if not sid_ok:
                    sid = str(msg.get("session_id") or "")
            if not sid:
                sid = None
            if replace:
                conn.execute("DELETE FROM doc_citations WHERE message_id = %s", (mid,))
            if not rows_in:
                return []
            valid_docs = set()
            if doc_ids:
                got = conn.execute("SELECT id FROM documents WHERE id = ANY(%s)", (doc_ids,)).fetchall()
                valid_docs = {str(r["id"]) for r in got}
            inserted: List[Dict[str, Any]] = []
            for item in rows_in:
                if item["document_id"] not in valid_docs:
                    continue
                row = conn.execute(
                    "INSERT INTO doc_citations (document_id, session_id, message_id, passage_index, page, section, quote, token) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (message_id, token) DO UPDATE SET document_id = EXCLUDED.document_id, "
                    "session_id = EXCLUDED.session_id, passage_index = EXCLUDED.passage_index, "
                    "page = EXCLUDED.page, section = EXCLUDED.section, quote = EXCLUDED.quote RETURNING *",
                    (item["document_id"], sid, mid, item["passage_index"], item["page"],
                     item["section"], item["quote"], item["token"]),
                ).fetchone()
                if row:
                    inserted.append(citation_public(dict(row)))
            return inserted


def replace_message_citations(message_id: Any, session_id: Any, citations: Any) -> List[Dict[str, Any]]:
    return save_citations(message_id, session_id, citations, replace=True)


def get_citations(message_id: Any) -> List[Dict[str, Any]]:
    if isinstance(message_id, bool):
        return []
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return []
    if mid <= 0:
        return []
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM doc_citations WHERE message_id = %s ORDER BY id ASC", (mid,)
        ).fetchall()
    return [citation_public(dict(r)) for r in rows]


def get_citations_for_session(session_id: Any) -> List[Dict[str, Any]]:
    sid = str(session_id or "").strip()
    if not sid:
        return []
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM doc_citations WHERE session_id = %s ORDER BY message_id ASC, id ASC", (sid,)
        ).fetchall()
    return [citation_public(dict(r)) for r in rows]


def get_citations_for_messages(message_ids: Iterable[Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Return {str(message_id): [citations...]} for hydrating a list of messages."""
    ids: List[int] = []
    for raw in message_ids or []:
        if isinstance(raw, bool):
            continue
        try:
            mid = int(raw)
        except (TypeError, ValueError):
            continue
        if mid > 0 and mid not in ids:
            ids.append(mid)
    out: Dict[str, List[Dict[str, Any]]] = {str(i): [] for i in ids}
    if not ids:
        return out
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM doc_citations WHERE message_id = ANY(%s) ORDER BY message_id ASC, id ASC", (ids,)
        ).fetchall()
    for row in rows:
        pub = citation_public(dict(row))
        out.setdefault(str(pub["message_id"]), []).append(pub)
    return out


# ---------------------------------------------------------------------------
# Goal-space collection binding helpers (used by feature routes and api_chat)
# ---------------------------------------------------------------------------

def _int_id(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def get_goal_space_or_none(goal_space_id: Any) -> Optional[Dict[str, Any]]:
    gid = _int_id(goal_space_id)
    if gid is None:
        return None
    with history_db._connect() as conn:
        row = conn.execute("SELECT * FROM goal_spaces WHERE id = %s", (gid,)).fetchone()
    return dict(row) if row else None


def goal_collections(goal_space_id: Any) -> List[Dict[str, Any]]:
    """Bound collections for one goal space, with document counts."""
    gid = _int_id(goal_space_id)
    if gid is None:
        return []
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT c.id, c.name, c.created_at, c.updated_at, g.created_at AS bound_at, "
            "(SELECT count(*) FROM documents d WHERE d.collection_id = c.id) AS document_count "
            "FROM goal_space_collections g JOIN document_collections c ON c.id = g.collection_id "
            "WHERE g.goal_space_id = %s ORDER BY c.name ASC, c.id ASC",
            (gid,),
        ).fetchall()
    out = []
    for r in rows:
        row = dict(r)
        out.append({
            "id": int(row["id"]),
            "name": str(row.get("name") or ""),
            "document_count": int(row.get("document_count") or 0),
            "bound_at": _iso_ts(row.get("bound_at")),
            "created_at": _iso_ts(row.get("created_at")),
            "updated_at": _iso_ts(row.get("updated_at")),
        })
    return out


def goal_collection_ids(goal_space_id: Any) -> List[int]:
    return [int(c["id"]) for c in goal_collections(goal_space_id)]


def goal_document_ids(goal_space_id: Any, exclude_ids: Any = None, *, limit: Optional[int] = None) -> List[str]:
    """Ordered document ids in a goal space's bound collections, newest used first.

    ``exclude_ids`` removes explicit or removed documents from the inherited list.
    """
    gid = _int_id(goal_space_id)
    if gid is None:
        return []
    excluded = set()
    if isinstance(exclude_ids, (list, tuple, set)):
        for x in exclude_ids:
            if isinstance(x, str) and x.strip():
                excluded.add(x.strip())
            elif isinstance(x, int) and not isinstance(x, bool):
                excluded.add(str(x))
    lim = _int_id(limit)
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT d.id FROM documents d JOIN goal_space_collections g ON g.collection_id = d.collection_id "
            "WHERE g.goal_space_id = %s ORDER BY d.last_used_at DESC, d.created_at DESC, d.id DESC",
            (gid,),
        ).fetchall()
    ids = [str(r["id"]) for r in rows if str(r["id"]) not in excluded]
    if lim is not None:
        ids = ids[:lim]
    return ids


def goal_sources(goal_space_id: Any) -> Dict[str, Any]:
    """Collections, ordered document ids and public document summaries for a goal space."""
    gid = _int_id(goal_space_id)
    if gid is None:
        return {"collections": [], "document_ids": [], "documents": []}
    cols = goal_collections(gid)
    ids = goal_document_ids(gid)
    docs: List[Dict[str, Any]] = []
    if ids:
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT d.*, c.name AS collection_name FROM documents d "
                "LEFT JOIN document_collections c ON c.id = d.collection_id WHERE d.id = ANY(%s)",
                (ids,),
            ).fetchall()
        by_id = {str(r["id"]): _document_public(dict(r), include_text=False) for r in rows}
        docs = [by_id[i] for i in ids if i in by_id]
    return {"collections": cols, "document_ids": ids, "documents": docs}
