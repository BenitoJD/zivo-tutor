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


def _card_options(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize authored option cards. Rationales stay attached for server grading only."""
    raw = card.get("options") if isinstance(card, dict) else None
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for opt in raw:
        if not isinstance(opt, dict):
            continue
        oid = str(opt.get("id") or "").strip().upper()
        text = str(opt.get("text") or "").strip()
        if not oid or not text or oid in seen:
            continue
        seen.add(oid)
        entry: Dict[str, Any] = {"id": oid, "text": text}
        if opt.get("mono") is True:
            entry["mono"] = True
        why = str(opt.get("why") or "").strip()
        if why:
            entry["why"] = why
        out.append(entry)
    return out


def has_options(card: Dict[str, Any]) -> bool:
    return bool(_card_options(card))


def _card_answer(card: Dict[str, Any], options: List[Dict[str, Any]]) -> str:
    ans = str(card.get("answer") or "").strip().upper()
    ids = {o["id"] for o in options}
    return ans if ans in ids else ""


def card_fingerprint(card: Dict[str, Any]) -> str:
    options = _card_options(card)
    body: Dict[str, Any] = {
        "domain": str(card.get("domain") or ""),
        "title": str(card.get("title") or ""),
        "prompt": str(card.get("prompt") or ""),
        "units": list(card.get("units") or []),
    }
    if card.get("question_type"):
        body["question_type"] = str(card.get("question_type") or "")
    if card.get("question"):
        body["question"] = str(card.get("question") or "")
    if options:
        body["options"] = [{"id": o["id"], "text": o["text"]} for o in options]
        body["answer"] = _card_answer(card, options)
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()[:24]


def _public_option(opt: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": opt["id"], "text": opt["text"]}
    if opt.get("mono") is True:
        out["mono"] = True
    return out


def project_card(card: Dict[str, Any], state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return a learner-safe view of a verification card before/after solve.

    Option cards never expose the correct id, option rationales, checks or the
    reference explanation before the stage is solved or revealed. After a wrong
    attempt only the chosen option's misconception feedback is returned.
    """
    st = state if isinstance(state, dict) else {}
    stage = str(st.get("stage") or "")
    status = str(st.get("status") or "")
    options = _card_options(card)
    done = stage == "done" and status in ("solved", "revealed")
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
    if card.get("code"):
        pub["code"] = str(card.get("code") or "")
    if card.get("question_type"):
        pub["question_type"] = str(card.get("question_type") or "")
    if card.get("question"):
        pub["question"] = str(card.get("question") or "")
    if options:
        answer = _card_answer(card, options)
        attempted = [str(x).strip().upper() for x in (st.get("option_choices") or []) if str(x).strip()]
        pub["attempted"] = attempted[-8:]
        if done:
            pub["options"] = [
                {**_public_option(o), "why": str(o.get("why") or ""), "correct": o["id"] == answer}
                for o in options
            ]
            pub["answer"] = answer
        else:
            pub["options"] = [_public_option(o) for o in options]
            last = str(st.get("option_choice") or "").strip().upper()
            if last and st.get("option_correct") is False:
                chosen = next((o for o in options if o["id"] == last), None)
                if chosen:
                    pub["feedback"] = {"choice": last, "why": str(chosen.get("why") or "")}
        if st.get("reported") is True:
            pub["reported"] = True
    if done:
        pub["verdict"] = canonical_verdict(card.get("verdict"))
        pub["target_units"] = list(card.get("target_units") or [])
        pub["explanation"] = str(card.get("explanation") or "")
        pub["key_points"] = list(card.get("key_points") or [])
        pub["defect_family"] = str(card.get("defect_family") or "none")
        pub["repair_canonical"] = str(card.get("repair_canonical") or "")
        if card.get("checks"):
            pub["checks"] = copy.deepcopy(card.get("checks") or [])
    return pub


def _evaluate_option_card(card: Dict[str, Any], options: List[Dict[str, Any]], state: Dict[str, Any],
                          action: str, option_choice: Any, confidence: str) -> Dict[str, Any]:
    if action not in ("check", "reveal"):
        raise ValueError("option cards support check or reveal")
    conf = str(confidence or "").strip().lower()
    if conf in ("sure", "unsure", "guess"):
        state["confidence"] = conf
    elif conf == "mostly":
        state["confidence"] = "unsure"
    if action == "reveal":
        state["attempts"] = int(state.get("attempts") or 0)
        state["status"] = "revealed"
        state["reason"] = "revealed"
        state["stage"] = "done"
        state["first_try"] = False
        return state
    answer = _card_answer(card, options)
    if not answer:
        raise ValueError("card has invalid answer")
    choice = str(option_choice or "").strip().upper()
    if not choice:
        raise ValueError("option_choice is required for option cards")
    if choice not in {o["id"] for o in options}:
        raise ValueError("option_choice must be one of " + ", ".join(o["id"] for o in options))
    attempts = int(state.get("attempts") or 0) + 1
    choices = [str(x).strip().upper() for x in (state.get("option_choices") or []) if str(x).strip()]
    choices.append(choice)
    state["attempts"] = attempts
    state["option_choices"] = choices[-8:]
    state["option_choice"] = choice
    state["option_correct"] = choice == answer
    if choice == answer:
        state["status"] = "solved"
        state["reason"] = "exact"
        state["stage"] = "done"
        state["first_try"] = attempts == 1
    else:
        # One neutral reason for every wrong option: the distinction between a
        # sound-card false alarm and a flawed-card miss is only recorded in
        # server progress, never returned to the learner before unlock.
        state["status"] = "wrong"
        state["reason"] = "wrong_option"
        state["stage"] = "judge"
        state["first_try"] = False
    return state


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
    option_choice: Any = "",
) -> Dict[str, Any]:
    """Deterministically grade a domain-agnostic verification attempt."""
    act = str(action or "check").strip().lower()
    if act not in ("check", "repair", "reveal"):
        raise ValueError("action must be check, repair, or reveal")

    state = dict(prev_state) if isinstance(prev_state, dict) else {}
    if state.get("stage") == "done" and state.get("status") in ("solved", "revealed"):
        return state

    options = _card_options(card)
    if options:
        return _evaluate_option_card(card, options, state, act, option_choice, confidence)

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
