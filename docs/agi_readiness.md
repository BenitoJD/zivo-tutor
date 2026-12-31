# Zivo AGI-Readiness Architecture and Operating Guide

Zivo separates durable human understanding from interchangeable AI generation across four layers:

## 1. Multi-Domain "Check the AI" Verification (`verification_core/`)

Unified verdict-first -> localize -> causal-reason -> repair contract (`zivo.verify`) with deterministic non-LLM oracles and spoiler-safe projection:

| Domain | Unit | Curated Deck | Deterministic Oracle |
|---|---|---:|---|
| `code` | option | 31 Code Sense cards (12 sound / 19 buggy, Python/JS/SQL) | `curated` (vetted option key; no code execution) |
| `claim_citation` | claim | 4 (2 flawed / 2 sound) | `citation_match` (quote & numeric grounding) |
| `math_derivation` | step | 4 (2 flawed / 2 sound) | `sympy` (step-to-step symbolic equivalence) |
| `chart_data` | claim | 4 (2 flawed / 2 sound) | `numeric_recompute` (`sum`, `mean`, `delta`, `pct_change`, `pct_vs_pp`) |
| `contract_policy` | clause | 4 (2 flawed / 2 sound) | `clause_lint` (deadline contradictions & uncapped indemnity) |
| `agent_output` | step | 4 (2 flawed / 2 sound) | `dag_validator` (tool allowlist, required args, scopes, topological order) |

