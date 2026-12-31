#!/usr/bin/env python3
"""Dynamic public explainer ("blog") pages for every approved catalog MCQ.

Static pages under ``site/mcq/`` only cover the curated ``catalog_seed.json``
questions. Catalog refills and daily current-affairs items live in PostgreSQL,
so this module renders the same public explainer page (with BlogPosting + Quiz
JSON-LD) from the live catalog whenever a static page is not present. It also
renders a dedicated public current-affairs page for today and the two days
before.
"""
from __future__ import annotations

import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import blog_site
import history_db
import mcq_public
import mcq_site

SITE = "{{SITE_BASE}}"
APP = "{{APP_BASE}}"
DATE_LABELS = ("Today", "Yesterday", "Day before yesterday")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")

_ITEM_SELECT = (
    "SELECT i.id, i.fingerprint, i.stem, i.options, i.answer_idx, i.explanation, "
    "i.payload, i.difficulty, i.cognitive, i.source_ref, i.as_of_date, i.created_at, "
    "i.topic_id, t.slug AS topic_slug, t.title AS topic_title, t.scope_summary, "
    "s.slug AS subject_slug, s.title AS subject_title "
    "FROM catalog.items i "
    "JOIN catalog.topics t ON t.id = i.topic_id "
    "JOIN catalog.subjects s ON s.id = t.subject_id "
)


def _json_value(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, type(fallback)) else fallback
        except ValueError:
            return fallback
    return fallback


