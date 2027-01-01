#!/usr/bin/env python3
"""Idempotent starter catalog: subjects, exam cards, auto-topic seeds and demo MCQs.

The shared ``catalog`` schema is created by the public Alembic migration p0032.
This module loads ``catalog_seed.json`` once per database URL and is safe to call
from request handlers, worker entrypoints and tests.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import history_db
import quiz_packs

ROOT = Path(__file__).resolve().parent
SEED_PATH = ROOT / "catalog_seed.json"
SOURCES_PATH = ROOT / "catalog_sources.json"
_LOCK = threading.Lock()
_READY = set()


def reset_cache() -> None:
    with _LOCK:
        _READY.clear()


def seed_data() -> Dict[str, Any]:
    return json.loads(SEED_PATH.read_text(encoding="utf-8"))


def source_docs_data() -> Dict[str, Any]:
    if not SOURCES_PATH.exists():
        return {"version": 1, "docs": []}
    return json.loads(SOURCES_PATH.read_text(encoding="utf-8"))


def source_checksum(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _jsonb(value: Any):
    return history_db._jsonb(value)


def ensure_catalog(*, force: bool = False, database_url: Optional[str] = None) -> None:
    """Ensure the catalog schema exists and the starter taxonomy/items are present."""
    import schema_migrations

    url = database_url or history_db.database_url()
    key = (url,)
    if not force and key in _READY:
        return
    with _LOCK:
        if not force and key in _READY:
            return
        schema_migrations.ensure_public_schema(database_url=url)
        data = seed_data()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                subject_ids: Dict[str, int] = {}
                for sub in data.get("subjects") or []:
                    row = conn.execute(
                        "INSERT INTO catalog.subjects (slug, title, ord) VALUES (%s, %s, %s) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, ord = EXCLUDED.ord "
                        "RETURNING id",
                        (sub["slug"], sub["title"], int(sub.get("ord") or 0)),
                    ).fetchone()
                    subject_ids[sub["slug"]] = int(row["id"])

                for exam in data.get("exams") or []:
                    erow = conn.execute(
                        "INSERT INTO catalog.exams (slug, title, category, kind, description, ord) "
                        "VALUES (%s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, category = EXCLUDED.category, "
                        "kind = EXCLUDED.kind, description = EXCLUDED.description, ord = EXCLUDED.ord "
                        "RETURNING id",
                        (exam["slug"], exam["title"], exam.get("category") or "", exam.get("kind") or "exam",
                         exam.get("description") or "", int(exam.get("ord") or 0)),
                    ).fetchone()
                    exam_id = int(erow["id"])
                    conn.execute("DELETE FROM catalog.exam_subjects WHERE exam_id = %s", (exam_id,))
                    for i, slug in enumerate(exam.get("subjects") or []):
                        sid = subject_ids.get(slug)
                        if sid:
                            conn.execute(
                                "INSERT INTO catalog.exam_subjects (exam_id, subject_id, weight, ord) "
                                "VALUES (%s, %s, 1, %s) ON CONFLICT (exam_id, subject_id) DO NOTHING",
                                (exam_id, sid, i),
                            )

                topic_ids: Dict[str, int] = {}
                for topic in data.get("topics") or []:
                    sid = subject_ids.get(topic["subject"])
                    if not sid:
                        continue
                    trow = conn.execute(
                        "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, ord) "
                        "VALUES (%s, %s, %s, %s, %s) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, subject_id = EXCLUDED.subject_id, "
                        "scope_summary = EXCLUDED.scope_summary, ord = EXCLUDED.ord "
                        "RETURNING id",
                        (topic["slug"], topic["title"], sid, topic.get("scope_summary") or "", int(topic.get("ord") or 0)),
                    ).fetchone()
                    topic_ids[topic["slug"]] = int(trow["id"])

                for item in data.get("items") or []:
                    tid = topic_ids.get(item["topic"])
                    if not tid:
                        continue
                    options = [str(o) for o in item.get("options") or []]
                    if len(options) != 4:
                        continue
                    fp = quiz_packs.fingerprint({"question": item["stem"], "options": options})
                    payload = dict(item.get("payload") or {}) if isinstance(item.get("payload"), dict) else {}
                    if item.get("passage") and not payload.get("passage"):
                        payload["passage"] = str(item.get("passage") or "")
                    conn.execute(
                        "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                        "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                        "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s, %s, %s, %s, 'approved', %s) "
                        "ON CONFLICT (fingerprint) DO NOTHING",
                        (
                            fp, tid, item["stem"], _jsonb(options), _jsonb(int(item["answer"])),
                            _jsonb(item.get("explanation") or {}), _jsonb(payload),
                            _jsonb(item.get("source_ref") or {}), item.get("difficulty") or "medium",
                            item.get("cognitive") or "", int(item.get("quality") or 82),
                        ),
                    )

                for doc in source_docs_data().get("docs") or []:
                    tid = topic_ids.get(doc.get("topic"))
                    text = str(doc.get("text") or "").strip()
                    slug = str(doc.get("slug") or "").strip()
                    if not tid or not text or not slug:
                        continue
                    checksum = source_checksum(text)
                    conn.execute(
                        "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, "
                        "source_url, license, checksum, active, metadata) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s) "
                        "ON CONFLICT (slug) DO UPDATE SET topic_id = EXCLUDED.topic_id, "
                        "title = EXCLUDED.title, text = EXCLUDED.text, source_label = EXCLUDED.source_label, "
                        "source_url = EXCLUDED.source_url, license = EXCLUDED.license, "
                        "checksum = EXCLUDED.checksum, active = TRUE, metadata = EXCLUDED.metadata, "
                        "updated_at = now() "
                        "WHERE catalog.source_docs.checksum IS DISTINCT FROM EXCLUDED.checksum "
                        "OR catalog.source_docs.topic_id IS DISTINCT FROM EXCLUDED.topic_id "
                        "OR catalog.source_docs.title IS DISTINCT FROM EXCLUDED.title "
                        "OR catalog.source_docs.source_label IS DISTINCT FROM EXCLUDED.source_label "
                        "OR catalog.source_docs.source_url IS DISTINCT FROM EXCLUDED.source_url "
                        "OR catalog.source_docs.license IS DISTINCT FROM EXCLUDED.license "
                        "OR catalog.source_docs.metadata IS DISTINCT FROM EXCLUDED.metadata "
                        "OR catalog.source_docs.active IS NOT TRUE",
                        (
                            slug, tid, str(doc.get("title") or slug), text,
                            str(doc.get("source_label") or ""), str(doc.get("source_url") or ""),
                            str(doc.get("license") or ""), checksum, _jsonb(doc.get("metadata") or {}),
                        ),
                    )

                try:
                    import catalog_content

                    source_docs_by_topic: Dict[str, List[Dict[str, object]]] = {}
                    for doc in source_docs_data().get("docs") or []:
                        topic_slug = str(doc.get("topic") or "")
                        text = str(doc.get("text") or "").strip()
                        if not topic_slug or not text:
                            continue
                        source_docs_by_topic.setdefault(topic_slug, []).append({
                            "id": 0,
                            "slug": str(doc.get("slug") or ""),
                            "title": str(doc.get("title") or ""),
                            "text": text,
                            "checksum": source_checksum(text),
                            "source_label": str(doc.get("source_label") or ""),
                            "source_url": str(doc.get("source_url") or ""),
                            "license": str(doc.get("license") or ""),
                            "metadata": doc.get("metadata") or {},
                        })
                    for topic in data.get("topics") or []:
                        tid = topic_ids.get(topic.get("slug"))
                        content = topic.get("content")
                        if not tid or not isinstance(content, dict) or not content.get("sections"):
                            continue
                        topics = source_docs_by_topic.get(str(topic.get("slug") or ""), [])
                        checksum = catalog_content.docs_checksum(topic, topics)
                        source_ref = catalog_content._source_ref(topic, topics)
                        conn.execute(
                            "INSERT INTO catalog.topic_content (topic_id, title, summary, sections, "
                            "key_terms, exam_points, source_checksum, status, model, source_ref) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'ready', 'seed', %s) "
                            "ON CONFLICT (topic_id) DO NOTHING",
                            (
                                int(tid), str(content.get("title") or topic.get("title") or ""),
                                str(content.get("summary") or ""), _jsonb(content.get("sections") or []),
                                _jsonb(content.get("key_terms") or []),
                                _jsonb(content.get("exam_points") or []), checksum,
                                _jsonb(source_ref),
                            ),
                        )
                except Exception as exc:
                    print("[catalog] seed topic content failed: %r" % (exc,), flush=True)
                try:
                    import catalog_supply

                    seeded_doc_topics = sorted({
                        topic_ids[doc.get("topic")]
                        for doc in (source_docs_data().get("docs") or [])
                        if doc.get("topic") in topic_ids and str(doc.get("text") or "").strip()
                    })
                    for tid in seeded_doc_topics:
                        try:
                            with conn.transaction():
                                catalog_supply.sync_topic_points(conn, int(tid))
                        except Exception:
                            continue
                except Exception:
                    pass
                try:
                    import exam_directory

                    exam_directory.sync_static_exams(conn, force=True)
                except Exception as exc:
                    print("[catalog] exam directory sync failed: %r" % (exc,), flush=True)
        _READY.add(key)


def catalog_ready() -> bool:
    return (history_db.database_url(),) in _READY
