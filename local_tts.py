#!/usr/bin/env python3
"""On-device speech synthesis with Neuphonic's NeuTTS Mini 1 (no TTS API calls).

NeuTTS Mini 1 is a 37M-parameter speech model plus a 10.7M audio decoder that
speaks nine languages on a phone or server CPU. The `neutts` wheel carries the
ggml engine, text front-end (ICU), built-in voices and data; two quantized GGUF
files (~80 MB) provide the weights from https://huggingface.co/neuphonic/neutts-mini-1.

This module loads the model once, keeps one instance per process, and exposes the
same batch helpers the app previously used for its cloud TTS API:

    tts_provider() / tts_model() / tts_label() / tts_available() / unavailable_reason()
    voice_for(voice, lang) / language_for(lang) / supported_language(lang)
    tts_synthesize(text, speed=1.0, voice=None, lang=None) -> (audio_b64, elapsed_sec, duration_sec)

Audio is mono 16-bit PCM WAV at 24 kHz (the same shape the cloud API returned).
Everything runs locally: no credentials, no network calls and the model's usage
telemetry is disabled. Speed changes use ffmpeg's pitch-preserving `atempo`
filter when ffmpeg is available.

Runtime layout (override with env):
    ZIVO_NEUTTS_MODEL_DIR       default: <repo>/vendor/neutts/models
    ZIVO_NEUTTS_THREADS         default: min(4, CPU count)
    ZIVO_NEUTTS_NEURAL_ENGINE   default: background (Mac: use Core ML when present)
Model files (downloaded by scripts/setup_neutts.sh):
    neutts-backbone-q8_0.gguf
    neutts-decoder-q8_0.gguf
"""
from __future__ import annotations

import base64
import importlib.util
import io
import math
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Any, List, Optional, Tuple

import numpy as np

SAMPLE_RATE = 24000
MODEL_ID = "neuphonic/neutts-mini-1"
REQUIRED_FILES = ("neutts-backbone-q8_0.gguf", "neutts-decoder-q8_0.gguf")

DEFAULT_VOICE = "arthur"
DEFAULT_LANG = "en"
MIN_SPEED = 0.5
MAX_SPEED = 2.0

# Built-in NeuTTS Mini 1 voices, first one is the default per language.
VOICES_BY_LANGUAGE = {
    "en": ("arthur", "nora"),
    "es": ("javier", "valeria"),
    "fr": ("camille", "louis", "elise"),
    "de": ("jonas", "lena"),
    "pt": ("rafael", "sofia"),
    "it": ("giulia", "luca"),
    "ko": ("minji", "junho"),
    "zh": ("wei", "lin", "jun"),
    "ja": ("haruka", "ren"),
}
SUPPORTED_LANGUAGES = tuple(VOICES_BY_LANGUAGE)
_BUILTIN_VOICES = {name for names in VOICES_BY_LANGUAGE.values() for name in names}

# Zivo's former cloud voice ids and legacy profile values still resolve.
VOICE_ALIASES = {
    "mia": "nora",
    "af_heart": "nora",
    "chloe": "nora",
    "hf_alpha": "nora",
    "milo": "arthur",
    "hm_omega": "arthur",
    "dean": "arthur",
}

# NeuTTS limits: a call speaks at most ~30 s and takes up to 2,000 characters
# (600 without a space, such as Chinese or Japanese). Long text is batched on
# sentence/clause boundaries so every call stays inside those limits.
_SENTENCE_CHARS = 350
_SENTENCE_CHARS_NO_SPACE = 120
_BATCH_CHARS = 1900
_BATCH_CHARS_NO_SPACE = 560
_BATCH_GAP_SEC = 0.12
_ATEMPO_TIMEOUT_SEC = 60


class TtsError(RuntimeError):
    """Readable local TTS failure (never includes credentials or text)."""


# Backwards-friendly alias for callers migrating from CloudSpeechError.
LocalTtsError = TtsError

_MODEL: Any = None
_LOAD_LOCK = threading.RLock()
_FFMPEG_WARNED = False


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name) or default).strip()


def model_dir() -> str:
    override = _env("ZIVO_NEUTTS_MODEL_DIR")
    if override:
        return override
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "neutts", "models")


def _threads() -> int:
    raw = _env("ZIVO_NEUTTS_THREADS")
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except (TypeError, ValueError):
            pass
    try:
        cpus = int(os.cpu_count() or 1)
    except Exception:
        cpus = 1
    return max(1, min(4, cpus))


def _neural_engine() -> str:
    value = _env("ZIVO_NEUTTS_NEURAL_ENGINE", "background").lower()
    return value if value in ("background", "wait", "off") else "background"


def tts_provider() -> str:
    return "neutts"


def tts_model() -> str:
    return MODEL_ID


