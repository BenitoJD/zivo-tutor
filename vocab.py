#!/usr/bin/env python3
"""Vocabulary notebook helpers: validation and deterministic context gloss extraction."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List, Optional

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")
_VOCAB_CONTEXT_CAP = 500


def clean_text(value: Any, limit: int = 240) -> str:
    s = _LONG_DASH_RE.sub("-", str(value or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def clean_term(value: Any) -> str:
    s = clean_text(value, 120)
    if not s:
        raise ValueError("term is required")
    return s


def clean_meaning(value: Any, limit: int = 500) -> str:
    return clean_text(value, limit)


def extract_gloss(term: Any, context: Any) -> str:
    """Pull the shortest sentence containing the term from nearby context, deterministically."""
    t = clean_text(term, 120)
    ctx = clean_text(context, 4000)
    if not t or not ctx:
        return ""
    try:
        pat = re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.I)
    except re.error:
        pat = re.compile(re.escape(t), re.I)
    if not pat.search(ctx):
        # Try just the first word for multiword terms.
        first = t.split()[0]
        if first and first.lower() != t.lower():
            pat = re.compile(r"(?<!\w)" + re.escape(first) + r"(?!\w)", re.I)
    sentences = [clean_text(s, 300) for s in _SENT_SPLIT.split(ctx) if clean_text(s, 300)]
    matches = [s for s in sentences if pat.search(s)]
    if not matches:
        return ""
    matches.sort(key=lambda s: (len(s), s))
    return matches[0][:300].strip()


def _clean_context_piece(value: Any, limit: int) -> str:
    """Strip controls and long dashes, collapse whitespace and cap one context piece."""
    raw = str(value or "")
    chars = []
    for ch in raw:
        if unicodedata.category(ch) in ("Cc", "Cf"):
            chars.append(" ")
        else:
            chars.append(ch)
    s = _LONG_DASH_RE.sub("-", "".join(chars))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def language_code_for(value: Any, default: str = "en") -> str:
    """Map a profile / target language label or code to en/es/hi/mr/ar."""
    import learner_style
    return learner_style.target_language_code(value, default=default)


def context_line(entries: Iterable[Any], limit: int = 12) -> str:
    """Compact plain-text vocabulary practice line for learner context (max ~500 chars).

    Format: "Vocabulary to practice: word (meaning) [language]; ...". Entries with a
    missing meaning render as "word [language]"; control characters are stripped and
    long dashes become plain hyphens. Deterministic and cache-safe.
    """
    try:
        lim = max(1, min(int(limit or 12), 24))
    except (TypeError, ValueError):
        lim = 12
    prefix = "Vocabulary to practice: "
    bits: List[str] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        term = _clean_context_piece(entry.get("term"), 60)
        if not term:
            continue
        meaning = _clean_context_piece(entry.get("meaning"), 70)
        lang = _clean_context_piece(entry.get("language"), 12).lower() or "en"
        piece = term + (" (" + meaning + ")" if meaning else "") + " [" + lang + "]"
        candidate = prefix + "; ".join(bits + [piece])
        if len(candidate) <= _VOCAB_CONTEXT_CAP:
            bits.append(piece)
        elif not bits:
            room = _VOCAB_CONTEXT_CAP - len(prefix)
            if room > 1:
                bits.append(piece[:room - 1].rstrip() + ".")
        else:
            break
        if len(bits) >= lim:
            break
    if not bits:
        return ""
    return (prefix + "; ".join(bits))[:_VOCAB_CONTEXT_CAP]


def record_public(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "term": row.get("term") or "",
        "meaning": row.get("meaning") or "",
        "language": row.get("language") or "en",
        "source": row.get("source") or "manual",
        "source_session_id": row.get("source_session_id"),
        "source_message_id": row.get("source_message_id"),
        "document_id": row.get("document_id"),
        "due_at": row.get("due_at").isoformat() if hasattr(row.get("due_at"), "isoformat") else row.get("due_at"),
        "interval_days": float(row.get("interval_days") or 0.0),
        "ease": float(row["ease"]) if row.get("ease") is not None else 2.5,
        "reps": int(row.get("reps") or 0),
        "lapses": int(row.get("lapses") or 0),
        "streak": int(row.get("streak") or 0),
        "last_grade": row.get("last_grade"),
        "due": False,
        "last_reviewed_at": row.get("last_reviewed_at").isoformat() if hasattr(row.get("last_reviewed_at"), "isoformat") else row.get("last_reviewed_at"),
        "created_at": row.get("created_at").isoformat() if hasattr(row.get("created_at"), "isoformat") else row.get("created_at"),
        "updated_at": row.get("updated_at").isoformat() if hasattr(row.get("updated_at"), "isoformat") else row.get("updated_at"),
    }
