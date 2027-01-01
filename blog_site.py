#!/usr/bin/env python3
"""Static Zivo Blog renderer, schema validator and crawler-file updater.

The blog is a plain static section of the public site at ``site/blog/`` so it
works everywhere the rest of the site works: the local app server, the built
``site-dist/`` folder, and hosted ``/site/``. Content lives as structured JSON
in ``blog_content/posts/<slug>.json`` (written by ``blog_agent.py`` or by hand).
This module validates every post, renders the article pages, the blog index,
RSS feed, JSON manifest and SVG cover art, and updates the blog entries inside
``site/sitemap.xml`` and ``site/llms.txt``.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html as _html
import json
import math
import os
import random
import re
import shutil
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from learning_blocks import strip_long_dashes

ROOT = Path(__file__).resolve().parent
SITE_DIR = ROOT / "site"
CONTENT_DIR = ROOT / "blog_content"
POSTS_DIR = CONTENT_DIR / "posts"
DEFAULT_TIMEZONE = "Asia/Kolkata"
SITE_NAME = "Zivo"
BLOG_NAME = "Zivo Blog"
AUTHOR_NAME = "Zivo Learning Team"
AUTHOR_URL = "{{SITE_BASE}}/about/"
ORGANIZATION_ID = "{{APP_BASE}}/#organization"
AUTHOR_ID = "{{APP_BASE}}/#author"
WEBSITE_ID = "{{APP_BASE}}/#website"
BLOG_ID = "{{SITE_BASE}}/blog/#blog"
ORGANIZATION_LOGO = "{{APP_BASE}}/logo-512.png"
BLOG_DESCRIPTION = "Zivo Blog features plain-language study guides on active recall, spaced repetition, exam prep, AI tutors, education technology and learning with AI."
OG_IMAGE_FALLBACK = "{{SITE_BASE}}/assets/og-image.png"
ADSENSE_SNIPPET = ""
EXPLAIN_PROMPT = "Explain one topic I am studying clearly"
EXPLAIN_HREF = "{{APP_BASE}}/?q=" + urllib.parse.quote(EXPLAIN_PROMPT, safe="")
SITEMAP_START = "<!-- zivo-blog:sitemap:start -->"
SITEMAP_END = "<!-- zivo-blog:sitemap:end -->"
LLMS_START = "<!-- zivo-blog:llms:start -->"
LLMS_END = "<!-- zivo-blog:llms:end -->"

CATEGORIES: Tuple[Dict[str, str], ...] = (
    {
        "slug": "learning-science",
        "name": "Learning Science",
        "blurb": "How memory, attention and retrieval actually work, translated into study moves you can use today.",
        "cta_prompt": "Quiz me on one topic I am studying and show me what to review next",
        "accent": "#c75f38",
    },
    {
        "slug": "study-systems",
        "name": "Study Systems",
        "blurb": "Notes, flashcards, schedules and routines that survive a busy week.",
        "cta_prompt": "Turn one topic I am studying into a short study plan and quick check",
        "accent": "#d47f45",
    },
    {
        "slug": "exam-prep",
        "name": "Exam Prep",
        "blurb": "Plans and practice habits for tests, revision weeks and the night before.",
        "cta_prompt": "Quiz me on one topic I am studying and explain the answers I miss",
        "accent": "#b68834",
    },
    {
        "slug": "ai-learning",
        "name": "AI & Learning",
        "blurb": "Using AI tutors and study tools with clear eyes, honest limits and good habits.",
        "cta_prompt": "Explain one topic I am studying clearly, then quiz me on it",
        "accent": "#558fa8",
    },
    {
        "slug": "edtech",
        "name": "Education Technology",
        "blurb": "AI tutors, classroom tools, online learning and the evidence behind education technology.",
        "cta_prompt": "Explain one topic I am studying clearly, then quiz me on it",
        "accent": "#4a7a35",
    },
    {
        "slug": "zivo-guides",
        "name": "Zivo Guides",
        "blurb": "Practical ways to study with Zivo's workspace, from uploads to review reminders.",
        "cta_prompt": "Explain one topic I am studying clearly",
        "accent": "#c75f38",
    },
)
CATEGORY_BY_SLUG = {c["slug"]: c for c in CATEGORIES}
CATEGORY_ORDER = {c["slug"]: i for i, c in enumerate(CATEGORIES)}
DEFAULT_CTA = {
    "heading": "Turn this advice into a study habit.",
    "body": "Open Zivo, bring the chapter or topic you are working on, and get a clear explanation, a quick check and review reminders.",
    "button_label": "Open Zivo free",
    "prompt": "Explain one topic I am studying clearly",
}
BLOCK_TYPES = ("paragraph", "heading", "list", "callout", "table", "steps", "quote", "faq")
MIN_BODY_WORDS = 600
MAX_BODY_WORDS = 2800
MAX_TITLE_LEN = 120
MAX_EXCERPT_LEN = 240
MAX_META_TITLE_LEN = 70
MAX_META_DESC_LEN = 170
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_BANNED_LONG_DASHES = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SMART_QUOTES = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2026": "...",
    "\u00a0": " ",
}


class PostValidationError(ValueError):
    """A structured blog post or article draft failed validation."""

    def __init__(self, errors: Iterable[str]):
        self.errors = [str(e) for e in errors]
        super().__init__("; ".join(self.errors))


def clean_text(value: Any) -> str:
    """Normalise one text value: strip long dashes, smart quotes and extra whitespace."""
    text = str(value or "")
    text = strip_long_dashes(text)
    text = _BANNED_LONG_DASHES.sub("-", text)
    for bad, good in _SMART_QUOTES.items():
        text = text.replace(bad, good)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _sanitize_obj(value: Any) -> Any:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, list):
        return [_sanitize_obj(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _sanitize_obj(v) for k, v in value.items()}
    return value


def strip_long_dashes_deep(value: Any) -> Any:
    """Public helper: remove em/en dashes from every string inside a JSON-like object."""
    return _sanitize_obj(value)


def slugify(value: Any, max_len: int = 70) -> str:
    text = clean_text(value).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "post"


def parse_json_object(raw: Any) -> Dict[str, Any]:
    """Extract and parse the first JSON object from a model reply."""
    text = str(raw or "").lstrip("\ufeff").strip()
    if not text:
        raise ValueError("model reply is empty")
    candidates: List[str] = []
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        candidates.append(fenced.group(1).strip())
    candidates.append(text)
    start = text.find("{")
    if start >= 0:
        candidates.append(text[start:])
    decoder = json.JSONDecoder()
    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        brace = candidate.find("{")
        if brace >= 0:
            try:
                parsed, _ = decoder.raw_decode(candidate[brace:])
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
    raise ValueError("model reply is not valid JSON: " + text[:180])


def category_for(slug: str) -> Dict[str, str]:
    return CATEGORY_BY_SLUG.get(str(slug or ""), CATEGORY_BY_SLUG["learning-science"])


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _require_text(errors: List[str], value: Any, label: str, min_len: int, max_len: int) -> str:
    text = clean_text(value)
    if len(text) < min_len:
        errors.append("%s must be at least %d characters" % (label, min_len))
    if len(text) > max_len:
        errors.append("%s must be at most %d characters (got %d)" % (label, max_len, len(text)))
    return text


def _require_list(errors: List[str], value: Any, label: str, min_items: int, max_items: int) -> List[Any]:
    items = value if isinstance(value, list) else []
    if not isinstance(value, list):
        errors.append("%s must be a list" % label)
        return []
    if len(items) < min_items:
        errors.append("%s needs at least %d items" % (label, min_items))
    if len(items) > max_items:
        errors.append("%s allows at most %d items" % (label, max_items))
    return items[:max_items]


def _validate_http_url(url: Any) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def _normalize_datetime(value: Any, default_tz: ZoneInfo, default_hour: int = 9) -> Optional[str]:
    raw = clean_text(value)
    if not raw:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            d = _dt.date.fromisoformat(raw)
            dt = _dt.datetime(d.year, d.month, d.day, default_hour, 0, 0, tzinfo=default_tz)
        else:
            dt = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=default_tz)
        return dt.isoformat(timespec="seconds")
    except Exception:
        return None


def _iso_to_datetime(value: str) -> _dt.datetime:
    try:
        dt = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(DEFAULT_TIMEZONE))
        return dt
    except Exception:
        return _dt.datetime(2026, 1, 1, 9, 0, tzinfo=ZoneInfo(DEFAULT_TIMEZONE))


def format_date(value: str) -> str:
    dt = _iso_to_datetime(value)
    return "%d %s %d" % (dt.day, dt.strftime("%B"), dt.year)


def _date_only(value: str) -> str:
    return _iso_to_datetime(value).strftime("%Y-%m-%d")


def _rfc822(value: str) -> str:
    dt = _iso_to_datetime(value)
    days = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    offset = dt.strftime("%z") or "+0000"
    return "%s, %02d %s %04d %02d:%02d:%02d %s" % (
        days[dt.weekday()], dt.day, months[dt.month - 1], dt.year,
        dt.hour, dt.minute, dt.second, offset,
    )


def _validate_block(errors: List[str], block: Any, index: int) -> Optional[Dict[str, Any]]:
    label = "blocks[%d]" % index
    if not isinstance(block, dict):
        errors.append("%s must be an object" % label)
        return None
    btype = str(block.get("type") or "").strip()
    if btype not in BLOCK_TYPES:
        errors.append("%s.type must be one of %s" % (label, ", ".join(BLOCK_TYPES)))
        return None
    if btype == "paragraph":
        text = _require_text(errors, block.get("text"), label + ".text", 2, 4000)
        return {"type": "paragraph", "text": text}
    if btype == "heading":
        level = block.get("level", 2)
        try:
            level = int(level)
        except Exception:
            level = 2
        if level not in (2, 3):
            errors.append("%s.level must be 2 or 3" % label)
            level = 2
        text = _require_text(errors, block.get("text"), label + ".text", 2, 200)
        return {"type": "heading", "level": level, "text": text}
    if btype == "list":
        style = str(block.get("style") or "bullet").strip().lower()
        if style not in ("bullet", "number"):
            style = "bullet"
        raw_items = _require_list(errors, block.get("items"), label + ".items", 2, 16)
        items = [_require_text(errors, item, "%s.items[%d]" % (label, i), 2, 500)
                 for i, item in enumerate(raw_items)]
        return {"type": "list", "style": style, "items": items}
    if btype == "callout":
        tone = str(block.get("tone") or "note").strip().lower()
        if tone not in ("note", "tip", "warning"):
            tone = "note"
        out: Dict[str, Any] = {
            "type": "callout",
            "tone": tone,
            "body": _require_text(errors, block.get("body"), label + ".body", 10, 2000),
        }
        if clean_text(block.get("heading")):
            out["heading"] = _require_text(errors, block.get("heading"), label + ".heading", 2, 160)
        return out
    if btype == "table":
        headers = _require_list(errors, block.get("headers"), label + ".headers", 2, 6)
        headers = [_require_text(errors, h, "%s.headers[%d]" % (label, i), 1, 120)
                   for i, h in enumerate(headers)]
        raw_rows = _require_list(errors, block.get("rows"), label + ".rows", 1, 16)
        rows: List[List[str]] = []
        for r_i, row in enumerate(raw_rows):
            if not isinstance(row, list) or len(row) != len(headers):
                errors.append("%s.rows[%d] must have %d cells" % (label, r_i, len(headers)))
                continue
            rows.append([_require_text(errors, cell, "%s.rows[%d][%d]" % (label, r_i, c_i), 1, 320)
                         for c_i, cell in enumerate(row)])
        out = {"type": "table", "headers": headers, "rows": rows}
        if clean_text(block.get("caption")):
            out["caption"] = _require_text(errors, block.get("caption"), label + ".caption", 2, 200)
        return out
    if btype == "steps":
        raw_items = _require_list(errors, block.get("items"), label + ".items", 3, 10)
        items: List[Dict[str, str]] = []
        for i, item in enumerate(raw_items):
            if isinstance(item, str):
                item = {"title": "", "text": item}
            if not isinstance(item, dict):
                errors.append("%s.items[%d] must be an object" % (label, i))
                continue
            items.append({
                "title": _require_text(errors, item.get("title"), "%s.items[%d].title" % (label, i), 1, 120),
                "text": _require_text(errors, item.get("text"), "%s.items[%d].text" % (label, i), 2, 800),
            })
        out = {"type": "steps", "items": items}
        if clean_text(block.get("title")):
            out["title"] = _require_text(errors, block.get("title"), label + ".title", 2, 160)
        return out
    if btype == "quote":
        out = {"type": "quote", "quote": _require_text(errors, block.get("quote"), label + ".quote", 4, 800)}
        if clean_text(block.get("attribution")):
            out["attribution"] = _require_text(errors, block.get("attribution"), label + ".attribution", 2, 160)
        return out
    if btype == "faq":
        raw_items = _require_list(errors, block.get("items"), label + ".items", 2, 8)
        items: List[Dict[str, str]] = []
        for i, item in enumerate(raw_items):
            if not isinstance(item, dict):
                errors.append("%s.items[%d] must be an object" % (label, i))
                continue
            q = _require_text(errors, item.get("q") or item.get("question"), "%s.items[%d].q" % (label, i), 6, 240)
            a = _require_text(errors, item.get("a") or item.get("answer"), "%s.items[%d].a" % (label, i), 20, 1200)
            items.append({"q": q, "a": a})
        return {"type": "faq", "items": items}
    return None


def _validate_image_meta(errors: List[str], raw: Any, label: str) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        errors.append("%s must be an object" % label)
        return None
    filename = clean_text(raw.get("file"))
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", filename) or ".." in filename
            or not re.search(r"\.(?:jpg|jpeg|png|webp)$", filename, re.I)):
        errors.append("%s.file must be a simple jpg, png or webp filename" % label)
        return None
    out: Dict[str, Any] = {"file": filename}
    alt = _require_text(errors, raw.get("alt"), label + ".alt", 2, 240)
    out["alt"] = alt
    for key, max_len in (("caption", 240), ("credit", 160), ("license", 80), ("provider", 40)):
        val = clean_text(raw.get(key))
        if val:
            if len(val) > max_len:
                errors.append("%s.%s must be at most %d characters" % (label, key, max_len))
            else:
                out[key] = val
    source_url = clean_text(raw.get("source_url"))
    if source_url:
        if not _validate_http_url(source_url):
            errors.append("%s.source_url must be a public http(s) URL" % label)
        elif len(source_url) > 500:
            errors.append("%s.source_url is too long" % label)
        else:
            out["source_url"] = source_url
    digest = clean_text(raw.get("content_hash"))
    if digest:
        if not re.fullmatch(r"[a-f0-9]{64}", digest.lower()):
            errors.append("%s.content_hash must be a sha256 hex digest" % label)
        else:
            out["content_hash"] = digest.lower()
    for key in ("width", "height"):
        if raw.get(key) is not None:
            try:
                val_i = int(raw.get(key))
            except Exception:
                val_i = -1
            if val_i <= 0 or val_i > 20000:
                errors.append("%s.%s must be a positive integer up to 20000" % (label, key))
            else:
                out[key] = val_i
    return out


def _normalize_cta(raw: Any, category: str) -> Tuple[Dict[str, str], List[str]]:
    errors: List[str] = []
    default = dict(DEFAULT_CTA)
    default["prompt"] = category_for(category).get("cta_prompt") or default["prompt"]
    if not isinstance(raw, dict):
        return default, errors
    out = dict(default)
    if clean_text(raw.get("heading")):
        out["heading"] = _require_text(errors, raw.get("heading"), "cta.heading", 4, 140)
    if clean_text(raw.get("body")):
        out["body"] = _require_text(errors, raw.get("body"), "cta.body", 10, 400)
    if clean_text(raw.get("button_label") or raw.get("buttonLabel")):
        out["button_label"] = _require_text(errors, raw.get("button_label") or raw.get("buttonLabel"),
                                             "cta.button_label", 2, 80)
    prompt = clean_text(raw.get("prompt"))
    if prompt:
        if len(prompt) > 200:
            errors.append("cta.prompt must be at most 200 characters")
        else:
            out["prompt"] = prompt
    return out, errors


def block_text(block: Dict[str, Any]) -> str:
    btype = block.get("type")
    if btype in ("paragraph", "heading"):
        return str(block.get("text") or "")
    if btype == "list":
        return " ".join(str(x) for x in block.get("items") or [])
    if btype == "callout":
        return (str(block.get("heading") or "") + " " + str(block.get("body") or "")).strip()
    if btype == "table":
        parts = [str(x) for x in block.get("headers") or []]
        for row in block.get("rows") or []:
            parts.extend(str(x) for x in row)
        if block.get("caption"):
            parts.append(str(block["caption"]))
        return " ".join(parts)
    if btype == "steps":
        parts = [str(block.get("title") or "")]
        for item in block.get("items") or []:
            parts.append(str(item.get("title") or ""))
            parts.append(str(item.get("text") or ""))
        return " ".join(parts)
    if btype == "quote":
        return (str(block.get("quote") or "") + " " + str(block.get("attribution") or "")).strip()
    if btype == "faq":
        parts = []
        for item in block.get("items") or []:
            parts.append(str(item.get("q") or ""))
            parts.append(str(item.get("a") or ""))
        return " ".join(parts)
    return ""


def count_words(text: Any) -> int:
    words = re.findall(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*", clean_text(text))
    return len(words)


def post_word_count(post: Dict[str, Any]) -> int:
    parts = [post.get("quick_answer", ""), " ".join(post.get("key_takeaways") or [])]
    for block in post.get("blocks") or []:
        parts.append(block_text(block))
    return count_words(" ".join(parts))


def read_time_minutes(post: Dict[str, Any]) -> int:
    words = post.get("word_count") or post_word_count(post)
    return max(2, int(round(max(1, int(words)) / 220.0)))


def validate_post(data: Any, *, source_urls: Optional[Iterable[str]] = None,
                  min_words: int = MIN_BODY_WORDS, max_words: int = MAX_BODY_WORDS,
                  default_tz: Optional[ZoneInfo] = None) -> Dict[str, Any]:
    """Validate and normalise one blog post dict. Raises PostValidationError."""
    errors: List[str] = []
    if not isinstance(data, dict):
        raise PostValidationError(["post must be a JSON object"])
    data = _sanitize_obj(data)
    tz = default_tz or ZoneInfo(DEFAULT_TIMEZONE)

    title = _require_text(errors, data.get("title"), "title", 8, MAX_TITLE_LEN)
    raw_slug = clean_text(data.get("slug")) or slugify(title)
    slug = slugify(raw_slug)
    if not _SLUG_RE.fullmatch(slug) or len(slug) > 70:
        errors.append("slug must be kebab-case and at most 70 characters")
    excerpt = _require_text(errors, data.get("excerpt"), "excerpt", 30, MAX_EXCERPT_LEN)
    quick_answer = _require_text(errors, data.get("quick_answer") or data.get("quickAnswer"),
                                 "quick_answer", 40, 700)

    raw_takeaways = _require_list(errors, data.get("key_takeaways") or data.get("keyTakeaways"),
                                  "key_takeaways", 3, 6)
    takeaways = [_require_text(errors, item, "key_takeaways[%d]" % i, 6, 260)
                 for i, item in enumerate(raw_takeaways)]

    raw_category = clean_text(data.get("category") or data.get("categorySlug") or data.get("category_slug")).lower()
    if raw_category not in CATEGORY_BY_SLUG:
        errors.append("category must be one of: " + ", ".join(c["slug"] for c in CATEGORIES))
        raw_category = "learning-science"
    category = raw_category

    raw_tags = _require_list(errors, data.get("tags") or [], "tags", 1, 6)
    tags: List[str] = []
    for i, tag in enumerate(raw_tags):
        tags.append(_require_text(errors, tag, "tags[%d]" % i, 2, 40).lower())

    seo_title = _require_text(errors, data.get("seo_title") or data.get("seoTitle") or title,
                              "seo_title", 20, MAX_META_TITLE_LEN)
    seo_description = _require_text(errors, data.get("seo_description") or data.get("seoDescription") or excerpt,
                                    "seo_description", 60, MAX_META_DESC_LEN)

    published_raw = data.get("published_at") or data.get("publishedAt") or data.get("date")
    published_at = _normalize_datetime(published_raw, tz)
    if not published_at:
        errors.append("published_at must be an ISO date or datetime")
        published_at = _normalize_datetime("2026-01-01", tz) or "2026-01-01T09:00:00+05:30"
    updated_raw = data.get("updated_at") or data.get("updatedAt") or published_at
    updated_at = _normalize_datetime(updated_raw, tz)
    if not updated_at:
        errors.append("updated_at must be an ISO date or datetime")
        updated_at = published_at
    if _iso_to_datetime(updated_at) < _iso_to_datetime(published_at):
        updated_at = published_at

    raw_blocks = _require_list(errors, data.get("blocks"), "blocks", 4, 80)
    blocks: List[Dict[str, Any]] = []
    for i, raw_block in enumerate(raw_blocks):
        block = _validate_block(errors, raw_block, i)
        if block is not None:
            blocks.append(block)

    sources: List[Dict[str, str]] = []
    raw_sources = data.get("sources")
    if raw_sources is None and data.get("source_urls") is not None:
        raw_sources = []
        for u in _as_list(data.get("source_urls")):
            host = urllib.parse.urlsplit(str(u)).netloc or str(u)
            raw_sources.append({"title": host, "url": u, "publisher": host})
    if raw_sources is not None:
        if not isinstance(raw_sources, list):
            errors.append("sources must be a list")
            raw_sources = []
        if len(raw_sources) > 10:
            errors.append("sources allows at most 10 entries")
        allowed = {str(u).rstrip("/") for u in (source_urls or [])} if source_urls is not None else None
        seen = set()
        for i, item in enumerate(raw_sources[:10]):
            if not isinstance(item, dict):
                errors.append("sources[%d] must be an object" % i)
                continue
            url = clean_text(item.get("url"))
            if not _validate_http_url(url):
                errors.append("sources[%d].url must be a public http(s) URL" % i)
                continue
            key = url.rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            if allowed is not None and key not in allowed:
                errors.append("sources[%d].url is not in the approved research source list: %s" % (i, url[:120]))
                continue
            out_src: Dict[str, str] = {
                "title": _require_text(errors, item.get("title") or urllib.parse.urlsplit(url).netloc,
                                       "sources[%d].title" % i, 2, 220),
                "url": url,
            }
            publisher = clean_text(item.get("publisher") or item.get("site") or item.get("source"))
            if publisher:
                out_src["publisher"] = publisher[:120]
            sources.append(out_src)

    cta, cta_errors = _normalize_cta(data.get("cta"), category)
    errors.extend(cta_errors)

    cta_block = data.get("cta")
    # Keep compatibility with a legacy block-level CTA from older drafts.
    if isinstance(cta_block, list):
        for maybe in cta_block:
            if isinstance(maybe, dict) and maybe.get("type") in ("ctaBanner", "cta"):
                legacy = dict(cta)
                if clean_text(maybe.get("heading")):
                    legacy["heading"] = clean_text(maybe.get("heading"))[:140]
                if clean_text(maybe.get("body")):
                    legacy["body"] = clean_text(maybe.get("body"))[:400]
                if clean_text(maybe.get("buttonLabel") or maybe.get("button_label")):
                    legacy["button_label"] = clean_text(maybe.get("buttonLabel") or maybe.get("button_label"))[:80]
                if clean_text(maybe.get("prompt")):
                    legacy["prompt"] = clean_text(maybe.get("prompt"))[:200]
                cta = legacy
    blocks = [b for b in blocks if b.get("type") not in ("ctaBanner", "cta")]

    post: Dict[str, Any] = {
        "slug": slug,
        "title": title,
        "excerpt": excerpt,
        "quick_answer": quick_answer,
        "key_takeaways": takeaways,
        "category": category,
        "tags": tags,
        "seo_title": seo_title,
        "seo_description": seo_description,
        "published_at": published_at,
        "updated_at": updated_at,
        "cta": cta,
        "blocks": blocks,
        "sources": sources,
    }
    for key in ("hero_image_query", "inline_image_query"):
        val = clean_text(data.get(key))
        if val:
            if len(val) > 200:
                errors.append("%s must be at most 200 characters" % key)
            else:
                post[key] = val
    inline_caption = clean_text(data.get("inline_image_caption"))
    if inline_caption:
        if len(inline_caption) > 240:
            errors.append("inline_image_caption must be at most 240 characters")
        else:
            post["inline_image_caption"] = inline_caption
    for key in ("hero_image", "inline_image"):
        if data.get(key) is not None:
            meta = _validate_image_meta(errors, data.get(key), key)
            if meta is not None:
                post[key] = meta
    if isinstance(data.get("published"), bool):
        post["published"] = data["published"]
    else:
        post["published"] = True
    agent_meta = data.get("agent")
    if isinstance(agent_meta, dict) and agent_meta:
        safe_meta = {}
        for k in ("generated", "slot_key", "model", "researched_at", "idea", "prompt_tokens"):
            if k in agent_meta:
                val = agent_meta[k]
                safe_meta[k] = val if isinstance(val, (bool, int, float)) else clean_text(val)[:200]
        if safe_meta:
            post["agent"] = safe_meta
    if clean_text(data.get("cover_caption")):
        post["cover_caption"] = clean_text(data.get("cover_caption"))[:200]

    body_words = sum(count_words(block_text(b)) for b in blocks)
    if body_words < min_words:
        errors.append("body content must have at least %d words (got %d)" % (min_words, body_words))
    if body_words > max_words:
        errors.append("body content must be at most %d words (got %d)" % (max_words, body_words))
    post["word_count"] = post_word_count(post)
    post["read_time_min"] = read_time_minutes(post)

    if errors:
        raise PostValidationError(errors)
    return post


# ---------------------------------------------------------------------------
# HTML helpers and shared chrome
# ---------------------------------------------------------------------------

def esc(value: Any) -> str:
    return _html.escape(str(value or ""), quote=True)


def _anchor(text: str, used: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", clean_text(text).lower()).strip("-")[:60] or "section"
    candidate = base
    n = 2
    while candidate in used:
        candidate = "%s-%d" % (base, n)
        n += 1
    used.add(candidate)
    return candidate


def _attr_escape(value: Any) -> str:
    return _html.escape(str(value or ""), quote=True)


def _site_header(prefix: str, *, active: str = "blog") -> str:
    def link(path: str, label: str, key: str) -> str:
        current = ' aria-current="page"' if active == key else ""
        return '      <a href="%s%s"%s>%s</a>' % (prefix, path, current, label)

    return """<header class="site-head">
  <div class="wrap">
    <div class="brand-group">
      <a class="brand" href="%s" aria-label="Zivo home">zivo<span>.</span></a>
      <span class="brand-tag"><span class="brand-tag-full">Learn anything, out loud.</span><span class="brand-tag-short">Learn anything</span></span>
    </div>
    <nav class="site-nav" aria-label="Primary">
