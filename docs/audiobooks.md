# Audiobooks

Audiobooks turn any readable source (PDF, Word, EPUB, slides, spreadsheets, HTML, plain text, a clear scan, a saved source document or pasted text) into a chapterized narrated book. It is a long-form companion to **Audio lessons**: audio lessons are short two-host podcast summaries, while an audiobook narrates the whole document chapter by chapter and can be listened to progressively and downloaded.

Added 2026-12-25.

## Two narration modes and AI clean-up

- **Read as written** (`verbatim`): deterministic cleanup and chapterization of the source text, narrated by one voice.
- **Study edition** (`study`): each chapter passes through one isolated, tool-free Pi turn that adds a short spoken intro, a lightly smoothed but faithful narration, a spoken recap, key terms and one quick-check question with an explanation. The audio includes the intro, narration, recap and a spoken quick check. If the editor is unavailable or returns unusable output, the chapter falls back to narration as written and is flagged with `study.fallback`.
- **AI clean-up for audio** (`cleanup=ai`, optional and independent of the narration mode): each chapter passes through one isolated, tool-free Pi turn (`run_audiobook_cleaner`, prompt written to `harness/work/tutor/audiobook_cleanup_system.md`) that removes print-only material such as indexes, tables of contents, copyright and publisher pages, ISBN and printing details, credits, footnote/endnote markers, citation brackets, URLs and emails, markdown/HTML, table pipes and figure captions, and turns tables or lists with real information into natural spoken sentences while preserving every fact and the source order. Chapters that are entirely an index, contents page or copyright page are marked `skipped` and excluded from chapter totals, downloads and playback. If Pi is unavailable or returns unusable output, the chapter falls back to the deterministic cleaned text and is flagged with `cleanup.fallback` plus a reason. The create panel exposes this as the **AI clean-up for audio** checkbox (on by default when Pi is available); the JSON/upload API accepts `cleanup=off|ai` and the chat tool `create_audiobook` accepts `cleanup`.

Study edition prompts live in `audiobooks.SYSTEM` and are written to `harness/work/tutor/audiobook_system.md` at startup (`tutor_app.set_audiobook_system_prompt`). Clean-up prompts live in `audiobooks.CLEANUP_SYSTEM` and are written to `audiobook_cleanup_system.md`. Isolated runs go through `tutor_harness.run_audiobook_architect` (`role="audiobook"`, static prompt cache key via `session_prefix="audiobook"`) and `run_audiobook_cleaner` (`role="audiobook_cleanup"`, `session_prefix="audiobook-cleanup"`).

## Source preparation

`audiobooks.build_chapters` handles cleaner text and chapter detection:

- Drops repeated running headers/footers, `[Page N]` markers, standalone page numbers, contents and table-of-contents leader lines, separators, image markdown, HTML tags, URLs, emails, citation brackets and footnote markers, copyright/ISBN/publisher boilerplate, Project Gutenberg license blocks between START/END markers, and print-only sections (index, bibliography, references, table of contents, copyright, credits, permissions, about the author, also by, list of figures/tables, endnotes/footnotes, acknowledgements); joins PDF hyphenated line breaks; strips markdown/emphasis and list markers; turns pipe tables into spoken clauses and normalizes long dashes.
- Detects chapters from Markdown headings, `Chapter`/`Part`/`Section`/`Unit`/`Lesson`/`Module` keywords with numbers or standalone short headings, ALL-CAPS heading lines, and numbered short headings in a second pass. Sentence-like prose that merely starts with `Chapter N ...` is not treated as a heading, and bodyless stacked headings such as `PART 5` followed by `CHAPTER 22` are joined into `PART 5 - CHAPTER 22` so authored part titles survive. A leading document heading becomes the book title when no title is supplied.
- Falls back to paragraph-aligned chunks titled `Part 1`, `Part 2`, ... when no headings are found, splits oversized chapters at paragraph/sentence boundaries (targeting about 6,000 characters per chapter, capped at 14,000 so study edition prompts never omit text) and labels generated continuation pieces with `(Part N)` or `(Cont. N of M)` for authored Part/Book/Unit headings so they never collide with authored `Part 5`, folds same-title neighbors and caps at 120 chapters. Authored Part 5 and Part 6 chapters are preserved as distinct chapters.
- Minimum source length is 40 characters. Uploaded files are extracted at the full-book limit (`ZIVO_AUDIOBOOK_MAX_CHARS`, default 1,200,000 characters, roughly 22 hours of speech) instead of the 200,000-character chat/shelf upload cap. Shelf documents stay limited by their own stored text.

## Pipeline and job

