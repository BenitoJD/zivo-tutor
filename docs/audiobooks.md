# Audiobooks

Audiobooks turn any readable source (PDF, Word, EPUB, slides, spreadsheets, HTML, plain text, a clear scan, a saved source document or pasted text) into a chapterized narrated book. It is a long-form companion to **Audio lessons**: audio lessons are short two-host podcast summaries, while an audiobook narrates the whole document chapter by chapter and can be listened to progressively and downloaded.

Added 2026-12-25.

## Two narration modes

- **Read as written** (`verbatim`): deterministic cleanup and chapterization of the source text, narrated by one voice.
- **Study edition** (`study`): each chapter passes through one isolated, tool-free Pi turn that adds a short spoken intro, a lightly smoothed but faithful narration, a spoken recap, key terms and one quick-check question with an explanation. The audio includes the intro, narration, recap and a spoken quick check. If the editor is unavailable or returns unusable output, the chapter falls back to narration as written and is flagged with `study.fallback`.

Study edition prompts live in `audiobooks.SYSTEM` and are written to `harness/work/tutor/audiobook_system.md` at startup (`tutor_app.set_audiobook_system_prompt`). Isolated runs go through `tutor_harness.run_audiobook_architect` (`role="audiobook"`, static prompt cache key via `session_prefix="audiobook"`).

## Source preparation

`audiobooks.build_chapters` handles cleaner text and chapter detection:

- Drops repeated running headers/footers, `[Page N]` markers, standalone page numbers, contents and table-of-contents leader lines, separators, image markdown, HTML tags, URLs, emails, citation brackets and footnote markers; joins PDF hyphenated line breaks; strips markdown/emphasis and list markers; turns pipe tables into spoken clauses and normalizes long dashes.
- Detects chapters from Markdown headings, `Chapter`/`Part`/`Section`/`Unit`/`Lesson`/`Module` keywords with numbers or standalone short headings, ALL-CAPS heading lines, and numbered short headings in a second pass. A leading document heading becomes the book title when no title is supplied.
- Falls back to paragraph-aligned chunks titled `Part 1`, `Part 2`, ... when no headings are found, splits oversized chapters at paragraph/sentence boundaries (keeping each chapter within 14,000 characters so study edition prompts never omit text), folds same-title neighbors and caps at 120 chapters.
- Minimum source length is 40 characters. Uploaded files are extracted at the full-book limit (`ZIVO_AUDIOBOOK_MAX_CHARS`, default 1,200,000 characters, roughly 22 hours of speech) instead of the 200,000-character chat/shelf upload cap. Shelf documents stay limited by their own stored text.

## Pipeline and job

1. `POST /api/audiobooks` or `POST /api/audiobooks/upload` validates the source, mode and voice/language pack, then persists an `audiobooks` row plus pending `audiobook_chapters` rows and submits a durable `audiobook_build` job (`job_runner`). There is no audiobook usage quota or character limit check.
2. The job processes chapters in order and checkpoints each finished chapter. For study mode it adapts each chapter first (`status='adapting'`, book `status='preparing'`), then synthesizes (`status='synthesizing'`).
3. Each chapter is split into sentence-aligned TTS segments (700 characters max). Segments call cloud TTS through the shared WAV cache (`tts_cache`) without word-alignment ASR calls, are concatenated into one WAV, and encoded to 64 kbps mono MP3 with `ffmpeg` (fallback: WAV when `ffmpeg` is unavailable). Segment durations and text are stored on the chapter for the transcript/detail view.
4. Once a chapter audio file is assembled, the chapter is marked ready with its character count metadata. No usage quota is consumed or charged. Finished chapters are playable immediately while later chapters are still running.
5. When every chapter is ready the book becomes `ready` at 100 percent. A whole-book M4B (AAC, chapter markers, metadata, faststart) and a per-chapter ZIP are assembled lazily on download and cached, then invalidated on retry, rename or chapter rebuild.

