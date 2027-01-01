# India exam directory, discovery, syllabus analysis and exam MCQ cooking

Zivo MCQ now carries a broad English-medium India exam directory and keeps
learning from the open web for every exam area.

## Exam directory

`exam_directory.py` defines 120 curated Indian exams covering:

- Civil services: UPSC CSE Prelims, UPSC CSAT and 21 state PSCs (UPPSC, BPSC,
  MPPSC, RPSC, MPSC, WBPSC, TNPSC, KPSC, APPSC, TGPSC, GPSC, HPSC, PPSC, UKPSC,
  OPSC, JPSC, APSC, Kerala PSC, HPPSC, CGPSC, JKPSC).
- SSC: CGL, CHSL, MTS, CPO, GD Constable, Stenographer and Junior Engineer.
- Banking and insurance: IBPS PO, IBPS Clerk, IBPS SO, SBI PO, SBI Clerk, RBI
  Grade B, RBI Assistant, NABARD Grade A, LIC AAO, NICL AO and SEBI Grade A.
- Railways, defence and police: RRB NTPC, Group D, ALP, JE, Technician; UPSC
  CDS and NDA, AFCAT, CAPF AC, Territorial Army, Coast Guard, Agniveer and state
  police exams.
- Teaching and research: CTET/TET, UGC NET, CSIR NET, state TET, KVS and DSSSB.
- Entrance and professional: JEE Main and Advanced, BITSAT, VITEEE, MHT CET,
  KCET, WBJEE, TS/AP EAMCET, COMEDK, GATE, NEET UG/PG, INI CET, CUET UG/PG,
  CAT, MAT, XAT, CMAT, NMAT, SNAP, CLAT, AILET, NID, NIFT, UCEED, NATA, NCHM
  JEE, ICAR UG, CA Foundation, CS Executive and CMA Foundation.
- School boards: CBSE Class 10 and 12, ICSE Class 10, ISC Class 12, UP Board,
  Bihar Board, Maharashtra Board, Tamil Nadu Board, Karnataka Board, Kerala
  Board, West Bengal Board, Rajasthan Board, MP Board, Gujarat Board, AP Board,
  Telangana Board, Punjab Board and Haryana Board.

Every exam is English-medium (`language = "en"`) and maps to the existing
subject catalog, an MCQ Studio exam profile and previous-year/syllabus query
seeds. The directory is stored in `catalog.exam_directory` and synced into
`catalog.exams` plus `catalog.exam_subjects` by `catalog_seed.ensure_catalog`,
so every exam appears in the app exam shelf, search and exam detail page.

## Per-exam MCQ blueprints and question formats

`exam_profiles/catalog.json` now holds 66 validated exam profiles and
`exam_blueprints/catalog.json` covers every one of the 120 curated directory
exams. Each blueprint names its profile and can override paper pattern
(questions, marks, duration, negative marking, option count, sections, mode),
format mix, authentic question types, question styles, directives, notes and
source URLs. `exam_directory._exam` resolves the profile from the blueprint;
`catalog_supply._catalog_profile(topic, profile_id, exam_slug)` merges the
blueprint for exam-scoped refill tasks. The MCQ authoring prompt now includes
`EXAM PAPER PATTERN`, `AUTHENTIC QUESTION TYPES` and `EXAM QUESTION STYLES`
alongside the profile directives. Exam detail and analysis API responses include
the merged `blueprint` for the learner-facing shelf.

The format registry enables `fill_blank`, `error_spotting`,
`sentence_rearrangement`, `logical_puzzle`, `multi_select` and
`numerical_entry` alongside single-best, assertion-reason, statement,
match-list, sequence, exception, case/passage, numerical-calculation and
data-interpretation items. Assertion-reason items accept both four-option and
five-option papers (five-option states use five choices including a not-known
fifth option where notified).

`multi_select` (MSQ) items store their answer as a sorted JSON array of all
correct option indexes, with one or more correct options. `numerical_entry`
(NAT/TITA/NCQ) items have no options and store `{"value": number, "tolerance":
number}` so decimal answers and rounding ranges are graded consistently.

Public migration `p0042` replaces the old single `catalog.items.answer_idx`
column with canonical JSONB `answer` storage. Tenant migration `t0033`
generalizes `prep_session_items.correct_display`, `prep_session_items.response`
and `prep_item_history.last_response` to the same canonical shapes, and gives
`question_bank` a `format` column with JSONB `answer` so MCQ Studio packs and
bulk export/import preserve every format. Profiles and blueprints for JEE Main,
JEE Advanced, WBJEE, GATE, UCEED, NATA and CAT now author these question types
directly instead of emulating them with statement-combination or four-option
single-best items. Prep practice renders multi-select checkbox-style controls
and numeric-entry input, grades both formats, and public explainer pages render
the same answers and self-check controls.

