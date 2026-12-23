# Zivo production-readiness verification: 2026-12-20

> **Superseded 2026-12-21.** This document is a historical snapshot of the
> 2026-12-20 readiness pass, made before Zivo changed from a local macOS
> prototype to the hosted deployment at https://zivo.fyi. The current architecture
> is: cloud-only speech through DeepInfra (Whisper ASR + Xiaomi MiMo TTS),
> Pi-backed LLM selection between the Command Code plan and OpenCode Go
> (`llm_models.py`), Google OAuth sign-in with per-account PostgreSQL tenant schemas
> and daily quotas (public sign-ups can be opened with `ZIVO_ALLOW_ANY_GOOGLE=1`) (`tenant.py`, `history_db.py`, `google_auth.py`;
> owner account on `public`, other accounts on `u_<hash>`), daily quotas and an
> optional user cap, and per-tenant backup folders. Local Parakeet/Kokoro models,
> `tcpp/`, `voices-small.npz` and `speech_timing.py` were removed. For current
> architecture see [google_oauth.md](google_oauth.md), [llm_models.md](llm_models.md),
> [cloud_speech.md](cloud_speech.md) and the repository README.
>
> Current verification (2026-12-21): 598 unit tests including the new `GET /api/account/usage`
> coverage and the nine-page public-site checks, together with
> `test_cloud_speech.py`, `test_llm_models.py`, `test_google_auth.py` and
> `test_tenant_isolation.py`; PATCH/DELETE routes now require auth and activate the
> tenant schema, and LLM selection, TTS/diagram caches, quotas and calendar tokens
> are per-tenant. References below to local speech models, Parakeet/Kokoro scoring,
> `transcribe_cpp`, local-model doctor checks or a trusted single local user
> describe the Dec 20 build and are superseded by the hosted/cloud architecture.

One complete first-principles E2E pass over the Dec 19 wave (learning wellbeing, language,
voice lab, automation) and the earlier roadmap: six parallel read-only audits (backend API,
PostgreSQL layer, frontend, pure modules, Pi harness, ops/MCP/site), a full unit run, direct
API flow checks, and all browser QA suites against the real test database.

## Fixed in this pass

### Critical / High

- **`/i18n.js` was never served (404)** while `index.html` loaded it and the service worker
  precached it; the interface-language switch was dead in the browser. Added the static route;
  added locale-bundle race protection in `i18n.js`; mapped `status.idle` to `status.ready`;
  synced target language/level/voice controls when the profile arrives.
- **Backup/export/restore omitted and wiped all schema-v14 tables** (vocabulary, recaps,
  dictation vocab, focus sessions, daily tasks/state, weekly reviews, webhook endpoints).
  Added them to export/serial tables, FK-safe restore order, full merge remapping/dedupe,
  markdown/summary output, pre-restore snapshots, and a review-item backfill for old backups.
- **`save_vocabulary` silently rolled back** on a bad source session/message while returning
  HTTP 200; now validates the source, uses a SAVEPOINT for the review push, and reports errors.
- **Privacy leaks on delete/prune**: cached answers, session recaps and vocabulary source links
  now clear with deleted/pruned chats (including retention), and active retention moved out of
  `GET /api/health` into the background watcher so health probes are read-only.
- **Schema initialization** now uses a PostgreSQL advisory lock plus a `schema_state` version
  row, so normal process startup skips DDL and cannot deadlock with restore/delete operations.
- **Webhooks were SSRF/redirect-open and could POST Zivo's own `/api/*` routes**: validated
  targets (public/global or loopback only; loopback `/api/*` and `/calendar.ics` blocked),
  connection pinned to the validated IP, redirects rejected, strict boolean `enabled`,
  400 on invalid webhook ids. (`event_hub` no longer accepts `file://` or bad timeouts.)
- **SQL Playground DoS**: length/attach/expression/compound limits, blocked large-allocation
  functions (`printf`, `randomblob`, `zeroblob`, `hex`, `format`, …), result-size cap,
  non-finite guard; read-only `WITH RECURSIVE` CTEs now work.
- **Non-finite JSON numbers** (`NaN`/`Infinity`/huge exponents) are rejected at parse time and
  responses serialize with `allow_nan=False` (500 instead of invalid JSON); reading coach,
  recap and voice-quiz handlers validate bounds/types and no longer leak mislabeled 503s.
