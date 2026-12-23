#!/usr/bin/env python3
"""Content Map and scope resolution for Zivo MCQ Studio.

Turns a stored document (text + format/meta) into an offset-accurate map of
pages, slides, sheets, sections or timestamp windows, then resolves a user
scope into frozen generation chunks whose text is an exact substring of the
stored document. Pure stdlib, no database or Pi imports.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

MAP_VERSION = 1
DEFAULT_TARGET_CHARS = 6000
DEFAULT_MAX_CHARS = 8000
TIME_WINDOW_SEC = 300


class ScopeError(ValueError):
    """Scope validation error carrying a machine-readable code."""

    def __init__(self, code: str, message: Optional[str] = None):
        self.code = str(code or "invalid_scope")
        super().__init__(message or self.code)


def text_sha256(text: Any) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", unicodedata.normalize("NFKC", str(text or "")), flags=re.UNICODE))


def _u(doc_id: str, kind: str, ordinal: int, label: str, start: int, end: int,
       text: str, locator: Dict[str, Any], *, clipped: bool = False) -> Dict[str, Any]:
    body = text[start:end]
    return {
        "id": "%s:%d" % (kind, ordinal),
        "kind": kind,
        "ordinal": ordinal,
        "label": label,
        "title": label,
        "locator": locator,
        "char_start": int(start),
        "char_end": int(end),
        "chars": int(end - start),
        "words": _word_count(body),
        "clipped": bool(clipped),
        "empty": not bool(body.strip()),
    }


def _marker_units(text: str, pattern: re.Pattern, kind: str, *, doc_id: str = "",
                  label_prefix: str = "Page", locator_key: str = "page",
                  declared: Optional[int] = None) -> List[Dict[str, Any]]:
    matches = list(pattern.finditer(text))
    units: List[Dict[str, Any]] = []
    if not matches:
        return units
    if matches[0].start() > 0:
        lead = text[:matches[0].start()]
        if lead.strip():
            units.append(_u(doc_id, "block", 0, "Front matter", 0, matches[0].start(), text,
                            {"kind": "block"}))
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        try:
            num = int(m.group(1))
        except (TypeError, ValueError):
            num = idx + 1
        loc = {"kind": kind, locator_key: num, "label": "%s %d" % (label_prefix, num)}
        units.append(_u(doc_id, kind, num, "%s %d" % (label_prefix, num), start, end, text, loc))
    return units


def _section_units(text: str, doc_id: str, *, kind: str = "section") -> List[Dict[str, Any]]:
    pattern = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)
    matches = list(pattern.finditer(text))
    units: List[Dict[str, Any]] = []
    if not matches:
        return units
    if matches[0].start() > 0:
        lead = text[:matches[0].start()]
        if lead.strip():
            units.append(_u(doc_id, "block", 0, "Front matter", 0, matches[0].start(), text,
                            {"kind": "block"}))
    stack: List[Tuple[int, str]] = []
    for idx, m in enumerate(matches):
        level = len(m.group(1))
        title = re.sub(r"\s+", " ", m.group(2)).strip()[:160]
        while stack and stack[-1][0] >= level:
            stack.pop()
        path = [t for _, t in stack] + [title]
        stack.append((level, title))
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        loc = {"kind": kind, "section": title, "level": level, "section_path": path,
               "label": title}
        u = _u(doc_id, kind, idx + 1, title, start, end, text, loc)
        u["heading_path"] = path
        units.append(u)
    return units


def _timestamp_units(text: str, doc_id: str, *, kind: str = "timestamp") -> List[Dict[str, Any]]:
    pattern = re.compile(r"^\[(\d{1,3}):([0-5]\d)\]\s*", re.MULTILINE)
    matches = list(pattern.finditer(text))
    if not matches:
        return []
    first_sec = int(matches[0].group(1)) * 60 + int(matches[0].group(2))
    # Start windows aligned to the first timestamp so short clips stay in one unit.
    buckets: List[Tuple[int, int, int, int]] = []  # (bucket, start, end, start_sec, end_sec)
    cur: Optional[Dict[str, Any]] = None
    for idx, m in enumerate(matches):
        sec = int(m.group(1)) * 60 + int(m.group(2))
        bucket = int((sec - first_sec) // TIME_WINDOW_SEC)
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        if cur is None or cur["bucket"] != bucket:
            if cur is not None:
                buckets.append(cur)
            cur = {"bucket": bucket, "start": start, "end": end, "start_sec": sec, "end_sec": sec + 60}
        else:
            cur["end"] = end
            cur["end_sec"] = sec + 60
    if cur is not None:
        buckets.append(cur)
    units: List[Dict[str, Any]] = []
    if buckets and buckets[0]["start"] > 0:
        lead = text[:buckets[0]["start"]]
        if lead.strip():
            units.append(_u(doc_id, "block", 0, "Front matter", 0, buckets[0]["start"], text,
                            {"kind": "block"}))
    for idx, b in enumerate(buckets):
        start = b["start"]
        end = buckets[idx + 1]["start"] if idx + 1 < len(buckets) else len(text)
        s0 = int(b["start_sec"])
        e0 = int(min(365 * 3600, max(s0 + 1, buckets[idx + 1]["start_sec"] if idx + 1 < len(buckets) else b["end_sec"])))
        label = "%02d:%02d-%02d:%02d" % (s0 // 3600 * 60 + (s0 % 3600) // 60, s0 % 60,
                                         e0 // 3600 * 60 + (e0 % 3600) // 60, e0 % 60)
        loc = {"kind": "timestamp", "start_sec": s0, "end_sec": e0, "label": label}
        units.append(_u(doc_id, "timestamp", idx + 1, label, start, end, text, loc))
    return units


def build_content_map(document: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("document must be an object")
    text = str(document.get("text") or "")
    doc_id = str(document.get("document_id") or document.get("id") or "")
    filename = str(document.get("filename") or "document")
    fmt = str(document.get("format") or "").strip().lower()
    source = str(document.get("source") or "upload").strip().lower()
    meta = document.get("meta") if isinstance(document.get("meta"), dict) else {}
    if not fmt:
        fmt = str(meta.get("format") or "txt").lower()
    if str(document.get("mime") or "").startswith("text/") and fmt in ("", "unknown"):
        fmt = "txt"
    # Derived sources stored as txt still carry their origin in source / meta.
    meta_kind = str(meta.get("kind") or "").lower()
    warnings: List[Dict[str, Any]] = []
    units: List[Dict[str, Any]] = []
    if fmt == "pdf":
        units = _marker_units(text, re.compile(r"^\[Page (\d+)\]\s*$", re.MULTILINE),
                              "page", doc_id=doc_id, label_prefix="Page", locator_key="page")
    elif fmt == "pptx":
        units = _marker_units(text, re.compile(r"^\[Slide (\d+)\]\s*$", re.MULTILINE),
                              "slide", doc_id=doc_id, label_prefix="Slide", locator_key="slide")
    elif fmt == "xlsx":
        units = _marker_units(text, re.compile(r"^# Sheet:\s*(.+?)\s*$", re.MULTILINE),
                              "sheet", doc_id=doc_id, label_prefix="Sheet", locator_key="sheet")
    elif source in ("audio", "lecture") or meta_kind in ("audio", "youtube", "lecture"):
        units = _timestamp_units(text, doc_id)
    elif fmt in ("docx", "html", "md", "markdown", "epub"):
        units = _section_units(text, doc_id, kind="section")
        if fmt == "epub" and units:
            warnings.append({"code": "epub_chapters_inferred",
                             "message": "Chapters are inferred from extracted headings for this stored document."})
    if not units:
        if text.strip():
            loc = {"kind": "document", "label": "Whole document"}
            units = [_u(doc_id, "chunk", 1, "Whole document", 0, len(text), text, loc)]
    # Keep only non-overlapping sorted spans; ensure full coverage where possible.
    units = sorted([u for u in units if u["char_end"] > u["char_start"]], key=lambda u: (u["char_start"], u["char_end"]))
    for i, u in enumerate(units):
        if not u.get("id"):
            u["id"] = "%s:%d" % (u["kind"], i + 1)
    kinds = [u["kind"] for u in units]
    if "page" in kinds:
        primary = "pages"; selector = "page_ranges"
    elif "slide" in kinds:
        primary = "slides"; selector = "slide_ranges"
    elif "sheet" in kinds:
        primary = "sheets"; selector = "sheet_ids"
    elif "timestamp" in kinds:
        primary = "time"; selector = "time_ranges"
    elif "section" in kinds:
        primary = "sections"; selector = "unit_ids"
    else:
        primary = "chunks"; selector = "unit_ids"
    declared_pages = None
    try:
        if meta.get("pages") is not None:
            declared_pages = int(meta.get("pages"))
    except (TypeError, ValueError):
        declared_pages = None
    mapped_pages = sorted({int(u["locator"].get("page")) for u in units if u["kind"] == "page" and u["locator"].get("page")})
    missing_pages: List[int] = []
    if declared_pages and declared_pages > 0:
        mapped_set = set(mapped_pages)
        missing_pages = [p for p in range(1, declared_pages + 1) if p not in mapped_set]
        if missing_pages:
            warnings.append({"code": "not_mapped_pages", "pages": missing_pages[:60],
                             "count": len(missing_pages),
                             "message": "%d page(s) have no stored text." % len(missing_pages)})
    truncated = bool(document.get("truncated"))
    if truncated:
        warnings.append({"code": "text_truncated", "message": "Stored text was truncated at the ingest cap."})
    if meta.get("truncated") and not truncated:
        warnings.append({"code": "text_truncated", "message": "Extraction was truncated at the format cap."})
    if meta.get("parts_truncated"):
        warnings.append({"code": "parts_truncated", "message": "Parts of this file were skipped at a format cap."})
    ocr_pages = meta.get("ocr_pages")
    if ocr_pages and declared_pages and declared_pages > int(ocr_pages):
        warnings.append({"code": "ocr_pages_capped", "ocr_pages": ocr_pages,
                         "message": "OCR read only the first %s pages of this scanned PDF." % ocr_pages})
    if fmt == "image" and meta.get("ocr_confidence") is not None:
        try:
            conf = float(meta.get("ocr_confidence"))
            if conf < 70:
                warnings.append({"code": "low_ocr_confidence", "confidence": conf,
                                 "message": "OCR confidence is low; check the extracted text."})
        except (TypeError, ValueError):
            pass
    total_chars = len(text)
    covered_chars = sum(max(0, min(total_chars, u["char_end"]) - max(0, u["char_start"])) for u in units)
    status = "empty" if not text.strip() else ("partial" if (truncated or bool(meta.get("parts_truncated")) or missing_pages) else "ok")
    word_count = _word_count(text)
    axes = {
        primary: {
            "selector": selector,
            "count": len(units),
            "declared": declared_pages if primary == "pages" else (meta.get("slides") if primary == "slides" else meta.get("chapters")),
        },
    }
    fingerprint_source = {
        "map_version": MAP_VERSION, "format": fmt, "source": source,
        "text_sha256": text_sha256(text),
        "units": [[u["kind"], u.get("ordinal"), u["char_start"], u["char_end"]] for u in units],
    }
    cm = {
        "schema": MAP_VERSION,
        "map_version": MAP_VERSION,
        "document_id": doc_id,
        "filename": filename,
        "format": fmt,
        "source": source,
        "chars": total_chars,
        "words": word_count,
        "status": status,
        "text_sha256": text_sha256(text),
        "fingerprint": hashlib.sha256(_canonical_json(fingerprint_source).encode("utf-8")).hexdigest(),
        "primary_axis": primary,
        "axes": axes,
        "units": units,
        "coverage": {
            "text_chars": total_chars,
            "mapped_chars": covered_chars,
            "mapped_ratio": round(covered_chars / total_chars, 4) if total_chars else 0.0,
            "declared_pages": declared_pages,
            "mapped_pages": len(mapped_pages),
            "missing_pages": missing_pages,
            "ocr_pages": ocr_pages,
        },
        "warnings": warnings,
    }
    return cm


def get_content_map(document: Dict[str, Any], stored_structure: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return a cached-style Content Map, reusing a stored structure when text matches."""
    if isinstance(stored_structure, dict):
        if (int(stored_structure.get("map_version") or 0) == MAP_VERSION
                and stored_structure.get("text_sha256") == text_sha256(document.get("text") or "")
                and stored_structure.get("document_id") == str(document.get("document_id") or document.get("id") or "")):
            return stored_structure
    return build_content_map(document)


