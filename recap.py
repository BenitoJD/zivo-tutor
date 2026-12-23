#!/usr/bin/env python3
"""Deterministic spoken session recap: structure an end-of-session voice memo into
a title, summary, decisions, card suggestions, loose ends and action items."""
from __future__ import annotations

import re
from typing import Any, Dict, List

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")

_DECISION_CUES = ("decided", "agree", "agreed", "choose", "chose", "will ", "plan to", "let's ", "lets ", "going to",
                  "resolved", "commit", "final answer", "we should", "i will", "i'll ")
_LOOSE_CUES = ("still", "not sure", "unclear", "forgot", "need to check", "confused", "don't know", "dont know",
               "unfinished", "next time", "to do", "todo", "need to learn", "need to review", "can't remember",
               "cannot remember", "wobbly", "haven't", "havent", "revisit")
_CARD_CUES = ("remember", "definition", "means", "formula", "is called", "term", "key idea", "important:", "note:")


def clean(value: Any, limit: int = 400) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:limit].strip()


def _sentences(text: str) -> List[str]:
    raw = _LONG_DASH_RE.sub("-", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))
    out = []
    for chunk in _SENT_SPLIT.split(raw):
        s = clean(_BULLET_PREFIX.sub("", chunk), 360)
        if s and len(s) >= 3:
            out.append(s)
    return out[:60]


def _strip_cue(s: str) -> str:
    return re.sub(r"^(?:and|so|also|then|but|um+|uh+|like|okay|ok|well|anyway|i think|i guess)[,\s]+", "", s, flags=re.I).strip()


def structure_recap(transcript: Any, duration_sec: Any = 0.0) -> Dict[str, Any]:
    """Turn a spoken memo into structured notes. Empty transcript -> empty structured recap."""
    raw = clean(transcript, 12000)
    sentences = _sentences(raw)
    decisions: List[str] = []
    loose_ends: List[str] = []
    card_suggestions: List[Dict[str, str]] = []
    notes: List[str] = []
    for s in sentences:
        low = s.lower()
        core = _strip_cue(s)
        if not core:
            continue
        if any(cue in low for cue in _DECISION_CUES):
            item = core[:300]
            if item not in decisions:
                decisions.append(item)
        if any(cue in low for cue in _LOOSE_CUES):
            item = core[:300]
            if item not in loose_ends:
                loose_ends.append(item)
        if any(cue in low for cue in _CARD_CUES):
            front = ""; back = ""
            m = re.match(r"(.{2,80}?)\s+(?:is|are|means|refers to)\s+(.{3,200})", core, re.I)
            if m:
                front = clean(m.group(1), 100); back = clean(m.group(2), 200)
            else:
                front = clean(re.sub(r"^(?:remember(?: that)?|note:?|key idea:?|important:?|term:?)\s*", "", core, flags=re.I), 100)
                back = clean(core, 200)
            if front and back and not any(c["front"].lower() == front.lower() for c in card_suggestions):
                card_suggestions.append({"front": front, "back": back})
        if not any(cue in low for cue in _DECISION_CUES + _LOOSE_CUES + _CARD_CUES):
            notes.append(core[:300])
    # Avoid duplicating the same sentence in both notes and decisions/loose ends.
    special = {x.lower() for x in decisions + loose_ends}
    notes = [n for n in notes if n.lower() not in special][:20]
    title = ""
    if sentences:
        title = clean(sentences[0].rstrip("."), 56)
    if not title:
        title = "Session recap"
    summary_bits = []
    if decisions:
        summary_bits.append("%d decision%s" % (len(decisions), "" if len(decisions) == 1 else "s"))
    if loose_ends:
        summary_bits.append("%d loose end%s" % (len(loose_ends), "" if len(loose_ends) == 1 else "s"))
    if card_suggestions:
        summary_bits.append("%d card suggestion%s" % (len(card_suggestions), "" if len(card_suggestions) == 1 else "s"))
    summary = ("Captured " + ", ".join(summary_bits) + " from your voice memo.") if summary_bits else (
        "A short voice memo with %d note%s." % (len(notes), "" if len(notes) == 1 else "s") if notes else "No notes captured yet.")
    try:
        dur = max(0.0, float(duration_sec or 0.0))
    except (TypeError, ValueError):
        dur = 0.0
    words = len(re.findall(r"\S+", raw))
    wpm = int(round(words * 60.0 / dur)) if dur >= 0.5 and words else 0
    return {
        "title": title, "summary": summary, "decisions": decisions[:12], "loose_ends": loose_ends[:12],
        "cards": card_suggestions[:12], "notes": notes[:20], "word_count": words,
        "duration_sec": round(dur, 2), "wpm": wpm,
        "transcript": raw,
    }
