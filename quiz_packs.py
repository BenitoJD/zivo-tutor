#!/usr/bin/env python3
"""Quiz-pack prompt/parse helpers for bulk quiz generation from study material.

Pi is the only LLM runtime (tutor_harness.run_quiz_pack); this module is pure
stdlib and validates/dedupes Pi's JSON output with learning_blocks.normalize_quiz.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import llm_policy

import learning_blocks
import mcq_standalone
import mcq_uniqueness

MAX_PACK_ITEMS = 12
MAX_MCQ_PACK_ITEMS = 300
MCQ_BATCH_SIZE = 12
MAX_SOURCE_CHARS = 48000
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")

QUIZ_PACK_SYSTEM = (
    llm_policy.CATALOG_POLICY + "\n\n" +
    "You are an expert tutor writing a quiz pack from the learner's study material. "
    "Return strict JSON only with this exact shape: "
    "{\"title\": \"short title\", \"topic\": \"short topic\", \"items\": ["
    "{\"question\": \"...\", \"options\": [\"...\", \"...\", \"...\", \"...\"], \"answer\": 0, \"explanation\": \"...\"}]}. "
    "Rules: every question must be answerable from the provided material, have exactly four short options, "
    "one clearly best option, three plausible misconception-based distractors, and a 1-3 sentence explanation "
    "saying why the correct option is right and why the most tempting distractor is wrong. "
    + mcq_standalone.STANDALONE_RULE
    + " Vary the correct-answer index across the pack. Do not write joke options or all-of-the-above choices. "
    "Do not use markdown, code fences, HTML, numbers in option text like A), or em dashes or en dashes. "
    "Return between 1 and the requested number of items and nothing outside the JSON object."
)


def _clean(value: Any, limit: int = 400) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _extract_json(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw or "").strip()
    if not text:
        return None
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    # Find the outermost JSON object or array.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                continue
    return None


def build_pack_prompt(source_text: Any, count: int = 5, topic: str = "", difficulty: str = "standard") -> str:
    """Build the isolated Pi quiz-pack prompt from extracted material."""
    try:
        n = max(1, min(int(5 if count is None else count), MAX_PACK_ITEMS))
    except (TypeError, ValueError):
        n = 5
    text = _clean(source_text, MAX_SOURCE_CHARS * 2)
    if len(text) > MAX_SOURCE_CHARS:
        text = text[:MAX_SOURCE_CHARS].rsplit(" ", 1)[0]
    topic_s = _clean(topic, 120)
    diff = _clean(difficulty, 30).lower() or "standard"
    if diff not in ("easy", "standard", "hard"):
        diff = "standard"
    lines = [
        "Every item must be grounded in the material. Distractors should reflect common misconceptions. "
        "Every question and explanation must be self-contained: never mention the passage, material, "
        "text or source, and embed needed facts in the question. "
        "Vary the correct answer position across 0, 1, 2 and 3 instead of always placing it second, and refer to options by content rather than by letter in each explanation because the app shuffles option order. "
        "Return strict JSON only: {\"title\": \"...\", \"topic\": \"...\", \"items\": [{\"question\": \"...\", \"options\": [\"...\", \"...\", \"...\", \"...\"], \"answer\": 0, \"explanation\": \"...\"}]}",
        "Create a quiz pack with up to %d multiple-choice items from the study material below." % n,
        "Difficulty: %s." % diff,
    ]
    if topic_s:
        lines.append("Topic focus: " + topic_s)
    lines.extend([
        "",
        "STUDY MATERIAL:",
        text or "(No material provided.)",
    ])
    return "\n".join(lines)


def _normalize_item(raw: Any, topic_fallback: str = "", *, shuffle: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(raw, dict):
        return None, "item is not an object"
    import mcq_formats

    raw_fmt = raw.get("question_format") or raw.get("format")
    raw_opts = raw.get("options")
    needs_extended = bool(raw_fmt) or isinstance(raw.get("answer"), (list, dict)) or (
        isinstance(raw_opts, list) and len(raw_opts) != 4
    ) or raw_opts in (None, [])
    if needs_extended:
        fmt = str(raw_fmt or "single_best").strip().lower() or "single_best"
        spec = mcq_formats.get_format(fmt)
        if spec is None or not spec.enabled:
            return None, "unsupported question format: %s" % fmt
        kind = mcq_formats.answer_kind(fmt)
        if kind == "numeric":
            opts = []
            option_count = 4
        else:
            if not isinstance(raw_opts, list) or len(raw_opts) not in (4, 5):
                return None, "question must have four or five options"
            opts = raw_opts
            option_count = len(opts)
        clean, err = mcq_formats.validate_item(
            {
                "question": raw.get("question") or raw.get("prompt"),
                "options": opts,
                "answer": raw.get("answer"),
                "tolerance": raw.get("tolerance"),
                "explanation": raw.get("explanation"),
            },
            fmt, option_count=option_count,
        )
        if clean is None:
            return None, err or "invalid quiz item"
        quiz = {
            "question": clean["question"],
            "options": clean["options"],
            "answer": clean["answer"],
            "explanation": clean["explanation"],
            "format": fmt,
        }
        if kind == "numeric":
            quiz["answer"] = clean["answer"]
    else:
        quiz, err = learning_blocks.normalize_quiz(raw)
        if quiz is None:
            return None, err or "invalid quiz item"
        quiz["format"] = "single_best"
    issue = mcq_standalone.standalone_issue(quiz.get("question"), role="stem", format_id=quiz["format"])
    if issue:
        return None, "question is not self-contained: %s" % issue
    issue = mcq_standalone.standalone_issue(quiz.get("explanation"), role="explanation", format_id=quiz["format"])
    if issue:
        return None, "explanation is not self-contained: %s" % issue
    if shuffle and quiz.get("format") in ("single_best", "multi_select"):
        quiz = _shuffle_options(quiz)
    item = dict(quiz)
    topic = _clean(raw.get("topic") or topic_fallback or "General", 80)
    item["topic"] = topic
    return item, None


def _shuffle_options(quiz: Dict[str, Any]) -> Dict[str, Any]:
    import mcq_formats

    options = quiz.get("options")
    if not isinstance(options, list) or not options:
        return quiz
    fmt = str(quiz.get("format") or "single_best")
    indices = mcq_formats.answer_indices(quiz.get("answer"))
    if fmt == "single_best" and (len(options) != 4 or len(indices) != 1 or not 0 <= indices[0] < len(options)):
        return learning_blocks.shuffle_quiz_options(quiz)
    order = list(range(len(options)))
    random.SystemRandom().shuffle(order)
    pos = {old: new for new, old in enumerate(order)}
    out = dict(quiz)
    out["options"] = [options[i] for i in order]
    if fmt == "multi_select":
        out["answer"] = sorted(pos[i] for i in indices if i in pos)
    elif indices:
        out["answer"] = pos.get(indices[0], quiz.get("answer"))
    return out


def parse_pack(raw: Any, *, default_title: str = "Quiz pack", default_topic: str = "General",
               max_items: int = MAX_PACK_ITEMS, limit_cap: Optional[int] = None,
               shuffle: bool = False) -> Dict[str, Any]:
    """Parse and validate a Pi quiz-pack reply.

    Invalid items are dropped individually; duplicates within the pack are removed.
    Returns {title, topic, items, dropped, errors, raw_items}. ``limit_cap`` lets
    bulk import raise the historical 12-item hard cap without changing defaults.
    """
    try:
        hard_cap = int(limit_cap) if limit_cap is not None else MAX_PACK_ITEMS
    except (TypeError, ValueError):
        hard_cap = MAX_PACK_ITEMS
    hard_cap = max(1, min(hard_cap, MAX_MCQ_PACK_ITEMS))
    data = _extract_json(raw)
    errors: List[str] = []
    raw_items: List[Any] = []
    title = default_title
    topic = default_topic
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        title = _clean(data.get("title") or default_title, 120) or default_title
        topic = _clean(data.get("topic") or default_topic, 80) or default_topic
        if isinstance(data.get("items"), list):
            raw_items = data["items"]
        elif isinstance(data.get("questions"), list):
            raw_items = data["questions"]
        else:
            errors.append("reply has no items array")
    else:
        errors.append("reply was not valid JSON")
    try:
        cap = max(1, min(int(max_items or MAX_PACK_ITEMS), hard_cap))
    except (TypeError, ValueError):
        cap = hard_cap
    items: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    uniqueness_dna: List[Dict[str, Any]] = []
    uniqueness_records: List[Dict[str, Any]] = []
    uniqueness_cfg = mcq_uniqueness.config_from_env()
    dropped = 0
    for idx, raw_item in enumerate(raw_items):
        item, err = _normalize_item(raw_item, topic, shuffle=shuffle)
        if item is None:
            dropped += 1
            if len(errors) < 8:
                errors.append("item %d: %s" % (idx + 1, err))
            continue
        fp = fingerprint(item)
        if fp in seen:
            dropped += 1
            continue
        if len(items) >= cap:
            dropped += 1
            continue
        dna = mcq_uniqueness.build_dna(item)
        decision = mcq_uniqueness.evaluate_candidate(
            dna, uniqueness_dna, config=uniqueness_cfg, existing_records=uniqueness_records,
        )
        if not decision.get("unique"):
            dropped += 1
            continue
        seen.add(fp)
        uniqueness_dna.append(dna)
        uniqueness_records.append({"item_id": None, "topic_id": None, "question": item.get("question") or ""})
        items.append(item)
    if not items and not errors:
        errors.append("no valid quiz items")
    return {"title": title, "topic": topic, "items": items, "dropped": dropped,
            "errors": errors[:10], "raw_items": len(raw_items)}


def _norm_for_fp(text: Any) -> str:
    s = _LONG_DASH_RE.sub("-", str(text or "")).casefold()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[^\w\s]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def fingerprint(item: Dict[str, Any]) -> str:
    """Stable dedupe fingerprint over normalized question prompt + sorted options."""
    if not isinstance(item, dict):
        return hashlib.sha256(b"").hexdigest()
    prompt = _norm_for_fp(item.get("question") or item.get("prompt") or "")
    options = item.get("options") if isinstance(item.get("options"), list) else []
    opts = "|".join(sorted(_norm_for_fp(o) for o in options if str(o).strip()))
    return hashlib.sha256((prompt + "||" + opts).encode("utf-8")).hexdigest()


def dedupe_against(items: Iterable[Dict[str, Any]], existing_fingerprints: Iterable[str]) -> Tuple[List[Dict[str, Any]], int]:
    """Return (new_items, duplicate_count) excluding items matching existing fingerprints or earlier items."""
    seen: Set[str] = {str(x) for x in (existing_fingerprints or []) if x}
    out: List[Dict[str, Any]] = []
    dupes = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        fp = fingerprint(item)
        if fp in seen:
            dupes += 1
            continue
        seen.add(fp)
        out.append(item)
    return out, dupes
