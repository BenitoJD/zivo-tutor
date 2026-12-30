#!/usr/bin/env python3
"""On-device speech recognition with Telegram's TinyASR (no ASR API calls).

TinyASR is a Rust library with a C ABI (https://github.com/dkaraush/tinyasr)
and quantized INT4 Zipformer language packs (https://huggingface.co/TelegramMessenger/TinyASR).
This module loads the native shared library once, keeps one loaded model per
language pack, and exposes the same batch helpers the app previously used for
the DeepInfra ASR API:

    asr_provider() / asr_model() / asr_label() / asr_available()
    transcribe_bytes(raw, *, filename=..., mime=..., language=..., fast=...)
    transcribe_pcm(pcm, *, language=..., fast=...)

Audio is mono float32 at 16 kHz.  Everything runs locally: input decoding uses
ffmpeg only for compressed/resampled formats, language identification uses
TinyASR's bundled tinylid (optional), and no credentials or network are used.

Runtime layout (override with env):
    ZIVO_TINYASR_DIR          default: <repo>/vendor/tinyasr
    ZIVO_TINYASR_LIB          default: $ZIVO_TINYASR_DIR/lib/libtinyasr.{so,dylib}
    ZIVO_TINYASR_MODELS_DIR   default: $ZIVO_TINYASR_DIR/models
    ZIVO_TINYASR_THREADS      default: min(4, CPU count)
"""
from __future__ import annotations

import ctypes
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    import soundfile as sf
except Exception:  # pragma: no cover - soundfile is a core requirement
    sf = None

SAMPLE_RATE = 16000
DEFAULT_BEAM = 4
DEFAULT_ASR_MODEL = "TelegramMessenger/TinyASR"
VOICE_JOIN_RE = re.compile(r"\s+")

# App-supported language codes mapped onto the two shipped language packs.
# Both packs also recognise it/pt/ur; they are included for completeness.
PACK_BY_LANG: Dict[str, str] = {
    "en": "en-es-it-pt.tzf",
    "es": "en-es-it-pt.tzf",
    "it": "en-es-it-pt.tzf",
    "pt": "en-es-it-pt.tzf",
    "hi": "hi-mr-ur.tzf",
    "mr": "hi-mr-ur.tzf",
    "ur": "hi-mr-ur.tzf",
}
APP_LANGUAGES = ("en", "es", "hi", "mr")
VAD_FILE = "silero_vad.onnx"
LID_FILE = "tinylid.bin"
PARA_FILE = "tinypar.tpar"
REQUIRED_PACKS = ("en-es-it-pt.tzf", "hi-mr-ur.tzf")

_LANG_ALIASES = {
    "english": "en", "eng": "en",
    "spanish": "es", "espanol": "es", "español": "es", "castellano": "es", "esp": "es",
    "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi", "hin": "hi",
    "marathi": "mr", "मराठी": "mr", "mar": "mr",
    "italian": "it", "portuguese": "pt", "urdu": "ur",
}


class AsrError(RuntimeError):
    """Readable local ASR failure (never includes credentials or audio)."""


# Backwards-friendly alias used by callers migrating from CloudSpeechError.
TinyAsrError = AsrError


_LOCK = threading.RLock()
_LOAD_LOCK = threading.RLock()
_LIB_LOCK = threading.RLock()
_LIB: Any = None
_LIB_TRIED = False
_MODELS: Dict[Tuple[str, str], Tuple[Any, List[str]]] = {}
_LID: Any = None
_LID_KEY: Optional[Tuple[str, str]] = None
_LID_TRIED: set = set()
_UNPACK_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name) or default).strip()


def runtime_dir() -> str:
    override = _env("ZIVO_TINYASR_DIR")
    if override:
        return override
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "tinyasr")


def models_dir() -> str:
    override = _env("ZIVO_TINYASR_MODELS_DIR")
    if override:
        return override
    return os.path.join(runtime_dir(), "models")


def web_dir() -> str:
    """Directory holding browser WASM builds of TinyASR (built/fetched by setup)."""
    override = _env("ZIVO_TINYASR_WEB_DIR")
    if override:
        return override
    return os.path.join(runtime_dir(), "web")


