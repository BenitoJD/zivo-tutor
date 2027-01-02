#!/usr/bin/env python3
"""Keyless web research fallback for the MCQ catalog agents.

Two jobs:

* Source supply: when a topic has no active source documents or its source is
  too thin to support questions, the refill agent searches trusted public web
  sources, reads the strongest pages and stores a dated ``catalog.source_docs``
  document so the normal coverage points, authoring and grounding gates run on
  real evidence instead of failing with ``no_sources``.
* Verification evidence: the final correctness verifier receives the source
  chunk plus optional trusted web evidence for the exact questions being
  checked, so answer keys, explanations and stems are validated against real
  facts, not only the authoring chunk.

Only trusted reference, academic, government, exam-board and established news
sources are accepted. Quiz dumps, answer-key sites, social media and unknown
blogs are filtered out before reading or storing anything.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import flags
import history_db

DEFAULT_MAX_PAGES = 4
DEFAULT_TOTAL_CHARS = 6000
DEFAULT_MIN_CHARS = 450
DEFAULT_PAGE_CHARS = 2200
DEFAULT_SEARCH_COUNT = 12
DEFAULT_MAX_PER_DOMAIN = 2
DEFAULT_FETCH_WORKERS = 6

# Trusted reference, academic, official and established exam-prep families for
# static subjects. Current-affairs news sources are also accepted through the
# shared allowlist in catalog_news.
TRUSTED_SOURCE_DOMAINS = (
    # General reference and open courseware
    "wikipedia.org", "britannica.com", "openstax.org", "khanacademy.org", "ocw.mit.edu",
    "mit.edu", "stanford.edu", "harvard.edu", "coursera.org", "edx.org",
    "nptel.ac.in", "swayam.gov.in", "olympiads.hbcse.tifr.res.in",
    # Indian school boards and official bodies
    "ncert.nic.in", "cbse.gov.in", "cbseacademic.nic.in", "nta.ac.in", "ugc.gov.in",
    "aicte-india.org", "isro.gov.in", "drdo.gov.in", "barc.gov.in", "rbi.org.in",
    "sebi.gov.in", "finmin.gov.in", "pib.gov.in", "india.gov.in", "mea.gov.in",
    "mha.gov.in", "mod.gov.in", "sci.gov.in", "supremecourt.gov.in", "sansad.in",
    "loksabha.nic.in", "rajyasabha.nic.in", "niti.gov.in", "health.gov.in",
    "education.gov.in", "commerce.gov.in", "fao.org", "who.int", "un.org",
    "unicef.org", "worldbank.org", "imf.org", "wto.org", "oecd.org", "unep.org",
    "undp.org",
    # Established education and exam-prep desks
    "geeksforgeeks.org", "tutorialspoint.com", "w3schools.com", "developer.mozilla.org",
    "python.org", "docs.python.org", "postgresql.org", "mysql.com", "oracle.com",
    "drishtiias.com", "clearias.com", "gktoday.in", "vajiramandravi.com", "insightsias.com",
    # Established news and wire services
    "thehindu.com", "indianexpress.com", "hindustantimes.com", "timesofindia.indiatimes.com",
    "economictimes.indiatimes.com", "livemint.com", "business-standard.com", "theprint.in",
    "theweek.in", "indiatoday.in", "ndtv.com", "news18.com", "zeenews.india.com",
    "deccanherald.com", "telegraphindia.com", "tribuneindia.com", "thefederal.com",
    "scroll.in", "downtoearth.org.in", "bbc.com", "bbc.co.uk", "reuters.com",
    "apnews.com", "aljazeera.com", "theguardian.com", "nytimes.com", "economist.com",
    "dw.com", "france24.com", "cnbc.com",
)
TRUSTED_SOURCE_SUFFIXES = (
    ".gov", ".gov.in", ".gov.uk", ".nic.in", ".edu", ".edu.in", ".ac.in", ".ac.uk",
    ".mil", ".int",
)
_BLOCKED_DOMAIN_PARTS = (
    "quiz", "mcq", "answer-key", "answerkey", "mock-test", "exam-dump", "sanfoundry",
    "examveda", "toppr", "vedantu", "testbook", "adda247", "gradeup", "byjus",
    "facebook.com", "instagram.com", "twitter.com", "x.com", "tiktok.com",
    "youtube.com", "reddit.com", "quora.com", "pinterest.com", "scribd.com",
)
_QUIZ_SEGMENTS = frozenset((
    "quiz", "quizzes", "mcq", "mcqs", "answer-key", "answer-keys", "answerkey",
    "mock-test", "mock-tests", "question-paper", "question-papers",
))
_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9]{4,}", re.I)
_STOP_WORDS = frozenset((
    "which", "following", "correct", "about", "above", "below", "given", "statement",
    "statements", "option", "options", "question", "answer", "explain", "explains",
    "most", "best", "used", "using", "with", "from", "that", "this", "these", "those",
    "into", "than", "then", "when", "where", "what", "will", "would", "should", "could",
    "have", "has", "had", "been", "being", "were", "was", "are", "the", "and", "for",
))


class ResearchError(RuntimeError):
    """Web research failure shaped for the catalog durable task queue."""

    code = "web_research_failed"
    terminal = False

    def __init__(self, message: str, *, code: Optional[str] = None, terminal: bool = False):
        super().__init__(message)
        if code:
            self.code = code
        self.terminal = bool(terminal)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def web_research_enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_WEB_RESEARCH", False)


def max_pages() -> int:
    return _env_int("ZIVO_CATALOG_WEB_RESEARCH_PAGES", DEFAULT_MAX_PAGES, 1, 8)


def total_chars() -> int:
    return _env_int("ZIVO_CATALOG_WEB_RESEARCH_CHARS", DEFAULT_TOTAL_CHARS, 1500, 12000)


def min_chars() -> int:
    return _env_int("ZIVO_CATALOG_WEB_RESEARCH_MIN_CHARS", DEFAULT_MIN_CHARS, 120, 4000)


def _dash_clean(value: Any) -> str:
    return _DASH_RE.sub("-", str(value if value is not None else ""))


def _clean_text(value: Any, limit: Optional[int] = None) -> str:
    text = _WS_RE.sub(" ", _dash_clean(value)).strip()
    if limit and len(text) > int(limit):
        text = text[: int(limit) - 1].rstrip() + "..."
    return text


def _host(url: str) -> str:
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower().strip(".")
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _blocked_host(host: str) -> bool:
    if not host:
        return True
    if host in ("localhost",) or host.endswith(".local") or host.replace(".", "").isdigit():
        return True
    return any(part in host for part in _BLOCKED_DOMAIN_PARTS)


def trusted_source(url: str) -> bool:
    """True when the URL is a readable trusted source for catalog evidence."""
    try:
        parts = urlsplit(str(url or "").strip())
    except Exception:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = _host(url)
    if not host or _blocked_host(host):
        return False
    allowed = any(host == d or host.endswith("." + d) for d in TRUSTED_SOURCE_DOMAINS)
    if not allowed:
        if not host.endswith(TRUSTED_SOURCE_SUFFIXES):
            return False
        try:
            import catalog_news

            allowed = catalog_news.trusted_url(url)
        except Exception:
            allowed = True
    if not allowed:
        return False
    segments = [seg for seg in parts.path.lower().split("/") if seg]
    if any(seg in _QUIZ_SEGMENTS or "quiz" in seg or "answer-key" in seg for seg in segments):
        return False
    if not segments:
        return False
    return True


def _search_web(query: str, count: int) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    import web_research

    try:
        results, engine, errors = web_research.search_web(query, count=count)
        return list(results or []), str(engine or ""), [str(e) for e in (errors or []) if e]
    except Exception as exc:
        return [], "", [str(exc)[:160]]


def _clean_url(url: Any) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        import web_research

        cleaned = getattr(web_research, "_clean_result_url", None)
        if callable(cleaned):
            text = str(cleaned(text) or "")
    except Exception:
        pass
    return text


def _topic_query(topic: Dict[str, Any]) -> str:
    title = _clean_text(topic.get("title") or topic.get("slug") or "", 160)
    summary = _clean_text(topic.get("scope_summary") or "", 180)
    if summary and summary.casefold() != title.casefold():
        return _clean_text("%s %s" % (title, summary), 300)
    return _clean_text(title + " notes explanation", 300)


def _topic_queries(topic: Dict[str, Any]) -> List[str]:
    queries: List[str] = []
    first = _topic_query(topic)
    if first:
        queries.append(first)
    title = _clean_text(topic.get("title") or topic.get("slug") or "", 160)
    if title and title not in queries:
        queries.append(title)
    return queries


def _page_relevance_terms(*texts: Any) -> List[str]:
    terms: List[str] = []
    for raw in texts:
        for word in _WORD_RE.findall(str(raw or "").casefold()):
            if word in _STOP_WORDS or word in terms:
                continue
            terms.append(word)
            if len(terms) >= 40:
                return terms
    return terms


def _page_matches_terms(page: Dict[str, Any], terms: Sequence[str]) -> bool:
    if not terms:
        return True
    hay = " ".join([
        str(page.get("title") or ""), str(page.get("text") or "")[:12000],
    ]).casefold()
    hits = sum(1 for term in terms[:40] if term in hay)
    needed = 1 if len(terms) <= 3 else 2
    return hits >= needed


def _fetch_pages(candidates: Sequence[Dict[str, Any]], *, limit: int,
                 errors: List[str],
                 relevance_terms: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    import web_research

    def _one(cand: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        url = str(cand.get("url") or "")
        try:
            res = web_research.fetch_url(url)
        except Exception as exc:
            return None, "%s: %s" % (url[:100], str(exc)[:120])
        if not isinstance(res, dict) or not res.get("ok"):
            return None, "%s: %s" % (url[:100], str((res or {}).get("error") or "fetch failed")[:120])
        final_url = _clean_url(res.get("final_url") or res.get("url") or url) or url
        if not trusted_source(final_url):
            return None, "%s: redirected to an untrusted source" % url[:100]
        text = _clean_text(res.get("text") or "")
        if len(text) < 160:
            return None, "%s: too little readable text" % url[:100]
        title = _clean_text(res.get("title") or cand.get("title") or final_url, 200)
        site = _clean_text(res.get("site") or _host(final_url), 120)
        page = {
            "title": title or site or _host(final_url),
            "url": final_url,
            "site": site,
            "published": _clean_text(res.get("published") or "", 40),
            "text": text,
            "query": str(cand.get("query") or ""),
        }
        if relevance_terms and not _page_matches_terms(page, relevance_terms):
            return None, "%s: off-topic for this question" % url[:100]
        return page, ""

    workers = max(1, min(DEFAULT_FETCH_WORKERS, len(candidates)))
    fetched: List[Dict[str, Any]] = []
    seen_texts = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, cand) for cand in candidates]
        for future in futures:
            try:
                page, err = future.result()
            except Exception as exc:
                page, err = None, str(exc)[:120]
            if err:
                if len(errors) < 16:
                    errors.append(err)
                continue
            if not page:
                continue
            key = hashlib.sha256(page["text"].encode("utf-8")).hexdigest()[:16]
            if key in seen_texts:
                continue
            seen_texts.add(key)
            fetched.append(page)
            if len(fetched) >= limit:
                break
    return fetched


def collect_evidence(queries: Sequence[str], *, max_pages_count: Optional[int] = None,
                     total_char_budget: Optional[int] = None,
                     min_char_floor: Optional[int] = None,
                     relevance_terms: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Search trusted sources for the queries and return a compact evidence brief."""
    page_limit = max_pages() if max_pages_count is None else max(1, min(8, int(max_pages_count)))
    char_budget = total_chars() if total_char_budget is None else max(1200, int(total_char_budget))
    char_floor = min_chars() if min_char_floor is None else max(80, int(min_char_floor))
    clean_queries = []
    for raw in queries or ():
        q = _clean_text(raw, 300)
        if q and q not in clean_queries:
            clean_queries.append(q)
    if not clean_queries:
        return {"ok": False, "error": "No research query was provided", "queries": [],
                "sources": [], "context": "", "pages_read": 0}
    errors: List[str] = []
    candidates: List[Dict[str, Any]] = []
    seen = set()
    engines: List[str] = []
    per_domain: Dict[str, int] = {}
    for query in clean_queries:
        results, engine, search_errors = _search_web(query, DEFAULT_SEARCH_COUNT)
        if engine:
            engines.append(engine)
        errors.extend(search_errors[:3])
        for rank, item in enumerate(results):
            if not isinstance(item, dict):
                continue
            url = _clean_url(item.get("url") or "")
            if not url or not trusted_source(url):
                continue
            key = url.split("#", 1)[0].rstrip("/")
            if key in seen:
                continue
            host = _host(url)
            if per_domain.get(host, 0) >= DEFAULT_MAX_PER_DOMAIN:
                continue
            title = _clean_text(item.get("title") or "", 240)
            if not title:
                continue
            try:
                if item.get("coverage") is not None and float(item.get("coverage")) < 0.35:
                    continue
            except (TypeError, ValueError):
                pass
            seen.add(key)
            per_domain[host] = per_domain.get(host, 0) + 1
            candidates.append({
                "title": title,
                "url": url,
                "snippet": _clean_text(item.get("snippet") or "", 400),
                "site": _clean_text(item.get("source") or host, 80),
                "query": query,
                "rank": rank,
            })
            if len(candidates) >= max(page_limit * 2 + 4, 8):
                break
        if len(candidates) >= page_limit * 2:
            break
    if not candidates:
        err = "; ".join(errors[:3]) if errors else "no trusted web results"
        return {"ok": False, "error": "Web research found no trusted sources (%s)" % err[:300],
                "queries": clean_queries, "sources": [], "context": "", "pages_read": 0}

    fetch_limit = min(len(candidates), page_limit + 3)
    fetched = _fetch_pages(
        candidates[:fetch_limit], limit=page_limit, errors=errors,
        relevance_terms=relevance_terms,
    )
    if fetched:
        header = (
            "Web research evidence for: %s\n"
            "Read %d trusted public web page%s. Use this evidence first for factual claims; "
            "refer to sources by name or [number], and never invent facts, dates or URLs that "
            "are not supported below.\n\n"
            % ("; ".join(clean_queries)[:300], len(fetched), "" if len(fetched) == 1 else "s")
        )
        per_page = max(500, min(DEFAULT_PAGE_CHARS, (char_budget - len(header)) // max(1, len(fetched))))
        blocks: List[str] = []
        sources: List[Dict[str, Any]] = []
        used = len(header)
        for idx, page in enumerate(fetched, 1):
            remaining = char_budget - used
            if remaining < 350 and blocks:
                break
            budget = max(240, min(per_page, remaining - 180))
            body = page["text"][:budget].strip()
            if len(body) < 80:
                continue
            block = "[Source %d] %s\nURL: %s\nSite: %s | Published: %s\n%s" % (
                idx, page["title"], page["url"], page.get("site") or _host(page["url"]),
                page.get("published") or "unknown", body,
            )
            if len(block) > remaining:
                block = block[: max(0, remaining - 1)].rstrip()
            blocks.append(block)
            used += len(block) + 2
            sources.append({
                "n": idx,
                "title": page["title"],
                "url": page["url"],
                "site": page.get("site") or _host(page["url"]),
                "published": page.get("published") or "",
                "fetched": True,
                "chars": len(page["text"]),
            })
        context = (header + "\n\n".join(blocks)).strip()[:char_budget]
        if len(context) >= char_floor:
            return {
                "ok": True,
                "query": clean_queries[0],
                "queries": clean_queries,
                "engine": engines[0] if engines else "",
                "sources": sources,
                "context": context,
                "pages_read": len(sources),
                "snippets_only": False,
                "errors": errors[:8],
            }
        errors.append("fetched pages produced too little readable evidence")

    # Snippet fallback from trusted results only.
    snippet_lines: List[str] = []
    snippet_sources: List[Dict[str, Any]] = []
    for cand in candidates:
        if not cand.get("snippet"):
            continue
        n = len(snippet_sources) + 1
        snippet_sources.append({
            "n": n, "title": cand["title"], "url": cand["url"],
            "site": cand.get("site") or _host(cand["url"]), "published": "",
            "fetched": False, "chars": len(cand.get("snippet") or ""),
        })
        snippet_lines.append("[Source %d] %s\nURL: %s\nSite: %s\nSearch snippet: %s" % (
            n, cand["title"], cand["url"], cand.get("site") or _host(cand["url"]),
            cand.get("snippet") or "",
        ))
        if len("\n\n".join(snippet_lines)) >= char_budget:
            break
    snippet_context = "\n\n".join(snippet_lines).strip()[:char_budget]
    if len(snippet_context) < char_floor:
        err = "; ".join(errors[:3]) if errors else "not enough readable trusted content"
        return {"ok": False, "error": "Web research could not gather enough trusted evidence (%s)" % err[:300],
                "queries": clean_queries, "sources": [], "context": "", "pages_read": 0}
    header = (
        "Web research evidence for: %s\n"
        "Pages could not be read; only trusted search snippets are available. Treat them as leads "
        "and never invent details beyond them.\n\n" % "; ".join(clean_queries)[:300]
    )
    return {
        "ok": True,
        "query": clean_queries[0],
        "queries": clean_queries,
        "engine": engines[0] if engines else "",
        "sources": snippet_sources,
        "context": (header + snippet_context)[:char_budget],
        "pages_read": 0,
        "snippets_only": True,
        "errors": errors[:8],
    }


def research_topic(topic: Dict[str, Any]) -> Dict[str, Any]:
    """Search trusted web sources for one catalog topic."""
    queries = _topic_queries(topic)
    if not queries:
        return {"ok": False, "error": "Topic has no title to research", "sources": [],
                "context": "", "pages_read": 0, "queries": []}
    evidence = collect_evidence(queries[:2])
    if not evidence.get("ok"):
        return evidence
    if str(topic.get("title") or "") and not evidence.get("query"):
        evidence["query"] = str(topic.get("title") or "")
    return evidence


def _source_slug(topic: Dict[str, Any]) -> str:
    topic_id = int(topic.get("id") or 0)
    if topic_id > 0:
        return "web-research-topic-%d" % topic_id
    slug = re.sub(r"[^a-z0-9]+", "-", str(topic.get("slug") or topic.get("title") or "").lower()).strip("-")
    return "web-research-%s" % (slug[:60] or hashlib.sha256(str(topic).encode()).hexdigest()[:10])


def save_topic_source(topic: Dict[str, Any], evidence: Dict[str, Any], *, task_id: int = 0) -> Dict[str, Any]:
    """Store or refresh one topic's web research source document."""
    context = _clean_text(evidence.get("context") or "", total_chars())
    if len(context) < min_chars():
        raise ResearchError("Web research text is too short to store", code="web_research_unavailable")
    topic_id = int(topic.get("id") or 0)
    if topic_id <= 0:
        raise ResearchError("Topic id is required to save web research", code="web_research_failed", terminal=True)
    sources = [s for s in (evidence.get("sources") or []) if isinstance(s, dict) and s.get("url")]
    if not sources:
        raise ResearchError("Web research returned no citable sources", code="web_research_unavailable")
    primary = sources[0]
    sites: List[str] = []
    for src in sources[:3]:
        label = _clean_text(src.get("site") or _host(str(src.get("url") or "")), 60)
        if label and label not in sites:
            sites.append(label)
    title = _clean_text(topic.get("title") or topic.get("slug") or "Topic", 160)
    doc_title = _clean_text("%s - web research" % title, 200)
    label = _clean_text("Web research: %s" % (", ".join(sites) or _host(str(primary.get("url") or ""))), 240)
    source_url = str(primary.get("url") or "")
    license_text = "Public web sources (cited in metadata)"
    slug = _source_slug(topic)
    metadata = {
        "source": "web_research",
        "query": _clean_text(evidence.get("query") or "", 240),
        "queries": [_clean_text(q, 240) for q in (evidence.get("queries") or [])][:4],
        "sources": [
            {
                "n": int(s.get("n") or idx + 1),
                "title": _clean_text(s.get("title") or "", 200),
                "url": str(s.get("url") or "")[:500],
                "site": _clean_text(s.get("site") or "", 100),
                "published": _clean_text(s.get("published") or "", 40),
                "fetched": bool(s.get("fetched")),
            }
            for idx, s in enumerate(sources[:8])
        ],
        "task_id": int(task_id or 0),
        "researched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    checksum = hashlib.sha256(context.encode("utf-8")).hexdigest()
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            duplicate = conn.execute(
                "SELECT id, slug FROM catalog.source_docs WHERE checksum = %s AND slug <> %s LIMIT 1",
                (checksum, slug),
            ).fetchone()
            if duplicate:
                context = _clean_text(context + " Topic context: %s." % title, total_chars() + 120)
                checksum = hashlib.sha256(context.encode("utf-8")).hexdigest()
            existing = conn.execute(
                "SELECT * FROM catalog.source_docs WHERE slug = %s", (slug,)
            ).fetchone()
            if existing:
                changed = (
                    str(existing.get("checksum") or "") != checksum
                    or str(existing.get("title") or "") != doc_title
                    or str(existing.get("source_label") or "") != label
                    or str(existing.get("source_url") or "") != source_url
                    or str(existing.get("license") or "") != license_text
                    or not bool(existing.get("active"))
                )
                if not changed:
                    return {"ok": True, "status": "unchanged", "doc": dict(existing),
                            "sources": metadata["sources"], "query": metadata["query"]}
                conn.execute(
                    "UPDATE catalog.source_docs SET topic_id = %s, title = %s, text = %s, "
                    "source_label = %s, source_url = %s, license = %s, checksum = %s, active = TRUE, "
                    "metadata = %s, updated_at = now() WHERE id = %s",
                    (
                        topic_id, doc_title, context, label, source_url, license_text, checksum,
                        history_db._jsonb(metadata), int(existing["id"]),
                    ),
                )
                status = "updated"
                doc_id = int(existing["id"])
            else:
                row = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, "
                    "source_url, license, checksum, active, metadata) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s) RETURNING *",
                    (
                        slug, topic_id, doc_title, context, label, source_url, license_text,
                        checksum, history_db._jsonb(metadata),
                    ),
                ).fetchone()
                status = "created"
                doc_id = int(row["id"])
            doc_row = conn.execute(
                "SELECT * FROM catalog.source_docs WHERE id = %s", (doc_id,)
            ).fetchone()
            return {
                "ok": True,
                "status": status,
                "doc": dict(doc_row) if doc_row else None,
                "sources": metadata["sources"],
                "query": metadata["query"],
            }


def ensure_topic_source(topic: Dict[str, Any], *, task_id: int = 0) -> Dict[str, Any]:
    """Research a topic on the trusted web and store or refresh its source doc."""
    if not web_research_enabled():
        raise ResearchError("Catalog web research is disabled", code="web_research_disabled", terminal=True)
    evidence = research_topic(topic)
    if not evidence.get("ok"):
        raise ResearchError(
            str(evidence.get("error") or "Web research returned no trusted sources")[:300],
            code="web_research_unavailable",
        )
    saved = save_topic_source(topic, evidence, task_id=task_id)
    saved["pages_read"] = int(evidence.get("pages_read") or 0)
    saved["snippets_only"] = bool(evidence.get("snippets_only"))
    return saved


def _question_keywords(items: Sequence[Dict[str, Any]]) -> str:
    words: List[str] = []
    for item in items[:2]:
        if not isinstance(item, dict):
            continue
        stem = str(item.get("question") or item.get("stem") or "")
        for word in _WORD_RE.findall(stem.casefold()):
            if word in _STOP_WORDS or word in words:
                continue
            words.append(word)
            if len(words) >= 8:
                break
        if len(words) >= 8:
            break
    return " ".join(words)


def _question_phrase(item: Dict[str, Any]) -> str:
    stem = _clean_text(
        (item.get("question") if isinstance(item, dict) else "") or
        (item.get("stem") if isinstance(item, dict) else "") or "", 260,
    )
    words = stem.split()
    phrase = " ".join(words[:14]).strip(" .,:;?!")
    return phrase[:120]


def collect_question_evidence(topic: Dict[str, Any], items: Sequence[Dict[str, Any]], *,
                              max_pages_count: int = 2) -> Dict[str, Any]:
    """Gather trusted web evidence for verifying a batch of questions.

    Queries target the exact stems being verified instead of only the broad
    topic title, and fetched pages must actually overlap the question terms.
    This keeps unrelated pages out of the verifier's evidence context.
    """
    title = _clean_text(topic.get("title") or "", 120)
    queries: List[str] = []
    for item in list(items or [])[:3]:
        phrase = _question_phrase(item)
        if not phrase:
            continue
        query = _clean_text('"%s" %s' % (phrase, title), 280)
        if query and query not in queries:
            queries.append(query)
        if len(queries) >= 2:
            break
    topic_q = _topic_query(topic)
    if len(queries) < 2 and topic_q and topic_q not in queries:
        queries.append(topic_q)
    if not queries:
        queries = [" ".join(_question_keywords(items)[:200])] if _question_keywords(items) else []
    if not queries:
        return {"ok": False, "error": "No topic or question keywords for web verification",
                "sources": [], "context": "", "pages_read": 0, "queries": []}
    term_sources: List[str] = [title]
    for item in list(items or [])[:3]:
        if not isinstance(item, dict):
            continue
        term_sources.append(str(item.get("question") or item.get("stem") or ""))
        for option in item.get("options") or []:
            term_sources.append(str(option))
    terms = _page_relevance_terms(*term_sources)
    evidence = collect_evidence(
        queries[:2], max_pages_count=max_pages_count, total_char_budget=DEFAULT_TOTAL_CHARS,
        min_char_floor=180, relevance_terms=terms,
    )
    if not evidence.get("ok"):
        return evidence
    evidence["query"] = queries[0]
    return evidence
