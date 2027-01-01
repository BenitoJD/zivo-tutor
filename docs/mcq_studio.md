# MCQ Studio core

Bulk, exam-aware MCQ generation from uploaded or pasted study material.

## Architecture

- `content_map.py`: builds offset-accurate Content Maps (pages, slides, sheets, sections, timestamps)
  and resolves scopes into frozen text chunks. Maps are cached in `document_structures` keyed by
  the stored text hash and invalidated on document edits.
- `exam_profiles.py` + `exam_profiles/catalog.json`: versioned blueprint data for 20 profiles with a digest.
  Unknown profiles fail explicitly; Custom is a normal validated profile. The catalog now includes
  `defence-cds-nda` and `teaching-ctet-tet` alongside the existing school, government, banking,
  railway, entrance and professional profiles.
- `mcq_formats.py`: question format registry. `single_best`, fixed-order `assertion_reason` and the
  exam-paper single-best formats `statement_based`, `match_list`, `sequence_order`,
  `exception_negative`, `case_passage`, `numerical_calculation` and `data_interpretation` are enabled,
  together with `fill_blank`, `error_spotting`, `sentence_rearrangement`, `logical_puzzle`,
  `multi_select` and `numerical_entry`. Multi-select answers are sorted arrays of all correct
  zero-based option indexes; numeric-entry answers are `{"value": number, "tolerance": number}`
  objects and carry no options. The module also owns canonical answer helpers used by Studio,
  Prep, verification, repair and public explainers.
- `mcq_studio.py`: pure engine for capacity estimation, count allocation, prompt rendering,
  JSON reply validation, source-quote grounding, quality scoring, near-duplicate detection and
  deterministic selection with answer-index balancing. The authoring prompt is informed by the
  official question papers studied in `docs/mcq_question_paper_research.md`: statement sets,
  match lists, assertion-reason, order, case, numerical and data formats, explicit format and
  cognitive quotas, content-based explanations, and distractor rules drawn from real papers.
- `mcq_jobs.py`: `mcq_generate` background handler. Payload is `{"pack_id": n}`; the frozen plan,
  chunks, checkpoints and usage live in `quiz_packs.meta` and `mcq_job_batches`.
