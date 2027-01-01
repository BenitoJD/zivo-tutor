"""S3-compatible object storage abstraction for stateless Zivo pods.

Works identically against SeaweedFS, RustFS, Garage, MinIO, AWS S3, or
Cloudflare R2 when ``ZIVO_S3_BUCKET`` is set, and transparently falls back to a
local directory in dev / unit tests when unset.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_CLIENT_LOCK = threading.Lock()
_CACHED_CLIENT = None
_CACHED_SIGNATURE = None


def bucket_name() -> str:
    return str(os.environ.get("ZIVO_S3_BUCKET") or "").strip()


def endpoint_url() -> str:
    return str(os.environ.get("ZIVO_S3_ENDPOINT_URL") or "").strip()


def region_name() -> str:
    return str(os.environ.get("ZIVO_S3_REGION") or "us-east-1").strip() or "us-east-1"


def force_path_style() -> bool:
    raw = str(os.environ.get("ZIVO_S3_FORCE_PATH_STYLE") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def s3_enabled() -> bool:
    return bool(bucket_name())


def local_root() -> Path:
    raw = str(os.environ.get("ZIVO_OBJECT_STORE_DIR") or "").strip()
    if raw:
        return Path(os.path.expanduser(raw)).resolve()
    return (Path.home() / ".local" / "share" / "zivo" / "objects").resolve()


def _clean_key(key: str) -> str:
    cleaned = str(key or "").strip().lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError(f"Invalid object storage key: {key!r}")
    return cleaned


def _local_path(key: str) -> Path:
    base = local_root()
    target = (base / _clean_key(key)).resolve()
    if base not in target.parents:
        raise ValueError(f"Object key escapes local root: {key!r}")
    return target


def _get_s3_client():
    global _CACHED_CLIENT, _CACHED_SIGNATURE
    ep = endpoint_url() or None
    reg = region_name()
    ak = str(os.environ.get("ZIVO_S3_ACCESS_KEY_ID") or os.environ.get("AWS_ACCESS_KEY_ID") or "").strip() or None
    sk = str(os.environ.get("ZIVO_S3_SECRET_ACCESS_KEY") or os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip() or None
    path_style = force_path_style()
    sig = (ep, reg, ak, path_style)
    with _CLIENT_LOCK:
        if _CACHED_CLIENT is not None and (_CACHED_SIGNATURE == ("__test__",) or _CACHED_SIGNATURE == sig):
            return _CACHED_CLIENT
        import boto3
        from botocore.config import Config

        cfg = Config(
            s3={"addressing_style": "path" if path_style else "virtual"},
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=60,
        )
        kwargs = {"service_name": "s3", "region_name": reg, "config": cfg}
        if ep:
            kwargs["endpoint_url"] = ep
        if ak and sk:
            kwargs["aws_access_key_id"] = ak
            kwargs["aws_secret_access_key"] = sk
        _CACHED_CLIENT = boto3.client(**kwargs)
        _CACHED_SIGNATURE = sig
        return _CACHED_CLIENT


def reset_client_for_tests(client=None) -> None:
    global _CACHED_CLIENT, _CACHED_SIGNATURE
    with _CLIENT_LOCK:
        _CACHED_CLIENT = client
        _CACHED_SIGNATURE = ("__test__",) if client is not None else None


def put_bytes(key: str, data: bytes, *, content_type: str = "application/octet-stream", bucket: Optional[str] = None) -> str:
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        _get_s3_client().put_object(
            Bucket=bkt,
            Key=clean,
            Body=data,
            ContentType=content_type,
        )
        return f"s3://{bkt}/{clean}"
    dest = _local_path(clean)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return str(dest)


def put_file(key: str, src_path: str | Path, *, content_type: Optional[str] = None, bucket: Optional[str] = None) -> str:
    clean = _clean_key(key)
    src = Path(src_path)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        extra = {"ContentType": content_type} if content_type else None
        kwargs = {"Filename": str(src), "Bucket": bkt, "Key": clean}
        if extra:
            kwargs["ExtraArgs"] = extra
        _get_s3_client().upload_file(**kwargs)
        return f"s3://{bkt}/{clean}"
    dest = _local_path(clean)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)
    return str(dest)


def get_bytes(key: str, *, bucket: Optional[str] = None) -> Optional[bytes]:
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        client = _get_s3_client()
        try:
            resp = client.get_object(Bucket=bkt, Key=clean)
            return resp["Body"].read()
        except Exception as exc:
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code") or "")
            if code in ("NoSuchKey", "404", "NotFound"):
                return None
            raise
    src = _local_path(clean)
    return src.read_bytes() if src.is_file() else None


def download_file(key: str, dest_path: str | Path, *, bucket: Optional[str] = None) -> bool:
    clean = _clean_key(key)
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        try:
            _get_s3_client().download_file(bkt, clean, str(dest))
            return True
        except Exception as exc:
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code") or "")
            if code in ("NoSuchKey", "404", "NotFound"):
                return False
            raise
    src = _local_path(clean)
    if not src.is_file():
        return False
    shutil.copyfile(src, dest)
    return True


def exists(key: str, *, bucket: Optional[str] = None) -> bool:
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        try:
            _get_s3_client().head_object(Bucket=bkt, Key=clean)
            return True
        except Exception as exc:
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code") or "")
            if code in ("NoSuchKey", "404", "NotFound"):
                return False
            raise
    return _local_path(clean).is_file()


def iter_chunks(key: str, *, bucket: Optional[str] = None, chunk_size: int = 1024 * 1024):
    """Yield a stored object's bytes in streaming chunks without loading it into memory."""
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    size = max(1024, int(chunk_size or 1024 * 1024))
    if bkt:
        resp = _get_s3_client().get_object(Bucket=bkt, Key=clean)
        body = resp["Body"]
        try:
            if hasattr(body, "iter_chunks"):
                for chunk in body.iter_chunks(chunk_size=size):
                    if chunk:
                        yield bytes(chunk)
            else:
                while True:
                    chunk = body.read(size)
                    if not chunk:
                        break
                    yield bytes(chunk)
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        return
    src = _local_path(clean)
    if not src.is_file():
        raise FileNotFoundError(clean)
    with src.open("rb") as fh:
        while True:
            chunk = fh.read(size)
            if not chunk:
                break
            yield chunk


