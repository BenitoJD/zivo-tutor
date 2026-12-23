# Zivo feature analysis and build roadmap - 2026-12-21

_Twelve read-only feature scouts, one per lens, reviewed the current working tree (PostgreSQL schema v18, hosted multi-tenant zivo.fyi). The current architecture is Pi-only for every LLM turn, cloud-only speech through DeepInfra (Whisper large-v3-turbo ASR and MiMo TTS), Google OAuth workspaces with per-account schemas, a 19-page workspace, an MCP server with 38 tools and a nine-page public site._

**Scope:** 90 grounded ideas were returned. They are merged into 15 ranked bets, a fast-start shortlist and a full idea catalog by lens. Nothing in the product was changed for this analysis and no tests were run; all claims are from code reading with file and line evidence. The previous 2026-12-18 roadmap and 2026-12-20 readiness snapshot are historical and were checked against current code, because most of their bets already shipped.

---

## At a glance

- **The breadth gap is closed.** Zivo already ships a spaced review ledger, deterministic practice grading, hints and remediation, mock exams, question bank and quiz packs, Anki export, notes and diagrams studios, document shelf, web research, cached TTS, Listen queue, voice commands, hands-free mode, progress reports, goal spaces, backups, MCP tools and a PWA offline shell.
- **The remaining gaps are loop closures, friction and hosted plumbing.** The highest-value work connects surfaces that already exist: every graded miss should enter the ledger, every generated source should attach and cite, every report should be shareable, and every reply should start speaking in one sentence instead of the whole answer's synthesis time.
- **The two biggest first-session friction points are concrete.** A new hosted account lands in a 19-page workspace with no automatic onboarding, and voice replies wait 12 to 29 seconds for whole-reply MiMo synthesis before playing (`docs/cloud_speech.md:113-115`).
- **The hosted product needs a few missing primitives.** Scoped API tokens for hosted MCP, read-only share links, opt-in reminders that work off macOS, human quota errors, durable Pi jobs, sign-out-everywhere and honest account closure all have partial foundations but no shipped path.
- **Trust and safety capabilities are behind the surface area.** There is no age gate, Young Learner Mode, crisis layer, durable security activity log, burst limiter, report-reply path or untrusted-content nonce fence.

### Top picks by lens (12 scouts)

| Lens (scouts) | Top pick | What it converges with |
|---|---|---|
| Learning science and durable practice (2) | Send exam, practice-block, code-review and quiz-pack misses into the SM-2 ledger, then add calibration and retention forecasting | Progress, authoring, Anki export and MCP review tools |
| Voice and speech (1) | Sentence-pipelined TTS so Zivo starts speaking in one sentence instead of waiting 12 to 29 seconds | Notes studio, review room, reading coach, Listen bar and accessibility captions |
| Documents and ingestion (1) | Paste-a-link web and YouTube ingestion into durable shelf documents, with passage citations | Notes and Diagrams studio, goal-space collections and global search |
| Study authoring and tools (1) | Route active practice blocks and code reviews into the Learning Ledger | Review room, mastery, study library and Anki export |
| Memory, personalization and languages (1) | Curriculum-linked goal spaces with regional syllabus coverage loops | Progress reports, vocabulary, reading coach and localization |
| Progress, habits and analytics (1) | Read-only progress share links for parents, teachers and tutors, using the calendar token pattern | Growth share cards, collaboration and privacy controls |
| Collaboration and classroom (1) | Class assignments: a teacher snapshots a quiz pack into a join link and sees per-question results | Progress shares, quiz packs, exam snapshots and public-schema auth |
| Integrations and automation (1) | Scoped personal API tokens plus hosted MCP access, unlocking the 38 MCP tools on zivo.fyi | Account page, automation, webhooks and bearer auth |
| Onboarding, growth and monetization (1) | A first-run starter sheet that gets a new account to a real first chat in one tap | Tour, sample lesson, `?q=` intent and login continuity |
| Safety, privacy and trust (1) | Sign out everywhere, then close-account erasure and a minor-safety gate | Audit log, backups, session management and consent copy |
| Reliability, cost and operations (1) | A durable bounded Pi job runner with persisted status and per-tenant fairness | Diagram jobs, studio generation, quota clarity and deploy drain |
| Accessibility and inclusive UX (1) | Expand Reading size into a flat Reading comfort panel across all reading surfaces | Visual-block text alternatives, transcript, calm mode and localization |

### What recurs most

1. **Ledger coverage is the strongest learning signal.** Two scouts independently made "route practice blocks, code reviews, exam misses and quiz-pack items into `review_items`" their top pick. A third found the resulting gaps in mastery, Anki export and the PR statement "Nothing was added to your review queue automatically" (`web/index.html:17417`). Today `review_items.kind` only allows `quiz` and `flashcard` (`history_db.py:182`).
2. **Sharing is proposed from three angles.** Progress wants parent and teacher report links; collaboration wants diagram and note share links plus groups; growth wants public share cards with a "Try this in Zivo" call to action. One tokenized `/s/<token>` and `/share/report/<token>` layer serves all three.
3. **Hosted retention is missing outside the browser.** Growth, progress and integrations all point at reminders: the digest is macOS-only via `osascript` (`digest.py:61-69`), the hosted Linux container has no delivery path, and there is no opt-in weekly email or Web Push.
4. **Quota and cost visibility is thin.** Limits are server-side and the client only special-cases 401 (`web/index.html:13543-13556`). Usage is today-only (`history_db.py:811-836`), while `messages.usage` already stores tokens and cost per turn. A human 429 path, a 30-day usage view and a global budget breaker close this.
5. **Voice is the product signature but also the biggest latency tax.** Existing `tts_cache` sentence segments and `GET /api/tts?seg=` are unused by the client (`tts_cache.py:250`, `tutor_app.py:2732-2759`). Pipelining sentence audio unlocks first sound in seconds and makes spoken review room, audio lessons and pronunciation model audio cheaper to build.
6. **Sources can do more with what exists.** `fetch_url` is already SSRF-safe and produces clean text (`web_research.py:545, 695-715`), `lecture_ingest` already parses YouTube captions, and `doc_retrieval` already emits page and section locators (`doc_retrieval.py:356-425`). The shelf simply never uses them for stored documents.
7. **Account safety and hosted operations have days-sized wins.** Sign out everywhere is a persistent `session_epoch`; failed-send recovery, a report-reply button and graceful shutdown are small. Durable job persistence and account closure are larger but structural.

---

## Recommended bets

Effort scale: **S** is days, **M** is one to two weeks, **L** is multi-week. Impact is 1 to 5. Confidence reflects how well the code evidence supports the bet.

### Tier 1: Queue first

#### 1. Complete the Learning Ledger
**Impact 5/5 | Effort M-L | Confidence high**

- **What:** Make every graded surface write attempts and schedule reviews: cloze, shortanswer and worked blocks; code-review misses; mock-exam misses; quiz-pack items. Add calibration (sure-but-wrong accuracy), leech rescue, and a read-only retention forecast. Fix the study-plan accuracy key and preserve completed plan rows on regenerate.
- **Why now:** Practice blocks are graded by `practice_blocks.grade_block` and saved only in `messages.practice_states` (`history_db.py:4963`); code reviews only in `messages.code_reviews` (`history_db.py:2817`); `_exam_finalize_conn` only scores exam tables (`history_db.py:5233`). `_seed_message_review_items` seeds only the top-level quiz and flashcards (`history_db.py:1774-1822`), and the review room renders only MCQ and flashcard cards (`web/index.html:12639-12700`). A missed cloze or body-level code review never returns. Also, `study_kit.build_study_plan` reads `t.get("accuracy")` (`study_kit.py:588`) while `mastery()` emits `quiz_accuracy` (`history_db.py:2691`), so weak-topic ranking silently falls back to 55.
- **First slice:** Exam misses enter the ledger from the results screen (`POST /api/exams/<id>/review-misses`) plus seeding for shortanswer and cloze blocks. The calibration block in `/api/mastery` and the `quiz_accuracy` fix are separate one to two day changes.
- **Plugs into:** schema v19 widening `review_items.kind` and adding `card_type` and `payload`; `_seed_message_review_items`, `save_practice_block`, `save_code_review`, `_exam_finalize_conn`, `review_scheduler.py`, `api_review_answer` (`tutor_app.py:5549`), review room renderer, `mastery()`, `export_anki_items`, `zivo_mcp.py` review tools, backup and restore table lists.
- **Risks:** CHECK-widening migrations across tenant schemas; stable keys across `replace_edited_turn`; answer redaction in `/api/review/queue`; partial-credit cloze mapping.

