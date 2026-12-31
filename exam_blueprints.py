#!/usr/bin/env python3
"""Per-exam MCQ blueprint catalog.

Every curated exam in the directory has one researched blueprint stored in
``exam_blueprints/catalog.json``. A blueprint names the exam profile that drives
question authoring and can add exam-specific paper rules, question styles and
directives on top of that shared profile.

Blueprints are first-party data, validated here against the profile catalog and
question format registry. Unknown or missing exam slugs are explicit errors so
no curated exam silently falls back to a generic custom paper.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import exam_profiles
import mcq_formats

CATALOG_PATH = Path(__file__).resolve().parent / "exam_blueprints" / "catalog.json"

_ALLOWED_TOP_KEYS = {
    "exam_slug", "title", "profile_id", "paper", "formats", "options_count",
    "question_styles", "directives", "source_urls", "notes",
}
_ALLOWED_PAPER_KEYS = {
    "questions", "marks", "duration_minutes", "negative_marking",
    "sections", "question_types", "mode",
}


class BlueprintError(ValueError):
    """Invalid or unknown exam blueprint."""


def _clean(value: Any, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _clean_list(value: Any, *, limit: int, item_limit: int, name: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit:
        raise BlueprintError("%s must be a list of at most %d strings" % (name, limit))
    out: List[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise BlueprintError("%s entries must be strings" % name)
        text = _clean(entry, item_limit)
        if text and text not in out:
            out.append(text)
    return out


def _validate_paper(raw: Any, slug: str) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise BlueprintError("%s paper must be an object" % slug)
    unknown = set(raw.keys()) - _ALLOWED_PAPER_KEYS
    if unknown:
        raise BlueprintError("%s unknown paper fields: %s" % (slug, ", ".join(sorted(unknown))))
    paper: Dict[str, Any] = {}
    for key, low, high in (("questions", 1, 500), ("marks", 0, 2000), ("duration_minutes", 5, 600)):
        if key in raw and raw.get(key) is not None:
            val = raw.get(key)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < low or val > high:
                raise BlueprintError("%s paper.%s must be between %s and %s" % (slug, key, low, high))
            paper[key] = int(val) if key != "marks" else (int(val) if float(val).is_integer() else round(float(val), 2))
    if raw.get("negative_marking") not in (None, ""):
        neg = raw.get("negative_marking")
        if isinstance(neg, (int, float)) and not isinstance(neg, bool):
            paper["negative_marking"] = str(neg)
        elif isinstance(neg, str):
            paper["negative_marking"] = _clean(neg, 40)
        else:
            raise BlueprintError("%s paper.negative_marking must be a number or string" % slug)
    for key, limit in (("sections", 10), ("question_types", 14)):
        if key in raw and raw.get(key) is not None:
            vals = _clean_list(raw.get(key), limit=limit, item_limit=180, name="%s paper.%s" % (slug, key))
            if vals:
                paper[key] = vals
    if raw.get("mode") not in (None, ""):
        paper["mode"] = _clean(raw.get("mode"), 80)
    return paper


def validate_blueprint(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise BlueprintError("blueprint must be an object")
    unknown = set(raw.keys()) - _ALLOWED_TOP_KEYS
    if unknown:
        raise BlueprintError("unknown blueprint fields: " + ", ".join(sorted(unknown)))
    slug = _clean(raw.get("exam_slug"), 80).lower()
    if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,79}", slug):
        raise BlueprintError("invalid blueprint exam_slug")
    profile_id = _clean(raw.get("profile_id"), 60).lower()
    if not profile_id:
        raise BlueprintError("%s profile_id is required" % slug)
    try:
        exam_profiles.load_profile(profile_id)
    except exam_profiles.ProfileError as exc:
        raise BlueprintError("%s unknown profile_id %s" % (slug, profile_id)) from exc
    out: Dict[str, Any] = {
        "exam_slug": slug,
        "title": _clean(raw.get("title"), 160),
        "profile_id": profile_id,
    }
    paper = _validate_paper(raw.get("paper"), slug)
    if paper:
        out["paper"] = paper
    if raw.get("formats") is not None:
        formats = raw.get("formats")
        if not isinstance(formats, dict) or not formats:
            raise BlueprintError("%s formats must be a non-empty object" % slug)
        clean_formats: Dict[str, float] = {}
        for fid, share in formats.items():
            spec = mcq_formats.get_format(fid)
            if spec is None or not spec.enabled:
                raise BlueprintError("%s unknown or disabled format %s" % (slug, fid))
            if isinstance(share, bool) or not isinstance(share, (int, float)) or share < 0:
                raise BlueprintError("%s formats.%s must be a non-negative number" % (slug, fid))
            if share > 0:
                clean_formats[str(fid)] = float(share)
        if not clean_formats or abs(sum(clean_formats.values()) - 1.0) > 0.001:
            raise BlueprintError("%s formats must sum to 1" % slug)
        out["formats"] = clean_formats
    if raw.get("options_count") is not None:
        oc = raw.get("options_count")
        if isinstance(oc, bool) or not isinstance(oc, int) or not (2 <= oc <= 5):
            raise BlueprintError("%s options_count must be 2 to 5" % slug)
        out["options_count"] = oc
    styles = _clean_list(raw.get("question_styles"), limit=12, item_limit=260, name="%s question_styles" % slug)
    if styles:
        out["question_styles"] = styles
    directives = _clean_list(raw.get("directives"), limit=8, item_limit=300, name="%s directives" % slug)
    if directives:
        out["directives"] = directives
    urls = _clean_list(raw.get("source_urls"), limit=8, item_limit=500, name="%s source_urls" % slug)
    if urls:
        out["source_urls"] = [u for u in urls if u.startswith(("http://", "https://"))]
    notes = _clean(raw.get("notes"), 400)
    if notes:
        out["notes"] = notes
    return out


_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _load_catalog() -> Dict[str, Dict[str, Any]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BlueprintError("exam blueprint catalog is missing")
    except Exception as exc:
        raise BlueprintError("exam blueprint catalog is invalid: %s" % exc)
    raw_items = data.get("blueprints") if isinstance(data, dict) else data
    if not isinstance(raw_items, list) or not raw_items:
        raise BlueprintError("exam blueprint catalog must contain a non-empty blueprints list")
    out: Dict[str, Dict[str, Any]] = {}
    for raw in raw_items:
        bp = validate_blueprint(raw)
        slug = bp["exam_slug"]
        if slug in out:
            raise BlueprintError("duplicate blueprint exam_slug: " + slug)
        out[slug] = bp
    _CACHE = out
    return out


def reload_catalog() -> Dict[str, Dict[str, Any]]:
    global _CACHE
    _CACHE = None
    return _load_catalog()


def catalog() -> List[Dict[str, Any]]:
    return [dict(bp) for bp in _load_catalog().values()]


def slugs() -> List[str]:
    return list(_load_catalog().keys())


def load_blueprint(exam_slug: Any) -> Dict[str, Any]:
    slug = _clean(exam_slug, 80).lower()
    bp = _load_catalog().get(slug)
    if bp is None:
        raise BlueprintError("unknown exam blueprint: " + slug)
    out = json.loads(json.dumps(bp))
    return out


def has_blueprint(exam_slug: Any) -> bool:
    return _clean(exam_slug, 80).lower() in _load_catalog()


def profile_for_exam(exam_slug: Any, default: str = "") -> str:
    slug = _clean(exam_slug, 80).lower()
    bp = _load_catalog().get(slug)
    if bp is None:
        return str(default or "")
    return str(bp.get("profile_id") or default or "")


def missing_slugs(exam_slugs: Sequence[Any]) -> List[str]:
    catalog_slugs = set(_load_catalog().keys())
    return sorted({_clean(s, 80).lower() for s in exam_slugs if _clean(s, 80).lower()} - catalog_slugs)


def unknown_slugs(exam_slugs: Sequence[Any]) -> List[str]:
    known = {_clean(s, 80).lower() for s in exam_slugs}
    return sorted(set(_load_catalog().keys()) - known)


def apply_to_profile(profile: Dict[str, Any], exam_slug: Any) -> Dict[str, Any]:
    """Merge a blueprint's exam-specific rules onto a loaded profile."""
    bp = _load_catalog().get(_clean(exam_slug, 80).lower())
    if not bp:
        return dict(profile)
    out = json.loads(json.dumps(profile))
    if bp.get("options_count"):
        out["options_count"] = int(bp["options_count"])
    if isinstance(bp.get("formats"), dict) and bp["formats"]:
        out["formats"] = dict(bp["formats"])
    if isinstance(bp.get("paper"), dict) and bp["paper"]:
        paper = dict(out.get("paper") or {})
        paper.update(bp["paper"])
        out["paper"] = paper
    if bp.get("question_styles"):
        styles = list(out.get("question_styles") or [])
        for style in bp["question_styles"]:
            if style not in styles:
                styles.append(style)
        out["question_styles"] = styles[:12]
    if bp.get("directives"):
        directives = list(out.get("directives") or [])
        for directive in bp["directives"]:
            if directive not in directives:
                directives.append(directive)
        out["directives"] = directives[:10]
    out["exam_slug"] = bp["exam_slug"]
    return out
