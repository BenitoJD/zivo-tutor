# Speech stack: client-side TinyASR WebAssembly + server TinyASR background + DeepInfra TTS

Zivo runs speech recognition locally with Telegram's **TinyASR**. For live
dictation and recorded voice captures the recognizer runs **inside the user's
browser** using TinyASR's WebAssembly build in a Web Worker, so microphone audio
never leaves the browser. The same TinyASR model packs also run locally in the
Zivo server process for background audio (uploaded audio lessons, ingestion,
ETA ASR DAGs) and TTS word-timing alignment. No ASR API is called anywhere; only
speech synthesis stays in the cloud through **DeepInfra** (Xiaomi MiMo TTS).

## Components

| Layer | Implementation | Where it runs |
|---|---|---|
| Browser speech-to-text (primary) | `web/features/tinyasr_client.js` + `web/features/tinyasr_worker.js`; Telegram `TelegramMessenger/TinyASR` WebAssembly builds (`tinyasr.wasm` / `tinyasr-relaxed.wasm`), INT4 packs `en-es-it-pt.tzf` / `hi-mr-ur.tzf`, Silero VAD, tinypar | User's browser (Web Worker + WebAssembly; no audio upload) |
| Server speech-to-text (background/local) | `local_asr.py`: Telegram `TelegramMessenger/TinyASR` (Apache-2.0), Rust library via C ABI (`libtinyasr`), same INT4 packs, Silero VAD, `tinylid` language ID and `tinypar` | Zivo server process: uploaded audio lessons/ingestion, ETA ASR DAGs, TTS alignment, and fallback when a browser lacks WebAssembly/Worker support |
| Text-to-speech | DeepInfra `XiaomiMiMo/MiMo-V2.5-tts` (`POST /v1/inference/XiaomiMiMo/MiMo-V2.5-tts`) | Cloud API via `cloud_speech.py`; requires `DEEPINFRA_API_KEY`; only reply text is sent there |

TinyASR packs cover 75 languages overall; Zivo ships the two packs matching the
app's supported recognition languages (`en`, `es`, `hi`, `mr`; the packs also
recognise `it`, `pt`, `ur`). Each pack is ~30–38 MiB gzipped (~35–43 MB
uncompressed) and is downloaded once from the Zivo server and cached by the
browser.

## Client-side browser path

`web/index.html` loads `/features/tinyasr_client.js` before the feature loader.
The client is exposed as `window.ZivoTinyASR`:

- `startLive(lang, {onUpdate, onProgress, onStatus, beam})` loads/downloads the
  WASM loader, VAD, optional tinypar and the language pack in
  `/features/tinyasr_worker.js`, then starts `tinyasr_session_new` in the worker.
  `session.push(Float32Array 16 kHz)` feeds live audio;
  `session.finish()` returns the final transcript; `session.cancel()` discards.
- `transcribeBlob(blob, lang, {onProgress, onStatus})` decodes a recorded
  `MediaRecorder` blob with `AudioContext.decodeAudioData`, mixes/resamples to
  16 kHz mono, and runs TinyASR's full-context file pass in the worker.
- `warm()` / `preload(lang)` prefetch the WASM/VAD and the language pack.
- The client maps `en`/`es` → `en-es-it-pt.tzf`, `hi`/`mr` → `hi-mr-ur.tzf`;
  `languageCode(raw)` normalises BCP-47 tags and aliases to those codes
  (unknown → `en`).

Live orb integration (`web/index.html`):

- `startRecording` captures 16 kHz mono PCM with the existing ScriptProcessor
  graph (browser-rate resampling via `resampleTo16k`), creates a local
  `ZivoTinyASR.startLive` session and feeds chunks every 250 ms. TinyASR session
  `commit`/`partial` events update the existing committed/tentative live bubble
  and dictation pace meta. The model downloads with progress shown in the hint
  on first use; after load it is cached.
- `finishLiveListening` pushes the remaining buffered audio, calls
  `session.finish()`, and returns the same `{ok, text, raw:{audio_sec, words,
  wpm, finish_sec}}` shape used by the server fallback. The resulting text
  (`text` only, no `audio_b64`) is sent to `/api/chat/async` with `dictation`.
- If the browser lacks WebAssembly/Worker support, the existing server
  `/api/listening/start|chunk|end|cancel` flow remains as a fallback (the server
  runs `local_asr`, still local to the Zivo host, never an ASR API).
- `sendBlobTurn`, the Voice Lab reading coach / spoken recap / voice quiz, the
  language-drill mic, and the Learning Voice recorder all try
  `ZivoTinyASR.transcribeBlob` first and submit only transcript text; server
  `audio_b64` paths are fallbacks for unsupported browsers.