#### 2. Voice v3: start speaking in one sentence
**Impact 5/5 | Effort M | Confidence high**

- **What:** Pipeline TTS sentence by sentence. `/api/chat` or `/api/tts` returns one sentence WAV while the client prefetches the next; the Listen bar splits text and plays as soon as sentence 0 arrives. Add the Listen transcript and caption panel with click-to-seek and TXT/SRT export, plus recap follow-through ("Add cards to review", "Listen to recap").
- **Why now:** Whole-reply synthesis is often 12 to 29 seconds (`docs/cloud_speech.md:113-115`). `/api/chat` synthesizes the entire reply before responding (`tutor_app.py:747-759, 7198-7220`), and `playAnswer()` waits for that one WAV (`web/index.html:8486-8509`). `tts_cache.py:250` already splits segments, and `/api/tts?seg=` exists (`tutor_app.py:2732-2759`), but the client only requests full audio (`web/index.html:15888-15919`) and `seg=0` means the whole reply. The Listen bar already renders one clamped caption; its timed segment data can power a real transcript (`web/index.html:5696-5710, 15798-15802`).
- **First slice:** Client-side sentence split of the Listen text, fetch sentence 0 through existing `POST /api/tts`, prefetch sentence 1 while it plays, and prefetch the next sentence in the queue. No schema change.
- **Plugs into:** `tts_cache.py`, `synthesize_cached`, `api_tts_get`, `api_tts_post`, `/api/chat` audio path, `playAnswer`, `listenPlayIndex`, `#listenBar`, `recap.py` and `showRecap`.
- **Risks:** Do not double-charge TTS quota; keep cache keys per sentence and speed; preserve the `audio_b64` contract for tests; untimed MiMo segments need fraction seeking.

#### 3. First-run activation and intent continuity
**Impact 5/5 | Effort M | Confidence high**

- **What:** Auto-open a flat starter sheet for a new hosted account: "What are you learning?" plus three paths (ask a question, upload notes, try a two-minute sample lesson). Save the goal to a goal space and `onboarded: true`. Add a bundled static sample lesson (concept, flowchart, quick check) with no Pi call. Carry a same-origin `next` target through OAuth state and login, support `?q=` composer prefill, and have public site CTAs pass intent. Capture waitlist and higher-limit requests on denied or full sign-in.
- **Why now:** Onboarding exists but opens only on a click of `profilePromptBtn` (`web/index.html:13109`), and `onboarded` never gates anything (`tutor_app.py:5686-5690`, `history_db.py:3456-3514`). A new user sees the welcome title and four canned prompts (`web/index.html:5409-5420`). Gated routes bounce to bare `/login`, the callback always redirects to `/`, and `login.html` and `site/index.html` carry no intent (`tutor_app.py:4366-4368, 4414-4428`, `web/login.html`, `site/index.html:129`).
- **First slice:** Auto-open the existing modal once with a goal field and three starter buttons that prefill the composer, plus a `next` and `?q=` pass-through with a strict relative-path guard.
- **Plugs into:** `loadLearnerProfile`, `initWorkspacePages`, `applyProfileSnapshot`, `openProfileModal`, `/api/profile`, `/api/sessions`, `/api/goal_spaces`, `/api/chat`, `google_auth.py` state cookie, login page, `scripts/build_site.py`, site CTAs.
- **Risks:** Skip returning users and dismissed states; preserve focus trap; never auto-send; strict open-redirect guard; minimal waitlist fields with rate limiting and honeypot.

#### 4. Source Shelf becomes a research inbox
**Impact 5/5 | Effort L (first slice S-M) | Confidence high**

- **What:** Add web page and YouTube ingestion to the shelf (`POST /api/documents/from_url`); validate URLs through the existing SSRF-safe fetcher and save clean text with canonical URL dedupe. Add passage-level citations with page and section deep links into the preview and persisted citations beside web sources. Use focus-ranked `select_passages` for Notes and Diagrams studio instead of head/mid/tail excerpts. Extend ingestion to PPTX, XLSX and EPUB. Add audio upload transcription into the shelf. Add one search across documents, notes, diagrams and chats, and let a collection bind to a goal space so new chats inherit course sources.
- **Why now:** Sources empty state already promises web pages (`web/index.html:14603`) but `save_document` is only called by uploads, note study and diagram study (`tutor_app.py:5150, 5493, 6441`). `fetch_url` is SSRF-pinned (`web_research.py:796-848`) and YouTube captions are parsed (`lecture_ingest.py:226-271`), but both stay ephemeral. Retrieval emits page and section locators (`doc_retrieval.py:356-425`), yet citations accept only http sources (`history_db.py:919-955`, `web/index.html:6794-6801`, `tutor_app.py:1343-1360`) and the preview is a plain `<pre>` (`web/index.html:14832`). Both studios keep head/mid/tail excerpts (`notes_studio.py:21-22, 130-141`, `diagrams_studio.py:111-112, 180-199`). PPTX, XLSX and EPUB are rejected (`file_ingest.py:87-100`, `web/upload.js:81-83`).
- **First slice:** "Add link" beside upload on Sources for web URLs and YouTube, with `source='web'` or `'lecture'`, metadata, canonical dedupe and "Open original" in preview. Add a Focus input to Notes and Diagrams studio next.
- **Plugs into:** `web_research.fetch_url`, `lecture_ingest.fetch_youtube_transcript`, `history_db.save_document`, `document_collections`, `doc_retrieval.py`, `notes_studio.py`, `diagrams_studio.py`, `file_ingest.py`, `api_search`, palette, `goal_spaces`, `zivo_mcp.py` document tools.
- **Risks:** JS-heavy or paywalled pages return thin text; rate limits; citation hallucination must be validated and dropped; editing text shifts page markers; ZIP bounds and untrusted framing; async audio jobs need quotas.

#### 5. Reading comfort and inclusive access
**Impact 5/5 | Effort M-L (first slice S) | Confidence high**

- **What:** Expand the existing Small/Medium/Large reading control into a flat Reading comfort panel: size, line height, letter and word spacing, measure, UI/serif/legible font and a solid high-contrast palette applied to replies, study blocks, notes paper, review, writing, library and source previews. Give visual-first blocks text alternatives: `<title>` and `<desc>` plus a flat "Read as text" disclosure and export/Listen coverage for flowcharts, mind maps and diagrams. Add an in-app Reduce motion setting. Add Settings > Voice "Check voice and mic". Finish workspace-page localization and add a first RTL locale. Add an offline practice pack with a sync outbox for review and vocabulary grades.
- **Why now:** Only three sizes exist in localStorage, affecting five selectors (`web/index.html:3898-3903, 13562-13577`); unknown prefs are dropped (`history_db.py:3373-3409`). Flowcharts and mind maps expose only a generic `aria-label` (`web/index.html:6950, 7051`), while `studyBlocksCopyText` already serializes their nodes and edges (`web/index.html:7729-7745`) but only Copy uses it. Reduced motion is OS-only (`web/index.html:10623-10634`). Voice cards select a voice with no sample or mic check (`web/index.html:13722-13752`). Only 16 `data-i18n` hooks exist (`web/index.html`), while page builders are hardcoded English.
- **First slice:** Leading, measure and font controls wired through root CSS variables and profile prefs; `<title>/<desc>` plus "Read as text" for flowcharts and mind maps.
- **Plugs into:** `READING_OPTIONS`, `setReadingSize`, `renderSettingsPage`, `_clean_profile_prefs`, `lbFlowchartSvg`, `lbMindmapSvg`, `buildStudyBlocks`, `buildExportBlocksHtml`, `orbReduceMotion`, `web/i18n.js`, `/locales/*.json`, `learner_style.UI_LANGUAGES`, offline cache helpers, `/api/review/*`, `/api/vocab/grade`.
- **Risks:** Keep notes PNG/PDF paper fonts consistent; high contrast must stay flat; locale string inventory is large; offline grades need `op_id` dedupe and outbox clearing on sign-out.

