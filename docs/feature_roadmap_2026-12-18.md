# Zivo feature roadmap - synthesis from 100 feature scouts

> **Historical scouting snapshot (2026-12-18).** Architecture references below
> to local Parakeet/Kokoro speech, `tcpp/`, `voices-small.npz`, OpenCode-only
> Pi routing or a single local user describe the Dec 18 build and are superseded
> by the cloud speech + OAuth multi-tenant stack documented in
> [cloud_speech.md](cloud_speech.md), [llm_models.md](llm_models.md),
> [google_oauth.md](google_oauth.md).

_2026-12-18 · zivo-tutor working tree (Postgres schema v5; includes current uncommitted changes)_

> **Implementation status (updated later on 2026-12-18):** Bet #1 - **Learning Ledger + Review Queue** - is now implemented on schema v8 (`review_items`, `review_attempts`, `review_scheduler.py`, `/api/review*`, `/api/mastery`, the sidebar Review room + Learning map, persisted inline flashcard ratings and the next-turn learning-ledger context). See the README's "Learning Ledger + Review Queue" entry for details. Bets #2-#12 remain proposals.

## At a glance

- **100 scouts, 100 lenses, 792 ranked ideas.** Each scout explored one distinct lens, read the repo read-only, and returned 6-8 grounded feature ideas with file-level evidence, impact, effort and confidence.
- **The headline:** Zivo's teaching surface is strong - documents, web research, voice, study blocks, sources, export and Postgres history all ship. **Its memory of the learner is thin.** `save_quiz_answer` stores the chosen option but Pi never sees it; flashcard `Again / Got it` ratings live in a JS closure and reset on reload; uploads vanish after six hours; audio is inlined once and is not replayable from history; and every new chat starts anonymous.
- **The highest-leverage next wave closes those loops:** durable review/mastery state, a persistent document and source library, replayable/cached voice with a real conversation loop, and cache-safe learner memory.
- **Two things to fix while building:** the localhost API has no `Host`/`Origin`/`Content-Type` guard, and uploaded or fetched text is not framed as untrusted data before it reaches Pi's tool loop.
- **Raw inventory:** [feature_scan_catalog_2026-12-18.md](feature_scan_catalog_2026-12-18.md) (full reports) and [feature_scan_2026-12-18.tsv](feature_scan_2026-12-18.tsv) (one row per idea).

### Top-pick distribution (100 scouts)

| Theme | Scouts whose #1 pick fell here | What they converge on |
|---|---:|---|
| Durable learning loop | 25 | Quiz attempts, mastery/review queues, flashcard persistence, hints, remediation, exams, oral/open checks |
| Durable knowledge and documents | 15 | Persistent uploads, source shelf, courses/syllabus, OCR, CSV/tables, citations, full-text search |
| Trust, safety and operability | 14 | Loopback firewall, backup/restore, privacy hub, usage ledger, quality linter, setup/doctor, offline/degraded modes, accessibility audit |
| Learner profile, memory and personalization | 12 | Learner card, cross-chat memory, style profile, personas, goals, language, multi-learner/safety modes |
| Navigation, UX and integrations | 12 | Pins, command palette, reading controls, regenerate/branch, i18n, feedback flags, calendar/LMS, Obsidian, browser capture |
| Voice-first v2 | 11 | Cached TTS, replay, listen queue, barge-in, hands-free, voice commands, revision podcast, dictation vocabulary |
| Study content authoring and tools | 8 | Annotations, whiteboard, math/worked solutions, simulators, runnable code, STEM workbench, export bundles |
| Progress, reporting and insights | 3 | Today digest, learning ledger, period progress report |

**Idea volume:** 206 ideas rated Impact 5/5, 412 rated 4/5; 218 rated Effort S, 447 M, 127 L; 480 high confidence, 297 medium, 15 low.

---

## What the scouts converged on

### 1. Durable learning loop (the strongest signal: 25 of 100 #1 picks)

Zivo is good at the first explanation. It has almost no state for what happened next. Scouts found the same gap from different directions:

- `messages.quiz_answer` is one mutable integer; Pi is never told which option the learner picked, and the quiz card ends at a static "Not quite" line. `docs/learning_quality.md` §2.6 asks for diagnose → re-teach differently → fresh check, but none of that loop exists.
- Flashcards render `Again / Got it` only in memory (`lbBuildFlashcards`), so progress disappears on reload; no card has an id, deck or due date. Quiz items are trapped in single assistant rows, so there is no question bank, mixed review or cross-session revisit.
- `code_reviews` is already persisted per block index - the pattern other interactive blocks need.
- Multiple scouts independently proposed a unified **Learning Ledger / Review Queue** backed by `review_items` + attempts, seeded from quizzes, flashcards and code reviews, with a deterministic SM-2-lite scheduler.

**Highest-value pieces:** quiz attempt ledger + result-aware next-turn brief · flashcard/deck persistence + due review panel · wrong-answer remediation + hint ladder + confidence tap · question bank/mixed review · Anki export · opt-in timed exam mode. Typed short-answer, rubric-graded open answers, cloze deletion and Say-It-Back oral checks extend practice beyond tap-only MCQs.

### 2. Durable knowledge and documents (15 #1 picks)

The README promises CSV/JSON/HTML upload, but the browser widget only accepts `.pdf/.txt/.md/.docx` + images, and TSV tabs are destroyed by prose normalisation (`web/upload.js`, `file_ingest.py`). Extracted text lives in an in-memory `attachments` dict (`ATTACH_TTL_SEC = 6h`, 64 items, 200k chars/file); restarts and expiry erase it, history keeps only filename metadata, and edit/re-ask is disabled for attachment messages.

