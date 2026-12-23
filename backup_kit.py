#!/usr/bin/env python3
"""Local backup archive helpers for Zivo.

A backup is a gzip-compressed tar archive (owner-only 0600) containing:
  manifest.json      format/version, created_at, schema_version, counts and
                     SHA-256 + byte length for every other member
  database.json      full PostgreSQL export produced by history_db.export_all()
  pi_sessions/*      optional copies of Pi tutor JSONL session files
  attachments/*      optional extra runtime files

The archive is written to a temporary sibling file, fsynced and atomically
renamed, so an interrupted backup never clobbers an older good snapshot.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

FORMAT = "zivo-backup-v1"
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MEMBER_BYTES = 400 * 1024 * 1024


class BackupError(ValueError):
    """Invalid, unreadable or tampered backup archive."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_member_name(name: str) -> str:
    raw = str(name or "").replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw:
        raise BackupError("unsafe archive member name: %r" % (name,))
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise BackupError("unsafe archive member name: %r" % (name,))
    return "/".join(parts)


def _json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False, default=str) + "\n").encode("utf-8")


def _counts(database_export: Dict[str, Any]) -> Dict[str, int]:
    tables = database_export.get("tables") if isinstance(database_export, dict) else None
    if not isinstance(tables, dict):
        return {}
    out: Dict[str, int] = {}
    for name, rows in tables.items():
        if isinstance(rows, list):
            out[str(name)] = len(rows)
    return out


