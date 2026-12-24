#!/usr/bin/env python3
"""Cloud speech adapters: DeepInfra Nemotron ASR + Xiaomi MiMo TTS (cloud only).

Zivo no longer loads local ASR/TTS models. All speech recognition and
synthesis goes through DeepInfra APIs and requires DEEPINFRA_API_KEY:

  DEEPINFRA_API_KEY=...                    (never commit; set in the environment)
  ZIVO_ASR_MODEL=nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b
  ZIVO_TTS_MODEL=XiaomiMiMo/MiMo-V2.5-tts
  ZIVO_TTS_VOICE=Mia                       (optional override for the MiMo voice)
  ZIVO_TTS_INSTRUCT=...                    (optional style instruction)
  DEEPINFRA_BASE_URL=https://api.deepinfra.com
  ZIVO_SPEECH_TIMEOUT=120                  (seconds, read timeout)
  ZIVO_SPEECH_RETRIES=1                    (extra attempts on transient errors)

Endpoints:
  ASR  POST {base}/v1/audio/transcriptions   multipart, OpenAI-compatible verbose_json
  TTS  POST {base}/v1/inference/XiaomiMiMo/MiMo-V2.5-tts  JSON, returns base64 WAV data URL
"""
from __future__ import annotations

import base64
import io
import os
import threading
import time
from urllib.parse import quote

import numpy as np
import requests
import soundfile as sf

DEFAULT_BASE_URL = "https://api.deepinfra.com"
DEFAULT_ASR_MODEL = "nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b"
DEFAULT_TTS_MODEL = "XiaomiMiMo/MiMo-V2.5-tts"
DEFAULT_TTS_VOICE = "Mia"
DEFAULT_TTS_INSTRUCT = "Speak in a warm, clear, friendly voice, like an engaging personal tutor."
_HTTP_LOCK = threading.Lock()
_HTTP_SESSION = None
# Zivo voice ids mapped onto MiMo-V2.5-tts built-in voices.
VOICE_MAP = {
    "af_heart": "Mia",   # US English female
    "hf_alpha": "Chloe",  # Hindi female pack -> English-capable female
    "hm_omega": "Milo",   # Hindi male pack -> English-capable male
}
MIMO_VOICES = ("mimo_default", "冰糖", "茉莉", "苏打", "白桦", "Mia", "Chloe", "Milo", "Dean")


class CloudSpeechError(RuntimeError):
    """Readable cloud speech failure (never includes credentials)."""


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name) or default).strip()


def api_key() -> str:
    return _env("DEEPINFRA_API_KEY") or _env("ZIVO_DEEPINFRA_API_KEY")


