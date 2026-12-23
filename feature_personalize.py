#!/usr/bin/env python3
"""Personalization routes: curriculum packs/selection/coverage and vocabulary context.

Auto-discovered by feature_routes.py (hooks handle_get, handle_post_json, handle_delete).
Selection is stored in learner_profile.prefs.curriculum (no schema change); coverage is
derived from review_items.topic, question_bank.topic and vocabulary_entries term/meaning.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import curriculum
import history_db
import vocab

PRIORITY = 60
_PROFILE_LOCK_ID = 774123459
_VOCAB_CONTEXT_MAX = 24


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


def _topics_from_q(q: Dict[str, List[str]]) -> List[str]:
    out: List[str] = []
    for val in q.get("topics") or []:
        for piece in str(val).split(","):
            piece = piece.strip()
            if piece:
                out.append(piece)
    return out


def saved_curriculum_selection() -> Optional[Dict[str, Any]]:
    """Return the saved learner_profile.prefs.curriculum dict, or None."""
    profile = history_db.get_learner_profile()
    prefs = profile.get("prefs") if isinstance(profile, dict) else None
    sel = prefs.get("curriculum") if isinstance(prefs, dict) else None
    if isinstance(sel, dict) and sel.get("pack_id"):
        return dict(sel)
    return None


def save_curriculum_selection(selection: Dict[str, Any]) -> None:
    """Persist a validated selection under learner_profile.prefs.curriculum."""
    with history_db._connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_PROFILE_LOCK_ID,))
            conn.execute(
                "INSERT INTO learner_profile (id, name, location, profession, about, onboarded) "
                "VALUES (1, '', '', '', '', FALSE) ON CONFLICT (id) DO NOTHING"
            )
            conn.execute(
                "UPDATE learner_profile SET prefs = COALESCE(prefs, '{}'::jsonb) || %s, "
                "updated_at = now() WHERE id = 1",
                (history_db._jsonb({"curriculum": selection}),),
            )


def clear_curriculum_selection() -> None:
    """Remove learner_profile.prefs.curriculum without touching other prefs."""
    with history_db._connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (_PROFILE_LOCK_ID,))
            conn.execute(
                "UPDATE learner_profile SET prefs = COALESCE(prefs, '{}'::jsonb) - 'curriculum', "
                "updated_at = now() WHERE id = 1"
            )


def _clamp_limit(value: Any, default: int = 12, maximum: int = _VOCAB_CONTEXT_MAX) -> int:
    try:
        lim = int(value)
    except (TypeError, ValueError):
        lim = default
    return max(1, min(lim, maximum))


def _due_vocab_rows(target_language: Any = None, limit: int = 12,
                    language_code: Optional[str] = None, conn: Any = None) -> Tuple[List[Dict[str, Any]], str]:
    lim = _clamp_limit(limit, 12, _VOCAB_CONTEXT_MAX)
    code = str(language_code or "").strip().lower()[:12]
    if not code:
        code = vocab.language_code_for(target_language if target_language is not None else "")
    code = code or "en"
    langs = [code]
    raw_lang = str(target_language or "").strip().lower()
    if raw_lang and len(raw_lang) <= 40 and raw_lang not in langs:
        langs.append(raw_lang)
    placeholders = ",".join(["%s"] * len(langs))
    sql = (
        "SELECT * FROM vocabulary_entries "
        "WHERE (due_at IS NULL OR due_at <= now()) AND lower(language) IN (" + placeholders + ") "
        "ORDER BY (due_at IS NULL) ASC, due_at ASC, lapses DESC, COALESCE(last_result, 0) ASC, id DESC "
        "LIMIT %s"
    )
    close = False
    if conn is None:
        conn = history_db._connect()
        close = True
    try:
        rows = conn.execute(sql, tuple(langs) + (lim,)).fetchall() or []
    finally:
        if close:
            try:
                conn.close()
            except Exception:
                pass
    entries: List[Dict[str, Any]] = []
    for row in rows:
        pub = vocab.record_public(row)
        if pub is not None:
            pub["due"] = True
            entries.append(pub)
    return entries, code


def due_vocab_for_context(target_language: Any = None, limit: int = 12,
                          language_code: Optional[str] = None) -> List[Dict[str, Any]]:
    """Public entries due for vocabulary context (for tutor_app / lead integration)."""
    entries, _ = _due_vocab_rows(target_language=target_language, limit=limit, language_code=language_code)
    return entries


def vocab_context_line(target_language: Any = None, limit: int = 12) -> str:
    """Compact context line for the current profile target language, or ''."""
    try:
        entries = due_vocab_for_context(target_language=target_language, limit=limit)
    except Exception:
        return ""
    return vocab.context_line(entries, limit=limit)


def _send_db_unavailable(handler: Any, exc: Exception) -> None:
    try:
        handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
    except Exception:
        pass


def _handle_get_curriculum(handler: Any) -> None:
    try:
        packs = curriculum.list_packs()
    except Exception as exc:
        handler._send(500, {"ok": False, "error": "curriculum packs unavailable: " + str(exc)[:180]})
        return
    handler._send(200, {"ok": True, "packs": packs})


def _handle_get_coverage(handler: Any) -> None:
    q = _query(handler)
    pack_id = _first(q, "pack_id")
    try:
        if pack_id:
            if curriculum.get_pack(pack_id) is None:
                handler._send(404, {"ok": False, "error": "curriculum pack not found"})
                return
            selection = curriculum.validate_selection(
                pack_id, _first(q, "subject"), _first(q, "grade"), _topics_from_q(q)
            )
        else:
            try:
                saved = saved_curriculum_selection()
            except Exception as exc:
                _send_db_unavailable(handler, exc)
                return
            if not saved:
                handler._send(404, {"ok": False, "error": "no curriculum selection saved"})
                return
            if curriculum.get_pack(saved.get("pack_id")) is None:
                handler._send(404, {"ok": False, "error": "curriculum pack not found"})
                return
            topics = _topics_from_q(q)
            if not topics:
                topics = saved.get("topics") if isinstance(saved.get("topics"), list) else []
            selection = curriculum.validate_selection(
                saved.get("pack_id"), saved.get("subject"), saved.get("grade"), topics
            )
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)[:300]})
        return
    try:
        coverage = curriculum.coverage_for_goal_space(selection)
    except Exception as exc:
        _send_db_unavailable(handler, exc)
        return
    if coverage is None:
        handler._send(404, {"ok": False, "error": "curriculum pack not found"})
        return
    handler._send(200, {"ok": True, "selection": selection, "coverage": coverage})


def _handle_post_selection(handler: Any, data: Any) -> None:
    if not isinstance(data, dict):
        handler._send(400, {"ok": False, "error": "curriculum selection payload must be an object"})
        return
    pack_id = data.get("pack_id")
    if not isinstance(pack_id, str) or not pack_id.strip():
        handler._send(400, {"ok": False, "error": "pack_id is required"})
        return
    if curriculum.get_pack(pack_id) is None:
        handler._send(404, {"ok": False, "error": "curriculum pack not found"})
        return
    try:
        selection = curriculum.validate_selection(
            pack_id, data.get("subject"), data.get("grade"), data.get("topics")
        )
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)[:300]})
        return
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_PROFILE_LOCK_ID,))
                conn.execute(
                    "INSERT INTO learner_profile (id, name, location, profession, about, onboarded) "
                    "VALUES (1, '', '', '', '', FALSE) ON CONFLICT (id) DO NOTHING"
                )
                conn.execute(
                    "UPDATE learner_profile SET prefs = COALESCE(prefs, '{}'::jsonb) || %s, "
                    "updated_at = now() WHERE id = 1",
                    (history_db._jsonb({"curriculum": selection}),),
                )
            coverage = curriculum.coverage_for_goal_space(selection, conn=conn)
    except Exception as exc:
        _send_db_unavailable(handler, exc)
        return
    if coverage is None:
        handler._send(404, {"ok": False, "error": "curriculum pack not found"})
        return
    handler._send(200, {"ok": True, "selection": selection, "coverage": coverage})


def _handle_delete_selection(handler: Any) -> None:
    try:
        clear_curriculum_selection()
    except Exception as exc:
        _send_db_unavailable(handler, exc)
        return
    handler._send(200, {"ok": True})


def _handle_get_vocab_context(handler: Any) -> None:
    q = _query(handler)
    limit = _clamp_limit(_first(q, "limit", "12"), 12)
    try:
        profile = history_db.get_learner_profile()
        prefs = profile.get("prefs") if isinstance(profile, dict) else None
        target_language = ""
        if isinstance(prefs, dict):
            target_language = str(prefs.get("target_language") or "")
        entries, code = _due_vocab_rows(target_language=target_language, limit=limit)
    except Exception as exc:
        _send_db_unavailable(handler, exc)
        return
    line = vocab.context_line(entries, limit=limit)
    handler._send(200, {
        "ok": True,
        "entries": entries,
        "line": line,
        "limit": limit,
        "language": code,
        "count": len(entries),
    })


def handle_get(handler: Any, path: str) -> bool:
    if path == "/api/curriculum":
        _handle_get_curriculum(handler)
        return True
    if path == "/api/curriculum/coverage":
        _handle_get_coverage(handler)
        return True
    if path == "/api/vocab/context":
        _handle_get_vocab_context(handler)
        return True
    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == "/api/curriculum/selection":
        _handle_post_selection(handler, data)
        return True
    return False


def handle_delete(handler: Any, path: str) -> bool:
    if path == "/api/curriculum/selection":
        _handle_delete_selection(handler)
        return True
    return False
