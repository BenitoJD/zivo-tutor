#!/usr/bin/env python3
"""Previous-year question paper crawler for the MCQ supply pipeline.

The Prep desk's "Previous year question papers" shelf is fed from the open web
by a durable, self-expanding crawl loop:

1. ``catalog_ops.ops_tick`` asks :func:`plan_paper_refresh` for work. The planner
   seeds search queries for every exam family and recent year, keeps a frontier
   of discovered paper and answer-key links (``catalog.paper_sources``), and
   enqueues one bounded ``papers_refresh`` task whenever queries or links are
   due.
2. The ETA IO handler :func:`handle_papers_refresh_task` runs
   :func:`run_cycle`. A cycle claims a few due queries, searches the keyless
   public web index, queues every plausible paper URL it finds, then fetches a
   bounded batch of due links (SSRF-safe, pinned DNS, size capped). PDFs use the
   local text/OCR extractor and a two-column layout pass; HTML pages also yield
   follow-up links (marking schemes, answer keys and more papers).
3. Each document is parsed into four-option MCQs. Embedded answers are used
   first; separate numbered answer keys (``1 (b) 2 (c) ...``) are matched by
   question number or stored in ``catalog.paper_answer_keys`` for a later
   pairing. Parsed items are mapped to catalog topics, de-duplicated by the
   global question fingerprint and published as ``single_best`` items tagged
   ``source_ref.kind = 'previous_year'`` and ``payload.previous_year``.
4. Queries, index pages and follow-up answer-key searches are re-armed after a
   cooldown, so the crawler keeps discovering newly released papers and keys
   instead of stopping after one pass.

Every step is idempotent: URLs, query strings and question fingerprints are
unique keys, and a cycle can be repeated safely after a failure.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import html as html_lib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import catalog_ops
import catalog_supply
import exam_analysis
import exam_directory
import flags
import history_db
import mcq_eval
import mcq_formats
import mcq_standalone
import mcq_uniqueness
import quiz_packs

KIND_REFRESH = "papers_refresh"
NODE_PAPERS_REFRESH = "zivo.catalog.papers_refresh"
PIPELINE_PAPERS = "catalog.papers_refresh"
SOURCE_KIND = "previous_year"
SUBJECT_KIND = "previous_year"

DEFAULT_REFRESH_INTERVAL = 600
DEFAULT_RETRY_SEC = 600
DEFAULT_QUERY_COOLDOWN = 2 * 86400
DEFAULT_FOLLOWUP_COOLDOWN = 6 * 3600
DEFAULT_SYLLABUS_COOLDOWN = 7 * 86400
DEFAULT_DISCOVERY_COOLDOWN = 3 * 86400
DEFAULT_LINK_REQUEUE = 2 * 86400
DEFAULT_MAX_QUERIES_PER_CYCLE = 8
DEFAULT_MAX_LINKS_PER_CYCLE = 12
DEFAULT_SEARCH_COUNT = 8
DEFAULT_YEARS_BACK = 8
DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_LINKS_PER_PAGE = 24
DEFAULT_LINK_SCAN_LIMIT = 240
DEFAULT_MAX_QUESTIONS_PER_PAPER = 200
DEFAULT_FETCH_MAX_BYTES = 18 * 1024 * 1024
DEFAULT_FETCH_TIMEOUT = 22.0
DEFAULT_SEARCH_WORKERS = 3
DEFAULT_FETCH_WORKERS = 4

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_WS_RE = re.compile(r"\s+")
_SPACE_GAP_RE = re.compile(r"\s{3,}")

# Exam families used to seed the query queue. Slugs match catalog exams where
# one exists; extra families (GATE, CAT) are valid PYQ shelves of their own.
# Exam families come from the India-focused directory module so every curated
# and discovered English-medium exam feeds the same query and publish pipeline.
PAPER_EXAMS: Tuple[Dict[str, Any], ...] = tuple(exam_directory.CURATED_EXAMS)
EXAM_BY_SLUG: Dict[str, Dict[str, Any]] = {e["slug"]: e for e in PAPER_EXAMS}

SEED_INDEX_PAGES: Tuple[Dict[str, Any], ...] = (
    {"url": "https://cbseacademic.nic.in/sqp_classx_2025-26.html", "exam_slug": "school-boards",
     "title": "CBSE Class X sample question papers and marking schemes", "priority": 95},
    {"url": "https://cbseacademic.nic.in/sqp_classxii_2025-26.html", "exam_slug": "school-boards",
     "title": "CBSE Class XII sample question papers and marking schemes", "priority": 95},
    {"url": "https://www.cbse.gov.in/CBSENEW/question-paper.html", "exam_slug": "school-boards",
     "title": "CBSE previous year board question papers", "priority": 95},
    {"url": "https://www.upsc.gov.in/examinations/previous-question-papers", "exam_slug": "upsc-cse-prelims",
     "title": "UPSC previous question papers", "priority": 95},
    {"url": "https://ctet.nic.in/question-paper-dec-2024", "exam_slug": "ctet-tet",
     "title": "CTET December 2024 question papers", "priority": 90},
)

TRUSTED_PAPER_DOMAINS: Tuple[str, ...] = (
    # Official exam bodies and boards
    "upsc.gov.in", "cbse.gov.in", "cbseacademic.nic.in", "nta.ac.in", "ssc.gov.in", "ibps.in",
    "indianrailways.gov.in", "rrbcdg.gov.in", "ctet.nic.in", "ncert.nic.in", "cisce.org",
    "education.gov.in", "gate.iitb.ac.in", "iimcat.ac.in",
    # Established exam-prep and question-bank desks
    "examveda.com", "indiabix.com", "gktoday.in", "testbook.com", "careerpower.in", "adda247.com",
    "prepp.in", "byjus.com", "vedantu.com", "shaalaa.com", "learncbse.in", "teachoo.com",
    "meritnation.com", "selfstudys.com", "toppr.com", "jagranjosh.com", "collegedunia.com",
    "careers360.com", "pw.live", "allen.ac.in", "aakash.ac.in", "unacademy.com",
    "learnpro.in", "iquorbit.com", "neetmind.com", "learnwithanil.in", "examside.com",
    "tiwariacademy.com", "oswalpublishers.com", "oswaalbooks.com",
)
TRUSTED_SUFFIXES = (".gov.in", ".nic.in", ".gov", ".mil", ".int", ".ac.in", ".edu.in", ".edu")

BLOCKED_HOSTS: Tuple[str, ...] = (
    "youtube.com", "youtu.be", "facebook.com", "instagram.com", "x.com", "twitter.com",
    "linkedin.com", "pinterest.com", "telegram.org", "t.me", "whatsapp.com", "tiktok.com",
    "scribd.com", "slideshare.net", "google.com", "bing.com", "amazon.in", "amazon.com",
    "flipkart.com", "quora.com", "reddit.com", "wikipedia.org",
)
_BAD_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".mp4", ".mp3", ".wav",
    ".rar", ".7z", ".apk", ".exe", ".css", ".js", ".json", ".xml", ".ico", ".woff", ".woff2",
)
_PAPER_HINTS = (
    "question", "paper", "pyq", "previous", "previous-year", "past", "answer", "key", "solution",
    "marking", "sample", "solved", "exam-paper", "question-paper", "question_bank", "question-bank",
    "sqp", "marking-scheme", "answer-key", "syllabus", "blueprint", "exam-pattern",
)
_ANSWER_KEY_HINTS = (
    "answer-key", "answer_key", "answer key", "answerkey", "marking-scheme", "marking_scheme",
    "marking scheme", "official-answer", "answer-sheet", "solutions", "-ms.pdf", "_ms.pdf", " ms.pdf",
)
_REJECT_URL_WORDS = (
    "login", "signup", "sign-up", "register", "cart", "checkout", "admit-card", "admit_card",
    "result-", "results-", "cutoff", "cut-off", "notification", "eligibility",
    "exam-date", "exam-date", "vacancy", "salary", "admission", "counselling", "counseling",
    "college-predictor", "rank-predictor",
)
_BLOCKED_QUERY_YEARS = ("2027",)


class PapersError(catalog_supply.SupplyError):
    code = "papers_refresh_failed"
    terminal = False


class PapersTerminalError(catalog_supply.SupplyTerminalError):
    code = "papers_refresh_unavailable"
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
    return flags.flag("ZIVO_CATALOG_PAPERS", True) and catalog_supply.supply_enabled()


def refresh_interval() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_INTERVAL_SEC", DEFAULT_REFRESH_INTERVAL, 0, 7 * 86400)


def retry_seconds() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_RETRY_SEC", DEFAULT_RETRY_SEC, 0, 86400)


def query_cooldown() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_QUERY_COOLDOWN_SEC", DEFAULT_QUERY_COOLDOWN, 60, 30 * 86400)


def followup_cooldown() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_FOLLOWUP_COOLDOWN_SEC", DEFAULT_FOLLOWUP_COOLDOWN, 60, 7 * 86400)


def syllabus_cooldown() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_SYLLABUS_COOLDOWN_SEC", DEFAULT_SYLLABUS_COOLDOWN, 300, 60 * 86400)


def discovery_cooldown() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_DISCOVERY_COOLDOWN_SEC", DEFAULT_DISCOVERY_COOLDOWN, 300, 60 * 86400)


def link_requeue_seconds() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_LINK_REQUEUE_SEC", DEFAULT_LINK_REQUEUE, 600, 30 * 86400)


def max_queries_per_cycle() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_MAX_QUERIES", DEFAULT_MAX_QUERIES_PER_CYCLE, 0, 40)


def max_links_per_cycle() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_MAX_LINKS", DEFAULT_MAX_LINKS_PER_CYCLE, 1, 40)


def max_depth() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_MAX_DEPTH", DEFAULT_MAX_DEPTH, 0, 4)


def max_questions_per_paper() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_MAX_QUESTIONS", DEFAULT_MAX_QUESTIONS_PER_PAPER, 10, 400)


def years_back() -> int:
    return _env_int("ZIVO_CATALOG_PAPERS_YEARS_BACK", DEFAULT_YEARS_BACK, 1, 20)


def today_iso(now: Optional[datetime.datetime] = None) -> str:
    forced = str(os.environ.get("ZIVO_CATALOG_PAPERS_TODAY") or "").strip()
    if forced and re.fullmatch(r"\d{4}-\d{2}-\d{2}", forced):
        return forced
    import catalog_news

    if now is not None:
        day = now.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date()
        return day.isoformat()
    return catalog_news.today_iso()


def _jsonb(value: Any):
    return history_db._jsonb(value)


def _dash_clean(value: Any) -> str:
    text = _LONG_DASH_RE.sub("-", str(value if value is not None else ""))
    text = text.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return text.replace("\u00a0", " ").replace("\u2011", "-")


def _narrow(value: Any, limit: int = 300) -> str:
    return _WS_RE.sub(" ", _dash_clean(value)).strip()[: int(limit)]


def _host(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower().strip(".")
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def canonical_url(url: str) -> str:
    raw = html_lib.unescape(str(url or "").strip())
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    kept = []
    for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=False):
        low = key.lower()
        if low.startswith(("utm_", "at_", "ref_")) or low in (
            "gclid", "fbclid", "mc_cid", "mc_eid", "cmpid", "oc", "smid",
        ):
            continue
        kept.append((key, value))
    query = urllib.parse.urlencode(kept)
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return "%s://%s%s%s" % (
        parts.scheme.lower(), (parts.hostname or "").lower(), path, ("?" + query) if query else "",
    )


def trust_rank(url: str) -> int:
    host = _host(url)
    if not host:
        return 0
    for exam in PAPER_EXAMS:
        for domain in exam.get("official_domains") or ():
            if host == domain or host.endswith("." + domain):
                return 3
    if host.endswith(TRUSTED_SUFFIXES):
        return 3
    if any(host == d or host.endswith("." + d) for d in TRUSTED_PAPER_DOMAINS):
        return 2
    return 1


def _is_blocked_host(host: str) -> bool:
    if not host or host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        return True
    return any(host == d or host.endswith("." + d) for d in BLOCKED_HOSTS)


def acceptable_url(url: str, *, title: str = "") -> bool:
    """True when a URL looks like a public paper, answer key or question index."""
    raw = str(url or "").strip()
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = _host(raw)
    if _is_blocked_host(host):
        return False
    path = urllib.parse.unquote(parts.path or "").lower()
    for ext in _BAD_EXTENSIONS:
        if path.endswith(ext):
            return False
    if path.endswith(".pdf"):
        return True
    if path.endswith(".zip"):
        return trust_rank(url) >= 2
    probe = " ".join([path, (parts.query or "").lower(), str(title or "").lower()])
    if any(word in probe for word in _REJECT_URL_WORDS):
        return False
    return any(hint in probe for hint in _PAPER_HINTS)


def looks_like_answer_key(url: str, title: str = "") -> bool:
    probe = " ".join([urllib.parse.unquote(str(url or "")).lower(), str(title or "").lower()])
    return any(hint in probe for hint in _ANSWER_KEY_HINTS)


_SYLLABUS_HINTS = ("syllabus", "blueprint", "exam-pattern", "exam pattern", "scheme of examination")


def looks_like_syllabus(url: str, title: str = "") -> bool:
    probe = " ".join([urllib.parse.unquote(str(url or "")).lower(), str(title or "").lower()])
    if looks_like_answer_key(url, title):
        return False
    return any(hint in probe for hint in _SYLLABUS_HINTS)


def _source_priority(url: str, kind: str = "paper") -> int:
    score = 20 + trust_rank(url) * 10
    path = urllib.parse.urlsplit(str(url or "")).path.lower()
    if path.endswith(".pdf"):
        score += 6
    if kind == "answer_key":
        score += 4
    if kind == "syllabus":
        score += 3
    if kind == "index":
        score += 30
    return min(100, score)


def infer_year(text: str, url: str = "", fallback: Optional[int] = None) -> Optional[int]:
    current = int(today_iso()[:4])
    for probe in (str(url or ""), str(text or "")):
        if not probe:
            continue
        years = [int(y) for y in re.findall(r"\b(20(?:1[4-9]|2[0-9]))\b", probe)]
        years = [y for y in years if 2014 <= y <= current + 1]
        if years:
            # Session labels like 2025-26 prefer the starting exam year.
            if re.search(r"(20\d{2})\s*[-/]\s*(\d{2})\b", probe):
                m = re.search(r"(20\d{2})\s*[-/]\s*(\d{2})\b", probe)
                if m and 2014 <= int(m.group(1)) <= current + 1:
                    return int(m.group(1))
            return max(years)
    if fallback is not None:
        try:
            value = int(fallback)
            if 2014 <= value <= current + 1:
                return value
        except (TypeError, ValueError):
            pass
    return None


def _alias_match(probe: str, token: str) -> bool:
    if not token:
        return False
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", probe))


def infer_exam(text: str, url: str = "", fallback: str = "") -> str:
    probe = " ".join([str(url or ""), str(text or "")]).lower()
    if (("upsc" in probe or "civil services" in probe)
            and re.search(r"\bcsat\b|paper\s*(?:ii|2)\b", probe)):
        return "upsc-csat"
    best_slug = str(fallback or "")
    best_len = 0
    for exam in PAPER_EXAMS:
        candidates = [exam["slug"].replace("-", " ")]
        candidates.extend(exam.get("aliases") or ())
        for alias in candidates:
            token = str(alias or "").lower().strip()
            if not token or len(token) <= best_len:
                continue
            if _alias_match(probe, token):
                best_len = len(token)
                best_slug = exam["slug"]
    return best_slug


def _paper_title_from_url(url: str) -> str:
    try:
        name = urllib.parse.unquote(urllib.parse.urlsplit(str(url or "")).path.rsplit("/", 1)[-1])
    except Exception:
        name = ""
    name = re.sub(r"\.(?:pdf|html?|php|aspx)$", "", name, flags=re.I)
    name = re.sub(r"[-_]+", " ", name).strip()
    return _narrow(name, 160)


# ── Text normalization and physical layout ───────────────────────────────────


def _split_two_columns_page(page: str) -> str:
    lines = page.splitlines()
    if len([ln for ln in lines if ln.strip()]) < 8:
        return page
    # Some extractors turn aligned column gaps into "left | right" rows. When
    # most piped rows carry a single separator, rebuild the two columns.
    piped = [ln for ln in lines if ln.count(" | ") == 1 and len(ln.strip()) >= 12]
    if len(piped) >= 6 and len(piped) >= int(len(lines) * 0.45):
        left_lines: List[str] = []
        right_lines: List[str] = []
        for ln in lines:
            if " | " in ln:
                left, right = ln.split(" | ", 1)
                if left.strip():
                    left_lines.append(left.strip())
                if right.strip():
                    right_lines.append(right.strip())
            elif ln.strip():
                left_lines.append(ln.strip())
        if len(left_lines) >= 4 and len(right_lines) >= 4:
            return "\n".join(left_lines) + "\n" + "\n".join(right_lines)
    width = max((len(ln) for ln in lines), default=0)
    if width < 52:
        return page
    low, high = int(width * 0.24), int(width * 0.76)
    solid = len(lines)
    col_frac = []
    for col in range(width):
        spaces = 0
        for ln in lines:
            if col >= len(ln) or ln[col] == " ":
                spaces += 1
        col_frac.append(spaces / float(solid))
    run_start = None
    run_len = 0
    best_run: Tuple[Optional[int], int] = (None, 0)
    for col in range(low, high):
        if col_frac[col] >= 0.98:
            if run_start is None:
                run_start = col
                run_len = 0
            run_len += 1
            if run_len > best_run[1]:
                best_run = (run_start, run_len)
        else:
            run_start = None
            run_len = 0
    split_at = (best_run[0] + best_run[1]) if best_run[0] is not None else None
    if split_at is None or best_run[1] < 2:
        return page
    left_lines = []
    right_lines = []
    for ln in lines:
        if not ln.strip():
            continue
        left = ln[:split_at].rstrip()
        right = ln[split_at:].rstrip()
        if left.strip():
            left_lines.append(left)
        if right.strip():
            right_lines.append(right)
    if len(left_lines) < 4 or len(right_lines) < 4:
        return page

    def dedent(rows: List[str]) -> List[str]:
        nonempty = [r for r in rows if r.strip()]
        if not nonempty:
            return rows
        margin = min(len(r) - len(r.lstrip(" ")) for r in nonempty)
        return [r[margin:].rstrip() if len(r) >= margin else r.strip() for r in rows]

    return "\n".join(dedent(left_lines)) + "\n" + "\n".join(dedent(right_lines))


def normalize_document_text(text: Any, fmt: str = "") -> str:
    raw = _dash_clean(text)
    if str(fmt or "").lower() == "pdf":
        pages = re.split(r"\[Page \d+\]\s*|\f", raw)
        raw = "\n".join(_split_two_columns_page(page) for page in pages if page.strip())
    # Rejoin words split by a hyphen at a line break.
    raw = re.sub(r"([A-Za-z]{2,})-\n([a-z]{2,})", r"\1\2", raw)
    # Drop repeated page headers/footers with "Please note" style boilerplate.
    lines = []
    for line in raw.splitlines():
        stripped = line.strip()
        if re.match(r"^(?:\*?\s*please note that|page\s+\d+\s*(?:of|/)\s*\d+)", stripped, re.I):
            continue
        if re.fullmatch(r"i\.e\.,?\s*20\d{2}(?:-\d{2})?\.?", stripped, re.I):
            continue
        lines.append(mcq_standalone.strip_scoring_annotations(line).rstrip())
    return "\n".join(lines)


# ── Question and answer-key parsing ──────────────────────────────────────────


_LETTER_SEQ = ("a", "b", "c", "d", "e")
_LETTER_MARKER_RE = re.compile(
    r"(?<!\S)(?:\(([a-eA-E])\)(?!\s*[:\)])|([a-eA-E])[\.\)](?!\s*[:\)]))(?=[ \t]+\S)[ \t]+"
)
_NUMBER_MARKER_RE = re.compile(r"(?<!\S)\(([1-5])\)(?!\s*[:\)])(?=[ \t]+\S)[ \t]+")
_ANSWER_RE = re.compile(
    r"(?:Ans(?:wer)?|Correct\s*(?:answer|option|choice)|Key)\s*[:\-.]?\s*(?:is\s+)?(?:option\s+)?"
    r"[\(\[]?\s*([A-Ea-e1-5])\s*[\)\]]?(?=\s|[.,;:]|$)",
    re.I,
)
_BRACKET_ANSWER_RE = re.compile(r"\[Ans\.?\s*[:\-]?\s*\(?([A-Ea-e1-5])\)?\]", re.I)
_NUM_START_RE = re.compile(
    r"^([ \t]*)(?:Q(?:uestion)?\.?\s*)?(\d{1,3})(?:[ \t]*[\).:\-][ \t]*|[ \t]+)(.*)$",
    re.M,
)
_BULLET_OPTION_RE = re.compile(r"(?m)^[ \t]*(?:[-•●▪])\s+(.+?)\s*$")
_BULLET_ANSWER_RE = re.compile(
    r"(?:Answer|Correct\s*answer|Ans)\s*[:\-]\s*\(?([A-Ea-e1-5])\)?(?=\s|[.,;:]|$)",
    re.I,
)
_TRAILING_FLUFF_RE = re.compile(
    r"^(?:trap|trick|note|explanation|solution|why|also read|related|previous year|"
    r"our take|exam tip|202\d angle|answer|correct answer)\b",
    re.I,
)
_TAIL_BOUNDARY_RE = re.compile(
    r"(?im)^[ \t]*(?:explanation|solution|hint|answer|correct\s*answer|why|trap|trick)\b[ \t]*[:\-.]?"
)


def _answer_index(token: str) -> Optional[int]:
    tok = str(token or "").strip().lower()
    if not tok:
        return None
    if tok in _LETTER_SEQ:
        return _LETTER_SEQ.index(tok)
    if tok.isdigit():
        n = int(tok)
        if 1 <= n <= 5:
            return n - 1
    return None


def _marker_key(match: re.Match) -> Optional[str]:
    for group in match.groups():
        if group:
            return group.lower()
    return None


def _content_boundary(block: str) -> Optional[int]:
    positions: List[int] = []
    for pattern in (_ANSWER_RE, _BRACKET_ANSWER_RE, _TAIL_BOUNDARY_RE):
        match = pattern.search(block)
        if match:
            positions.append(match.start())
    return min(positions) if positions else None


def _find_numbered_options(block: str) -> Tuple[List[Tuple[str, int, int]], int, str]:
    """Find the sequential option markers in a question block.

    Returns (options[(text, start, end)], section_start, tail_after_last_option).
    Multiple sequential marker runs can occur (for example sentence parts A-E
    followed by the answer choices a-d); the trailing run is the answer-choice
    group and earlier runs stay in the stem.
    """
    boundary = _content_boundary(block)
    limit = boundary if boundary is not None else len(block)

    def scan(pattern: re.Pattern, sequence: Sequence[str]) -> Tuple[List[Tuple[str, int, int]], int, str]:
        markers = [
            (match, _marker_key(match))
            for match in pattern.finditer(block, 0, limit)
        ]
        markers = [(match, key) for match, key in markers if key is not None]
        if not markers:
            return [], 0, ""
        runs: List[List[int]] = []
        for start_idx, (_match, key) in enumerate(markers):
            if key != sequence[0]:
                continue
            run = [start_idx]
            expect = 1
            cursor = start_idx + 1
            while cursor < len(markers) and expect < len(sequence):
                _next_match, next_key = markers[cursor]
                if next_key == sequence[expect]:
                    run.append(cursor)
                    expect += 1
                    cursor += 1
                elif next_key == sequence[0]:
                    break
                else:
                    cursor += 1
            if len(run) >= 4:
                runs.append(run)
        if not runs:
            return [], 0, ""
        chosen_idx = runs[-1]
        chosen = [markers[idx][0] for idx in chosen_idx]
        options: List[Tuple[str, int, int]] = []
        for pos, match in enumerate(chosen):
            end = chosen[pos + 1].start() if pos + 1 < len(chosen) else limit
            options.append((block[match.end():end], match.start(), end))
        tail = block[limit:] if boundary is not None else ""
        return options, chosen[0].start(), tail

    options, start, tail = scan(_LETTER_MARKER_RE, _LETTER_SEQ)
    if not options:
        options, start, tail = scan(_NUMBER_MARKER_RE, ("1", "2", "3", "4", "5"))
    return options, start, tail


def _clean_option(text: Any) -> str:
    raw = mcq_standalone.strip_scoring_annotations(_dash_clean(text))
    raw = re.split(r"\s+The following (?:two )?questions?\b", raw, maxsplit=1, flags=re.I)[0]
    raw = re.split(r"\s+Or\s+(?=[A-Z_])", raw, maxsplit=1)[0]
    raw = re.split(
        r"\s+\d{1,3}\s+(?:Assertion|Consider|Which|What|The following|Reason)\b",
        raw, maxsplit=1, flags=re.I,
    )[0]
    value = _WS_RE.sub(" ", raw).strip()
    value = re.sub(r"^(?:ans(?:wer)?\s*[:\-.]?\s*)+$", "", value, flags=re.I).strip()
    return value.strip(" \t,;:")


_OBJECTIVE_REJECT_STEM_RE = re.compile(
    r"\b(?:attempt either|answer the following|answer any|subpart|write a balanced|"
    r"justify your answer|draw its|draw a|answer the questions?)\b",
    re.I,
)
_OBJECTIVE_REJECT_OPTION_RE = re.compile(
    r"\b(?:attempt either|subpart|justify|write a balanced|draw its electron|"
    r"answer the following|explain why)\b",
    re.I,
)
_QUESTION_WORD_RE = re.compile(r"^\s*(?:which|what|how|why|who|when|where)\b.*[?.]\s*$", re.I)


def _english_ratio(text: str) -> float:
    sample = str(text or "")[:6000]
    latin = sum(1 for ch in sample if ("a" <= ch.lower() <= "z"))
    other = sum(1 for ch in sample if ord(ch) > 0x024F and (ch.isalpha() or 0xE000 <= ord(ch) <= 0xF8FF))
    if latin < 12:
        return 0.0
    return latin / float(latin + other)


def _is_objective_mcq(question: Dict[str, Any]) -> bool:
    stem = str(question.get("stem") or "")
    options = [str(o) for o in (question.get("options") or [])]
    if len(options) < 4 or len(options) > 5 or len(stem) < 8 or len(stem) > 1400:
        return False
    if _english_ratio(stem + " " + " ".join(options)) < 0.55:
        return False
    joined = stem + " " + " ".join(options)
    latin = sum(1 for ch in joined if "a" <= ch.lower() <= "z")
    other_alpha = sum(1 for ch in joined if ord(ch) > 0x024F and ch.isalpha())
    if latin < 6 or other_alpha > 2:
        return False
    if any(0xE000 <= ord(ch) <= 0xF8FF for ch in joined):
        return False
    if any(len(o) < 1 or len(o) > 260 for o in options):
        return False
    if any("?" in o for o in options):
        return False
    if len({re.sub(r"\s+", " ", o).strip() for o in options}) < len(options):
        return False
    if any(mcq_formats._is_forbidden_option(o) for o in options):
        return False
    if _OBJECTIVE_REJECT_STEM_RE.search(stem):
        return False
    if mcq_standalone.standalone_issue(stem, role="stem"):
        return False
    if any(mcq_standalone.standalone_issue(o, role="option") for o in options):
        return False
    if any(_OBJECTIVE_REJECT_OPTION_RE.search(o) for o in options):
        return False
    if sum(1 for o in options if _QUESTION_WORD_RE.match(o)) >= 2:
        return False
    if any(code in ("garbled_item", "multi_question_bleed", "overlapping_options")
           for code in mcq_eval.option_quality_issues(stem, options)):
        return False
    return True


def _filter_objective(questions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [q for q in questions if _is_objective_mcq(q)]


def _extract_embedded_answer(tail: str, option_count: int) -> Tuple[Optional[int], str]:
    if not tail:
        return None, ""
    match = _ANSWER_RE.search(tail) or _BRACKET_ANSWER_RE.search(tail)
    if not match:
        return None, ""
    idx = _answer_index(match.group(1))
    if idx is None or idx >= option_count:
        return None, ""
    rest = (tail[: match.start()] + " " + tail[match.end():]).strip()
    rest = _WS_RE.sub(" ", rest)
    rest = re.sub(r"^[-:.)\s]+", "", rest)
    if len(rest) < 12 or _TRAILING_FLUFF_RE.match(rest) and len(rest) < 30:
        rest = ""
    return idx, _dash_clean(rest)[:600]


def _parse_question_block(block: str, number: Any) -> Optional[Dict[str, Any]]:
    options_raw, opt_start, tail = _find_numbered_options(block)
    if len(options_raw) < 4:
        return None
    stem_raw = block[:opt_start]
    if number is not None:
        m = re.match(r"^[ \t]*(?:Q(?:uestion)?\.?\s*)?\d{1,3}(?:[ \t]*[\).:\-][ \t]*|[ \t]+)", stem_raw)
        if m:
            stem_raw = stem_raw[m.end():]
    stem = _WS_RE.sub(" ", _dash_clean(mcq_standalone.strip_scoring_annotations(stem_raw))).strip()
    options = [_clean_option(text) for text, _s, _e in options_raw]
    options = [o for o in options if o][:5]
    if len(options) < 4 or len(stem) < 8:
        return None
    if len({re.sub(r"\s+", " ", o).strip() for o in options}) < 4:
        return None
    answer_idx, explanation = _extract_embedded_answer(tail, len(options))
    return {
        "number": int(number) if number is not None else None,
        "stem": stem[:1400],
        "options": options,
        "answer": answer_idx,
        "explanation": explanation,
    }


def _select_consecutive(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pick the longest in-order chain of strictly increasing question numbers.

    Statement numbers and table rows can look like question starts (for
    example a "4." row inside question 60), so the chain skips outliers and
    keeps the real 1..N paper sequence.
    """
    if len(candidates) <= 1:
        return list(candidates)
    n = len(candidates)
    counts = [1] * n
    prev = [-1] * n
    gaps = [0] * n
    for i in range(n):
        num_i = int(candidates[i]["candidate_number"])
        for j in range(i):
            num_j = int(candidates[j]["candidate_number"])
            if num_j >= num_i:
                continue
            cand_count = counts[j] + 1
            cand_gaps = gaps[j] + max(0, num_i - num_j - 1)
            if cand_count > counts[i] or (cand_count == counts[i] and cand_gaps < gaps[i]):
                counts[i] = cand_count
                gaps[i] = cand_gaps
                prev[i] = j
    end = max(range(n), key=lambda i: (counts[i], -gaps[i], -candidates[i]["start"]))
    chain = []
    cur = end
    while cur >= 0:
        chain.append(candidates[cur])
        cur = prev[cur]
    chain.reverse()
    return chain


