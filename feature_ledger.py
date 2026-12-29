#!/usr/bin/env python3
"""Feature routes for Workstream A (Learning Ledger and assessment)."""
from __future__ import annotations

import os
import re
from urllib.parse import parse_qs, urlparse

import ledger_db
import tenant


def _query(handler):
    return parse_qs(urlparse(getattr(handler, "path", "") or "").query, keep_blank_values=True)


def _error(handler, code, message):
    handler._send(code, {"ok": False, "error": str(message)[:300]})
    return True


def _unavailable(handler, exc):
    print("[ledger] request failed: %r" % (exc,), flush=True)
    return _error(handler, 503, "Review ledger unavailable right now")


def _say_back_uses_eta():
    role = str(os.environ.get("ZIVO_ROLE") or "").strip().lower()
    return role in ("web", "api")


def _say_back_via_eta(handler, data):
    import eta
    from eta.workflows.review_say_back import submit_say_back_job

    schema = tenant.current_schema()
    try:
        job = submit_say_back_job(
            item_id=data.get("item_id"),
            text=data.get("text"),
            confidence=data.get("confidence"),
            elapsed_ms=data.get("elapsed_ms", 0),
            op_id=data.get("op_id"),
            schema_name=schema,
        )
    except ValueError as exc:
        return _error(handler, 400, exc)
    except Exception as exc:
        return _unavailable(handler, exc)
    try:
        timeout_sec = max(5.0, float(os.environ.get("ZIVO_SAY_BACK_TIMEOUT_SEC", "240")))
    except (TypeError, ValueError):
        timeout_sec = 240.0
    try:
        done = eta.wait_for_job(job.id, schema_name=schema, timeout_sec=timeout_sec)
    except Exception as exc:
        return _unavailable(handler, exc)
    if done is None:
        return _error(handler, 503, "Review ledger unavailable right now")
    if done.status.value == "succeeded":
        res = done.result if isinstance(done.result, dict) else {}
        if res.get("ok"):
            handler._send(200, res.get("result") or {})
            return True
        status = int(res.get("status") or 503)
        return _error(handler, status, res.get("error") or "Review ledger unavailable right now")
    if done.status.value == "cancelled":
        return _error(handler, 503, "Review ledger unavailable right now")
    return _error(handler, 503, done.error or "Review ledger unavailable right now")


def handle_get(handler, path):
    if path == "/api/review/forecast":
        q = _query(handler)
        raw_days = (q.get("days") or ["14"])[0]
        if str(raw_days) not in ("7", "14", "30"):
            return _error(handler, 400, "days must be 7, 14 or 30")
        try:
            data = ledger_db.forecast(int(raw_days))
        except ValueError as exc:
            return _error(handler, 400, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        handler._send(200, {"ok": True, **data})
        return True

    if path == "/api/review/insights":
        try:
            data = ledger_db.insights()
        except Exception as exc:
            return _unavailable(handler, exc)
        handler._send(200, {"ok": True, **data})
        return True

    if path == "/api/banks/enriched":
        q = _query(handler)
        try:
            data = ledger_db.enriched_bank(
                kind=(q.get("kind") or [None])[0],
                topic=(q.get("topic") or [None])[0],
                q=(q.get("q") or [None])[0],
                limit=(q.get("limit") or ["100"])[0],
                offset=(q.get("offset") or ["0"])[0],
            )
        except ValueError as exc:
            return _error(handler, 400, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        handler._send(200, {"ok": True, **data})
        return True

    if path == "/api/review":
        q = _query(handler)
        mode = (q.get("mode") or ["due"])[0]
        kind = (q.get("kind") or [None])[0] or None
        kinds = (q.get("kinds") or [None])[0]
        filt = (q.get("filter") or [None])[0]
        order = (q.get("order") or [None])[0]
        limit = (q.get("limit") or ["30"])[0]
        try:
            data = ledger_db.review_queue_ext(mode=mode, kind=kind, kinds=kinds, filter=filt, limit=limit, order=order)
        except ValueError as exc:
            return _error(handler, 400, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        if str(mode or "due").strip().lower() == "due":
            try:
                import tutor_app
                tutor_app.schedule_upcoming_review_pregen(limit=2)
            except Exception:
                pass
        handler._send(200, {"ok": True, **data})
        return True

    return False


def handle_post_json(handler, path, data):
    if path == "/api/review/attempt":
        if not isinstance(data, dict):
            return _error(handler, 400, "attempt payload must be an object")
        try:
            result = ledger_db.attempt(
                data.get("item_id"), data.get("response"),
                confidence=data.get("confidence"),
                hints_used=data.get("hints_used", 0),
                elapsed_ms=data.get("elapsed_ms", 0),
                op_id=data.get("op_id"),
            )
        except ValueError as exc:
            return _error(handler, 400, exc)
        except LookupError as exc:
            return _error(handler, 404, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        if result is None:
            return _error(handler, 404, "review item not found")
        handler._send(200, result)
        return True

    m = re.fullmatch(r"/api/exams/(\d{1,12})/review-misses", path)
    if m:
        try:
            out = ledger_db.exam_misses(int(m.group(1)))
        except ledger_db.LedgerConflict as exc:
            handler._send(409, {"ok": False, "error": str(exc)[:240], "code": "exam_active"})
            return True
        except ValueError as exc:
            return _error(handler, 400, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        if out is None:
            return _error(handler, 404, "exam not found")
        handler._send(200, out)
        return True

    if path == "/api/review/say_back/start":
        if not isinstance(data, dict):
            return _error(handler, 400, "say back payload must be an object")
        try:
            out = ledger_db.start_say_back(data.get("item_id"))
        except ValueError as exc:
            return _error(handler, 400, exc)
        except LookupError as exc:
            return _error(handler, 404, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        if out is None:
            return _error(handler, 404, "review item not found")
        handler._send(200, out)
        return True

    if path == "/api/review/say_back/attempt":
        if not isinstance(data, dict):
            return _error(handler, 400, "say back payload must be an object")
        if _say_back_uses_eta():
            return _say_back_via_eta(handler, data)
        try:
            out = ledger_db.attempt_say_back(
                data.get("item_id"), data.get("text"),
                confidence=data.get("confidence"),
                elapsed_ms=data.get("elapsed_ms", 0),
                op_id=data.get("op_id"),
            )
        except ValueError as exc:
            return _error(handler, 400, exc)
        except LookupError as exc:
            return _error(handler, 404, exc)
        except Exception as exc:
            return _unavailable(handler, exc)
        if out is None:
            return _error(handler, 404, "review item not found")
        handler._send(200, out)
        return True

    return False
