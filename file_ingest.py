#!/usr/bin/env python3
"""file_ingest.py - safe, dependency-light text extraction for Zivo uploads.

Public contract
---------------
    extract_text(filename, mime, data, *, max_bytes=MAX_UPLOAD_BYTES,
                 max_chars=MAX_TEXT_CHARS) -> dict

It always returns a JSON-serialisable dict and never raises for bad input:

    {
        "ok": bool,                # True when text was extracted
        "text": str,               # normalised text ("" on failure)
        "meta": {
            "filename": str,       # sanitised basename only
            "mime": str,           # normalised mime ("type/subtype", lower case)
            "format": str,         # txt|md|csv|json|html|pdf|docx|image|unknown
            "bytes": int,          # input size
            "chars": int,          # len(text)
            "extracted_chars": int,# text length before max_chars truncation
            "truncated": bool,
            "max_chars": int,
            "max_bytes": int,
            "engine": str,         # backend that produced the text (on success)
            ...                    # format-specific extras (pages, encoding, title, ...)
        },
        "error": str | None,       # short user-facing message on failure
        "error_code": str | None,  # machine-readable code on failure
    }

Error codes: invalid_data, empty_file, too_large, unsupported_type, legacy_doc,
encrypted_pdf, invalid_json, parse_error, ocr_unavailable, ocr_failed, no_text,
internal_error.

Supported: txt/md/csv/tsv/json/jsonl/html/pdf/docx; images png/jpg/webp/gif/
bmp/tiff/heic/heif via local tesseract OCR (macOS sips converts HEIC first).
PDF text uses poppler's pdftotext when present, else pypdf; scanned PDFs fall
back to page rendering (pdftoppm) + tesseract OCR (first PDF_OCR_MAX_PAGES).
DOCX uses python-docx when installed, else the zip XML directly.

No user filename is ever used as a filesystem path; temporary files are created
in the system temp directory and always removed.
"""

from __future__ import annotations

import codecs
import csv
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from contextlib import contextmanager
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

import tenant

__all__ = [
    "extract_text",
    "normalise_text",
    "normalize_text",
    "MAX_UPLOAD_BYTES",
    "MAX_TEXT_CHARS",
    "SUPPORTED_EXTENSIONS",
    "MAX_ARCHIVE_ENTRIES",
    "MAX_ARCHIVE_UNCOMPRESSED_BYTES",
    "MAX_OFFICE_XML_BYTES",
    "MAX_PPTX_SLIDES",
    "MAX_XLSX_SHEETS",
    "MAX_XLSX_ROWS_PER_SHEET",
    "MAX_XLSX_TOTAL_ROWS",
    "MAX_XLSX_COLS",
    "MAX_EPUB_CHAPTERS",
    "IngestError",
]

MAX_UPLOAD_BYTES = 1024 * 1024 * 1024    # raw file size cap (1 GB)
MAX_TEXT_CHARS = 200_000                # extracted text cap after normalisation
MAX_PDF_PAGES = 200                     # page cap for the pypdf fallback
PDF_OCR_MAX_PAGES = 5                   # scanned-PDF OCR only reads the first pages
MIN_PDF_TEXT_CHARS = 20                 # below this a PDF is treated as image-only
SUBPROCESS_TIMEOUT = 60                 # default timeout for local tools
MAX_DOCX_XML_BYTES = 80 * 1024 * 1024   # zip-bomb guard for word/document.xml
MAX_ARCHIVE_ENTRIES = 4000              # zip member count cap for PPTX / XLSX / EPUB
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 120 * 1024 * 1024  # total uncompressed bytes across members
MAX_OFFICE_XML_BYTES = 24 * 1024 * 1024  # per-XML part cap
MAX_PPTX_SLIDES = 500                   # slide cap for presentations
MAX_XLSX_SHEETS = 50                    # worksheet cap
MAX_XLSX_ROWS_PER_SHEET = 2000          # row cap per worksheet
MAX_XLSX_TOTAL_ROWS = 5000              # row cap across the workbook
MAX_XLSX_COLS = 50                      # column cap per worksheet
MAX_EPUB_CHAPTERS = 200                 # spine item cap
MAX_EPUB_CHAPTER_CHARS = 400_000        # per-chapter raw markup cap

# ---------------------------------------------------------------------------
# Format tables and detection
# ---------------------------------------------------------------------------

_EXT_TO_FORMAT = {
    "txt": "txt", "text": "txt", "log": "txt",
    "md": "md", "markdown": "md",
    "csv": "csv", "tsv": "csv",
    "json": "json", "jsonl": "json", "ndjson": "json",
    "html": "html", "htm": "html",
    "pdf": "pdf",
    "docx": "docx",
    "pptx": "pptx", "ppsx": "pptx",
    "xlsx": "xlsx", "xlsm": "xlsx",
    "epub": "epub",
    "png": "image", "jpg": "image", "jpeg": "image", "webp": "image",
    "gif": "image", "bmp": "image", "tif": "image", "tiff": "image",
    "heic": "image", "heif": "image",
    # known legacy Office type: handled with a clear message, never parsed
    "doc": "doc",
}

_IMAGE_KIND_BY_EXT = {
    "png": "png", "jpg": "jpeg", "jpeg": "jpeg", "webp": "webp",
    "gif": "gif", "bmp": "bmp", "tif": "tiff", "tiff": "tiff",
    "heic": "heic", "heif": "heic",
}

_MIME_TO_FORMAT = {
    "text/plain": "txt",
    "text/markdown": "md", "text/x-markdown": "md",
    "text/csv": "csv", "application/csv": "csv", "text/tab-separated-values": "csv",
    "application/json": "json", "text/json": "json",
    "application/x-ndjson": "json", "application/jsonl": "json",
    "text/html": "html", "application/xhtml+xml": "html",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template": "xlsx",
    "application/epub+zip": "epub",
    "image/png": "image", "image/jpeg": "image", "image/jpg": "image",
    "image/webp": "image", "image/gif": "image", "image/bmp": "image",
    "image/x-ms-bmp": "image", "image/tiff": "image",
    "image/heic": "image", "image/heif": "image",
    "application/msword": "doc",
}

_MIME_IMAGE_KIND = {
    "image/png": "png", "image/jpeg": "jpeg", "image/jpg": "jpeg",
    "image/webp": "webp", "image/gif": "gif", "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp", "image/tiff": "tiff",
    "image/heic": "heic", "image/heif": "heic",
}

SUPPORTED_EXTENSIONS = tuple(sorted(k for k, v in _EXT_TO_FORMAT.items() if v != "doc"))

_TEXT_FORMATS = frozenset({"txt", "md", "csv", "json", "html"})


