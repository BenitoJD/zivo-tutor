# Zivo roadmap 2026-12-18: implementation notes

This build delivers roadmap items 3 through 15 from `docs/feature_roadmap_2026-12-18.md`. Pi remains the only LLM runtime, all state stays in local PostgreSQL (schema v9, additive tables and columns), and the flat UI contract (solid fills, 1px rules, no shadows or gradients outside the orb material) is unchanged.

## 3. Persistent Document Library + Source Shelf

- **Database (v9)**: `documents`, `document_collections`, `session_documents`. Documents dedupe by SHA-256, enforce a local quota (`ZIVO_DOC_MAX_DOCS` default 200, `ZIVO_DOC_MAX_CHARS` default 20 MB of text) with LRU eviction, pinning, collections, rename and text editing.
- **API**: `GET /api/documents` (search, collection filter, quota, collections), `GET /api/documents/<id>?include_text=1`, `PATCH /api/documents/<id>` (filename, text, collection, pin), `DELETE /api/documents/<id>`, `GET/POST /api/document_collections`, `PATCH/DELETE /api/document_collections/<id>`. Uploads return `document_id`, `durable`, `deduped`, `format`, `pages` and OCR confidence. `/api/chat` accepts `document_ids` (shelf documents) and attaches them to `session_documents`.
- **UI**: new **Sources** workspace (sidebar key `F`, chord `G` then `F`): search, collection chips and manager, pinned-first cards with format/OCR/quota tags, rename, collection move, pin, two-click delete, **Preview** modal (metadata grid, dataset profile for CSV/TSV, OCR confidence banner, Edit text with save), and **Ask Zivo** which attaches a shelf chip in the composer. Saved chats show a `Sources in this chat` row.
- **MCP**: `zivo_list_documents`, `zivo_get_document`, `zivo_delete_document`, `zivo_chat(document_ids=...)` and `zivo://documents`.
- **OCR review**: upload.js and composer chips show OCR confidence when below 85% and a Review button that opens the document preview editor; OCR confidence is captured from Tesseract TSV output.

## 4. Document ingestion upgrade

- `file_ingest.py`: `pdftotext -layout` primary extraction with `[Page N]` markers and aligned-column pipe tables; pypdf fallback; OCR fallback records `ocr_confidence`, `ocr_confidence_level`, `ocr_words`, `ocr_low_confidence_words` and retries low-confidence images with PSM 6. CSV/TSV gain a bounded dataset profile (column types, missing, unique, min/max/mean, sample rows) and lossless row/tab preservation; JSON/text stay lossless; HTML headings become Markdown headings.
- `doc_retrieval.py`: passages carry locators (`page`, `section`) through `split_passages_with_locators`, `select_passages`, `search_documents` and `build_document_context` (for example `[file.pdf, passage 2 of 9] (page 3, section: Methods)`).

## 5. Wrong-answer remediation, hint ladder, confidence

- `remediation.py`: strict leak guard (hint must not name the correct option, answer index or explanation phrases), 4 deterministic hint rungs, fallback hints, confidence labels (sure, unsure, guess) and a remediation prompt.
- `history_db`: `review_attempts.confidence/hints_used`, `review_items.hints/last_confidence`, `save_quiz_hint`, `get_quiz_hints`, `quiz_context_for_followup`; `/api/quiz_answer` and `/api/review/answer` accept `confidence` and `hints_used`; `/api/quiz_hint` serves cached hints then asks Pi hint coach (`run_hint_coach`); `/api/quiz_followup` runs an isolated Pi explanation turn.
- **UI**: quick checks show a confidence chip row (Sure, Unsure, Guessed); on a wrong answer a quiet inline row offers progressive hints (cached per rung, up to 4, plain text lines) and Explain my mistake. In the tutor thread, Explain my mistake adds a real new user turn and a shimmering Thinking row, then appends Pi's reply and any fresh quick check as a normal assistant message, so history reload matches the live flow. The Review room keeps the same confidence + hint/inline follow-up flow, and history answers show saved confidence locking and any wrong-answer remediation.

## 6. Backup, restore, privacy hub

- `backup_kit.py`: atomic 0600 gzip tar archive (`manifest.json`, `database.json`, `pi_sessions/*`), verification, unsafe path and tamper rejection, Markdown export renderer.
- `history_db`: `write_backup`, `verify_backup`, `restore_backup` (replace or merge, automatic pre-restore safety snapshot, sequence re-sync), `export_all`, `export_markdown`, `data_summary`, `delete_all_data`, retention (`get_retention`, `set_retention`, `prune_history`).
- **API**: `/api/data/summary`, `/api/data/export?format=json|md`, `/api/data/backup`, `/api/data/backups`, `/api/data/backups/<name>`, `/api/data/restore` (JSON or raw gzip upload), `/api/data/delete` (chats, residue, everything), `/api/data/retention`, `/api/data/prune`.
- **UI**: **Your data & backups** card in Settings (also the Privacy hub): summary, create backup, backup list with download, Merge and Replace all (typed `RESTORE`), restore from uploaded archive, exports, residue scan and clean, what leaves your workspace, retention window save and prune, Delete all chats and Delete everything with typed confirmations. Restores and deletes refresh the app in place without navigating away from Settings.
- CLI: `.venv/bin/python history_db.py backup|verify|restore|export|retention|prune|digest`.

