#!/usr/bin/env python3
"""Daily current-affairs source refresher for the MCQ supply pipeline.

The Prep desk's ``daily-current-affairs`` topic cannot rely on a static source
book, so this module keeps it fed from the live web:

1. A planner check inside ``catalog_ops.ops_tick`` enqueues one durable
   ``news_refresh`` task per day (``catalog.agent_tasks``).
2. The ETA IO handler searches reliable news, government and exam-prep domains
   with the existing keyless ``web_research`` stack, fetches the strongest
   article pages safely (SSRF checks, redirect validation, size caps), and
   stores fresh excerpts as ``catalog.source_docs`` rows dated for today.
3. Yesterday's (and older) daily source docs are deactivated so the coverage
   planner only authors new MCQs from fresh docs, while previously approved
   questions stay in the archive for date-curated current-affairs practice.
   Mixed practice still limits current affairs to today and the two days before.

Every step is idempotent: URLs map to stable document slugs, content checksums
are unique, and the task queue retries failed refreshes with backoff.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import email.utils
import hashlib
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import catalog_ops
import catalog_supply
import flags
import history_db

KIND_REFRESH = "news_refresh"
NODE_NEWS_REFRESH = "zivo.catalog.news_refresh"
PIPELINE_NEWS = "catalog.news_refresh"
TOPIC_SLUG = "daily-current-affairs"
SOURCE_KIND = "current_affairs_daily"

DEFAULT_MAX_DOCS = 8
DEFAULT_FETCH_EXTRA = 6
DEFAULT_MIN_CHARS = 350
DEFAULT_MAX_CHARS = catalog_supply.SOURCE_CHUNK_MAX_CHARS
DEFAULT_MAX_AGE_DAYS = 3
DEFAULT_RETRY_COOLDOWN_SEC = 1800
DEFAULT_REFRESH_WORKERS = 4
DEFAULT_FETCH_WORKERS = 6
DEFAULT_SEARCH_COUNT = 10
DEFAULT_MAX_PER_DOMAIN = 3
DEFAULT_FEED_ITEMS = 10

# Reliable RSS feeds: these are fast, current and editorially filtered. Web
# search (query_list below) supplements them if feeds are temporarily down.
NEWS_FEEDS = (
    # Interleaved so the per-domain cap still yields national, science, sports,
    # international, economy and environment coverage on every refresh.
    ("https://www.thehindu.com/news/national/feeder/default.rss", "national"),
    ("https://www.thehindu.com/sci-tech/feeder/default.rss", "science"),
    ("https://www.thehindu.com/sport/feeder/default.rss", "sports"),
    ("https://www.thehindu.com/news/international/feeder/default.rss", "international"),
    ("https://www.thehindu.com/business/feeder/default.rss", "economy"),
    ("https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss", "environment"),
    ("https://indianexpress.com/section/india/feed/", "national"),
    ("https://indianexpress.com/section/technology/feed/", "science"),
    ("https://indianexpress.com/section/explained/feed/", "explained"),
    ("https://indianexpress.com/section/world/feed/", "international"),
    ("https://indianexpress.com/section/business/feed/", "economy"),
    ("https://feeds.bbci.co.uk/news/world/asia/india/rss.xml", "india"),
    ("https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "environment"),
    ("https://feeds.bbci.co.uk/news/world/rss.xml", "international"),
    ("https://feeds.bbci.co.uk/news/business/rss.xml", "economy"),
    ("https://www.livemint.com/rss/news", "economy"),
)

# Reliable source families for Indian exam current affairs: official government
# and international bodies, established newspapers/wire services, and respected
# exam-prep current-affairs desks. Unknown blogs, social media, content farms
# and quiz-dump sites are never accepted as sources.
TRUSTED_NEWS_DOMAINS = (
    # Official / primary
    "pib.gov.in", "india.gov.in", "mea.gov.in", "mha.gov.in", "mod.gov.in", "rbi.org.in",
    "finmin.gov.in", "isro.gov.in", "drdo.gov.in", "niti.gov.in", "sebi.gov.in", "sansad.in",
    "loksabha.nic.in", "rajyasabha.nic.in", "sci.gov.in", "main.sci.gov.in", "supremecourt.gov.in",
    "moef.gov.in", "mnre.gov.in", "meity.gov.in", "health.gov.in", "mohfw.gov.in", "education.gov.in",
    "tourism.gov.in", "commerce.gov.in", "agricoop.gov.in", "fao.org", "who.int", "un.org",
    "unicef.org", "worldbank.org", "imf.org", "wto.org", "oecd.org", "unep.org", "undp.org",
    # Established news / wire services
    "thehindu.com", "indianexpress.com", "hindustantimes.com", "timesofindia.indiatimes.com",
    "economictimes.indiatimes.com", "livemint.com", "business-standard.com", "theprint.in",
    "theweek.in", "indiatoday.in", "ndtv.com", "news18.com", "zeenews.india.com",
    "deccanherald.com", "telegraphindia.com", "tribuneindia.com", "thefederal.com", "scroll.in",
    "downtoearth.org.in", "bbc.com", "bbc.co.uk", "reuters.com", "apnews.com", "aljazeera.com",
    "theguardian.com", "nytimes.com", "economist.com", "dw.com", "france24.com", "cnbc.com",
    # Exam-prep current-affairs desks
    "drishtiias.com", "clearias.com", "gktoday.in", "vajiramandravi.com", "insightsias.com",
)
TRUSTED_NEWS_SUFFIXES = (".gov.in", ".nic.in", ".gov", ".mil", ".int", ".edu", ".ac.in", ".gov.uk")

_SECTION_WORDS = frozenset((
    "news", "world", "latest", "national", "india", "international", "business", "economy",
    "technology", "tech", "science", "sports", "sport", "entertainment", "health", "environment",
    "politics", "opinion", "editorial", "editorials", "explained", "topics", "top", "stories",
    "current-affairs", "current-affairs-news", "news-analysis", "category", "section", "home",
))
_QUIZ_WORDS = frozenset(("quiz", "quizzes", "answer-key", "answer-keys", "mock-test", "mock-tests"))
_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTH_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_LIVE_BLOG_RE = re.compile(r"\b(live updates?|live blog|liveblog|rolling updates?|highlights)\b", re.I)


class NewsRefreshError(catalog_supply.SupplyError):
    """Retryable current-affairs web refresh failure."""

    code = "news_refresh_failed"
    terminal = False


class NewsRefreshTerminalError(catalog_supply.SupplyTerminalError):
    code = "news_refresh_unavailable"
    terminal = True


# ── Configuration helpers ────────────────────────────────────────────────────


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(int(low), min(int(high), value))


def enabled() -> bool:
    return flags.flag("ZIVO_CATALOG_NEWS", True) and catalog_supply.supply_enabled()


def max_docs() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_MAX_DOCS", DEFAULT_MAX_DOCS, 1, 30)


def fetch_extra() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_FETCH_EXTRA", DEFAULT_FETCH_EXTRA, 0, 30)


def min_chars() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_MIN_CHARS", DEFAULT_MIN_CHARS, 80, 4000)


def max_doc_chars() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_MAX_CHARS", DEFAULT_MAX_CHARS, 500, 12000)


def max_age_days() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_MAX_AGE_DAYS", DEFAULT_MAX_AGE_DAYS, 0, 30)


def retry_cooldown_seconds() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_RETRY_COOLDOWN_SEC", DEFAULT_RETRY_COOLDOWN_SEC, 0, 86400)


def max_per_domain() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_MAX_PER_DOMAIN", DEFAULT_MAX_PER_DOMAIN, 1, 10)


def feed_items_per_feed() -> int:
    return _env_int("ZIVO_CATALOG_NEWS_FEED_ITEMS", DEFAULT_FEED_ITEMS, 1, 30)


def today_iso(now: Optional[datetime.datetime] = None) -> str:
    """Current date for the Indian edition, with an env override for tests."""
    forced = str(os.environ.get("ZIVO_CATALOG_NEWS_TODAY") or "").strip()
    if forced and re.fullmatch(r"\d{4}-\d{2}-\d{2}", forced):
        return forced
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        moment = moment.astimezone(ZoneInfo("Asia/Kolkata"))
    except Exception:
        moment = moment.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    return moment.date().isoformat()


def _parse_date(value: Any) -> Optional[datetime.date]:
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if match:
        try:
            return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    match = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})\b", text)
    if match:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.datetime.strptime(" ".join(match.groups()), fmt).date()
            except ValueError:
                continue
    match = re.search(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})\b", text)
    if match:
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                return datetime.datetime.strptime(" ".join(match.groups()), fmt).date()
            except ValueError:
                continue
    return None


def _year_month(today: datetime.date) -> str:
    return "%s %d" % (today.strftime("%B"), today.year)


# ── URL and source filtering ────────────────────────────────────────────────


def _host(url: str) -> str:
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower().strip(".")
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def trusted_url(url: str) -> bool:
    """True when the URL belongs to an allowlisted reliable source family."""
    try:
        parts = urlsplit(str(url or "").strip())
    except Exception:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = _host(url)
    if not host or host in ("localhost",) or host.endswith(".local"):
        return False
    if any(host == d or host.endswith("." + d) for d in TRUSTED_NEWS_DOMAINS):
        return True
    return host.endswith(TRUSTED_NEWS_SUFFIXES)


def article_like(url: str) -> bool:
    """Reject homepages, section landing pages and quiz/answer-key pages."""
    try:
        parts = urlsplit(str(url or "").strip())
    except Exception:
        return False
    segments = [seg for seg in parts.path.lower().split("/") if seg]
    last = segments[-1] if segments else ""
    if any(
        seg in _QUIZ_WORDS or "quiz" in seg or "answer-key" in seg or "mock-test" in seg
        for seg in segments
    ):
        return False
    if parts.query.strip() and segments:
        return True
    if not segments:
        return False
    if len(segments) >= 2:
        if len(segments) == 2 and last in _SECTION_WORDS:
            return False
        return True
    return len(last) >= 12 and (
        "-" in last or any(ch.isdigit() for ch in last)
        or last.endswith((".html", ".htm", ".php", ".aspx", ".ece"))
    )


def acceptable_result(url: str) -> bool:
    return trusted_url(url) and article_like(url)


# ── Search and fetch ─────────────────────────────────────────────────────────


def query_list(today: Optional[datetime.date] = None) -> List[str]:
    day = today or datetime.date.fromisoformat(today_iso())
    stamp = _year_month(day)
    return [
        "India current affairs today %s national news government schemes appointments" % stamp,
        "PIB press release today %s cabinet approves government scheme" % stamp,
        "India economy current affairs today %s RBI GST trade policy" % stamp,
        "India science technology current affairs today %s ISRO defence research" % stamp,
        "India international relations current affairs today %s summit agreement" % stamp,
        "India sports awards current affairs today %s appointment" % stamp,
        "India environment climate current affairs today %s accord report" % stamp,
    ]


def _canonical_url(url: str, web_research: Any) -> str:
    try:
        clean = web_research._clean_result_url(url) or ""
    except Exception:
        clean = str(url or "").strip()
    if not clean:
        return ""
    try:
        parts = urlsplit(clean)
        path = parts.path.rstrip("/") or "/"
        query = parts.query or ""
        if query:
            from urllib.parse import parse_qsl, urlencode

            kept = []
            for key, value in parse_qsl(query, keep_blank_values=False):
                low = key.lower()
                if low.startswith(("utm_", "at_", "ref_")) or low in (
                    "gclid", "fbclid", "mc_cid", "mc_eid", "cmpid", "oc", "smid",
                ):
                    continue
                kept.append((key, value))
            query = urlencode(kept)
        return "%s://%s%s%s" % (
            parts.scheme.lower(), (parts.hostname or "").lower(),
            path, ("?" + query) if query else "",
        )
    except Exception:
        return clean


def _english_enough(title: str, text: str) -> bool:
    """Reject non-Latin-script pages (for example a Hindi-only press release feed)."""
    sample = (str(title or "") + " " + str(text or ""))[:6000]
    latin = sum(1 for ch in sample if ("a" <= ch.lower() <= "z"))
    non_latin = sum(1 for ch in sample if ord(ch) > 0x024F and ch.isalpha())
    return latin >= 80 and non_latin <= max(12, int(latin * 0.08))


def _parse_feed_date(value: Any) -> Optional[datetime.date]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(text)
        if parsed is not None:
            return parsed.date()
    except Exception:
        pass
    return _parse_date(text)


def _merge_candidate_queues(queues: Sequence[Sequence[Dict[str, Any]]], limit: int) -> List[Dict[str, Any]]:
    """Round-robin across feeds/queries with a per-domain cap for source diversity."""
    working = [list(items) for items in queues if items]
    selected: List[Dict[str, Any]] = []
    seen = set()
    domain_counts: Dict[str, int] = {}
    cap = max_per_domain()
    while len(selected) < limit and any(working):
        progressed = False
        for queue in working:
            while queue:
                cand = queue.pop(0)
                url = str(cand.get("url") or "")
                host = _host(url)
                if not url or url in seen or domain_counts.get(host, 0) >= cap:
                    continue
                seen.add(url)
                domain_counts[host] = domain_counts.get(host, 0) + 1
                selected.append(cand)
                progressed = True
                break
            if len(selected) >= limit:
                break
        if not progressed:
            break
    return selected


def _parse_feed_items(xml_text: str, feed_url: str, label: str, day: datetime.date,
                      errors: List[str]) -> List[Dict[str, Any]]:
    import web_research

    raw = str(xml_text or "").lstrip("\ufeff \t\r\n")
    if not raw:
        return []
    try:
        root = ET.fromstring(raw.encode("utf-8"))
    except Exception as exc:
        errors.append("%s: feed XML parse failed: %s" % (feed_url[:80], str(exc)[:80]))
        return []
    channel = root.find("channel")
    nodes = channel.findall("item") if channel is not None else []
    if not nodes:
        nodes = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    out: List[Dict[str, Any]] = []
    for node in nodes[:feed_items_per_feed()]:
        title = _WS_RE.sub(" ", node.findtext("title") or "").strip()[:240]
        link = (node.findtext("link") or "").strip()
        if not link:
            atom_link = node.find("{http://www.w3.org/2005/Atom}link")
            if atom_link is not None:
                link = str(atom_link.get("href") or "").strip()
        url = _canonical_url(link, web_research)
        if not title or not url or not acceptable_result(url):
            continue
        pub_raw = (node.findtext("pubDate") or node.findtext("{http://purl.org/dc/elements/1.1/}date")
                   or node.findtext("{http://www.w3.org/2005/Atom}updated") or "")
        pub_date = _parse_feed_date(pub_raw)
        if pub_date is not None:
            age_days = (day - pub_date).days
            if age_days > max_age_days() or age_days < -1:
                continue
        desc = node.findtext("description") or node.findtext("summary") or ""
        desc = _WS_RE.sub(" ", re.sub(r"<[^>]+>", " ", desc)).strip()[:400]
        out.append({
            "url": url,
            "title": title,
            "snippet": desc,
            "source": "rss",
            "query": "rss:%s" % label,
            "rank": len(out),
        })
    return out


def feed_candidates(day: Optional[datetime.date] = None, *,
                    errors: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Fetch reliable RSS feeds in parallel and return ranked article candidates."""
    import feed_fetch

    target_day = day or datetime.date.fromisoformat(today_iso())
    errs = errors if errors is not None else []
    feeds = list(NEWS_FEEDS)

    def _one(feed: Tuple[str, str]) -> Tuple[str, str, str, str]:
        url, label = feed
        try:
            res = feed_fetch.fetch_feed_text(url, timeout=10, max_bytes=4 * 1024 * 1024)
        except Exception as exc:
            return url, label, "", str(exc)[:120]
        if not res.get("ok"):
            return url, label, "", str(res.get("error") or "feed failed")[:120]
        return url, label, str(res.get("text") or ""), ""

    per_feed: List[List[Dict[str, Any]]] = []
    workers = max(1, min(6, len(feeds)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, feed) for feed in feeds]
        for future in futures:
            try:
                url, label, text, err = future.result()
            except Exception as exc:
                errs.append(str(exc)[:120])
                continue
            if err:
                if len(errs) < 24:
                    errs.append("%s: %s" % (url[:80], err))
                continue
            items = _parse_feed_items(text, url, label, target_day, errs)
            if items:
                per_feed.append(items)
    limit = max_docs() * 3 + fetch_extra()
    return _merge_candidate_queues(per_feed, limit)


