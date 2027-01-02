# Previous year question papers

The MCQ desk has a dedicated **Previous year papers** place at `/mcq/previous-year/`
(`web/mcq/app.html`, `web/features/prep.js`) with a matching public shelf at
`/site/mcq/previous-year/` (`mcq_explainers.render_previous_year_page`). The shelf
is grouped by exam and year and can be practised whole, by exam, by year or by
one paper through the normal Prep session engine (`scope.kind = "previous_year"`).

## Crawl loop

`catalog_papers.py` owns a durable, self-expanding crawler that runs on the
existing ETA IO worker inside `catalog_ops.ops_tick`:

1. `plan_paper_refresh` seeds search queries for every exam family in
   `PAPER_EXAMS` and the last `ZIVO_CATALOG_PAPERS_YEARS_BACK` years, seeds
   official index pages (CBSE SQP/board papers, UPSC previous papers, CTET), and
   enqueues one bounded `papers_refresh` task whenever queries or queued links
   are due.
2. `run_cycle` claims a few due queries, searches the keyless `web_research`
   stack, queues public PDF/HTML paper candidates in `catalog.paper_sources`,
   then fetches a bounded batch of due links. Fetches use pinned-DNS SSRF checks,
   redirect re-validation and byte caps. Trusted official `.zip` archives of
   question paper PDFs are unpacked safely with per-file and total size caps.
3. PDFs are extracted with `pdftotext -layout`, a whitespace-projection
   two-column splitter, pypdf fallback and local OCR fallback. HTML pages use
   trafilatura plus anchor discovery so marking schemes, answer keys and more
   papers are queued for later cycles.
4. Before any paper is stored, `paper_source_issue()` rejects textbook or NCERT
   solution chapters, non-English or legacy-font garbled text, and documents
   whose title, URL and text do not identify the inferred exam. Genuine
   question-only papers are accepted; they do not need an attached answer key.
5. `parse_questions_from_text` handles numbered papers (letter or numbered
   options, four or five options, shared assertion-reason option preambles,
   inline `Ans:` markers) and bullet Q&A pages with `Answer:` markers.
   `parse_answer_key` parses numbered keys and marking-scheme tables. A key can
   arrive before or after its paper; keys live in `catalog.paper_answer_keys` and
   are paired by exam, year and subject tokens. Whenever a key arrives, its
   answers are stored as untrusted candidate hints on the matching question
   rows; they never publish an item directly while question research is on.
6. With `ZIVO_CATALOG_PYQ_RESEARCH=1` (set in production), every parsed question
   is stored in `catalog.previous_year_questions` one by one, including papers
   with no answers or explanations. Research then resolves, explains and
   verifies each question before publication (see below). With the flag off,
   the legacy direct-publish test path remains for local unit tests only.

## Per-question answer research

The question-only case is the primary path, not an error state:

- `pyq_research.sync_paper_questions` saves every parsed question with
  `stem`, `options`, `source_answer` (optional hint), `source_explanation`
  (optional hint), `source_kind` and `status = queued`. Obvious garbled or
  malformed questions are rejected during the precheck before any web or LLM
  call is spent.
- `plan_question_research` runs in `catalog_ops.ops_tick` and enqueues bounded
  one-question `pyq_question_research` ETA tasks. The executor
  `handle_question_research_task` sets the row to `researching`, researches
  exactly one question and always returns the row to a durable state.
- `gather_question_evidence` builds question-specific search queries, searches
  the keyless web stack, filters results to official exam domains, established
  education/reference sites and trusted suffixes, reads up to the configured
  number of pages and builds numbered `[Source N]` evidence blocks with exact
  excerpts and answer hints. The paper's own source URL and answer-key URL are
  fetched directly first, then search results are ranked by query relevance,
  paper identity and trust tier so generic exam homepages do not crowd out
  actual question/solution pages. Letter (`Answer: B`) and numeric (`Answer (3)`)
  answer forms are both extracted as zero-based hints. Post-publish verifier web
  evidence searches the exact question stems and drops off-topic fetched pages,
  and review/verification gates fail closed when their writers are unavailable.
- The dedicated `MCQ_PYQ_RESEARCH_SYSTEM` Pi examiner receives the question,
  options, the untrusted candidate answer/explanation from the paper or key and
  the numbered web evidence. It returns `answer` (zero-based index or -1),
  `confidence`, `answer_origin`, a standalone `solution`, verbatim citations
  and `needs_review`. A candidate answer key is explicitly a hint and is
  overridden when the evidence disagrees with it.
