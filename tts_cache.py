#!/usr/bin/env python3
"""Persistent local TTS cache and sentence splitting for Zivo.

Cache key = sha256("voice|speed|text"). Files live under ZIVO_TTS_CACHE_DIR
(default ~/.cache/zivo/tts): <key>.wav (base64-decoded cloud TTS WAV bytes) and
<key>.json (speed, duration, bytes, created_at, speech_timing). LRU pruning is by
mtime against size/file-count limits. Non-WAV payloads (e.g. tiny test mocks) are
never cached so unit tests that patch tts_b64 keep their exact call behavior.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import tenant

DEFAULT_MAX_BYTES = 500 * 1024 * 1024
DEFAULT_MAX_FILES = 2000
_LOCK = threading.Lock()
_KEY_FLIGHTS_GUARD = threading.Lock()
_KEY_FLIGHTS: Dict[str, List[Any]] = {}
_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|Fig|No|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|U\.S|U\.K|a\.m|p\.m)\.$", re.I)


@contextmanager
def key_flight(key: str) -> Iterator[None]:
    """Serialize synthesis for one cache key without blocking other keys.

    Callers should check the cache again inside the lock: duplicate requests that
    waited here then get a cache hit and never reach the cloud provider or quota.
    """
    k = str(key or "")
    with _KEY_FLIGHTS_GUARD:
        entry = _KEY_FLIGHTS.get(k)
        if entry is None:
            entry = [threading.Lock(), 0]
            _KEY_FLIGHTS[k] = entry
        entry[1] += 1
        lock = entry[0]
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _KEY_FLIGHTS_GUARD:
            cur = _KEY_FLIGHTS.get(k)
            if cur is not None:
                cur[1] -= 1
                if cur[1] <= 0:
                    _KEY_FLIGHTS.pop(k, None)


def cache_enabled() -> bool:
    return str(os.environ.get("ZIVO_TTS_CACHE", "1")).strip() != "0"


def cache_dir() -> Path:
    raw = (os.environ.get("ZIVO_TTS_CACHE_DIR") or "").strip()
    base = Path(os.path.expanduser(raw)).resolve() if raw else (Path.home() / ".cache" / "zivo" / "tts")
    schema = tenant.current_schema()
    return base / "tenants" / schema if schema != "public" else base


def _max_bytes() -> int:
    try:
        return max(1024 * 1024, int(str(os.environ.get("ZIVO_TTS_CACHE_MAX_MB", "500")).strip()) * 1024 * 1024)
    except (TypeError, ValueError):
        return DEFAULT_MAX_BYTES


def _max_files() -> int:
    try:
        return max(10, int(str(os.environ.get("ZIVO_TTS_CACHE_MAX_FILES", "2000")).strip()))
    except (TypeError, ValueError):
        return DEFAULT_MAX_FILES


def cache_key(text: Any, speed: float = 1.0, voice: str = "af_heart",
              model: Optional[str] = None, instruct: Optional[str] = None) -> str:
    try:
        spd = round(float(speed or 1.0), 2)
    except (TypeError, ValueError):
        spd = 1.0
    if model is None:
        try:
            import cloud_speech
            model = cloud_speech.tts_model()
        except Exception:
            model = ""
    if instruct is None:
        instruct = os.environ.get("ZIVO_TTS_INSTRUCT", "")
    model_s = str(model or "").strip()
    inst_s = str(instruct or "").strip()
    extra = ""
    if model_s or inst_s:
        inst_h = hashlib.sha256(inst_s.encode("utf-8")).hexdigest()[:12] if inst_s else ""
        extra = "|m:%s|i:%s" % (model_s, inst_h)
    body = "%s|%.2f%s|%s" % (str(voice or "af_heart"), spd, extra, str(text or ""))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def is_wav_b64(audio_b64: Any) -> bool:
    if not isinstance(audio_b64, str) or len(audio_b64) < 16:
        return False
    try:
        head = base64.b64decode(audio_b64[:32], validate=False)
    except Exception:
        return False
    return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tts-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _prune() -> int:
    base = cache_dir()
    if not base.is_dir():
        return 0
    max_b = _max_bytes(); max_f = _max_files()
    wavs = []
    total = 0
    for fp in base.glob("*.wav"):
        try:
            st = fp.stat()
            wavs.append((st.st_mtime, st.st_size, fp))
            total += st.st_size
        except OSError:
            continue
    if len(wavs) <= max_f and total <= max_b:
        return 0
    removed = 0
    wavs.sort(key=lambda row: row[0])
    idx = 0
    while (len(wavs) - idx > max_f or total > max_b) and idx < len(wavs):
        _, size, fp = wavs[idx]
        idx += 1
        try:
            fp.unlink()
            side = fp.with_suffix(".json")
            if side.exists():
                side.unlink()
            total -= size
            removed += 1
        except OSError:
            continue
    return removed


def _s3_prefix(key: str) -> str:
    schema = tenant.current_schema()
    if schema != "public":
        return f"tts-cache/tenants/{schema}/{key}"
    return f"tts-cache/{key}"


def get_cached(key: str) -> Optional[Dict[str, Any]]:
    if not cache_enabled():
        return None
    base = cache_dir()
    wav = base / (key + ".wav")
    side = base / (key + ".json")
    if not wav.is_file() or not side.is_file():
        try:
            import object_store
            if object_store.s3_enabled():
                raw_s3 = object_store.get_bytes(_s3_prefix(key + ".wav"))
                meta_s3 = object_store.get_bytes(_s3_prefix(key + ".json"))
                if raw_s3 and meta_s3:
                    base.mkdir(parents=True, exist_ok=True)
                    with _LOCK:
                        _atomic_write(wav, raw_s3)
                        _atomic_write(side, meta_s3)
        except Exception:
            pass
    if not wav.is_file() or not side.is_file():
        return None
    try:
        meta = json.loads(side.read_text(encoding="utf-8"))
        raw = wav.read_bytes()
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or not raw or raw[:4] != b"RIFF":
        return None
    try:
        if int(meta.get("bytes") or len(raw)) != len(raw):
            return None
        duration = float(meta.get("duration") or 0.0)
        speed = float(meta.get("speed") or 1.0)
    except (TypeError, ValueError, OverflowError):
        return None
    try:
        os.utime(wav, None)
    except OSError:
        pass
    return {
        "audio_b64": base64.b64encode(raw).decode("ascii"),
        "bytes": len(raw),
        "duration": duration,
        "speech_timing": meta.get("speech_timing") if isinstance(meta.get("speech_timing"), dict) else None,
        "speed": speed,
        "voice": str(meta.get("voice") or "af_heart"),
        "language": str(meta.get("language") or ""),
        "voice_fallback": bool(meta.get("voice_fallback")),
        "note": str(meta.get("note") or ""),
        "created_at": meta.get("created_at"),
        "key": key,
    }


def put_cached(key: str, audio_b64: Any, *, text: str = "", speed: float = 1.0, voice: str = "af_heart",
               duration: float = 0.0, speech_timing: Optional[Dict[str, Any]] = None,
               language: str = "", voice_fallback: bool = False, note: str = "") -> bool:
    if not cache_enabled() or not is_wav_b64(audio_b64):
        return False
    try:
        raw = base64.b64decode(audio_b64)
    except Exception:
        return False
    base = cache_dir()
    try:
        base.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            _atomic_write(base / (key + ".wav"), raw)
            meta = {
                "key": key, "voice": voice, "speed": round(float(speed or 1.0), 2),
                "bytes": len(raw), "duration": round(float(duration or 0.0), 3),
                "created_at": time.time(), "text_chars": len(text or ""),
                "language": str(language or ""), "voice_fallback": bool(voice_fallback),
                "note": str(note or ""),
                "speech_timing": speech_timing if isinstance(speech_timing, dict) else None,
            }
            meta_bytes = json.dumps(meta, ensure_ascii=False).encode("utf-8")
            _atomic_write(base / (key + ".json"), meta_bytes)
            _prune()
        try:
            import object_store
            if object_store.s3_enabled():
                object_store.put_bytes(_s3_prefix(key + ".wav"), raw, content_type="audio/wav")
                object_store.put_bytes(_s3_prefix(key + ".json"), meta_bytes, content_type="application/json")
        except Exception:
            pass
        return True
    except Exception:
        return False


def update_cached_timing(key: str, speech_timing: Optional[Dict[str, Any]]) -> bool:
    """Attach timing to an existing cached WAV without rewriting the audio bytes."""
    if not cache_enabled() or not isinstance(speech_timing, dict):
        return False
    base = cache_dir()
    wav = base / (key + ".wav")
    side = base / (key + ".json")
    if not wav.is_file() or not side.is_file():
        return False
    try:
        meta = json.loads(side.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return False
        meta["speech_timing"] = speech_timing
        with _LOCK:
            _atomic_write(side, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
        return True
    except Exception:
        return False


def cache_stats() -> Dict[str, Any]:
    base = cache_dir()
    files = 0; total = 0
    try:
        if base.is_dir():
            for fp in base.glob("*.wav"):
                try:
                    files += 1; total += fp.stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return {"enabled": cache_enabled(), "dir": str(base), "files": files, "bytes": total,
            "max_bytes": _max_bytes(), "max_files": _max_files()}


def split_sentences(text: Any) -> List[str]:
    """Split reply text into sentence segments for TTS replay (handles decimals/abbreviations)."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return []
    out: List[str] = []
    for para in raw.split("\n"):
        para = para.strip()
        if not para:
            continue
        buf = ""
        i = 0
        n = len(para)
        while i < n:
            ch = para[i]
            buf += ch
            if ch in ".!?\u2026":
                # Consume following closing quotes/brackets.
                j = i + 1
                while j < n and para[j] in "\"'”’)]":
                    buf += para[j]; j += 1
                rest = para[j:]
                edge = buf.strip()
                is_decimal = ch == "." and i > 0 and para[i - 1].isdigit() and j < n and para[j].isdigit()
                is_abbrev = bool(_ABBREV_RE.search(edge.split()[-1] if edge.split() else ""))
                is_ellipsis = ch == "." and ((i + 1 < n and para[i + 1] == ".") or (i > 0 and para[i - 1] == "."))
                if not is_decimal and not is_abbrev and not is_ellipsis and (not rest or rest[0].isspace()):
                    seg = buf.strip()
                    if seg:
                        out.append(seg)
                    buf = ""
                    i = j
                    while i < n and para[i].isspace():
                        i += 1
                    continue
                i = j
                continue
            i += 1
        tail = buf.strip()
        if tail:
            out.append(tail)
    # If splitting produced nothing sensible fall back to newline chunks.
    return out or ([raw] if raw else [])


