# Zivo — a voice-first personal tutor

**Talk to Zivo. She explains simply, asks you back, quizzes you, and draws the idea when a picture helps.**

Zivo is a personal, single-learner AI tutor that runs locally on a Mac. The interface is deliberately minimal: a white page, black text, one blue ocean orb, and no timers. Tap the orb, speak your question, and Zivo answers out loud.

![Zivo home — ink question, one blue ocean orb: the Tide Lens](docs/screenshots/home.png)

## What works

- **Voice-first chat, no takeover** — tap the ocean orb to talk and tap it again to finish. Recording happens **inline in the composer**: the orb and pill bloom with microphone energy, the placeholder and hint say “Listening…”, and the page stays exactly where you are. Thinking is inline too; only while Zivo speaks does the orb slip into its 92 px dock above the composer. Text input is always there.
- **Real conversation** — Zivo teaches one thing at a time, gives an example, and checks understanding with a misconception-based quick-check MCQ when a good one exists. No quiz spam: many plain factual answers need none.
- **Premium composer** — a luminous floating pill: layered soft shadow + blue ambient haze, living focus halo, a recessed tactile attach button, SVG send button that wakes into a glossy black circle as soon as there is text, and the Tide Lens seated as a **full-bleed glass bead** at the right — no white moat, no ring at rest. The textarea grows with multi-line input on desktop and mobile.

![Premium composer — glass pill with focus halo, active send arrow, and the full-bleed Tide Lens bead](docs/screenshots/composer.png)

- **Gradual reply reveal** — while Zivo's Kokoro audio plays, her reply appears word by word, synced to the audio clock (250 ms reading-speed fallback). Blocks and the Play/reasoning actions stay hidden until the reveal finishes.
- **The Tide Lens (ocean orb)** — one lit sapphire-glass lens, not a glowing fbm blob: a single fixed upper-left soft key, a deep saturated cobalt shadow mass (~55% of the face), one neutral pearl softbox reflection, one slow internal tide arc, and a thin directional rim that dies to a dark hairline seat. It owns the blue: the headline is ink, hint chrome is muted, and the period in **zivo.** is a 9 px micro-lens. At rest a faint tide moves; while you listen its light and a soft aura respond to microphone energy, and the cobalt mass stays deep. Supersampled at DPR 1/2/3 (hero 340–720, composer 320 backing) with analytic AA; reduced motion freezes the composed frame. Full record: [docs/orb_tide_lens.md](docs/orb_tide_lens.md). While Zivo speaks the composer bead leaves its slot and the orb travels to a 92 px dock at the **bottom-centre, just above the composer**, with one trailing aura; the answer stays readable above it.
- **Adaptive reasoning** — DeepSeek V4.1 Flash is called with `reasoning_effort` chosen per question: `low` for short factual questions and plain explain/difference/comparison requests, `high` for why/how/what-happens, multiple questions, math/code and long questions, `max` for technical cues (prove, derive, solve, debug, design, complexity…) and very long/multi-part questions. The chosen level is shown beside “Play answer”. Budgets: low 8k, high 24k, max 40k completion tokens (reasoning + answer); if reasoning ever leaves no answer, it retries once at 2×.
- **No time limit** — no timers, no fixed question count, no deadlines. Stop and return whenever.
- **No phantom scroll** — the welcome screen and ordinary short exchanges fit the viewport exactly: an empty `#thread` reserves no composer padding, so there is no scrollbar until a conversation genuinely fills more than the screen. Once the thread really overflows, normal page scrolling takes over (verified by `qa_scroll_guard.js`).
- **Inline learning blocks** — optional quick-check MCQ (four options, answer index 0–3, explanation naming the tempting trap) and an inline 480×300 SVG diagram, parsed and validated server-side before TTS or DOM. Raw marker/JSON/SVG can never reach speech; malformed or unsafe blocks never render.
- **Pi diagram illustrator** — diagrams are not one-shot LLM layout attempts anymore. Zivo's rough SVG is handed to the **Pi coding-agent harness** (https://pi.dev), which redesigns it with a house art-direction skill, renders it with headless Chrome, runs a geometry checker and looks at its own preview before writing the final SVG. The final artifact is validated by the app before display. See below.
- **Uploads** — PDF, DOCX, TXT/MD/CSV/JSON/HTML and images (OCR). A `+` button in the composer uploads through `/api/upload`; attachment chips show progress and ready states. The extracted text (capped to a context-sized excerpt) is injected into the next chat turn with the filename, so answers can cite the actual material.