class IngestError(Exception):
    """Control-flow error that extract_text turns into an error result dict."""

    def __init__(self, code: str, message: str, detail: str | None = None,
                 info: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        self.info = info


def _clean_filename(filename) -> str:
    """Basename only, control characters stripped; never used as a path."""
    if filename is None:
        return ""
    if not isinstance(filename, str):
        filename = str(filename)
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    filename = "".join(ch for ch in filename if ord(ch) >= 32 and ord(ch) != 127).strip()
    if len(filename) > 255:
        filename = filename[-255:]
    return filename


def _extension(filename: str) -> str:
    name = (filename or "").strip().lower()
    idx = name.rfind(".")
    if idx < 1 or idx == len(name) - 1:
        return ""
    return name[idx + 1:]


def _norm_mime(mime) -> str:
    if not isinstance(mime, str):
        return ""
    return mime.split(";", 1)[0].strip().lower()


def _has_tool(name: str) -> bool:
    return shutil.which(name) is not None


def _sniff(data: bytes) -> str | None:
    """Strong magic-byte detection. Returns a format id or 'image:<kind>'."""
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image:png"
    if data[:3] == b"\xff\xd8\xff":
        return "image:jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image:gif"
    if data[:2] == b"BM":
        return "image:bmp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image:tiff"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image:webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heif"):
            return "image:heic"
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return "docx"
                if "ppt/presentation.xml" in names:
                    return "pptx"
                if "xl/workbook.xml" in names:
                    return "xlsx"
                if "META-INF/container.xml" in names:
                    return "epub"
        except Exception:
            pass
    return None


def _looks_like_text(data: bytes) -> bool:
    sample = data[:8192]
    if not sample or b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        pass
    weird = sum(1 for b in sample if b < 9 or 13 < b < 32 or b == 127)
    return weird / len(sample) < 0.02


def _detect(filename: str, mime: str, data: bytes):
    """Return (format_id, image_kind). Magic beats extension beats mime."""
    sniffed = _sniff(data)
    if sniffed:
        if sniffed.startswith("image:"):
            return "image", sniffed.split(":", 1)[1]
        return sniffed, None
    ext = _extension(filename)
    fmt = _EXT_TO_FORMAT.get(ext)
    if fmt:
        kind = _IMAGE_KIND_BY_EXT.get(ext) if fmt == "image" else None
        return fmt, kind
    fmt = _MIME_TO_FORMAT.get(mime)
    if fmt:
        kind = _MIME_IMAGE_KIND.get(mime) if fmt == "image" else None
        return fmt, kind
    if _looks_like_text(data):
        return "txt", None
    return "unknown", None


# ---------------------------------------------------------------------------
# Whitespace normalisation and generic helpers
# ---------------------------------------------------------------------------

_HSPACE_RUN = re.compile(r"[ \t\f\v]{2,}")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def normalise_text(text: str) -> str:
    """Normalise line endings/spaces/blank lines while keeping paragraph lines.

    - CRLF and CR become LF; Unicode spaces become a normal space.
    - control characters are removed (newline and tab excepted).
    - tabs expand to 4 spaces; trailing spaces are trimmed.
    - runs of 2+ horizontal spaces collapse to one (leading indentation kept).
    - runs of 3+ newlines collapse to one blank line; the result is stripped.
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2007", " ")
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = "".join(" " if (ch.isspace() and ch not in "\n\t") else ch for ch in text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")
    text = text.expandtabs(4)
    lines = []
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line:
            lines.append("")
            continue
        stripped = line.lstrip(" ")
        indent = line[: len(line) - len(stripped)]
        lines.append((indent + _HSPACE_RUN.sub(" ", stripped)).rstrip())
    text = "\n".join(lines)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


normalize_text = normalise_text  # US-spelling alias


def normalise_lossless(text: str) -> str:
    """Lossless normaliser for CSV/TSV/JSON: keeps tabs, repeated spaces and row shape intact."""
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    text = "".join(" " if (ch.isspace() and ch not in "\n\t") else ch for ch in text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")
    lines = text.split("\n")
    text = "\n".join(lines)
    return text.strip()


def _dataset_profile(text: str, delimiter: str, *, sample_rows: int = 2000) -> dict:
    """Small deterministic dataset profile for CSV/TSV uploads (bounded, JSON-safe)."""
    if not text:
        return {}
    import datetime as _dt
    try:
        delim = delimiter or ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        try:
            rows = []
            hit_limit = False
            for idx, row in enumerate(reader):
                if idx >= sample_rows:
                    hit_limit = True
                    break
                rows.append(row)
        except csv.Error:
            return {}
        if not rows:
            return {}
        header = [(str(c).strip() or ("column_%d" % (i + 1)))[:60] for i, c in enumerate(rows[0])]
        # If the first row looks like data (mostly numbers), synthesize column names and keep it.
        data_rows = rows[1:]
        first_looks_header = bool(rows[0]) and not all(re.fullmatch(r"[-+]?\d+(?:\.\d+)?", str(c).strip()) for c in rows[0] if str(c).strip())
        if not first_looks_header:
            header = ["column_%d" % (i + 1) for i in range(max(len(r) for r in rows[:5]))]
            data_rows = rows
        width = min(max(len(header), max((len(r) for r in data_rows[:50]), default=0)), 40)
        header = (header + ["column_%d" % (i + 1) for i in range(len(header), width)])[:width]

        def infer(col_vals):
            present = [v.strip() for v in col_vals if str(v).strip()]
            if not present:
                return "empty"
            def is_int(v): return bool(re.fullmatch(r"[-+]?\d+", v))
            def is_float(v): return bool(re.fullmatch(r"[-+]?\d*\.\d+(?:[eE][-+]?\d+)?", v))
            if all(is_int(v) for v in present):
                return "integer"
            if all(is_int(v) or is_float(v) for v in present):
                return "float"
            if all(re.fullmatch(r"(?:true|false|yes|no)", v, re.I) for v in present):
                return "boolean"
            if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in present):
                try:
                    for v in present[:20]: _dt.date.fromisoformat(v)
                    return "date"
                except ValueError:
                    pass
            return "text"

        columns = []
        for ci in range(width):
            vals = [r[ci].strip() if ci < len(r) else "" for r in data_rows]
            present = [v for v in vals if v]
            ctype = infer(vals)
            col = {"name": header[ci], "type": ctype, "non_empty": len(present),
                   "missing": len(vals) - len(present), "unique": len(set(present)),
                   "examples": list(dict.fromkeys(present))[:3]}
            if ctype in ("integer", "float") and present:
                try:
                    raw_nums = [float(v.replace(",", "")) for v in present[:5000]]
                    nums = [n for n in raw_nums if __import__("math").isfinite(n)]
                    if nums:
                        col["min"] = min(nums); col["max"] = max(nums); col["mean"] = round(sum(nums) / len(nums), 6)
                except (ValueError, OverflowError):
                    pass
            columns.append(col)
        sample = [[str(c)[:120] for c in (r[:width] + [""] * max(0, width - len(r)))] for r in data_rows[:5]]
        return {"rows_total": len(data_rows), "columns_total": width, "sampled_rows": min(len(data_rows), sample_rows),
                "truncated": bool(hit_limit), "columns": columns, "sample": sample}
    except Exception:
        return {}


def _human_bytes(n: int) -> str:
    if n >= 1024 * 1024 * 1024:
        return "%.1f GB" % (n / (1024 * 1024 * 1024))
    if n >= 1024 * 1024:
        return "%.1f MB" % (n / (1024 * 1024))
    if n >= 1024:
        return "%.1f KB" % (n / 1024)
    return "%d bytes" % n


def _last_line(err: str) -> str:
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def _run_tool(argv, timeout: float = SUBPROCESS_TIMEOUT):
    """Run a local tool without a shell. Returns (rc, stdout, stderr) as text."""
    try:
        proc = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False,
        )
        return (
            proc.returncode,
            proc.stdout.decode("utf-8", "replace"),
            proc.stderr.decode("utf-8", "replace"),
        )
    except FileNotFoundError:
        return 127, "", "tool not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except Exception as exc:  # pragma: no cover - defensive
        return 1, "", str(exc)


@contextmanager
def _temp_file(data: bytes, suffix: str):
    """Write bytes to a private temp file and always remove it afterwards."""
    fd, path = tempfile.mkstemp(prefix=tenant.temp_prefix("zivo_ingest") + "_", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        yield path
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Plain text decoding
# ---------------------------------------------------------------------------

def _decode_text_bytes(data: bytes):
    """Decode bytes to (text, encoding). UTF-8/UTF-16/UTF-32 via BOM, then
    strict UTF-8, then Windows-1252 (with replacement)."""
    if data.startswith(codecs.BOM_UTF32_LE) or data.startswith(codecs.BOM_UTF32_BE):
        return data.decode("utf-32"), "utf-32"
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16"), "utf-16"
    if b"\x00" in data[:4096]:
        raise IngestError(
            "parse_error",
            "That text file contains binary data and could not be read as text.",
        )
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252"


# ---------------------------------------------------------------------------
# HTML -> text
# ---------------------------------------------------------------------------

_HTML_SKIP = frozenset({
    "script", "style", "noscript", "template", "svg", "canvas",
    "iframe", "object", "embed",
})
_HTML_BLOCK = frozenset({
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "tbody", "tfoot", "thead", "tr", "ul",
})
_HTML_CELL = frozenset({"td", "th"})


class _HTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip = 0
        self._in_title = 0

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if tag in _HTML_SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title += 1
            self.parts.append("\n")
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n" + "#" * int(tag[1]) + " ")
        elif tag in _HTML_CELL:
            self.parts.append(" | ")
        elif tag in _HTML_BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if tag in _HTML_SKIP:
            if self._skip:
                self._skip -= 1
            return
        if self._skip:
            return
        if tag == "title":
            if self._in_title:
                self._in_title -= 1
            self.parts.append("\n")
        elif tag in _HTML_BLOCK and tag != "li":
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.parts.append(data)


def _extract_html(text: str):
    parser = _HTMLTextExtractor()
    try:
        parser.feed(text)
        parser.close()
        raw = "".join(parser.parts)
    except Exception:  # extremely broken markup: crude tag strip fallback
        import html as _html
        cleaned = re.sub(
            r"<(script|style|noscript)\b.*?</\1\s*>", " ", text,
            flags=re.I | re.S,
        )
        raw = _html.unescape(re.sub(r"<[^>]+>", "\n", cleaned))
    title = normalise_text(" ".join(parser.title_parts))[:200]
    extra = {"engine": "builtin-html"}
    if title:
        extra["title"] = title
    return raw, extra


# ---------------------------------------------------------------------------
# JSON / JSONL
# ---------------------------------------------------------------------------

def _json_type_and_count(obj):
    if isinstance(obj, dict):
        return "object", len(obj)
    if isinstance(obj, list):
        return "array", len(obj)
    if isinstance(obj, str):
        return "string", None
    if isinstance(obj, bool):
        return "boolean", None
    if obj is None:
        return "null", None
    return "number", None


def _extract_json(text: str):
    """Pretty-print valid JSON; accept JSON Lines as a fallback."""
    try:
        obj = json.loads(text)
    except Exception as exc:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if lines:
            try:
                objs = [json.loads(ln) for ln in lines]
                body = "\n".join(
                    json.dumps(o, ensure_ascii=False) for o in objs
                )
                extra = {
                    "engine": "builtin",
                    "jsonl": True,
                    "json_type": "jsonl",
                    "json_items": len(objs),
                }
                return body, extra
            except Exception:
                pass
        raise IngestError(
            "invalid_json",
            "That file is not valid JSON. Fix the syntax or upload it as plain text.",
            detail=str(exc)[:300],
        )
    body = json.dumps(obj, ensure_ascii=False, indent=2)
    jtype, jcount = _json_type_and_count(obj)
    extra = {"engine": "builtin", "json_type": jtype}
    if jcount is not None:
        extra["json_items"] = jcount
    return body, extra


# ---------------------------------------------------------------------------
# CSV stats
# ---------------------------------------------------------------------------

def _csv_stats(text: str) -> dict:
    try:
        sample = text[:8192]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
            dialect = csv.excel
        rows = 0
        columns = 0
        for row in csv.reader(io.StringIO(text), dialect):
            rows += 1
            if len(row) > columns:
                columns = len(row)
            if rows >= 200_000:
                break
        return {"rows": rows, "columns": columns, "delimiter": delimiter}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _pdf_pages_from_formfeeds(out: str):
    if not out:
        return None
    parts = out.split("\f")
    if parts and not parts[-1].strip():
        parts.pop()
    if not parts:
        return None
    return len(parts)


def _pdf_page_count_from_pdfinfo(data: bytes):
    if not _has_tool("pdfinfo"):
        return None
    try:
        with _temp_file(data, ".pdf") as path:
            rc, out, _err = _run_tool(["pdfinfo", path], 15)
        if rc == 0:
            m = re.search(r"^Pages:\s*(\d+)", out, re.M)
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return None


def _tesseract_tsv(path: str, psm: str = "3", timeout: float = 60):
    """Run tesseract TSV output and rebuild text plus confidence stats.

    Returns (text, confidence_mean_0_100 or None, word_count, low_conf_word_count).
    """
    try:
        rc, out, _err = _run_tool(
            ["tesseract", path, "stdout", "-l", "eng", "--psm", str(psm), "tsv"], timeout
        )
    except Exception:
        return "", None, 0, 0
    if rc != 0 or not out:
        return "", None, 0, 0
    try:
        rows = list(csv.reader(io.StringIO(out), delimiter="\t"))
    except Exception:
        return "", None, 0, 0
    if not rows:
        return "", None, 0, 0
    header = [h.strip().lower() for h in rows[0]]
    def idx(name):
        try: return header.index(name)
        except ValueError: return -1
    i_level, i_page, i_block, i_par, i_line, i_word, i_conf, i_text = (
        idx("level"), idx("page_num"), idx("block_num"), idx("par_num"), idx("line_num"), idx("word_num"), idx("conf"), idx("text")
    )
    if min(i_level, i_text, i_conf) < 0:
        return "", None, 0, 0
    lines = []
    cur_key = None; cur_words = []
    confs = []; low = 0
    for row in rows[1:]:
        if len(row) <= max(i_level, i_text, i_conf):
            continue
        if str(row[i_level]).strip() != "5":
            continue
        word = str(row[i_text]).strip()
        if not word:
            continue
        try:
            conf = float(row[i_conf])
        except (TypeError, ValueError):
            conf = -1.0
        if conf < 0:
            continue
        key = tuple(row[i] if i >= 0 and i < len(row) else "" for i in (i_page, i_block, i_par, i_line)) if min(i_page, i_block, i_par, i_line) >= 0 else ("", "", "", len(lines))
        if key != cur_key:
            if cur_words:
                lines.append(" ".join(cur_words))
            cur_words = []; cur_key = key
        cur_words.append(word)
        confs.append(conf)
        if conf < 60:
            low += 1
    if cur_words:
        lines.append(" ".join(cur_words))
    text = "\n".join(lines).strip()
    mean = round(sum(confs) / len(confs), 1) if confs else None
    return text, mean, len(confs), low


def _confidence_level(conf):
    if conf is None:
        return "unknown"
    if conf >= 85:
        return "high"
    if conf >= 70:
        return "medium"
    return "low"


def _ocr_pdf_pages(data: bytes, max_pages: int = PDF_OCR_MAX_PAGES):
    """Render first pages of a scanned PDF and OCR with confidence. Returns (text, used, confidence)."""
    if not (_has_tool("pdftoppm") and _has_tool("tesseract")):
        return "", 0, None
    workdir = tempfile.mkdtemp(prefix=tenant.temp_prefix("zivo_ingest_pdf") + "_")
    try:
        pdf_path = os.path.join(workdir, "input.pdf")
        with open(pdf_path, "wb") as fh:
            fh.write(data)
        prefix = os.path.join(workdir, "page")
        rc, _out, _err = _run_tool(
            ["pdftoppm", "-r", "150", "-png", "-f", "1", "-l", str(max_pages), pdf_path, prefix],
            60,
        )
        if rc != 0:
            return "", 0, None
        names = sorted(
            f for f in os.listdir(workdir)
            if f.startswith("page") and f.lower().endswith(".png")
        )
        texts = []; used = 0; confs = []
        for name in names[:max_pages]:
            used += 1
            page_path = os.path.join(workdir, name)
            text, conf, _words, _low = _tesseract_tsv(page_path, "3", 40)
            if not text.strip():
                text, conf, _words, _low = _tesseract_tsv(page_path, "6", 40)
            if text.strip():
                texts.append("[Page %d]\n%s" % (used, text.strip()))
                if conf is not None:
                    confs.append(conf)
        mean = round(sum(confs) / len(confs), 1) if confs else None
        return "\n\n".join(texts), used, mean
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _ocr_pdf(data: bytes, max_pages: int = PDF_OCR_MAX_PAGES):
    """Backward-compatible wrapper: returns (text, pages_used)."""
    text, used, _conf = _ocr_pdf_pages(data, max_pages)
    return text, used


def _pipe_table_lines(page_text: str) -> str:
    """Turn aligned multi-space column groups (>=2 consecutive lines) into 'A | B' table rows."""
    lines = page_text.split("\n")
    out = []
    i = 0
    col_re = re.compile(r"\S {2,}\S")
    while i < len(lines):
        if col_re.search(lines[i].strip()):
            j = i
            while j < len(lines) and col_re.search(lines[j].strip()):
                j += 1
            if j - i >= 2:
                for ln in lines[i:j]:
                    out.append(re.sub(r" {2,}", " | ", ln.strip()))
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _format_pdf_pages(raw: str, *, layout: bool = True) -> str:
    """Insert stable [Page N] markers and pipe table rows for aligned columns."""
    pages = str(raw or "").split("\f")
    if len(pages) > 1 and not pages[-1].strip():
        pages = pages[:-1]
    out = []
    for idx, page in enumerate(pages, 1):
        body = _pipe_table_lines(page) if layout else page
        body = body.strip("\n")
        if body.strip() or len(pages) == 1:
            out.append("[Page %d]\n%s" % (idx, body.strip()))
    return "\n\n".join(x for x in out if x.strip())


def _extract_pdf(data: bytes, max_chars: int):
    """pdftotext -layout first, pypdf fallback, then local OCR with confidence for scanned PDFs."""
    if b"%PDF-" not in data[:1024]:
        raise IngestError("parse_error", "That file does not look like a valid PDF.")
    extra = {"engine": "pdf", "pages": None, "ocr_used": False}
    raw = ""
    errors: list[str] = []
    parsed_ok = False

    # 1) poppler pdftotext: fast and good reading order. Large PDFs (up to the
    # 1 GB upload cap) get proportionally more time before pypdf fallback/OCR.
    pdf_timeout = 45 if len(data) <= 50 * 1024 * 1024 else min(600, 45 + len(data) // (4 * 1024 * 1024))
    if _has_tool("pdftotext"):
        try:
            with _temp_file(data, ".pdf") as path:
                rc, out, err = _run_tool(
                    ["pdftotext", "-layout", "-enc", "UTF-8", "-q", path, "-"], pdf_timeout
                )
        except Exception as exc:
            rc, out, err = 1, "", str(exc)
        if rc == 0:
            parsed_ok = True
            extra["pages"] = _pdf_pages_from_formfeeds(out)
            if out.strip():
                raw = _format_pdf_pages(out, layout=True)
                extra["engine"] = "pdftotext"
        else:
            errors.append("pdftotext: " + _last_line(err))
            if re.search(r"password|encrypt", err or "", re.I):
                raise IngestError(
                    "encrypted_pdf",
                    "That PDF is password-protected. Remove the password and upload it again.",
                )

    # 2) pypdf: fallback text extraction + page count
    if not raw.strip():
        try:
            from pypdf import PdfReader

            try:
                logging.getLogger("pypdf").setLevel(logging.ERROR)
            except Exception:
                pass
            reader = PdfReader(io.BytesIO(data))
            parsed_ok = True
            if getattr(reader, "is_encrypted", False):
                try:
                    unlocked = reader.decrypt("")
                except Exception:
                    unlocked = 0
                if not unlocked:
                    raise IngestError(
                        "encrypted_pdf",
                        "That PDF is password-protected. Remove the password and upload it again.",
                    )
            try:
                n_pages = len(reader.pages)
            except Exception:
                n_pages = 0
            extra["pages"] = n_pages or extra["pages"]
            parts = []
            total = 0
            for i in range(min(n_pages, MAX_PDF_PAGES)):
                try:
                    page_text = reader.pages[i].extract_text() or ""
                except Exception:
                    page_text = ""
                body = _pipe_table_lines(page_text).strip()
                if body:
                    parts.append("[Page %d]\n%s" % (i + 1, body))
                total += len(page_text)
                if total > max_chars + 2000:
                    break
            text = "\n\n".join(parts)
            if text.strip():
                raw = text
                extra["engine"] = "pypdf"
        except IngestError:
            raise
        except Exception as exc:
            errors.append("pypdf: " + str(exc)[:200])

    # 3) OCR fallback for image-only PDFs (first PDF_OCR_MAX_PAGES pages only)
    if len(raw.strip()) < MIN_PDF_TEXT_CHARS:
        ocr_text, ocr_pages, ocr_conf = _ocr_pdf_pages(data, PDF_OCR_MAX_PAGES)
        if ocr_text and len(ocr_text.strip()) > len(raw.strip()):
            raw = ocr_text
            extra["engine"] = "pdf-ocr"
            extra["ocr_used"] = True
            extra["ocr_pages"] = ocr_pages
            if ocr_conf is not None:
                extra["ocr_confidence"] = ocr_conf
                extra["ocr_confidence_level"] = _confidence_level(ocr_conf)

    if not raw.strip():
        if extra.get("pages") is None:
            extra["pages"] = _pdf_page_count_from_pdfinfo(data)
        if errors or not parsed_ok:
            raise IngestError(
                "parse_error",
                "Could not read that PDF. It may be damaged or not a real PDF.",
                detail="; ".join(errors)[:500] or None,
                info=dict(extra),
            )
        raise IngestError(
            "no_text",
            "No readable text was found in this PDF. It may be a scanned document; try uploading each page as an image.",
            info=dict(extra),
        )
    return raw, extra


# ---------------------------------------------------------------------------
# DOCX (python-docx primary, zip XML fallback)
# ---------------------------------------------------------------------------

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _validate_docx_zip(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                raise IngestError(
                    "parse_error",
                    "That .docx file does not contain Word document content.",
                )
            info = zf.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise IngestError(
                    "too_large",
                    "That Word document's content is too large to read.",
                )
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(
            "parse_error",
            "That file is not a readable .docx document (it may be damaged or not a Word file).",
            detail=str(exc)[:200],
        )


def _iter_docx_blocks(document):
    """Yield python-docx Paragraph and Table objects in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        tag = getattr(child, "tag", "")
        if tag.endswith("}p"):
            yield Paragraph(child, document)
        elif tag.endswith("}tbl"):
            yield Table(child, document)


def _docx_heading_prefix(style_name: str) -> str:
    low = (style_name or "").strip().lower()
    if low.startswith("heading"):
        digits = "".join(ch for ch in style_name if ch.isdigit())
        level = min(6, int(digits)) if digits else 1
        return "#" * level + " "
    if low == "title":
        return "# "
    return ""


def _docx_with_python_docx(data: bytes):
    """Returns (raw_text, extra) or None when python-docx is unavailable."""
    try:
        import docx
    except Exception:
        return None
    document = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    n_paragraphs = 0
    n_tables = 0
    for block in _iter_docx_blocks(document):
        if hasattr(block, "rows"):  # Table
            n_tables += 1
            rows_out = []
            for row in block.rows:
                cells = [" ".join((cell.text or "").split()) for cell in row.cells]
                row_line = " | ".join(cells).strip()
                if row_line.replace("|", "").strip():
                    rows_out.append(row_line)
            if rows_out:
                lines.append("\n".join(rows_out))
                lines.append("")
            continue
        n_paragraphs += 1
        text = (block.text or "").strip()
        if not text:
            continue
        style_name = ""
        try:
            style_name = block.style.name or ""
        except Exception:
            pass
        prefix = _docx_heading_prefix(style_name)
        low = style_name.lower()
        is_list = low.startswith("list") and ("bullet" in low or "number" in low)
        if not prefix and is_list:
            prefix = "- "
        lines.append(prefix + text)
    extra = {
        "engine": "python-docx",
        "paragraphs": n_paragraphs,
        "tables": n_tables,
    }
    try:
        cp = document.core_properties
        if cp.title:
            extra["title"] = str(cp.title).strip()[:200]
        if cp.author:
            extra["author"] = str(cp.author).strip()[:120]
    except Exception:
        pass
    return "\n".join(lines), extra


def _wordml_paragraph_text(p) -> str:
    parts: list[str] = []
    for el in p.iter():
        tag = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
        if tag == "t":
            parts.append(el.text or "")
        elif tag == "tab":
            parts.append("\t")
        elif tag in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)


