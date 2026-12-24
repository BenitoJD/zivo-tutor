# LLM prompt caching and token reuse (2026-12-24)

Zivo uses provider-side prefix caching for LLM tokens and a separate exact answer cache for repeated attachment questions. The goal is to bill reusable prompt tokens at the cache-read rate while preserving per-tenant isolation and fresh conversations.

## Layers

### 1. Static prompt prefix

- `tutor_app.py` writes the fixed tutor policy once at startup into `harness/work/tutor/system.md`; Pi loads it with `--system-prompt`.
- Isolated role prompts (writing coach, hints, quiz packs, MCQ studio, reading coach, oral recall, selection coach, notes studio, diagrams studio) live in fixed files under `harness/work/tutor/` and are passed with `--system-prompt`.
- Diagram jobs use the fixed diagram skill and artist prompt in the fixed `harness/work/current` workspace.
- Per-turn learner context (current time, profile, saved memories, goal space, vocabulary) is appended to the tail user message instead of the system prompt, so the cached prefix stays byte-identical across turns.
- Reasoning effort is sent as a request parameter and does not rewrite the system prompt.

### 2. Cache and session identity

| Run type | Identity | Why |
|---|---|---|
| Tutor conversation | `tutor_harness.pi_session_id(sid)` (`tenant.pi_session_prefix() + sha256(sid)[:32]`) | Stable per conversation and tenant; also names the persisted Pi session file |
| Isolated role run | `llm_models.cache_session_id(role, provider, model, system_file)` | Stable across calls sharing the same static prompt so provider affinity and prompt-cache keys are reused |
| Diagram run | `llm_models.cache_session_id("zivo_diagram_" + style, ...)` with `--no-session --session-id <id>` | Same cache scope across diagram jobs for a tenant and style while every run uses an in-memory Pi session |

`cache_session_id` hashes the current tenant schema, role label, provider, model and system prompt filename into `role_<24 hex>`. It never reads or resumes a transcript. Each isolated role call still creates a fresh temporary session directory and removes it afterwards, so two runs sharing a cache id cannot see each other's messages. Tenant schemas produce different ids, and clean versus cartoon diagram runs use different ids.

Command Code receives:

- `CommandCode-Session-Id: $ZIVO_CMD_SESSION_ID` from `harness/agent/models.json`;
- session affinity headers from Pi (`session_id`, `x-client-request-id`, `x-session-affinity`) because `compat.sendSessionAffinityHeaders` is true;
- `prompt_cache_key` because `compat.promptCacheKeyMode` is `"enabled"`;
- `prompt_cache_retention: "24h"` because `compat.supportsLongCacheRetention` is true and `PI_CACHE_RETENTION=long` is injected for Command Code only.

OpenCode Go keeps Pi's built-in `x-opencode-session` header and its existing provider defaults.

### 3. Persistent transcript and warm pool

- Tutor turns append to one Pi session per conversation; Zivo never rewrites or reorders old transcript entries.
- The warm Pi pool keeps one idle process per active conversation and validates provider and model before reuse.
- Context-overflow retries rebuild a shorter context once, which changes the prefix by design; after that retry the new prefix is cached normally.

### 4. Exact answer cache

`ZIVO_ANSWER_CACHE=1` (enabled by the server entry point) caches complete answer payloads for identical questions over the same attached sources. Its key includes normalized question, source SHA-256 hashes, reasoning effort, persona, goal space, learner profile, memories and extra context. Plain chat turns without attachments are not stored there because their answer depends on the live conversation history.

## Command Code API probe (2026-12-24)

Direct requests against `https://api.commandcode.ai/provider/v1/chat/completions` with `deepseek/deepseek-v4.1-flash` verified:

- `prompt_cache_key` and `prompt_cache_retention: "24h"` are accepted with HTTP 200.
- Response usage reports `prompt_tokens_details.cached_tokens`, which Pi maps to `cacheRead`.
- An 843-token prefix returned 512 cached tokens on repeat; a 1,482-token prefix returned 1,280 cached tokens (86.4% hit), including under a different session id.
- Session affinity headers keep repeated requests on a cache-warm path.

Live Pi two-turn probe through `tutor_harness.run_tutor_turn` with the real Command Code provider:

| Turn | Prompt tokens | Cached tokens | Cache hit | Cost |
|---|---:|---:|---:|---:|
| 1 cold | 7,315 | 0 | 0.0% | $0.00111045 |
| 2 follow-up | 7,356 | 7,168 | 97.5% | $0.00005285 |

## Visibility

- `/api/chat` returns `cache: {prompt_tokens, cached_tokens, uncached_tokens, cache_hit_rate, completion_tokens, reasoning_tokens, cost_usd}` per turn and logs `[cache] prompt=... cached=...` plus `[pi] tutor ... cacheRead=...`.
- `/api/cache_stats` and `/api/health` expose process-wide and per-role `pi_cache` totals (`tutor`, `diagram`, `writing`, `hints`, `quiz_pack`, `mcq`, `reading`, `recall`, `selection`, `notes`, `diagrams`).
- Pi stores cache usage in each session file and excludes cache-read tokens from uncached input in cost accounting.

## Verification

- `test_llm_cache.py` **5/5**: stable tenant-scoped cache ids, tenant/role/provider/model/prompt variation, `prompt_cache_key` and long-retention config, repeated isolated role calls reusing one session id with separate temporary dirs, diagram `--no-session --session-id` reuse and style separation.
- `test_llm_models.py`, `test_tutor_harness.py`, `test_cartoon_diagrams.py`, `test_oral_recall_pi.py`: **55 tests OK** after the caching change.
- Live Pi probe above: 97.5% cache hit on turn 2, about 21x lower cost than the cold turn.
