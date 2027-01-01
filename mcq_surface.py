#!/usr/bin/env python3
"""Render the standalone Zivo MCQ product surface at ``/mcq/``.

Zivo MCQ is its own product in the Zivo family, with one address:

* ``/mcq/`` serves a public editorial landing page to signed-out visitors
  (with a live sample question, the exam shelf, answer-library tie-in and FAQ)
  and the full standalone practice desk to signed-in users and guests.
* ``web/mcq/app.html`` + ``web/mcq/assets/*`` provide the standalone shell.
  The practice desk itself is the same ``prep.js`` / ``prep.css`` room used
  everywhere, mounted without any workspace sidebar or topbar.
* Answers are rendered from ``catalog_seed.json`` so counts, the sample
  question and exam shelf never drift from the live catalog.

The module is intentionally free of request state: ``render_landing`` and
``render_app`` accept plain values so tests and the HTTP handler can call them.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import quote

import mcq_formats
import mcq_public

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web" / "mcq"
SEED_PATH = ROOT / "catalog_seed.json"
ASSET_DIR = WEB_DIR / "assets"

# Public static files under /mcq/assets/. Keys are URL paths, values are
# (filename under web/mcq/assets, content type).
MCQ_ASSETS: Dict[str, Tuple[str, str]] = {
    "/mcq/assets/mcq-landing.css": ("mcq-landing.css", "text/css; charset=utf-8"),
    "/mcq/assets/mcq-app.css": ("mcq-app.css", "text/css; charset=utf-8"),
    "/mcq/assets/mcq-surface.js": ("mcq-surface.js", "application/javascript; charset=utf-8"),
    "/mcq/assets/mcq-coach.css": ("mcq-coach.css", "text/css; charset=utf-8"),
    "/mcq/assets/mcq-coach.js": ("mcq-coach.js", "application/javascript; charset=utf-8"),
}

LETTERS = "ABCDE"


def _esc(value: Any) -> str:
    return html.escape(mcq_public.clean_public_text(value), quote=True)


def _clean(value: Any) -> str:
    return mcq_public.clean_public_text(value)


def _plain_attr(value: Any) -> str:
    return html.escape(mcq_public.clean_public_text(value), quote=True)


def _source_label(item: Dict[str, Any]) -> str:
    source = item.get("source_ref")
    if isinstance(source, dict):
        return _clean(source.get("label") or "")
    return _clean(source or "")


def _seed() -> Dict[str, Any]:
    try:
        raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"subjects": [], "exams": [], "topics": [], "items": []}
    if not isinstance(raw, dict):
        return {"subjects": [], "exams": [], "topics": [], "items": []}
    return raw


def _item_topic(item: Dict[str, Any]) -> str:
    return str(item.get("topic") or "").strip()


def catalog_facts(seed: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Derive the public counts and exam rows shown on the landing page."""
    data = seed if isinstance(seed, dict) else _seed()
    subjects = [s for s in data.get("subjects") or [] if isinstance(s, dict)]
    topics = [t for t in data.get("topics") or [] if isinstance(t, dict)]
    exams = [e for e in data.get("exams") or [] if isinstance(e, dict)]
    items = [i for i in data.get("items") or [] if isinstance(i, dict)]
    subject_slug = {str(t.get("slug") or ""): str(t.get("subject") or "") for t in topics}
    subject_counts: Dict[str, int] = {}
    for item in items:
        sub = subject_slug.get(_item_topic(item), "")
        if sub:
            subject_counts[sub] = subject_counts.get(sub, 0) + 1
    subject_by_slug = {str(s.get("slug") or ""): s for s in subjects}
    topic_counts: Dict[str, int] = {}
    for item in items:
        topic_slug = _item_topic(item)
        if topic_slug:
            topic_counts[topic_slug] = topic_counts.get(topic_slug, 0) + 1
    live_topics = [t for t in topics if topic_counts.get(str(t.get("slug") or ""), 0) > 0]
    subject_topic_counts: Dict[str, int] = {}
    topic_rows: List[Dict[str, Any]] = []
    for topic in live_topics:
        t_slug = str(topic.get("slug") or "")
        sub_slug = str(topic.get("subject") or "")
        count = topic_counts.get(t_slug, 0)
        subject_topic_counts[sub_slug] = subject_topic_counts.get(sub_slug, 0) + 1
        sub = subject_by_slug.get(sub_slug) or {}
        topic_rows.append({
            "slug": t_slug,
            "title": _clean(topic.get("title") or t_slug),
            "subject": _clean(sub.get("title") or sub_slug),
            "count": count,
        })
    subject_rows: List[Dict[str, Any]] = []
    for subject in subjects:
        s_slug = str(subject.get("slug") or "")
        subject_rows.append({
            "slug": s_slug,
            "title": _clean(subject.get("title") or s_slug),
            "count": subject_counts.get(s_slug, 0),
            "topics": subject_topic_counts.get(s_slug, 0),
        })
    rows: List[Dict[str, Any]] = []
    for idx, exam in enumerate(exams, start=1):
        slug = str(exam.get("slug") or "").strip().lower()
        names = [str(x) for x in exam.get("subjects") or [] if str(x) in subject_by_slug]
        count = sum(subject_counts.get(name, 0) for name in names)
        cat = _clean(exam.get("category") or exam.get("kind") or "Exam")
        title = _clean(exam.get("title") or slug)
        rows.append({
            "slug": slug,
            "title": title,
            "category": cat,
            "tone": _tone_for(slug, cat),
            "count": count,
            "subjects": len(names),
            "topics": sum(subject_topic_counts.get(name, 0) for name in names),
            "ordinal": idx,
        })
    return {
        "items": len(items),
        "exams": len(exams),
        "subjects": len(subjects),
        "topics": len(live_topics),
        "exam_rows": rows,
        "subject_rows": subject_rows,
        "topic_rows": topic_rows,
        "subject_slugs": {str(s.get("slug") or ""): subject_counts.get(str(s.get("slug") or ""), 0)
                          for s in subjects},
    }


