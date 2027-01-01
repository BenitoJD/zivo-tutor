"""Repair structured MCQ explanations and quarantine rows that still fail quality.

The deterministic option-note builder was rewritten to map each option to its
own explanation clause and the rubric now rejects duplicate, fragmented,
mislabeled or missing option notes, template explanations and exam-paper
metadata artifacts. This forward data migration repairs every approved row
that can be rebuilt from its clean core explanation and quarantines the rest.
The migration is idempotent.
"""
from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = 'p0044'
down_revision = 'p0043'
branch_labels = None
depends_on = None


def _decode(value):
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


def _item_from_row(row) -> dict:
    payload = _decode(row.get("payload"))
    payload = payload if isinstance(payload, dict) else {}
    options = _decode(row.get("options"))
    options = options if isinstance(options, list) else []
    explanation = _decode(row.get("explanation"))
    return {
        "id": int(row["id"]),
        "question_format": str(row.get("format") or "single_best"),
        "question": str(row.get("stem") or ""),
        "options": options,
        "answer": _decode(row.get("answer")),
        "explanation": explanation,
        "passage": str(payload.get("passage") or ""),
        "payload": payload,
    }


def _blocking(result: dict) -> list:
    codes = list(result.get("blocking_issues") or [])
    for code in result.get("option_note_issues") or []:
        if code not in codes:
            codes.append(code)
    return codes


def upgrade() -> None:
    import catalog_supply
    import mcq_eval

    bind = op.get_bind()
    bind.execute(text(
        "ALTER TABLE catalog.paper_answer_keys "
        "ADD COLUMN IF NOT EXISTS explanations JSONB NOT NULL DEFAULT '{}'::jsonb"
    ))
    rows = bind.execute(text(
        "SELECT id, format, stem, options, answer, explanation, payload, quality "
        "FROM catalog.items WHERE status = 'approved' ORDER BY id"
    )).mappings().all()
    for row in rows:
        item = _item_from_row(row)
        fmt = item["question_format"]
        result = mcq_eval.evaluate_item(item)
        issues = _blocking(result)
        if result.get("ready") and not issues:
            continue
        core = mcq_eval.explanation_core(item)
        rebuilt = None
        if core:
            rebuilt = catalog_supply._explanation_for_catalog(
                core, item["options"], item["answer"], fmt=fmt,
            )
            repaired_item = dict(item, explanation=rebuilt)
            repaired = mcq_eval.evaluate_item(repaired_item)
            if not repaired.get("ready") or _blocking(repaired):
                rebuilt = None
        item_id = int(row["id"])
        if rebuilt is not None:
            updated = bind.execute(text(
                "UPDATE catalog.items SET explanation = CAST(:explanation AS jsonb), "
                "updated_at = now() WHERE id = :id AND status = 'approved' RETURNING id"
            ), {
                "explanation": json.dumps(rebuilt, ensure_ascii=False),
                "id": item_id,
            }).fetchone()
            if not updated:
                continue
            issue = issues[0] if issues else "option_notes_repaired"
            note = "Repaired MCQ explanation and option notes: %s" % ", ".join(issues[:8])
            bind.execute(text(
                "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
                "before_state, after_state) VALUES (:item_id, 'rewritten', :issue, :summary, :reasoning, "
                "CAST(:before AS jsonb), CAST(:after AS jsonb))"
            ), {
                "item_id": item_id,
                "issue": issue[:120],
                "summary": note[:300],
                "reasoning": note[:1200],
                "before": json.dumps({"status": "approved", "explanation": _decode(row.get("explanation"))}),
                "after": json.dumps({"status": "approved", "explanation": rebuilt}),
            })
            continue
        updated = bind.execute(text(
            "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
            "WHERE id = :id AND status = 'approved' RETURNING id"
        ), {"id": item_id}).fetchone()
        if not updated:
            continue
        issue = issues[0] if issues else "quality_rubric"
        note = "Quarantined by deterministic MCQ quality repair: %s" % ", ".join(issues[:8])
        bind.execute(text(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (:item_id, 'quarantined', :issue, :summary, :reasoning, "
            "CAST(:before AS jsonb), CAST(:after AS jsonb))"
        ), {
            "item_id": item_id,
            "issue": issue[:120],
            "summary": note[:300],
            "reasoning": note[:1200],
            "before": json.dumps({"status": "approved", "quality": int(row.get("quality") or 0)}),
            "after": json.dumps({"status": "quarantined", "issues": issues[:12]}),
        })


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
