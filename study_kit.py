#!/usr/bin/env python3
"""Study planner, Anki export and iCalendar helpers for Zivo.

Pure stdlib module (no DB, no network) so every export is deterministic and
unit-testable:
  - build_apkg() / build_tsv(): Anki deck export from review items or custom cards.
  - build_ics() / parse_ics(): subscribable study-plan calendar and deadline feed parsing.
  - build_study_plan(): deterministic day-by-day plan from due counts and mastery topics.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import math
import re
import sqlite3
import tempfile
import time
import uuid
import zipfile
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from datetime import tzinfo as _tzinfo_cls
from typing import Any, Dict, Iterable, List, Optional, Tuple

import mcq_formats

_LONG_DASH_RE = __import__("re").compile(r"[\u2012\u2013\u2014\u2015]")


def _clean_text(value: Any, limit: int = 2000) -> str:
    s = _LONG_DASH_RE.sub("-", str(value or "")).strip()
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s[:limit]


def _item_front_back(item: Dict[str, Any]) -> Tuple[str, str]:
    """Normalize a review item or card dict into (front, back) plain text."""
    if not isinstance(item, dict):
        return "", ""
    if item.get("front") is not None and item.get("back") is not None:
        front = _clean_text(item.get("front"))
        back = _clean_text(item.get("back"))
        title = _clean_text(item.get("title") or item.get("topic") or "")
        if title and title not in front:
            front = title + "\n\n" + front
        return front, back
    kind = str(item.get("kind") or item.get("type") or "").lower()
    prompt = _clean_text(item.get("prompt") or item.get("question") or item.get("title") or "")
    fmt = str(item.get("format") or item.get("question_format") or "single_best").strip().lower() or "single_best"
    answer_kind = mcq_formats.answer_kind(fmt)
    if answer_kind == "numeric" or (kind == "quiz" and not item.get("options")):
        pair = mcq_formats.numeric_answer(item.get("answer"))
        front_parts = [prompt or "Quick check", "Numerical answer (no options)."]
        back_parts = []
        if pair is not None:
            value, tolerance = pair
            text = mcq_formats.format_numeric(value)
            if tolerance > 0:
                text += " (accepted range %s to %s)" % (
                    mcq_formats.format_numeric(value - tolerance),
                    mcq_formats.format_numeric(value + tolerance),
                )
            back_parts.append("Correct answer: %s." % text)
        expl = _clean_text(item.get("explanation"), 1200)
        if expl:
            back_parts.append(expl)
        return "\n".join(front_parts), "\n\n".join(back_parts) or _clean_text(item.get("answer_text") or "See chat.")
    if kind == "quiz" or (item.get("options") and item.get("answer") is not None):
        options = [str(o) for o in (item.get("options") or []) if str(o).strip()]
        letters = "ABCDE"
        front_parts = [prompt or "Quick check"]
        for i, opt in enumerate(options[:5]):
            front_parts.append("%s. %s" % (letters[i], _clean_text(opt, 400)))
        front = "\n".join(front_parts)
        back_parts = []
        if answer_kind == "multi":
            indices = mcq_formats.answer_indices(item.get("answer"))
            answers = []
            for idx in indices:
                if 0 <= idx < len(options):
                    answers.append("%s. %s" % (letters[idx], _clean_text(options[idx], 400)))
            if answers:
                back_parts.append("Correct answers: %s" % "; ".join(answers))
        else:
            try:
                ans = int(item.get("answer"))
                if 0 <= ans < len(options):
                    back_parts.append("Correct answer: %s. %s" % (letters[ans], _clean_text(options[ans], 400)))
            except (TypeError, ValueError):
                pass
        expl = _clean_text(item.get("explanation"), 1200)
        if expl:
            back_parts.append(expl)
        return front, "\n\n".join(back_parts) or _clean_text(item.get("answer_text") or "See chat.")
    if kind == "flashcard" or item.get("answer_text") is not None:
        return prompt or "Flashcard", _clean_text(item.get("answer_text") or item.get("back") or "")
    return prompt, _clean_text(item.get("answer_text") or item.get("back") or item.get("back_text") or "")


def _clean_anki_controls(text: str) -> str:
    return "".join((" " if ord(ch) < 32 and ch not in "\n\t" else ch) for ch in str(text or "")).replace("\x1f", " ")


def _anki_html(text: str) -> str:
    return html.escape(_clean_anki_controls(text)).replace("\n", "<br>")


def _field_text(text: str) -> str:
    # Tabs split Anki TSV columns, bare CR/newlines break rows, unit separator corrupts notes.flds.
    clean = _clean_anki_controls(str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " "))
    return html.escape(clean).replace("\n", "<br>")


def build_tsv(items: Iterable[Dict[str, Any]], deck_name: str = "Zivo") -> str:
    """Anki-importable tab-separated deck (plain text fields, HTML line breaks)."""
    rows = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        front, back = _item_front_back(item)
        if not front.strip():
            continue
        rows.append(_field_text(front) + "\t" + _field_text(back))
    header = [
        "#separator:tab",
        "#html:true",
        "#notetype:Basic",
        "#deck:" + _clean_text(deck_name or "Zivo", 80).replace("\t", " ").replace("\n", " "),
        "#tags:zivo",
    ]
    return "\n".join(header + rows) + "\n"


def _legacy_anki_schema() -> List[str]:
    return [
        "CREATE TABLE col (id integer primary key, crt integer not null, mod integer not null, scm integer not null, ver integer not null, dty integer not null, usn integer not null, ls integer not null, conf text not null, models text not null, decks text not null, dconf text not null, tags text not null)",
        "CREATE TABLE notes (id integer primary key, guid text not null, mid integer not null, mod integer not null, usn integer not null, tags text not null, flds text not null, sfld integer not null, csum integer not null, flags integer not null, data text not null)",
        "CREATE TABLE cards (id integer primary key, nid integer not null, did integer not null, ord integer not null, mod integer not null, usn integer not null, type integer not null, queue integer not null, due integer not null, ivl integer not null, factor integer not null, reps integer not null, lapses integer not null, left integer not null, odue integer not null, odid integer not null, flags integer not null, data text not null)",
        "CREATE TABLE revlog (id integer primary key, cid integer not null, usn integer not null, ease integer not null, ivl integer not null, lastIvl integer not null, factor integer not null, time integer not null, type integer not null)",
        "CREATE TABLE graves (usn integer not null, oid integer not null, type integer not null)",
        "CREATE INDEX ix_notes_usn on notes (usn)",
        "CREATE INDEX ix_cards_usn on cards (usn)",
        "CREATE INDEX ix_revlog_usn on revlog (usn)",
        "CREATE INDEX ix_cards_nid on cards (nid)",
        "CREATE INDEX ix_cards_sched on cards (did, queue, due)",
        "CREATE INDEX ix_revlog_cid on revlog (cid)",
        "CREATE INDEX ix_notes_csum on notes (csum)",
    ]


def build_apkg(items: Iterable[Dict[str, Any]], deck_name: str = "Zivo", *, now: Optional[float] = None) -> bytes:
    """Build a valid legacy Anki package (.apkg) as bytes using stdlib only.

    The archive contains ``collection.anki2`` (SQLite) and ``media`` ({}) and can
    be imported with Anki's standard "Import File" action.
    """
    ts = float(now if now is not None else time.time())
    now_ms = int(ts * 1000)
    deck_name = _clean_text(deck_name or "Zivo", 80) or "Zivo"
    # Deterministic model/deck ids derived from the deck name.
    seed = hashlib.sha256(deck_name.encode("utf-8")).hexdigest()
    model_id = 1600000000000 + (int(seed[:8], 16) % 1000000000)
    deck_id = 1
    model = {
        "id": model_id, "name": "Zivo Basic", "type": 0, "mod": int(ts), "usn": 0, "sortf": 0, "did": deck_id,
        "tmpls": [{
            "name": "Card 1", "ord": 0, "qfmt": "{{Front}}",
            "afmt": "{{FrontSide}}<hr id=answer>{{Back}}", "did": None,
            "bqfmt": "", "bafmt": "", "bfont": "", "bsize": 0,
        }],
        "flds": [
            {"name": "Front", "ord": 0, "sticky": False, "rtl": False, "font": "Arial", "size": 20, "media": []},
            {"name": "Back", "ord": 1, "sticky": False, "rtl": False, "font": "Arial", "size": 20, "media": []},
        ],
        "css": ".card { font-family: Arial, sans-serif; font-size: 20px; text-align: left; color: #111; background-color: #fff; }",
        "latexPre": "\\documentclass[12pt]{article}\\special{papersize=3in,5in}\\usepackage{amssymb,amsmath}\\pagestyle{empty}\\setlength{\\parindent}{0in}\\begin{document}",
        "latexPost": "\\end{document}", "tags": [], "vers": [],
    }
    deck = {
        "id": deck_id, "name": deck_name, "mod": int(ts), "usn": 0, "desc": "Exported from Zivo",
        "dyn": 0, "collapsed": False, "browserCollapsed": False, "extendNew": 0, "extendRev": 0,
        "newToday": [0, 0], "revToday": [0, 0], "lrnToday": [0, 0], "timeToday": [0, 0],
        "conf": 1, "desc": "Exported from Zivo",
    }
    dconf = {
        "1": {
            "id": 1, "name": "Default", "mod": 0, "usn": 0, "maxTaken": 60, "autoplay": True, "timer": 0,
            "replayq": True, "wrap": True,
            "new": {"bury": True, "delays": [1, 10], "initialFactor": 2500, "ints": [1, 4, 0], "order": 1, "perDay": 20},
            "rev": {"bury": True, "ease4": 1.3, "fuzz": 0.05, "ivlFct": 1, "maxIvl": 36500, "perDay": 200, "minSpace": 1, "easyBonus": 1.3},
            "lapse": {"delays": [10], "leechAction": 0, "leechFails": 8, "minInt": 1, "mult": 0.5},
            "conf": 1,
        }
    }
    conf = {"activeDecks": [deck_id], "curDeck": deck_id, "newSpread": 0, "collapseTime": 1200, "timeLim": 0, "estTimes": True, "dueCounts": True, "nextPos": 1, "sortType": "noteFld", "sortBackwards": False}
    models_json = json.dumps({str(model_id): model}, ensure_ascii=False)
    decks_json = json.dumps({str(deck_id): deck}, ensure_ascii=False)
    dconf_json = json.dumps(dconf, ensure_ascii=False)
    conf_json = json.dumps(conf, ensure_ascii=False)

    conn = sqlite3.connect(":memory:")
    try:
        for stmt in _legacy_anki_schema():
            conn.execute(stmt)
        conn.execute(
            "INSERT INTO col (id, crt, mod, scm, ver, dty, usn, ls, conf, models, decks, dconf, tags) VALUES (1, ?, ?, ?, 11, 0, 0, 0, ?, ?, ?, ?, ?)",
            (int(ts) - (int(ts) % 86400), now_ms, now_ms, conf_json, models_json, decks_json, dconf_json, "{}"),
        )
        base_id = int(ts * 1000) * 100
        count = 0
        for item in items or []:
            if not isinstance(item, dict):
                continue
            front, back = _item_front_back(item)
            if not front.strip():
                continue
            count += 1
            nid = base_id + count
            cid = base_id + count
            flds = _anki_html(front) + "\x1f" + _anki_html(back)
            sfld = front.replace("\n", " ").strip()[:120]
            csum = int(hashlib.sha1(sfld.encode("utf-8")).hexdigest()[:8], 16)
            guid = hashlib.sha1(("%s|%s|%s" % (deck_name, front, back)).encode("utf-8")).hexdigest()[:10]
            conn.execute(
                "INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data) VALUES (?, ?, ?, ?, 0, ' zivo ', ?, ?, ?, 0, '')",
                (nid, guid, model_id, int(ts), flds, sfld, csum),
            )
            conn.execute(
                "INSERT INTO cards (id, nid, did, ord, mod, usn, type, queue, due, ivl, factor, reps, lapses, left, odue, odid, flags, data) VALUES (?, ?, ?, 0, ?, 0, 0, 0, ?, 0, 2500, 0, 0, 0, 0, 0, 0, '')",
                (cid, nid, deck_id, int(ts), count),
            )
        conn.commit()
        out_path = tempfile.NamedTemporaryFile(prefix="zivo-anki-", suffix=".sqlite", delete=False)
        out_path.close()
        try:
            disk = sqlite3.connect(out_path.name)
            conn.backup(disk)
            disk.close()
            with open(out_path.name, "rb") as fh:
                sqlite_bytes = fh.read()
        finally:
            try:
                __import__("os").unlink(out_path.name)
            except OSError:
                pass
    finally:
        conn.close()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collection.anki2", sqlite_bytes)
        zf.writestr("media", "{}")
    return buf.getvalue()


def apkg_stats(data: bytes) -> Dict[str, Any]:
    """Introspect an .apkg produced by build_apkg (used by tests/CLI)."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        raw = zf.read("collection.anki2")
    with tempfile.NamedTemporaryFile(prefix="zivo-apkg-", suffix=".sqlite", delete=False) as tf:
        tf.write(raw)
        path = tf.name
    try:
        conn = sqlite3.connect(path)
        try:
            notes = conn.execute("SELECT count(*) FROM notes").fetchone()[0]
            cards = conn.execute("SELECT count(*) FROM cards").fetchone()[0]
            row = conn.execute("SELECT models, decks FROM col WHERE id=1").fetchone()
            models = json.loads(row[0]); decks = json.loads(row[1])
            sample = conn.execute("SELECT flds FROM notes ORDER BY id LIMIT 1").fetchone()
        finally:
            conn.close()
    finally:
        try:
            __import__("os").unlink(path)
        except OSError:
            pass
    return {"files": names, "notes": notes, "cards": cards, "models": len(models), "decks": len(decks), "sample_flds": sample[0] if sample else ""}


