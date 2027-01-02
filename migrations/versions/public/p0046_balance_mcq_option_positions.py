"""Rebalance stored option positions for shuffleable approved MCQs.

Publication now randomizes option order for shuffleable formats, but rows
published before that fix still carry skewed correct-answer positions. This
migration shuffles eligible approved rows with balanced target positions,
remaps multi-select keys and parallel option notes, skips items referenced by
unanswered practice session snapshots, and records one audit revision per
changed item. It does not alter fixed-order exam formats.
"""
from __future__ import annotations

import json
import random

from alembic import op
from sqlalchemy import text

revision = 'p0046'
down_revision = 'p0045'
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


def _busy_item_ids(bind) -> set:
    import history_db

    busy = set()
    schemas = ["public"]
    try:
        rows = bind.execute(text(
            "SELECT DISTINCT user_schema FROM public.auth_users ORDER BY user_schema"
        )).mappings().all()
        for row in rows:
            schema = str(row.get("user_schema") or "")
            if schema and schema not in schemas and schema.replace("_", "").isalnum():
                schemas.append(schema)
    except Exception:
        pass
    for schema in schemas:
        try:
            with history_db._raw_connect(schema) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT catalog_item_id FROM prep_session_items "
                    "WHERE answered_at IS NULL"
                ).fetchall()
                for row in rows:
                    item_id = row.get("catalog_item_id")
                    if item_id:
                        busy.add(int(item_id))
        except Exception:
            continue
    return busy


def _balanced_shuffle(fmt: str, options: list, answer, explanation, target_idx, rng):
    import mcq_formats

    item = {
        "question_format": fmt, "format": fmt,
        "options": list(options), "answer": answer, "explanation": explanation,
    }
    shuffled = mcq_formats.shuffle_item_options(item, rng=rng)
    kind = mcq_formats.answer_kind(fmt)
    if kind == "single" and target_idx is not None and isinstance(shuffled.get("answer"), int):
        current = int(shuffled["answer"])
        opts = list(shuffled.get("options") or [])
        if 0 <= current < len(opts) and 0 <= target_idx < len(opts) and current != target_idx:
            opts[current], opts[target_idx] = opts[target_idx], opts[current]
            shuffled["options"] = opts
            exp = shuffled.get("explanation")
            if isinstance(exp, dict):
                notes = exp.get("option_notes")
                if isinstance(notes, list) and len(notes) == len(opts):
                    new_notes = list(notes)
                    new_notes[current], new_notes[target_idx] = new_notes[target_idx], new_notes[current]
                    exp = dict(exp)
                    exp["option_notes"] = new_notes
                    shuffled["explanation"] = exp
            shuffled["answer"] = target_idx
    return shuffled


def upgrade() -> None:
    import mcq_formats

    bind = op.get_bind()
    busy = _busy_item_ids(bind)
    rows = bind.execute(text(
        "SELECT id, format, options, answer, explanation "
        "FROM catalog.items WHERE status = 'approved' ORDER BY id"
    )).mappings().all()
    counters: dict = {}
    for row in rows:
        item_id = int(row["id"])
        if item_id in busy:
            continue
        fmt = str(row.get("format") or "single_best").strip().lower() or "single_best"
        spec = mcq_formats.get_format(fmt)
        if spec is None or not spec.enabled or not spec.shuffle_options:
            continue
        kind = mcq_formats.answer_kind(fmt)
        if kind == "numeric":
            continue
        options = _decode(row.get("options"))
        options = options if isinstance(options, list) else []
        if len(options) not in (4, 5):
            continue
        answer = _decode(row.get("answer"))
        explanation = _decode(row.get("explanation"))
        target_idx = None
        if kind == "single":
            pos = int(counters.get(len(options), 0))
            target_idx = pos % len(options)
            counters[len(options)] = pos + 1
        rng = random.Random("mcq-option-balance:%d:%s" % (item_id, fmt))
        shuffled = _balanced_shuffle(fmt, options, answer, explanation, target_idx, rng)
        new_options = shuffled.get("options")
        new_answer = shuffled.get("answer")
        new_explanation = shuffled.get("explanation")
        if new_options == options and new_answer == answer and new_explanation == explanation:
            continue
        updated = bind.execute(text(
            "UPDATE catalog.items SET options = CAST(:options AS jsonb), "
            "answer = CAST(:answer AS jsonb), explanation = CAST(:explanation AS jsonb), "
            "updated_at = now() WHERE id = :id AND status = 'approved' RETURNING id"
        ), {
            "options": json.dumps(new_options, ensure_ascii=False),
            "answer": json.dumps(new_answer, ensure_ascii=False),
            "explanation": json.dumps(new_explanation, ensure_ascii=False),
            "id": item_id,
        }).fetchone()
        if not updated:
            continue
        bind.execute(text(
            "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
            "before_state, after_state) VALUES (:item_id, 'rewritten', 'option_order_balanced', "
            ":summary, :reasoning, CAST(:before AS jsonb), CAST(:after AS jsonb))"
        ), {
            "item_id": item_id,
            "summary": "Rebalanced stored option order without changing the keyed option.",
            "reasoning": "Stored option positions were skewed before publication randomization was restored.",
            "before": json.dumps({
                "status": "approved", "options": options, "answer": answer,
            }, ensure_ascii=False),
            "after": json.dumps({
                "status": "approved", "options": new_options, "answer": new_answer,
            }, ensure_ascii=False),
        })


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