#### 6. Share Zivo: progress links and artifact share cards
**Impact 5/5 | Effort L (first slice S) | Confidence high**

- **What:** Add tenant `share_links` and `report_shares`: token hash, kind, item or date range, optional goal space, expiry, revocation, view stats. Expose `POST/GET/DELETE /api/report/shares` and `/api/share`, plus pre-auth `/share/report/<token>` and `/s/<token>` pages using the existing calendar-token resolution pattern. Share only aggregate progress (no message or source text; reflection opt-in; optional name redaction), render flat server HTML with `noindex`, `no-store`, sandbox CSP and a "Try this in Zivo" CTA. Add Share buttons in the Progress report card and diagrams and notes toolbars, plus revoke controls. Add JSON quiz-pack export and import for peer sharing without a Pi call.
- **Why now:** Reports render HTML, CSV and JSON (`progress_report.py:120`, `tutor_app.py:3876`) but require sign-in. The only unauthenticated data link is the private calendar feed (`history_db.py:5869-5917`, `tutor_app.py:4474-4481`). Diagram viewing requires login (`tutor_app.py:4351, 5202`) and notes have no read-only route; both studios offer only downloads (`web/diagrams.js:368-374`, `web/notes.js:747-749`). Quiz packs cannot be imported (`tutor_app.py:3298`, `history_db.py:5074`).
- **First slice:** 30-day read-only progress report link with expiry and revoke, then diagram share links.
- **Plugs into:** `progress_report.report_html`, `resolve_calendar_schema`, `validate_calendar_token`, `_auth_exempt`, `do_GET` host guard, `renderReportCard` (`web/index.html:17086`), `api_diagram_view`, `web/diagrams.js`, `web/notes.js`, `quiz_packs.parse_pack`, backup and export table lists.
- **Risks:** Token leakage; strict expiry and revocation; SVG and user-text XSS (sandbox, CSP); no migration during token lookup; verify hosted parity across tenants; PII aggregates only.

### Tier 2: Queue next

#### 7. Hosted visibility: quota clarity, usage history, reminders and report follow-through
**Impact 4/5 | Effort M-L | Confidence high**

- **What:** Teach `apiJson` about 429 and quota payloads: a flat banner with meter, reset time (`reset_at`, `Retry-After`) and Account link, a composer usage pill, and 80 percent warnings. Add a 30-day usage, token, cache and cost history from existing `auth_usage` and `messages.usage` (plus a `usage_events` rollup if needed). Add a service-wide daily budget circuit breaker and token-aware caps. Send opt-in reminders outside macOS: weekly due-review email with unsubscribe token (SMTP env, off by default) and PWA Web Push, plus a daily digest event with VALARM in `/calendar.ics`. Extend reports and weekly review with focus minutes, plan follow-through, past weekly review history and recap loose ends; add the first-party activation funnel CLI.
- **Why now:** The pricing page promises a clear limit message (`site/pricing/index.html:141`), but the client only handles 401 (`web/index.html:13543-13556`). `/api/account/usage` returns today only (`history_db.py:811-836`). Reminders are macOS-only (`digest.py:61-69`). `weekly_reviews` stores one row per week but only the current week is exposed (`history_db.py:8167-8184`). `_window_metrics` ignores `focus_sessions` and plan completion (`history_db.py:8413-8536`). Recap loose ends never reach Today (`recap.py:46`, `history_db.py:7319`, `history_db.py:8186+`).
- **First slice:** 429 handler with reset time and Account link; 7/30-day usage query plus Account history card; digest calendar event; past weekly review list.
- **Plugs into:** `_quota_gate_for`, `bump_usage`, `get_usage`, `apiJson`, Account page (`web/index.html:20390-20447`), `digest.py`, `progress_report.py`, `study_kit.build_ics`, `calendar_events`, `web/sw.js`, `renderRhythmCard`, `renderReportCard`, `renderWeeklyReviewCard`.
- **Risks:** SMTP and VAPID secrets and deliverability; per-user timezone needed for send hour; new data recipient in privacy copy; no tracking pixels; global cap needs operator override and alerting.

#### 8. Open Zivo: scoped API tokens, hosted MCP, capture and deadlines
**Impact 4/5 | Effort M-L (first slice S-M) | Confidence high**

- **What:** Issue tenant-scoped personal API tokens (hash, prefix, scopes, expiry, `last_used_at`, revoke), accept `Authorization: Bearer` in `_current_user`, and add `ZIVO_TOKEN` support to `zivo_mcp.py`. Show token creation, revocation and a copyable MCP config snippet in Account. Add PWA share target, file handler and bookmarklet capture through `/share` and `/?capture=` (never auto-send). Refresh LMS feeds on add and on a background cadence, emit deadline events, and pass deadlines and busy blocks into the study-plan generator. Add a webhook delivery log with retries and a Settings Automations panel. Optionally add Google Drive and Docs import gated by `ZIVO_GOOGLE_DRIVE=1`.
- **Why now:** All hosted routes authenticate only by the `zivo_session` cookie (`tutor_app.py:4288-4298, 4351-4369`), and `zivo_mcp.py` sends no auth header (`zivo_mcp.py:190-203`), so none of the 38 MCP tools work against zivo.fyi. The manifest has shortcuts only (`web/manifest.webmanifest:42-67`). LMS feeds fetch only on manual Refresh and the watcher never refreshes them (`tutor_app.py:3759-3817, 1095-1130`). Webhook code has HMAC and SSRF guards but no UI or delivery log (`tutor_app.py:2196-2272`, `event_hub.py:83-190`).
- **First slice:** Token table and CRUD, Bearer auth for read, chat and review routes, MCP header support, Account snippet, with tenant-isolation tests.
- **Plugs into:** `_current_user`, `_require_auth`, `_guard_request`, `do_GET` and `do_POST`, schema v19 `api_tokens`, `zivo_mcp._api_request`, Account page (`web/index.html:20352`), manifest, `web/upload.js`, `feed_fetch.py`, watcher, `study_kit.build_study_plan`, `event_hub.py`.
- **Risks:** Scope audit and Origin bypass rules for Bearer; token leakage and rotation; multipart caps; polling volume; Google restricted-scope verification may block Drive or Classroom launch.

#### 9. Trust, account safety and honest erasure
**Impact 5/5 | Effort M-L (first slice S) | Confidence high**

- **What:** Persist session revocation with a `session_epoch` claim checked in `_current_user` and a "Sign out everywhere" button. Add "Close account and erase workspace" that tombstones the auth user, drops or truncates tenant data, deletes Pi files, caches, backups and backup archives, revokes sessions and records the action. Split it clearly from "Delete everything", add backup deletion and retention, and align terms and privacy copy with what is actually kept (including operator cron backups). Add a durable `public.auth_audit` security activity log with an Account page viewer and operator CLI. Add token-bucket burst limits and an upload concurrency semaphore. Add an untrusted-content nonce fence and data-only system rule for uploads, document search and web pages, and cap web research calls and pages per turn. Add "Report this reply" with an operator review list.
- **Why now:** Sessions last 30 days and logout revokes only the presented `jti` in a process-memory dict (`google_auth.py:37, 286-311`, `tutor_app.py:4430-4437`), so a stolen cookie survives logout elsewhere or a restart. Delete everything truncates only tenant tables (`history_db.py:7068-7087`); `public.auth_users` and backup archives remain (`tutor_app.py:4177-4187`, `history_db.py:6174-6199`), while Terms claims backups follow retention the user chooses (`site/terms/index.html:143`). Auth events only print to stdout. Uploads, document search text and web excerpts enter prompts raw (`doc_retrieval.py:356-398`, `web_research.py:964-1007`) with no data-only rule in `SYSTEM` (`tutor_app.py:270-298`). `api_upload_raw` streams up to 1 GB and then reads it all into memory (`tutor_app.py:6459-6486`). Replies have Copy and Download but no report action (`web/index.html:8106-8125`).
- **First slice:** Sign out everywhere; Report this reply (button, POST, table, CLI); upload semaphore; prompt fences plus system rule and an "ignore previous instructions" PDF regression test.
- **Plugs into:** `google_auth.make_session` and verify, `history_db._AUTH_TABLES_SQL`, `tutor_app.H._current_user`, `do_POST` account and data routes, backup helpers, the operator backup script, new `ratelimit.py`, new `untrusted.py`, `tutor_app.SYSTEM`, `harness/extensions/zivo-research.ts`, `addReplyExportButtons`, `addAssistant`, Account page, `zivo_mcp.py`.
- **Risks:** Legal review of erasure and retention wording; per-request epoch lookup (cache briefly); token and file caches must clear on close; moderation capacity; delimiter escaping and token budget for fences.