def copy_object(src_key: str, dst_key: str, *, bucket: Optional[str] = None,
                content_type: Optional[str] = None) -> str:
    """Server-side copy within one bucket (or local file copy fallback)."""
    clean_src = _clean_key(src_key)
    clean_dst = _clean_key(dst_key)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        kwargs: Dict[str, Any] = {
            "Bucket": bkt,
            "Key": clean_dst,
            "CopySource": {"Bucket": bkt, "Key": clean_src},
        }
        if content_type:
            kwargs["ContentType"] = content_type
            kwargs["MetadataDirective"] = "REPLACE"
        _get_s3_client().copy_object(**kwargs)
        return f"s3://{bkt}/{clean_dst}"
    src = _local_path(clean_src)
    if not src.is_file():
        raise FileNotFoundError(clean_src)
    dest = _local_path(clean_dst)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)
    return str(dest)


def delete(key: str, *, bucket: Optional[str] = None) -> bool:
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        _get_s3_client().delete_object(Bucket=bkt, Key=clean)
        return True
    p = _local_path(clean)
    if p.is_file():
        p.unlink()
        return True
    return False


def list_keys(prefix: str = "", *, bucket: Optional[str] = None, limit: int = 1000) -> List[str]:
    pref = str(prefix or "").lstrip("/")
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        client = _get_s3_client()
        out: List[str] = []
        token = None
        while len(out) < limit:
            kwargs = {"Bucket": bkt, "Prefix": pref, "MaxKeys": min(1000, limit - len(out))}
            if token:
                kwargs["ContinuationToken"] = token
            resp = client.list_objects_v2(**kwargs)
            for item in resp.get("Contents") or []:
                k = item.get("Key")
                if k:
                    out.append(str(k))
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
        return out
    base = local_root()
    if not base.is_dir():
        return []
    out = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        if not pref or rel.startswith(pref):
            out.append(rel)
            if len(out) >= limit:
                break
    return out


def list_entries(prefix: str = "", *, bucket: Optional[str] = None,
                 limit: int = 100000) -> List[tuple]:
    """List objects with last-modified epoch seconds: [(key, mtime), ...]."""
    pref = str(prefix or "").lstrip("/")
    bkt = (bucket or bucket_name()).strip()
    if bkt:
        client = _get_s3_client()
        out: List[tuple] = []
        token = None
        while len(out) < limit:
            kwargs = {"Bucket": bkt, "Prefix": pref, "MaxKeys": min(1000, limit - len(out))}
            if token:
                kwargs["ContinuationToken"] = token
            resp = client.list_objects_v2(**kwargs)
            for item in resp.get("Contents") or []:
                key = item.get("Key")
                if not key:
                    continue
                modified = item.get("LastModified")
                try:
                    mtime = float(modified.timestamp()) if modified is not None else 0.0
                except Exception:
                    mtime = 0.0
                out.append((str(key), mtime))
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
        return out
    base = local_root()
    if not base.is_dir():
        return []
    out = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        if pref and not rel.startswith(pref):
            continue
        try:
            mtime = float(path.stat().st_mtime)
        except OSError:
            mtime = 0.0
        out.append((rel, mtime))
        if len(out) >= limit:
            break
    return out


def prune_prefix(prefix: str, *, max_age_sec: float, bucket: Optional[str] = None,
                 now: Optional[float] = None) -> int:
    """Delete objects under a prefix older than max_age_sec; returns deleted count."""
    import time as _time

    pref = str(prefix or "").lstrip("/")
    if not pref:
        return 0
    cutoff = float(now if now is not None else _time.time()) - max(0.0, float(max_age_sec))
    removed = 0
    for key, mtime in list_entries(pref, bucket=bucket):
        if mtime <= 0 or mtime > cutoff:
            continue
        try:
            if delete(key, bucket=bucket):
                removed += 1
        except Exception as exc:
            logger.warning("[object-store] prune failed for %s: %r", key, exc)
    return removed


def presign_get(key: str, *, expires_sec: int = 3600, bucket: Optional[str] = None) -> Optional[str]:
    clean = _clean_key(key)
    bkt = (bucket or bucket_name()).strip()
    if not bkt:
        return None
    return _get_s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": bkt, "Key": clean},
        ExpiresIn=max(60, min(int(expires_sec), 7 * 24 * 3600)),
    )
