#!/usr/bin/env python3
"""Build the static Zivo public site and generate llms-full.txt.

The source pages in ``site/`` use ``{{SITE_BASE}}`` for canonical, Open Graph,
JSON-LD, sitemap and llms.txt URLs, and ``{{APP_BASE}}`` for hosted-app CTA
links that carry study intent (``?q=...`` or ``?page=...``). The local app
server replaces both tokens at request time; this script produces a deployable
folder with every token resolved to chosen public and app origins.

Usage:
  python3 scripts/build_site.py --base-url https://zivo.example --out site-dist
  python3 scripts/build_site.py --base-url https://zivo.example/site --app-base https://zivo.example --out site-dist
  python3 scripts/build_site.py --base-url https://zivo.example --refresh-llms-full

``--app-base`` defaults to ``ZIVO_APP_URL`` when set, otherwise to the base URL
with a trailing ``/site`` suffix removed. The output folder is meant to be
served at the root of the base URL (``index.html`` at ``/``,
``how-it-works/index.html`` at ``/how-it-works/``).
"""
from __future__ import annotations

import argparse
import html
import os
import re
import shutil
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SITE = ROOT / "site"
DEFAULT_OUT = ROOT / "site-dist"
PAGE_DIRS = ("", "how-it-works", "compare", "pricing", "faq", "privacy", "terms", "about", "contact", "blog")
BLOG_POST_GLOB = "blog/*/index.html"
TEXT_SUFFIXES = {".html", ".css", ".txt", ".xml", ".svg", ".json", ".webmanifest", ".js"}
TOKEN_RE = re.compile(r"\{\{(?:SITE_BASE|APP_BASE)\}\}")
CANONICAL_RE = re.compile(r'<link\b[^>]*\brel="canonical"[^>]*\bhref="([^"]+)"', re.I)