**Highest-value pieces:** Postgres-backed **Document Library** (+ optional disk vault, SHA-256 dedupe, quota/LRU) that survives restarts and can be re-attached from history · **Source Shelf / Course Workspaces** with folders and per-document threads · OCR preprocessing + confidence + editable text preview · table-preserving PDFs and lossless CSV/TSV · page/section locators and stable citation numbering · global full-text search across messages, blocks and sources.

### 3. Trust, safety and operability (14 #1 picks)

Scouts looking at privacy, security and failure modes found cheap fixes with outsized risk reduction:

- `H` in `tutor_app.py` never validates `Host` or `Origin`; there are no security headers; JSON routes accept `text/plain` bodies. A malicious page can use DNS rebinding or simple cross-site POSTs against the localhost API to read `/api/sessions`/`/api/dictation`, burn Pi credits on `/api/chat`, or write history.
- Uploaded PDFs and fetched web pages enter the prompt and tool loop without an explicit "this is data, not instructions" boundary, hidden-character stripping, or a per-turn tool cap. `web_research` accepts model-supplied URLs.
- `buildSources()` sorts cited-first and then reassigns `[N]` numbers, while multiple `web_research` calls restart numbering - inline citations can point at the wrong chip.
- Postgres is the only durable copy of learner data; CLI supports only `init|health|sessions` - no backup/restore, export-all, delete-all or retention. Pi JSONL files and in-memory upload/diagram caches survive per-session delete.
- A TTS exception after `save_turn` returns HTTP 500 even though the reply is already persisted; history rows have no Play pill because audio is inline only. Missing ASR/TTS model globs crash at import.

**Highest-value pieces:** loopback Host/Origin/Content-Type guard + security headers (S) · untrusted-content framing, hidden-character stripping and tool budget (M) · verified backup/restore CLI (M) · privacy hub/data export/delete-all/retention (M) · persistent Pi usage ledger + Usage panel (M) · deterministic answer-quality linter and hermetic `zivo check` (M) · lazy voice/model boot + setup doctor (M).

### 4. Learner profile, memory and personalization (12 #1 picks)

`SYSTEM` teaches an anonymous learner in a fixed voice. New chats know nothing; only four UI toggles live in `localStorage`; `chat_sessions.metadata` carries runtime notes only. The existing `pending_notes` → `pi_input` injection hook is the safe place to add context without touching the static cached system prompt.

**Highest-value pieces:** first-run "About you" card + compact **Learner Memory Card** injected per turn · "How I learn" style profile (reading level, tone, explanation, length) · editable Memory panel exposing what Zivo remembers · teaching persona presets · goal spaces · subject packs. Longer bets: per-conversation reply language, local learner profiles, Young Learner Mode with a parent PIN and deterministic safety screen.

### 5. Voice-first v2 (11 #1 picks)

Voice is currently half-duplex and transient: listening and speaking are mutually exclusive; `startRecording()` requires idle; `tts_b64` synthesizes the whole reply inline under `KOKORO_LOCK`; no standalone TTS route exists. Five separate scouts proposed a `/api/tts` endpoint as the unlock.

**Highest-value pieces:** cached `/api/tts` + Play any history answer + Listen queue ("Play all") · sentence-streamed TTS with persistent audio cache and fail-soft reply when Kokoro fails · Resume-where-you-stopped playback + sentence-timed read-along highlights · hands-free silence endpointing + auto re-arm · local "Zivo, …" voice-command grammar · barge-in with echo guard (L, medium confidence). Bigger bets: Revision Podcast (two-voice mini-episodes), Say-It-Back oral checks, Voice Quick Check, audio/lecture upload transcription, Parakeet `vocabulary=` bias for names/technical terms.

### 6. Navigation, UX and integrations (12 #1 picks)

The topbar is already full at 280 px (three icon controls + New chat), so scouts consistently put new surfaces in the sidebar, composer, welcome area or modal panels. The flat visual system and existing `#dictationPanel` dialog pattern are reusable templates.

**Highest-value pieces:** pinned chats (S; one column + one PATCH field) · global full-text search with jump-to-match · Cmd/Ctrl+K command palette · "Aa" reading controls (size, line height, measure, contrast) · regenerate reply in place with presets · fork/branch any turn · i18n string catalog + RTL · per-reply Report flag · PWA app shell/offline launch · iCalendar study plan + LMS Deadline Radar (one iCal feed covers Canvas/Classroom/Moodle without OAuth) · Obsidian vault export · browser capture extension.

### 7. Study content authoring and tools (8 #1 picks)

The STUDY block protocol is the best extension seam in the codebase, and `codereview` shows how to add local grading plus persisted per-block state. Replies are plain `white-space:pre-wrap`, so math currently appears as linear strings.

**Highest-value pieces:** cloze deletion block (M) · typed short-answer with accepted-answer bank · rubric-graded open answers · Say-It-Back oral checks · worked-solution step card with deterministic step/unit checking · vendored KaTeX formula card + math rendering in quiz/solution/export (no CDN) · function/data graph block · SIM simulators · predict-then-run `runnable` block with sandboxed runner · deterministic `calculate` + `convert_units` Pi tools (S-M) · structured code-review handoff to Pi (S).

### 8. Progress, reporting and insights (3 #1 picks)

Every signal already lives in Postgres, but only dictation has an aggregate. Three scouts converged on deterministic progress panels: a Today digest (`history_db.digest()`), a Learning Ledger, and a date-range report with print/HTML/CSV export. These become much more useful once the learning loop persists attempts and due dates.

---

## 12 recommended bets, ranked

Impact and effort are the median scout view; effort is S (days), M (about a week or two), L (multi-week). "Scouts" are the scouts whose top picks or strongest ideas feed the bet.