1. `POST /api/audiobooks` or `POST /api/audiobooks/upload` validates the source, mode and voice/language pack, then persists an `audiobooks` row plus pending `audiobook_chapters` rows and submits a native ETA `audiobook_build` DAG through `job_service`. There is no audiobook usage quota or character limit check.
2. The job processes chapters in order and checkpoints each finished chapter. For study mode or `cleanup=ai` it adapts each chapter first (`status='adapting'`, book `status='preparing'`), then synthesizes (`status='synthesizing'`). AI clean-up runs once per chapter and stores its result in the chapter's `study.cleanup` metadata; skipped print-only sections are marked `skipped`, excluded from `total_chapters`, downloads and playback.
3. Each chapter is split into sentence-aligned TTS segments (700 characters max). Segments call the server-side on-device NeuTTS Mini 1 engine (`local_tts.py`, not browser live TTS) through the shared WAV cache (`tts_cache`) without word-alignment ASR calls, are concatenated into one WAV, and encoded to 64 kbps mono MP3 with `ffmpeg` (fallback: WAV when `ffmpeg` is unavailable). Segment durations and text are stored on the chapter for the transcript/detail view. Each TTS segment is retried up to three times with exponential backoff on transient errors; completed segments are checkpointed to a partial PCM file plus `.chapter-<idx>.checkpoint.json` in the book folder so Retry resumes inside the chapter instead of re-synthesizing finished segments. The speech adapter uses prose-friendly `speakable` cleanup that keeps ALL-CAPS titles, acronyms and numeric ranges (3-5 -> "3 to 5") intact.
4. Once a chapter audio file is assembled, the chapter is marked ready with its character count metadata. No usage quota is consumed or charged. Finished chapters are playable immediately while later chapters are still running. A failure in one chapter marks only that chapter failed and continues narrating the remaining chapters; the book becomes `failed` with its ready chapters intact, labelled "Partly ready" in the UI, and exposes per-chapter Retry (`POST /api/audiobooks/<id>/chapters/<idx>/retry`) plus whole-book Retry from the unfinished chapters. Retrying an active book returns the existing job instead of spawning a duplicate.
5. When every narratable chapter is ready the book becomes `ready` at 100 percent. A whole-book M4B (AAC, chapter markers, metadata, faststart) and a per-chapter ZIP are assembled lazily on download and cached under a per-book single-flight lock, then invalidated on retry, rename or chapter rebuild; skipped sections are excluded from both downloads.

Failures checkpoint progress: ready chapters stay available and a failed or partly ready book's Retry resets only unfinished chapters. Deleting a book cancels its job, removes rows and deletes its tenant-scoped audio folder. A job interrupted by a server restart is requeued by the ETA reaper and resumes from ready chapters and partial chapter checkpoints; missing chapter files are re-narrated. ETA lease heartbeats keep long builds alive while progress continues. `save_position` does not bump `updated_at`, so active playback cannot keep a dead build from going stale. Books stuck in an active state for `ZIVO_AUDIOBOOK_STALE_SEC` (default 6 hours) are marked failed for Retry.

## Data model (schema v24)

- `audiobooks`: title, author, source kind/ref/label, mode, language, voice, status, error, job id, chapter counts, characters, duration, progress, saved position (`position_sec`, `chapter_index`), meta JSONB (TTS language, estimated duration, format/truncation flags), timestamps.
- `audiobook_chapters`: book id, index, title, `source_text`, `narration_text`, `study` JSONB, status, error, duration, audio file name, MIME, bytes, characters, segment metadata, timestamps; unique `(audiobook_id, idx)` with cascade delete.
- **No audiobook quota:** audiobooks are not metered in `public.auth_usage`, and there is no daily or per-book character limit gate or per-chapter charge. The existing general daily usage limits (for example the API request counter) still apply to HTTP requests as they do elsewhere. Guests remain blocked from `/api/audiobooks` by the guest path gate, and the maximum source size is controlled by `ZIVO_AUDIOBOOK_MAX_CHARS` (a technical extraction cap, not a usage quota).

Both tables are included in export, backups, serial resets, merge restore and delete-everything. Audio binaries are intentionally not stored in backups: after a restore, `audiobooks.mark_missing_audio()` flags restored rows whose files are absent as failed with a Retry message while keeping scripts and study data; replace restore also clears the tenant's audio folder before reloading rows. Privacy delete-all removes the tenant audio folder.