#### 10. Hosted-grade reliability and recovery
**Impact 4/5 | Effort L (first slice S-M) | Confidence high**

- **What:** Persist Pi work in a tenant `jobs` table with a bounded worker pool, per-tenant fair queue, deadlines, cancel flags and startup reconciliation; move diagram jobs, notes and diagram studio generation, and pregeneration onto it. Add SIGTERM handling that flips readiness to 503, cancels active work and stops the warm pool during graceful shutdown. Add an owner-only `/api/ops/status` and Help diagnostics card built from existing readiness, warm-pool, cache, backup and job counters, and a route and error ring. Add a DB connection pool with per-checkout `search_path`, statement timeouts and one transient retry. Make failed sends recoverable: keep the payload, show Retry, restore composer text and attachments, and send a `turn_id` so a retry cannot duplicate a saved turn. Validate backups after `pg_dump` and surface backup age and verification in ops.
- **Why now:** Diagram jobs live in an in-memory dict and each starts its own thread (`tutor_app.py:1621-1623, 1720`), so they vanish on deploy. All diagrams share one process-wide lock (`diagram_harness.py:41, 429`) with no default timeout (`diagram_harness.py:36`). There is no global concurrency cap. The server calls `serve_forever()` with no signal handlers (`tutor_app.py:7260-7294`), and warm Pi workers are cleaned only by `atexit` (`tutor_harness.py:227-241`). A failed send clears the composer and consumes attachments before the request (`web/index.html:8713, 8793-8807`). Each DB helper opens a fresh connection (`history_db.py:33-35, 80-91`).
- **First slice:** Persist diagram jobs behind the existing `/api/diagram_job` contract with a bounded queue; SIGTERM drain plus shutdown grace; failed-send Retry with payload restoration.
- **Plugs into:** `start_diagram_job`, `api_diagram_job`, `diagram_jobs`, schema v19 `jobs`, `run_tutor_turn`, `run_isolated_pi_turn`, `_pregenerate_worker`, `_shutdown_warm_pool`, `H`, `readiness_snapshot`, `event_hub`, `submitFromInput`, `doChat`, `api_chat`, `save_turn` and backup jobs.
- **Risks:** DB polling cost for job status; tenant isolation in workers; result payload size; ID-based dedupe needs a schema column and index; PostgreSQL connection limits; do not make backup age a readiness failure that loops restarts.

#### 11. Spoken study: audio review room and revision lessons
**Impact 5/5 | Effort L (first slice M) | Confidence med-high**

- **What:** Add `/api/voice_review/start|answer` for flashcards and vocabulary: speak the front, reveal or read the back, listen for show, again, hard, good, easy, repeat or stop, then call `record_flashcard_grade` with a tap fallback. Add audio lessons or a revision podcast from notes, documents or chats through a Pi prompt that produces a bounded 4 to 8 minute two-voice script with chapter marks, transcript and exit questions, synthesized and cached with MiMo voices and stored in a new `audio_lessons` table. Add lecture audio upload (MP3, M4A, WAV, WebM) with bounded transcription into shelf documents and notes handoff. Add language practice voice drills: language hints to Whisper and voice packs, starting with verified Spanish or an honest fallback.
- **Why now:** Voice quiz only accepts multiple-choice items with options (`tutor_app.py:2330-2346`); review flashcards and vocabulary cards are visual and tap-only (`web/index.html:12639-12663, 12863-12876`). Notes studio only generates handwritten sheets (`notes_studio.py:34-66`). Audio files are rejected by ingestion (`file_ingest.py:87-100, 1253-1259`), and `transcribe_upload` is wired only to short base64 recordings (`tutor_app.py:1363-1389`). `transcribe_upload` and live listening never pass a language hint despite `cloud_speech.transcribe_bytes` accepting one (`cloud_speech.py:198-210`), and Spanish has no voice pack (`speech_packs.py:34-35, 102-104`).
- **First slice:** Spoken flashcard review using existing `POST /api/tts`, `reveal_card` command and `POST /api/review/grade`, then "Listen to this sheet" from Notes.
- **Plugs into:** `history_db.review_queue`, `record_flashcard_grade`, `voice_commands.py`, review overlay JS, `notes_studio.py`, `notes.js`, `speech_packs.py`, `tts_cache.py`, Listen bar, `lecture_ingest` patterns, `cloud_speech.py`, `tutor_app.py` listing and upload routes.
- **Risks:** Depends on pipelined TTS for good latency; TTS and ASR costs per episode; misheard grades require confirmation or tap fallback; long audio needs job progress and retry; source-injection framing; do not retain raw audio beyond grading.

### Tier 3: Larger bets to sequence after the first wave

#### 12. Minor safety and crisis support
**Impact 5/5 | Effort L | Confidence med**

- **What:** Add a post-OAuth welcome step that records policy version, acceptance time and age band in `public.account_consents`, blocks under-13 self-serve with operator-assisted consent copy, and defaults 13 to 17 accounts to Study-Safe: no web research, no memory updates from chat, gated `/api/memories`, and a parent PIN (scrypt in tenant `app_settings`) for export, delete and close. Add a conservative crisis and high-stakes layer: score learner text and finalized ASR transcripts; on crisis signals append a per-turn note, disable quiz, visual blocks and web research, ask for a brief supportive reply with no methods, persist only a `safety_kind` code, and render a fixed `.safety-card` with configurable local resources (India Tele-MANAS 14416, US and Canada 988, findahelpline.com). Medical or legal asks get a one-line not-advice boundary, not a refusal.
- **Why now:** `auth_users` stores only Google profile fields (`history_db.py:694-704`); the callback immediately issues a 30-day session (`tutor_app.py:4415-4428`) and open signup admits any verified Google account (`docs/google_oauth.md`). Login only links Terms and Privacy (`web/login.html:53-57`). `SYSTEM` has no self-harm, emergency, medical or legal rules (`tutor_app.py:270-298`). `web_research=False` already threads through `run_tutor_turn_resilient` (`tutor_app.py:796-802`), and memory updates are applied after the turn (`tutor_app.py:6967-6972`), so Study-Safe hooks exist.
- **First slice:** Policy acceptance and age band after OAuth plus under-13 block; crisis prompt note, `safety_kind` persistence and fixed resource card with tests.
- **Plugs into:** auth callback, `_require_auth`, `web/login.html`, onboarding, `public.account_consents`, `run_tutor_turn(web_research=False)`, `apply_learner_memory_updates`, `api_chat`, `messages`, `addAssistant` and history hydration, `web/i18n.js`, `app_settings`.
- **Risks:** Self-declared age is weak; PIN is supervision, not verifiable parental consent; legal review for COPPA, GDPR and DPDP; never claim compliance; verify helplines and localize; avoid false-positive harm; never imply monitoring.

#### 13. Curriculum-linked goals, multilingual study and portable memory
**Impact 5/5 | Effort L | Confidence med-high**

