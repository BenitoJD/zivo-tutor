#!/usr/bin/env python3
"""Speech capability registry: on-device TinyASR recognition + NeuTTS Mini 1 voices.

ASR runs locally through Telegram's TinyASR (local_asr.py, no ASR API) and speech
synthesis runs locally through Neuphonic's NeuTTS Mini 1 (local_tts.py, no TTS
API). Voices are NeuTTS Mini 1 built-in speakers resolved per language pack, with
an English voice fallback for languages that have no on-device voice yet.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

DEFAULT_VOICE = "arthur"
DEFAULT_LANG = "en-us"
DEFAULT_LANGUAGE = "en"

VOICES: Dict[str, Dict[str, Any]] = {
    "arthur": {"label": "Arthur (English, male)", "language": "en", "lang": "en-us", "gender": "male"},
    "nora": {"label": "Nora (English, female)", "language": "en", "lang": "en-us", "gender": "female"},
    "javier": {"label": "Javier (Spanish, male)", "language": "es", "lang": "es", "gender": "male"},
    "valeria": {"label": "Valeria (Spanish, female)", "language": "es", "lang": "es", "gender": "female"},
}

# Historical profile values and voice picker ids still resolve on the on-device voices.
LEGACY_VOICE_ALIASES: Dict[str, str] = {
    "mia": "nora", "af_heart": "nora", "chloe": "nora", "hf_alpha": "nora",
    "milo": "arthur", "hm_omega": "arthur", "dean": "arthur",
}

PACKS: Dict[str, Dict[str, Any]] = {
    "en": {"label": "English", "voices": ["arthur", "nora"], "default_voice": "arthur", "tts_lang": "en-us",
           "asr_languages": ["en"], "note": "In-browser TinyASR WebAssembly transcription and NeuTTS Mini 1 voice."},
    "hi": {"label": "Hindi", "voices": [], "default_voice": None, "tts_lang": None,
           "asr_languages": ["hi"], "note": "In-browser TinyASR WebAssembly transcription; no on-device Hindi voice yet, so spoken replies use the English voice fallback."},
    "mr": {"label": "Marathi", "voices": [], "default_voice": None, "tts_lang": None,
           "asr_languages": ["mr"], "note": "In-browser TinyASR WebAssembly transcription; no on-device Marathi voice yet, so spoken replies use the English voice fallback."},
    "es": {"label": "Spanish", "voices": ["javier", "valeria"], "default_voice": "javier", "tts_lang": "es",
           "asr_languages": ["es"], "note": "In-browser TinyASR WebAssembly transcription and NeuTTS Mini 1 Spanish voice."},
}

_LANG_ORDER = ("en", "es", "hi", "mr")
_LANG_ALIASES = {
    "english": "en", "eng": "en",
    "spanish": "es", "espanol": "es", "español": "es", "castellano": "es", "esp": "es",
    "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi", "hin": "hi",
    "marathi": "mr", "मराठी": "mr", "mar": "mr",
}


def normalize_language(raw: Any, default: str = "en") -> str:
    """Normalize a language name or BCP-47 tag to one of en, es, hi, mr.

    Unknown values fall back to English so speech features stay audible and
    never raise for empty or user supplied profile strings.
    """
    val = str(raw or "").strip().lower().replace("_", "-")
    if not val:
        return default
    if val in _LANG_ALIASES:
        return _LANG_ALIASES[val]
    base = val.split("-", 1)[0]
    if base in _LANG_ALIASES:
        return _LANG_ALIASES[base]
    if base in _LANG_ORDER:
        return base
    return default


def canonical_voice(raw: Any) -> Optional[str]:
    """Canonical on-device voice id for a current or legacy saved voice preference."""
    val = str(raw or "").strip()
    if not val:
        return None
    low = val.lower()
    if low in VOICES:
        return low
    mapped = LEGACY_VOICE_ALIASES.get(low)
    return mapped if mapped in VOICES else None


def _canon_voice(raw: Any) -> Optional[str]:
    return canonical_voice(raw)


def language_codes() -> List[str]:
    return list(PACKS.keys())


def voice_ids() -> List[str]:
    return list(VOICES.keys())


def default_voice_for(language: Any) -> Optional[str]:
    code = normalize_language(language)
    pack = PACKS.get(code)
    if not pack:
        return None
    if pack.get("default_voice") and pack["default_voice"] in VOICES:
        return str(pack["default_voice"])
    return None


def tts_lang_for(language: Any) -> Optional[str]:
    pack = PACKS.get(normalize_language(language))
    return str(pack.get("tts_lang")) if pack and pack.get("tts_lang") else None


def resolve_voice(language: Any = None, voice: Any = None) -> Dict[str, Any]:
    """Resolve requested language/voice to a NeuTTS Mini 1 speaker with English fallback.

    Returns {language, requested_language, voice, lang, fallback, note}. Never raises
    for an unknown language: falls back to English so voice replies stay audible.
    """
    req_lang = normalize_language(language)
    req_voice = _canon_voice(voice)
    pack = PACKS.get(req_lang, PACKS[DEFAULT_LANGUAGE])
    allowed = pack.get("voices") or []
    chosen = None
    if req_voice and req_voice in allowed:
        chosen = req_voice
    elif pack.get("default_voice") and pack["default_voice"] in VOICES:
        chosen = str(pack["default_voice"])
    if chosen:
        meta = VOICES[chosen]
        return {"language": req_lang, "requested_language": req_lang, "voice": chosen,
                "lang": pack.get("tts_lang") or meta.get("lang") or DEFAULT_LANG,
                "fallback": False, "note": pack.get("note") or ""}
    # No voice pack for this language: keep English audio so the learner still hears a reply.
    return {"language": DEFAULT_LANGUAGE, "requested_language": req_lang, "voice": DEFAULT_VOICE,
            "lang": DEFAULT_LANG, "fallback": True,
            "note": pack.get("note") or "English voice fallback used."}


def capabilities() -> Dict[str, Any]:
    import local_asr
    import local_tts
    try:
        asr_model = local_asr.asr_model()
    except Exception:
        asr_model = "TelegramMessenger/TinyASR"
    try:
        tts_model = local_tts.tts_model()
    except Exception:
        tts_model = "neuphonic/neutts-mini-1"
    try:
        tts_ready = bool(local_tts.tts_available())
    except Exception:
        tts_ready = False
    packs = []
    asr_hints: List[str] = []
    for code, pack in PACKS.items():
        voices = []
        for vid in pack.get("voices") or []:
            meta = VOICES.get(vid)
            if meta:
                voices.append({"id": vid, "label": meta["label"], "gender": meta.get("gender") or "", "lang": meta.get("lang") or ""})
        hints = list(pack.get("asr_languages") or [])
        for h in hints:
            if h not in asr_hints:
                asr_hints.append(h)
        has_tts = bool(voices)
        packs.append({
            "code": code, "label": pack.get("label") or code, "voices": voices,
            "default_voice": pack.get("default_voice"), "tts_lang": pack.get("tts_lang"),
            "tts_available": has_tts, "tts_fallback": not has_tts,
            "asr_available": bool(hints), "asr_hint": bool(hints),
            "asr_languages": hints,
            "note": pack.get("note") or "", "fallback_voice": DEFAULT_VOICE if not has_tts else None,
        })
    return {
        "defaults": {"language": DEFAULT_LANGUAGE, "voice": DEFAULT_VOICE, "lang": DEFAULT_LANG},
        "packs": packs, "voices": [{"id": vid, **meta} for vid, meta in VOICES.items()],
        "asr": {"engine": "tinyasr:" + asr_model, "provider": "tinyasr",
                "model": asr_model, "languages": list(_LANG_ORDER),
                "language_hints": asr_hints or list(_LANG_ORDER),
                "multilingual": True, "on_device": True, "client_side": True, "runtime": "browser-wasm", "available": bool(local_asr.asr_available())},
        "tts": {"engine": "neutts:" + tts_model, "provider": "neutts",
                "model": tts_model, "on_device": True, "available": tts_ready},
    }
