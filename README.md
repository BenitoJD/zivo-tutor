# Maya — a voice-first personal tutor

**Talk to Maya. She explains simply, asks you back, quizzes you, and draws the idea when a picture helps.**

Maya is a personal, single-learner AI tutor that runs locally on a Mac. The interface is deliberately minimal: a white page, black text, one blue ocean orb, and no timers. Tap the orb, speak your question, and Maya answers out loud.

## What works

- **Voice-first chat** — tap the ocean orb to talk, tap it again to send. Text input is always there too.
- **Real conversation** — Maya teaches one thing at a time, gives an example, then asks a short check question.
- **Adaptive reasoning** — DeepSeek V4.1 Flash is called with `reasoning_effort` chosen per question: `low` for short factual questions, `high` for explanations and “why/how” questions, `max` for long, technical, mathematical, or multi-part questions. The chosen level is shown beside each answer.
- **No time limit** — no timers, no fixed question count, no deadlines. Stop and return whenever.
- **Ocean orb** — a WebGL liquid sphere that reacts softly to microphone energy while listening. While Maya speaks it shrinks to a small dock above the chat, leaving the transcript readable.
- **Inline learning blocks** — optional quick-check MCQs (four misconception-based options with an explanation) and simple SVG diagrams rendered inside the reply.
- **Uploads** — PDFs, DOCX, text, and images can be turned into context for the tutor (see `file_ingest.py`).
- **Adaptive teaching prompt** — see `docs/learning_quality.md` for the pedagogy and the MCQ/diagram rules.

## Stack

- **Listening:** NVIDIA Parakeet Unified English 0.6B (Q8_0 GGUF) through transcribe.cpp 0.6.0 + Metal dylibs in `tcpp/`, transcribed locally.
- **Thinking:** DeepSeek V4.1 Flash via OpenCode Go, streaming SSE, adaptive reasoning effort.
- **Speech:** Kokoro-82M v1.0 ONNX (`kokoro-onnx`) with the small voices file.
- **Server:** Python 3.11 standard-library `ThreadingHTTPServer` — no web framework.
- **Frontend:** one self-contained `web/index.html` (canvas/WebGL orb, CSS, vanilla JS). No build step.

## Run it

Requirements: macOS on Apple Silicon, Python 3.11, ffmpeg. This prototype expects the local model files in the Hugging Face cache; adjust paths in `tutor_app.py` if yours differ.

```bash
cd maya-tutor
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
# put the Parakeet unified-en-0.6b Q8_0 GGUF + Kokoro-82M-v1.0-ONNX in your HF cache,
# then:
PORT=8787 .venv/bin/python tutor_app.py
# open http://127.0.0.1:8787
```

The DeepSeek key is read from `~/.local/share/opencode/auth.json` (`opencode-go` key). Nothing is hard-coded in the repo.

## API

`POST /api/chat`

```json
{ "session_id": "...", "text": "Why does ice float?" }
```

or `{ "session_id": "...", "audio_b64": "...", "mime": "audio/webm" }`.

Response contains `reply` (clean text), `audio_b64` (WAV), `transcript`, `quiz`, `diagram`, `reasoning_effort`, `reasoning_why`, `timings`, `usage`.

`GET /api/health` returns the active ASR/LLM/TTS names.

## The learning loop

```
ask → Maya explains simply → example → quick check (MCQ) / diagram →
you answer back → she finds the gap → explains differently → you prove it
```

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, prompt, TTS/ASR, adaptive reasoning, `/api/chat` |
| `learning_blocks.py` | Parser/validation for optional quiz + diagram blocks |
| `file_ingest.py` | Document text extraction for uploads |
| `web/index.html` | The whole minimal frontend (orb, voice dock, quiz/diagram render) |
| `docs/learning_quality.md` | MCQ/diagram quality rules + worked examples |
| `*test*.py`, `cdp_*.js` | Unit tests and headless-browser QA scripts |
| `web_app_interview_coach.py`, `web/index_interview_coach.html` | Earlier interview-coach prototype kept for history |

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty — Maya can be wrong; verify what matters.