- **What:** Add curated regional curriculum packs as static JSON under `curricula/` (start with CBSE and NCERT Science and Maths for classes 6 to 12, then Maharashtra SSC, ICSE, SAT and AP), linked to goal spaces by board, subject and grade. Derive topic coverage from review attempts, question bank and vocabulary, inject current and next uncovered topic into the per-turn goal note, prioritize uncovered topics in study plans and show a coverage card in Progress and weekly review. Make the reading and pronunciation coach Unicode-aware for Devanagari and accented Latin, accept profile target language in `/api/reading/coach` and `/api/reading/passages`, send Whisper language hints and seed passages from due vocabulary. Inject due vocabulary into the cache-safe learner context with language filter chips and target-language defaults. Add memory edit, kind, source badge, Undo and pause controls. Add learner timezone and locale prefs from the browser.
- **Why now:** `goal_spaces` stores only name, description and target date (`history_db.py:253-262`); `mastery()` groups by free-text `topic` (`history_db.py:2632-2660`), so it cannot say what a syllabus is missing. `reading_coach.PASSAGES` is three English passages with an ASCII-only word regex (`reading_coach.py:11-16, 21, 33-40`). Saved vocabulary never reaches Pi: only dictation vocabulary is injected (`tutor_app.py:599-601`), and the add form hardcodes `language: 'en'` (`web/index.html:20040`). `format_local_datetime` uses the server clock (`tutor_app.py:552-561`), and `_today_iso` uses server-local day boundaries (`history_db.py:7711-7713`). `learner_profile` is a singleton with `CHECK (id = 1)` (`history_db.py:157-177`).
- **First slice:** One CBSE Class 10 Science and Maths pack with coverage strip from existing review topics; Unicode tokenizer plus language hint and two hi/mr/es reading passages; due vocabulary injection (up to 12 items); browser timezone capture.
- **Plugs into:** `history_db.goal_spaces`, `api_goal_spaces*`, `learner_style.goal_space_note`, `mastery()`, `study_kit`, Profile and Progress pages, `reading_coach.py`, `transcribe_upload`, `speech_packs.py`, `vocab.py`, `build_learner_context`, `web/index.html` Vocabulary and Question bank, `tenant.py`, `ensure_user_schema`.
- **Risks:** Pi-generated topic strings drift from curriculum codes, so normalize deterministically; keep packs small and curated with no LLM dependency; answer cache key must include vocabulary context; day-boundary SQL changes need tests.

#### 14. Next-generation practice tools
**Impact 4/5 | Effort M | Confidence high**

- **What:** Guided worked solutions with per-step checks (`step_index` on `/api/practice_block`), expression equivalence grading for algebra answers in `stem_calc` and `practice_blocks` (normalization plus deterministic random substitutions with domain guards), a graph and plot STUDY block rendered as flat SVG with table fallback, and the SQL lab: a Practice hub panel over existing `/api/sql/datasets` and `/api/sql/run`, then a graded `sql` STUDY block comparing normalized result sets on fresh SQLite copies. Add Anki and TSV import into the question bank and review ledger, library replay of saved blocks, and printable worksheet plus answer-key output from quiz packs and the bank.
- **Why now:** `_normalize_worked` steps only carry title, detail and expr (`learning_blocks.py:740-784`) and `grade_worked` grades only the final answer (`practice_blocks.py:233-259`). `stem_calc._clean_expr` is arithmetic-only and rejects variables (`stem_calc.py:133-155, 170-181`), so `2(x+3)` and `2x+6` cannot both pass. `sql_playground.py` already bundles datasets and a bounded read-only runner (`sql_playground.py:22-58, 104-157`) and routes exist (`tutor_app.py:4577, 4740`), but there is no web panel. There is no graph TYPE in `STUDY_TYPES` (`learning_blocks.py:56`). Anki is export-only (`tutor_app.py:3392-3428`).
- **First slice:** Per-step numeric checks in worked solutions; numeric and LaTeX expression normalization; library Practice replay; TSV Anki import.
- **Plugs into:** `learning_blocks.py`, `practice_blocks.py`, `stem_calc.py`, `sql_playground.py`, `study_kit.py`, Practice hub, library cards (`web/index.html:11725`), `LB_BUILDERS`, print CSS, question bank and ledger.
- **Risks:** Answer leakage in steps; expression false positives near singularities; SQL result comparison rules (ordering, duplicates, float tolerance); graph sanitization and mobile scroll; Anki schema variants and zip-bomb guards; untrusted imported text.

#### 15. Classroom and study groups
**Impact 4/5 | Effort L | Confidence med**

- **What:** Build a lightweight classroom layer in the public schema: `class_groups`, `class_members`, `assignments` (a server-held snapshot of a quiz pack) and `assignment_results`. A teacher assigns a pack, students join by high-entropy code and answer on a focused page, and the teacher sees completion and per-question accuracy without access to student chats. Add study groups with immutable shared note, diagram and pack snapshots and "Copy to my workspace". Add peer explain-back: record or write an explanation, grade it with one isolated Pi rubric turn, save rubric gaps and share a read-only page where a partner can listen and comment. Add opt-in Google Classroom deadline sync and group focus rooms with presence and a shared timer.
- **Why now:** Tenancy is strictly one Google account per schema (`tenant.py:96`); `public.auth_users` has no classes, roles or assignments (`history_db.py:61, 694-704`). Quiz packs and no-answer-key exam snapshots exist but only for the signed-in learner (`history_db.py:312, 5268`, `tutor_app.py:3439-3500`). Notes and diagrams are private rows (`history_db.py:561, 582`), focus sprints are solo (`history_db.py:467`, `tutor_app.py:3573-3595`), and teach-back is only a persona (`learner_style.py:46`).
- **First slice:** Assign one quiz pack, signed-in student submits, teacher results table; plus shared read-only diagram and note links (already bet 6) and quiz pack JSON export and import.
- **Plugs into:** public schema helpers, `_raw_connect("public")`, `create_exam` snapshot pattern, `_require_auth`, Practice packs tab (`web/index.html:17886`), `save_note`, `save_diagram`, `create_quiz_pack`, `api_diagram_view` CSP pattern, share links, listening routes, `run_writing_review` JSON pattern, `lms_events`, `focus_sessions`.
- **Risks:** Cross-tenant authorization; share answers and scores only, never chats; consent and minors; shared SVG and text are untrusted, so sandbox with CSP; comment moderation and XSS; Classroom restricted-scope verification; polling presence cleanup.

---

## Fast starts (roughly one to three days each)

These are safe, isolated first slices that fit inside the larger bets.

| # | Slice | Bet | Evidence anchor |
|---:|---|---|---|
| 1 | "Add misses to review" on mock-exam results and `POST /api/exams/<id>/review-misses` | 1 | `history_db.py:5233`, `web/index.html:17417` |
| 2 | Calibration block in `/api/mastery` and a sure-but-wrong row in Review map | 1 | `history_db.py:2632`, `remediation.py:265` |
| 3 | Fix `study_kit` accuracy key and preserve completed plan rows on regenerate | 1 | `study_kit.py:588`, `history_db.py:5640, 2691` |
| 4 | Listen bar splits text client-side, fetches sentence 0, prefetches sentence 1 | 2 | `web/index.html:8486-8509`, `tutor_app.py:2732-2759` |
| 5 | Reading comfort: leading, measure and font controls | 5 | `web/index.html:13562-13577` |
| 6 | `<title>/<desc>` plus "Read as text" for flowcharts and mind maps | 5 | `web/index.html:6950, 7051, 7729-7745` |
| 7 | Sign out everywhere via `session_epoch` and Account button | 9 | `google_auth.py:286-311`, `web/index.html:20411-20416` |
| 8 | Report this reply: action, `POST /api/messages/<id>/report`, table, CLI | 9 | `web/index.html:8106-8125` |
| 9 | Failed-send Retry that restores composer text, document ids and selection quote | 10 | `web/index.html:8713, 8793-8807` |
| 10 | Human 429 message with `reset_at`, `Retry-After` and Account link | 7 | `web/index.html:13543-13556`, `tutor_app.py:340-362` |
| 11 | `next` through OAuth state and login, plus `?q=` composer prefill and site CTA intent | 3 | `tutor_app.py:4366-4428`, `site/index.html:129` |
| 12 | First-run modal auto-open with goal field and starter buttons that prefill composer | 3 | `web/index.html:13031-13210, 13109` |
| 13 | "Add link" for web URLs and YouTube on Sources, with "Open original" in preview | 4 | `web/index.html:14603`, `web_research.py:796-848`, `lecture_ingest.py:226-271` |
| 14 | Focus field on Notes and Diagrams studio generation using `select_passages` | 4 | `notes_studio.py:130-141`, `diagrams_studio.py:180-199` |
| 15 | Memory edit, kind picker, source badge and Undo delete in Profile | 13 | `tutor_app.py:5732-5747`, `web/index.html:20096-20280` |
| 16 | Capture browser IANA timezone into profile prefs and use it in learner context | 13 | `tutor_app.py:552-561`, `history_db.py:7711-7713` |
| 17 | Daily digest event with VALARM in `/calendar.ics` | 7 | `history_db.py:5920`, `study_kit.build_ics`, `digest.py:56-71` |
| 18 | Library "Practice" button replaying saved practice and code-review blocks | 14 | `web/index.html:11725`, `history_db.py:3042-3122` |
| 19 | Quiz pack JSON export and import with fingerprint dedupe | 6 | `tutor_app.py:3298`, `quiz_packs.py:104` |
| 20 | `DELETE /api/data/backups/<name>`, "Delete backups" and accurate retention copy | 9 | `history_db.py:6174-6199`, `site/terms/index.html:143` |
| 21 | Past weekly review history endpoint and list under the current review | 7 | `history_db.py:8167-8184`, `web/index.html:17011` |
| 22 | Recap "Add cards to review" and "Listen to recap" buttons | 2 | `web/index.html:11497-11514`, `recap.py:90-104` |
| 23 | Reading coach "Hear model" and per-misread-word slow replay | 11 | `web/index.html:11435-11477`, `tutor_app.py:2509-2583` |
| 24 | Waitlist and higher-limit request forms on `/login?error=not_allowed` and `full` | 3 | `google_auth.py:212`, `web/login.html:78, 81` |
| 25 | Voice cards "Hear sample" preview through cached `POST /api/tts` | 5 | `web/index.html:13722-13752` |
| 26 | Recap loose ends appended to Today digest with "Open recap" | 7 | `recap.py:46`, `history_db.py:8186+` |

