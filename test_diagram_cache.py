#!/usr/bin/env python3
"""Diagram memo cache key tests (provider/model-aware, no local speech models)."""
import os
import tempfile
import unittest
from unittest import mock

import diagram_harness as dh
import llm_models


class DiagramCacheTests(unittest.TestCase):
    def tearDown(self):
        llm_models.invalidate()

    def test_cache_key_is_stable_and_sensitive_and_roundtrips(self):
        args = dict(question="Why does ice float?", explanation="Ice is less dense.", quiz=None,
                    rough_svg="<svg></svg>", raw_reply="raw")
        k1 = dh.diagram_cache_key(**args)
        k2 = dh.diagram_cache_key(**args)
        self.assertEqual(k1, k2)
        self.assertEqual(len(k1), 64)
        k3 = dh.diagram_cache_key(**{**args, "explanation": "Ice floats because it is less dense."})
        self.assertNotEqual(k1, k3)
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"ZIVO_DIAGRAM_CACHE_DIR": td, "ZIVO_DIAGRAM_CACHE": "1"}):
            self.assertIsNone(dh._diagram_cache_get(k1))
            dh._diagram_cache_put(k1, "<svg><title>Ice</title></svg>")
            self.assertEqual(dh._diagram_cache_get(k1), "<svg><title>Ice</title></svg>")
            with mock.patch.dict(os.environ, {"ZIVO_DIAGRAM_CACHE": "0"}):
                self.assertIsNone(dh._diagram_cache_get(k1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