def tts_label() -> str:
    return "neutts:" + MODEL_ID


def _missing_files() -> List[str]:
    folder = model_dir()
    return [name for name in REQUIRED_FILES
            if not (os.path.isfile(os.path.join(folder, name)) and os.path.getsize(os.path.join(folder, name)) > 0)]


def unavailable_reason() -> str:
    """Why local NeuTTS is unavailable, or '' when ready."""
    try:
        if importlib.util.find_spec("neutts") is None:
            return "The neutts package is not installed on this server."
    except Exception:
        return "The neutts package is not installed on this server."
    missing = _missing_files()
    if missing:
        return "NeuTTS model files are missing: %s (run scripts/setup_neutts.sh)" % ", ".join(missing)
    return ""


def tts_available() -> bool:
    return unavailable_reason() == ""


# ---------------------------------------------------------------------------
# Voices and languages
# ---------------------------------------------------------------------------

def _base_lang(lang: Any) -> str:
    raw = str(lang or "").strip().lower().replace("_", "-")
    return raw.split("-", 1)[0] if raw else ""


def supported_language(lang: Any) -> bool:
    return _base_lang(lang) in SUPPORTED_LANGUAGES


def language_for(lang: Any) -> str:
    """Map an app language tag onto a NeuTTS language, falling back to English."""
    base = _base_lang(lang)
    return base if base in SUPPORTED_LANGUAGES else DEFAULT_LANG


def voice_for(voice: Any = None, lang: Any = None) -> str:
    """Map a Zivo voice preference onto a NeuTTS Mini 1 built-in speaker."""
    raw = str(voice or "").strip().lower()
    if raw in VOICE_ALIASES:
        return VOICE_ALIASES[raw]
    if raw in _BUILTIN_VOICES:
        return raw
    voices = VOICES_BY_LANGUAGE.get(_base_lang(lang))
    if voices:
        return voices[0]
    return DEFAULT_VOICE


# ---------------------------------------------------------------------------
# Model lifecycle
# ---------------------------------------------------------------------------

def _short(exc: BaseException) -> str:
    return str(exc or type(exc).__name__).strip().replace("\n", " ")[:240]


def _get_model() -> Any:
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    with _LOAD_LOCK:
        if _MODEL is not None:
            return _MODEL
        reason = unavailable_reason()
        if reason:
            raise TtsError(reason)
        try:
            from neutts import NeuTTSMini
        except Exception as exc:
            raise TtsError("NeuTTS could not be imported: " + _short(exc)) from None
        try:
            model = NeuTTSMini(
                model_dir(),
                language=DEFAULT_LANG,
                n_threads=_threads(),
                neural_engine=_neural_engine(),
                telemetry=False,
            )
        except Exception as exc:
            raise TtsError("NeuTTS could not load the model: " + _short(exc)) from None
        _MODEL = model
        return model


def reset_cache() -> None:
    """Drop the loaded model (tests / hot reconfiguration)."""
    global _MODEL
    with _LOAD_LOCK:
        model, _MODEL = _MODEL, None
    if model is not None and hasattr(model, "close"):
        try:
            model.close()
        except Exception:
            pass


def _warmup_model() -> Any:
    return _get_model()


# ---------------------------------------------------------------------------
# Text batching
# ---------------------------------------------------------------------------

def _chunks(text: str, limit: int) -> List[str]:
    """Split text into <=limit pieces, preferring clause then word boundaries."""
    rest = str(text or "").strip()
    if not rest:
        return []
    if len(rest) <= limit:
        return [rest]
    out: List[str] = []
    while len(rest) > limit:
        window = rest[:limit]
        cut = max(window.rfind(ch) for ch in ",;:，、；：")
        if cut < limit * 0.4:
            cut = window.rfind(" ")
        if cut < limit * 0.4:
            cut = limit - 1
        piece = rest[:cut + 1].strip()
        if piece:
            out.append(piece)
        rest = rest[cut + 1:].strip()
    if rest:
        out.append(rest)
    return out


