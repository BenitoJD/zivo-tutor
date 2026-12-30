#!/usr/bin/env python3
"""Unit + optional live tests for local_tts (on-device NeuTTS Mini 1 TTS)."""
import base64
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

import local_tts


class _FakeMini:
    """Minimal stand-in for neutts.NeuTTSMini that records calls and yields audio."""

    def __init__(self, seconds_per_char=1.0 / 1000.0, fail=None, empty=False):
        self.calls = []
        self.closed = False
        self.seconds_per_char = seconds_per_char
        self.fail = fail
        self.empty = empty

    def infer_stream(self, text, speaker=None, language=None, sentences=False):
        self.calls.append({"text": text, "speaker": speaker, "language": language, "sentences": sentences})
        if self.fail is not None:
            raise self.fail
        if self.empty:
            return
        count = max(1, int(local_tts.SAMPLE_RATE * max(0.05, len(text) * self.seconds_per_char)))
        samples = np.full(count, 0.25, dtype=np.float32)
        half = count // 2
        yield samples[:half]
        if half < count:
            yield samples[half:]

    def close(self):
        self.closed = True


class _Env:
    def __init__(self, values):
        self._values = values
        self._old = None

    def __enter__(self):
        self._old = dict(os.environ)
        for key in ("ZIVO_NEUTTS_MODEL_DIR", "ZIVO_NEUTTS_THREADS", "ZIVO_NEUTTS_NEURAL_ENGINE"):
            os.environ.pop(key, None)
        os.environ.update(self._values)
        return self

    def __exit__(self, *a):
        os.environ.clear()
        os.environ.update(self._old)
        return False


