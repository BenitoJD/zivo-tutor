#!/usr/bin/env python3
"""Shared public-URL helpers for the Zivo MCQ explainer pages.

The public MCQ explainer site under ``/site/mcq/`` is rendered from
``catalog_seed.json``. The same code maps a database question (stem + options)
to its public page so the in-app MCQ room can link to the exact explainer.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

import quiz_packs

ROOT = Path(__file__).resolve().parent
SEED_PATH = ROOT / "catalog_seed.json"

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")
_slug_cache: Dict[str, Any] = {"path": None, "mtime": None, "items": None, "by_fp": None, "by_slug": None}
_catalog_cache: Dict[str, Any] = {"path": None, "mtime": None, "data": None}


def clean_public_text(value: Any) -> str:
    """Normalize public explainer copy: no long dashes or smart punctuation."""
    text = str(value if value is not None else "")
    text = _LONG_DASH_RE.sub("-", text)
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2011", "-").replace("\u00a0", " ")
    return _WS_RE.sub(" ", text).strip()


def slugify(value: Any, max_len: int = 72) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    text = text.replace("'", "")
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    if len(text) > max_len:
        text = text[:max_len].rsplit("-", 1)[0] or text[:max_len]
    return text


def _load_catalog(path: Path) -> Dict[str, Any]:
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return {"subjects": [], "exams": [], "topics": [], "items": []}
    if _catalog_cache["path"] == str(path) and _catalog_cache["mtime"] == st.st_mtime_ns:
        return _catalog_cache["data"]
    data = json.loads(path.read_text(encoding="utf-8"))
    _catalog_cache.update({"path": str(path), "mtime": st.st_mtime_ns, "data": data})
    return data


def _load_slug_maps(path: Path) -> Dict[str, Any]:
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return {"by_fp": {}, "by_slug": {}}
    if _slug_cache["path"] == str(path) and _slug_cache["mtime"] == st.st_mtime_ns:
        return _slug_cache
    data = _load_catalog(path)
    by_fp: Dict[str, str] = {}
    by_slug: Dict[str, Dict[str, Any]] = {}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "").strip().lower()
        if not slug:
            continue
        options = [str(o) for o in item.get("options") or []]
        fp = quiz_packs.fingerprint({"question": item.get("stem") or "", "options": options})
        by_fp[fp] = slug
        by_slug[slug] = item
    _slug_cache.update({"path": str(path), "mtime": st.st_mtime_ns, "by_fp": by_fp, "by_slug": by_slug})
    return _slug_cache


def slug_for_item(stem: Any, options: Any, seed_path: Path = SEED_PATH) -> str:
    """Return the curated public slug for a catalog question, or '' when none exists."""
    opts = options if isinstance(options, list) else []
    opts_s = [str(o) for o in opts]
    stem_s = str(stem or "")
    if not stem_s.strip() or not opts_s:
        return ""
    maps = _load_slug_maps(Path(seed_path))
    fp = quiz_packs.fingerprint({"question": stem_s, "options": opts_s})
    return maps["by_fp"].get(fp, "")


def fallback_slug(stem: Any, options: Any) -> str:
    """Deterministic readable slug for a question that is not part of the public explainer set."""
    opts = options if isinstance(options, list) else []
    fp = quiz_packs.fingerprint({"question": str(stem or ""), "options": [str(o) for o in opts]})
    base = slugify(stem, 52) or "mcq"
    return "%s-%s" % (base, fp[:8])


def clean_stored_slug(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,120}", raw):
        return ""
    return raw


def public_slug_for_item(stem: Any, options: Any, seed_path: Path = SEED_PATH, *,
                         stored_slug: Any = "") -> str:
    """Public slug for any valid catalog question: curated seed slug, stored slug or fallback."""
    slug = slug_for_item(stem, options, seed_path=seed_path)
    if slug:
        return slug
    stored = clean_stored_slug(stored_slug)
    if stored:
        return stored
    opts = [str(o) for o in options] if isinstance(options, list) else []
    if not str(stem or "").strip() or not any(o.strip() for o in opts):
        return ""
    return fallback_slug(stem, opts)


def public_slug_for_row(row: Any, seed_path: Path = SEED_PATH, *,
                        stem: Any = None, options: Any = None) -> str:
    """Public slug for a catalog row, preserving a previously stored rewrite slug."""
    data = row if isinstance(row, dict) else {}
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    return public_slug_for_item(
        data.get("stem") if stem is None else stem,
        data.get("options") if options is None else options,
        seed_path=seed_path,
        stored_slug=payload.get("public_slug") or "",
    )


def public_url_for_item(stem: Any, options: Any, seed_path: Path = SEED_PATH, *,
                        stored_slug: Any = "") -> str:
    """Public URL path for a catalog question explainer page."""
    slug = public_slug_for_item(stem, options, seed_path=seed_path, stored_slug=stored_slug)
    return ("/site/mcq/%s/" % slug) if slug else ""


def question_url(slug: str) -> str:
    """Site-relative path (no /site prefix) used for canonical URLs, sitemap and llms."""
    return "/mcq/%s/" % str(slug or "").strip("/")


def topic_url(topic_slug: str) -> str:
    return "/mcq/topic/%s/" % str(topic_slug or "").strip("/")


def hub_url() -> str:
    return "/mcq/"


def public_catalog(seed_path: Path = SEED_PATH) -> Dict[str, Any]:
    """Return the seed catalog enriched with topic/subject records, counts and public paths.

    Published explainer items are those with a curated ``slug``. Items without a slug
    stay out of the public site but are still available to the in-app prep machine.
    """
    data = _load_catalog(Path(seed_path))
    subjects = {str(s.get("slug")): dict(s) for s in data.get("subjects") or [] if isinstance(s, dict)}
    topics = {str(t.get("slug")): dict(t) for t in data.get("topics") or [] if isinstance(t, dict)}
    for t in topics.values():
        sub = subjects.get(str(t.get("subject") or ""), {"slug": t.get("subject") or "", "title": t.get("subject") or ""})
        t["subject"] = sub
        t["subject_slug"] = sub.get("slug") or str(t.get("subject") or "")
        t["subject_title"] = sub.get("title") or t["subject_slug"]
        t["path"] = topic_url(t.get("slug") or "")
        t["questions"] = []
    published: List[Dict[str, Any]] = []
    seen_slugs: set = set()
    for raw in data.get("items") or []:
        if not isinstance(raw, dict):
            continue
        slug = str(raw.get("slug") or "").strip().lower()
        if not slug:
            continue
        if slug in seen_slugs or slug == "topic":
            raise ValueError("duplicate or reserved public MCQ slug: %s" % slug)
        topic = topics.get(str(raw.get("topic") or ""))
        if not topic:
            raise ValueError("MCQ %s points at unknown topic %s" % (slug, raw.get("topic")))
        seen_slugs.add(slug)
        item = dict(raw)
        item["slug"] = slug
        item["topic_slug"] = topic["slug"]
        item["topic_title"] = topic.get("title") or topic["slug"]
        item["subject_slug"] = topic["subject"].get("slug") or ""
        item["subject_title"] = topic["subject"].get("title") or ""
        item["scope_summary"] = topic.get("scope_summary") or ""
        item["path"] = question_url(slug)
        item["cover_path"] = item["path"] + "cover.svg"
        item["options"] = [str(o) for o in item.get("options") or []]
        item["explanation"] = item.get("explanation") if isinstance(item.get("explanation"), dict) else {}
        item["answer_idx"] = int(raw.get("answer_idx") if raw.get("answer_idx") is not None else -1)
        topic["questions"].append(item)
        published.append(item)
    live_topics = [t for t in topics.values() if t.get("questions")]
    return {
        "subjects": subjects,
        "topics": topics,
        "live_topics": live_topics,
        "items": published,
        "by_slug": {it["slug"]: it for it in published},
        "by_fp": {
            quiz_packs.fingerprint({"question": it.get("stem") or "", "options": it["options"]}): it["slug"]
            for it in published
        },
    }


def catalog_stats(catalog: Dict[str, Any]) -> Dict[str, int]:
    return {
        "items": len(catalog.get("items") or []),
        "topics": len(catalog.get("live_topics") or []),
        "subjects": len({t.get("subject_slug") for t in catalog.get("live_topics") or [] if t.get("subject_slug")}),
    }
