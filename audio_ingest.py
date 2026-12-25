#!/usr/bin/env python3
"""Audio lesson transcription ingestion for Zivo.

Uploads are streamed to a tenant temp file by ``feature_sources.py`` and handed
to a bounded background worker. The worker normalizes to 16 kHz mono PCM with
ffmpeg, slices <= 10 minute WAV chunks, transcribes each chunk through
DeepInfra Nemotron (``cloud_speech.transcribe_bytes``), stitches ``[MM:SS]``
text and saves one document with ``source='audio'``.

Missing ffmpeg or DEEPINFRA_API_KEY surfaces as a readable 503 before queuing.
Each chunk consumes one ``asr_calls`` quota unit; denial fails the job with the
quota error. Temporary files and chunk directories are always removed.
"""
from __future__ import annotations

import hashlib
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import cloud_speech
import history_db
import lecture_ingest
import tenant

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
CHUNK_SECONDS = 600                  # <= 10 minute WAV chunks
DEFAULT_MAX_MINUTES = 120
MAX_AUDIO_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_TRANSCRIPT_CHARS = 380_000
DEFAULT_AUDIO_WORKERS = 2
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")

AUDIO_EXTENSIONS = {
    ".mp3": "mp3",
    ".m4a": "m4a",
    ".wav": "wav",
    ".webm": "webm",
    ".ogg": "ogg",
    ".oga": "ogg",
    ".opus": "ogg",
}

AUDIO_MIMES = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/vnd.wave": "wav",
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/opus": "ogg",
}


class AudioError(Exception):
    """Readable audio ingestion failure with a machine code and HTTP hint."""

    def __init__(self, message: str, code: str = "audio_error", http_status: int = 422):
        super().__init__(message)
        self.code = code
        self.http_status = int(http_status)


class AudioBusyError(AudioError):
    def __init__(self, message: str = "An audio transcription is already running in this workspace. Wait for it to finish or cancel it."):
        super().__init__(message, code="audio_busy", http_status=429)


class AudioCancelled(AudioError):
    def __init__(self):
        super().__init__("Audio transcription was cancelled.", code="cancelled", http_status=409)


class AudioUnavailableError(AudioError):
    def __init__(self, message: str):
        super().__init__(message, code="audio_unavailable", http_status=503)


class AudioQuotaError(AudioError):
    def __init__(self, message: str):
        super().__init__(message or "Daily speech recognition limit reached. Try again tomorrow.", code="quota_exceeded", http_status=429)


# ---------------------------------------------------------------------------
# Detection and availability
# ---------------------------------------------------------------------------

def _clean_mime(mime: Any) -> str:
    return str(mime or "").split(";", 1)[0].strip().lower()


def _ext(filename: Any) -> str:
    name = str(filename or "").strip().lower()
    idx = name.rfind(".")
    return name[idx:] if 0 < idx < len(name) - 1 else ""


def _sniff_audio_magic(data: bytes) -> Optional[str]:
    if not data:
        return None
    head = bytes(data[:64])
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if head[:3] == b"ID3":
        return "mp3"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "m4a"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "mp3"
    return None


def detect_audio(filename: Any = "", mime: Any = "", data: bytes = b"") -> Optional[str]:
    """Return mp3/m4a/wav/webm/ogg from magic bytes, extension or MIME; else None."""
    magic = _sniff_audio_magic(data) if data else None
    if magic:
        return magic
    ext_kind = AUDIO_EXTENSIONS.get(_ext(filename))
    mime_kind = AUDIO_MIMES.get(_clean_mime(mime))
    return mime_kind or ext_kind


def is_audio_upload(filename: Any = "", mime: Any = "", data: bytes = b"") -> bool:
    return detect_audio(filename, mime, data) is not None


def max_audio_minutes() -> float:
    raw = os.environ.get("ZIVO_AUDIO_MAX_MINUTES")
    if raw is None or str(raw).strip() == "":
        return float(DEFAULT_MAX_MINUTES)
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        return float(DEFAULT_MAX_MINUTES)
    if not math.isfinite(val) or val <= 0:
        return float(DEFAULT_MAX_MINUTES)
    return min(val, 600.0)


audio_max_minutes = max_audio_minutes


def max_upload_bytes() -> int:
    raw = os.environ.get("ZIVO_AUDIO_MAX_UPLOAD_BYTES")
    try:
        val = int(str(raw).strip()) if raw else MAX_AUDIO_UPLOAD_BYTES
    except (TypeError, ValueError):
        val = MAX_AUDIO_UPLOAD_BYTES
    return max(1024 * 1024, min(val, 1024 * 1024 * 1024))


