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

__all__ = [
    "extract_text",
    "normalise_text",
    "normalize_text",
    "MAX_UPLOAD_BYTES",
    "MAX_TEXT_CHARS",
    "SUPPORTED_EXTENSIONS",
    "IngestError",
]

MAX_UPLOAD_BYTES = 20 * 1024 * 1024      # raw file size cap (20 MB)
MAX_TEXT_CHARS = 200_000                # extracted text cap after normalisation
MAX_PDF_PAGES = 200                     # page cap for the pypdf fallback
PDF_OCR_MAX_PAGES = 5                   # scanned-PDF OCR only reads the first pages
MIN_PDF_TEXT_CHARS = 20                 # below this a PDF is treated as image-only
SUBPROCESS_TIMEOUT = 60                 # default timeout for local tools
MAX_DOCX_XML_BYTES = 80 * 1024 * 1024   # zip-bomb guard for word/document.xml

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
                if "word/document.xml" in zf.namelist():
                    return "docx"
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


def _human_bytes(n: int) -> str:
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
    fd, path = tempfile.mkstemp(prefix="zivo_ingest_", suffix=suffix)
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


def _ocr_pdf(data: bytes, max_pages: int = PDF_OCR_MAX_PAGES):
    """Render the first pages of a scanned PDF and OCR them. (text, pages_used)."""
    if not (_has_tool("pdftoppm") and _has_tool("tesseract")):
        return "", 0
    workdir = tempfile.mkdtemp(prefix="zivo_ingest_pdf_")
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
            return "", 0
        names = sorted(
            f for f in os.listdir(workdir)
            if f.startswith("page") and f.lower().endswith(".png")
        )
        texts = []
        used = 0
        for name in names[:max_pages]:
            used += 1
            rc2, out2, _err2 = _run_tool(
                ["tesseract", os.path.join(workdir, name), "stdout", "-l", "eng", "--psm", "3"],
                40,
            )
            if rc2 == 0 and out2.strip():
                texts.append(out2.strip())
        return "\n\n".join(texts), used
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _extract_pdf(data: bytes, max_chars: int):
    """pdftotext first, pypdf fallback, then local OCR for scanned PDFs."""
    if b"%PDF-" not in data[:1024]:
        raise IngestError("parse_error", "That file does not look like a valid PDF.")
    extra = {"engine": "pdf", "pages": None, "ocr_used": False}
    raw = ""
    errors: list[str] = []
    parsed_ok = False

    # 1) poppler pdftotext: fast and good reading order
    if _has_tool("pdftotext"):
        try:
            with _temp_file(data, ".pdf") as path:
                rc, out, err = _run_tool(
                    ["pdftotext", "-enc", "UTF-8", "-q", path, "-"], 45
                )
        except Exception as exc:
            rc, out, err = 1, "", str(exc)
        if rc == 0:
            parsed_ok = True
            extra["pages"] = _pdf_pages_from_formfeeds(out)
            if out.strip():
                raw = out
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
                parts.append(page_text)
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
        ocr_text, ocr_pages = _ocr_pdf(data, PDF_OCR_MAX_PAGES)
        if ocr_text and len(ocr_text.strip()) > len(raw.strip()):
            raw = ocr_text
            extra["engine"] = "pdf-ocr"
            extra["ocr_used"] = True
            extra["ocr_pages"] = ocr_pages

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
    workdir = tempfile.mkdtemp(prefix="zivo_ingest_img_")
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
        extra = {
            "engine": "tesseract",
            "ocr_used": True,
            "ocr_lang": "eng",
            "image_format": kind,
        }
        return out, extra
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
                "Unsupported file type (%s). Zivo can read PDF, DOCX, text, Markdown, CSV, JSON, HTML and images (PNG, JPG, WebP, GIF, BMP, TIFF, HEIC)." % shown,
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
            else:
                raw = text0
        elif fmt == "pdf":
            raw, extra = _extract_pdf(data, max_chars)
        elif fmt == "docx":
            raw, extra = _extract_docx(data)
        elif fmt == "image":
            raw, extra = _ocr_image(data, image_kind or "png")
        else:  # pragma: no cover - defensive
            raise IngestError("unsupported_type", "Unsupported file type.")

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

