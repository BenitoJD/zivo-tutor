# Speech stack: browser TinyASR WebAssembly + browser NeuTTS Mini 1 (with server batch/fallback)

Zivo runs speech recognition and synthesis on-device with no speech APIs.
For live dictation and recorded voice captures, speech recognition runs
**inside the user's browser** using Telegram's **TinyASR** WebAssembly build in
a Web Worker, so microphone audio never leaves the browser. The same TinyASR
model packs also run locally in the Zivo server process (`local_asr.py`) for
background audio (uploaded audio lessons, ingestion, ETA ASR DAGs), TTS
word-timing alignment and unsupported-browser fallback.

Live speech synthesis (spoken chat replies, Listen, voice settings samples,
Learning chat/voice replay, acknowledgements, numbers and other live voice
surfaces) runs on-device in the user's browser with Neuphonic's **NeuTTS Mini
1** compiled to WebAssembly (`web/features/client_tts.js` +
`web/features/tts_worker.js`, with vendored engine and voice files in
`web/vendor/neutts/`). Live reply text for speech stays in the browser and is
never sent to any speech API or server TTS endpoint. The browser downloads the
~80 MB speaker weights once from the Zivo server and caches them. Server-side
`local_tts.py` uses the same NeuTTS Mini 1 model and weights for background
audiobook/audio lesson narration and as a fallback when the browser client
engine cannot run. The Hugging Face read token is needed only at setup or
image-build time to download the gated weights.

## Components

| Layer | Implementation | Where it runs |
|---|---|---|
| Browser speech-to-text (primary) | `web/features/tinyasr_client.js` + `web/features/tinyasr_worker.js`; Telegram `TelegramMessenger/TinyASR` WebAssembly builds (`tinyasr.wasm` / `tinyasr-relaxed.wasm`), INT4 packs `en-es-it-pt.tzf` / `hi-mr-ur.tzf`, Silero VAD, tinypar | User's browser (Web Worker + WebAssembly; no audio upload) |
| Server speech-to-text (background/local) | `local_asr.py`: Telegram `TelegramMessenger/TinyASR` (Apache-2.0), Rust library via C ABI (`libtinyasr`), same INT4 packs, Silero VAD, `tinylid` language ID and `tinypar` | Zivo server process: uploaded audio lessons/ingestion, ETA ASR DAGs, TTS alignment, and fallback when a browser lacks WebAssembly/Worker support |
| Live text-to-speech (browser client) | Neuphonic `neuphonic/neutts-mini-1` (**NeuTTS Mini 1**, NeuTTS Open License 1.1) compiled to WebAssembly: `web/features/client_tts.js` (`window.ZivoClientTTS`, bounded in-memory recent-speech cache, light speakable cleanup, long-text splitting ~220 chars / 90 Korean / 50 CJK, streaming PCM silence tightening, gapless Web Audio playback, 24 kHz mono PCM16 WAV, returns `{client:true, audio_b64, audio_sec, speed:1, timing:null}`) and `web/features/tts_worker.js` (module Web Worker loading `/vendor/neutts/neutts-web.mjs`, the two Q8_0 GGUF files from `/vendor/neutts/models/`, and voice `.mtv` files from `/vendor/neutts/voices/`, streaming 24 kHz mono Float32 PCM chunks as they are generated). Vendored engine/voices live in `web/vendor/neutts/`. Engine is an unofficial NeuTTS WebAssembly build by brevitech (`brevitech/neutts-mini-1-web` on Hugging Face / brevitech tools static Space), self-hosted here with notices in `LICENSES.txt` | User's browser (client device); downloads the ~80 MB weights once from the Zivo server and keeps them in device-wide Cache Storage (`zivo-tts-model-v1`) plus the browser HTTP cache, shared across sign-outs and account switches; PCM chunks from all sentences are scheduled back to back on one Web Audio timeline (long model pauses after punctuation are shortened, leading/trailing silence trimmed) so speech is continuous and does not wait at punctuation boundaries; text stays in the browser; no speech API |
| Server batch and fallback synthesis | `local_tts.py` around Python `neutts==2.1.0` wheel + the same Q8_0 GGUF files in git-ignored `vendor/neutts/models/`: CPU-only ggml runtime (no GPU, no PyTorch; optional Apple Neural Engine Core ML when present), 24 kHz mono PCM16 WAV, sentence/clause batching, speed 0.5x-2.0x via ffmpeg pitch-preserving `atempo`, local TinyASR word-timing alignment (`speech_timing.py`) | Zivo server process; used for background audiobook/audio lesson narration and `/api/tts/async` or `/api/chat` server fallback; no external speech API, no credentials at runtime, `telemetry=False` |

