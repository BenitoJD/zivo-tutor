#!/usr/bin/env python3
"""Tenant-scoped persistence for Number memory: peg sets, pegs, stories and
spaced-review seeding. Uses history_db connections so the active tenant schema
and schema migrations stay authoritative.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

import history_db
import number_memory

SET_LOCK_ID = 775123460
MAX_SETS = 20
MAX_STORIES = 200
_ID_RE = re.compile(r"^[0-9]{1,12}$")
_INITIALS_RE = re.compile(r"^[A-Za-z]{1,6}$")


class MnemonicNotFound(LookupError):
    """Requested set, peg story or review item does not exist."""


def _clean(value: Any, limit: int = 240) -> str:
    return number_memory.clean_text(value, limit)


def _as_int(value: Any, label: str = "id") -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError("%s must be a positive integer" % label)
    if isinstance(value, int):
        n = value
    else:
        raw = str(value).strip()
        if not raw.isdigit() or len(raw) > 12:
            raise ValueError("%s must be a positive integer" % label)
        n = int(raw)
    if n <= 0:
        raise ValueError("%s must be a positive integer" % label)
    return n


def _peg_public(row: Mapping[str, Any]) -> Dict[str, str]:
    slot = number_memory.normalize_slot(row.get("slot"))
    initials = str(row.get("initials") or "").strip().upper() or number_memory.initials_for_slot(slot)
    return {
        "slot": slot,
        "initials": initials,
        "character": str(row.get("character") or ""),
        "action": str(row.get("action") or ""),
        "note": str(row.get("note") or ""),
    }


def _set_row_public(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": str(row.get("name") or ""),
        "is_default": bool(row.get("is_default")),
        "peg_count": int(row.get("peg_count") or 0),
        "story_count": int(row.get("story_count") or 0),
        "created_at": history_db._iso(row.get("created_at")),
        "updated_at": history_db._iso(row.get("updated_at")),
    }


_SET_SELECT = (
    "SELECT s.*, "
    "(SELECT count(*) FROM mnemonic_pegs p WHERE p.set_id = s.id) AS peg_count, "
    "(SELECT count(*) FROM mnemonic_stories st WHERE st.set_id = s.id) AS story_count "
    "FROM mnemonic_sets s "
)


def _fetch_set(conn: Any, set_id: Optional[int] = None, *, require_default: bool = False) -> Optional[Dict[str, Any]]:
    if require_default:
        row = conn.execute(_SET_SELECT + "WHERE s.is_default = TRUE ORDER BY s.id ASC LIMIT 1").fetchone()
    elif set_id is None:
        row = conn.execute(_SET_SELECT + "ORDER BY s.is_default DESC, s.id ASC LIMIT 1").fetchone()
    else:
        row = conn.execute(_SET_SELECT + "WHERE s.id = %s", (int(set_id),)).fetchone()
    return _set_row_public(row) if row else None


def _ensure_default_conn(conn: Any) -> Dict[str, Any]:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (SET_LOCK_ID,))
    row = conn.execute("SELECT id FROM mnemonic_sets WHERE is_default = TRUE ORDER BY id ASC LIMIT 1").fetchone()
    if row:
        sid = int(row["id"])
    else:
        created = conn.execute(
            "INSERT INTO mnemonic_sets (name, is_default) VALUES (%s, TRUE) RETURNING id",
            (number_memory.DEFAULT_SET_NAME,),
        ).fetchone()
        sid = int(created["id"])
    for slot, initials, character, action in number_memory.DEFAULT_PEGS:
        conn.execute(
            "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
            "VALUES (%s, %s, %s, %s, %s, '') ON CONFLICT (set_id, slot) DO NOTHING",
            (sid, slot, initials, character, action),
        )
    result = _fetch_set(conn, sid)
    assert result is not None
    return result


def ensure_default_set() -> Dict[str, Any]:
    """Return the default peg set, creating it (and its 100 pegs) on first use."""
    with history_db._connect() as conn:
        with conn.transaction():
            return _ensure_default_conn(conn)


def list_sets() -> Dict[str, Any]:
    """List every peg set for the tenant, default first."""
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            rows = conn.execute(_SET_SELECT + "ORDER BY s.is_default DESC, s.id ASC").fetchall()
    sets = [_set_row_public(row) for row in rows]
    default_id = next((s["id"] for s in sets if s["is_default"]), sets[0]["id"] if sets else None)
    return {"sets": sets, "default_set_id": default_id, "digit_letters": dict(number_memory.DIGIT_LETTERS)}


def get_set(set_id: Any) -> Optional[Dict[str, Any]]:
    sid = _as_int(set_id, "set_id")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            return _fetch_set(conn, sid)


def create_set(name: Any = "", copy_from: Any = None) -> Dict[str, Any]:
    """Create a new peg set, copied from the default set unless copy_from='blank'."""
    clean_name = _clean(name, 80) or "My peg set"
    source: Optional[int] = None
    if copy_from is not None and str(copy_from).strip().lower() == "blank":
        source = None
    elif copy_from is None or str(copy_from).strip() == "" or str(copy_from).strip().lower() == "default":
        source = None  # resolved to default set below
    else:
        source = _as_int(copy_from, "copy_from")
    with history_db._connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (SET_LOCK_ID,))
            default_set = _ensure_default_conn(conn)
            count_row = conn.execute("SELECT count(*) AS n FROM mnemonic_sets").fetchone()
            if int(count_row["n"] if count_row else 0) >= MAX_SETS:
                raise ValueError("You can keep up to %d peg sets" % MAX_SETS)
            copy_blank = copy_from is not None and str(copy_from).strip().lower() == "blank"
            if copy_blank:
                source_rows: List[Dict[str, Any]] = []
            else:
                src_id = source if source is not None else int(default_set["id"])
                src = conn.execute("SELECT id FROM mnemonic_sets WHERE id = %s", (src_id,)).fetchone()
                if not src:
                    raise MnemonicNotFound("Peg set not found")
                source_rows = conn.execute(
                    "SELECT slot, initials, character, action, note FROM mnemonic_pegs WHERE set_id = %s ORDER BY slot",
                    (src_id,),
                ).fetchall()
            created = conn.execute(
                "INSERT INTO mnemonic_sets (name, is_default) VALUES (%s, FALSE) RETURNING id",
                (clean_name,),
            ).fetchone()
            sid = int(created["id"])
            if source_rows:
                for row in source_rows:
                    conn.execute(
                        "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (sid, row["slot"], row.get("initials") or "", row.get("character") or "",
                         row.get("action") or "", row.get("note") or ""),
                    )
            else:
                # Blank set: seed empty rows so the learner can fill any peg.
                for slot in number_memory.SLOTS:
                    conn.execute(
                        "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
                        "VALUES (%s, %s, %s, '', '', '') ON CONFLICT (set_id, slot) DO NOTHING",
                        (sid, slot, number_memory.initials_for_slot(slot)),
                    )
            set_row = _fetch_set(conn, sid)
    return {"set": set_row, "pegs": get_pegs(sid)["pegs"]}


def rename_set(set_id: Any, name: Any) -> Dict[str, Any]:
    sid = _as_int(set_id, "set_id")
    clean_name = _clean(name, 80)
    if not clean_name:
        raise ValueError("Give the peg set a name")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            row = conn.execute(
                "UPDATE mnemonic_sets SET name = %s, updated_at = now() WHERE id = %s RETURNING id",
                (clean_name, sid),
            ).fetchone()
            if not row:
                raise MnemonicNotFound("Peg set not found")
            out = _fetch_set(conn, sid)
    return {"set": out}


def delete_set(set_id: Any) -> bool:
    sid = _as_int(set_id, "set_id")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            row = conn.execute("SELECT id, is_default FROM mnemonic_sets WHERE id = %s FOR UPDATE", (sid,)).fetchone()
            if not row:
                return False
            if row.get("is_default"):
                raise ValueError("The default peg set cannot be deleted. Reset it instead.")
            conn.execute("DELETE FROM mnemonic_sets WHERE id = %s", (sid,))
            conn.execute(
                "DELETE FROM review_items WHERE kind = 'mnemonic' AND payload->>'set_id' = %s",
                (str(sid),),
            )
    return True


def reset_set(set_id: Any) -> Dict[str, Any]:
    """Replace one set's pegs with the built-in default 00-99 table."""
    sid = _as_int(set_id, "set_id")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            row = conn.execute("SELECT id FROM mnemonic_sets WHERE id = %s", (sid,)).fetchone()
            if not row:
                raise MnemonicNotFound("Peg set not found")
            for slot, initials, character, action in number_memory.DEFAULT_PEGS:
                conn.execute(
                    "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
                    "VALUES (%s, %s, %s, %s, %s, '') "
                    "ON CONFLICT (set_id, slot) DO UPDATE SET initials = EXCLUDED.initials, "
                    "character = EXCLUDED.character, action = EXCLUDED.action, note = '', updated_at = now()",
                    (sid, slot, initials, character, action),
                )
            conn.execute("UPDATE mnemonic_sets SET updated_at = now() WHERE id = %s", (sid,))
            out = _fetch_set(conn, sid)
    return {"set": out, "pegs": get_pegs(sid)["pegs"]}


