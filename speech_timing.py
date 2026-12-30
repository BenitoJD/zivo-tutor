#!/usr/bin/env python3
"""Word timing aligned to on-device NeuTTS Mini 1 audio for the zivo.speech.v1 contract.

NeuTTS Mini 1 returns a WAV without timestamps in the batch helper. When local
TinyASR is available, we transcribe the synthesized WAV with word-level timestamps and
align those words back onto the original display tokens. The result is one
absolute media-time onset and end for every whitespace token the browser
renders, so the reveal follows the actual spoken audio rather than a linear
estimate. Plain prose is expected to align exactly; punctuation, markdown,
speakable math expansions and small ASR substitutions are mapped monotonically
with interpolation between matched anchors. Any failure returns None so TTS
never breaks and the browser falls back safely.
"""
from __future__ import annotations

import base64
import difflib
import io
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import local_asr

SCHEMA = "zivo.speech.v1"
VERSION = 1
SOURCE = "local_asr_align"
_TOKEN_RE = re.compile(r"\S+")
_MIN_DURATION = 0.25


def enabled() -> bool:
    return str(os.environ.get("ZIVO_SPEECH_TIMING", "1")).strip() != "0"


def normalize_token(text: Any) -> str:
    """Lowercase NFKC alphanumeric/mark stream used for alignment only."""
    raw = unicodedata.normalize("NFKC", str(text if text is not None else "")).lower()
    return "".join(ch for ch in raw if unicodedata.category(ch)[0] in ("L", "N", "M"))


def _wav_duration_from_bytes(raw: bytes) -> float:
    if not raw.startswith(b"RIFF") or raw[8:12] not in (b"WAVE", b"AVI "):
        return 0.0
    try:
        import soundfile as sf
        info = sf.info(io.BytesIO(raw))
        return float(info.duration or 0.0)
    except Exception:
        pass
    try:
        import wave
        with wave.open(io.BytesIO(raw), "rb") as wav:
            rate = wav.getframerate() or 0
            frames = wav.getnframes() or 0
            return float(frames / rate) if rate > 0 else 0.0
    except Exception:
        return 0.0


def _lang_hint(lang: Any) -> Optional[str]:
    raw = str(lang or "").strip().lower().replace("_", "-")
    if not raw:
        return None
    base = raw.split("-", 1)[0]
    if re.fullmatch(r"[a-z]{2,3}", base or ""):
        return base
    return None


def _clean_asr_words(raw_words: Any, duration: float) -> List[Dict[str, Any]]:
    if not isinstance(raw_words, list):
        return []
    out: List[Dict[str, Any]] = []
    last_start = 0.0
    for item in raw_words:
        if not isinstance(item, dict):
            continue
        text = item.get("word")
        if text is None:
            text = item.get("text")
        text = str(text if text is not None else "")
        norm = normalize_token(text)
        if not norm:
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        if start != start or end != end:  # NaN guard
            continue
        if duration > 0:
            start = max(0.0, min(duration, start))
            end = max(0.0, min(duration, end))
        if start + 0.004 < last_start:
            continue
        if end < start:
            end = start
        last_start = start
        out.append({"norm": norm, "start": start, "end": end})
    return out


def _token_spans(tokens: List[str]) -> Tuple[str, List[Tuple[int, int, int]]]:
    """Build a normalized character stream and (token index, first char, end char) rows."""
    chunks: List[str] = []
    spans: List[Tuple[int, int, int]] = []
    pos = 0
    for idx, tok in enumerate(tokens):
        norm = normalize_token(tok)
        start = pos
        if norm:
            chunks.append(norm)
            pos += len(norm)
        spans.append((idx, start, pos))
    return "".join(chunks), spans