# Strict allowlist for the browser asset route; never expose arbitrary files.
_CLIENT_ASSETS = {
    "tinyasr.wasm": ("web", "tinyasr.wasm"),
    "tinyasr-relaxed.wasm": ("web", "tinyasr-relaxed.wasm"),
    "silero_vad.onnx": ("model", "silero_vad.onnx"),
    "tinypar.tpar": ("model", "tinypar.tpar"),
    "en-es-it-pt.tzf": ("model", "en-es-it-pt.tzf"),
    "hi-mr-ur.tzf": ("model", "hi-mr-ur.tzf"),
}


def client_asset_path(name: str) -> Optional[str]:
    """Resolve one whitelisted browser asset (WASM build or model) on disk."""
    entry = _CLIENT_ASSETS.get(str(name or "").strip())
    if not entry:
        return None
    kind, filename = entry
    if kind == "model":
        return _materialize(filename)
    candidates = [
        os.path.join(web_dir(), filename),
        # Local dev fallback when only scripts/setup_tinyasr.sh's source checkout exists.
        os.path.join(runtime_dir(), "src", "web", filename),
    ]
    for path in candidates:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def lib_candidates() -> List[str]:
    override = _env("ZIVO_TINYASR_LIB")
    if override:
        return [override]
    out: List[str] = []
    base = os.path.join(runtime_dir(), "lib")
    names = ["libtinyasr.so", "libtinyasr.dylib", "tinyasr.dll", "libtinyasr.dll"]
    for name in names:
        out.append(os.path.join(base, name))
    # Also allow the library directly under the runtime dir (older local builds).
    for name in names:
        out.append(os.path.join(runtime_dir(), name))
    return out


def _threads() -> int:
    raw = _env("ZIVO_TINYASR_THREADS")
    if raw:
        try:
            return max(1, min(16, int(raw)))
        except (TypeError, ValueError):
            pass
    try:
        cpus = int(os.cpu_count() or 1)
    except Exception:
        cpus = 1
    return max(1, min(4, cpus))


def asr_provider() -> str:
    return "tinyasr"


def asr_model() -> str:
    return DEFAULT_ASR_MODEL


def asr_label() -> str:
    return "tinyasr:" + asr_model()


def normalise_language(raw: Any) -> str:
    """Map a language name or BCP-47 tag to a TinyASR-recognised code ('' if unknown)."""
    val = str(raw or "").strip().lower().replace("_", "-")
    if not val:
        return ""
    if val in _LANG_ALIASES:
        return _LANG_ALIASES[val]
    base = val.split("-", 1)[0]
    if base in _LANG_ALIASES:
        return _LANG_ALIASES[base]
    if base in PACK_BY_LANG:
        return base
    return ""


def _app_language(raw: Any) -> str:
    """Resolve to one of the app's four runtime languages, mirroring speech_packs fallback."""
    lang = normalise_language(raw)
    if lang in APP_LANGUAGES:
        return lang
    if lang in PACK_BY_LANG:
        return lang
    return "en"


# ---------------------------------------------------------------------------
# Runtime files / native library
# ---------------------------------------------------------------------------

def _is_present(name: str) -> bool:
    """Cheap presence check (no decompression) for readiness probes."""
    d = models_dir()
    p = os.path.join(d, name)
    if os.path.isfile(p) and os.path.getsize(p) > 0:
        return True
    gz = p + ".gz"
    return os.path.isfile(gz) and os.path.getsize(gz) > 0


def _materialize(name: str) -> Optional[str]:
    """Return an uncompressed model file path, optionally unpacking a shipped .gz."""
    d = models_dir()
    path = os.path.join(d, name)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path
    gz = path + ".gz"
    if not (os.path.isfile(gz) and os.path.getsize(gz) > 0):
        return None
    # Prefer unpacking next to the .gz when writable; fall back to a temp cache
    # so read-only /app images still work if only .gz files were shipped.
    cache_dir = d
    try:
        probe = os.path.join(d, ".write_probe")
        with open(probe, "wb") as fh:
            fh.write(b"")
        os.remove(probe)
    except OSError:
        cache_dir = os.path.join(tempfile.gettempdir(), "zivo-tinyasr-models")
        os.makedirs(cache_dir, exist_ok=True)
    target = os.path.join(cache_dir, name)
    with _UNPACK_LOCK:
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            return target
        tmp = target + ".tmp.%d" % os.getpid()
        try:
            with gzip.open(gz, "rb") as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            os.replace(tmp, target)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
        return target