---

## Suggested sequence

1. **Week 1:** Fast starts 1, 4, 5, 6, 7, 8, 9, 10, 11 and 20. These are low-risk and directly improve first-session latency, activation, quota clarity, account safety and accessibility.
2. **Weeks 2 to 4:** Finish bet 1 (typed practice and code-review seeding, then calibration and forecast fix), bet 2 (server sentence endpoint and transcript), bet 3 (sample lesson), bet 6 (report share links and diagram share links). Ship the Account usage history and 429 path from bet 7.
3. **Weeks 4 to 8:** Bet 4 (URL and YouTube ingestion and citations), bet 8 (API tokens and hosted MCP), bet 10 (durable diagram jobs and drain), and the rest of bet 9 (account close, audit log, fences, rate limits).
4. **Later:** Bets 11 to 15, sequenced by user demand. Curriculum packs and classroom need the most product judgment; spoken study depends on bet 2.

**Product decisions needed before building:** whether hosted accounts should allow local profile switching or stay one Google account per workspace; whether email reminders are acceptable as a second data processor alongside DeepInfra and Google; which regional curriculum packs come first and who owns their content accuracy; whether teachers can create class spaces under the current early-access admission model; and the legal wording for minor accounts, crisis resources and account closure.

---

## Full idea catalog by lens (90 ideas)

Each line preserves the scout's rating and strongest evidence. "Impact / Effort / Confidence" uses 1 to 5, S/M/L and high/med/low.

### Learning science and the durable practice loop (7)

1. **Exam misses enter the review ledger** (5 / S / high): `_exam_finalize_conn` scores only exam tables (`history_db.py:5233`); upsert wrong and unanswered items into `review_items` and attempts with `POST /api/exams/<id>/review-misses`.
2. **Typed practice blocks join spaced review and mastery** (4 / M / high): cloze, shortanswer and worked blocks stay in `messages.practice_states` (`history_db.py:4963`); seed them and grade in the review room.
3. **Calibration: sure-but-wrong intercept and report** (4 / S / high): confidence is stored (`history_db.py:246`) but never aggregated; add accuracy by confidence to `mastery()` and auto-open remediation on sure-and-wrong.
4. **Lapse rescue for leech items** (4 / M / high): `review_scheduler.schedule` tracks lapses but repeats items blindly; add a leech threshold, relearn step through Pi remediation prompt and a "Needs re-teach" filter.
5. **Retention forecast and decay-aware mastery** (5 / L / med-high): mastery is static interval buckets (`review_scheduler.py:116-127`); add FSRS-lite stability, retrievability over time and a 7-day due forecast, shipping read-only first.
6. **Assessment quality: adaptive difficulty, exam randomization, item stats** (4 / M / med): `question_bank` has no difficulty or stats; `create_exam` takes the newest N in fixed order (`history_db.py:5341-5346`); add seeded shuffle, recent-item avoidance and per-item stats.
7. **Say-it-back oral recall checks** (4 / M / med): voice quiz is MCQ only (`voice_quiz.py:41`); add a free-recall rubric graded by an isolated Pi turn or keyword fallback, scheduled in the ledger without retaining audio.

### Voice-first experience and speech (8)

1. **Sentence-pipelined TTS playback** (5 / M / high): whole-reply synthesis takes 12 to 29 s (`docs/cloud_speech.md:113-115`, `tutor_app.py:747-759, 7198-7220`); use existing segment helpers and prefetch the next sentence.
2. **Spoken review room for flashcards and vocabulary** (5 / M / high): review cards are tap-only (`web/index.html:12639-12663`) though `reveal_card` exists; add `/api/voice_review/start|answer` with spoken grades and tap fallback.
3. **Audio lessons or revision podcast** (5 / L / med): notes studio produces sheets only (`notes_studio.py:34-66`); generate a bounded two-voice dialogue with Pi, cache with MiMo voices, store in `audio_lessons`, play in the Listen bar with transcript and exit questions.
4. **Voice barge-in and natural turn-taking** (4 / L / med): recording requires idle (`web/index.html:10343-10348`); hands-free only re-arms after the reply; add echo-guarded wake or sustained-speech interruption.
5. **Language practice voice drills with language-aware speech** (4 / M / high): target language exists but speech stays English friendly; pass a Whisper language hint (`cloud_speech.py:198-210`), add verified Spanish voice pack or flag fallback and roleplay drills.
6. **Pronunciation coach v2: model audio, saved attempts, misread-word drills** (4 / M / high): reading coach is transient with no model audio (`reading_coach.py:11-17`, `tutor_app.py:2509-2583`); add "Hear model" through TTS, replay misread words and persist `reading_attempts`.
7. **Lecture audio upload to transcript, notes and tutor** (4 / M / high): ingestion rejects audio (`file_ingest.py:87-100`); add bounded ffmpeg chunking and Whisper transcription into shelf documents.
8. **Recap follow-through: add suggested cards to review and listen to recap** (4 / S / high): suggested cards are listed but never saved (`web/index.html:11497-11514`); add `POST /api/recap/<id>/cards`, link the session and queue recap audio.

### Documents, sources and content ingestion (7)

1. **Web and YouTube ingestion into the Source shelf** (5 / M / high): Sources promises web pages (`web/index.html:14603`) but ingestion is upload-only; reuse `fetch_url` and `lecture_ingest` with canonical URL dedupe and `source='web'` or `'lecture'`.
2. **Passage-level citations for shelf documents with page and section deep links** (5 / L / med-high): retrieval emits page and section locators but citations accept http sources only; persist `doc_citations` and open preview highlighted at the cited passage.
3. **Audio and voice-memo upload transcription into the shelf** (4 / M-L / med): Whisper is wired for mic audio only; add chunked transcription, `[MM:SS]` markers, async job progress and ASR quota per chunk.
4. **Focus-ranked source selection for Notes and Diagrams studio** (4 / S / high): studios take head/mid/tail excerpts only; use `select_passages(focus or title)` and add a Focus input.
5. **Slide deck, spreadsheet and ebook ingestion (PPTX, XLSX, EPUB)** (4 / M / high): formats are rejected (`file_ingest.py:87-100`); extend zip sniffing and extractors, starting with PPTX slides and notes.
6. **One search across documents, notes, diagrams and chats** (4 / M / high): `/api/search` only queries messages (`tutor_app.py:2981-2996`); add grouped library search with snippets, FTS indexes and palette groups.
7. **Bind a collection to a goal space so new chats inherit course sources** (4 / M / med): goal spaces link only to sessions (`history_db.py:253-262`); add a join table and merge bound document ids in `api_chat` with opt-out chips.

### Study authoring, interactive blocks and tools (8)