TinyASR packs cover 75 languages overall; Zivo ships the two packs matching the
app's supported recognition languages (`en`, `es`, `hi`, `mr`; the packs also
recognise `it`, `pt`, `ur`). Each pack is ~30-38 MiB gzipped (~35-43 MB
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
- The client maps `en`/`es` -> `en-es-it-pt.tzf`, `hi`/`mr` -> `hi-mr-ur.tzf`;
  `languageCode(raw)` normalises BCP-47 tags and aliases to those codes
  (unknown -> `en`).

Live orb integration (`web/index.html`):

- `startRecording` captures 16 kHz mono PCM with the existing ScriptProcessor
  graph (browser-rate resampling via `resampleTo16k`), creates a local
  `ZivoTinyASR.startLive` session and feeds chunks every 250 ms. TinyASR session
  `commit`/`partial` events update the existing committed/tentative live bubble
  and dictation pace meta. The preferred language pack is preloaded silently
  when the app opens (and when the learner changes voice language), so the
  model is ready before the first voice tap; no download progress is shown in
  the composer hint. The route marks assets immutable and long-cached, so each
  pack downloads once per browser and reuses the HTTP cache afterward.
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
with `Cache-Control: public, max-age=31536000, immutable`, ETag/304 support and a
strict allowlist in `local_asr.client_asset_path` (no path traversal). The
browser worker requests assets with a version query (`&v=...`); bump
`ASSET_VERSION` in `tinyasr_worker.js` if a pinned model file ever changes. The
relaxed-SIMD build is used when `WebAssembly.validate` accepts it, otherwise the
plain build.

## Server-side background path

`local_asr.py` loads the native library (`libtinyasr`) via `ctypes` and caches
one loaded model per pack. It remains the runtime for:

- uploaded audio lessons/ingestion (`audio_ingest.py`, ETA audio/ASR DAGs) and
  long audio chunk stitching into `[MM:SS]` lines;
- TTS word-timing alignment (`speech_timing.py`) of server-synthesized NeuTTS
  WAVs (fallback chat replies and audio lessons);
- automatic server-side language detection with `tinylid`;
- fallback ASR when browser WebAssembly is unavailable.

The production `Dockerfile` builds `libtinyasr.so` in a `rust:1-bookworm`
builder stage (pinned `TINYASR_REV`), copies `tinyasr.wasm` and
`tinyasr-relaxed.wasm` into `/app/vendor/tinyasr/web/`, and downloads the model
packs into `/app/vendor/tinyasr/models/`. Local setup via
`scripts/setup_tinyasr.sh` produces the same layout (plus `vendor/tinyasr/lib/`
and source checkout for local dev).

## NeuTTS Mini 1 weights, engine and runtime layout

The Hugging Face model repository `neuphonic/neutts-mini-1` is gated: accept its
terms once at https://huggingface.co/neuphonic/neutts-mini-1, then authenticate
with a read token (`export HF_TOKEN=<read token>` or `hf auth login`). The token
is needed **only** to download the weights; it is not written into the model
folder or the app, and runtime synthesis uses no credentials.

`scripts/setup_neutts.sh` downloads the files at the pinned revision
`0d00c58515ae2063ef41a9781a64005a0bab6ed0` into git-ignored
`vendor/neutts/models/` (or a folder passed as the first argument). Every file is
verified against the repository's `SHA256SUMS` and already-valid files are kept.
The script fetches `neutts-backbone-q8_0.gguf`, `neutts-decoder-q8_0.gguf`,
`config.json` and `SHA256SUMS`; optional Core ML folders, the Japanese dictionary
and the voice encoder are not downloaded.

Production Docker builds pass the token as a BuildKit secret (`HF_TOKEN`); the
GitHub Actions deploy workflow now passes `secrets.HF_TOKEN`. `scripts/setup_neutts.sh`
runs in the Dockerfile's disposable `model-assets` stage and its output is baked
into `/app/vendor/neutts/models/`. If no `HF_TOKEN` secret is supplied, the image
build logs `NeuTTS weights skipped: pass a HF_TOKEN BuildKit secret to enable
on-device TTS` and the runtime reports speech synthesis unavailable while text
chat keeps working. The same GGUF weights are shared by the server-side
`local_tts.py` engine and the browser WebAssembly engine (served from
`/vendor/neutts/models/`).

### Vendored browser engine and `/vendor/neutts/` route

The browser engine and voice files are tracked under `web/vendor/neutts/` and
served by the app at `/vendor/neutts/` as auth-exempt static assets:

```
web/vendor/neutts/
  neutts-web.mjs          # ~63 KB WebAssembly loader/glue
  neutts-web.wasm         # ~6 MB NeuTTS WebAssembly runtime
  LICENSES.txt            # NeuTTS Open License 1.1 notices and third-party licences
  voices.json             # voice metadata (arthur, nora, javier, valeria)
  voices/
    arthur.mtv            # English male, default
    nora.mtv              # English female
    javier.mtv            # Spanish male, default es
    valeria.mtv           # Spanish female
```

The engine build is an unofficial WebAssembly port of the NeuTTS runtime by
brevitech (`brevitech/neutts-mini-1-web` on Hugging Face / brevitech tools static
Space); Zivo self-hosts copies under the same NeuTTS Open License 1.1, with
notices preserved in `web/vendor/neutts/LICENSES.txt`.

`/vendor/neutts/` serves only files inside `web/vendor/neutts/`, plus the two
GGUF weights from `vendor/neutts/models/` at
`/vendor/neutts/models/neutts-backbone-q8_0.gguf` (54.1 MB) and
`/vendor/neutts/models/neutts-decoder-q8_0.gguf` (24.5 MB). Path traversal and
unknown file names return 404. Model weights are sent with
`Cache-Control: public, max-age=31536000, immutable`; engine/voice assets use
shorter public cache lifetimes. The browser warms the ~80 MB weight pair in the
background when the app opens (silently, with no toast), so the download happens
once and the browser HTTP cache plus the engine's in-memory cache are reused
afterward.

```
vendor/tinyasr/
  lib/libtinyasr.so|dylib
  web/tinyasr.wasm, tinyasr-relaxed.wasm
  models/ en-es-it-pt.tzf, hi-mr-ur.tzf, silero_vad.onnx, tinylid.bin, tinypar.tpar

vendor/neutts/models/
  neutts-backbone-q8_0.gguf   # 54.1 MB backbone
  neutts-decoder-q8_0.gguf    # 24.5 MB audio decoder
  config.json
  SHA256SUMS
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `ZIVO_TINYASR_DIR` | `<repo>/vendor/tinyasr` | TinyASR runtime directory root |
| `ZIVO_TINYASR_LIB` | `$ZIVO_TINYASR_DIR/lib/libtinyasr.{so,dylib}` | Native library override |
| `ZIVO_TINYASR_MODELS_DIR` | `$ZIVO_TINYASR_DIR/models` | Model files directory |
| `ZIVO_TINYASR_WEB_DIR` | `$ZIVO_TINYASR_DIR/web` | Browser WASM directory |
| `ZIVO_TINYASR_THREADS` | `min(4, CPU count)` | SIMD thread count for server native calls |
| `ZIVO_LIVE_LISTEN` | `1` | Set `0` to disable the server live fallback |
| `ZIVO_SPEECH_TIMING` | `1` | Set `0` to skip local TinyASR word-timestamp alignment of server-synthesized WAVs |
| `ZIVO_NEUTTS_MODEL_DIR` | `<repo>/vendor/neutts/models` | Server-side NeuTTS Mini 1 model folder (also the source served at `/vendor/neutts/models/`) |
| `ZIVO_NEUTTS_THREADS` | `min(4, CPU count)` | Server-side NeuTTS ggml thread count (explicit values clamp to 1-8) |
| `ZIVO_NEUTTS_NEURAL_ENGINE` | `background` | Server-side `background`, `wait` or `off`; on Mac NeuTTS uses Core ML / Apple Neural Engine when present |
| `ZIVO_TTS_CACHE` | `1` | Set `0` to disable the server-side synthesized WAV cache |
| `ZIVO_TTS_CACHE_DIR` | `~/.cache/zivo/tts` | Server cache root (non-public tenant schemas use a `tenants/<schema>` subfolder) |
| `ZIVO_TTS_CACHE_MAX_MB` | `500` | Server cache size cap in MB |
| `ZIVO_TTS_CACHE_MAX_FILES` | `2000` | Server cache file-count cap |

Readiness for speech synthesis still comes from `local_tts.tts_available()`
(requires the `neutts` package and both Q8_0 GGUF files); `local_tts.py` also
reports why synthesis is unavailable when the package or weights are missing.
TinyASR readiness (`local_asr.asr_available()`) checks the native library and
server packs; browser assets are served by `/api/tinyasr/asset`.

## Request flows

- **Upload / audio lessons (`audio_ingest.py`, ETA audio/ASR DAGs):** uploaded
  audio and long lesson files are sent to the Zivo server and transcribed
  locally by `local_asr.py` (ffmpeg slices <=10-minute 16 kHz mono WAV chunks;
  TinyASR sentence segments are stitched into `[MM:SS]` transcript lines). No
  external ASR API is called.
- **Live/recorded browser recognition:** orb dictation, blob chat fallback,
  Voice Lab reading/recap/quiz captures, language drills and the Learning Voice
  recorder transcribe in the browser via TinyASR WebAssembly as described in
  the Client-side browser path above; microphone audio stays on the device.
- **Live spoken replies (`/api/chat` with `client_tts: true`):** when
  `window.ZivoClientTTS` is available, the frontend adds `client_tts: true` to
  the spoken `/api/chat` request. The server skips its own synthesis, charges the
  daily `tts_chars` quota, and returns the reply text with `speech_segments` (a
  sentence list of `{i, text}`), `speech_more` when there is more than one
  sentence, `audio_b64: null`, `speech_timing: null` and `voice_speed: 1.0`.
  The browser synthesizes 1x audio locally and applies the learner's 0.5x-2x
  speed with playback rate. A single-sentence reply is one browser synthesis
  call; multi-sentence replies synthesize each sentence locally so the first
  sentence starts quickly. Word reveal falls back to the audio-clock reveal when
  timing is `null`. If `client_tts` is absent or false, the server keeps its
  local `local_tts.py` synthesis fallback and returns `audio_b64` and
  `speech_timing` as before.
- **Live TTS surfaces through `window.ZivoEta.ttsAsync`:** spoken chat replies,
  Listen bar playback, Settings voice samples, Learning chat/voice replay,
  acknowledgement speech, numbers and other live speech call
  `ZivoClientTTS.speak` in the browser first. Only when the browser engine is
  unavailable, cannot load, or the payload has no text (for example
  `message_id`-only requests) does `ttsAsync` fall back to the server
  `POST /api/tts/async` job and `GET /api/tts?key=...` cached WAV path.
- **Browser engine flow:** `web/features/tts_worker.js` imports
  `/vendor/neutts/neutts-web.mjs`, loads the two Q8_0 weights from
  `/vendor/neutts/models/` plus the selected voice `.mtv`, and returns 24 kHz
  mono Float32 PCM. For live speech `client_tts.js` uses the worker's streaming
  job: each PCM chunk is posted to the main thread as soon as the engine emits
  it, passed through a per-part silence tightener (trims leading/trailing
  silence and caps any pause over 0.24 s at 0.18 s), and scheduled on one
  shared Web Audio timeline with a 0.12 s gap between sentence parts. Playback
  starts as soon as the first chunk is ready and never waits for a separate
  synthesis round trip or audio element swap at punctuation, and the worker
  supports cancellation between parts when the learner skips or stops. The
  one-shot `speak()` API still wraps tightened PCM as 24 kHz mono PCM16 WAV,
  caches recent speech in memory, and returns `{client: true, audio_b64,
  audio_sec, speed: 1, timing: null}`. The page silently warms the engine on
  open, so the one-time ~80 MB download is cached and the first spoken reply is
  ready without a notification. Text stays in the browser worker.
- **Server batch and fallback TTS (`POST /api/tts/async`, `GET /api/tts?key=...`,
  `local_tts.py`, audio lessons, audiobooks):** server jobs call
  `local_tts.tts_synthesize` (or `tutor_app.synthesize_cached` for chat/audio
  lesson replies), return/cache 24 kHz mono PCM16 WAV under `ZIVO_TTS_CACHE_DIR`
  or store MP3 chapters for audiobooks. Audiobooks split chapters into
  700-character segments and synthesize on the Zivo server with `local_tts.py`
  through the shared WAV cache without word-alignment ASR calls, then encode
  64 kbps mono MP3. Audio lessons use the cached synthesis path with optional
  local TinyASR timing. Server-synthesized chat fallback replies apply speed
  0.5x-2.0x with ffmpeg pitch-preserving `atempo`.
- **TTS word-timing alignment (`speech_timing.py`):** server-synthesized WAVs
  (fallback chat replies and audio lessons) are decoded locally and passed
  through `local_asr.transcribe_bytes` to get word timestamps; no alignment ASR
  API call is made. The aligned `zivo.speech.v1` schedule (`source:
  local_asr_align`) is cached with the WAV, and older cached WAVs are upgraded
  on replay. `ZIVO_SPEECH_TIMING=0`, missing TinyASR, or any alignment failure
  returns `null`; browser-synthesized live audio always returns `timing: null`
  and the browser uses its audio-clock proportional reveal fallback.
- **Language selection:** the app normalizes supported languages to `en`, `es`,
  `hi`, `mr` (`speech_packs.normalize_language`, fallback `en`). The browser
  engine maps `es` to Spanish voices and everything else to English, with
  Hindi/Marathi using the English voice fallback.

## On-device TTS engines

### Browser live engine (`web/features/client_tts.js`, `web/features/tts_worker.js`)

Live speech runs in the user's browser with no server TTS endpoint. The classic
script `client_tts.js` exposes `window.ZivoClientTTS` with `available()`,
`warmup()`, `speak()`, `stream()`, `status()`, `onStatus()` and `reset()`.
`available()` checks for `Worker`, `WebAssembly`, `fetch`, `Blob` and `btoa`;
`__ZIVO_DISABLE_CLIENT_TTS__ = true` disables it for tests. `speak({text, voice,
language})` applies lightweight speakable cleanup, splits long text into parts
(~220 characters for Latin scripts, 90 Korean, 50 CJK), tightens punctuation
silences, uses a bounded in-memory recent-speech cache, renders PCM to 24 kHz
mono PCM16 WAV, and returns `{ok: true, client: true, audio_b64, audio_sec,
speed: 1, text, timing: null, cached, voice, language}`. `stream({text, parts,
voice, language, speed})` returns a handle with `done`, `stop()`, `pause()`,
`resume()`, `setRate()`, `currentTime()`, `duration()`, `partInfo(i)` and
`partClock(i)`; it schedules processed PCM chunks gaplessly on a shared
`AudioContext` gain node and reports per-part timings for word highlighting and
reveal sync. Spoken chat replies (`playAnswer`) and the simple study
Speak replies / Listen surface use `stream()` when the on-device engine is
available and fall back to the chunked TTS path when it is not.

`tts_worker.js` is a module Web Worker that loads the vendored engine and voices
from `/vendor/neutts/` and the GGUF weights from `/vendor/neutts/models/`. It
serializes jobs, opens the model with the backbone and decoder, selects the
voice `.mtv` with its language transcript, and returns 24 kHz mono Float32 PCM.
The `stream` job posts `pcm` chunks (tagged with the part index) while the
engine speaks, then a `part_done` marker per part and a final `done`; `cancel`
messages stop remaining parts between calls. It reports loading status events
through `onStatus()`; the UI remains silent and warms automatically on page
load. The browser voice mapping matches the app voices:
`arthur` and `nora` for English, `javier` and `valeria` for Spanish, with the
same legacy aliases (`mia`/`chloe`/`af_heart`/`hf_alpha` -> `nora`,
`milo`/`dean`/`hm_omega` -> `arthur`) and English fallback for other languages.

### Server batch and fallback engine (`local_tts.py`)

`local_tts.py` is TTS-only and exposes `tts_provider() == "neutts"`,
`tts_model() == "neuphonic/neutts-mini-1"` and
`tts_label() == "neutts:neuphonic/neutts-mini-1"`. `tts_available()` checks that
the `neutts` package imports and both Q8_0 GGUF files are present and non-empty;
`unavailable_reason()` returns a readable message such as
`The neutts package is not installed on this server.` or
`NeuTTS model files are missing: ... (run scripts/setup_neutts.sh)`.
`tts_synthesize(text, speed=1.0, voice=None, lang=None)` returns
`(audio_b64, elapsed_sec, duration_sec)`.

- **Voices:** the server engine exposes the same voices: `arthur` (English male,
  default), `nora` (English female), `javier` (Spanish male, default for `es`)
  and `valeria` (Spanish female). Legacy voice ids and aliases still resolve:
  `mia`/`chloe`/`af_heart`/`hf_alpha` -> `nora` and
  `milo`/`dean`/`hm_omega` -> `arthur` (case-insensitive). Unknown or empty
  voices fall back to the language default, then `arthur`.
- **Language mapping:** NeuTTS Mini 1 supports nine languages (`en`, `es`, `fr`,
  `de`, `pt`, `it`, `ko`, `zh`, `ja`) with built-in voices; `language_for()`
  normalizes a tag such as `en-us` or `es-MX` to its base code and falls back to
  English for unsupported languages. Zivo's app voice languages remain `en`, `hi`,
  `mr` and `es` (`speech_packs`): English offers `arthur`/`nora`, Spanish offers
  native `javier`/`valeria` (no English fallback), and Hindi/Marathi have no
  on-device voice yet so spoken replies use the English voice fallback
  (`fallback: true` / `voice_fallback: true`).
- **Batching and streaming:** a NeuTTS call speaks at most ~30 s and accepts up
  to 2,000 characters (600 without spaces, such as Chinese or Japanese). Long
  text is split on sentence and clause boundaries into <=350-character pieces
  (120 without spaces) and grouped into batches of <=1,900 characters (560
  without spaces) so no call exceeds the model limits. Each batch uses the
  model's internal streaming `infer_stream(..., sentences=True)` and batches are
  joined with a 0.12 s gap.
- **Speed:** `speed` is clamped to 0.5-2.0 (rounded to two decimals; invalid,
  non-finite or missing values become 1.0). Non-1x server WAVs pass through
  ffmpeg's pitch-preserving `atempo` filter to 24 kHz mono PCM16; if ffmpeg is
  missing or fails, the unfiltered WAV is returned and a warning is logged (once
  for a missing binary).
- **Error handling:** failures raise `TtsError` (alias `LocalTtsError`), a
  readable local error that never includes reply text or credentials: empty text,
  import/load failures, synthesis failures (truncated to 240 chars), empty audio
  and encoding errors. The model is loaded once per process behind an `RLock`, and
  `reset_cache()` closes and drops it for tests or reconfiguration.
- **No credentials or telemetry:** the model is constructed with
  `telemetry=False`, no network is used at runtime, and no Hugging Face token is
  read after setup. `local_tts.py` never logs reply text; the TTS boundary logs
  only provider, model, voice, character count and timings.

## Licences and model provenance

- NeuTTS Mini 1 model and code: NeuTTS Open License 1.1.
- Browser WebAssembly engine: unofficial build of the NeuTTS runtime by
  brevitech (`brevitech/neutts-mini-1-web` on Hugging Face / brevitech tools
  static Space), self-hosted under the same NeuTTS Open License 1.1; notices are
  in `web/vendor/neutts/LICENSES.txt`.
- Voice encoder and Qwen3-TTS components: Apache-2.0.
- Japanese dictionary (not downloaded by `scripts/setup_neutts.sh`): BSD-3-Clause.
- Stock voices come from FLEURS/VCTK (CC BY 4.0) and Common Voice (CC0).
- TinyASR: Apache-2.0.

## Health and capability reporting

- `GET /api/health` returns `asr: "tinyasr:TelegramMessenger/TinyASR"`,
  `tts: "neutts:neuphonic/neutts-mini-1"`,
  `speech_providers: {asr: "tinyasr", tts: "neutts"}` and
  `live_asr: "tinyasr-streaming"`; `live_listening` is true when local TinyASR
  assets are ready and `ZIVO_LIVE_LISTEN` is not `0` (browser WebAssembly is
  the primary path; `/api/listening/*` is the fallback). Unauthenticated health
  requests when OAuth is enabled receive the same ASR/TTS labels and
  `speech_providers`.
- `GET /api/ready` reports `subsystems.asr` from `local_asr.asr_available()` and
  `subsystems.tts` from `local_tts.tts_available()`, with degraded-mode messages
  when a native library or model files are missing (`Voice transcription is
  unavailable; typing still works.` / `Voice playback is unavailable; replies
  stay text.`).
- `GET /api/speech/packs` / `/api/voice/language_capabilities` report
  `asr.engine: "tinyasr:TelegramMessenger/TinyASR"`, `provider: "tinyasr"`,
  `model: "TelegramMessenger/TinyASR"`, `languages: ["en","es","hi","mr"]`,
  `on_device: true`, `client_side: true`, `runtime: "browser-wasm"`,
  `available`, with pack notes describing in-browser TinyASR; and the TTS object
  `{engine: "neutts:neuphonic/neutts-mini-1", provider: "neutts", model:
  "neuphonic/neutts-mini-1", on_device: true, available: bool}`. The voice packs
  list `en` (arthur, nora), `es` (javier, valeria), and `hi`/`mr` with English
  fallback metadata.
- `GET /api/voice/capabilities` reports the `SpeechRouter` default ASR adapter as
  `provider: "tinyasr"` and TTS as `provider: "neutts"` with
  `native_timestamps: false` (word timing is aligned locally by `speech_timing.py`
  for server-synthesized audio, while browser live audio uses the audio-clock
  reveal fallback).
- `/vendor/neutts/` serves the vendored browser engine/voices and the two GGUF
  weights as auth-exempt static assets; `/vendor/neutts/models/` supports only
  the two exact weight filenames with immutable long-lived caching. The TinyASR
  browser assets use the separate auth-exempt `/api/tinyasr/asset` allowlist.

## Privacy and security notes

- For live orb dictation and recorded voice captures, microphone audio is
  decoded and recognized inside the browser tab by TinyASR WebAssembly and is
  never uploaded to Zivo or an ASR provider. Only the resulting transcript text
  and timing metadata are sent to chat/voice endpoints.
- Uploaded audio lessons are sent to the Zivo server as files/documents and are
  transcribed locally there by `local_asr` (no external ASR API).
- Live speech synthesis (spoken replies, Listen, voice samples, Learning chat
  voice replay, acknowledgements, numbers) runs on-device in the user's browser
  with NeuTTS Mini 1 WebAssembly. Live reply text stays in the browser and is
  not sent to any speech API or server TTS endpoint; the reply text itself is
  generated by the Pi cloud LLM as before. The speaker model weights (~80 MB)
  and voice files are downloaded once from the Zivo server into device-wide
  Cache Storage (`zivo-tts-model-v1`) plus the browser HTTP cache, so sign-out
  and account switches on the same browser reuse them. Spoken replies and
  simple-study read aloud stream PCM into one continuous Web Audio timeline,
  trim leading/trailing silence and shorten long model pauses after punctuation
  so speech does not wait at punctuation boundaries.
- Background audiobook and audio lesson narration is synthesized on the Zivo
  server with `local_tts.py` (no external speech API).
- What still leaves the server: Pi LLM calls to the selected Command Code or
  OpenCode Go provider, Google sign-in, and optional web research queries and
  pages when used. The per-account daily `tts_chars` quota (default 60,000) still
  applies to spoken replies, and `ZIVO_DAILY_API_CALLS` / ASR call quotas are
  unchanged. The browser requests only same-origin `/api/tinyasr/asset` and
  `/vendor/neutts/` assets and model weights.
- The browser asset endpoints only serve their static allowlists, with
  streaming reads, ETag caching and no directory access. No credentials or audio
  are logged by `local_asr.py`, `local_tts.py` or the browser modules.
- The Hugging Face token is used only during setup or a Docker build to download
  the gated weights; `scripts/setup_neutts.sh` writes it to a temporary header
  file that is deleted, and the model's usage telemetry is disabled
  (`telemetry=False`).
- Model files are checksum-verified by `scripts/setup_neutts.sh`; TinyASR checks
  its packs on load, and failures surface as readable `TtsError` / `AsrError`
  messages. Zivo adds no own analytics or telemetry.

## Local verification

```bash
sh scripts/setup_tinyasr.sh
sh scripts/setup_neutts.sh
.venv/bin/python scripts/check_speech.py
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python -m unittest \
  test_local_asr test_client_asr test_local_tts test_client_tts \
  test_live_listening test_speech_timing test_audio_ingest test_reading_coach \
  test_eta_dags test_eta_async_ops test_i18n_language test_tts_pipeline -v
```

`scripts/setup_neutts.sh` requires accepting the model terms and a read token
(`HF_TOKEN` or `hf auth login`). When the weights are not installed,
`scripts/check_speech.py` prints `Local NeuTTS is not ready: ...` and exits 1;
run `.venv/bin/python scripts/check_speech.py --no-tts --audio sample_answer.wav`
to check ASR only. The live TTS check covers English (`--voice arthur`) and
Spanish (`--lang es --voice javier`) on the server-side `local_tts` engine. Unit
tests in `test_local_tts.py` use a fake model and need no weights or network;
`test_client_tts.py` covers `/vendor/neutts/*` asset routes, licensing, client
helper Node tests (including punctuation silence tightening and streaming
wiring), while `test_client_asr.py` covers the browser TinyASR asset route and
client helpers. `test_history_db.py` asserts that `/api/chat` with
`client_tts: true` returns `speech_segments` and no server audio. The browser
WebAssembly engine was verified in headless Chromium for English
(`arthur`/`nora`) and Spanish (`javier`/`valeria`) voices, with 24 kHz WAV output,
recent-speech caching and a one-time ~80 MB model load.

Measured locally on an Apple M5 Pro (Chrome WebAssembly single-thread worker):
12.26 s `sample_answer.wav` transcribed in-browser in ~0.54 s after a ~0.44 s
first load from a local server; live orb streaming produced committed/tentative
text via `ZivoTinyASR.startLive` with no `/api/listening/*` calls; server native
TinyASR transcribed the same clip in ~0.12 s hot (~0.18 s live final). In
headless Chromium, after the model loaded, browser NeuTTS Mini 1 synthesis took
~1-1.5 s for 2.5-4.2 s of 24 kHz audio across the English and Spanish voices.
Server-side `local_tts.py` uses the same Q8_0 weights for batch and fallback
narration; no separate server-side NeuTTS benchmark is recorded in this checkout.