Assets are served by `GET /api/tinyasr/asset?name=<allowlisted name>` (auth
exempt) from `vendor/tinyasr/web/` (WASM builds) and `vendor/tinyasr/models/`:
`tinyasr.wasm`, `tinyasr-relaxed.wasm`, `silero_vad.onnx`, `tinypar.tpar`,
`en-es-it-pt.tzf`, `hi-mr-ur.tzf`. The endpoint streams files in 1 MiB chunks
with `Cache-Control: public, max-age=86400`, ETag/304 support and a strict
allowlist in `local_asr.client_asset_path` (no path traversal). The relaxed-SIMD
build is used when `WebAssembly.validate` accepts it, otherwise the plain build.

## Server-side background path

`local_asr.py` loads the native library (`libtinyasr`) via `ctypes` and caches
one loaded model per pack. It remains the runtime for:

- uploaded audio lessons/ingestion (`audio_ingest.py`, ETA audio/ASR DAGs) and
  long audio chunk stitching into `[MM:SS]` lines;
- TTS word-timing alignment (`speech_timing.py`) of synthesized MiMo WAVs;
- automatic server-side language detection with `tinylid`;
- fallback ASR when browser WebAssembly is unavailable.

The production `Dockerfile` builds `libtinyasr.so` in a `rust:1-bookworm`
builder stage (pinned `TINYASR_REV`), copies `tinyasr.wasm` and
`tinyasr-relaxed.wasm` into `/app/vendor/tinyasr/web/`, and downloads the model
packs into `/app/vendor/tinyasr/models/`. Local setup via
`scripts/setup_tinyasr.sh` produces the same layout (plus `vendor/tinyasr/lib/`
and source checkout for local dev).

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `ZIVO_TINYASR_DIR` | `<repo>/vendor/tinyasr` | Runtime directory root |
| `ZIVO_TINYASR_LIB` | `$ZIVO_TINYASR_DIR/lib/libtinyasr.{so,dylib}` | Native library override |
| `ZIVO_TINYASR_MODELS_DIR` | `$ZIVO_TINYASR_DIR/models` | Model files directory |
| `ZIVO_TINYASR_WEB_DIR` | `$ZIVO_TINYASR_DIR/web` | Browser WASM directory |
| `ZIVO_TINYASR_THREADS` | `min(4, CPU count)` | SIMD thread count for server native calls |
| `ZIVO_LIVE_LISTEN` | `1` | Set `0` to disable the server live fallback |
| `ZIVO_SPEECH_TIMING` | `1` | Set `0` to skip local TinyASR word-timestamp alignment of synthesized WAVs |
| `DEEPINFRA_API_KEY` | unset | Required only for TTS (Xiaomi MiMo) |
| `ZIVO_TTS_MODEL` | `XiaomiMiMo/MiMo-V2.5-tts` | DeepInfra TTS model id |
| `DEEPINFRA_BASE_URL` | `https://api.deepinfra.com` | Override provider origin |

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
  `live_asr: "tinyasr-streaming"`; `live_listening` is true when local TinyASR
  assets are ready and `ZIVO_LIVE_LISTEN` is not `0`.
- `GET /api/ready` reports `subsystems.asr` from `local_asr.asr_available()` with
  a degraded-mode message when the native library or model files are missing.
- `GET /api/speech/packs` / `/api/voice/language_capabilities` report
  `asr.engine: "tinyasr:TelegramMessenger/TinyASR"`, `provider: "tinyasr"`,
  `model: "TelegramMessenger/TinyASR"`, `languages: ["en","es","hi","mr"]`,
  `on_device: true`, `client_side: true`, `runtime: "browser-wasm"`,
  `available`.
- `GET /api/voice/capabilities` reports the `SpeechRouter` default ASR adapter as
  `name: "tinyasr"` and TTS as `deepinfra`.

## Privacy and security notes

- For live orb dictation and recorded voice captures, microphone audio is
  decoded and recognized inside the browser tab by TinyASR WebAssembly and is
  never uploaded to Zivo or an ASR provider. Only the resulting transcript text
  and timing metadata are sent to chat/voice endpoints. Reply text for synthesis
  is the only speech payload sent to DeepInfra.
- Uploaded audio lessons are sent to the Zivo server as files/documents and are
  transcribed locally there by `local_asr` (no external ASR API).
- The browser asset endpoint only serves the static allowlist above, with
  streaming reads, ETag caching and no directory access. No credentials or audio
  are logged by `local_asr.py` or the browser module.
- Model files are validated on load by TinyASR itself and returned errors are
  surfaced as readable messages.

## Local verification

```bash
sh scripts/setup_tinyasr.sh
.venv/bin/python scripts/check_cloud_speech.py --no-tts --audio sample_answer.wav
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python -m unittest \
  test_local_asr test_client_asr test_cloud_speech test_live_listening test_speech_timing \
  test_audio_ingest test_reading_coach test_eta_dags test_eta_async_ops
```

Measured locally on an Apple M5 Pro (Chrome WebAssembly single-thread worker):
12.26 s `sample_answer.wav` transcribed in-browser in ~0.54 s after a ~0.44 s
first load from a local server; live orb streaming produced committed/tentative
text via `ZivoTinyASR.startLive` with no `/api/listening/*` calls; server native
TinyASR transcribed the same clip in ~0.12 s hot (~0.18 s live final).
