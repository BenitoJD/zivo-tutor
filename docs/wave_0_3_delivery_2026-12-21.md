# Wave 0-3 delivery report - 2026-12-21

Implementation of Waves 0 through 3 from [fix_plan_2026-12-21.md](fix_plan_2026-12-21.md) on top of the schema v18 tree.

## Shipped

### Wave 0 foundations

- **Versioned schema waves (schema v21):** `_SCHEMA_WAVES` and `_PUBLIC_SCHEMA_WAVES` in `history_db.py`, applied once per schema under the existing advisory lock. New tables/columns cover the review ledger, exam stats, turn ids, document URLs, memory pause, safety reports, reading attempts, doc citations, jobs, client ops, audio lessons, language drills, goal-space collections, share links, report shares, API tokens, webhook deliveries, event marks, busy blocks, FTS indexes, public access requests and the public share registry.
- **Registry coverage:** `_EXPORT_TABLES`, `_SERIAL_TABLES`, export session filters, generic merge fallback, dynamic `delete_all_data`, sessionless ledger merge and `test_schema_migrations.py` (v18 fixture upgrade, idempotent rerun, registry completeness, public waves).
- **Route hooks and feature assets:** `feature_routes.py` auto-discovers `feature_*.py` modules; `tutor_app.py` dispatches pre-auth GET, public POST, raw POST, JSON POST, GET, PATCH and DELETE hooks, with `/features/*` serving and a loader (`web/features/loader.js`) for feature UI scripts.
- **Core hardening:** quota reset metadata (`reset_at`, `retry_after_sec`) and the shared 429 payload with `Retry-After`; stdlib DB pool (`db_pool.py`, per-checkout `search_path`, `ZIVO_DB_POOL=0` rollback); OAuth `next` cookie and safe redirect guard; session epoch claims plus DB-backed revocation; turn replay idempotency; digest calendar event with RRULE/VALARM; service worker v15 share-target capture and manifest handlers.

### Wave 1 fast starts

- **Learning and practice:** exam misses to review (`POST /api/exams/<id>/review-misses`), calibration in `/api/review/insights`, leech rescue helpers, `study_kit` quiz accuracy fix and completed-plan preservation, quiz-pack export/import, library block replay.
- **Voice:** client sentence prefetch, Listen transcript panel, recap add-to-review/listen endpoints, reading coach Hear model, voice sample preview.
- **Sources:** Add link web and YouTube ingestion (`POST /api/documents/from_url`), source badges, Open original, focus-ranked Notes/Diagrams generation, searchable paged preview hooks.
- **Activation and growth:** starter sheet with sample lesson, `?q=` prefill, OAuth `next` continuity, waitlist/access request API and login forms, 429 banner/pill/80 percent warnings, past weekly review history, recap loose ends in digest, snooze/pacing hooks.
- **Trust and personalization:** sign out everywhere endpoint, report-this-reply table/API/UI, backup delete endpoint/UI, reading comfort panel, calm mode, SVG text alternatives, memory edit/pause/undo, browser timezone capture.

### Wave 2 core loops

- **Ledger:** typed block, code-review and quiz-pack seeding; `POST /api/review/attempt`; exam miss handling; question-bank stats; forecast endpoint; oral say-it-back keyword grading and rubric items; snooze-aware queue/summary.
- **Practice tools:** expression equivalence, worked step checks, graph and SQL study blocks with hidden `sql_refs`, SQL lab panel, Anki/TSV import, library replay, printable worksheets, selection block support.
- **Voice and reading:** quota-aware sentence TTS endpoint (`GET /api/tts?part=N` plus `speak:"sentences"` chat contract), Listen transcript/seek/export, spoken review room, Unicode reading coach v2 with Spanish/Hindi/Marathi passages and persisted attempts.
- **Sources:** citable attachment context with `[S#:P#]` tags validated into `doc_citations`, citation chips and hydrate endpoint, PPTX/XLSX/EPUB ingestion, focus-ranked studios, grouped library search, goal-space collection binding and source inheritance in `/api/chat`.
- **Progress and wellbeing:** weekly follow-through and report extras endpoints plus UI chips; review snooze; plan `done_at`.
- **Personalization:** vocabulary due context injected into the learner prompt and cache extras; preference cleaners for reading comfort, timezone/locale and reduce motion; curriculum pack loader, coverage API/selection and Progress/weekly coverage UI.
- **Reliability:** durable bounded job runner (`job_runner.py`, tenant `jobs` table, fair queue, deadlines, cancel, reconciliation, poll cache), `/api/jobs` routes, DB connection pooling.