def _bind_lib(lib: Any) -> None:
    c = ctypes
    lib.tinyasr_version.argtypes = []
    lib.tinyasr_version.restype = c.c_uint32
    lib.tinyasr_load_file.argtypes = [c.c_char_p, c.c_char_p, c.c_char_p, c.c_size_t]
    lib.tinyasr_load_file.restype = c.c_void_p
    lib.tinyasr_free.argtypes = [c.c_void_p]
    lib.tinyasr_free.restype = None
    lib.tinyasr_set_threads.argtypes = [c.c_void_p, c.c_uint32]
    lib.tinyasr_set_threads.restype = None
    lib.tinyasr_set_para_file.argtypes = [c.c_void_p, c.c_char_p, c.c_char_p, c.c_size_t]
    lib.tinyasr_set_para_file.restype = c.c_int
    lib.tinyasr_lang_count.argtypes = [c.c_void_p]
    lib.tinyasr_lang_count.restype = c.c_uint32
    lib.tinyasr_lang.argtypes = [c.c_void_p, c.c_uint32]
    lib.tinyasr_lang.restype = c.c_char_p
    lib.tinyasr_file_new.argtypes = [c.c_void_p, c.c_char_p, c.c_uint32, c.c_char_p, c.c_size_t]
    lib.tinyasr_file_new.restype = c.c_void_p
    lib.tinyasr_file_push.argtypes = [c.c_void_p, c.POINTER(c.c_float), c.c_size_t]
    lib.tinyasr_file_push.restype = None
    lib.tinyasr_file_finish.argtypes = [c.c_void_p]
    lib.tinyasr_file_finish.restype = None
    lib.tinyasr_file_next.argtypes = [c.c_void_p]
    lib.tinyasr_file_next.restype = c.c_char_p
    lib.tinyasr_file_free.argtypes = [c.c_void_p]
    lib.tinyasr_file_free.restype = None

    lib.tinylid_load.argtypes = [c.c_char_p, c.c_size_t]
    lib.tinylid_load.restype = c.c_void_p
    lib.tinylid_free.argtypes = [c.c_void_p]
    lib.tinylid_free.restype = None
    lib.tinylid_set_vad.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t]
    lib.tinylid_set_vad.restype = c.c_int32
    lib.tinylid_detect.argtypes = [
        c.c_void_p, c.POINTER(c.c_float), c.c_size_t, c.c_char_p,
        c.c_char_p, c.c_size_t, c.POINTER(c.c_float),
    ]
    lib.tinylid_detect.restype = c.c_int32


def _load_lib() -> Any:
    global _LIB, _LIB_TRIED
    if _LIB is not None:
        return _LIB
    with _LIB_LOCK:
        if _LIB is not None or _LIB_TRIED:
            return _LIB
        _LIB_TRIED = True
        for path in lib_candidates():
            if not path or not os.path.isfile(path):
                continue
            try:
                lib = ctypes.CDLL(path)
                _bind_lib(lib)
            except (OSError, AttributeError) as exc:
                print("[asr] TinyASR library unusable at %s: %s" % (path, str(exc)[:160]), flush=True)
                continue
            _LIB = lib
            return lib
        return None


def unavailable_reason() -> str:
    """Why local TinyASR is unavailable, or '' when ready."""
    if _load_lib() is None:
        return "TinyASR native library is not installed on this server."
    missing = [name for name in (*REQUIRED_PACKS, VAD_FILE) if not _is_present(name)]
    if missing:
        return "TinyASR model files are missing: " + ", ".join(missing)
    return ""


def asr_available() -> bool:
    return unavailable_reason() == ""