def get_pegs(set_id: Any = None) -> Dict[str, Any]:
    """Return the full 00-99 peg table for one set (missing slots filled)."""
    with history_db._connect() as conn:
        with conn.transaction():
            default_set = _ensure_default_conn(conn)
            sid = _as_int(set_id) if set_id is not None and str(set_id).strip() != "" else int(default_set["id"])
            set_row = _fetch_set(conn, sid)
            if not set_row:
                raise MnemonicNotFound("Peg set not found")
            rows = conn.execute(
                "SELECT slot, initials, character, action, note FROM mnemonic_pegs WHERE set_id = %s",
                (sid,),
            ).fetchall()
    by_slot = {str(r["slot"]): r for r in rows}
    pegs: List[Dict[str, str]] = []
    for slot in number_memory.SLOTS:
        row = by_slot.get(slot)
        if row:
            pegs.append(_peg_public(row))
        else:
            pegs.append({
                "slot": slot,
                "initials": number_memory.initials_for_slot(slot),
                "character": "",
                "action": "",
                "note": "",
            })
    return {"set": set_row, "pegs": pegs, "digit_letters": dict(number_memory.DIGIT_LETTERS)}


def update_peg(set_id: Any, slot: Any, data: Any) -> Dict[str, Any]:
    sid = _as_int(set_id, "set_id")
    clean_slot = number_memory.normalize_slot(slot)
    if not isinstance(data, Mapping):
        raise ValueError("peg update must be an object")
    fields = {}
    if "character" in data:
        fields["character"] = _clean(data.get("character"), 80)
    if "action" in data:
        fields["action"] = _clean(data.get("action"), 160)
    if "note" in data:
        fields["note"] = _clean(data.get("note"), 240)
    if "initials" in data:
        raw_initials = _clean(data.get("initials"), 12).upper()
        if raw_initials and not _INITIALS_RE.fullmatch(raw_initials):
            raise ValueError("initials must be 1-6 letters")
        fields["initials"] = raw_initials or number_memory.initials_for_slot(clean_slot)
    if not fields and not any(k in data for k in ("character", "action", "note", "initials")):
        raise ValueError("No peg fields to update")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            server_row = conn.execute("SELECT id FROM mnemonic_sets WHERE id = %s", (sid,)).fetchone()
            if not server_row:
                raise MnemonicNotFound("Peg set not found")
            existing = conn.execute(
                "SELECT slot, initials, character, action, note FROM mnemonic_pegs WHERE set_id = %s AND slot = %s FOR UPDATE",
                (sid, clean_slot),
            ).fetchone()
            base = _peg_public(existing) if existing else {
                "slot": clean_slot,
                "initials": number_memory.initials_for_slot(clean_slot),
                "character": "",
                "action": "",
                "note": "",
            }
            base.update(fields)
            row = conn.execute(
                "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (set_id, slot) DO UPDATE SET initials = EXCLUDED.initials, "
                "character = EXCLUDED.character, action = EXCLUDED.action, note = EXCLUDED.note, updated_at = now() "
                "RETURNING slot, initials, character, action, note",
                (sid, clean_slot, base["initials"], base["character"], base["action"], base["note"]),
            ).fetchone()
            conn.execute("UPDATE mnemonic_sets SET updated_at = now() WHERE id = %s", (sid,))
    return {"peg": _peg_public(row), "set_id": sid}


