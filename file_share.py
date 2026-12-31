#!/usr/bin/env python3
"""Anonymous temporary file sharing.

Anyone can create a share without signing in, upload any number of files up to
1 GB total, and receive a link that works for 2 hours. Files and metadata live
in object storage (the ``tools`` bucket in production when
``ZIVO_FILE_SHARE_BUCKET`` is set) under opaque, hashed token prefixes. Once
the share expires, all metadata and file objects are deleted lazily on access
and automatically by a periodic sweeper.

No database rows are required. Only hashed share tokens appear in storage keys.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

import object_store

PREFIX = "file-share"
STAGING_DIR = "staging"
FILES_DIR = "files"
META_DIR = "meta"
SHARE_TTL_SECONDS = 2 * 60 * 60
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_FILENAME_CHARS = 180
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
FILE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_MIME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,63}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,63}$"
)
_CONTROL_RE = re.compile(
    "[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]+"
)
_SPACE_RE = re.compile(r"\s+")

PUBLIC_PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
X_ROBOTS_TAG = "noindex, nofollow, noarchive"

# In-memory token buckets per client IP. Limits are intentionally generous for
# real users but stop one client from creating endless multi-hundred-MB shares.
RATE_RULES = {
    "create": (10, 3600.0),
    "upload": (600, 60.0),
    "read": (600, 60.0),
}
_LIMITER_LOCK = threading.Lock()
_LIMITER_BUCKETS: Dict[str, Tuple[float, float]] = {}
_UPLOAD_LOCK = threading.Lock()
_SWEEP_LOCK = threading.Lock()
_SWEEP_THREAD: Optional[threading.Thread] = None
_SWEEP_STOP: Optional[threading.Event] = None


class ShareError(Exception):
    """Base error for temporary file shares."""


class ShareNotFound(ShareError):
    """The token is invalid, missing or contains no share metadata."""


class ShareExpired(ShareError):
    """The share existed but its 2-hour window has passed."""


class ShareTooLarge(ShareError):
    """An upload would push the share beyond the 1 GB total limit."""

    def __init__(self, message: str, remaining: int = 0) -> None:
        super().__init__(message)
        self.remaining = max(0, int(remaining or 0))


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_token_format(token: Any) -> bool:
    return isinstance(token, str) and bool(TOKEN_RE.fullmatch(token))


def allow_rate(scope: str, key: str, limit: Optional[int] = None,
               window_sec: Optional[float] = None) -> Tuple[bool, int]:
    global _LIMITER_BUCKETS
    default_limit, default_window = RATE_RULES.get(str(scope), (60, 60.0))
    lim = max(1, int(limit if limit is not None else default_limit))
    win = max(1.0, float(window_sec if window_sec is not None else default_window))
    bucket_key = "%s|%s" % (str(scope), str(key or "anonymous")[:200])
    now = time.monotonic()
    with _LIMITER_LOCK:
        if len(_LIMITER_BUCKETS) > 4096:
            cutoff = now - 7200.0
            _LIMITER_BUCKETS = {k: v for k, v in _LIMITER_BUCKETS.items() if v[1] >= cutoff}
        entry = _LIMITER_BUCKETS.get(bucket_key)
        tokens = float(lim) if entry is None else min(float(lim), entry[0] + max(0.0, now - entry[1]) * (lim / win))
        if tokens >= 1.0:
            _LIMITER_BUCKETS[bucket_key] = (tokens - 1.0, now)
            return True, 0
        _LIMITER_BUCKETS[bucket_key] = (tokens, now)
        deficit = 1.0 - tokens
        retry = max(1, int(-(-deficit * (win / lim) // 1)))
        return False, retry


def reset_rate_limits() -> None:
    with _LIMITER_LOCK:
        _LIMITER_BUCKETS.clear()


def storage_bucket() -> Optional[str]:
    """Bucket for share objects; local filesystem fallback when S3 is unset."""
    if not object_store.s3_enabled():
        return None
    raw = str(os.environ.get("ZIVO_FILE_SHARE_BUCKET") or "").strip()
    return raw or object_store.bucket_name()


def _share_key(th: str) -> str:
    return "%s/%s/share.json" % (PREFIX, th)


def _meta_prefix(th: str) -> str:
    return "%s/%s/meta/" % (PREFIX, th)


def _meta_key(th: str, file_id: str) -> str:
    return "%s/%s/meta/%s.json" % (PREFIX, th, file_id)


def _file_key(th: str, file_id: str) -> str:
    return "%s/%s/files/%s" % (PREFIX, th, file_id)


def _staging_key(th: str, upload_id: str) -> str:
    return "%s/%s/staging/%s" % (PREFIX, th, upload_id)


def staging_key(share_hash: str, upload_id: str) -> str:
    if not HASH_RE.fullmatch(str(share_hash or "")) or not FILE_ID_RE.fullmatch(str(upload_id or "")):
        raise ValueError("Invalid staged upload identifier.")
    return _staging_key(str(share_hash), str(upload_id))


def stage_upload_file(share_hash: str, upload_id: str, src_path: Any, mime: Any = "") -> str:
    """Stage a web-received temp file under the share prefix for ETA to commit."""
    key = staging_key(share_hash, upload_id)
    object_store.put_file(key, src_path, content_type=clean_mime(mime), bucket=storage_bucket())
    return key


def discard_staged_upload(share_hash: str, upload_id: str) -> bool:
    try:
        key = staging_key(share_hash, upload_id)
    except ValueError:
        return False
    try:
        return bool(object_store.delete(key, bucket=storage_bucket()))
    except Exception:
        return False


def _share_prefix(th: str) -> str:
    return "%s/%s/" % (PREFIX, th)


def clean_filename(raw: Any, fallback: str = "file") -> str:
    text = _CONTROL_RE.sub("", str(raw if raw is not None else ""))
    text = text.replace("\\", "/").split("/")[-1]
    text = _SPACE_RE.sub(" ", text).strip(" .")
    if not text or text in (".", ".."):
        return fallback
    return text[:MAX_FILENAME_CHARS]


def clean_mime(raw: Any) -> str:
    value = str(raw or "").split(";", 1)[0].strip().lower()
    return value if _MIME_RE.fullmatch(value) else "application/octet-stream"


def format_bytes(size: Any) -> str:
    n = max(0, int(size or 0))
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        val = n / 1024.0
        return ("%.1f KB" if n < 10240 else "%.0f KB") % val
    if n < 1024 * 1024 * 1024:
        val = n / (1024.0 * 1024.0)
        return ("%.1f MB" if n < 10 * 1024 * 1024 else "%.0f MB") % val
    return "%.2f GB" % (n / (1024.0 * 1024.0 * 1024.0))


def _write_json(key: str, data: Dict[str, Any]) -> None:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    object_store.put_bytes(key, raw, content_type="application/json", bucket=storage_bucket())


def _read_json(key: str) -> Optional[Dict[str, Any]]:
    raw = object_store.get_bytes(key, bucket=storage_bucket())
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _delete_share_objects(th: str) -> int:
    b = storage_bucket()
    prefix = _share_prefix(th)
    try:
        keys = object_store.list_keys(prefix, bucket=b, limit=100000)
    except Exception:
        return 0
    removed = 0
    for key in keys:
        try:
            if object_store.delete(key, bucket=b):
                removed += 1
        except Exception:
            pass
    return removed


def _read_files(th: str) -> List[Dict[str, Any]]:
    b = storage_bucket()
    try:
        keys = object_store.list_keys(_meta_prefix(th), bucket=b, limit=100000)
    except Exception:
        return []
    files: List[Dict[str, Any]] = []
    for key in keys:
        name = key.rsplit("/", 1)[-1]
        if not name.endswith(".json"):
            continue
        fid = name[:-5]
        if not FILE_ID_RE.fullmatch(fid):
            continue
        meta = _read_json(key)
        if not meta:
            continue
        try:
            size = max(0, int(meta.get("size") or 0))
        except (TypeError, ValueError):
            size = 0
        files.append({
            "id": fid,
            "name": clean_filename(meta.get("name"), "file"),
            "size": size,
            "mime": clean_mime(meta.get("mime")),
            "uploaded_at": float(meta.get("uploaded_at") or 0.0),
        })
    files.sort(key=lambda f: (f.get("uploaded_at") or 0.0, f.get("id") or ""))
    return files


def _load_share_record_by_hash(th: Any, now: Optional[float] = None,
                               cleanup: bool = True) -> Dict[str, Any]:
    if not isinstance(th, str) or not HASH_RE.fullmatch(th):
        raise ShareNotFound("This share link is not valid.")
    record = _read_json(_share_key(th))
    if not record:
        raise ShareNotFound("This share link is not available.")
    now_ts = float(_now() if now is None else now)
    try:
        expires_at = float(record.get("expires_at") or 0.0)
    except (TypeError, ValueError):
        expires_at = 0.0
    if expires_at <= now_ts:
        if cleanup:
            _delete_share_objects(th)
        raise ShareExpired("This share link has expired and its files were deleted.")
    record["created_at"] = float(record.get("created_at") or now_ts)
    record["expires_at"] = expires_at
    return record


def _load_share_record(token: Any, now: Optional[float] = None,
                       cleanup: bool = True) -> Tuple[str, str, Dict[str, Any]]:
    if not validate_token_format(token):
        raise ShareNotFound("This share link is not valid.")
    th = token_hash(token)
    record = _load_share_record_by_hash(th, now=now, cleanup=cleanup)
    return th, token, record


def get_share(token: Any, now: Optional[float] = None, cleanup: bool = True) -> Dict[str, Any]:
    th, tok, record = _load_share_record(token, now=now, cleanup=cleanup)
    files = _read_files(th)
    return {
        "token": tok,
        "hash": th,
        "created_at": record["created_at"],
        "expires_at": record["expires_at"],
        "files": files,
        "used_bytes": sum(int(f["size"]) for f in files),
    }


def get_share_by_hash(th: Any, now: Optional[float] = None, cleanup: bool = True) -> Dict[str, Any]:
    record = _load_share_record_by_hash(th, now=now, cleanup=cleanup)
    files = _read_files(str(th))
    return {
        "hash": str(th),
        "created_at": record["created_at"],
        "expires_at": record["expires_at"],
        "files": files,
        "used_bytes": sum(int(f["size"]) for f in files),
    }


def _file_fields(meta: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(meta["id"]),
        "name": meta["name"],
        "size": int(meta["size"]),
        "mime": meta["mime"],
    }


def _file_public(token: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    out = _file_fields(meta)
    out["download_url"] = "/file-share/%s/download/%s" % (token, meta["id"])
    return out


def share_payload(token: str, share: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    now_ts = float(_now() if now is None else now)
    used = int(share.get("used_bytes") or 0)
    expires_at = float(share.get("expires_at") or 0.0)
    return {
        "token": token,
        "url": "/file-share/%s" % token,
        "expires_at": _iso(expires_at),
        "expires_at_ms": int(expires_at * 1000),
        "expires_in_seconds": max(0, int(expires_at - now_ts)),
        "ttl_seconds": SHARE_TTL_SECONDS,
        "max_total_bytes": MAX_TOTAL_BYTES,
        "used_bytes": used,
        "remaining_bytes": max(0, MAX_TOTAL_BYTES - used),
        "files": [_file_public(token, f) for f in share.get("files") or []],
    }


def create_share(now: Optional[float] = None) -> Dict[str, Any]:
    token = secrets.token_urlsafe(32)
    th = token_hash(token)
    created = float(_now() if now is None else now)
    expires = created + SHARE_TTL_SECONDS
    _write_json(_share_key(th), {
        "v": 1,
        "created_at": created,
        "expires_at": expires,
    })
    share = {
        "token": token,
        "hash": th,
        "created_at": created,
        "expires_at": expires,
        "files": [],
        "used_bytes": 0,
    }
    return share_payload(token, share, now=created)


def share_status(token: Any, now: Optional[float] = None) -> Dict[str, Any]:
    share = get_share(token, now=now)
    return share_payload(share["token"], share, now=now)


def validate_upload(token: Any, size: Any, now: Optional[float] = None) -> Dict[str, Any]:
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError("Invalid file size.")
    if size > MAX_TOTAL_BYTES:
        raise ShareTooLarge(
            "That file is larger than the 1 GB total limit for one share.",
            remaining=0,
        )
    share = get_share(token, now=now)
    remaining = max(0, MAX_TOTAL_BYTES - int(share["used_bytes"]))
    if size > remaining:
        raise ShareTooLarge(
            "Adding that file would go over the 1 GB limit for this share. "
            "%s is still available." % format_bytes(remaining),
            remaining=remaining,
        )
    return share


def validate_upload_hash(share_hash: Any, size: Any, now: Optional[float] = None) -> Dict[str, Any]:
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError("Invalid file size.")
    if size > MAX_TOTAL_BYTES:
        raise ShareTooLarge(
            "That file is larger than the 1 GB total limit for one share.",
            remaining=0,
        )
    share = get_share_by_hash(share_hash, now=now)
    remaining = max(0, MAX_TOTAL_BYTES - int(share["used_bytes"]))
    if size > remaining:
        raise ShareTooLarge(
            "Adding that file would go over the 1 GB limit for this share. "
            "%s is still available." % format_bytes(remaining),
            remaining=remaining,
        )
    return share


def store_upload(token: Any, filename: Any, mime: Any, src_path: Any, size: Any,
                 now: Optional[float] = None) -> Dict[str, Any]:
    """Move a staged temp file into a share and record its metadata."""
    clean_name = clean_filename(filename)
    clean_type = clean_mime(mime)
    share = validate_upload(token, size, now=now)
    th = share["hash"]
    b = storage_bucket()
    fid = secrets.token_hex(16)
    file_key = _file_key(th, fid)
    meta_key = _meta_key(th, fid)
    uploaded_at = float(_now() if now is None else now)
    meta = {
        "id": fid,
        "name": clean_name,
        "size": int(size),
        "mime": clean_type,
        "uploaded_at": uploaded_at,
    }
    object_store.put_file(file_key, src_path, content_type=clean_type, bucket=b)
    try:
        _write_json(meta_key, meta)
        with _UPLOAD_LOCK:
            files = _read_files(th)
            total = sum(int(f["size"]) for f in files)
            if total > MAX_TOTAL_BYTES:
                try:
                    object_store.delete(file_key, bucket=b)
                except Exception:
                    pass
                try:
                    object_store.delete(meta_key, bucket=b)
                except Exception:
                    pass
                remaining = max(0, MAX_TOTAL_BYTES - (total - int(size)))
                raise ShareTooLarge(
                    "Adding that file would go over the 1 GB limit for this share. "
                    "%s is still available." % format_bytes(remaining),
                    remaining=remaining,
                )
    except ShareTooLarge:
        raise
    except Exception:
        for key in (meta_key, file_key):
            try:
                object_store.delete(key, bucket=b)
            except Exception:
                pass
        raise
    return {
        "file": _file_public(share["token"], meta),
        "used_bytes": total,
        "remaining_bytes": max(0, MAX_TOTAL_BYTES - total),
        "expires_at": _iso(share["expires_at"]),
        "expires_at_ms": int(share["expires_at"] * 1000),
    }


def commit_staged_upload(share_hash: Any, upload_id: Any, filename: Any, mime: Any,
                         size: Any, now: Optional[float] = None) -> Dict[str, Any]:
    """Commit a web-staged upload into the share (runs on the ETA IO worker)."""
    th = str(share_hash or "")
    fid = str(upload_id or "")
    if not HASH_RE.fullmatch(th) or not FILE_ID_RE.fullmatch(fid):
        raise ValueError("Invalid upload identifiers.")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError("Invalid file size.")
    clean_name = clean_filename(filename)
    clean_type = clean_mime(mime)
    share = validate_upload_hash(th, size, now=now)
    b = storage_bucket()
    src_key = _staging_key(th, fid)
    file_key = _file_key(th, fid)
    meta_key = _meta_key(th, fid)
    try:
        exists = object_store.exists(src_key, bucket=b)
    except Exception as exc:
        raise RuntimeError("Could not check the staged upload: %s" % str(exc)[:160])
    if not exists:
        raise RuntimeError("Staged upload was missing from storage.")
    uploaded_at = float(_now() if now is None else now)
    meta = {
        "id": fid,
        "name": clean_name,
        "size": int(size),
        "mime": clean_type,
        "uploaded_at": uploaded_at,
    }
    object_store.copy_object(src_key, file_key, bucket=b, content_type=clean_type)
    try:
        _write_json(meta_key, meta)
        with _UPLOAD_LOCK:
            files = _read_files(th)
            total = sum(int(f["size"]) for f in files)
            if total > MAX_TOTAL_BYTES:
                try:
                    object_store.delete(file_key, bucket=b)
                except Exception:
                    pass
                try:
                    object_store.delete(meta_key, bucket=b)
                except Exception:
                    pass
                remaining = max(0, MAX_TOTAL_BYTES - (total - int(size)))
                raise ShareTooLarge(
                    "Adding that file would go over the 1 GB limit for this share. "
                    "%s is still available." % format_bytes(remaining),
                    remaining=remaining,
                )
    except ShareTooLarge:
        raise
    except Exception:
        for key in (meta_key, file_key):
            try:
                object_store.delete(key, bucket=b)
            except Exception:
                pass
        raise
    try:
        object_store.delete(src_key, bucket=b)
    except Exception:
        pass
    return {
        "file": _file_fields(meta),
        "used_bytes": total,
        "remaining_bytes": max(0, MAX_TOTAL_BYTES - total),
        "expires_at": _iso(share["expires_at"]),
        "expires_at_ms": int(share["expires_at"] * 1000),
    }


def get_file(token: Any, file_id: Any, now: Optional[float] = None) -> Dict[str, Any]:
    fid = str(file_id or "")
    if not FILE_ID_RE.fullmatch(fid):
        raise ShareNotFound("This file is not available.")
    share = get_share(token, now=now)
    for meta in share["files"]:
        if meta["id"] == fid:
            out = dict(meta)
            out["storage_key"] = _file_key(share["hash"], fid)
            out["token"] = share["token"]
            out["expires_at"] = share["expires_at"]
            return out
    raise ShareNotFound("This file is not available.")


def iter_file_chunks(token: Any, meta: Dict[str, Any], *, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    key = str(meta.get("storage_key") or "")
    return object_store.iter_chunks(key, bucket=storage_bucket(), chunk_size=chunk_size)


def cleanup_expired(now: Optional[float] = None) -> Dict[str, int]:
    """Delete every expired or orphaned share prefix from object storage."""
    now_ts = float(_now() if now is None else now)
    b = storage_bucket()
    try:
        keys = object_store.list_keys(PREFIX + "/", bucket=b, limit=200000)
    except Exception:
        return {"shares": 0, "keys": 0}
    buckets: Dict[str, List[str]] = {}
    for key in keys:
        parts = key.split("/")
        if len(parts) < 3 or parts[0] != PREFIX or not HASH_RE.fullmatch(parts[1]):
            continue
        buckets.setdefault(parts[1], []).append(key)
    removed_shares = 0
    removed_keys = 0
    for th, share_keys in buckets.items():
        share_key = _share_key(th)
        record = _read_json(share_key) if share_key in share_keys else None
        expired = record is None
        if record is not None:
            try:
                expired = float(record.get("expires_at") or 0.0) <= now_ts
            except (TypeError, ValueError):
                expired = True
        if not expired:
            continue
        for key in share_keys:
            try:
                if object_store.delete(key, bucket=b):
                    removed_keys += 1
            except Exception:
                pass
        removed_shares += 1
    return {"shares": removed_shares, "keys": removed_keys}


def _sweep_interval() -> float:
    raw = str(os.environ.get("ZIVO_FILE_SHARE_SWEEP_SEC") or "").strip()
    try:
        value = float(raw) if raw else 300.0
    except (TypeError, ValueError):
        value = 300.0
    return max(15.0, min(value, 3600.0))


def _sweep_loop(stop: threading.Event, interval: float) -> None:
    while not stop.wait(interval):
        try:
            cleanup_expired()
        except Exception:
            pass


def start_cleanup_thread(interval_sec: Optional[float] = None) -> Optional[threading.Thread]:
    """Start a daemon sweeper for app processes without the ETA scheduler."""
    global _SWEEP_THREAD, _SWEEP_STOP
    raw = str(os.environ.get("ZIVO_FILE_SHARE_SWEEP") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return None
    interval = float(interval_sec) if interval_sec is not None else _sweep_interval()
    interval = max(1.0, min(interval, 3600.0))
    with _SWEEP_LOCK:
        if _SWEEP_THREAD is not None and _SWEEP_THREAD.is_alive():
            return _SWEEP_THREAD
        stop = threading.Event()
        thread = threading.Thread(
            target=_sweep_loop,
            args=(stop, interval),
            name="zivo-file-share-sweep",
            daemon=True,
        )
        _SWEEP_STOP = stop
        _SWEEP_THREAD = thread
        thread.start()
        return thread


def stop_cleanup_thread() -> None:
    global _SWEEP_THREAD, _SWEEP_STOP
    with _SWEEP_LOCK:
        stop = _SWEEP_STOP
        thread = _SWEEP_THREAD
        _SWEEP_STOP = None
        _SWEEP_THREAD = None
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)


# ---------------------------------------------------------------------------
# Public HTML pages
# ---------------------------------------------------------------------------
def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


_UPLOADER_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="robots" content="noindex,nofollow">
<title>File share | Zivo</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/features/file_share.css">
</head>
<body class="fs-page" data-zivo-file-share="upload" data-max-total-bytes="__MAX_BYTES__" data-ttl-seconds="__TTL__">
<header class="fs-top">
  <a class="fs-brand" href="/site/"><img class="fs-brand-mark" src="/site/assets/favicon.svg" alt="" width="28" height="28"><span>Zivo</span><span class="fs-brand-tag">File share</span></a>
  <a class="fs-top-link" href="/">Open Zivo</a>
</header>
<main class="fs-main">
  <section class="fs-hero">
    <p class="fs-kicker">Anonymous file sharing</p>
    <h1>Share files with a link that <em>cleans up after itself.</em></h1>
    <p class="fs-lead">Add any files, up to 1 GB total. No sign-in needed. You get one link that works for 2 hours, then the files are deleted automatically.</p>
  </section>

  <section id="fsUploadCard" class="fs-card" aria-labelledby="fsUploadTitle">
    <h2 id="fsUploadTitle" class="fs-card-title">Add files</h2>
    <div id="fsDrop" class="fs-drop" role="button" tabindex="0" aria-label="Add files to share">
      <span class="fs-drop-ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V5.5M7.8 9.4 12 5.2l4.2 4.2"/><path d="M4.5 15.5v2.3A1.7 1.7 0 0 0 6.2 19.5h11.6a1.7 1.7 0 0 0 1.7-1.7v-2.3"/></svg></span>
      <p class="fs-drop-main">Drop files here or <span class="fs-drop-link">browse</span></p>
      <p class="fs-drop-sub">Any file type, any number of files, up to 1 GB total.</p>
      <input id="fsFileInput" class="fs-file-input" type="file" multiple hidden>
    </div>
    <div id="fsListWrap" class="fs-list-wrap" hidden>
      <div class="fs-list-head"><span id="fsCount">0 files</span><span id="fsSize">0 B of 1 GB</span></div>
      <ul id="fsFileList" class="fs-list" aria-label="Selected files"></ul>
      <div class="fs-meter" aria-hidden="true"><span id="fsMeterFill" class="fs-meter-fill"></span></div>
    </div>
    <p id="fsMessage" class="fs-message" role="status" aria-live="polite" hidden></p>
    <div class="fs-actions">
      <button id="fsShareBtn" class="fs-btn fs-btn-primary" type="button" disabled>Create share link</button>
      <button id="fsClearBtn" class="fs-btn" type="button" disabled>Clear</button>
    </div>
    <p class="fs-hint">No account, email or name required. Anyone with the link can download the files until it expires.</p>
  </section>

  <section id="fsProgressCard" class="fs-card" aria-labelledby="fsProgressTitle" hidden>
    <h2 id="fsProgressTitle" class="fs-card-title">Uploading</h2>
    <p id="fsProgressText" class="fs-card-sub">Starting upload...</p>
    <div class="fs-progress" role="progressbar" aria-label="Upload progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span id="fsProgressFill"></span></div>
    <ul id="fsProgressList" class="fs-list fs-progress-list" aria-label="Upload status"></ul>
    <div class="fs-actions">
      <button id="fsRetryBtn" class="fs-btn fs-btn-primary" type="button" hidden>Retry upload</button>
    </div>
  </section>

  <section id="fsDoneCard" class="fs-card fs-done" aria-labelledby="fsDoneTitle" hidden>
    <p class="fs-kicker">Your link is ready</p>
    <h2 id="fsDoneTitle" class="fs-card-title">Share this link</h2>
    <p class="fs-card-sub">Anyone with the link can download the files. It works for 2 hours, then the files are deleted automatically.</p>
    <div class="fs-link-row">
      <input id="fsLinkInput" class="fs-link-input" type="text" readonly aria-label="Share link">
      <button id="fsCopyBtn" class="fs-btn fs-btn-primary" type="button">Copy link</button>
    </div>
    <p id="fsExpiry" class="fs-expiry" role="status"></p>
    <div id="fsDoneFiles" class="fs-done-files"></div>
    <p id="fsCopyStatus" class="fs-message" role="status" aria-live="polite" hidden></p>
    <div class="fs-actions">
      <a id="fsOpenLink" class="fs-btn" href="/file-share" target="_blank" rel="noopener">Open link</a>
      <button id="fsNewBtn" class="fs-btn" type="button">Share more files</button>
    </div>
  </section>
</main>
<footer class="fs-foot">
  <p>Temporary, anonymous file sharing by <a href="/site/">Zivo</a>. Files are visible to anyone who has the link. <a href="/site/privacy/">Privacy</a></p>
</footer>
<script src="/features/file_share.js" defer></script>
</body>
</html>
"""