### Wave 3 sharing, integrations and audio study

- **Sharing:** tenant share/report-share tables with public `share_registry`; pre-auth `/s/<token>`, `/s/<token>/diagram` and `/share/report/<token>` pages with CSP, `noindex`, no-store, expiry, revoke and view counts; authenticated share APIs; deletion revokes links; restore/delete-all resync the registry; share tokens redacted from logs; quiz pack JSON export/import.
- **Integrations:** scoped API tokens (hashed, `zvp_` format, expiry, revoke, scope map), Bearer auth path with tenant activation and scope enforcement, `ZIVO_TOKEN` support in `zivo_mcp.py`, durable webhook delivery queue with retry/backoff/dead-letter/log routes and extra event names, LMS feed sync helper with failure backoff, busy-block import and a periodic LMS/deadline watcher.
- **Audio study:** audio lessons (script generation, segment synthesis, list/get/retry/delete, notes handoff), lecture/audio upload transcription through jobs with `[MM:SS]` text, language-aware listening and upload transcription, language drills, voice review sessions, pronunciation/reading attempts.
- **Capture:** manifest share target, file handlers and protocol handler; service worker POST stash with 303 redirect; client capture bridge reads the stash, prefills text and adds shared files to the upload queue; bookmarklet in Help/Account.

### Follow-up completion (2026-12-21)

All previously listed Wave 0-3 partials were completed on top of the delivery above:

- **Wave 0 foundations:** `.github/workflows/ci-cd.yml` splits verification into parallel `unit` (unit tests + text policy) and `browser` (headless Chrome QA) jobs; static legacy assets are centralized in `WEB_PUBLIC_ASSETS` / `_serve_public_asset` in `tutor_app.py`; new `flags.py` provides the central environment flag/number/text helpers wired into `db_pool.py` and `tutor_app.py`.
- **Wave 1:** public site CTAs now use `{{APP_BASE}}/?q=...` intent links (with `scripts/build_site.py --app-base` token resolution); learner timezone is threaded through `_learner_local_tz`, `_today_iso`, `_week_start_local`, digest, weekly follow-through, progress reports, plan generation and `build_ics`, with explicit Asia/Kolkata and America/Los_Angeles DST tests.
- **Wave 2:** `create_exam` accepts `shuffle` and `shuffle_seed`/`seed`, ranks candidates by least recent exposure, seeded-shuffles items and options with answer remapping, and stores shuffle metadata; `/api/banks` now returns enriched attempt counts/top wrong picks rendered in the question-bank rows; Pi-backed oral recall grading (`tutor_harness.run_recall_coach`, `oral_recall.grade_with_pi`, strict JSON validation, untrusted-data framing, `ZIVO_ORAL_PI=1` gating and deterministic fallback) is wired into say-it-back; focus/plan/Today's Three metrics are merged into `_window_metrics`, `progress_report` JSON/CSV/HTML and `GET /api/weekly_review`; the offline practice pack and idempotent sync outbox live in `feature_offline.py`, `web/features/offline_outbox.js` and `test_offline_outbox.py`; diagram illustrator, Notes studio, Diagrams studio generate/refine and pregen hint jobs are migrated onto the durable job runner (`studio_jobs.py`): studio POSTs return 202 with `job_id`, handlers persist results and failures with bounded results/fallback SVGs, `/api/diagram_job` keeps its legacy fields (running maps to pending), cancel propagates to Pi process termination, and `web/notes.js`/`web/diagrams.js` poll `/api/jobs/<id>` with 0.7 s x1.5 backoff capped at 5 s, pause when hidden, show progress/error and expose Cancel. Answer cache still intentionally skips storing document-cited replies so citation tokens never enter cache (per D4).
- **Wave 3:** `study_kit.build_study_plan` accepts deadlines, busy blocks, timezone and start hour, adds one bounded deadline-prep block per active deadline (nearest first, respecting day budget and avoiding busy slot overlaps), and is fed by `lms_sync.upcoming_deadlines` and busy blocks from digest, `/api/plan`, plan generation, `replace_generated_plan`, `calendar_events` and the `.ics` feed; public share pages now link a real pre-auth `/share.css` stylesheet (plus `/share.js` stub) and emit generated flat 1200x630 SVG Open Graph cards at `/share/og/<token>.svg` with `og:image`/twitter metadata, no-store/noindex headers and revocation-aware 404s.
- **Browser QA:** new `qa_wave_features.js` exercises the Wave 0-3 UI surfaces (Today, Review room including say-it-back, Practice hub, Progress, Settings, Account, Sources, Notes/Diagrams focus, Listen/voice review, report replies, failed-send retry, Light/Dark, 1440/390/280 layouts and the flat guard) with seeded PostgreSQL data and runs in the CI `browser` job after `qa_offline_page.js`; plus `test_studio_jobs.py`, `test_wave2_completion.py`, `test_oral_recall_pi.py`, `test_offline_outbox.py`, `test_share_cards.py` and `test_qa_wave_features.py` cover the completion work.

