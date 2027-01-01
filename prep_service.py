#!/usr/bin/env python3
"""Core service for the Prep / MCQ Machine learner flow.

All foreground operations are PostgreSQL-only: start/resume a no-repeat session,
serve a batch of questions without answer keys, reveal verdict + explanation on
answer, end with a summary, and accept reports. Background maintenance lives in
``catalog_ops.py``.
"""
from __future__ import annotations

import calendar
import os
import random
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import catalog_content
import catalog_ops
import catalog_seed
import flags
import history_db
import item_content
import mcq_formats
import mcq_public
import tenant

_SERVABLE_FORMAT_IDS = tuple(mcq_formats.enabled_format_ids())
_SERVABLE_FORMAT_SQL = "(" + ", ".join("'" + fid + "'" for fid in _SERVABLE_FORMAT_IDS) + ")"

BATCH_DEFAULT = 8
BATCH_MAX = 20
NOTE_MAX = 500
CURRENT_AFFAIRS_WINDOW_DAYS = 3
CURRENT_AFFAIRS_SUBJECT_SLUG = "current-affairs"
AFFAIRS_PERIODS = {
    "all": "all", "all_time": "all", "archive": "all",
    "recent": "recent", "today": "recent", "daily": "recent", "3d": "recent", "last_3_days": "recent",
    "day": "day", "date": "day",
    "week": "week", "this_week": "week",
    "month": "month", "this_month": "month",
    "year": "year", "this_year": "year",
    "range": "range", "custom": "range",
}
VALID_REASONS = (
    "wrong_answer", "multiple_correct", "explanation_wrong", "unclear",
    "outdated", "duplicate", "off_topic", "inappropriate", "other",
)
SCOPE_KINDS = ("mixed", "random", "weak", "current_affairs", "previous_year", "topic", "subject", "exam")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_WS_RE = re.compile(r"\s+")
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


class PrepError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.extra = extra or {}


def _flag_on() -> bool:
    return flags.flag("ZIVO_PREP", True)


def feature_enabled() -> bool:
    return _flag_on()


def batch_size() -> int:
    raw = str(os.environ.get("ZIVO_PREP_BATCH") or "").strip()
    try:
        n = int(raw) if raw else BATCH_DEFAULT
    except (TypeError, ValueError):
        n = BATCH_DEFAULT
    return max(1, min(BATCH_MAX, n))


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _clean_dashes(value: Any) -> str:
    return _LONG_DASH_RE.sub("-", str(value if value is not None else ""))


def _clean_text(value: Any, limit: int = 300) -> str:
    return _WS_RE.sub(" ", _clean_dashes(value)).strip()[:limit]


def _ensure_catalog() -> None:
    catalog_seed.ensure_catalog()


def _connect():
    return history_db._connect()


def _clamp_limit(limit: Any) -> int:
    if limit is None or limit == "":
        return batch_size()
    if isinstance(limit, bool):
        raise PrepError(400, "invalid_request", "limit must be an integer.")
    try:
        n = int(limit)
    except (TypeError, ValueError):
        raise PrepError(400, "invalid_request", "limit must be an integer.")
    if n < 1 or n > BATCH_MAX:
        raise PrepError(400, "invalid_request", "limit must be between 1 and %d." % BATCH_MAX)
    return n


# ── Scope handling ────────────────────────────────────────────────────────────

