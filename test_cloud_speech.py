#!/usr/bin/env python3
"""Unit tests for cloud_speech (DeepInfra Nemotron ASR + MiMo TTS adapters)."""
import base64
import io
import json
import os
import unittest
from unittest import mock

import soundfile as sf

import cloud_speech


class _Resp:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text is not None else json.dumps(payload or {})

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeCtx:
    """Minimal context manager for patching os.environ."""

    def __init__(self, values):
        self._values = values
        self._old = None

    def __enter__(self):
        self._old = dict(os.environ)
        for k in ("ZIVO_ASR_PROVIDER", "ZIVO_TTS_PROVIDER", "DEEPINFRA_API_KEY",
                  "ZIVO_DEEPINFRA_API_KEY", "ZIVO_TTS_VOICE", "ZIVO_TTS_INSTRUCT",
                  "ZIVO_ASR_MODEL", "ZIVO_TTS_MODEL", "DEEPINFRA_BASE_URL"):
            os.environ.pop(k, None)
        os.environ.update(self._values)
        return self

    def __exit__(self, *a):
        os.environ.clear()
        os.environ.update(self._old)
        return False


def _fake_wav(seconds=1.0, sr=24000):
    buf = io.BytesIO()
    sf.write(buf, [0.0] * int(sr * seconds), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class ProviderConfigTests(unittest.TestCase):
    def test_cloud_only_providers_available_only_with_key(self):
        with _FakeCtx({}):
            self.assertEqual(cloud_speech.asr_provider(), "deepinfra")
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertFalse(cloud_speech.asr_available())
            self.assertFalse(cloud_speech.tts_available())
            self.assertEqual(cloud_speech.asr_label(), "deepinfra:nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b")
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            self.assertEqual(cloud_speech.asr_provider(), "deepinfra")
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertTrue(cloud_speech.asr_available())
            self.assertTrue(cloud_speech.tts_available())
            self.assertEqual(cloud_speech.asr_label(), "deepinfra:nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b")
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")

    def test_models_env_and_no_local_fallback(self):
        with _FakeCtx({"ZIVO_ASR_PROVIDER": "local", "ZIVO_TTS_PROVIDER": "local",
                       "ZIVO_ASR_MODEL": "nvidia/Nemotron-3.5-ASR-Custom",
                       "ZIVO_TTS_MODEL": "XiaomiMiMo/MiMo-V2.5-tts"}):
            # Legacy provider env vars cannot switch speech back to local models.
            self.assertEqual(cloud_speech.asr_provider(), "deepinfra")
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertEqual(cloud_speech.asr_label(), "deepinfra:nvidia/Nemotron-3.5-ASR-Custom")
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")
            self.assertFalse(cloud_speech.asr_available())

    def test_voice_mapping_and_speed_instruction(self):
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            self.assertEqual(cloud_speech.voice_for("Mia", "en-us"), "Mia")
            self.assertEqual(cloud_speech.voice_for("Chloe", "en-us"), "Chloe")
            self.assertEqual(cloud_speech.voice_for("af_heart", "en-us"), "Mia")
            self.assertEqual(cloud_speech.voice_for("hf_alpha", "hi"), "Chloe")
            self.assertEqual(cloud_speech.voice_for("hm_omega", "hi"), "Milo")
            self.assertEqual(cloud_speech.voice_for(None, "hi"), "茉莉")
            self.assertEqual(cloud_speech.voice_for(None, "zh"), "冰糖")
            self.assertEqual(cloud_speech.voice_for(None, "xx"), "Mia")
            self.assertNotIn("slowly", cloud_speech.style_for(1.0))
            self.assertIn("slowly", cloud_speech.style_for(0.5))
            self.assertIn("brisk", cloud_speech.style_for(1.5))
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key", "ZIVO_TTS_VOICE": "Dean",
                       "ZIVO_TTS_INSTRUCT": "Calm."}):
            self.assertEqual(cloud_speech.voice_for("Mia", "en-us"), "Dean")
            self.assertEqual(cloud_speech.style_for(1.0), "Calm.")