%s
%s
%s
%s
%s
%s
%s
      <a class="nav-cta" href="%s">Open Zivo
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8h8M8.2 4.3 11.9 8l-3.7 3.7"/></svg>
      </a>
    </nav>
  </div>
</header>""" % (
        prefix,
        link("how-it-works/", "How it works", "how-it-works"),
        link("compare/", "Compare", "compare"),
        link("blog/", "Blog", "blog"),
        link("mcq/", "MCQs", "mcq"),
        link("pricing/", "Pricing", "pricing"),
        link("faq/", "FAQ", "faq"),
        link("about/", "About", "about"),
        EXPLAIN_HREF,
    )


def _site_footer(prefix: str) -> str:
    return """<footer class="site-foot">
  <div class="wrap">
    <div class="foot-grid">
      <div>
        <a class="brand" href="%s" aria-label="Zivo home">zivo<span>.</span></a>
        <p>Learn anything, out loud. Explains clearly, checks understanding, and helps you remember.</p>
      </div>
      <div class="foot-col">
        <b>Explore</b>
        <a href="%s">Home</a>
        <a href="%show-it-works/">How it works</a>
        <a href="%scompare/">Compare</a>
        <a href="%sblog/">Blog</a>
        <a href="%smcq/">MCQ explainers</a>
        <a href="{{APP_BASE}}/file-share/">File share</a>
        <a href="{{APP_BASE}}/tools/">All tools</a>
        <a href="{{APP_BASE}}/audiobooks/">Audiobooks</a>
        <a href="%spricing/">Pricing</a>
        <a href="%sfaq/">FAQ</a>
      </div>
      <div class="foot-col">
        <b>Zivo</b>
        <a href="%sprivacy/">Privacy</a>
        <a href="%sabout/">About</a>
        <a href="%scontact/">Contact</a>
        <a href="%sterms/">Terms</a>
      </div>
      <div class="foot-col">
        <b>For builders &amp; crawlers</b>
        <a href="https://github.com/BenitoJD/zivo-tutor">Source on GitHub ↗</a>
        <a href="%sllms.txt">llms.txt</a>
        <a href="%sllms-full.txt">llms-full.txt</a>
        <a href="%ssitemap.xml">Sitemap</a>
        <a href="%sblog/feed.xml">Blog RSS</a>
      </div>
    </div>
    <div class="foot-bottom">
      <span>© 2026 Zivo · Early access at zivo.fyi · No app telemetry.</span>
      <span>Zivo can be wrong. Verify what matters.</span>
    </div>
  </div>
