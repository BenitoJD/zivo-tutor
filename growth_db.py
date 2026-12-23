#!/usr/bin/env python3
"""Growth, activation, progress follow-through and wellbeing helpers for Zivo.

Reads and writes existing tenant tables (weekly_reviews, focus_sessions,
study_plan_items, daily_tasks, daily_state, review_items) plus the public
access_requests waitlist. No LLM calls, no timers and no long dashes in copy.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, List, Optional

import history_db

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9]"
    r"(?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_SOURCE_RE = re.compile(r"[^a-z0-9_.:/-]+")
_WEEK_DAYS = 7
_RECAP_WINDOW_DAYS = 14
_RECAP_PER_RECAP = 2
_RECAP_OVERALL = 3
_LOOSE_OVERALL_CAP = 5
_DAY_KEYS = ("date", "focus_minutes", "focus_sessions", "plan_done", "plan_due",
             "three_done", "three_total")


def _clean_text(value: Any, limit: int = 200) -> str:
    text = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    text = _CTRL_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].strip()


def _utc_now(now: Optional[datetime] = None) -> datetime:
    return history_db._utc_now(now)


def _local_tz(local_now: datetime):
    return local_now.tzinfo


def _day_start_utc(day: date, tz) -> datetime:
    return datetime.combine(day, dt_time.min, tzinfo=tz).astimezone(timezone.utc)


def _day_bounds_utc(day: date, tz):
    start = _day_start_utc(day, tz)
    end = _day_start_utc(day + timedelta(days=1), tz)
    return start, end


def _norm_gid(goal_space_id: Any) -> Optional[int]:
    if goal_space_id in (None, "", 0, "0"):
        return None
    if isinstance(goal_space_id, bool):
        raise ValueError("goal_space_id must be a positive integer")
    try:
        gid = int(goal_space_id)
    except (TypeError, ValueError):
        raise ValueError("goal_space_id must be a positive integer")
    if gid <= 0:
        raise ValueError("goal_space_id must be a positive integer")
    return gid


def _parse_limit(value: Any, default: int = 12, maximum: int = 50) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise ValueError("limit must be an integer")
    try:
        lim = int(value)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if lim < 1:
        raise ValueError("limit must be positive")
    return min(lim, maximum)


def _parse_week_start(value: Any, when_utc: datetime) -> date:
    if value in (None, ""):
        return history_db._week_start_local(when_utc)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raise ValueError("week_start must be YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError("week_start must be YYYY-MM-DD")


def _clean_reflection_excerpt(text: Any, limit: int = 160) -> str:
    clean = _clean_text(text, max(limit, 1))
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:") + "..."


# -- Weekly review history ---------------------------------------------------

def list_weekly_reviews(limit: Any = 12, goal_space_id: Any = None,
                        now: Optional[datetime] = None) -> Dict[str, Any]:
    """List saved weekly reviews newest week first with a compact meta summary."""
    history_db._ensure_schema()
    lim = _parse_limit(limit, default=12, maximum=50)
    gid = _norm_gid(goal_space_id)
    when = _utc_now(now)
    where: List[str] = []
    params: List[Any] = []
    if gid is not None:
        where.append("goal_space_id = %s")
        params.append(gid)
    sql = "SELECT * FROM weekly_reviews"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY week_start DESC, updated_at DESC, id DESC LIMIT %s"
    params.append(lim)
    with history_db._connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    reviews = [history_db._weekly_review_public(row) for row in rows if row]
    weeks = []
    for review in reviews:
        if not review:
            continue
        weeks.append({
            "id": review.get("id"),
            "goal_space_id": review.get("goal_space_id"),
            "week_start": review.get("week_start"),
            "confidence": review.get("confidence"),
            "reflection_excerpt": _clean_reflection_excerpt(review.get("reflection"), 160),
            "has_plan": bool(review.get("plan_summary")),
            "missed_count": len(review.get("missed_items") or []),
            "updated_at": review.get("updated_at"),
            "created_at": review.get("created_at"),
        })
    return {
        "ok": True,
        "current_week_start": history_db._week_start_local(when).isoformat(),
        "reviews": reviews,
        "weeks": weeks,
        "meta": {
            "count": len(reviews),
            "limit": lim,
            "goal_space_id": gid,
            "weeks": weeks,
        },
    }


# -- Weekly follow-through and report window extras -------------------------

def _trio_counts_for_day(conn, day: date) -> tuple:
    """Return (done, total) for one local day's Today's Three items."""
    state_row = None
    try:
        state_row = conn.execute("SELECT trio_keys FROM daily_state WHERE day = %s", (day,)).fetchone()
    except Exception:
        state_row = None
    keys: List[str] = []
    raw_keys = state_row.get("trio_keys") if state_row else None
    if isinstance(raw_keys, list):
        seen = set()
        for raw in raw_keys:
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
    task_rows = []
    try:
        task_rows = conn.execute(
            "SELECT task_key, done FROM daily_tasks WHERE day = %s", (day,)
        ).fetchall()
    except Exception:
        task_rows = []
    if keys:
        key_set = set(keys)
        done = sum(1 for row in task_rows if row.get("done") and str(row.get("task_key") or "") in key_set)
        total = len(keys)
    elif task_rows:
        total = 3
        done = min(total, sum(1 for row in task_rows if row.get("done")))
    else:
        return 0, 0
    return min(done, total), total


def _focus_minutes_for_rows(rows: List[Dict[str, Any]], when: datetime) -> float:
    total_sec = 0.0
    for row in rows:
        started = row.get("started_at")
        ended = row.get("ended_at")
        if not isinstance(started, datetime):
            continue
        ref = ended if isinstance(ended, datetime) else when
        try:
            elapsed = max(0.0, (ref - started).total_seconds())
        except Exception:
            elapsed = 0.0
        total_sec += elapsed
    return round(total_sec / 60.0, 1)


def weekly_followthrough(goal_space_id: Any = None, week_start: Any = None,
                         now: Optional[datetime] = None) -> Dict[str, Any]:
    """Week-local focus minutes, plan completion and Today's Three counts."""
    history_db._ensure_schema()
    when = _utc_now(now)
    local_now = when.astimezone(history_db._learner_local_tz())
    tz = _local_tz(local_now)
    gid = _norm_gid(goal_space_id)
    ws = _parse_week_start(week_start, when)
    week_end_date = ws + timedelta(days=_WEEK_DAYS)
    start_utc = _day_start_utc(ws, tz)
    end_utc = _day_start_utc(week_end_date, tz)

    with history_db._connect() as conn:
        focus_rows = conn.execute(
            "SELECT id, plan_item_id, duration_min, started_at, ended_at, completed "
            "FROM focus_sessions WHERE started_at >= %s AND started_at < %s",
            (start_utc, end_utc),
        ).fetchall()
        plan_rows = conn.execute(
            "SELECT id, due_date, starts_at, done, done_at, updated_at FROM study_plan_items "
            "WHERE (due_date >= %s AND due_date < %s) "
            "OR (due_date IS NULL AND starts_at >= %s AND starts_at < %s) "
            "OR (done = TRUE AND COALESCE(done_at, updated_at) >= %s AND COALESCE(done_at, updated_at) < %s)",
            (ws, week_end_date, start_utc, end_utc, start_utc, end_utc),
        ).fetchall()
        three_done = 0
        three_total = 0
        for offset in range(_WEEK_DAYS):
            day = ws + timedelta(days=offset)
            done, total = _trio_counts_for_day(conn, day)
            three_done += done
            three_total += total

    focus_sessions = len(focus_rows)
    focus_minutes = _focus_minutes_for_rows(focus_rows, when)
    plan_total = len(plan_rows)
    plan_done = sum(1 for row in plan_rows if row.get("done"))
    plan_pct = round(plan_done * 100.0 / plan_total, 1) if plan_total else None
    three_pct = round(three_done * 100.0 / three_total, 1) if three_total else None
    notes: List[str] = []
    if not focus_sessions:
        notes.append("No focus sessions logged this week.")
    elif any(row.get("ended_at") is None for row in focus_rows):
        notes.append("A focus session is still running and is counted up to now.")
    if not plan_total:
        notes.append("No plan items are due or completed this week.")
    if not three_total:
        notes.append("Tick items in Today's Three to see follow-through here.")
    if gid is not None:
        notes.append("Goal space filter applies to saved weekly reviews; focus and plan totals are workspace-wide.")
    return {
        "ok": True,
        "goal_space_id": gid,
        "week_start": ws.isoformat(),
        "week_end": (week_end_date - timedelta(days=1)).isoformat(),
        "focus_minutes": focus_minutes,
        "focus_sessions": focus_sessions,
        "plan_done": plan_done,
        "plan_total": plan_total,
        "plan_pct": plan_pct,
        "three_done": three_done,
        "three_total": three_total,
        "three_pct": three_pct,
        "notes": notes,
        "timezone": history_db._local_tz_name(local_now),
        "generated_at": history_db._iso(when),
    }


