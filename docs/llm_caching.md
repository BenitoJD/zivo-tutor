# LLM prompt caching and token reuse

Zivo uses AMR Link DeepSeek V4.1 Flash Eco
(`deepseek-v4.1-flash-eco-1214`) for every LLM call. Caching has four layers:
provider-side prefix caching through Pi and direct HTTP adapters, an exact
catalog response cache on the shared work volume, an exact Postgres answer
cache, and canonical cache read/write token accounting across every LLM path.

## 1. Provider prompt cache

- `harness/agent/models.json` defines only `amr-link` with
  `compat.supportsStore: false`, `compat.promptCacheKeyMode: "enabled"` and
  `compat.supportsLongCacheRetention: true`. Pi's default for a custom
  OpenAI-compatible provider sends `"store": false`; AMR Link disables partial
  prefix cache reuse when that field is false, so `supportsStore: false` makes
  Pi omit it and keeps 24h prefix caching active on every role.
- `llm_models.provider_env("amr-link", key)` returns
  `{"AMR_LINK_API_KEY": key, "PI_CACHE_RETENTION": "long"}`. Both
  `tutor_harness.py` and `diagram_harness.py` inject this into every Pi child
  process, so Pi sends `prompt_cache_key` and `prompt_cache_retention: "24h"`
  on all requests.
- **Tutor conversations** use `tutor_harness.pi_session_id(sid)`
  (`tenant.pi_session_prefix() + sha256(sid)[:32]`). The static tutor system
  prompt lives in `harness/work/tutor/system.md` and dynamic learner context is
  appended to the tail user message, so the cached prefix stays byte-identical
  across turns.
- **Isolated role runs** use
  `llm_models.cache_session_id(role, provider, model, system_file)`, a stable
  tenant-scoped id hashed from schema, role, provider, model and system prompt
  filename (clamped to 64 characters for provider limits). Every isolated call
  still gets a fresh temporary session directory, so no transcript is shared.
- **System prompt files stay in sync**: every isolated role availability check
  rewrites its runtime prompt file from the code's static prompt when the bytes
  differ (`_sync_static_prompt` / `_ensure_prompt_file`). A stale prompt file
  on the shared work volume can no longer fragment the cached prefix after a
  deploy or across web and worker processes.
- **Shared catalog quality handbook**: `llm_policy.CATALOG_POLICY` is prepended
  byte-for-byte to every catalog role system prompt (MCQ authoring and review,
  verification, repair, passages, topic content and quiz packs). It is a large
  static policy block shared across roles and contains no dates, ids, topics or
  learner data, so AMR Link can read it from cache on every catalog call and
  share the leading prefix across roles.
- **Static-first and shared-context-first prompt layout**: prompt builders put
  every byte that repeats across calls before the per-call payload. Inside a
  role, shared topic and source context also comes before per-task content:
  passages put `TOPIC` and canonical `<EVIDENCE>` before `<QUESTION>`, repair
  puts `TOPIC`, evidence, current item and coverage points before the report
  note, verification puts canonical `<SOURCE>` before candidates and dynamic
  web evidence, and MCQ authoring puts universal contracts, topic study content
  and canonical `<SOURCE>` before profile/quota/coverage/avoid-list tails. This
  covers all catalog roles plus Notes studio, selection actions, study-chat
  follow-ups, oral-recall grading, hint prompts, number stories, audiobooks,
  Prep coach and blog planning and article writing. For example, two MCQ
  authoring prompts for the same topic share the universal contract, study
  lesson and source chunk, while two blog article prompts share the full
  writing-rule and JSON-schema prefix (about 5.9k characters).
- **Cache priming**: AMR Link records a prompt-cache checkpoint at the end of a
  request's complete 128-token blocks. A real task prompt appends a long
  dynamic payload after its shared static preamble, so the preamble alone never
  becomes a cache checkpoint. When `ZIVO_LLM_CACHE_PRIME=1`, catalog Pi roles
  (`mcq`, `mcq_repair`, `mcq_review`, `mcq_verify`, `catalog_content`,
  `mcq_passage`, `quiz_pack`) keep one direct HTTP static-prefix checkpoint per
  gate/process, so every real Pi call reads the shared static preamble from
  cache and writes only its dynamic tail. The older full-prompt per-call
  preflight (`max_tokens: 4` replaying the entire dynamic prompt before every
  call) is now opt-in through `ZIVO_LLM_CACHE_PREFLIGHT=1` because it duplicated
  the whole prompt token count on every generation; static-prefix priming gets
  the cache reuse without the duplicate request. Other isolated roles and direct
  AMR Link runs keep the background static-prefix primer from `llm_cache.py`
  (once per prompt version and `ZIVO_LLM_CACHE_PRIME_TTL_SEC`, default 43200 s).
  Production compose and K8s values set `ZIVO_LLM_CACHE_PRIME=1`.