</footer>
<nav class="corner-orb-nav" aria-label="Ask Zivo quick link"><a class="corner-orb" href="%s" aria-label="Open Zivo"><i aria-hidden="true"></i><span>Ask Zivo</span></a></nav>""" % (
        prefix, prefix, prefix, prefix, prefix, prefix, prefix,
        prefix, prefix, prefix, prefix, prefix,
        prefix, prefix, prefix, prefix, EXPLAIN_HREF,
    )


def _head(*, title: str, description: str, canonical_path: str, og_type: str = "article",
          og_image: str = OG_IMAGE_FALLBACK, og_image_alt: str = "Zivo - learn anything, out loud.",
          og_image_width: int = 1200, og_image_height: int = 630,
          rss_href: Optional[str] = None, jsonld: Optional[Dict[str, Any]] = None,
          extra_meta: str = "", prefix: str = "../../") -> str:
    canonical = "{{SITE_BASE}}" + canonical_path
    ld = ""
    if jsonld is not None:
        raw_ld = json.dumps(jsonld, ensure_ascii=False, indent=2).replace("</", "<\\/")
        ld = '<script type="application/ld+json">\n%s\n</script>' % raw_ld
    rss = ""
    if rss_href:
        rss = '<link rel="alternate" type="application/rss+xml" title="Zivo Blog RSS" href="%s">' % rss_href
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<meta name="description" content="%s">
<meta name="robots" content="index,follow,max-image-preview:large,max-snippet:-1,max-video-preview:-1">
<meta name="application-name" content="Zivo">
<meta name="author" content="Zivo Learning Team">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f3f3f3" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111310" media="(prefers-color-scheme: dark)">
<link rel="canonical" href="%s">
<link rel="icon" href="%sassets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="%sassets/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="%sassets/apple-touch-icon.png">
<link rel="stylesheet" href="%sassets/site.css">
<link rel="stylesheet" href="%sassets/clarity.css">
<link rel="stylesheet" href="%sassets/blog.css">
%s
<meta property="og:type" content="%s">
<meta property="og:site_name" content="Zivo">
<meta property="og:title" content="%s">
<meta property="og:description" content="%s">
<meta property="og:url" content="%s">
<meta property="og:image" content="%s">
<meta property="og:image:width" content="%d">
<meta property="og:image:height" content="%d">
<meta property="og:image:alt" content="%s">
<meta property="og:locale" content="en_US">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="%s">
<meta name="twitter:description" content="%s">
<meta name="twitter:image" content="%s">
<meta name="twitter:image:alt" content="%s">
%s
%s
%s
</head>""" % (
        esc(title), esc(description), canonical,
        prefix, prefix, prefix, prefix, prefix, prefix,
        rss,
        esc(og_type), esc(title), esc(description), canonical, og_image,
        int(og_image_width), int(og_image_height), esc(og_image_alt),
        esc(title), esc(description), og_image, esc(og_image_alt),
        extra_meta, ld, ADSENSE_SNIPPET,
    )


# ---------------------------------------------------------------------------
# SVG cover art
# ---------------------------------------------------------------------------

def _wrap_title(text: str, max_chars: int) -> List[str]:
    words = str(text or "").split()
    lines: List[str] = []
    cur = ""
    for word in words:
        if len(word) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            while len(word) > max_chars:
                lines.append(word[:max_chars])
                word = word[max_chars:]
            cur = word
            continue
        trial = (cur + " " + word).strip()
        if len(trial) <= max_chars:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [str(text or "").strip()]


