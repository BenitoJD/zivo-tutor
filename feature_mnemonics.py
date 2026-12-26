#!/usr/bin/env python3
"""HTTP routes for Zivo Number memory (feature module, auto-discovered by feature_routes).

Routes (tenant-scoped and authenticated by tutor_app before dispatch):

    GET    /api/mnemonics                              sets, default set, digit-letter map, capabilities
    GET    /api/mnemonics/capabilities                 AI story weaving and TTS availability
    GET    /api/mnemonics/pegs?set=<id>                full 00-99 peg table for one set
    GET    /api/mnemonics/stories[?limit=60]           saved number stories
    GET    /api/mnemonics/stories/<id>                 one saved story with chunks
    GET    /api/mnemonics/export?set=<id>&format=csv|xlsx|json   download the peg table
    POST   /api/mnemonics/encode                       deterministic number -> chunks + story
    POST   /api/mnemonics/decode                       character list/story -> digits
    POST   /api/mnemonics/sets                         create a set (copy default, another set or blank)
    POST   /api/mnemonics/sets/<id>/import             JSON peg import
    POST   /api/mnemonics/sets/<id>/import?filename=x  raw CSV/TSV/XLSX/JSON upload
    POST   /api/mnemonics/sets/<id>/seed               add peg cards to spaced review (forward/reverse/both)
    POST   /api/mnemonics/stories                      save a number story (optionally seed review)
    POST   /api/mnemonics/stories/<id>/study           seed one review card per chunk
    POST   /api/mnemonics/stories/<id>/weave           queue an AI story polish job
    PATCH  /api/mnemonics/sets/<id>                    rename or reset a set
    PATCH  /api/mnemonics/pegs/<set>/<slot>            edit one peg (character, action, initials, note)
    PATCH  /api/mnemonics/stories/<id>                 rename or edit story text
    DELETE /api/mnemonics/sets/<id>                    delete a custom set
    DELETE /api/mnemonics/stories/<id>                 delete a saved story and its review cards

Guests can use the deterministic peg table and encoding; AI weaving reports honestly
when Pi is unavailable. There is no usage quota or per-number charge.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

import mnemonic_db
import number_memory

PRIORITY = 45

SET_RE = re.compile(r"^/api/mnemonics/sets/(\d{1,12})$")
PEG_RE = re.compile(r"^/api/mnemonics/pegs/(\d{1,12})/(\d{1,2})$")
IMPORT_RE = re.compile(r"^/api/mnemonics/sets/(\d{1,12})/import$")
SEED_RE = re.compile(r"^/api/mnemonics/sets/(\d{1,12})/seed$")
STORY_RE = re.compile(r"^/api/mnemonics/stories/(\d{1,12})$")
STORY_STUDY_RE = re.compile(r"^/api/mnemonics/stories/(\d{1,12})/study$")
STORY_WEAVE_RE = re.compile(r"^/api/mnemonics/stories/(\d{1,12})/weave$")
MAX_IMPORT_BYTES = 2 * 1024 * 1024


def _send(handler: Any, code: int, body: Any) -> None:
    try:
        handler._send(code, body)
    except TypeError:
        handler._send(code, body, "application/json")


def _err(handler: Any, code: int, message: Any, *, error_code: Optional[str] = None, **extra: Any) -> bool:
    body: Dict[str, Any] = {"ok": False, "error": str(message or "Something went wrong.")[:320]}
    if error_code:
        body["error_code"] = error_code
    body.update(extra)
    _send(handler, code, body)
    return True


def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        return parse_qs(urlparse(str(getattr(handler, "path", "") or "")).query, keep_blank_values=True)
    except Exception:
        return {}


def _q1(q: Dict[str, List[str]], key: str, default: str = "") -> str:
    vals = q.get(key) or []
    return str(vals[0]).strip() if vals else default


def _header(handler: Any, name: str, default: str = "") -> str:
    headers = getattr(handler, "headers", None)
    if headers is None:
        return default
    try:
        value = headers.get(name)
        if value is not None:
            return str(value)
    except Exception:
        pass
    return default


def _capabilities() -> Dict[str, Any]:
    ai_available = False
    try:
        import tutor_harness
        ai_available = bool(tutor_harness.pi_mnemonic_available())
    except Exception:
        ai_available = False
    tts_available = False
    try:
        import cloud_speech
        tts_available = bool(cloud_speech.tts_available())
    except Exception:
        tts_available = False
    return {
        "ai_weave_available": ai_available,
        "tts_available": tts_available,
        "chunk_sizes": list(number_memory.CHUNK_SIZES),
        "default_chunk_size": number_memory.DEFAULT_CHUNK_SIZE,
        "max_digits": number_memory.MAX_DIGITS,
        "import_max_bytes": MAX_IMPORT_BYTES,
        "export_formats": ["csv", "xlsx", "json"],
        "digit_letters": dict(number_memory.DIGIT_LETTERS),
    }


def _guard(handler: Any, label: str, fn: Any, *, unavailable: str = "Number memory is unavailable right now.") -> bool:
    try:
        code, body = fn()
    except ValueError as exc:
        return _err(handler, 400, exc)
    except mnemonic_db.MnemonicNotFound as exc:
        return _err(handler, 404, exc)
    except Exception as exc:
        print("[mnemonics] %s failed: %r" % (label, exc), flush=True)
        return _err(handler, 503, unavailable)
    _send(handler, code, body)
    return True


def _download(handler: Any, filename: str, data: bytes, content_type: str) -> bool:
    try:
        safe = os.path.basename(str(filename or "number-pegs").replace("\\", "/"))
        safe = re.sub(r"[^A-Za-z0-9._ -]+", "-", safe).strip(" .-")[:120] or "number-pegs"
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Content-Disposition", 'attachment; filename="%s"' % safe)
        handler.send_header("Cache-Control", "private, max-age=0, no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.end_headers()
        wfile = getattr(handler, "wfile", None)
        if wfile is not None:
            wfile.write(data)
        return True
    except Exception as exc:
        print("[mnemonics] download failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Could not prepare that download right now.")


def handle_get(handler: Any, path: str) -> bool:
    p = path or ""
    q = _query(handler)

    if p == "/api/mnemonics":
        def build():
            data = mnemonic_db.list_sets()
            return 200, {"ok": True, **data, "capabilities": _capabilities()}
        return _guard(handler, "list", build)

    if p == "/api/mnemonics/capabilities":
        _send(handler, 200, {"ok": True, **_capabilities()})
        return True

    if p == "/api/mnemonics/pegs":
        set_ref = _q1(q, "set", "") or None

        def build():
            data = mnemonic_db.get_pegs(set_ref)
            return 200, {"ok": True, **data, "capabilities": _capabilities()}
        return _guard(handler, "pegs", build)

    if p == "/api/mnemonics/stories":
        limit = _q1(q, "limit", "60")

        def build():
            stories = mnemonic_db.list_stories(limit)
            return 200, {"ok": True, "stories": stories}
        return _guard(handler, "stories", build)

    m = STORY_RE.match(p)
    if m:
        story_id = m.group(1)

        def build():
            story = mnemonic_db.get_story(story_id)
            if not story:
                raise mnemonic_db.MnemonicNotFound("Story not found")
            return 200, {"ok": True, "story": story}
        return _guard(handler, "story get", build)

    if p == "/api/mnemonics/export":
        set_ref = _q1(q, "set", "") or None
        fmt = (_q1(q, "format", "csv") or "csv").lower()
        if fmt not in ("csv", "xlsx", "json"):
            return _err(handler, 400, "format must be csv, xlsx or json")
        try:
            data = mnemonic_db.get_pegs(set_ref)
            pegs = data["pegs"]
            set_id = data["set"]["id"]
        except ValueError as exc:
            return _err(handler, 400, exc)
        except mnemonic_db.MnemonicNotFound as exc:
            return _err(handler, 404, exc)
        except Exception as exc:
            print("[mnemonics] export failed: %r" % (exc,), flush=True)
            return _err(handler, 503, "Number memory is unavailable right now.")
        if fmt == "csv":
            return _download(handler, "zivo-number-pegs-%s.csv" % set_id,
                             number_memory.export_csv(pegs).encode("utf-8"),
                             "text/csv; charset=utf-8")
        if fmt == "json":
            body = json.dumps(number_memory.export_json(pegs), ensure_ascii=False, indent=2).encode("utf-8")
            return _download(handler, "zivo-number-pegs-%s.json" % set_id, body, "application/json; charset=utf-8")
        return _download(handler, "zivo-number-pegs-%s.xlsx" % set_id, number_memory.export_xlsx(pegs),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    p = path or ""
    payload = data if isinstance(data, dict) else {}

    if p == "/api/mnemonics/encode":
        if not isinstance(data, dict):
            return _err(handler, 400, "encode payload must be an object")

        def build():
            set_ref = payload.get("set_id")
            pegs_data = mnemonic_db.get_pegs(set_ref)
            encoded = number_memory.encode_number(
                payload.get("number"), pegs_data["pegs"], payload.get("chunk_size"),
            )
            return 200, {"ok": True, "set": pegs_data["set"], **encoded}
        return _guard(handler, "encode", build)

    if p == "/api/mnemonics/decode":
        if not isinstance(data, dict):
            return _err(handler, 400, "decode payload must be an object")

        def build():
            pegs_data = mnemonic_db.get_pegs(payload.get("set_id"))
            if isinstance(payload.get("pegs"), list):
                result = number_memory.decode_pegs(payload.get("pegs"), pegs_data["pegs"])
            else:
                result = number_memory.decode_text(payload.get("text"), pegs_data["pegs"])
            return 200, {"ok": True, "set": pegs_data["set"], **result}
        return _guard(handler, "decode", build)

    if p == "/api/mnemonics/sets":
        if not isinstance(data, dict):
            return _err(handler, 400, "set payload must be an object")

        def build():
            out = mnemonic_db.create_set(payload.get("name"), payload.get("copy_from"))
            listing = mnemonic_db.list_sets()
            return 200, {"ok": True, "set": out["set"], "pegs": out["pegs"],
                         "sets": listing["sets"], "default_set_id": listing["default_set_id"]}
        return _guard(handler, "create set", build)

    m = SEED_RE.match(p)
    if m:
        set_id = m.group(1)
        direction = payload.get("direction") if "direction" in payload else _q1(_query(handler), "direction", "forward")

        def build():
            out = mnemonic_db.seed_peg_items(set_id, direction)
            return 200, {"ok": True, **out}
        return _guard(handler, "seed pegs", build)

    m = IMPORT_RE.match(p)
    if m:
        set_id = m.group(1)
        if not isinstance(data, dict):
            return _err(handler, 400, "import payload must be an object")

        def build():
            parsed = number_memory.parse_import_json(data)
            out = mnemonic_db.import_pegs(set_id, parsed)
            pegs_data = mnemonic_db.get_pegs(set_id)
            return 200, {"ok": True, **out, "pegs": pegs_data["pegs"], "set": pegs_data["set"]}
        return _guard(handler, "import json", build)

    if p == "/api/mnemonics/stories":
        if not isinstance(data, dict):
            return _err(handler, 400, "story payload must be an object")

        def build():
            out = mnemonic_db.create_story(
                payload.get("number"),
                chunk_size=payload.get("chunk_size"),
                set_id=payload.get("set_id"),
                title=payload.get("title"),
                story=payload.get("story"),
                source=payload.get("source") or "manual",
            )
            result: Dict[str, Any] = {"ok": True, "story": out["story"]}
            if payload.get("study"):
                study = mnemonic_db.seed_story_items(out["story"]["id"])
                result["study"] = study
            return 200, result
        return _guard(handler, "create story", build)

    m = STORY_STUDY_RE.match(p)
    if m:
        story_id = m.group(1)

        def build():
            out = mnemonic_db.seed_story_items(story_id)
            return 200, {"ok": True, **out}
        return _guard(handler, "study story", build)

    m = STORY_WEAVE_RE.match(p)
    if m:
        story_id = m.group(1)

        def build():
            story = mnemonic_db.get_story(story_id)
            if not story:
                raise mnemonic_db.MnemonicNotFound("Story not found")
            try:
                import tutor_harness
                available = bool(tutor_harness.pi_mnemonic_available())
            except Exception:
                available = False
            if not available:
                return 503, {"ok": False, "error": "AI story weaving is unavailable right now.",
                             "error_code": "ai_unavailable"}
            try:
                import studio_jobs
                job = studio_jobs.submit_mnemonic_weave_job({
                    "story_id": story["id"],
                    "set_id": story.get("set_id"),
                    "number": story["number"],
                    "title": story.get("title") or "",
                    "chunks": story.get("chunks") or [],
                })
            except Exception as exc:
                print("[mnemonics] weave submit failed: %r" % (exc,), flush=True)
                return 503, {"ok": False, "error": "Could not start the story job. Try again in a moment.",
                             "error_code": "queue_busy"}
            return 202, {"ok": True, "job_id": str((job or {}).get("id") or ""),
                         "status": str((job or {}).get("status") or "pending"), "story_id": story["id"]}
        return _guard(handler, "weave story", build)

    return False


def handle_post_raw(handler: Any, path: str) -> bool:
    p = (path or "").split("?", 1)[0]
    m = IMPORT_RE.match(p)
    if not m:
        return False
    ctype = _header(handler, "Content-Type").lower()
    q = _query(handler)
    filename = unquote(_q1(q, "filename", "")).strip() or "import"
    if "application/json" in ctype and not filename:
        return False
    try:
        n = int(_header(handler, "Content-Length", "0") or "0")
    except (TypeError, ValueError):
        return _err(handler, 400, "invalid Content-Length")
    if n < 0:
        return _err(handler, 400, "invalid Content-Length")
    if n == 0:
        return _err(handler, 400, "That upload was empty.", error_code="empty_file")
    if n > MAX_IMPORT_BYTES:
        try:
            handler.close_connection = True
        except Exception:
            pass
        return _err(handler, 413, "That file is too large (2 MB max for peg import).", error_code="too_large")
    rfile = getattr(handler, "rfile", None)
    if rfile is None:
        return _err(handler, 400, "missing upload body")
    try:
        raw = rfile.read(n)
    except Exception:
        return _err(handler, 400, "Could not read the uploaded file.")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != n:
        return _err(handler, 400, "The upload was interrupted before the whole file arrived.")
    set_id = m.group(1)
    clean_name = os.path.basename(filename.replace("\\", "/"))[:200] or "import"
    errors: List[str] = []
    try:
        parsed = number_memory.parse_import_bytes(clean_name, bytes(raw))
        out = mnemonic_db.import_pegs(set_id, parsed)
    except ValueError as exc:
        return _err(handler, 400, str(exc))
    except mnemonic_db.MnemonicNotFound as exc:
        return _err(handler, 404, exc)
    except Exception as exc:
        print("[mnemonics] import failed: %r" % (exc,), flush=True)
        return _err(handler, 503, "Number memory is unavailable right now.")
    pegs_data = mnemonic_db.get_pegs(set_id)
    _send(handler, 200, {"ok": True, **out, "filename": clean_name, "errors": errors or out.get("errors") or [],
                         "pegs": pegs_data["pegs"], "set": pegs_data["set"]})
    return True


def handle_patch(handler: Any, path: str, data: Any) -> bool:
    p = path or ""
    if not isinstance(data, dict):
        return _err(handler, 400, "update payload must be an object")

    m = SET_RE.match(p)
    if m:
        set_id = m.group(1)

        def build():
            if data.get("reset"):
                out = mnemonic_db.reset_set(set_id)
                return 200, {"ok": True, "set": out["set"], "pegs": out["pegs"]}
            if "name" in data:
                out = mnemonic_db.rename_set(set_id, data.get("name"))
                return 200, {"ok": True, "set": out["set"]}
            raise ValueError("Provide a name or reset=true")
        return _guard(handler, "patch set", build)

    m = PEG_RE.match(p)
    if m:
        set_id, slot = m.group(1), m.group(2)

        def build():
            out = mnemonic_db.update_peg(set_id, slot, data)
            return 200, {"ok": True, **out}
        return _guard(handler, "patch peg", build)

    m = STORY_RE.match(p)
    if m:
        story_id = m.group(1)

        def build():
            out = mnemonic_db.update_story(story_id, data, source=data.get("source"))
            return 200, {"ok": True, "story": out["story"]}
        return _guard(handler, "patch story", build)

    return False


def handle_delete(handler: Any, path: str) -> bool:
    p = path or ""
    m = SET_RE.match(p)
    if m:
        def build():
            deleted = mnemonic_db.delete_set(m.group(1))
            if not deleted:
                raise mnemonic_db.MnemonicNotFound("Peg set not found")
            return 200, {"ok": True, "deleted": True, "id": int(m.group(1))}
        return _guard(handler, "delete set", build)

    m = STORY_RE.match(p)
    if m:
        def build():
            deleted = mnemonic_db.delete_story(m.group(1))
            if not deleted:
                raise mnemonic_db.MnemonicNotFound("Story not found")
            return 200, {"ok": True, "deleted": True, "id": int(m.group(1))}
        return _guard(handler, "delete story", build)

    return False