- **Exact catalog response cache**: `ZIVO_LLM_RESPONSE_CACHE=1` (production)
  enables a shared file cache under `harness/work/llm_response_cache` for
  deterministic catalog roles (`mcq`, `mcq_repair`, `mcq_review`, `mcq_verify`,
  `mcq_passage`, `pyq_research`, `catalog_content`, `verify_verifier`). The key
  hashes tenant schema, role, provider, model, thinking level, system prompt
  content and the exact user prompt. Successful non-truncated replies are
  stored atomically with a TTL (`ZIVO_LLM_RESPONSE_CACHE_TTL_SEC`, default
  86400 s) and bounded entries (`ZIVO_LLM_RESPONSE_CACHE_MAX_ENTRIES`, default
  4000). A cache hit returns before provider availability checks, prefix
  priming and Pi, so multi-stage retries or worker restarts reuse completed
  writer, review, verification, passage and research turns without extra
  upstream tokens. Shared volume access is tenant-scoped; conversational roles
  such as tutor, writing, hints and reading never use this cache.
- **Direct HTTP adapters** (`llm_runtime.py` and `oral_recall.py`) send the
  static system prompt as a system message, `prompt_cache_key` and
  `prompt_cache_retention: "24h"` on AMR Link requests. Oral recall direct runs
  now send `RECALL_SYSTEM` as the system prompt instead of an empty string.
- **Diagram runs** use `cache_session_id("zivo_diagram_" + style, ...)` with
  `--no-session --session-id`, giving a stable cache identity across jobs for a
  tenant and style while keeping each run in memory.

## 2. Cache read and write token accounting

`llm_usage.py` is the single usage normalizer for the app. It accepts Pi raw
usage, OpenAI Chat Completions / OpenDesign Router responses (inclusive
`prompt_tokens`, `prompt_tokens_details.cached_tokens` or `cached_read_tokens`,
optional `cache_write_tokens`, DeepSeek `prompt_cache_hit_tokens` /
`prompt_cache_miss_tokens`, reasoning details), Anthropic/DeepSeek Messages
(exclusive `input_tokens`, `cache_read_input_tokens`,
`cache_creation_input_tokens`), OpenAI Responses (`input_tokens_details`) and
Gemini `usageMetadata`, plus Zivo's own compact summary shape.

Canonical buckets are mutually exclusive and additive:

```text
prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
cache_hit_rate = cache_read_tokens / prompt_tokens
```

- `cache_read_tokens` counts prompt tokens served from the provider cache.
- `cache_write_tokens` uses an explicit provider write count when reported.
  AMR Link / DeepSeek uses implicit prefix caching and returns no separate
  write counter, so uncached prompt tokens that populate the cache are recorded
  as `cache_write_tokens` instead of being hidden inside uncached input. This
  mirrors the additive cache-write model while preserving the same prompt total
  and hit rate.
- `uncached_tokens` remains `input_tokens + cache_write_tokens`.

Every LLM path feeds the same shape:

- Pi tutor and isolated role events (`tutor_harness.py`) and diagram JSON
  events (`diagram_harness.py`) aggregate through `summarize_pi_usage`, which
  delegates to `llm_usage.normalize_usage`.
- `llm_runtime.DirectHttpAdapter` normalizes provider usage, records it into
  the per-tenant/process role statistics and returns it as `RuntimeResult.cache`;
  `run_json_role` adds `_usage` and `_cache` to routed payloads.
- `mcq_jobs._usage_summary` normalizes raw Pi, nested provider and compact
  summary usage for catalog MCQ, review, verification and content tasks.
- `tutor_app._cache_from_pi` maps canonical summaries to `/api/chat` and
  `/api/diagram_job` `cache` payloads (`prompt_tokens`, `cached_tokens`,
  `uncached_tokens`, `cache_hit_rate`, `completion_tokens`, `reasoning_tokens`,
  `input_tokens`, `cache_read_tokens`, `cache_write_tokens`, `cost_usd`).
- `/api/cache_stats` and `/api/health` expose the per-tenant totals with
  `cache_read_tokens`, `cache_write_tokens`, `cache_hit_rate`, `total_tokens`
  and `cost_usd`, plus per-role splits (tutor, diagram, writing, hints, MCQ,
  catalog content, notes, recall and other isolated roles).
