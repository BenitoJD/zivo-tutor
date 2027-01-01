#!/usr/bin/env python3
"""Deterministic quality evaluation for catalog MCQs.

This module turns MCQ item-writing research into an inspectable rubric. It is
pure and shared by the offline evaluation runner, tests and the authoring
pipeline. The rubric measures six dimensions: validity, clarity, distractor
quality, explanation quality, passage support and presentation style.

It is deliberately deterministic: an LLM judge still handles factual accuracy,
while these checks catch structural and item-writing flaws consistently on
every item without another model call.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import mcq_formats
import mcq_standalone

_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_MARKUP_RE = re.compile(r"<[a-zA-Z/][^>]*>|```|`")
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SMART_QUOTE_RE = re.compile(r"[\u2018\u2019\u201c\u201d]")
_NEGATIVE_STEM_RE = re.compile(r"\b(?:which of the following is|which is)\s+(not|except)\b", re.I)
_UNFOCUSED_STEM_RE = re.compile(
    r"^(?:which|what)(?:\s+of\s+the\s+following)?"
    r"(?:\s+(?:statement|statements|option|options|choice|choices))?"
    r"\s+(?:is|are)\s+(?:true|false|correct)\s*[?.!]*$",
    re.I,
)
_OPTION_LABEL_RE = re.compile(r"\boptions?\s+(?:[A-E]|[0-9])\b", re.I)
_ABSOLUTE_TERM_RE = re.compile(
    r"\b(?:always|never|every|all|none|completely|entirely|must|impossible)\b",
    re.I,
)
_REFUTATION_RE = re.compile(
    r"\b(?:incorrect|wrong|not|false|rather|instead|while|whereas|fails?|cannot|"
    r"does not|do not|unlike|contrast|misconception|confus|error|trap|distractor|"
    r"eliminat|other options|remaining options)\b",
    re.I,
)
_REASONING_RE = re.compile(
    r"\b(?:because|since|therefore|means|requires|occurs?|represents?|indicates?|"
    r"shows?|measures?|equals?|gives?|results?|leads?|due to|so|thus|when|if)\b",
    re.I,
)
_STOPWORDS = frozenset((
    "the", "and", "for", "with", "from", "that", "this", "into", "are", "was",
    "were", "which", "what", "when", "where", "how", "who", "following", "above",
    "below", "correct", "answer", "option", "options", "statement", "statements",
    "question", "also", "than", "then", "they", "them", "their", "there", "these",
    "those", "have", "has", "had", "will", "would", "could", "should", "does",
    "did", "can", "may", "might", "been", "being", "about", "after", "before",
    "between", "during", "under", "over", "only", "very", "more", "most", "some",
    "such", "each", "both", "either", "neither", "other", "others", "same",
))

_FIXED_ORDER_FORMATS = frozenset((
    "assertion_reason", "statement_based", "match_list", "sequence_order",
    "error_spotting", "sentence_rearrangement",
))
_OPTIONAL_PASSAGE_WEIGHT = 10
_BLOCKING_ISSUES = frozenset((
    "validation_error", "scoring_artifact", "embedded_options",
    "misplaced_rearrangement_parts", "source_reference", "missing_context",
    "missing_statements", "missing_data", "missing_scenario", "dangling_stem",
    "negative_stem", "unfocused_stem", "answer_length_cue",
    "overlapping_options", "weak_explanation", "explanation_missing_answer",
    "explanation_missing_distractor_analysis",
    "option_label_reference", "markup_or_long_dash", "smart_quotes",
    "passage_missing",
))


def _clean(value: Any, limit: int = 2400) -> str:
    return _WS_RE.sub(" ", str(value if value is not None else "")).strip()[:limit]


def item_format(item: Dict[str, Any]) -> str:
    return str(item.get("question_format") or item.get("format") or "single_best").strip().lower() or "single_best"


def item_question(item: Dict[str, Any]) -> str:
    return str(item.get("question") or item.get("stem") or item.get("prompt") or "")


def item_options(item: Dict[str, Any]) -> List[str]:
    raw = item.get("options")
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(o) for o in raw]


def item_answer(item: Dict[str, Any]) -> Any:
    if "answer" in item:
        return item.get("answer")
    return item.get("answer_idx")


def explanation_core(item: Dict[str, Any]) -> str:
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        core = str(explanation.get("core") or "").strip()
        if core:
            return core
        return str(explanation.get("takeaway") or "").strip()
    return str(explanation if explanation is not None else "").strip()


def explanation_parts(item: Dict[str, Any]) -> List[str]:
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        parts = [str(explanation.get("core") or ""), str(explanation.get("takeaway") or "")]
        notes = explanation.get("option_notes")
        if isinstance(notes, list):
            parts.extend(str(note or "") for note in notes)
        return [part for part in parts if part.strip()]
    text = str(explanation if explanation is not None else "")
    return [text] if text.strip() else []


def explanation_text(item: Dict[str, Any]) -> str:
    return " ".join(explanation_parts(item)).strip()


def passage_text(item: Dict[str, Any]) -> str:
    direct = item.get("passage")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    payload = item.get("payload")
    if isinstance(payload, dict):
        stored = payload.get("passage")
        if isinstance(stored, str) and stored.strip():
            return stored.strip()
    return ""


def content_tokens(text: Any, *, min_len: int = 3) -> set:
    words = _WORD_RE.findall(str(text or "").casefold())
    out = set()
    for word in words:
        if len(word) < min_len or word.isdigit() or word in _STOPWORDS:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 4 and word.endswith(("ses", "xes", "zes", "ches", "shes")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        out.add(word)
    return out


def _token_set_list(options: Sequence[str]) -> List[set]:
    return [content_tokens(option) for option in options]


def _validation_error(item: Dict[str, Any], fmt: str, options: Sequence[str],
                      answer: Any, full_explanation: str) -> Optional[str]:
    kind = mcq_formats.answer_kind(fmt)
    raw: Dict[str, Any] = {
        "question": item_question(item),
        "options": [] if kind == "numeric" else list(options),
        "answer": answer,
        "explanation": full_explanation,
    }
    if kind == "numeric":
        raw["tolerance"] = item.get("tolerance", 0)
    option_count = len(options) if kind != "numeric" and options else int(item.get("options_count") or 4)
    try:
        clean, err = mcq_formats.validate_item(raw, fmt, option_count=option_count)
    except Exception:
        return "validation_error"
    if clean is None:
        return str(err or "validation_error")
    return None


def _answer_length_cue(fmt: str, options: Sequence[str], answer: Any) -> bool:
    if fmt in _FIXED_ORDER_FORMATS or mcq_formats.answer_kind(fmt) != "single":
        return False
    indices = mcq_formats.answer_indices(answer)
    if len(indices) != 1 or not 0 <= indices[0] < len(options) or len(options) < 2:
        return False
    key = options[indices[0]].strip()
    others = [options[i].strip() for i in range(len(options)) if i != indices[0]]
    if not key or not others:
        return False
    key_chars = len(key)
    max_other_chars = max(len(o) for o in others)
    key_words = len(key.split())
    max_other_words = max(len(o.split()) for o in others)
    if key_chars > max_other_chars * 1.35 and key_chars - max_other_chars >= 12:
        return True
    if key_words > max_other_words + 4 and key_words >= 6:
        return True
    return False


def _overlapping_options(fmt: str, options: Sequence[str]) -> bool:
    if fmt in _FIXED_ORDER_FORMATS or len(options) < 2:
        return False
    token_sets = _token_set_list(options)
    for i in range(len(token_sets)):
        left = token_sets[i]
        if not left:
            continue
        for j in range(i + 1, len(token_sets)):
            right = token_sets[j]
            if not right:
                continue
            shared = left & right
            union = left | right
            if not shared:
                continue
            jaccard = len(shared) / float(len(union))
            if jaccard >= 0.85 and len(shared) >= 2:
                return True
            smaller, larger = (left, right) if len(left) <= len(right) else (right, left)
            if len(smaller) >= 2 and smaller == larger:
                return True
    return False


def _absolute_term_options(fmt: str, options: Sequence[str]) -> List[int]:
    if fmt in _FIXED_ORDER_FORMATS:
        return []
    return [idx for idx, option in enumerate(options) if _ABSOLUTE_TERM_RE.search(option)]


def _explanation_findings(fmt: str, options: Sequence[str], answer: Any,
                          core: str) -> Dict[str, Any]:
    issues: List[str] = []
    words = _WORD_RE.findall(core.casefold())
    core_words = len(words)
    exp_tokens = content_tokens(core)
    label_reference = bool(_OPTION_LABEL_RE.search(core))
    if label_reference:
        issues.append("option_label_reference")
    refutation = bool(_REFUTATION_RE.search(core))
    reasoning = bool(_REASONING_RE.search(core))
    missing_answer = False
    missing_distractors = False
    distractor_mentions = 0
    kind = mcq_formats.answer_kind(fmt)
    if not core or core_words < 8:
        issues.append("weak_explanation")
    elif kind == "numeric":
        pair = mcq_formats.numeric_answer(answer)
        value_text = mcq_formats.format_numeric(pair[0]) if pair is not None else ""
        if not re.search(r"\d", core) or (value_text and value_text not in core):
            missing_answer = True
            issues.append("explanation_missing_answer")
    else:
        indices = mcq_formats.answer_indices(answer)
        valid = [i for i in indices if 0 <= i < len(options)]
        correct_tokens = set()
        for i in valid:
            correct_tokens |= content_tokens(options[i])
        if correct_tokens and not (correct_tokens & exp_tokens):
            missing_answer = True
            issues.append("explanation_missing_answer")
        distractor_indices = [i for i in range(len(options)) if i not in set(valid)]
        for i in distractor_indices:
            tokens = content_tokens(options[i])
            if tokens & exp_tokens:
                distractor_mentions += 1
        if len(distractor_indices) >= 2 and distractor_mentions == 0 and not refutation:
            missing_distractors = True
            issues.append("explanation_missing_distractor_analysis")
        elif len(distractor_indices) >= 2 and distractor_mentions == 0 and core_words < 18:
            missing_distractors = True
            issues.append("explanation_missing_distractor_analysis")
    if not refutation and not reasoning and core_words >= 8 and "weak_explanation" not in issues:
        if kind == "numeric" or len(options) >= 2:
            issues.append("explanation_missing_distractor_analysis")
            missing_distractors = True
    return {
        "issues": list(dict.fromkeys(issues)),
        "words": core_words,
        "refutation": refutation,
        "reasoning": reasoning,
        "missing_answer": missing_answer,
        "missing_distractors": missing_distractors,
        "distractor_mentions": distractor_mentions,
    }


def _dimension_score(base: int, deductions: Iterable[int]) -> int:
    for amount in deductions:
        base -= int(amount)
    return max(0, min(100, int(base)))


def evaluate_item(item: Any, *, require_passage: bool = False,
                  explanation_min_words: int = 8) -> Dict[str, Any]:
    """Evaluate one item and return issue codes, dimension scores and readiness."""
    if not isinstance(item, dict):
        return {
            "ok": False, "ready": False, "score": 0, "grade": "F",
            "issues": ["item_not_object"], "blocking_issues": ["item_not_object"],
            "dimensions": {"validity": 0, "clarity": 0, "distractors": 0,
                           "explanation": 0, "passage": 0, "style": 0},
            "format": "single_best", "explanation_words": 0,
            "passage_words": 0, "answer_count": 0,
        }
    fmt = item_format(item)
    question = item_question(item)
    options = item_options(item)
    answer = item_answer(item)
    core = explanation_core(item)
    full_explanation = explanation_text(item)
    passage = passage_text(item)
    issues: List[str] = []

    validation_error = _validation_error(item, fmt, options, answer, full_explanation)
    if validation_error:
        issues.append("validation_error")
        if validation_error not in ("validation_error", "invalid_item"):
            issues.append(validation_error)
    artifact = mcq_standalone.item_artifact_issue(item)
    if artifact:
        artifact_code = artifact.split(":")[-1]
        if artifact_code not in issues:
            issues.append(artifact_code)
    if not validation_error:
        stem_issue = mcq_standalone.standalone_issue(question, role="stem", format_id=fmt)
        if stem_issue and stem_issue not in issues:
            issues.append(stem_issue)
        for option in options:
            option_issue = mcq_standalone.standalone_issue(option, role="option", format_id=fmt)
            if option_issue and option_issue not in issues:
                issues.append(option_issue)
        for part in explanation_parts(item):
            part_issue = mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
            if part_issue and part_issue not in issues:
                issues.append(part_issue)
    structure_issue = mcq_standalone.item_structure_issue({
        "stem": question, "options": options,
    })
    if structure_issue and structure_issue not in issues:
        issues.append(structure_issue)

    negative_stem = bool(fmt != "exception_negative" and _NEGATIVE_STEM_RE.search(question))
    if negative_stem:
        issues.append("negative_stem")
    unfocused_stem = bool(
        fmt in ("single_best", "exception_negative", "fill_blank")
        and _UNFOCUSED_STEM_RE.match(_clean(question))
    )
    if unfocused_stem:
        issues.append("unfocused_stem")
    if _MARKUP_RE.search(question) or _MARKUP_RE.search(core) or _LONG_DASH_RE.search(question):
        issues.append("markup_or_long_dash")
    if _SMART_QUOTE_RE.search(question) or _SMART_QUOTE_RE.search(core):
        issues.append("smart_quotes")

    length_cue = _answer_length_cue(fmt, options, answer)
    if length_cue:
        issues.append("answer_length_cue")
    overlapping = _overlapping_options(fmt, options)
    if overlapping:
        issues.append("overlapping_options")
    absolute_indices = _absolute_term_options(fmt, options)
    if absolute_indices:
        issues.append("absolute_terms")

    explanation_findings = _explanation_findings(fmt, options, answer, core)
    for code in explanation_findings["issues"]:
        if code not in issues:
            issues.append(code)
    if explanation_findings["words"] < explanation_min_words:
        if "weak_explanation" not in issues:
            issues.append("weak_explanation")

    passage_words = len(_WORD_RE.findall(passage.casefold())) if passage else 0
    passage_issue = None
    if passage:
        try:
            import item_content

            passage_issue = item_content.passage_issue(passage, stem=question, options=options)
        except Exception:
            passage_issue = None
        if passage_issue:
            issues.append("passage_" + str(passage_issue))
    elif require_passage:
        issues.append("passage_missing")

    validity_deductions: List[int] = []
    if validation_error:
        validity_deductions.append(85)
    if mcq_standalone.item_artifact_issue(item):
        validity_deductions.append(65)
    if mcq_standalone.standalone_issue(question, role="stem", format_id=fmt):
        validity_deductions.append(55)
    if any(mcq_standalone.standalone_issue(option, role="option", format_id=fmt) for option in options):
        validity_deductions.append(45)
    if any(mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
           for part in explanation_parts(item)):
        validity_deductions.append(40)
    validity = _dimension_score(100, validity_deductions)

    clarity_deductions: List[int] = []
    if negative_stem:
        clarity_deductions.append(25)
    if unfocused_stem:
        clarity_deductions.append(20)
    if _MARKUP_RE.search(question):
        clarity_deductions.append(20)
    if len(question.split()) > 140 and fmt in ("single_best", "fill_blank", "exception_negative"):
        clarity_deductions.append(10)
    clarity = _dimension_score(100, clarity_deductions)

    distractor_deductions: List[int] = []
    if length_cue:
        distractor_deductions.append(22)
    if overlapping:
        distractor_deductions.append(28)
    if absolute_indices:
        distractor_deductions.append(min(12, 4 * len(absolute_indices)))
    distractors = _dimension_score(100, distractor_deductions)

    explanation_deductions: List[int] = []
    if explanation_findings["words"] < 8:
        explanation_deductions.append(50)
    elif explanation_findings["words"] < explanation_min_words:
        explanation_deductions.append(22)
    if "option_label_reference" in issues:
        explanation_deductions.append(30)
    if explanation_findings["missing_answer"]:
        explanation_deductions.append(35)
    if explanation_findings["missing_distractors"]:
        explanation_deductions.append(20)
    if not explanation_findings["refutation"] and not explanation_findings["reasoning"]:
        explanation_deductions.append(10)
    explanation_dim = _dimension_score(100, explanation_deductions)

    passage_dim = 100
    if passage_issue:
        passage_dim = 45
    elif require_passage and not passage:
        passage_dim = 35

    style_deductions: List[int] = []
    if "markup_or_long_dash" in issues:
        style_deductions.append(25)
    if "smart_quotes" in issues:
        style_deductions.append(15)
    style = _dimension_score(100, style_deductions)

    dimensions = {
        "validity": validity,
        "clarity": clarity,
        "distractors": distractors,
        "explanation": explanation_dim,
        "passage": passage_dim,
        "style": style,
    }
    weights = {
        "validity": 30.0,
        "clarity": 15.0,
        "distractors": 20.0,
        "explanation": 15.0,
        "passage": 10.0,
        "style": 10.0,
    }
    if not passage and not require_passage:
        weights.pop("passage")
    total_weight = sum(weights.values())
    overall = int(round(sum(dimensions[k] * w for k, w in weights.items()) / total_weight))
    if validation_error:
        overall = min(overall, 25)
    blocking = [i for i in issues if i in _BLOCKING_ISSUES or i.startswith("validation_") or
                i.startswith("missing_") or i.startswith("passage_")]
    blocking = list(dict.fromkeys(blocking))
    ready = overall >= 70 and not blocking and not validation_error
    if overall >= 85 and ready:
        grade = "A"
    elif overall >= 70 and ready:
        grade = "B"
    elif overall >= 50:
        grade = "C"
    else:
        grade = "D"
    answer_kind = mcq_formats.answer_kind(fmt)
    answer_count = 0 if answer_kind == "numeric" else len(mcq_formats.answer_indices(answer))
    return {
        "ok": validation_error is None,
        "ready": bool(ready),
        "score": int(overall),
        "grade": grade,
        "issues": list(dict.fromkeys(issues)),
        "blocking_issues": blocking,
        "dimensions": dimensions,
        "format": fmt,
        "validation_error": validation_error,
        "explanation_words": explanation_findings["words"],
        "passage_words": passage_words,
        "answer_count": answer_count,
        "answer_kind": answer_kind,
        "answer_length_cue": length_cue,
        "overlapping_options": overlapping,
        "distractor_mentions": explanation_findings["distractor_mentions"],
    }


def _answer_balance(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    total = 0
    max_option_count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        fmt = item_format(item)
        if mcq_formats.answer_kind(fmt) != "single" or fmt in _FIXED_ORDER_FORMATS:
            continue
        options = item_options(item)
        indices = mcq_formats.answer_indices(item_answer(item))
        if len(indices) != 1 or not 0 <= indices[0] < max(1, len(options)):
            continue
        counts[str(indices[0])] = counts.get(str(indices[0]), 0) + 1
        total += 1
        max_option_count = max(max_option_count, len(options))
    max_share = 0.0
    if total:
        max_share = max(counts.values()) / float(total)
    positions = max(1, max_option_count or 4)
    expected = total / float(positions) if total else 0.0
    balanced = True
    if total >= 8:
        if max_share > 0.45:
            balanced = False
        if any(counts.get(str(i), 0) == 0 for i in range(positions)):
            balanced = False
    return {
        "counts": counts,
        "total": total,
        "max_share": round(max_share, 3),
        "expected_per_position": round(expected, 2) if expected else 0.0,
        "balanced": balanced,
    }


def evaluate_items(items: Sequence[Any], *, require_passage: bool = False,
                   explanation_min_words: int = 8) -> Dict[str, Any]:
    """Evaluate a batch of items and aggregate rubric metrics."""
    results: List[Dict[str, Any]] = []
    issue_counts: Dict[str, int] = {}
    blocking_counts: Dict[str, int] = {}
    grade_counts: Dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0}
    format_counts: Dict[str, int] = {}
    dimension_totals: Dict[str, float] = {}
    dimension_counts: Dict[str, int] = {}
    valid_items: List[Dict[str, Any]] = []
    score_total = 0
    ready_count = 0
    for item in items or []:
        result = evaluate_item(item, require_passage=require_passage,
                               explanation_min_words=explanation_min_words)
        results.append(result)
        if isinstance(item, dict):
            valid_items.append(item)
        score_total += int(result["score"])
        if result["ready"]:
            ready_count += 1
        grade = str(result["grade"])
        grade_counts[grade] = grade_counts.get(grade, 0) + 1
        fmt = str(result["format"])
        format_counts[fmt] = format_counts.get(fmt, 0) + 1
        for code in result["issues"]:
            issue_counts[code] = issue_counts.get(code, 0) + 1
        for code in result["blocking_issues"]:
            blocking_counts[code] = blocking_counts.get(code, 0) + 1
        for key, value in (result.get("dimensions") or {}).items():
            dimension_totals[key] = dimension_totals.get(key, 0.0) + float(value)
            dimension_counts[key] = dimension_counts.get(key, 0) + 1
    count = len(results)
    average_score = round(score_total / float(count), 1) if count else 0.0
    dimensions = {
        key: round(dimension_totals[key] / float(dimension_counts[key]), 1)
        for key in sorted(dimension_totals) if dimension_counts.get(key)
    }
    return {
        "ok": True,
        "count": count,
        "ready": ready_count,
        "ready_rate": round(ready_count / float(count), 3) if count else 0.0,
        "average_score": average_score,
        "grades": grade_counts,
        "issues": issue_counts,
        "blocking_issues": blocking_counts,
        "dimensions": dimensions,
        "formats": format_counts,
        "answer_balance": _answer_balance(valid_items),
        "items": results,
    }


def fixture_case_result(case: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate one golden fixture case and verify its expectations."""
    item = case.get("item") if isinstance(case.get("item"), dict) else {}
    require_passage = bool(case.get("require_passage"))
    explanation_min_words = int(case.get("explanation_min_words") or 12)
    result = evaluate_item(item, require_passage=require_passage,
                           explanation_min_words=explanation_min_words)
    expect = case.get("expect") if isinstance(case.get("expect"), dict) else {}
    mismatches: List[str] = []
    if "ready" in expect and bool(result["ready"]) != bool(expect["ready"]):
        mismatches.append("ready expected %s got %s" % (expect["ready"], result["ready"]))
    if "min_score" in expect and int(result["score"]) < int(expect["min_score"]):
        mismatches.append("score %s below min %s" % (result["score"], expect["min_score"]))
    if "max_score" in expect and int(result["score"]) > int(expect["max_score"]):
        mismatches.append("score %s above max %s" % (result["score"], expect["max_score"]))
    include = expect.get("issues_include") if isinstance(expect.get("issues_include"), list) else []
    missing = [code for code in include if code not in result["issues"]]
    if missing:
        mismatches.append("missing expected issues: " + ", ".join(str(m) for m in missing))
    exclude = expect.get("issues_exclude") if isinstance(expect.get("issues_exclude"), list) else []
    unexpected = [code for code in exclude if code in result["issues"]]
    if unexpected:
        mismatches.append("unexpected issues: " + ", ".join(str(u) for u in unexpected))
    return {
        "id": str(case.get("id") or ""),
        "description": str(case.get("description") or ""),
        "passed": not mismatches,
        "mismatches": mismatches,
        "result": result,
    }


def run_fixture(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Run golden fixture cases; return pass/fail details and aggregate metrics."""
    evaluated = [fixture_case_result(case) for case in cases if isinstance(case, dict)]
    items = [case.get("item") for case in cases if isinstance(case, dict) and isinstance(case.get("item"), dict)]
    summary = evaluate_items(items)
    if evaluated:
        summary["ready"] = sum(1 for entry in evaluated if entry["result"]["ready"])
        summary["ready_rate"] = round(summary["ready"] / float(len(evaluated)), 3)
        summary["average_score"] = round(
            sum(float(entry["result"]["score"]) for entry in evaluated) / float(len(evaluated)), 1
        )
    passed = sum(1 for entry in evaluated if entry["passed"])
    return {
        "ok": bool(evaluated) and passed == len(evaluated),
        "cases": evaluated,
        "passed": passed,
        "failed": len(evaluated) - passed,
        "summary": {k: summary[k] for k in (
            "count", "ready", "ready_rate", "average_score", "grades", "issues",
            "blocking_issues", "dimensions", "formats", "answer_balance",
        )},
    }
