#!/usr/bin/env python3
"""Universal chat-window tool execution bridge for Zivo (zivo_chat_tools.py).

Design mirrors zivo-memory.ts:
  * Before Pi runs, build_workspace_snapshot() writes a compact, secret-free JSON
    file referenced by ZIVO_CONTEXT_FILE so Pi's `get_workspace_state` tool can
    inspect attached PDFs/files, shelf sources, saved notes, diagrams, audiobooks,
    audio lessons, active jobs, review counts, vocabulary, study plan, and server
    capabilities without DB credentials or network access in the Pi subprocess.
  * During the turn, harness/extensions/zivo-tools.ts appends strictly validated
    action intents to ZIVO_ACTION_SPOOL (JSONL).
  * After Pi finishes, tutor_app.py calls execute_actions() inside the current
    authenticated tenant schema, enforcing guest restrictions, quotas, ownership,
    and availability checks, returning honest structured results to the chat UI.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import audio_lessons
import audiobooks
import local_tts
import diagram_harness
import diagrams_studio
import history_db
import job_service
import lecture_ingest
import mcq_jobs
import mnemonic_db
import notes_studio
import number_memory
import recap
import source_ingest
import speech_packs
import studio_jobs
import tenant
import tutor_harness

MAX_ACTIONS_PER_TURN = 8
DOC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{4,120}$")
VALID_PAGES = (
    "tutor", "tools", "today", "explore", "review", "notes", "audiobooks",
    "diagrams", "numbers", "library", "sources", "practice", "plan", "progress", "jobs",
    "vocabulary", "writing", "speaking", "profile", "account", "settings",
    "help", "shortcuts",
)
VALID_OVERLAYS = (
    "review_room", "saved", "files", "jobs_panel", "focus_sprint", "new_chat",
    "writing_panel", "speaking_start",
)
VALID_THEMES = ("light", "dark", "auto")
VALID_REASONING = ("auto", "minimal", "low", "high", "max")
ACTION_TYPES = (
    "create_audiobook",
    "create_audio_lesson",
    "create_notes",
    "create_diagram",
    "create_quiz_pack",
    "create_recap",
    "create_mnemonic",
    "save_vocabulary",
    "manage_plan",
    "manage_item",
    "manage_review",
    "manage_sources",
    "manage_profile",
    "manage_today",
    "manage_practice",
    "manage_account",
    "cancel_job",
    "navigate_ui",
    "set_preference",
    "rename_chat",
)


def _clean_line(value: Any, limit: int = 160) -> str:
    text = str(value or "").replace("\u2014", "-").replace("\u2013", "-")
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].strip()


def _safe_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value in (None, ""):
        return None
    s = str(value).strip()
    if not re.fullmatch(r"\d{1,12}", s):
        return None
    n = int(s)
    return n if n > 0 else None


def _capabilities() -> Dict[str, bool]:
    tts_ok = False
    try:
        tts_ok = bool(local_tts.tts_available())
    except Exception:
        tts_ok = False
    notes_ok = False
    try:
        notes_ok = bool(tutor_harness.pi_notes_available())
    except Exception:
        notes_ok = False
    diagrams_ok = False
    try:
        diagrams_ok = bool(tutor_harness.pi_diagrams_available() and diagrams_studio.renderer_available())
    except Exception:
        diagrams_ok = False
    cartoon_ok = False
    try:
        cartoon_ok = bool(diagram_harness.pi_available("cartoon"))
    except Exception:
        cartoon_ok = False
    mcq_ok = False
    try:
        mcq_ok = bool(tutor_harness.pi_mcq_available())
    except Exception:
        mcq_ok = False
    return {
        "tts_available": tts_ok,
        "audiobooks_available": tts_ok,
        "audio_lessons_available": tts_ok,
        "notes_available": notes_ok,
        "diagrams_available": diagrams_ok,
        "cartoon_available": cartoon_ok,
        "mcq_available": mcq_ok,
    }


def build_workspace_snapshot(
    atts: Optional[List[Dict[str, Any]]] = None,
    doc_save_ids: Optional[List[str]] = None,
    sid: str = "",
    *,
    is_guest: bool = False,
) -> Dict[str, Any]:
    """Build a compact, secret-free JSON snapshot of the learner's workspace."""
    attached: List[Dict[str, Any]] = []
    for idx, a in enumerate(atts or []):
        if not isinstance(a, dict):
            continue
        attached.append({
            "index": idx,
            "id": str(a.get("document_id") or a.get("id") or ""),
            "document_id": str(a.get("document_id") or ""),
            "filename": _clean_line(a.get("filename") or "Uploaded file", 120),
            "format": _clean_line(a.get("format") or "", 24),
            "chars": int(a.get("chars") or len(str(a.get("text") or ""))),
        })
    snap: Dict[str, Any] = {
        "session_id": str(sid or ""),
        "is_guest": bool(is_guest),
        "attached_documents": attached,
        "saved_doc_ids": [str(x) for x in (doc_save_ids or []) if x],
        "capabilities": _capabilities(),
        "sources": [],
        "notes": [],
        "diagrams": [],
        "audiobooks": [],
        "audio_lessons": [],
        "jobs": [],
        "review_summary": {},
        "review_due": [],
        "today": {},
        "quiz_packs": [],
        "exams": [],
        "question_bank": {},
        "library": {},
        "source_collections": [],
        "profile": {},
        "memories": [],
        "goal_spaces": [],
        "progress": {},
        "recaps": [],
        "speaking": {},
        "account": {},
        "vocab": {"count": 0, "recent": []},
        "plan": [],
        "number_memory": {
            "digit_letters": dict(number_memory.DIGIT_LETTERS),
            "sets": [], "active_set_id": None, "pegs": {},
        },
    }
    if is_guest:
        return snap
    try:
        docs_res = history_db.list_documents(limit=12)
        docs = docs_res.get("documents") if isinstance(docs_res, dict) else (docs_res if isinstance(docs_res, list) else [])
        snap["sources"] = [
            {
                "document_id": str(d.get("document_id") or d.get("id") or ""),
                "filename": _clean_line(d.get("filename") or "Document", 120),
                "format": _clean_line(d.get("format") or "", 24),
                "chars": int(d.get("chars") or 0),
            }
            for d in (docs or [])[:12]
            if isinstance(d, dict)
        ]
    except Exception:
        pass
    try:
        notes = history_db.list_notes(limit=10)
        snap["notes"] = [
            {"id": n.get("id"), "title": _clean_line(n.get("title") or "Untitled note", 100), "kind": str(n.get("kind") or "notes")}
            for n in (notes or [])[:10]
            if isinstance(n, dict)
        ]
    except Exception:
        pass
    try:
        dgs = history_db.list_diagrams(limit=10)
        snap["diagrams"] = [
            {"id": d.get("id"), "title": _clean_line(d.get("title") or "Untitled diagram", 100), "diagram_type": str(d.get("diagram_type") or "")}
            for d in (dgs or [])[:10]
            if isinstance(d, dict)
        ]
    except Exception:
        pass
    try:
        books = audiobooks.list_books(limit=10)
        snap["audiobooks"] = [
            {
                "id": b.get("id"),
                "title": _clean_line(b.get("title") or "Audiobook", 100),
                "status": str(b.get("status") or ""),
                "mode": str(b.get("mode") or ""),
                "chapters": int(b.get("total_chapters") or b.get("chapter_count") or len(b.get("chapters") or []) or 0),
                "ready_chapters": int(b.get("ready_chapters") or 0),
                "progress": int(b.get("progress") or 0),
                "chapter_index": int(b.get("chapter_index") or 0),
                "position_sec": round(float(b.get("position_sec") or 0.0), 1),
            }
            for b in (books or [])[:10]
            if isinstance(b, dict)
        ]
    except Exception:
        pass
    try:
        lessons = audio_lessons.list_lessons(limit=8)
        snap["audio_lessons"] = [
            {"id": l.get("id"), "title": _clean_line(l.get("title") or "Audio lesson", 100), "status": str(l.get("status") or "")}
            for l in (lessons or [])[:8]
            if isinstance(l, dict)
        ]
    except Exception:
        pass
    try:
        sc = tenant.current_schema()
        jobs = job_service.list_jobs(sc, limit=10)
        snap["jobs"] = [
            {
                "id": str(j.get("id") or ""),
                "kind": str(j.get("kind") or ""),
                "status": str(j.get("status") or ""),
                "title": _clean_line(j.get("title") or (j.get("payload") or {}).get("title") or j.get("kind") or "Job", 90),
            }
            for j in (jobs or [])[:10]
            if isinstance(j, dict)
        ]
    except Exception:
        pass
    try:
        rs = history_db.review_summary()
        if isinstance(rs, dict):
            snap["review_summary"] = {
                "due_now": int(rs.get("due_now") or 0),
                "mastered": int(rs.get("mastered") or 0),
                "familiar": int(rs.get("familiar") or 0),
                "total_items": int(rs.get("total_items") or 0),
            }
    except Exception:
        pass
    try:
        vr = history_db.list_vocabulary(limit=8)
        items = vr.get("entries") if isinstance(vr, dict) else []
        snap["vocab"] = {
            "count": int((vr or {}).get("total") if isinstance(vr, dict) and vr.get("total") is not None else len(items or [])),
            "due_now": int((vr or {}).get("due_now") or 0) if isinstance(vr, dict) else 0,
            "recent": [{"id": v.get("id"), "term": _clean_line(v.get("term") or "", 60),
                        "meaning": _clean_line(v.get("meaning") or "", 160),
                        "language": _clean_line(v.get("language") or "", 12),
                        "due": bool(v.get("due"))} for v in (items or [])[:8] if isinstance(v, dict)],
        }
    except Exception:
        pass
    try:
        plans = history_db.list_plan_items(include_done=False, limit=10)
        snap["plan"] = [
            {
                "id": p.get("id"),
                "title": _clean_line(p.get("title") or "", 100),
                "due_date": str(p.get("due_date") or ""),
                "starts_at": str(p.get("starts_at") or ""),
            }
            for p in (plans or [])[:10]
            if isinstance(p, dict)
        ]
    except Exception:
        pass
    try:
        try:
            import ledger_db
            due = ledger_db.review_queue_ext(mode="due", limit=10)
        except Exception:
            due = history_db.review_queue(mode="due", limit=10)
        items = due.get("items") if isinstance(due, dict) else []
        snap["review_due"] = []
        for it in (items or [])[:10]:
            if not isinstance(it, dict):
                continue
            row = {
                "id": it.get("id"),
                "kind": str(it.get("kind") or ""),
                "card_type": str(it.get("card_type") or ""),
                "topic": _clean_line(it.get("topic") or "", 80),
                "prompt": _clean_line(it.get("prompt") or "", 600),
                "status": str(it.get("status") or ""),
            }
            if str(it.get("kind") or "") == "quiz":
                row["options"] = [_clean_line(o, 180) for o in (it.get("options") or [])[:4]]
            elif str(it.get("kind") or "") == "flashcard":
                row["answer_text"] = _clean_line(it.get("answer_text") or "", 600)
            elif isinstance(it.get("payload"), dict) and it.get("payload"):
                row["payload"] = it.get("payload")
            snap["review_due"].append(row)
    except Exception:
        pass
    try:
        digest_data = history_db.digest()
        if isinstance(digest_data, dict):
            digest_obj = digest_data.get("digest") if isinstance(digest_data.get("digest"), dict) else digest_data
            trio = []
            for task in (digest_obj.get("todays_three") or [])[:3]:
                if isinstance(task, dict):
                    trio.append({
                        "key": str(task.get("key") or "")[:160],
                        "title": _clean_line(task.get("title") or "", 120),
                        "detail": _clean_line(task.get("detail") or "", 180),
                        "done": bool(task.get("done")),
                    })
            snap["today"] = {
                "date": str(digest_obj.get("date") or ""),
                "next_step": _clean_line(digest_obj.get("next_step") or "", 220),
                "streak": digest_obj.get("streak") if isinstance(digest_obj.get("streak"), dict) else {},
                "due": digest_obj.get("due") if isinstance(digest_obj.get("due"), dict) else {},
                "todays_three": trio,
                "loose_ends": [
                    {"kind": str(e.get("kind") or ""), "session_id": str(e.get("session_id") or ""),
                     "message_id": e.get("message_id"), "preview": _clean_line(e.get("prompt_preview") or "", 120)}
                    for e in (digest_obj.get("loose_ends") or [])[:4] if isinstance(e, dict)
                ],
            }
    except Exception:
        pass
    try:
        packs = history_db.list_quiz_packs(limit=10).get("packs") or []
        snap["quiz_packs"] = [
            {"id": p.get("id"), "title": _clean_line(p.get("title") or "", 110),
             "topic": _clean_line(p.get("topic") or "", 60), "status": p.get("status") or "",
             "difficulty": p.get("difficulty") or "", "items": int(p.get("item_count") or 0)}
            for p in packs[:10] if isinstance(p, dict)
        ]
    except Exception:
        pass
    try:
        exams = history_db.list_exams(limit=6)
        snap["exams"] = [
            {"id": e.get("id"), "title": _clean_line(e.get("title") or "", 110),
             "status": e.get("status") or "", "time_limit_sec": int(e.get("time_limit_sec") or 0)}
            for e in (exams or [])[:6] if isinstance(e, dict)
        ]
    except Exception:
        pass
    try:
        bank = history_db.list_question_bank(limit=10)
        items = bank.get("items") if isinstance(bank, dict) else (bank if isinstance(bank, list) else [])
        snap["question_bank"] = {
            "total": int(bank.get("total") or len(items or [])) if isinstance(bank, dict) else len(items or []),
            "recent": [
                {"id": b.get("id"), "kind": b.get("kind") or "", "topic": _clean_line(b.get("topic") or "", 60),
                 "prompt": _clean_line(b.get("prompt") or "", 200)}
                for b in (items or [])[:8] if isinstance(b, dict)
            ],
        }
    except Exception:
        pass
    try:
        lib = history_db.study_library()
        snap["library"] = {
            "counts": lib.get("counts") if isinstance(lib.get("counts"), dict) else {},
            "recent": [
                {"id": str(i.get("id") or "")[:40], "type": i.get("type") or "", "title": _clean_line(i.get("title") or "", 110),
                 "session_id": i.get("session_id") or "", "message_id": i.get("message_id")}
                for i in (lib.get("items") or [])[:8] if isinstance(i, dict)
            ],
        }
    except Exception:
        pass
    try:
        cols = history_db.list_document_collections()
        snap["source_collections"] = [
            {"id": c.get("id"), "name": _clean_line(c.get("name") or "", 80), "documents": int(c.get("document_count") or 0)}
            for c in (cols or [])[:20] if isinstance(c, dict)
        ]
    except Exception:
        pass
    try:
        profile = history_db.get_learner_profile()
        if isinstance(profile, dict):
            snap["profile"] = {
                k: _clean_line(profile.get(k) or "", 300 if k == "about" else 120)
                for k in ("name", "location", "profession", "about", "reading_level", "explanation_style",
                          "tone", "answer_length", "diagram_style", "ui_language", "target_language",
                          "language_level", "voice_language", "tts_voice")
            }
    except Exception:
        pass
    try:
        mems = history_db.list_learner_memories()
        snap["memories"] = [
            {"id": m.get("id"), "text": _clean_line(m.get("text") or "", 220), "kind": m.get("kind") or "fact",
             "paused": bool(m.get("paused"))}
            for m in (mems or [])[:20] if isinstance(m, dict)
        ]
    except Exception:
        pass
    try:
        goals = history_db.list_goal_spaces()
        snap["goal_spaces"] = [
            {"id": g.get("id"), "name": _clean_line(g.get("name") or "", 80),
             "description": _clean_line(g.get("description") or "", 180),
             "target_date": str(g.get("target_date") or "")}
            for g in (goals or [])[:20] if isinstance(g, dict)
        ]
    except Exception:
        pass
    try:
        ins = history_db.insights()
        mastery_data = history_db.mastery()
        topics_raw = (mastery_data or {}).get("topics") or []
        topics_compact = []
        for t in (topics_raw if isinstance(topics_raw, list) else list(topics_raw.values()) if isinstance(topics_raw, dict) else [])[:8]:
            if isinstance(t, dict):
                topics_compact.append({
                    "topic": _clean_line(t.get("topic") or "", 60),
                    "total": int(t.get("total") or 0), "due": int(t.get("due") or 0),
                    "mastered": int(t.get("mastered") or 0), "familiar": int(t.get("familiar") or 0),
                    "learning": int(t.get("learning") or 0),
                    "quiz_accuracy": t.get("quiz_accuracy"),
                })
        week = dict((ins or {}).get("week") or {})
        week.pop("days", None)
        weekly = history_db.get_weekly_review()
        weekly_compact = None
        if isinstance(weekly, dict):
            weekly_compact = {
                "confidence": weekly.get("confidence"),
                "reflection": _clean_line(weekly.get("reflection") or "", 240),
                "week_start": str(weekly.get("week_start") or ""),
                "goal_space_id": weekly.get("goal_space_id"),
            }
        snap["progress"] = {
            "totals": (ins or {}).get("totals") or {},
            "week": week,
            "topics": topics_compact,
            "weekly_review": weekly_compact,
        }
    except Exception:
        pass
    try:
        recs = history_db.list_session_recaps(limit=6)
        snap["recaps"] = [
            {"id": r.get("id"), "title": _clean_line(r.get("title") or "", 100),
             "created_at": str(r.get("created_at") or "")}
            for r in (recs or [])[:6] if isinstance(r, dict)
        ]
    except Exception:
        pass
    try:
        summary = history_db.dictation_summary()
        latest = history_db.dictation_log(limit=1)
        summary = dict(summary or {})
        summary["latest_wpm"] = ((latest.get("entries") or [{}])[0] or {}).get("wpm") or 0
        try:
            summary["vocab"] = [
                {"id": v.get("id"), "wrong": _clean_line(v.get("wrong") or "", 80),
                 "right": _clean_line(v.get("right") or "", 80), "hits": int(v.get("hits") or 1)}
                for v in (history_db.list_dictation_vocab(20) or [])[:20]
            ]
        except Exception:
            summary["vocab"] = []
        snap["speaking"] = summary
    except Exception:
        pass
    try:
        snaps = history_db.list_backups()
        snap["account"] = {"backups": len(snaps or []), "latest_backup": (snaps or [{}])[0].get("name") if snaps else None}
    except Exception:
        pass
    try:
        snap["number_memory"] = mnemonic_db.workspace_snapshot()
    except Exception:
        pass
    return snap


