#!/usr/bin/env python3
"""LMS iCalendar feed sync, deadline helpers and busy-block import.

``sync_feed`` extracts the refresh logic previously inline in ``tutor_app``:
ETag/304 support, parse and normalize events, upsert ``lms_events`` preserving
the existing payload shape, diff added/moved/removed events and update feed
metadata including failure backoff. ``upcoming_deadlines`` gives digest and
planning callers a normalized deadline list. ``parse_busy_ics`` turns an ICS
calendar into times-only busy blocks (titles and descriptions are dropped).
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import feed_fetch
import history_db
import learner_style
import study_kit
import tenant

MAX_BUSY_ICS_BYTES = 400 * 1024
MAX_FEED_EVENTS = 500
DEFAULT_SYNC_INTERVAL_SEC = 10800
MIN_SYNC_INTERVAL_SEC = 900
MAX_SYNC_INTERVAL_SEC = 7 * 24 * 3600
FAILURE_BASE_SEC = 600
FAILURE_CAP_SEC = 6 * 3600
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


class IcsTooLargeError(ValueError):
    """Raised when a pasted or uploaded ICS exceeds the 400 KB cap."""


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sync_interval_sec() -> int:
    raw = str(os.environ.get("ZIVO_LMS_SYNC_INTERVAL") or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_SYNC_INTERVAL_SEC
    except (TypeError, ValueError):
        value = DEFAULT_SYNC_INTERVAL_SEC
    return max(MIN_SYNC_INTERVAL_SEC, min(value, MAX_SYNC_INTERVAL_SEC))


def _parse_utc(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value or "").strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
            except ValueError:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _dt_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    da = _parse_utc(a)
    db = _parse_utc(b)
    if da is None or db is None:
        return da is db
    return da == db


def _feed_public(row: Dict[str, Any], event_count: Optional[int] = None) -> Dict[str, Any]:
    if not row:
        return {}
    if event_count is None:
        try:
            event_count = len(row.get("_events") or [])
        except Exception:
            event_count = int(row.get("event_count") or 0)
    try:
        url_masked = history_db._mask_feed_url(row.get("url"))
    except Exception:
        url_masked = ""
    return {
        "id": int(row.get("id") or 0),
        "name": row.get("name") or "",
        "url_masked": url_masked,
        "enabled": bool(row.get("enabled")),
        "etag": row.get("etag"),
        "last_fetched_at": _iso(row.get("last_fetched_at")),
        "last_status": row.get("last_status") or "",
        "event_count": int(event_count or 0),
        "created_at": _iso(row.get("created_at")),
        "source": row.get("source") or "ics",
        "external_id": row.get("external_id"),
        "failure_count": int(row.get("failure_count") or 0),
        "next_fetch_at": _iso(row.get("next_fetch_at")),
        "last_error": row.get("last_error") or "",
    }


def _map_parsed(parsed: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    mapped = []
    for ev in parsed:
        start_norm = study_kit.normalize_ics_datetime(ev.get("start") or "", ev.get("start_tzid") or "")
        end_norm = (study_kit.normalize_ics_datetime(ev.get("end") or "", ev.get("end_tzid") or "")
                    if ev.get("end") else "")
        mapped.append({
            "uid": ev.get("uid") or "",
            "summary": ev.get("summary") or "Deadline",
            "description": ev.get("description") or "",
            "location": ev.get("location") or "",
            "start": start_norm,
            "end": end_norm,
            "all_day": bool(ev.get("all_day")),
        })
    return mapped


def _clean_feed_events(mapped: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Mirror history_db.refresh_lms_feed event cleaning and dedupe by uid."""
    by_uid: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []

    def _parse_iso_like(raw: Any) -> Optional[datetime]:
        s = str(raw or "").strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
            except ValueError:
                return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    for ev in list(mapped or [])[:MAX_FEED_EVENTS]:
        if not isinstance(ev, dict):
            continue
        uid = re.sub(r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("uid") or ev.get("id") or ""))).strip()[:200]
        title = re.sub(
            r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("summary") or ev.get("title") or ""))
        ).strip()[:300]
        if not title:
            continue
        if not uid:
            uid = hashlib.sha1((title + "|" + str(ev.get("start") or "")).encode("utf-8")).hexdigest()[:24]
        starts = _parse_iso_like(ev.get("start"))
        ends = _parse_iso_like(ev.get("end"))
        all_day = bool(ev.get("all_day")) or (starts is not None and len(str(ev.get("start") or "").strip()) <= 8)
        clean = {
            "uid": uid,
            "title": title,
            "starts_at": starts,
            "ends_at": ends,
            "all_day": all_day,
            "description": re.sub(
                r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("description") or ""))
            ).strip()[:1200],
            "location": re.sub(
                r"\s+", " ", _LONG_DASH_RE.sub("-", str(ev.get("location") or ""))
            ).strip()[:200],
        }
        if uid not in by_uid:
            order.append(uid)
        by_uid[uid] = clean
    return [by_uid[uid] for uid in order]


