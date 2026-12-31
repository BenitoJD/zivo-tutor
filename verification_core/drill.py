#!/usr/bin/env python3
"""Curated Code Sense drill deck, session builder and learner progress.

Pure data and deterministic rules; no code is executed here.
"""
from __future__ import annotations

import copy
import json
import math
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from verification_core.grading import card_fingerprint

DECK_PATH = Path(__file__).resolve().parent.parent / 'qa_fixtures' / 'code_drill_deck.json'
_DECK_CACHE: Dict[str, Any] = {'mtime': -1.0, 'size': -1, 'raw': None}

LANGUAGES = ('Python', 'JavaScript', 'SQL')
DIFFICULTIES = ('intro', 'core', 'stretch')
QUESTION_TYPES = ('verdict', 'root_cause', 'failing_input', 'minimal_fix', 'bug_or_nit')
QUESTION_LABELS = {
    'verdict': 'Review verdict',
    'root_cause': 'Root cause',
    'failing_input': 'Failing input',
    'minimal_fix': 'Smallest safe fix',
    'bug_or_nit': 'Bug or nit',
}
BUG_FAMILIES = (
    'boundary', 'null_type', 'control_logic', 'data_state', 'runtime_env',
    'numeric_text', 'api_contract', 'security',
)
ALL_FAMILIES = BUG_FAMILIES + ('none', 'review_only', 'legacy_unknown')
OPTION_IDS = ('A', 'B', 'C', 'D')
MAX_OPTION_CARDS = 160
MAX_REPORTED = 120
_LEAK_RE = re.compile(r'\b(find|spot)\s+the\s+(bug|error)\b|\bbuggy\s+line\b', re.I)
_FP_RE = re.compile(r'^[0-9a-f]{24}$')
_LONG_DASHES = (chr(0x2014), chr(0x2013), chr(0x2015), chr(0x2012))


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _clean(value: Any, limit: int = 200) -> str:
    s = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(value if value is not None else ''))
    s = re.sub(r'\s+', ' ', s).strip()
    for dash in _LONG_DASHES:
        s = s.replace(dash, '-')
    return s[:limit]