## Autonomous exam discovery

Search cycles seed six exam-discovery queries. Result titles and snippets are
scanned for English-medium Indian exam names (for example `JSSC CGL`). Unknown
names enter `catalog.exam_directory` as `candidate` rows; a second independent
sighting promotes the exam to `active`, adds it to `catalog.exams` with
inferred subjects and profile, and the next query-seeding pass creates its
previous-year, answer-key and syllabus queries. Broad single acronyms, paper
noise phrases and already-known exams are filtered out, and promotions are
capped per cycle (`ZIVO_EXAM_DISCOVERY_MIN_SEEN`, default 2, and
`ZIVO_EXAM_DISCOVERY_MAX_PROMOTE`, default 4).

## English-only crawling and syllabus analysis

`catalog_papers.py` now runs three query families with fair round-robin
scheduling:

1. Previous-year paper and answer-key queries for every directory exam and its
   configured recent years (`previous_paper`, `answer_key`, `official`).
2. Syllabus queries (`syllabus`) for every exam. Fetched pages/PDFs pass an
   English-language gate; non-English documents are rejected. Accepted syllabi
   are parsed by `exam_analysis.extract_syllabus_analysis` into sections, items,
   keywords and subject hints and stored in `catalog.exam_syllabi`.
3. Exam-discovery queries (`exam_discovery`).

Syllabus pages are re-crawled after the syllabus cooldown, and linked syllabus
PDFs are queued from HTML syllabus pages. Question parsing keeps rejecting
non-English or partially garbled questions, so only English MCQs publish.

## Exam analysis API and UI

`exam_analysis.analyze_exam` combines published previous-year papers, catalog
items and active syllabi for one exam into:

- paper totals, years covered, latest year, answer-key coverage and year trend
- question paper analysis: subject and topic distribution, formats, difficulty,
  recurring keywords and total questions
- syllabus analysis: sources, parsed sections with items, keywords, subject
  hints, covered topics, missing syllabus subjects, questions outside syllabus
  subjects and keyword overlap
- readiness score, status (`empty`, `early`, `developing`, `strong`) and
  actionable suggestions

Routes:

- `GET /api/prep/exams/<slug>` includes `analysis` on the exam detail payload.
- `GET /api/prep/exams/<slug>/analysis` returns the full analysis.
- `GET /api/prep/previous-year` includes a compact `insight` per exam (topics,
  subjects, keywords, syllabus flag and readiness).
- `GET /api/prep/home` exposes `paper_count`, `syllabus_count` and
  `has_syllabus` on every exam card.

The app exam detail page renders the analysis cards (paper and syllabus
analysis, topic bars, keyword chips, syllabus sections, source links and
readiness), and the previous-year shelf shows an insight strip per exam.

## Cooking MCQs for exam areas

`exam_analysis.plan_exam_cooking` enqueues bounded exam-scoped `refill` tasks
for active exams with published papers or active syllabi. The task scope is
`{"kind": "exam", "exam_slug": ...}` so the existing coverage refill pipeline
picks the exam's least-covered subject topic, authors MCQs with the exam's
linked profile, deduplicates and publishes them into the catalog. The
`catalog_supply` profile resolver now accepts a `preferred_exam` and falls back
to `catalog.exam_directory.profile_id`, so new exams (for example UPPSC,
banking clerk, state boards) use their own MCQ blueprint.

Cooking is bounded by `ZIVO_EXAM_COOK_PER_CYCLE` (default 1) and
`ZIVO_EXAM_COOK_COOLDOWN_SEC` (default 43200), plus the existing catalog supply
active-task, daily-cap and concurrency limits.

## Storage and tests

Public migration `p0039` adds `catalog.exam_directory` and
`catalog.exam_syllabi` and widens `catalog.paper_sources.kind` to include
`syllabus`.

- `test_exam_directory.py` covers the directory breadth, English-only flags,
  profile mapping, discovery extraction/noise filtering, candidate promotion,
  syllabus storage/analysis, syllabus crawl and non-English rejection, exam
  detail/analysis API, previous-year insights and exam cooking planner.
- `test_catalog_papers.py` covers the expanded query seeding, syllabus and
  discovery templates, and the previous-year shelf.
- Live checks stored official/career syllabus pages as parsed English syllabi
  (for example UPPSC syllabus HTML and linked PDF) and published previous-year
  MCQs through the existing pipeline.
