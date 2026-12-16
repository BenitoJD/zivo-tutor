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
- **Adaptive reasoning** — DeepSeek V4.1 Flash is called with `reasoning_effort` chosen per question: `low` for short factual questions, `high` for explanations and “why/how/compare” questions, `max` for technical cues (prove, derive, solve, debug, design…), multi-part or very long questions. The chosen level is shown beside “Play answer”. Budgets are scaled (`low 2k`, `high 8k`, `max 16k`) and automatically retried double if reasoning ever exhausts the token budget.
- **No time limit** — no timers, no fixed question count, no deadlines. Stop and return whenever.
- **Inline learning blocks** — optional quick-check MCQ (four options, answer index 0–3, explanation naming the tempting trap) and a simple inline SVG diagram, parsed and validated server-side before TTS or DOM. Raw marker/JSON/SVG can never reach speech; malformed or unsafe blocks are dropped safely.
- **Uploads** — PDF, DOCX, TXT/MD/CSV/JSON/HTML and images (OCR). A `+` button in the composer uploads through `/api/upload`; attachment chips show progress and ready states. The extracted text (capped to a context-sized excerpt) is injected into the next chat turn with the filename, so answers can cite the actual material.

![Listening — the black voice stage with the glowing orb](docs/screenshots/listening.png)

![Maya speaking — text revealing gradually, orb docked bottom-centre above the composer](docs/screenshots/speaking.png)

![A reply with a labelled stack-vs-queue diagram and an inline quick-check MCQ; the wrong option is marked and explained](docs/screenshots/quiz-diagram.png)

## Stack

- **Listening:** NVIDIA Parakeet Unified English 0.6B (Q8_0 GGUF) through transcribe.cpp 0.6.0 + Metal dylibs in `tcpp/`, transcribed locally.
- **Thinking:** DeepSeek V4.1 Flash via OpenCode Go, streaming SSE, adaptive reasoning effort.
- **Speech:** Kokoro-82M v1.0 ONNX (`kokoro-onnx`) with the small voices file.
- **Server:** Python 3.11 standard-library `ThreadingHTTPServer` — no web framework.
- **Frontend:** one self-contained `web/index.html` (WebGL orb, CSS, vanilla JS) + `web/upload.js`, `web/upload.css`. No build step.

## Run it

Requirements: macOS on Apple Silicon, Python 3.11, `ffmpeg`, plus `pdftotext`/`pdftoppm` (poppler) and `tesseract` (eng) for PDF/OCR uploads. This prototype expects the local model files in the Hugging Face cache; adjust paths in `tutor_app.py` if yours differ.

The expected model files are:
- `~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf`
- `~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*/onnx/model_quantized.onnx`
- `voices-small.npz` in the repo root (committed).

```bash
cd maya-tutor
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
PORT=8787 .venv/bin/python tutor_app.py
# open http://127.0.0.1:8787
```

The DeepSeek key is read at runtime from `~/.local/share/opencode/auth.json` (`opencode-go` key). Nothing is hard-coded in the repo. No login, telemetry or cloud storage; only the LLM call leaves the machine.

## API

`POST /api/chat`

```json
{ "session_id": "...", "text": "Why does ice float?", "attachments": ["attachment-id"] }
```

or `{ "session_id": "...", "audio_b64": "...", "mime": "audio/webm" }`. `attachments` is optional; `text` can be empty when attachments are present.

Response contains `reply` (clean spoken text), `audio_b64` (WAV), `transcript`, `quiz` (`null` or `{question, options[4], answer: 0-3, explanation}`), `diagram` (`null` or raw SVG string), `reasoning_effort` (`low|high|max`), `reasoning_why`, `timings`, `usage`.

`POST /api/upload`

```json
{ "filename": "notes.pdf", "mime": "application/pdf", "b64": "<base64>" }
```

Returns `{ok:true, id, filename, chars, preview, truncated, format}`. Uploads are held in memory for 6 hours (max 6 used per chat turn; 20 MB raw per file; 80k extracted chars stored; 40k per-file / 100k total chars sent as context). Error responses are `{ok:false, error}`.

`GET /api/health` returns active ASR/LLM/TTS names, reasoning mode and upload availability. `/upload.js` and `/upload.css` are served as static assets.

## The learning loop

```
ask → Maya explains simply → example → quick check (MCQ) / diagram →
you answer back → she finds the gap → explains differently → you prove it
```

The pedagogy contract and worked MCQ/diagram examples are in [`docs/learning_quality.md`](docs/learning_quality.md). The orb motion + glow design is in [`docs/orb_ux_spec.md`](docs/orb_ux_spec.md) and [`docs/orb_glow_notes.md`](docs/orb_glow_notes.md).

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, prompt, ASR/TTS, adaptive reasoning, `/api/chat`, `/api/upload` |
| `learning_blocks.py` | Parser/validator for optional quiz + diagram blocks; history + prompt fragment |
| `file_ingest.py` | Document/image text extraction for uploads |
| `web/index.html` | The whole minimal frontend: WebGL orb, bottom dock, gradual reveal, quiz/diagram renderer |
| `web/upload.js`, `web/upload.css` | Self-contained attachment UI (chips, upload, retry, drag-drop) |
| `docs/learning_quality.md` | MCQ/diagram pedagogy, rules, 8 worked examples, QA checklist |
| `docs/orb_ux_spec.md`, `docs/orb_glow_notes.md`, `docs/orb_glow_lab.html` | Orb layout/motion spec, glow lab + before/after screenshots |
| `test_learning_blocks.py`, `test_file_ingest.py` | Unit tests (88 tests total) |
| `cdp_blocks_test.js`, `qa_live_full.js`, `docs/screenshots/` | Headless Chrome QA scripts and captured states |
| `sample_answer_48k.wav` | Fake-microphone fixture for voice QA |
| `web_app_interview_coach.py`, `web/index_interview_coach.html` | Earlier interview-coach prototype kept for history |

## Tests

```bash
.venv/bin/python -m unittest test_learning_blocks test_file_ingest   # 88 tests
# Headless Chrome on :9222, server on :8787:
node cdp_blocks_test.js --api-only      # /api/chat quiz+diagram contract
node cdp_blocks_test.js --ui-only       # render + click MCQ + diagram
node qa_live_full.js                    # orb glow, bottom dock, reveal, upload funnel
```

Latest live runs: block QA 10/10 UI + 10/10 API; full live QA 24/24 checks re-run on the premium composer build (glow, bottom dock, gradual reveal, topbar, upload funnel, attachment answer), and the quiz/diagram screenshot above was recaptured from the live app after the composer pass. High/max reasoning latency varies with the provider (from ~10s to ~100s); the UI has no timer and simply keeps the thinking state up.

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty — Maya can be wrong; verify what matters.