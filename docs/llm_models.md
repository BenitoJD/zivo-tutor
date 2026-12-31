# LLM provider and model

Every LLM call in Zivo uses the Open Design / AMR Link DeepSeek V4.1 Flash Eco
model:

| Provider | Base URL | Model | Credentials |
|---|---|---|---|
| `amr-link` | `https://amr-link.open-design.ai/v1` | `deepseek-v4.1-flash-eco-1214` | `AMR_LINK_API_KEY` (aliases `AMR_API_KEY`, `ZIVO_AMR_API_KEY`) |

`llm_models.CATALOG` contains only this entry. Legacy `command-code` and
`opencode-go` values in environment variables or saved `learner_profile.prefs`
are ignored or migrated to AMR Link, and `/api/llm/select` rejects them. The
active selection is exposed through `GET /api/llm/options`,
`POST /api/llm/select`, and `GET /api/health`.

## Pi wiring

[`harness/agent/models.json`](../harness/agent/models.json) defines only the
`amr-link` provider:

- `baseUrl`: `https://amr-link.open-design.ai/v1`
- `api`: `openai-completions`
- `apiKey`: `$AMR_LINK_API_KEY` (injected into the Pi child env from the
  selected key)
- model `deepseek-v4.1-flash-eco-1214`: reasoning enabled, 1M context, 16K
  output, OpenAI-style reasoning effort with `off`/`minimal` mapped to
  `reasoning_effort: "none"` (the gateway rejects `"off"`), and `medium` /
  `high` / `xhigh` / `max` mapped to `medium` / `high` / `high` / `high`
- `compat.promptCacheKeyMode: "enabled"` and
  `compat.supportsLongCacheRetention: true`; every Pi child receives
  `PI_CACHE_RETENTION=long`, so caching requests send `prompt_cache_key` and
  `prompt_cache_retention: "24h"` on streaming and non-streaming turns
- `llm_models.cache_session_id()` assigns stable tenant-scoped ids per isolated
  role (writing, hints, quiz packs, MCQ, reading, recall, selection, study,
  notes, diagrams, mnemonic, coach roles) and per diagram style/tenant; tutor
  chats keep their per-conversation `zivo_<hash>` id. Isolated calls still use
  fresh temporary sessions, and diagram calls use `--no-session --session-id`.

`tutor_harness.py` and `diagram_harness.py` resolve
`llm_models.active_selection()` on every call and pass `--provider amr-link`,
`--model deepseek-v4.1-flash-eco-1214`, `AMR_LINK_API_KEY`, and
`PI_CACHE_RETENTION=long`. The warm Pi pool validates provider/model before
reusing a process and evicts it when selection changes.

`llm_runtime.py` direct verifier paths and `oral_recall.py` direct recall paths
also force the active AMR Link selection, use the AMR Link base URL/key
aliases, and attach `prompt_cache_key` plus `prompt_cache_retention: "24h"` to
their HTTP requests.

## Configuration

`llm_models.load_env_file()` reads `~/.config/zivo/llm.env` (or
`ZIVO_LLM_ENV_FILE`) at import when present, without overriding variables
already set in the process environment.

```bash
# Local operator file (~/.config/zivo/llm.env, mode 600)
AMR_LINK_API_KEY=your-amr-link-key
ZIVO_LLM_PROVIDER=amr-link
ZIVO_LLM_MODEL=deepseek-v4.1-flash-eco-1214
```

The VPS release workflow reads `AMR_LINK_API_KEY` from the GitHub Actions
`AMR_LINK_API_KEY` secret, purges legacy provider keys and verifier/recall
overrides from `/opt/zivo/.env`, writes the AMR Link keys (mode 600) without
logging the secret, and verifies inside every production container that the
active selection is `amr-link` / `deepseek-v4.1-flash-eco-1214` and that prompt
caching plus answer-cache flags are wired. `docker-compose.yml` and the K8s
production values/secret example also select AMR Link.

## API

- `GET /api/llm/options` returns `{ok, active, options:[...]}` with one
  AMR Link option.
- `POST /api/llm/select` accepts `{provider, model}` or `{id}`; only AMR Link is
  valid, it persists the selection to profile prefs, updates the live
  selection, and returns the refreshed catalog/profile.
- `GET /api/health` includes `llm_provider`, `llm_plan`, `llm_options`, and
  `llm` (active model id).

## Caching and verification

Caching is documented in [llm_caching.md](llm_caching.md). Live verification on
2026-12-31 through the real Pi tutor and AMR Link gateway:

- Chat turn 1 returned in 5.09 s with 8,192 cached tokens of 8,301 prompt
  tokens (98.7% cache hit).
- Follow-up turn 2 returned in 4.06 s with 8,832 cached tokens of 9,457 prompt
  tokens (93.4% cache hit).
- Two independent chat sessions asking the same normalized first-turn question:
  the second hit the Postgres answer cache (`answer_cache.hit: true`) and
  skipped Pi, returning in 0.5 s instead of 3.59 s.
- Unit coverage: `test_llm_models.py`, `test_llm_cache.py`,
  `test_tutor_harness.py`, `test_security_hardening.py`,
  `test_oral_recall_pi.py`, `test_cartoon_diagrams.py`, `test_prep_coach.py`,
  `test_history_db.py` and `test_zivo_chat_tools.py` all pass.