def import_pegs(set_id: Any, parsed: Mapping[str, Any]) -> Dict[str, Any]:
    """Apply validated imported pegs to one set (idempotent upserts)."""
    sid = _as_int(set_id, "set_id")
    if not isinstance(parsed, Mapping) or not isinstance(parsed.get("pegs"), Mapping):
        raise ValueError("No valid peg rows found")
    pegs: Mapping[str, Any] = parsed["pegs"]
    if not pegs:
        raise ValueError("No valid peg rows found")
    clean_rows: Dict[str, Dict[str, str]] = {}
    for key, value in pegs.items():
        try:
            slot = number_memory.normalize_slot(key)
        except ValueError:
            continue
        if isinstance(value, Mapping):
            entry = {
                "initials": _clean(value.get("initials"), 12).upper() or number_memory.initials_for_slot(slot),
                "character": _clean(value.get("character"), 80),
                "action": _clean(value.get("action"), 160),
                "note": _clean(value.get("note"), 240),
            }
        else:
            continue
        if not entry["character"]:
            continue
        if not _INITIALS_RE.fullmatch(entry["initials"]):
            entry["initials"] = number_memory.initials_for_slot(slot)
        clean_rows[slot] = entry
    if not clean_rows:
        raise ValueError("No valid peg rows found")
    with history_db._connect() as conn:
        with conn.transaction():
            _ensure_default_conn(conn)
            server_row = conn.execute("SELECT id FROM mnemonic_sets WHERE id = %s", (sid,)).fetchone()
            if not server_row:
                raise MnemonicNotFound("Peg set not found")
            existing_rows = conn.execute(
                "SELECT slot FROM mnemonic_pegs WHERE set_id = %s AND slot = ANY(%s)",
                (sid, list(clean_rows.keys())),
            ).fetchall()
            existing = {str(r["slot"]) for r in existing_rows}
            added = 0
            updated = 0
            for slot, entry in sorted(clean_rows.items()):
                conn.execute(
                    "INSERT INTO mnemonic_pegs (set_id, slot, initials, character, action, note) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (set_id, slot) DO UPDATE SET initials = EXCLUDED.initials, "
                    "character = EXCLUDED.character, action = EXCLUDED.action, note = EXCLUDED.note, updated_at = now()",
                    (sid, slot, entry["initials"], entry["character"], entry["action"], entry["note"]),
                )
                if slot in existing:
                    updated += 1
                else:
                    added += 1
            conn.execute("UPDATE mnemonic_sets SET updated_at = now() WHERE id = %s", (sid,))
    return {
        "set_id": sid,
        "added": added,
        "updated": updated,
        "imported": len(clean_rows),
        "skipped": int(parsed.get("skipped") or 0),
        "errors": list(parsed.get("errors") or [])[:12],
    }


