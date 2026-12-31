# Topic study content first, then MCQs

Every active catalog topic now gets a learner-facing study content block
written before its MCQs and shown above the questions in the Prep practice room
and on the public MCQ topic and explainer pages.

## Storage and writer

- Migration `p0041` adds `catalog.topic_content` with one row per topic:
  `title`, `summary`, `sections` (heading + body), `key_terms`
  (term + definition), `exam_points`, `source_checksum`, `source_ref`, `status`
  (`ready`) and `updated_at`.
- `catalog_content.py` owns the writer. `CONTENT_SYSTEM` is the Pi system prompt
  (`tutor_harness.run_catalog_content`, stored in
  `harness/work/tutor/catalog_content_system.md`). The prompt writes 3 to 5
  teaching sections, 3 to 8 key terms and 3 to 8 exam points strictly from the
  topic's active source documents (or trusted web research when a topic has no
  source). When a topic has no source document and web research finds no
  trusted results, `ensure_topic_content()` falls back to the topic's approved
  question stems, options and explanations so the topic still gets a content
  block. `normalize_content()` rejects thin or invalid JSON, strips source
  attribution and rejects any section that still references an unseen
  source, passage, book or website.
- `docs_checksum(topic, docs)` hashes the topic identity plus active source
  document checksums. An unchanged checksum returns the stored block without an
  LLM call; changed source text refreshes the block. This also refreshes daily
  current-affairs topic content as each day's source documents change.

## Content before MCQs

- Both catalog refill paths call `_ensure_topic_content(topic)` before building
  the MCQ authoring prompt. The generated block is included in
  `mcq_studio.build_chunk_prompt(..., topic_content=...)` as learner-facing
  lesson context so every new question aligns with the lesson. If the content
  writer is unavailable or fails, the refill logs the content error in its
  result and continues authoring MCQs; the durable content sweep fills the
  block on its next pass.
- Refill ETA nodes use a 780 s lease and 840 s timeout so web research, content
  writing, MCQ authoring, style review and final verification fit in one task.

## Backfill sweep

- The durable `topic_content` task kind (`zivo.catalog.topic_content`,
  handler `catalog_content.handle_topic_content_task`) is planned inside
  `catalog_ops.ops_tick` by `catalog_content.plan_topic_content`.
- Eligible topics are active topics with at least one approved item whose
  content row is missing, or whose active source document was updated after the
  stored content. The planner enforces `ZIVO_CATALOG_CONTENT_MAX_ACTIVE`
  (default 4), `ZIVO_CATALOG_CONTENT_PER_TICK` (default 2), a provider breaker
  (`ZIVO_CATALOG_CONTENT_BREAKER_FAILS` default 5 inside
  `ZIVO_CATALOG_CONTENT_BREAKER_WINDOW_SEC` default 900) and a failed-topic
  cooldown (`ZIVO_CATALOG_CONTENT_COOLDOWN_SEC` default 3600).
- `catalog_ops.catalog_health()` exposes a `content` block with ready and
  missing topic counts and active tasks; `/api/prep/health` passes it through.
- Curated seed topics in `catalog_seed.json` carry their content blocks so the
  static public site and fresh databases start with content. `catalog_seed` upserts
  those rows into `catalog.topic_content` on first run without overwriting a
  generated block that already exists.

## Prep and public pages

- `prep_service.start_session`, `next_batch` and `current_session` return a
  session-level `content` block for topic scopes, and every question payload
  carries its `topic_content`. The Prep room renders a collapsible "Study
  content" block above the question stem (open on first view of a topic and
  collapsed for repeat views) with the summary, sections, key terms and exam
  points.
- `mcq_explainers` loads `catalog.topic_content` for dynamic topic and question
  pages. `mcq_site._render_study_content` renders a "Study content first" block
  above the MCQ list on topic hubs and above the quiz card and explanation on
  question explainers. Static seed pages are regenerated with the same block,
  and `site/assets/mcq.css` and `web/features/prep.css` style both surfaces.

## Knobs

- `ZIVO_CATALOG_CONTENT` (default off in local tests, set `1` in deploy)
- `ZIVO_CATALOG_CONTENT_PER_TICK` (default 2)
- `ZIVO_CATALOG_CONTENT_MAX_ACTIVE` (default 4)
- `ZIVO_CATALOG_CONTENT_TIMEOUT` (default 120 s)
- `ZIVO_CATALOG_CONTENT_BREAKER_FAILS` (default 5)
- `ZIVO_CATALOG_CONTENT_BREAKER_WINDOW_SEC` (default 900)
- `ZIVO_CATALOG_CONTENT_COOLDOWN_SEC` (default 3600)

Tests: `test_topic_content.py`.