def reset_cache() -> None:
    """Clear loaded library/model caches (tests / hot reconfiguration)."""
    global _LIB, _LIB_TRIED, _LID, _LID_KEY
    with _LOCK:
        models = list(_MODELS.values())
        _MODELS.clear()
        lid = _LID
        _LID = None
        _LID_KEY = None
        _LID_TRIED.clear()
    lib = _LIB
    if lib is not None:
        for m, _langs in models:
            try:
                lib.tinyasr_free(m)
            except Exception:
                pass
        if lid is not None:
            try:
                lib.tinylid_free(lid)
            except Exception:
                pass
    with _LIB_LOCK:
        _LIB = None
        _LIB_TRIED = False


def _err_text(buf: Any) -> str:
    try:
        val = bytes(buf.value)
        return val.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def _get_model(lang: str) -> Tuple[Any, List[str], str]:
    """Return (models_ptr, model_languages, model_filename) for a language code."""
    filename = PACK_BY_LANG.get(lang)
    if not filename:
        raise AsrError("TinyASR does not have a language pack for %r" % (lang,))
    asr_path = _materialize(filename)
    vad_path = _materialize(VAD_FILE)
    if not asr_path:
        raise AsrError("TinyASR model pack is missing: " + filename)
    if not vad_path:
        raise AsrError("TinyASR VAD model is missing: " + VAD_FILE)
    key = (asr_path, vad_path)
    with _LOCK:
        entry = _MODELS.get(key)
        if entry is not None:
            return entry[0], entry[1], filename
    with _LOAD_LOCK:
        with _LOCK:
            entry = _MODELS.get(key)
            if entry is not None:
                return entry[0], entry[1], filename
        lib = _load_lib()
        if lib is None:
            raise AsrError("TinyASR native library is not installed on this server.")
        err = ctypes.create_string_buffer(512)
        m = lib.tinyasr_load_file(asr_path.encode("utf-8"), vad_path.encode("utf-8"), err, len(err))
        if not m:
            detail = _err_text(err) or "unknown load error"
            raise AsrError("TinyASR could not load %s: %s" % (filename, detail))
        try:
            lib.tinyasr_set_threads(m, ctypes.c_uint32(_threads()))
            para_path = _materialize(PARA_FILE)
            if para_path:
                perr = ctypes.create_string_buffer(512)
                if not lib.tinyasr_set_para_file(m, para_path.encode("utf-8"), perr, len(perr)):
                    print("[asr] TinyASR paragraph model skipped: %s" % (_err_text(perr) or "load error"), flush=True)
            count = int(lib.tinyasr_lang_count(m) or 0)
            langs: List[str] = []
            for i in range(count):
                raw = lib.tinyasr_lang(m, i)
                if raw:
                    langs.append(raw.decode("utf-8", "replace"))
        except Exception:
            try:
                lib.tinyasr_free(m)
            except Exception:
                pass
            raise
        entry_data = (m, langs)
        with _LOCK:
            _MODELS[key] = entry_data
        return m, langs, filename


def _candidates() -> str:
    """Language codes offered to tinylid, restricted to installed packs."""
    present: List[str] = []
    for lang in APP_LANGUAGES:
        if _is_present(PACK_BY_LANG[lang]):
            present.append(lang)
    # Include extra languages carried by an installed pack too, so tinylid does
    # not mislabel Italian/Portuguese/Urdu speech as one of the app languages.
    for lang, filename in PACK_BY_LANG.items():
        if lang not in present and _is_present(filename):
            present.append(lang)
    return ",".join(present)


def _get_lid() -> Optional[Any]:
    global _LID, _LID_KEY
    lib = _load_lib()
    if lib is None:
        return None
    lid_path = _materialize(LID_FILE)
    vad_path = _materialize(VAD_FILE)
    if not lid_path or not vad_path:
        return None
    key = (lid_path, vad_path)
    with _LOCK:
        if _LID is not None and _LID_KEY == key:
            return _LID
    with _LOAD_LOCK:
        with _LOCK:
            if _LID is not None and _LID_KEY == key:
                return _LID
        if key in _LID_TRIED:
            return None
        _LID_TRIED.add(key)
        try:
            model_bytes = open(lid_path, "rb").read()
            vad_bytes = open(vad_path, "rb").read()
            lid = lib.tinylid_load(model_bytes, len(model_bytes))
            if not lid:
                return None
            if lib.tinylid_set_vad(lid, vad_bytes, len(vad_bytes)) != 0:
                print("[asr] TinyASR tinylid VAD model rejected; language detection limited", flush=True)
            with _LOCK:
                _LID = lid
                _LID_KEY = key
            return lid
        except Exception as exc:
            print("[asr] TinyASR tinylid load failed: %s" % type(exc).__name__, flush=True)
            return None


