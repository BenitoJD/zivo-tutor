#!/usr/bin/env python3
"""Audit and quarantine approved catalog MCQs that fail the quality rubric.

Examples:
  python scripts/clean_mcq_catalog.py            # dry run report
  python scripts/clean_mcq_catalog.py --apply    # quarantine blocked rows
  python scripts/clean_mcq_catalog.py --json --limit 500

Quarantined rows keep their data and revision record but are excluded from
approved practice pools, so a bad option can never be served again.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcq_eval  # noqa: E402

REPORTER = "quality_rubric"


def _row_item(row: Dict[str, Any]) -> Dict[str, Any]:
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return {
        "id": int(row.get("id") or 0),
        "question_format": str(row.get("format") or "single_best"),
        "question": str(row.get("stem") or ""),
        "options": row.get("options") if isinstance(row.get("options"), list) else [],
        "answer": row.get("answer"),
        "explanation": row.get("explanation"),
        "passage": str(payload.get("passage") or ""),
        "payload": payload,
    }


def audit_catalog(conn: Any, *, limit: int = 5000) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT id, format, stem, options, answer, explanation, payload "
        "FROM catalog.items WHERE status = 'approved' ORDER BY id LIMIT %s",
        (int(limit),),
    ).fetchall()
    ready: List[int] = []
    blocked: List[Dict[str, Any]] = []
    issue_counts: Counter = Counter()
    for row in rows:
        data = dict(row)
        item = _row_item(data)
        result = mcq_eval.evaluate_item(item, require_passage=True)
        if result.get("blocking_issues"):
            blocked.append({
                "id": int(data["id"]),
                "issues": list(result.get("blocking_issues") or []),
                "score": int(result.get("score") or 0),
                "stem": str(data.get("stem") or "")[:180],
            })
            for code in result.get("blocking_issues") or []:
                issue_counts[code] += 1
        else:
            ready.append(int(data["id"]))
    return {
        "checked": len(rows),
        "ready": len(ready),
        "blocked": len(blocked),
        "issue_counts": dict(sorted(issue_counts.items())),
        "blocked_items": blocked,
    }


def quarantine_items(conn: Any, blocked: List[Dict[str, Any]]) -> int:
    changed = 0
    for entry in blocked:
        item_id = int(entry["id"])
        issues = list(entry.get("issues") or [])
        reason = issues[0] if issues else "quality_rubric"
        before_row = conn.execute(
            "SELECT status, quality FROM catalog.items WHERE id = %s", (item_id,)
        ).fetchone()
        if not before_row or str(before_row.get("status")) != "approved":
            continue
        updated = conn.execute(
            "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
            "WHERE id = %s AND status = 'approved' RETURNING id",
            (item_id,),
        ).fetchone()
        if not updated:
            continue
        changed += 1
        note = "Quarantined by deterministic MCQ quality rubric: %s" % ", ".join(issues[:8])
        report_row = conn.execute(
            "INSERT INTO catalog.item_reports (item_id, reason_code, note, reporter_ref, status, resolution) "
            "VALUES (%s, 'quality_rubric', %s, %s, 'confirmed', 'quarantined') RETURNING id",
            (item_id, note[:500], REPORTER),
        ).fetchone()
        report_id = int(report_row["id"]) if report_row else None
        conn.execute(
            "INSERT INTO catalog.item_revisions (item_id, report_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (%s, %s, 'quarantined', %s, %s, %s, %s, %s)",
            (
                item_id, report_id, reason[:120], note[:300], note[:1200],
                json.dumps({
                    "status": str(before_row.get("status") or ""),
                    "quality": int(before_row.get("quality") or 0),
                }),
                json.dumps({"status": "quarantined", "issues": issues[:12]}),
            ),
        )
    return changed


def repair_items(conn: Any, blocked: List[Dict[str, Any]]) -> tuple:
    """Rebuild clean explanations first, returning (repaired, remaining)."""
    import catalog_supply
    import history_db

    repaired = 0
    remaining: List[Dict[str, Any]] = []
    for entry in blocked:
        item_id = int(entry["id"])
        row = conn.execute(
            "SELECT id, format, stem, options, answer, explanation, payload "
            "FROM catalog.items WHERE id = %s AND status = 'approved'", (item_id,)
        ).fetchone()
        if not row:
            continue
        data = dict(row)
        item = _row_item(data)
        fmt = item["question_format"]
        core = mcq_eval.explanation_core(item)
        rebuilt = None
        if core and str(item.get("passage") or "").strip():
            rebuilt = catalog_supply._explanation_for_catalog(
                core, item["options"], item["answer"], fmt=fmt, stem=item["question"],
            )
            checked = mcq_eval.evaluate_item(
                dict(item, explanation=rebuilt), require_passage=True,
            )
            if not checked.get("ready") or checked.get("blocking_issues"):
                rebuilt = None
        if rebuilt is None:
            remaining.append(entry)
            continue
        updated = conn.execute(
            "UPDATE catalog.items SET explanation = %s, updated_at = now() "
            "WHERE id = %s AND status = 'approved' RETURNING id",
            (history_db._jsonb(rebuilt), item_id),
        ).fetchone()
        if not updated:
            continue
        repaired += 1
        issues = list(entry.get("issues") or ["quality_rubric"])
        note = "Rebuilt explanation and option notes for the MCQ quality goal: %s" % ", ".join(issues[:8])
        conn.execute(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (%s, 'rewritten', %s, %s, %s, %s, %s)",
            (
                item_id, issues[0][:120], note[:240], note[:1200],
                history_db._jsonb({"status": "approved", "explanation": data.get("explanation")}),
                history_db._jsonb({"status": "approved", "explanation": rebuilt}),
            ),
        )
    return repaired, remaining


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="quarantine blocked approved items")
    parser.add_argument("--database-url", default=os.environ.get("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor"))
    parser.add_argument("--limit", type=int, default=5000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    os.environ["ZIVO_DATABASE_URL"] = args.database_url
    import history_db

    try:
        history_db.init_db()
    except Exception:
        pass
    with history_db._raw_connect("public") as conn:
        report = audit_catalog(conn, limit=int(args.limit))
        changed = 0
        repaired = 0
        if args.apply and report["blocked_items"]:
            with conn.transaction():
                repaired, remaining = repair_items(conn, report["blocked_items"])
                changed = quarantine_items(conn, remaining)
        report["repaired"] = repaired
        report["quarantined"] = changed
        report["applied"] = bool(args.apply)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            "MCQ catalog audit: %d checked | %d ready | %d blocked | %d repaired | %d quarantined%s"
            % (
                report["checked"], report["ready"], report["blocked"], report["repaired"],
                report["quarantined"],
                "" if args.apply else " (dry run; use --apply)",
            )
        )
        if report["issue_counts"]:
            print("  blocking issues: %s" % json.dumps(report["issue_counts"], sort_keys=True))
        for entry in report["blocked_items"][:12]:
            print("  - id %s | %s | %s" % (entry["id"], ",".join(entry["issues"]), entry["stem"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
