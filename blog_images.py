#!/usr/bin/env python3
"""Free, keyless image search for Zivo Blog posts.

Internet-first like the Gracewood Industry content agent:

1. Openverse (https://api.openverse.org/v1/images/) - free, no API key, filtered
   to attribution-free licenses (default cc0,pdm).
2. Wikimedia Commons (https://commons.wikimedia.org/w/api.php) - free, no API
   key, accepting only CC0, Public Domain and copyrighted-free-use files.

Every downloaded image is validated (public URL, safe redirects, image MIME,
size bounds), hashed with SHA-256 and returned as a candidate with credit,
license, source URL and dimensions. Callers track used URLs and hashes so the
same picture is never reused across posts. When both services return nothing,
the caller keeps the deterministic brand SVG cover instead of failing the post.
"""
from __future__ import annotations

import hashlib
import html as html_lib
import os
import re
import secrets
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import requests

import web_research

USER_AGENT = "ZivoBlogAgent/1.0 (+https://zivo.fyi/blog/)"
OPENVERSE_API_URL = "https://api.openverse.org/v1/images/"
WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
DEFAULT_LICENSES = ("cc0", "pdm")
ACCEPTED_MIME_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
ACCEPTED_FILETYPES = {"jpg", "jpeg", "png", "webp"}
DEFAULT_MAX_BYTES = 8_000_000
MIN_BYTES = 1000
MAX_REDIRECTS = 4
IMAGE_TIMEOUT = (5.0, 18.0)
API_TIMEOUT = (5.0, 15.0)

NOISE_WORDS = {
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "in", "into", "is", "of", "on", "or",
    "the", "to", "with", "photo", "photos", "photograph", "photography", "image", "images", "picture",
    "pictures", "realistic", "photorealistic", "stock", "free", "royalty", "closeup", "close", "up",
    "shot", "view", "high", "quality", "resolution", "hd", "4k", "cinematic", "professional",
    "stunning", "beautiful", "detailed", "detail", "macro", "angle", "perspective", "editorial",
    "zivo", "zivo.ai", "zivofyi",
}
NON_PHOTO_TERMS = (
    "sticker", "stickers", "clipart", "clip art", "illustration", "illustrated", "illustrations",
    "cartoon", "cartoons", "infographic", "infographics", "logo", "logos", "icon", "icons",
    "screenshot", "screen capture", "poster", "posters", "diagram", "diagrams", "vector", "svg",
    "emoji", "avatar", "chart", "charts", "graph", "graphs", "map", "maps", "print", "prints",
    "engraving", "engravings", "etching", "etchings", "lithograph", "lithographs", "caricature",
    "caricatures", "satirical", "satire", "artwork", "artworks", "painting", "paintings", "drawing",
    "drawings", "woodcut", "woodcuts", "manuscript", "manuscripts", "title page", "comic strip",
)
STOPWORDS = NOISE_WORDS | {
    "this", "that", "these", "those", "you", "your", "our", "we", "they", "it", "its", "be", "can",
    "how", "what", "why", "when", "which", "who", "not", "but", "if", "then", "than", "so", "just",
    "about", "after", "before", "over", "under", "between", "through", "during", "without", "more",
    "most", "some", "any", "all", "each", "every", "other", "only", "also", "very", "much", "many",
}


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(str(value or ""))).strip()