class LocalTtsConfigTests(unittest.TestCase):
    def tearDown(self):
        local_tts._MODEL = None

    def test_provider_identity(self):
        self.assertEqual(local_tts.tts_provider(), "neutts")
        self.assertEqual(local_tts.tts_model(), "neuphonic/neutts-mini-1")
        self.assertEqual(local_tts.tts_label(), "neutts:neuphonic/neutts-mini-1")

    def test_voice_mapping_and_legacy_aliases(self):
        self.assertEqual(local_tts.voice_for("arthur", "en-us"), "arthur")
        self.assertEqual(local_tts.voice_for("NORA", "en-us"), "nora")
        self.assertEqual(local_tts.voice_for("Mia", "en-us"), "nora")
        self.assertEqual(local_tts.voice_for("Chloe", "en-us"), "nora")
        self.assertEqual(local_tts.voice_for("af_heart", "en-us"), "nora")
        self.assertEqual(local_tts.voice_for("hf_alpha", "hi"), "nora")
        self.assertEqual(local_tts.voice_for("Milo", "hi"), "arthur")
        self.assertEqual(local_tts.voice_for("hm_omega", "en-us"), "arthur")
        self.assertEqual(local_tts.voice_for("Dean", "en-us"), "arthur")
        self.assertEqual(local_tts.voice_for(None, "en-us"), "arthur")
        self.assertEqual(local_tts.voice_for(None, "es"), "javier")
        self.assertEqual(local_tts.voice_for("valeria", "es"), "valeria")
        self.assertEqual(local_tts.voice_for(None, "hi"), "arthur")
        self.assertEqual(local_tts.voice_for(None, "xx"), "arthur")
        self.assertEqual(local_tts.voice_for("unknown-voice", "es"), "javier")

    def test_language_mapping_and_fallback(self):
        self.assertEqual(local_tts.language_for("en-us"), "en")
        self.assertEqual(local_tts.language_for("en-GB"), "en")
        self.assertEqual(local_tts.language_for("es-MX"), "es")
        self.assertEqual(local_tts.language_for("de_DE"), "de")
        self.assertEqual(local_tts.language_for("hi"), "en")
        self.assertEqual(local_tts.language_for("mr"), "en")
        self.assertEqual(local_tts.language_for("xx"), "en")
        self.assertTrue(local_tts.supported_language("es"))
        self.assertTrue(local_tts.supported_language("zh-CN"))
        self.assertFalse(local_tts.supported_language("hi"))
        self.assertFalse(local_tts.supported_language("mr"))

    def test_availability_requires_files_and_package(self):
        with tempfile.TemporaryDirectory() as tmp, _Env({"ZIVO_NEUTTS_MODEL_DIR": tmp}):
            self.assertFalse(local_tts.tts_available())
            self.assertIn("NeuTTS", local_tts.unavailable_reason())
            for name in local_tts.REQUIRED_FILES:
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(b"x")
            with mock.patch.object(local_tts.importlib.util, "find_spec", return_value=object()):
                self.assertEqual(local_tts.unavailable_reason(), "")
                self.assertTrue(local_tts.tts_available())
            with mock.patch.object(local_tts.importlib.util, "find_spec", return_value=None):
                self.assertFalse(local_tts.tts_available())
                self.assertIn("neutts package", local_tts.unavailable_reason())

    def test_env_threads_and_neural_engine(self):
        with _Env({"ZIVO_NEUTTS_THREADS": "2", "ZIVO_NEUTTS_NEURAL_ENGINE": "off"}):
            self.assertEqual(local_tts._threads(), 2)
            self.assertEqual(local_tts._neural_engine(), "off")
        with _Env({"ZIVO_NEUTTS_THREADS": "bogus", "ZIVO_NEUTTS_NEURAL_ENGINE": "bogus"}):
            self.assertGreaterEqual(local_tts._threads(), 1)
            self.assertEqual(local_tts._neural_engine(), "background")

    def test_reset_cache_closes_model(self):
        fake = _FakeMini()
        local_tts._MODEL = fake
        local_tts.reset_cache()
        self.assertTrue(fake.closed)
        self.assertIsNone(local_tts._MODEL)

    def test_get_model_opens_local_folder_without_telemetry(self):
        captured = {}

        class _FakeNeuTTS:
            def __init__(self, folder, **kwargs):
                captured["folder"] = folder
                captured.update(kwargs)

        fake_module = types.SimpleNamespace(NeuTTSMini=_FakeNeuTTS)
        with tempfile.TemporaryDirectory() as tmp, _Env({"ZIVO_NEUTTS_MODEL_DIR": tmp}):
            with mock.patch.dict(sys.modules, {"neutts": fake_module}), \
                 mock.patch.object(local_tts, "unavailable_reason", return_value=""):
                model = local_tts._get_model()
        self.assertIsInstance(model, _FakeNeuTTS)
        self.assertEqual(captured["folder"], tmp)
        self.assertEqual(captured["language"], "en")
        self.assertIs(captured["telemetry"], False)
        self.assertFalse(captured.get("watermark", False))
        local_tts._MODEL = None

    def test_get_model_error_is_readable(self):
        class _Broken:
            def __init__(self, *a, **k):
                raise ValueError("bad engine")

        fake_module = types.SimpleNamespace(NeuTTSMini=_Broken)
        with mock.patch.dict(sys.modules, {"neutts": fake_module}), \
             mock.patch.object(local_tts, "unavailable_reason", return_value=""):
            with self.assertRaises(local_tts.TtsError) as cm:
                local_tts._get_model()
        self.assertIn("could not load", str(cm.exception))
        self.assertIsNone(local_tts._MODEL)


