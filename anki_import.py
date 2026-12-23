#!/usr/bin/env python3
"""Anki import helpers for Zivo: plain TSV/CSV notes and legacy .apkg packages.

Pure stdlib and side-effect free. Uploaded archives are read in memory with strict
size, uncompressed-size and compression-ratio caps; SQLite runs read-only with an
authorizer that only permits SELECT/READ operations.
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sqlite3
import zipfile
from typing import Any, Dict, List, Optional

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
MAX_ZIP_RATIO = 100
MAX_CARDS_DEFAULT = 2000
MAX_FRONT_CHARS = 1000
MAX_BACK_CHARS = 4000
MAX_TAGS = 12
MAX_TAG_CHARS = 40
MAX_TOPIC_CHARS = 80
ALLOWED_MEMBERS = ("collection.anki2", "collection.anki21")

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?(?:</script\s*>|$)", re.IGNORECASE | re.DOTALL)
_STYLE_RE = re.compile(r"<style\b[^>]*>.*?(?:</style\s*>|$)", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_END_RE = re.compile(r"</(?:p|div|li|tr|h[1-6])\s*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]{0,4000}>")
_MEDIA_RE = re.compile(r"\[(?:sound|audio|video|media):[^\]]{0,1000}\]", re.IGNORECASE)
_MEDIA_BRACE_RE = re.compile(r"\{\{(?:sound|audio|video):[^}]{0,1000}\}\}", re.IGNORECASE)


def _fail(message: str, *, deck: str = "", skipped: int = 0) -> Dict[str, Any]:
    return {"ok": False, "error": message, "cards": [], "skipped": int(skipped or 0), "deck": deck}


def _cap_cards(max_cards: Any) -> int:
    if isinstance(max_cards, bool):
        return MAX_CARDS_DEFAULT
    try:
        value = int(max_cards)
    except (TypeError, ValueError, OverflowError):
        return MAX_CARDS_DEFAULT
    return max(1, min(value, MAX_CARDS_DEFAULT))


def clean_field(value: Any, max_len: int = MAX_BACK_CHARS) -> str:
    """Strip Anki HTML, scripts, media markers, entities, controls and long dashes."""
    if value is None:
        return ""
    text = str(value)
    if len(text) > 400000:
        text = text[:400000]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _SCRIPT_RE.sub(" ", text)
    text = _STYLE_RE.sub(" ", text)
    text = _COMMENT_RE.sub(" ", text)
    text = _BR_RE.sub("\n", text)
    text = _BLOCK_END_RE.sub("\n", text)
    text = _MEDIA_RE.sub(" ", text)
    text = _MEDIA_BRACE_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    for _pass in range(2):
        try:
            text = html.unescape(text)
        except Exception:
            pass
        # A second pass catches markup that arrived entity-encoded inside the field.
        text = _SCRIPT_RE.sub(" ", text)
        text = _STYLE_RE.sub(" ", text)
        text = _COMMENT_RE.sub(" ", text)
        text = _MEDIA_RE.sub(" ", text)
        text = _MEDIA_BRACE_RE.sub(" ", text)
        text = _TAG_RE.sub(" ", text)
    text = text.replace("\u00a0", " ")
    text = _CONTROL_RE.sub(" ", text)
    text = _LONG_DASH_RE.sub("-", text)
    lines = []
    for line in text.split("\n"):
        cleaned = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = re.sub(r"[ \t]+([,.;:!?])", r"\1", out).strip()
    return out[:max(1, int(max_len))]


def clean_plain(value: Any, max_len: int = MAX_TOPIC_CHARS) -> str:
    return re.sub(r"\s+", " ", clean_field(value, max_len * 4)).strip()[:max(1, int(max_len))]


def parse_tags(raw: Any) -> List[str]:
    tags: List[str] = []
    if isinstance(raw, (list, tuple)):
        parts = [str(x or "") for x in raw]
    else:
        parts = re.split(r"[\s,;]+", str(raw or ""))
    seen = set()
    for part in parts:
        tag = clean_plain(part, MAX_TAG_CHARS).replace(" ", "_")
        if not tag:
            continue
        low = tag.casefold()
        if low in seen:
            continue
        seen.add(low)
        tags.append(tag)
        if len(tags) >= MAX_TAGS:
            break
    return tags


def _split_tsv_line(line: str, sep: str) -> List[str]:
    if sep == ",":
        try:
            return next(csv.reader([line], delimiter=",", quotechar='"'))
        except Exception:
            return [part.strip().strip('"') for part in line.split(",")]
    return line.split("\t")


def _column_map(columns: Optional[List[str]]) -> Dict[str, int]:
    mapping: Dict[str, int] = {"front": 0, "back": 1, "tags": 2, "topic": 3}
    if not columns:
        return mapping
    aliases = {
        "front": ("front", "question", "q", "term", "prompt"),
        "back": ("back", "answer", "a", "definition", "response"),
        "tags": ("tags", "tag"),
        "topic": ("topic", "deck", "subject", "category"),
    }
    found: Dict[str, int] = {}
    for idx, name in enumerate(columns):
        low = str(name or "").strip().lower()
        for key, names in aliases.items():
            if low in names and key not in found:
                found[key] = idx
    mapping.update(found)
    return mapping


def parse_tsv(text: Any, max_cards: int = MAX_CARDS_DEFAULT) -> Dict[str, Any]:
    """Parse an Anki-importable tab or comma separated Basic-card file."""
    if isinstance(text, (bytes, bytearray)):
        if len(text) > MAX_UPLOAD_BYTES:
            return _fail("File is too large (max 20 MB).")
        raw_text = bytes(text).decode("utf-8-sig", errors="replace")
    elif isinstance(text, str):
        if len(text.encode("utf-8", errors="ignore")) > MAX_UPLOAD_BYTES:
            return _fail("File is too large (max 20 MB).")
        raw_text = text.lstrip("\ufeff")
    else:
        return _fail("No text file found.")
    max_n = _cap_cards(max_cards)
    deck = ""
    separator: Optional[str] = None
    default_tags: List[str] = []
    columns: Optional[List[str]] = None
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    data_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            low = stripped.lower()
            if low.startswith("#separator:"):
                val = stripped.split(":", 1)[1].strip().lower()
                if val.startswith("tab") or val == "\\t":
                    separator = "\t"
                elif val.startswith("comma") or val == ",":
                    separator = ","
                elif val.startswith("semicolon") or val == ";":
                    separator = ";"
            elif low.startswith("#deck:"):
                deck = clean_plain(stripped.split(":", 1)[1], MAX_TOPIC_CHARS)
            elif low.startswith("#tags:"):
                default_tags = parse_tags(stripped.split(":", 1)[1])
            elif low.startswith("#columns:"):
                col_text = stripped.split(":", 1)[1].strip()
                sep_for_cols = separator or ("\t" if "\t" in col_text else ("," if "," in col_text else "\t"))
                columns = [c.strip() for c in _split_tsv_line(col_text, sep_for_cols)]
            continue
        data_lines.append(line)
    if not data_lines:
        return _fail("No Basic cards found in that file.", deck=deck)
    if separator is None:
        first = data_lines[0]
        if "\t" in first:
            separator = "\t"
        elif "," in first:
            separator = ","
        elif ";" in first:
            separator = ";"
        else:
            return _fail("Could not find tab or comma separated columns.", deck=deck)
    if columns is None:
        first_cells = [c.strip().lower() for c in _split_tsv_line(data_lines[0], separator)]
        header_aliases = {"front", "question", "term", "prompt", "back", "answer", "definition", "response"}
        if len(first_cells) >= 2 and first_cells[0] in header_aliases and first_cells[1] in header_aliases:
            columns = first_cells
            data_lines = data_lines[1:]
    cols = _column_map(columns)
    cards: List[Dict[str, Any]] = []
    skipped = 0
    for line in data_lines:
        if not line.strip():
            continue
        cells = _split_tsv_line(line, separator)
        if cols["front"] >= len(cells) or cols["back"] >= len(cells):
            skipped += 1
            continue
        front = clean_field(cells[cols["front"]], MAX_FRONT_CHARS)
        back = clean_field(cells[cols["back"]], MAX_BACK_CHARS)
        if not front or not back:
            skipped += 1
            continue
        if len(cards) >= max_n:
            skipped += 1
            continue
        raw_tags = cells[cols["tags"]] if cols.get("tags") is not None and cols["tags"] < len(cells) else ""
        tags = parse_tags(raw_tags) or list(default_tags)
        raw_topic = cells[cols["topic"]] if cols.get("topic") is not None and cols["topic"] < len(cells) else ""
        topic = clean_plain(raw_topic, MAX_TOPIC_CHARS) or deck or (tags[0] if tags else "")
        cards.append({"front": front, "back": back, "tags": tags, "topic": topic})
    if not cards:
        return _fail("No Basic cards found in that file.", deck=deck, skipped=skipped)
    return {"ok": True, "cards": cards, "skipped": skipped, "deck": deck}


def _read_member_limited(zf: zipfile.ZipFile, name: str, limit: int) -> Optional[bytes]:
    with zf.open(name, "r") as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        return None
    return data


def parse_apkg(data: Any, max_cards: int = MAX_CARDS_DEFAULT, filename: str = "") -> Dict[str, Any]:
    """Parse a legacy Anki .apkg package in memory with strict archive bounds."""
    if isinstance(data, bytearray):
        data = bytes(data)
    if not isinstance(data, bytes) or not data:
        return _fail("Anki package is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        return _fail("File is too large (max 20 MB).")
    stem = clean_plain(os.path.splitext(os.path.basename(str(filename or "")))[0], MAX_TOPIC_CHARS) if filename else ""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        return _fail("Not a valid Anki package (.apkg).")
    with zf:
        try:
            infos = zf.infolist()
        except Exception:
            return _fail("Not a valid Anki package (.apkg).")
        names = {info.filename for info in infos}
        if "collection.anki21b" in names:
            return _fail("This .apkg uses the newer collection.anki21b format. Export it as a legacy .apkg or import a TSV file instead.")
        total_uncompressed = 0
        total_compressed = 0
        for info in infos:
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                return _fail("Encrypted Anki packages are not supported.")
            size = max(0, int(info.file_size or 0))
            csize = max(0, int(info.compress_size or 0))
            total_uncompressed += size
            total_compressed += csize
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                return _fail("Anki package is too large when unpacked (max 40 MB).")
            if size > 0:
                if csize <= 0:
                    return _fail("Anki package compression ratio is too high.")
                if (size / csize) > MAX_ZIP_RATIO:
                    return _fail("Anki package compression ratio is too high.")
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            return _fail("Anki package is too large when unpacked (max 40 MB).")
        member: Optional[str] = None
        for candidate in ALLOWED_MEMBERS:
            if candidate in names:
                member = candidate
                break
        if member is None:
            return _fail("Anki package is missing its collection.")
        try:
            raw = _read_member_limited(zf, member, MAX_UNCOMPRESSED_BYTES)
        except Exception:
            return _fail("Could not read the Anki collection.")
        if raw is None:
            return _fail("Anki package is too large when unpacked (max 40 MB).")
    if not raw.startswith(b"SQLite format 3\x00"):
        return _fail("Anki collection is not a valid SQLite database.")
    conn = sqlite3.connect(":memory:")
    try:
        try:
            conn.deserialize(raw)
        except Exception:
            return _fail("Could not read the Anki collection.")
        try:
            conn.execute("PRAGMA query_only = ON")
        except Exception:
            pass

        def _auth(action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
            recursive = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
            transaction = getattr(sqlite3, "SQLITE_TRANSACTION", 22)
            allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, recursive, transaction}
            return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

        conn.set_authorizer(_auth)
        deck = ""
        try:
            row = conn.execute("SELECT decks FROM col ORDER BY id LIMIT 1").fetchone()
            if row and row[0]:
                try:
                    decks = json.loads(str(row[0]))
                    if isinstance(decks, dict):
                        ordered = sorted(decks.items(), key=lambda kv: str(kv[0]))
                        for _key, value in ordered:
                            if isinstance(value, dict):
                                cand = clean_plain(value.get("name"), MAX_TOPIC_CHARS)
                                if cand:
                                    deck = cand
                                    break
                except Exception:
                    pass
        except Exception:
            pass
        if not deck:
            deck = stem
        max_n = _cap_cards(max_cards)
        try:
            rows = conn.execute("SELECT flds, tags FROM notes ORDER BY id LIMIT ?", (max_n,)).fetchall()
        except Exception:
            return _fail("Could not read the Anki notes.", deck=deck)
        cards: List[Dict[str, Any]] = []
        skipped = 0
        for row in rows:
            try:
                flds, raw_tags = row[0], row[1]
            except Exception:
                skipped += 1
                continue
            parts = str(flds or "").split("\x1f")
            if len(parts) < 2:
                skipped += 1
                continue
            front = clean_field(parts[0], MAX_FRONT_CHARS)
            back = clean_field(parts[1], MAX_BACK_CHARS)
            if not front or not back:
                skipped += 1
                continue
            tags = parse_tags(raw_tags)
            topic = deck or (tags[0] if tags else "")
            cards.append({"front": front, "back": back, "tags": tags, "topic": topic})
        if not cards:
            return _fail("No Basic cards found in that package.", deck=deck, skipped=skipped)
        return {"ok": True, "cards": cards, "skipped": skipped, "deck": deck}
    finally:
        try:
            conn.close()
        except Exception:
            pass
