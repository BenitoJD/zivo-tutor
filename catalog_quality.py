#!/usr/bin/env python3
"""Self-contained question audit and durable in-place catalog remediation.

Approved catalog items are checked for questions or explanations that depend on
material the learner cannot see (the source chunk, a passage, a reference book,
a textbook, a chapter, an extract or similar). Clean explanations are repaired
deterministically. Stem or option defects become internal quality-audit reports
that the durable report_triage repair agent fixes in place.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Dict, List, Optional

import flags
import history_db
import mcq_standalone

AUDIT_REPORTER = "quality_audit"
PIPELINE_AUDIT = "catalog.quality_audit"
DEFAULT_PER_TICK = 16

_REARRANGEMENT_SQL_RE = (
    r"parts?[[:space:]]+of[[:space:]]+a[[:space:]]+sentence"
    r"|jumbled[[:space:]]+order"
    r"|meaningful[[:space:]]+(and[[:space:]]+coherent[[:space:]]+)?(sentence|paragraph)"
    r"|arrange[[:space:]]+the[[:space:]]+(parts|sentences)"
    r"|sentence[[:space:]]+rearrangement"
    r"|para[- ]?jumble"
)
_ARTIFACT_SQL_RE = (
    r"\(\s*\+\s*[0-9]+(?:\.[0-9]+)?\s*(?:marks?)?\s*[,/]\s*-\s*"
    r"[0-9]+(?:\.[0-9]+)?(?:/[0-9]+)?\s*(?:marks?)?\s*\)"
    r"|\(\s*[0-9]+(?:\.[0-9]+)?\s*marks?\s*\)"
    r"|\[\s*[0-9]+(?:\.[0-9]+)?\s*marks?\s*\]"
    r"|[a-e][.)][[:space:]]+[^[:space:]]+[[:space:]]+[b-e][.)][[:space:]]"
    r"|" + _REARRANGEMENT_SQL_RE
)

_COARSE_RE = (
    r"source|passage|textbook|reference|chapter|extract|excerpt|article|document|"
    r"chunk|material|notes|reading|author|according to|as stated|given above|"
    r"table above|table below|data given|following passage|figure|diagram|the book|reply"
)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def audit_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_QUALITY_AUDIT", False)


def audit_per_tick() -> int:
    return _env_int("ZIVO_CATALOG_QUALITY_REPAIR_PER_TICK", DEFAULT_PER_TICK, 0, 20)


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _explanation_parts(payload: Any) -> List[str]:
    if isinstance(payload, dict):
        parts = [str(payload.get("core") or ""), str(payload.get("takeaway") or "")]
        notes = payload.get("option_notes")
        if isinstance(notes, list):
            parts.extend(str(n or "") for n in notes)
        return [p for p in parts if p.strip()]
    return [str(payload)] if str(payload or "").strip() else []


def _deterministic_artifact_fix(conn: Any, row: Dict[str, Any]) -> bool:
    """Strip safe scoring annotations from stem/options without an LLM call."""
    audit = audit_item(row)
    if not _has_issue(audit) or audit.get("explanation"):
        return False
    stem_codes = list(audit.get("stem") or [])
    option_codes = list(audit.get("options") or [])
    all_codes = stem_codes + option_codes
    if not all_codes or any("scoring_artifact" not in code for code in all_codes):
        return False
    stem = str(row.get("stem") or "")
    options = [str(o) for o in (row.get("options") if isinstance(row.get("options"), list) else [])]
    new_stem = mcq_standalone.strip_scoring_annotations(stem)
    new_options = [mcq_standalone.strip_scoring_annotations(o) for o in options]
    if new_stem == stem and new_options == options:
        return False
    cleaned = dict(row)
    cleaned["stem"] = new_stem
    cleaned["options"] = new_options
    if _has_issue(audit_item(cleaned)):
        return False
    import mcq_formats

    fmt = str(row.get("format") or "single_best").strip().lower()
    answer = row.get("answer")
    explanation = row.get("explanation")
    if isinstance(explanation, dict):
        core = str(explanation.get("core") or "")
    else:
        core = str(explanation or "")
    clean, err = mcq_formats.validate_item(
        {"question": new_stem, "options": new_options, "answer": answer, "explanation": core},
        fmt, option_count=len(new_options),
    )
    if clean is None:
        return False
    conn.execute(
        "UPDATE catalog.items SET stem = %s, options = %s, updated_at = now() "
        "WHERE id = %s AND status = 'approved'",
        (new_stem, _jsonb(new_options), int(row["id"])),
    )
    before = {"status": "approved", "stem": stem, "options": options}
    after = {"status": "approved", "stem": new_stem, "options": new_options}
    _record_revision(
        conn, item_id=int(row["id"]), action="rewritten", issue="scoring_artifact",
        summary="Removed scoring marks from the question text.", before=before, after=after,
    )
    return True


def _explanation_issues(payload: Any, fmt: str) -> List[str]:
    issues: List[str] = []
    for part in _explanation_parts(payload):
        issue = mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
        if issue and issue not in issues:
            issues.append(issue)
    return issues


def audit_item(item: Dict[str, Any]) -> Dict[str, List[str]]:
    fmt = str(item.get("format") or "single_best").strip().lower()
    stem = str(item.get("stem") or "")
    options = item.get("options") if isinstance(item.get("options"), list) else []
    stem_codes: List[str] = []
    stem_issue = mcq_standalone.standalone_issue(stem, role="stem", format_id=fmt)
    if stem_issue:
        stem_codes.append(stem_issue)
    option_codes: List[str] = []
    for idx, option in enumerate(options):
        issue = mcq_standalone.standalone_issue(str(option or ""), role="option", format_id=fmt)
        if issue:
            option_codes.append("option_%d:%s" % (idx, issue))
    structure_issue = mcq_standalone.item_structure_issue(item)
    if structure_issue:
        option_codes.append("structure:" + structure_issue)
    return {
        "stem": stem_codes,
        "options": option_codes,
        "explanation": _explanation_issues(item.get("explanation"), fmt),
    }


def _has_issue(audit: Dict[str, List[str]]) -> bool:
    return bool(audit.get("stem") or audit.get("options") or audit.get("explanation"))


def _coarse_candidates(conn: Any, *, limit: int = 2000) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, topic_id, format, stem, options, answer, explanation, source_ref, "
        "payload, status, quality, fingerprint FROM catalog.items "
        "WHERE status = 'approved' AND ("
        "stem ~* %s OR options::text ~* %s OR explanation::text ~* %s "
        "OR stem ~* %s OR options::text ~* %s OR explanation::text ~* %s) "
        "ORDER BY (stem ~* %s OR options::text ~* %s OR explanation::text ~* %s) DESC, "
        "id DESC LIMIT %s",
        (_COARSE_RE, _COARSE_RE, _COARSE_RE,
         _ARTIFACT_SQL_RE, _ARTIFACT_SQL_RE, _ARTIFACT_SQL_RE,
         _ARTIFACT_SQL_RE, _ARTIFACT_SQL_RE, _ARTIFACT_SQL_RE,
         int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def scan_self_contained(conn: Any, *, limit: int = 2000) -> Dict[str, Any]:
    """Read-only audit summary over approved catalog items."""
    candidates = _coarse_candidates(conn, limit=limit)
    counts: Dict[str, int] = {}
    sample: List[Dict[str, Any]] = []
    clean = 0
    for row in candidates:
        audit = audit_item(row)
        if not _has_issue(audit):
            clean += 1
            continue
        codes = list(audit.get("stem") or [])
        codes.extend(audit.get("options") or [])
        codes.extend("explanation:" + c for c in (audit.get("explanation") or []))
        for code in codes:
            counts[code] = int(counts.get(code) or 0) + 1
        if len(sample) < 40:
            sample.append({
                "id": int(row["id"]),
                "stem": str(row.get("stem") or "")[:160],
                "codes": codes[:6],
            })
    return {
        "ok": True,
        "scanned": len(candidates),
        "clean": clean,
        "flagged": len(candidates) - clean,
        "codes": counts,
        "sample": sample,
    }


def _revision_table_exists(conn: Any) -> bool:
    row = conn.execute("SELECT to_regclass('catalog.item_revisions') AS name").fetchone()
    return bool(row and row.get("name"))


def _record_revision(conn: Any, *, item_id: int, action: str, issue: str,
                     summary: str, before: Dict[str, Any], after: Dict[str, Any]) -> None:
    if not _revision_table_exists(conn):
        return
    conn.execute(
        "INSERT INTO catalog.item_revisions (item_id, report_id, task_id, action, issue, confidence, "
        "summary, reasoning, model, before_state, after_state) "
        "VALUES (%s, NULL, NULL, %s, %s, 1.0, %s, %s, 'deterministic', %s, %s)",
        (
            int(item_id), action, issue, summary[:240], summary[:1000],
            _jsonb(before), _jsonb(after),
        ),
    )


def _deterministic_explanation_fix(conn: Any, row: Dict[str, Any]) -> bool:
    """Repair an explanation-only defect without an LLM call when the core is clean."""
    import catalog_supply
    import mcq_formats

    audit = audit_item(row)
    if audit.get("stem") or audit.get("options") or not audit.get("explanation"):
        return False
    fmt = str(row.get("format") or "single_best").strip().lower()
    explanation = row.get("explanation")
    options = [str(o) for o in (row.get("options") if isinstance(row.get("options"), list) else [])]
    answer = row.get("answer")
    kind = mcq_formats.answer_kind(fmt)
    if kind == "numeric":
        if not options or mcq_formats.numeric_answer(answer) is None:
            return False
    else:
        indices = mcq_formats.answer_indices(answer)
        if not options or not indices or any(not 0 <= idx < len(options) for idx in indices):
            return False
    core = str(explanation.get("core") or "") if isinstance(explanation, dict) else str(explanation or "")
    clean_core = mcq_standalone.strip_source_attribution(core)
    if len(clean_core) < 15:
        return False
    if mcq_standalone.standalone_issue(clean_core, role="explanation", format_id=fmt):
        return False
    rebuilt = catalog_supply._explanation_for_catalog(clean_core, options, answer, fmt=fmt)
    if _explanation_issues(rebuilt, fmt):
        return False
    parts = _explanation_parts(rebuilt)
    if not parts or max(len(p) for p in parts) < 15:
        return False
    conn.execute(
        "UPDATE catalog.items SET explanation = %s, updated_at = now() WHERE id = %s AND status = 'approved'",
        (_jsonb(rebuilt), int(row["id"])),
    )
    before = {"status": "approved", "stem": str(row.get("stem") or ""),
              "explanation": explanation if isinstance(explanation, dict) else {"core": str(explanation or "")}}
    after = {"status": "approved", "stem": str(row.get("stem") or ""), "explanation": rebuilt}
    _record_revision(
        conn, item_id=int(row["id"]), action="rewritten", issue="self_contained_explanation",
        summary="Rewrote explanation without source or passage references.", before=before, after=after,
    )
    return True


def _audit_signature(row: Dict[str, Any], codes: List[str]) -> str:
    explanation = row.get("explanation")
    core = str(explanation.get("core") or "") if isinstance(explanation, dict) else str(explanation or "")
    payload = "|".join([
        str(row.get("id") or ""), str(row.get("stem") or ""),
        "|".join(str(o) for o in (row.get("options") or [])), core, ",".join(codes),
    ])
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _audit_report_exists(conn: Any, item_id: int, signature: str) -> bool:
    row = conn.execute(
        "SELECT 1 AS hit FROM catalog.item_reports WHERE item_id = %s AND reporter_ref = %s "
        "AND note LIKE %s LIMIT 1",
        (int(item_id), AUDIT_REPORTER, "%sig=" + signature + "%"),
    ).fetchone()
    return bool(row)


def _active_repair_exists(conn: Any, item_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 AS hit FROM catalog.agent_tasks WHERE kind = 'report_triage' "
        "AND status IN ('queued', 'submitted', 'running') "
        "AND COALESCE((target->>'item_id')::bigint, 0) = %s LIMIT 1",
        (int(item_id),),
    ).fetchone()
    if row:
        return True
    row = conn.execute(
        "SELECT 1 AS hit FROM catalog.item_reports WHERE item_id = %s AND status = 'open' LIMIT 1",
        (int(item_id),),
    ).fetchone()
    return bool(row)


def _enqueue_audit_repair(conn: Any, row: Dict[str, Any], codes: List[str]) -> Optional[int]:
    import catalog_ops

    item_id = int(row["id"])
    if _active_repair_exists(conn, item_id):
        return None
    signature = _audit_signature(row, codes)
    if _audit_report_exists(conn, item_id, signature):
        return None
    note = (
        "Automated completeness audit (%s) sig=%s. Rewrite the question, options and "
        "explanation as complete self-contained exam content with no scoring marks or metadata, "
        "no nested option labels and no reference to the source, passage, book, extract or any "
        "material the learner cannot see."
        % (", ".join(codes[:8]), signature)
    )[:500]
    report = conn.execute(
        "INSERT INTO catalog.item_reports (item_id, reason_code, note, reporter_ref, status) "
        "VALUES (%s, 'unclear', %s, %s, 'open') RETURNING id",
        (item_id, note, AUDIT_REPORTER),
    ).fetchone()
    report_id = int(report["id"])
    conn.execute(
        "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
        "WHERE id = %s AND status = 'approved'",
        (item_id,),
    )
    task = catalog_ops.enqueue_task(
        kind="report_triage",
        target={"report_id": report_id, "item_id": item_id, "reason_code": "unclear"},
        priority=95,
        dedupe_key="report:%d" % report_id,
        conn=conn,
    )
    return int(task["id"])


def _verbal_fallback_topic(conn: Any) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT t.id, t.slug FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE t.slug = 'previous-year-verbal-ability' AND s.slug = 'verbal-ability' LIMIT 1"
    ).fetchone()
    if row:
        return dict(row)
    subject = conn.execute(
        "SELECT id FROM catalog.subjects WHERE slug = 'verbal-ability' LIMIT 1"
    ).fetchone()
    if not subject:
        return None
    row = conn.execute(
        "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
        "VALUES ('previous-year-verbal-ability', 'Verbal Ability Previous Year Questions', %s, "
        "'Previous year exam questions for Verbal Ability.', 'active', 900) "
        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, subject_id = EXCLUDED.subject_id "
        "RETURNING id, slug",
        (int(subject["id"]),),
    ).fetchone()
    return dict(row) if row else None


def retopic_verbal_previous_year(conn: Any) -> int:
    """Move valid verbal previous-year rearrangement items out of unrelated subjects."""
    rows = conn.execute(
        "SELECT i.id, i.topic_id, i.stem, i.options, i.source_ref, "
        "t.slug AS topic_slug, s.slug AS subject_slug "
        "FROM catalog.items i "
        "JOIN catalog.topics t ON t.id = i.topic_id "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE i.status = 'approved' AND i.source_ref->>'kind' = 'previous_year' "
        "AND s.slug <> 'verbal-ability' AND i.stem ~* %s ORDER BY i.id DESC LIMIT 200",
        (_REARRANGEMENT_SQL_RE,),
    ).fetchall()
    moved = 0
    fallback = None
    for raw in rows:
        row = dict(raw)
        if mcq_standalone.item_structure_issue(row) is not None:
            continue
        if fallback is None:
            fallback = _verbal_fallback_topic(conn)
        if not fallback or int(fallback["id"]) == int(row["topic_id"]):
            continue
        before = {
            "topic_id": int(row["topic_id"]),
            "topic_slug": str(row.get("topic_slug") or ""),
            "subject_slug": str(row.get("subject_slug") or ""),
        }
        after = {
            "topic_id": int(fallback["id"]),
            "topic_slug": str(fallback.get("slug") or ""),
            "subject_slug": "verbal-ability",
        }
        conn.execute(
            "UPDATE catalog.items SET topic_id = %s, updated_at = now() "
            "WHERE id = %s AND status = 'approved'",
            (int(fallback["id"]), int(row["id"])),
        )
        _record_revision(
            conn, item_id=int(row["id"]), action="rewritten", issue="verbal_topic_routing",
            summary="Moved a verbal previous-year item to the verbal ability topic.",
            before=before, after=after,
        )
        moved += 1
    return moved


def plan_audit_repairs(conn: Any) -> Dict[str, Any]:
    """Fix clean explanation defects and queue durable repairs for flagged items."""
    out: Dict[str, Any] = {
        "enabled": audit_enabled(), "scanned": 0, "fixed": 0,
        "enqueued": 0, "skipped": 0, "flagged": 0, "remaining": 0,
        "retopiced": 0,
    }
    if not out["enabled"]:
        return out
    per_tick = audit_per_tick()
    rows = _coarse_candidates(conn)
    out["scanned"] = len(rows)
    per_tick_used = 0
    for row in rows:
        audit = audit_item(row)
        if not _has_issue(audit):
            continue
        item_id = int(row["id"])
        codes = list(audit.get("stem") or [])
        codes.extend(audit.get("options") or [])
        codes.extend("explanation:" + c for c in (audit.get("explanation") or []))
        if not audit.get("stem") and not audit.get("options") and audit.get("explanation"):
            if _deterministic_explanation_fix(conn, row):
                out["fixed"] += int(1)
                continue
        if audit.get("stem") or audit.get("options"):
            if _deterministic_artifact_fix(conn, row):
                out["fixed"] += int(1)
                continue
        out["flagged"] += int(1)
        if per_tick_used >= per_tick:
            out["remaining"] += int(1)
            continue
        task_id = _enqueue_audit_repair(conn, row, codes)
        if task_id is None:
            out["skipped"] += int(1)
        else:
            out["enqueued"] += int(1)
            per_tick_used += int(1)
    out["retopiced"] = retopic_verbal_previous_year(conn)
    return out