# ── iCalendar ──────────────────────────────────────────────────────────────
def _ics_escape(text: Any) -> str:
    s = _clean_text(text, 2000)
    s = s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    return s


def _ics_fold(line: str, limit: int = 73) -> str:
    """Fold an iCalendar content line at <=75 octets (UTF-8 aware enough for our text)."""
    if len(line.encode("utf-8")) <= 75:
        return line
    out = []
    cur = line
    first = True
    while len(cur.encode("utf-8")) > (75 if first else 74):
        cap = 75 if first else 74
        cut = len(cur)
        while cut > 2 and len(cur[:cut].encode("utf-8")) > cap:
            cut -= 1
        out.append(cur[:cut])
        cur = " " + cur[cut:]
        first = False
    out.append(cur)
    return "\r\n".join(out)


def _ics_dt(value: Any, *, all_day: bool = False, tz: Any = None) -> Tuple[str, bool]:
    """Format a date/datetime as an iCalendar value.

    Timezone-aware datetimes are converted to UTC and emitted with the trailing
    ``Z`` designator so calendar clients show the intended instant everywhere.
    Naive datetimes stay floating local time (no ``Z``) unless ``tz`` is given,
    in which case they are interpreted in that learner timezone and converted to UTC.
    """
    if isinstance(value, datetime):
        if all_day:
            # Preserve the learner's local calendar date; never shift all-day events via UTC.
            return value.date().strftime("%Y%m%d"), True
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
            return value.strftime("%Y%m%dT%H%M%SZ"), False
        if tz is not None:
            value = value.replace(tzinfo=tz).astimezone(timezone.utc)
            return value.strftime("%Y%m%dT%H%M%SZ"), False
        return value.strftime("%Y%m%dT%H%M%S"), False
    if isinstance(value, date):
        return value.strftime("%Y%m%d"), True
    s = str(value or "").strip()
    if not s:
        raise ValueError("invalid iCalendar date")
    # Prefer ISO parsing (handles Z / +hh:mm offsets / space or T separators).
    iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = None
    if dt is not None:
        if all_day:
            return dt.date().strftime("%Y%m%d"), True
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y%m%dT%H%M%SZ"), False
        if "T" not in s and " " not in s:
            return dt.date().strftime("%Y%m%d"), True
        if tz is not None:
            dt = dt.replace(tzinfo=tz).astimezone(timezone.utc)
            return dt.strftime("%Y%m%dT%H%M%SZ"), False
        return dt.strftime("%Y%m%dT%H%M%S"), False
    if len(s) == 8 and s.isdigit():
        try:
            dt = datetime.strptime(s, "%Y%m%d")
            return dt.strftime("%Y%m%d"), True
        except ValueError:
            pass
    try:
        dt = datetime.strptime(s[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        raise ValueError("invalid iCalendar date: %r" % (value,))
    if s.endswith(("Z", "z")):
        if all_day:
            return dt.date().strftime("%Y%m%d"), True
        return dt.strftime("%Y%m%dT%H%M%SZ"), False
    if all_day:
        return dt.date().strftime("%Y%m%d"), True
    return dt.strftime("%Y%m%dT%H%M%S"), False


def build_ics(events: Iterable[Dict[str, Any]], calendar_name: str = "Zivo study plan", *, prodid: str = "-//Zivo//Study Plan//EN", now: Optional[datetime] = None, tz: Any = None) -> str:
    """Build an RFC 5545 VCALENDAR from event dicts.

    Each event supports: summary (required), start (required), end (optional, default
    start + 1 hour or +1 day for all-day), all_day, description, location, url, uid,
    alarm_minutes (optional VALARM trigger).
    """
    stamp = (now or datetime.now(timezone.utc))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    dtstamp = stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:" + prodid, "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH", "X-WR-CALNAME:" + _ics_escape(calendar_name or "Zivo"),
    ]
    emitted = 0
    for idx, ev in enumerate(events or []):
        if not isinstance(ev, dict) or not ev.get("start"):
            continue
        summary = _clean_text(ev.get("summary") or ev.get("title") or "Study session", 200)
        try:
            start_val, all_day = _ics_dt(ev.get("start"), all_day=bool(ev.get("all_day")), tz=tz)
        except ValueError:
            continue
        end_raw = ev.get("end")
        if end_raw:
            try:
                end_val, end_all_day = _ics_dt(end_raw, all_day=bool(ev.get("all_day")), tz=tz)
            except ValueError:
                end_val, end_all_day = "", all_day
        else:
            end_val, end_all_day = "", all_day
        if not end_val and all_day:
            # All-day DTEND is exclusive; an end on/before the start date means one day.
            try:
                d = datetime.strptime(start_val[:8], "%Y%m%d") + timedelta(days=1)
                end_val = d.strftime("%Y%m%d"); end_all_day = True
            except ValueError:
                end_val = start_val; end_all_day = True
        elif all_day and end_val and end_all_day and end_val[:8] <= start_val[:8]:
            try:
                d = datetime.strptime(start_val[:8], "%Y%m%d") + timedelta(days=1)
                end_val = d.strftime("%Y%m%d")
            except ValueError:
                pass
        if not end_val:
            try:
                dt = datetime.strptime(start_val[:15], "%Y%m%dT%H%M%S") + timedelta(hours=1)
                suffix = "Z" if start_val.endswith("Z") else ""
                end_val = dt.strftime("%Y%m%dT%H%M%S") + suffix; end_all_day = False
            except ValueError:
                end_val = start_val; end_all_day = False
        uid = _clean_text(ev.get("uid") or "", 200)
        if not uid:
            basis = "%s|%s|%s|%d" % (summary, start_val, end_val, idx)
            uid = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:24] + "@zivo.local"
        if "@" not in uid:
            uid += "@zivo.local"
        emitted += 1
        lines.append("BEGIN:VEVENT")
        lines.append("UID:" + _ics_escape(uid))
        lines.append("DTSTAMP:" + dtstamp)
        if all_day or end_all_day:
            lines.append("DTSTART;VALUE=DATE:" + start_val[:8])
            lines.append("DTEND;VALUE=DATE:" + end_val[:8])
        else:
            lines.append("DTSTART:" + start_val)
            lines.append("DTEND:" + end_val)
        lines.append("SUMMARY:" + _ics_escape(summary))
        rrule_raw = str(ev.get("rrule") or "").strip().upper()
        if rrule_raw and re.fullmatch(
            r"FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;INTERVAL=[1-9]\d{0,2})?"
            r"(;BYDAY=(MO|TU|WE|TH|FR|SA|SU)(,(MO|TU|WE|TH|FR|SA|SU)){0,6})?"
            r"(;COUNT=[1-9]\d{0,3})?(;UNTIL=\d{8}(T\d{6}Z)?)?", rrule_raw
        ):
            lines.append("RRULE:" + rrule_raw)
        if ev.get("description"):
            lines.append("DESCRIPTION:" + _ics_escape(ev.get("description")))
        if ev.get("location"):
            lines.append("LOCATION:" + _ics_escape(ev.get("location")))
        if ev.get("url"):
            lines.append("URL:" + _clean_text(ev.get("url"), 500).replace("\n", ""))
        alarm = ev.get("alarm_minutes")
        try:
            alarm_ok = (isinstance(alarm, (int, float)) and not isinstance(alarm, bool)
                        and math.isfinite(float(alarm)) and 0 <= float(alarm) <= 60 * 24 * 365)
        except (TypeError, ValueError, OverflowError):
            alarm_ok = False
        if alarm_ok:
            lines.extend(["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + _ics_escape(summary),
                          "TRIGGER:-PT%dM" % int(float(alarm)), "END:VALARM"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(ln) for ln in lines) + "\r\n"


def _unfold_ics(text: str) -> List[str]:
    raw_lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[str] = []
    for ln in raw_lines:
        if ln.startswith(" ") or ln.startswith("\t"):
            if out:
                out[-1] += ln[1:]
        else:
            out.append(ln)
    return out


def _unescape_ics(value: str) -> str:
    out = []
    s = str(value or "")
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in ("\\", ",", ";"):
                out.append(nxt)
            else:
                out.append("\\" + nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out).strip()


def _parse_ics_dt(value: str) -> Tuple[str, bool]:
    v = str(value or "").strip()
    return v, ("T" not in v)


def _ics_param(head: str, name: str) -> str:
    for part in str(head or "").split(";")[1:]:
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k.strip().upper() == name.upper():
            return v.strip().strip('"')
    return ""


def parse_ics_events(text: str, limit: int = 200) -> List[Dict[str, Any]]:
    """Parse VEVENTs from an iCalendar feed into plain dicts sorted by start.

    Handles folded lines, escaped text, VALUE=DATE and UTC/basic datetimes; TZID
    parameters are preserved as naive local text (the app displays them as-is).
    """
    lines = _unfold_ics(text)
    events: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    in_alarm = False
    for ln in lines:
        if not ln:
            continue
        up = ln.upper()
        if up == "BEGIN:VEVENT":
            cur = {"summary": "", "description": "", "location": "", "url": "", "uid": "", "start": "", "end": "", "all_day": False, "start_tzid": "", "end_tzid": ""}
            in_alarm = False
            continue
        if up == "END:VEVENT":
            if cur is not None and (cur.get("summary") or cur.get("start")):
                events.append(cur)
            cur = None
            in_alarm = False
            continue
        if cur is None:
            continue
        if ln == "BEGIN:VALARM":
            in_alarm = True; continue
        if ln == "END:VALARM":
            in_alarm = False; continue
        if in_alarm:
            continue
        if ":" not in ln:
            continue
        head, value = ln.split(":", 1)
        name = head.split(";", 1)[0].strip().upper()
        if name == "SUMMARY":
            cur["summary"] = _unescape_ics(value)
        elif name == "DESCRIPTION":
            cur["description"] = _unescape_ics(value)
        elif name == "LOCATION":
            cur["location"] = _unescape_ics(value)
        elif name == "URL":
            cur["url"] = value.strip()
        elif name == "UID":
            cur["uid"] = value.strip()
        elif name == "DTSTART":
            val, all_day = _parse_ics_dt(value)
            if "VALUE=DATE" in head.upper() and "T" not in val:
                all_day = True
            cur["start"] = val
            cur["all_day"] = all_day
            cur["start_tzid"] = _ics_param(head, "TZID")
        elif name == "DTEND":
            val, _ = _parse_ics_dt(value)
            cur["end"] = val
            cur["end_tzid"] = _ics_param(head, "TZID")
    events.sort(key=lambda e: (str(e.get("start") or ""), str(e.get("summary") or "")))
    return events[:max(1, int(limit or 200))]


def normalize_ics_datetime(raw: str, tzid: str = "") -> str:
    """Turn basic iCal DTSTART (20261220T090000Z / 20261220 / 20261220T090000) into ISO-ish text.

    When ``tzid`` is given and the value has a wall-clock time, convert it to UTC
    and return the ISO timestamp with a trailing ``Z``.
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    if "T" in s:
        core = s.split("T", 1)
        date_part = core[0]; time_part = core[1].rstrip("Z")
        time_part = time_part[:6]
        if len(date_part) == 8 and len(time_part) >= 4:
            base = "%s-%s-%sT%s:%s" % (date_part[:4], date_part[4:6], date_part[6:8], time_part[:2], time_part[2:4])
            if len(time_part) >= 6:
                base += ":" + time_part[4:6]
            if s.endswith("Z"):
                base += "Z"
            elif tzid:
                try:
                    dt = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=ZoneInfo(str(tzid)))
                    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                except (ZoneInfoNotFoundError, ValueError, KeyError):
                    return base
            return base
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:8])
    return s


def _plan_tzinfo(timezone_value: Any):
    if timezone_value is None:
        return None
    if isinstance(timezone_value, _tzinfo_cls):
        return timezone_value
    try:
        raw = str(timezone_value).strip()
        if raw:
            return ZoneInfo(raw)
    except Exception:
        pass
    return None


def _parse_plan_deadline(raw: Any, tz: Any) -> Optional[Dict[str, Any]]:
    from datetime import tzinfo as _tzinfo
    data = raw if isinstance(raw, dict) else {"due_at": raw}
    title = _clean_text(data.get("title") or data.get("label") or data.get("summary") or "Deadline", 100) or "Deadline"
    value = (data.get("due_at") or data.get("starts_at") or data.get("deadline_at") or
             data.get("due_date") or data.get("due") or data.get("date"))
    if value is None:
        return None
    due_date = None
    due_dt = None
    if isinstance(value, datetime):
        due_dt = value if value.tzinfo is not None else (value.replace(tzinfo=tz) if tz is not None else value.astimezone())
        due_date = due_dt.astimezone(tz).date() if tz is not None else due_dt.date()
    elif isinstance(value, date):
        due_date = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            try:
                due_date = date.fromisoformat(text)
            except ValueError:
                return None
        else:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            if dt.tzinfo is None:
                if tz is not None:
                    dt = dt.replace(tzinfo=tz)
                else:
                    dt = dt.astimezone()
            due_dt = dt
            due_date = dt.astimezone(tz).date() if tz is not None else dt.date()
    if due_date is None:
        return None
    if due_dt is None:
        try:
            base = datetime.combine(due_date, dtime(hour=23, minute=59))
            base = base.replace(tzinfo=tz) if tz is not None else base.astimezone()
            due_dt = base
        except Exception:
            due_dt = datetime.combine(due_date, dtime(hour=23, minute=59), tzinfo=timezone.utc)
    try:
        due_utc = due_dt.astimezone(timezone.utc)
    except Exception:
        due_utc = datetime.combine(due_date, dtime(hour=23, minute=59), tzinfo=timezone.utc)
    return {"title": title, "due_date": due_date, "due_at": due_utc.isoformat().replace("+00:00", "Z")}


def _plan_busy_intervals(busy_blocks: Any, tz: Any) -> List[Tuple[datetime, datetime]]:
    intervals: List[Tuple[datetime, datetime]] = []
    for raw in (busy_blocks or []):
        if not isinstance(raw, dict):
            continue
        sval = raw.get("starts_at") or raw.get("start")
        eval_ = raw.get("ends_at") or raw.get("end")
        all_day = bool(raw.get("all_day"))
        def _dt(v: Any) -> Optional[datetime]:
            if isinstance(v, datetime):
                dt = v
            elif isinstance(v, date):
                dt = datetime.combine(v, dtime.min)
            elif isinstance(v, str) and v.strip():
                txt = v.strip()
                try:
                    if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
                        dt = datetime.combine(date.fromisoformat(txt), dtime.min)
                    else:
                        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
                except ValueError:
                    return None
            else:
                return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz) if tz is not None else dt.astimezone()
            return dt.astimezone(timezone.utc)
        start = _dt(sval)
        if start is None:
            continue
        end = _dt(eval_)
        if end is None or end <= start:
            end = start + (timedelta(days=1) if all_day else timedelta(minutes=30))
        intervals.append((start, end))
    return intervals


def _slot_overlaps_busy(day: date, hour: int, minutes: int, tz: Any,
                        intervals: List[Tuple[datetime, datetime]]) -> bool:
    if not intervals:
        return False
    base = datetime.combine(day, dtime(hour=hour, minute=0))
    if tz is not None:
        slot_start = base.replace(tzinfo=tz).astimezone(timezone.utc)
    else:
        slot_start = base.astimezone().astimezone(timezone.utc)
    slot_end = slot_start + timedelta(minutes=max(1, int(minutes)))
    for bstart, bend in intervals:
        if bstart < slot_end and bend > slot_start:
            return True
    return False


def build_study_plan(*, due_items: Iterable[Dict[str, Any]], mastery_topics: Iterable[Dict[str, Any]],
                     minutes_per_day: int = 30, days: int = 7, start: Optional[date] = None,
                     loose_ends: int = 0, learner_name: str = "",
                     deadlines: Optional[Iterable[Any]] = None,
                     busy_blocks: Optional[Iterable[Dict[str, Any]]] = None,
                     timezone: Any = None,
                     start_hour: Any = None) -> Dict[str, Any]:
    """Build a deterministic, time-boxed study plan from Zivo's real learning state.

    The plan is a suggestion only (no scores, streaks or shaming): due reviews
    come first, then weak-accuracy topics, then a short read/recall block.
    Optional deadlines add one bounded prep block before each active deadline
    (nearest first), skipping days whose study slot overlaps a busy block.
    """
    def _clamp_int(value, default, lo, hi):
        try:
            n = int(default if value is None else value)
        except (TypeError, ValueError):
            n = default
        return max(lo, min(n, hi))

    minutes = _clamp_int(minutes_per_day, 30, 5, 600)
    n_days = _clamp_int(days, 7, 1, 60)
    tz = _plan_tzinfo(timezone)
    if start is None:
        if tz is not None:
            start = datetime.now(tz).date()
        else:
            start = date.today()
    hour = _clamp_int(start_hour, 18, 0, 23) if start_hour is not None else 18
    due = max(0, len([x for x in (due_items or []) if isinstance(x, dict)]))
    topics = []
    for t in (mastery_topics or []):
        if not isinstance(t, dict):
            continue
        name = str(t.get("topic") or "").strip()
        if not name or name.lower() in ("all topics", "general"):
            continue
        raw_acc = t.get("accuracy") if t.get("accuracy") is not None else t.get("quiz_accuracy")
        try:
            accuracy = float(raw_acc) if raw_acc is not None else None
        except (TypeError, ValueError):
            accuracy = None
        try:
            total = int(t.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        try:
            due_t = int(t.get("due") or t.get("due_now") or 0)
        except (TypeError, ValueError):
            due_t = 0
        topics.append({"topic": name[:80], "accuracy": accuracy, "total": total, "due": due_t,
                       "mastered": int(t.get("mastered") or 0) if str(t.get("mastered") or "").isdigit() else 0})

    def weakness(t: Dict[str, Any]):
        acc = t.get("accuracy")
        acc_rank = acc if acc is not None else 55.0
        return (acc_rank, -t.get("due", 0), -t.get("total", 0), t.get("topic", ""))

    topics.sort(key=weakness)
    remaining_due = due
    day_list: List[Dict[str, Any]] = []
    total_planned = 0
    for d_idx in range(n_days):
        day_date = start + timedelta(days=d_idx)
        plan_minutes = minutes
        blocks: List[Dict[str, Any]] = []
        budget = plan_minutes
        # 1. Due reviews first, spread across the first days (up to 55% of each day).
        if remaining_due > 0 and budget >= 5:
            review_cap = max(5, int(minutes * 0.55))
            take = min(remaining_due, max(1, review_cap // 4))
            if take > 1 and remaining_due > n_days:
                take = max(1, min(remaining_due, int(math.ceil(remaining_due / max(1, n_days - d_idx)))))
            take = min(remaining_due, take)
            block_min = min(budget, max(5, min(review_cap, take * 4)))
            blocks.append({"kind": "review", "title": "Due reviews", "detail": "%d item%s from your review queue, mixed by topic." % (take, "" if take == 1 else "s"),
                           "minutes": block_min, "item_count": take})
            remaining_due -= take
            budget -= block_min
        # 2. One weak-topic focus block (rotate through topics).
        if topics and budget >= 5:
            topic = topics[d_idx % len(topics)]
            if d_idx >= len(topics) and len(topics) > 1:
                # On later passes prefer the weakest that was not used recently.
                topic = topics[(d_idx) % len(topics)]
            topic_min = max(5, min(budget, int(round(minutes * 0.35 / 5.0) * 5) or 10))
            acc_txt = ""
            if topic.get("accuracy") is not None:
                acc_txt = " Accuracy so far: %s%%." % str(round(float(topic["accuracy"]), 1)).rstrip("0").rstrip(".")
            blocks.append({"kind": "practice", "title": "Practice: " + topic["topic"],
                           "detail": "Short recall and one fresh quick check so the idea sticks." + acc_txt,
                           "minutes": topic_min, "topic": topic["topic"]})
            budget -= topic_min
        # 3. If loose ends were reported and there is room, add a tidy-up block.
        if loose_ends > 0 and d_idx == 0 and budget >= 5:
            tune_min = min(budget, 5 * max(1, min(3, loose_ends)))
            blocks.append({"kind": "tidy", "title": "Loose ends", "detail": "Finish %d unanswered or unfinished item%s." % (loose_ends, "" if loose_ends == 1 else "s"),
                           "minutes": tune_min})
            budget -= tune_min
        if not blocks:
            blocks.append({"kind": "read", "title": "Light review", "detail": "Ask Zivo one question you have been meaning to explore.", "minutes": min(budget, minutes)})
            budget -= blocks[-1]["minutes"]
        planned = sum(int(b.get("minutes") or 0) for b in blocks)
        total_planned += planned
        day_list.append({"date": day_date.isoformat(), "weekday": day_date.strftime("%A"), "minutes": planned, "blocks": blocks})
    # Optional deadline-prep blocks: one per active deadline, nearest first, only
    # when that day still has budget and the study slot does not overlap busy time.
    parsed_deadlines = []
    for raw in (deadlines or []):
        parsed = _parse_plan_deadline(raw, tz)
        if parsed is not None:
            parsed_deadlines.append(parsed)
    if parsed_deadlines:
        parsed_deadlines.sort(key=lambda d: (str(d.get("due_at") or ""), d.get("title") or ""))
        busy_intervals = _plan_busy_intervals(busy_blocks, tz)
        day_by_date = {date.fromisoformat(d["date"]): d for d in day_list}
        for dl in parsed_deadlines:
            due_date = dl["due_date"]
            candidates = sorted([d for d in day_by_date if d < due_date], reverse=True)
            for cand in candidates:
                day = day_by_date[cand]
                blocks_today = day.get("blocks") or []
                used = sum(int(b.get("minutes") or 0) for b in blocks_today)
                remaining = minutes - used
                prep_min = 0
                trim_read = False
                if remaining >= 5:
                    prep_min = max(5, min(remaining, min(20, max(5, minutes // 3))))
                    prep_min = min(prep_min, remaining)
                else:
                    read_blocks = [b for b in blocks_today if b.get("kind") == "read"]
                    read_total = sum(int(b.get("minutes") or 0) for b in read_blocks)
                    if read_total >= 10:
                        prep_min = max(5, min(10, read_total // 2))
                        trim_read = True
                if prep_min < 5:
                    continue
                if _slot_overlaps_busy(cand, hour, prep_min, tz, busy_intervals):
                    continue
                if trim_read:
                    need = prep_min
                    for rb in blocks_today:
                        if need <= 0:
                            break
                        if rb.get("kind") != "read":
                            continue
                        take = min(need, max(0, int(rb.get("minutes") or 0)))
                        rb["minutes"] = int(rb.get("minutes") or 0) - take
                        need -= take
                    day["blocks"] = [rb for rb in blocks_today if int(rb.get("minutes") or 0) > 0]
                    if not day["blocks"]:
                        day["blocks"] = [{"kind": "read", "title": "Light review",
                                          "detail": "Ask Zivo one question you have been meaning to explore.",
                                          "minutes": max(1, prep_min)}]
                    day["minutes"] = sum(int(b.get("minutes") or 0) for b in day["blocks"])
                else:
                    day["minutes"] = day.get("minutes", 0) + prep_min
                    total_planned += prep_min
                day.setdefault("blocks", []).append({
                    "kind": "deadline",
                    "title": ("Deadline prep: " + dl["title"])[:120],
                    "detail": "One short preparation block before %s is due (%s)." % (dl["title"], due_date.isoformat()),
                    "minutes": prep_min,
                    "deadline_at": dl["due_at"],
                })
                break
    return {
        "days": day_list, "days_count": n_days, "minutes_per_day": minutes, "total_minutes": total_planned,
        "due_total": due, "topics": [t["topic"] for t in topics[:6]], "loose_ends": max(0, int(loose_ends or 0)),
        "learner_name": _clean_text(learner_name, 80),
        "note": "A flexible suggestion, not a deadline. Skip a day or shorten a block whenever you need.",
    }


def plan_to_ics_events(plan: Dict[str, Any], *, start_hour: int = 18) -> List[Dict[str, Any]]:
    """Turn a build_study_plan() result into calendar events (one event per day)."""
    events = []
    hour = max(0, min(23, int(start_hour if start_hour is not None else 18)))
    for day in (plan or {}).get("days") or []:
        date_s = str(day.get("date") or "")
        if not date_s:
            continue
        titles = [b.get("title") for b in day.get("blocks") or [] if b.get("title")]
        mins = int(day.get("minutes") or 30)
        try:
            d = date.fromisoformat(date_s)
            start_dt = datetime.combine(d, dtime(hour=hour, minute=0))
            end_dt = start_dt + timedelta(minutes=mins)
        except ValueError:
            continue
        desc = "\n".join("- %s (%s min): %s" % (b.get("title"), b.get("minutes"), b.get("detail") or "") for b in day.get("blocks") or [])
        events.append({
            "uid": "zivo-plan-%s@zivo.local" % date_s,
            "summary": "Zivo study: " + ", ".join(str(t) for t in titles[:2]),
            "description": desc[:1800],
            "start": start_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "end": end_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "alarm_minutes": 10,
        })
    return events