def _tone_for(slug: str, category: str) -> str:
    cat = (category or "").lower()
    slug = (slug or "").lower()
    if "software" in slug:
        return "blue"
    if "civil" in cat:
        return "blue"
    if "ssc" in cat:
        return "ochre"
    if "bank" in cat:
        return "green"
    if "rail" in cat:
        return "coral"
    if "engine" in cat:
        return "ochre"
    if "medic" in cat:
        return "coral"
    if "entrance" in cat:
        return "ink"
    if "school" in cat:
        return "ochre"
    if "teach" in cat:
        return "green"
    if "defen" in cat:
        return "ink"
    return "blue"


def surface_for(*, authenticated: bool, guest: bool, auth_enabled: bool,
                auth_unconfigured: bool, force_landing: bool = False) -> str:
    """Pick the page served at /mcq/: the standalone app or the public landing."""
    if force_landing:
        return "landing"
    if not auth_enabled:
        return "landing" if auth_unconfigured else "app"
    if authenticated or guest:
        return "app"
    return "landing"


def start_url_for(*, auth_enabled: bool, guest_enabled: bool, auth_unconfigured: bool,
                  next_path: str = "/mcq/") -> str:
    """Where Start practising goes for a signed-out visitor."""
    target = quote(str(next_path or "/mcq/"), safe="")
    if auth_enabled and guest_enabled and not auth_unconfigured:
        return "/auth/guest?next=" + target
    return "/login?next=" + target


def sign_in_url() -> str:
    return "/login?next=%2Fmcq%2F"


def _sample_items(seed: Dict[str, Any]) -> Tuple[Dict[str, Any] | None, Dict[str, Any] | None]:
    items = [i for i in seed.get("items") or [] if isinstance(i, dict)]
    demo = None
    library = None
    for item in items:
        stem = _clean(item.get("stem") or "")
        options = [o for o in item.get("options") or []]
        if not stem or len(options) < 4:
            continue
        if demo is None:
            demo = item
        elif library is None:
            library = item
            break
    if library is None:
        library = demo
    return demo, library