def _split_sentences(text: str) -> List[str]:
    try:
        import tts_cache
        sentences = tts_cache.split_sentences(text)
        if sentences:
            return [s for s in sentences if str(s or "").strip()]
    except Exception:
        pass
    return [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+", text) if s.strip()] or [text]


def _text_batches(text: str) -> List[str]:
    """Group text into calls inside NeuTTS limits without cutting sentences short."""
    s = str(text or "").strip()
    if not s:
        return []
    units: List[Tuple[str, bool]] = []
    for sentence in _split_sentences(s):
        spaced = bool(re.search(r"\s", sentence))
        limit = _SENTENCE_CHARS if spaced else _SENTENCE_CHARS_NO_SPACE
        for piece in _chunks(sentence, limit):
            units.append((piece, spaced))
    batches: List[str] = []
    buf = ""
    buf_spaced = False
    for piece, spaced in units:
        if buf and spaced != buf_spaced:
            batches.append(buf)
            buf = ""
        sep = " " if spaced else ""
        candidate = (buf + sep + piece) if buf else piece
        limit = _BATCH_CHARS if spaced else _BATCH_CHARS_NO_SPACE
        if buf and len(candidate) > limit:
            batches.append(buf)
            buf = piece
        else:
            buf = candidate
        buf_spaced = spaced
    if buf:
        batches.append(buf)
    return batches or [s]


# ---------------------------------------------------------------------------
# Synthesis helpers
# ---------------------------------------------------------------------------

def _clamp_speed(speed: Any) -> float:
    try:
        spd = float(speed if speed is not None else 1.0)
    except (TypeError, ValueError):
        spd = 1.0
    if not math.isfinite(spd):
        spd = 1.0
    return round(max(MIN_SPEED, min(MAX_SPEED, spd)), 2)


def _synth_samples(model: Any, text: str, speaker: str, language: str) -> np.ndarray:
    batches = _text_batches(text)
    parts: List[np.ndarray] = []
    gap = np.zeros(int(SAMPLE_RATE * _BATCH_GAP_SEC), dtype=np.float32)
    for batch in batches:
        chunks: List[np.ndarray] = []
        try:
            for chunk in model.infer_stream(batch, speaker=speaker, language=language, sentences=True):
                arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
                if arr.size:
                    chunks.append(arr)
        except TtsError:
            raise
        except Exception as exc:
            raise TtsError("NeuTTS synthesis failed: " + _short(exc)) from None
        if not chunks:
            raise TtsError("NeuTTS returned no audio")
        if parts:
            parts.append(gap)
        parts.append(np.concatenate(chunks))
    if not parts:
        raise TtsError("NeuTTS returned no audio")
    return np.concatenate(parts)


def _encode_wav(samples: np.ndarray) -> bytes:
    try:
        import soundfile as sf
    except Exception as exc:
        raise TtsError("soundfile is not installed: " + _short(exc)) from None
    buf = io.BytesIO()
    clipped = np.clip(np.asarray(samples, dtype=np.float32).reshape(-1), -1.0, 1.0)
    try:
        sf.write(buf, clipped, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    except Exception as exc:
        raise TtsError("Could not encode NeuTTS audio: " + _short(exc)) from None
    return buf.getvalue()


def _wav_duration(raw: bytes) -> float:
    try:
        import soundfile as sf
        return float(sf.info(io.BytesIO(raw)).duration or 0.0)
    except Exception:
        return 0.0


def _apply_tempo(raw: bytes, speed: float) -> bytes:
    """Change playback speed without changing pitch through ffmpeg's atempo filter."""
    global _FFMPEG_WARNED
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        if not _FFMPEG_WARNED:
            print("[tts] ffmpeg not found; NeuTTS speed changes are skipped", flush=True)
            _FFMPEG_WARNED = True
        return raw
    cmd = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", "pipe:0",
        "-filter:a", "atempo=%.4f" % speed,
        "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
        "-f", "wav", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=_ATEMPO_TIMEOUT_SEC, check=False)
    except Exception as exc:
        print("[tts] ffmpeg atempo failed: %s" % _short(exc), flush=True)
        return raw
    if proc.returncode != 0 or not (proc.stdout or b"").startswith(b"RIFF"):
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["failed"]
        print("[tts] ffmpeg atempo failed: %s" % str(detail[0])[:160], flush=True)
        return raw
    return proc.stdout


def tts_synthesize(text: str, speed: float = 1.0, voice: Optional[str] = None,
                   lang: Optional[str] = None) -> Tuple[str, float, float]:
    """Synthesize speech locally with NeuTTS Mini 1.

    Returns (audio_b64, elapsed_sec, duration_sec). The audio is a 24 kHz mono
    PCM16 WAV (base64-encoded, without a data-URL prefix).
    """
    if not isinstance(text, str) or not text.strip():
        raise TtsError("no text to synthesize")
    spd = _clamp_speed(speed)
    speaker = voice_for(voice, lang)
    language = language_for(lang)
    t0 = time.time()
    model = _get_model()
    samples = _synth_samples(model, text.strip(), speaker, language)
    raw = _encode_wav(samples)
    if abs(spd - 1.0) >= 0.005:
        raw = _apply_tempo(raw, spd)
    duration = _wav_duration(raw) or round(float(samples.size) / float(SAMPLE_RATE) / spd, 3)
    return base64.b64encode(raw).decode("ascii"), round(time.time() - t0, 3), round(float(duration), 3)
