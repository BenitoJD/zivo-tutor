# LLM provider and model

Every LLM call in Zivo uses the Open Design / AMR Link DeepSeek V4.1 Flash Eco
model. Production deployments route those calls through the
[LLM key-failover gateway](#automatic-api-key-failover-gateway), which rotates
across a pool of AMR Link API keys and switches keys automatically when one is
rate-limited, out of quota, rejected or temporarily failing:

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
- `compat.supportsStore: false`, `compat.promptCacheKeyMode: "enabled"` and
  `compat.supportsLongCacheRetention: true`; every Pi child receives
  `PI_CACHE_RETENTION=long`, so caching requests send `prompt_cache_key` and
  `prompt_cache_retention: "24h"` on streaming and non-streaming turns without
  Pi's default `"store": false` field that disables AMR Link prefix cache hits
- `ZIVO_LLM_CACHE_PRIME=1` (set in production compose and K8s values) primes
  each role's invariant static prompt prefix in the background through
  `llm_cache.py`; `ZIVO_LLM_CACHE_PRIME_TTL_SEC` defaults to 43200 s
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

## Automatic API key failover gateway

`llm_gateway.py` is a small OpenAI-compatible reverse proxy (`llm_keypool.py`
holds the pool state). All LLM clients point at it instead of AMR Link
directly, so Pi child processes (`tutor_harness.py`, `diagram_harness.py`) and
the direct HTTP paths (`llm_runtime.py`, recall, verification, catalog agents)
all share one key pool and failover policy without changing individual callers.

### Request flow

1. A client sends its normal OpenAI-compatible request to
   `ZIVO_LLM_GATEWAY_URL` (for example `http://llm-gateway:8788/v1`) with the
   usual `Authorization: Bearer <gateway token or placeholder>` header.
2. The gateway picks the next healthy key from the pool (sticky order by
   default: key 1 first, then key 2, and so on) and replaces the `Authorization`
   header with `Bearer <upstream key>`. The client never sees upstream keys.
3. On an upstream rate limit, quota, auth or transient error the key is put in
   cooldown and the same request is retried immediately with the next healthy
   key. Streaming responses are relayed chunk by chunk only after the upstream
   accepts the request, so a rejected key never leaks a partial stream.
4. When every key is cooling, the gateway answers `429 all_keys_cooling` with a
   `Retry-After` header instead of hammering exhausted keys. Keys recover
   automatically when their cooldown expires.

### Key selection and cooldowns

| Upstream result | Key state | Default cooldown |
|---|---|---|
| `429` with `Retry-After` / ratelimit reset header | `rate_limit` | header value, capped by `ZIVO_LLM_KEY_MAX_COOLDOWN` (86400 s) |
| `429` with quota/billing text and no reset header | `quota` | `ZIVO_LLM_KEY_QUOTA_COOLDOWN` (3600 s) |
| `429` without quota text or reset header | `rate_limit` | `ZIVO_LLM_KEY_RATE_LIMIT_COOLDOWN` (45 s) |
| `402` | `quota` | `ZIVO_LLM_KEY_QUOTA_COOLDOWN` (3600 s) |
| `401`, `403` (non-quota) | `auth` | `ZIVO_LLM_KEY_AUTH_COOLDOWN` (1800 s) |
| `408`, `5xx`, `529` | `transient` | `ZIVO_LLM_KEY_TRANSIENT_COOLDOWN` (10 s) |
| connection error / timeout | network failure, no cooldown | tries the next key immediately |
| `400` / `404` / `422` client errors | no key penalty | passed straight back to the client |

`ZIVO_LLM_KEY_STRATEGY=sticky` (default) keeps traffic on the first healthy key
so prompt caching stays warm until that key fails. `round_robin` spreads load
evenly across healthy keys.

### Configuration

The gateway reads the same `~/.config/zivo/llm.env` / `ZIVO_LLM_ENV_FILE` as
the app. Keys are ordered, deduplicated, and never logged or returned:

```bash
# Ordered failover pool (comma-separated, or newline-separated in an env file)
AMR_LINK_API_KEYS=key-one,key-two,key-three
# Single-key alias still works and is appended to the pool if not already listed
AMR_LINK_API_KEY=key-one
# Optional file with one key per line (# comments allowed)
ZIVO_LLM_KEYS_FILE=/etc/zivo/llm-keys.txt
# Optional shared token clients must present to the gateway
ZIVO_LLM_GATEWAY_TOKEN=random-shared-token
# Gateway bind / upstream / timeouts
ZIVO_LLM_GATEWAY_HOST=0.0.0.0
ZIVO_LLM_GATEWAY_PORT=8788
ZIVO_LLM_UPSTREAM_URL=https://amr-link.open-design.ai/v1
ZIVO_LLM_GATEWAY_TIMEOUT_SEC=600
```

Client-side variables:

- `ZIVO_LLM_GATEWAY_URL`: when set, `llm_models.provider_base_url()` and
  `llm_runtime._resolve_base_url()` return this URL, `llm_models.pi_agent_dir()`
  materializes a temporary Pi agent directory whose `models.json` points at the
  gateway (the tracked `harness/agent/models.json` keeps the direct AMR Link
  URL for local development), and `llm_models.provider_key()` returns the
  gateway token (or a placeholder) instead of a real upstream key.
- `ZIVO_LLM_GATEWAY_TOKEN`: optional token the gateway requires from clients.
- Without `ZIVO_LLM_GATEWAY_URL`, Zivo calls AMR Link directly with
  `AMR_LINK_API_KEY` exactly as before, so local development needs no gateway.

### Gateway endpoints

- `GET /healthz` (alias `/livez`): process liveness.
- `GET /readyz`: `200` when at least one key is configured, `503` otherwise.
- `GET /status`: JSON pool snapshot with key fingerprints (`key-1-<hash8>`),
  state, cooldown remaining, per-key counters and gateway request counters.
  `stats` also accumulates `usage_responses`, `prompt_tokens`, `input_tokens`,
  `cache_read_tokens`, `cache_write_tokens`, `output_tokens`,
  `reasoning_tokens`, `total_tokens` and `cache_hit_rate` scanned from relayed
  JSON and SSE usage chunks through `llm_usage.py`. No raw keys or tokens ever
  appear.
- `POST /admin/reset`: clears all cooldowns (requires the gateway token when
  one is configured), useful after topping up an account.
- Any other path is proxied to the upstream with key rotation; responses carry
  `X-Zivo-LLM-Key` (fingerprint) and `X-Zivo-LLM-Attempts` headers.

### Running and deploying

Local run:

```bash
AMR_LINK_API_KEYS=key-one,key-two python llm_gateway.py
ZIVO_LLM_GATEWAY_URL=http://127.0.0.1:8788/v1 python tutor_app.py
```

Docker Compose (`docker-compose.yml`): the `llm-gateway` service runs the same
production image with `command: ['/app/.venv/bin/python', '/app/llm_gateway.py']`
on port `8788`. It joins only the private `llm` bridge network (outbound access
to AMR Link, not attached to the public `edge` network that Caddy uses). The
app and all three workers receive `ZIVO_LLM_GATEWAY_URL=http://llm-gateway:8788/v1`
and wait for the gateway healthcheck before starting.

VPS release (`.github/workflows/deploy-vps.yml`):

1. Add the optional GitHub Actions secret `AMR_LINK_API_KEYS` with two or more
   keys separated by commas or newlines. Existing single-key deployments keep
   working with `AMR_LINK_API_KEY` alone.
2. Optionally add `ZIVO_LLM_GATEWAY_TOKEN` (alphanumeric, dot, dash,
   underscore, tilde) to require a shared token between app containers and the
   gateway.
3. Run the release workflow (`deploy-v*` tag or manual dispatch). It writes the
   keys to `/opt/zivo/.env` (mode 600, never echoed), starts `zivo-llm-gateway`
   first and waits for it to become healthy, then rolls the app and workers.
4. The workflow verifies inside each container that Pi's materialized
   `models.json` points at the gateway and that `GET /status` reports healthy
   keys. Live pool state is available on the VPS with
   `docker exec zivo-app curl -fsS http://llm-gateway:8788/status`.

Kubernetes (`k8s/`): `k8s/environments/prod/llm-gateway-values.yaml` adds a
2-replica `zivo-llm-gateway` Deployment and Service on port `8788` using the
shared chart, ArgoCD rolls it in a `gateway` stage before `app` and `workers`,
`common-values.yaml` sets `ZIVO_LLM_GATEWAY_URL` for every workload, and the
`allow-zivo-to-llm-gateway` NetworkPolicy opens only in-cluster port `8788`.
Put `AMR_LINK_API_KEYS` (and optionally `ZIVO_LLM_GATEWAY_TOKEN`) in the
SOPS-encrypted `zivo-app-secrets` Secret.

Adding or rotating a key is a configuration change: update `AMR_LINK_API_KEYS`
(or the key file) and redeploy/restart `llm-gateway`. Cooldown state is
in-memory per gateway process and resets on restart; keys are probed again on
the next request.

### Verification

- `test_llm_gateway.py`: key parsing, ordering and dedupe; 429/402/401/403/5xx
  classification and cooldowns; sticky and round-robin selection; all-keys-
  cooling and no-key responses; network-error failover; client errors not
  penalizing keys; end-to-end fake upstream with real gateway HTTP server
  (header injection, streaming SSE relay, token auth, `/status`, `/admin/reset`);
  `llm_models` / `llm_runtime` / Pi agent-dir wiring; Compose, workflow and K8s
  deployment assertions.
- Existing `test_llm_models.py`, `test_llm_cache.py`,
  `test_cartoon_diagrams.py` and harness tests keep passing because direct mode
  is unchanged when `ZIVO_LLM_GATEWAY_URL` is unset.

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