def base_url() -> str:
    return _env("DEEPINFRA_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def asr_model() -> str:
    return _env("ZIVO_ASR_MODEL", DEFAULT_ASR_MODEL)


def tts_model() -> str:
    return _env("ZIVO_TTS_MODEL", DEFAULT_TTS_MODEL)


def _timeout():
    raw = _env("ZIVO_SPEECH_TIMEOUT", "120")
    try:
        read = max(5.0, min(600.0, float(raw)))
    except (TypeError, ValueError):
        read = 120.0
    return (10.0, read)


def _retries() -> int:
    raw = _env("ZIVO_SPEECH_RETRIES", "1")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 1
    return max(0, min(3, n))


def asr_provider() -> str:
    """Speech is cloud-only: ASR is always DeepInfra Nemotron."""
    return "deepinfra"


def tts_provider() -> str:
    """Speech is cloud-only: TTS is always DeepInfra Xiaomi MiMo."""
    return "deepinfra"


def asr_available() -> bool:
    return bool(api_key())


def tts_available() -> bool:
    return bool(api_key())


def asr_label() -> str:
    return "deepinfra:" + asr_model()


def tts_label() -> str:
    return "deepinfra:" + tts_model()


def voice_for(voice=None, lang=None) -> str:
    """Map a Zivo voice preference onto a MiMo built-in voice."""
    override = _env("ZIVO_TTS_VOICE")
    if override:
        return override
    raw = str(voice or "").strip()
    for candidate in MIMO_VOICES:
        if candidate.lower() == raw.lower():
            return candidate
    v = raw.lower()
    if v in VOICE_MAP:
        return VOICE_MAP[v]
    lang_s = str(lang or "").strip().lower()
    if lang_s.startswith("zh"):
        return "冰糖"
    if lang_s.startswith("hi") or lang_s.startswith("mr"):
        return "茉莉"
    return DEFAULT_TTS_VOICE


def style_for(speed=1.0) -> str:
    override = _env("ZIVO_TTS_INSTRUCT")
    base = override or DEFAULT_TTS_INSTRUCT
    try:
        spd = float(speed)
    except (TypeError, ValueError):
        spd = 1.0
    if spd <= 0.85:
        return (base + " Speak slowly and clearly.").strip()
    if spd >= 1.75:
        return (base + " Speak at a very brisk, fast pace with lively energy and no long pauses.").strip()
    if spd >= 1.25:
        return (base + " Speak at a brisk, lively, fast pace with lively energy and no long pauses.").strip()
    if override:
        return base
    # Normal 1x delivery: cloud MiMo voices default to a slow, pause-heavy read.
    # Ask for a natural lively conversational pace without long pauses so 1x is
    # comfortable, while 1.25x-2x request progressively brisker/faster delivery.
    return (base + " Keep a natural, lively conversational pace with clear energy and no long pauses.").strip()


def _http_session():
    """Return one pooled requests.Session so speech calls reuse the TLS connection.

    A fresh HTTPS connection to DeepInfra costs roughly a second from the hosted
    VPS; reusing sockets cuts that out of the voice stop and reply paths.
    """
    global _HTTP_SESSION
    if _HTTP_SESSION is None:
        with _HTTP_LOCK:
            if _HTTP_SESSION is None:
                session = requests.Session()
                adapter = requests.adapters.HTTPAdapter(pool_connections=6, pool_maxsize=12, max_retries=0)
                session.mount("https://", adapter)
                session.mount("http://", adapter)
                _HTTP_SESSION = session
    return _HTTP_SESSION


def _http_post(url: str, **kwargs):
    return _http_session().post(url, **kwargs)


def _post(url: str, *, headers: dict, **kwargs):
    """POST with bounded retries on transient network/5xx/429 failures."""
    attempts = _retries() + 1
    last_err = None
    for attempt in range(attempts):
        try:
            resp = _http_post(url, headers=headers, timeout=_timeout(), **kwargs)
        except requests.RequestException as e:
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(0.4 * (attempt + 1))
                continue
            raise CloudSpeechError("Cloud speech request failed: %s" % type(e).__name__)
        if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
            time.sleep(0.4 * (attempt + 1))
            continue
        if resp.status_code >= 400:
            detail = str(getattr(resp, "text", "") or "")[:240].replace("\n", " ")
            raise CloudSpeechError("Cloud speech HTTP %d: %s" % (resp.status_code, detail))
        return resp
    raise CloudSpeechError("Cloud speech request failed: %s" % (last_err or "unknown error"))


def asr_auth_headers() -> dict:
    key = api_key()
    if not key:
        raise CloudSpeechError("DEEPINFRA_API_KEY is not set; configure the DeepInfra speech API key.")
    return {"Authorization": "Bearer " + key}


def transcribe_bytes(raw: bytes, *, filename: str = "audio.wav", mime: str = "audio/wav",
                     language: str | None = None, fast: bool = False) -> dict:
    """Transcribe one audio file via DeepInfra's OpenAI-compatible speech-to-text endpoint.

    The default model is Nemotron 3.5 ASR Streaming Multilingual, served by
    DeepInfra's file transcription endpoint with OpenAI-compatible
    ``verbose_json`` output (word and segment timestamps). ``fast=True`` asks
    for the compact JSON response without timestamps; live captions and the
    final live utterance only need text.

    Returns {text, duration, language, words, segments, secs, model, request_id}.
    """
    if not raw:
        raise CloudSpeechError("no audio data to transcribe")
    headers = asr_auth_headers()
    url = base_url() + "/v1/audio/transcriptions"
    files = [("file", (filename, raw, mime or "application/octet-stream"))]
    if fast:
        data = [
            ("model", asr_model()),
            ("response_format", "json"),
        ]
    else:
        data = [
            ("model", asr_model()),
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
        ]
    if language:
        data.append(("language", str(language)))
    t0 = time.time()
    resp = _post(url, headers=headers, files=files, data=data)
    try:
        payload = resp.json()
    except Exception:
        raise CloudSpeechError("Cloud ASR returned a non-JSON response")
    if not isinstance(payload, dict):
        raise CloudSpeechError("Cloud ASR returned an unexpected response")
    text = str(payload.get("text") or "").strip()
    try:
        duration = float(payload.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return {
        "text": text,
        "duration": duration,
        "language": payload.get("language"),
        "words": payload.get("words") if isinstance(payload.get("words"), list) else [],
        "segments": payload.get("segments") if isinstance(payload.get("segments"), list) else [],
        "secs": round(time.time() - t0, 3),
        "model": asr_model(),
        "request_id": payload.get("request_id"),
    }


def pcm16k_wav_bytes(pcm) -> bytes:
    """Encode 16 kHz mono float32 PCM (the browser's chunk format) as a PCM16 WAV."""
    arr = np.asarray(pcm, dtype="float32").reshape(-1)
    buf = io.BytesIO()
    sf.write(buf, arr, 16000, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def transcribe_pcm(pcm, *, language: str | None = None, fast: bool = False) -> dict:
    return transcribe_bytes(pcm16k_wav_bytes(pcm), filename="audio.wav", mime="audio/wav", language=language, fast=fast)


def tts_synthesize(text: str, speed=1.0, voice=None, lang=None):
    """Synthesize speech with Xiaomi MiMo via DeepInfra's native inference endpoint.

    Returns (audio_b64, elapsed_sec, duration_sec). The audio is 24 kHz mono PCM16 WAV.
    """
    if not isinstance(text, str) or not text.strip():
        raise CloudSpeechError("no text to synthesize")
    headers = asr_auth_headers()
    headers["Content-Type"] = "application/json"
    url = base_url() + "/v1/inference/" + quote(tts_model(), safe="/")
    payload = {
        "text": text,
        "voice": voice_for(voice, lang),
        "output_format": "wav",
    }
    instruct = style_for(speed)
    if instruct:
        payload["instruct"] = instruct
    t0 = time.time()
    resp = _post(url, headers=headers, json=payload)
    try:
        body = resp.json()
    except Exception:
        raise CloudSpeechError("Cloud TTS returned a non-JSON response")
    if not isinstance(body, dict):
        raise CloudSpeechError("Cloud TTS returned an unexpected response")
    audio = body.get("audio")
    if not isinstance(audio, str) or not audio.strip():
        raise CloudSpeechError("Cloud TTS returned no audio")
    b64 = audio.split(",", 1)[-1].strip()
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        raise CloudSpeechError("Cloud TTS returned invalid base64 audio")
    if not raw.startswith(b"RIFF"):
        raise CloudSpeechError("Cloud TTS did not return a WAV payload")
    try:
        duration = float(sf.info(io.BytesIO(raw)).duration)
    except Exception:
        duration = 0.0
    return base64.b64encode(raw).decode("ascii"), round(time.time() - t0, 3), duration
