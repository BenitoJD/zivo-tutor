#!/usr/bin/env python3
"""Unit + optional live tests for local_asr (Telegram TinyASR on-device ASR)."""
import os
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

import local_asr

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / "sample_answer.wav"


class LocalAsrConfigTests(unittest.TestCase):
    def test_provider_identity_and_language_normalization(self):
        self.assertEqual(local_asr.asr_provider(), "tinyasr")
        self.assertEqual(local_asr.asr_model(), "TelegramMessenger/TinyASR")
        self.assertEqual(local_asr.asr_label(), "tinyasr:TelegramMessenger/TinyASR")
        self.assertEqual(local_asr.normalise_language("en-US"), "en")
        self.assertEqual(local_asr.normalise_language("Spanish"), "es")
        self.assertEqual(local_asr.normalise_language("hi_IN"), "hi")
        self.assertEqual(local_asr.normalise_language("Marathi"), "mr")
        self.assertEqual(local_asr.normalise_language("xx-YY"), "")
        self.assertEqual(local_asr._app_language("xx-YY"), "en")

    def test_pcm16k_wav_encoding_and_empty_audio_error(self):
        raw = local_asr.pcm16k_wav_bytes(np.zeros(16000, dtype="float32"))
        info = sf.info(__import__("io").BytesIO(raw))
        self.assertEqual(raw[:4], b"RIFF")
        self.assertEqual(info.samplerate, 16000)
        self.assertEqual(info.channels, 1)
        with self.assertRaises(local_asr.AsrError):
            local_asr.transcribe_pcm(np.zeros(0, dtype="float32"), language="en")
        with self.assertRaises(local_asr.AsrError):
            local_asr.transcribe_bytes(b"", language="en")

    def test_join_units_respects_join_flag(self):
        units = [
            {"text": "Hello", "join": False},
            {"text": "world", "join": False},
            {"text": ".", "join": True},
        ]
        self.assertEqual(local_asr._join_units(units), "Hello world.")
        self.assertEqual(local_asr._join_units([{"text": "你", "join": False}, {"text": "好", "join": True}]), "你好")

    def test_unavailable_is_readable_without_runtime(self):
        with mock.patch.object(local_asr, "_load_lib", return_value=None), \
             mock.patch.object(local_asr, "lib_candidates", return_value=[]):
            self.assertFalse(local_asr.asr_available())
            self.assertIn("TinyASR", local_asr.unavailable_reason())


@unittest.skipUnless(local_asr.asr_available(), "local TinyASR library/model packs not installed")
class LocalAsrLiveModelTests(unittest.TestCase):
    def test_transcribes_sample_audio_with_timestamps(self):
        raw = SAMPLE.read_bytes()
        res = local_asr.transcribe_bytes(raw, filename="sample_answer.wav", mime="audio/wav", language="en")
        self.assertEqual(res["language"], "en")
        self.assertEqual(res["model"], "TelegramMessenger/TinyASR")
        self.assertIn("computer science student", res["text"])
        self.assertIn("software developer", res["text"])
        self.assertTrue(res["words"])
        self.assertTrue(all(w["end"] >= w["start"] >= 0 for w in res["words"]))
        self.assertIsInstance(res["segments"], list)
        self.assertGreater(res["duration"], 12.0)

    def test_pcm_path_matches_bytes_and_auto_detects_english(self):
        pcm, sr = sf.read(str(SAMPLE), dtype="float32")
        self.assertEqual(sr, 16000)
        res = local_asr.transcribe_pcm(pcm, language="en", fast=True)
        self.assertIn("ticket-booking website", res["text"])
        auto = local_asr.transcribe_pcm(pcm, language=None)
        self.assertEqual(auto["language"], "en")


if __name__ == "__main__":
    unittest.main(verbosity=2)