def _wordml_table_lines(tbl) -> list[str]:
    out: list[str] = []
    for tr in tbl.findall(_W_NS + "tr"):
        cells = []
        for tc in tr.findall(_W_NS + "tc"):
            paras = [_wordml_paragraph_text(p).strip() for p in tc.findall(_W_NS + "p")]
            cells.append(" ".join(x for x in paras if x))
        line = " | ".join(cells).strip()
        if line.replace("|", "").strip():
            out.append(line)
    return out


def _docx_with_zip_xml(data: bytes):
    """Fallback DOCX reader using only zipfile + ElementTree."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("word/document.xml")
    root = ET.fromstring(xml)
    body = root.find(_W_NS + "body")
    if body is None:
        body = root
    lines: list[str] = []
    n_paragraphs = 0
    n_tables = 0
    for child in list(body):
        local = child.tag.rsplit("}", 1)[-1] if isinstance(child.tag, str) else ""
        if local == "p":
            n_paragraphs += 1
            text = _wordml_paragraph_text(child).strip()
            if not text:
                continue
            style_val = ""
            st = child.find(_W_NS + "pPr/" + _W_NS + "pStyle")
            if st is not None:
                style_val = st.get(_W_NS + "val") or st.get("val") or ""
            prefix = ""
            if style_val.lower().startswith("heading"):
                digits = "".join(ch for ch in style_val if ch.isdigit())
                prefix = "#" * (min(6, int(digits)) if digits else 1) + " "
            elif style_val.lower() == "title":
                prefix = "# "
            if not prefix and child.find(_W_NS + "pPr/" + _W_NS + "numPr") is not None:
                prefix = "- "
            lines.append(prefix + text)
        elif local == "tbl":
            n_tables += 1
            rows = _wordml_table_lines(child)
            if rows:
                lines.append("\n".join(rows))
                lines.append("")
        else:
            # e.g. content controls: pull any paragraphs we have not visited
            for p in child.iter(_W_NS + "p"):
                t = _wordml_paragraph_text(p).strip()
                if t:
                    lines.append(t)
                    n_paragraphs += 1
    extra = {
        "engine": "zip-xml",
        "paragraphs": n_paragraphs,
        "tables": n_tables,
    }
    return "\n".join(lines), extra


def _extract_docx(data: bytes):
    _validate_docx_zip(data)
    notes: list[str] = []
    got = None
    try:
        got = _docx_with_python_docx(data)
    except Exception as exc:
        notes.append("python-docx: " + str(exc)[:200])
    if got is not None and got[0].strip():
        return got
    try:
        text, extra = _docx_with_zip_xml(data)
        if text.strip():
            return text, extra
    except Exception as exc:
        notes.append("zip-xml: " + str(exc)[:200])
    if got is not None:
        return got  # valid but empty document -> no_text later
    raise IngestError(
        "parse_error",
        "Could not read that Word document.",
        detail="; ".join(notes)[:500] or None,
    )


# ---------------------------------------------------------------------------
# Archived office/ebook formats: PPTX, XLSX, EPUB (stdlib zip + ElementTree)
# ---------------------------------------------------------------------------

_ARCHIVE_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")


def _zip_safe_name(name: str) -> bool:
    raw = str(name or "")
    if not raw or "\x00" in raw or "\\" in raw or raw.startswith("/"):
        return False
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    return bool(parts) and not any(p == ".." for p in parts)


def _norm_member(name: str) -> str:
    return "/".join(p for p in str(name or "").replace("\\", "/").split("/") if p not in ("", "."))


def _resolve_member(base_dir: str, target: str):
    """Resolve an internal zip link relative to base_dir; None if external or unsafe."""
    from urllib.parse import unquote
    t = str(target or "").strip()
    if not t or t.startswith("/") or t.startswith("\\") or "\\" in t or "\x00" in t:
        return None
    low = t.lower()
    if re.match(r"^[a-z][a-z0-9+.-]*:", low) or low.startswith("//"):
        return None
    t = t.split("#", 1)[0].split("?", 1)[0]
    if not t:
        return None
    try:
        t = unquote(t)
    except Exception:
        pass
    base_parts = [p for p in str(base_dir or "").split("/") if p and p != "."]
    for part in t.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not base_parts:
                return None
            base_parts.pop()
        else:
            base_parts.append(part)
    return "/".join(base_parts) if base_parts else None


@contextmanager
def _validate_archive_zip(data: bytes, required: str, label: str):
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:
        raise IngestError(
            "parse_error",
            "That file is not a readable %s file (it may be damaged or mislabelled)." % label,
            detail=str(exc)[:200],
        )
    try:
        infos = zf.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise IngestError("too_large", "That %s file has too many internal parts to read safely." % label)
        total = 0
        names = set()
        for info in infos:
            raw_name = info.filename or ""
            if not _zip_safe_name(raw_name):
                raise IngestError("parse_error", "That %s file contains an unsafe internal path." % label)
            names.add(raw_name)
            total += max(0, int(info.file_size or 0))
            if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise IngestError("too_large", "That %s file expands to too much data to read safely." % label)
        if required not in names:
            raise IngestError("parse_error", "That file does not contain %s content." % label)
    except IngestError:
        zf.close()
        raise
    except Exception as exc:
        zf.close()
        raise IngestError("parse_error", "That file is not a readable %s file." % label, detail=str(exc)[:200])
    try:
        yield zf
    finally:
        try:
            zf.close()
        except Exception:
            pass


def _zip_read(zf, name: str, *, max_bytes: int | None = None) -> bytes:
    limit = MAX_OFFICE_XML_BYTES if max_bytes is None else int(max_bytes)
    norm = _norm_member(name)
    if not norm or not _zip_safe_name(norm):
        raise IngestError("parse_error", "That book or document contains an unsafe internal path.")
    try:
        info = zf.getinfo(norm)
    except KeyError:
        raise IngestError("parse_error", "That file is missing an internal part.", detail=norm[:200])
    if int(info.file_size or 0) > limit:
        raise IngestError("too_large", "A part of that file is too large to read safely.")
    try:
        with zf.open(info) as fh:
            raw = fh.read(limit + 1)
    except Exception as exc:
        raise IngestError("parse_error", "That file has a damaged internal part.", detail=str(exc)[:200])
    if len(raw) > limit:
        raise IngestError("too_large", "A part of that file is too large to read safely.")
    return raw


def _zip_has(zf, name: str) -> bool:
    try:
        return _norm_member(name) in set(zf.namelist())
    except Exception:
        return False


def _parse_xml_part(raw: bytes, label: str = "document"):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise IngestError("parse_error", "That %s uses unsupported XML declarations." % label)
    try:
        return ET.fromstring(raw)
    except Exception as exc:
        raise IngestError("parse_error", "That %s has unreadable XML content." % label, detail=str(exc)[:200])


def _local(tag) -> str:
    try:
        return str(tag).rsplit("}", 1)[-1]
    except Exception:
        return ""


def _rels_map(zf, rels_path: str, *, base_dir: str = "") -> dict:
    """Read a .rels part into {Id: (resolved_member, Type, TargetMode)}."""
    if not _zip_has(zf, rels_path):
        return {}
    try:
        root = _parse_xml_part(_zip_read(zf, rels_path), "relationships")
    except IngestError:
        return {}
    out = {}
    for el in root.iter():
        if _local(el.tag) != "Relationship":
            continue
        rid = str(el.get("Id") or "")
        if not rid:
            continue
        mode = str(el.get("TargetMode") or "")
        target = str(el.get("Target") or "")
        resolved = None if mode.lower() == "external" else _resolve_member(base_dir, target)
        out[rid] = (resolved, str(el.get("Type") or ""), mode)
    return out


def _pptx_paragraph_lines(root):
    lines: list[str] = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        chunks: list[str] = []
        for el in p.iter():
            tag = _local(el.tag)
            if tag == "t":
                chunks.append(el.text or "")
            elif tag in ("br", "cr"):
                chunks.append(" ")
        line = re.sub(r"\s+", " ", "".join(chunks)).strip()
        if line:
            lines.append(line)
    return lines


def _extract_pptx(data: bytes):
    label = "PowerPoint"
    with _validate_archive_zip(data, "ppt/presentation.xml", label) as zf:
        pres = _parse_xml_part(_zip_read(zf, "ppt/presentation.xml"), label)
        rels = _rels_map(zf, "ppt/_rels/presentation.xml.rels", base_dir="ppt")
        slide_targets: list[str] = []
        for el in pres.iter():
            if _local(el.tag) != "sldId":
                continue
            rid = ""
            for k, v in el.attrib.items():
                if _local(k) == "id" and str(k).startswith("{"):
                    rid = str(v)
                    break
            if rid and rid in rels and rels[rid][0]:
                slide_targets.append(rels[rid][0])
        if not slide_targets:
            numbered = []
            for name in zf.namelist():
                m = re.fullmatch(r"ppt/slides/slide(\d{1,5})\.xml", name)
                if m:
                    numbered.append((int(m.group(1)), name))
            slide_targets = [name for _, name in sorted(numbered)]
        slides_out: list[str] = []
        notes_count = 0
        capped = len(slide_targets) > MAX_PPTX_SLIDES
        for idx, target in enumerate(slide_targets[:MAX_PPTX_SLIDES], 1):
            if not target or not _zip_has(zf, target):
                continue
            try:
                slide_root = _parse_xml_part(_zip_read(zf, target), "slide")
            except IngestError:
                continue
            lines = _pptx_paragraph_lines(slide_root)
            block: list[str] = ["[Slide %d]" % idx]
            if lines:
                block.append("\n".join(lines))
            slide_dir = target.rsplit("/", 1)[0] if "/" in target else ""
            slide_name = target.rsplit("/", 1)[-1]
            srels = _rels_map(zf, (slide_dir + "/_rels/" if slide_dir else "_rels/") + slide_name + ".rels", base_dir=slide_dir)
            notes_lines: list[str] = []
            for _rid, (resolved, rtype, _mode) in srels.items():
                if not resolved or not rtype.lower().endswith("/notesslide"):
                    continue
                if not _zip_has(zf, resolved):
                    continue
                try:
                    nroot = _parse_xml_part(_zip_read(zf, resolved), "slide notes")
                except IngestError:
                    continue
                notes_count += 1
                notes_lines.extend(_pptx_paragraph_lines(nroot))
                break
            if notes_lines:
                block.append("Notes: " + " ".join(notes_lines))
            slides_out.append("\n".join(block))
        extra = {
            "engine": "builtin-pptx",
            "slides": len(slides_out),
            "notes_slides": notes_count,
        }
        if capped:
            extra["parts_truncated"] = True
        return "\n\n".join(slides_out), extra


def _xlsx_col_index(ref: str, fallback: int) -> int:
    m = re.match(r"([A-Za-z]{1,3})", str(ref or ""))
    if not m:
        return fallback
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - 64)
    return max(0, idx - 1)


def _xlsx_shared_strings(zf) -> list[str]:
    if not _zip_has(zf, "xl/sharedStrings.xml"):
        return []
    root = _parse_xml_part(_zip_read(zf, "xl/sharedStrings.xml"), "spreadsheet")
    out: list[str] = []
    for si in root:
        if _local(si.tag) != "si":
            continue
        out.append("".join(str(t.text or "") for t in si.iter() if _local(t.tag) == "t"))
        if len(out) >= 100_000:
            break
    return out


def _xlsx_cell_value(cell, shared: list[str]) -> str:
    ctype = str(cell.get("t") or "")
    if ctype == "inlineStr":
        return "".join(str(el.text or "") for el in cell.iter() if _local(el.tag) == "t")[:4000]
    val = ""
    for child in list(cell):
        if _local(child.tag) == "v":
            val = str(child.text or "")
            break
    if ctype == "s":
        try:
            idx = int(val)
        except (TypeError, ValueError):
            return ""
        return shared[idx][:4000] if 0 <= idx < len(shared) else ""
    if ctype == "b":
        return "TRUE" if val.strip() == "1" else ("FALSE" if val.strip() == "0" else val[:40])
    if ctype == "e":
        return ""
    return val[:4000]


def _xlsx_sheet_rows(zf, target: str, shared: list[str], max_rows: int, max_cols: int):
    root = _parse_xml_part(_zip_read(zf, target), "worksheet")
    rows: list[list[str]] = []
    truncated = False
    for row_el in root.iter():
        if _local(row_el.tag) != "row":
            continue
        if len(rows) >= max_rows:
            truncated = True
            break
        cells: dict[int, str] = {}
        next_idx = 0
        for cell in list(row_el):
            if _local(cell.tag) != "c":
                continue
            col_idx = _xlsx_col_index(str(cell.get("r") or ""), next_idx)
            next_idx = col_idx + 1
            if col_idx >= max_cols:
                truncated = True
                continue
            val = re.sub(r"\s+", " ", _xlsx_cell_value(cell, shared)).strip()
            if val:
                cells[col_idx] = val
        if not cells:
            continue
        width = max(cells.keys()) + 1
        rows.append([cells.get(i, "") for i in range(width)])
    return rows, truncated


def _extract_xlsx(data: bytes):
    label = "Excel workbook"
    with _validate_archive_zip(data, "xl/workbook.xml", label) as zf:
        wb = _parse_xml_part(_zip_read(zf, "xl/workbook.xml"), label)
        rels = _rels_map(zf, "xl/_rels/workbook.xml.rels", base_dir="xl")
        shared = _xlsx_shared_strings(zf)
        sheets: list[tuple[str, str]] = []
        for el in wb.iter():
            if _local(el.tag) != "sheet":
                continue
            name = re.sub(r"\s+", " ", str(el.get("name") or "")).strip()[:120] or ("Sheet %d" % (len(sheets) + 1))
            rid = ""
            for k, v in el.attrib.items():
                if _local(k) == "id" and str(k).startswith("{"):
                    rid = str(v)
                    break
            target = rels.get(rid, (None, "", ""))[0] if rid else None
            if not target:
                target = "xl/worksheets/sheet%d.xml" % (len(sheets) + 1)
            sheets.append((name, target))
        if not sheets:
            numbered = []
            for name in zf.namelist():
                m = re.fullmatch(r"xl/worksheets/sheet(\d{1,5})\.xml", name)
                if m:
                    numbered.append((int(m.group(1)), name))
            sheets = [("Sheet %d" % n, name) for n, name in sorted(numbered)]
        capped = len(sheets) > MAX_XLSX_SHEETS
        sheets = sheets[:MAX_XLSX_SHEETS]
        parts: list[str] = []
        summaries: list[dict] = []
        first_profile: dict = {}
        total_rows = 0
        for name, target in sheets:
            if not target or not _zip_has(zf, target):
                continue
            remaining = MAX_XLSX_TOTAL_ROWS - total_rows
            if remaining <= 0:
                capped = True
                break
            rows, trunc = _xlsx_sheet_rows(zf, target, shared, min(MAX_XLSX_ROWS_PER_SHEET, remaining), MAX_XLSX_COLS)
            if trunc:
                capped = True
            total_rows += len(rows)
            buf = io.StringIO()
            writer = csv.writer(buf, delimiter=",", lineterminator="\n")
            for row in rows:
                writer.writerow(row[:MAX_XLSX_COLS])
            csv_text = buf.getvalue().strip()
            width = max((len(r) for r in rows), default=0)
            summaries.append({"name": name, "rows": len(rows), "columns": width})
            if not first_profile and csv_text:
                first_profile = _dataset_profile(csv_text, ",")
            parts.append("# Sheet: %s\n%s" % (name, csv_text if csv_text else "(empty sheet)"))
        extra = {
            "engine": "builtin-xlsx",
            "sheet_count": len(summaries),
            "sheets": summaries[:MAX_XLSX_SHEETS],
        }
        if first_profile:
            extra["profile"] = first_profile
        if capped:
            extra["parts_truncated"] = True
        return "\n\n".join(parts), extra


def _decode_markup(raw: bytes) -> str:
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    m = re.search(rb'encoding=["\']([A-Za-z0-9._-]{2,24})["\']', raw[:400])
    if m:
        try:
            return raw.decode(m.group(1).decode("ascii"), errors="replace")
        except Exception:
            pass
    return raw.decode("cp1252", errors="replace")


def _extract_epub(data: bytes):
    label = "EPUB"
    with _validate_archive_zip(data, "META-INF/container.xml", label) as zf:
        container = _parse_xml_part(_zip_read(zf, "META-INF/container.xml"), label)
        opf_paths: list[str] = []
        for el in container.iter():
            if _local(el.tag) != "rootfile":
                continue
            fp = str(el.get("full-path") or "").strip()
            mt = str(el.get("media-type") or "").lower()
            if fp and _zip_safe_name(fp) and ("oebps-package" in mt or fp.lower().endswith(".opf") or not mt):
                opf_paths.append(_norm_member(fp))
        opf_path = next((p for p in opf_paths if _zip_has(zf, p)), opf_paths[0] if opf_paths else "")
        if not opf_path or not _zip_has(zf, opf_path):
            raise IngestError("parse_error", "That EPUB does not include a readable package document.")
        opf = _parse_xml_part(_zip_read(zf, opf_path), label)
        base_dir = opf_path.rsplit("/", 1)[0] if "/" in opf_path else ""
        title = ""
        author = ""
        language = ""
        manifest: dict[str, tuple[str, str]] = {}
        spine_ids: list[str] = []
        for el in opf.iter():
            tag = _local(el.tag)
            if tag == "title" and not title:
                title = re.sub(r"\s+", " ", str(el.text or "")).strip()[:200]
            elif tag == "creator" and not author:
                author = re.sub(r"\s+", " ", str(el.text or "")).strip()[:160]
            elif tag == "language" and not language:
                language = re.sub(r"\s+", " ", str(el.text or "")).strip()[:40]
            elif tag == "item":
                iid = str(el.get("id") or "")
                href = str(el.get("href") or "")
                mt = str(el.get("media-type") or "").lower()
                if iid:
                    manifest[iid] = (href, mt)
            elif tag == "itemref":
                idref = str(el.get("idref") or "")
                linear = str(el.get("linear") or "yes").lower()
                if idref and linear != "no":
                    spine_ids.append(idref)
        chapters: list[str] = []
        chapter_titles: list[str] = []
        capped = len(spine_ids) > MAX_EPUB_CHAPTERS
        for idref in spine_ids:
            item = manifest.get(idref)
            if not item:
                continue
            href, mt = item
            resolved = _resolve_member(base_dir, href)
            if not resolved or not _zip_has(zf, resolved):
                continue
            low = resolved.lower()
            if not low.endswith((".xhtml", ".html", ".htm")):
                continue
            if mt and not ("html" in mt or "xml" in mt):
                continue
            if len(chapters) >= MAX_EPUB_CHAPTERS:
                capped = True
                break
            raw = _zip_read(zf, resolved, max_bytes=MAX_EPUB_CHAPTER_CHARS)
            markup = _decode_markup(raw)
            upper = markup.upper()
            if "<!ENTITY" in upper:
                continue
            if "<!DOCTYPE" in upper:
                markup = re.sub(r"<!DOCTYPE[^>]*>", "", markup, flags=re.I)
            text, hextra = _extract_html(markup)
            text = _ARCHIVE_DASH_RE.sub("-", text).strip()
            if not text:
                continue
            heading = re.sub(r"\s+", " ", str(hextra.get("title") or "")).strip()
            lines = [ln for ln in text.splitlines() if ln.strip()]
            chapter_no = len(chapters) + 1
            label_txt = heading or ("Chapter %d" % chapter_no)
            if lines and re.match(r"^#{1,3}\s+\S", lines[0].strip()):
                body = text
                first_heading = re.sub(r"^#{1,3}\s+", "", lines[0].strip())[:120]
                chapter_titles.append(first_heading or label_txt)
            else:
                body = "## " + label_txt[:120] + "\n\n" + text
                chapter_titles.append(label_txt)
            chapters.append(body)
        extra = {
            "engine": "builtin-epub",
            "chapters": len(chapters),
            "chapter_titles": chapter_titles[:80],
        }
        if title:
            extra["title"] = title
        if author:
            extra["author"] = author
        if language:
            extra["language"] = language
        if capped:
            extra["parts_truncated"] = True
        return "\n\n".join(chapters), extra


# ---------------------------------------------------------------------------
# Image OCR (local tesseract; sips handles HEIC conversion on macOS)
# ---------------------------------------------------------------------------

_IMAGE_SUFFIX = {
    "png": ".png", "jpeg": ".jpg", "gif": ".gif", "webp": ".webp",
    "bmp": ".bmp", "tiff": ".tiff", "heic": ".heic",
}


def _ocr_image(data: bytes, kind: str):
    if not _has_tool("tesseract"):
        raise IngestError(
            "ocr_unavailable",
            "Image OCR is not available on this machine (tesseract was not found).",
        )
    kind = kind or "png"
    workdir = tempfile.mkdtemp(prefix=tenant.temp_prefix("zivo_ingest_img") + "_")
    try:
        src = os.path.join(workdir, "input" + _IMAGE_SUFFIX.get(kind, ".img"))
        with open(src, "wb") as fh:
            fh.write(data)
        if kind == "heic":
            if not _has_tool("sips"):
                raise IngestError(
                    "ocr_unavailable",
                    "HEIC images need macOS sips for conversion, which is not available here. Convert the image to PNG or JPG and try again.",
                )
            png_path = os.path.join(workdir, "converted.png")
            rc, _out, _err = _run_tool(
                ["sips", "-s", "format", "png", src, "--out", png_path], 30
            )
            if rc != 0 or not os.path.exists(png_path):
                raise IngestError(
                    "ocr_failed",
                    "Could not convert that HEIC image for OCR. Convert it to PNG or JPG and try again.",
                )
            src = png_path
        text, conf, words_n, low_n = _tesseract_tsv(src, "3", 60)
        # PSM 3 can stop after one drawn line on sparse whiteboard or handwritten
        # pages. Retry with PSM 6 when that first pass looks thin, and prefer the
        # fuller reading instead of accepting a single-line preview.
        if not text.strip() or words_n <= 2 or conf is None or conf < 65:
            text2, conf2, words2, low2 = _tesseract_tsv(src, "6", 60)
            if text2.strip() and (
                not text.strip()
                or len(text2) > len(text)
                or (words2 > words_n and (conf2 or 0) >= (conf or 0) - 10)
            ):
                text, conf, words_n, low_n = text2, conf2, words2, low2
        if not text.strip():
            # Fallback for mocked/older tesseract outputs that do not emit TSV rows.
            rc, out, err = _run_tool(
                ["tesseract", src, "stdout", "-l", "eng", "--psm", "3"], 60
            )
            if rc != 0:
                raise IngestError(
                    "ocr_failed",
                    "Could not read that image with OCR. Try a clearer PNG or JPG screenshot.",
                    detail=_last_line(err)[:300] or None,
                )
            if not out.strip():
                rc2, out2, _err2 = _run_tool(
                    ["tesseract", src, "stdout", "-l", "eng", "--psm", "6"], 60
                )
                if rc2 == 0 and out2.strip():
                    out = out2
            if not out.strip():
                # Keep legacy "no text" behaviour for blank images.
                extra = {"engine": "tesseract", "ocr_used": True, "ocr_lang": "eng", "image_format": kind}
                return out, extra
            return out, {"engine": "tesseract", "ocr_used": True, "ocr_lang": "eng", "image_format": kind}
        extra = {
            "engine": "tesseract",
            "ocr_used": True,
            "ocr_lang": "eng",
            "image_format": kind,
        }
        if conf is not None:
            extra["ocr_confidence"] = conf
            extra["ocr_confidence_level"] = _confidence_level(conf)
            extra["ocr_words"] = words_n
            extra["ocr_low_confidence_words"] = low_n
        return text, extra
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def extract_text(filename, mime, data, *, max_bytes: int = MAX_UPLOAD_BYTES,
                 max_chars: int = MAX_TEXT_CHARS) -> dict:
    """Extract clean text from an uploaded file. Never raises; see module docstring."""
    filename_clean = _clean_filename(filename)
    mime_clean = _norm_mime(mime)
    meta = {
        "filename": filename_clean,
        "mime": mime_clean,
        "format": "unknown",
        "bytes": 0,
        "chars": 0,
        "extracted_chars": 0,
        "truncated": False,
        "max_chars": max_chars,
        "max_bytes": max_bytes,
    }
    try:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise IngestError("invalid_data", "File data must be raw bytes.")
        if isinstance(data, memoryview):
            data = data.tobytes()
        elif isinstance(data, bytearray):
            data = bytes(data)
        meta["bytes"] = len(data)
        if len(data) == 0:
            raise IngestError("empty_file", "That file is empty.")
        if len(data) > max_bytes:
            raise IngestError(
                "too_large",
                "That file is %s; the upload limit is %s." % (
                    _human_bytes(len(data)), _human_bytes(max_bytes)
                ),
            )
        fmt, image_kind = _detect(filename_clean, mime_clean, data)
        meta["format"] = fmt
        if fmt == "doc":
            raise IngestError(
                "legacy_doc",
                "Old .doc files are not supported. Save it as .docx or PDF and try again.",
            )
        if fmt == "unknown":
            ext = _extension(filename_clean)
            shown = "." + ext if ext else "that file type"
            raise IngestError(
                "unsupported_type",
                "Unsupported file type (%s). Zivo can read PDF, DOCX, PPTX, XLSX, EPUB, text, Markdown, CSV, JSON, HTML and images (PNG, JPG, WebP, GIF, BMP, TIFF, HEIC)." % shown,
            )

        if fmt in _TEXT_FORMATS:
            text0, encoding = _decode_text_bytes(data)
            extra = {"engine": "builtin", "encoding": encoding}
            if fmt == "json":
                raw, jextra = _extract_json(text0)
                extra.update(jextra)
            elif fmt == "html":
                raw, hextra = _extract_html(text0)
                extra.update(hextra)
            elif fmt == "csv":
                raw = text0
                extra.update(_csv_stats(text0))
                prof = _dataset_profile(text0, extra.get("delimiter", ","))
                if prof:
                    extra["profile"] = prof
            else:
                raw = text0
        elif fmt == "pdf":
            raw, extra = _extract_pdf(data, max_chars)
        elif fmt == "docx":
            raw, extra = _extract_docx(data)
        elif fmt == "pptx":
            raw, extra = _extract_pptx(data)
        elif fmt == "xlsx":
            raw, extra = _extract_xlsx(data)
        elif fmt == "epub":
            raw, extra = _extract_epub(data)
        elif fmt == "image":
            raw, extra = _ocr_image(data, image_kind or "png")
        else:  # pragma: no cover - defensive
            raise IngestError("unsupported_type", "Unsupported file type.")

        if fmt in ("csv", "json", "xlsx"):
            text = normalise_lossless(raw)
        else:
            text = normalise_text(raw)
        meta.update(extra)
        if not text:
            raise IngestError(
                "no_text",
                "No readable text was found in that file. If it is a scan or screenshot, make sure the text is clear and try again.",
            )
        extracted = len(text)
        truncated = extracted > max_chars
        if truncated:
            text = text[:max_chars].rstrip()
        meta["extracted_chars"] = extracted
        meta["chars"] = len(text)
        meta["truncated"] = truncated
        return {"ok": True, "text": text, "meta": meta, "error": None, "error_code": None}
    except IngestError as exc:
        if exc.info:
            meta.update(exc.info)
        meta["chars"] = 0
        meta["extracted_chars"] = 0
        meta["truncated"] = False
        if exc.detail:
            meta["detail"] = str(exc.detail)[:500]
        return {"ok": False, "text": "", "meta": meta, "error": exc.message, "error_code": exc.code}
    except Exception as exc:  # never let a bad upload crash the server
        meta["chars"] = 0
        meta["extracted_chars"] = 0
        meta["truncated"] = False
        meta["detail"] = (type(exc).__name__ + ": " + str(exc))[:300]
        return {
            "ok": False, "text": "", "meta": meta,
            "error": "Could not read that file.",
            "error_code": "internal_error",
        }