def _numbered_questions(text: str, *, max_questions: int) -> List[Dict[str, Any]]:
    if not text:
        return []
    raw_candidates: List[Dict[str, Any]] = []
    for m in _NUM_START_RE.finditer(text):
        number = int(m.group(2))
        rest = (m.group(3) or "").strip()
        if number < 1 or number > 400 or not rest:
            continue
        raw_candidates.append({
            "start": m.start(),
            "number": number,
            "indent": len(m.group(1).expandtabs(4)),
            "text_start": m.start(2),
        })
    if len(raw_candidates) < 1:
        return []

    def blocks_for(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for idx, cand in enumerate(cands):
            end = cands[idx + 1]["start"] if idx + 1 < len(cands) else len(text)
            block = text[cand["start"]:end]
            if len(block) > 6000:
                block = block[:6000]
            out.append({
                "start": cand["start"],
                "candidate_number": cand["number"],
                "block": block,
            })
        return out

    def reusable_options(prefix: str) -> List[str]:
        matches = list(_LETTER_MARKER_RE.finditer(prefix))
        state: List[re.Match] = []
        best: List[re.Match] = []
        for m in matches:
            key = _marker_key(m)
            if key is None or key not in _LETTER_SEQ[:4]:
                continue
            if key == "a":
                state = [m]
            elif state and key == _LETTER_SEQ[len(state)]:
                state.append(m)
                if len(state) == 4:
                    best = list(state)
            else:
                state = []
        if len(best) < 4:
            return []
        out = []
        for i, m in enumerate(best):
            end = best[i + 1].start() if i + 1 < len(best) else len(prefix)
            text = _clean_option(prefix[m.end():end])
            if not text or len(text) > 240:
                return []
            out.append(text)
        return out

    def parse_candidate(item: Dict[str, Any], all_text: str) -> Optional[Dict[str, Any]]:
        parsed = _parse_question_block(item["block"], item["candidate_number"])
        if parsed is not None:
            return parsed
        block = item["block"]
        if not re.search(r"\bAssertion\b|\bReason\b|Statement[-\s]?[I1]", block):
            return None
        prefix = all_text[max(0, item["start"] - 1800): item["start"]]
        opts = reusable_options(prefix)
        if not opts:
            return None
        synth = block + "\n" + "\n".join("%s. %s" % (letter, opt) for letter, opt in zip("ABCD", opts))
        return _parse_question_block(synth, item["candidate_number"])

    def valid_blocks(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        valid = []
        for item in blocks_for(cands):
            parsed = parse_candidate(item, text)
            if parsed is not None:
                parsed["start"] = item["start"]
                parsed["candidate_number"] = item["candidate_number"]
                valid.append(parsed)
        return valid

    chosen: List[Dict[str, Any]] = []
    for indent_limit in (0, 2, 8):
        subset = [c for c in raw_candidates if c["indent"] <= indent_limit]
        if len(subset) < 1:
            continue
        valid = valid_blocks(subset)
        if len(valid) >= 1:
            chain = _select_consecutive(valid)
            if len(chain) >= 1:
                chosen = chain
                break
    if not chosen:
        chosen = _select_consecutive(valid_blocks(raw_candidates))
    out: List[Dict[str, Any]] = []
    for item in chosen[: int(max_questions)]:
        out.append({
            "number": item["number"],
            "stem": item["stem"],
            "options": item["options"],
            "answer": item.get("answer"),
            "explanation": item.get("explanation") or "",
        })
    return out


def _bullet_questions(text: str, *, max_questions: int) -> List[Dict[str, Any]]:
    """Parse unnumbered question pages with bullet options and inline answers."""
    if not text:
        return []
    lines = text.splitlines()
    line_offsets: List[int] = []
    off = 0
    for ln in lines:
        line_offsets.append(off)
        off += len(ln) + 1
    blocks: List[Tuple[int, int, List[str]]] = []
    i = 0
    while i < len(lines):
        if re.match(r"^[ \t]*[-•●▪]\s+\S", lines[i]):
            j = i
            opts: List[str] = []
            while j < len(lines) and len(opts) < 5 and re.match(r"^[ \t]*[-•●▪]\s+\S", lines[j]):
                opts.append(re.sub(r"^[ \t]*[-•●▪]\s+", "", lines[j]).strip())
                j += 1
            if len(opts) >= 4:
                blocks.append((line_offsets[i], j, opts))
                i = j
                continue
        i += 1
    if not blocks:
        return []
    out: List[Dict[str, Any]] = []
    previous_end = 0
    for idx, (start_off, end_line_idx, opts) in enumerate(blocks):
        end_off = line_offsets[end_line_idx] if end_line_idx < len(lines) else len(text)
        next_block_start = blocks[idx + 1][0] if idx + 1 < len(blocks) else len(text)
        after = text[end_off: min(next_block_start, end_off + 900)]
        ans_match = _BULLET_ANSWER_RE.search(after)
        if not ans_match:
            previous_end = end_off
            continue
        answer_idx = _answer_index(ans_match.group(1))
        if answer_idx is None or answer_idx >= len(opts):
            previous_end = end_off
            continue
        # Find the start of the question stem: after the previous answer block's
        # explanation fluff marker, and after the previous block itself.
        region_start = max(previous_end, max(0, start_off - 3200))
        raw_lines = text[region_start:start_off].splitlines()
        cut_idx = 0
        for k, ln in enumerate(raw_lines):
            if _TRAILING_FLUFF_RE.match(ln.strip()):
                cut_idx = k + 1
        stem_lines = [ln.strip() for ln in raw_lines[cut_idx:] if ln.strip()]
        if len(stem_lines) > 18:
            stem_lines = stem_lines[-18:]
        starter_re = re.compile(
            r"^(?:Consider|Which|What|How|Who|When|Where|Why|Read|With reference|In reference|"
            r"Regarding|As per|The following|Select|Choose|Assertion|Match|Identify|Arrange|"
            r"Find|If |A |An |The |In |On )"
        )
        for k, ln in enumerate(stem_lines):
            if starter_re.match(ln):
                stem_lines = stem_lines[k:]
                break
        stem = _WS_RE.sub(" ", _dash_clean(mcq_standalone.strip_scoring_annotations(" ".join(stem_lines)))).strip()
        if len(stem) >= 8 and len(stem) <= 1400:
            answer_line_rest = after[ans_match.end():].split("\n", 1)[0]
            explanation = _WS_RE.sub(" ", _dash_clean(answer_line_rest)).strip()
            if not explanation or _TRAILING_FLUFF_RE.match(explanation):
                explanation = ""
            out.append({
                "number": len(out) + 1,
                "stem": stem,
                "options": [_narrow(o, 300) for o in opts],
                "answer": answer_idx,
                "explanation": explanation[:600],
            })
        previous_end = min(next_block_start, end_off + len(after.split("\n", 1)[0]))
        if len(out) >= int(max_questions):
            break
    return out


def parse_questions_from_text(text: Any, *, max_questions: int = 200) -> List[Dict[str, Any]]:
    """Parse four-option MCQs (with optional embedded answers) from document text."""
    clean = _dash_clean(text)
    if not clean.strip():
        return []
    numbered = _filter_objective(_numbered_questions(clean, max_questions=max_questions))
    if numbered:
        return numbered
    bullet = _filter_objective(_bullet_questions(clean, max_questions=max_questions))
    if bullet:
        return bullet
    return numbered


def _answer_key_pairs(line: str, pair_re: re.Pattern) -> List[re.Match]:
    stripped = str(line or "").strip()
    if not stripped:
        return []
    pairs = list(pair_re.finditer(stripped))
    if not pairs:
        return []
    # Accept lines that are answer-key-like: short, multiple pairs, or the
    # pair starts near the beginning (marking scheme rows like "1 C. ...").
    if len(pairs) == 1 and pairs[0].start() > 12:
        return []
    return pairs


def parse_answer_key(text: Any) -> Dict[int, int]:
    """Parse numbered answer keys such as ``1. (b) 2. (c)`` or ``1 C. ...``."""
    clean = _dash_clean(text)
    if not clean:
        return {}
    found: Dict[int, int] = {}
    pair_re = re.compile(
        r"(?<![\w])(\d{1,3})\s*(?:[\.\)\-:]\s*|\s+)\(?([A-Ea-e])\)?(?=[\s,;.]|$)"
    )
    for line in clean.splitlines():
        pairs = _answer_key_pairs(line, pair_re)
        if not pairs:
            continue
        for m in pairs:
            number = int(m.group(1))
            letter = m.group(2).lower()
            if not (1 <= number <= 400) or letter not in _LETTER_SEQ:
                continue
            idx = _LETTER_SEQ.index(letter)
            if number not in found:
                found[number] = idx
    if len(found) < 3:
        return {}
    numbers = sorted(found)
    if max(numbers) > 300:
        return {}
    return found


def parse_answer_key_explanations(text: Any) -> Dict[int, str]:
    """Parse the explanation text that follows a marking-scheme answer."""
    clean = _dash_clean(text)
    if not clean:
        return {}
    found: Dict[int, str] = {}
    single_re = re.compile(
        r"^\s*(\d{1,3})\s*(?:[\.\)\-:]\s*|\s+)\(?([A-Ea-e])\)?(?:\s*[\.\)\-:]|\s)+(.*)$"
    )
    for line in clean.splitlines():
        match = single_re.match(line.strip())
        if not match:
            continue
        number = int(match.group(1))
        rest = _WS_RE.sub(" ", match.group(3) or "").strip()
        rest = re.sub(r"\s+\d+(?:\.\d+)?\s*$", "", rest).strip()
        rest = re.sub(r"^[:\-.;,\s]+", "", rest)
        if len(rest.split()) < 8:
            continue
        if mcq_eval._GENERIC_EXPLANATION_RE.search(rest):
            continue
        if mcq_standalone.standalone_issue(rest, role="explanation"):
            continue
        if number not in found:
            found[number] = rest[:700]
    return found


# ── Topic resolution and item preparation ────────────────────────────────────


_SPLIT_TOKENS_RE = re.compile(r"[a-z0-9]{3,}")
_STOP_TOKENS = frozenset((
    "the", "and", "for", "with", "from", "that", "this", "into", "are", "was", "were",
    "which", "what", "when", "where", "how", "who", "following", "above", "below",
    "correct", "statement", "statements", "consider", "option", "options", "question",
    "answer", "paper", "year", "class", "exam", "examination", "previous",
))
_VERBAL_HINT_RE = re.compile(
    r"\b(?:parts?\s+of\s+a\s+sentence|jumbled\s+order|meaningful\s+sentence|"
    r"rearrang(?:e|ed|ement)|para[- ]?jumble|sentence\s+(?:rearrangement|completion)|"
    r"order(?:ing)?\s+of\s+sentences?|spot\s+the\s+error|error\s+spotting|"
    r"sentence\s+correction|fill\s+in\s+the\s+blank|synonyms?|antonyms?|idioms?|"
    r"one[- ]word\s+substitution|active\s+voice|passive\s+voice|direct\s+speech|"
    r"indirect\s+speech|reading\s+comprehension|grammar)\b",
    re.I,
)
_TITLE_VERBAL_RE = re.compile(r"\b(?:english|verbal|language|comprehension|grammar)\b", re.I)
_MATH_HINT_RE = re.compile(
    r"\b(?:simplify|evaluate|solve\s+for|value\s+of|percentage|percent|profit|loss|"
    r"simple\s+interest|compound\s+interest|ratio|average|mean|median|mode|speed|"
    r"distance|time\s+and\s+work|probability|permutation|combination|lcm|hcf|"
    r"remainder|equation|algebra|triangle|circle|perimeter|area|volume)\b",
    re.I,
)
_REASONING_HINT_RE = re.compile(
    r"\b(?:coding[- ]?decoding|syllogism|blood\s+relation|direction\s+sense|"
    r"seating\s+arrangement|number\s+series|letter\s+series|analogy|odd\s+one\s+out|"
    r"logical\s+reasoning|statement\s+assumption|data\s+sufficiency)\b",
    re.I,
)


def _question_subject_hint(stem: str, options: Sequence[str], paper_title: str = "") -> str:
    probe = "%s %s" % (stem or "", " ".join(str(o) for o in options or ()))
    if _VERBAL_HINT_RE.search(probe) or _TITLE_VERBAL_RE.search(str(paper_title or "")):
        return "verbal-ability"
    if _REASONING_HINT_RE.search(probe):
        return "reasoning"
    if _MATH_HINT_RE.search(probe) and re.search(r"\d", probe):
        return "mathematics"
    return ""


def _tokens(value: Any) -> set:
    return {t for t in _SPLIT_TOKENS_RE.findall(str(value or "").lower()) if t not in _STOP_TOKENS}


def _json_load(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, type(fallback)) else fallback
        except ValueError:
            return fallback
    return fallback


def _load_topic_catalog(conn: Any) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT t.id, t.slug, t.title, t.scope_summary, t.aliases, t.ord, t.subject_id, "
        "s.slug AS subject_slug, s.title AS subject_title, s.ord AS subject_ord "
        "FROM catalog.topics t JOIN catalog.subjects s ON s.id = t.subject_id "
        "WHERE t.status = 'active' AND s.slug <> 'current-affairs' "
        "ORDER BY s.ord, t.ord, t.id"
    ).fetchall()
    topics = []
    for row in rows:
        item = dict(row)
        aliases = _json_load(item.get("aliases"), [])
        alias_tokens = set()
        for alias in aliases if isinstance(aliases, list) else []:
            alias_tokens |= _tokens(alias)
        item["title_tokens"] = _tokens(item.get("title"))
        item["summary_tokens"] = _tokens(item.get("scope_summary"))
        item["alias_tokens"] = alias_tokens
        item["subject_tokens"] = _tokens(item.get("subject_title")) | _tokens(str(item.get("subject_slug") or "").replace("-", " "))
        item["all_tokens"] = item["title_tokens"] | item["summary_tokens"] | item["alias_tokens"]
        topics.append(item)
    return {"topics": topics, "by_subject": {}}


def _allowed_subjects_for_exam(conn: Any, exam_slug: str) -> List[str]:
    registry = EXAM_BY_SLUG.get(exam_slug)
    if registry is None:
        registry = exam_directory.exam_by_slug(conn, exam_slug) or {}
    wanted = [s for s in (registry.get("subjects") or ()) if s != "current-affairs"]
    if not wanted:
        try:
            rows = conn.execute(
                "SELECT s.slug FROM catalog.exam_subjects es "
                "JOIN catalog.subjects s ON s.id = es.subject_id "
                "JOIN catalog.exams e ON e.id = es.exam_id WHERE e.slug = %s "
                "ORDER BY es.ord, s.ord",
                (str(exam_slug),),
            ).fetchall()
            wanted = [str(r["slug"]) for r in rows if str(r["slug"]) != "current-affairs"]
        except Exception:
            wanted = []
    if not wanted:
        return []
    rows = conn.execute(
        "SELECT slug FROM catalog.subjects WHERE slug = ANY(%s::text[])", (wanted,)
    ).fetchall()
    present = {str(r["slug"]) for r in rows}
    return [s for s in wanted if s in present]


def _ensure_fallback_topic(conn: Any, catalog: Dict[str, Any], subject_slug: str,
                           subject_title: str, subject_id: int) -> Optional[Dict[str, Any]]:
    slug = "previous-year-%s" % subject_slug
    cached = (catalog.get("by_slug") or {}).get(slug)
    if cached:
        return cached
    rows = catalog.get("topics") or []
    for topic in rows:
        if str(topic.get("slug")) == slug:
            catalog.setdefault("by_slug", {})[slug] = topic
            return topic
    title = "%s Previous Year Questions" % (subject_title or subject_slug.replace("-", " ").title())
    row = conn.execute(
        "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
        "VALUES (%s, %s, %s, %s, 'active', 900) "
        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, subject_id = EXCLUDED.subject_id "
        "RETURNING id, slug, title, scope_summary, aliases, ord, subject_id",
        (slug, title, int(subject_id),
         "Previous year exam questions for %s." % (subject_title or subject_slug)),
    ).fetchone()
    if not row:
        return None
    topic = dict(row)
    topic.update({
        "subject_slug": subject_slug, "subject_title": subject_title,
        "title_tokens": _tokens(topic.get("title")),
        "summary_tokens": _tokens(topic.get("scope_summary")),
        "alias_tokens": set(),
        "subject_tokens": _tokens(subject_title) | _tokens(subject_slug.replace("-", " ")),
        "all_tokens": _tokens(topic.get("title")) | _tokens(topic.get("scope_summary")),
    })
    rows.append(topic)
    catalog.setdefault("by_slug", {})[slug] = topic
    return topic


def _resolve_topic(conn: Any, catalog: Dict[str, Any], exam_slug: str, stem: str, options: Sequence[str],
                   paper_title: str = "") -> Optional[Dict[str, Any]]:
    allowed = _allowed_subjects_for_exam(conn, exam_slug)
    topics = catalog.get("topics") or []
    title_tokens = _tokens(paper_title) | _subject_tokens(paper_title)
    if allowed:
        pool = [t for t in topics if str(t.get("subject_slug")) in allowed and not str(t.get("slug") or "").startswith("previous-year-")]
    else:
        pool = [t for t in topics if not str(t.get("slug") or "").startswith("previous-year-")]
    if not pool:
        return None
    if title_tokens:
        subject_pool = [
            t for t in pool
            if title_tokens & (set(t.get("subject_tokens") or ()) | set(t.get("title_tokens") or ()))
        ]
        if subject_pool:
            pool = subject_pool
    q_tokens = _tokens(stem + " " + " ".join(str(o) for o in options))
    best = None
    best_score = 0
    for topic in pool:
        score = 0
        score += 3 * len(q_tokens & topic["title_tokens"])
        score += 2 * len(q_tokens & topic["alias_tokens"])
        score += 1 * len(q_tokens & topic["summary_tokens"])
        if score > best_score:
            best_score = score
            best = topic
    if best is not None and best_score >= 3:
        return best
    # English/verbal, reasoning and numerical CSAT questions can appear in a
    # paper whose exam subject list does not include those subjects. Route
    # them to their own subject instead of dropping them into the first subject
    # in the pool (historically Indian Polity).
    detected = _question_subject_hint(stem, options, paper_title)
    if detected:
        subject_topic = next(
            (t for t in topics if str(t.get("subject_slug")) == detected),
            None,
        )
        if subject_topic is not None:
            return _ensure_fallback_topic(
                conn, catalog, detected,
                str(subject_topic.get("subject_title") or ""),
                int(subject_topic.get("subject_id") or 0),
            )
    # No confident topic match: file the question under a per-subject previous
    # year topic instead of mislabelling it as an unrelated seeded topic.
    chosen_subject = None
    if title_tokens:
        for topic in pool:
            if title_tokens & topic["subject_tokens"]:
                chosen_subject = topic
                break
    if chosen_subject is None and q_tokens:
        for topic in pool:
            if q_tokens & topic["subject_tokens"]:
                chosen_subject = topic
                break
    if chosen_subject is None:
        chosen_subject = pool[0]
    return _ensure_fallback_topic(
        conn, catalog, str(chosen_subject.get("subject_slug") or ""),
        str(chosen_subject.get("subject_title") or ""), int(chosen_subject.get("subject_id") or 0),
    )


def _normalize_options(options: Sequence[Any], answer_idx: Optional[int]) -> Tuple[List[str], int]:
    cleaned = [_clean_option(o)[:400] for o in (options or [])]
    cleaned = [o for o in cleaned if o]
    if len(cleaned) < 4 or len(cleaned) > 5:
        return [], -1
    if answer_idx is None or answer_idx < 0 or answer_idx >= len(cleaned):
        return [], -1
    if any(mcq_standalone.text_artifact_issue(o, role="option") for o in cleaned):
        return [], -1
    if any(mcq_formats._is_forbidden_option(o) for o in cleaned):
        return [], -1
    # Preserve case because genotypes such as BB, Bb and bb are distinct options.
    norm = [re.sub(r"\s+", " ", o).strip(" .;:") for o in cleaned]
    if len(set(norm)) < len(cleaned):
        return [], -1
    return cleaned, int(answer_idx)


def _explanation_payload(answer_idx: int, options: Sequence[str], source_explanation: str,
                         paper_label: str, stem: str = "",
                         fmt: str = "single_best") -> Optional[Dict[str, Any]]:
    core = mcq_standalone.strip_source_attribution(_narrow(source_explanation, 700))
    if (not core or len(core.split()) < 8
            or mcq_standalone.standalone_issue(core, role="explanation")
            or mcq_eval._GENERIC_EXPLANATION_RE.search(core)):
        return None
    payload = catalog_supply._explanation_for_catalog(core, options, answer_idx, fmt=fmt, stem=stem)
    if not str(payload.get("core") or "").strip():
        return None
    return payload


def _paper_label(exam_slug: str, year: int, title: str = "", exam_title: str = "") -> str:
    exam = EXAM_BY_SLUG.get(exam_slug) or {}
    exam_title = exam_title or exam.get("title") or exam_slug.replace("-", " ").title()
    base = "%s %s previous year paper" % (exam_title, year)
    extra = _narrow(title, 80)
    if extra and extra.lower() not in base.lower():
        base = "%s (%s)" % (base, extra)
    return base


_SOLUTION_PAGE_RE = re.compile(
    r"(ncert[-_/ ]?solutions?|textbook[-_/ ]?solutions?|exemplar[-_/ ]?solutions?|"
    r"solutions-class-\d+|ncert[-_/ ]?exemplar[-_/ ]?solutions?)",
    re.I,
)
_PAPER_CODE_RE = re.compile(
    r"\b(?:paper\s*code|booklet\s*(?:code|series)|set|shift|series)\s*[:\-]?\s*([A-Z0-9]{1,4})\b",
    re.I,
)
_GARBLE_CHARS = frozenset("«»$^~`©®")


def _is_solution_page(url: Any, title: Any = "") -> bool:
    probe = "%s %s" % (str(url or ""), str(title or ""))
    return bool(_SOLUTION_PAGE_RE.search(probe))


def _garbled_text_issue(text: Any) -> Optional[str]:
    sample = str(text or "")[:12000]
    if len(sample.strip()) < 40:
        return None
    if not _text_is_english(sample):
        return "non_english_or_garbled"
    tokens = re.findall(r"[A-Za-z]{2,}", sample)
    if len(tokens) >= 40:
        vowel_less = sum(
            1 for tok in tokens
            if len(tok) >= 3 and not re.search(r"[aeiouAEIOU]", tok)
        )
        if vowel_less / float(len(tokens)) > 0.32:
            return "garbled_text"
    odd = sum(1 for ch in sample if ch in _GARBLE_CHARS)
    if odd / float(max(1, len(sample))) > 0.008:
        return "garbled_text"
    return None


_EXAM_IDENTITY_GENERIC = frozenset((
    "the", "and", "for", "exam", "exams", "examination", "examinations", "previous",
    "year", "question", "questions", "paper", "papers", "answer", "key", "sample",
    "marking", "scheme", "solution", "solutions", "solved", "pdf", "english",
    "medium", "class", "board", "boards", "school", "schools", "prelims", "prelim",
    "mains", "main", "tier", "general", "studies", "group", "assistant", "commandant",
    "clerk", "officer", "po", "so", "ug", "pg", "csat", "final", "term", "shift",
    "set", "code", "subject", "subjects", "all", "india", "indian", "central",
    "state", "states", "national", "entrance", "test", "tests", "level", "graduate",
    "post", "under", "undergraduate", "science", "maths", "mathematics", "physics",
    "chemistry", "biology",
))


def _exam_identity_tokens(conn: Any, exam_slug: str) -> set:
    slug = str(exam_slug or "").strip().lower()
    if not slug:
        return set()
    registry = EXAM_BY_SLUG.get(slug)
    if registry is None:
        try:
            registry = exam_directory.exam_by_slug(conn, slug)
        except Exception:
            registry = None
    values: List[str] = [slug.replace("-", " ")]
    if isinstance(registry, dict):
        values.append(str(registry.get("title") or ""))
        values.extend(str(a) for a in (registry.get("aliases") or ()) if str(a).strip())
    out: set = set()
    for value in values:
        for tok in re.findall(r"[a-z0-9]{2,}", value.lower()):
            if tok not in _EXAM_IDENTITY_GENERIC and not tok.isdigit():
                out.add(tok)
    return out


def _exam_matches_document(conn: Any, exam_slug: str, title: str, url: str, text: str) -> bool:
    identity = _exam_identity_tokens(conn, exam_slug)
    probe = "%s %s %s" % (
        str(title or ""), urllib.parse.unquote(str(url or "")), str(text or "")[:3000],
    )
    probe_low = probe.lower()
    if str(exam_slug or "").strip().lower() == "school-boards":
        if re.search(r"\b(?:cbse|icse|igcse|state\s+board|board\s+(?:exam|paper|question)|"
                     r"class\s+(?:x|xii|10|11|12))\b", probe_low):
            return True
    if not identity:
        return True
    probe_tokens = set(re.findall(r"[a-z0-9]{3,}", probe_low))
    compact = re.sub(r"[^a-z0-9]+", "", probe_low)
    for token in identity:
        if token in probe_tokens:
            return True
        if len(token) >= 4 and (token in compact or token in probe_low):
            return True
    return False


def _extract_paper_code(title: str, url: str, text: str) -> str:
    for value in (title, urllib.parse.unquote(str(url or "")), str(text or "")[:1800]):
        match = _PAPER_CODE_RE.search(value or "")
        if match:
            code = match.group(1).strip().upper()
            if code not in ("PDF", "COM", "WWW", "HTTP", "HTML", "PAGE"):
                return code[:20]
    return ""


def paper_source_issue(conn: Any, exam_slug: str, title: str, url: str, text: str) -> Optional[str]:
    """Return a rejection code when a document is not a genuine exam question paper."""
    if _is_solution_page(url, title):
        return "solution_page"
    garble = _garbled_text_issue(text)
    if garble:
        return garble
    if not _exam_matches_document(conn, exam_slug, title, url, text):
        return "exam_mismatch"
    return None


# ── Database writes ──────────────────────────────────────────────────────────


def _upsert_query(conn: Any, query: str, *, exam_slug: str = "", year: Optional[int] = None,
                  template: str = "search", cooldown: Optional[int] = None) -> None:
    clean = _narrow(query, 300)
    if not clean:
        return
    wait = int(cooldown if cooldown is not None else query_cooldown())
    conn.execute(
        "INSERT INTO catalog.paper_queries (query, exam_slug, year, template, next_run_at) "
        "VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s)) "
        "ON CONFLICT (query) DO NOTHING",
        (clean, str(exam_slug or "")[:80], int(year) if year else None, str(template or "search")[:40], wait),
    )


def seed_queries(conn: Any, *, today: Optional[str] = None) -> int:
    """Ensure every English-medium exam, year and syllabus has queued queries."""
    date_text = str(today or today_iso())[:10]
    current_year = int(date_text[:4])
    exam_directory.sync_static_exams(conn)
    try:
        exams = exam_directory.exams_for_queries(conn)
    except Exception:
        exams = [dict(e) for e in PAPER_EXAMS]
    existing = {str(r["query"]) for r in conn.execute("SELECT query FROM catalog.paper_queries").fetchall()}
    pending: List[Tuple[Any, ...]] = []

    def _add(text: str, exam_slug: str, year: Optional[int], template: str) -> None:
        clean = _narrow(text, 300)
        if not clean or clean in existing:
            return
        existing.add(clean)
        pending.append((clean, str(exam_slug or "")[:80], int(year) if year else None, str(template or "search")[:40]))

    for exam in exams:
        if str(exam.get("language") or "en") != "en":
            continue
        alias = (exam.get("aliases") or [exam.get("title") or exam.get("slug") or ""])[0]
        exam_slug = str(exam.get("slug") or "")
        exam_years = int(exam.get("years_back") or years_back())
        exam_years = max(1, min(12, exam_years))
        for query in exam_directory.syllabus_queries_for(exam):
            _add(query, exam_slug, None, "syllabus")
        for year in range(current_year, current_year - exam_years - 1, -1):
            if str(year) in _BLOCKED_QUERY_YEARS:
                continue
            _add('"%s" previous year question paper %d English medium pdf with answer key' % (alias, year),
                 exam_slug, year, "previous_paper")
            _add('"%s" %d question paper answer key English pdf' % (alias, year),
                 exam_slug, year, "answer_key")
            for domain in (exam.get("official_domains") or ())[:1]:
                _add('site:%s "%s" %d question paper answer key English' % (domain, alias, year),
                     exam_slug, year, "official")
    for entry in exam_directory.DISCOVERY_QUERIES:
        query = str(entry.get("query") or "").replace("2025", str(current_year))
        _add(query, "", current_year, "exam_discovery")
    if pending:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO catalog.paper_queries (query, exam_slug, year, template, next_run_at) "
                "VALUES (%s, %s, %s, %s, now()) ON CONFLICT (query) DO NOTHING",
                pending,
            )
    return len(pending)


