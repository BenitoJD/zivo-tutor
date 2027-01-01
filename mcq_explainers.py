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
import mcq_formats
import mcq_public
import mcq_site

SITE = "{{SITE_BASE}}"
APP = "{{APP_BASE}}"
_SERVABLE_FORMAT_SQL = "(" + ", ".join("'" + fid + "'" for fid in mcq_formats.enabled_format_ids()) + ")"
DATE_LABELS = ("Today", "Yesterday", "Day before yesterday")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")

_ITEM_SELECT = (
    "SELECT i.id, i.fingerprint, i.format, i.stem, i.options, i.answer, i.explanation, "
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
    slug = mcq_public.public_slug_for_row(data, stem=stem, options=options)
    if not slug:
        slug = mcq_public.fallback_slug(stem, options)
    fmt = str(data.get("format") or "single_best").strip().lower() or "single_best"
    answer_raw = data.get("answer")
    kind = mcq_formats.answer_kind(fmt)
    if kind == "numeric":
        pair = mcq_formats.numeric_answer(answer_raw)
        answer: Any = {"value": pair[0], "tolerance": pair[1]} if pair else {"value": 0.0, "tolerance": 0.0}
    elif kind == "multi":
        indices = [idx for idx in mcq_formats.answer_indices(answer_raw) if 0 <= idx < len(options)]
        answer = indices or ([0] if options else [])
    else:
        indices = mcq_formats.answer_indices(answer_raw)
        idx = indices[0] if indices else 0
        if not 0 <= idx < max(1, len(options)):
            idx = 0
        answer = idx
    day = _date_text(data.get("as_of_date")) or _date_text(data.get("created_at"))
    return {
        "id": int(data.get("id") or 0),
        "topic_id": int(data.get("topic_id") or 0),
        "slug": slug,
        "stored_slug": str((payload.get("public_slug") if isinstance(payload, dict) else "") or ""),
        "path": mcq_public.question_url(slug),
        "cover_path": mcq_public.question_url(slug) + "cover.svg",
        "topic_slug": str(data.get("topic_slug") or ""),
        "topic_title": mcq_public.clean_public_text(data.get("topic_title") or "General"),
        "subject_slug": str(data.get("subject_slug") or ""),
        "subject_title": mcq_public.clean_public_text(data.get("subject_title") or ""),
        "scope_summary": mcq_public.clean_public_text(data.get("scope_summary") or ""),
        "stem": stem,
        "format": fmt,
        "options": options,
        "answer": answer,
        "explanation": explanation,
        "payload": payload,
        "passage": str(payload.get("passage") or "") if isinstance(payload, dict) else "",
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
        if item.get("topic_content") and not topic.get("content"):
            topic["content"] = item.get("topic_content")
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
    stored = mcq_public.clean_stored_slug(item.get("stored_slug"))
    if stored and stored == slug:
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
                _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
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
                _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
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
            _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
            "AND i.topic_id = %s AND i.id <> %s ORDER BY i.id DESC LIMIT 6",
            (int(found["topic_id"]), int(found["id"])),
        ).fetchall()
    related = [_item_from_row(r) for r in related_rows or []]
    return found, related


def _load_source_doc(conn: Any, source_ref: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(source_ref, dict):
        return None
    doc_id = source_ref.get("source_doc_id")
    doc_slug = mcq_public.source_slug(source_ref.get("source_doc_slug"))
    try:
        if doc_id not in (None, ""):
            row = conn.execute(
                "SELECT id, slug, topic_id, title, text, source_label, source_url, license, metadata "
                "FROM catalog.source_docs WHERE id = %s AND active",
                (int(doc_id),),
            ).fetchone()
            if row:
                return dict(row)
        if doc_slug:
            row = conn.execute(
                "SELECT id, slug, topic_id, title, text, source_label, source_url, license, metadata "
                "FROM catalog.source_docs WHERE slug = %s AND active",
                (doc_slug,),
            ).fetchone()
            if row:
                return dict(row)
    except Exception:
        return None
    return None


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
    try:
        with history_db._raw_connect("public") as conn:
            doc = _load_source_doc(conn, item.get("source_ref"))
    except Exception:
        doc = None
    item["source_info"] = mcq_public.source_info_for_item(item, doc=doc)
    items = [item] + [r for r in related if r.get("slug") != item.get("slug")]
    catalog = _catalog_from_items(items)
    return _bases(mcq_site._render_question_page(item, catalog), app_base, site_base)


def render_source_page(slug: str, *, app_base: str, site_base: str) -> Optional[str]:
    """Render a readable public source page for any active catalog source document."""
    clean = mcq_public.source_slug(slug)
    if not clean:
        return None
    doc: Optional[Dict[str, Any]] = None
    questions: List[Dict[str, Any]] = []
    try:
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT sd.id, sd.slug, sd.topic_id, sd.title, sd.text, sd.source_label, sd.source_url, "
                "sd.license, sd.metadata, t.slug AS topic_slug, t.title AS topic_title "
                "FROM catalog.source_docs sd JOIN catalog.topics t ON t.id = sd.topic_id "
                "WHERE sd.slug = %s AND sd.active",
                (clean,),
            ).fetchone()
            if row:
                doc = dict(row)
                doc["topic"] = str(doc.get("topic_slug") or "")
                rows = conn.execute(
                    _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
                    "AND (i.source_ref->>'source_doc_slug' = %s OR i.source_ref->>'source_doc_id' = %s) "
                    "ORDER BY i.id DESC LIMIT 60",
                    (clean, str(doc.get("id") or "")),
                ).fetchall()
                questions = [_item_from_row(r) for r in rows or []]
    except Exception:
        doc = None
        questions = []
    if doc is None:
        for entry in mcq_public.source_docs():
            if mcq_public.source_slug(entry.get("slug")) == clean:
                doc = dict(entry)
                break
    if doc is None:
        return None
    topic_slug = str(doc.get("topic_slug") or doc.get("topic") or "")
    topic_title = str(doc.get("topic_title") or "")
    catalog = {
        "topics": {
            topic_slug: {
                "slug": topic_slug,
                "title": topic_title,
                "path": mcq_public.topic_url(topic_slug),
            }
        } if topic_slug else {},
    }
    return _bases(mcq_site._render_source_page(doc, catalog, questions), app_base, site_base)


def render_previous_year_paper_page(slug: str, *, app_base: str, site_base: str) -> Optional[str]:
    """Render a readable paper write-up for any previous-year paper slug."""
    clean = mcq_public.source_slug(slug)
    if not clean:
        return None
    paper: Optional[Dict[str, Any]] = None
    items: List[Dict[str, Any]] = []
    try:
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT slug, exam_slug, exam_title, exam_category, year, paper_title, "
                "item_count, question_count, source_url, source_site, answer_key_url, status "
                "FROM catalog.previous_year_papers WHERE slug = %s",
                (clean,),
            ).fetchone()
            if row:
                paper = dict(row)
                rows = conn.execute(
                    _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
                    "AND (i.payload->'previous_year'->>'paper_slug' = %s OR i.source_ref->>'paper_slug' = %s) "
                    "ORDER BY i.id ASC",
                    (clean, clean),
                ).fetchall()
                for raw_row in rows or []:
                    item = _item_from_row(raw_row)
                    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                    pyq = payload.get("previous_year") if isinstance(payload.get("previous_year"), dict) else {}
                    ref = item.get("source_ref") if isinstance(item.get("source_ref"), dict) else {}
                    item["question_no"] = pyq.get("question_no") if pyq.get("question_no") is not None else ref.get("question_no")
                    items.append(item)
    except Exception:
        paper = None
        items = []
    if paper is None:
        return None

    def _qno(value: Any, fallback: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    indexed = list(enumerate(items, 1))
    indexed.sort(key=lambda pair: (_qno(pair[1].get("question_no"), pair[0]), pair[0]))
    ordered = [item for _idx, item in indexed]
    return _bases(mcq_site._render_paper_page(paper, ordered), app_base, site_base)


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
    content = None
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            _ITEM_SELECT + "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " "
            "AND t.slug = %s ORDER BY i.id DESC LIMIT 100",
            (clean,),
        ).fetchall()
    items = [_item_from_row(r) for r in rows or []]
    if not items:
        return None
    first = items[0]
    try:
        import catalog_content

        with history_db._raw_connect("public") as conn:
            content = catalog_content.get_public_content(conn, first.get("topic_id"))
    except Exception:
        content = None
    for item in items:
        item["topic_content"] = content
    catalog = _catalog_from_items(items)
    topic = catalog["topics"].get(clean)
    if not topic:
        return None
    topic["scope_summary"] = first.get("scope_summary") or ""
    topic["content"] = content
    return _bases(mcq_site._render_topic_page(topic, catalog), app_base, site_base)


