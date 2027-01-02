"""Per-question previous-year research queue and catalog cleanup.

Previous-year papers are often published as question-only documents. This
migration adds a durable per-question table so every parsed question can be
researched and verified one by one against trusted web evidence, independent of
whether the paper carried an answer key. It also quarantines items and rejects
papers that were actually textbook solution pages, removes those bogus answer
keys, makes paper item counts reflect approved items only, and backfills the
question queue from stored pending questions and existing previous-year items.
"""
from __future__ import annotations

import json

from alembic import op
from sqlalchemy import text

revision = 'p0048'
down_revision = 'p0047'
branch_labels = None
depends_on = None

_BAD_SOURCE_SQL = (
    r"(ncert[-_/ ]?solutions?|textbook[-_/ ]?solutions?|exemplar[-_/ ]?solutions?|"
    r"solutions-class-[0-9]+|ncert[-_/ ]?exemplar[-_/ ]?solutions?)"
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(text(
        """
        CREATE TABLE IF NOT EXISTS catalog.previous_year_questions (
            id BIGSERIAL PRIMARY KEY,
            paper_id BIGINT NOT NULL REFERENCES catalog.previous_year_papers(id) ON DELETE CASCADE,
            question_no INTEGER NOT NULL,
            stem TEXT NOT NULL,
            options JSONB NOT NULL DEFAULT '[]'::jsonb,
            source_answer JSONB,
            source_explanation TEXT NOT NULL DEFAULT '',
            source_kind TEXT NOT NULL DEFAULT 'paper',
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'researching', 'published', 'duplicate',
                                  'rejected', 'quarantined')),
            item_id BIGINT REFERENCES catalog.items(id) ON DELETE SET NULL,
            answer JSONB,
            confidence DOUBLE PRECISION,
            research JSONB NOT NULL DEFAULT '{}'::jsonb,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_research_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (paper_id, question_no)
        )
        """
    ))
    bind.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_catalog_pyq_questions_due "
        "ON catalog.previous_year_questions (next_research_at, attempts, id) "
        "WHERE status = 'queued'"
    ))
    bind.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_catalog_pyq_questions_item "
        "ON catalog.previous_year_questions (item_id) WHERE item_id IS NOT NULL"
    ))
    bind.execute(text(
        "ALTER TABLE catalog.previous_year_papers "
        "DROP CONSTRAINT IF EXISTS previous_year_papers_status_check"
    ))
    bind.execute(text(
        "ALTER TABLE catalog.previous_year_papers "
        "ADD CONSTRAINT previous_year_papers_status_check "
        "CHECK (status IN ('discovered', 'parsed', 'needs_key', 'researching', "
        "'published', 'rejected', 'failed'))"
    ))

    # Reject pages that are textbook/NCERT solution chapters, not exam papers.
    bad_papers = bind.execute(text(
        "UPDATE catalog.previous_year_papers SET status = 'rejected', "
        "last_error = 'Rejected: textbook solution page is not a previous-year question paper', "
        "metadata = (CASE WHEN jsonb_typeof(metadata) = 'object' THEN metadata ELSE '{}'::jsonb END) "
        "|| '{\"quality_rejected\": \"solution_page\"}'::jsonb, "
        "updated_at = now() "
        "WHERE status <> 'rejected' AND ("
        "source_url ~* :bad OR paper_title ~* :bad) "
        "RETURNING id, slug"
    ), {"bad": _BAD_SOURCE_SQL}).mappings().all()
    bad_slugs = [str(row["slug"]) for row in bad_papers]
    if bad_slugs:
        items = bind.execute(text(
            "SELECT id, stem, options, payload, status, source_ref FROM catalog.items "
            "WHERE source_ref->>'kind' = 'previous_year' "
            "AND source_ref->>'paper_slug' = ANY(:slugs) AND status IN ('approved', 'draft')"
        ), {"slugs": bad_slugs}).mappings().all()
        for row in items:
            item_id = int(row["id"])
            updated = bind.execute(text(
                "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                "WHERE id = :id AND status IN ('approved', 'draft') RETURNING id"
            ), {"id": item_id}).fetchone()
            if not updated:
                continue
            note = "Quarantined: source page was a textbook solution chapter, not a previous-year paper."
            bind.execute(text(
                "INSERT INTO catalog.item_revisions (item_id, action, issue, summary, reasoning, "
                "before_state, after_state) VALUES (:item_id, 'quarantined', 'invalid_paper_source', "
                ":summary, :reasoning, CAST(:before AS jsonb), CAST(:after AS jsonb))"
            ), {
                "item_id": item_id, "summary": note, "reasoning": note,
                "before": json.dumps({
                    "status": str(row.get("status") or ""),
                    "stem": str(row.get("stem") or "")[:220],
                }, ensure_ascii=False),
                "after": json.dumps({
                    "status": "quarantined", "issues": ["invalid_paper_source"],
                }, ensure_ascii=False),
            })

    # Remove answer keys extracted from those non-paper solution pages and
    # detach any stale answer-key references from remaining papers.
    bad_key_urls = bind.execute(text(
        "SELECT source_url, answer_key_url FROM catalog.previous_year_papers WHERE status = 'rejected'"
    )).mappings().all()
    urls = []
    for row in bad_key_urls:
        for field in ("source_url", "answer_key_url"):
            value = str(row.get(field) or "").strip()
            if value:
                urls.append(value)
    urls = sorted(set(urls))
    bind.execute(text(
        "DELETE FROM catalog.paper_answer_keys WHERE source_url ~* :bad "
        "OR (cardinality(CAST(:urls AS text[])) > 0 AND source_url = ANY(CAST(:urls AS text[])))"
    ), {"bad": _BAD_SOURCE_SQL, "urls": urls})
    bind.execute(text(
        "UPDATE catalog.previous_year_papers SET answer_key_url = '', updated_at = now() "
        "WHERE status <> 'rejected' AND answer_key_url ~* :bad"
    ), {"bad": _BAD_SOURCE_SQL})

    # Item counts reflect approved servable rows only, not every attempted row.
    bind.execute(text(
        """
        UPDATE catalog.previous_year_papers p
        SET item_count = COALESCE(c.n, 0), updated_at = now()
        FROM (
            SELECT source_ref->>'paper_slug' AS slug, count(*)::int AS n
            FROM catalog.items
            WHERE status = 'approved' AND source_ref->>'kind' = 'previous_year'
            GROUP BY 1
        ) c
        WHERE p.slug = c.slug AND p.item_count <> c.n
        """
    ))
    bind.execute(text(
        """
        UPDATE catalog.previous_year_papers p
        SET item_count = 0, updated_at = now()
        WHERE p.item_count <> 0 AND NOT EXISTS (
            SELECT 1 FROM catalog.items i
            WHERE i.status = 'approved' AND i.source_ref->>'kind' = 'previous_year'
              AND i.source_ref->>'paper_slug' = p.slug
        )
        """
    ))

    # Backfill pending questions from unfinished papers.
    bind.execute(text(
        """
        WITH pending_raw AS (
            SELECT p.id AS paper_id,
                   CASE WHEN elem->>'number' ~ '^[0-9]{1,6}$'
                        THEN (elem->>'number')::int END AS question_no,
                   elem->>'stem' AS stem,
                   CASE WHEN jsonb_typeof(elem->'options') = 'array'
                        THEN elem->'options' ELSE '[]'::jsonb END AS options,
                   COALESCE(elem->>'explanation', '') AS explanation
            FROM catalog.previous_year_papers p
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(p.metadata->'pending_questions') = 'array'
                     THEN p.metadata->'pending_questions' ELSE '[]'::jsonb END
            ) AS elem
            WHERE p.status <> 'rejected'
        ),
        pending AS (
            SELECT paper_id, question_no, stem, options, explanation,
                   row_number() OVER (
                       PARTITION BY paper_id, question_no ORDER BY stem, options::text, explanation
                   ) AS rn
            FROM pending_raw
            WHERE question_no IS NOT NULL AND question_no BETWEEN 1 AND 10000
              AND length(COALESCE(stem, '')) >= 8
              AND jsonb_array_length(options) BETWEEN 4 AND 5
        )
        INSERT INTO catalog.previous_year_questions (
            paper_id, question_no, stem, options, source_explanation, source_kind, status
        )
        SELECT paper_id, question_no, stem, options, explanation, 'pending_question', 'queued'
        FROM pending
        WHERE rn = 1
        ON CONFLICT (paper_id, question_no) DO NOTHING
        """
    ))

    # Backfill questions from existing previous-year items (approved or quarantined)
    # so they can be re-researched and upgraded one by one.
    bind.execute(text(
        """
        WITH existing_items AS (
            SELECT DISTINCT ON (p.id,
                                 CASE WHEN i.source_ref->>'question_no' ~ '^[0-9]{1,6}$'
                                      THEN (i.source_ref->>'question_no')::int END)
                   p.id AS paper_id,
                   CASE WHEN i.source_ref->>'question_no' ~ '^[0-9]{1,6}$'
                        THEN (i.source_ref->>'question_no')::int END AS question_no,
                   i.id AS item_id,
                   i.stem AS stem,
                   CASE WHEN jsonb_typeof(i.options) = 'array'
                        THEN i.options ELSE '[]'::jsonb END AS options,
                   i.answer AS source_answer,
                   COALESCE(i.explanation->>'core', '') AS source_explanation
            FROM catalog.items i
            JOIN catalog.previous_year_papers p
              ON p.slug = i.source_ref->>'paper_slug'
            WHERE i.source_ref->>'kind' = 'previous_year'
              AND p.status <> 'rejected'
              AND i.status IN ('approved', 'quarantined')
              AND (i.source_ref->>'question_no') ~ '^[0-9]{1,6}$'
              AND length(COALESCE(i.stem, '')) >= 8
              AND jsonb_array_length(CASE WHEN jsonb_typeof(i.options) = 'array'
                                          THEN i.options ELSE '[]'::jsonb END) BETWEEN 4 AND 5
            ORDER BY p.id,
                     CASE WHEN i.source_ref->>'question_no' ~ '^[0-9]{1,6}$'
                          THEN (i.source_ref->>'question_no')::int END,
                     CASE WHEN i.status = 'approved' THEN 0 ELSE 1 END,
                     i.id DESC
        )
        INSERT INTO catalog.previous_year_questions (
            paper_id, question_no, stem, options, source_answer, source_explanation,
            source_kind, status, item_id
        )
        SELECT paper_id, question_no, stem, options, source_answer, source_explanation,
               'existing_item', 'queued', item_id
        FROM existing_items
        WHERE question_no IS NOT NULL AND question_no BETWEEN 1 AND 10000
        ON CONFLICT (paper_id, question_no) DO UPDATE SET
            stem = CASE WHEN catalog.previous_year_questions.status = 'queued'
                        THEN EXCLUDED.stem ELSE catalog.previous_year_questions.stem END,
            options = CASE WHEN catalog.previous_year_questions.status = 'queued'
                           THEN EXCLUDED.options ELSE catalog.previous_year_questions.options END,
            source_answer = COALESCE(EXCLUDED.source_answer, catalog.previous_year_questions.source_answer),
            source_explanation = CASE
                WHEN length(EXCLUDED.source_explanation) > length(catalog.previous_year_questions.source_explanation)
                THEN EXCLUDED.source_explanation
                ELSE catalog.previous_year_questions.source_explanation END,
            source_kind = CASE WHEN EXCLUDED.source_answer IS NOT NULL THEN EXCLUDED.source_kind
                               ELSE catalog.previous_year_questions.source_kind END,
            item_id = COALESCE(EXCLUDED.item_id, catalog.previous_year_questions.item_id),
            updated_at = now()
        WHERE catalog.previous_year_questions.status = 'queued' 
        """
    ))

    # Papers with questions waiting for research move into the researching state.
    bind.execute(text(
        """
        UPDATE catalog.previous_year_papers p
        SET status = 'researching', updated_at = now()
        WHERE p.status <> 'rejected'
          AND EXISTS (
              SELECT 1 FROM catalog.previous_year_questions q
              WHERE q.paper_id = p.id AND q.status IN ('queued', 'researching')
          )
        """
    ))
    bind.execute(text(
        """
        UPDATE catalog.previous_year_papers p
        SET status = 'parsed', updated_at = now()
        WHERE p.status = 'published' AND p.item_count = 0
          AND NOT EXISTS (
              SELECT 1 FROM catalog.previous_year_questions q
              WHERE q.paper_id = p.id AND q.status IN ('queued', 'researching')
          )
        """
    ))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