def write_archive(path: Any, database_export: Dict[str, Any], extra_files: Optional[Dict[str, bytes]] = None,
                  *, schema_version: Optional[int] = None, created_at: Optional[str] = None) -> Dict[str, Any]:
    """Write a compressed checksummed backup atomically and return its manifest."""
    if not isinstance(database_export, dict):
        raise BackupError("database export must be a dict")
    raw_path = str(path if path is not None else "").strip()
    if not raw_path:
        raise BackupError("backup path is required")
    target = Path(os.path.expanduser(raw_path)).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    stamp = created_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    db_bytes = _json_bytes(database_export)
    if len(db_bytes) > MAX_MEMBER_BYTES:
        raise BackupError("database export is too large for a backup archive")
    members: List[Tuple[str, bytes]] = [("database.json", db_bytes)]
    for raw_name, raw_data in (extra_files or {}).items():
        name = _safe_member_name(raw_name)
        if name in ("manifest.json", "database.json"):
            raise BackupError("extra file may not overwrite %s" % name)
        if not isinstance(raw_data, (bytes, bytearray)):
            raise BackupError("extra file %s must be bytes" % name)
        if len(raw_data) > MAX_MEMBER_BYTES:
            raise BackupError("extra file %s is too large" % name)
        members.append((name, bytes(raw_data)))
    file_index = {}
    for name, data in members:
        file_index[name] = {"sha256": _sha256_bytes(data), "bytes": len(data)}
    manifest = {
        "format": FORMAT, "created_at": stamp, "schema_version": schema_version,
        "counts": _counts(database_export), "files": file_index,
        "source": "zivo-tutor local backup",
    }
    manifest_bytes = _json_bytes(manifest)

    fd, tmp_name = tempfile.mkstemp(prefix=".zivo-backup-", suffix=".tmp", dir=str(target.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as raw:
            with tarfile.open(fileobj=raw, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
                def add_bytes(name: str, data: bytes):
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    info.mode = 0o600
                    info.mtime = int(datetime.now(timezone.utc).timestamp())
                    tf.addfile(info, io.BytesIO(data))
                add_bytes("manifest.json", manifest_bytes)
                for name, data in members:
                    add_bytes(name, data)
            raw.flush()
            try:
                os.fsync(raw.fileno())
            except OSError:
                pass
        verify_archive(tmp_name)
        os.replace(tmp_name, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return manifest


def _read_members(path: Any) -> Dict[str, bytes]:
    p = Path(os.path.expanduser(str(path or ""))).resolve()
    if not p.is_file():
        raise BackupError("backup file not found: %s" % p)
    if p.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BackupError("backup file is too large")
    out: Dict[str, bytes] = {}
    total = 0
    count = 0
    try:
        with tarfile.open(p, mode="r:gz") as tf:
            for member in tf:
                count += 1
                if count > 2000:
                    raise BackupError("archive has too many members")
                if not member.isfile():
                    continue
                name = _safe_member_name(member.name)
                if name in out:
                    raise BackupError("duplicate archive member: %s" % name)
                if member.size > MAX_MEMBER_BYTES:
                    raise BackupError("archive member is too large: %s" % name)
                fh = tf.extractfile(member)
                if fh is None:
                    raise BackupError("cannot read archive member: %s" % name)
                data = fh.read(MAX_MEMBER_BYTES + 1)
                if len(data) > MAX_MEMBER_BYTES:
                    raise BackupError("archive member is too large: %s" % name)
                total += len(data)
                if total > MAX_ARCHIVE_BYTES:
                    raise BackupError("archive expands beyond the size limit")
                out[name] = data
    except BackupError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise BackupError("not a readable Zivo backup archive: %s" % (str(exc)[:160] or "corrupt file"))
    if "manifest.json" not in out:
        raise BackupError("backup manifest.json is missing")
    return out


def _parse_manifest(raw: bytes) -> Dict[str, Any]:
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise BackupError("backup manifest.json is not valid JSON")
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("unsupported backup format (expected %s)" % FORMAT)
    if not isinstance(manifest.get("files"), dict):
        raise BackupError("backup manifest has no file index")
    return manifest


def _verified_members(path: Any) -> Tuple[Dict[str, Any], Dict[str, bytes]]:
    members = _read_members(path)
    manifest = _parse_manifest(members["manifest.json"])
    index = manifest["files"]
    listed = set(index.keys())
    actual = set(members.keys()) - {"manifest.json"}
    missing = sorted(listed - actual)
    extra = sorted(actual - listed)
    if missing:
        raise BackupError("backup is missing file(s): %s" % ", ".join(missing[:5]))
    if extra:
        raise BackupError("backup has unlisted file(s): %s" % ", ".join(extra[:5]))
    if "database.json" not in listed:
        raise BackupError("backup does not include database.json")
    for name in sorted(listed):
        info = index.get(name)
        if not isinstance(info, dict):
            raise BackupError("invalid manifest entry for %s" % name)
        data = members[name]
        try:
            listed_bytes = int(info.get("bytes", -1))
        except (TypeError, ValueError):
            raise BackupError("invalid manifest size for %s" % name)
        if listed_bytes != len(data):
            raise BackupError("size mismatch for %s" % name)
        if str(info.get("sha256") or "") != _sha256_bytes(data):
            raise BackupError("checksum mismatch for %s" % name)
    return manifest, members


def verify_archive(path: Any) -> Dict[str, Any]:
    """Validate format, file index, sizes and SHA-256 checksums. Raises BackupError."""
    manifest, _members = _verified_members(path)
    out = dict(manifest)
    out["ok"] = True
    out["path"] = str(Path(os.path.expanduser(str(path))).resolve())
    out["archive_bytes"] = Path(out["path"]).stat().st_size
    return out


def read_archive(path: Any) -> Tuple[Dict[str, Any], Dict[str, bytes], Dict[str, Any]]:
    """Verify and return (database_export, extra_files, manifest) from one verified read."""
    manifest, members = _verified_members(path)
    try:
        db = json.loads(members["database.json"].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise BackupError("database.json in the backup is not valid JSON")
    if not isinstance(db, dict) or not isinstance(db.get("tables"), dict):
        raise BackupError("database.json is missing its tables object")
    extras = {name: data for name, data in members.items() if name not in ("manifest.json", "database.json")}
    out = dict(manifest)
    out["ok"] = True
    out["path"] = str(Path(os.path.expanduser(str(path))).resolve())
    out["archive_bytes"] = Path(out["path"]).stat().st_size
    return db, extras, out


def _md_escape(value: Any) -> str:
    s = str(value if value is not None else "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    # Render learner-controlled text safely in Markdown: no raw HTML, and escape inline
    # Markdown metacharacters so headings/emphasis/links cannot be injected.
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("\\", "\\\\")
    for ch in ("*", "_", "`", "[", "]"):
        s = s.replace(ch, "\\" + ch)
    s = re.sub(r"(?m)^(\s*)([#>+])", r"\1\\\2", s)
    s = re.sub(r"(?m)^(\s*)(\d+)\.(\s)", r"\1\2\\.\3", s)
    return s.strip()


def _md_url(url: Any) -> str:
    raw = str(url or "").strip()
    try:
        from urllib.parse import urlsplit, quote
        parts = urlsplit(raw)
        if parts.scheme not in ("http", "https") or not parts.netloc or any(ch.isspace() for ch in raw):
            return ""
        return raw.replace("(", "%28").replace(")", "%29").replace("[", "%5B").replace("]", "%5D")
    except Exception:
        return ""


def _fmt_when(value: Any) -> str:
    s = str(value or "")
    return s[:19].replace("T", " ") if s else ""


def database_to_markdown(database_export: Dict[str, Any], *, generated_at: Optional[str] = None) -> str:
    """Render a readable Markdown copy of exported Zivo data (for the Privacy Hub)."""
    if not isinstance(database_export, dict):
        database_export = {}
    tables = database_export.get("tables") if isinstance(database_export.get("tables"), dict) else {}
    tables = tables if isinstance(tables, dict) else {}
    outs = ["# Zivo data export", ""]
    outs.append("_Generated %s_" % (generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()))
    meta = (database_export or {}).get("meta") if isinstance(database_export.get("meta"), dict) else {}
    if meta.get("schema_version") is not None:
        outs.append("Schema version: %s" % meta.get("schema_version"))
    counts = ", ".join("%s: %d" % (k, len(v)) for k, v in tables.items() if isinstance(v, list) and v)
    if counts:
        outs.append("Tables: " + counts)
    outs.append("")

    # Learner profile + memories
    profiles = tables.get("learner_profile") if isinstance(tables.get("learner_profile"), list) else []
    profile = profiles[0] if profiles and isinstance(profiles[0], dict) else {}
    memories = [m for m in (tables.get("learner_memories") or []) if isinstance(m, dict)] if isinstance(tables.get("learner_memories"), list) else []
    prefs = profile.get("prefs") if isinstance(profile.get("prefs"), dict) else {}
    outs.append("## Learner profile")
    outs.append("")
    for label, key in (("Name", "name"), ("Location", "location"), ("Profession", "profession"), ("About", "about")):
        if profile.get(key):
            outs.append("- **%s:** %s" % (label, _md_escape(profile.get(key))))
    if prefs:
        bits = []
        for k, v in prefs.items():
            if isinstance(v, list):
                v = ", ".join(str(x) for x in v if str(x).strip())
            if v not in (None, "", [], {}):
                bits.append("%s: %s" % (k, v))
        if bits:
            outs.append("- **How I learn:** " + "; ".join(bits))
    if not any(profile.get(k) for k in ("name", "location", "profession", "about")) and not memories and not prefs:
        outs.append("_No profile details saved._")
    outs.append("")
    if memories:
        outs.append("### Saved memories")
        outs.append("")
        for m in memories:
            outs.append("- [%s] %s (%s)" % (m.get("kind") or "fact", _md_escape(m.get("text")), _fmt_when(m.get("created_at"))))
        outs.append("")

    # Sessions + messages
    sessions = [s for s in (tables.get("chat_sessions") or []) if isinstance(s, dict)]
    messages = [m for m in (tables.get("messages") or []) if isinstance(m, dict)]
    by_session: Dict[str, List[Dict[str, Any]]] = {}
    for m in messages:
        by_session.setdefault(str(m.get("session_id") or ""), []).append(m)
    if sessions:
        outs.append("## Chats")
        outs.append("")
        sessions.sort(key=lambda s: (str(s.get("created_at") or ""), str(s.get("id") or "")))
        for s in sessions:
            sid = str(s.get("id") or "")
            rows = sorted(by_session.get(sid, []), key=lambda m: (int(m.get("turn_index") or 0), int(m.get("id") or 0)))
            outs.append("### %s" % (_md_escape(s.get("title") or "New chat").replace("\n", " ")))
            outs.append("")
            meta_bits = []
            if s.get("created_at"): meta_bits.append("created %s" % _fmt_when(s.get("created_at")))
            if s.get("pinned_at"): meta_bits.append("pinned")
            meta_bits.append("%d message%s" % (len(rows), "" if len(rows) == 1 else "s"))
            outs.append("_%s_ · session `%s`" % (", ".join(meta_bits), sid))
            outs.append("")
            if not rows:
                outs.append("_No messages stored._")
                outs.append("")
            for m in rows:
                role = "Learner" if m.get("role") == "user" else "Zivo"
                outs.append("**%s:** %s" % (role, _md_escape(m.get("content"))))
                outs.append("")
                attachments = m.get("attachments") if isinstance(m.get("attachments"), list) else []
                if attachments:
                    names = [str(a.get("filename") or a.get("document_id") or "file") for a in attachments if isinstance(a, dict)]
                    if names:
                        outs.append("_Attachments: %s_" % ", ".join(names))
                        outs.append("")
                quiz = m.get("quiz") if isinstance(m.get("quiz"), dict) else None
                if quiz:
                    outs.append("> **Quick check:** %s" % _md_escape(quiz.get("question")))
                    opts = quiz.get("options") if isinstance(quiz.get("options"), list) else []
                    for i, opt in enumerate(opts[:4]):
                        mark = " (correct)" if i == quiz.get("answer") else ""
                        outs.append("> %s. %s%s" % ("ABCD"[i], _md_escape(opt), mark))
                    if m.get("quiz_answer") is not None:
                        try:
                            chosen = int(m.get("quiz_answer"))
                            outs.append("> Learner answered: %s" % ("ABCD"[chosen] if 0 <= chosen < 4 else chosen))
                        except (TypeError, ValueError):
                            pass
                    if quiz.get("explanation"):
                        outs.append("> _Why:_ %s" % _md_escape(quiz.get("explanation")))
                    outs.append("")
                blocks = m.get("blocks") if isinstance(m.get("blocks"), list) else []
                for b in blocks:
                    if isinstance(b, dict) and b.get("type"):
                        label = str(b.get("title") or b.get("type"))
                        outs.append("- Study aid (%s): %s" % (b.get("type"), _md_escape(label)))
                if blocks:
                    outs.append("")
                sources = m.get("sources") if isinstance(m.get("sources"), list) else []
                if sources:
                    outs.append("Sources:")
                    for src in sources:
                        if isinstance(src, dict) and src.get("url"):
                            safe_url = _md_url(src.get("url"))
                            if safe_url:
                                outs.append("- [%s](%s)" % (_md_escape(src.get("title") or src.get("site") or src.get("url")), safe_url))
                    outs.append("")
    else:
        outs.append("## Chats")
        outs.append("")
        outs.append("_No chats saved._")
        outs.append("")

    # Documents
    documents = [d for d in (tables.get("documents") or []) if isinstance(d, dict)]
    if documents:
        outs.append("## Document library")
        outs.append("")
        for d in documents:
            bits = [str(d.get("format") or "file"), "%s chars" % d.get("chars", 0)]
            if d.get("collection_id"): bits.append("collection %s" % d.get("collection_id"))
            outs.append("- **%s** (%s)" % (_md_escape(d.get("filename") or "file"), ", ".join(bits)))
        outs.append("")

    # Goal spaces
    goals = [g for g in (tables.get("goal_spaces") or []) if isinstance(g, dict)]
    if goals:
        outs.append("## Goal spaces")
        outs.append("")
        for g in goals:
            bits = []
            if g.get("target_date"):
                bits.append("target %s" % _fmt_when(g.get("target_date")))
            if g.get("description"):
                bits.append(_md_escape(g.get("description")))
            outs.append("- **%s**%s" % (_md_escape(g.get("name") or "Goal"), (" (" + "; ".join(bits) + ")") if bits else ""))
        outs.append("")

    # Practice library: quiz packs, mock exams and the study plan
    packs = [p for p in (tables.get("quiz_packs") or []) if isinstance(p, dict)]
    exams = [e for e in (tables.get("exam_sessions") or []) if isinstance(e, dict)]
    plan = [p for p in (tables.get("study_plan_items") or []) if isinstance(p, dict)]
    if packs or exams or plan:
        outs.append("## Practice and plan")
        outs.append("")
        if packs:
            outs.append("### Quiz packs")
            for pk in packs:
                outs.append("- **%s** (%s, %s questions)" % (
                    _md_escape(pk.get("title") or "Quiz pack"), _md_escape(pk.get("topic") or "General"),
                    pk.get("item_count", 0)))
            outs.append("")
        if exams:
            outs.append("### Mock exams")
            for ex in exams:
                bits = [str(ex.get("status") or "active")]
                sc = ex.get("score") if isinstance(ex.get("score"), dict) else {}
                if sc.get("accuracy") is not None:
                    bits.append("%s%% accuracy" % sc.get("accuracy"))
                if sc.get("correct") is not None and sc.get("total") is not None:
                    bits.append("%s of %s right" % (sc.get("correct"), sc.get("total")))
                if sc.get("timed_out"):
                    bits.append("timed out")
                outs.append("- **%s** (%s)" % (_md_escape(ex.get("title") or "Mock exam"), ", ".join(bits)))
            outs.append("")
        if plan:
            outs.append("### Study plan")
            for it in plan:
                bits = []
                when = safe_day = it.get("due_date") or it.get("starts_at")
                if when:
                    bits.append(str(when)[:10])
                bits.append("done" if it.get("done") else "planned")
                outs.append("- **%s** (%s)" % (_md_escape(it.get("title") or "Study block"), ", ".join(bits)))
            outs.append("")

    # Review summary / learning ledger
    attempts = [a for a in (tables.get("review_attempts") or []) if isinstance(a, dict)]
    items = [i for i in (tables.get("review_items") or []) if isinstance(i, dict)]
    if items or attempts:
        outs.append("## Learning ledger")
        outs.append("")
        outs.append("- Review items: %d" % len(items))
        outs.append("- Attempts logged: %d" % len(attempts))
        topics: Dict[str, int] = {}
        for it in items:
            t = str(it.get("topic") or "General")
            topics[t] = topics.get(t, 0) + 1
        if topics:
            outs.append("- Topics: " + ", ".join("%s (%d)" % (k, v) for k, v in sorted(topics.items())[:20]))
        outs.append("")

    # Generic summary for other tables not covered above.
    covered = {"learner_profile", "learner_memories", "chat_sessions", "messages", "documents", "review_items", "review_attempts", "goal_spaces", "quiz_packs", "exam_sessions", "study_plan_items"}
    other = []
    for name, rows in tables.items():
        if name in covered or not isinstance(rows, list) or not rows:
            continue
        other.append("%s (%d rows)" % (name, len(rows)))
    if other:
        outs.append("## Other stored data")
        outs.append("")
        for line in other:
            outs.append("- " + line)
        outs.append("")

    outs.append("---")
    outs.append("")
    outs.append("_This file is a readable copy. The JSON backup contains every table and can be restored with history_db.py restore._")
    outs.append("")
    return "\n".join(outs)


def archive_summary(path: Any) -> Dict[str, Any]:
    """Verify and return a small status dict (no full database content)."""
    manifest = verify_archive(path)
    return {k: manifest.get(k) for k in ("ok", "format", "created_at", "schema_version", "counts", "archive_bytes", "path")}