# ---------------------------------------------------------------------------
# Saved number stories
# ---------------------------------------------------------------------------
def _story_public(row: Mapping[str, Any], include_chunks: bool = True) -> Dict[str, Any]:
    chunks = row.get("chunks") if isinstance(row.get("chunks"), list) else []
    out: Dict[str, Any] = {
        "id": int(row["id"]),
        "set_id": int(row["set_id"]) if row.get("set_id") is not None else None,
        "number": str(row.get("number") or ""),
        "title": str(row.get("title") or ""),
        "chunk_size": int(row.get("chunk_size") or number_memory.DEFAULT_CHUNK_SIZE),
        "story": str(row.get("story") or ""),
        "source": str(row.get("source") or "manual"),
        "chunk_count": len(chunks),
        "created_at": history_db._iso(row.get("created_at")),
        "updated_at": history_db._iso(row.get("updated_at")),
    }
    if include_chunks:
        out["chunks"] = chunks
    return out


def create_story(number: Any, *, chunk_size: Any = None, set_id: Any = None,
                 title: Any = "", story: Any = None, source: str = "manual") -> Dict[str, Any]:
    digits = number_memory.normalize_digits(number)
    size = number_memory.normalize_chunk_size(chunk_size)
    source_clean = _clean(source, 24).lower() or "manual"
    pegs_data = get_pegs(set_id)
    set_row = pegs_data["set"]
    sid = int(set_row["id"])
    encoded = number_memory.encode_number(digits, pegs_data["pegs"], size)
    story_text = _clean(story, number_memory.MAX_STORY_CHARS) if story else encoded["story"]
    if not story_text:
        story_text = encoded["story"]
    clean_title = _clean(title, number_memory.MAX_TITLE_CHARS) or ("Number story " + digits)[:number_memory.MAX_TITLE_CHARS]
    with history_db._connect() as conn:
        with conn.transaction():
            count_row = conn.execute("SELECT count(*) AS n FROM mnemonic_stories").fetchone()
            if int(count_row["n"] if count_row else 0) >= MAX_STORIES:
                raise ValueError("You can keep up to %d saved stories. Delete some first." % MAX_STORIES)
            row = conn.execute(
                "INSERT INTO mnemonic_stories (set_id, number, title, chunk_size, story, chunks, source) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (sid, digits, clean_title, size, story_text, history_db._jsonb(encoded["chunks"]), source_clean),
            ).fetchone()
    return {"story": _story_public(row, True)}


