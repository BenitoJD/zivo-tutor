#!/usr/bin/env python3
"""YouTube transcript ingestion for Zivo Notes studio.

Reads public caption tracks (manual captions first, then auto-generated captions)
through yt-dlp without downloading video or audio. The Python module is preferred;
when it is unavailable, a local yt-dlp binary is used as a fallback. Transcripts
are normalized to plain text and capped by the caller before reaching Pi.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import requests

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_TAG_RE = re.compile(r"<[^>]+>")
_TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?\.\d{3}\s+-->")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com",
}
_TRACK_EXT_ORDER = ("json3", "vtt", "srv3", "srv2", "srv1", "ttml")


class TranscriptError(ValueError):
    """User-facing transcript lookup failure."""


def parse_youtube_url(value: Any) -> Tuple[str, str]:
    """Validate a YouTube URL and return (video_id, canonical watch URL)."""
    raw = str(value or "").strip()
    if not raw:
        raise TranscriptError("Paste a YouTube link first.")
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    try:
        u = urlparse(raw)
    except Exception:
        raise TranscriptError("That does not look like a valid YouTube link.")
    if u.scheme not in ("http", "https"):
        raise TranscriptError("Only http or https YouTube links are supported.")
    host = (u.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        raise TranscriptError("Only YouTube links are supported here. Paste a youtube.com or youtu.be link.")
    parts = [p for p in u.path.split("/") if p]
    vid = ""
    if host in ("youtu.be", "www.youtu.be"):
        vid = parts[0] if parts else ""
    elif parts and parts[0] == "watch":
        vid = (parse_qs(u.query).get("v") or [""])[0]
    elif parts and parts[0] in ("shorts", "embed", "live", "v"):
        vid = parts[1] if len(parts) > 1 else ""
    if not _ID_RE.fullmatch(vid or ""):
        raise TranscriptError("That YouTube link does not include a valid video id.")
    return vid, "https://www.youtube.com/watch?v=" + vid


def _clean_caption_text(text: str) -> str:
    s = _LONG_DASH_RE.sub("-", str(text or ""))
    s = html.unescape(s)
    s = _TAG_RE.sub(" ", s)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_json3(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:
        return ""
    pieces: List[str] = []
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        return ""
    for ev in events:
        if not isinstance(ev, dict):
            continue
        segs = ev.get("segs")
        if not isinstance(segs, list):
            continue
        piece = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict))
        piece = _LONG_DASH_RE.sub("-", html.unescape(piece)).strip()
        if piece:
            pieces.append(piece)
    return _clean_caption_text(" ".join(pieces))


def _parse_vtt(raw: str) -> str:
    lines: List[str] = []
    for raw_line in str(raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line or line.upper().startswith(("WEBVTT", "NOTE", "STYLE", "REGION", "KIND:", "LANGUAGE:")):
            continue
        if _TIMESTAMP_RE.match(line) or "-->" in line:
            continue
        if re.fullmatch(r"\d+", line):
            continue
        line = _LONG_DASH_RE.sub("-", html.unescape(_TAG_RE.sub("", line))).strip()
        if not line:
            continue
        if lines and lines[-1].lower() == line.lower():
            continue
        lines.append(line)
    return _clean_caption_text(" ".join(lines))


def _parse_caption_body(raw: str, url: str = "") -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.startswith("{") or "json3" in str(url):
        out = _parse_json3(s)
        if out:
            return out
    if s.upper().startswith("WEBVTT") or "-->" in s:
        out = _parse_vtt(s)
        if out:
            return out
    # srv/ttml style XML or plain text fallback: strip tags and timestamps.
    plain = _parse_vtt(s) if "-->" in s else _clean_caption_text(s)
    return plain


def _load_info(url: str) -> Dict[str, Any]:
    errors: List[str] = []
    try:
        import yt_dlp  # type: ignore
    except Exception:
        yt_dlp = None
    if yt_dlp is not None:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "socket_timeout": 20,
            "retries": 1,
            "extract_flat": False,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if isinstance(info, dict):
                return info
            errors.append("yt-dlp returned no metadata")
        except Exception as exc:
            errors.append(str(exc))
    binary = os.environ.get("ZIVO_YTDLP") or shutil.which("yt-dlp")
    if not binary:
        try:
            candidate = "/opt/homebrew/bin/yt-dlp"
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                binary = candidate
        except Exception:
            binary = None
    if binary:
        try:
            proc = subprocess.run(
                [binary, "--dump-single-json", "--skip-download", "--no-playlist", "--no-warnings", url],
                capture_output=True, text=True, timeout=60,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, dict):
                    return parsed
            err = (proc.stderr or "").strip().splitlines()[-1:] or ["yt-dlp failed"]
            errors.append(err[0][:220])
        except Exception as exc:
            errors.append(str(exc))
    detail = errors[0] if errors else "no transcript extractor available"
    low = detail.lower()
    if "sign in" in low or "not a bot" in low or "confirm you" in low:
        raise TranscriptError("YouTube blocked the transcript request. Try again later or paste the transcript as text.")
    raise TranscriptError("Could not read that YouTube video: " + detail[:220])


def _pick_track(info: Dict[str, Any]) -> Optional[Tuple[str, List[Dict[str, Any]], bool]]:
    """Prefer manual English captions, then auto English, then first available track."""
    for field, automatic in (("subtitles", False), ("automatic_captions", True)):
        tracks = info.get(field)
        if not isinstance(tracks, dict) or not tracks:
            continue
        keys = [str(k) for k in tracks.keys()]
        ordered: List[str] = []
        for want in ("en", "en-US", "en-GB"):
            for key in keys:
                if key.lower() == want.lower() and key not in ordered:
                    ordered.append(key)
        for key in sorted(keys):
            if key.lower().startswith("en") and key not in ordered:
                ordered.append(key)
        for key in keys:
            if key not in ordered:
                ordered.append(key)
        for key in ordered:
            track = tracks.get(key)
            if isinstance(track, list) and track:
                return key, [f for f in track if isinstance(f, dict)], automatic
    return None


def _pick_format(formats: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for ext in _TRACK_EXT_ORDER:
        for fmt in formats:
            if str(fmt.get("ext") or "").lower() == ext and (fmt.get("url") or fmt.get("data")):
                return fmt
    for fmt in formats:
        if fmt.get("url") or fmt.get("data"):
            return fmt
    return None


MAX_TIMED_TRANSCRIPT_CHARS = 180_000
MAX_TIMED_CUES = 20_000
_MAX_TIMED_RAW_CHARS = 8_000_000


def _parse_ts_seconds(token: Any) -> Optional[float]:
    s = str(token or "").strip().replace(",", ".")
    m = re.fullmatch(r"(?:(\d{1,4}):)?(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?", s)
    if not m:
        return None
    try:
        hours = int(m.group(1) or 0)
        minutes = int(m.group(2) or 0)
        seconds = int(m.group(3) or 0)
        frac = float("0." + (m.group(4) or "0"))
    except ValueError:
        return None
    if minutes > 59 and m.group(1) is not None:
        return None
    return float(hours * 3600 + minutes * 60 + seconds) + frac


def _format_mmss(seconds: Any) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError, OverflowError):
        total = 0
    return "%02d:%02d" % (total // 60, total % 60)


def _parse_vtt_cues(raw: str) -> List[Tuple[float, Optional[float], str]]:
    cues: List[Tuple[float, Optional[float], str]] = []
    lines = str(raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    n = len(lines)
    while i < n and len(cues) < MAX_TIMED_CUES:
        line = lines[i].strip()
        if "-->" not in line:
            i += 1
            continue
        left, right = line.split("-->", 1)
        start = _parse_ts_seconds(left.strip().split()[0] if left.strip() else "")
        right_bits = right.strip().split()
        end = _parse_ts_seconds(right_bits[0]) if right_bits else None
        i += 1
        text_lines: List[str] = []
        while i < n and lines[i].strip() != "":
            if "-->" in lines[i]:
                break
            text_lines.append(lines[i].strip())
            i += 1
        if start is None:
            continue
        piece = " ".join(text_lines)
        piece = _LONG_DASH_RE.sub("-", html.unescape(_TAG_RE.sub("", piece)))
        piece = re.sub(r"\s+", " ", piece).strip()
        if piece:
            cues.append((max(0.0, start), end, piece))
    return cues


def _parse_json3_cues(raw: str) -> List[Tuple[float, Optional[float], str]]:
    try:
        data = json.loads(raw)
    except Exception:
        return []
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        return []
    cues: List[Tuple[float, Optional[float], str]] = []
    for ev in events:
        if len(cues) >= MAX_TIMED_CUES:
            break
        if not isinstance(ev, dict):
            continue
        segs = ev.get("segs")
        if not isinstance(segs, list):
            continue
        start_ms = ev.get("tStartMs")
        if isinstance(start_ms, bool) or not isinstance(start_ms, (int, float)):
            continue
        dur_ms = ev.get("dDurationMs")
        piece = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict))
        piece = _LONG_DASH_RE.sub("-", html.unescape(piece))
        piece = re.sub(r"\s+", " ", piece).strip()
        if not piece:
            continue
        start = max(0.0, float(start_ms) / 1000.0)
        end = start + max(0.0, float(dur_ms) / 1000.0) if isinstance(dur_ms, (int, float)) and not isinstance(dur_ms, bool) else None
        cues.append((start, end, piece))
    return cues


def _parse_srv_cues(raw: str) -> List[Tuple[float, Optional[float], str]]:
    cues: List[Tuple[float, Optional[float], str]] = []
    for m in re.finditer(r"<text\b([^>]*)>(.*?)</text>", str(raw or ""), flags=re.I | re.S):
        if len(cues) >= MAX_TIMED_CUES:
            break
        attrs, body = m.group(1), m.group(2)
        sm = re.search(r'\bstart="([\d.]+)"', attrs)
        tm = re.search(r'\bt="([\d.]+)"', attrs)
        dm = re.search(r'\bdur="([\d.]+)"', attrs)
        start: Optional[float] = None
        end: Optional[float] = None
        if sm:
            try:
                start = max(0.0, float(sm.group(1)))
                if dm:
                    end = start + max(0.0, float(dm.group(1)))
            except (TypeError, ValueError):
                start = None
        elif tm:
            try:
                start = max(0.0, float(tm.group(1)) / 1000.0)
                if dm:
                    end = start + max(0.0, float(dm.group(1)) / 1000.0)
            except (TypeError, ValueError):
                start = None
        if start is None:
            continue
        piece = _LONG_DASH_RE.sub("-", html.unescape(_TAG_RE.sub("", body)))
        piece = re.sub(r"\s+", " ", piece).strip()
        if piece:
            cues.append((start, end, piece))
    return cues


def _parse_timed_cues(raw: str, url: str = "") -> List[Tuple[float, Optional[float], str]]:
    s = str(raw or "")[:_MAX_TIMED_RAW_CHARS].strip()
    if not s:
        return []
    if s.startswith("{") or "json3" in str(url):
        cues = _parse_json3_cues(s)
        if cues:
            return cues
    if s.upper().startswith("WEBVTT") or "-->" in s:
        cues = _parse_vtt_cues(s)
        if cues:
            return cues
    if "<text" in s.lower():
        cues = _parse_srv_cues(s)
        if cues:
            return cues
    plain = _parse_caption_body(s, url)
    return [(0.0, None, plain)] if plain.strip() else []


def _merge_timed_cues(cues: List[Tuple[float, Optional[float], str]], *,
                      max_span: float = 15.0, max_chars: int = 220,
                      max_gap: float = 2.0) -> List[Tuple[float, str]]:
    merged: List[List[Any]] = []
    for start, end, text in cues:
        piece = re.sub(r"\s+", " ", str(text or "")).strip()
        if not piece:
            continue
        if merged:
            pstart, pend, ptext = merged[-1]
            last_text = ptext.rsplit(" ", 1)[-1]
            if piece == ptext or (piece.startswith(ptext + " ") and len(piece) <= len(ptext) + 80):
                continue
            gap_ok = pend is None or (start - float(pend)) <= max_gap
            span_ok = (start - float(pstart)) <= max_span
            prev_short = (pend is None) or ((float(pend) - float(pstart)) <= 2.5)
            if gap_ok and span_ok and (prev_short or (start - float(pstart)) <= max_span / 2.0) and (len(ptext) + 1 + len(piece)) <= max_chars:
                merged[-1][2] = ptext + " " + piece
                if end is not None and (merged[-1][1] is None or end > merged[-1][1]):
                    merged[-1][1] = end
                continue
        merged.append([start, end, piece])
    return [(float(start), text) for start, _end, text in merged]


def _build_timed_text(cues: List[Tuple[float, Optional[float], str]]) -> Tuple[str, bool]:
    lines: List[str] = []
    used = 0
    truncated = False
    for start, text in _merge_timed_cues(cues):
        line = "[%s] %s" % (_format_mmss(start), text)
        if used + len(line) + 1 > MAX_TIMED_TRANSCRIPT_CHARS:
            truncated = True
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines), truncated


def fetch_timed_youtube_transcript(value: Any, lang: Optional[str] = None) -> Dict[str, Any]:
    """Fetch captions as timestamped ``[MM:SS] text`` lines for source import."""
    vid, canonical = parse_youtube_url(value)
    info = _load_info(canonical)
    title = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(info.get("title") or "YouTube lecture")).strip())[:240] or "YouTube lecture"
    author = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(info.get("uploader") or info.get("channel") or "")).strip())[:160]
    duration = info.get("duration")
    try:
        duration_sec = max(0, int(float(duration))) if duration is not None else 0
    except (TypeError, ValueError):
        duration_sec = 0
    picked = _pick_track(info)
    if not picked:
        raise TranscriptError("This video has no captions or transcript available. Try a lecture with captions, or paste the transcript instead.")
    track_lang, formats, automatic = picked
    fmt = _pick_format(formats)
    if not fmt:
        raise TranscriptError("This video has captions listed but no readable caption format.")
    if fmt.get("data"):
        raw = str(fmt.get("data") or "")
    else:
        url = str(fmt.get("url") or "").strip()
        if not url:
            raise TranscriptError("This video's caption track is unavailable.")
        try:
            res = requests.get(url, timeout=20, headers={"User-Agent": _UA})
        except Exception as exc:
            raise TranscriptError("Could not download that video's transcript: " + str(exc)[:160])
        if res.status_code != 200:
            raise TranscriptError("Could not download that video's transcript (HTTP %s)." % res.status_code)
        raw = res.text or ""
    cues = _parse_timed_cues(raw, str(fmt.get("url") or ""))
    text, truncated = _build_timed_text(cues)
    if len(text.strip()) < 20:
        raise TranscriptError("That video's caption track was empty or unreadable.")
    return {
        "video_id": vid,
        "url": canonical,
        "title": title,
        "author": author,
        "duration_sec": duration_sec,
        "language": track_lang or (lang or "en"),
        "automatic": bool(automatic),
        "text": text,
        "chars": len(text),
        "timed": True,
        "cues": len(cues),
        "truncated": bool(truncated),
        "format": str(fmt.get("ext") or ""),
    }


fetch_youtube_transcript_timed = fetch_timed_youtube_transcript


def fetch_youtube_transcript(value: Any, lang: Optional[str] = None) -> Dict[str, Any]:
    """Fetch metadata and caption text for one public YouTube video."""
    vid, canonical = parse_youtube_url(value)
    info = _load_info(canonical)
    title = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(info.get("title") or "YouTube lecture")).strip())[:240] or "YouTube lecture"
    author = _LONG_DASH_RE.sub("-", re.sub(r"\s+", " ", str(info.get("uploader") or info.get("channel") or "")).strip())[:160]
    duration = info.get("duration")
    try:
        duration_sec = max(0, int(float(duration))) if duration is not None else 0
    except (TypeError, ValueError):
        duration_sec = 0
    picked = _pick_track(info)
    if not picked:
        raise TranscriptError("This video has no captions or transcript available. Try a lecture with captions, or paste the transcript instead.")
    track_lang, formats, automatic = picked
    fmt = _pick_format(formats)
    if not fmt:
        raise TranscriptError("This video has captions listed but no readable caption format.")
    raw = ""
    if fmt.get("data"):
        raw = str(fmt.get("data") or "")
    else:
        url = str(fmt.get("url") or "").strip()
        if not url:
            raise TranscriptError("This video's caption track is unavailable.")
        try:
            res = requests.get(url, timeout=20, headers={"User-Agent": _UA})
        except Exception as exc:
            raise TranscriptError("Could not download that video's transcript: " + str(exc)[:160])
        if res.status_code != 200:
            raise TranscriptError("Could not download that video's transcript (HTTP %s)." % res.status_code)
        raw = res.text or ""
    text = _parse_caption_body(raw, url=str(fmt.get("url") or ""))
    if len(text.strip()) < 20:
        raise TranscriptError("That video's caption track was empty or unreadable.")
    return {
        "video_id": vid,
        "url": canonical,
        "title": title,
        "author": author,
        "duration_sec": duration_sec,
        "language": track_lang or (lang or "en"),
        "automatic": bool(automatic),
        "text": text,
        "chars": len(text),
    }
