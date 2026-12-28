# Zivo MCP server

`zivo_mcp.py` is a [Model Context Protocol](https://modelcontextprotocol.io) server that lets MCP-capable LLM clients (Claude Desktop, Claude Code, Cursor, Codex and other hosts) operate and query Zivo. It is a thin stateless bridge over the hosted Zivo HTTP API at https://zivo.fyi: every tutor turn still runs through Pi, and all history, review, profile and memory state stays in the account's PostgreSQL workspace on the Zivo server. The MCP server makes no LLM provider calls and does not open the database.

## Quick start

```bash
# 1. Install (includes mcp==2.3.0)
.venv/bin/python -m pip install -r requirements.txt

# 2. Create a scoped API token in Zivo at https://zivo.fyi/?page=account
#    (Account > API tokens and MCP), then set ZIVO_TOKEN in your MCP host.
```

Register the server in an MCP host. Use the absolute path to this checkout's `.venv/bin/python` and `zivo_mcp.py`:

```json
{
  "mcpServers": {
    "zivo": {
      "command": "/absolute/path/to/zivo-tutor/.venv/bin/python",
      "args": ["/absolute/path/to/zivo-tutor/zivo_mcp.py", "--transport", "stdio"],
      "env": {"ZIVO_MCP_URL": "https://zivo.fyi", "ZIVO_TOKEN": "zvp_your-token"}
    }
  }
}
```

Claude Desktop (`claude_desktop_config.json`), Cursor (`.cursor/mcp.json`) and other stdio MCP hosts use the same `command` / `args` / `env` shape. For Claude Code:

```bash
claude mcp add zivo --env ZIVO_MCP_URL=https://zivo.fyi --env ZIVO_TOKEN=zvp_your-token -- \
  /absolute/path/to/zivo-tutor/.venv/bin/python /absolute/path/to/zivo-tutor/zivo_mcp.py --transport stdio
```

For Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.zivo]
command = "/absolute/path/to/zivo-tutor/.venv/bin/python"
args = ["/absolute/path/to/zivo-tutor/zivo_mcp.py", "--transport", "stdio"]
env = { ZIVO_MCP_URL = "https://zivo.fyi", ZIVO_TOKEN = "zvp_your-token" }
```

Hosted Zivo requires the scoped API token from Account > API tokens and MCP. If Zivo is unreachable, every tool returns a readable MCP tool error (`isError: true`) telling the user to check the connection and `ZIVO_MCP_URL`.

## What it exposes

- **54 tools** (v2 includes Learning Ledger insights/calibration/Brier/ECE, typed attempts, verification schema, decks, grading & zero-LLM artifact auditing across `code`, `claim_citation`, `math_derivation`, `chart_data`, `contract_policy`, and `agent_output`, Knowledge Spine, signed proofs/passport, core pedagogy actions, oral recall grading, say-back, exam misses, challenges, and attempt-chain verification) with explicit descriptions, JSON-schema argument docs and MCP annotations (`read_only_hint`, `destructive_hint`, `idempotent_hint`, `open_world_hint`). Tools return compact JSON strings for broad client compatibility.
- **13 static resources** (the Markdown operating guide `zivo://guide` plus 12 JSON resources including `zivo://calibration` and `zivo://verify/schema`) and one URI template (`zivo://sessions/{session_id}`), and **7 prompts**.
- **`zivo://guide`**: a Markdown operating guide for the LLM (workflows, spoiler rules, tool/resource map, environment notes). The server's `instructions` field also tells clients to read it first.

### Tools

