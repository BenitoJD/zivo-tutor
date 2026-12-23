# Cloud speech (DeepInfra Whisper ASR + Xiaomi MiMo TTS) - cloud only

Zivo no longer loads local ASR or TTS models. Speech recognition and synthesis
always go through DeepInfra APIs and require `DEEPINFRA_API_KEY`; voice features
degrade to text-only with a clear readiness warning if the key is missing. The
hosted deployment at https://zivo.fyi sets `DEEPINFRA_API_KEY` in
`/opt/zivo/.env`. Audio for transcription and reply text for synthesis are sent
to DeepInfra. Per-account daily speech usage is metered by
`ZIVO_DAILY_TTS_CHARS` (default 60000; `0` disables it) and API calls by
`ZIVO_DAILY_API_CALLS`.

## Models and endpoints

| Capability | Provider / model | Endpoint |
|---|---|---|
| Speech-to-text | DeepInfra `openai/whisper-large-v3-turbo` | `POST https://api.deepinfra.com/v1/audio/transcriptions` (OpenAI-compatible multipart, `verbose_json` with word/segment timestamps) |
| Text-to-speech | DeepInfra `XiaomiMiMo/MiMo-V2.5-tts` | `POST https://api.deepinfra.com/v1/inference/XiaomiMiMo/MiMo-V2.5-tts` (JSON `text`, `voice`, `instruct`, `output_format: wav`; response `audio` is a base64 WAV data URL) |

DeepInfra returns 24 kHz mono PCM16 WAV. MiMo built-in voices: `mimo_default`,
`冰糖`, `茉莉`, `苏打`, `白桦`, `Mia`, `Chloe`, `Milo`, `Dean`.
Zivo exposes `Mia` (English default), `Chloe`, `Milo` and `Dean` as voice
presets; legacy ids (`af_heart`, `hf_alpha`, `hm_omega`) still map to
`Mia`/`Chloe`/`Milo` for compatibility with older saved profiles. The
**Settings > Voice & speaking** card shows a **Spoken voice** picker with the
voices available for the selected voice language pack (English: Mia, Chloe,
Milo, Dean; Hindi and Marathi: Chloe, Milo; Spanish shows the English voice
fallback). Choosing a voice saves `tts_voice` in the profile prefs used by
`/api/chat` and `/api/tts`; changing the spoken voice language resets the
saved voice to that pack's default.

## Configuration (environment)

```bash
# Hosted operator environment outside the repo (/opt/zivo/.env, mode 600)
DEEPINFRA_API_KEY=your-key-here
ZIVO_ASR_MODEL=openai/whisper-large-v3-turbo
ZIVO_TTS_MODEL=XiaomiMiMo/MiMo-V2.5-tts
```

Optional variables:

| Variable | Default | Purpose |
|---|---|---|
| `ZIVO_ASR_MODEL` | `openai/whisper-large-v3-turbo` | DeepInfra ASR model id |
| `ZIVO_TTS_MODEL` | `XiaomiMiMo/MiMo-V2.5-tts` | DeepInfra TTS model id |
| `ZIVO_SPEECH_TIMING` | `1` | Set `0` to skip Whisper word-timestamp alignment of synthesized WAVs |
| `ZIVO_TTS_VOICE` | `Mia` | Force a MiMo built-in voice |
| `ZIVO_TTS_INSTRUCT` | friendly tutor style | Style instruction sent as `instruct` |
| `DEEPINFRA_BASE_URL` | `https://api.deepinfra.com` | Override provider origin |
| `ZIVO_SPEECH_TIMEOUT` | `120` | Read timeout in seconds |
| `ZIVO_SPEECH_RETRIES` | `1` | Extra attempts on network errors and 429/5xx |

Never commit keys. `cloud_speech.py` never logs credentials; failures surface as
readable `CloudSpeechError` messages (HTTP status + truncated body).

## How Zivo uses the providers

- **Batch ASR (`transcribe_upload`, `/api/chat` audio, voice quiz answers)**:
  ffmpeg converts browser-recorded audio to 16 kHz mono WAV, then uploads it to
  DeepInfra Whisper. Text-only chat still works if the provider is down.