def seed_index_sources(conn: Any) -> int:
    created = 0
    for entry in SEED_INDEX_PAGES:
        url = canonical_url(entry["url"])
        if not url:
            continue
        row = conn.execute(
            "INSERT INTO catalog.paper_sources (url, canonical_url, kind, exam_slug, year, title, priority, depth) "
            "VALUES (%s, %s, 'index', %s, NULL, %s, %s, 0) "
            "ON CONFLICT (url) DO NOTHING RETURNING id",
            (url, url, entry.get("exam_slug") or "", _narrow(entry.get("title"), 200),
             int(entry.get("priority") or 90)),
        ).fetchone()
        if row:
            created += 1
    return created


def _enqueue_source(conn: Any, url: str, *, kind: str = "paper", exam_slug: str = "",
                    year: Optional[int] = None, title: str = "", parent_url: str = "",
                    depth: int = 0, priority: Optional[int] = None) -> bool:
    clean = canonical_url(url)
    if not clean or not acceptable_url(clean, title=title):
        return False
    prio = int(priority) if priority is not None else _source_priority(clean, kind)
    row = conn.execute(
        "INSERT INTO catalog.paper_sources (url, canonical_url, kind, exam_slug, year, title, parent_url, "
        "depth, priority, metadata) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (url) DO UPDATE SET exam_slug = CASE WHEN catalog.paper_sources.exam_slug = '' "
        "THEN EXCLUDED.exam_slug ELSE catalog.paper_sources.exam_slug END, "
        "year = COALESCE(catalog.paper_sources.year, EXCLUDED.year), "
        "title = CASE WHEN catalog.paper_sources.title = '' THEN EXCLUDED.title ELSE catalog.paper_sources.title END "
        "RETURNING id, (xmax = 0) AS inserted",
        (clean, clean, kind, str(exam_slug or "")[:80], int(year) if year else None, _narrow(title, 200),
         _narrow(parent_url, 500), int(depth), prio,
         _jsonb({"parent_url": canonical_url(parent_url)} if parent_url else {})),
    ).fetchone()
    return bool(row and row.get("inserted"))


