#!/usr/bin/env python3
"""Keyless, MCP-free web research for Zivo (Pi tool backend).

No paid search API, no MCP server and no API key are required:

1. Search: an ensemble of keyless public endpoints runs in parallel (a SearXNG
   metasearch instance, Bing's public RSS endpoint for two markets, and variant
   queries for temporal questions), with Bing HTML and Wikipedia's search API as
   fallbacks. Results are deduplicated, scored by query-term coverage, engine
   consensus and rank, filtered for generic news-homepage noise, and capped per
   domain before any page is fetched.
2. Read: the top candidates (default 6 readable pages, plus a few spares) are
   fetched safely (public http/https only, private networks blocked, redirects
   re-validated, size capped), then main content is extracted with trafilatura
   (HTML) or file_ingest (PDF/DOCX/plain text).
3. Curate: long pages are reduced to the passages most relevant to the query with
   the deterministic BM25-style scorer in doc_retrieval.py (no embeddings, no
   persistent index). The result is a compact evidence brief with numbered sources
   for Pi to synthesise into a cited answer.

CLI (used by the Pi extension harness/extensions/zivo-research.ts):
    python web_research.py '<json request>'
Request JSON: {"action": "research", "query": "...", "urls": ["https://..."], "max_pages": 6}
Output JSON: {"ok": true, "query", "engine", "queries", "sources": [...], "context", ...}
"""
from __future__ import annotations

import concurrent.futures
import datetime
import html as html_lib
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

warnings.filterwarnings("ignore")
logging.getLogger("trafilatura").setLevel(logging.ERROR)

import requests

import doc_retrieval
import feed_fetch

DEFAULT_MAX_PAGES = 6
MAX_PAGES_LIMIT = 8
SEARCH_COUNT = 10
CANDIDATE_EXTRA = 4          # fetch max_pages + 4 candidates to survive blocked pages
DEFAULT_TOTAL_CHARS = 38000  # evidence brief budget fed back to Pi
PER_PAGE_CHARS = 6500
MIN_PAGE_CHARS = 140
MAX_RAW_BYTES = 2_600_000
SEARCH_TIMEOUT = (4.0, 10.0)
PAGE_TIMEOUT = (5.0, 11.0)
MAX_REDIRECTS = 4
TODAY = lambda: datetime.date.today().isoformat()

_BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.7",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
}
_WIKI_UA = "ZivoTutor/1.0 (local personal tutor; no telemetry)"
_TRACKING_PARAMS = ("utm_", "gclid", "fbclid", "mc_cid", "mc_eid", "ref_src", "ref_url", "ref_", "oc", "cmpid")


class UnsafeUrl(ValueError):
    pass


def _fix_dashes(text: Any) -> str:
    return re.sub(r"[\u2012\u2013\u2014\u2015]", "-", str(text or ""))


def clean_text(text: Any) -> str:
    t = _fix_dashes(html_lib.unescape(str(text or "")))
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def strip_tags(value: Any) -> str:
    s = re.sub(r"<[^>]+>", " ", str(value or ""))
    return clean_text(s)


def _clean_result_url(url: Any) -> str:
    raw = html_lib.unescape(str(url or "").strip())
    if not raw or raw.startswith("//"):
        return ""
    try:
        p = urllib.parse.urlsplit(raw)
    except Exception:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    host = (p.hostname or "").lower()
    if not host or host == "bing.com" or host.endswith(".bing.com") or host == "microsoft.com" or host.endswith(".microsoft.com"):
        return ""
    # Drop tracking params, keep meaningful query parameters.
    pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=False)
    prefix_track = ("utm_", "ref_")
    exact_track = {"gclid", "fbclid", "mc_cid", "mc_eid", "ref_src", "ref_url", "oc", "cmpid"}
    kept = [(k, v) for k, v in pairs
            if not (k.lower().startswith(prefix_track) or k.lower() in exact_track)]
    query = urllib.parse.urlencode(kept)
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, query, p.fragment))