def audio_availability_error() -> str:
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        return "Audio transcription is unavailable right now because ffmpeg is not installed on this server."
    if not cloud_speech.asr_available():
        return "Audio transcription is unavailable right now because DEEPINFRA_API_KEY is not configured."
    return ""


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AudioCancelled()


def _report(progress: Optional[Callable[[int], None]], value: int) -> None:
    if progress is None:
        return
    try:
        progress(max(0, min(100, int(value))))
    except Exception:
        pass


def _run_tool(argv: List[str], timeout: float) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
        out = proc.stdout
        err = proc.stderr
        out_text = out.decode("utf-8", "replace") if isinstance(out, (bytes, bytearray)) else str(out or "")
        err_text = err.decode("utf-8", "replace") if isinstance(err, (bytes, bytearray)) else str(err or "")
        return int(proc.returncode or 0), out_text, err_text
    except FileNotFoundError:
        return 127, "", "tool not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except Exception as exc:
        return 1, "", str(exc)


def probe_duration(path: str) -> float:
    """Return audio duration in seconds via ffprobe or raise AudioError."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise AudioUnavailableError("Audio transcription is unavailable right now because ffprobe is not installed on this server.")
    rc, out, err = _run_tool([
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ], 30)
    if rc != 0:
        detail = (err or "").strip().splitlines()[-1:] or ["unreadable audio"]
        raise AudioError("Could not read that audio file: " + str(detail[0])[:160], code="audio_unreadable", http_status=422)
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    val: Optional[float] = None
    for line in lines:
        try:
            num = float(line)
            if math.isfinite(num) and num >= 0:
                val = num
                break
        except ValueError:
            continue
    if val is None or val <= 0:
        raise AudioError("Could not read the duration of that audio file.", code="audio_unreadable", http_status=422)
    return val


def normalize_to_pcm(input_path: str, out_path: str, duration_sec: float = 0.0) -> str:
    """Convert any supported input to 16 kHz mono 16-bit PCM WAV with ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AudioUnavailableError("Audio transcription is unavailable right now because ffmpeg is not installed on this server.")
    timeout = max(60.0, min(2400.0, float(duration_sec) * 2.0 + 90.0))
    rc, _out, err = _run_tool([
        ffmpeg, "-nostdin", "-y", "-i", input_path,
        "-vn", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le", out_path,
    ], timeout)
    if rc == 124:
        raise AudioError("Converting that audio file timed out. Try a shorter or smaller file.", code="audio_convert_failed", http_status=422)
    if rc != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) <= 44:
        detail = (err or "").strip().splitlines()[-1:] or ["conversion failed"]
        raise AudioError("Could not convert that audio file: " + str(detail[0])[:160], code="audio_convert_failed", http_status=422)
    return out_path


def chunk_wav_file(wav_path: str, out_dir: str, chunk_seconds: int = CHUNK_SECONDS) -> List[Tuple[str, float, float]]:
    """Slice a PCM WAV into <= chunk_seconds WAV files; returns [(path, offset_sec, dur_sec)]."""
    os.makedirs(out_dir, exist_ok=True)
    frames_per_chunk = max(1, int(chunk_seconds) * SAMPLE_RATE)
    out: List[Tuple[str, float, float]] = []
    try:
        with wave.open(wav_path, "rb") as src:
            channels = src.getnchannels()
            width = src.getsampwidth()
            rate = src.getframerate()
            if channels != CHANNELS or width != SAMPLE_WIDTH or rate != SAMPLE_RATE:
                raise AudioError("Audio normalization produced an unexpected format.", code="audio_convert_failed", http_status=422)
            offset_frames = 0
            idx = 0
            while True:
                frames = src.readframes(frames_per_chunk)
                if not frames:
                    break
                n_frames = len(frames) // (channels * width)
                if n_frames <= 0:
                    break
                chunk_path = os.path.join(out_dir, "chunk_%03d.wav" % idx)
                with wave.open(chunk_path, "wb") as dst:
                    dst.setnchannels(CHANNELS)
                    dst.setsampwidth(SAMPLE_WIDTH)
                    dst.setframerate(SAMPLE_RATE)
                    dst.writeframes(frames)
                out.append((chunk_path, offset_frames / float(SAMPLE_RATE), n_frames / float(SAMPLE_RATE)))
                offset_frames += n_frames
                idx += 1
    except AudioError:
        raise
    except wave.Error as exc:
        raise AudioError("Could not split that audio file into chunks: " + str(exc)[:160], code="audio_convert_failed", http_status=422)
    if not out:
        raise AudioError("That audio file had no decodable sound.", code="audio_empty", http_status=422)
    return out