| Tool | Kind | What it does |
| --- | --- | --- |
| `zivo_chat` | tutor (open-world) | Runs a real Pi tutor turn via `POST /api/chat`. Returns `session_id`, `reply`, `quiz`, `diagram` / `diagram_engine` / `diagram_job` / `diagram_recovery`, `blocks`, `sources`, `review_items`, ids, reasoning info, usage and timings. Text-only: always sends `speak: false` and strips `audio_b64` / `speech_timing` and other unknown upstream fields. Supports `session_id`, `attachment_ids`, `attachment_paths` (all paths validated before any upload), `document_ids` (persisted Source Shelf documents), `edit_message_id` and `reasoning_effort` (`low`/`high`/`max`, omitted for Auto). |
| `zivo_attach_file` | upload | Uploads a local file through `POST /api/upload?filename=&mime=` (raw bytes) and returns `attachment_id`, preview, format and size, plus `document_id`, `durable`/`deduped`, `pages` and `ocr_confidence` when saved to the persistent Source Shelf. Attachment ids live in Zivo server memory for about 6 hours; shelf document ids persist across restarts. |
| `zivo_list_documents` | read-only | Lists the persistent Source Shelf (`GET /api/documents`) with optional `query`, `collection_id` and `limit` filters; returns documents metadata/previews, collections and quota. |
| `zivo_get_document` | read-only | Reads one shelf document including its extracted text (`GET /api/documents/<id>?include_text=1`); text is capped at 40000 characters here with `text_truncated` and `text_total_chars` markers. |
| `zivo_delete_document` | destructive | Permanently deletes one Source Shelf document (`DELETE /api/documents/<id>`). |
| `zivo_health` | read-only | Summarizes `/api/health` capability flags (Pi runtime, reasoning modes, review queue, database, TTS/ASR, uploads), filtering unrelated keys. |
| `zivo_list_sessions` | read-only | Lists saved conversations newest-first with `limit` / `offset` paging within the server's newest 200 sessions (`total`, `server_cap: 200`, `capped`; when `capped` is true the 200-newest cap was reached and a `note` says older sessions may exist and are not returned by `/api/sessions`). |
| `zivo_get_session` | read-only | Reads one conversation and its messages; `last_messages` returns only the newest N (with `truncated`/counts). May contain stored answers, so clients must not spoil them. |
| `zivo_rename_session` | write | Renames a conversation (`PATCH /api/sessions/<id>`); the manual title is not overwritten by auto-titling. |
| `zivo_delete_session` | destructive | Permanently deletes a conversation, its messages/review items, Pi session files and in-memory state. |
| `zivo_list_library` | read-only | Lists/filters saved study aids (`type`, case-insensitive `query`, `limit`). Types: `flowchart`, `mindmap`, `timeline`, `compare`, `terms`, `steps`, `flashcards`, `codereview`, `quiz`, `diagram`. Quiz answer explanations are redacted from `preview` fields (`preview` becomes a neutral note and `spoiler_redacted: true` is added) and are excluded from `query` matching. |
| `zivo_get_insights` | read-only | Progress totals, quiz/code-review/dictation/writing counts, 7-day activity, study mix and recent chats. |
| `zivo_quiz_answer` | write | Records a learner's answer to an in-chat quick check (`0=A..3=D`, optional `elapsed_ms`) via `/api/quiz_answer`; returns correctness, correct answer, explanation, schedule and summary. |
| `zivo_code_review` | write | Grades (`check`) or reveals and locks (`reveal`) a Spot-the-bug block via `/api/code_review` with `marked` line numbers and an `explanation`. |
| `zivo_review_queue` | read-only | Calls `GET /api/review` with `mode=due|all`, optional `kind=quiz|flashcard`, `limit`. Quiz items deliberately omit `answer` / `explanation`; flashcards include `prompt` / `answer_text`. |
| `zivo_review_summary` | read-only | Due counts, status buckets, quiz/flashcard totals, attempts today, 7-day accuracy and next due time. |
| `zivo_review_answer` | write | Submits a learner's option (`0..3`) for a review quiz item via `POST /api/review/answer`; the server grades, logs, reschedules and returns correctness, correct answer, explanation, item and summary. |
| `zivo_review_grade` | write | Records a flashcard self-rating (`again`/`hard`/`good`/`easy`) via `POST /api/review/grade`, by `item_id` or locator `{message_id, block_index, card_index}`. |
| `zivo_mastery` | read-only | Mastery by topic (totals, buckets, due counts, accuracy) plus recent attempts with selected/correct text. |
| `zivo_get_profile` | read-only | Learner profile fields and durable memories. |
| `zivo_update_profile` | write | Updates provided non-empty profile fields (`name` max 80, `location` max 120, `profession` max 120, `about` max 800 characters) via `POST /api/profile`. Blank optional fields are omitted, never sent to clear stored values; at least one non-empty field is required. |
| `zivo_remember` | write | Saves a durable memory (`text` max 240 characters, `kind`: `fact`/`preference`/`goal`/`identity`) via `POST /api/memories`; longer text is rejected before any HTTP call, and duplicates are deduplicated by the server. |
| `zivo_forget_memory` | destructive | Permanently deletes one memory by `memory_id`. |
| `zivo_writing_coach` | read/write (open-world) | Reads `GET /api/writing` by default, or runs a Pi writing analysis (`analyze=true` or `force=true`) via `POST /api/writing/analyze`. |
| `zivo_make_quiz_pack` | authoring (open-world) | Generates a grounded quiz pack from Source Shelf `document_ids` and/or pasted `text` (1-12 questions, topic, title, difficulty) via `POST /api/quiz_packs`. |
| `zivo_make_diagram` | authoring (open-world) | Starts an asynchronous Pi illustrator job via `POST /api/diagram_job` from question, explanation and optional rough SVG/reply; returns `job_id`. |
| `zivo_job_status` | read-only | Polls `GET /api/diagram_job?id=` for status, validated SVG, engine, error, elapsed, usage and cache. |
| `zivo_list_plan` / `zivo_generate_plan` / `zivo_add_plan_item` / `zivo_update_plan_item` / `zivo_delete_plan_item` | plan CRUD | Lists, deterministically generates, adds, updates and deletes study plan items via `/api/plan*`. |
| `zivo_backup_create` | write | Creates a verified local backup via `POST /api/data/backup`. |
| `zivo_export_anki` | read-only | Exports review items as `.apkg` or TSV through `GET /api/export/anki?json=1`, optionally saving bytes to `save_to` under `ZIVO_MCP_ALLOWED_ROOTS`; otherwise returns base64 content and metadata. |
| `zivo_batch_quiz_packs` | authoring (open-world) | Creates one quiz pack per Source Shelf document (up to 10, default 5; omit `document_ids` for newest docs), returning per-document pack ids and errors. |
| `zivo_events_since` | read-only | Polls the local event stream since an event id, with optional event `name` filter and limit. |
| `zivo_list_sql_datasets` / `zivo_sql_query` | read-only | Lists bundled SQL Playground datasets and runs one read-only SELECT against a fresh in-memory SQLite copy (row cap, timeout, read-only authorizer). |

