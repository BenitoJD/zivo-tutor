#!/usr/bin/env python3
"""Generate the public Zivo MCQ explainer site under ``site/mcq/``.

Every published MCQ in ``catalog_seed.json`` gets its own crawlable page at
``{{SITE_BASE}}/mcq/<slug>/`` with the question, interactive self-check, the
correct answer, an option-by-option explanation, a "how this question works"
study note, related MCQs, BlogPosting/Quiz JSON-LD and a link to practise in
Zivo. Topic hubs live at ``{{SITE_BASE}}/mcq/topic/<topic>/`` and the index at
``{{SITE_BASE}}/mcq/``. The script also maintains the managed MCQ blocks in
``site/sitemap.xml`` and ``site/llms.txt``.

Usage:
  python3 mcq_site.py
  python3 mcq_site.py --site-dir site --seed catalog_seed.json
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import blog_site
import mcq_formats
import mcq_public
from blog_site import _head, _organization_nodes, _site_footer, _site_header, _wrap_title, esc

ROOT = Path(__file__).resolve().parent
SITE_DIR = ROOT / "site"
SEED_PATH = ROOT / "catalog_seed.json"
MCQ_DIR_NAME = "mcq"

SITE = "{{SITE_BASE}}"
APP = "{{APP_BASE}}"
MCQ_DATE_ISO = "2026-12-30T09:00:00+05:30"
MCQ_DATE_DAY = "2026-12-30"
MCQ_DATE_DISPLAY = "30 December 2026"
AUTHOR_NAME = "Zivo Learning Team"
AUTHOR_URL = SITE + "/about/"

SITEMAP_START = "<!-- zivo-mcq:sitemap:start -->"
SITEMAP_END = "<!-- zivo-mcq:sitemap:end -->"
LLMS_START = "<!-- zivo-mcq:llms:start -->"
LLMS_END = "<!-- zivo-mcq:llms:end -->"

LETTERS = "ABCDE"
SUBJECT_ACCENTS = {
    "polity": "#f97316",
    "history": "#d97706",
    "geography": "#16a34a",
    "economy": "#0ea5e9",
    "science": "#22c55e",
    "mathematics": "#8b5cf6",
    "reasoning": "#ec4899",
    "current-affairs": "#ef4444",
    "programming": "#3b82f6",
    "sql": "#06b6d4",
    "data-structures": "#a855f7",
    "web-development": "#f97316",
    "devops": "#14b8a6",
    "computer-fundamentals": "#6366f1",
    "software-testing": "#eab308",
    "cybersecurity": "#dc2626",
    "system-design": "#0ea5e9",
    "data-ai": "#8b5cf6",
    "mobile-development": "#ec4899",
    "verbal-ability": "#10b981",
}
COGNITIVE_SKILL = {
    "recall": "retrieve a specific fact, name or value from memory",
    "conceptual": "explain an idea and tell it apart from nearby concepts",
    "application": "apply a rule or definition to a concrete case",
    "analysis": "inspect details and find the exact bug, pattern or relationship",
}
COGNITIVE_APPROACH = {
    "recall": (
        "Recall questions test exact associations, not vague familiarity. The link to fix in memory is: "
        "{takeaway} Read the wording once more and pick the option that matches it exactly; the other "
        "options belong to nearby ideas."
    ),
    "conceptual": (
        "Conceptual questions check whether you can keep similar ideas apart. The rule to hold on to is: "
        "{takeaway} Treat each option as a separate claim and ask whether that concept actually does what "
        "the question asks."
    ),
    "application": (
        "Application questions hand you a specific case and ask you to apply a rule. The rule to use is: "
        "{takeaway} Work through the case before looking at the options, then reject any choice that breaks "
        "the rule."
    ),
    "analysis": (
        "Analysis questions hide the issue inside code, data or a pattern. Check one line or one relationship "
        "at a time. The key check is: {takeaway} Once you locate the exact step that goes wrong, the answer "
        "follows without guessing."
    ),
}


def _plain(value: Any) -> str:
    return mcq_public.clean_public_text(value)


def _clean_lines(value: Any) -> str:
    """Clean text while preserving line breaks and indentation (used for code and output options)."""
    text = str(value if value is not None else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for code in (0x2012, 0x2013, 0x2014, 0x2015, 0x2011):
        text = text.replace(chr(code), "-")
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"').replace("\u00a0", " ")
    return text.strip("\n")


def _option_for_text(value: Any) -> str:
    text = _clean_lines(value)
    text = re.sub(r"\s*\n\s*", " / ", text)
    return _plain(text)


def _trim_words(text: str, limit: int) -> str:
    text = _plain(text)
    if len(text) <= limit:
        return text
    cut = text[:max(1, limit - 3)]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-") + "..."


def _question_seo_title(item: Dict[str, Any]) -> str:
    suffix = " | Zivo MCQ"
    stem = _plain(item.get("stem"))
    budget = 70 - len(suffix)
    if len(stem) <= budget:
        return stem + suffix
    cut = stem[:budget - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:?") + "..." + suffix


def _item_format(item: Dict[str, Any]) -> str:
    return str(item.get("format") or item.get("question_format") or "single_best").strip().lower() or "single_best"


def _item_answer_indices(item: Dict[str, Any]) -> List[int]:
    options = item.get("options") or []
    return [idx for idx in mcq_formats.answer_indices(item.get("answer")) if 0 <= idx < len(options)]


def _item_answer_summary(item: Dict[str, Any]) -> str:
    return mcq_formats.answer_text(_item_format(item), item.get("answer"), item.get("options") or [])


def _excerpt_answer(item: Dict[str, Any]) -> str:
    fmt = _item_format(item)
    if mcq_formats.answer_kind(fmt) == "numeric":
        return mcq_formats.answer_text(fmt, item.get("answer"), [])
    options = item.get("options") or []
    texts = [str(o) for o in options]
    return mcq_formats.answer_text(fmt, item.get("answer"), texts)


def _question_description(item: Dict[str, Any]) -> str:
    answer = _excerpt_answer(item)
    core = _plain((item.get("explanation") or {}).get("core") or "")
    raw = "Answer: %s. %s" % (answer, core)
    return _trim_words(raw, 158)


def _note_parts(note: Any, is_correct: bool) -> Tuple[str, str]:
    raw = _plain(note)
    m = re.match(r"^\s*(Correct|Incorrect)\s*[-:]\s*(.+)$", raw, re.I)
    if m:
        return m.group(1).capitalize(), _plain(m.group(2))
    return ("Correct" if is_correct else "Incorrect"), raw


def _strip_note_label(note: Any, is_correct: bool) -> str:
    return _note_parts(note, is_correct)[1]


def _word_count(*parts: str) -> int:
    return len(_plain(" ".join(parts)).split())


def _subject_accent(item: Dict[str, Any]) -> str:
    return SUBJECT_ACCENTS.get(str(item.get("subject_slug") or ""), "#fb5b34")


def _topic_href_from_question(item: Dict[str, Any]) -> str:
    return "../topic/%s/" % item["topic_slug"]


def _related_items(item: Dict[str, Any], catalog: Dict[str, Any]) -> List[Dict[str, Any]]:
    same_topic = [q for q in (catalog.get("topics", {}).get(item["topic_slug"], {}) or {}).get("questions") or [] if q["slug"] != item["slug"]]
    out = list(same_topic[:3])
    if len(out) < 3:
        same_subject = [q for t in catalog.get("live_topics") or [] if t.get("subject_slug") == item.get("subject_slug")
                        for q in t.get("questions") or [] if q["slug"] != item["slug"] and q not in out]
        out.extend(same_subject[:max(0, 3 - len(out))])
    return out[:3]


# ---------------------------------------------------------------------------
# SVG cover art (deterministic editorial card per question)
# ---------------------------------------------------------------------------

def render_mcq_cover_svg(item: Dict[str, Any]) -> str:
    """Deterministic 1200x630 editorial SVG cover for one MCQ explainer."""
    title = _plain(item.get("stem"))
    accent = _subject_accent(item)
    topic_title = _plain(item.get("topic_title"))
    kicker = "%s  /  MCQ EXPLAINER" % topic_title.upper()
    font_size = 48
    lines: List[str] = []
    for candidate in (52, 46, 40, 34):
        max_chars = max(12, int(680 / (candidate * 0.53)))
        wrapped = _wrap_title(title, max_chars)
        if len(wrapped) <= 6:
            font_size, lines = candidate, wrapped
            break
    else:
        font_size = 34
        lines = _wrap_title(title, max(12, int(680 / (font_size * 0.53))))[:6]
    line_height = int(round(font_size * 1.13))
    block_h = line_height * len(lines)
    start_y = 350 - block_h // 2 + font_size
    title_spans = "".join(
        '<text x="88" y="%d" class="cv-title">%s</text>' % (
            start_y + i * line_height, esc(line))
        for i, line in enumerate(lines)
    )
    tag_text = "Answer + explanation"
    tag_width = int(len(tag_text) * 9.4) + 40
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
      <stop offset="1" stop-color="#7c2d12"/>
    </radialGradient>
    <linearGradient id="linefade" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#f4f2ee" stop-opacity="0.28"/>
      <stop offset="1" stop-color="#f4f2ee" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <g opacity="0.5">
    <path d="M88 0 V630" stroke="#2b313c" stroke-width="1"/>
    <path d="M0 88 H1200" stroke="#2b313c" stroke-width="1"/>
  </g>
  <g opacity="0.55">
    <circle cx="930" cy="305" r="206" fill="none" stroke="url(#linefade)" stroke-width="1.5"/>
    <circle cx="930" cy="305" r="138" fill="url(#orb)"/>
    <ellipse cx="930" cy="305" rx="206" ry="54" fill="none" stroke="{accent}" stroke-width="1.4" opacity="0.7" transform="rotate(-24 930 305)"/>
    <ellipse cx="930" cy="305" rx="206" ry="110" fill="none" stroke="#f4f2ee" stroke-width="1" opacity="0.16" transform="rotate(22 930 305)"/>
    <circle cx="780" cy="186" r="4" fill="#f4f2ee" opacity="0.32"/>
    <circle cx="1084" cy="152" r="3" fill="#f4f2ee" opacity="0.24"/>
    <circle cx="1122" cy="422" r="4" fill="#f4f2ee" opacity="0.28"/>
    <circle cx="792" cy="486" r="3" fill="#f4f2ee" opacity="0.22"/>
  </g>
  <text x="88" y="148" class="cv-kicker">{kicker}</text>
  <circle cx="72" cy="141" r="4" fill="{accent}"/>
  <g>
    {title_spans}
  </g>
  <rect x="88" y="522" width="{tag_width}" height="34" rx="17" fill="{accent}" opacity="0.18"/>
  <text x="108" y="544" class="cv-tag">Answer + explanation</text>
  <path d="M88 576 H1112" stroke="#2f3742" stroke-width="1"/>
  <text x="88" y="602" class="cv-foot">zivo.fyi/mcq</text>
  <text x="1112" y="602" class="cv-foot" text-anchor="end">MCQ practice with Zivo</text>
  <style>
    .cv-kicker { font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 17px; font-weight: 600; letter-spacing: 3px; fill: #c9cfd8; }
    .cv-title { font-family: Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; font-size: {font_size}px; font-weight: 600; letter-spacing: -1.2px; fill: #f4f2ee; }
    .cv-tag { font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 14px; font-weight: 600; fill: #f4f2ee; letter-spacing: 0.4px; }
    .cv-foot { font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 15px; fill: #9ea7b4; letter-spacing: 0.6px; }
  </style>
</svg>
""".replace("{aria}", esc("MCQ explainer: " + title)).replace("{accent}", accent).replace(
        "{kicker}", esc(kicker)).replace("{title_spans}", title_spans).replace(
        "{font_size}", str(font_size)).replace("{tag_width}", str(tag_width))
    return svg