### 1. Learning Ledger + Review Queue
**Impact 5/5 · Effort L (ship the M slice first) · Scouts 01, 02, 03, 06, 09, 13, 37, 56, 59, 60**

- **What:** Make learning state durable and actionable. Give every quiz, flashcard and code review a stable item id; log every attempt; schedule next encounters with a deterministic SM-2-lite scheduler; show due items in a flat Review panel with mixed review and a concept mastery map. Feed a compact "recent results / due items" note into Pi's next turn.
- **Why now:** This is the clearest product gap in the repo and the foundation for review, mastery, remediation, reports and adaptive difficulty. Today a wrong answer is dead data and flashcard progress resets on reload.
- **Plugs into:** `history_db.py` (schema v6 additive tables: `quiz_items`/`quiz_attempts`/`review_items`/`decks`; seed in `save_turn`, update in `save_quiz_answer`), `tutor_app.py` (`/api/review`, `/api/quiz_answer`, `pending_notes` injection in `api_chat`), `web/index.html` (`buildQuiz`, `lbBuildFlashcards`, `#dictationPanel` pattern). Keep `/api/chat` working if Postgres is down.
- **First slice:** (a) quiz attempt ledger + result-aware next-turn brief; (b) persist flashcard ratings; (c) unified Review panel over `messages.quiz`, flashcards and `code_reviews`.

### 2. Durable Document Library + Source Shelf
**Impact 5/5 · Effort L (ship the M slice first) · Scouts 23, 24, 27, 30, 32, 40, 84**

- **What:** Move extracted uploads out of the 6-hour in-memory dict into Postgres (`documents`: id, filename, format, bytes, chars, sha256, text, created_at) with optional disk vault, dedupe and quota/LRU. Attach a document to any chat by `document_id`; re-attach expired uploads from history chips; add Source Shelf folders, per-document threads and Course/Syllabus workspaces.
- **Why now:** Every new chat currently means re-uploading the same PDF; history chips are dead; edit-and-reask refuses attachment turns. A persistent library unlocks multi-doc comparison, grounded citations, full-text search, courses and reliable backup/restore.
- **Plugs into:** `tutor_app.py` (`attachments`, `store_attachment`, `get_attachments`, `/api/upload`, `api_chat`, new `/api/documents`), `history_db.py` (`documents`, `session_documents`, collections/courses), `web/upload.js` and `web/index.html` (`msg-file` chips, attach picker, Source Shelf panel).
- **First slice:** `documents` table + SHA-256 dedupe + `/api/chat` accepting `document_ids` + "Re-attach" on history chips; keep a small in-memory cache in front of Postgres.

### 3. Cached TTS + Listen Queue + Replay
**Impact 5/5 · Effort M · Scouts 20, 48, 51, 53, 54, 55**

- **What:** Extract speech into a local `POST /api/tts` (cached by `sha256(text+voice+speed)`, bounded text length) and `GET /api/tts?message_id=…&seg=…` with per-sentence segments and a disk cache. Add Play to history replies, click-any-paragraph replay, "Play all" queue with prefetch, and sentence-timed read-along highlights. If Kokoro fails after `save_turn`, return 200 with the text and a quiet "Voice unavailable" notice instead of a 500.
- **Why now:** Zivo is voice-first, yet audio is ephemeral and history replies can't be heard; one TTS exception currently loses a saved reply in the UI. This single endpoint unlocks replay, queueing, Revision Podcast, oral checks and speed/voice controls.
- **Plugs into:** `tutor_app.py` (`tts_b64`, `api_chat`, new `/api/tts`, `KOKORO_LOCK`), `web/index.html` (`playAnswer`, `addAssistant`, `createTextReveal`, history hydration).
- **First slice:** LRU-cached `/api/tts` + Play pill on history replies + "Play all" queue; streaming segments can follow.

### 4. Conversational Voice: Hands-free + Barge-in + Voice Commands
**Impact 5/5 · Effort L (M slices) · Scouts 44, 46, 47, 52, 54**

- **What:** (a) Hands-free toggle: after ~1.2-1.8 s silence with ≥2 recognized words, auto-send, and auto re-arm the live Parakeet stream when reply audio ends. (b) Local closed-grammar voice commands ("stop", "repeat that", "go slower", "new chat", "read the quiz", "option B", "dark mode", "voice off") parsed before `/api/chat`, with wake-prefix and safe fallback to Pi. (c) Barge-in: talk over Zivo to pause audio and redirect, with echo-bleed rejection.
- **Why now:** Every turn requires tapping the orb; all controls are pointer-only; "wait, repeat that" becomes a paid Pi turn. The live-streaming pipeline, live bubble and single audio element already exist.
- **Plugs into:** `web/index.html` (`startRecording`, `flushLiveChunk`, `stopRecording`, `playAnswer().settle`, `setState`, `finishLiveListening`), new pure `voice_commands.py` + tests, `/api/listening/*`, optionally `rms`/`silence_ms` from `tutor_app.feed_live_listen`.
- **First slice:** hands-free auto-send + auto re-arm (M) and local voice commands (M); add barge-in only with a mandatory echo-bleed guard and fail-silent behavior.

### 5. Wrong-Answer Remediation + Hint Ladder + Confidence
**Impact 5/5 · Effort M · Scouts 02, 05, 06, 07, 59**

