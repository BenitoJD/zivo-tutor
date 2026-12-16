# Zivo — a voice-first personal tutor

**Talk to Zivo. She explains simply, asks you back, quizzes you, and draws the idea when a picture helps.**

Zivo is a personal, single-learner AI tutor that runs locally on a Mac. The interface is deliberately minimal: a white page, black text, one blue ocean orb, and no timers. Tap the orb, speak your question, and Zivo answers out loud. In **voice mode**, the page becomes an obsidian, transcript-visible workspace inspired by ChatGPT voice: a luminous **Moon-tide** orb floats above a dark pill with `+`, `Type`, a mic and a blue stop. Normal chat stays white.

![Zivo home — ink question, one blue ocean orb: the Tide Lens](docs/screenshots/home.png)

## What works

- **Voice mode — dark, transcript-visible, no detached Listening screen** — tap the orb and Zivo opens a dark voice workspace rather than a black orb-only overlay. The conversation stays visible (or the welcome headline turns white before the first turn), and a luminous 96 px Moon-tide orb floats bottom-centre above a dark pill: **+**, **Type**, **mic**, and a bright blue **stop (×)**. Listening → thinking → speaking → voice idle all use the same floating orb. The dark workspace persists after the reply, ready for a follow-up, until you exit with the blue stop, Escape, or by clicking/typing in **Type** (or the + attachment). If you cancel before a reply, the light welcome returns; after a conversation the transcript stays, now on the normal white chat. Typed messages still send from the standard light composer.
- **Real conversation** — Zivo teaches one thing at a time, gives an example, and checks understanding with a misconception-based quick-check MCQ when a good one exists. No quiz spam: many plain factual answers need none.
- **Premium composer** — a luminous floating light pill: layered soft shadow + blue ambient haze, living focus halo, a recessed tactile attach button, SVG send button that wakes into a glossy black circle as soon as there is text, and the Tide Lens seated as a **full-bleed glass bead** at the right — no white moat, no ring at rest. In voice mode the same composer becomes the dark voice pill described above.

![Premium composer — glass pill with focus halo, active send arrow, and the full-bleed Tide Lens bead](docs/screenshots/composer.png)