Endpoints:
- `GET /api/learning/verify_schema`
- `GET /api/learning/verify_deck?domain=&difficulty=&verdict=&drill=&count=&lang=` (spoiler-safe projection; `domain=code&drill=1` returns a balanced Code Sense session plus bounded learner progress)
- `POST /api/learning/verify_check` (grades option cards by curated fingerprint against server-side attempt state, returns only the chosen option's feedback before unlock and never mints a signed proof for option cards; other cards keep the deterministic oracle and signed-proof minting and reject a client-supplied completed `prev_state`; `action=report` flags option cards)
- `POST /api/learning/verify_audit` (zero-LLM deterministic parser + oracle audit for pasted AI outputs across all 6 domains)
- `GET /api/voice/capabilities` (ASR, TTS, and realtime S2S readiness)
- Web UI: `web/features/agi_verify.js` + `web/features/agi_verify.css` (`Alt+V`, or Tools > **Code Sense (5 min)** in the simple study chatbot shell; 2 tabs: **Check** with a **Code Sense** / **Paste text** mode switch plus domain chips, and **Proofs**; no duplicate sidebar launchers). Code Sense is the default Check experience: 5 curated option cards, targeted retry feedback, hint/report, session summary and in-session missed review. The deeper in-chat verdict/mark/reason/fix card remains in `web/features/learning_verify.js`.

Code verification security/concurrency fixes:
- `feature_practice.py` projects `codereview` blocks through `code_verify.project_block()`.
- `code_verify.py` scans for secrets in both `pending.kind == 'paste'` and `review_pasted_code()`, preserves real Stage 1 verifier confidence, and routes verification calls through `llm_runtime.py` when `ZIVO_VERIFY_VERIFIER_MODEL` is set.
- `tutor_harness.py` bounds learning-coach concurrency via `ZIVO_LEARNING_COACH_CONCURRENCY` (default `3`, max `8`).
- `ledger_db.py` supports `action='fix'` replay, skips `reported` blocks when seeding, excludes `origin='known'` and `self_report` from calibration, and reports `brier_score` and `ece`.

## 2. Verifiable Proof of Human Understanding (Schema v29)

- **Attempt provenance & hash chain:** `review_attempts` carries `origin`, `challenge_id`, `grader_type`, `grader_version`, `rubric_hash`, `evidence_hash`, `server_latency_ms`, `prev_hash`, `attempt_hash`. Live writes in `history_db.record_quiz_answer`, `history_db.record_flashcard_grade`, `history_db.review_quiz_answer`, `ledger_db.attempt`, and `ledger_db.say_back_attempt` chain hashes and update `review_items.fsrs_stability`.
- **Post-answer confidence audit:** `history_db.set_quiz_confidence` records immutable rows in `attempt_annotations`.
- **Ed25519 JWS signing (`proof_crypto.py`):** RFC 8037 `EdDSA` JWS envelopes, canonical SHA-256 digests, PII redaction, and FSRS-4.5 retrievability decay (`fresh` / `needs_refresh` / `stale`).
- **Signed proofs (`proof_service.py`):** durable `understanding_proofs` rows auto-minted from solved non-option `verify_check` cards (Code Sense option cards never mint a proof from one tap), non-fallback server-rubric `teachback` (>=70), non-fallback completed `viva` (>=70), and `pi`-graded `say_back` (>=75 without `percent_mismatch`). Unverified self-awards in legacy `prefs.learning.proofs` are tagged `verified: false, trust_tier: "self_report"`.
- **Public verification endpoints (`feature_sharing.py`):**
  - `GET /.well-known/jwks.json` (auth-exempt)
  - `GET /verify/<token>` (HTML or JSON via `?format=json` / `Accept: application/json`, live revocation check against `public.share_registry`, audit log in `public.verification_audit`, DB-backed limiter via `public.rate_limits`)
  - `GET /api/proofs`, `GET /api/proofs/chain`, `POST /api/proofs/challenge`, `POST /api/proofs/<id>/share` (uses reserved `share_links.kind = 'explain_back'`, enforces minor parental-consent gate via `public.auth_users.is_minor` / `parental_consent_at`).

## 3. Model-Agnostic Runtime & Speech Seams

- **`llm_runtime.py`:** `ModelSpec`, `RuntimeRequest`, `RuntimeResult`, `CircuitBreaker`, `DirectHttpAdapter` (OpenAI-compatible HTTP/JSON), `PiCliAdapter`, and `ModelRouter` with per-role fallback chains.
- **`speech_adapters.py`:** `AsrAdapter`, `TtsAdapter`, and bidirectional `RealtimeVoiceAdapter` contracts wrapping `cloud_speech.py` (`DEFAULT_SPEECH_ROUTER`).
- **`tts_cache.py`:** `cache_key()` now includes TTS model and `ZIVO_TTS_INSTRUCT` hash.

## 4. MCP v2 (`zivo_mcp.py` & `api_tokens.py`)

54 tools, 13 static resources (+1 template `zivo://sessions/{session_id}`), and 7 prompts exposing Learning Ledger insights (Brier/ECE/leeches/forecast), typed attempts, all 6 verification domains (including `zivo_verify_check` and zero-LLM `zivo_verify_audit`), Knowledge Spine, signed proofs, core pedagogy moves, oral recall, say-back, exam misses, challenges, and attempt-chain verification. Third parties can verify proofs using `proof_crypto.verify_jws_with_jwks()` against `GET /.well-known/jwks.json`.

## Production Environment Variables

| Variable | Purpose | Default |
|---|---|---|
| `ZIVO_PROOF_ED25519_PEM` | Persistent PEM-encoded Ed25519 private key for signing proofs | shared Postgres key (`public.proof_signing_keys`) across web/worker pods; ephemeral only if DB unavailable |
| `ZIVO_PROOF_KEY_FILE` | Alternative path to PEM-encoded Ed25519 private key | unset |
| `ZIVO_VERIFY_VERIFIER_MODEL` | Independent verifier model to break author/verifier circularity | unset (uses Pi) |
| `ZIVO_VERIFY_VERIFIER_PROVIDER` | Provider name (`openai`, `openrouter`, `deepinfra`, `gemini`, `ollama`) | `openai` |
| `ZIVO_VERIFY_VERIFIER_BASE_URL` | Optional custom OpenAI-compatible base URL | provider default |
| `ZIVO_VERIFY_VERIFIER_KEY_ENV` | Env var name holding the verifier API key | provider default |
| `ZIVO_VERIFY_CALL_TIMEOUT` | Per-call verification timeout seconds (`0` disables) | `120` |
| `ZIVO_VERIFY_GEN_BUDGET` | Total wall-clock budget seconds for one live author+verify turn | `120` |
| `ZIVO_LEARNING_COACH_CONCURRENCY` | Max concurrent isolated learning-coach subprocesses | `3` |

## 5. Daily-Loop Simplification (Completed)

- **Chat action surface trimmed to 20:** `feature_learning_chat._ACTIONS` exposes only `CORE_ACTIONS` by default; the other 52 experimental actions are opt-in behind `ZIVO_EXTENDED_LEARNING_ACTIONS=1` (HTTP 403 otherwise). Duplicate quiz/planner/classroom/visual clusters are off the default surface.
- **Server-derived visual answers:** `_act_visual_answer` ignores the client `correct` flag and grades from the server-stored lesson visual (`predict`, `whatif`, `scrub`, `lab` order) before minting a server-graded proof.
- **One production job runtime (ETA):** all Zivo background work submits through `job_service` as native ETA executions/DAGs (`zivo.<kind>:<suffix>`) executed only by `worker-io`, `worker-cpu`, and `scheduler`. There is no legacy tenant `jobs`/`job_queue` ledger or in-process job runner.
- **Voice seam unified:** `speech_adapters.DEFAULT_SPEECH_ROUTER` exposes ASR/TTS/realtime capabilities over `cloud_speech`; `tts_cache.cache_key` includes model and instruct.
- **Simple study chatbot shell (2026-12-30):** the learner surface is now one calm chat: sidebar shows only New chat, a compact Review row with due badge, Tools and Settings plus search/history; topbar has the title and a switch-style opt-in Speak replies control; the animated hero orb is back above the welcome headline; sidebar Review/Tools/Settings rows show the old illustrated thumbnails and welcome suggestions show their old artwork in illustrated cards; composer has upload/`+`, input, mic dictation that streams partial text in real time through client-side TinyASR (`startLive`, with on-device blob fallback) and Send (clicking Send/Enter while speaking finalizes and sends once, resetting the mic); streaming replies render Markdown/Math live with bold as it arrives, tapping Diagram draws the visual explanation inline inside that chat row (pending sketch, sanitized SVG, Try again on failure) without leaving chat, and Listen reads replies aloud in fast sentence chunks with a synchronized word highlight (server word timing or weighted audio-time fallback). Replies render the full explanation first with hidden legacy lesson/practice/follow-up rows, followed by **Make it stick** (Quick check, Flashcards, Diagram, Notes, Listen, More) and **What next?** (3 endless next questions). Review opens a centered focused modal with calm cards/progress/feedback, and Settings is a single-column card workspace with a sticky section nav and synced Speak replies switch. Daily loop, mobile strip, starter modal, banners, path bar and duplicate launchers are hidden; `ZivoAgiVerify` keeps the verification overlay reachable via Alt+V and Tools > Quick access. Tools remain in the Tools gallery area with all capabilities intact. Details: [simple_study_chat.md](simple_study_chat.md).
- **Hard verification timeout:** `ZIVO_VERIFY_CALL_TIMEOUT` defaults to **120 s** (0 disables) and is passed to Pi learning-coach verifier calls and direct-HTTP router calls. `ZIVO_VERIFY_GEN_BUDGET` (default **120 s**) bounds a whole live author+verify turn, caps each remaining call to the time left and falls back to the curated deck instead of retrying for minutes.
- **Deadlock-safe code-review attempts:** `ledger_db.attempt` locks the source message row before the review item for code-review attempts, matching `save_code_review -> seed` lock order and preventing messages/review_items inversion deadlocks.
