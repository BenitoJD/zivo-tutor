#!/usr/bin/env python3
"""Regression tests for check_diagram.py - stdlib unittest + real headless Chrome.

Run:  python3 test_check_diagram.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE / "check_diagram.py"
GOOD = HERE / "fixtures" / "good.svg"


def wrap(inner: str, *, viewbox: str = "0 0 480 300", title: str = "Test diagram",
         desc: str = "A test diagram for the checker.", aria: str = "Test diagram") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{viewbox}" role="img" aria-label="{aria}">'
        f"<title>{title}</title><desc>{desc}</desc>{inner}</svg>"
    )


def run(args, timeout: int = 90):
    return subprocess.run([sys.executable, str(CHECKER), *args], capture_output=True,
                          text=True, timeout=timeout)


class CheckerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="zivo-check-test-")
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def write(self, name: str, text: str) -> Path:
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return p

    def check(self, name: str, text: str, *extra: str):
        p = self.write(name, text)
        proc = run([str(p), "--json", *extra])
        self.assertTrue(proc.stdout.strip(), f"no JSON on stdout; stderr={proc.stderr[-500:]}")
        report = json.loads(proc.stdout)
        return proc, report

    def codes(self, report) -> set:
        return {i["code"] for i in report.get("issues", [])}

    # ---- the clean example -------------------------------------------------
    def test_good_fixture_passes_with_clean_metrics(self):
        proc = run([str(GOOD), "--json"])
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-500:])
        r = json.loads(proc.stdout)
        self.assertTrue(r["ok"]); self.assertEqual(r["status"], "pass")
        self.assertEqual(r["errors"], 0); self.assertEqual(r["warnings"], 0)
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["viewBox"], [0, 0, 480, 300])
        self.assertEqual(r["thresholds"]["minFontUnits"], 20.25)
        m = r["metrics"]
        self.assertEqual(m["textCount"], 8); self.assertEqual(m["shapeCount"], 15)
        self.assertEqual(m["textOverlapPairs"], 0); self.assertEqual(m["textRectCrossings"], 0)
        self.assertEqual(m["textLineCrossings"], 0)
        self.assertEqual(m["shapesOutsideViewBox"], 0); self.assertEqual(m["textsTooSmall"], 0)
        self.assertEqual(m["minFontUnits"], 21.0); self.assertGreaterEqual(m["minTextMarginUnits"], 13.0)
        # element detail + CTM mapping sanity: the heading starts at x=24
        heading = next(t for t in r["elements"]["texts"] if t["text"] == "Three states of matter")
        self.assertAlmostEqual(heading["bbox"]["x"], 24.0, delta=1.0)
        self.assertEqual(heading["fontSizeUnits"], 26.0)

    def test_png_is_1000_wide_white_page(self):
        png = self.dir / "preview.png"
        proc = run([str(GOOD), "--json", "--png", str(png)], timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:])
        r = json.loads(proc.stdout)
        self.assertTrue(png.is_file())
        self.assertEqual(r["png"]["width"], 1000)
        self.assertEqual(r["png"]["height"], 640)  # 20 + 960*300/480 + 20
        with open(png, "rb") as fh:
            head = fh.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        self.assertGreater(png.stat().st_size, 5000, "PNG suspiciously small (blank page?)")

    # ---- deliberately broken geometry -------------------------------------
    def test_label_overflowing_a_box(self):
        body = (
            '<rect x="90" y="80" width="180" height="60" rx="10" fill="#fff" stroke="#ccd" stroke-width="2"/>'
            '<text x="100" y="120" font-size="22" fill="#123">This label is much too wide for its box</text>'
        )
        proc, r = self.check("overflow.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(r["ok"])
        self.assertIn("text_crosses_rect_edge", self.codes(r))
        self.assertGreaterEqual(r["metrics"]["textRectCrossings"], 1)
        msg = next(i["message"] for i in r["issues"] if i["code"] == "text_crosses_rect_edge")
        self.assertIn("straddles the edge of rect #1", msg)
        self.assertIn("widen the rect", msg)

    def test_overlapping_labels(self):
        body = (
            '<text x="200" y="100" font-size="22" fill="#123">Alpha label</text>'
            '<text x="220" y="108" font-size="22" fill="#123">Beta label</text>'
        )
        proc, r = self.check("overlap.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("text_text_overlap", self.codes(r))
        self.assertEqual(r["metrics"]["textOverlapPairs"], 1)
        msg = next(i["message"] for i in r["issues"] if i["code"] == "text_text_overlap")
        self.assertIn("overlap", msg)

    def test_tiny_text(self):
        body = '<text x="100" y="100" font-size="12" fill="#123">tiny label</text>'
        proc, r = self.check("tiny.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("text_too_small", self.codes(r))
        msg = next(i["message"] for i in r["issues"] if i["code"] == "text_too_small")
        self.assertIn("20.25u minimum", msg)
        self.assertEqual(r["metrics"]["textsTooSmall"], 1)

    def test_text_outside_margin(self):
        body = '<text x="2" y="100" font-size="22" fill="#123">edge label</text>'
        proc, r = self.check("margin.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("text_outside_margin", self.codes(r))
        msg = next(i["message"] for i in r["issues"] if i["code"] == "text_outside_margin")
        self.assertIn("left edge is 2u from the edge (min 8u)", msg)
        self.assertIn("Move it right by 6u", msg)

    def test_line_crossing_label_is_reported(self):
        body = (
            '<text x="200" y="120" font-size="22" fill="#123">Crossed label</text>'
            '<line x1="170" y1="114" x2="360" y2="114" stroke="#2456e6" stroke-width="3"/>'
        )
        proc, r = self.check("line_cross.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("text_line_overlap", self.codes(r))
        self.assertEqual(r["metrics"]["textLineCrossings"], 1)
        msg = next(i["message"] for i in r["issues"] if i["code"] == "text_line_overlap")
        self.assertIn("Crossed label", msg)
        self.assertIn("<line>", msg)

    def test_connector_stopping_before_label_passes(self):
        body = (
            '<text x="200" y="120" font-size="22" fill="#123">Clear label</text>'
            '<line x1="120" y1="114" x2="184" y2="114" stroke="#2456e6" stroke-width="3"/>'
        )
        proc, r = self.check("line_clear.svg", wrap(body))
        self.assertEqual(proc.returncode, 0, proc.stdout[-1500:])
        self.assertTrue(r["ok"])
        self.assertEqual(r["metrics"]["textLineCrossings"], 0)

    def test_shape_outside_viewbox(self):
        body = (
            '<rect x="400" y="270" width="100" height="40" fill="#dde"/>'
            '<text x="24" y="100" font-size="22" fill="#123">a normal label</text>'
        )
        proc, r = self.check("shapes.svg", wrap(body))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("shape_outside_viewbox", self.codes(r))
        msg = next(i["message"] for i in r["issues"] if i["code"] == "shape_outside_viewbox")
        self.assertIn("extends outside the viewBox", msg)
        self.assertIn("right by 20u", msg)
        self.assertEqual(r["metrics"]["shapesOutsideViewBox"], 1)

    # ---- transforms / defs / markers --------------------------------------
    def test_groups_transforms_defs_markers_are_measured_correctly(self):
        body = (
            '<defs>'
            '<linearGradient id="tg"><stop offset="0" stop-color="#eef"/></linearGradient>'
            '<marker id="ta" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto">'
            '<path d="M0 0 L10 5 L0 10 Z" fill="#2456e6"/></marker>'
            '</defs>'
            '<rect x="0" y="0" width="480" height="300" fill="url(#tg)"/>'
            '<g transform="translate(24 60)">'
            '<rect x="0" y="0" width="220" height="100" rx="12" fill="#fff" stroke="#cbd5e1" stroke-width="2"/>'
            '<text x="12" y="60" font-size="22" font-weight="700" fill="#14213d">Translated label</text>'
            '</g>'
            '<g transform="translate(270 60) scale(1.5)">'
            '<rect x="0" y="0" width="120" height="70" rx="10" fill="#fff" stroke="#cbd5e1" stroke-width="2"/>'
            '<text x="12" y="34" font-size="15" font-weight="700" fill="#14213d">Scaled</text>'
            '</g>'
            '<line x1="248" y1="110" x2="264" y2="110" stroke="#2456e6" stroke-width="2" marker-end="url(#ta)"/>'
        )
        proc, r = self.check("transforms.svg", wrap(body))
        self.assertEqual(proc.returncode, 0, json.dumps(r.get("issues"), indent=1)[:2000])
        self.assertTrue(r["ok"])
        texts = {t["text"]: t for t in r["elements"]["texts"]}
        # translated text is at x=36 in viewBox coords (not x=12)
        self.assertAlmostEqual(texts["Translated label"]["bbox"]["x"], 36.0, delta=2.0)
        # scale(1.5) turns a 15px font into a 22.5u effective size -> passes the 20.25u floor
        self.assertEqual(texts["Scaled"]["fontSizeUnits"], 22.5)
        self.assertEqual(r["thresholds"]["minFontUnits"], 20.25)

    # ---- structure / CLI ---------------------------------------------------
    def test_missing_accessibility_contract_is_an_error(self):
        text = GOOD.read_text(encoding="utf-8")
        text = text.replace('role="img" ', "", 1)
        text = text.replace("  <title>Three states of matter</title>\n", "", 1)
        proc, r = self.check("no_contract.svg", text)
        self.assertEqual(proc.returncode, 1)
        codes = self.codes(r)
        self.assertIn("root_missing_role", codes)
        self.assertIn("root_missing_title", codes)
        self.assertTrue(any("role=\"img\"" in i["message"] for i in r["issues"] if i["code"] == "root_missing_role"))

    def test_dangerous_markup_is_rejected_structurally(self):
        text = GOOD.read_text(encoding="utf-8").replace("</svg>", "<script>alert(1)</script></svg>")
        proc, r = self.check("unsafe.svg", text)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(r["status"], "fail")
        self.assertEqual(self.codes(r), {"invalid_svg"})
        self.assertIn("forbidden SVG element <script>", r["issues"][0]["message"])

    def test_warnings_do_not_fail_the_check(self):
        text = GOOD.read_text(encoding="utf-8").replace("<svg ", '<svg width="480" height="300" ', 1)
        proc, r = self.check("warning.svg", text)
        self.assertEqual(proc.returncode, 0, proc.stdout[-1500:])
        self.assertTrue(r["ok"])
        self.assertIn("root_fixed_size", self.codes(r))
        self.assertGreaterEqual(r["warnings"], 1)

    def test_missing_file_is_a_check_error_not_a_pass(self):
        proc = run([str(self.dir / "does-not-exist.svg"), "--json"])
        self.assertEqual(proc.returncode, 2)
        r = json.loads(proc.stdout)
        self.assertEqual(r["status"], "error")
        self.assertFalse(r["ok"])
        self.assertIn("cannot read SVG file", r["error"])

    def test_help_exits_zero(self):
        proc = run(["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--png", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