# ---------------------------------------------------------------------------
# Quota helper (matches tutor_app._quota_ok_for semantics)
# ---------------------------------------------------------------------------

def consume_asr_quota(amount: int = 1) -> Tuple[bool, str]:
    """Consume ``asr_calls`` quota when Google auth quotas are enabled."""
    try:
        import google_auth
        if not google_auth.enabled():
            return True, ""
    except Exception:
        return True, ""
    try:
        res = history_db.bump_usage("asr_calls", int(amount or 1))
    except Exception:
        return False, "Daily usage check unavailable. Try again shortly."
    if res.get("ok"):
        return True, ""
    return False, str(res.get("error") or "Daily asr calls limit reached")


# ---------------------------------------------------------------------------
# Core transcription
# ---------------------------------------------------------------------------

def _stitch_chunks(parts: List[Dict[str, Any]]) -> Tuple[str, str, str]:
    """Join per-chunk verbose_json results into timestamped ``[MM:SS] text`` lines."""
    lines: List[str] = []
    language = ""
    model = ""
    for part in parts:
        offset = float(part.get("offset") or 0.0)
        res = part.get("result") if isinstance(part.get("result"), dict) else {}
        if not language and res.get("language"):
            language = str(res.get("language") or "")[:24]
        if not model and res.get("model"):
            model = str(res.get("model") or "")[:80]
        cues: List[Tuple[float, Optional[float], str]] = []
        segs = res.get("segments") if isinstance(res.get("segments"), list) else []
        for seg in segs:
            if not isinstance(seg, dict):
                continue
            text = _LONG_DASH_RE.sub("-", str(seg.get("text") or "")).strip()
            if not text:
                continue
            try:
                local_start = max(0.0, float(seg.get("start") or 0.0))
            except (TypeError, ValueError):
                local_start = 0.0
            cues.append((offset + local_start, None, text))
        if not cues:
            txt = _LONG_DASH_RE.sub("-", str(res.get("text") or "")).strip()
            if txt:
                cues.append((offset, None, txt))
        if not cues:
            continue
        for gstart, gtext in lecture_ingest._merge_timed_cues(cues):
            lines.append("[%s] %s" % (lecture_ingest._format_mmss(gstart), gtext))
    text = "\n".join(lines).strip()
    return text, language, model


