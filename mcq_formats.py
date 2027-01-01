#!/usr/bin/env python3
"""Question format registry for the MCQ Studio core.

Formats are registered as data with a validator and capability flag. The registry enables
single-best-answer MCQs (4 options, or 5 for five-option exams) and fixed-order
assertion-reason items. Other formats are schema-ready placeholders that can be
enabled later together with bank/grader support without touching the engine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import re

# Reject exam-paper artifacts (marking annotations, nested option labels) in every
# validated item, including callers that do not run the full standalone gate.
import mcq_standalone

OPTION_LETTERS = "ABCDE"
_OPTION_PREFIX_RE = re.compile(r"^\s*(?:[\(\[]?[A-Ea-e][\)\].:])\s+")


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
    if len({o.casefold() for o in options}) != len(options):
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
    lowered = {o.casefold().strip(" .") for o in options}
    if "all of the above" in lowered or "none of the above" in lowered:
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
        "numerical_entry", "Numerical entry", False, None, None, False,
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
        "multi_select", "Multiple select", False, None, None, False,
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