## 7. Active practice blocks + math rendering

- `practice_blocks.py`: deterministic grading for cloze (all blanks, accepted variants), short answer (accepted strings, numeric tolerance, unit conversion via `stem_calc`) and worked solutions (final answer, units, tolerance).
- `learning_blocks.py`: validates and normalizes `cloze`, `shortanswer` and `worked` blocks (still up to 3 study blocks per reply), with prompt instructions.
- `history_db`: `messages.practice_states`, `/api/practice_block` grades through `practice_blocks`, persists state and returns explanations only after a correct check.
- **Frontend**: active builders render inline blank inputs, short-answer inputs with hints, worked solutions with progressive step reveal and hints; Check/Clear/retry flows keep working after wrong attempts and hydrate saved progress from history.
- **Math**: KaTeX 0.16.11 is vendored locally in `web/vendor/katex` (JS, CSS, woff2 fonts, license) and `web/math.js` renders `$...$`, `$$...$$`, `\(...\)` and `\[...\]` in replies, quiz questions/options/explanations, practice blocks, hints, follow-ups and review cards, skipping inputs/code/buttons. `calculate` and `convert_units` tools in `harness/extensions/zivo-research.ts` back the math via `stem_calc.py`.

## 8. Cached TTS, replay and Listen queue

- `tts_cache.py`: persistent WAV + sidecar JSON cache (atomic writes, WAV validation, LRU prune by files/bytes, cache stats, sentence splitting and segment lists with timings).
- `tutor_app.py`: `synthesize_cached` powers `/api/chat` audio, `POST /api/tts` and `GET /api/tts?message_id=&speed=` (cached WAV plus sentence segments). Chat replies fail soft to text with `tts_error` when voice is unavailable.
- **UI**: every reply has **Listen** and **Queue** actions; the **Listen bar** shows title, queue position, read-along caption synced to playback segments, Prev, Pause/Resume, Next and Close. Queue items play sequentially, pause before recording starts, and respect voice speed (cache keyed by speed).

## 9. Question bank, quiz packs, Anki export, study planner

- **Question bank**: chat quick checks and flashcards are mirrored into `question_bank` (deduped by fingerprint) with a one-time backfill; quiz packs add questions and groups under `quiz_packs`. `/api/banks` (filters, search), `GET/POST/DELETE /api/banks` via tools; UI in **Practice hub > Question bank** with kind filters, search, answer details, selection and two-click delete.
- **Quiz packs**: `/api/quiz_packs` turns a shelf document and/or pasted notes into Pi-authored multiple-choice questions via isolated `run_quiz_pack`; generated packs appear in Saved packs and the question bank with one-click timed practice.
- **Anki export**: `/api/export/anki?format=apkg|tsv&scope=all|reviews|bank&topic=` builds a real Anki `.apkg` (via `study_kit` / `genanki`) or TSV; UI tab updates links live with scope, format and topic.
- **Study plan and LMS radar**: `study_kit.build_study_plan` gives a deterministic, time-boxed plan from due reviews and weak topics; `/api/plan` CRUD, `/api/plan/generate` (replaces only generated items), `/api/lms/feeds` add/refresh/delete using `feed_fetch.py` (SSRF-safe URL validation, manual redirects, size cap, ETag/304) and `/calendar.ics?token=` (private token, RFC 5545 via `study_kit.build_ics`, ETag/304). UI in **Practice hub > Study plan**.
- `study_kit.py` also builds the `.apkg` with legacy Anki collection schema and tolerant TSV.

## 10. Opt-in timed Mock Exam mode

- `history_db`: `exam_sessions`, `exam_items`; `create_exam` snapshots 4-option quiz questions from the question bank or saved quick checks; active exams never expose answers or explanations. `record_exam_response` and `submit_exam` enforce server time, auto-submit after the deadline, and compute score, accuracy, per-topic totals and timed-out state. `/api/exams`, `/api/exams/<id>`, `/answer`, `/submit`.
- **UI**: **Practice hub > Mock exams** requires ticking the opt-in checkbox before starting; `#examOverlay` shows a live countdown, question dots with answered state, Prev/Next, Submit confirmation, then results (accuracy, correct, unanswered, time used) and per-item review with answers unlocked. Active exams can be resumed from history. Exams never modify the normal tutor or review queue.

## 11. Today digest and progress reports

- `history_db.digest()` and `progress_report(days=7|30|90)` provide real denominators, daily series, mastery snapshot, topic breakdown and notes; `/api/digest` and `/api/report?days=&format=json|csv|html`.
- `progress_report.py` renders CSV and a print-ready flat HTML report plus digest notification helpers; `digest.py` prints, saves or sends a macOS notification (`--notify`).
- **UI**: Progress keeps the existing pulse, chart, practice and mix cards and adds a **Today** card (next step, due reviews, checks, review answers, spoken turns, study blocks, loose ends, actions) and a **Progress report** card (7/30/90 days, six metric cells, daily bars, notes, topics, Print/HTML/CSV).