class AsrTests(unittest.TestCase):
    def test_transcribe_bytes_sends_multipart_and_parses_verbose_json(self):
        payload = {"text": "  Hello world.  ", "duration": 1.25, "language": "en",
                   "words": [{"word": "Hello", "start": 0.0, "end": 0.5}], "segments": [],
                   "request_id": "r1"}
        resp = _Resp(200, payload)
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post", return_value=resp) as post:
                out = cloud_speech.transcribe_bytes(b"RIFFfake", filename="a.wav", mime="audio/wav", language="en")
        self.assertEqual(out["text"], "Hello world.")
        self.assertEqual(out["duration"], 1.25)
        self.assertEqual(out["language"], "en")
        self.assertEqual(out["model"], "nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b")
        self.assertEqual(len(out["words"]), 1)
        self.assertEqual(out["request_id"], "r1")
        self.assertTrue(out["secs"] >= 0)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.deepinfra.com/v1/audio/transcriptions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")
        fields = dict([(k, v) for k, v in kwargs["data"]])
        self.assertEqual(fields["model"], "nvidia/Nemotron-3.5-ASR-Streaming-Multilingual-0.6b")
        self.assertEqual(fields["response_format"], "verbose_json")
        self.assertEqual(fields["language"], "en")
        self.assertEqual(kwargs["files"][0][1][0], "a.wav")
        self.assertEqual(kwargs["files"][0][1][2], "audio/wav")

    def test_missing_key_and_http_error_are_readable(self):
        with _FakeCtx({}):
            with self.assertRaises(cloud_speech.CloudSpeechError) as cm:
                cloud_speech.transcribe_bytes(b"RIFF")
            self.assertIn("DEEPINFRA_API_KEY", str(cm.exception))
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            resp = _Resp(400, text='{"error":"bad audio"}')
            with mock.patch.object(cloud_speech, "_http_post", return_value=resp):
                with self.assertRaises(cloud_speech.CloudSpeechError) as cm:
                    cloud_speech.transcribe_bytes(b"RIFF")
            self.assertIn("HTTP 400", str(cm.exception))
            self.assertNotIn("test-key", str(cm.exception))

    def test_retry_transient_then_succeed(self):
        ok = _Resp(200, {"text": "ok", "duration": 1})
        bad = _Resp(503, text="busy")
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key", "ZIVO_SPEECH_RETRIES": "1"}):
            with mock.patch.object(cloud_speech, "_http_post", side_effect=[bad, ok]) as post, \
                    mock.patch.object(cloud_speech.time, "sleep"):
                out = cloud_speech.transcribe_bytes(b"RIFF")
        self.assertEqual(out["text"], "ok")
        self.assertEqual(post.call_count, 2)

    def test_pcm16k_wav_encoding(self):
        pcm = [0.0] * 16000
        raw = cloud_speech.pcm16k_wav_bytes(pcm)
        info = sf.info(io.BytesIO(raw))
        self.assertEqual(raw[:4], b"RIFF")
        self.assertEqual(info.samplerate, 16000)
        self.assertEqual(info.channels, 1)
        self.assertAlmostEqual(info.duration, 1.0, places=2)
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post", return_value=_Resp(200, {"text": "hi", "duration": 1.0})) as post:
                out = cloud_speech.transcribe_pcm(pcm)
        self.assertEqual(out["text"], "hi")
        raw_sent = post.call_args.kwargs["files"][0][1][1]
        self.assertTrue(raw_sent.startswith(b"RIFF"))

    def test_fast_pcm_transcription_uses_compact_json(self):
        pcm = [0.0] * 16000
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post",
                                   return_value=_Resp(200, {"text": "fast text"})) as post:
                out = cloud_speech.transcribe_pcm(pcm, fast=True)
        self.assertEqual(out["text"], "fast text")
        self.assertEqual(out["words"], [])
        self.assertEqual(out["segments"], [])
        fields = dict(post.call_args.kwargs["data"])
        self.assertEqual(fields["response_format"], "json")
        self.assertNotIn("timestamp_granularities[]", fields)


class TtsTests(unittest.TestCase):
    def test_tts_synthesize_parses_data_url_and_metadata(self):
        wav = _fake_wav(1.5, 24000)
        data_url = "data:audio/wav;base64," + base64.b64encode(wav).decode()
        resp = _Resp(200, {"audio": data_url, "input_character_length": 7})
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post", return_value=resp) as post:
                b64, secs, dur = cloud_speech.tts_synthesize("Hi tutor", speed=1.0, voice="af_heart", lang="en-us")
        raw = base64.b64decode(b64)
        self.assertEqual(raw, wav)
        self.assertAlmostEqual(dur, 1.5, places=2)
        self.assertTrue(secs >= 0)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.deepinfra.com/v1/inference/XiaomiMiMo/MiMo-V2.5-tts")
        self.assertEqual(kwargs["json"]["text"], "Hi tutor")
        self.assertEqual(kwargs["json"]["voice"], "Mia")
        self.assertEqual(kwargs["json"]["output_format"], "wav")
        self.assertIn("tutor", kwargs["json"]["instruct"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")

    def test_tts_speed_instruction_and_errors(self):
        wav = _fake_wav(0.5, 24000)
        resp = _Resp(200, {"audio": "data:audio/wav;base64," + base64.b64encode(wav).decode()})
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post", return_value=resp) as post:
                cloud_speech.tts_synthesize("Fast", speed=1.5)
            self.assertIn("brisk", post.call_args.kwargs["json"]["instruct"])
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            with mock.patch.object(cloud_speech, "_http_post", return_value=_Resp(200, {"audio": ""})):
                with self.assertRaises(cloud_speech.CloudSpeechError):
                    cloud_speech.tts_synthesize("No audio")
            with mock.patch.object(cloud_speech, "_http_post", return_value=_Resp(404, text="not found")):
                with self.assertRaises(cloud_speech.CloudSpeechError) as cm:
                    cloud_speech.tts_synthesize("Missing")
                self.assertIn("HTTP 404", str(cm.exception))
        with _FakeCtx({}):
            with self.assertRaises(cloud_speech.CloudSpeechError):
                cloud_speech.tts_synthesize("No key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