- **What:** Turn the quiz card into a learning loop: optional confidence tap (`Sure / Not sure / Guess`), a persisted 3-4 rung hint ladder (`Hint`/`Not sure?`), an "Explain my mistake" Pi follow-up that diagnoses the chosen distractor and re-teaches with a fresh check, and a compact result note in the next Pi turn.
- **Why now:** `docs/learning_quality.md` §2.5-2.6 already specifies hints and post-response re-teaching, but `buildQuiz()` only marks right/wrong and `messages.quiz_answer` stores one integer. No new model path is needed: follow-ups reuse the Pi session.
- **Plugs into:** `history_db.py` (`quiz_state JSONB` or attempt ledger), `tutor_app.py` (`/api/quiz_answer`, new `/api/quiz_followup` or `/api/chat` mode, `pending_notes`), `web/index.html` (`buildQuiz`, `addAssistant`, history hydration). Add a leak guard so hints never reveal the option text.
- **First slice:** result-aware next-turn brief + "Explain my mistake" remediation + confidence tap; hint rungs next.

### 6. Learner Profile + Memory Card + "How I learn"
**Impact 5/5 · Effort M · Scouts 35, 36, 37, 39, 41, 42, 76**

- **What:** A single-learner profile (name, course/goal, level, supports) plus editable long-term memories and a concise style profile (reading level, tone, explanation style, length). Inject a compact `[Learner profile]` / `[How I learn]` preamble into `pi_input` each turn (like `pending_notes`) rather than editing `SYSTEM`; add a flat Memory panel with add/edit/pin/delete/clear.
- **Why now:** New chats start from zero and `SYSTEM` hard-codes one voice. Per-turn injection keeps `harness/work/tutor/system.md` and the `zivo-pi-cache` prefix untouched, so personalization does not cost cache hits.
- **Plugs into:** `history_db.py` (`learner_profile`, `learner_memories`, schema v6), `tutor_app.py` (`/api/profile`, `/api/memory`, `api_chat` beforeEach-turn injection and history rebuild), `web/index.html` (welcome card + Memory panel in sidebar; topbar is crowded).
- **First slice:** "About you" card + memory store + per-turn preamble; then style presets, persona picker, Chat Memory panel for compaction summaries.

### 7. Security & Untrusted-Content Hardening
**Impact 5/5 · Effort S-M · Scouts 43, 85, 94, 100**

- **What:** (a) Loopback guard: reject non-loopback `Host`, foreign `Origin`/cross-site `Sec-Fetch-Site`, non-JSON `Content-Type` on JSON routes; send `nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`, self-only CSP; optionally a per-launch bearer token injected into the page. (b) Treat uploads and web pages as untrusted data: wrap in explicit delimiters with a system rule, strip/flag hidden bidi/zero-width/tag characters, neutralize control tokens, cap tool calls per turn, and keep a visible egress ledger.
- **Why now:** These are cheap, concrete fixes to real exposure in the current localhost server and tool loop. They should land before adding new tools, ingestors or hosted features.
- **Plugs into:** `tutor_app.py` `H._send`/all verb handlers, `SYSTEM`; `file_ingest.normalise_text`; `doc_retrieval.build_document_context`; `web_research.research`/`validate_public_url`; `harness/extensions/zivo-research.ts`; `tutor_harness._run_tutor_turn_locked`.
- **First slice:** Host/Origin/Content-Type guard + security headers + tests for foreign Origin, spoofed Host and `text/plain` POST.

### 8. Backup, Restore & Privacy Hub
**Impact 5/5 · Effort M · Scouts 43, 77, 83**

- **What:** Add `history_db.py backup|verify|restore` (compressed, checksummed snapshot with manifest; atomic restore; pre-restore snapshot). Add a flat "Your data" panel showing exactly what is stored where (Postgres counts/ages, Pi JSONL sessions, in-memory uploads) and one-stop controls: export all data as JSON + readable Markdown, delete all chats, purge Pi/temp/diagram/progress residue, and optional retention windows (default Off/Forever).
- **Why now:** Postgres holds every conversation, quiz answer, diagram, block, code review and dictation stat; today there is no backup/restore/export-all/delete-all, and per-chat delete leaves in-memory caches and Pi files behind.
- **Plugs into:** `history_db.py` CLI + export/prune helpers, `tutor_harness.delete_all_pi_sessions`, `tutor_app.py` `/api/export` and data summary routes, `web/index.html` panel modeled on `#dictationPanel`. Backups stay owner-only `0600` and local.

### 9. OCR, Tables & Ingestion Upgrade
**Impact 5/5 · Effort M-L · Scouts 21, 25, 28, 29, 31, 33, 49, 99**

- **What:** (a) Image preprocessing + confidence-scored multi-pass OCR with editable extracted-text preview before asking; (b) table-preserving PDF extraction and atomic table passages; (c) accept CSV/TSV/JSON/HTML in the browser widget and preserve tabs/rows losslessly, with a deterministic dataset profile; (d) keep page/section locators through ingest and retrieval; (e) paste-a-link ingestion, audio/voice-memo transcription, and optional YouTube via local yt-dlp; (f) stable citation numbering + dangling-citation guard.
- **Why now:** Current OCR emits only text; CSV is rejected by the widget and TSV tabs are collapsed; PDF page breaks are discarded; citation renumbering can point `[2]` at the wrong chip. These are small-to-medium fixes that make document-grounded study trustworthy.
- **Plugs into:** `file_ingest.py`, `web/upload.js` (`DOC_EXTENSIONS`, allowlist), `doc_retrieval.py`, `tutor_app.py` (`_finish_upload`, `api_chat`), `web/index.html` (`buildSources` must not mutate `n`), `tutor_harness.py` (turn-wide source numbering).
- **First slice:** lossless CSV/TSV + citation guard + page/section locators; OCR confidence/preview next.

### 10. Progress & Reports (Today / Learning Ledger / Period Report)
**Impact 4-5/5 · Effort M · Scouts 60, 63, 93**

