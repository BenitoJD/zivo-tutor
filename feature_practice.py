"""Practice tools routes: worked step checks, SQL blocks, Anki import and library replay.

Loaded through feature_routes. Routes handled:
  POST /api/practice_block   (step_index, SQL blocks, worked final with saved steps)
  POST /api/import/anki      (raw .apkg or TSV/CSV body, 20 MB cap)
  GET  /api/library/block    (id=<message_id>-b<index> or <message_id>-q)
"""
from __future__ import annotations

import copy
import hashlib
import io
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import anki_import
import history_db
import learning_blocks
import practice_blocks

PRIORITY = 80
MAX_ANKI_BYTES = anki_import.MAX_UPLOAD_BYTES
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_ID_RE = re.compile(r"^(\d{1,12})-(b(\d{1,3})|q)$")


def _query(handler: Any, path: str = "") -> Dict[str, List[str]]:
    raw_path = str(getattr(handler, "path", "") or "")
    if "?" in raw_path:
        query = raw_path.split("?", 1)[1]
    elif "?" in str(path or ""):
        query = str(path).split("?", 1)[1]
    else:
        query = ""
    return parse_qs(query, keep_blank_values=True)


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
    try:
        low = name.lower()
        for key, value in headers.items():
            if str(key).lower() == low and value is not None:
                return str(value)
    except Exception:
        pass
    return default


def _load_message(sid: str, mid: int) -> Optional[Dict[str, Any]]:
    with history_db._connect() as conn:
        row = conn.execute(
            "SELECT id, session_id, role, quiz, quiz_answer, blocks, practice_states, sql_refs, code_reviews "
            "FROM messages WHERE id = %s AND session_id = %s AND role = 'assistant'",
            (mid, sid),
        ).fetchone()
    return dict(row) if row else None


def _block_at(row: Optional[Dict[str, Any]], bidx: int) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
    if bidx < 0 or bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
        return None
    return blocks[bidx]


def _validate_practice_ids(data: Dict[str, Any]) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[str]]:
    sid = str(data.get("session_id") or "").strip()
    if not sid or not _SID_RE.fullmatch(sid):
        return None, None, None, "invalid session_id"
    mid = data.get("message_id")
    bidx = data.get("block_index")
    if isinstance(mid, bool) or not isinstance(mid, int) or mid <= 0:
        return None, None, None, "message_id must be a positive integer"
    if isinstance(bidx, bool) or not isinstance(bidx, int) or bidx < 0 or bidx > 100:
        return None, None, None, "block_index must be a non-negative integer"
    return sid, mid, bidx, None