1. **Practice blocks and code reviews join the Learning Ledger** (5 / M / high): `review_items.kind` is quiz or flashcard only (`history_db.py:182`); widen it and seed cloze, shortanswer, worked and missed code reviews.
2. **Guided worked solutions with per-step checks** (4 / M / high): steps only have title, detail and expr (`learning_blocks.py:740-784`); add optional per-step check, `step_index` grading and persisted step results.
3. **Runnable SQL lab in Practice hub and graded `sql` block** (4 / L, web slice S / high): the SQL runner exists (`sql_playground.py:104-157`) but has no web panel; build the panel, then a graded block comparing result sets.
4. **Graph and plot block** (4 / M / high): no graph TYPE exists in `STUDY_TYPES` (`learning_blocks.py:56`); add function, data and number-line graphs as flat SVG with table fallback.
5. **Expression equivalence grading in stem_calc and practice_blocks** (4 / S-M / high): `stem_calc` is arithmetic-only (`stem_calc.py:133-181`); add variable bindings and equivalence via normalization and seeded substitution.
6. **Anki import (.apkg and TSV) into the question bank and ledger** (4 / M / med-high): export only (`tutor_app.py:3392-3428`); parse with zip and sqlite3, cap sizes, dedupe by fingerprint, start with TSV.
7. **Library replay of saved study blocks** (3 / S / high): library cards only offer "Open chat" (`web/index.html:11725`); add Practice that reloads block and state by `(message_id, block_index)`.
8. **Printable worksheet and answer key from quiz packs or bank** (3 / S / high): no worksheet output exists; build client-side print view with numbered questions, answer lines, optional shuffle and separate key.

### Learner memory, personalization and languages (7)

1. **Regional curriculum packs for goal spaces** (5 / L / med): goal spaces have no board, grade or topic map (`history_db.py:253-262`); add static packs, coverage from review topics and topic-aware plans, starting with CBSE Class 10 Science and Maths.
2. **Target-language pronunciation and reading coach** (5 / M / high): passages are English and ASCII-regex only (`reading_coach.py:11-16, 33-40`); add Unicode tokenization, language hints, language passages and persisted attempts.
3. **Vocabulary notebook wired into the tutor and target language** (4 / M / high): vocabulary never reaches Pi (`tutor_app.py:599-601`) and add hardcodes `language: 'en'` (`web/index.html:20040`); inject due items, add language chips and a "Practice these with Zivo" chat.
4. **Memory review, edit and provenance controls** (4 / S / high): PATCH exists (`tutor_app.py:5732-5747`) but Profile only adds or removes; add inline edit, kind picker, source badge, Undo and pause.
5. **Learner timezone and locale profile** (4 / S / high): server clock drives dates (`tutor_app.py:552-561`, `history_db.py:7711-7713`); capture the browser IANA zone and add it to profile prefs, digest and plan.
6. **Workspace-page localization coverage** (4 / L / high): only 16 `data-i18n` hooks and 70 keys per locale; use a shared `t()` in page builders, re-render on language change, localize login and offline and add a coverage test.
7. **Shared-device privacy lock for the active workspace** (5 for families and classrooms / L / med): `learner_profile` is a singleton (`history_db.py:157-177`); add an optional PIN lock around the active browser session.

### Progress, habits, analytics and wellbeing (7)

1. **Read-only progress share links for parents, teachers and tutors** (5 / L / high): reports require sign-in and only the calendar has a public token (`history_db.py:5869-5917`); add `progress_shares`, `/api/report/shares` and `/share/report/<token>` with aggregates only.
2. **Past weekly reviews timeline** (4 / S / high): only the current week is fetched (`history_db.py:8167-8184`); add a history endpoint and 12-week confidence strip.
3. **Focus minutes and plan follow-through in report and weekly review** (4 / S / high): `_window_metrics` ignores focus sessions and plan completion (`history_db.py:8413-8536`); add counts to JSON, CSV and HTML output and the weekly review card.
4. **Two-week review load forecast and plan pacing** (4 / M / med): only `due_now` and `next_due_at` are exposed (`history_db.py:2405-2420`); add a 14-day bucketed forecast endpoint and bars.
5. **Reminders that work on hosted and phones: calendar digest event and PWA notification** (4 / M / med): reminders are macOS-only (`digest.py:56-71`); add a daily RRULE and VALARM event and opt-in service-worker notification.
6. **Lighter day guard and review snooze for wellbeing** (4 / M / med): no snooze or pause path exists; add `POST /api/review/snooze` (1 or 3 days, no mastery credit) and calm break chips without timers.
7. **Spoken recap loose ends feed Today digest** (3 / S / high): recap loose ends stay in Speaking lab (`web/index.html:11486`, `history_db.py:7319`); add bounded recent recap loose ends to `digest()` and a "Turn into check" action.

### Collaboration, classroom and social learning (8)

1. **Class assignments and teacher results** (5 / L / med): one Google account per schema (`tenant.py:96`), no class or assignment tables; add public class groups, assignment snapshots and a result table, sharing answers and scores only.
2. **Shareable progress snapshot for teachers and parents** (4 / M, first slice S / high): same tokenized report link as the progress lens, with scopes, expiry, revoke and `noindex`.
3. **Study groups with a shared library and copy to workspace** (4 / L / med): notes and diagrams are private rows (`history_db.py:561, 582`); add public groups with immutable snapshots and a validated copy-to-workspace action.
4. **Read-only diagram and notes share links** (4 / S / high): diagram view requires login and notes have no read route; add `POST/DELETE /api/share` and pre-auth `/s/<token>` with sandbox CSP.
5. **Quiz pack export and import from a peer** (3 / S / high): only Anki or whole-account backups export packs; add JSON export and validated import with fingerprint dedupe.
6. **Peer explain-back notes with partner comments** (4 / M / low): teach-back is only a persona (`learner_style.py:46`); record or type an explanation, grade with one isolated Pi rubric turn and share a read-only page with comments.
7. **Opt-in Google Classroom deadline sync** (3 / M / med): LMS support is only a pasted iCal URL (`web/index.html:18048`); add an incremental OAuth flow and sync into `lms_events`; restricted-scope verification is a launch risk.
8. **Group focus rooms with presence and a shared timer** (3 / M / med): focus sprints are solo (`history_db.py:467`); add public rooms with join codes, server-clock countdown, small polling and completion writing local focus rows.

### Integrations, automation and platform reach (7)

1. **Scoped personal API tokens and hosted MCP access** (5 / M / high): hosted routes accept only the session cookie and `zivo_mcp.py` sends no auth (`zivo_mcp.py:190-203`); add hashed scoped tokens, Bearer auth and `ZIVO_TOKEN` for the MCP client.
2. **Out-of-app reminders: opt-in email digest and Web Push** (5 / L / high): digest delivery is macOS-only (`digest.py:61-69`); add notification prefs, signed unsubscribe and VAPID Web Push with SMTP and VAPID env settings off by default.
3. **Anki import into the question bank and review ledger** (4 / M / high): `.apkg` is rejected by upload (`file_ingest.py:1253-1258`); add capped TSV and `.apkg` parsers, sanitize HTML and dedupe by fingerprint.
4. **Share-to-Zivo capture: PWA share target, file handler, bookmarklet** (4 / M / high): manifest has only shortcuts (`web/manifest.webmanifest:42-67`); add `/share` text, URL and file capture and `?capture=` prefill that never auto-sends.
5. **Deadline-aware LMS auto-sync and calendar-aware planning** (4 / M / high): feeds only refresh manually and plans ignore deadlines (`tutor_app.py:3759-3817`, `study_kit.py:561-659`); add watcher refresh, deadline events and deadline-aware plan blocks.
6. **Google Drive and Docs import into the Source shelf** (4 / L / med): OAuth asks only for openid, email and profile (`google_auth.py:97-109`); add gated incremental Drive consent, encrypted refresh tokens and export to shelf documents.
7. **Webhook automation console with delivery log and retries** (3 / M / high): hooks API and HMAC exist but no UI (`tutor_app.py:2196-2272`, `event_hub.py:83-190`); add `webhook_deliveries`, retry with backoff, a Settings panel and more learner event types.

### Hosted growth, onboarding, retention and monetization (7)