def _event_public(row: Dict[str, Any], feed_name: str = "") -> Dict[str, Any]:
    return {
        "id": int(row.get("id") or 0),
        "feed_id": int(row.get("feed_id") or 0),
        "feed_name": feed_name or row.get("feed_name") or "",
        "uid": row.get("uid") or "",
        "title": row.get("title") or "",
        "starts_at": _iso(row.get("starts_at")),
        "ends_at": _iso(row.get("ends_at")),
        "all_day": bool(row.get("all_day")),
        "description": row.get("description") or "",
        "location": row.get("location") or "",
    }


def _list_feed_events(conn, feed_id: int, feed_name: str) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.*, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id "
        "WHERE e.feed_id = %s ORDER BY e.starts_at ASC NULLS LAST, e.id ASC",
        (feed_id,),
    ).fetchall()
    return [_event_public(r, feed_name) for r in rows]


def _diff_events(old_events: List[Dict[str, Any]], new_events: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    old_by_uid = {str(e.get("uid") or ""): e for e in old_events}
    new_by_uid = {str(e.get("uid") or ""): e for e in new_events}
    added = [e for uid, e in new_by_uid.items() if uid not in old_by_uid]
    removed = [e for uid, e in old_by_uid.items() if uid not in new_by_uid]
    moved: List[Dict[str, Any]] = []
    for uid, ev in new_by_uid.items():
        old = old_by_uid.get(uid)
        if not old:
            continue
        if not _dt_equal(old.get("starts_at"), ev.get("starts_at")) or not _dt_equal(old.get("ends_at"), ev.get("ends_at")):
            moved_item = dict(ev)
            moved_item["previous_starts_at"] = old.get("starts_at")
            moved_item["previous_ends_at"] = old.get("ends_at")
            moved.append(moved_item)
    return {"added": added, "moved": moved, "removed": removed}


def _update_failure(conn, feed: Dict[str, Any], err: str) -> Optional[Dict[str, Any]]:
    failure_count = int(feed.get("failure_count") or 0) + 1
    delay = min(FAILURE_CAP_SEC, FAILURE_BASE_SEC * (2 ** min(failure_count, 20)))
    status = ("error: " + err)[:120]
    return conn.execute(
        "UPDATE lms_feeds SET last_fetched_at = now(), last_status = %s, failure_count = %s, "
        "last_error = %s, next_fetch_at = now() + make_interval(secs => %s) WHERE id = %s RETURNING *",
        (status, failure_count, err[:300], delay, int(feed["id"])),
    ).fetchone()


def _update_success(conn, feed_id: int, etag: Any, status: str) -> Optional[Dict[str, Any]]:
    return conn.execute(
        "UPDATE lms_feeds SET etag = COALESCE(%s, etag), last_fetched_at = now(), last_status = %s, "
        "failure_count = 0, last_error = '', next_fetch_at = now() + make_interval(secs => %s) "
        "WHERE id = %s RETURNING *",
        (etag, status, sync_interval_sec(), feed_id),
    ).fetchone()


def _save_events(conn, feed_id: int, events: List[Dict[str, Any]]) -> None:
    if events:
        uids = [e["uid"] for e in events]
        conn.execute(
            "DELETE FROM lms_events WHERE feed_id = %s AND uid <> ALL(%s)",
            (feed_id, uids),
        )
        for ev in events:
            conn.execute(
                "INSERT INTO lms_events (feed_id, uid, title, starts_at, ends_at, all_day, description, location, fetched_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now()) "
                "ON CONFLICT (feed_id, uid) DO UPDATE SET title = EXCLUDED.title, starts_at = EXCLUDED.starts_at, "
                "ends_at = EXCLUDED.ends_at, all_day = EXCLUDED.all_day, description = EXCLUDED.description, "
                "location = EXCLUDED.location, fetched_at = EXCLUDED.fetched_at",
                (feed_id, ev["uid"], ev["title"], ev["starts_at"], ev["ends_at"], ev["all_day"],
                 ev["description"], ev["location"]),
            )
    else:
        conn.execute("DELETE FROM lms_events WHERE feed_id = %s", (feed_id,))


def sync_feed(conn, feed_id: Any) -> Optional[Dict[str, Any]]:
    """Fetch, parse, diff and store one LMS feed using the caller's connection.

    Returns ``None`` when the feed does not exist. On success or 304 returns
    ``{ok, feed, events, added, moved, removed}`` (304 also has
    ``not_modified: True``); on fetch failure returns ``ok: False`` with
    ``error``, updated feed metadata and the existing events.
    """
    try:
        fid = int(feed_id)
    except (TypeError, ValueError):
        return None
    if isinstance(feed_id, bool) or fid <= 0:
        return None
    feed = conn.execute("SELECT * FROM lms_feeds WHERE id = %s", (fid,)).fetchone()
    if not feed:
        return None
    feed = dict(feed)
    old_events = _list_feed_events(conn, fid, feed.get("name") or "")
    try:
        fetched = feed_fetch.fetch_feed_text(feed.get("url"), etag=feed.get("etag"))
    except Exception as exc:
        fetched = {"ok": False, "status": 0, "text": "", "etag": feed.get("etag"),
                   "final_url": feed.get("url") or "", "error": str(exc)[:160]}
    if not fetched.get("ok"):
        err = str(fetched.get("error") or "could not fetch feed")[:300]
        updated = _update_failure(conn, feed, err)
        feed_pub = _feed_public(updated or feed, len(old_events))
        return {
            "ok": False, "error": err, "feed": feed_pub, "events": old_events,
            "added": [], "moved": [], "removed": [],
        }
    if fetched.get("status") == 304:
        updated = _update_success(conn, fid, fetched.get("etag"), "not_modified")
        feed_pub = _feed_public(updated or feed, len(old_events))
        return {
            "ok": True, "not_modified": True, "feed": feed_pub, "events": old_events,
            "added": [], "moved": [], "removed": [],
        }
    parsed = study_kit.parse_ics_events(fetched.get("text") or "", limit=MAX_FEED_EVENTS)
    clean_events = _clean_feed_events(_map_parsed(parsed))
    _save_events(conn, fid, clean_events)
    updated = _update_success(conn, fid, fetched.get("etag"), "ok")
    new_events = _list_feed_events(conn, fid, feed.get("name") or "")
    diff = _diff_events(old_events, new_events)
    feed_pub = _feed_public(updated or feed, len(new_events))
    return {
        "ok": True, "feed": feed_pub, "events": new_events,
        "added": diff["added"], "moved": diff["moved"], "removed": diff["removed"],
    }


def upcoming_deadlines(schema: Optional[str] = None, days: Any = 14, limit: Any = 5) -> List[Dict[str, Any]]:
    """Return upcoming LMS deadlines and active mock-exam deadlines, normalized and sorted."""
    if schema is not None and not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema")
    try:
        d = max(1, min(int(days or 14), 365))
    except (TypeError, ValueError):
        d = 14
    try:
        lim = max(1, min(int(limit or 5), 100))
    except (TypeError, ValueError):
        lim = 5
    target = schema or tenant.current_schema()
    if history_db is None:
        return []
    fetch_limit = max(lim * 4, 25)
    out: List[Dict[str, Any]] = []
    with history_db._raw_connect(target) as conn:
        lms_rows = conn.execute(
            "SELECT e.id, e.feed_id, e.uid, e.title, e.starts_at, e.ends_at, e.all_day, e.description, "
            "e.location, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id "
            "WHERE e.starts_at IS NOT NULL AND e.starts_at <= now() + make_interval(days => %s) "
            "AND COALESCE(e.ends_at, e.starts_at) >= now() "
            "ORDER BY e.starts_at ASC NULLS LAST, e.id ASC LIMIT %s",
            (d, fetch_limit),
        ).fetchall()
        exam_rows = conn.execute(
            "SELECT id, session_id, title, deadline_at, time_limit_sec FROM exam_sessions "
            "WHERE status = 'active' AND deadline_at >= now() "
            "AND deadline_at <= now() + make_interval(days => %s) "
            "ORDER BY deadline_at ASC, id ASC LIMIT %s",
            (d, fetch_limit),
        ).fetchall()
    for r in lms_rows:
        due = r.get("starts_at")
        out.append({
            "kind": "lms",
            "source": "lms",
            "id": int(r.get("id") or 0),
            "uid": r.get("uid") or "",
            "title": r.get("title") or "Deadline",
            "due_at": _iso(due),
            "starts_at": _iso(due),
            "ends_at": _iso(r.get("ends_at")),
            "all_day": bool(r.get("all_day")),
            "feed_id": int(r.get("feed_id") or 0),
            "feed_name": r.get("feed_name") or "",
            "location": r.get("location") or "",
            "description": r.get("description") or "",
        })
    for r in exam_rows:
        out.append({
            "kind": "exam",
            "source": "exam",
            "id": int(r.get("id") or 0),
            "uid": "exam:%d" % int(r.get("id") or 0),
            "title": r.get("title") or "Mock exam",
            "due_at": _iso(r.get("deadline_at")),
            "starts_at": _iso(r.get("deadline_at")),
            "ends_at": None,
            "all_day": False,
            "feed_id": None,
            "feed_name": "Mock exam",
            "location": "",
            "description": "",
            "session_id": r.get("session_id"),
            "time_limit_sec": int(r.get("time_limit_sec") or 0),
        })
    out.sort(key=lambda item: (_parse_utc(item.get("due_at")) or datetime.max.replace(tzinfo=timezone.utc), item["kind"], item["id"]))
    return out[:lim]


def _parse_busy_dt(value: Any, *, all_day: bool = False) -> Optional[datetime]:
    s = str(value or "").strip()
    if not s:
        return None
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            y, m, d = int(s[:4]), int(s[5:7]), int(s[8:10])
            return datetime(y, m, d, tzinfo=timezone.utc)
        except ValueError:
            return None
    if len(s) == 8 and s.isdigit():
        try:
            return datetime(int(s[:4]), int(s[4:6]), int(s[6:8]), tzinfo=timezone.utc)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_busy_ics(text: Any) -> List[Dict[str, Any]]:
    """Parse an ICS calendar into busy blocks {uid, starts_at, ends_at, all_day}.

    Titles, descriptions and locations are intentionally dropped. Raises
    ValueError (or IcsTooLargeError) for invalid or oversized input.
    """
    if not isinstance(text, str):
        raise ValueError("ICS text is required")
    try:
        size = len(text.encode("utf-8"))
    except Exception:
        raise ValueError("ICS text is invalid")
    if size > MAX_BUSY_ICS_BYTES:
        raise IcsTooLargeError("ICS calendar is larger than 400 KB")
    if not text.strip():
        raise ValueError("ICS text is required")
    upper = text.upper()
    if "BEGIN:VEVENT" not in upper:
        raise ValueError("invalid ICS calendar: no events found")
    try:
        parsed = study_kit.parse_ics_events(text, limit=2000)
    except Exception:
        raise ValueError("invalid ICS calendar")
    if not parsed:
        raise ValueError("invalid ICS calendar: no events found")
    by_uid: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for ev in parsed:
        raw_start = ev.get("start") or ""
        if not raw_start:
            continue
        all_day = bool(ev.get("all_day")) or ("T" not in str(raw_start).strip())
        start_s = study_kit.normalize_ics_datetime(raw_start, ev.get("start_tzid") or "")
        start_dt = _parse_busy_dt(start_s, all_day=all_day)
        if start_dt is None:
            continue
        raw_end = ev.get("end") or ""
        end_s = study_kit.normalize_ics_datetime(raw_end, ev.get("end_tzid") or "") if raw_end else ""
        end_dt = _parse_busy_dt(end_s, all_day=all_day) if end_s else None
        if end_dt is None or end_dt <= start_dt:
            end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(minutes=30))
        uid = str(ev.get("uid") or "").strip()[:200]
        if not uid:
            uid = "busy-" + hashlib.sha1(
                (start_dt.isoformat() + "|" + end_dt.isoformat()).encode("utf-8")
            ).hexdigest()[:24]
        block = {"uid": uid, "starts_at": start_dt, "ends_at": end_dt, "all_day": bool(all_day)}
        if uid not in by_uid:
            order.append(uid)
        by_uid[uid] = block
    blocks = [by_uid[uid] for uid in order]
    if not blocks:
        raise ValueError("invalid ICS calendar: no timed events found")
    return blocks


