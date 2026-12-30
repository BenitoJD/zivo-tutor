#!/usr/bin/env python3
"""Speech capability registry: on-device TinyASR recognition + Xiaomi MiMo TTS voice packs.

ASR runs locally through Telegram's TinyASR (local_asr.py, no ASR API). Voices are
MiMo-V2.5-tts built-in voices resolved per language pack, with English fallback
for unsupported packs.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

DEFAULT_VOICE = "Mia"
DEFAULT_LANG = "en-us"
DEFAULT_LANGUAGE = "en"

VOICES: Dict[str, Dict[str, Any]] = {
    "Mia": {"label": "Mia (English, female)", "language": "en", "lang": "en-us", "gender": "female", "bundled": False},
    "Chloe": {"label": "Chloe (English, female)", "language": "en", "lang": "en-us", "gender": "female", "bundled": False},
    "Milo": {"label": "Milo (English, male)", "language": "en", "lang": "en-us", "gender": "male", "bundled": False},
    "Dean": {"label": "Dean (English, male)", "language": "en", "lang": "en-us", "gender": "male", "bundled": False},
}

# Historical profile values still resolve (and validate) for backwards compatibility.
LEGACY_VOICE_ALIASES: Dict[str, str] = {
    "af_heart": "Mia", "hf_alpha": "Chloe", "hm_omega": "Milo",
}

PACKS: Dict[str, Dict[str, Any]] = {
    "en": {"label": "English", "voices": ["Mia", "Chloe", "Milo", "Dean"], "default_voice": "Mia", "tts_lang": "en-us",
           "asr_languages": ["en"], "note": "In-browser TinyASR WebAssembly transcription and Xiaomi MiMo cloud voice."},
    "hi": {"label": "Hindi", "voices": ["Chloe", "Milo"], "default_voice": "Chloe", "tts_lang": "hi",
           "asr_languages": ["hi"], "note": "In-browser TinyASR WebAssembly transcription and Xiaomi MiMo cloud voice (English-capable voice presets)."},
    "mr": {"label": "Marathi", "voices": ["Chloe", "Milo"], "default_voice": "Chloe", "tts_lang": "hi",
           "asr_languages": ["mr"], "note": "In-browser TinyASR WebAssembly transcription and Xiaomi MiMo cloud voice (English-capable voice presets)."},
    "es": {"label": "Spanish", "voices": [], "default_voice": None, "tts_lang": None,
           "asr_languages": ["es"], "note": "No Spanish voice preset yet; replies use the English cloud voice fallback."},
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
    """Canonical MiMo voice id for a current or legacy saved voice preference."""
    val = str(raw or "").strip()
    if not val:
        return None
    for vid in VOICES:
        if vid.lower() == val.lower():
            return vid
    mapped = LEGACY_VOICE_ALIASES.get(val.lower())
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
    """Resolve requested language/voice to a MiMo built-in voice with English fallback.

    Returns {language, requested_language, voice, lang, fallback, note}. Never raises
    for an unknown language: falls back to English so voice replies stay audible.
    """
    req_lang = normalize_language(language)
    req_voice = _canon_voice(voice)
    pack = PACKS.get(req_lang, PACKS[DEFAULT_LANGUAGE])
    chosen = None
    if req_voice and req_voice in (pack.get("voices") or []):
        chosen = req_voice
    elif req_voice:
        chosen = req_voice
    elif pack.get("default_voice") and pack["default_voice"] in VOICES:
        chosen = str(pack["default_voice"])
    if chosen:
        meta = VOICES[chosen]
        return {"language": req_lang, "requested_language": req_lang, "voice": chosen,
                "lang": pack.get("tts_lang") or meta.get("lang") or DEFAULT_LANG,
                "fallback": False, "note": pack.get("note") or ""}
    # No voice pack for this language: keep English audio so the learner still hears a reply.
    en_pack = PACKS[DEFAULT_LANGUAGE]
    return {"language": DEFAULT_LANGUAGE, "requested_language": req_lang, "voice": DEFAULT_VOICE,
            "lang": DEFAULT_LANG, "fallback": True,
            "note": pack.get("note") or "English voice fallback used."}


def capabilities() -> Dict[str, Any]:
    import cloud_speech
    import local_asr
    try:
        asr_model = local_asr.asr_model()
    except Exception:
        asr_model = "TelegramMessenger/TinyASR"
    try:
        tts_model = cloud_speech.tts_model()
    except Exception:
        tts_model = "XiaomiMiMo/MiMo-V2.5-tts"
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
        "tts": {"engine": "deepinfra:" + tts_model, "provider": "deepinfra",
                "model": tts_model},
    }
