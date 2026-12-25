#!/usr/bin/env python3
"""Workstream C feature routes: sentence TTS parts, voice review, recap cards,
language drills, reading coach v2 persistence and audio lessons.

Routes are attached through feature_routes.py hooks. Every helper is defensive:
feature code never imports tutor_app at module load time to avoid import cycles.
"""
from __future__ import annotations

import hashlib
import inspect
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import audio_lessons
import cloud_speech
import history_db
import language_drills
import reading_coach
import speech_packs
import tts_cache
import voice_review

PRIORITY = 50

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_DIGITS_RE = re.compile(r"^[0-9]{1,18}$")
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")


def _send(handler: Any, code: int, body: Any) -> None:
    try:
        handler._send(code, body)
    except TypeError:
        handler._send(code, body, 'application/json')


def _query(handler: Any) -> Dict[str, List[str]]:
    try:
        return parse_qs(urlparse(str(getattr(handler, 'path', '') or '')).query)
    except Exception:
        return {}


def _q1(q: Dict[str, List[str]], key: str, default: str = '') -> str:
    vals = q.get(key) or []
    return str(vals[0]).strip() if vals else default


def _strip_dashes(text: Any) -> str:
    s = str(text if text is not None else '')
    return _LONG_DASH_RE.sub('-', s)


def _clean_text(value: Any, limit: int = 400) -> str:
    s = _LONG_DASH_RE.sub('-', str(value if value is not None else ''))
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:limit].strip()


def _quota_gate(handler: Any, kind: str, amount: int = 1) -> bool:
    """Charge quota through the existing handler or tutor_app gate when available."""
    if handler is not None:
        gate = getattr(handler, '_quota_gate', None)
        if callable(gate):
            try:
                return bool(gate(kind, amount))
            except Exception:
                return False
    try:
        import tutor_app
        return bool(tutor_app._quota_gate_for(handler, kind, amount))
    except Exception:
        return False


def _voice_prefs() -> Tuple[Any, Any]:
    try:
        import tutor_app
        fn = getattr(tutor_app, '_profile_voice_prefs', None)
        if callable(fn):
            return fn()
    except Exception:
        pass
    return None, None


def _clean_speed(raw: Any) -> float:
    try:
        import tutor_app
        return float(tutor_app.clean_voice_speed(raw))
    except Exception:
        if raw is None or raw == '':
            return 1.0
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return 1.0
        return round(max(0.5, min(2.0, val)), 2)


def _transcribe_upload(audio_b64: str, mime: str, language: Optional[str] = None) -> Tuple[str, float, float]:
    import tutor_app
    fn = getattr(tutor_app, 'transcribe_upload', None)
    if not callable(fn):
        raise RuntimeError('Transcription is unavailable')
    accepts_lang = False
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        accepts_lang = ('language' in params) or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except Exception:
        accepts_lang = False
    if language and accepts_lang:
        res = fn(audio_b64, mime, language=language)
    else:
        res = fn(audio_b64, mime)
    if isinstance(res, (tuple, list)) and len(res) >= 3:
        return str(res[0] or ''), float(res[1] or 0.0), float(res[2] or 0.0)
    if isinstance(res, dict):
        return str(res.get('text') or ''), float(res.get('duration') or 0.0), float(res.get('secs') or 0.0)
    return str(res or ''), 0.0, 0.0


# ── Sentence TTS part endpoint ──────────────────────────────────────────────
def _resolve_tts_message(raw_mid: str) -> Tuple[Optional[int], Optional[Dict[str, Any]], str]:
    """Return (code, message, error). code None means success."""
    mid_s = raw_mid
    sid = ''
    if ':' in raw_mid:
        sid_part, _, mid_part = raw_mid.partition(':')
        if not _SID_RE.fullmatch(sid_part or ''):
            return 400, None, 'message_id session prefix is invalid'
        sid = sid_part
        mid_s = mid_part
    if not _DIGITS_RE.fullmatch(mid_s or ''):
        return 400, None, 'message_id must be an integer'
    mid = int(mid_s)
    if mid <= 0:
        return 400, None, 'message_id must be positive'
    try:
        msg = history_db.get_message_for_tts(mid)
    except Exception as exc:
        print('[voice] message lookup failed: %r' % (exc,), flush=True)
        return 503, None, 'History database unavailable'
    if not msg:
        return 404, None, 'assistant message not found'
    if sid and str(msg.get('session_id') or '') != sid:
        return 404, None, 'assistant message not found'
    return None, msg, ''


def _tts_segments_for_message(content: str, speed: float, voice: str, lang: str) -> Tuple[List[Dict[str, Any]], str]:
    effective_voice = cloud_speech.voice_for(voice, lang)
    full_key = tts_cache.cache_key(content, speed, voice=effective_voice)
    timing_hint = None
    try:
        cached_full = tts_cache.get_cached(full_key)
        if cached_full:
            timing_hint = cached_full.get('speech_timing')
    except Exception:
        timing_hint = None
    segments = tts_cache.build_segment_list(content, timing_hint)
    return segments, effective_voice