![Pi-illustrated diagram — stack vs queue: two tinted panels, 21+ unit typography, arrows, one-glance reading path](docs/screenshots/pi-diagram.png)

![Inline listening — the Tide Lens blooms in the composer, placeholder and hint say Listening…, and the page stays put](docs/screenshots/listening.png)

![Inline thinking — Zivo thinking deeply in the thread while the composer orb holds the light](docs/screenshots/listening-thinking.png)

![Zivo speaking — text revealing gradually, the Tide Lens docked bottom-centre above the composer](docs/screenshots/speaking.png)

<img src="docs/screenshots/mobile.png" width="320" alt="Zivo at 390px, 3× Retina: the Tide Lens hero orb and 46px composer bead, no horizontal overflow">

## Diagram illustrator: the Pi harness in Zivo

https://pi.dev is a minimal, extensible terminal coding-agent harness. Zivo uses it for the one thing a single LLM call is bad at: designing a diagram while actually looking at the result and fixing layout mistakes.

Flow for a turn that calls for a diagram:
1. The chat model writes the explanation + quick-check MCQ plus a rough SVG content draft (fallback if the illustrator is unavailable).
2. `/api/chat` returns immediately with `diagram_engine: "pi-pending"` and a `diagram_job` id; the reply is spoken while the illustrator starts in a background thread. The chat shows a quiet **“Illustrator is sketching this diagram…”** placeholder card in the diagram slot.
3. `diagram_harness.py` starts `pi --mode` (print) with only `read,write,edit,bash` tools, a temp working directory, `--no-session`, no MCP/extensions, and the local `diagram-design` skill. It receives the learner question, Zivo's explanation, the quiz context and the rough SVG in `request.md`.
4. Pi writes `diagram.svg`, runs `harness/skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png` (validate + real Chrome geometry + preview image), reads `preview.png` to inspect its own design, and iterates until clean. Output is a flat, editorial 480×300 SVG: ink/cobalt/amber palette, 21-unit minimum type, 4–7 labelled elements, one idea.
5. The backend validates the SVG again with `learning_blocks.validate_diagram` (no scripts, no `<style>`, no external refs, safe attributes only). The frontend polls `GET /api/diagram_job?id=…` and swaps the placeholder for the premium SVG. On failure/timeout it falls back to a valid rough SVG or removes the card.

Config: `ZIVO_PI_DIAGRAM=0` disables the illustrator (raw LLM diagrams only); `ZIVO_PI_THINKING=low` (default) — high/medium makes richer but much slower passes; `ZIVO_PI_TIMEOUT=210`; `ZIVO_PI_MODEL` / `ZIVO_PI_PROVIDER` default to `deepseek-v4.1-flash` on Pi's built-in `opencode-go` provider. The wrapper reads the local OpenCode Go key from `~/.local/share/opencode/auth.json` and passes it to Pi as `OPENCODE_API_KEY` in the child environment — never written to disk.

Measured: with Pi thinking=low the diagram illustrator took roughly 45–180 s in observed runs while the main reply/voice ran independently; the chat reply itself no longer waits for it. Main-model latency is provider-dependent (about 20–80 s at high/low in observed runs); the thinking state has no timer. The geometry gate rejects tiny labels, overlapping/crossing text, out-of-viewBox shapes; its own 13 tests cover good and deliberately broken fixtures.

## Stack

- **Listening:** NVIDIA Parakeet Unified English 0.6B (Q8_0 GGUF) through transcribe.cpp 0.6.0 + Metal dylibs in `tcpp/`, transcribed locally.
- **Thinking:** DeepSeek V4.1 Flash via OpenCode Go, streaming SSE, adaptive reasoning effort.
- **Diagram illustrator:** Pi coding-agent harness 1.10.0 (`@earendil-works/pi-coding-agent`) running OpenCode Go DeepSeek in a temp workspace with the repo's diagram-design skill + checker.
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

