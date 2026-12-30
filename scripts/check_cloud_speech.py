#!/usr/bin/env python3
"""Live check for Zivo's speech stack (on-device TinyASR + cloud MiMo TTS).

Usage:
  set -a; . ~/.config/zivo/speech.env; set +a
  .venv/bin/python scripts/check_cloud_speech.py [--no-tts] [--audio sample_answer.wav]

ASR needs no key or network (local TinyASR). TTS requires DEEPINFRA_API_KEY.
Never prints the API key.
"""
from __future__ import annotations

import argparse
import base64
import io
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import soundfile as sf

import cloud_speech
import local_asr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default=str(ROOT / "sample_answer.wav"))
    ap.add_argument("--text", default="Hello from Zivo. Speech is connected.")
    ap.add_argument("--voice", default="af_heart")
    ap.add_argument("--lang", default="en-us")
    ap.add_argument("--no-tts", action="store_true")
    args = ap.parse_args()

    print("ASR provider=%s label=%s available=%s" % (
        local_asr.asr_provider(), local_asr.asr_label(),
        "yes" if local_asr.asr_available() else "no"))
    print("TTS provider=%s label=%s key=%s" % (
        cloud_speech.tts_provider(), cloud_speech.tts_label(),
        "set" if cloud_speech.api_key() else "missing"))
    if not local_asr.asr_available():
        print("Local TinyASR is not ready: %s" % (local_asr.unavailable_reason() or "missing model files"))
        return 1
    if not args.no_tts and cloud_speech.tts_provider() != "deepinfra":
        print("Cloud TTS is not active; source ~/.config/zivo/speech.env first.")
        return 1

    raw = Path(args.audio).read_bytes()
    t0 = time.time()
    res = local_asr.transcribe_bytes(raw, filename=Path(args.audio).name, mime="audio/wav")
    print("ASR ok: local=%.2fs total=%.2fs words=%d duration=%.2fs language=%s" % (
        res["secs"], time.time() - t0, len(res["text"].split()), res["duration"], res.get("language")))
    print("ASR text: %s" % res["text"][:180])

    if not args.no_tts:
        t0 = time.time()
        b64, secs, dur = cloud_speech.tts_synthesize(
            args.text, speed=1.0, voice=args.voice, lang=args.lang)
        wav = base64.b64decode(b64)
        info = sf.info(io.BytesIO(wav))
        print("TTS ok: remote=%.2fs total=%.2fs audio=%.2fs bytes=%d sr=%d ch=%d voice=%s" % (
            secs, time.time() - t0, dur, len(wav), info.samplerate, info.channels,
            cloud_speech.voice_for(args.voice, args.lang)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
