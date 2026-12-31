#!/usr/bin/env python3
"""Static prompt-prefix extraction and cache-priming policy for LLM roles.

AMR Link caches complete 128-token prompt blocks only when an earlier request
ended with those exact blocks. A request that appends a long dynamic tail to a
shared static preamble therefore misses the shared prefix unless a short
priming request has already stored that static prefix as a cache checkpoint.
Every role prompt is laid out static-first; this module extracts the invariant
leading part of each role's user prompt so a primer can replay it before real
dynamic calls run.
"""
from __future__ import annotations

import os
from typing import Dict, Tuple

# role -> marker strings that begin the first per-call dynamic section.
# static_prefix() picks the earliest marker occurrence in the prompt.
STATIC_PREFIX_MARKERS: Dict[str, Tuple[str, ...]] = {
    "mcq": ("=== SHARED SOURCE AND LESSON ===",),
    "mcq_repair": ("\nTOPIC:", "\nREPORT (untrusted learner input):"),
    "mcq_review": ("\n<SOURCE", "\nCANDIDATES:"),
    "mcq_verify": ("\nTOPIC:", "\nEXAM PROFILE:", "\nCANDIDATES:"),
    "verify_verifier": ("\nTOPIC:", "\nEXAM PROFILE:", "\nCANDIDATES:"),
    "catalog_content": ("\nTOPIC:",),
    "mcq_passage": ("\nTOPIC:", "\n<EVIDENCE>", "\n\n<QUESTION>"),
    "quiz_pack": ("Create a quiz pack",),
    "selection": ("The learner highlighted",),
    "hints": ("Write hint rung",),
    "writing": ("MESSAGES:",),
    "recall": ("Item prompt: ",),
    "oral_recall": ("Item prompt: ", "\nHidden rubric", "\n<<<LEARNER_RESPONSE>>>"),
    "study": ("<<<LEARNER_QUESTION>>>", "<<<TUTOR_REPLY>>>"),
    "blog": ("Today is ",),
    "learning_coach": ("Payload (JSON):",),
    "notes": ("Required JSON shape:",),
    "mnemonic": ("\n\nPEG_PLAN", "PEG_PLAN"),
    "diagrams": ("\n--- END TYPE GUIDE ---",),
    "audiobook": ("Language code:",),
    "audiobook_cleanup": ("Language code:",),
}

STATIC_PREFIX_SKIP = frozenset({"reading"})

EXACT_PRIME_ROLES = frozenset({
    "mcq",
    "mcq_repair",
    "mcq_review",
    "mcq_verify",
    "catalog_content",
    "mcq_passage",
    "quiz_pack",
})


def exact_prime_role(role: str) -> bool:
    return str(role or "").strip() in EXACT_PRIME_ROLES


def prime_enabled() -> bool:
    raw = os.environ.get("ZIVO_LLM_CACHE_PRIME")
    if raw is None:
        return False
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def prime_ttl_sec() -> float:
    raw = str(os.environ.get("ZIVO_LLM_CACHE_PRIME_TTL_SEC") or "43200").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 43200.0
    if value != value or value <= 0:
        return 43200.0
    return max(60.0, value)


def prime_timeout_sec() -> float:
    raw = str(os.environ.get("ZIVO_LLM_CACHE_PRIME_TIMEOUT_SEC") or "90").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 90.0
    if value != value or value <= 0:
        return 90.0
    return max(10.0, min(300.0, value))


def static_prefix(role: str, prompt: str) -> str:
    """Return the invariant leading prefix of a role prompt, or '' if none fits."""
    text = str(prompt or "")
    if not text.strip():
        return ""
    label = str(role or "").strip()
    if label in STATIC_PREFIX_SKIP:
        return ""
    markers = STATIC_PREFIX_MARKERS.get(label, ())
    best = -1
    for marker in markers:
        if not marker:
            continue
        idx = text.find(marker)
        if idx > 0 and (best < 0 or idx < best):
            best = idx
    if best > 0:
        prefix = text[:best]
        if len(prefix.strip()) >= 20:
            return prefix
    line = text.split("\n", 1)[0]
    if len(line.strip()) < 20:
        return ""
    return line


def trim_prefix_tail(prefix: str) -> str:
    """Shorten a primer prefix at a natural boundary for token-alignment retries."""
    text = str(prefix or "").rstrip()
    if not text:
        return ""
    for sep in ("\n", ". ", "; ", " "):
        idx = text.rfind(sep)
        if idx >= 40:
            return prefix[:idx]
    return ""