Response contains `reply` (clean spoken text), `audio_b64` (WAV), `transcript`, `quiz` (`null` or `{question, options[4], answer: 0-3, explanation}`), `diagram` (`null` or SVG string; when `pi-pending`, this is the rough fallback if valid), `diagram_engine` (`"llm"`, `"pi-pending"`, or `null`), `diagram_job` (job id or `null`), `reasoning_effort` (`low|high|max`), `reasoning_why`, `timings`, `usage`.

`GET /api/diagram_job?id=<job-id>` → `{ok, id, status: "pending"|"ready"|"failed", diagram, engine, error, elapsed}`. When `ready`, `diagram` is the Pi-refined, validator-approved SVG. Jobs live in memory for 15 minutes; a restart loses pending jobs (the frontend then falls back).

`POST /api/upload`

```json
{ "filename": "notes.pdf", "mime": "application/pdf", "b64": "<base64>" }
```

Returns `{ok:true, id, filename, chars, preview, truncated, format}`. Uploads are held in memory for 6 hours (max 6 used per chat turn; 20 MB raw per file; 80k extracted chars stored; 40k per-file / 100k total chars sent as context). Error responses are `{ok:false, error}`.

`GET /api/health` returns active ASR/LLM/TTS names, reasoning mode, upload availability and `pi_diagram`. `/upload.js` and `/upload.css` are served as static assets.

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
- **Compact diagram memory** — assistant history no longer carries the 3–5 KB raw SVG every turn. It stores the explanation, the validated quiz (needed for follow-ups) and a short `[Diagram shown to the learner: title/description …]` note (~250 chars instead of ~3.7 KB). Saves roughly 500–1,200 prompt tokens per diagram turn while Zivo still remembers what she drew. The actual inline SVG is still rendered and validated.
- **One LLM call + deterministic routing** — effort is chosen by a cheap local rule (no classifier call), budgets don't reserve tokens unless used, and a retry only happens if reasoning consumed the whole budget and left no answer. Plain explanations now run at `low` (observed ~20–46 s vs ~90–300 s at high), with `high`/`max` reserved for why/how and technical work.
- **Capped inputs** — uploaded documents are excerpted (40k chars/file, 100k per message) and entered once in the cached prefix, instead of resending unlimited raw files.

### Measured on the live server

```
turn 1  prompt 1029  cached    0  uncached 1029   0.0% hit   (cold after restart)
turn 2  prompt 1087  cached 1024  uncached   63  94.2% hit
turn 3  prompt 1191  cached 1024  uncached  167  86.0% hit
turn 4  prompt 1313  cached 1152  uncached  161  87.7% hit
fresh session after warm scope: prompt 1029  cached 1024  → 99.5% hit
```

Every `/api/chat` response now includes `cache: {prompt_tokens, cached_tokens, uncached_tokens, cache_hit_rate, completion_tokens, reasoning_tokens}`; the server logs `[cache] prompt=… cached=…`; `GET /api/cache_stats` returns aggregate hit rate; `/api/health` includes the snapshot. Run `python3 cache_probe.py` to reproduce a 4-turn probe.

### Pi illustrator caching

- `harness/agent/models.json` pins the `opencode-go` header `x-opencode-session: zivo-pi-diagram-cache` while keeping Pi's built-in model catalog/auth; all Pi illustration sessions share one prompt-cache scope.
- The illustrator's working directory is now a stable path (`harness/work/current`) and jobs are serialized with a lock, so Pi's base system prompt/base directory stays identical across runs. `request.md` is the only dynamic part. Work files are cleaned after each job.
- In a two-run Pi smoke test before/after the pinned header: first run input 1,596 tokens / cache read 0 → after pin, input 60 tokens + **1,536 cache-read tokens** per request. (The real illustration prompt is larger; this shows the static prefix is reusable.)
- Each illustration is still a fresh, sessionless context — no conversation state or secret from other chats is sent to Pi; only the request brief, explanation, quiz context and rough SVG.

