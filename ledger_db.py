#!/usr/bin/env python3
"""Learning Ledger v19-v21 helpers: seeding, grading attempts, forecast, insights,
exam-miss review and oral recall persistence. Uses history_db connections so the
active tenant schema and schema migrations stay authoritative.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import history_db
import learning_blocks
import number_memory
import oral_recall
import practice_blocks
import remediation
import retention
import review_scheduler

ALLOWED_KINDS = ("quiz", "flashcard", "cloze", "shortanswer", "worked", "codereview", "oral", "mnemonic")
OP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,96}$")
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_BLANK_RE = re.compile(r"\{\{([^{}]+)\}\}")
_PRIVATE_PAYLOAD_KEYS = frozenset({
    "accepted", "answers", "answer", "numeric", "line", "line_end", "fix",
    "explanation", "hint", "keywords", "bug_line", "correct_answer",
    "expected", "slot", "slot_digits", "chunk_digits",
})


class LedgerConflict(Exception):
    """Request conflicts with current state (for example an active exam)."""


# ---------------------------------------------------------------------------
# Small validation / serialization helpers
# ---------------------------------------------------------------------------
def _utc_now(now: Optional[datetime] = None) -> datetime:
    return history_db._utc_now(now)


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _clean_text(value: Any, limit: int = 1000) -> str:
    s = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _validate_id(value: Any, label: str = "item_id") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("%s must be a positive integer" % label)
    return value


def _validate_op_id(op_id: Any) -> Optional[str]:
    if op_id is None:
        return None
    if not isinstance(op_id, str) or not OP_ID_RE.fullmatch(op_id):
        raise ValueError("op_id must match ^[A-Za-z0-9_-]{8,96}$")
    return op_id


def _validate_confidence(confidence: Any) -> Optional[str]:
    if confidence is None:
        return None
    if isinstance(confidence, str) and not confidence.strip():
        return None
    conf = remediation.clean_confidence(confidence)
    if conf is None:
        raise ValueError("confidence must be sure, unsure or guess")
    return conf


def _validate_hints(hints_used: Any) -> int:
    try:
        n = int(0 if hints_used is None else hints_used)
    except (TypeError, ValueError):
        raise ValueError("hints_used must be an integer")
    if isinstance(hints_used, bool) or n < 0 or n > remediation.HINT_RUNGS:
        raise ValueError("hints_used must be an integer from 0 to %d" % remediation.HINT_RUNGS)
    return n


def _elapsed_ms(value: Any) -> int:
    return history_db._clean_elapsed_ms(value)


def _content_fingerprint(prefix: str, value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prefix + "|" + raw).encode("utf-8")).hexdigest()


def _default_card_type(kind: Any) -> str:
    kind = str(kind or "").strip().lower()
    return {
        "quiz": "choice",
        "flashcard": "basic",
        "cloze": "cloze",
        "shortanswer": "shortanswer",
        "worked": "worked",
        "codereview": "bug",
        "oral": "say_back",
        "mnemonic": "mnemonic",
    }.get(kind, "choice")


# ---------------------------------------------------------------------------
# Public payloads (never leak accepted answers, cloze variants, bug lines)
# ---------------------------------------------------------------------------
def _cloze_display_segments(text: Any) -> List[Dict[str, str]]:
    raw = str(text or "")
    segments: List[Dict[str, str]] = []
    last = 0
    for m in _BLANK_RE.finditer(raw):
        if m.start() > last:
            segments.append({"type": "text", "text": raw[last:m.start()]})
        segments.append({"type": "blank"})
        last = m.end()
    if last < len(raw):
        segments.append({"type": "text", "text": raw[last:]})
    return segments


def _cloze_masked_text(text: Any) -> str:
    return _clean_text(_BLANK_RE.sub("____", str(text or "")), 600)


def _cloze_payload(block: Mapping[str, Any]) -> Dict[str, Any]:
    items = []
    for raw in (block.get("items") if isinstance(block.get("items"), list) else [])[:6]:
        if not isinstance(raw, Mapping):
            continue
        segments = _cloze_display_segments(raw.get("text"))
        blanks = sum(1 for seg in segments if seg.get("type") == "blank")
        items.append({"segments": segments, "blank_count": blanks})
    out: Dict[str, Any] = {"items": items}
    if block.get("title"):
        out["title"] = _clean_text(block.get("title"), 120)
    return out


def _shortanswer_payload(block: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"prompt": _clean_text(block.get("prompt"), 1000)}
    if block.get("title"):
        out["title"] = _clean_text(block.get("title"), 120)
    if block.get("case_sensitive") is True:
        out["case_sensitive"] = True
    return out


def _worked_payload(block: Mapping[str, Any]) -> Dict[str, Any]:
    steps = []
    for step in (block.get("steps") if isinstance(block.get("steps"), list) else [])[:8]:
        if not isinstance(step, Mapping):
            continue
        entry = {"title": _clean_text(step.get("title"), 160)}
        if step.get("detail"):
            entry["detail"] = _clean_text(step.get("detail"), 500)
        if step.get("expr"):
            entry["expr"] = _clean_text(step.get("expr"), 300)
        steps.append(entry)
    out: Dict[str, Any] = {"problem": _clean_text(block.get("problem"), 1000), "steps": steps}
    if block.get("title"):
        out["title"] = _clean_text(block.get("title"), 120)
    return out


def _codereview_payload(block: Mapping[str, Any]) -> Dict[str, Any]:
    code = str(block.get("code") or "")
    out: Dict[str, Any] = {
        "prompt": _clean_text(block.get("prompt"), 1000),
        "code": code[:4000],
        "line_count": len(code.split("\n")) if code else 0,
    }
    for key in ("title", "language"):
        if block.get(key):
            out[key] = _clean_text(block.get(key), 120 if key == "title" else 40)
    out["task"] = "fix" if block.get("task") == "fix" else "check"
    return out


def _strip_private_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _strip_private_payload(v) for k, v in value.items() if str(k) not in _PRIVATE_PAYLOAD_KEYS}
    if isinstance(value, list):
        return [_strip_private_payload(v) for v in value]
    return value


def public_payload(row_or_kind: Any, payload: Any = None) -> Dict[str, Any]:
    """Return the public card payload for a review item or raw kind/payload pair."""
    if isinstance(row_or_kind, Mapping) and payload is None:
        kind = str(row_or_kind.get("kind") or "").strip().lower()
        raw = row_or_kind.get("payload")
        prompt = str(row_or_kind.get("prompt") or "")
    else:
        kind = str(row_or_kind or "").strip().lower()
        raw = payload
        prompt = ""
    if not isinstance(raw, dict):
        raw = {}
    if kind in ("quiz", "flashcard"):
        return {}
    if kind == "oral":
        labels = []
        rubric = raw.get("rubric") if isinstance(raw.get("rubric"), list) else []
        for idx, point in enumerate(rubric):
            if isinstance(point, Mapping):
                labels.append({
                    "id": str(point.get("id") or ("p%d" % (idx + 1))),
                    "label": _clean_text(point.get("label") or point.get("id") or "Point", 140),
                })
            elif isinstance(point, str):
                labels.append({"id": "p%d" % (idx + 1), "label": _clean_text(point, 140)})
        return {
            "source_item_id": raw.get("source_item_id"),
            "prompt": _clean_text(raw.get("prompt") or prompt, 1000),
            "rubric": labels,
        }
    if kind == "mnemonic":
        mode = str(raw.get("mode") or "").strip().lower()
        out: Dict[str, Any] = {"mode": mode}
        if raw.get("set_id") is not None:
            out["set_id"] = raw.get("set_id")
        if raw.get("story_id") is not None:
            out["story_id"] = raw.get("story_id")
        if mode == "peg_to_digit":
            out["character"] = _clean_text(raw.get("character"), 80)
            out["action"] = _clean_text(raw.get("action"), 160)
            out["initials"] = _clean_text(raw.get("initials"), 12)
        elif mode == "scene_to_digits":
            pegs = []
            for p in (raw.get("pairs") if isinstance(raw.get("pairs"), list) else [])[:4]:
                if isinstance(p, Mapping):
                    pegs.append({
                        "character": _clean_text(p.get("character"), 80),
                        "action": _clean_text(p.get("action"), 160),
                    })
            out["pegs"] = pegs
        return out
    out = _strip_private_payload(raw)
    return out if isinstance(out, dict) else {}


def _item_public(row: Mapping[str, Any]) -> Dict[str, Any]:
    pub = history_db._review_state_public(dict(row))
    pub["card_type"] = str(row.get("card_type") or _default_card_type(row.get("kind")))
    pub["payload"] = public_payload(row)
    pub["leech"] = bool(row.get("leech"))
    pub["relearn_step"] = int(row.get("relearn_step") or 0)
    pub["snoozed_until"] = history_db._iso(row.get("snoozed_until"))
    pub["prompt"] = str(row.get("prompt") or "")
    if str(row.get("kind") or "") == "quiz":
        opts = row.get("options") if isinstance(row.get("options"), list) else []
        pub["options"] = [str(o) for o in opts]
    elif str(row.get("kind") or "") == "flashcard":
        pub["answer_text"] = str(row.get("answer_text") or "")
    return pub


def _summary_conn(conn, when: datetime) -> Dict[str, Any]:
    item_rows = conn.execute(
        "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
        "last_result, last_reviewed_at FROM review_items"
    ).fetchall()
    attempt_rows = history_db._attempt_rows_minimal(conn)
    return history_db._summary_from_rows(item_rows, attempt_rows, when)


# ---------------------------------------------------------------------------
# Seeding and backfill
# ---------------------------------------------------------------------------
def _core_metadata(conn, where_sql: str = "", params: Sequence[Any] = ()) -> None:
    rows = conn.execute(
        "SELECT id, kind, prompt, options, fingerprint, card_type, payload FROM review_items "
        "WHERE kind IN ('quiz', 'flashcard')" + (" AND " + where_sql if where_sql else ""),
        tuple(params),
    ).fetchall()
    for row in rows:
        kind = row.get("kind")
        if kind == "quiz":
            fp = history_db._bank_fingerprint(row.get("prompt"), row.get("options"))
            card_type = "choice"
        else:
            fp = history_db._bank_fingerprint(row.get("prompt"), None)
            card_type = "basic"
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if row.get("fingerprint") == fp and row.get("card_type") == card_type and not payload:
            continue
        conn.execute(
            "UPDATE review_items SET fingerprint = %s, card_type = %s, payload = '{}'::jsonb WHERE id = %s",
            (fp, card_type, int(row["id"])),
        )


def _typed_upsert(conn, *, item_key: str, kind: str, source_session_id: Optional[str],
                  source_message_id: Optional[int], block_index: Optional[int], card_index: Optional[int],
                  topic: str, prompt: str, explanation: str, card_type: str,
                  payload: Dict[str, Any], fingerprint: str) -> None:
    conn.execute(
        "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, block_index, "
        "card_index, topic, prompt, answer_text, options, answer, explanation, card_type, payload, fingerprint) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '', NULL, NULL, %s, %s, %s, %s) "
        "ON CONFLICT (item_key) DO UPDATE SET "
        "source_session_id = COALESCE(review_items.source_session_id, EXCLUDED.source_session_id), "
        "source_message_id = COALESCE(review_items.source_message_id, EXCLUDED.source_message_id), "
        "block_index = COALESCE(review_items.block_index, EXCLUDED.block_index), "
        "card_index = COALESCE(review_items.card_index, EXCLUDED.card_index), "
        "topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, explanation = EXCLUDED.explanation, "
        "card_type = EXCLUDED.card_type, payload = EXCLUDED.payload, "
        "fingerprint = COALESCE(EXCLUDED.fingerprint, review_items.fingerprint), updated_at = now() "
        "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic "
        "OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
        "OR review_items.explanation IS DISTINCT FROM EXCLUDED.explanation "
        "OR review_items.card_type IS DISTINCT FROM EXCLUDED.card_type "
        "OR review_items.payload IS DISTINCT FROM EXCLUDED.payload "
        "OR review_items.fingerprint IS DISTINCT FROM COALESCE(EXCLUDED.fingerprint, review_items.fingerprint)",
        (item_key, kind, source_session_id, source_message_id, block_index, card_index, topic,
         prompt[:1200], explanation[:2000], card_type, history_db._jsonb(payload), fingerprint),
    )


def _seed_typed_and_code_conn(conn, message_id: int, session_id: str, blocks: Any,
                              code_reviews: Any, topic: Any) -> List[str]:
    """Seed cloze/shortanswer/worked blocks and wrong code reviews for one message."""
    mid = int(message_id)
    sid = str(session_id or "")
    clean_topic = history_db._review_topic(topic)
    states = history_db.clean_code_reviews(code_reviews)
    seeded_keys: List[str] = []
    if not isinstance(blocks, list):
        return seeded_keys
    for bidx, raw_block in enumerate(blocks[:history_db.MAX_STORED_BLOCKS]):
        if not isinstance(raw_block, dict):
            continue
        btype = str(raw_block.get("type") or "").strip().lower()
        if btype not in ("cloze", "shortanswer", "worked", "codereview"):
            continue
        block, _err = learning_blocks.normalize_study_block(raw_block)
        if block is None:
            continue
        if btype in ("cloze", "shortanswer", "worked"):
            if btype == "cloze":
                items = block.get("items") if isinstance(block.get("items"), list) else []
                first_text = ""
                if items and isinstance(items[0], dict):
                    first_text = str(items[0].get("text") or "")
                prompt = _clean_text(block.get("title") or _cloze_masked_text(first_text) or "Complete the cloze", 1000)
                payload = _cloze_payload(block)
            elif btype == "shortanswer":
                prompt = _clean_text(block.get("prompt"), 1000)
                payload = _shortanswer_payload(block)
            else:
                prompt = _clean_text(block.get("problem"), 1000)
                payload = _worked_payload(block)
            key = "p:%d:%d" % (mid, bidx)
            fp = _content_fingerprint("block:" + btype, block)
            _typed_upsert(conn, item_key=key, kind=btype, source_session_id=sid, source_message_id=mid,
                          block_index=bidx, card_index=None, topic=clean_topic, prompt=prompt,
                          explanation=_clean_text(block.get("explanation"), 2000), card_type=btype,
                          payload=payload, fingerprint=fp)
            seeded_keys.append(key)
        else:  # codereview
            state = states.get(str(bidx))
            if not state or state.get("status") != "wrong" or state.get("reported"):
                continue
            key = "cr:%d:%d" % (mid, bidx)
            fp = _content_fingerprint("codereview", block)
            prompt = _clean_text(block.get("title") or block.get("prompt") or "Check this code", 1000)
            _typed_upsert(conn, item_key=key, kind="codereview", source_session_id=sid, source_message_id=mid,
                          block_index=bidx, card_index=None, topic=clean_topic, prompt=prompt,
                          explanation=_clean_text(block.get("explanation"), 2000), card_type="bug",
                          payload=_codereview_payload(block), fingerprint=fp)
            seeded_keys.append(key)
    return seeded_keys


def _seed_message_conn(conn, mid: int, sid: str, quiz: Any, blocks: Any, code_reviews: Any,
                       topic: Any, *, include_core: bool = True) -> List[Dict[str, Any]]:
    if include_core:
        history_db._seed_message_review_items(conn, mid, sid, quiz, blocks, topic)
        _core_metadata(conn, "source_message_id = %s", (mid,))
    _seed_typed_and_code_conn(conn, mid, sid, blocks, code_reviews, topic)
    rows = conn.execute(
        "SELECT id, item_key, kind, card_type, payload FROM review_items WHERE source_message_id = %s "
        "ORDER BY id ASC", (mid,)
    ).fetchall()
    return [{
        "id": int(r["id"]),
        "item_key": r.get("item_key") or "",
        "kind": r.get("kind") or "",
        "card_type": r.get("card_type") or "",
        "payload": public_payload(r),
    } for r in rows]


def seed_for_message_conn(conn, message_id: Any) -> List[Dict[str, Any]]:
    """Connection-scoped seed helper for history_db save_turn / replace_edited_turn."""
    mid = _validate_id(message_id, "message_id")
    row = conn.execute(
        "SELECT m.id, m.session_id, m.role, m.quiz, m.blocks, m.code_reviews, "
        "COALESCE(NULLIF(btrim(s.title), ''), 'General') AS topic "
        "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
        "WHERE m.id = %s FOR UPDATE OF m",
        (mid,),
    ).fetchone()
    if not row or row.get("role") != "assistant":
        return []
    return _seed_message_conn(
        conn, mid, row.get("session_id") or "", row.get("quiz"), row.get("blocks"),
        row.get("code_reviews"), row.get("topic"), include_core=True,
    )


def seed_for_message(message_id: Any) -> List[Dict[str, Any]]:
    """Seed review items for one saved assistant message without resetting schedules."""
    mid = _validate_id(message_id, "message_id")
    with history_db._connect() as conn:
        with conn.transaction():
            return seed_for_message_conn(conn, mid)


def expected_review_item_keys(message_id: int, quiz: Any = None, blocks: Any = None,
                              code_reviews: Any = None) -> List[str]:
    """Item keys the v19 seeder materializes for one assistant message."""
    mid = int(message_id)
    keys: List[str] = []
    if isinstance(quiz, dict) and quiz:
        try:
            q, _err = learning_blocks.normalize_quiz(quiz)
        except Exception:
            q = None
        if q:
            keys.append("q:%d" % mid)
    states = history_db.clean_code_reviews(code_reviews) if code_reviews is not None else {}
    if isinstance(blocks, list):
        for bidx, raw in enumerate(blocks[:history_db.MAX_STORED_BLOCKS]):
            if not isinstance(raw, dict):
                continue
            btype = str(raw.get("type") or "").strip().lower()
            if btype == "flashcards":
                cards = raw.get("cards")
                if not isinstance(cards, list):
                    continue
                for cidx, card in enumerate(cards[:8]):
                    if isinstance(card, dict) and str(card.get("front") or "").strip() and str(card.get("back") or "").strip():
                        keys.append("f:%d:%d:%d" % (mid, bidx, cidx))
            elif btype in ("cloze", "shortanswer", "worked"):
                keys.append("p:%d:%d" % (mid, bidx))
            elif btype == "codereview":
                state = states.get(str(bidx))
                if state and state.get("status") == "wrong":
                    keys.append("cr:%d:%d" % (mid, bidx))
    return keys


def _ensure_ledger_backfill_conn(conn) -> bool:
    conn.execute(
        "INSERT INTO review_sync_state (id, backfilled_at) VALUES (1, now()) "
        "ON CONFLICT (id) DO NOTHING"
    )
    marker = conn.execute(
        "SELECT v19_backfilled_at FROM review_sync_state WHERE id = 1 FOR UPDATE"
    ).fetchone()
    if marker and marker.get("v19_backfilled_at") is not None:
        return False
    # Existing core seed keeps pre-v19 quiz/flashcard rows and their schedules intact.
    history_db._sync_review_items(conn)
    _core_metadata(conn)
    rows = conn.execute(
        "SELECT m.id, m.session_id, m.blocks, m.code_reviews, "
        "COALESCE(NULLIF(btrim(s.title), ''), 'General') AS topic "
        "FROM messages m JOIN chat_sessions s ON s.id = m.session_id "
        "WHERE m.role = 'assistant' AND ("
        "(CASE WHEN jsonb_typeof(m.blocks) = 'array' THEN jsonb_array_length(m.blocks) ELSE 0 END) > 0 "
        "OR (CASE WHEN jsonb_typeof(m.code_reviews) = 'object' THEN 1 ELSE 0 END) = 1) "
        "ORDER BY m.id ASC"
    ).fetchall()
    for row in rows:
        _seed_typed_and_code_conn(
            conn, int(row["id"]), row.get("session_id") or "", row.get("blocks"),
            row.get("code_reviews"), row.get("topic"),
        )
    conn.execute("UPDATE review_sync_state SET v19_backfilled_at = now() WHERE id = 1")
    return True


def ensure_ledger_backfill() -> bool:
    """Run the one-time idempotent v19 ledger backfill for the active tenant."""
    with history_db._connect() as conn:
        with conn.transaction():
            return _ensure_ledger_backfill_conn(conn)


def seed_quiz_pack_items_conn(conn, pack_id: Any) -> Dict[str, Any]:
    """Connection-scoped quiz pack seed helper for history_db.create_quiz_pack."""
    pid = _validate_id(pack_id, "pack_id")
    added = 0
    existing = 0
    rows = conn.execute(
        "SELECT b.* FROM question_bank b WHERE b.pack_id = %s OR EXISTS ("
        "SELECT 1 FROM quiz_pack_items i WHERE i.pack_id = %s AND i.bank_id = b.id) ORDER BY b.id ASC",
        (pid, pid),
    ).fetchall()
    for row in rows:
        kind = "flashcard" if str(row.get("kind") or "") == "flashcard" else "quiz"
        fp = str(row.get("fingerprint") or "").strip() or history_db._bank_fingerprint(
            row.get("prompt"), row.get("options")
        )
        key = "b:" + fp
        payload = {}
        answer_raw = row.get("answer")
        fmt = str(row.get("format") or "single_best")
        if kind == "quiz":
            if fmt != "single_best" or isinstance(answer_raw, bool) or not isinstance(answer_raw, (int, float)):
                existing += 1
                continue
            ans_val = int(answer_raw)
            if ans_val < 0 or ans_val > 3:
                existing += 1
                continue
        else:
            ans_val = None
        result = conn.execute(
            "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, answer_text, "
            "options, answer, explanation, card_type, payload, fingerprint) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (item_key) DO NOTHING RETURNING id",
            (key, kind, row.get("source_session_id"), _clean_text(row.get("topic") or "General", 120) or "General",
             _clean_text(row.get("prompt") or "", 1000), str(row.get("answer_text") or "")[:1000],
             history_db._jsonb(row.get("options")) if isinstance(row.get("options"), list) else None,
             ans_val,
             _clean_text(row.get("explanation") or "", 2000),
             "choice" if kind == "quiz" else "basic", history_db._jsonb(payload), fp),
        ).fetchone()
        if result:
            added += 1
        else:
            existing += 1
    return {"pack_id": pid, "added": added, "existing": existing, "total": added + existing}


def seed_quiz_pack_items(pack_id: Any) -> Dict[str, Any]:
    """Create ledger items for a quiz pack's question bank rows (idempotent)."""
    pid = _validate_id(pack_id, "pack_id")
    with history_db._connect() as conn:
        with conn.transaction():
            return seed_quiz_pack_items_conn(conn, pid)