- `parse_research_reply` requires a valid in-range answer, confidence at or
  above `ZIVO_CATALOG_PYQ_RESEARCH_MIN_CONFIDENCE` (default 0.80), a
  substantive solution and at least one citation to a trusted evidence source.
  Missing evidence, conflicting evidence, low confidence and unresolved
  answers are never published.
- `apply_research_result` builds structured option notes through the shared
  explanation builder, generates the reading passage, runs the full
  deterministic MCQ rubric with `require_passage=True`, checks global
  uniqueness, resolves the catalog topic, and only then inserts or upgrades the
  item as `approved`. Items store `payload.pyq_research` and
  `source_ref.research` with answer origin, confidence, citations, queries,
  source candidate and timestamps. Existing quarantined previous-year items
  linked to a question are re-researched and upgraded in place.
- Unresolved questions are retried with backoff up to
  `ZIVO_CATALOG_PYQ_RESEARCH_MAX_ATTEMPTS` and then quarantined for audit.
  Provider and gateway outages (429 cooling, 402 balance, timeouts) are treated
  as transient infrastructure failures: they keep verified research cached,
  do not consume question attempts, do not quarantine questions, and pause the
  planner while the provider is unhealthy.
  Exact duplicates become `duplicate` and never create duplicate items.
- Paper counts expose approved `item_count` and total `question_count`;
  `metadata.research` reports queued, researching, published, duplicate,
  rejected and quarantined counts. A paper moves to `published` once open
  research is finished and approved items exist; `researching` papers stay off
  the public shelf until they are complete.

`catalog_ops.catalog_health()["previous_year"]["research"]` reports rolling
question counts, due rows, active tasks and the latest result heartbeat.

Queries re-arm after `ZIVO_CATALOG_PAPERS_QUERY_COOLDOWN_SEC` (default 2 days),
follow-up answer-key queries after 6 hours, and fetched official index pages are
re-queued after 2 days, so newly published papers and keys are discovered on
later cycles. `catalog_ops.catalog_health()` reports `previous_year` counts under
`previous_year` and heartbeat `catalog.papers_refresh`.

## Storage (public migrations p0038 and p0048)

- `catalog.previous_year_papers`: one row per discovered paper with exam, year,
  source URL, answer-key URL, checksum, status (`discovered`, `parsed`,
  `needs_key`, `researching`, `published`, `rejected`, `failed`),
  approved-item/question counts and metadata.
- `catalog.previous_year_questions` (p0048): durable per-question research
  queue with `paper_id`, `question_no`, `stem`, `options`, optional
  `source_answer`/`source_explanation`, `source_kind`, status (`queued`,
  `researching`, `published`, `duplicate`, `rejected`, `quarantined`),
  `item_id`, resolved `answer`, `confidence`, `research` JSONB, attempts,
  next research time and last error.
- `catalog.paper_sources`: crawl frontier of paper, answer-key and index URLs
  with priority, depth, attempts and backoff.
- `catalog.paper_queries`: seeded and follow-up search queries with re-arm time.
- `catalog.paper_answer_keys`: parsed numbered answer maps keyed by exam/year
  and source URL, including marking-scheme explanations.

Migration `p0048_previous_year_question_research` also cleans the legacy
catalog: it rejects textbook/NCERT solution pages, quarantines their items,
deletes those bogus answer keys, recomputes paper item counts from approved
items only, backfills `previous_year_questions` from stored pending questions
and existing previous-year items, and moves papers with open questions to
`researching`.

## API and UI

- `GET /api/prep/previous-year?exam_slug=&year=&paper_slug=`: grouped exams,
  years, published papers and a recent question preview without answer keys.
- `POST /api/prep/sessions` with `{"scope": {"kind": "previous_year",
  "exam_slug": "school-boards", "year": "2025"}}` (all filters optional) serves
  only previous-year questions; `paper_slug` narrows to one paper.
- `GET /api/prep/home` includes `previous_year: {papers, questions, exams}`.
- `/mcq/previous-year/` mounts the standalone practice desk view with exam/year
  filters, paper cards and one-tap practice by exam, year or paper.
- `/site/mcq/previous-year/` renders the crawlable public shelf with CollectionPage
  and ItemList JSON-LD.
