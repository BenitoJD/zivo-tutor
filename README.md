# Maya — a voice-first personal tutor

**Talk to Maya. She explains simply, asks you back, quizzes you, and draws the idea when a picture helps.**

Maya is a personal, single-learner AI tutor that runs locally on a Mac. The interface is deliberately minimal: a white page, black text, one blue ocean orb, and no timers. Tap the orb, speak your question, and Maya answers out loud.

![Maya home — ocean orb and one question](docs/screenshots/home.png)

## What works

- **Voice-first chat** — tap the ocean orb to talk, tap it again to send. Text input is always there too.
- **Real conversation** — Maya teaches one thing at a time, gives an example, and checks understanding with a misconception-based quick-check MCQ when a good one exists. No quiz spam: many plain factual answers need none.
- **Premium composer** — a luminous floating pill: layered soft shadow + blue ambient haze, living focus halo, a recessed tactile attach button, SVG send button that wakes into a glossy black circle as soon as there is text, and the ocean orb set in its own soft blue ring. The textarea grows with multi-line input on desktop and mobile.

![Premium composer — glass pill with focus halo, active send arrow, and haloed ocean orb](docs/screenshots/composer.png)

- **Gradual reply reveal** — while Maya's Kokoro audio plays, her reply appears word by word, synced to the audio clock (250 ms reading-speed fallback). Blocks and the Play/reasoning actions stay hidden until the reveal finishes.
- **Ocean orb** — a WebGL liquid sphere that drifts slowly, reacts softly to microphone energy while you speak, and gets a stronger halo / volume glow when you talk. While Maya speaks it shrinks and travels down to a dock at the **bottom-centre, just above the composer**; the answer stays readable above it.
- **Adaptive reasoning** — DeepSeek V4.1 Flash is called with `reasoning_effort` chosen per question: `low` for short factual questions and plain explain/difference/comparison requests, `high` for why/how/what-happens, multiple questions, math/code and long questions, `max` for technical cues (prove, derive, solve, debug, design, complexity…) and very long/multi-part questions. The chosen level is shown beside “Play answer”. Budgets: low 8k, high 24k, max 40k completion tokens (reasoning + answer); if reasoning ever leaves no answer, it retries once at 2×.
- **No time limit** — no timers, no fixed question count, no deadlines. Stop and return whenever.
- **Inline learning blocks** — optional quick-check MCQ (four options, answer index 0–3, explanation naming the tempting trap) and an inline 480×300 SVG diagram, parsed and validated server-side before TTS or DOM. Raw marker/JSON/SVG can never reach speech; malformed or unsafe blocks never render.
- **Pi diagram illustrator** — diagrams are not one-shot LLM layout attempts anymore. Maya's rough SVG is handed to the **Pi coding-agent harness** (https://pi.dev), which redesigns it with a house art-direction skill, renders it with headless Chrome, runs a geometry checker and looks at its own preview before writing the final SVG. The final artifact is validated by the app before display. See below.
- **Uploads** — PDF, DOCX, TXT/MD/CSV/JSON/HTML and images (OCR). A `+` button in the composer uploads through `/api/upload`; attachment chips show progress and ready states. The extracted text (capped to a context-sized excerpt) is injected into the next chat turn with the filename, so answers can cite the actual material.

![Pi-illustrated diagram — stack vs queue: two tinted panels, 21+ unit typography, arrows, one-glance reading path](docs/screenshots/pi-diagram.png)

![Listening — the black voice stage with the glowing orb](docs/screenshots/listening.png)

![Maya speaking — text revealing gradually, orb docked bottom-centre above the composer](docs/screenshots/speaking.png)

## Diagram illustrator: the Pi harness in Maya

https://pi.dev is a minimal, extensible terminal coding-agent harness. Maya uses it for the one thing a single LLM call is bad at: designing a diagram while actually looking at the result and fixing layout mistakes.

Flow for a turn that calls for a diagram:
1. The chat model writes the explanation + quick-check MCQ plus a rough SVG content draft (fallback if the illustrator is unavailable).
2. `/api/chat` returns immediately with `diagram_engine: "pi-pending"` and a `diagram_job` id; the reply is spoken while the illustrator starts in a background thread. The chat shows a quiet **“Illustrator is sketching this diagram…”** placeholder card in the diagram slot.
3. `diagram_harness.py` starts `pi --mode` (print) with only `read,write,edit,bash` tools, a temp working directory, `--no-session`, no MCP/extensions, and the local `diagram-design` skill. It receives the learner question, Maya's explanation, the quiz context and the rough SVG in `request.md`.
4. Pi writes `diagram.svg`, runs `harness/skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png` (validate + real Chrome geometry + preview image), reads `preview.png` to inspect its own design, and iterates until clean. Output is a flat, editorial 480×300 SVG: ink/cobalt/amber palette, 21-unit minimum type, 4–7 labelled elements, one idea.
5. The backend validates the SVG again with `learning_blocks.validate_diagram` (no scripts, no `<style>`, no external refs, safe attributes only). The frontend polls `GET /api/diagram_job?id=…` and swaps the placeholder for the premium SVG. On failure/timeout it falls back to a valid rough SVG or removes the card.