def _singularize(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def query_terms(value: Any) -> List[str]:
    words = re.findall(r"[a-z0-9]+", str(value or "").lower())
    out = []
    for word in words:
        w = _singularize(word)
        if len(w) > 1 and w not in STOPWORDS and w not in out:
            out.append(w)
    return out


def build_query_variants(query: Any) -> List[str]:
    """Return cleaned and original non-empty variants for one image query."""
    original = re.sub(r"\s+", " ", str(query or "")).strip()
    cleaned = " ".join(query_terms(original))
    variants: List[str] = []
    for value in (cleaned, original):
        if value and value.lower() not in {v.lower() for v in variants}:
            variants.append(value)
    return variants


def license_label(license_code: Any, version: Any = "") -> str:
    code = str(license_code or "").strip().lower()
    ver = str(version or "").strip()
    if code == "cc0":
        return "CC0%s" % (" " + ver if ver else "")
    if code == "pdm":
        return "Public Domain Mark"
    if code == "by":
        return "BY%s" % (" " + ver if ver else "")
    if code == "by-sa":
        return "BY-SA%s" % (" " + ver if ver else "")
    if not code:
        return "Unknown license"
    return "%s%s" % (code.upper(), " " + ver if ver else "")


def safe_public_url(url: Any) -> str:
    """Validate a public http(s) URL with Zivo's SSRF-safe URL validator; return '' when unsafe."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        validated = web_research.validate_public_url(raw)
        return str(validated or "")
    except Exception:
        return ""


def _url_key(url: Any) -> str:
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = parts.path.rstrip("/") or "/"
        return host + path
    except Exception:
        return str(url or "").strip().rstrip("/")


def _is_excluded(url: str, excluded_urls: Set[str]) -> bool:
    if not url:
        return False
    return url in excluded_urls or _url_key(url) in excluded_urls


def _add_excluded(excluded_urls: Set[str], url: str) -> None:
    if not url:
        return
    excluded_urls.add(url)
    excluded_urls.add(_url_key(url))


def _host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except Exception:
        return ""


def _strip_meta_html(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return _clean_text(text)


def _is_non_photo_text(text: str, query: str = "") -> bool:
    lower = str(text or "").lower()
    q_lower = str(query or "").lower()
    for term in NON_PHOTO_TERMS:
        if term in q_lower:
            continue
        if re.search(r"\b" + re.escape(term) + r"\b", lower):
            return True
        if term in ("clipart", "clip art", "screenshot", "screen capture", "infographic", "vector", "svg") and term in lower:
            return True
    return False


def filename_for(query: str, mime: str, prefix: str = "hero") -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", str(query or "").lower()).strip("-")[:32] or "image"
    ext = ACCEPTED_MIME_TYPES.get(str(mime or "").lower(), "jpg")
    return "%s-%s-%s.%s" % (prefix, stem, secrets.token_hex(4), ext)


def _open_json(url: str, params: Dict[str, Any], timeout: Tuple[float, float] = API_TIMEOUT) -> Optional[Dict[str, Any]]:
    try:
        res = requests.get(url, params=params, headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                           timeout=timeout)
        if getattr(res, "status_code", 0) != 200:
            return None
        data = res.json()
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def download_validated_image(url: str, *, max_bytes: int = DEFAULT_MAX_BYTES,
                             excluded_urls: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
    """Safely download one image with public URL checks, redirect checks, MIME and size validation."""
    excluded = excluded_urls or set()
    current = safe_public_url(url)
    if not current or _is_excluded(current, excluded):
        return None
    for _hop in range(MAX_REDIRECTS + 1):
        res = None
        try:
            res = requests.get(current, headers={"Accept": "image/*", "User-Agent": USER_AGENT},
                               timeout=IMAGE_TIMEOUT, stream=True, allow_redirects=False)
            status = int(getattr(res, "status_code", 0) or 0)
            if status in (301, 302, 303, 307, 308):
                location = ""
                try:
                    headers = getattr(res, "headers", {}) or {}
                    location = str(headers.get("location") or headers.get("Location") or "").strip()
                except Exception:
                    location = ""
                if not location:
                    return None
                nxt = safe_public_url(urllib.parse.urljoin(current, location))
                if not nxt or _is_excluded(nxt, excluded):
                    return None
                current = nxt
                continue
            if status != 200:
                return None
            headers = getattr(res, "headers", {}) or {}
            raw_ctype = headers.get("content-type") or headers.get("Content-Type") or ""
            ctype = str(raw_ctype).split(";")[0].strip().lower()
            if ctype not in ACCEPTED_MIME_TYPES:
                return None
            raw_len = headers.get("content-length") or headers.get("Content-Length") or 0
            try:
                if raw_len and int(raw_len) > max_bytes:
                    return None
            except Exception:
                pass
            chunks: List[bytes] = []
            total = 0
            for chunk in res.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            data = b"".join(chunks)
            if len(data) < MIN_BYTES or len(data) > max_bytes:
                return None
            return {"buffer": data, "mime": ctype, "final_url": current}
        except Exception:
            return None
        finally:
            try:
                if res is not None:
                    res.close()
            except Exception:
                pass
    return None


def _result_relevance(text: str, terms: Set[str]) -> int:
    if not terms:
        return 0
    result_terms = set(query_terms(text))
    return sum(1 for term in terms if term in result_terms)


def _landscape_preference(width: Any, height: Any) -> int:
    try:
        w = int(width or 0)
        h = int(height or 0)
    except Exception:
        w, h = 0, 0
    score = 0
    if w >= 700:
        score += 2
    if w >= 1200:
        score += 1
    if w > 0 and h > 0 and w > h:
        score += 2 if w / float(h) >= 1.2 else 1
    return score


def _make_candidate(candidate: Dict[str, Any], downloaded: Dict[str, Any], *, alt: str, caption: str,
                    source_url: str, credit: str, license_name: str, query: str, prefix: str,
                    width: Any = None, height: Any = None) -> Dict[str, Any]:
    data = downloaded["buffer"]
    width_i = int(width) if str(width or "").isdigit() and int(width) > 0 else 0
    height_i = int(height) if str(height or "").isdigit() and int(height) > 0 else 0
    out: Dict[str, Any] = {
        "buffer": data,
        "filename": filename_for(query, downloaded["mime"], prefix),
        "mime": downloaded["mime"],
        "alt": _clean_text(alt)[:240],
        "caption": _clean_text(caption)[:240],
        "credit": _clean_text(credit)[:160],
        "source_url": str(source_url)[:500],
        "license": _clean_text(license_name)[:80],
        "content_hash": hashlib.sha256(data).hexdigest(),
        "provider": str(candidate.get("provider") or ""),
    }
    if width_i and height_i:
        out["width"] = width_i
        out["height"] = height_i
    return out


def search_openverse(query: str, *, prefix: str, alt: str, caption: str,
                     excluded_urls: Optional[Set[str]] = None, excluded_hashes: Optional[Set[str]] = None,
                     licenses: Sequence[str] = DEFAULT_LICENSES, max_bytes: int = DEFAULT_MAX_BYTES) -> Optional[Dict[str, Any]]:
    """Search Openverse (free, keyless) for one wide, attribution-free photo."""
    excluded = excluded_urls if excluded_urls is not None else set()
    used_hashes = excluded_hashes if excluded_hashes is not None else set()
    terms = set(query_terms(query))
    allowed_licenses = {str(x).strip().lower() for x in licenses if str(x).strip()} or set(DEFAULT_LICENSES)
    attempted: Set[str] = set()
    for variant in build_query_variants(query):
        params = {
            "q": variant,
            "page_size": 20,
            "license": ",".join(sorted(allowed_licenses)),
            "aspect_ratio": "wide",
            "mature": "false",
            "extension": "jpg,png,webp",
        }
        data = _open_json(OPENVERSE_API_URL, params)
        results = (data or {}).get("results") or []
        ranked: List[Tuple[int, int, int, Dict[str, Any]]] = []
        for result in results if isinstance(results, list) else []:
            if not isinstance(result, dict):
                continue
            license_code = str(result.get("license") or "").strip().lower()
            if license_code not in allowed_licenses:
                continue
            direct_url = str(result.get("url") or "").strip()
            if not direct_url:
                continue
            landing = str(result.get("foreign_landing_url") or "").strip()
            if _is_excluded(direct_url, excluded) or (landing and _is_excluded(landing, excluded)):
                continue
            if not safe_public_url(direct_url):
                continue
            filetype = str(result.get("filetype") or "").strip().lower()
            if filetype and filetype not in ACCEPTED_FILETYPES:
                continue
            path = urllib.parse.urlsplit(direct_url).path.lower()
            if path.endswith(".svg") or path.endswith(".gif") or path.endswith(".ico"):
                continue
            if not filetype and not re.search(r"\.(?:jpe?g|png|webp)$", path):
                continue
            tags = result.get("tags") or []
            tag_text = " ".join(
                (t if isinstance(t, str) else (t.get("name") if isinstance(t, dict) else "")) or ""
                for t in tags
            )
            combined = " ".join(str(x or "") for x in (
                result.get("title"), result.get("description"), tag_text, result.get("category")))
            if _is_non_photo_text(combined, query):
                continue
            relevance = _result_relevance(combined, terms)
            if terms and relevance <= 0:
                continue
            width, height = result.get("width"), result.get("height")
            preference = _landscape_preference(width, height)
            try:
                area = int(width or 0) * int(height or 0)
            except Exception:
                area = 0
            ranked.append((relevance, preference, area, result))
        ranked.sort(key=lambda item: (-item[0], -item[1], -item[2]))
        for _rel, _pref, _area, result in ranked[:12]:
            direct_url = str(result.get("url") or "").strip()
            if direct_url in attempted:
                continue
            attempted.add(direct_url)
            downloaded = download_validated_image(direct_url, max_bytes=max_bytes, excluded_urls=excluded)
            if not downloaded:
                continue
            digest = hashlib.sha256(downloaded["buffer"]).hexdigest()
            if digest in used_hashes:
                _add_excluded(excluded, direct_url)
                continue
            landing = str(result.get("foreign_landing_url") or "").strip()
            source_url = safe_public_url(landing) or safe_public_url(downloaded.get("final_url") or direct_url)
            if not source_url or _is_excluded(source_url, excluded):
                _add_excluded(excluded, direct_url)
                continue
            creator = _clean_text(result.get("creator"))
            via = _clean_text(result.get("provider") or result.get("source") or "Openverse")
            credit = "%s / %s" % (creator, via) if creator else via
            return _make_candidate(
                {"provider": "openverse"}, downloaded, alt=alt, caption=caption, source_url=source_url,
                credit=credit, license_name=license_label(result.get("license"), result.get("license_version")),
                query=query, prefix=prefix, width=result.get("width"), height=result.get("height"),
            )
    return None


def _wikimedia_license(meta: Dict[str, Any]) -> Optional[str]:
    def meta_value(key: str) -> str:
        item = meta.get(key)
        if isinstance(item, dict):
            return _strip_meta_html(item.get("value"))
        return ""
    label = meta_value("LicenseShortName") or meta_value("UsageTerms") or meta_value("License")
    if not label:
        return None
    lower = label.lower()
    if re.search(r"(^|\W)(nc|nd)(\W|$)", lower) or "noncommercial" in lower or "no derivatives" in lower:
        return None
    if ("cc0" in lower or "public domain" in lower or lower.startswith("pd")
            or "no restrictions" in lower or "copyrighted free use" in lower):
        return label[:80]
    return None


def search_wikimedia(query: str, *, prefix: str, alt: str, caption: str,
                     excluded_urls: Optional[Set[str]] = None, excluded_hashes: Optional[Set[str]] = None,
                     max_bytes: int = DEFAULT_MAX_BYTES) -> Optional[Dict[str, Any]]:
    """Search Wikimedia Commons (free, keyless) for one attribution-free photo."""
    excluded = excluded_urls if excluded_urls is not None else set()
    used_hashes = excluded_hashes if excluded_hashes is not None else set()
    terms = set(query_terms(query))
    attempted: Set[str] = set()
    for variant in build_query_variants(query):
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap %s" % variant,
            "gsrnamespace": "6",
            "gsrlimit": "16",
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|mime",
            "iiurlwidth": "1600",
            "format": "json",
            "origin": "*",
        }
        data = _open_json(WIKIMEDIA_API_URL, params)
        pages_obj = ((data or {}).get("query") or {}).get("pages") or {}
        pages = list(pages_obj.values()) if isinstance(pages_obj, dict) else []
        ranked: List[Tuple[int, int, int, Dict[str, Any], Dict[str, Any], str]] = []
        for page in pages:
            if not isinstance(page, dict):
                continue
            info_list = page.get("imageinfo") or []
            info = info_list[0] if isinstance(info_list, list) and info_list and isinstance(info_list[0], dict) else None
            if not info:
                continue
            mime = str(info.get("mime") or "").strip().lower()
            if mime not in ACCEPTED_MIME_TYPES:
                continue
            meta = info.get("extmetadata") or {}
            if not isinstance(meta, dict):
                meta = {}
            license_name = _wikimedia_license(meta)
            if not license_name:
                continue
            def raw_meta_text(key: str) -> str:
                item = meta.get(key)
                if isinstance(item, dict):
                    return _strip_meta_html(item.get("value"))
                return _strip_meta_html(item)
            description = raw_meta_text("ImageDescription")
            title = str(page.get("title") or "")
            categories = raw_meta_text("Categories")
            artist = raw_meta_text("Artist")
            date_raw = raw_meta_text("DateTimeOriginal")
            searchable = "%s %s" % (title, description)
            # Reject artwork, prints, cartoons and illustrations even when they are public domain.
            non_photo_text = " ".join((title, description, categories, artist))
            if _is_non_photo_text(non_photo_text, query):
                continue
            relevance = _result_relevance(searchable, terms)
            if terms and relevance < min(2, len(terms)):
                continue
            preference = _landscape_preference(info.get("width"), info.get("height"))
            year_match = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", date_raw)
            year = int(year_match.group(1)) if year_match else 0
            if year and year < 1970:
                # Older archive scans may be valid public domain, but they rarely match modern study topics.
                continue
            if year >= 2010:
                preference += 3
            elif year >= 2000:
                preference += 2
            elif year >= 1990:
                preference += 1
            try:
                area = int(info.get("width") or 0) * int(info.get("height") or 0)
            except Exception:
                area = 0
            ranked.append((relevance, preference, area, page, info, license_name))
        ranked.sort(key=lambda item: (-item[0], -item[1], -item[2]))
        for _rel, _pref, _area, page, info, license_name in ranked[:10]:
            title = str(page.get("title") or "File")
            source_url = safe_public_url(info.get("descriptionurl") or "") or (
                "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe=""))
            if _is_excluded(source_url, excluded):
                continue
            urls = []
            for key in ("thumburl", "url"):
                cand_url = safe_public_url(info.get(key) or "")
                if cand_url and cand_url not in urls:
                    urls.append(cand_url)
            if not urls:
                continue
            downloaded = None
            used_url = ""
            for cand_url in urls:
                if cand_url in attempted or _is_excluded(cand_url, excluded):
                    continue
                attempted.add(cand_url)
                downloaded = download_validated_image(cand_url, max_bytes=max_bytes, excluded_urls=excluded)
                if downloaded:
                    used_url = cand_url
                    break
            if not downloaded:
                continue
            digest = hashlib.sha256(downloaded["buffer"]).hexdigest()
            if digest in used_hashes:
                _add_excluded(excluded, used_url)
                continue
            meta = info.get("extmetadata") or {}
            def raw_meta(key: str) -> str:
                item = meta.get(key) if isinstance(meta, dict) else {}
                return _strip_meta_html(item.get("value")) if isinstance(item, dict) else ""
            artist = raw_meta("Artist") or raw_meta("Credit")
            credit = ("%s / Wikimedia Commons" % artist[:80]) if artist else "Wikimedia Commons"
            width = info.get("width")
            height = info.get("height")
            if info.get("thumburl") == used_url and width and height:
                try:
                    w = int(width)
                    h = int(height)
                    target_w = min(1600, w)
                    if target_w > 0 and h > 0:
                        width = target_w
                        height = max(1, int(round(h * target_w / float(w))))
                except Exception:
                    pass
            return _make_candidate(
                {"provider": "wikimedia"}, downloaded, alt=alt, caption=caption, source_url=source_url,
                credit=credit, license_name=license_name, query=query, prefix=prefix, width=width, height=height,
            )
    return None


def find_image(query: str, *, prefix: str = "hero", alt: str = "", caption: str = "",
               excluded_urls: Optional[Set[str]] = None, excluded_hashes: Optional[Set[str]] = None,
               env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """Find one free image: Openverse first, then Wikimedia Commons. Returns None when unavailable."""
    env_map = dict(os.environ if env is None else env)
    provider = str(env_map.get("ZIVO_BLOG_IMAGE_PROVIDER") or "internet").strip().lower()
    if provider in ("none", "off", "false", "0", "disabled"):
        return None
    try:
        max_bytes = int(env_map.get("ZIVO_BLOG_IMAGE_MAX_BYTES") or DEFAULT_MAX_BYTES)
    except Exception:
        max_bytes = DEFAULT_MAX_BYTES
    if max_bytes <= 0:
        max_bytes = DEFAULT_MAX_BYTES
    raw_licenses = str(env_map.get("ZIVO_BLOG_IMAGE_LICENSES") or ",".join(DEFAULT_LICENSES))
    licenses = tuple(x.strip().lower() for x in raw_licenses.split(",") if x.strip()) or DEFAULT_LICENSES
    common = dict(prefix=prefix, alt=alt, caption=caption, excluded_urls=excluded_urls,
                  excluded_hashes=excluded_hashes, max_bytes=max_bytes)
    if provider in ("openverse", "openverse-only"):
        return search_openverse(query, licenses=licenses, **common)
    if provider in ("wikimedia", "commons", "wikimedia-only"):
        return search_wikimedia(query, **common)
    found = search_openverse(query, licenses=licenses, **common)
    if found:
        return found
    return search_wikimedia(query, **common)


def expand_queries(queries: Iterable[str], limit: int = 12) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for raw in queries:
        for variant in build_query_variants(raw):
            key = variant.lower()
            if key in seen or len(variant) < 3:
                continue
            seen.add(key)
            out.append(variant)
            if len(out) >= limit:
                return out
    return out


def find_unique_image(queries: Iterable[str], *, prefix: str = "hero", alt: str = "", caption: str = "",
                      used_urls: Optional[Set[str]] = None, used_hashes: Optional[Set[str]] = None,
                      env: Optional[Dict[str, str]] = None, attempts_per_query: int = 2) -> Optional[Dict[str, Any]]:
    """Try multiple query variants until one unused photo is downloaded."""
    urls = used_urls if used_urls is not None else set()
    hashes = used_hashes if used_hashes is not None else set()
    excluded_urls = set(urls)
    for query in expand_queries(queries, limit=24):
        for _attempt in range(max(1, attempts_per_query)):
            try:
                candidate = find_image(query, prefix=prefix, alt=alt, caption=caption,
                                       excluded_urls=excluded_urls, excluded_hashes=hashes, env=env)
            except Exception:
                candidate = None
            if not candidate:
                break
            digest = candidate.get("content_hash") or ""
            source = candidate.get("source_url") or ""
            if (digest and digest in hashes) or _is_excluded(source, excluded_urls):
                _add_excluded(excluded_urls, source)
                continue
            if digest:
                hashes.add(digest)
            if source:
                _add_excluded(urls, source)
                _add_excluded(excluded_urls, source)
            return candidate
    return None
