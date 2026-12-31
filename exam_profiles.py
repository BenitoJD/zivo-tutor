#!/usr/bin/env python3
"""Exam profile loader and validator for the MCQ Studio core.

Profiles are first-party data in ``exam_profiles/catalog.json``. The loader
validates every profile against the active question format registry, computes a
stable digest, and exposes both the full internal profile and a compact public
catalog for the UI. Unknown profile ids are explicit errors, never a silent
fallback to Custom.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import mcq_formats

CATALOG_PATH = Path(__file__).resolve().parent / "exam_profiles" / "catalog.json"
_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_GROUNDING_MODES = ("S", "S+", "S*")
_COGNITIVE_KEYS = ("recall", "conceptual", "application", "analysis")
_DIFFICULTY_KEYS = ("easy", "medium", "hard")
_ALLOWED_TOP_KEYS = {
    "id", "label", "category", "level", "words_per_mcq", "options_count",
    "grounding", "formats", "cognitive", "difficulty", "directives",
    "min_quality", "explanation_words", "notes", "paper", "question_styles",
}
_PAPER_KEYS = {
    "questions", "marks", "duration_minutes", "negative_marking",
    "sections", "question_types", "mode",
}


class ProfileError(ValueError):
    """Invalid or unknown exam profile."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _check_mix(name: str, mix: Any, keys: Optional[List[str]] = None) -> Dict[str, float]:
    if not isinstance(mix, dict) or not mix:
        raise ProfileError("%s must be a non-empty object" % name)
    out: Dict[str, float] = {}
    for key, raw in mix.items():
        key_s = str(key or "").strip()
        if not key_s:
            raise ProfileError("%s has an empty key" % name)
        if keys is not None and key_s not in keys:
            raise ProfileError("%s has unknown key %s" % (name, key_s))
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ProfileError("%s.%s must be a number" % (name, key_s))
        val = float(raw)
        if val < 0 or val != val or val in (float("inf"), float("-inf")):
            raise ProfileError("%s.%s must be a finite non-negative number" % (name, key_s))
        out[key_s] = val
    total = sum(out.values())
    if abs(total - 1.0) > 0.001:
        raise ProfileError("%s must sum to 1 (got %.4f)" % (name, total))
    return out


