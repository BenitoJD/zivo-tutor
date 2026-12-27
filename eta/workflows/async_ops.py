"""Standalone async ETA IO workflows for TTS synthesis and oral recall grading."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

import cloud_speech
import oral_recall
import speakable
import speech_packs
import speech_timing
import tts_cache
from eta.context import get_cancel_event
from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

NODE_TTS_SYNTH = "zivo.tts.synthesize"
NODE_ORAL_RECALL_GRADE = "zivo.oral_recall.grade"

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
MAX_TTS_CHARS = 6000
MAX_RUBRIC_POINTS = 8
SPEED_MIN = 0.5
SPEED_MAX = 2.0


def _clean_text(text: Any, limit: int = MAX_TTS_CHARS) -> str:
    return _LONG_DASH_RE.sub("-", str(text or "")).strip()[:limit]


def _clean_speed(speed: Any) -> float:
    try:
        val = float(speed if speed is not None else 1.0)
    except (TypeError, ValueError):
        val = 1.0
    return round(max(SPEED_MIN, min(SPEED_MAX, val)), 2)


def normalize_tts_request(
    text: Any,
    *,
    speed: Any = 1.0,
    voice: Any = None,
    lang: Any = None,
) -> Dict[str, Any]:
    cleaned = _clean_text(text, MAX_TTS_CHARS)
    if not cleaned:
        raise ValueError("text is required")
    if len(str(text or "").strip()) > MAX_TTS_CHARS:
        raise ValueError(f"text is too long (max {MAX_TTS_CHARS} characters)")
    spd = _clean_speed(speed)
    voice_req = speech_packs.resolve_voice(lang, voice)
    voice_id = str(voice_req.get("voice") or speech_packs.DEFAULT_VOICE)
    lang_tag = str(voice_req.get("lang") or speech_packs.DEFAULT_LANG)
    effective_voice = cloud_speech.voice_for(voice_id, lang_tag)
    key = tts_cache.cache_key(cleaned, spd, voice=effective_voice)
    return {
        "text": cleaned,
        "speed": spd,
        "voice": voice_id,
        "lang": lang_tag,
        "language": str(voice_req.get("language") or lang_tag),
        "voice_fallback": bool(voice_req.get("fallback")),
        "note": str(voice_req.get("note") or ""),
        "effective_voice": effective_voice,
        "key": key,
    }


def _synthesize_and_cache(req: Dict[str, Any]) -> Dict[str, Any]:
    key = req["key"]
    text = req["text"]
    spd = req["speed"]
    voice_id = req["voice"]
    lang_tag = req["lang"]
    effective_voice = req["effective_voice"]

    def _from_cached(cached: Dict[str, Any]) -> Dict[str, Any]:
        cached_timing = cached.get("speech_timing") if isinstance(cached.get("speech_timing"), dict) else None
        if cached_timing is not None and cached_timing.get("schema") != speech_timing.SCHEMA:
            cached_timing = None
        if cached_timing is None and tts_cache.is_wav_b64(cached.get("audio_b64")):
            cached_timing = speech_timing.build_timing(
                text,
                cached.get("audio_b64"),
                duration=cached.get("duration") or 0.0,
                speed=spd,
                voice=effective_voice,
                lang=lang_tag,
            )
            if cached_timing is not None:
                try:
                    tts_cache.update_cached_timing(key, cached_timing)
                except Exception:
                    pass
        return {
            "key": key,
            "cached": True,
            "audio_sec": round(float(cached.get("duration") or 0.0), 3),
            "tts_sec": 0.0,
            "bytes": int(cached.get("bytes") or 0),
            "speed": spd,
            "voice": voice_id,
            "language": req["language"],
            "voice_fallback": bool(cached.get("voice_fallback", req.get("voice_fallback"))),
            "note": str(cached.get("note") or req.get("note") or ""),
            "audio_url": f"/api/tts?key={key}",
            "timing_ready": cached_timing is not None,
        }

    with tts_cache.key_flight(key):
        cached = tts_cache.get_cached(key)
        if cached:
            return _from_cached(cached)
        spoken_text = speakable.to_spoken_text(text)
        spoken = spoken_text if spoken_text else text
        audio_b64, secs, adur = cloud_speech.tts_synthesize(
            spoken, spd, voice=voice_id, lang=lang_tag
        )
        timing = None
        stored = False
        if tts_cache.is_wav_b64(audio_b64):
            timing = speech_timing.build_timing(
                text,
                audio_b64,
                duration=adur,
                speed=spd,
                voice=effective_voice,
                lang=lang_tag,
            )
            stored = bool(
                tts_cache.put_cached(
                    key,
                    audio_b64,
                    text=text,
                    speed=spd,
                    duration=adur,
                    speech_timing=timing,
                    voice=voice_id,
                    language=req.get("language") or lang_tag,
                    voice_fallback=bool(req.get("voice_fallback")),
                    note=str(req.get("note") or ""),
                )
            )
        return {
            "key": key,
            "cached": False,
            "stored": stored,
            "audio_sec": round(float(adur or 0.0), 3),
            "tts_sec": round(float(secs or 0.0), 3),
            "bytes": int(len(audio_b64) * 3 // 4) if isinstance(audio_b64, str) else 0,
            "speed": spd,
            "voice": voice_id,
            "language": req["language"],
            "voice_fallback": bool(req.get("voice_fallback")),
            "note": str(req.get("note") or ""),
            "audio_url": f"/api/tts?key={key}",
            "timing_ready": timing is not None,
        }


def handle_tts_synthesize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    req = normalize_tts_request(
        payload.get("text"),
        speed=payload.get("speed", 1.0),
        voice=payload.get("voice"),
        lang=payload.get("lang"),
    )
    if "voice_fallback" in payload:
        req["voice_fallback"] = bool(payload.get("voice_fallback"))
    if payload.get("note") is not None:
        req["note"] = str(payload.get("note") or "")
    if payload.get("language"):
        req["language"] = str(payload.get("language"))
    return _synthesize_and_cache(req)


def submit_tts_job(
    *,
    text: Any,
    speed: Any = 1.0,
    voice: Any = None,
    lang: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.MEDIUM,
) -> Tuple[Optional[Dict[str, Any]], Optional[EtaJob], Dict[str, Any]]:
    import eta.handlers  # noqa: F401

    req = normalize_tts_request(text, speed=speed, voice=voice, lang=lang)
    cached = tts_cache.get_cached(req["key"])
    if cached:
        return cached, None, req
    job = submit_job(
        name=NODE_TTS_SYNTH,
        payload={
            "text": req["text"],
            "speed": req["speed"],
            "voice": req["voice"],
            "lang": req["lang"],
            "language": req["language"],
            "voice_fallback": bool(req.get("voice_fallback")),
            "note": str(req.get("note") or ""),
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        dedupe_key=f"tts:{req['key']}",
    )
    return None, job, req


def handle_oral_recall_grade_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    item = payload.get("item")
    rubric = payload.get("rubric")
    text = payload.get("text")
    if not isinstance(rubric, list):
        raise ValueError("rubric must be a list")
    enabled = payload.get("enabled")
    if enabled is not None:
        enabled = bool(enabled)
    timeout = payload.get("timeout")
    if timeout is not None:
        try:
            timeout = max(1.0, min(120.0, float(timeout)))
        except (TypeError, ValueError):
            timeout = None
    thinking = payload.get("thinking")
    if thinking is not None:
        thinking = str(thinking).strip() or None
    res = oral_recall.grade_with_pi(
        item,
        rubric[:MAX_RUBRIC_POINTS],
        text,
        enabled=enabled,
        timeout=timeout,
        cancel_event=get_cancel_event(),
        thinking=thinking,
    )
    out = dict(res)
    out["grade"] = oral_recall.grade_for_percent(out.get("percent"))
    return out


def submit_oral_recall_grade_job(
    *,
    item: Any,
    rubric: Any,
    text: Any,
    thinking: Optional[str] = None,
    enabled: Optional[bool] = None,
    timeout: Optional[float] = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    if not isinstance(rubric, list) or not rubric:
        raise ValueError("rubric must be a non-empty list")
    cleaned_text = _clean_text(text, 4000)
    if not cleaned_text:
        raise ValueError("text is required")
    return submit_job(
        name=NODE_ORAL_RECALL_GRADE,
        payload={
            "item": item,
            "rubric": rubric[:MAX_RUBRIC_POINTS],
            "text": cleaned_text,
            "thinking": thinking,
            "enabled": enabled,
            "timeout": timeout,
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
    )
