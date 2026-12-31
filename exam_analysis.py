#!/usr/bin/env python3
"""Syllabus and previous-year question paper analysis for Indian exams.

This module turns crawled English-medium exam material into study intelligence:

* ``store_syllabus`` parses a syllabus page/PDF into sections, keywords and
  subject hints and stores it in ``catalog.exam_syllabi``.
* ``analyze_exam`` combines active syllabus documents with published
  previous-year papers and items to report year trends, subject and topic
  distribution, question formats and difficulty, recurring question keywords,
  syllabus coverage gaps and a readiness score.
* ``insights_for_exams`` builds compact summaries for the previous-year shelf.
* ``plan_exam_cooking`` enqueues bounded exam-scoped refill tasks so the
  existing MCQ authoring and coverage pipeline cooks fresh exam-style MCQs for
  exams that have scraped papers or syllabi.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import exam_directory
import history_db

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z][a-z0-9]{2,}")
_BULLET_RE = re.compile(r"^\s*(?:[-*•●▪]|\(?[a-zA-Z0-9]{1,3}[\).])\s+")

_STOPWORDS = frozenset((
    "the", "and", "for", "with", "from", "that", "this", "these", "those", "into", "over",
    "under", "about", "which", "what", "when", "where", "who", "whom", "whose", "why", "how",
    "following", "correct", "statement", "statements", "consider", "option", "options",
    "question", "questions", "answer", "answers", "paper", "papers", "year", "years", "exam",
    "exams", "examination", "previous", "question", "given", "above", "below", "select",
    "choose", "code", "using", "based", "regarding", "reference", "respect", "true", "false",
    "only", "not", "all", "none", "one", "two", "three", "four", "five", "more", "most",
    "than", "then", "there", "their", "they", "them", "have", "has", "had", "was", "were",
    "are", "is", "be", "been", "being", "can", "could", "will", "would", "should", "may",
    "also", "such", "other", "others", "each", "every", "some", "any", "both", "either",
    "neither", "between", "among", "through", "during", "after", "before", "while", "where",
    "india", "indian", "class", "cbse", "icse", "upsc", "ssc", "state", "central", "government",
    "prelims", "mains", "marks", "mark", "maximum", "time", "hours", "minute", "minutes",
    "section", "part", "unit", "chapter", "topic", "topics", "syllabus", "total", "number",
    "best", "correctly", "incorrect", "incorrectly", "respect", "above", "below", "following",
))

_SUBJECT_HINTS: Dict[str, Tuple[str, ...]] = {
    "polity": (
        "constitution", "polity", "parliament", "president", "governor", "supreme court", "article",
        "amendment", "fundamental rights", "directive principles", "panchayat", "rajya sabha",
        "lok sabha", "judiciary", "governance", "public policy", "citizenship", "election commission",
    ),
    "history": (
        "history", "ancient", "medieval", "modern", "freedom struggle", "indus", "maurya", "mughal",
        "colonial", "national movement", "art and culture", "heritage", "civilization", "dynasty",
        "revolt", "gandhi", "nehru", "vedic", "buddhism", "jainism",
    ),
    "geography": (
        "geography", "climate", "monsoon", "river", "mountain", "soil", "rainfall", "population",
        "resource", "agriculture", "mineral", "forest", "atmosphere", "ocean", "latitude", "longitude",
        "map", "physical", "drainage", "wildlife", "biodiversity", "earthquake", "cyclone",
    ),
    "economy": (
        "economy", "economics", "gdp", "inflation", "budget", "fiscal", "monetary", "banking",
        "taxation", "gst", "trade", "balance of payments", "poverty", "employment", "agriculture",
        "industry", "infrastructure", "finance", "rbi", "reserve bank", "investment", "capital",
    ),
    "science": (
        "science", "physics", "chemistry", "biology", "cell", "plant", "human body", "atom",
        "molecule", "energy", "motion", "force", "light", "electricity", "magnetism", "reaction",
        "acid", "base", "genetics", "photosynthesis", "ecosystem", "environment", "ecology",
        "health", "nutrition", "disease", "microorganism",
    ),
    "mathematics": (
        "mathematics", "maths", "math", "algebra", "geometry", "trigonometry", "calculus",
        "percentage", "ratio", "proportion", "average", "interest", "profit", "loss", "time",
        "speed", "work", "number system", "probability", "permutation", "combination", "statistics",
        "equation", "matrix", "integral", "derivative", "simplification", "mensuration",
    ),
    "reasoning": (
        "reasoning", "logical", "analogy", "classification", "series", "coding", "decoding",
        "blood relation", "direction", "syllogism", "puzzle", "seating", "ranking", "alphabet",
        "calendar", "clock", "non verbal", "verbal reasoning", "statement conclusion", "assumption",
    ),
    "verbal-ability": (
        "english", "grammar", "comprehension", "reading", "vocabulary", "synonym", "antonym",
        "sentence", "error", "idiom", "phrase", "fill in the blank", "para jumble", "cloze",
        "writing", "communication", "language", "verbal ability", "spotting errors",
    ),
    "programming": (
        "programming", "python", "java", "c programming", "data structures", "algorithms", "code",
        "coding", "linked list", "stack", "queue", "tree", "graph", "recursion", "dynamic programming",
        "object oriented", "compiler", "operating system", "computer networks", "dbms", "sql",
    ),
    "computer-fundamentals": (
        "computer", "fundamentals", "operating system", "network", "database", "dbms", "software",
        "hardware", "memory", "processor", "internet", "cyber", "information technology",
    ),
    "sql": ("sql", "database", "dbms", "query", "table", "join", "index", "transaction", "nosql"),
    "data-structures": (
        "data structure", "array", "linked list", "stack", "queue", "tree", "heap", "graph",
        "hashing", "sorting", "searching", "recursion", "dynamic programming", "complexity",
    ),
    "current-affairs": (
        "current affairs", "current events", "recent", "news", "scheme", "initiative", "summit",
        "appointment", "award", "sports", "budget session", "national", "international",
    ),
}

_SECTION_HEAD_RE = re.compile(
    r"^(?:section|part|unit|paper|subject|discipline|module|topic|area)\b|^\d{1,2}[\.\)]\s+[A-Z]",
    re.I,
)
_GENERIC_SYLLABUS = frozenset((
    "syllabus", "exam", "examination", "paper", "question", "pattern", "marking", "scheme",
    "prelims", "mains", "preliminary", "main", "selection", "process", "overview", "introduction",
    "notice", "official", "website", "download", "pdf", "english", "medium", "total", "marks",
    "duration", "negative", "marking", "section", "part", "unit", "optional", "compulsory",
))


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def _narrow(value: Any, limit: int = 400) -> str:
    text = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    return _WS_RE.sub(" ", text).strip()[: int(limit)]


def _tokens(text: Any) -> List[str]:
    low = str(text or "").lower()
    return [t for t in _TOKEN_RE.findall(low) if t not in _STOPWORDS]


def _top_keywords(text: Any, limit: int = 40) -> List[Dict[str, Any]]:
    counts = Counter(_tokens(text))
    return [{"term": term, "count": int(count)} for term, count in counts.most_common(limit)]


def extract_syllabus_analysis(text: Any) -> Dict[str, Any]:
    """Deterministically parse a syllabus document into sections and hints."""
    raw = _LONG_DASH_RE.sub("-", str(text if text is not None else ""))
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in raw.splitlines()]
    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    def _push() -> None:
        nonlocal current
        if current and (current["items"] or current["title"]):
            current["items"] = current["items"][:25]
            sections.append(current)
        current = None

    for ln in lines:
        if not ln:
            continue
        text_ln = _narrow(ln, 300)
        if not text_ln:
            continue
        word_count = len(text_ln.split())
        looks_heading = (
            word_count <= 12 and len(text_ln) <= 90 and not text_ln.endswith((".", ";"))
            and (
                _SECTION_HEAD_RE.match(text_ln)
                or (text_ln.isupper() and sum(ch.isalpha() for ch in text_ln) >= 4)
                or (text_ln.endswith(":") and word_count <= 8)
            )
        )
        if looks_heading:
            _push()
            title = text_ln.rstrip(":").strip()
            if title.lower() in _GENERIC_SYLLABUS:
                continue
            current = {"title": title[:160], "items": []}
            continue
        if current is None:
            current = {"title": "Syllabus overview", "items": []}
        cleaned = _BULLET_RE.sub("", text_ln).strip()
        if len(cleaned) >= 3:
            current["items"].append(cleaned[:300])
        if len(sections) >= 24:
            break
    _push()
    sections = [s for s in sections if s["items"] or (s["title"] not in ("Syllabus overview", _GENERIC_SYLLABUS))][:24]
    if not sections and raw.strip():
        chunks = [_narrow(p, 300) for p in re.split(r"(?<=[.!?])\s+|\n+", raw) if _narrow(p, 300)]
        sections = [{"title": "Syllabus overview", "items": chunks[:25]}]
    low = raw.lower()
    hints: Dict[str, int] = {}
    for slug, words in _SUBJECT_HINTS.items():
        score = 0
        for keyword in words:
            score += low.count(keyword)
        if score:
            hints[slug] = int(score)
    ordered_hints = dict(sorted(hints.items(), key=lambda kv: (-kv[1], kv[0]))[:10])
    return {
        "sections": sections,
        "keywords": _top_keywords(raw, 40),
        "subject_hints": ordered_hints,
        "word_count": len(raw.split()),
    }


def store_syllabus(conn: Any, *, exam_slug: str, source_url: str, title: str,
                   text: str, language: str = "en") -> Dict[str, Any]:
    """Upsert one English-medium syllabus document and its analysis."""
    clean_exam = str(exam_slug or "").strip().lower()
    clean_url = str(source_url or "").strip()[:600]
    body = str(text or "").strip()
    if not clean_exam or not clean_url or len(body) < 40:
        return {"ok": False, "reason": "empty_syllabus"}
    analysis = extract_syllabus_analysis(body)
    checksum = hashlib.sha256(body.encode("utf-8")).hexdigest()
    title_clean = _narrow(title, 200) or "Syllabus"
    row = conn.execute(
        "INSERT INTO catalog.exam_syllabi (exam_slug, source_url, title, text, sections, keywords, "
        "subject_hints, checksum, language, active, fetched_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, now()) "
        "ON CONFLICT (exam_slug, source_url) DO UPDATE SET title = EXCLUDED.title, text = EXCLUDED.text, "
        "sections = EXCLUDED.sections, keywords = EXCLUDED.keywords, subject_hints = EXCLUDED.subject_hints, "
        "checksum = EXCLUDED.checksum, language = EXCLUDED.language, active = TRUE, fetched_at = now(), "
        "updated_at = now() WHERE catalog.exam_syllabi.checksum IS DISTINCT FROM EXCLUDED.checksum "
        "OR catalog.exam_syllabi.text IS DISTINCT FROM EXCLUDED.text "
        "OR catalog.exam_syllabi.title IS DISTINCT FROM EXCLUDED.title "
        "OR catalog.exam_syllabi.active IS NOT TRUE RETURNING id",
        (
            clean_exam, clean_url, title_clean, body[:60000], _jsonb(analysis["sections"]),
            _jsonb(analysis["keywords"]), _jsonb(analysis["subject_hints"]), checksum,
            "en" if language != "hi" else "en",
        ),
    ).fetchone()
    return {
        "ok": True,
        "stored": bool(row),
        "exam_slug": clean_exam,
        "source_url": clean_url,
        "sections": len(analysis["sections"]),
        "keywords": len(analysis["keywords"]),
        "word_count": analysis["word_count"],
    }


def _json_load(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            parsed = __import__("json").loads(value)
            return parsed if isinstance(parsed, type(fallback)) else fallback
        except Exception:
            return fallback
    return fallback


def _exam_row(conn: Any, exam_slug: str) -> Optional[Dict[str, Any]]:
    clean = str(exam_slug or "").strip().lower()
    if not clean:
        return None
    try:
        row = conn.execute("SELECT * FROM catalog.exam_directory WHERE slug = %s", (clean,)).fetchone()
    except Exception:
        row = None
    if row:
        return exam_directory.row_to_exam(row)
    try:
        erow = conn.execute("SELECT slug, title, category, kind, description FROM catalog.exams WHERE slug = %s", (clean,)).fetchone()
    except Exception:
        erow = None
    if erow:
        group = exam_directory.infer_group(" ".join([str(erow.get("category") or ""), str(erow.get("title") or ""), clean]))
        return {
            "slug": clean, "title": str(erow.get("title") or clean), "category": str(erow.get("category") or ""),
            "kind": str(erow.get("kind") or "exam"), "description": str(erow.get("description") or ""),
            "aliases": [], "subjects": [], "official_domains": [], "language": "en",
            "profile_id": exam_directory.profile_for_group(group or "entrance"), "status": "active",
            "source": "catalog", "priority": 50, "years_back": 4,
        }
    curated = exam_directory.CURATED_BY_SLUG.get(clean)
    return dict(curated) if curated else None


def _readiness(syllabus_sources: int, papers: int, questions: int, years: int,
               missing_subjects: int) -> Dict[str, Any]:
    score = 0
    if syllabus_sources > 0:
        score += 35
    if papers > 0:
        score += 20
    if papers >= 2:
        score += 10
    if years >= 2:
        score += 10
    if questions >= 20:
        score += 15
    elif questions > 0:
        score += 8
    if missing_subjects == 0 and syllabus_sources > 0:
        score += 10
    score = max(0, min(100, score))
    suggestions: List[str] = []
    if syllabus_sources == 0:
        suggestions.append("Crawl an official English syllabus PDF for this exam.")
    if papers == 0:
        suggestions.append("Collect at least one English previous year paper with an answer key.")
    elif questions < 20:
        suggestions.append("Collect more years or paper sets to grow the question pool.")
    if missing_subjects > 0:
        suggestions.append("Add papers for syllabus subjects without questions yet.")
    if score >= 80:
        status = "strong"
    elif score >= 50:
        status = "developing"
    elif score > 0:
        status = "early"
    else:
        status = "empty"
    return {"status": status, "score": score, "suggestions": suggestions[:4]}


def analyze_exam(conn: Any, exam_slug: str) -> Optional[Dict[str, Any]]:
    """Full syllabus and question paper analysis for one exam."""
    exam = _exam_row(conn, exam_slug)
    if not exam:
        return None
    slug = str(exam["slug"])
    paper_rows = conn.execute(
        "SELECT slug, year, status, item_count, question_count, source_url, source_site, answer_key_url, "
        "paper_title, metadata FROM catalog.previous_year_papers WHERE exam_slug = %s "
        "ORDER BY year DESC, id DESC",
        (slug,),
    ).fetchall()
    item_rows = conn.execute(
        "SELECT i.id, i.stem, i.options, i.format, i.difficulty, i.cognitive, i.payload, "
        "t.slug AS topic_slug, t.title AS topic_title, s.slug AS subject_slug, s.title AS subject_title "
        "FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE i.status = 'approved' AND i.source_ref->>'kind' = 'previous_year' "
        "AND i.payload->'previous_year'->>'exam_slug' = %s ORDER BY i.id DESC",
        (slug,),
    ).fetchall()
    syllabus_rows = conn.execute(
        "SELECT id, source_url, title, sections, keywords, subject_hints, checksum, active, fetched_at, "
        "length(text) AS text_chars FROM catalog.exam_syllabi WHERE exam_slug = %s AND active "
        "ORDER BY updated_at DESC, id DESC",
        (slug,),
    ).fetchall()

    published = [r for r in paper_rows if str(r.get("status")) == "published"]
    needs_key = [r for r in paper_rows if str(r.get("status")) == "needs_key"]
    years_count: Counter = Counter()
    papers_by_year: Counter = Counter()
    questions_by_year: Counter = Counter()
    for row in published:
        year = int(row.get("year") or 0)
        years_count[year] += 1
        papers_by_year[year] += 1
        questions_by_year[year] += int(row.get("item_count") or 0)
    year_trend = [
        {"year": str(y), "papers": int(papers_by_year[y]), "questions": int(questions_by_year[y])}
        for y in sorted(papers_by_year, reverse=True)
    ]

    subject_counts: Counter = Counter()
    subject_titles: Dict[str, str] = {}
    topic_counts: Counter = Counter()
    topic_titles: Dict[str, Tuple[str, str]] = {}
    format_counts: Counter = Counter()
    difficulty_counts: Counter = Counter()
    question_tokens: Counter = Counter()
    questions_by_year_items: Counter = Counter()
    for row in item_rows:
        sub_slug = str(row.get("subject_slug") or "")
        sub_title = str(row.get("subject_title") or sub_slug)
        subject_counts[sub_slug] += 1
        subject_titles[sub_slug] = sub_title
        t_slug = str(row.get("topic_slug") or "")
        topic_counts[t_slug] += 1
        topic_titles[t_slug] = (str(row.get("topic_title") or t_slug), sub_title)
        format_counts[str(row.get("format") or "single_best")] += 1
        difficulty_counts[str(row.get("difficulty") or "medium")] += 1
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        pyq = payload.get("previous_year") if isinstance(payload.get("previous_year"), dict) else {}
        try:
            q_year = str(int(pyq.get("year") or 0))
        except (TypeError, ValueError):
            q_year = ""
        if q_year and q_year != "0":
            questions_by_year_items[q_year] += 1
        question_tokens.update(_tokens(str(row.get("stem") or "") + " " + " ".join(
            str(o) for o in (row.get("options") if isinstance(row.get("options"), list) else [])
        )))
    total_questions = sum(subject_counts.values())
    subjects_out = [
        {"slug": slug_key, "title": subject_titles.get(slug_key) or slug_key, "questions": int(count),
         "share": round(count / total_questions, 3) if total_questions else 0.0}
        for slug_key, count in subject_counts.most_common(12)
    ]
    topics_out = [
        {"slug": t_slug, "title": topic_titles.get(t_slug, (t_slug, ""))[0],
         "subject": topic_titles.get(t_slug, ("", ""))[1], "questions": int(count),
         "share": round(count / total_questions, 3) if total_questions else 0.0}
        for t_slug, count in topic_counts.most_common(15) if t_slug
    ]
    formats_out = [
        {"format": fmt, "questions": int(count),
         "share": round(count / total_questions, 3) if total_questions else 0.0}
        for fmt, count in format_counts.most_common()
    ]
    difficulty_out = [
        {"difficulty": level, "questions": int(count),
         "share": round(count / total_questions, 3) if total_questions else 0.0}
        for level, count in difficulty_counts.most_common()
    ]

    syllabus_sections: List[Dict[str, Any]] = []
    syllabus_keywords: Counter = Counter()
    syllabus_hints: Counter = Counter()
    sources = []
    for row in syllabus_rows:
        sources.append({
            "title": str(row.get("title") or "Syllabus"),
            "source_url": str(row.get("source_url") or ""),
            "chars": int(row.get("text_chars") or 0),
            "fetched_at": row.get("fetched_at").isoformat() if hasattr(row.get("fetched_at"), "isoformat") else str(row.get("fetched_at") or ""),
        })
        for section in _json_load(row.get("sections"), []):
            if isinstance(section, dict) and len(syllabus_sections) < 24:
                syllabus_sections.append({
                    "title": _narrow(section.get("title"), 160),
                    "items": [_narrow(i, 240) for i in (section.get("items") or []) if _narrow(i, 240)][:12],
                })
        for kw in _json_load(row.get("keywords"), []):
            if isinstance(kw, dict) and kw.get("term"):
                try:
                    syllabus_keywords[str(kw["term"])] += int(kw.get("count") or 1)
                except (TypeError, ValueError):
                    pass
        hints = _json_load(row.get("subject_hints"), {})
        if isinstance(hints, dict):
            for key, value in hints.items():
                try:
                    syllabus_hints[str(key)] += int(value)
                except (TypeError, ValueError):
                    pass
    syllabus_hint_out = dict(sorted(syllabus_hints.items(), key=lambda kv: (-kv[1], kv[0]))[:10])
    paper_subjects = set(subject_counts)
    missing_subjects = [s for s in syllabus_hint_out if s not in paper_subjects] if syllabus_hint_out else []
    outside_questions = 0
    if syllabus_hint_out:
        outside_questions = sum(count for s, count in subject_counts.items() if s not in syllabus_hint_out)
    # Keyword overlap between syllabus and question text.
    syllabus_top_terms = {kw["term"] for kw in _top_keywords(" ".join(
        " ".join(s.get("items") or []) + " " + str(s.get("title") or "") for s in syllabus_sections
    ), 60)}
    paper_terms = {t for t, _ in question_tokens.most_common(120)}
    keyword_overlap = sorted(syllabus_top_terms & paper_terms)[:20]
    years = sorted(years_count.keys(), reverse=True)
    readiness = _readiness(len(sources), len(published), total_questions, len(years), len(missing_subjects))
    return {
        "ok": True,
        "exam": {
            "slug": slug, "title": exam.get("title") or slug, "category": exam.get("category") or "",
            "kind": exam.get("kind") or "exam", "description": exam.get("description") or "",
            "aliases": exam.get("aliases") or [], "profile_id": exam.get("profile_id") or "",
            "language": "en",
            "blueprint": exam_directory.blueprint_for_slug(conn, slug),
        },
        "papers": {
            "total": len(paper_rows), "published": len(published), "needs_key": len(needs_key),
            "question_total": total_questions, "years": years, "latest_year": years[0] if years else None,
            "year_trend": year_trend,
            "with_answer_key": len([r for r in published if str(r.get("answer_key_url") or "")]),
        },
        "question_paper_analysis": {
            "subjects": subjects_out,
            "topics": topics_out,
            "formats": formats_out,
            "difficulty": difficulty_out,
            "recurring_keywords": [{"term": term, "count": int(count)} for term, count in question_tokens.most_common(25)],
            "total_questions": total_questions,
        },
        "syllabus_analysis": {
            "sources": sources[:8],
            "sections": syllabus_sections,
            "keywords": [{"term": term, "count": int(count)} for term, count in syllabus_keywords.most_common(30)],
            "subject_hints": syllabus_hint_out,
            "match": {
                "covered_topics": [t["slug"] for t in topics_out],
                "syllabus_subjects": list(syllabus_hint_out.keys()),
                "paper_subjects": sorted(paper_subjects),
                "missing_subjects": missing_subjects,
                "questions_outside_syllabus_subjects": int(outside_questions),
                "keyword_overlap": keyword_overlap,
            },
        },
        "readiness": readiness,
    }


def insights_for_exams(conn: Any, exam_slugs: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Compact analysis summaries for the previous-year shelf overview."""
    slugs = [str(s) for s in exam_slugs if str(s or "").strip()]
    if not slugs:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    paper_rows = conn.execute(
        "SELECT exam_slug, count(*) FILTER (WHERE status = 'published')::int AS papers, "
        "COALESCE(sum(item_count) FILTER (WHERE status = 'published'), 0)::int AS questions, "
        "count(DISTINCT year) FILTER (WHERE status = 'published')::int AS years, "
        "max(year) FILTER (WHERE status = 'published') AS latest_year, "
        "count(*) FILTER (WHERE status = 'needs_key')::int AS needs_key "
        "FROM catalog.previous_year_papers WHERE exam_slug = ANY(%s::text[]) GROUP BY exam_slug",
        (slugs,),
    ).fetchall()
    by_exam = {str(r["exam_slug"]): dict(r) for r in paper_rows}
    topic_rows = conn.execute(
        "SELECT i.payload->'previous_year'->>'exam_slug' AS exam_slug, t.slug AS topic_slug, "
        "t.title AS topic_title, s.title AS subject_title, count(*)::int AS c "
        "FROM catalog.items i JOIN catalog.topics t ON t.id = i.topic_id "
        "JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE i.status = 'approved' AND i.source_ref->>'kind' = 'previous_year' "
        "AND i.payload->'previous_year'->>'exam_slug' = ANY(%s::text[]) "
        "GROUP BY 1, 2, 3, 4",
        (slugs,),
    ).fetchall()
    topics_by_exam: Dict[str, List[Dict[str, Any]]] = {}
    subjects_by_exam: Dict[str, Counter] = {}
    for row in topic_rows:
        exam_slug = str(row["exam_slug"] or "")
        topics_by_exam.setdefault(exam_slug, []).append({
            "slug": str(row["topic_slug"]), "title": str(row["topic_title"]),
            "subject": str(row["subject_title"]), "questions": int(row["c"] or 0),
        })
        if not row.get("subject_title") and not row["topic_slug"].startswith("previous-year-"):
            pass
        subjects_by_exam.setdefault(exam_slug, Counter())[str(row["subject_title"] or "")] += int(row["c"] or 0)
    syll_rows = conn.execute(
        "SELECT exam_slug, count(*)::int AS sources FROM catalog.exam_syllabi "
        "WHERE active AND exam_slug = ANY(%s::text[]) GROUP BY exam_slug",
        (slugs,),
    ).fetchall()
    syll_by_exam = {str(r["exam_slug"]): int(r["sources"] or 0) for r in syll_rows}
    stem_rows = conn.execute(
        "SELECT i.payload->'previous_year'->>'exam_slug' AS exam_slug, i.stem, i.options "
        "FROM catalog.items i WHERE i.status = 'approved' AND i.source_ref->>'kind' = 'previous_year' "
        "AND i.payload->'previous_year'->>'exam_slug' = ANY(%s::text[]) ORDER BY i.id DESC LIMIT 8000",
        (slugs,),
    ).fetchall()
    tokens_by_exam: Dict[str, Counter] = {}
    for row in stem_rows:
        exam_slug = str(row["exam_slug"] or "")
        opts = row.get("options") if isinstance(row.get("options"), list) else []
        tokens_by_exam.setdefault(exam_slug, Counter()).update(
            _tokens(str(row.get("stem") or "") + " " + " ".join(str(o) for o in opts))
        )
    for slug in slugs:
        paper = by_exam.get(slug) or {"papers": 0, "questions": 0, "years": 0, "latest_year": None, "needs_key": 0}
        topics = sorted(topics_by_exam.get(slug, []), key=lambda t: (-t["questions"], t["title"]))[:6]
        subs = subjects_by_exam.get(slug) or Counter()
        sub_total = sum(subs.values()) or 1
        subjects = [
            {"title": title, "questions": int(count), "share": round(count / sub_total, 3)}
            for title, count in subs.most_common(6)
        ]
        syllabus_sources = int(syll_by_exam.get(slug, 0))
        questions = int(paper.get("questions") or 0)
        papers = int(paper.get("papers") or 0)
        years = int(paper.get("years") or 0)
        missing = 0
        for src in (subjects_by_exam.get(slug) or {}):
            if src.startswith("Previous Year"):
                missing += 1
        readiness = _readiness(syllabus_sources, papers, questions, years, 0)
        out[slug] = {
            "papers": papers,
            "questions": questions,
            "years": years,
            "latest_year": int(paper["latest_year"]) if paper.get("latest_year") else None,
            "needs_key": int(paper.get("needs_key") or 0),
            "has_syllabus": syllabus_sources > 0,
            "syllabus_sources": syllabus_sources,
            "top_topics": topics,
            "top_subjects": subjects,
            "top_keywords": [{"term": t, "count": int(c)} for t, c in (tokens_by_exam.get(slug) or Counter()).most_common(8)],
            "readiness": readiness,
        }
    return out


