"""Enforce the complete MCQ quality goal on every approved catalog item.

The quality rubric now checks option notes for every option-based format
including fixed-order exam formats, requires complete sentences in notes and
takeaways, validates the full learner-facing text for markup and typography,
and treats a missing reading passage as blocking. This migration refreshes
curated seed items from ``catalog_seed.json``, rebuilds explanations and option
notes for rows that can be repaired cleanly, and quarantines rows that still
cannot meet the rubric. It is idempotent.
"""
from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = 'p0045'
down_revision = 'p0044'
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


def _seed_map() -> dict:
    import catalog_seed
    import quiz_packs

    out = {}
    for item in catalog_seed.seed_data().get("items") or []:
        if not isinstance(item, dict):
            continue
        options = [str(o) for o in item.get("options") or []]
        stem = str(item.get("stem") or item.get("question") or "")
        if not stem or not options:
            continue
        out[quiz_packs.fingerprint({"question": stem, "options": options})] = item
    return out


def upgrade() -> None:
    import catalog_supply
    import mcq_eval
    import quiz_packs

    bind = op.get_bind()
    seeds = _seed_map()
    rows = bind.execute(text(
        "SELECT id, format, stem, options, answer, explanation, payload, quality "
        "FROM catalog.items WHERE status = 'approved' ORDER BY id"
    )).mappings().all()
    for row in rows:
        item = _item_from_row(row)
        fmt = item["question_format"]
        item_id = int(row["id"])
        payload = dict(item["payload"])
        explanation = item["explanation"]
        changes = []
        seed = seeds.get(quiz_packs.fingerprint({
            "question": item["question"], "options": item["options"],
        }))
        if seed:
            seed_explanation = seed.get("explanation")
            if isinstance(seed_explanation, dict) and seed_explanation != explanation:
                explanation = json.loads(json.dumps(seed_explanation))
                changes.append("seed_explanation")
            seed_passage = str(seed.get("passage") or "").strip()
            if seed_passage and seed_passage != str(payload.get("passage") or ""):
                payload["passage"] = seed_passage
                changes.append("seed_passage")
        candidate = dict(
            item, explanation=explanation, payload=payload,
            passage=str(payload.get("passage") or ""),
        )
        result = mcq_eval.evaluate_item(candidate, require_passage=True)
        blocking = _blocking(result)
        if blocking:
            core = mcq_eval.explanation_core(candidate)
            rebuilt = None
            if core and str(payload.get("passage") or "").strip():
                rebuilt = catalog_supply._explanation_for_catalog(
                    core, item["options"], item["answer"], fmt=fmt, stem=item["question"],
                )
                repaired = dict(candidate, explanation=rebuilt)
                checked = mcq_eval.evaluate_item(repaired, require_passage=True)
                if checked.get("ready") and not _blocking(checked):
                    explanation = rebuilt
                    candidate = repaired
                    changes.append("rebuilt_explanation")
                    blocking = []
        if blocking:
            updated = bind.execute(text(
                "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                "WHERE id = :id AND status = 'approved' RETURNING id"
            ), {"id": item_id}).fetchone()
            if not updated:
                continue
            issue = blocking[0]
            note = "Quarantined by complete MCQ quality goal: %s" % ", ".join(blocking[:8])
            bind.execute(text(
                "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
                "before_state, after_state) VALUES (:item_id, 'quarantined', :issue, :summary, "
                ":reasoning, CAST(:before AS jsonb), CAST(:after AS jsonb))"
            ), {
                "item_id": item_id,
                "issue": issue[:120],
                "summary": note[:300],
                "reasoning": note[:1200],
                "before": json.dumps({
                    "status": "approved",
                    "quality": int(row.get("quality") or 0),
                    "explanation": _decode(row.get("explanation")),
                }, ensure_ascii=False),
                "after": json.dumps({
                    "status": "quarantined", "issues": blocking[:12],
                }, ensure_ascii=False),
            })
            continue
        if not changes:
            continue
        updated = bind.execute(text(
            "UPDATE catalog.items SET explanation = CAST(:explanation AS jsonb), "
            "payload = CAST(:payload AS jsonb), updated_at = now() "
            "WHERE id = :id AND status = 'approved' RETURNING id"
        ), {
            "explanation": json.dumps(explanation, ensure_ascii=False),
            "payload": json.dumps(payload, ensure_ascii=False),
            "id": item_id,
        }).fetchone()
        if not updated:
            continue
        issue = changes[0]
        note = "Repaired approved MCQ for the complete quality goal: %s" % ", ".join(changes)
        bind.execute(text(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (:item_id, 'rewritten', :issue, :summary, "
            ":reasoning, CAST(:before AS jsonb), CAST(:after AS jsonb))"
        ), {
            "item_id": item_id,
            "issue": issue[:120],
            "summary": note[:300],
            "reasoning": note[:1200],
            "before": json.dumps({
                "status": "approved",
                "explanation": _decode(row.get("explanation")),
                "passage": str(_decode(row.get("payload")).get("passage") or "")
                if isinstance(_decode(row.get("payload")), dict) else "",
            }, ensure_ascii=False),
            "after": json.dumps({
                "status": "approved",
                "explanation": explanation,
                "passage": str(payload.get("passage") or ""),
            }, ensure_ascii=False),
        })


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
