#!/usr/bin/env python3
"""HTTP feature routes for MCQ Studio (bulk MCQ generation).

Authenticated routes (tenant-scoped by tutor_app before dispatch):

    POST /api/mcq/analyze
    GET  /api/documents/<id>/content-map
    POST /api/mcq/jobs
    GET  /api/mcq/jobs?active=1&limit=10
    GET  /api/mcq/jobs/<uuid>
    POST /api/mcq/jobs/<uuid>/cancel
    POST /api/mcq/packs/<id>/resume
    GET  /api/quiz_packs?status=&limit=
    GET  /api/quiz_packs/<id>/items?limit=&offset=
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import content_map
import exam_profiles
import flags
import history_db
import job_service
import mcq_jobs
import mcq_studio
import tenant
import tutor_harness

PRIORITY = 45

_JOB_ID_RE = re.compile(r"^[0-9a-fA-F\-]{32,36}$")
_DOC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
_REQUEST_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,120}$")
_MAX_BODY_BYTES = 2 * 1024 * 1024
_MAX_ANALYZE_TEXT = 200000
_MAX_DOCS = 12


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None,
                 headers: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.extra = extra or {}
        self.headers = headers or {}


def _flag_on() -> bool:
    return flags.flag("ZIVO_MCQ_BULK", True)


def _send(handler: Any, code: int, body: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> None:
    try:
        handler._send(code, body, extra_headers=headers or None)
    except TypeError:
        handler._send(code, body)


def _send_error(handler: Any, status: int, code: str, message: str,
                extra: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> None:
    body = {"ok": False, "error": message, "error_code": code}
    if extra:
        body.update(extra)
    _send(handler, status, body, headers)


def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query)
    except Exception:
        return {}


def _first(q: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    return str(vals[0]) if vals else default


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _rate_limit(bucket: str, limit_default: int, env_name: str, window_sec: int = 60) -> None:
    raw = str(os.environ.get(env_name) or "").strip()
    try:
        limit = int(raw) if raw else int(limit_default)
    except (TypeError, ValueError):
        limit = int(limit_default)
    res = history_db.consume_rate_limit(bucket, tenant.current_schema(), limit, window_sec)
    if not res.get("ok"):
        raise ApiError(429, "rate_limited", "Too many requests. Wait a moment and try again.",
                       extra={"retry_after": res.get("retry_after_sec") or window_sec},
                       headers={"Retry-After": str(res.get("retry_after_sec") or window_sec)})


def _quota_view() -> Dict[str, Any]:
    schema = tenant.current_schema()
    try:
        usage = history_db.get_usage(schema)
        metric = (usage.get("metrics") or {}).get("mcq_calls") or {}
        return {"metric": "mcq_calls", "used": metric.get("used", 0),
                "limit": metric.get("limit", 0), "remaining": metric.get("remaining"),
                "percent": metric.get("percent", 0), "unlimited": metric.get("unlimited", False),
                "reset_at": metric.get("reset_at"), "retry_after_sec": metric.get("retry_after_sec")}
    except Exception:
        return {"metric": "mcq_calls", "used": 0, "limit": int(os.environ.get("ZIVO_DAILY_MCQ_CALLS") or 60),
                "remaining": None, "percent": 0, "unlimited": False}


def _check_quota() -> Dict[str, Any]:
    q = _quota_view()
    limit = int(q.get("limit") or 0)
    if limit > 0 and int(q.get("used") or 0) >= limit:
        raise ApiError(429, "quota_exceeded", "Daily MCQ generation limit reached. Try again tomorrow.",
                       extra={"quota": q, "retry_after": q.get("retry_after_sec") or 60},
                       headers={"Retry-After": str(q.get("retry_after_sec") or 60)})
    return q


def _pack_client(pack: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not pack:
        return None
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    mcq_state = meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {}
    plan = meta.get("plan") if isinstance(meta.get("plan"), dict) else {}
    return {
        "id": int(pack.get("id") or 0),
        "pack_id": int(pack.get("pack_id") or pack.get("id") or 0),
        "title": pack.get("title") or "Quiz pack",
        "topic": pack.get("topic") or "General",
        "source_name": pack.get("source_name") or "",
        "status": pack.get("status") or "ready",
        "item_count": int(pack.get("item_count") or 0),
        "job_id": pack.get("job_id") or "",
        "request_key": pack.get("request_key") or "",
        "exam_profile": pack.get("exam_profile") or "",
        "difficulty": pack.get("difficulty") or "standard",
        "created_at": pack.get("created_at"),
        "updated_at": pack.get("updated_at"),
        "plan": _plan_summary(plan),
        "mcq": {k: mcq_state.get(k) for k in ("run_seq", "status", "batches_total", "batches_done",
                                               "batches_failed", "calls", "totals", "error_code")
                if k in mcq_state},
        "capacity_limited": bool(((plan.get("capacity") or {}).get("capacity_limited"))) if plan else False,
        "warnings": [w.get("message") if isinstance(w, dict) else str(w)
                     for w in (meta.get("warnings") or [])][:8],
    }


def _plan_summary(plan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(plan, dict) or not plan:
        return None
    cap = plan.get("capacity") if isinstance(plan.get("capacity"), dict) else {}
    prof = plan.get("profile") if isinstance(plan.get("profile"), dict) else {}
    batches = plan.get("batches") if isinstance(plan.get("batches"), list) else []
    return {
        "target": int(plan.get("target") or 0),
        "requested": cap.get("requested"),
        "mode": cap.get("mode") or "max",
        "raw": cap.get("raw"),
        "plan": cap.get("plan"),
        "capacity_limited": bool(cap.get("capacity_limited")),
        "estimated_calls": len(batches),
        "profile": {"id": prof.get("id"), "label": prof.get("label"),
                    "digest": prof.get("digest"), "options_count": prof.get("options_count"),
                    "grounding": prof.get("grounding")},
    }


def _content_map_for_doc(doc: Dict[str, Any], *, save: bool = True) -> Dict[str, Any]:
    text = str(doc.get("text") or "")
    sha = content_map.text_sha256(text)
    stored = None
    doc_id = str(doc.get("document_id") or doc.get("id") or "")
    if doc_id and doc_id != "text":
        try:
            stored = history_db.get_document_structure(doc_id, text_sha256=sha)
        except Exception:
            stored = None
    cm = content_map.get_content_map(doc, stored)
    if save and doc_id and doc_id != "text" and stored is None:
        try:
            history_db.save_document_structure(doc_id, text_sha256=sha, structure=cm,
                                               map_version=cm.get("map_version") or 1)
        except Exception:
            pass
    return cm


def _sections_from_map(cm: Dict[str, Any], words_per_item: int = 140) -> List[Dict[str, Any]]:
    wpm = max(30, int(words_per_item or 140))
    out = []
    for u in cm.get("units") or []:
        words = int(u.get("words") or 0)
        out.append({
            "id": u.get("id"), "kind": u.get("kind"), "ordinal": u.get("ordinal"),
            "label": u.get("label") or u.get("title") or "Section",
            "locator": u.get("locator") or {},
            "char_start": u.get("char_start"), "char_end": u.get("char_end"),
            "chars": int(u.get("chars") or 0), "words": words,
            "estimated_items": int(words // wpm) if words >= 20 else 0,
            "empty": bool(u.get("empty")),
        })
    return out


def _analyze(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ApiError(400, "invalid_request", "analyze payload must be an object")
    raw_ids = payload.get("document_ids") or []
    if not isinstance(raw_ids, list):
        raise ApiError(400, "invalid_request", "document_ids must be a list")
    doc_ids: List[str] = []
    for raw in raw_ids[: _MAX_DOCS + 1]:
        did = str(raw or "").strip()
        if not _DOC_ID_RE.fullmatch(did):
            raise ApiError(400, "invalid_request", "invalid document id")
        if did not in doc_ids:
            doc_ids.append(did)
    if len(doc_ids) > _MAX_DOCS:
        raise ApiError(400, "invalid_request", "select at most %d documents" % _MAX_DOCS)
    text = payload.get("text")
    if text is not None and not isinstance(text, str):
        raise ApiError(400, "invalid_request", "text must be a string")
    text = str(text or "").strip()
    if len(text) > _MAX_ANALYZE_TEXT:
        raise ApiError(400, "invalid_request", "text is too long")
    if not doc_ids and not text:
        raise ApiError(400, "empty_scope", "Provide a document or paste some notes.")
    profile_id = payload.get("profile_id") or payload.get("profile") or "custom"
    try:
        profile = exam_profiles.load_profile(profile_id)
    except exam_profiles.ProfileError as exc:
        raise ApiError(400, "invalid_profile", str(exc))
    wpm = int(profile.get("words_per_mcq") or 140)
    docs = history_db.get_documents_by_ids(doc_ids) if doc_ids else []
    found = {str(d.get("id")): d for d in docs}
    missing = [d for d in doc_ids if d not in found]
    if missing:
        raise ApiError(404, "document_missing", "Some selected documents were not found.")
    sources = []
    total_words = 0
    for did in doc_ids:
        doc = found[did]
        cm = _content_map_for_doc(doc)
        sections = _sections_from_map(cm, wpm)
        words = int(cm.get("words") or 0)
        total_words += words
        sources.append({
            "document_id": did,
            "filename": doc.get("filename") or "document",
            "format": cm.get("format") or doc.get("format") or "",
            "chars": int(cm.get("chars") or 0),
            "words": words,
            "status": cm.get("status"),
            "primary_axis": cm.get("primary_axis"),
            "coverage": cm.get("coverage") or {},
            "warnings": cm.get("warnings") or [],
            "content_map": content_map.public_map(cm),
            "sections": sections,
        })
    text_entry = None
    if text:
        pseudo = {"id": "text", "document_id": "text", "filename": "Pasted notes",
                  "format": "md", "source": "text", "text": text, "chars": len(text), "meta": {}}
        cm = content_map.build_content_map(pseudo)
        words = int(cm.get("words") or 0)
        total_words += words
        text_entry = {
            "document_id": "text", "filename": "Pasted notes", "format": "md",
            "chars": len(text), "words": words, "status": cm.get("status"),
            "primary_axis": cm.get("primary_axis"), "coverage": cm.get("coverage") or {},
            "warnings": cm.get("warnings") or [],
            "content_map": content_map.public_map(cm),
            "sections": _sections_from_map(cm, wpm),
        }
        sources.append(text_entry)
    return {
        "ok": True,
        "sources": sources,
        "estimate": {
            "words": total_words,
            "words_per_mcq": wpm,
            "estimated_capacity": int(total_words // wpm) if total_words >= wpm else 0,
            "max_questions": mcq_studio.MAX_JOB_ITEMS,
            "profile_id": profile.get("id"),
        },
        "profiles": exam_profiles.public_catalog(),
        "quota": _quota_view(),
        "limits": {"max_questions": mcq_studio.MAX_JOB_ITEMS,
                   "batch_size": mcq_studio.MAX_ITEMS_PER_CALL,
                   "max_documents": _MAX_DOCS, "max_text_chars": _MAX_ANALYZE_TEXT},
    }


def _normalize_scope_request(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str], str]:
    scope_in = payload.get("scope")
    text = payload.get("text") if isinstance(payload.get("text"), str) else ""
    focus = payload.get("focus") if isinstance(payload.get("focus"), str) else ""
    if isinstance(scope_in, dict):
        scope = dict(scope_in)
        if "text" not in scope and text:
            scope["text"] = text
        if "focus" not in scope and focus:
            scope["focus"] = focus
    else:
        doc_ids = payload.get("document_ids")
        if not isinstance(doc_ids, list):
            doc_ids = []
        scope = {"document_ids": doc_ids, "text": text, "focus": focus}
    doc_ids: List[str] = []
    if isinstance(scope.get("documents"), list):
        for entry in scope["documents"]:
            if isinstance(entry, dict):
                did = str(entry.get("document_id") or entry.get("id") or "").strip()
                if did and did != "text" and did not in doc_ids:
                    doc_ids.append(did)
    elif isinstance(scope.get("document_ids"), list):
        for raw in scope["document_ids"]:
            did = str(raw or "").strip()
            if did and did != "text" and did not in doc_ids:
                doc_ids.append(did)
    if len(doc_ids) > _MAX_DOCS:
        raise ApiError(400, "invalid_scope", "select at most %d documents" % _MAX_DOCS)
    text_s = scope.get("text")
    if text_s is not None and not isinstance(text_s, str):
        raise ApiError(400, "invalid_scope", "text must be a string")
    text_out = str(text_s or "").strip()
    if len(text_out) > _MAX_ANALYZE_TEXT:
        raise ApiError(400, "invalid_scope", "text is too long")
    if not doc_ids and not text_out:
        raise ApiError(400, "empty_scope", "Select at least one document, page, section or text.")
    return scope, doc_ids, text_out


def _profile_and_count(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[int], str]:
    raw_prof = payload.get("profile_id")
    if raw_prof is None:
        raw_prof = payload.get("exam_profile")
    if raw_prof is None:
        raw_prof = payload.get("profile")
    overrides = payload.get("profile_overrides") if isinstance(payload.get("profile_overrides"), dict) else None
    if isinstance(raw_prof, dict):
        overrides = dict(raw_prof.get("overrides") or {}) if isinstance(raw_prof.get("overrides"), dict) else overrides
        raw_prof = raw_prof.get("id")
    raw_prof = str(raw_prof or "custom").strip().lower()
    try:
        profile = exam_profiles.resolve_profile(raw_prof, overrides)
    except exam_profiles.ProfileError as exc:
        raise ApiError(400, "invalid_profile", str(exc))
    difficulty = str(payload.get("difficulty") or "standard").strip().lower()
    if difficulty not in ("easy", "standard", "hard", "mixed"):
        difficulty = "standard"
    raw_count = payload.get("count")
    requested_n: Optional[int] = None
    if raw_count is None or raw_count == "max":
        requested_n = None
    elif isinstance(raw_count, dict):
        mode = str(raw_count.get("mode") or "max").strip().lower()
        if mode in ("max", "maximum", "all", "auto"):
            requested_n = None
        elif mode == "fixed":
            raw_n = raw_count.get("n", raw_count.get("value"))
            if isinstance(raw_n, bool):
                raise ApiError(400, "invalid_count", "count must be an integer")
            try:
                requested_n = int(raw_n)
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_count", "count must be an integer")
        else:
            raise ApiError(400, "invalid_count", "count mode must be max or fixed")
    elif isinstance(raw_count, bool):
        raise ApiError(400, "invalid_count", "count must be an integer")
    else:
        try:
            requested_n = int(raw_count)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_count", "count must be an integer")
    if requested_n is not None and (requested_n < 1 or requested_n > mcq_studio.MAX_JOB_ITEMS):
        raise ApiError(400, "invalid_count", "count must be between 1 and %d" % mcq_studio.MAX_JOB_ITEMS)
    return profile, requested_n, difficulty


def _build_job_context(schema: str, payload: Any, handler: Any) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ApiError(400, "invalid_request", "payload must be an object")
    scope, doc_ids, text = _normalize_scope_request(payload)
    profile, requested_n, difficulty = _profile_and_count(payload)
    title = payload.get("title")
    if title is not None and not isinstance(title, str):
        raise ApiError(400, "invalid_request", "title must be a string")
    title = re.sub(r"\s+", " ", str(title or "")).strip()[:120]
    topic = payload.get("topic")
    if topic is not None and not isinstance(topic, str):
        raise ApiError(400, "invalid_request", "topic must be a string")
    topic = re.sub(r"\s+", " ", str(topic or "")).strip()[:100]
    docs = history_db.get_documents_by_ids(doc_ids) if doc_ids else []
    found = {str(d.get("id")): d for d in docs}
    missing = [d for d in doc_ids if d not in found]
    if missing:
        raise ApiError(404, "document_missing", "Some selected documents were not found.")
    docs_list = [found[d] for d in doc_ids]
    if text:
        docs_list.append({"id": "text", "document_id": "text", "filename": "Pasted notes",
                          "format": "md", "source": "text", "text": text, "chars": len(text),
                          "meta": {}, "truncated": False})
    # Load stored maps for scope resolution.
    maps: Dict[str, Dict[str, Any]] = {}
    for doc in docs_list:
        did = str(doc.get("id"))
        if did == "text":
            continue
        sha = content_map.text_sha256(doc.get("text") or "")
        stored = None
        try:
            stored = history_db.get_document_structure(did, text_sha256=sha)
        except Exception:
            stored = None
        maps[did] = content_map.get_content_map(doc, stored)
        if stored is None:
            try:
                history_db.save_document_structure(did, text_sha256=sha, structure=maps[did],
                                                   map_version=maps[did].get("map_version") or 1)
            except Exception:
                pass
    if not maps:
        maps["text"] = content_map.build_content_map(docs_list[0])
    scope_for_resolve = dict(scope)
    scope_for_resolve.pop("text", None)
    try:
        resolution = content_map.resolve_scope(
            docs_list, scope_for_resolve, words_per_item=int(profile["words_per_mcq"]), maps=maps,
        )
    except content_map.ScopeError as exc:
        status = 404 if exc.code == "document_missing" else (422 if exc.code in ("scope_unavailable", "empty_scope") else 400)
        raise ApiError(status, exc.code, str(exc))
    plan = mcq_studio.build_plan(resolution["chunks"], profile, requested_n=requested_n,
                                 max_items=mcq_studio.MAX_JOB_ITEMS)
    cap = plan.get("capacity") or {}
    target = int(plan.get("target") or 0)
    if target < 1 or not plan.get("batches"):
        detail = {"capacity": {k: cap.get(k) for k in ("raw", "plan", "target", "requested", "max_items")},
                  "selected_words": resolution.get("selected_words")}
        raise ApiError(422, "insufficient_material",
                       "The selected scope does not contain enough assessable material for a question.",
                       extra={"capacity": detail["capacity"]})
    # Frozen chunk snapshot: preserve source metadata and selection issues with the plan.
    meta = {
        "version": 1,
        "plan": plan,
        "scope_summary": {
            "documents": [{"document_id": d.get("document_id"), "filename": d.get("filename"),
                           "selected_units": d.get("selected_units")} for d in resolution.get("documents") or []],
            "focus": resolution.get("focus"),
            "selected_words": resolution.get("selected_words"),
            "issues": resolution.get("issues") or [],
        },
        "warnings": [i for i in (resolution.get("issues") or []) if isinstance(i, dict)],
    }
    default_title = title or ("%s MCQs" % profile.get("label", "Custom"))
    if not topic:
        first = docs_list[0] if docs_list else {}
        topic = (str(first.get("filename") or "General").rsplit(".", 1)[0])[:80] or "General"
    source_name = ", ".join(str(d.get("filename") or "document") for d in docs_list)[:200] or "typed notes"
    request_obj = {
        "scope": scope_for_resolve,
        "text_included": bool(text),
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else "",
        "profile_id": profile["id"],
        "profile_digest": profile.get("digest"),
        "requested_count": requested_n,
        "difficulty": difficulty,
        "title": title,
        "topic": topic,
    }
    request_hash = hashlib.sha256(_canonical_json(request_obj).encode("utf-8")).hexdigest()
    rk_header = ""
    try:
        rk_header = str(handler.headers.get("Idempotency-Key") or "").strip() if getattr(handler, "headers", None) else ""
    except Exception:
        rk_header = ""
    rk_body = str(payload.get("client_request_id") or payload.get("idempotency_key") or "").strip()
    if rk_header and rk_body and rk_header != rk_body:
        raise ApiError(400, "invalid_request", "Idempotency-Key header and body id differ")
    request_key = rk_header or rk_body or None
    if request_key is not None and not _REQUEST_KEY_RE.fullmatch(request_key):
        raise ApiError(400, "invalid_request", "idempotency key must be 4 to 120 letters, digits, _ or -")
    meta["request_hash"] = request_hash
    meta["request"] = request_obj
    meta["mcq"] = {"version": 1, "run_seq": 1, "active_job_id": "", "status": "queued",
                   "batches_total": len(plan.get("batches") or []),
                   "profile_id": profile["id"], "profile_digest": profile.get("digest")}
    return {
        "request_key": request_key, "request_hash": request_hash,
        "title": default_title, "topic": topic, "source_name": source_name,
        "profile": profile, "difficulty": difficulty, "scope": scope_for_resolve,
        "meta": meta, "plan": plan, "capacity": cap, "resolution": resolution,
    }, scope, {"request_key": request_key, "request_hash": request_hash}


def _replay_pack(handler: Any, schema: str, pack: Dict[str, Any], request_hash: str) -> None:
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    if str(meta.get("request_hash") or "") != str(request_hash):
        raise ApiError(409, "idempotency_conflict", "This idempotency key was already used for a different request.")
    job = None
    jid = str(pack.get("job_id") or "")
    if jid:
        try:
            job = job_service.get(schema, jid)
        except Exception:
            job = None
    _send(handler, 202, {"ok": True, "replayed": True, "job": job,
                         "pack": _pack_client(pack), "plan": _pack_client(pack).get("plan"),
                         "quota": _quota_view()})


def _create_job(schema: str, payload: Any, handler: Any) -> None:
    ctx_data, _scope, _ids = _build_job_context(schema, payload, handler)
    rk = ctx_data["request_key"]
    request_hash = ctx_data["request_hash"]
    existing = history_db.find_quiz_pack_by_request_key(rk) if rk else None
    if existing:
        _replay_pack(handler, schema, existing, request_hash)
        return
    _rate_limit("mcq_create", 10, "ZIVO_MCQ_CREATE_PER_MIN", 60)
    _check_quota()
    if not tutor_harness.pi_mcq_available():
        raise ApiError(503, "pi_unavailable", "Pi MCQ writer is unavailable right now.")
    created = history_db.create_mcq_pack(
        ctx_data["title"], ctx_data["topic"], ctx_data["source_name"],
        request_key=rk, exam_profile=ctx_data["profile"]["id"], difficulty=ctx_data["difficulty"],
        scope=ctx_data["scope"], meta=ctx_data["meta"], status="queued",
    )
    pack = created.get("pack") if isinstance(created, dict) else None
    if not pack:
        raise ApiError(503, "unavailable", "Could not create the MCQ pack.")
    pid = int(pack["id"])
    if not created.get("created"):
        existing = history_db.find_quiz_pack_by_request_key(rk) if rk else None
        if existing:
            _replay_pack(handler, schema, existing, request_hash)
            return
        raise ApiError(503, "unavailable", "Could not create the MCQ pack.")
    try:
        mcq_jobs.ensure_handlers()
        job = job_service.submit(
            "mcq_generate", {"pack_id": pid}, schema=schema,
            dedupe_key="mcq:%d:r1" % pid, max_attempts=2,
        )
    except Exception as exc:
        msg = str(exc)
        history_db.finalize_mcq_pack(pid, status="failed", error="Could not queue the job: " + msg[:200])
        if "queue_full" in msg:
            raise ApiError(503, "queue_full", "The generation queue is full. Try again shortly.",
                           headers={"Retry-After": "30"})
        if "Pi" in msg and "unavailable" in msg:
            raise ApiError(503, "pi_unavailable", "Pi MCQ writer is unavailable right now.")
        raise ApiError(503, "unavailable", "Could not queue the MCQ generation job.")
    updated = history_db.attach_mcq_job(pid, job["id"]) or pack
    _send(handler, 202, {"ok": True, "replayed": False, "job": job, "pack": _pack_client(updated),
                         "plan": _plan_summary(ctx_data["plan"]), "quota": _quota_view()},
          {"Location": "/api/mcq/jobs/%s" % job["id"]})


def _read_json_body(handler: Any) -> Any:
    try:
        raw_len = getattr(handler, "headers", {}).get("Content-Length", "0") if getattr(handler, "headers", None) else "0"
        n = int(raw_len or 0)
    except Exception:
        n = 0
    if n < 0 or n > _MAX_BODY_BYTES:
        try:
            handler.close_connection = True
        except Exception:
            pass
        raise ApiError(413, "body_too_large", "Request body is too large.")
    raw = b""
    if n > 0:
        try:
            raw = handler.rfile.read(n)
        except Exception:
            raw = b""
    try:
        data = json.loads((raw or b"{}").decode("utf-8")) if raw else {}
    except Exception:
        raise ApiError(400, "invalid_json", "Invalid JSON body.")
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_request", "JSON body must be an object.")
    return data


def _resume_pack(schema: str, pid: int) -> Dict[str, Any]:
    pack = history_db.get_quiz_pack(pid, include_items=False)
    if not pack:
        raise ApiError(404, "pack_not_found", "Quiz pack not found.")
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    plan = meta.get("plan") if isinstance(meta.get("plan"), dict) else None
    if not plan or not plan.get("batches"):
        raise ApiError(409, "not_resumable", "This pack has no resumable generation plan.")
    status = str(pack.get("status") or "")
    if status == "ready":
        raise ApiError(409, "not_resumable", "This pack is already complete.")
    if status not in ("partial", "failed", "cancelled"):
        raise ApiError(409, "not_resumable", "This pack cannot be resumed right now.")
    jid_old = str(pack.get("job_id") or "")
    if jid_old:
        try:
            old_job = job_service.get(schema, jid_old)
        except Exception:
            old_job = None
        if old_job and old_job.get("status") in ("pending", "running"):
            raise ApiError(409, "job_active", "A generation job is already running for this pack.")
    _rate_limit("mcq_resume", 20, "ZIVO_MCQ_RESUME_PER_MIN", 60)
    _check_quota()
    if not tutor_harness.pi_mcq_available():
        raise ApiError(503, "pi_unavailable", "Pi MCQ writer is unavailable right now.")
    state = dict(meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {})
    old_seq = 1
    try:
        old_seq = max(1, int(state.get("run_seq") or 1))
    except (TypeError, ValueError):
        old_seq = 1
    run_seq = old_seq + 1
    state.update({"run_seq": run_seq, "active_job_id": "", "status": "queued"})
    state.pop("error_code", None)
    history_db.update_mcq_pack_checkpoint(pid, status="generating", meta_patch={"mcq": state})
    try:
        mcq_jobs.ensure_handlers()
        job = job_service.submit(
            "mcq_generate", {"pack_id": pid}, schema=schema,
            dedupe_key="mcq:%d:r%d" % (pid, run_seq), max_attempts=2,
        )
    except Exception as exc:
        history_db.finalize_mcq_pack(pid, status="partial", error="Could not resume: " + str(exc)[:200])
        if "queue_full" in str(exc):
            raise ApiError(503, "queue_full", "The generation queue is full. Try again shortly.",
                           headers={"Retry-After": "30"})
        raise ApiError(503, "unavailable", "Could not queue the resume job.")
    updated = history_db.attach_mcq_job(pid, job["id"]) or pack
    return {"ok": True, "replayed": False, "job": job, "pack": _pack_client(updated),
            "plan": _plan_summary(plan), "quota": _quota_view()}


def _job_with_pack(schema: str, job: Dict[str, Any]) -> Dict[str, Any]:
    pack = history_db.find_quiz_pack_by_job_id(job.get("id"))
    return {"job": job, "pack": _pack_client(pack)}


def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    q = _query(handler)
    schema = tenant.current_schema()
    # Content map route (claim even when disabled so it never falls through to generic docs).
    m = re.fullmatch(r"/api/documents/([A-Za-z0-9_-]{4,80})/content-map", path)
    if m:
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        did = m.group(1)
        try:
            doc = history_db.get_document(did, include_text=True)
            if not doc:
                raise ApiError(404, "document_not_found", "Document not found.")
            cm = _content_map_for_doc(doc)
            profile_id = _first(q, "profile_id", "custom") or "custom"
            try:
                prof = exam_profiles.load_profile(profile_id)
            except exam_profiles.ProfileError:
                prof = exam_profiles.load_profile("custom")
            wpm = int(prof.get("words_per_mcq") or 140)
            _send(handler, 200, {
                "ok": True, "document_id": did, "filename": doc.get("filename") or "document",
                "chars": len(str(doc.get("text") or "")),
                "content_map": content_map.public_map(cm),
                "sections": _sections_from_map(cm, wpm),
                "estimate": {"words": int(cm.get("words") or 0), "words_per_mcq": wpm,
                             "estimated_capacity": int(cm.get("words") or 0) // wpm},
            })
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception as exc:
            print("[mcq] content map failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "Content map is unavailable right now.")
        return True
    if path in ("/api/mcq/jobs", "/api/mcq/jobs/") or path.startswith("/api/mcq/jobs?"):
        pass
    if path == "/api/mcq/jobs":
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        try:
            active = _first(q, "active", "").strip().lower() in ("1", "true", "yes")
            try:
                limit = max(1, min(int(_first(q, "limit", "20") or 20), 100))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_request", "limit must be an integer")
            jobs: List[Dict[str, Any]] = []
            if active:
                for st in ("pending", "running"):
                    jobs.extend(job_service.list_jobs(schema, kind="mcq_generate", status=st, limit=limit))
                jobs.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
            else:
                jobs = job_service.list_jobs(schema, kind="mcq_generate", limit=limit)
            out = []
            for job in jobs[:limit]:
                pack = history_db.find_quiz_pack_by_job_id(job.get("id"))
                out.append({"job": job, "pack": _pack_client(pack)})
            _send(handler, 200, {"ok": True, "jobs": out})
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception as exc:
            print("[mcq] jobs list failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "Jobs are unavailable right now.")
        return True
    m = re.fullmatch(r"/api/mcq/jobs/([0-9a-fA-F\-]{32,36})", path)
    if m:
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        jid = m.group(1)
        try:
            job = job_service.get(schema, jid)
            if not job or job.get("kind") != "mcq_generate":
                raise ApiError(404, "job_not_found", "Job not found.")
            pack = history_db.find_quiz_pack_by_job_id(jid)
            plan = None
            if pack:
                meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
                plan = _plan_summary(meta.get("plan") if isinstance(meta.get("plan"), dict) else {})
            _send(handler, 200, {"ok": True, "job": job, "pack": _pack_client(pack), "plan": plan})
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception as exc:
            print("[mcq] job get failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "Job status is unavailable right now.")
        return True
    if path == "/api/quiz_packs":
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        try:
            status = _first(q, "status", "").strip().lower() or None
            try:
                limit = max(1, min(int(_first(q, "limit", "50") or 50), 200))
                offset = max(0, int(_first(q, "offset", "0") or 0))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_request", "limit and offset must be integers")
            data = history_db.list_quiz_packs(status=status, limit=limit, offset=offset)
            packs = [_pack_client(p) for p in data.get("packs") or []]
            _send(handler, 200, {"ok": True, "packs": packs, "total": data.get("total", len(packs)),
                                 "limit": limit, "offset": offset})
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception as exc:
            print("[mcq] packs list failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "Quiz packs are unavailable right now.")
        return True
    m = re.fullmatch(r"/api/quiz_packs/(\d{1,12})/items", path)
    if m:
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        pid = int(m.group(1))
        try:
            try:
                limit = max(1, min(int(_first(q, "limit", "200") or 200), 500))
                offset = max(0, int(_first(q, "offset", "0") or 0))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_request", "limit and offset must be integers")
            pack = history_db.get_quiz_pack(pid, include_items=True)
            if not pack:
                raise ApiError(404, "pack_not_found", "Quiz pack not found.")
            items = pack.get("items") or []
            out_items = []
            for it in items[offset:offset + limit]:
                item = {k: v for k, v in it.items() if k not in ("fingerprint",)}
                out_items.append(item)
            _send(handler, 200, {"ok": True, "pack_id": pid, "items": out_items,
                                 "total": len(items), "limit": limit, "offset": offset})
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception as exc:
            print("[mcq] pack items failed: %r" % (exc,), flush=True)
            _send_error(handler, 503, "unavailable", "Quiz pack items are unavailable right now.")
        return True
    m = re.fullmatch(r"/api/quiz_packs/(\d{1,12})", path)
    if m:
        if not _flag_on():
            _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
            return True
        try:
            pack = history_db.get_quiz_pack(int(m.group(1)), include_items=True)
            if not pack:
                raise ApiError(404, "pack_not_found", "Quiz pack not found.")
            out_pack = _pack_client(pack)
            out_pack["items"] = pack.get("items") or []
            _send(handler, 200, {"ok": True, "pack": out_pack})
        except ApiError as exc:
            _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
        except Exception:
            _send_error(handler, 503, "unavailable", "Quiz pack is unavailable right now.")
        return True
    return False


_POST_ANALYZE = "/api/mcq/analyze"
_POST_JOBS = "/api/mcq/jobs"
_CANCEL_RE = re.compile(r"^/api/mcq/jobs/([0-9a-fA-F\-]{32,36})/cancel$")
_RESUME_RE = re.compile(r"^/api/mcq/packs/(\d{1,12})/resume$")


def _mcq_analyze_uses_eta() -> bool:
    role = str(os.environ.get("ZIVO_ROLE") or "").strip().lower()
    return role in ("web", "api")


def _mcq_analyze_via_eta(handler: Any, schema: str, data: Any) -> None:
    import eta
    from eta.workflows.mcq_analyze import submit_mcq_analyze_job

    if not isinstance(data, dict):
        _send_error(handler, 400, "invalid_request", "analyze payload must be an object")
        return
    try:
        job = submit_mcq_analyze_job(data=data, schema_name=schema)
    except Exception as exc:
        print("[mcq] analyze submit failed: %r" % (exc,), flush=True)
        _send_error(handler, 503, "unavailable", "MCQ Studio is unavailable right now.")
        return
    try:
        timeout_sec = max(5.0, float(os.environ.get("ZIVO_MCQ_ANALYZE_TIMEOUT_SEC", "180")))
    except (TypeError, ValueError):
        timeout_sec = 180.0
    try:
        done = eta.wait_for_job(job.id, schema_name=schema, timeout_sec=timeout_sec)
    except Exception as exc:
        print("[mcq] analyze wait failed: %r" % (exc,), flush=True)
        _send_error(handler, 503, "unavailable", "MCQ Studio is unavailable right now.")
        return
    if done is None:
        _send_error(handler, 503, "unavailable", "MCQ Studio is unavailable right now.")
        return
    if done.status.value == "succeeded":
        res = done.result if isinstance(done.result, dict) else {}
        if res.get("ok"):
            _send(handler, int(res.get("status") or 200), res.get("result") or {})
            return
        _send_error(
            handler,
            int(res.get("status") or 503),
            str(res.get("code") or "unavailable"),
            str(res.get("error") or "MCQ Studio is unavailable right now."),
            res.get("extra") if isinstance(res.get("extra"), dict) else None,
            res.get("headers") if isinstance(res.get("headers"), dict) else None,
        )
        return
    err = done.error if done is not None and done.error else "MCQ Studio is unavailable right now."
    _send_error(handler, 503, "unavailable", str(err)[:300])


def _matches_post(path: str) -> bool:
    return (path == _POST_ANALYZE or path == _POST_JOBS
            or bool(_CANCEL_RE.fullmatch(path)) or bool(_RESUME_RE.fullmatch(path)))


def handle_post_raw(handler: Any, path: str) -> bool:
    path = str(path or "")
    if not _matches_post(path):
        return False
    if not _flag_on():
        try:
            handler.close_connection = True
        except Exception:
            pass
        _send_error(handler, 404, "feature_disabled", "MCQ Studio is disabled.")
        return True
    schema = tenant.current_schema()
    try:
        data = _read_json_body(handler)
        if path == _POST_ANALYZE:
            if _mcq_analyze_uses_eta():
                _mcq_analyze_via_eta(handler, schema, data)
            else:
                _send(handler, 200, _analyze(data))
        elif path == _POST_JOBS:
            _create_job(schema, data, handler)
        else:
            cm = _CANCEL_RE.fullmatch(path)
            if cm:
                jid = cm.group(1)
                job = job_service.get(schema, jid)
                if not job or job.get("kind") != "mcq_generate":
                    raise ApiError(404, "job_not_found", "Job not found.")
                cancelled = job_service.cancel(schema, jid)
                if not cancelled:
                    raise ApiError(404, "job_not_found", "Job not found.")
                pack = history_db.find_quiz_pack_by_job_id(jid)
                done = bool(cancelled.get("status") == "cancelled" or cancelled.get("cancel_requested"))
                if pack and done:
                    pk = history_db.get_quiz_pack(pack["id"], include_items=False) or pack
                    if int(pk.get("item_count") or 0) > 0:
                        history_db.finalize_mcq_pack(pack["id"], status="partial", error="Cancelled by user")
                    else:
                        history_db.finalize_mcq_pack(pack["id"], status="cancelled", error="Cancelled by user")
                    pack = history_db.get_quiz_pack(pack["id"], include_items=False) or pack
                _send(handler, 200, {"ok": True, "id": jid, "status": cancelled.get("status"),
                                     "cancelled": done, "job": cancelled, "pack": _pack_client(pack)})
                return True
            rm = _RESUME_RE.fullmatch(path)
            if rm:
                out = _resume_pack(schema, int(rm.group(1)))
                _send(handler, 202, out, {"Location": "/api/mcq/jobs/%s" % out["job"]["id"]})
                return True
        return True
    except ApiError as exc:
        _send_error(handler, exc.status, exc.code, exc.message, exc.extra, exc.headers)
    except exam_profiles.ProfileError as exc:
        _send_error(handler, 400, "invalid_profile", str(exc))
    except ValueError as exc:
        _send_error(handler, 400, "invalid_request", str(exc)[:300])
    except Exception as exc:
        print("[mcq] route failed path=%s: %r" % (path, exc), flush=True)
        _send_error(handler, 503, "unavailable", "MCQ Studio is unavailable right now.")
    return True


# Register the job handler when this module loads.
try:
    mcq_jobs.ensure_handlers()
except Exception as _mcq_reg_err:
    print("[mcq] handler registration failed: %r" % (_mcq_reg_err,), flush=True)