1. **First-run starter sheet (goal, upload, or demo question)** (5 / M / high): the profile modal opens only on click and `onboarded` gates nothing (`web/index.html:13109`, `history_db.py:3456-3514`); auto-open once with goal and three paths plus a sample lesson.
2. **Keep study intent across the login redirect** (4 / S / high): gated routes bounce to bare `/login`, callback always goes to `/` (`tutor_app.py:4366-4428`); carry a signed same-origin `next`, support `?q=` and pass intent from site CTAs.
3. **Quota clarity: proactive meters and human 429 handling** (4 / M / high): client special-cases only 401 (`web/index.html:13543-13556`); add global 429 banner with reset time, composer pill and 80 percent warning.
4. **Waitlist and higher-limits capture on denied or full sign-in** (4 / S / high): denied and full accounts dead-end with static text (`web/login.html:78, 81`); add `public.access_requests`, an auth-exempt rate-limited POST, login forms and an operator CLI.
5. **Opt-in weekly due-reviews email for hosted accounts** (4 / M-L / med): no SMTP code exists and digest is macOS-only; add opt-in, unsubscribe, weekly due counts with a Today link and a dry-run renderer.
6. **Public share cards for diagrams and notes** (4 / L / med): notes export only PNG, PDF or clipboard and diagrams have no share route; add `share_links` and `/s/<token>` with OG tags and a Try Zivo CTA.
7. **First-party activation funnel report from existing Postgres** (3 / S / high): user, usage and session timestamps exist but nothing aggregates them; add read-only `scripts/zivo_funnel.py` for cohort activation, D1 and D7 return and limit hits.

### Security, privacy, trust, safety and compliance (8)

1. **Sign out everywhere (persistent session revocation)** (4 / S / high): logout revokes only the presented `jti` in memory (`google_auth.py:286-311`); add `session_epoch` to `public.auth_users`, check it in `_current_user` and add the Account button.
2. **Close account and erase workspace** (5 / L / high): delete everything leaves `auth_users` and backups (`history_db.py:7068-7087`, `tutor_app.py:4177-4187`); add typed close, backup deletion, session revocation, cache and Pi file cleanup and honest terms copy.
3. **Age and policy gate with Young Learner Mode** (5 / L / med): no consent, age band, minor mode or parent control exists; add post-OAuth policy acceptance, under-13 block, Study-Safe defaults (no web research, no memory writes) and parent PIN for export, delete and close.
4. **Crisis and high-stakes safety layer** (4 / M / med): `SYSTEM` has no safety rules (`tutor_app.py:270-298`); add conservative scoring, per-turn safety note, disabled tools, persisted `safety_kind` and a fixed resource card with verified local helplines.
5. **Security activity log and viewer** (4 / M / high): auth events print to stdout only; add `public.auth_audit`, record auth, export, backup, restore, delete, prune, retention and close events, expose `GET /api/account/activity` and Account list, prune at 180 days.
6. **Burst limits and upload concurrency guard** (4 / M / high): quotas are daily only and `api_upload_raw` can buffer 1 GB (`tutor_app.py:6459-6486`); add token-bucket limits per tenant and route, a 1 per-tenant upload semaphore and 429 responses with `Retry-After`.
7. **Untrusted-content fence and per-turn research budget** (4 / M / med): file text and web excerpts enter prompts raw (`doc_retrieval.py:356-398`, `web_research.py:964-1007`); add control-character stripping, per-turn nonce fences, a data-only system rule and 2 calls and 8 pages per turn caps in the research extension.
8. **Report this reply** (3 / S / high): reply actions have no report path (`web/index.html:8106-8125`); add Report button, reason modal, opt-in excerpt, tenant `safety_reports` table, rate limit and operator CLI.

### Reliability, performance, cost control and operations (8)

1. **Durable bounded Pi job runner** (5 / L / med): diagram jobs are in-memory with one global lock and no default timeout (`tutor_app.py:1621-1623, 1720`, `diagram_harness.py:36, 41, 429`); add tenant `jobs` table, bounded fair worker pool, deadlines, cancel flags and startup reconciliation.
2. **Local Ops page with request and error ledger** (4 / M / high): logging is plain print with no latency or route counters; instrument dispatch with route, status, duration and tenant hash and add owner-only `/api/ops/status` plus a Help diagnostics card.
3. **Usage history with token, cache and cost breakdown** (4 / M / high): `/api/account/usage` returns today only while `messages.usage` and `auth_usage` keep history; add 7/30-day series, a `usage_events` rollup and Account chart.
4. **Global budget circuit breaker and token-aware quotas** (4 / M / med): quotas are per-schema and request-count based with no cross-tenant cap; add service-wide daily counters for turns, tokens and cost with 429 and 80 percent warnings.
5. **DB connection pool with timeouts and transient retry** (4 / M / med): every helper opens a fresh connection with no pool or statement timeout (`history_db.py:33-35, 80-91`); add `psycopg_pool`, per-checkout `search_path`, timeouts and one retry.
6. **Graceful shutdown and deploy drain** (3 / S / high): no SIGTERM handling exists (`tutor_app.py:7260-7294`); flip `/api/ready` to 503, cancel active work, stop the warm pool and set `stop_grace_period`.
7. **Failed-send recovery and idempotent retry** (3 / S / high): failed send loses composer text and attachments (`web/index.html:8713, 8793-8807`); preserve payload, add Retry and a `turn_id` so a post-save retry does not duplicate a turn.
8. **Verified, monitored cluster backups** (3 / S / high): the operator backup script does not verify dumps or report status; add `pg_restore --list` or checksum validation, status JSON, backup age in ops and a restore drill.

### Accessibility, inclusive design and UX polish (8)

1. **Reading comfort controls ("Aa")** (5 / S / high): only three sizes in localStorage affect five selectors (`web/index.html:3898-3903, 13562-13577`); add line height, spacing, measure, font and high-contrast prefs across all reading surfaces.
2. **Text alternatives for visual-first blocks** (5 / S / high): flowcharts and mind maps have generic aria labels only (`web/index.html:6950, 7051`); add `<title>/<desc>`, "Read as text" from `studyBlocksCopyText`, export inclusion and Listen.
3. **Listen transcript and caption panel** (4 / M / high): Listen bar shows one clamped caption (`web/index.html:5696-5710`); add a segment list with `aria-current`, click-to-seek by start or fraction and TXT/SRT export.
4. **Voice audition and mic check** (4 / S / high): voice cards only select with no sample or mic test (`web/index.html:13722-13752`); add Hear sample via cached TTS and a short `/api/listening/*` mic test.
5. **Calm mode: in-app reduced motion** (4 / S / high): reduced motion is OS-only (`web/index.html:10623-10634`); add System, On and Off prefs for orb, reveal, trace and View Transitions.
6. **First-run "Start here" tour and sample lesson** (4 / M / med): only a profile prompt exists (`web/index.html:5583-5607`); add a versioned resumable overlay with try typing, add source, open Listen and start review plus a static sample lesson and Replay in Help.
7. **Localization completion and first RTL locale** (4 / L / med): only 16 `data-i18n` hooks exist, pages hardcode English and login and offline hardcode `lang="en"`; extract page strings, add a pseudo-locale and RTL pass, and ship one RTL bundle.
8. **Offline practice pack with sync outbox** (4 / L / med): offline cache skips review and vocabulary (`web/index.html:14023-14033, 14128-14158`) and grades fail offline; cache due items, queue an IDB outbox with `op_id` dedupe and flush on reconnect.

---

## Verification notes

- Spot-checked during synthesis: `review_items.kind` CHECK allows only quiz and flashcard (`history_db.py:182`); practice state is stored separately (`history_db.py:4963`, `245`); `data-i18n` occurs 16 times in `web/index.html`; the client's only auth-status branch is 401 (`web/index.html:13549`); `get_usage` queries `CURRENT_DATE` only (`history_db.py:818`); reading options are Small, Medium and Large (`web/index.html:13564`); the profile modal opens only from the prompt button (`web/index.html:13109`); no `api_tokens`, `share_links`, `report_shares` or `progress_shares` tables exist.
- Tests were not run and no code was changed. Every bet should get unit coverage in the matching `test_*.py` suite and a browser QA check in the matching `qa_*.js` suite when built.
- User-facing copy in any implementation must follow the repository text policy (no em or en dashes) and the flat UI contract (solid fills, 1 px rules, no shadows or gradients outside the orb).