def validate_profile(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ProfileError("profile must be an object")
    unknown = set(raw.keys()) - _ALLOWED_TOP_KEYS
    if unknown:
        raise ProfileError("unknown profile fields: " + ", ".join(sorted(unknown)))
    pid = str(raw.get("id") or "").strip()
    if not _PROFILE_ID_RE.fullmatch(pid):
        raise ProfileError("invalid profile id")
    label = re.sub(r"\s+", " ", str(raw.get("label") or "")).strip()[:80]
    if not label:
        raise ProfileError("profile label is required")
    try:
        wpm = int(raw.get("words_per_mcq"))
    except (TypeError, ValueError):
        raise ProfileError("words_per_mcq must be an integer")
    if isinstance(raw.get("words_per_mcq"), bool) or not (30 <= wpm <= 600):
        raise ProfileError("words_per_mcq must be between 30 and 600")
    try:
        opt_count = int(raw.get("options_count", 4))
    except (TypeError, ValueError):
        raise ProfileError("options_count must be an integer")
    if isinstance(raw.get("options_count"), bool) or not (2 <= opt_count <= 5):
        raise ProfileError("options_count must be between 2 and 5")
    grounding = str(raw.get("grounding") or "S").strip()
    if grounding not in _GROUNDING_MODES:
        raise ProfileError("grounding must be S, S+ or S*")
    formats = _check_mix("formats", raw.get("formats"))
    for fid in formats:
        spec = mcq_formats.get_format(fid)
        if spec is None:
            raise ProfileError("unknown format id: " + fid)
        if spec.option_count_required is not None and spec.option_count_required != opt_count:
            # assertion_reason requires four options; profiles that use it need 4 options.
            if formats.get(fid, 0) > 0 and opt_count != spec.option_count_required:
                raise ProfileError("format %s requires %d options" % (fid, spec.option_count_required))
    cognitive = _check_mix("cognitive", raw.get("cognitive"), list(_COGNITIVE_KEYS))
    difficulty = _check_mix("difficulty", raw.get("difficulty"), list(_DIFFICULTY_KEYS))
    directives = raw.get("directives") or []
    if not isinstance(directives, list) or len(directives) > 8:
        raise ProfileError("directives must be a list of at most 8 strings")
    clean_directives: List[str] = []
    for d in directives:
        if not isinstance(d, str):
            raise ProfileError("directive must be a string")
        s = re.sub(r"\s+", " ", d).strip()
        if s:
            clean_directives.append(s[:300])
    try:
        min_quality = int(raw.get("min_quality", 45))
    except (TypeError, ValueError):
        raise ProfileError("min_quality must be an integer")
    if not (0 <= min_quality <= 100):
        raise ProfileError("min_quality must be 0 to 100")
    exp = raw.get("explanation_words") if isinstance(raw.get("explanation_words"), dict) else {}
    try:
        exp_min = max(1, int(exp.get("min", 25)))
        exp_max = max(exp_min, int(exp.get("max", 160)))
    except (TypeError, ValueError):
        raise ProfileError("explanation_words must be integers")
    profile = {
        "id": pid,
        "label": label,
        "category": re.sub(r"\s+", " ", str(raw.get("category") or "general")).strip()[:40] or "general",
        "level": re.sub(r"\s+", " ", str(raw.get("level") or "mixed")).strip()[:40] or "mixed",
        "words_per_mcq": wpm,
        "options_count": opt_count,
        "grounding": grounding,
        "formats": formats,
        "cognitive": cognitive,
        "difficulty": difficulty,
        "directives": clean_directives,
        "min_quality": min_quality,
        "explanation_words": {"min": exp_min, "max": exp_max},
        "notes": re.sub(r"\s+", " ", str(raw.get("notes") or "")).strip()[:240],
    }
    raw_paper = raw.get("paper")
    if raw_paper is not None:
        if not isinstance(raw_paper, dict):
            raise ProfileError("paper must be an object")
        unknown_paper = set(raw_paper.keys()) - _PAPER_KEYS
        if unknown_paper:
            raise ProfileError("unknown paper fields: " + ", ".join(sorted(unknown_paper)))
        paper: Dict[str, Any] = {}
        for key, low, high in (("questions", 1, 500), ("marks", 0, 2000), ("duration_minutes", 5, 600)):
            if key in raw_paper and raw_paper.get(key) is not None:
                val = raw_paper.get(key)
                if isinstance(val, bool) or not isinstance(val, (int, float)) or val < low or val > high:
                    raise ProfileError("paper.%s must be between %s and %s" % (key, low, high))
                paper[key] = int(val) if key != "marks" else (int(val) if float(val).is_integer() else round(float(val), 2))
        if raw_paper.get("negative_marking") not in (None, ""):
            neg = raw_paper.get("negative_marking")
            if isinstance(neg, (int, float)) and not isinstance(neg, bool):
                paper["negative_marking"] = str(neg)
            elif isinstance(neg, str):
                paper["negative_marking"] = re.sub(r"\s+", " ", neg).strip()[:40]
            else:
                raise ProfileError("paper.negative_marking must be a number or string")
        for key, limit in (("sections", 10), ("question_types", 14)):
            vals = raw_paper.get(key)
            if vals is not None:
                if not isinstance(vals, list):
                    raise ProfileError("paper.%s must be a list" % key)
                clean_vals: List[str] = []
                for entry in vals[:limit]:
                    if not isinstance(entry, str):
                        raise ProfileError("paper.%s entries must be strings" % key)
                    text = re.sub(r"\s+", " ", entry).strip()[:180]
                    if text:
                        clean_vals.append(text)
                if clean_vals:
                    paper[key] = clean_vals
        if raw_paper.get("mode") not in (None, ""):
            paper["mode"] = re.sub(r"\s+", " ", str(raw_paper.get("mode"))).strip()[:80]
        if paper:
            profile["paper"] = paper
    raw_styles = raw.get("question_styles")
    if raw_styles is not None:
        if not isinstance(raw_styles, list) or len(raw_styles) > 12:
            raise ProfileError("question_styles must be a list of at most 12 strings")
        styles: List[str] = []
        for entry in raw_styles:
            if not isinstance(entry, str):
                raise ProfileError("question_styles entries must be strings")
            text = re.sub(r"\s+", " ", entry).strip()[:260]
            if text:
                styles.append(text)
        if styles:
            profile["question_styles"] = styles
    profile["digest"] = hashlib.sha256(_canonical_json(profile).encode("utf-8")).hexdigest()
    return profile


_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _load_catalog() -> Dict[str, Dict[str, Any]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProfileError("exam profile catalog is missing")
    except Exception as exc:
        raise ProfileError("exam profile catalog is invalid: %s" % exc)
    raw_profiles = data.get("profiles") if isinstance(data, dict) else data
    if not isinstance(raw_profiles, list) or not raw_profiles:
        raise ProfileError("exam profile catalog must contain a non-empty profiles list")
    out: Dict[str, Dict[str, Any]] = {}
    for raw in raw_profiles:
        prof = validate_profile(raw)
        if prof["id"] in out:
            raise ProfileError("duplicate profile id: " + prof["id"])
        out[prof["id"]] = prof
    if "custom" not in out:
        raise ProfileError("catalog must include a custom profile")
    _CACHE = out
    return out


def reload_catalog() -> Dict[str, Dict[str, Any]]:
    global _CACHE
    _CACHE = None
    return _load_catalog()


def catalog() -> List[Dict[str, Any]]:
    return [dict(prof) for _, prof in sorted(_load_catalog().items())]


def load_profile(profile_id: Any) -> Dict[str, Any]:
    pid = str(profile_id or "").strip().lower()
    if not pid:
        raise ProfileError("profile id is required")
    profiles = _load_catalog()
    prof = profiles.get(pid)
    if prof is None:
        raise ProfileError("unknown exam profile: " + pid)
    return dict(prof)


def resolve_profile(profile_id: Any = "custom", overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Resolve a profile id plus optional safe UI overrides.

    Only ``difficulty`` style overrides are intentionally not baked into the profile;
    callers pass a difficulty hint separately. Overrides here may replace the
    explanation bounds and option count validation is still enforced.
    """
    prof = load_profile(profile_id)
    if not overrides:
        return prof
    if not isinstance(overrides, dict):
        raise ProfileError("profile overrides must be an object")
    merged = dict(prof)
    if "grounding" in overrides and overrides["grounding"] in _GROUNDING_MODES:
        merged["grounding"] = overrides["grounding"]
    if "options_count" in overrides:
        oc = overrides["options_count"]
        if isinstance(oc, int) and not isinstance(oc, bool) and 2 <= oc <= 5:
            merged["options_count"] = oc
    merged["digest"] = hashlib.sha256(_canonical_json({k: v for k, v in merged.items() if k != "digest"}).encode("utf-8")).hexdigest()
    return merged


def public_catalog() -> List[Dict[str, Any]]:
    out = []
    for prof in catalog():
        out.append({
            "id": prof["id"],
            "label": prof["label"],
            "category": prof["category"],
            "level": prof["level"],
            "options_count": prof["options_count"],
            "words_per_mcq": prof["words_per_mcq"],
            "grounding": prof["grounding"],
            "notes": prof["notes"],
            "paper": dict(prof.get("paper") or {}),
            "question_styles": list(prof.get("question_styles") or []),
            "enabled_formats": [fid for fid in prof["formats"]
                                if mcq_formats.get_format(fid) and mcq_formats.get_format(fid).enabled],
        })
    return out
