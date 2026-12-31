#!/usr/bin/env python3
"""Durable MCQ supply plane: coverage planner, refill authoring and publish gate.

Background work is driven by ``catalog.agent_tasks`` rows (kind ``refill``):

1. ``catalog_ops.ops_tick`` claims due refill tasks and submits one native ETA IO job
   per task (``zivo.catalog.refill``). It also runs a coverage planner that enqueues
   topic refills when a topic pool is below its target.
2. ``handle_refill_task`` runs on an ETA IO worker: it selects a topic, picks the
   least-used curated source chunk for that topic, authors single-best MCQs with the
   existing Pi MCQ writer (``mcq_studio``), validates/grounds them against the source
   chunk, deduplicates against the global catalog and publishes approved rows into
   ``catalog.items`` atomically.
3. Failures are retried through the durable task queue with exponential backoff until
   ``max_attempts``; terminal failures stay visible in ``catalog.agent_tasks`` and the
   scheduler heartbeats.

Source material lives in ``catalog.source_docs`` (seeded from ``catalog_sources.json``)
so new books, official notes or daily news fact sheets can be added without changing
the generation pipeline. The pipeline deliberately publishes only ``single_best``
4-option items because that is the shape the Prep desk serves today.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import flags
import history_db
import mcq_jobs
import mcq_studio
import quiz_packs

NODE_REFILL = "zivo.catalog.refill"
PIPELINE_REFILL = "catalog.refill"
REFILL_KIND = "refill"
SOURCE_CHUNK_MAX_CHARS = 6000
DEFAULT_TARGET_POOL = 12
DEFAULT_BATCH = 3
DEFAULT_PER_TICK = 4
DEFAULT_DAILY_CAP = 360
DEFAULT_MAX_ACTIVE = 16
DEFAULT_COOLDOWN_SEC = 21600
DEFAULT_RETRY_BASE_SEC = 60
DEFAULT_WORDS_PER_MCQ = 75
DEFAULT_MIN_QUALITY = 50
DEFAULT_BREAKER_FAILS = 5
DEFAULT_BREAKER_WINDOW_SEC = 900
DEFAULT_RUNNING_STALE_SEC = 900

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")


class SupplyError(RuntimeError):
    """Retryable refill failure."""

    code = "supply_failed"
    terminal = False


class SupplyTerminalError(SupplyError):
    """Terminal refill failure; do not retry."""

    terminal = True


class NoSourceMaterial(SupplyTerminalError):
    code = "no_sources"


class _InsufficientSource(SupplyTerminalError):
    code = "source_too_short"


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def supply_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_AGENT", True)


def target_pool_size() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_TARGET", DEFAULT_TARGET_POOL, 1, 500)


def refill_batch() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BATCH", DEFAULT_BATCH, 1, mcq_studio.MAX_ITEMS_PER_CALL)


def refill_per_tick() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_PER_TICK", DEFAULT_PER_TICK, 0, 20)


def refill_daily_cap() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_DAILY", DEFAULT_DAILY_CAP, 0, 5000)


def max_active_tasks() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_MAX_ACTIVE", DEFAULT_MAX_ACTIVE, 1, 200)


def cooldown_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_COOLDOWN_SEC", DEFAULT_COOLDOWN_SEC, 0, 7 * 86400)


def retry_base_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_RETRY_SEC", DEFAULT_RETRY_BASE_SEC, 1, 3600)


def retry_delay_seconds(attempts: int, task_id: Optional[int] = None) -> int:
    try:
        n = max(1, int(attempts or 1))
    except (TypeError, ValueError):
        n = 1
    delay = min(3600, retry_base_seconds() * (2 ** min(6, n - 1)))
    if task_id is not None:
        try:
            bucket = ((int(task_id) * 2654435761) % 1000) / 1000.0
            delay = max(1, int(round(delay * (0.8 + 0.4 * bucket))))
        except (TypeError, ValueError):
            pass
    return max(1, int(delay))


def breaker_failure_threshold() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BREAKER_FAILS", DEFAULT_BREAKER_FAILS, 1, 100)


def breaker_window_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_BREAKER_WINDOW_SEC", DEFAULT_BREAKER_WINDOW_SEC, 60, 86400)


def stale_running_seconds() -> int:
    return _env_int("ZIVO_CATALOG_REFILL_RUNNING_STALE_SEC", DEFAULT_RUNNING_STALE_SEC, 60, 3600)


def _dash_clean(value: Any) -> str:
    return _LONG_DASH_RE.sub("-", str(value if value is not None else ""))


def _narrow(value: Any, limit: int) -> str:
    return _WS_RE.sub(" ", _dash_clean(value)).strip()[: int(limit)]


# ── Coverage planner (called inside ops_tick transaction) ────────────────────


def plan_refills(conn: Any) -> Dict[str, Any]:
    """Enqueue topic refill tasks for under-target pools that have active sources."""
    out: Dict[str, Any] = {"enabled": supply_enabled(), "created": 0, "considered": 0, "topics": []}
    if not out["enabled"]:
        return out
    per_tick = refill_per_tick()
    if per_tick <= 0:
        return out
    daily_cap = refill_daily_cap()
    if daily_cap <= 0:
        return out
    target = target_pool_size()
    active = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.agent_tasks "
        "WHERE kind = %s AND status IN ('queued', 'submitted', 'running')",
        (REFILL_KIND,),
    ).fetchone()["c"] or 0)
    slots = min(per_tick, max(0, max_active_tasks() - active))
    if slots <= 0:
        return out
    breaker_window = breaker_window_seconds()
    breaker_rows = conn.execute(
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE (status = 'failed' OR COALESCE(result->>'ok', '') = 'false') "
        "AND COALESCE(result->>'error_code', '') NOT IN ('no_sources', 'source_too_short')) AS failures "
        "FROM catalog.agent_tasks WHERE kind = %s "
        "AND updated_at >= now() - make_interval(secs => %s)",
        (REFILL_KIND, breaker_window),
    ).fetchone()
    breaker_total = int((breaker_rows or {}).get("total") or 0)
    breaker_failures = int((breaker_rows or {}).get("failures") or 0)
    if breaker_failures >= breaker_failure_threshold() and breaker_failures * 2 >= max(1, breaker_total):
        out["paused"] = "provider_unhealthy"
        out["recent_failures"] = breaker_failures
        out["recent_total"] = breaker_total
        return out
    created_today = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.agent_tasks "
        "WHERE kind = %s AND created_at >= date_trunc('day', now())",
        (REFILL_KIND,),
    ).fetchone()["c"] or 0)
    slots = min(slots, max(0, daily_cap - created_today))
    if slots <= 0:
        return out

    import catalog_news

    today = catalog_news.today_iso()
    rows = conn.execute(
        """
        WITH pool AS (
            SELECT t.id, t.slug, t.title, t.subject_id,
                   count(i.id) FILTER (
                       WHERE i.status = 'approved' AND i.format = 'single_best'
                       AND (t.slug <> %s OR i.as_of_date >= %s::date)
                   )::int AS approved,
                   EXISTS (
                       SELECT 1 FROM catalog.source_docs sd
                       WHERE sd.topic_id = t.id AND sd.active
                   ) AS has_source
            FROM catalog.topics t
            LEFT JOIN catalog.items i ON i.topic_id = t.id
            WHERE t.status = 'active'
            GROUP BY t.id, t.slug, t.title, t.subject_id
        )
        SELECT * FROM pool
        WHERE has_source AND approved < %s
        ORDER BY approved ASC, id ASC
        LIMIT 500
        """,
        (catalog_news.TOPIC_SLUG, today, target),
    ).fetchall()
    out["considered"] = len(rows)
    cooldown = cooldown_seconds()
    for row in rows:
        if slots <= 0:
            break
        tid = int(row["id"])
        dedupe_key = "refill:topic:%d" % tid
        existing = conn.execute(
            "SELECT id, status FROM catalog.agent_tasks WHERE dedupe_key = %s "
            "AND status IN ('queued', 'submitted', 'running') LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        if existing:
            continue
        recent = conn.execute(
            "SELECT status, result, updated_at, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
            "FROM catalog.agent_tasks WHERE dedupe_key = %s ORDER BY id DESC LIMIT 5",
            (dedupe_key,),
        ).fetchall()
        if recent:
            last = recent[0]
            last_status = str(last.get("status") or "")
            result = last.get("result") if isinstance(last.get("result"), dict) else {}
            saved = int(result.get("saved") or 0)
            error_code = str(result.get("error_code") or "")
            try:
                age_sec = float(last.get("age_sec") or 0.0)
            except (TypeError, ValueError):
                age_sec = 0.0
            no_progress_streak = 0
            for prev in recent:
                prev_status = str(prev.get("status") or "")
                prev_result = prev.get("result") if isinstance(prev.get("result"), dict) else {}
                prev_code = str(prev_result.get("error_code") or "")
                if prev_status == "done" and int(prev_result.get("saved") or 0) == 0:
                    no_progress_streak += 1
                    continue
                if prev_status == "failed" and prev_code in ("no_sources", "source_too_short"):
                    no_progress_streak += 1
                    continue
                break
            missing_source = last_status == "failed" and error_code in ("no_sources", "source_too_short")
            zero_progress = last_status == "done" and saved == 0
            if missing_source or zero_progress:
                newer = conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM catalog.source_docs sd "
                    "WHERE sd.topic_id = %s AND sd.active AND sd.updated_at > %s) AS newer",
                    (tid, last.get("updated_at")),
                ).fetchone()
                if not (newer and newer.get("newer")):
                    if missing_source or no_progress_streak >= 3 or age_sec < cooldown:
                        continue
            elif last_status == "failed" and age_sec < cooldown:
                continue
        try:
            import catalog_ops

            catalog_ops.enqueue_task(
                kind=REFILL_KIND,
                target={
                    "scope": {
                        "kind": "topic",
                        "topic_id": tid,
                        "title": row["title"],
                        "subject_id": int(row["subject_id"]),
                    },
                    "reason": "coverage",
                    "topic_id": tid,
                    "requested": refill_batch(),
                },
                priority=40,
                dedupe_key=dedupe_key,
                conn=conn,
            )
            slots -= 1
            out["created"] += 1
            out["topics"].append(tid)
        except Exception:
            continue
    return out


# ── Source library helpers ──────────────────────────────────────────────────


def _split_text(text: str, max_chars: int = SOURCE_CHUNK_MAX_CHARS) -> List[str]:
    clean = str(text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean) if p.strip()]
    chunks: List[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            words = para.split()
            line = ""
            for word in words:
                if line and len(line) + 1 + len(word) > max_chars:
                    chunks.append(line)
                    line = word
                else:
                    line = (line + " " + word).strip()
            if line:
                chunks.append(line)
            continue
        candidate = (buf + "\n\n" + para).strip() if buf else para
        if len(candidate) > max_chars:
            if buf:
                chunks.append(buf)
            buf = para
        else:
            buf = candidate
    if buf:
        chunks.append(buf)
    return chunks


def _doc_chunks(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    pieces = _split_text(str(doc.get("text") or ""))
    for idx, piece in enumerate(pieces):
        sha = hashlib.sha256(piece.encode("utf-8")).hexdigest()[:10]
        chunk_id = "doc%d-c%d-%s" % (int(doc["id"]), idx, sha)
        locator = {"label": doc.get("title") or "", "section": doc.get("title") or ""}
        out.append({
            "chunk_id": chunk_id,
            "text": piece,
            "kind": "prose",
            "units": mcq_studio.count_units(piece),
            "primary_locator": locator,
            "provenance": [{
                "unit_id": "source:%s:%d" % (doc.get("slug") or doc["id"], idx),
                "label": doc.get("title") or "",
                "locator": locator,
            }],
            "_doc": doc,
            "_chunk_index": idx,
        })
    return out


def _pick_chunk(chunks: Sequence[Dict[str, Any]], usage: Dict[str, int], task_id: int) -> Optional[Dict[str, Any]]:
    if not chunks:
        return None
    def sort_key(chunk: Dict[str, Any]) -> Tuple[int, str]:
        cid = str(chunk.get("chunk_id") or "")
        digest = hashlib.sha256(("%s:%s" % (task_id, cid)).encode("utf-8")).hexdigest()
        return (int(usage.get(cid, 0)), digest)
    return sorted(chunks, key=sort_key)[0]


# ── Topic resolution / profile ──────────────────────────────────────────────


def _resolve_topic(conn: Any, scope: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    kind = str(scope.get("kind") or "").strip().lower()
    if kind == "topic":
        tid = scope.get("topic_id")
        try:
            tid_i = int(tid) if tid is not None else 0
        except (TypeError, ValueError):
            tid_i = 0
        if tid_i > 0:
            row = conn.execute(
                "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
                "FROM catalog.topics t WHERE t.id = %s", (tid_i,),
            ).fetchone()
            if row and row.get("status") == "active":
                return dict(row)
        slug = str(scope.get("slug") or scope.get("topic_slug") or "").strip()
        if slug:
            row = conn.execute(
                "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
                "FROM catalog.topics t WHERE t.slug = %s", (slug,),
            ).fetchone()
            if row and row.get("status") == "active":
                return dict(row)
        return None

    where = [
        "t.status = 'active'",
        "EXISTS (SELECT 1 FROM catalog.source_docs sd WHERE sd.topic_id = t.id AND sd.active)",
    ]
    params: List[Any] = []
    if kind == "subject":
        try:
            sid = int(scope.get("subject_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        if sid > 0:
            where.append("t.subject_id = %s")
            params.append(sid)
    elif kind == "exam":
        slug = str(scope.get("exam_slug") or "").strip()
        if slug:
            where.append(
                "t.subject_id IN (SELECT es.subject_id FROM catalog.exam_subjects es "
                "JOIN catalog.exams ex ON ex.id = es.exam_id WHERE ex.slug = %s)"
            )
            params.append(slug)
    elif kind == "current_affairs":
        where.append("s.slug = 'current-affairs'")
    row = conn.execute(
        "SELECT t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status, "
        "count(i.id) FILTER (WHERE i.status = 'approved' AND i.format = 'single_best')::int AS approved "
        "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
        "LEFT JOIN catalog.items i ON i.topic_id = t.id "
        "WHERE " + " AND ".join(where) + " "
        "GROUP BY t.id, t.slug, t.title, t.subject_id, t.scope_summary, t.status "
        "ORDER BY approved ASC, t.id ASC LIMIT 1",
        tuple(params),
    ).fetchone()
    return dict(row) if row else None


def _load_source_docs(conn: Any, topic_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, slug, title, text, source_label, source_url, license, checksum, metadata "
        "FROM catalog.source_docs WHERE topic_id = %s AND active ORDER BY id",
        (int(topic_id),),
    ).fetchall()
    return [dict(r) for r in rows]


def _catalog_profile(topic: Dict[str, Any]) -> Dict[str, Any]:
    import exam_profiles

    base = exam_profiles.load_profile("custom")
    prof = dict(base)
    prof["id"] = "catalog-supply"
    prof["label"] = "Zivo MCQ Machine"
    prof["words_per_mcq"] = _env_int("ZIVO_CATALOG_WORDS_PER_MCQ", DEFAULT_WORDS_PER_MCQ, 30, 600)
    prof["grounding"] = "S"
    prof["formats"] = {"single_best": 1.0}
    prof["cognitive"] = dict(base.get("cognitive") or {})
    prof["difficulty"] = dict(base.get("difficulty") or {})
    prof["min_quality"] = max(
        int(base.get("min_quality") or 45),
        _env_int("ZIVO_CATALOG_MIN_QUALITY", DEFAULT_MIN_QUALITY, 0, 100),
    )
    directives = [str(d) for d in (base.get("directives") or []) if str(d).strip()]
    extra = [
        "Write only single_best questions with exactly four options; return one clearly correct answer.",
        "Every question must be answerable from the source chunk alone; quote the source verbatim.",
    ]
    for item in extra:
        if item not in directives:
            directives.append(item)
    prof["directives"] = directives[:8]
    digest_payload = {k: v for k, v in prof.items() if k != "digest"}
    prof["digest"] = hashlib.sha256(
        json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return prof


def _content_tokens(text: Any) -> set:
    words = re.findall(r"[a-z0-9]+", str(text or "").casefold())
    return {w for w in words if len(w) >= 4}


def _explanation_for_catalog(core: str, options: Sequence[str], answer_idx: int) -> Dict[str, Any]:
    clean_core = _narrow(core, 1000)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_core) if s.strip()]
    used_sentences: set = set()
    notes: List[str] = []
    for idx, option in enumerate(options):
        if idx == answer_idx:
            notes.append("Correct - this option is supported by the source passage.")
            continue
        opt_tokens = _content_tokens(option)
        best_idx = -1
        best_overlap = 0
        for sidx, sentence in enumerate(sentences):
            if sidx in used_sentences:
                continue
            overlap = len(opt_tokens & _content_tokens(sentence))
            if overlap > best_overlap:
                best_overlap = overlap
                best_idx = sidx
        if best_idx >= 0 and best_overlap >= 2:
            used_sentences.add(best_idx)
            note = sentences[best_idx]
            if not re.match(r"^(incorrect|wrong|not supported)\b", note, re.I):
                note = "Incorrect - " + note
            notes.append(_narrow(note, 280))
        else:
            notes.append("Incorrect - this option does not match the fact stated in the source.")
    takeaway = _narrow(sentences[-1] if sentences else clean_core, 240)
    return {"core": clean_core, "option_notes": notes, "takeaway": takeaway}


def _prepare_catalog_item(
    item: Dict[str, Any],
    *,
    doc: Dict[str, Any],
    chunk: Dict[str, Any],
    profile: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    try:
        options = [_narrow(o, 500) for o in (item.get("options") or [])]
        if len(options) != 4 or any(not o for o in options):
            return None
        answer_idx = int(item.get("answer"))
        if not 0 <= answer_idx <= 3:
            return None
        stem = _narrow(item.get("question") or item.get("prompt") or "", 1000)
        if not stem:
            return None
        core = _narrow(item.get("explanation") or "", 1500)
        if not core:
            return None
        fingerprint = str(item.get("fingerprint") or "") or quiz_packs.fingerprint(
            {"question": stem, "options": options}
        )
        quality = int(item.get("quality") or 70)
        quality = max(0, min(100, quality))
        label = _narrow(
            "%s - %s" % (doc.get("title") or "", doc.get("source_label") or ""), 300
        ) or str(doc.get("title") or "")
        citation = _narrow(doc.get("source_label") or doc.get("title") or "", 300)
        source_ref = {
            "label": label,
            "citation": citation,
            "source": "catalog_supply",
            "source_doc_id": int(doc["id"]),
            "source_doc_slug": str(doc.get("slug") or ""),
            "chunk_id": str(chunk.get("chunk_id") or ""),
            "quote": _narrow(item.get("source_quote") or "", 600),
            "quote_start": item.get("quote_start"),
            "quote_end": item.get("quote_end"),
            "license": _narrow(doc.get("license") or "", 160),
            "source_url": _narrow(doc.get("source_url") or "", 400),
            "exam_profile": str(item.get("exam_profile") or profile.get("id") or "catalog-supply"),
            "question_format": str(item.get("question_format") or "single_best"),
            "cognitive_level": str(item.get("cognitive_level") or "recall"),
            "difficulty": str(item.get("difficulty") or "medium"),
            "grounding_mode": str(item.get("grounding_mode") or "S"),
        }
        meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
        as_of = str(meta.get("date") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
            as_of = None
        return {
            "fingerprint": fingerprint,
            "stem": stem,
            "options": options,
            "answer_idx": answer_idx,
            "core": core,
            "quality": quality,
            "explanation": _explanation_for_catalog(core, options, answer_idx),
            "source_ref": source_ref,
            "difficulty": str(item.get("difficulty") or "medium"),
            "cognitive": str(item.get("cognitive_level") or ""),
            "as_of_date": as_of,
        }
    except (TypeError, ValueError):
        return None


def _publish_items(
    conn: Any,
    *,
    topic: Dict[str, Any],
    doc: Dict[str, Any],
    chunk: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    profile: Dict[str, Any],
) -> Tuple[List[int], int]:
    """Publish validated items under a per-topic lock, rechecking near-duplicates."""
    tid = int(topic["id"])
    prepared: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = _prepare_catalog_item(item, doc=doc, chunk=chunk, profile=profile)
        if row is not None:
            prepared.append(row)
    if not prepared:
        return [], 0
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        ("catalog_topic_publish:%d" % tid,),
    )
    source_row = conn.execute(
        "SELECT active FROM catalog.source_docs WHERE id = %s",
        (int(doc.get("id") or 0),),
    ).fetchone()
    if source_row is not None and not source_row.get("active"):
        raise SupplyError("Source document was retired before publish")
    existing_fps = {
        str(r["fingerprint"])
        for r in conn.execute("SELECT fingerprint FROM catalog.items").fetchall()
    }
    existing_rows = conn.execute(
        "SELECT stem, options FROM catalog.items WHERE topic_id = %s "
        "AND status IN ('approved', 'quarantined') ORDER BY id DESC LIMIT 500",
        (tid,),
    ).fetchall()
    existing_items = [
        {"question": str(r["stem"] or ""),
         "options": r["options"] if isinstance(r["options"], list) else []}
        for r in existing_rows
    ]
    ids: List[int] = []
    duplicates = 0
    accepted: List[Dict[str, Any]] = []
    for row in prepared:
        probe = {"question": row["stem"], "options": row["options"]}
        if row["fingerprint"] in existing_fps or any(
            mcq_studio.near_duplicate(probe, prior) for prior in existing_items
        ) or any(mcq_studio.near_duplicate(probe, prior) for prior in accepted):
            duplicates += 1
            continue
        inserted = conn.execute(
            "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer_idx, "
            "explanation, payload, source_ref, difficulty, cognitive, language, status, quality, as_of_date) "
            "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s, %s, %s, %s, 'en', 'approved', %s, %s) "
            "ON CONFLICT (fingerprint) DO NOTHING RETURNING id",
            (
                row["fingerprint"], tid, row["stem"], _jsonb(row["options"]), row["answer_idx"],
                _jsonb(row["explanation"]), _jsonb({}), _jsonb(row["source_ref"]),
                row["difficulty"], row["cognitive"], row["quality"], row.get("as_of_date"),
            ),
        ).fetchone()
        if inserted:
            ids.append(int(inserted["id"]))
            existing_fps.add(row["fingerprint"])
            accepted.append(probe)
        else:
            duplicates += 1
    return ids, duplicates


# ── ETA handler ─────────────────────────────────────────────────────────────


def _mark_task_failed(task_id: int, task: Dict[str, Any], exc: Exception) -> None:
    code = str(getattr(exc, "code", "supply_failed") or "supply_failed")
    message = str(exc or "refill failed")[:400]
    attempts = int(task.get("attempts") or 1)
    max_attempts = int(task.get("max_attempts") or 3)
    terminal = bool(getattr(exc, "terminal", False)) or attempts >= max_attempts
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    payload = {"ok": False, "error": message, "error_code": code,
               "topic_id": target.get("topic_id")}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if terminal:
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'failed', last_error = %s, result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(task_id)),
                )
            else:
                delay = retry_delay_seconds(attempts, task_id)
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, result = %s, "
                    "available_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(delay), int(task_id)),
                )


def _process_refill(task: Dict[str, Any]) -> Dict[str, Any]:
    import tutor_harness

    task_id = int(task["id"])
    attempts = int(task.get("attempts") or 1)
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    scope = target.get("scope") if isinstance(target.get("scope"), dict) else target
    with history_db._raw_connect("public") as conn:
        topic = _resolve_topic(conn, scope)
        if not topic:
            raise NoSourceMaterial("No active source material for this scope")
        topic_id = int(topic["id"])
        docs = _load_source_docs(conn, topic_id)
        if not docs:
            raise NoSourceMaterial("No active source material for topic %s" % topic.get("slug"))
        chunks: List[Dict[str, Any]] = []
        for doc in docs:
            chunks.extend(_doc_chunks(doc))
        if not chunks:
            raise NoSourceMaterial("Source documents for topic %s are empty" % topic.get("slug"))
        usage_rows = conn.execute(
            "SELECT COALESCE(source_ref->>'chunk_id', '') AS chunk_id, count(*) AS c "
            "FROM catalog.items WHERE topic_id = %s AND source_ref ? 'source_doc_id' GROUP BY 1",
            (topic_id,),
        ).fetchall()
        usage = {str(r["chunk_id"]): int(r["c"] or 0) for r in usage_rows}
        chunk = _pick_chunk(chunks, usage, task_id)
        if not chunk:
            raise NoSourceMaterial("No usable source chunk for topic %s" % topic.get("slug"))
        existing_fps = {
            str(r["fingerprint"])
            for r in conn.execute("SELECT fingerprint FROM catalog.items").fetchall()
        }
        existing_items = [
            {"question": r["stem"], "options": r["options"] if isinstance(r["options"], list) else []}
            for r in conn.execute(
                "SELECT stem, options FROM catalog.items WHERE topic_id = %s "
                "AND status IN ('approved', 'quarantined') ORDER BY id DESC LIMIT 400",
                (topic_id,),
            ).fetchall()
        ]
        avoid_stems = [str(r["stem"]) for r in conn.execute(
            "SELECT stem FROM catalog.items WHERE topic_id = %s "
            "AND status IN ('approved', 'quarantined') ORDER BY id DESC LIMIT 24",
            (topic_id,),
        ).fetchall()]

    doc = chunk["_doc"]
    profile = _catalog_profile(topic)
    batch = refill_batch()
    plan = mcq_studio.build_plan([chunk], profile, requested_n=batch, max_items=batch)
    target_n = int(plan.get("target") or 0)
    if target_n < 1:
        raise _InsufficientSource("Source chunk is too short to author a question")
    batch_info = next(
        (b for b in (plan.get("batches") or []) if isinstance(b, dict) and int(b.get("target") or 0) > 0),
        None,
    )
    blueprint = batch_info.get("blueprint") if batch_info else None
    prompt = mcq_studio.build_chunk_prompt(
        chunk, profile, target_n, blueprint=blueprint,
        batch_index=0, total_parts=1, part=1, avoid_stems=avoid_stems,
    )
    if not tutor_harness.pi_mcq_available():
        raise SupplyError("Pi MCQ writer is unavailable right now")
    cancel_event = None
    deadline = None
    try:
        from eta.context import get_cancel_event, get_deadline_at

        cancel_event = get_cancel_event()
        deadline = get_deadline_at()
    except Exception:
        pass
    timeout = float(_env_int("ZIVO_CATALOG_REFILL_TIMEOUT", int(mcq_jobs._chunk_timeout()), 5, 600))
    if deadline is not None:
        try:
            remaining = max(1.0, float(deadline.timestamp()) - time.time())
            timeout = min(timeout, remaining)
        except Exception:
            pass
    reply = tutor_harness.run_mcq_chunk(prompt, timeout=timeout, cancel_event=cancel_event) or {}
    raw_text = str(reply.get("text") or "")
    usage_summary = mcq_jobs._usage_summary(reply.get("usage"))
    parsed = mcq_studio.parse_chunk_reply(raw_text, chunk, profile, existing_fps=existing_fps)
    parsed_items = list(parsed.get("items") or [])
    if not parsed_items:
        raise SupplyError("MCQ writer returned no valid items")

    filtered: List[Dict[str, Any]] = []
    near_dup = 0
    for item in parsed_items:
        if any(mcq_studio.near_duplicate(item, prior) for prior in existing_items):
            near_dup += 1
            continue
        filtered.append(item)
    base_result: Dict[str, Any] = {
        "topic_id": topic_id,
        "topic_slug": str(topic.get("slug") or ""),
        "source_doc_id": int(doc["id"]),
        "source_doc_slug": str(doc.get("slug") or ""),
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "target": target_n,
        "parsed": len(parsed_items),
        "rejected": len(parsed.get("rejected") or []),
        "near_duplicates": near_dup,
        "usage": usage_summary,
        "calls": 1,
    }
    if not filtered:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    selection = mcq_studio.select_items(
        filtered, target_n, profile,
        seed="%d:%d:%s" % (task_id, attempts, chunk.get("chunk_id") or ""),
        existing_fps=existing_fps,
    )
    selected = list(selection.get("items") or [])
    if not selected:
        base_result.update({"ok": True, "saved": 0, "item_ids": [], "reason": "no_new_items"})
        return base_result
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            ids, duplicates = _publish_items(
                conn, topic=topic, doc=doc, chunk=chunk, items=selected, profile=profile,
            )
    base_result.update({
        "ok": True,
        "saved": len(ids),
        "item_ids": ids,
        "reason": "" if ids else ("duplicate_race" if duplicates else "no_new_items"),
        "selected": len(selected),
        "race_duplicates": duplicates,
    })
    return base_result


def handle_refill_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """ETA IO handler: author, validate, dedupe and publish one refill task."""
    task_id = int((payload or {}).get("task_id") or 0)
    if task_id <= 0:
        raise ValueError("task_id is required")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT *, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
                "FROM catalog.agent_tasks WHERE id = %s AND kind = %s FOR UPDATE",
                (task_id, REFILL_KIND),
            ).fetchone()
            if not row:
                raise ValueError("catalog refill task not found")
            if row.get("status") == "done" and isinstance(row.get("result"), dict):
                return dict(row["result"])
            if row.get("status") == "running":
                try:
                    running_age = float(row.get("age_sec") or 0.0)
                except (TypeError, ValueError):
                    running_age = 0.0
                if running_age < stale_running_seconds():
                    return {
                        "ok": True, "task_id": task_id, "status": "running",
                        "skipped": True, "already_running": True,
                    }
            attempts = int(row.get("attempts") or 0) + 1
            task_row = conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'running', attempts = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts, task_id),
            ).fetchone()
            task = dict(task_row)
    try:
        result = _process_refill(task)
        result.update({"ok": True, "task_id": task_id, "status": "done", "attempts": attempts})
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', last_error = '', result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (_jsonb(result), task_id),
                )
        try:
            import catalog_ops

            catalog_ops.set_heartbeat(PIPELINE_REFILL, {
                "task_id": task_id,
                "topic_id": result.get("topic_id"),
                "saved": int(result.get("saved") or 0),
                "reason": result.get("reason") or "",
            })
        except Exception:
            pass
        return result
    except Exception as exc:
        try:
            _mark_task_failed(task_id, task, exc)
        except Exception:
            pass
        raise