def _item_context(item: Dict[str, Any], seed: Dict[str, Any]) -> Dict[str, Any]:
    topic_slugs = {str(t.get("slug") or ""): t for t in seed.get("topics") or [] if isinstance(t, dict)}
    subject_slugs = {str(s.get("slug") or ""): s for s in seed.get("subjects") or [] if isinstance(s, dict)}
    topic = topic_slugs.get(_item_topic(item), {})
    subject = subject_slugs.get(str(topic.get("subject") or ""), {})
    item = mcq_formats.shuffle_item_options(item)
    options = [str(o) for o in item.get("options") or []]
    indices = mcq_formats.answer_indices(item.get("answer"))
    answer_idx = indices[0] if indices else 0
    if not 0 <= answer_idx < len(options):
        answer_idx = 0
    explanation = item.get("explanation") if isinstance(item.get("explanation"), dict) else {}
    notes = explanation.get("option_notes") if isinstance(explanation.get("option_notes"), list) else []
    slug = str(item.get("slug") or "").strip().lower()
    public_url = ("/site/mcq/%s/" % slug) if slug else "/site/mcq/"
    source_info = mcq_public.source_info_for_item(item)
    source_link = ("/site" + source_info["path"]) if source_info.get("path") else mcq_public.safe_http_url(source_info.get("url"))
    return {
        "stem": _clean(item.get("stem") or ""),
        "options": [_clean(o) for o in options],
        "raw_options": options,
        "answer_idx": answer_idx,
        "core": _clean(explanation.get("core") or ""),
        "takeaway": _clean(explanation.get("takeaway") or ""),
        "notes": [_clean(n) for n in notes],
        "citation": _source_label(item),
        "source_url": source_link,
        "source_title": source_info.get("title") or "",
        "source_credit": source_info.get("license") or source_info.get("credit") or "",
        "topic_title": _clean(topic.get("title") or "Practice"),
        "subject_title": _clean(subject.get("title") or ""),
        "public_url": public_url,
        "slug": slug,
    }


def _stats_html(facts: Dict[str, Any]) -> str:
    cells = [
        '<div class="m-stat-cell is-total"><button type="button" class="m-stat m-stat-total" '
        'data-mcq-breakdown-toggle aria-expanded="false" aria-controls="mcqBreakdown">'
        '<b>%s</b><span>questions available now</span>'
        '<span class="m-stat-more">See breakdown <i aria-hidden="true">+</i></span></button></div>'
        % html.escape(str(facts["items"])),
        '<div class="m-stat-cell"><div class="m-stat"><b>%s</b><span>exams and tracks</span></div></div>'
        % html.escape(str(facts["exams"])),
        '<div class="m-stat-cell"><div class="m-stat"><b>%s</b><span>subjects open</span></div></div>'
        % html.escape(str(facts["subjects"])),
        '<div class="m-stat-cell"><div class="m-stat is-promise"><b>0</b><span>questions asked twice</span></div></div>',
    ]
    return "\n".join(cells)


def _breakdown_rows_html(rows: List[Dict[str, Any]], kind: str, start_url: str) -> str:
    out = []
    for row in rows:
        if kind == "exam":
            meta = "%d questions \u00b7 %d %s \u00b7 %d %s" % (
                int(row["count"]), int(row["subjects"]),
                "subject" if int(row["subjects"]) == 1 else "subjects",
                int(row.get("topics") or 0),
                "topic" if int(row.get("topics") or 0) == 1 else "topics",
            )
        elif kind == "subject":
            meta = "%d questions \u00b7 %d %s" % (
                int(row["count"]), int(row.get("topics") or 0),
                "topic" if int(row.get("topics") or 0) == 1 else "topics",
            )
        else:
            meta = "%d questions \u00b7 %s" % (int(row["count"]), row.get("subject") or "")
        out.append(
            '<a class="m-breakdown-row" href="%s" data-breakdown-kind="%s" data-breakdown-slug="%s">'
            '<span class="m-breakdown-row-main"><b>%s</b><span>%s</span></span>'
            '<span class="m-breakdown-row-go" aria-hidden="true">\u2192</span></a>'
            % (
                _plain_attr(start_url), html.escape(kind), html.escape(str(row.get("slug") or "")),
                _esc(row.get("title") or ""), _esc(meta),
            )
        )
    return "\n".join(out)