def _normalize_scope(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise PrepError(400, "invalid_scope", "scope must be an object.")
    kind = str(raw.get("kind") or raw.get("scope") or "").strip().lower().replace("-", "_")
    aliases = {
        "all": "mixed", "surprise": "random", "surprise_me": "random",
        "weak_areas": "weak", "review_mistakes": "weak", "mistakes": "weak",
        "current_affairs": "current_affairs", "currentaffairs": "current_affairs", "today": "current_affairs",
        "previous_year": "previous_year", "previous_year_papers": "previous_year",
        "previous_year_paper": "previous_year", "previous_year_questions": "previous_year",
        "previous_year_question_papers": "previous_year", "pyq": "previous_year", "pyqs": "previous_year",
        "past_papers": "previous_year", "papers": "previous_year",
        "topic": "topic", "subject": "subject", "exam": "exam",
    }
    kind = aliases.get(kind, kind)
    if kind not in SCOPE_KINDS:
        raise PrepError(400, "invalid_scope", "Choose an exam, subject, topic or practice mode.")
    out: Dict[str, Any] = {"kind": kind}
    if kind == "previous_year":
        exam_slug = str(raw.get("exam_slug") or "").strip().lower()
        if exam_slug:
            if not _SLUG_RE.fullmatch(exam_slug):
                raise PrepError(400, "invalid_scope", "exam_slug is not valid.")
            out["exam_slug"] = exam_slug
        year_raw = raw.get("year")
        if year_raw is not None and str(year_raw).strip() != "":
            text_year = str(year_raw).strip()
            if not re.fullmatch(r"\d{4}", text_year) or not 1900 <= int(text_year) <= 2100:
                raise PrepError(400, "invalid_scope", "year must be a four-digit year.")
            out["year"] = text_year
        paper_slug = str(raw.get("paper_slug") or "").strip().lower()
        if paper_slug:
            if not _SLUG_RE.fullmatch(paper_slug):
                raise PrepError(400, "invalid_scope", "paper_slug is not valid.")
            out["paper_slug"] = paper_slug
        return out
    if raw.get("exam_slug"):
        slug = str(raw.get("exam_slug")).strip().lower()
        if _SLUG_RE.fullmatch(slug):
            out["exam_slug"] = slug
    out.update(_normalize_affairs_filters(raw))
    if kind == "topic":
        try:
            tid = int(raw.get("topic_id"))
        except (TypeError, ValueError):
            raise PrepError(400, "invalid_scope", "topic_id is required for a topic session.")
        if isinstance(raw.get("topic_id"), bool) or tid <= 0:
            raise PrepError(400, "invalid_scope", "topic_id is required for a topic session.")
        out["topic_id"] = tid
    elif kind == "subject":
        try:
            sid = int(raw.get("subject_id"))
        except (TypeError, ValueError):
            raise PrepError(400, "invalid_scope", "subject_id is required for a subject session.")
        if isinstance(raw.get("subject_id"), bool) or sid <= 0:
            raise PrepError(400, "invalid_scope", "subject_id is required for a subject session.")
        out["subject_id"] = sid
    elif kind == "exam":
        slug = str(raw.get("exam_slug") or "").strip().lower()
        if not slug or not _SLUG_RE.fullmatch(slug):
            raise PrepError(400, "invalid_scope", "exam_slug is required for an exam session.")
        out["exam_slug"] = slug
    return out


def _resolve_scope(conn: Any, raw_scope: Any) -> Dict[str, Any]:
    scope = _normalize_scope(raw_scope)
    kind = scope["kind"]
    if kind == "topic":
        row = conn.execute(
            "SELECT t.id, t.title, t.subject_id, t.slug AS topic_slug, "
            "s.title AS subject_title, s.slug AS subject_slug "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id WHERE t.id = %s",
            (scope["topic_id"],),
        ).fetchone()
        if not row:
            raise PrepError(404, "topic_not_found", "That topic is not in the catalog yet.")
        scope["subject_id"] = int(row["subject_id"])
        scope["title"] = str(row["title"])
        scope["subject_title"] = str(row["subject_title"])
        scope["subject_slug"] = str(row.get("subject_slug") or "")
        scope["topic_slug"] = str(row.get("topic_slug") or "")
    elif kind == "subject":
        row = conn.execute("SELECT id, slug, title FROM catalog.subjects WHERE id = %s", (scope["subject_id"],)).fetchone()
        if not row:
            raise PrepError(404, "subject_not_found", "That subject is not in the catalog yet.")
        scope["title"] = str(row["title"])
        scope["subject_slug"] = str(row.get("slug") or "")
    elif kind == "exam":
        row = conn.execute("SELECT id, title FROM catalog.exams WHERE slug = %s", (scope["exam_slug"],)).fetchone()
        if not row:
            raise PrepError(404, "exam_not_found", "That exam is not in the catalog yet.")
        scope["title"] = str(row["title"])
    elif kind == "mixed":
        scope["title"] = "Mixed practice"
    elif kind == "random":
        scope["title"] = "Surprise me"
    elif kind == "weak":
        scope["title"] = "My weak areas"
    elif kind == "current_affairs":
        row = conn.execute(
            "SELECT id, slug, title FROM catalog.subjects WHERE slug = %s",
            (CURRENT_AFFAIRS_SUBJECT_SLUG,),
        ).fetchone()
        if row:
            scope["subject_id"] = int(row["id"])
            scope["subject_slug"] = str(row.get("slug") or CURRENT_AFFAIRS_SUBJECT_SLUG)
        scope["title"] = "All current affairs"
    elif kind == "previous_year":
        title = "Previous year question papers"
        paper_slug = str(scope.get("paper_slug") or "")
        paper_row = None
        if paper_slug:
            paper_row = conn.execute(
                "SELECT paper_title, exam_title, year FROM catalog.previous_year_papers WHERE slug = %s",
                (paper_slug,),
            ).fetchone()
        if scope.get("exam_slug"):
            erow = conn.execute(
                "SELECT exam_title FROM catalog.previous_year_papers WHERE exam_slug = %s "
                "ORDER BY updated_at DESC LIMIT 1",
                (str(scope["exam_slug"]),),
            ).fetchone()
            exam_title = str((erow or {}).get("exam_title") or "") or str(scope["exam_slug"]).replace("-", " ").title()
            scope["exam_title"] = exam_title
            title = "%s previous year papers" % exam_title
        if scope.get("year"):
            title = "%s %s" % (title, str(scope["year"]))
        if paper_row:
            if not scope.get("exam_slug") and paper_row.get("exam_title"):
                scope["exam_title"] = str(paper_row.get("exam_title"))
            title = "%s %s" % (str(paper_row.get("paper_title") or scope.get("exam_title") or "Previous year paper"),
                               str(paper_row.get("year") or scope.get("year") or ""))
        scope["title"] = title.strip()[:160]
    pure_affairs = (
        kind == "current_affairs"
        or (kind == "subject" and scope.get("subject_slug") == CURRENT_AFFAIRS_SUBJECT_SLUG)
        or (kind == "topic" and (
            scope.get("subject_slug") == CURRENT_AFFAIRS_SUBJECT_SLUG
            or scope.get("topic_slug") == "daily-current-affairs"
        ))
    )
    if pure_affairs:
        scope["affairs_scope"] = True
        start, end, label, _today = _affairs_bounds(scope, default_period="all")
        if start:
            scope["affairs_start"] = start
        if end:
            scope["affairs_end"] = end
        if kind == "current_affairs" or scope.get("period"):
            scope["title"] = label
    # Drop unknown exam slug reference silently when it does not exist. The
    # previous-year shelf keeps slugs for paper families beyond catalog.exams.
    if scope.get("exam_slug") and kind != "previous_year":
        erow = conn.execute("SELECT id, title FROM catalog.exams WHERE slug = %s", (scope["exam_slug"],)).fetchone()
        if not erow:
            scope.pop("exam_slug", None)
        elif kind != "exam":
            scope["exam_title"] = str(erow["title"])
    return scope


def _current_affairs_window() -> Tuple[str, str]:
    """Inclusive ISO date window for current affairs: today and the two days before."""
    import catalog_news

    raw = str(catalog_news.today_iso() or "").strip()
    try:
        today = date.fromisoformat(raw)
    except ValueError:
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    oldest = today - timedelta(days=CURRENT_AFFAIRS_WINDOW_DAYS - 1)
    return oldest.isoformat(), today.isoformat()


def _affairs_date_value(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise PrepError(400, "invalid_scope", "%s must be a YYYY-MM-DD date." % name)


def _normalize_affairs_filters(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validate optional current-affairs time filters on a scope or overview request."""
    out: Dict[str, Any] = {}
    day = _affairs_date_value(raw.get("date") or raw.get("day"), "date")
    if day:
        out["date"] = day
    week_start = _affairs_date_value(raw.get("week_start"), "week_start")
    week_value = str(raw.get("week") or "").strip()
    if week_value:
        m = re.fullmatch(r"(\d{4})-?[Ww](\d{1,2})", week_value)
        if not m:
            raise PrepError(400, "invalid_scope", "week must be a YYYY-Www value.")
        try:
            week_start = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1).isoformat()
        except ValueError:
            raise PrepError(400, "invalid_scope", "week is not a real ISO week.")
    if week_start:
        out["week_start"] = week_start
        out["week_end"] = (date.fromisoformat(week_start) + timedelta(days=6)).isoformat()
    month_value = str(raw.get("month") or "").strip()
    if month_value:
        m = re.fullmatch(r"(\d{4})-(\d{2})", month_value)
        if not m or not 1 <= int(m.group(2)) <= 12:
            raise PrepError(400, "invalid_scope", "month must be a YYYY-MM value.")
        out["month"] = "%04d-%02d" % (int(m.group(1)), int(m.group(2)))
    year_value = str(raw.get("year") or "").strip()
    if year_value:
        if not re.fullmatch(r"\d{4}", year_value) or not 1900 <= int(year_value) <= 2100:
            raise PrepError(400, "invalid_scope", "year must be a four-digit year.")
        out["year"] = year_value
    date_from = _affairs_date_value(raw.get("from") or raw.get("start"), "from")
    date_to = _affairs_date_value(raw.get("to") or raw.get("end"), "to")
    if date_from and date_to and date_from > date_to:
        raise PrepError(400, "invalid_scope", "from must not be after to.")
    if date_from:
        out["from"] = date_from
    if date_to:
        out["to"] = date_to
    period_raw = str(raw.get("period") or "").strip().lower().replace("-", "_").replace(" ", "_")
    period = ""
    if period_raw:
        if period_raw not in AFFAIRS_PERIODS:
            raise PrepError(400, "invalid_scope", "period must be all, recent, day, week, month, year or range.")
        period = AFFAIRS_PERIODS[period_raw]
    elif day:
        period = "day"
    elif week_start:
        period = "week"
    elif month_value:
        period = "month"
    elif year_value:
        period = "year"
    elif date_from or date_to:
        period = "range"
    if period:
        out["period"] = period
    return out


def _affairs_bounds(scope: Dict[str, Any], *, default_period: str = "all") -> Tuple[Optional[str], Optional[str], str, str]:
    """Return inclusive (start, end, label, today) for a normalized current-affairs filter."""
    import catalog_news

    today_text = str(catalog_news.today_iso() or "").strip()
    try:
        today = date.fromisoformat(today_text)
    except ValueError:
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    period = str(scope.get("period") or default_period)
    if period == "all":
        return None, None, "All current affairs", today.isoformat()
    if period == "recent":
        start, end = _current_affairs_window()
        return start, end, "Today's current affairs", today.isoformat()
    if period == "day":
        day = str(scope.get("date") or today.isoformat())
        return day, day, "Current affairs on %s" % day, today.isoformat()
    if period == "week":
        if scope.get("week_start"):
            start_day = date.fromisoformat(str(scope["week_start"]))
            end_day = start_day + timedelta(days=6)
            if scope.get("week_end"):
                end_day = date.fromisoformat(str(scope["week_end"]))
        else:
            start_day = today - timedelta(days=today.weekday())
            end_day = start_day + timedelta(days=6)
        return start_day.isoformat(), end_day.isoformat(), "Current affairs for the week of %s" % start_day.isoformat(), today.isoformat()
    if period == "month":
        month_text = str(scope.get("month") or today.strftime("%Y-%m"))
        y, m = int(month_text[:4]), int(month_text[5:7])
        last = calendar.monthrange(y, m)[1]
        start_day = date(y, m, 1)
        end_day = date(y, m, last)
        return start_day.isoformat(), end_day.isoformat(), "Current affairs for %s %d" % (start_day.strftime("%B"), y), today.isoformat()
    if period == "year":
        y = int(str(scope.get("year") or today.year))
        return "%04d-01-01" % y, "%04d-12-31" % y, "Current affairs for %d" % y, today.isoformat()
    if period == "range":
        start = str(scope.get("from") or "")
        end = str(scope.get("to") or "")
        label = "Current affairs"
        if start and end:
            label = "Current affairs from %s to %s" % (start, end)
        elif start:
            label = "Current affairs from %s" % start
        elif end:
            label = "Current affairs up to %s" % end
        return (start or None), (end or None), label, today.isoformat()
    return None, None, "All current affairs", today.isoformat()


def _scope_filter(scope: Dict[str, Any]) -> Tuple[str, List[Any]]:
    kind = scope.get("kind")
    joins: List[str] = []
    where: List[str] = ["i.status = 'approved'", "i.format IN %s" % _SERVABLE_FORMAT_SQL]
    if kind == "topic":
        where.append("i.topic_id = %s")
    elif kind == "subject":
        where.append("t.subject_id = %s")
    elif kind == "exam":
        where.append(
            "s.id IN (SELECT es.subject_id FROM catalog.exam_subjects es "
            "JOIN catalog.exams ex ON ex.id = es.exam_id WHERE ex.slug = %s)"
        )
    elif kind == "weak":
        joins.append(
            "JOIN (SELECT DISTINCT i2.topic_id FROM prep_item_history h2 "
            "JOIN catalog.items i2 ON i2.id = h2.catalog_item_id WHERE h2.wrong_count > 0) wk "
            "ON wk.topic_id = i.topic_id"
        )
    elif kind == "current_affairs":
        where.append("s.slug = '%s'" % CURRENT_AFFAIRS_SUBJECT_SLUG)
    elif kind == "previous_year":
        where.append("i.source_ref->>'kind' = 'previous_year'")
        if scope.get("exam_slug"):
            where.append("i.payload->'previous_year'->>'exam_slug' = %s")
        if scope.get("year"):
            where.append("i.payload->'previous_year'->>'year' = %s")
        if scope.get("paper_slug"):
            where.append("i.payload->'previous_year'->>'paper_slug' = %s")
    if scope.get("affairs_scope"):
        # Current-affairs-only practice reaches the full archive and applies an
        # optional day/week/month/year/range filter. Mixed practice keeps the
        # three-day freshness guard below.
        start = str(scope.get("affairs_start") or "").strip()
        end = str(scope.get("affairs_end") or "").strip()
        if start:
            where.append("i.as_of_date IS NOT NULL AND i.as_of_date >= DATE '%s'" % start)
        if end:
            where.append("i.as_of_date IS NOT NULL AND i.as_of_date <= DATE '%s'" % end)
        else:
            ceiling = _current_affairs_window()[1]
            where.append("(i.as_of_date IS NULL OR i.as_of_date <= DATE '%s')" % ceiling)
    else:
        # In mixed, exam, random, weak or subject/topic sets outside the pure
        # current-affairs shelf, only today, yesterday and the day before qualify.
        window_start, window_end = _current_affairs_window()
        where.append(
            "(s.slug <> '%s' OR (i.as_of_date IS NOT NULL "
            "AND i.as_of_date BETWEEN DATE '%s' AND DATE '%s'))"
            % (CURRENT_AFFAIRS_SUBJECT_SLUG, window_start, window_end)
        )
    return " ".join(joins), where


def _candidate_ids(conn: Any, scope: Dict[str, Any], limit: int) -> List[int]:
    extra_join, where = _scope_filter(scope)
    params: List[Any] = []
    # Rebuild params in the same order as where clauses.
    kind = scope.get("kind")
    if kind == "topic":
        params.append(int(scope["topic_id"]))
    elif kind == "subject":
        params.append(int(scope["subject_id"]))
    elif kind == "exam":
        params.append(str(scope["exam_slug"]))
    elif kind == "previous_year":
        if scope.get("exam_slug"):
            params.append(str(scope["exam_slug"]))
        if scope.get("year"):
            params.append(str(scope["year"]))
        if scope.get("paper_slug"):
            params.append(str(scope["paper_slug"]))
    sql = (
        "SELECT i.id FROM catalog.items i "
        "JOIN catalog.topics t ON t.id = i.topic_id "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        + extra_join + " WHERE " + " AND ".join(where) + " "
        "AND NOT EXISTS (SELECT 1 FROM prep_item_history h WHERE h.catalog_item_id = i.id) "
        "ORDER BY random() LIMIT %s"
    )
    params.append(int(limit))
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [int(r["id"]) for r in rows]


def _claim_batch(conn: Any, session_id: Any, scope: Dict[str, Any], limit: int) -> List[int]:
    """Atomically claim unseen items into prep_item_history and snapshot session rows."""
    sid = str(session_id)
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"prep_claim:{tenant.current_schema()}:{sid}",))
    base = conn.execute(
        "SELECT COALESCE(MAX(ord), -1) + 1 AS n FROM prep_session_items WHERE session_id = %s",
        (sid,),
    ).fetchone()
    next_ord = int(base["n"] if base else 0)
    claimed: List[int] = []
    rng = random.SystemRandom()
    for _ in range(6):
        need = int(limit) - len(claimed)
        if need <= 0:
            break
        cand = _candidate_ids(conn, scope, need)
        if not cand:
            break
        rng.shuffle(cand)
        rows = conn.execute(
            "INSERT INTO prep_item_history (catalog_item_id, session_id, state, served_at) "
            "SELECT ci.id, %s, 'served', now() FROM catalog.items ci "
            "WHERE ci.id = ANY(%s::bigint[]) AND ci.status = 'approved' "
            "ON CONFLICT (catalog_item_id) DO NOTHING RETURNING catalog_item_id",
            (sid, cand),
        ).fetchall()
        fresh = [int(r["catalog_item_id"]) for r in rows]
        if not fresh:
            continue
        rng.shuffle(fresh)
        claimed.extend(fresh)
    claimed = claimed[:int(limit)]
    if not claimed:
        return []
    item_rows = conn.execute(
        "SELECT id, format, options, answer FROM catalog.items WHERE id = ANY(%s::bigint[])",
        (claimed,),
    ).fetchall()
    by_id = {int(r["id"]): r for r in item_rows}
    new_ords: List[int] = []
    for item_id in claimed:
        item = by_id.get(item_id)
        if not item:
            continue
        fmt = str(item.get("format") or "single_best").strip().lower() or "single_best"
        spec = mcq_formats.get_format(fmt)
        if spec is None or not spec.enabled:
            continue
        kind = mcq_formats.answer_kind(fmt)
        raw_answer = item.get("answer")
        if kind == "numeric":
            pair = mcq_formats.numeric_answer(raw_answer)
            if pair is None:
                continue
            options = item.get("options") if isinstance(item.get("options"), list) else []
            if options:
                continue
            order: List[int] = []
            correct_display = {"value": pair[0], "tolerance": pair[1]}
        else:
            options = item.get("options") if isinstance(item.get("options"), list) else []
            option_count = len(options)
            if option_count not in (4, 5):
                continue
            indices = mcq_formats.answer_indices(raw_answer)
            if not indices or any(idx < 0 or idx >= option_count for idx in indices):
                continue
            if kind == "single" and len(indices) != 1:
                continue
            order = list(range(option_count))
            if spec.shuffle_options:
                rng.shuffle(order)
            if kind == "multi":
                correct_display = sorted(order.index(idx) for idx in indices)
            else:
                correct_display = order.index(indices[0])
        conn.execute(
            "INSERT INTO prep_session_items (session_id, ord, catalog_item_id, option_order, correct_display) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (session_id, ord) DO NOTHING",
            (sid, next_ord, item_id, history_db._jsonb(order), history_db._jsonb(correct_display)),
        )
        new_ords.append(next_ord)
        next_ord += 1
    return new_ords


# ── Serialization ─────────────────────────────────────────────────────────────

def _maybe_json(value: Any) -> Any:
    return value


def _session_public(row: Dict[str, Any]) -> Dict[str, Any]:
    raw_scope = row.get("scope") if isinstance(row.get("scope"), dict) else {}
    scope: Dict[str, Any] = {
        k: (_clean_text(v, 240) if isinstance(v, str) else v) for k, v in raw_scope.items()
    }
    answered = int(row.get("answered") or 0)
    correct = int(row.get("correct") or 0)
    return {
        "id": str(row["id"]),
        "scope": scope,
        "scope_kind": row.get("scope_kind") or scope.get("kind") or "mixed",
        "title": _clean_text(row.get("title") or scope.get("title") or "Practice", 160) or "Practice",
        "exam_slug": row.get("exam_slug") or "",
        "status": row.get("status") or "active",
        "answered": answered,
        "correct": correct,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "last_active_at": _iso(row.get("last_active_at")),
        "ended_at": _iso(row.get("ended_at")),
    }


def _session_row(conn: Any, sid: str, *, lock: bool = False) -> Dict[str, Any]:
    sql = (
        "SELECT ps.*, "
        "(SELECT count(*) FROM prep_session_items psi WHERE psi.session_id = ps.id AND psi.answered_at IS NOT NULL)::int AS answered, "
        "(SELECT count(*) FROM prep_session_items psi WHERE psi.session_id = ps.id AND psi.answered_at IS NOT NULL AND psi.correct)::int AS correct "
        "FROM prep_sessions ps WHERE ps.id = %s"
    )
    if lock:
        sql += " FOR UPDATE"
    row = conn.execute(sql, (sid,)).fetchone()
    if not row:
        raise PrepError(404, "session_not_found", "Session not found.")
    return dict(row)


def _require_session_id(value: Any) -> str:
    sid = str(value or "").strip()
    if not _UUID_RE.fullmatch(sid):
        raise PrepError(404, "session_not_found", "Session not found.")
    return sid


def _source_public(source_ref: Any, topic_slug: Any = "") -> Dict[str, Any]:
    ref = source_ref if isinstance(source_ref, dict) else {}
    info = mcq_public.source_info_for_item({"source_ref": ref, "topic_slug": str(topic_slug or "")})
    path = info.get("path") or ""
    return {
        "label": _clean_dashes(info.get("label") or "")[:300],
        "credit": _clean_dashes(info.get("license") or info.get("credit") or "")[:200],
        "title": _clean_text(info.get("title") or "", 200),
        "url": ("/site" + path) if path else "",
        "external_url": mcq_public.safe_http_url(info.get("url") or ref.get("source_url") or ""),
    }


def _scope_content(conn: Any, scope: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        return catalog_content.content_for_scope(conn, scope)
    except Exception:
        return None


def _question_public(row: Dict[str, Any]) -> Dict[str, Any]:
    options = row.get("options") if isinstance(row.get("options"), list) else []
    order = row.get("option_order") if isinstance(row.get("option_order"), list) else list(range(len(options)))
    display_options = []
    for idx in order:
        try:
            display_options.append(_clean_dashes(options[int(idx)])[:500])
        except Exception:
            display_options.append("")
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    safe_payload: Dict[str, Any] = {}
    if payload.get("code"):
        safe_payload["code"] = _clean_dashes(payload.get("code"))[:2400]
    if payload.get("language"):
        safe_payload["language"] = _clean_text(payload.get("language"), 40)
    public_slug = ""
    try:
        public_slug = mcq_public.public_slug_for_row(row, stem=row.get("stem"), options=options)
    except Exception:
        public_slug = ""
    fmt = str(row.get("format") or "single_best").strip().lower() or "single_best"
    return {
        "ord": int(row["ord"]),
        "item_id": int(row["catalog_item_id"]),
        "format": fmt,
        "input_mode": mcq_formats.input_mode(fmt),
        "stem": _clean_dashes(row.get("stem") or ""),
        "options": display_options,
        "difficulty": row.get("difficulty") or "medium",
        "payload": safe_payload,
        "topic": {"id": int(row.get("topic_id") or 0), "title": _clean_text(row.get("topic_title") or "", 180)},
        "subject": {"id": int(row.get("subject_id") or 0), "title": _clean_text(row.get("subject_title") or "", 180)},
        "slug": public_slug,
        "public_url": ("/site/mcq/%s/" % public_slug) if public_slug else "",
        "passage": item_content.payload_passage(payload),
        "source": _source_public(row.get("source_ref"), row.get("topic_slug") or ""),
    }


def _unanswered_questions(conn: Any, sid: str, ords: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    sql = (
        "SELECT psi.ord, psi.option_order, psi.catalog_item_id, ci.stem, ci.options, ci.format, "
        "ci.difficulty, ci.payload, ci.language, ci.topic_id, ci.source_ref, "
        "t.title AS topic_title, t.slug AS topic_slug, "
        "t.subject_id, s.title AS subject_title "
        "FROM prep_session_items psi "
        "JOIN catalog.items ci ON ci.id = psi.catalog_item_id "
        "JOIN catalog.topics t ON t.id = ci.topic_id "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE psi.session_id = %s AND psi.answered_at IS NULL"
    )
    params: List[Any] = [sid]
    if ords is not None:
        if not ords:
            return []
        sql += " AND psi.ord = ANY(%s::int[])"
        params.append([int(x) for x in ords])
    sql += " ORDER BY psi.ord"
    rows = conn.execute(sql, tuple(params)).fetchall()
    if not rows:
        return []
    return [_question_public(dict(r)) for r in rows]


# ── Suggestions / refill ──────────────────────────────────────────────────────

def _scope_refill_key(scope: Dict[str, Any]) -> str:
    kind = scope.get("kind") or "mixed"
    if kind == "topic":
        ref = "topic:%s" % scope.get("topic_id")
    elif kind == "subject":
        ref = "subject:%s" % scope.get("subject_id")
    elif kind == "exam":
        ref = "exam:%s" % scope.get("exam_slug")
    else:
        ref = kind
    return "refill:%s" % ref


def _topic_card(row: Dict[str, Any], reason: str = "Next topic") -> Dict[str, Any]:
    return {
        "kind": "topic", "topic_id": int(row["id"]), "title": str(row["title"]),
        "subject_id": int(row.get("subject_id") or 0), "subject_title": row.get("subject_title") or "",
        "item_count": int(row.get("item_count") or 0), "reason": reason,
    }


def _exam_card(row: Dict[str, Any], reason: str = "Continue with this exam") -> Dict[str, Any]:
    return {
        "kind": "exam", "exam_slug": str(row["slug"]), "title": str(row["title"]),
        "category": row.get("category") or "", "item_count": int(row.get("item_count") or 0), "reason": reason,
    }


def _suggestions(conn: Any, scope: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()

    def add(card: Dict[str, Any]) -> None:
        key = (card.get("kind"), card.get("topic_id") or card.get("exam_slug") or card.get("subject_id") or card.get("title"))
        if key in seen:
            return
        seen.add(key)
        out.append(card)

    kind = scope.get("kind")
    subject_id = scope.get("subject_id")
    exam_slug = scope.get("exam_slug")

    if kind == "topic" and subject_id:
        rows = conn.execute(
            "SELECT t.id, t.title, t.subject_id, s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved' AND "
            "NOT EXISTS (SELECT 1 FROM prep_item_history h WHERE h.catalog_item_id = i.id))::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE t.subject_id = %s AND t.id <> %s AND t.status = 'active' "
            "ORDER BY t.ord, t.id LIMIT 5",
            (int(subject_id), int(scope.get("topic_id") or 0)),
        ).fetchall()
        for row in rows:
            if int(row["item_count"] or 0) > 0:
                add(_topic_card(dict(row), "Next topic"))
            if len(out) >= 2:
                break
    elif kind == "subject" and subject_id:
        rows = conn.execute(
            "SELECT t.id, t.title, t.subject_id, s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE t.subject_id = %s AND t.status = 'active' ORDER BY t.ord, t.id LIMIT 6",
            (int(subject_id),),
        ).fetchall()
        for row in rows:
            if int(row["item_count"] or 0) > 0:
                add(_topic_card(dict(row), "Try this topic"))
            if len(out) >= 2:
                break
    elif kind == "exam" and exam_slug:
        rows = conn.execute(
            "SELECT t.id, t.title, t.subject_id, s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "JOIN catalog.exam_subjects es ON es.subject_id = s.id "
            "JOIN catalog.exams ex ON ex.id = es.exam_id "
            "WHERE ex.slug = %s AND t.status = 'active' ORDER BY t.ord, t.id LIMIT 8",
            (exam_slug,),
        ).fetchall()
        for row in rows:
            if int(row["item_count"] or 0) > 0:
                add(_topic_card(dict(row), "Topic in this exam"))
            if len(out) >= 2:
                break

    if kind == "exam" and exam_slug:
        cur = conn.execute("SELECT category FROM catalog.exams WHERE slug = %s", (exam_slug,)).fetchone()
        category = cur.get("category") if cur else ""
        rows = conn.execute(
            "SELECT e.slug, e.title, e.category, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.exam_subjects es ON es.subject_id = t.subject_id "
            "WHERE es.exam_id = e.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.exams e WHERE e.slug <> %s AND e.kind = 'exam' "
            "AND (%s = '' OR e.category = %s) ORDER BY e.ord LIMIT 6",
            (exam_slug, category or "", category or ""),
        ).fetchall()
        for row in rows:
            if int(row["item_count"] or 0) > 0:
                add(_exam_card(dict(row), "Related exam"))
            if len(out) >= 1:
                break

    if exam_slug and kind in ("topic", "subject"):
        ex = conn.execute("SELECT slug, title, category FROM catalog.exams WHERE slug = %s", (exam_slug,)).fetchone()
        if ex:
            add({"kind": "exam", "exam_slug": str(ex["slug"]), "title": str(ex["title"]),
                 "category": ex.get("category") or "", "reason": "Continue with the full exam mix"})

    wrong = conn.execute(
        "SELECT count(DISTINCT i.topic_id)::int AS c FROM prep_item_history h "
        "JOIN catalog.items i ON i.id = h.catalog_item_id WHERE h.wrong_count > 0 AND i.status = 'approved'"
    ).fetchone()
    if int(wrong["c"] or 0) > 0:
        add({"kind": "weak", "title": "Review my mistakes", "reason": "Topics you have missed",
             "topic_count": int(wrong["c"] or 0)})

    if kind not in ("mixed", "random"):
        add({"kind": "mixed", "title": "Mixed practice", "reason": "All topics together"})

    return out[:5]


def _enqueue_refill(conn: Any, scope: Dict[str, Any]) -> Optional[int]:
    if str(scope.get("kind") or "") == "previous_year":
        return None
    try:
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": scope},
            priority=90,
            dedupe_key=_scope_refill_key(scope),
            conn=conn,
        )
        return int(task["id"])
    except Exception:
        return None


# ── Public operations ─────────────────────────────────────────────────────────

def _clamp_text(value: Any, limit: int = 200) -> str:
    return _clean_text(value, limit)


def home() -> Dict[str, Any]:
    _ensure_catalog()
    with _connect() as conn:
        sessions = conn.execute(
            "SELECT ps.*, "
            "(SELECT count(*) FROM prep_session_items psi WHERE psi.session_id = ps.id AND psi.answered_at IS NOT NULL)::int AS answered, "
            "(SELECT count(*) FROM prep_session_items psi WHERE psi.session_id = ps.id AND psi.answered_at IS NOT NULL AND psi.correct)::int AS correct "
            "FROM prep_sessions ps WHERE ps.status = 'active' ORDER BY ps.last_active_at DESC LIMIT 3"
        ).fetchall()
        subject_rows = conn.execute(
            "SELECT s.id, s.slug, s.title, s.ord, "
            "COUNT(DISTINCT t.id) FILTER (WHERE t.status = 'active')::int AS topic_count, "
            "COUNT(i.id) FILTER (WHERE i.status = 'approved')::int AS item_count "
            "FROM catalog.subjects s LEFT JOIN catalog.topics t ON t.subject_id = s.id "
            "LEFT JOIN catalog.items i ON i.topic_id = t.id "
            "GROUP BY s.id ORDER BY s.ord, s.id"
        ).fetchall()
        exam_rows = conn.execute(
            "SELECT e.id, e.slug, e.title, e.category, e.kind, e.description, e.ord, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "WHERE i.status = 'approved' AND t.subject_id IN "
            "(SELECT subject_id FROM catalog.exam_subjects es WHERE es.exam_id = e.id))::int AS item_count, "
            "(SELECT count(DISTINCT t.id) FROM catalog.topics t JOIN catalog.items i ON i.topic_id = t.id "
            "WHERE i.status = 'approved' AND t.subject_id IN "
            "(SELECT subject_id FROM catalog.exam_subjects es WHERE es.exam_id = e.id))::int AS topic_count, "
            "(SELECT count(*) FROM catalog.previous_year_papers p WHERE p.exam_slug = e.slug "
            "AND p.status = 'published')::int AS paper_count, "
            "(SELECT count(*) FROM catalog.exam_syllabi sy WHERE sy.exam_slug = e.slug "
            "AND sy.active)::int AS syllabus_count "
            "FROM catalog.exams e ORDER BY e.ord, e.id"
        ).fetchall()
        exam_subjects = conn.execute(
            "SELECT es.exam_id, s.id, s.slug, s.title, s.ord, es.ord AS exam_ord, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "WHERE t.subject_id = s.id AND i.status = 'approved')::int AS item_count, "
            "(SELECT count(DISTINCT t.id) FROM catalog.topics t JOIN catalog.items i ON i.topic_id = t.id "
            "WHERE t.subject_id = s.id AND i.status = 'approved')::int AS topic_count "
            "FROM catalog.exam_subjects es JOIN catalog.subjects s ON s.id = es.subject_id ORDER BY es.exam_id, es.ord, s.ord"
        ).fetchall()
        by_exam: Dict[int, List[Dict[str, Any]]] = {}
        for row in exam_subjects:
            by_exam.setdefault(int(row["exam_id"]), []).append({
                "id": int(row["id"]), "slug": row["slug"], "title": row["title"],
                "item_count": int(row["item_count"] or 0), "topic_count": int(row["topic_count"] or 0),
            })
        subjects = [{
            "id": int(r["id"]), "slug": r["slug"], "title": r["title"], "ord": int(r["ord"] or 0),
            "topic_count": int(r["topic_count"] or 0), "item_count": int(r["item_count"] or 0),
        } for r in subject_rows]
        topic_rows = conn.execute(
            "SELECT t.id, t.slug, t.title, t.subject_id, t.ord, s.slug AS subject_slug, s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE t.status = 'active' ORDER BY s.ord, s.id, t.ord, t.id"
        ).fetchall()
        topics = [{
            "id": int(r["id"]), "slug": r["slug"], "title": r["title"],
            "subject_id": int(r["subject_id"]), "subject_slug": r["subject_slug"],
            "subject_title": r["subject_title"] or "", "ord": int(r["ord"] or 0),
            "item_count": int(r["item_count"] or 0),
        } for r in topic_rows if int(r["item_count"] or 0) > 0]
        exams = []
        for r in exam_rows:
            exams.append({
                "id": int(r["id"]), "slug": r["slug"], "title": r["title"], "category": r["category"] or "",
                "kind": r["kind"] or "exam", "description": r["description"] or "", "ord": int(r["ord"] or 0),
                "item_count": int(r["item_count"] or 0), "topic_count": int(r["topic_count"] or 0),
                "paper_count": int(r["paper_count"] or 0),
                "syllabus_count": int(r["syllabus_count"] or 0),
                "has_syllabus": int(r["syllabus_count"] or 0) > 0,
                "subjects": by_exam.get(int(r["id"]), []),
            })
        pool = conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'approved')::int AS items, "
            "(SELECT count(*) FROM catalog.topics WHERE status = 'active')::int AS topics FROM catalog.items"
        ).fetchone()
        pyq_row = conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'published')::int AS papers, "
            "COALESCE(sum(item_count) FILTER (WHERE status = 'published'), 0)::int AS questions, "
            "count(DISTINCT exam_slug) FILTER (WHERE status = 'published')::int AS exams "
            "FROM catalog.previous_year_papers"
        ).fetchone()
        return {
            "ok": True,
            "active_sessions": [_session_public(dict(r)) for r in sessions],
            "exams": exams,
            "subjects": subjects,
            "topics": topics,
            "pool": {"items": int(pool["items"] or 0), "topics": int(pool["topics"] or 0)},
            "previous_year": {
                "papers": int((pyq_row or {}).get("papers") or 0),
                "questions": int((pyq_row or {}).get("questions") or 0),
                "exams": int((pyq_row or {}).get("exams") or 0),
            },
            "batch_size": batch_size(),
            "enabled": True,
        }


def exam_detail(slug: Any) -> Dict[str, Any]:
    _ensure_catalog()
    clean = str(slug or "").strip().lower()
    if not _SLUG_RE.fullmatch(clean):
        raise PrepError(404, "exam_not_found", "Exam not found.")
    with _connect() as conn:
        erow = conn.execute("SELECT * FROM catalog.exams WHERE slug = %s", (clean,)).fetchone()
        if not erow:
            raise PrepError(404, "exam_not_found", "Exam not found.")
        exam = {
            "id": int(erow["id"]), "slug": erow["slug"], "title": erow["title"],
            "category": erow["category"] or "", "kind": erow["kind"] or "exam",
            "description": erow["description"] or "",
        }
        subject_rows = conn.execute(
            "SELECT s.id, s.slug, s.title, s.ord, es.ord AS exam_ord, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "WHERE t.subject_id = s.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.exam_subjects es JOIN catalog.subjects s ON s.id = es.subject_id "
            "WHERE es.exam_id = %s ORDER BY es.ord, s.ord, s.id",
            (int(erow["id"]),),
        ).fetchall()
        topic_rows = conn.execute(
            "SELECT t.id, t.slug, t.title, t.scope_summary, t.subject_id, s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE t.status = 'active' AND t.subject_id IN "
            "(SELECT subject_id FROM catalog.exam_subjects WHERE exam_id = %s) "
            "ORDER BY s.ord, t.ord, t.id",
            (int(erow["id"]),),
        ).fetchall()
        topics_by_subject: Dict[int, List[Dict[str, Any]]] = {}
        for row in topic_rows:
            topics_by_subject.setdefault(int(row["subject_id"]), []).append({
                "id": int(row["id"]), "slug": row["slug"], "title": row["title"],
                "scope_summary": row["scope_summary"] or "", "subject_id": int(row["subject_id"]),
                "subject_title": row["subject_title"] or "", "item_count": int(row["item_count"] or 0),
                "exam_slug": clean,
            })
        subjects = []
        for row in subject_rows:
            sid = int(row["id"])
            subjects.append({
                "id": sid, "slug": row["slug"], "title": row["title"],
                "item_count": int(row["item_count"] or 0),
                "topics": topics_by_subject.get(sid, []),
            })
        exam["subjects"] = subjects
        exam["item_count"] = sum(s["item_count"] for s in subjects)
        try:
            import exam_directory

            exam["blueprint"] = exam_directory.blueprint_for_slug(conn, clean)
        except Exception as exc:
            print("[prep] exam blueprint failed: %r" % (exc,), flush=True)
            exam["blueprint"] = None
        try:
            import exam_analysis

            exam["analysis"] = exam_analysis.analyze_exam(conn, clean)
        except Exception as exc:
            print("[prep] exam analysis failed: %r" % (exc,), flush=True)
            exam["analysis"] = None
        return {"ok": True, "exam": exam}


def exam_analysis_view(slug: Any) -> Dict[str, Any]:
    """Syllabus and question paper analysis for one exam area."""
    _ensure_catalog()
    clean = str(slug or "").strip().lower()
    if not _SLUG_RE.fullmatch(clean):
        raise PrepError(404, "exam_not_found", "Exam not found.")
    import exam_analysis

    with _connect() as conn:
        analysis = exam_analysis.analyze_exam(conn, clean)
    if not analysis:
        raise PrepError(404, "exam_not_found", "Exam not found.")
    return analysis


def search(query: Any) -> Dict[str, Any]:
    _ensure_catalog()
    q = _clean_text(query, 80)
    if not q:
        return {"ok": True, "q": "", "results": {"exams": [], "subjects": [], "topics": []}}
    like = "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _connect() as conn:
        exams = conn.execute(
            "SELECT e.slug, e.title, e.category, e.kind, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "WHERE i.status = 'approved' AND t.subject_id IN "
            "(SELECT subject_id FROM catalog.exam_subjects es WHERE es.exam_id = e.id))::int AS item_count "
            "FROM catalog.exams e WHERE lower(e.title) LIKE %s OR lower(e.slug) LIKE %s "
            "ORDER BY e.ord, e.id LIMIT 6",
            (like, like),
        ).fetchall()
        subjects = conn.execute(
            "SELECT s.id, s.slug, s.title, "
            "(SELECT count(*) FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
            "WHERE t.subject_id = s.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.subjects s WHERE lower(s.title) LIKE %s OR lower(s.slug) LIKE %s "
            "ORDER BY s.ord, s.id LIMIT 6",
            (like, like),
        ).fetchall()
        topics = conn.execute(
            "SELECT t.id, t.slug, t.title, t.scope_summary, t.subject_id, s.slug AS subject_slug, "
            "s.title AS subject_title, "
            "(SELECT count(*) FROM catalog.items i WHERE i.topic_id = t.id AND i.status = 'approved')::int AS item_count "
            "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE t.status = 'active' AND (lower(t.title) LIKE %s OR lower(t.slug) LIKE %s OR lower(s.title) LIKE %s) "
            "ORDER BY t.ord, t.id LIMIT 10",
            (like, like, like),
        ).fetchall()
    return {
        "ok": True,
        "q": q,
        "results": {
            "exams": [{"slug": r["slug"], "title": r["title"], "category": r["category"] or "",
                       "kind": r["kind"] or "exam", "item_count": int(r["item_count"] or 0)} for r in exams],
            "subjects": [{"id": int(r["id"]), "slug": r["slug"], "title": r["title"],
                          "item_count": int(r["item_count"] or 0)} for r in subjects],
            "topics": [{"id": int(r["id"]), "slug": r["slug"], "title": r["title"],
                        "scope_summary": r["scope_summary"] or "", "subject_id": int(r["subject_id"]),
                        "subject_slug": r["subject_slug"], "subject_title": r["subject_title"] or "",
                        "item_count": int(r["item_count"] or 0)} for r in topics],
        },
    }


def current_affairs_overview(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dedicated current-affairs shelf: archive and fresh questions with time filters."""
    _ensure_catalog()
    raw = dict(params) if isinstance(params, dict) else {}
    norm = _normalize_affairs_filters(raw)
    if not norm.get("period"):
        norm["period"] = "recent"
    start, end, label, today = _affairs_bounds(norm, default_period="recent")
    where = [
        "i.status = 'approved'",
        "i.format IN %s" % _SERVABLE_FORMAT_SQL,
        "s.slug = %s",
    ]
    sql_params: List[Any] = [CURRENT_AFFAIRS_SUBJECT_SLUG]
    if start:
        where.append("i.as_of_date IS NOT NULL AND i.as_of_date >= %s::date")
        sql_params.append(start)
    if end:
        where.append("i.as_of_date IS NOT NULL AND i.as_of_date <= %s::date")
        sql_params.append(end)
    else:
        where.append("(i.as_of_date IS NULL OR i.as_of_date <= %s::date)")
        sql_params.append(today)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT i.id, i.stem, i.options, i.difficulty, i.cognitive, i.as_of_date, "
            "t.title AS topic_title, t.slug AS topic_slug, s.title AS subject_title "
            "FROM catalog.items i "
            "JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE " + " AND ".join(where) + " "
            "ORDER BY i.as_of_date DESC NULLS LAST, i.id DESC LIMIT 300",
            tuple(sql_params),
        ).fetchall()
        year_rows = conn.execute(
            "SELECT EXTRACT(YEAR FROM i.as_of_date)::int AS year, count(*)::int AS c "
            "FROM catalog.items i "
            "JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE i.status = 'approved' AND i.format IN %s AND s.slug = %%s "
            "AND i.as_of_date IS NOT NULL GROUP BY 1 ORDER BY 1 DESC" % _SERVABLE_FORMAT_SQL,
            (CURRENT_AFFAIRS_SUBJECT_SLUG,),
        ).fetchall()
        recent_start, recent_end = _current_affairs_window()
        recent_row = conn.execute(
            "SELECT count(*)::int AS c FROM catalog.items i "
            "JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE i.status = 'approved' AND i.format IN %s AND s.slug = %%s "
            "AND i.as_of_date IS NOT NULL AND i.as_of_date BETWEEN %%s::date AND %%s::date" % _SERVABLE_FORMAT_SQL,
            (CURRENT_AFFAIRS_SUBJECT_SLUG, recent_start, recent_end),
        ).fetchone()
    years = [
        {"year": str(int(r["year"])), "count": int(r["c"] or 0)}
        for r in (year_rows or []) if r.get("year") is not None
    ]
    items: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for row in rows:
        options = row.get("options") if isinstance(row.get("options"), list) else []
        as_of = row.get("as_of_date")
        day = as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of or "")[:10]
        slug = ""
        try:
            slug = mcq_public.public_slug_for_row(row, stem=row.get("stem"), options=options)
        except Exception:
            slug = ""
        counts[day] = counts.get(day, 0) + 1
        items.append({
            "item_id": int(row["id"]),
            "stem": _clean_dashes(row.get("stem") or "")[:1000],
            "difficulty": _clean_text(row.get("difficulty") or "medium", 40),
            "cognitive": _clean_text(row.get("cognitive") or "recall", 40),
            "as_of_date": day,
            "topic": _clean_text(row.get("topic_title") or "", 180),
            "topic_slug": _clean_text(row.get("topic_slug") or "", 120),
            "subject": _clean_text(row.get("subject_title") or "", 180),
            "slug": slug,
            "public_url": ("/site/mcq/%s/" % slug) if slug else "",
        })
    return {
        "ok": True,
        "period": norm.get("period") or "recent",
        "label": label,
        "today": today,
        "filters": norm,
        "window": {
            "start": start or "",
            "end": end or "",
            "days": CURRENT_AFFAIRS_WINDOW_DAYS if norm.get("period") == "recent" else None,
        },
        "count": len(items),
        "counts": counts,
        "years": years,
        "total_count": sum(y["count"] for y in years),
        "recent_count": int((recent_row or {}).get("c") or 0),
        "items": items,
    }


def previous_year_overview(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dedicated previous-year question papers shelf grouped by exam and year."""
    _ensure_catalog()
    raw = dict(params) if isinstance(params, dict) else {}
    exam_filter = str(raw.get("exam_slug") or raw.get("exam") or "").strip().lower()
    year_filter = str(raw.get("year") or "").strip()
    paper_filter = str(raw.get("paper_slug") or "").strip().lower()
    if exam_filter and not _SLUG_RE.fullmatch(exam_filter):
        raise PrepError(400, "invalid_request", "exam_slug is not valid.")
    if year_filter and (not re.fullmatch(r"\d{4}", year_filter) or not 1900 <= int(year_filter) <= 2100):
        raise PrepError(400, "invalid_request", "year must be a four-digit year.")
    if paper_filter and not _SLUG_RE.fullmatch(paper_filter):
        raise PrepError(400, "invalid_request", "paper_slug is not valid.")
    where = ["status = 'published'", "item_count > 0"]
    sql_params: List[Any] = []
    if exam_filter:
        where.append("exam_slug = %s")
        sql_params.append(exam_filter)
    if year_filter:
        where.append("year = %s")
        sql_params.append(int(year_filter))
    if paper_filter:
        where.append("slug = %s")
        sql_params.append(paper_filter)
    with _connect() as conn:
        paper_rows = conn.execute(
            "SELECT slug, exam_slug, exam_title, exam_category, year, paper_title, item_count, "
            "question_count, source_url, source_site FROM catalog.previous_year_papers WHERE "
            + " AND ".join(where) + " ORDER BY year DESC, exam_slug ASC, id DESC",
            tuple(sql_params),
        ).fetchall()
        item_where = [
            "i.status = 'approved'",
            "i.format = 'single_best'",
            "i.source_ref->>'kind' = 'previous_year'",
        ]
        item_params: List[Any] = []
        if exam_filter:
            item_where.append("i.payload->'previous_year'->>'exam_slug' = %s")
            item_params.append(exam_filter)
        if year_filter:
            item_where.append("i.payload->'previous_year'->>'year' = %s")
            item_params.append(year_filter)
        if paper_filter:
            item_where.append("i.payload->'previous_year'->>'paper_slug' = %s")
            item_params.append(paper_filter)
        item_rows = conn.execute(
            "SELECT i.id, i.stem, i.options, i.difficulty, i.cognitive, i.source_ref, i.payload, "
            "t.title AS topic_title, t.slug AS topic_slug, s.title AS subject_title "
            "FROM catalog.items i "
            "JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE " + " AND ".join(item_where) + " ORDER BY i.id DESC LIMIT 80",
            tuple(item_params),
        ).fetchall()
        try:
            import exam_analysis

            all_exam_slugs = sorted({str(r["exam_slug"] or "") for r in paper_rows if r.get("exam_slug")})
            insights = exam_analysis.insights_for_exams(conn, all_exam_slugs)
        except Exception:
            insights = {}
    exams_by_slug: Dict[str, Dict[str, Any]] = {}
    years_by_exam: Dict[str, Dict[int, Dict[str, Any]]] = {}
    flat_papers: List[Dict[str, Any]] = []
    total_questions = 0
    years_seen = set()
    for row in paper_rows:
        slug = str(row["slug"] or "")
        exam_slug = str(row["exam_slug"] or "")
        year = int(row["year"] or 0)
        count = int(row.get("item_count") or 0)
        total_questions += count
        years_seen.add(year)
        paper = {
            "slug": slug,
            "title": _clean_text(row.get("paper_title") or "Previous year paper", 200),
            "year": year,
            "exam_slug": exam_slug,
            "exam_title": _clean_text(row.get("exam_title") or exam_slug.replace("-", " ").title(), 160),
            "category": _clean_text(row.get("exam_category") or "", 80),
            "question_count": count,
            "parsed_count": int(row.get("question_count") or 0),
            "source_url": str(row.get("source_url") or "")[:600],
            "source_site": _clean_text(row.get("source_site") or "", 120),
            "writeup_url": ("/site" + mcq_public.paper_url(slug)) if slug else "",
        }
        flat_papers.append(paper)
        exam_entry = exams_by_slug.get(exam_slug)
        if exam_entry is None:
            exam_entry = {
                "slug": exam_slug,
                "title": _clean_text(row.get("exam_title") or exam_slug.replace("-", " ").title(), 160),
                "category": _clean_text(row.get("exam_category") or "", 80),
                "paper_count": 0,
                "question_count": 0,
                "years": [],
                "insight": insights.get(exam_slug) or {},
            }
            exams_by_slug[exam_slug] = exam_entry
            years_by_exam[exam_slug] = {}
        exam_entry["paper_count"] += 1
        exam_entry["question_count"] += count
        year_entry = years_by_exam[exam_slug].get(year)
        if year_entry is None:
            year_entry = {"year": str(year), "paper_count": 0, "question_count": 0, "papers": []}
            years_by_exam[exam_slug][year] = year_entry
        year_entry["paper_count"] += 1
        year_entry["question_count"] += count
        year_entry["papers"].append(paper)
    for exam_slug, exam_entry in exams_by_slug.items():
        exam_entry["years"] = [
            years_by_exam[exam_slug][year] for year in sorted(years_by_exam[exam_slug], reverse=True)
        ]
    ordered_exams = sorted(
        exams_by_slug.values(), key=lambda e: (-int(e.get("question_count") or 0), str(e.get("title") or "")),
    )
    items: List[Dict[str, Any]] = []
    for row in item_rows:
        options = row.get("options") if isinstance(row.get("options"), list) else []
        pyq = (row.get("payload") or {}).get("previous_year") if isinstance(row.get("payload"), dict) else {}
        pyq = pyq if isinstance(pyq, dict) else {}
        slug = ""
        try:
            slug = mcq_public.public_slug_for_item(row.get("stem"), options)
        except Exception:
            slug = ""
        items.append({
            "item_id": int(row["id"]),
            "stem": _clean_dashes(row.get("stem") or "")[:1000],
            "difficulty": _clean_text(row.get("difficulty") or "medium", 40),
            "cognitive": _clean_text(row.get("cognitive") or "recall", 40),
            "year": str(pyq.get("year") or ""),
            "exam_slug": _clean_text(pyq.get("exam_slug") or "", 80),
            "exam_title": _clean_text(pyq.get("exam_title") or "", 160),
            "paper_slug": _clean_text(pyq.get("paper_slug") or "", 120),
            "paper_title": _clean_text(pyq.get("paper_title") or "", 200),
            "question_no": pyq.get("question_no"),
            "topic": _clean_text(row.get("topic_title") or "", 180),
            "topic_slug": _clean_text(row.get("topic_slug") or "", 120),
            "subject": _clean_text(row.get("subject_title") or "", 180),
            "slug": slug,
            "public_url": ("/site/mcq/%s/" % slug) if slug else "",
        })
    return {
        "ok": True,
        "filters": {"exam_slug": exam_filter, "year": year_filter, "paper_slug": paper_filter},
        "totals": {
            "exams": len(ordered_exams),
            "papers": len(flat_papers),
            "questions": total_questions,
            "years": len(years_seen),
        },
        "exams": ordered_exams,
        "papers": flat_papers,
        "items": items,
    }


def start_session(scope_input: Any, limit: Any = None) -> Dict[str, Any]:
    _ensure_catalog()
    batch = _clamp_limit(limit)
    with _connect() as conn:
        with conn.transaction():
            scope = _resolve_scope(conn, scope_input)
            sid = uuid.uuid4()
            conn.execute(
                "INSERT INTO prep_sessions (id, scope, scope_kind, title, exam_slug, subject_id, topic_id) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (sid, history_db._jsonb(scope), scope["kind"], scope.get("title") or "Practice",
                 scope.get("exam_slug") or "", scope.get("subject_id"), scope.get("topic_id")),
            )
            new_ords = _claim_batch(conn, sid, scope, batch)
            questions = _unanswered_questions(conn, str(sid), new_ords) if new_ords else []
            exhausted = len(questions) == 0
            suggestions: List[Dict[str, Any]] = []
            refill_task = None
            if exhausted:
                suggestions = _suggestions(conn, scope)
                refill_task = _enqueue_refill(conn, scope)
            row = _session_row(conn, str(sid))
            return {
                "ok": True,
                "session": _session_public(row),
                "questions": questions,
                "content": _scope_content(conn, scope),
                "exhausted": exhausted,
                "suggestions": suggestions,
                "refill_requested": bool(refill_task),
                "refill_task_id": refill_task,
            }


def next_batch(session_id: Any, limit: Any = None) -> Dict[str, Any]:
    _ensure_catalog()
    sid = _require_session_id(session_id)
    batch = _clamp_limit(limit)
    with _connect() as conn:
        with conn.transaction():
            row = _session_row(conn, sid, lock=True)
            if (row.get("status") or "active") != "active":
                raise PrepError(409, "session_ended", "This session has ended. Continue it to keep practising.")
            scope = row.get("scope") if isinstance(row.get("scope"), dict) else {}
            new_ords = _claim_batch(conn, sid, scope, batch)
            questions = _unanswered_questions(conn, sid, new_ords) if new_ords else []
            exhausted = len(questions) == 0
            suggestions: List[Dict[str, Any]] = []
            refill_task = None
            if exhausted:
                suggestions = _suggestions(conn, scope)
                refill_task = _enqueue_refill(conn, scope)
            conn.execute(
                "UPDATE prep_sessions SET updated_at = now(), last_active_at = now() WHERE id = %s", (sid,)
            )
            updated = _session_row(conn, sid)
            return {
                "ok": True,
                "session": _session_public(updated),
                "questions": questions,
                "content": _scope_content(conn, scope),
                "exhausted": exhausted,
                "suggestions": suggestions,
                "refill_requested": bool(refill_task),
                "refill_task_id": refill_task,
            }


def current_session(session_id: Any) -> Dict[str, Any]:
    _ensure_catalog()
    sid = _require_session_id(session_id)
    with _connect() as conn:
        row = _session_row(conn, sid)
        questions = _unanswered_questions(conn, sid)
        scope = row.get("scope") if isinstance(row.get("scope"), dict) else {}
        return {
            "ok": True,
            "session": _session_public(row),
            "questions": questions,
            "content": _scope_content(conn, scope),
            "needs_next": len(questions) == 0,
        }



def coach_dossier(session_id: Any, ord_value: Any, item_id: Any) -> Dict[str, Any]:
    """Return the authoritative open-question dossier for the Ask Zivo coach.

    The browser sends only session_id, ord and item_id. The server looks up the
    official stem, display-ordered options, correct answer, option notes,
    takeaway, source and the learner's actual answered state from Postgres, so
    the coach always grounds on canonical data and never trusts client copy.
    """
    _ensure_catalog()
    sid = _require_session_id(session_id)
    try:
        ord_i = int(ord_value)
        item_i = int(item_id)
    except (TypeError, ValueError):
        raise PrepError(400, "invalid_request", "ord and item_id are required.")
    if isinstance(ord_value, bool) or isinstance(item_id, bool) or ord_i < 0 or item_i <= 0:
        raise PrepError(400, "invalid_request", "ord and item_id are invalid.")
    with _connect() as conn:
        row = conn.execute(
            "SELECT psi.ord, psi.catalog_item_id, psi.option_order, psi.correct_display, "
            "psi.response, psi.correct AS stored_correct, psi.answered_at, "
            "ps.title AS session_title, ps.scope_kind, "
            "ci.format, ci.stem, ci.options, ci.answer, ci.explanation, ci.source_ref, ci.payload, "
            "ci.difficulty, ci.cognitive, ci.topic_id, t.title AS topic_title, t.slug AS topic_slug, "
            "t.subject_id, s.title AS subject_title "
            "FROM prep_session_items psi "
            "JOIN prep_sessions ps ON ps.id = psi.session_id "
            "JOIN catalog.items ci ON ci.id = psi.catalog_item_id "
            "JOIN catalog.topics t ON t.id = ci.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE psi.session_id = %s AND psi.ord = %s AND psi.catalog_item_id = %s",
            (sid, ord_i, item_i),
        ).fetchone()
        if not row:
            raise PrepError(409, "context_changed",
                            "The question changed. Ask again and I will use the new one.")
        fmt = str(row.get("format") or "single_best").strip().lower() or "single_best"
        kind = mcq_formats.answer_kind(fmt)
        raw_options = row.get("options") if isinstance(row.get("options"), list) else []
        order = row.get("option_order") if isinstance(row.get("option_order"), list) else list(range(len(raw_options)))
        display_options = []
        for idx in order:
            try:
                display_options.append(_clean_dashes(raw_options[int(idx)])[:700])
            except Exception:
                display_options.append("")
        if kind != "numeric":
            while len(display_options) < 4:
                display_options.append("")
        explanation = row.get("explanation") if isinstance(row.get("explanation"), dict) else {}
        notes = explanation.get("option_notes") if isinstance(explanation.get("option_notes"), list) else []
        display_notes = []
        for idx in order:
            try:
                display_notes.append(_clean_text(notes[int(idx)] or "", 600))
            except Exception:
                display_notes.append("")
        correct_display = row.get("correct_display")
        response = row.get("response")
        answered = row.get("answered_at") is not None and response is not None
        correct_indices: List[int] = []
        chosen_indices: List[int] = []
        correct_value: Optional[float] = None
        tolerance: Optional[float] = None
        chosen_value: Optional[float] = None
        if kind == "numeric":
            pair = mcq_formats.numeric_answer(correct_display)
            if pair is not None:
                correct_value, tolerance = pair
            if answered and not isinstance(response, bool):
                try:
                    chosen_value = float(response)
                except (TypeError, ValueError):
                    chosen_value = None
            correct_index = None
            chosen_index = None
            correct_option = mcq_formats.format_numeric(correct_value) if correct_value is not None else ""
            chosen_option = mcq_formats.format_numeric(chosen_value) if chosen_value is not None else ""
        else:
            if isinstance(correct_display, list):
                correct_indices = sorted(
                    int(x) for x in correct_display
                    if not isinstance(x, bool) and isinstance(x, (int, float))
                    and 0 <= int(x) < len(display_options)
                )
            elif correct_display is not None and not isinstance(correct_display, bool):
                try:
                    cd = int(correct_display)
                except (TypeError, ValueError):
                    cd = 0
                if not 0 <= cd < len(display_options):
                    cd = 0
                correct_indices = [cd]
            if not correct_indices:
                correct_indices = [0]
            if answered:
                if isinstance(response, list):
                    chosen_indices = sorted(
                        int(x) for x in response
                        if not isinstance(x, bool) and isinstance(x, (int, float))
                        and 0 <= int(x) < len(display_options)
                    )
                elif response is not None and not isinstance(response, bool):
                    try:
                        ci = int(response)
                    except (TypeError, ValueError):
                        ci = -1
                    if 0 <= ci < len(display_options):
                        chosen_indices = [ci]
            correct_index = correct_indices[0] if kind == "single" else None
            chosen_index = chosen_indices[0] if kind == "single" and len(chosen_indices) == 1 else None
            if kind == "single":
                correct_option = display_options[correct_index] if correct_index is not None and 0 <= correct_index < len(display_options) else ""
                chosen_option = (display_options[chosen_index] if chosen_index is not None and 0 <= chosen_index < len(display_options) else "")
            else:
                correct_option = "; ".join(
                    display_options[idx] for idx in correct_indices if 0 <= idx < len(display_options)
                )
                chosen_option = "; ".join(
                    display_options[idx] for idx in chosen_indices if 0 <= idx < len(display_options)
                )
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        source_ref = row.get("source_ref") if isinstance(row.get("source_ref"), dict) else {}
        public_slug = ""
        try:
            public_slug = mcq_public.public_slug_for_row(row, stem=row.get("stem"), options=raw_options)
        except Exception:
            public_slug = ""
        return {
            "ord": int(row["ord"]),
            "item_id": int(row["catalog_item_id"]),
            "qno": "%02d" % (int(row["ord"]) + 1),
            "session_id": sid,
            "session_title": _clean_text(row.get("session_title") or "Practice", 160) or "Practice",
            "scope_kind": _clean_text(row.get("scope_kind") or "mixed", 40),
            "topic": _clean_text(row.get("topic_title") or "General", 180),
            "subject": _clean_text(row.get("subject_title") or "General", 180),
            "difficulty": _clean_text(row.get("difficulty") or "medium", 40),
            "cognitive": _clean_text(row.get("cognitive") or "recall", 40),
            "format": fmt,
            "input_mode": mcq_formats.input_mode(fmt),
            "stem": _clean_dashes(row.get("stem") or "")[:2400],
            "passage": item_content.payload_passage(payload),
            "options": display_options,
            "option_notes": display_notes,
            "correct_index": correct_index,
            "correct_indices": correct_indices,
            "correct_option": correct_option,
            "correct_value": correct_value,
            "tolerance": tolerance,
            "answered": bool(answered),
            "chosen_index": chosen_index,
            "chosen_indices": chosen_indices,
            "chosen_value": chosen_value,
            "chosen_option": chosen_option,
            "chosen_correct": (bool(row.get("stored_correct")) if answered else None),
            "core": _clean_text(explanation.get("core") or "", 1200),
            "takeaway": _clean_text(explanation.get("takeaway") or "", 600),
            "citation": _clean_dashes(source_ref.get("label") or source_ref.get("citation") or "")[:300],
            "source": _source_public(source_ref, row.get("topic_slug") or ""),
            "code": _clean_dashes(payload.get("code") or "")[:2400],
            "language": _clean_text(payload.get("language") or "", 40),
            "public_url": ("/site/mcq/%s/" % public_slug) if public_slug else "",
        }

def answer_question(session_id: Any, data: Any) -> Dict[str, Any]:
    _ensure_catalog()
    sid = _require_session_id(session_id)
    if not isinstance(data, dict):
        raise PrepError(400, "invalid_request", "Body must be an object.")
    try:
        ord_i = int(data.get("ord"))
    except (TypeError, ValueError):
        raise PrepError(400, "invalid_request", "ord is required.")
    if isinstance(data.get("ord"), bool) or ord_i < 0:
        raise PrepError(400, "invalid_request", "ord is invalid.")
    raw_choice = data.get("choice")
    elapsed_raw = data.get("elapsed_ms")
    try:
        elapsed = int(elapsed_raw) if elapsed_raw is not None else 0
    except (TypeError, ValueError):
        elapsed = 0
    elapsed = max(0, min(elapsed, 30 * 60 * 1000))
    with _connect() as conn:
        with conn.transaction():
            session = _session_row(conn, sid, lock=True)
            if (session.get("status") or "active") != "active":
                raise PrepError(409, "session_ended", "This session has ended. Continue it to keep practising.")
            row = conn.execute(
                "SELECT psi.ord, psi.option_order, psi.correct_display, psi.response, psi.answered_at, "
                "psi.correct AS stored_correct, "
                "psi.catalog_item_id, ci.format, ci.stem, ci.options, ci.answer, ci.explanation, ci.source_ref, "
                "ci.topic_id, t.title AS topic_title, t.slug AS topic_slug "
                "FROM prep_session_items psi JOIN catalog.items ci ON ci.id = psi.catalog_item_id "
                "JOIN catalog.topics t ON t.id = ci.topic_id "
                "WHERE psi.session_id = %s AND psi.ord = %s",
                (sid, ord_i),
            ).fetchone()
            if not row:
                raise PrepError(404, "question_not_found", "Question not found in this session.")
            fmt = str(row.get("format") or "single_best").strip().lower() or "single_best"
            spec = mcq_formats.get_format(fmt)
            if spec is None or not spec.enabled:
                raise PrepError(409, "invalid_item", "This question is malformed and cannot be graded.")
            kind = mcq_formats.answer_kind(fmt)
            options = row.get("options") if isinstance(row.get("options"), list) else []
            if kind != "numeric" and len(options) not in (4, 5):
                raise PrepError(409, "invalid_item", "This question is malformed and cannot be graded.")
            if raw_choice is None:
                if kind == "numeric":
                    raise PrepError(400, "invalid_request", "Type a numeric answer.")
                raise PrepError(400, "invalid_request", "Select an option to answer.")
            option_count = len(options) if kind != "numeric" else 0
            try:
                response = mcq_formats.normalize_response(fmt, raw_choice, option_count=option_count)
            except ValueError as exc:
                msg = str(exc)
                if kind == "single":
                    msg = "choice must match an option."
                elif kind == "multi":
                    msg = "choice must be a non-empty list of valid option indexes."
                raise PrepError(400, "invalid_request", msg)
            correct_display = row.get("correct_display")
            if kind == "numeric":
                pair = mcq_formats.numeric_answer(correct_display)
                if pair is None:
                    raise PrepError(409, "invalid_item", "This question is malformed and cannot be graded.")
                correct_display = {"value": pair[0], "tolerance": pair[1]}
            else:
                correct_indices = mcq_formats.answer_indices(correct_display)
                correct_indices = [idx for idx in correct_indices if 0 <= idx < len(options)]
                if not correct_indices or (kind == "single" and len(correct_indices) != 1):
                    raise PrepError(409, "invalid_item", "This question is malformed and cannot be graded.")
                correct_display = correct_indices[0] if kind == "single" else sorted(correct_indices)
            already = row.get("answered_at") is not None and row.get("response") is not None
            if already:
                try:
                    chosen = mcq_formats.normalize_response(
                        fmt, row.get("response"), option_count=option_count,
                    )
                except ValueError:
                    chosen = response
                is_correct = bool(row.get("stored_correct"))
            else:
                chosen = response
                is_correct = mcq_formats.answer_is_correct(fmt, correct_display, chosen)
                conn.execute(
                    "UPDATE prep_session_items SET response = %s, correct = %s, answered_at = now(), elapsed_ms = %s "
                    "WHERE session_id = %s AND ord = %s AND answered_at IS NULL",
                    (history_db._jsonb(chosen), is_correct, elapsed, sid, ord_i),
                )
                conn.execute(
                    "UPDATE prep_item_history SET state = 'answered', answered_at = now(), correct = %s, "
                    "correct_count = correct_count + %s, wrong_count = wrong_count + %s, last_response = %s "
                    "WHERE catalog_item_id = %s",
                    (is_correct, 1 if is_correct else 0, 0 if is_correct else 1,
                     history_db._jsonb(chosen), int(row["catalog_item_id"])),
                )
                conn.execute(
                    "INSERT INTO catalog.item_events (item_id, session_ref, correct, elapsed_ms) VALUES (%s, %s, %s, %s)",
                    (int(row["catalog_item_id"]), sid, is_correct, elapsed),
                )
                if not is_correct and kind == "single":
                    explanation = row.get("explanation") if isinstance(row.get("explanation"), dict) else {}
                    core = _clean_text(explanation.get("core") or "", 1000)
                    original_answer = mcq_formats.answer_indices(row.get("answer"))
                    original_idx = original_answer[0] if original_answer else 0
                    conn.execute(
                        "INSERT INTO review_items (item_key, kind, topic, prompt, options, answer, explanation, card_type) "
                        "VALUES (%s, 'quiz', %s, %s, %s, %s, %s, 'choice') ON CONFLICT (item_key) DO NOTHING",
                        ("catalog:%d" % int(row["catalog_item_id"]),
                         _clamp_text(row.get("topic_title") or "General", 120) or "General",
                         _clamp_text(row.get("stem") or "", 1000),
                         history_db._jsonb([_clean_dashes(o) for o in options]),
                         int(original_idx), core),
                    )
                conn.execute(
                    "UPDATE prep_sessions SET updated_at = now(), last_active_at = now() WHERE id = %s", (sid,)
                )
            explanation = row.get("explanation") if isinstance(row.get("explanation"), dict) else {}
            order = row.get("option_order") if isinstance(row.get("option_order"), list) else list(range(len(options)))
            notes = explanation.get("option_notes") if isinstance(explanation.get("option_notes"), list) else []
            display_notes = []
            for idx in order:
                try:
                    display_notes.append(_clean_text(notes[int(idx)] or "", 500))
                except Exception:
                    display_notes.append("")
            source_ref = row.get("source_ref") if isinstance(row.get("source_ref"), dict) else {}
            public_slug = ""
            try:
                public_slug = mcq_public.public_slug_for_row(row, stem=row.get("stem"), options=options)
            except Exception:
                public_slug = ""
            correct_indices_out = [] if kind == "numeric" else (
                [correct_display] if kind == "single" else list(correct_display)
            )
            chosen_indices_out = [] if kind == "numeric" else (
                [chosen] if kind == "single" else list(chosen)
            )
            updated = _session_row(conn, sid)
            payload_out: Dict[str, Any] = {
                "ok": True,
                "ord": ord_i,
                "item_id": int(row["catalog_item_id"]),
                "format": fmt,
                "input_mode": mcq_formats.input_mode(fmt),
                "slug": public_slug,
                "public_url": ("/site/mcq/%s/" % public_slug) if public_slug else "",
                "correct": bool(is_correct),
                "correct_index": correct_display if kind == "single" else None,
                "chosen_index": chosen if kind == "single" else None,
                "correct_indices": correct_indices_out,
                "chosen_indices": chosen_indices_out,
                "explanation": {
                    "core": _clean_text(explanation.get("core") or "", 1000),
                    "option_notes": display_notes,
                    "takeaway": _clean_text(explanation.get("takeaway") or "", 400),
                },
                "citation": _clean_dashes(source_ref.get("label") or source_ref.get("citation") or "")[:300],
                "source": _source_public(source_ref, row.get("topic_slug") or ""),
                "already_answered": bool(already),
                "session": _session_public(updated),
            }
            if kind == "numeric":
                payload_out.update({
                    "correct_value": correct_display.get("value"),
                    "tolerance": correct_display.get("tolerance"),
                    "chosen_value": chosen,
                })
            return payload_out


def end_session(session_id: Any) -> Dict[str, Any]:
    _ensure_catalog()
    sid = _require_session_id(session_id)
    with _connect() as conn:
        with conn.transaction():
            session = _session_row(conn, sid, lock=True)
            scope = session.get("scope") if isinstance(session.get("scope"), dict) else {}
            rows = conn.execute(
                "SELECT psi.ord, psi.correct, psi.elapsed_ms, psi.answered_at, ci.topic_id, t.title AS topic_title, ci.stem "
                "FROM prep_session_items psi JOIN catalog.items ci ON ci.id = psi.catalog_item_id "
                "JOIN catalog.topics t ON t.id = ci.topic_id "
                "WHERE psi.session_id = %s AND psi.answered_at IS NOT NULL ORDER BY psi.ord",
                (sid,),
            ).fetchall()
            total = len(rows)
            correct = sum(1 for r in rows if r.get("correct"))
            elapsed_sum = sum(int(r.get("elapsed_ms") or 0) for r in rows)
            topics_map: Dict[int, Dict[str, Any]] = {}
            missed: List[Dict[str, Any]] = []
            for r in rows:
                tid = int(r["topic_id"])
                entry = topics_map.setdefault(tid, {
                    "topic_id": tid, "title": r.get("topic_title") or "", "answered": 0, "correct": 0,
                })
                entry["answered"] += 1
                if r.get("correct"):
                    entry["correct"] += 1
                else:
                    missed.append({"ord": int(r["ord"]), "topic_id": tid,
                                   "topic_title": r.get("topic_title") or "",
                                   "stem": _clean_text(r.get("stem") or "", 180)})
            topics = []
            weak = []
            for entry in sorted(topics_map.values(), key=lambda x: (-x["answered"], x["topic_id"])):
                acc = round((entry["correct"] / entry["answered"]) * 100.0, 1) if entry["answered"] else 0.0
                item = dict(entry)
                item["accuracy"] = acc
                topics.append(item)
                if entry["correct"] < entry["answered"]:
                    weak.append(item)
            weak.sort(key=lambda x: (x["accuracy"], -x["answered"], x["topic_id"]))
            if (session.get("status") or "active") == "active":
                conn.execute(
                    "UPDATE prep_sessions SET status = 'ended', ended_at = now(), updated_at = now(), last_active_at = now() WHERE id = %s",
                    (sid,),
                )
            session = _session_row(conn, sid)
            return {
                "ok": True,
                "session": _session_public(session),
                "summary": {
                    "answered": total,
                    "correct": correct,
                    "accuracy": round((correct / total) * 100.0, 1) if total else 0.0,
                    "elapsed_ms": elapsed_sum,
                    "topics": topics,
                    "weak_topics": weak,
                    "missed": missed[:20],
                    "scope": scope,
                },
            }


def continue_session(session_id: Any) -> Dict[str, Any]:
    _ensure_catalog()
    sid = _require_session_id(session_id)
    with _connect() as conn:
        with conn.transaction():
            _session_row(conn, sid, lock=True)
            conn.execute(
                "UPDATE prep_sessions SET status = 'active', ended_at = NULL, updated_at = now(), last_active_at = now() "
                "WHERE id = %s",
                (sid,),
            )
            row = _session_row(conn, sid)
            questions = _unanswered_questions(conn, sid)
            return {
                "ok": True,
                "session": _session_public(row),
                "questions": questions,
                "needs_next": len(questions) == 0,
            }


def report_item(item_id: Any, data: Any) -> Dict[str, Any]:
    _ensure_catalog()
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        raise PrepError(400, "invalid_request", "Invalid question id.")
    if isinstance(item_id, bool) or iid <= 0:
        raise PrepError(400, "invalid_request", "Invalid question id.")
    if not isinstance(data, dict):
        raise PrepError(400, "invalid_request", "Body must be an object.")
    reason = str(data.get("reason_code") or data.get("reason") or "").strip().lower()
    if reason not in VALID_REASONS:
        raise PrepError(400, "invalid_reason", "Choose a valid reason for the report.")
    note = _clean_text(data.get("note"), NOTE_MAX)
    session_ref = str(data.get("session_id") or "").strip()
    if not _UUID_RE.fullmatch(session_ref):
        session_ref = ""
    sid = uuid.uuid4()
    with _connect() as conn:
        with conn.transaction():
            item = conn.execute("SELECT id, status FROM catalog.items WHERE id = %s", (iid,)).fetchone()
            if not item:
                raise PrepError(404, "item_not_found", "That question is no longer available.")
            existing = conn.execute(
                "SELECT r.id, r.status, r.resolution FROM prep_reports pr "
                "JOIN catalog.item_reports r ON r.id = pr.catalog_report_id "
                "WHERE pr.catalog_item_id = %s AND pr.reason_code = %s AND r.status = 'open' "
                "ORDER BY pr.id DESC LIMIT 1",
                (iid, reason),
            ).fetchone()
            if existing:
                return {"ok": True, "report_id": int(existing["id"]), "status": existing["status"],
                        "already_reported": True, "quarantined": False,
                        "resolution": existing.get("resolution") or ""}
            valid_sid = None
            if session_ref:
                srow = conn.execute("SELECT id FROM prep_sessions WHERE id = %s", (session_ref,)).fetchone()
                if srow:
                    valid_sid = session_ref
            rep = conn.execute(
                "INSERT INTO catalog.item_reports (item_id, reason_code, note, status) "
                "VALUES (%s, %s, %s, 'open') RETURNING id, status",
                (iid, reason, note),
            ).fetchone()
            rid = int(rep["id"])
            was_visible = str(item.get("status") or "") == "approved"
            if was_visible:
                conn.execute(
                    "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                    "WHERE id = %s AND status = 'approved'",
                    (iid,),
                )
            conn.execute(
                "INSERT INTO prep_reports (catalog_report_id, catalog_item_id, session_id, reason_code, note) "
                "VALUES (%s, %s, %s, %s, %s)",
                (rid, iid, valid_sid, reason, note),
            )
            catalog_ops.enqueue_task(
                kind="report_triage",
                target={"report_id": rid, "item_id": iid, "reason_code": reason},
                priority=95,
                dedupe_key="report:%d" % rid,
                conn=conn,
            )
            return {"ok": True, "report_id": rid, "status": rep["status"],
                    "already_reported": False, "quarantined": bool(was_visible),
                    "resolution": "pending_triage"}


def health() -> Dict[str, Any]:
    _ensure_catalog()
    return catalog_ops.catalog_health()
