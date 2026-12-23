#!/usr/bin/env python3
"""Deterministic grading for active practice blocks (cloze, short answer, worked solution).

Pure stdlib module shared by the server, tests and mirrored by the browser UI
for instant local feedback. No LLM calls and no answer spoilers before a check.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import stem_calc
import sql_playground

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_BLANK_RE = re.compile(r"\{\{([^{}]+)\}\}")
_WS_RE = re.compile(r"\s+")
_EDGE_PUNCT = " \t\r\n.,;:!?\"'`“”‘’()[]{}"


def _clean(value: Any, limit: int = 4000) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", " ", s)
    return s.strip()[:limit]


def normalize_answer_text(text: Any, *, case_sensitive: bool = False, strip_punct: bool = True) -> str:
    """Normalize a short text answer for fair comparison."""
    s = unicodedata.normalize("NFKC", _LONG_DASH_RE.sub("-", str(text if text is not None else "")))
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = _WS_RE.sub(" ", s).strip()
    if not case_sensitive:
        s = s.casefold()
    if strip_punct:
        s = s.strip(_EDGE_PUNCT)
        # Normalize spacing before punctuation, e.g. "paris , france" -> "paris, france"
        s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    return s


def _parse_quantity(text: Any) -> Tuple[Optional[float], str]:
    """Extract a leading numeric value (supports fractions) and the trailing unit text."""
    s = unicodedata.normalize("NFKC", _LONG_DASH_RE.sub("-", str(text if text is not None else ""))).strip()
    s = s.replace(",", "")
    if not s:
        return None, ""
    # Fraction like 3/4 or 3 / 4, optionally followed by a unit.
    fm = re.match(r"^([-+]?\d+)\s*/\s*(\d+)(?:\s*(.*))?$", s)
    if fm and int(fm.group(2)) != 0:
        unit = (fm.group(3) or "").strip()
        return int(fm.group(1)) / int(fm.group(2)), unit
    # Percent / currency prefixes lightly tolerated.
    s2 = s.replace("$", "").strip()
    m = re.match(r"^([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*)$", s2)
    if not m:
        # Try trailing number with unit before it? Keep leading-number contract.
        val = stem_calc.parse_numeric_answer(s2)
        return val, ""
    try:
        value = float(m.group(1))
    except (TypeError, ValueError, OverflowError):
        return None, ""
    if not math.isfinite(value):
        return None, ""
    unit = (m.group(2) or "").strip().strip(".,;:!?\"'")
    return value, unit


def _grade_numeric_response(response: Any, spec: Dict[str, Any]) -> Dict[str, Any]:
    raw = _clean(response, 300)
    if not raw:
        return {"correct": False, "reason": "Add an answer first.", "normalized_input": "", "value": None, "unit": ""}
    value, unit = _parse_quantity(raw)
    if value is None:
        return {"correct": False, "reason": "Enter a numeric answer.", "normalized_input": raw, "value": None, "unit": unit}
    tol = spec.get("tolerance", 0.0)
    rel_tol = spec.get("rel_tolerance", 0.0)
    expected_unit = spec.get("unit", "")
    converted_value = value
    out_value = value
    unit_note = ""
    if unit and expected_unit and _clean(unit) != _clean(expected_unit):
        conv = stem_calc.convert_units(value, unit, expected_unit)
        if not conv.get("ok"):
            return {"correct": False, "reason": "Not quite. Check the units (expected %s)." % expected_unit,
                    "normalized_input": raw, "value": value, "unit": unit}
        out_value = float(conv["value"])
        converted_value = out_value
    if not stem_calc.numeric_match(converted_value, spec["value"], tol, rel_tol):
        return {"correct": False, "reason": "Not quite. Check the calculation and try again.",
                "normalized_input": raw, "value": out_value, "unit": unit}
    if expected_unit and not unit:
        unit_note = "unit omitted"
    out = {"correct": True, "reason": "Correct.", "normalized_input": raw, "value": out_value, "unit": unit}
    if unit_note:
        out["unit_note"] = unit_note
    return out


def _numeric_spec(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    spec = block.get("numeric") if isinstance(block.get("numeric"), dict) else None
    if spec is None:
        # Some blocks carry value/tolerance/unit directly under answer_spec/answer.
        ans = block.get("answer") if isinstance(block.get("answer"), dict) else None
        if ans and ans.get("value") is not None:
            spec = ans
    if not isinstance(spec, dict) or spec.get("value") is None:
        return None
    try:
        value = float(spec.get("value"))
    except (TypeError, ValueError):
        return None
    try:
        tolerance = abs(float(spec.get("tolerance", 0) or 0))
    except (TypeError, ValueError):
        tolerance = 0.0
    try:
        rel_tol = abs(float(spec.get("rel_tolerance", spec.get("relative_tolerance", 0)) or 0))
    except (TypeError, ValueError):
        rel_tol = 0.0
    return {
        "value": value, "tolerance": tolerance, "rel_tolerance": rel_tol,
        "unit": _clean(spec.get("unit") or "", 30),
    }


def _parse_algebra_spec(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    raw_acc = raw.get("accepted")
    if isinstance(raw_acc, str):
        raw_acc = [raw_acc]
    if not isinstance(raw_acc, (list, tuple)):
        return None
    accepted: List[str] = []
    for item in raw_acc[:6]:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            continue
        val = _clean(item, 120)
        if val and val.casefold() not in [a.casefold() for a in accepted]:
            accepted.append(val)
    if not accepted:
        return None
    raw_vars = raw.get("variables")
    if raw_vars is None:
        raw_vars = []
    try:
        variables = stem_calc.validate_variables(raw_vars)
    except ValueError:
        return None
    return {"accepted": accepted, "variables": variables}


def _find_algebra_spec(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(block, dict):
        return None
    candidates = [block.get("algebra")]
    ans = block.get("answer")
    if isinstance(ans, dict):
        candidates.append(ans.get("algebra"))
    spec = block.get("answer_spec")
    if isinstance(spec, dict):
        candidates.append(spec.get("algebra"))
    for raw in candidates:
        parsed = _parse_algebra_spec(raw)
        if parsed is not None:
            return parsed
    return None


def _grade_algebra_response(raw: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    variables = spec.get("variables") or []
    for candidate in spec.get("accepted") or []:
        if stem_calc.expressions_equivalent(raw, candidate, variables):
            try:
                norm = stem_calc.normalize_symbolic(raw, variables)
            except Exception:
                norm = normalize_answer_text(raw)
            return {"correct": True, "reason": "Correct.", "normalized_input": norm[:4000],
                    "raw_input": raw[:400], "matched": "algebra"}
    try:
        stem_calc.normalize_symbolic(raw, variables)
        reason = "Not quite. Check the expression and try again."
    except Exception:
        reason = "Not quite. Enter a valid math expression and try again."
    return {"correct": False, "reason": reason, "normalized_input": raw[:400], "raw_input": raw[:400]}


def grade_shortanswer(block: Dict[str, Any], response: Any) -> Dict[str, Any]:
    """Grade a typed short answer against accepted strings and/or a numeric spec."""
    if not isinstance(block, dict):
        return {"correct": False, "reason": "Practice block unavailable.", "normalized_input": ""}
    raw = _clean(response, 600)
    if not raw:
        return {"correct": False, "reason": "Type an answer first.", "normalized_input": ""}
    case_sensitive = bool(block.get("case_sensitive"))
    norm = normalize_answer_text(raw, case_sensitive=case_sensitive)
    accepted_raw = block.get("accepted")
    if not isinstance(accepted_raw, (list, tuple)):
        accepted_raw = block.get("accepted_answers")
    if isinstance(accepted_raw, str):
        accepted_raw = [accepted_raw]
    elif not isinstance(accepted_raw, (list, tuple)):
        accepted_raw = []
    accepted = [str(a) for a in accepted_raw if str(a).strip()]
    for candidate in accepted:
        if normalize_answer_text(candidate, case_sensitive=case_sensitive) == norm:
            return {"correct": True, "reason": "Correct.", "normalized_input": norm, "raw_input": raw, "matched": "accepted"}
    spec = _numeric_spec(block)
    if spec is not None:
        num = _grade_numeric_response(raw, spec)
        num["normalized_input"] = norm
        num["raw_input"] = raw
        if num["correct"]:
            num["matched"] = "numeric"
            return num
        alg_spec = _find_algebra_spec(block)
        if alg_spec is not None:
            alg = _grade_algebra_response(raw, alg_spec)
            if alg.get("correct"):
                alg["normalized_input"] = alg.get("normalized_input") or norm
                alg["raw_input"] = raw
                return alg
        return num
    # If all accepted answers look numeric, allow numeric equivalence (e.g. 56 vs 56.0).
    numeric_accepted = []
    for candidate in accepted:
        cv, cu = _parse_quantity(candidate)
        if cv is not None and not cu.strip():
            numeric_accepted.append(cv)
    if numeric_accepted and len(numeric_accepted) == len(accepted):
        rv, ru = _parse_quantity(raw)
        if rv is not None and not ru.strip() and any(stem_calc.numeric_match(rv, av, tolerance=0.0) for av in numeric_accepted):
            return {"correct": True, "reason": "Correct.", "normalized_input": norm, "matched": "numeric"}
    alg_spec = _find_algebra_spec(block)
    if alg_spec is not None:
        alg = _grade_algebra_response(raw, alg_spec)
        alg["normalized_input"] = alg.get("normalized_input") or norm
        alg["raw_input"] = raw
        return alg
    return {"correct": False, "reason": "Not quite. Try again or use a hint.", "normalized_input": norm, "raw_input": raw}


def cloze_blanks(item: Dict[str, Any]) -> List[Tuple[str, List[str]]]:
    """Return [(placeholder_text, accepted_answers)] for one cloze item, in order."""
    if not isinstance(item, dict):
        return []
    answers = item.get("answers") if isinstance(item.get("answers"), list) else None
    text = str(item.get("text") or "")
    matches = list(_BLANK_RE.finditer(text))
    out: List[Tuple[str, List[str]]] = []
    for i, m in enumerate(matches):
        raw = m.group(1)
        variants = [v.strip() for v in raw.split("|") if v.strip()]
        if answers is not None and i < len(answers):
            a = answers[i]
            if isinstance(a, list):
                more = [str(v).strip() for v in a if str(v).strip()]
                for v in more:
                    if v not in variants:
                        variants.append(v)
            elif isinstance(a, str) and a.strip() and a.strip() not in variants:
                variants.append(a.strip())
        out.append((raw, variants or [raw.strip()]))
    return out


def grade_cloze(block: Dict[str, Any], responses: Any) -> Dict[str, Any]:
    """Grade all blanks of all cloze items.

    ``responses`` is a flat list of strings in run order (or a list of lists, one
    per item). Returns overall + per blank results; never includes accepted answers
    in the returned payload unless ``include_expected`` is not requested here.
    """
    if not isinstance(block, dict):
        return {"correct": False, "score": 0, "total": 0, "items": []}
    items = block.get("items") if isinstance(block.get("items"), list) else []
    flat: List[Any]
    nested = isinstance(responses, list) and any(isinstance(r, list) for r in responses)
    flat = []
    results_items = []
    total = 0
    correct_count = 0
    flat_idx = 0
    for i, item in enumerate(items):
        blanks = cloze_blanks(item)
        item_results = []
        for j, (_raw, variants) in enumerate(blanks):
            if nested and isinstance(responses, list):
                chunk = responses[i] if i < len(responses) and isinstance(responses[i], list) else []
                raw = chunk[j] if j < len(chunk) else ""
            else:
                raw = responses[flat_idx] if isinstance(responses, list) and flat_idx < len(responses) else ""
            flat_idx += 1
            total += 1
            norm = normalize_answer_text(raw)
            ok = bool(norm) and any(normalize_answer_text(v) == norm for v in variants)
            if ok:
                correct_count += 1
            item_results.append({"blank_index": j, "correct": ok, "response": _clean(raw, 200), "empty": not bool(norm)})
        results_items.append({"item_index": i, "blanks": item_results, "correct": all(b["correct"] for b in item_results) if item_results else False})
    overall = bool(total > 0 and correct_count == total)
    return {"correct": overall, "score": correct_count, "total": total, "items": results_items,
            "reason": "Correct." if overall else ("Fill in every blank and try again." if correct_count == 0 and total else "Not quite. Check the highlighted blanks.")}


def grade_worked(block: Dict[str, Any], response: Any) -> Dict[str, Any]:
    """Grade the final answer of a worked-solution block (units + tolerance supported)."""
    if not isinstance(block, dict):
        return {"correct": False, "reason": "Practice block unavailable.", "normalized_input": ""}
    raw = _clean(response, 400)
    if not raw:
        return {"correct": False, "reason": "Enter your final answer first.", "normalized_input": ""}
    ans = block.get("answer") if isinstance(block.get("answer"), dict) else {}
    acc_raw = ans.get("accepted") or block.get("accepted") or []
    if isinstance(acc_raw, str):
        acc_raw = [acc_raw]
    elif not isinstance(acc_raw, (list, tuple)):
        acc_raw = []
    accepted = [str(a) for a in acc_raw if str(a).strip()]
    if accepted:
        norm = normalize_answer_text(raw)
        for cand in accepted:
            if normalize_answer_text(cand) == norm:
                return {"correct": True, "reason": "Correct.", "normalized_input": raw, "matched": "accepted"}
    spec = _numeric_spec({"numeric": ans})
    if spec is not None:
        res = _grade_numeric_response(raw, spec)
        res["normalized_input"] = raw
        if res.get("correct"):
            return res
        alg_spec = _find_algebra_spec(block)
        if alg_spec is not None:
            alg = _grade_algebra_response(raw, alg_spec)
            if alg.get("correct"):
                alg["normalized_input"] = alg.get("normalized_input") or raw
                alg["raw_input"] = raw
                return alg
        return res
    alg_spec = _find_algebra_spec(block)
    if alg_spec is not None:
        res = _grade_algebra_response(raw, alg_spec)
        res["normalized_input"] = res.get("normalized_input") or raw
        res["raw_input"] = raw
        return res
    # Fallback: accepted list only.
    return {"correct": False, "reason": "Not quite. Check your steps and try the final answer again.", "normalized_input": raw}


def grade_block(block: Dict[str, Any], response: Any) -> Dict[str, Any]:
    """Dispatch grading by practice block type."""
    if not isinstance(block, dict):
        return {"correct": False, "reason": "Practice block unavailable."}
    btype = str(block.get("type") or "").strip().lower()
    if btype == "cloze":
        return grade_cloze(block, response)
    if btype == "shortanswer":
        return grade_shortanswer(block, response)
    if btype == "worked":
        return grade_worked(block, response)
    return {"correct": False, "reason": "Unsupported practice block."}


def _parse_step_check(check: Any) -> Optional[Dict[str, Any]]:
    if isinstance(check, str):
        val = _clean(check, 120)
        return {"kind": "accepted", "accepted": [val], "case_sensitive": False} if val else None
    if not isinstance(check, dict):
        return None
    kind = str(check.get("kind") or "").strip().lower()
    raw_alg = check.get("algebra")
    if raw_alg is None and kind == "algebra":
        raw_alg = check
    if raw_alg is None and "variables" in check and "accepted" in check:
        raw_alg = check
    if raw_alg is not None:
        parsed_alg = _parse_algebra_spec(raw_alg)
        if parsed_alg is not None:
            return {"kind": "algebra", "algebra": parsed_alg}
        return None
    raw_acc = check.get("accepted")
    if raw_acc is None and "text" in check:
        raw_acc = check.get("text")
    if raw_acc is not None:
        if isinstance(raw_acc, (str, int, float)) and not isinstance(raw_acc, bool):
            raw_acc = [raw_acc]
        if not isinstance(raw_acc, (list, tuple)):
            return None
        accepted: List[str] = []
        for item in raw_acc[:6]:
            if isinstance(item, bool) or not isinstance(item, (str, int, float)):
                continue
            val = _clean(item, 120)
            if val and val.casefold() not in [a.casefold() for a in accepted]:
                accepted.append(val)
        if accepted:
            return {"kind": "accepted", "accepted": accepted, "case_sensitive": bool(check.get("case_sensitive"))}
        return None
    raw_num = check.get("numeric")
    if raw_num is None and any(k in check for k in ("value", "tolerance", "unit")):
        raw_num = check
    if isinstance(raw_num, dict):
        spec = _numeric_spec({"numeric": raw_num})
        if spec is not None:
            return {"kind": "numeric", "numeric": spec}
    return None


def grade_step(block: Dict[str, Any], step_index: Any, response: Any) -> Dict[str, Any]:
    """Grade one worked-solution step check. Never returns expected answers or final answer."""
    if not isinstance(block, dict):
        raise ValueError("invalid worked block")
    steps = block.get("steps")
    if not isinstance(steps, list):
        raise ValueError("invalid worked block")
    if isinstance(step_index, bool) or not isinstance(step_index, int):
        raise ValueError("step_index must be an integer")
    if step_index < 0 or step_index >= len(steps):
        raise ValueError("step_index is out of range")
    step = steps[step_index]
    if not isinstance(step, dict):
        raise ValueError("invalid worked step")
    parsed = _parse_step_check(step.get("check"))
    if parsed is None:
        raise ValueError("step has no check")
    if isinstance(response, bool) or not isinstance(response, (str, int, float)):
        raise ValueError("response must be a string")
    raw = _clean(response, 400)
    if not raw:
        return {"correct": False, "reason": "Enter an answer for this step first.", "step_index": step_index, "matched": ""}
    kind = parsed["kind"]
    if kind == "accepted":
        norm = normalize_answer_text(raw, case_sensitive=parsed.get("case_sensitive", False))
        for candidate in parsed["accepted"]:
            if normalize_answer_text(candidate, case_sensitive=parsed.get("case_sensitive", False)) == norm:
                return {"correct": True, "reason": "Correct.", "step_index": step_index, "matched": "accepted"}
        return {"correct": False, "reason": "Not quite. Check this step and try again.", "step_index": step_index, "matched": ""}
    if kind == "numeric":
        num = _grade_numeric_response(raw, parsed["numeric"])
        return {"correct": bool(num.get("correct")), "reason": str(num.get("reason") or ""),
                "step_index": step_index, "matched": "numeric" if num.get("correct") else ""}
    alg = _grade_algebra_response(raw, parsed["algebra"])
    return {"correct": bool(alg.get("correct")), "reason": str(alg.get("reason") or ""),
            "step_index": step_index, "matched": "algebra" if alg.get("correct") else ""}


def _sql_cell_equal(a: Any, b: Any, tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            fa = float(a); fb = float(b)
        except (TypeError, ValueError, OverflowError):
            return False
        if not (math.isfinite(fa) and math.isfinite(fb)):
            return False
        return abs(fa - fb) <= tol * max(1.0, abs(fa), abs(fb))
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        return False
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return a == b


def _sql_row_equal(row_a: List[Any], row_b: List[Any], tol: float) -> bool:
    if len(row_a) != len(row_b):
        return False
    return all(_sql_cell_equal(x, y, tol) for x, y in zip(row_a, row_b))


def _sql_rows_match(cand_rows: List[Any], ref_rows: List[Any], tol: float, ordered: bool) -> bool:
    if ordered:
        return all(isinstance(a, list) and isinstance(b, list) and _sql_row_equal(a, b, tol)
                   for a, b in zip(cand_rows, ref_rows))
    remaining = list(range(len(ref_rows)))
    for crow in cand_rows:
        if not isinstance(crow, list):
            return False
        matched_idx = None
        for idx in remaining:
            rrow = ref_rows[idx]
            if isinstance(rrow, list) and _sql_row_equal(crow, rrow, tol):
                matched_idx = idx
                break
        if matched_idx is None:
            return False
        remaining.remove(matched_idx)
    return not remaining


def grade_sql(block: Dict[str, Any], sql: Any, ref: Any) -> Dict[str, Any]:
    """Grade a SQL block candidate against its hidden reference spec."""
    def fail(reason: str, columns=None, rows=None, truncated=False):
        return {"correct": False, "reason": reason, "columns": columns or [], "rows": rows or [],
                "truncated": bool(truncated), "matched": ""}

    if not isinstance(ref, dict) or not isinstance(ref.get("reference_sql"), str) or not ref.get("reference_sql").strip():
        return fail("Reference query unavailable.")
    if not isinstance(sql, str) or not sql.strip():
        return fail("Write a SQL query first.")
    if len(sql) > sql_playground.MAX_SQL_CHARS:
        return fail("SQL query is too long.")
    dataset = str(ref.get("dataset") or (block.get("dataset") if isinstance(block, dict) else "") or "").strip().lower()
    if dataset not in sql_playground.DATASETS:
        return fail("Unknown dataset.")
    order_matters = bool(ref.get("order_matters", (block or {}).get("order_matters", False))) if isinstance(block, dict) else bool(ref.get("order_matters"))
    check_columns = bool(ref.get("check_columns", (block or {}).get("check_columns", False))) if isinstance(block, dict) else bool(ref.get("check_columns"))
    raw_tol = ref.get("float_tol", (block or {}).get("float_tol", 1e-6)) if isinstance(block, dict) else ref.get("float_tol", 1e-6)
    try:
        tol = float(raw_tol)
        if isinstance(raw_tol, bool) or not math.isfinite(tol):
            tol = 1e-6
    except (TypeError, ValueError):
        tol = 1e-6
    tol = max(0.0, min(tol, 1e-3))
    try:
        limit = int(ref.get("max_rows") or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 200))
    ref_sql = ref.get("reference_sql")
    try:
        reference = sql_playground.run_query(dataset, ref_sql, max_rows=limit, timeout_ms=800)
    except Exception:
        return fail("Reference query unavailable.")
    if not isinstance(reference, dict) or not reference.get("ok") or reference.get("truncated") or int(reference.get("row_count") or 0) > 200:
        return fail("Reference query unavailable.")
    try:
        candidate = sql_playground.run_query(dataset, sql.strip(), max_rows=limit, timeout_ms=800)
    except Exception as exc:
        reason = str(exc)[:240] if str(exc) else "SQL error."
        if ref_sql and ref_sql.strip() and ref_sql.strip() in reason:
            reason = "SQL error."
        return fail(reason)
    if not isinstance(candidate, dict) or not candidate.get("ok"):
        return fail("SQL error.")
    cand_cols = [str(c) for c in (candidate.get("columns") or [])][:100]
    cand_rows = candidate.get("rows") if isinstance(candidate.get("rows"), list) else []
    cand_trunc = bool(candidate.get("truncated"))
    ref_cols = [str(c) for c in (reference.get("columns") or [])][:100]
    ref_rows = reference.get("rows") if isinstance(reference.get("rows"), list) else []
    if len(cand_cols) != len(ref_cols):
        return fail("Not quite. Check the columns your query returns.", cand_cols, cand_rows, cand_trunc)
    if check_columns and [c.strip().casefold() for c in cand_cols] != [c.strip().casefold() for c in ref_cols]:
        return fail("Not quite. Check the column names your query returns.", cand_cols, cand_rows, cand_trunc)
    if cand_trunc != bool(reference.get("truncated")):
        return fail("Your query returned too many rows. Narrow it down and try again.", cand_cols, cand_rows, cand_trunc)
    if len(cand_rows) != len(ref_rows):
        return fail("Not quite. Check which rows your query returns.", cand_cols, cand_rows, cand_trunc)
    if not _sql_rows_match(cand_rows, ref_rows, tol, order_matters):
        reason = "Not quite. Check the row order." if order_matters else "Not quite. The rows do not match yet."
        return fail(reason, cand_cols, cand_rows, cand_trunc)
    return {"correct": True, "reason": "Correct.", "columns": cand_cols, "rows": cand_rows,
            "truncated": cand_trunc, "matched": "sql"}


def public_progress(block: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """Build a stored practice-state snapshot safe to show after an attempt."""
    btype = str((block or {}).get("type") or "").strip().lower()
    state = {"type": btype, "correct": bool(result.get("correct")), "checked": True}
    if btype == "cloze":
        state["score"] = int(result.get("score") or 0)
        state["total"] = int(result.get("total") or 0)
        state["blanks"] = [
            [{"correct": bool(b.get("correct")), "response": _clean(b.get("response"), 120)} for b in it.get("blanks", [])]
            for it in (result.get("items") or [])
        ]
    elif btype == "sql":
        state["response"] = _clean(result.get("raw_input") or result.get("response") or "", 4000)
        state["reason"] = _clean(result.get("reason") or "", 160)
        cols = result.get("columns") if isinstance(result.get("columns"), list) else []
        rows = result.get("rows") if isinstance(result.get("rows"), list) else []
        state["columns"] = [_clean(c, 120) for c in cols[:100]]
        state["rows"] = [
            [None if cell is None else _clean(cell, 200) for cell in row[:100]]
            for row in rows[:100] if isinstance(row, list)
        ]
        state["truncated"] = bool(result.get("truncated"))
        if result.get("matched"):
            state["matched"] = _clean(result.get("matched"), 20)
    else:
        state["response"] = _clean(result.get("raw_input") or result.get("normalized_input") or "", 200)
        state["reason"] = _clean(result.get("reason") or "", 160)
    return state


def public_step_progress(block: Dict[str, Any], step_index: int, response: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    """Build one safe per-step worked-solution state entry."""
    state = {
        "type": "worked",
        "step_index": int(step_index),
        "checked": True,
        "correct": bool(result.get("correct")),
        "response": _clean(response, 400),
        "reason": _clean(result.get("reason") or "", 160),
    }
    if result.get("matched"):
        state["matched"] = _clean(result.get("matched"), 20)
    return state
