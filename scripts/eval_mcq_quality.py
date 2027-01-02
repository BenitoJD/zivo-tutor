#!/usr/bin/env python3
"""Run the deterministic MCQ quality rubric over golden fixtures or the catalog DB.

Examples:
  python scripts/eval_mcq_quality.py
  python scripts/eval_mcq_quality.py --fixture qa_fixtures/mcq_quality_eval.json --json
  python scripts/eval_mcq_quality.py --db --limit 500 --require-passage
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcq_eval  # noqa: E402

DEFAULT_FIXTURE = ROOT / "qa_fixtures" / "mcq_quality_eval.json"


def load_fixture(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("cases"), list):
        return data
    if isinstance(data, list):
        return {"name": path.name, "cases": data}
    raise ValueError("fixture must be a list or an object with a cases list")


def load_db_items(limit: int) -> List[Dict[str, Any]]:
    os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor")
    import history_db

    try:
        history_db.init_db()
    except Exception:
        pass
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            "SELECT id, format, stem, options, answer, explanation, payload "
            "FROM catalog.items WHERE status = 'approved' ORDER BY id DESC LIMIT %s",
            (int(limit),),
        ).fetchall()
    items: List[Dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        items.append({
            "id": int(data.get("id") or 0),
            "question_format": str(data.get("format") or "single_best"),
            "question": str(data.get("stem") or ""),
            "options": data.get("options") if isinstance(data.get("options"), list) else [],
            "answer": data.get("answer"),
            "explanation": data.get("explanation"),
            "passage": str(payload.get("passage") or ""),
            "payload": payload,
        })
    return items


def print_fixture_report(report: Dict[str, Any]) -> None:
    print("MCQ quality evaluation fixture: %d passed, %d failed" % (
        int(report.get("passed") or 0), int(report.get("failed") or 0),
    ))
    summary = report.get("summary") or {}
    print("  average score: %s | ready: %s | grades: %s" % (
        summary.get("average_score"), summary.get("ready"), summary.get("grades"),
    ))
    if summary.get("issues"):
        print("  issues: %s" % json.dumps(summary["issues"], sort_keys=True))
    for entry in report.get("cases") or []:
        if not entry.get("passed"):
            result = entry.get("result") or {}
            print("  FAIL %s: %s | issues=%s score=%s" % (
                entry.get("id"), "; ".join(entry.get("mismatches") or []),
                result.get("issues"), result.get("score"),
            ))


def print_db_report(summary: Dict[str, Any], results: List[Dict[str, Any]]) -> None:
    print("MCQ quality evaluation summary: %d items | ready %d (%.1f%%) | average %.1f" % (
        int(summary.get("count") or 0), int(summary.get("ready") or 0),
        100.0 * float(summary.get("ready_rate") or 0.0),
        float(summary.get("average_score") or 0.0),
    ))
    print("  grades: %s" % json.dumps(summary.get("grades") or {}, sort_keys=True))
    print("  dimensions: %s" % json.dumps(summary.get("dimensions") or {}, sort_keys=True))
    print("  blocking issues: %s" % json.dumps(summary.get("blocking_issues") or {}, sort_keys=True))
    print("  answer balance: %s" % json.dumps(summary.get("answer_balance") or {}, sort_keys=True))
    print("  formats: %s" % json.dumps(summary.get("by_format") or {}, sort_keys=True))
    flagged = [r for r in results if r.get("blocking_issues")]
    if flagged:
        print("  top flagged items:")
        for result in flagged[:10]:
            print("    - %s" % json.dumps({
                "index": result.get("index"), "id": result.get("id"),
                "format": result.get("format"), "score": result.get("score"),
                "issues": result.get("blocking_issues"),
            }, sort_keys=True))


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", default=str(DEFAULT_FIXTURE), help="golden fixture JSON path")
    parser.add_argument("--db", action="store_true", help="evaluate approved catalog.items from the DB")
    parser.add_argument("--limit", type=int, default=200, help="maximum DB items to evaluate")
    parser.add_argument("--require-passage", action="store_true", help="treat a missing passage as blocking")
    parser.add_argument("--explanation-min-words", type=int, default=8)
    parser.add_argument("--strict", action="store_true",
                        help="DB mode: exit nonzero unless every approved item is ready with no blocking issue")
    parser.add_argument("--json", action="store_true", help="print the full JSON report")
    args = parser.parse_args(argv)

    if args.db:
        items = load_db_items(args.limit)
        summary = mcq_eval.evaluate_items(
            items, require_passage=bool(args.require_passage),
            explanation_min_words=int(args.explanation_min_words),
            )
        results = []
        for idx, item in enumerate(items):
            result = mcq_eval.evaluate_item(
                item, require_passage=bool(args.require_passage),
                explanation_min_words=int(args.explanation_min_words),
            )
            result["index"] = idx
            result["id"] = item.get("id")
            results.append(result)
        if args.json:
            print(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2))
        else:
            print_db_report(summary, results)
        if args.strict:
            ok = bool(summary.get("count")) and summary.get("ready") == summary.get("count") and not summary.get("blocking_issues")
            return 0 if ok else 1
        return 0

    fixture_path = Path(args.fixture)
    if not fixture_path.is_absolute():
        fixture_path = ROOT / fixture_path
    data = load_fixture(fixture_path)
    report = mcq_eval.run_fixture(data.get("cases") or [])
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_fixture_report(report)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
