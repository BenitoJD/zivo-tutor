# Zivo verification round: 2026-12-18

> **Historical snapshot (2026-12-18).** The stack changed on 2026-12-20/21: speech
> is cloud-only via DeepInfra (Whisper ASR + Xiaomi MiMo TTS, no local Parakeet/
> Kokoro models; `tcpp/`, `voices-small.npz` and `speech_timing.py` removed), Pi
> selects between Command Code and OpenCode Go plans, Google OAuth with an
> allowlist guards the hosted app at https://zivo.fyi, each account has a
> PostgreSQL tenant schema (owner on `public`, others on `u_<hash>`) with
> quotas/user cap. See [google_oauth.md](google_oauth.md),
> [llm_models.md](llm_models.md) and [cloud_speech.md](cloud_speech.md). Test
> counts and local-speech/loopback statements below describe the Dec 18 build.

One complete verification pass over roadmap items 3 to 15: static line-by-line review of the new Python modules, backend routes, PostgreSQL layer and frontend code, followed by button-by-button browser QA against the real test server and database. Every bug found below was fixed at its root cause and covered by a regression unit test or a new browser check.

## Verification totals

- **Unit tests**: 489 pass (25 new tests in `test_audit_regressions.py`).
- **Browser QA**: 37 suites pass on headless Chrome against `zivo_tutor_test`; the six new button-by-button suites contribute 65 checks (`qa_btn_sources` 13, `qa_btn_chat` 13, `qa_btn_history` 12, `qa_btn_practice` 8, `qa_btn_settings` 13, `qa_btn_shell` 6).
- **Existing suites**: all 31 remain green; intentional contract updates only in `qa_history.js` (wait for debounced message search), `qa_workspace_pages.js`, `qa_profile_memory.js`, `qa_export.js`, `qa_speechsync.js`, `qa_review.js` and `qa_roadmap.js` selectors for unique practice-block classes.

## Backend modules fixed

- **Math evaluator (`stem_calc.py`)**: `pow()` bypassed the exponent guard and could hang on `pow(2, 2**40)`; it now routes through `_safe_pow`. Huge `perm`/`comb` results are rejected or displayed safely without int-to-string overflow. Unicode minus (`−`) is normalized for calculations and numeric answers (also in `practice_blocks.py`).
- **Feed fetch (`feed_fetch.py`)**: malformed ports now raise `FeedError`, CGNAT and other non-global ranges are blocked (`is_global`), connections are pinned to the validated public IP (closing the DNS rebinding gap) while keeping Host/SNI, and read timeouts or connection resets while reading a response body return `{ok: False}` instead of raising into the route handler.
- **Study kit (`study_kit.py`)**: timezone-aware datetimes emit UTC with the `Z` designator, `TZID` parameters are captured by the ICS parser and converted with `zoneinfo`, all-day events get an exclusive next-day `DTEND` when the end is on the same day, and tabs or CR/LF in card text are folded so Anki TSV rows always keep their two columns.
- **Backup kit (`backup_kit.py`)**: tampered manifests with non-numeric sizes raise `BackupError`, empty archive paths are rejected before path resolution, Markdown export handles non-dict input, and the readable export now includes goal spaces, quiz packs, mock exams and study plan items (matching the Privacy Hub copy).
- **Remediation (`remediation.py`)**: the hint leak guard now blocks numeric/short option tokens, `B is the one`, `the answer is clearly B`, `option B`, and similar letter guidance, while allowing ordinary phrases such as `Select a number` or `Pick a side`. Hint text and options are checked separately for the option-letter article `a`.
- **Voice grammar (`voice_commands.py`)**: `turn off text only` now maps to `voice_on` instead of silencing voice.
- **Practice grading (`practice_blocks.py`)**: leading-dot decimals keep their units (`.5 m` converts correctly), and Unicode minus grades negative answers.
- **TTS cache (`tts_cache.py`)**: corrupted sidecar metadata returns a cache miss instead of raising, and `clear_cache()` removes cached audio when chats are deleted or data is replaced.
- **Progress CSV (`progress_report.py`)**: cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with a quote to prevent spreadsheet formula injection.
- **Quiz packs (`tutor_app.py`)**: `parse_pack` now receives `max_items=count` so Pi cannot return more items than requested.

## Backend routes and database fixed

