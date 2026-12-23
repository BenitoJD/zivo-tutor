#!/usr/bin/env python3
"""Pure deterministic habit helpers: Today's Three picks, gentle streak with repair,
study-rhythm heatmap and adaptive schedule suggestion.

No LLM calls, no timers and no pressure: every output is derived from local
timestamps and learning state, and wording avoids scores or shaming.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

CURIOSITY_PROMPTS = (
    "Ask Zivo to explain one idea from yesterday in a completely different way.",
    "Pick something you memorized recently and try to teach it back in two sentences.",
    "Ask Zivo how two topics you studied this week are connected.",
    "Choose one everyday example and ask Zivo why it works the way it does.",
    "Find one word from your notes you could not explain simply, and ask about it.",
    "Ask Zivo for one small 'what if' question based on something you learned today.",
    "Recall one mistake you made recently and explain the right idea out loud.",
    "Ask Zivo to compare two things you have been learning lately.",
    "Sketch from memory a process you studied this week, then ask Zivo to check it.",
    "Ask Zivo for one surprising fact that connects to your current goal.",
)

RHYTHM_MIN_SAMPLES = 8
DEFAULT_DIGEST_HOUR = 8
DEFAULT_DIGEST_MINUTE = 30
DEFAULT_PLAN_START_HOUR = 18


def _parse_iso_day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    raise ValueError("expected an ISO date")


def _text(value: Any, limit: int = 240) -> str:
    s = re.sub(r"[\u2012\u2013\u2014\u2015]", "-", str(value or ""))
    return re.sub(r"\s+", " ", s).strip()[:limit]


def today_three(day_iso: Any, *, due_now: int = 0, loose_ends: Optional[Iterable[Dict[str, Any]]] = None,
                topics: Optional[Iterable[Dict[str, Any]]] = None, repick: int = 0) -> List[Dict[str, Any]]:
    """Deterministic daily trio: review sprint, weak-topic check, curiosity prompt.

    Missing data falls back to calm general picks so the card always has three
    tickable items. repick rotates weak-topic and curiosity choices.
    """
    try:
        d = _parse_iso_day(day_iso)
    except Exception:
        d = date.today()
    try:
        due = max(0, int(due_now or 0))
    except (TypeError, ValueError):
        due = 0
    try:
        shift = max(0, int(repick or 0))
    except (TypeError, ValueError):
        shift = 0
    loose_list = [x for x in (loose_ends or []) if isinstance(x, dict)]
    weak: List[Dict[str, Any]] = []
    for t in (topics or []):
        if not isinstance(t, dict):
            continue
        name = _text(t.get("topic"), 80)
        if not name or name.lower() in ("general", "all topics"):
            continue
        acc = t.get("quiz_accuracy")
        if acc is None:
            acc = t.get("accuracy")
        try:
            acc_val = float(acc) if acc is not None else None
        except (TypeError, ValueError):
            acc_val = None
        attempts = 0
        for key in ("quiz_attempts", "attempts", "total"):
            try:
                attempts = max(attempts, int(t.get(key) or 0))
            except (TypeError, ValueError):
                pass
        if acc_val is None or attempts <= 0:
            continue
        weak.append({"topic": name, "accuracy": round(acc_val, 1), "attempts": attempts})
    weak.sort(key=lambda x: (x["accuracy"], -x["attempts"], x["topic"]))
    picks: List[Dict[str, Any]] = []
    # 1. Review sprint (or a calm warm-up when nothing is due).
    if due > 0:
        picks.append({
            "key": "review", "kind": "review", "title": "Quick review sprint",
            "detail": "%d due item%s in your review queue. A short mixed set keeps them fresh." % (
                due, "" if due == 1 else "s"),
            "action": {"type": "review"}, "minutes": 10,
        })
    else:
        picks.append({
            "key": "warmup", "kind": "recall", "title": "Two-minute warm-up",
            "detail": "Ask Zivo for one small warm-up question on something you studied recently.",
            "action": {"type": "ask", "prompt": "Give me one short warm-up question on something I studied recently."},
            "minutes": 2,
        })
    # 2. Weak-topic check, else a loose end, else a general quick check.
    used_loose = None
    if weak:
        chosen = weak[shift % len(weak)]
        acc_txt = (" You are around %s%% on this so far." % str(chosen["accuracy"]).rstrip("0").rstrip(".")) if chosen["accuracy"] is not None else ""
        picks.append({
            "key": "weak:%s" % chosen["topic"], "kind": "weak_check",
            "title": "Check a wobbly topic: %s" % chosen["topic"],
            "detail": "One quick check will show what stuck.%s" % acc_txt,
            "action": {"type": "ask", "prompt": "Give me one quick check on %s." % chosen["topic"]},
            "minutes": 3,
        })
    elif loose_list:
        used_loose = loose_list[shift % len(loose_list)]
        preview = _text(used_loose.get("prompt_preview") or "An unfinished item from an earlier chat", 120)
        picks.append({
            "key": "tidy:%s:%s" % (used_loose.get("session_id") or "", used_loose.get("message_id") or ""),
            "kind": "tidy", "title": "Tidy one loose end",
            "detail": preview,
            "action": {"type": "open_chat", "session_id": used_loose.get("session_id"),
                       "message_id": used_loose.get("message_id")},
            "minutes": 4,
        })
    else:
        picks.append({
            "key": "weak:next", "kind": "weak_check", "title": "Try one quick check",
            "detail": "Pick anything you have studied and try one quick check to keep it fresh.",
            "action": {"type": "ask", "prompt": "Give me one quick check on something I studied recently."},
            "minutes": 3,
        })
    # 3. Curiosity prompt, rotated deterministically by date and repick count.
    c_idx = (d.toordinal() + shift) % len(CURIOSITY_PROMPTS)
    curiosity = CURIOSITY_PROMPTS[c_idx]
    picks.append({
        "key": "curiosity:%d" % c_idx, "kind": "curiosity", "title": "Curiosity prompt",
        "detail": curiosity,
        "action": {"type": "ask", "prompt": curiosity},
        "minutes": 3,
    })
    for p in picks:
        p["done"] = False
    return picks


def compute_streak(active_dates: Iterable[Any], today: Any) -> Dict[str, Any]:
    """Gentle showing-up streak with one repair bridge inside a run.

    Active days are counted from local dates. A single missed day is bridged once
    by the next active day so the streak never collapses over one gap; the badge is
    quiet metadata with wording that never calls a gap broken.
    """
    try:
        today_d = _parse_iso_day(today)
    except Exception:
        today_d = date.today()
    aset = set()
    for raw in active_dates or []:
        try:
            d = _parse_iso_day(raw)
        except Exception:
            continue
        if d <= today_d:
            aset.add(d)
    if not aset:
        return {"current": 0, "best": 0, "active_today": False, "repaired_days": [],
                "repair_available": True, "total_active_days": 0, "last_active_date": None}
    sorted_days = sorted(aset)
    active_today = today_d in aset
    yesterday = today_d - timedelta(days=1)
    if active_today:
        anchor = today_d
    elif yesterday in aset:
        anchor = yesterday
    else:
        anchor = None
    current = 0
    repaired: List[str] = []
    repair_used = False
    if anchor is not None:
        earliest = sorted_days[0]
        cur = anchor
        while cur >= earliest:
            if cur in aset:
                current += 1
            elif not repair_used and (cur - timedelta(days=1)) in aset:
                repair_used = True
                repaired.append(cur.isoformat())
                current += 1
            else:
                break
            cur -= timedelta(days=1)
    # Best run across all history, allowing one single-day bridge per run.
    best = 0
    run = 0
    gap_used = False
    prev = None
    for d in sorted_days:
        if prev is None:
            run = 1
            gap_used = False
        else:
            delta = (d - prev).days
            if delta == 1:
                run += 1
            elif delta == 2 and not gap_used:
                run += 2
                gap_used = True
            else:
                run = 1
                gap_used = False
        best = max(best, run)
        prev = d
    return {
        "current": current,
        "best": best,
        "active_today": active_today,
        "repaired_days": repaired,
        "repair_available": not repair_used,
        "total_active_days": len(sorted_days),
        "last_active_date": sorted_days[-1].isoformat(),
    }


def _coerce_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        try:
            dt = dt.astimezone()
        except Exception:
            pass
    return dt


def rhythm_summary(timestamps: Iterable[Any], *, current_digest_hour: int = DEFAULT_DIGEST_HOUR,
                   current_digest_minute: int = DEFAULT_DIGEST_MINUTE,
                   current_plan_start_hour: int = DEFAULT_PLAN_START_HOUR,
                   min_samples: int = RHYTHM_MIN_SAMPLES, tz: Any = None) -> Dict[str, Any]:
    """24-hour local study heatmap plus an opt-in schedule suggestion.

    With fewer than min_samples timestamps the suggestion equals the current
    schedule (no change). Otherwise the busiest local hour becomes the suggested
    digest time and calendar-block hour.
    """
    counts = [0] * 24
    strictly = [0] * 24
    total = 0
    for raw in timestamps or []:
        dt = _coerce_dt(raw)
        if dt is None:
            continue
        try:
            local = dt.astimezone(tz) if tz is not None else dt.astimezone()
        except Exception:
            local = dt.astimezone()
        counts[local.hour] += 1
        strictly[local.hour] += 1
        total += 1
    peak_hour = None
    peak_count = 0
    if total:
        peak_hour = max(range(24), key=lambda h: (counts[h], -h))
        peak_count = counts[peak_hour]
    reliable = bool(total >= max(1, int(min_samples or 1)) and peak_hour is not None)
    suggested_digest_hour = peak_hour if reliable else int(current_digest_hour)
    suggested_digest_minute = int(current_digest_minute) if 0 <= int(current_digest_minute) <= 59 else DEFAULT_DIGEST_MINUTE
    suggested_plan_hour = peak_hour if reliable else int(current_plan_start_hour)
    if reliable:
        reason = ("You study most often around %02d:00 local time. Moving the digest and plan blocks "
                  "to that hour matches your real rhythm." % peak_hour)
    else:
        reason = ("Not enough activity to suggest a new time yet (%d of %d recent sessions). "
                  "Keeping your current schedule." % (total, max(1, int(min_samples or 1))))
    return {
        "hours": [{"hour": h, "count": counts[h]} for h in range(24)],
        "sample_count": total,
        "min_samples": max(1, int(min_samples or 1)),
        "peak_hour": peak_hour,
        "peak_count": peak_count,
        "reliable": reliable,
        "suggested_digest_hour": suggested_digest_hour,
        "suggested_digest_minute": suggested_digest_minute,
        "suggested_digest_time": "%02d:%02d" % (int(suggested_digest_hour), int(suggested_digest_minute)),
        "suggested_plan_start_hour": suggested_plan_hour,
        "current": {"digest_hour": int(current_digest_hour), "digest_minute": int(current_digest_minute),
                    "plan_start_hour": int(current_plan_start_hour)},
        "reason": reason,
    }

