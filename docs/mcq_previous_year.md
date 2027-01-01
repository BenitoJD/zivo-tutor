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
4. `parse_questions_from_text` handles numbered papers (letter or numbered
   options, four or five options, shared assertion-reason option preambles,
   inline `Ans:` markers) and bullet Q&A pages with `Answer:` markers.
   `parse_answer_key` parses numbered keys and marking-scheme tables. A key can
   arrive before or after its paper; keys live in `catalog.paper_answer_keys` and
   are paired by exam, year and subject tokens. Papers waiting for a key stay in
   `needs_key` status with their parsed questions, and the crawler queues a
   follow-up answer-key search.
5. Published questions are deduplicated by the global question fingerprint and
   inserted into `catalog.items` as `single_best` with
   `source_ref.kind = "previous_year"` and `payload.previous_year`
   (`exam_slug`, `exam_title`, `year`, `paper_slug`, `paper_title`,
   `question_no`, `source_url`, `source_site`). Confident topic matches keep
   their catalog topic; otherwise a per-subject `previous-year-<subject>` topic
   is created lazily, so questions stay in their exam subject shelf without
   being mislabelled under an unrelated topic.

Queries re-arm after `ZIVO_CATALOG_PAPERS_QUERY_COOLDOWN_SEC` (default 2 days),
follow-up answer-key queries after 6 hours, and fetched official index pages are
re-queued after 2 days, so newly published papers and keys are discovered on
later cycles. `catalog_ops.catalog_health()` reports `previous_year` counts under
`previous_year` and heartbeat `catalog.papers_refresh`.

## Storage (public migration p0038)

- `catalog.previous_year_papers`: one row per discovered paper with exam, year,
  source URL, answer-key URL, checksum, status (`discovered`, `parsed`,
  `needs_key`, `published`, `failed`), item/question counts and metadata.
- `catalog.paper_sources`: crawl frontier of paper, answer-key and index URLs
  with priority, depth, attempts and backoff.
- `catalog.paper_queries`: seeded and follow-up search queries with re-arm time.
- `catalog.paper_answer_keys`: parsed numbered answer maps keyed by exam/year
  and source URL.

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

## Tests

`test_catalog_papers.py` covers the two-column PDF layout, numbered and bullet
parsers, answer-key matching, URL trust filters, query seeding, live-style mock
crawl cycles (answer key before or after paper, link discovery, deduplication),
planner and ETA handler wiring, the previous-year scope/overview API, the paper
write-up source links and the public/app surfaces. Live verification against `iquorbit.com` UPSC Prelims 2024
published 82 answered questions, and official CBSE Class X Science 2025-26 SQP
and marking scheme PDFs published 17 answered questions.