def _upsert_answer_key(conn: Any, *, exam_slug: str, year: int, source_url: str, title: str,
                       answers: Dict[int, int], explanations: Optional[Dict[int, str]] = None) -> None:
    if len(answers) < 3:
        return
    payload = {str(k): int(v) for k, v in sorted(answers.items())}
    notes = {
        str(k): _narrow(v, 700)
        for k, v in sorted((explanations or {}).items())
        if str(v or "").strip()
    }
    conn.execute(
        "INSERT INTO catalog.paper_answer_keys (exam_slug, year, source_url, title, answers, explanations) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (source_url) DO UPDATE SET exam_slug = EXCLUDED.exam_slug, year = EXCLUDED.year, "
        "title = EXCLUDED.title, answers = EXCLUDED.answers, "
        "explanations = CASE WHEN EXCLUDED.explanations <> '{}'::jsonb "
        "THEN EXCLUDED.explanations ELSE catalog.paper_answer_keys.explanations END, "
        "updated_at = now()",
        (
            exam_slug, int(year), str(source_url)[:500], _narrow(title, 200),
            _jsonb(payload), _jsonb(notes),
        ),
    )


_GENERIC_PAPER_TOKENS = frozenset((
    "cbse", "icse", "upsc", "ssc", "ibps", "rrb", "nta", "ctet", "tet", "paper", "question",
    "previous", "year", "sample", "marking", "scheme", "answer", "key", "solution", "solved",
    "pdf", "class", "board", "exam", "examination", "code", "set", "shift", "term", "final",
    "sqp", "ms", "prelims", "prelim", "mains", "main", "tier", "general", "studies",
    "state", "states", "www",
    "html", "file", "upload", "uploads", "material", "web", "download", "documents", "files",
))


