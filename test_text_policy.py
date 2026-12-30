#!/usr/bin/env python3
"""Keep the no-long-dash rule inside the normal unit test suite.

qa_text_policy scans every tracked and untracked non-ignored text file and
checks the runtime sanitizer. This wrapper turns that policy into a unit test
so any em dash, en dash, horizontal bar, figure dash or HTML dash entity added
anywhere in the application fails the suite.
"""
from __future__ import annotations

import contextlib
import io
import unittest

import qa_text_policy


class TextPolicyTests(unittest.TestCase):
    def test_repository_text_has_no_em_or_en_dashes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = qa_text_policy.main()
        report = out.getvalue()
        self.assertEqual(code, 0, report)
        self.assertIn("zero em/en dashes", report)
        self.assertIn("runtime sanitizer verified", report)

    def test_policy_catches_literal_dashes_and_entities(self):
        em = chr(0x2014)
        en = chr(0x2013)
        bar = chr(0x2015)
        figure = chr(0x2012)
        for sample in (
            "Alpha " + em + " beta",
            "Alpha " + en + " beta",
            "Alpha " + bar + " beta",
            "Alpha " + figure + " beta",
            "Alpha &" + "mdash; beta",
            "Alpha &" + "NDASH; beta",
            "Alpha &#" + "8212; beta",
            "Alpha &#x" + "2014; beta",
            "Alpha &" + "horbar; beta",
        ):
            self.assertTrue(qa_text_policy.text_problems(sample), sample)
        for safe in (
            "well-known 6-12 and 480x300",
            "plain ascii hyphen - survives",
            r"escaped \u2014 lets sanitizers match it",
        ):
            self.assertEqual(qa_text_policy.text_problems(safe), [], safe)


if __name__ == "__main__":
    unittest.main(verbosity=2)