def _breakdown_html(facts: Dict[str, Any], start_url: str) -> str:
    live_subject_rows = [r for r in facts["subject_rows"] if int(r.get("count") or 0) > 0]
    columns = [
        ("By exam", "%d exams and tracks" % facts["exams"], _breakdown_rows_html(facts["exam_rows"], "exam", start_url)),
        ("By subject", "%d subjects" % len(live_subject_rows), _breakdown_rows_html(live_subject_rows, "subject", start_url)),
        ("By topic", "%d topics" % facts["topics"], _breakdown_rows_html(facts["topic_rows"], "topic", start_url)),
    ]
    cols = []
    for title, kicker, rows in columns:
        cols.append(
            '<div class="m-breakdown-col">'
            '<div class="m-breakdown-col-head"><span class="m-breakdown-kicker">%s</span><h3>%s</h3></div>'
            '<div class="m-breakdown-list">%s</div></div>'
            % (html.escape(kicker), html.escape(title), rows)
        )
    return (
        '<div class="m-wrap m-breakdown-wrap">'
        '<section class="m-breakdown" id="mcqBreakdown" aria-label="Question breakdown" hidden>'
        '<div class="m-breakdown-head"><div>'
        '<span class="m-breakdown-kicker">%d questions available</span>'
        '<h2>Every question, broken down.</h2>'
        '<p>Tap an exam, subject or topic to start practising. A question can sit in more than one exam.</p>'
        '</div><button class="m-textbtn" type="button" data-mcq-breakdown-close>Hide</button></div>'
        '<div class="m-breakdown-grid">%s</div>'
        '</section></div>'
    ) % (int(facts["items"]), "".join(cols))


def _demo_html(item: Dict[str, Any] | None, seed: Dict[str, Any], start_url: str) -> str:
    if not item:
        return ('<div class="m-demo" id="demo" data-mcq-demo><div class="m-demo-body">'
                '<p class="m-demo-kicker">Sample question</p><h2 class="m-demo-stem">'
                'The first questions are being added right now.</h2></div></div>')
    ctx = _item_context(item, seed)
    options_html = []
    for idx, text in enumerate(ctx["options"]):
        note = ctx["notes"][idx] if idx < len(ctx["notes"]) else ""
        options_html.append(
            '<button type="button" class="m-demo-opt" data-index="%d" data-note="%s">'
            '<span class="m-demo-letter">%s</span>'
            '<span class="m-demo-text">%s</span>'
            '<span class="m-demo-mark" aria-hidden="true"></span>'
            '</button>'
            % (idx, _plain_attr(note), LETTERS[idx] if idx < len(LETTERS) else "?",
               _esc(text))
        )
    answer_letter = LETTERS[ctx["answer_idx"]] if ctx["answer_idx"] < len(LETTERS) else "A"
    return (
        '<div class="m-demo" id="demo" data-mcq-demo data-correct="%d" data-answer-letter="%s" '
        'data-core="%s" data-takeaway="%s" data-citation="%s" data-explainer="%s" '
        'data-source-url="%s" data-start-url="%s">'
        '<div class="m-demo-top">'
        '<span class="m-demo-kicker">Sample question <b>Q.01</b></span>'
        '<span class="m-demo-topic">%s</span>'
        '</div>'
        '<div class="m-demo-body">'
        '<h2 class="m-demo-stem">%s</h2>'
        '<div class="m-demo-options" role="group" aria-label="Sample question options">%s</div>'
        '<p class="m-demo-hint">Click an option to read the answer notes. No sign-in needed.</p>'
        '<div class="m-demo-fb" hidden role="status" aria-live="polite">'
        '<span class="m-demo-fb-kicker">Answer notes</span>'
        '<p class="m-demo-fb-verdict" data-fb-verdict></p>'
        '<p class="m-demo-fb-core" data-fb-core></p>'
        '<p class="m-demo-fb-note" data-fb-note></p>'
        '<div class="m-demo-fb-take"><span>Takeaway</span><p data-fb-takeaway></p></div>'
        '<div class="m-demo-fb-foot"><span data-fb-citation></span>'
        '<span class="m-demo-fb-links"><a data-fb-source href="#" hidden>Read the source <span aria-hidden="true">→</span></a>'
        '<a data-fb-explainer href="%s">Read the full note <span aria-hidden="true">→</span></a></span></div>'
        '<div class="m-demo-actions">'
        '<a class="m-btn is-primary is-sm" href="%s" data-mcq-start>Start your own run <span aria-hidden="true">→</span></a>'
        '<button class="m-textbtn" type="button" data-demo-reset>Try again</button>'
        '</div>'
        '</div>'
        '</div>'
        '<div class="m-demo-foot"><span>One real question from the shelf.</span>'
        '<a href="%s" data-mcq-start>Keep practising <span aria-hidden="true">→</span></a></div>'
        '</div>'
    ) % (
        ctx["answer_idx"], html.escape(answer_letter),
        _plain_attr(ctx["core"]), _plain_attr(ctx["takeaway"]), _plain_attr(ctx["citation"]),
        _plain_attr(ctx["public_url"]), _plain_attr(ctx.get("source_url") or ""), _plain_attr(start_url),
        _esc(ctx["topic_title"]), _esc(ctx["stem"]), "".join(options_html),
        _plain_attr(ctx["public_url"]), _plain_attr(start_url), _plain_attr(start_url),
    )