## HTTP routes (`feature_audiobooks.py`, priority 25)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/audiobooks?limit=24` | List saved books plus capabilities |
| GET | `/api/audiobooks/capabilities` | Modes, language packs, voices, limits, TTS availability |
| GET | `/api/audiobooks/<id>` | Book with chapter summaries (no long text) |
| GET | `/api/audiobooks/<id>/chapters/<idx>` | Chapter transcript, study data and segment metadata |
| GET | `/api/audiobooks/<id>/chapters/<idx>/audio` | Range-capable chapter audio (`?download=1` attachment) |
| GET | `/api/audiobooks/<id>/download?format=m4b\|zip` | Whole-book M4B or chapter ZIP (409 until every narratable chapter ready) |
| POST | `/api/audiobooks` | Create from pasted text (`source_kind=text`) or shelf document (`source_kind=document`); optional `cleanup=off\|ai` |
| POST | `/api/audiobooks/preview` | Preview cleaned chapters, character count and listening estimate before creating (text or shelf document) |
| POST | `/api/audiobooks/upload?filename=...&mime=...&cleanup=off\|ai` | Create from a raw uploaded file (300 MB default) |
| POST | `/api/audiobooks/<id>/retry` | Reset unfinished chapters and resume the build (idempotent while active) |
| POST | `/api/audiobooks/<id>/chapters/<idx>/retry` | Reset and retry one failed chapter without redoing ready chapters |
| PATCH | `/api/audiobooks/<id>` | Rename book/author/chapter titles; save chapter index and position |
| DELETE | `/api/audiobooks/<id>` | Cancel job, delete rows, cache and audio files |

Audio streaming honors single HTTP byte ranges (`206 Partial Content`, `Content-Range`, suffix ranges, `416` for unsatisfiable ranges) for browser seeking, and download responses set `Content-Disposition: attachment`. Errors map to plain JSON: `400` validation, `404` missing, `409` not ready, `413` upload too large, `503` TTS/export unavailable or busy queue.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `ZIVO_AUDIOBOOK_DIR` | `$XDG_DATA_HOME/zivo/audiobooks` or `~/.local/share/zivo/audiobooks` | Persistent audio storage root (Docker volume `/data` via HOME) |
| `ZIVO_AUDIOBOOK_MAX_CHARS` | `1200000` | Max characters extracted/narrated per book |
| `ZIVO_AUDIOBOOK_UPLOAD_BYTES` | `314572800` (300 MB) | Max raw audiobook upload size |
| `ZIVO_AUDIOBOOK_STALE_SEC` | `21600` | Active rows older than this become failed for Retry |
| `ZIVO_NEUTTS_MODEL_DIR`, `ZIVO_NEUTTS_THREADS`, `ZIVO_NEUTTS_NEURAL_ENGINE`, `ZIVO_TTS_CACHE*` | see `docs/cloud_speech.md` | Server-side on-device NeuTTS Mini 1 batch model folder, threads, Neural Engine mode and WAV cache |

## Standalone product at `/audiobooks/`

Audiobooks is also its own product surface at **`/audiobooks/`**, sharing the same `web/audiobooks.js` / `web/audiobooks.css` studio:

- Signed-out visitors and guests to `/audiobooks/` get a public landing page (`web/audiobooks/landing.html`) explaining both narration modes, AI clean-up, the chapter player, source formats, downloads, privacy and a 6-question FAQ, with `Organization`, `Person`, `WebSite`, `WebApplication`, `WebPage`, `BreadcrumbList` and `FAQPage` JSON-LD. `?preview=landing` forces the landing for previews and visual QA. Guests stay on the landing because `/api/audiobooks` remains account-only and blocked for guest previews.
- Signed-in learners get `web/audiobooks/app.html`, a standalone shell with a sticky top bar, appearance toggle, mobile menu, account chip and footer, without any workspace sidebar or tutor chrome. The studio, player, transcript, study quick checks, progress polling and downloads work in this shell; the workspace page keeps its `Open standalone` header link to `/audiobooks/`.
- `audiobooks_surface.py` owns both shells, `surface_for` / `start_url_for` and the `/audiobooks/assets/*` static map. `tutor_app.py` serves `/audiobooks` (redirect to `/audiobooks/`), `/audiobooks/` and `/audiobooks/assets/*` before the auth gate, mirroring `/notes/`.
- The workspace Audiobooks page (`/?page=audiobooks`) stays available and shares the same studio code.
- Discovery: the public site mobile nav, pill nav, pricing card, FAQ, footer, `llms.txt`, `llms-full.txt` and the shared blog/MCQ footer link to `/audiobooks/`; every site/blog/MCQ/Notes/File share shell cross-links it; the PWA manifest shortcut and login footer point to it.

Files for the standalone surface:

