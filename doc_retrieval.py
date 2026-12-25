#!/usr/bin/env python3
"""Cheap, index-free document reading and keyword retrieval for Zivo.

No embedding model, no vector database and no prebuilt search index are needed.
Uploaded files are extracted once on upload (file_ingest.py) and their full text lives
in memory for the session. At question time this module does two inexpensive things:

1. ``build_document_context(query, items)`` builds the attachment context for the Pi
   tutor prompt. When the combined extracted text fits the budget (default 240,000
   characters) every file is passed through in full, exactly as before. When the
   upload batch is larger, each file gets a fair, relevance-weighted share of the
   budget: a short document map plus the best passages ranked on the fly with a small
   deterministic BM25-style scorer. Nothing is stored; scoring takes milliseconds.
2. ``search_documents(...)`` powers the Pi ``search_documents`` tool: the tutor can
   search the full stored text of the uploaded files with new keywords at any time
   during a turn, even when only excerpts were placed in the initial prompt.

CLI (used by the Pi extension harness/extensions/zivo-research.ts):
    python doc_retrieval.py search '<json request>'
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_CONTEXT_BUDGET = int(os.environ.get('ZIVO_ATTACH_CONTEXT_CHARS', '240000'))
DEFAULT_PASSAGE_CHARS = 1400
DEFAULT_SEARCH_CHARS = 22000
DEFAULT_SEARCH_TOP_K = 8
MAX_SEARCH_TOP_K = 14

_STOPWORDS = set(
    "a an the and or but if then else of to in on at by for with from as is are was were be been being am "
    "do does did doing have has had having i you he she it we they me him her us them my your his its our "
    "their this that these those there here what which who whom whose when where why how not no yes so than "
    "too very can could should would will just about into over under again more most such only own same other "
    "some any each few both all also may might must shall onto upon within without through during before after "
    "above below between out up down off".split()
)


def _stem(word: str) -> str:
    w = word
    if len(w) <= 2:
        return w
    if w.endswith("'s"):
        w = w[:-2]
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("sses") and len(w) > 5:
        return w[:-2]
    if w.endswith("es") and len(w) > 4 and w[-3] in "sxzh":
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    if w.endswith("ing") and len(w) > 5:
        w = w[:-3]
        if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
            w = w[:-1]
        return w
    if w.endswith("ed") and len(w) > 4:
        w = w[:-2]
        if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
            w = w[:-1]
        return w
    return w


def tokenize(text: Any) -> List[str]:
    """Lowercase word tokens with light stemming; hyphenated codes keep both forms."""
    raw = str(text or "").lower()
    tokens: List[str] = []
    for match in re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", raw):
        if "-" in match or "_" in match:
            parts = [p for p in re.split(r"[-_]", match) if p]
            if 2 <= len(match) <= 64:
                tokens.append(match)
            for p in parts:
                if len(p) >= 2 and p not in _STOPWORDS:
                    tokens.append(_stem(p))
        else:
            if len(match) >= 2 and match not in _STOPWORDS:
                tokens.append(_stem(match))
    return tokens


def query_terms(query: Any) -> List[str]:
    seen = set()
    out: List[str] = []
    for t in tokenize(query):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def normalize_text(text: Any) -> str:
    t = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("\x00", " ").replace("\f", "\n\n")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _split_passages_loc(text: Any, target_chars: int = DEFAULT_PASSAGE_CHARS):
    """Split into (chunk_text, {page, section}) pairs with locator awareness.

    Recognises ``[Page N]``, ``[Slide N]`` (both map to ``page``), ``#`` headings and
    ``[MM:SS]`` transcript timestamps (headings and timestamps map to ``section``).
    """
    t = normalize_text(text)
    if not t:
        return []
    target = max(40, int(target_chars or DEFAULT_PASSAGE_CHARS))
    current = {"page": None, "section": None}
    paragraphs: List[Tuple[str, Dict[str, Any]]] = []
    buf_lines: List[str] = []
    buf_loc: Optional[Dict[str, Any]] = None
    page_re = re.compile(r"^\[Page\s+(\d{1,4})\]\s*(.*)$", re.I)
    slide_re = re.compile(r"^\[Slide\s+(\d{1,4})\]\s*(.*)$", re.I)
    ts_re = re.compile(r"^\[(\d{1,3}):([0-5]\d)\]\s*(.*)$")
    heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

    def snapshot() -> Dict[str, Any]:
        return {"page": current["page"], "section": current["section"]}

    def flush_para() -> None:
        nonlocal buf_lines, buf_loc
        if not buf_lines:
            buf_loc = None
            return
        para = "\n".join(buf_lines).strip()
        buf_lines = []
        loc = buf_loc if buf_loc is not None else snapshot()
        buf_loc = None
        if para:
            paragraphs.append((para, loc))

    for raw_line in t.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            flush_para()
            continue
        m_page = page_re.match(stripped)
        m_slide = slide_re.match(stripped)
        m_ts = ts_re.match(stripped)
        if m_page or m_slide or m_ts:
            flush_para()
            if m_page:
                current["page"] = int(m_page.group(1))
                current["section"] = None
                rest = m_page.group(2).strip()
            elif m_slide:
                current["page"] = int(m_slide.group(1))
                current["section"] = None
                rest = m_slide.group(2).strip()
            else:
                current["section"] = "%s:%s" % (m_ts.group(1).zfill(2), m_ts.group(2))
                rest = m_ts.group(3).strip()
            if rest:
                buf_loc = snapshot()
                buf_lines.append(rest)
            continue
        mh = heading_re.match(stripped)
        if mh:
            flush_para()
            current["section"] = mh.group(2).strip()[:200]
            buf_loc = snapshot()
            buf_lines.append(stripped)
            continue
        if not buf_lines:
            buf_loc = snapshot()
        buf_lines.append(raw_line.rstrip())
    flush_para()

    out: List[Tuple[str, Dict[str, Any]]] = []
    buf: List[str] = []
    size = 0
    group_loc: Optional[Dict[str, Any]] = None

    def flush() -> None:
        nonlocal buf, size, group_loc
        if buf:
            out.append(("\n\n".join(buf), group_loc or {"page": None, "section": None}))
            buf = []
            size = 0
            group_loc = None

    for para, loc in paragraphs:
        if len(para) > int(target * 1.6):
            flush()
            sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", para) if x.strip()]
            cur: List[str] = []
            cur_len = 0
            for sent in sentences:
                if len(sent) > target:
                    if cur:
                        out.append((" ".join(cur), loc))
                        cur = []
                        cur_len = 0
                    for i in range(0, len(sent), target):
                        piece = sent[i:i + target].strip()
                        if piece:
                            out.append((piece, loc))
                    continue
                if cur and cur_len + len(sent) + 1 > target:
                    out.append((" ".join(cur), loc))
                    cur = []
                    cur_len = 0
                cur.append(sent)
                cur_len += len(sent) + 1
            if cur:
                out.append((" ".join(cur), loc))
            continue
        if buf and (size + len(para) + 2 > target or group_loc != loc):
            flush()
        if not buf:
            group_loc = loc
        buf.append(para)
        size += len(para) + 2
    flush()
    return out


def split_passages_with_locators(text: Any, target_chars: int = DEFAULT_PASSAGE_CHARS):
    """Split text into passages and return [(passage_text, {page, section})]."""
    return _split_passages_loc(text, target_chars)


def split_passages(text: Any, target_chars: int = DEFAULT_PASSAGE_CHARS) -> List[str]:
    """Split extracted text into readable passages around ``target_chars``."""
    return [c for c, _loc in _split_passages_loc(text, target_chars)]


def bm25_rank(query: Any, chunks: List[str], k1: float = 1.5, b: float = 0.75,
              chunk_tokens: Optional[List[List[str]]] = None) -> List[float]:
    """Small deterministic BM25-style scorer (no external dependencies, no persisted index)."""
    terms = query_terms(query)
    n = len(chunks)
    if not terms or n == 0:
        return [0.0] * n
    toks_list = chunk_tokens if chunk_tokens is not None else [tokenize(c) for c in chunks]
    avgdl = (sum(len(t) for t in toks_list) / float(n)) or 1.0
    df: Counter = Counter()
    for toks in toks_list:
        for term in set(toks):
            df[term] += 1
    q_lower = re.sub(r"\s+", " ", str(query or "").lower()).strip(" ?!.")
    phrase_ok = 4 <= len(q_lower) <= 160
    scores = [0.0] * n
    for idx, toks in enumerate(toks_list):
        tf = Counter(toks)
        dl = len(toks) or 1
        score = 0.0
        matched = 0
        for term in terms:
            f = tf.get(term, 0)
            if not f:
                continue
            matched += 1
            idf = math.log(1.0 + (n - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            score += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
        score += matched * 0.35
        if phrase_ok and matched and q_lower in chunks[idx].lower():
            score += 2.5
        scores[idx] = score
    return scores


def _even_indices(total: int, count: int) -> List[int]:
    if total <= 0 or count <= 0:
        return []
    if total <= count:
        return list(range(total))
    step = (total - 1) / float(count - 1) if count > 1 else 1.0
    return sorted({int(round(i * step)) for i in range(count)})


def select_passages(query: Any, text: Any, budget_chars: int = 48000,
                    max_passages: int = 12) -> Tuple[List[Dict[str, Any]], int, bool]:
    """Pick ranked passages for one document within ``budget_chars``.

    Returns (passages sorted in original document order, total_passage_count, keyword_matched).
    """
    pairs = split_passages_with_locators(text)
    chunks = [c for c, _loc in pairs]
    locators = [_loc for _c, _loc in pairs]
    total = len(chunks)
    if total == 0:
        return [], 0, False
    budget_chars = max(500, int(budget_chars))
    max_passages = max(1, int(max_passages))
    scores = bm25_rank(query or "", chunks)
    keyword_matched = bool(scores and max(scores) > 0.0)
    if not keyword_matched:
        indices = _even_indices(total, min(max_passages, total))
    else:
        order = sorted(range(total), key=lambda i: (-scores[i], i))
        chosen: List[int] = []
        used = 0
        for i in order:
            if len(chosen) >= max_passages:
                break
            c = chunks[i]
            if chosen and used + len(c) > budget_chars:
                continue
            chosen.append(i)
            used += len(c) + 40
            if used >= budget_chars:
                break
        indices = sorted(chosen) if chosen else [order[0]]
    passages: List[Dict[str, Any]] = []
    used = 0
    for i in indices:
        c = chunks[i]
        remaining = budget_chars - used
        if remaining <= 80:
            break
        take = c if len(c) <= remaining else c[:remaining].rstrip() + " ..."
        loc = locators[i] if i < len(locators) else {"page": None, "section": None}
        passages.append({'index': i + 1, 'total': total, 'text': take, 'score': round(scores[i], 3),
                         'locator': {'page': loc.get('page'), 'section': loc.get('section')}})
        used += len(take) + 40
    return passages, total, keyword_matched


def focus_excerpt(text: Any, focus: Any = "", budget_chars: int = 48000) -> str:
    """Return a focus-ranked excerpt of ``text`` bounded by ``budget_chars``.

    Short text is returned unchanged. When the focus has no keyword match (or no
    meaningful words) the head of the text is preserved so callers never lose all
    context.
    """
    t = normalize_text(text)
    if not t:
        return ""
    try:
        budget = max(200, int(budget_chars or 48000))
    except (TypeError, ValueError):
        budget = 48000
    if len(t) <= budget:
        return t
    f = re.sub(r"\s+", " ", str(focus or "")).strip()
    if not query_terms(f):
        return t[:budget].rstrip()
    max_passages = max(4, min(24, budget // 300))
    passages, _total, matched = select_passages(f, t, budget_chars=budget, max_passages=max_passages)
    if not matched or not passages:
        return t[:budget].rstrip()
    parts: List[str] = []
    used = 0
    for p in passages:
        txt = str(p.get("text") or "").strip()
        if not txt:
            continue
        sep = 2 if parts else 0
        if used + len(txt) + sep > budget:
            remaining = budget - used - sep
            if remaining < 40:
                break
            txt = txt[:remaining].rstrip()
        if not txt:
            continue
        parts.append(txt)
        used += len(txt) + sep
    out = "\n\n".join(parts).strip()
    return out if out else t[:budget].rstrip()


CITATION_TOKEN_RE = re.compile(r"\[S(\d{1,2}):P(\d{1,4})\]")


def citation_key(source_no: Any, passage_index: Any) -> str:
    try:
        s = max(1, int(source_no))
    except (TypeError, ValueError):
        s = 1
    try:
        p = max(1, int(passage_index))
    except (TypeError, ValueError):
        p = 1
    return "S%d:P%d" % (s, p)


def format_citation_token(source_no: Any, passage_index: Any) -> str:
    return "[" + citation_key(source_no, passage_index) + "]"


def clip_quote(text: Any, max_chars: int = 280) -> str:
    """Bounded verbatim substring of passage text for a citation quote."""
    raw = str(text or "")
    raw = CITATION_TOKEN_RE.sub(" ", raw)
    raw = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", raw)
    s = re.sub(r"\s+", " ", raw).strip()
    if not s:
        return ""
    try:
        limit = max(24, min(int(max_chars or 280), 1000))
    except (TypeError, ValueError):
        limit = 280
    if len(s) <= limit:
        return s
    window = s[:limit]
    ends = list(re.finditer(r"[.!?](?=\s|$)", window))
    if ends and ends[-1].end() >= min(40, limit // 3):
        return window[:ends[-1].end()].strip()
    cut = window.rfind(" ")
    if cut < limit // 2:
        cut = limit
    return window[:cut].strip().rstrip(",;:") or window.strip()


def split_citable_passages(text: Any, *, max_passages: int = 600,
                           target_chars: int = DEFAULT_PASSAGE_CHARS) -> List[Dict[str, Any]]:
    """Split one source into numbered passages with locators for citations."""
    pairs = split_passages_with_locators(text, target_chars)
    out: List[Dict[str, Any]] = []
    for idx, (chunk, loc) in enumerate(pairs, 1):
        if idx > max(1, int(max_passages or 600)):
            break
        loc_obj = loc if isinstance(loc, dict) else {}
        out.append({
            "passage_index": idx,
            "text": chunk,
            "locator": {"page": loc_obj.get("page"), "section": loc_obj.get("section")},
            "page": loc_obj.get("page"),
            "section": loc_obj.get("section") or "",
        })
    return out


def build_passage_allowlist(items: Iterable[Dict[str, Any]], *,
                            max_passages_per_source: int = 600,
                            target_chars: int = DEFAULT_PASSAGE_CHARS) -> Dict[str, Dict[str, Any]]:
    """Map citation key ("S1:P2") to real passage metadata for every attached source."""
    allow: Dict[str, Dict[str, Any]] = {}
    if not isinstance(items, (list, tuple)):
        return allow
    for source_no, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        if not text.strip():
            continue
        doc_id = str(item.get("document_id") or item.get("id") or "")
        filename = str(item.get("filename") or "file")
        for p in split_citable_passages(text, max_passages=max_passages_per_source, target_chars=target_chars):
            key = citation_key(source_no, p["passage_index"])
            allow[key] = {
                "key": key,
                "token": "[" + key + "]",
                "source_no": source_no,
                "passage_index": p["passage_index"],
                "document_id": doc_id,
                "filename": filename,
                "text": p["text"],
                "locator": p["locator"],
                "page": p["page"],
                "section": p["section"],
            }
    return allow


def build_citable_context(query: Any, items: Iterable[Dict[str, Any]],
                          total_budget_chars: int = DEFAULT_CONTEXT_BUDGET,
                          *, max_passages_per_source: int = 600) -> Dict[str, Any]:
    """Build attachment context with ``[S{source_no}:P{passage}]`` prefixes and allowlist."""
    items = [a for a in (items or []) if isinstance(a, dict)]
    if not items:
        return {"text": "", "allowlist": {}, "chars": 0}
    try:
        budget_total = max(2000, int(total_budget_chars or DEFAULT_CONTEXT_BUDGET))
    except (TypeError, ValueError):
        budget_total = DEFAULT_CONTEXT_BUDGET
    texts = [str(a.get("text") or "") for a in items]
    prepared = []
    relevance: List[float] = []
    for text in texts:
        pairs = split_passages_with_locators(text)
        pairs = pairs[:max_passages_per_source]
        chunks = [c for c, _loc in pairs]
        locs = [loc for _c, loc in pairs]
        scores = bm25_rank(query or "", chunks) if chunks else []
        relevance.append(max(scores) if scores else 0.0)
        prepared.append((pairs, chunks, locs, scores))
    budgets = _allocate_budgets(texts, relevance, budget_total)
    allowlist: Dict[str, Dict[str, Any]] = {}
    parts: List[str] = []
    for source_no, (a, text, budget, (pairs, chunks, locs, scores)) in enumerate(
            zip(items, texts, budgets, prepared), 1):
        name = str(a.get("filename") or "file")
        fmt = str(a.get("format") or "file")
        trunc = " (extraction truncated)" if a.get("truncated") else ""
        header = "===== ATTACHED FILE: %s (format %s, %d chars%s) =====" % (
            name, fmt, int(a.get("chars") or len(text)), trunc)
        if not text.strip() or not chunks:
            parts.append(header + "\n(no extractable text)")
            continue
        doc_id = str(a.get("document_id") or a.get("id") or "")
        max_parts = 40
        chosen: List[int]
        full_cost = sum(len(c) + 42 for c in chunks)
        if full_cost <= budget and len(chunks) <= max_parts:
            chosen = list(range(len(chunks)))
        else:
            matched = bool(scores and max(scores) > 0.0)
            order = sorted(range(len(chunks)), key=lambda i: (-scores[i], i)) if matched else _even_indices(len(chunks), min(8, len(chunks)))
            chosen = []
            used = len(header) + 2
            limit = max(900, budget)
            for i in order:
                if len(chosen) >= max_parts:
                    break
                c = chunks[i]
                cost = len(c) + 42
                if chosen and used + cost > limit:
                    continue
                chosen.append(i)
                used += cost
                if used >= limit:
                    break
            chosen.sort()
        body: List[str] = []
        remaining = max(600, budget - len(header) - 2)
        used = 0
        for i in chosen:
            if i < 0 or i >= len(chunks):
                continue
            pidx = i + 1
            key = citation_key(source_no, pidx)
            token = "[" + key + "]"
            loc = locs[i] if i < len(locs) and isinstance(locs[i], dict) else {"page": None, "section": None}
            loc_bits: List[str] = []
            if loc.get("page") is not None:
                loc_bits.append("page %s" % loc.get("page"))
            if loc.get("section"):
                loc_bits.append("section: %s" % str(loc.get("section"))[:80])
            prefix = token + ((" (" + ", ".join(loc_bits) + ")") if loc_bits else "")
            chunk = chunks[i]
            room = remaining - used - len(prefix) - 2
            if room < 60:
                break
            if len(chunk) > room:
                chunk = chunk[:room].rstrip()
            item_text = prefix + "\n" + chunk
            body.append(item_text)
            used += len(item_text) + 2
            allowlist[key] = {
                "key": key,
                "token": token,
                "source_no": source_no,
                "passage_index": pidx,
                "document_id": doc_id,
                "filename": name,
                "text": chunk,
                "locator": {"page": loc.get("page"), "section": loc.get("section")},
                "page": loc.get("page"),
                "section": loc.get("section") or "",
            }
        parts.append(header + "\n" + ("\n\n".join(body) if body else "(no extractable text)"))
    out_text = "\n\n".join(parts)
    return {"text": out_text, "allowlist": allowlist, "chars": len(out_text)}


def _allowlist_lookup(allowlist: Any) -> Dict[str, Dict[str, Any]]:
    lookup: Dict[str, Dict[str, Any]] = {}
    if isinstance(allowlist, dict) and isinstance(allowlist.get("allowlist"), (dict, list)):
        allowlist = allowlist.get("allowlist")
    entries: List[Any] = []
    if isinstance(allowlist, dict):
        for k, v in allowlist.items():
            if isinstance(v, dict):
                entry = dict(v)
                if "key" not in entry:
                    key_raw = str(k).strip("[]")
                    if re.fullmatch(r"S\d{1,2}:P\d{1,4}", key_raw):
                        entry["key"] = key_raw
                entries.append(entry)
            elif v:
                key_raw = str(k).strip("[]")
                if re.fullmatch(r"S\d{1,2}:P\d{1,4}", key_raw):
                    entries.append({"key": key_raw})
    elif isinstance(allowlist, (list, tuple, set)):
        for e in allowlist:
            if isinstance(e, dict):
                entries.append(e)
            elif isinstance(e, str) and re.fullmatch(r"\[?S\d{1,2}:P\d{1,4}\]?", e.strip()):
                entries.append({"key": e.strip().strip("[]")})
    for entry in entries:
        key = str(entry.get("key") or "").strip("[]")
        if not re.fullmatch(r"S\d{1,2}:P\d{1,4}", key):
            try:
                key = citation_key(entry.get("source_no"), entry.get("passage_index"))
            except Exception:
                continue
        if key:
            lookup[key] = entry
    return lookup


def strip_citation_tokens(text: Any) -> str:
    s = CITATION_TOKEN_RE.sub("", str(text or ""))
    s = re.sub(r"[ \t]+([.,;:!?])", r"\1", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r" +(\n)", r"\1", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def extract_citation_tokens(reply: Any, allowlist: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """Strip every ``[S#:P#]`` token from visible text and validate against allowlist."""
    raw = str(reply or "")
    lookup = _allowlist_lookup(allowlist)
    seen: set = set()
    citations: List[Dict[str, Any]] = []
    for m in CITATION_TOKEN_RE.finditer(raw):
        sno, pidx = int(m.group(1)), int(m.group(2))
        key = citation_key(sno, pidx)
        if key in seen or key not in lookup:
            continue
        seen.add(key)
        entry = lookup[key]
        loc = entry.get("locator") if isinstance(entry.get("locator"), dict) else {}
        page = entry.get("page") if entry.get("page") is not None else loc.get("page")
        try:
            page = int(page) if page is not None else None
        except (TypeError, ValueError):
            page = None
        section = entry.get("section") if entry.get("section") is not None else loc.get("section")
        section = str(section or "")[:200]
        quote = clip_quote(entry.get("text") or entry.get("quote") or "")
        citations.append({
            "document_id": str(entry.get("document_id") or ""),
            "passage_index": int(entry.get("passage_index") or pidx),
            "source_no": sno,
            "page": page,
            "section": section,
            "quote": quote,
            "token": "[" + key + "]",
            "filename": str(entry.get("filename") or ""),
        })
    return strip_citation_tokens(raw), citations


def _allocate_budgets(texts: List[str], relevance: List[float], total_budget: int) -> List[int]:
    """Fair, relevance-weighted character allocation with leftover redistribution."""
    n = len(texts)
    if n == 0:
        return []
    lengths = [len(t or "") for t in texts]
    if sum(lengths) <= total_budget:
        return lengths[:]

    rel = [max(0.0, float(r or 0.0)) for r in relevance]
    rel_sum = sum(rel)
    weights = []
    for i in range(n):
        w = 0.5 / n + (0.5 * (rel[i] / rel_sum) if rel_sum > 0 else 0.5 / n)
        weights.append(w)
    alloc = [int(total_budget * w) for w in weights]
    # Minimum useful slice for every non-empty file.
    floor = min(4000, int(total_budget / max(1, n * 2)))
    for i in range(n):
        if lengths[i] > 0:
            alloc[i] = max(alloc[i], min(floor, lengths[i]))
    # Clamp to actual file lengths and never exceed the caller's total budget.
    alloc = [min(a, lengths[i]) for i, a in enumerate(alloc)]
    excess = sum(alloc) - int(total_budget)
    if excess > 0:
        for i in sorted(range(n), key=lambda idx: -alloc[idx]):
            cut = min(excess, max(0, alloc[i]))
            alloc[i] -= cut
            excess -= cut
            if excess <= 0:
                break
    # Redistribute leftover room proportionally to files that still have text left.
    for _ in range(6):
        leftover = total_budget - sum(alloc)
        if leftover <= 200:
            break
        room = [lengths[i] - alloc[i] for i in range(n)]
        need = [i for i in range(n) if room[i] > 200]
        if not need:
            break
        weight_sum = sum(weights[i] for i in need) or 1.0
        progressed = False
        for i in need:
            add = int(leftover * weights[i] / weight_sum)
            add = max(add, min(200, room[i]))
            take = min(room[i], add)
            if take > 0:
                alloc[i] += take
                progressed = True
        if not progressed:
            break
    # Final pass: if still leftover, give it to the first file with room.
    leftover = total_budget - sum(alloc)
    if leftover > 0:
        for i in range(n):
            room = lengths[i] - alloc[i]
            if room > 0:
                take = min(room, leftover)
                alloc[i] += take
                leftover -= take
                if leftover <= 0:
                    break
    return alloc


def build_document_context(query: Any, items: Iterable[Dict[str, Any]],
                           total_budget_chars: int = DEFAULT_CONTEXT_BUDGET) -> str:
    """Format uploaded files for the Pi tutor prompt.

    Full text is preserved whenever the batch fits the budget. For larger batches each
    file gets a document map plus BM25-selected passages; the tutor can call
    search_documents for more. No embedding index is built or stored.
    """
    items = [a for a in (items or []) if isinstance(a, dict)]
    if not items:
        return ''
    texts = [str(a.get('text') or '') for a in items]
    total_chars = sum(len(t) for t in texts)
    if total_chars <= total_budget_chars:
        parts: List[str] = []
        for a, text in zip(items, texts):
            trunc = ' (extraction truncated)' if a.get('truncated') else ''
            parts.append('===== ATTACHED FILE: %s (format %s, %d chars%s) =====\n%s' % (
                a.get('filename') or 'file', a.get('format') or 'file', int(a.get('chars') or len(text)), trunc, text))
        return '\n\n'.join(parts)

    # Large batch: compute a quick relevance score per file, then split the budget.
    relevance: List[float] = []
    chunks_cache: List[List[str]] = []
    for text in texts:
        chunks = split_passages(text)
        chunks_cache.append(chunks)
        scores = bm25_rank(query or "", chunks)
        relevance.append(max(scores) if scores else 0.0)
    budgets = _allocate_budgets(texts, relevance, total_budget_chars)
    parts = []
    for a, text, chunks, budget in zip(items, texts, chunks_cache, budgets):
        name = a.get('filename') or 'file'
        fmt = a.get('format') or 'file'
        trunc = ' (extraction truncated)' if a.get('truncated') else ''
        if not text:
            parts.append('===== ATTACHED FILE: %s (format %s, 0 chars%s) =====\n(no extractable text)' % (name, fmt, trunc))
            continue
        if len(text) <= budget:
            parts.append('===== ATTACHED FILE: %s (format %s, %d chars%s) =====\n%s' % (
                name, fmt, len(text), trunc, text))
            continue
        passages, total_passages, matched = select_passages(query or "", text, budget_chars=max(1000, budget - 420), max_passages=12)
        opening = chunks[0] if chunks else text[:1000]
        header_lines = [
            '===== ATTACHED FILE: %s (format %s, %d chars%s) =====' % (name, fmt, len(text), trunc),
            '[Document map: %d chars in %d passages. The batch is large, so this file is shown as a short opening plus the passages most relevant to this question. Call search_documents with other keywords to inspect the full file.]' % (len(text), total_passages),
        ]
        body: List[str] = []
        if passages:
            first_idx = passages[0]['index']
            if first_idx > 1:
                body.append('[Opening]\n' + opening)
            if not matched:
                body.append('[No direct keyword matches in the question; showing evenly spread passages so you can see the scope.]')
            for p in passages:
                loc = p.get('locator') if isinstance(p.get('locator'), dict) else {}
                loc_bits = []
                if loc.get('page') is not None:
                    loc_bits.append('page %s' % loc.get('page'))
                if loc.get('section'):
                    loc_bits.append('section: %s' % str(loc.get('section'))[:80])
                loc_suffix = (', ' + ', '.join(loc_bits)) if loc_bits else ''
                body.append('[Passage %d of %d%s]\n%s' % (p['index'], p['total'], loc_suffix, p['text']))
        else:
            body.append(opening)
        formatted = '\n\n'.join(header_lines + [('\n\n'.join(body))[:max(1000, budget)]])
        parts.append(formatted)
    return '\n\n'.join(parts)


def search_documents(query: Any, items: Iterable[Dict[str, Any]], attachment: Optional[str] = None,
                     max_chars: int = DEFAULT_SEARCH_CHARS, top_k: int = DEFAULT_SEARCH_TOP_K) -> Dict[str, Any]:
    """Keyword search across the full text of uploaded files (on-demand, no stored index)."""
    q = str(query or '').strip()
    if not q:
        return {'ok': False, 'error': 'query is empty', 'text': 'query is empty', 'matches': [], 'match_count': 0}
    max_chars = max(1500, min(int(max_chars or DEFAULT_SEARCH_CHARS), 40000))
    top_k = max(1, min(int(top_k or DEFAULT_SEARCH_TOP_K), MAX_SEARCH_TOP_K))
    files = [a for a in (items or []) if isinstance(a, dict)]
    if not files:
        return {'ok': True, 'text': 'No files are attached in this turn.', 'matches': [], 'match_count': 0, 'files_searched': 0}
    filt = str(attachment or '').strip().lower()
    chosen_files = []
    for a in files:
        if filt and filt not in str(a.get('filename') or '').lower() and filt != str(a.get('id') or '').lower():
            continue
        chosen_files.append(a)
    if not chosen_files:
        return {'ok': True, 'text': 'No attached file matched "%s". Attached files: %s' % (
            attachment, ', '.join(str(a.get('filename') or 'file') for a in files)),
            'matches': [], 'match_count': 0, 'files_searched': 0}
    scored: List[Dict[str, Any]] = []
    for a in chosen_files:
        text = str(a.get('text') or '')
        pairs = split_passages_with_locators(text)
        chunks = [c for c, _loc in pairs]
        locators = [_loc for _c, _loc in pairs]
        scores = bm25_rank(q, chunks)
        filename = str(a.get('filename') or 'file')
        # Filename match bonus so "search in report.pdf" style queries favour it.
        name_terms = set(query_terms(filename))
        name_bonus = 1.2 * sum(1 for t in set(query_terms(q)) if t in name_terms)
        for i, score in enumerate(scores):
            total = score + name_bonus
            if total <= 0.0:
                continue
            loc = locators[i] if i < len(locators) else {"page": None, "section": None}
            scored.append({'filename': filename, 'id': a.get('id') or '', 'passage': i + 1,
                           'total': len(chunks), 'score': round(total, 3), 'text': chunks[i],
                           'locator': {'page': loc.get('page'), 'section': loc.get('section')}})
    if not scored:
        return {'ok': True, 'text': 'No passages matched "%s" in %s. Try different keywords.' % (
            q, ', '.join(str(a.get('filename') or 'file') for a in chosen_files)),
            'matches': [], 'match_count': 0, 'files_searched': len(chosen_files)}
    scored.sort(key=lambda m: (-m['score'], m['filename'], m['passage']))
    chosen: List[Dict[str, Any]] = []
    used = 0
    for m in scored:
        if len(chosen) >= top_k:
            break
        remaining = max_chars - used
        if remaining < 220:
            break
        text = m['text']
        if len(text) > remaining:
            text = text[:max(200, remaining - 60)].rstrip() + ' ...'
        entry = dict(m)
        entry['text'] = text
        chosen.append(entry)
        used += len(text) + 90
    lines = ['Document search results for: "%s" (%d match%s across %d file%s)' % (
        q, len(chosen), '' if len(chosen) == 1 else 'es', len(chosen_files), '' if len(chosen_files) == 1 else 's')]
    for m in chosen:
        loc = m.get('locator') if isinstance(m.get('locator'), dict) else {}
        loc_bits = []
        if loc.get('page') is not None:
            loc_bits.append('page %s' % loc.get('page'))
        if loc.get('section'):
            loc_bits.append('section: %s' % str(loc.get('section'))[:80])
        loc_suffix = (' (' + ', '.join(loc_bits) + ')') if loc_bits else ''
        lines.append('[%s, passage %d of %d]%s\n%s' % (m['filename'], m['passage'], m['total'], loc_suffix, m['text']))
    public_matches = [{k: m[k] for k in ('filename', 'id', 'passage', 'total', 'score')} for m in chosen]
    return {'ok': True, 'query': q, 'text': '\n\n'.join(lines), 'matches': public_matches,
            'match_count': len(chosen), 'files_searched': len(chosen_files)}


def _load_attachments_file(path: str) -> List[Dict[str, Any]]:
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if isinstance(data, dict):
        files = data.get('files')
        if isinstance(files, list):
            return files
        return []
    return data if isinstance(data, list) else []


def _cli() -> int:
    try:
        args = sys.argv[1:]
        mode = 'search'
        raw = ''
        if args and args[0] in ('search', 'search_documents', 'context'):
            mode = args[0]
            raw = args[1] if len(args) > 1 else sys.stdin.read()
        elif args:
            # Extension style: a single JSON request argument, e.g.
            # doc_retrieval.py '{"mode":"search","query":"...","attachments_file":"..."}'
            raw = args[0]
        else:
            raw = sys.stdin.read()
        req = json.loads(raw or '{}')
        if not isinstance(req, dict):
            raise ValueError('request must be a JSON object')
        req_mode = str(req.get('mode') or '').strip().lower()
        if req_mode in ('search', 'search_documents', 'context'):
            mode = req_mode
        if mode in ('search', 'search_documents'):
            att_file = (os.environ.get('ZIVO_ATTACHMENTS_FILE') or req.get('attachments_file') or '').strip()
            if not att_file:
                raise ValueError('no attachments file for this turn')
            items = _load_attachments_file(att_file)
            out = search_documents(req.get('query') or '', items, attachment=req.get('attachment'),
                                   max_chars=req.get('max_chars') or DEFAULT_SEARCH_CHARS,
                                   top_k=req.get('top_k') or DEFAULT_SEARCH_TOP_K)
        elif mode == 'context':
            att_file = (os.environ.get('ZIVO_ATTACHMENTS_FILE') or req.get('attachments_file') or '').strip()
            items = _load_attachments_file(att_file) if att_file else (req.get('files') or [])
            text = build_document_context(req.get('query') or '', items, total_budget_chars=int(req.get('budget') or DEFAULT_CONTEXT_BUDGET))
            out = {'ok': True, 'text': text, 'chars': len(text)}
        else:
            raise ValueError('unknown mode: %s' % mode)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({'ok': False, 'error': str(e)[:400], 'text': 'Document search failed: ' + str(e)[:300]}))
        return 0


if __name__ == '__main__':
    sys.exit(_cli())