def _exams_html(facts: Dict[str, Any], start_url: str) -> str:
    rows = []
    for row in facts["exam_rows"]:
        rows.append(
            '<a class="m-exam-row tone-%s" href="%s" data-exam-slug="%s">'
            '<span class="m-exam-no">%02d</span>'
            '<span class="m-exam-main">'
            '<span class="m-exam-cat">%s</span>'
            '<span class="m-exam-title">%s</span>'
            '</span>'
            '<span class="m-exam-side">'
            '<span class="m-exam-count">%d questions</span>'
            '<span class="m-exam-stat">%d %s</span>'
            '</span>'
            '<span class="m-exam-go" aria-hidden="true">→</span>'
            '</a>'
            % (
                html.escape(row["tone"]), _plain_attr(start_url), html.escape(row["slug"]),
                row["ordinal"], _esc(row["category"]), _esc(row["title"]),
                int(row["count"]), int(row["subjects"]), "subject" if int(row["subjects"]) == 1 else "subjects",
            )
        )
    return "\n".join(rows)


def _library_html(item: Dict[str, Any] | None, seed: Dict[str, Any]) -> str:
    if not item:
        return ('<article class="m-lib-card"><span class="m-lib-kicker">From the answer library</span>'
                '<h3>Clear answer notes for every question.</h3>'
                '<div class="m-lib-foot"><span>Zivo answer library</span>'
                '<a href="/site/mcq/">Browse the library <span aria-hidden="true">→</span></a></div></article>')
    ctx = _item_context(item, seed)
    ans_idx = ctx["answer_idx"]
    answer = ctx["options"][ans_idx] if ans_idx < len(ctx["options"]) else ""
    return (
        '<article class="m-lib-card">'
        '<div class="m-lib-top"><span class="m-lib-kicker">From the answer library</span>'
        '<span class="m-lib-tag">Free · Public</span></div>'
        '<h3 class="m-lib-stem">%s</h3>'
        '<div class="m-lib-answer"><span class="m-lib-letter">%s</span>'
        '<span class="m-lib-answer-text">%s</span><b>Correct</b></div>'
        '<p class="m-lib-core">%s</p>'
        '<div class="m-lib-take"><span>Remember</span><p>%s</p></div>'
        '<div class="m-lib-foot"><span>%s</span>'
        '<a href="%s">Read the full note <span aria-hidden="true">→</span></a></div>'
        '</article>'
        % (
            _esc(ctx["stem"]), LETTERS[ans_idx] if ans_idx < len(LETTERS) else "A",
            _esc(answer), _esc(ctx["core"]), _esc(ctx["takeaway"]), _esc(ctx["citation"]),
            _plain_attr(ctx["public_url"]),
        )
    )


def render_landing(*, app_base: str, site_base: str, start_url: str | None = None,
                   sign_in: str | None = None) -> str:
    """Render the public landing page for /mcq/ with live catalog counts."""
    start = start_url or sign_in_url()
    signin = sign_in or sign_in_url()
    seed = _seed()
    facts = catalog_facts(seed)
    demo_item, library_item = _sample_items(seed)
    template = (WEB_DIR / "landing.html").read_text(encoding="utf-8")
    replacements = {
        "{{APP_BASE}}": app_base,
        "{{SITE_BASE}}": site_base,
        "{{MCQ_START_URL}}": _plain_attr(start),
        "{{MCQ_SIGNIN_URL}}": _plain_attr(signin),
        "{{MCQ_ITEM_COUNT}}": str(facts["items"]),
        "{{MCQ_EXAM_COUNT}}": str(facts["exams"]),
        "{{MCQ_SUBJECT_COUNT}}": str(facts["subjects"]),
        "{{MCQ_TOPIC_COUNT}}": str(facts["topics"]),
        "<!--MCQ_DEMO-->": _demo_html(demo_item, seed, start),
        "<!--MCQ_STATS-->": _stats_html(facts),
        "<!--MCQ_BREAKDOWN-->": _breakdown_html(facts, start),
        "<!--MCQ_EXAMS-->": _exams_html(facts, start),
        "<!--MCQ_LIBRARY-->": _library_html(library_item, seed),
    }
    # Insert rendered fragments before resolving tokens so counts inside
    # fragments (and JSON-LD strings) resolve in one pass.
    for key, value in replacements.items():
        if key.startswith("<!--"):
            template = template.replace(key, value)
    for key, value in replacements.items():
        if not key.startswith("<!--"):
            template = template.replace(key, value)
    return template


