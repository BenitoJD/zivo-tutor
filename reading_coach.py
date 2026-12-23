#!/usr/bin/env python3
"""Deterministic pronunciation and reading coach: diff an expected passage against
a local speech transcript (missing/misread words, accuracy, WPM, gentle feedback).

Version 2 tokenization is Unicode aware: NFC normalized, category based letters,
numbers and combining marks plus internal apostrophes, so accented Latin and
Devanagari Hindi/Marathi passages preserve their display spans and word boundaries.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")
PASSAGES = [
    {"id": "science-1", "title": "Ice floating", "level": "short", "language": "en",
     "text": "Ice floats on water because its crystal lattice is less dense than liquid water."},
    {"id": "science-2", "title": "Photosynthesis", "level": "standard", "language": "en",
     "text": "Photosynthesis converts light energy, water and carbon dioxide into glucose and oxygen inside plant cells."},
    {"id": "history-1", "title": "Study habits", "level": "standard", "language": "en",
     "text": "Spacing out your review sessions helps your memory keep an idea longer than cramming it all at once."},
    {"id": "es-1", "title": "El sol", "level": "beginner", "language": "es",
     "text": "El sol sale por el este y se pone por el oeste. Los girasoles siguen la luz durante el día."},
    {"id": "es-2", "title": "La fotosíntesis", "level": "advanced", "language": "es",
     "text": "La fotosíntesis transforma la energía luminosa, el agua y el dióxido de carbono en glucosa y oxígeno dentro de las células vegetales."},
    {"id": "hi-1", "title": "सूरज और बच्चे", "level": "beginner", "language": "hi",
     "text": "सूरज पूरब से निकलता है और पश्चिम में डूबता है। बच्चे सुबह पार्क में खेलते हैं।"},
    {"id": "hi-2", "title": "प्रकाश संश्लेषण", "level": "advanced", "language": "hi",
     "text": "प्रकाश संश्लेषण की प्रक्रिया में पौधे सूर्य के प्रकाश, जल और कार्बन डाइऑक्साइड से ग्लूकोज और ऑक्सीजन बनाते हैं।"},
    {"id": "mr-1", "title": "सूर्य आणि मुले", "level": "beginner", "language": "mr",
     "text": "सूर्य पूर्वेकडून उगवतो आणि पश्चिमेला मावळतो. मुले सकाळी बागेत खेळतात."},
    {"id": "mr-2", "title": "प्रकाशसंश्लेषण", "level": "advanced", "language": "mr",
     "text": "प्रकाशसंश्लेषणाच्या प्रक्रियेत वनस्पती सूर्यप्रकाश, पाणी आणि कार्बन डायऑक्साइडपासून ग्लुकोज व ऑक्सिजन तयार करतात."},
]
READING_SYSTEM = (
    "You are Zivo's kind reading coach. Given a short passage, the learner's transcript and the word-level diff, "
    "give two or three short encouraging sentences about what to practice next (specific missed or misread words and pace). "
    "Never shame the learner, never invent errors not in the diff, and use no em or en dashes. Return plain text only, max 320 characters."
)


def normalize_text(text: Any) -> str:
    """NFC normalize text and fold curly apostrophes so spans stay canonical."""
    s = unicodedata.normalize("NFC", str(text or ""))
    return s.replace("\u2019", "'").replace("\u2018", "'")


def _is_word_char(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat[0] in ("L", "N")


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "M"


def tokenize_spans(text: Any) -> List[Dict[str, Any]]:
    """Return NFC token spans: [{text, lower, start, end, display}].

    Letters, numbers and combining marks form tokens. An apostrophe is kept only
    when it sits between two word characters (for example don't or l'école).
    Punctuation, whitespace and long dashes separate tokens.
    """
    s = normalize_text(_LONG_DASH_RE.sub("-", normalize_text(text)))
    out: List[Dict[str, Any]] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if _is_word_char(ch):
            start = i
            i += 1
            while i < n:
                c = s[i]
                if _is_word_char(c) or _is_mark(c):
                    i += 1
                    continue
                if c == "'" and i + 1 < n and (_is_word_char(s[i + 1])):
                    i += 1
                    continue
                break
            raw = s[start:i]
            # Trim any trailing combining oddities are kept with their base; strip empty.
            if raw:
                out.append({"text": raw, "lower": raw.lower(), "start": start, "end": i, "display": raw})
            continue
        i += 1
    return out


def tokenize(text: Any) -> List[str]:
    """Lowercased token list compatible with v1 callers, now Unicode aware."""
    return [item["lower"] for item in tokenize_spans(text)]


def display_words(text: Any) -> List[str]:
    return [item["display"] for item in tokenize_spans(text)]


def passages_for_language(language: Any = None, level: Any = None) -> List[Dict[str, Any]]:
    lang = str(language or "").strip().lower()
    lvl = str(level or "").strip().lower()
    out = []
    for p in PASSAGES:
        if lang and str(p.get("language") or "en").lower() != lang:
            continue
        if lvl and str(p.get("level") or "").lower() != lvl:
            continue
        out.append(dict(p))
    return out


def score_reading(expected_text: Any, transcript: Any, duration_sec: Any = 0.0, *, target_wpm: int = 150) -> Dict[str, Any]:
    expected_tokens = tokenize(expected_text)
    if not expected_tokens:
        raise ValueError("expected_text is required")
    expected_spans = tokenize_spans(expected_text)
    exp_display = [s["display"] for s in expected_spans]
    heard_tokens = tokenize(transcript)
    expected = expected_tokens
    heard = heard_tokens
    try:
        dur = float(duration_sec or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    if dur < 0:
        dur = 0.0
    sm = difflib.SequenceMatcher(a=expected, b=heard, autojunk=False)
    matched = 0
    missing: List[Dict[str, Any]] = []
    misread: List[Dict[str, Any]] = []
    extra: List[str] = []
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            matched += a1 - a0
        elif tag == "delete":
            for i in range(a0, a1):
                missing.append({"index": i + 1, "word": exp_display[i] if i < len(exp_display) else expected[i]})
        elif tag == "insert":
            extra.extend(heard[b0:b1])
        elif tag == "replace":
            ea = a1 - a0; hb = b1 - b0
            if ea == hb:
                for k in range(ea):
                    i = a0 + k
                    misread.append({"index": i + 1, "expected": exp_display[i] if i < len(exp_display) else expected[i],
                                    "heard": heard[b0 + k]})
            else:
                for k in range(min(ea, hb)):
                    i = a0 + k
                    misread.append({"index": i + 1, "expected": exp_display[i] if i < len(exp_display) else expected[i],
                                    "heard": heard[b0 + k]})
                for i in range(a0 + min(ea, hb), a1):
                    missing.append({"index": i + 1, "word": exp_display[i] if i < len(exp_display) else expected[i]})
                extra.extend(heard[b0 + min(ea, hb):b1])
    total = len(expected)
    accuracy = round(matched * 100.0 / total, 1) if total else 0.0
    error_count = len(missing) + len(misread)
    words_spoken = len(heard)
    wpm = int(round(words_spoken * 60.0 / dur)) if dur >= 0.5 and words_spoken else 0
    try:
        target = max(60, min(int(target_wpm or 150), 260))
    except (TypeError, ValueError):
        target = 150
    if wpm <= 0:
        pace_label = "unknown"
        pace_note = "Speak for at least a second so we can measure your natural pace."
    elif wpm < target - 35:
        pace_label = "slow"
        pace_note = "Take a steady breath and try flowing slightly faster next time."
    elif wpm > target + 40:
        pace_label = "fast"
        pace_note = "Slow down a little and let each word land clearly."
    else:
        pace_label = "natural"
        pace_note = "Your pace sounds comfortable and natural."
    if error_count == 0 and accuracy >= 99.5:
        feedback = "Every word matched the passage. " + pace_note
    elif error_count <= 2 and total > 0 and (matched / total) >= 0.5 and accuracy >= 50.0:
        bits = []
        if missing:
            bits.append("missing " + ", ".join('"%s"' % m["word"] for m in missing[:3]))
        if misread:
            bits.append("check " + ", ".join('"%s" sounded like "%s"' % (m["expected"], m["heard"]) for m in misread[:3]))
        feedback = "Very close. You " + " and ".join(bits) + ". " + pace_note
    else:
        first = []
        if misread:
            first.append('"%s" sounded like "%s"' % (misread[0]["expected"], misread[0]["heard"]))
        if missing:
            first.append('the word "%s" was skipped' % missing[0]["word"])
        lead = ("First, " + " and ".join(first) + ". ") if first else ""
        feedback = lead + "Re-read the passage slowly once, then record again. " + pace_note
    return {
        "ok": True, "expected_words": total, "spoken_words": words_spoken, "matched_words": matched,
        "accuracy_percent": accuracy, "errors": error_count, "wpm": wpm, "duration_sec": round(dur, 2),
        "pace_label": pace_label, "pace_note": pace_note, "target_wpm": target,
        "missing": missing[:20], "misread": misread[:20], "extra_words": extra[:20],
        "feedback": feedback[:500], "passage_echo": str(expected_text or "").strip()[:2000],
    }


def reading_prompt(expected_text: Any, transcript: Any, result: Dict[str, Any]) -> str:
    miss = ", ".join(m.get("word") or "" for m in (result.get("missing") or [])[:8])
    mis = "; ".join("%s -> %s" % (m.get("expected"), m.get("heard")) for m in (result.get("misread") or [])[:8])
    return ("Passage: %s\nLearner said: %s\nMissing words: %s\nMisread pairs: %s\nAccuracy: %s%%, pace %s WPM (%s).\nGive kind, specific coaching." % (
        str(expected_text or "")[:800], str(transcript or "")[:800], miss or "(none)", mis or "(none)",
        result.get("accuracy_percent"), result.get("wpm"), result.get("pace_label")))
