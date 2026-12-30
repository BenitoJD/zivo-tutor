# Speech stack: on-device TinyASR recognition + DeepInfra Xiaomi MiMo TTS

Zivo runs speech recognition locally with Telegram's **TinyASR** and keeps only
speech synthesis in the cloud through **DeepInfra**. There is no ASR API call:
microphone recordings, live PCM chunks, uploaded audio and synthesized reply
WAVs used for word-timing alignment all stay on the Zivo server.

## Components

| Layer | Implementation | Where it runs |
|---|---|---|
| Speech-to-text | Telegram `TelegramMessenger/TinyASR` (Apache-2.0): Rust library via C ABI (`libtinyasr`), quantized INT4 Zipformer packs (`models/en-es-it-pt.tzf`, `models/hi-mr-ur.tzf`), Silero VAD, optional `tinylid` language ID and `tinypar` paragraph model | Zivo server process (`local_asr.py` loads the native library with `ctypes`; no network, no API key) |
| Text-to-speech | DeepInfra `XiaomiMiMo/MiMo-V2.5-tts` (`POST /v1/inference/XiaomiMiMo/MiMo-V2.5-tts`) | Cloud API via `cloud_speech.py`; requires `DEEPINFRA_API_KEY`; only reply text is sent there |

TinyASR packs cover 75 languages overall; Zivo ships the two packs matching the
app's supported recognition languages (`en`, `es`, `hi`, `mr`; the packs also
recognise `it`, `pt`, `ur`). Each pack is ~30-38 MiB gzipped. `local_asr.py`
gives every request a single language (or auto-detects one with `tinylid` among
installed packs), runs TinyASR's full-context file pass in 10-second audio
chunks, and returns OpenAI-style fields: `text`, `language`, `duration`, `words`
(`word`/`text`, `start`, `end`), sentence-level `segments`, `secs`, `model`.

## Runtime layout and setup

`scripts/setup_tinyasr.sh` builds the native library with Rust (`cargo build
--release --features c-api`, with `cdylib` enabled so Python can load it) and
downloads the five model files into git-ignored `vendor/tinyasr/`. The production
`Dockerfile` reproduces the same steps in a `rust:1-bookworm` builder stage and
bakes the `.so` + model packs into `/app/vendor/tinyasr/`.

```
vendor/tinyasr/
  lib/libtinyasr.so|dylib
  models/
    en-es-it-pt.tzf     # English, Spanish, Italian, Portuguese
    hi-mr-ur.tzf        # Hindi, Marathi, Urdu
    silero_vad.onnx     # speech detection (TinyASR + tinylid)
    tinylid.bin         # spoken language ID (78 languages)
    tinypar.tpar        # paragraph / line-break formatting
```

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `ZIVO_TINYASR_DIR` | `<repo>/vendor/tinyasr` | Runtime directory root |
| `ZIVO_TINYASR_LIB` | `$ZIVO_TINYASR_DIR/lib/libtinyasr.{so,dylib}` | Native library override |
| `ZIVO_TINYASR_MODELS_DIR` | `$ZIVO_TINYASR_DIR/models` | Model files directory |
| `ZIVO_TINYASR_THREADS` | `min(4, CPU count)` | SIMD thread count passed to `tinyasr_set_threads` |
| `ZIVO_LIVE_LISTEN` | `1` | Set `0` to disable live listening |
| `ZIVO_SPEECH_TIMING` | `1` | Set `0` to skip local TinyASR word-timestamp alignment of synthesized WAVs |
| `DEEPINFRA_API_KEY` | unset | Required only for TTS (`/api/tts`, `/api/chat` spoken replies, audio lessons, audiobooks) |
| `ZIVO_TTS_MODEL` | `XiaomiMiMo/MiMo-V2.5-tts` | DeepInfra TTS model id |
| `DEEPINFRA_BASE_URL` | `https://api.deepinfra.com` | Override provider origin |

If only `.gz` model files are present, `local_asr.py` unpacks them lazily into the
models directory (or a temp cache when the image is read-only). Readiness
(`local_asr.asr_available()`) checks that the native library loads and that both
language packs plus `silero_vad.onnx` are present.

## Request flows

- **Upload / chat voice turn (`/api/chat` with `audio_b64` or `/api/reading/coach`
  audio):** the browser uploads a recorded blob; Zivo ffmpeg-converts it to 16 kHz
  mono WAV on `eta-cpu` when inside an ETA job (or locally for tests) and
  transcribes it with `local_asr.transcribe_bytes`. No credentials or external
  request are involved.