Config: `MAYA_PI_DIAGRAM=0` disables the illustrator (raw LLM diagrams only); `MAYA_PI_THINKING=low` (default) — high/medium makes richer but much slower passes; `MAYA_PI_TIMEOUT=210`; `MAYA_PI_MODEL` / `MAYA_PI_PROVIDER` default to `deepseek-v4.1-flash` on Pi's built-in `opencode-go` provider. The wrapper reads the local OpenCode Go key from `~/.local/share/opencode/auth.json` and passes it to Pi as `OPENCODE_API_KEY` in the child environment — never written to disk.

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
cd maya-tutor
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
ask → Maya explains simply → example → quick check (MCQ) + Pi-illustrated diagram →
you answer back → she finds the gap → explains differently → you prove it
```

The pedagogy contract and worked MCQ/diagram examples are in [`docs/learning_quality.md`](docs/learning_quality.md). The orb motion + glow design is in [`docs/orb_ux_spec.md`](docs/orb_ux_spec.md) and [`docs/orb_glow_notes.md`](docs/orb_glow_notes.md). The diagram illustrator's art direction lives in [`harness/skills/diagram/SKILL.md`](harness/skills/diagram/SKILL.md), [`harness/prompts/diagram_artist.md`](harness/prompts/diagram_artist.md) and `harness/skills/diagram/references/`.

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, prompt, ASR/TTS, adaptive reasoning, `/api/chat`, `/api/upload`, async `/api/diagram_job` |
| `diagram_harness.py` | Runs the Pi diagram illustrator in an isolated temp workspace; validates its SVG |
| `harness/package.json`, `package-lock.json` | Pi harness install manifest (`npm install` in `harness/`) |
| `harness/skills/diagram/` | `diagram-design` art-direction skill, archetype blueprints, worked examples |
| `harness/skills/diagram/scripts/` | `check_diagram.py` (structure + real-Chrome geometry + PNG preview), tests + fixtures |
| `harness/prompts/diagram_artist.md` | Pi operating brief: inputs, required write→check→view→fix loop, do-nots |
| `learning_blocks.py` | Parser/validator for optional quiz + diagram blocks; history + prompt fragment |
| `file_ingest.py` | Document/image text extraction for uploads |
| `web/index.html` | The whole minimal frontend: WebGL orb, bottom dock, gradual reveal, quiz renderer, Pi diagram placeholder + job poll |
| `web/upload.js`, `web/upload.css` | Self-contained attachment UI (chips, upload, retry, drag-drop) |
| `docs/learning_quality.md` | MCQ/diagram pedagogy, rules, examples, QA checklist |
| `docs/orb_ux_spec.md`, `docs/orb_glow_notes.md`, `docs/orb_glow_lab.html` | Orb layout/motion spec, glow lab + before/after screenshots |
| `test_learning_blocks.py`, `test_file_ingest.py` | Unit tests (88 tests total) |
| `cdp_blocks_test.js`, `qa_live_full.js`, `docs/screenshots/` | Headless Chrome QA scripts and captured states |
| `sample_answer_48k.wav` | Fake-microphone fixture for voice QA |
| `web_app_interview_coach.py`, `web/index_interview_coach.html` | Earlier interview-coach prototype kept for history |

## Tests

```bash
.venv/bin/python -m unittest test_learning_blocks test_file_ingest      # 88 unit tests
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py      # 13 checker tests (Chrome)
# Headless Chrome on :9222, server on :8787:
node cdp_blocks_test.js --api-only      # /api/chat quiz+diagram contract
CDP_WAIT_MS=220000 DIAGRAM_WAIT_MS=380000 node cdp_blocks_test.js --ui-only  # waits for async Pi SVG, then clicks MCQ
node qa_live_full.js                    # orb glow, bottom dock, reveal, upload funnel
```

Latest live runs (after Pi integration): **UI 10/10** on the Pi-illustrated pipeline (first reply speaking at 21.7 s, audio done at 81.2 s; the async Pi SVG arrived 76.4 s after that idle — the user reads/answers while the placeholder resolves) and **24/24** full live QA for voice, orb glow, bottom dock, gradual reveal, topbar and upload funnel. Main-model latency is provider-variable; plain explanations now route to `low`, which cut a repeated stack-vs-queue reply from ~90–300 s at high to ~20–46 s in observed runs.

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty — Maya can be wrong; verify what matters.