Tool arguments are validated against each tool's schema before the handler runs: **unknown or misspelled argument names are rejected** with a readable MCP tool error (`isError: true`, e.g. `Unknown argument for zivo_health: bogus`) and no HTTP call, instead of being silently ignored by the SDK. Strict integers reject booleans, floats and numeric strings; session ids must match `^[A-Za-z0-9_-]{4,80}$`; enums (`reasoning_effort`, `mode`, `kind`, `grade`, `action`, `item_id`/locator combinations) are checked; long text is bounded (profile `about` 800, memory text 240). All validation runs before any HTTP call or side effect: for example, every `attachment_paths` entry is resolved, allowlist-checked and size-checked before the first file is uploaded. JSON-RPC duplicate-key semantics remain the SDK's responsibility.

### Resources

| URI | Contents |
| --- | --- |
| `zivo://guide` | Markdown operating guide for the LLM (static, always readable even when Zivo is down) |
| `zivo://health` | Filtered health/capability summary |
| `zivo://documents` | Source Shelf documents (metadata and previews, no full text) with collections and quota |
| `zivo://review/summary` | Current review summary object |
| `zivo://review/queue` | Due review queue (limit 30), spoiler-free for quizzes |
| `zivo://mastery` | Mastery ledger and recent attempts |
| `zivo://profile` | Learner profile and memories |
| `zivo://sessions/recent` | 10 most recently updated conversations |
| `zivo://library` | Full study library payload with quiz answer explanations redacted from `preview` fields |
| `zivo://insights` | Progress insights payload |
| `zivo://events` | Recent local events (`turn_finished`, `review_due`, `backup_done`, `diagram_finished`) for polling automation |
| `zivo://sessions/{session_id}` | One conversation and its messages (URI template; 404 becomes a resource-not-found error) |