def _date_text(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return str(value.isoformat())[:10]
    text = str(value).strip()[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


def _item_from_row(row: Any) -> Dict[str, Any]:
    data = dict(row)
    options = [str(o) for o in _json_value(data.get("options"), [])]
    explanation = _json_value(data.get("explanation"), {})
    payload = _json_value(data.get("payload"), {})
    source_ref = _json_value(data.get("source_ref"), {})
    stem = str(data.get("stem") or "")
    slug = mcq_public.slug_for_item(stem, options)
    if not slug:
        slug = mcq_public.fallback_slug(stem, options)
    try:
        answer_idx = int(data.get("answer_idx"))
    except (TypeError, ValueError):
        answer_idx = 0
    if not 0 <= answer_idx < max(1, len(options)):
        answer_idx = 0
    day = _date_text(data.get("as_of_date")) or _date_text(data.get("created_at"))
    return {
        "id": int(data.get("id") or 0),
        "topic_id": int(data.get("topic_id") or 0),
        "slug": slug,
        "path": mcq_public.question_url(slug),
        "cover_path": mcq_public.question_url(slug) + "cover.svg",
        "topic_slug": str(data.get("topic_slug") or ""),
        "topic_title": mcq_public.clean_public_text(data.get("topic_title") or "General"),
        "subject_slug": str(data.get("subject_slug") or ""),
        "subject_title": mcq_public.clean_public_text(data.get("subject_title") or ""),
        "scope_summary": mcq_public.clean_public_text(data.get("scope_summary") or ""),
        "stem": stem,
        "options": options,
        "answer_idx": answer_idx,
        "explanation": explanation,
        "payload": payload,
        "source_ref": source_ref,
        "difficulty": str(data.get("difficulty") or "medium"),
        "cognitive": str(data.get("cognitive") or "recall"),
        "date_day": day,
    }


def _catalog_from_items(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    topics: Dict[str, Dict[str, Any]] = {}
    by_slug: Dict[str, Dict[str, Any]] = {}
    unique: List[Dict[str, Any]] = []
    for item in items:
        slug = item.get("slug") or ""
        if not slug or slug in by_slug:
            continue
        by_slug[slug] = item
        unique.append(item)
        tslug = item.get("topic_slug") or ""
        if not tslug:
            continue
        topic = topics.get(tslug)
        if topic is None:
            subject = {
                "slug": item.get("subject_slug") or "",
                "title": item.get("subject_title") or "",
            }
            topic = {
                "slug": tslug,
                "title": item.get("topic_title") or tslug,
                "scope_summary": item.get("scope_summary") or "",
                "subject": subject,
                "subject_slug": subject["slug"],
                "subject_title": subject["title"],
                "path": mcq_public.topic_url(tslug),
                "questions": [],
            }
            topics[tslug] = topic
        if item not in topic["questions"]:
            topic["questions"].append(item)
    live_topics = [t for t in topics.values() if t.get("questions")]
    return {
        "subjects": {
            (it.get("subject_slug") or ""): {
                "slug": it.get("subject_slug") or "",
                "title": it.get("subject_title") or "",
            }
            for it in unique if it.get("subject_slug")
        },
        "topics": topics,
        "live_topics": live_topics,
        "items": unique,
        "by_slug": by_slug,
        "by_fp": {},
    }


def _slug_matches(item: Dict[str, Any], slug: str) -> bool:
    if item.get("slug") == slug:
        return True
    curated = mcq_public.slug_for_item(item.get("stem"), item.get("options"))
    return bool(curated and curated == slug)


def _find_item_with_related(slug: str) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    clean = str(slug or "").strip().lower()
    if not _SLUG_RE.fullmatch(clean):
        return None
    suffix = clean.rsplit("-", 1)[-1]
    found: Optional[Dict[str, Any]] = None
    with history_db._raw_connect("public") as conn:
        if re.fullmatch(r"[0-9a-f]{8}", suffix):
            rows = conn.execute(
                _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format = 'single_best' "
                "AND i.fingerprint LIKE %s ORDER BY i.id DESC LIMIT 50",
                (suffix + "%",),
            ).fetchall()
            for row in rows or []:
                item = _item_from_row(row)
                if _slug_matches(item, clean):
                    found = item
                    break
        if found is None:
            rows = conn.execute(
                _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format = 'single_best' "
                "ORDER BY i.id DESC LIMIT 3000"
            ).fetchall()
            for row in rows or []:
                item = _item_from_row(row)
                if _slug_matches(item, clean):
                    found = item
                    break
        if found is None:
            return None
        related_rows = conn.execute(
            _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format = 'single_best' "
            "AND i.topic_id = %s AND i.id <> %s ORDER BY i.id DESC LIMIT 6",
            (int(found["topic_id"]), int(found["id"])),
        ).fetchall()
    related = [_item_from_row(r) for r in related_rows or []]
    return found, related


def _bases(html: str, app_base: str, site_base: str) -> str:
    return (
        str(html)
        .replace("{{APP_BASE}}", str(app_base or "").rstrip("/"))
        .replace("{{SITE_BASE}}", str(site_base or "").rstrip("/"))
    )


def render_item_page(slug: str, *, app_base: str, site_base: str) -> Optional[str]:
    """Render a public explainer/blog page for any approved catalog item slug."""
    found = _find_item_with_related(slug)
    if not found:
        return None
    item, related = found
    items = [item] + [r for r in related if r.get("slug") != item.get("slug")]
    catalog = _catalog_from_items(items)
    return _bases(mcq_site._render_question_page(item, catalog), app_base, site_base)


def render_item_cover(slug: str, *, app_base: str, site_base: str) -> Optional[str]:
    """Render the deterministic 1200x630 SVG cover for a catalog item."""
    found = _find_item_with_related(slug)
    if not found:
        return None
    item, _related = found
    return _bases(mcq_site.render_mcq_cover_svg(item), app_base, site_base)


def render_topic_page(topic_slug: str, *, app_base: str, site_base: str) -> Optional[str]:
    """Render a topic hub for catalog topics that have no static seed page."""
    clean = str(topic_slug or "").strip().lower()
    if not _SLUG_RE.fullmatch(clean):
        return None
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format = 'single_best' "
            "AND t.slug = %s ORDER BY i.id DESC LIMIT 100",
            (clean,),
        ).fetchall()
    items = [_item_from_row(r) for r in rows or []]
    if not items:
        return None
    first = items[0]
    catalog = _catalog_from_items(items)
    topic = catalog["topics"].get(clean)
    if not topic:
        return None
    topic["scope_summary"] = first.get("scope_summary") or ""
    return _bases(mcq_site._render_topic_page(topic, catalog), app_base, site_base)


def _fresh_affairs_items() -> Tuple[str, str, List[Dict[str, Any]]]:
    import prep_service

    start, end = prep_service._current_affairs_window()
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format = 'single_best' "
            "AND s.slug = %s AND i.as_of_date IS NOT NULL "
            "AND i.as_of_date BETWEEN %s::date AND %s::date "
            "ORDER BY i.as_of_date DESC, i.id DESC LIMIT 100",
            (prep_service.CURRENT_AFFAIRS_SUBJECT_SLUG, start, end),
        ).fetchall()
    return start, end, [_item_from_row(r) for r in rows or []]


def _date_label(day_text: str, end_text: str) -> str:
    try:
        day = datetime.date.fromisoformat(day_text)
        end = datetime.date.fromisoformat(end_text)
    except ValueError:
        return day_text
    offset = (end - day).days
    if 0 <= offset < len(DATE_LABELS):
        return DATE_LABELS[offset]
    return day_text


def render_current_affairs_page(*, app_base: str, site_base: str) -> str:
    """Dedicated public current-affairs page for today, yesterday and the day before."""
    start, end, items = _fresh_affairs_items()
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        day = item.get("date_day") or ""
        groups.setdefault(day, []).append(item)
    ordered_days: List[str] = []
    try:
        end_day = datetime.date.fromisoformat(end)
        for offset in range(3):
            ordered_days.append((end_day - datetime.timedelta(days=offset)).isoformat())
    except ValueError:
        ordered_days = sorted(groups.keys(), reverse=True)
    sections: List[str] = []
    for day in ordered_days:
        day_items = groups.get(day) or []
        if not day_items:
            continue
        label = _date_label(day, end)
        cards: List[str] = []
        for item in day_items:
            slug = item.get("slug") or ""
            href = "../%s/" % slug if slug else "../"
            cover = "../%s/cover.svg" % slug if slug else "../../assets/og-image.png"
            excerpt = mcq_site._trim_words(
                mcq_site._plain((item.get("explanation") or {}).get("core") or ""), 170
            )
            cards.append(
                '        <article class="blog-card">'
                '<a class="blog-card-link" href="%s">'
                '<span class="blog-card-cover"><img src="%s" alt="" width="1200" height="630" loading="lazy" decoding="async"></span>'
                '<span class="blog-card-body">'
                '<span class="blog-card-meta"><span class="blog-chip">%s</span><span>%s</span></span>'
                '<h3>%s</h3><p>%s</p>'
                '<span class="blog-card-more">Read the explainer <span aria-hidden="true">-&gt;</span></span>'
                '</span></a></article>'
                % (
                    blog_site.esc(href), blog_site.esc(cover),
                    blog_site.esc(item.get("topic_title") or "Current affairs"),
                    blog_site.esc(item.get("difficulty") or "medium"),
                    blog_site.esc(mcq_site._plain(item.get("stem") or "")),
                    blog_site.esc(excerpt),
                )
            )
        sections.append(
            '  <section class="blog-featured mcq-topic-section" aria-label="%s current affairs">'
            '<div class="wrap">'
            '<div class="section-head"><h2>%s</h2><p>%s</p></div>'
            '<div class="blog-grid blog-grid-3">\n%s\n</div>'
            '</div></section>'
            % (
                blog_site.esc(label), blog_site.esc(label), blog_site.esc(day),
                "\n".join(cards),
            )
        )
    if not sections:
        sections.append(
            '  <section class="blog-featured mcq-topic-section" aria-label="Current affairs">'
            '<div class="wrap"><div class="answer blog-answer">'
            '<p class="answer-label">Fresh current affairs</p>'
            '<p>No fresh current-affairs questions are published yet for today, yesterday or the day before. '
            'New verified questions appear here as soon as they are ready.</p>'
            '</div></div></section>'
        )
    canonical_path = "/mcq/current-affairs/"
    title = "Current Affairs MCQs with answers and explanations | Zivo"
    description = (
        "Fresh daily current affairs MCQs from today, yesterday and the day before, with the correct answer, "
        "option-by-option explanations and a memory takeaway."
    )
    jsonld = {
        "@context": "https://schema.org",
        "@graph": blog_site._organization_nodes() + [
            {
                "@type": "CollectionPage",
                "@id": SITE + canonical_path,
                "url": SITE + canonical_path,
                "name": title,
                "description": description,
                "isPartOf": {"@id": SITE + "/mcq/#collection"},
                "about": {"@type": "Thing", "name": "Current affairs"},
                "inLanguage": "en",
                "breadcrumb": {"@id": SITE + canonical_path + "#breadcrumb"},
                "mainEntity": {"@id": SITE + canonical_path + "#list"},
            },
            {
                "@type": "BreadcrumbList",
                "@id": SITE + canonical_path + "#breadcrumb",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Zivo", "item": SITE + "/"},
                    {"@type": "ListItem", "position": 2, "name": "MCQ explainers", "item": SITE + "/mcq/"},
                    {"@type": "ListItem", "position": 3, "name": "Current affairs", "item": SITE + canonical_path},
                ],
            },
            {
                "@type": "ItemList",
                "@id": SITE + canonical_path + "#list",
                "name": "Fresh current affairs MCQs",
                "numberOfItems": len(items),
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": idx,
                        "url": SITE + (item.get("path") or ""),
                        "name": mcq_site._plain(item.get("stem") or ""),
                    }
                    for idx, item in enumerate(items[:100], 1)
                ],
            },
        ],
    }
    extra_meta = mcq_site._css_meta("../../") + (
        '\n<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="../../llms.txt">'
    )
    head_html = blog_site._head(
        title=title,
        description=description,
        canonical_path=canonical_path,
        og_type="website",
        rss_href="../../blog/feed.xml",
        jsonld=jsonld,
        extra_meta=extra_meta,
        prefix="../../",
    )
    cta = (
        '<section class="blog-cta-section" aria-label="Practise current affairs">'
        '<div class="wrap"><div class="cta-band blog-cta-band"><div>'
        '<p class="kicker">Practise</p>'
        '<h2>Try today\'s current affairs in Zivo.</h2>'
        '<p>Only today, yesterday and the day before are served in current-affairs practice '
        'and mixed sets, so the news stays fresh.</p>'
        '</div><div class="cta-actions">'
        '<a class="btn btn-primary" href="%s/mcq/current-affairs/">Open current affairs</a>'
        '<a class="btn btn-light" href="%s/mcq/">All MCQ practice</a>'
        '</div></div></div></section>'
    ) % (APP, APP)
    main = """<main id="main">
  <section class="page-hero blog-index-hero mcq-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../../">Home</a><span>/</span><a href="../">MCQ explainers</a><span>/</span><span aria-current="page">Current affairs</span></nav>
      <p class="kicker">MCQ explainers <span aria-hidden="true">&middot;</span> Daily news</p>
      <h1>Current affairs MCQs with answers and explanations</h1>
      <div class="answer blog-answer">
        <p class="answer-label">Fresh window</p>
        <p>Showing verified current-affairs questions from today, yesterday and the day before (%s to %s). Older editions leave the pool automatically.</p>
      </div>
    </div>
  </section>

%s

%s
</main>""" % (blog_site.esc(start), blog_site.esc(end), "\n".join(sections), cta)
    page = "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, blog_site._site_header("../../", active="mcq"), main, blog_site._site_footer("../../")
    )
    return _bases(page, app_base, site_base)