def report_window_extras(days: Any = 7, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Daily focus, plan and Today's Three series with totals for 7/30/90 days."""
    if isinstance(days, bool):
        raise ValueError("days must be 7, 30 or 90")
    if isinstance(days, str) and re.fullmatch(r"\d+", days.strip()):
        days = int(days.strip())
    if not isinstance(days, int):
        raise ValueError("days must be 7, 30 or 90")
    if days not in (7, 30, 90):
        raise ValueError("days must be 7, 30 or 90")
    history_db._ensure_schema()
    when = _utc_now(now)
    local_now = when.astimezone(history_db._learner_local_tz())
    tz = _local_tz(local_now)
    today = local_now.date()
    start_date = today - timedelta(days=days - 1)
    end_date = today
    start_utc = _day_start_utc(start_date, tz)
    end_utc = _day_start_utc(today + timedelta(days=1), tz)

    daily: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    cur = start_date
    while cur <= end_date:
        key = cur.isoformat()
        order.append(key)
        daily[key] = {
            "date": key, "focus_minutes": 0.0, "focus_sessions": 0,
            "plan_done": 0, "plan_due": 0, "three_done": 0, "three_total": 0,
        }
        cur += timedelta(days=1)

    with history_db._connect() as conn:
        focus_rows = conn.execute(
            "SELECT id, started_at, ended_at, duration_min FROM focus_sessions "
            "WHERE started_at >= %s AND started_at < %s",
            (start_utc, end_utc),
        ).fetchall()
        plan_rows = conn.execute(
            "SELECT id, due_date, starts_at, done, done_at, updated_at FROM study_plan_items "
            "WHERE (due_date >= %s AND due_date <= %s) "
            "OR (due_date IS NULL AND starts_at >= %s AND starts_at < %s) "
            "OR (done = TRUE AND COALESCE(done_at, updated_at) >= %s AND COALESCE(done_at, updated_at) < %s)",
            (start_date, end_date, start_utc, end_utc, start_utc, end_utc),
        ).fetchall()
        for key in order:
            day = date.fromisoformat(key)
            done, total = _trio_counts_for_day(conn, day)
            daily[key]["three_done"] = done
            daily[key]["three_total"] = total

    for row in focus_rows:
        started = row.get("started_at")
        if not isinstance(started, datetime):
            continue
        try:
            key = started.astimezone(tz).date().isoformat()
        except Exception:
            continue
        bucket = daily.get(key)
        if bucket is None:
            continue
        ended = row.get("ended_at")
        ref = ended if isinstance(ended, datetime) else when
        try:
            elapsed = max(0.0, (ref - started).total_seconds())
        except Exception:
            elapsed = 0.0
        bucket["focus_sessions"] += 1
        bucket["focus_minutes"] = round(bucket["focus_minutes"] + elapsed / 60.0, 1)

    for row in plan_rows:
        due_day = row.get("due_date")
        if isinstance(due_day, datetime):
            due_day = due_day.date()
        if due_day is None and isinstance(row.get("starts_at"), datetime):
            try:
                due_day = row["starts_at"].astimezone(tz).date()
            except Exception:
                due_day = None
        if isinstance(due_day, date):
            bucket = daily.get(due_day.isoformat())
            if bucket is not None:
                bucket["plan_due"] += 1
        if row.get("done"):
            done_ts = row.get("done_at") or row.get("updated_at")
            if isinstance(done_ts, datetime):
                try:
                    key = done_ts.astimezone(tz).date().isoformat()
                except Exception:
                    key = ""
                bucket = daily.get(key)
                if bucket is not None:
                    bucket["plan_done"] += 1

    series = [daily[key] for key in order]
    focus_minutes = round(sum(item["focus_minutes"] for item in series), 1)
    focus_sessions = sum(item["focus_sessions"] for item in series)
    plan_done = sum(item["plan_done"] for item in series)
    plan_due = sum(item["plan_due"] for item in series)
    three_done = sum(item["three_done"] for item in series)
    three_total = sum(item["three_total"] for item in series)
    plan_pct = round(min(100.0, plan_done * 100.0 / plan_due), 1) if plan_due else (100.0 if plan_done else None)
    three_pct = round(three_done * 100.0 / three_total, 1) if three_total else None
    notes: List[str] = []
    if not focus_sessions:
        notes.append("No focus sessions in this window.")
    if not plan_due and not plan_done:
        notes.append("No plan items due or completed in this window.")
    if not three_total:
        notes.append("No Today's Three checkmarks recorded in this window.")
    return {
        "ok": True,
        "days": days,
        "from": start_date.isoformat(),
        "to": end_date.isoformat(),
        "timezone": history_db._local_tz_name(local_now),
        "generated_at": history_db._iso(when),
        "daily": series,
        "totals": {
            "focus_minutes": focus_minutes,
            "focus_sessions": focus_sessions,
            "plan_done": plan_done,
            "plan_due": plan_due,
            "plan_pct": plan_pct,
            "three_done": three_done,
            "three_total": three_total,
            "three_pct": three_pct,
        },
        "notes": notes,
    }


# -- Review snooze and snooze-aware summary ----------------------------------

def _is_snoozed(row: Dict[str, Any], when: datetime) -> bool:
    until = row.get("snoozed_until")
    if until is None:
        return False
    if isinstance(until, datetime):
        return until > when
    return False


def _summary_with_conn(conn, when: datetime) -> Dict[str, Any]:
    history_db._ensure_review_backfill(conn)
    item_rows = conn.execute("SELECT * FROM review_items").fetchall()
    adjusted: List[Dict[str, Any]] = []
    for row in item_rows:
        if _is_snoozed(row, when):
            effective = dict(row)
            until = row.get("snoozed_until")
            base_due = row.get("due_at")
            if not isinstance(base_due, datetime) or until > base_due:
                effective["due_at"] = until
            adjusted.append(effective)
        else:
            adjusted.append(row)
    attempt_rows = history_db._attempt_rows_minimal(conn)
    return history_db._summary_from_rows(adjusted, attempt_rows, when)


def review_summary_excluding_snoozed(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Review summary counts that omit items snoozed into the future."""
    history_db._ensure_schema()
    when = _utc_now(now)
    with history_db._connect() as conn:
        return _summary_with_conn(conn, when)


def _validate_item_or_queue(item_id: Any, queue: Any):
    if queue is not None and not isinstance(queue, bool):
        raise ValueError("queue must be a boolean")
    q = bool(queue)
    iid = None
    if item_id not in (None, ""):
        if isinstance(item_id, bool):
            raise ValueError("item_id must be a positive integer")
        try:
            iid = int(item_id)
        except (TypeError, ValueError):
            raise ValueError("item_id must be a positive integer")
        if iid <= 0:
            raise ValueError("item_id must be a positive integer")
    if q and iid is not None:
        raise ValueError("provide item_id or queue, not both")
    if not q and iid is None:
        raise ValueError("provide item_id or queue")
    return iid, q


def _parse_snooze_days(days: Any) -> int:
    if isinstance(days, bool):
        raise ValueError("days must be 1 or 3")
    try:
        value = int(days)
    except (TypeError, ValueError):
        raise ValueError("days must be 1 or 3")
    if value not in (1, 3):
        raise ValueError("days must be 1 or 3")
    return value


def snooze_review(days: Any = 1, item_id: Any = None, queue: Any = False,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """Pause one review item or all currently due items for 1 or 3 days."""
    d = _parse_snooze_days(days)
    iid, q = _validate_item_or_queue(item_id, queue)
    history_db._ensure_schema()
    when = _utc_now(now)
    until = when + timedelta(days=d)
    with history_db._connect() as conn:
        with conn.transaction():
            history_db._ensure_review_backfill(conn)
            if iid is not None:
                found = conn.execute("SELECT id FROM review_items WHERE id = %s", (iid,)).fetchone()
                if not found:
                    raise LookupError("review item not found")
                conn.execute("UPDATE review_items SET snoozed_until = %s WHERE id = %s", (until, iid))
                updated = 1
            else:
                cur = conn.execute(
                    "UPDATE review_items SET snoozed_until = %s "
                    "WHERE due_at <= %s AND (snoozed_until IS NULL OR snoozed_until <= %s)",
                    (until, when, when),
                )
                updated = int(getattr(cur, "rowcount", 0) or 0)
            summary = _summary_with_conn(conn, when)
    return {
        "ok": True,
        "updated": updated,
        "days": d,
        "snoozed_until": history_db._iso(until),
        "item_id": iid,
        "queue": q,
        "summary": summary,
    }


def unsnooze_review(item_id: Any = None, queue: Any = False,
                    now: Optional[datetime] = None) -> Dict[str, Any]:
    """Clear snoozed_until for one item or every snoozed item."""
    iid, q = _validate_item_or_queue(item_id, queue)
    history_db._ensure_schema()
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            history_db._ensure_review_backfill(conn)
            if iid is not None:
                found = conn.execute("SELECT id FROM review_items WHERE id = %s", (iid,)).fetchone()
                if not found:
                    raise LookupError("review item not found")
                conn.execute("UPDATE review_items SET snoozed_until = NULL WHERE id = %s", (iid,))
                updated = 1
            else:
                cur = conn.execute("UPDATE review_items SET snoozed_until = NULL WHERE snoozed_until IS NOT NULL")
                updated = int(getattr(cur, "rowcount", 0) or 0)
            summary = _summary_with_conn(conn, when)
    return {"ok": True, "updated": updated, "item_id": iid, "queue": q, "summary": summary}


# -- Access requests (public waitlist / higher limits) -----------------------

def access_request(kind: Any = "waitlist", email: Any = None, name: Any = "",
                   note: Any = "", source: Any = "", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Validate and upsert a pending access request in public.access_requests."""
    k = _clean_text(kind if kind not in (None, "") else "waitlist", 24).lower()
    if k not in ("waitlist", "higher_limits"):
        raise ValueError("kind must be waitlist or higher_limits")
    em_raw = _clean_text(email, 400)
    if not em_raw or len(em_raw) > 320:
        raise ValueError("enter a valid email address")
    em = em_raw.lower()
    if not _EMAIL_RE.fullmatch(em):
        raise ValueError("enter a valid email address")
    nm_raw = _clean_text(name, 400)
    if len(nm_raw) > 120:
        raise ValueError("name must be 120 characters or fewer")
    nt_raw = _clean_text(note, 1000)
    if len(nt_raw) > 500:
        raise ValueError("note must be 500 characters or fewer")
    nm = nm_raw
    nt = nt_raw
    src_clean = _clean_text(source, 80).lower()
    src = _SOURCE_RE.sub("", src_clean)[:40] or "app"
    history_db._ensure_auth_tables()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO public.access_requests (kind, email, name, note, source, status) "
                "VALUES (%s, %s, %s, %s, %s, 'new') "
                "ON CONFLICT (kind, lower(email)) WHERE status = 'new' "
                "DO UPDATE SET name = EXCLUDED.name, note = EXCLUDED.note, source = EXCLUDED.source "
                "RETURNING id, kind, email, name, note, source, status, created_at",
                (k, em, nm, nt, src),
            ).fetchone()
    return {
        "id": int(row["id"]) if row else 0,
        "kind": row.get("kind") if row else k,
        "email": row.get("email") if row else em,
        "name": (row.get("name") if row else nm) or "",
        "note": (row.get("note") if row else nt) or "",
        "source": (row.get("source") if row else src) or "",
        "status": (row.get("status") if row else "new") or "new",
        "created_at": history_db._iso(row.get("created_at")) if row else None,
    }


# -- Digest recap loose ends -------------------------------------------------

def _norm_loose_key(text: Any) -> str:
    raw = _clean_text(text, 400).lower()
    raw = re.sub(r"[\s.!?,;:'\"()\[\]{}]+", " ", raw).strip()
    return raw


def digest_recap_loose_ends(now: Optional[datetime] = None, limit: Any = _RECAP_OVERALL) -> List[Dict[str, Any]]:
    """Bounded recent loose ends and decisions from session recaps (last 14 days)."""
    history_db._ensure_schema()
    if isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    try:
        lim = max(1, min(int(limit if limit is not None else _RECAP_OVERALL), 10))
    except (TypeError, ValueError):
        lim = _RECAP_OVERALL
    when = _utc_now(now)
    since = when - timedelta(days=_RECAP_WINDOW_DAYS)
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT id, session_id, title, structured, created_at FROM session_recaps "
            "WHERE created_at >= %s AND created_at <= %s "
            "ORDER BY created_at DESC, id DESC LIMIT 60",
            (since, when),
        ).fetchall()
    seen = set()
    out: List[Dict[str, Any]] = []
    for row in rows:
        if len(out) >= lim:
            break
        structured = row.get("structured") if isinstance(row.get("structured"), dict) else {}
        candidates: List[str] = []
        for field in ("loose_ends", "decisions"):
            values = structured.get(field)
            if not isinstance(values, list):
                continue
            for item in values:
                if isinstance(item, str):
                    candidates.append(item)
                elif isinstance(item, dict):
                    text = item.get("text") or item.get("summary") or ""
                    if isinstance(text, str):
                        candidates.append(text)
        per_recap = 0
        title = _clean_text(row.get("title") or "Session recap", 120) or "Session recap"
        created = history_db._iso(row.get("created_at"))
        for raw in candidates:
            if per_recap >= _RECAP_PER_RECAP or len(out) >= lim:
                break
            text = _clean_text(raw, 280)
            if len(text) < 12:
                continue
            key = _norm_loose_key(text)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append({
                "recap_id": int(row["id"]),
                "session_id": row.get("session_id") or None,
                "title": title,
                "text": text,
                "created_at": created,
            })
            per_recap += 1
    return out