def render_uploader_page() -> str:
    return (
        _UPLOADER_PAGE
        .replace("__MAX_BYTES__", str(MAX_TOTAL_BYTES))
        .replace("__TTL__", str(SHARE_TTL_SECONDS))
    )


def _render_file_row(token: str, meta: Dict[str, Any]) -> str:
    name = _esc(meta["name"])
    size = _esc(format_bytes(meta["size"]))
    mime = _esc(meta["mime"])
    meta_bits = size
    if meta["mime"] and meta["mime"] != "application/octet-stream":
        meta_bits += " &middot; " + mime
    href = "/file-share/%s/download/%s" % (_esc(token), _esc(meta["id"]))
    return (
        '<li class="fs-list-item fs-download-item">'
        '<span class="fs-file-ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M6 4.5h8l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V6a1.5 1.5 0 0 1 1-1.5Z"/>'
        '<path d="M14 4.5V9h4"/></svg></span>'
        '<span class="fs-file-main"><span class="fs-file-name">%s</span><span class="fs-file-meta">%s</span></span>'
        '<a class="fs-btn fs-btn-small fs-download-btn" href="%s" download="%s" aria-label="Download %s">Download</a>'
        '</li>'
    ) % (name, meta_bits, href, name, name)


def render_share_page(token: str, share: Dict[str, Any]) -> str:
    files = share.get("files") or []
    expires_ms = int(float(share["expires_at"]) * 1000)
    total_bytes = int(share.get("used_bytes") or 0)
    count = len(files)
    title_count = "%d file%s" % (count, "" if count == 1 else "s")
    if files:
        rows = "".join(_render_file_row(token, meta) for meta in files)
        list_html = '<ul class="fs-list fs-download-list" aria-label="Shared files">%s</ul>' % rows
    else:
        list_html = '<p class="fs-empty">No files have been added to this link yet.</p>'
    return ("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="robots" content="noindex,nofollow">
<title>Files shared with you | Zivo</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/features/file_share.css">
</head>
<body class="fs-page" data-zivo-file-share="view" data-expires-at="__EXPIRES_MS__">
<header class="fs-top">
  <a class="fs-brand" href="/site/"><img class="fs-brand-mark" src="/site/assets/favicon.svg" alt="" width="28" height="28"><span>Zivo</span><span class="fs-brand-tag">File share</span></a>
  <a class="fs-top-link" href="/file-share">Share your own files</a>
</header>
<main class="fs-main">
  <section class="fs-hero fs-hero-small">
    <p class="fs-kicker">Shared with you</p>
    <h1>Files from a Zivo link</h1>
    <p class="fs-lead">Download any file below. This link expires in <strong id="fsCountdown">2 hours</strong>, then the files are deleted automatically.</p>
  </section>
  <section class="fs-card" aria-labelledby="fsFilesTitle">
    <div class="fs-share-head">
      <h2 id="fsFilesTitle" class="fs-card-title">__TITLE_COUNT__</h2>
      <span class="fs-share-size">__TOTAL_SIZE__ total</span>
    </div>
    __LIST__
    <p id="fsViewNotice" class="fs-message is-error fs-expired-notice" role="status" aria-live="polite" hidden>This link has expired. Its files were deleted automatically after 2 hours.</p>
    <div class="fs-share-foot">
      <p id="fsExpiryText" class="fs-hint">Share links stay active for 2 hours. Files are deleted automatically when the link expires.</p>
    </div>
  </section>
</main>
<footer class="fs-foot">
  <p>Sent anonymously with <a href="/site/">Zivo</a> File share. Only people with this link can download the files. <a href="/site/privacy/">Privacy</a></p>
</footer>
<script src="/features/file_share.js" defer></script>
</body>
</html>
""".replace("__EXPIRES_MS__", str(expires_ms))
       .replace("__TITLE_COUNT__", _esc(title_count))
       .replace("__TOTAL_SIZE__", _esc(format_bytes(total_bytes)))
       .replace("__LIST__", list_html))


def render_error_page(title: str, message: str, *, code: str = "Link unavailable") -> str:
    return ("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="robots" content="noindex,nofollow">
<title>__TITLE__ | Zivo</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/features/file_share.css">
</head>
<body class="fs-page">
<header class="fs-top">
  <a class="fs-brand" href="/site/"><img class="fs-brand-mark" src="/site/assets/favicon.svg" alt="" width="28" height="28"><span>Zivo</span><span class="fs-brand-tag">File share</span></a>
  <a class="fs-top-link" href="/file-share">Share your own files</a>
</header>
<main class="fs-main">
  <section class="fs-card fs-error-card">
    <p class="fs-kicker">__CODE__</p>
    <h1 class="fs-card-title">__TITLE__</h1>
    <p class="fs-lead">__MESSAGE__</p>
    <div class="fs-actions">
      <a class="fs-btn fs-btn-primary" href="/file-share">Share new files</a>
      <a class="fs-btn" href="/site/">Open Zivo</a>
    </div>
  </section>
</main>
</body>
</html>
""".replace("__TITLE__", _esc(title))
      .replace("__MESSAGE__", _esc(message))
      .replace("__CODE__", _esc(code)))