Provider-side cache TTL/eviction is outside our control: the first call after a cold scope or eviction is full-price, and OpenCode Go bills cache-read tokens at its reduced cache rate. For a future multi-user deployment, give each learner their own cache key — today this is one learner and one local server.

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, prompt, ASR/TTS, adaptive reasoning, `/api/chat`, `/api/upload`, async `/api/diagram_job` |
| `diagram_harness.py` | Runs the Pi diagram illustrator in a serialized fixed workspace; validates its SVG; cache-aware briefs |
| `cache_probe.py` | Four-turn live prompt-cache probe + `/api/cache_stats` output |
| `harness/agent/models.json` | Pi built-in OpenCode Go override: stable `x-opencode-session` prompt-cache scope |
| `harness/package.json`, `package-lock.json` | Pi harness install manifest (`npm install` in `harness/`) |
| `harness/skills/diagram/` | `diagram-design` art-direction skill, archetype blueprints, worked examples |
| `harness/skills/diagram/scripts/` | `check_diagram.py` (structure + real-Chrome geometry + PNG preview), tests + fixtures |
| `harness/prompts/diagram_artist.md` | Pi operating brief: inputs, required write→check→view→fix loop, do-nots |
| `learning_blocks.py` | Parser/validator for optional quiz + diagram blocks; history + prompt fragment |
| `file_ingest.py` | Document/image text extraction for uploads |
| `web/index.html` | The whole minimal frontend: Tide Lens WebGL orb, inline voice recording/thinking, speaking dock, gradual reveal, quiz renderer, Pi diagram placeholder + job poll |
| `web/upload.js`, `web/upload.css` | Self-contained attachment UI (chips, upload, retry, drag-drop) |
| `docs/learning_quality.md` | MCQ/diagram pedagogy, rules, examples, QA checklist |
| `docs/orb_tide_lens.md` | Current orb design record: Tide Lens material, optical sizes, motion, a11y, QA |
| `docs/orb_design_council.md` | 108-voice orb design council: 8 live specialists + 100 independent agent personas |
| `test_learning_blocks.py`, `test_file_ingest.py` | Unit tests (88 tests total) |
| `cdp_blocks_test.js`, `qa_live_full.js`, `qa_orb_lens.js`, `qa_scroll_guard.js`, `docs/screenshots/` | Headless Chrome QA scripts (blocks, full voice/reveal/upload, DPR/mobile/reduced-motion orb, scroll/no-phantom-scroll) and captured states |
| `sample_answer_48k.wav` | Fake-microphone fixture for voice QA |
| `web_app_interview_coach.py`, `web/index_interview_coach.html` | Earlier interview-coach prototype kept for history |

## Tests

```bash
.venv/bin/python -m unittest test_learning_blocks test_file_ingest      # 88 unit tests
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py      # 13 checker tests (Chrome)
# Headless Chrome on :9222, server on :8787:
node cdp_blocks_test.js --api-only      # /api/chat quiz+diagram contract
CDP_WAIT_MS=220000 DIAGRAM_WAIT_MS=380000 node cdp_blocks_test.js --ui-only  # waits for async Pi SVG, then clicks MCQ
node qa_live_full.js                    # inline voice (no overlay), orb halo, bottom dock, reveal, upload funnel
node qa_orb_lens.js                     # DPR 1/2/3, 390px mobile, backing resolution, reduced-motion stillness
node qa_scroll_guard.js                 # welcome + short chat never scroll; scroll appears only on real overflow
python3 cache_probe.py                  # live prompt-cache hit rates + aggregate stats
```

Latest live runs on Zivo: **24/24** full live QA on the inline-voice build (WebGL orb live; recording stays inline — no full-screen stage, placeholder “Listening…”, aria “Finish recording”, halo opacity 0.919 at energy 0.968; thinking inline with aria “Zivo is thinking” and the composer orb disabled; speaking hands off to the 92 px dock and back with no duplicate orb; dock centred x=720, orb bottom 646 above composer top 654; every reply word revealed; upload answer; zero console errors), **11/11** Tide Lens visual QA (DPR 1/2/3 backing, 390 px mobile no-overflow, reduced-motion frames hash-identical) and **8/8** scroll-guard checks (welcome, short chat and new chat never scroll; long chat does; 1440×900/757 and 390×844). Earlier passes: **UI 10/10** blocks QA on the async Pi-illustrated pipeline (first reply speaking at 21.7 s, audio done at 81.2 s; Pi SVG arrived asynchronously at 76.4 s after idle — the user reads/answers while the placeholder resolves) and 24/24 pre-orb full QA. Unit/checker: 88/88 + 13/13. Main-model latency is provider-variable; plain explanations route to `low`, cutting a repeated stack-vs-queue reply from ~90–300 s at high to ~20–46 s in observed runs.

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty — Zivo can be wrong; verify what matters.