# ---------------------------------------------------------------------------
# Structured data
# ---------------------------------------------------------------------------

def _breadcrumb(node_id: str, crumbs: List[Tuple[str, str]]) -> Dict[str, Any]:
    return {
        "@type": "BreadcrumbList",
        "@id": node_id,
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": url}
            for i, (name, url) in enumerate(crumbs, 1)
        ],
    }


def _item_dates(item: Dict[str, Any]) -> Tuple[str, str, str]:
    """Publication date triplet for an explainer, falling back to the seed date."""
    raw = item.get("date_day") or item.get("as_of_date") or ""
    day_text = str(raw or "").strip()[:10]
    if day_text:
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            day = None
    else:
        day = None
    if day is None:
        return MCQ_DATE_ISO, MCQ_DATE_DAY, MCQ_DATE_DISPLAY
    day_iso = day.isoformat()
    return day_iso + "T09:00:00+05:30", day_iso, "%d %s %d" % (day.day, day.strftime("%B"), day.year)


def _page_author() -> Dict[str, Any]:
    return {
        "@type": "Organization",
        "name": AUTHOR_NAME,
        "url": AUTHOR_URL,
        "parentOrganization": {"@id": APP + "/#organization"},
    }


def _jsonld_question(item: Dict[str, Any], catalog: Dict[str, Any]) -> Dict[str, Any]:
    canonical = SITE + item["path"]
    cover_url = SITE + item["cover_path"]
    date_iso, _date_day, _date_display = _item_dates(item)
    title = _plain(item["stem"])
    description = _question_description(item)
    explanation = item.get("explanation") or {}
    core = _plain(explanation.get("core") or "")
    takeaway = _plain(explanation.get("takeaway") or "")
    notes = explanation.get("option_notes") if isinstance(explanation.get("option_notes"), list) else []
    fmt = _item_format(item)
    kind = mcq_formats.answer_kind(fmt)
    options = item.get("options") or []
    correct_indices = set(_item_answer_indices(item))
    answer_label = _item_answer_summary(item)
    accepted_text = _plain("%s. %s. %s" % (answer_label, core, takeaway))
    question_text = title
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    if payload.get("code"):
        question_text = title + "\n\n" + _clean_lines(payload.get("code"))
    suggested = []
    if kind != "numeric":
        for i, option in enumerate(options[:5]):
            if i in correct_indices:
                continue
            note = notes[i] if i < len(notes) else ""
            note_text = _strip_note_label(note, False)
            suggested.append({
                "@type": "Answer",
                "text": _plain("%s. %s. %s" % (LETTERS[i], _option_for_text(option), note_text)),
            })
    keywords = ", ".join(dict.fromkeys([
        "%s MCQ" % item["topic_title"],
        "%s multiple choice questions" % item["topic_title"],
        "%s answer and explanation" % item["topic_title"],
        item["subject_title"] or "exam practice",
        "%s %s MCQ" % (item.get("difficulty") or "exam", item.get("cognitive") or "practice"),
    ]))
    source = item.get("source_info") if isinstance(item.get("source_info"), dict) else mcq_public.source_info_for_item(item)
    citation: Dict[str, Any] = {
        "@type": "CreativeWork",
        "name": source.get("title") or source.get("label") or "Zivo study notes",
    }
    if source.get("path"):
        citation["url"] = SITE + source["path"]
    elif source.get("url"):
        citation["url"] = source["url"]
    external_source = mcq_public.safe_http_url(source.get("url"))
    if external_source and external_source != citation.get("url"):
        citation["sameAs"] = external_source
    if source.get("label"):
        citation["creditText"] = source["label"]
    if source.get("credit"):
        citation["publisher"] = {"@type": "Organization", "name": source["credit"]}
    if source.get("license"):
        citation["license"] = source["license"]
    return {
        "@context": "https://schema.org",
        "@graph": _organization_nodes() + [
            {
                "@type": "WebPage",
                "@id": canonical + "#webpage",
                "url": canonical,
                "name": _question_seo_title(item),
                "description": description,
                "isPartOf": {"@id": APP + "/#website"},
                "about": {"@id": APP + "/#app"},
                "inLanguage": "en",
                "datePublished": date_iso,
                "dateModified": date_iso,
                "breadcrumb": {"@id": canonical + "#breadcrumb"},
                "primaryImageOfPage": {
                    "@type": "ImageObject",
                    "url": cover_url,
                    "width": 1200,
                    "height": 630,
                    "caption": "MCQ explainer: " + title,
                },
                "mainEntity": {"@id": canonical + "#article"},
            },
            _breadcrumb(canonical + "#breadcrumb", [
                ("Zivo", SITE + "/"),
                ("MCQ explainers", SITE + "/mcq/"),
                ("%s MCQs" % item["topic_title"], SITE + "/mcq/topic/%s/" % item["topic_slug"]),
                (title, canonical),
            ]),
            {
                "@type": "BlogPosting",
                "@id": canonical + "#article",
                "url": canonical,
                "headline": title,
                "description": description,
                "abstract": core,
                "image": {
                    "@type": "ImageObject",
                    "url": cover_url,
                    "width": 1200,
                    "height": 630,
                    "caption": "MCQ explainer: " + title,
                },
                "datePublished": date_iso,
                "dateModified": date_iso,
                "author": _page_author(),
                "publisher": {"@id": APP + "/#organization"},
                "citation": citation,
                "isBasedOn": citation.get("url") or citation["name"],
                "isAccessibleForFree": True,
                "mainEntityOfPage": {"@id": canonical + "#webpage"},
                "isPartOf": {"@id": SITE + "/mcq/#collection"},
                "articleSection": item["topic_title"],
                "keywords": keywords,
                "about": [
                    {"@type": "Thing", "name": item["topic_title"]},
                    {"@type": "Thing", "name": item["subject_title"] or item["topic_title"]},
                ],
                "wordCount": _word_count(title, core, takeaway, *[str(n) for n in notes]),
                "timeRequired": "PT%dM" % max(1, min(30, round(_word_count(title, core, takeaway) / 120))),
                "inLanguage": "en",
                "speakable": {
                    "@type": "SpeakableSpecification",
                    "cssSelector": ["h1", ".blog-answer p", ".mcq-takeaway p"],
                },
            },
            {
                "@type": "Quiz",
                "@id": canonical + "#quiz",
                "name": title,
                "description": description,
                "educationalLevel": item.get("difficulty") or "medium",
                "learningResourceType": (
                    "Multiple-select question" if kind == "multi"
                    else ("Numerical-entry question" if kind == "numeric" else "Multiple-choice question")
                ),
                "about": {"@type": "Thing", "name": item["topic_title"]},
                "isAccessibleForFree": True,
                "inLanguage": "en",
                "hasPart": [{
                    "@type": "Question",
                    "@id": canonical + "#question",
                    "name": title,
                    "text": _plain(question_text) if not payload.get("code") else question_text,
                    "acceptedAnswer": {"@type": "Answer", "text": accepted_text},
                    "suggestedAnswer": suggested,
                }],
            },
        ],
    }


def _jsonld_topic(topic: Dict[str, Any], catalog: Dict[str, Any]) -> Dict[str, Any]:
    canonical = SITE + topic["path"]
    title = "%s MCQs with answers and explanations" % topic["title"]
    description = _topic_description(topic)
    questions = topic.get("questions") or []
    return {
        "@context": "https://schema.org",
        "@graph": _organization_nodes() + [
            {
                "@type": "CollectionPage",
                "@id": canonical,
                "url": canonical,
                "name": _topic_seo_title(topic),
                "description": description,
                "isPartOf": {"@id": SITE + "/mcq/#collection"},
                "about": {
                    "@type": "Thing",
                    "name": topic["title"],
                    "description": _plain(topic.get("scope_summary") or ""),
                },
                "inLanguage": "en",
                "dateModified": MCQ_DATE_ISO,
                "breadcrumb": {"@id": canonical + "#breadcrumb"},
                "mainEntity": {"@id": canonical + "#list"},
                "publisher": {"@id": APP + "/#organization"},
            },
            _breadcrumb(canonical + "#breadcrumb", [
                ("Zivo", SITE + "/"),
                ("MCQ explainers", SITE + "/mcq/"),
                (topic["title"], canonical),
            ]),
            {
                "@type": "ItemList",
                "@id": canonical + "#list",
                "name": title,
                "numberOfItems": len(questions),
                "itemListOrder": "https://schema.org/ItemListOrderAscending",
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": i,
                        "url": SITE + q["path"],
                        "name": _plain(q["stem"]),
                    }
                    for i, q in enumerate(questions[:100], 1)
                ],
            },
        ],
    }