def read_action_spool(path: Optional[str], start_offset: int = 0) -> List[Dict[str, Any]]:
    """Read and validate queued chat tool actions from ZIVO_ACTION_SPOOL (fail-soft)."""
    if not path:
        return []
    out: List[Dict[str, Any]] = []
    try:
        with open(path, "rb") as fh:
            try:
                fh.seek(max(0, int(start_offset or 0)))
            except Exception:
                pass
            raw = fh.read().decode("utf-8", "replace")
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            act_type = str(item.get("type") or "").strip().lower()
            if act_type not in ACTION_TYPES:
                continue
            out.append(item)
            if len(out) >= MAX_ACTIONS_PER_TURN:
                break
    except Exception:
        pass
    return out


def _resolve_document_source(
    ref: Any,
    atts: List[Dict[str, Any]],
    doc_save_ids: List[str],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolve 'latest', a shelf document_id, or a filename substring to {id, filename, text, format}."""
    needle = _clean_line(ref or "", 180)
    needle_low = needle.lower()

    def _att_to_source(a: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": str(a.get("document_id") or ""),
            "filename": _clean_line(a.get("filename") or "Uploaded document", 160),
            "format": _clean_line(a.get("format") or "", 24),
            "text": str(a.get("text") or ""),
        }

    # 1. Explicit "latest" or empty ref prefers the file just dropped into this chat turn
    if not needle_low or needle_low in ("latest", "attached", "this", "current", "uploaded"):
        for a in reversed(atts or []):
            if isinstance(a, dict) and str(a.get("text") or "").strip():
                return _att_to_source(a), None
        for did in reversed(doc_save_ids or []):
            if did and DOC_ID_RE.match(str(did)):
                doc = history_db.get_document(str(did), include_text=True)
                if doc and str(doc.get("text") or "").strip():
                    return {
                        "id": str(doc.get("document_id") or did),
                        "filename": _clean_line(doc.get("filename") or "Document", 160),
                        "format": _clean_line(doc.get("format") or "", 24),
                        "text": str(doc.get("text") or ""),
                    }, None
        # Fallback to most recent shelf source
        try:
            docs_res = history_db.list_documents(limit=1)
            docs = docs_res.get("documents") if isinstance(docs_res, dict) else (docs_res or [])
            if docs and isinstance(docs[0], dict):
                did = str(docs[0].get("document_id") or docs[0].get("id") or "")
                if did:
                    doc = history_db.get_document(did, include_text=True)
                    if doc and str(doc.get("text") or "").strip():
                        return {
                            "id": str(doc.get("document_id") or did),
                            "filename": _clean_line(doc.get("filename") or "Document", 160),
                            "format": _clean_line(doc.get("format") or "", 24),
                            "text": str(doc.get("text") or ""),
                        }, None
        except Exception:
            pass
        return None, "No PDF or document is attached to this chat or saved on your shelf yet. Upload one first."

    # 2. Match exact document_id in current attachments
    for a in (atts or []):
        if not isinstance(a, dict):
            continue
        if needle == str(a.get("document_id") or "") or needle == str(a.get("id") or ""):
            if str(a.get("text") or "").strip():
                return _att_to_source(a), None

    # 3. Match exact shelf document_id
    if DOC_ID_RE.match(needle):
        doc = history_db.get_document(needle, include_text=True)
        if doc and str(doc.get("text") or "").strip():
            return {
                "id": str(doc.get("document_id") or needle),
                "filename": _clean_line(doc.get("filename") or "Document", 160),
                "format": _clean_line(doc.get("format") or "", 24),
                "text": str(doc.get("text") or ""),
            }, None

    # 4. Match filename substring in current attachments, then shelf
    for a in reversed(atts or []):
        if not isinstance(a, dict):
            continue
        fn = str(a.get("filename") or "").lower()
        if fn and (needle_low in fn or fn in needle_low) and str(a.get("text") or "").strip():
            return _att_to_source(a), None
    try:
        docs_res = history_db.list_documents(query=needle, limit=5)
        docs = docs_res.get("documents") if isinstance(docs_res, dict) else (docs_res or [])
        for d in (docs or []):
            if not isinstance(d, dict):
                continue
            did = str(d.get("document_id") or d.get("id") or "")
            if not did:
                continue
            doc = history_db.get_document(did, include_text=True)
            if doc and str(doc.get("text") or "").strip():
                return {
                    "id": str(doc.get("document_id") or did),
                    "filename": _clean_line(doc.get("filename") or "Document", 160),
                    "format": _clean_line(doc.get("format") or "", 24),
                    "text": str(doc.get("text") or ""),
                }, None
    except Exception:
        pass
    return None, "Could not find a document matching '%s'." % needle[:80]


def _fail(tool: str, error: str, *, title: str = "", page: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": False, "tool": tool, "error": _clean_line(error, 260)}
    if re.match(r"^sign in\b", out["error"], re.I):
        out["requires_sign_in"] = True
    if title:
        out["title"] = _clean_line(title, 120)
    if page:
        out["page"] = page
    return out


def _exec_create_audiobook(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_audiobook", "Sign in with Google to create audiobooks.", title="Audiobook", page="audiobooks")
    try:
        if not local_tts.tts_available():
            return _fail("create_audiobook", "Audiobook narration is unavailable right now because on-device speech synthesis is unavailable on this server.",
                         title="Audiobook", page="audiobooks")
    except Exception:
        return _fail("create_audiobook", "Speech synthesis is unavailable right now.", title="Audiobook", page="audiobooks")
    mode_raw = item.get("mode") or "read"
    try:
        mode = audiobooks.normalize_mode(mode_raw)
        cleanup = audiobooks.normalize_cleanup(item.get("cleanup"), default="off")
    except ValueError as exc:
        return _fail("create_audiobook", str(exc), title="Audiobook", page="audiobooks")
    language = "en"
    try:
        import speech_packs
        language = speech_packs.normalize_language(item.get("language") or "en")
    except Exception:
        language = str(item.get("language") or "en").strip()[:16] or "en"
    voice = str(item.get("voice") or "").strip()[:80]
    title_in = audiobooks.clean_inline(item.get("title") or "", 120)
    raw_text = str(item.get("text") or "").strip()
    doc_ref = item.get("document_id")
    source_kind = "text"
    source_ref = ""
    source_label = title_in or "Chat text"
    source_fmt = "text"
    if not raw_text or doc_ref:
        src, err = _resolve_document_source(doc_ref or "latest", atts, doc_save_ids)
        if err or not src:
            if not raw_text:
                return _fail("create_audiobook", err or "No source document found.", title="Audiobook", page="audiobooks")
        else:
            raw_text = src["text"]
            source_kind = "document" if src.get("id") else "upload"
            source_ref = src.get("id") or ""
            source_label = src.get("filename") or title_in or "Document"
            source_fmt = src.get("format") or ""
            if not title_in:
                title_in = audiobooks.title_from_filename(source_label)
    try:
        built = audiobooks.build_chapters(raw_text, title_hint=title_in)
    except ValueError as exc:
        return _fail("create_audiobook", str(exc), title=title_in or "Audiobook", page="audiobooks")
    final_title = title_in or built.get("title") or "Audiobook"
    meta = {
        "format": source_fmt,
        "source_chars": len(raw_text),
        "chapter_count": len(built.get("chapters") or []),
        "truncated": False,
        "from_chat": True,
        "cleanup": cleanup,
    }
    book = audiobooks.create_book(
        title=final_title, source_kind=source_kind, source_ref=source_ref,
        source_label=source_label, mode=mode, language=language, voice=voice,
        chapters=built.get("chapters") or [], meta=meta,
    )
    bid = int(book.get("id") or 0)
    if bid <= 0:
        return _fail("create_audiobook", "Could not save audiobook.", title=final_title, page="audiobooks")
    job = audiobooks.start_job_for_book(bid)
    if not job:
        return _fail("create_audiobook", "Audiobook queue is busy. Retry from the Audiobooks page.", title=final_title, page="audiobooks")
    return {
        "ok": True, "tool": "create_audiobook", "title": final_title,
        "summary": "Queued %d chapter%s (%s mode)." % (meta["chapter_count"], "" if meta["chapter_count"] == 1 else "s", mode),
        "id": bid, "book_id": bid, "job_id": str(job.get("id") or ""),
        "page": "audiobooks", "action_label": "Open Audiobooks", "status": "queued", "refresh_jobs": True,
    }


def _exec_create_audio_lesson(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_audio_lesson", "Sign in with Google to create audio lessons.", title="Audio lesson", page="audiobooks")
    try:
        if not local_tts.tts_available():
            return _fail("create_audio_lesson", "Audio lessons are unavailable right now because on-device speech synthesis is unavailable on this server.",
                         title="Audio lesson", page="audiobooks")
    except Exception:
        return _fail("create_audio_lesson", "Speech synthesis is unavailable right now.", title="Audio lesson", page="audiobooks")
    language = speech_packs.normalize_language(item.get("language") or "en")
    voice_a, voice_b = audio_lessons.default_voices(language)
    title_in = _clean_line(item.get("title") or "", 120)
    raw_text = str(item.get("text") or "").strip()
    source_kind = "text"; source_ref = ""; source_label = title_in or "Chat audio lesson"
    if not raw_text or item.get("document_id"):
        src, err = _resolve_document_source(item.get("document_id") or "latest", atts, doc_save_ids)
        if err or not src:
            if not raw_text:
                return _fail("create_audio_lesson", err or "No source document found.", title="Audio lesson", page="audiobooks")
        else:
            raw_text = src["text"]
            source_kind = "document" if src.get("id") else "text"
            source_ref = src.get("id") or ""
            source_label = title_in or src.get("filename") or "Document"
    try:
        script = audio_lessons.build_lesson_script(raw_text, title_hint=source_label, language=language)
    except ValueError as exc:
        return _fail("create_audio_lesson", str(exc), title=title_in or "Audio lesson", page="audiobooks")
    transcript = audio_lessons.build_transcript(script)
    lesson = audio_lessons.create_lesson(
        title=script.get("title") or title_in or "Audio lesson",
        subtitle=script.get("subtitle") or "",
        source_kind=source_kind, source_ref=source_ref, source_label=source_label,
        language=language, script=script, transcript=transcript, voice_a=voice_a, voice_b=voice_b,
    )
    lid = int(lesson.get("id") or 0)
    try:
        audio_lessons.start_background_synthesis(lid)
    except Exception as exc:
        return _fail("create_audio_lesson", "Could not start synthesis: " + str(exc)[:180], title=lesson.get("title") or "Audio lesson", page="audiobooks")
    return {
        "ok": True, "tool": "create_audio_lesson", "title": lesson.get("title") or title_in or "Audio lesson",
        "summary": "Queued two-voice audio lesson synthesis.",
        "id": lid, "page": "audiobooks", "action_label": "Open Audiobooks", "status": "queued", "refresh_jobs": True,
    }


def _exec_create_notes(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_notes", "Sign in with Google to create saved notes, flashcards or quizzes.", title="Notes studio", page="notes")
    if not tutor_harness.pi_notes_available():
        return _fail("create_notes", "Notes studio is unavailable right now.", title="Notes studio", page="notes")
    try:
        opts = notes_studio.normalize_options(item.get("mode"), item.get("style"), item.get("paper"), item.get("kind"))
    except ValueError as exc:
        return _fail("create_notes", str(exc), title="Notes studio", page="notes")
    focus = source_ingest.sanitize_focus(item.get("focus")) or ""
    url = str(item.get("url") or "").strip()
    raw_text = str(item.get("text") or "").strip()
    doc_ref = item.get("document_id")
    source_kind = "text"
    source_label = _clean_line(item.get("title") or "", 140)
    source_url = ""
    source_document_id = None
    source_text = ""

    if url:
        try:
            canonical_url = lecture_ingest.parse_youtube_url(url)[1]
            transcript = lecture_ingest.fetch_youtube_transcript(canonical_url)
            source_text = notes_studio.normalize_source_text(transcript.get("text") or "")
            if len(source_text) < 20:
                return _fail("create_notes", "That YouTube transcript was too short to build notes.", title="Notes studio", page="notes")
            source_kind = "youtube"
            source_label = source_label or str(transcript.get("title") or "YouTube lecture")[:180]
            source_url = str(transcript.get("url") or canonical_url)
        except Exception as exc:
            return _fail("create_notes", str(exc)[:240], title="Notes studio", page="notes")
    elif doc_ref or not raw_text:
        src, err = _resolve_document_source(doc_ref or "latest", atts, doc_save_ids)
        if err or not src:
            if not raw_text:
                return _fail("create_notes", err or "Provide text, a YouTube URL, or attach a PDF first.", title="Notes studio", page="notes")
        else:
            source_text = notes_studio.normalize_source_text(src["text"])
            source_kind = "document" if src.get("id") else "text"
            source_document_id = src.get("id") or None
            source_label = source_label or src.get("filename") or "Document"
    if not source_text:
        try:
            source_text = notes_studio.normalize_source_text(raw_text)
        except ValueError as exc:
            return _fail("create_notes", str(exc), title="Notes studio", page="notes")
        if len(source_text) < 20:
            return _fail("create_notes", "Need at least a few sentences of study material.", title="Notes studio", page="notes")
        first = next((ln.strip() for ln in source_text.splitlines() if ln.strip()), "")
        source_label = source_label or (first or "Chat notes")[:110]
    payload = {
        "source_kind": source_kind, "source_text": source_text, "source_label": source_label,
        "source_url": source_url, "source_document_id": source_document_id, "focus": focus,
        "mode": opts["mode"], "style": opts["style"], "paper": opts["paper"], "kind": opts["kind"],
    }
    job = studio_jobs.submit_notes_job(payload)
    jid = str(job.get("id") or "")
    kind_label = {"notes": "Notes", "revision": "Revision sheet", "flashcards": "Flashcards", "quiz": "Quiz"}.get(opts["kind"], "Notes")
    return {
        "ok": True, "tool": "create_notes", "title": "%s: %s" % (kind_label, source_label[:64]),
        "summary": "Queued in Notes studio (%s, %s)." % (opts["kind"], opts["style"]),
        "job_id": jid, "page": "notes", "action_label": "Open Notes studio", "status": "queued", "refresh_jobs": True,
    }


def _exec_create_diagram(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_diagram", "Sign in with Google to generate diagrams.", title="Diagrams", page="diagrams")
    try:
        opts = diagrams_studio.normalize_options(item.get("diagram_type"), item.get("preset"))
    except ValueError as exc:
        return _fail("create_diagram", str(exc), title="Diagrams", page="diagrams")
    is_cartoon = opts["preset"] == "cartoon"
    if is_cartoon and not diagram_harness.pi_available("cartoon"):
        return _fail("create_diagram", "Cartoon explainers are unavailable right now.", title="Diagrams", page="diagrams")
    if not is_cartoon and (not tutor_harness.pi_diagrams_available() or not diagrams_studio.renderer_available()):
        return _fail("create_diagram", "Diagrams studio is unavailable right now.", title="Diagrams", page="diagrams")
    raw_prompt = str(item.get("prompt") or "").strip()
    note_id = _safe_int(item.get("note_id"))
    doc_ref = item.get("document_id")
    focus = source_ingest.sanitize_focus(item.get("focus")) or ""
    source_kind = "prompt"
    source_text = ""
    source_label = ""
    source_ref = ""
    document_id = None
    if note_id:
        note = history_db.get_note(note_id)
        if not note:
            return _fail("create_diagram", "That note sheet was not found.", title="Diagrams", page="diagrams")
        source_kind = "note"
        source_text = diagrams_studio.normalize_source_text(notes_studio.plain_text(note))
        source_label = ("Note: " + str(note.get("title") or "Untitled notes"))[:180]
        source_ref = str(note_id)
    elif doc_ref:
        src, err = _resolve_document_source(doc_ref, atts, doc_save_ids)
        if err or not src:
            return _fail("create_diagram", err or "Source document not found.", title="Diagrams", page="diagrams")
        source_kind = "document"
        source_text = diagrams_studio.normalize_source_text(src["text"])
        source_label = src.get("filename") or "Document"
        source_ref = src.get("id") or ""
        document_id = src.get("id") or None
    elif len(raw_prompt) < 4:
        # Fall back to attached PDF if user said "diagram this" with no prompt
        src, err = _resolve_document_source("latest", atts, doc_save_ids)
        if src:
            source_kind = "document"
            source_text = diagrams_studio.normalize_source_text(src["text"])
            source_label = src.get("filename") or "Document"
            source_ref = src.get("id") or ""
            document_id = src.get("id") or None
        else:
            return _fail("create_diagram", "Describe what you want to diagram or attach a PDF first.", title="Diagrams", page="diagrams")
    else:
        first = next((ln.strip() for ln in diagrams_studio.normalize_source_text(raw_prompt, diagrams_studio.MAX_PROMPT_CHARS).splitlines() if ln.strip()), "")
        source_label = (first or "Diagram")[:110]
    if focus and source_text:
        source_text = diagrams_studio.normalize_source_text(source_ingest.apply_focus(source_text, focus, 40000))
    brief = None
    if is_cartoon:
        brief = diagrams_studio.build_cartoon_brief(
            prompt=raw_prompt, source_kind=source_kind, source_label=source_label,
            source_text=source_text if source_kind != "prompt" else "",
        )
        prompt = ""
    else:
        prompt = diagrams_studio.build_prompt(
            diagram_type=opts["diagram_type"], prompt=raw_prompt, preset=opts["preset"],
            source_kind=source_kind, source_label=source_label, source_text=source_text,
        )
    stored_prompt = diagrams_studio.normalize_source_text(raw_prompt, diagrams_studio.MAX_PROMPT_CHARS)
    if not stored_prompt and source_text:
        stored_prompt = diagrams_studio.default_source_task(opts["preset"])
    fallback_title = ("Diagram of " + source_label[:72]) if source_kind != "prompt" else (diagrams_studio._clean_inline(stored_prompt, 90) or "Diagram")
    payload: Dict[str, Any] = {
        "prompt": prompt, "diagram_type": opts["diagram_type"], "preset": opts["preset"],
        "fallback_title": fallback_title, "stored_prompt": stored_prompt,
        "source_kind": source_kind, "source_label": source_label, "source_ref": source_ref,
        "document_id": document_id, "thinking": diagrams_studio.thinking_for(),
    }
    if is_cartoon and brief:
        payload["cartoon_question"] = brief["question"]
        payload["cartoon_explanation"] = brief["explanation"]
    job = studio_jobs.submit_diagram_generate_job(payload)
    jid = str(job.get("id") or "")
    return {
        "ok": True, "tool": "create_diagram", "title": fallback_title,
        "summary": "Queued in Diagrams studio (%s, %s)." % (opts["diagram_type"], opts["preset"]),
        "job_id": jid, "page": "diagrams", "action_label": "Open Diagrams", "status": "queued", "refresh_jobs": True,
    }


def _exec_create_quiz_pack(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_quiz_pack", "Sign in with Google to generate quiz packs.", title="Quiz pack", page="practice")
    if not tutor_harness.pi_mcq_available():
        return _fail("create_quiz_pack", "Quiz pack generator is unavailable right now.", title="Quiz pack", page="practice")
    topic = _clean_line(item.get("topic") or item.get("title") or "General study", 80) or "General study"
    title = _clean_line(item.get("title") or ("Quiz: " + topic), 120) or "Quiz pack"
    diff = str(item.get("difficulty") or "standard").strip().lower()
    if diff not in ("easy", "standard", "hard", "mixed"):
        diff = "standard"
    try:
        count = max(3, min(30, int(item.get("count") or 10)))
    except (TypeError, ValueError):
        count = 10
    doc_ref = item.get("document_id")
    src = None
    if doc_ref:
        src, _ = _resolve_document_source(doc_ref, atts, doc_save_ids)
    else:
        src, _ = _resolve_document_source("latest", atts, doc_save_ids)
    if not src or not str(src.get("text") or "").strip():
        return _fail("create_quiz_pack", "Attach or select a document with study material first.", title=title, page="practice")
    source_text = str(src.get("text") or "").strip()
    source_name = _clean_line(src.get("filename") or topic, 200) or topic
    doc_id = str(src.get("id") or "").strip()
    doc = {
        "id": doc_id or "text",
        "document_id": doc_id or "text",
        "filename": source_name,
        "format": _clean_line(src.get("format") or "txt", 24) or "txt",
        "source": "chat",
        "text": source_text,
        "chars": len(source_text),
        "meta": {},
        "truncated": False,
    }
    try:
        import content_map
        import exam_profiles
        import mcq_studio

        profile = exam_profiles.resolve_profile("custom")
        scope_req = {"document_ids": [doc_id]} if doc_id else {"text": source_text}
        maps = {doc["id"]: content_map.build_content_map(doc)}
        resolution = content_map.resolve_scope(
            [doc], scope_req, words_per_item=int(profile.get("words_per_mcq") or 140), maps=maps,
        )
        plan = mcq_studio.build_plan(
            resolution.get("chunks") or [], profile,
            requested_n=count, max_items=mcq_studio.MAX_JOB_ITEMS,
        )
    except Exception as exc:
        return _fail("create_quiz_pack", "Could not plan this quiz pack: " + str(exc)[:180], title=title, page="practice")
    target = int(plan.get("target") or 0)
    batches = list(plan.get("batches") or [])
    if target < 1 or not batches:
        return _fail("create_quiz_pack", "There is not enough study material for a quiz pack. Add more text or another document.", title=title, page="practice")
    scope: Dict[str, Any] = {"document_ids": [doc_id]} if doc_id else {"text": source_text[:24000]}
    scope["topic"] = topic
    scope["count"] = count
    rk = "chat-mcq-" + hashlib.sha256((tenant.current_schema() + "|" + title + "|" + topic + "|" + str(count) + "|" + datetime.utcnow().strftime("%Y%m%d%H%M")).encode()).hexdigest()[:24]
    meta = {
        "version": 1,
        "plan": plan,
        "requested_count": count,
        "from_chat": True,
        "scope_summary": {
            "documents": [{"document_id": doc_id or None, "filename": source_name,
                           "selected_units": resolution.get("selected_words")}],
            "focus": resolution.get("focus"),
            "selected_words": resolution.get("selected_words"),
            "issues": resolution.get("issues") or [],
        },
        "warnings": [w for w in (resolution.get("issues") or []) if isinstance(w, dict)],
        "mcq": {
            "version": 1, "run_seq": 1, "active_job_id": "", "status": "queued",
            "batches_total": len(batches), "profile_id": profile.get("id"),
            "profile_digest": profile.get("digest"),
        },
    }
    created = history_db.create_mcq_pack(
        title, topic, source_name,
        request_key=rk, difficulty=diff, scope=scope,
        meta=meta, status="queued",
    )
    pack = created.get("pack") if isinstance(created, dict) else None
    if not pack:
        return _fail("create_quiz_pack", "Could not create quiz pack.", title=title, page="practice")
    pid = int(pack["id"])
    mcq_jobs.ensure_handlers()
    try:
        job = job_service.submit(
            "mcq_generate", {"pack_id": pid}, schema=tenant.current_schema(),
            dedupe_key="mcq:%d:r1" % pid, max_attempts=2,
        )
    except Exception as exc:
        try:
            history_db.finalize_mcq_pack(pid, status="failed", error=("Could not queue: " + str(exc))[:200])
        except Exception:
            pass
        return _fail("create_quiz_pack", "Could not queue quiz pack: " + str(exc)[:180], title=title, page="practice")
    history_db.attach_mcq_job(pid, job["id"])
    return {
        "ok": True, "tool": "create_quiz_pack", "title": title,
        "summary": "Queued %d %s questions." % (target, diff),
        "id": pid, "job_id": str(job.get("id") or ""),
        "page": "practice", "action_label": "Open Practice", "status": "queued", "refresh_jobs": True,
    }


def _exec_save_vocab(item: Dict[str, Any], sid: str, assistant_message_id: Optional[int], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("save_vocabulary", "Sign in with Google to save vocabulary words.", title="Vocabulary", page="vocabulary")
    term = _clean_line(item.get("term") or "", 100)
    meaning = _clean_line(item.get("meaning") or "", 320)
    lang = str(item.get("language") or "en").strip()[:12] or "en"
    if not term:
        return _fail("save_vocabulary", "Vocabulary term is required.", title="Vocabulary", page="vocabulary")
    row = history_db.save_vocabulary(
        term, meaning, language=lang, source="chat",
        source_session_id=sid or None, source_message_id=assistant_message_id, push_review=True,
    )
    return {
        "ok": True, "tool": "save_vocabulary", "title": term,
        "summary": (meaning[:80] if meaning else "Saved to Vocabulary & spaced review."),
        "id": (row or {}).get("id"), "page": "vocabulary", "action_label": "Open Vocabulary", "status": "saved",
    }


def _exec_manage_plan(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_plan", "Sign in with Google to edit your study plan.", title="Study plan", page="plan")
    action = str(item.get("action") or "add").strip().lower()
    if action == "add":
        title = _clean_line(item.get("title") or "", 120)
        if not title:
            return _fail("manage_plan", "Plan item title is required.", title="Study plan", page="plan")
        due_date = _clean_line(item.get("due_date") or "", 20) or (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        starts_at = _clean_line(item.get("starts_at") or "", 40) or None
        dur = item.get("duration_min") or 30
        row = history_db.add_plan_item(
            title, topic=_clean_line(item.get("topic") or "", 80),
            starts_at=starts_at, due_date=due_date if not starts_at else None,
            duration_min=dur, notes=_clean_line(item.get("notes") or "", 400), source="chat",
        )
        return {
            "ok": True, "tool": "manage_plan", "title": title,
            "summary": "Added to study plan (%s, %s min)." % (due_date, dur),
            "id": (row or {}).get("id"), "page": "plan", "action_label": "Open Plan", "status": "saved",
        }
    pid = _safe_int(item.get("item_id") or item.get("id"))
    if not pid:
        return _fail("manage_plan", "Valid plan item_id is required.", title="Study plan", page="plan")
    if action in ("complete", "done"):
        row = history_db.update_plan_item(pid, {"done": True, "status": "done"})
        if not row:
            return _fail("manage_plan", "Plan item #%d not found." % pid, title="Study plan", page="plan")
        return {"ok": True, "tool": "manage_plan", "title": row.get("title") or ("Task #%d" % pid),
                "summary": "Marked complete.", "id": pid, "page": "plan", "action_label": "Open Plan", "status": "updated"}
    if action == "reopen":
        row = history_db.update_plan_item(pid, {"done": False, "status": "todo"})
        if not row:
            return _fail("manage_plan", "Plan item #%d not found." % pid, title="Study plan", page="plan")
        return {"ok": True, "tool": "manage_plan", "title": row.get("title") or ("Task #%d" % pid),
                "summary": "Reopened task.", "id": pid, "page": "plan", "action_label": "Open Plan", "status": "updated"}
    if action == "delete":
        ok = history_db.delete_plan_item(pid)
        if not ok:
            return _fail("manage_plan", "Plan item #%d not found." % pid, title="Study plan", page="plan")
        return {"ok": True, "tool": "manage_plan", "title": "Plan item #%d" % pid,
                "summary": "Removed from study plan.", "id": pid, "page": "plan", "action_label": "Open Plan", "status": "deleted"}
    return _fail("manage_plan", "Unsupported plan action: " + action, title="Study plan", page="plan")


def _exec_manage_item(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_item", "Sign in with Google to modify saved items.", title="Workspace")
    target = str(item.get("target") or "").strip().lower()
    action = str(item.get("action") or "").strip().lower()
    item_id = _safe_int(item.get("id"))
    title = _clean_line(item.get("title") or "", 120)
    if not item_id:
        return _fail("manage_item", "Valid numeric item id is required.", title=target or "Item")
    if target == "note":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Note #%d" % item_id, "summary": "Deleted.", "page": "notes", "action_label": "Open Notes", "status": "deleted"}
                    if history_db.delete_note(item_id) else _fail("manage_item", "Note not found.", page="notes"))
        if action == "rename" and title:
            row = history_db.update_note(item_id, title=title)
            if not row:
                return _fail("manage_item", "Note not found.", page="notes")
            return {"ok": True, "tool": "manage_item", "title": title, "summary": "Renamed note sheet.", "id": item_id,
                    "page": "notes", "action_label": "Open Notes", "status": "updated"}
        if action == "study":
            note = history_db.get_note(item_id)
            if not note:
                return _fail("manage_item", "Note not found.", page="notes")
            try:
                text = notes_studio.build_study_text(note)
            except ValueError as exc:
                return _fail("manage_item", str(exc)[:220], title=note.get("title") or "Note sheet", page="notes")
            raw = text.encode("utf-8")
            filename = (str(note.get("title") or "Notes sheet")[:110].strip() or "Notes sheet") + " (notes).txt"
            saved = history_db.save_document(
                filename, "txt", text, sha256=hashlib.sha256(raw).hexdigest(), bytes_len=len(raw),
                mime="text/plain", meta={"format": "txt", "notes_sheet_id": item_id}, source="notes",
            )
            doc = (saved or {}).get("document") or {}
            return {"ok": True, "tool": "manage_item", "title": note.get("title") or "Note sheet",
                    "summary": "Saved the note sheet to your Sources shelf (deduped)." if (saved or {}).get("deduped")
                    else "Saved the note sheet to your Sources shelf.",
                    "id": doc.get("id") or doc.get("document_id"), "page": "sources", "action_label": "Open Sources",
                    "status": "saved"}
        if action == "review":
            try:
                result = history_db.seed_note_review_items(item_id)
            except Exception as exc:
                return _fail("manage_item", "Could not send to review: " + str(exc)[:160], page="notes")
            if result is None:
                return _fail("manage_item", "Note not found.", page="notes")
            if not result.get("total"):
                return _fail("manage_item", "Generate flashcards or quiz questions first, then send them to review.", page="notes")
            return {"ok": True, "tool": "manage_item", "title": "Note #%d" % item_id,
                    "summary": "Sent %d item%s to spaced review (%d already existed)." % (
                        int(result.get("added") or 0), "" if int(result.get("added") or 0) == 1 else "s",
                        int(result.get("existing") or 0)),
                    "id": item_id, "page": "review", "action_label": "Open Review", "status": "saved", "refresh_review": True}
    elif target == "diagram":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Diagram #%d" % item_id, "summary": "Deleted.", "page": "diagrams", "action_label": "Open Diagrams", "status": "deleted"}
                    if history_db.delete_diagram(item_id) else _fail("manage_item", "Diagram not found.", page="diagrams"))
        if action == "rename" and title:
            existing = history_db.get_diagram(item_id)
            if not existing:
                return _fail("manage_item", "Diagram not found.", page="diagrams")
            spec = json.loads(json.dumps(existing.get("spec") or {}))
            if not isinstance(spec.get("meta"), dict):
                spec["meta"] = {}
            spec["meta"]["title"] = title
            try:
                diagrams_studio.validate_and_render(spec)
            except diagrams_studio.DiagramRenderError:
                return _fail("manage_item", "That title update is not valid for this diagram.", page="diagrams")
            row = history_db.update_diagram(item_id, title=title, spec=spec)
            if not row:
                return _fail("manage_item", "Diagram not found.", page="diagrams")
            return {"ok": True, "tool": "manage_item", "title": title, "summary": "Renamed diagram.", "id": item_id,
                    "page": "diagrams", "action_label": "Open Diagrams", "status": "updated"}
        if action == "refine":
            existing = history_db.get_diagram(item_id)
            if not existing:
                return _fail("manage_item", "Diagram not found.", page="diagrams")
            instruction = _clean_line(item.get("instruction") or item.get("prompt") or "", 6000)
            if len(instruction) < 2:
                return _fail("manage_item", "Describe how you want to refine this diagram.", page="diagrams")
            is_cartoon = diagrams_studio.is_cartoon_diagram(existing)
            if is_cartoon and not diagram_harness.pi_available("cartoon"):
                return _fail("manage_item", "Cartoon explainers are unavailable right now.", page="diagrams")
            if not is_cartoon and (not tutor_harness.pi_diagrams_available() or not diagrams_studio.renderer_available()):
                return _fail("manage_item", "Diagrams studio is unavailable right now.", page="diagrams")
            brief = None
            try:
                if is_cartoon:
                    brief = diagrams_studio.build_cartoon_refine_brief(
                        title=existing.get("title") or "",
                        original_prompt=existing.get("prompt") or "",
                        instruction=instruction,
                    )
                    prompt = ""
                else:
                    prompt = diagrams_studio.build_refine_prompt(
                        diagram_type=existing["diagram_type"], current_spec=existing.get("spec") or {},
                        preset=existing.get("preset") or "classic", instruction=instruction,
                    )
            except ValueError as exc:
                return _fail("manage_item", str(exc)[:240], page="diagrams")
            except Exception:
                return _fail("manage_item", "Diagrams studio is unavailable right now.", page="diagrams")
            payload: Dict[str, Any] = {
                "diagram_id": int(existing["id"]), "instruction": instruction, "prompt": prompt,
                "diagram_type": existing["diagram_type"],
                "preset": "cartoon" if is_cartoon else (existing.get("preset") or "classic"),
                "fallback_title": existing.get("title") or "Untitled diagram",
                "thinking": diagrams_studio.thinking_for(),
            }
            if is_cartoon and brief:
                existing_spec = existing.get("spec") if isinstance(existing.get("spec"), dict) else {}
                payload["original_prompt"] = str(existing_spec.get("prompt") or existing.get("prompt") or "")
                payload["cartoon_question"] = brief["question"]
                payload["cartoon_explanation"] = brief["explanation"]
            job = studio_jobs.submit_diagram_refine_job(payload)
            return {"ok": True, "tool": "manage_item", "title": existing.get("title") or "Diagram",
                    "summary": "Queued diagram refinement.", "id": item_id, "job_id": str(job.get("id") or ""),
                    "page": "diagrams", "action_label": "Open Diagrams", "status": "queued", "refresh_jobs": True}
        if action == "study":
            diagram = history_db.get_diagram(item_id)
            if not diagram:
                return _fail("manage_item", "Diagram not found.", page="diagrams")
            try:
                text = diagrams_studio.build_study_text(diagram)
            except ValueError as exc:
                return _fail("manage_item", str(exc)[:220], title=diagram.get("title") or "Diagram", page="diagrams")
            raw = text.encode("utf-8")
            filename = (str(diagram.get("title") or "Diagram")[:110].strip() or "Diagram") + " (diagram).txt"
            saved = history_db.save_document(
                filename, "txt", text, sha256=hashlib.sha256(raw).hexdigest(), bytes_len=len(raw),
                mime="text/plain", meta={"format": "txt", "diagram_id": item_id}, source="diagram",
            )
            doc = (saved or {}).get("document") or {}
            return {"ok": True, "tool": "manage_item", "title": diagram.get("title") or "Diagram",
                    "summary": "Saved the diagram notes to your Sources shelf (deduped)." if (saved or {}).get("deduped")
                    else "Saved the diagram notes to your Sources shelf.",
                    "id": doc.get("id") or doc.get("document_id"), "page": "sources", "action_label": "Open Sources",
                    "status": "saved"}
    elif target == "audiobook":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Audiobook #%d" % item_id, "summary": "Deleted.", "page": "audiobooks", "action_label": "Open Audiobooks", "status": "deleted"}
                    if audiobooks.delete_book(item_id) else _fail("manage_item", "Audiobook not found.", page="audiobooks"))
        if action == "rename" and title:
            row = audiobooks.update_book(item_id, title=title)
            if not row:
                return _fail("manage_item", "Audiobook not found.", page="audiobooks")
            return {"ok": True, "tool": "manage_item", "title": title, "summary": "Renamed audiobook.", "id": item_id, "page": "audiobooks", "action_label": "Open Audiobooks", "status": "updated"}
        if action == "retry":
            existing = audiobooks.get_book(item_id, include_chapters=False)
            if not existing:
                return _fail("manage_item", "Audiobook not found.", page="audiobooks")
            if str(existing.get("status") or "") == "ready":
                return {"ok": True, "tool": "manage_item", "title": existing.get("title") or ("Audiobook #%d" % item_id),
                        "summary": "Audiobook is already ready.", "id": item_id, "page": "audiobooks",
                        "action_label": "Open Audiobooks", "status": "ready"}
            try:
                if not local_tts.tts_available():
                    return _fail("manage_item", "Audiobook narration is unavailable right now because on-device speech synthesis is unavailable on this server.",
                                 title="Audiobook", page="audiobooks")
            except Exception:
                return _fail("manage_item", "Speech synthesis is unavailable right now.", title="Audiobook", page="audiobooks")
            # An active build keeps running instead of spawning a duplicate job.
            existing_job_id = str(existing.get("job_id") or "")
            if existing_job_id and str(existing.get("status") or "") in ("queued", "preparing", "synthesizing"):
                try:
                    current = job_service.get(tenant.current_schema(), existing_job_id)
                except Exception:
                    current = None
                if current and str(current.get("status") or "") in ("pending", "running"):
                    return {"ok": True, "tool": "manage_item", "title": existing.get("title") or ("Audiobook #%d" % item_id),
                            "summary": "Narration is already in progress.", "id": item_id,
                            "job_id": existing_job_id, "page": "audiobooks", "action_label": "Open Audiobooks",
                            "status": "queued", "refresh_jobs": True}
            try:
                reset = audiobooks.reset_for_retry(item_id)
            except Exception as exc:
                return _fail("manage_item", "Could not retry audiobook: " + str(exc)[:160], page="audiobooks")
            if not reset:
                return _fail("manage_item", "Audiobook not found.", page="audiobooks")
            if str(reset.get("status") or "") == "ready":
                return {"ok": True, "tool": "manage_item", "title": reset.get("title") or ("Audiobook #%d" % item_id),
                        "summary": "Audiobook is already ready.", "id": item_id, "page": "audiobooks",
                        "action_label": "Open Audiobooks", "status": "ready"}
            job = audiobooks.start_job_for_book(item_id)
            if not job:
                return _fail("manage_item", "Could not retry audiobook right now.", page="audiobooks")
            return {"ok": True, "tool": "manage_item", "title": reset.get("title") or ("Audiobook #%d" % item_id),
                    "summary": "Retry queued.", "id": item_id, "job_id": str(job.get("id") or ""),
                    "page": "audiobooks", "action_label": "Open Audiobooks", "status": "queued", "refresh_jobs": True}
    elif target == "audio_lesson":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Audio lesson #%d" % item_id, "summary": "Deleted.", "page": "audiobooks", "action_label": "Open Audiobooks", "status": "deleted"}
                    if audio_lessons.delete_lesson(item_id) else _fail("manage_item", "Audio lesson not found.", page="audiobooks"))
        if action == "retry":
            existing = audio_lessons.get_lesson(item_id, include_segments=False)
            if not existing:
                return _fail("manage_item", "Audio lesson not found.", page="audiobooks")
            try:
                if not local_tts.tts_available():
                    return _fail("manage_item", "Audio lessons are unavailable right now because on-device speech synthesis is unavailable on this server.",
                                 title=existing.get("title") or "Audio lesson", page="audiobooks")
            except Exception:
                return _fail("manage_item", "Speech synthesis is unavailable right now.", title="Audio lesson", page="audiobooks")
            try:
                reset = audio_lessons.reset_for_retry(item_id)
                if not reset:
                    return _fail("manage_item", "Audio lesson not found.", page="audiobooks")
                audio_lessons.start_background_synthesis(item_id)
            except Exception as exc:
                return _fail("manage_item", "Could not retry audio lesson: " + str(exc)[:160], page="audiobooks")
            return {"ok": True, "tool": "manage_item", "title": reset.get("title") or existing.get("title") or "Audio lesson",
                    "summary": "Audio lesson retry queued.", "id": item_id, "page": "audiobooks",
                    "action_label": "Open Audiobooks", "status": "queued", "refresh_jobs": True}
    elif target == "vocabulary":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Word #%d" % item_id, "summary": "Removed.", "page": "vocabulary", "action_label": "Open Vocabulary", "status": "deleted"}
                    if history_db.delete_vocabulary(item_id) else _fail("manage_item", "Vocabulary entry not found.", page="vocabulary"))
        if action == "grade":
            grade = str(item.get("grade") or "").strip().lower()
            if grade not in ("again", "hard", "good", "easy"):
                return _fail("manage_item", "grade must be one of again, hard, good, easy.", page="vocabulary")
            try:
                result = history_db.grade_vocabulary(item_id, grade, elapsed_ms=item.get("elapsed_ms", 0))
            except ValueError as exc:
                return _fail("manage_item", str(exc)[:220], page="vocabulary")
            if result is None:
                return _fail("manage_item", "Vocabulary entry not found.", page="vocabulary")
            entry = result.get("entry") if isinstance(result, dict) else {}
            term = _clean_line((entry or {}).get("term") or ("Word #%d" % item_id), 80)
            return {"ok": True, "tool": "manage_item", "title": term,
                    "summary": "Graded %s." % grade,
                    "id": item_id, "page": "vocabulary", "action_label": "Open Vocabulary", "status": "graded", "refresh_review": True}
    elif target == "recap":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Recap #%d" % item_id, "summary": "Deleted.", "page": "speaking", "action_label": "Open Speaking lab", "status": "deleted"}
                    if history_db.delete_session_recap(item_id) else _fail("manage_item", "Recap not found.", page="speaking"))
    elif target == "dictation_vocab":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Dictation correction #%d" % item_id, "summary": "Removed learned correction.", "page": "speaking", "action_label": "Open Speaking lab", "status": "deleted"}
                    if history_db.delete_dictation_vocab(item_id) else _fail("manage_item", "Dictation vocabulary entry not found.", page="speaking"))
    return _fail("manage_item", "Unsupported action '%s' for '%s'." % (action, target))


def _exec_cancel_job(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("cancel_job", "Sign in with Google to manage background jobs.", title="Jobs", page="jobs")
    jid = str(item.get("job_id") or "").strip()
    if not JOB_ID_RE.match(jid):
        return _fail("cancel_job", "Valid job_id is required.", title="Jobs", page="jobs")
    res = job_service.cancel(tenant.current_schema(), jid)
    if not res:
        return _fail("cancel_job", "Job '%s' was not found or already finished." % jid[:40], title="Jobs", page="jobs")
    status = str(res.get("status") or "")
    did_cancel = bool(status == "cancelled" or res.get("cancel_requested"))
    if not did_cancel:
        return _fail("cancel_job", "Job '%s' is already finishing (%s)." % (jid[:40], status or "unknown"),
                     title="Jobs", page="jobs")
    return {"ok": True, "tool": "cancel_job", "title": "Cancelled job", "summary": jid[:40], "job_id": jid,
            "page": "jobs", "action_label": "Open Jobs", "status": status or "cancelled", "refresh_jobs": True}


def _exec_navigate_ui(item: Dict[str, Any]) -> Dict[str, Any]:
    page = str(item.get("page") or "").strip().lower()
    overlay = str(item.get("overlay") or "").strip().lower()
    if page and page in VALID_PAGES:
        label = page.replace("_", " ").capitalize()
        return {"ok": True, "tool": "navigate_ui", "title": "Opened " + label,
                "summary": "Switched workspace view.", "page": page, "ui_action": {"type": "navigate", "page": page}, "status": "opened"}
    if overlay and overlay in VALID_OVERLAYS:
        label = overlay.replace("_", " ").capitalize()
        return {"ok": True, "tool": "navigate_ui", "title": "Opened " + label,
                "summary": "Opened right in your workspace.", "ui_action": {"type": "overlay", "overlay": overlay}, "status": "opened"}
    return _fail("navigate_ui", "Unknown page or overlay.")


def _exec_set_preference(item: Dict[str, Any]) -> Dict[str, Any]:
    changes: Dict[str, Any] = {}
    parts: List[str] = []
    theme = str(item.get("theme") or "").strip().lower()
    if theme in VALID_THEMES:
        changes["theme"] = theme
        parts.append("Theme: " + theme)
    if isinstance(item.get("voice_enabled"), bool):
        changes["voice_enabled"] = item["voice_enabled"]
        parts.append("Voice: " + ("on" if item["voice_enabled"] else "off"))
    rm = str(item.get("reasoning_mode") or "").strip().lower()
    if rm in VALID_REASONING:
        changes["reasoning_mode"] = rm
        parts.append("Reasoning: " + rm)
    if not changes:
        return _fail("set_preference", "No valid preference provided.")
    return {"ok": True, "tool": "set_preference", "title": "Updated settings",
            "summary": " · ".join(parts), "ui_action": {"type": "preference", "changes": changes}, "status": "updated"}


def _exec_rename_chat(item: Dict[str, Any], sid: str, *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("rename_chat", "Sign in with Google to rename chats.", title="Chat")
    title = _clean_line(item.get("title") or "", 100)
    if not sid or not title:
        return _fail("rename_chat", "Chat title is required.", title="Chat")
    row = history_db.rename_session(sid, title)
    if not row:
        return _fail("rename_chat", "Could not rename this chat.", title=title)
    return {"ok": True, "tool": "rename_chat", "title": "Renamed chat",
            "summary": title, "ui_action": {"type": "rename_chat", "title": title}, "status": "updated"}


def _exec_create_recap(item: Dict[str, Any], sid: str, *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_recap", "Sign in with Google to save a session recap.", title="Session recap", page="speaking")
    text = str(item.get("text") or "").strip()
    if not text:
        if not sid:
            return _fail("create_recap", "No conversation text to recap yet.", title="Session recap", page="speaking")
        try:
            sess = history_db.get_session_with_messages(sid)
        except Exception as exc:
            return _fail("create_recap", "Could not read this chat: " + str(exc)[:160], title="Session recap", page="speaking")
        if not sess:
            return _fail("create_recap", "Could not open this chat.", title="Session recap", page="speaking")
        lines: List[str] = []
        for m in (sess.get("messages") or [])[-30:]:
            if not isinstance(m, dict):
                continue
            who = "Learner" if str(m.get("role") or "") == "user" else "Zivo"
            body = _clean_line(m.get("content") or "", 1500)
            if body:
                lines.append("%s: %s" % (who, body))
        text = "\n".join(lines).strip()
    if not text:
        return _fail("create_recap", "No conversation text to recap yet.", title="Session recap", page="speaking")
    if len(text) > 12000:
        text = text[-12000:]
    try:
        try:
            duration = float(item.get("duration_sec") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        structured = recap.structure_recap(text, duration)
        saved = history_db.save_session_recap(
            text, session_id=(sid or None), duration_sec=structured.get("duration_sec") or 0.0, structured=structured,
        )
    except ValueError as exc:
        return _fail("create_recap", str(exc)[:240], title="Session recap", page="speaking")
    if not saved:
        return _fail("create_recap", "Could not save that recap.", title="Session recap", page="speaking")
    notes = saved.get("notes") or []
    cards = saved.get("cards") or []
    return {"ok": True, "tool": "create_recap", "title": saved.get("title") or "Session recap",
            "summary": "Saved recap with %d note%s and %d suggested card%s." % (
                len(notes), "" if len(notes) == 1 else "s", len(cards), "" if len(cards) == 1 else "s"),
            "id": saved.get("id"), "page": "speaking", "action_label": "Open Speaking lab", "status": "saved"}


def _exec_create_mnemonic(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_mnemonic", "Sign in with Google to save number stories and review cards.", title="Number memory", page="numbers")
    raw_number = item.get("number")
    try:
        chunk_size = item.get("chunk_size")
        title = _clean_line(item.get("title") or "", 100)
        story_text = item.get("story")
        if story_text is not None:
            story_text = str(story_text).strip() or None
        out = mnemonic_db.create_story(
            raw_number, chunk_size=chunk_size, set_id=item.get("set_id"),
            title=title, story=story_text, source="chat",
        )
        study_out = None
        if item.get("study", True):
            study_out = mnemonic_db.seed_story_items(out["story"]["id"])
    except ValueError as exc:
        return _fail("create_mnemonic", str(exc)[:240], title="Number memory", page="numbers")
    except Exception as exc:
        return _fail("create_mnemonic", "Could not save that number story: " + str(exc)[:180],
                     title="Number memory", page="numbers")
    story = out["story"]
    summary = "Saved story for %s (%d scene%s)." % (
        story.get("number") or "", int(story.get("chunk_count") or 0),
        "" if int(story.get("chunk_count") or 0) == 1 else "s",
    )
    if study_out:
        summary += " Added %d review card%s." % (
            int(study_out.get("added") or 0), "" if int(study_out.get("added") or 0) == 1 else "s")
    return {
        "ok": True, "tool": "create_mnemonic", "title": story.get("title") or "Number story",
        "summary": summary, "id": story.get("id"), "story_id": story.get("id"),
        "page": "numbers", "action_label": "Open Number memory", "status": "saved",
        "refresh_review": bool(study_out and study_out.get("added")),
    }


def _exec_manage_review(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_review", "Sign in with Google to manage spaced review.", title="Review", page="review")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action == "open":
        return {"ok": True, "tool": "manage_review", "title": "Opened Review room",
                "summary": "Switched to spaced review.", "ui_action": {"type": "overlay", "overlay": "review_room"},
                "status": "opened"}
    item_id = _safe_int(item.get("item_id") if item.get("item_id") is not None else item.get("id"))
    if action in ("answer", "answer_quiz", "quiz"):
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Review", page="review")
        raw_selected = item.get("selected")
        if isinstance(raw_selected, bool) or not isinstance(raw_selected, int) or not 0 <= raw_selected <= 3:
            return _fail("manage_review", "selected must be an integer from 0 to 3.", title="Review", page="review")
        confidence = str(item.get("confidence") or "").strip().lower() or None
        if confidence is not None and confidence not in ("sure", "unsure", "guess"):
            confidence = None
        hints_used = item.get("hints_used", 0)
        if isinstance(hints_used, bool) or not isinstance(hints_used, int) or hints_used < 0:
            hints_used = 0
        try:
            result = history_db.review_quiz_answer(
                item_id, raw_selected, elapsed_ms=item.get("elapsed_ms", 0),
                confidence=confidence, hints_used=hints_used,
            )
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:260], title="Review", page="review")
        if result is None:
            return _fail("manage_review", "Review item #%d was not found." % item_id, title="Review", page="review")
        correct = bool(result.get("correct"))
        explanation = _clean_line(result.get("explanation") or "", 220)
        summary = ("Correct. " if correct else "Not quite. ") + "Correct answer: " + _clean_line(result.get("correct_text") or "", 180)
        if explanation:
            summary += " " + explanation
        return {"ok": True, "tool": "manage_review", "title": "Correct!" if correct else "Answer saved",
                "summary": summary[:400], "id": item_id, "page": "review", "action_label": "Open Review",
                "status": "correct" if correct else "graded", "refresh_review": True}
    if action in ("grade", "grade_card", "flashcard"):
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Review", page="review")
        grade = str(item.get("grade") or "good").strip().lower()
        if grade not in ("again", "hard", "good", "easy"):
            return _fail("manage_review", "grade must be one of again, hard, good or easy.", title="Review", page="review")
        try:
            result = history_db.record_flashcard_grade(item_id=item_id, grade=grade, elapsed_ms=item.get("elapsed_ms", 0))
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:260], title="Review", page="review")
        if result is None:
            return _fail("manage_review", "Flashcard #%d was not found." % item_id, title="Review", page="review")
        return {"ok": True, "tool": "manage_review", "title": "Flashcard graded",
                "summary": "Rated %s." % grade, "id": item_id, "page": "review", "action_label": "Open Review",
                "status": "graded", "refresh_review": True}
    if action in ("grade_vocab", "vocab"):
        entry_id = _safe_int(item.get("entry_id") if item.get("entry_id") is not None else item.get("id"))
        if not entry_id:
            return _fail("manage_review", "Valid vocabulary entry id is required.", title="Vocabulary", page="vocabulary")
        grade = str(item.get("grade") or "good").strip().lower()
        if grade not in ("again", "hard", "good", "easy"):
            return _fail("manage_review", "grade must be one of again, hard, good or easy.", title="Vocabulary", page="vocabulary")
        try:
            result = history_db.grade_vocabulary(entry_id, grade, elapsed_ms=item.get("elapsed_ms", 0))
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:220], title="Vocabulary", page="vocabulary")
        if result is None:
            return _fail("manage_review", "Vocabulary entry #%d was not found." % entry_id, title="Vocabulary", page="vocabulary")
        entry = result.get("entry") if isinstance(result, dict) else {}
        return {"ok": True, "tool": "manage_review", "title": "Vocabulary graded",
                "summary": "Rated %s." % grade, "id": entry_id, "page": "vocabulary",
                "action_label": "Open Vocabulary", "status": "graded", "refresh_review": True}
    if action in ("known", "mark_known"):
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Review", page="review")
        try:
            result = history_db.mark_review_item_known(item_id, elapsed_ms=item.get("elapsed_ms", 0))
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:260], title="Review", page="review")
        if result is None:
            return _fail("manage_review", "Review item #%d was not found." % item_id, title="Review", page="review")
        return {"ok": True, "tool": "manage_review", "title": "Marked as known",
                "summary": "Scheduled as easy and spot-checked later.", "id": item_id, "page": "review",
                "action_label": "Open Review", "status": "updated", "refresh_review": True}
    if action in ("snooze", "unsnooze"):
        try:
            import growth_db
        except Exception:
            return _fail("manage_review", "Spaced review snooze is unavailable right now.", title="Review", page="review")
        queue = bool(item.get("queue"))
        days = item.get("days") if item.get("days") is not None else item.get("duration_days", 1)
        try:
            if action == "snooze":
                result = growth_db.snooze_review(days=days, item_id=item_id, queue=queue)
                summary = "Snoozed %d item%s for %s day%s." % (
                    int(result.get("updated") or 0), "" if int(result.get("updated") or 0) == 1 else "s",
                    result.get("days"), "" if int(result.get("days") or 1) == 1 else "s")
            else:
                result = growth_db.unsnooze_review(item_id=item_id, queue=queue)
                summary = "Cleared snooze on %d item%s." % (
                    int(result.get("updated") or 0), "" if int(result.get("updated") or 0) == 1 else "s")
        except LookupError as exc:
            return _fail("manage_review", str(exc)[:220], title="Review", page="review")
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:220], title="Review", page="review")
        return {"ok": True, "tool": "manage_review", "title": "Review snoozed" if action == "snooze" else "Snooze cleared",
                "summary": summary, "page": "review", "action_label": "Open Review", "status": "updated", "refresh_review": True}
    if action == "attempt":
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Review", page="review")
        try:
            import ledger_db
        except Exception:
            return _fail("manage_review", "Typed review cards are unavailable right now.", title="Review", page="review")
        response: Any = item.get("response_payload")
        if response is None:
            if item.get("selected") is not None:
                response = item.get("selected")
            elif item.get("response_text") is not None:
                response = str(item.get("response_text"))
            elif item.get("response_values") is not None:
                response = item.get("response_values")
            elif item.get("marked") is not None or item.get("explanation") is not None or item.get("response_action") is not None:
                response = {
                    "marked": item.get("marked") if isinstance(item.get("marked"), list) else [],
                    "explanation": str(item.get("explanation") or ""),
                    "action": str(item.get("response_action") or "check"),
                }
        if response is None:
            return _fail("manage_review", "Provide selected, response_text, response_values or codereview marked/explanation for attempt.", title="Review", page="review")
        confidence = str(item.get("confidence") or "").strip().lower() or None
        if confidence is not None and confidence not in ("sure", "unsure", "guess"):
            confidence = None
        try:
            result = ledger_db.attempt(
                item_id, response, confidence=confidence, hints_used=item.get("hints_used", 0),
                elapsed_ms=item.get("elapsed_ms", 0),
            )
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:260], title="Review", page="review")
        except LookupError as exc:
            return _fail("manage_review", str(exc)[:240], title="Review", page="review")
        if result is None:
            return _fail("manage_review", "Review item #%d was not found." % item_id, title="Review", page="review")
        correct = bool(result.get("correct"))
        reason = ""
        detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
        if isinstance(detail, dict):
            reason = _clean_line(detail.get("reason") or "", 200)
        explanation = _clean_line(result.get("explanation") or "", 220)
        lead = "Correct." if correct else "Not quite."
        if reason.lower().startswith("correct") or reason.lower().startswith("not quite"):
            summary = reason
        else:
            summary = lead + ((" " + reason) if reason else "")
        if explanation and explanation.lower() not in summary.lower():
            summary += " " + explanation
        return {"ok": True, "tool": "manage_review", "title": "Correct!" if correct else "Answer saved",
                "summary": summary.strip()[:400], "id": item_id, "page": "review", "action_label": "Open Review",
                "status": "correct" if correct else "graded", "refresh_review": True}
    if action in ("say_back_start", "say_back"):
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Review", page="review")
        try:
            import ledger_db
            out = ledger_db.start_say_back(item_id)
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:240], title="Say it back", page="review")
        except Exception as exc:
            return _fail("manage_review", "Could not start say-back: " + str(exc)[:160], title="Say it back", page="review")
        if out is None:
            return _fail("manage_review", "Review item #%d was not found." % item_id, title="Say it back", page="review")
        rubric = out.get("rubric") if isinstance(out.get("rubric"), list) else []
        labels = []
        for pt in rubric[:6]:
            if isinstance(pt, dict):
                labels.append(_clean_line(pt.get("label") or "", 90))
            elif isinstance(pt, str):
                labels.append(_clean_line(pt, 90))
        prompt = _clean_line(out.get("prompt") or "", 500)
        summary = prompt if prompt.lower().startswith("say it back") or prompt.lower().startswith("say this back") else ("Say this back in your own words: " + prompt)
        if labels:
            summary += " Include: " + "; ".join([x for x in labels if x])
        return {"ok": True, "tool": "manage_review", "title": "Say it back",
                "summary": summary[:600], "id": out.get("item_id") or item_id,
                "source_item_id": out.get("source_item_id"), "page": "review",
                "action_label": "Open Review", "status": "ready"}
    if action in ("say_back_attempt", "say_back_grade"):
        if not item_id:
            return _fail("manage_review", "Valid review item_id is required.", title="Say it back", page="review")
        text = str(item.get("response_text") or item.get("text") or "").strip()
        if len(text) < 20:
            return _fail("manage_review", "Write at least 20 characters explaining the idea in your own words.", title="Say it back", page="review")
        try:
            import ledger_db
            confidence = str(item.get("confidence") or "").strip().lower() or None
            if confidence is not None and confidence not in ("sure", "unsure", "guess"):
                confidence = None
            out = ledger_db.attempt_say_back(item_id, text, confidence=confidence, elapsed_ms=item.get("elapsed_ms", 0))
        except ValueError as exc:
            return _fail("manage_review", str(exc)[:240], title="Say it back", page="review")
        except LookupError as exc:
            return _fail("manage_review", str(exc)[:240], title="Say it back", page="review")
        except Exception as exc:
            return _fail("manage_review", "Could not grade say-back: " + str(exc)[:160], title="Say it back", page="review")
        if out is None:
            return _fail("manage_review", "Review item #%d was not found." % item_id, title="Say it back", page="review")
        correct = bool(out.get("correct"))
        covered = [_clean_line(x, 80) for x in (out.get("covered") or [])[:6]]
        missed = [_clean_line(x, 80) for x in (out.get("missed") or [])[:6]]
        summary = "Score %d%%. Covered: %s.%s" % (
            int(out.get("percent") or 0), ", ".join(covered) if covered else "none",
            (" Missed: " + ", ".join(missed) + ".") if missed else "")
        return {"ok": True, "tool": "manage_review", "title": "Say-back graded" if not correct else "Say-back correct",
                "summary": summary[:400], "id": item_id, "page": "review", "action_label": "Open Review",
                "status": "graded", "refresh_review": True}
    return _fail("manage_review", "Unsupported review operation: " + action if action else "A review operation is required.", title="Review", page="review")


def _exec_manage_sources(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_sources", "Sign in with Google to manage your Sources shelf.", title="Sources", page="sources")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action == "add_url":
        url = str(item.get("url") or "").strip()
        if not url:
            return _fail("manage_sources", "A link URL is required.", title="Sources", page="sources")
        cid = _safe_int(item.get("collection_id")) if item.get("collection_id") not in (None, "") else None
        try:
            result = source_ingest.ingest_url_document(url, cid)
        except Exception as exc:
            if exc.__class__.__name__ == "RateLimitError":
                return _fail("manage_sources", str(exc)[:220], title="Sources", page="sources")
            if isinstance(exc, ValueError):
                return _fail("manage_sources", str(exc)[:260], title="Sources", page="sources")
            return _fail("manage_sources", "Could not import that link right now.", title="Sources", page="sources")
        if not isinstance(result, dict) or not result.get("ok"):
            msg = str((result or {}).get("error") or "Could not read that link.")[:260]
            return _fail("manage_sources", msg, title="Sources", page="sources")
        doc = result.get("document") or {}
        doc_id = str(doc.get("id") or doc.get("document_id") or "")
        filename = _clean_line(doc.get("filename") or url, 120)
        summary = "That link was already on your shelf." if result.get("deduped") else "Added the link to your Sources shelf."
        return {"ok": True, "tool": "manage_sources", "title": filename, "summary": summary, "id": doc_id,
                "page": "sources", "action_label": "Open Sources", "status": "saved"}
    if action == "add_text":
        text = str(item.get("text") or "").strip()
        if len(text) < 20:
            return _fail("manage_sources", "Add at least a few sentences of text to save as a source.", title="Sources", page="sources")
        raw = text.encode("utf-8")
        filename = _clean_line(item.get("title") or item.get("filename") or "Chat notes", 120) or "Chat notes"
        if "." not in filename[-6:]:
            filename += ".txt"
        try:
            saved = history_db.save_document(
                filename, "txt", text, sha256=hashlib.sha256(raw).hexdigest(), bytes_len=len(raw),
                mime="text/plain", meta={"format": "txt", "source": "chat"}, source="chat",
            )
        except ValueError as exc:
            return _fail("manage_sources", str(exc)[:240], title="Sources", page="sources")
        doc = (saved or {}).get("document") or {}
        doc_id = str(doc.get("id") or doc.get("document_id") or "")
        return {"ok": True, "tool": "manage_sources", "title": doc.get("filename") or filename,
                "summary": "That text was already saved as a source." if (saved or {}).get("deduped") else "Saved the text to your Sources shelf.",
                "id": doc_id, "page": "sources", "action_label": "Open Sources", "status": "saved"}
    if action == "search":
        q = _clean_line(item.get("query") or item.get("q") or "", 160)
        if len(q) < 2:
            return _fail("manage_sources", "Type at least 2 characters to search.", title="Sources", page="sources")
        try:
            data = history_db.search_library(q, limit=int(item.get("limit") or 5))
        except Exception as exc:
            return _fail("manage_sources", str(exc)[:220] if isinstance(exc, ValueError) else "Library search is unavailable right now.",
                         title="Sources", page="library")
        groups = data.get("groups") if isinstance(data.get("groups"), dict) else (data or {})
        parts = []
        for label, key in (("document", "documents"), ("note", "notes"), ("diagram", "diagrams"), ("chat", "chats")):
            g = groups.get(key) if isinstance(groups, dict) else None
            if isinstance(g, dict) and (g.get("total") or g.get("hits")):
                parts.append("%d %s%s" % (int(g.get("total") or len(g.get("hits") or [])), label,
                                          "" if int(g.get("total") or len(g.get("hits") or [])) == 1 else "s"))
        return {"ok": True, "tool": "manage_sources", "title": "Library search: " + q,
                "summary": "Found " + (", ".join(parts) if parts else "no matches") + ".",
                "page": "library", "action_label": "Open Study library", "status": "found"}
    if action == "delete":
        doc_id = str(item.get("document_id") or item.get("id") or "").strip()
        if not DOC_ID_RE.match(doc_id):
            return _fail("manage_sources", "Valid document_id is required.", title="Sources", page="sources")
        if not history_db.delete_document(doc_id):
            return _fail("manage_sources", "Document not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": "Source deleted", "summary": "Removed from your Sources shelf.",
                "id": doc_id, "page": "sources", "action_label": "Open Sources", "status": "deleted"}
    if action == "rename":
        doc_id = str(item.get("document_id") or item.get("id") or "").strip()
        name = _clean_line(item.get("filename") or item.get("title") or item.get("name") or "", 120)
        if not DOC_ID_RE.match(doc_id) or not name:
            return _fail("manage_sources", "A valid document_id and filename are required.", title="Sources", page="sources")
        row = history_db.rename_document(doc_id, name)
        if not row:
            return _fail("manage_sources", "Document not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": name, "summary": "Renamed source.",
                "id": doc_id, "page": "sources", "action_label": "Open Sources", "status": "updated"}
    if action in ("pin", "unpin"):
        doc_id = str(item.get("document_id") or item.get("id") or "").strip()
        if not DOC_ID_RE.match(doc_id):
            return _fail("manage_sources", "Valid document_id is required.", title="Sources", page="sources")
        row = history_db.set_document_pinned(doc_id, action == "pin")
        if not row:
            return _fail("manage_sources", "Document not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": "Pinned source" if action == "pin" else "Unpinned source",
                "summary": row.get("filename") or "", "id": doc_id, "page": "sources", "action_label": "Open Sources",
                "status": "updated"}
    if action == "move_collection":
        doc_id = str(item.get("document_id") or item.get("id") or "").strip()
        raw_cid = item.get("collection_id")
        if not DOC_ID_RE.match(doc_id):
            return _fail("manage_sources", "Valid document_id is required.", title="Sources", page="sources")
        cid = None
        if raw_cid not in (None, "", 0):
            cid = _safe_int(raw_cid)
            if not cid:
                return _fail("manage_sources", "collection_id must be an integer or null.", title="Sources", page="sources")
        try:
            row = history_db.set_document_collection(doc_id, cid)
        except ValueError as exc:
            return _fail("manage_sources", str(exc)[:220], title="Sources", page="sources")
        if not row:
            return _fail("manage_sources", "Document not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": row.get("filename") or "Source",
                "summary": "Moved to " + (row.get("collection_name") or "unfiled") + ".",
                "id": doc_id, "page": "sources", "action_label": "Open Sources", "status": "updated"}
    if action == "create_collection":
        name = _clean_line(item.get("name") or item.get("title") or item.get("collection_name") or "", 80)
        if not name:
            return _fail("manage_sources", "Collection name is required.", title="Sources", page="sources")
        try:
            row = history_db.create_document_collection(name)
        except ValueError as exc:
            return _fail("manage_sources", str(exc)[:220], title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": row.get("name") or name, "summary": "Created source collection.",
                "id": row.get("id"), "page": "sources", "action_label": "Open Sources", "status": "saved"}
    if action == "rename_collection":
        cid = _safe_int(item.get("collection_id") or item.get("id"))
        name = _clean_line(item.get("name") or item.get("title") or item.get("collection_name") or "", 80)
        if not cid or not name:
            return _fail("manage_sources", "A valid collection_id and name are required.", title="Sources", page="sources")
        try:
            row = history_db.rename_document_collection(cid, name)
        except ValueError as exc:
            return _fail("manage_sources", str(exc)[:220], title="Sources", page="sources")
        if not row:
            return _fail("manage_sources", "Collection not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": name, "summary": "Renamed collection.",
                "id": cid, "page": "sources", "action_label": "Open Sources", "status": "updated"}
    if action == "delete_collection":
        cid = _safe_int(item.get("collection_id") or item.get("id"))
        if not cid:
            return _fail("manage_sources", "Valid collection_id is required.", title="Sources", page="sources")
        if not history_db.delete_document_collection(cid):
            return _fail("manage_sources", "Collection not found.", title="Sources", page="sources")
        return {"ok": True, "tool": "manage_sources", "title": "Collection deleted",
                "summary": "Its documents are now unfiled.", "id": cid, "page": "sources",
                "action_label": "Open Sources", "status": "deleted"}
    return _fail("manage_sources", "Unsupported source operation: " + action if action else "A source operation is required.", title="Sources", page="sources")


def _exec_manage_profile(item: Dict[str, Any], sid: str, *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_profile", "Sign in with Google to edit your profile, preferences or goal spaces.", title="Profile", page="profile")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action in ("update_profile", "update", "profile"):
        fields: Dict[str, Any] = {}
        for key in ("name", "location", "profession", "about"):
            if key in item and item.get(key) is not None:
                fields[key] = str(item.get(key))
        for key in ("reading_level", "explanation_style", "tone", "answer_length", "diagram_style"):
            if key in item and item.get(key) is not None:
                fields[key] = item.get(key)
        prefs_raw: Dict[str, Any] = {}
        if isinstance(item.get("prefs"), dict):
            prefs_raw.update(item.get("prefs"))
        for key in ("ui_language", "target_language", "language_level", "voice_language", "tts_voice",
                    "starter_goal", "starter_dismissed", "reading_size", "reading_line_height",
                    "reading_letter_spacing", "reading_word_spacing", "reading_measure", "reading_font",
                    "reading_contrast", "reduce_motion", "timezone", "locale", "llm_provider", "llm_model"):
            if key in item and item.get(key) is not None:
                prefs_raw[key] = item.get(key)
        if prefs_raw:
            fields["prefs"] = prefs_raw
        if not fields:
            return _fail("manage_profile", "No profile fields or preferences were provided.", title="Profile", page="profile")
        llm_change = bool(prefs_raw.get("llm_provider") or prefs_raw.get("llm_model"))
        prev_sel = None
        if llm_change:
            try:
                import llm_models
                prev_sel = llm_models.active_selection()
                prov = prefs_raw.get("llm_provider") or prev_sel.get("provider")
                mod = prefs_raw.get("llm_model") or ""
                norm = llm_models.normalize(prov, mod)
                if not norm:
                    return _fail("manage_profile", "Unsupported LLM provider or model.", title="Settings", page="settings")
                if not llm_models.provider_available(norm[0]):
                    return _fail("manage_profile", "%s API key is not configured." % norm[0], title="Settings", page="settings")
                prefs_raw["llm_provider"], prefs_raw["llm_model"] = norm[0], norm[1]
                fields["prefs"] = prefs_raw
            except Exception as exc:
                return _fail("manage_profile", "Could not switch model: " + str(exc)[:160], title="Settings", page="settings")
        try:
            profile = history_db.update_learner_profile(fields)
        except ValueError as exc:
            return _fail("manage_profile", str(exc)[:260], title="Profile", page="profile")
        if llm_change and prev_sel:
            try:
                import llm_models
                llm_models.set_active(profile.get("prefs", {}).get("llm_provider") or prev_sel.get("provider"),
                                      profile.get("prefs", {}).get("llm_model") or prev_sel.get("model"))
                llm_models.load_from_prefs((profile or {}).get("prefs") or {})
                tutor_harness.evict_warm_for_schema()
            except Exception:
                pass
        changed = []
        labels = {
            "name": "name", "location": "location", "profession": "profession", "about": "about",
            "reading_level": "reading level", "explanation_style": "explanation style", "tone": "tone",
            "answer_length": "answer length", "diagram_style": "diagram style",
        }
        for key, label in labels.items():
            if key in item and item.get(key) is not None:
                changed.append(label)
        if prefs_raw:
            changed.extend(sorted(str(k).replace("_", " ") for k in prefs_raw))
        return {"ok": True, "tool": "manage_profile", "title": "Updated profile & preferences",
                "summary": "Saved: " + ", ".join(dict.fromkeys(changed))[:240] if changed else "Profile saved.",
                "ui_action": {"type": "profile", "profile": profile}, "page": "profile",
                "action_label": "Open Profile", "status": "updated"}
    if action in ("add_memory", "remember"):
        text = str(item.get("text") or item.get("memory_text") or item.get("memory") or "").strip()
        kind = str(item.get("kind") or "fact").strip().lower()
        if not text:
            return _fail("manage_profile", "Memory text is required.", title="Profile", page="profile")
        try:
            row = history_db.add_learner_memory(text, kind=kind, source="manual")
        except ValueError as exc:
            return _fail("manage_profile", str(exc)[:220], title="Profile", page="profile")
        return {"ok": True, "tool": "manage_profile", "title": "Memory saved",
                "summary": _clean_line(row.get("text") or text, 180), "id": row.get("id"),
                "page": "profile", "action_label": "Open Profile", "status": "saved"}
    if action in ("update_memory", "pause_memory", "resume_memory"):
        mid = _safe_int(item.get("memory_id") or item.get("id"))
        if not mid:
            return _fail("manage_profile", "Valid memory_id is required.", title="Profile", page="profile")
        fields: Dict[str, Any] = {}
        if action == "update_memory":
            if "text" in item and item.get("text") is not None:
                fields["text"] = str(item.get("text"))
            if "kind" in item and item.get("kind") is not None:
                fields["kind"] = str(item.get("kind"))
            if "paused" in item and isinstance(item.get("paused"), bool):
                fields["paused"] = item.get("paused")
        elif action == "pause_memory":
            fields["paused"] = True
        else:
            fields["paused"] = False
        if not fields:
            return _fail("manage_profile", "No memory fields were provided.", title="Profile", page="profile")
        try:
            row = history_db.update_learner_memory(mid, fields)
        except ValueError as exc:
            return _fail("manage_profile", str(exc)[:220], title="Profile", page="profile")
        if row is None:
            return _fail("manage_profile", "Memory #%d was not found." % mid, title="Profile", page="profile")
        verb = {"update_memory": "updated", "pause_memory": "paused", "resume_memory": "resumed"}[action]
        return {"ok": True, "tool": "manage_profile", "title": "Memory " + verb,
                "summary": _clean_line(row.get("text") or "", 160), "id": mid,
                "page": "profile", "action_label": "Open Profile", "status": "updated"}
    if action == "delete_memory":
        mid = _safe_int(item.get("memory_id") or item.get("id"))
        if not mid:
            return _fail("manage_profile", "Valid memory_id is required.", title="Profile", page="profile")
        if not history_db.delete_learner_memory(mid):
            return _fail("manage_profile", "Memory #%d was not found." % mid, title="Profile", page="profile")
        return {"ok": True, "tool": "manage_profile", "title": "Memory deleted", "summary": "Removed memory #%d." % mid,
                "id": mid, "page": "profile", "action_label": "Open Profile", "status": "deleted"}
    if action in ("clear_memories", "forget_all"):
        deleted = history_db.delete_all_learner_memories()
        return {"ok": True, "tool": "manage_profile", "title": "Memories cleared",
                "summary": "Forgot %d saved memor%s." % (deleted, "y" if deleted == 1 else "ies"),
                "page": "profile", "action_label": "Open Profile", "status": "deleted"}
    if action in ("create_goal", "add_goal"):
        name = _clean_line(item.get("name") or item.get("title") or "", 80)
        if not name:
            return _fail("manage_profile", "Goal name is required.", title="Goal spaces", page="profile")
        try:
            row = history_db.create_goal_space(name, item.get("description") or "", item.get("target_date") or "")
        except ValueError as exc:
            return _fail("manage_profile", str(exc)[:220], title="Goal spaces", page="profile")
        return {"ok": True, "tool": "manage_profile", "title": row.get("name") or name,
                "summary": "Created goal space.", "id": row.get("id"), "page": "profile",
                "action_label": "Open Profile", "status": "saved", "ui_action": {"type": "goal_spaces_changed"}}
    if action in ("update_goal", "rename_goal"):
        gid = _safe_int(item.get("goal_space_id") or item.get("id"))
        if not gid:
            return _fail("manage_profile", "Valid goal_space_id is required.", title="Goal spaces", page="profile")
        fields: Dict[str, Any] = {}
        for key in ("name", "description", "target_date"):
            if key in item and item.get(key) is not None:
                fields[key] = str(item.get(key))
        if not fields:
            return _fail("manage_profile", "No goal space fields were provided.", title="Goal spaces", page="profile")
        try:
            row = history_db.update_goal_space(gid, fields)
        except ValueError as exc:
            return _fail("manage_profile", str(exc)[:220], title="Goal spaces", page="profile")
        if not row:
            return _fail("manage_profile", "Goal space not found.", title="Goal spaces", page="profile")
        return {"ok": True, "tool": "manage_profile", "title": row.get("name") or "Goal space",
                "summary": "Updated goal space.", "id": gid, "page": "profile",
                "action_label": "Open Profile", "status": "updated", "ui_action": {"type": "goal_spaces_changed"}}
    if action == "delete_goal":
        gid = _safe_int(item.get("goal_space_id") or item.get("id"))
        if not gid:
            return _fail("manage_profile", "Valid goal_space_id is required.", title="Goal spaces", page="profile")
        if not history_db.delete_goal_space(gid):
            return _fail("manage_profile", "Goal space not found.", title="Goal spaces", page="profile")
        return {"ok": True, "tool": "manage_profile", "title": "Goal space deleted", "summary": "Goal space #%d removed." % gid,
                "id": gid, "page": "profile", "action_label": "Open Profile", "status": "deleted", "ui_action": {"type": "goal_spaces_changed"}}
    if action in ("select_goal", "set_goal"):
        raw_gid = item.get("goal_space_id") if "goal_space_id" in item else item.get("id")
        gid = None
        if raw_gid not in (None, "", 0):
            gid = _safe_int(raw_gid)
            if not gid:
                return _fail("manage_profile", "goal_space_id must be a positive integer or null.", title="Goal spaces", page="profile")
            if not history_db.get_goal_space(gid):
                return _fail("manage_profile", "Goal space not found.", title="Goal spaces", page="profile")
        if not sid:
            return _fail("manage_profile", "No active chat to bind a goal space to.", title="Goal spaces", page="profile")
        row = history_db.set_session_goal_space(sid, gid)
        if not row:
            return _fail("manage_profile", "Could not update this chat's goal space.", title="Goal spaces", page="profile")
        name = ""
        if gid:
            gs = history_db.get_goal_space(gid)
            name = (gs or {}).get("name") or ""
        return {"ok": True, "tool": "manage_profile", "title": "Updated chat goal space",
                "summary": ("This chat now uses goal space: " + name) if gid else "Cleared this chat's goal space.",
                "id": gid, "ui_action": {"type": "goal_space", "goal_space_id": gid}, "status": "updated"}
    return _fail("manage_profile", "Unsupported profile operation: " + action if action else "A profile operation is required.", title="Profile", page="profile")


def _exec_manage_today(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_today", "Sign in with Google to manage today's tasks and study plan.", title="Today", page="today")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action in ("complete_task", "reopen_task", "task_done", "task_undo"):
        task_key = _clean_line(item.get("task_key") or item.get("task_id") or "", 160)
        if not task_key:
            return _fail("manage_today", "task_key is required (use the key from get_workspace_state.today.todays_three).", title="Today", page="today")
        done = action in ("complete_task", "task_done")
        try:
            out = history_db.set_daily_task_done(task_key, done, day=item.get("day"))
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:220], title="Today", page="today")
        return {"ok": True, "tool": "manage_today", "title": "Today's Three updated",
                "summary": ("Marked done: " if done else "Reopened: ") + _clean_line(task_key, 110),
                "page": "today", "action_label": "Open Today", "status": "updated"}
    if action == "repick":
        try:
            out = history_db.bump_daily_repick(day=item.get("day"))
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:220], title="Today", page="today")
        return {"ok": True, "tool": "manage_today", "title": "Today's Three re-picked",
                "summary": "Picked a fresh set of starting points.", "page": "today", "action_label": "Open Today", "status": "updated"}
    if action in ("focus_start", "start_focus", "focus"):
        try:
            duration = int(item.get("duration_min") or 25)
        except (TypeError, ValueError):
            duration = 25
        if isinstance(item.get("duration_min"), bool) or duration < 1 or duration > 600:
            return _fail("manage_today", "duration_min must be between 1 and 600.", title="Focus sprint", page="progress")
        pid = _safe_int(item.get("plan_item_id")) if item.get("plan_item_id") not in (None, "") else None
        try:
            session = history_db.start_focus_session(duration, pid)
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:220], title="Focus sprint", page="progress")
        return {"ok": True, "tool": "manage_today", "title": "Focus sprint started",
                "summary": "%d minute focus sprint started." % duration, "id": (session or {}).get("id"),
                "page": "progress", "action_label": "Open Progress", "status": "active",
                "ui_action": {"type": "overlay", "overlay": "focus_sprint"}}
    if action in ("generate_plan", "plan_generate", "plan"):
        try:
            minutes = int(item.get("minutes_per_day") or 30)
            days = int(item.get("days") or 7)
        except (TypeError, ValueError):
            return _fail("manage_today", "minutes_per_day and days must be integers.", title="Study plan", page="plan")
        if isinstance(item.get("minutes_per_day"), bool) or minutes < 5 or minutes > 600:
            return _fail("manage_today", "minutes_per_day must be between 5 and 600.", title="Study plan", page="plan")
        if isinstance(item.get("days"), bool) or days < 1 or days > 90:
            return _fail("manage_today", "days must be between 1 and 90.", title="Study plan", page="plan")
        start_date = None
        if item.get("start_date"):
            try:
                start_date = datetime.strptime(str(item.get("start_date"))[:10], "%Y-%m-%d").date()
            except ValueError:
                return _fail("manage_today", "start_date must be YYYY-MM-DD.", title="Study plan", page="plan")
        try:
            import tutor_app as _tutor_app
            plan, items = _tutor_app.generate_study_plan_bundle(minutes_per_day=minutes, days=days, start_date=start_date)
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:240], title="Study plan", page="plan")
        plan_items = [it for it in (items or []) if isinstance(it, dict) and it.get("source") == "plan"]
        return {"ok": True, "tool": "manage_today", "title": "Study plan generated",
                "summary": "Built a %d-day plan (%d min/day) with %d study block%s." % (
                    int((plan or {}).get("days_count") or days), minutes, len(plan_items), "" if len(plan_items) == 1 else "s"),
                "page": "plan", "action_label": "Open Plan", "status": "saved"}
    if action in ("save_weekly_review", "weekly_review"):
        try:
            confidence = item.get("confidence", 3)
            if isinstance(confidence, bool) or not isinstance(confidence, int) or not 1 <= confidence <= 5:
                raise ValueError("confidence must be an integer from 1 to 5")
            minutes = int(item.get("minutes_per_day") or 30)
            if minutes < 5 or minutes > 600:
                raise ValueError("minutes_per_day must be between 5 and 600")
            gid = _safe_int(item.get("goal_space_id")) if item.get("goal_space_id") not in (None, "", 0) else None
            refresh = item.get("refresh_plan") if isinstance(item.get("refresh_plan"), bool) else True
            missed = history_db.weekly_missed_items()
            plan_summary = None
            if refresh:
                import tutor_app as _tutor_app
                today_local = history_db._today_iso()
                next_monday = today_local - timedelta(days=today_local.weekday()) + timedelta(days=7)
                plan, plist = _tutor_app.generate_study_plan_bundle(minutes_per_day=minutes, days=7, start_date=next_monday)
                plan_items = [it for it in (plist or []) if isinstance(it, dict) and it.get("source") == "plan"]
                plan_summary = {
                    "days": (plan or {}).get("days_count"), "minutes_per_day": minutes,
                    "total_minutes": (plan or {}).get("total_minutes"),
                    "topics": (plan or {}).get("topics") or [],
                    "item_count": len(plan_items), "start_date": next_monday.isoformat(),
                }
            review = history_db.save_weekly_review(
                goal_space_id=gid, confidence=confidence, reflection=str(item.get("reflection") or ""),
                missed_items=missed, plan_summary=plan_summary,
            )
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:240], title="Weekly review", page="progress")
        return {"ok": True, "tool": "manage_today", "title": "Weekly review saved",
                "summary": "Confidence %d/5%s." % (confidence, ", next week's plan refreshed" if plan_summary else ""),
                "id": (review or {}).get("id"), "page": "progress", "action_label": "Open Progress", "status": "saved"}
    if action in ("set_schedule", "schedule", "study_rhythm"):
        fields: Dict[str, Any] = {}
        for key in ("digest_hour", "digest_minute", "plan_start_hour"):
            if key in item and item.get(key) is not None:
                fields[key] = item.get(key)
        if not fields and item.get("apply_suggested"):
            try:
                rhythm = history_db.study_rhythm()
                fields = {
                    "digest_hour": rhythm.get("suggested_digest_hour"),
                    "digest_minute": rhythm.get("suggested_digest_minute"),
                    "plan_start_hour": rhythm.get("suggested_plan_start_hour"),
                }
            except Exception:
                return _fail("manage_today", "Could not compute a study rhythm suggestion.", title="Schedule", page="progress")
        try:
            sched = history_db.update_schedule_settings(fields)
        except ValueError as exc:
            return _fail("manage_today", str(exc)[:220], title="Schedule", page="progress")
        return {"ok": True, "tool": "manage_today", "title": "Study schedule updated",
                "summary": "Digest %02d:%02d, plan starts at %02d:00." % (
                    int(sched.get("digest_hour") or 0), int(sched.get("digest_minute") or 0),
                    int(sched.get("plan_start_hour") or 0)),
                "page": "progress", "action_label": "Open Progress", "status": "saved"}
    return _fail("manage_today", "Unsupported today operation: " + action if action else "A today operation is required.", title="Today", page="today")


def _exec_manage_practice(item: Dict[str, Any], sid: str, *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_practice", "Sign in with Google to use Practice, exams and the question bank.", title="Practice", page="practice")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action in ("create_exam", "exam_create", "start_exam", "exam"):
        try:
            reserve = int(item.get("time_limit_sec") or getattr(history_db, "EXAM_DEFAULT_SEC", 600))
            count = int(item.get("count") or 10)
        except (TypeError, ValueError):
            return _fail("manage_practice", "time_limit_sec and count must be integers.", title="Mock exam", page="practice")
        if isinstance(item.get("time_limit_sec"), bool) or isinstance(item.get("count"), bool):
            return _fail("manage_practice", "time_limit_sec and count must be integers.", title="Mock exam", page="practice")
        bank_ids = item.get("bank_ids") if isinstance(item.get("bank_ids"), list) else None
        try:
            out = history_db.create_exam(
                item.get("title") or "Mock exam", time_limit_sec=reserve, count=count,
                source=str(item.get("source") or "bank"), topic=item.get("topic"),
                session_id=(sid or None), bank_ids=bank_ids,
                shuffle=item.get("shuffle") if isinstance(item.get("shuffle"), bool) else True,
            )
        except ValueError as exc:
            return _fail("manage_practice", str(exc)[:260], title="Mock exam", page="practice")
        exam = (out or {}).get("exam") or {}
        eid = _safe_int(exam.get("id"))
        if not eid:
            return _fail("manage_practice", "Could not create that exam.", title="Mock exam", page="practice")
        return {"ok": True, "tool": "manage_practice", "title": exam.get("title") or "Mock exam",
                "summary": "Started a timed %d-question exam (%s minutes)." % (
                    int(exam.get("item_count") or count), max(1, int((exam.get("time_limit_sec") or reserve) // 60))),
                "id": eid, "page": "practice", "action_label": "Open Practice", "status": "active",
                "ui_action": {"type": "open_exam", "exam_id": eid}}
    if action in ("answer_exam", "exam_answer", "answer"):
        eid = _safe_int(item.get("exam_id"))
        iid = _safe_int(item.get("item_id"))
        raw_response = item.get("response") if item.get("response") is not None else item.get("selected")
        if not eid or not iid:
            return _fail("manage_practice", "Valid exam_id and item_id are required.", title="Mock exam", page="practice")
        if isinstance(raw_response, bool) or not isinstance(raw_response, int) or not 0 <= raw_response <= 3:
            return _fail("manage_practice", "response must be an integer from 0 to 3.", title="Mock exam", page="practice")
        try:
            out = history_db.record_exam_response(eid, iid, raw_response, elapsed_ms=item.get("elapsed_ms", 0))
        except ValueError as exc:
            return _fail("manage_practice", str(exc)[:240], title="Mock exam", page="practice")
        if out is None:
            return _fail("manage_practice", "Exam not found.", title="Mock exam", page="practice")
        exam = out.get("exam") or {}
        if out.get("expired") or out.get("submitted"):
            return {"ok": True, "tool": "manage_practice", "title": "Exam submitted",
                    "summary": "The exam closed and was submitted automatically.", "id": eid,
                    "page": "practice", "action_label": "Open Practice", "status": "submitted",
                    "ui_action": {"type": "open_exam", "exam_id": eid}}
        return {"ok": True, "tool": "manage_practice", "title": "Exam answer saved",
                "summary": "Recorded option %d for question #%d." % (raw_response, iid), "id": eid,
                "page": "practice", "action_label": "Open Practice", "status": "saved"}
    if action in ("submit_exam", "exam_submit", "submit"):
        eid = _safe_int(item.get("exam_id"))
        if not eid:
            return _fail("manage_practice", "Valid exam_id is required.", title="Mock exam", page="practice")
        try:
            exam = history_db.submit_exam(eid)
        except Exception as exc:
            return _fail("manage_practice", "Could not submit exam: " + str(exc)[:160], title="Mock exam", page="practice")
        if not exam:
            return _fail("manage_practice", "Exam not found.", title="Mock exam", page="practice")
        score = exam.get("score") if isinstance(exam.get("score"), dict) else {}
        return {"ok": True, "tool": "manage_practice", "title": "Exam submitted",
                "summary": "Submit complete. Score: %s." % _clean_line(
                    "%s/%s" % (score.get("correct", 0), score.get("total", exam.get("item_count", 0))), 80),
                "id": eid, "page": "practice", "action_label": "Open Practice", "status": "submitted",
                "ui_action": {"type": "open_exam", "exam_id": eid}}
    if action in ("delete_bank_item", "bank_delete"):
        bid = _safe_int(item.get("bank_item_id") or item.get("item_id") or item.get("id"))
        if not bid:
            return _fail("manage_practice", "Valid bank item id is required.", title="Question bank", page="practice")
        if not history_db.delete_question_bank_item(bid):
            return _fail("manage_practice", "Question bank item #%d was not found." % bid, title="Question bank", page="practice")
        return {"ok": True, "tool": "manage_practice", "title": "Question deleted",
                "summary": "Removed from the question bank.", "id": bid, "page": "practice",
                "action_label": "Open Practice", "status": "deleted"}
    if action in ("add_exam_misses", "exam_misses", "review_misses"):
        eid = _safe_int(item.get("exam_id") or item.get("id"))
        if not eid:
            return _fail("manage_practice", "Valid exam_id is required.", title="Mock exam", page="practice")
        try:
            import ledger_db
        except Exception:
            return _fail("manage_practice", "Spaced review is unavailable right now.", title="Mock exam", page="practice")
        try:
            out = ledger_db.exam_misses(eid)
        except ValueError as exc:
            return _fail("manage_practice", str(exc)[:240], title="Mock exam", page="practice")
        except ledger_db.LedgerConflict as exc:
            return _fail("manage_practice", "Submit the exam before adding missed questions to review.", title="Mock exam", page="practice")
        except Exception as exc:
            return _fail("manage_practice", "Could not add missed questions: " + str(exc)[:160], title="Mock exam", page="practice")
        if out is None:
            return _fail("manage_practice", "Exam not found.", title="Mock exam", page="practice")
        added = int((out or {}).get("added") or 0)
        existing = int((out or {}).get("existing") or 0)
        return {"ok": True, "tool": "manage_practice", "title": "Missed questions added to review",
                "summary": "Added %d question%s to spaced review (%d already existed)." % (
                    added, "" if added == 1 else "s", existing),
                "id": eid, "page": "review", "action_label": "Open Review", "status": "saved", "refresh_review": True}
    if action in ("export_anki", "anki_export", "anki"):
        fmt = str(item.get("format") or "apkg").strip().lower()
        if fmt not in ("apkg", "tsv"):
            return _fail("manage_practice", "format must be apkg or tsv.", title="Anki export", page="practice")
        scope = str(item.get("scope") or "all").strip().lower()
        if scope in ("review", "reviews"):
            scope = "reviews"
        elif scope in ("bank", "question_bank", "question-bank"):
            scope = "bank"
        elif scope != "all":
            return _fail("manage_practice", "scope must be all, reviews or bank.", title="Anki export", page="practice")
        from urllib.parse import urlencode
        qs = {"format": fmt, "scope": scope}
        topic = _clean_line(item.get("topic") or "", 100)
        if topic:
            qs["topic"] = topic
        url = "/api/export/anki?" + urlencode(qs)
        return {"ok": True, "tool": "manage_practice", "title": "Anki export ready",
                "summary": "Downloading %s export (%s)%s." % (fmt, scope, (" for topic " + topic) if topic else ""),
                "page": "practice", "action_label": "Open Practice", "status": "ready",
                "ui_action": {"type": "download", "url": url}}
    return _fail("manage_practice", "Unsupported practice operation: " + action if action else "A practice operation is required.", title="Practice", page="practice")


def _exec_manage_account(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("manage_account", "Sign in with Google to manage account data, backups and API tokens.", title="Account", page="account")
    action = str(item.get("operation") or item.get("action") or "").strip().lower()
    if action in ("backup", "create_backup"):
        try:
            info = history_db.write_backup()
        except Exception as exc:
            return _fail("manage_account", "Backup failed: " + str(exc)[:180], title="Backup", page="settings")
        name = (info or {}).get("name") or (info or {}).get("filename") or "backup"
        size = (info or {}).get("archive_bytes") if (info or {}).get("archive_bytes") is not None else (info or {}).get("bytes")
        return {"ok": True, "tool": "manage_account", "title": "Backup created",
                "summary": "Saved %s (%s bytes)." % (_clean_line(name, 100), int(size or 0)),
                "id": name, "page": "settings", "action_label": "Open Settings", "status": "saved"}
    if action in ("list_backups", "backups"):
        try:
            snaps = history_db.list_backups()
        except Exception as exc:
            return _fail("manage_account", "Could not read backups: " + str(exc)[:180], title="Backups", page="settings")
        latest = (snaps or [{}])[0].get("name") if snaps else None
        return {"ok": True, "tool": "manage_account", "title": "Backups",
                "summary": "%d backup%s%s." % (len(snaps or []), "" if len(snaps or []) == 1 else "s", (", latest " + str(latest)) if latest else ""),
                "page": "settings", "action_label": "Open Settings", "status": "found"}
    if action in ("set_retention", "retention"):
        if "history_days" not in item or item.get("history_days") is None:
            return _fail("manage_account", "history_days is required.", title="Retention", page="settings")
        try:
            ret = history_db.set_retention(item.get("history_days"))
        except ValueError as exc:
            return _fail("manage_account", str(exc)[:220], title="Retention", page="settings")
        days = int((ret or {}).get("history_days") or 0)
        return {"ok": True, "tool": "manage_account", "title": "Retention updated",
                "summary": "Auto-delete old chats is off." if days == 0 else "Old chats will be pruned after %d days." % days,
                "page": "settings", "action_label": "Open Settings", "status": "updated"}
    if action in ("prune", "prune_history"):
        try:
            result = history_db.prune_history(older_than_days=item.get("history_days"))
        except ValueError as exc:
            return _fail("manage_account", str(exc)[:220], title="Prune", page="settings")
        removed = result.get("removed") or []
        for old_sid in removed:
            try:
                tutor_harness.delete_pi_session(old_sid)
            except Exception:
                pass
        return {"ok": True, "tool": "manage_account", "title": "Old chats pruned",
                "summary": "Removed %d old chat%s." % (len(removed), "" if len(removed) == 1 else "s"),
                "page": "settings", "action_label": "Open Settings", "status": "deleted"}
    if action in ("delete_chats", "delete_all_chats"):
        confirm = str(item.get("confirm") or "")
        if confirm != "DELETE ALL CHATS":
            return _fail("manage_account", 'To delete all chats, pass confirm: "DELETE ALL CHATS".', title="Delete chats", page="settings")
        try:
            deleted = history_db.delete_all_sessions()
            try:
                tutor_harness.delete_all_pi_sessions()
            except Exception:
                pass
        except Exception as exc:
            return _fail("manage_account", "Delete chats failed: " + str(exc)[:180], title="Delete chats", page="settings")
        return {"ok": True, "tool": "manage_account", "title": "All chats deleted",
                "summary": "Deleted every chat. Documents, profile and review progress are kept.",
                "page": "settings", "action_label": "Open Settings", "status": "deleted"}
    if action in ("delete_everything", "delete_all"):
        confirm = str(item.get("confirm") or "")
        if confirm != "DELETE EVERYTHING":
            return _fail("manage_account", 'To delete everything, pass confirm: "DELETE EVERYTHING".', title="Delete everything", page="settings")
        try:
            deleted = history_db.delete_all_data()
            try:
                tutor_harness.delete_all_pi_sessions()
            except Exception:
                pass
        except Exception as exc:
            return _fail("manage_account", "Delete everything failed: " + str(exc)[:180], title="Delete everything", page="settings")
        return {"ok": True, "tool": "manage_account", "title": "Workspace cleared",
                "summary": "Deleted workspace data. Backup files already saved stay on disk.",
                "page": "settings", "action_label": "Open Settings", "status": "deleted"}
    if action in ("create_token", "token_create", "token"):
        try:
            import api_tokens
            scopes = item.get("scopes")
            if isinstance(scopes, str):
                scopes = [x.strip() for x in scopes.replace(",", " ").split() if x.strip()]
            token = api_tokens.create_token(
                tenant.current_schema(), item.get("name") or "Zivo token",
                scopes=scopes if isinstance(scopes, list) and scopes else None,
                expires_days=item.get("expires_days"),
            )
        except Exception as exc:
            return _fail("manage_account", "Could not create token: " + str(exc)[:180], title="API token", page="account")
        meta = token.get("token_meta") or {}
        return {"ok": True, "tool": "manage_account", "title": "API token created (copy it now)",
                "summary": "Token %s: %s" % (_clean_line(meta.get("name") or "Zivo token", 60), str(token.get("token") or "")),
                "id": meta.get("id"), "page": "account", "action_label": "Open Account", "status": "created"}
    if action in ("list_tokens", "tokens"):
        try:
            import api_tokens
            tokens = api_tokens.list_tokens()
        except Exception as exc:
            return _fail("manage_account", "Could not list tokens: " + str(exc)[:180], title="API tokens", page="account")
        active = [t for t in (tokens or []) if not t.get("revoked_at")]
        return {"ok": True, "tool": "manage_account", "title": "API tokens",
                "summary": "%d active token%s, %d total." % (len(active), "" if len(active) == 1 else "s", len(tokens or [])),
                "page": "account", "action_label": "Open Account", "status": "found"}
    if action in ("revoke_token", "token_revoke"):
        try:
            import api_tokens
            tid = _safe_int(item.get("token_id"))
            if not tid:
                return _fail("manage_account", "Valid token_id is required.", title="API tokens", page="account")
            row = api_tokens.revoke_token(tid)
        except Exception as exc:
            return _fail("manage_account", "Could not revoke token: " + str(exc)[:180], title="API tokens", page="account")
        if not row:
            return _fail("manage_account", "API token #%d was not found." % tid, title="API tokens", page="account")
        return {"ok": True, "tool": "manage_account", "title": "API token revoked",
                "summary": "Revoked " + _clean_line(row.get("name") or "", 80), "id": tid,
                "page": "account", "action_label": "Open Account", "status": "revoked"}
    if action in ("export", "export_data"):
        try:
            export = history_db.export_all(session_id=(item.get("session_id") or None))
            if str(item.get("format") or "json").strip().lower() in ("md", "markdown"):
                text = history_db.export_markdown(export)
                filename = "zivo-data-%s.md" % datetime.now().strftime("%Y-%m-%d")
            else:
                text = json.dumps(export, ensure_ascii=False, indent=2)
                filename = "zivo-data-%s.json" % datetime.now().strftime("%Y-%m-%d")
        except Exception as exc:
            return _fail("manage_account", "Export failed: " + str(exc)[:180], title="Export", page="account")
        raw = text.encode("utf-8")
        doc_id = ""
        try:
            saved = history_db.save_document(
                filename, "txt" if filename.endswith(".md") else "json", text,
                sha256=hashlib.sha256(raw).hexdigest(), bytes_len=len(raw), mime="text/plain",
                meta={"format": "export"}, source="export",
            )
            doc_id = str(((saved or {}).get("document") or {}).get("id") or "")
        except Exception:
            doc_id = ""
        return {"ok": True, "tool": "manage_account", "title": "Workspace exported",
                "summary": "Prepared %s (%d chars)%s" % (filename, len(text), (" and saved it to Sources." if doc_id else ". Open Account to download it.")),
                "id": doc_id or filename, "page": "account", "action_label": "Open Account", "status": "saved"}
    return _fail("manage_account", "Unsupported account operation: " + action if action else "An account operation is required.", title="Account", page="account")


def execute_actions(
    actions: Optional[List[Dict[str, Any]]],
    *,
    sid: str = "",
    atts: Optional[List[Dict[str, Any]]] = None,
    doc_save_ids: Optional[List[str]] = None,
    assistant_message_id: Optional[int] = None,
    is_guest: bool = False,
) -> List[Dict[str, Any]]:
    """Execute spooled Pi chat tool actions inside the authenticated tenant schema."""
    if not actions:
        return []
    atts_l = list(atts or [])
    save_ids_l = [str(x) for x in (doc_save_ids or []) if x]
    results: List[Dict[str, Any]] = []
    for item in actions[:MAX_ACTIONS_PER_TURN]:
        t = str(item.get("type") or "").strip().lower()
        try:
            if t == "create_audiobook":
                res = _exec_create_audiobook(item, atts_l, save_ids_l, is_guest=is_guest)
            elif t == "create_audio_lesson":
                res = _exec_create_audio_lesson(item, atts_l, save_ids_l, is_guest=is_guest)
            elif t == "create_notes":
                res = _exec_create_notes(item, atts_l, save_ids_l, is_guest=is_guest)
            elif t == "create_diagram":
                res = _exec_create_diagram(item, atts_l, save_ids_l, is_guest=is_guest)
            elif t == "create_quiz_pack":
                res = _exec_create_quiz_pack(item, atts_l, save_ids_l, is_guest=is_guest)
            elif t == "create_recap":
                res = _exec_create_recap(item, sid, is_guest=is_guest)
            elif t == "create_mnemonic":
                res = _exec_create_mnemonic(item, is_guest=is_guest)
            elif t == "save_vocabulary":
                res = _exec_save_vocab(item, sid, assistant_message_id, is_guest=is_guest)
            elif t == "manage_plan":
                res = _exec_manage_plan(item, is_guest=is_guest)
            elif t == "manage_item":
                res = _exec_manage_item(item, is_guest=is_guest)
            elif t == "manage_review":
                res = _exec_manage_review(item, is_guest=is_guest)
            elif t == "manage_sources":
                res = _exec_manage_sources(item, is_guest=is_guest)
            elif t == "manage_profile":
                res = _exec_manage_profile(item, sid, is_guest=is_guest)
            elif t == "manage_today":
                res = _exec_manage_today(item, is_guest=is_guest)
            elif t == "manage_practice":
                res = _exec_manage_practice(item, sid, is_guest=is_guest)
            elif t == "manage_account":
                res = _exec_manage_account(item, is_guest=is_guest)
            elif t == "cancel_job":
                res = _exec_cancel_job(item, is_guest=is_guest)
            elif t == "navigate_ui":
                res = _exec_navigate_ui(item)
            elif t == "set_preference":
                res = _exec_set_preference(item)
            elif t == "rename_chat":
                res = _exec_rename_chat(item, sid, is_guest=is_guest)
            else:
                continue
        except Exception as exc:
            print("[chat_tools] %s failed: %r" % (t, exc), flush=True)
            res = _fail(t, str(exc)[:220], title=t.replace("_", " ").capitalize())
        results.append(res)
    return results
