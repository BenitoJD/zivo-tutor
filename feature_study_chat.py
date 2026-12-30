#!/usr/bin/env python3
"""Study-chat HTTP routes (auto-discovered by feature_routes.py).

Routes:
    POST /api/study/next_questions     follow-up question suggestions for one reply
    POST /api/study/quick_check        one multiple-choice check (answer kept server-side)
    POST /api/study/quick_check_answer grade a stored check and update review scheduling
    POST /api/study/flashcards         concise flashcards seeded into the review ledger

Pi is optional: study_chat handles deterministic fallbacks whenever Pi is unavailable
or returns unusable output. Study checks are stored in chat_sessions.metadata so the
answer key and explanation never reach the client before an attempt.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import history_db
import study_chat
import tutor_harness

PRIORITY = 100

_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _send(handler: Any, code: int, body: Dict[str, Any]) -> None:
    try:
        handler._send(code, body, extra_headers=None)
    except TypeError:
        handler._send(code, body)


def _clean_text(value: Any, limit: int = 400) -> str:
    return study_chat._clean_inline(value, limit)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_reply(data: Dict[str, Any]) -> str:
    raw = data.get("reply")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("reply is required")
    if len(raw) > study_chat.MAX_REPLY_CHARS:
        raise ValueError("reply is too long (max %d characters)" % study_chat.MAX_REPLY_CHARS)
    text = study_chat.clean_text(raw)
    if not text:
        raise ValueError("reply is required")
    return text


def _validate_question(data: Dict[str, Any]) -> str:
    raw = data.get("question")
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise ValueError("question must be a string")
    if len(raw) > study_chat.MAX_QUESTION_CHARS:
        raise ValueError("question is too long (max %d characters)" % study_chat.MAX_QUESTION_CHARS)
    return study_chat.clean_text(raw)


def _validate_session(raw: Any, required: bool = False) -> Optional[str]:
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


def _validate_message_id(raw: Any) -> Optional[int]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError("message_id must be a positive integer")
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float) and raw.is_integer():
        val = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r"\d{1,12}", raw.strip()):
        val = int(raw.strip())
    else:
        raise ValueError("message_id must be a positive integer")
    if val <= 0:
        raise ValueError("message_id must be positive")
    return val


def _validate_exclude(raw: Any) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("exclude must be an array of strings")
    out: List[str] = []
    for item in raw[:400]:
        if not isinstance(item, str):
            raise ValueError("exclude must be an array of strings")
        text = _clean_text(item, 500)
        if text:
            out.append(text)
    return out


def _validate_count(raw: Any, default: int, lo: int, hi: int) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError("count must be an integer")
    if isinstance(raw, int):
        n = raw
    elif isinstance(raw, float) and raw.is_integer():
        n = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r"-?\d{1,6}", raw.strip()):
        n = int(raw.strip())
    else:
        raise ValueError("count must be an integer")
    return max(lo, min(hi, n))


def _validate_selected(raw: Any) -> int:
    if raw is None:
        raise ValueError("selected is required")
    if isinstance(raw, bool):
        raise ValueError("selected must be an integer from 0 to 3")
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, float) and raw.is_integer():
        val = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r"\d{1,2}", raw.strip()):
        val = int(raw.strip())
    else:
        raise ValueError("selected must be an integer from 0 to 3")
    if val < 0 or val > 3:
        raise ValueError("selected must be an integer from 0 to 3")
    return val


def _validate_elapsed(raw: Any) -> int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool):
        raise ValueError("elapsed_ms must be a number")
    try:
        n = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError("elapsed_ms must be a number")
    return max(0, min(600000, n))


def _optional_history(session_id: Optional[str]) -> List[str]:
    if not session_id:
        return []
    try:
        questions = history_db.get_study_questions_history(session_id)
        return [str(q) for q in questions if isinstance(q, str)]
    except Exception as exc:
        print("[study] question history read failed: %r" % (exc,), flush=True)
        return []


# ---------------------------------------------------------------------------
# POST handlers
# ---------------------------------------------------------------------------

def _handle_next_questions(handler: Any, data: Dict[str, Any]) -> None:
    reply = _validate_reply(data)
    question = _validate_question(data)
    session_id = _validate_session(data.get("session_id"))
    message_id = _validate_message_id(data.get("message_id"))
    exclude_input = _validate_exclude(data.get("exclude"))
    count = _validate_count(data.get("count"), 3, 1, 5)
    stored_history = _optional_history(session_id)
    exclude = exclude_input + [q for q in stored_history if q not in exclude_input]
    questions, fallback = study_chat.next_questions(reply, question=question, exclude=exclude, count=count)
    if session_id and message_id is not None:
        try:
            history_db.save_study_next_questions(session_id, message_id, questions)
        except Exception as exc:
            print("[study] next questions save failed: %r" % (exc,), flush=True)
    _send(handler, 200, {"ok": True, "questions": questions, "fallback": bool(fallback)})


def _handle_quick_check(handler: Any, data: Dict[str, Any]) -> None:
    reply = _validate_reply(data)
    question = _validate_question(data)
    session_id = _validate_session(data.get("session_id"))
    message_id = _validate_message_id(data.get("message_id"))
    quiz, fallback = study_chat.quick_check(reply, question=question)
    check_id = uuid.uuid4().hex[:20]
    topic = study_chat.derive_topic(question, reply)
    review_item_id = history_db.seed_study_quick_check(
        session_id=session_id,
        message_id=message_id,
        check_id=check_id,
        topic=topic,
        question=quiz["question"],
        options=quiz["options"],
        answer=quiz["answer"],
        explanation=quiz["explanation"],
    )
    if session_id:
        state = {
            "session_id": session_id,
            "message_id": message_id,
            "question": quiz["question"],
            "options": list(quiz["options"]),
            "answer": int(quiz["answer"]),
            "explanation": quiz["explanation"],
            "review_item_id": review_item_id,
            "created_at": _now_iso(),
            "used": False,
        }
        try:
            history_db.update_session_meta(session_id, {"study_check_" + check_id: state})
        except Exception as exc:
            print("[study] quick check store failed: %r" % (exc,), flush=True)
    _send(handler, 200, {
        "ok": True,
        "check_id": check_id,
        "question": quiz["question"],
        "options": list(quiz["options"]),
        "review_item_id": review_item_id,
        "fallback": bool(fallback),
    })


def _review_summary(res: Any, review_item_id: Any, correct: bool) -> Optional[Dict[str, Any]]:
    if not isinstance(res, dict):
        return None
    item = res.get("item") if isinstance(res.get("item"), dict) else {}
    try:
        rid = int(review_item_id)
    except (TypeError, ValueError):
        rid = review_item_id
    summary: Dict[str, Any] = {
        "item_id": rid,
        "review_item_id": rid,
        "grade": res.get("grade"),
        "correct": bool(res.get("correct")) if res.get("correct") is not None else bool(correct),
        "attempts": res.get("attempts"),
    }
    if isinstance(item, dict) and item:
        summary["item"] = item
        summary["reps"] = item.get("reps")
        summary["lapses"] = item.get("lapses")
        summary["due_at"] = item.get("due_at")
    return summary


def _handle_quick_check_answer(handler: Any, data: Dict[str, Any]) -> None:
    session_id = _validate_session(data.get("session_id"), required=True)
    raw_check_id = data.get("check_id")
    if not isinstance(raw_check_id, str) or not raw_check_id.strip():
        raise ValueError("check_id is required")
    check_id = raw_check_id.strip()[:200]
    selected = _validate_selected(data.get("selected"))
    elapsed_ms = _validate_elapsed(data.get("elapsed_ms"))
    meta_row = history_db.get_session_meta(session_id)
    metadata = meta_row.get("metadata") if isinstance(meta_row, dict) and isinstance(meta_row.get("metadata"), dict) else {}
    key = "study_check_" + check_id
    state = metadata.get(key) if isinstance(metadata, dict) else None
    if not isinstance(state, dict) or state.get("used"):
        raise LookupError("check not found or expired")
    stored_session = state.get("session_id")
    if stored_session not in (None, "") and str(stored_session) != session_id:
        raise LookupError("check not found or expired")
    try:
        answer = int(state.get("answer"))
    except (TypeError, ValueError):
        raise LookupError("check not found or expired")
    if answer < 0 or answer > 3:
        raise LookupError("check not found or expired")
    explanation = str(state.get("explanation") or "")
    correct = selected == answer
    review_item_id = state.get("review_item_id")
    review_summary: Optional[Dict[str, Any]] = None
    if review_item_id is not None:
        try:
            res = history_db.review_quiz_answer(int(review_item_id), selected, elapsed_ms)
            if isinstance(res, dict):
                review_summary = _review_summary(res, review_item_id, correct)
                try:
                    summary_fn = getattr(history_db, "review_summary", None)
                    if callable(summary_fn):
                        overall = summary_fn()
                        if isinstance(overall, dict):
                            merged = dict(overall)
                            if review_summary:
                                merged.update(review_summary)
                            review_summary = merged
                except Exception:
                    pass
        except Exception as exc:
            print("[study] review_quiz_answer failed, grading directly: %r" % (exc,), flush=True)
            review_summary = None
    used_state = dict(state)
    used_state["used"] = True
    used_state["selected"] = selected
    used_state["correct"] = bool(correct)
    used_state["answered_at"] = _now_iso()
    try:
        history_db.update_session_meta(session_id, {key: used_state})
    except Exception as exc:
        print("[study] quick check mark-used failed: %r" % (exc,), flush=True)
    body: Dict[str, Any] = {
        "ok": True,
        "correct": bool(correct),
        "correct_answer": answer,
        "explanation": explanation,
    }
    if review_summary is not None:
        body["review_summary"] = review_summary
    _send(handler, 200, body)


def _handle_flashcards(handler: Any, data: Dict[str, Any]) -> None:
    reply = _validate_reply(data)
    question = _validate_question(data)
    session_id = _validate_session(data.get("session_id"))
    message_id = _validate_message_id(data.get("message_id"))
    count = _validate_count(data.get("count"), 4, 2, study_chat.MAX_FLASHCARDS)
    deck, fallback = study_chat.flashcards(reply, question=question, count=count)
    cards_raw = deck.get("cards") or []
    ids = history_db.seed_study_flashcards(
        session_id=session_id,
        message_id=message_id,
        topic=deck.get("topic") or "Study",
        cards=cards_raw,
    )
    cards: List[Dict[str, Any]] = []
    for idx, card in enumerate(cards_raw):
        rid = ids[idx] if idx < len(ids) else None
        cards.append({
            "id": rid,
            "front": card.get("front") or "",
            "back": card.get("back") or "",
        })
    _send(handler, 200, {
        "ok": True,
        "title": deck.get("title") or "Study flashcards",
        "topic": deck.get("topic") or "Study",
        "cards": cards,
        "fallback": bool(fallback),
    })


_ROUTES = {
    "/api/study/next_questions": _handle_next_questions,
    "/api/study/quick_check": _handle_quick_check,
    "/api/study/quick_check_answer": _handle_quick_check_answer,
    "/api/study/flashcards": _handle_flashcards,
}


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    fn = _ROUTES.get(str(path or ""))
    if fn is None:
        return False
    try:
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        fn(handler, data)
    except ValueError as exc:
        _send(handler, 400, {"ok": False, "error": _clean_text(str(exc), 300) or "invalid request"})
    except LookupError as exc:
        _send(handler, 404, {"ok": False, "error": _clean_text(str(exc), 300) or "not found"})
    except Exception as exc:
        print("[study] route %s failed: %r" % (path, exc), flush=True)
        _send(handler, 500, {"ok": False, "error": "study helper failed"})
    return True