def _jsonld_hub(catalog: Dict[str, Any]) -> Dict[str, Any]:
    canonical = SITE + "/mcq/"
    items = catalog.get("items") or []
    topics = catalog.get("live_topics") or []
    return {
        "@context": "https://schema.org",
        "@graph": _organization_nodes() + [
            {
                "@type": "CollectionPage",
                "@id": SITE + "/mcq/#collection",
                "url": canonical,
                "name": _hub_title(),
                "description": _hub_description(catalog),
                "isPartOf": {"@id": APP + "/#website"},
                "about": {"@id": APP + "/#app"},
                "inLanguage": "en",
                "dateModified": MCQ_DATE_ISO,
                "breadcrumb": {"@id": SITE + "/mcq/#breadcrumb"},
                "mainEntity": {"@id": SITE + "/mcq/#list"},
                "publisher": {"@id": APP + "/#organization"},
            },
            _breadcrumb(SITE + "/mcq/#breadcrumb", [
                ("Zivo", SITE + "/"),
                ("MCQ explainers", canonical),
            ]),
            {
                "@type": "ItemList",
                "@id": SITE + "/mcq/#list",
                "name": "Zivo MCQ explainers",
                "numberOfItems": len(items),
                "itemListOrder": "https://schema.org/ItemListOrderAscending",
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": i,
                        "url": SITE + q["path"],
                        "name": _plain(q["stem"]),
                    }
                    for i, q in enumerate(items[:100], 1)
                ],
            },
            {
                "@type": "ItemList",
                "@id": SITE + "/mcq/#topics",
                "name": "MCQ topics",
                "numberOfItems": len(topics),
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": i,
                        "url": SITE + t["path"],
                        "name": t["title"],
                    }
                    for i, t in enumerate(topics[:100], 1)
                ],
            },
        ],
    }


# ---------------------------------------------------------------------------
# Shared copy helpers
# ---------------------------------------------------------------------------

def _hub_title() -> str:
    return "MCQ Questions With Answers and Explanations | Zivo"


def _hub_description(catalog: Dict[str, Any]) -> str:
    stats = mcq_public.catalog_stats(catalog)
    raw = ("Work through %d exam-style MCQs across %d topics with instant answers, clear explanations and "
           "option-by-option notes for polity, history, geography, maths, science, programming, full-stack engineering, DevOps, DSA, aptitude and more."
           % (stats["items"], stats["topics"]))
    return _trim_words(raw, 158)


def _topic_seo_title(topic: Dict[str, Any]) -> str:
    suffix = " | Zivo"
    base = "%s MCQs with answers and explanations" % topic["title"]
    if len(base) + len(suffix) <= 70:
        return base + suffix
    return _trim_words(base, 70 - len(suffix)) + suffix


def _topic_description(topic: Dict[str, Any]) -> str:
    count = len(topic.get("questions") or [])
    scope = _plain(topic.get("scope_summary") or "")
    raw = "%s Practice %d explained MCQs with the correct answer, why the other options are wrong and a memory takeaway." % (
        (scope + " ").strip(), count)
    return _trim_words(raw, 158)


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

def _css_meta(prefix: str) -> str:
    return (
        '<link rel="stylesheet" href="%sassets/mcq.css">\n'
        '<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="%sllms.txt">'
    ) % (prefix, prefix)


def _cta_band(item: Optional[Dict[str, Any]] = None, topic: Optional[Dict[str, Any]] = None) -> str:
    if item is not None:
        kicker = "Keep practising"
        heading = "Try more %s MCQs in Zivo." % item["topic_title"]
        body = "Zivo asks endless MCQs with instant feedback, explains every answer and brings back what you missed for review."
        quiz_href = APP + "/?page=prepare"
        quiz_label = "Open MCQ prep"
        ask_href = APP + "/?q=Quiz%20me%20on%20" + _quote(item["topic_title"])
        ask_label = "Ask Zivo to quiz me"
    elif topic is not None:
        kicker = "Keep practising"
        heading = "Practise %s MCQs in Zivo." % topic["title"]
        body = "Pick this topic in Zivo for endless MCQs with instant feedback, answer notes and spaced review."
        quiz_href = APP + "/?page=prepare"
        quiz_label = "Open MCQ prep"
        ask_href = APP + "/?q=Quiz%20me%20on%20" + _quote(topic["title"])
        ask_label = "Ask Zivo to quiz me"
    else:
        kicker = "Start practising"
        heading = "Turn these MCQs into practice in Zivo."
        body = "Open the MCQ machine to pick an exam, subject or topic, answer without repeats and get an explanation after every question."
        quiz_href = APP + "/?page=prepare"
        quiz_label = "Open MCQ prep"
        ask_href = APP + "/?q=Quiz%20me%20on%20one%20topic%20I%20am%20studying"
        ask_label = "Quiz me on a topic"
    return """    <section class="blog-cta-section" aria-label="Practice in Zivo">
      <div class="wrap">
        <div class="cta-band blog-cta-band">
          <div>
            <p class="kicker">%s</p>
            <h2>%s</h2>
            <p>%s</p>
          </div>
          <div class="cta-actions">
            <a class="btn btn-primary" href="%s">%s</a>
            <a class="btn btn-light" href="%s">%s</a>
          </div>
          <p class="blog-cta-site">Open Zivo free at <a href="https://zivo.fyi" rel="noopener">zivo.fyi</a>. Google sign-in, daily quotas and no subscription during early access. Zivo is a study aid and can be wrong; verify what matters.</p>
        </div>
      </div>
    </section>""" % (esc(kicker), esc(heading), esc(body), quiz_href, esc(quiz_label), ask_href, esc(ask_label))


def _quote(value: Any) -> str:
    import urllib.parse
    return urllib.parse.quote(_plain(value), safe="")


def _related_cards(item: Dict[str, Any], catalog: Dict[str, Any]) -> str:
    related = _related_items(item, catalog)
    if not related:
        return ""
    cards = []
    for q in related:
        href = "../%s/" % q["slug"]
        cover = "../%s/cover.svg" % q["slug"]
        excerpt = _trim_words(
            "Answer: %s. %s" % (
                _excerpt_answer(q),
                _plain((q.get("explanation") or {}).get("core") or "")),
            150)
        cards.append("""        <article class="blog-card">
          <a class="blog-card-link" href="%s">
            <span class="blog-card-cover"><img src="%s" alt="" width="1200" height="630" loading="lazy" decoding="async"></span>
            <span class="blog-card-body">
              <span class="blog-card-meta"><span class="blog-chip">%s</span><span>%s MCQ</span></span>
              <h3>%s</h3>
              <p>%s</p>
              <span class="blog-card-more">Read the explainer <span aria-hidden="true">-&gt;</span></span>
            </span>
          </a>
        </article>""" % (
            esc(href), esc(cover), esc(q["topic_title"]),
            esc((q.get("difficulty") or "easy").capitalize()), esc(_plain(q["stem"])), esc(excerpt)))
    return """  <section class="blog-related mcq-related" aria-labelledby="mcq-related-title">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">Keep going</p>
        <h2 id="mcq-related-title">More MCQs to try</h2>
      </div>
      <div class="blog-grid blog-grid-3">
%s
      </div>
    </div>
  </section>""" % "\n".join(cards)



def _source_relative_href(path: Any, prefix: str = "../") -> str:
    """Resolve a site path under /mcq/ relative to an MCQ explainer page."""
    raw = str(path or "").strip()
    if not raw.startswith("/mcq/"):
        return raw
    return prefix + raw[len("/mcq/"):]


def _source_read_link(source: Dict[str, Any], prefix: str = "../") -> str:
    path = _source_relative_href(source.get("path"), prefix)
    if path:
        return ('<a class="mcq-source-read-btn" href="%s">Read the source '
                '<span aria-hidden="true">-&gt;</span></a>') % esc(path)
    slug = mcq_public.source_slug(source.get("slug"))
    if slug:
        return ('<a class="mcq-source-read-btn" href="%ssource/%s/">Read the source '
                '<span aria-hidden="true">-&gt;</span></a>') % (esc(prefix), esc(slug))
    external = mcq_public.safe_http_url(source.get("url"))
    if external:
        return ('<a class="mcq-source-read-btn" href="%s" target="_blank" rel="noopener nofollow">'
                'View the source <span aria-hidden="true">-&gt;</span></a>') % esc(external)
    return ""


def _source_section_html(source: Dict[str, Any], scope: str) -> str:
    label = _plain(source.get("label") or "Zivo study notes")
    credit = _plain(source.get("credit") or "")
    license_text = _plain(source.get("license") or "")
    quote = _plain(source.get("quote") or "")
    rows = ['<div><dt>Source</dt><dd>%s</dd></div>' % esc(label)]
    if credit and credit != label:
        rows.append('<div><dt>Credit</dt><dd>%s</dd></div>' % esc(credit))
    if license_text and license_text not in (label, credit):
        rows.append('<div><dt>License</dt><dd>%s</dd></div>' % esc(license_text))
    if scope:
        rows.append('<div><dt>Scope</dt><dd>%s</dd></div>' % esc(scope))
    quote_html = ""
    if quote:
        quote_html = (
            '<figure class="mcq-source-quote">'
            '<blockquote><p>%s</p></blockquote>'
            '<figcaption>From the source</figcaption>'
            '</figure>'
        ) % esc(quote)
    link = _source_read_link(source, prefix="../")
    link_html = ('<p class="mcq-source-read">%s</p>' % link) if link else ""
    return """        <section class="mcq-source-section" aria-labelledby="source-and-scope">
          <div class="mcq-source-head">
            <p class="mcq-source-kicker">Attribution</p>
            <h2 id="source-and-scope">Source and credits</h2>
          </div>
          <dl class="mcq-source-meta">
            %s
          </dl>
          %s
          %s
        </section>""" % ("\n            ".join(rows), quote_html, link_html)


def _source_paragraphs(text: Any) -> str:
    clean = _plain(text)
    if not clean:
        return ""
    parts = re.split(r"(?<=[A-Za-z0-9]{4}[.!?])\s+", clean)
    paragraphs: List[str] = []
    current: List[str] = []
    size = 0
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if current and size + len(part) + 1 > 420:
            paragraphs.append(" ".join(current))
            current = []
            size = 0
        current.append(part)
        size += len(part) + 1
    if current:
        paragraphs.append(" ".join(current))
    return "\n".join("          <p>%s</p>" % esc(p) for p in paragraphs)


def _source_seo_title(title: str) -> str:
    suffix = " | Zivo Source"
    if len(title) + len(suffix) <= 70:
        return title + suffix
    return _trim_words(title, 70 - len(suffix)) + suffix