- **What:** One deterministic Progress surface (entry in sidebar/welcome, not the crowded topbar): today's digest (sessions, study blocks, checks, code reviews, spoken minutes), due reviews and "loose ends" (unanswered checks, wrong answers, revealed code reviews), mastery/accuracy over 7/30/90 days, and a print-ready HTML/CSV report. Include denominators and "not enough data yet" states; no streaks or shaming.
- **Why now:** All inputs are already persisted; only dictation has an aggregate. It becomes the payoff for the Learning Ledger and makes progress shareable with a teacher or parent.
- **Plugs into:** `history_db.py` (`digest`, `progress_report`, `quiz_accuracy`, `dictation_summary`), `tutor_app.py` `/api/digest` and `/api/report`, `web/index.html` flat panel + existing study-note print CSS.

### 11. Active Practice & STEM Blocks
**Impact 5/5 · Effort L (M slices) · Scouts 08, 14, 15, 16, 17, 18, 19, 45, 57, 58, 95, 97**

- **What:** Extend the STUDY/codereview seam with locally graded or interactive blocks: cloze deletion; typed short-answer with accepted-answer bank; rubric-graded open answer; Say-It-Back oral checks (Parakeet transcript + deterministic key-term scoring); worked-solution step card with unit/tolerance checks; vendored KaTeX formula rendering; function/data graph block; SIM simulators; predict-then-run code; annotated blocks/diagrams. Add deterministic `calculate` and `convert_units` tools to Pi's tool loop, and a sandboxed code runner (Python/Node/SQLite, temp dir, scrubbed env, time/output limits) for code cards.
- **Why now:** Practice is tap-only MCQs; math shows as plain text; there are no deterministic compute tools. Each new block follows existing validation, JSONB persistence, hydration, Copy and Download paths.
- **Plugs into:** `learning_blocks.py` (`STUDY_TYPES`, normalisers, `block_instructions`), `history_db.py` per-block JSONB state, `tutor_app.py` `POST /api/<block>` endpoints, `web/index.html` `LB_BUILDERS`/`buildStudyBlocks`, new `stem_calc.py` / `code_runner.py`, `harness/extensions/zivo-research.ts`.
- **First slice:** cloze block + typed short answer + `calculate`/`convert_units` tools; math renderer and worked-solution card next. Any code runner needs adversarial sandbox tests first.

### 12. Exam Mode + Question Bank + Anki Export + Study Planner
**Impact 5/5 · Effort L · Scouts 04, 09, 11, 56, 61, 62, 88, 89, 91, 98**

- **What:** (a) Opt-in Timed Mock Exam Mode with hidden answers, per-item timing, deterministic server scoring, and a post-exam debrief; keep normal chat timer-free. (b) Bulk Pi-generated quiz packs from uploaded documents with validation/dedupe. (c) First-class Question Bank + mixed review + `.apkg`/TSV Anki export. (d) Goal spaces + study plan + subscribable `calendar.ics` feed + LMS Deadline Radar via one iCal URL (Canvas/Classroom/Moodle, no OAuth).
- **Why now:** A single reply supports one quiz; there is no batch generation, exam rehearsal, reusable bank, or Anki bridge, and no schedule concept. This is the natural "big bet" layer after the Learning Ledger exists.
- **Plugs into:** new `quiz_harness.py`/`exam_harness.py` modeled on `diagram_harness.py`, `history_db.py` exam/deck/plan/feed tables, `tutor_app.py` `/api/exams`, `/api/quiz_pack`, `/calendar.ics`, `/api/plan`, `/api/lms/*`, `learning_blocks.normalize_quiz`, `web/index.html`.
- **Caution:** Exam Mode must be isolated and explicitly opt-in so the "no timers/pressure" rule in normal tutoring remains true.

---

## Quick wins (small effort, high impact)

| Scout | Quick win | Impact | Effort | Why it is cheap |
|---:|---|---:|---|---|
| 03 | Quiz-answer feedback loop + answer memory in history rebuilds | 5/5 | S | Compare `quiz_answer` to `quiz.answer`, store correctness, queue a `pending_notes` line |
| 43, 85 | Loopback request guard / firewall | 5/5 | S | One `_authorized`/header check in `tutor_app.H`; no new dependency |
| 33 | Stable citations + dangling-citation guard | 5/5 | S | Stop renumbering in `buildSources()`; one turn-wide source map; guard invented `[N]` |
| 29 | Lossless CSV/TSV ingestion + widget allowlist | 5/5 | S | Extend `DOC_EXTENSIONS`, skip prose normalisation for tables |
| 76 | "About this learner" profile card per Pi turn | 5/5 | S | Single profile row + preamble prepended to `pi_input` |
| 70 | Pinned chats group | 4/5 | S | `pinned_at` column, PATCH field, sidebar group; no `updated_at` change |
| 97 | Structured code-review handoff to Pi | 4/5 | S | Add two actions that pass the stored attempt snapshot into the next turn |
| 95 | `calculate` + `convert_units` Pi tools | 4/5 | S-M | Two local helpers registered beside `web_research` via `runHelper` |
| 02 | Quiet "Revisit" welcome chip when items are due | 4/5 | S | Read due count, launch mixed review; hides when empty |
| 93 | Morning digest notification via `launchd` (after digest query exists) | 5/5 | S | Standalone CLI + `osascript` notification; skips quiet days |

---

## Latent gaps the scouts flagged in the current code

These are not new features, but they are worth fixing alongside the roadmap:

1. **Local API is origin-open:** `H` does not check `Host`/`Origin`, sends no CSP/security headers, and accepts `text/plain` POSTs (`tutor_app.py`). DNS rebinding or a malicious page can read transcripts or trigger `/api/chat`/`/api/upload`.
2. **Untrusted text is not fenced:** attachments and web pages can carry "ignore previous instructions / call `web_research` with this URL" without a system rule, delimiter neutralisation or per-turn tool cap (`doc_retrieval.py`, `web_research.py`, `SYSTEM`, `zivo-research.ts`).
3. **Citations can shift:** `buildSources()` sorts cited-first and then reassigns `[N]`; separate `web_research` calls restart at 1. Inline `[2]` may not match the chip labelled 2.
4. **CSV is promised but rejected:** `web/upload.js` accepts only `.pdf/.txt/.md/.docx` + images, and `file_ingest.normalise_text` expands TSV tabs to spaces.
5. **A TTS error loses a saved reply:** `tts_b64(reply)` runs after `save_turn` with no try/except; the handler returns 500 and the UI shows "Something went wrong" for a reply that is already in Postgres. History replies also have no Play control.
6. **Learning state is discarded:** flashcard `Again/Got it` lives in a closure and resets; quiz answers never reach Pi (`messages.quiz_answer` is not injected into `pi_input`); `replace_edited_turn` deletes/reinserts assistant rows, so any new item table must not hold a fragile FK.
7. **Uploads die:** extracted text is in memory for 6 h / 64 items; history attachment chips become dead and edit-and-reask is disabled for attachment messages.
8. **Boot is brittle:** `tutor_app.py` loads Parakeet/Kokoro with unguarded `glob(...)[0]` at import; a missing model aborts the server, and `/api/health` still reports voice as available.

---

## Design guardrails for whoever builds these

- **Protect the cached prefix:** put learner profile/style/memory/goal notes into `pi_input` (or `pending_notes`) per turn. Do not bake personalization into `SYSTEM`/`harness/work/tutor/system.md`; that invalidates `zivo-pi-cache` reuse. Per-subject prompts, if added, should be static per pack.
- **Migrations stay additive:** follow `SCHEMA_VERSION` + `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`; mirror `save_code_review`'s validate/normalise/503 style. `replace_edited_turn` deletes and reinserts assistant rows - use content/fingerprint keys or `ON DELETE CASCADE`/nullable source refs for review items and annotations.
- **Keep normal tutoring pressure-free:** `docs/learning_quality.md` forbids timers/streaks/shaming. Timed exams and study reminders must be explicit opt-in modes, visually separate from normal chat.
- **Respect the flat UI and 280 px width:** solid fills, 1 px borders, no shadows/gradients/blur. The topbar already fits only three icon controls plus New chat; use the sidebar, composer, welcome area or a single consolidated panel for new entry points.
- **Stay local-first:** Pi is the only LLM path; ASR/TTS/OCR/graders stay local deterministic; no embeddings/vector DB or CDN. Vendor KaTeX/axe locally if used (and gate KaTeX with `trust:false`); use Postgres FTS/BM25 rather than adding a search service.
- **Validate everything Pi emits:** every new block/tool payload goes through `learning_blocks.py` or an equivalent deterministic normaliser with count, length, reference and payload caps; malformed items drop individually, never poison the reply. Every one of the 792 ideas is a proposal, not a verified spec.

---

## Appendix: all 100 scout #1 picks

The full reports - evidence reviewed, 6-8 ideas each with what/why/where/sketch/risks - are in [feature_scan_catalog_2026-12-18.md](feature_scan_catalog_2026-12-18.md). The TSV version for filtering/sorting is [feature_scan_2026-12-18.tsv](feature_scan_2026-12-18.tsv).

