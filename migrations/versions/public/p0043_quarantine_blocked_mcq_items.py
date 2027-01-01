"""Quarantine approved MCQ rows that fail the deterministic quality rubric.

The quality rubric rejects generic template explanations, OCR-garbled options,
nested next questions, answer-length cues and invalid answer shapes. Existing
approved rows were published before those gates existed; this forward data
migration audits them once and moves blocked rows to ``quarantined`` so they
leave every practice pool. The migration is idempotent.
"""
from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = 'p0043'
down_revision = 'p0042'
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


def upgrade() -> None:
    import mcq_eval

    bind = op.get_bind()
    rows = bind.execute(text(
        "SELECT id, format, stem, options, answer, explanation, payload "
        "FROM catalog.items WHERE status = 'approved' ORDER BY id"
    )).mappings().all()
    for row in rows:
        payload = _decode(row.get("payload"))
        payload = payload if isinstance(payload, dict) else {}
        options = _decode(row.get("options"))
        options = options if isinstance(options, list) else []
        item = {
            "id": int(row["id"]),
            "question_format": str(row.get("format") or "single_best"),
            "question": str(row.get("stem") or ""),
            "options": options,
            "answer": _decode(row.get("answer")),
            "explanation": _decode(row.get("explanation")),
            "passage": str(payload.get("passage") or ""),
            "payload": payload,
        }
        result = mcq_eval.evaluate_item(item)
        issues = list(result.get("blocking_issues") or [])
        if not issues:
            continue
        item_id = int(row["id"])
        updated = bind.execute(text(
            "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
            "WHERE id = :id AND status = 'approved' RETURNING id"
        ), {"id": item_id}).fetchone()
        if not updated:
            continue
        note = "Quarantined by deterministic MCQ quality rubric: %s" % ", ".join(issues[:8])
        bind.execute(text(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (:item_id, 'quarantined', :issue, :summary, :reasoning, "
            "CAST(:before AS jsonb), CAST(:after AS jsonb))"
        ), {
            "item_id": item_id,
            "issue": issues[0][:120],
            "summary": note[:300],
            "reasoning": note[:1200],
            "before": json.dumps({"status": "approved"}),
            "after": json.dumps({"status": "quarantined", "issues": issues[:12]}),
        })


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