- `/site/mcq/previous-year/<paper-slug>/` renders a readable blog-style write-up for
  each paper (metadata, questions, options, answers, explanations and explainer links).
  Previous-year question source links in Prep and on public explainer pages point here
  instead of directly at the source PDF; the page keeps the original paper and answer
  key URLs as shareable external links. Zivo never hosts or proxies the PDF itself.
- `GET /api/prep/previous-year` paper entries include `writeup_url` for the Prep paper
  card link.

## Configuration

| Variable | Default | Purpose |
|---|---:|---|
| `ZIVO_CATALOG_PAPERS` | `1` | Feature flag (also needs `ZIVO_CATALOG_AGENT`) |
| `ZIVO_CATALOG_PAPERS_INTERVAL_SEC` | `600` | Minimum gap between crawl cycles |
| `ZIVO_CATALOG_PAPERS_RETRY_SEC` | `600` | Retry delay after a failed cycle |
| `ZIVO_CATALOG_PAPERS_MAX_QUERIES` | `5` | Queries claimed per cycle |
| `ZIVO_CATALOG_PAPERS_MAX_LINKS` | `8` | Sources fetched per cycle |
| `ZIVO_CATALOG_PAPERS_QUERY_COOLDOWN_SEC` | `172800` | Re-arm interval per query |
| `ZIVO_CATALOG_PAPERS_FOLLOWUP_COOLDOWN_SEC` | `21600` | Re-arm interval for answer-key follow-ups |
| `ZIVO_CATALOG_PAPERS_YEARS_BACK` | `8` | Years seeded per exam family |
| `ZIVO_CATALOG_PAPERS_MAX_DEPTH` | `2` | Link-following depth from index pages |
| `ZIVO_CATALOG_PAPERS_MAX_QUESTIONS` | `200` | Question cap per paper |
| `ZIVO_CATALOG_PYQ_RESEARCH` | off locally, `1` in deploy | Enable per-question web research instead of direct key publication |
| `ZIVO_CATALOG_PYQ_RESEARCH_MIN_CONFIDENCE` | `0.80` | Minimum confidence for publishing a researched answer |
| `ZIVO_CATALOG_PYQ_RESEARCH_PER_TICK` | `2` (`20` in deploy) | Research tasks enqueued per scheduler tick |
| `ZIVO_CATALOG_PYQ_RESEARCH_MAX_ACTIVE` | `8` (`20` in deploy) | Maximum in-flight research tasks |
| `ZIVO_CATALOG_PYQ_RESEARCH_TIMEOUT` | `150` | Per-question LLM research timeout in seconds |
| `ZIVO_CATALOG_PYQ_RESEARCH_MAX_ATTEMPTS` | `3` | Retries before an unresolved question is quarantined |
| `ZIVO_CATALOG_PYQ_RESEARCH_COOLDOWN_SEC` | `21600` | Retry cooldown base for unresolved questions |
| `ZIVO_CATALOG_PYQ_RESEARCH_PAGES` | `6` (`6` in deploy) | Trusted evidence pages read per question |
| `ZIVO_CATALOG_PYQ_RESEARCH_QUERIES` | `3` | Web search queries per question |
| `ZIVO_CATALOG_PYQ_RESEARCH_MIN_SOURCES` | `1` | Minimum cited trusted sources for publication |
| `ZIVO_CATALOG_PYQ_RESEARCH_BREAKER_FAILS` | `5` | Pause research planner after repeated failures |
| `ZIVO_CATALOG_PYQ_RESEARCH_BREAKER_WINDOW_SEC` | `900` | Failure window for the research breaker |

## Tests

`test_catalog_papers.py` covers the two-column PDF layout, numbered and bullet
parsers, answer-key matching, URL trust filters, query seeding, live-style mock
crawl cycles (answer key before or after paper, link discovery, deduplication),
planner and ETA handler wiring, the previous-year scope/overview API, the paper
write-up source links and the public/app surfaces.

`test_pyq_research.py` covers fake solution-page, garbled-paper and exam-mismatch
rejection, question-only paper persistence, untrusted key hints, trusted-source
evidence ranking, low-confidence and uncited rejection, one-question planner and
task handler execution, in-place upgrading of quarantined previous-year items,
unresolved retry/quarantine behavior and idempotent task replay. Live
verification against `iquorbit.com` UPSC Prelims 2024 published 82 answered
questions, and official CBSE Class X Science 2025-26 SQP and marking scheme
PDFs published 17 answered questions in the legacy direct-key path.
