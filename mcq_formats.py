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
                         max_stem: int = 400, max_explanation: int = 900) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(item, dict):
        return None, "item_not_object"
    question = _clean_text(item.get("question") or item.get("prompt"), max_stem)
    if not question:
        return None, "missing_question"
    raw_options = item.get("options")
    if not isinstance(raw_options, (list, tuple)) or len(raw_options) != int(option_count):
        return None, "option_count"
    options = [_norm_option(o) for o in raw_options]
    if any(not o for o in options):
        return None, "empty_option"
    if len({o.casefold() for o in options}) != len(options):
        return None, "duplicate_option"
    answer = _norm_answer(item.get("answer"), len(options))
    if answer is None:
        return None, "invalid_answer"
    explanation = _clean_text(item.get("explanation"), max_explanation)
    if not explanation:
        return None, "missing_explanation"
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
                              max_stem: int = 500, max_explanation: int = 900) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if int(option_count) != 4:
        return None, "assertion_reason_requires_four_options"
    clean, err = validate_single_best(item, option_count=4, max_stem=max_stem,
                                      max_explanation=max_explanation)
    if clean is None:
        return None, err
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

    def validate(self, item: Dict[str, Any], *, option_count: int = 4,
                 max_stem: int = 400, max_explanation: int = 900) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not self.enabled or self.validator is None:
            return None, "format_disabled"
        if self.option_count_required is not None:
            option_count = self.option_count_required
        return self.validator(item, option_count=option_count, max_stem=max_stem,
                              max_explanation=max_explanation)


FORMAT_REGISTRY: Dict[str, FormatSpec] = {
    "single_best": FormatSpec(
        id="single_best", label="Single best answer MCQ", enabled=True,
        option_count_required=None, validator=validate_single_best, shuffle_options=True,
    ),
    "assertion_reason": FormatSpec(
        id="assertion_reason", label="Assertion and reason", enabled=True,
        option_count_required=4, validator=validate_assertion_reason, shuffle_options=False,
    ),
    # Schema-ready future formats. They are registered so profiles can express an
    # exam blueprint today; capability filtering excludes them until enabled.
    "statement_based": FormatSpec("statement_based", "Statement based MCQ", False, None, None, True),
    "match_list": FormatSpec("match_list", "Match the list", False, None, None, True),
    "sequence_order": FormatSpec("sequence_order", "Sequence or chronological order", False, None, None, False),
    "exception_negative": FormatSpec("exception_negative", "Exception or NOT question", False, None, None, True),
    "case_passage": FormatSpec("case_passage", "Case or passage set", False, None, None, False),
    "numerical_calculation": FormatSpec("numerical_calculation", "Numerical calculation", False, None, None, True),
    "numerical_entry": FormatSpec("numerical_entry", "Numerical entry", False, None, None, False),
    "data_interpretation": FormatSpec("data_interpretation", "Data interpretation", False, None, None, True),
    "multi_select": FormatSpec("multi_select", "Multiple select", False, None, None, False),
}


def get_format(format_id: Any) -> Optional[FormatSpec]:
    return FORMAT_REGISTRY.get(str(format_id or "").strip().lower())


def format_ids() -> List[str]:
    return list(FORMAT_REGISTRY.keys())


def enabled_format_ids() -> List[str]:
    return [fid for fid, spec in FORMAT_REGISTRY.items() if spec.enabled]


def validate_item(item: Dict[str, Any], format_id: Any = "single_best", *,
                  option_count: int = 4, max_stem: int = 400,
                  max_explanation: int = 900) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    spec = get_format(format_id)
    if spec is None:
        return None, "unknown_format"
    return spec.validate(item, option_count=option_count, max_stem=max_stem,
                         max_explanation=max_explanation)