# ---------------------------------------------------------------------------
# Attempt grading and scheduling
# ---------------------------------------------------------------------------
def _load_source_block(conn, item: Mapping[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    mid = item.get("source_message_id")
    bidx = item.get("block_index")
    if mid is None or bidx is None:
        return None, None
    try:
        mid_i = int(mid)
        bidx_i = int(bidx)
    except (TypeError, ValueError):
        return None, None
    row = conn.execute(
        "SELECT id, session_id, role, blocks, code_reviews, practice_states FROM messages WHERE id = %s",
        (mid_i,),
    ).fetchone()
    if not row:
        return None, None
    blocks = row.get("blocks") if isinstance(row.get("blocks"), list) else []
    if bidx_i < 0 or bidx_i >= len(blocks) or not isinstance(blocks[bidx_i], dict):
        return None, dict(row)
    block, _err = learning_blocks.normalize_study_block(blocks[bidx_i])
    return block, dict(row)


def _next_attempt_chain(
    conn,
    *,
    item_id: int,
    origin: str,
    is_correct: bool,
    grade: str,
    confidence: Optional[str],
    grader_type: str,
    rubric_hash: str,
    evidence_hash: str,
    when: datetime,
) -> Tuple[str, str]:
    """Compute (prev_hash, attempt_hash) linked to the latest chained review_attempts row."""
    import proof_crypto
    prev_row = conn.execute(
        "SELECT attempt_hash FROM review_attempts WHERE attempt_hash <> '' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    prev_hash = str((prev_row or {}).get("attempt_hash") or "")
    ah = proof_crypto.compute_attempt_hash(
        prev_hash,
        item_id=item_id,
        origin=origin,
        is_correct=is_correct,
        grade=grade,
        confidence=confidence,
        grader_type=grader_type,
        rubric_hash=rubric_hash,
        evidence_hash=evidence_hash,
        reviewed_at_iso=when.isoformat(),
    )
    return prev_hash, ah


def _update_fsrs_stability(conn, item_id: int, prev_stability: Any, grade: str, interval_days: Any) -> float:
    import proof_crypto
    next_s = proof_crypto.fsrs_next_stability(prev_stability, grade, float(interval_days or 1.0))
    conn.execute(
        "UPDATE review_items SET fsrs_stability = %s, last_retrievability = 1.0 WHERE id = %s",
        (next_s, int(item_id)),
    )
    return next_s


def _prepare_attempt(conn, item: Mapping[str, Any], response: Any) -> Dict[str, Any]:
    kind = str(item.get("kind") or "").strip().lower()
    if kind not in ALLOWED_KINDS:
        raise ValueError("unsupported review item kind")
    explanation = str(item.get("explanation") or "")
    out: Dict[str, Any] = {
        "kind": kind,
        "correct": False,
        "grade": "again",
        "score": 0.0,
        "detail": {},
        "explanation": explanation,
        "selected": None,
        "response_clean": response,
        "answer_idx": None,
        "extra": {},
    }
    if kind in ("quiz", "oral"):
        if isinstance(response, bool) or not isinstance(response, int) or response < 0 or response > 3:
            raise ValueError("response must be an integer from 0 to 3")
        if item.get("answer") is None:
            raise ValueError("item has no answer key")
        answer_idx = int(item["answer"])
        if answer_idx < 0 or answer_idx > 3:
            raise ValueError("item has no answer key")
        options = item.get("options") if isinstance(item.get("options"), list) else []
        correct = response == answer_idx
        grade = "good" if correct else "again"
        selected_text = str(options[response]) if 0 <= response < len(options) else ""
        correct_text = str(options[answer_idx]) if 0 <= answer_idx < len(options) else ""
        detail = {
            "kind": kind, "selected": response, "correct_answer": answer_idx,
            "selected_text": selected_text, "correct_text": correct_text,
            "reason": "Correct." if correct else "Not quite.",
        }
        out.update({
            "correct": correct, "grade": grade, "score": 1.0 if correct else 0.0,
            "detail": detail, "selected": response, "response_clean": response,
            "answer_idx": answer_idx,
            "extra": {"selected_text": selected_text, "correct_text": correct_text,
                      "correct_answer": answer_idx},
        })
        return out
    if kind == "flashcard":
        raise ValueError("use the review grade endpoint for flashcards")
    if kind == "mnemonic":
        if isinstance(response, bool) or not isinstance(response, str):
            raise ValueError("response must be a non-empty string")
        raw_payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        grade_res = number_memory.grade_mnemonic_response(raw_payload, response)
        correct = bool(grade_res.get("correct"))
        grade = "good" if correct else "again"
        explanation = str(item.get("explanation") or item.get("prompt") or explanation)
        detail = {
            "kind": "mnemonic", "mode": grade_res.get("mode"),
            "grade": _json_safe(grade_res), "reason": str(grade_res.get("reason") or ""),
            "expected": grade_res.get("expected"), "correct": correct,
            "score": 1.0 if correct else 0.0,
        }
        out.update({
            "correct": correct, "grade": grade, "score": 1.0 if correct else 0.0,
            "detail": detail, "explanation": explanation, "selected": None,
            "response_clean": response, "answer_idx": None,
            "extra": {"expected": grade_res.get("expected")},
        })
        return out
    if kind in ("cloze", "shortanswer", "worked"):
        block, _msg = _load_source_block(conn, item)
        if block is None:
            raise LookupError("practice block not found")
        if kind == "cloze":
            if not isinstance(response, list) or len(response) > 64:
                raise ValueError("response must be a list of blank answers")
            for entry in response:
                if isinstance(entry, str):
                    if len(entry) > 400:
                        raise ValueError("blank answer is too long")
                elif isinstance(entry, list):
                    if len(entry) > 16 or any(not isinstance(x, str) or len(x) > 400 for x in entry):
                        raise ValueError("response must be a list of blank answers")
                else:
                    raise ValueError("response must be a list of blank answers")
            grade_res = practice_blocks.grade_block(block, response)
            correct = bool(grade_res.get("correct"))
            total = int(grade_res.get("total") or 0)
            got = int(grade_res.get("score") or 0)
            score = (got / total) if total else 0.0
            grade = "good" if correct else ("hard" if got > 0 else "again")
        else:
            if not isinstance(response, str) or not response.strip() or len(response) > 4000:
                raise ValueError("response must be a non-empty string")
            grade_res = practice_blocks.grade_block(block, response)
            correct = bool(grade_res.get("correct"))
            score = 1.0 if correct else 0.0
            grade = "good" if correct else "again"
        explanation = str(block.get("explanation") or item.get("explanation") or explanation)
        detail = {"kind": kind, "grade": _json_safe(grade_res),
                  "reason": str(grade_res.get("reason") or ""),
                  "correct": correct, "score": round(score, 4)}
        out.update({
            "correct": correct, "grade": grade, "score": round(score, 4),
            "detail": detail, "explanation": explanation, "selected": None,
            "response_clean": response, "answer_idx": None, "extra": {},
        })
        return out
    # codereview
    block, msg = _load_source_block(conn, item)
    if block is None:
        raise LookupError("code review block not found")
    if not isinstance(response, dict):
        raise ValueError("response must be an object with marked, explanation and action")
    marked = response.get("marked", [])
    explanation_in = response.get("explanation", "")
    action = str(response.get("action") or "check").strip().lower()
    if marked is None:
        marked = []
    if not isinstance(marked, list):
        raise ValueError("marked must be an array of line numbers")
    if explanation_in is None:
        explanation_in = ""
    if not isinstance(explanation_in, str):
        raise ValueError("explanation must be text")
    if action not in ("check", "fix", "reveal"):
        raise ValueError("action must be check, fix or reveal")
    existing_states = history_db.clean_code_reviews(msg.get("code_reviews")) if msg else {}
    existing_state = existing_states.get(str(int(item.get("block_index") or 0))) or {}
    vc = response.get("verdict_choice")
    conf = response.get("confidence", "")
    state = learning_blocks.evaluate_code_review(
        block, prev=existing_state, action=action, verdict_choice=vc,
        marked=marked, explanation=explanation_in, confidence=conf if isinstance(conf, str) else "",
        fix_mode=response.get("fix_mode") or "",
        fix_choice=response.get("fix_choice"),
        fix_input=response.get("fix_input") or response.get("fix_edit") or "",
        fix_explanation=response.get("fix_explanation") or "",
    )
    if action == "fix":
        correct = bool(state.get("fix_ok") or state.get("fix_pass"))
    else:
        correct = state.get("status") == "solved"
    grade = "good" if correct else "again"
    detail = {"kind": "codereview", "state": _json_safe(state), "status": state.get("status"),
              "reason": state.get("reason"), "correct": correct, "score": 1.0 if correct else 0.0}
    out.update({
        "correct": correct, "grade": grade, "score": 1.0 if correct else 0.0,
        "detail": detail, "explanation": str(block.get("explanation") or explanation),
        "selected": None,
        "response_clean": {"marked": state.get("marked") or [],
                           "explanation": state.get("explanation") or "",
                           "verdict_choice": state.get("verdict_choice") or "",
                           "action": action},
        "answer_idx": None,
        "extra": {"code_state": state},
    })
    return out


def _update_question_stats(conn, fp: str, correct: bool, selected: Any, when: datetime) -> None:
    if not fp:
        return
    row = conn.execute(
        "SELECT id, wrong_counts FROM question_bank WHERE fingerprint = %s FOR UPDATE", (fp,)
    ).fetchone()
    if not row:
        return
    raw = row.get("wrong_counts") if isinstance(row.get("wrong_counts"), list) else [0, 0, 0, 0]
    counts = [int(x or 0) for x in raw[:4]]
    while len(counts) < 4:
        counts.append(0)
    if not correct and isinstance(selected, int) and not isinstance(selected, bool) and 0 <= selected <= 3:
        counts[selected] += 1
    conn.execute(
        "UPDATE question_bank SET attempts = attempts + 1, correct = correct + %s, wrong_counts = %s, "
        "last_attempted_at = %s, updated_at = now() WHERE id = %s",
        (1 if correct else 0, history_db._jsonb(counts), when, int(row["id"])),
    )


def record_quiz_stat_conn(conn, *, fingerprint: Optional[str] = None, prompt: Any = None,
                          options: Any = None, correct: bool, selected: Any = None,
                          when: Optional[datetime] = None) -> bool:
    """Connection-scoped question_bank stats update for one non-exam quiz attempt."""
    when = _utc_now(when)
    fp = str(fingerprint or "").strip()
    if not fp and prompt is not None:
        fp = history_db._bank_fingerprint(prompt, options)
    if not fp:
        return False
    row = conn.execute("SELECT id FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
    if not row:
        return False
    _update_question_stats(conn, fp, bool(correct), selected, when)
    return True


def record_exam_question_stat_conn(conn, exam_item: Mapping[str, Any], *, is_correct: bool,
                                   when: Optional[datetime] = None) -> bool:
    """Connection-scoped question_bank stats update for one answered exam item.

    Call once per answered item inside history_db._exam_finalize_conn. Unanswered
    items are skipped; exam-miss review attempts must not call this again.
    """
    if not isinstance(exam_item, Mapping) or exam_item.get("response") is None:
        return False
    selected = int(exam_item["response"])
    prompt = exam_item.get("prompt") or ""
    options = exam_item.get("options") if isinstance(exam_item.get("options"), list) else []
    fp = history_db._bank_fingerprint(prompt, options)
    bank = None
    if exam_item.get("bank_id") is not None:
        bank = conn.execute("SELECT * FROM question_bank WHERE id = %s", (int(exam_item["bank_id"]),)).fetchone()
    if bank is None:
        bank = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
    if bank is None:
        history_db._bank_upsert(
            conn, kind="quiz", topic=exam_item.get("topic") or "General", prompt=prompt,
            options=options, answer=exam_item.get("answer"),
            explanation=exam_item.get("explanation") or "", source="exam", tags=["exam"],
        )
        bank = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
    if bank is None:
        return False
    fp_final = str(bank.get("fingerprint") or fp)
    _update_question_stats(conn, fp_final, bool(is_correct), selected, _utc_now(when))
    return True


def _get_client_op(conn, op_id: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT response FROM client_ops WHERE op_id = %s", (op_id,)).fetchone()
    if not row:
        return None
    saved = row.get("response")
    if not isinstance(saved, dict):
        return None
    out = dict(saved)
    out["duplicate"] = True
    out["ok"] = True
    return out


def _store_client_op(conn, op_id: str, kind: str, response: Mapping[str, Any], when: datetime) -> None:
    conn.execute(
        "INSERT INTO client_ops (op_id, kind, response, created_at) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (op_id) DO NOTHING",
        (op_id, kind[:40], history_db._jsonb(_json_safe(dict(response))), when),
    )


def attempt(item_id: Any, response: Any, confidence: Any = None, hints_used: Any = 0,
            elapsed_ms: Any = 0, op_id: Any = None, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Grade and schedule one review attempt in a single tenant transaction."""
    iid = _validate_id(item_id, "item_id")
    op = _validate_op_id(op_id)
    conf = _validate_confidence(confidence)
    hints_n = _validate_hints(hints_used)
    ms = _elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            if op:
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("review_op:" + op,))
                dup = _get_client_op(conn, op)
                if dup is not None:
                    return dup
            pre = conn.execute(
                "SELECT kind, source_message_id FROM review_items WHERE id = %s", (iid,)
            ).fetchone()
            # Attempts update messages (code_reviews or quiz_answer) after claiming the
            # review item. Take the source message row first, matching the
            # seed_for_message_conn order (messages -> review_items), to prevent
            # messages<->review_items lock-inversion deadlocks.
            if pre and pre.get("source_message_id") is not None:
                try:
                    cmid = int(pre.get("source_message_id"))
                except (TypeError, ValueError):
                    cmid = 0
                if cmid > 0:
                    conn.execute("SELECT id FROM messages WHERE id = %s FOR UPDATE", (cmid,))
            item = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (iid,)).fetchone()
            if not item:
                return None
            prepared = _prepare_attempt(conn, item, response)
            kind = prepared["kind"]
            grade = prepared["grade"]
            correct = bool(prepared["correct"])
            state_in = {
                "interval_days": item.get("interval_days"), "ease": item.get("ease"),
                "reps": item.get("reps"), "lapses": item.get("lapses"), "streak": item.get("streak"),
                "leech": item.get("leech"), "relearn_step": item.get("relearn_step"),
            }
            scheduled = review_scheduler.schedule(state_in, grade, now=when,
                                                   deadline_at=history_db._nearest_exam_deadline_at(conn, when))
            rescued = review_scheduler.apply_rescue(state_in, scheduled, grade, now=when)
            new_payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            new_payload = dict(new_payload)
            if prepared["extra"].get("code_state"):
                st = prepared["extra"]["code_state"]
                new_payload["last_status"] = st.get("status")
                new_payload["last_reason"] = st.get("reason")
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, last_confidence = %s, "
                "leech = %s, relearn_step = %s, payload = %s, updated_at = now() WHERE id = %s RETURNING *",
                (rescued["due_at"], rescued["interval_days"], rescued["ease"], rescued["reps"],
                 rescued["lapses"], rescued["streak"], rescued["last_grade"], 1 if correct else 0,
                 rescued["last_reviewed_at"], conf, bool(rescued.get("leech")),
                 int(rescued.get("relearn_step") or 0), history_db._jsonb(new_payload), iid),
            ).fetchone()
            detail = dict(prepared["detail"])
            detail.setdefault("score", prepared["score"])
            detail.setdefault("grade", grade)
            import proof_crypto as _pc
            grader_type = "deterministic"
            origin_tag = "ledger:" + str(kind)
            rubric_h = _pc.sha256_hex(item.get("payload") or item.get("prompt") or "")[:32]
            evidence_h = _pc.sha256_hex(_json_safe(prepared["response_clean"]))[:32]
            prev_h, att_h = _next_attempt_chain(
                conn, item_id=iid, origin=origin_tag, is_correct=bool(correct), grade=grade,
                confidence=conf, grader_type=grader_type, rubric_hash=rubric_h,
                evidence_hash=evidence_h, when=when,
            )
            _update_fsrs_stability(conn, iid, item.get("fsrs_stability"), grade, rescued.get("interval_days"))
            attempt_row = conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, "
                "elapsed_ms, reviewed_at, confidence, hints_used, response, detail, op_id, "
                "origin, grader_type, rubric_hash, evidence_hash, prev_hash, attempt_hash) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (iid, kind, item.get("source_session_id"), prepared["selected"], bool(correct), grade,
                 ms, when, conf, hints_n, history_db._jsonb(_json_safe(prepared["response_clean"])),
                 history_db._jsonb(_json_safe(detail)), op,
                 origin_tag, grader_type, rubric_h, evidence_h, prev_h, att_h),
            ).fetchone()
            if kind == "quiz":
                item_key = str(item.get("item_key") or "")
                if item_key.startswith("q:"):
                    try:
                        q_mid = int(item_key[2:])
                    except (TypeError, ValueError):
                        q_mid = 0
                    if q_mid > 0:
                        conn.execute(
                            "UPDATE messages SET quiz_answer = COALESCE(quiz_answer, %s), "
                            "quiz_answered_at = COALESCE(quiz_answered_at, %s) WHERE id = %s AND quiz IS NOT NULL",
                            (prepared["selected"], when, q_mid),
                        )
                fp = str(item.get("fingerprint") or "").strip()
                if not fp:
                    fp = history_db._bank_fingerprint(item.get("prompt"), item.get("options"))
                _update_question_stats(conn, fp, correct, prepared["selected"], when)
            elif kind == "codereview" and prepared["extra"].get("code_state") is not None:
                mid = item.get("source_message_id")
                bidx = item.get("block_index")
                if mid is not None and bidx is not None:
                    msg = conn.execute("SELECT code_reviews FROM messages WHERE id = %s FOR UPDATE", (int(mid),)).fetchone()
                    if msg:
                        states = history_db.clean_code_reviews(msg.get("code_reviews"))
                        states[str(int(bidx))] = prepared["extra"]["code_state"]
                        conn.execute("UPDATE messages SET code_reviews = %s WHERE id = %s",
                                     (history_db._jsonb(states), int(mid)))
            summary = _summary_conn(conn, when)
            result: Dict[str, Any] = {
                "ok": True,
                "item_id": iid,
                "attempt_id": int(attempt_row["id"]) if attempt_row else None,
                "kind": kind,
                "correct": bool(correct),
                "grade": grade,
                "score": round(float(prepared["score"]), 4),
                "detail": _json_safe(detail),
                "explanation": str(prepared["explanation"] or ""),
                "sure_but_wrong": bool(conf == "sure" and not correct),
                "show_remediation": bool(not correct),
                "confidence": conf,
                "hints_used": hints_n,
                "selected": prepared["selected"],
                "response": _json_safe(prepared["response_clean"]),
                "item": _item_public(updated),
                "summary": summary,
                "summary_counts": summary,
                "duplicate": False,
            }
            result.update(prepared["extra"])
            if op:
                _store_client_op(conn, op, "review_attempt", result, when)
            return result


# ---------------------------------------------------------------------------
# Forecast, calibration and insights
# ---------------------------------------------------------------------------
def forecast(days: Any = 14, now: Optional[datetime] = None) -> Dict[str, Any]:
    if isinstance(days, bool):
        raise ValueError("days must be an integer from 1 to 60")
    try:
        days_i = int(days if days is not None else 14)
    except (TypeError, ValueError):
        raise ValueError("days must be an integer from 1 to 60")
    if days_i < 1 or days_i > 60:
        raise ValueError("days must be an integer from 1 to 60")
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_ledger_backfill_conn(conn)
            rows = conn.execute(
                "SELECT id, kind, due_at, interval_days, reps, lapses, last_reviewed_at, leech, relearn_step "
                "FROM review_items"
            ).fetchall()
    return retention.build_forecast(rows, days=days_i, now=when)


_CONF_PROBS = {"sure": 0.90, "unsure": 0.55, "guess": 0.25}


def _calibration_conn(conn) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT confidence, is_correct, count(*) AS n FROM review_attempts "
        "WHERE confidence IN ('sure', 'unsure', 'guess') "
        "AND COALESCE(detail->>'origin', '') <> 'known' "
        "AND COALESCE(detail->>'grader_type', '') <> 'self_report' "
        "GROUP BY confidence, is_correct"
    ).fetchall()
    buckets = {
        "sure": {"attempts": 0, "correct": 0, "accuracy": None},
        "unsure": {"attempts": 0, "correct": 0, "accuracy": None},
        "guess": {"attempts": 0, "correct": 0, "accuracy": None},
    }
    brier_sum = 0.0
    for row in rows:
        key = str(row.get("confidence") or "")
        if key not in buckets:
            continue
        n = int(row.get("n") or 0)
        is_ok = bool(row.get("is_correct"))
        buckets[key]["attempts"] += n
        if is_ok:
            buckets[key]["correct"] += n
        p = _CONF_PROBS[key]
        y = 1.0 if is_ok else 0.0
        brier_sum += n * ((p - y) ** 2)
    total = 0
    ece_sum = 0.0
    for key, bucket in buckets.items():
        total += bucket["attempts"]
        bucket["accuracy"] = round(bucket["correct"] * 100.0 / bucket["attempts"], 1) if bucket["attempts"] else None
        if bucket["attempts"]:
            emp = bucket["correct"] / float(bucket["attempts"])
            ece_sum += bucket["attempts"] * abs(emp - _CONF_PROBS[key])
    sbw = conn.execute(
        "SELECT count(*) AS n FROM review_attempts "
        "WHERE confidence = 'sure' AND is_correct = FALSE "
        "AND COALESCE(detail->>'origin', '') <> 'known' "
        "AND COALESCE(detail->>'grader_type', '') <> 'self_report'"
    ).fetchone()
    sbw_count = int(sbw.get("n") or 0) if sbw else 0
    return {
        "sure": buckets["sure"],
        "unsure": buckets["unsure"],
        "guess": buckets["guess"],
        "sure_but_wrong_count": sbw_count,
        "sure_but_wrong": sbw_count,
        "total_attempts": total,
        "brier_score": round(brier_sum / total, 4) if total else None,
        "ece": round(ece_sum / total, 4) if total else None,
    }


def calibration() -> Dict[str, Any]:
    with history_db._connect() as conn:
        out = _calibration_conn(conn)
    out["generated_at"] = datetime.now(timezone.utc).isoformat()
    return out


def insights(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Calibration, leeches, due/kind counts, summary and 14-day forecast."""
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_ledger_backfill_conn(conn)
            rows = conn.execute(
                "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
                "last_result, last_reviewed_at, leech, relearn_step, snoozed_until FROM review_items"
            ).fetchall()
            attempt_rows = history_db._attempt_rows_minimal(conn)
            cal = _calibration_conn(conn)
    kind_counts: Dict[str, Dict[str, int]] = {k: {"total": 0, "due": 0} for k in ALLOWED_KINDS}
    due_now = due_reviews = due_new = 0
    leech_count = needs_reteach = 0
    for row in rows:
        kind = str(row.get("kind") or "quiz")
        bucket = kind_counts.setdefault(kind, {"total": 0, "due": 0})
        bucket["total"] += 1
        due_at = row.get("due_at")
        is_due = True if due_at is None else due_at <= when
        if is_due:
            due_now += 1
            bucket["due"] += 1
            try:
                if int(row.get("reps") or 0) > 0:
                    due_reviews += 1
                else:
                    due_new += 1
            except (TypeError, ValueError):
                pass
        is_leech = bool(row.get("leech"))
        try:
            step = int(row.get("relearn_step") or 0)
        except (TypeError, ValueError):
            step = 0
        if is_leech:
            leech_count += 1
        if is_leech or step > 0:
            needs_reteach += 1
    summary = history_db._summary_from_rows(rows, attempt_rows, when)
    fc = retention.build_forecast(rows, days=14, now=when)
    due_counts = {
        "due_now": due_now, "due_reviews": due_reviews, "due_new": due_new,
        "total": len(rows),
    }
    return {
        "generated_at": when.isoformat(),
        "calibration": cal,
        "sure_but_wrong_count": cal["sure_but_wrong_count"],
        "leech_count": leech_count,
        "needs_reteach_count": needs_reteach,
        "due": due_counts,
        "due_counts": due_counts,
        "kind_counts": kind_counts,
        "forecast": fc,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Extended review queue (preserves history_db.review_queue response shape)
# ---------------------------------------------------------------------------
def review_queue_ext(mode: str = "due", kind: Optional[str] = None, kinds: Any = None,
                     filter: Optional[str] = None, limit: Any = 30,
                     now: Optional[datetime] = None, order: Optional[str] = None) -> Dict[str, Any]:
    order = str(order or "").strip().lower() or None
    if order is not None and order not in ("due", "adaptive"):
        raise ValueError("order must be due or adaptive")
    mode = str(mode or "due").strip().lower()
    if mode not in ("due", "all"):
        raise ValueError("mode must be due or all")
    kind_list: List[str] = []
    kind_out = ""
    if kind is not None and str(kind).strip() and str(kind).strip().lower() != "all":
        k = str(kind).strip().lower()
        if k not in ALLOWED_KINDS:
            raise ValueError("kind must be one of %s" % ", ".join(ALLOWED_KINDS))
        kind_list = [k]
        kind_out = k
    if kinds is not None:
        raw = kinds if isinstance(kinds, (list, tuple)) else str(kinds).split(",")
        extra = []
        for item in raw:
            k = str(item or "").strip().lower()
            if not k:
                continue
            if k not in ALLOWED_KINDS:
                raise ValueError("kind must be one of %s" % ", ".join(ALLOWED_KINDS))
            if k not in extra:
                extra.append(k)
        if extra:
            kind_list = extra
            kind_out = ",".join(extra)
    try:
        lim = max(1, min(int(limit if limit is not None else 30), 100))
    except (TypeError, ValueError):
        lim = 30
    filt = str(filter or "").strip().lower() or None
    if filt is not None and filt not in ("wobbly", "leech"):
        raise ValueError("filter must be wobbly or leech")
    when = _utc_now(now)
    where: List[str] = []
    params: List[Any] = []
    if mode == "due":
        where.append("due_at <= %s")
        params.append(when)
    if kind_list:
        where.append("kind = ANY(%s)")
        params.append(kind_list)
    if filt == "leech":
        where.append("(leech = TRUE OR relearn_step > 0)")
    elif filt == "wobbly":
        where.append("(leech = TRUE OR relearn_step > 0 OR (reps > 0 AND interval_days < 1))")
    sql = "SELECT * FROM review_items"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY (reps = 0) ASC, due_at ASC, id ASC"
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_ledger_backfill_conn(conn)
            rows = conn.execute(sql, tuple(params)).fetchall()
            item_rows = conn.execute(
                "SELECT id, kind, topic, due_at, interval_days, ease, reps, lapses, streak, last_grade, "
                "last_result, last_reviewed_at FROM review_items"
            ).fetchall()
            attempt_rows = history_db._attempt_rows_minimal(conn)
            summary = history_db._summary_from_rows(item_rows, attempt_rows, when)
            per_item_stats: Dict[int, Dict[str, Any]] = {}
            if order == "adaptive":
                try:
                    stat_rows = conn.execute(
                        "SELECT item_id, count(*) AS n, "
                        "avg(CASE WHEN is_correct THEN 1.0 ELSE 0.0 END) AS acc "
                        "FROM review_attempts GROUP BY item_id"
                    ).fetchall()
                    for sr in stat_rows:
                        per_item_stats[int(sr["item_id"])] = {"n": int(sr["n"] or 0), "acc": float(sr["acc"] or 0.0)}
                except Exception:
                    per_item_stats = {}
    if filt:
        # Weak-spot sessions prioritize leeches and relearning items, then historically
        # lapse-heavy cards, then cards with the shortest current success streak.
        rows = sorted(rows, key=lambda r: (
            0 if (r.get("leech") or int(r.get("relearn_step") or 0) > 0) else 1,
            -int(r.get("relearn_step") or 0),
            -int(r.get("lapses") or 0),
            int(r.get("streak") or 0),
            r.get("due_at") or when,
            int(r.get("id") or 0),
        ))
    if order == "adaptive":
        def _predicted_success(row: Dict[str, Any]) -> float:
            stats = per_item_stats.get(int(row.get("id") or 0))
            if stats and stats.get("n", 0) >= 2:
                return max(0.05, min(0.95, float(stats.get("acc") or 0.0)))
            reps = int(row.get("reps") or 0)
            if reps <= 0:
                return 0.6
            if row.get("leech") or int(row.get("relearn_step") or 0) > 0:
                return 0.4
            if row.get("last_result") == 1:
                return min(0.95, 0.65 + 0.1 * int(row.get("streak") or 0) + 0.05 * reps)
            return 0.45

        def _band_key(row: Dict[str, Any]):
            pred = _predicted_success(row)
            in_band = 0 if 0.75 <= pred <= 0.85 else 1
            rehab = 0 if (row.get("leech") or int(row.get("relearn_step") or 0) > 0) else 1
            return (rehab, in_band, abs(pred - 0.80), -int(row.get("lapses") or 0),
                    row.get("due_at") or when, int(row.get("id") or 0))

        rows = sorted(rows, key=_band_key)
    rows = history_db._interleave_review_rows(rows, lim)
    items = []
    for row in rows:
        pub = history_db._review_queue_public(row, when)
        pub["card_type"] = str(row.get("card_type") or _default_card_type(row.get("kind")))
        pub["payload"] = public_payload(row)
        pub["leech"] = bool(row.get("leech"))
        pub["relearn_step"] = int(row.get("relearn_step") or 0)
        pub["snoozed_until"] = history_db._iso(row.get("snoozed_until"))
        items.append(pub)
    return {
        "mode": mode, "kind": kind_out, "generated_at": history_db._iso(when),
        "items": items, "summary": summary,
    }


# ---------------------------------------------------------------------------
# Question bank enriched view
# ---------------------------------------------------------------------------
def enriched_bank(kind: Any = None, topic: Any = None, q: Any = None,
                  limit: Any = 100, offset: Any = 0, pack_id: Any = None) -> Dict[str, Any]:
    data = history_db.list_question_bank(kind=kind, topic=topic, q=q, limit=limit, offset=offset, pack_id=pack_id)
    ids = [int(item["id"]) for item in data.get("items", []) if isinstance(item, dict) and item.get("id")]
    stats: Dict[int, Dict[str, Any]] = {}
    if ids:
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT id, attempts, correct, wrong_counts, last_attempted_at FROM question_bank WHERE id = ANY(%s)",
                (ids,),
            ).fetchall()
        for row in rows:
            stats[int(row["id"])] = dict(row)
    out_items = []
    for item in data.get("items", []):
        entry = dict(item)
        row = stats.get(int(item["id"])) if item.get("id") else None
        attempts = int((row or {}).get("attempts") or 0)
        correct = int((row or {}).get("correct") or 0)
        raw_counts = (row or {}).get("wrong_counts")
        counts = raw_counts if isinstance(raw_counts, list) else [0, 0, 0, 0]
        counts = [int(x or 0) for x in counts[:4]]
        while len(counts) < 4:
            counts.append(0)
        options = entry.get("options") if isinstance(entry.get("options"), list) else []
        answer_raw = entry.get("answer")
        answer_idx = None
        if str(entry.get("format") or "single_best") == "single_best" and isinstance(answer_raw, (int, float)) and not isinstance(answer_raw, bool):
            answer_idx = int(answer_raw)
        top_wrong = None
        best_count = 0
        best_idx = -1
        for idx, count in enumerate(counts):
            if answer_idx is not None and idx == answer_idx:
                continue
            if count > best_count:
                best_count = count
                best_idx = idx
        if best_idx >= 0 and best_count > 0:
            top_wrong = {
                "index": best_idx,
                "text": str(options[best_idx]) if best_idx < len(options) else "",
                "count": best_count,
            }
        entry.update({
            "attempts": attempts,
            "correct": correct,
            "percent_correct": round(correct * 100.0 / attempts, 1) if attempts else None,
            "wrong_counts": counts,
            "top_wrong": top_wrong,
            "last_attempted_at": history_db._iso((row or {}).get("last_attempted_at")),
        })
        out_items.append(entry)
    return {
        "items": out_items, "total": int(data.get("total") or 0),
        "limit": int(data.get("limit") or 0), "offset": int(data.get("offset") or 0),
    }


# ---------------------------------------------------------------------------
# Exam misses
# ---------------------------------------------------------------------------
def exam_misses(exam_id: Any, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    eid = _validate_id(exam_id, "exam_id")
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            exam = conn.execute("SELECT * FROM exam_sessions WHERE id = %s FOR UPDATE", (eid,)).fetchone()
            if not exam:
                return None
            if exam.get("status") == "active":
                deadline = exam.get("deadline_at")
                if deadline is None or when <= deadline:
                    raise LedgerConflict("exam is still active; submit it first")
                exam = history_db._exam_finalize_conn(conn, exam, when, timed_out=True)
            exam_items = conn.execute(
                "SELECT * FROM exam_items WHERE exam_id = %s ORDER BY ord ASC, id ASC", (eid,)
            ).fetchall()
            added = 0
            existing = 0
            out_items: List[Dict[str, Any]] = []
            for it in exam_items:
                resp = it.get("response")
                answer_idx = it.get("answer")
                is_correct = bool(resp is not None and answer_idx is not None and int(resp) == int(answer_idx))
                if resp is not None and is_correct:
                    continue
                iid = int(it["id"])
                op_id = "exam:%d:%d" % (eid, iid)
                selected = int(resp) if resp is not None else None
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("exam_miss:" + op_id,))
                prior = conn.execute(
                    "SELECT id, item_id FROM review_attempts WHERE op_id = %s LIMIT 1", (op_id,)
                ).fetchone()
                if prior:
                    existing += 1
                    item_row = conn.execute("SELECT * FROM review_items WHERE id = %s", (int(prior["item_id"]),)).fetchone()
                    out_items.append({
                        "exam_item_id": iid,
                        "review_item_id": int(prior["item_id"]),
                        "item_key": (item_row or {}).get("item_key") or "",
                        "attempt_id": int(prior["id"]),
                        "prompt": it.get("prompt") or "",
                        "topic": it.get("topic") or "General",
                        "selected": selected,
                        "unanswered": resp is None,
                        "correct_answer": int(answer_idx) if answer_idx is not None else None,
                        "status": "existing",
                        "op_id": op_id,
                    })
                    continue
                options = it.get("options") if isinstance(it.get("options"), list) else []
                fp = history_db._bank_fingerprint(it.get("prompt") or "", options)
                bank = None
                if it.get("bank_id") is not None:
                    bank = conn.execute("SELECT * FROM question_bank WHERE id = %s", (int(it["bank_id"]),)).fetchone()
                if bank is None:
                    bank = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
                if bank is None:
                    history_db._bank_upsert(
                        conn, kind="quiz", topic=it.get("topic") or "General", prompt=it.get("prompt") or "",
                        options=options, answer=answer_idx, explanation=it.get("explanation") or "",
                        source="exam", source_session_id=exam.get("session_id"), tags=["exam"],
                    )
                    bank = conn.execute("SELECT * FROM question_bank WHERE fingerprint = %s", (fp,)).fetchone()
                if bank is not None:
                    fp = str(bank.get("fingerprint") or fp)
                    if it.get("bank_id") is None:
                        conn.execute("UPDATE exam_items SET bank_id = %s WHERE id = %s", (int(bank["id"]), iid))
                item_key = "b:" + fp
                item = conn.execute("SELECT * FROM review_items WHERE item_key = %s FOR UPDATE", (item_key,)).fetchone()
                if item is None:
                    topic = _clean_text((bank or {}).get("topic") or it.get("topic") or "General", 120) or "General"
                    prompt = _clean_text((bank or {}).get("prompt") or it.get("prompt") or "", 1000)
                    opts = (bank or {}).get("options") if isinstance((bank or {}).get("options"), list) else options
                    ans = (bank or {}).get("answer") if (bank or {}).get("answer") is not None else answer_idx
                    expl = (bank or {}).get("explanation") if (bank or {}).get("explanation") else (it.get("explanation") or "")
                    source_sid = (bank or {}).get("source_session_id") or exam.get("session_id")
                    inserted = conn.execute(
                        "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, answer_text, "
                        "options, answer, explanation, card_type, payload, fingerprint) "
                        "VALUES (%s, 'quiz', %s, %s, %s, '', %s, %s, %s, 'choice', %s, %s) "
                        "ON CONFLICT (item_key) DO UPDATE SET updated_at = review_items.updated_at RETURNING *",
                        (item_key, source_sid, topic, prompt,
                         history_db._jsonb([str(o) for o in opts]) if isinstance(opts, list) else None,
                         int(ans) if ans is not None else None, _clean_text(expl, 2000),
                         history_db._jsonb({"origin": "exam"}), fp),
                    ).fetchone()
                    item = inserted
                state_in = {
                    "interval_days": item.get("interval_days"), "ease": item.get("ease"),
                    "reps": item.get("reps"), "lapses": item.get("lapses"), "streak": item.get("streak"),
                    "leech": item.get("leech"), "relearn_step": item.get("relearn_step"),
                }
                scheduled = review_scheduler.schedule(state_in, "again", now=when)
                rescued = review_scheduler.apply_rescue(state_in, scheduled, "again", now=when)
                updated = conn.execute(
                    "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                    "streak = %s, last_grade = 'again', last_result = 0, last_reviewed_at = %s, leech = %s, "
                    "relearn_step = %s, updated_at = now() WHERE id = %s RETURNING *",
                    (rescued["due_at"], rescued["interval_days"], rescued["ease"], rescued["reps"],
                     rescued["lapses"], rescued["streak"], when, bool(rescued.get("leech")),
                     int(rescued.get("relearn_step") or 0), int(item["id"])),
                ).fetchone()
                elapsed = it.get("elapsed_ms")
                try:
                    elapsed_i = max(0, int(elapsed or 0))
                except (TypeError, ValueError):
                    elapsed_i = 0
                detail = {
                    "origin": "exam", "exam_id": eid, "exam_item_id": iid,
                    "selected": selected, "correct_answer": int(answer_idx) if answer_idx is not None else None,
                    "unanswered": resp is None, "grade": "again", "score": 0.0,
                }
                attempt_row = conn.execute(
                    "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, "
                    "elapsed_ms, reviewed_at, confidence, hints_used, response, detail, op_id) "
                    "VALUES (%s, 'quiz', %s, %s, FALSE, 'again', %s, %s, NULL, 0, %s, %s, %s) "
                    "ON CONFLICT DO NOTHING RETURNING id",
                    (int(updated["id"]), exam.get("session_id"), selected, elapsed_i, when,
                     history_db._jsonb(selected) if selected is not None else None,
                     history_db._jsonb(detail), op_id),
                ).fetchone()
                if attempt_row is None:
                    prior2 = conn.execute(
                        "SELECT id FROM review_attempts WHERE op_id = %s LIMIT 1", (op_id,)
                    ).fetchone()
                    existing += 1
                    status = "existing"
                    attempt_id = int(prior2["id"]) if prior2 else None
                else:
                    added += 1
                    status = "added"
                    attempt_id = int(attempt_row["id"])
                out_items.append({
                    "exam_item_id": iid,
                    "review_item_id": int(updated["id"]),
                    "item_key": updated.get("item_key") or item_key,
                    "attempt_id": attempt_id,
                    "prompt": it.get("prompt") or "",
                    "topic": it.get("topic") or "General",
                    "selected": selected,
                    "unanswered": resp is None,
                    "correct_answer": int(answer_idx) if answer_idx is not None else None,
                    "status": status,
                    "op_id": op_id,
                })
            summary = _summary_conn(conn, when)
            return {
                "ok": True, "exam_id": eid, "added": added, "existing": existing,
                "items": out_items, "summary": summary,
            }


# ---------------------------------------------------------------------------
# Say-it-back oral recall persistence
# ---------------------------------------------------------------------------
def start_say_back(item_id: Any) -> Optional[Dict[str, Any]]:
    sid = _validate_id(item_id, "item_id")
    with history_db._connect() as conn:
        with conn.transaction():
            source = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (sid,)).fetchone()
            if not source:
                return None
            if str(source.get("kind") or "") == "oral":
                payload = source.get("payload") if isinstance(source.get("payload"), dict) else {}
                if not payload.get("rubric"):
                    raise ValueError("say back item has no rubric")
                child = source
                source_id = int(payload.get("source_item_id") or sid)
                built_prompt = str(payload.get("prompt") or source.get("prompt") or "")
                rubric_full = payload.get("rubric") or []
            else:
                built = oral_recall.build_prompt_and_rubric(dict(source))
                built_prompt = built["prompt"]
                rubric_full = built["rubric"]
                source_id = sid
                payload = {"source_item_id": source_id, "prompt": built_prompt, "rubric": rubric_full}
                child_key = "o:%d" % source_id
                fp = _content_fingerprint("oral", {"prompt": built_prompt, "rubric": rubric_full})
                child = conn.execute(
                    "INSERT INTO review_items (item_key, kind, source_session_id, source_message_id, block_index, "
                    "card_index, topic, prompt, answer_text, explanation, card_type, payload, fingerprint) "
                    "VALUES (%s, 'oral', %s, %s, %s, %s, %s, %s, '', %s, 'say_back', %s, %s) "
                    "ON CONFLICT (item_key) DO UPDATE SET topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
                    "explanation = EXCLUDED.explanation, card_type = EXCLUDED.card_type, payload = EXCLUDED.payload, "
                    "fingerprint = EXCLUDED.fingerprint, updated_at = now() RETURNING *",
                    (child_key, source.get("source_session_id"), source.get("source_message_id"),
                     source.get("block_index"), source.get("card_index"),
                     source.get("topic") or "General", built_prompt[:1000],
                     str(source.get("explanation") or "")[:2000],
                     history_db._jsonb(payload), fp),
                ).fetchone()
            rubric_public = public_payload("oral", payload).get("rubric") or []
            item_pub = _item_public(child)
            return {
                "ok": True,
                "source_item_id": source_id,
                "item_id": int(child["id"]),
                "prompt": built_prompt,
                "rubric": rubric_public,
                "item": item_pub,
            }


def attempt_say_back(item_id: Any, text: Any, confidence: Any = None, elapsed_ms: Any = 0,
                     op_id: Any = None, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    iid = _validate_id(item_id, "item_id")
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    clean = text.strip()
    if len(clean) < 20 or len(clean) > 4000:
        raise ValueError("text must be between 20 and 4000 characters")
    op = _validate_op_id(op_id)
    conf = _validate_confidence(confidence)
    ms = _elapsed_ms(elapsed_ms)
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            if op:
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("say_back_op:" + op,))
                dup = _get_client_op(conn, op)
                if dup is not None:
                    return dup
            item = conn.execute("SELECT * FROM review_items WHERE id = %s FOR UPDATE", (iid,)).fetchone()
            if not item:
                return None
            if str(item.get("kind") or "") != "oral":
                child = conn.execute(
                    "SELECT * FROM review_items WHERE item_key = %s FOR UPDATE", ("o:%d" % iid,)
                ).fetchone()
                if child is None:
                    raise ValueError("start say back before sending an attempt")
                item = child
            payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            rubric = payload.get("rubric") if isinstance(payload.get("rubric"), list) else []
            if not rubric:
                source_id = payload.get("source_item_id")
                if source_id:
                    source = conn.execute("SELECT * FROM review_items WHERE id = %s", (int(source_id),)).fetchone()
                    if source:
                        rubric = oral_recall.build_prompt_and_rubric(dict(source))["rubric"]
            if not rubric:
                raise ValueError("say back rubric missing")
            try:
                grade_info = oral_recall.grade_with_pi(dict(item), rubric, clean)
            except Exception:
                grade_info = oral_recall.grade_keywords(rubric, clean)
                grade_info["grader"] = "keywords"
            grader = grade_info.get("grader") if grade_info.get("grader") in ("pi", "keywords") else "keywords"
            try:
                percent = float(grade_info.get("percent") or 0.0)
            except (TypeError, ValueError):
                percent = 0.0
            if percent != percent or percent < 0:
                percent = 0.0
            if percent > 100:
                percent = 100.0
            grade = oral_recall.grade_for_percent(percent)
            correct = grade == "good"
            covered_labels = list(grade_info.get("covered") or [])[:8]
            missed_labels = list(grade_info.get("missed") or [])[:8]
            state_in = {
                "interval_days": item.get("interval_days"), "ease": item.get("ease"),
                "reps": item.get("reps"), "lapses": item.get("lapses"), "streak": item.get("streak"),
                "leech": item.get("leech"), "relearn_step": item.get("relearn_step"),
            }
            scheduled = review_scheduler.schedule(state_in, grade, now=when,
                                                   deadline_at=history_db._nearest_exam_deadline_at(conn, when))
            rescued = review_scheduler.apply_rescue(state_in, scheduled, grade, now=when)
            updated = conn.execute(
                "UPDATE review_items SET due_at = %s, interval_days = %s, ease = %s, reps = %s, lapses = %s, "
                "streak = %s, last_grade = %s, last_result = %s, last_reviewed_at = %s, last_confidence = %s, "
                "leech = %s, relearn_step = %s, updated_at = now() WHERE id = %s RETURNING *",
                (rescued["due_at"], rescued["interval_days"], rescued["ease"], rescued["reps"],
                 rescued["lapses"], rescued["streak"], grade, 1 if correct else 0, when, conf,
                 bool(rescued.get("leech")), int(rescued.get("relearn_step") or 0), int(item["id"])),
            ).fetchone()
            detail = {
                "origin": "say_back", "covered": covered_labels, "missed": missed_labels,
                "score": grade_info.get("score", round(percent / 100.0, 4)),
                "percent": percent, "grade": grade, "grader": grader,
                "percent_mismatch": bool(grade_info.get("percent_mismatch")),
            }
            import proof_crypto as _pc
            gtype = "pi" if grader == "pi" else "keyword_fallback"
            rubric_h = _pc.sha256_hex(rubric)[:32]
            evidence_h = _pc.sha256_hex(clean[:4000].encode("utf-8"))[:32]
            prev_h, att_h = _next_attempt_chain(
                conn, item_id=int(item["id"]), origin="say_back", is_correct=bool(correct), grade=grade,
                confidence=conf, grader_type=gtype, rubric_hash=rubric_h,
                evidence_hash=evidence_h, when=when,
            )
            next_stab = _update_fsrs_stability(conn, int(item["id"]), item.get("fsrs_stability"), grade, rescued.get("interval_days"))
            attempt_row = conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, "
                "elapsed_ms, reviewed_at, confidence, hints_used, response, detail, op_id, "
                "origin, grader_type, rubric_hash, evidence_hash, prev_hash, attempt_hash) "
                "VALUES (%s, 'oral', %s, NULL, %s, %s, %s, %s, %s, 0, %s, %s, %s, 'say_back', %s, %s, %s, %s, %s) RETURNING id",
                (int(item["id"]), item.get("source_session_id"), bool(correct), grade, ms, when, conf,
                 history_db._jsonb({"text": clean[:4000]}), history_db._jsonb(detail), op,
                 gtype, rubric_h, evidence_h, prev_h, att_h),
            ).fetchone()
            signed_proof = None
            if grader == "pi" and percent >= 75.0 and not grade_info.get("percent_mismatch") and attempt_row:
                try:
                    import proof_service
                    signed_proof = proof_service.mint_understanding_proof(
                        topic=str(item.get("topic") or "General"),
                        title="Oral recall: " + str(item.get("prompt") or item.get("topic") or "")[:90],
                        claim_kind="say_back",
                        primary_attempt_id=int(attempt_row["id"]),
                        rubric_hash=rubric_h,
                        transcript_snapshot=clean[:1200],
                        score=percent,
                        grader_type="pi",
                        stability_days=next_stab,
                        now=when,
                    )
                except Exception:
                    signed_proof = None
            summary = _summary_conn(conn, when)
            result: Dict[str, Any] = {
                "ok": True,
                "signed_proof": signed_proof,
                "item_id": int(item["id"]),
                "source_item_id": payload.get("source_item_id"),
                "attempt_id": int(attempt_row["id"]) if attempt_row else None,
                "kind": "oral",
                "correct": bool(correct),
                "grade": grade,
                "score": percent,
                "percent": percent,
                "covered": covered_labels,
                "missed": missed_labels,
                "detail": detail,
                "explanation": str(item.get("explanation") or ""),
                "sure_but_wrong": bool(conf == "sure" and not correct),
                "show_remediation": grade != "good",
                "confidence": conf,
                "elapsed_ms": ms,
                "item": _item_public(updated),
                "summary": summary,
                "summary_counts": summary,
                "duplicate": False,
            }
            if op:
                _store_client_op(conn, op, "say_back_attempt", result, when)
            return result