def _synthesize_tts(handler: Any, text: str, speed: float, voice: str, lang: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Single-flight quota-aware synthesis: cache hits and coalesced waits charge zero."""
    import tutor_app
    effective_voice = cloud_speech.voice_for(voice, lang)
    key = tts_cache.cache_key(text, speed, voice=effective_voice)
    with tts_cache.key_flight(key):
        cached = None
        try:
            cached = tts_cache.get_cached(key)
        except Exception:
            cached = None
        if cached is None:
            charge_text = text
            try:
                import speakable
                charge_text = speakable.to_spoken_text(text) or text
            except Exception:
                charge_text = text
            if not _quota_gate(handler, 'tts_chars', max(1, len(charge_text))):
                return None, True
        out = tutor_app.synthesize_cached(text, speed, voice=voice, lang=lang)
        return out, False


def _handle_tts_part(handler: Any, q: Dict[str, List[str]]) -> bool:
    raw_part = _q1(q, 'part')
    if raw_part == '':
        _send(handler, 400, {'ok': False, 'error': 'part must be a non-negative integer'})
        return True
    if not _DIGITS_RE.fullmatch(raw_part):
        # allow plain small integers only; reject negative and junk
        if re.fullmatch(r'-?[0-9]+', raw_part):
            _send(handler, 400, {'ok': False, 'error': 'part must be a non-negative integer'})
        else:
            _send(handler, 400, {'ok': False, 'error': 'part must be a non-negative integer'})
        return True
    part = int(raw_part)
    raw_mid = _q1(q, 'message_id') or _q1(q, 'id')
    if not raw_mid:
        _send(handler, 400, {'ok': False, 'error': 'message_id is required'})
        return True
    code, msg, err = _resolve_tts_message(raw_mid)
    if code:
        _send(handler, code, {'ok': False, 'error': err})
        return True
    content = str((msg or {}).get('content') or '').strip()
    if not content:
        _send(handler, 400, {'ok': False, 'error': 'message has no text to speak'})
        return True
    mid = int((msg or {}).get('id') or 0)
    speed = _clean_speed(_q1(q, 'speed') or None)
    lang_q = _q1(q, 'lang') or _q1(q, 'language') or None
    voice_q = _q1(q, 'voice') or None
    if lang_q is None or voice_q is None:
        p_lang, p_voice = _voice_prefs()
        lang_q = lang_q if lang_q is not None else p_lang
        voice_q = voice_q if voice_q is not None else p_voice
    cfg = speech_packs.resolve_voice(lang_q, voice_q)
    segments, _effective = _tts_segments_for_message(content, speed, cfg['voice'], cfg['lang'])
    part_count = len(segments)
    if part_count == 0:
        _send(handler, 400, {'ok': False, 'error': 'no text to speak'})
        return True
    if part >= part_count:
        _send(handler, 404, {'ok': False, 'error': 'part is out of range', 'part': part, 'part_count': part_count})
        return True
    seg = segments[part] if isinstance(segments[part], dict) else {}
    text = str(seg.get('text') or '').strip()
    if not text:
        _send(handler, 400, {'ok': False, 'error': 'no text to speak'})
        return True
    try:
        out, denied = _synthesize_tts(handler, text, speed, cfg['voice'], cfg['lang'])
    except Exception as exc:
        print('[voice] tts part synthesis failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'Voice synthesis unavailable: ' + str(exc)[:200]})
        return True
    if denied or out is None:
        return True
    try:
        adur = round(float(out.get('adur') or 0.0), 3)
        secs = round(float(out.get('secs') or 0.0), 3)
    except (TypeError, ValueError):
        adur = 0.0
        secs = 0.0
    voices_disp = []
    for s in segments:
        if isinstance(s, dict):
            voices_disp.append({'i': s.get('i'), 'text': s.get('text') or '', 'start': s.get('start'), 'end': s.get('end')})
    _send(handler, 200, {
        'ok': True, 'message_id': mid, 'part': part, 'part_count': part_count, 'text': text,
        'audio_b64': out.get('audio_b64'), 'secs': secs, 'adur': adur, 'audio_sec': adur, 'tts_sec': secs,
        'timing': out.get('timing'), 'key': out.get('key') or tts_cache.cache_key(text, speed, voice=cloud_speech.voice_for(cfg['voice'], cfg['lang'])),
        'cached': bool(out.get('cached')), 'speed': speed, 'voice': cfg['voice'], 'language': cfg['language'],
        'voice_fallback': bool(cfg.get('fallback')), 'note': cfg.get('note') or '', 'segments': voices_disp,
    })
    return True


# ── Reading coach v2 ────────────────────────────────────────────────────────
def _save_reading_attempt(passage_id: str, language: str, expected: str, transcript: str,
                          result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        with history_db._connect() as conn:
            row = conn.execute(
                'INSERT INTO reading_attempts (passage_id, language, expected_text, transcript, accuracy_percent, '
                'wpm, duration_sec, target_wpm, score) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) '
                'RETURNING id, created_at',
                (str(passage_id or '')[:120], str(language or 'en')[:12], str(expected or '')[:2000],
                 str(transcript or '')[:4000], float(result.get('accuracy_percent') or 0.0),
                 float(result.get('wpm') or 0.0), float(result.get('duration_sec') or 0.0),
                 int(result.get('target_wpm') or 150), history_db._jsonb(result)),
            ).fetchone()
    except Exception as exc:
        print('[reading] attempt save failed: %r' % (exc,), flush=True)
        return None
    if not row:
        return None
    created = row.get('created_at')
    return {'id': int(row['id']), 'created_at': created.isoformat() if hasattr(created, 'isoformat') else created}


def _public_reading_attempt(row: Dict[str, Any]) -> Dict[str, Any]:
    created = row.get('created_at')
    score = row.get('score')
    return {
        'id': int(row.get('id') or 0),
        'passage_id': row.get('passage_id') or '',
        'language': row.get('language') or 'en',
        'expected_text': row.get('expected_text') or '',
        'transcript': row.get('transcript') or '',
        'accuracy_percent': round(float(row.get('accuracy_percent') or 0.0), 1),
        'wpm': round(float(row.get('wpm') or 0.0), 1),
        'duration_sec': round(float(row.get('duration_sec') or 0.0), 2),
        'target_wpm': int(row.get('target_wpm') or 0),
        'score': score if isinstance(score, dict) else {},
        'created_at': created.isoformat() if hasattr(created, 'isoformat') else created,
    }


def _handle_reading_passages(handler: Any, q: Dict[str, List[str]]) -> bool:
    raw_lang = _q1(q, 'language') or _q1(q, 'lang')
    lang = speech_packs.normalize_language(raw_lang) if raw_lang else ''
    passages = reading_coach.passages_for_language(lang) if lang else [dict(p) for p in reading_coach.PASSAGES]
    body: Dict[str, Any] = {'ok': True, 'passages': passages}
    if lang:
        body['language'] = lang
    _send(handler, 200, body)
    return True


def _handle_reading_attempts(handler: Any, q: Dict[str, List[str]]) -> bool:
    raw_lang = _q1(q, 'language') or _q1(q, 'lang')
    lang = speech_packs.normalize_language(raw_lang) if raw_lang else ''
    try:
        limit = int(_q1(q, 'limit') or '20')
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, 100))
    try:
        with history_db._connect() as conn:
            if lang:
                rows = conn.execute(
                    'SELECT * FROM reading_attempts WHERE lower(language) = %s ORDER BY created_at DESC, id DESC LIMIT %s',
                    (lang, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    'SELECT * FROM reading_attempts ORDER BY created_at DESC, id DESC LIMIT %s', (limit,),
                ).fetchall()
            agg = conn.execute(
                'SELECT count(*) AS c, avg(accuracy_percent) AS acc, avg(wpm) AS wpm, max(wpm) AS best FROM reading_attempts' +
                (' WHERE lower(language) = %s' if lang else ''),
                ((lang,) if lang else ()),
            ).fetchone()
    except Exception as exc:
        print('[reading] attempts list failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    attempts = [_public_reading_attempt(r) for r in rows]
    trends = [{'id': a['id'], 'created_at': a['created_at'], 'accuracy_percent': a['accuracy_percent'],
               'wpm': a['wpm'], 'language': a['language'], 'passage_id': a['passage_id']}
              for a in reversed(attempts)]
    agg = agg or {}
    summary = {
        'count': int(agg.get('c') or 0),
        'avg_accuracy_percent': round(float(agg.get('acc') or 0.0), 1),
        'avg_wpm': round(float(agg.get('wpm') or 0.0), 1),
        'best_wpm': round(float(agg.get('best') or 0.0), 1),
        'latest_accuracy_percent': attempts[0]['accuracy_percent'] if attempts else 0.0,
        'latest_wpm': attempts[0]['wpm'] if attempts else 0.0,
    }
    _send(handler, 200, {'ok': True, 'attempts': attempts, 'trends': trends, 'summary': summary,
                         'language': lang or 'all'})
    return True


def _handle_reading_coach(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    if 'language' not in data and 'lang' not in data:
        return False
    expected = data.get('expected') if isinstance(data.get('expected'), str) else ''
    passage_id = str(data.get('passage_id') or '').strip()[:120]
    passage = next((p for p in reading_coach.PASSAGES if p.get('id') == passage_id), None) if passage_id else None
    if not expected.strip() and passage:
        expected = passage.get('text') or ''
    expected = str(expected or '').strip()
    if len(expected) < 3 or len(expected) > 2000:
        _send(handler, 400, {'ok': False, 'error': 'expected passage must be 3 to 2000 characters'})
        return True
    transcript = data.get('transcript') if isinstance(data.get('transcript'), str) else ''
    if len(transcript) > 20000:
        _send(handler, 400, {'ok': False, 'error': 'transcript is too long (max 20000 characters)'})
        return True
    import math
    duration = data.get('duration_sec')
    try:
        if isinstance(duration, bool) or duration is None or duration == '':
            duration = 0.0
        else:
            duration = float(duration)
            if not math.isfinite(duration) or duration < 0:
                raise ValueError('duration_sec must be a non-negative finite number')
        tgt_raw = data.get('target_wpm')
        if isinstance(tgt_raw, bool):
            raise ValueError('target_wpm must be a number from 60 to 260')
        try:
            target_wpm = int(tgt_raw if tgt_raw not in (None, '') else 150)
        except (TypeError, ValueError, OverflowError):
            raise ValueError('target_wpm must be a number from 60 to 260')
        if target_wpm < 60 or target_wpm > 260:
            raise ValueError('target_wpm must be from 60 to 260')
    except (ValueError, OverflowError) as exc:
        msg = str(exc) if isinstance(exc, ValueError) else 'duration_sec or target_wpm is out of range'
        _send(handler, 400, {'ok': False, 'error': msg[:220]})
        return True
    language = speech_packs.normalize_language(data.get('language') if data.get('language') is not None else data.get('lang'))
    if not passage_id and passage:
        passage_id = str(passage.get('id') or '')
    duration_f = float(duration or 0.0)
    if data.get('audio_b64'):
        b64 = data.get('audio_b64')
        if not isinstance(b64, str) or len(b64) > 12 * 1024 * 1024:
            _send(handler, 400, {'ok': False, 'error': 'audio_b64 is invalid or too large'})
            return True
        if not _quota_gate(handler, 'asr_calls', 1):
            return True
        try:
            tr, dur, _asr = _transcribe_upload(b64, str(data.get('mime') or 'audio/webm'), language=language)
            transcript = tr or ''
            if not duration or duration <= 0:
                duration = dur
            duration_f = float(duration or 0.0)
            if not math.isfinite(duration_f):
                raise ValueError('duration_sec must be finite')
        except ValueError as exc:
            _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
            return True
        except Exception as exc:
            print('[reading] transcription failed: %r' % (exc,), flush=True)
            _send(handler, 503, {'ok': False, 'error': 'Could not transcribe that recording: ' + str(exc)[:160]})
            return True
    if not transcript.strip():
        _send(handler, 400, {'ok': False, 'error': 'transcript or audio_b64 is required'})
        return True
    try:
        result = reading_coach.score_reading(expected, transcript, duration_f, target_wpm=target_wpm)
    except ValueError as exc:
        _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
        return True
    pi_coach = None
    if bool(data.get('explain')):
        try:
            import tutor_app
            available = bool(tutor_app.pi_reading_available())
        except Exception:
            available = False
        if available:
            if not _quota_gate(handler, 'chat_turns', 1):
                return True
            try:
                import tutor_app
                prompt = reading_coach.reading_prompt(expected, transcript, result)
                out = tutor_app.run_reading_coach(prompt, thinking=None)
                raw = _strip_dashes(str((out or {}).get('text') or '').strip())
                if raw:
                    pi_coach = raw[:400]
            except Exception as exc:
                print('[reading] Pi coach skipped: %r' % (exc,), flush=True)
    saved = _save_reading_attempt(passage_id, language, expected, transcript, result)
    body = {'ok': True, **result, 'transcript': transcript[:2000], 'pi_coach': pi_coach,
            'language': language, 'passage_id': passage_id or None}
    if saved:
        body['attempt_id'] = saved['id']
        body['attempt'] = {'id': saved['id'], 'created_at': saved['created_at']}
    _send(handler, 200, body)
    return True


# ── Spoken review ───────────────────────────────────────────────────────────
_GRADES = ('again', 'hard', 'good', 'easy')


def _review_item_public(item: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(item)
    # Ensure both front/term and back/meaning aliases exist for JS and tests.
    front = voice_review.front_text(item)
    back = voice_review.back_text(item)
    out['front'] = front
    out['term'] = front
    out['back'] = back
    out['meaning'] = back
    out['prompt'] = front
    out['answer_text'] = back
    return out


def _build_voice_review_queue(source: str, mode: str, limit: int, language: Optional[str]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    if source in ('flashcards', 'mixed'):
        res = history_db.review_queue(mode=mode, kind='flashcard', limit=limit)
        for it in (res.get('items') or [])[:limit]:
            if not isinstance(it, dict):
                continue
            front = str(it.get('prompt') or '').strip()
            back = str(it.get('answer_text') or '').strip()
            if not front:
                continue
            key = ('flashcard', front.casefold(), back.casefold())
            if key in seen:
                continue
            seen.add(key)
            items.append({
                'type': 'flashcard', 'kind': 'flashcard', 'id': int(it.get('id') or it.get('item_id') or 0),
                'item_id': int(it.get('item_id') or it.get('id') or 0), 'front': front, 'back': back,
                'term': front, 'meaning': back, 'prompt': front, 'answer_text': back,
                'topic': it.get('topic') or '', 'source_session_id': it.get('source_session_id') or '',
                'source_message_id': it.get('source_message_id'), 'block_index': it.get('block_index'),
                'card_index': it.get('card_index'), 'language': 'en',
            })
    if source in ('vocab', 'mixed'):
        due_only = mode != 'all'
        vres = history_db.list_vocabulary(limit=max(limit, 30), due_only=due_only,
                                          language=language or None)
        for entry in vres.get('entries') or []:
            if not isinstance(entry, dict):
                continue
            front = str(entry.get('term') or '').strip()
            back = str(entry.get('meaning') or '').strip()
            if not front:
                continue
            key = ('vocab', front.casefold(), back.casefold())
            if key in seen:
                continue
            seen.add(key)
            vid = int(entry.get('id') or 0)
            if vid <= 0:
                continue
            items.append({
                'type': 'vocab', 'kind': 'vocab', 'id': vid, 'item_id': vid, 'vocab_id': vid,
                'front': front, 'back': back, 'term': front, 'meaning': back,
                'prompt': front, 'answer_text': back, 'topic': 'Vocabulary',
                'language': entry.get('language') or 'en',
            })
    if source == 'mixed':
        # Interleave flashcards and vocabulary so mixed sessions alternate sources.
        fc = [i for i in items if i['type'] == 'flashcard']
        vc = [i for i in items if i['type'] == 'vocab']
        merged: List[Dict[str, Any]] = []
        while len(merged) < limit and (fc or vc):
            if fc:
                merged.append(fc.pop(0))
            if len(merged) >= limit:
                break
            if vc:
                merged.append(vc.pop(0))
        return merged
    return items[:limit]


def _handle_voice_review_start(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        _send(handler, 400, {'ok': False, 'error': 'voice review payload must be an object'})
        return True
    source = str(data.get('source') or 'flashcards').strip().lower()
    if source not in ('flashcards', 'vocab', 'mixed'):
        _send(handler, 400, {'ok': False, 'error': 'source must be flashcards, vocab or mixed'})
        return True
    mode = str(data.get('mode') or 'due').strip().lower()
    if mode not in ('due', 'all'):
        _send(handler, 400, {'ok': False, 'error': 'mode must be due or all'})
        return True
    try:
        limit = int(data.get('limit') if data.get('limit') not in (None, '') else 10)
    except (TypeError, ValueError):
        _send(handler, 400, {'ok': False, 'error': 'limit must be an integer from 1 to 20'})
        return True
    if isinstance(data.get('limit'), bool) or limit < 1:
        _send(handler, 400, {'ok': False, 'error': 'limit must be an integer from 1 to 20'})
        return True
    limit = min(limit, 20)
    raw_lang = data.get('language')
    language = speech_packs.normalize_language(raw_lang) if raw_lang not in (None, '') else ''
    try:
        items = _build_voice_review_queue(source, mode, limit, language or None)
    except Exception as exc:
        print('[voice_review] start queue failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    if not items:
        _send(handler, 200, {'ok': True, 'review_id': None, 'empty': True, 'source': source, 'mode': mode,
                             'language': language or 'en', 'phase': 'done', 'index': 0, 'count': 0, 'total': 0,
                             'item': None, 'say': 'No cards are due right now.'})
        return True
    review_id = uuid.uuid4().hex[:16]
    try:
        voice_review.create_session(review_id, items, source=source, mode=mode, language=language or '')
    except Exception as exc:
        print('[voice_review] session create failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'Could not start spoken review'})
        return True
    first = _review_item_public(items[0])
    _send(handler, 200, {'ok': True, 'review_id': review_id, 'source': source, 'mode': mode,
                         'language': language or 'en', 'phase': 'front', 'index': 0, 'count': len(items),
                         'total': len(items), 'item': first, 'say': first.get('front') or ''})
    return True


def _commit_voice_grade(item: Dict[str, Any], grade: str, elapsed_ms: int) -> Optional[Dict[str, Any]]:
    kind = str(item.get('type') or item.get('kind') or '')
    if kind == 'vocab' or item.get('vocab_id'):
        entry_id = item.get('vocab_id') or item.get('id')
        return history_db.grade_vocabulary(entry_id, grade, elapsed_ms=elapsed_ms)
    item_id = item.get('id') if item.get('id') is not None else item.get('item_id')
    return history_db.record_flashcard_grade(item_id=item_id, grade=grade, elapsed_ms=elapsed_ms)


def _handle_voice_review_answer(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        _send(handler, 400, {'ok': False, 'error': 'voice review answer must be an object'})
        return True
    review_id = str(data.get('review_id') or '').strip()
    if not review_id or len(review_id) > 80:
        _send(handler, 400, {'ok': False, 'error': 'review_id is required'})
        return True
    audio_b64 = data.get('audio_b64')
    transcript = data.get('transcript')
    if transcript is not None and not isinstance(transcript, str):
        _send(handler, 400, {'ok': False, 'error': 'transcript must be a string'})
        return True
    transcript = str(transcript or '')
    if len(transcript) > 4000:
        _send(handler, 400, {'ok': False, 'error': 'transcript is too long'})
        return True
    action_raw = data.get('action')
    if action_raw is not None and not isinstance(action_raw, str):
        _send(handler, 400, {'ok': False, 'error': 'action must be a string'})
        return True
    action = str(action_raw or '').strip().lower()
    grade_param = data.get('grade')
    if grade_param is not None and not isinstance(grade_param, str):
        _send(handler, 400, {'ok': False, 'error': 'grade must be a string'})
        return True
    grade_param = str(grade_param or '').strip().lower()
    confirm_flag = data.get('confirm') is True
    phase_param = str(data.get('phase') or '').strip().lower()
    if phase_param and phase_param not in ('front', 'back', 'confirm', 'grade'):
        _send(handler, 400, {'ok': False, 'error': 'phase must be front or back'})
        return True
    phase_req = 'back' if phase_param in ('confirm', 'grade') else phase_param
    elapsed_ms = 0
    try:
        elapsed_ms = max(0, int(data.get('elapsed_ms') or 0))
    except (TypeError, ValueError):
        elapsed_ms = 0
    # Peek the session for the language hint before audio transcription (never persist audio).
    peek = voice_review.get_session(review_id, touch=False)
    if peek is None:
        _send(handler, 404, {'ok': False, 'error': 'review session not found or expired'})
        return True
    if audio_b64:
        if not isinstance(audio_b64, str) or len(audio_b64) > 12 * 1024 * 1024:
            _send(handler, 400, {'ok': False, 'error': 'audio_b64 is invalid or too large'})
            return True
        if not _quota_gate(handler, 'asr_calls', 1):
            return True
        try:
            tr, _dur, _asr = _transcribe_upload(audio_b64, str(data.get('mime') or 'audio/webm'),
                                                language=speech_packs.normalize_language(peek.get('language') or 'en'))
        except Exception as exc:
            print('[voice_review] transcription failed: %r' % (exc,), flush=True)
            _send(handler, 503, {'ok': False, 'error': 'Could not transcribe that recording: ' + str(exc)[:160]})
            return True
        transcript = (tr or '').strip()
        if not transcript:
            _send(handler, 400, {'ok': False, 'error': 'Could not understand that recording. Try again.'})
            return True
        transcript = transcript[:1000]
    elif not transcript.strip() and not action and not grade_param and not (confirm_flag and peek.get('pending_grade')):
        _send(handler, 400, {'ok': False, 'error': 'action, transcript or confirm is required'})
        return True
    with voice_review.locked_session(review_id, touch=True) as sess:
        if sess is None:
            _send(handler, 404, {'ok': False, 'error': 'review session not found or expired'})
            return True
        if not sess.get('items'):
            _send(handler, 409, {'ok': False, 'error': 'review session is empty'})
            return True
        server_phase = str(sess.get('phase') or 'front')
        if server_phase not in ('front', 'back'):
            _send(handler, 409, {'ok': False, 'error': 'review session is already complete',
                                 'done': True, 'review_id': review_id})
            return True
        if phase_req and phase_req != server_phase:
            _send(handler, 409, {'ok': False, 'error': 'phase mismatch: session is at ' + server_phase,
                                 'phase': server_phase, 'index': sess.get('index') or 0})
            return True
        idx = int(sess.get('index') or 0)
        items = sess.get('items') or []
        if idx < 0 or idx >= len(items):
            _send(handler, 409, {'ok': False, 'error': 'review session is already complete', 'done': True})
            return True
        if str(idx) in (sess.get('committed') or {}):
            _send(handler, 409, {'ok': False, 'error': 'duplicate commit for this card'})
            return True
        item = items[idx]
        count = len(items)
        item_pub = _review_item_public(item)
        spoken_source = False
        parsed_confirm = False
        grade = ''
        intent = ''
        if action:
            if action not in ('show', 'repeat', 'stop', 'confirm') + _GRADES:
                _send(handler, 400, {'ok': False, 'error': 'unknown action'})
                return True
            intent = action
            if action in _GRADES:
                grade = action
        elif grade_param:
            if grade_param not in _GRADES:
                _send(handler, 400, {'ok': False, 'error': 'grade must be one of again, hard, good, easy'})
                return True
            intent = grade_param
            grade = grade_param
        elif transcript.strip():
            parsed = voice_review.parse_intent(transcript, server_phase)
            intent = str(parsed.get('intent') or 'unknown')
            grade = str(parsed.get('grade') or '')
            parsed_confirm = bool(parsed.get('confirm'))
            spoken_source = True
        elif confirm_flag and sess.get('pending_grade'):
            intent = 'confirm'
        elif confirm_flag and grade_param:
            intent = grade_param
            grade = grade_param
        else:
            _send(handler, 400, {'ok': False, 'error': 'action, transcript or confirm is required'})
            return True
        # ---- stop ----
        if intent == 'stop':
            voice_review.delete_session(review_id)
            _send(handler, 200, {'ok': True, 'intent': 'stop', 'stopped': True, 'review_id': review_id,
                                 'phase': 'done', 'done': True, 'index': idx, 'count': count, 'total': count})
            return True
        # ---- repeat ----
        if intent == 'repeat':
            say = item_pub.get('front') if server_phase == 'front' else item_pub.get('back')
            _send(handler, 200, {'ok': True, 'intent': 'repeat', 'replay': True, 'review_id': review_id,
                                 'phase': server_phase, 'index': idx, 'count': count, 'total': count,
                                 'item': item_pub, 'say': say or ''})
            return True
        # ---- show ----
        if intent == 'show':
            if server_phase != 'front':
                _send(handler, 409, {'ok': False, 'error': 'phase mismatch: answer already shown', 'phase': server_phase})
                return True
            sess['phase'] = 'back'
            sess['pending_grade'] = None
            back = item_pub.get('back') or ''
            _send(handler, 200, {'ok': True, 'intent': 'show', 'review_id': review_id, 'phase': 'back',
                                 'index': idx, 'count': count, 'total': count, 'item': item_pub,
                                 'answer': back, 'back': back, 'say': back})
            return True
        # ---- confirm ----
        if intent == 'confirm':
            if server_phase != 'back':
                _send(handler, 409, {'ok': False, 'error': 'phase mismatch: show the answer first', 'phase': server_phase})
                return True
            pending = str(sess.get('pending_grade') or '')
            chosen = pending or grade_param
            if not chosen:
                _send(handler, 400, {'ok': False, 'error': 'No grade is waiting for confirmation'})
                return True
            if chosen not in _GRADES:
                _send(handler, 400, {'ok': False, 'error': 'grade must be one of again, hard, good, easy'})
                return True
            grade = chosen
        elif intent in _GRADES:
            if server_phase != 'back':
                _send(handler, 409, {'ok': False, 'error': 'phase mismatch: show the answer first', 'phase': server_phase})
                return True
            # Spoken grades require confirmation; explicit taps or confirm:true commit now.
            spoken_only = spoken_source and not action and not grade_param
            if spoken_only and not confirm_flag and not parsed_confirm:
                sess['pending_grade'] = grade
                _send(handler, 200, {'ok': True, 'recognized': True, 'intent': grade, 'grade': grade,
                                     'needs_confirmation': True, 'pending_grade': grade, 'review_id': review_id,
                                     'phase': 'back', 'index': idx, 'count': count, 'total': count,
                                     'item': item_pub,
                                     'say': 'Say confirm to save ' + grade + ', or choose another rating.'})
                return True
        else:
            # Unknown or empty spoken intent keeps state and asks again.
            prompt = ('Say show, repeat, or stop.' if server_phase == 'front'
                      else 'Say again, hard, good, easy, repeat, stop, or confirm.')
            _send(handler, 200, {'ok': True, 'recognized': False, 'intent': 'unknown', 'review_id': review_id,
                                 'phase': server_phase, 'index': idx, 'count': count, 'total': count,
                                 'item': item_pub, 'needs_confirmation': False, 'say': prompt})
            return True
        if grade not in _GRADES:
            _send(handler, 400, {'ok': False, 'error': 'grade must be one of again, hard, good, easy'})
            return True
        # ---- commit ----
        try:
            result = _commit_voice_grade(item, grade, elapsed_ms)
        except ValueError as exc:
            _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
            return True
        except Exception as exc:
            print('[voice_review] grade failed: %r' % (exc,), flush=True)
            _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
            return True
        if result is None:
            _send(handler, 404, {'ok': False, 'error': 'review card not found'})
            return True
        sess.setdefault('committed', {})[str(idx)] = {'grade': grade, 'item_id': item_pub.get('id'),
                                                      'kind': item_pub.get('type') or item_pub.get('kind')}
        sess['last_commit'] = {'index': idx, 'grade': grade, 'item_id': item_pub.get('id')}
        sess['pending_grade'] = None
        next_idx = idx + 1
        done = next_idx >= count
        sess['index'] = next_idx
        sess['phase'] = 'done' if done else 'front'
        next_item = None if done else _review_item_public(items[next_idx])
        _send(handler, 200, {
            'ok': True, 'recognized': True, 'intent': grade, 'grade': grade, 'committed': True,
            'is_correct': result.get('is_correct'), 'result': result, 'review_id': review_id,
            'phase': sess['phase'], 'index': next_idx, 'count': count, 'total': count, 'done': done,
            'item': next_item, 'graded_item': item_pub,
            'say': 'Review complete.' if done else (next_item.get('front') if next_item else ''),
        })
        return True


# ── Recap cards and recap Listen text ───────────────────────────────────────
def _recap_row(conn: Any, rid: int) -> Optional[Dict[str, Any]]:
    return conn.execute('SELECT * FROM session_recaps WHERE id = %s', (rid,)).fetchone()


def _handle_recap_cards(handler: Any, rid_s: str) -> bool:
    if not _DIGITS_RE.fullmatch(rid_s or ''):
        _send(handler, 400, {'ok': False, 'error': 'invalid recap id'})
        return True
    rid = int(rid_s)
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                row = conn.execute('SELECT * FROM session_recaps WHERE id = %s FOR UPDATE', (rid,)).fetchone()
                if not row:
                    _send(handler, 404, {'ok': False, 'error': 'recap not found'})
                    return True
                structured = row.get('structured') if isinstance(row.get('structured'), dict) else {}
                cards = structured.get('cards') if isinstance(structured.get('cards'), list) else []
                sess_id = row.get('session_id')
                valid_sid = None
                if sess_id:
                    hit = conn.execute('SELECT 1 FROM chat_sessions WHERE id = %s', (str(sess_id),)).fetchone()
                    valid_sid = str(sess_id) if hit else None
                added = 0
                skipped = 0
                added_items: List[Dict[str, Any]] = []
                seen_keys = set()
                for card in cards[:30]:
                    if not isinstance(card, dict):
                        continue
                    front = _clean_text(card.get('front'), 200)
                    back = _clean_text(card.get('back'), 400)
                    if not front or not back:
                        continue
                    digest = hashlib.sha1((front + '|' + back).encode('utf-8')).hexdigest()[:16]
                    item_key = 'rc:%d:%s' % (rid, digest)
                    if item_key in seen_keys:
                        skipped += 1
                        continue
                    seen_keys.add(item_key)
                    ins = conn.execute(
                        "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, answer_text) "
                        "VALUES (%s, 'flashcard', %s, %s, %s, %s) ON CONFLICT (item_key) DO NOTHING RETURNING id",
                        (item_key, valid_sid, _clean_text('Recap: ' + str(row.get('title') or 'Session recap'), 80),
                         front, back),
                    ).fetchone()
                    if ins:
                        added += 1
                        added_items.append({'id': int(ins['id']), 'item_key': item_key, 'front': front,
                                            'back': back, 'kind': 'flashcard', 'topic': 'Session recap'})
                    else:
                        skipped += 1
    except Exception as exc:
        print('[voice] recap cards failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    _send(handler, 200, {'ok': True, 'recap_id': rid, 'added': added, 'skipped': skipped, 'items': added_items})
    return True


def _handle_recap_audio_text(handler: Any, rid_s: str) -> bool:
    if not _DIGITS_RE.fullmatch(rid_s or ''):
        _send(handler, 400, {'ok': False, 'error': 'invalid recap id'})
        return True
    rid = int(rid_s)
    try:
        with history_db._connect() as conn:
            row = _recap_row(conn, rid)
    except Exception as exc:
        print('[voice] recap lookup failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    if not row:
        _send(handler, 404, {'ok': False, 'error': 'recap not found'})
        return True
    st = row.get('structured') if isinstance(row.get('structured'), dict) else {}
    title = _clean_text(row.get('title') or 'Session recap', 160)
    bits: List[str] = []
    summary = _clean_text(st.get('summary'), 600)
    if summary:
        bits.append(summary)
    for label, key in (('Decisions', 'decisions'), ('Loose ends', 'loose_ends')):
        vals = st.get(key) if isinstance(st.get(key), list) else []
        vals = [_clean_text(v, 280) for v in vals if str(v or '').strip()]
        if vals:
            bits.append(label + ': ' + '. '.join(vals) + '.')
    cards = st.get('cards') if isinstance(st.get('cards'), list) else []
    card_bits = []
    for c in cards[:8]:
        if isinstance(c, dict):
            front = _clean_text(c.get('front'), 120)
            back = _clean_text(c.get('back'), 220)
            if front and back:
                card_bits.append(front + ': ' + back)
    if card_bits:
        bits.append('Cards: ' + '. '.join(card_bits) + '.')
    notes = st.get('notes') if isinstance(st.get('notes'), list) else []
    notes = [_clean_text(n, 280) for n in notes if str(n or '').strip()]
    if notes:
        bits.append('Notes: ' + '. '.join(notes[:10]) + '.')
    transcript = _clean_text(row.get('transcript'), 4000)
    text = ' '.join(bits).strip() or transcript or title
    _send(handler, 200, {
        'ok': True, 'id': rid, 'title': title, 'text': text[:6000], 'transcript': transcript,
        'summary': summary, 'decisions': st.get('decisions') or [], 'loose_ends': st.get('loose_ends') or [],
        'cards': cards, 'notes': notes,
    })
    return True


def _handle_recap_delete(handler: Any, rid_s: str) -> bool:
    if not _DIGITS_RE.fullmatch(rid_s or ''):
        _send(handler, 400, {'ok': False, 'error': 'invalid recap id'})
        return True
    rid = int(rid_s)
    try:
        with history_db._connect() as conn:
            with conn.transaction():
                row = conn.execute('DELETE FROM session_recaps WHERE id = %s RETURNING id', (rid,)).fetchone()
                if row:
                    conn.execute('DELETE FROM review_items WHERE item_key LIKE %s', ('rc:%d:%%' % rid,))
    except Exception as exc:
        print('[voice] recap delete failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    if not row:
        _send(handler, 404, {'ok': False, 'error': 'recap not found'})
        return True
    _send(handler, 200, {'ok': True, 'id': rid, 'deleted': True})
    return True


# ── Language drills ─────────────────────────────────────────────────────────
def _handle_language_drill_start(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        _send(handler, 400, {'ok': False, 'error': 'drill payload must be an object'})
        return True
    language = speech_packs.normalize_language(data.get('language'))
    level = language_drills.normalize_level(data.get('level'))
    scenario = language_drills.normalize_scenario(data.get('scenario'), language)
    opening = language_drills.opening_line(language, level, scenario)
    _send(handler, 200, {
        'ok': True, 'drill_id': uuid.uuid4().hex[:16], 'language': language, 'level': level,
        'scenario': scenario, 'opening': opening.get('opening') or '', 'reply': opening.get('opening') or '',
        'say': opening.get('opening') or '', 'gloss': opening.get('gloss') or '',
    })
    return True


def _handle_language_drill_answer(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        _send(handler, 400, {'ok': False, 'error': 'drill answer must be an object'})
        return True
    language = speech_packs.normalize_language(data.get('language'))
    level = language_drills.normalize_level(data.get('level'))
    scenario = language_drills.normalize_scenario(data.get('scenario'), language)
    learner_text = data.get('learner_text') if isinstance(data.get('learner_text'), str) else ''
    if data.get('audio_b64'):
        b64 = data.get('audio_b64')
        if not isinstance(b64, str) or len(b64) > 12 * 1024 * 1024:
            _send(handler, 400, {'ok': False, 'error': 'audio_b64 is invalid or too large'})
            return True
        if not _quota_gate(handler, 'asr_calls', 1):
            return True
        try:
            tr, _dur, _asr = _transcribe_upload(b64, str(data.get('mime') or 'audio/webm'), language=language)
            learner_text = tr or ''
        except Exception as exc:
            print('[drill] transcription failed: %r' % (exc,), flush=True)
            _send(handler, 503, {'ok': False, 'error': 'Could not transcribe that recording: ' + str(exc)[:160]})
            return True
    if not str(learner_text or '').strip():
        _send(handler, 400, {'ok': False, 'error': 'learner_text or audio_b64 is required'})
        return True
    try:
        built = language_drills.build_drill_reply(language, level, scenario, learner_text)
    except ValueError as exc:
        _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
        return True
    try:
        saved = language_drills.save_attempt(language, level, scenario, learner_text,
                                             built.get('reply'), built.get('correction'), built.get('gloss'))
    except Exception as exc:
        print('[drill] save failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    _send(handler, 200, {
        'ok': True, 'drill_id': data.get('drill_id') or uuid.uuid4().hex[:16],
        'attempt_id': saved.get('id'), 'language': built.get('language') or language,
        'level': built.get('level') or level, 'scenario': built.get('scenario') or scenario,
        'learner_text': _clean_text(learner_text, 1000), 'reply': built.get('reply') or '',
        'correction': built.get('correction') or {}, 'gloss': built.get('gloss') or '', 'attempt': saved,
    })
    return True


def _handle_language_drill_attempts(handler: Any, q: Dict[str, List[str]]) -> bool:
    raw_lang = _q1(q, 'language')
    try:
        limit = int(_q1(q, 'limit') or '20')
    except (TypeError, ValueError):
        limit = 20
    try:
        attempts = language_drills.list_attempts(language=raw_lang or None, limit=limit)
    except Exception as exc:
        print('[drill] attempts failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    _send(handler, 200, {'ok': True, 'attempts': attempts,
                         'language': speech_packs.normalize_language(raw_lang) if raw_lang else 'all'})
    return True


# ── Audio lessons ───────────────────────────────────────────────────────────
def _load_lesson_source(data: Dict[str, Any]) -> Dict[str, str]:
    """Return {source_kind, source_ref, source_label, text} or raise ValueError/PermissionError-like errors."""
    kind = str(data.get('source_kind') or 'text').strip().lower()
    if kind == 'note':
        kind = 'notes'
    if kind not in ('notes', 'document', 'recap', 'text'):
        raise ValueError('source_kind must be notes, document, recap or text')
    ref = str(data.get('source_ref') or data.get('note_id') or data.get('document_id') or data.get('recap_id') or '').strip()[:120]
    label = _clean_text(data.get('source_label') or data.get('title_hint') or '', 200)
    text_in = data.get('text') if isinstance(data.get('text'), str) else ''
    text_in = text_in.strip()
    text = ''
    if kind == 'text':
        text = text_in
        if not text:
            raise ValueError('text is required')
    elif kind == 'notes':
        if not ref and not text_in:
            raise ValueError('source_ref or text is required for notes')
        if ref:
            if not _DIGITS_RE.fullmatch(ref):
                raise ValueError('invalid notes id')
            note = history_db.get_note(int(ref))
            if not note:
                raise LookupError('notes sheet not found')
            import notes_studio
            label = label or _clean_text(note.get('title') or '', 200)
            text = text_in or notes_studio.plain_text(note)
        else:
            text = text_in
            label = label or 'Notes sheet'
    elif kind == 'document':
        if not ref:
            raise ValueError('source_ref is required for document')
        doc = history_db.get_document(ref, include_text=True)
        if not doc:
            raise LookupError('document not found')
        label = label or _clean_text(doc.get('filename') or '', 200)
        text = text_in or str(doc.get('text') or '')
    elif kind == 'recap':
        if not ref:
            raise ValueError('source_ref is required for recap')
        if not _DIGITS_RE.fullmatch(ref):
            raise ValueError('invalid recap id')
        with history_db._connect() as conn:
            row = _recap_row(conn, int(ref))
        if not row:
            raise LookupError('recap not found')
        st = row.get('structured') if isinstance(row.get('structured'), dict) else {}
        label = label or _clean_text(row.get('title') or '', 200) or 'Session recap'
        if text_in:
            text = text_in
        else:
            parts = []
            if st.get('summary'):
                parts.append(str(st.get('summary')))
            for key in ('decisions', 'loose_ends', 'notes'):
                vals = st.get(key) if isinstance(st.get(key), list) else []
                parts.extend(str(v) for v in vals if str(v or '').strip())
            cards = st.get('cards') if isinstance(st.get('cards'), list) else []
            for c in cards:
                if isinstance(c, dict) and c.get('front'):
                    parts.append(str(c.get('front')) + '. ' + str(c.get('back') or ''))
            text = ' '.join(parts).strip() or str(row.get('transcript') or '')
    text = _LONG_DASH_RE.sub(' ', str(text or ''))
    if len(text.strip()) < 12:
        raise ValueError('source text is too short to build an audio lesson')
    return {'source_kind': kind, 'source_ref': ref, 'source_label': label, 'text': text[:30000]}


def _resolve_lesson_voices(data: Dict[str, Any], language: str) -> Tuple[str, str]:
    default_a, default_b = audio_lessons.default_voices(language)
    raw = data.get('voices')
    a = b = None
    if isinstance(raw, dict):
        a = speech_packs.canonical_voice(raw.get('host') or raw.get('voice_a') or raw.get('a'))
        b = speech_packs.canonical_voice(raw.get('guest') or raw.get('voice_b') or raw.get('b'))
    elif isinstance(raw, (list, tuple)):
        if len(raw) >= 1:
            a = speech_packs.canonical_voice(raw[0])
        if len(raw) >= 2:
            b = speech_packs.canonical_voice(raw[1])
    if not a:
        a = speech_packs.canonical_voice(data.get('voice_a')) or default_a
    if not b:
        b = speech_packs.canonical_voice(data.get('voice_b')) or default_b
    return str(a), str(b)


def _handle_audio_lessons_create(handler: Any, data: Any) -> bool:
    if not isinstance(data, dict):
        _send(handler, 400, {'ok': False, 'error': 'audio lesson payload must be an object'})
        return True
    try:
        src = _load_lesson_source(data)
    except LookupError as exc:
        _send(handler, 404, {'ok': False, 'error': str(exc)[:220]})
        return True
    except ValueError as exc:
        _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
        return True
    except Exception as exc:
        print('[audio_lessons] source load failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    language = speech_packs.normalize_language(data.get('language'))
    voice_a, voice_b = _resolve_lesson_voices(data, language)
    try:
        script = audio_lessons.build_lesson_script(src['text'], title_hint=src['source_label'], language=language)
    except ValueError as exc:
        _send(handler, 400, {'ok': False, 'error': str(exc)[:220]})
        return True
    total_chars = sum(len(t.get('text') or '') for ch in script.get('chapters') or [] for t in ch.get('turns') or [])
    usage_available = getattr(history_db, 'usage_available', None)
    if callable(usage_available):
        try:
            pre = usage_available('tts_chars', int(total_chars))
            if pre is False or (isinstance(pre, dict) and pre.get('ok') is False):
                err = pre.get('error') if isinstance(pre, dict) else None
                _send(handler, 429, {'ok': False, 'error': err or 'Daily tts chars limit reached',
                                     'quota': {'kind': 'tts_chars', 'limit': total_chars}})
                return True
        except Exception:
            pass
    transcript = audio_lessons.build_transcript(script)
    try:
        lesson = audio_lessons.create_lesson(
            title=script.get('title') or 'Audio lesson', subtitle=script.get('subtitle') or '',
            source_kind=src['source_kind'], source_ref=src['source_ref'], source_label=src['source_label'],
            language=language, script=script, transcript=transcript, voice_a=voice_a, voice_b=voice_b,
        )
    except Exception as exc:
        print('[audio_lessons] create failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    try:
        audio_lessons.start_background_synthesis(lesson['id'])
    except Exception as exc:
        print('[audio_lessons] worker start failed: %r' % (exc,), flush=True)
        try:
            row = audio_lessons._update_row(int(lesson['id']), status='failed',
                                            error='Could not start audio synthesis: ' + str(exc)[:200])
            if row:
                lesson = row
        except Exception:
            pass
    status_code = 202 if lesson.get('status') == 'generating' else 200
    _send(handler, status_code, {'ok': True, 'lesson': lesson, 'status': lesson.get('status') or 'generating'})
    return True


def _handle_audio_lessons_list(handler: Any, q: Dict[str, List[str]]) -> bool:
    raw_limit = _q1(q, 'limit') or '20'
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError):
        limit = 20
    try:
        lessons = audio_lessons.list_lessons(limit)
    except Exception as exc:
        print('[audio_lessons] list failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    _send(handler, 200, {'ok': True, 'lessons': lessons})
    return True


def _handle_audio_lessons_get(handler: Any, lid_s: str) -> bool:
    try:
        lesson = audio_lessons.get_lesson(lid_s)
    except Exception as exc:
        print('[audio_lessons] get failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    if not lesson:
        _send(handler, 404, {'ok': False, 'error': 'audio lesson not found'})
        return True
    _send(handler, 200, {'ok': True, 'lesson': lesson})
    return True


def _handle_audio_lessons_retry(handler: Any, lid_s: str) -> bool:
    if not _DIGITS_RE.fullmatch(lid_s or ''):
        _send(handler, 400, {'ok': False, 'error': 'invalid audio lesson id'})
        return True
    try:
        lesson = audio_lessons.reset_for_retry(int(lid_s))
    except Exception as exc:
        print('[audio_lessons] retry failed: %r' % (exc,), flush=True)
        _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
        return True
    if not lesson:
        _send(handler, 404, {'ok': False, 'error': 'audio lesson not found'})
        return True
    try:
        audio_lessons.start_background_synthesis(lesson['id'])
    except Exception as exc:
        print('[audio_lessons] retry worker failed: %r' % (exc,), flush=True)
    _send(handler, 202, {'ok': True, 'lesson': lesson, 'status': 'generating'})
    return True


# ── Hook entry points ───────────────────────────────────────────────────────
def handle_get(handler: Any, path: str) -> bool:
    q = _query(handler)
    if path == '/api/tts':
        if 'part' not in q:
            return False
        return _handle_tts_part(handler, q)
    if path == '/api/reading/passages':
        if 'language' not in q and 'lang' not in q:
            return False
        return _handle_reading_passages(handler, q)
    if path == '/api/reading/attempts':
        return _handle_reading_attempts(handler, q)
    if path == '/api/language/drill/attempts':
        return _handle_language_drill_attempts(handler, q)
    if path == '/api/audio_lessons':
        return _handle_audio_lessons_list(handler, q)
    m = re.fullmatch(r'/api/audio_lessons/([0-9]{1,18})', path)
    if m:
        return _handle_audio_lessons_get(handler, m.group(1))
    m = re.fullmatch(r'/api/recap/([0-9]{1,18})/audio', path)
    if m:
        return _handle_recap_audio_text(handler, m.group(1))
    if path == '/api/voice/language_capabilities':
        _send(handler, 200, {'ok': True, **speech_packs.capabilities()})
        return True
    return False


def handle_post_json(handler: Any, path: str, data: Any) -> bool:
    if path == '/api/reading/coach':
        return _handle_reading_coach(handler, data)
    if path == '/api/voice_review/start':
        return _handle_voice_review_start(handler, data)
    if path == '/api/voice_review/answer':
        return _handle_voice_review_answer(handler, data)
    if path == '/api/language/drill/start':
        return _handle_language_drill_start(handler, data)
    if path == '/api/language/drill/answer':
        return _handle_language_drill_answer(handler, data)
    if path == '/api/audio_lessons':
        return _handle_audio_lessons_create(handler, data)
    m = re.fullmatch(r'/api/recap/([0-9]{1,18})/cards', path)
    if m:
        return _handle_recap_cards(handler, m.group(1))
    m = re.fullmatch(r'/api/audio_lessons/([0-9]{1,18})/retry', path)
    if m:
        return _handle_audio_lessons_retry(handler, m.group(1))
    return False


def handle_delete(handler: Any, path: str) -> bool:
    m = re.fullmatch(r'/api/audio_lessons/([0-9]{1,18})', path)
    if m:
        lid = int(m.group(1))
        try:
            deleted = audio_lessons.delete_lesson(lid)
        except Exception as exc:
            print('[audio_lessons] delete failed: %r' % (exc,), flush=True)
            _send(handler, 503, {'ok': False, 'error': 'History database unavailable: ' + str(exc)[:220]})
            return True
        if not deleted:
            _send(handler, 404, {'ok': False, 'error': 'audio lesson not found'})
            return True
        _send(handler, 200, {'ok': True, 'id': lid, 'deleted': True})
        return True
    m = re.fullmatch(r'/api/recaps/([0-9]{1,18})', path)
    if m:
        return _handle_recap_delete(handler, m.group(1))
    return False
