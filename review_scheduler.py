#!/usr/bin/env python3
"""Deterministic, stdlib-only spaced-repetition scheduler for Zivo review items.

Pure functions: no I/O, no dependency on the Postgres layer, and no clock access
beyond the optional ``now`` argument.  ``history_db`` persists the state dict
returned by ``schedule``; the UI uses ``item_status`` and ``format_interval``
for labels and prompt context.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Optional

GRADES = ("again", "hard", "good", "easy")
AGAIN_DELAY_MINUTES = 10
MIN_EASE = 1.3
MAX_EASE = 2.8
MAX_INTERVAL_DAYS = 3650
DEFAULT_EASE = 2.5
LEECH_THRESHOLD = 4
LEECH_STEP2_MINUTES = 10
LEECH_RESET_DAYS = 1.0

_ONE = Decimal("1")
_CENT = Decimal("0.01")
_HARD_FACTOR = Decimal("1.2")
_EASY_FACTOR = Decimal("1.3")
_AGAIN_EASE_STEP = Decimal("0.2")
_HARD_EASE_STEP = Decimal("0.15")
_EASY_EASE_STEP = Decimal("0.15")


def _as_utc(value: datetime) -> datetime:
    """Treat naive datetimes as UTC and convert aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(_ONE, rounding=ROUND_HALF_UP))


def _number(state: Optional[Mapping[str, Any]], key: str, default: float) -> Decimal:
    value = (state or {}).get(key, default)
    if value is None:
        value = default
    return Decimal(str(float(value)))


def schedule(state: Optional[Mapping[str, Any]], grade: str,
             now: Optional[datetime] = None,
             deadline_at: Optional[datetime] = None) -> dict:
    """Compute the next review state for an item after ``grade`` at ``now``.

    ``state`` may hold optional interval_days, ease, reps, lapses, and streak.
    Returns a fresh dict with interval_days, ease, reps, lapses, streak, due_at,
    last_grade, and last_reviewed_at (both datetimes timezone-aware UTC).
    """
    if grade not in GRADES:
        raise ValueError(f"grade must be one of {GRADES}, got {grade!r}")
    state = state or {}
    reviewed_at = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    prev = _number(state, "interval_days", 0.0)
    ease = _number(state, "ease", DEFAULT_EASE).quantize(_CENT, rounding=ROUND_HALF_UP)
    ease = min(Decimal(str(MAX_EASE)), max(Decimal(str(MIN_EASE)), ease))
    reps = int(state.get("reps") or 0)
    lapses = int(state.get("lapses") or 0)
    streak = int(state.get("streak") or 0)
    min_ease = Decimal(str(MIN_EASE))
    max_ease = Decimal(str(MAX_EASE))

    if grade == "again":
        ease = max(min_ease, ease - _AGAIN_EASE_STEP)
        interval = Decimal("0")
        lapses += 1
        streak = 0
    elif grade == "hard":
        ease = max(min_ease, ease - _HARD_EASE_STEP)
        if reps == 0 or prev < 1:
            interval = _ONE
        else:
            interval = max(_ONE, Decimal(_round_half_up(prev * _HARD_FACTOR)))
        streak = 0
    elif grade == "good":
        if reps == 0 or prev < 1:
            interval = _ONE
        elif prev < 3:
            interval = Decimal("3")
        else:
            interval = max(prev + _ONE, Decimal(_round_half_up(prev * ease)))
        streak += 1
    else:  # easy
        ease = min(max_ease, ease + _EASY_EASE_STEP)
        if reps == 0 or prev < 1:
            interval = Decimal("3")
        else:
            interval = max(prev + _ONE, Decimal(_round_half_up(prev * ease * _EASY_FACTOR)))
        streak += 1

    ease = ease.quantize(_CENT, rounding=ROUND_HALF_UP)
    interval = min(max(interval, Decimal("0")), Decimal(str(MAX_INTERVAL_DAYS)))
    interval = interval.quantize(_CENT, rounding=ROUND_HALF_UP)
    days = float(interval)
    if deadline_at is not None and grade != "again" and days > 1.0:
        try:
            deadline_utc = _as_utc(deadline_at)
            remaining_days = (deadline_utc - reviewed_at).total_seconds() / 86400.0
            if 0.5 < remaining_days <= 60.0:
                # Conservative pre-exam compression: half the remaining days, never
                # below one day, and never extending an interval.
                cap = max(1.0, round(remaining_days * 0.5, 2))
                if days > cap:
                    interval = Decimal(str(cap)).quantize(_CENT, rounding=ROUND_HALF_UP)
                    days = float(interval)
        except Exception:
            pass
    delay = (timedelta(minutes=AGAIN_DELAY_MINUTES) if grade == "again"
             else timedelta(days=days))
    return {
        "interval_days": days,
        "ease": float(ease),
        "reps": reps + 1,
        "lapses": lapses,
        "streak": streak,
        "due_at": reviewed_at + delay,
        "last_grade": grade,
        "last_reviewed_at": reviewed_at,
    }