def _affairs_archive(params: Optional[Dict[str, Any]] = None
                     ) -> Tuple[str, str, str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    import prep_service

    raw = dict(params) if isinstance(params, dict) else {}
    norm = prep_service._normalize_affairs_filters(raw)
    if not norm.get("period"):
        norm["period"] = "recent"
    start, end, label, today = prep_service._affairs_bounds(norm, default_period="recent")
    where = [
        "i.status = 'approved'",
        "i.format IN " + _SERVABLE_FORMAT_SQL,
        "s.slug = %s",
    ]
    sql_params: List[Any] = [prep_service.CURRENT_AFFAIRS_SUBJECT_SLUG]
    if start:
        where.append("i.as_of_date IS NOT NULL AND i.as_of_date >= %s::date")
        sql_params.append(start)
    if end:
        where.append("i.as_of_date IS NOT NULL AND i.as_of_date <= %s::date")
        sql_params.append(end)
    else:
        where.append("(i.as_of_date IS NULL OR i.as_of_date <= %s::date)")
        sql_params.append(today)
    with history_db._raw_connect("public") as conn:
        rows = conn.execute(
            _ITEM_SELECT + "WHERE " + " AND ".join(where) + " "
            "ORDER BY i.as_of_date DESC NULLS LAST, i.id DESC LIMIT 100",
            tuple(sql_params),
        ).fetchall()
        year_rows = conn.execute(
            "SELECT EXTRACT(YEAR FROM i.as_of_date)::int AS year, count(*)::int AS c "
            "FROM catalog.items i "
            "JOIN catalog.topics t ON t.id = i.topic_id "
            "JOIN catalog.subjects s ON s.id = t.subject_id "
            "WHERE i.status = 'approved' AND i.format IN " + _SERVABLE_FORMAT_SQL + " AND s.slug = %s "
            "AND i.as_of_date IS NOT NULL GROUP BY 1 ORDER BY 1 DESC",
            (prep_service.CURRENT_AFFAIRS_SUBJECT_SLUG,),
        ).fetchall()
    years = [
        {"year": str(int(r["year"])), "count": int(r["c"] or 0)}
        for r in year_rows or [] if r.get("year") is not None
    ]
    return start or "", end or "", label, [_item_from_row(r) for r in rows or []], years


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


def render_current_affairs_page(*, app_base: str, site_base: str,
                                params: Optional[Dict[str, Any]] = None) -> str:
    """Dedicated public current-affairs page with day/week/month/year archive filters."""
    start, end, label, items, years = _affairs_archive(params)
    period = ""
    try:
        import prep_service

        raw = dict(params) if isinstance(params, dict) else {}
        norm = prep_service._normalize_affairs_filters(raw)
        period = norm.get("period") or "recent"
    except Exception:
        period = "recent"
    active_year = str((params or {}).get("year") or "") if isinstance(params, dict) else ""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        day = item.get("date_day") or ""
        groups.setdefault(day, []).append(item)
    ordered_days = sorted(groups.keys(), reverse=True)
    sections: List[str] = []
    for day in ordered_days:
        day_items = groups.get(day) or []
        if not day_items:
            continue
        if period == "recent":
            day_label = _date_label(day, end)
        else:
            day_label = day or "Undated"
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
                blog_site.esc(day_label), blog_site.esc(day_label), blog_site.esc(day),
                "\n".join(cards),
            )
        )
    if not sections:
        sections.append(
            '  <section class="blog-featured mcq-topic-section" aria-label="Current affairs">'
            '<div class="wrap"><div class="answer blog-answer">'
            '<p class="answer-label">Current affairs archive</p>'
            '<p>No current-affairs questions match this time filter yet. '
            'Try another day, week, month or year.</p>'
            '</div></div></section>'
        )
    filter_links = []
    for key, text in (("all", "All time"), ("recent", "Last 3 days"), ("week", "This week"),
                      ("month", "This month"), ("year", "This year")):
        active = period == key and not (key == "year" and active_year)
        filter_links.append(
            '<a class="blog-chip" href="?period=%s"%s>%s</a>'
            % (key, ' style="font-weight:700"' if active else "", blog_site.esc(text))
        )
    year_links = [
        '<a class="blog-chip" href="?period=year&amp;year=%s"%s>%s (%d)</a>'
        % (blog_site.esc(y["year"]), ' style="font-weight:700"' if active_year == y["year"] else "",
           blog_site.esc(y["year"]), int(y["count"]))
        for y in years[:8]
    ]
    filters_html = (
        '<section class="mcq-next" aria-label="Current affairs filters"><div class="wrap">'
        '<p class="mcq-next-line">Browse: %s</p>%s</div></section>'
        % (" ".join(filter_links), ('<p class="mcq-next-line">Years: %s</p>' % " ".join(year_links)) if year_links else "")
    )
    canonical_path = "/mcq/current-affairs/"
    title = "Current Affairs MCQs with answers and explanations | Zivo"
    description = (
        "Current affairs MCQs curated by day, week, month and year with the correct answer, "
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
                "name": "Current affairs MCQs",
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
        '<h2>Take current-affairs practice in Zivo.</h2>'
        '<p>Current-affairs-only practice reaches the full archive by day, week, month or year, '
        'while mixed sets keep only today, yesterday and the day before.</p>'
        '</div><div class="cta-actions">'
        '<a class="btn btn-primary" href="%s/mcq/current-affairs/">Open current affairs</a>'
        '<a class="btn btn-light" href="%s/mcq/">All MCQ practice</a>'
        '</div></div></div></section>'
    ) % (APP, APP)
    if start and end:
        window_copy = "Showing %s (%s to %s)." % (blog_site.esc(label), blog_site.esc(start), blog_site.esc(end))
    else:
        window_copy = "Showing %s. Choose a time filter above to narrow the archive." % blog_site.esc(label)
    main = """<main id="main">
  <section class="page-hero blog-index-hero mcq-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../../">Home</a><span>/</span><a href="../">MCQ explainers</a><span>/</span><span aria-current="page">Current affairs</span></nav>
      <p class="kicker">MCQ explainers <span aria-hidden="true">&middot;</span> Daily news</p>
      <h1>Current affairs MCQs with answers and explanations</h1>
      <div class="answer blog-answer">
        <p class="answer-label">Curated by time</p>
        <p>%s</p>
      </div>
    </div>
  </section>

%s

%s

%s
</main>""" % (window_copy, filters_html, "\n".join(sections), cta)
    page = "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, blog_site._site_header("../../", active="mcq"), main, blog_site._site_footer("../../")
    )
    return _bases(page, app_base, site_base)


