#!/usr/bin/env python3
"""Spoken review intents, phase tracking and the in-memory voice review store.

The parser is pure and deterministic: case-insensitive, punctuation tolerant and
closed to a small vocabulary for front (show, repeat, stop) and back/grade
(again, hard, good, easy, repeat, stop, confirm) actions. Sessions never touch
the database and never persist audio; they live per tenant schema with a one
hour TTL and a cap of 32 active sessions.
"""
from __future__ import annotations

import copy
import re
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

import tenant

SESSION_TTL_SECONDS = 3600
MAX_SESSIONS_PER_TENANT = 32
PHASES = ("front", "back", "done", "stopped")

_STORE_LOCK = threading.RLock()
_SESSIONS: Dict[str, Dict[str, Dict[str, Any]]] = {}

_STOP_WORDS = {"stop", "quit", "exit", "end", "cancel", "close", "done", "finish", "enough"}
_STOP_PHRASES = {
    "stop listening", "stop review", "stop the review", "we are done", "that is all",
    "exit review", "end review", "close review", "cancel review",
}
_REPEAT_WORDS = {"repeat", "pardon"}
_REPEAT_PHRASES = {
    "say again", "say that again", "say it again", "repeat that", "repeat please",
    "repeat it", "once more", "one more time", "again please", "come again",
    "can you repeat", "can you repeat that", "what did you say",
}
_SHOW_WORDS = {"show", "reveal", "flip", "answer", "check", "see"}
_SHOW_PHRASES = {
    "show me", "show answer", "show the answer", "show me the answer",
    "what is the answer", "whats the answer", "tell me the answer",
    "turn it over", "see answer", "reveal answer",
}
_FRONT_REPEAT_WORDS = {"repeat", "again", "pardon"}

_GRADE_SYNONYMS: Dict[str, set] = {
    "again": {"again", "missed", "forgot", "forgotten", "lapsed", "wrong", "no", "nope", "never", "reset"},
    "hard": {"hard", "difficult", "tough", "tricky", "almost", "struggled", "struggle", "close", "shaky"},
    "good": {"good", "ok", "okay", "fine", "medium", "normal", "remembered", "got", "right", "solid", "well"},
    "easy": {"easy", "trivial", "simple", "effortless", "instant", "automatic"},
}
_CONFIRM_WORDS = {
    "confirm", "yes", "yeah", "yep", "yup", "sure", "commit", "save", "apply",
    "correct", "definitely", "affirmative",
}
_CONFIRM_PHRASES = {"do it", "go ahead", "yes please", "confirm it", "save it", "looks right"}