def get_story(story_id: Any) -> Optional[Dict[str, Any]]:
    sid = _as_int(story_id, "story_id")
    with history_db._connect() as conn:
        row = conn.execute("SELECT * FROM mnemonic_stories WHERE id = %s", (sid,)).fetchone()
    return _story_public(row, True) if row else None


def list_stories(limit: Any = 60) -> List[Dict[str, Any]]:
    try:
        lim = max(1, min(int(limit if limit is not None else 60), 100))
    except (TypeError, ValueError):
        lim = 60
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM mnemonic_stories ORDER BY updated_at DESC, id DESC LIMIT %s", (lim,)
        ).fetchall()
    return [_story_public(row, False) for row in rows]


def update_story(story_id: Any, data: Any, *, source: Optional[str] = None) -> Dict[str, Any]:
    sid = _as_int(story_id, "story_id")
    if not isinstance(data, Mapping):
        raise ValueError("story update must be an object")
    sets: List[str] = []
    params: List[Any] = []
    if "title" in data:
        title = _clean(data.get("title"), number_memory.MAX_TITLE_CHARS)
        if not title:
            raise ValueError("Give the story a title")
        sets.append("title = %s")
        params.append(title)
    if "story" in data:
        story_text = _clean(data.get("story"), number_memory.MAX_STORY_CHARS)
        if len(story_text) < number_memory.MIN_STORY_CHARS:
            raise ValueError("The story is too short")
        sets.append("story = %s")
        params.append(story_text)
        if source is not None:
            sets.append("source = %s")
            params.append(_clean(source, 24).lower() or "manual")
    if not sets:
        raise ValueError("Nothing to update")
    sets.append("updated_at = now()")
    params.append(sid)
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "UPDATE mnemonic_stories SET " + ", ".join(sets) + " WHERE id = %s RETURNING *",
                tuple(params),
            ).fetchone()
            if not row:
                raise MnemonicNotFound("Story not found")
    return {"story": _story_public(row, True)}


def delete_story(story_id: Any) -> bool:
    sid = _as_int(story_id, "story_id")
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM mnemonic_stories WHERE id = %s RETURNING id", (sid,)).fetchone()
            if not row:
                return False
            conn.execute(
                "DELETE FROM review_items WHERE item_key LIKE %s",
                ("mstory:%d:%%" % sid,),
            )
    return True


# ---------------------------------------------------------------------------
# Spaced-review seeding
# ---------------------------------------------------------------------------
def _fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(("mnemonic|" + raw).encode("utf-8")).hexdigest()[:32]


