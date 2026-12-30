#!/usr/bin/env python3
"""Live check for Zivo's on-device speech stack (TinyASR + NeuTTS Mini 1).

Usage:
  .venv/bin/python scripts/check_speech.py [--no-tts] [--audio sample_answer.wav]

Both engines run locally: no API keys and no network calls. TTS needs the
`neutts` package plus the model files fetched by scripts/setup_neutts.sh.
"""
from __future__ import annotations

import argparse
import base64
import io
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import soundfile as sf

import local_asr
import local_tts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default=str(ROOT / "sample_answer.wav"))
    ap.add_argument("--text", default="Hello from Zivo. Speech is connected.")
    ap.add_argument("--voice", default="arthur")
    ap.add_argument("--lang", default="en-us")
    ap.add_argument("--no-tts", action="store_true")
    args = ap.parse_args()

    print("ASR provider=%s label=%s available=%s" % (
        local_asr.asr_provider(), local_asr.asr_label(),
        "yes" if local_asr.asr_available() else "no"))
    print("TTS provider=%s label=%s available=%s" % (
        local_tts.tts_provider(), local_tts.tts_label(),
        "yes" if local_tts.tts_available() else "no"))
    if not local_asr.asr_available():
        print("Local TinyASR is not ready: %s" % (local_asr.unavailable_reason() or "missing model files"))
        return 1
    if not args.no_tts and not local_tts.tts_available():
        print("Local NeuTTS is not ready: %s" % (local_tts.unavailable_reason() or "missing model files"))
        return 1

    raw = Path(args.audio).read_bytes()
    t0 = time.time()
    res = local_asr.transcribe_bytes(raw, filename=Path(args.audio).name, mime="audio/wav")
    print("ASR ok: local=%.2fs total=%.2fs words=%d duration=%.2fs language=%s" % (
        res["secs"], time.time() - t0, len(res["text"].split()), res["duration"], res.get("language")))
    print("ASR text: %s" % res["text"][:180])

    if not args.no_tts:
        t0 = time.time()
        b64, secs, dur = local_tts.tts_synthesize(
            args.text, speed=1.0, voice=args.voice, lang=args.lang)
        wav = base64.b64decode(b64)
        info = sf.info(io.BytesIO(wav))
        print("TTS ok: local=%.2fs total=%.2fs audio=%.2fs bytes=%d sr=%d ch=%d voice=%s" % (
            secs, time.time() - t0, dur, len(wav), info.samplerate, info.channels,
            local_tts.voice_for(args.voice, args.lang)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
