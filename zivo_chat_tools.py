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
import cloud_speech
import diagram_harness
import diagrams_studio
import history_db
import job_runner
import lecture_ingest
import mcq_jobs
import notes_studio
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
    "diagrams", "library", "sources", "practice", "plan", "progress", "jobs",
    "vocabulary", "writing", "speaking", "profile", "account", "settings",
    "help", "shortcuts",
)
VALID_OVERLAYS = ("review_room", "saved", "files", "jobs_panel", "focus_sprint", "new_chat")
VALID_THEMES = ("light", "dark", "auto")
VALID_REASONING = ("auto", "minimal", "low", "high", "max")
ACTION_TYPES = (
    "create_audiobook",
    "create_audio_lesson",
    "create_notes",
    "create_diagram",
    "create_quiz_pack",
    "save_vocabulary",
    "manage_plan",
    "manage_item",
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
        tts_ok = bool(cloud_speech.tts_available())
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
        "vocab": {"count": 0, "recent": []},
        "plan": [],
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
        jobs = job_runner.list_jobs(sc, limit=10)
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
            "recent": [{"id": v.get("id"), "term": _clean_line(v.get("term") or "", 60)} for v in (items or [])[:8] if isinstance(v, dict)],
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
    if title:
        out["title"] = _clean_line(title, 120)
    if page:
        out["page"] = page
    return out


def _exec_create_audiobook(item: Dict[str, Any], atts: List[Dict[str, Any]], doc_save_ids: List[str], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("create_audiobook", "Sign in with Google to create audiobooks.", title="Audiobook", page="audiobooks")
    try:
        if not cloud_speech.tts_available():
            return _fail("create_audiobook", "Audiobook narration is unavailable right now because speech synthesis (DEEPINFRA_API_KEY) is not configured on this server.",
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
        if not cloud_speech.tts_available():
            return _fail("create_audio_lesson", "Audio lessons are unavailable right now because speech synthesis (DEEPINFRA_API_KEY) is not configured on this server.",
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
    source_name = topic
    scope: Dict[str, Any] = {"topic": topic, "count": count}
    if doc_ref:
        src, _ = _resolve_document_source(doc_ref, atts, doc_save_ids)
        if src:
            source_name = src.get("filename") or topic
            if src.get("id"):
                scope["document_ids"] = [src["id"]]
            scope["source_excerpt"] = (src.get("text") or "")[:24000]
    rk = "chat-mcq-" + hashlib.sha256((tenant.current_schema() + "|" + title + "|" + topic + "|" + str(count) + "|" + datetime.utcnow().strftime("%Y%m%d%H%M")).encode()).hexdigest()[:24]
    created = history_db.create_mcq_pack(
        title, topic, source_name,
        request_key=rk, difficulty=diff, scope=scope,
        meta={"requested_count": count, "from_chat": True}, status="queued",
    )
    pack = created.get("pack") if isinstance(created, dict) else None
    if not pack:
        return _fail("create_quiz_pack", "Could not create quiz pack.", title=title, page="practice")
    pid = int(pack["id"])
    mcq_jobs.ensure_handlers()
    job = job_runner.submit(tenant.current_schema(), "mcq_generate", {"pack_id": pid}, dedupe_key="mcq:%d:r1" % pid)
    history_db.attach_mcq_job(pid, job["id"])
    return {
        "ok": True, "tool": "create_quiz_pack", "title": title,
        "summary": "Queued %d %s questions." % (count, diff),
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
    elif target == "diagram":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Diagram #%d" % item_id, "summary": "Deleted.", "page": "diagrams", "action_label": "Open Diagrams", "status": "deleted"}
                    if history_db.delete_diagram(item_id) else _fail("manage_item", "Diagram not found.", page="diagrams"))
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
            job = audiobooks.start_job_for_book(item_id)
            if not job:
                return _fail("manage_item", "Could not retry audiobook right now.", page="audiobooks")
            return {"ok": True, "tool": "manage_item", "title": "Audiobook #%d" % item_id, "summary": "Retry queued.", "job_id": str(job.get("id") or ""), "page": "audiobooks", "action_label": "Open Audiobooks", "status": "queued", "refresh_jobs": True}
    elif target == "audio_lesson":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Audio lesson #%d" % item_id, "summary": "Deleted.", "page": "audiobooks", "action_label": "Open Audiobooks", "status": "deleted"}
                    if audio_lessons.delete_lesson(item_id) else _fail("manage_item", "Audio lesson not found.", page="audiobooks"))
    elif target == "vocabulary":
        if action == "delete":
            return ({"ok": True, "tool": "manage_item", "title": "Word #%d" % item_id, "summary": "Removed.", "page": "vocabulary", "action_label": "Open Vocabulary", "status": "deleted"}
                    if history_db.delete_vocabulary(item_id) else _fail("manage_item", "Vocabulary entry not found.", page="vocabulary"))
    return _fail("manage_item", "Unsupported action '%s' for '%s'." % (action, target))


def _exec_cancel_job(item: Dict[str, Any], *, is_guest: bool) -> Dict[str, Any]:
    if is_guest:
        return _fail("cancel_job", "Sign in with Google to manage background jobs.", title="Jobs", page="jobs")
    jid = str(item.get("job_id") or "").strip()
    if not JOB_ID_RE.match(jid):
        return _fail("cancel_job", "Valid job_id is required.", title="Jobs", page="jobs")
    res = job_runner.cancel(tenant.current_schema(), jid)
    if not res:
        return _fail("cancel_job", "Job '%s' was not found or already finished." % jid[:40], title="Jobs", page="jobs")
    return {"ok": True, "tool": "cancel_job", "title": "Cancelled job", "summary": jid[:40], "job_id": jid,
            "page": "jobs", "action_label": "Open Jobs", "status": "cancelled", "refresh_jobs": True}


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
            elif t == "save_vocabulary":
                res = _exec_save_vocab(item, sid, assistant_message_id, is_guest=is_guest)
            elif t == "manage_plan":
                res = _exec_manage_plan(item, is_guest=is_guest)
            elif t == "manage_item":
                res = _exec_manage_item(item, is_guest=is_guest)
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