def _subject_tokens(*values: Any) -> set:
    tokens = set()
    for value in values:
        raw = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", urllib.parse.unquote(str(value or "")))
        probe = raw.lower()
        for tok in re.findall(r"[a-z]{3,}", probe):
            if tok not in _GENERIC_PAPER_TOKENS and not tok.isdigit():
                tokens.add(tok)
    return tokens


def _lookup_answer_key(conn: Any, exam_slug: str, year: int, paper_hint: str = "") -> Tuple[Dict[int, int], str, Dict[int, str]]:
    rows = conn.execute(
        "SELECT answers, explanations, source_url, title FROM catalog.paper_answer_keys "
        "WHERE exam_slug = %s AND year = %s ORDER BY updated_at DESC, id DESC LIMIT 20",
        (exam_slug, int(year)),
    ).fetchall()
    if not rows:
        return {}, "", {}
    hint_tokens = _subject_tokens(paper_hint)
    best = None
    best_score = 0
    for row in rows:
        score = len(hint_tokens & _subject_tokens(row.get("source_url"), row.get("title")))
        if score > best_score:
            best_score = score
            best = row
    if best is None or best_score <= 0:
        return {}, "", {}
    raw = _json_load(best.get("answers"), {})
    out: Dict[int, int] = {}
    for key, value in raw.items():
        try:
            out[int(key)] = int(value)
        except (TypeError, ValueError):
            continue
    raw_notes = _json_load(best.get("explanations"), {})
    notes: Dict[int, str] = {}
    for key, value in (raw_notes or {}).items():
        try:
            text = _narrow(value, 700)
            if text:
                notes[int(key)] = text
        except (TypeError, ValueError):
            continue
    return out, str(best.get("source_url") or ""), notes


def _find_paper_by_checksum(conn: Any, checksum: str) -> Optional[Dict[str, Any]]:
    if not checksum:
        return None
    row = conn.execute(
        "SELECT * FROM catalog.previous_year_papers WHERE checksum = %s ORDER BY id LIMIT 1",
        (checksum,),
    ).fetchone()
    return dict(row) if row else None


def _upsert_paper(conn: Any, info: Dict[str, Any]) -> Dict[str, Any]:
    existing = _find_paper_by_checksum(conn, str(info.get("checksum") or ""))
    slug = str((existing or {}).get("slug") or info["slug"])
    metadata = dict(info.get("metadata") or {})
    if existing:
        metadata = {**_json_load(existing.get("metadata"), {}), **metadata}
    row = conn.execute(
        "INSERT INTO catalog.previous_year_papers (slug, exam_slug, exam_title, exam_category, year, "
        "paper_title, paper_code, source_url, source_site, source_kind, answer_key_url, checksum, "
        "status, question_count, metadata, last_error, fetched_at, last_crawled_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now()) "
        "ON CONFLICT (slug) DO UPDATE SET exam_slug = EXCLUDED.exam_slug, exam_title = EXCLUDED.exam_title, "
        "exam_category = EXCLUDED.exam_category, year = EXCLUDED.year, paper_title = EXCLUDED.paper_title, "
        "paper_code = CASE WHEN EXCLUDED.paper_code <> '' THEN EXCLUDED.paper_code "
        "ELSE catalog.previous_year_papers.paper_code END, "
        "source_url = EXCLUDED.source_url, source_site = EXCLUDED.source_site, "
        "source_kind = EXCLUDED.source_kind, "
        "answer_key_url = CASE WHEN EXCLUDED.answer_key_url <> '' THEN EXCLUDED.answer_key_url "
        "ELSE catalog.previous_year_papers.answer_key_url END, "
        "checksum = CASE WHEN EXCLUDED.checksum <> '' THEN EXCLUDED.checksum "
        "ELSE catalog.previous_year_papers.checksum END, "
        "question_count = GREATEST(catalog.previous_year_papers.question_count, EXCLUDED.question_count), "
        "metadata = EXCLUDED.metadata, last_error = EXCLUDED.last_error, fetched_at = now(), "
        "last_crawled_at = now(), updated_at = now() "
        "RETURNING *",
        (
            slug, info["exam_slug"], info["exam_title"], info.get("exam_category") or "",
            int(info["year"]), _narrow(info.get("paper_title"), 200), _narrow(info.get("paper_code"), 80),
            str(info.get("source_url") or "")[:600], str(info.get("source_site") or "")[:120],
            str(info.get("source_kind") or "html")[:20], str(info.get("answer_key_url") or "")[:600],
            str(info.get("checksum") or ""), str(info.get("status") or "parsed"),
            int(info.get("question_count") or 0), _jsonb(metadata),
            str(info.get("last_error") or "")[:400],
        ),
    ).fetchone()
    return dict(row)


def _infer_question_format(stem: str) -> str:
    if re.search(r"\bAssertion\s*\(?A\)?", stem, re.I) and re.search(r"\bReason\s*\(?R\)?", stem, re.I):
        return "assertion_reason"
    if re.search(r"\bStatement\s+(?:I|II|1|2)\b", stem, re.I):
        return "statement_based"
    return "single_best"


def _publish_paper_items(conn: Any, paper: Dict[str, Any], questions: List[Dict[str, Any]],
                         answers: Dict[int, int], answer_key_url: str,
                         explanations: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    exam_slug = str(paper.get("exam_slug") or "")
    year = int(paper.get("year") or 0)
    paper_slug = str(paper.get("slug") or "")
    paper_title = str(paper.get("paper_title") or "")
    source_url = str(paper.get("source_url") or "")
    source_site = str(paper.get("source_site") or _host(source_url))
    label = _paper_label(exam_slug, year, paper_title, str(paper.get("exam_title") or ""))
    exam = EXAM_BY_SLUG.get(exam_slug) or {}
    exam_title = str(paper.get("exam_title") or "") or exam.get("title") or exam_slug
    exam_category = str(paper.get("exam_category") or "") or exam.get("category") or ""
    catalog = _load_topic_catalog(conn)
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        ("catalog_mcq_uniqueness",),
    )
    existing_catalog = mcq_uniqueness.catalog_items_for_uniqueness(conn)
    unique_dna = [mcq_uniqueness.build_dna(item) for item in existing_catalog]
    unique_records = [{
        "item_id": item.get("id"),
        "topic_id": item.get("topic_id"),
        "question": str(item.get("stem") or item.get("question") or ""),
    } for item in existing_catalog]
    uniqueness_cfg = mcq_uniqueness.config_from_env()
    inserted = 0
    duplicates = 0
    skipped = 0
    unanswered = 0
    pending: List[Dict[str, Any]] = []
    for q in questions:
        number = q.get("number")
        answer_idx = q.get("answer")
        if (answer_idx is None) and number is not None:
            answer_idx = answers.get(int(number))
        source_explanation = str(q.get("explanation") or "").strip()
        if not source_explanation and number is not None and explanations:
            source_explanation = str(explanations.get(int(number)) or "").strip()
        if answer_idx is None:
            unanswered += 1
            pending.append({
                "number": number, "stem": q.get("stem") or "", "options": q.get("options") or [],
                "explanation": source_explanation,
            })
            continue
        options, idx = _normalize_options(q.get("options") or [], int(answer_idx))
        if not options or idx < 0:
            skipped += 1
            continue
        stem = _narrow(q.get("stem"), 1400)
        if len(stem) < 8:
            skipped += 1
            continue
        if not _is_objective_mcq({"stem": stem, "options": options}):
            skipped += 1
            continue
        if mcq_standalone.standalone_issue(stem, role="stem"):
            skipped += 1
            continue
        if any(mcq_standalone.standalone_issue(o, role="option") for o in options):
            skipped += 1
            continue
        topic = _resolve_topic(conn, catalog, exam_slug, stem, options, paper_title)
        if not topic:
            skipped += 1
            continue
        fmt = _infer_question_format(stem)
        explanation = _explanation_payload(
            idx, options, source_explanation, label, stem=stem, fmt=fmt,
        )
        if not explanation:
            skipped += 1
            continue
        exp_parts = [str(explanation.get("core") or ""), str(explanation.get("takeaway") or "")]
        exp_parts.extend(str(n or "") for n in (explanation.get("option_notes") or []))
        if any(mcq_standalone.standalone_issue(part, role="explanation")
               for part in exp_parts if part):
            skipped += 1
            continue
        clean, err = mcq_formats.validate_item(
            {"question": stem, "options": options, "answer": idx, "explanation": explanation},
            fmt, option_count=len(options),
        )
        if clean is None:
            skipped += 1
            continue
        stem = str(clean["question"])
        options = [str(o) for o in clean["options"]]
        if isinstance(clean["answer"], int):
            idx = int(clean["answer"])
        import item_content

        core = str(explanation.get("core") or source_explanation or "").strip()
        passage = ""
        if item_content.passage_enabled():
            try:
                generated = item_content.generate_passage(
                    {
                        "stem": stem, "question": stem, "options": options,
                        "answer": idx, "explanation": explanation,
                        "question_format": fmt, "format": fmt,
                    },
                    core, timeout=60,
                )
                passage = str(generated.get("passage") or "").strip()
            except Exception:
                passage = ""
        else:
            passage = item_content.clean_passage(core, stem=stem, options=options)
            if not passage and core:
                passage = item_content.clean_passage(
                    "The following key facts explain the idea tested by this question in simple terms. "
                    + core,
                    stem=stem, options=options,
                )
        if not passage:
            skipped += 1
            continue
        if mcq_eval.evaluate_item({
            "question": stem, "options": options, "answer": idx,
            "explanation": explanation, "question_format": fmt,
            "passage": passage,
        }, require_passage=True).get("blocking_issues"):
            skipped += 1
            continue
        fingerprint = quiz_packs.fingerprint({"question": stem, "options": options})
        source_ref = {
            "kind": SOURCE_KIND,
            "label": label,
            "exam_slug": exam_slug,
            "exam_title": exam_title,
            "year": year,
            "paper_slug": paper_slug,
            "paper_title": paper_title,
            "question_no": number,
            "source_url": source_url,
            "source_site": source_site,
            "answer_key_url": answer_key_url,
        }
        probe = {
            "question": stem,
            "options": options,
            "answer": idx,
            "question_format": fmt,
            "source_ref": source_ref,
        }
        dna = mcq_uniqueness.build_dna(probe)
        decision = mcq_uniqueness.evaluate_candidate(
            dna, unique_dna, config=uniqueness_cfg, existing_records=unique_records,
        )
        if not decision.get("unique"):
            duplicates += 1
            continue
        payload = {
            "previous_year": {
                "exam_slug": exam_slug,
                "exam_title": exam_title,
                "exam_category": exam_category,
                "year": year,
                "paper_slug": paper_slug,
                "paper_title": paper_title,
                "question_no": number,
                "source_url": source_url,
                "source_site": source_site,
            },
            "passage": passage,
        }
        annotated = mcq_uniqueness.annotate_item(probe, dna, decision)
        if annotated.get("uniqueness"):
            payload["uniqueness"] = annotated["uniqueness"]
        row = conn.execute(
            "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, explanation, "
            "payload, source_ref, difficulty, cognitive, status, quality) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'medium', 'recall', 'approved', 78) "
            "ON CONFLICT (fingerprint) DO NOTHING RETURNING id",
            (
                fingerprint, int(topic["id"]), fmt, stem, _jsonb(options), _jsonb(int(idx)),
                _jsonb(explanation), _jsonb(payload), _jsonb(source_ref),
            ),
        ).fetchone()
        if row:
            inserted += 1
            unique_dna.append(dna)
            unique_records.append({
                "item_id": int(row["id"]),
                "topic_id": int(topic["id"]),
                "question": stem,
            })
        else:
            duplicates += 1
    item_count = int(conn.execute(
        "SELECT count(*) AS c FROM catalog.items WHERE status = 'approved' "
        "AND source_ref->>'kind' = %s AND source_ref->>'paper_slug' = %s",
        (SOURCE_KIND, paper_slug),
    ).fetchone()["c"] or 0)
    metadata = _json_load(paper.get("metadata"), {})
    metadata.pop("pending_questions", None)
    metadata["parsed_questions"] = len(questions)
    metadata["last_publish"] = {"inserted": inserted, "duplicates": duplicates, "skipped": skipped,
                                "unanswered": unanswered}
    if answer_key_url:
        metadata["answer_key_url"] = answer_key_url
    if inserted > 0 or item_count > 0:
        status = "published"
    elif unanswered > 0:
        status = "needs_key"
        metadata["pending_questions"] = pending[: max_questions_per_paper()]
    else:
        status = "parsed"
    conn.execute(
        "UPDATE catalog.previous_year_papers SET item_count = %s, question_count = %s, status = %s, "
        "metadata = %s, answer_key_url = CASE WHEN %s <> '' THEN %s ELSE answer_key_url END, "
        "last_error = '', updated_at = now(), last_crawled_at = now() WHERE id = %s",
        (item_count, len(questions), status, _jsonb(metadata), answer_key_url, answer_key_url,
         int(paper["id"])),
    )
    return {
        "paper_slug": paper_slug, "status": status, "inserted": inserted, "duplicates": duplicates,
        "skipped": skipped, "unanswered": unanswered, "item_count": item_count,
        "question_count": len(questions),
    }