def _upsert_mnemonic_item(conn: Any, *, item_key: str, prompt: str, explanation: str,
                          payload: Mapping[str, Any]) -> None:
    fp = _fingerprint(payload)
    conn.execute(
        "INSERT INTO review_items (item_key, kind, topic, prompt, answer_text, options, answer, "
        "explanation, card_type, payload, fingerprint) "
        "VALUES (%s, 'mnemonic', %s, %s, '', NULL, NULL, %s, 'mnemonic', %s, %s) "
        "ON CONFLICT (item_key) DO UPDATE SET "
        "kind = 'mnemonic', topic = EXCLUDED.topic, prompt = EXCLUDED.prompt, "
        "explanation = EXCLUDED.explanation, card_type = 'mnemonic', "
        "payload = EXCLUDED.payload, fingerprint = EXCLUDED.fingerprint, updated_at = now() "
        "WHERE review_items.topic IS DISTINCT FROM EXCLUDED.topic "
        "OR review_items.prompt IS DISTINCT FROM EXCLUDED.prompt "
        "OR review_items.explanation IS DISTINCT FROM EXCLUDED.explanation "
        "OR review_items.card_type IS DISTINCT FROM 'mnemonic' "
        "OR review_items.payload IS DISTINCT FROM EXCLUDED.payload",
        (item_key, number_memory.TOPIC, prompt[:1200], explanation[:2000],
         history_db._jsonb(dict(payload)), fp),
    )


def _explain_peg(slot: str, peg: Mapping[str, Any]) -> str:
    initials = peg.get("initials") or number_memory.initials_for_slot(slot)
    character = peg.get("character") or "blank peg"
    action = peg.get("action") or ""
    base = "%s is %s (%s)" % (slot, character, initials)
    return base + (": " + action if action else "")


def seed_peg_items(set_id: Any = None, direction: Any = "forward") -> Dict[str, Any]:
    """Add the 00-99 peg cards (or only reverse cards) to spaced review."""
    dir_raw = str(direction or "forward").strip().lower()
    aliases = {"forward": "forward", "digit_to_peg": "forward", "fwd": "forward",
               "reverse": "reverse", "peg_to_digit": "reverse", "rev": "reverse",
               "both": "both", "all": "both"}
    if dir_raw not in aliases:
        raise ValueError("direction must be forward, reverse or both")
    wanted = aliases[dir_raw]
    pegs_data = get_pegs(set_id)
    set_row = pegs_data["set"]
    sid = int(set_row["id"])
    peg_rows = pegs_data["pegs"]
    modes = ["forward", "reverse"] if wanted == "both" else [wanted]
    keys: List[str] = []
    for slot in number_memory.SLOTS:
        for mode in modes:
            keys.append(("peg:%d:%s" % (sid, slot)) if mode == "forward" else ("pegrev:%d:%s" % (sid, slot)))
    with history_db._connect() as conn:
        with conn.transaction():
            existing_rows = conn.execute(
                "SELECT item_key FROM review_items WHERE item_key = ANY(%s)", (keys,)
            ).fetchall()
            existing = {str(r["item_key"]) for r in existing_rows}
            added = 0
            processed = 0
            for peg in peg_rows:
                slot = peg["slot"]
                character = peg.get("character") or ""
                if not character:
                    continue  # an unfilled blank peg has nothing to practice yet
                initials = peg.get("initials") or number_memory.initials_for_slot(slot)
                action = peg.get("action") or ""
                explanation = _explain_peg(slot, peg)
                if "forward" in modes:
                    key = "peg:%d:%s" % (sid, slot)
                    payload = {
                        "set_id": sid, "slot": slot, "mode": "digit_to_peg",
                        "character": character, "action": action, "initials": initials,
                    }
                    _upsert_mnemonic_item(conn, item_key=key, prompt=slot, explanation=explanation, payload=payload)
                    processed += 1
                    if key not in existing:
                        added += 1
                if "reverse" in modes:
                    key = "pegrev:%d:%s" % (sid, slot)
                    prompt = "%s (%s)" % (character, initials)
                    if action:
                        prompt += " - " + action
                    payload = {
                        "set_id": sid, "slot": slot, "slot_digits": slot, "mode": "peg_to_digit",
                        "character": character, "action": action, "initials": initials,
                    }
                    _upsert_mnemonic_item(conn, item_key=key, prompt=prompt, explanation=explanation, payload=payload)
                    processed += 1
                    if key not in existing:
                        added += 1
    return {
        "set_id": sid, "direction": wanted, "added": added,
        "existing": max(0, processed - added),
        "total": processed, "queued": added,
    }