def _overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def _merge_intervals(intervals: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    ordered = sorted((int(a), int(b)) for a, b in intervals if int(b) > int(a))
    out: List[List[int]] = []
    for a, b in ordered:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _range_pairs(raw: Any, name: str) -> List[Tuple[int, int]]:
    if not isinstance(raw, list) or not raw:
        raise ScopeError("invalid_scope", name + " must be a non-empty list of ranges")
    out: List[Tuple[int, int]] = []
    for pair in raw:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in pair)):
            raise ScopeError("invalid_scope", name + " ranges must be [start, end] integers")
        a, b = int(pair[0]), int(pair[1])
        if b < a:
            raise ScopeError("invalid_scope", name + " range is reversed")
        out.append((a, b))
    return out


def _select_units_for_doc(cm: Dict[str, Any], selectors: Any, *, allow_partial: bool,
                          issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(selectors, list) or not selectors:
        raise ScopeError("invalid_scope", "each selected document needs at least one selector")
    units = cm.get("units") or []
    chosen: Dict[str, Dict[str, Any]] = {}
    for sel in selectors:
        if not isinstance(sel, dict):
            raise ScopeError("invalid_scope", "selector must be an object")
        kind = str(sel.get("kind") or "").strip()
        if kind == "all":
            for u in units:
                if not u.get("empty"):
                    chosen[u["id"]] = u
            continue
        if kind in ("page_ranges", "slide_ranges"):
            loc_key = "page" if kind == "page_ranges" else "slide"
            unit_kind = "page" if loc_key == "page" else "slide"
            if not any(u["kind"] == unit_kind for u in units):
                raise ScopeError("invalid_scope", "%s is not available for this document" % kind)
            ranges = _range_pairs(sel.get("ranges"), kind)
            by_loc = {int(u["locator"].get(loc_key)): u for u in units
                      if u["kind"] == unit_kind and isinstance(u["locator"].get(loc_key), int)}
            declared = None
            try:
                if unit_kind == "page":
                    declared = cm.get("coverage", {}).get("declared_pages")
                else:
                    declared = (cm.get("axes") or {}).get("slides", {}).get("declared")
                declared = int(declared) if declared else None
            except (TypeError, ValueError):
                declared = None
            for a, b in ranges:
                if a < 1:
                    raise ScopeError("invalid_scope", "%s ranges are 1-based" % kind)
                if declared is not None and b > declared:
                    issues.append({"code": "out_of_range", "kind": kind, "from": a, "to": b,
                                   "declared": declared})
                    if not allow_partial:
                        raise ScopeError("scope_unavailable", "Requested range exceeds the document's declared %s." % loc_key)
                for num in range(a, min(b, declared or b) + 1):
                    u = by_loc.get(num)
                    if u is None:
                        issues.append({"code": "not_mapped", "kind": loc_key, "value": num})
                    elif not u.get("empty"):
                        chosen[u["id"]] = u
            continue
        if kind == "time_ranges":
            uni_units = [u for u in units if u["kind"] == "timestamp"]
            if not uni_units:
                raise ScopeError("invalid_scope", "time_ranges is not available for this document")
            ranges = _range_pairs(sel.get("ranges"), kind)
            for a, b in ranges:
                if a < 0 or b < a:
                    raise ScopeError("invalid_scope", "time_ranges must be non-negative start/end seconds")
                matched = False
                for u in uni_units:
                    s0 = int(u["locator"].get("start_sec") or 0)
                    e0 = int(u["locator"].get("end_sec") or s0 + 1)
                    if s0 < b and a < e0:
                        chosen[u["id"]] = u
                        matched = True
                if not matched:
                    issues.append({"code": "not_mapped", "kind": "time", "from": a, "to": b})
            continue
        if kind == "unit_ids":
            raw_ids = sel.get("ids")
            if not isinstance(raw_ids, list) or not raw_ids:
                raise ScopeError("invalid_scope", "unit_ids needs a non-empty ids list")
            by_id = {u["id"]: u for u in units}
            for raw_id in raw_ids:
                uid = str(raw_id or "").strip()
                u = by_id.get(uid)
                if u is None:
                    raise ScopeError("invalid_scope", "unknown unit id: " + uid[:80])
                if not u.get("empty"):
                    chosen[uid] = u
            continue
        raise ScopeError("invalid_scope", "unsupported selector kind: " + kind[:40])
    if not chosen and issues and not allow_partial:
        raise ScopeError("scope_unavailable", "Selected scope has no mapped text.")
    if issues and not allow_partial:
        raise ScopeError("scope_unavailable", "Part of the selected scope has no stored text.")
    return sorted(chosen.values(), key=lambda u: (u["char_start"], u["char_end"]))


def _split_interval(text: str, start: int, end: int, target: int, max_chars: int) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    cursor = start
    total = end - start
    if total <= 0:
        return out
    if total <= max_chars:
        return [(start, end)]
    while cursor < end:
        remaining = end - cursor
        if remaining <= max_chars:
            out.append((cursor, end))
            break
        lo = cursor + min(target, max_chars)
        hi = min(end, cursor + max_chars)
        if lo > hi:
            lo = hi
        window = text[cursor:hi]
        cut = -1
        # Prefer double newline, then newline, sentence punctuation, whitespace.
        for pat in (r"\n\s*\n", r"\n", r"[.!?।]\s", r"\s"):
            last = None
            for m in re.finditer(pat, window):
                pos = cursor + m.end()
                if cursor + target * 0.45 <= pos <= hi:
                    last = pos
            if last is not None:
                cut = last
                break
        if cut < 0 or cut <= cursor:
            cut = hi
        if cut < end:
            out.append((cursor, cut))
            cursor = cut
        else:
            out.append((cursor, end))
            break
    return out


def _chunk_kind_for(document: Dict[str, Any], text: str) -> str:
    fmt = str(document.get("format") or "").lower()
    source = str(document.get("source") or "").lower()
    if fmt == "pptx":
        return "slides"
    if source in ("audio", "lecture"):
        return "transcript"
    if fmt in ("xlsx", "csv"):
        return "table"
    lines = [ln for ln in text.splitlines() if ln.count("|") >= 2]
    if len(lines) >= 5:
        return "table"
    if fmt == "pdf":
        return "prose"
    return "notes" if fmt in ("md", "markdown") else "prose"


def split_scope_chunks(document: Dict[str, Any], cm: Dict[str, Any],
                       selected_units: Sequence[Dict[str, Any]], *,
                       target_chars: int = DEFAULT_TARGET_CHARS,
                       max_chars: int = DEFAULT_MAX_CHARS,
                       start_chunk_no: int = 1) -> List[Dict[str, Any]]:
    text = str(document.get("text") or "")
    doc_id = str(document.get("document_id") or document.get("id") or "")
    filename = str(document.get("filename") or "document")
    intervals = _merge_intervals((u["char_start"], u["char_end"]) for u in selected_units)
    chunks: List[Dict[str, Any]] = []
    cno = start_chunk_no
    for a, b in intervals:
        for cs, ce in _split_interval(text, a, b, target_chars, max_chars):
            body = text[cs:ce]
            if not body.strip():
                continue
            prov = []
            for u in selected_units:
                if _overlap(cs, ce, u["char_start"], u["char_end"]):
                    prov.append({"unit_id": u["id"], "label": u.get("label") or u.get("title") or "",
                                 "locator": dict(u.get("locator") or {}),
                                 "char_start": max(cs, u["char_start"]), "char_end": min(ce, u["char_end"])})
            primary = dict((prov[0].get("locator") if prov else {}) or {})
            if prov and not primary:
                primary = {"label": prov[0].get("label") or "Chunk"}
            loc = {"page": primary.get("page"), "slide": primary.get("slide"), "sheet": primary.get("sheet"),
                   "section": primary.get("section") or primary.get("label"),
                   "start_sec": primary.get("start_sec"), "end_sec": primary.get("end_sec"),
                   "label": primary.get("label") or "Chunk %d" % cno}
            kind = _chunk_kind_for(document, body)
            try:
                import mcq_studio
                units = mcq_studio.count_units(body)
            except Exception:
                units = float(_word_count(body))
            chunks.append({
                "chunk_id": "c%04d" % cno,
                "document_id": doc_id,
                "filename": filename,
                "text": body,
                "text_sha256": text_sha256(body),
                "char_start": cs,
                "char_end": ce,
                "words": _word_count(body),
                "units": round(float(units), 2),
                "kind": kind,
                "narrative_factor": 0.85 if kind == "narrative" else 1.0,
                "primary_locator": loc,
                "provenance": prov,
            })
            cno += 1
    return chunks


def _focus_filter(chunks: List[Dict[str, Any]], focus: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    f = re.sub(r"\s+", " ", str(focus or "")).strip()[:300]
    if not f or not chunks:
        return chunks, {"text": f, "status": "none", "matched_chunks": len(chunks)}
    terms = [t for t in re.findall(r"[A-Za-z0-9\u0900-\u097f\u3040-\u30ff\u4e00-\u9fff]+", f.casefold()) if len(t) >= 2]
    if not terms:
        return chunks, {"text": f, "status": "no_match", "matched_chunks": 0}
    scored: List[Tuple[int, int, Dict[str, Any]]] = []
    for i, c in enumerate(chunks):
        blob = (str(c.get("text") or "") + " " + " ".join(
            str(p.get("label") or "") + " " + str((p.get("locator") or {}).get("section") or "")
            for p in (c.get("provenance") or []) if isinstance(p, dict))).casefold()
        score = 0
        for t in terms:
            count = blob.count(t)
            if count:
                score += min(count, 5)
            if t in str((c.get("primary_locator") or {}).get("section") or "").casefold():
                score += 3
        if score > 0:
            scored.append((score, i, c))
    if not scored:
        return chunks, {"text": f, "status": "no_match", "matched_chunks": 0}
    scored.sort(key=lambda x: (-x[0], x[1]))
    kept = [c for _, _, c in scored]
    return kept, {"text": f, "status": "matched", "matched_chunks": len(kept)}


def resolve_scope(documents: Sequence[Dict[str, Any]], payload: Dict[str, Any], *,
                  words_per_item: int = 140,
                  maps: Optional[Dict[str, Dict[str, Any]]] = None,
                  target_chars: int = DEFAULT_TARGET_CHARS,
                  max_chars: int = DEFAULT_MAX_CHARS) -> Dict[str, Any]:
    """Resolve a scope request to frozen chunks and an honest coverage report.

    ``documents`` contains the selected stored documents (optionally a pseudo
    document with id ``text`` for pasted notes). ``payload`` follows::

        {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges",
          "ranges": [[1, 20]]}]}], "focus": "...", "allow_partial": false}
    """
    if not isinstance(payload, dict):
        raise ScopeError("invalid_scope", "scope must be an object")
    if not isinstance(documents, (list, tuple)):
        raise ScopeError("invalid_scope", "documents must be a list")
    allow_partial = bool(payload.get("allow_partial"))
    focus_text = re.sub(r"\s+", " ", str(payload.get("focus") or "")).strip()[:300]
    docs_by_id = {str(d.get("document_id") or d.get("id") or ""): d for d in documents if isinstance(d, dict)}
    selectors = payload.get("documents")
    doc_plans: List[Tuple[str, Any]] = []
    if selectors is None:
        doc_ids = payload.get("document_ids") if isinstance(payload.get("document_ids"), list) else []
        for did in doc_ids:
            doc_plans.append((str(did), [{"kind": "all"}]))
    else:
        if not isinstance(selectors, list):
            raise ScopeError("invalid_scope", "scope.documents must be a list")
        for entry in selectors:
            if not isinstance(entry, dict):
                raise ScopeError("invalid_scope", "scope document entry must be an object")
            did = str(entry.get("document_id") or entry.get("id") or "").strip()
            if not did:
                raise ScopeError("invalid_scope", "document_id is required")
            doc_plans.append((did, entry.get("select") or entry.get("selectors")))
    # Auto-select pasted text pseudo document when present and not explicitly scoped.
    if "text" in docs_by_id and docs_by_id["text"].get("text", "").strip():
        if not any(did == "text" for did, _ in doc_plans):
            doc_plans.append(("text", [{"kind": "all"}]))
    if not doc_plans:
        raise ScopeError("empty_scope", "Select at least one document, page, section or text.")
    merged_plans: Dict[str, List[Any]] = {}
    order: List[str] = []
    for did, sels in doc_plans:
        if did not in docs_by_id:
            raise ScopeError("document_missing", "Selected document was not found: " + did[:80])
        if did not in merged_plans:
            merged_plans[did] = []
            order.append(did)
        if isinstance(sels, list):
            merged_plans[did].extend(sels)
        else:
            raise ScopeError("invalid_scope", "select must be a list")
    issues: List[Dict[str, Any]] = []
    all_chunks: List[Dict[str, Any]] = []
    doc_summaries: List[Dict[str, Any]] = []
    selected_words = 0
    cno = 1
    for did in order:
        doc = docs_by_id[did]
        cm = None
        if maps and isinstance(maps.get(did), dict):
            cm = maps[did]
        if not cm:
            stored = None
            if did != "text":
                try:
                    import history_db
                    stored = history_db.get_document_structure(did, text_sha256=text_sha256(doc.get("text") or ""))
                except Exception:
                    stored = None
            cm = get_content_map(doc, stored)
        units = _select_units_for_doc(cm, merged_plans[did], allow_partial=allow_partial, issues=issues)
        if not units:
            continue
        chunks = split_scope_chunks(doc, cm, units, target_chars=target_chars,
                                    max_chars=max_chars, start_chunk_no=cno)
        cno += len(chunks)
        # Do not double count overlapping units when merging.
        merged = _merge_intervals((u["char_start"], u["char_end"]) for u in units)
        words = sum(_word_count(str(doc.get("text") or "")[a:b]) for a, b in merged)
        selected_words += words
        all_chunks.extend(chunks)
        doc_summaries.append({
            "document_id": did,
            "filename": doc.get("filename") or "document",
            "format": cm.get("format") or doc.get("format") or "",
            "selected_units": [u["id"] for u in units],
            "selected_words": words,
            "chunks": len(chunks),
            "status": cm.get("status"),
            "warnings": cm.get("warnings") or [],
            "coverage": cm.get("coverage") or {},
        })
    if not all_chunks:
        raise ScopeError("scope_unavailable", "The selected scope has no readable text.")
    all_chunks, focus_info = _focus_filter(all_chunks, focus_text)
    if focus_text and focus_info.get("status") == "no_match":
        issues.append({"code": "focus_no_match", "focus": focus_text})
    wpm = max(30, int(words_per_item or 140))
    total_units = sum(float(c.get("units") or 0) for c in all_chunks)
    return {
        "schema": 1,
        "status": "partial" if issues else "ok",
        "documents": doc_summaries,
        "chunks": all_chunks,
        "selected_words": int(selected_words),
        "frozen_units": round(total_units, 2),
        "estimated_items": int(math.floor(total_units / wpm)) if total_units >= wpm * 0.5 else 0,
        "words_per_item": wpm,
        "focus": focus_info,
        "issues": issues,
    }


def public_map(cm: Dict[str, Any], *, include_units: bool = True) -> Dict[str, Any]:
    """Compact Content Map for HTTP responses (no full document text)."""
    out = dict(cm)
    units = out.get("units") if include_units else None
    if include_units and isinstance(units, list):
        out["units"] = [{
            "id": u.get("id"), "kind": u.get("kind"), "ordinal": u.get("ordinal"),
            "label": u.get("label"), "locator": u.get("locator") or {},
            "char_start": u.get("char_start"), "char_end": u.get("char_end"),
            "chars": u.get("chars"), "words": u.get("words"), "empty": bool(u.get("empty")),
        } for u in units]
    return out