def _apply_answer_key_to_paper(conn: Any, paper_row: Dict[str, Any], answers: Dict[int, int],
                               answer_key_url: str,
                               explanations: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    metadata = _json_load(paper_row.get("metadata"), {})
    pending = metadata.get("pending_questions") if isinstance(metadata.get("pending_questions"), list) else []
    if not pending:
        conn.execute(
            "UPDATE catalog.previous_year_papers SET metadata = %s, answer_key_url = CASE WHEN %s <> '' "
            "THEN %s ELSE answer_key_url END, updated_at = now() WHERE id = %s",
            (_jsonb({**metadata, "answer_key_available": True}), answer_key_url, answer_key_url,
             int(paper_row["id"])),
        )
        return {"paper_slug": paper_row.get("slug"), "status": "no_pending", "inserted": 0,
                "duplicates": 0, "skipped": 0, "unanswered": len(pending), "item_count": int(paper_row.get("item_count") or 0),
                "question_count": int(paper_row.get("question_count") or 0)}
    result = _publish_paper_items(
        conn, {**paper_row, "metadata": metadata}, pending, answers, answer_key_url,
        explanations=explanations,
    )
    result["question_count"] = max(int(paper_row.get("question_count") or 0), len(pending))
    return result


def _apply_answer_keys_for_exam_year(conn: Any, exam_slug: str, year: int,
                                     answers: Dict[int, int], answer_key_url: str,
                                     key_title: str = "",
                                     explanations: Optional[Dict[int, str]] = None) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM catalog.previous_year_papers WHERE exam_slug = %s AND year = %s "
        "AND status IN ('needs_key', 'parsed') ORDER BY updated_at DESC, id DESC LIMIT 12",
        (exam_slug, int(year)),
    ).fetchall()
    key_tokens = _subject_tokens(answer_key_url, key_title)
    results = []
    for row in rows:
        row_dict = dict(row)
        metadata = _json_load(row_dict.get("metadata"), {})
        if not metadata.get("pending_questions"):
            continue
        paper_tokens = _subject_tokens(row_dict.get("source_url"), row_dict.get("paper_title"))
        if key_tokens and paper_tokens and not (key_tokens & paper_tokens):
            continue
        results.append(_apply_answer_key_to_paper(
            conn, row_dict, answers, answer_key_url, explanations=explanations,
        ))
    return results


# ── Network fetch (SSRF-safe, pinned DNS) ────────────────────────────────────


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[Tuple[str, str]] = []
        self._href: Optional[str] = None
        self._text: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "a":
            href = ""
            for key, value in attrs:
                if key.lower() == "href" and value:
                    href = value
                    break
            self._href = href or None
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            text = _narrow("".join(self._text), 160)
            self.links.append((self._href, text))
            self._href = None
            self._text = []


def _extract_links(raw: bytes, ctype: str, base_url: str) -> List[Tuple[str, str]]:
    text = ""
    try:
        import web_research

        text = web_research._decode_html(raw, ctype)
    except Exception:
        try:
            text = raw.decode("utf-8", "replace")
        except Exception:
            text = ""
    if not text:
        return []
    parser = _AnchorParser()
    try:
        parser.feed(text)
    except Exception:
        pass
    out = []
    seen = set()
    for href, anchor in parser.links:
        raw_url = html_lib.unescape(str(href or "").strip())
        if not raw_url or raw_url.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full = urllib.parse.urljoin(base_url, raw_url)
        clean = canonical_url(full)
        if not clean or clean in seen or clean == canonical_url(base_url):
            continue
        seen.add(clean)
        out.append((clean, anchor))
    return out