def _render_source_page(doc: Dict[str, Any], catalog: Dict[str, Any],
                        questions: List[Dict[str, Any]]) -> str:
    prefix = "../../../"
    slug = mcq_public.source_slug(doc.get("slug"))
    path = mcq_public.source_url(slug)
    canonical = SITE + path
    title = _plain(doc.get("title") or slug)
    label = _plain(doc.get("source_label") or "")
    license_text = _plain(doc.get("license") or "")
    external = mcq_public.safe_http_url(doc.get("source_url"))
    text = doc.get("text") or ""
    topic = (catalog.get("topics") or {}).get(str(doc.get("topic") or "")) or {}
    topic_slug = str(topic.get("slug") or doc.get("topic") or "")
    topic_title = _plain(topic.get("title") or "")
    description = _trim_words("Read the source for Zivo MCQs: %s. %s" % (label or title, _plain(text)), 158)
    graph_nodes: List[Dict[str, Any]] = [
        {
            "@type": "WebPage",
            "@id": canonical + "#webpage",
            "url": canonical,
            "name": _source_seo_title(title),
            "description": description,
            "isPartOf": {"@id": APP + "/#website"},
            "about": {"@id": SITE + "/mcq/#collection"},
            "inLanguage": "en",
            "dateModified": MCQ_DATE_ISO,
            "breadcrumb": {"@id": canonical + "#breadcrumb"},
            "mainEntity": {"@id": canonical + "#source"},
        },
        {
            "@type": "CreativeWork",
            "@id": canonical + "#source",
            "name": title,
            "text": _plain(text),
            "inLanguage": "en",
            "isPartOf": {"@id": SITE + "/mcq/#collection"},
        },
    ]
    if label:
        graph_nodes[1]["creditText"] = label
    if license_text:
        graph_nodes[1]["license"] = license_text
    if external:
        graph_nodes[1]["sameAs"] = external
    crumbs_items = [
        ("Zivo", SITE + "/"),
        ("MCQ explainers", SITE + "/mcq/"),
    ]
    if topic_slug and topic_title:
        crumbs_items.append(("%s MCQs" % topic_title, SITE + "/mcq/topic/%s/" % topic_slug))
    crumbs_items.append((title, canonical))
    graph_nodes.append(_breadcrumb(canonical + "#breadcrumb", crumbs_items))
    jsonld = {"@context": "https://schema.org", "@graph": _organization_nodes() + graph_nodes}
    extra_meta = _css_meta(prefix) + (
        '\n<meta property="article:modified_time" content="%s">' % MCQ_DATE_ISO)
    head_html = _head(
        title=_source_seo_title(title), description=description, canonical_path=path, og_type="article",
        rss_href=prefix + "blog/feed.xml", jsonld=jsonld, extra_meta=extra_meta, prefix=prefix,
    )
    header_html = _site_header(prefix, active="mcq")
    footer_html = _site_footer(prefix)
    crumb_parts = ['<a href="../../../">Home</a>', '<span>/</span>', '<a href="../../">MCQ explainers</a>']
    if topic_slug:
        crumb_parts += ['<span>/</span>', '<a href="../../topic/%s/">%s</a>' % (esc(topic_slug), esc(topic_title or topic_slug))]
    crumb_parts += ['<span>/</span>', '<span aria-current="page">%s</span>' % esc(_trim_words(title, 60))]
    crumbs = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % "".join(crumb_parts)
    credits = ['<div><dt>Credit</dt><dd>%s</dd></div>' % esc(label or "Zivo study notes")]
    if license_text:
        credits.append('<div><dt>License</dt><dd>%s</dd></div>' % esc(license_text))
    if external:
        credits.append(
            '<div><dt>Original source</dt><dd><a href="%s" target="_blank" rel="noopener nofollow">%s '
            '<span aria-hidden="true">-&gt;</span></a></dd></div>' % (esc(external), esc(external))
        )
    question_items = []
    for q in questions:
        question_items.append(
            '<li><a href="../../%s/">%s</a></li>' % (esc(q["slug"]), esc(_plain(q.get("stem") or "")))
        )
    questions_html = ""
    if question_items:
        questions_html = """          <section class="mcq-source-questions" aria-labelledby="source-questions-title">
            <h2 id="source-questions-title">Questions from this source</h2>
            <ul class="mcq-source-question-list">
              %s
            </ul>
          </section>""" % "\n              ".join(question_items)
    next_html = ('<p class="mcq-next-line"><a href="../../">All MCQ explainers</a>')
    if topic_slug:
        next_html += ' <span aria-hidden="true">&middot;</span> <a href="../../topic/%s/">%s MCQs</a>' % (
            esc(topic_slug), esc(topic_title or topic_slug))
    next_html += '</p>'
    main = """<main id="main">
  <section class="page-hero blog-post-hero mcq-hero">
    <div class="wrap">
      %s
      <p class="kicker">Source <span aria-hidden="true">&middot;</span> %s</p>
      <h1>%s</h1>
      <dl class="mcq-source-meta mcq-source-credits">
        %s
      </dl>
    </div>
  </section>

  <section class="blog-main">
    <div class="wrap">
      <article class="blog-article mcq-article">
        <div class="blog-prose mcq-prose">
          <h2 id="read-the-source">Read the source</h2>
%s
        </div>
%s
        <p class="blog-cite"><b>Source credit:</b> %s, &quot;%s&quot; (%s), %s</p>
      </article>
    </div>
  </section>

  <section class="mcq-next" aria-label="Continue exploring">
    <div class="wrap">
      %s
    </div>
  </section>
</main>""" % (
        crumbs, esc(topic_title or "Study notes"), esc(title),
        "\n        ".join(credits), _source_paragraphs(text), questions_html,
        esc(label or "Zivo study notes"), esc(title), esc(license_text or "Zivo source library"), esc(canonical),
        next_html,
    )
    return "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, header_html, main, footer_html)


