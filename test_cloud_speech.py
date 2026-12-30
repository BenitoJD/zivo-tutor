#!/usr/bin/env python3
"""Unit tests for cloud_speech (DeepInfra Xiaomi MiMo TTS adapter; ASR is local TinyASR)."""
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
    def test_cloud_tts_available_only_with_key(self):
        with _FakeCtx({}):
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertFalse(cloud_speech.tts_available())
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")
        with _FakeCtx({"DEEPINFRA_API_KEY": "test-key"}):
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertTrue(cloud_speech.tts_available())
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")

    def test_asr_cloud_api_removed(self):
        # The DeepInfra speech-to-text API has been removed from cloud_speech.
        for removed in ("transcribe_bytes", "transcribe_pcm", "asr_available", "asr_model",
                        "asr_provider", "asr_label", "pcm16k_wav_bytes"):
            self.assertFalse(hasattr(cloud_speech, removed), removed)

    def test_models_env_and_tts_model_override(self):
        with _FakeCtx({"ZIVO_ASR_PROVIDER": "local", "ZIVO_TTS_PROVIDER": "local",
                       "ZIVO_TTS_MODEL": "XiaomiMiMo/MiMo-V2.5-tts"}):
            # Legacy provider env vars cannot switch speech synthesis providers.
            self.assertEqual(cloud_speech.tts_provider(), "deepinfra")
            self.assertEqual(cloud_speech.tts_label(), "deepinfra:XiaomiMiMo/MiMo-V2.5-tts")
            self.assertFalse(cloud_speech.tts_available())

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