def import_busy_blocks(conn, blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Replace ICS-imported busy blocks in the current tenant connection."""
    clean = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        uid = str(block.get("uid") or "").strip()[:200]
        starts = block.get("starts_at")
        ends = block.get("ends_at")
        if not uid or starts is None or ends is None:
            continue
        if isinstance(starts, datetime) and starts.tzinfo is None:
            starts = starts.replace(tzinfo=timezone.utc)
        if isinstance(ends, datetime) and ends.tzinfo is None:
            ends = ends.replace(tzinfo=timezone.utc)
        clean.append({"uid": uid, "starts_at": starts, "ends_at": ends, "all_day": bool(block.get("all_day"))})
    if not clean:
        raise ValueError("no busy blocks to import")
    uids = [b["uid"] for b in clean]
    with conn.transaction():
        conn.execute(
            "DELETE FROM busy_blocks WHERE source = 'ics_import' AND uid <> ALL(%s)",
            (uids,),
        )
        for b in clean:
            conn.execute(
                "INSERT INTO busy_blocks (uid, starts_at, ends_at, all_day, source, fetched_at) "
                "VALUES (%s, %s, %s, %s, 'ics_import', now()) "
                "ON CONFLICT (uid) DO UPDATE SET starts_at = EXCLUDED.starts_at, ends_at = EXCLUDED.ends_at, "
                "all_day = EXCLUDED.all_day, source = EXCLUDED.source, fetched_at = now()",
                (b["uid"], b["starts_at"], b["ends_at"], b["all_day"]),
            )
        row = conn.execute("SELECT count(*) AS c FROM busy_blocks").fetchone()
    return {"imported": len(clean), "count": int((row or {}).get("c") or 0)}


def _busy_public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row.get("id") or 0),
        "uid": row.get("uid") or "",
        "starts_at": _iso(row.get("starts_at")),
        "ends_at": _iso(row.get("ends_at")),
        "all_day": bool(row.get("all_day")),
        "source": row.get("source") or "ics_import",
    }


def list_busy_blocks(conn, days: Any = 30) -> List[Dict[str, Any]]:
    try:
        d = max(1, min(int(days or 30), 365))
    except (TypeError, ValueError):
        d = 30
    rows = conn.execute(
        "SELECT id, uid, starts_at, ends_at, all_day, source FROM busy_blocks "
        "WHERE ends_at >= now() AND starts_at <= now() + make_interval(days => %s) "
        "ORDER BY starts_at ASC, id ASC",
        (d,),
    ).fetchall()
    return [_busy_public(r) for r in rows]


def clear_busy_blocks(conn) -> int:
    res = conn.execute("DELETE FROM busy_blocks")
    return max(0, int(res.rowcount or 0))


def _profile_timezone(conn) -> ZoneInfo:
    try:
        row = conn.execute("SELECT prefs FROM learner_profile WHERE id = 1").fetchone()
        prefs = row.get("prefs") if row else None
        tz = learner_style.learner_tz(prefs)
        if isinstance(tz, ZoneInfo):
            return tz
    except Exception:
        pass
    return ZoneInfo("UTC")


def fire_due_deadlines(conn, emit=None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Claim and optionally emit deadline_due events for deadlines within 24 hours.

    Dedupe key is ``<uid>|<starts_at UTC ISO>`` in event_marks kind deadline_due.
    All-day events are due at 23:59 in the learner's profile timezone (UTC fallback).
    """
    current = now or _utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    end = current + timedelta(hours=24)
    tz = _profile_timezone(conn)
    rows = conn.execute(
        "SELECT e.id, e.feed_id, e.uid, e.title, e.starts_at, e.ends_at, e.all_day, e.description, "
        "e.location, f.name AS feed_name FROM lms_events e JOIN lms_feeds f ON f.id = e.feed_id "
        "WHERE f.enabled = TRUE AND e.starts_at IS NOT NULL "
        "AND e.starts_at <= %s ORDER BY e.starts_at ASC, e.id ASC",
        (end + timedelta(days=1),),
    ).fetchall()
    fired: List[Dict[str, Any]] = []
    for r in rows:
        starts = _parse_utc(r.get("starts_at"))
        if starts is None:
            continue
        if bool(r.get("all_day")):
            local_day = starts.astimezone(tz).date()
            due_local = datetime.combine(local_day, dt_time(23, 59), tzinfo=tz)
            due = due_local.astimezone(timezone.utc)
        else:
            due = starts
        if due < current or due > end:
            continue
        uid = str(r.get("uid") or "")
        dedupe_key = "%s|%s" % (uid, starts.isoformat())
        if not event_mark_once(conn, "deadline_due", dedupe_key):
            continue
        payload = {
            "uid": uid,
            "title": r.get("title") or "Deadline",
            "feed_id": int(r.get("feed_id") or 0),
            "feed_name": r.get("feed_name") or "",
            "starts_at": starts.isoformat(),
            "due_at": due.isoformat(),
            "all_day": bool(r.get("all_day")),
            "dedupe_key": dedupe_key,
        }
        fired.append(payload)
        if callable(emit):
            try:
                emit("deadline_due", payload, dedupe_key)
            except TypeError:
                try:
                    emit("deadline_due", payload)
                except Exception:
                    pass
            except Exception:
                pass
    return fired


def event_mark_once(conn, kind: str, key: str) -> bool:
    row = conn.execute(
        "INSERT INTO event_marks (kind, dedupe_key) VALUES (%s, %s) "
        "ON CONFLICT (kind, dedupe_key) DO NOTHING RETURNING dedupe_key",
        (kind, key),
    ).fetchone()
    return row is not None
