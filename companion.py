#!/usr/bin/env python3
"""Deterministic learner companion state, snapshots and bookmarks.

The companion is intentionally rule-based: no LLM call is needed to remember
where a learner stopped, what they wanted to revisit, or which single next
step to offer when they return. All state is bounded and stored inside the
existing learner learning prefs (``learner_profile.prefs['learning']['companion']``)
so no schema change is required. Session metadata remains canonical for
roadmaps, lessons and exit tickets.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import chat_learning
import history_db
import keep_learning

COMPANION_VERSION = 1
MAX_CALLBACKS = 20
MAX_OPEN_LOOPS = 30
MAX_SELF_ASSESSMENTS = 60
MAX_BOOKMARKS = 20
MAX_NOTES_ITEMS = 20
MAX_EVENTS = 120
MAX_NUDGE_LOG = 30
VALID_ENERGY = ("", "fumes", "steady", "sharp")
VALID_ACTION = ("bookmark", "checkin", "self_assess", "callback", "callback_action",
                "park", "park_action", "event", "forget", "nudge_seen", "remember")
VALID_SELF = ("solid", "not_yet", "unsure")
STATUS_LABELS = {
    "todo": "Up next",
    "in_progress": "Learning",
    "covered": "Learning",
    "needs_review": "Needs a refresh",
    "mastered": "Solid",
}

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")


def _clean(value: Any, limit: int = 240) -> str:
    text = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].rstrip()


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_list(value: Any, limit: int) -> List[Any]:
    if not isinstance(value, list):
        return []
    return value[:limit]


def _norm_last_session(raw: Any) -> Dict[str, Any]:
    d = raw if isinstance(raw, dict) else {}
    path = d.get("path") if isinstance(d.get("path"), dict) else {}
    return {
        "session_id": _clean(d.get("session_id"), 80),
        "title": _clean(d.get("title"), 120),
        "topic": _clean(d.get("topic"), 100),
        "can_now": _clean(d.get("can_now"), 220),
        "still_shaky": _clean(d.get("still_shaky"), 220),
        "next_time": _clean(d.get("next_time"), 220),
        "next_title": _clean(d.get("next_title"), 100),
        "next_prompt": _clean(d.get("next_prompt"), 220),
        "next_item_id": _clean(d.get("next_item_id"), 60),
        "current_id": _clean(d.get("current_id"), 60),
        "current_title": _clean(d.get("current_title"), 100),
        "current_prompt": _clean(d.get("current_prompt"), 220),
        "minutes": max(1, min(180, int(d.get("minutes") or 5))) if str(d.get("minutes") or "").isdigit() else 5,
        "path": {
            "topic": _clean(path.get("topic"), 100),
            "total": max(0, min(999, int(path.get("total") or 0) if str(path.get("total") or "").isdigit() else 0)),
            "solid": max(0, min(999, int(path.get("solid") or 0) if str(path.get("solid") or "").isdigit() else 0)),
            "learning": max(0, min(999, int(path.get("learning") or 0) if str(path.get("learning") or "").isdigit() else 0)),
            "refresh": max(0, min(999, int(path.get("refresh") or 0) if str(path.get("refresh") or "").isdigit() else 0)),
            "up_next": max(0, min(999, int(path.get("up_next") or 0) if str(path.get("up_next") or "").isdigit() else 0)),
            "current_id": _clean(path.get("current_id"), 60),
            "current_title": _clean(path.get("current_title"), 100),
            "next_title": _clean(path.get("next_title"), 100),
            "next_prompt": _clean(path.get("next_prompt"), 220),
            "next_item_id": _clean(path.get("next_item_id"), 60),
        },
        "updated_at": _clean(d.get("updated_at") or d.get("saved_at"), 40),
        "saved_at": _clean(d.get("saved_at"), 40),
    }


def _norm_checkin(raw: Any) -> Dict[str, Any]:
    d = raw if isinstance(raw, dict) else {}
    energy = str(d.get("energy") or "").strip().lower()
    if energy not in VALID_ENERGY:
        energy = ""
    try:
        minutes = int(d.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if minutes not in (0, 2, 10, 25, 45, 60):
        minutes = max(0, min(180, minutes))
    return {
        "day": _clean(d.get("day"), 12),
        "energy": energy,
        "minutes": minutes,
        "intention": _clean(d.get("intention"), 140),
        "at": _clean(d.get("at"), 40),
    }


def _norm_callback(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    topic = _clean(raw.get("topic"), 100)
    title = _clean(raw.get("title"), 100)
    prompt = _clean(raw.get("prompt"), 220)
    if not (topic or title or prompt):
        return None
    cid = _clean(raw.get("id"), 60) or ("cb-" + _clean(topic or title or "idea", 24).lower().replace(" ", "-"))
    return {
        "id": cid,
        "topic": topic or title,
        "title": title or topic,
        "prompt": prompt or ("Quiz me on " + (title or topic) + " with one fresh question."),
        "item_id": _clean(raw.get("item_id"), 60),
        "session_id": _clean(raw.get("session_id"), 80),
        "due_day": _clean(raw.get("due_day"), 12),
        "created_at": _clean(raw.get("created_at"), 40),
        "last_shown_day": _clean(raw.get("last_shown_day"), 12),
        "status": _clean(raw.get("status"), 20) or "active",
    }


def _norm_open_loop(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    question = _clean(raw.get("question"), 300)
    if not question:
        return None
    return {
        "id": _clean(raw.get("id"), 60),
        "question": question,
        "source": _clean(raw.get("source"), 40) or "chat",
        "session_id": _clean(raw.get("session_id"), 80),
        "at": _clean(raw.get("at"), 40),
    }


def normalize_companion(raw: Any) -> Dict[str, Any]:
    d = raw if isinstance(raw, dict) else {}
    callbacks: List[Dict[str, Any]] = []
    for item in d.get("callbacks") or []:
        norm = _norm_callback(item)
        if norm is not None and norm["status"] == "active":
            callbacks.append(norm)
    loops: List[Dict[str, Any]] = []
    for item in d.get("open_loops") or []:
        norm = _norm_open_loop(item)
        if norm is not None:
            loops.append(norm)
    assessments: List[Dict[str, Any]] = []
    for item in d.get("self_assessments") or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        if status not in VALID_SELF:
            continue
        assessments.append({
            "session_id": _clean(item.get("session_id"), 80),
            "message_id": str(item.get("message_id") or "")[:40],
            "item_id": _clean(item.get("item_id"), 60),
            "topic": _clean(item.get("topic"), 100),
            "title": _clean(item.get("title"), 120),
            "status": status,
            "quote": _clean(item.get("quote"), 220),
            "at": _clean(item.get("at"), 40),
        })
    bookmarks: List[Dict[str, Any]] = []
    for item in d.get("bookmarks") or []:
        if not isinstance(item, dict):
            continue
        lines = item.get("lines") if isinstance(item.get("lines"), list) else []
        clean_lines = [_clean(x, 220) for x in lines if _clean(x, 220)]
        if not clean_lines:
            continue
        bookmarks.append({
            "session_id": _clean(item.get("session_id"), 80),
            "topic": _clean(item.get("topic"), 100),
            "lines": clean_lines[:5],
            "at": _clean(item.get("at"), 40),
        })
    events: List[Dict[str, str]] = []
    for item in d.get("events") or []:
        if not isinstance(item, dict):
            continue
        kind = _clean(item.get("kind"), 40)
        if not kind:
            continue
        events.append({
            "day": _clean(item.get("day"), 12),
            "key": _clean(item.get("key"), 140),
            "kind": kind,
            "ref": _clean(item.get("ref"), 100),
        })
    nudge_log: List[Dict[str, str]] = []
    for item in d.get("nudge_log") or []:
        if not isinstance(item, dict):
            continue
        key = _clean(item.get("key"), 140)
        if key:
            nudge_log.append({"day": _clean(item.get("day"), 12), "key": key})
    return {
        "version": COMPANION_VERSION,
        "enabled": bool(d.get("enabled", True)),
        "last_session": _norm_last_session(d.get("last_session")),
        "last_seen": _clean(d.get("last_seen"), 40),
        "checkin": _norm_checkin(d.get("checkin")),
        "callbacks": callbacks[-MAX_CALLBACKS:],
        "open_loops": loops[-MAX_OPEN_LOOPS:],
        "self_assessments": assessments[-MAX_SELF_ASSESSMENTS:],
        "bookmarks": bookmarks[-MAX_BOOKMARKS:],
        "events": events[-MAX_EVENTS:],
        "nudge_log": nudge_log[-MAX_NUDGE_LOG:],
        "muted_days": [_clean(x, 12) for x in (d.get("muted_days") or []) if _clean(x, 12)][-60:],
        "pinned_memory_ids": [_clean(x, 60) for x in (d.get("pinned_memory_ids") or []) if _clean(x, 60)][:20],
    }


def load_companion() -> Dict[str, Any]:
    try:
        prefs = chat_learning.load_prefs()
    except Exception:
        prefs = {}
    return normalize_companion((prefs or {}).get("companion") if isinstance(prefs, dict) else {})


def save_companion(updater: Any) -> Dict[str, Any]:
    """Mutate companion prefs atomically through the existing prefs updater."""
    def _upd(cur: Any) -> Dict[str, Any]:
        learning = dict(cur) if isinstance(cur, dict) else {}
        comp = normalize_companion(learning.get("companion"))
        new_comp = updater(copy.deepcopy(comp))
        learning["companion"] = normalize_companion(new_comp if isinstance(new_comp, dict) else comp)
        return learning

    try:
        saved = chat_learning.save_prefs(_upd)
    except Exception:
        saved = None
    if isinstance(saved, dict) and saved:
        return normalize_companion(saved.get("companion"))
    return load_companion()


def _norm_path(path: Any) -> Optional[Dict[str, Any]]:
    try:
        return keep_learning.normalize_path(path)
    except Exception:
        return None


def _path_pointer(path: Any, *, session_id: str = "") -> Dict[str, Any]:
    norm = _norm_path(path)
    if not norm:
        return {}
    items = norm.get("items") if isinstance(norm.get("items"), list) else []
    summary = norm.get("summary") if isinstance(norm.get("summary"), dict) else keep_learning.compute_summary(items)
    mastered = int(summary.get("mastered") or 0)
    covered = int(summary.get("covered") or 0)
    covered_only = max(0, covered - mastered)
    needs_review = int(summary.get("needs_review") or 0)
    in_prog = int(summary.get("in_progress") or 0)
    remaining = int(summary.get("remaining") or 0)
    up_next = remaining
    current_id = str(norm.get("current_id") or "")
    current = next((it for it in items if it.get("id") == current_id), None)
    if current is None:
        current = next((it for it in items if it.get("status") in ("needs_review", "in_progress", "todo", "covered")), None)
    if current is None and items:
        current = items[-1]
    steps: List[Dict[str, Any]] = []
    try:
        steps = keep_learning.next_steps(norm, 2) or []
    except Exception:
        steps = []
    nxt = steps[0] if steps else None
    if nxt is None and items:
        nxt = {
            "id": current.get("id") if current else "",
            "title": current.get("title") if current else "",
            "prompt": current.get("prompt") if current else "",
            "role": "next",
        }
    return {
        "topic": str(norm.get("topic") or ""),
        "session_id": session_id,
        "total": len(items),
        "solid": mastered,
        "learning": covered_only + in_prog,
        "refresh": needs_review,
        "up_next": up_next,
        "current_id": str(current.get("id") or "") if isinstance(current, dict) else "",
        "current_title": str(current.get("title") or "") if isinstance(current, dict) else "",
        "current_prompt": str(current.get("prompt") or "") if isinstance(current, dict) else "",
        "next_item_id": str((nxt or {}).get("id") or ""),
        "next_title": str((nxt or {}).get("title") or ""),
        "next_prompt": str((nxt or {}).get("prompt") or ""),
        "status": str(norm.get("status") or "learning"),
    }


def _first_sentence(text: Any, limit: int = 180) -> str:
    raw = _clean(text, 600)
    if not raw:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", raw)
    out = parts[0] if parts else raw
    return out[:limit].rstrip(" ,;:-")


def _latest_proof(prefs: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    p = prefs if isinstance(prefs, dict) else {}
    proofs = p.get("proofs") if isinstance(p.get("proofs"), list) else []
    if not proofs:
        return None
    for entry in reversed(proofs):
        if not isinstance(entry, dict):
            continue
        quote = _first_sentence(entry.get("quote") or entry.get("text") or "", 180)
        if not quote:
            continue
        at = _clean(entry.get("at") or entry.get("date") or "", 40)
        date_label = _clean(entry.get("date") or (at[:10] if at else ""), 20)
        return {
            "id": _clean(entry.get("id"), 60),
            "topic": _clean(entry.get("topic"), 100),
            "title": _clean(entry.get("title"), 140),
            "quote": quote,
            "date": date_label,
            "at": at,
        }
    return None


def record_bookmark(session_id: str, *, state: Optional[Dict[str, Any]] = None,
                    prefs: Optional[Dict[str, Any]] = None, path: Any = None,
                    ticket: Optional[Dict[str, Any]] = None, lines: Optional[List[str]] = None,
                    lesson: Any = None) -> Dict[str, Any]:
    """Save where the learner landed and remember a compact pointer for next time."""
    sid = _clean(session_id, 80)
    if not sid:
        return load_companion()
    try:
        if state is None:
            state = chat_learning.get_state(sid)
        state = state if isinstance(state, dict) else {}
    except Exception:
        state = {}
    try:
        meta = history_db.get_session_meta(sid) or {}
    except Exception:
        meta = {}
    meta_d = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    if path is None:
        path = meta_d.get("learning_path")
    path = _norm_path(path)
    pointer = _path_pointer(path, session_id=sid) if path else {}
    if ticket is None:
        ticket = state.get("exit_ticket") if isinstance(state.get("exit_ticket"), dict) else None
    raw_lines: List[str] = []
    if isinstance(lines, list):
        raw_lines = [_clean(x, 220) for x in lines if _clean(x, 220)]
    elif isinstance(ticket, dict):
        if isinstance(ticket.get("lines"), list):
            raw_lines = [_clean(x, 220) for x in ticket["lines"] if _clean(x, 220)]
        for key in ("you_can_now", "still_shaky", "next_time"):
            val = ticket.get(key)
            if isinstance(val, list):
                val = val[0] if val else ""
            if val and _clean(val, 220) and len(raw_lines) < 3:
                raw_lines.append(_clean(val, 220))
    topic = pointer.get("topic") or _clean(meta_d.get("topic") or meta.get("title") or "", 100)
    can_now = raw_lines[0] if len(raw_lines) > 0 else ""
    still_shaky = raw_lines[1] if len(raw_lines) > 1 else ""
    next_time = raw_lines[2] if len(raw_lines) > 2 else ""
    if not can_now:
        p = _latest_proof(prefs)
        if p:
            can_now = "Last time you explained " + (p.get("topic") or "an idea") + " in your own words."
        else:
            can_now = "We worked through " + (topic or "your last topic") + "."
    next_title = pointer.get("next_title") or ""
    next_prompt = pointer.get("next_prompt") or ""
    if not next_title:
        items = path.get("items") if isinstance(path, dict) and isinstance(path.get("items"), list) else []
        pick = next((it for it in items if isinstance(it, dict) and it.get("status") != "mastered"), None)
        if pick:
            next_title = _clean(pick.get("title"), 100)
            next_prompt = _clean(pick.get("prompt"), 220)
    if not next_time:
        next_time = ("Next time start with " + next_title + ".") if next_title else ("Next time revisit " + (topic or "today's idea") + ".")
    now = _now_iso()
    last_session = {
        "session_id": sid,
        "title": _clean(meta.get("title"), 120),
        "topic": topic,
        "can_now": can_now,
        "still_shaky": still_shaky,
        "next_time": next_time,
        "next_title": next_title,
        "next_prompt": next_prompt,
        "next_item_id": pointer.get("next_item_id") or "",
        "current_id": pointer.get("current_id") or "",
        "current_title": pointer.get("current_title") or "",
        "current_prompt": pointer.get("current_prompt") or "",
        "minutes": 5,
        "path": pointer,
        "updated_at": now,
        "saved_at": now,
    }
    lines_for_bookmark = [x for x in (can_now, still_shaky, next_time) if x]

    def _upd(comp: Dict[str, Any]) -> Dict[str, Any]:
        if lines_for_bookmark:
            bookmarks = list(comp.get("bookmarks") or [])
            bookmarks.append({"session_id": sid, "topic": topic, "lines": lines_for_bookmark[:5], "at": now})
            comp["bookmarks"] = bookmarks[-MAX_BOOKMARKS:]
        comp["last_session"] = _norm_last_session(last_session)
        comp["last_seen"] = now
        return comp

    return save_companion(_upd)


def sync_last_session(session_id: str, *, state: Optional[Dict[str, Any]] = None,
                      prefs: Optional[Dict[str, Any]] = None, path: Any = None,
                      lesson: Any = None) -> Dict[str, Any]:
    """Update the learner-level pointer after a turn or roadmap change."""
    sid = _clean(session_id, 80)
    if not sid:
        return load_companion()
    try:
        meta = history_db.get_session_meta(sid) or {}
    except Exception:
        meta = {}
    meta_d = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    if path is None:
        path = meta_d.get("learning_path")
    path = _norm_path(path)
    pointer = _path_pointer(path, session_id=sid) if path else {}
    existing = load_companion().get("last_session") or {}
    lesson_obj = lesson if isinstance(lesson, dict) else {}
    lesson_objective = _clean(lesson_obj.get("objective"), 200)
    lesson_can_now = ("We worked through " + lesson_objective + ".") if lesson_objective else ""
    if existing.get("session_id") == sid:
        # Preserve an existing bookmark's human lines while refreshing the path next step.
        last = dict(existing)
        if not last.get("can_now") and lesson_can_now:
            last["can_now"] = lesson_can_now
        last["path"] = pointer or last.get("path") or {}
        last["topic"] = pointer.get("topic") or last.get("topic") or _clean(meta.get("title"), 100)
        last["title"] = _clean(meta.get("title"), 120) or last.get("title") or ""
        last["next_title"] = pointer.get("next_title") or last.get("next_title") or ""
        last["next_prompt"] = pointer.get("next_prompt") or last.get("next_prompt") or ""
        last["next_item_id"] = pointer.get("next_item_id") or last.get("next_item_id") or ""
        last["current_id"] = pointer.get("current_id") or last.get("current_id") or ""
        last["current_title"] = pointer.get("current_title") or last.get("current_title") or ""
        last["current_prompt"] = pointer.get("current_prompt") or last.get("current_prompt") or ""
        last["updated_at"] = _now_iso()
    else:
        last = {
            "session_id": sid,
            "title": _clean(meta.get("title"), 120),
            "topic": pointer.get("topic") or _clean(meta.get("title"), 100),
            "can_now": lesson_can_now,
            "still_shaky": "",
            "next_time": "",
            "next_title": pointer.get("next_title") or "",
            "next_prompt": pointer.get("next_prompt") or "",
            "next_item_id": pointer.get("next_item_id") or "",
            "current_id": pointer.get("current_id") or "",
            "current_title": pointer.get("current_title") or "",
            "current_prompt": pointer.get("current_prompt") or "",
            "minutes": 5,
            "path": pointer,
            "updated_at": _now_iso(),
            "saved_at": "",
        }
    now = _now_iso()

    def _upd(comp: Dict[str, Any]) -> Dict[str, Any]:
        comp["last_session"] = _norm_last_session(last)
        comp["last_seen"] = now
        return comp

    return save_companion(_upd)


def build_closing(lesson: Any, state: Any = None, path: Any = None, proof: Any = None,
                  quiz: Any = None, message_id: Any = None) -> Dict[str, Any]:
    """Truthful closing note for one reply: taught line, optional learner quote, next."""
    lesson = lesson if isinstance(lesson, dict) else {}
    state = state if isinstance(state, dict) else {}
    items: List[str] = []
    for key in ("key_points",):
        if isinstance(lesson.get(key), list):
            items.extend(_clean(x, 140) for x in lesson[key] if _clean(x, 140))
    for sub in ("teach_back", "transfer", "remember"):
        obj = lesson.get(sub) if isinstance(lesson.get(sub), dict) else {}
        if isinstance(obj.get("key_points"), list):
            items.extend(_clean(x, 140) for x in obj["key_points"] if _clean(x, 140))
        ans = obj.get("answer")
        if isinstance(ans, str) and _clean(ans, 140):
            items.append(_clean(ans, 140))
    # Preserve order and dedupe.
    seen = set()
    know: List[str] = []
    for it in items:
        k = it.casefold()
        if k in seen:
            continue
        seen.add(k)
        know.append(it)
        if len(know) >= 3:
            break
    objective = _clean(lesson.get("objective"), 200)
    if not know and objective:
        know = [objective]
    shaky: List[str] = []
    mis = lesson.get("misconception") if isinstance(lesson.get("misconception"), dict) else {}
    if mis.get("wrong"):
        shaky.append("Watch out: " + _clean(mis.get("wrong"), 140))
    # Only use the current reply's misconception and the learner's own flags, never global unrelated state.
    want_mid = str(message_id if message_id is not None else "").strip()
    sa = state.get("self_assessment") if isinstance(state.get("self_assessment"), dict) else {}
    if sa.get("status") == "not_yet":
        sa_mid = str(sa.get("message_id") or "").strip()
        if not want_mid or not sa_mid or sa_mid == want_mid:
            shaky.append(_clean(sa.get("title") or "Something still feels wobbly", 140))
    proved = False
    quote = ""
    quote_date = ""
    if isinstance(proof, dict):
        q = _first_sentence(proof.get("quote") or proof.get("text") or "", 180)
        if q:
            proved = True
            quote = q
            at = _clean(proof.get("at") or proof.get("date") or "", 40)
            quote_date = _clean(proof.get("date") or (at[:10] if at else ""), 20)
    if not proved:
        tbs = state.get("teachbacks") if isinstance(state.get("teachbacks"), list) else []
        for tb in reversed(tbs):
            if not (isinstance(tb, dict) and int(tb.get("score") or 0) >= 70 and tb.get("text")):
                continue
            if want_mid and str(tb.get("message_id") or "").strip() != want_mid:
                continue
            proved = True
            quote = _first_sentence(tb.get("text"), 180)
            at = _clean(tb.get("at") or "", 40)
            quote_date = _clean(at[:10] if at else _today(), 20)
            break
    if proved:
        title = "In your words"
        line = quote or objective or "You explained this in your own words."
    else:
        title = "Take this with you"
        line = "We worked through " + (objective or (know[0] if know else "this idea")) + "."
    path_norm = _norm_path(path)
    next_step: Dict[str, Any] = {}
    if path_norm:
        ptr = _path_pointer(path_norm)
        if ptr.get("next_title"):
            next_step = {
                "label": "Continue: " + ptr["next_title"],
                "title": ptr["next_title"],
                "prompt": ptr.get("next_prompt") or ptr.get("current_prompt") or "",
                "item_id": ptr.get("next_item_id") or "",
                "action": "path-next",
            }
    return {
        "title": title,
        "line": line,
        "know": know,
        "shaky": shaky[:3],
        "proved": proved,
        "quote": quote,
        "date": quote_date or _today(),
        "next": next_step,
        "self_assessment": state.get("self_assessment") if isinstance(state.get("self_assessment"), dict) else None,
    }


def build_handoff(lesson: Any, state: Any = None, path: Any = None, quiz: Any = None) -> Dict[str, Any]:
    """One clear next move for the end of a reply."""
    lesson = lesson if isinstance(lesson, dict) else {}
    state = state if isinstance(state, dict) else {}
    path_norm = _norm_path(path)
    ptr = _path_pointer(path_norm) if path_norm else {}
    primary: Dict[str, Any] = {}
    secondary: Optional[Dict[str, Any]] = None

    def has_check(les: Dict[str, Any]) -> bool:
        return any(isinstance(les.get(k), (dict, list)) and les.get(k) for k in
                   ("cloze", "pretest", "predict", "prereq", "recall", "transfer", "remember", "board", "fading", "rung", "visual"))
    if lesson.get("teach_back") and not has_check(lesson):
        primary = {"label": "Explain it back", "action": "teachback", "say": "Want to explain it back in your own words?"}
    elif has_check(lesson):
        primary = {"label": "Try the check", "action": "focus-check", "say": "Try the check when you are ready."}
    elif isinstance(quiz, dict) and quiz:
        primary = {"label": "Try the quick check", "action": "focus-quiz", "say": "Try the quick check when you are ready."}
    elif lesson.get("teach_back"):
        primary = {"label": "Explain it back", "action": "teachback", "say": "Want to explain it back in your own words?"}
    elif ptr.get("next_title"):
        primary = {
            "label": "Continue: " + ptr["next_title"],
            "action": "path-next",
            "title": ptr["next_title"],
            "prompt": ptr.get("next_prompt") or ptr.get("current_prompt") or "",
            "item_id": ptr.get("next_item_id") or "",
            "say": "Next: " + ptr["next_title"] + ".",
        }
    else:
        primary = {"label": "Try one new example", "action": "example", "say": "Want one new example?"}
    if primary.get("action") in ("teachback", "focus-check", "focus-quiz") and ptr.get("next_title"):
        secondary = {
            "label": "Continue: " + ptr["next_title"],
            "action": "path-next",
            "title": ptr["next_title"],
            "prompt": ptr.get("next_prompt") or ptr.get("current_prompt") or "",
            "item_id": ptr.get("next_item_id") or "",
        }
    return {"primary": primary, "secondary": secondary}


def build_snapshot(session_id: Optional[str] = None) -> Dict[str, Any]:
    """Assemble the deterministic companion card used by welcome and Today."""
    comp = load_companion()
    try:
        prefs = chat_learning.load_prefs()
    except Exception:
        prefs = {}
    if not isinstance(prefs, dict):
        prefs = {}
    try:
        profile = history_db.get_learner_profile() or {}
    except Exception:
        profile = {}
    name = _clean((profile or {}).get("name") if isinstance(profile, dict) else "", 60)
    try:
        summary = history_db.review_summary() or {}
    except Exception:
        summary = {}
    due_now = int(summary.get("due_now") or 0)
    due_reviews = int(summary.get("due_reviews") or 0)
    today = _today()
    checkin = comp.get("checkin") if isinstance(comp.get("checkin"), dict) else {}
    checkin_done = bool(checkin.get("day") == today and (checkin.get("energy") or checkin.get("minutes")))
    last_session = copy.deepcopy(comp.get("last_session") or {})
    # Backward-compatible fallback for learners who had activity before companion storage existed.
    if not last_session.get("session_id"):
        try:
            sessions = history_db.list_sessions(limit=8) or []
            for row in sessions:
                sid = str(row.get("id") or "")
                if not sid:
                    continue
                meta_row = history_db.get_session_meta(sid) or {}
                meta = meta_row.get("metadata") if isinstance(meta_row.get("metadata"), dict) else {}
                lp = _norm_path(meta.get("learning_path"))
                lc_state = meta.get("learning_chat") if isinstance(meta.get("learning_chat"), dict) else {}
                ticket = lc_state.get("exit_ticket") if isinstance(lc_state.get("exit_ticket"), dict) else None
                if lp or ticket:
                    ptr = _path_pointer(lp, session_id=sid) if lp else {}
                    lines = ticket.get("lines") if isinstance(ticket, dict) and isinstance(ticket.get("lines"), list) else []
                    last_session = _norm_last_session({
                        "session_id": sid,
                        "title": row.get("title") or "",
                        "topic": ptr.get("topic") or row.get("title") or "",
                        "can_now": lines[0] if len(lines) > 0 else "",
                        "still_shaky": lines[1] if len(lines) > 1 else "",
                        "next_time": lines[2] if len(lines) > 2 else "",
                        "next_title": ptr.get("next_title") or "",
                        "next_prompt": ptr.get("next_prompt") or "",
                        "next_item_id": ptr.get("next_item_id") or "",
                        "current_id": ptr.get("current_id") or "",
                        "current_title": ptr.get("current_title") or "",
                        "current_prompt": ptr.get("current_prompt") or "",
                        "path": ptr,
                        "updated_at": _clean(row.get("updated_at"), 40),
                    })
                    break
        except Exception:
            pass
    if session_id:
        try:
            meta_row = history_db.get_session_meta(session_id) or {}
            meta = meta_row.get("metadata") if isinstance(meta_row.get("metadata"), dict) else {}
            lp = _norm_path(meta.get("learning_path"))
            if lp:
                ptr = _path_pointer(lp, session_id=session_id)
                last_session["path"] = ptr
                last_session["session_id"] = session_id
                last_session["title"] = _clean(meta_row.get("title"), 120)
                last_session["topic"] = ptr.get("topic") or last_session.get("topic") or ""
                for key in ("next_title", "next_prompt", "next_item_id", "current_id", "current_title", "current_prompt"):
                    if ptr.get(key):
                        last_session[key] = ptr[key]
        except Exception:
            pass
    last_proof = _latest_proof(prefs)
    phrases = prefs.get("phrases") if isinstance(prefs.get("phrases"), list) else []
    proofs = prefs.get("proofs") if isinstance(prefs.get("proofs"), list) else []
    misconceptions = prefs.get("misconceptions") if isinstance(prefs.get("misconceptions"), list) else []
    shaky_notes = []
    for m in misconceptions:
        if not isinstance(m, dict) or m.get("resolved"):
            continue
        if m.get("wrong"):
            shaky_notes.append({"id": _clean(m.get("id"), 60), "wrong": _clean(m.get("wrong"), 160),
                                "right": _clean(m.get("right"), 160), "topic": _clean(m.get("topic"), 80)})
        if len(shaky_notes) >= 5:
            break
    proof_notes = []
    for p in reversed(proofs[-MAX_NOTES_ITEMS:]):
        if isinstance(p, dict) and (p.get("quote") or p.get("title")):
            proof_notes.append({
                "id": _clean(p.get("id"), 60),
                "topic": _clean(p.get("topic"), 100),
                "title": _clean(p.get("title"), 140),
                "quote": _first_sentence(p.get("quote") or "", 180),
                "date": _clean(p.get("date") or (str(p.get("at") or "")[:10]), 20),
            })
        if len(proof_notes) >= 8:
            break
    open_loops = [x for x in (comp.get("open_loops") or []) if isinstance(x, dict) and x.get("question")][-8:]
    assessments = [x for x in (comp.get("self_assessments") or []) if isinstance(x, dict)][-8:]
    memories = []
    try:
        memories = [m for m in (history_db.list_learner_memories(8) or []) if isinstance(m, dict)]
    except Exception:
        memories = []
    callbacks = [x for x in (comp.get("callbacks") or []) if isinstance(x, dict) and x.get("status") == "active"]
    due_callback = None
    muted = set(comp.get("muted_days") or [])
    seen_nudge = {x.get("key") for x in (comp.get("nudge_log") or []) if x.get("day") == today}
    for cb in callbacks:
        if today in muted:
            break
        due_day = cb.get("due_day") or ""
        if due_day and due_day > today:
            continue
        if cb.get("last_shown_day") == today or ("callback:" + str(cb.get("id") or "")) in seen_nudge:
            continue
        due_callback = {
            "id": cb.get("id") or "",
            "kind": "callback",
            "key": "callback:" + str(cb.get("id") or ""),
            "topic": cb.get("topic") or "",
            "title": cb.get("title") or "",
            "text": "You asked me to keep " + (cb.get("title") or cb.get("topic") or "this idea") + " warm. One 2-minute question?",
            "prompt": cb.get("prompt") or "",
            "item_id": cb.get("item_id") or "",
            "session_id": cb.get("session_id") or "",
        }
        break
    if due_callback is None and due_now > 0 and today not in muted and "review" not in seen_nudge:
        due_callback = {
            "id": "review",
            "kind": "review",
            "key": "review",
            "title": "Reviews",
            "text": str(due_now) + " idea" + ("" if due_now == 1 else "s") + " ready for a short refresh.",
        }
    if due_callback is None and last_session.get("session_id") and last_session.get("next_title") and today not in muted:
        key = "next:" + _clean(last_session.get("next_item_id") or last_session.get("next_title"), 80)
        if key not in seen_nudge:
            due_callback = {
                "id": "next",
                "kind": "next",
                "key": key,
                "topic": last_session.get("topic") or "",
                "title": last_session.get("next_title") or "",
                "text": "Next in " + (last_session.get("topic") or "your path") + ": " + last_session.get("next_title") + ".",
                "prompt": last_session.get("next_prompt") or "",
                "item_id": last_session.get("next_item_id") or "",
                "session_id": last_session.get("session_id") or "",
            }
    next_step = {}
    if last_session.get("next_title"):
        next_step = {
            "title": last_session.get("next_title") or "",
            "prompt": last_session.get("next_prompt") or "",
            "item_id": last_session.get("next_item_id") or "",
            "session_id": last_session.get("session_id") or "",
            "minutes": last_session.get("minutes") or 5,
        }
    empty = not last_session.get("session_id") and not proof_notes and due_now == 0 and not checkin_done
    has_history = bool(last_session.get("session_id") or comp.get("last_seen") or proof_notes or due_now > 0 or checkin_done)
    greeting = "Welcome back" if has_history else "Welcome"
    return {
        "ok": True,
        "enabled": bool(comp.get("enabled", True)),
        "name": name,
        "greeting": greeting,
        "empty": empty,
        "last_session": last_session,
        "next_step": next_step,
        "due": {"now": due_now, "reviews": due_reviews, "total": int(summary.get("total_items") or 0)},
        "checkin": {
            "day": today,
            "done": checkin_done,
            "energy": checkin.get("energy") or "",
            "minutes": int(checkin.get("minutes") or 0) if str(checkin.get("minutes") or "").isdigit() else 0,
            "intention": checkin.get("intention") or "",
        },
        "callback": due_callback,
        "last_proof": last_proof,
        "our_notes": {
            "phrases": [_clean(x, 160) for x in phrases[-MAX_NOTES_ITEMS:] if _clean(x, 160)][::-1],
            "proofs": proof_notes,
            "shaky": shaky_notes,
            "parked": open_loops,
            "self_assessments": assessments,
            "memories": memories,
            "next_time": last_session.get("next_time") or "",
            "bookmarks": list(comp.get("bookmarks") or [])[-8:],
        },
        "stats": {
            "events": len(comp.get("events") or []),
            "active_callbacks": len(callbacks),
            "open_loops": len(open_loops),
        },
    }


def _add_event(comp: Dict[str, Any], kind: str, ref: str = "", key: str = "") -> None:
    today = _today()
    clean_kind = _clean(kind, 40)
    if not clean_kind:
        return
    clean_key = _clean(key, 140) or (today + ":" + clean_kind + ":" + _clean(ref, 60))
    events = list(comp.get("events") or [])
    if any(e.get("key") == clean_key for e in events[-MAX_EVENTS:]):
        return
    events.append({"day": today, "key": clean_key, "kind": clean_kind, "ref": _clean(ref, 100)})
    comp["events"] = events[-MAX_EVENTS:]
    return comp


def _validate_sid(value: Any) -> str:
    sid = _clean(value, 80)
    if not sid or not re.fullmatch(r"[A-Za-z0-9_-]{4,80}", sid):
        raise ValueError("invalid session_id")
    return sid


def _public_comp(comp: Dict[str, Any]) -> Dict[str, Any]:
    snap = build_snapshot()
    return snap


def handle_action(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("payload must be an object")
    action = _clean(data.get("action"), 30).lower()
    if action not in VALID_ACTION:
        raise ValueError("unknown companion action")
    if action == "bookmark":
        sid = _validate_sid(data.get("session_id"))
        lines = data.get("lines") if isinstance(data.get("lines"), list) else None
        topic = _clean(data.get("topic"), 100)
        can_now = _clean(data.get("can_now") or (lines[0] if lines else ""), 220)
        still_shaky = _clean(data.get("still_shaky") or (lines[1] if lines else ""), 220)
        next_time = _clean(data.get("next_time") or (lines[2] if lines else ""), 220)
        line_list = [x for x in (can_now, still_shaky, next_time) if x]
        st = None
        ticket = None
        try:
            st = chat_learning.get_state(sid)
            if not isinstance(st, dict) or not st:
                st = {}
            ticket = {"title": "Where we landed", "lines": line_list, "saved": True, "at": _now_iso(),
                      "you_can_now": [can_now] if can_now else [],
                      "still_shaky": [still_shaky] if still_shaky else [],
                      "next_time": [next_time] if next_time else []}
            if line_list:
                st["exit_ticket"] = ticket
                if topic:
                    st["exit_topic"] = topic
                chat_learning.save_state(sid, st)
        except Exception:
            pass
        comp = record_bookmark(sid, state=st, lines=line_list, ticket=ticket)
        return {"ok": True, "companion": build_snapshot(sid), "ticket": ticket}
    if action == "checkin":
        energy = str(data.get("energy") or "").strip().lower()
        if energy not in VALID_ENERGY:
            raise ValueError("energy must be fumes, steady, sharp or empty")
        raw_minutes = data.get("minutes")
        try:
            minutes = int(raw_minutes) if raw_minutes not in (None, "") else 0
        except (TypeError, ValueError):
            raise ValueError("minutes must be a number")
        if minutes < 0 or minutes > 180:
            raise ValueError("minutes must be between 0 and 180")
        intention = _clean(data.get("intention"), 140)
        payload = {"day": _today(), "energy": energy, "minutes": minutes, "intention": intention, "at": _now_iso()}
        comp = save_companion(lambda c: {**c, "checkin": _norm_checkin(payload)})
        # Keep the current session's in-chat pacing in sync when the learner is in a chat.
        sid_raw = data.get("session_id")
        if sid_raw:
            try:
                sid = _validate_sid(sid_raw)
                st = chat_learning.get_state(sid)
                st["energy"] = energy
                chat_learning.save_state(sid, st)
            except Exception:
                pass
        save_companion(lambda c: ({**_add_event(c, "checkin_done", payload["day"], payload["day"] + ":checkin_done")}))
        return {"ok": True, "companion": build_snapshot(data.get("session_id")), "checkin": _norm_checkin(payload)}
    if action == "self_assess":
        status = str(data.get("status") or "").strip().lower()
        if status not in VALID_SELF:
            raise ValueError("status must be solid, not_yet or unsure")
        sid = _clean(data.get("session_id"), 80)
        item_id = _clean(data.get("item_id") or data.get("message_id"), 60)
        topic = _clean(data.get("topic"), 100)
        title = _clean(data.get("title"), 140)
        quote = _clean(data.get("quote"), 220)
        row = {"session_id": sid, "message_id": str(data.get("message_id") or "")[:40],
               "item_id": item_id, "topic": topic, "title": title, "status": status,
               "quote": quote, "at": _now_iso()}
        comp = save_companion(lambda c: {**c, "self_assessments":
                                         (list(c.get("self_assessments") or []) + [row])[-MAX_SELF_ASSESSMENTS:]})
        if sid:
            try:
                st = chat_learning.get_state(sid)
                st["self_assessment"] = {"status": status, "item_id": item_id, "topic": topic,
                                         "title": title, "message_id": str(data.get("message_id") or ""),
                                         "at": row["at"]}
                chat_learning.save_state(sid, st)
            except Exception:
                pass
        if status in ("not_yet", "unsure") and (title or topic):
            cb = _norm_callback({"id": "cb-" + _clean((topic or title or "idea").lower().replace(" ", "-"), 30),
                                 "topic": topic, "title": title or topic,
                                 "prompt": "Revisit " + (title or topic) + " with one fresh example and a quick check.",
                                 "due_day": _today(), "status": "active", "created_at": _now_iso()})
            if cb:
                save_companion(lambda c: {**c, "callbacks":
                                          (list(c.get("callbacks") or []) + [cb])[-MAX_CALLBACKS:]})
        save_companion(lambda c: _add_event(c, "self_" + status, sid or item_id))
        return {"ok": True, "companion": build_snapshot(sid), "self_assessment": row}
    if action == "callback":
        row = _norm_callback({"id": data.get("id"), "topic": data.get("topic"), "title": data.get("title"),
                              "prompt": data.get("prompt"), "item_id": data.get("item_id"),
                              "session_id": data.get("session_id"), "due_day": data.get("due_day"),
                              "status": "active", "created_at": _now_iso()})
        if row is None:
            raise ValueError("topic or title is required")
        def _upd_cb(c: Dict[str, Any]) -> Dict[str, Any]:
            items = [x for x in (c.get("callbacks") or []) if x.get("id") != row["id"]] + [row]
            c["callbacks"] = items[-MAX_CALLBACKS:]
            return _add_event(c, "callback_set", row["id"])
        save_companion(_upd_cb)
        return {"ok": True, "companion": build_snapshot(), "callback": row}
    if action == "callback_action":
        cid = _clean(data.get("id"), 60)
        if not cid:
            raise ValueError("id is required")
        op = str(data.get("op") or data.get("sub_action") or data.get("choice") or "dismiss").strip().lower()
        if op not in ("done", "dismiss", "snooze", "show"):
            raise ValueError("op must be done, dismiss, snooze or show")
        today = _today()
        def _upd_ca(c: Dict[str, Any]) -> Dict[str, Any]:
            callbacks = list(c.get("callbacks") or [])
            out = []
            for item in callbacks:
                if item.get("id") != cid:
                    out.append(item)
                    continue
                item = dict(item)
                if op == "done":
                    item["status"] = "done"
                elif op == "dismiss":
                    item["status"] = "dismissed"
                elif op == "show":
                    item["last_shown_day"] = today
                    c["nudge_log"] = (list(c.get("nudge_log") or []) + [{"day": today, "key": "callback:" + cid}])[-MAX_NUDGE_LOG:]
                else:
                    # Snooze until tomorrow by moving due_day forward one local day.
                    item["due_day"] = _next_day(today)
                    item["last_shown_day"] = ""
                if item.get("status") == "active":
                    out.append(item)
            c["callbacks"] = out[-MAX_CALLBACKS:]
            return _add_event(c, "callback_" + op, cid)
        save_companion(_upd_ca)
        return {"ok": True, "companion": build_snapshot()}
    if action == "park":
        question = _clean(data.get("question"), 300)
        if not question:
            raise ValueError("question is required")
        sid = _clean(data.get("session_id"), 80)
        source = _clean(data.get("source"), 40) or "chat"
        row = {"id": _clean(data.get("id"), 60) or ("loop-" + str(int(datetime.now().timestamp() * 1000))),
               "question": question, "source": source, "session_id": sid, "at": _now_iso()}
        def _upd_park(c: Dict[str, Any]) -> Dict[str, Any]:
            loops = [x for x in (c.get("open_loops") or []) if x.get("question") != question] + [row]
            c["open_loops"] = loops[-MAX_OPEN_LOOPS:]
            return c
        save_companion(_upd_park)
        return {"ok": True, "companion": build_snapshot(sid), "item": row}
    if action == "park_action":
        pid = _clean(data.get("id"), 60)
        if not pid:
            raise ValueError("id is required")
        op = str(data.get("op") or data.get("sub_action") or data.get("park_action") or "done").strip().lower()
        if op not in ("done", "dismiss", "keep"):
            raise ValueError("op must be done, dismiss or keep")
        def _upd_pa(c: Dict[str, Any]) -> Dict[str, Any]:
            if op == "keep":
                return c
            c["open_loops"] = [x for x in (c.get("open_loops") or []) if x.get("id") != pid]
            return _add_event(c, "loop_" + op, pid)
        save_companion(_upd_pa)
        return {"ok": True, "companion": build_snapshot()}
    if action == "event":
        kind = _clean(data.get("kind"), 40)
        if not kind:
            raise ValueError("kind is required")
        ref = _clean(data.get("ref"), 100)
        key = _clean(data.get("key"), 140)
        save_companion(lambda c: _add_event(c, kind, ref, key))
        if kind in ("nudge_dismissed", "nudge_acted"):
            save_companion(lambda c: {**c, "muted_days": list(c.get("muted_days") or []) + ([_today()] if kind == "nudge_dismissed" else [])})
        return {"ok": True, "companion": build_snapshot()}
    if action == "nudge_seen":
        key = _clean(data.get("key"), 140)
        if not key:
            raise ValueError("key is required")
        today = _today()
        def _upd_ns(c: Dict[str, Any]) -> Dict[str, Any]:
            log = list(c.get("nudge_log") or [])
            if not any(x.get("day") == today and x.get("key") == key for x in log):
                log.append({"day": today, "key": key})
            c["nudge_log"] = log[-MAX_NUDGE_LOG:]
            return c
        save_companion(_upd_ns)
        return {"ok": True, "companion": build_snapshot()}
    if action == "forget":
        kind = str(data.get("kind") or "").strip().lower()
        ident = _clean(data.get("id") or data.get("text"), 160)
        if kind not in ("phrase", "proof", "shaky", "parked", "bookmark", "callback"):
            raise ValueError("kind must be phrase, proof, shaky, parked, bookmark or callback")
        def _upd_f(c: Dict[str, Any]) -> Dict[str, Any]:
            if kind == "parked":
                c["open_loops"] = [x for x in (c.get("open_loops") or []) if x.get("id") != ident and x.get("question") != ident]
            elif kind == "bookmark":
                c["bookmarks"] = [x for x in (c.get("bookmarks") or []) if x.get("session_id") != ident]
            elif kind == "callback":
                c["callbacks"] = [x for x in (c.get("callbacks") or []) if x.get("id") != ident]
            else:
                c["_forget"] = {"kind": kind, "id": ident}
            return c
        save_companion(_upd_f)
        if kind in ("phrase", "proof", "shaky"):
            def _upd_prefs(cur: Any) -> Dict[str, Any]:
                p = dict(cur) if isinstance(cur, dict) else {}
                if kind == "phrase":
                    p["phrases"] = [x for x in (p.get("phrases") or []) if str(x) != ident and str(x).casefold() != ident.casefold()]
                elif kind == "proof":
                    p["proofs"] = [x for x in (p.get("proofs") or []) if not (isinstance(x, dict) and (str(x.get("id") or "") == ident or str(x.get("quote") or "") == ident))]
                    p["passport"] = [x for x in (p.get("passport") or []) if not (isinstance(x, dict) and str(x.get("quote") or "") == ident)]
                elif kind == "shaky":
                    p["misconceptions"] = [x for x in (p.get("misconceptions") or []) if not (isinstance(x, dict) and (str(x.get("id") or "") == ident or str(x.get("wrong") or "") == ident))]
                p["companion"] = normalize_companion(p.get("companion"))
                return p
            try:
                chat_learning.save_prefs(_upd_prefs)
            except Exception:
                pass
        # Remove helper key that normalize_companion does not persist anyway.
        save_companion(lambda c: {k: v for k, v in c.items() if k != "_forget"})
        return {"ok": True, "companion": build_snapshot()}
    if action == "remember":
        text = _clean(data.get("text"), 300)
        if not text:
            raise ValueError("text is required")
        try:
            history_db.add_learner_memory(text, kind=_clean(data.get("kind"), 30) or "note")
        except Exception:
            pass
        save_companion(lambda c: _add_event(c, "remember", text[:80]))
        return {"ok": True, "companion": build_snapshot()}
    raise ValueError("unknown companion action")


def _next_day(day: str) -> str:
    try:
        d = date.fromisoformat(day)
        from datetime import timedelta
        return (d + timedelta(days=1)).isoformat()
    except Exception:
        return _today()