- `feature_mcq.py`: authenticated HTTP routes (priority 45, flag `ZIVO_MCQ_BULK`, default on).
- `web/features/mcq_studio.js` + `.css`: Practice page wizard mounted through
  `ZivoPractice` packs tab.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/mcq/analyze` | Content Map, sections, capacity estimate, profile catalog and quota |
| GET | `/api/documents/<id>/content-map` | Cached Content Map for one shelf document |
| POST | `/api/mcq/jobs` | Create a background MCQ job (supports `Idempotency-Key`) |
| GET | `/api/mcq/jobs?active=1` | Active generation jobs and pack summaries |
| GET | `/api/mcq/jobs/<id>` | Job progress (`stage`, `detail`) and pack summary |
| POST | `/api/mcq/jobs/<id>/cancel` | Cancel a pending or running job |
| POST | `/api/mcq/packs/<id>/resume` | Resume a partial, cancelled or failed pack as a new run |
| GET | `/api/quiz_packs` | Saved packs |
| GET | `/api/quiz_packs/<id>/items` | Paginated pack items with provenance |
| GET | `/api/banks?pack_id=<id>` | Question bank filtered by pack membership |

All routes are tenant-scoped by the existing auth layer and covered by `api_tokens._ROUTE_RULES`
(including generic `/api/jobs*` polling and cancel). Errors use `{ok: false, error, error_code}`.

## Scale wiring

- **Web/worker split**: run the web server with `ZIVO_ROLE=web` and one or more `run_eta_worker_io.py`
  pods. Web submissions enqueue native ETA DAGs; workers claim nodes from the shared ETA queue.
- **Lease-based claims**: ETA jobs carry `locked_by`, `lease_id`, and `lease_expires_at`.
  Workers renew leases during execution; the ETA reaper requeues expired nodes up to
  `max_attempts` and resumes from MCQ batch checkpoints instead of failing another live worker's job.
- **Central MCQ queue**: `mcq_generate` jobs are native ETA fan-out DAGs (`zivo.mcq_generate:<pack>:r<seq>`) claimed from `public.eta_jobs` with `FOR UPDATE SKIP LOCKED` by `zivo-worker-io`; stale leases are requeued or failed by the ETA reaper.
- **Quota and rate limits**: each actual Pi chunk call atomically consumes one `mcq_calls` slot
  (`ZIVO_DAILY_MCQ_CALLS`, default 60). `public.rate_limits` provides a DB-backed fixed-window
  limiter shared across web processes (`ZIVO_MCQ_CREATE_PER_MIN` default 10,
  `ZIVO_MCQ_RESUME_PER_MIN` default 20).
- **Pi concurrency**: `run_quiz_pack` and `run_mcq_chunk` share one configurable process-wide
  `BoundedSemaphore` (`ZIVO_QUIZ_CONCURRENCY`, default 4). Interactive calls count slot-queue
  wait against their timeout; ETA background jobs wait up to their job deadline and keep the
  per-call timeout for the Pi run itself. Scale by adding worker processes.
- **DB pool**: `ZIVO_DB_POOL_MAX_ACTIVE` (default 64) and `ZIVO_DB_POOL_WAIT_SEC` (default 20)
  bound checked-out connections per process instead of failing PostgreSQL under bursts.

## Schema v22

Adds `document_structures`, `quiz_pack_items`, `mcq_job_batches`, quiz pack metadata columns,
question bank provenance, job stage/detail/lease columns (legacy `public.job_queue` was removed in v30),
the `mcq_generate` job kind, `public.auth_usage.mcq_calls`, and `public.rate_limits`. The 12-item quick-pack
endpoints, prompts and export format remain unchanged; bulk export/import uses at most 300
items with a 2 MB import cap when the `bulk` marker or `exam_profile` field is present.

## Defaults

- Max 300 questions per job, max 12 questions per Pi call, chunk target 6000 chars (max 8000).
- `ZIVO_MCQ_CHUNK_TIMEOUT` used by handler (180s per call),
  `ZIVO_MCQ_THINKING` default medium.
- Feature flag: `ZIVO_MCQ_BULK` (default on; set `0` to return 404 `feature_disabled`).

## Topic content before MCQs

Every topic gets a learner-facing study content block written first from its
active source documents (or trusted web research) and shown above the questions
in Prep and on public MCQ topic and explainer pages. Refill tasks include the
block in `build_chunk_prompt(..., topic_content=...)` so new questions align
with the lesson, and a durable `topic_content` sweep backfills existing topics.
See [topic_content.md](topic_content.md).

## Exhaustive topic coverage

The supply plane covers every testable source point of a topic end to end, from
different exam-paper perspectives, instead of stopping at a fixed item count:

- `mcq_coverage.py` splits each active source document into deterministic,
  verbatim, atomic points (stable `point_key`, stable order, exact offsets).
  `catalog.source_points` stores them per document and `catalog.item_points`
  links every published item to the point(s) it covers. `source_docs.points_checksum`
  tracks whether a document's point ledger is current, and deactivated documents
  deactivate their points without deleting the published question history.
- `catalog_supply.plan_refills` computes coverage per topic (`points_covered`
  out of `points_total` at `ZIVO_CATALOG_COVERAGE_ANGLES`, default 1) and keeps
  enqueueing refill tasks until every point reaches the requested number of
  perspectives. `ZIVO_CATALOG_COVERAGE=0` restores the fixed per-topic target
  behavior; default is exhaustive coverage on.
- Each refill picks the uncovered points of one source document, chooses the
  exam profile by rotating through the exams linked to the topic's subject
  (`catalog.exam_subjects` to `exam_profiles` mapping in `EXAM_PROFILE_MAP`),
  and asks the writer for exactly one question per point in that exam's format
  mix (statement sets, match lists, assertion-reason, sequence, case, numerical,
  data and so on). A second or higher coverage angle avoids repeating a format
  already used for the same point.
- Coverage prompts list each point with a local `point_id`, its assigned format,
  cognitive level and difficulty. `mcq_studio.parse_chunk_reply` validates that
  every returned item names its point (or is unambiguously inferred from the
  quote), quotes the complete point text, does not repeat a point, and keeps the
  assigned format or falls back to `single_best` when a source point cannot
  support the assigned format.
- Published items keep their real format in `catalog.items.format` and their
  point link. The Prep desk serves every enabled format, including four- or
  five-option items, multi-select items and no-option numeric-entry items, with
  server-side grading, shuffled-option snapshots and instant feedback; public
  explainer pages render the same formats with matching self-check controls.
  Public migration `p0042` moves `catalog.items` to canonical JSONB `answer`;
  tenant migration `t0033` generalizes prep session answer/response snapshots
  and `question_bank` format/answer storage so MCQ Studio pack persistence and
  bulk export/import preserve all answer shapes.
- The owner admin console and `/api/prep/health` expose per-topic
  `points_total`, `points_covered`, `coverage_pct` and point-level remaining
  work alongside the existing target and item metrics.

Knobs: `ZIVO_CATALOG_COVERAGE` (default on), `ZIVO_CATALOG_COVERAGE_ANGLES`
(default 1, up to 5) and `ZIVO_CATALOG_REFILL_BATCH` (points per Pi call, up to
12). Tests: `test_mcq_coverage.py` covers extraction, perspective assignment,
prompt/parse validation, exhaustive completion, partial resume, exam-style
rotation, five-option banking items and statement-format serving.

## Prep supply plane (durable refill)

The Prep desk reads shared questions from the global `catalog` schema. Background
refills are a durable queue, not an in-request operation:

1. `catalog.agent_tasks` rows (`kind = 'refill'`) are created either reactively when a
   learner exhausts a scope (`prep_service._enqueue_refill`) or proactively by the
   coverage planner in `catalog_ops.ops_tick` for active topics below
   `ZIVO_CATALOG_REFILL_TARGET` that have active sources.
2. `ops_tick` claims due tasks with `FOR UPDATE SKIP LOCKED`, submits one native ETA IO
   job (`zivo.catalog.refill`) per task, and reconciles abandoned submitted/running
   tasks against `public.eta_jobs` so crashed workers recover through retries.
3. `catalog_supply.handle_refill_task` runs on `zivo-worker-io`. In exhaustive
   coverage mode it resolves the target topic, syncs source points, picks uncovered
   points and the next linked exam profile, authors one exam-style question per
   point with the existing Pi MCQ writer (`tutor_harness.run_mcq_chunk`), validates
   grounding/format/quality/point coverage through `mcq_studio.parse_chunk_reply`,
   skips near-duplicates against existing catalog items, and inserts approved items
   plus point links atomically with a fingerprint unique constraint. With
   `ZIVO_CATALOG_COVERAGE=0` it keeps the legacy least-used-chunk `single_best` path.
4. Publishing takes a per-topic PostgreSQL advisory lock and rechecks exact and near
   duplicates against current catalog rows inside the transaction, so concurrent tasks
   cannot publish twins. A re-entrant handler invocation returns without calling Pi
   while the original run is active.
5. Failures retry through the task queue with exponential backoff; source-dependent
   dead ends (`no_sources`, `source_too_short`, or three consecutive zero-item runs with
   no source updates) wait for an operator to add or update a `catalog.source_docs` row
   instead of looping forever. A failure-rate circuit breaker pauses new planning during
   provider outages and health reports `refill_paused`. Every completed run updates the
   `catalog.refill` heartbeat, and health exposes per-topic coverage and 24-hour refill
   totals.

### Source library

`catalog.source_docs` stores versioned, attributable source passages per topic. The
starter library is seeded from `catalog_sources.json` through
`catalog_seed.ensure_catalog`. Add new books, official notes or daily fact sheets by
inserting rows (or extending the JSON and restarting the web/worker process); the
planner and chunk picker automatically use the new material. Chunks are derived
deterministically from each document text, and provenance (`source_doc_id`,
`chunk_id`, verbatim quote, license, source URL) is persisted in `catalog.items.source_ref`.

Every public MCQ explainer (`/site/mcq/<slug>/`, static or dynamic) carries a compact
**Source and credits** section with the source label, credit, license, scope and a
**Read the source** link. The link opens the readable source page at
`/site/mcq/source/<source-slug>/`, which shows the full source text, credit, license,
original URL when available, and the questions drawn from that source. Seed pages are
generated by `mcq_site.py`; dynamic catalog source documents are served live by
`mcq_explainers.render_source_page` through `tutor_app.py`. The in-app prep feedback and
the public sample question show the same source label and link, keeping the explanation
itself free of attribution clutter.

Previous-year questions use the same internal source-link rule instead of sending the
learner straight to a PDF. Their source link opens `/site/mcq/previous-year/<paper-slug>/`,
a blog-style paper write-up rendered live by
`mcq_explainers.render_previous_year_paper_page`: paper metadata, every question with
options, correct answer and explanation, links to the full explainers, and a shareable
link to the original paper and answer key when one exists. Zivo does not host or proxy
the source PDF, so the write-up still works when the external PDF is missing or blocked.

### Daily current affairs supply

`daily-current-affairs` has no static source book. `catalog_news.py` keeps it fed from
the live web without paid APIs:

1. Once per Indian calendar day, `catalog_ops.ops_tick` plans one durable
   `news_refresh` task (`dedupe_key = news-refresh:<YYYY-MM-DD>`).
2. The ETA IO handler (`zivo.catalog.news_refresh`) fetches a curated set of reliable
   RSS desks in parallel (The Hindu, The Indian Express, BBC, Mint) covering national,
   international, economy, science/technology, environment, sports and explainers.
   If feeds are unavailable it falls back to the keyless `web_research.search_web`
   ensemble. Only allowlisted news/government/exam-prep domains with article-shaped
   URLs are accepted; homepages, section pages, quiz/answer-key pages, live blogs,
   stale pages and non-English pages are rejected.
3. Each fresh article is fetched through the SSRF-safe `web_research.fetch_url`
   pipeline, trimmed to one source chunk, and upserted into `catalog.source_docs`
   (stable `ca-<urlhash>` slug, unique content checksum, metadata `{kind:
   current_affairs_daily, date, url, site, published}`).
4. Older daily docs are deactivated so the coverage planner only writes from fresh
   sources, while their approved questions stay in the archive. New items carry
   `as_of_date = <today>` and the normal coverage planner authors questions from the
   fresh chunks through the grounded refill pipeline; the planner counts only today's
   current-affairs items toward the `daily-current-affairs` target.
5. Mixed practice, random, weak review, exam, and non-current-affairs subject/topic
   sets keep the three-day freshness window (`today`, `yesterday` and the day before,
   in the Indian calendar). Current-affairs rows with no `as_of_date` or a date outside
   that window are excluded there, while non-current-affairs items are unaffected.
6. Current-affairs-only practice reaches the full archive. The app at
   `/mcq/current-affairs/` lists questions grouped by day with filters for all time,
   last 3 days, this week, this month, this year, a specific year and a specific day
   (`GET /api/prep/current-affairs?period=...&year=...&date=...`). Sessions accept
   `scope: {kind: "current_affairs", period: "all"|"recent"|"week"|"month"|"year"|"day"|"range", year?, month?, week?, week_start?, date?, from?, to?}`.
   The public answer library at `/site/mcq/current-affairs/` lists explainer pages by
   day for the same archive filters.
7. Every approved catalog MCQ now has a public explainer page. Curated seed items keep
   their static pages under `site/mcq/<slug>/`; generated and current-affairs items are
   rendered on demand at `site/mcq/<fallback-slug>/` (with deterministic
   `stem-fingerprint` slugs, `cover.svg`, related topic hub and the same BlogPosting +
   Quiz JSON-LD). The in-app `slug` and `public_url` fields always point at a live
   explainer page.

Health (`GET /api/prep/health`) exposes a `news` block with today's active document
count, latest source date, freshness and the last refresh task status. Knobs:
`ZIVO_CATALOG_NEWS` (default on; also requires `ZIVO_CATALOG_AGENT`),
`ZIVO_CATALOG_NEWS_MAX_DOCS` (default 8 articles per refresh),
`ZIVO_CATALOG_NEWS_MAX_AGE_DAYS` (default 3), `ZIVO_CATALOG_NEWS_MAX_PER_DOMAIN`
(default 3), `ZIVO_CATALOG_NEWS_FEED_ITEMS` (default 10 per feed),
`ZIVO_CATALOG_NEWS_RETRY_COOLDOWN_SEC` (default 1800 after a terminal failure), and
`ZIVO_CATALOG_NEWS_TODAY` (test-only date override).


### Software engineering curriculum

The software engineering track (`software-engineering`) spans 12 subjects and
40 topics after seeding: programming language fundamentals (Java, C#, JavaScript
and TypeScript, Python, OOP and design patterns), web and full-stack development
(Angular, React, Node.js, Java Spring Boot full stack, .NET ASP.NET Core full
stack, REST APIs and microservices), SQL and DBMS theory, DSA topics, DevOps and
cloud, operating systems and networks, SDLC, testing and automation, security,
system design, data/AI basics, mobile development and company interview questions
(TCS NQT, Infosys, Wipro, Accenture, Cognizant, Capgemini, HCLTech, Tech Mahindra,
Zoho, Amazon, Microsoft and Google fresher patterns). Quantitative aptitude,
logical reasoning and verbal ability stay as standalone subjects outside this
track and are grouped in the dedicated aptitude track below. Each topic ships
with curated study notes in
`catalog_sources.json`, so the coverage planner immediately treats it as cookable
and fills it through the normal grounded refill pipeline. The `company-interview-questions`
topic has three source documents with 64 coverage points plus 22 curated seed MCQs.

With 45 new topics at target 12, the default launch budget (4 tasks per 2-minute
tick, 360 tasks per day, 16 active tasks, 75 words per MCQ) lets the scheduler
cook the whole curriculum in the background without manual launches. The circuit
breaker ignores per-topic source-data dead ends (`no_sources`, `source_too_short`)
so a thin source cannot pause the whole rollout. Production release wiring also
syncs these catalog tuning values and `ZIVO_QUIZ_CONCURRENCY=4` into `/opt/zivo/.env`.

### Aptitude track

The aptitude track (`aptitude`) is a dedicated shelf for quantitative aptitude,
logical reasoning and verbal ability. It links the existing `mathematics`
(Percentages, Ratio and Averages, Profit and Loss, Time Speed and Work,
Probability, Number System and Data Interpretation), `reasoning` (Number Series,
Logical Reasoning and Puzzles, Coding-Decoding and Syllogisms) and
`verbal-ability` (Grammar and Usage, Reading Comprehension, Verbal Reasoning)
subjects, so all 12 aptitude topics sit together in one place. Every topic has
curated study notes in `catalog_sources.json` and feeds the same grounded refill
pipeline, with the SSC CGL/CHSL profile for four-option aptitude practice.

### Knobs

- `ZIVO_CATALOG_AGENT` feature flag (default on; `0` pauses planning, claiming and
  execution of refill tasks without deleting them).
- `ZIVO_CATALOG_REFILL_TARGET` target approved `single_best` items per active topic
  (default 12), `ZIVO_CATALOG_REFILL_BATCH` items per task (default 3).
- `ZIVO_CATALOG_REFILL_PER_TICK` new planner tasks per 2-minute tick (default 4),
  `ZIVO_CATALOG_REFILL_DAILY` daily task cap (default 360),
  `ZIVO_CATALOG_REFILL_MAX_ACTIVE` active refill task cap (default 16).
- `ZIVO_CATALOG_REFILL_COOLDOWN_SEC` retry cooldown for non-source failures (default 21600),
  `ZIVO_CATALOG_REFILL_RETRY_SEC` base backoff (default 60),
  `ZIVO_CATALOG_REFILL_TIMEOUT` per-call Pi timeout (default uses `ZIVO_MCQ_CHUNK_TIMEOUT`).
- `ZIVO_CATALOG_REFILL_BREAKER_FAILS` and `ZIVO_CATALOG_REFILL_BREAKER_WINDOW_SEC`
  pause new coverage planning when recent refill failures dominate (defaults 5 failures
  in 900s) and mark `/api/prep/health` degraded with `refill_paused`.
- `ZIVO_CATALOG_REFILL_RUNNING_STALE_SEC` lets a re-entrant invocation skip an active
  task and lets an operator reclaim a crashed running task after 900s.
- `ZIVO_CATALOG_WORDS_PER_MCQ` capacity density (default 75) and
  `ZIVO_CATALOG_MIN_QUALITY` quality floor (default 50).
- `ZIVO_QUIZ_CONCURRENCY` bounds concurrent Pi MCQ calls per worker process
  (default 4; production release wiring also sets 4).

### Owner admin console

The owner workspace (`public` schema under Google auth) has a read-only console at
`/admin/mcq` (also `/admin`) that shows how catalog generation is progressing and
why it might be paused or slow:

- Overall state and automatic diagnosis (disabled flags, stale or overdue
  `zivo.catalog.ops` schedule, circuit breaker `refill_paused`, stalled tasks,
  ETA backlog, daily budget used, cooling/failed topics, source dead ends, news
  freshness, open reports). Normal gaps between the 2-minute planner batches are
  reported as info with the next tick countdown instead of a false stall warning;
  a tick that enqueues nothing while eligible topics exist raises a real warning.
- Coverage toward the per-topic target, topic-by-topic progress with source count
  and latest task, remaining task/time estimate, item pool, daily refill budget and
  24-hour throughput/cost.
- Live queued/submitted/running tasks with their ETA job, recent task history with
  expandable raw payloads, grouped failure reasons, item reports, current affairs
  docs, pipeline heartbeats, schedule row, tuning flags and active/recent
  MCQ-related ETA jobs plus bulk Studio DAG runs.
- Auto-refresh every 5 seconds (5/10/30 seconds or off), light/dark theme, topic
  and task filters, and a raw JSON endpoint.

Routes live in `feature_admin.py`, the read model in `admin_mcq.py`, and the static
console in `web/admin/`. `GET /api/admin/mcq/status` accepts `recent` and `active`
limits (1-300) and `GET /api/admin/mcq/tasks` accepts `status`, `kind` and
`limit`. Every route is owner-only: other schemas, guests and signed-out requests
receive 403 or 401, and bearer tokens need the `read` or `automation` scope.
`test_admin_mcq.py` covers the snapshot, diagnosis, filters, route gate and owner
identity check.

### Automatic repair for flagged questions

Every learner report (`POST /api/prep/items/<id>/report`) hides the item
immediately and enqueues a high-priority durable `report_triage` task with
`dedupe_key = report:<id>`. The ETA IO handler `zivo.catalog.report_triage`
(`catalog_repair.py`, registered in `eta/handlers/io.py`) runs the repair agent:

1. It snapshots the item, the report reason and note, linked coverage points and
   the strongest available source evidence (the item's source document plus
   active topic documents; generated items keep their linked source chunk).
2. A dedicated isolated Pi writer turn (`tutor_harness.run_mcq_repair` with
   `catalog_repair.MCQ_REPAIR_SYSTEM`) returns strict JSON with one action:
   `fix`, `dismiss` or `retire`, plus `issue`, `confidence`, `reasoning`,
   `summary` and, for fixes, the complete corrected item and a verbatim
   `source_quote`.
3. Fixes pass the same format, grounding, explanation, quality and
   near-duplicate gates as the refill pipeline before anything is published. A
   fix with confidence below `ZIVO_CATALOG_REPAIR_MIN_CONFIDENCE` (default 70%)
   or a fix that collides with an existing item is downgraded to a retirement
   instead of publishing a guess. A correction with no real change is rejected.
4. One transaction locks the item, rechecks duplicates, applies the decision,
   updates the report (`confirmed`/`auto_fixed`, `confirmed`/`auto_retired`,
   `dismissed`/`auto_dismissed`), writes a `catalog.item_revisions` audit row
   with before/after state, resolves the task and updates the
   `catalog.report_triage` heartbeat. A `dismiss` restores `approved` only when
   the item has no other open reports. A `retire` marks the item `retired` and
   enqueues a topic refill (`refill:topic:<topic_id>`) so coverage recovers.
5. In-place fixes also remap unanswered `prep_session_items` snapshots across
   tenant schemas so claimed sessions keep the right option order and answer.
   If the item changed while the agent was running, the task is requeued and
   re-evaluated against fresh state instead of overwriting.

Provider errors, timeouts, invalid JSON and invalid corrections retry through
the task queue with backoff (`ZIVO_CATALOG_REPAIR_RETRY_SEC`, default 30s,
`max_attempts = 3`). After the final attempt the task is marked `failed`, the
item stays hidden, the report stays open and a `repair_failed` revision is
recorded for the owner console. The owner admin console shows recent automatic
decisions, 24-hour fixed/retired/dismissed/failed counts, stale open reports and
failed repair warnings. Setting `ZIVO_CATALOG_REPAIR=0` falls back to the old
deterministic quarantine triage. Migration `p0037` adds
`catalog.item_revisions`. `test_catalog_repair.py` covers fix, dismiss, retire,
low-confidence downgrade, duplicate handling, retry/failure, conflict requeue,
session snapshot sync and the legacy flag path; `test_prep.py` covers the full
HTTP report -> ETA worker -> auto-fix flow.

Knobs: `ZIVO_CATALOG_REPAIR` (default on),
`ZIVO_CATALOG_REPAIR_MIN_CONFIDENCE` (default 70),
`ZIVO_CATALOG_REPAIR_RETRY_SEC` (default 30) and
`ZIVO_CATALOG_REPAIR_TIMEOUT` (default uses `ZIVO_MCQ_CHUNK_TIMEOUT`).

### Local development

The web server never runs background work in-process. For the Prep desk to cook
questions locally, start the scheduler and an IO worker against the same database:

```bash
PORT=8787 ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python tutor_app.py
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python run_eta_worker_io.py
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python run_eta_scheduler.py
```

Production already runs these as separate `worker-io` and `scheduler` services/pods.

## Exam-paper artifact gates and previous-year parser cleanup

Catalog items from every source now pass one deterministic exam-artifact gate
before publish and during review, verification, repair and legacy quality audit.
`mcq_standalone.py` defines `text_artifact_issue`, `strip_scoring_annotations` and
`item_artifact_issue`; `mcq_formats.py` calls the same checks from its shared
validators.

- Rejected stem, option and explanation artifacts: scoring metadata such as
  `(+2, -0.5)`, `(+2, -2/3)`, `(+2/-0.5)`, `(2 marks)`, `[1 mark]` and
  `Marks: 4` (code `scoring_artifact`).
- Rejected option structure: a nested option-label run such as
  `a. aecdb b. ecdba c. adebc d. edcba` inside one option (code
  `embedded_options`).
- `sentence_rearrangement` validates that the stem prints the labelled sentence
  parts and that every option is a pure ordering code over those labels with no
  repeated or unknown labels. The shared `item_structure_issue` check catches
  any rearrangement stem paired with sentence fragments as options (code
  `misplaced_rearrangement_parts`), even when the row is stored as `single_best`.
- The gates run in `mcq_formats.validate_item`, `mcq_studio.parse_chunk_reply`
  (including option self-containment), `mcq_studio.apply_review_reply` pass,
  `catalog_supply._item_is_standalone`, `catalog_verify.apply_verify_reply`
  pass and fix (with `scoring_artifact`, `embedded_options` and `format_error`
  in `CRITICAL_ISSUES`), `catalog_repair.validate_fixed_item` and dismiss, and
  `catalog_papers._is_objective_mcq`, `_normalize_options` and
  `_publish_paper_items` including pending answer-key publishes.
- `catalog_papers.py` strips scoring annotations during text normalization and
  parsing, enumerates every sequential option-marker run and selects the
  trailing answer-choice group. Sentence parts labelled A-E therefore stay in
  the stem while the inline `a. ... b. ... c. ... d. ...` choices become the
  four real options, with the answer key mapped to the ordering option.
- Topic resolution detects English/verbal, reasoning and numerical CSAT cues
  and routes those questions to `verbal-ability`, `reasoning` or `mathematics`
  fallback topics instead of the first subject in the pool. `infer_exam`
  recognises CSAT and Paper II papers, and `upsc-cse-prelims` lists the CSAT
  subjects in both `exam_directory.py` and `catalog_seed.json`.
- The legacy quality audit (`catalog_quality.py`) query now pre-filters stem,
  option and explanation text for scoring tags, option-marker runs and
  arrangement stems, and prioritises those candidates. Scoring-only marks are
  stripped deterministically with a `catalog.item_revisions` row; misplaced
  sentence parts become `structure:misplaced_rearrangement_parts` and are
  quarantined for report triage; embedded option runs are quarantined and
  queued to report triage repair; valid verbal previous-year rearrangement
  items in unrelated subjects are moved to `previous-year-verbal-ability` with
  a `catalog.item_revisions` row. Report notes and the repair, review,
  verification and authoring prompts all describe these defects, and deploy
  verification asserts the structural gates are live on the production app
  container.
