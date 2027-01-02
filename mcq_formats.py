#!/usr/bin/env python3
"""Question format registry for the MCQ Studio core.

Formats are registered as data with a validator and capability flag. The registry
supports single-best and fixed-order exam paper formats, multiple-select (MSQ)
items whose answer is a set of correct option indexes, and numeric-entry
(NAT/TITA/NCQ) items whose answer is a numeric value with an optional tolerance.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import random
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

# Reject exam-paper artifacts (marking annotations, nested option labels) in every
# validated item, including callers that do not run the full standalone gate.
import mcq_standalone

OPTION_LETTERS = "ABCDE"
_OPTION_PREFIX_RE = re.compile(r"^\s*(?:[\(\[]?[A-Ea-e][\)\].:])\s+")
_NUMERIC_RE = re.compile(r"^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?$")
_FORBIDDEN_OPTION_TEXTS = frozenset((
    "all of the above", "none of the above", "all of these", "none of these",
    "both a and b", "both a and c", "both a and d", "both b and c", "both b and d",
    "both c and d",
))
_FORBIDDEN_PAIR_RE = re.compile(
    r"^(?:both|neither)\s+(?:option\s+)?[a-d]\s+(?:and|nor)\s+(?:option\s+)?[a-d]$"
)


def _is_forbidden_option(option: Any) -> bool:
    lowered = re.sub(r"\s+", " ", str(option or "").strip().casefold()).strip(" .;:")
    return lowered in _FORBIDDEN_OPTION_TEXTS or bool(_FORBIDDEN_PAIR_RE.match(lowered))


def _clean_text(value: Any, limit: int = 2000) -> str:
    s = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    return s[:limit]


def _norm_answer(value: Any, option_count: int) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < option_count else None
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            n = int(s)
            return n if 0 <= n < option_count else None
        if len(s) == 1 and s.upper() in OPTION_LETTERS[:option_count]:
            return OPTION_LETTERS.index(s.upper())
    return None


def _norm_option(value: Any) -> str:
    s = _clean_text(value, 500)
    return _OPTION_PREFIX_RE.sub("", s).strip()


def validate_single_best(item: Dict[str, Any], *, option_count: int = 4,
                         max_stem: int = 700, max_explanation: int = 1500) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(item, dict):
        return None, "item_not_object"
    question = _clean_text(item.get("question") or item.get("prompt"), max_stem)
    if not question:
        return None, "missing_question"
    artifact = mcq_standalone.text_artifact_issue(question, role="stem")
    if artifact:
        return None, artifact
    raw_options = item.get("options")
    if not isinstance(raw_options, (list, tuple)) or len(raw_options) != int(option_count):
        return None, "option_count"
    options = [_norm_option(o) for o in raw_options]
    if any(not o for o in options):
        return None, "empty_option"
    for option in options:
        artifact = mcq_standalone.text_artifact_issue(option, role="option")
        if artifact:
            return None, artifact
    structure = mcq_standalone.item_structure_issue({"stem": question, "options": options})
    if structure:
        return None, structure
    if len({re.sub(r"\s+", " ", o).strip() for o in options}) != len(options):
        return None, "duplicate_option"
    answer = _norm_answer(item.get("answer"), len(options))
    if answer is None:
        return None, "invalid_answer"
    explanation = _clean_text(item.get("explanation"), max_explanation)
    if not explanation:
        return None, "missing_explanation"
    artifact = mcq_standalone.text_artifact_issue(explanation, role="explanation")
    if artifact:
        return None, artifact
    if any(_is_forbidden_option(o) for o in options):
        return None, "forbidden_option"
    return {
        "question": question,
        "options": options,
        "answer": answer,
        "explanation": explanation,
    }, None


def validate_assertion_reason(item: Dict[str, Any], *, option_count: int = 4,
                              max_stem: int = 800, max_explanation: int = 1500) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if int(option_count) not in (4, 5):
        return None, "assertion_reason_requires_four_or_five_options"
    clean, err = validate_single_best(item, option_count=int(option_count), max_stem=max_stem,
                                      max_explanation=max_explanation)
    if clean is None:
        return None, err
    return clean, None


_STEM_LETTER_LABEL_RE = re.compile(r"(?<![A-Za-z0-9])[\(\[]?([A-F])[\)\].:]\s+\S")
_STEM_NUMBER_LABEL_RE = re.compile(r"(?<![A-Za-z0-9])[\(\[]?([1-6])[\)\].:]\s+\S")


def validate_sentence_rearrangement(item: Dict[str, Any], *, option_count: int = 4,
                                    max_stem: int = 1200, max_explanation: int = 1500
                                    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    clean, err = validate_single_best(item, option_count=option_count, max_stem=max_stem,
                                      max_explanation=max_explanation)
    if clean is None:
        return None, err
    stem = clean["question"]
    labels: List[str] = []
    for match in _STEM_LETTER_LABEL_RE.finditer(stem):
        label = match.group(1).upper()
        if label not in labels:
            labels.append(label)
    numeric = False
    if len(labels) < 3:
        labels = []
        numeric = True
        for match in _STEM_NUMBER_LABEL_RE.finditer(stem):
            label = match.group(1)
            if label not in labels:
                labels.append(label)
    if len(labels) < 3:
        return None, "sentence_rearrangement_parts"
    label_set = set(labels)
    for option in clean["options"]:
        chars = re.findall(r"[0-9]", option) if numeric else re.findall(r"[A-Za-z]", option.upper())
        if len(chars) < 3 or len(chars) != len(labels):
            return None, "sentence_rearrangement_option"
        if len(set(chars)) != len(chars) or not set(chars).issubset(label_set):
            return None, "sentence_rearrangement_option"
    return clean, None


def _norm_multi_answer(value: Any, option_count: int) -> Optional[List[int]]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        items = [p for p in re.split(r"[\s,;/]+", raw) if p]
    else:
        items = [value]
    out: List[int] = []
    for entry in items:
        if isinstance(entry, bool):
            return None
        if isinstance(entry, int):
            idx = entry
        elif isinstance(entry, str):
            s = entry.strip()
            if s.isdigit():
                idx = int(s)
            elif len(s) == 1 and s.upper() in OPTION_LETTERS[:option_count]:
                idx = OPTION_LETTERS.index(s.upper())
            else:
                return None
        else:
            return None
        if idx < 0 or idx >= option_count or idx in out:
            return None
        out.append(idx)
    if not out:
        return None
    return sorted(out)


def validate_multi_select(item: Dict[str, Any], *, option_count: int = 4,
                          max_stem: int = 1000, max_explanation: int = 1500
                          ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(item, dict):
        return None, "item_not_object"
    question = _clean_text(item.get("question") or item.get("prompt"), max_stem)
    if not question:
        return None, "missing_question"
    artifact = mcq_standalone.text_artifact_issue(question, role="stem")
    if artifact:
        return None, artifact
    raw_options = item.get("options")
    if not isinstance(raw_options, (list, tuple)) or len(raw_options) != int(option_count):
        return None, "option_count"
    options = [_norm_option(o) for o in raw_options]
    if any(not o for o in options):
        return None, "empty_option"
    for option in options:
        artifact = mcq_standalone.text_artifact_issue(option, role="option")
        if artifact:
            return None, artifact
    if len({re.sub(r"\s+", " ", o).strip() for o in options}) != len(options):
        return None, "duplicate_option"
    answer = _norm_multi_answer(item.get("answer"), len(options))
    if answer is None:
        return None, "invalid_answer"
    explanation = _clean_text(item.get("explanation"), max_explanation)
    if not explanation:
        return None, "missing_explanation"
    artifact = mcq_standalone.text_artifact_issue(explanation, role="explanation")
    if artifact:
        return None, artifact
    if any(_is_forbidden_option(o) for o in options):
        return None, "forbidden_option"
    return {
        "question": question,
        "options": options,
        "answer": answer,
        "explanation": explanation,
    }, None


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        raw = value.strip().replace(",", "")
        if not raw or not _NUMERIC_RE.fullmatch(raw):
            return None
        try:
            num = float(raw)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(num):
        return None
    return 0.0 if num == 0 else num


def validate_numerical_entry(item: Dict[str, Any], *, option_count: int = 4,
                             max_stem: int = 1000, max_explanation: int = 1500
                             ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(item, dict):
        return None, "item_not_object"
    question = _clean_text(item.get("question") or item.get("prompt"), max_stem)
    if not question:
        return None, "missing_question"
    artifact = mcq_standalone.text_artifact_issue(question, role="stem")
    if artifact:
        return None, artifact
    raw_options = item.get("options")
    if raw_options not in (None, [], ()):
        return None, "options_not_allowed"
    raw_answer = item.get("answer")
    if isinstance(raw_answer, dict):
        value = _to_number(raw_answer.get("value"))
        raw_tolerance = raw_answer.get("tolerance")
        if raw_tolerance is None:
            raw_tolerance = item.get("tolerance")
        tolerance = _to_number(0.0 if raw_tolerance is None else raw_tolerance)
    else:
        value = _to_number(raw_answer)
        raw_tolerance = item.get("tolerance")
        tolerance = _to_number(0.0 if raw_tolerance is None else raw_tolerance)
    if value is None:
        return None, "invalid_answer"
    if tolerance is None or tolerance < 0:
        return None, "invalid_tolerance"
    explanation = _clean_text(item.get("explanation"), max_explanation)
    if not explanation:
        return None, "missing_explanation"
    artifact = mcq_standalone.text_artifact_issue(explanation, role="explanation")
    if artifact:
        return None, artifact
    return {
        "question": question,
        "options": [],
        "answer": {"value": float(value), "tolerance": float(tolerance)},
        "explanation": explanation,
    }, None


@dataclass(frozen=True)
class FormatSpec:
    id: str
    label: str
    enabled: bool
    option_count_required: Optional[int]
    validator: Optional[Callable[..., Tuple[Optional[Dict[str, Any]], Optional[str]]]]
    shuffle_options: bool = True
    future_prefix: bool = False
    max_stem: int = 700

    def validate(self, item: Dict[str, Any], *, option_count: int = 4,
                 max_stem: Optional[int] = None, max_explanation: int = 1500) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not self.enabled or self.validator is None:
            return None, "format_disabled"
        if self.option_count_required is not None:
            option_count = self.option_count_required
        limit = int(max_stem) if max_stem is not None else int(self.max_stem)
        return self.validator(item, option_count=option_count, max_stem=limit,
                              max_explanation=max_explanation)


FORMAT_REGISTRY: Dict[str, FormatSpec] = {
    "single_best": FormatSpec(
        id="single_best", label="Single best answer MCQ", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=700,
    ),
    "assertion_reason": FormatSpec(
        id="assertion_reason", label="Assertion and reason", enabled=True,
        option_count_required=None, validator=validate_assertion_reason, shuffle_options=False,
        max_stem=800,
    ),
    # Exam-paper formats that share the single-best answer shape. Statement,
    # match and sequence items keep their authored option order; scenario,
    # numerical and data items can be shuffled like direct MCQs.
    "statement_based": FormatSpec(
        id="statement_based", label="Statement based MCQ", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=False,
        max_stem=1000,
    ),
    "match_list": FormatSpec(
        id="match_list", label="Match the list", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=False,
        max_stem=1000,
    ),
    "sequence_order": FormatSpec(
        id="sequence_order", label="Sequence or chronological order", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=False,
        max_stem=800,
    ),
    "exception_negative": FormatSpec(
        id="exception_negative", label="Exception or NOT question", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=700,
    ),
    "case_passage": FormatSpec(
        id="case_passage", label="Case or passage set", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=1200,
    ),
    "numerical_calculation": FormatSpec(
        id="numerical_calculation", label="Numerical calculation", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=700,
    ),
    "numerical_entry": FormatSpec(
        id="numerical_entry", label="Numerical entry", enabled=True,
        option_count_required=None, validator=validate_numerical_entry, shuffle_options=False,
        max_stem=1000,
    ),
    "data_interpretation": FormatSpec(
        id="data_interpretation", label="Data interpretation", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=1000,
    ),
    "fill_blank": FormatSpec(
        id="fill_blank", label="Fill in the blank or cloze", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=1000,
    ),
    "error_spotting": FormatSpec(
        id="error_spotting", label="Error spotting or sentence correction", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=False,
        max_stem=1200,
    ),
    "sentence_rearrangement": FormatSpec(
        id="sentence_rearrangement", label="Sentence or paragraph rearrangement", enabled=True,
        option_count_required=None, validator=validate_sentence_rearrangement, shuffle_options=False,
        max_stem=1200,
    ),
    "logical_puzzle": FormatSpec(
        id="logical_puzzle", label="Logical puzzle or arrangement set", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
        max_stem=1500,
    ),
    "multi_select": FormatSpec(
        id="multi_select", label="Multiple select", enabled=True,
        option_count_required=None, validator=validate_multi_select, shuffle_options=True,
        max_stem=1000,
    ),
}


def get_format(format_id: Any) -> Optional[FormatSpec]:
    return FORMAT_REGISTRY.get(str(format_id or "").strip().lower())


def format_ids() -> List[str]:
    return list(FORMAT_REGISTRY.keys())


def enabled_format_ids() -> List[str]:
    return [fid for fid, spec in FORMAT_REGISTRY.items() if spec.enabled]


def validate_item(item: Dict[str, Any], format_id: Any = "single_best", *,
                  option_count: int = 4, max_stem: Optional[int] = None,
                  max_explanation: int = 1500) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    spec = get_format(format_id)
    if spec is None:
        return None, "unknown_format"
    return spec.validate(item, option_count=option_count, max_stem=max_stem,
                         max_explanation=max_explanation)


# ── Canonical answer helpers ─────────────────────────────────────────────────
# Stored answer shapes by format:
#   single-answer option formats: one zero-based option index (int)
#   multi_select:                 sorted unique list of zero-based option indexes
#   numerical_entry:              {"value": number, "tolerance": non-negative number}

def answer_kind(format_id: Any) -> str:
    fid = str(format_id or "single_best").strip().lower() or "single_best"
    if fid == "multi_select":
        return "multi"
    if fid == "numerical_entry":
        return "numeric"
    return "single"


def input_mode(format_id: Any) -> str:
    kind = answer_kind(format_id)
    return "multiple" if kind == "multi" else ("numeric" if kind == "numeric" else "single")


def answer_indices(answer: Any) -> List[int]:
    if isinstance(answer, bool) or answer is None:
        return []
    if isinstance(answer, (list, tuple)):
        out: List[int] = []
        for entry in answer:
            if isinstance(entry, bool):
                continue
            try:
                value = int(entry)
            except (TypeError, ValueError):
                continue
            if value >= 0 and value not in out:
                out.append(value)
        return sorted(out)
    try:
        value = int(answer)
    except (TypeError, ValueError):
        return []
    return [value] if value >= 0 else []


def numeric_answer(answer: Any) -> Optional[Tuple[float, float]]:
    value: Optional[float]
    tolerance: Optional[float]
    if isinstance(answer, dict):
        value = _to_number(answer.get("value"))
        tolerance = _to_number(answer.get("tolerance", 0.0))
    else:
        value = _to_number(answer)
        tolerance = 0.0
    if value is None or tolerance is None or tolerance < 0:
        return None
    return value, tolerance


def format_numeric(value: Any) -> str:
    num = _to_number(value)
    if num is None:
        return ""
    if num == 0:
        return "0"
    if abs(num - round(num)) <= 1e-12:
        return str(int(round(num)))
    return format(num, ".12g")


def shuffle_item_options(item: Dict[str, Any], *, rng: Any = None) -> Dict[str, Any]:
    """Return a copy of an MCQ item with options randomly shuffled when allowed.

    Fixed-order formats (assertion_reason, statement_based, match_list,
    sequence_order, error_spotting, sentence_rearrangement and numerical_entry)
    keep their authored order. Single-answer formats remap the answer index and
    multi-select formats remap the sorted answer index list. Parallel
    ``option_notes`` inside an explanation dict move with their options.
    """
    if not isinstance(item, dict):
        return item
    raw_fmt = item.get("question_format") or item.get("format")
    fmt = str(raw_fmt or "single_best").strip().lower() or "single_best"
    spec = get_format(fmt)
    if spec is None or not spec.enabled or not spec.shuffle_options:
        return item
    kind = answer_kind(fmt)
    if kind == "numeric":
        return item
    options = item.get("options")
    if not isinstance(options, (list, tuple)) or len(options) < 2 or len(options) > len(OPTION_LETTERS):
        return item
    opts = list(options)
    indices = answer_indices(item.get("answer"))
    if kind == "multi":
        raw_answer = item.get("answer")
        if not isinstance(raw_answer, (list, tuple)) or not indices:
            return item
        if any(idx < 0 or idx >= len(opts) for idx in indices):
            return item
    else:
        if len(indices) != 1 or not 0 <= indices[0] < len(opts):
            return item
    chooser = rng if rng is not None else random.SystemRandom()
    order = list(range(len(opts)))
    chooser.shuffle(order)
    pos = {old: new for new, old in enumerate(order)}
    out = dict(item)
    out["options"] = [opts[i] for i in order]
    if kind == "multi":
        out["answer"] = sorted(pos[i] for i in indices)
    else:
        out["answer"] = pos[indices[0]]
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        notes = explanation.get("option_notes")
        if isinstance(notes, list) and len(notes) == len(opts):
            exp_copy = dict(explanation)
            exp_copy["option_notes"] = [notes[i] for i in order]
            out["explanation"] = exp_copy
    return out


def answer_letters(format_id: Any, answer: Any, options: Any = None) -> List[str]:
    kind = answer_kind(format_id)
    if kind == "numeric":
        return []
    count = len(options) if isinstance(options, list) else len(OPTION_LETTERS)
    letters = [OPTION_LETTERS[i] if 0 <= i < len(OPTION_LETTERS) else "?" for i in answer_indices(answer)]
    return [letter for letter in letters if count > 0]


def correct_option_texts(answer: Any, options: Any) -> List[str]:
    opts = [str(o) for o in options] if isinstance(options, list) else []
    out: List[str] = []
    for idx in answer_indices(answer):
        out.append(opts[idx] if 0 <= idx < len(opts) else "")
    return out


def answer_text(format_id: Any, answer: Any, options: Any = None) -> str:
    """Human-readable answer for feedback, coach dossiers and public explainers."""
    kind = answer_kind(format_id)
    if kind == "numeric":
        pair = numeric_answer(answer)
        if pair is None:
            return ""
        value, tolerance = pair
        text = format_numeric(value)
        if tolerance > 0:
            lo = format_numeric(value - tolerance)
            hi = format_numeric(value + tolerance)
            text += " (accepted range %s to %s)" % (lo, hi)
        return text
    parts: List[str] = []
    opts = [str(o) for o in options] if isinstance(options, list) else []
    for idx in answer_indices(answer):
        letter = OPTION_LETTERS[idx] if 0 <= idx < len(OPTION_LETTERS) else "?"
        opt = opts[idx] if 0 <= idx < len(opts) else ""
        parts.append(("%s - %s" % (letter, opt)) if opt else letter)
    return "; ".join(parts)


def normalize_response(format_id: Any, raw: Any, *, option_count: Optional[int] = None) -> Any:
    """Parse a learner response for the given format; raises ValueError when invalid."""
    kind = answer_kind(format_id)
    if kind == "numeric":
        if isinstance(raw, str) and not raw.strip():
            raise ValueError("numeric answer is required")
        num = _to_number(raw)
        if num is None:
            raise ValueError("answer must be a finite number")
        return float(num)
    if kind == "multi":
        if option_count is None or int(option_count) < 1:
            raise ValueError("option count is required")
        parsed = _norm_multi_answer(raw, int(option_count))
        if parsed is None:
            raise ValueError("select one or more valid options")
        return parsed
    if option_count is None or int(option_count) < 1:
        raise ValueError("option count is required")
    parsed_single = _norm_answer(raw, int(option_count))
    if parsed_single is None:
        raise ValueError("choice must be a valid option index")
    return parsed_single


def answer_is_correct(format_id: Any, correct_answer: Any, response: Any) -> bool:
    kind = answer_kind(format_id)
    if kind == "numeric":
        pair = numeric_answer(correct_answer)
        if pair is None or isinstance(response, bool):
            return False
        try:
            chosen = float(response)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(chosen):
            return False
        value, tolerance = pair
        return abs(chosen - value) <= tolerance + 1e-9 * max(1.0, abs(value))
    if kind == "multi":
        correct = answer_indices(correct_answer)
        chosen = answer_indices(response)
        return bool(correct) and bool(chosen) and sorted(correct) == sorted(chosen)
    correct = answer_indices(correct_answer)
    chosen = answer_indices(response)
    return len(correct) == 1 and len(chosen) == 1 and correct[0] == chosen[0]