def render_app(*, app_base: str, site_base: str, current_affairs: bool = False,
               previous_year: bool = False) -> str:
    """Render the standalone practice desk shell (mounts prep.js / prep.css)."""
    template = (WEB_DIR / "app.html").read_text(encoding="utf-8")
    rendered = template.replace("{{APP_BASE}}", app_base).replace("{{SITE_BASE}}", site_base)
    if previous_year:
        rendered = rendered.replace(
            'data-surface="mcq"', 'data-surface="mcq" data-mcq-view="previous-year"', 1
        )
        rendered = rendered.replace(
            "<title>Practice | Zivo MCQ</title>", "<title>Previous year papers | Zivo MCQ</title>", 1
        )
        rendered = rendered.replace(
            '<a href="/mcq/" class="is-current" aria-current="page">Practice</a>',
            '<a href="/mcq/">Practice</a>',
        )
        rendered = rendered.replace(
            '<a href="/mcq/previous-year/">Previous year papers</a>',
            '<a href="/mcq/previous-year/" class="is-current" aria-current="page">Previous year papers</a>',
        )
        fallback = (
            '<div class="prep-home prep-papers-view" id="prepPreviousYear">'
            '<div class="prep-affairs-head"><p class="prep-mast-eyebrow">Previous year papers</p>'
            '<h1 class="page-title prep-title">Previous year question papers, <em>sorted by exam.</em></h1>'
            '<p class="prep-lede">Real question papers collected from the open web, with answer keys matched '
            'question by question. Practise one exam, one year or one full paper.</p>'
            '<button class="prep-btn is-primary" type="button" id="prepPreviousYearStart">'
            'Start previous year practice <span class="prep-btn-arrow">→</span></button></div></div>'
        )
        rendered = re.sub(
            r'<section id="pagePrepare"([^>]*)></section>',
            lambda m: '<section id="pagePrepare"%s>%s</section>' % (m.group(1), fallback),
            rendered,
            count=1,
        )
    if current_affairs:
        rendered = rendered.replace(
            'data-surface="mcq"', 'data-surface="mcq" data-mcq-view="current-affairs"', 1
        )
        rendered = rendered.replace(
            "<title>Practice | Zivo MCQ</title>", "<title>Current affairs | Zivo MCQ</title>", 1
        )
        rendered = rendered.replace(
            '<a href="/mcq/" class="is-current" aria-current="page">Practice</a>',
            '<a href="/mcq/">Practice</a>',
        )
        rendered = rendered.replace(
            '<a href="/mcq/current-affairs/">Current affairs</a>',
            '<a href="/mcq/current-affairs/" class="is-current" aria-current="page">Current affairs</a>',
        )
        fallback = (
            '<div class="prep-home prep-affairs-view" id="prepCurrentAffairs">'
            '<div class="prep-affairs-head"><p class="prep-mast-eyebrow">Current affairs</p>'
            '<h1 class="page-title prep-title">Daily current affairs, <em>kept fresh.</em></h1>'
            '<p class="prep-lede">Only today, yesterday and the day before are shown. '
            'Open the briefing to practise the latest verified questions.</p>'
            '<button class="prep-btn is-primary" type="button" id="prepCurrentAffairsStart">'
            'Start current affairs <span class="prep-btn-arrow">→</span></button></div></div>'
        )
        rendered = re.sub(
            r'<section id="pagePrepare"([^>]*)></section>',
            lambda m: '<section id="pagePrepare"%s>%s</section>' % (m.group(1), fallback),
            rendered,
            count=1,
        )
    return rendered


if __name__ == "__main__":
    print(render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
