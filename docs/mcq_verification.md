# Web research fallback and final MCQ verification

Auto-generated catalog questions now have two extra quality layers on top of
the self-contained contract, uniqueness engine and expert style review.

## Web research fallback for thin or missing content

`catalog_research.py` gives the catalog agents a keyless web research path built
on the existing `web_research.py` stack:

- `trusted_source(url)` accepts only trusted reference, academic, official
  government, exam-board, established education and established news families.
  Quiz dumps, answer-key pages, mock-test pages, social media, unknown blogs and
  homepages are rejected before any page is read.
- `collect_evidence(queries)` searches the live web, reads up to
  `ZIVO_CATALOG_WEB_RESEARCH_PAGES` (default 4) trusted pages in parallel,
  enforces a compact character budget (`ZIVO_CATALOG_WEB_RESEARCH_CHARS`,
  default 6000) and returns numbered `[Source N]` evidence blocks with citable
  titles, URLs and sites. Trusted search snippets are used only when pages
  cannot be read.
- `ensure_topic_source(topic)` stores or refreshes one stable
  `catalog.source_docs` row per topic (`web-research-topic-<id>`) with
  `metadata.source = "web_research"`, the query, the cited source list and a
  timestamp. The normal coverage-point extraction and authoring prompt then run
  on that evidence.

How the supply plane uses it:

- When a topic has no active source documents, or its documents yield no usable
  coverage points, `catalog_supply._process_refill_coverage` (and the legacy
  refill path) researches trusted web evidence and stores the source document
  before authoring. It only fails with `no_sources` / `source_too_short` when
  web research is disabled or returns no trusted evidence.
- The refill planner includes active topics without source documents when
  `ZIVO_CATALOG_WEB_RESEARCH=1` and interleaves them with sourced topics so
  missing content gets a guaranteed share of the per-tick slots instead of
  starving behind the sourced backlog. Thin or failed topics retry after the
  normal cooldown window. Web failures use error codes `web_research_failed`
  and `web_research_unavailable` and never trip the provider circuit breaker.
- Published items keep `source_ref.source_kind = "web_research"` and up to four
  cited `source_ref.web_sources` entries for attribution.

## Final correctness verification round

`catalog_verify.py` runs after the existing exam style review and before
publish. It is an independent correctness examiner with its own Pi system
prompt (`MCQ_VERIFY_SYSTEM`, written to `harness/work/tutor/mcq_verify_system.md`
and executed through `tutor_harness.run_mcq_verify`):

- Checks the answer key, every stem premise, all options, statement sets, match
  lists, assertion-reason pairs, sequence ordering, case passages, data tables
  and numerical working, and every claim in the explanation. It looks for
  factual errors, wrong answers, multiple correct options, ambiguous stems,
  wrong or contradictory explanations, arithmetic slips, weak distractors and
  answer clues.
- Receives the authoring source chunk plus optional trusted web evidence for
  the exact questions (`catalog_research.collect_question_evidence`) unless the
  source chunk is already a web research document.
- Returns strict JSON per item: `pass`, `fix` with a complete replacement item,
  or `reject`. Fixes must pass the same format, self-contained, option-label,
  grounding (verbatim quote from SOURCE or WEB EVIDENCE), coverage-point,
  quality floor and duplicate gates before acceptance. A `pass` with any
  critical issue code (`wrong_answer`, `multiple_correct`, `factual_error`,
  `wrong_explanation`, `explanation_mismatch`, `arithmetic_error`,
  `ambiguous_stem`, `incomplete_item`) or below the score floor is rejected.
- New items are stamped with `payload.verification` (`status`, `verdict`,
  `score`, `confidence`, `issues`, `evidence`, `used_web`, `web_sources`,
  `verified_at`) and the `verified` flag. Fixes also carry `verified_fixed` and
  `verification.fixed_fields`.
