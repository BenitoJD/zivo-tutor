#!/usr/bin/env python3
"""Job status and cancel routes (Workstream I).

Routes (all tenant-scoped by tutor_app before dispatch):

    GET  /api/jobs?kind=&status=&limit=50   -> {"ok": true, "jobs": [...]}
    GET  /api/jobs/<uuid>                   -> {"ok": true, "job": {...}} or 404
    POST /api/jobs/<uuid>/cancel            -> {"ok": true, "id", "status", "cancelled"}
                                               idempotent; 404 for unknown/other tenant

Existing /api/diagram_job routes are never intercepted. There is no public
POST /api/jobs submit endpoint.
"""
from __future__ import annotations

import re
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

import job_service
import tenant

PRIORITY = 50

_JOB_ID_RE = re.compile(r"^[0-9a-fA-F\-]{32,36}$")
_SINGLE_RE = re.compile(r"^/api/jobs/([^/]+)$")
_CANCEL_RE = re.compile(r"^/api/jobs/([^/]+)/cancel$")


def _query(handler: Any) -> Dict[str, Any]:
    try:
        return parse_qs(urlparse(getattr(handler, "path", "") or "").query)
    except Exception:
        return {}


def _first(query: Dict[str, Any], key: str, default: str = "") -> str:
    values = query.get(key) or []
    if not values:
        return default
    value = values[0]
    return value if isinstance(value, str) else str(value)


def handle_get(handler: Any, path: str) -> bool:
    if path == "/api/jobs":
        schema = tenant.current_schema()
        query = _query(handler)
        kind = _first(query, "kind").strip() or None
        status = _first(query, "status").strip() or None
        limit_raw = _first(query, "limit").strip()
        limit = 50
        if limit_raw:
            try:
                limit = int(limit_raw)
            except (TypeError, ValueError):
                raise ValueError("limit must be an integer")
        if kind is not None and kind not in job_service.ALLOWED_KINDS:
            raise ValueError("unknown job kind")
        if status is not None and status not in job_service.ALLOWED_STATUSES:
            raise ValueError("unknown job status")
        try:
            jobs = job_service.list_jobs(schema, kind=kind, status=status, limit=limit)
        except ValueError:
            raise
        except Exception as exc:
            print("[jobs] list failed schema=%s: %r" % (schema, exc), flush=True)
            handler._send(503, {"ok": False, "error": "Jobs are unavailable right now."})
            return True
        handler._send(200, {"ok": True, "jobs": jobs})
        return True

    match = _SINGLE_RE.fullmatch(path or "")
    if not match:
        return False
    job_id = match.group(1)
    if not _JOB_ID_RE.fullmatch(job_id):
        handler._send(404, {"ok": False, "error": "job not found"})
        return True
    schema = tenant.current_schema()
    try:
        job = job_service.get(schema, job_id)
    except Exception as exc:
        print("[jobs] get failed schema=%s: %r" % (schema, exc), flush=True)
        handler._send(503, {"ok": False, "error": "Jobs are unavailable right now."})
        return True
    if not job:
        handler._send(404, {"ok": False, "error": "job not found"})
        return True
    handler._send(200, {"ok": True, "job": job})
    return True


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    match = _CANCEL_RE.fullmatch(path or "")
    if not match:
        return False
    job_id = match.group(1)
    if not _JOB_ID_RE.fullmatch(job_id):
        handler._send(404, {"ok": False, "error": "job not found"})
        return True
    schema = tenant.current_schema()
    try:
        job = job_service.cancel(schema, job_id)
    except Exception as exc:
        print("[jobs] cancel failed schema=%s: %r" % (schema, exc), flush=True)
        handler._send(503, {"ok": False, "error": "Jobs are unavailable right now."})
        return True
    if not job:
        handler._send(404, {"ok": False, "error": "job not found"})
        return True
    cancelled = bool(job.get("status") == "cancelled" or job.get("cancel_requested"))
    handler._send(200, {
        "ok": True,
        "id": job_id,
        "status": job.get("status"),
        "cancelled": cancelled,
    })
    return True