Failures checkpoint progress: ready chapters stay available and a failed book's Retry resets only unfinished chapters. Deleting a book cancels its job, removes rows and deletes its tenant-scoped audio folder. A job interrupted by a server restart is requeued (`RESUMABLE_KINDS` includes `audiobook_build`) and resumes from ready chapters; missing chapter files are re-narrated. Books stuck in an active state for `ZIVO_AUDIOBOOK_STALE_SEC` (default 6 hours) are marked failed for Retry.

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
| GET | `/api/audiobooks/<id>/download?format=m4b\|zip` | Whole-book M4B or chapter ZIP (409 until all chapters ready) |
| POST | `/api/audiobooks` | Create from pasted text (`source_kind=text`) or shelf document (`source_kind=document`) |
| POST | `/api/audiobooks/upload?filename=...&mime=...` | Create from a raw uploaded file (300 MB default) |
| POST | `/api/audiobooks/<id>/retry` | Reset unfinished chapters and resume the build |
| PATCH | `/api/audiobooks/<id>` | Rename book/author/chapter titles; save chapter index and position |
| DELETE | `/api/audiobooks/<id>` | Cancel job, delete rows, cache and audio files |

Audio streaming honors single HTTP byte ranges (`206 Partial Content`, `Content-Range`, suffix ranges, `416` for unsatisfiable ranges) for browser seeking, and download responses set `Content-Disposition: attachment`. Errors map to plain JSON: `400` validation, `404` missing, `409` not ready, `413` upload too large, `503` TTS/export unavailable or busy queue.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `ZIVO_AUDIOBOOK_DIR` | `$XDG_DATA_HOME/zivo/audiobooks` or `~/.local/share/zivo/audiobooks` | Persistent audio storage root (Docker volume `/data` via HOME) |
| `ZIVO_AUDIOBOOK_MAX_CHARS` | `1200000` | Max characters extracted/narrated per book |
| `ZIVO_AUDIOBOOK_UPLOAD_BYTES` | `314572800` (300 MB) | Max raw audiobook upload size |
| `ZIVO_JOB_AUDIOBOOK_TIMEOUT` | `7200` | Build job deadline in seconds (up to 7 days) |
| `ZIVO_AUDIOBOOK_STALE_SEC` | `21600` | Active rows older than this become failed for Retry |
| `ZIVO_TTS_*` / `DEEPINFRA_API_KEY` | see `docs/cloud_speech.md` | Cloud TTS provider and voices |

## Workspace UI (`web/audiobooks.js`, `web/audiobooks.css`)

A new **Audiobooks** workspace page is in the primary sidebar under Study, on `G` then `B`, in the command palette and at `?page=audiobooks`. It uses the shared Zivo Clarity Light/Dark tokens.

- **Create panel**: Upload file / Paste text / From Sources tabs; optional title; Read as written and Study edition mode cards; language and voice pickers from the speech packs; live listening estimate; inline validation and server errors.
- **Library**: responsive book cards with cover initials, mode and status badges, duration, chapter progress, progress bar while narrating and Listen/Open, Retry, two-step Delete actions.
- **Player**: back button, hero cover/title/meta, live progress note, large play/pause, -15s/+15s, seek slider, elapsed/duration, speed (0.75x to 2x via playback rate), sleep timer (5 to 60 minutes), chapter list with waiting/ready/selected states, chapter detail with transcript and study blocks (intro, key terms, recap, interactive quick check with Try again), download links for `.m4b` and `.zip`, and two-step delete. Playback auto-advances to the next ready chapter. Position and chapter index are saved through throttled PATCH calls on pause, chapter changes, time updates, pagehide and beforeunload.
- **Accessibility and layout**: keyboard focus rings, Space toggles playback when focus is not on a control, aria labels/status live regions, reduced-motion handling, and single-column layouts at 980 px and 620 px.

## Verification

- `test_audiobooks.py` (17 tests): cleanup, chapter detection and fallback chunking, segment bounds, study prompt delimiter neutralization, parser bounds and fallback, narration assembly in multiple languages, isolated Pi runner seam, upload/document/text sources, schema/export/merge round-trip, no-quota behavior (no usage metric, charge or limit gate), end-to-end build job with real ffmpeg MP3/JSON, Range audio and download routes, PATCH persistence, delete, mid-book failure + checkpoint retry preserving the ready chapter, study mode and fallback, missing-audio restore detection and tenant storage cleanup.
- `qa_audiobooks.js` (19 checks): headless Chrome QA for navigation, library and create flow with progressive chapter polling, real playback/skip/speed/sleep/pause position save, chapter transcript, Range streaming, M4B and ZIP downloads, study quick check, two-step delete, 390 px Dark library/player fit and zero console errors.
- `.github/workflows/ci-cd.yml` runs `qa_audiobooks.js` in the browser job and sets `ZIVO_AUDIOBOOK_DIR=/tmp/zivo_ci/audiobooks` for the test server.
- `qa_text_policy.py` passes with no em/en dashes.