- **Replace restore failed with goal-linked chats**: restore now inserts tables in foreign-key order (`goal_spaces` before `chat_sessions`, `documents` before `session_documents`, `quiz_packs` before `question_bank`, `question_bank` before `exam_items`, `lms_feeds` before `lms_events`), includes `app_settings` and `writing_reviews`, restores archived `pi_sessions/*.jsonl` files, and returns `restored_pi_sessions`.
- **Merge restore was partial and non-idempotent**: `_merge_restore_tables()` now merges every table in FK order with id remapping for chats, messages, review items, review attempts, session documents, packs, question bank, exams, plan items, LMS feeds and singleton settings. Repeating a merge inserts nothing new, restored packs are relinked to their bank items, serial sequences are advanced, and safety snapshots stay replace-only.
- **Delete all chats left library data behind**: `delete_all_sessions()` now also clears quiz packs, question bank items, exams, study plan items and LMS feeds (messages, review history and session documents cascade), while keeping documents, collections, profile, goals and writing reviews. `delete_all_data()` now also clears writing reviews, and replace/file restores plus chat deletions clear the TTS cache.
- **Retention never ran automatically**: `/api/health` now calls the throttled `apply_retention()`.
- **Cross-origin and rebinding protection**: API reads and all state-changing requests reject `Host` headers outside loopback and configured allowed hosts (`ZIVO_ALLOWED_HOSTS` plus `ZIVO_PUBLIC_URL`/`ZIVO_APP_URL` hosts, added for the hosted deployment); state-changing requests reject mismatched or `null` `Origin` and `Sec-Fetch-Site: cross-site` headers (browser same-origin requests and non-browser clients keep working). Public static pages still render canonical URLs safely for arbitrary Host headers.
- **`/api/chat` validation**: non-object bodies and wrong field types return 400 instead of 500, session ids are validated, and turn numbers are committed only after validation and rolled back when Pi fails, so rejected requests no longer consume turns.
- **Quiz hydration and hints**: `hints_revealed` tracks hints the learner actually revealed, `/api/quiz_hint` marks both cached and generated hints, and `/api/sessions/<id>` returns only revealed hints plus confidence for chat hydration. Cached but unseen hints stay hidden until `Get a hint`.
- **Review-room quick checks**: answering a quiz in the review room mirrors `quiz_answer` and `quiz_answered_at` onto the stored message so the digest no longer reports it as a loose end.
- **Session metadata**: `update_session_meta()` merges JSONB keys so pending-note writes cannot erase persona or other metadata.
- **Exam integrity**: active exam payloads no longer expose `is_correct` (it joins the answer key after submission), and invalid `bank_ids`, `session_id`, `items` or `topic` types raise 400 instead of database errors.
- **Document updates**: `PATCH /api/documents/<id>` validates every field before applying any edit, rejects empty text, and returns the fresh record including edited text.
- **Turn persistence**: shelf document links are checked before `session_documents` inserts so a document deleted mid-turn cannot abort saving the reply.
- **Question bank dedupe**: chat-derived bank fingerprints now use the same punctuation/case normalization as quiz packs, so the same question from a chat quick check and a generated quiz pack is stored once.

## Frontend and PWA fixed

- **Quiz hydration on reopen**: history hydrates saved confidence, revealed hints and the remediation ladder instead of showing a blank remedy; `lastQuizRuntime` is registered when a quick check is built so voice commands (`read quiz`, `option B`) work before answering.
- **Review room race**: late hint or follow-up responses are ignored once the learner has advanced to another item.
- **Listen overlap**: starting a new turn or normal reply speech pauses the Listen queue so two voices never play together.
- **Exam overlay hardening**: global shortcuts, command palette and programmatic navigation are blocked while an exam is open; the countdown no longer flickers on each interaction; answers are locked at 0:00; a failed auto-submit shows the error, disables answering and retries with a 3 second backoff; a server `expired`/`submitted` answer response is adopted into results immediately.
- **Progress report retry and print**: `Try again` after a failed window switch now actually refetches; Print opens the report without `noopener` (which always returned null), severs `window.opener`, and only warns when popups are genuinely blocked.
- **Stale errors and tab stealing**: Sources, question bank, plan, quiz packs and exam history show an error panel even when old rows are still visible; source search restores focus after errors; background quiz pack or plan generation no longer switches tabs if the learner moved away; double-clicking Practice this pack is guarded.
- **Sidebar message search loading**: the searching state is shown during the debounce window with race-safe request invalidation, so "No chats found" no longer flashes before hits arrive.
- **Teaching style menu focus**: rebuilding persona buttons when goal spaces finish loading no longer drops keyboard focus out of the menu.
- **Style and data races**: a late document text save cannot overwrite a different document's preview; clearing or closing the preview invalidates in-flight saves.
- **Workspace UI polish**: fixed duplicate practice-block ids (unique classes per card), registered `?page=` deep links used by the PWA manifest shortcuts, added the missing OCR Review chip styling, made render-time math apply to hints and review options, unescaped literal `\$` in math text, and removed stale Regenerate buttons from earlier live replies.
- **Service worker v3**: navigation responses are cached as the shell only for `/`; `/offline.html` is never cached into the runtime shell or overwritten, navigating to `/offline.html` offline serves the cached offline page itself, Range requests bypass the asset cache, and only status 200 responses are cached. Cache Storage is cleaned to the current version on activation.

## New regression coverage

- `test_audit_regressions.py`: 25 tests covering pow DoS, combinatorics limits, Unicode minus, leading-dot units, hint leak patterns, voice grammar, ICS UTC `Z`/`TZID`/all-day end/TSV tabs, feed ports/CGNAT/stalled bodies, backup tamper/empty paths/Markdown sections, corrupted TTS sidecars, CSV injection, replace restore with goal-linked chats and Pi sessions, idempotent merge with remapping and sequence continuity, question bank dedupe, delete-all-chats scope, review-answer mirroring, metadata merge, exam answer hiding/validation, and revealed-hint hydration.
- `qa_btn_sources.js`, `qa_btn_chat.js`, `qa_btn_history.js`, `qa_btn_practice.js`, `qa_btn_settings.js`, `qa_btn_shell.js`: button-by-button coverage of every new control, including real-backend practice grading, quiz remediation, TTS cache and Listen queue, merge/replace/file restore dialogs, typed confirmations, corrupt archives, retention pruning, offline shell behavior, keyboard focus, XSS probes and 390/320 px layouts.

## QA environment notes

Voice suites need Chrome launched with fake media flags and `--no-sandbox` on macOS for the fake WAV capture file to load:

```
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --no-sandbox \
  --remote-debugging-port=9222 --user-data-dir=/tmp/zivo-cdp-profile --window-size=1440,900 \
  --autoplay-policy=no-user-gesture-required \
  --use-fake-ui-for-media-stream --use-fake-device-for-media-stream \
  --use-file-for-fake-audio-capture=/Users/benito/Desktop/zivo-tutor/sample_answer.wav about:blank
```

Omit `--disable-gpu` when running the orb pixel checks (`qa_flat.js`, `qa_themes.js`, `qa_orb_lens.js`); keep it off for WebGL rendering in headless Chrome on this Mac.