- **The Tide Lens (always-visible orb)** — normal chat gets one lit sapphire-glass lens: a single fixed upper-left soft key, a deep saturated cobalt shadow mass (`55% of the face), one neutral pearl softbox reflection, one slow internal tide arc, and a thin directional rim dying to a dark hairline seat. Voice mode swaps the palette in-shader (`uLight`) to the **Moon-tide** orb: luminous periwinkle and pearl-white, same geometry and one fixed light, floating on obsidian with a soft blue-white aura. The orb owns the blue: the headline is ink, hint chrome is muted, and the period in **zivo.** is a 9 px micro-lens. Supersampled at DPR 1/2/3 with analytic AA; reduced motion freezes the composed frame. Full record: [docs/orb_tide_lens.md](docs/orb_tide_lens.md).
- **Gradual reply reveal** — while Zivo's Kokoro audio plays, her reply appears word by word, synced to the audio clock (250 ms reading-speed fallback). Blocks and the Play/reasoning actions stay hidden until the reveal finishes. In voice mode the transcript and floating orb stay in the dark workspace throughout.
- **Voice controls** — while listening the mic button toggles mute (the recorder track is disabled, aura dims, aria-pressed updates), and the orb or blue stop ends recording. Thinking keeps the orb lit but disabled; the blue stop aborts it quietly. Speaking can be stopped with the blue stop; Escape also exits voice mode.
- **Responsive from 280 px folds to 3440 px ultrawides** — fluid layout plus intentional compact tiers: short-height desk windows and laptops (≤700 px), landscape phones / tiny portrait screens / 200–300% zoom (≤560 px), extreme 400% zoom (≤300 px) and folded narrow phones (≤340 px). Landscape keeps the transcript visible above a 64 px voice orb; portrait keeps 170 px hero and 86 px voice orb; desktop keeps 96 px. Safe-area insets for notches and home indicators, 100dvh, interactive-widget keyboard resizing, a visualViewport keyboard offset, live rotation, dynamic dark theme-color, long multi-line input, wrapping upload chips, long-file-name truncation and 320 px toasts are all covered. Verified by `qa_responsive.js`: **151/151** checks over 41 viewports and 25 transcript sizes.
- **Pi token/cache accounting** — the illustrator's tokens and cache hits are now integrated: JSON-mode usage parsing, per-job `usage`/`cache` fields, `[pi] job … tokens …` logs, `/api/cache_stats.pi` and `/api/health.pi_cache`. See the caching section and [harness/README.md](harness/README.md).
- **Quality-first reasoning — no LLM budget** — there is **no output-token cap**: every call uses DeepSeek V4.1 Flash's 384k output ceiling, and every substantive question runs at **maximum reasoning effort** (`max`) so Zivo can think as deeply as the model permits. Only pure greetings use `low`; `REASONING_EFFORT` or a request-level `reasoning_effort` can still override. The chosen level is shown beside “Play answer”. Prompt caching stays for cost/latency — never as a quality cap. Set `ZIVO_MAX_OUTPUT` only if you ever deliberately want a ceiling.
- **No time limit** — no timers, no fixed question count, no deadlines. Stop and return whenever.
- **No phantom scroll** — light welcome and short exchanges fit the viewport exactly: an empty `#thread` reserves no composer padding, so there is no scrollbar until a conversation genuinely fills more than the screen. Voice-mode listening from welcome is also exactly one viewport; the transcript scrolls only when it really overflows (verified by `qa_scroll_guard.js` and the voice QA).
- **Inline learning blocks** — optional quick-check MCQ (four options, answer index 0–3, explanation naming the tempting trap) and an inline 480×300 SVG diagram, parsed and validated server-side before TTS or DOM. Raw marker/JSON/SVG can never reach speech; malformed or unsafe blocks never render. Dark voice mode styles quiz/diagram cards for the dark workspace.
- **Pi diagram illustrator** — diagrams are not one-shot LLM layout attempts anymore. Zivo's rough SVG is handed to the **Pi coding-agent harness** (https://pi.dev), which redesigns it with a house art-direction skill, renders it with headless Chrome, runs a geometry checker and looks at its own preview before writing the final SVG. The final artifact is validated by the app before display. See below.
- **Uploads** — PDF, DOCX, TXT/MD/CSV/JSON/HTML and images (OCR). A `+` button in the composer uploads through `/api/upload`; attachment chips show progress and ready states. The full extracted text (up to 200k chars per file; up to 1.2M chars across six files in a turn) is injected into the next chat turn with the filename, so answers can cite the actual material.

![Pi-illustrated diagram — stack vs queue: two tinted panels, 21+ unit typography, arrows, one-glance reading path](docs/screenshots/pi-diagram.png)

## Voice mode gallery — inspired by ChatGPT voice

![Voice mode listening — dark welcome, the luminous Moon-tide orb floating above the dark pill with +, Type, mic and blue stop](docs/screenshots/voice-mode-listening.png)

![Voice mode thinking — Z thinking deeply in the dark transcript while the orb stays put](docs/screenshots/voice-mode-thinking.png)

![Voice mode speaking — transcript visible, orb floating, word-by-word reveal](docs/screenshots/voice-mode-speaking.png)

![Voice mode idle after the reply — dark workspace waits for the next spoken turn](docs/screenshots/voice-mode-idle.png)

![Exited to normal chat — transcript intact, light page, Tide Lens back inside the composer](docs/screenshots/voice-mode-exited.png)

<img src="docs/screenshots/voice-mode-mobile.png" width="330" alt="Zivo voice mode at 390 px, 3× Retina: Moon-tide orb floating above the dark pill with +, Type, mic and blue stop">

## Responsive across devices

The same page is tested from a 280×653 folded phone to a 3440×1440 ultrawide, including landscape phones (480×320, 568×320, 667×375, 844×390, 932×430), tablets and split view (600×960 → 1180×820, including a short 768×600 window), laptops with browser-chrome heights (1280×650, 1366×650, 1440×700), 4K/ultrawide, and 200–400% zoom (720×450, 640×360, 480×270, 320×225). Short landscape and tiny portrait screens switch to a compact header, compact welcome/hero, 64 px Moon-tide orb and tighter pill/thread padding so transcript + orb + controls all fit; folded 280 px phones get a tighter pill with a 44 px orb and one-line placeholder. Safari/Chrome mobile get safe-area padding, dynamic-viewport fallbacks, keyboard offset and live orientation handling.

![Landscape phone home — 568×320 compact header, hero, headline and pill with zero scroll](docs/screenshots/responsive-landscape-home.png)

![Landscape phone dark voice mode — 568×320 listening with the 64 px Moon-tide orb and dark pill](docs/screenshots/responsive-landscape-listening.png)

![Landscape phone dark voice transcript — content, MCQ, orb and controls all fit at 568×320](docs/screenshots/responsive-landscape-transcript.png)

![Folded 280 px phone — compact pill, one-line placeholder and upload chip with long filename](docs/screenshots/responsive-fold-upload.png)

<img src="docs/screenshots/responsive-fold-home.png" width="250" alt="Zivo home on a 280×653 folded phone">
<img src="docs/screenshots/responsive-phone-320-listening.png" width="250" alt="Zivo dark voice listening on a 320×480 phone">
<img src="docs/screenshots/responsive-rotation-landscape.png" width="380" alt="Zivo dark voice transcript after live rotation to 844×390 landscape">

## Diagram illustrator: the Pi harness in Zivo

https://pi.dev is a minimal, extensible terminal coding-agent harness. Zivo uses it for the one thing a single LLM call is bad at: designing a diagram while actually looking at the result and fixing layout mistakes.

Flow for a turn that calls for a diagram:
1. The chat model writes the explanation + quick-check MCQ plus a rough SVG content draft (fallback if the illustrator is unavailable).
2. `/api/chat` returns immediately with `diagram_engine: "pi-pending"` and a `diagram_job` id; the reply is spoken while the illustrator starts in a background thread. The chat shows a quiet **“Illustrator is sketching this diagram…”** placeholder card in the diagram slot.
3. `diagram_harness.py` runs `pi --mode json` (non-interactive, sessionless) with only `read,write,edit,bash` tools in the fixed, serialized `harness/work/current` workspace, `--no-session`, no MCP/extensions, and the local `diagram-design` skill. It receives the learner question, Zivo's explanation, the quiz context and the rough SVG in `request.md`. Pi's JSON event stream is parsed for assistant token usage (input, output, reasoning, cache read/write) and final text, then recorded and logged.
4. Pi writes `diagram.svg`, runs `harness/skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png` (validate + real Chrome geometry + preview image), reads `preview.png` to inspect its own design, and iterates until clean. Output is a flat, editorial 480×300 SVG: ink/cobalt/amber palette, 21-unit minimum type, 4–7 labelled elements, one idea.
5. The backend validates the SVG again with `learning_blocks.validate_diagram` (no scripts, no `<style>`, no external refs, safe attributes only). The frontend polls `GET /api/diagram_job?id=…` for as long as the illustrator needs (no practical time budget) and swaps the placeholder for the premium SVG. On failure or a server-restart/expired job it falls back to a valid rough SVG or removes the card. The job response includes Pi's `usage` and `cache` totals; the server logs `[pi] job … tokens input=… cacheRead=… output=… reasoning=… hit=…%`, and `GET /api/cache_stats` / `GET /api/health` expose the aggregate.

Config: `ZIVO_PI_DIAGRAM=0` disables the illustrator (raw LLM diagrams only); `ZIVO_PI_THINKING=max` (default, the highest Pi level — quality is the only priority); `ZIVO_PI_TIMEOUT=0` (default: no timeout at all — set seconds only if you want a hard ceiling); `ZIVO_PI_MODEL` / `ZIVO_PI_PROVIDER` default to `deepseek-v4.1-flash` on Pi's built-in `opencode-go` provider. The prompt gives the illustrator no token, time or tool-call budget and tells it to keep revising until the result is gallery-worthy. The wrapper reads the local OpenCode Go key from `~/.local/share/opencode/auth.json` and passes it to Pi as `OPENCODE_API_KEY` in the child environment — never written to disk.

Measured under quality-first settings (Pi thinking=max, no timeout, no-budget brief): a full stack-vs-queue illustration benchmark completed valid at **429 s** (thinking=max, several self-review passes); Pi may take longer whenever quality requires. The chat reply and voice never wait for it: the illustration job is asynchronous. A live end-to-end audit through the running API (`/api/chat` → `pi-pending` → `/api/diagram_job`) was ready in **287.9 s**: raw 824-char fallback vs a distinct **3,411-char** Pi-refined SVG (6 text, 24 shapes; validator and checker both pass, 0 errors). Pi reported **input 624,550 / cacheRead 190,720 / cacheWrite 0 / output 36,870 / reasoning 32,436 tokens, cache hit 23.4% across its tool loop, $0.11638** — returned in the job's `usage`/`cache`, logged as `[pi] job … tokens input=624550 cacheRead=190720 cacheWrite=0 output=36870 reasoning=32436 hit=23.4%` and exposed in `/api/health.pi_cache`. Main-model latency is provider-dependent; with every substantive turn at max reasoning, the live QA voice turn began speaking after ~15 s and the typed upload answer arrived in ~24 s. The geometry gate rejects tiny labels, overlapping/crossing text, out-of-viewBox shapes; its own 13 tests cover good and deliberately broken fixtures.

## Stack

- **Listening:** NVIDIA Parakeet Unified English 0.6B (Q8_0 GGUF) through transcribe.cpp 0.6.0 + Metal dylibs in `tcpp/`, transcribed locally.
- **Thinking:** DeepSeek V4.1 Flash via OpenCode Go, streaming SSE, quality-first maximum reasoning (no output cap; low only for greetings) with automatic prompt-prefix caching.
- **Diagram illustrator:** Pi coding-agent harness 1.10.0 (`@earendil-works/pi-coding-agent`) running OpenCode Go DeepSeek in a fixed, serialized workspace (`harness/work/current`) with the repo's diagram-design skill + checker. Invoked with `--thinking max`, `--mode json`; token and prompt-cache usage are parsed, logged and returned per job.
- **Speech:** Kokoro-82M v1.0 ONNX (`kokoro-onnx`) with the small voices file.
- **Server:** Python 3.11 standard-library `ThreadingHTTPServer` — no web framework; background daemon threads for Pi diagram jobs.
- **Frontend:** one self-contained `web/index.html` (WebGL orb, CSS, vanilla JS) + `web/upload.js`, `web/upload.css`. No build step.

## Run it

Requirements: macOS on Apple Silicon, Python 3.11, `ffmpeg`, `pdftotext`/`pdftoppm` (poppler) and `tesseract` (eng) for PDF/OCR uploads, plus **Node.js ≥ 22.19** for the Pi diagram illustrator. This prototype expects the local model files in the Hugging Face cache; adjust paths in `tutor_app.py` if yours differ.

The expected local model files are:
- `~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf`
- `~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*/onnx/model_quantized.onnx`
- `voices-small.npz` in the repo root (committed).

```bash
cd zivo-tutor
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Pi diagram illustrator (Node ≥ 22.19; node_modules is git-ignored)
cd harness && npm install --ignore-scripts --no-audit --no-fund && cd ..
PORT=8787 .venv/bin/python tutor_app.py
# open http://127.0.0.1:8787
```

The DeepSeek key is read at runtime from `~/.local/share/opencode/auth.json` (`opencode-go` key) for both the tutor and Pi. Nothing is hard-coded in the repo. No login, telemetry or cloud storage; only model calls leave the machine, and Pi's diagram sessions are local, five-tool coding sessions in `/tmp`.

## API

`POST /api/chat`

```json
{ "session_id": "...", "text": "Why does ice float?", "attachments": ["attachment-id"] }
```

or `{ "session_id": "...", "audio_b64": "...", "mime": "audio/webm" }`. `attachments` is optional; `text` can be empty when attachments are present.

Response contains `reply` (clean spoken text), `audio_b64` (WAV), `transcript`, `quiz` (`null` or `{question, options[4], answer: 0-3, explanation}`), `diagram` (`null` or SVG string; when `pi-pending`, this is the rough fallback if valid), `diagram_engine` (`"llm"`, `"pi-pending"`, or `null`), `diagram_job` (job id or `null`), `reasoning_effort` (`max` for substantive questions, `low` only for greetings, unless overridden), `reasoning_why`, `timings`, `usage`.

`GET /api/diagram_job?id=<job-id>` → `{ok, id, status: "pending"|"ready"|"failed", diagram, engine, error, elapsed, usage, cache}`. When `ready`, `diagram` is the Pi-refined, validator-approved SVG; `cache` is `{input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, reasoning_tokens, total_tokens, cache_hit_rate, cost_usd}` for Pi's assistant turns (or `null` if the job never reached Pi). Jobs live in memory for 24 hours; the frontend polls until ready/failed; a restart loses pending jobs and returns 404 (the frontend then falls back).

`POST /api/upload`

```json
{ "filename": "notes.pdf", "mime": "application/pdf", "b64": "<base64>" }
```

Returns `{ok:true, id, filename, chars, preview, truncated, format}`. Uploads are held in memory for 6 hours (max 6 used per chat turn; 20 MB raw per file; 200k extracted chars stored; up to 200k per-file / 1.2M total chars sent as context — i.e. six full extracted files). Error responses are `{ok:false, error}`.

`GET /api/health` returns active ASR/LLM/TTS names, reasoning mode (`quality-first`), upload availability, `pi_diagram`, the main model `cache` snapshot and the Pi `pi_cache` aggregate. `GET /api/cache_stats` returns the main model totals plus a `pi` object (`calls, input/cache-read/cache-write/output/reasoning/total tokens, aggregate `cache_hit_rate`, `cost_usd`, `last`, `cache_scope: "zivo-pi-diagram-cache"`). `/upload.js` and `/upload.css` are served as static assets.

## The learning loop

```
ask → Zivo explains simply → example → quick check (MCQ) + Pi-illustrated diagram →
you answer back → she finds the gap → explains differently → you prove it
```

The pedagogy contract and worked MCQ/diagram examples are in [`docs/learning_quality.md`](docs/learning_quality.md). The Tide Lens material, optical sizes, state/motion system, accessibility and measured QA are in [`docs/orb_tide_lens.md`](docs/orb_tide_lens.md); the 108-voice process that produced it is in [`docs/orb_design_council.md`](docs/orb_design_council.md) (8 live specialist sub-agents + 100 independent design-agent calls; the harness caps live sub-agents at 8). Earlier orb iterations are preserved in git history. The diagram illustrator's art direction lives in [`harness/skills/diagram/SKILL.md`](harness/skills/diagram/SKILL.md), [`harness/prompts/diagram_artist.md`](harness/prompts/diagram_artist.md) and `harness/skills/diagram/references/`.

## Prompt caching & token efficiency

OpenCode Go's DeepSeek endpoint caches unchanged prompt prefixes automatically and reports hits in `usage.prompt_tokens_details.cached_tokens` (also `usage.opencode.tokens.cache_read`). Cache scope is the `x-opencode-session` header. What Zivo now does:

- **Byte-stable system prefix** — the tutor policy + quiz/diagram contract are one static block at the very start of every request. No time, session id, model name, or dynamic context is mixed into it, so every call can reuse it.
- **One cache scope for the single learner** — `LLM_CACHE_SCOPE = zivo-tutor-main-cache` (`ZIVO_LLM_CACHE_KEY`). That means even a brand-new chat hits the cached system prefix, not just the second turn of one session.
- **Append-only history** — prior user/assistant messages are never rewritten or reordered; only a new tail is added. The provider caches on exact prefix, so earlier turns stay cache-resident as a conversation grows.
- **Full diagram memory** — assistant history keeps the complete validated SVG, the explanation, the validated quiz and a short description note, so follow-ups can see exactly what was drawn. Earlier token-saving compaction of diagrams is gone; prompt caching makes the extra context cheap.
- **Quality-first effort, no cap** — all substantive questions run at `max` reasoning with the model's 384k output ceiling; only greetings use `low`. There is no low-effort downgrade to save tokens and no doubling budget; a retry happens only if the provider returns no text at the ceiling. Prompt caching is kept because it lowers cost/latency without touching quality.
- **Generous inputs** — uploaded documents are extracted up to 200k chars/file and sent in full (up to 1.2M chars per turn across six files); they enter once in the cached prefix. Extraction/file-size limits are safety guards, not LLM budget.

### Measured on the live server

```
turn 1  prompt 1029  cached    0  uncached 1029   0.0% hit   (cold after restart)
turn 2  prompt 1087  cached 1024  uncached   63  94.2% hit
turn 3  prompt 1191  cached 1024  uncached  167  86.0% hit
turn 4  prompt 1313  cached 1152  uncached  161  87.7% hit
fresh session after warm scope: prompt 1029  cached 1024  → 99.5% hit
```

After the quality-first restart (back-to-back max-reasoning turns): cold 1,049 prompt / **0** cached → 1,941 / **1,024** cached (**52.8%**) → 2,890 / **1,920** cached (**66.4%**). The cached prefix is the static system block; as history/tool context grows, the uncached tail grows. A short quality-first turn during the Pi audit hit 1,052 prompt / 1,024 cached (**97.3%**).

Every `/api/chat` response now includes `cache: {prompt_tokens, cached_tokens, uncached_tokens, cache_hit_rate, completion_tokens, reasoning_tokens}`; the server logs `[cache] prompt=… cached=…`; `GET /api/cache_stats` returns aggregate hit rate; `/api/health` includes the snapshot. Run `python3 cache_probe.py` to reproduce a 4-turn probe.

### Pi illustrator caching & token accounting

- `harness/agent/models.json` pins the `opencode-go` header `x-opencode-session: zivo-pi-diagram-cache` while keeping Pi's built-in model catalog/auth; all Pi illustration sessions share one prompt-cache scope.
- The illustrator's working directory is a stable path (`harness/work/current`) and jobs are serialized with a lock, so Pi's base system prompt/base directory stays identical across runs. `request.md` is the only dynamic part. Work files are cleaned after each job.
- **Header/pin verified directly:** two consecutive short `--mode json` Pi calls using the real agent dir, diagram skill and brief reported `input: 54, cacheRead: 4,096` each — **4,096 of 4,150 prompt tokens cached (98.7% hit)** — with output 144/124 and both exit 0. An earlier cold smoke before/after pinning the header showed input 1,596 / cacheRead 0 → input 60 / cacheRead **1,536**. So the tracked header really is applied by Pi, not just documented.
- **Per-run observability:** every Pi invocation in the app now runs with `--mode json`; the wrapper aggregates assistant `message_end` usage across all turns (including tool loops) into `usage` + `cache`, logs the totals on completion (`[pi] job … tokens input=… cacheRead=… cacheWrite=… output=… reasoning=… hit=…%`), returns them on `/api/diagram_job` and folds them into the per-process `/api/cache_stats.pi` / `/api/health.pi_cache` aggregates.
- **Live illustration audit (2026-12-16, max thinking):** a real `/api/chat` → `/api/diagram_job` pass completed in `287.9 s`. Log: `[pi] job e4fbaadbea864adf ready in 287.9s | tokens input=624550 cacheRead=190720 cacheWrite=0 output=36870 reasoning=32436 hit=23.4%`. The job returned `usage` (raw Pi totals) and `cache` (input 624,550, cache_read 190,720, cache_write 0, output 36,870, reasoning 32,436, total 852,140, hit 23.4%, $0.11638); `/api/health.pi_cache` reported the same totals with `cache_scope: "zivo-pi-diagram-cache"`. Its 190,720 cache-read tokens prove cache reuse in the real tool loop; the 23.4% hit reflects many growing tool turns (each adds uncached context), while short turns reuse 98.7% of the static prefix. Pi's final SVG was 3,411 chars (6 labels, 24 shapes), geometrically clean; raw fallback was only 824 chars.
- Each illustration is still a fresh, sessionless context — no conversation state or secret from other chats is sent to Pi; only the request brief, explanation, quiz context and rough SVG.

Provider-side cache TTL/eviction is outside our control: the first call after a cold scope or eviction is full-price, and OpenCode Go bills cache-read tokens at its reduced cache rate. For a future multi-user deployment, give each learner their own cache key — today this is one learner and one local server.

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, prompt, ASR/TTS, quality-first maximum reasoning, `/api/chat`, `/api/upload`, async `/api/diagram_job` |
| `diagram_harness.py` | Runs the Pi diagram illustrator in a serialized fixed workspace; validates its SVG; cache-aware briefs |
| `cache_probe.py` | Four-turn live prompt-cache probe + `/api/cache_stats` output |
| `harness/agent/models.json` | Pi built-in OpenCode Go override: stable `x-opencode-session` prompt-cache scope |
| `harness/package.json`, `package-lock.json` | Pi harness install manifest (`npm install` in `harness/`) |
| `harness/skills/diagram/` | `diagram-design` art-direction skill, archetype blueprints, worked examples |
| `harness/skills/diagram/scripts/` | `check_diagram.py` (structure + real-Chrome geometry + PNG preview), tests + fixtures |
| `harness/prompts/diagram_artist.md` | Pi operating brief: inputs, required write→check→view→fix loop, do-nots |
| `learning_blocks.py` | Parser/validator for optional quiz + diagram blocks; history + prompt fragment |
| `file_ingest.py` | Document/image text extraction for uploads |
| `web/index.html` | The whole minimal frontend: deep Tide Lens + Moon-tide voice orb shader, dark transcript-visible voice mode, controls, reveal, quiz renderer, Pi diagram placeholder + job poll, responsive 280→3440 px tiers, safe areas, keyboard offset and live rotation |
| `web/upload.js`, `web/upload.css` | Self-contained attachment UI (chips, upload, retry, drag-drop) |
| `docs/learning_quality.md` | MCQ/diagram pedagogy, rules, examples, QA checklist |
| `docs/orb_tide_lens.md` | Current orb design record: Tide Lens, Moon-tide voice orb, dark voice workspace, sizes, motion, a11y, QA |
| `docs/orb_design_council.md` | 108-voice orb design council: 8 live specialists + 100 independent agent personas |
| `test_learning_blocks.py`, `test_file_ingest.py` | Unit tests (88 tests total) |
| `cdp_blocks_test.js`, `qa_live_full.js`, `qa_voice_controls.js`, `qa_orb_lens.js`, `qa_scroll_guard.js`, `qa_responsive.js`, `docs/screenshots/` | Headless Chrome QA scripts (blocks, full voice-mode + reveal + upload, Escape/stop/abort/mobile controls, DPR/mobile/reduced-motion orb, no-phantom-scroll, 41-viewport responsive + transcript/rotation/upload stress) and captured states |
| `sample_answer_48k.wav` | Fake-microphone fixture for voice QA |
| `web_app_interview_coach.py`, `web/index_interview_coach.html` | Earlier interview-coach prototype kept for history |

## Tests

```bash
.venv/bin/python -m unittest test_learning_blocks test_file_ingest      # 88 unit tests
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py      # 13 checker tests (Chrome)
# Headless Chrome on :9222 (fake mic flags for voice tests), server on :8787:
node qa_live_full.js                    # 27/27 voice mode + orb + reveal + upload
node qa_voice_controls.js               # 10/10 Escape / blue-stop / abort / mobile dark layout
node qa_orb_lens.js                     # 11/11 DPR1/2/3, mobile, backing, reduced-motion stillness
node qa_scroll_guard.js                 # 8/8 welcome/short chat never scroll; long chat does
node qa_responsive.js                   # 151/151 all-device responsive: 41 viewports home+voice, 25 transcript sizes, long input/toast/keyboard/rotation/upload
node cdp_blocks_test.js --api-only      # /api/chat quiz+diagram contract
CDP_WAIT_MS=220000 DIAGRAM_WAIT_MS=380000 node cdp_blocks_test.js --ui-only  # waits for async Pi SVG, then clicks MCQ
python3 cache_probe.py                  # live prompt-cache hit rates + aggregate stats
```

Latest live runs on Zivo under **quality-first** settings (every substantive turn at max reasoning, 384k model output ceiling, Pi thinking=max with no timeout): **151/151** responsive QA over **41 viewports** (280×653 fold to 3440×1440 ultrawide, landscape phones 480×320→932×430, tablets/split including 768×600, laptops with browser-chrome heights 1280×650/1366×650/1440×700, 200–400% zoom) for home + dark listening and **25 transcript sizes** in light + dark voice idle (long replies, 2 MCQs, Pi-format diagram, 180-char unbroken token); plus long multi-line input at 6 sizes, 320 px long toast, keyboard offset lift, live 390×844→844×390→portrait rotation, and long-filename upload chips on 5 sizes — zero overflow/overlap, **27/27** full live QA on the dark voice-mode build (latest rerun: voice reply speaking after 8.5 s, back to idle at 29.7 s, upload answer in 25.6 s; zero console errors; prior run 15.2 s/71.8 s), **10/10** voice-control QA (Escape and blue-stop cancel listening and restore the light welcome; blue stop during thinking aborts quietly with inflight false; 390×844 @3x mobile dark mode has docW 390, 86 px orb centred at x=195 bottom 741 above pill top 753; zero overflow), **11/11** Tide Lens visual QA (DPR 1/2/3 backing, mobile no-overflow, reduced-motion frames byte-identical) and **8/8** scroll-guard checks (welcome 900/900, 757/757, 844/844; short chat no scroll; long chat scrolls). Pi's quality-first illustration benchmark: valid 480×300 diagram (15 labels, 0 overlaps, 0 box-edge crossings) after 429 s at thinking=max with no timeout. Live Pi token/cache audit: ready in 287.9 s; input 624,550 / cacheRead 190,720 / output 36,870 / reasoning 32,436 / **23.4%** aggregate hit across tool turns / $0.11638; job `usage`+`cache`, `[pi] job … tokens …` log, `/api/health.pi_cache` and `/api/cache_stats.pi` all matched; 3,411-char Pi SVG passed validator+checker vs 824-char raw fallback. Main prompt cache: cold 0 → 1,024/1,941 (52.8%) → 1,920/2,890 (66.4%) as the thread grew; short quality-first turn 1,024/1,052 (97.3%); final post-QA `/api/health` main aggregate 3 calls, 3,226 prompt / 3,072 cached = **95.2%**. Unit/checker: 88/88 + 13/13; earlier **UI 10/10 + API 10/10** blocks QA on the async Pi-illustrated pipeline. Latency is provider-variable and there is no time or token budget; no low-effort downgrade is applied to real questions.

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty — Zivo can be wrong; verify what matters.