- `audiobooks_surface.py` standalone `/audiobooks/` landing and app shells, surface choice and asset map
- `web/audiobooks/landing.html`, `web/audiobooks/app.html` standalone `/audiobooks/` shells
- `web/audiobooks/assets/audiobooks-landing.css`, `audiobooks-app.css`, `audiobooks-surface.js` standalone styling and shell behaviour (`zivo-theme` appearance key, toast, `pageHeader` helper, account chip)
- `test_audiobooks_surface.py` standalone render, JSON-LD, asset, discovery and HTTP tests
- `qa_audiobooks_standalone.js` headless Chrome QA for `/audiobooks/`

## Workspace UI (`web/audiobooks.js`, `web/audiobooks.css`)

A new **Audiobooks** workspace page is in the primary sidebar under Study, on `G` then `B`, in the command palette and at `?page=audiobooks`. It uses the shared Zivo Clarity Light/Dark tokens.

- **Create panel**: Upload file / Paste text / From Sources tabs; optional title; Read as written and Study edition mode cards; **AI clean-up for audio** toggle with clear explanation and automatic fallback; language and voice pickers from the speech packs; live listening estimate using the server's chars-per-second setting with mode/clean-up notes; client-side upload size check and XHR upload progress; inline validation and server errors; queue-full responses keep the saved book and open it instead of creating duplicates.
- **Library**: responsive book cards with cover initials, mode, AI clean-up and status badges (including "Partly ready" for a failed book with ready chapters and "Paused" for a time-limit stop), duration, narration progress, listening "Continue ch. N" progress, progress bar while narrating and Listen/Continue/Open, Retry, two-step Delete actions.
- **Player**: back button, hero cover/title/meta, live progress note with polling that patches sections without rebuilding the open transcript or quick check, large play/pause, -15s/+15s, seek slider, elapsed/duration, speed (0.75x to 2x), sleep timer (5 to 60 minutes), chapter list with waiting/ready/failed/skipped states and per-chapter Retry, chapter detail with transcript and study blocks (intro, key terms, recap, interactive quick check with Try again and Continue), synced segment-level tap-to-seek transcript with active-sentence highlighting, chapter download link, download links for `.m4b` and `.zip`, and two-step delete. Playback auto-advances to the next ready chapter, waits for the next chapter while it finishes narrating, pauses for an unanswered end-of-chapter quick check, uses Media Session metadata/controls, and saves position with a single in-flight PATCH queue + visibility/pagehide keepalive. Study quick checks and answers persist across poll updates.
- **Accessibility and layout**: keyboard focus rings, Space toggles playback and Left/Right (Shift for 15s) seek when focus is not on a control, `<`/`>` switch chapters, aria labels/status live regions, reduced-motion handling, and single-column layouts at 980 px and 620 px.

## Verification

- `test_audiobooks.py` (24 tests): cleanup, chapter detection and fallback chunking, authored Part 5-6/stacked heading preservation, print boilerplate and TOC/index stripping, study prompt delimiter neutralization, parser bounds and fallback, AI clean-up parser/drop/fallback and API flow, narration assembly in multiple languages, isolated Pi runners, upload/document/text sources, schema/export/merge round-trip, no-quota behavior (no usage metric, charge or limit gate), end-to-end build job with real ffmpeg MP3/JSON, Range audio and download routes, PATCH persistence, delete, mid-book failure + partial continuation and per-chapter retry, segment retry + partial checkpoint resume, preview route, idempotent active retry, study mode and fallback, missing-audio restore detection and tenant storage cleanup.
- `test_audiobooks_surface.py`: standalone `/audiobooks/` landing render and JSON-LD FAQ graph, surface choice and start URL (including guests staying on the landing), app shell tokens/noindex/asset order, local asset cleanliness, discovery/cross-links, live routes, redirects, signed-out landing gate and auth-exempt access.
- `qa_audiobooks.js` (19 checks): headless Chrome QA for navigation, library and create flow with progressive chapter polling, real playback/skip/speed/sleep/pause position save, chapter transcript, Range streaming, M4B and ZIP downloads, study quick check, two-step delete, 390 px Dark library/player fit and zero console errors.
- `qa_audiobooks_standalone.js`: headless Chrome QA for `/audiobooks/` landing, appearance toggle, mobile menu and fit, standalone app shell and workspace chrome absence.
- `test_job_service.py`: native ETA-backed job service and `/api/jobs` status/cancel routes.
- `.github/workflows/ci-cd.yml` runs `qa_audiobooks.js` in the browser job and sets `ZIVO_AUDIOBOOK_DIR=/tmp/zivo_ci/audiobooks` for the test server.
- `qa_text_policy.py` passes with no em/en dashes.
