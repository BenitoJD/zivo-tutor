#!/usr/bin/env python3
"""Learner companion routes (deterministic snapshot, bookmarks, check-in, notes)."""
from __future__ import annotations

from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

import companion
import history_db
import keep_learning

PRIORITY = 12


def _query(handler: Any) -> Dict[str, Any]:
    try:
        raw = getattr(handler, "path", "") or ""
        q = parse_qs(urlparse(raw).query, keep_blank_values=True)
        return {k: (v[0] if v else "") for k, v in q.items()}
    except Exception:
        return {}


def handle_get(handler: Any, path: str) -> bool:
    path = str(path or "")
    if path == "/api/companion":
        q = _query(handler)
        sid = str(q.get("session_id") or "").strip() or None
        if sid and not (4 <= len(sid) <= 80):
            handler._send(400, {"ok": False, "error": "invalid session_id"})
            return True
        handler._send(200, companion.build_snapshot(sid))
        return True
    if path == "/api/companion/notes":
        snap = companion.build_snapshot()
        handler._send(200, {
            "ok": True,
            "name": snap.get("name") or "",
            "last_session": snap.get("last_session") or {},
            "last_proof": snap.get("last_proof"),
            "our_notes": snap.get("our_notes") or {},
            "callback": snap.get("callback"),
        })
        return True
    if path == "/api/companion/path":
        q = _query(handler)
        sid = str(q.get("session_id") or "").strip()
        if not sid or not (4 <= len(sid) <= 80):
            handler._send(400, {"ok": False, "error": "invalid session_id"})
            return True
        try:
            meta = history_db.get_session_meta(sid)
        except Exception as exc:
            handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:180]})
            return True
        if not meta:
            handler._send(404, {"ok": False, "error": "chat not found"})
            return True
        md = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
        lp = keep_learning.normalize_path(md.get("learning_path"))
        arch = keep_learning.normalize_archive(md.get("learning_paths_archive"))
        handler._send(200, {
            "ok": True,
            "session_id": sid,
            "session_title": str(meta.get("title") or ""),
            "learning_path": lp,
            "learning_paths_archive": arch,
        })
        return True
    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path = str(path or "")
    if path not in ("/api/companion", "/api/companion/action"):
        return False
    result = companion.handle_action(data)
    handler._send(200, result)
    return True