## 12. Hands-free voice and local voice commands

- `voice_commands.py`: closed-grammar deterministic parser (wake word Zivo, themes, navigation, voice/quiet, hands-free, repeat/read answer, stop/pause/resume, speed changes, quiz reading, answer option A-D, reveal card, mute).
- **UI/API**: `/api/voice/command` runs before Pi; live transcripts call it directly and blob-audio turns pass `voice_command_check` so Pi is skipped for matched commands and never sees them. Voice commands trigger real UI actions with short cached spoken acknowledgements. Hands-free listening is a persisted toggle (`zivo-hands-free`, Settings > Voice & speaking); when on in voice mode, Zivo listens again after each reply, pauses during opt-in overlays, and supports barge-in by tapping the orb while speaking. Voice commands expose `window.ZivoVoiceCmd`.
- `voice_commands.py` keeps open questions untouched: only full grammatical matches are treated as commands.

## 13. How I learn and teaching personas

- `learner_style.py`: whitelisted style fields (`reading_level`, `explanation_style`, `tone`, `answer_length`), five personas (default, socratic, exam, simple, teachback), goal space context, cache-safe style note builder.
- **Profile**: `learner_profile.prefs` JSONB style keys, exposed via `/api/profile`; Settings **How I learn** card with chip rows and goal space manager (`/api/goal_spaces` CRUD: name, description, target date, up to 20).
- **Per-chat**: Style pill beside the composer opens a panel to choose a persona and goal space; choices persist via `PATCH /api/sessions/<id>` (`persona` in session metadata, `goal_space_id` column) and are injected only in the per-turn learner context tail block, keeping the static Pi system prefix and cache untouched. Default values emit no extra text.

## 14. Search, pins and navigation polish

- **Sidebar**: history rows gain Pin/Unpin (pinned first, persisted via `PATCH /api/sessions/<id>`). History search filters titles/previews instantly and also queries `/api/search` (PostgreSQL full-text + substring fallback over titles, messages, quizzes, blocks, sources and attachments) after a short debounce, listing Matching messages with kind pills; opening a hit loads the chat and highlights the matching message.
- **Command palette**: new pages and actions (Sources, Practice hub, Open review room, Read the last answer aloud, Hands-free toggle, Create backup now, Search every message) and `?query` message search mode with live results and Enter to open.
- **Reply actions**: Copy, Download, Listen, Queue, Regenerate (latest reply only: Retry, Simpler, With an example, Go deeper; replaces in place keeping the message id and stable review item keys, mocked/real tests cover payload) and Branch (forks through that answer into a new chat).
- **Navigation**: sidebar now has 9 workspace items (keys `H W D L F R P S ?`), chords `G` then `F` and `G` then `R`, shortcuts page updated to 19 rows, palette to 22 commands. Reading size (Small/Medium/Large) is saved in Settings > Appearance and applied with `html[data-reading]`.

## 15. PWA and offline shell

- **PWA**: `web/manifest.webmanifest` (standalone, theme color, icons, shortcuts), icons in `web/icons/` (192, 512, maskable 512, favicon 32), `web/sw.js` service worker (precache shell, network-first navigation with cached shell fallback, cache-first static assets, runtime cache trimmed, skips `/api/*`, `/calendar.ics`, `/site/*`), and a flat `web/offline.html`. The server serves `/manifest.webmanifest`, `/sw.js` with `Service-Worker-Allowed: /`, `/icons/*`, `/offline.html`, `/vendor/katex/*` and `/math.js`. The page registers the worker in secure contexts, shows an Install app button when the browser offers installation, and survives a network cut with the cached interface shell.

## Verification snapshot

- **Unit tests**: 489 tests pass (`.venv/bin/python -m unittest` across all `test_*.py` except the two standalone scripts `test_tts.py` and `test_e2e_http.py`). New coverage: `test_roadmap_db.py` (14 DB/integration tests), `test_tts_cache.py` (4), `test_feed_fetch.py` (5), `test_progress_report.py` (4), `test_audit_regressions.py` (25 verification-round regression tests), plus the pure-module suites for stem math, voice commands, study kit, backup kit, remediation, practice blocks, quiz packs and learner style; MCP tests now cover 24 tools / 10 resources.
- **Browser QA**: 37 suites green on headless Chrome against the test database. `qa_roadmap.js` covers 35 checks across all roadmap surfaces including the PWA offline shell; the six button-by-button suites (`qa_btn_sources`, `qa_btn_chat`, `qa_btn_history`, `qa_btn_practice`, `qa_btn_settings`, `qa_btn_shell`) add 65 checks. Existing suites were updated only for intentional contract changes (9-item nav, 8 Settings cards, 19 shortcut rows, 22 palette commands, 6/7 reply actions) and deterministic-timing fixes (`qa_speechsync`, `qa_review`, and `qa_history` waits for the debounced message search). Audit fixes and regression coverage are recorded in `docs/verification_round_2026-12-18.md`.
- **Text policy**: new source, script, QA and doc files contain no em/en dashes (`qa_text_policy.py` only reports pre-existing files).
