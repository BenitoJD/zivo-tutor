#!/usr/bin/env python3
"""Learning-only chat HTTP routes (auto-discovered by feature_routes.py).

Routes:
    GET  /api/learning/state?session_id=
    GET  /api/learning/prefs
    GET  /api/learning/code_languages
    GET  /api/learning/spine?session_id=
    GET  /api/learning/proofs
    GET  /api/learning/lesson?question=&mode=&topic=
    POST /api/learning/lesson
    POST /api/learning/action

All state lives in chat_sessions.metadata.learning_chat and
learner_profile.prefs.learning via chat_learning helpers. Every action returns a
JSON dict starting with ok true or a structured error. LLM coach calls are
optional: any Pi failure degrades to deterministic local feedback.
"""
from __future__ import annotations

import base64
import copy
import json
import os
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import chat_learning
import code_languages
import companion
import history_db
import keep_learning
import tutor_harness

DEFAULT_MODES = ("explain", "lesson", "coach", "quiz", "homework", "socratic", "feynman", "exam", "spec")
_TEACHBACK_KINDS = ("teachback", "feynman", "defend", "viva", "flaw", "mark")
_ENERGY_VALUES = ("", "fumes", "steady", "sharp")
_ROUGH_CHOICES = ("breathe", "hint", "easier")
_PARK_ACTIONS = ("done", "dismiss", "answer")
_VISUAL_KINDS = ("whatif", "predict", "scrub", "lab")
_PRETEST_KINDS = ("pretest", "predict", "prereq")
_CAPTURE_KINDS = ("snap", "figure", "page", "ink", "syllabus", "past_paper", "lecture", "label")
_ALLOWED_PREFS = (
    "straight_talk", "focus_lane", "thread_torch",
    "fair_check", "switch_path", "kids_mode", "call_mode", "whisper_mode",
    "heard_confirm", "think_aloud", "autopilot", "spec", "monday", "tts_lang", "code",
)
_BOOL_PREFS = (
    "straight_talk", "focus_lane", "thread_torch", "fair_check", "switch_path",
    "kids_mode", "call_mode", "whisper_mode", "heard_confirm", "think_aloud",
)
_STR_PREFS = ("tts_lang",)
_DICT_PREFS = ("autopilot", "spec", "monday", "code")
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
_MID_RE = re.compile(r"^[A-Za-z0-9_:.\-]{1,80}$")

_DEFAULT_PREFS = {
    "straight_talk": False,
    "focus_lane": False,
    "thread_torch": False,
    "fair_check": False,
    "switch_path": False,
    "kids_mode": False,
    "call_mode": False,
    "whisper_mode": False,
    "heard_confirm": False,
    "think_aloud": False,
    "autopilot": {"enabled": True, "stats": {}},
    "spec": {},
    "monday": {"enabled": False, "weekday": 0, "hour": 18},
    "tts_lang": "",
    "proofs": [],
    "passport": [],
    "phrases": [],
    "misconceptions": [],
    "courses": [],
    "classes": [],
    "swap_invites": [],
    "recent_postcards": [],
    "postcards": [],
    "code": {"v": 1, "lang": "", "level": "core", "asked_at": "", "demand": {}},
    "verify_drill": {"items": {}, "reported": [], "updated_at": ""},
}


# ---------------------------------------------------------------------------
# Small validation and formatting helpers
# ---------------------------------------------------------------------------
def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        raw = getattr(handler, "path", "") or ""
        return parse_qs(urlparse(raw).query, keep_blank_values=True)
    except Exception:
        return {}


def _first(q: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    if not vals:
        return default
    return str(vals[0]).strip()


def _clean_text(value: Any, limit: int = 400, fallback: str = "") -> str:
    if value is None:
        return fallback
    if not isinstance(value, str):
        value = str(value)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", " ", value)
    s = re.sub(r"\s+", " ", s).strip()
    for bad in (chr(0x2014), chr(0x2013), chr(0x2015), chr(0x2012)):
        s = s.replace(bad, "-")
    if len(s) > limit:
        s = s[:limit].rstrip()
    return s


def _need_text(data: Dict[str, Any], key: str, label: Optional[str] = None, limit: int = 400) -> str:
    val = data.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError("%s is required" % (label or key))
    return _clean_text(val, limit)


def _opt_text(data: Dict[str, Any], key: str, limit: int = 400, default: str = "") -> str:
    if key not in data or data.get(key) is None:
        return default
    val = data.get(key)
    if not isinstance(val, str):
        raise ValueError("%s must be a string" % key)
    return _clean_text(val, limit, default)


def _validate_sid(raw: Any, required: bool = True) -> Optional[str]:
    if raw is None or raw == "":
        if required:
            raise ValueError("session_id is required")
        return None
    if not isinstance(raw, str):
        raise ValueError("invalid session_id")
    val = raw.strip()
    if not _SID_RE.fullmatch(val):
        raise ValueError("invalid session_id")
    return val


def _opt_mid(data: Dict[str, Any]) -> Optional[str]:
    raw = data.get("message_id")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError("message_id must be a string or positive integer")
    if isinstance(raw, int):
        if raw <= 0:
            raise ValueError("message_id must be positive")
        return str(raw)
    if isinstance(raw, str):
        val = raw.strip()
        if not _MID_RE.fullmatch(val):
            raise ValueError("invalid message_id")
        return val
    raise ValueError("message_id must be a string or positive integer")


def _int_field(data: Dict[str, Any], key: str, *, default: Optional[int] = None,
                lo: Optional[int] = None, hi: Optional[int] = None) -> int:
    if key not in data or data.get(key) is None:
        if default is not None:
            return default
        raise ValueError("%s is required" % key)
    raw = data.get(key)
    if isinstance(raw, bool):
        raise ValueError("%s must be an integer" % key)
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float) and raw.is_integer():
        val = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r"-?\d{1,9}", raw.strip()):
        val = int(raw.strip())
    else:
        raise ValueError("%s must be an integer" % key)
    if lo is not None and val < lo:
        raise ValueError("%s must be at least %d" % (key, lo))
    if hi is not None and val > hi:
        raise ValueError("%s must be at most %d" % (key, hi))
    return val


def _number_field(data: Dict[str, Any], key: str, *, lo: Optional[float] = None,
                  hi: Optional[float] = None, label: Optional[str] = None) -> float:
    if key not in data or data.get(key) is None:
        raise ValueError("%s is required" % (label or key))
    raw = data.get(key)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("%s must be a number" % (label or key))
    val = float(raw)
    if val != val or val in (float("inf"), float("-inf")):
        raise ValueError("%s must be a finite number" % (label or key))
    if lo is not None and val < lo:
        raise ValueError("%s must be at least %s" % (label or key, lo))
    if hi is not None and val > hi:
        raise ValueError("%s must be at most %s" % (label or key, hi))
    return val


def _str_list(value: Any, key: str, *, required: bool = False, max_items: int = 20,
              limit: int = 300) -> List[str]:
    if value is None:
        if required:
            raise ValueError("%s is required" % key)
        return []
    if not isinstance(value, list):
        raise ValueError("%s must be a list of strings" % key)
    out: List[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("%s must be a list of strings" % key)
        cleaned = _clean_text(item, limit)
        if cleaned:
            out.append(cleaned)
    if required and not out:
        raise ValueError("%s must be a non-empty list of strings" % key)
    return out[:max_items]


def _coerce_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "yes", "1", "ok", "correct", "resolved"):
            return True
        if s in ("false", "no", "0", "wrong", "incorrect", "active"):
            return False
    return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_iso() -> str:
    return date.today().isoformat()


def _new_id(prefix: str, existing: List[str]) -> str:
    used = set(str(x) for x in existing)
    n = 1
    while ("%s%d" % (prefix, n)) in used:
        n += 1
    return "%s%d" % (prefix, n)


def _tokens(text: Any) -> List[str]:
    s = _clean_text(text, 8000).lower()
    return re.findall(r"[a-z0-9]+", s)


def _token_set(text: Any) -> set:
    return set(t for t in _tokens(text) if len(t) > 1)


def _safe_call(fn: Any, default: Any = None, *args: Any, **kwargs: Any) -> Any:
    try:
        if not callable(fn):
            return default
        return fn(*args, **kwargs)
    except Exception:
        return default


def _json_safe_parse(raw: Any, fallback: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, str) or not raw.strip():
        return dict(fallback)
    try:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return dict(fallback)
        parsed = json.loads(raw[start:end + 1])
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return dict(fallback)


# ---------------------------------------------------------------------------
# chat_learning access helpers (all guarded so Pi or DB failure never crashes)
# ---------------------------------------------------------------------------
def _modes() -> Tuple[str, ...]:
    m = getattr(chat_learning, "MODES", None)
    if isinstance(m, (list, tuple)) and m:
        return tuple(str(x) for x in m)
    return DEFAULT_MODES


def _empty_state_local() -> Dict[str, Any]:
    return {
        "mode": "explain",
        "three_things": [],
        "parked": [],
        "energy": "",
        "exit_ticket": None,
        "hints": {},
        "lessons": {},
        "recall": None,
        "block": {},
        "rough_patch": None,
        "margins": [],
        "tricky_words": [],
        "teachbacks": [],
        "viva": {},
        "board": {},
        "rung": {},
        "mnemonics": [],
        "watch": [],
        "monday": {},
        "pretests": {},
        "stats": {},
        "context_used": [],
        "context_by_message": {},
        "rough_log": [],
        "stuck": 0,
    }


def _empty_state() -> Dict[str, Any]:
    out = _safe_call(getattr(chat_learning, "empty_state", None), None)
    if isinstance(out, dict):
        return out
    return _empty_state_local()


def _normalize_state(state: Any) -> Dict[str, Any]:
    if not isinstance(state, dict):
        state = {}
    out = _safe_call(getattr(chat_learning, "normalize_state", None), None, state)
    if isinstance(out, dict):
        return out
    return state


def _load_state(sid: Optional[str]) -> Dict[str, Any]:
    if sid:
        try:
            st = chat_learning.get_state(sid)
            if isinstance(st, dict):
                return _normalize_state(st)
        except Exception:
            pass
    return _normalize_state(_empty_state())


def _save_state(sid: Optional[str], state: Dict[str, Any]) -> Dict[str, Any]:
    st = _normalize_state(state)
    if sid:
        try:
            chat_learning.save_state(sid, st)
        except Exception:
            pass
    return st


def _default_prefs() -> Dict[str, Any]:
    return copy.deepcopy(_DEFAULT_PREFS)