def search_candidates(queries: Sequence[str], *, errors: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Run parallel keyless searches and return diverse trusted article candidates."""
    import web_research

    errs = errors if errors is not None else []

    def _search(query: str) -> Tuple[str, List[Dict[str, Any]], str]:
        try:
            results, _engine, qerrs = web_research.search_web(query, count=DEFAULT_SEARCH_COUNT)
            return query, list(results or []), "; ".join(str(e) for e in (qerrs or []) if e)
        except Exception as exc:
            return query, [], str(exc)[:160]

    per_query: List[Tuple[str, List[Dict[str, Any]]]] = []
    workers = max(1, min(DEFAULT_REFRESH_WORKERS, len(queries)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for query, results, err in pool.map(_search, queries):
            if err:
                errs.append("%s: %s" % (query[:70], err))
            cleaned: List[Dict[str, Any]] = []
            seen_local = set()
            for rank, item in enumerate(results):
                if not isinstance(item, dict):
                    continue
                url = _canonical_url(item.get("url") or "", web_research)
                title = _WS_RE.sub(" ", str(item.get("title") or "")).strip()[:240]
                if not url or not title or not acceptable_result(url):
                    continue
                if url in seen_local:
                    continue
                seen_local.add(url)
                cleaned.append({
                    "url": url,
                    "title": title,
                    "snippet": _WS_RE.sub(" ", str(item.get("snippet") or "")).strip()[:400],
                    "source": str(item.get("source") or "")[:60],
                    "query": query,
                    "rank": rank,
                })
                if len(cleaned) >= 8:
                    break
            if not cleaned:
                errs.append("%s: no trusted article results" % query[:70])
            per_query.append((query, cleaned))

    # Round-robin across queries so national, economy, science, world and
    # sports coverage all get a slot.
    limit = max_docs() * 3 + fetch_extra()
    return _merge_candidate_queues([items for _q, items in per_query], limit)


def _clean_doc_text(text: Any, limit: int) -> str:
    clean = _DASH_RE.sub("-", str(text or ""))
    clean = _WS_RE.sub(" ", clean).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    boundary = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if boundary >= int(limit * 0.55):
        cut = cut[: boundary + 1]
    return cut.strip()


def _fetch_one(cand: Dict[str, Any], today: datetime.date) -> Tuple[Optional[Dict[str, Any]], str]:
    import web_research

    url = cand["url"]
    try:
        res = web_research.fetch_url(url)
    except Exception as exc:
        return None, "%s: %s" % (url[:100], str(exc)[:120])
    if not isinstance(res, dict) or not res.get("ok"):
        return None, "%s: %s" % (url[:100], str((res or {}).get("error") or "fetch failed")[:120])
    final_url = _canonical_url(res.get("final_url") or res.get("url") or url, web_research)
    if not final_url or not acceptable_result(final_url):
        return None, "%s: redirected to untrusted URL" % url[:100]
    published = str(res.get("published") or "").strip()[:60]
    published_date = _parse_date(published)
    if published_date is not None:
        age_days = (today - published_date).days
        if age_days > max_age_days():
            return None, "%s: stale (published %s)" % (url[:100], published_date.isoformat())
    text = _clean_doc_text(res.get("text"), max_doc_chars())
    if len(text) < min_chars():
        return None, "%s: too little readable text (%d chars)" % (url[:100], len(text))
    title = _WS_RE.sub(" ", str(res.get("title") or cand.get("title") or "")).strip()
    if _LIVE_BLOG_RE.search(title):
        return None, "%s: live blog page is not a stable source" % url[:100]
    if not _english_enough(title, text):
        return None, "%s: not an English-language source" % url[:100]
    site = _WS_RE.sub(" ", str(res.get("site") or _host(final_url))).strip()
    return {
        "url": final_url,
        "source_url": url,
        "title": title[:200] or site or _host(final_url),
        "site": site[:120],
        "published": published,
        "text": text,
        "query": str(cand.get("query") or ""),
    }, ""


def fetch_articles(candidates: Sequence[Dict[str, Any]], today: datetime.date, *,
                   errors: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    errs = errors if errors is not None else []
    if not candidates:
        return []
    accepted: List[Dict[str, Any]] = []
    seen_texts = set()
    workers = max(1, min(DEFAULT_FETCH_WORKERS, len(candidates)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_one, cand, today) for cand in candidates]
        for future in futures:
            try:
                article, err = future.result()
            except Exception as exc:
                article, err = None, str(exc)[:120]
            if err:
                if len(errs) < 24:
                    errs.append(err)
                continue
            if not article:
                continue
            key = hashlib.sha256(article["text"].encode("utf-8")).hexdigest()[:16]
            if key in seen_texts:
                continue
            seen_texts.add(key)
            accepted.append(article)
            if len(accepted) >= max_docs():
                break
    return accepted


# ── Publish / retire ─────────────────────────────────────────────────────────


def _topic(conn: Any) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT id, slug, title, subject_id FROM catalog.topics WHERE slug = %s AND status = 'active'",
        (TOPIC_SLUG,),
    ).fetchone()
    return dict(row) if row else None


def _publish_docs(conn: Any, articles: Sequence[Dict[str, Any]], *, topic_id: int, today: str) -> Dict[str, Any]:
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        ("catalog_topic_publish:%d" % int(topic_id),),
    )
    upserted: List[int] = []
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    for art in articles:
        url = str(art.get("url") or "").strip()
        text = str(art.get("text") or "").strip()
        if not url or not text:
            continue
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        slug = "ca-" + digest
        checksum = hashlib.sha256((url + "\n" + text).encode("utf-8")).hexdigest()
        title = _WS_RE.sub(" ", str(art.get("title") or "")).strip()[:200] or _host(url) or "Current affairs source"
        site = str(art.get("site") or _host(url))[:120]
        source_label = ("%s - %s (current affairs %s)" % (site, title, today))[:300]
        metadata = {
            "kind": SOURCE_KIND,
            "date": today,
            "site": site,
            "url": url,
            "query": str(art.get("query") or "")[:200],
            "published": str(art.get("published") or "")[:60],
            "fetched_at": now_iso,
        }
        row = conn.execute(
            "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, source_url, "
            "license, checksum, active, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s) "
            "ON CONFLICT (slug) DO UPDATE SET topic_id = EXCLUDED.topic_id, title = EXCLUDED.title, "
            "text = EXCLUDED.text, source_label = EXCLUDED.source_label, source_url = EXCLUDED.source_url, "
            "license = EXCLUDED.license, checksum = EXCLUDED.checksum, active = TRUE, "
            "metadata = EXCLUDED.metadata, updated_at = now() "
            "WHERE catalog.source_docs.checksum IS DISTINCT FROM EXCLUDED.checksum "
            "OR catalog.source_docs.metadata IS DISTINCT FROM EXCLUDED.metadata "
            "OR catalog.source_docs.active IS NOT TRUE "
            "OR catalog.source_docs.title IS DISTINCT FROM EXCLUDED.title "
            "OR catalog.source_docs.text IS DISTINCT FROM EXCLUDED.text "
            "OR catalog.source_docs.source_label IS DISTINCT FROM EXCLUDED.source_label "
            "OR catalog.source_docs.source_url IS DISTINCT FROM EXCLUDED.source_url "
            "OR catalog.source_docs.license IS DISTINCT FROM EXCLUDED.license "
            "RETURNING id",
            (
                slug, int(topic_id), title, text, source_label, url,
                "Public news/official web excerpt for grounded study", checksum,
                history_db._jsonb(metadata),
            ),
        ).fetchone()
        if row:
            upserted.append(int(row["id"]))
    # Refresh metadata for docs that already exist today but were not re-upserted.
    current_ids = [
        int(r["id"]) for r in conn.execute(
            "SELECT id FROM catalog.source_docs WHERE topic_id = %s AND active AND metadata->>'kind' = %s "
            "AND metadata->>'date' = %s ORDER BY id",
            (int(topic_id), SOURCE_KIND, today),
        ).fetchall()
    ]
    old_rows = conn.execute(
        "UPDATE catalog.source_docs SET active = FALSE, updated_at = now() "
        "WHERE topic_id = %s AND active AND metadata->>'kind' = %s "
        "AND COALESCE(metadata->>'date', '') <> %s RETURNING id",
        (int(topic_id), SOURCE_KIND, today),
    ).fetchall()
    # Older source docs leave the writing pool, but their approved questions stay
    # in the archive so current-affairs-only practice can curate by day/week/year.
    # Mixed practice still limits current affairs to the last three days.
    archived_items = 0
    if old_rows:
        old_ids = [str(int(r["id"])) for r in old_rows]
        archived_row = conn.execute(
            "SELECT count(*)::int AS c FROM catalog.items "
            "WHERE topic_id = %s AND status = 'approved' "
            "AND (source_ref->>'source_doc_id') = ANY(%s::text[])",
            (int(topic_id), old_ids),
        ).fetchone()
        archived_items = int((archived_row or {}).get("c") or 0)
    return {
        "upserted": len(upserted),
        "active_docs_today": len(current_ids),
        "old_docs_deactivated": len(old_rows),
        "retired_items": 0,
        "archived_items": archived_items,
    }


def refresh_current_affairs(*, today: Optional[str] = None, conn: Any = None) -> Dict[str, Any]:
    """Search, fetch and publish fresh current-affairs sources for today."""
    if not enabled():
        return {"ok": True, "skipped": True, "reason": "disabled"}
    date_iso = str(today or today_iso()).strip()[:10]
    try:
        day = datetime.date.fromisoformat(date_iso)
    except ValueError:
        day = datetime.date.fromisoformat(today_iso())
        date_iso = day.isoformat()
    with history_db._raw_connect("public") as active_conn:
        topic = _topic(active_conn)
    if not topic:
        raise NewsRefreshTerminalError("daily-current-affairs topic is missing")
    topic_id = int(topic["id"])
    queries = query_list(day)
    errors: List[str] = []
    candidates = feed_candidates(day, errors=errors)
    candidate_sources = ["rss"] if candidates else []
    if len(candidates) < max_docs():
        extra = search_candidates(queries, errors=errors)
        seen_urls = {c["url"] for c in candidates}
        for cand in extra:
            if cand["url"] not in seen_urls:
                candidates.append(cand)
                seen_urls.add(cand["url"])
        if extra:
            candidate_sources.append("web_search")
    if not candidates:
        raise NewsRefreshError("No trusted current-affairs sources found (%s)" % "; ".join(errors[:3]))
    articles = fetch_articles(candidates, day, errors=errors)
    if not articles:
        raise NewsRefreshError("No readable trusted current-affairs pages (%s)" % "; ".join(errors[:3]))
    with history_db._raw_connect("public") as active_conn:
        with active_conn.transaction():
            published = _publish_docs(active_conn, articles, topic_id=topic_id, today=date_iso)
    return {
        "ok": True,
        "date": date_iso,
        "topic_id": topic_id,
        "queries": len(queries),
        "candidate_sources": candidate_sources,
        "candidates": len(candidates),
        "fetched": len(articles),
        "sources": [{"title": a["title"][:120], "url": a["url"], "site": a["site"]} for a in articles],
        "errors": errors[:12],
        **published,
    }


# ── Planner and durable task handler ─────────────────────────────────────────


def plan_news_refresh(conn: Any) -> Dict[str, Any]:
    """Enqueue one refresh task per day when today's sources are missing."""
    out: Dict[str, Any] = {"enabled": enabled(), "created": 0, "date": today_iso()}
    if not out["enabled"]:
        return out
    topic = _topic(conn)
    if not topic:
        return out
    topic_id = int(topic["id"])
    date_iso = out["date"]
    has_today = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM catalog.source_docs "
        "WHERE topic_id = %s AND active AND metadata->>'kind' = %s AND metadata->>'date' = %s) AS ok",
        (topic_id, SOURCE_KIND, date_iso),
    ).fetchone()
    if has_today and has_today.get("ok"):
        return out
    dedupe_key = "news-refresh:%s" % date_iso
    active = conn.execute(
        "SELECT id FROM catalog.agent_tasks WHERE kind = %s AND dedupe_key = %s "
        "AND status IN ('queued', 'submitted', 'running') LIMIT 1",
        (KIND_REFRESH, dedupe_key),
    ).fetchone()
    if active:
        return out
    latest = conn.execute(
        "SELECT status, updated_at, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
        "FROM catalog.agent_tasks WHERE kind = %s AND dedupe_key = %s ORDER BY id DESC LIMIT 1",
        (KIND_REFRESH, dedupe_key),
    ).fetchone()
    if latest:
        status = str(latest.get("status") or "")
        try:
            age_sec = float(latest.get("age_sec") or 0.0)
        except (TypeError, ValueError):
            age_sec = 0.0
        if status == "done":
            return out
        if status == "failed" and age_sec < retry_cooldown_seconds():
            return out
    try:
        catalog_ops.enqueue_task(
            kind=KIND_REFRESH,
            target={"date": date_iso},
            priority=60,
            dedupe_key=dedupe_key,
            conn=conn,
        )
        out["created"] = 1
    except Exception as exc:
        out["error"] = str(exc)[:200]
    return out