def align_words(
    display_text: Any,
    asr_words: Any,
    duration: float,
    *,
    speed: float = 1.0,
    voice: Optional[str] = None,
    lang: Optional[str] = None,
    source: str = SOURCE,
) -> Optional[Dict[str, Any]]:
    """Map ASR word timestamps onto the exact whitespace tokens of display_text."""
    text = str(display_text if display_text is not None else "")
    tokens = _TOKEN_RE.findall(text)
    if not tokens:
        return None
    try:
        dur = float(duration or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    if dur != dur or dur < 0:
        dur = 0.0
    words_clean = _clean_asr_words(asr_words, dur)
    if not words_clean:
        return None

    d_stream, d_spans = _token_spans(tokens)
    a_stream_chars: List[str] = []
    a_stream_owner: List[int] = []
    for wi, word in enumerate(words_clean):
        norm = word["norm"]
        for offset, ch in enumerate(norm):
            a_stream_chars.append(ch)
            a_stream_owner.append((wi, offset, len(norm)))
    a_stream = "".join(a_stream_chars)

    matched_tokens = [0] * len(tokens)
    starts = [None] * len(tokens)
    ends = [None] * len(tokens)

    if d_stream and a_stream:
        matcher = difflib.SequenceMatcher(None, d_stream, a_stream, autojunk=False)
        for block in matcher.get_matching_blocks():
            i0, j0, size = block
            if size <= 0:
                continue
            # Map each display token touched by this block to its matched ASR time.
            for step in range(size):
                di = i0 + step
                aj = j0 + step
                token_idx = -1
                for tidx, first, end in d_spans:
                    if first <= di < end:
                        token_idx = tidx
                        break
                if token_idx < 0:
                    continue
                wi, char_off, norm_len = a_stream_owner[aj]
                word = words_clean[wi]
                span = max(0.0, word["end"] - word["start"])
                frac_start = char_off / max(1, norm_len)
                frac_end = min(1.0, (char_off + 1) / max(1, norm_len))
                t_start = word["start"] + span * frac_start
                t_end = word["start"] + span * frac_end
                if dur > 0:
                    t_start = max(0.0, min(dur, t_start))
                    t_end = max(0.0, min(dur, t_end))
                if starts[token_idx] is None or t_start < starts[token_idx]:
                    starts[token_idx] = t_start
                if ends[token_idx] is None or t_end > ends[token_idx]:
                    ends[token_idx] = t_end
                matched_tokens[token_idx] = 1

    if not any(matched_tokens):
        return None

    # Estimate an end for each matched token from the next matched token or average pace.
    matched_idxs = [i for i in range(len(tokens)) if starts[i] is not None]
    weights = [max(1, len(normalize_token(t) or t)) for t in tokens]
    total_weight = float(sum(weights)) or 1.0
    speech_span = max(0.1, (max((ends[i] or starts[i] or 0.0) for i in matched_idxs)) - min(starts[i] or 0.0 for i in matched_idxs))
    sec_per_weight = speech_span / total_weight

    # Interpolate unmatched tokens between matched anchors.
    i = 0
    n = len(tokens)
    while i < n:
        if matched_tokens[i]:
            if ends[i] is None:
                ends[i] = starts[i]
            i += 1
            continue
        j = i
        while j < n and not matched_tokens[j]:
            j += 1
        prev_end = 0.0
        if i > 0:
            prev_end = ends[i - 1] if ends[i - 1] is not None else (starts[i - 1] or 0.0)
        next_start = dur if dur > 0 else prev_end + sec_per_weight * (j - i)
        if j < n and starts[j] is not None:
            next_start = starts[j]
        gap_start = max(0.0, prev_end)
        gap_end = max(gap_start, next_start)
        run_weights = [weights[k] for k in range(i, j)]
        run_total = float(sum(run_weights)) or float(j - i) or 1.0
        cursor = gap_start
        can_spread = gap_end - gap_start >= 0.04 * (j - i)
        for k in range(i, j):
            if can_spread:
                step = (gap_end - gap_start) * (weights[k] / run_total)
                starts[k] = cursor
                cursor = min(gap_end, cursor + step)
                ends[k] = cursor if k == j - 1 else max(cursor, cursor + 0.001)
            else:
                starts[k] = gap_start
                ends[k] = gap_end
        if j < n:
            # Keep ends strictly before the next word's onset so the reveal never leads.
            limit = max(gap_start, next_start - 0.001)
            for k in range(i, j):
                if starts[k] is not None and starts[k] > limit:
                    starts[k] = limit
                if ends[k] is not None and ends[k] > limit:
                    ends[k] = limit
                if ends[k] is not None and ends[k] < (starts[k] or 0.0):
                    ends[k] = starts[k]
        i = j

    # Enforce monotonic starts and bounded durations.
    for k in range(n):
        if starts[k] is None:
            starts[k] = 0.0
        if ends[k] is None:
            ends[k] = starts[k] or 0.0
        if starts[k] < 0:
            starts[k] = 0.0
        if dur > 0 and starts[k] > dur:
            starts[k] = dur
        if k > 0 and starts[k] < starts[k - 1]:
            starts[k] = starts[k - 1]
        if ends[k] < starts[k]:
            ends[k] = starts[k]
        if k + 1 < n:
            next_s = starts[k + 1]
            if ends[k] > next_s:
                ends[k] = next_s
    # Final pass so rounding does not create a lead or inversion.
    out_words: List[Dict[str, Any]] = []
    for k, tok in enumerate(tokens):
        start = round(max(0.0, starts[k] or 0.0), 3)
        if k > 0 and start < out_words[k - 1]["start"]:
            start = out_words[k - 1]["start"]
        end = round(max(start, ends[k] or start), 3)
        if k + 1 < n:
            next_start = round(max(0.0, starts[k + 1] or 0.0), 3)
            if next_start < start:
                next_start = start
            if end > next_start:
                end = next_start
        pause_after = 0.0
        if k + 1 < n:
            next_start = round(max(0.0, starts[k + 1] or 0.0), 3)
            if next_start < start:
                next_start = start
            pause_after = round(max(0.0, next_start - end), 3)
        out_words.append({
            "i": k,
            "text": tok,
            "start": start,
            "end": end,
            "pause_after": pause_after,
        })

    segments = _build_segments(text, tokens, out_words)
    return {
        "version": VERSION,
        "schema": SCHEMA,
        "source": source or SOURCE,
        "voice": voice or "",
        "lang": str(lang or ""),
        "speed": round(float(speed or 1.0), 2),
        "duration": round(dur, 3) if dur > 0 else round(out_words[-1]["end"], 3),
        "words": out_words,
        "segments": segments,
    }


def _build_segments(text: str, tokens: List[str], words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        import tts_cache
        pieces = tts_cache.split_sentences(text)
    except Exception:
        pieces = [text]
    pieces = [p for p in pieces if str(p or "").strip()]
    if not pieces or sum(len(_TOKEN_RE.findall(p)) for p in pieces) != len(tokens):
        first = words[0]["start"] if words else 0.0
        last = words[-1]["end"] if words else first
        return [{
            "i": 0,
            "text": str(text).strip(),
            "start": first,
            "end": last,
            "first_word": 0,
            "word_count": len(words),
            "pause_after": 0.0,
        }]
    out: List[Dict[str, Any]] = []
    cursor = 0
    for idx, piece in enumerate(pieces):
        count = len(_TOKEN_RE.findall(piece))
        if count <= 0:
            continue
        first_w = cursor
        last_w = min(len(words) - 1, cursor + count - 1)
        start = words[first_w]["start"]
        end = words[last_w]["end"]
        pause_after = 0.0
        if last_w + 1 < len(words):
            pause_after = round(max(0.0, words[last_w + 1]["start"] - end), 3)
        out.append({
            "i": len(out),
            "text": piece.strip(),
            "start": start,
            "end": end,
            "first_word": first_w,
            "word_count": count,
            "pause_after": pause_after,
        })
        cursor += count
    if len(out) <= 1:
        return out
    return out


def build_timing(
    text: Any,
    audio_b64: Any,
    *,
    duration: Optional[float] = None,
    speed: float = 1.0,
    voice: Optional[str] = None,
    lang: Optional[str] = None,
    aligner: Any = None,
) -> Optional[Dict[str, Any]]:
    """Return zivo.speech.v1 timing for a synthesized WAV, or None on any failure."""
    if not enabled():
        return None
    if not str(text if text is not None else "").strip():
        return None
    if not isinstance(audio_b64, str) or len(audio_b64) < 32:
        return None
    try:
        raw = base64.b64decode(audio_b64, validate=False)
    except Exception:
        return None
    if not raw.startswith(b"RIFF"):
        return None
    wav_dur = _wav_duration_from_bytes(raw)
    if wav_dur and wav_dur < _MIN_DURATION:
        return None
    if not callable(aligner):
        if not local_asr.asr_available():
            return None
    try:
        if callable(aligner):
            out = aligner(raw, _lang_hint(lang))
        else:
            out = local_asr.transcribe_bytes(
                raw,
                filename="zivo_tts.wav",
                mime="audio/wav",
                language=_lang_hint(lang),
            )
    except Exception as exc:
        print("[tts-timing] alignment skipped: %s" % type(exc).__name__, flush=True)
        return None
    if not isinstance(out, dict):
        return None
    words = out.get("words") if isinstance(out.get("words"), list) else []
    if not words:
        return None
    use_duration = wav_dur if wav_dur > 0 else float(duration or out.get("duration") or 0.0)
    try:
        timing = align_words(
            text,
            words,
            use_duration,
            speed=speed,
            voice=voice,
            lang=lang,
        )
    except Exception as exc:
        print("[tts-timing] align failed: %s" % type(exc).__name__, flush=True)
        return None
    return timing
