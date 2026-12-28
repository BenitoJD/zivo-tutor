#!/usr/bin/env python3
"""Domain-agnostic spoiler-safe projection and grading for verification cards."""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional, Set

import learning_blocks as lb
from verification_core.plugin import get_plugin

_VERDICT_ALIASES = {
    "sound": "sound",
    "right": "sound",
    "ok": "sound",
    "valid": "sound",
    "supported": "sound",
    "flawed": "flawed",
    "buggy": "flawed",
    "wrong": "flawed",
    "invalid": "flawed",
    "unsupported": "flawed",
}


def canonical_verdict(raw: Any) -> str:
    return _VERDICT_ALIASES.get(str(raw or "").strip().lower(), "")


def card_fingerprint(card: Dict[str, Any]) -> str:
    body = {
        "domain": str(card.get("domain") or ""),
        "title": str(card.get("title") or ""),
        "prompt": str(card.get("prompt") or ""),
        "units": list(card.get("units") or []),
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()[:24]


def project_card(card: Dict[str, Any], state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return a learner-safe view of a verification card before/after solve."""
    st = state if isinstance(state, dict) else {}
    stage = str(st.get("stage") or "")
    status = str(st.get("status") or "")
    pub: Dict[str, Any] = {
        "domain": str(card.get("domain") or ""),
        "task": str(card.get("task") or "check"),
        "difficulty": str(card.get("difficulty") or "core"),
        "title": str(card.get("title") or ""),
        "prompt": str(card.get("prompt") or ""),
        "source_context": copy.deepcopy(card.get("source_context")) if card.get("source_context") is not None else None,
        "units": copy.deepcopy(card.get("units") or []),
        "hint": str(card.get("hint") or ""),
        "fp": str(card.get("fp") or card_fingerprint(card)),
        "check_meta": copy.deepcopy(card.get("check_meta") or {}),
    }
    if stage == "done" and status in ("solved", "revealed"):
        pub["verdict"] = canonical_verdict(card.get("verdict"))
        pub["target_units"] = list(card.get("target_units") or [])
        pub["explanation"] = str(card.get("explanation") or "")
        pub["key_points"] = list(card.get("key_points") or [])
        pub["defect_family"] = str(card.get("defect_family") or "none")
        pub["repair_canonical"] = str(card.get("repair_canonical") or "")
    return pub


def _normalize_units(raw: Any) -> Set[int]:
    if raw is None:
        return set()
    if isinstance(raw, (int,)) and not isinstance(raw, bool):
        return {int(raw)} if int(raw) > 0 else set()
    if not isinstance(raw, Iterable) or isinstance(raw, (str, bytes, dict)):
        return set()
    out: Set[int] = set()
    for item in raw:
        if isinstance(item, bool):
            continue
        try:
            n = int(item)
            if n > 0:
                out.add(n)
        except (TypeError, ValueError):
            continue
    return out


def evaluate_card(
    card: Dict[str, Any],
    *,
    prev_state: Optional[Dict[str, Any]] = None,
    action: str = "check",
    verdict_choice: Any = "",
    marked_units: Any = None,
    explanation: str = "",
    confidence: str = "",
    repair_input: str = "",
) -> Dict[str, Any]:
    """Deterministically grade a domain-agnostic verification attempt."""
    act = str(action or "check").strip().lower()
    if act not in ("check", "repair", "reveal"):
        raise ValueError("action must be check, repair, or reveal")

    state = dict(prev_state) if isinstance(prev_state, dict) else {}
    if state.get("stage") == "done" and state.get("status") in ("solved", "revealed"):
        return state

    expected = canonical_verdict(card.get("verdict"))
    if expected not in ("sound", "flawed"):
        raise ValueError("card has invalid verdict")

    conf = str(confidence or "").strip().lower()
    if conf in ("sure", "unsure", "guess"):
        state["confidence"] = conf
    elif conf == "mostly":
        state["confidence"] = "unsure"

    if act == "reveal":
        state["status"] = "revealed"
        state["reason"] = "revealed"
        state["stage"] = "done"
        return state

    if act == "repair":
        plugin = get_plugin(str(card.get("domain") or ""))
        if plugin is None:
            raise ValueError("unknown verification domain")
        ok, reason = plugin.match_repair(card, str(repair_input or ""))
        state["repair_attempts"] = int(state.get("repair_attempts") or 0) + 1
        state["repair_ok"] = bool(ok)
        state["repair_reason"] = reason
        if ok:
            state["stage"] = "done"
        return state

    # act == 'check'
    vc = canonical_verdict(verdict_choice)
    if vc not in ("sound", "flawed"):
        raise ValueError("verdict_choice must be sound or flawed")
    marked = _normalize_units(marked_units)
    targets = _normalize_units(card.get("target_units"))
    key_points = [str(p).strip() for p in (card.get("key_points") or []) if str(p).strip()]
    gate = lb.explain_coverage(str(explanation or ""), key_points) if key_points else {
        "pass": len(str(explanation or "").strip().split()) >= 3,
        "hits": 0,
        "total": 0,
    }
    state["attempts"] = int(state.get("attempts") or 0) + 1
    state["verdict_choice"] = vc
    state["marked_units"] = sorted(marked)
    state["explanation"] = str(explanation or "").strip()[:1000]
    state["reason_gate"] = gate

    if vc != expected:
        status = "wrong"
        reason = "false_alarm" if expected == "sound" else "missed_flaw"
    elif expected == "sound":
        if marked:
            status, reason = "wrong", "false_alarm"
        elif not gate.get("pass"):
            status, reason = "wrong", "missing_reason"
        else:
            status, reason = "solved", "exact"
    else:
        if marked != targets:
            if marked < targets:
                status, reason = "wrong", "missing"
            elif marked > targets and targets.issubset(marked):
                status, reason = "wrong", "extra"
            elif marked & targets:
                status, reason = "wrong", "partial"
            else:
                status, reason = "wrong", "wrong_unit"
        elif not gate.get("pass"):
            status, reason = "wrong", "missing_reason"
        else:
            status, reason = "solved", "exact"

    state["status"] = status
    state["reason"] = reason
    if status == "solved":
        state["first_try"] = bool(state["attempts"] == 1)
        if str(card.get("task") or "check") == "repair" and card.get("repair_canonical"):
            state["stage"] = "repair"
        else:
            state["stage"] = "done"
    else:
        state["stage"] = "judge"
    return state
