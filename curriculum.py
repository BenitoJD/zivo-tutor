#!/usr/bin/env python3
"""Static curriculum packs, deterministic topic matching and coverage computation.

Packs are curated JSON files under curricula/ with no LLM dependency. Coverage is
derived from existing tenant rows (review_items.topic, question_bank.topic and
vocabulary_entries term/meaning), so no schema change is required.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

CURRICULA_DIR = Path(__file__).resolve().parent / "curricula"
INDEX_FILE = "index.json"

_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {
    "loaded": False,
    "dir": None,
    "index_sig": None,
    "paths": {},
    "file_sigs": {},
    "packs": {},
    "meta": [],
}
_SAFE_REL_RE = re.compile(r"^[A-Za-z0-9_./-]{1,160}\.json$")
_TOPIC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def reset_cache() -> None:
    """Drop the in-process pack cache (used by tests and mtime reload checks)."""
    with _LOCK:
        _CACHE.update({"loaded": False, "dir": None, "index_sig": None, "paths": {}, "file_sigs": {},
                       "packs": {}, "meta": []})


def _stat_sig(path: Path) -> Optional[Tuple[int, int]]:
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _safe_pack_path(rel: Any) -> Optional[Path]:
    if not isinstance(rel, str) or not _SAFE_REL_RE.fullmatch(rel) or ".." in rel:
        return None
    base = CURRICULA_DIR.resolve()
    target = (base / rel).resolve()
    if base != target and base not in target.parents:
        return None
    return target


def _clean_pack(raw: Any, fallback_meta: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    fallback = fallback_meta if isinstance(fallback_meta, dict) else {}
    pack_id = str(raw.get("id") or fallback.get("id") or "").strip().lower()
    if not _TOPIC_ID_RE.fullmatch(pack_id):
        return None
    subject = str(raw.get("subject") or fallback.get("subject") or "").strip()
    grade_raw = raw.get("grade") if raw.get("grade") not in (None, "") else fallback.get("grade")
    grade = str(grade_raw if grade_raw is not None else "").strip()
    board = str(raw.get("board") or fallback.get("board") or "").strip()
    title = str(raw.get("title") or fallback.get("title") or pack_id).strip()
    if not subject or not grade:
        return None
    topics_out: List[Dict[str, Any]] = []
    seen = set()
    for t in raw.get("topics") or []:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "").strip().lower()
        if not _TOPIC_ID_RE.fullmatch(tid) or tid in seen:
            continue
        t_title = str(t.get("title") or "").strip()
        if not t_title:
            continue
        seen.add(tid)
        aliases: List[str] = []
        for a in t.get("aliases") or []:
            if isinstance(a, str):
                val = re.sub(r"\s+", " ", a).strip().lower()
                if val and val not in aliases:
                    aliases.append(val)
        keywords: List[str] = []
        for k in t.get("keywords") or []:
            if isinstance(k, str):
                val = re.sub(r"\s+", " ", k).strip().lower()
                if val and val not in keywords:
                    keywords.append(val)
        topics_out.append({
            "id": tid,
            "code": str(t.get("code") or "").strip().lower(),
            "title": t_title,
            "aliases": aliases,
            "keywords": keywords,
        })
    if not topics_out:
        return None
    return {
        "id": pack_id,
        "board": board,
        "subject": subject,
        "grade": grade,
        "title": title,
        "description": str(raw.get("description") or "").strip(),
        "topics": topics_out,
    }


def _meta_from_pack(pack: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": pack["id"],
        "board": pack.get("board") or "",
        "subject": pack.get("subject") or "",
        "grade": pack.get("grade") or "",
        "title": pack.get("title") or pack["id"],
        "topic_count": len(pack.get("topics") or []),
    }


def _reload_locked() -> Dict[str, Any]:
    """Reload index.json and every listed pack while holding _LOCK."""
    index_path = CURRICULA_DIR / INDEX_FILE
    index_sig = _stat_sig(index_path)
    packs: Dict[str, Dict[str, Any]] = {}
    meta: List[Dict[str, Any]] = []
    paths: Dict[str, Path] = {}
    file_sigs: Dict[str, Optional[Tuple[int, int]]] = {}
    if index_sig is not None:
        try:
            index_data = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            index_data = None
        entries = index_data.get("packs") if isinstance(index_data, dict) else None
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                rel = entry.get("file")
                path = _safe_pack_path(rel)
                if path is None or not path.is_file():
                    continue
                sig = _stat_sig(path)
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                pack = _clean_pack(raw, entry)
                if not pack or pack["id"] in packs:
                    continue
                packs[pack["id"]] = pack
                paths[pack["id"]] = path
                file_sigs[pack["id"]] = sig
                meta.append(_meta_from_pack(pack))
    _CACHE.update({
        "loaded": True,
        "dir": str(CURRICULA_DIR),
        "index_sig": index_sig,
        "paths": paths,
        "file_sigs": file_sigs,
        "packs": packs,
        "meta": meta,
    })
    return packs


def load_packs() -> Dict[str, Dict[str, Any]]:
    """Return cached packs keyed by id. Reloads when index or pack files change."""
    index_path = CURRICULA_DIR / INDEX_FILE
    with _LOCK:
        index_sig = _stat_sig(index_path)
        if not _CACHE.get("loaded"):
            return _reload_locked()
        if _CACHE.get("dir") != str(CURRICULA_DIR) or index_sig != _CACHE.get("index_sig"):
            return _reload_locked()
        for pid, path in (_CACHE.get("paths") or {}).items():
            if _stat_sig(path) != (_CACHE.get("file_sigs") or {}).get(pid):
                return _reload_locked()
        return _CACHE["packs"]


def list_packs() -> List[Dict[str, Any]]:
    """Pack metadata for API listings (deterministic index order)."""
    load_packs()
    with _LOCK:
        return [dict(m) for m in (_CACHE.get("meta") or [])]


def get_pack(pack_id: Any) -> Optional[Dict[str, Any]]:
    """Full pack by id, or None when unknown (404-safe)."""
    if not isinstance(pack_id, str):
        return None
    pid = pack_id.strip().lower()
    if not pid:
        return None
    packs = load_packs()
    pack = packs.get(pid)
    return copy.deepcopy(pack) if pack else None


def normalize_topic(text: Any) -> str:
    """Deterministic lowercase ASCII-folded topic text (punctuation removed, & -> and)."""
    if text is None:
        return ""
    s = str(text)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = s.replace("&", " and ")
    s = s.replace("'", "").replace("\u2019", "").replace("_", " ")
    s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE)
    return " ".join(s.split())


def _phrase_in(haystack: str, needle: str) -> bool:
    if not haystack or not needle:
        return False
    return (" " + needle + " ") in (" " + haystack + " ")


def _pack_matchers(pack: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for idx, t in enumerate(pack.get("topics") or []):
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "").strip().lower()
        if not tid:
            continue
        title_n = normalize_topic(t.get("title"))
        code_n = normalize_topic(t.get("code"))
        aliases_n = [normalize_topic(a) for a in (t.get("aliases") or []) if isinstance(a, str)]
        keywords_n = [normalize_topic(k) for k in (t.get("keywords") or []) if isinstance(k, str)]
        out.append({
            "index": idx,
            "id": tid,
            "title": str(t.get("title") or ""),
            "title_n": title_n,
            "code_n": code_n,
            "aliases_n": [a for a in aliases_n if a],
            "keywords_n": [k for k in keywords_n if k],
        })
    return out


def _score_match(nt: str, matcher: Dict[str, Any]) -> int:
    if not nt:
        return 0
    best = 0
    code_n = matcher.get("code_n") or ""
    if code_n and nt == code_n:
        best = max(best, 100 + len(code_n))
    title_n = matcher.get("title_n") or ""
    if title_n:
        if nt == title_n:
            best = max(best, 95 + len(title_n))
        elif len(title_n) >= 4 and _phrase_in(nt, title_n):
            best = max(best, 70 + len(title_n))
    for alias in matcher.get("aliases_n") or []:
        if len(alias) < 3:
            continue
        if nt == alias:
            best = max(best, 90 + len(alias))
        elif _phrase_in(nt, alias):
            best = max(best, 60 + len(alias))
    for kw in matcher.get("keywords_n") or []:
        if len(kw) < 3:
            continue
        if nt == kw:
            best = max(best, 80 + len(kw))
        elif _phrase_in(nt, kw):
            best = max(best, 50 + len(kw))
    return best


def _match_with_matchers(text: Any, matchers: List[Dict[str, Any]]) -> Optional[str]:
    nt = normalize_topic(text)
    if not nt:
        return None
    best_score = 0
    best_id = None
    for matcher in matchers:
        score = _score_match(nt, matcher)
        if score > best_score:
            best_score = score
            best_id = matcher["id"]
    return best_id


def match_topic(topic: Any, pack: Any) -> Optional[str]:
    """Return the matching normalized topic id from a pack, or None."""
    if isinstance(pack, str):
        pack = get_pack(pack)
    if not isinstance(pack, dict):
        return None
    matchers = _pack_matchers(pack)
    if not matchers:
        return None
    return _match_with_matchers(topic, matchers)


def _topic_ids(pack: Dict[str, Any]) -> List[str]:
    return [str(t.get("id") or "").strip().lower() for t in (pack.get("topics") or [])
            if isinstance(t, dict) and t.get("id")]


def _selection_topics(pack: Dict[str, Any], topics: Any) -> List[str]:
    valid = _topic_ids(pack)
    if not topics:
        return list(valid)
    raw_list: Iterable[Any]
    if isinstance(topics, str):
        raw_list = topics.split(",")
    elif isinstance(topics, (list, tuple, set)):
        raw_list = list(topics)
    else:
        return list(valid)
    wanted = set()
    for item in raw_list:
        if isinstance(item, str):
            tid = item.strip().lower()
            if tid in valid:
                wanted.add(tid)
    chosen = [tid for tid in valid if tid in wanted]
    return chosen if chosen else list(valid)


def validate_selection(pack_id: Any, subject: Any = None, grade: Any = None,
                       topics: Any = None) -> Dict[str, Any]:
    """Validate and normalize a curriculum selection against pack metadata."""
    if not isinstance(pack_id, str) or not pack_id.strip():
        raise ValueError("pack_id is required")
    pack = get_pack(pack_id)
    if not pack:
        raise ValueError("unknown curriculum pack: %s" % str(pack_id).strip()[:80])
    canonical_subject = str(pack.get("subject") or "").strip()
    if subject is None or (isinstance(subject, str) and not subject.strip()):
        out_subject = canonical_subject
    else:
        if not isinstance(subject, str):
            raise ValueError("subject must be a string")
        if subject.strip().lower() != canonical_subject.lower():
            raise ValueError("subject does not match the selected curriculum pack")
        out_subject = canonical_subject
    canonical_grade = str(pack.get("grade") or "").strip()
    if grade is None or (isinstance(grade, str) and not grade.strip()):
        out_grade = canonical_grade
    else:
        if isinstance(grade, bool) or not isinstance(grade, (str, int)):
            raise ValueError("grade must be a string or number")
        g_raw = re.sub(r"^class\s+", "", str(grade).strip().lower()).strip()
        if g_raw != canonical_grade.lower():
            raise ValueError("grade does not match the selected curriculum pack")
        out_grade = canonical_grade
    valid_ids = _topic_ids(pack)
    chosen: List[str] = []
    if topics is not None:
        if isinstance(topics, str):
            raw_list = topics.split(",")
        elif isinstance(topics, (list, tuple, set)):
            raw_list = list(topics)
        else:
            raise ValueError("topics must be a list")
        wanted = set()
        for item in raw_list:
            if isinstance(item, str):
                tid = item.strip().lower()
                if tid in valid_ids:
                    wanted.add(tid)
        chosen = [tid for tid in valid_ids if tid in wanted]
    return {
        "pack_id": pack["id"],
        "subject": out_subject,
        "grade": out_grade,
        "topics": chosen,
    }


def _row_get(row: Any, key: str, idx: int = 0) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[idx]
    except Exception:
        return None


def collect_evidence(conn: Any = None) -> Dict[str, Any]:
    """Read topic/term evidence rows from the current tenant (or supplied conn)."""
    close = False
    if conn is None:
        import history_db
        conn = history_db._connect()
        close = True
    try:
        review_rows = conn.execute(
            "SELECT topic FROM review_items WHERE COALESCE(topic, '') <> ''"
        ).fetchall() or []
        bank_rows = conn.execute(
            "SELECT topic FROM question_bank WHERE COALESCE(topic, '') <> ''"
        ).fetchall() or []
        vocab_rows = conn.execute(
            "SELECT term, meaning FROM vocabulary_entries"
        ).fetchall() or []
    finally:
        if close:
            try:
                conn.close()
            except Exception:
                pass
    return {
        "review_items": [str(_row_get(r, "topic") or "") for r in review_rows],
        "question_bank": [str(_row_get(r, "topic") or "") for r in bank_rows],
        "vocabulary_entries": [
            (str(_row_get(r, "term") or ""), str(_row_get(r, "meaning", 1) or ""))
            for r in vocab_rows
        ],
    }


def compute_coverage(selection: Any, pack: Dict[str, Any], evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Pure deterministic coverage over selected pack topics and evidence rows."""
    matchers = _pack_matchers(pack)
    by_id = {m["id"]: m for m in matchers}
    selected_ids = _selection_topics(pack, (selection or {}).get("topics") if isinstance(selection, dict) else None)
    counts: Dict[str, Dict[str, int]] = {
        tid: {"review_items": 0, "question_bank": 0, "vocabulary_entries": 0} for tid in selected_ids
    }
    selected_set = set(selected_ids)
    if selected_set:
        for text in evidence.get("review_items") or []:
            tid = _match_with_matchers(text, matchers)
            if tid in selected_set:
                counts[tid]["review_items"] += 1
        for text in evidence.get("question_bank") or []:
            tid = _match_with_matchers(text, matchers)
            if tid in selected_set:
                counts[tid]["question_bank"] += 1
        for term, meaning in evidence.get("vocabulary_entries") or []:
            tid = _match_with_matchers(term, matchers)
            if tid is None:
                combined = (str(term or "") + " " + str(meaning or "")).strip()
                tid = _match_with_matchers(combined, matchers)
            if tid in selected_set:
                counts[tid]["vocabulary_entries"] += 1
    order = ("review_items", "question_bank", "vocabulary_entries")
    topics_out: List[Dict[str, Any]] = []
    covered_count = 0
    for tid in selected_ids:
        matcher = by_id.get(tid) or {"id": tid, "title": tid}
        c = counts[tid]
        total_ev = sum(c.values())
        sources = [s for s in order if c.get(s)]
        is_covered = total_ev > 0
        if is_covered:
            covered_count += 1
        topics_out.append({
            "id": tid,
            "code": next((str(t.get("code") or "") for t in (pack.get("topics") or [])
                          if isinstance(t, dict) and str(t.get("id") or "").strip().lower() == tid), ""),
            "title": matcher.get("title") or tid,
            "covered": is_covered,
            "evidence_count": total_ev,
            "sources": sources,
        })
    total = len(topics_out)
    percent = int(round(covered_count * 100.0 / total)) if total else 0
    uncovered = [t for t in topics_out if not t["covered"]]
    current = {"id": uncovered[0]["id"], "title": uncovered[0]["title"]} if uncovered else None
    next_topic = {"id": uncovered[1]["id"], "title": uncovered[1]["title"]} if len(uncovered) > 1 else None
    return {
        "pack_id": str(pack.get("id") or ""),
        "subject": str(pack.get("subject") or ""),
        "grade": str(pack.get("grade") or ""),
        "total": total,
        "covered": covered_count,
        "percent": percent,
        "current": current,
        "next": next_topic,
        "topics": topics_out,
    }


def coverage_for_goal_space(selection: Any, conn: Any = None) -> Optional[Dict[str, Any]]:
    """Compute coverage for a selection dict; None when the pack is unknown."""
    if not isinstance(selection, dict):
        return None
    pack = get_pack(selection.get("pack_id"))
    if not pack:
        return None
    evidence = collect_evidence(conn)
    return compute_coverage(selection, pack, evidence)


def uncovered_topics(coverage: Any) -> List[Dict[str, str]]:
    """Ordered [{id, title}] list of uncovered topics for study-plan prioritization."""
    if not isinstance(coverage, dict):
        return []
    out: List[Dict[str, str]] = []
    for t in coverage.get("topics") or []:
        if isinstance(t, dict) and not t.get("covered"):
            out.append({"id": str(t.get("id") or ""), "title": str(t.get("title") or "")})
    return out