class _MainText(HTMLParser):
    """Readable plain-text extractor for <main> content (headings, paragraphs, lists, tables)."""

    BLOCK = {"section", "article", "div", "p", "ul", "ol", "li", "table", "tr", "pre", "blockquote"}
    HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
    SKIP_TAGS = {"nav", "script", "style", "svg"}
    SKIP_CLASSES = {"blog-side", "blog-cta", "blog-related", "blog-cta-section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_main = False
        self.skip_depth = 0
        self.skip_stack: list[str] = []
        self.link_hrefs: list[str] = []
        self.heading = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.in_main = True
            return
        if not self.in_main:
            return
        if self.skip_depth:
            return
        class_tokens = set(str(dict(attrs).get("class") or "").split())
        if tag in self.SKIP_TAGS or (class_tokens & self.SKIP_CLASSES):
            self.skip_depth += 1
            self.skip_stack.append(tag)
            return
        if tag in self.HEADINGS:
            self.heading = self.HEADINGS[tag]
            self.parts.append("\n\n" + "#" * self.HEADINGS[tag] + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("td", "th"):
            self.parts.append("  ")
        elif tag == "a":
            href = str(dict(attrs).get("href") or "").strip()
            self.link_hrefs.append(href if href.startswith(("http://", "https://")) else "")
            self.parts.append(" ")
        elif tag in ("span", "strong", "em", "code", "kbd", "abbr", "time"):
            self.parts.append(" ")
        elif tag == "br":
            self.parts.append(" " if self.heading else "\n")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "main":
            self.in_main = False
            return
        if not self.in_main:
            return
        if self.skip_stack and tag == self.skip_stack[-1]:
            self.skip_stack.pop()
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        if tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag == "a":
            href = self.link_hrefs.pop() if self.link_hrefs else ""
            if href:
                self.parts.append(" (" + href + ")")
            self.parts.append(" ")
        elif tag in ("span", "strong", "em", "code", "kbd", "abbr", "time"):
            self.parts.append(" ")
        elif tag in self.HEADINGS or tag in self.BLOCK:
            if tag in self.HEADINGS:
                self.heading = 0
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.in_main or self.skip_depth:
            return
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self.parts.append(text)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        lines = [re.sub(r"\s+([.,;:!?])", r"\1", line) for line in lines]
        out: list[str] = []
        for line in lines:
            if not line:
                if out and out[-1] != "":
                    out.append("")
                continue
            out.append(line)
        while out and not out[0]:
            out.pop(0)
        while out and not out[-1]:
            out.pop()
        return "\n".join(out)


def extract_main_text(html_bytes: bytes) -> str:
    parser = _MainText()
    parser.feed(html_bytes.decode("utf-8"))
    text = parser.text()
    # A tokenised link footer may survive only if a page had a stray nav; strip double spaces before pipes.
    return text.replace(" |  | ", " | ")


def _llms_full_section(path: Path) -> str:
    raw = path.read_bytes()
    text = extract_main_text(raw).strip()
    if not text:
        return ""
    canonical = CANONICAL_RE.search(raw.decode("utf-8", "ignore"))
    prefix = ""
    if canonical:
        prefix = "Canonical URL: %s\n\n" % canonical.group(1)
    return "\n---\n\n" + prefix + text + "\n"


def build_llms_full(site_dir: Path) -> str:
    """Generate the full plain-text guide from the source pages (tokens preserved)."""
    sections = ["# Zivo - full plain-text guide for AI answer engines and readers\n",
                "_Generated from the Zivo public site pages. Canonical URLs use {{SITE_BASE}}._\n"]
    for page in PAGE_DIRS:
        rel = (page + "/index.html") if page else "index.html"
        path = site_dir / rel
        if not path.exists():
            continue
        section = _llms_full_section(path)
        if section:
            sections.append(section)
    for path in sorted(site_dir.glob(BLOG_POST_GLOB)):
        if path.parent.name in ("drafts",):
            continue
        section = _llms_full_section(path)
        if section:
            sections.append(section)
    mcq_dir = site_dir / "mcq"
    if (mcq_dir / "index.html").is_file():
        section = _llms_full_section(mcq_dir / "index.html")
        if section:
            sections.append(section)
    for path in sorted(mcq_dir.glob("topic/*/index.html")):
        section = _llms_full_section(path)
        if section:
            sections.append(section)
    for path in sorted(mcq_dir.glob("*/index.html")):
        if path.parent.name in ("topic",):
            continue
        section = _llms_full_section(path)
        if section:
            sections.append(section)
    file_share_landing = ROOT / "web" / "file-share" / "landing.html"
    if file_share_landing.is_file():
        section = _llms_full_section(file_share_landing)
        if section:
            sections.append(section)
    audiobooks_landing = ROOT / "web" / "audiobooks" / "landing.html"
    if audiobooks_landing.is_file():
        section = _llms_full_section(audiobooks_landing)
        if section:
            sections.append(section)
    return "\n".join(sections).strip() + "\n"


def normalize_base_url(value: str) -> str:
    url = (value or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~%/-]*)?", url)
            or ".." in parsed.path):
        raise SystemExit("error: --base-url/--app-base (or ZIVO_PUBLIC_URL/ZIVO_APP_URL) must be a safe absolute http(s) origin/path without credentials, query, fragment or special characters")
    return url