def plan_exam_cooking(conn: Any, *, limit: Optional[int] = None) -> Dict[str, Any]:
    """Enqueue bounded exam-scoped refill tasks for exams with scraped material."""
    import catalog_ops
    import catalog_supply

    out: Dict[str, Any] = {"enabled": True, "created": 0, "exams": []}
    if not catalog_supply.supply_enabled():
        out["enabled"] = False
        return out
    cap = _env_int("ZIVO_EXAM_COOK_PER_CYCLE", 1, 0, 10) if limit is None else max(0, int(limit))
    if cap <= 0:
        return out
    cooldown = _env_int("ZIVO_EXAM_COOK_COOLDOWN_SEC", 43200, 300, 14 * 86400)
    max_active = catalog_supply.max_active_tasks()
    active = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.agent_tasks WHERE kind = %s "
        "AND status IN ('queued', 'submitted', 'running')",
        (catalog_supply.REFILL_KIND,),
    ).fetchone()["c"] or 0)
    slots = max(0, max_active - active)
    if slots <= 0:
        out["paused"] = "active_limit"
        return out
    cap = min(cap, slots)
    rows = conn.execute(
        "SELECT ed.slug, ed.title, ed.priority FROM catalog.exam_directory ed "
        "WHERE ed.status = 'active' AND ed.language = 'en' AND ("
        "  EXISTS (SELECT 1 FROM catalog.previous_year_papers p WHERE p.exam_slug = ed.slug AND p.status = 'published') "
        "  OR EXISTS (SELECT 1 FROM catalog.exam_syllabi s WHERE s.exam_slug = ed.slug AND s.active)"
        ") ORDER BY ed.priority DESC, ed.updated_at DESC, ed.id ASC LIMIT 200"
    ).fetchall()
    for row in rows:
        if cap <= 0:
            break
        slug = str(row["slug"])
        dedupe_key = "refill:exam:%s" % slug
        active_task = conn.execute(
            "SELECT id FROM catalog.agent_tasks WHERE dedupe_key = %s "
            "AND status IN ('queued', 'submitted', 'running') LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        if active_task:
            continue
        recent = conn.execute(
            "SELECT status, updated_at, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
            "FROM catalog.agent_tasks WHERE kind = %s AND dedupe_key = %s ORDER BY id DESC LIMIT 1",
            (catalog_supply.REFILL_KIND, dedupe_key),
        ).fetchone()
        if recent:
            try:
                age = float(recent.get("age_sec") or 0.0)
            except (TypeError, ValueError):
                age = 0.0
            if age < cooldown:
                continue
        try:
            catalog_ops.enqueue_task(
                kind=catalog_supply.REFILL_KIND,
                target={
                    "scope": {"kind": "exam", "exam_slug": slug, "title": str(row.get("title") or slug)},
                    "reason": "exam_cooking",
                    "requested": catalog_supply.refill_batch(),
                },
                priority=35,
                dedupe_key=dedupe_key,
                conn=conn,
            )
            out["created"] += 1
            out["exams"].append(slug)
            cap -= 1
        except Exception:
            continue
    return out