## Verification

- **Unit suite:** `.venv/bin/python -m unittest discover -p 'test_*.py'` with `ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test` -> **939 tests OK** (includes the original Wave 0-3 suites plus follow-up tests `test_wave2_completion.py`, `test_studio_jobs.py`, `test_oral_recall_pi.py`, `test_offline_outbox.py`, `test_share_cards.py` and `test_qa_wave_features.py`).
- **Static checks:** `qa_text_policy.py` PASS over all text files; `py_compile` all Python; `node --check` all 12 feature scripts, `web/notes.js`, `web/diagrams.js`, `web/sw.js` and `qa_wave_features.js`.
- **Live smoke:** started the server against `zivo_tutor_test` and verified `/`, feature asset serving, health, curriculum, review insights/forecast/attempt/snooze, weekly history/extras, report extras, vocab context, grouped library search, jobs, tokens (create, Bearer use, invalid Bearer 401, cookie-only 403), public note and report share pages (with revocation), quiz pack export/import, Anki TSV import, reading passages, language drill, voice review start, busy ICS import and access-request, with no server tracebacks.
- **Browser smoke:** headless Chrome loaded the app, all 12 feature scripts fetched with 200, `ZivoReading`/`ZivoShare`/`ZivoListen`/`ZivoUpload`/`ZivoNotes`/`ZivoDiagrams` globals present, ten workspace pages navigated without console or page errors, profile modal opened. The follow-up suite `qa_wave_features.js` passed 36/36 checks (seeded Today, Help starter/sample lesson, Review room quiz/say-it-back/cloze/insights, Progress report/weekly extras, focus sprint, share report create/copy/public/revoke, Sources Add link panel, Notes/Diagrams focus inputs, Practice bank/Anki/pack export-import/SQL lab/mock exam, Settings comfort/backup delete/automations, memory edit-pause-undo, API tokens, report-reply modal, Listen transcript, spoken review, failed-send Retry, Light/Dark 1440/390/280 layouts, flat module guard, zero exceptions/console/network errors). Existing `qa_notes_studio.js` 20/20, `qa_diagrams_studio.js` 18/18 and `qa_offline_page.js` 9/9 also passed after the follow-up changes.

## Known gaps in this batch

Wave 4 (Quiet account closure, audit log, untrusted fences, rate limits, SMTP/Web Push, usage/budget/ops status, verified backups) and Wave 5 (age/Young Learner Mode/crisis, localization/RTL, local profiles, classroom/groups/explain-back/focus rooms, Drive/Classroom) are not part of Waves 0-3 and were not implemented.

Within Waves 0-3, all previously listed partials were completed in the follow-up section above. Intentional boundaries kept:

- Answer caching skips replies with validated document citations so citation tokens never enter the answer cache (plan D4 security rule).
- Public share cards are generated as flat SVG (no raster PNG renderer is bundled).