class LocalTtsSynthesisTests(unittest.TestCase):
    def setUp(self):
        self.fake = _FakeMini()
        local_tts._MODEL = self.fake
        local_tts._FFMPEG_WARNED = False

    def tearDown(self):
        local_tts._MODEL = None

    def test_text_batches_respect_neutts_limits(self):
        short = local_tts._text_batches("Hello there. How are you?")
        self.assertEqual(short, ["Hello there. How are you?"])
        long_text = " ".join("Sentence number %d has enough words to stay readable." % i for i in range(80))
        batches = local_tts._text_batches(long_text)
        self.assertGreater(len(batches), 1)
        self.assertTrue(all(len(b) <= local_tts._BATCH_CHARS for b in batches))
        self.assertEqual(" ".join(batches).split(), long_text.split())
        cjk = "这是一个很长的句子，用来测试没有空格时的批处理限制。" * 40
        cjk_batches = local_tts._text_batches(cjk)
        self.assertGreater(len(cjk_batches), 1)
        self.assertTrue(all(len(b) <= local_tts._BATCH_CHARS_NO_SPACE for b in cjk_batches))
        self.assertEqual(len("".join(cjk_batches)), len(cjk))

    def test_synthesize_returns_24k_mono_pcm16_wav(self):
        b64, secs, dur = local_tts.tts_synthesize("Hello world.", speed=1.0, voice="Mia", lang="en-us")
        raw = base64.b64decode(b64)
        self.assertTrue(raw.startswith(b"RIFF"))
        info = sf.info(io.BytesIO(raw))
        self.assertEqual(info.samplerate, 24000)
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.subtype, "PCM_16")
        self.assertGreater(dur, 0.03)
        self.assertGreaterEqual(secs, 0.0)
        self.assertEqual(self.fake.calls, [
            {"text": "Hello world.", "speaker": "nora", "language": "en", "sentences": True},
        ])

    def test_synthesize_batches_long_text_and_preserves_audio(self):
        text = " ".join("Sentence number %d has enough words to stay readable." % i for i in range(80))
        b64, _secs, dur = local_tts.tts_synthesize(text, speed=1.0, voice="arthur", lang="en-us")
        raw = base64.b64decode(b64)
        self.assertTrue(raw.startswith(b"RIFF"))
        self.assertGreater(len(self.fake.calls), 1)
        self.assertTrue(all(len(c["text"]) <= local_tts._BATCH_CHARS for c in self.fake.calls))
        self.assertEqual(" ".join(c["text"] for c in self.fake.calls).split(), text.split())
        self.assertEqual({c["speaker"] for c in self.fake.calls}, {"arthur"})
        self.assertGreater(dur, 1.0)

    def test_speed_changes_duration_with_ffmpeg(self):
        if not __import__("shutil").which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        self.fake.seconds_per_char = 1.0 / 30.0  # ~1 s of audio for the sentence
        text = "This is a speed test sentence."
        _b1, _s1, dur1 = local_tts.tts_synthesize(text, speed=1.0, voice="arthur", lang="en-us")
        _b2, _s2, dur2 = local_tts.tts_synthesize(text, speed=1.5, voice="arthur", lang="en-us")
        self.assertLess(dur2, dur1)
        self.assertAlmostEqual(dur1 / dur2, 1.5, delta=0.12)

    def test_speed_is_clamped_and_skips_without_ffmpeg(self):
        self.assertEqual(local_tts._clamp_speed(9), 2.0)
        self.assertEqual(local_tts._clamp_speed(0.1), 0.5)
        self.assertEqual(local_tts._clamp_speed("bogus"), 1.0)
        raw = b"RIFF" + b"\x00" * 40
        with mock.patch.object(local_tts.shutil, "which", return_value=None):
            self.assertEqual(local_tts._apply_tempo(raw, 1.5), raw)

    def test_errors(self):
        with self.assertRaises(local_tts.TtsError):
            local_tts.tts_synthesize("   ")
        self.fake.fail = RuntimeError("engine exploded")
        with self.assertRaises(local_tts.TtsError) as cm:
            local_tts.tts_synthesize("Hello")
        self.assertIn("NeuTTS synthesis failed", str(cm.exception))
        self.fake.fail = None
        self.fake.empty = True
        with self.assertRaises(local_tts.TtsError) as cm:
            local_tts.tts_synthesize("Hello")
        self.assertIn("no audio", str(cm.exception))


@unittest.skipUnless(local_tts.tts_available(), "NeuTTS Mini 1 model files are not installed")
class LocalTtsLiveModelTests(unittest.TestCase):
    def test_speaks_english_and_spanish(self):
        for text, voice, lang, min_dur in (
            ("Hello from Zivo. Speech is connected.", "arthur", "en-us", 0.5),
            ("Hola desde Zivo. La voz está conectada.", "javier", "es", 0.5),
        ):
            b64, secs, dur = local_tts.tts_synthesize(text, speed=1.0, voice=voice, lang=lang)
            raw = base64.b64decode(b64)
            info = sf.info(io.BytesIO(raw))
            self.assertTrue(raw.startswith(b"RIFF"))
            self.assertEqual(info.samplerate, 24000)
            self.assertEqual(info.channels, 1)
            self.assertGreater(dur, min_dur)
            self.assertGreaterEqual(secs, 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
