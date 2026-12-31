# LLM provider/model selection

Zivo can route every Pi-backed model call through different LLM providers/plans.
The active selection is exposed in **Settings > Language model** and through
`GET /api/llm/options` / `POST /api/llm/select`, and is persisted in
`learner_profile.prefs` (`llm_provider`, `llm_model`). The hosted deployment at zivo.fyi sets Command Code as the
default in `/opt/zivo/.env`. Pi is still the only LLM runtime; model call
content leaves the server to the selected provider.

## Selectable catalog (`llm_models.py`)

| Id | Provider | Plan | Model | Credentials |
|---|---|---|---|---|
| `command-code\|deepseek/deepseek-v4.1-flash` | `command-code` | Command Code plan | DeepSeek V4.1 Flash (latest) | `CMD_API_KEY` |
| `opencode-go\|deepseek-v4.1-flash` | `opencode-go` | OpenCode Go | DeepSeek V4.1 Flash | `~/.local/share/opencode/auth.json` (or `OPENCODE_API_KEY`) |
| `amr-link\|deepseek-v4.1-flash-eco-1214` | `amr-link` | AMR Link | DeepSeek V4.1 Flash Eco 1214 | `AMR_LINK_API_KEY` (or `AMR_API_KEY`) |

Selection precedence: saved profile prefs (loaded at startup and when changed in
Settings/API) → environment defaults `ZIVO_LLM_PROVIDER`/`ZIVO_LLM_MODEL`
(legacy `ZIVO_PI_PROVIDER`/`ZIVO_PI_MODEL` also work) → historical default
OpenCode Go / `deepseek-v4.1-flash`.

## Command Code plan wiring

[`harness/agent/models.json`](../harness/agent/models.json) adds the
`command-code` Pi provider:

- `baseUrl`: `https://api.commandcode.ai/provider/v1`
- `api`: `openai-completions`
- `apiKey`: `$CMD_API_KEY` (injected into the Pi child env from `CMD_API_KEY`)
- header `CommandCode-Session-Id: $ZIVO_CMD_SESSION_ID` plus
  `compat.sendSessionAffinityHeaders: true`
- `compat.promptCacheKeyMode: "enabled"` and
  `compat.supportsLongCacheRetention: true`; the child env sets
  `PI_CACHE_RETENTION=long` for Command Code only, so Pi sends
  `prompt_cache_key` and `prompt_cache_retention: "24h"` (both verified accepted
  by the provider API)
- `llm_models.cache_session_id()` assigns stable tenant-scoped ids per isolated
  role (writing, hints, quiz packs, MCQ, reading, recall, selection, notes,
  diagrams) and per diagram style/tenant instead of random ids on every run;
  tutor chats keep their per-conversation `zivo_<hash>` id
- model `deepseek/deepseek-v4.1-flash`: reasoning enabled, 1M context, 16K output,
  `thinkingLevelMap` maps `max`/`xhigh` to `high` and `minimal` to `off`
  (Command Code/OpenAI-style `reasoning_effort`). The provider accepts
  `off|low|medium|high|xhigh|max` and rejects `minimal`; mapping `minimal` to
  `off` keeps fast isolated JSON tasks (writing review and quick factual turns)
  from spending thousands of reasoning tokens. Live code-check generation uses
  `high` thinking for authoring, blind verification, metadata verification and
  Challenge candidate comparison, with no wall-clock timeout; generation waits
  for Pi to finish and still stops promptly when the learner cancels the turn.
  See [code_verification_quality.md](code_verification_quality.md).

`tutor_harness.py` and `diagram_harness.py` now resolve the active selection on
every call and inject `--provider`, `--model`, the provider env key, and the
Command Code session id. The warm Pi pool validates the cached process matches
the current provider/model and evicts it when the selection changes.

## AMR Link wiring

[`harness/agent/models.json`](../harness/agent/models.json) adds the
`amr-link` Pi provider:

- `baseUrl`: `https://amr-link.open-design.ai/v1`
- `api`: `openai-completions`
- `apiKey`: `$AMR_LINK_API_KEY` (aliases `AMR_API_KEY`, `ZIVO_AMR_API_KEY`)
- model `deepseek-v4.1-flash-eco-1214`, reasoning enabled, 1M context,
  16K output, OpenAI-style reasoning effort with `off`/`minimal` mapped to
  `reasoning_effort: "none"` (the gateway rejects `"off"`) and `medium`/`high`/
  `xhigh`/`max` mapped to `medium`/`high`/`high`/`high`
- prompt cache key enabled with long retention (`prompt_cache_key` and
  `prompt_cache_retention: "24h"` accepted by the gateway)
- `llm_models.provider_env("amr-link", key)` injects `AMR_LINK_API_KEY` and
  `PI_CACHE_RETENTION=long` into isolated Pi child processes

## Configuration

`llm_models.load_env_file()` reads `~/.config/zivo/llm.env` (or
`ZIVO_LLM_ENV_FILE`) at import when present, without overriding variables
already set in the process environment. Local operators can put the active
provider, model and key there. Hosted production uses `/opt/zivo/.env`.