def _render_paper_page(paper: Dict[str, Any], items: List[Dict[str, Any]]) -> str:
    """Render a readable blog-style write-up for one previous-year paper.

    The page is the stable internal source link for previous-year questions. It
    keeps the original paper URL as a shareable external link but never proxies
    or stores the PDF itself.
    """
    slug = mcq_public.source_slug(paper.get("slug"))
    if not slug:
        return ""
    path = mcq_public.paper_url(slug)
    canonical = SITE + path
    prefix = "../../../"
    paper_title = _plain(paper.get("paper_title") or "Previous year paper")
    exam_title = _plain(paper.get("exam_title") or str(paper.get("exam_slug") or "Exam").replace("-", " ").title())
    exam_slug = mcq_public.source_slug(paper.get("exam_slug"))
    year = _plain(str(paper.get("year") or ""))
    source_site = _plain(paper.get("source_site") or "")
    source_url = mcq_public.safe_http_url(paper.get("source_url"))
    answer_key_url = mcq_public.safe_http_url(paper.get("answer_key_url"))
    count = len(items)
    display_title = ("%s %s" % (exam_title, year)).strip()
    seo_title = _plain("%s paper write-up | Zivo" % (display_title or "Previous year"))
    if len(seo_title) > 70:
        seo_title = _trim_words(seo_title, 70)
    description = _trim_words(
        "Read the %s %s paper as a clean write-up: %d questions with answers and explanations."
        % (exam_title, year, count), 158)

    crumb_parts = [
        '<a href="../../../">Home</a>', '<span>/</span>',
        '<a href="../../">MCQ explainers</a>', '<span>/</span>',
        '<a href="../">Previous year papers</a>',
    ]
    if exam_slug:
        crumb_parts += ['<span>/</span>', '<a href="../?exam_slug=%s">%s</a>' % (esc(exam_slug), esc(exam_title))]
    crumb_parts += ['<span>/</span>', '<span aria-current="page">%s</span>' % esc(_trim_words(paper_title, 60))]
    crumbs = '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % "".join(crumb_parts)

    meta_rows = [
        '<div><dt>Exam</dt><dd>%s</dd></div>' % esc(exam_title),
        '<div><dt>Year</dt><dd>%s</dd></div>' % esc(year),
        '<div><dt>Questions</dt><dd>%d</dd></div>' % count,
    ]
    if source_site:
        meta_rows.append('<div><dt>Source site</dt><dd>%s</dd></div>' % esc(source_site))
    if source_url:
        meta_rows.append(
            '<div><dt>Original source</dt><dd><a href="%s" target="_blank" rel="noopener nofollow">'
            'Open original source <span aria-hidden="true">-&gt;</span></a></dd></div>' % esc(source_url))
    if answer_key_url:
        meta_rows.append(
            '<div><dt>Answer key</dt><dd><a href="%s" target="_blank" rel="noopener nofollow">'
            'Open answer key <span aria-hidden="true">-&gt;</span></a></dd></div>' % esc(answer_key_url))
    if not source_url:
        meta_rows.append('<div><dt>Source</dt><dd>Zivo paper write-up</dd></div>')

    question_blocks: List[str] = []
    for idx, item in enumerate(items, 1):
        qno = _plain(str(item.get("question_no") or idx))
        anchor = "q-%s" % re.sub(r"[^a-zA-Z0-9_-]+", "-", qno).strip("-")
        options = item.get("options") if isinstance(item.get("options"), list) else []
        correct = set(_item_answer_indices(item))
        answer_summary = _plain(_item_answer_summary(item))
        explanation = item.get("explanation") if isinstance(item.get("explanation"), dict) else {}
        core = _plain(explanation.get("core") or "")
        takeaway = _plain(explanation.get("takeaway") or "")
        option_rows: List[str] = []
        for i, option in enumerate(options[:5]):
            is_correct = i in correct
            option_rows.append(
                '<li class="%s"><span class="mcq-option-letter" aria-hidden="true">%s</span> '
                '<span class="mcq-option-value">%s</span>%s</li>'
                % (
                    "is-correct" if is_correct else "is-wrong",
                    LETTERS[i],
                    esc(_option_for_text(option)),
                    ' <span class="mcq-paper-correct-tag">Correct answer</span>' if is_correct else "",
                )
            )
        options_html = ""
        if option_rows:
            options_html = '<ul class="mcq-paper-options">%s</ul>' % "".join(option_rows)
        takeaway_html = (
            '<p class="mcq-paper-takeaway"><b>Takeaway:</b> %s</p>' % esc(takeaway)
        ) if takeaway else ""
        explainer_href = "../../%s/" % esc(str(item.get("slug") or ""))
        question_blocks.append(
            '<article class="mcq-paper-question" id="%s">'
            '<p class="kicker">Question %s</p>'
            '<h2>%s</h2>'
            '%s'
            '<p class="mcq-paper-answer"><b>Answer:</b> %s</p>'
            '<p class="mcq-paper-explanation">%s</p>'
            '%s'
            '<p class="mcq-paper-explainer"><a href="%s">Read the full explainer '
            '<span aria-hidden="true">-&gt;</span></a></p>'
            '</article>'
            % (
                esc(anchor), esc(qno), esc(_plain(item.get("stem") or "")), options_html,
                esc(answer_summary), esc(core), takeaway_html, explainer_href,
            )
        )
    if question_blocks:
        questions_html = '<div class="mcq-paper-questions">%s</div>' % "\n".join(question_blocks)
    else:
        questions_html = '<p class="mcq-paper-empty">Questions from this paper are being prepared.</p>'

    items_ld = []
    for idx, item in enumerate(items[:100], 1):
        items_ld.append({
            "@type": "ListItem",
            "position": idx,
            "url": SITE + "/mcq/%s/" % item.get("slug"),
            "name": _plain(item.get("stem") or ""),
        })
    graph_nodes: List[Dict[str, Any]] = [
        {
            "@type": "WebPage",
            "@id": canonical + "#webpage",
            "url": canonical,
            "name": seo_title,
            "description": description,
            "isPartOf": {"@id": APP + "/#website"},
            "about": {"@id": SITE + "/mcq/#collection"},
            "inLanguage": "en",
            "dateModified": MCQ_DATE_ISO,
            "breadcrumb": {"@id": canonical + "#breadcrumb"},
            "mainEntity": {"@id": canonical + "#paper"},
        },
        {
            "@type": "CreativeWork",
            "@id": canonical + "#paper",
            "name": "%s %s paper write-up" % (exam_title, year),
            "description": description,
            "inLanguage": "en",
            "isPartOf": {"@id": SITE + "/mcq/#collection"},
            "learningResourceType": "Previous year question paper",
            "educationalLevel": exam_title,
        },
        {
            "@type": "ItemList",
            "@id": canonical + "#questions",
            "name": "%s %s questions with answers" % (exam_title, year),
            "numberOfItems": count,
            "itemListElement": items_ld,
        },
    ]
    if source_url:
        graph_nodes[1]["sameAs"] = source_url
    graph_nodes.append(_breadcrumb(canonical + "#breadcrumb", [
        ("Zivo", SITE + "/"),
        ("MCQ explainers", SITE + "/mcq/"),
        ("Previous year papers", SITE + "/mcq/previous-year/"),
        ("%s %s" % (exam_title, year), canonical),
    ]))
    jsonld = {"@context": "https://schema.org", "@graph": _organization_nodes() + graph_nodes}
    extra_meta = _css_meta(prefix) + (
        '\n<meta property="article:modified_time" content="%s">' % MCQ_DATE_ISO)
    head_html = _head(
        title=seo_title, description=description, canonical_path=path, og_type="article",
        rss_href=prefix + "blog/feed.xml", jsonld=jsonld, extra_meta=extra_meta, prefix=prefix,
    )
    header_html = _site_header(prefix, active="mcq")
    footer_html = _site_footer(prefix)
    source_note = ""
    if source_url:
        source_note = (
            ' <span aria-hidden="true">&middot;</span> <a href="%s" target="_blank" '
            'rel="noopener nofollow">Original source</a>' % esc(source_url))
    main = """<main id="main">
  <section class="page-hero blog-post-hero mcq-hero">
    <div class="wrap">
      %s
      <p class="kicker">Previous year paper <span aria-hidden="true">&middot;</span> %s</p>
      <h1>%s</h1>
      <p class="blog-meta"><span>%s</span> <span aria-hidden="true">&middot;</span> <span>%s paper</span> <span aria-hidden="true">&middot;</span> <span>%d questions</span>%s</p>
      <dl class="mcq-source-meta mcq-source-credits">
        %s
      </dl>
    </div>
  </section>

  <section class="blog-main">
    <div class="wrap">
      <article class="blog-article mcq-article">
        <div class="blog-prose mcq-prose">
          <h2 id="paper-write-up">Paper write-up</h2>
          <p>This is a clean reading copy of the %s %s paper. Every question below keeps its options, correct answer and explanation, so the write-up works on its own without downloading a PDF. Use the original source link above when you want the official paper.</p>
          %s
        </div>
      </article>
    </div>
  </section>

  <section class="mcq-next" aria-label="Continue exploring">
    <div class="wrap">
      <p class="mcq-next-line"><a href="../">All previous year papers</a> <span aria-hidden="true">&middot;</span> <a href="../../">All MCQ explainers</a></p>
    </div>
  </section>
</main>""" % (
        crumbs, esc(exam_title), esc(paper_title), esc("%s %s" % (exam_title, year)), esc(paper_title),
        count, source_note, "\n        ".join(meta_rows), esc(exam_title), esc(year), questions_html,
    )
    return "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, header_html, main, footer_html)


def _render_passage(passage: Any, source: Any) -> str:
    """Per-question reading passage shown above the quiz card."""
    text = _plain(passage or "")
    if not text:
        return ""
    src = source if isinstance(source, dict) else {}
    label = _plain(src.get("title") or src.get("label") or "")
    path = _source_relative_href(src.get("path"), "../")
    external = mcq_public.safe_http_url(src.get("url"))
    source_text = ""
    if label or path or external:
        shown = label or "Zivo source"
        if path:
            link = '<a href="%s">%s</a>' % (esc(path), esc(shown))
        elif external:
            link = '<a href="%s" target="_blank" rel="noopener nofollow">%s</a>' % (esc(external), esc(shown))
        else:
            link = esc(shown)
        source_text = '<p class="mcq-passage-source">Based on: %s</p>' % link
    return (
        '<section class="mcq-reading-passage" aria-labelledby="reading-passage-title">'
        '<p class="kicker">Read this first</p>'
        '<h2 id="reading-passage-title">Reading passage</h2>'
        '<p class="mcq-passage-text">%s</p>'
        '%s'
        '</section>'
    ) % (esc(text), source_text)


def _render_study_content(content: Any) -> str:
    """Reader-first study content block shown above MCQ questions."""
    if not isinstance(content, dict):
        return ""
    title = _plain(content.get("title") or "")
    summary = _plain(content.get("summary") or "")
    raw_sections = content.get("sections") if isinstance(content.get("sections"), list) else []
    blocks: List[str] = []
    for section in raw_sections[:6]:
        if not isinstance(section, dict):
            continue
        heading = _plain(section.get("heading") or "")
        body = _plain(section.get("body") or "")
        if heading and body:
            blocks.append(
                '<div class="mcq-study-block"><h3>%s</h3><p>%s</p></div>' % (esc(heading), esc(body))
            )
    if not summary or not blocks:
        return ""
    terms_html = ""
    terms = [t for t in (content.get("key_terms") or []) if isinstance(t, dict)]
    if terms:
        rows = []
        for term in terms[:8]:
            name = _plain(term.get("term") or "")
            definition = _plain(term.get("definition") or "")
            if name and definition:
                rows.append('<div class="mcq-study-term"><dt>%s</dt><dd>%s</dd></div>' % (
                    esc(name), esc(definition)))
        if rows:
            terms_html = (
                '<div class="mcq-study-terms"><h3>Key terms</h3><dl>%s</dl></div>' % "".join(rows)
            )
    points_html = ""
    points = [_plain(p) for p in (content.get("exam_points") or []) if _plain(p)]
    if points:
        points_html = (
            '<div class="mcq-study-points"><h3>Exam points to remember</h3><ul>%s</ul></div>'
            % "".join("<li>%s</li>" % esc(p) for p in points[:8])
        )
    sources_html = ""
    source_links: List[str] = []
    for src in content.get("sources") or []:
        if not isinstance(src, dict):
            continue
        slug = str(src.get("slug") or "").strip()
        url = mcq_public.safe_http_url(src.get("url"))
        label = _plain(src.get("title") or src.get("label") or src.get("site") or slug or url)
        if slug:
            source_links.append(
                '<a href="{{SITE_BASE}}/mcq/source/%s/">%s</a>' % (esc(slug), esc(label))
            )
        elif url:
            source_links.append(
                '<a href="%s" target="_blank" rel="noopener nofollow">%s</a>'
                % (esc(url), esc(label))
            )
        if len(source_links) >= 4:
            break
    if source_links:
        sources_html = '<p class="mcq-study-sources">Sources: %s</p>' % " · ".join(source_links)
    return (
        '<section class="mcq-study-content" aria-labelledby="study-content-title">'
        '<p class="kicker">Study content first</p>'
        '<h2 id="study-content-title">%s</h2>'
        '<p class="mcq-study-summary">%s</p>'
        '<div class="mcq-study-blocks">%s</div>'
        '%s%s%s'
        '</section>'
    ) % (
        esc(title or "Study content"), esc(summary), "".join(blocks),
        terms_html, points_html, sources_html,
    )