def merge_digest_recap_loose_ends(digest_payload: Dict[str, Any],
                                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return a copy of digest with up to three recap loose ends merged (cap 5 total)."""
    if not isinstance(digest_payload, dict):
        return digest_payload
    out = dict(digest_payload)
    existing = out.get("loose_ends")
    existing_list = [item for item in existing if isinstance(item, dict)] if isinstance(existing, list) else []
    seen = set()
    for item in existing_list:
        key = _norm_loose_key(item.get("text") or item.get("prompt_preview") or "")
        if key:
            seen.add(key)
    extra: List[Dict[str, Any]] = []
    try:
        recap_items = digest_recap_loose_ends(now=now)
    except Exception:
        recap_items = []
    room = max(0, _LOOSE_OVERALL_CAP - len(existing_list))
    for item in recap_items:
        if len(extra) >= room:
            break
        key = _norm_loose_key(item.get("text"))
        if not key or key in seen:
            continue
        seen.add(key)
        extra.append({
            "kind": "recap_loose_end",
            "recap_id": item["recap_id"],
            "session_id": item.get("session_id"),
            "session_title": item.get("title") or "Session recap",
            "message_id": None,
            "prompt_preview": item["text"][:140],
            "text": item["text"],
            "created_at": item.get("created_at"),
        })
    merged = existing_list + extra
    try:
        merged.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    except Exception:
        pass
    out["loose_ends"] = merged[:_LOOSE_OVERALL_CAP]
    out["recap_loose_ends"] = [item for item in out["loose_ends"] if item.get("kind") == "recap_loose_end"]
    return out