def is_leech(state: Optional[Mapping[str, Any]]) -> bool:
    """True when an item is in leech / re-teach mode.

    An explicit ``leech`` flag wins so a rescued item can clear the flag while its
    historical lapse count stays in place. Scheduler state without the flag treats
    four lapses as a leech.
    """
    if not isinstance(state, Mapping):
        return False
    try:
        if int(state.get("relearn_step") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    if "leech" in state and state.get("leech") is not None:
        return bool(state.get("leech"))
    try:
        lapses = int(state.get("lapses") or 0)
    except (TypeError, ValueError):
        lapses = 0
    return lapses >= LEECH_THRESHOLD


def apply_rescue(state: Optional[Mapping[str, Any]], scheduled: Mapping[str, Any],
                 grade: str, now: Optional[datetime] = None) -> dict:
    """Apply leech detection and two-step re-teach to a scheduled review state.

    ``scheduled`` is the output of ``schedule(state, grade, now)``. Returns a new
    dict with all scheduled keys plus ``leech`` and ``relearn_step``. On the fourth
    lapse the item becomes a leech at re-teach step 1 and is due now. A pass moves
    step 1 to step 2 due in 10 minutes; a second pass clears the leech flag and
    returns to the normal one-day interval. Hard or again keeps step 1 due now.
    """
    if grade not in GRADES:
        raise ValueError(f"grade must be one of {GRADES}, got {grade!r}")
    prev = state if isinstance(state, Mapping) else {}
    out = dict(scheduled or {})
    if now is not None:
        reviewed_at = _as_utc(now)
    else:
        stamped = out.get("last_reviewed_at")
        reviewed_at = _as_utc(stamped) if isinstance(stamped, datetime) else datetime.now(timezone.utc)
    try:
        prev_step = int(prev.get("relearn_step") or 0)
    except (TypeError, ValueError):
        prev_step = 0
    active = prev_step > 0 or bool(prev.get("leech"))
    if active and prev_step <= 0:
        prev_step = 1
    try:
        lapses_after = int(out.get("lapses") or 0)
    except (TypeError, ValueError):
        lapses_after = 0

    if active:
        if grade in ("again", "hard"):
            out["leech"] = True
            out["relearn_step"] = 1
            out["due_at"] = reviewed_at
            out["interval_days"] = 0.0
        elif prev_step <= 1:
            out["leech"] = True
            out["relearn_step"] = 2
            out["due_at"] = reviewed_at + timedelta(minutes=LEECH_STEP2_MINUTES)
            out["interval_days"] = 0.0
        else:
            out["leech"] = False
            out["relearn_step"] = 0
            out["due_at"] = reviewed_at + timedelta(days=LEECH_RESET_DAYS)
            out["interval_days"] = float(LEECH_RESET_DAYS)
    else:
        if grade == "again" and lapses_after >= LEECH_THRESHOLD:
            out["leech"] = True
            out["relearn_step"] = 1
            out["due_at"] = reviewed_at
            out["interval_days"] = 0.0
        else:
            out["leech"] = False
            out["relearn_step"] = 0
    return out


def item_status(state: Optional[Mapping[str, Any]]) -> str:
    """Bucket an item for UI lists: new, learning, familiar, or mastered."""
    state = state or {}
    reps = state.get("reps") or 0
    interval = float(state.get("interval_days") or 0)
    if reps <= 0 and not state.get("last_reviewed_at"):
        return "new"
    if interval >= 21:
        return "mastered"
    if interval >= 7:
        return "familiar"
    return "learning"


def is_due(due_at: Optional[datetime], now: Optional[datetime] = None) -> bool:
    """True when ``due_at`` is at or before ``now``; None (new item) is due."""
    if due_at is None:
        return True
    current = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    return _as_utc(due_at) <= current


def quiz_grade(selected: Any, answer: Any) -> str:
    """Map a multiple-choice selection (int 0..3) to a review grade."""
    for name, value in (("selected", selected), ("answer", answer)):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3:
            raise ValueError(f"{name} must be an int in 0..3, got {value!r}")
    return "good" if selected == answer else "again"


def format_interval(interval_days: Optional[float]) -> str:
    """Human-readable review interval for UI labels and prompt context."""
    days = float(interval_days or 0)
    if days <= 0:
        return f"{AGAIN_DELAY_MINUTES} min"
    if days == 1:
        return "1 day"
    return f"{days:g} days"
