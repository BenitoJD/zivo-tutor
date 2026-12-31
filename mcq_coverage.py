#!/usr/bin/env python3
"""Deterministic source-point extraction and perspective planning for exhaustive MCQs.

The catalog supply plane covers every testable point of a topic's source
documents, not just a fixed number of questions. This module is pure: it splits
source text into atomic, verbatim-grounded points with stable keys, plans an
exam-paper perspective mix for each point from the exam profile, and checks
whether a captured source quote covers a point.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import mcq_studio

MIN_POINT_CHARS = 28
MIN_POINT_WORDS = 4
MAX_POINT_CHARS = 420
MAX_POINTS_PER_DOC = 500

_SPACE_RE = re.compile(r"\s+")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_CLAUSE_BOUNDARY_RE = re.compile(r"(?<=[;:])\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_BOILERPLATE_RE = re.compile(
    r"^(?:published\s*[-:]|updated\s*[-:]|last updated\s*[-:]|representative image\b|"
    r"file photo\b|image for representation\b|also read\b|read also\b|advertisement\b|"
    r"subscribe\b|share this\b|copy link\b)",
    re.I,
)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_NUMERIC_FORMATS = ("numerical_calculation", "data_interpretation")
_NON_NUMERIC_FALLBACKS = (
    "single_best", "statement_based", "assertion_reason", "exception_negative",
    "case_passage", "match_list", "sequence_order",
)


def normalize_text(value: Any) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()


def point_key(text: Any) -> str:
    norm = normalize_text(unicodedata.normalize("NFKC", str(text or ""))).casefold()
    return "p-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _trim_span(text: str, start: int, end: int) -> Tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _usable_point(clean: str) -> bool:
    if len(clean) < MIN_POINT_CHARS or len(clean) > MAX_POINT_CHARS:
        return False
    if _BOILERPLATE_RE.search(clean) or _URL_RE.search(clean):
        return False
    if sum(1 for ch in clean if ch.isalpha()) < 18:
        return False
    return len(_WORD_RE.findall(clean.casefold())) >= MIN_POINT_WORDS


def _split_long_span(text: str, start: int, end: int) -> List[Tuple[int, int]]:
    if end - start <= MAX_POINT_CHARS:
        return [(start, end)]
    out: List[Tuple[int, int]] = []
    cursor = start
    while end - cursor > MAX_POINT_CHARS:
        window = text[cursor:end]
        cut = -1
        for match in _CLAUSE_BOUNDARY_RE.finditer(window):
            pos = match.start()
            if pos <= 0:
                continue
            if pos <= MAX_POINT_CHARS:
                cut = pos
            else:
                break
        if cut <= 0:
            pos = window.rfind(" ", 0, MAX_POINT_CHARS)
            cut = pos if pos > 0 else MAX_POINT_CHARS
        s, e = _trim_span(text, cursor, cursor + cut)
        if e > s:
            out.append((s, e))
        cursor += cut
    s, e = _trim_span(text, cursor, end)
    if e > s:
        out.append((s, e))
    return out


def extract_doc_points(doc: Dict[str, Any], *, start_ord: int = 0) -> List[Dict[str, Any]]:
    """Split one source document into atomic verbatim points with stable keys."""
    text = str(doc.get("text") or "")
    if not text.strip():
        return []
    doc_id = int(doc.get("id") or 0)
    topic_id = int(doc.get("topic_id") or 0)
    spans: List[Tuple[int, int]] = []
    cursor = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(text):
        s, e = _trim_span(text, cursor, match.start())
        if e > s:
            spans.append((s, e))
        cursor = match.end()
    s, e = _trim_span(text, cursor, len(text))
    if e > s:
        spans.append((s, e))

    points: List[Dict[str, Any]] = []
    seen_keys = set()
    for s, e in spans:
        for sub_s, sub_e in _split_long_span(text, s, e):
            clean = normalize_text(text[sub_s:sub_e])
            if not _usable_point(clean):
                continue
            key = point_key(clean)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            points.append({
                "source_doc_id": doc_id,
                "topic_id": topic_id,
                "point_key": key,
                "ord": start_ord + len(points),
                "text": clean,
                "char_start": sub_s,
                "char_end": sub_e,
            })
            if len(points) >= MAX_POINTS_PER_DOC:
                return points
    return points


def extract_topic_points(docs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract ordered points across a topic's source documents."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for doc in sorted(docs, key=lambda d: (int(d.get("id") or 0), str(d.get("slug") or ""))):
        for point in extract_doc_points(doc, start_ord=len(out)):
            dedupe = (int(point["source_doc_id"]), str(point["point_key"]))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            out.append(point)
    return out


def _expand_counts(counter: Dict[str, int], total: int, fallback: str) -> List[str]:
    seq: List[str] = []
    for key, count in (counter or {}).items():
        try:
            n = int(count)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            seq.extend([str(key)] * n)
    while len(seq) < total:
        seq.append(fallback)
    return seq[:total]


def _rotate(seq: Sequence[str], salt: Any) -> List[str]:
    items = list(seq)
    if len(items) <= 1:
        return items
    digest = hashlib.sha256(str(salt or "").encode("utf-8")).hexdigest()
    shift = int(digest[:6], 16) % len(items)
    return items[shift:] + items[:shift]


def _has_number(text: str) -> bool:
    return bool(re.search(r"\d", str(text or "")))


def assign_perspectives(
    points: Sequence[Dict[str, Any]],
    profile: Dict[str, Any],
    *,
    salt: Any = "",
    used_formats: Optional[Dict[Any, Iterable[str]]] = None,
) -> List[Dict[str, Any]]:
    """Assign one exam-paper question format and cognitive level per point."""
    items = [dict(p) for p in points if isinstance(p, dict)]
    n = len(items)
    if n == 0:
        return []
    bp = mcq_studio.blueprint_targets(profile, n, salt=salt or "coverage")
    formats = _rotate(_expand_counts(bp.get("formats") or {}, n, "single_best"), salt)
    cognitive = _rotate(_expand_counts(bp.get("cognitive") or {}, n, "conceptual"), "c:" + str(salt or ""))
    difficulty = _rotate(_expand_counts(bp.get("difficulty") or {}, n, "medium"), "d:" + str(salt or ""))
    mix = mcq_studio.format_mix(profile)
    allowed = list(mix.keys()) or ["single_best"]
    non_numeric = [fid for fid in allowed if fid not in _NUMERIC_FORMATS]
    fallback_non_numeric = next(
        (fid for fid in _NON_NUMERIC_FALLBACKS if fid in allowed),
        non_numeric[0] if non_numeric else "single_best",
    )
    used_map: Dict[Any, set] = {}
    if isinstance(used_formats, dict):
        for key, values in used_formats.items():
            try:
                used_map[key] = {str(v) for v in (values or []) if str(v)}
            except Exception:
                used_map[key] = set()
    out: List[Dict[str, Any]] = []
    for idx, point in enumerate(items):
        text = str(point.get("text") or "")
        fid = formats[idx]
        if fid in _NUMERIC_FORMATS and not _has_number(text):
            fid = fallback_non_numeric
        if fid not in allowed:
            fid = fallback_non_numeric
        point_id_value = point.get("id")
        used = used_map.get(point_id_value) or used_map.get(point.get("point_key")) or set()
        if fid in used:
            used_here = set(used) | {fid}
            candidates = [f for f in allowed if f not in used_here and f not in _NUMERIC_FORMATS]
            if not candidates:
                candidates = [f for f in allowed if f not in used_here]
            fid = candidates[0] if candidates else fid
        assigned = dict(point)
        assigned["format"] = fid
        assigned["cognitive"] = cognitive[idx]
        assigned["difficulty"] = difficulty[idx]
        out.append(assigned)
    return out


def quote_covers_point(quote: Any, point_text: Any) -> bool:
    """True when a captured quote contains the full point (normalized)."""
    return mcq_studio.quote_covers_point(quote, point_text)


def points_covered_by_quote(quote: Any, points: Sequence[Dict[str, Any]]) -> List[Any]:
    return [p.get("id") if p.get("id") is not None else p.get("point_key")
            for p in points if quote_covers_point(quote, p.get("text"))]


def summarize_coverage(points: Sequence[Dict[str, Any]], *, angles: int = 1) -> Dict[str, Any]:
    angles = max(1, int(angles or 1))
    total = len(points or [])
    covered = 0
    partial = 0
    uncovered = 0
    covered_units = 0
    target_units = total * angles
    for point in points or []:
        try:
            count = int(point.get("covered_count") or 0)
        except (TypeError, ValueError):
            count = 0
        if count >= angles:
            covered += 1
        elif count > 0:
            partial += 1
        else:
            uncovered += 1
        covered_units += min(count, angles)
    remaining = max(0, target_units - covered_units)
    return {
        "total_points": total,
        "covered_points": covered,
        "partial_points": partial,
        "uncovered_points": uncovered,
        "target_units": target_units,
        "covered_units": covered_units,
        "remaining_units": remaining,
        "angles": angles,
        "pct": round((100.0 * covered_units / target_units) if target_units else 0.0, 1),
        "complete": total > 0 and remaining == 0,
    }