def _render_question_page(item: Dict[str, Any], catalog: Dict[str, Any]) -> str:
    prefix = "../../"
    path = item["path"]
    canonical = SITE + path
    title = _plain(item["stem"])
    seo_title = _question_seo_title(item)
    description = _question_description(item)
    explanation = item.get("explanation") or {}
    core = _plain(explanation.get("core") or "")
    takeaway = _plain(explanation.get("takeaway") or "")
    notes = explanation.get("option_notes") if isinstance(explanation.get("option_notes"), list) else []
    options = item.get("options") or []
    fmt = _item_format(item)
    kind = mcq_formats.answer_kind(fmt)
    correct_indices = _item_answer_indices(item)
    correct_set = set(correct_indices)
    answer_summary = _item_answer_summary(item)
    if kind == "single":
        answer_idx = correct_indices[0] if correct_indices else 0
        answer_letter = LETTERS[answer_idx] if 0 <= answer_idx < len(LETTERS) else "?"
        answer_option = options[answer_idx] if 0 <= answer_idx < len(options) else ""
        answer_plain = _option_for_text(answer_option)
    elif kind == "multi":
        answer_letter = ", ".join(
            LETTERS[idx] for idx in correct_indices if 0 <= idx < len(LETTERS)
        ) or "?"
        answer_option = "; ".join(
            _option_for_text(options[idx]) for idx in correct_indices if 0 <= idx < len(options)
        )
        answer_plain = answer_summary
    else:
        pair = mcq_formats.numeric_answer(item.get("answer")) or (0.0, 0.0)
        answer_letter = mcq_formats.format_numeric(pair[0])
        answer_option = answer_summary
        answer_plain = answer_summary
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    cover_url = SITE + item["cover_path"]
    date_iso, date_day, date_display = _item_dates(item)
    jsonld = _jsonld_question(item, catalog)
    article_meta = (
        '<meta property="article:published_time" content="%s">\n'
        '<meta property="article:modified_time" content="%s">\n'
        '<meta property="article:author" content="%s">\n'
        '<meta property="article:section" content="%s">\n'
        '<meta property="article:tag" content="MCQ">\n%s'
    ) % (date_iso, date_iso, AUTHOR_URL, esc(item["topic_title"]), _css_meta(prefix))
    head_html = _head(
        title=seo_title, description=description, canonical_path=path, og_type="article",
        og_image=cover_url, og_image_alt="MCQ explainer: " + title, og_image_width=1200, og_image_height=630,
        rss_href=prefix + "blog/feed.xml", jsonld=jsonld, extra_meta=article_meta, prefix=prefix,
    )
    header_html = _site_header(prefix, active="mcq")
    footer_html = _site_footer(prefix)

    crumbs = (
        '<nav class="crumbs" aria-label="Breadcrumb"><a href="../../">Home</a><span>/</span>'
        '<a href="../">MCQ explainers</a><span>/</span>'
        '<a href="%s">%s</a><span>/</span><span aria-current="page">%s</span></nav>'
    ) % (esc(_topic_href_from_question(item)), esc(item["topic_title"]), esc(_trim_words(title, 64)))

    code_html = ""
    if payload.get("code"):
        lang = _plain(payload.get("language") or "")
        lang_badge = '<figcaption>%s</figcaption>' % esc(lang) if lang else ""
        code_html = (
            '<figure class="mcq-code-figure">'
            '<pre class="mcq-code"><code>%s</code></pre>%s'
            '</figure>'
        ) % (esc(_clean_lines(payload.get("code"))), lang_badge)

    options_html = []
    for i, option in enumerate(options[:5]):
        is_correct = i in correct_set
        options_html.append(
            '<button type="button" class="mcq-option" data-index="%d" data-correct="%s" aria-pressed="false">'
            '<span class="mcq-option-letter" aria-hidden="true">%s</span>'
            '<span class="mcq-option-text">%s</span></button>'
            % (i, "true" if is_correct else "false", LETTERS[i], esc(_clean_lines(option)))
        )
    if kind == "multi":
        quiz_attrs = (
            'data-answer-kind="multi" data-correct-indices="[%s]" data-correct-letter="%s" '
            'data-correct-text="%s" data-core="%s"'
            % (",".join(str(i) for i in correct_indices), esc(answer_letter),
               esc(answer_plain), esc(core))
        )
        quiz_meta = "Select all correct options"
        quiz_hint = "Select one or more options, then check your answer. The full explanation is below too."
        quiz_controls = (
            '<div class="mcq-quiz-actions">'
            '<button type="button" class="mcq-check-btn" data-mcq-check>Check answer</button>'
            '</div>'
        )
    elif kind == "numeric":
        value, tolerance = mcq_formats.numeric_answer(item.get("answer")) or (0.0, 0.0)
        quiz_attrs = (
            'data-answer-kind="numeric" data-correct-value="%s" data-tolerance="%s" '
            'data-correct-letter="%s" data-correct-text="%s" data-core="%s"'
            % (esc(mcq_formats.format_numeric(value)), esc(mcq_formats.format_numeric(tolerance)),
               esc(answer_letter), esc(answer_plain), esc(core))
        )
        quiz_meta = "Type your numeric answer"
        quiz_hint = "Type your answer, then check. The full explanation is below too."
        quiz_controls = (
            '<div class="mcq-numeric-wrap">'
            '<label class="mcq-numeric-label" for="mcqNumericInput">Your answer</label>'
            '<input id="mcqNumericInput" class="mcq-numeric-input" type="number" step="any" '
            'inputmode="decimal" autocomplete="off" data-mcq-numeric>'
            '<button type="button" class="mcq-check-btn" data-mcq-check>Check answer</button>'
            '</div>'
        )
    else:
        quiz_attrs = (
            'data-answer-kind="single" data-answer="%d" data-correct-letter="%s" '
            'data-correct-text="%s" data-core="%s"'
            % (answer_idx, esc(answer_letter), esc(answer_plain), esc(core))
        )
        quiz_meta = "Choose one answer"
        quiz_hint = "Pick an option to check your answer. The full explanation is below too."
        quiz_controls = ""
    quiz_html = """      <section class="mcq-quiz-card" id="quiz" data-mcq="%s" %s aria-labelledby="quiz-title">
        <div class="mcq-quiz-head">
          <p class="kicker" id="quiz-title">Test yourself</p>
          <span class="mcq-quiz-meta">%s</span>
        </div>
        <p class="mcq-quiz-stem">%s</p>
%s
        <div class="mcq-options" role="group" aria-label="Answer options">
          %s
        </div>
%s
        <p class="mcq-quiz-hint">%s</p>
        <div class="mcq-quiz-feedback" role="status" aria-live="polite" hidden></div>
      </section>""" % (
        esc(item["slug"]), quiz_attrs, esc(quiz_meta),
        esc(title), code_html, "\n          ".join(options_html),
        quiz_controls, esc(quiz_hint))

    option_rows = []
    for i, option in enumerate(options[:5]):
        is_correct = i in correct_set
        label, note_text = _note_parts(notes[i] if i < len(notes) else "", is_correct)
        badge = "Correct answer" if is_correct else "Not the answer"
        option_rows.append(
            '<li class="mcq-option-row %s">'
            '<span class="mcq-option-letter" aria-hidden="true">%s</span>'
            '<div class="mcq-option-body">'
            '<div class="mcq-option-head"><strong class="mcq-option-value">%s</strong>'
            '<span class="mcq-note-badge">%s</span></div>'
            '<p class="mcq-option-note">%s</p>'
            '</div></li>'
            % ("is-correct" if is_correct else "is-wrong", LETTERS[i],
               esc(_option_for_text(option)), esc(badge), esc(note_text))
        )

    difficulty = _plain(item.get("difficulty") or "medium")
    cognitive = _plain(item.get("cognitive") or "recall").lower()
    skill = COGNITIVE_SKILL.get(cognitive, "apply the idea in the question")
    approach_tpl = COGNITIVE_APPROACH.get(cognitive, COGNITIVE_APPROACH["recall"])
    approach = _plain(approach_tpl.format(takeaway=takeaway or core))
    scope = _plain(item.get("scope_summary") or "")
    how_para1 = _plain("This %s %s question comes from %s. %s It asks you to %s." % (
        difficulty, cognitive, item["topic_title"], scope, skill))
    wrong_notes = []
    for i, option in enumerate(options[:5]):
        if i in correct_set:
            continue
        if i < len(notes):
            wrong_notes.append((i, _strip_note_label(notes[i], False)))
    trap_para = ""
    if wrong_notes:
        i, reason = wrong_notes[0]
        trap_para = _plain("The most tempting wrong option is %s (%s). %s" % (
            _option_for_text(options[i]), LETTERS[i], reason))
    source = item.get("source_info") if isinstance(item.get("source_info"), dict) else mcq_public.source_info_for_item(item)
    source_html = _source_section_html(source, scope)
    passage_html = _render_passage(item.get("passage"), source)

    words = _word_count(title, core, takeaway, scope, how_para1, approach, trap_para,
                        *[str(n) for n in notes], *[str(o) for o in options])
    read_min = max(1, round(words / 180))

    if kind == "single":
        hero_answer = (
            '<div class="answer blog-answer">'
            '<p class="answer-label">The short answer</p>'
            '<p>The correct answer is <strong>%s - <span class="mcq-answer-option">%s</span></strong>. %s</p>'
            '</div>'
        ) % (answer_letter, esc(_clean_lines(answer_option)), esc(core))
        why_heading = "Why %s is the correct answer" % answer_letter
    elif kind == "multi":
        hero_answer = (
            '<div class="answer blog-answer">'
            '<p class="answer-label">The short answer</p>'
            '<p>The correct answers are <strong>%s - <span class="mcq-answer-option">%s</span></strong>. %s</p>'
            '</div>'
        ) % (esc(answer_letter), esc(_clean_lines(answer_option)), esc(core))
        why_heading = "Why %s are the correct answers" % answer_letter
    else:
        hero_answer = (
            '<div class="answer blog-answer">'
            '<p class="answer-label">The short answer</p>'
            '<p>The correct answer is <strong><span class="mcq-answer-option">%s</span></strong>. %s</p>'
            '</div>'
        ) % (esc(answer_summary), esc(core))
        why_heading = "Why %s is the correct answer" % answer_summary
    option_section_html = ""
    if option_rows:
        option_section_html = (
            '          <h2 id="option-by-option">Option by option</h2>\n'
            '          <ul class="mcq-option-list">\n'
            '            %s\n'
            '          </ul>'
        ) % "\n            ".join(option_rows)

    meta_line = (
        '<p class="blog-meta"><a class="blog-chip" href="%s">%s</a> '
        '<span>By <a href="%sabout/">%s</a></span> '
        '<span aria-hidden="true">&middot;</span> '
        '<span>Published <time datetime="%s">%s</time></span> '
        '<span aria-hidden="true">&middot;</span> '
        '<span>Updated <time datetime="%s">%s</time></span> '
        '<span aria-hidden="true">&middot;</span> <span>%d min read</span></p>'
    ) % (esc(_topic_href_from_question(item)), esc(item["topic_title"]), prefix, esc(AUTHOR_NAME),
         date_day, esc(date_display), date_day, esc(date_display), read_min)

    main = """<main id="main">
  <section class="page-hero blog-post-hero mcq-hero">
    <div class="wrap">
      %s
      <p class="kicker">%s <span aria-hidden="true">&middot;</span> %s <span aria-hidden="true">&middot;</span> MCQ explainer</p>
      <h1>%s</h1>
      %s
      %s
    </div>
  </section>

  <section class="blog-cover-section">
    <div class="wrap">
      <figure class="blog-cover">
        <img src="cover.svg" alt="MCQ explainer cover: %s" width="1200" height="630" decoding="async" fetchpriority="high">
        <figcaption>%s: %s</figcaption>
      </figure>
    </div>
  </section>

  <section class="blog-main">
    <div class="wrap">
      <article class="blog-article mcq-article">
%s
%s
        <div class="blog-prose mcq-prose">
          <h2 id="why-this-is-correct">%s</h2>
          <p>%s</p>

%s

          <h2 id="how-this-question-works">How this question works</h2>
          <p>%s</p>
          <p>%s</p>
          %s

          <div class="blog-callout blog-callout-tip mcq-takeaway">
            <p class="blog-callout-title">Memory takeaway</p>
            <p>%s</p>
          </div>
        </div>
%s
        <p class="blog-cite"><b>Cite this explainer:</b> %s, &quot;%s&quot; (MCQ explainer, updated %s), %s</p>
      </article>
    </div>
  </section>

%s

%s
  <section class="mcq-next" aria-label="Continue exploring">
    <div class="wrap">
      <p class="mcq-next-line">Browse <a href="../topic/%s/">all %s MCQs</a> or <a href="../">every MCQ explainer</a>. Prefer reading? The <a href="../../blog/">Zivo Blog</a> covers study methods and learning science.</p>
    </div>
  </section>
</main>""" % (
        crumbs, esc(item["topic_title"]), esc(difficulty), esc(title),
        hero_answer, meta_line,
        esc(title), esc(item["topic_title"]), esc(core),
        passage_html,
        quiz_html,
        esc(why_heading), esc(core),
        option_section_html,
        esc(how_para1), esc(approach),
        ('<p class="mcq-trap">%s</p>' % esc(trap_para)) if trap_para else "",
        esc(takeaway or "Review the rule in the explanation above and try to state it in your own words."),
        source_html, esc(AUTHOR_NAME), esc(title), esc(date_display), esc(canonical),
        _related_cards(item, catalog),
        _cta_band(item=item),
        esc(item["topic_slug"]), esc(item["topic_title"]),
    )

    return "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, header_html, main, footer_html)