def _norm_prefs(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    out = _safe_call(getattr(chat_learning, "normalize_prefs", None), None, raw)
    if isinstance(out, dict):
        return out
    merged = _default_prefs()
    merged.update(raw)
    return merged


def _load_prefs() -> Dict[str, Any]:
    try:
        p = chat_learning.load_prefs()
        if isinstance(p, dict):
            return _norm_prefs(p)
    except Exception:
        pass
    return _norm_prefs({})


def _mutate_prefs(mutator: Any) -> Dict[str, Any]:
    try:
        def wrapped(cur: Any) -> Dict[str, Any]:
            if not isinstance(cur, dict):
                cur = _default_prefs()
            cur = dict(cur)
            out = mutator(cur)
            return out if isinstance(out, dict) else cur

        saved = chat_learning.save_prefs(wrapped)
        if isinstance(saved, dict) and saved:
            return _norm_prefs(saved)
        return _load_prefs()
    except Exception:
        pass
    try:
        cur = _load_prefs()
        out = mutator(dict(cur))
        if isinstance(out, dict):
            return _norm_prefs(out)
    except Exception:
        pass
    return _load_prefs()


def _public_state(state: Dict[str, Any], prefs: Dict[str, Any], sid: str,
                  path: Optional[Dict[str, Any]] = None,
                  mastery: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    try:
        pub = chat_learning.state_public(state, prefs, sid, path=path, mastery=mastery)
        if isinstance(pub, dict):
            return pub
    except Exception:
        pass
    return {}


def _session_path(sid: Optional[str]) -> Optional[Dict[str, Any]]:
    if not sid:
        return None
    try:
        meta = history_db.get_session_meta(sid)
    except Exception:
        return None
    if isinstance(meta, dict):
        md = meta.get("metadata")
        if isinstance(md, dict):
            lp = md.get("learning_path")
            if isinstance(lp, dict):
                return lp
    return None


def _record_teachback_path(sid: Optional[str], topic: str, text: str) -> Optional[Dict[str, Any]]:
    """Advance the active roadmap when a teach-back/explanation passes."""
    if not sid:
        return None
    cur_path = keep_learning.normalize_path(_session_path(sid))
    if cur_path is None:
        return None
    updated = keep_learning.record_assessment(
        cur_path, correct=True, text=text or topic, topic_hint=topic or "",
    )
    if not updated:
        return None
    try:
        history_db.update_session_meta(sid, {"learning_path": updated})
    except Exception:
        pass
    try:
        import tutor_app
        with tutor_app.SESS_LOCK:
            live = tutor_app.sessions.get(tutor_app._tkey(sid))
            if live is not None:
                live["learning_path"] = updated
    except Exception:
        pass
    try:
        companion.sync_last_session(sid, path=updated)
    except Exception:
        pass
    return updated


def _mastery() -> Optional[Dict[str, Any]]:
    try:
        m = history_db.mastery()
        if isinstance(m, dict):
            return m
    except Exception:
        pass
    return None


def _lesson_for(state: Dict[str, Any], message_id: Optional[str] = None,
                explicit: Any = None) -> Dict[str, Any]:
    if explicit is not None and not isinstance(explicit, dict):
        raise ValueError("lesson must be an object")
    lessons = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    if message_id is not None:
        item = lessons.get(str(message_id))
        if isinstance(item, dict):
            return item
    if isinstance(explicit, dict):
        return explicit
    for item in reversed(list(lessons.values())):
        if isinstance(item, dict):
            return item
    return {}


def _proofs_and_passport(prefs: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    proofs = prefs.get("proofs") if isinstance(prefs.get("proofs"), list) else []
    proofs = [p for p in proofs if isinstance(p, dict)]
    existing = prefs.get("passport")
    if isinstance(existing, list) and existing:
        passport = [p for p in existing if isinstance(p, dict)]
    else:
        passport = []
        for p in proofs:
            passport.append({
                "topic": str(p.get("topic") or ""),
                "date": str(p.get("date") or p.get("at") or ""),
                "quote": str(p.get("quote") or ""),
            })
    return proofs, passport


def _add_proof(topic: str, title: str, quote: str, *,
               verified: bool = False, trust_tier: str = "self_report",
               origin: str = "legacy", rubric_source: str = "") -> Tuple[Dict[str, Any], bool, Dict[str, Any]]:
    topic_c = _clean_text(topic, 100) or "General"
    title_c = _clean_text(title, 140) or topic_c
    quote_c = _clean_text(quote, 300)
    tier = str(trust_tier or "self_report").strip().lower()
    if tier not in ("self_report", "client_reported", "heuristic_fallback", "server_graded", "signed"):
        tier = "self_report"
    box: Dict[str, Any] = {"proof": None, "awarded": False}

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        proofs = cur.get("proofs")
        if not isinstance(proofs, list):
            proofs = []
        for p in proofs:
            if not isinstance(p, dict):
                continue
            p_topic = str(p.get("topic") or "").strip().lower()
            p_title = str(p.get("title") or p.get("item") or "").strip().lower()
            if p_topic == topic_c.lower() and p_title == title_c.lower():
                box["proof"] = p
                return cur
        ids = [str(x.get("id") or "") for x in proofs if isinstance(x, dict)]
        proof = {
            "id": _new_id("proof", ids),
            "topic": topic_c,
            "title": title_c,
            "quote": quote_c,
            "date": _today_iso(),
            "at": _now_iso(),
            "verified": bool(verified),
            "trust_tier": tier,
            "origin": _clean_text(origin, 40) or "legacy",
        }
        if rubric_source:
            proof["rubric_source"] = _clean_text(rubric_source, 24)
        proofs = list(proofs) + [proof]
        cur["proofs"] = proofs[-100:]
        box["proof"] = proof
        box["awarded"] = True
        return cur

    new_prefs = _mutate_prefs(mutate)
    return box["proof"], bool(box["awarded"]), new_prefs


def _add_phrase(text: str) -> Dict[str, Any]:
    cleaned = _clean_text(text, 240)
    if not cleaned:
        return _load_prefs()

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        phrases = cur.get("phrases")
        if not isinstance(phrases, list):
            phrases = []
        existing = set()
        for p in phrases:
            if isinstance(p, str):
                existing.add(p.strip().lower())
            elif isinstance(p, dict):
                existing.add(str(p.get("text") or "").strip().lower())
        if cleaned.lower() not in existing:
            phrases = list(phrases) + [cleaned]
        cur["phrases"] = phrases[-30:]
        return cur

    return _mutate_prefs(mutate)


def _llm(prompt: Any) -> Optional[str]:
    """Run the isolated learning coach; never raises and returns None on failure."""
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        setter = getattr(tutor_harness, "set_learning_coach_system_prompt", None)
        if callable(setter):
            try:
                setter(getattr(chat_learning, "LEARNING_COACH_SYSTEM", ""))
            except Exception:
                pass
        runner = getattr(tutor_harness, "run_learning_coach", None)
        if not callable(runner):
            return None
        res = runner(prompt)
        if isinstance(res, str):
            return res if res.strip() else None
        if isinstance(res, dict):
            text = res.get("text")
            if not isinstance(text, str):
                text = res.get("reply")
            if isinstance(text, str) and text.strip():
                return text
        return None
    except Exception:
        return None


def _fallback_coach_prompt(kind: str, payload: Any) -> str:
    try:
        body = json.dumps(payload, ensure_ascii=False, default=str)
    except Exception:
        body = str(payload)
    return (
        "You are Zivo's learning coach. Task kind: %s. Reply with ONE strict JSON object using "
        "double quotes, no markdown fences and no dashes in prose. Input: %s" % (kind, body[:5000])
    )


def _coach_llm(kind: str, payload: Dict[str, Any],
               fallback: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    prompt = None
    try:
        prompt = chat_learning.coach_prompt(kind, payload)
    except Exception:
        prompt = None
    if not isinstance(prompt, str) or not prompt.strip():
        prompt = _fallback_coach_prompt(kind, payload)
    raw = _llm(prompt)
    if not raw:
        return copy.deepcopy(fallback), True
    sentinel = {"__zl_fallback_sentinel__": True}
    try:
        parsed = chat_learning.parse_coach_json(raw, sentinel)
    except Exception:
        parsed = _json_safe_parse(raw, sentinel)
    if not isinstance(parsed, dict) or parsed.get("__zl_fallback_sentinel__") or not parsed:
        return copy.deepcopy(fallback), True
    return parsed, False


# ---------------------------------------------------------------------------
# Deterministic fallback engines
# ---------------------------------------------------------------------------
def _local_coverage(text: str, key_points: List[str]) -> Dict[str, Any]:
    toks = _token_set(text)
    lowered = _clean_text(text, 8000).lower()
    covered: List[str] = []
    missed: List[str] = []
    for kp in key_points:
        k = _clean_text(kp, 200)
        if not k:
            continue
        kt = _token_set(k)
        if (kt and len(kt & toks) >= max(1, (len(kt) + 1) // 2)) or (len(k) > 3 and k.lower() in lowered):
            covered.append(k)
        else:
            missed.append(k)
    total = len(covered) + len(missed)
    words = len(re.findall(r"[A-Za-z0-9']+", _clean_text(text, 8000)))
    if total:
        score = int(round(100.0 * len(covered) / total))
    elif words >= 12:
        score = 55
    elif words:
        score = 30
    else:
        score = 0
    return {"score": score, "covered": covered, "missed": missed, "words": words}


def _safe_grade_teachback(text: str, key_points: List[str], kind: str) -> Dict[str, Any]:
    res = _safe_call(getattr(chat_learning, "grade_teachback_local", None), None,
                     text, key_points, kind=kind)
    if isinstance(res, dict) and isinstance(res.get("score"), (int, float)):
        out = dict(res)
        out["covered"] = [str(x) for x in (res.get("covered") or []) if str(x).strip()]
        out["missed"] = [str(x) for x in (res.get("missed") or []) if str(x).strip()]
        out["score"] = max(0, min(100, int(round(float(res.get("score") or 0)))))
        return out
    return _local_coverage(text, key_points)


def _safe_grade_short(answer: str, expected: str, accept: Any = None) -> Dict[str, Any]:
    acc = accept if isinstance(accept, list) else None
    res = _safe_call(getattr(chat_learning, "grade_short", None), None, answer, expected, acc)
    if isinstance(res, dict):
        out = {
            "correct": bool(res.get("correct")),
            "expected": _clean_text(res.get("expected") if res.get("expected") is not None else expected, 240),
            "feedback": _clean_text(res.get("feedback") or "", 300),
        }
        if not out["feedback"]:
            out["feedback"] = "That matches the expected idea." if out["correct"] else "Compare with the expected idea: " + out["expected"]
        return out
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()
    a = norm(answer)
    candidates = [expected] + list(acc or [])
    correct = False
    for c in candidates:
        nc = norm(c)
        if nc and (a == nc or (len(nc) > 3 and nc in a)):
            correct = True
            break
    return {
        "correct": correct,
        "expected": _clean_text(expected, 240) or str(accept[0] if accept else ""),
        "feedback": "That matches the expected idea." if correct else "Compare with the expected idea: " + _clean_text(expected, 200),
    }


def _safe_grade_cloze(answer: str, cloze: Dict[str, Any]) -> Dict[str, Any]:
    res = _safe_call(getattr(chat_learning, "grade_cloze", None), None, answer, cloze)
    if isinstance(res, dict):
        return {
            "correct": bool(res.get("correct")),
            "expected": _clean_text(res.get("expected") if res.get("expected") is not None else cloze.get("answer"), 240),
            "feedback": _clean_text(res.get("feedback") or "", 300) or (
                "That fills the blank correctly." if res.get("correct") else "Not quite. Try another word or phrase."
            ),
        }
    expected = _clean_text(cloze.get("answer") or "", 240)
    accept = cloze.get("accept") if isinstance(cloze.get("accept"), list) else []
    g = _safe_grade_short(answer, expected, accept)
    return {"correct": g["correct"], "expected": expected, "feedback": g["feedback"]}


def _key_points_for(kind: str, lesson: Dict[str, Any], payload: Dict[str, Any]) -> List[str]:
    explicit = payload.get("key_points")
    if isinstance(explicit, list):
        pts = [p for p in (_clean_text(x, 200) for x in explicit if isinstance(x, str)) if p]
        if pts:
            return pts[:8]
    if kind == "teachback":
        tb = lesson.get("teach_back") if isinstance(lesson.get("teach_back"), dict) else {}
        pts = tb.get("key_points") if isinstance(tb.get("key_points"), list) else []
        if pts:
            return [str(p) for p in pts if str(p).strip()][:8]
    if kind == "defend":
        d = lesson.get("defend") if isinstance(lesson.get("defend"), dict) else {}
        ideal = _clean_text(d.get("ideal") or "", 400)
        if ideal:
            return [ideal]
        ch = _clean_text(d.get("challenge") or "", 200)
        if ch:
            return [ch]
    if kind == "feynman":
        tb = lesson.get("teach_back") if isinstance(lesson.get("teach_back"), dict) else {}
        pts = tb.get("key_points") if isinstance(tb.get("key_points"), list) else []
        if pts:
            return [str(p) for p in pts if str(p).strip()][:8]
    if kind == "viva":
        v = lesson.get("viva") if isinstance(lesson.get("viva"), dict) else {}
        pts = []
        if v.get("topic"):
            pts.append(_clean_text(v.get("topic"), 200))
        for opener in (v.get("openers") or []) if isinstance(v.get("openers"), list) else []:
            if isinstance(opener, str) and opener.strip():
                pts.append(_clean_text(opener, 200))
        if pts:
            return pts[:8]
    if kind == "mark":
        m = lesson.get("mark") if isinstance(lesson.get("mark"), dict) else {}
        pts = m.get("criteria") if isinstance(m.get("criteria"), list) else []
        if pts:
            return [str(p) for p in pts if str(p).strip()][:10]
    obj = _clean_text(lesson.get("objective") or payload.get("objective") or "", 200)
    return [obj] if obj else []


def _base_teachback_local(kind: str, local: Dict[str, Any], key_points: List[str],
                          lesson: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    score = max(0, min(100, int(local.get("score") or 0)))
    covered = [str(x) for x in (local.get("covered") or []) if str(x).strip()]
    missed = [str(x) for x in (local.get("missed") or []) if str(x).strip()]
    missed_lower = set(m.lower() for m in missed)
    rows = []
    for kp in key_points:
        ok = kp.lower() not in missed_lower
        rows.append({"label": kp, "ok": ok, "note": "You covered this." if ok else "Not mentioned yet."})
    if score >= 75:
        verdict = "solid"
    elif score >= 45:
        verdict = "getting there"
    else:
        verdict = "needs another pass"
    gap = missed[0] if missed else ""
    objective = _clean_text(lesson.get("objective") or "", 200)
    topic = _lesson_topic(lesson, payload)
    d = lesson.get("defend") if isinstance(lesson.get("defend"), dict) else {}
    model = _clean_text(d.get("ideal") or "", 400) if kind == "defend" else ""
    strengths = ["You explained " + covered[0]] if covered else []
    if not gap and objective:
        next_text = "Try it on a fresh example."
    elif gap:
        next_text = "Add " + gap + " in one clear sentence."
    else:
        next_text = "Add one concrete example to make it stick."
    question = "Can you explain %s in one more sentence?" % (gap or topic or "your main idea")
    return {
        "kind": kind,
        "score": score,
        "verdict": verdict,
        "rows": rows,
        "covered": covered,
        "missed": missed,
        "gap": gap,
        "question": question,
        "model": model,
        "strengths": strengths,
        "next": next_text,
        "fallback": True,
    }


def _flaw_local(lesson: Dict[str, Any], payload: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    flaw = lesson.get("flaw") if isinstance(lesson.get("flaw"), dict) else {}
    lines = flaw.get("lines") if isinstance(flaw.get("lines"), list) else []
    try:
        buggy = int(flaw.get("buggy")) if flaw.get("buggy") is not None else None
    except (TypeError, ValueError):
        buggy = None
    choice = payload.get("choice")
    why = _clean_text(flaw.get("why") or payload.get("why") or "", 300)
    title = _clean_text(flaw.get("title") or "Flaw check", 160)
    rows = []
    if buggy is not None and isinstance(choice, int):
        sound = buggy < 0
        text = _clean_text(payload.get("text") or "", 4000)
        if sound:
            g = _local_coverage(text, [why]) if why else {"score": 100, "covered": [], "missed": []}
            sig_w = set(t for t in _token_set(why) if len(t) > 2)
            sig_t = _token_set(text)
            reason_ok = bool((not why) or (g.get("score") or 0) >= 40 or (sig_w & sig_t))
            correct = choice == -1 and reason_ok
            score = 100 if correct else (60 if choice == -1 else 0)
            verdict = "correct" if correct else "not yet"
            rows = [{"label": "No flaw - the code is sound", "ok": correct,
                     "note": why if correct else "It is sound; explain what makes it hold."}]
            gap = "" if correct else ("Say why the code is sound." if choice == -1 else "Look again: this code has no flaw.")
            question = "What invariant or check makes this code sound?"
            strengths = ["You judged the code sound."] if choice == -1 else []
            next_text = "Explain why the code is sound." if correct else "Check each line against the contract; not every snippet has a bug."
            covered = ["sound code"] if correct else []
            missed = [] if correct else ["sound reason"]
        else:
            for idx, line in enumerate(lines[:8]):
                ok = idx == buggy
                note = why if ok else "This line is consistent."
                rows.append({"label": "Line %d: %s" % (idx + 1, _clean_text(line, 120)), "ok": ok, "note": note})
            correct = choice == buggy
            score = 100 if correct else 0
            verdict = "correct" if correct else "not yet"
            gap = "" if correct else ("Look again at line %d." % (buggy + 1) if buggy is not None else "Find the step that breaks the rule.")
            question = "Why does line %d fail?" % (buggy + 1) if buggy is not None else "Which step breaks the rule?"
            strengths = ["You found the faulty line."] if correct else []
            next_text = "Explain the flaw in your own words." if correct else "Check each line against the rule."
            covered = ["faulty line"] if correct else []
            missed = [] if correct else ["faulty line"]
    else:
        text = _clean_text(payload.get("text") or "", 4000)
        target = why or title
        g = _local_coverage(text, [target]) if target else _local_coverage(text, ["flaw"])
        correct = g["score"] >= 40
        score = 100 if correct else max(20, g["score"])
        verdict = "correct" if correct else "not yet"
        rows = [{"label": title, "ok": correct, "note": why or "Explain the suspect step."}]
        covered = g.get("covered") or []
        missed = g.get("missed") or []
        gap = "" if correct else (why[:120] if why else "Name the step and the rule it breaks.")
        question = "Which rule does the suspect step break?"
        strengths = ["You spotted a suspect step."] if correct else []
        next_text = "Retry from the leak and explain the rule."
    return {
        "kind": "flaw",
        "score": score,
        "verdict": verdict,
        "rows": rows,
        "covered": covered,
        "missed": missed,
        "gap": gap,
        "question": question,
        "model": why,
        "strengths": strengths,
        "next": next_text,
        "fallback": True,
    }, [why] if why else []


def _mark_local(lesson: Dict[str, Any], payload: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    mark = lesson.get("mark") if isinstance(lesson.get("mark"), dict) else {}
    criteria = mark.get("criteria") if isinstance(mark.get("criteria"), list) else []
    if not criteria and isinstance(payload.get("criteria"), list):
        criteria = payload["criteria"]
    criteria = [str(c) for c in criteria if str(c).strip()][:10]
    if not criteria:
        criteria = ["Clear claim", "Accurate explanation", "Evidence or example"]
    text = _clean_text(payload.get("text") or "", 6000)
    toks = _token_set(text)
    lowered = text.lower()
    rows = []
    covered = []
    missed = []
    for c in criteria:
        ct = _token_set(c)
        hit = bool(ct and len(ct & toks) >= max(1, (len(ct) + 1) // 3)) or (len(c) > 4 and c.lower() in lowered)
        rows.append({"label": c, "ok": hit, "note": "Evidence found in your draft." if hit else "Add explicit evidence for this criterion."})
        (covered if hit else missed).append(c)
    score = int(round(100.0 * len(covered) / len(criteria))) if criteria else 0
    if score >= 80:
        verdict = "full marks"
    elif score >= 60:
        verdict = "good"
    elif score >= 40:
        verdict = "partial"
    else:
        verdict = "needs work"
    gap = missed[0] if missed else ""
    return {
        "kind": "mark",
        "score": score,
        "verdict": verdict,
        "rows": rows,
        "covered": covered,
        "missed": missed,
        "gap": gap,
        "question": "Can you add evidence for: %s?" % gap if gap else "Can you tighten your conclusion in one line?",
        "model": _clean_text(mark.get("prompt") or "", 400),
        "strengths": ["You met: " + covered[0]] if covered else [],
        "next": ("Add a sentence for " + gap + ".") if gap else "Try adding a counterpoint or limitation.",
        "fallback": True,
    }, criteria


def _fallback_teachback_result(kind: str, text: str, lesson: Dict[str, Any],
                               payload: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    if kind == "flaw":
        return _flaw_local(lesson, payload)
    if kind == "mark":
        return _mark_local(lesson, payload)
    key_points = _key_points_for(kind, lesson, payload)
    local = _safe_grade_teachback(text, key_points, kind)
    return _base_teachback_local(kind, local, key_points, lesson, payload), key_points


def _ensure_teachback_shape(result: Any, local: Dict[str, Any], kind: str,
                            llm_ok: bool) -> Dict[str, Any]:
    src = result if isinstance(result, dict) else {}
    base = dict(local)
    for k, v in src.items():
        if v is not None and v != "" and v != [] and v != {}:
            base[k] = v
        elif isinstance(v, bool) and k == "fallback":
            base[k] = v
    out = dict(local)
    out.update(base)
    out["kind"] = kind
    try:
        out["score"] = max(0, min(100, int(round(float(out.get("score") or 0)))))
    except (TypeError, ValueError):
        out["score"] = 0
    rows = out.get("rows") if isinstance(out.get("rows"), list) else []
    clean_rows = []
    for r in rows[:10]:
        if isinstance(r, dict):
            clean_rows.append({
                "label": _clean_text(r.get("label") or "", 180),
                "ok": bool(r.get("ok")),
                "note": _clean_text(r.get("note") or "", 220),
            })
        elif isinstance(r, str) and r.strip():
            clean_rows.append({"label": _clean_text(r, 180), "ok": True, "note": ""})
    out["rows"] = clean_rows
    for key in ("covered", "missed", "strengths"):
        val = out.get(key)
        if isinstance(val, list):
            out[key] = [_clean_text(x, 220) for x in val if str(x).strip()][:10]
    for key in ("verdict", "gap", "question", "model", "next"):
        out[key] = _clean_text(out.get(key) if out.get(key) is not None else "", 400)
    out["fallback"] = not llm_ok
    return out


def _lesson_topic(lesson: Dict[str, Any], payload: Dict[str, Any],
                  path: Optional[Dict[str, Any]] = None) -> str:
    topic = _clean_text(payload.get("topic") or "", 120)
    if not topic:
        viva = lesson.get("viva") if isinstance(lesson.get("viva"), dict) else {}
        topic = _clean_text(viva.get("topic") or "", 120)
    if not topic:
        topic = _clean_text(lesson.get("objective") or "", 120)
    if not topic and isinstance(path, dict):
        topic = _clean_text(path.get("topic") or "", 120)
    return topic or "General"


def _protocol_plan(question: str, mode: str, topic: str) -> Dict[str, Any]:
    plan = _safe_call(getattr(chat_learning, "tutor_protocol_plan", None), None,
                      question, mode=mode, topic=topic)
    if isinstance(plan, dict) and plan:
        return plan
    focus = _clean_text(topic or question, 90)
    obj = "Explain and apply: " + focus
    return {
        "contract_version": "zl-lesson",
        "question": question,
        "objective": obj,
        "lesson_steps": [
            "Start from one thing you already know about " + focus + ".",
            "Work one short example together and name each move.",
            "Check understanding with one question and one teach-back.",
        ],
        "check": {
            "question": "What is the first move for this question about " + focus + "?",
            "answer": "Name the key idea, then apply it to the given values.",
        },
        "teach_back": {
            "prompt": "Teach it back in one minute",
            "key_points": [obj, "Give one concrete example"],
        },
        "hint_rungs": _derive_hints(obj),
    }


def _protocol_prompt(plan: Dict[str, Any]) -> str:
    steps = plan.get("lesson_steps") if isinstance(plan.get("lesson_steps"), list) else []
    rungs = plan.get("hint_rungs") if isinstance(plan.get("hint_rungs"), list) else []
    tb = plan.get("teach_back")
    check = plan.get("check")
    lines = [
        "Tutor Protocol lesson plan",
        "Contract version: " + str(plan.get("contract_version") or "zl-lesson"),
        "Question: " + str(plan.get("question") or ""),
        "Objective: " + str(plan.get("objective") or ""),
        "Steps:",
    ]
    for i, step in enumerate(steps[:8]):
        lines.append("%d. %s" % (i + 1, step if isinstance(step, str) else _clean_text(step, 200)))
    if isinstance(check, dict):
        lines.append("Check: " + _clean_text(check.get("question") or "", 300))
    elif check:
        lines.append("Check: " + _clean_text(check, 300))
    if isinstance(tb, dict):
        lines.append("Teach back: " + _clean_text(tb.get("prompt") or "Teach it back in one minute", 200))
    elif tb:
        lines.append("Teach back: " + _clean_text(tb, 200))
    if rungs:
        lines.append("Hint rungs: " + " | ".join(_clean_text(r, 180) for r in rungs[:4]))
    lines.append("Do not give the final answer before the learner attempts or asks for the full solution.")
    return "\n".join(lines)


def _derive_hints(objective: str) -> List[str]:
    focus = _clean_text(objective, 100) or "the question"
    return [
        "Notice: read the question again and name what it asks about %s." % focus,
        "First move: write one fact you already know about %s." % focus,
        "Partial frame: connect that fact to the question and leave the last step blank.",
        "Full solve: finish the last step and check that it answers the question.",
    ]


def _local_spec_grade(prefs: Dict[str, Any], mastery: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    spec = prefs.get("spec") if isinstance(prefs.get("spec"), dict) else {}
    board = _clean_text(spec.get("board") or "", 80)
    subject = _clean_text(spec.get("subject") or "", 80)
    tier = _clean_text(spec.get("tier") or "", 80)
    date_s = _clean_text(spec.get("date") or "", 20)
    days_left = None
    if date_s:
        try:
            days_left = (date.fromisoformat(date_s) - date.today()).days
        except ValueError:
            days_left = None
    pct = 62
    if isinstance(mastery, dict):
        topics = mastery.get("topics") if isinstance(mastery.get("topics"), list) else []
        acc = []
        for t in topics:
            if isinstance(t, dict) and isinstance(t.get("quiz_accuracy"), (int, float)):
                acc.append(float(t["quiz_accuracy"]))
        if acc:
            pct = int(round(sum(acc) / len(acc)))
    band = "On track" if pct >= 60 else "Building"
    return {
        "board": board,
        "subject": subject,
        "tier": tier,
        "date": date_s,
        "days_left": days_left,
        "predicted_pct": pct,
        "predicted_band": band,
        "gap_to_next": "4 marks",
        "bands": [],
        "topic_breakdown": [],
    }


def _safe_spec_grade(prefs: Dict[str, Any], mastery: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    res = _safe_call(getattr(chat_learning, "spec_grade", None), None, prefs, mastery)
    if isinstance(res, dict):
        return res
    return _local_spec_grade(prefs, mastery)


def _local_lookback(sid: Optional[str], state: Dict[str, Any], prefs: Dict[str, Any],
                    topic: str = "") -> Dict[str, Any]:
    tbs = state.get("teachbacks") if isinstance(state.get("teachbacks"), list) else []
    items = [x for x in tbs if isinstance(x, dict) and x.get("text")]
    if topic:
        tl = topic.lower()
        items = [x for x in items if tl in str(x.get("topic") or "").lower() or tl in str(x.get("text") or "").lower()]
    if items:
        before_item, after_item = items[0], items[-1]
        before_text = _clean_text(before_item.get("text"), 600)
        after_text = _clean_text(after_item.get("text"), 600)
        before_score = before_item.get("score")
        after_score = after_item.get("score")
        changed = []
        if isinstance(before_score, (int, float)) and isinstance(after_score, (int, float)) and after_score > before_score:
            changed.append("Your score rose from %d to %d." % (int(before_score), int(after_score)))
        b_toks = _token_set(before_text)
        a_toks = _token_set(after_text)
        added = list(a_toks - b_toks)[:5]
        if added:
            changed.append("New ideas in your latest answer: " + ", ".join(added))
        return {
            "before": {"text": before_text, "at": before_item.get("at") or ""},
            "after": {"text": after_text, "at": after_item.get("at") or ""},
            "changed": changed,
            "message": "You explained more in your latest attempt." if changed else "You kept the same core idea and said it again.",
        }
    phrases = prefs.get("phrases") if isinstance(prefs.get("phrases"), list) else []
    if phrases:
        p0 = phrases[0] if isinstance(phrases[0], str) else _clean_text(phrases[0], 200)
        p1 = phrases[-1] if isinstance(phrases[-1], str) else _clean_text(phrases[-1], 200)
        return {
            "before": {"text": p0, "at": ""},
            "after": {"text": p1, "at": ""},
            "changed": ["You now have your own wording for this idea."],
            "message": "Your latest explanation uses your own words.",
        }
    return {
        "before": {"text": "", "at": ""},
        "after": {"text": "", "at": ""},
        "changed": [],
        "message": "Not enough attempts yet. Teach it back once, then try again to see how far you have come.",
    }


def _local_topic_brief(topic: str, items: List[Dict[str, Any]], path: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    path_topic = _clean_text((path or {}).get("topic") or "", 120) if isinstance(path, dict) else ""
    titles = [_clean_text(it.get("title") or it.get("prompt") or "", 120) for it in items[:4] if isinstance(it, dict)]
    titles = [t for t in titles if t]
    if titles:
        brief = ("60-second brief on %s. Today's items: %s. How this connects to what you are studying: "
                 "use one item as a fresh example in %s. One question: how does %s change what you would expect in %s?"
                 % (topic, "; ".join(titles), path_topic or "your current topic", topic, path_topic or "your current topic"))
    else:
        brief = ("60-second brief on %s. No fresh items were fetched, so use your current path on %s: "
                 "recall one idea, give one example, and ask one question that still feels shaky."
                 % (topic, path_topic or topic))
    return {"brief": brief[:900], "topic": topic, "items": items, "title": topic + " in 60 seconds"}


def _local_swap_grade(payload: Dict[str, Any]) -> Dict[str, Any]:
    qs = payload.get("questions") if isinstance(payload.get("questions"), list) else []
    ans = payload.get("answers") if isinstance(payload.get("answers"), list) else []
    results = []
    total = 0
    for i, q in enumerate(qs):
        qtext = _question_text(q)
        atext = _clean_text(ans[i] if i < len(ans) else "", 3000)
        expected = _question_expected(q)
        accept = q.get("accept") if isinstance(q, dict) and isinstance(q.get("accept"), list) else None
        if expected:
            g = _safe_grade_short(atext, expected, accept)
            perfect = g["correct"]
            score = 100 if perfect else (35 if atext else 0)
            verdict = "strong" if score >= 70 else "getting there" if score >= 40 else "needs work"
            feedback = g["feedback"] if perfect else (
                "Compare with the expected idea: " + _clean_text(expected, 140) + "."
                if atext else "No answer was given. Write one claim, one reason, and one example."
            )
            covered = [_clean_text(expected, 100)] if perfect else []
            missed = [] if perfect else [_clean_text(expected, 100)]
        else:
            atoks = _token_set(atext)
            ptoks = _token_set(qtext)
            overlap = [t for t in atoks if t in ptoks]
            wc = len(re.findall(r"[A-Za-z0-9']+", atext))
            score = min(100, max(0, 30 + min(30, len(overlap) * 10) + min(40, wc * 4))) if atext else 0
            verdict = "strong" if score >= 70 else "getting there" if score >= 40 else "needs work"
            feedback = (
                "You wrote %d words and used %d key term(s) from the question. Add one specific example and one reason to reach a top mark." % (wc, len(overlap))
                if atext else "No answer was given. Write one claim, one reason, and one example."
            )
            covered = overlap[:5]
            missed = [t for t in ptoks if t not in atoks][:5]
        results.append({
            "index": i, "question": qtext, "answer": atext, "score": score, "verdict": verdict,
            "feedback": feedback, "covered": covered, "missed": missed,
        })
        total += score
    avg = round(total / len(results), 1) if results else 0
    overall = (
        "Solid work. Keep the claim, evidence, link pattern." if avg >= 70 else
        "You are close. Add one reason and one example to each answer." if avg >= 40 else
        "Build each answer as a short claim, a reason, and an example."
    )
    return {"results": results, "feedback": overall, "average": avg}


def _question_text(q: Any) -> str:
    if isinstance(q, str):
        return _clean_text(q, 600)
    if isinstance(q, dict):
        for key in ("prompt", "question", "text"):
            val = q.get(key)
            if isinstance(val, str) and val.strip():
                return _clean_text(val, 600)
    return ""


def _question_expected(q: Any) -> str:
    if not isinstance(q, dict):
        return ""
    for key in ("answer", "expected", "model_answer"):
        val = q.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_text(val, 400)
        if key == "answer" and isinstance(val, int) and not isinstance(val, bool):
            opts = q.get("options") if isinstance(q.get("options"), list) else []
            if 0 <= val < len(opts):
                return _clean_text(opts[val], 400)
    kp = q.get("key_points") if isinstance(q.get("key_points"), list) else []
    if kp:
        return " ".join(str(x) for x in kp[:3])
    return ""


def _local_shadow_compare(target: str, heard: str) -> Dict[str, Any]:
    t_words = re.findall(r"[A-Za-z0-9']+", target)
    h_words = re.findall(r"[A-Za-z0-9']+", heard.lower())
    heard_set = set(w.lower() for w in h_words)
    words = []
    missed = []
    ok_count = 0
    for w in t_words:
        ok = w.lower() in heard_set
        if ok:
            ok_count += 1
        words.append({"word": w, "ok": ok, "hint": "" if ok else "Say it slowly in parts."})
        if not ok:
            split = _safe_call(getattr(chat_learning, "syllable_split", None), None, w)
            if not isinstance(split, list) or not split:
                split = [w]
            mouth = _safe_call(getattr(chat_learning, "phoneme_hint", None), None, w) or ""
            missed.append({"word": w, "syllables": [str(s) for s in split], "mouth": str(mouth)})
    accuracy = int(round(100.0 * ok_count / len(t_words))) if t_words else 100
    tip = "Clear match." if accuracy >= 90 else "Slow down on the missed word and repeat the whole line once."
    return {"words": words, "accuracy": accuracy, "missed": missed, "tip": tip}


def _local_say_exam_metrics(transcript: str, seconds: float, pauses: Optional[List[float]]) -> Dict[str, Any]:
    words = re.findall(r"[A-Za-z0-9']+", transcript)
    fillers = [w for w in words if w.lower() in ("um", "uh", "erm", "er", "ah", "like", "basically", "actually")]
    pause_list = [float(p) for p in (pauses or []) if isinstance(p, (int, float)) and not isinstance(p, bool)]
    long_pauses = sum(1 for p in pause_list if p >= 2.0)
    pause_ratio = round(sum(pause_list) / seconds, 2) if seconds > 0 else 0.0
    wpm = round((len(words) / seconds) * 60.0, 1) if seconds > 0 else 0.0
    clarity = max(0, min(100, int(round(100 - len(fillers) * 4 - long_pauses * 3))))
    if wpm and wpm < 80:
        clarity = max(0, clarity - 8)
    if wpm > 190:
        clarity = max(0, clarity - 8)
    return {
        "wpm": wpm,
        "words": len(words),
        "fillers": fillers[:20],
        "filler_count": len(fillers),
        "long_pauses": long_pauses,
        "pause_ratio": pause_ratio,
        "clarity": clarity,
    }


def _local_recap(state: Dict[str, Any], path: Optional[Dict[str, Any]], messages: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
    topic = _clean_text((path or {}).get("topic") or "", 120) if isinstance(path, dict) else ""
    objectives = []
    lessons = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    for lesson in lessons.values():
        if isinstance(lesson, dict):
            obj = _clean_text(lesson.get("objective") or "", 140)
            if obj:
                objectives.append(obj)
    items = []
    if isinstance(path, dict) and isinstance(path.get("items"), list):
        for it in path["items"]:
            if isinstance(it, dict) and it.get("title"):
                items.append(_clean_text(it.get("title"), 120))
    if not topic:
        things = state.get("three_things") if isinstance(state.get("three_things"), list) else []
        for thing in things:
            candidate = _three_text(thing)
            if candidate:
                topic = candidate
                break
    if not topic:
        topic = "today's lesson"
    title = "Two-host recap: " + topic
    lines: List[Dict[str, Any]] = []

    def add(speaker: str, text: str) -> None:
        if len(lines) >= 14 or not text.strip():
            return
        lines.append({"speaker": speaker, "text": _clean_text(text, 300), "voice": "nora" if speaker == "coach" else "arthur"})

    add("coach", "Welcome back. Today we worked on %s." % topic)
    add("student", "What was the main idea we covered?")
    if objectives:
        add("coach", "The main idea was %s." % objectives[-1])
    elif items:
        add("coach", "We focused on %s." % items[0])
    else:
        add("coach", "We started with one small step and built from what you already knew.")
    add("student", "Did I have a shaky spot?")
    shaky = []
    if isinstance(path, dict) and isinstance(path.get("items"), list):
        for it in path["items"]:
            if isinstance(it, dict) and it.get("status") == "needs_review" and it.get("title"):
                shaky.append(_clean_text(it.get("title"), 100))
    if shaky:
        add("coach", "One spot to revisit is %s. Try one example before next time." % shaky[0])
    else:
        add("coach", "Nothing looked shaky. Keep it fresh by explaining it once more tomorrow.")
    if messages:
        last_user = next((_clean_text(m.get("content"), 180) for m in reversed(messages)
                          if isinstance(m, dict) and m.get("role") == "user" and m.get("content")), "")
        if last_user:
            add("student", "My last question was: %s" % last_user)
    add("coach", "Before you go: how would you explain %s to a friend in one minute?" % topic)
    return lines, title


def _sanitize_recap_lines(raw: Any, fallback_lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    lines = []
    if isinstance(raw, list):
        for item in raw[:14]:
            if isinstance(item, dict):
                speaker = str(item.get("speaker") or "").strip().lower()
                text = _clean_text(item.get("text") or "", 300)
                if speaker not in ("coach", "student"):
                    speaker = "coach" if len(lines) % 2 == 0 else "student"
                if text:
                    lines.append({"speaker": speaker, "text": text, "voice": "nora" if speaker == "coach" else "arthur"})
            elif isinstance(item, str) and item.strip():
                speaker = "coach" if len(lines) % 2 == 0 else "student"
                lines.append({"speaker": speaker, "text": _clean_text(item, 300), "voice": "nora" if speaker == "coach" else "arthur"})
    return lines if len(lines) >= 2 else fallback_lines


def _local_jot_clean(text: str) -> Dict[str, Any]:
    original = _clean_text(text, 4000)
    s = original
    fillers = [r"\bum+\b", r"\buh+\b", r"\berm?\b", r"\buhh+\b", r"\byou know\b", r"\bbasically\b",
               r"\bactually\b", r"\bso yeah\b", r"\bkind of\b", r"\bsort of\b", r"\blike\b",
               r"\bi was thinking\b", r"\bi have a question about\b", r"\bjust wondering\b"]
    for pat in fillers:
        s = re.sub(pat, " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" ,.;:")
    s = re.sub(r"^(?:so|okay|ok|well|and)\s+", "", s, flags=re.IGNORECASE)
    if s:
        s = s[0].upper() + s[1:]
    if s and not s.endswith("?"):
        s = s.rstrip(".!") + "?"
    if not s or len(s.split()) < 2:
        question = "Can you explain this in simple steps?"
    else:
        question = s[:400]
        if not question.endswith("?"):
            question += "?"
    suggestion = "Add the topic name and one thing you already tried so Zivo can target the exact gap."
    if len(question.split()) >= 6:
        suggestion = "Ask this as is, or add the exact step where you got stuck."
    return {"question": question, "suggestion": suggestion}


def _fallback_rung_questions(state: Dict[str, Any], lesson: Dict[str, Any],
                             path: Optional[Dict[str, Any]], topic: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if lesson:
        pt = lesson.get("pretest") if isinstance(lesson.get("pretest"), dict) else None
        if pt and pt.get("question"):
            out.append({
                "prompt": _clean_text(pt.get("question"), 300),
                "options": [str(x) for x in (pt.get("options") or [])][:4],
                "answer": pt.get("answer"),
                "explanation": _clean_text(pt.get("why") or "", 300),
                "kind": "quiz", "item_id": None, "topic": topic or "General",
            })
        cl = lesson.get("cloze") if isinstance(lesson.get("cloze"), dict) else None
        if cl and cl.get("answer"):
            out.append({
                "prompt": (_clean_text(cl.get("before") or "", 180) + " ___ " + _clean_text(cl.get("after") or "", 180)).strip(),
                "accept": [str(cl.get("answer"))] + [str(x) for x in (cl.get("accept") or []) if str(x).strip()],
                "explanation": "Use the key idea from the lesson.",
                "kind": "short", "item_id": None, "topic": topic or "General",
            })
        tb = lesson.get("teach_back") if isinstance(lesson.get("teach_back"), dict) else None
        if tb and tb.get("prompt"):
            out.append({
                "prompt": _clean_text(tb.get("prompt"), 300),
                "accept": [str(x) for x in (tb.get("key_points") or []) if str(x).strip()],
                "explanation": "Cover the main points in your own words.",
                "kind": "short", "item_id": None, "topic": topic or "General",
            })
    if not out:
        focus = topic or _clean_text((path or {}).get("topic") or "", 100) if isinstance(path, dict) else topic
        focus = focus or "today's idea"
        out = [
            {
                "prompt": "In one sentence, what is %s about?" % focus,
                "accept": [focus], "explanation": "Name the main idea in your own words.",
                "kind": "short", "item_id": None, "topic": focus,
            },
            {
                "prompt": "Give one example of %s." % focus,
                "accept": [focus], "explanation": "An example makes the idea concrete.",
                "kind": "short", "item_id": None, "topic": focus,
            },
            {
                "prompt": "What is one step you would use for a %s question?" % focus,
                "accept": [focus], "explanation": "Name the first move clearly.",
                "kind": "short", "item_id": None, "topic": focus,
            },
        ]
    return out[:10]


def _public_rung_question(item: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "prompt": _clean_text(item.get("prompt") or "", 400),
        "kind": item.get("kind") or "short",
    }
    if item.get("item_id") is not None:
        out["item_id"] = item.get("item_id")
    if item.get("options"):
        out["options"] = [str(o) for o in item.get("options")][:6]
    if item.get("topic"):
        out["topic"] = item.get("topic")
    return out


def _public_monday_question(q: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "item_id": q.get("item_id"),
        "prompt": _clean_text(q.get("prompt") or "", 400),
        "kind": q.get("kind") or "short",
    }
    for key in ("options", "topic"):
        if key in q and q.get(key):
            out[key] = q.get(key) if key == "options" else _clean_text(q.get(key), 100)
    return out


def _parse_feed_items(text: str, url: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    blocks = re.findall(r"<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>", text, flags=re.IGNORECASE | re.DOTALL)
    for blk in blocks[:8]:
        tm = re.search(r"<title[^>]*>(.*?)</title>", blk, flags=re.IGNORECASE | re.DOTALL)
        lm = re.search(r"<link[^>]*href=[\"']([^\"']+)[\"']", blk, flags=re.IGNORECASE)
        if not lm:
            lm = re.search(r"<link[^>]*>(.*?)</link>", blk, flags=re.IGNORECASE | re.DOTALL)
        title = _clean_text(re.sub(r"<[^>]+>", " ", tm.group(1)) if tm else "", 160)
        link = _clean_text(lm.group(1) if lm else url, 400)
        if title:
            items.append({"title": title, "link": link, "summary": ""})
    return items


def _fetch_watch_items(url: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if not url:
        return items
    try:
        import feed_fetch as _ff
        fn = getattr(_ff, "fetch_feed_text", None)
        if callable(fn):
            res = fn(url)
            if isinstance(res, dict) and res.get("ok") and str(res.get("text") or "").strip():
                items = _parse_feed_items(str(res.get("text") or ""), url)
    except Exception:
        pass
    if not items:
        try:
            import web_research as _wr
            fn = getattr(_wr, "fetch_url", None)
            if callable(fn):
                res = fn(url)
                if isinstance(res, dict) and res.get("ok"):
                    title = _clean_text(res.get("title") or "", 160) or url
                    snippet = _clean_text(res.get("text") or "", 240)
                    items = [{"title": title, "link": str(res.get("final_url") or url), "summary": snippet}]
        except Exception:
            pass
    return items[:5]


# Prefs helpers for keys that differ between modules
def _postcard_key(prefs: Dict[str, Any]) -> str:
    if "recent_postcards" in prefs:
        return "recent_postcards"
    if "postcards" in prefs:
        return "postcards"
    return "recent_postcards"


# ---------------------------------------------------------------------------
# Action handlers: session and contract
# ---------------------------------------------------------------------------
def _finish(handler: Any, sid: Optional[str], state: Dict[str, Any], prefs: Dict[str, Any],
            body: Dict[str, Any], *, include_state: bool = False, save: bool = True) -> None:
    out = dict(body or {})
    out.setdefault("ok", True)
    if save:
        state = _save_state(sid, state)
    if include_state:
        path = _session_path(sid)
        mastery = _mastery() if sid else None
        out["state"] = _public_state(state, prefs, sid or "local-session", path, mastery)
    try:
        handler._send(200, out)
    except Exception:
        pass


def _act_set_mode(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw_mode = data.get("mode")
    if not isinstance(raw_mode, str) or not raw_mode.strip():
        raise ValueError("mode is required")
    mode = raw_mode.strip().lower()
    modes = _modes()
    if mode not in modes:
        raise ValueError("mode must be one of: " + ", ".join(modes))
    state = _load_state(sid)
    state["mode"] = mode
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"mode": mode}, include_state=True)


def _act_stuck(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    objective = _opt_text(data, "objective", 240)
    state = _load_state(sid)
    try:
        count = int(state.get("stuck") or 0)
    except (TypeError, ValueError):
        count = 0
    state["stuck"] = count + 1
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    stats["skipped_retrievals"] = int(stats.get("skipped_retrievals") or 0) + 1
    state["stats"] = stats
    focus = objective or "the first step"
    prompt = (
        "Let's take just one small step. Focus on %s. Write what you already know in one line, "
        "and I will check only that step before we go further." % focus
    )
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "prompt": prompt, "stuck": count + 1, "message_id": mid, "skipped": True,
        "objective": objective,
    }, include_state=True)


def _three_text(item: Any) -> str:
    if isinstance(item, dict):
        for key in ("text", "label", "title"):
            val = item.get(key)
            if isinstance(val, str):
                return _clean_text(val, 200)
        return ""
    if isinstance(item, str):
        return _clean_text(item, 200)
    return ""


def _act_three_things(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    auto = data.get("auto", False)
    if not isinstance(auto, bool):
        raise ValueError("auto must be a boolean")
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    if auto:
        suggestions = _safe_call(getattr(chat_learning, "derive_suggestions", None), None, path, prefs, _mastery() if sid else None)
        raw_items = suggestions.get("three_things") if isinstance(suggestions, dict) else None
        items = [str(x) for x in raw_items if isinstance(x, str) and str(x).strip()][:3] if isinstance(raw_items, list) else []
        if not items:
            items = ["Set one goal for this session"]
    else:
        raw = data.get("items")
        if not isinstance(raw, list):
            raise ValueError("items must be a list of strings")
        items = []
        for x in raw:
            if not isinstance(x, str):
                raise ValueError("items must be a list of strings")
            c = _clean_text(x, 140)
            if c:
                items.append(c)
        if not items:
            raise ValueError("items must be a non-empty list of strings")
        items = items[:3]
    state["three_things"] = [{"text": t, "done": False} for t in items]
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"three_things": state["three_things"]}, include_state=True)


def _act_three_thing_toggle(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    things = state.get("three_things")
    if not isinstance(things, list) or not things:
        raise ValueError("no three things are set")
    index = _int_field(data, "index", lo=0)
    if index >= len(things):
        raise ValueError("index is out of range")
    item = things[index]
    new_list = []
    for i, x in enumerate(things):
        if i == index:
            if isinstance(x, dict):
                y = dict(x)
                y["done"] = not bool(y.get("done"))
                new_list.append(y)
            else:
                new_list.append({"text": _three_text(x), "done": True})
        else:
            if isinstance(x, dict):
                new_list.append(dict(x))
            else:
                new_list.append({"text": _three_text(x), "done": False})
    state["three_things"] = new_list
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"index": index, "three_things": new_list}, include_state=True)


def _act_checkin(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if "energy" not in data:
        raise ValueError("energy must be fumes, steady, sharp or empty")
    raw = data.get("energy")
    if raw is None:
        val = ""
    elif isinstance(raw, str):
        val = raw.strip().lower()
    else:
        raise ValueError("energy must be fumes, steady, sharp or empty")
    if val not in _ENERGY_VALUES:
        raise ValueError("energy must be fumes, steady, sharp or empty")
    state = _load_state(sid)
    state["energy"] = val
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"energy": val}, include_state=True)


def _lesson_hints(lesson: Dict[str, Any], objective: str) -> List[str]:
    hints = lesson.get("hints") if isinstance(lesson.get("hints"), list) else []
    hints = [str(h) for h in hints if isinstance(h, str) and h.strip()][:4]
    if hints:
        return [_clean_text(h, 300) for h in hints]
    obj = objective or _clean_text(lesson.get("objective") or "", 120)
    if not obj:
        cloze = lesson.get("cloze") if isinstance(lesson.get("cloze"), dict) else {}
        obj = _clean_text(cloze.get("before") or "", 100)
    return _derive_hints(obj or "this question")


def _act_hint_next(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    state = _load_state(sid)
    lesson = _lesson_for(state, mid, data.get("lesson"))
    objective = _opt_text(data, "objective", 200)
    hints = _lesson_hints(lesson, objective)
    if not hints:
        raise ValueError("lesson hints unavailable")
    key = str(mid) if mid is not None else "last"
    hints_map = state.get("hints") if isinstance(state.get("hints"), dict) else {}
    hints_map = dict(hints_map)
    entry = hints_map.get(key) if isinstance(hints_map.get(key), dict) else {}
    entry = dict(entry)
    try:
        level = int(entry.get("level") or 0)
    except (TypeError, ValueError):
        level = 0
    level = max(1, min(len(hints), level + 1))
    entry["level"] = level
    hints_map[key] = entry
    state["hints"] = hints_map
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "rung": hints[level - 1],
        "index": level - 1,
        "level": level,
        "total": len(hints),
        "solved_with": entry.get("solved_with"),
        "message_id": mid,
    })


def _act_hint_reset(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    state = _load_state(sid)
    key = str(mid) if mid is not None else "last"
    hints_map = state.get("hints") if isinstance(state.get("hints"), dict) else {}
    hints_map = dict(hints_map)
    hints_map[key] = {"level": 0}
    state["hints"] = hints_map
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"level": 0, "message_id": mid})


def _act_cloze_check(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    answer = _need_text(data, "answer", "answer", 400)
    state = _load_state(sid)
    explicit = data.get("cloze")
    if explicit is not None and not isinstance(explicit, dict):
        raise ValueError("cloze must be an object")
    lessons_map = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    stored_lesson = lessons_map.get(str(mid)) if mid is not None else None
    lesson = _lesson_for(state, mid)
    if isinstance(stored_lesson, dict):
        stored_cloze = stored_lesson.get("cloze") if isinstance(stored_lesson.get("cloze"), dict) else None
        cloze = stored_cloze if stored_cloze is not None else (explicit if isinstance(explicit, dict) else None)
    elif isinstance(explicit, dict):
        cloze = explicit
    else:
        cloze = lesson.get("cloze") if isinstance(lesson.get("cloze"), dict) else None
    if not isinstance(cloze, dict) or not (cloze.get("answer") or cloze.get("accept")):
        raise ValueError("cloze is required")
    grade = _safe_grade_cloze(answer, cloze)
    solved_with = None
    key = str(mid) if mid is not None else "last"
    hints_map = state.get("hints") if isinstance(state.get("hints"), dict) else {}
    hints_map = dict(hints_map)
    entry = hints_map.get(key) if isinstance(hints_map.get(key), dict) else {}
    entry = dict(entry)
    if grade.get("correct"):
        try:
            level_used = int(entry.get("level") or 0)
        except (TypeError, ValueError):
            level_used = 0
        entry["solved_with"] = level_used
        hint_map_key = key
        hints_map[hint_map_key] = entry
        state["hints"] = hints_map
        solved_with = level_used
    else:
        hints_map[key] = entry
        state["hints"] = hints_map
    # best-effort roadmap update when the cloze objective matches a path item
    path = _session_path(sid)
    if sid and isinstance(path, dict):
        objective = _clean_text(lesson.get("objective") or cloze.get("before") or "", 180)
        # record_assessment lives in keep_learning; guard import
        try:
            import keep_learning as _kl
            updated = _kl.record_assessment(path, correct=bool(grade.get("correct")), text=objective)
            if isinstance(updated, dict):
                try:
                    history_db.update_session_meta(sid, {"learning_path": updated})
                except Exception:
                    pass
        except Exception:
            pass
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "correct": bool(grade.get("correct")),
        "expected": grade.get("expected") or "",
        "feedback": grade.get("feedback") or "",
        "solved_with": solved_with,
    })


def _act_pretest_guess(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    kind = data.get("kind", "pretest")
    if not isinstance(kind, str) or kind.strip().lower() not in _PRETEST_KINDS:
        raise ValueError("kind must be pretest, predict or prereq")
    kind = kind.strip().lower()
    if "guess" not in data or data.get("guess") is None:
        raise ValueError("guess is required")
    guess = data.get("guess")
    if isinstance(guess, bool) or not isinstance(guess, (int, str)):
        raise ValueError("guess must be a number or text")
    if isinstance(guess, str) and not guess.strip():
        raise ValueError("guess is required")
    q_index = _int_field(data, "q_index", default=0, lo=0, hi=50)
    state = _load_state(sid)
    explicit = data.get("lesson")
    if explicit is not None and not isinstance(explicit, dict):
        raise ValueError("lesson must be an object")
    lessons_map = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    has_server_lesson = bool(mid is not None and isinstance(lessons_map.get(str(mid)), dict))
    lesson = _lesson_for(state, mid, explicit)
    q_obj: Optional[Dict[str, Any]] = None
    if kind == "prereq":
        prereq = lesson.get("prereq") if isinstance(lesson.get("prereq"), dict) else {}
        checks = prereq.get("checks") if isinstance(prereq.get("checks"), list) else []
        if q_index < len(checks) and isinstance(checks[q_index], dict):
            q_obj = checks[q_index]
    else:
        item = lesson.get(kind)
        if isinstance(item, dict):
            q_obj = item
    # Never let the caller override the answer key when the lesson is stored server-side.
    if q_obj is None and not has_server_lesson:
        if isinstance(data.get("question"), dict):
            q_obj = data["question"]
        elif isinstance(data.get("options"), list) and len(data.get("options") or []) >= 2 and "answer" in data:
            q_obj = {
                "options": data.get("options"),
                "answer": data.get("answer"),
                "why": data.get("why") or data.get("explanation") or "",
            }
    saved = {"guess": guess if not isinstance(guess, str) else _clean_text(guess, 200), "kind": kind, "q_index": q_index}
    reveal: Dict[str, Any] = {}
    options = q_obj.get("options") if isinstance(q_obj, dict) and isinstance(q_obj.get("options"), list) else []
    if q_obj is not None and len(options) >= 2:
        opts = [str(o) for o in options]
        answer_idx = q_obj.get("answer")
        try:
            answer_idx = int(answer_idx) if answer_idx is not None and not isinstance(answer_idx, bool) else None
        except (TypeError, ValueError):
            answer_idx = None
        if answer_idx is not None and not (0 <= answer_idx < len(opts)):
            answer_idx = None
        chosen: Optional[int] = None
        if isinstance(guess, int) and not isinstance(guess, bool):
            if 0 <= guess < len(opts):
                chosen = guess
        elif isinstance(guess, str):
            g = guess.strip()
            if re.fullmatch(r"\d{1,2}", g):
                n = int(g)
                if 0 <= n < len(opts):
                    chosen = n
            elif len(g) == 1 and g.upper() in "ABCD":
                n = ord(g.upper()) - ord("A")
                if 0 <= n < len(opts):
                    chosen = n
            if chosen is None:
                gl = re.sub(r"\s+", " ", g.lower())
                for i, o in enumerate(opts):
                    if re.sub(r"\s+", " ", o.lower()) == gl:
                        chosen = i
                        break
        correct = bool(answer_idx is not None and chosen == answer_idx)
        reveal = {
            "correct": correct,
            "answer": answer_idx if answer_idx is not None else "",
            "answer_text": opts[answer_idx] if answer_idx is not None else "",
            "why": _clean_text(q_obj.get("why") or "", 400),
        }
        saved["correct"] = correct
    else:
        saved["saved"] = True
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    pretests = stats.get("pretests") if isinstance(stats.get("pretests"), dict) else {}
    pretests = dict(pretests)
    key = "%s:%s:%d" % (str(mid) if mid is not None else "last", kind, q_index)
    pretests[key] = saved
    stats["pretests"] = pretests
    state["stats"] = stats
    prefs = _load_prefs()
    body = {"saved": True, "kind": kind, "q_index": q_index}
    if reveal:
        body.update(reveal)
    _finish(handler, sid, state, prefs, body)


def _act_recall_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    answer = _need_text(data, "answer", "answer", 1000)
    mid = _opt_mid(data)
    state = _load_state(sid)
    recall = state.get("recall")
    if not isinstance(recall, dict) or not (recall.get("answer") or recall.get("accept")):
        return _finish(handler, sid, state, _load_prefs(), {"correct": False, "expected": "", "status": "none"})
    expected = _clean_text(recall.get("answer") or "", 300)
    accept = recall.get("accept") if isinstance(recall.get("accept"), list) else None
    if not expected and accept:
        expected = str(accept[0])
    grade = _safe_grade_short(answer, expected, accept)
    state["recall"] = None
    history = state.get("recall_history") if isinstance(state.get("recall_history"), list) else []
    history = (list(history) + [{
        "question": _clean_text(recall.get("question") or "", 240),
        "answer": _clean_text(answer, 240),
        "expected": expected,
        "correct": bool(grade.get("correct")),
        "at": _now_iso(),
    }])[-30:]
    state["recall_history"] = history
    prefs = _load_prefs()
    if sid:
        try:
            fn = getattr(chat_learning, "record_quiz_outcome", None)
            if callable(fn):
                fn(sid, _clean_text(recall.get("topic") or state.get("mode") or "General", 80), bool(grade.get("correct")))
                prefs = _load_prefs()
        except Exception:
            pass
    _finish(handler, sid, state, prefs, {
        "correct": bool(grade.get("correct")),
        "expected": grade.get("expected") or expected,
        "feedback": grade.get("feedback") or "",
        "message_id": mid,
    })


def _act_recall_snooze(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    state["recall"] = None
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"recall": None, "snoozed": True})


def _build_exit_ticket(state: Dict[str, Any], prefs: Dict[str, Any],
                       path: Optional[Dict[str, Any]], mastery: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    existing = state.get("exit_ticket")
    if isinstance(existing, dict) and existing.get("lines"):
        lines = _str_list(existing.get("lines"), "lines", max_items=6, limit=220)
        if lines:
            out = dict(existing)
            out["title"] = out.get("title") or "Where we landed"
            out["lines"] = lines
            if not out.get("you_can_now"):
                out["you_can_now"] = [lines[0]] if len(lines) > 0 else []
            if not out.get("still_shaky"):
                out["still_shaky"] = [lines[1]] if len(lines) > 1 else []
            if not out.get("next_time"):
                out["next_time"] = [lines[2]] if len(lines) > 2 else []
            return out
    suggestions = _safe_call(getattr(chat_learning, "derive_suggestions", None), None, path, prefs, mastery)
    if isinstance(suggestions, dict):
        ticket = suggestions.get("exit_ticket")
        if isinstance(ticket, dict):
            lines = ticket.get("lines") if isinstance(ticket.get("lines"), list) else []
            clean = [str(x) for x in lines if str(x).strip()][:5]
            if clean:
                out = dict(ticket)
                out["lines"] = clean
                return out
        if isinstance(ticket, list):
            clean = [str(x) for x in ticket if str(x).strip()][:5]
            if clean:
                return {"lines": clean}
    can_now = ""
    shaky = ""
    next_one = ""
    topic = _clean_text((path or {}).get("topic") or "", 80) if isinstance(path, dict) else ""
    mastered_title = ""
    covered_title = ""
    if isinstance(path, dict) and isinstance(path.get("items"), list):
        for it in path["items"]:
            if not isinstance(it, dict):
                continue
            title = _clean_text(it.get("title") or "", 80)
            if not title:
                continue
            st = str(it.get("status") or "todo")
            if st == "mastered" and not mastered_title:
                mastered_title = title
            elif st in ("covered", "in_progress") and not covered_title:
                covered_title = title
            elif st == "needs_review" and not shaky:
                shaky = "Worth another look: " + title + "."
            elif st == "todo" and not next_one:
                next_one = "Next time start with " + title + "."
    if mastered_title:
        can_now = "You can now explain " + mastered_title + "."
    elif covered_title:
        can_now = "We worked through " + covered_title + "."
    else:
        things = state.get("three_things") if isinstance(state.get("three_things"), list) else []
        done = [ _three_text(x) for x in things if isinstance(x, dict) and x.get("done") ]
        can_now = ("We worked through " + done[0] + ".") if done and done[0] else (
            "We worked through " + (topic or "one idea from today") + "."
        )
    if not shaky:
        shaky = "Nothing flagged yet. Name one part to revisit if it still feels wobbly."
    if not next_one:
        nxt = suggestions.get("next_steps") if isinstance(suggestions, dict) else None
        if isinstance(nxt, list) and nxt and isinstance(nxt[0], dict) and nxt[0].get("title"):
            next_one = "Next time start with " + _clean_text(nxt[0].get("title"), 80) + "."
        else:
            next_one = "Next time start with one short review of " + (topic or "today's idea") + "."
    return {
        "title": "Where we landed",
        "lines": [can_now[:220], shaky[:220], next_one[:220]],
        "you_can_now": [can_now[:220]],
        "still_shaky": [shaky[:220]],
        "next_time": [next_one[:220]],
        "saved": False,
    }


def _act_exit_get(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    mastery = _mastery() if sid else None
    ticket = _build_exit_ticket(state, prefs, path, mastery)
    _finish(handler, sid, state, prefs, {
        "ticket": ticket, "lines": ticket.get("lines") or [],
        "can_now": ticket.get("you_can_now") or [], "still_shaky": ticket.get("still_shaky") or [],
        "next_time": ticket.get("next_time") or [],
    }, save=False)


def _act_exit_save(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    lines = _str_list(data.get("lines"), "lines", required=True, max_items=5, limit=220)
    state = _load_state(sid)
    ticket = {
        "title": "Where we landed", "lines": lines, "saved": True, "at": _now_iso(),
        "you_can_now": [lines[0]] if len(lines) > 0 else [],
        "still_shaky": [lines[1]] if len(lines) > 1 else [],
        "next_time": [lines[2]] if len(lines) > 2 else [],
    }
    state["exit_ticket"] = ticket
    prefs = _load_prefs()
    companion_snap = None
    if sid:
        try:
            companion.record_bookmark(sid, state=state, prefs=prefs, ticket=ticket, lines=lines)
            companion_snap = companion.build_snapshot(sid)
        except Exception:
            pass
    body = {"ticket": ticket, "lines": lines}
    if companion_snap is not None:
        body["companion"] = companion_snap
    _finish(handler, sid, state, prefs, body, include_state=True)


def _act_rough_choice(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    choice = data.get("choice")
    if not isinstance(choice, str) or choice.strip().lower() not in _ROUGH_CHOICES:
        raise ValueError("choice must be breathe, hint or easier")
    choice = choice.strip().lower()
    state = _load_state(sid)
    followups = {
        "breathe": "Take a slow breath for 20 seconds. I will wait. When you are ready, tell me one thing that still feels clear.",
        "hint": "Let's shrink it. I will give only the smallest next hint, and you keep the thinking.",
        "easier": "Let's try an easier on-ramp with one simple example, then return to the original problem together.",
    }
    rough = state.get("rough_patch")
    if isinstance(rough, dict):
        rough = dict(rough)
        rough["choice"] = choice
        state["rough_patch"] = rough
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    log = stats.get("rough_choices") if isinstance(stats.get("rough_choices"), list) else []
    stats["rough_choices"] = (list(log) + [choice])[-20:]
    state["stats"] = stats
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"choice": choice, "followup": followups[choice]}, include_state=True)


def _pretty_question_id(question: str) -> str:
    return "p_" + uuid.uuid4().hex[:8]


def _act_park_add(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    question = _need_text(data, "question", "question", 400)
    why = _opt_text(data, "why", 200)
    state = _load_state(sid)
    parked = state.get("parked") if isinstance(state.get("parked"), list) else []
    parked = [p for p in parked if isinstance(p, dict)]
    pid = _new_id("p", [str(p.get("id") or "") for p in parked])
    item = {"id": pid, "question": question, "why": why, "at": _now_iso()}
    parked.append(item)
    state["parked"] = parked[-30:]
    try:
        companion.handle_action({"action": "park", "id": pid, "question": question,
                                 "source": "chat", "session_id": sid or ""})
    except Exception:
        pass
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"id": pid, "parked": state["parked"], "item": item}, include_state=True)


def _sub_action(data: Dict[str, Any], parent: str, allowed: Tuple[str, ...],
                default: Optional[str] = None) -> str:
    """Resolve a payload sub-action for actions whose payload field is named action.

    The dispatcher's top-level ``action`` key and some payloads (park_action,
    course_forge) share that name, so clients may send the sub-action under
    sub_action/op/cmd or leave the flat key equal to the parent. Accept all.
    """
    for key in ("sub_action", "op", "cmd", "park_action", "choice"):
        if key in data and data.get(key) is not None:
            val = data.get(key)
            if not isinstance(val, str) or val.strip().lower() not in allowed:
                raise ValueError("action must be one of: " + ", ".join(allowed))
            return val.strip().lower()
    raw = data.get("action")
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in allowed and val != parent:
            return val
        if val not in allowed and val not in ("", parent):
            raise ValueError("action must be one of: " + ", ".join(allowed))
    for name in allowed:
        if data.get(name) is True:
            return name
    if default is not None:
        return default
    raise ValueError("action must be one of: " + ", ".join(allowed))


def _act_park_action(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw_id = data.get("id")
    if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()) or isinstance(raw_id, bool):
        raise ValueError("id is required")
    pid = str(raw_id).strip()
    action = _sub_action(data, "park_action", _PARK_ACTIONS, default="answer")
    state = _load_state(sid)
    parked = state.get("parked") if isinstance(state.get("parked"), list) else []
    found = None
    remaining = []
    for p in parked:
        if isinstance(p, dict) and str(p.get("id") or "") == pid and found is None:
            found = p
        else:
            remaining.append(p)
    if found is None:
        raise LookupError("parked question not found")
    state["parked"] = remaining
    try:
        if action in ("done", "dismiss", "answer"):
            companion.handle_action({"action": "park_action", "id": pid,
                                     "op": "done" if action == "answer" else action})
    except Exception:
        pass
    prefs = _load_prefs()
    body: Dict[str, Any] = {"id": pid, "action": action, "parked": remaining}
    if action == "answer":
        body["question"] = found.get("question") or ""
    _finish(handler, sid, state, prefs, body, include_state=True)


# ---------------------------------------------------------------------------
# Action handlers: teach-back and grading
# ---------------------------------------------------------------------------
def _act_teachback(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    kind_raw = data.get("kind", "teachback")
    if not isinstance(kind_raw, str) or kind_raw.strip().lower() not in _TEACHBACK_KINDS:
        raise ValueError("kind must be one of: " + ", ".join(_TEACHBACK_KINDS))
    kind = kind_raw.strip().lower()
    mid = _opt_mid(data)
    text = _need_text(data, "text", "text", 6000)
    state = _load_state(sid)
    lessons_map = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    has_server_lesson = bool(mid is not None and isinstance(lessons_map.get(str(mid)), dict))
    lesson = lessons_map.get(str(mid)) if has_server_lesson else _lesson_for(state, mid, data.get("lesson"))
    if not isinstance(lesson, dict):
        lesson = {}
    rubric_source = "server" if has_server_lesson else "client"
    payload = {
        "kind": kind,
        "text": text,
        "lesson": lesson,
        "message_id": mid,
        "objective": _clean_text(lesson.get("objective") or "", 240),
        "topic": _lesson_topic(lesson, data),
    }
    for key in ("choice", "prompt"):
        if key in data:
            payload[key] = data.get(key)
    # Only accept caller-supplied rubric lists when no server-stored lesson exists.
    if not has_server_lesson:
        for key in ("criteria", "key_points"):
            if key in data:
                payload[key] = data.get(key)
    if kind == "flaw":
        flaw = lesson.get("flaw") if isinstance(lesson.get("flaw"), dict) else {}
        payload["buggy"] = flaw.get("buggy")
        payload["lines"] = flaw.get("lines") if isinstance(flaw.get("lines"), list) else []
        payload["why"] = _clean_text(flaw.get("why") or "", 300)
        if "choice" in data and data.get("choice") is not None:
            choice = data.get("choice")
            if isinstance(choice, bool) or not isinstance(choice, int):
                raise ValueError("choice must be an integer")
            payload["choice"] = choice
    if kind == "mark":
        mark = lesson.get("mark") if isinstance(lesson.get("mark"), dict) else {}
        server_criteria = mark.get("criteria") if isinstance(mark.get("criteria"), list) else []
        if has_server_lesson and server_criteria:
            payload["criteria"] = server_criteria
        else:
            criteria = data.get("criteria") if isinstance(data.get("criteria"), list) else server_criteria
            payload["criteria"] = criteria if isinstance(criteria, list) else []
        payload["prompt"] = _clean_text(mark.get("prompt") or "", 400)
    local, _ = _fallback_teachback_result(kind, text, lesson, payload)
    parsed, used_fallback = _coach_llm(kind, payload, local)
    filled = _safe_call(getattr(chat_learning, "fill_teachback_result", None), None, kind, local, parsed, payload)
    if not isinstance(filled, dict):
        filled = dict(local)
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                if v not in (None, "", [], {}):
                    filled[k] = v
        filled["fallback"] = bool(used_fallback)
    result = _ensure_teachback_shape(filled, local, kind, not used_fallback)
    score = int(result.get("score") or 0)
    topic = _lesson_topic(lesson, data, _session_path(sid))
    tbs = state.get("teachbacks") if isinstance(state.get("teachbacks"), list) else []
    record = {
        "kind": kind,
        "text": text[:800],
        "score": score,
        "verdict": result.get("verdict") or "",
        "topic": topic,
        "message_id": mid,
        "at": _now_iso(),
    }
    state["teachbacks"] = (list(tbs) + [record])[-40:]
    proof_awarded = False
    proof = None
    prefs = _load_prefs()
    if score >= 70:
        is_verified = bool(rubric_source == "server" and not used_fallback)
        tier = "server_graded" if is_verified else ("heuristic_fallback" if rubric_source == "server" else "client_reported")
        proof, proof_awarded, prefs = _add_proof(
            topic, "%s: %s" % (kind, topic), text[:240],
            verified=is_verified, trust_tier=tier, origin="teachback:" + kind,
            rubric_source=rubric_source,
        )
        if is_verified:
            try:
                import proof_crypto
                import proof_service
                proof_service.mint_understanding_proof(
                    topic=topic,
                    title="%s: %s" % (kind, topic),
                    claim_kind="teachback",
                    rubric_hash=proof_crypto.sha256_hex(lesson)[:32],
                    transcript_snapshot=text[:1200],
                    score=float(score),
                    grader_type="pi",
                    stability_days=7.0,
                )
            except Exception:
                pass
        phrase = ""
        if isinstance(lesson.get("phrase"), str):
            phrase = lesson.get("phrase")
        if not phrase and isinstance(data.get("phrase"), str):
            phrase = data.get("phrase")
        if phrase:
            prefs = _add_phrase(phrase)
        else:
            prefs = _load_prefs()
    state = _save_state(sid, state)
    updated_path = None
    if score >= 70:
        try:
            updated_path = _record_teachback_path(sid, topic, text)
            self_note = {"session_id": sid or "", "message_id": mid or "", "topic": topic,
                         "title": _clean_text(lesson.get("objective") or topic, 140),
                         "status": "solid", "quote": _clean_text(text, 180)}
            companion.handle_action({"action": "self_assess", **self_note})
            companion.sync_last_session(sid, state=state, prefs=prefs,
                                        path=updated_path or _session_path(sid), lesson=lesson)
        except Exception:
            pass
    body = {"ok": True}
    body.update(result)
    body["proof_awarded"] = proof_awarded
    if proof:
        body["proof"] = proof
    body["topic"] = topic
    if updated_path is not None:
        body["learning_path"] = updated_path
    handler._send(200, body)


def _viva_openers(lesson: Dict[str, Any], topic: str) -> List[str]:
    viva = lesson.get("viva") if isinstance(lesson.get("viva"), dict) else {}
    openers = viva.get("openers") if isinstance(viva.get("openers"), list) else []
    out = [_clean_text(o, 240) for o in openers if isinstance(o, str) and o.strip()][:5]
    if out:
        return out
    focus = topic or _clean_text(viva.get("topic") or lesson.get("objective") or "this idea", 100)
    return [
        "Convince me that %s." % focus,
        "What if one assumption behind %s changed?" % focus,
        "Where does %s break or stop working?" % focus,
    ]


def _act_viva_start(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    state = _load_state(sid)
    lesson = _lesson_for(state, mid, data.get("lesson"))
    viva = lesson.get("viva") if isinstance(lesson.get("viva"), dict) else {}
    topic = _clean_text(data.get("topic") or viva.get("topic") or lesson.get("objective") or "", 140) or "this topic"
    openers = _viva_openers(lesson, topic)
    opener = openers[0]
    used_fallback = False
    if not (isinstance(viva.get("openers"), list) and viva.get("openers")):
        payload = {"kind": "viva", "topic": topic, "lesson": lesson, "message_id": mid}
        fallback = {"question": opener, "openers": openers, "topic": topic}
        parsed, used_fallback = _coach_llm("viva", payload, fallback)
        q = parsed.get("question") or parsed.get("opener") or ""
        if isinstance(q, str) and q.strip():
            opener = _clean_text(q, 300)
        if isinstance(parsed.get("openers"), list) and parsed["openers"]:
            cand = [_clean_text(x, 240) for x in parsed["openers"] if isinstance(x, str) and x.strip()]
            if cand:
                openers = cand[:5]
                if opener not in openers:
                    openers[0] = opener
    state["viva"] = {
        "topic": topic,
        "openers": openers,
        "answers": [],
        "current": opener,
        "done": False,
        "started_at": _now_iso(),
    }
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "question": opener, "opener": opener, "openers": openers, "topic": topic,
        "turn": 0, "total": 3, "done": False, "fallback": used_fallback,
    })


def _act_viva_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    text = _need_text(data, "text", "text", 3000)
    state = _load_state(sid)
    viva = state.get("viva")
    if not isinstance(viva, dict) or not viva.get("topic"):
        raise ValueError("no active viva; start one first")
    answers = viva.get("answers") if isinstance(viva.get("answers"), list) else []
    answers = list(answers) + [text]
    turn = len(answers)
    openers = viva.get("openers") if isinstance(viva.get("openers"), list) else []
    topic = _clean_text(viva.get("topic") or "this topic", 120)
    local_score = max(35, min(100, 45 + min(30, len(text.split()) * 2) + min(15, len(_token_set(text) & _token_set(topic)) * 5)))
    done = turn >= 3
    next_opener = openers[min(turn, len(openers) - 1)] if openers else "What if the situation changed?"
    local = {
        "score": local_score,
        "verdict": "solid" if local_score >= 70 else "getting there" if local_score >= 50 else "needs a sharper claim",
        "feedback": "You gave a clear answer. Add one reason and one boundary case." if local_score >= 60 else "Add one concrete reason and one example.",
        "question": "" if done else next_opener,
        "strengths": ["You responded directly."],
        "gap": "Add a limit or counterexample.",
        "accuracy": local_score,
        "depth": max(30, local_score - 8),
        "responsiveness": min(100, local_score + 5),
    }
    payload = {
        "kind": "viva_next", "topic": topic, "answers": answers, "text": text,
        "question_index": turn - 1, "openers": openers, "final": done,
    }
    parsed, used_fallback = _coach_llm("viva_next", payload, local)
    merged = dict(local)
    for k, v in parsed.items():
        if v not in (None, "", [], {}):
            merged[k] = v
    question = _clean_text(merged.get("question") or "", 300) if not done else ""
    if not done and not question:
        question = next_opener
    if done and question.lower() == next_opener.lower():
        question = ""
    accuracy = merged.get("accuracy", local["accuracy"])
    depth = merged.get("depth", local["depth"])
    responsiveness = merged.get("responsiveness", local["responsiveness"])
    try:
        accuracy = int(round(float(accuracy)))
        depth = int(round(float(depth)))
        responsiveness = int(round(float(responsiveness)))
    except (TypeError, ValueError):
        accuracy, depth, responsiveness = local["accuracy"], local["depth"], local["responsiveness"]
    viva["answers"] = answers
    viva["current"] = question
    viva["done"] = done
    state["viva"] = viva
    prefs = _load_prefs()
    raw_score = merged.get("score", local_score)
    try:
        viva_score = max(0, min(100, int(round(float(raw_score)))))
    except (TypeError, ValueError):
        viva_score = local_score
    body: Dict[str, Any] = {
        "done": done,
        "turn": turn,
        "total": 3,
        "feedback": _clean_text(merged.get("feedback") or local["feedback"], 400),
        "verdict": _clean_text(merged.get("verdict") or local["verdict"], 200),
        "score": viva_score,
        "next_question": question,
        "question": question,
        "fallback": used_fallback,
    }
    if done and not used_fallback and viva_score >= 70:
        try:
            import proof_crypto
            import proof_service
            signed_viva = proof_service.mint_understanding_proof(
                topic=topic,
                title="Viva defense: " + topic,
                claim_kind="viva",
                rubric_hash=proof_crypto.sha256_hex(openers)[:32],
                transcript_snapshot="\n".join(str(a)[:350] for a in answers[-3:]),
                score=float(viva_score),
                grader_type="pi",
                stability_days=10.0,
            )
            body["signed_proof"] = signed_viva
        except Exception:
            pass
    if done:
        body["final_verdict"] = {
            "accuracy": accuracy,
            "depth": depth,
            "responsiveness": responsiveness,
            "verdict": body["verdict"],
        }
        body["accuracy"] = accuracy
        body["depth"] = depth
        body["responsiveness"] = responsiveness
    _finish(handler, sid, state, prefs, body)


def _act_step_check(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    problem = _need_text(data, "problem", "problem", 1000)
    step = _need_text(data, "step", "step", 1000)
    previous = _str_list(data.get("previous"), "previous", max_items=20, limit=600)
    current_index = _int_field(data, "current_index", default=0, lo=0, hi=50)
    mid = _opt_mid(data)
    if "lesson" in data and data.get("lesson") is not None and not isinstance(data.get("lesson"), dict):
        raise ValueError("lesson must be an object")
    state = _load_state(sid)
    lessons_map = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    has_server_lesson = bool(mid is not None and isinstance(lessons_map.get(str(mid)), dict))
    lesson = _lesson_for(state, mid, data.get("lesson"))
    expected = ""
    for key in ("expected", "answer", "step_answer"):
        val = lesson.get(key)
        if isinstance(val, str) and val.strip():
            expected = _clean_text(val, 300)
            break
    if not expected:
        cloze = lesson.get("cloze") if isinstance(lesson.get("cloze"), dict) else {}
        before = _clean_text(cloze.get("before") or "", 160).lower()
        if before and isinstance(cloze.get("answer"), str) and before in problem.lower():
            expected = _clean_text(cloze.get("answer"), 300)
    if not expected and not has_server_lesson:
        for key in ("expected", "answer"):
            if isinstance(data.get(key), str) and data.get(key).strip():
                expected = _clean_text(data.get(key), 300)
                break
    accept = data.get("accept") if isinstance(data.get("accept"), list) else None
    if has_server_lesson and accept:
        # Stored rubrics may carry their own accepted alternatives; never widen
        # the accepted set from the client when a server lesson exists.
        server_accept = lesson.get("accept") if isinstance(lesson.get("accept"), list) else None
        accept = server_accept
    if expected:
        g = _safe_grade_short(step, expected, accept)
        accepted = bool(g.get("correct"))
        feedback = g.get("feedback") or ("That step fits." if accepted else "That step does not match the expected move yet.")
        why = "This step should match the key idea: " + expected[:160] + "."
        next_text = "Write the next step." if accepted else "Name the rule you will use first, then try again."
    else:
        ptoks = _token_set(problem)
        stoks = _token_set(step)
        overlap = stoks & ptoks
        has_num = bool(re.search(r"\d", step))
        words = re.findall(r"[A-Za-z0-9']+", step)
        accepted = len(words) >= 2 and bool(overlap or has_num or len(words) >= 5)
        if accepted:
            feedback = "This step connects to the problem. Check signs and units, then continue."
            why = "It uses information or quantities from the problem."
            next_text = "Write the next step."
        else:
            feedback = "This step does not clearly connect to the problem yet. Name the quantity or rule you are using."
            why = "A useful step follows from the given quantities or a stated rule."
            next_text = "Try one smaller step: write the rule you will use first."
    local = {"accepted": accepted, "feedback": feedback, "why": why, "next": next_text}
    payload = {
        "problem": problem, "step": step, "previous": previous, "lesson": lesson,
        "current_index": current_index, "expected": expected, "message_id": mid,
    }
    parsed, used_fallback = _coach_llm("step", payload, local)
    acc_raw = parsed.get("accepted", local["accepted"])
    acc_bool = _coerce_bool(acc_raw)
    if acc_bool is None:
        acc_bool = bool(acc_raw)
    out_feedback = _clean_text(parsed.get("feedback") or local["feedback"], 400)
    out_why = _clean_text(parsed.get("why") or local["why"], 400)
    out_next = _clean_text(parsed.get("next") or "", 300)
    if not out_next:
        out_next = next_text
    if mid is not None:
        board = state.get("board") if isinstance(state.get("board"), dict) else {}
        board = dict(board)
        entry = board.get(mid) if isinstance(board.get(mid), dict) else {}
        entry = dict(entry)
        entry["problem"] = problem
        entry["current_index"] = current_index
        steps = entry.get("steps") if isinstance(entry.get("steps"), list) else []
        steps = list(steps) + [{
            "index": current_index, "step": step[:400], "accepted": acc_bool,
            "feedback": out_feedback, "why": out_why, "at": _now_iso(),
        }]
        entry["steps"] = steps[-40:]
        board[mid] = entry
        state["board"] = board
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "accepted": acc_bool, "feedback": out_feedback, "why": out_why,
        "next": out_next, "fallback": used_fallback, "current_index": current_index,
    })


def _act_fading_check(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    answer = _need_text(data, "answer", "answer", 1000)
    expected = _need_text(data, "expected", "expected", 400)
    mid = _opt_mid(data)
    accept = data.get("accept")
    if accept is not None and (not isinstance(accept, list) or any(not isinstance(x, str) for x in accept)):
        raise ValueError("accept must be a list of strings")
    grade = _safe_grade_short(answer, expected, accept)
    state = _load_state(sid)
    at = _now_iso()
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    stats["fading_last"] = {
        "correct": bool(grade.get("correct")), "expected": expected,
        "message_id": mid, "at": at,
    }
    state["stats"] = stats
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "correct": bool(grade.get("correct")),
        "expected": grade.get("expected") or expected,
        "feedback": grade.get("feedback") or "",
        "message_id": mid,
    })


def _grade_rung_item(item: Dict[str, Any], answer: Any) -> Dict[str, Any]:
    kind = str(item.get("kind") or "short")
    options = item.get("options") if isinstance(item.get("options"), list) else []
    text_answer = _clean_text(answer, 800) if isinstance(answer, str) else str(answer)
    item_id = item.get("item_id")
    selected: Optional[int] = None
    if isinstance(answer, int) and not isinstance(answer, bool):
        selected = answer
    elif isinstance(answer, str):
        a = answer.strip()
        if re.fullmatch(r"\d{1,2}", a):
            selected = int(a)
        elif len(a) == 1 and a.upper() in "ABCD":
            selected = ord(a.upper()) - ord("A")
        elif options:
            al = re.sub(r"\s+", " ", a.lower())
            for i, o in enumerate(options):
                if re.sub(r"\s+", " ", str(o).lower()) == al:
                    selected = i
                    break
    correct = False
    correct_answer = ""
    explanation = _clean_text(item.get("explanation") or "", 300)
    micro = ""
    # DB-backed quiz item: use the server review grader when we can map a choice.
    if kind == "quiz" and isinstance(item_id, int) and selected is not None and 0 <= selected <= 3:
        try:
            res = history_db.review_quiz_answer(item_id, selected)
            if isinstance(res, dict):
                correct = bool(res.get("correct"))
                correct_answer = _clean_text(res.get("correct_text") or res.get("correct_answer") or "", 200)
                explanation = _clean_text(res.get("explanation") or explanation, 300)
        except Exception:
            pass
        if not correct_answer and isinstance(item.get("answer"), int) and not isinstance(item.get("answer"), bool):
            correct_answer = str(item.get("answer"))
    elif item.get("accept"):
        accept = [str(x) for x in item.get("accept") if str(x).strip()]
        expected = _clean_text(accept[0] if accept else item.get("answer_text") or "", 300)
        g = _safe_grade_short(text_answer, expected, accept)
        correct = bool(g.get("correct"))
        correct_answer = expected
    elif kind == "quiz" and isinstance(item.get("answer"), int) and not isinstance(item.get("answer"), bool):
        ans_idx = item.get("answer")
        correct = selected is not None and selected == ans_idx
        correct_answer = str(options[ans_idx]) if 0 <= ans_idx < len(options) else str(ans_idx)
    elif item.get("answer_text"):
        expected = _clean_text(item.get("answer_text"), 300)
        g = _safe_grade_short(text_answer, expected)
        correct = bool(g.get("correct"))
        correct_answer = expected
    else:
        correct = len(_tokens(text_answer)) >= 2
        correct_answer = ""
    if not correct:
        if explanation:
            micro = "Quick reset: " + explanation + " Try one small example before moving on."
        elif correct_answer:
            micro = "Quick reset: focus on the main idea: " + correct_answer + ". Try one small example before moving on."
        else:
            micro = "Quick reset: slow down and name one idea in your own words before trying again."
    return {
        "correct": bool(correct), "correct_answer": correct_answer,
        "explanation": explanation, "micro_reteach": micro if not correct else "",
    }


def _act_rung_start(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    topic = _opt_text(data, "topic", 140)
    state = _load_state(sid)
    path = _session_path(sid)
    queue: List[Dict[str, Any]] = []
    try:
        res = history_db.review_queue(mode="all", limit=20)
        items = res.get("items") if isinstance(res, dict) and isinstance(res.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            prompt = _clean_text(it.get("prompt") or "", 400)
            if not prompt:
                continue
            it_topic = str(it.get("topic") or "General")
            if topic and topic.lower() not in it_topic.lower() and topic.lower() not in prompt.lower():
                continue
            queue.append({
                "prompt": prompt,
                "kind": it.get("kind") or "quiz",
                "item_id": it.get("item_id") if isinstance(it.get("item_id"), int) else it.get("id"),
                "options": [str(o) for o in (it.get("options") or [])][:6] if isinstance(it.get("options"), list) else [],
                "answer_text": str(it.get("answer_text") or ""),
                "topic": it_topic,
                "explanation": "",
            })
            if len(queue) >= 8:
                break
    except Exception:
        queue = []
    lesson = _lesson_for(state, None)
    if not queue:
        queue = _fallback_rung_questions(state, lesson, path, topic)
        if topic:
            for qu in queue:
                qu["topic"] = topic
    if not queue:
        raise ValueError("no questions available for the rung ladder")
    queue = queue[:10]
    state["rung"] = {
        "level": 1, "streak": 0, "queue": queue, "index": 0,
        "topic": topic, "done": False, "started_at": _now_iso(),
    }
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "level": 1, "streak": 0, "index": 0, "total": len(queue),
        "question": _public_rung_question(queue[0]), "current": _public_rung_question(queue[0]),
        "done": False, "topic": topic,
    })


def _act_rung_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    index = _int_field(data, "index", lo=0)
    if "answer" not in data or data.get("answer") is None:
        raise ValueError("answer is required")
    answer = data.get("answer")
    if isinstance(answer, bool) or not isinstance(answer, (int, float, str)):
        raise ValueError("answer must be text or an option number")
    if isinstance(answer, str) and not answer.strip():
        raise ValueError("answer is required")
    if isinstance(answer, float):
        if not answer.is_integer():
            raise ValueError("answer must be text or an option number")
        answer = int(answer)
    state = _load_state(sid)
    rung = state.get("rung")
    if not isinstance(rung, dict) or not isinstance(rung.get("queue"), list) or not rung.get("queue"):
        raise ValueError("no active rung ladder; start one first")
    queue = rung["queue"]
    if index >= len(queue):
        raise ValueError("index is out of range")
    item = queue[index]
    if not isinstance(item, dict):
        raise ValueError("invalid rung item")
    grade = _grade_rung_item(item, answer)
    correct = bool(grade.get("correct"))
    try:
        level = int(rung.get("level") or 1)
    except (TypeError, ValueError):
        level = 1
    try:
        streak = int(rung.get("streak") or 0)
    except (TypeError, ValueError):
        streak = 0
    level = max(1, min(5, level))
    if correct:
        streak += 1
        if streak >= 2:
            level = min(5, level + 1)
            streak = 0
    else:
        level = max(1, level - 1)
        streak = 0
    next_index = index + 1
    done = next_index >= len(queue)
    next_item = None if done else _public_rung_question(queue[next_index])
    rung["level"] = level
    rung["streak"] = streak
    rung["index"] = next_index
    rung["done"] = done
    state["rung"] = rung
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "correct": correct,
        "correct_answer": grade.get("correct_answer") or "",
        "explanation": grade.get("explanation") or "",
        "micro_reteach": grade.get("micro_reteach") or "",
        "level": level,
        "streak": streak,
        "next": next_item,
        "done": done,
        "index": next_index,
        "total": len(queue),
    })


def _split_beats(text: str) -> List[str]:
    raw = _clean_text(text, 8000)
    raw = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", raw, flags=re.MULTILINE)
    chunks: List[str] = []
    for line in re.split(r"[\r\n]+", raw):
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"(?<=[.!?])\s+", line)
        chunks.extend([p.strip() for p in parts if p.strip()])
    beats: List[str] = []
    for c in chunks:
        c = _clean_text(c, 80)
        if c:
            beats.append(c)
    if len(beats) < 2:
        words = raw.split()
        if len(words) >= 2:
            mid = max(1, len(words) // 2)
            beats = [(" ".join(words[:mid]) [:80]).strip(), (" ".join(words[mid:]) [:80]).strip()]
        else:
            one = _clean_text(raw, 40)
            beats = [one or "The first idea", "The next step"]
    seen = []
    for b in beats:
        if b not in seen:
            seen.append(b[:80])
    return seen[:5]


def _act_lost_triage(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    text = _need_text(data, "text", "text", 8000)
    beats = _split_beats(text)
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "beats": beats, "count": len(beats),
    }, save=False)


def _act_microscope_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if "answer" not in data or data.get("answer") is None:
        raise ValueError("answer is required")
    raw = data.get("answer")
    mid = _opt_mid(data)
    probe = _opt_text(data, "probe", 300)
    state = _load_state(sid)
    lesson = _lesson_for(state, mid)
    mc = lesson.get("misconception") if isinstance(lesson.get("misconception"), dict) else {}
    probe_text = probe or _clean_text(mc.get("probe") or "", 240)
    wrong = _clean_text(data.get("wrong") or mc.get("wrong") or "", 240)
    right = _clean_text(data.get("right") or mc.get("right") or "", 240)
    if not probe_text:
        probe_text = _clean_text(mc.get("probe") or (probe or ""), 240)
    resolved = _coerce_bool(raw)
    if resolved is None and isinstance(raw, str) and right:
        atoks = _token_set(raw)
        rtoks = _token_set(right)
        overlap = len(atoks & rtoks)
        resolved = bool(atoks and rtoks and overlap >= max(1, (len(rtoks) + 1) // 2))
    if resolved is None and isinstance(raw, str) and probe and not probe.endswith("?") and not right:
        g = _safe_grade_short(raw, probe)
        resolved = bool(g.get("correct"))
    if resolved is None and isinstance(raw, str):
        resolved = len(_tokens(raw)) >= 1 and any(
            w in _clean_text(raw, 300).lower()
            for w in ("because", "so ", "explain", "correct", "right", "yes", "means", "first")
        ) and len(_tokens(raw)) >= 2
    if resolved is None:
        raise ValueError("answer must be text or a boolean")
    if "correct" in data:
        cb = _coerce_bool(data.get("correct"))
        if cb is None:
            raise ValueError("correct must be a boolean")
        resolved = cb
    wrong = wrong or _clean_text(probe_text or "Current misconception", 240)
    right = right or _clean_text(probe_text or "Use the correct model", 240)
    topic = _clean_text(data.get("topic") or "", 80)
    box: Dict[str, Any] = {"count": 0}

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        ledger = cur.get("misconceptions")
        if not isinstance(ledger, list):
            ledger = []
        ledger = [dict(x) for x in ledger if isinstance(x, dict)]
        at = _now_iso()
        target = None
        for entry in reversed(ledger):
            if probe_text and (
                str(entry.get("probe") or "").strip().lower() == probe_text.lower()
                or str(entry.get("wrong") or "").strip().lower() == probe_text.lower()
                or str(entry.get("wrong") or "").strip().lower() == wrong.lower()
            ):
                target = entry
                break
            if not probe_text and not entry.get("resolved"):
                target = entry
                break
        if target is None:
            target = {
                "id": _new_id("mis", [str(x.get("id") or "") for x in ledger]),
                "wrong": wrong,
                "right": right,
                "probe": probe_text,
                "topic": topic,
                "count": 0,
                "first_at": at,
                "last_at": at,
                "resolved": False,
            }
            ledger.append(target)
        else:
            if wrong:
                target["wrong"] = wrong
            if right:
                target["right"] = right
            if probe_text:
                target["probe"] = probe_text
        if resolved:
            target["resolved"] = True
            target["last_at"] = at
            if not target.get("first_at"):
                target["first_at"] = at
        else:
            target["resolved"] = False
            target["count"] = int(target.get("count") or 0) + 1
            target["first_at"] = target.get("first_at") or at
            target["last_at"] = at
        cur["misconceptions"] = ledger[-50:]
        box["count"] = len(cur["misconceptions"])
        return cur

    prefs = _mutate_prefs(mutate)
    state["misconceptions"] = prefs.get("misconceptions") if isinstance(prefs.get("misconceptions"), list) else state.get("misconceptions", [])
    state = _save_state(sid, state)
    body = {
        "ok": True, "resolved": bool(resolved),
        "ledger_count": int(box["count"] or len(prefs.get("misconceptions") or [])),
    }
    handler._send(200, body)


# ---------------------------------------------------------------------------
# Action handlers: visual learning
# ---------------------------------------------------------------------------
def _act_hotspot_explain(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    part = _need_text(data, "part", "part", 200)
    context = _opt_text(data, "context", 2400)
    payload = {"part": part, "context": context, "session_id": sid}
    context_bit = context[:160] if context else "the diagram"
    fallback = {
        "title": part,
        "explanation": "This part is %s. In this diagram it helps you see how the main idea is put together. Context: %s." % (part, context_bit),
        "why": "It matters because naming this part lets you explain the diagram in your own words and spot what changes when it moves.",
    }
    parsed, used_fallback = _coach_llm("hotspot", payload, fallback)
    title = _clean_text(parsed.get("title") or fallback["title"], 160)
    explanation = _clean_text(parsed.get("explanation") or parsed.get("text") or fallback["explanation"], 800)
    why = _clean_text(parsed.get("why") or fallback["why"], 500)
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "title": title, "explanation": explanation, "why": why,
        "part": part, "fallback": used_fallback,
    }, save=False)


def _visual_answer_correct(lesson: Dict[str, Any], kind: str, answer: Any, detail: str) -> bool:
    """Derive correctness from the stored server lesson, never from client flags."""
    visual = lesson.get("visual") if isinstance(lesson, dict) else None
    if not isinstance(visual, dict):
        return False
    detail_low = str(detail or "").strip().lower()
    if kind == "predict":
        if detail_low == "scrub":
            gate = visual.get("predict") if isinstance(visual.get("predict"), dict) else None
        elif detail_low.endswith("_lab") or detail_low == "lab":
            gate = visual.get("lab") if isinstance(visual.get("lab"), dict) else None
        else:
            gate = visual.get("predict") if isinstance(visual.get("predict"), dict) else None
            if gate is None and isinstance(visual.get("lab"), dict):
                gate = visual.get("lab")
        if not isinstance(gate, dict):
            return False
        expected = gate.get("answer")
        options = gate.get("options") if isinstance(gate.get("options"), list) else gate.get("predict")
        if isinstance(expected, bool) or not isinstance(expected, int):
            return False
        if isinstance(answer, bool):
            return False
        if isinstance(answer, int):
            return answer == expected
        if isinstance(answer, str) and isinstance(options, list):
            try:
                idx = int(answer.strip())
                return idx == expected
            except (TypeError, ValueError):
                return bool(options) and 0 <= expected < len(options) and answer.strip() == str(options[expected])
        return False
    if kind == "whatif":
        whatif = visual.get("whatif") if isinstance(visual.get("whatif"), dict) else None
        if not isinstance(whatif, dict):
            return False
        expected = whatif.get("answer")
        if isinstance(expected, bool) or not isinstance(expected, int):
            return False
        if isinstance(answer, bool):
            return False
        if isinstance(answer, int):
            return answer == expected
        if isinstance(answer, str):
            try:
                return int(answer.strip()) == expected
            except (TypeError, ValueError):
                outcomes = whatif.get("outcomes") if isinstance(whatif.get("outcomes"), list) else []
                return bool(outcomes) and 0 <= expected < len(outcomes) and answer.strip().lower() == str(outcomes[expected]).strip().lower()
        return False
    if kind == "scrub":
        steps = visual.get("steps") if isinstance(visual.get("steps"), list) else []
        return bool(steps) and str(answer).strip().lower() in ("completed", "complete", "done")
    if kind == "lab":
        lab = visual.get("lab") if isinstance(visual.get("lab"), dict) else None
        if not isinstance(lab, dict):
            return False
        is_order = (detail_low == "order" or detail_low.startswith("order:") or " | order" in detail_low)
        if is_order or str(lab.get("kind") or "").strip().lower() == "order":
            raw_items = lab.get("items") if isinstance(lab.get("items"), list) else []
            items = []
            for it in raw_items:
                if isinstance(it, dict):
                    it = it.get("label") or it.get("text") or it.get("name") or ""
                txt = str(it).strip()
                if txt:
                    items.append(txt)
            if not items:
                return False
            expected = "order: " + " > ".join(items)
            norm = lambda v: re.sub(r"\s+", " ", str(v or "").strip()).lower()
            return norm(answer) == norm(expected)
        # Other lab readouts are exploratory state captures, not scored answers.
        return False
    return False


def _act_visual_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    kind = data.get("kind")
    if not isinstance(kind, str) or kind.strip().lower() not in _VISUAL_KINDS:
        raise ValueError("kind must be whatif, predict, scrub or lab")
    kind = kind.strip().lower()
    if "answer" not in data or data.get("answer") is None:
        raise ValueError("answer is required")
    answer = data.get("answer")
    if isinstance(answer, str) and not answer.strip():
        raise ValueError("answer is required")
    if isinstance(answer, (dict,)) or (isinstance(answer, list) and not answer):
        raise ValueError("answer must be a value or non-empty list")
    if "correct" in data and data.get("correct") is not None:
        if _coerce_bool(data.get("correct")) is None:
            raise ValueError("correct must be a boolean")
    detail = _opt_text(data, "detail", 300)
    state = _load_state(sid)
    lessons = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    lesson: Dict[str, Any] = {}
    mid = _opt_mid(data) if "message_id" in data else None
    if mid is not None and isinstance(lessons.get(str(mid)), dict):
        lesson = lessons.get(str(mid)) or {}
    else:
        for entry in reversed(list(lessons.values())):
            if isinstance(entry, dict):
                lesson = entry
                break
    correct_val = _visual_answer_correct(lesson, kind, answer, detail)
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    vis = stats.get("visual_answers") if isinstance(stats.get("visual_answers"), dict) else {}
    vis = dict(vis)
    vis[kind] = int(vis.get(kind) or 0) + 1
    stats["visual_answers"] = vis
    state["stats"] = stats
    proof_awarded = False
    prefs = _load_prefs()
    if correct_val:
        topic = _opt_text(data, "topic", 100) or ("Visual: " + kind)
        title = detail or (kind + " check")
        proof, proof_awarded, prefs = _add_proof(
            topic, title, detail or str(answer),
            verified=True, trust_tier="server_graded", origin="visual_answer:" + kind,
            rubric_source="server",
        )
    state = _save_state(sid, state)
    handler._send(200, {
        "ok": True, "correct": bool(correct_val), "recorded": True,
        "proof_awarded": proof_awarded, "kind": kind,
    })


def _normalize_mnemonic_items(raw: Any) -> List[Dict[str, str]]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("items must be a non-empty list")
    out: List[Dict[str, str]] = []
    for item in raw[:12]:
        if isinstance(item, str):
            label = _clean_text(item, 120)
            if label:
                out.append({"label": label, "detail": ""})
        elif isinstance(item, dict):
            label = _clean_text(item.get("label") or item.get("text") or "", 120)
            if not label:
                raise ValueError("each item needs a label")
            out.append({"label": label, "detail": _clean_text(item.get("detail") or "", 220)})
        else:
            raise ValueError("items must be strings or objects with label")
    if not out:
        raise ValueError("items must be a non-empty list")
    return out


def _act_mnemonic_save(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    scene = _need_text(data, "scene", "scene", 800)
    items = _normalize_mnemonic_items(data.get("items"))
    state = _load_state(sid)
    mnemonic = {"id": _new_id("mn", [str(x.get("id") or "") for x in state.get("mnemonics", []) if isinstance(x, dict)]),
                "scene": scene, "items": items, "at": _now_iso()}
    existing = state.get("mnemonics") if isinstance(state.get("mnemonics"), list) else []
    existing = [x for x in existing if isinstance(x, dict)]
    existing.append(mnemonic)
    state["mnemonics"] = existing[-10:]
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "saved": state["mnemonics"], "mnemonics": state["mnemonics"], "mnemonic": mnemonic,
    })


def _act_mnemonic_check(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    terms = _str_list(data.get("terms"), "terms", required=True, max_items=30, limit=120)
    if "said" not in data or not isinstance(data.get("said"), str):
        raise ValueError("said must be a string")
    said = _clean_text(data.get("said"), 4000).lower()
    said_toks = _token_set(said)
    covered = []
    missed = []
    for term in terms:
        tl = term.lower()
        tt = _token_set(term)
        hit = tl in said or (bool(tt) and tt.issubset(said_toks))
        (covered if hit else missed).append(term)
    score = int(round(100.0 * len(covered) / len(terms))) if terms else 0
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "score": score, "covered": covered, "missed": missed,
    }, save=False)


def _act_label_quiz_result(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    correct = _int_field(data, "correct", lo=0, hi=10000)
    total = _int_field(data, "total", lo=1, hi=10000)
    if correct > total:
        raise ValueError("correct must not exceed total")
    missed = _str_list(data.get("missed"), "missed", max_items=50, limit=120)
    accuracy = round(100.0 * correct / total, 1) if total else 0.0
    state = _load_state(sid)
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    stats = dict(stats)
    label = stats.get("label_quiz") if isinstance(stats.get("label_quiz"), dict) else {}
    label = dict(label)
    label["attempts"] = int(label.get("attempts") or 0) + 1
    label["correct"] = int(label.get("correct") or 0) + correct
    label["total"] = int(label.get("total") or 0) + total
    label["last_accuracy"] = accuracy
    label["missed"] = missed[:20]
    stats["label_quiz"] = label
    state["stats"] = stats
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"accuracy": accuracy, "stats": label})


def _margins(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = state.get("margins")
    return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def _act_margin_add(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    quote = _need_text(data, "quote", "quote", 1200)
    note = _opt_text(data, "note", 600) if "note" not in data else data.get("note")
    if not isinstance(note, str):
        raise ValueError("note must be a string")
    note = _clean_text(note, 600)
    state = _load_state(sid)
    margins = _margins(state)
    mid = _new_id("m", [str(x.get("id") or "") for x in margins])
    item = {"id": mid, "quote": quote, "note": note, "session_id": sid or "", "at": _now_iso()}
    margins.append(item)
    state["margins"] = margins[-200:]
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"id": mid, "margin": item, "margins": state["margins"]})


def _act_margin_delete(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw_id = data.get("id")
    if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()) or isinstance(raw_id, bool):
        raise ValueError("id is required")
    mid = str(raw_id).strip()
    state = _load_state(sid)
    margins = _margins(state)
    remaining = [x for x in margins if str(x.get("id") or "") != mid]
    if len(remaining) == len(margins):
        raise LookupError("margin note not found")
    state["margins"] = remaining
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"id": mid, "deleted": True, "margins": remaining})


def _act_margin_list(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    _finish(handler, sid, state, _load_prefs(), {"margins": _margins(state)}, save=False)


def _act_tricky_add(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    word = _need_text(data, "word", "word", 60)
    state = _load_state(sid)
    prefs_now = _load_prefs()
    base: List[str] = []
    seen = set()
    for source in (state.get("tricky_words"), prefs_now.get("tricky_words")):
        if isinstance(source, list):
            for entry in source:
                w = _clean_text(entry, 60)
                if w and w.casefold() not in seen:
                    seen.add(w.casefold())
                    base.append(w)
    if word.casefold() not in seen:
        base.append(word)
    words = base[-80:]
    state["tricky_words"] = words

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur["tricky_words"] = words
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, state, prefs, {"word": word, "tricky_words": words})


def _tricky_merged(state: Dict[str, Any], prefs: Dict[str, Any]) -> List[str]:
    base: List[str] = []
    seen = set()
    for source in (state.get("tricky_words"), prefs.get("tricky_words")):
        if isinstance(source, list):
            for entry in source:
                w = _clean_text(entry, 60)
                if w and w.casefold() not in seen:
                    seen.add(w.casefold())
                    base.append(w)
    return base[-80:]


def _act_tricky_list(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"tricky_words": _tricky_merged(state, prefs)}, save=False)


def _act_tricky_clear(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    state["tricky_words"] = []

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur["tricky_words"] = []
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, state, prefs, {"tricky_words": []})


def _validate_questions_list(raw: Any, key: str, *, max_items: int = 10) -> List[Any]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("%s must be a non-empty list" % key)
    out = []
    for item in raw[:max_items]:
        if isinstance(item, str):
            c = _clean_text(item, 600)
            if not c:
                raise ValueError("%s must not contain empty questions" % key)
            out.append(c)
        elif isinstance(item, dict):
            txt = _question_text(item)
            if not txt:
                raise ValueError("%s items need a question or prompt" % key)
            copy_item = dict(item)
            copy_item["prompt"] = txt
            out.append(copy_item)
        else:
            raise ValueError("%s must contain strings or objects" % key)
    return out


def _act_swap_create(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    topic = _need_text(data, "topic", "topic", 140)
    questions = _validate_questions_list(data.get("questions"), "questions", max_items=6)
    mine = data.get("mine")
    if mine is not None and not isinstance(mine, (bool, str, list, dict)):
        raise ValueError("mine must be a simple value")
    code = uuid.uuid4().hex[:10].upper()
    question_texts = [_question_text(q) for q in questions]
    invite = {"code": code, "topic": topic, "questions": question_texts, "mine": mine, "at": _now_iso()}
    box: Dict[str, Any] = {}

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        invites = cur.get("swap_invites")
        if not isinstance(invites, list):
            invites = []
        invites = [x for x in invites if isinstance(x, dict) and x.get("code") != code]
        invites.append(invite)
        cur["swap_invites"] = invites[-10:]
        box["invites"] = cur["swap_invites"]
        return cur

    prefs = _mutate_prefs(mutate)
    link = "#zl-swap=" + code
    _finish(handler, sid, _load_state(sid), prefs, {
        "code": code, "link": link, "invite": invite, "topic": topic,
    }, save=False)


def _act_swap_grade(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    questions = _validate_questions_list(data.get("questions"), "questions", max_items=10)
    answers_raw = data.get("answers")
    if not isinstance(answers_raw, list) or not answers_raw:
        raise ValueError("answers must be a non-empty list")
    answers: List[str] = []
    for item in answers_raw[:10]:
        if isinstance(item, str):
            answers.append(_clean_text(item, 3000))
        elif isinstance(item, dict):
            val = item.get("text") if isinstance(item.get("text"), str) else item.get("answer")
            if not isinstance(val, str):
                raise ValueError("answers must be strings or objects with text")
            answers.append(_clean_text(val, 3000))
        else:
            raise ValueError("answers must be strings or objects with text")
    if len(answers) != len(questions):
        raise ValueError("answers must match questions")
    topic = _opt_text(data, "topic", 140) or "your questions"
    payload = {"topic": topic, "questions": questions, "answers": answers}
    local = _local_swap_grade(payload)
    parsed, used_fallback = _coach_llm("swap_grade", payload, local)
    results = local["results"]
    feedback = _clean_text(local["feedback"], 400)
    avg = local["average"]
    parsed_results = parsed.get("results") if isinstance(parsed.get("results"), list) else None
    if not parsed_results and isinstance(parsed.get("grades"), list):
        parsed_results = parsed["grades"]
    if isinstance(parsed_results, list) and parsed_results:
        merged_results = []
        for i, base in enumerate(results):
            p = parsed_results[i] if i < len(parsed_results) and isinstance(parsed_results[i], dict) else {}
            item = dict(base)
            for key in ("score", "verdict", "feedback", "covered", "missed"):
                if p.get(key) not in (None, "", []):
                    item[key] = p.get(key)
            try:
                item["score"] = max(0, min(100, int(round(float(item.get("score") or 0)))))
            except (TypeError, ValueError):
                item["score"] = 0
            item["feedback"] = _clean_text(item.get("feedback") or "", 400)
            item["verdict"] = _clean_text(item.get("verdict") or "", 120)
            for key in ("covered", "missed"):
                val = item.get(key)
                item[key] = [_clean_text(x, 120) for x in val if str(x).strip()][:6] if isinstance(val, list) else []
            merged_results.append(item)
        results = merged_results
        avg = round(sum(r["score"] for r in results) / len(results), 1) if results else avg
        parsed_fb = parsed.get("feedback") or parsed.get("overall")
        if isinstance(parsed_fb, str) and parsed_fb.strip():
            feedback = _clean_text(parsed_fb, 400)
    elif not used_fallback:
        parsed_fb = parsed.get("feedback") or parsed.get("overall")
        if isinstance(parsed_fb, str) and parsed_fb.strip():
            feedback = _clean_text(parsed_fb, 400)
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "results": results, "feedback": feedback, "average": avg,
        "topic": topic, "fallback": used_fallback, "private": True,
    }, save=False)


def _encode_postcard(payload: Dict[str, Any]) -> str:
    for name in ("encode_postcard", "postcard_encode", "postcard_encode_payload"):
        fn = getattr(chat_learning, name, None)
        if callable(fn):
            try:
                token = fn(payload)
                if isinstance(token, str) and token.strip():
                    return token.strip()
            except Exception:
                pass
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _act_postcard(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    text = _need_text(data, "text", "text", 4000)
    source = _opt_text(data, "source", 60) or "teachback"
    payload = _safe_call(getattr(chat_learning, "postcard_payload", None), None, text, source)
    if not isinstance(payload, dict) or not payload.get("v"):
        payload = {"v": "zlpostcard1", "text": text, "source": source, "at": _now_iso()}
    token = _encode_postcard(payload)
    link = "#zl-postcard=" + token
    entry = dict(payload)
    entry["link"] = link

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        key = _postcard_key(cur)
        cards = cur.get(key)
        if not isinstance(cards, list):
            cards = cur.get("postcards") if isinstance(cur.get("postcards"), list) else []
        cards = list(cards) + [entry]
        cur[key] = cards[-10:]
        if key != "postcards" and "postcards" in cur:
            cur["postcards"] = cur[key]
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, _load_state(sid), prefs, {
        "link": link, "payload": payload, "saved": True, "token": token,
    }, save=False)


# ---------------------------------------------------------------------------
# Action handlers: memory, prefs and spec
# ---------------------------------------------------------------------------
def _act_verify_set(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw_lang = data.get("lang") if data.get("lang") is not None else data.get("language")
    raw_level = data.get("level")
    persist = data.get("persist") is not False
    reset = data.get("reset") is True
    demand = _opt_text(data, "demand", 24)
    lang = ""
    if raw_lang is not None and not isinstance(raw_lang, str):
        raise ValueError("lang must be text")
    if isinstance(raw_lang, str):
        raw_clean = raw_lang.strip()
        if raw_clean.lower() in ("", "ask", "ask me", "ask me each time"):
            lang = ""
        elif raw_clean.lower() == "mix" or raw_clean.lower().startswith("surprise"):
            lang = "mix"
        else:
            lang = chat_learning.canonical_code_lang(raw_clean)
            if not lang:
                if raw_clean:
                    demand = raw_clean[:24]
                lang = ""
    level = ""
    if raw_level is not None:
        if not isinstance(raw_level, str):
            raise ValueError("level must be text")
        level = raw_level.strip().lower()
        if level not in chat_learning._CODE_LEVELS:
            raise ValueError("level must be intro, core or stretch")
    state = _load_state(sid)
    vstate = state.get("verify") if isinstance(state.get("verify"), dict) else {}
    prefs = _load_prefs()
    if not persist:
        if lang:
            vstate["lang_override"] = lang
        elif raw_lang is not None and not reset:
            vstate["lang_override"] = ""
        if level:
            vstate["level_override"] = level
        if reset:
            vstate["lang_override"] = ""
            vstate["level_override"] = ""
        state["verify"] = vstate
        _finish(handler, sid, state, prefs, {"code": prefs.get("code") or {}, "verify": vstate}, include_state=True, save=True)
        return

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        code = cur.get("code") if isinstance(cur.get("code"), dict) else {}
        code = dict(code)
        if reset:
            code["lang"] = ""
            code["level"] = "core"
            code["asked_at"] = ""
        else:
            if raw_lang is not None:
                code["lang"] = lang
                code["asked_at"] = _now_iso()
            if level:
                code["level"] = level
            if demand:
                demand_map = dict(code.get("demand") or {}) if isinstance(code.get("demand"), dict) else {}
                try:
                    demand_map[demand] = max(0, int(demand_map.get(demand) or 0)) + 1
                except Exception:
                    demand_map[demand] = 1
                code["demand"] = demand_map
        cur["code"] = code
        return cur

    prefs = _mutate_prefs(mutate)
    if raw_lang is not None:
        vstate["lang_override"] = ""
    if level:
        vstate["level_override"] = ""
    if reset:
        vstate["lang_override"] = ""
        vstate["level_override"] = ""
    state["verify"] = vstate
    _finish(handler, sid, state, prefs, {"code": prefs.get("code") or {}, "verify": vstate}, include_state=True, save=True)


def _act_prefs_set(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw = data.get("prefs")
    if not isinstance(raw, dict):
        raise ValueError("prefs must be an object")
    patch: Dict[str, Any] = {}
    for key, val in raw.items():
        if key not in _ALLOWED_PREFS:
            continue
        if key in _BOOL_PREFS:
            if not isinstance(val, bool):
                raise ValueError("%s must be a boolean" % key)
            patch[key] = val
        elif key in _STR_PREFS:
            if not isinstance(val, str):
                raise ValueError("%s must be a string" % key)
            patch[key] = _clean_text(val, 60)
        elif key in _DICT_PREFS:
            if not isinstance(val, dict):
                raise ValueError("%s must be an object" % key)
            try:
                encoded = json.dumps(val)
            except Exception:
                raise ValueError("%s must be a JSON object" % key)
            if len(encoded) > 6000:
                raise ValueError("%s is too large" % key)
            patch[key] = copy.deepcopy(val)
    if not patch:
        raise ValueError("no allowed preference keys")

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur.update(patch)
        if "heard_confirm" in patch:
            cur["heard_confirm"] = bool(patch["heard_confirm"])
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, _load_state(sid), prefs, {"prefs": _prefs_for_client(prefs), "updated": sorted(patch.keys())}, save=False)


def _act_spec_set(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    board = _need_text(data, "board", "board", 80)
    subject = _need_text(data, "subject", "subject", 80)
    tier = _opt_text(data, "tier", 80)
    date_s = _opt_text(data, "date", 20)
    if date_s:
        try:
            date.fromisoformat(date_s)
        except ValueError:
            raise ValueError("date must be YYYY-MM-DD")
    spec = {"board": board, "subject": subject, "tier": tier, "date": date_s}

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur["spec"] = spec
        return cur

    prefs = _mutate_prefs(mutate)
    mastery = _mastery()
    grade = _safe_spec_grade(prefs, mastery)
    body = {"ok": True}
    if isinstance(grade, dict):
        body.update(grade)
    body["spec"] = spec
    body["grade"] = grade
    body["result"] = grade
    handler._send(200, body)


def _act_why_this(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    mid = _opt_mid(data)
    state = _load_state(sid)
    ctx = []
    by_msg = state.get("context_by_message")
    if mid is not None and isinstance(by_msg, dict):
        val = by_msg.get(str(mid))
        if isinstance(val, list):
            ctx = val
    if not ctx:
        val = state.get("context_used")
        if isinstance(val, list):
            ctx = val
    clean = []
    for row in ctx[:20]:
        if isinstance(row, dict):
            clean.append({
                "kind": _clean_text(row.get("kind") or "", 60),
                "label": _clean_text(row.get("label") or "", 160),
                "detail": _clean_text(row.get("detail") or "", 300),
            })
        elif isinstance(row, str) and row.strip():
            clean.append({"kind": "", "label": _clean_text(row, 160), "detail": ""})
    _finish(handler, sid, state, _load_prefs(), {"context_used": clean, "message_id": mid}, save=False)


def _act_lookback(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    topic = _opt_text(data, "topic", 120)
    state = _load_state(sid)
    prefs = _load_prefs()
    data_out = None
    if sid:
        data_out = _safe_call(getattr(chat_learning, "lookback_data", None), None, sid, state, prefs, topic)
    if not isinstance(data_out, dict):
        data_out = _local_lookback(sid, state, prefs, topic)
    body = dict(data_out)
    body["ok"] = True
    body["lookback"] = data_out
    _finish(handler, sid, state, prefs, body, save=False)


def _sentence_split(text: str) -> List[str]:
    raw = _clean_text(text, 8000)
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", raw) if p.strip()]
    if len(parts) <= 1:
        parts = [p.strip() for p in re.split(r"[,;:]\s+", raw) if p.strip()]
    if not parts and raw:
        parts = [raw]
    return parts[:12]


def _act_rewrite(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    kind_raw = data.get("kind")
    if not isinstance(kind_raw, str) or kind_raw.strip().lower() != "straight_talk":
        raise ValueError("kind must be straight_talk")
    kind = kind_raw.strip().lower()
    text = _need_text(data, "text", "text", 8000)
    lang = "en"
    prefs = _load_prefs()
    payload = {"kind": kind, "text": text, "lang": lang, "session_id": sid}
    parts = _sentence_split(text)
    lines = [p[:220] for p in parts] or [text[:220]]
    result_text = "\n".join("%d. %s" % (i + 1, line) for i, line in enumerate(lines))
    fallback = {"result": result_text, "lines": lines, "flagged": []}
    parsed, used_fallback = _coach_llm("straight_talk", payload, fallback)
    p_lines = parsed.get("lines") if isinstance(parsed.get("lines"), list) else None
    if p_lines:
        lines = [_clean_text(x, 220) for x in p_lines if isinstance(x, str) and x.strip()][:12]
    result_val = parsed.get("result") or parsed.get("text")
    if isinstance(result_val, str) and result_val.strip():
        result_text = _clean_text(result_val, 4000)
    elif p_lines:
        result_text = "\n".join("%d. %s" % (i + 1, line) for i, line in enumerate(lines))
    flagged = parsed.get("flagged") if isinstance(parsed.get("flagged"), list) else []
    _finish(handler, sid, _load_state(sid), prefs, {
        "kind": kind, "original": text, "result": result_text, "lines": lines,
        "flagged": flagged, "lang": lang, "fallback": used_fallback,
    }, save=False)


def _act_autopilot_reset(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        ap = cur.get("autopilot")
        ap = dict(ap) if isinstance(ap, dict) else {}
        ap["stats"] = {}
        if "buckets" in ap:
            ap["buckets"] = {}
        cur["autopilot"] = ap
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, _load_state(sid), prefs, {"prefs": _prefs_for_client(prefs)}, save=False)


# ---------------------------------------------------------------------------
# Action handlers: motivation and structures
# ---------------------------------------------------------------------------
def _local_block_plan(path: Optional[Dict[str, Any]], state: Dict[str, Any], topic: str = "") -> Dict[str, Any]:
    topic_s = topic or _clean_text((path or {}).get("topic") or "", 100) if isinstance(path, dict) else topic
    if not topic_s:
        things = state.get("three_things") if isinstance(state.get("three_things"), list) else []
        topic_s = _three_text(things[0]) if things else "today's idea"
    topic_s = topic_s or "today's idea"
    return {
        "title": "One Block: " + topic_s,
        "minutes": 15,
        "steps": [
            {"label": "Warm up", "minutes": 3, "prompt": "Warm up on %s: write one thing you already know and one question you have." % topic_s},
            {"label": "New idea", "minutes": 8, "prompt": "Teach me the core idea of %s in three short steps, then give me one check question." % topic_s},
            {"label": "Teach back", "minutes": 4, "prompt": "Ask me to teach back %s in one minute and tell me my weakest gap." % topic_s},
        ],
    }


def _act_block_get(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    auto = data.get("auto", True)
    if not isinstance(auto, bool):
        raise ValueError("auto must be a boolean")
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    mastery = _mastery() if sid else None
    block = None
    if auto:
        suggestions = _safe_call(getattr(chat_learning, "derive_suggestions", None), None, path, prefs, mastery)
        if isinstance(suggestions, dict) and isinstance(suggestions.get("block"), dict):
            block = suggestions["block"]
    if not isinstance(block, dict) or not isinstance(block.get("steps"), list) or not block.get("steps"):
        block = _local_block_plan(path, state, _opt_text(data, "topic", 120))
    if not block.get("title"):
        block["title"] = "One Block"
    if not block.get("minutes"):
        block["minutes"] = sum(int(s.get("minutes") or 0) for s in block.get("steps", []) if isinstance(s, dict)) or 15
    state["block"] = block
    _finish(handler, sid, state, prefs, {
        "block": block, "title": block.get("title"), "minutes": block.get("minutes"),
        "steps": block.get("steps"),
    }, include_state=False)


def _act_block_step(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    index = _int_field(data, "index", lo=0)
    state = _load_state(sid)
    block = state.get("block")
    if not isinstance(block, dict) or not isinstance(block.get("steps"), list) or not block.get("steps"):
        raise ValueError("no block plan yet; request a block first")
    steps = block["steps"]
    if index >= len(steps):
        raise ValueError("index is out of range")
    step = steps[index] if isinstance(steps[index], dict) else {"label": str(steps[index]), "minutes": 0, "prompt": str(steps[index])}
    block["current_index"] = index
    state["block"] = block
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {
        "index": index, "step": step, "prompt": step.get("prompt") or "",
        "total": len(steps), "done": index + 1 >= len(steps),
    })


def _act_proof_list(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    prefs = _load_prefs()
    proofs, passport = _proofs_and_passport(prefs)
    _finish(handler, sid, _load_state(sid), prefs, {"proofs": proofs, "passport": passport}, save=False)


def _act_proof_award(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    topic = _need_text(data, "topic", "topic", 100)
    title = _need_text(data, "title", "title", 140)
    quote = _opt_text(data, "quote", 300)
    # Self-awarded entries are explicitly untrusted and never count as verified proofs.
    proof, awarded, prefs = _add_proof(
        topic, title, quote,
        verified=False, trust_tier="self_report", origin="proof_award",
    )
    proofs, passport = _proofs_and_passport(prefs)
    _finish(handler, sid, _load_state(sid), prefs, {
        "proof": proof, "awarded": awarded, "proofs": proofs, "passport": passport,
    }, save=False)


def _local_courses(prefs: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = prefs.get("courses")
    return [copy.deepcopy(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def _local_course_forge(path: Optional[Dict[str, Any]], prefs: Dict[str, Any],
                        topic: str = "") -> Dict[str, Any]:
    topic_s = topic or _clean_text((path or {}).get("topic") or "", 100) if isinstance(path, dict) else topic
    topic_s = topic_s or "Your course"
    lessons = []
    if isinstance(path, dict) and isinstance(path.get("items"), list):
        for i, it in enumerate(path["items"]):
            if not isinstance(it, dict):
                continue
            title = _clean_text(it.get("title") or "", 100)
            if not title:
                continue
            lessons.append({
                "id": "l%d" % (i + 1), "title": title,
                "prompt": _clean_text(it.get("prompt") or ("Teach me %s." % title), 200),
                "index": i, "done": it.get("status") == "mastered",
            })
    if not lessons:
        lessons = [
            {"id": "l1", "title": "Core idea of " + topic_s, "prompt": "Teach me the core idea of %s with one example." % topic_s, "index": 0, "done": False},
            {"id": "l2", "title": "Worked example", "prompt": "Give me one worked example of %s and ask me to finish the last step." % topic_s, "index": 1, "done": False},
            {"id": "l3", "title": "Teach back", "prompt": "Ask me to teach back %s in one minute and give me a gap check." % topic_s, "index": 2, "done": False},
        ]
    courses = _local_courses(prefs)
    cid = _new_id("course", [str(c.get("id") or "") for c in courses])
    course = {"id": cid, "title": topic_s, "topic": topic_s, "lessons": lessons[:12], "current": 0, "created_at": _now_iso()}
    courses.append(course)
    return course


def _act_course_forge(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if "sub_action" not in data and "op" not in data and "cmd" not in data and "mode" not in data and "choice" not in data:
        if data.get("action") == "course_forge":
            if data.get("course_id"):
                default_action = "resume"
            elif "topic" in data:
                default_action = "create"
            else:
                default_action = "list"
            action = _sub_action(data, "course_forge", ("create", "list", "resume"), default=default_action)
        else:
            action = _sub_action(data, "course_forge", ("create", "list", "resume"), default="create")
    else:
        action = _sub_action(data, "course_forge", ("create", "list", "resume"), default="create")
    topic = _opt_text(data, "topic", 120)
    course_id = _opt_text(data, "course_id", 80)
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    courses = _local_courses(prefs)
    box: Dict[str, Any] = {"course": None}
    if action == "list":
        _finish(handler, sid, state, prefs, {"courses": courses, "course": None}, save=False)
        return
    if action == "create":
        base_prefs = _load_prefs()
        before = _local_courses(base_prefs)
        helper = _safe_call(getattr(chat_learning, "course_forge", None), None,
                            path, base_prefs, topic, state)
        course = None
        if isinstance(helper, dict):
            if isinstance(helper.get("course"), dict):
                course = copy.deepcopy(helper["course"])
            elif helper.get("id") and isinstance(helper.get("lessons"), list):
                course = copy.deepcopy(helper)
        if course is None:
            old_ids = set(str(c.get("id") or "") for c in before)
            after = _local_courses(base_prefs)
            new_items = [c for c in after if str(c.get("id") or "") not in old_ids]
            if new_items:
                course = copy.deepcopy(new_items[-1])
            else:
                course = _local_course_forge(path, base_prefs, topic)
        box["course"] = course

        def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
            existing = _local_courses(cur)
            found = False
            for i, c in enumerate(existing):
                if str(c.get("id") or "") == str(course.get("id") or ""):
                    existing[i] = copy.deepcopy(course)
                    found = True
                    break
            if not found:
                existing.append(copy.deepcopy(course))
            cur["courses"] = existing[-20:]
            return cur

        prefs = _mutate_prefs(mutate)
        courses = _local_courses(prefs)
        course = box.get("course")
        if isinstance(course, dict):
            for c in courses:
                if str(c.get("id") or "") == str(course.get("id") or ""):
                    course = c
                    break
        _finish(handler, sid, state, prefs, {"courses": courses, "course": course}, save=False)
        return
    # resume
    if not courses:
        raise ValueError("no course found; create one first")
    target = None
    if course_id:
        for c in courses:
            if str(c.get("id") or "") == course_id:
                target = c
                break
        if target is None:
            raise LookupError("course not found")
    else:
        target = courses[-1]
    lessons = target.get("lessons") if isinstance(target.get("lessons"), list) else []
    current_idx = 0
    for i, les in enumerate(lessons):
        if isinstance(les, dict) and not les.get("done"):
            current_idx = i
            break
    if current_idx < len(lessons) and isinstance(lessons[current_idx], dict):
        target["current"] = str(lessons[current_idx].get("id") or "")
    else:
        target["current"] = ""

    def mutate_resume(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur_courses = _local_courses(cur)
        for i, c in enumerate(cur_courses):
            if str(c.get("id") or "") == str(target.get("id") or ""):
                cur_courses[i] = target
                break
        cur["courses"] = cur_courses[-20:]
        return cur

    prefs = _mutate_prefs(mutate_resume)
    lesson = lessons[current_idx] if current_idx < len(lessons) and isinstance(lessons[current_idx], dict) else None
    _finish(handler, sid, state, prefs, {
        "courses": _local_courses(prefs), "course": target, "lesson": lesson,
    }, save=False)


def _monday_schedule(prefs: Dict[str, Any]) -> Dict[str, Any]:
    raw = prefs.get("monday")
    return dict(raw) if isinstance(raw, dict) else {"enabled": False, "weekday": 0, "hour": 18}


def _weekday_value(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ValueError("weekday must be 0 to 6 or a weekday name")
    if isinstance(raw, int):
        if 0 <= raw <= 6:
            return raw
        raise ValueError("weekday must be 0 to 6 or a weekday name")
    if isinstance(raw, str):
        s = raw.strip().lower()[:3]
        names = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
        if s in names:
            return names[s]
    raise ValueError("weekday must be 0 to 6 or a weekday name")


def _called_today(last_at: Any, today: date) -> bool:
    if not isinstance(last_at, str) or not last_at:
        return False
    return last_at[:10] == today.isoformat()


def _act_monday_schedule(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if "enabled" not in data or not isinstance(data.get("enabled"), bool):
        raise ValueError("enabled must be a boolean")
    enabled = bool(data.get("enabled"))
    prefs = _load_prefs()
    prev = _monday_schedule(prefs)
    if "weekday" in data and data.get("weekday") not in (None, ""):
        weekday = _weekday_value(data.get("weekday"))
    else:
        if enabled:
            raise ValueError("weekday is required when enabled")
        weekday = int(prev.get("weekday") if isinstance(prev.get("weekday"), int) else 0)
    if "hour" in data and data.get("hour") not in (None, ""):
        hour = _int_field(data, "hour", lo=0, hi=23)
    else:
        if enabled:
            raise ValueError("hour is required when enabled")
        hour = int(prev.get("hour") if isinstance(prev.get("hour"), int) else 18)
    sched = {"enabled": enabled, "weekday": weekday, "hour": hour}
    if prev.get("last_call_at"):
        sched["last_call_at"] = prev.get("last_call_at")

    def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
        cur["monday"] = sched
        return cur

    prefs = _mutate_prefs(mutate)
    _finish(handler, sid, _load_state(sid), prefs, {
        "monday": sched, "schedule": sched, "enabled": enabled, "weekday": weekday, "hour": hour,
    }, save=False)


def _act_monday_status(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    prefs = _load_prefs()
    sched = _monday_schedule(prefs)
    state = _load_state(sid)
    monday_state = state.get("monday") if isinstance(state.get("monday"), dict) else {}
    now = datetime.now()
    last_call = monday_state.get("last_call_at") or sched.get("last_call_at") or ""
    enabled = bool(sched.get("enabled"))
    weekday = int(sched.get("weekday") if isinstance(sched.get("weekday"), int) else 0)
    hour = int(sched.get("hour") if isinstance(sched.get("hour"), int) else 18)
    due = bool(enabled and now.weekday() == weekday and now.hour == hour and not _called_today(last_call, now.date()))
    _finish(handler, sid, state, prefs, {
        "due": due, "due_now": due, "enabled": enabled, "weekday": weekday, "hour": hour,
        "last_call_at": last_call, "now_weekday": now.weekday(), "now_hour": now.hour,
    }, save=False)


def _build_monday_bundle(state: Dict[str, Any], path: Optional[Dict[str, Any]],
                         prefs: Dict[str, Any], review_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    bundle = _safe_call(getattr(chat_learning, "monday_bundle", None), None, path, review_items, prefs)
    if isinstance(bundle, dict) and isinstance(bundle.get("questions"), list) and bundle.get("questions"):
        return bundle
    questions: List[Dict[str, Any]] = []
    for it in review_items[:6]:
        if not isinstance(it, dict):
            continue
        prompt = _clean_text(it.get("prompt") or "", 300)
        if not prompt:
            continue
        q = {
            "item_id": it.get("item_id") if isinstance(it.get("item_id"), int) else it.get("id"),
            "prompt": prompt, "kind": it.get("kind") or "quiz", "topic": it.get("topic") or "General",
        }
        if isinstance(it.get("options"), list) and it.get("options"):
            q["options"] = [str(o) for o in it["options"]][:6]
        if it.get("answer_text"):
            q["answer_text"] = str(it.get("answer_text"))
        questions.append(q)
    if not questions:
        lesson = _lesson_for(state, None)
        fallback = _fallback_rung_questions(state, lesson, path, "")
        for i, q in enumerate(fallback[:3]):
            q = dict(q)
            q["item_id"] = "local-%d" % (i + 1)
            questions.append(q)
    topic = _clean_text((path or {}).get("topic") or "", 100) if isinstance(path, dict) else ""
    topic = topic or "last week's ideas"
    return {
        "questions": questions,
        "teach_back": "Teach back one idea from %s in one minute." % topic,
        "preview": "A 3 minute call on %s: %d quick questions, one teach-back, and one preview." % (topic, len(questions)),
    }


def _act_monday_start(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    review_items: List[Dict[str, Any]] = []
    try:
        res = history_db.review_queue(mode="due", limit=10)
        items = res.get("items") if isinstance(res, dict) and isinstance(res.get("items"), list) else []
        review_items = [x for x in items if isinstance(x, dict)]
    except Exception:
        review_items = []
    bundle = _build_monday_bundle(state, path, prefs, review_items)
    started_at = _now_iso()
    questions = []
    for i, q in enumerate(bundle.get("questions") or []):
        if not isinstance(q, dict):
            continue
        q = copy.deepcopy(q)
        if q.get("item_id") is None or str(q.get("item_id")).strip() == "":
            q["item_id"] = "monday-local-%d" % (i + 1)
        questions.append(q)
    if questions:
        bundle = dict(bundle)
        bundle["questions"] = questions
    monday = {
        "bundle": bundle, "questions": questions,
        "answers": [], "active": True, "started_at": started_at, "last_call_at": started_at,
    }
    state["monday"] = monday
    state = _save_state(sid, state)
    _finish(handler, sid, state, prefs, {
        "questions": [_public_monday_question(q) for q in (bundle.get("questions") or []) if isinstance(q, dict)],
        "teach_back": bundle.get("teach_back") or "",
        "preview": bundle.get("preview") or "",
        "started": True, "started_at": started_at,
    }, save=False)


def _act_monday_answer(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    raw_id = data.get("item_id")
    if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()) or isinstance(raw_id, bool):
        raise ValueError("item_id is required")
    item_id = raw_id if isinstance(raw_id, (int, str)) else str(raw_id)
    if "answer" not in data or data.get("answer") is None:
        raise ValueError("answer is required")
    answer = data.get("answer")
    if isinstance(answer, bool) or not isinstance(answer, (int, str)):
        raise ValueError("answer must be text or a number")
    if isinstance(answer, str) and not answer.strip():
        raise ValueError("answer is required")
    state = _load_state(sid)
    monday = state.get("monday")
    if not isinstance(monday, dict) or not monday.get("active"):
        raise ValueError("no active Monday call; start one first")
    questions = monday.get("questions") if isinstance(monday.get("questions"), list) else []
    target = None
    for q in questions:
        if isinstance(q, dict) and str(q.get("item_id")) == str(item_id):
            target = q
            break
    if target is None:
        raise LookupError("item_id not found in this Monday call")
    grade = _grade_rung_item(target, answer)
    answers = monday.get("answers") if isinstance(monday.get("answers"), list) else []
    answers = list(answers) + [{
        "item_id": target.get("item_id"), "correct": grade.get("correct"),
        "at": _now_iso(),
    }]
    monday["answers"] = answers
    monday["last_call_at"] = _now_iso()
    answered_ids = set(str(a.get("item_id")) for a in answers if isinstance(a, dict))
    all_done = all(str(q.get("item_id")) in answered_ids for q in questions if isinstance(q, dict))
    if all_done:
        monday["active"] = False
    state["monday"] = monday
    state = _save_state(sid, state)
    prefs = _load_prefs()
    body: Dict[str, Any] = {
        "item_id": item_id,
        "correct": grade.get("correct"),
        "feedback": "That is correct. " if grade.get("correct") else "Not quite yet. ",
        "answered_count": len(answers),
        "total": len(questions),
        "done": all_done,
        "last_call_at": monday["last_call_at"],
    }
    if grade.get("correct_answer"):
        body["correct_answer"] = grade.get("correct_answer")
        body["feedback"] += "The answer is: " + grade.get("correct_answer")
    if grade.get("explanation"):
        body["explanation"] = grade.get("explanation")
        body["feedback"] += " " + grade.get("explanation")
    _finish(handler, sid, state, prefs, body, save=False)


def _local_class_create(cur: Dict[str, Any], name: str) -> Dict[str, Any]:
    classes = cur.get("classes") if isinstance(cur.get("classes"), list) else []
    classes = [copy.deepcopy(c) for c in classes if isinstance(c, dict)]
    cid = _new_id("c", [str(c.get("id") or "") for c in classes])
    cls = {"id": cid, "name": name, "at": _now_iso(), "assignments": [], "students": []}
    classes.append(cls)
    cur["classes"] = classes[-10:]
    return cls


def _find_class(prefs: Dict[str, Any], class_id: str) -> Optional[Dict[str, Any]]:
    raw = prefs.get("classes")
    if isinstance(raw, list):
        for c in raw:
            if isinstance(c, dict) and str(c.get("id") or "") == class_id:
                return c
    return None


def _classes(prefs: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = prefs.get("classes")
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _merge_class_into_prefs(cur: Dict[str, Any], cls: Dict[str, Any]) -> Dict[str, Any]:
    classes = _classes(cur)
    classes = [copy.deepcopy(c) for c in classes]
    replaced = False
    for i, c in enumerate(classes):
        if str(c.get("id") or "") == str(cls.get("id") or ""):
            classes[i] = copy.deepcopy(cls)
            replaced = True
            break
    if not replaced:
        classes.append(copy.deepcopy(cls))
    cur["classes"] = classes[-10:]
    return cur


def _act_class_create(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    name = _need_text(data, "name", "name", 100)
    base_prefs = _load_prefs()
    cls = None
    helper = getattr(chat_learning, "class_create", None)
    if callable(helper):
        try:
            res = helper(base_prefs, name)
            if isinstance(res, dict) and res.get("id"):
                cls = res
        except ValueError:
            raise
        except Exception:
            cls = None
    if cls is None:
        cls = _local_class_create(base_prefs, name)
    prefs = _load_prefs()
    stored = _find_class(prefs, str(cls.get("id") or ""))
    if stored is None:
        prefs = _mutate_prefs(lambda cur: _merge_class_into_prefs(cur, cls))
        stored = _find_class(prefs, str(cls.get("id") or "")) or cls
    _finish(handler, sid, _load_state(sid), prefs, {
        "class": stored, "classes": _classes(prefs),
    }, save=False)


def _local_class_assign(cur: Dict[str, Any], class_id: str, title: str,
                        prompt: str, due: str) -> Dict[str, Any]:
    cls = _find_class(cur, class_id)
    if cls is None:
        raise LookupError("class not found")
    assignments = cls.get("assignments") if isinstance(cls.get("assignments"), list) else []
    assignments = [copy.deepcopy(a) for a in assignments if isinstance(a, dict)]
    assignment = None
    for a in assignments:
        if str(a.get("title") or "").casefold() == title.casefold():
            assignment = a
            a["prompt"] = prompt
            a["due"] = due
            a["at"] = _now_iso()
            break
    if assignment is None:
        assignment = {
            "id": _new_id("asg-", [str(a.get("id") or "") for a in assignments]),
            "title": title, "prompt": prompt, "due": due, "at": _now_iso(),
        }
        assignments.append(assignment)
    cls["assignments"] = assignments[-20:]
    return assignment


def _act_class_assign(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    class_id = _need_text(data, "class_id", "class_id", 80)
    title = _need_text(data, "title", "title", 160)
    prompt = _need_text(data, "prompt", "prompt", 800)
    due = _opt_text(data, "due", 40)
    base_prefs = _load_prefs()
    if _find_class(base_prefs, class_id) is None:
        raise LookupError("class not found")
    assignment = None
    helper = getattr(chat_learning, "class_assign", None)
    if callable(helper):
        try:
            res = helper(base_prefs, class_id, title, prompt, due)
            if isinstance(res, dict) and (res.get("id") or res.get("title")):
                assignment = res
        except ValueError:
            raise
        except Exception:
            assignment = None
    prefs = _load_prefs()
    cls = _find_class(prefs, class_id)
    if cls is None:
        raise LookupError("class not found")
    if assignment is None:
        box: Dict[str, Any] = {}

        def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
            box["assignment"] = _local_class_assign(cur, class_id, title, prompt, due)
            return cur

        prefs = _mutate_prefs(mutate)
        cls = _find_class(prefs, class_id)
        assignment = box.get("assignment")
    else:
        assignments = cls.get("assignments") if isinstance(cls.get("assignments"), list) else []
        stored = next((a for a in assignments if isinstance(a, dict)
                       and str(a.get("id") or "") == str(assignment.get("id") or "")), None)
        if stored is None:
            def ensure(cur: Dict[str, Any]) -> Dict[str, Any]:
                c = _find_class(cur, class_id)
                if c is not None:
                    asg = c.get("assignments") if isinstance(c.get("assignments"), list) else []
                    asg = [copy.deepcopy(a) for a in asg if isinstance(a, dict)]
                    asg = [a for a in asg if str(a.get("id") or "") != str(assignment.get("id") or "")]
                    asg.append(copy.deepcopy(assignment))
                    c["assignments"] = asg[-20:]
                return cur

            prefs = _mutate_prefs(ensure)
            cls = _find_class(prefs, class_id)
        else:
            assignment = stored
    _finish(handler, sid, _load_state(sid), prefs, {
        "class": cls, "assignment": assignment, "class_id": class_id,
    }, save=False)


def _weak_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
        return [_clean_text(p, 120) for p in parts if p][:10]
    if isinstance(raw, list) and all(isinstance(x, str) for x in raw):
        return [_clean_text(x, 120) for x in raw if x.strip()][:10]
    raise ValueError("weak must be a string or list of strings")


def _local_predicted_band(pct: float, board: str = "") -> str:
    generic = (("90-100%", 90), ("75-89%", 75), ("60-74%", 60), ("40-59%", 40), ("0-39%", 0))
    for label, floor in generic:
        if pct >= floor:
            return label
    return "0-39%"


def _local_class_record(cur: Dict[str, Any], class_id: str, student: str,
                        mastery_pct: float, weak: List[str]) -> Dict[str, Any]:
    cls = _find_class(cur, class_id)
    if cls is None:
        raise LookupError("class not found")
    students = cls.get("students") if isinstance(cls.get("students"), list) else []
    students = [copy.deepcopy(s) for s in students if isinstance(s, dict)]
    found = None
    for s in students:
        if str(s.get("student") or s.get("name") or "").strip().casefold() == student.casefold():
            found = s
            break
    if found is None:
        found = {"student": student}
        students.append(found)
    found["student"] = student
    found["mastery_pct"] = mastery_pct
    found["weak"] = weak
    found["at"] = _now_iso()
    cls["students"] = students[-200:]
    return found


def _act_class_record(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    class_id = _need_text(data, "class_id", "class_id", 80)
    student = _need_text(data, "student", "student", 100)
    mastery_key = "mastery" if "mastery" in data else "mastery_pct"
    mastery_val = _number_field(data, mastery_key, lo=0, hi=100, label="mastery")
    mastery_pct = round(mastery_val, 1)
    weak = _weak_list(data.get("weak"))
    base_prefs = _load_prefs()
    if _find_class(base_prefs, class_id) is None:
        raise LookupError("class not found")
    record = None
    helper = getattr(chat_learning, "class_record", None)
    if callable(helper):
        try:
            res = helper(base_prefs, class_id, student, mastery_pct, weak)
            if isinstance(res, dict) and res.get("student"):
                record = res
        except ValueError:
            raise
        except Exception:
            record = None
    prefs = _load_prefs()
    cls = _find_class(prefs, class_id)
    if cls is None:
        raise LookupError("class not found")
    if record is None:
        box: Dict[str, Any] = {}

        def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
            box["record"] = _local_class_record(cur, class_id, student, mastery_pct, weak)
            return cur

        prefs = _mutate_prefs(mutate)
        cls = _find_class(prefs, class_id)
        record = box.get("record")
    else:
        students = cls.get("students") if isinstance(cls.get("students"), list) else []
        stored = next((s for s in students if isinstance(s, dict)
                       and str(s.get("student") or "").casefold() == student.casefold()), None)
        if stored is not None:
            record = stored
    _finish(handler, sid, _load_state(sid), prefs, {
        "class_id": class_id, "student": student, "mastery_pct": mastery_pct,
        "weak": weak, "record": record, "class": cls,
    }, save=False)


def _class_results_local(cls: Dict[str, Any], prefs: Dict[str, Any]) -> Dict[str, Any]:
    spec = prefs.get("spec") if isinstance(prefs.get("spec"), dict) else {}
    board = _clean_text(spec.get("board") or "", 60)
    rows = []
    weak_counter: Dict[str, int] = {}
    raw_students = cls.get("students") if isinstance(cls.get("students"), list) else []
    for s in raw_students:
        if not isinstance(s, dict):
            continue
        name = _clean_text(s.get("student") or s.get("name") or "", 100)
        if not name:
            continue
        pct = s.get("mastery_pct")
        try:
            pct = float(pct if pct is not None else 0)
        except (TypeError, ValueError):
            pct = 0.0
        weak = s.get("weak") if isinstance(s.get("weak"), list) else []
        for w in weak:
            key = str(w).strip()
            if key:
                weak_counter[key] = weak_counter.get(key, 0) + 1
        rows.append({
            "student": name,
            "mastery_pct": round(pct, 1),
            "predicted_band": _local_predicted_band(pct, board),
            "weak": [str(w) for w in weak if str(w).strip()],
        })
    common = sorted(weak_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    return {
        "class_id": cls.get("id"),
        "name": cls.get("name") or "",
        "students": rows,
        "count": len(rows),
        "common_misconceptions": [{"weak": k, "count": v} for k, v in common],
        "board": board,
    }


def _act_class_results(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    class_id = _need_text(data, "class_id", "class_id", 80)
    prefs = _load_prefs()
    cls = _find_class(prefs, class_id)
    if cls is None:
        raise LookupError("class not found")
    res = None
    helper = getattr(chat_learning, "class_results", None)
    if callable(helper):
        try:
            res = helper(prefs, class_id)
        except ValueError:
            raise
        except Exception:
            res = None
    if not isinstance(res, (dict, list)) or not res:
        res = _class_results_local(cls, prefs)
    _finish(handler, sid, _load_state(sid), prefs, {
        "class": cls, "class_id": class_id, "results": res,
    }, save=False)


def _act_class_digest(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    class_id = _need_text(data, "class_id", "class_id", 80)
    prefs = _load_prefs()
    cls = _find_class(prefs, class_id)
    if cls is None:
        raise LookupError("class not found")
    digest = None
    helper = getattr(chat_learning, "class_digest", None)
    if callable(helper):
        try:
            digest = helper(prefs, class_id)
        except ValueError:
            raise
        except Exception:
            digest = None
    if not isinstance(digest, str) or not digest.strip():
        local_res = _class_results_local(cls, prefs)
        name = local_res.get("name") or "This class"
        rows = local_res.get("students") or []
        if rows:
            parts = []
            for r in rows[:10]:
                weak_txt = ", ".join(r.get("weak") or []) or "no weak spots listed"
                parts.append("%s is at %s percent (%s), with %s." % (r["student"], r["mastery_pct"], r["predicted_band"], weak_txt))
            common = local_res.get("common_misconceptions") or []
            common_txt = ""
            if common:
                common_txt = " A common tricky spot is %s." % common[0].get("weak", "")
            digest = "%s update: %s%s" % (name, " ".join(parts), common_txt)
        else:
            digest = "%s has no student records yet. Assign one short lesson and record a quick check to start the weekly update." % name
    digest = _clean_text(digest, 4000)
    _finish(handler, sid, _load_state(sid), prefs, {
        "digest": digest, "text": digest, "class": cls, "class_id": class_id,
    }, save=False)


def _act_class_delete(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    class_id = _need_text(data, "class_id", "class_id", 80)
    base_prefs = _load_prefs()
    if _find_class(base_prefs, class_id) is None:
        raise LookupError("class not found")
    deleted = False
    helper = getattr(chat_learning, "class_delete", None)
    if callable(helper):
        try:
            deleted = bool(helper(base_prefs, class_id))
        except ValueError:
            raise
        except Exception:
            deleted = False
    prefs = _load_prefs()
    if _find_class(prefs, class_id) is not None or not deleted:
        box: Dict[str, Any] = {"deleted": False}

        def mutate(cur: Dict[str, Any]) -> Dict[str, Any]:
            classes = _classes(cur)
            remaining = [c for c in classes if str(c.get("id") or "") != class_id]
            if len(remaining) == len(classes):
                raise LookupError("class not found")
            cur["classes"] = remaining
            box["deleted"] = True
            return cur

        prefs = _mutate_prefs(mutate)
        deleted = bool(box["deleted"])
    _finish(handler, sid, _load_state(sid), prefs, {
        "class_id": class_id, "deleted": bool(deleted), "classes": _classes(prefs),
    }, save=False)


def _act_topic_watch_add(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    topic = _need_text(data, "topic", "topic", 140)
    url = _opt_text(data, "url", 600)
    if url and not re.match(r"^https?://", url, flags=re.IGNORECASE):
        raise ValueError("url must start with http:// or https://")
    state = _load_state(sid)
    watch = state.get("watch") if isinstance(state.get("watch"), list) else []
    watch = [w for w in watch if isinstance(w, dict)]
    wid = _new_id("w", [str(w.get("id") or "") for w in watch])
    item = {"id": wid, "topic": topic, "url": url, "items": [], "brief": "", "at": _now_iso()}
    watch.append(item)
    state["watch"] = watch[-20:]
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"id": wid, "watch": state["watch"], "item": item})


def _act_topic_watch_brief(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    wid = data.get("id")
    if wid is not None and (isinstance(wid, bool) or not isinstance(wid, (str, int)) or str(wid).strip() == ""):
        raise ValueError("id must be a non-empty string")
    state = _load_state(sid)
    watch = state.get("watch") if isinstance(state.get("watch"), list) else []
    watch = [w for w in watch if isinstance(w, dict)]
    if not watch:
        raise ValueError("no topic watch subscription; add one first")
    target = None
    if wid is not None:
        for w in watch:
            if str(w.get("id") or "") == str(wid):
                target = w
                break
        if target is None:
            raise LookupError("topic watch item not found")
    else:
        target = watch[-1]
    topic = _clean_text(target.get("topic") or "", 140) or "your topic"
    url = _clean_text(target.get("url") or "", 600)
    items = _fetch_watch_items(url)
    path = _session_path(sid)
    prefs = _load_prefs()
    local = _local_topic_brief(topic, items, path)
    payload = {"topic": topic, "items": items, "path": path, "session_id": sid}
    parsed, used_fallback = _coach_llm("topic_watch", payload, local)
    brief_val = parsed.get("brief") or parsed.get("text") or local.get("brief") or ""
    brief_text = _clean_text(brief_val, 1400) or local["brief"]
    parsed_items = parsed.get("items") if isinstance(parsed.get("items"), list) else None
    final_items = items
    if parsed_items:
        cand = []
        for it in parsed_items[:5]:
            if isinstance(it, dict):
                title = _clean_text(it.get("title") or "", 160)
                if title:
                    cand.append({"title": title, "link": _clean_text(it.get("link") or "", 400),
                                 "summary": _clean_text(it.get("summary") or "", 300)})
            elif isinstance(it, str) and it.strip():
                cand.append({"title": _clean_text(it, 160), "link": "", "summary": ""})
        if cand:
            final_items = cand
    at = _now_iso()
    target["brief"] = brief_text
    target["items"] = final_items
    target["at"] = at
    state["watch"] = watch
    state = _save_state(sid, state)
    handler._send(200, {
        "ok": True, "brief": brief_text, "topic": topic, "items": final_items,
        "at": at, "id": target.get("id"), "fallback": used_fallback,
    })


def _act_topic_watch_delete(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    wid = data.get("id")
    if wid is None or isinstance(wid, bool) or not isinstance(wid, (str, int)) or str(wid).strip() == "":
        raise ValueError("id is required")
    key = str(wid).strip()
    state = _load_state(sid)
    watch = state.get("watch") if isinstance(state.get("watch"), list) else []
    watch = [w for w in watch if isinstance(w, dict)]
    remaining = [w for w in watch if str(w.get("id") or "") != key]
    if len(remaining) == len(watch):
        raise LookupError("topic watch item not found")
    state["watch"] = remaining
    prefs = _load_prefs()
    _finish(handler, sid, state, prefs, {"id": key, "deleted": True, "watch": remaining})


# ---------------------------------------------------------------------------
# Action handlers: voice helpers
# ---------------------------------------------------------------------------
def _act_shadow(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    target = _need_text(data, "target", "target", 2000)
    if "heard" not in data or not isinstance(data.get("heard"), str):
        raise ValueError("heard must be a string")
    heard = _clean_text(data.get("heard"), 2000)
    res = _safe_call(getattr(chat_learning, "shadow_compare", None), None, target, heard)
    if not isinstance(res, dict):
        res = _local_shadow_compare(target, heard)
    body = dict(res)
    body["ok"] = True
    body["result"] = res
    _finish(handler, sid, _load_state(sid), _load_prefs(), body, save=False)


def _act_say_exam(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if "transcript" not in data or not isinstance(data.get("transcript"), str):
        raise ValueError("transcript must be a string")
    transcript = _clean_text(data.get("transcript"), 8000)
    seconds = _number_field(data, "seconds", lo=0.5, hi=3600)
    pauses = data.get("pauses")
    pause_list: Optional[List[float]] = None
    if pauses is not None:
        if not isinstance(pauses, list):
            raise ValueError("pauses must be a list of numbers")
        pause_list = []
        for p in pauses[:200]:
            if isinstance(p, bool) or not isinstance(p, (int, float)) or p < 0:
                raise ValueError("pauses must be a list of numbers")
            pause_list.append(float(p))
    prompt = _opt_text(data, "prompt", 600)
    metrics = _safe_call(getattr(chat_learning, "say_exam_metrics", None), None, transcript, seconds, pauses=pause_list)
    if not isinstance(metrics, dict):
        metrics = _local_say_exam_metrics(transcript, seconds, pause_list)
    else:
        local_metrics = _local_say_exam_metrics(transcript, seconds, pause_list)
        for k, v in local_metrics.items():
            metrics.setdefault(k, v)
    lesson = data.get("lesson") if isinstance(data.get("lesson"), dict) else {}
    model = ""
    for key in ("model", "sample_answer", "model_answer"):
        if isinstance(data.get(key), str) and data.get(key).strip():
            model = _clean_text(data.get(key), 1200)
            break
    if not model and lesson:
        for key in ("model", "sample_answer"):
            if isinstance(lesson.get(key), str) and lesson.get(key).strip():
                model = _clean_text(lesson.get(key), 1200)
                break
    if not model:
        defend = lesson.get("defend") if isinstance(lesson.get("defend"), dict) else {}
        mark = lesson.get("mark") if isinstance(lesson.get("mark"), dict) else {}
        tb = lesson.get("teach_back") if isinstance(lesson.get("teach_back"), dict) else {}
        model = _clean_text(defend.get("ideal") or mark.get("prompt") or tb.get("prompt") or lesson.get("objective") or "", 800)
    clarity = metrics.get("clarity") if isinstance(metrics.get("clarity"), (int, float)) else 0
    if clarity >= 75:
        local_rubric = "Good pace and few fillers. Add one concrete example to strengthen the answer."
    else:
        local_rubric = "Slow down slightly and replace filler words with a short pause. State one clear main point."
    fallback = {"rubric": local_rubric, "model": model}
    payload = {"transcript": transcript, "seconds": seconds, "prompt": prompt, "metrics": metrics, "lesson": lesson}
    parsed, used_fallback = _coach_llm("wrap", payload, fallback)
    rubric_val = parsed.get("rubric") if isinstance(parsed.get("rubric"), str) else (
        parsed.get("feedback") if isinstance(parsed.get("feedback"), str) else ""
    )
    rubric = _clean_text(rubric_val, 1200) or local_rubric
    model_val = parsed.get("model") if isinstance(parsed.get("model"), str) else ""
    sample_answer = _clean_text(model_val, 1200) or model
    body = {"ok": True}
    body.update({k: metrics.get(k) for k in (
        "wpm", "words", "fillers", "filler_count", "long_pauses", "pause_ratio", "clarity"
    )})
    body["rubric"] = rubric
    body["model"] = sample_answer
    body["sample_answer"] = sample_answer
    body["prompt"] = prompt
    body["fallback"] = used_fallback
    _finish(handler, sid, _load_state(sid), _load_prefs(), body, save=False)


def _act_recap(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    if not sid:
        raise ValueError("session_id is required for recap")
    state = _load_state(sid)
    prefs = _load_prefs()
    path = _session_path(sid)
    messages: List[Dict[str, Any]] = []
    try:
        sess = history_db.get_session_with_messages(sid)
        if isinstance(sess, dict) and isinstance(sess.get("messages"), list):
            messages = [m for m in sess["messages"] if isinstance(m, dict)]
    except Exception:
        messages = []
    local_lines, local_title = _local_recap(state, path, messages)
    local = {"title": local_title, "lines": local_lines}
    lesson_objs = []
    lessons = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
    for obj in lessons.values():
        if isinstance(obj, dict) and obj.get("objective"):
            lesson_objs.append(_clean_text(obj.get("objective"), 160))
    recent_msgs = []
    for m in messages[-10:]:
        role = str(m.get("role") or "")
        content = _clean_text(m.get("content") or "", 240)
        if role and content:
            recent_msgs.append({"role": role, "text": content})
    payload = {
        "topic": _clean_text((path or {}).get("topic") or "", 120) if isinstance(path, dict) else "",
        "objectives": lesson_objs[-6:],
        "messages": recent_msgs,
        "path_items": [i.get("title") for i in (path.get("items") or []) if isinstance(i, dict)] if isinstance(path, dict) else [],
    }
    parsed, used_fallback = _coach_llm("recap", payload, local)
    raw_lines = parsed.get("lines") if isinstance(parsed.get("lines"), list) else None
    lines = _sanitize_recap_lines(raw_lines, local_lines) if raw_lines else local_lines
    title = _clean_text(parsed.get("title") or "", 160) or local_title
    _finish(handler, sid, state, prefs, {
        "lines": lines[:14], "title": title, "fallback": used_fallback,
    }, save=False)


def _act_jot_clean(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    text = _need_text(data, "text", "text", 4000)
    local = _local_jot_clean(text)
    payload = {"text": text}
    parsed, used_fallback = _coach_llm("jot", payload, local)
    question = _clean_text(parsed.get("question") or "", 400) or local["question"]
    if not question.endswith("?"):
        question = question.rstrip(".! ") + "?"
    suggestion = _clean_text(parsed.get("suggestion") or "", 400) or local["suggestion"]
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "original": text, "question": question, "suggestion": suggestion, "fallback": used_fallback,
    }, save=False)


def _act_walk_queue(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    items: List[Dict[str, Any]] = []
    try:
        res = history_db.review_queue(mode="due", kind="flashcard", limit=10)
        raw_items = res.get("items") if isinstance(res, dict) and isinstance(res.get("items"), list) else []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            prompt = _clean_text(it.get("prompt") or "", 400)
            if not prompt:
                continue
            items.append({
                "item_id": it.get("item_id") if isinstance(it.get("item_id"), int) else it.get("id"),
                "prompt": prompt,
                "answer_text": _clean_text(it.get("answer_text") or "", 600),
                "topic": it.get("topic") or "General",
            })
            if len(items) >= 10:
                break
    except Exception:
        items = []
    _finish(handler, sid, _load_state(sid), _load_prefs(), {"items": items, "count": len(items)}, save=False)


_CAPTURE_PROMPTS = {
    "snap": ("coach", "Zivo, this is my homework photo. Read it, circle the exact step where my reasoning breaks, and ask me one next-step question before showing the full solution."),
    "figure": ("explain", "Zivo, explain this figure in three layers: what it shows, how to read it, and what it means. Point at any part I should tap."),
    "page": ("lesson", "Zivo, turn this page into a short lesson: headings, key idea, one check, and one teach-back."),
    "ink": ("lesson", "Zivo, turn my handwritten notes into an editable outline, typeset the math, and flag any gaps."),
    "syllabus": ("spec", "Zivo, turn this syllabus into a study set and learning path with modules, weightings, and deadlines."),
    "past_paper": ("exam", "Zivo, turn this past paper into a timed mock exam. Hide the answers, mark my attempt, and show a topic heat map."),
    "lecture": ("lesson", "Zivo, make a 3-minute highlight reel from this lecture with chapters and one quick check."),
    "label": ("quiz", "Zivo, turn this unlabeled diagram into a tap-to-label quiz with a word bank and one-line explanations."),
}


def _act_capture_action(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    kind = data.get("kind")
    if not isinstance(kind, str) or kind.strip().lower() not in _CAPTURE_KINDS:
        raise ValueError("kind must be one of: " + ", ".join(_CAPTURE_KINDS))
    kind = kind.strip().lower()
    mode, prompt = _CAPTURE_PROMPTS[kind]
    _finish(handler, sid, _load_state(sid), _load_prefs(), {
        "kind": kind, "prompt": prompt, "mode": mode,
    }, save=False)


def _transcribe_audio(audio_b64: str, mime: str, language: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Transcribe recorded audio with the app's on-device TinyASR helper."""
    try:
        import tutor_app as _tutor_app
        fn = getattr(_tutor_app, "transcribe_upload", None)
        if not callable(fn):
            return None
        text, dur, secs = fn(audio_b64, mime, language)
        return {
            "text": str(text or "").strip(),
            "duration_sec": round(float(dur or 0.0), 2),
            "asr_sec": round(float(secs or 0.0), 2),
        }
    except Exception as exc:
        print('[learning_chat] transcribe failed: %r' % (exc,), flush=True)
        return None


def _act_transcribe(handler: Any, data: Dict[str, Any], sid: Optional[str]) -> None:
    audio = data.get("audio_b64")
    if not isinstance(audio, str) or not audio.strip():
        raise ValueError("audio_b64 is required")
    mime = _opt_text(data, "mime", 80) or "audio/webm"
    if not mime.startswith("audio/"):
        raise ValueError("mime must be an audio type")
    try:
        raw = base64.b64decode(audio, validate=True)
    except Exception:
        raise ValueError("audio_b64 is not valid base64")
    if len(raw) < 700:
        raise ValueError("recording is too short")
    if len(raw) > 12_000_000:
        raise ValueError("recording is too long (max 12 MB)")
    language = _opt_text(data, "language", 20) or None
    res = _transcribe_audio(audio, mime, language)
    if res is None:
        handler._send(503, {
            "ok": False,
            "error": "Voice transcription is unavailable right now. Type your text instead.",
            "error_code": "asr_unavailable",
        })
        return
    try:
        import local_asr
        provider = local_asr.asr_provider()
    except Exception:
        provider = "tinyasr"
    body = {
        "text": res.get("text") or "",
        "duration_sec": res.get("duration_sec") or 0,
        "asr_sec": res.get("asr_sec") or 0,
        "provider": provider,
    }
    if not body["text"]:
        body["empty"] = True
    _finish(handler, sid, _load_state(sid), _load_prefs(), body, save=False)


# ---------------------------------------------------------------------------
# Dispatcher and route entry points
# ---------------------------------------------------------------------------
_ACTION_HANDLERS = {
    "set_mode": _act_set_mode,
    "stuck": _act_stuck,
    "three_things": _act_three_things,
    "three_thing_toggle": _act_three_thing_toggle,
    "checkin": _act_checkin,
    "energy": _act_checkin,
    "hint_next": _act_hint_next,
    "hint_reset": _act_hint_reset,
    "cloze_check": _act_cloze_check,
    "pretest_guess": _act_pretest_guess,
    "recall_answer": _act_recall_answer,
    "recall_snooze": _act_recall_snooze,
    "exit_get": _act_exit_get,
    "exit_save": _act_exit_save,
    "rough_choice": _act_rough_choice,
    "park_add": _act_park_add,
    "park_action": _act_park_action,
    "teachback": _act_teachback,
    "viva_start": _act_viva_start,
    "viva_answer": _act_viva_answer,
    "step_check": _act_step_check,
    "fading_check": _act_fading_check,
    "rung_start": _act_rung_start,
    "rung_answer": _act_rung_answer,
    "lost_triage": _act_lost_triage,
    "microscope_answer": _act_microscope_answer,
    "hotspot_explain": _act_hotspot_explain,
    "visual_answer": _act_visual_answer,
    "mnemonic_save": _act_mnemonic_save,
    "mnemonic_check": _act_mnemonic_check,
    "label_quiz_result": _act_label_quiz_result,
    "margin_add": _act_margin_add,
    "margin_delete": _act_margin_delete,
    "margin_list": _act_margin_list,
    "tricky_add": _act_tricky_add,
    "tricky_list": _act_tricky_list,
    "tricky_clear": _act_tricky_clear,
    "swap_create": _act_swap_create,
    "swap_grade": _act_swap_grade,
    "postcard": _act_postcard,
    "prefs_set": _act_prefs_set,
    "verify_set": _act_verify_set,
    "spec_set": _act_spec_set,
    "why_this": _act_why_this,
    "lookback": _act_lookback,
    "rewrite": _act_rewrite,
    "autopilot_reset": _act_autopilot_reset,
    "block_get": _act_block_get,
    "block_step": _act_block_step,
    "proof_list": _act_proof_list,
    "proof_award": _act_proof_award,
    "course_forge": _act_course_forge,
    "monday_schedule": _act_monday_schedule,
    "monday_start": _act_monday_start,
    "monday_answer": _act_monday_answer,
    "monday_status": _act_monday_status,
    "class_create": _act_class_create,
    "class_assign": _act_class_assign,
    "class_record": _act_class_record,
    "class_results": _act_class_results,
    "class_digest": _act_class_digest,
    "class_delete": _act_class_delete,
    "topic_watch_add": _act_topic_watch_add,
    "topic_watch_brief": _act_topic_watch_brief,
    "topic_watch_delete": _act_topic_watch_delete,
    "shadow": _act_shadow,
    "say_exam": _act_say_exam,
    "recap": _act_recap,
    "jot_clean": _act_jot_clean,
    "walk_queue": _act_walk_queue,
    "capture_action": _act_capture_action,
    "transcribe": _act_transcribe,
}

# The default daily loop exposes only these 20 core actions. Additional
# experimental actions remain opt-in behind ZIVO_EXTENDED_LEARNING_ACTIONS=1.
CORE_ACTIONS = (
    "set_mode", "stuck", "three_things", "three_thing_toggle", "checkin",
    "exit_save", "hint_next", "hint_reset", "cloze_check", "pretest_guess",
    "teachback", "viva_start", "viva_answer", "step_check", "lost_triage",
    "microscope_answer", "recall_answer", "proof_list", "why_this", "verify_set",
)

_ACTIONS = {name: _ACTION_HANDLERS[name] for name in CORE_ACTIONS}
_OPT_IN_ACTIONS = {name: fn for name, fn in _ACTION_HANDLERS.items() if name not in _ACTIONS}


def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    if not path.startswith("/api/learning/"):
        return False
    try:
        if path == "/api/learning/state":
            q = _query(handler)
            sid = _validate_sid(_first(q, "session_id"), required=True)
            state = _load_state(sid)
            prefs = _load_prefs()
            path_obj = _session_path(sid)
            mastery = _mastery()
            pub = _public_state(state, prefs, sid, path_obj, mastery)
            lessons = state.get("lessons") if isinstance(state.get("lessons"), dict) else {}
            if not lessons and isinstance(pub.get("lessons"), dict):
                lessons = pub.get("lessons") or {}
            handler._send(200, {"ok": True, "state": pub, "lessons": lessons})
            return True
        if path == "/api/learning/prefs":
            prefs = _load_prefs()
            handler._send(200, {"ok": True, "prefs": _prefs_for_client(prefs)})
            return True
        if path == "/api/learning/verify_schema":
            import verification_core
            handler._send(200, {"ok": True, "schema": verification_core.schema_snapshot()})
            return True
        if path == "/api/learning/verify_deck":
            import verification_core
            from verification_core import drill as verify_drill
            q = _query(handler)
            domain = (_first(q, "domain") or "code").strip().lower()
            plugin = verification_core.get_plugin(domain)
            if plugin is None:
                raise ValueError("unknown domain: " + domain)
            diff = _first(q, "difficulty").strip().lower() or None
            if diff and diff not in ("intro", "core", "stretch"):
                raise ValueError("difficulty must be intro, core, or stretch")
            verdict = _first(q, "verdict").strip().lower() or None
            if verdict and verdict not in ("sound", "flawed", "buggy"):
                raise ValueError("verdict must be sound or flawed")
            is_drill = _first(q, "drill").strip().lower() in ("1", "true", "yes", "on")
            prefs = _load_prefs()
            drill_progress = verify_drill.public_progress(prefs.get("verify_drill"))
            if domain == "code" and is_drill:
                cards = plugin.list_curated(difficulty=diff, verdict=verdict)
                lang_raw = _first(q, "lang") or _first(q, "language") or ""
                if lang_raw.strip().lower() != "mix" and lang_raw and not verify_drill.canonical_language_filter(lang_raw):
                    raise ValueError("language must be Python, JavaScript, SQL, or mix")
                count_raw = _first(q, "count") or "5"
                try:
                    count = int(count_raw)
                except ValueError:
                    raise ValueError("count must be an integer from 1 to 10")
                if count < 1 or count > 10:
                    raise ValueError("count must be an integer from 1 to 10")
                picked = verify_drill.build_session(
                    cards, prefs.get("verify_drill"), count=count, language=lang_raw, level=diff or "",
                )
                cards_out = [verification_core.project_card(c, None) for c in picked]
            else:
                cards = plugin.list_curated(difficulty=diff, verdict=verdict)
                cards_out = [verification_core.project_card(c, None) for c in cards]
            body = {"ok": True, "domain": domain, "cards": cards_out, "count": len(cards_out)}
            if domain == "code":
                body["drill"] = bool(is_drill)
                body["progress"] = drill_progress
            handler._send(200, body)
            return True
        if path == "/api/learning/code_languages":
            info = code_languages.info()
            handler._send(200, {
                "ok": True,
                "languages": info["languages"],
                "source": info["source"],
                "fetched_at": info["fetched_at"],
                "count": info["count"],
            })
            return True
        if path == "/api/learning/spine":
            q = _query(handler)
            sid = _validate_sid(_first(q, "session_id"), required=True)
            state = _load_state(sid)
            prefs = _load_prefs()
            path_obj = _session_path(sid)
            mastery = _mastery()
            spine = _safe_call(getattr(chat_learning, "spine_data", None), None,
                               state, prefs, path_obj, mastery)
            if not isinstance(spine, dict):
                spine = {
                    "nodes": [], "edges": [],
                    "stats": {"total": 0, "mastered": 0, "shaky": 0, "proofs": 0, "misconceptions": 0},
                    "proofs": [], "misconceptions": [],
                }
            handler._send(200, {"ok": True, "spine": spine})
            return True
        if path == "/api/learning/proofs":
            prefs = _load_prefs()
            proofs, passport = _proofs_and_passport(prefs)
            handler._send(200, {"ok": True, "proofs": proofs, "passport": passport})
            return True
        if path == "/api/learning/lesson":
            q = _query(handler)
            question = _first(q, "question")
            if not question:
                raise ValueError("question is required")
            if len(question) > 2000:
                raise ValueError("question is too long")
            mode = _first(q, "mode") or "lesson"
            mode = mode.strip().lower()
            if mode not in _modes():
                raise ValueError("mode must be one of: " + ", ".join(_modes()))
            topic = _first(q, "topic")[:140]
            plan = _protocol_plan(question, mode, topic)
            handler._send(200, {"ok": True, "plan": plan})
            return True
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        return True
    except Exception:
        handler._send(503, {"ok": False, "error": "learning state unavailable"})
        return True
    return False


def _handle_post_lesson(handler: Any, data: Any) -> None:
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object")
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question is required")
    question = _clean_text(question, 2000)
    if not question:
        raise ValueError("question is required")
    mode = data.get("mode", "lesson")
    if mode is None or mode == "":
        mode = "lesson"
    if not isinstance(mode, str):
        raise ValueError("mode must be a string")
    mode = mode.strip().lower()
    if mode not in _modes():
        raise ValueError("mode must be one of: " + ", ".join(_modes()))
    topic = data.get("topic", "")
    if topic is None:
        topic = ""
    if not isinstance(topic, str):
        raise ValueError("topic must be a string")
    topic = _clean_text(topic, 140)
    plan = _protocol_plan(question, mode, topic)
    prompt = _protocol_prompt(plan)
    body = {
        "ok": True,
        "plan": plan,
        "contract_version": plan.get("contract_version") or "zl-lesson",
        "prompt": prompt,
        "lesson_steps": plan.get("lesson_steps") or [],
        "check": plan.get("check"),
        "teach_back": plan.get("teach_back"),
        "hint_rungs": plan.get("hint_rungs") or [],
    }
    handler._send(200, body)


def _extended_actions_enabled() -> bool:
    import os
    raw = str(os.environ.get("ZIVO_EXTENDED_LEARNING_ACTIONS", "0") or "0").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def execute_action(handler: Any, data: Any) -> None:
    """Execute one learning-chat action against ``handler`` and send its response."""
    try:
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        action_raw = data.get("action")
        if not isinstance(action_raw, str) or not action_raw.strip():
            raise ValueError("action is required")
        action = action_raw.strip().lower()
        fn = _ACTIONS.get(action)
        if fn is None:
            fn = _OPT_IN_ACTIONS.get(action)
            if fn is not None and not _extended_actions_enabled():
                handler._send(403, {"ok": False, "error": "this action is not part of the daily loop; enable ZIVO_EXTENDED_LEARNING_ACTIONS=1 for extended tooling"})
                return
        if fn is None:
            raise ValueError("unknown action")
        sid = _validate_sid(data.get("session_id"), required=False)
        fn(handler, data, sid)
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
    except LookupError as exc:
        msg = _clean_text(str(exc), 300)
        msg = msg.strip("'\"") or "not found"
        handler._send(404, {"ok": False, "error": msg})
    except Exception:
        handler._send(500, {"ok": False, "error": "learning action failed"})


def _prefs_for_client(prefs: Any) -> Dict[str, Any]:
    """Return a client-safe copy of learning prefs (Code Sense internals redacted)."""
    out = copy.deepcopy(prefs) if isinstance(prefs, dict) else {}
    if "verify_drill" in out:
        try:
            from verification_core import drill as verify_drill
            out["verify_drill"] = verify_drill.public_progress(out.get("verify_drill"))
        except Exception:
            out["verify_drill"] = {}
    return out


def _handle_post_verify_check(handler: Any, data: Any) -> None:
    """Grade any domain verification card (code, claim_citation, math_derivation,
    chart_data, contract_policy, agent_output), run deterministic oracle, and
    auto-mint an Ed25519-signed understanding_proof when solved.

    Option cards (Code Sense) are graded only by fingerprint or index against
    the curated deck, return targeted wrong-option feedback, update bounded
    drill progress, and never mint a signed proof from a single tap.
    """
    import proof_crypto
    import verification_core
    from verification_core import drill as verify_drill
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object")
    domain = str(data.get("domain") or "").strip().lower()
    plugin = verification_core.get_plugin(domain)
    if plugin is None:
        raise ValueError("unknown domain: " + domain)
    card_index = data.get("card_index")
    card_fp = str(data.get("fp") or "").strip()
    deck = plugin.list_curated()
    card: Optional[Dict[str, Any]] = None
    from_raw_card = False
    if card_fp:
        for cand in deck:
            if verification_core.grading.card_fingerprint(cand) == card_fp:
                card = cand
                break
    if card is None and card_index is not None:
        if isinstance(card_index, bool):
            raise ValueError("card_index must be an integer")
        idx = int(card_index)
        if idx < 0 or idx >= len(deck):
            raise LookupError("verification card not found")
        card = deck[idx]
    if card is None:
        raw_card = data.get("card")
        if isinstance(raw_card, dict):
            if isinstance(raw_card.get("options"), list) and raw_card.get("options"):
                raise ValueError("option cards are graded from the curated deck only")
            norm, err = plugin.normalize_card(raw_card)
            if err or norm is None:
                raise ValueError(err or "invalid verification card")
            card = norm
            from_raw_card = True
        else:
            raise LookupError("verification card not found")
    action = str(data.get("action") or "check").strip().lower()
    prev = data.get("prev_state") if isinstance(data.get("prev_state"), dict) else None
    confidence = str(data.get("confidence") or "")
    if verification_core.grading.has_options(card):
        if from_raw_card or not card.get("fp"):
            raise ValueError("option cards are graded from the curated deck only")
        if action not in ("check", "reveal", "report"):
            raise ValueError("option cards support check, reveal, or report")
        option_choice = str(data.get("option_choice") or "").strip().upper()
        if action == "check":
            ids = sorted({str(o.get("id") or "").strip().upper() for o in (card.get("options") or []) if isinstance(o, dict) and str(o.get("id") or "").strip()})
            if not option_choice:
                raise ValueError("option_choice is required for option cards")
            if option_choice not in ids:
                raise ValueError("option_choice must be one of " + ", ".join(ids))
        curated_oracle = plugin.deterministic_verify(card)
        oracle_body = {
            "ok": curated_oracle.ok,
            "method": curated_oracle.method,
            "reason": curated_oracle.reason,
            "evidence": curated_oracle.evidence,
        }
        # Client prev_state is ignored for option cards. The only source of
        # truth is the server-side verify_drill state, updated atomically under
        # the prefs write lock.
        result_box: Dict[str, Any] = {}

        def _apply_option(cur: Dict[str, Any]) -> Dict[str, Any]:
            cur = dict(cur or {})
            prog = verify_drill.normalize_progress(cur.get("verify_drill"))
            stored_prev = (prog.get("states") or {}).get(card["fp"])
            server_prev = dict(stored_prev) if isinstance(stored_prev, dict) else None
            if action == "report":
                st = dict(server_prev or {})
                st["reported"] = True
                prog = verify_drill.record_attempt(prog, card, st, action="report")
            else:
                st = verification_core.evaluate_card(
                    card,
                    prev_state=server_prev,
                    action=action,
                    option_choice=option_choice,
                    confidence=confidence,
                )
                prog = verify_drill.record_attempt(
                    prog, card, st, action=action, confidence=confidence,
                )
            cur["verify_drill"] = prog
            result_box["state"] = st
            result_box["progress"] = prog
            return cur

        _mutate_prefs(_apply_option)
        if "state" not in result_box or "progress" not in result_box:
            raise RuntimeError("verify drill update failed")
        result_state = result_box["state"]
        progress = result_box["progress"]
        body = {
            "ok": True,
            "domain": domain,
            "state": result_state,
            "card": verification_core.project_card(card, result_state),
            "oracle": oracle_body,
            "signed_proof": None,
            "progress": verify_drill.public_progress(progress),
        }
        if action == "report":
            body["reported"] = True
        handler._send(200, body)
        return
    if str(data.get("option_choice") or "").strip():
        raise ValueError("option_choice is only for option cards")
    if isinstance(prev, dict) and (prev.get("stage") == "done" or prev.get("status") in ("solved", "revealed")):
        raise ValueError("prev_state cannot be a completed state")
    oracle = plugin.deterministic_verify(card)
    result_state = verification_core.evaluate_card(
        card,
        prev_state=prev,
        action=action,
        verdict_choice=data.get("verdict_choice") or "",
        marked_units=data.get("marked_units") or [],
        explanation=str(data.get("explanation") or ""),
        confidence=confidence,
        repair_input=str(data.get("repair_input") or ""),
    )
    signed_proof = None
    if result_state.get("status") == "solved" and result_state.get("stage") == "done" and action == "check":
        try:
            import proof_service
            gtype = oracle.method if oracle.method in proof_service.VERIFIED_GRADERS else "deterministic"
            signed_proof = proof_service.mint_understanding_proof(
                topic=plugin.label,
                title=str(card.get("title") or plugin.label)[:140],
                claim_kind="verify:" + domain,
                rubric_hash=proof_crypto.sha256_hex(card.get("key_points") or card)[:32],
                transcript_snapshot=str(data.get("explanation") or "")[:1200],
                score=100.0,
                grader_type=gtype,
                stability_days=7.0,
            )
        except Exception:
            signed_proof = None
    handler._send(200, {
        "ok": True,
        "domain": domain,
        "state": result_state,
        "card": verification_core.project_card(card, result_state),
        "oracle": {
            "ok": oracle.ok,
            "method": oracle.method,
            "reason": oracle.reason,
            "evidence": oracle.evidence,
        },
        "signed_proof": signed_proof,
    })


def _verify_uses_eta_cpu() -> bool:
    role = str(os.environ.get("ZIVO_ROLE") or "").strip().lower()
    if role not in ("web", "api"):
        return False
    try:
        from eta.context import get_current_job_id
        if get_current_job_id() is not None:
            return False
    except Exception:
        pass
    return True


def _verify_via_eta_cpu(handler: Any, path: str, data: Any) -> None:
    import eta
    import tenant
    from eta.workflows.learning_verify import submit_learning_verify_job

    schema = tenant.current_schema()
    try:
        job = submit_learning_verify_job(path=path, data=data, schema_name=schema)
    except ValueError as exc:
        try:
            handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        except TypeError:
            handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        return
    except Exception:
        handler._send(503, {"ok": False, "error": "verification service unavailable"})
        return
    try:
        timeout_sec = max(5.0, float(os.environ.get("ZIVO_VERIFY_CPU_TIMEOUT_SEC", "120")))
    except (TypeError, ValueError):
        timeout_sec = 120.0
    try:
        done = eta.wait_for_job(job.id, schema_name=schema, timeout_sec=timeout_sec)
    except Exception:
        done = None
    if done is None or done.status.value != "succeeded":
        handler._send(503, {"ok": False, "error": "verification service unavailable"})
        return
    res = done.result if isinstance(done.result, dict) else {}
    status = int(res.get("status") or (200 if res.get("ok") else 503))
    body = res.get("response")
    if not isinstance(body, dict):
        body = {"ok": status < 300}
    headers = res.get("headers") if isinstance(res.get("headers"), dict) else None
    try:
        handler._send(status, body, extra_headers=headers or None)
    except TypeError:
        handler._send(status, body)


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path = str(path or "")
    if path in (
        "/api/learning/verify_audit",
        "/api/learning/verify_check",
        "/api/learning/lesson",
    ) and _verify_uses_eta_cpu():
        _verify_via_eta_cpu(handler, path, data)
        return True
    if path == "/api/learning/verify_audit":
        try:
            import proof_service
            import tenant
            import verification_core
            allowed, retry = proof_service.db_rate_allow("verify_audit", tenant.current_schema(), 60, 60.0)
            if not allowed:
                handler._send(429, {"ok": False, "error": "Too many audit requests. Try again shortly."},
                              extra_headers={"Retry-After": str(max(1, int(retry)))})
                return True
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            res = verification_core.audit_artifact(
                domain=str(data.get("domain") or "").strip().lower(),
                text=str(data.get("text") or ""),
                source_text=str(data.get("source_text") or ""),
                metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else None,
            )
            handler._send(200, res)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        except Exception:
            handler._send(500, {"ok": False, "error": "artifact audit failed"})
        return True
    if path == "/api/learning/verify_check":
        try:
            import proof_service
            import tenant
            allowed, retry = proof_service.db_rate_allow("verify_check", tenant.current_schema(), 60, 60.0)
            if not allowed:
                handler._send(429, {"ok": False, "error": "Too many verification requests. Try again shortly."},
                              extra_headers={"Retry-After": str(max(1, int(retry)))})
                return True
            _handle_post_verify_check(handler, data)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        except LookupError as exc:
            handler._send(404, {"ok": False, "error": _clean_text(str(exc), 300) or "not found"})
        except Exception:
            handler._send(500, {"ok": False, "error": "verification check failed"})
        return True
    if path == "/api/learning/lesson":
        try:
            _handle_post_lesson(handler, data)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
        except Exception:
            handler._send(500, {"ok": False, "error": "lesson plan failed"})
        return True
    return False
