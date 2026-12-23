#!/usr/bin/env python3
"""Dictation vocabulary personalization: learn correction pairs from Edit fixes of
misheard speech and deterministically apply them to future voice transcripts."""
from __future__ import annotations

import difflib
import re
from typing import Any, Dict, Iterable, List, Tuple

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_STOP = frozenset({
    "the","and","for","that","this","with","from","into","onto","over","under","about","have","has","had",
    "are","was","were","will","would","can","could","should","may","might","not","but","its","their","there",
    "here","then","than","when","what","which","who","whom","whose","why","how","all","any","each","every",
    "more","most","some","such","only","also","very","just","because","since","while","where","been","being",
    "does","did","doing","you","your","they","them","she","her","him","his","his","it","is","of","to","in","on",
    "at","by","as","or","an","a","be","do","if","so","no","yes","i","me","my","we","us","our","he","am",
})
_COMMON = frozenset({"a","an","the","and","or","but","is","are","was","were","be","been","to","of","in","on","at","it","this","that","i","you","we","they","he","she","my","your","our","their","do","did","does","have","has","had","will","would","can","could","should","not","no","yes","so","if","then","than","for","from","with","as","by","about","what","which","who","how","why","when","where","there","here","me","him","her","them","us"})


def _clean_word(w: Any) -> str:
    return re.sub(r"\s+", " ", str(w or "").strip())[:60]


def diff_corrections(old_text: Any, new_text: Any, *, max_pairs: int = 8) -> List[Tuple[str, str]]:
    """Extract corrected word/phrase pairs from an old spoken transcript and the edited text."""
    old = re.sub(r"\s+", " ", str(old_text or "").strip())
    new = re.sub(r"\s+", " ", str(new_text or "").strip())
    if not old or not new or old == new:
        return []
    old_tokens = old.split()
    new_tokens = new.split()
    sm = difflib.SequenceMatcher(a=[t.lower().strip(".,!?;:") for t in old_tokens],
                                  b=[t.lower().strip(".,!?;:") for t in new_tokens], autojunk=False)
    pairs: List[Tuple[str, str]] = []
    seen = set()
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag not in ("replace", "delete", "insert"):
            continue
        old_seg = [t for t in old_tokens[a0:a1] if _clean_word(t.strip(".,!?;:"))]
        new_seg = [t for t in new_tokens[b0:b1] if _clean_word(t.strip(".,!?;:"))]
        if not old_seg or not new_seg:
            continue
        if len(old_seg) == len(new_seg):
            raw_pairs = list(zip(old_seg, new_seg))
        else:
            raw_pairs = [(" ".join(old_seg), " ".join(new_seg))]
        for a, b in raw_pairs:
            a = _clean_word(a.strip(".,!?;:\"'()[]"))
            b = _clean_word(b.strip(".,!?;:\"'()[]"))
            if not a or not b:
                continue
            if a.lower() == b.lower():
                continue
            if len(a) > 60 or len(b) > 60:
                continue
            if len(a) < 2 or len(b) < 2:
                continue
            if a.lower() in _COMMON and b.lower() in _COMMON:
                continue
            if a.lower() in _COMMON and len(a) <= 2:
                continue
            # Skip pure punctuation/casing-only edits of ordinary words.
            if a.lower().strip("'") == b.lower().strip("'"):
                continue
            key = (a.lower(), b.lower())
            if key in seen:
                continue
            seen.add(key)
            pairs.append((a, b))
            if len(pairs) >= max(1, int(max_pairs or 8)):
                return pairs
    return pairs


def apply_vocabulary(text: Any, vocab: Iterable[Dict[str, Any]]) -> Tuple[str, List[Dict[str, str]]]:
    """Apply learned wrong->right corrections to a voice transcript, skipping common words."""
    raw = str(text or "")
    out = raw
    fixes: List[Dict[str, str]] = []
    items = [v for v in (vocab or []) if isinstance(v, dict) and v.get("wrong") and v.get("right")]
    # Longer phrases first so "pi tor" wins over "pi".
    items.sort(key=lambda v: len(str(v.get("wrong") or "")), reverse=True)
    for v in items[:60]:
        wrong = str(v.get("wrong") or "").strip()
        right = str(v.get("right") or "").strip()
        if not wrong or not right or wrong.lower() == right.lower():
            continue
        if wrong.lower() in _COMMON:
            continue
        pat = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", re.I)
        if pat.search(out):
            out = pat.sub(lambda _m: right, out)
            fixes.append({"from": wrong, "to": right})
    return out, fixes


def context_line(vocab: Iterable[Dict[str, Any]], limit: int = 20) -> str:
    """Compact cache-safe learner context line for Pi about known said->meant pairs."""
    items = [v for v in (vocab or []) if isinstance(v, dict) and v.get("wrong") and v.get("right")]
    if not items:
        return ""
    bits = ['"%s" usually means "%s"' % (str(v.get("wrong"))[:40], str(v.get("right"))[:40]) for v in items[:limit]]
    return ("Dictation vocabulary (the learner's speech recognition often mishears these; prefer the right-hand term when the left appears): "
            + "; ".join(bits) + ".")[:900]
