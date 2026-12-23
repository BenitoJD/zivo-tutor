#!/usr/bin/env python3
"""Persistent local TTS cache tests (WAV validation, atomic cache, LRU prune, segments)."""
import base64
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path

import tts_cache


def wav_b64(samples=120):
    data = b"\x00\x00" * samples
    hdr = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " +
           struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", len(data)))
    return base64.b64encode(hdr + data).decode("ascii")


class TtsCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zivo_tts_test_")
        self.old_env = {k: os.environ.get(k) for k in ("ZIVO_TTS_CACHE", "ZIVO_TTS_CACHE_DIR", "ZIVO_TTS_CACHE_MAX_FILES", "ZIVO_TTS_CACHE_MAX_MB")}
        os.environ["ZIVO_TTS_CACHE"] = "1"
        os.environ["ZIVO_TTS_CACHE_DIR"] = self.tmp.name
        os.environ.pop("ZIVO_TTS_CACHE_MAX_FILES", None)
        os.environ.pop("ZIVO_TTS_CACHE_MAX_MB", None)

    def tearDown(self):
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_keys_and_wav_detection(self):
        k1 = tts_cache.cache_key("Hello there.", 1.0)
        self.assertEqual(k1, tts_cache.cache_key("Hello there.", 1.0))
        self.assertEqual(len(k1), 64)
        self.assertNotEqual(k1, tts_cache.cache_key("Hello there.", 1.25))
        self.assertNotEqual(k1, tts_cache.cache_key("Hello there.", 1.0, voice="hf_alpha"))
        self.assertTrue(tts_cache.is_wav_b64(wav_b64()))
        self.assertFalse(tts_cache.is_wav_b64("not-base64-at-all"))
        self.assertFalse(tts_cache.is_wav_b64(base64.b64encode(b"RIFF" + b"\x00" * 30).decode()))
        self.assertFalse(tts_cache.is_wav_b64(None))
        self.assertFalse(tts_cache.is_wav_b64(""))

    def test_put_get_stats_and_disable(self):
        wav = wav_b64()
        key = tts_cache.cache_key("Photosynthesis converts light.", 1.0)
        self.assertIsNone(tts_cache.get_cached(key))
        timing = {"schema": "zivo.speech.v1", "duration": 1.25, "speed": 1.0, "words": []}
        self.assertTrue(tts_cache.put_cached(key, wav, text="Photosynthesis converts light.", speed=1.0, duration=1.25, speech_timing=timing))
        got = tts_cache.get_cached(key)
        self.assertIsNotNone(got)
        self.assertEqual(got["audio_b64"], wav)
        self.assertEqual(got["speed"], 1.0)
        self.assertEqual(got["voice"], "af_heart")
        self.assertAlmostEqual(got["duration"], 1.25)
        self.assertEqual(got["speech_timing"], timing)
        self.assertTrue((Path(self.tmp.name) / (key + ".wav")).is_file())
        st = tts_cache.cache_stats()
        self.assertTrue(st["enabled"])
        self.assertEqual(st["files"], 1)
        self.assertEqual(st["bytes"], len(base64.b64decode(wav)))
        self.assertEqual(st["max_files"], 2000)
        self.assertFalse(tts_cache.put_cached(tts_cache.cache_key("bad"), "bm90IGEgd2F2"))
        os.environ["ZIVO_TTS_CACHE"] = "0"
        self.assertIsNone(tts_cache.get_cached(key))
        self.assertFalse(tts_cache.put_cached(tts_cache.cache_key("off"), wav))
        self.assertFalse(tts_cache.cache_stats()["enabled"])

    def test_prune_latest_entries_survive(self):
        os.environ["ZIVO_TTS_CACHE_MAX_FILES"] = "10"
        wav = wav_b64()
        keys = []
        for i in range(14):
            key = tts_cache.cache_key("Sentence number %d." % i, 1.0)
            keys.append(key)
            self.assertTrue(tts_cache.put_cached(key, wav, text="Sentence number %d." % i))
            time.sleep(0.012)
        wavs = list(Path(self.tmp.name).glob("*.wav"))
        self.assertLessEqual(len(wavs), 10)
        self.assertGreaterEqual(len(wavs), 8)
        self.assertIsNotNone(tts_cache.get_cached(keys[-1]))
        self.assertIsNone(tts_cache.get_cached(keys[0]))
        self.assertFalse((Path(self.tmp.name) / (keys[0] + ".json")).exists())

    def test_split_sentences_and_segment_list(self):
        parts = tts_cache.split_sentences("Dr. Rao paid 3.50 dollars. Next one! Third? Last line")
        self.assertEqual(parts, ["Dr. Rao paid 3.50 dollars.", "Next one!", "Third?", "Last line"])
        self.assertEqual(tts_cache.split_sentences(""), [])
        segs = tts_cache.build_segment_list("Dr. Rao paid 3.50 dollars. Next one!")
        self.assertEqual([s["text"] for s in segs], ["Dr. Rao paid 3.50 dollars.", "Next one!"])
        self.assertEqual([s["i"] for s in segs], [0, 1])
        timing = {"segments": [{"text": "Alpha.", "start": 0.0, "end": 1.0}, {"text": "Beta.", "start": 1.0, "end": 2.0}]}
        timed = tts_cache.build_segment_list("ignored", timing)
        self.assertEqual([(s["text"], s["start"], s["end"]) for s in timed], [("Alpha.", 0.0, 1.0), ("Beta.", 1.0, 2.0)])


if __name__ == "__main__":
    unittest.main()