def _render_topic_page(topic: Dict[str, Any], catalog: Dict[str, Any]) -> str:
    prefix = "../../../"
    path = topic["path"]
    canonical = SITE + path
    questions = topic.get("questions") or []
    n = len(questions)
    seo_title = _topic_seo_title(topic)
    description = _topic_description(topic)
    scope = _plain(topic.get("scope_summary") or "")
    h1 = "%s MCQs with answers and explanations" % _plain(topic["title"])
    answer = _plain("%s This page explains %d %s MCQs, each with the correct option, why the other options are wrong and a memory takeaway." % (
        scope, n, topic["title"])) if scope else _plain(
        "This page explains %d %s MCQs, each with the correct option, why the other options are wrong and a memory takeaway." % (n, topic["title"]))
    jsonld = _jsonld_topic(topic, catalog)
    extra_meta = _css_meta(prefix) + (
        '\n<meta property="article:modified_time" content="%s">' % MCQ_DATE_ISO)
    head_html = _head(
        title=seo_title, description=description, canonical_path=path, og_type="website",
        rss_href=prefix + "blog/feed.xml", jsonld=jsonld, extra_meta=extra_meta, prefix=prefix,
    )
    prefix_unused = prefix
    cards = []
    for q in questions:
        href = "../../%s/" % q["slug"]
        cover = "../../%s/cover.svg" % q["slug"]
        excerpt = _trim_words("Answer: %s. %s" % (
            _excerpt_answer(q),
            _plain((q.get("explanation") or {}).get("core") or "")), 155)
        cards.append("""        <article class="blog-card">
          <a class="blog-card-link" href="%s">
            <span class="blog-card-cover"><img src="%s" alt="" width="1200" height="630" loading="lazy" decoding="async"></span>
            <span class="blog-card-body">
              <span class="blog-card-meta"><span class="blog-chip">%s</span><span>%s <span aria-hidden="true">&middot;</span> %s MCQ</span></span>
              <h3>%s</h3>
              <p>%s</p>
              <span class="blog-card-more">Read the explainer <span aria-hidden="true">-&gt;</span></span>
            </span>
          </a>
        </article>""" % (
            esc(href), esc(cover), esc(topic["title"]),
            esc((q.get("difficulty") or "easy").capitalize()), esc((q.get("cognitive") or "recall").capitalize()),
            esc(_plain(q["stem"])), esc(excerpt)))
    subject_title = (topic.get("subject") or {}).get("title") or ""
    related_topics = [t for t in catalog.get("live_topics") or []
                      if t["slug"] != topic["slug"] and t.get("subject_slug") == topic.get("subject_slug")][:5]
    other_topics = related_topics or [t for t in catalog.get("live_topics") or [] if t["slug"] != topic["slug"]][:5]
    topic_links = "".join(
        '<a class="blog-chip" href="../%s/">%s <span aria-hidden="true">-&gt;</span></a>' % (esc(t["slug"]), esc(t["title"]))
        for t in other_topics)
    crumbs = (
        '<nav class="crumbs" aria-label="Breadcrumb"><a href="../../../">Home</a><span>/</span>'
        '<a href="../../">MCQ explainers</a><span>/</span><span aria-current="page">%s</span></nav>'
    ) % esc(topic["title"])
    meta_line = (
        '<p class="blog-meta"><span class="blog-chip">%s</span> '
        '<span>%d explained MCQs</span> <span aria-hidden="true">&middot;</span> '
        '<span>Updated <time datetime="%s">%s</time></span></p>'
    ) % (esc(subject_title or "Exam practice"), n, MCQ_DATE_DAY, esc(MCQ_DATE_DISPLAY))
    study_html = _render_study_content(topic.get("content"))
    main = """<main id="main">
  <section class="page-hero blog-index-hero mcq-hero">
    <div class="wrap">
      %s
      <p class="kicker">MCQ explainers <span aria-hidden="true">&middot;</span> %s</p>
      <h1>%s</h1>
      <div class="answer blog-answer">
        <p class="answer-label">The short answer</p>
        <p>%s</p>
      </div>
      %s
    </div>
  </section>

  %s

  <section class="blog-featured mcq-topic-section" aria-label="%s MCQs">
    <div class="wrap">
      <div class="blog-grid blog-grid-3">
%s
      </div>
    </div>
  </section>

  <section class="mcq-next" aria-label="Related topics">
    <div class="wrap">
      <p class="mcq-next-line">More topics: %s</p>
      <p class="mcq-next-line"><a href="../../">All MCQ explainers</a> <span aria-hidden="true">&middot;</span> <a href="%sblog/">Zivo Blog</a></p>
    </div>
  </section>

%s
</main>""" % (
        crumbs, esc(subject_title or "Practice"), esc(h1), esc(answer), meta_line,
        study_html,
        esc(topic["title"]), "\n".join(cards), topic_links, prefix_unused,
        _cta_band(topic=topic),
    )
    return "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, _site_header(prefix, active="mcq"), main, _site_footer(prefix))


def _render_hub_page(catalog: Dict[str, Any]) -> str:
    prefix = "../"
    stats = mcq_public.catalog_stats(catalog)
    items = catalog.get("items") or []
    live_topics = catalog.get("live_topics") or []
    seo_title = _hub_title()
    description = _hub_description(catalog)
    h1 = "MCQ questions with answers and explanations"
    answer = _plain(
        "Zivo explains %d exam-style MCQs one question at a time, across %d topics and %d subjects. Every question "
        "page gives the correct option, why it is right, why each other option is wrong, a memory takeaway and a "
        "worked note on how the question works." % (stats["items"], stats["topics"], stats["subjects"]))
    jsonld = _jsonld_hub(catalog)
    extra_meta = _css_meta(prefix) + '\n<meta property="article:modified_time" content="%s">' % MCQ_DATE_ISO
    head_html = _head(
        title=seo_title, description=description, canonical_path="/mcq/", og_type="website",
        rss_href=prefix + "blog/feed.xml", jsonld=jsonld, extra_meta=extra_meta, prefix=prefix,
    )
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for t in live_topics:
        groups.setdefault(t.get("subject_slug") or "general", []).append(t)
    subject_sections = []
    for idx, (subject_slug, topics) in enumerate(groups.items()):
        subject_title = (topics[0].get("subject") or {}).get("title") or subject_slug
        cards = []
        for topic in topics:
            qs = topic.get("questions") or []
            qlinks = "".join(
                '<li><a href="./%s/">%s</a></li>' % (esc(q["slug"]), esc(_plain(q["stem"])))
                for q in qs)
            cards.append("""        <article class="mcq-topic-card">
          <p class="mcq-topic-meta">%d %s <span aria-hidden="true">&middot;</span> %s</p>
          <h3><a href="./topic/%s/">%s MCQs with answers</a></h3>
          <p>%s</p>
          <ul class="mcq-topic-list">%s</ul>
          <a class="blog-card-more" href="./topic/%s/">Browse %d MCQs <span aria-hidden="true">-&gt;</span></a>
        </article>""" % (
                len(qs), "MCQ" if len(qs) == 1 else "MCQs", esc(_plain(topic.get("scope_summary") or "")),
                esc(topic["slug"]), esc(topic["title"]), esc(_plain(topic.get("scope_summary") or "")),
                qlinks, esc(topic["slug"]), len(qs)))
        subject_sections.append("""  <section class="blog-category-section mcq-subject-section" id="subject-%s" aria-labelledby="subject-title-%d">
    <div class="wrap">
      <div class="section-head">
        <p class="kicker">Subject</p>
        <h2 id="subject-title-%d">%s</h2>
      </div>
      <div class="mcq-topic-grid">
%s
      </div>
    </div>
  </section>""" % (esc(subject_slug), idx, idx, esc(subject_title), "\n".join(cards)))
    crumbs = (
        '<nav class="crumbs" aria-label="Breadcrumb"><a href="../">Home</a><span>/</span>'
        '<span aria-current="page">MCQ explainers</span></nav>'
    )
    meta_line = (
        '<p class="blog-meta"><span>%d explained MCQs</span> <span aria-hidden="true">&middot;</span> '
        '<span>%d topics</span> <span aria-hidden="true">&middot;</span> '
        '<span>Updated <time datetime="%s">%s</time></span></p>'
    ) % (stats["items"], stats["topics"], MCQ_DATE_DAY, esc(MCQ_DATE_DISPLAY))
    main = """<main id="main">
  <section class="page-hero blog-index-hero mcq-hero">
    <div class="wrap">
      %s
      <p class="kicker">MCQ explainers</p>
      <h1>%s</h1>
      <div class="answer blog-answer">
        <p class="answer-label">The short answer</p>
        <p>%s</p>
      </div>
      %s
    </div>
  </section>

%s

  <section class="mcq-next" aria-label="Continue exploring">
    <div class="wrap">
      <p class="mcq-next-line">Looking for study methods? Read the <a href="../blog/">Zivo Blog</a> or try <a href="%s">how Zivo teaches</a>.</p>
    </div>
  </section>

%s
</main>""" % (
        crumbs, esc(h1), esc(answer), meta_line,
        "\n\n".join(subject_sections),
        esc(prefix + "how-it-works/"),
        _cta_band(),
    )
    return "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, _site_header(prefix, active="mcq"), main, _site_footer(prefix))