- **Live listening (`/api/listening/start|chunk|end|cancel`):** the browser posts
  ~250 ms chunks of 16 kHz mono float32 PCM. The server buffers them and runs
  background `local_asr.transcribe_pcm(..., fast=True)` (greedy beam 1) interim
  passes for stable tentative words, then a full-context beam-4 final pass on
  `/api/listening/end` over the complete utterance. The existing monotonic merge
  logic (lock agreed prefix, rollover at pauses, overlap dedupe) is unchanged.
  Audio never leaves the server.
- **Audio lessons / long uploads (`audio_ingest.py`, ETA DAGs):** ffmpeg
  normalizes and slices ≤10-minute 16 kHz mono WAV chunks on `eta-cpu`; chunks are
  transcribed with `local_asr.transcribe_bytes(..., fast=False)` on the IO worker,
  with TinyASR sentence `segments` stitched into `[MM:SS]` transcript lines.
- **TTS word-timing alignment (`speech_timing.py`):** each newly synthesized MiMo
  WAV is decoded locally and passed through `local_asr.transcribe_bytes` to get
  word timestamps; no alignment ASR API call is made. The aligned schedule is
  cached with the WAV.
- **Language selection:** the app normalizes supported languages to `en`, `es`,
  `hi`, `mr` (`speech_packs.normalize_language`, fallback `en`). When no hint is
  supplied (e.g. auto audio uploads) `tinylid_detect` picks a language among the
  installed packs; if tinylid is unavailable the fallback is `en`.

## Cloud TTS (`cloud_speech.py`)

`cloud_speech.py` is TTS-only: `tts_available()` requires `DEEPINFRA_API_KEY`,
`tts_synthesize(text, speed, voice, lang)` posts JSON to
`/v1/inference/XiaomiMiMo/MiMo-V2.5-tts` and returns a base64 24 kHz PCM16 WAV.
MiMo built-in voices are mapped from Zivo voice ids (`af_heart -> Mia`,
`hf_alpha -> Chloe`, `hm_omega -> Milo`; presets Mia, Chloe, Milo, Dean;
Hindi/Marathi -> 茉莉; Chinese -> 冰糖; English fallback Mia). Speed <1 adds a
slow instruction, >1 asks for a brisk delivery. It uses one pooled TLS session
and bounded retries, with timeouts controlled by `ZIVO_SPEECH_TIMEOUT` and
`ZIVO_SPEECH_RETRIES`.

## Health and capability reporting

- `GET /api/health` returns `asr: "tinyasr:TelegramMessenger/TinyASR"`,
  `tts: "deepinfra:XiaomiMiMo/MiMo-V2.5-tts"`,
  `speech_providers: {asr: "tinyasr", tts: "deepinfra"}` and
  `live_asr: "tinyasr-streaming"`; `live_listening` is true when local TinyASR is
  ready and `ZIVO_LIVE_LISTEN` is not `0`.
- `GET /api/ready` reports `subsystems.asr` from `local_asr.asr_available()` with
  a degraded-mode message when the native library or model files are missing.
- `GET /api/speech/packs` / `/api/voice/language_capabilities` report
  `asr.engine: "tinyasr:TelegramMessenger/TinyASR"`, `provider: "tinyasr"`,
  `model: "TelegramMessenger/TinyASR"`, `languages: ["en","es","hi","mr"]`,
  `on_device: true`, `available`.
- `GET /api/voice/capabilities` reports the `SpeechRouter` default ASR adapter as
  `name: "tinyasr"` and TTS as `deepinfra`.

## Privacy and security notes

- ASR audio (microphone chunks, uploaded recordings, audio lessons) is processed
  only on the Zivo server by local TinyASR and is never sent to an ASR provider.
  Reply text for synthesis is the only speech payload sent to DeepInfra.
- `local_asr.py` never logs audio, text or credentials. The native library is
  loaded from a local path chosen by the operator (`ZIVO_TINYASR_LIB`), not from
  user input.
- Model files are checked on load by TinyASR itself and returned errors are
  surfaced as readable `AsrError` messages.

## Local verification

```bash
sh scripts/setup_tinyasr.sh
.venv/bin/python scripts/check_cloud_speech.py --no-tts --audio sample_answer.wav
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python -m unittest \
  test_local_asr test_cloud_speech test_live_listening test_speech_timing \
  test_audio_ingest test_reading_coach test_eta_dags test_eta_async_ops -v
```

Measured locally on an Apple M5 Pro (4 threads): 12.26 s `sample_answer.wav`
transcribed in ~0.12 s hot (~0.25 s including first model load); auto language ID
via tinylid returned `en` at p≈0.835; a 3.2 s Hindi TTS clip auto-detected as
`hi` and transcribed in ~0.15 s.