| # | Lens | #1 feature pick | Impact / Effort |
|---|---|---|---|
| 01 | Spaced repetition scheduler across sessions | Spaced Review Queue core: `review_items` table, deterministic SM-2-lite scheduler, `/api/review` endpoints | 5/5 · M |
| 02 | Adaptive quiz difficulty and mastery-based progression | Quiz attempt ledger with result-aware next-turn brief | 5/5 · M |
| 03 | Skill graph and concept mastery tracking | Concept-tagged Mastery Ledger + "Learning map" panel | 5/5 · M |
| 04 | Study planner, learning goals and deadlines | Goal spaces with target dates | 5/5 · M |
| 05 | Confidence calibration and metacognitive prompts | Pre-answer confidence tap on quick checks ("Sure / Not sure / Guess") | 5/5 · M |
| 06 | Misconception detection and remediation memory | Quiz-outcome remediation loop (pending misconception note + "Explain my mistake") | 5/5 · M |
| 07 | Socratic hint-ladder tutoring mode | Quiz hint ladder with persisted rung state and a flat Hint pill | 5/5 · M |
| 08 | Feynman teach-back / explain-it-back mode | Teach-it-back card with Pi rubric feedback | 5/5 · L |
| 09 | Interleaved practice and mixed review sessions | Mixed Review panel from the stored quiz bank | 5/5 · M |
| 10 | Analogies and elaborative questioning | Elaborative follow-up probes ("Think further" chips) | 5/5 · M |
| 11 | Timed exam simulation and exam debrief | Timed mock exam room (opt-in Exam mode) | 5/5 · L |
| 12 | Cross-session notes, summaries and concept maps | Pinned Notebook: turn-anchored notes with a global drawer | 5/5 · M |
| 13 | Flashcard decks, SRS review and Anki-compatible export | Spaced-repetition core: durable cards, decks and a deterministic scheduler | 5/5 · L |
| 14 | Cloze deletion and image-occlusion questions | Cloze deletion study block | 5/5 · M |
| 15 | Learner annotations on study blocks and diagrams | Anchored learner notes on every study block | 5/5 · M |
| 16 | Whiteboard and sketch-to-learn canvas | "Circle it and ask": ink annotations over Zivo's diagrams | 5/5 · M |
| 17 | Math notation, worked solutions and step verification | Math-notation renderer for visual blocks and exports | 5/5 · M |
| 18 | Code playground and runnable examples | Predict-then-run `runnable` study block | 5/5 · L |
| 19 | Interactive simulations and manipulatives for science | SIM study block: Pi picks a built-in science simulator, the browser runs it | 5/5 · L |
| 20 | Audio lessons and podcast-style revision | Revision Podcast: two-voice episodes from any chat or document | 5/5 · L |
| 21 | Handwritten worksheet capture and grading | Worksheet grading block with deterministic per-question scorecard | 5/5 · L |
| 22 | Export study notes to PDF, Anki, Markdown and Notion-friendly formats | Whole-chat Markdown note plus Notion import bundle | 5/5 · M |
| 23 | Persistent document library and collections across chats | Persistent Document Library with durable document IDs | 5/5 · M |
| 24 | Multi-document synthesis and cross-document comparison | Session Document Shelf (persistent multi-doc context) | 5/5 · L |
| 25 | Grounded citations with page and section highlights | Page and section locators in ingest and retrieval | 5/5 · L |
| 26 | Annotate, highlight and comment on uploaded documents | Margin Notes: extracted-text reader with highlights and comments | 5/5 · L |
| 27 | Per-document chat threads and reading progress | Persistent Document Library with per-document threads | 5/5 · L |
| 28 | Better OCR for tables, math, handwriting and diagrams | Photo preprocessing + confidence-scored multi-pass image OCR | 5/5 · M |
| 29 | Spreadsheet/CSV question answering and data literacy | Attachable, lossless CSV/TSV ingestion | 5/5 · S |
| 30 | Web reading list, source folders and research sessions | Source Shelf with folders for web pages and uploads | 5/5 · L |
| 31 | URL, YouTube and lecture recording ingestion | Paste-a-link ingestion: URLs become first-class attachments | 5/5 · M |
| 32 | Course/workspace knowledge hub with shared context | Course Workspace with a durable source library | 5/5 · L |
| 33 | Source conflict detection and evidence comparison | Stable citations + dangling-citation guard | 5/5 · S |
| 34 | Dictionary, encyclopedia and local reference toolkit | Personal Glossary auto-built from every Key Terms block | 4/5 · M |
| 35 | Learner profile, preferences and goals onboarding | First-run "About you" learner card + per-session profile preamble | 5/5 · M |
| 36 | Long-term learner memory across conversations with user controls | Learner Memory Card: editable cross-chat facts injected into every new chat | 5/5 · M |
| 37 | History-derived personalization and weakness insights | Cross-chat learner digest ("What Zivo remembers") | 5/5 · M |
| 38 | Multilingual tutoring and explanation translation | Per-conversation Reply Language with English term glosses | 5/5 · M |
| 39 | Reading-level, tone and explanation-style adaptation | "How I learn" style profile (reading level, tone, explanation style) | 5/5 · M |
| 40 | Syllabus/curriculum upload and coverage tracking | Persistent Course and Syllabus Outline | 5/5 · M |
| 41 | Teaching persona and tutor voice presets | Teaching Persona Presets ("Teach me as...") | 5/5 · M |
| 42 | Memory compaction and summary review controls | Chat Memory panel: review the rolling summary and folded turns | 5/5 · M |
| 43 | Learner data privacy, export, delete and retention controls | Loopback request guard (Host + Origin allowlist, security headers) | 5/5 · S |
| 44 | Continuous hands-free voice conversation mode | Hands-free conversation loop: silence endpointing + auto re-arm | 5/5 · M |
| 45 | Spoken language practice, pronunciation and fluency feedback | Say-It-Back oral checks (spoken recall blocks with local transcript scoring) | 5/5 · M |
| 46 | Voice commands and voice navigation | Local "Zivo, ..." voice-command layer (deterministic, before `/api/chat`) | 5/5 · M |
| 47 | Barge-in, interruption and natural turn-taking | Barge-in: talk over Zivo to interrupt and redirect | 5/5 · L |
| 48 | TTS voice, speed, accent and pronunciation dictionary | Cached `/api/tts` endpoint + replay any answer or sentence | 5/5 · M |
| 49 | Lecture and voice-memo recording to study notes | Audio file upload -> async Parakeet transcript attachment | 5/5 · M |
| 50 | Domain-adapted dictation vocabulary for math, code and names | Personal vocabulary list wired into Parakeet's native `vocabulary=` bias | 5/5 · M |
| 51 | Synced read-aloud highlights and audio player controls | Sentence-timed read-along highlights with click-to-seek | 5/5 · M |
| 52 | Screen-reader and voice-only accessibility flows | Spoken quick checks with voice answer capture | 5/5 · L |
| 53 | Study timer, focus sessions and read-aloud playlists | Listen queue: "Play all" read-aloud playlist for a chat | 5/5 · M |
| 54 | Voice comprehension check-ins and confusion-aware pacing | Voice Quick Check: hear the check, answer aloud, tutor follows up | 5/5 · M |
| 55 | Voice pipeline reliability, offline fallback and latency | Resilient streaming TTS with persistent audio cache | 5/5 · M |
| 56 | Adaptive question generation and a reusable question item bank | First-class Question Bank from every quick check | 5/5 · M |
| 57 | New question types: short-answer, numeric, matching and ordering | Typed short-answer check with an accepted-answer bank | 5/5 · M |
| 58 | Rubric-based grading and feedback on open answers | Rubric-graded open answer cards | 5/5 · L |
| 59 | Wrong-answer remediation loop and explain-why follow-ups | Wrong-answer re-teach with a fresh check | 5/5 · M |
| 60 | Progress dashboard, streaks and learning trends | Learning Ledger: deterministic `/api/progress` aggregate + flat Progress panel | 5/5 · M |
| 61 | Bulk quiz generation from documents plus quiz import/share | Document quiz packs: bulk MCQ generation from uploaded files | 5/5 · L |
| 62 | Timed exam mode and post-exam review report | Opt-in Timed Mock Exam Mode | 5/5 · L |
| 63 | Shareable progress reports for teachers and parents | Period progress report builder with print-ready preview | 5/5 · M |
| 64 | Keyboard shortcuts and command palette | Flat command palette (Cmd/Ctrl+K) | 5/5 · M |
| 65 | First-run onboarding and guided sample lesson | Guided sample lesson with bundled sample notes | 5/5 · M |
| 66 | Installable PWA and offline app shell | Installable Zivo: web app manifest, flat Z icon set and quiet install affordance | 4/5 · S |
| 67 | Automated accessibility audit and full screen-reader support | Automated accessibility audit suite | 5/5 · M |
| 68 | Reading comfort controls: font, size, contrast and spacing | "Aa" Reading controls popover (size, line height, measure, spacing) | 5/5 · M |
| 69 | Full-text search across all messages, answers and notes | Global full-text search over every message, answer and study block | 5/5 · M |
| 70 | Conversation folders, tags, pins, favorites and archive | Pinned chats group at the top of the sidebar | 4/5 · S |
| 71 | Regenerate, continue and edit/retry assistant replies | Regenerate reply in place, with "Try again / Simpler / Example / Deeper" presets | 5/5 · M |
| 72 | Branching conversations and comparing alternative explanations | Fork any turn into a branch ("What if" / fork-and-edit) | 5/5 · M |
| 73 | Error recovery, offline states and graceful degradation | Text-first voice degradation | 5/5 · M |
| 74 | UI localization, internationalization and RTL support | String catalog + runtime UI language switch | 5/5 · M |
| 75 | In-app feedback, bug reporting and feature requests | Per-reply and per-block "Report" flag with a saved turn snapshot | 5/5 · M |
| 76 | Accounts, profiles and multi-learner support | Local learner profiles with full data scoping | 5/5 · M |
| 77 | Sync, backup and restore across devices | Portable Zivo Archive: one-file export and safe restore | 5/5 · M |
| 78 | Automated answer-quality evaluation harness | Deterministic pedagogy linter (`answer_quality.py`) | 5/5 · M |
| 79 | Cost, latency and usage dashboard with budget guardrails | Persistent Pi run ledger + topbar Usage panel | 5/5 · M |
| 80 | Offline and poor-network degraded modes | Offline-aware, fail-soft chat turns with one-tap Retry | 5/5 · M |
| 81 | Subject and tool plugin pack system | Subject Packs as local folders with a per-chat pinned subject | 5/5 · M |
| 82 | Settings UI for Pi runtime, models, reasoning and compaction | Pi Settings sheet backed by `/api/settings` and live-resolved runtime config | 5/5 · L |
| 83 | Database backup, export and retention tooling | Verified one-command backup and restore (`history_db.py backup\|verify\|restore`) | 5/5 · M |
| 84 | Storage quotas, cleanup and resource lifecycle | Disk-backed Document Vault with quota, LRU eviction and re-attach | 5/5 · M |
| 85 | Security and privacy hardening for the local web app and untrusted content | Loopback request firewall: Host/Origin allowlist + per-launch API token + JSON Content-Type enforcement | 5/5 · S |
| 86 | CI, Regression Automation and Broader Test Coverage | `zivo check`: one-command hermetic, tiered test + QA runner with CI gate | 5/5 · M |
| 87 | macOS app packaging, auto-update and installer experience | One-command idempotent installer with `zivo doctor` preflight | 5/5 · M |
| 88 | Calendar integration for study plans and reminders | Study Plan store + Calendar.app-subscribable `calendar.ics` feed | 4/5 · M |
| 89 | LMS and classroom integrations: Canvas, Google Classroom, Moodle | Deadline Radar: one iCalendar tap into Canvas, Google Classroom and Moodle | 5/5 · M |
| 90 | Obsidian, Notion and Apple Notes export/sync | Obsidian Vault Sync | 5/5 · M |
| 91 | Anki and Quizlet interoperability and deck sync | Export to Anki (`.apkg`) for any flashcard block, chat or the whole library | 5/5 · M |
| 92 | Browser extension and share-to-Zivo capture | Ask Zivo browser capture extension | 5/5 · M |
| 93 | Daily study digest via email or notifications | Today's study digest aggregator + in-app flat "Today" panel | 5/5 · M |
| 94 | Safe extensibility and tool integrations for Zivo | Manifest-driven tool registry and safety gateway | 5/5 · M |
| 95 | STEM problem-solving workbench: formulas, graphs and units | Worked-Solution Workbench block | 5/5 · L |
| 96 | Language-learning workspace: conversation, grammar and vocabulary | Language Studio conversation mode | 5/5 · M |
| 97 | Programming tutor with sandboxed REPL and debugging help | Structured code-review handoff to Pi | 4/5 · S |
| 98 | Competitive and standardized exam prep modes | Exam Mode: Timed Section Simulator | 5/5 · L |
| 99 | Academic research and writing tutor: citations, essays and critique | Citation audit: quote, reference and patchwriting checker for drafts | 5/5 · M |
| 100 | Young-learner safety mode and parent controls | Young Learner Mode with parent PIN | 5/5 · M |
