# Per-question reading passages

Each catalog MCQ carries its own learner-facing reading passage. The passage is a
60 to 120 word rewrite of the source evidence that produced that specific question.
It sits above the stem and options in Prep and on public explainer pages. Topic study
content stays on topic hubs; question surfaces never show the whole topic lesson.

## Storage

- The passage is stored on the item in `catalog.items.payload` under `passage`,
  with `passage_checksum` and `passage_model` metadata. Keeping it on the item means
  no new table or migration and every Prep, verification, repair and explainer query
  that already reads `payload` gets the passage.
- Seed items in `catalog_seed.json` carry curated passages. `catalog_seed` merges
  them into item payloads on insert.
- Source citation stays in `source_ref`; APIs compose the passage with the existing
  source fields rather than duplicating citation data.

## Authoring, review and verification

- `mcq_studio.build_chunk_prompt` and `MCQ_STUDIO_SYSTEM` use the passage-first
  contract: the writer returns one `passage` per item. The stem may rely on the
  passage facts, but stem, options and explanation never reference unseen material.
- `item_content.clean_passage` validates length, plain text, source-reference
  freedom, option-label freedom and duplicate checks. `parse_chunk_reply` rejects
  missing or invalid passages when `require_passage=True`, which both catalog refill
  paths pass.
- The expert reviewer and final verifier see the passage and must return a corrected
  passage with any fixed item. `catalog_supply._prepare_catalog_item` and
  `_publish_items` store the validated passage in the item payload.
- The report repair agent also receives the current passage and returns a corrected
  passage when it fixes an item.

## Backfill sweep

- `item_content.plan_item_passages` runs inside `catalog_ops.ops_tick`. It queues
  `item_passage` tasks for approved items whose payload has no passage, or whose
  source document changed after the passage was written. Items without source
  documents or a grounding quote are skipped.
- `item_content.handle_item_passage_task` is registered as
  `zivo.catalog.item_passage`. It loads the source document window around the item's
  grounding quote, asks Pi (`run_mcq_passage` with `item_content.PASSAGE_SYSTEM`) for
  a JSON passage, validates it, checksums the evidence and atomically updates the
  item payload. Unchanged checksums return `unchanged`; failures retry through the
  catalog task backoff and feed the shared breaker and cooldown.
- `catalog_ops.catalog_health` exposes a `passages` block, and `/api/prep/health`
  passes it through. `/admin/mcq` lists the new task kind.

## Learner surfaces

- Prep returns `passage` and `source` on every question from `prep_service`; the
  question no longer carries `topic_content`. `web/features/prep.js` renders a
  collapsible "Read this first" block that opens on the first view of each item and
  collapses on repeat views.
- Public question explainers render `_render_passage` above the quiz card and drop
  the topic study block. Topic hubs keep `_render_study_content`. Dynamic explainers
  read the passage from item payload; static seed pages are regenerated with
  `mcq_site.render_all()`.
- Questions without a passage show no reading block and never fall back to the topic
  lesson. Previous-year paper items without readable source evidence stay as they
  are until a source is attached.

## Knobs

- `ZIVO_CATALOG_PASSAGES` (default off locally, set `1` in deploy)
- `ZIVO_CATALOG_PASSAGES_PER_TICK` (default 4, deploy 4)
- `ZIVO_CATALOG_PASSAGES_MAX_ACTIVE` (default 8, deploy 8)
- `ZIVO_CATALOG_PASSAGES_TIMEOUT` (default 120 s)
- `ZIVO_CATALOG_PASSAGES_BREAKER_FAILS` (default 5)
- `ZIVO_CATALOG_PASSAGES_BREAKER_WINDOW_SEC` (default 900)
- `ZIVO_CATALOG_PASSAGES_COOLDOWN_SEC` (default 3600)

Tests: `test_item_content.py`, plus the updated catalog supply, verification, repair,
topic content, Prep, public site and ETA engine suites.