def detect_language(pcm: Any) -> Optional[str]:
    """Return the spoken language code from tinylid, or None (no speech / unavailable)."""
    arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return None
    lib = _load_lib()
    lid = _get_lid()
    if lib is None or lid is None:
        return None
    candidates = _candidates()
    if not candidates:
        return None
    arr = np.ascontiguousarray(np.clip(arr, -1.0, 1.0), dtype=np.float32)
    try:
        lang_out = ctypes.create_string_buffer(32)
        prob = ctypes.c_float(0.0)
        rc = lib.tinylid_detect(
            lid,
            arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
            int(arr.size),
            candidates.encode("utf-8"),
            lang_out, len(lang_out),
            ctypes.byref(prob),
        )
        if rc != 1:
            return None
        code = lang_out.value.decode("utf-8", "replace").strip()
        return code if code in PACK_BY_LANG else None
    except Exception as exc:
        print("[asr] TinyASR tinylid detect failed: %s" % type(exc).__name__, flush=True)
        return None


def _resolve_language(pcm: np.ndarray, language: Optional[str]) -> str:
    lang = normalise_language(language)
    if lang and lang in PACK_BY_LANG and _is_present(PACK_BY_LANG[lang]):
        return lang
    if not lang and language not in (None, ""):
        # Unknown explicit language: mirror speech_packs' English fallback.
        return "en"
    detected = detect_language(pcm)
    if detected:
        return detected
    return "en"


# ---------------------------------------------------------------------------
# Audio helpers
# ---------------------------------------------------------------------------

def _decode_audio(raw: bytes, mime: str = "") -> np.ndarray:
    """Decode arbitrary audio bytes to mono 16 kHz float32 PCM locally."""
    if not raw:
        raise AsrError("no audio data to transcribe")
    # Fast path: RIFF/WAV at 16 kHz mono through libsndfile (no subprocess).
    if raw[:4] == b"RIFF" and sf is not None:
        try:
            data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=False)
            arr = np.asarray(data, dtype=np.float32)
            if arr.ndim > 1:
                arr = arr.mean(axis=1).astype(np.float32)
            if int(sr) == SAMPLE_RATE:
                return np.ascontiguousarray(arr, dtype=np.float32)
        except Exception:
            pass
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AsrError("ffmpeg is required to decode this audio format.")
    try:
        proc = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
             "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=max(30.0, min(600.0, len(raw) / 50000.0 + 30.0)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AsrError("Audio decoding timed out.")
    except Exception as exc:
        raise AsrError("Could not decode audio: " + type(exc).__name__)
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["decode failed"]
        raise AsrError("Could not decode audio: " + str(detail[0])[:160])
    arr = np.frombuffer(proc.stdout or b"", dtype="<f4").astype(np.float32, copy=True)
    if arr.size == 0:
        raise AsrError("no audio data to transcribe")
    return np.ascontiguousarray(arr, dtype=np.float32)


def _join_units(units: List[Dict[str, Any]]) -> str:
    out: List[str] = []
    for idx, item in enumerate(units):
        text = str(item.get("text") if item.get("text") is not None else item.get("word") or "")
        if not text:
            continue
        if idx > 0 and not item.get("join"):
            out.append(" ")
        out.append(text)
    return "".join(out).strip()


def _drain_pieces(lib: Any, f: Any, pieces: List[List[Dict[str, Any]]]) -> None:
    while True:
        raw = lib.tinyasr_file_next(f)
        if not raw:
            break
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise AsrError("TinyASR returned invalid JSON: " + type(exc).__name__)
        if isinstance(parsed, list) and parsed:
            pieces.append(parsed)