- Studio job results (diagram, notes, quiz packs, mnemonic weave, pregen hint)
  include `usage` and `cache` summaries.
- The key-failover gateway (`llm_gateway.py`) scans both relayed buffered JSON
  and streaming SSE responses for upstream usage without altering the bytes,
  and accumulates `prompt_tokens`, `input_tokens`, `cache_read_tokens`,
  `cache_write_tokens`, `output_tokens`, `reasoning_tokens`, `total_tokens`
  and `cache_hit_rate` under `GET /status` `stats`.

When `ZIVO_LLM_GATEWAY_URL` is set, the LLM key-failover gateway forwards
request bodies unchanged, including `prompt_cache_key` and
`prompt_cache_retention`, so provider-side caching works through the gateway.
Failover to a different upstream key may miss that account's cache until the
preferred key recovers; sticky key selection keeps traffic on the warm key.

Live verification through the real Pi tutor on 2026-12-31:

| Turn | Prompt tokens | Cached tokens | Cache hit | Wall time |
|---|---:|---:|---:|---:|
| 1 | 8,301 | 8,192 | 98.7% | 5.09 s |
| 2 follow-up | 9,457 | 8,832 | 93.4% | 4.06 s |

## 3. Exact answer cache

`ZIVO_ANSWER_CACHE=1` is set by the server entry point, `docker-compose.yml`
(app and worker-io) and K8s production values. It caches complete turn-1
answer payloads (including first-turn questions with attachments) for identical
normalized requests.

`tutor_app.answer_cache_key()` hashes:

- active provider and model
- tutor system prompt hash and current date
- normalized question text (case, spacing and trailing punctuation ignored)
- sorted attachment source SHA-256 hashes
- reasoning effort, persona and goal space
- learner profile fields and memory texts
- pending notes, review context, selection context, dictation vocabulary line
  and stable scalar profile prefs (volatile companion/learning timestamps are
  excluded so repeated questions keep hitting)
- extra context hash

The key is model-aware, so old answers from another provider or model cannot be
served after a switch. Cache eligibility is restricted to turn 1 without edit,
regenerate, selection or notes. Rows are tenant-schema scoped, bounded to 500
rows by LRU, and expire after 7 days by default
(`ZIVO_ANSWER_CACHE_TTL_SEC`, 60 s to 30 days). The single-flight map coalesces
identical concurrent requests; session deletion, delete-all-chats, delete-all
data and tenant cache cleanup clear answer cache rows. Selection-action results
use the same table with their own model-aware key in `selection_actions.py`;
flashcards bypass the cache.

Live verification in two independent chat sessions with the same normalized
first-turn question: the first call took 3.59 s and stored the answer; the
second returned in 0.5 s with `answer_cache.hit: true` and skipped Pi.

## 4. Other persisted outputs

Writing-review results, quiz hint rungs, diagram SVGs, chat turn idempotency
replays and MCQ batch checkpoints have their own durable stores; they are
separate from the answer cache and retain their existing invalidation rules.
Diagram cache keys include provider and model, so switching models never reuses
an SVG generated by a different model.

## Verification

- `test_llm_models.py`: AMR-only catalog, env/prefs migration, key aliases,
  child env, runtime direct paths, deployment configs.
- `test_llm_cache.py`: stable tenant-scoped cache ids, provider/model/prompt
  variation, AMR prompt-cache config (`supportsStore: false`), child
  `PI_CACHE_RETENTION`, isolated and diagram session reuse with fresh
  transcript dirs, role static-prefix extraction and background primer
  idempotency, exact catalog response-cache scoping, TTL expiry and Pi-skip
  reuse.
- `test_llm_usage.py`: canonical cache read/write normalization for Pi, AMR
  Link/OpenAI Chat Completions, explicit cache writes, Anthropic, Responses and
  Gemini shapes; direct adapter recording, returned cache fields and prefix
  priming; gateway SSE/JSON usage scanning and cache counters; static-first
  prompt prefixes and stale prompt-file sync.
- `test_llm_gateway.py`: buffered and streaming usage accounting through the
  gateway plus gateway-routed Pi models config preserving `supportsStore`.
- `test_history_db.py`: answer cache roundtrip, normalized repeat hits,
  follow-up reuse, single-flight coalescing and key differentiation.
- Live probes above through `/api/chat/async` with the real AMR Link key.
