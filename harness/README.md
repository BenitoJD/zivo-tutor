# Pi runtime: Zivo's only LLM path

[Pi](https://pi.dev) 1.10.0 (`@earendil-works/pi-coding-agent`) runs **every** model interaction in Zivo, end to end:

1. **Tutor turns**: one-shot Pi **RPC** processes with a persistent Pi session per conversation, custom Zivo system prompt, no tools, `max` thinking.
2. **Diagrams**: Pi JSON mode with the `diagram-design` skill, real Chrome geometry checker, preview self-review and revision loop.

Every LLM call uses AMR Link DeepSeek V4.1 Flash Eco (`amr-link` / `deepseek-v4.1-flash-eco-1214`) through Pi. Speech recognition and synthesis run on-device, while OCR/extraction, block parsing and geometry checks are deterministic local components. `harness/agent/models.json` defines only the `amr-link` provider; its key is passed only to the Pi child via `AMR_LINK_API_KEY` and is never written to the repo. Child Pi processes inherit only a minimal non-secret environment plus the selected provider key and `PI_CACHE_RETENTION=long`.

## Install

Requires Node.js ≥ 22.19 and Google Chrome (checker/preview). Node modules are not committed.

```bash
cd harness
npm install --ignore-scripts --no-audit --no-fund
```

## Tutor runtime (`tutor_harness.py`)

Every `session_id` maps deterministically to a Pi session id: `zivo_<sha256(session_id)[:32]>`. Each turn spawns a fresh Pi RPC process that resumes the persisted Pi session, appends the user message, answers and exits:

```text
pi --agent-dir harness/agent --mode rpc \
   --session-dir harness/work/tutor/sessions --session-id zivo_<hash> \
   --provider amr-link --model deepseek-v4.1-flash-eco-1214 --thinking max \
   --no-tools --no-skills --system-prompt harness/work/tutor/system.md \
   --no-mcp --no-extensions --no-context-files --no-prompt-templates --no-themes --offline
```

- **Pi owns the transcript.** Sessions live under `work/tutor/sessions/*.jsonl` (ignored, 24 h TTL). A turn remembers earlier turns (tested: MANGO-7391 across turns); a different `session_id` has its own session (tested: NO-WORD).
- **Zivo's policy replaces Pi's coding persona:** `tutor_app.py` builds `SYSTEM` (tutor policy + quiz/diagram contract from `learning_blocks.block_instructions()`) and writes `work/tutor/system.md` at startup; Pi receives it as `--system-prompt`.
- **No tools/skills/MCP/extensions/context files** for tutor turns; `--no-tools --no-skills --no-mcp --no-extensions --no-context-files --no-prompt-templates --no-themes --offline`.
- **Prompt delivery via RPC stdin:** `{"id":"think","type":"set_thinking_level","level":thinking}` then `{"id":"prompt","type":"prompt","message": ...}`. This supports 1.2M-character attachment context without argv limits.
- **Response parsing:** reads JSONL stdout events until `agent_settled`; aggregates assistant `message_end` usage across all turns; captures final text and stop reason; treats `error/aborted` as failure. A per-session lock serializes same-session turns. The process exits after the turn; no resident Pi process is kept.
- **No em/en dashes:** Zivo's tutor policy forbids them; Pi replies and final SVGs pass through `learning_blocks.strip_long_dashes()` before parsing, TTS or validation; `qa_text_policy.py` verifies repo text and the sanitizer.
- **Default effort is `max` on every turn** (including greetings) for quality and cache continuity; `REASONING_EFFORT` or request `reasoning_effort` can override (`low|high|max` mapped to Pi thinking).
- **No silent fallback:** if Pi binary/prompt/key is missing or a turn fails, `/api/chat` returns an explicit error.
- **Refined diagram context:** when a diagram job completes, the final SVG is appended as a context note to the next user message in that Pi session, so follow-ups stay grounded in what the learner actually saw.
- **Lifecycle:** session files older than `ZIVO_TUTOR_SESSION_TTL` (24 h) are pruned; server metadata (last effort, pending notes) is in-memory and 24 h TTL.

## Diagram illustrator (`diagram_harness.py`)

`generate_diagram(question, explanation, quiz, rough_svg, raw_reply)` reuses the fixed, serialized `work/current` workspace (cleared per run; `request.md` written), then launches:

```text
pi --agent-dir harness/agent --no-session --no-mcp --no-extensions --no-context-files \
   --no-prompt-templates --no-themes --offline --mode json \
   --provider amr-link --model deepseek-v4.1-flash-eco-1214 --thinking max \
   --tools read,write,edit,bash --no-skills --skill harness/skills/diagram \
   --append-system-prompt harness/prompts/diagram_artist.md "<illustrator request>"
```

It reads `diagram.svg`, runs `learning_blocks.validate_diagram`, and returns the validated SVG plus token/cache usage. The server runs it in a background thread (`/api/chat` returns `pi-pending` + `diagram_job` immediately; `GET /api/diagram_job?id=…` serves status/result/usage/cache). If Pi fails or is stopped by an optional `ZIVO_PI_TIMEOUT` ceiling, the valid rough tutor SVG is the fallback. Runs are serialized by `RUN_LOCK`; `work/current` is cleaned after each job. The illustrator receives no conversation state beyond the request brief, explanation, quiz context and rough SVG.

## Tokens & cache

Every Pi call - tutor RPC and illustrator JSON - reports exact usage. `diagram_harness.summarize_pi_usage` maps Pi's `input / output / cacheRead / cacheWrite / reasoning / totalTokens / cost` onto Zivo's summary shape; `_record_pi_usage` accumulates process-wide totals, split into **`roles: {tutor, diagram}`**:

- `GET /api/chat` returns tutor `usage` (raw Pi totals) + mapped `cache`, and logs `[pi] tutor session=… elapsed=… tokens input=… cacheRead=… cacheWrite=… output=… reasoning=… hit=…%`.
- `GET /api/diagram_job` returns the illustrator `usage` + `cache`, and completion logs `[pi] job … ready in …s | tokens input=… cacheRead=… cacheWrite=… output=… reasoning=… hit=…%`.
- `GET /api/health` returns `cache` (legacy field names mapped over the current tenant's Pi calls) and `pi_cache` (full totals + `roles` + `cache_scope: "per-conversation"`); `GET /api/cache_stats` returns the mapped aggregate top-level plus `pi`/`roles`. Totals reset on server restart.

**Cache scope:** provider prompt caching is always on for AMR Link: Pi sends `prompt_cache_key` (from the stable `--session-id`) and `prompt_cache_retention: "24h"` because `PI_CACHE_RETENTION=long` is injected into every child. Tutor runs keep one session id per conversation; isolated roles and diagram runs use tenant-scoped `cache_session_id()` ids with fresh transcripts. Static system prompts stay fixed while dynamic learner context is appended to the tail user message.

### Measured live (2026-12-16, Pi-only, max thinking)

- **Tutor memory/isolation:** `MANGO-7391` remembered on the next turn in the same Pi session; fresh `session_id` → `NO-WORD`.
- **Tutor cache (`cache_probe.py`):** turn 1 cold 0.0% (prompt 1,096) → 87.6% (1,024/1,169) → 84.4% (1,152/1,365) → 79.8% (1,280/1,604); aggregate 66.0%. Memory follow-ups: 90.0%, 87.1%; fresh isolated session: 91.3%; diagram-question tutor turn: 91.7% (46.6 s LLM, 4,400 completion tokens incl. 3,296 reasoning).
- **Tutor → illustrator:** quiz + 1,934-char rough SVG; Pi job ready in **407.9 s**; final **2,307-char** SVG passed validator + checker. Log: `[pi] job ebe50f52f68e404c ready in 407.9s | tokens input=70389 cacheRead=851712 cacheWrite=0 output=41718 reasoning=38235 hit=92.4%`. Job `cache`: input_tokens 70,389, cache_read_tokens 851,712, cache_write 0, output_tokens 41,718, reasoning_tokens 38,235, total 963,819, hit **92.4%**, cost `$0.03814`.
- **Roles at probe end:** tutor 10 calls / 6,144 cacheRead / 53.0% / $0.00408; diagram 1 call / 851,712 cacheRead / 92.4% / $0.03814.

Provider-side cache TTL/eviction is outside our control: the first call after a cold scope/eviction is uncached; cache-read tokens are billed at the provider's reduced rate. Totals are per server process.

## Environment

- `ZIVO_PI_DIAGRAM=0` - disable the Pi illustrator (tutor's raw SVG remains; tutor still runs through Pi).
- `ZIVO_PI_THINKING` - illustrator thinking level; default `max` (quality first). Tutor effort defaults to `max` per turn; override via `REASONING_EFFORT` or request `reasoning_effort`.
- `ZIVO_PI_TIMEOUT` - seconds per illustration; default `0` = no timeout. The illustrator brief has no token/time/tool-call budget and asks for gallery-worthy revision. Tutor turns have no timeout (Pi exits when done; no resident process).
- `ZIVO_TUTOR_SESSION_TTL` - Pi tutor session file TTL; default `86400` s (24 h).
- `ZIVO_LLM_PROVIDER` / `ZIVO_LLM_MODEL` - always resolve to `amr-link` / `deepseek-v4.1-flash-eco-1214`; legacy provider env values are ignored. The API key comes from `AMR_LINK_API_KEY` (or `AMR_API_KEY` / `ZIVO_AMR_API_KEY`).

## Manual check

```bash
cd ..
.venv/bin/python harness/skills/diagram/scripts/check_diagram.py harness/skills/diagram/scripts/fixtures/good.svg --json
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py
.venv/bin/python cache_probe.py          # live Pi tutor cache probe + /api/cache_stats
```

The checker validates a known-good SVG fixture. To run a full generative illustration pass manually:

```bash
.venv/bin/python diagram_harness.py "Why does ice float?" "Ice is less dense than water because hydrogen bonds lock molecules into an open crystal lattice."
```
