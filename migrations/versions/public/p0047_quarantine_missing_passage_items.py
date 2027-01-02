"""Quarantine any approved MCQ that still lacks a reading passage.

The passage-first contract makes a validated reading passage mandatory for
every approved catalog row. This forward guard runs after the previous-year
passage backfill so no approved row can be served or pass deploy verification
without its passage. It is idempotent.
"""
from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = 'p0047'
down_revision = 'p0046'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(text(
        "SELECT id, format, stem, payload, explanation "
        "FROM catalog.items WHERE status = 'approved' "
        "AND COALESCE(payload->>'passage', '') = '' ORDER BY id"
    )).mappings().all()
    for row in rows:
        item_id = int(row["id"])
        payload = row.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {}
        payload = payload if isinstance(payload, dict) else {}
        updated = bind.execute(text(
            "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
            "WHERE id = :id AND status = 'approved' RETURNING id"
        ), {"id": item_id}).fetchone()
        if not updated:
            continue
        note = "Quarantined because the approved MCQ has no reading passage."
        has_explanation = bool(
            (row.get("explanation") or {}) if isinstance(row.get("explanation"), dict) else row.get("explanation")
        )
        bind.execute(text(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (:item_id, 'quarantined', 'passage_missing', "
            ":summary, :reasoning, CAST(:before AS jsonb), CAST(:after AS jsonb))"
        ), {
            "item_id": item_id,
            "summary": note,
            "reasoning": "Missing reading passage after the previous-year passage backfill.",
            "before": json.dumps({
                "status": "approved",
                "format": str(row.get("format") or "single_best"),
                "stem": str(row.get("stem") or "")[:200],
                "has_explanation": bool(has_explanation),
            }, ensure_ascii=False),
            "after": json.dumps({
                "status": "quarantined", "issues": ["passage_missing"],
            }, ensure_ascii=False),
        })


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