def normalize_transcript(text: Any) -> str:
    """Casefold and strip punctuation for tolerant intent matching."""
    raw = str(text or "").replace("\u2019", "'").replace("\u2018", "'")
    raw = raw.casefold()
    cleaned = re.sub(r"[^\w\s']+", " ", raw, flags=re.UNICODE)
    cleaned = cleaned.replace("'", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _words(norm: str) -> List[str]:
    return [w for w in norm.split() if w]


def _has_phrase(norm: str, phrases: set) -> bool:
    padded = " %s " % norm
    return any((" %s " % p) in padded for p in phrases)


def parse_intent(text: Any, phase: str = "front") -> Dict[str, Any]:
    """Parse one spoken/typed utterance into a closed review intent.

    Returns {intent, grade, confirm, phase, normalized, raw}. Unknown input
    returns intent "unknown" and never raises.
    """
    original = str(text or "").strip()
    norm = normalize_transcript(original)
    ph = str(phase or "front").strip().lower()
    if ph not in ("front", "back"):
        ph = "front"
    out: Dict[str, Any] = {"intent": "unknown", "grade": None, "confirm": False,
                           "phase": ph, "normalized": norm, "raw": original}
    if not norm:
        out["intent"] = "none"
        out["normalized"] = ""
        return out
    words = _words(norm)
    word_set = set(words)
    # Stop wins in either phase, including phrases like "stop listening".
    if _has_phrase(norm, _STOP_PHRASES) or (word_set & _STOP_WORDS):
        out["intent"] = "stop"
        return out
    if ph == "front":
        if _has_phrase(norm, _SHOW_PHRASES) or (word_set & _SHOW_WORDS):
            out["intent"] = "show"
            return out
        if _has_phrase(norm, _REPEAT_PHRASES) or (word_set & _FRONT_REPEAT_WORDS):
            out["intent"] = "repeat"
            return out
        return out
    # Back phase: repeat before grade because "again" alone is a grade but
    # "say again" / "repeat that" ask for playback.
    if _has_phrase(norm, _REPEAT_PHRASES) or (word_set & _REPEAT_WORDS):
        out["intent"] = "repeat"
        return out
    grade_found = None
    for grade, syns in _GRADE_SYNONYMS.items():
        if word_set & syns:
            grade_found = grade
            break
    # Phrases "very easy" / "too hard" / "not easy" adjust deterministically.
    if grade_found == "good" and "not" in word_set:
        if "easy" in word_set:
            grade_found = "hard"
        elif "hard" in word_set:
            grade_found = "easy"
    confirm_found = _has_phrase(norm, _CONFIRM_PHRASES) or bool(word_set & _CONFIRM_WORDS)
    # "correct" is a confirmation word, not a grade word, so grade_found stays None.
    if grade_found and confirm_found:
        out["intent"] = grade_found
        out["grade"] = grade_found
        out["confirm"] = True
        return out
    if grade_found:
        out["intent"] = grade_found
        out["grade"] = grade_found
        return out
    if confirm_found:
        out["intent"] = "confirm"
        out["confirm"] = True
        return out
    return out


def next_phase(phase: Any, intent: Any) -> str:
    """Pure phase transition used by the endpoint and tests.

    front + show -> back; back + grade -> back (confirmation pending); confirm
    commits advance in the endpoint; repeat keeps the current phase; stop ends.
    """
    ph = str(phase or "front").strip().lower()
    it = str(intent or "").strip().lower()
    if ph not in ("front", "back"):
        return ph if ph in PHASES else "front"
    if it == "stop":
        return "stopped"
    if ph == "front":
        if it == "show":
            return "back"
        return "front"
    if it == "confirm":
        return "done"
    if it in ("again", "hard", "good", "easy"):
        return "back"
    return "back"


def _now(now: Optional[float] = None) -> float:
    return float(now) if now is not None else time.time()


def _schema_key(schema: Optional[str] = None) -> str:
    sc = schema if tenant.valid_schema(schema) else tenant.current_schema()
    return sc if tenant.valid_schema(sc) else "public"


def _shared_enabled() -> bool:
    try:
        import runtime_state
        return bool(runtime_state.enabled())
    except Exception:
        return False


def _review_key(sc: str, rid: str) -> str:
    return "vr:" + str(sc) + ":" + str(rid)


def _review_prefix(sc: Optional[str] = None) -> str:
    return ("vr:" + str(sc) + ":") if sc else "vr:"


def _prune_locked(now: Optional[float] = None) -> int:
    ts = _now(now)
    removed = 0
    for sc in list(_SESSIONS.keys()):
        bucket = _SESSIONS.get(sc) or {}
        for rid in list(bucket.keys()):
            sess = bucket.get(rid) or {}
            stamp = float(sess.get("updated") or sess.get("created") or 0.0)
            if ts - stamp > SESSION_TTL_SECONDS:
                bucket.pop(rid, None)
                removed += 1
        if not bucket:
            _SESSIONS.pop(sc, None)
    return removed


def prune_voice_review_sessions(now: Optional[float] = None) -> int:
    removed = 0
    with _STORE_LOCK:
        removed += _prune_locked(now)
    if _shared_enabled():
        try:
            import runtime_state
            removed += int((runtime_state.prune_expired() or {}).get("voice_review_sessions") or 0)
        except Exception:
            pass
    return removed


def clear_voice_review_sessions(schema: Optional[str] = None) -> int:
    """Clear every voice review session (or just one tenant's) on restore/delete."""
    removed = 0
    with _STORE_LOCK:
        if schema is None:
            removed = sum(len(b) for b in _SESSIONS.values())
            _SESSIONS.clear()
        else:
            bucket = _SESSIONS.pop(_schema_key(schema), {}) or {}
            removed = len(bucket)
    if _shared_enabled():
        try:
            import runtime_state
            removed += int(runtime_state.clear_voice_review_prefix(_review_prefix(_schema_key(schema)) if schema is not None else _review_prefix()) or 0)
        except Exception:
            pass
    return removed


def session_count(schema: Optional[str] = None, now: Optional[float] = None) -> int:
    if _shared_enabled():
        try:
            import runtime_state
            prefix = _review_prefix(_schema_key(schema)) if schema is not None else _review_prefix()
            return int(runtime_state.count_voice_review_prefix(prefix))
        except Exception:
            pass
    with _STORE_LOCK:
        _prune_locked(now)
        if schema is not None:
            return len(_SESSIONS.get(_schema_key(schema)) or {})
        return sum(len(b) for b in _SESSIONS.values())


def create_session(review_id: str, items: List[Dict[str, Any]], *, source: str = "flashcards",
                   mode: str = "due", language: str = "", schema: Optional[str] = None,
                   now: Optional[float] = None, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    rid = str(review_id or "").strip()
    if not rid:
        raise ValueError("review_id is required")
    ts = _now(now)
    sc = _schema_key(schema)
    sess = {
        "review_id": rid,
        "source": str(source or "flashcards"),
        "mode": str(mode or "due"),
        "language": str(language or ""),
        "items": copy.deepcopy(list(items or [])),
        "index": 0,
        "phase": "front" if items else "done",
        "pending_grade": None,
        "committed": {},
        "last_commit": None,
        "created": ts,
        "updated": ts,
        "meta": copy.deepcopy(meta) if isinstance(meta, dict) else {},
    }
    if _shared_enabled():
        import runtime_state
        prefix = _review_prefix(sc)
        key = _review_key(sc, rid)
        existing = runtime_state.list_voice_review_keys(prefix, limit=MAX_SESSIONS_PER_TENANT + 16)
        existing_keys = [k for k, _ in existing]
        if key not in existing_keys and len(existing_keys) >= MAX_SESSIONS_PER_TENANT:
            drop_n = len(existing_keys) - MAX_SESSIONS_PER_TENANT + 1
            for old_key in existing_keys[:drop_n]:
                runtime_state.delete_voice_review(old_key)
        runtime_state.put_voice_review(key, sc, rid, sess, ttl_sec=SESSION_TTL_SECONDS)
        return copy.deepcopy(sess)
    with _STORE_LOCK:
        _prune_locked(ts)
        bucket = _SESSIONS.setdefault(sc, {})
        if rid not in bucket and len(bucket) >= MAX_SESSIONS_PER_TENANT:
            oldest = sorted(bucket.items(), key=lambda kv: float(kv[1].get("updated") or kv[1].get("created") or 0.0))
            while len(bucket) >= MAX_SESSIONS_PER_TENANT and oldest:
                old_id, _ = oldest.pop(0)
                bucket.pop(old_id, None)
        bucket[rid] = sess
        return copy.deepcopy(sess)


def get_session(review_id: str, *, schema: Optional[str] = None,
                touch: bool = True, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    rid = str(review_id or "").strip()
    if not rid:
        return None
    ts = _now(now)
    sc = _schema_key(schema)
    if _shared_enabled():
        import runtime_state
        key = _review_key(sc, rid)
        payload = runtime_state.get_voice_review(key)
        if not isinstance(payload, dict):
            return None
        stamp = float(payload.get("updated") or payload.get("created") or 0.0)
        if ts - stamp > SESSION_TTL_SECONDS:
            runtime_state.delete_voice_review(key)
            return None
        if touch:
            payload = dict(payload)
            payload["updated"] = ts
            runtime_state.put_voice_review(key, sc, rid, payload, ttl_sec=SESSION_TTL_SECONDS)
        return copy.deepcopy(payload)
    with _STORE_LOCK:
        _prune_locked(ts)
        sess = (_SESSIONS.get(sc) or {}).get(rid)
        if sess is None:
            return None
        if touch:
            sess["updated"] = ts
        return copy.deepcopy(sess)


@contextmanager
def locked_session(review_id: str, *, schema: Optional[str] = None,
                   touch: bool = True, now: Optional[float] = None) -> Iterator[Optional[Dict[str, Any]]]:
    """Yield the live session dict under the store lock (normally None when expired)."""
    rid = str(review_id or "").strip()
    ts = _now(now)
    sc = _schema_key(schema)
    if _shared_enabled():
        import runtime_state
        key = _review_key(sc, rid)
        payload = runtime_state.get_voice_review(key)
        if not isinstance(payload, dict):
            yield None
            return
        stamp = float(payload.get("updated") or payload.get("created") or 0.0)
        if ts - stamp > SESSION_TTL_SECONDS:
            runtime_state.delete_voice_review(key)
            yield None
            return
        sess = copy.deepcopy(payload)
        if touch:
            sess["updated"] = ts
        try:
            yield sess
        finally:
            # If the handler deleted the session (e.g. stop), do not resurrect it.
            if runtime_state.get_voice_review(key) is not None:
                runtime_state.put_voice_review(
                    key, sc, rid, sess, ttl_sec=SESSION_TTL_SECONDS
                )
        return
    with _STORE_LOCK:
        _prune_locked(ts)
        sess = (_SESSIONS.get(sc) or {}).get(rid) if rid else None
        if sess is not None and touch:
            sess["updated"] = ts
        yield sess


def delete_session(review_id: str, *, schema: Optional[str] = None) -> bool:
    rid = str(review_id or "").strip()
    if not rid:
        return False
    sc = _schema_key(schema)
    if _shared_enabled():
        import runtime_state
        return bool(runtime_state.delete_voice_review(_review_key(sc, rid)))
    with _STORE_LOCK:
        bucket = _SESSIONS.get(sc) or {}
        return bucket.pop(rid, None) is not None


def front_text(item: Dict[str, Any]) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("front") or item.get("prompt") or item.get("term") or "").strip()


def back_text(item: Dict[str, Any]) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("back") or item.get("answer_text") or item.get("meaning") or "").strip()