def _extract_pdf_document(raw: bytes, filename: str) -> Tuple[str, str]:
    """Extract PDF text with pdftotext layout first, then pypdf, then local OCR."""
    import io
    import shutil
    import subprocess
    import tempfile

    if shutil.which("pdftotext"):
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
                fh.write(raw)
                tmp_path = fh.name
            proc = subprocess.run(
                ["pdftotext", "-layout", "-enc", "UTF-8", "-q", tmp_path, "-"],
                capture_output=True, timeout=50, check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                text = proc.stdout.decode("utf-8", "replace")
                pages = [p for p in text.split("\f")]
                if pages and not pages[-1].strip():
                    pages = pages[:-1]
                marked = "\n".join(
                    "[Page %d]\n%s" % (idx, page) for idx, page in enumerate(pages, 1) if page.strip()
                )
                if len(marked.strip()) >= 120:
                    return marked, "pdftotext"
        except Exception:
            pass
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        pages = []
        for idx, page in enumerate(reader.pages):
            if idx >= 220:
                break
            text = page.extract_text() or ""
            if text.strip():
                pages.append("[Page %d]\n%s" % (idx + 1, text))
        marked = "\n".join(pages)
        if len(marked.strip()) >= 120:
            return marked, "pypdf"
    except Exception:
        pass
    try:
        import file_ingest

        ing = file_ingest.extract_text(
            filename if filename.lower().endswith(".pdf") else filename + ".pdf",
            "application/pdf", raw, max_chars=320000,
        )
        if ing.get("ok") and str(ing.get("text") or "").strip():
            return str(ing.get("text") or ""), str((ing.get("info") or {}).get("engine") or "pdf")
    except Exception:
        pass
    return "", ""


def _extract_zip_document(raw: bytes, *, max_files: int = 8,
                          max_file_bytes: int = 24 * 1024 * 1024,
                          max_total_bytes: int = 70 * 1024 * 1024) -> str:
    """Extract text from a ZIP of official paper PDFs (bounded against zip bombs)."""
    import io
    import zipfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except Exception:
        return ""
    parts: List[str] = []
    total = 0
    count = 0
    try:
        for info in zf.infolist():
            name = str(info.filename or "")
            if info.is_dir() or not name.lower().endswith(".pdf"):
                continue
            if info.file_size <= 0 or info.file_size > max_file_bytes:
                continue
            total += int(info.file_size)
            if total > max_total_bytes or count >= max_files:
                break
            try:
                data = zf.read(info)
            except Exception:
                continue
            text, _engine = _extract_pdf_document(data, name.rsplit("/", 1)[-1])
            if text.strip() and _english_ratio(text[:12000]) >= 0.5:
                parts.append("[Document %s]\n%s" % (name.rsplit("/", 1)[-1], text))
                count += 1
            if sum(len(p) for p in parts) >= 320000:
                break
    except Exception:
        return ""
    finally:
        try:
            zf.close()
        except Exception:
            pass
    return "\n".join(parts)[:320000]


def _fetch_raw(url: str, *, max_bytes: int = DEFAULT_FETCH_MAX_BYTES,
               timeout: float = DEFAULT_FETCH_TIMEOUT) -> Dict[str, Any]:
    import feed_fetch
    import web_research

    current = str(url or "").strip()
    try:
        for _hop in range(5):
            current, pinned_ip = web_research._validate_public_url_pinned(current)
            opener = urllib.request.build_opener(
                feed_fetch._NoRedirect(), feed_fetch._PinnedHTTPHandler(pinned_ip),
                feed_fetch._PinnedHTTPSHandler(pinned_ip),
            )
            req = urllib.request.Request(current, headers=dict(web_research._BROWSER_HEADERS), method="GET")
            is_trusted_zip = trust_rank(current) >= 3 and urllib.parse.urlsplit(current).path.lower().endswith(".zip")
            hop_timeout = max(float(timeout), 45.0) if is_trusted_zip else float(timeout)
            read_cap = max(int(max_bytes), 48 * 1024 * 1024) if is_trusted_zip else int(max_bytes)
            try:
                resp = opener.open(req, timeout=hop_timeout)
            except urllib.error.HTTPError as exc:
                code = int(getattr(exc, "code", 0) or 0)
                loc = exc.headers.get("Location") if exc.headers else None
                try:
                    exc.close()
                except Exception:
                    pass
                if code in (301, 302, 303, 307, 308) and loc:
                    current = urllib.parse.urljoin(current, loc)
                    continue
                return {"ok": False, "url": url, "final_url": current, "error": "HTTP %d" % code}
            try:
                if int(resp.status) in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location") if resp.headers else None
                    if loc:
                        current = urllib.parse.urljoin(current, loc)
                        continue
                if resp.status < 200 or resp.status >= 300:
                    return {"ok": False, "url": url, "final_url": current,
                            "error": "HTTP %d" % int(resp.status)}
                ctype = str(resp.headers.get("Content-Type") or "").lower() if resp.headers else ""
                zip_allowed = "zip" in ctype and trust_rank(current) >= 2
                if ctype and not any(k in ctype for k in web_research._ALLOWED_CTYPE_KEYS) and not zip_allowed:
                    return {"ok": False, "url": url, "final_url": current,
                            "error": "unsupported content type: " + ctype[:60]}
                raw = resp.read(read_cap + 1) or b""
                if len(raw) > read_cap:
                    raw = raw[:read_cap]
                break
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        else:
            return {"ok": False, "url": url, "error": "too many redirects"}
    except Exception as exc:
        return {"ok": False, "url": url, "final_url": current, "error": str(exc)[:180]}

    path = urllib.parse.urlsplit(current).path or ""
    filename = urllib.parse.unquote(path.rsplit("/", 1)[-1]) or "document"
    fmt = "html"
    text = ""
    title = ""
    links: List[Tuple[str, str]] = []
    if ("zip" in ctype or filename.lower().endswith(".zip") or raw[:4] == b"PK\x03\x04") and trust_rank(current) >= 2:
        fmt = "pdf"
        text = _extract_zip_document(raw)
        title = _paper_title_from_url(current) or filename
        if not text.strip():
            return {"ok": False, "url": url, "final_url": current,
                    "error": "zip archive had no readable paper PDFs"}
    elif "pdf" in ctype or filename.lower().endswith(".pdf"):
        fmt = "pdf"
        try:
            extracted_pdf, _engine = _extract_pdf_document(raw, filename)
            if extracted_pdf.strip():
                text = extracted_pdf
                title = _paper_title_from_url(current) or filename
            else:
                return {"ok": False, "url": url, "final_url": current,
                        "error": "pdf has no readable text (scanned document)"}
        except Exception as exc:
            return {"ok": False, "url": url, "final_url": current, "error": "pdf error: " + str(exc)[:160]}
    else:
        if _extract_links(raw, ctype, current):
            fmt = "html"
        try:
            extracted = web_research._extract_html(raw, ctype, current, fallback_title=filename)
            text = str(extracted.get("text") or "")
            title = str(extracted.get("title") or "")
        except Exception:
            text = ""
        if len(text) < 120 and ("html" in ctype or not ctype):
            # Small or script-heavy pages can still carry plain question text.
            try:
                decoded = web_research._decode_html(raw, ctype)
                plain = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", decoded, flags=re.I | re.S)
                plain = re.sub(r"<[^>]+>", "\n", plain)
                plain = html_lib.unescape(plain)
                if len(_WS_RE.sub(" ", plain)) > len(_WS_RE.sub(" ", text)):
                    text = plain
            except Exception:
                pass
        links = _extract_links(raw, ctype, current)
        if not title:
            title = _paper_title_from_url(current) or filename
    if len(text.strip()) < 80:
        return {"ok": False, "url": url, "final_url": current, "error": "too little readable text (%d chars)" % len(text.strip())}
    return {
        "ok": True,
        "url": url,
        "final_url": current,
        "title": _narrow(title or _paper_title_from_url(current), 220),
        "text": text,
        "format": fmt,
        "links": links,
        "bytes": len(raw),
    }


def _default_search(query: str, count: int = DEFAULT_SEARCH_COUNT) -> List[Dict[str, Any]]:
    import web_research

    results, _engine, _errs = web_research.search_web(query, count=count)
    out = []
    for item in results or []:
        if not isinstance(item, dict):
            continue
        out.append({
            "url": str(item.get("url") or ""),
            "title": _narrow(item.get("title"), 200),
            "snippet": _narrow(item.get("snippet"), 300),
        })
    return out


# ── Query and source claiming ────────────────────────────────────────────────


def _claim_due_queries(conn: Any, limit: int, now: datetime.datetime) -> List[Dict[str, Any]]:
    if limit <= 0:
        return []
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY CASE
                           WHEN template = 'exam_discovery' THEN 'discovery'
                           WHEN template = 'syllabus' THEN 'syllabus'
                           ELSE 'paper'
                       END
                       ORDER BY attempts ASC, next_run_at ASC, id ASC
                   ) AS rn
            FROM catalog.paper_queries
            WHERE next_run_at <= now()
        )
        SELECT q.id, q.query, q.exam_slug, q.year, q.template, q.attempts
        FROM catalog.paper_queries q
        JOIN ranked r ON r.id = q.id
        ORDER BY r.rn ASC,
                 CASE q.template
                     WHEN 'exam_discovery' THEN 0
                     WHEN 'syllabus' THEN 1
                     ELSE 2
                 END ASC,
                 q.id ASC
        LIMIT %s
        FOR UPDATE OF q SKIP LOCKED
        """,
        (int(limit),),
    ).fetchall()
    claimed = []
    for row in rows:
        template = str(row.get("template") or "")
        if template == "followup":
            wait = followup_cooldown()
        elif template == "syllabus":
            wait = syllabus_cooldown()
        elif template == "exam_discovery":
            wait = discovery_cooldown()
        else:
            wait = query_cooldown()
        conn.execute(
            "UPDATE catalog.paper_queries SET status = 'running', attempts = attempts + 1, "
            "last_run_at = now(), next_run_at = now() + make_interval(secs => %s), updated_at = now() "
            "WHERE id = %s",
            (int(wait), int(row["id"])),
        )
        claimed.append(dict(row))
    return claimed


def _claim_due_sources(conn: Any, limit: int, now: datetime.datetime) -> List[Dict[str, Any]]:
    if limit <= 0:
        return []
    rows = conn.execute(
        "SELECT * FROM catalog.paper_sources WHERE status = 'queued' AND next_check_at <= now() "
        "ORDER BY priority DESC, attempts ASC, id ASC LIMIT %s FOR UPDATE SKIP LOCKED",
        (int(limit),),
    ).fetchall()
    claimed = []
    for row in rows:
        conn.execute(
            "UPDATE catalog.paper_sources SET attempts = attempts + 1, "
            "next_check_at = now() + interval '10 minutes', updated_at = now() WHERE id = %s",
            (int(row["id"]),),
        )
        item = dict(row)
        item["attempts"] = int(item.get("attempts") or 0) + 1
        claimed.append(item)
    return claimed


def _mark_source_result(conn: Any, source_id: int, status: str, *, error: str = "",
                        backoff_sec: int = 0, metadata_patch: Optional[Dict[str, Any]] = None) -> None:
    if status == "failed" and backoff_sec > 0:
        conn.execute(
            "UPDATE catalog.paper_sources SET status = 'queued', last_error = %s, "
            "next_check_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
            (_narrow(error, 300), int(backoff_sec), int(source_id)),
        )
    else:
        conn.execute(
            "UPDATE catalog.paper_sources SET status = %s, last_error = %s, updated_at = now() WHERE id = %s",
            (status, _narrow(error, 300), int(source_id)),
        )
    if metadata_patch:
        conn.execute(
            "UPDATE catalog.paper_sources SET metadata = metadata || %s WHERE id = %s",
            (_jsonb(metadata_patch), int(source_id)),
        )


def _discover_page_links(conn: Any, source: Dict[str, Any], links: Sequence[Tuple[str, str]],
                         exam_slug: str, year: Optional[int]) -> int:
    depth = int(source.get("depth") or 0)
    if depth >= max_depth():
        return 0
    added = 0
    for href, anchor in list(links)[:DEFAULT_LINK_SCAN_LIMIT]:
        if not acceptable_url(href, title=anchor):
            continue
        if looks_like_answer_key(href, anchor):
            kind = "answer_key"
        elif looks_like_syllabus(href, anchor):
            kind = "syllabus"
        else:
            kind = "paper"
        link_exam = infer_exam(anchor + " " + href, href, fallback=exam_slug)
        link_year = infer_year(anchor + " " + href, href, fallback=year) if kind != "syllabus" else None
        if _enqueue_source(
            conn, href, kind=kind, exam_slug=link_exam, year=link_year, title=anchor,
            parent_url=str(source.get("url") or ""), depth=depth + 1,
        ):
            added += 1
            if added >= DEFAULT_MAX_LINKS_PER_PAGE:
                break
    return added


def _handle_answer_key_document(conn: Any, source: Dict[str, Any], result: Dict[str, Any],
                                exam_slug: str, year: int, answers: Dict[int, int],
                                explanations: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    title = _narrow(result.get("title") or source.get("title") or _paper_title_from_url(result.get("final_url") or source["url"]), 200)
    answer_key_url = str(result.get("final_url") or source["url"])
    _upsert_answer_key(
        conn, exam_slug=exam_slug, year=year, source_url=answer_key_url, title=title,
        answers=answers, explanations=explanations,
    )
    import pyq_research

    if pyq_research.research_enabled():
        applied = pyq_research.apply_answer_key_to_papers(
            conn, exam_slug, year, answers, answer_key_url, key_title=title,
            explanations=explanations,
        )
    else:
        applied = _apply_answer_keys_for_exam_year(
            conn, exam_slug, year, answers, answer_key_url, key_title=title,
            explanations=explanations,
        )
    return {"kind": "answer_key", "exam_slug": exam_slug, "year": year, "answers": len(answers),
            "papers": applied}


def _process_document(conn: Any, source: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    final_url = canonical_url(result.get("final_url") or source["url"]) or str(source["url"])
    fmt = str(result.get("format") or "html")
    text = normalize_document_text(result.get("text") or "", fmt)
    title = _narrow(result.get("title") or source.get("title") or _paper_title_from_url(final_url), 200)
    if _is_solution_page(final_url, title):
        return {"kind": "rejected", "reason": "solution_page"}
    source_exam = str(source.get("exam_slug") or "")
    source_year_raw = source.get("year")
    source_year = int(source_year_raw) if source_year_raw else None
    exam_slug = infer_exam(title + " " + final_url, final_url, fallback=source_exam)
    registry = EXAM_BY_SLUG.get(exam_slug)
    if registry is None and exam_slug:
        registry = exam_directory.exam_by_slug(conn, exam_slug)
    if not exam_slug or registry is None:
        return {"kind": "rejected", "reason": "unknown exam"}
    year = infer_year(title + " " + final_url, final_url, fallback=source_year)
    if year is None:
        year = infer_year(text[:4000], "", fallback=None)
    if year is None:
        return {"kind": "rejected", "reason": "unknown year"}
    exam = registry

    questions = parse_questions_from_text(text, max_questions=max_questions_per_paper())
    answers_map = parse_answer_key(text)
    explanations_map = parse_answer_key_explanations(text)
    source_kind = str(source.get("kind") or "paper")
    # A pure answer-key document: no parsed MCQs, but a sizable key table.
    if (not questions) and len(answers_map) >= 3:
        if source_kind == "index":
            return {"kind": "rejected", "reason": "answer key on index page"}
        if source_kind != "answer_key" and len(answers_map) < 8:
            return {"kind": "rejected", "reason": "too few answers for an answer key"}
        source_issue = paper_source_issue(conn, exam_slug, title, final_url, text)
        if source_issue:
            return {"kind": "rejected", "reason": source_issue}
        return _handle_answer_key_document(
            conn, source, result, exam_slug, year, answers_map, explanations_map,
        )

    if questions:
        source_issue = paper_source_issue(conn, exam_slug, title, final_url, text)
        if source_issue:
            return {"kind": "rejected", "reason": source_issue}
        answers = answers_map
        explanations = explanations_map
        answer_key_url = final_url if answers_map and not any(q.get("answer") is not None for q in questions) else ""
        paper_title = title or _paper_title_from_url(final_url)
        if not answers:
            stored, stored_url, stored_explanations = _lookup_answer_key(
                conn, exam_slug, year, final_url + " " + paper_title,
            )
            if stored:
                answers = stored
                answer_key_url = stored_url
                explanations = explanations or stored_explanations
        checksum = hashlib.sha256(text.encode("utf-8")).hexdigest()
        slug_seed = hashlib.sha1(final_url.encode("utf-8")).hexdigest()[:10]
        import pyq_research

        research_mode = pyq_research.research_enabled()
        paper_code = _extract_paper_code(paper_title, final_url, text)
        info = {
            "slug": "pyq-%s-%d-%s" % (exam_slug, year, slug_seed),
            "exam_slug": exam_slug,
            "exam_title": exam["title"],
            "exam_category": exam.get("category") or "",
            "year": year,
            "paper_title": paper_title,
            "paper_code": paper_code,
            "source_url": final_url,
            "source_site": _host(final_url),
            "source_kind": fmt,
            "answer_key_url": answer_key_url,
            "checksum": checksum,
            "status": "researching" if research_mode else "parsed",
            "question_count": len(questions),
            "metadata": {
                "format": fmt,
                "language": "en",
                "query": str((source.get("metadata") or {}).get("query") or ""),
                "discovered_from": str(source.get("parent_url") or ""),
                "fetch_bytes": int(result.get("bytes") or 0),
            },
        }
        paper = _upsert_paper(conn, info)
        if research_mode:
            embedded = any(q.get("answer") is not None for q in questions)
            source_kind = "embedded_answer" if embedded else ("answer_key" if answer_key_url else "question_paper")
            synced = pyq_research.sync_paper_questions(
                conn, paper, questions, answers, explanations=explanations,
                answer_key_url=answer_key_url, source_kind=source_kind,
            )
            paper_state = synced.get("paper") if isinstance(synced.get("paper"), dict) else {}
            return {
                "kind": "paper", "paper_slug": str(paper.get("slug") or ""),
                "status": str(paper_state.get("status") or ("researching" if synced.get("total") else "parsed")),
                "inserted": 0, "duplicates": 0, "skipped": 0,
                "unanswered": 0, "item_count": 0,
                "question_count": synced.get("total") or len(questions),
                "questions_synced": synced.get("synced") or 0, "research": True,
            }
        published = _publish_paper_items(
            conn, paper, questions, answers, answer_key_url, explanations=explanations,
        )
        if published["status"] == "needs_key":
            followup = '"%s" %d answer key marking scheme' % (paper_title[:100], year)
            _upsert_query(conn, followup, exam_slug=exam_slug, year=year, template="followup",
                          cooldown=followup_cooldown())
        return {"kind": "paper", **published}
    if len(answers_map) >= 3 and source_kind == "answer_key":
        return _handle_answer_key_document(
            conn, source, result, exam_slug, year, answers_map, explanations_map,
        )
    return {"kind": "no_questions", "exam_slug": exam_slug, "year": year, "chars": len(text)}


# ── Cycle runner, planner and ETA handler ────────────────────────────────────


def _run_query(conn: Any, query_row: Dict[str, Any], stats: Dict[str, Any],
               search_fn: Any, now: datetime.datetime) -> None:
    text = str(query_row.get("query") or "")
    try:
        results = search_fn(text, DEFAULT_SEARCH_COUNT)
    except Exception as exc:
        conn.execute(
            "UPDATE catalog.paper_queries SET status = 'failed', last_error = %s, updated_at = now() WHERE id = %s",
            (_narrow(exc, 300), int(query_row["id"])),
        )
        stats["query_errors"].append("%s: %s" % (text[:60], str(exc)[:100]))
        return
    template = str(query_row.get("template") or "")
    exam_slug = str(query_row.get("exam_slug") or "")
    year = int(query_row["year"]) if query_row.get("year") else None
    added = 0
    if template == "exam_discovery":
        discovered = exam_directory.discover_from_results(conn, results or [])
        stats["exams_promoted"] += len(discovered.get("promoted") or [])
        stats["exam_candidates"] += int(discovered.get("candidates") or 0)
        conn.execute(
            "UPDATE catalog.paper_queries SET status = 'done', last_error = '', discovered = %s, "
            "updated_at = now() WHERE id = %s",
            (len(discovered.get("promoted") or []), int(query_row["id"])),
        )
        stats["queries_done"] += 1
        return
    for item in results or []:
        url = canonical_url(item.get("url") or "")
        title = _narrow(item.get("title"), 200)
        if not url or not acceptable_url(url, title=title):
            continue
        if template == "syllabus":
            inferred_exam = exam_slug or infer_exam(title + " " + url, url, fallback="")
            if not inferred_exam:
                continue
            if not (inferred_exam in EXAM_BY_SLUG or exam_directory.exam_by_slug(conn, inferred_exam)):
                continue
            added_now = _enqueue_source(
                conn, url, kind="syllabus", exam_slug=inferred_exam, year=None, title=title, depth=0,
            )
            if added_now:
                added += 1
                stats["syllabus_queued"] += 1
                conn.execute(
                    "UPDATE catalog.paper_sources SET metadata = metadata || %s WHERE url = %s",
                    (_jsonb({"query": text[:200], "role": "syllabus"}), url),
                )
            continue
        inferred_exam = infer_exam(title + " " + url, url, fallback=exam_slug)
        known_exam = inferred_exam in EXAM_BY_SLUG or bool(exam_directory.exam_by_slug(conn, inferred_exam))
        if not known_exam:
            inferred_exam = exam_slug
        if not inferred_exam:
            continue
        inferred_year = infer_year(title + " " + url, url, fallback=year)
        if looks_like_answer_key(url, title):
            kind = "answer_key"
        elif looks_like_syllabus(url, title):
            kind = "syllabus"
            inferred_year = None
        else:
            kind = "paper"
        added_now = _enqueue_source(
            conn, url, kind=kind, exam_slug=inferred_exam, year=inferred_year, title=title,
            depth=0,
        )
        if added_now:
            added += 1
            conn.execute(
                "UPDATE catalog.paper_sources SET metadata = metadata || %s WHERE url = %s",
                (_jsonb({"query": text[:200]}), url),
            )
    conn.execute(
        "UPDATE catalog.paper_queries SET status = 'done', last_error = '', discovered = %s, "
        "updated_at = now() WHERE id = %s",
        (added, int(query_row["id"])),
    )
    stats["queries_done"] += 1
    stats["discovered"] += added


def _text_is_english(text: str) -> bool:
    sample = str(text or "")[:24000]
    latin = sum(1 for ch in sample if "a" <= ch.lower() <= "z")
    other_alpha = sum(1 for ch in sample if ord(ch) > 0x024F and ch.isalpha())
    if latin < 30:
        return False
    if other_alpha > max(12, int(latin * 0.30)):
        return False
    if any(0xE000 <= ord(ch) <= 0xF8FF for ch in sample):
        return False
    return _english_ratio(sample) >= 0.5


def _process_syllabus(conn: Any, source: Dict[str, Any], result: Dict[str, Any],
                      final_url: str) -> Dict[str, Any]:
    fmt = str(result.get("format") or "html")
    text = normalize_document_text(result.get("text") or "", fmt)
    title = _narrow(result.get("title") or source.get("title") or _paper_title_from_url(final_url), 200)
    source_exam = str(source.get("exam_slug") or "")
    exam_slug = source_exam or infer_exam(title + " " + final_url, final_url, fallback="")
    registry = EXAM_BY_SLUG.get(exam_slug) or (exam_directory.exam_by_slug(conn, exam_slug) if exam_slug else None)
    if not exam_slug or registry is None:
        return {"kind": "rejected", "reason": "unknown exam"}
    if len(text.strip()) < 80:
        return {"kind": "rejected", "reason": "syllabus text too short"}
    if not _text_is_english(text):
        return {"kind": "rejected", "reason": "not an English syllabus"}
    stored = exam_analysis.store_syllabus(
        conn, exam_slug=exam_slug, source_url=final_url,
        title=title or "Syllabus", text=text,
    )
    if not stored.get("ok"):
        return {"kind": "rejected", "reason": stored.get("reason") or "syllabus store failed"}
    return {"kind": "syllabus", "exam_slug": exam_slug, **stored}


def _process_source(conn: Any, source: Dict[str, Any], stats: Dict[str, Any], fetch_fn: Any,
                    now: datetime.datetime) -> None:
    url = str(source.get("url") or "")
    try:
        result = fetch_fn(url)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)[:180]}
    if not isinstance(result, dict) or not result.get("ok"):
        error = str((result or {}).get("error") or "fetch failed")[:180]
        attempts = int(source.get("attempts") or 1)
        max_attempts = int(source.get("max_attempts") or 3)
        if attempts >= max_attempts:
            _mark_source_result(conn, int(source["id"]), "failed", error=error)
        else:
            _mark_source_result(conn, int(source["id"]), "failed", error=error,
                               backoff_sec=min(86400, 300 * (2 ** min(5, attempts - 1))))
        stats["source_errors"].append("%s: %s" % (url[:70], error[:100]))
        return
    stats["sources_fetched"] += 1
    final_url = canonical_url(result.get("final_url") or url) or url
    stats["results"].append({"url": final_url})
    links = result.get("links") if isinstance(result.get("links"), list) else []
    exam_for_links = infer_exam(str(result.get("title") or "") + " " + final_url, final_url,
                                fallback=str(source.get("exam_slug") or ""))
    year_for_links = infer_year(str(result.get("title") or "") + " " + final_url, final_url,
                                fallback=source.get("year"))
    added_links = 0
    if links:
        added_links = _discover_page_links(conn, source, links, exam_for_links, year_for_links)
        stats["links_added"] += added_links
    try:
        if str(source.get("kind") or "") == "syllabus":
            outcome = _process_syllabus(conn, source, result, final_url)
        else:
            outcome = _process_document(conn, source, result)
    except Exception as exc:
        outcome = {"kind": "error", "error": str(exc)[:180]}
        stats["parse_errors"].append("%s: %s" % (url[:70], str(exc)[:100]))
    stats["outcomes"].append({"url": final_url, **{k: v for k, v in outcome.items() if k != "papers"}})
    if outcome.get("kind") == "syllabus" and outcome.get("stored"):
        stats["syllabus_stored"] += 1
    if outcome.get("kind") == "paper" and outcome.get("inserted"):
        stats["items_inserted"] += int(outcome.get("inserted") or 0)
        stats["papers_published"] += 1
    elif outcome.get("kind") == "paper" and outcome.get("item_count"):
        stats["papers_seen"] += 1
    elif outcome.get("kind") == "answer_key":
        stats["answer_keys"] += 1
        stats["items_inserted"] += sum(int(p.get("inserted") or 0) for p in outcome.get("papers") or [])
    if outcome.get("kind") in ("rejected", "error", "no_questions"):
        _mark_source_result(conn, int(source["id"]), "rejected" if outcome.get("kind") == "rejected" else "fetched",
                            error=outcome.get("reason") or outcome.get("error") or "")
    else:
        _mark_source_result(conn, int(source["id"]), "fetched",
                            metadata_patch={"outcome": outcome.get("kind"), "exam_slug": outcome.get("exam_slug") or "",
                                            "year": outcome.get("year")})


def run_cycle(*, task_id: int = 0, search_fn: Optional[Any] = None, fetch_fn: Optional[Any] = None,
              now: Optional[datetime.datetime] = None, query_limit: Optional[int] = None,
              link_limit: Optional[int] = None) -> Dict[str, Any]:
    """Run one bounded crawl cycle: search due queries, then fetch due sources."""
    if not enabled():
        return {"ok": True, "skipped": True, "reason": "disabled"}
    moment = now or datetime.datetime.now(datetime.timezone.utc)
    searcher = search_fn or _default_search
    fetcher = fetch_fn or _fetch_raw
    q_limit = max_queries_per_cycle() if query_limit is None else max(0, int(query_limit))
    l_limit = max_links_per_cycle() if link_limit is None else max(0, int(link_limit))
    stats: Dict[str, Any] = {
        "ok": True, "task_id": int(task_id or 0), "date": today_iso(moment),
        "queries_run": 0, "queries_done": 0, "discovered": 0, "links_added": 0,
        "sources_fetched": 0, "papers_published": 0, "papers_seen": 0,
        "answer_keys": 0, "items_inserted": 0, "syllabus_queued": 0, "syllabus_stored": 0,
        "exams_promoted": 0, "exam_candidates": 0, "cook_enqueued": 0,
        "query_errors": [], "source_errors": [], "parse_errors": [], "outcomes": [], "results": [],
    }
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            seed_queries(conn)
            seed_index_sources(conn)
            queries = _claim_due_queries(conn, q_limit, moment)
        stats["queries_run"] = len(queries)
        for q in queries:
            with conn.transaction():
                _run_query(conn, q, stats, searcher, moment)
        for _ in range(l_limit):
            with conn.transaction():
                claimed = _claim_due_sources(conn, 1, moment)
            if not claimed:
                break
            source = claimed[0]
            with conn.transaction():
                _process_source(conn, source, stats, fetcher, moment)
        # Keep index pages and syllabi fresh so new official papers and updated
        # syllabi are found again on later cycles.
        with conn.transaction():
            conn.execute(
                "UPDATE catalog.paper_sources SET status = 'queued', next_check_at = now(), updated_at = now() "
                "WHERE kind = 'index' AND status = 'fetched' "
                "AND updated_at < now() - make_interval(secs => %s)",
                (link_requeue_seconds(),),
            )
            conn.execute(
                "UPDATE catalog.paper_sources SET status = 'queued', next_check_at = now(), updated_at = now() "
                "WHERE kind = 'syllabus' AND status = 'fetched' "
                "AND updated_at < now() - make_interval(secs => %s)",
                (syllabus_cooldown(),),
            )
            try:
                cooking = exam_analysis.plan_exam_cooking(conn)
                stats["cook_enqueued"] = int(cooking.get("created") or 0)
            except Exception as exc:
                stats["parse_errors"].append("cook planner: %s" % str(exc)[:80])
    stats["results"] = stats["results"][:20]
    stats["outcomes"] = stats["outcomes"][:20]
    stats["query_errors"] = stats["query_errors"][:10]
    stats["source_errors"] = stats["source_errors"][:10]
    stats["parse_errors"] = stats["parse_errors"][:10]
    return stats


def plan_paper_refresh(conn: Any) -> Dict[str, Any]:
    """Enqueue the next bounded previous-year crawl task when work is due."""
    out: Dict[str, Any] = {"enabled": enabled(), "created": 0, "due_queries": 0, "due_sources": 0}
    if not out["enabled"]:
        return out
    seed_queries(conn)
    seed_index_sources(conn)
    active = conn.execute(
        "SELECT id FROM catalog.agent_tasks WHERE kind = %s AND status IN ('queued', 'submitted', 'running') LIMIT 1",
        (KIND_REFRESH,),
    ).fetchone()
    if active:
        return out
    latest = conn.execute(
        "SELECT status, updated_at, EXTRACT(EPOCH FROM (now() - updated_at)) AS age_sec "
        "FROM catalog.agent_tasks WHERE kind = %s ORDER BY id DESC LIMIT 1",
        (KIND_REFRESH,),
    ).fetchone()
    if latest:
        age = float(latest.get("age_sec") or 0.0)
        last_status = str(latest.get("status") or "")
        if last_status == "done" and age < refresh_interval():
            out["throttled"] = True
            return out
        if last_status != "done" and age < retry_seconds():
            out["retry_wait"] = True
            return out
    due_q = conn.execute(
        "SELECT count(*) AS c FROM catalog.paper_queries WHERE next_run_at <= now()"
    ).fetchone()
    due_s = conn.execute(
        "SELECT count(*) AS c FROM catalog.paper_sources WHERE status = 'queued' AND next_check_at <= now()"
    ).fetchone()
    out["due_queries"] = int((due_q or {}).get("c") or 0)
    out["due_sources"] = int((due_s or {}).get("c") or 0)
    if out["due_queries"] <= 0 and out["due_sources"] <= 0:
        return out
    try:
        catalog_ops.enqueue_task(
            kind=KIND_REFRESH,
            target={"date": today_iso()},
            priority=55,
            dedupe_key="papers-refresh",
            conn=conn,
        )
        out["created"] = 1
    except Exception as exc:
        out["error"] = str(exc)[:200]
    return out


def _mark_task_failed(task_id: int, task: Dict[str, Any], exc: Exception) -> None:
    code = str(getattr(exc, "code", "papers_refresh_failed") or "papers_refresh_failed")
    message = str(exc or "papers refresh failed")[:400]
    attempts = int(task.get("attempts") or 1)
    max_attempts = int(task.get("max_attempts") or 3)
    terminal = bool(getattr(exc, "terminal", False)) or attempts >= max_attempts
    payload = {"ok": False, "error": message, "error_code": code}
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            if terminal:
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'failed', last_error = %s, result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(task_id)),
                )
            else:
                delay = catalog_supply.retry_delay_seconds(attempts, task_id)
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'queued', last_error = %s, result = %s, "
                    "available_at = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                    (message, _jsonb(payload), int(delay), int(task_id)),
                )


def handle_papers_refresh_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """ETA IO handler: run one previous-year crawl cycle with durable task state."""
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
                raise ValueError("catalog papers refresh task not found")
            if row.get("status") == "done" and isinstance(row.get("result"), dict):
                return dict(row["result"])
            if row.get("status") == "running":
                try:
                    running_age = float(row.get("age_sec") or 0.0)
                except (TypeError, ValueError):
                    running_age = 0.0
                if running_age < catalog_supply.stale_running_seconds():
                    return {"ok": True, "task_id": task_id, "status": "running", "skipped": True,
                            "already_running": True}
            attempts = int(row.get("attempts") or 0) + 1
            task_row = conn.execute(
                "UPDATE catalog.agent_tasks SET status = 'running', attempts = %s, updated_at = now() "
                "WHERE id = %s RETURNING *",
                (attempts, task_id),
            ).fetchone()
            task = dict(task_row)
    try:
        result = run_cycle(task_id=task_id)
        result.update({"task_id": task_id, "status": "done", "attempts": attempts})
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'done', last_error = '', result = %s, "
                    "updated_at = now() WHERE id = %s",
                    (_jsonb(result), task_id),
                )
        try:
            catalog_ops.set_heartbeat(PIPELINE_PAPERS, {
                "task_id": task_id,
                "queries_done": int(result.get("queries_done") or 0),
                "sources_fetched": int(result.get("sources_fetched") or 0),
                "papers_published": int(result.get("papers_published") or 0),
                "items_inserted": int(result.get("items_inserted") or 0),
                "errors": int(len(result.get("source_errors") or []) + len(result.get("query_errors") or [])),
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


def previous_year_health(conn: Any) -> Dict[str, Any]:
    """Small health view for catalog_ops.catalog_health and admin diagnostics."""
    out: Dict[str, Any] = {"enabled": enabled()}
    papers = conn.execute(
        "SELECT count(*) FILTER (WHERE status = 'published')::int AS published, "
        "count(*) FILTER (WHERE status = 'needs_key')::int AS needs_key, "
        "count(*)::int AS total, COALESCE(sum(item_count), 0)::int AS items "
        "FROM catalog.previous_year_papers"
    ).fetchone()
    sources = conn.execute(
        "SELECT status, count(*) AS c FROM catalog.paper_sources GROUP BY status"
    ).fetchall()
    queries = conn.execute(
        "SELECT count(*) FILTER (WHERE next_run_at <= now())::int AS due, "
        "count(*) FILTER (WHERE status = 'done')::int AS done, count(*)::int AS total "
        "FROM catalog.paper_queries"
    ).fetchone()
    task = conn.execute(
        "SELECT status, updated_at, last_error FROM catalog.agent_tasks WHERE kind = %s ORDER BY id DESC LIMIT 1",
        (KIND_REFRESH,),
    ).fetchone()
    out["papers"] = {k: int((papers or {}).get(k) or 0) for k in ("published", "needs_key", "total", "items")}
    out["sources"] = {str(r["status"]): int(r["c"] or 0) for r in sources}
    out["queries"] = {k: int((queries or {}).get(k) or 0) for k in ("due", "done", "total")}
    try:
        directory = conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'active' AND language = 'en')::int AS active, "
            "count(*) FILTER (WHERE source = 'discovered' AND status = 'active')::int AS discovered, "
            "count(*) FILTER (WHERE source = 'discovered' AND status = 'candidate')::int AS candidates "
            "FROM catalog.exam_directory"
        ).fetchone()
        out["exams"] = {k: int((directory or {}).get(k) or 0) for k in ("active", "discovered", "candidates")}
    except Exception:
        out["exams"] = {"active": 0, "discovered": 0, "candidates": 0}
    try:
        syll = conn.execute(
            "SELECT count(*) FILTER (WHERE active)::int AS active, count(DISTINCT exam_slug)::int AS exams "
            "FROM catalog.exam_syllabi"
        ).fetchone()
        out["syllabi"] = {k: int((syll or {}).get(k) or 0) for k in ("active", "exams")}
    except Exception:
        out["syllabi"] = {"active": 0, "exams": 0}
    try:
        import pyq_research

        out["research"] = pyq_research.pyq_research_health(conn)
    except Exception:
        out["research"] = {}
    out["last_status"] = (task or {}).get("status") or ""
    out["last_error"] = str((task or {}).get("last_error") or "")[:200]
    out["last_updated"] = (task or {}).get("updated_at").isoformat() if (task or {}).get("updated_at") else None
    return out
