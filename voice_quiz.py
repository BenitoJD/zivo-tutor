#!/usr/bin/env python3
"""Pure helpers for Zivo's voice-only quiz mode: closed grammar option matching,
spoken question/result construction and quiz state sanitising."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_LETTER_WORDS = {
    "a": 0, "ay": 0, "eh": 0, "one": 0, "1": 0, "first": 0, "option a": 0, "answer a": 0,
    "b": 1, "bee": 1, "be": 1, "two": 1, "2": 1, "second": 1, "option b": 1, "answer b": 1,
    "c": 2, "see": 2, "sea": 2, "three": 2, "3": 2, "third": 2, "option c": 2, "answer c": 2,
    "d": 3, "dee": 3, "de": 3, "four": 3, "4": 3, "fourth": 3, "option d": 3, "answer d": 3,
}


def _clean(value: Any, limit: int = 1200) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    return re.sub(r"\s+", " ", s).strip()[:limit]


def _norm_words(value: Any) -> str:
    s = _LONG_DASH_RE.sub("-", str(value or "")).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _numeric_word_options(norm: str) -> List[str]:
    words = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
             "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
    parts = [words.get(tok, tok) for tok in norm.split()]
    out = [" ".join(parts)]
    # Also strip a short polite prefix for literal option text like "the answer is four".
    cleaned = re.sub(r"^(?:the|my)\s+(?:answer|choice)\s+is\s+", "", out[0])
    if cleaned != out[0]:
        out.append(cleaned)
    return out


def match_option(transcript: Any, options: List[Any]) -> Optional[int]:
    """Closed-grammar answer matching: option text, option letter/word, or spoken number."""
    opts = [str(o or "") for o in (options or [])]
    raw = _clean(transcript, 400)
    if not raw or not any(o.strip() for o in opts):
        return None
    norm = _norm_words(raw)
    # Strip polite/wake prefixes/suffixes for the letter grammar.
    stripped = re.sub(r"^(?:(?:hey|ok|okay)?\s*zivo\s+|please\s+|i\s+(?:think|choose|pick|select|say|answer)\s+|my answer is\s+|the answer is\s+|it is\s+|it's\s+)+", "", norm).strip()
    stripped = re.sub(r"\s+(?:please|zivo)$", "", stripped).strip()
    variants = [stripped]
    stripped2 = re.sub(r"^(?:the|number)\s+", "", stripped).strip()
    if stripped2 != stripped:
        variants.append(stripped2)
    for v in list(variants):
        for suffix in (" option", " choice", " one", " answer"):
            if v.endswith(suffix):
                variants.append(v[:-len(suffix)].strip())
    # Literal option text wins over A-D/number-word letter grammar, so option "4" or
    # option "four" is not mistaken for option D, and numeric choices grade correctly.
    numeric_variants = _numeric_word_options(stripped)
    for i, opt in enumerate(opts):
        on = _norm_words(opt)
        if not on:
            continue
        if stripped == on or norm == on or any(v == on for v in numeric_variants):
            return i
    for v in variants:
        if v in _LETTER_WORDS:
            idx = _LETTER_WORDS[v]
            return idx if 0 <= idx < len(opts) and opts[idx].strip() else None
        m = re.fullmatch(r"(?:option|answer|choose|pick|select|letter)?\s*([abcd])\b", v)
        if m:
            idx = "abcd".index(m.group(1))
            return idx if idx < len(opts) and opts[idx].strip() else None
    # Longest option contained in the transcript (at least 3 chars / 60% of words).
    best = None
    for i, opt in enumerate(opts):
        on = _norm_words(opt)
        if len(on) >= 3 and re.search(r"(?<!\w)" + re.escape(on) + r"(?!\w)", norm):
            if best is None or len(on) > best[0]:
                best = (len(on), i)
    if best is not None:
        return best[1]
    # Final fallback: the transcript starts or ends with one whole option's first distinctive words.
    for i, opt in enumerate(opts):
        words = _norm_words(opt).split()
        if not words:
            continue
        if len(words) <= 3 and " ".join(words) in norm.split():
            return i
    return None


def spoken_item(index: int, total: int, quiz: Dict[str, Any]) -> str:
    """Spoken prompt for one question: question, then A-D options (no answer/explanation)."""
    q = _clean(quiz.get("question") or quiz.get("prompt") or "Quick check", 500)
    opts = [str(o or "") for o in (quiz.get("options") or [])][:4]
    label = "Question %d of %d. " % (int(index) + 1, max(1, int(total)))
    parts = [label + q]
    letters = "ABCD"
    for i, opt in enumerate(opts):
        parts.append("%s. %s" % (letters[i], _clean(opt, 300).rstrip(".")))
    parts.append("Say A, B, C, or D.")
    return " ".join(p for p in parts if p).strip()


def spoken_result(correct: bool, correct_index: int, explanation: Any = "", *, done: bool = False,
                  score: Optional[int] = None, total: Optional[int] = None) -> str:
    letter = "ABCD"[correct_index] if 0 <= int(correct_index) <= 3 else "A"
    if correct:
        head = "Correct."
    else:
        head = "Not quite. The answer is %s." % letter
    tail = " " + _clean(explanation, 500) if _clean(explanation, 500) else ""
    if done:
        if score is not None and total is not None:
            tail += " You finished %d out of %d." % (int(score), int(total))
        else:
            tail += " End of the voice quiz."
    tail += " Say repeat to hear that again, or go on for the next question." if not done else ""
    return (head + tail).strip()


def spoken_retry() -> str:
    return "I did not catch an answer. Say option A, B, C, or D, or speak the option text."


def item_public(quiz: Dict[str, Any]) -> Dict[str, Any]:
    """Spoiler-free item view for the voice quiz payload."""
    return {
        "id": quiz.get("id") or quiz.get("item_id"),
        "kind": str(quiz.get("kind") or "quiz"),
        "question": _clean(quiz.get("question") or quiz.get("prompt") or "", 600),
        "options": [str(o or "")[:400] for o in (quiz.get("options") or [])][:4],
        "topic": str(quiz.get("topic") or "General")[:80],
    }
