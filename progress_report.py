#!/usr/bin/env python3
"""HTML/CSV renderers for Zivo progress reports and the Today digest reminder text.

Pure stdlib module; consumes the dict shapes returned by history_db.digest()
and history_db.progress_report().
"""
from __future__ import annotations

import csv
import html
import io
from typing import Any, Dict, Iterable, List, Optional

_LONG_DASH_RE = __import__("re").compile(r"[\u2012\u2013\u2014\u2015]")


def _clean(value: Any, limit: int = 500) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    return s.replace("\r\n", "\n").replace("\r", "\n").strip()[:limit]


def _esc(value: Any, limit: int = 500) -> str:
    return html.escape(_clean(value, limit), quote=True)


def _num(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return ("%.2f" % value).rstrip("0").rstrip(".")
    return str(value)


def _acc(accuracy: Any, correct: Any, answered: Any) -> str:
    if accuracy is None:
        return "Not enough data yet"
    return "%s%% (%s of %s)" % (_num(accuracy), _num(correct), _num(answered))


def _csv_safe(cell: Any) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    s = _num(cell) if not isinstance(cell, str) else cell
    s = "" if s is None else str(s)
    if s[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + s
    stripped = s.lstrip(" \t\r\n")
    if stripped[:1] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def report_csv(report: Dict[str, Any]) -> str:
    """Long-format CSV report (section,key,label,window,from,to,value,numerator,denominator,unit)."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    cols = ["section", "key", "label", "window", "from", "to", "value", "numerator", "denominator", "unit"]
    writer.writerow(cols)
    report = report if isinstance(report, dict) else {}
    rng = report.get("range") if isinstance(report.get("range"), dict) else {}

    def row(section: str, key: str, label: str, window: str = "", frm: str = "", to: str = "",
            value: Any = "", numerator: Any = "", denominator: Any = "", unit: str = ""):
        writer.writerow([_csv_safe(x) for x in [section, key, label, window, frm, to, value, numerator, denominator, unit]])

    row("meta", "generated_at", "Generated at", value=report.get("generated_at") or "")
    row("meta", "learner", "Learner", value=(report.get("learner") or {}).get("name") or "")
    row("meta", "range_from", "Range from", value=rng.get("from") or "")
    row("meta", "range_to", "Range to", value=rng.get("to") or "")
    row("meta", "range_days", "Range days", value=rng.get("days") or "")
    for wname in ("7", "30", "90"):
        w = (report.get("windows") or {}).get(wname)
        if not isinstance(w, dict):
            continue
        frm, to = w.get("from") or "", w.get("to") or ""
        row("window", "active_days", "Active days", wname, frm, to, w.get("active_days"), unit="days")
        row("window", "sessions", "Chats with messages", wname, frm, to, w.get("sessions"))
        row("window", "messages", "Messages", wname, frm, to, w.get("messages"))
        row("window", "learner_messages", "Learner messages", wname, frm, to, w.get("learner_messages"))
        row("window", "study_blocks", "Study aids", wname, frm, to, w.get("study_blocks"))
        row("window", "quizzes_served", "Quick checks served", wname, frm, to, w.get("quizzes_served"))
        row("window", "quizzes_answered", "Quick checks answered", wname, frm, to, w.get("quizzes_answered"))
        row("window", "quiz_correct", "Quick checks correct", wname, frm, to, w.get("quiz_correct"))
        row("window", "quiz_accuracy", "Quick-check accuracy", wname, frm, to, w.get("quiz_accuracy"), w.get("quiz_correct"), w.get("quizzes_answered"), "%")
        row("window", "review_attempts", "Review attempts", wname, frm, to, w.get("review_attempts"))
        row("window", "review_accuracy", "Review-room quiz accuracy", wname, frm, to, w.get("review_accuracy"), w.get("review_quiz_correct"), w.get("review_quiz_attempts"), "%")
        row("window", "flashcard_attempts", "Flashcard ratings", wname, frm, to, w.get("flashcard_attempts"))
        row("window", "flashcard_recalls", "Flashcard recalls", wname, frm, to, w.get("flashcard_recalls"))
        row("window", "spoken_sec", "Spoken seconds", wname, frm, to, w.get("spoken_sec"), unit="seconds")
        row("window", "avg_wpm", "Average speaking pace", wname, frm, to, w.get("avg_wpm"), unit="wpm")
        row("window", "items_reviewed", "Distinct review items attempted", wname, frm, to, w.get("items_reviewed"))
        row("window", "items_mastered", "Items mastered in window", wname, frm, to, w.get("items_mastered"))
        row("window", "focus_sessions", "Focus sessions", wname, frm, to, w.get("focus_sessions"))
        row("window", "focus_minutes", "Focus minutes", wname, frm, to, w.get("focus_minutes"), unit="minutes")
        row("window", "plan_done", "Plan items done", wname, frm, to, w.get("plan_done"))
        row("window", "plan_due", "Plan items due", wname, frm, to, w.get("plan_due"))
        row("window", "plan_pct", "Plan completion", wname, frm, to, w.get("plan_pct"), w.get("plan_done"), w.get("plan_due"), "%")
        row("window", "three_done", "Today's Three done", wname, frm, to, w.get("three_done"))
        row("window", "three_total", "Today's Three shown", wname, frm, to, w.get("three_total"))
        row("window", "three_pct", "Today's Three completion", wname, frm, to, w.get("three_pct"), w.get("three_done"), w.get("three_total"), "%")
    mn = report.get("mastery_now") if isinstance(report.get("mastery_now"), dict) else {}
    for key in ("total_items", "new", "learning", "familiar", "mastered", "due_now"):
        row("mastery_now", key, key.replace("_", " ").title(), value=mn.get(key))
    row("mastery_now", "next_due_at", "Next due at", value=mn.get("next_due_at") or "")
    for t in report.get("topics") or []:
        if not isinstance(t, dict):
            continue
        topic = str(t.get("topic") or "General")
        row("topic", "total", "Items", value=t.get("total"), unit=topic)
        row("topic", "quiz_accuracy", "Quiz accuracy", value=t.get("quiz_accuracy"), numerator=t.get("quiz_correct"), denominator=t.get("quiz_attempts"), unit="% " + topic)
        row("topic", "flashcard_attempts", "Flashcard ratings", value=t.get("flashcard_attempts"), unit=topic)
        row("topic", "due", "Due now", value=t.get("due"), unit=topic)
        row("topic", "mastered", "Mastered", value=t.get("mastered"), unit=topic)
    for d in report.get("daily") or []:
        if not isinstance(d, dict):
            continue
        day = str(d.get("date") or "")
        row("daily", "messages", "Messages that day", frm=day, to=day, value=(int(d.get("user_messages") or 0) + int(d.get("assistant_messages") or 0)))
        row("daily", "quiz_answered", "Quick checks answered", frm=day, to=day, value=d.get("quiz_answered"))
        row("daily", "review_attempts", "Review attempts", frm=day, to=day, value=d.get("review_attempts"))
        row("daily", "spoken_sec", "Spoken seconds", frm=day, to=day, value=d.get("spoken_sec"), unit="seconds")
        row("daily", "focus_minutes", "Focus minutes", frm=day, to=day, value=d.get("focus_minutes"), unit="minutes")
        row("daily", "focus_sessions", "Focus sessions", frm=day, to=day, value=d.get("focus_sessions"))
        row("daily", "plan_done", "Plan items done", frm=day, to=day, value=d.get("plan_done"))
        row("daily", "plan_due", "Plan items due", frm=day, to=day, value=d.get("plan_due"))
        row("daily", "three_done", "Today's Three done", frm=day, to=day, value=d.get("three_done"))
        row("daily", "three_total", "Today's Three shown", frm=day, to=day, value=d.get("three_total"))
    for note in report.get("notes") or []:
        row("note", "note", "Note", value=_clean(note))
    return buf.getvalue()


def report_html(report: Dict[str, Any]) -> str:
    """Self-contained print-ready HTML progress report (flat solid styles, no external assets)."""
    report = report if isinstance(report, dict) else {}
    rng = report.get("range") if isinstance(report.get("range"), dict) else {}
    learner = (report.get("learner") or {}).get("name") or "Learner"
    title = "Zivo progress report - %s" % rng.get("from", "") + (" to " + rng.get("to", "") if rng.get("to") and rng.get("to") != rng.get("from") else "")
    css = """
    *{box-sizing:border-box} body{margin:0;background:#fcfcfa;color:#121212;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;line-height:1.5}
    .page{max-width:960px;margin:0 auto;padding:36px 28px 60px}
    header{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;border-bottom:1px solid #d8d6ce;padding-bottom:18px;margin-bottom:24px}
    h1{font-size:28px;line-height:1.15;margin:0 0 6px;letter-spacing:-.02em} h2{font-size:18px;margin:28px 0 10px}
    .muted{color:#6c7380;font-size:13px} .toolbar{display:flex;gap:8px;flex-wrap:wrap}
    button{border:1px solid #121212;background:#121212;color:#fff;border-radius:999px;padding:7px 14px;font:inherit;font-size:13px;font-weight:650;cursor:pointer}
    button.secondary{background:#fff;color:#121212}
    .cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:14px 0 6px}
    .card{border:1px solid #d8d6ce;border-radius:14px;background:#fff;padding:14px}
    .card b{display:block;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#6c7380;margin-bottom:4px}
    .big{font-size:24px;font-weight:800;letter-spacing:-.02em}
    table{width:100%;border-collapse:collapse;margin:8px 0 18px;font-size:14px}
    th,td{padding:8px 10px;border-bottom:1px solid #e6e3db;text-align:left;vertical-align:top}
    th{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#6c7380;font-weight:700;background:#f6f6f3}
    td.num,th.num{text-align:right;white-space:nowrap}
    .note{border:1px solid #d8d6ce;border-radius:12px;background:#fff;padding:12px 14px;margin:12px 0;font-size:13px;color:#4f5560}
    .defs{font-size:12.5px;color:#6c7380} .defs li{margin-bottom:4px}
    @media(max-width:640px){.cards{grid-template-columns:1fr}.page{padding:20px 14px 40px}}
    @media print{body{background:#fff}.toolbar{display:none}.page{max-width:none;padding:0} .card,tr{break-inside:avoid} a{color:inherit;text-decoration:none}}
    """
    def e(v: Any, lim: int = 500) -> str:
        return _esc(v, lim)

    parts: List[str] = [
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
        "<title>%s</title><style>%s</style></head><body><div class=\"page\">" % (e(title, 160), css),
        "<header><div><h1>%s</h1>" % e(title, 160),
        "<div class=\"muted\">Prepared for %s · Range %s to %s (%s days) · Generated %s</div></div>" % (
            e(learner, 100), e(rng.get("from") or "", 20), e(rng.get("to") or "", 20), e(rng.get("days") or "", 6),
            e(str(report.get("generated_at") or "")[:19].replace("T", " "), 30)),
        "<div class=\"toolbar\"><button type=\"button\" onclick=\"window.print()\">Print / Save PDF</button></div></header>",
    ]
    notes = [n for n in (report.get("notes") or []) if str(n).strip()]
    for note in notes:
        parts.append("<div class=\"note\">%s</div>" % e(note, 400))
    # Window comparison
    parts.append("<h2>At a glance</h2><table><thead><tr><th>Window</th><th class=\"num\">Active days</th><th class=\"num\">Messages</th><th class=\"num\">Quizzes answered</th><th>Quiz accuracy</th><th>Review accuracy</th><th class=\"num\">Items reviewed</th><th class=\"num\">Spoken time</th></tr></thead><tbody>")
    for wname, label in (("7", "Last 7 days"), ("30", "Last 30 days"), ("90", "Last 90 days")):
        w = (report.get("windows") or {}).get(wname) or {}
        spoken = w.get("spoken_sec")
        spoken_txt = ("%s min" % _num(round(float(spoken) / 60.0, 1))) if spoken else "0 min"
        parts.append(
            "<tr><td><b>%s</b><div class=\"muted\">%s to %s</div></td><td class=\"num\">%s</td><td class=\"num\">%s</td>"
            "<td class=\"num\">%s</td><td>%s</td><td>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % (
                e(label, 30), e(w.get("from") or "", 20), e(w.get("to") or "", 20),
                e(w.get("active_days", 0)), e(w.get("messages", 0)), e(w.get("quizzes_answered", 0)),
                e(_acc(w.get("quiz_accuracy"), w.get("quiz_correct"), w.get("quizzes_answered")), 80),
                e(_acc(w.get("review_accuracy"), w.get("review_quiz_correct"), w.get("review_quiz_attempts")), 80),
                e(w.get("items_reviewed", 0)), e(spoken_txt, 30),
            )
        )
    parts.append("</tbody></table>")
    # Follow-through extras (focus, plan, Today's Three)
    parts.append("<h2>Follow-through</h2><table><thead><tr><th>Window</th><th class=\"num\">Focus sessions</th><th class=\"num\">Focus minutes</th><th>Plan completion</th><th>Today's Three</th></tr></thead><tbody>")
    for wname, label in (("7", "Last 7 days"), ("30", "Last 30 days"), ("90", "Last 90 days"), ("primary", "Selected range")):
        w = (report.get("windows") or {}).get(wname) or {}
        if not w:
            continue
        plan_done, plan_due = w.get("plan_done"), w.get("plan_due")
        plan_pct = w.get("plan_pct")
        plan_txt = ("%s of %s (%s%%)" % (_num(plan_done or 0), _num(plan_due or 0), _num(plan_pct))) if plan_pct is not None else "No plan items due"
        three_done, three_total = w.get("three_done"), w.get("three_total")
        three_pct = w.get("three_pct")
        three_txt = ("%s of %s (%s%%)" % (_num(three_done or 0), _num(three_total or 0), _num(three_pct))) if three_pct is not None else "No checkmarks recorded"
        parts.append("<tr><td><b>%s</b></td><td class=\"num\">%s</td><td class=\"num\">%s</td><td>%s</td><td>%s</td></tr>" % (
            e(label, 30), e(w.get("focus_sessions", 0)), e("%s min" % _num(w.get("focus_minutes") or 0), 30),
            e(plan_txt, 80), e(three_txt, 80),
        ))
    parts.append("</tbody></table>")
    # Mastery now
    mn = report.get("mastery_now") if isinstance(report.get("mastery_now"), dict) else {}
    parts.append("<h2>Learning map now</h2><div class=\"cards\">")
    for label, key in (("Total review items", "total_items"), ("Due now", "due_now"), ("Mastered", "mastered")):
        parts.append("<div class=\"card\"><b>%s</b><div class=\"big\">%s</div></div>" % (e(label), e(mn.get(key, 0))))
    parts.append("</div>")
    # Topics
    topics = [t for t in (report.get("topics") or []) if isinstance(t, dict)]
    parts.append("<h2>Topics</h2>")
    if topics:
        parts.append("<table><thead><tr><th>Topic</th><th class=\"num\">Items</th><th class=\"num\">Due</th><th class=\"num\">Mastered</th><th>Quiz accuracy</th><th class=\"num\">Flashcard ratings</th><th class=\"num\">Recalls</th></tr></thead><tbody>")
        for t in topics:
            parts.append("<tr><td>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % (
                e(t.get("topic") or "General", 100), e(t.get("total", 0)), e(t.get("due", 0)), e(t.get("mastered", 0)),
                e(_acc(t.get("quiz_accuracy"), t.get("quiz_correct"), t.get("quiz_attempts")), 80),
                e(t.get("flashcard_attempts", 0)), e(t.get("flashcard_recalls", 0)),
            ))
        parts.append("</tbody></table>")
    else:
        parts.append("<div class=\"note\">No topic practice data yet. Answer a quick check or review a flashcard to start the map.</div>")
    # Daily
    daily = [d for d in (report.get("daily") or []) if isinstance(d, dict)]
    if daily:
        parts.append("<h2>Daily activity</h2><table><thead><tr><th>Date</th><th class=\"num\">Your messages</th><th class=\"num\">Zivo replies</th><th class=\"num\">Quick checks answered</th><th class=\"num\">Review attempts</th><th class=\"num\">Spoken time</th><th class=\"num\">Focus minutes</th></tr></thead><tbody>")
        for d in daily[-31:]:
            sp = d.get("spoken_sec")
            sp_txt = ("%s s" % _num(sp)) if sp else "0 s"
            parts.append("<tr><td>%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td><td class=\"num\">%s</td></tr>" % (
                e(d.get("date") or "", 20), e(d.get("user_messages", 0)), e(d.get("assistant_messages", 0)),
                e(d.get("quiz_answered", 0)), e(d.get("review_attempts", 0)), e(sp_txt, 20),
                e(_num(d.get("focus_minutes") or 0)),
            ))
        parts.append("</tbody></table>")
    defs = report.get("definitions") if isinstance(report.get("definitions"), dict) else {}
    if defs:
        parts.append("<h2>How these numbers are counted</h2><ul class=\"defs\">")
        for k, v in defs.items():
            parts.append("<li><b>%s:</b> %s</li>" % (e(k.replace("_", " "), 60), e(v, 400)))
        parts.append("</ul>")
    parts.append("</div></body></html>")
    return "".join(parts)


def digest_reminder_text(digest: Dict[str, Any], *, now: Optional[str] = None) -> str:
    """Calm one-line notification body for the optional morning digest; empty when quiet."""
    if not isinstance(digest, dict) or not digest.get("has_activity"):
        return ""
    today = digest.get("today") if isinstance(digest.get("today"), dict) else {}
    due = digest.get("due") if isinstance(digest.get("due"), dict) else {}
    bits: List[str] = []
    chats = len(today.get("sessions") or [])
    if chats:
        bits.append("%d chat%s" % (chats, "" if chats == 1 else "s"))
    checks = today.get("checks") if isinstance(today.get("checks"), dict) else {}
    if checks.get("answered"):
        bits.append("%d quick check%s right" % (int(checks.get("correct") or 0), "" if int(checks.get("correct") or 0) == 1 else "s"))
    spoken = today.get("dictation") if isinstance(today.get("dictation"), dict) else {}
    if spoken.get("spoken_sec"):
        mins = max(1, int(round(float(spoken.get("spoken_sec") or 0) / 60.0)))
        bits.append("%d min spoken" % mins)
    if not bits:
        return ""
    line = "Today: " + ", ".join(bits) + "."
    if int(due.get("due_now") or 0) > 0:
        line += " %d review item%s due." % (int(due["due_now"]), "" if int(due["due_now"]) == 1 else "s")
    return _clean(line, 240)


def format_digest_text(digest: Dict[str, Any]) -> str:
    """Human/CLI-readable multi-line summary of a Today digest."""
    if not isinstance(digest, dict):
        return ""
    due = digest.get("due") if isinstance(digest.get("due"), dict) else {}
    today = digest.get("today") if isinstance(digest.get("today"), dict) else {}
    checks = today.get("checks") if isinstance(today.get("checks"), dict) else {}
    dic = today.get("dictation") if isinstance(today.get("dictation"), dict) else {}
    lines = [
        "Zivo digest for %s (%s)" % (digest.get("date") or "", digest.get("timezone") or "local"),
        "Activity: %s" % ("yes" if digest.get("has_activity") else "no study activity today"),
        "Due reviews: %s now (%s new, %s review due)" % (due.get("due_now", 0), due.get("new", 0), due.get("due_reviews", 0)),
        "Today: %s learner messages, %s Zivo replies, %s study aids" % (
            today.get("learner_messages", 0), today.get("assistant_messages", 0),
            (today.get("study_blocks") or {}).get("total", 0) if isinstance(today.get("study_blocks"), dict) else 0),
        "Quick checks: %s answered, %s correct%s" % (
            checks.get("answered", 0), checks.get("correct", 0),
            (" (%s%%)" % checks.get("accuracy")) if checks.get("accuracy") is not None else ""),
        "Speaking: %s turns, %s s, %s wpm avg" % (dic.get("turns", 0), dic.get("spoken_sec", 0), dic.get("avg_wpm") or "-"),
        "Next step: " + str(digest.get("next_step") or ""),
    ]
    loose = digest.get("loose_ends") or []
    if loose:
        lines.append("Loose ends:")
        for item in loose[:5]:
            if not isinstance(item, dict):
                continue
            lines.append("- [%s] %s (%s)" % (item.get("kind") or "item", _clean(item.get("prompt_preview") or "", 100), _clean(item.get("session_title") or "", 60)))
    return "\n".join(lines)
