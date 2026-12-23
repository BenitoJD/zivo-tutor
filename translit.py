#!/usr/bin/env python3
"""Romanized Hindi/Marathi -> Devanagari transliteration candidates + safe Unicode
composition. Pure stdlib, deterministic, no LLM; suggestions are editable candidates."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List

# Longest tokens first. Keys are case-sensitive where uppercase carries ITRANS meaning
# (A/I/U long vowels, T/D/N retroflex, S/SH shhh) while lowercase digraphs cover common typing.
_CONSONANTS = [
    ("kshh", "क्ष"), ("ksh", "क्ष"), ("chh", "छ"), ("Chh", "छ"), ("Ch", "छ"),
    ("dny", "ज्ञ"), ("gy", "ज्ञ"), ("gny", "ज्ञ"), ("shh", "ष"), ("Sh", "ष"), ("SH", "ष"),
    ("kh", "ख"), ("gh", "घ"), ("ch", "च"), ("jh", "झ"), ("th", "थ"), ("Th", "ठ"),
    ("dh", "ध"), ("Dh", "ढ"), ("ph", "फ"), ("bh", "भ"), ("tt", "ट"), ("tth", "ठ"),
    ("dd", "ड"), ("ddh", "ढ"), ("nn", "ण"), ("sh", "श"), ("zh", "ऴ"),
    ("k", "क"), ("g", "ग"), ("c", "च"), ("j", "ज"), ("T", "ट"), ("D", "ड"), ("N", "ण"),
    ("t", "त"), ("d", "द"), ("n", "न"), ("p", "प"), ("f", "फ"), ("b", "ब"), ("m", "म"),
    ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"), ("w", "व"), ("s", "स"), ("h", "ह"),
    ("z", "ज़"), ("q", "क़"), ("x", "क्स"),
]
_VOWELS = [
    ("aa", "आ", "ा"), ("AA", "आ", "ा"), ("ai", "ऐ", "ै"), ("au", "औ", "ौ"), ("ee", "ई", "ी"),
    ("ii", "ई", "ी"), ("I", "ई", "ी"), ("oo", "ऊ", "ू"), ("uu", "ऊ", "ू"), ("U", "ऊ", "ू"),
    ("ri", "ऋ", "ृ"), ("A", "आ", "ा"), ("a", "अ", ""), ("i", "इ", "ि"), ("u", "उ", "ु"),
    ("e", "ए", "े"), ("o", "ओ", "ो"), ("E", "ऐ", "ै"), ("O", "औ", "ौ"),
]
_VIRAMA = "्"
_ANUSVARA_TOKENS = [("M", "ं"), ("~", "ं"), ("anh", "ं")]
_TOKEN_RE = re.compile(
    "|".join(re.escape(tok) for tok, *_ in sorted(_ANUSVARA_TOKENS, key=lambda x: -len(x[0]))
              + sorted(_CONSONANTS, key=lambda x: -len(x[0])) + sorted(_VOWELS, key=lambda x: -len(x[0])))
)
_CONS_MAP = {tok: out for tok, out in _CONSONANTS}
_VOWEL_MAP = {tok: (ind, sign) for tok, ind, sign in _VOWELS}
_ANUS_MAP = {tok: out for tok, out in _ANUSVARA_TOKENS}


def compose_safely(text: Any) -> str:
    """NFC-compose Latin accents while leaving Indic combining marks intact."""
    s = unicodedata.normalize("NFC", str(text or ""))
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _long_sign(sign: str) -> str:
    return {"": "ा", "ि": "ी", "ु": "ू", "ृ": "ॄ"}.get(sign, sign)


def _translit_word(word: str, final_long: bool = False) -> str:
    tokens: List[str] = []
    i = 0
    while i < len(word):
        m = _TOKEN_RE.match(word, i)
        if not m:
            tokens.append(("other", word[i]))
            i += 1
            continue
        tok = m.group(0)
        i = m.end()
        if tok in _CONS_MAP:
            tokens.append(("C", _CONS_MAP[tok]))
        elif tok in _VOWEL_MAP:
            tokens.append(("V", _VOWEL_MAP[tok]))
        elif tok in _ANUS_MAP:
            tokens.append(("M", _ANUS_MAP[tok]))
        else:
            tokens.append(("other", tok))
    out: List[str] = []
    n = len(tokens)
    idx = 0
    while idx < n:
        kind, val = tokens[idx]
        if kind == "other":
            out.append(val); idx += 1; continue
        if kind == "M":
            out.append(val); idx += 1; continue
        if kind == "V":
            # Standalone vowel (start of word or after another vowel/other).
            out.append(val[0]); idx += 1; continue
        # Consonant cluster: collect consecutive C tokens.
        cluster = [val]; j = idx + 1
        while j < n and tokens[j][0] == "C":
            cluster.append(tokens[j][1]); j += 1
        vowel = None
        if j < n and tokens[j][0] == "V":
            vowel = tokens[j][1]; j += 1
        if vowel is not None:
            for c in cluster[:-1]:
                out.append(c + _VIRAMA)
            sign = vowel[1]
            if final_long and j == n and sign in ("", "ि", "ु", "ृ"):
                sign = _long_sign(sign)
            out.append(cluster[-1] + sign)
        else:
            for c in cluster[:-1]:
                out.append(c + _VIRAMA)
            out.append(cluster[-1])  # word-final consonant keeps inherent vowel
        idx = j
    return "".join(out)


def to_devanagari(text: Any, *, final_long: bool = False) -> str:
    """Transliterate Latin words to Devanagari; punctuation, digits and non-Latin text stay."""
    s = compose_safely(text)
    if not s.strip():
        return ""
    return re.sub(r"[A-Za-z]+", lambda m: _translit_word(m.group(0), final_long=final_long), s)


def candidates(text: Any, target: str = "hi") -> List[Dict[str, Any]]:
    """Return ASCII/roman original plus Devanagari candidate(s) for the input."""
    raw = compose_safely(text)
    trimmed = raw.strip()
    if not trimmed:
        return []
    deva = to_devanagari(trimmed)
    source_script = "Deva" if re.search(r"[\u0900-\u097F]", trimmed) else ("Latn" if re.search(r"[A-Za-z]", trimmed) else "Other")
    out: List[Dict[str, Any]] = []
    if source_script == "Latn":
        out.append({"text": deva, "script": "Deva", "label": "Devanagari", "target": str(target or "hi")})
        deva_long = to_devanagari(trimmed, final_long=True)
        if deva_long and deva_long != deva:
            out.append({"text": deva_long, "script": "Deva", "label": "Devanagari (long final vowel)", "target": str(target or "hi")})
        out.append({"text": trimmed, "script": "Latn", "label": "Original"})
    else:
        out.append({"text": trimmed, "script": source_script, "label": "Original", "target": str(target or "hi")})
    # De-duplicate identical candidate texts.
    seen = set(); uniq = []
    for c in out:
        if c["text"] not in seen:
            seen.add(c["text"]); uniq.append(c)
    return uniq