def _dedupe_key(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
        host = (p.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = p.path.rstrip("/") or "/"
        query = p.query or ""
        return host + path + ("?" + query if query else "")
    except Exception:
        return url


def _bing_rss(query: str, count: int = SEARCH_COUNT, cc: str = "in") -> List[Dict[str, Any]]:
    r = requests.get(
        "https://www.bing.com/search",
        params={"format": "rss", "q": query, "count": count, "setlang": "en", "cc": cc},
        headers=_BROWSER_HEADERS, timeout=SEARCH_TIMEOUT,
    )
    if r.status_code != 200 or not r.content:
        raise RuntimeError("bing rss HTTP %s" % r.status_code)
    root = ET.fromstring(r.content)

    def item_text(item: ET.Element, tag: str) -> str:
        el = item.find(tag)
        if el is None:
            return ""
        return " ".join(t for t in el.itertext() if t)

    out: List[Dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = strip_tags(item_text(item, "title"))
        link_el = item.find("link")
        url = _clean_result_url("".join(link_el.itertext()).strip() if link_el is not None else "")
        snippet = strip_tags(item_text(item, "description"))
        if title and url:
            out.append({"title": title, "url": url, "snippet": snippet, "source": "bing"})
    return out


def _unwrap_bing_link(href: str) -> str:
    href = html_lib.unescape(href)
    if "bing.com/ck/a" in href:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
            u = (qs.get("u") or [""])[0]
            if u.startswith("a1"):
                import base64
                padded = u[2:] + "=" * (-len(u[2:]) % 4)
                decoded = base64.urlsafe_b64decode(padded.encode()).decode("utf-8", "replace")
                if decoded.startswith("http"):
                    return decoded
        except Exception:
            pass
    return href


def _bing_html(query: str, count: int = SEARCH_COUNT, cc: str = "in") -> List[Dict[str, Any]]:
    r = requests.get(
        "https://www.bing.com/search",
        params={"q": query, "count": count, "setlang": "en", "cc": cc, "form": "QBLH"},
        headers=_BROWSER_HEADERS, timeout=SEARCH_TIMEOUT,
    )
    if r.status_code != 200 or not r.text:
        raise RuntimeError("bing html HTTP %s" % r.status_code)
    out: List[Dict[str, Any]] = []
    for block in re.findall(r'<li class="b_algo".*?</li>', r.text, re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        url = _clean_result_url(_unwrap_bing_link(m.group(1)))
        title = strip_tags(m.group(2))
        sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        snippet = strip_tags(sm.group(1)) if sm else ""
        if title and url:
            out.append({"title": title, "url": url, "snippet": snippet, "source": "bing"})
    return out


def _wikipedia_search(query: str, count: int = 6) -> List[Dict[str, Any]]:
    r = requests.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "list": "search", "srsearch": query, "format": "json",
                "srlimit": count, "utf8": 1},
        headers={"User-Agent": _WIKI_UA, "Accept": "application/json"}, timeout=SEARCH_TIMEOUT,
    )
    if r.status_code != 200:
        raise RuntimeError("wikipedia HTTP %s" % r.status_code)
    data = r.json()
    out: List[Dict[str, Any]] = []
    for hit in ((data.get("query") or {}).get("search") or []):
        title = clean_text(hit.get("title"))
        if not title:
            continue
        url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe="()_,!'-")
        out.append({"title": title + " - Wikipedia", "url": url,
                    "snippet": strip_tags(hit.get("snippet") or ""), "source": "wikipedia"})
    return out


def _searx_search(query: str, base_url: Optional[str] = None, count: int = SEARCH_COUNT) -> List[Dict[str, Any]]:
    """Read a SearXNG public instance HTML results page (keyless metasearch fallback)."""
    bases = [base_url] if base_url else ([b.strip() for b in (os.environ.get("ZIVO_SEARX_BASES") or "https://searxng.world").split(",") if b.strip()])
    last_err = "no searx instance"
    for base in bases:
        try:
            r = requests.get(base.rstrip("/") + "/search", params={"q": query}, headers=_BROWSER_HEADERS, timeout=SEARCH_TIMEOUT)
            if r.status_code != 200 or not r.text:
                last_err = "searx HTTP %s" % r.status_code
                continue
            out: List[Dict[str, Any]] = []
            for block in re.findall(r'<article class="result[^"]*">(.*?)</article>', r.text, re.S):
                m = re.search(r'class="result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
                if not m:
                    continue
                url = _clean_result_url(m.group(1))
                title = strip_tags(m.group(2))
                sm = re.search(r'class="result__snippet[^"]*"[^>]*>(.*?)</p>', block, re.S)
                snippet = strip_tags(sm.group(1)) if sm else ""
                if title and url:
                    out.append({"title": title, "url": url, "snippet": snippet, "source": "searx"})
                if len(out) >= count:
                    break
            if out:
                return out
            last_err = "searx returned no parsed results"
        except Exception as e:
            last_err = "searx error: " + str(e)[:120]
    raise RuntimeError(last_err)


_TEMPORAL_TERMS = {"latest", "newest", "current", "recent", "today", "todays", "now", "new", "updated", "recently"}
_TEMPORAL_RE = re.compile(r"\b(latest|newest|current|most recent|recent|today'?s?|right now|this year|updated)\b", re.I)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_GENERIC_NEWS_HOSTS = {"cnn.com", "bbc.co.uk", "bbc.com", "ndtv.com", "apnews.com", "hindustantimes.com",
                       "timesofindia.indiatimes.com", "news.google.com", "foxnews.com", "nbcnews.com", "abcnews.go.com"}


def _prepare_queries(query: str) -> Tuple[List[str], str]:
    """Return (searx query variants, bing query).

    Temporal queries get the current year appended (huge freshness win) and a cleaned
    variant without the leading temporal trigger ("latest ...") because Bing treats
    that word as a news-intent trigger and returns generic news homepages.
    """
    q = re.sub(r"\s+", " ", str(query or "")).strip()[:400]
    year = str(datetime.date.today().year)
    if _TEMPORAL_RE.search(q):
        has_year = bool(_YEAR_RE.search(q))
        first = q if has_year else (q + " " + year).strip()
        cleaned = re.sub(r"\b(?:latest|newest|current|most recent|recent|right now|today'?s?)\b\s*", "", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        second = cleaned if has_year else (cleaned + " " + year).strip()
        variants: List[str] = []
        for v in (first, second):
            v = v.strip()
            if v and v not in variants:
                variants.append(v)
        bing_q = cleaned or q
        if not has_year and year not in bing_q:
            bing_q = (bing_q + " " + year).strip()
        return variants or [q], bing_q
    return [q], q


_MONTH_TERMS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
                "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
                "sept", "oct", "nov", "dec"}


def _query_for_coverage(query: str) -> List[str]:
    """Terms that decide topical relevance: drop temporal words, years and months."""
    terms = [t for t in doc_retrieval.query_terms(query)
             if t not in _TEMPORAL_TERMS and t not in _MONTH_TERMS and not _YEAR_RE.fullmatch(t)]
    return terms or doc_retrieval.query_terms(query)


def _coverage(terms: List[str], item: Dict[str, Any]) -> float:
    """Query-term coverage, weighting the title higher than the snippet.

    A page whose title names the subject (for example "Node.js Releases") is far more
    likely to be on-topic than a tutorial that only mentions the words somewhere in its
    snippet, so title hits carry 55 percent of the score.
    """
    if not terms:
        return 0.0
    title = item.get("title") or ""
    snippet = item.get("snippet") or ""
    title_toks = set(doc_retrieval.tokenize(title))
    title_cov = sum(1 for t in terms if t in title_toks) / float(len(terms))
    if not snippet:
        return title_cov
    snippet_toks = set(doc_retrieval.tokenize(snippet))
    snippet_cov = sum(1 for t in terms if t in snippet_toks) / float(len(terms))
    if not title:
        return snippet_cov
    return 0.55 * title_cov + 0.45 * snippet_cov


def _recency_bonus(temporal: bool, item: Dict[str, Any]) -> float:
    """Freshness nudge for time-sensitive queries ("latest", "current", "today").

    Pages whose URL or title carries a recent year move up, old dated pages move down,
    undated pages stay neutral, and stable queries are never affected.
    """
    if not temporal:
        return 0.0
    year_now = datetime.date.today().year
    text = (item.get("url") or "") + " " + (item.get("title") or "")
    years = [int(y) for y in re.findall(r"\b(19[89]\d|20[0-3]\d)\b", text)]
    if not years:
        return 0.0
    age = year_now - max(years)
    if age <= 0:
        return 0.6
    if age == 1:
        return 0.3
    if age == 2:
        return 0.05
    return -min(1.2, 0.16 * (age - 1))


def _is_generic_news_portal(query_terms: List[str], item: Dict[str, Any]) -> bool:
    host = _site_of(item.get("url") or "")
    if host not in _GENERIC_NEWS_HOSTS:
        return False
    try:
        path = (urllib.parse.urlsplit(item.get("url") or "").path or "/").lower()
    except Exception:
        path = "/"
    title = (item.get("title") or "").lower()
    segments = [seg for seg in path.split("/") if seg]
    section_words = {"news", "world", "latest", "us", "uk", "india", "business", "technology", "tech", "politics",
                     "sport", "sports", "entertainment", "health", "science", "weather", "top", "stories", "topics"}
    landing = (not segments) or (len(segments) <= 2 and all(seg in section_words for seg in segments)) or "news.google.com" in host
    shallow = len(segments) <= 1
    noisy_title = any(k in title for k in ("latest news", "breaking news", "headlines", "home - ", "world | latest"))
    if landing or (shallow and noisy_title):
        return any(t not in ("news", "latest", "headline", "headlines", "world") for t in query_terms)
    return False


def search_web(query: str, count: int = SEARCH_COUNT) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Ensemble keyless search across SearXNG and Bing RSS, with Wikipedia as a fallback.

    Searches first; results are deduplicated, scored by query-term coverage, source
    consensus and rank, and filtered so generic news-homepage noise never reaches page
    fetching. No API keys and no MCP servers are used.
    """
    q = re.sub(r"\s+", " ", str(query or "")).strip()[:400]
    if not q:
        return [], "none", ["empty query"]
    variants, bing_q = _prepare_queries(q)
    terms = _query_for_coverage(q)
    temporal = bool(_TEMPORAL_RE.search(q))
    jobs: List[Tuple[str, Any]] = []
    for vi, v in enumerate(variants):
        jobs.append(("searx" if vi == 0 else "searx-alt", (lambda vv=v: _searx_search(vv, count=count))))
    jobs.append(("bing-in", lambda: _bing_rss(bing_q, count=count, cc="in")))
    jobs.append(("bing-us", lambda: _bing_rss(bing_q, count=count, cc="us")))
    if variants and variants[0] != bing_q:
        jobs.append(("bing-orig", lambda: _bing_rss(variants[0], count=count, cc="in")))
    errors: List[str] = []
    source_results: List[Tuple[str, List[Dict[str, Any]]]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(jobs))) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs}
        for fut in concurrent.futures.as_completed(futs):
            name = futs[fut]
            try:
                res = fut.result() or []
                if res:
                    source_results.append((name, res))
                else:
                    errors.append("%s: no results" % name)
            except Exception as e:
                errors.append("%s: %s" % (name, str(e)[:140]))
    # If both metasearch and RSS came back empty, try Bing's HTML results once.
    if not any(n.startswith("searx") for n, _ in source_results) and not any(n.startswith("bing") for n, _ in source_results):
        for cc in ("in", "us"):
            try:
                extra = _bing_html(bing_q, count=count, cc=cc)
                if extra:
                    source_results.append(("bing-html", extra))
                    break
            except Exception as e:
                errors.append("bing-html: %s" % (str(e)[:120]))

    def rank_sources(source_results: List[Tuple[str, List[Dict[str, Any]]]]) -> List[Tuple[float, Dict[str, Any]]]:
        merged: Dict[str, Dict[str, Any]] = {}
        for name, results in source_results:
            for rank, item in enumerate(results):
                key = _dedupe_key(item["url"])
                if not key:
                    continue
                slot = merged.setdefault(key, {"title": "", "url": item["url"], "snippet": "",
                                               "sources": [], "best_rank": 99, "source": name})
                if name not in slot["sources"]:
                    slot["sources"].append(name)
                slot["best_rank"] = min(slot["best_rank"], rank)
                if len(item.get("title") or "") > len(slot["title"]):
                    slot["title"] = item.get("title") or ""
                if len(item.get("snippet") or "") > len(slot["snippet"]):
                    slot["snippet"] = item.get("snippet") or ""
        ranked: List[Tuple[float, Dict[str, Any]]] = []
        fallback: List[Tuple[float, Dict[str, Any]]] = []
        for slot in merged.values():
            cov = _coverage(terms, slot)
            # Consensus counts distinct engines, capped so query variants do not inflate it.
            engines = {("searx" if s.startswith("searx") else s) for s in slot["sources"]}
            consensus = min(2, max(0, len(engines) - 1))
            src_bonus = 0.25 if any(s.startswith("searx") for s in slot["sources"]) else (0.10 if any(s.startswith("bing") for s in slot["sources"]) else -0.22)
            fresh = _recency_bonus(temporal, slot)
            score = cov * 2.2 + consensus * 0.42 + src_bonus + fresh - 0.05 * slot["best_rank"]
            if terms and cov <= 0.0 and consensus == 0:
                continue
            if _is_generic_news_portal(terms, slot) and len(terms) > 1:
                continue
            # Keep on-topic results (at least 55 percent weighted term coverage, or
            # confirmed by two engines); weaker leads are only used if too few remain.
            if cov >= 0.55 or consensus >= 1:
                ranked.append((score, slot))
            else:
                fallback.append((score, slot))
        if len(ranked) < 3:
            ranked.extend(sorted(fallback, key=lambda x: -x[0])[:max(0, 4 - len(ranked))])
        ranked.sort(key=lambda x: -x[0])
        return ranked

    def sort_sources() -> None:
        # Deterministic priority (metasearch, then Bing, then Wikipedia) so the URL kept
        # for a deduplicated result never depends on thread completion order.
        def key(pair: Tuple[str, List[Dict[str, Any]]]) -> Tuple[int, int]:
            name = pair[0]
            order = {"searx": (0, 0), "searx-alt": (0, 1), "bing-in": (1, 0), "bing-us": (1, 1),
                     "bing-orig": (1, 2), "bing-html": (1, 3)}
            return order.get(name, (2, 0))

        source_results.sort(key=key)

    sort_sources()
    ranked = rank_sources(source_results)
    if len(ranked) < 3:
        try:
            wiki = _wikipedia_search(q, count=6)
            if wiki:
                source_results.append(("wikipedia", wiki))
                sort_sources()
                ranked = rank_sources(source_results)
        except Exception as e:
            errors.append("wikipedia: %s" % (str(e)[:120]))
    if not ranked:
        return [], "none", errors + ["all candidates filtered as irrelevant"]
    out: List[Dict[str, Any]] = []
    per_domain: Dict[str, int] = {}
    wiki_count = 0
    for score, slot in ranked:
        dom = _site_of(slot["url"])
        if dom and per_domain.get(dom, 0) >= 2:
            continue
        if dom == "en.wikipedia.org":
            if wiki_count >= 2:
                continue
            wiki_count += 1
        if dom:
            per_domain[dom] = per_domain.get(dom, 0) + 1
        item = dict(slot)
        item["score"] = round(score, 3)
        item["coverage"] = round(_coverage(terms, slot), 3)
        item["source"] = "+".join(slot["sources"])
        out.append(item)
        if len(out) >= count:
            break
    names = sorted({("searx" if n.startswith("searx") else "bing" if n.startswith("bing") else n) for n, _ in source_results})
    engine = "+".join(names)
    return out, engine, errors


def _validate_public_url_pinned(url: str) -> Tuple[str, str]:
    """Validate a public http(s) URL and return (raw, validated IP to connect to)."""
    raw = str(url or "").strip()
    try:
        p = urllib.parse.urlsplit(raw)
    except Exception:
        raise UnsafeUrl("invalid URL")
    if p.scheme not in ("http", "https"):
        raise UnsafeUrl("only http and https URLs are supported")
    if p.username or p.password:
        raise UnsafeUrl("URLs with credentials are not allowed")
    host = (p.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeUrl("missing host")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        raise UnsafeUrl("local hostnames are not allowed")
    try:
        port = p.port
    except Exception:
        raise UnsafeUrl("invalid port")
    if port is not None and port not in (80, 443):
        raise UnsafeUrl("only web ports 80 and 443 are allowed")
    try:
        infos = socket.getaddrinfo(host, port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise UnsafeUrl("host could not be resolved")
    if not infos:
        raise UnsafeUrl("host could not be resolved")
    pinned = ""
    for info in infos:
        addr = str(info[4][0]).split("%")[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise UnsafeUrl("invalid resolved address")
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified or not ip.is_global:
            raise UnsafeUrl("private or reserved network addresses are not allowed")
        if not pinned:
            pinned = addr
    if not pinned:
        raise UnsafeUrl("host could not be resolved")
    return raw, pinned


def validate_public_url(url: str) -> str:
    """Allow only public http(s) URLs; block localhost, private and link-local targets."""
    return _validate_public_url_pinned(url)[0]


class _PlainHTMLText(HTMLParser):
    """Small deterministic fallback extractor when trafilatura returns too little."""
    SKIP = {"script", "style", "noscript", "svg", "canvas", "nav", "footer", "form", "template", "iframe"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.parts: List[str] = []
        self.title_parts: List[str] = []
        self._in_title = False
        self.meta_description = ""

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = (tag or "").lower()
        if t in self.SKIP:
            self._skip += 1
        elif t == "title":
            self._in_title = True
        elif t == "meta":
            ad = {k.lower(): (v or "") for k, v in attrs}
            if ad.get("name", "").lower() == "description" or ad.get("property", "").lower() == "og:description":
                if not self.meta_description:
                    self.meta_description = ad.get("content", "")
        elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "section", "article", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = (tag or "").lower()
        if t in self.SKIP and self._skip > 0:
            self._skip -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip:
            return
        s = data.strip()
        if s:
            self.parts.append(s + " ")

    def text(self) -> str:
        return re.sub(r"[ \t]+", " ", "".join(self.parts)).strip()


def _decode_html(raw: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    enc = (m.group(1) if m else "") or "utf-8"
    try:
        return raw.decode(enc, "replace")
    except Exception:
        return raw.decode("utf-8", "replace")


def _extract_html(raw: bytes, content_type: str, final_url: str, fallback_title: str = "") -> Dict[str, Any]:
    html_str = _decode_html(raw, content_type)
    text = ""
    title = ""
    published = ""
    sitename = ""
    if html_str:
        try:
            import trafilatura
            j = trafilatura.extract(
                html_str, url=final_url, include_comments=False, include_tables=False,
                favor_precision=True, with_metadata=True, output_format="json",
            )
            if j:
                d = json.loads(j)
                text = clean_text(d.get("text") or "")
                title = clean_text(d.get("title") or "")
                published = clean_text(d.get("date") or "")
                sitename = clean_text(d.get("sitename") or "")
        except Exception:
            pass
    if len(text) < MIN_PAGE_CHARS:
        try:
            parser = _PlainHTMLText()
            parser.feed(html_str or "")
            fallback = clean_text(parser.text())
            if len(fallback) > len(text):
                text = fallback
            if not title:
                title = clean_text(" ".join(parser.title_parts))
            if not published and parser.meta_description:
                published = ""
        except Exception:
            pass
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html_str or "", re.I | re.S)
        title = strip_tags(m.group(1)) if m else ""
    if not title:
        title = fallback_title
    return {"text": text, "title": title, "published": published, "sitename": sitename}


def _extract_bytes(raw: bytes, content_type: str, final_url: str, fallback_title: str = "") -> Dict[str, Any]:
    ct = (content_type or "").lower()
    path = urllib.parse.urlsplit(final_url).path or ""
    filename = urllib.parse.unquote(path.rsplit("/", 1)[-1]) or "document"
    if "html" in ct or not ct:
        res = _extract_html(raw, ct, final_url, fallback_title)
        res["format"] = "html"
        return res
    if "pdf" in ct or filename.lower().endswith(".pdf"):
        try:
            import file_ingest
            ing = file_ingest.extract_text(filename if filename.lower().endswith(".pdf") else filename + ".pdf",
                                          "application/pdf", raw, max_chars=180000)
            if ing.get("ok"):
                return {"text": clean_text(ing.get("text") or ""), "title": clean_text(ing.get("title") or fallback_title or filename),
                        "published": "", "sitename": "", "format": "pdf"}
            return {"text": "", "title": fallback_title or filename, "published": "", "sitename": "", "format": "pdf",
                    "error": ing.get("error") or "pdf extraction failed"}
        except Exception as e:
            return {"text": "", "title": fallback_title or filename, "published": "", "sitename": "", "format": "pdf",
                    "error": str(e)[:200]}
    if "wordprocessingml" in ct or filename.lower().endswith(".docx"):
        try:
            import file_ingest
            ing = file_ingest.extract_text(filename, ct or "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                          raw, max_chars=180000)
            if ing.get("ok"):
                return {"text": clean_text(ing.get("text") or ""), "title": fallback_title or filename, "published": "",
                        "sitename": "", "format": "docx"}
        except Exception:
            pass
    if any(t in ct for t in ("text/plain", "text/markdown", "text/csv", "application/json", "application/xml", "text/xml", "rss+xml")):
        text = clean_text(_decode_html(raw, ct))
        first_line = (text.splitlines()[0][:120] if text else "") or filename
        return {"text": text, "title": fallback_title or first_line, "published": "", "sitename": "", "format": "text"}
    return {"text": "", "title": fallback_title or filename, "published": "", "sitename": "", "format": ct or "binary",
            "error": "unsupported content type: " + (ct or "unknown")}


def _site_of(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _finish_fetch(raw: bytes, ctype: str, current: str, url: str, max_chars: int, t0: float) -> Dict[str, Any]:
    ex = _extract_bytes(raw, ctype, current)
    text = clean_text(ex.get("text") or "")[:max_chars]
    if len(text) < MIN_PAGE_CHARS:
        return {"ok": False, "url": url, "final_url": current, "title": ex.get("title") or "",
                "error": ex.get("error") or "page had too little readable text (%d chars)" % len(text)}
    title = clean_text(ex.get("title") or "")
    if not title:
        title = _site_of(current) or current
    if len(title) > 200:
        title = title[:197].rstrip() + "..."
    return {
        "ok": True, "url": url, "final_url": current, "title": title,
        "site": clean_text(ex.get("sitename") or "") or _site_of(current),
        "published": clean_text(ex.get("published") or ""),
        "format": ex.get("format") or "html", "text": text, "chars": len(text),
        "elapsed": round(time.time() - t0, 2),
    }


_ALLOWED_CTYPE_KEYS = ("html", "text", "json", "xml", "pdf", "wordprocessingml", "octet-stream")


def _fetch_url_pinned(url: str, timeout: Tuple[float, float], max_bytes: int, max_chars: int) -> Dict[str, Any]:
    """Production fetch path pinned to the validated DNS answer (no DNS-rebinding TOCTOU)."""
    t0 = time.time()
    current = str(url or "").strip()
    try:
        read_timeout = timeout[1] if isinstance(timeout, (tuple, list)) and len(timeout) > 1 else timeout
    except Exception:
        read_timeout = 11.0
    try:
        wait = max(1.0, min(float(read_timeout or 11.0), 30.0))
    except (TypeError, ValueError, OverflowError):
        wait = 11.0
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            current, pinned_ip = _validate_public_url_pinned(current)
            opener = urllib.request.build_opener(
                feed_fetch._NoRedirect(), feed_fetch._PinnedHTTPHandler(pinned_ip),
                feed_fetch._PinnedHTTPSHandler(pinned_ip))
            req = urllib.request.Request(current, headers=dict(_BROWSER_HEADERS), method="GET")
            try:
                resp = opener.open(req, timeout=wait)
            except urllib.error.HTTPError as exc:
                code = int(getattr(exc, "code", 0) or 0)
                if code in (301, 302, 303, 307, 308):
                    loc = exc.headers.get("Location") if exc.headers else None
                    try:
                        exc.close()
                    except Exception:
                        pass
                    if not loc:
                        return {"ok": False, "url": url, "final_url": current, "status": code,
                                "error": "HTTP %d" % code}
                    current = urllib.parse.urljoin(current, loc)
                    continue
                try:
                    exc.close()
                except Exception:
                    pass
                return {"ok": False, "url": url, "final_url": current, "status": code,
                        "error": "HTTP %d" % code}
            try:
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location") if resp.headers else None
                    if not loc:
                        return {"ok": False, "url": url, "final_url": current, "status": int(resp.status),
                                "error": "redirect without a Location header"}
                    current = urllib.parse.urljoin(current, loc)
                    continue
                if resp.status < 200 or resp.status >= 300:
                    return {"ok": False, "url": url, "final_url": current, "status": int(resp.status),
                            "error": "HTTP %d" % int(resp.status)}
                ctype = str(resp.headers.get("Content-Type") or "").lower() if resp.headers else ""
                if ctype and not any(k in ctype for k in _ALLOWED_CTYPE_KEYS):
                    return {"ok": False, "url": url, "final_url": current,
                            "error": "unsupported content type: " + ctype[:60]}
                raw = resp.read(max_bytes + 1) or b""
                if len(raw) > max_bytes:
                    raw = raw[:max_bytes]
                return _finish_fetch(raw, ctype, current, url, max_chars, t0)
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        return {"ok": False, "url": url, "error": "too many redirects"}
    except UnsafeUrl as e:
        return {"ok": False, "url": url, "error": "unsafe URL: " + str(e)}
    except (TimeoutError, socket.timeout):
        return {"ok": False, "url": url, "error": "timed out"}
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
            return {"ok": False, "url": url, "error": "timed out"}
        return {"ok": False, "url": url, "error": str(reason)[:160]}
    except Exception as e:
        return {"ok": False, "url": url, "error": str(e)[:160]}


def fetch_url(url: str, query: str = "", timeout: Tuple[float, float] = PAGE_TIMEOUT,
              max_bytes: int = MAX_RAW_BYTES, max_chars: int = 180000,
              session: Optional[requests.Session] = None) -> Dict[str, Any]:
    """Fetch and extract one public web page; never raises."""
    if session is None:
        return _fetch_url_pinned(url, timeout, max_bytes, max_chars)
    t0 = time.time()
    sess = session
    current = str(url or "").strip()
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            current = validate_public_url(current)
            r = sess.get(current, headers=_BROWSER_HEADERS, timeout=timeout, stream=True, allow_redirects=False)
            try:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    loc = urllib.parse.urljoin(current, r.headers["location"])
                    r.close()
                    current = loc
                    continue
                break
            except Exception:
                r.close()
                raise
        else:
            return {"ok": False, "url": url, "error": "too many redirects"}
        try:
            if r.status_code < 200 or r.status_code >= 300:
                return {"ok": False, "url": url, "final_url": current, "status": r.status_code,
                        "error": "HTTP %s" % r.status_code}
            ctype = str(r.headers.get("Content-Type") or "").lower()
            if ctype and not any(k in ctype for k in _ALLOWED_CTYPE_KEYS):
                return {"ok": False, "url": url, "final_url": current, "error": "unsupported content type: " + ctype[:60]}
            chunks: List[bytes] = []
            total = 0
            for chunk in r.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total >= max_bytes:
                    break
            raw = b"".join(chunks)[:max_bytes]
        finally:
            try: r.close()
            except Exception: pass
        return _finish_fetch(raw, ctype, current, url, max_chars, t0)
    except UnsafeUrl as e:
        return {"ok": False, "url": url, "error": "unsafe URL: " + str(e)}
    except requests.Timeout:
        return {"ok": False, "url": url, "error": "timed out"}
    except Exception as e:
        return {"ok": False, "url": url, "error": str(e)[:160]}


def _page_excerpt(query: str, text: str, budget: int) -> Tuple[str, bool]:
    """Return page text, or ranked excerpts when it exceeds the per-page budget."""
    if len(text) <= budget:
        return text, False
    passages, total, matched = doc_retrieval.select_passages(query, text, budget_chars=max(800, budget - 120), max_passages=6)
    if not passages:
        return text[:budget], True
    parts = []
    if not matched:
        parts.append("[No direct keyword hits; showing evenly spread excerpts.]")
    for p in passages:
        parts.append("[Excerpt %d of %d]\n%s" % (p['index'], p['total'], p['text']))
    out = "\n\n".join(parts)
    return out[:budget], True


def research(query: str = "", urls: Optional[List[str]] = None, max_pages: int = DEFAULT_MAX_PAGES,
             total_chars: int = DEFAULT_TOTAL_CHARS, fetch_workers: int = 6) -> Dict[str, Any]:
    """Search (unless only URLs are given), read up to ``max_pages`` pages and build an evidence brief."""
    t0 = time.time()
    q = re.sub(r"\s+", " ", _fix_dashes(str(query or ""))).strip()[:500]
    max_pages = max(1, min(int(max_pages or DEFAULT_MAX_PAGES), MAX_PAGES_LIMIT))
    total_chars = max(4000, min(int(total_chars or DEFAULT_TOTAL_CHARS), 46000))
    direct_urls: List[str] = []
    for u in (urls or []):
        cu = _clean_result_url(u)
        if cu and cu not in direct_urls:
            direct_urls.append(cu)
    candidates: List[Dict[str, Any]] = []
    seen = set()
    for u in direct_urls:
        key = _dedupe_key(u)
        if key in seen:
            continue
        seen.add(key)
        candidates.append({"title": "", "url": u, "snippet": "", "origin": "direct"})
    engine = "direct"
    search_errors: List[str] = []
    if q:
        results, engine, search_errors = search_web(q, count=max(SEARCH_COUNT, 12))
        per_domain: Dict[str, int] = {}
        for item in results:
            u = item["url"]
            key = _dedupe_key(u)
            if key in seen:
                continue
            dom = _site_of(u)
            if dom and per_domain.get(dom, 0) >= 2:
                continue
            if dom:
                per_domain[dom] = per_domain.get(dom, 0) + 1
            seen.add(key)
            candidates.append({"title": item.get("title") or "", "url": u,
                               "snippet": item.get("snippet") or "", "origin": item.get("source") or engine})
    if not candidates:
        return {"ok": False, "query": q, "engine": engine, "queries": [q] if q else [],
                "error": "No web results found" + (" (" + "; ".join(search_errors) + ")" if search_errors else ""),
                "sources": [], "context": "", "pages_read": 0, "elapsed": round(time.time() - t0, 2)}

    pool = candidates[:max_pages + CANDIDATE_EXTRA]
    fetched: List[Dict[str, Any]] = []
    workers = max(1, min(int(fetch_workers or 6), len(pool)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        future_map = {ex.submit(fetch_url, c["url"], q): idx for idx, c in enumerate(pool)}
        results_by_idx: Dict[int, Dict[str, Any]] = {}
        for fut in concurrent.futures.as_completed(future_map):
            idx = future_map[fut]
            try:
                results_by_idx[idx] = fut.result()
            except Exception as e:
                results_by_idx[idx] = {"ok": False, "url": pool[idx]["url"], "error": str(e)[:120]}
    fetch_errors: List[str] = []
    for idx in range(len(pool)):
        res = results_by_idx.get(idx) or {"ok": False, "url": pool[idx]["url"], "error": "no result"}
        cand = pool[idx]
        if res.get("ok"):
            res = dict(res)
            if not res.get("title") or len(str(res.get("title"))) < 3:
                res["title"] = cand.get("title") or res.get("site") or "Source"
            res["candidate_title"] = cand.get("title") or ""
            res["snippet"] = cand.get("snippet") or ""
            res["origin"] = cand.get("origin") or ""
            fetched.append(res)
            if len(fetched) >= max_pages:
                break
        else:
            fetch_errors.append("%s: %s" % (pool[idx]["url"], res.get("error", "failed")))

    fetched = fetched[:max_pages]
    if not fetched:
        # Search snippets are still useful evidence when every page blocked us.
        snippet_lines = []
        sources: List[Dict[str, Any]] = []
        for cand in pool[:max_pages]:
            if not (cand.get("title") or cand.get("snippet")):
                continue
            n = len(sources) + 1
            sources.append({"n": n, "title": cand.get("title") or _site_of(cand["url"]) or "Source",
                            "url": cand["url"], "site": _site_of(cand["url"]), "published": "",
                            "fetched": False, "chars": len(cand.get("snippet") or "")})
            snippet_lines.append("[Source %d] %s\nURL: %s\nSite: %s\nSearch snippet: %s" % (
                n, cand.get("title") or "Source", cand["url"], _site_of(cand["url"]), cand.get("snippet") or "(no snippet)"))
        if not snippet_lines:
            return {"ok": False, "query": q, "engine": engine, "queries": [q] if q else [],
                    "error": "Could not read any web pages" + (" (" + "; ".join(fetch_errors[:3]) + ")" if fetch_errors else ""),
                    "sources": [], "context": "", "pages_read": 0, "elapsed": round(time.time() - t0, 2)}
        header = ('Web research for: "%s"\nSearch: %s | Today: %s | Pages read: 0 (pages blocked; only search snippets are available)\n'
                  'Use these snippets as leads and be explicit about uncertainty; do not invent details beyond them.\n' % (q, engine, TODAY()))
        context = (header + "\n" + "\n\n".join(snippet_lines))[:total_chars]
        return {"ok": True, "query": q, "engine": engine, "queries": [q] if q else [], "sources": sources,
                "context": context, "pages_read": 0, "snippets_only": True,
                "errors": (search_errors + fetch_errors)[:6], "elapsed": round(time.time() - t0, 2)}

    # Build the evidence brief within the total character budget.
    def make_header(n_pages: int) -> str:
        return ('Web research for: "%s"\nSearch: %s | Today: %s | Read %d web page%s.\n'
                'Use this evidence first for factual claims; refer to sources by name or [number], and never invent facts or URLs that are not supported above.\n'
                % (q or "(direct URLs)", engine, TODAY(), n_pages, "" if n_pages == 1 else "s"))

    header = make_header(len(fetched))
    fixed = len(header) + 20
    per_page = min(PER_PAGE_CHARS, max(1200, (total_chars - fixed) // max(1, len(fetched))))
    blocks: List[str] = []
    sources: List[Dict[str, Any]] = []
    used = fixed
    for i, page in enumerate(fetched, 1):
        remaining = total_chars - used
        if remaining < 500 and blocks:
            break
        budget = max(400, min(per_page, remaining - 360))
        excerpt, excerpted = _page_excerpt(q, page["text"], budget)
        block_head = "[Source %d] %s\nURL: %s\nSite: %s | Published: %s%s" % (
            i, page["title"], page["final_url"], page["site"] or _site_of(page["final_url"]),
            page.get("published") or "unknown", " | format: " + page.get("format", "html"))
        block = block_head + "\n" + excerpt
        if len(block) > remaining:
            block = block[:max(0, remaining - 1)].rstrip()
        if len(block) < 120:
            break
        blocks.append(block)
        used += len(block) + 2
        sources.append({
            "n": i, "title": page["title"], "url": page["final_url"],
            "site": page["site"] or _site_of(page["final_url"]),
            "published": page.get("published") or "", "fetched": True,
            "chars": page.get("chars", len(page["text"])), "excerpted": bool(excerpted),
        })
    if len(sources) != len(fetched):
        header = make_header(len(sources))
    context = (header + "\n" + "\n\n".join(blocks)).strip()
    return {
        "ok": True, "query": q, "engine": engine, "queries": [q] if q else [],
        "sources": sources, "context": context, "pages_read": len(sources),
        "candidates": len(pool), "errors": (search_errors + fetch_errors)[:8],
        "elapsed": round(time.time() - t0, 2),
    }


def _cli() -> int:
    try:
        raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
        req = json.loads(raw or '{}')
        if not isinstance(req, dict):
            raise ValueError("request must be a JSON object")
        action = req.get("action") or "research"
        if action not in ("research", "web_research"):
            raise ValueError("unknown action: %s" % action)
        out = research(
            query=str(req.get("query") or ""),
            urls=req.get("urls") if isinstance(req.get("urls"), list) else [],
            max_pages=req.get("max_pages") or DEFAULT_MAX_PAGES,
            total_chars=req.get("total_chars") or DEFAULT_TOTAL_CHARS,
        )
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)[:400], "query": "", "sources": [], "context": ""}))
        return 0


if __name__ == "__main__":
    sys.exit(_cli())