```bash
# Hosted operator environment outside the repo (/opt/zivo/.env, mode 600)
CMD_API_KEY=your-command-code-key
ZIVO_LLM_PROVIDER=command-code
ZIVO_LLM_MODEL=deepseek/deepseek-v4.1-flash
```

To route Zivo through AMR Link instead:

```bash
AMR_LINK_API_KEY=your-amr-link-key
ZIVO_LLM_PROVIDER=amr-link
ZIVO_LLM_MODEL=deepseek-v4.1-flash-eco-1214
```

The VPS release workflow reads `AMR_LINK_API_KEY` from the GitHub Actions
`AMR_LINK_API_KEY` secret, updates those three keys in `/opt/zivo/.env` (mode
600) without logging the secret, and verifies the active provider inside the
deployed app container before declaring the release healthy.

To make another provider default without the UI, set `ZIVO_LLM_PROVIDER` and
`ZIVO_LLM_MODEL` (for example `opencode-go` / `deepseek-v4.1-flash`). A saved
A saved Settings choice overrides the environment default. The hosted operator
sets `CMD_API_KEY` (or `OPENCODE_API_KEY`), `ZIVO_LLM_PROVIDER=command-code` and
`ZIVO_LLM_MODEL=deepseek/deepseek-v4.1-flash` in `/opt/zivo/.env`. Speech runs
on-device with browser TinyASR WebAssembly for live/recorded recognition and
`local_asr` (Telegram TinyASR) on the Zivo server for uploaded audio lessons and
background jobs; live speech synthesis uses the browser NeuTTS Mini 1
WebAssembly engine and `local_tts` handles server-side batch/fallback narration,
with no speech API key (see [cloud_speech.md](cloud_speech.md)); model plans are
unchanged.

## API

- `GET /api/llm/options` → `{ok, active, options:[{id, provider, model, plan, label, title, note, available, active}]}`
- `POST /api/llm/select` → body `{provider, model}` or `{id}`; validates the pair
  and that the provider key is configured, persists to profile prefs, updates the
  live selection, and returns the refreshed catalog/profile.
- `GET /api/health` now includes `llm_provider`, `llm_plan`, `llm_options`, and
  `llm` reports the active model id.

`/api/profile` prefs accepts `llm_provider`/`llm_model` too, validated by
`history_db._clean_profile_prefs`.

## Verification (2026-12-20, rechecked 2026-12-21)

- `test_llm_models.py` **7/7** - catalog/normalization/default/select/key env tests.
- `test_tutor_harness.py` - default OpenCode Go command/env contract unchanged;
  new Command Code selection test verifies `--provider`, `--model`, `CMD_API_KEY`,
  `OPENCODE_API_KEY` isolation and `CommandCode-Session-Id` env wiring.
- Direct Command Code API smoke: `/provider/v1/models` 115 models,
  `deepseek/deepseek-v4.1-flash` answered `Command Code plan works.` in 2.68 s.
- Pi CLI with `command-code` provider answered `Pi Command Code works.` in 2.x s.
- Live Zivo server (temp copy with real Pi harness + temporary Postgres):
  startup reported `[llm] provider=command-code model=deepseek/deepseek-v4.1-flash key=set`;
  `/api/llm/options` listed both plans available; `/api/chat` returned exactly
  `Command Code plan is wired into Zivo.` in **3.30 s** (5,207 input / 25 output /
  15 reasoning tokens, cost $0.000796). A second turn after switching
  Command Code -> OpenCode Go -> Command Code returned `Second turn works.` in
  8.75 s with **93.7% cache hit** (5,120 cached / 347 input tokens).
  `POST /api/llm/select` persisted `{llm_provider, llm_model}` in
  `learner_profile.prefs`, rejected bogus provider/model with HTTP 400, and a
  restart loaded the saved OpenCode Go selection over the environment default.
- AMR Link live E2E (2026-12-31): `deepseek-v4.1-flash-eco-1214` via Pi returned
  the exact chat reply over `/api/chat/async` SSE in 4.3 s, streamed multiple
  answer deltas, used prompt-cache reads on repeated prefixes, answered a
  grounded quick-check with `fallback: false`, and authored 2 approved
  photosynthesis MCQs with grounded quotes through the catalog refill task.
- Tests: `test_llm_models` **7/7**, `test_llm_cache` **5/5**,
  `test_tutor_harness` **27/27**, `test_cartoon_diagrams` and `test_oral_recall_pi`
  pass, `test_cloud_speech` **9/9** (later superseded by `test_local_tts.py`), `test_live_listening` **9/9**,
  `test_history_db` **53/53**, `test_perf_resilience` + `test_i18n_language`
  **12/12** (`test_tts_stream.py` was removed with the local TTS code). Inline
  `web/index.html` scripts pass `node --check`; the full unit suite is 560+ tests
  (see README Tests).
- Command Code cache probe (2026-12-24): `prompt_cache_key` and
  `prompt_cache_retention: "24h"` accepted; an 843-token prefix returned 512
  cached tokens and a 1,482-token prefix returned 1,280 cached tokens. Live Pi
  turn two hit **97.5%** cache read (7,168 of 7,356 prompt tokens) at
  $0.00005285 versus $0.00111045 cold. Details in [llm_caching.md](llm_caching.md).