def _save_block_state(sid: str, mid: int, bidx: int, *, expected_type: str,
                      replace_state: Optional[Dict[str, Any]] = None,
                      step_update: Optional[Tuple[int, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Persist one block state under FOR UPDATE while preserving sibling state."""
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT id, blocks, practice_states FROM messages "
                "WHERE id = %s AND session_id = %s AND role = 'assistant' FOR UPDATE",
                (mid, sid),
            ).fetchone()
            if not row:
                return None
            blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
            if bidx < 0 or bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
                raise ValueError("practice block not found")
            btype = str(blocks[bidx].get("type") or "").strip().lower()
            if btype != expected_type:
                raise ValueError("block is not a %s block" % expected_type)
            ps = row.get("practice_states") if isinstance(row.get("practice_states"), dict) else {}
            ps = dict(ps)
            existing = ps.get(str(bidx))
            existing = dict(existing) if isinstance(existing, dict) else {}
            if step_update is not None:
                step_idx, step_state = step_update
                steps = existing.get("steps")
                steps = dict(steps) if isinstance(steps, dict) else {}
                prev = steps.get(str(step_idx))
                if not (isinstance(prev, dict) and prev.get("correct") is True):
                    steps[str(step_idx)] = dict(step_state)
                existing["steps"] = steps
                existing["type"] = "worked"
                new_state = existing
            else:
                new_state = dict(replace_state or {})
                if expected_type == "worked" and isinstance(existing.get("steps"), dict) and existing.get("steps"):
                    new_state["steps"] = dict(existing.get("steps"))
            ps[str(bidx)] = new_state
            conn.execute("UPDATE messages SET practice_states = %s WHERE id = %s",
                         (history_db._jsonb(ps), mid))
    return {"state": new_state, "practice_states": ps}


def _practice_payload(mid: int, bidx: int, btype: str, grade: Dict[str, Any],
                      state: Dict[str, Any], explanation: str) -> Dict[str, Any]:
    return {"ok": True, "message_id": mid, "block_index": bidx, "block_type": btype,
            "result": grade, "state": state, "saved": True, "explanation": explanation}


def _handle_practice_post(handler: Any, data: Dict[str, Any]) -> bool:
    has_step = "step_index" in data
    sid, mid, bidx, id_err = _validate_practice_ids(data)
    if id_err is not None:
        if has_step:
            handler._send(400, {"ok": False, "error": id_err})
            return True
        return False
    assert sid is not None and mid is not None and bidx is not None
    try:
        row = _load_message(sid, mid)
    except Exception as exc:
        if has_step:
            print("[db] practice block load failed: %r" % (exc,), flush=True)
            handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
            return True
        return False
    block = _block_at(row, bidx)
    if block is None:
        if has_step:
            handler._send(404, {"ok": False, "error": "practice block not found"})
            return True
        return False
    btype = str(block.get("type") or "").strip().lower()
    ps = row.get("practice_states") if isinstance(row, dict) and isinstance(row.get("practice_states"), dict) else {}
    existing_state = ps.get(str(bidx)) if isinstance(ps.get(str(bidx)), dict) else {}

    if has_step:
        if btype != "worked":
            handler._send(400, {"ok": False, "error": "step checks are only available for worked solutions"})
            return True
        step_index = data.get("step_index")
        if isinstance(step_index, bool) or not isinstance(step_index, int):
            handler._send(400, {"ok": False, "error": "step_index must be a non-negative integer"})
            return True
        response = data.get("response")
        if response is None:
            handler._send(400, {"ok": False, "error": "response is required"})
            return True
        if isinstance(response, bool) or not isinstance(response, (str, int, float)):
            handler._send(400, {"ok": False, "error": "response must be a string"})
            return True
        steps_saved = existing_state.get("steps") if isinstance(existing_state.get("steps"), dict) else {}
        locked = steps_saved.get(str(step_index)) if isinstance(steps_saved, dict) else None
        if isinstance(locked, dict) and locked.get("correct") is True:
            grade = {"correct": True, "reason": "Correct.", "step_index": step_index,
                     "matched": str(locked.get("matched") or "")}
            handler._send(200, _practice_payload(mid, bidx, "worked", grade, existing_state, ""))
            return True
        try:
            grade = practice_blocks.grade_step(block, step_index, response)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": str(exc)[:220]})
            return True
        step_state = practice_blocks.public_step_progress(block, step_index, response, grade)
        try:
            saved = _save_block_state(sid, mid, bidx, expected_type="worked", step_update=(step_index, step_state))
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[db] practice step save failed: %r" % (exc,), flush=True)
            handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
            return True
        if saved is None:
            handler._send(404, {"ok": False, "error": "message not found"})
            return True
        handler._send(200, _practice_payload(mid, bidx, "worked", grade, saved["state"], ""))
        return True

    if btype == "sql":
        response = data.get("response")
        if response is None:
            handler._send(400, {"ok": False, "error": "response is required"})
            return True
        if not isinstance(response, str):
            handler._send(400, {"ok": False, "error": "response must be a string"})
            return True
        refs = row.get("sql_refs") if isinstance(row, dict) and isinstance(row.get("sql_refs"), dict) else {}
        ref = refs.get(str(bidx)) if isinstance(refs.get(str(bidx)), dict) else None
        if ref is None:
            handler._send(400, {"ok": False, "error": "SQL block reference is missing"})
            return True
        grade = practice_blocks.grade_sql(block, response, ref)
        state = practice_blocks.public_progress(block, {**grade, "raw_input": response})
        state["response"] = response[:4000]
        try:
            saved = _save_block_state(sid, mid, bidx, expected_type="sql", replace_state=state)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[db] SQL practice save failed: %r" % (exc,), flush=True)
            handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
            return True
        if saved is None:
            handler._send(404, {"ok": False, "error": "message not found"})
            return True
        result = {
            "correct": bool(grade.get("correct")),
            "reason": grade.get("reason") or "",
            "columns": grade.get("columns") or [],
            "rows": grade.get("rows") or [],
            "truncated": bool(grade.get("truncated")),
            "matched": grade.get("matched") or "",
        }
        explanation = str(block.get("explanation") or "") if result["correct"] else ""
        handler._send(200, _practice_payload(mid, bidx, "sql", result, saved["state"], explanation))
        return True

    # Preserve saved worked steps when the final answer is checked through the
    # existing practice flow.
    if btype == "worked" and isinstance(existing_state.get("steps"), dict) and existing_state.get("steps"):
        response = data.get("response")
        if response is None:
            handler._send(400, {"ok": False, "error": "response is required"})
            return True
        if not isinstance(response, (str, list)):
            handler._send(400, {"ok": False, "error": "response must be a string or list of strings"})
            return True
        grade = practice_blocks.grade_block(block, response)
        state = practice_blocks.public_progress(block, grade)
        try:
            saved = _save_block_state(sid, mid, bidx, expected_type="worked", replace_state=state)
        except ValueError as exc:
            handler._send(400, {"ok": False, "error": str(exc)[:220]})
            return True
        except Exception as exc:
            print("[db] practice block save failed: %r" % (exc,), flush=True)
            handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
            return True
        if saved is None:
            handler._send(404, {"ok": False, "error": "message not found"})
            return True
        result = {"correct": bool(grade.get("correct")), "reason": grade.get("reason") or ""}
        for key in ("score", "total", "items", "normalized_input", "matched", "unit_note", "value", "unit"):
            if key in grade:
                result[key] = grade[key]
        explanation = str(block.get("explanation") or "") if grade.get("correct") else ""
        handler._send(200, _practice_payload(mid, bidx, "worked", result, saved["state"], explanation))
        return True
    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    path_only = str(path or "").split("?", 1)[0]
    if path_only != "/api/practice_block":
        return False
    if not isinstance(data, dict):
        return False
    return _handle_practice_post(handler, data)


def _import_cards(cards: List[Dict[str, Any]], mode: str, topic_query: str, deck: str) -> Dict[str, Any]:
    bank_added = bank_duplicates = review_added = review_duplicates = 0
    cards_added = cards_duplicates = 0
    previews: List[Dict[str, Any]] = []
    with history_db._connect() as conn:
        with conn.transaction():
            for card in cards:
                front = str(card.get("front") or "").strip()
                back = str(card.get("back") or "").strip()
                if not front or not back:
                    continue
                tags = [str(t) for t in (card.get("tags") or []) if str(t).strip()][:anki_import.MAX_TAGS]
                topic_raw = topic_query or str(card.get("topic") or "") or deck or "General"
                topic = anki_import.clean_plain(topic_raw, 100) or "General"
                if len(previews) < 5:
                    previews.append({"front": front[:160], "back": back[:220], "tags": tags[:6], "topic": topic})
                digest = hashlib.sha256((front + "\x1f" + back).encode("utf-8")).hexdigest()
                item_key = "imp:" + digest
                card_touched = False
                card_was_duplicate = False
                if mode in ("both", "bank"):
                    fp = history_db._bank_fingerprint(front, None)
                    exists = conn.execute("SELECT 1 FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
                    if exists:
                        bank_duplicates += 1
                        card_was_duplicate = True
                    else:
                        bank_tags = (tags[:10] + ["anki"])[:12]
                        history_db._bank_upsert(
                            conn, kind="flashcard", topic=topic, prompt=front, answer_text=back,
                            source="anki", tags=bank_tags,
                        )
                        bank_added += 1
                        card_touched = True
                if mode in ("both", "review"):
                    payload = {"source": "anki", "tags": tags, "deck": str(deck or "")[:80]}
                    row = conn.execute(
                        "INSERT INTO review_items (item_key, kind, topic, prompt, answer_text, fingerprint, payload) "
                        "VALUES (%s, 'flashcard', %s, %s, %s, %s, %s) "
                        "ON CONFLICT (item_key) DO NOTHING RETURNING id",
                        (item_key, topic, front[:1000], back[:4000], digest, history_db._jsonb(payload)),
                    ).fetchone()
                    if row:
                        review_added += 1
                        card_touched = True
                    else:
                        review_duplicates += 1
                        card_was_duplicate = True
                if card_touched:
                    cards_added += 1
                elif card_was_duplicate:
                    cards_duplicates += 1
    return {
        "mode": mode,
        "parsed": len(cards),
        "bank_added": bank_added,
        "bank_duplicates": bank_duplicates,
        "review_added": review_added,
        "review_duplicates": review_duplicates,
        "added": cards_added,
        "duplicates": cards_duplicates,
        "rows_added": bank_added + review_added,
        "rows_duplicates": bank_duplicates + review_duplicates,
        "cards_added": cards_added,
        "cards_duplicates": cards_duplicates,
        "total": len(cards),
        "counts": {
            "bank_added": bank_added, "bank_duplicates": bank_duplicates,
            "review_added": review_added, "review_duplicates": review_duplicates,
        },
        "previews": previews,
        "deck": deck,
        "topic": topic_query or deck,
    }


def handle_post_raw(handler: Any, path: str) -> bool:
    path_only = str(path or "").split("?", 1)[0]
    if path_only != "/api/import/anki":
        return False
    length_raw = _header(handler, "Content-Length", "0") or "0"
    try:
        length = int(length_raw)
    except (TypeError, ValueError):
        handler._send(400, {"ok": False, "error": "invalid Content-Length"})
        return True
    if length < 0:
        handler._send(400, {"ok": False, "error": "invalid Content-Length"})
        return True
    if length > MAX_ANKI_BYTES:
        try:
            handler.close_connection = True
        except Exception:
            pass
        handler._send(413, {"ok": False, "error": "That file is too large. The import limit is 20 MB.", "error_code": "too_large"})
        return True
    if length == 0:
        handler._send(400, {"ok": False, "error": "missing file data"})
        return True
    rfile = getattr(handler, "rfile", None)
    if rfile is None:
        handler._send(400, {"ok": False, "error": "missing file data"})
        return True
    try:
        raw = rfile.read(length)
    except Exception:
        handler._send(400, {"ok": False, "error": "Could not read the uploaded file"})
        return True
    if not isinstance(raw, (bytes, bytearray)):
        handler._send(400, {"ok": False, "error": "Could not read the uploaded file"})
        return True
    raw = bytes(raw)
    if len(raw) > MAX_ANKI_BYTES:
        handler._send(413, {"ok": False, "error": "That file is too large. The import limit is 20 MB.", "error_code": "too_large"})
        return True
    if not raw:
        handler._send(400, {"ok": False, "error": "missing file data"})
        return True
    q = _query(handler, path)
    raw_name = unquote(str((q.get("filename") or ["import"])[0] or "import"))
    filename = re.sub(r"[\x00-\x1f\x7f]+", "", raw_name.replace("\\", "/").rsplit("/", 1)[-1]).strip()[:200] or "import"
    mode = str((q.get("mode") or ["both"])[0] or "both").strip().lower()
    if mode not in ("both", "bank", "review"):
        handler._send(400, {"ok": False, "error": "mode must be both, bank or review"})
        return True
    topic_query = anki_import.clean_plain((q.get("topic") or [""])[0], 100)
    is_zip = raw[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08") or filename.lower().endswith(".apkg")
    if is_zip:
        parsed = anki_import.parse_apkg(raw, filename=filename)
    else:
        parsed = anki_import.parse_tsv(raw)
    if not parsed.get("ok"):
        handler._send(400, {"ok": False, "error": parsed.get("error") or "Could not import that file.",
                            "skipped": int(parsed.get("skipped") or 0), "deck": parsed.get("deck") or ""})
        return True
    cards = parsed.get("cards") if isinstance(parsed.get("cards"), list) else []
    deck = str(parsed.get("deck") or "")
    try:
        result = _import_cards(cards, mode, topic_query, deck)
    except Exception as exc:
        print("[import] anki save failed: %r" % (exc,), flush=True)
        handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
        return True
    body = {"ok": True, "skipped": int(parsed.get("skipped") or 0), "filename": filename}
    body.update(result)
    handler._send(200, body)
    return True


def handle_get(handler: Any, path: str) -> bool:
    path_only = str(path or "").split("?", 1)[0]
    if path_only != "/api/library/block":
        return False
    q = _query(handler, path)
    raw_id = str((q.get("id") or [""])[0] or "").strip()
    match = _ID_RE.fullmatch(raw_id)
    if not match:
        handler._send(400, {"ok": False, "error": "id must look like <message_id>-b<block_index> or <message_id>-q"})
        return True
    mid = int(match.group(1))
    suffix = match.group(2)
    if mid <= 0:
        handler._send(400, {"ok": False, "error": "invalid message id"})
        return True
    bidx = int(match.group(3)) if suffix.startswith("b") else None
    if bidx is not None and (bidx < 0 or bidx > 100):
        handler._send(400, {"ok": False, "error": "block index is out of range"})
        return True
    try:
        with history_db._connect() as conn:
            row = conn.execute(
                "SELECT id, session_id, role, quiz, quiz_answer, blocks, practice_states, code_reviews "
                "FROM messages WHERE id = %s AND role = 'assistant'",
                (mid,),
            ).fetchone()
    except Exception as exc:
        print("[db] library block load failed: %r" % (exc,), flush=True)
        handler._send(503, {"ok": False, "error": "History database unavailable: " + str(exc)[:220]})
        return True
    if not row:
        handler._send(404, {"ok": False, "error": "message not found"})
        return True
    sid = str(row.get("session_id") or "")
    ps = row.get("practice_states") if isinstance(row.get("practice_states"), dict) else {}
    try:
        cr = history_db.clean_code_reviews(row.get("code_reviews"))
    except Exception:
        cr = row.get("code_reviews") if isinstance(row.get("code_reviews"), dict) else {}
    if suffix == "q":
        raw_quiz = row.get("quiz")
        if not isinstance(raw_quiz, dict) or not raw_quiz:
            handler._send(404, {"ok": False, "error": "quiz not found"})
            return True
        try:
            quiz_pub, _error = learning_blocks.normalize_quiz(raw_quiz)
        except Exception:
            quiz_pub = None
        if quiz_pub is None:
            quiz_pub = copy.deepcopy(raw_quiz)
        handler._send(200, {
            "ok": True, "id": raw_id, "type": "quiz", "block_index": None,
            "message_id": mid, "session_id": sid, "block": None, "quiz": quiz_pub,
            "quiz_answer": row.get("quiz_answer"),
            "state": None, "practice_state": None, "practice_states": ps,
            "code_review": None, "code_reviews": cr,
        })
        return True
    blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
    assert bidx is not None
    if bidx >= len(blocks) or not isinstance(blocks[bidx], dict):
        handler._send(404, {"ok": False, "error": "block not found"})
        return True
    block = copy.deepcopy(blocks[bidx])
    block.pop("reference_sql", None)
    block.pop("max_rows", None)
    btype = str(block.get("type") or "").strip().lower()
    saved_state = ps.get(str(bidx)) if isinstance(ps, dict) else None
    saved_cr = cr.get(str(bidx)) if isinstance(cr, dict) else None
    if btype == "codereview":
        import code_verify
        block = code_verify.project_block(block, saved_cr)
    handler._send(200, {
        "ok": True, "id": raw_id, "type": btype, "block_index": bidx,
        "message_id": mid, "session_id": sid, "block": block,
        "state": saved_state, "practice_state": saved_state, "practice_states": ps,
        "code_review": saved_cr, "code_reviews": cr,
    })
    return True