def _int_in(value: Any, lo: int, hi: int, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _raw_deck() -> Dict[str, Any]:
    try:
        stat = DECK_PATH.stat()
    except OSError:
        return {'schema': 'zivo.code_drill', 'cards': []}
    if _DECK_CACHE.get('mtime') == stat.st_mtime and _DECK_CACHE.get('size') == stat.st_size and _DECK_CACHE.get('raw') is not None:
        return copy.deepcopy(_DECK_CACHE['raw'])
    try:
        raw = json.loads(DECK_PATH.read_text(encoding='utf-8'))
    except Exception:
        raw = {'schema': 'zivo.code_drill', 'cards': []}
    if not isinstance(raw, dict) or not isinstance(raw.get('cards'), list):
        raw = {'schema': 'zivo.code_drill', 'cards': []}
    _DECK_CACHE.update({'mtime': stat.st_mtime, 'size': stat.st_size, 'raw': raw})
    return copy.deepcopy(raw)


def _normalize_raw_card(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    language = str(item.get('language') or '').strip()
    difficulty = str(item.get('difficulty') or '').strip().lower()
    qtype = str(item.get('question_type') or '').strip().lower()
    verdict = str(item.get('verdict') or '').strip().lower()
    family = str(item.get('bug_family') or '').strip().lower()
    if language not in LANGUAGES or difficulty not in DIFFICULTIES or qtype not in QUESTION_TYPES:
        return None
    if verdict not in ('sound', 'buggy') or family not in ALL_FAMILIES:
        return None
    code = str(item.get('code') or '').replace('\r\n', '\n').replace('\r', '\n').strip('\n')
    if not code.strip():
        return None
    options: List[Dict[str, Any]] = []
    for opt in item.get('options') if isinstance(item.get('options'), list) else []:
        if not isinstance(opt, dict):
            continue
        oid = str(opt.get('id') or '').strip().upper()
        text = _clean(opt.get('text'), 260)
        why = _clean(opt.get('why'), 320)
        if oid not in OPTION_IDS or not text or not why:
            continue
        entry: Dict[str, Any] = {'id': oid, 'text': text, 'why': why}
        if opt.get('mono') is True:
            entry['mono'] = True
        options.append(entry)
    return {
        'id': str(item.get('id') or '').strip(),
        'language': language, 'difficulty': difficulty, 'question_type': qtype,
        'verdict': verdict, 'bug_family': family,
        'title': _clean(item.get('title'), 90),
        'prompt': _clean(item.get('prompt'), 360),
        'question': _clean(item.get('question'), 300),
        'code': code, 'options': options,
        'answer': str(item.get('answer') or '').strip().upper(),
        'explanation': _clean(item.get('explanation'), 700),
        'key_points': [_clean(x, 160) for x in (item.get('key_points') or []) if _clean(x, 160)][:4],
        'hint': _clean(item.get('hint'), 220),
        'checks': [
            {'input': _clean(c.get('input'), 200), 'expected': _clean(c.get('expected'), 200)}
            for c in (item.get('checks') or [])[:4] if isinstance(c, dict) and _clean(c.get('input')) and _clean(c.get('expected'))
        ],
        'fix': str(item.get('fix') or '').strip('\n'),
    }


def _to_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    lines = raw['code'].split('\n')
    card: Dict[str, Any] = {
        'domain': 'code',
        'task': 'drill',
        'question_type': raw['question_type'],
        'difficulty': raw['difficulty'],
        'title': raw['title'],
        'prompt': raw['prompt'],
        'question': raw['question'],
        'code': raw['code'],
        'source_context': {'language': raw['language'], 'format': 'options'},
        'units': [{'id': i + 1, 'text': ln} for i, ln in enumerate(lines)],
        'options': copy.deepcopy(raw['options']),
        'answer': raw['answer'],
        'verdict': 'sound' if raw['verdict'] == 'sound' else 'flawed',
        'explanation': raw['explanation'],
        'key_points': list(raw['key_points']),
        'hint': raw['hint'],
        'defect_family': raw['bug_family'],
        'repair_canonical': raw['fix'] or '',
        'checks': copy.deepcopy(raw['checks']),
        'check_meta': {
            'source': 'curated', 'method': 'curated', 'agreed': True,
            'confidence': 'high', 'verifier': 'curated', 'format': 'options',
            'question_type': raw['question_type'],
        },
    }
    card['fp'] = card_fingerprint(card)
    return card


def load_cards() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw_item in _raw_deck().get('cards') or []:
        raw = _normalize_raw_card(raw_item)
        if raw is None or not raw['id']:
            continue
        out.append(_to_card(raw))
    return out


def list_cards(*, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
    cards = load_cards()
    diff = str(difficulty or '').strip().lower()
    verd = str(verdict or '').strip().lower()
    if verd in ('buggy', 'flawed'):
        verd = 'flawed'
    elif verd:
        verd = 'sound'
    out = []
    for card in cards:
        if diff and card.get('difficulty') != diff:
            continue
        if verd and card.get('verdict') != verd:
            continue
        out.append(card)
    return out


def validate_deck() -> List[str]:
    """Pure offline validation of the curated option deck (no execution)."""
    errors: List[str] = []
    try:
        raw_text = DECK_PATH.read_text(encoding='utf-8')
        payload = json.loads(raw_text)
    except Exception as exc:
        return ['deck unreadable: %r' % (exc,)]
    for dash in _LONG_DASHES:
        if dash in raw_text:
            errors.append('deck contains a forbidden long dash')
            break
    items = payload.get('cards') if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return errors + ['deck has no cards list']
    ids = set()
    fps = set()
    seen_verdicts: Dict[str, int] = {}
    seen_langs: Dict[str, int] = {}
    seen_levels: Dict[str, int] = {}
    seen_types: Dict[str, int] = {}
    seen_positions: Dict[str, int] = {}
    for idx, item in enumerate(items):
        tag = 'card %d' % (idx + 1)
        if not isinstance(item, dict):
            errors.append(tag + ': not an object')
            continue
        cid = str(item.get('id') or '').strip()
        if not cid:
            errors.append(tag + ': missing id')
        elif cid in ids:
            errors.append(tag + ': duplicate id')
        ids.add(cid)
        raw = _normalize_raw_card(item)
        if raw is None:
            errors.append(tag + ': invalid core fields')
            continue
        if raw['language'] not in LANGUAGES:
            errors.append(tag + ': unsupported language')
        if len(raw['code'].split('\n')) > 20 or len(raw['code']) > 1600:
            errors.append(tag + ': code is too long')
        if len(raw['title']) < 3 or len(raw['prompt']) < 12 or len(raw['question']) < 8:
            errors.append(tag + ': missing title, prompt or question')
        for field in ('title', 'prompt', 'question'):
            if _LEAK_RE.search(raw[field]):
                errors.append(tag + ': non-neutral wording in ' + field)
        if raw['verdict'] == 'sound':
            if raw['bug_family'] != 'none':
                errors.append(tag + ': sound card must use bug_family none')
            if raw['fix']:
                errors.append(tag + ': sound card must not include a fix')
        else:
            if raw['bug_family'] not in BUG_FAMILIES:
                errors.append(tag + ': buggy card needs a concrete bug_family')
            if not raw['fix']:
                errors.append(tag + ': buggy card needs a reference fix')
            if len(raw['fix']) > 1200:
                errors.append(tag + ': reference fix is too long')
        if raw['question_type'] in ('root_cause', 'failing_input') and raw['verdict'] != 'buggy':
            errors.append(tag + ': root_cause and failing_input cards must be buggy')
        if len(raw['explanation']) < 20:
            errors.append(tag + ': explanation is too short')
        if not (2 <= len(raw['key_points']) <= 4):
            errors.append(tag + ': needs 2 to 4 key points')
        if not (1 <= len(raw['checks']) <= 4):
            errors.append(tag + ': needs 1 to 4 witness checks')
        opts = raw['options']
        if len(opts) != 4 or {o['id'] for o in opts} != set(OPTION_IDS):
            errors.append(tag + ': needs exactly four options A to D')
            continue
        texts = [o['text'].casefold() for o in opts]
        if len(set(texts)) != 4:
            errors.append(tag + ': option texts must be distinct')
        for bad in ('all of the above', 'none of the above'):
            if any(bad in t for t in texts):
                errors.append(tag + ': forbidden option wording')
        if raw['answer'] not in OPTION_IDS:
            errors.append(tag + ': invalid answer id')
            continue
        if any(len(o['text']) > 240 or len(o['why']) < 12 for o in opts):
            errors.append(tag + ': option text or rationale is out of bounds')
        correct = next(o for o in opts if o['id'] == raw['answer'])
        wrongs = [o for o in opts if o['id'] != raw['answer']]
        avg_wrong = sum(len(o['text']) for o in wrongs) / max(1, len(wrongs))
        if len(correct['text']) > 1.45 * max(1, avg_wrong):
            errors.append(tag + ': correct option is much longer than the distractors')
        seen_verdicts[raw['verdict']] = seen_verdicts.get(raw['verdict'], 0) + 1
        seen_langs[raw['language']] = seen_langs.get(raw['language'], 0) + 1
        seen_levels[raw['difficulty']] = seen_levels.get(raw['difficulty'], 0) + 1
        seen_types[raw['question_type']] = seen_types.get(raw['question_type'], 0) + 1
        seen_positions[raw['answer']] = seen_positions.get(raw['answer'], 0) + 1
        card = _to_card(raw)
        if card['fp'] in fps:
            errors.append(tag + ': duplicate fingerprint')
        fps.add(card['fp'])
    total = len(items)
    if total < 24:
        errors.append('deck too small: %d cards' % total)
    if total:
        sound_share = seen_verdicts.get('sound', 0) / total
        if sound_share < 0.35 or sound_share > 0.5:
            errors.append('sound share must be 35-50 percent, got %.1f%%' % (sound_share * 100.0))
    for lang in LANGUAGES:
        if seen_langs.get(lang, 0) < 6:
            errors.append('deck needs at least 6 %s cards' % lang)
    for level in DIFFICULTIES:
        if seen_levels.get(level, 0) < 4:
            errors.append('deck needs at least 4 %s cards' % level)
    for qtype in QUESTION_TYPES:
        if seen_types.get(qtype, 0) < 3:
            errors.append('deck needs at least 3 %s cards' % qtype)
    for pos in OPTION_IDS:
        if seen_positions.get(pos, 0) < 6:
            errors.append('answer positions are unbalanced for %s' % pos)
    return errors


# ---------------------------------------------------------------------------
# Progress: bounded per-card outcomes, no raw code or free text
# ---------------------------------------------------------------------------
def empty_progress() -> Dict[str, Any]:
    return {'items': {}, 'reported': [], 'states': {}, 'updated_at': ''}


def _clean_attempt_state(raw: Any) -> Optional[Dict[str, Any]]:
    """Server-owned option attempt state; never returned by public_progress."""
    if not isinstance(raw, dict):
        return None
    status = str(raw.get('status') or '').strip().lower()
    if status not in ('wrong', 'solved', 'revealed'):
        return None
    choices: List[str] = []
    for item in raw.get('option_choices') if isinstance(raw.get('option_choices'), list) else []:
        oid = str(item or '').strip().upper()
        if oid in OPTION_IDS:
            choices.append(oid)
    choices = choices[-8:]
    last = str(raw.get('option_choice') or '').strip().upper()
    if last not in OPTION_IDS:
        last = choices[-1] if choices else ''
    confidence = str(raw.get('confidence') or '').strip().lower()
    if confidence not in ('sure', 'unsure', 'guess'):
        confidence = ''
    reason = _clean(raw.get('reason'), 24).lower()
    if status == 'solved':
        stage, reason = 'done', 'exact'
    elif status == 'revealed':
        stage, reason = 'done', 'revealed'
    else:
        stage, reason = 'judge', 'wrong_option'
    return {
        'status': status,
        'stage': stage,
        'attempts': _int_in(raw.get('attempts'), 0, 99),
        'option_choices': choices,
        'option_choice': last,
        'option_correct': status == 'solved',
        'first_try': bool(raw.get('first_try')) and status == 'solved',
        'reason': reason,
        'confidence': confidence,
        'reported': raw.get('reported') is True,
    }


def _iso_clean(value: Any) -> str:
    s = _clean(value, 32)
    if re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$', s):
        return s
    return ''


def normalize_progress(raw: Any) -> Dict[str, Any]:
    d = raw if isinstance(raw, dict) else {}
    items_in = d.get('items') if isinstance(d.get('items'), dict) else {}
    items: Dict[str, Dict[str, Any]] = {}
    for fp, entry in list(items_in.items()):
        key = str(fp or '').strip()
        if not _FP_RE.match(key) or not isinstance(entry, dict):
            continue
        language = _clean(entry.get('language'), 16)
        difficulty = _clean(entry.get('difficulty'), 12).lower()
        qtype = _clean(entry.get('question_type'), 20).lower()
        family = _clean(entry.get('family'), 24).lower()
        verdict = 'sound' if entry.get('verdict') == 'sound' else ('flawed' if entry.get('verdict') == 'flawed' else '')
        confidence = _clean(entry.get('confidence'), 12).lower()
        if confidence not in ('sure', 'unsure', 'guess'):
            confidence = ''
        items[key] = {
            'language': language if language in LANGUAGES else '',
            'difficulty': difficulty if difficulty in DIFFICULTIES else '',
            'question_type': qtype if qtype in QUESTION_TYPES else '',
            'family': family if family in ALL_FAMILIES else 'none',
            'verdict': verdict,
            'first_try': entry.get('first_try') is True,
            'solved': entry.get('solved') is True,
            'revealed': entry.get('revealed') is True,
            'false_alarm': entry.get('false_alarm') is True,
            'attempts': _int_in(entry.get('attempts'), 0, 99),
            'confidence': confidence,
            'last_at': _iso_clean(entry.get('last_at')),
        }
    if len(items) > MAX_OPTION_CARDS:
        newest = sorted(items.items(), key=lambda kv: (kv[1]['last_at'], kv[0]), reverse=True)[:MAX_OPTION_CARDS]
        items = dict(newest)
    reported: List[str] = []
    for fp in d.get('reported') if isinstance(d.get('reported'), list) else []:
        key = str(fp or '').strip()
        if _FP_RE.match(key) and key not in reported:
            reported.append(key)
        if len(reported) >= MAX_REPORTED:
            break
    ordered = {fp: items[fp] for fp in sorted(items)}
    raw_states = d.get('states') if isinstance(d.get('states'), dict) else {}
    states: Dict[str, Dict[str, Any]] = {}
    for fp in sorted(items):
        clean = _clean_attempt_state(raw_states.get(fp))
        if clean is not None:
            states[fp] = clean
    return {
        'items': ordered,
        'reported': reported,
        'states': states,
        'updated_at': _iso_clean(d.get('updated_at')),
    }


def public_progress(raw: Any) -> Dict[str, Any]:
    """Client-visible summary. Pending attempts and server attempt states stay hidden.

    Only solved or revealed cards contribute to counts, families and calibration,
    so an unsolved wrong attempt cannot leak whether the card was sound or buggy
    through aggregate counters. Internal ``states`` never leave the server.
    """
    prog = normalize_progress(raw)
    families: Dict[str, Dict[str, int]] = {}
    confidence: Dict[str, Dict[str, int]] = {c: {'seen': 0, 'first_try': 0} for c in ('sure', 'unsure', 'guess')}
    counts = {'checked': 0, 'solved': 0, 'first_try': 0, 'revealed': 0, 'false_alarms': 0}
    public_items: Dict[str, Dict[str, Any]] = {}
    for fp, item in prog['items'].items():
        if not (item['solved'] or item['revealed']):
            continue
        public_items[fp] = copy.deepcopy(item)
        counts['checked'] += 1
        if item['solved']:
            counts['solved'] += 1
        if item['revealed']:
            counts['revealed'] += 1
        if item['first_try']:
            counts['first_try'] += 1
        if item['false_alarm']:
            counts['false_alarms'] += 1
        fam = item['family'] or 'none'
        row = families.setdefault(fam, {'seen': 0, 'first_try': 0, 'missed': 0, 'false_alarms': 0})
        row['seen'] += 1
        if item['first_try']:
            row['first_try'] += 1
        else:
            row['missed'] += 1
        if item['false_alarm']:
            row['false_alarms'] += 1
        conf = item['confidence']
        if conf:
            confidence[conf]['seen'] += 1
            if item['first_try']:
                confidence[conf]['first_try'] += 1
    return {
        'items': public_items,
        'reported': list(prog['reported']),
        'families': families,
        'confidence': confidence,
        'counts': counts,
        'updated_at': prog['updated_at'],
    }


def record_attempt(raw_progress: Any, card: Dict[str, Any], state: Dict[str, Any], *,
                   action: str = 'check', confidence: str = '', at: Optional[str] = None) -> Dict[str, Any]:
    """Merge one server-graded attempt into bounded learner progress."""
    prog = normalize_progress(raw_progress)
    fp = str(card.get('fp') or '').strip()
    if not _FP_RE.match(fp):
        return prog
    stamp = _iso_clean(at) or _now_iso()
    if action == 'report':
        if fp not in prog['reported']:
            prog['reported'].append(fp)
            prog['reported'] = prog['reported'][-MAX_REPORTED:]
        old_state = prog['states'].get(fp)
        if isinstance(old_state, dict):
            reported_state = dict(old_state)
            reported_state['reported'] = True
            clean = _clean_attempt_state(reported_state)
            if clean is not None:
                prog['states'][fp] = clean
        prog['updated_at'] = stamp
        return normalize_progress(prog)
    status = str(state.get('status') or '')
    solved = status == 'solved'
    revealed = status == 'revealed'
    first_try = bool(state.get('first_try')) if solved else False
    attempts = _int_in(state.get('attempts'), 0, 99)
    conf = _clean(confidence or state.get('confidence') or '', 12).lower()
    if conf not in ('sure', 'unsure', 'guess'):
        conf = ''
    false_alarm = status == 'wrong' and str(card.get('verdict') or '') == 'sound'
    old = prog['items'].get(fp)
    old_state = prog['states'].get(fp)
    next_state = dict(state)
    if isinstance(old_state, dict) and old_state.get('reported') is True:
        next_state['reported'] = True
    clean_state = _clean_attempt_state(next_state)
    if clean_state is not None:
        prog['states'][fp] = clean_state
    ctx = card.get('source_context') if isinstance(card.get('source_context'), dict) else {}
    item = {
        'language': str(ctx.get('language') or '') if str(ctx.get('language') or '') in LANGUAGES else '',
        'difficulty': str(card.get('difficulty') or '') if str(card.get('difficulty') or '') in DIFFICULTIES else '',
        'question_type': str(card.get('question_type') or '') if str(card.get('question_type') or '') in QUESTION_TYPES else '',
        'family': str(card.get('defect_family') or 'none') if str(card.get('defect_family') or 'none') in ALL_FAMILIES else 'none',
        'verdict': str(card.get('verdict') or '') if str(card.get('verdict') or '') in ('sound', 'flawed') else '',
        'first_try': first_try,
        'solved': solved,
        'revealed': revealed,
        'false_alarm': false_alarm,
        'attempts': attempts,
        'confidence': conf,
        'last_at': stamp,
    }
    if old:
        item['first_try'] = bool(old.get('first_try'))
        item['solved'] = bool(old.get('solved')) or solved
        item['revealed'] = bool(old.get('revealed')) or revealed
        item['false_alarm'] = bool(old.get('false_alarm')) or false_alarm
        item['attempts'] = max(int(old.get('attempts') or 0), attempts)
        item['confidence'] = old.get('confidence') or conf
    prog['items'][fp] = item
    if len(prog['items']) > MAX_OPTION_CARDS:
        newest = sorted(prog['items'].items(), key=lambda kv: (kv[1]['last_at'], kv[0]), reverse=True)[:MAX_OPTION_CARDS]
        prog['items'] = dict(newest)
    prog['updated_at'] = stamp
    return normalize_progress(prog)


# ---------------------------------------------------------------------------
# Session builder
# ---------------------------------------------------------------------------
def canonical_language_filter(raw: Any) -> str:
    s = str(raw or '').strip().lower()
    if not s or s == 'mix':
        return ''
    return {'python': 'Python', 'py': 'Python', 'javascript': 'JavaScript', 'js': 'JavaScript',
            'sql': 'SQL', 'sqlite': 'SQL'}.get(s, '')


def sound_bounds(count: int) -> Tuple[int, int]:
    n = max(1, int(count))
    if n <= 1:
        return 0, 1
    lo = int(math.ceil(n * 0.35))
    hi = int(math.floor(n * 0.5))
    if lo > hi:
        lo = hi
    return lo, hi


def _family_stats(items: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for item in items.values():
        fam = str(item.get('family') or 'none')
        row = out.setdefault(fam, {'seen': 0, 'first_try': 0, 'missed': 0})
        row['seen'] += 1
        if item.get('first_try'):
            row['first_try'] += 1
        else:
            row['missed'] += 1
    return out


def _card_priority(card: Dict[str, Any], prog: Dict[str, Any], level: str, fams: Dict[str, Dict[str, int]]) -> float:
    items = prog['items']
    fp = card['fp']
    item = items.get(fp)
    score = 0.0
    if item is None:
        score += 2.0
    else:
        score += 0.9 if not item.get('first_try') else -0.3
    fam = str(card.get('defect_family') or 'none')
    stats = fams.get(fam)
    if stats and stats['seen'] and fam not in ('none', 'review_only'):
        miss_rate = stats['missed'] / float(stats['seen'])
        score += 1.6 * miss_rate
        if stats['seen'] >= 2 and miss_rate >= 0.5:
            score += 0.4
    if level:
        score += 0.5 if card.get('difficulty') == level else 0.0
    return score


def _order_selection(selected: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Order by verdict so no verdict repeats three times in a row when feasible."""
    groups: Dict[str, List[Dict[str, Any]]] = {'sound': [], 'flawed': []}
    for card in selected:
        groups.setdefault(str(card.get('verdict') or 'flawed'), []).append(card)
    for key in groups:
        groups[key].sort(key=lambda c: (-float(c.get('_priority') or 0.0), c['fp']))
    counts = {k: len(v) for k, v in groups.items()}
    total = sum(counts.values())
    seq: List[str] = []
    kinds = [k for k in ('flawed', 'sound') if counts.get(k)]

    def place(rem: Dict[str, int], prev: List[str]) -> bool:
        if len(prev) == total:
            return True
        options = [k for k in kinds if rem.get(k, 0) > 0]
        options.sort(key=lambda k: (-rem[k], 0 if not prev or prev[-1] != k else 1, k))
        for k in options:
            if len(prev) >= 2 and prev[-1] == k and prev[-2] == k:
                continue
            rem[k] -= 1
            prev.append(k)
            if place(rem, prev):
                return True
            prev.pop()
            rem[k] += 1
        return False

    if not place(dict(counts), seq):
        seq = []
        rem = dict(counts)
        while len(seq) < total:
            avail = [k for k in kinds if rem.get(k, 0) > 0]
            avail.sort(key=lambda k: (-rem[k], k))
            k = avail[0]
            rem[k] -= 1
            seq.append(k)
    cursors = {k: 0 for k in groups}
    ordered: List[Dict[str, Any]] = []
    for kind in seq:
        bucket = groups[kind]
        i = cursors.get(kind, 0)
        ordered.append(bucket[i])
        cursors[kind] = i + 1
    return ordered


def _gumbel(rng: random.Random) -> float:
    u = max(1e-9, min(1.0 - 1e-9, rng.random()))
    return -math.log(-math.log(u))


def build_session(cards: List[Dict[str, Any]], progress: Any = None, *, count: int = 5,
                  language: str = '', level: str = '', seed: Optional[int] = None) -> List[Dict[str, Any]]:
    """Pick an ordered drill session from curated option cards.

    Guarantees (when the filtered pool allows): requested count, 35-50 percent
    sound cards, no verdict three times in a row, at least one minimal-fix card
    and at least one non-verdict card, max two cards of one question type, and
    no reported cards. Progress weights unseen and previously missed families.
    """
    n = _int_in(count, 1, 10, 5)
    lang_raw = str(language or '').strip()
    lang = canonical_language_filter(lang_raw)
    if lang_raw and lang_raw.lower() != 'mix' and not lang:
        return []
    lvl = str(level or '').strip().lower()
    if lvl not in DIFFICULTIES:
        lvl = ''
    prog = normalize_progress(progress)
    reported = set(prog['reported'])
    pool = []
    for card in cards:
        if not isinstance(card, dict) or not card.get('options'):
            continue
        if card.get('fp') in reported:
            continue
        ctx = card.get('source_context') if isinstance(card.get('source_context'), dict) else {}
        if lang and ctx.get('language') != lang:
            continue
        if lvl and card.get('difficulty') != lvl:
            continue
        pool.append(copy.deepcopy(card))
    if not pool:
        return []
    n = min(n, len(pool))
    fams = _family_stats(prog['items'])
    rng = random.Random(time.time_ns() if seed is None else int(seed))
    for card in pool:
        card['_priority'] = _card_priority(card, prog, lvl, fams)
    sound_pool = [c for c in pool if c.get('verdict') == 'sound']
    buggy_pool = [c for c in pool if c.get('verdict') != 'sound']
    lo, hi = sound_bounds(n)
    desired = max(lo, min(hi, int(round(n * 0.4))))
    feasible_lo = max(0, n - len(buggy_pool))
    feasible_hi = min(n, len(sound_pool))
    if feasible_lo <= feasible_hi:
        s_target = max(feasible_lo, min(feasible_hi, desired))
    else:
        s_target = min(n, len(sound_pool))
    b_target = n - s_target
    if b_target > len(buggy_pool):
        b_target = len(buggy_pool)
        s_target = min(len(sound_pool), n - b_target)
    has_fix = any(c.get('question_type') == 'minimal_fix' for c in pool)
    has_non_verdict = any(c.get('question_type') != 'verdict' for c in pool)
    required_preds = []
    if has_fix:
        required_preds.append(lambda c: c.get('question_type') == 'minimal_fix')
    if has_non_verdict:
        required_preds.append(lambda c: c.get('question_type') != 'verdict')
    type_cap = 2 if n >= 4 else n

    def sample(rng_local: random.Random) -> List[Dict[str, Any]]:
        def top(group: List[Dict[str, Any]], k: int) -> List[Dict[str, Any]]:
            ranked = sorted(group, key=lambda c: -(float(c['_priority']) + 0.85 * _gumbel(rng_local)))
            return ranked[:k]
        return top(sound_pool, s_target) + top(buggy_pool, b_target)

    def fits(selected: List[Dict[str, Any]], cap: int, required: List[Any]) -> bool:
        if len(selected) != n:
            return False
        counts: Dict[str, int] = {}
        for c in selected:
            t = str(c.get('question_type') or '')
            counts[t] = counts.get(t, 0) + 1
        if cap < n and any(v > cap for v in counts.values()):
            return False
        for pred in required:
            if not any(pred(c) for c in selected):
                return False
        return True

    def selection_score(selected: List[Dict[str, Any]]) -> float:
        total = sum(float(c.get('_priority') or 0.0) for c in selected)
        langs = set(str((c.get('source_context') or {}).get('language') or '') for c in selected)
        if not lang:
            if len(langs) >= 3:
                total += 0.3
            elif len(langs) == 2:
                total += 0.1
        total -= 0.15 * len(selected)  # keep scale stable
        return total

    phases = [(type_cap, required_preds)]
    if required_preds:
        phases.append((n, required_preds))
    phases.append((n, []))
    ordered: List[Dict[str, Any]] = []
    for cap, required in phases:
        best = None
        best_score = None
        for _ in range(320):
            cand = sample(rng)
            if not fits(cand, cap, required):
                continue
            sc = selection_score(cand)
            if best_score is None or sc > best_score + 1e-9:
                best = cand
                best_score = sc
        if best is not None:
            ordered = best
            break
    if not ordered:
        ordered = sample(rng)
    result = _order_selection(ordered)
    for card in result:
        card.pop('_priority', None)
    return result


__all__ = [
    'DECK_PATH', 'LANGUAGES', 'DIFFICULTIES', 'QUESTION_TYPES', 'QUESTION_LABELS',
    'BUG_FAMILIES', 'ALL_FAMILIES', 'OPTION_IDS', 'load_cards', 'list_cards',
    'validate_deck', 'empty_progress', 'normalize_progress', 'public_progress',
    'record_attempt', 'build_session', 'sound_bounds', 'canonical_language_filter',
]