- **Security headers** added to every response path (API, HTML, static assets, redirects,
  downloads): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy: microphone=(self), camera=(), geolocation=()`.
- **Edit-and-reask destroyed learning history**: `replace_edited_turn` now updates the
  assistant row in place like Regenerate, preserving message ids, review item keys, schedules,
  and attempts; stale unattempted items are pruned via expected-key calculation (also fixed the
  same stale-key bug in Regenerate).
- **Vocabulary/review-room schedules diverged** and overwrote each other; grading either side
  now reads the fresher state and updates both atomically. Weekly review updates keep existing
  `plan_summary`/`missed_items` when omitted; focus starts are serialized; generated plan
  blocks use timezone-correct UTC conversion; profile/memory writes lock; per-language
  vocabulary uniqueness and filtered totals fixed.
- **Static security/API fixes**: event cursor pagination no longer skips events; LMS feed add
  returns 400/503 correctly and validates URLs; hook test validates ids; voice quiz
  `message_id` works without `session_id` and validates ids; `/api/tts`, `/api/tts` GET and
  voice-quiz audio honour the saved Spoken voice language preference.
- **Bundled voice voices in the Language card** now actually used for replay/Listen/acks/quiz.
- **Pi harness**: sticky `last_error` cleared after a successful retry; web-research source
  numbering resets per turn and renumbers in one collision-free pass.
- **Site/build validation**: `build_site.py` and `ZIVO_PUBLIC_URL`/`ZIVO_APP_URL` reject unsafe
  URLs. Historical local diagnostics were removed. The site is
  hosted-only and its checks are listed in the repository README.
- **Service worker v6**: `/offline.html` is network-first so Try again recovers; stale cache
  entries refresh in the background (respecting `no-store`); runtime trimming never evicts the
  cached `/` shell; the offline page no longer advertises impossible remote access.
- **Frontend bugs**: recorder pending/navigation teardown, voice-quiz audio stops on close and
  stale responses cannot mutate a newer quiz, duplicate wrong-answer explanation removed,
  weekly goal switching races guarded, history click races guarded, Progress extras render for
  new accounts and insights errors, speaking refresh errors shown, library/study-mix includes
  cloze/short-answer/worked blocks, short-answer restores the raw learner text, long option
  labels wrap at 390/280 px, transliteration uses the selected text.
- **Pure modules**: relative tolerance now divides by expected value; answer units tolerate
  trailing punctuation; string accepted-answers are not iterated character-wise; numeric
  option text beats ordinal letter mapping; backslash corrections are literal; ICS all-day
  dates keep local date and parsed lowercase components/escapes; Anki fields strip control
  separators; malformed study markers are stripped; cloze nested braces rejected; CSS URL
  scanner is linear; CSV dataset profiles stay finite and report truncation; lossless CSV/JSON
  keeps whitespace; speakable fixes superscripts and currency pairs; CSV reports neutralize
  leading whitespace; easier math/notes/backup markdown escaping and archive verification-before-replace,
  single-read restore, tar member cap; feed fetch option coercion never raises; web research
  keeps query-distinct URLs and exact host/param rules.
- **QA hygiene**: six suites that defaulted to the live `zivo_tutor` database now default to
  `zivo_tutor_test`; expectation updates for the new Save-word pill, 9 Settings cards, and SW
  v6; manual probe scripts moved to `probes/` so `unittest discover` has no import errors.

## Verification snapshot

- **Unit tests**: full suite green at the time (550 tests including new `test_production_readiness.py`);
  the suite is now 560+ tests with the cloud speech, LLM selection, Google OAuth and tenant
  isolation suites added on 2026-12-20/21.
- **Browser QA**: `qa_habits_language.js` **32/32** (new Dec 19 wave end-to-end, including reading
  scoring - then Parakeet, now DeepInfra Whisper - and voice memo recap, real Postgres state, i18n, 390px and flat Dark/Light);
  updated `qa_btn_settings.js` 13/13, `qa_btn_shell.js` 6/6, `qa_export.js` 16/16 and the
  remaining suite pass recorded in the session log (`/tmp/zivo_habits_qa` screenshots).
- **API smoke**: malicious inputs/validation, 404/403/400 contracts, new endpoint flows,
  SQL guards, webhook SSRF rejection, TTS, backups and cleanup checked against an ephemeral
  database and the test server.

## Known residual risks (not fully fixed in this pass)

1. **Diagram illustrator prompt injection**: the illustrator Pi still needs shell access for
   its SVG checker and receives the provider key in its environment. Uploaded/web text can
   reach its request; a real OS sandbox (no home directory reads/network, key held behind a
   proxy) is required before exposing Zivo to untrusted users. Zivo is now hosted at
   zivo.fyi with per-account PostgreSQL schemas and human Google sign-in; the
   hosted app keeps this shell-capable illustrator disabled for non-owner tenants
   until it is OS-sandboxed, but a sandbox is still required before enabling it
   for untrusted accounts.
2. **Uploads**: raw uploads stream to disk but extraction still reads the file into memory
   (1 GB cap); the legacy JSON cap is still ~1 GB raw and concurrent uploads are not limited.
3. **Pi lifecycle/concurrency**: concurrent `/api/chat` on one session can duplicate turns;
   cache hits skip writing the Pi session transcript; bulk delete/everything does not cancel
   in-flight turns or evict every warm worker; isolated Pi runs (writing, quiz packs, hints)
   and diagram jobs lack hard deadlines; residue cleanup can touch active temp files.
4. **Frontend**: focus/voice-quiz overlays still lack full Tab focus traps/inert background;
   failed sends can lose composer attachments/typed text; interface translation covers
   navigation/topbar/composer/status and language inputs only (generated workspace pages remain
   English); Speaking-lab recorder cleanup is partial.
5. **MCP**: upload/export paths remain unrestricted unless `ZIVO_MCP_ALLOWED_ROOTS` is set;
   events/SQL playground remain API/MCP-only (no dedicated web panel).
6. **Ops**: no CI workflow; tracked historical probe artifacts/logs remain in git history;
   local `.venv/bin/pip` shebang points at an older path (use `.venv/bin/python -m pip`);
   HTTP `HEAD`/`OPTIONS` return 501; many source files from the Dec 19 wave are still untracked
   in git (commit them before shipping). Added since this snapshot: PATCH/DELETE
   routes were brought under auth + tenant activation, and per-tenant caches/
   calendar tokens were added.