Resource handlers run their HTTP work in a worker thread so the stdio/HTTP event loop stays responsive.

Prompt numeric arguments (`count`, `limit`, `days`, `available_minutes_per_day`) arrive as strings over MCP, are clamped to safe ranges, and a non-integer value returns a readable `-32602` invalid-params error (for example `limit must be an integer`).

### Prompts

| Prompt | Arguments | Purpose |
| --- | --- | --- |
| `tutor_me` | `topic`, `level="beginner"`, `goal=""` | Coach a topic through Zivo tutor turns, quizzes and study blocks, never spoiling answers. |
| `quiz_me` | `topic=""`, `file_path=""`, `count=5` | Generate grounded quick checks/flashcards from the learner's notes or a file and run them one at a time. |
| `daily_review` | `limit=10` | Run a spaced-review session from the Learning Ledger, one due item at a time. |
| `review_my_mistakes` | none | Inspect recent missed attempts via `zivo_mastery` and ask Zivo to re-teach with a fresh check. |
| `study_from_file` | `file_path`, `goal=""` | Upload a local file, explain key ideas, add a quick check and study aid, then run the check. |
| `plan_my_learning` | `available_minutes_per_day=30`, `days=7` | Build a concrete plan from due reviews, mastery gaps and available time using only real tool data. |
| `study_session_runner` | `topic=""`, `minutes=15`, `review_limit=6` | Guided accountable study-session loop over MCP: health check, due reviews/new authoring, one item at a time, events polling and final debrief. |

## Local events, webhooks, SQL Playground and batch authoring

- Zivo records local events in a bounded ring buffer: `turn_finished`, `review_due` (a background watcher emits when due counts change), `backup_done` and `diagram_finished`. Poll them with `GET /api/events?since=<id>&limit=<n>&name=<event>` or MCP `zivo_events_since` / `zivo://events`.
- Webhook hooks push matching events as JSON POSTs to local endpoints (n8n, Shortcuts, scripts): manage with `GET/POST /api/hooks`, `PATCH/DELETE /api/hooks/<id>` and `POST /api/hooks/test`. Optional `secret` adds an `X-Zivo-Signature` HMAC-SHA256 header; deliveries include `X-Zivo-Event` and `X-Zivo-Delivery` headers. Secrets are never returned by list endpoints (`secret_set` only).
- SQL Playground endpoints: `GET /api/sql/datasets` and `POST /api/sql/run` (`dataset`, `sql`, `max_rows`, `timeout_ms`) run against fresh in-memory SQLite copies with a SELECT/READ/FUNCTION authorizer, `query_only` mode, row cap and time budget; no filesystem DB or write statements are permitted.
- Authoring endpoints used by MCP: `POST /api/quiz_packs`, `POST /api/diagram_job` (create) and `GET /api/diagram_job?id=`, `GET /api/export/anki?...&json=1` for structured export metadata/base64 content, plus existing `/api/plan*` and `/api/data/backup`.

## Architecture and safety