# ---------------------------------------------------------------------------
# Sitemap / llms.txt / render_all
# ---------------------------------------------------------------------------

def _sitemap_url(loc_path: str, priority: str, changefreq: str, *, image: Optional[Tuple[str, str, str]] = None) -> List[str]:
    out = [
        "  <url>",
        "    <loc>%s%s</loc>" % (SITE, loc_path),
        "    <lastmod>%s</lastmod>" % MCQ_DATE_DAY,
        "    <changefreq>%s</changefreq>" % changefreq,
        "    <priority>%s</priority>" % priority,
    ]
    if image:
        suffix, title, caption = image
        out += [
            "    <image:image>",
            "      <image:loc>%s%s%s</image:loc>" % (SITE, loc_path, suffix),
            "      <image:title>%s</image:title>" % esc(title),
            "      <image:caption>%s</image:caption>" % esc(caption),
            "    </image:image>",
        ]
    out.append("  </url>")
    return out


def update_sitemap(site_dir: Path, catalog: Dict[str, Any]) -> bool:
    path = Path(site_dir) / "sitemap.xml"
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    managed_re = re.compile(re.escape(SITEMAP_START) + r".*?" + re.escape(SITEMAP_END) + r"\n?", re.S)
    text = managed_re.sub("", text)
    root_tag = re.search(r"<urlset\b[^>]*>", text)
    if root_tag and "xmlns:image=" not in root_tag.group(0):
        tag = root_tag.group(0)
        replacement = tag[:-1] + ' xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
        text = text[:root_tag.start()] + replacement + text[root_tag.end():]
    entries = _sitemap_url("/mcq/", "0.8", "weekly")
    for topic in catalog.get("live_topics") or []:
        entries.extend(_sitemap_url(topic["path"], "0.7", "weekly"))
    for item in catalog.get("items") or []:
        entries.extend(_sitemap_url(
            item["path"], "0.6", "monthly",
            image=("cover.svg", _plain(item["stem"]),
                   _trim_words(_plain((item.get("explanation") or {}).get("core") or item["stem"]), 150)),
        ))
    for doc in mcq_public.source_docs():
        source_path = mcq_public.source_url(doc.get("slug"))
        if source_path:
            entries.extend(_sitemap_url(source_path, "0.5", "monthly"))
    block = "%s\n%s\n%s\n" % (SITEMAP_START, "\n".join(entries), SITEMAP_END)
    if "</urlset>" in text:
        idx = text.rfind("</urlset>")
        text = text[:idx] + block + text[idx:]
    else:
        text = text.rstrip() + "\n" + block
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")
    return True


def update_llms_txt(site_dir: Path, catalog: Dict[str, Any]) -> bool:
    path = Path(site_dir) / "llms.txt"
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    managed_re = re.compile(re.escape(LLMS_START) + r".*?" + re.escape(LLMS_END) + r"\n?", re.S)
    text = managed_re.sub("", text)
    stats = mcq_public.catalog_stats(catalog)
    lines = [
        "## MCQ explainers",
        "",
        "- [MCQ questions with answers and explanations](%s/mcq/): %d exam-style MCQs across %d topics, each with an interactive self-check, the correct answer, why every other option is wrong, a memory takeaway and a worked note on how the question works." % (
            SITE, stats["items"], stats["topics"]),
        "- Every question has its own URL at `%s/mcq/<slug>/` with `Quiz`, `Question`, `BlogPosting` and `BreadcrumbList` JSON-LD; topic hubs live at `%s/mcq/topic/<topic>/`." % (SITE, SITE),
        "",
    ]
    for topic in catalog.get("live_topics") or []:
        lines.append("- [%s MCQs](%s): %s (%d %s)" % (
            topic["title"], SITE + topic["path"], _plain(topic.get("scope_summary") or ""),
            len(topic.get("questions") or []), "question" if len(topic.get("questions") or []) == 1 else "questions"))
    if catalog.get("live_topics"):
        lines.append("")
    for item in catalog.get("items") or []:
        quick = _plain("Answer: %s. %s" % (
            _excerpt_answer(item),
            _plain((item.get("explanation") or {}).get("core") or "")))
        lines.append("- [%s](%s): %s" % (_plain(item["stem"]).replace("|", "/"), SITE + item["path"], quick.replace("|", "/")))
    docs = mcq_public.source_docs()
    if docs:
        lines.extend(["", "### MCQ sources", ""])
        for doc in docs:
            source_path = mcq_public.source_url(doc.get("slug"))
            if not source_path:
                continue
            label = _plain(doc.get("source_label") or doc.get("title") or "").replace("|", "/")
            lines.append("- [%s](%s): source credit %s (%s)" % (
                _plain(doc.get("title") or doc.get("slug") or "").replace("|", "/"), SITE + source_path,
                label, _plain(doc.get("license") or "").replace("|", "/")))
    block = "%s\n%s\n%s\n\n" % (LLMS_START, "\n".join(lines).rstrip(), LLMS_END)
    marker = "## For AI answer engines"
    idx = text.find(marker)
    if idx >= 0:
        text = text[:idx].rstrip() + "\n\n" + block + text[idx:]
    else:
        text = text.rstrip() + "\n\n" + block
    path.write_text(text, encoding="utf-8")
    return True


def public_paths(catalog: Optional[Dict[str, Any]] = None) -> List[str]:
    """Sitemap paths in managed order: hub, topic hubs, question pages, source pages."""
    cat = catalog if catalog is not None else mcq_public.public_catalog(SEED_PATH)
    paths = ["/mcq/"]
    paths.extend(t["path"] for t in cat.get("live_topics") or [])
    paths.extend(q["path"] for q in cat.get("items") or [])
    for doc in mcq_public.source_docs():
        source_path = mcq_public.source_url(doc.get("slug"))
        if source_path:
            paths.append(source_path)
    return paths


def render_all(site_dir: Path = SITE_DIR, seed_path: Path = SEED_PATH) -> Dict[str, Any]:
    site_dir = Path(site_dir)
    seed_path = Path(seed_path)
    catalog = mcq_public.public_catalog(seed_path)
    mcq_dir = site_dir / MCQ_DIR_NAME
    mcq_dir.mkdir(parents=True, exist_ok=True)
    slugs = {q["slug"] for q in catalog["items"]}
    docs = mcq_public.source_docs()
    source_questions: Dict[str, List[Dict[str, Any]]] = {}
    for doc in docs:
        doc_slug = mcq_public.source_slug(doc.get("slug"))
        if doc_slug:
            source_questions[doc_slug] = []
    for item in catalog["items"]:
        info = mcq_public.source_info_for_item(item, docs=docs)
        item["source_info"] = info
        if info.get("slug") in source_questions:
            source_questions[info["slug"]].append(item)
    live_source_slugs = set(source_questions)
    # Remove stale question/topic/source directories from earlier renders.
    for child in list(mcq_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name == "topic":
            live_topics = {t["slug"] for t in catalog["live_topics"]}
            for tdir in list(child.iterdir()):
                if tdir.is_dir() and tdir.name not in live_topics and (tdir / "index.html").is_file():
                    shutil.rmtree(tdir, ignore_errors=True)
        elif child.name == "source":
            for sdir in list(child.iterdir()):
                if sdir.is_dir() and sdir.name not in live_source_slugs and (sdir / "index.html").is_file():
                    shutil.rmtree(sdir, ignore_errors=True)
        elif child.name not in slugs and (child / "index.html").is_file():
            shutil.rmtree(child, ignore_errors=True)
    for item in catalog["items"]:
        qdir = mcq_dir / item["slug"]
        qdir.mkdir(parents=True, exist_ok=True)
        (qdir / "cover.svg").write_text(render_mcq_cover_svg(item), encoding="utf-8")
        (qdir / "index.html").write_text(_render_question_page(item, catalog), encoding="utf-8")
    for topic in catalog["live_topics"]:
        tdir = mcq_dir / "topic" / topic["slug"]
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / "index.html").write_text(_render_topic_page(topic, catalog), encoding="utf-8")
    for doc in docs:
        doc_slug = mcq_public.source_slug(doc.get("slug"))
        if not doc_slug:
            continue
        sdir = mcq_dir / "source" / doc_slug
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "index.html").write_text(
            _render_source_page(doc, catalog, source_questions.get(doc_slug) or []), encoding="utf-8"
        )
    (mcq_dir / "index.html").write_text(_render_hub_page(catalog), encoding="utf-8")
    update_sitemap(site_dir, catalog)
    update_llms_txt(site_dir, catalog)
    return {
        "items": len(catalog["items"]),
        "topics": len(catalog["live_topics"]),
        "sources": len(docs),
        "mcq_dir": str(mcq_dir),
        "paths": public_paths(catalog),
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Generate the Zivo public MCQ explainer pages.")
    ap.add_argument("--site-dir", default=str(SITE_DIR))
    ap.add_argument("--seed", default=str(SEED_PATH))
    args = ap.parse_args()
    result = render_all(Path(args.site_dir), Path(args.seed))
    print("Rendered %d MCQ pages across %d topics into %s" % (
        result["items"], result["topics"], result["mcq_dir"]))