def seed_story_items(story_id: Any) -> Dict[str, Any]:
    """Seed one review card per chunk of a saved story (scene -> digits)."""
    sid = _as_int(story_id, "story_id")
    story = get_story(sid)
    if not story:
        raise MnemonicNotFound("Story not found")
    chunks = story.get("chunks") if isinstance(story.get("chunks"), list) else []
    set_id = story.get("set_id")
    keys: List[str] = []
    rows: List[Dict[str, Any]] = []
    for idx, chunk in enumerate(chunks[:60]):
        if not isinstance(chunk, Mapping):
            continue
        digits = str(chunk.get("digits") or "")
        pairs = chunk.get("pairs") if isinstance(chunk.get("pairs"), list) else []
        if not digits or not pairs:
            continue
        slot_digits = str(chunk.get("slot_digits") or "".join(str(p.get("slot") or "") for p in pairs if isinstance(p, Mapping)))
        scene = _clean(chunk.get("scene"), 600)
        key = "mstory:%d:%d" % (sid, idx)
        keys.append(key)
        clean_pairs = [{
            "slot": str(p.get("slot") or ""),
            "initials": str(p.get("initials") or ""),
            "character": str(p.get("character") or ""),
            "action": str(p.get("action") or ""),
        } for p in pairs if isinstance(p, Mapping)]
        reveal_parts = ["%s (%s)" % (p["slot"], p["character"]) for p in clean_pairs]
        explanation = "%s = %s" % (digits, " + ".join(reveal_parts))
        payload = {
            "set_id": set_id, "story_id": sid, "mode": "scene_to_digits",
            "chunk_digits": digits, "slot_digits": slot_digits,
            "slot": clean_pairs[0]["slot"] if len(clean_pairs) == 1 else "",
            "character": clean_pairs[0]["character"] if len(clean_pairs) == 1 else "",
            "initials": clean_pairs[0]["initials"] if len(clean_pairs) == 1 else "",
            "action": clean_pairs[0]["action"] if len(clean_pairs) == 1 else "",
            "pairs": clean_pairs, "scene": scene,
        }
        rows.append({"key": key, "prompt": scene or digits, "explanation": explanation, "payload": payload})
    if not rows:
        raise ValueError("That story has no chunks to practice")
    with history_db._connect() as conn:
        with conn.transaction():
            existing_rows = conn.execute(
                "SELECT item_key FROM review_items WHERE item_key = ANY(%s)", (keys,)
            ).fetchall()
            existing = {str(r["item_key"]) for r in existing_rows}
            added = 0
            for row in rows:
                _upsert_mnemonic_item(
                    conn, item_key=row["key"], prompt=row["prompt"],
                    explanation=row["explanation"], payload=row["payload"],
                )
                if row["key"] not in existing:
                    added += 1
    return {"story_id": sid, "added": added, "existing": len(rows) - added, "total": len(rows)}


def workspace_snapshot() -> Dict[str, Any]:
    """Compact peg table snapshot for Pi's chat tools (never raises)."""
    out: Dict[str, Any] = {
        "digit_letters": dict(number_memory.DIGIT_LETTERS),
        "sets": [], "active_set_id": None, "pegs": {},
    }
    try:
        data = list_sets()
        sets = data.get("sets") or []
        out["sets"] = [{"id": s["id"], "name": s["name"], "is_default": bool(s["is_default"])} for s in sets[:10]]
        default_id = data.get("default_set_id")
        out["active_set_id"] = default_id
        if default_id:
            peg_data = get_pegs(default_id)
            out["pegs"] = {
                p["slot"]: {"initials": p["initials"], "character": p["character"], "action": p["action"]}
                for p in peg_data.get("pegs") or []
            }
    except Exception:
        pass
    return out
