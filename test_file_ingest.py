#!/usr/bin/env python3
"""Unit tests for file_ingest.py (stdlib unittest; no network).

Run from the project directory:
    .venv/bin/python -m unittest -v test_file_ingest

Tests needing optional local pieces (Pillow fixtures, tesseract, pdftoppm,
sips, pypdf, python-docx) skip cleanly when those are unavailable.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

import file_ingest as fi

try:
    import PIL  # noqa: F401
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except Exception:
    HAS_PIL = False

try:
    import docx as _docx_module  # noqa: F401
    HAS_DOCX = True
except Exception:
    HAS_DOCX = False

try:
    from pypdf import PdfWriter  # noqa: F401
    HAS_PYPDF = True
except Exception:
    HAS_PYPDF = False

OCR_SAMPLE = "Photosynthesis converts light energy into chemical energy."


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------

def make_pdf(pages):
    """Build a tiny valid PDF with Helvetica text, one page per string."""
    objs = []

    def add(part):
        objs.append(part if isinstance(part, bytes) else part.encode("latin-1"))
        return len(objs)

    add("<< /Type /Catalog /Pages 2 0 R >>")
    add("")  # object 2 (Pages) is filled in below
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for page_text in pages:
        esc = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content = ("BT /F1 24 Tf 72 720 Td (%s) Tj ET" % esc).encode("latin-1")
        cidx = add(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        pidx = add(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % cidx
        )
        kids.append(pidx)
    objs[1] = (
        "<< /Type /Pages /Kids ["
        + " ".join("%d 0 R" % k for k in kids)
        + "] /Count %d >>" % len(kids)
    ).encode("latin-1")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % i).encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode()
    out += (
        "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    ).encode()
    return bytes(out)


def make_text_image(text=OCR_SAMPLE):
    """Return a PIL RGB image with large black text on white (requires Pillow)."""
    img = Image.new("RGB", (1500, 320), "white")
    draw = ImageDraw.Draw(img)
    font = None
    for path in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
    ):
        try:
            font = ImageFont.truetype(path, 52)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    draw.text((30, 100), text, fill="black", font=font)
    return img


def make_image_bytes(fmt="PNG"):
    buf = io.BytesIO()
    make_text_image().save(buf, fmt)
    return buf.getvalue()


def make_docx_bytes():
    """A DOCX with a heading, paragraph, bullet and table."""
    from docx import Document

    doc = Document()
    doc.add_heading("The Water Cycle", level=1)
    doc.add_paragraph("Evaporation turns liquid water into vapor.")
    doc.add_paragraph("Condensation forms clouds.", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Stage"
    table.cell(0, 1).text = "Meaning"
    table.cell(1, 0).text = "Condensation"
    table.cell(1, 1).text = "Gas becomes liquid"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def png_to_heic(png_bytes):
    """Use macOS sips to build a HEIC fixture, or return None."""
    sips = shutil.which("sips")
    if not sips:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="zivo_test_heic_") as td:
            src = os.path.join(td, "in.png")
            dst = os.path.join(td, "out.heic")
            with open(src, "wb") as fh:
                fh.write(png_bytes)
            proc = subprocess.run(
                [sips, "-s", "format", "heic", src, "--out", dst],
                capture_output=True, timeout=30,
            )
            if proc.returncode != 0 or not os.path.exists(dst):
                return None
            with open(dst, "rb") as fh:
                return fh.read()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Plain text formats, detection, normalisation
# ---------------------------------------------------------------------------

class TextFormatTests(unittest.TestCase):
    def test_plain_text_is_normalised_and_meta_is_complete(self):
        data = b"  Hello   world  \r\n\r\n\r\n\r\nNext  line \n"
        r = fi.extract_text("notes.txt", "text/plain", data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["text"], "Hello world\n\nNext line")
        self.assertIsNone(r["error"])
        self.assertIsNone(r["error_code"])
        m = r["meta"]
        self.assertEqual(m["filename"], "notes.txt")
        self.assertEqual(m["mime"], "text/plain")
        self.assertEqual(m["format"], "txt")
        self.assertEqual(m["bytes"], len(data))
        self.assertEqual(m["chars"], len(r["text"]))
        self.assertEqual(m["extracted_chars"], len(r["text"]))
        self.assertFalse(m["truncated"])
        self.assertEqual(m["max_chars"], fi.MAX_TEXT_CHARS)
        self.assertEqual(m["max_bytes"], fi.MAX_UPLOAD_BYTES)
        self.assertEqual(m["engine"], "builtin")
        self.assertEqual(m["encoding"], "utf-8")
        json.dumps(r)  # must be JSON-serialisable

    def test_default_caps(self):
        self.assertEqual(fi.MAX_UPLOAD_BYTES, 1024 * 1024 * 1024)
        self.assertEqual(fi._human_bytes(fi.MAX_UPLOAD_BYTES), "1.0 GB")
        self.assertEqual(fi._human_bytes(30 * 1024 * 1024), "30.0 MB")
        self.assertEqual(fi.MAX_TEXT_CHARS, 200_000)
        for ext in ("txt", "md", "csv", "json", "html", "pdf", "docx", "png", "jpg", "heic"):
            self.assertIn(ext, fi.SUPPORTED_EXTENSIONS)

    def test_markdown_preserves_paragraphs_lists_and_indentation(self):
        data = b"# Title\n\nIntro line.\n\n- one\n- two\n\n    def add(a, b):\n        return a + b\n"
        r = fi.extract_text("lesson.md", "text/markdown", data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "md")
        self.assertEqual(
            r["text"],
            "# Title\n\nIntro line.\n\n- one\n- two\n\n    def add(a, b):\n        return a + b",
        )
        self.assertIn("    def add(a, b):", r["text"])

    def test_utf16_bom_utf8_bom_and_cp1252(self):
        r = fi.extract_text("u16.txt", "", "Hello 世界".encode("utf-16"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["text"], "Hello 世界")
        self.assertEqual(r["meta"]["encoding"], "utf-16")

        r = fi.extract_text("bom.txt", "", b"\xef\xbb\xbfBOM text")
        self.assertEqual(r["text"], "BOM text")
        self.assertEqual(r["meta"]["encoding"], "utf-8-sig")

        r = fi.extract_text("latin.txt", "", b"Caf\xe9 notes")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["text"], "Café notes")
        self.assertEqual(r["meta"]["encoding"], "cp1252")

    def test_mime_and_extension_detection(self):
        r = fi.extract_text("NOTES.TXT", "Text/Plain; charset=UTF-8", b"Hi")
        self.assertEqual(r["meta"]["format"], "txt")
        self.assertEqual(r["meta"]["mime"], "text/plain")
        self.assertEqual(r["text"], "Hi")

        r = fi.extract_text("blob", "text/markdown", b"# Head\n\nbody")
        self.assertEqual(r["meta"]["format"], "md")
        self.assertTrue(r["ok"])

        r = fi.extract_text("blob", "application/json", b'{"a": 1}')
        self.assertEqual(r["meta"]["format"], "json")
        self.assertTrue(r["ok"])

        r = fi.extract_text("blob", "", b"just some words")
        self.assertTrue(r["ok"])
        self.assertEqual(r["meta"]["format"], "txt")

    def test_unknown_text_extension_is_sniffed_as_text(self):
        r = fi.extract_text("notes.xyz", "", b"plain words here")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "txt")
        self.assertEqual(r["text"], "plain words here")

    def test_filename_is_sanitised_to_basename(self):
        r = fi.extract_text("C:\\Users\\Ana\\..\\notes.txt", "text/plain", b"hello")
        self.assertEqual(r["meta"]["filename"], "notes.txt")
        r = fi.extract_text("../../etc/passwd.txt", "", b"hello")
        self.assertEqual(r["meta"]["filename"], "passwd.txt")
        r = fi.extract_text("bad\x00name.txt", "", b"hello")
        self.assertEqual(r["meta"]["filename"], "badname.txt")
        r = fi.extract_text(None, None, b"hello")
        self.assertTrue(r["ok"])
        self.assertEqual(r["meta"]["filename"], "")

    def test_csv_stats_and_tsv_delimiter(self):
        r = fi.extract_text("scores.csv", "text/csv", b"name,score\nAda,10\nLinus,9\n")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "csv")
        self.assertEqual((r["meta"]["rows"], r["meta"]["columns"]), (3, 2))
        self.assertEqual(r["meta"]["delimiter"], ",")
        self.assertIn("Ada,10", r["text"])

        r = fi.extract_text("scores.tsv", "", b"name\tscore\nAda\t10\n")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["meta"]["rows"], r["meta"]["columns"]), (2, 2))
        self.assertEqual(r["meta"]["delimiter"], "\t")

    def test_json_pretty_roundtrip(self):
        obj = {"question": "What is 2 + 2?", "options": ["3", "4", "5", "6"], "answer": 1}
        r = fi.extract_text("q.json", "application/json", json.dumps(obj).encode())
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "json")
        self.assertEqual(r["meta"]["json_type"], "object")
        self.assertEqual(r["meta"]["json_items"], 3)
        self.assertEqual(json.loads(r["text"]), obj)
        self.assertIn("\n  ", r["text"])  # pretty-printed

    def test_json_lines_supported(self):
        r = fi.extract_text("rows.jsonl", "", b'{"a": 1}\n{"a": 2}\n')
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["meta"].get("jsonl"))
        self.assertEqual(r["meta"]["json_items"], 2)
        self.assertEqual(r["text"], '{"a": 1}\n{"a": 2}')

    def test_invalid_json_returns_clear_error(self):
        r = fi.extract_text("broken.json", "", b'{"a": }')
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "invalid_json")
        self.assertEqual(r["text"], "")
        self.assertIn("JSON", r["error"])

    def test_html_strips_scripts_styles_and_extracts_structure(self):
        html = (
            "<html><head><title>Ice &amp; Water</title>"
            "<style>p{color:red}</style></head><body>"
            "<h1>Why ice floats</h1><p>Ice is less dense.</p>"
            "<script>alert(1)</script>"
            "<ul><li>One</li><li>Two</li></ul>"
            "<table><tr><td>A</td><td>B</td></tr></table>"
            "</body></html>"
        ).encode()
        r = fi.extract_text("lesson.html", "text/html", html)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "html")
        self.assertEqual(r["meta"]["title"], "Ice & Water")
        self.assertIn("Why ice floats", r["text"])
        self.assertIn("Ice is less dense.", r["text"])
        self.assertIn("- One\n- Two", r["text"])
        self.assertIn("A | B", r["text"])
        self.assertNotIn("alert", r["text"])
        self.assertNotIn("color:red", r["text"])

    def test_html_entities_are_decoded(self):
        r = fi.extract_text("e.html", "text/html", b"<p>2 &lt; 3 &amp; 4 &gt; 3</p><p>a&nbsp;b</p>")
        self.assertTrue(r["ok"], r)
        self.assertIn("2 < 3 & 4 > 3", r["text"])
        self.assertIn("a b", r["text"])

    def test_normalise_text_helper(self):
        text = fi.normalise_text("a\t\tb\u00a0\u00a0c\r\n\r\n\r\n\r\nnext \u200bline\x07 ")
        self.assertEqual(text, "a b c\n\nnext line")
        self.assertEqual(fi.normalize_text, fi.normalise_text)
        self.assertEqual(fi.normalise_text(""), "")


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

class PdfTests(unittest.TestCase):
    def test_two_page_pdf_text_and_pages(self):
        data = make_pdf(["Hello Page One", "Second page about photosynthesis"])
        r = fi.extract_text("notes.pdf", "application/pdf", data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "pdf")
        self.assertIn("Hello Page One", r["text"])
        self.assertIn("photosynthesis", r["text"].lower())
        self.assertEqual(r["meta"]["pages"], 2)
        self.assertIn(r["meta"]["engine"], ("pdftotext", "pypdf"))
        self.assertFalse(r["meta"].get("ocr_used"))

    def test_pdf_detected_from_magic_without_extension(self):
        r = fi.extract_text("upload.bin", "", make_pdf(["Magic detection works"]))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "pdf")
        self.assertIn("Magic detection works", r["text"])

    def test_pdf_truncation(self):
        data = make_pdf(["Hello Page One", "Second page about photosynthesis"])
        full = fi.extract_text("notes.pdf", "application/pdf", data)
        r = fi.extract_text("notes.pdf", "application/pdf", data, max_chars=12)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["meta"]["truncated"])
        self.assertLessEqual(len(r["text"]), 12)
        self.assertEqual(r["meta"]["chars"], len(r["text"]))
        self.assertEqual(r["meta"]["extracted_chars"], len(full["text"]))
        self.assertEqual(r["text"], full["text"][:12].rstrip())

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_pdftotext_missing_falls_back_to_pypdf(self):
        data = make_pdf(["Hello Page One", "Second page about photosynthesis"])
        with mock.patch.object(fi, "_has_tool", side_effect=lambda name: name != "pdftotext"):
            r = fi.extract_text("notes.pdf", "application/pdf", data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["engine"], "pypdf")
        self.assertIn("Hello Page One", r["text"])
        self.assertEqual(r["meta"]["pages"], 2)

    @unittest.skipUnless(HAS_PYPDF, "pypdf not installed")
    def test_encrypted_pdf_gives_clear_error(self):
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt("secret")
        buf = io.BytesIO()
        writer.write(buf)
        r = fi.extract_text("locked.pdf", "application/pdf", buf.getvalue())
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "encrypted_pdf")
        self.assertIn("password", r["error"].lower())
        self.assertEqual(r["text"], "")

    def test_invalid_pdf_is_an_error_not_an_exception(self):
        r = fi.extract_text("broken.pdf", "application/pdf", b"%PDF-1.4\nthis is not a real pdf\n")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")
        self.assertEqual(r["text"], "")

    def test_empty_text_pdf_is_no_text(self):
        with mock.patch.object(fi, "_ocr_pdf", return_value=("", 0)):
            r = fi.extract_text("blank.pdf", "application/pdf", make_pdf([""]))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "no_text")
        self.assertEqual(r["meta"].get("pages"), 1)

    @unittest.skipUnless(
        HAS_PIL and shutil.which("pdftoppm") and shutil.which("tesseract"),
        "scanned-PDF OCR needs Pillow, pdftoppm and tesseract",
    )
    def test_scanned_pdf_uses_ocr_fallback(self):
        buf = io.BytesIO()
        make_text_image().save(buf, "PDF", resolution=150)
        r = fi.extract_text("scan.pdf", "application/pdf", buf.getvalue())
        self.assertTrue(r["ok"], r.get("error"))
        self.assertIn("photosynthesis", r["text"].lower())
        self.assertEqual(r["meta"].get("engine"), "pdf-ocr")
        self.assertTrue(r["meta"].get("ocr_used"))
        self.assertGreaterEqual(r["meta"].get("pages") or 0, 1)


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

@unittest.skipUnless(HAS_DOCX, "python-docx not installed")
class DocxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = make_docx_bytes()

    def test_docx_heading_paragraph_list_and_table(self):
        r = fi.extract_text("water.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", self.data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["format"], "docx")
        self.assertEqual(r["meta"]["engine"], "python-docx")
        self.assertIn("# The Water Cycle", r["text"])
        self.assertIn("Evaporation turns liquid water into vapor.", r["text"])
        self.assertIn("- Condensation forms clouds.", r["text"])
        self.assertIn("Stage | Meaning", r["text"])
        self.assertIn("Condensation | Gas becomes liquid", r["text"])
        self.assertEqual(r["meta"]["tables"], 1)
        self.assertGreaterEqual(r["meta"]["paragraphs"], 3)

    def test_docx_zip_xml_fallback(self):
        with mock.patch.object(fi, "_docx_with_python_docx", return_value=None):
            r = fi.extract_text("water.docx", "", self.data)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["engine"], "zip-xml")
        self.assertIn("The Water Cycle", r["text"])
        self.assertIn("Evaporation turns liquid water into vapor.", r["text"])
        self.assertIn("Stage | Meaning", r["text"])
        self.assertIn("Condensation | Gas becomes liquid", r["text"])
        self.assertEqual(r["meta"]["tables"], 1)

    def test_docx_not_a_zip(self):
        r = fi.extract_text("bad.docx", "", b"not a zip file")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")
        self.assertEqual(r["text"], "")

    def test_docx_zip_without_document_xml(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("hello.txt", "hi")
        r = fi.extract_text("bad.docx", "", buf.getvalue())
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")

    def test_legacy_doc_gives_clear_message(self):
        r = fi.extract_text("old.doc", "application/msword", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 32)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "legacy_doc")
        self.assertIn(".docx", r["error"])


# ---------------------------------------------------------------------------
# Image OCR
# ---------------------------------------------------------------------------

class ImageOcrTests(unittest.TestCase):
    @unittest.skipUnless(
        HAS_PIL and shutil.which("tesseract"),
        "image OCR test needs Pillow and tesseract",
    )
    def test_png_and_jpeg_ocr(self):
        for name, mime, fmt, kind in (
            ("scan.png", "", "PNG", "png"),
            ("scan.jpg", "image/jpeg", "JPEG", "jpeg"),
        ):
            with self.subTest(name=name):
                data = make_image_bytes(fmt)
                r = fi.extract_text(name, mime, data)
                self.assertTrue(r["ok"], r.get("error"))
                self.assertEqual(r["meta"]["format"], "image")
                self.assertEqual(r["meta"]["image_format"], kind)
                self.assertEqual(r["meta"]["engine"], "tesseract")
                self.assertTrue(r["meta"].get("ocr_used"))
                self.assertIn("photosynthesis", r["text"].lower())
                self.assertIn("energy", r["text"].lower())

    @unittest.skipUnless(
        HAS_PIL and shutil.which("tesseract"),
        "multi-line image OCR test needs Pillow and tesseract",
    )
    def test_sparse_multiline_image_keeps_all_lines(self):
        img = Image.new("RGB", (1280, 860), "white")
        draw = ImageDraw.Draw(img)
        font = None
        for path in (
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/Library/Fonts/Arial.ttf",
        ):
            try:
                font = ImageFont.truetype(path, 56)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default()
        for i, line in enumerate(("2x + 5 = 13", "2x = 18", "x = 9")):
            draw.text((120, 180 + i * 130), line, fill="black", font=font)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        r = fi.extract_text("whiteboard.png", "image/png", buf.getvalue())
        self.assertTrue(r["ok"], r.get("error"))
        flat = r["text"].replace(" ", "")
        self.assertIn("13", flat)
        self.assertIn("18", flat)
        self.assertIn("9", flat)

    @unittest.skipUnless(
        HAS_PIL and shutil.which("tesseract") and shutil.which("sips"),
        "HEIC test needs Pillow, tesseract and sips",
    )
    def test_heic_ocr_via_sips_conversion(self):
        heic = png_to_heic(make_image_bytes("PNG"))
        if not heic:
            self.skipTest("sips could not build a HEIC fixture on this machine")
        r = fi.extract_text("notes.heic", "image/heic", heic)
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["meta"]["image_format"], "heic")
        self.assertIn("photosynthesis", r["text"].lower())

    def test_heic_sniff_reports_heic_kind(self):
        fake = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16
        with mock.patch.object(fi, "_ocr_image", return_value=("Heic words", {"engine": "tesseract"})) as ocr:
            r = fi.extract_text("photo.heic", "image/heic", fake)
        self.assertTrue(r["ok"], r)
        self.assertEqual(ocr.call_args[0][1], "heic")

    def test_ocr_unavailable_is_clear_error(self):
        with mock.patch.object(fi, "_has_tool", return_value=False):
            r = fi.extract_text("pic.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "ocr_unavailable")
        self.assertIn("tesseract", r["error"])

    @unittest.skipUnless(shutil.which("tesseract"), "tesseract not installed")
    def test_invalid_image_returns_ocr_failed(self):
        data = b"\x89PNG\r\n\x1a\n" + b"definitely not a png"
        r = fi.extract_text("bad.png", "image/png", data)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "ocr_failed")
        self.assertEqual(r["text"], "")


# ---------------------------------------------------------------------------
# Limits, errors, resilience
# ---------------------------------------------------------------------------

class LimitsAndResilienceTests(unittest.TestCase):
    def test_empty_file(self):
        r = fi.extract_text("empty.txt", "text/plain", b"")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "empty_file")
        self.assertEqual(r["text"], "")
        self.assertEqual(r["meta"]["bytes"], 0)

    def test_too_large_is_rejected_before_parsing(self):
        r = fi.extract_text("big.txt", "text/plain", b"x" * 11, max_bytes=10)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "too_large")
        self.assertEqual(r["text"], "")
        self.assertEqual(r["meta"]["bytes"], 11)
        self.assertEqual(r["meta"]["max_bytes"], 10)
        self.assertIn("limit", r["error"])

    def test_invalid_data_types_do_not_raise(self):
        for bad in (None, "a string", 123, ["x"]):
            with self.subTest(bad=type(bad).__name__):
                r = fi.extract_text("x.txt", "text/plain", bad)
                self.assertFalse(r["ok"])
                self.assertEqual(r["error_code"], "invalid_data")
                self.assertEqual(r["text"], "")

    def test_bytearray_and_memoryview_accepted(self):
        self.assertEqual(fi.extract_text("a.txt", "", bytearray(b"hello"))["text"], "hello")
        self.assertEqual(fi.extract_text("a.txt", "", memoryview(b"hello"))["text"], "hello")

    def test_truncation_contract(self):
        data = ("word " * 100).encode()
        full = fi.extract_text("long.txt", "text/plain", data)
        r = fi.extract_text("long.txt", "text/plain", data, max_chars=37)
        self.assertTrue(r["ok"])
        self.assertTrue(r["meta"]["truncated"])
        self.assertLessEqual(len(r["text"]), 37)
        self.assertEqual(r["meta"]["chars"], len(r["text"]))
        self.assertGreater(r["meta"]["extracted_chars"], 37)
        self.assertEqual(r["meta"]["extracted_chars"], len(full["text"]))
        self.assertEqual(r["text"], full["text"][:37].rstrip())

        at_limit = fi.extract_text("at.txt", "", b"abcd", max_chars=4)
        self.assertFalse(at_limit["meta"]["truncated"])
        self.assertEqual(at_limit["text"], "abcd")
        self.assertEqual(at_limit["meta"]["extracted_chars"], 4)

    def test_whitespace_only_is_no_text(self):
        r = fi.extract_text("blank.txt", "text/plain", b" \n\t \n")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "no_text")
        self.assertEqual(r["text"], "")

    def test_unsupported_binary_type(self):
        r = fi.extract_text("archive.zip", "application/zip", b"PK\x03\x04" + b"\x00" * 40)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "unsupported_type")
        self.assertIn("Unsupported", r["error"])
        self.assertEqual(r["meta"]["format"], "unknown")

    def test_binary_content_in_txt_file_is_parse_error(self):
        r = fi.extract_text("binary.txt", "text/plain", b"a\x00b")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")

    def test_unexpected_exception_is_contained(self):
        with mock.patch.object(fi, "normalise_text", side_effect=RuntimeError("boom")):
            r = fi.extract_text("ok.txt", "text/plain", b"hello")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "internal_error")
        self.assertEqual(r["text"], "")
        self.assertEqual(r["meta"]["chars"], 0)
        self.assertIn("detail", r["meta"])

    def test_fuzz_inputs_never_raise_and_always_return_contract(self):
        cases = [
            ("x.txt", "text/plain", b"\x01\x02hello\x7f"),
            ("x.md", "", b"# \n\n"),
            ("x.csv", "", b"a,b\n1,2\n"),
            ("x.json", "", b"{bad"),
            ("x.html", "", b"<p>hi"),
            ("x.pdf", "", b"%PDF-1.4 bad"),
            ("x.docx", "", b"PK\x03\x04junk"),
            ("x.docx", "", b""),
            ("x.bin", "", b"\x00\xff\x00\xff"),
            ("x", "", b""),
            ("x.txt", "", None),
        ]
        for name, mime, data in cases:
            with self.subTest(name=name, data=repr(data)[:30]):
                r = fi.extract_text(name, mime, data)
                self.assertIsInstance(r, dict)
                for key in ("ok", "text", "meta", "error", "error_code"):
                    self.assertIn(key, r)
                self.assertIsInstance(r["text"], str)
                self.assertIsInstance(r["meta"], dict)
                json.dumps(r)
                if r["ok"]:
                    self.assertIsNone(r["error"])
                    self.assertIsNone(r["error_code"])
                else:
                    self.assertTrue(r["error"])
                    self.assertTrue(r["error_code"])

    def test_all_results_share_error_meta_shape(self):
        r = fi.extract_text("big.txt", "text/plain", b"x" * 11, max_bytes=10)
        for key in ("filename", "mime", "format", "bytes", "chars",
                    "extracted_chars", "truncated", "max_chars", "max_bytes"):
            self.assertIn(key, r["meta"])
        self.assertEqual(r["meta"]["chars"], 0)
        self.assertEqual(r["meta"]["extracted_chars"], 0)
        self.assertFalse(r["meta"]["truncated"])


class _ZipFixtureMixin:
    @staticmethod
    def zip_bytes(entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, content in entries.items():
                zf.writestr(name, content)
        return buf.getvalue()

    def make_pptx(self, slides=None, notes=None, extra=None):
        slides = slides if slides is not None else ["Title one\nBullet point", "Second slide text"]
        notes = notes or ["Speaker note alpha"]
        entries = {}
        pres_ns = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ids = "".join('<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, i) for i in range(1, len(slides) + 1))
        entries["ppt/presentation.xml"] = ('<?xml version="1.0" encoding="UTF-8"?><p:presentation %s><p:sldIdLst>%s</p:sldIdLst></p:presentation>' % (pres_ns, ids))
        rels = []
        for i, slide_text in enumerate(slides):
            idx = i + 1
            rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide%d.xml"/>' % (idx, idx))
            paras = "".join('<a:p><a:r><a:t>%s</a:t></a:r></a:p>' % line for line in str(slide_text).split("\n"))
            entries["ppt/slides/slide%d.xml" % idx] = (
                '<?xml version="1.0" encoding="UTF-8"?><p:sld %s><p:cSld><p:spTree><p:sp><p:txBody>%s</p:txBody></p:sp></p:spTree></p:cSld></p:sld>' % (pres_ns, paras)
            )
            if i < len(notes):
                entries["ppt/slides/_rels/slide%d.xml.rels" % idx] = (
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide%d.xml"/>'
                    '</Relationships>' % idx
                )
                entries["ppt/notesSlides/notesSlide%d.xml" % idx] = (
                    '<?xml version="1.0" encoding="UTF-8"?><p:notes %s><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>%s</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>'
                    % (pres_ns, notes[i])
                )
        entries["ppt/_rels/presentation.xml.rels"] = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>' % "".join(rels)
        )
        if extra:
            entries.update(extra)
        return self.zip_bytes(entries)

    def make_xlsx(self, extra_rows=None, sheets=None, shared=None, extra=None):
        sheets = sheets if sheets is not None else [("Summary", "xl/worksheets/sheet1.xml"), ("Data", "xl/worksheets/sheet2.xml")]
        shared = shared if shared is not None else ["Item", "Score", "Rich Text"]
        sheet_defs = "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (name, i + 1, i + 1) for i, (name, _t) in enumerate(sheets))
        entries = {}
        entries["xl/workbook.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>%s</sheets></workbook>' % sheet_defs
        )
        rels = "".join(
            '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="%s"/>'
            % (i + 1, target.replace("xl/", "", 1)) for i, (_name, target) in enumerate(sheets)
        )
        entries["xl/_rels/workbook.xml.rels"] = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>' % rels
        )
        entries["xl/sharedStrings.xml"] = (
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">%s</sst>'
            % "".join("<si><t>%s</t></si>" % s for s in shared)
        )
        ws_ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        entries["xl/worksheets/sheet1.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?><worksheet %s><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>Ada</t></is></c><c r="B2"><v>10</v></c>'
            '<c r="C2"><f>SUM(B2:B3)</f><v>25</v></c></row>'
            '<row r="3"><c r="A3" t="s"><v>2</v></c><c r="B3"><v>15</v></c></row>'
            '</sheetData></worksheet>' % ws_ns
        )
        if extra_rows is not None:
            row_xml = "".join('<row r="%d"><c r="A%d"><v>%s</v></c></row>' % (i + 1, i + 1, v) for i, v in enumerate(extra_rows))
            entries[sheets[1][1]] = '<?xml version="1.0" encoding="UTF-8"?><worksheet %s><sheetData>%s</sheetData></worksheet>' % (ws_ns, row_xml)
        else:
            entries["xl/worksheets/sheet2.xml"] = (
                '<?xml version="1.0" encoding="UTF-8"?><worksheet %s><sheetData>'
                '<row r="1"><c r="A1" t="str"><v>Note</v></c><c r="B1" t="inlineStr"><is><t>hi</t></is></c></row>'
                '<row r="2"><c r="A2"><v>42</v></c><c r="C2"><v>7</v></c></row>'
                '</sheetData></worksheet>' % ws_ns
            )
        for i, (_name, target) in enumerate(sheets):
            if i >= 2 and target not in entries:
                entries[target] = '<?xml version="1.0"?><worksheet %s><sheetData/></worksheet>' % ws_ns
        if extra:
            entries.update(extra)
        return self.zip_bytes(entries)

    def make_epub(self, chapters=None, extra=None):
        chapters = chapters if chapters is not None else [
            ("c1", "text/ch1.xhtml", "First Chapter", "<h1>Plants</h1><p>Plants make sugar from light.</p>"),
            ("c2", "text/ch2.xhtml", "Second Chapter", "<p>Roots absorb water and minerals.</p>"),
        ]
        entries = {}
        entries["META-INF/container.xml"] = (
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
        )
        manifest = []
        spine = []
        for cid, href, _title, _body in chapters:
            manifest.append('<item id="%s" href="%s" media-type="application/xhtml+xml"/>' % (cid, href))
            spine.append('<itemref idref="%s"/>' % cid)
            entries["OEBPS/" + href] = (
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>%s</title></head><body>%s</body></html>' % (_title, _body)
            )
        manifest.append('<item id="ext" href="https://example.com/ext.xhtml" media-type="application/xhtml+xml"/>')
        manifest.append('<item id="escape" href="../../secret.xhtml" media-type="application/xhtml+xml"/>')
        spine.append('<itemref idref="ext"/>')
        spine.append('<itemref idref="escape"/>')
        entries["OEBPS/content.opf"] = (
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test Book</dc:title>'
            '<dc:creator>Ada Author</dc:creator><dc:language>en</dc:language></metadata>'
            '<manifest>%s</manifest><spine>%s</spine></package>' % ("".join(manifest), "".join(spine))
        )
        if extra:
            entries.update(extra)
        return self.zip_bytes(entries)


class OfficeArchiveIngestTests(_ZipFixtureMixin, unittest.TestCase):
    def test_pptx_slides_notes_and_order(self):
        data = self.make_pptx(["Title one\nBullet point", "Second slide text"], ["Speaker note alpha", "Second note"])
        r = fi.extract_text("deck.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", data)
        self.assertTrue(r["ok"], r)
        text = r["text"]
        self.assertEqual(r["meta"]["format"], "pptx")
        self.assertEqual(r["meta"]["engine"], "builtin-pptx")
        self.assertEqual(r["meta"]["slides"], 2)
        self.assertIn("[Slide 1]", text)
        self.assertIn("Title one\nBullet point", text)
        self.assertIn("Notes: Speaker note alpha", text)
        self.assertIn("[Slide 2]", text)
        self.assertIn("Second slide text", text)
        self.assertLess(text.index("[Slide 1]"), text.index("[Slide 2]"))
        self.assertLess(text.index("Speaker note alpha"), text.index("[Slide 2]"))
        # Detection by zip member sniff, extension or MIME.
        self.assertTrue(fi.extract_text("blob.bin", "", data)["ok"])
        self.assertTrue(fi.extract_text("deck.bin", "application/vnd.openxmlformats-officedocument.presentationml.presentation", data)["ok"])

    def test_xlsx_shared_inline_formula_ignore_and_profile(self):
        data = self.make_xlsx()
        r = fi.extract_text("book.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", data)
        self.assertTrue(r["ok"], r)
        text = r["text"]
        self.assertEqual(r["meta"]["format"], "xlsx")
        self.assertEqual(r["meta"]["engine"], "builtin-xlsx")
        self.assertIn("# Sheet: Summary", text)
        self.assertIn("# Sheet: Data", text)
        self.assertIn("Item,Score", text)
        self.assertIn("Ada,10,25", text)
        self.assertIn("Rich Text,15", text)
        self.assertIn("Note,hi", text)
        self.assertIn("42,,7", text)
        self.assertNotIn("SUM(", text)
        self.assertLess(text.index("# Sheet: Summary"), text.index("# Sheet: Data"))
        self.assertEqual(r["meta"]["sheet_count"], 2)
        self.assertEqual([s["name"] for s in r["meta"]["sheets"]], ["Summary", "Data"])
        self.assertTrue(r["meta"]["profile"]["columns"])
        self.assertEqual(r["meta"]["profile"]["rows_total"], 2)
        self.assertTrue(fi.extract_text("blob.bin", "", data)["ok"])
        self.assertTrue(fi.extract_text("book.bin", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", data)["ok"])

    def test_epub_spine_headings_external_refs_and_metadata(self):
        data = self.make_epub()
        r = fi.extract_text("book.epub", "application/epub+zip", data)
        self.assertTrue(r["ok"], r)
        text = r["text"]
        self.assertEqual(r["meta"]["format"], "epub")
        self.assertEqual(r["meta"]["engine"], "builtin-epub")
        self.assertEqual(r["meta"]["chapters"], 2)
        self.assertEqual(r["meta"]["title"], "Test Book")
        self.assertEqual(r["meta"]["author"], "Ada Author")
        self.assertEqual(r["meta"]["language"], "en")
        self.assertIn("## First Chapter", text)
        self.assertIn("## Second Chapter", text)
        self.assertIn("# Plants", text)
        self.assertIn("Plants make sugar from light.", text)
        self.assertIn("Roots absorb water and minerals.", text)
        self.assertLess(text.index("Plants make sugar"), text.index("Roots absorb"))
        self.assertNotIn("ext.xhtml", text)
        self.assertTrue(fi.extract_text("blob.bin", "", data)["ok"])
        self.assertTrue(fi.extract_text("book.bin", "application/epub+zip", data)["ok"])

    def test_archive_security_caps_and_rejections(self):
        # Path traversal entry anywhere in the archive is rejected.
        bad = self.make_pptx(["Safe slide"], extra={"../evil.xml": "<x>bad</x>"})
        r = fi.extract_text("bad.pptx", "", bad)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")

        # Entry count, uncompressed byte total and per-XML caps.
        with mock.patch.object(fi, "MAX_ARCHIVE_ENTRIES", 3):
            r = fi.extract_text("deck.pptx", "", self.make_pptx())
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "too_large")
        with mock.patch.object(fi, "MAX_ARCHIVE_UNCOMPRESSED_BYTES", 120):
            r = fi.extract_text("deck.pptx", "", self.make_pptx())
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "too_large")
        with mock.patch.object(fi, "MAX_OFFICE_XML_BYTES", 40):
            r = fi.extract_text("deck.pptx", "", self.make_pptx())
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "too_large")

        # DTD / ENTITY declarations are rejected.
        evil_pptx = self.make_pptx(extra={"ppt/presentation.xml": '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><p:presentation xmlns:p="urn:p"/>'})
        r = fi.extract_text("evil.pptx", "", evil_pptx)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "parse_error")

        # Slide / row / column / chapter caps.
        with mock.patch.object(fi, "MAX_PPTX_SLIDES", 2):
            r = fi.extract_text("deck.pptx", "", self.make_pptx(["A", "B", "C", "D"]))
        self.assertTrue(r["ok"])
        self.assertEqual(r["text"].count("[Slide "), 2)
        self.assertTrue(r["meta"].get("parts_truncated"))
        with mock.patch.object(fi, "MAX_XLSX_ROWS_PER_SHEET", 1), mock.patch.object(fi, "MAX_XLSX_TOTAL_ROWS", 10):
            r = fi.extract_text("book.xlsx", "", self.make_xlsx(extra_rows=[1, 2, 3, 4]))
        self.assertTrue(r["ok"])
        self.assertIn("# Sheet: Data\n1", r["text"])
        self.assertNotIn("2\n", r["text"].split("# Sheet: Data")[1])
        self.assertTrue(r["meta"].get("parts_truncated"))
        wide = self.make_xlsx(extra={"xl/worksheets/sheet1.xml": '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>2</v></c><c r="C1"><v>3</v></c><c r="D1"><v>4</v></c></row></sheetData></worksheet>'})
        with mock.patch.object(fi, "MAX_XLSX_COLS", 2):
            r = fi.extract_text("wide.xlsx", "", wide)
        self.assertTrue(r["ok"])
        self.assertIn("1,2", r["text"])
        self.assertNotIn("3", r["text"])
        self.assertTrue(r["meta"].get("parts_truncated"))
        many_chapters = [("c%d" % i, "text/c%d.xhtml" % i, "Chapter %d" % i, "<p>Body text for chapter %d.</p>" % i) for i in range(1, 5)]
        with mock.patch.object(fi, "MAX_EPUB_CHAPTERS", 2):
            r = fi.extract_text("book.epub", "", self.make_epub(many_chapters))
        self.assertTrue(r["ok"])
        self.assertEqual(r["meta"]["chapters"], 2)
        self.assertTrue(r["meta"].get("parts_truncated"))

        # Corrupt archives and missing required parts fail cleanly.
        for name, payload in (("broken.pptx", b"PK\x03\x04junk"), ("empty.xlsx", b"not a zip"), ("missing.epub", self.zip_bytes({"META-INF/other.xml": "<x/>"}))):
            r = fi.extract_text(name, "", payload)
            self.assertFalse(r["ok"])
            self.assertIn(r["error_code"], ("parse_error", "no_text"))
        # External-only EPUB spine gives no_text rather than fetching external files.
        ext_epub = self.make_epub([])
        r = fi.extract_text("empty.epub", "", ext_epub)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "no_text")

    def test_unsupported_copy_mentions_new_formats(self):
        r = fi.extract_text("archive.zip", "application/zip", b"PK\x03\x04" + b"\x00" * 30)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "unsupported_type")
        self.assertIn("PPTX", r["error"])
        self.assertIn("XLSX", r["error"])
        self.assertIn("EPUB", r["error"])
        for ext in ("pptx", "xlsx", "epub"):
            self.assertIn(ext, fi.SUPPORTED_EXTENSIONS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