def _transcribe_pcm_lang(pcm: np.ndarray, lang: str, fast: bool) -> Dict[str, Any]:
    t0 = time.time()
    m, _langs, filename = _get_model(lang)
    lib = _load_lib()
    if lib is None:
        raise AsrError("TinyASR native library is not installed on this server.")
    beam = 1 if fast else DEFAULT_BEAM
    err = ctypes.create_string_buffer(512)
    f = lib.tinyasr_file_new(m, lang.encode("utf-8"), ctypes.c_uint32(beam), err, len(err))
    if not f:
        detail = _err_text(err) or "unknown error"
        raise AsrError("TinyASR could not start transcription: " + detail)
    pieces: List[List[Dict[str, Any]]] = []
    try:
        stride = SAMPLE_RATE * 10
        ptr_type = ctypes.POINTER(ctypes.c_float)
        for start in range(0, int(pcm.size), stride):
            chunk = np.ascontiguousarray(pcm[start:start + stride], dtype=np.float32)
            if chunk.size == 0:
                continue
            lib.tinyasr_file_push(f, chunk.ctypes.data_as(ptr_type), int(chunk.size))
            _drain_pieces(lib, f, pieces)
        lib.tinyasr_file_finish(f)
        _drain_pieces(lib, f, pieces)
    finally:
        try:
            lib.tinyasr_file_free(f)
        except Exception:
            pass

    words: List[Dict[str, Any]] = []
    segments: List[Dict[str, Any]] = []
    for piece in pieces:
        piece_units: List[Dict[str, Any]] = []
        for item in piece:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") if item.get("text") is not None else item.get("word") or "").strip()
            if not text:
                continue
            try:
                start = float(item.get("start") or 0.0)
                end = float(item.get("end") or 0.0)
            except (TypeError, ValueError):
                start, end = 0.0, 0.0
            join = bool(item.get("join", False))
            unit = {"word": text, "text": text, "start": round(start, 3), "end": round(end, 3), "join": join}
            words.append(unit)
            piece_units.append(unit)
        if piece_units:
            seg_text = VOICE_JOIN_RE.sub(" ", " ".join(u["text"] for u in piece_units)).strip()
            segments.append({
                "text": seg_text,
                "start": round(float(piece_units[0]["start"]), 3),
                "end": round(float(piece_units[-1]["end"]), 3),
            })

    return {
        "text": _join_units(words),
        "duration": round(float(pcm.size) / float(SAMPLE_RATE), 3),
        "language": lang,
        "words": words,
        "segments": segments,
        "secs": round(time.time() - t0, 3),
        "model": asr_model(),
        "request_id": None,
        "model_pack": filename,
    }


def transcribe_pcm(pcm: Any, *, language: Optional[str] = None, fast: bool = False) -> Dict[str, Any]:
    """Transcribe mono 16 kHz float32 PCM locally with TinyASR."""
    if pcm is None:
        raise AsrError("no audio data to transcribe")
    arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        raise AsrError("no audio data to transcribe")
    arr = np.ascontiguousarray(np.clip(arr, -1.0, 1.0), dtype=np.float32)
    lang = _resolve_language(arr, language)
    return _transcribe_pcm_lang(arr, lang, bool(fast))


def transcribe_bytes(raw: bytes, *, filename: str = "audio.wav", mime: str = "audio/wav",
                     language: Optional[str] = None, fast: bool = False) -> Dict[str, Any]:
    """Decode audio bytes with ffmpeg/libsndfile and transcribe locally with TinyASR."""
    if not raw:
        raise AsrError("no audio data to transcribe")
    pcm = _decode_audio(raw, mime or "")
    return transcribe_pcm(pcm, language=language, fast=fast)


def pcm16k_wav_bytes(pcm: Any) -> bytes:
    """Encode 16 kHz mono float32 PCM as a PCM16 WAV (debug/interop helper)."""
    if sf is None:
        raise AsrError("soundfile is not installed")
    arr = np.asarray(pcm, dtype="float32").reshape(-1)
    buf = io.BytesIO()
    sf.write(buf, arr, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()