def render_cover_svg(post: Dict[str, Any]) -> str:
    """Deterministic 1200x630 editorial SVG cover for one post."""
    title = str(post.get("title") or "")
    category = category_for(post.get("category") or "")
    accent = category.get("accent") or "#c75f38"
    seed = int(hashlib.sha256(str(post.get("slug") or title).encode("utf-8")).hexdigest()[:10], 16)
    rng = random.Random(seed)
    font_size = 54
    lines: List[str] = []
    for candidate in (56, 50, 44, 38):
        max_chars = max(12, int(680 / (candidate * 0.53)))
        wrapped = _wrap_title(title, max_chars)
        if len(wrapped) <= 5:
            font_size, lines = candidate, wrapped
            break
    else:
        font_size = 38
        lines = _wrap_title(title, max(12, int(680 / (font_size * 0.53))))[:5]

    line_height = int(round(font_size * 1.12))
    block_h = line_height * len(lines)
    start_y = 365 - block_h // 2 + font_size
    title_spans = "".join(
        '<text x="88" y="%d" class="cv-title">%s</text>' % (start_y + i * line_height,
                                                             _html.escape(line, quote=False))
        for i, line in enumerate(lines)
    )
    cx = 930 + rng.randint(-24, 24)
    cy = 305 + rng.randint(-18, 18)
    r = 138 + rng.randint(-10, 10)
    ring2 = 206 + rng.randint(-16, 16)
    arc_start = rng.randint(-70, 10)
    dots = []
    for i in range(11):
        angle = (i / 11.0) * 2 * math.pi + rng.uniform(0, 1.5)
        dist = rng.uniform(208, 292)
        x = int(cx + dist * math.cos(angle))
        y = int(cy + dist * math.sin(angle) * 0.7)
        radius = rng.choice((2, 3, 4, 5))
        dots.append('<circle cx="%d" cy="%d" r="%d" fill="#f4f2ee" opacity="%s"/>' % (
            x, y, radius, rng.choice(("0.16", "0.24", "0.32", "0.42"))))
    kicker = (category.get("name") or "Learning").upper()
    escaped_title = _html.escape(title, quote=True)
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630" width="1200" height="630" role="img" aria-label="{aria}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#10141b"/>
      <stop offset="1" stop-color="#1b2029"/>
    </linearGradient>
    <radialGradient id="orb" cx="0.34" cy="0.28" r="0.78">
      <stop offset="0" stop-color="#fff4ec"/>
      <stop offset="0.28" stop-color="#ffb38f"/>
      <stop offset="0.72" stop-color="{accent}"/>
      <stop offset="1" stop-color="#b53518"/>
    </radialGradient>
    <linearGradient id="linefade" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#f4f2ee" stop-opacity="0.28"/>
      <stop offset="1" stop-color="#f4f2ee" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <g opacity="0.5">
    <path d="M0 0 L1200 0 L1200 630 L0 630 Z" fill="none" stroke="#2b313c" stroke-width="1"/>
    <path d="M88 0 V630" stroke="#2b313c" stroke-width="1"/>
    <path d="M0 88 H1200" stroke="#2b313c" stroke-width="1"/>
  </g>
  <g opacity="0.55">
    <circle cx="{cx}" cy="{cy}" r="{ring2}" fill="none" stroke="url(#linefade)" stroke-width="1.5"/>
    <circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#orb)"/>
    <ellipse cx="{cx}" cy="{cy}" rx="{ring2}" ry="54" fill="none" stroke="{accent}" stroke-width="1.4" opacity="0.7" transform="rotate({rot} {cx} {cy})"/>
    <ellipse cx="{cx}" cy="{cy}" rx="{ring2}" ry="110" fill="none" stroke="#f4f2ee" stroke-width="1" opacity="0.16" transform="rotate({rot2} {cx} {cy})"/>
    {dots}
  </g>
  <text x="88" y="148" class="cv-kicker">{kicker}</text>
  <circle cx="72" cy="141" r="4" fill="{accent}"/>
  <g>
    {title_spans}
  </g>
  <path d="M88 555 H1112" stroke="#2f3742" stroke-width="1"/>
  <text x="88" y="592" class="cv-foot">zivo.fyi/blog</text>
  <text x="1112" y="592" class="cv-foot" text-anchor="end">Learn anything, out loud.</text>
  <style>
    .cv-kicker {{ font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 17px; font-weight: 600; letter-spacing: 3px; fill: #c9cfd8; }}
    .cv-title {{ font-family: Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; font-size: {font_size}px; font-weight: 600; letter-spacing: -1.4px; fill: #f4f2ee; }}
    .cv-foot {{ font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 15px; fill: #9ea7b4; letter-spacing: 0.6px; }}
  </style>
</svg>
""".format(
        aria=escaped_title,
        accent=accent,
        cx=cx,
        cy=cy,
        r=r,
        ring2=ring2,
        rot=arc_start,
        rot2=arc_start + 38,
        dots="".join(dots),
        kicker=_html.escape(kicker, quote=False),
        title_spans=title_spans,
        font_size=font_size,
    )
    return svg


# ---------------------------------------------------------------------------
# Block rendering
# ---------------------------------------------------------------------------

def render_blocks(blocks: List[Dict[str, Any]]) -> Tuple[str, List[Tuple[str, str]]]:
    """Return (html, [(anchor, heading_text), ...]) for all article blocks."""
    used: set = set()
    toc: List[Tuple[str, str]] = []
    parts: List[str] = []
    for index, block in enumerate(blocks):
        btype = block.get("type")
        if btype == "heading":
            level = int(block.get("level") or 2)
            text = block.get("text") or ""
            # A heading directly before a faq block becomes that FAQ section's
            # heading, so the page never renders the same question heading twice.
            next_block = blocks[index + 1] if index + 1 < len(blocks) else None
            if level == 2 and isinstance(next_block, dict) and next_block.get("type") == "faq":
                continue
            anchor = _anchor(text, used)
            if level == 2:
                toc.append((anchor, text))
            parts.append('<h%d id="%s">%s</h%d>' % (level, esc(anchor), esc(text), level))
        elif btype == "paragraph":
            parts.append("<p>%s</p>" % esc(block.get("text")))
        elif btype == "list":
            tag = "ol" if block.get("style") == "number" else "ul"
            cls = "blog-list blog-list-number" if tag == "ol" else "blog-list"
            items = "".join("<li>%s</li>" % esc(item) for item in block.get("items") or [])
            parts.append('<%s class="%s">%s</%s>' % (tag, cls, items, tag))
        elif btype == "callout":
            tone = block.get("tone") or "note"
            title = block.get("heading")
            title_html = '<p class="blog-callout-title">%s</p>' % esc(title) if title else ""
            parts.append('<aside class="blog-callout blog-callout-%s" role="note">%s<p>%s</p></aside>' % (
                esc(tone), title_html, esc(block.get("body"))))
        elif btype == "table":
            caption = block.get("caption")
            cap = "<caption>%s</caption>" % esc(caption) if caption else ""
            head = "".join("<th scope=\"col\">%s</th>" % esc(h) for h in block.get("headers") or [])
            rows = []
            for row in block.get("rows") or []:
                cells = "".join("<td>%s</td>" % esc(c) for c in row)
                rows.append("<tr>%s</tr>" % cells)
            parts.append('<div class="table-wrap" tabindex="0"><table class="blog-table">%s<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (
                cap, head, "".join(rows)))
        elif btype == "steps":
            title = block.get("title")
            title_html = '<h3 class="blog-steps-title">%s</h3>' % esc(title) if title else ""
            items = []
            for i, item in enumerate(block.get("items") or [], 1):
                items.append(
                    '<li><span class="blog-step-num" aria-hidden="true">%02d</span><div><b>%s</b><p>%s</p></div></li>' % (
                        i, esc(item.get("title")), esc(item.get("text"))))
            parts.append('<div class="blog-steps-wrap">%s<ol class="blog-steps">%s</ol></div>' % (title_html, "".join(items)))
        elif btype == "quote":
            attribution = block.get("attribution")
            caption = "<figcaption>%s</figcaption>" % esc(attribution) if attribution else ""
            parts.append('<figure class="blog-quote"><blockquote><p>%s</p></blockquote>%s</figure>' % (
                esc(block.get("quote")), caption))
        elif btype == "faq":
            heading_text = "Frequently asked questions"
            if index > 0:
                previous = blocks[index - 1]
                if (isinstance(previous, dict) and previous.get("type") == "heading"
                        and int(previous.get("level") or 2) == 2 and clean_text(previous.get("text"))):
                    heading_text = clean_text(previous.get("text"))
            anchor = _anchor(heading_text, used)
            toc.append((anchor, heading_text))
            items = "".join(
                '<article class="faq-item"><h3>%s</h3><p>%s</p></article>' % (esc(item.get("q")), esc(item.get("a")))
                for item in block.get("items") or [])
            parts.append('<section class="blog-faq" aria-labelledby="%s"><h2 id="%s">%s</h2><div class="faq-grid">%s</div></section>' % (
                esc(anchor), esc(anchor), esc(heading_text), items))
    return "\n".join(parts), toc


def _category_path(category_slug: str) -> str:
    return "/blog/category/%s/" % category_slug


def _truncate_text(text: Any, max_len: int = 160) -> str:
    value = re.sub(r"\s+", " ", clean_text(text)).strip()
    if len(value) <= max_len:
        return value
    return value[:max_len - 3].rstrip(" ,.") + "..."


def _application_node() -> Dict[str, Any]:
    """Shared WebApplication/SoftwareApplication entity, identical to the app head and public pages."""
    return {
        "@type": ["WebApplication", "SoftwareApplication"],
        "@id": "{{APP_BASE}}/#app",
        "name": "Zivo",
        "alternateName": "Zivo Tutor",
        "url": "{{APP_BASE}}/",
        "description": "Zivo is a calm tutor you can type to or talk with at zivo.fyi. Sign in with Google, bring your own notes and PDFs, get clear explanations, practise with quick checks, flashcards and notes, and come back to review what you learned.",
        "applicationCategory": "EducationalApplication",
        "applicationSubCategory": "Study help",
        "operatingSystem": "Modern web browser",
        "browserRequirements": "Requires a modern web browser such as Google Chrome",
        "inLanguage": "en",
        "isAccessibleForFree": True,
        "offers": {
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "USD",
            "availability": "https://schema.org/InStock",
            "description": "Free early access at zivo.fyi with daily per-account fair-use quotas; no card required.",
        },
        "audience": {"@type": "EducationalAudience", "educationalRole": "student"},
        "sameAs": ["https://github.com/BenitoJD/zivo-tutor"],
        "featureList": [
            "Voice-first live transcription and spoken replies with on-device speech recognition and speech synthesis",
            "Upload notes, PDFs, slides and photos to study from your own material",
            "Documents-first explanations grounded in uploaded PDFs, notes and images",
            "Quick checks, flashcards, code review exercises and eight study-block formats",
            "Diagrams redrawn by a Pi illustrator pass",
            "A study library and Learning Ledger with a spaced review queue and mastery map",
            "Friendly review reminders and simple progress reports",
            "Google sign-in with a private PostgreSQL workspace per account",
        ],
        "author": {"@id": ORGANIZATION_ID},
        "publisher": {"@id": ORGANIZATION_ID},
    }


def _organization_nodes() -> List[Dict[str, Any]]:
    """Site-wide Organization, Person, WebSite and WebApplication entities on every blog page graph."""
    return [
        {
            "@type": "Organization",
            "@id": ORGANIZATION_ID,
            "name": SITE_NAME,
            "alternateName": "Zivo Tutor",
            "url": "{{APP_BASE}}/",
            "description": "Zivo is a voice-first, documents-first AI tutor hosted at zivo.fyi.",
            "logo": {
                "@type": "ImageObject",
                "url": ORGANIZATION_LOGO,
                "width": 512,
                "height": 512,
            },
            "sameAs": ["https://github.com/BenitoJD/zivo-tutor"],
            "contactPoint": {
                "@type": "ContactPoint",
                "contactType": "customer support",
                "url": "https://github.com/BenitoJD/zivo-tutor/issues",
                "availableLanguage": ["en"],
            },
            "founder": {
                "@type": "Person",
                "@id": AUTHOR_ID,
                "name": "BenitoJD",
                "url": "https://github.com/BenitoJD",
            },
        },
        {
            "@type": "Person",
            "@id": AUTHOR_ID,
            "name": "BenitoJD",
            "url": "https://github.com/BenitoJD",
        },
        {
            "@type": "WebSite",
            "@id": WEBSITE_ID,
            "url": "{{APP_BASE}}/",
            "name": SITE_NAME,
            "alternateName": "Zivo Tutor",
            "description": "A calm tutor you can type to or talk with at zivo.fyi.",
            "inLanguage": "en",
            "publisher": {"@id": ORGANIZATION_ID},
        },
        _application_node(),
    ]


def _blog_node() -> Dict[str, Any]:
    return {
        "@type": "Blog",
        "@id": BLOG_ID,
        "url": "{{SITE_BASE}}/blog/",
        "name": BLOG_NAME,
        "description": BLOG_DESCRIPTION,
        "publisher": {"@id": ORGANIZATION_ID},
        "isPartOf": {"@id": WEBSITE_ID},
        "inLanguage": "en",
    }


def _author_node() -> Dict[str, Any]:
    return {
        "@type": "Organization",
        "name": AUTHOR_NAME,
        "url": AUTHOR_URL,
        "parentOrganization": {"@id": ORGANIZATION_ID},
    }


def _jsonld_post(post: Dict[str, Any], url_path: str) -> Dict[str, Any]:
    canonical = "{{SITE_BASE}}" + url_path
    hero = post.get("hero_image") if isinstance(post.get("hero_image"), dict) else None
    cover_file = hero["file"] if hero and hero.get("file") else "cover.svg"
    cover_url = "{{SITE_BASE}}" + url_path + cover_file
    cover_width = int(hero.get("width") or 1200) if hero else 1200
    cover_height = int(hero.get("height") or 630) if hero else 630
    cover_caption = _truncate_text(
        (hero.get("alt") if hero else None) or post.get("cover_caption") or post["title"], 200)
    category = category_for(post["category"])
    category_path = _category_path(post["category"])
    category_url = "{{SITE_BASE}}" + category_path
    date_published = _iso_to_datetime(post["published_at"]).isoformat()
    date_modified = _iso_to_datetime(post["updated_at"]).isoformat()
    published_dt = _iso_to_datetime(post["published_at"])
    article_id = canonical + "#article"
    webpage_id = canonical + "#webpage"
    breadcrumb_id = canonical + "#breadcrumb"

    topic_names: List[str] = []
    for raw in [category["name"]] + list(post.get("tags") or []):
        name = clean_text(raw)
        if name and name.lower() not in {t.lower() for t in topic_names}:
            topic_names.append(name)
    topics = [{"@type": "Thing", "name": name} for name in topic_names]

    posting: Dict[str, Any] = {
        "@type": "BlogPosting",
        "@id": article_id,
        "url": canonical,
        "headline": post["title"],
        "description": post["excerpt"],
        "abstract": post["quick_answer"],
        "image": {
            "@type": "ImageObject",
            "url": cover_url,
            "width": cover_width,
            "height": cover_height,
            "caption": cover_caption,
        },
        "datePublished": date_published,
        "dateModified": date_modified,
        "author": _author_node(),
        "publisher": {"@id": ORGANIZATION_ID},
        "copyrightHolder": {"@id": ORGANIZATION_ID},
        "copyrightYear": published_dt.year,
        "isAccessibleForFree": True,
        "mainEntityOfPage": {"@id": webpage_id},
        "isPartOf": {"@id": BLOG_ID},
        "articleSection": category["name"],
        "keywords": ", ".join(post.get("tags") or []),
        "about": topics,
        "wordCount": int(post.get("word_count") or post_word_count(post)),
        "timeRequired": "PT%dM" % int(post.get("read_time_min") or read_time_minutes(post)),
        "inLanguage": "en",
        "speakable": {
            "@type": "SpeakableSpecification",
            "cssSelector": ["h1", ".blog-answer p", ".blog-takeaways li"],
        },
    }
    if post["seo_title"] and post["seo_title"] != post["title"]:
        posting["alternativeHeadline"] = post["seo_title"]

    nodes: List[Dict[str, Any]] = _organization_nodes() + [
        _blog_node(),
        {
            "@type": "WebPage",
            "@id": webpage_id,
            "url": canonical,
            "name": post["seo_title"],
            "description": post["seo_description"],
            "isPartOf": {"@id": WEBSITE_ID},
            "about": {"@id": "{{APP_BASE}}/#app"},
            "mainEntity": {"@id": article_id},
            "inLanguage": "en",
            "datePublished": date_published,
            "dateModified": date_modified,
            "breadcrumb": {"@id": breadcrumb_id},
            "primaryImageOfPage": {
                "@type": "ImageObject",
                "url": cover_url,
                "width": cover_width,
                "height": cover_height,
                "caption": cover_caption,
            },
        },
        {
            "@type": "BreadcrumbList",
            "@id": breadcrumb_id,
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Zivo", "item": "{{SITE_BASE}}/"},
                {"@type": "ListItem", "position": 2, "name": "Blog", "item": "{{SITE_BASE}}/blog/"},
                {"@type": "ListItem", "position": 3, "name": category["name"], "item": category_url},
                {"@type": "ListItem", "position": 4, "name": post["title"], "item": canonical},
            ],
        },
        posting,
    ]
    sources = post.get("sources") or []
    if sources:
        cites = []
        for src in sources:
            cite: Dict[str, Any] = {
                "@type": "CreativeWork",
                "name": src.get("title") or src.get("url"),
                "url": src.get("url"),
            }
            if src.get("publisher"):
                cite["publisher"] = {"@type": "Organization", "name": src["publisher"]}
            cites.append(cite)
        posting["citation"] = cites
    faq_items: List[Dict[str, str]] = []
    for block in post.get("blocks") or []:
        if block.get("type") == "faq":
            faq_items.extend(block.get("items") or [])
    if faq_items:
        nodes.append({
            "@type": "FAQPage",
            "@id": canonical + "#faq",
            "mainEntityOfPage": {"@id": webpage_id},
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": item["q"],
                    "acceptedAnswer": {"@type": "Answer", "text": item["a"]},
                }
                for item in faq_items
            ],
        })
    for block in post.get("blocks") or []:
        if block.get("type") != "steps":
            continue
        raw_steps = [s for s in block.get("items") or [] if isinstance(s, dict)]
        if len(raw_steps) < 2:
            continue
        howto_steps = []
        for pos, item in enumerate(raw_steps, 1):
            step_text = clean_text(item.get("text"))
            if not step_text:
                continue
            howto_steps.append({
                "@type": "HowToStep",
                "position": len(howto_steps) + 1,
                "name": clean_text(item.get("title")) or "Step %d" % (len(howto_steps) + 1),
                "text": step_text,
            })
        if len(howto_steps) >= 2:
            nodes.append({
                "@type": "HowTo",
                "@id": canonical + "#howto",
                "name": clean_text(block.get("title")) or post["title"],
                "description": post["excerpt"],
                "url": canonical,
                "mainEntityOfPage": {"@id": webpage_id},
                "step": howto_steps,
            })
            break
    return {"@context": "https://schema.org", "@graph": nodes}


def _cta_href(cta: Dict[str, str]) -> str:
    prompt = str(cta.get("prompt") or DEFAULT_CTA["prompt"]).strip()
    return "{{APP_BASE}}/?q=" + urllib.parse.quote(prompt, safe="")


def _render_cta_band(post: Dict[str, Any], heading_tag: str = "h2") -> str:
    cta = post.get("cta") or DEFAULT_CTA
    return """<div class="cta-band blog-cta-band">
        <div>
          <p class="kicker">Try it in Zivo</p>
          <%s>%s</%s>
          <p>%s</p>
        </div>
        <div class="cta-actions">
          <a class="btn btn-primary" href="%s">%s</a>
          <a class="btn btn-light" href="{{APP_BASE}}/?q=Quiz%%20me%%20on%%20one%%20topic%%20I%%20am%%20studying">Quiz me instead</a>
        </div>
        <p class="blog-cta-site">Open Zivo free at <a href="https://zivo.fyi" rel="noopener">zivo.fyi</a>. Google sign-in, daily quotas and no subscription during early access. Zivo is a study aid and can be wrong; verify what matters.</p>
      </div>""" % (
        heading_tag, esc(cta.get("heading")), heading_tag, esc(cta.get("body")),
        _cta_href(cta), esc(cta.get("button_label") or "Open Zivo free"),
    )


def _card_html(post: Dict[str, Any], *, featured: bool = False, prefix: str = "") -> str:
    category = category_for(post.get("category") or "")
    href = "%s%s/" % (prefix, post["slug"])
    hero = post.get("hero_image") if isinstance(post.get("hero_image"), dict) else None
    cover = "%s%s/%s" % (prefix, post["slug"], hero["file"] if hero and hero.get("file") else "cover.svg")
    cls = "blog-card blog-card-featured" if featured else "blog-card"
    return """<article class="%s" data-category="%s">
          <a class="blog-card-link" href="%s">
            <span class="blog-card-cover"><img src="%s" alt="" width="1200" height="630" loading="lazy" decoding="async"></span>
            <span class="blog-card-body">
              <span class="blog-card-meta"><span class="blog-chip">%s</span><span><time datetime="%s">%s</time> · %d min read</span></span>
              <h3>%s</h3>
              <p>%s</p>
              <span class="blog-card-more">Read article <span aria-hidden="true">↗</span></span>
            </span>
          </a>
        </article>""" % (
        cls, esc(post["category"]), href, cover, esc(category["name"]),
        esc(_date_only(post["published_at"])), esc(format_date(post["published_at"])),
        int(post.get("read_time_min") or read_time_minutes(post)), esc(post["title"]), esc(post["excerpt"]),
    )


def _render_inline_figure(image: Dict[str, Any]) -> str:
    width = int(image.get("width") or 0)
    height = int(image.get("height") or 0)
    dims = ' width="%d" height="%d"' % (width, height) if width and height else ""
    caption = clean_text(image.get("caption"))
    cap = "<figcaption>%s</figcaption>" % esc(caption) if caption else ""
    return """<figure class="blog-figure">
            <img src="%s" alt="%s"%s loading="lazy" decoding="async">
            %s
          </figure>""" % (esc(image.get("file")), esc(image.get("alt") or ""), dims, cap)


def render_post_page(post: Dict[str, Any], all_posts: List[Dict[str, Any]]) -> Tuple[str, List[Tuple[str, str]]]:
    url_path = "/blog/%s/" % post["slug"]
    canonical = "{{SITE_BASE}}" + url_path
    hero = post.get("hero_image") if isinstance(post.get("hero_image"), dict) else None
    inline = post.get("inline_image") if isinstance(post.get("inline_image"), dict) else None
    cover_file = hero["file"] if hero and hero.get("file") else "cover.svg"
    cover_url = "{{SITE_BASE}}" + url_path + cover_file
    category = category_for(post["category"])
    blocks_html, toc = render_blocks(post.get("blocks") or [])
    if inline and inline.get("file"):
        inline_html = _render_inline_figure(inline)
        h2_positions = [m.start() for m in re.finditer(r"<h2\b", blocks_html)]
        insert_at = h2_positions[1] if len(h2_positions) >= 2 else len(blocks_html)
        blocks_html = blocks_html[:insert_at] + inline_html + blocks_html[insert_at:]
    takeaway_items = "".join("<li>%s</li>" % esc(t) for t in post.get("key_takeaways") or [])
    toc_html = "".join(
        '<li><a href="#%s">%s</a></li>' % (esc(anchor), esc(label)) for anchor, label in toc
    ) or "<li>Overview</li>"
    sources = post.get("sources") or []
    sources_html = ""
    if sources:
        src_items = []
        for src in sources:
            publisher = ' <span class="blog-source-site">%s</span>' % esc(src["publisher"]) if src.get("publisher") else ""
            src_items.append('<li><a href="%s" rel="noopener" target="_blank">%s</a>%s</li>' % (
                esc(src["url"]), esc(src["title"]), publisher))
        sources_html = """<section class="blog-sources" aria-labelledby="blog-sources-title">
          <h2 id="blog-sources-title">Sources and further reading</h2>
          <ol>%s</ol>
        </section>""" % "".join(src_items)
    post_tags = {t.lower() for t in post.get("tags") or []}
    related = [p for p in all_posts if p["slug"] != post["slug"]]
    related.sort(key=lambda p: (
        -len(post_tags & {t.lower() for t in p.get("tags") or []}),
        0 if p.get("category") == post.get("category") else 1,
        -_iso_to_datetime(p["updated_at"]).timestamp(),
    ))
    related = related[:3]
    related_html = ""
    if related:
        related_html = """<section class="blog-related" aria-labelledby="blog-related-title">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">Keep learning</p>
        <h2 id="blog-related-title">Related guides</h2>
      </div>
      <div class="blog-grid blog-grid-3">
        %s
      </div>
    </div>
  </section>""" % "\n        ".join(_card_html(p, prefix="../") for p in related)
    article_meta = (
        '<meta property="article:published_time" content="%s">\n'
        '<meta property="article:modified_time" content="%s">\n'
        '<meta property="article:author" content="%s">\n'
        '<meta property="article:section" content="%s">\n%s'
    ) % (
        esc(_iso_to_datetime(post["published_at"]).isoformat()),
        esc(_iso_to_datetime(post["updated_at"]).isoformat()),
        esc(AUTHOR_URL),
        esc(category["name"]),
        "".join('<meta property="article:tag" content="%s">\n' % esc(t) for t in post.get("tags") or []),
    )
    jsonld = _jsonld_post(post, url_path)
    head = _head(
        title=post["seo_title"], description=post["seo_description"], canonical_path=url_path,
        og_type="article", og_image=cover_url,
        og_image_alt=(hero.get("alt") if hero else "Cover illustration for %s" % post["title"]) or post["title"],
        og_image_width=int(hero.get("width") or 1200) if hero else 1200,
        og_image_height=int(hero.get("height") or 630) if hero else 630,
        rss_href="../feed.xml", jsonld=jsonld, extra_meta=article_meta, prefix="../../",
    )
    header = _site_header("../../", active="blog")
    footer = _site_footer("../../")
    category_href = "../category/%s/" % post["category"]
    category_name = esc(category["name"])
    published_date = format_date(post["published_at"])
    updated_date = format_date(post["updated_at"])
    cite_html = (
        '<p class="blog-cite"><b>Cite this guide:</b> %s, <a href="%s">%s</a> '
        '(Zivo Blog, updated <time datetime="%s">%s</time>).</p>'
    ) % (
        esc(AUTHOR_NAME), canonical, esc(post["title"]),
        esc(_date_only(post["updated_at"])), esc(updated_date),
    )
    if post.get("agent", {}).get("generated"):
        editorial_html = ('Drafted with the Zivo content agent using public research sources, then checked and edited '
                          'by the <a href="../../about/">Zivo Learning Team</a>.')
    else:
        editorial_html = 'Written and edited by the <a href="../../about/">Zivo Learning Team</a>.'
    html_doc = """%s
<body>
<a class="skip" href="#main">Skip to content</a>
%s

<main id="main">
  <section class="page-hero blog-post-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../../">Home</a><span>/</span><a href="../">Blog</a><span>/</span><a href="%s">%s</a><span>/</span><span aria-current="page">%s</span></nav>
      <p class="kicker">%s</p>
      <h1>%s</h1>
      <p class="lead">%s</p>
      <p class="blog-meta"><a class="blog-chip" href="%s">%s</a> <span>By <a href="../../about/">%s</a></span> <span aria-hidden="true">·</span> <span>Published <time datetime="%s">%s</time></span> <span aria-hidden="true">·</span> <span>Updated <time datetime="%s">%s</time></span> <span aria-hidden="true">·</span> <span>%d min read</span></p>
    </div>
  </section>

  <section class="blog-cover-section">
    <div class="wrap">
      <figure class="blog-cover%s">
        <img src="%s" alt="%s"%s decoding="async" fetchpriority="high">
        <figcaption>%s</figcaption>
      </figure>
    </div>
  </section>

  <section class="blog-main">
    <div class="wrap blog-layout">
      <article class="blog-article">
        <div class="answer blog-answer">
          <p class="answer-label">The short answer</p>
          <p>%s</p>
        </div>
        <section class="blog-takeaways" aria-label="Key takeaways">
          <h2>Key takeaways</h2>
          <ul>%s</ul>
        </section>
        <div class="blog-prose">
%s
        </div>
        %s
        %s
        <section class="blog-cta" aria-label="Try this in Zivo">
      %s
        </section>
      </article>
      <aside class="blog-side" aria-label="Article sidebar">
        <nav class="card blog-toc" aria-label="On this page">
          <b>On this page</b>
          <ol>%s</ol>
        </nav>
        <div class="card blog-side-card">
          <b>Study this with Zivo</b>
          <p>Bring your notes, get a clear explanation, a quick check and review reminders.</p>
          <a class="btn btn-primary" href="%s">%s</a>
        </div>
        <div class="card blog-side-card blog-side-note">
          <b>Editorial note</b>
          <p>%s Learning advice here is general study guidance, not medical or exam-outcome advice.</p>
        </div>
      </aside>
    </div>
  </section>

  %s
</main>

%s
</body>
</html>
""" % (
        head, header,
        category_href, category_name, esc(post["title"]), category_name, esc(post["title"]), esc(post["excerpt"]),
        category_href, category_name, esc(AUTHOR_NAME),
        esc(_date_only(post["published_at"])), esc(published_date),
        esc(_date_only(post["updated_at"])), esc(updated_date),
        int(post.get("read_time_min") or read_time_minutes(post)),
        " blog-cover-photo" if (hero and hero.get("file")) else "",
        esc(cover_file),
        esc((hero.get("alt") if hero else "Cover illustration for %s" % post["title"]) or post["title"]),
        (' width="%d" height="%d"' % (int(hero.get("width") or 1200), int(hero.get("height") or 630))) if hero else ' width="1200" height="630"',
        esc((hero.get("caption") if hero else post.get("cover_caption")) or post.get("cover_caption") or "Zivo Blog guide."),
        esc(post["quick_answer"]), takeaway_items, blocks_html, sources_html, cite_html,
        _render_cta_band(post), toc_html,
        _cta_href(post.get("cta") or DEFAULT_CTA), esc((post.get("cta") or DEFAULT_CTA).get("button_label") or "Open Zivo free"),
        editorial_html, related_html, footer,
    )
    return html_doc, toc


def _present_categories(posts: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    return [cat for cat in CATEGORIES if any(p["category"] == cat["slug"] for p in posts)]


def _guide_noun(count: int) -> str:
    return "guide" if int(count) == 1 else "guides"


def _category_display_name(category: Dict[str, str]) -> str:
    name = str(category.get("name") or "").strip()
    if name.lower().endswith("guides"):
        return name
    return name + " Guides"


def _category_meta_description(category: Dict[str, str], count: int) -> str:
    return _truncate_text(
        "%s Explore %d practical %s in %s on Zivo Blog."
        % (category["blurb"], count, _guide_noun(count), category["name"]), 170)


def render_blog_index(posts: List[Dict[str, Any]]) -> str:
    canonical_path = "/blog/"
    posts = sort_posts(posts)
    featured = posts[0] if posts else None
    category_sections: List[str] = []
    present_categories = _present_categories(posts)
    for cat in present_categories:
        cat_posts = [p for p in posts if p["category"] == cat["slug"]]
        if not cat_posts:
            continue
        cards = "\n        ".join(_card_html(p) for p in cat_posts)
        category_sections.append("""  <section class="blog-category-section" id="%s" aria-labelledby="%s-title">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">%s</p>
        <h2 id="%s-title">%s</h2>
        <p>%s <a class="blog-cat-all" href="category/%s/">All %s guides</a></p>
      </div>
      <div class="blog-grid blog-grid-3">
        %s
      </div>
    </div>
  </section>""" % (
            esc(cat["slug"]), esc(cat["slug"]), esc(cat["name"]), esc(cat["slug"]),
            esc(cat["name"]), esc(cat["blurb"]), esc(cat["slug"]), esc(cat["name"]), cards,
        ))
    category_nav = "".join(
        '<a href="#%s">%s</a>' % (esc(cat["slug"]), esc(cat["name"])) for cat in present_categories
    )
    featured_html = ""
    if featured is not None:
        featured_html = """<section class="blog-featured" aria-labelledby="featured-title">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">Latest guide</p>
        <h2 id="featured-title">Start here</h2>
      </div>
      <div class="blog-featured-wrap">
        %s
      </div>
    </div>
  </section>""" % _card_html(featured, featured=True)
    meta_desc = ("Practical Zivo Blog guides on active recall, spaced repetition, exam prep, AI tutors and education technology. %d evidence-based study guides with clear steps." % len(posts))
    meta_desc = _truncate_text(meta_desc, 170)
    item_list = [
        {
            "@type": "ListItem",
            "position": i,
            "url": "{{SITE_BASE}}/blog/%s/" % p["slug"],
            "name": p["title"],
        }
        for i, p in enumerate(posts[:100], 1)
    ]
    category_item_list = [
        {
            "@type": "ListItem",
            "position": i,
            "name": cat["name"],
            "url": "{{SITE_BASE}}/blog/category/%s/" % cat["slug"],
        }
        for i, cat in enumerate(present_categories, 1)
    ]
    latest_updated = _iso_to_datetime(posts[0]["updated_at"]).isoformat() if posts else _iso_to_datetime("2026-12-26T09:00:00+05:30").isoformat()
    blog_node = dict(_blog_node())
    blog_node.update({
        "description": meta_desc,
        "dateModified": latest_updated,
        "hasPart": [
            {"@id": "{{SITE_BASE}}/blog/#articles"},
            {"@id": "{{SITE_BASE}}/blog/#categories"},
        ],
    })
    jsonld = {
        "@context": "https://schema.org",
        "@graph": _organization_nodes() + [
            blog_node,
            {
                "@type": "WebPage",
                "@id": "{{SITE_BASE}}/blog/#webpage",
                "url": "{{SITE_BASE}}/blog/",
                "name": "Zivo Blog - study smarter, learn faster, remember more",
                "description": meta_desc,
                "isPartOf": {"@id": WEBSITE_ID},
                "about": {"@id": "{{APP_BASE}}/#app"},
                "mainEntity": {"@id": BLOG_ID},
                "inLanguage": "en",
                "dateModified": latest_updated,
                "breadcrumb": {"@id": "{{SITE_BASE}}/blog/#breadcrumb"},
                "primaryImageOfPage": {
                    "@type": "ImageObject",
                    "url": OG_IMAGE_FALLBACK,
                    "width": 1200,
                    "height": 630,
                },
            },
            {
                "@type": "BreadcrumbList",
                "@id": "{{SITE_BASE}}/blog/#breadcrumb",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Zivo", "item": "{{SITE_BASE}}/"},
                    {"@type": "ListItem", "position": 2, "name": "Blog", "item": "{{SITE_BASE}}/blog/"},
                ],
            },
            {
                "@type": "ItemList",
                "@id": "{{SITE_BASE}}/blog/#articles",
                "name": "Zivo Blog articles",
                "itemListOrder": "https://schema.org/ItemListOrderDescending",
                "numberOfItems": len(posts),
                "itemListElement": item_list,
            },
            {
                "@type": "ItemList",
                "@id": "{{SITE_BASE}}/blog/#categories",
                "name": "Zivo Blog categories",
                "numberOfItems": len(category_item_list),
                "itemListElement": category_item_list,
            },
        ],
    }
    head = _head(
        title="Zivo Blog - study smarter, learn faster, remember more",
        description=meta_desc, canonical_path=canonical_path, og_type="website",
        rss_href="feed.xml", jsonld=jsonld, prefix="../",
    )
    latest_date = _date_only(posts[0]["updated_at"]) if posts else "2026-12-26"
    html_doc = """%s
<body>
<a class="skip" href="#main">Skip to content</a>
%s

<main id="main">
  <section class="page-hero blog-index-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../">Home</a><span>/</span><span aria-current="page">Blog</span></nav>
      <p class="kicker">The Zivo Blog</p>
      <h1>Learn faster. <em>Remember longer.</em></h1>
      <p class="lead">Practical guides on active recall, spaced repetition, exam planning, AI learning tools and studying with Zivo. Every guide is written to give you one clear action you can try today.</p>
      <div class="answer">
        <p><strong>Zivo Blog explains how learning works and how to study with less effort and more retention.</strong> Browse evidence-based study techniques, exam routines, ways to use AI tutors honestly, and step-by-step guides to Zivo features. New articles are researched against public sources and published regularly. <a href="feed.xml">Subscribe by RSS</a> or <a href="%s">open Zivo</a> to start studying.</p>
      </div>
      <nav class="faq-toc blog-cat-nav" aria-label="Blog categories">%s</nav>
    </div>
  </section>

%s

  %s

  <section class="blog-cta-section" aria-label="Try Zivo">
    <div class="wrap">
      <div class="cta-band">
        <div>
          <p class="kicker">Learn anything, out loud</p>
          <h2>Turn a guide into a study session.</h2>
          <p>Open Zivo, bring your notes or ask a question, and get an explanation, a quick check and a review plan.</p>
        </div>
        <div class="cta-actions">
          <a class="btn btn-primary" href="%s">Open Zivo free</a>
          <a class="btn btn-light" href="../how-it-works/">See how Zivo teaches</a>
        </div>
        <p class="blog-cta-site">Open Zivo free at <a href="https://zivo.fyi" rel="noopener">zivo.fyi</a>. Google sign-in, daily quotas and no subscription during early access. Zivo is a study aid and can be wrong; verify what matters.</p>
      </div>
    </div>
  </section>
</main>

%s
</body>
</html>
""" % (
        head, _site_header("../", active="blog"),
        EXPLAIN_HREF, category_nav, featured_html, "\n\n  ".join(category_sections),
        EXPLAIN_HREF, _site_footer("../"),
    )
    # Record the newest post date in a stable HTML comment for diagnostics.
    return html_doc.replace("</main>", "<!-- blog-latest: %s; posts: %d -->\n</main>" % (latest_date, len(posts)))


def render_category_page(category: Dict[str, str], all_posts: List[Dict[str, Any]],
                         present_categories: Optional[List[Dict[str, str]]] = None) -> str:
    """Render one category hub page with its own canonical, meta and structured data."""
    category_slug = category["slug"]
    path = _category_path(category_slug)
    canonical = "{{SITE_BASE}}" + path
    posts = sort_posts([p for p in all_posts if p["category"] == category_slug])
    present = present_categories or _present_categories(all_posts)
    category_posts = posts
    display_name = _category_display_name(category)
    meta_title = "%s - Zivo Blog" % display_name
    meta_desc = _category_meta_description(category, len(category_posts))
    h1 = display_name
    latest_updated = _iso_to_datetime(category_posts[0]["updated_at"]).isoformat() if category_posts else _iso_to_datetime("2026-12-26T09:00:00+05:30").isoformat()
    item_list = [
        {
            "@type": "ListItem",
            "position": i,
            "url": "{{SITE_BASE}}/blog/%s/" % p["slug"],
            "name": p["title"],
        }
        for i, p in enumerate(category_posts[:100], 1)
    ]
    collection_id = canonical + "#collection"
    breadcrumb_id = canonical + "#breadcrumb"
    items_id = canonical + "#articles"
    jsonld = {
        "@context": "https://schema.org",
        "@graph": _organization_nodes() + [
            _blog_node(),
            {
                "@type": "CollectionPage",
                "@id": collection_id,
                "url": canonical,
                "name": meta_title,
                "description": meta_desc,
                "isPartOf": {"@id": BLOG_ID},
                "mainEntity": {"@id": items_id},
                "inLanguage": "en",
                "dateModified": latest_updated,
                "breadcrumb": {"@id": breadcrumb_id},
                "about": {"@type": "Thing", "name": category["name"]},
                "publisher": {"@id": ORGANIZATION_ID},
            },
            {
                "@type": "BreadcrumbList",
                "@id": breadcrumb_id,
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Zivo", "item": "{{SITE_BASE}}/"},
                    {"@type": "ListItem", "position": 2, "name": "Blog", "item": "{{SITE_BASE}}/blog/"},
                    {"@type": "ListItem", "position": 3, "name": category["name"], "item": canonical},
                ],
            },
            {
                "@type": "ItemList",
                "@id": items_id,
                "name": "%s" % display_name,
                "itemListOrder": "https://schema.org/ItemListOrderDescending",
                "numberOfItems": len(category_posts),
                "itemListElement": item_list,
            },
        ],
    }
    head = _head(
        title=meta_title, description=meta_desc, canonical_path=path, og_type="website",
        rss_href="../../feed.xml", jsonld=jsonld, prefix="../../../",
    )
    cards = "\n        ".join(_card_html(p, prefix="../../") for p in category_posts)
    other_links = []
    for cat in present:
        current = ' aria-current="page"' if cat["slug"] == category_slug else ""
        href = "../%s/" % cat["slug"] if cat["slug"] != category_slug else "./"
        other_links.append('<a href="%s"%s>%s</a>' % (esc(href), current, esc(cat["name"])))
    category_nav = '<a href="../../">All guides</a>' + "".join(other_links)
    html_doc = """%s
<body>
<a class="skip" href="#main">Skip to content</a>
%s

<main id="main">
  <section class="page-hero blog-index-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../../../">Home</a><span>/</span><a href="../../">Blog</a><span>/</span><span aria-current="page">%s</span></nav>
      <p class="kicker">Zivo Blog category</p>
      <h1>%s</h1>
      <p class="lead">%s</p>
      <div class="answer">
        <p><strong>Zivo Blog publishes %d practical %s on %s.</strong> Each guide gives a direct answer, key takeaways, practical steps, an FAQ and sources where available. New guides are added as the Zivo editorial agent researches the topic.</p>
      </div>
      <nav class="faq-toc blog-cat-nav" aria-label="Blog categories">%s</nav>
    </div>
  </section>

  <section class="blog-category-section" aria-labelledby="%s-title">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">Latest first</p>
        <h2 id="%s-title">%s</h2>
      </div>
      <div class="blog-grid blog-grid-3">
        %s
      </div>
    </div>
  </section>

  <section class="blog-cta-section" aria-label="Try Zivo">
    <div class="wrap">
      <div class="cta-band">
        <div>
          <p class="kicker">Learn anything, out loud</p>
          <h2>Turn a guide into a study session.</h2>
          <p>Open Zivo, bring your notes or ask a question, and get an explanation, a quick check and a review plan.</p>
        </div>
        <div class="cta-actions">
          <a class="btn btn-primary" href="%s">Open Zivo free</a>
          <a class="btn btn-light" href="%s">See how Zivo teaches</a>
        </div>
        <p class="blog-cta-site">Open Zivo free at <a href="https://zivo.fyi" rel="noopener">zivo.fyi</a>. Google sign-in, daily quotas and no subscription during early access. Zivo is a study aid and can be wrong; verify what matters.</p>
      </div>
    </div>
  </section>
</main>

%s
</body>
</html>
""" % (
        head, _site_header("../../../", active="blog"),
        esc(category["name"]), esc(h1), esc(category["blurb"]), len(category_posts),
        esc(_guide_noun(len(category_posts))), esc(category["name"]), category_nav,
        esc(category_slug), esc(category_slug), esc(h1), cards,
        EXPLAIN_HREF, EXPLAIN_HREF, _site_footer("../../../"),
    )
    return html_doc.replace("</main>", "<!-- blog-category: %s; posts: %d -->\n</main>" % (category_slug, len(category_posts)))


# ---------------------------------------------------------------------------
# Machine-readable outputs and site integration files
# ---------------------------------------------------------------------------

def sort_posts(posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(posts, key=lambda p: (-_iso_to_datetime(p.get("published_at") or "").timestamp(),
                                         str(p.get("slug") or "")))


def post_summary(post: Dict[str, Any]) -> Dict[str, Any]:
    category = category_for(post["category"])
    category_path = _category_path(post["category"])
    summary = {
        "slug": post["slug"],
        "title": post["title"],
        "excerpt": post["excerpt"],
        "quick_answer": post["quick_answer"],
        "key_takeaways": post.get("key_takeaways") or [],
        "category": post["category"],
        "category_name": category["name"],
        "category_path": category_path,
        "category_url": "{{SITE_BASE}}" + category_path,
        "tags": post.get("tags") or [],
        "path": "/blog/%s/" % post["slug"],
        "url": "{{SITE_BASE}}/blog/%s/" % post["slug"],
        "published_at": post["published_at"],
        "updated_at": post["updated_at"],
        "read_time_min": int(post.get("read_time_min") or read_time_minutes(post)),
        "word_count": int(post.get("word_count") or post_word_count(post)),
        "author": AUTHOR_NAME,
        "sources": post.get("sources") or [],
        "agent": post.get("agent") or {},
    }
    for key in ("hero_image", "inline_image"):
        if isinstance(post.get(key), dict):
            summary[key] = {k: v for k, v in post[key].items() if k != "buffer"}
    return summary


def render_manifest(posts: List[Dict[str, Any]]) -> str:
    posts = sort_posts(posts)
    categories = []
    for c in CATEGORIES:
        count = sum(1 for p in posts if p["category"] == c["slug"])
        item: Dict[str, Any] = {"slug": c["slug"], "name": c["name"], "blurb": c["blurb"], "post_count": count}
        if count:
            item["path"] = _category_path(c["slug"])
            item["url"] = "{{SITE_BASE}}" + item["path"]
        categories.append(item)
    data = {
        "site": "Zivo",
        "blog": BLOG_NAME,
        "base": "{{SITE_BASE}}/blog/",
        "feed": "{{SITE_BASE}}/blog/feed.xml",
        "updated": (posts[0]["updated_at"] if posts else _dt.datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).isoformat(timespec="seconds")),
        "count": len(posts),
        "categories": categories,
        "posts": [post_summary(p) for p in posts],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _rss_cdata(value: Any) -> str:
    return str(value or "").replace("]]>", "]]&gt;")


def render_rss(posts: List[Dict[str, Any]]) -> str:
    posts = sort_posts(posts)
    items = []
    for post in posts:
        category = category_for(post["category"])
        link = "{{SITE_BASE}}/blog/%s/" % post["slug"]
        guid = link
        description = "%s %s" % (post["quick_answer"], "Read the full guide at %s." % link)
        takeaways_html = "".join("<li>%s</li>" % esc(item) for item in post.get("key_takeaways") or [])
        content_html = (
            '<p><strong>Quick answer:</strong> %s</p>'
            '<ul>%s</ul>'
            '<p><a href="%s">Read the full guide on Zivo Blog</a></p>'
        ) % (esc(post["quick_answer"]), takeaways_html, link)
        items.append("""    <item>
      <title>%s</title>
      <link>%s</link>
      <guid isPermaLink="true">%s</guid>
      <pubDate>%s</pubDate>
      <dc:creator>%s</dc:creator>
      <dc:date>%s</dc:date>
      <category>%s</category>
      <description>%s</description>
      <content:encoded><![CDATA[%s]]></content:encoded>
    </item>""" % (
            esc(post["title"]), link, guid, _rfc822(post["published_at"]),
            esc(AUTHOR_NAME), esc(_iso_to_datetime(post["updated_at"]).isoformat()),
            esc(category["name"]), esc(description), _rss_cdata(content_html),
        ))
    last_build = _rfc822(posts[0]["updated_at"]) if posts else _rfc822("2026-12-26T09:00:00+05:30")
    return """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>Zivo Blog</title>
    <link>{{SITE_BASE}}/blog/</link>
    <atom:link href="{{SITE_BASE}}/blog/feed.xml" rel="self" type="application/rss+xml"/>
    <description>Practical guides on learning faster, remembering more and studying with Zivo.</description>
    <language>en-us</language>
    <lastBuildDate>%s</lastBuildDate>
%s
  </channel>
</rss>
""" % (last_build, "\n".join(items))


def _xml_text(value: Any) -> str:
    return _html.escape(clean_text(value), quote=False)


def _post_sitemap_images(post: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Return (loc suffix, title, caption) for a post hero and inline image."""
    out: List[Tuple[str, str, str]] = []
    title = clean_text(post.get("title"))
    hero = post.get("hero_image") if isinstance(post.get("hero_image"), dict) else None
    cover_file = hero["file"] if hero and hero.get("file") else "cover.svg"
    cover_caption = clean_text(
        (hero.get("caption") if hero else None) or (hero.get("alt") if hero else None)
        or post.get("cover_caption") or title)
    out.append((cover_file, title, cover_caption or title))
    inline = post.get("inline_image") if isinstance(post.get("inline_image"), dict) else None
    if inline and inline.get("file"):
        inline_caption = clean_text(inline.get("caption") or inline.get("alt") or title)
        out.append((inline["file"], title, inline_caption or title))
    return out


def update_sitemap(site_dir: Path, posts: List[Dict[str, Any]]) -> bool:
    """Rewrite the managed blog entries inside site/sitemap.xml. Returns True when changed."""
    path = Path(site_dir) / "sitemap.xml"
    if not path.is_file():
        return False
    posts = sort_posts(posts)
    text = path.read_text(encoding="utf-8")
    managed_re = re.compile(re.escape(SITEMAP_START) + r".*?" + re.escape(SITEMAP_END) + r"\n?", re.S)
    text = managed_re.sub("", text)
    root_tag = re.search(r"<urlset\b[^>]*>", text)
    if root_tag and "xmlns:image=" not in root_tag.group(0):
        tag = root_tag.group(0)
        replacement = tag[:-1] + ' xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
        text = text[:root_tag.start()] + replacement + text[root_tag.end():]
    latest = _date_only(posts[0]["updated_at"]) if posts else _date_only(_dt.datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).isoformat())
    entries = ["  <url>", "    <loc>{{SITE_BASE}}/blog/</loc>", "    <lastmod>%s</lastmod>" % latest,
               "    <changefreq>weekly</changefreq>", "    <priority>0.8</priority>", "  </url>"]
    for cat in _present_categories(posts):
        cat_posts = [p for p in posts if p["category"] == cat["slug"]]
        cat_latest = (_date_only(max(cat_posts, key=lambda p: _iso_to_datetime(p["updated_at"]))["updated_at"])
                      if cat_posts else latest)
        entries.extend([
            "  <url>",
            "    <loc>{{SITE_BASE}}/blog/category/%s/</loc>" % cat["slug"],
            "    <lastmod>%s</lastmod>" % cat_latest,
            "    <changefreq>weekly</changefreq>",
            "    <priority>0.6</priority>",
            "  </url>",
        ])
    for post in posts:
        entries.extend([
            "  <url>",
            "    <loc>{{SITE_BASE}}/blog/%s/</loc>" % post["slug"],
            "    <lastmod>%s</lastmod>" % _date_only(post["updated_at"]),
            "    <changefreq>monthly</changefreq>",
            "    <priority>0.7</priority>",
        ])
        for suffix, title, caption in _post_sitemap_images(post):
            entries.extend([
                "    <image:image>",
                "      <image:loc>{{SITE_BASE}}/blog/%s/%s</image:loc>" % (post["slug"], suffix),
                "      <image:title>%s</image:title>" % _xml_text(title),
                "      <image:caption>%s</image:caption>" % _xml_text(caption),
                "    </image:image>",
            ])
        entries.append("  </url>")
    block = "%s\n%s\n%s\n" % (SITEMAP_START, "\n".join(entries), SITEMAP_END)
    mcq_idx = text.find("<!-- zivo-mcq:sitemap:start -->")
    if mcq_idx >= 0:
        text = text[:mcq_idx] + block + text[mcq_idx:]
    elif "</urlset>" in text:
        idx = text.rfind("</urlset>")
        text = text[:idx] + block + text[idx:]
    else:
        text = text.rstrip() + "\n" + block
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")
    return True


def _oneline(value: Any) -> str:
    return re.sub(r"\s+", " ", clean_text(value)).strip()


def update_llms_txt(site_dir: Path, posts: List[Dict[str, Any]]) -> bool:
    """Insert or replace the managed Blog section in site/llms.txt."""
    path = Path(site_dir) / "llms.txt"
    if not path.is_file():
        return False
    posts = sort_posts(posts)
    text = path.read_text(encoding="utf-8")
    managed_re = re.compile(re.escape(LLMS_START) + r".*?" + re.escape(LLMS_END) + r"\n?", re.S)
    text = managed_re.sub("", text)
    lines = ["## Blog", ""]
    if posts:
        lines.append("- [Zivo Blog]({{SITE_BASE}}/blog/): Study guides on learning faster, active recall, spaced repetition, exams, AI tutors, education technology and Zivo workflows.")
        lines.append("- [Blog RSS feed]({{SITE_BASE}}/blog/feed.xml): Latest articles as RSS 2.0.")
        lines.append("- [Blog manifest]({{SITE_BASE}}/blog/posts.json): Machine-readable index of every guide with quick answers, tags and image metadata.")
        lines.append("")
        present = _present_categories(posts)
        for cat in present:
            count = sum(1 for p in posts if p["category"] == cat["slug"])
            lines.append("- [%s]({{SITE_BASE}}/blog/category/%s/): %s (%d %s)" % (
                _category_display_name(cat), cat["slug"], _oneline(cat["blurb"]), count, _guide_noun(count)))
        if present:
            lines.append("")
        for post in posts[:60]:
            summary = _oneline(post["excerpt"]).replace("|", "/")
            lines.append("- [%s]({{SITE_BASE}}/blog/%s/): %s" % (post["title"], post["slug"], summary))
            quick = _oneline(post["quick_answer"]).replace("|", "/")
            lines.append("  - Quick answer: %s (updated %s)" % (quick, _date_only(post["updated_at"])))
    block = "%s\n%s\n%s\n\n" % (LLMS_START, "\n".join(lines).rstrip(), LLMS_END)
    mcq_idx = text.find("<!-- zivo-mcq:llms:start -->")
    if mcq_idx >= 0:
        text = text[:mcq_idx].rstrip() + "\n\n" + block + text[mcq_idx:]
    else:
        marker = "## For AI answer engines"
        idx = text.find(marker)
        if idx >= 0:
            text = text[:idx].rstrip() + "\n\n" + block + text[idx:]
        else:
            text = text.rstrip() + "\n\n" + block
    path.write_text(text, encoding="utf-8")
    return True


def load_posts(posts_dir: Path = POSTS_DIR) -> List[Dict[str, Any]]:
    posts_dir = Path(posts_dir)
    if not posts_dir.is_dir():
        return []
    posts: List[Dict[str, Any]] = []
    for path in sorted(posts_dir.glob("*.json")):
        if path.name.startswith(("_", ".")):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise PostValidationError(["%s: invalid JSON: %s" % (path.name, exc)])
        try:
            post = validate_post(data)
        except PostValidationError as exc:
            raise PostValidationError(["%s: %s" % (path.name, err) for err in exc.errors])
        posts.append(post)
    return sort_posts(posts)


def save_post_json(post: Dict[str, Any], posts_dir: Path = POSTS_DIR) -> Path:
    validated = validate_post(post)
    posts_dir = Path(posts_dir)
    posts_dir.mkdir(parents=True, exist_ok=True)
    path = posts_dir / ("%s.json" % validated["slug"])
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(validated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def render_all(site_dir: Path = SITE_DIR, posts_dir: Path = POSTS_DIR) -> Dict[str, Any]:
    """Render every published post plus index/feed/manifest, then update crawler files."""
    site_dir = Path(site_dir)
    posts = [p for p in load_posts(posts_dir) if p.get("published", True)]
    posts = sort_posts(posts)
    blog_dir = site_dir / "blog"
    blog_dir.mkdir(parents=True, exist_ok=True)
    slugs = {p["slug"] for p in posts}
    for stale in list(blog_dir.iterdir()):
        if stale.is_dir() and stale.name not in slugs and (stale / "index.html").is_file():
            shutil.rmtree(stale, ignore_errors=True)
    for post in posts:
        post_dir = blog_dir / post["slug"]
        post_dir.mkdir(parents=True, exist_ok=True)
        (post_dir / "cover.svg").write_text(render_cover_svg(post), encoding="utf-8")
        page, _ = render_post_page(post, posts)
        (post_dir / "index.html").write_text(page, encoding="utf-8")
    present_categories = _present_categories(posts)
    category_root = blog_dir / "category"
    category_root.mkdir(parents=True, exist_ok=True)
    category_slugs = {c["slug"] for c in present_categories}
    for stale_cat in list(category_root.iterdir()):
        if stale_cat.is_dir() and stale_cat.name not in category_slugs:
            shutil.rmtree(stale_cat, ignore_errors=True)
    for cat in present_categories:
        category_dir = category_root / cat["slug"]
        category_dir.mkdir(parents=True, exist_ok=True)
        (category_dir / "index.html").write_text(
            render_category_page(cat, posts, present_categories), encoding="utf-8")
    (blog_dir / "index.html").write_text(render_blog_index(posts), encoding="utf-8")
    (blog_dir / "feed.xml").write_text(render_rss(posts), encoding="utf-8")
    (blog_dir / "posts.json").write_text(render_manifest(posts), encoding="utf-8")
    update_sitemap(site_dir, posts)
    update_llms_txt(site_dir, posts)
    return {
        "posts": len(posts),
        "slugs": [p["slug"] for p in posts],
        "categories": [c["slug"] for c in present_categories],
        "blog_dir": str(blog_dir),
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Render the Zivo Blog from blog_content/posts into site/blog.")
    ap.add_argument("--site-dir", default=str(SITE_DIR))
    ap.add_argument("--posts-dir", default=str(POSTS_DIR))
    args = ap.parse_args()
    result = render_all(Path(args.site_dir), Path(args.posts_dir))
    print("Rendered %d blog posts into %s" % (result["posts"], result["blog_dir"]))