def split_text_sentences(text: Any) -> List[str]:
    """Public wrapper used by sentence-pipelined TTS routes and tests."""
    return split_sentences(text)


def build_segment_list(text: Any, timing: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Return [{i, text, start, end}] from timing segments when available, else sentence split."""
    segs = timing.get("segments") if isinstance(timing, dict) and isinstance(timing.get("segments"), list) else None
    if segs:
        out = []
        for i, s in enumerate(segs):
            if not isinstance(s, dict):
                continue
            out.append({"i": i, "text": str(s.get("text") or ""), "start": s.get("start"),
                        "end": s.get("end")})
        if out:
            return out
    parts = split_sentences(text)
    out = []
    total_chars = sum(len(p) for p in parts) or 1
    acc = 0
    for i, p in enumerate(parts):
        start = None; end = None
        out.append({"i": i, "text": p, "start": start, "end": end})
        acc += len(p)
    return out

def clear_cache() -> int:
    """Delete every cached WAV, sidecar and temp file (used when chats/data are deleted or restored)."""
    if not cache_enabled():
        return 0
    base = cache_dir()
    removed = 0
    try:
        entries = list(base.iterdir())
    except OSError:
        return 0
    for fp in entries:
        try:
            if not fp.is_file():
                continue
            name = fp.name
            if fp.suffix in (".wav", ".json") or name.startswith(".tts-"):
                if fp.suffix == ".wav":
                    removed += 1
                fp.unlink()
        except OSError:
            continue
    return removed