def transcribe_audio_file(input_path: str, *, filename: str = "", mime: str = "",
                          progress: Optional[Callable[[int], None]] = None,
                          cancel_event: Optional[threading.Event] = None,
                          quota_gate: Optional[Callable[[int], Tuple[bool, str]]] = None) -> Dict[str, Any]:
    """Normalize, chunk and transcribe one audio file. Returns text and metadata.

    Cleans its own work directory; the caller owns ``input_path``.
    """
    err = audio_availability_error()
    if err:
        raise AudioUnavailableError(err)
    if not os.path.isfile(input_path) or os.path.getsize(input_path) <= 0:
        raise AudioError("That audio file is empty.", code="audio_empty", http_status=400)
    _check_cancel(cancel_event)
    _report(progress, 4)
    duration = probe_duration(input_path)
    max_sec = max_audio_minutes() * 60.0
    if duration > max_sec + 0.5:
        raise AudioError(
            "That audio is %.1f minutes long; the limit is %s minutes." % (duration / 60.0, ("%g" % max_audio_minutes())),
            code="audio_too_long", http_status=413,
        )
    workdir = tempfile.mkdtemp(prefix=tenant.temp_prefix("zivo_audio") + "_")
    try:
        _check_cancel(cancel_event)
        _report(progress, 10)
        norm_path = os.path.join(workdir, "normalized.wav")
        normalize_to_pcm(input_path, norm_path, duration)
        _check_cancel(cancel_event)
        _report(progress, 18)
        chunks = chunk_wav_file(norm_path, os.path.join(workdir, "chunks"), CHUNK_SECONDS)
        if not chunks:
            raise AudioError("That audio file had no decodable sound.", code="audio_empty", http_status=422)
        gate = quota_gate or consume_asr_quota
        results: List[Dict[str, Any]] = []
        total_chunks = len(chunks)
        for idx, (chunk_path, offset, chunk_dur) in enumerate(chunks):
            _check_cancel(cancel_event)
            try:
                ok_q, q_err = gate(1)
            except Exception:
                ok_q, q_err = False, "Daily usage check unavailable. Try again shortly."
            if not ok_q:
                raise AudioQuotaError(str(q_err or "Daily speech recognition limit reached. Try again tomorrow."))
            try:
                with open(chunk_path, "rb") as fh:
                    raw = fh.read()
            except OSError as exc:
                raise AudioError("Could not read an audio chunk: " + str(exc)[:120], code="audio_error", http_status=500)
            try:
                res = cloud_speech.transcribe_bytes(raw, fast=False)
            except cloud_speech.CloudSpeechError as exc:
                raise AudioError("Speech recognition failed: " + str(exc)[:200], code="asr_failed", http_status=502)
            except Exception as exc:
                raise AudioError("Speech recognition failed: " + str(exc)[:200], code="asr_failed", http_status=502)
            results.append({"offset": offset, "duration": chunk_dur, "result": res if isinstance(res, dict) else {}})
            _check_cancel(cancel_event)
            _report(progress, 18 + int(72.0 * (idx + 1) / max(1, total_chunks)))
        text, language, model = _stitch_chunks(results)
        if not text.strip():
            raise AudioError("No speech was recognized in that audio file.", code="no_speech", http_status=422)
        truncated = False
        if len(text) > MAX_TRANSCRIPT_CHARS:
            text = text[:MAX_TRANSCRIPT_CHARS].rstrip()
            truncated = True
        return {
            "ok": True,
            "text": text,
            "duration_sec": round(float(duration), 2),
            "chunks": total_chunks,
            "language": language or "en",
            "model": model or cloud_speech.asr_model(),
            "truncated": truncated,
            "script_chars": len(text),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Document persistence
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _transcript_filename(filename: str) -> str:
    base = os.path.basename(str(filename or "").replace("\\", "/")).strip()
    base = re.sub(r"[\x00-\x1f\x7f]", "", _LONG_DASH_RE.sub("-", base))
    stem = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", base).strip(" .") or "Audio"
    return (stem[:170] + ".txt")


def process_audio_file(input_path: str, filename: str, mime: str = "", *,
                       raw_sha256: str = "", progress: Optional[Callable[[int], None]] = None,
                       cancel_event: Optional[threading.Event] = None,
                       quota_gate: Optional[Callable[[int], Tuple[bool, str]]] = None,
                       save: bool = True) -> Dict[str, Any]:
    """Transcribe one audio file and (by default) save its document.

    Returns ``{"ok": True, "document", "deduped", "created", "text", "meta", ...}``.
    """
    digest = str(raw_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        digest = _sha256_file(input_path)
    if save:
        try:
            prior = history_db.find_document_by_sha256(digest, include_text=False)
        except Exception:
            prior = None
        if prior and prior.get("id"):
            try:
                history_db.touch_documents([prior["id"]])
            except Exception:
                pass
            doc = history_db.get_document(prior["id"], include_text=False) or prior
            meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
            _report(progress, 100)
            return {
                "ok": True, "document": doc, "documents": doc, "deduped": True, "created": False,
                "text": "", "meta": meta,
                "duration_sec": meta.get("duration_sec", 0.0),
                "chunks": meta.get("chunks", 0),
                "language": meta.get("language", "en"),
                "model": meta.get("model", ""),
            }
    res = transcribe_audio_file(input_path, filename=filename, mime=mime, progress=progress,
                                cancel_event=cancel_event, quota_gate=quota_gate)
    file_bytes = 0
    try:
        file_bytes = os.path.getsize(input_path)
    except OSError:
        pass
    meta = {
        "source": "audio",
        "kind": "audio",
        "original_filename": os.path.basename(str(filename or "audio"))[:200],
        "mime": _clean_mime(mime),
        "duration_sec": res["duration_sec"],
        "chunks": res["chunks"],
        "language": res["language"],
        "model": res["model"],
        "asr_provider": "deepinfra",
        "chunk_seconds": CHUNK_SECONDS,
        "truncated": bool(res.get("truncated")),
    }
    if not save:
        return {"ok": True, "text": res["text"], "meta": meta, "duration_sec": res["duration_sec"],
                "chunks": res["chunks"], "language": res["language"], "model": res["model"]}
    _report(progress, 94)
    existing = None
    try:
        existing = history_db.find_document_by_sha256(digest, include_text=True)
    except Exception:
        existing = None
    if existing and existing.get("id"):
        try:
            history_db.touch_documents([existing["id"]])
        except Exception:
            pass
        doc = history_db.get_document(existing["id"], include_text=False) or existing
        _report(progress, 100)
        return {"ok": True, "document": doc, "documents": doc, "deduped": True, "created": False,
                "text": res["text"], "meta": meta, "duration_sec": res["duration_sec"],
                "chunks": res["chunks"], "language": res["language"], "model": res["model"]}
    saved = history_db.save_document(
        _transcript_filename(filename), "txt", res["text"], sha256=digest,
        bytes_len=file_bytes, mime=_clean_mime(mime) or "audio/wav",
        meta=meta, truncated=bool(res.get("truncated")), source="audio",
    )
    doc = (saved or {}).get("document") or {}
    _report(progress, 100)
    return {"ok": True, "document": doc, "documents": doc, "deduped": bool((saved or {}).get("deduped")),
            "created": bool((saved or {}).get("created")), "text": res["text"], "meta": meta,
            "duration_sec": res["duration_sec"], "chunks": res["chunks"],
            "language": res["language"], "model": res["model"]}


# ---------------------------------------------------------------------------
# In-memory fallback job registry + bounded worker pool
# ---------------------------------------------------------------------------

_JOBS_LOCK = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_QUEUE: "queue.Queue[str]" = queue.Queue()
_WORKERS: List[threading.Thread] = []
_WORKERS_LOCK = threading.Lock()
_JOB_TTL_SEC = 3600.0
_TERMINAL = ("ready", "failed", "cancelled")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _job_public(job: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "id": str(job.get("id") or ""),
        "job_id": str(job.get("id") or ""),
        "kind": "audio_ingest",
        "status": str(job.get("status") or "queued"),
        "progress": int(job.get("progress") or 0),
        "error": str(job.get("error") or ""),
        "filename": str(job.get("filename") or ""),
        "bytes": int(job.get("bytes") or 0),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "finished_at": job.get("finished_at"),
    }
    if job.get("status") == "running":
        out["status"] = "running"
    result = job.get("result")
    if isinstance(result, dict):
        out["result"] = result
        if result.get("document_id"):
            out["document_id"] = result.get("document_id")
            out["document"] = result.get("document")
        for key in ("duration_sec", "chunks", "language", "model"):
            if key in result:
                out[key] = result[key]
    return out


def _prune_jobs_locked(now: float) -> None:
    if len(_JOBS) < 200:
        return
    stale = []
    for jid, job in _JOBS.items():
        if job.get("status") in _TERMINAL and (now - float(job.get("finished_ts") or job.get("created_ts") or now)) > _JOB_TTL_SEC:
            stale.append(jid)
    for jid in stale[: max(1, len(_JOBS) - 150)]:
        _JOBS.pop(jid, None)


def upload_dir() -> str:
    """Shared directory for pending audio uploads (visible to both web and worker containers)."""
    configured = str(os.environ.get("ZIVO_AUDIO_UPLOAD_DIR") or "").strip()
    if configured:
        os.makedirs(configured, exist_ok=True)
        return configured
    return tempfile.gettempdir()


def prune_stale_uploads(max_age_sec: Optional[float] = None) -> int:
    """Delete abandoned ``zivo_audio_up*`` temp files older than ``max_age_sec``."""
    if max_age_sec is None:
        raw = str(os.environ.get("ZIVO_AUDIO_UPLOAD_TTL_SEC") or "86400").strip()
        try:
            max_age_sec = float(raw)
        except (TypeError, ValueError):
            max_age_sec = 86400.0
    ttl = max(60.0, float(max_age_sec))
    base = upload_dir()
    cutoff = time.time() - ttl
    removed = 0
    try:
        entries = list(os.scandir(base))
    except OSError:
        return 0
    for ent in entries:
        try:
            if not ent.is_file(follow_symlinks=False):
                continue
            if "zivo_audio_up" not in ent.name:
                continue
            if ent.stat(follow_symlinks=False).st_mtime < cutoff:
                os.remove(ent.path)
                removed += 1
        except OSError:
            continue
    return removed


def _max_active_per_tenant() -> int:
    raw = str(os.environ.get("ZIVO_AUDIO_MAX_PER_TENANT") or "1").strip()
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = 1
    return max(1, min(val, 8))


def _active_job_for_tenant_locked(tenant_key: str) -> Optional[Dict[str, Any]]:
    active = [
        job for job in _JOBS.values()
        if job.get("tenant") == tenant_key and job.get("status") in ("queued", "running") and not job.get("cancel_event").is_set()
    ]
    return active[0] if len(active) >= _max_active_per_tenant() else None


def _db_active_audio_job(tenant_key: str) -> Optional[Dict[str, Any]]:
    try:
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE kind = 'audio_ingest' AND status IN ('pending', 'running') "
                "ORDER BY created_at DESC LIMIT %s",
                (_max_active_per_tenant(),),
            ).fetchall()
        if len(rows) >= _max_active_per_tenant():
            return dict(rows[0])
        return None
    except Exception:
        return None


def _set_job(job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        job.update(fields)
        job["updated_at"] = _now_iso()
        return dict(job)


def _update_progress(job_id: str, pct: int) -> None:
    _set_job(job_id, progress=max(0, min(100, int(pct))))


def _worker_loop() -> None:
    while True:
        job_id = _QUEUE.get()
        try:
            _run_queued_job(job_id)
        except Exception as exc:  # pragma: no cover - defensive
            print("[audio] worker error job=%s: %r" % (job_id, exc), flush=True)
            _set_job(job_id, status="failed", error="Audio transcription failed unexpectedly.", finished_at=_now_iso(), finished_ts=time.time())
        finally:
            try:
                _QUEUE.task_done()
            except Exception:
                pass


def _ensure_workers() -> None:
    with _WORKERS_LOCK:
        alive = [t for t in _WORKERS if t.is_alive()]
        if alive:
            _WORKERS[:] = alive
            return
        try:
            count = int(os.environ.get("ZIVO_AUDIO_WORKERS") or DEFAULT_AUDIO_WORKERS)
        except (TypeError, ValueError):
            count = DEFAULT_AUDIO_WORKERS
        count = max(1, min(count, 8))
        _WORKERS.clear()
        for i in range(count):
            t = threading.Thread(target=_worker_loop, name="zivo-audio-%d" % i, daemon=True)
            t.start()
            _WORKERS.append(t)


def _run_queued_job(job_id: str) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        if job.get("status") == "cancelled" or job.get("cancel_event").is_set():
            job["status"] = "cancelled"
            job["error"] = job.get("error") or "Cancelled"
            job["updated_at"] = _now_iso()
            job["finished_at"] = job["updated_at"]
            job["finished_ts"] = time.time()
            _cleanup_job_temp(job)
            return
        job["status"] = "running"
        job["started_at"] = _now_iso()
        job["updated_at"] = job["started_at"]
        tenant_key = str(job.get("tenant") or "public")
        input_path = str(job.get("input_path") or "")
        filename = str(job.get("filename") or "audio")
        mime = str(job.get("mime") or "")
        raw_sha256 = str(job.get("raw_sha256") or "")
        cancel_event = job.get("cancel_event")
        bytes_len = int(job.get("bytes") or 0)
    tokens = tenant.activate(tenant_key, None)
    try:
        def progress_cb(pct: int) -> None:
            _set_job(job_id, progress=max(0, min(100, int(pct))))

        res = process_audio_file(
            input_path, filename, mime, raw_sha256=raw_sha256, progress=progress_cb,
            cancel_event=cancel_event, save=True,
        )
        doc = res.get("document") or {}
        result = {
            "document_id": doc.get("id") or "",
            "document": _job_result_document(doc),
            "deduped": bool(res.get("deduped")),
            "duration_sec": res.get("duration_sec"),
            "chunks": res.get("chunks"),
            "language": res.get("language"),
            "model": res.get("model"),
        }
        with _JOBS_LOCK:
            cur = _JOBS.get(job_id)
            if cur and cancel_event is not None and cancel_event.is_set():
                cur["status"] = "cancelled"
                cur["error"] = "Cancelled"
            else:
                if cur:
                    cur["status"] = "ready"
                    cur["progress"] = 100
                    cur["error"] = ""
                    cur["result"] = result
            if cur:
                cur["finished_at"] = _now_iso()
                cur["finished_ts"] = time.time()
                cur["updated_at"] = cur["finished_at"]
    except AudioCancelled:
        with _JOBS_LOCK:
            cur = _JOBS.get(job_id)
            if cur:
                cur["status"] = "cancelled"
                cur["error"] = "Cancelled"
                cur["finished_at"] = _now_iso()
                cur["finished_ts"] = time.time()
                cur["updated_at"] = cur["finished_at"]
    except AudioError as exc:
        with _JOBS_LOCK:
            cur = _JOBS.get(job_id)
            if cur:
                cur["status"] = "failed"
                cur["error"] = str(exc)[:400]
                cur["error_code"] = exc.code
                cur["finished_at"] = _now_iso()
                cur["finished_ts"] = time.time()
                cur["updated_at"] = cur["finished_at"]
    except Exception as exc:
        with _JOBS_LOCK:
            cur = _JOBS.get(job_id)
            if cur:
                cur["status"] = "failed"
                cur["error"] = "Audio transcription failed: " + str(exc)[:240]
                cur["finished_at"] = _now_iso()
                cur["finished_ts"] = time.time()
                cur["updated_at"] = cur["finished_at"]
    finally:
        tenant.reset(tokens)
        with _JOBS_LOCK:
            cur = _JOBS.get(job_id)
            if cur:
                _cleanup_job_temp(cur)
                cur.pop("input_path", None)


def _cleanup_job_temp(job: Dict[str, Any]) -> None:
    path = job.pop("input_path", None)
    if path:
        try:
            os.remove(str(path))
        except OSError:
            pass


_ENQUEUE_LOCK = threading.Lock()


def enqueue_audio_job(input_path: str, filename: str, mime: str = "", *,
                      tenant_key: Optional[str] = None, raw_sha256: str = "",
                      size_bytes: Optional[int] = None) -> Dict[str, Any]:
    """Queue one audio transcription job (one active per tenant). Takes ownership of input_path."""
    key = tenant_key or tenant.current_schema()
    if not input_path or not os.path.isfile(input_path):
        raise AudioError("The audio upload was missing.", code="audio_missing", http_status=400)
    err = audio_availability_error()
    if err:
        raise AudioUnavailableError(err)
    now = time.time()
    try:
        size_val = int(size_bytes if size_bytes is not None else os.path.getsize(input_path))
    except OSError:
        size_val = 0
    clean_name = os.path.basename(str(filename or "audio"))[:200]
    clean_mime = str(mime or "")[:80]
    digest = str(raw_sha256 or "").lower()[:64]
    # Preferred path: durable job_runner when available.
    jr = _job_runner()
    if jr is not None:
        with _ENQUEUE_LOCK:
            active = _db_active_audio_job(key)
            if active:
                raise AudioBusyError("An audio transcription is already running in this workspace. Wait for it to finish or cancel it.")
            if not register_job_handlers():
                jr = None
            if jr is not None:
                payload = {
                    "input_path": input_path,
                    "filename": clean_name,
                    "mime": clean_mime,
                    "raw_sha256": digest,
                    "bytes": size_val,
                }
                try:
                    deadline_sec = max(900.0, min(6.0 * 86400.0, max_audio_minutes() * 75.0 + 300.0))
                    job = jr.submit(key, "audio_ingest", payload, deadline_sec=deadline_sec)
                except RuntimeError as exc:
                    if "queue_full" in str(exc):
                        raise AudioBusyError("The job queue is full. Wait for a running job to finish and try again.")
                    raise
                return {"ok": True, "id": job.get("id"), "job_id": job.get("id"),
                        "status": "queued", "job": job}
    # Fallback: bounded in-process background workers + in-memory registry.
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        _prune_jobs_locked(now)
        active = _active_job_for_tenant_locked(key)
        if active:
            raise AudioBusyError("An audio transcription is already running for %s. Wait for it to finish or cancel it." % (active.get("filename") or "this workspace"))
        job = {
            "id": job_id,
            "tenant": key,
            "kind": "audio_ingest",
            "status": "queued",
            "progress": 0,
            "error": "",
            "filename": clean_name,
            "mime": clean_mime,
            "bytes": size_val,
            "raw_sha256": digest,
            "input_path": input_path,
            "cancel_event": threading.Event(),
            "result": None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "created_ts": now,
        }
        _JOBS[job_id] = job
        pub = _job_public(job)
    if _db_active_audio_job(key):
        # Another job runner has an active audio job for this tenant; roll back.
        with _JOBS_LOCK:
            _JOBS.pop(job_id, None)
        raise AudioBusyError("An audio transcription is already running in this workspace. Wait for it to finish or cancel it.")
    _ensure_workers()
    _QUEUE.put(job_id)
    return {"ok": True, "id": job_id, "job_id": job_id, "status": "queued", "job": pub}


def get_audio_job(job_id: Any, tenant_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    jid = str(job_id or "").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", jid):
        return None
    key = tenant_key or tenant.current_schema()
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if not job or job.get("tenant") != key:
            return None
        return _job_public(job)


def cancel_audio_job(job_id: Any, tenant_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    jid = str(job_id or "").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", jid):
        return None
    key = tenant_key or tenant.current_schema()
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if not job or job.get("tenant") != key:
            return None
        if job.get("status") in _TERMINAL:
            return _job_public(job)
        ev = job.get("cancel_event")
        if ev is not None:
            ev.set()
        if job.get("status") == "queued":
            job["status"] = "cancelled"
            job["error"] = "Cancelled"
            job["finished_at"] = _now_iso()
            job["finished_ts"] = time.time()
            job["updated_at"] = job["finished_at"]
            _cleanup_job_temp(job)
        return _job_public(job)


def shutdown_audio_workers() -> None:
    """Cancel queued/running fallback audio jobs (used on tests/drain)."""
    with _JOBS_LOCK:
        for job in _JOBS.values():
            if job.get("status") in ("queued", "running"):
                ev = job.get("cancel_event")
                if ev is not None:
                    ev.set()
                job["status"] = "cancelled"
                job["error"] = "Cancelled"
                job["finished_at"] = _now_iso()
                job["finished_ts"] = time.time()
                job["updated_at"] = job["finished_at"]
                _cleanup_job_temp(job)


def reset_audio_jobs() -> None:
    """Clear the in-memory job registry (tests only)."""
    with _JOBS_LOCK:
        for job in list(_JOBS.values()):
            _cleanup_job_temp(job)
        _JOBS.clear()


# ---------------------------------------------------------------------------
# Optional job_runner integration helpers (lazy import; fallback stays default)
# ---------------------------------------------------------------------------

_JOB_RUNNER_MOD = "unchecked"


def _job_runner():
    """Lazy import of job_runner; returns module or None."""
    global _JOB_RUNNER_MOD
    if _JOB_RUNNER_MOD != "unchecked":
        return _JOB_RUNNER_MOD
    try:
        import job_runner  # type: ignore
        _JOB_RUNNER_MOD = job_runner
    except Exception:
        _JOB_RUNNER_MOD = None
    return _JOB_RUNNER_MOD


def reset_job_runner_cache() -> None:
    """Forget the cached job_runner import (tests)."""
    global _JOB_RUNNER_MOD
    _JOB_RUNNER_MOD = "unchecked"


def _job_result_document(doc: Any) -> Dict[str, Any]:
    """Document summary for job results (omit full text to stay under the result size cap)."""
    if not isinstance(doc, dict):
        return {}
    out = {k: v for k, v in doc.items() if k != "text"}
    out["preview"] = str(doc.get("preview") or "")[:280]
    return out


def _job_runner_handler(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    """job_runner handler: payload carries input_path/filename/mime/raw_sha256."""
    data = payload if isinstance(payload, dict) else {}
    input_path = str(data.get("input_path") or "")
    filename = str(data.get("filename") or "audio")
    mime = str(data.get("mime") or "")
    raw_sha256 = str(data.get("raw_sha256") or "")
    cancel_event = getattr(ctx, "cancel_event", None)
    progress_fn = getattr(ctx, "update_progress", None)
    try:
        def progress(pct: int) -> None:
            if callable(progress_fn):
                try:
                    progress_fn(int(pct))
                except Exception:
                    pass
        res = process_audio_file(
            input_path, filename, mime, raw_sha256=raw_sha256, progress=progress,
            cancel_event=cancel_event if hasattr(cancel_event, "is_set") else None, save=True,
        )
        doc = res.get("document") or {}
        return {
            "document_id": doc.get("id") or "",
            "document": _job_result_document(doc),
            "deduped": bool(res.get("deduped")),
            "duration_sec": res.get("duration_sec"),
            "chunks": res.get("chunks"),
            "language": res.get("language"),
            "model": res.get("model"),
        }
    except AudioCancelled:
        raise RuntimeError("Audio transcription was cancelled.")
    except AudioError as exc:
        raise RuntimeError(str(exc)[:300]) from exc
    except Exception as exc:
        raise RuntimeError("Audio transcription failed: " + str(exc)[:240]) from exc
    finally:
        if input_path:
            try:
                os.remove(input_path)
            except OSError:
                pass


def register_job_handlers() -> bool:
    """Register the audio_ingest handler with job_runner when available."""
    jr = _job_runner()
    if jr is None:
        return False
    try:
        if getattr(jr, "has_handler", lambda _k: False)("audio_ingest"):
            return True
        jr.register_handler("audio_ingest", _job_runner_handler)
        return True
    except Exception:
        return False


def audio_job_handler(payload: Any, cancel_event: Any = None, **kwargs: Any) -> Dict[str, Any]:
    """Compatibility wrapper for callers that invoke the handler directly."""
    class _Ctx:
        def __init__(self, ev: Any):
            self.cancel_event = ev

        def update_progress(self, pct: int) -> None:
            cb = kwargs.get("progress")
            if callable(cb):
                try:
                    cb(int(pct))
                except Exception:
                    pass
    return _job_runner_handler(str(kwargs.get("schema") or ""), payload, _Ctx(cancel_event))
