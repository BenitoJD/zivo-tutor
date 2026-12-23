#!/usr/bin/env python3
"""Pure deterministic review forecast and estimated-retention helpers.

No database access and no hidden clock: callers pass item rows and ``now``. Used by
``ledger_db.forecast`` and the review insights endpoint. Buckets use UTC dates to
match the timestamptz values stored in ``review_items.due_at``.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional

LN2 = math.log(2.0)


def _as_utc(value: Any) -> Optional[datetime]:
    """Normalize a datetime/date/ISO string to an aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    return None


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return out


def _item_leech(item: Mapping[str, Any]) -> bool:
    if item.get("leech") is True:
        return True
    try:
        if int(item.get("relearn_step") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    try:
        if item.get("leech") is None and int(item.get("lapses") or 0) >= 4:
            return True
    except (TypeError, ValueError):
        pass
    return False


def retention_probability(elapsed_days: Any, interval_days: Any) -> float:
    """Estimated recall probability R = exp(-ln2 * elapsed / max(0.5, interval))."""
    elapsed = max(0.0, _as_float(elapsed_days, 0.0))
    interval = max(0.5, _as_float(interval_days, 0.0))
    value = math.exp(-LN2 * elapsed / interval)
    return max(0.0, min(1.0, value))


def estimate_retention(items: Iterable[Mapping[str, Any]], now: Optional[datetime] = None) -> Dict[str, Any]:
    """Average estimated recall over reviewed items at ``now``.

    Items without ``last_reviewed_at`` are ignored. Returns a 0..1 estimate (or
    None when there are no reviewed items), its percent rounded to one decimal,
    and the reviewed item count.
    """
    when = _as_utc(now) or datetime.now(timezone.utc)
    probs: List[float] = []
    for item in items or []:
        if not isinstance(item, Mapping):
            continue
        reviewed = _as_utc(item.get("last_reviewed_at"))
        if reviewed is None:
            continue
        elapsed = max(0.0, (when - reviewed).total_seconds() / 86400.0)
        interval = item.get("interval_days")
        probs.append(retention_probability(elapsed, interval))
    if not probs:
        return {"estimated_retention": None, "estimated_retention_percent": None, "reviewed_items": 0}
    avg = sum(probs) / len(probs)
    return {
        "estimated_retention": round(avg, 4),
        "estimated_retention_percent": round(avg * 100.0, 1),
        "reviewed_items": len(probs),
    }


def build_due_buckets(items: Iterable[Mapping[str, Any]], days: int = 14,
                      now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Group items into day buckets. Day 0 includes overdue and today (UTC dates)."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 1 or days > 60:
        raise ValueError("days must be an integer from 1 to 60")
    when = _as_utc(now) or datetime.now(timezone.utc)
    today = when.date()
    buckets: List[Dict[str, Any]] = []
    for offset in range(days):
        day_date = today + timedelta(days=offset)
        buckets.append({
            "day": offset,
            "date": day_date.isoformat(),
            "label": "Today" if offset == 0 else day_date.strftime("%a"),
            "due": 0,
            "overdue": 0,
            "leech": 0,
            "new": 0,
        })
    for item in items or []:
        if not isinstance(item, Mapping):
            continue
        due_at = _as_utc(item.get("due_at"))
        if due_at is None:
            offset = 0
            overdue = False
        else:
            due_date = due_at.date()
            if due_date <= today:
                offset = 0
                overdue = due_date < today
            else:
                offset = (due_date - today).days
                overdue = False
        if offset < 0 or offset >= days:
            continue
        bucket = buckets[offset]
        bucket["due"] += 1
        if offset == 0 and overdue:
            bucket["overdue"] += 1
        if _item_leech(item):
            bucket["leech"] += 1
        try:
            if int(item.get("reps") or 0) == 0:
                bucket["new"] += 1
        except (TypeError, ValueError):
            pass
    return buckets


def build_forecast(items: Iterable[Mapping[str, Any]], days: int = 14,
                   now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return the full read-only forecast payload with estimated retention."""
    rows = [dict(r) for r in (items or []) if isinstance(r, Mapping)]
    when = _as_utc(now) or datetime.now(timezone.utc)
    buckets = build_due_buckets(rows, days=days, now=when)
    retention = estimate_retention(rows, now=when)
    leech_total = sum(1 for r in rows if _item_leech(r))
    return {
        "days": days,
        "generated_at": when.isoformat(),
        "today": when.date().isoformat(),
        "buckets": buckets,
        "total_due": sum(b["due"] for b in buckets),
        "leech_due": sum(b["leech"] for b in buckets),
        "leech_total": leech_total,
        "estimated_retention": retention["estimated_retention"],
        "estimated_retention_percent": retention["estimated_retention_percent"],
        "reviewed_items": retention["reviewed_items"],
        "estimated": True,
        "note": "Estimated from past review intervals. Schedules are not changed.",
    }