- **Bridge, not a second brain.** `zivo_mcp.py` uses only the Python standard library HTTP client (`urllib.request` on worker threads via `asyncio.to_thread`) against `ZIVO_MCP_URL` / `ZIVO_URL`. It never touches Postgres, Pi session files or provider APIs directly.
- **Pi is still the only LLM runtime.** The only tools that trigger model work are `zivo_chat` and `zivo_writing_coach` when `analyze=true` or `force=true`; both delegate to the Zivo app server and therefore Pi.
- **Text-only chat, diagrams preserved.** `zivo_chat` always sends `speak: false` and returns a filtered field allowlist; `reply`, `quiz`, `diagram`, `diagram_engine`, `diagram_job`, `diagram_recovery`, `blocks`, `sources` and `review_items` survive, while `audio_b64`, `speech_timing` and unknown internal fields from upstream are never forwarded.
- **Spoiler-safe review.** `zivo_review_queue` preserves the server's omission of quiz answers/explanations, and `zivo_list_library` / `zivo://library` redact the quiz explanation that Zivo's library payload carries in `preview` (neutral preview + `spoiler_redacted: true`, excluded from `query` matches). The guide and prompts instruct clients to ask the learner first, submit through `zivo_review_answer` / `zivo_review_grade`, and report only tool-returned verdicts.
- **Upload controls.** `zivo_attach_file` / `attachment_paths` resolve paths locally (including symlinks via `Path.resolve()`), require a regular file, optionally enforce `ZIVO_MCP_ALLOWED_ROOTS` (pathsep-separated directory allowlist), and cap size at `ZIVO_MCP_MAX_UPLOAD_MB` (default 100 MB, hard max 1024 MB matching Zivo's raw upload limit). Multi-file inline chats validate every path before uploading the first one, and the bounded read (`cap + 1` bytes) re-checks the size after `stat` so a growing or swapped file cannot exceed the cap. MIME type is guessed from the filename.
- **Predictable errors.** Upstream HTTP 4xx/5xx bodies become `ToolError` messages with method, path, status and the server's error text (truncated); an empty, non-JSON or non-object HTTP 200 (for example a wrong port or proxy HTML page) is an error (`expected JSON but got: ...` / `expected a JSON object ...`), never a synthetic success; connection failures include the Zivo URL and a `ZIVO_MCP_URL` hint. Unreachable Zivo never crashes the MCP server.
- **Long tutor turns.** Normal reads default to a 120 s timeout, uploads to 600 s, and `zivo_chat` / writing analysis (`analyze=true` or `force=true`) to 900 s, because Pi turns can be slow. Chat is text-only so it avoids audio work, but a turn can still take minutes at higher reasoning effort.
- **Timeouts and limits are env-tunable**, not hardcoded for power users.

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `ZIVO_MCP_URL` / `ZIVO_URL` | `https://zivo.fyi` | Zivo app origin. `ZIVO_MCP_URL` wins if both set. |
| `ZIVO_TOKEN` | unset | Scoped API token from Account > API tokens and MCP; required for hosted access. |
| `ZIVO_MCP_TIMEOUT` | `120` | Timeout (seconds) for normal API calls. |
| `ZIVO_MCP_CHAT_TIMEOUT` | `900` | Timeout for `zivo_chat` and writing analysis. |
| `ZIVO_MCP_UPLOAD_TIMEOUT` | `600` | Timeout for file uploads. |
| `ZIVO_MCP_MAX_UPLOAD_MB` | `100` | MCP-side upload cap in MB (clamped to 1024). |
| `ZIVO_MCP_ALLOWED_ROOTS` | unset (any readable path) | `os.pathsep`-separated allowlist of directories from which attachments may be uploaded. |
| `ZIVO_MCP_TRANSPORT` | `stdio` | Default transport; `--transport` overrides. |

CLI flags: `--transport {stdio,streamable-http}`, `--host`, `--port`, `--path`, `--version` (`zivo-mcp 1.0.0`). `--transport` overrides `ZIVO_MCP_TRANSPORT`; an unknown transport (for example `sse`) or a non-integer/out-of-range HTTP port fails with a one-line error and non-zero exit code, never a traceback or an accidental HTTP listener. `ZIVO_MCP_PORT` is only read for `streamable-http`, so a stray value does not affect stdio clients.

## Testing

`test_mcp_server.py` (10 tests) starts a fake Zivo HTTP upstream, launches `zivo_mcp.py` as a real stdio subprocess, and drives it with the official MCP SDK `ClientSession` (`initialize`, `tools/list`, `tools/call`, `resources/list`, `resources/read`, `resources/templates/list`, `prompts/list`, `prompts/get`). It covers:

1. Initialize metadata, all 38 tools, descriptions/titles, read-only/destructive/open-world annotations, strict argument schemas, unknown/misspelled argument rejection (`bogus`, `attachments`, `sessionId`) with zero upstream requests, health key filtering, session paging fields (`server_cap`, `capped`), quiz `preview` redaction in `zivo_list_library` (including a spoiler-word search returning zero matches), insights, mastery and profile.
2. `zivo_chat` request shaping (session id, `speak:false`, reasoning effort/Auto, attachments, edit-and-reask), diagram field preservation (`diagram`, `diagram_engine`, `diagram_job`, `diagram_recovery`), audio/speech-timing/unknown-field stripping, inline and explicit uploads with raw bytes verified at the fake upstream, empty-upload 400 error, 503 and non-JSON/empty/`null`-200 error mapping, in-chat quiz answers, code review and review queue/summary/answer/grade validation, profile update (blank optional fields omitted, 800-char `about` accepted, 801 rejected, blank-only rejected), memories add/delete (240-char cap), and writing coach read/analyze. Every validation failure exercised in the tests asserts no upstream request was made, including invalid enum/value combinations, limits, unknown arguments, `edit_message_id` without `session_id`, and `edit_message_id` combined with `attachment_ids` / `attachment_paths`; invalid multi-file inline paths are rejected before the first upload.
3. All 11 resources plus the `zivo://sessions/{session_id}` template (including quiz-preview redaction in `zivo://library`), and all 7 prompts rendered with arguments, numeric clamping and a readable invalid-integer error.
4. Optional Streamable HTTP transport end-to-end (`initialize`, `tools/list`, `tools/call`, `resources/list`) against a real loopback subprocess.
5. Non-loopback HTTP binding refusal without `ZIVO_MCP_ALLOW_REMOTE=1`, and refusal without `ZIVO_MCP_ALLOWED_HOSTS`.
6. Invalid `ZIVO_MCP_TRANSPORT=sse`, non-integer `ZIVO_MCP_PORT=abc` and out-of-range port `70000` failing with readable non-zero exits and no traceback.
7. Local upload size cap enforced before any HTTP call (`ZIVO_MCP_MAX_UPLOAD_MB=1` rejects a 1 MB + 1 byte file with zero upstream requests).
8. Unreachable upstream (`127.0.0.1:9`) returning readable tool errors that mention `ZIVO_MCP_URL`.
9. `zivo_base_url()` environment precedence (`ZIVO_MCP_URL` over `ZIVO_URL`, default `https://zivo.fyi`), trailing-slash trimming, path prefixes and rejection of non-http(s), query/fragment, credential, whitespace and hostless URLs.
10. In-process CLI/env defaults: `ZIVO_MCP_TRANSPORT` case folding and empty fallback, `ZIVO_MCP_PORT` env vs `--port` precedence, range checks and invalid-value errors.

Run it alone or as part of the full suite:

```bash
.venv/bin/python -m unittest test_mcp_server -v
.venv/bin/python -m unittest test_live_listening test_history_db test_review_scheduler test_review_ledger test_learning_blocks test_file_ingest test_visual_guard test_doc_retrieval test_web_research test_tutor_harness test_writing_coach test_speech_timing test_public_site test_mcp_server
```

The MCP test uses only the MCP SDK and Python stdlib; it needs no Pi, Postgres, Chrome or network access.