def render_previous_year_page(*, app_base: str, site_base: str,
                              params: Optional[Dict[str, Any]] = None) -> str:
    """Public previous-year question papers shelf grouped by exam and year."""
    import prep_service

    raw = dict(params) if isinstance(params, dict) else {}
    clean_params = {}
    for key in ("exam_slug", "exam", "year"):
        val = str(raw.get(key) or "").strip()
        if val:
            clean_params[key] = val
    try:
        data = prep_service.previous_year_overview(clean_params or None)
    except Exception:
        data = {"ok": True, "totals": {"exams": 0, "papers": 0, "questions": 0, "years": 0},
                "exams": [], "papers": [], "items": [], "filters": {}}
    exams = data.get("exams") if isinstance(data.get("exams"), list) else []
    items = data.get("items") if isinstance(data.get("items"), list) else []
    totals = data.get("totals") if isinstance(data.get("totals"), dict) else {}
    active_exam = str(clean_params.get("exam_slug") or clean_params.get("exam") or "")
    active_year = str(clean_params.get("year") or "")
    filter_links = ['<a class="blog-chip" href="./"%s>All exams</a>'
                    % (' style="font-weight:700"' if not active_exam and not active_year else "")]
    for exam in exams[:12]:
        slug = str(exam.get("slug") or "")
        filter_links.append(
            '<a class="blog-chip" href="?exam_slug=%s"%s>%s (%d)</a>'
            % (blog_site.esc(slug), ' style="font-weight:700"' if active_exam == slug else "",
               blog_site.esc(exam.get("title") or slug), int(exam.get("question_count") or 0))
        )
    filters_html = (
        '<section class="mcq-next" aria-label="Previous year paper filters"><div class="wrap">'
        '<p class="mcq-next-line">Browse papers: %s</p></div></section>'
        % " ".join(filter_links)
    )
    sections: List[str] = []
    for exam in exams[:24]:
        cards: List[str] = []
        for item in [it for it in items if str(it.get("exam_slug") or "") == str(exam.get("slug") or "")][:18]:
            slug = str(item.get("slug") or "")
            if not slug:
                continue
            href = "../%s/" % slug
            cards.append(
                '        <article class="blog-card">'
                '<a class="blog-card-link" href="%s">'
                '<span class="blog-card-cover"><img src="../%s/cover.svg" alt="" width="1200" height="630" loading="lazy" decoding="async"></span>'
                '<span class="blog-card-body">'
                '<span class="blog-card-meta"><span class="blog-chip">%s</span><span>%s</span></span>'
                '<h3>%s</h3>'
                '<span class="blog-card-more">Read the explainer <span aria-hidden="true">-&gt;</span></span>'
                '</span></a></article>'
                % (
                    blog_site.esc(href), blog_site.esc(slug),
                    blog_site.esc(item.get("paper_title") or "Previous year paper"),
                    blog_site.esc(item.get("year") or ""),
                    blog_site.esc(mcq_site._plain(item.get("stem") or "")),
                )
            )
        if not cards:
            continue
        year_links = []
        for year_entry in (exam.get("years") or [])[:10]:
            year_links.append(
                '<a class="blog-chip" href="?exam_slug=%s&amp;year=%s">%s (%d questions)</a>'
                % (blog_site.esc(exam.get("slug") or ""), blog_site.esc(year_entry.get("year") or ""),
                   blog_site.esc(year_entry.get("year") or ""), int(year_entry.get("question_count") or 0))
            )
        sections.append(
            '  <section class="blog-featured mcq-topic-section" aria-label="%s previous year papers">'
            '<div class="wrap">'
            '<div class="section-head"><h2>%s previous year papers</h2><p>%d papers, %d questions. %s</p></div>'
            '<div class="blog-grid blog-grid-3">\n%s\n</div>'
            '</div></section>'
            % (
                blog_site.esc(exam.get("title") or ""), blog_site.esc(exam.get("title") or ""),
                int(exam.get("paper_count") or 0), int(exam.get("question_count") or 0),
                " ".join(year_links),
                "\n".join(cards),
            )
        )
    if not sections:
        sections.append(
            '  <section class="blog-featured mcq-topic-section" aria-label="Previous year question papers">'
            '<div class="wrap"><div class="answer blog-answer">'
            '<p class="answer-label">Previous year question papers</p>'
            '<p>No previous year papers match this filter yet. New papers and answer keys are collected '
            'continuously from official exam sources across school boards, competitive exams and entrance tests.</p>'
            '</div></div></section>'
        )
    canonical_path = "/mcq/previous-year/"
    title = "Previous Year Question Papers MCQs with Answers | Zivo"
    description = (
        "Previous year question papers for school boards, competitive exams and entrance tests, "
        "with answer keys, correct answers and explanations."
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
                "about": {"@type": "Thing", "name": "Previous year question papers"},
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
                    {"@type": "ListItem", "position": 3, "name": "Previous year papers", "item": SITE + canonical_path},
                ],
            },
            {
                "@type": "ItemList",
                "@id": SITE + canonical_path + "#list",
                "name": "Previous year question papers",
                "numberOfItems": len(items),
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": idx,
                        "url": SITE + mcq_public.question_url(str(item.get("slug") or "")),
                        "name": mcq_site._plain(item.get("stem") or ""),
                    }
                    for idx, item in enumerate(items[:100], 1) if item.get("slug")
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
        '<section class="blog-cta-section" aria-label="Practise previous year papers">'
        '<div class="wrap"><div class="cta-band blog-cta-band"><div>'
        '<p class="kicker">Practise</p>'
        '<h2>Practise previous year papers in Zivo.</h2>'
        '<p>Pick an exam, a year or a full paper. Every question keeps its official answer, '
        'source paper and explanation.</p>'
        '</div><div class="cta-actions">'
        '<a class="btn btn-primary" href="%s/mcq/previous-year/">Open previous year papers</a>'
        '<a class="btn btn-light" href="%s/mcq/">All MCQ practice</a>'
        '</div></div></div></section>'
    ) % (APP, APP)
    main = """<main id="main">
  <section class="page-hero blog-index-hero mcq-hero">
    <div class="wrap">
      <nav class="crumbs" aria-label="Breadcrumb"><a href="../../">Home</a><span>/</span><a href="../">MCQ explainers</a><span>/</span><span aria-current="page">Previous year papers</span></nav>
      <p class="kicker">MCQ explainers <span aria-hidden="true">&middot;</span> Real exam papers</p>
      <h1>Previous year question papers with answers</h1>
      <div class="answer blog-answer">
        <p class="answer-label">Collected from official papers</p>
        <p>%d exams, %d papers and %d MCQs ready to practise across %d years.</p>
      </div>
    </div>
  </section>

%s

%s

%s
</main>""" % (
        int(totals.get("exams") or 0), int(totals.get("papers") or 0),
        int(totals.get("questions") or 0), int(totals.get("years") or 0),
        filters_html, "\n".join(sections), cta,
    )
    page = "%s\n<body class=\"mcq-public\">\n<a class=\"skip\" href=\"#main\">Skip to content</a>\n%s\n\n%s\n\n%s\n<script src=\"../../assets/mcq.js\" defer></script>\n</body>\n</html>\n" % (
        head_html, blog_site._site_header("../../", active="mcq"), main, blog_site._site_footer("../../")
    )
    return _bases(page, app_base, site_base)