- If the verifier is unavailable the pipeline keeps the deterministic gates
  instead of blocking generation; if it rejects every candidate the refill task
  retries with backoff and nothing is published.

## Durable audit of existing approved items

Approved items without `payload.verification` are swept in small durable ETA
batches (`catalog.agent_tasks.kind = 'item_verify'`, node
`zivo.catalog.verify`, handler `catalog_verify.handle_item_verify_task`),
planned by `catalog_verify.plan_verification` inside `catalog_ops.ops_tick`
(`ZIVO_CATALOG_VERIFY_AUDIT=1`, `ZIVO_CATALOG_VERIFY_PER_TICK` default 2 tasks
per tick, `ZIVO_CATALOG_VERIFY_BATCH` default 3 items per task, failed batches
cool down for `ZIVO_CATALOG_VERIFY_COOLDOWN_SEC` default 6 hours). The planner
also enforces `ZIVO_CATALOG_VERIFY_MAX_ACTIVE` (default 8 in-flight verify
tasks) and a provider circuit breaker
(`ZIVO_CATALOG_VERIFY_BREAKER_FAILS` default 5 failures inside
`ZIVO_CATALOG_VERIFY_BREAKER_WINDOW_SEC` default 900 seconds) so an LLM outage
cannot pile up unbounded verification tasks. `/api/prep/health` reports
`verify_paused` when the breaker or active-task ceiling pauses the sweep.

For each item the audit loads its source excerpt and coverage point, adds
trusted web evidence when available, and applies the same verifier:

- `pass`: stamps verification metadata, raises quality to the verified score
  and records a `verified` row in `catalog.item_revisions`.
- `fix`: revalidates the replacement, rejects duplicates, updates the item in
  place (stem, options, canonical answer key, rebuilt explanation payload, source quote,
  quality, verification metadata), remaps unanswered session snapshots and
  records a `fixed` revision row.
- `reject` or failed fix validation: sets verification status
  `verification_failed`, quarantines the item, opens a `verification_audit`
  report with the issue codes and evidence, records a `flagged` revision row
  and queues the existing durable report triage repair agent so the item can be
  fixed or replaced by a fresh web-grounded refill.

`catalog_ops.catalog_health` exposes a `verification` block and the owner admin
console lists `item_verify` tasks alongside refill, news and repair tasks.

## Production knobs

- `ZIVO_CATALOG_WEB_RESEARCH` (default off in local tests, set `1` in deploy),
  `ZIVO_CATALOG_WEB_RESEARCH_PAGES`, `ZIVO_CATALOG_WEB_RESEARCH_CHARS`,
  `ZIVO_CATALOG_WEB_RESEARCH_MIN_CHARS`.
- `ZIVO_CATALOG_VERIFY` (default off in local tests, set `1` in deploy),
  `ZIVO_CATALOG_VERIFY_AUDIT`, `ZIVO_CATALOG_VERIFY_WEB`,
  `ZIVO_CATALOG_VERIFY_MIN_SCORE` (default 70), `ZIVO_CATALOG_VERIFY_TIMEOUT`
  (default 120s), `ZIVO_CATALOG_VERIFY_BATCH`, `ZIVO_CATALOG_VERIFY_PER_TICK`,
  `ZIVO_CATALOG_VERIFY_MAX_ACTIVE` (default 8),
  `ZIVO_CATALOG_VERIFY_BREAKER_FAILS` (default 5),
  `ZIVO_CATALOG_VERIFY_BREAKER_WINDOW_SEC` (default 900),
  `ZIVO_CATALOG_VERIFY_COOLDOWN_SEC`.
- Catalog refill ETA nodes have a 780 s lease and 840 s timeout so web
  research, study content writing, authoring, style review and final
  verification can all complete in one task; verification audit nodes have a
  480 s lease and 540 s timeout and topic content nodes have a 360 s lease and
  420 s timeout.

Tests: `test_catalog_verify.py`.