def _mark_task_failed(task_id: int, task: Dict[str, Any], exc: Exception) -> None:
    code = str(getattr(exc, "code", "news_refresh_failed") or "news_refresh_failed")
    message = str(exc or "news refresh failed")[:400]
    attempts = int(task.get("attempts") or 1)
    max_attempts = int(task.get("max_attempts") or 3)
    terminal = bool(getattr(exc, "terminal", False)) or attempts >= max_attempts
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    payload = {"ok": False, "error": message, "error_code": code, "date": target.get("date")}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if terminal:
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'failed', last_error = %s, result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (message, history_db._jsonb(payload), int(task_id)),
                )
            else:
                delay = catalog_supply.retry_delay_seconds(attempts, task_id)
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, result = %s, "
                    "available_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                    (message, history_db._jsonb(payload), int(delay), int(task_id)),
                )


def handle_news_refresh_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """ETA IO handler: refresh today's current-affairs sources with retries."""
    task_id = int((payload or {}).get("task_id") or 0)
    if task_id <= 0:
        raise ValueError("task_id is required")
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT *, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
                "FROM catalog.agent_tasks WHERE id = %s AND kind = %s FOR UPDATE",
                (task_id, KIND_REFRESH),
            ).fetchone()
            if not row:
                raise ValueError("catalog news refresh task not found")
            if row.get("status") == "done" and isinstance(row.get("result"), dict):
                return dict(row["result"])
            if row.get("status") == "running":
                try:
                    running_age = float(row.get("age_sec") or 0.0)
                except (TypeError, ValueError):
                    running_age = 0.0
                if running_age < catalog_supply.stale_running_seconds():
                    return {
                        "ok": True, "task_id": task_id, "status": "running",
                        "skipped": True, "already_running": True,
                    }
            attempts = int(row.get("attempts") or 0) + 1
            task_row = conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'running', attempts = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts, task_id),
            ).fetchone()
            task = dict(task_row)
    target = task.get("target") if isinstance(task.get("target"), dict) else {}
    try:
        result = refresh_current_affairs(today=target.get("date"))
        result.update({"task_id": task_id, "status": "done", "attempts": attempts})
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', last_error = '', result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (history_db._jsonb(result), task_id),
                )
        try:
            catalog_ops.set_heartbeat(PIPELINE_NEWS, {
                "task_id": task_id,
                "date": result.get("date"),
                "fetched": int(result.get("fetched") or 0),
                "active_docs_today": int(result.get("active_docs_today") or 0),
                "retired_items": int(result.get("retired_items") or 0),
                "errors": int(len(result.get("errors") or [])),
            })
        except Exception:
            pass
        return result
    except Exception as exc:
        try:
            _mark_task_failed(task_id, task, exc)
        except Exception:
            pass
        raise