- **Live voice bubble (`/api/listening/start|chunk|end|cancel`)**: the server
  buffers the browser's float32 PCM chunks (10 min / 38 MB safety cap). Every
  1 s / 2 s of new speech it runs a background Whisper interim transcription of
  only the most recent window (`ZIVO_LIVE_INTERIM_WINDOW_SEC`, default 8 s;
  cumulative interim audio capped by `ZIVO_LIVE_INTERIM_MAX_AUDIO_SEC`, default
  600 s) so cost stays bounded, and `end` sends the full utterance for the final
  transcript after briefly settling the in-flight interim pass. Cancel discards
  the buffer without calling the final API. `ZIVO_LIVE_LISTEN=0` disables live
  listening server-side (health/readiness reports `live_listening: false` and
  start returns 503). Interim latency depends on the cloud provider; finalization
  measured ~3 s for a 12 s clip.
- **TTS (`tts_b64`, `/api/tts`, chat replies)**: cloud MiMo synthesizes the whole
  reply in one request, stores the WAV in the existing 500 MB LRU TTS cache per
  tenant schema (cached replays ~10 ms; cache keys include the effective MiMo
  aligned via DeepInfra Whisper word timestamps (or the whole reply when a turn
  uses the default single-shot path), stores the WAV in the existing 500 MB LRU
  TTS cache per tenant schema (cached replays ~10 ms; cache keys include the
  effective MiMo voice), and returns the `zivo.speech.v1` word timing next to the
  audio; alignment failure or `ZIVO_SPEECH_TIMING=0` returns `timing: null` and
  the browser uses its safe audio-clock fallback reveal timing.
- **Quotas and privacy**: batch/upload ASR and live-listening starts check the
  per-account `ZIVO_DAILY_ASR_CALLS` quota (default 300/day) and TTS checks
  `ZIVO_DAILY_TTS_CHARS` (60000/day) when OAuth is enabled; quota store errors
  fail closed with 503. Live-window snapshots are not shared across tenants.
- **Health/readiness**: `/api/health` reports
  `asr = "deepinfra:<ZIVO_ASR_MODEL>"`,
  `tts = "deepinfra:<ZIVO_TTS_MODEL>"` and
  `speech_providers = {asr: "deepinfra", tts: "deepinfra"}`; with OAuth enabled,
  unauthenticated requests receive only the minimal liveness fields (including
  those labels). `/api/ready` marks ASR/TTS ready only when
  `DEEPINFRA_API_KEY` is configured and returns only readiness status to
  unauthenticated visitors when OAuth is enabled.

- **Voice/LLM isolation**: `speech_packs` resolves `Mia`/`Chloe`/`Milo`/`Dean`
  case-insensitively and accepts legacy saved ids (`af_heart`, `hf_alpha`,
  `hm_omega`) profiled from earlier builds; `cloud_speech.voice_for` honours the
  optional `ZIVO_TTS_VOICE` override and case-insensitive built-in names, and TTS
  cache keys use the effective MiMo voice so overrides cannot replay another
  voice's cached WAV. Speech packs report configured model names from
  `cloud_speech` instead of hardcoded defaults.

## Measured in local tests (2026-12-20)

- Whisper `openai/whisper-large-v3-turbo`: 12.26 s `sample_answer.wav`
  transcribed in ~2.0-2.8 s end-to-end (~$0.00004 per call), transcript exact.
- MiMo `XiaomiMiMo/MiMo-V2.5-tts`: short replies (~40-85 chars) took ~12-29 s
  end-to-end on the free/queued tier (3-7 s of 24 kHz WAV; variable latency).
  `/api/tts` cache hit ~0.01 s. Treat TTS latency as the user-facing constraint.
- `POST /api/chat` with `audio_b64` (Whisper) + stubbed LLM: 200 in 2.84 s;
  `speak:true` path returned a valid 7.2 s WAV. Alignment adds one Whisper call
  per uncached WAV and caches the `zivo.speech.v1` schedule beside it; cached
  replays return both instantly.
- Live listening: interim partial text returned as `tentative`; `end` returned
  the full 39-word transcript in 3.0 s (`wpm=191`), cancel returned `cancelled:true`.
- No local model files are imported, bundled or required: `tcpp/` (Parakeet
  Metal dylibs) and `voices-small.npz` (Kokoro voices) were removed, along with
  the Kokoro/Parakeet Python packages from `requirements.txt`.

## Verification

```bash
# Unit tests (mocked HTTP; no credentials needed)
.venv/bin/python -m unittest test_cloud_speech test_live_listening test_speech_timing -v

# Live provider check (set DEEPINFRA_API_KEY in the environment; prints no key)
.venv/bin/python scripts/check_cloud_speech.py

# Production health (public): asr/tts labels and speech_providers
curl -fsS https://zivo.fyi/api/health | grep -o '"asr": *"[^"]*"\|"tts": *"[^"]*"\|"speech_providers": *{[^}]*}'
```