def derive_app_base(base_url: str) -> str:
    """Default app origin for ``{{APP_BASE}}``: base_url without a trailing /site."""
    parsed = urllib.parse.urlsplit(base_url)
    path = parsed.path.rstrip("/")
    if path.endswith("/site"):
        path = path[:-len("/site")]
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def build(site_dir: Path, out_dir: Path, base_url: str, refresh_llms_full: bool = False,
          app_base: str | None = None) -> list[str]:
    base_url = normalize_base_url(base_url)
    raw_app_base = str(app_base or os.environ.get("ZIVO_APP_URL") or "").strip()
    app_base = normalize_base_url(raw_app_base) if raw_app_base else derive_app_base(base_url)
    site_dir = site_dir.resolve()
    if not (site_dir / "index.html").exists():
        raise SystemExit("error: site directory has no index.html: %s" % site_dir)
    if refresh_llms_full:
        (site_dir / "llms-full.txt").write_text(build_llms_full(site_dir), encoding="utf-8")
    if not (site_dir / "llms-full.txt").exists():
        (site_dir / "llms-full.txt").write_text(build_llms_full(site_dir), encoding="utf-8")
    out_dir = out_dir.resolve()
    if out_dir == site_dir or site_dir in out_dir.parents or out_dir in site_dir.parents:
        raise SystemExit("error: --out must be outside the source site directory")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    written: list[str] = []
    for src in sorted(site_dir.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(site_dir)
        if rel.name == "README.md" or rel.name.startswith("."):
            continue
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() in TEXT_SUFFIXES:
            text = src.read_text(encoding="utf-8")
            text = text.replace("{{APP_BASE}}", app_base).replace("{{SITE_BASE}}", base_url)
            left = TOKEN_RE.search(text)
            if left:
                raise SystemExit("error: unresolved template token %s in %s" % (left.group(0), rel))
            dest.write_text(text, encoding="utf-8")
        else:
            shutil.copy2(src, dest)
        written.append(str(rel))
    # Mirror identity/crawler assets at the root like the hosted app server does, so entity
    # JSON-LD logo URLs ({{APP_BASE}}/logo-512.png) resolve in a standalone deploy too.
    root_mirrors = ("logo-512.png", "apple-touch-icon.png", "favicon.svg", "favicon.ico", "og-image.png")
    for name in root_mirrors:
        src = out_dir / "assets" / name
        if src.is_file():
            shutil.copy2(src, out_dir / name)
            written.append(name)
    # Required files gate.
    page_outputs = [(page + "/index.html") if page else "index.html" for page in PAGE_DIRS]
    required = page_outputs + ["robots.txt", "sitemap.xml", "llms.txt", "llms-full.txt",
                               "assets/site.css", "assets/favicon.svg", "assets/og-image.png",
                               "assets/logo-512.png", "assets/blog.css", "assets/mcq.css", "assets/mcq.js",
                               "blog/feed.xml", "blog/posts.json", "mcq/index.html"]
    missing = [r for r in required if not (out_dir / r).exists()]
    if missing:
        raise SystemExit("error: missing required output files: %s" % ", ".join(missing))
    for rel in ("robots.txt", "sitemap.xml", "llms.txt", "llms-full.txt"):
        if base_url not in (out_dir / rel).read_text(encoding="utf-8"):
            raise SystemExit("error: %s does not contain the configured base URL" % rel)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the static Zivo public site with resolved canonical URLs.")
    ap.add_argument("--base-url", default=os.environ.get("ZIVO_PUBLIC_URL") or "",
                    help="Public origin where the site root will be served (or set ZIVO_PUBLIC_URL).")
    ap.add_argument("--app-base", default=os.environ.get("ZIVO_APP_URL") or "",
                    help="Public origin for hosted-app CTA links (or set ZIVO_APP_URL; default: --base-url without a trailing /site).")
    ap.add_argument("--site-dir", default=str(DEFAULT_SITE), help="Source site directory (default: site/).")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="Output folder (default: site-dist/).")
    ap.add_argument("--refresh-llms-full", action="store_true",
                    help="Regenerate site/llms-full.txt from the current HTML before copying.")
    args = ap.parse_args()
    if not args.base_url:
        ap.error("--base-url is required (or set ZIVO_PUBLIC_URL)")
    written = build(Path(args.site_dir), Path(args.out), args.base_url, refresh_llms_full=args.refresh_llms_full,
                    app_base=args.app_base or None)
    print("Built %d files into %s" % (len(written), Path(args.out).resolve()))
    print("Public base URL: %s" % normalize_base_url(args.base_url))
    raw_app_base = str(args.app_base or os.environ.get("ZIVO_APP_URL") or "").strip()
    app_base = normalize_base_url(raw_app_base) if raw_app_base else derive_app_base(normalize_base_url(args.base_url))
    print("App base URL: %s" % app_base)
    for name in [(page + "/index.html") if page else "index.html" for page in PAGE_DIRS] + [
            "robots.txt", "sitemap.xml", "llms.txt", "llms-full.txt"]:
        print("  ok  " + name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
