"""Live code verification supply, projection and generation gate.

Pure server-side helpers for the Check-the-AI code verification feature:
language/level request resolution, curated deck supply, correct-then-mutate
live authoring through the isolated Pi learning coach, blind static
verification, answer-key projection and fix feedback copy. No code is ever
executed here.
"""
from __future__ import annotations

import copy
import json
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import chat_learning
import code_languages
import flags
import learning_blocks as lb

LEVELS = ('intro', 'core', 'stretch')
TASKS = ('check', 'fix')

_DECK_PATH = Path(__file__).resolve().parent / 'qa_fixtures' / 'codereview_deck.json'
_DECK_CACHE: Dict[str, Any] = {'mtime': -1.0, 'cards': []}
_LIVE_ATTEMPTS: Dict[str, int] = {}
VERIFY_THINKING = 'high'
BEST_OF_LEVEL = 'stretch'

_LIVE_METRICS_LOCK = threading.Lock()
_LIVE_METRICS: Dict[str, Any] = {
    'live_cards_ok': 0,
    'live_cards_failed': 0,
    'live_seconds_total': 0.0,
    'author_calls': 0,
    'author_rejects': 0,
    'core_checks': 0,
    'core_rejects': 0,
    'meta_checks': 0,
    'meta_rejects': 0,
    'best_of_runs': 0,
    'best_of_candidates': 0,
    'critic_calls': 0,
    'critic_picks': 0,
    'critic_fallbacks': 0,
    'reject_reasons': {},
    'by_level': {},
    'last': {},
}


def _quality_event(name: str, delta: int = 1) -> None:
    with _LIVE_METRICS_LOCK:
        _LIVE_METRICS[name] = int(_LIVE_METRICS.get(name) or 0) + int(delta)


def _quality_reason(reason: Any) -> None:
    text = re.sub(r'\s+', ' ', str(reason or 'unknown')).strip()[:120] or 'unknown'
    with _LIVE_METRICS_LOCK:
        reasons = _LIVE_METRICS.setdefault('reject_reasons', {})
        if text not in reasons and len(reasons) >= 80:
            text = 'other'
        reasons[text] = int(reasons.get(text) or 0) + 1


def _quality_finish(ok: bool, level: str, secs: float, extra: Optional[Dict[str, Any]] = None) -> None:
    sec = round(max(0.0, float(secs or 0.0)), 3)
    with _LIVE_METRICS_LOCK:
        m = _LIVE_METRICS
        key = 'live_cards_ok' if ok else 'live_cards_failed'
        m[key] = int(m.get(key) or 0) + 1
        m['live_seconds_total'] = round(float(m.get('live_seconds_total') or 0.0) + sec, 3)
        levels = m.setdefault('by_level', {})
        lvl = str(level or 'core')
        row = levels.setdefault(lvl, {'ok': 0, 'failed': 0, 'seconds_total': 0.0})
        row['ok' if ok else 'failed'] = int(row.get('ok' if ok else 'failed') or 0) + 1
        row['seconds_total'] = round(float(row.get('seconds_total') or 0.0) + sec, 3)
        last = dict(extra or {})
        last.update({'ok': bool(ok), 'level': lvl, 'secs': sec})
        m['last'] = last


def live_quality_metrics() -> Dict[str, Any]:
    """Return a copy of the in-memory live generation quality metrics."""
    with _LIVE_METRICS_LOCK:
        return copy.deepcopy(_LIVE_METRICS)

_INTENT_RE = re.compile(
    r'(?is)(?:'
    r'\b(?:check|verify|review|fix|repair)\s+(?:this\s+|the\s+|a\s+|my\s+)?(?:[A-Za-z][A-Za-z0-9+#.]*\s+){0,3}(?:code|snippet|function|query|program)\b'
    r'|\b(?:check|fix|repair|review|verify)\s+(?:this\s+|the\s+|a\s+|my\s+)?[A-Za-z][A-Za-z0-9+#.]*\s+(?:code\s+)?(?:check|review|fix|practice|exercise|problem|snippet)\b'
    r'|\b(?:is\s+this|is\s+it)\s+(?:code\s+)?(?:right|correct|wrong|buggy)\b'
    r'|\b(?:code|snippet)\s+(?:check|review|fix|to\s+fix)\b'
    r'|\bfix\s+(?:this|the)\s+code\b'
    r'|\bcode\s+review\b'
    r'|\bcheck\s+the\s+ai\b'
    r'|\bcode\s+verification\b'
    r'|\b(?:give\s+me|show\s+me|generate|create|make)\b[^.?!]{0,80}\b(?:code|snippet)\b[^.?!]{0,80}\b(?:check|fix|bug|right|wrong|practice|exercise|another)\b'
    r'|\b(?:another|next|new)\s+(?:[A-Za-z][A-Za-z0-9+#.]*\s+)?(?:code\s+)?(?:check|snippet|problem|exercise)\b'
    r')'
)

_CODE_WORDS_RE = re.compile(
    r'\b(?:code|snippet|function|query|program|check|review|fix|repair|practice|exercise|problem|bug|another|next|harder|easier)\b',
    re.I,
)


def available_languages() -> List[str]:
    return code_languages.languages()


def canonical_language(value: Any) -> str:
    lang = chat_learning.canonical_code_lang(value)
    if not lang or lang == 'mix':
        return ''
    return lang if code_languages.is_language(lang) else ''


def detect_language(text: str) -> Tuple[str, str]:
    """Return (canonical_language, unsupported_label) from a learner message."""
    lang = code_languages.detect_language(text)
    return (lang, '') if lang else ('', '')


_FENCE_RE = re.compile(r'```([A-Za-z0-9+#._-]*)[ \t]*\r?\n(.*?)```', re.S)
_CODE_SIGNAL_RE = re.compile(
    r'(?m)^\s*(?:def |class |import |from |function |const |let |var |public |private |protected |'
    r'static |int |void |return |if |for |while |#include|using |namespace |package |func |'
    r'SELECT |INSERT |UPDATE |DELETE |CREATE |echo |print\(|console\.|System\.out|std::)'
)
_PRACTICE_RE = re.compile(
    r'\b(?:practice|exercise|quiz|another|next|new|harder|easier|surprise|example|'
    r'give\s+me|show\s+me|generate|create|make)\b',
    re.I,
)
_DEICTIC_RE = re.compile(
    r'\b(?:this|my|the|above|following|attached)\s+(?:[A-Za-z0-9+#.]+\s+){0,3}'
    r'(?:code|snippet|function|query|program)\b|\b(?:fix|check|review|verify|repair)\s+(?:this|it)\b',
    re.I,
)
_SECRET_RE = re.compile(
    r'(?i)-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|'
    r'\bsk-[A-Za-z0-9_-]{20,}\b|\bghp_[A-Za-z0-9]{20,}\b|'
    r'\b(?:api[_-]?key|secret[_-]?key|password|passwd|access[_-]?token)\b\s*[:=]\s*["\'][^"\']{8,}["\']'
)


def extract_pasted_code(text: Any) -> Tuple[str, str]:
    """Pull a pasted snippet and any fence language hint out of a message."""
    raw = str(text or '')
    m = _FENCE_RE.search(raw)
    if m:
        return str(m.group(2) or '').strip(), str(m.group(1) or '').strip()
    lines = [ln.rstrip() for ln in raw.replace('\r\n', '\n').split('\n')]
    # Drop a short leading instruction line such as "Fix this Java code:".
    if len(lines) >= 3 and lines[0].strip() and not _CODE_SIGNAL_RE.search(lines[0] + '\n'):
        candidate = lines[1:]
    else:
        candidate = lines
    candidate = [ln for ln in candidate if ln.strip()]
    if len(candidate) < 2:
        return '', ''
    signals = sum(1 for ln in candidate if _CODE_SIGNAL_RE.search(ln + '\n') or re.search(r'[{};=$<>]', ln))
    if signals < max(2, len(candidate) // 2):
        return '', ''
    return '\n'.join(candidate).strip(), ''


def infer_language_from_code(code: Any, hint: str = '') -> str:
    """Best-effort language guess from a fence tag or simple syntax signals."""
    if hint:
        lang = canonical_language(hint)
        if lang:
            return lang
    raw = str(code or '')
    probes = (
        ('C++', r'#include\s*<(?:iostream|vector|string|algorithm|map|unordered_map|set|queue|stack|bits/|cmath|cstdio|cstdlib|cstring|utility|list|deque)>|std::|using\s+namespace\s+std|cout\s*<<'),
        ('C#', r'using\s+System\b|Console\.Write|namespace\s+\w+\s*\{'),
        ('Java', r'\bpublic\s+(?:class|static|void|int)\b|\bprivate\s+\w+|\bSystem\.out\b'),
        ('TypeScript', r'\binterface\s+\w+|\btype\s+\w+\s*=|:\s*(?:string|number|boolean)\b'),
        ('JavaScript', r'\b(?:const|let|var)\s+\w+\s*=|=>|\bfunction\s+\w+\s*\(|console\.log\b'),
        ('Python', r'(?m)^\s*def\s+\w+\s*\(|\bimport\s+\w+|from\s+\w+\s+import|print\(|\belif\b'),
        ('Go', r'(?m)^\s*package\s+\w+|\bfunc\s+\w+\s*\(|:=|\bfmt\.'),
        ('Rust', r'(?m)^\s*fn\s+\w+|\blet\s+mut\b|use\s+std::'),
        ('Kotlin', r'(?m)^\s*fun\s+\w+\s*\(|\bval\s+\w+\s*[:=]|\bvar\s+\w+\s*[:=]'),
        ('PHP', r'<\?php|\$\w+\s*='),
        ('Ruby', r'(?m)^\s*def\s+\w+|\bend\s*$|\bputs\s+'),
        ('Bash', r'(?m)^#!\s*/bin/(?:ba)?sh|\becho\s+\S|\bchmod\b'),
        ('SQL', r'(?is)\bselect\b[\s\S]+\bfrom\b|\binsert\s+into\b|\bupdate\s+\w+\s+set\b|\bcreate\s+table\b'),
    )
    for name, pat in probes:
        if re.search(pat, raw):
            if name == 'TypeScript' and not re.search(r'interface|type\s+\w+\s*=|:\s*(string|number|boolean)', raw):
                continue
            return canonical_language(name)
    if re.search(r'#include\s*<', raw):
        return canonical_language('C')
    return ''


_FAMILY_ALIASES = {
    'boundary': 'boundary', 'off-by-one': 'boundary', 'off by one': 'boundary', 'index': 'boundary',
    'null_type': 'null_type', 'null': 'null_type', 'type': 'null_type',
    'control_logic': 'control_logic', 'loop': 'control_logic', 'condition': 'control_logic',
    'data_state': 'data_state', 'state': 'data_state',
    'runtime_env': 'runtime_env', 'runtime': 'runtime_env',
    'numeric_text': 'numeric_text', 'numeric': 'numeric_text', 'string': 'numeric_text',
    'api_contract': 'api_contract', 'contract': 'api_contract',
    'security': 'security',
}


def _language_from_answer(text: Any) -> str:
    raw = str(text or '').strip()
    if not raw:
        return ''
    if re.search(r'\b(?:surprise|surprise\s+me|mix|random)\b', raw, re.I):
        return 'mix'
    lang = canonical_language(raw)
    if lang:
        return lang
    got = code_languages.detect_language(raw)
    if got:
        return canonical_language(got)
    for part in re.split(r'[,;/|]+|\s+', raw):
        cand = canonical_language(part)
        if cand:
            return cand
    return ''


def _level_from_answer(text: Any) -> str:
    low = str(text or '').lower()
    if re.search(r'\b(?:starter|intro|beginner|easy)\b', low):
        return 'intro'
    if re.search(r'\b(?:challenge|stretch|hard|advanced)\b', low):
        return 'stretch'
    if re.search(r'\b(?:standard|core|normal|medium)\b', low):
        return 'core'
    return ''


def _task_from_answer(text: Any) -> str:
    low = str(text or '').lower()
    if re.search(r'\b(?:fix|repair)\b', low):
        return 'fix'
    if re.search(r'\b(?:check|review|verify)\b', low):
        return 'check'
    return ''


def _family_from_text(text: Any) -> str:
    low = str(text or '').lower()
    for token, family in _FAMILY_ALIASES.items():
        if re.search(r'\b' + re.escape(token) + r'\b', low):
            return family
    return ''


def _weakest_family(vstate: Dict[str, Any]) -> str:
    raw = vstate.get('families') if isinstance(vstate.get('families'), dict) else {}
    best = ''
    best_score = 0.0
    for fam, counts in raw.items():
        if not isinstance(counts, dict):
            continue
        seen = int(counts.get('seen') or 0)
        wrong = int(counts.get('wrong') or 0)
        fixed = int(counts.get('fixed') or 0)
        if seen < 1 or wrong < 1:
            continue
        score = (wrong + 0.5 * max(0, seen - fixed)) / max(1, seen)
        if score > best_score:
            best_score = score
            best = str(fam)
    return best


def _next_mix_language(last_language: str) -> str:
    langs = available_languages()
    if not langs:
        return 'Python'
    choices = [x for x in langs if x != last_language] or list(langs)
    return random.choice(choices)


def classify_request(text: Any, verify_payload: Any, prefs: Any, state: Any = None) -> Optional[Dict[str, Any]]:
    """Return a normalized code-verification request spec, or None for normal chat."""
    raw_text = str(text or '').strip()
    vp = verify_payload if isinstance(verify_payload, dict) else None
    prefs_n = chat_learning.normalize_prefs(prefs)
    code_prefs = prefs_n.get('code') or {}
    state_n = chat_learning.normalize_state(state)
    vstate = state_n.get('verify') or {}
    pending = vstate.get('pending') if isinstance(vstate.get('pending'), dict) else {}
    low_text = raw_text.lower()
    explicit_lang, unsupported = detect_language(raw_text)
    pasted_code, fence_hint = extract_pasted_code(raw_text)
    if pending and vp is None:
        if re.match(r'^(?:cancel|never\s+mind|forget\s+it|stop)\b', raw_text, re.I):
            return {'intent': True, 'cancel_pending': True, 'language': '', 'task': 'check',
                    'level': 'core', 'family': '', 'fresh': False, 'again': False,
                    'required_verdict': '', 'unsupported': '', 'ask_language': False,
                    'needs_code': False, 'pasted': False, 'pasted_code': ''}
        if pending.get('kind') == 'paste':
            if _INTENT_RE.search(raw_text) and _PRACTICE_RE.search(raw_text) and not pasted_code:
                # The learner changed their mind and asked for a practice snippet.
                pending = {}
            else:
                code_text = pasted_code or raw_text.strip()
                if code_text and _SECRET_RE.search(code_text):
                    return {'intent': True, 'cancel_pending': False, 'language': '',
                            'task': pending.get('task') or 'check', 'level': pending.get('level') or 'core',
                            'family': '', 'fresh': False, 'again': False, 'required_verdict': '',
                            'unsupported': '', 'ask_language': False, 'needs_code': False,
                            'pasted': True, 'pasted_secret': True, 'pasted_code': '', 'from_pending': True}
                code_lines = [ln for ln in code_text.splitlines() if ln.strip()]
                if len(code_lines) > 20 or len(code_text) > 2400:
                    code_text = ''
                ans_lang = _language_from_answer(pending.get('language') or '') or infer_language_from_code(code_text, '')
                if not ans_lang:
                    ans_lang = explicit_lang or infer_language_from_code(code_text, fence_hint)
                if not ans_lang:
                    return {'intent': True, 'clarify_language': True, 'language': '',
                            'task': pending.get('task') or 'check', 'level': pending.get('level') or 'core',
                            'family': '', 'fresh': False, 'again': False,
                            'required_verdict': pending.get('required_verdict') or '',
                            'unsupported': '', 'ask_language': True, 'needs_code': False,
                            'pasted': False, 'pasted_code': code_text[:2400], 'from_pending': True}
                task = pending.get('task') or 'check'
                if task == 'fix' and not flags.flag('ZIVO_VERIFY_FIX', True):
                    task = 'check'
                return {'intent': True, 'language': ans_lang, 'task': task,
                        'level': pending.get('level') or 'core', 'family': '', 'fresh': False,
                        'again': False, 'required_verdict': '',
                        'unsupported': '', 'ask_language': False, 'needs_code': False,
                        'pasted': True, 'pasted_code': code_text[:2400], 'pasted_hint': '',
                        'from_pending': True}
        elif pending.get('kind') == 'language':
            ans_lang = _language_from_answer(raw_text)
            if not ans_lang:
                return {'intent': True, 'clarify_language': True, 'language': '',
                        'task': pending.get('task') or 'check', 'level': pending.get('level') or 'core',
                        'family': '', 'fresh': False, 'again': False,
                        'required_verdict': pending.get('required_verdict') or '',
                        'unsupported': '', 'ask_language': True, 'needs_code': False,
                        'pasted': False, 'pasted_code': pending.get('pasted_code') or '',
                        'pasted_hint': '', 'from_pending': True}
            if ans_lang == 'mix':
                ans_lang = _next_mix_language(str(vstate.get('last_language') or ''))
            task = _task_from_answer(raw_text) or pending.get('task') or 'check'
            if task == 'fix' and not flags.flag('ZIVO_VERIFY_FIX', True):
                task = 'check'
            level = _level_from_answer(raw_text) or pending.get('level') or 'core'
            req = pending.get('required_verdict') or ''
            if re.search(r'\bsound\b|\bclean\b', low_text):
                req = 'sound'
            elif re.search(r'\bbuggy\b|\bwith a bug\b', low_text):
                req = 'buggy'
            if task == 'fix':
                req = 'buggy'
            pasted_code_pending = str(pending.get('pasted_code') or '')
            if pasted_code_pending:
                return {'intent': True, 'language': ans_lang, 'task': 'check', 'level': level,
                        'family': '', 'fresh': False, 'again': False, 'required_verdict': '',
                        'unsupported': '', 'ask_language': False, 'needs_code': False,
                        'pasted': True, 'pasted_code': pasted_code_pending, 'pasted_hint': '',
                        'from_pending': True}
            return {'intent': True, 'language': ans_lang, 'task': task, 'level': level,
                    'family': _family_from_text(raw_text), 'fresh': False,
                    'again': False, 'required_verdict': req,
                    'unsupported': '', 'ask_language': False, 'needs_code': False,
                    'pasted': False, 'pasted_code': '', 'pasted_hint': '', 'from_pending': True}
    if pasted_code and not explicit_lang:
        # Ignore prose lines that happen to name a language; prefer the fence or syntax probe.
        code_lang = infer_language_from_code(pasted_code, fence_hint)
        if code_lang:
            explicit_lang = code_lang
    intent = bool(_INTENT_RE.search(raw_text)) or (bool(explicit_lang) and bool(_CODE_WORDS_RE.search(raw_text)))
    if not intent and pasted_code and explicit_lang and re.search(r'\b(?:fix|check|review|verify|repair|bug|wrong|right|correct|help)\b', raw_text, re.I):
        intent = True
    if vp is None and not intent:
        return None
    if vp is not None:
        intent = True
    vs_payload = vp or {}
    if vp is not None:
        vp_lang = canonical_language(vp.get('language'))
        if vp_lang:
            explicit_lang = vp_lang
        vp_unsup = str(vp.get('unsupported') or '').strip()
        if vp_unsup and not vp_lang:
            unsupported = vp_unsup[:24]
    level = str(vs_payload.get('level') or '').strip().lower()
    if level not in LEVELS:
        level = ''
    if not level:
        override_level = str(vstate.get('level_override') or '').strip().lower()
        pref_level = str(code_prefs.get('level') or 'core').strip().lower()
        level = override_level if override_level in LEVELS else (pref_level if pref_level in LEVELS else 'core')
    low_text = raw_text.lower()
    if re.search(r'\b(harder|stretch|challenge|advanced)\b', low_text):
        level = {'intro': 'core', 'core': 'stretch', 'stretch': 'stretch'}[level]
    elif re.search(r'\b(easier|simpler|beginner|starter|intro)\b', low_text):
        level = {'intro': 'intro', 'core': 'intro', 'stretch': 'core'}[level]
    task = str(vs_payload.get('task') or '').strip().lower()
    if task not in TASKS:
        task = ''
    if not task:
        if re.search(r'\b(fix|repair)\b', low_text) and not re.search(r'\bfix\s+it\b', low_text):
            task = 'fix'
        elif re.search(r'\b(another|next|new|harder|easier)\b', low_text) and not re.search(r'\b(check|fix|code|snippet|bug|practice|exercise)\b', low_text):
            task = str(vstate.get('last_task') or 'check')
        else:
            task = 'check'
    if task == 'fix' and not flags.flag('ZIVO_VERIFY_FIX', True):
        task = 'check'
    required_verdict = ''
    if re.search(r'\bsound\b|\bclean\b', low_text):
        required_verdict = 'sound'
    elif re.search(r'\bbuggy\b|\bwith a bug\b|\bbroken\b', low_text):
        required_verdict = 'buggy'
    if task == 'fix' or required_verdict == 'sound' and task == 'fix':
        required_verdict = 'buggy'
    practice = bool(_PRACTICE_RE.search(raw_text)) or bool(vp and (vp.get('again') or vp.get('practice')))
    needs_code = bool(intent) and not pasted_code and not practice and bool(_DEICTIC_RE.search(raw_text))
    pasted_secret = bool(pasted_code and _SECRET_RE.search(pasted_code))
    if pasted_secret:
        return {'intent': True, 'language': explicit_lang or '', 'task': task, 'level': level,
                'family': '', 'fresh': False, 'again': False, 'required_verdict': '',
                'unsupported': '', 'ask_language': False, 'needs_code': False,
                'pasted_secret': True, 'pasted': False, 'pasted_code': ''}
    if unsupported and not explicit_lang:
        return {'intent': True, 'language': '', 'task': task, 'level': level,
                'family': '', 'fresh': False, 'again': False,
                'unsupported': unsupported, 'ask_language': True,
                'required_verdict': required_verdict,
                'needs_code': needs_code, 'pasted': False, 'pasted_code': ''}
    if explicit_lang:
        language = explicit_lang
    else:
        override_lang = canonical_language(vstate.get('lang_override'))
        pref_lang = chat_learning.canonical_code_lang(code_prefs.get('lang'))
        if override_lang:
            language = override_lang
        elif pref_lang == 'mix':
            language = _next_mix_language(str(vstate.get('last_language') or ''))
        elif pref_lang and pref_lang != 'mix' and code_languages.is_language(pref_lang):
            language = pref_lang
        else:
            language = ''
    family = str(vs_payload.get('family') or '').strip().lower()
    if family not in lb.CODE_FAMILIES:
        family = _family_from_text(raw_text)
    if family not in lb.CODE_FAMILIES:
        family = ''
    if not family and re.search(r'\b(another|next|again|twin|similar)\b', low_text):
        family = _weakest_family(vstate)
    return {
        'intent': True,
        'language': language,
        'task': task,
        'level': level,
        'family': family,
        'fresh': bool(vs_payload.get('fresh')),
        'again': bool(vs_payload.get('again') or re.search(r'\b(another|next|again|twin)\b', low_text)),
        'required_verdict': required_verdict,
        'unsupported': '',
        'ask_language': not bool(language),
        'needs_code': needs_code,
        'pasted': bool(pasted_code and language and not needs_code),
        'pasted_code': pasted_code if pasted_code and not needs_code else '',
        'pasted_hint': fence_hint,
    }


# ---------------------------------------------------------------------------
# Curated deck
# ---------------------------------------------------------------------------
def load_deck() -> List[Dict[str, Any]]:
    try:
        mtime = _DECK_PATH.stat().st_mtime
    except Exception:
        return []
    if _DECK_CACHE.get('mtime') == mtime and _DECK_CACHE.get('cards'):
        return list(_DECK_CACHE['cards'])
    try:
        raw = json.loads(_DECK_PATH.read_text(encoding='utf-8'))
    except Exception:
        return []
    cards = raw.get('cards') if isinstance(raw, dict) else raw
    out: List[Dict[str, Any]] = []
    if isinstance(cards, list):
        for item in cards:
            if not isinstance(item, dict):
                continue
            block, err = lb.normalize_study_block(item)
            if err or block is None:
                continue
            meta = block.get('check_meta') if isinstance(block.get('check_meta'), dict) else {}
            meta = dict(meta)
            meta.update({'source': 'curated', 'method': 'curated', 'agreed': True,
                         'confidence': 'high', 'verifier': 'curated',
                         'fix_checked': block.get('task') == 'fix'})
            block['check_meta'] = meta
            out.append({'block': block, 'fp': lb.code_review_fingerprint(block)})
    _DECK_CACHE.update({'mtime': mtime, 'cards': out})
    return list(out)


def _target_verdict(vstate: Dict[str, Any], task: str) -> str:
    if task == 'fix':
        return 'buggy'
    last = [str(x).lower() for x in (vstate.get('last_verdicts') or []) if str(x).lower() in ('buggy', 'sound')]
    if len(last) >= 2 and last[-1] == last[-2] == 'sound':
        return 'buggy'
    if len(last) >= 2 and last[-1] == last[-2] == 'buggy':
        return 'sound'
    counters = vstate.get('counters') if isinstance(vstate.get('counters'), dict) else {}
    check = int(counters.get('check') or 0)
    sound = int(counters.get('sound') or 0)
    if check > 0 and sound * 100 < 35 * check:
        return 'sound'
    return 'buggy'


def pick_curated(spec: Dict[str, Any], vstate: Dict[str, Any], target_verdict: str = '',
                 ignore_exclude: bool = False) -> Optional[Dict[str, Any]]:
    lang = canonical_language(spec.get('language'))
    task = spec.get('task') if spec.get('task') in TASKS else 'check'
    level = spec.get('level') if spec.get('level') in LEVELS else 'core'
    family = spec.get('family') or ''
    exclude = set() if ignore_exclude else set(vstate.get('last_fps') or [])
    candidates = []
    for entry in load_deck():
        block = entry['block']
        if block.get('language') != lang or (block.get('task') or 'check') != task:
            continue
        if entry['fp'] in exclude:
            continue
        candidates.append(entry)
    if not candidates:
        return None
    def rank(entry: Dict[str, Any]) -> Tuple[int, int, int]:
        b = entry['block']
        verdict_ok = 0 if (task == 'fix' or not target_verdict or b.get('verdict') == target_verdict) else 1
        level_diff = abs(LEVELS.index(b.get('difficulty') or 'core') - LEVELS.index(level))
        fam_ok = 0 if (family and b.get('bug_family') == family) else 1
        if family:
            return (fam_ok, verdict_ok, level_diff)
        return (verdict_ok, level_diff, fam_ok)
    candidates.sort(key=rank)
    chosen = candidates[0]
    block = copy.deepcopy(chosen['block'])
    return {'block': block, 'fp': chosen['fp'], 'source': 'curated'}


# ---------------------------------------------------------------------------
# Live authoring + blind verification through the isolated Pi learning coach
# ---------------------------------------------------------------------------
def _parse_json_object(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.startswith('```'):
        text = re.sub(r'^```[A-Za-z0-9_-]*\s*', '', text)
        text = re.sub(r'\s*```\s*$', '', text)
    try:
        full = json.loads(text)
        if isinstance(full, dict):
            return full
    except Exception:
        pass
    decoder = json.JSONDecoder()
    idx = 0
    for _ in range(80):
        start = text.find('{', idx)
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(text, start)
            if isinstance(obj, dict):
                return obj
            idx = end
        except Exception:
            idx = start + 1
    return None


_COACH_PROMPT_SET_FOR: Optional[str] = None


def _verify_call_timeout() -> float:
    # Hard default timeout: only an explicit positive/zero numeric value is honoured.
    # Unset, blank or malformed config falls back to the 120s safety bound.
    raw = os.environ.get('ZIVO_VERIFY_CALL_TIMEOUT', '120')
    try:
        t = float(str(raw).strip())
    except (TypeError, ValueError):
        return 120.0
    if t != t or t < 0:
        return 120.0
    return min(300.0, t)


def _verify_gen_budget() -> float:
    """Overall wall-clock budget for one live author+verify turn, in seconds.

    Individual Pi calls already have a safety timeout, but a generation can make
    several sequential calls and retries. Without a total budget a slow provider
    leaves the chat row on the live code-gen placeholder for many minutes.
    A missing, malformed or non-positive value falls back to the 120s bound.
    """
    raw = os.environ.get('ZIVO_VERIFY_GEN_BUDGET', '120')
    try:
        t = float(str(raw).strip())
    except (TypeError, ValueError):
        return 120.0
    if t != t or t <= 0:
        return 120.0
    return min(600.0, t)


def _coach_json(kind: str, payload: Dict[str, Any],
                cancel_event: Any = None, thinking: str = VERIFY_THINKING,
                role_stage: str = 'author', deadline_at: Optional[float] = None) -> Optional[Dict[str, Any]]:
    global _COACH_PROMPT_SET_FOR
    try:
        prompt = chat_learning.coach_prompt(kind, payload)
        timeout_s = _verify_call_timeout()
        if deadline_at is not None:
            remaining = float(deadline_at) - time.time()
            if remaining <= 0.05:
                print('[code_verify] coach %s skipped: generation budget exhausted' % kind, flush=True)
                return None
            timeout_s = remaining if timeout_s <= 0 else min(timeout_s, remaining)
        # Optional direct-HTTP multi-provider router hook for verifier independence.
        if role_stage in ('verify_core', 'verify_meta') and os.environ.get('ZIVO_VERIFY_VERIFIER_MODEL', '').strip():
            try:
                import llm_runtime
                routed = llm_runtime.run_json_role(
                    role='verify_verifier',
                    system_prompt=getattr(chat_learning, 'LEARNING_COACH_SYSTEM', ''),
                    prompt=prompt,
                    thinking=thinking,
                    timeout=timeout_s,
                    cancel_event=cancel_event,
                )
                if isinstance(routed, dict):
                    return routed
            except Exception as rexc:
                print('[code_verify] verifier router fallback to Pi: %r' % (rexc,), flush=True)
        import tutor_harness
        setter = getattr(tutor_harness, 'set_learning_coach_system_prompt', None)
        sys_text = getattr(chat_learning, 'LEARNING_COACH_SYSTEM', '')
        if callable(setter) and _COACH_PROMPT_SET_FOR != sys_text:
            try:
                setter(sys_text)
                _COACH_PROMPT_SET_FOR = sys_text
            except Exception:
                pass
        runner = getattr(tutor_harness, 'run_learning_coach', None)
        if not callable(runner):
            return None
        kwargs: Dict[str, Any] = {'thinking': thinking}
        if timeout_s > 0:
            kwargs['timeout'] = timeout_s
        if cancel_event is not None:
            kwargs['cancel_event'] = cancel_event
        res = runner(prompt, **kwargs)
        raw = None
        if isinstance(res, str):
            raw = res
        elif isinstance(res, dict):
            raw = res.get('text') or res.get('reply')
        return _parse_json_object(raw)
    except Exception as exc:
        print('[code_verify] coach %s unavailable: %r' % (kind, exc), flush=True)
        return None


def _single_line_fragment(value: Any, limit: int = 240, allow_empty: bool = False) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.replace('\r', '').replace('\n', ' ').strip()
    if not s and not allow_empty:
        return None
    if len(s) > limit:
        return None
    return s


def apply_author_payload(data: Any, spec: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """Turn one author coach payload into a normalized codereview block."""
    if not isinstance(data, dict):
        return None, 'author payload is not an object'
    lang = canonical_language(data.get('language')) or canonical_language(spec.get('language'))
    spec_lang = canonical_language(spec.get('language'))
    if not spec_lang or lang != spec_lang:
        return None, 'author returned wrong language'
    task = str(data.get('task') or spec.get('task') or 'check').strip().lower()
    if task not in TASKS or task != (spec.get('task') or 'check'):
        return None, 'author returned wrong task'
    level = str(data.get('difficulty') or data.get('level') or spec.get('level') or 'core').strip().lower()
    if level not in LEVELS:
        level = spec.get('level') if spec.get('level') in LEVELS else 'core'
    if spec.get('level') in LEVELS and level != spec.get('level') and data.get('difficulty'):
        return None, 'author returned wrong difficulty'
    level = spec.get('level') if spec.get('level') in LEVELS else level
    required_verdict = 'buggy' if task == 'fix' else ('sound' if spec.get('required_verdict') == 'sound' else ('buggy' if spec.get('required_verdict') == 'buggy' else ''))
    verdict = str(data.get('verdict') or required_verdict or '').strip().lower()
    if verdict not in ('buggy', 'sound'):
        return None, 'author omitted verdict'
    if required_verdict and verdict != required_verdict:
        return None, 'author returned wrong verdict schedule'
    if task == 'fix' and verdict != 'buggy':
        return None, 'fix task must be buggy'
    prompt = str(data.get('prompt') or '').strip()
    title = str(data.get('title') or '').strip()
    explanation = str(data.get('explanation') or '').strip()
    key_points = data.get('key_points') if isinstance(data.get('key_points'), list) else []
    checks = data.get('checks') if isinstance(data.get('checks'), list) else []
    if len(checks) < 1:
        return None, 'author needs at least one witness check'
    trace_raw = data.get('trace_cases')
    if isinstance(trace_raw, dict):
        trace_cases = [trace_raw]
    elif isinstance(trace_raw, list):
        trace_cases = trace_raw
    else:
        trace_cases = []
    hint = str(data.get('hint') or '').strip()
    bug_family = str(data.get('bug_family') or '').strip().lower()
    if verdict == 'sound' and not bug_family:
        bug_family = 'none'
    if task == 'fix' and bug_family in ('review_only', 'none', 'unclassified', ''):
        return None, 'fix task needs a concrete bug family'
    raw: Dict[str, Any] = {
        'type': 'codereview', 'task': task, 'language': lang,
        'difficulty': level, 'title': title, 'prompt': prompt, 'verdict': verdict,
        'explanation': explanation, 'key_points': key_points, 'hint': hint,
        'bug_family': bug_family or 'unclassified', 'checks': checks,
    }
    if trace_cases:
        raw['trace_cases'] = trace_cases
    mutation = data.get('mutation') if isinstance(data.get('mutation'), dict) else None
    if mutation and verdict == 'sound':
        return None, 'sound author payload must not mutate code'
    reference_raw = data.get('reference_code') if isinstance(data.get('reference_code'), str) else ''
    ref_clean = lb._clean_code(reference_raw, lb.MAX_CODE_LINES, lb.MAX_CODE_CHARS) if reference_raw.strip() else None
    if mutation and ref_clean:
        try:
            mline = int(mutation.get('line'))
        except (TypeError, ValueError):
            return None, 'mutation line must be an integer'
        if isinstance(mutation.get('line'), bool):
            return None, 'mutation line must be an integer'
        ref_lines = ref_clean.split('\n')
        if not (1 <= mline <= len(ref_lines)):
            return None, 'mutation line out of range'
        src = _single_line_fragment(mutation.get('from'))
        dst = _single_line_fragment(mutation.get('to'), allow_empty=True)
        if src is None or not src or dst is None or src == dst:
            return None, 'mutation from/to invalid'
        if ref_lines[mline - 1].count(src) != 1:
            return None, 'mutation from must appear once on the reference line'
        mutant = list(ref_lines)
        mutant[mline - 1] = ref_lines[mline - 1].replace(src, dst, 1)
        code_text = '\n'.join(mutant)
        canonical_fix = ref_lines[mline - 1].strip()
        raw['code'] = code_text
        raw['line'] = mline
        raw['line_end'] = mline
        raw['reference_code'] = ref_clean
        raw['mutation'] = {'family': data.get('bug_family') or 'control_logic', 'line': mline, 'from': src, 'to': dst}
    else:
        code_src = ref_clean or (lb._clean_code(str(data.get('code') or ''), 20, lb.MAX_CODE_CHARS) if data.get('code') else None)
        if not code_src:
            return None, 'author needs reference_code and mutation, or code'
        raw['code'] = code_src
        code_lines = code_src.split('\n')
        if verdict == 'buggy':
            try:
                line = int(data.get('line'))
            except (TypeError, ValueError):
                return None, 'buggy payload needs line'
            try:
                raw_end = data.get('line_end')
                line_end = line if raw_end in (None, '') else int(raw_end)
            except (TypeError, ValueError):
                return None, 'buggy payload line_end invalid'
            if not (1 <= line <= len(code_lines)) or not (line <= line_end <= len(code_lines)):
                return None, 'buggy payload line out of range'
            raw['line'] = line
            raw['line_end'] = line_end
        if data.get('fix'):
            raw['fix'] = data.get('fix')
        canonical_fix = str(data.get('fix') or '').strip()
    if verdict == 'buggy':
        if not canonical_fix or '\n' in canonical_fix or len(canonical_fix) > 240:
            return None, 'buggy payload needs a one-line canonical fix'
        raw['fix'] = canonical_fix
    elif raw.get('fix'):
        return None, 'sound payload must not include fix'
    if task == 'fix':
        options_raw = data.get('fix_options') if isinstance(data.get('fix_options'), list) else []
        if not (3 <= len(options_raw) <= 4):
            return None, 'fix task needs 3 or 4 options'
        options: List[Dict[str, Any]] = []
        correct_indices = []
        for idx, item in enumerate(options_raw[:4]):
            if not isinstance(item, dict):
                return None, 'fix option must be an object'
            raw_oline = item.get('line')
            if raw_oline in (None, ''):
                raw_oline = raw.get('line')
            try:
                oline = int(raw_oline)
            except (TypeError, ValueError):
                return None, 'fix option line invalid'
            raw_repl = item.get('replacement')
            if raw_repl is None:
                raw_repl = item.get('code')
            repl = _single_line_fragment(raw_repl)
            if repl is None:
                return None, 'fix option replacement invalid'
            say = str(item.get('say') or '').strip()[:80]
            why = str(item.get('why') or '').strip()[:160]
            is_correct = item.get('correct') is True
            if is_correct:
                correct_indices.append(idx)
            options.append({'id': chr(ord('A') + idx), 'line': oline, 'replacement': repl,
                            'say': say, 'correct': is_correct, 'why': why})
        if len(correct_indices) != 1:
            return None, 'fix options need exactly one correct option'
        cidx = correct_indices[0]
        if options[cidx]['line'] != int(raw.get('line') or 0):
            return None, 'correct fix option must target the buggy line'
        if lb.fix_line_skeleton(options[cidx]['replacement'], lang) != lb.fix_line_skeleton(canonical_fix, lang):
            options[cidx]['replacement'] = canonical_fix
        raw['fix_options'] = options
        accepted_raw = data.get('accepted_fixes') if isinstance(data.get('accepted_fixes'), list) else []
        accepted = [{'line': int(raw['line']), 'replacement': canonical_fix, 'kind': 'minimal',
                     'say': options[cidx].get('say') or ''}]
        for item in accepted_raw[:3]:
            if not isinstance(item, dict):
                continue
            raw_repl = item.get('replacement')
            if raw_repl is None:
                raw_repl = item.get('code')
            repl = _single_line_fragment(raw_repl)
            if repl is None:
                continue
            raw_aline = item.get('line')
            if raw_aline in (None, ''):
                raw_aline = raw['line']
            try:
                aline = int(raw_aline)
            except (TypeError, ValueError):
                aline = int(raw['line'])
            if aline != int(raw['line']):
                continue
            if lb.fix_line_skeleton(repl, lang) == lb.fix_line_skeleton(canonical_fix, lang):
                continue
            if any(lb.fix_line_skeleton(repl, lang) == lb.fix_line_skeleton(a['replacement'], lang) for a in accepted):
                continue
            kind = 'minimal' if str(item.get('kind') or '').lower() == 'minimal' else 'equivalent'
            accepted.append({'line': aline, 'replacement': repl, 'kind': kind,
                             'say': str(item.get('say') or '').strip()[:80]})
        if len(accepted) > 3:
            accepted = accepted[:3]
        raw['accepted_fixes'] = accepted
        fp_raw = data.get('fix_points') if isinstance(data.get('fix_points'), list) else []
        fix_points = [str(p).strip() for p in fp_raw[:3] if str(p or '').strip()]
        if not fix_points:
            fix_points = list(key_points[:2])
        if not fix_points:
            return None, 'fix task needs fix points'
        raw['fix_points'] = fix_points
        hints_raw = data.get('fix_hints') if isinstance(data.get('fix_hints'), list) else []
        fix_hints = [str(h).strip() for h in hints_raw[:3] if str(h or '').strip()]
        if fix_hints:
            raw['fix_hints'] = fix_hints
    block, err = lb.normalize_study_block(raw)
    if (err or block is None) and raw.get('trace_cases'):
        # Trace It is an optional walkthrough. Never fail a verified card because
        # an authored trace step was malformed; ship the card without the trace.
        fallback = dict(raw)
        fallback.pop('trace_cases', None)
        block, err = lb.normalize_study_block(fallback)
    if err or block is None:
        return None, err or 'normalization failed'
    if block.get('language') != canonical_language(spec.get('language')) or (block.get('task') or 'check') != (spec.get('task') or 'check'):
        return None, 'normalized card drifted from request'
    return block, ''


def _verifier_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return '; '.join(_verifier_text(x) for x in value if _verifier_text(x))
    if isinstance(value, dict):
        return ' '.join('%s=%s' % (k, _verifier_text(v)) for k, v in value.items() if _verifier_text(v))
    return re.sub(r'\s+', ' ', str(value if value is not None else '')).strip()[:320]


def _verifier_cases(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        items: List[Any] = list(value)
    elif isinstance(value, str):
        items = [part for part in re.split(r'[;\n|]+', value) if part.strip()]
    else:
        items = []
    out: List[str] = []
    for item in items:
        text = _verifier_text(item)
        if text:
            out.append(text)
    return out


def _verify_fail(kind: str, reason: str, parsed: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    _quality_event(kind + '_rejects')
    _quality_reason(reason)
    return False, reason, parsed


def _has_meaningful_checks(block: Dict[str, Any]) -> bool:
    checks = block.get('checks') if isinstance(block.get('checks'), list) else []
    for item in checks:
        if not isinstance(item, dict):
            continue
        inp = str(item.get('input') or '').strip().lower()
        exp = str(item.get('expected') or '').strip().lower()
        if inp == 'sample input' and exp == 'matches the stated contract':
            continue
        if inp or exp:
            return True
    return False


def _verify_candidate(block: Dict[str, Any], spec: Dict[str, Any],
                      cancel_event: Any = None, deadline_at: Optional[float] = None) -> Tuple[bool, str, Dict[str, Any]]:
    """Stage 1: blind correctness check using only the contract and code."""
    payload: Dict[str, Any] = {
        'language': block.get('language'),
        'task': block.get('task') or 'check',
        'prompt': block.get('prompt'),
        'code': block.get('code'),
    }
    _quality_event('core_checks')
    parsed = _coach_json('code_verify', payload, cancel_event=cancel_event, thinking=VERIFY_THINKING,
                         role_stage='verify_core', deadline_at=deadline_at)
    if not isinstance(parsed, dict):
        return _verify_fail('core', 'verifier returned no JSON', {})
    verdict = str(parsed.get('verdict') or '').strip().lower()
    confidence = str(parsed.get('confidence') or '').strip().lower()
    ambiguity = str(parsed.get('ambiguity_reason') or '').strip()
    if confidence not in ('medium', 'high'):
        return _verify_fail('core', 'low verifier confidence', parsed)
    if ambiguity:
        return _verify_fail('core', 'ambiguous: ' + ambiguity[:120], parsed)
    if verdict not in ('sound', 'buggy'):
        return _verify_fail('core', 'verifier uncertain', parsed)
    expected = block.get('verdict')
    if verdict != expected:
        return _verify_fail('core', 'verifier disagrees on verdict (%s vs %s)' % (verdict, expected), parsed)
    if expected == 'buggy':
        try:
            vline = int(parsed.get('line'))
        except (TypeError, ValueError):
            return _verify_fail('core', 'verifier missing line', parsed)
        try:
            vend = int(parsed.get('line_end')) if parsed.get('line_end') not in (None, '') else vline
        except (TypeError, ValueError):
            vend = vline
        if vend == 0:
            vend = vline
        if vline != int(block.get('line')) or vend != int(block.get('line_end') or block.get('line')):
            return _verify_fail('core', 'verifier line disagrees', parsed)
        failing = _verifier_text(parsed.get('failing_input'))
        expected_out = _verifier_text(parsed.get('expected'))
        actual_out = _verifier_text(parsed.get('actual'))
        if not failing:
            return _verify_fail('core', 'verifier missing a failing input', parsed)
        if not expected_out or not actual_out:
            return _verify_fail('core', 'verifier missing expected or actual outcome', parsed)
    else:
        try:
            vline = int(parsed.get('line') or 0)
        except (TypeError, ValueError):
            vline = 0
        try:
            vend = int(parsed.get('line_end') or 0)
        except (TypeError, ValueError):
            vend = 0
        if vline or vend:
            return _verify_fail('core', 'verifier marked a line on sound code', parsed)
        edges = _verifier_cases(parsed.get('edge_cases'))
        if len(edges) < 1:
            return _verify_fail('core', 'verifier missing sound edge cases', parsed)
    return True, '', parsed


def _verify_metadata(block: Dict[str, Any], cancel_event: Any = None,
                     deadline_at: Optional[float] = None) -> Tuple[bool, str, Dict[str, Any]]:
    """Stage 2: verify authored checks, traces, fixes and explanations."""
    task = block.get('task') or 'check'
    payload: Dict[str, Any] = {
        'language': block.get('language'),
        'task': task,
        'prompt': block.get('prompt'),
        'code': block.get('code'),
        'verdict': block.get('verdict'),
        'difficulty': block.get('difficulty') or 'core',
        'title': block.get('title') or '',
        'checks': copy.deepcopy(block.get('checks') or []),
        'check_placeholder': not _has_meaningful_checks(block),
        'explanation': block.get('explanation') or '',
        'key_points': list(block.get('key_points') or []),
        'hint': block.get('hint') or '',
        'bug_family': block.get('bug_family') or '',
    }
    if block.get('reference_code'):
        payload['reference_code'] = block.get('reference_code')
    if block.get('line') is not None:
        payload['line'] = block.get('line')
        payload['line_end'] = block.get('line_end') or block.get('line')
    if block.get('fix'):
        payload['fix'] = block.get('fix')
    if block.get('trace_cases'):
        payload['trace_cases'] = copy.deepcopy(block.get('trace_cases') or [])
    if task == 'fix':
        payload['fix_options'] = [
            {'id': o.get('id'), 'line': o.get('line'), 'replacement': o.get('replacement'),
             'say': o.get('say') or '', 'correct': o.get('correct') is True}
            for o in (block.get('fix_options') or []) if isinstance(o, dict)
        ]
        payload['accepted_fixes'] = copy.deepcopy(block.get('accepted_fixes') or [])
        payload['fix_points'] = list(block.get('fix_points') or [])
        if block.get('fix_hints'):
            payload['fix_hints'] = list(block.get('fix_hints') or [])
    _quality_event('meta_checks')
    parsed = _coach_json('code_verify_meta', payload, cancel_event=cancel_event, thinking=VERIFY_THINKING,
                         role_stage='verify_meta', deadline_at=deadline_at)
    if not isinstance(parsed, dict):
        return _verify_fail('meta', 'metadata verifier returned no JSON', {})
    issue = _verifier_text(parsed.get('issue'))

    def rejected(label: str) -> Tuple[bool, str, Dict[str, Any]]:
        detail = label + (': ' + issue[:120] if issue else '')
        return _verify_fail('meta', detail, parsed)

    if payload.get('check_placeholder') is False and parsed.get('checks_ok') is not True:
        return rejected('verifier rejected witness checks')
    if block.get('explanation') and parsed.get('explanation_ok') is not True:
        return rejected('verifier rejected the explanation')
    if block.get('key_points') and parsed.get('key_points_ok') is not True:
        return rejected('verifier rejected the key points')
    if block.get('trace_cases') and parsed.get('trace_ok') is not True:
        return rejected('verifier rejected the trace steps')
    if (block.get('fix') or block.get('accepted_fixes')) and parsed.get('fixes_ok') is not True:
        return rejected('verifier rejected a canonical or accepted fix')
    if task == 'fix':
        if parsed.get('distractors_ok') is not True:
            return rejected('verifier rejected a distractor option')
        if parsed.get('why_points_ok') is not True:
            return rejected('verifier rejected a why point')
    return True, '', parsed


def _candidate_summary(block: Dict[str, Any], index: int) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        'candidate': index,
        'language': block.get('language') or '',
        'task': block.get('task') or 'check',
        'verdict': block.get('verdict') or '',
        'difficulty': block.get('difficulty') or 'core',
        'title': block.get('title') or '',
        'prompt': block.get('prompt') or '',
        'code': block.get('code') or '',
        'checks': copy.deepcopy(block.get('checks') or []),
        'explanation': block.get('explanation') or '',
        'key_points': list(block.get('key_points') or []),
        'hint': block.get('hint') or '',
        'bug_family': block.get('bug_family') or '',
    }
    if block.get('line') is not None:
        out['line'] = block.get('line')
        out['line_end'] = block.get('line_end') or block.get('line')
    if block.get('trace_cases'):
        out['trace_cases'] = copy.deepcopy(block.get('trace_cases') or [])
    if block.get('fix'):
        out['fix'] = block.get('fix')
    if block.get('fix_options'):
        out['fix_options'] = [
            {'id': o.get('id'), 'line': o.get('line'), 'replacement': o.get('replacement'),
             'say': o.get('say') or '', 'correct': o.get('correct') is True}
            for o in (block.get('fix_options') or []) if isinstance(o, dict)
        ]
    if block.get('accepted_fixes'):
        out['accepted_fixes'] = copy.deepcopy(block.get('accepted_fixes') or [])
    if block.get('fix_points'):
        out['fix_points'] = list(block.get('fix_points') or [])
    return out


def _pick_best_candidate(candidates: List[Dict[str, Any]], spec: Dict[str, Any],
                         cancel_event: Any = None, deadline_at: Optional[float] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not candidates:
        return {}, {'critic_ok': False, 'winner': 0, 'reason': 'no candidates'}
    if len(candidates) == 1:
        return candidates[0], {'critic_ok': False, 'winner': 1, 'reason': 'only one candidate'}
    payload = {
        'language': spec.get('language') or candidates[0]['block'].get('language') or '',
        'task': spec.get('task') or candidates[0]['block'].get('task') or 'check',
        'level': spec.get('level') or 'stretch',
        'required_verdict': spec.get('required_verdict') or '',
        'candidates': [_candidate_summary(c['block'], idx + 1) for idx, c in enumerate(candidates)],
    }
    _quality_event('critic_calls')
    parsed = _coach_json('code_pick', payload, cancel_event=cancel_event, thinking=VERIFY_THINKING,
                         deadline_at=deadline_at)
    winner: Optional[int] = None
    if isinstance(parsed, dict):
        raw = parsed.get('winner')
        if isinstance(raw, str) and raw.strip().isdigit():
            raw = int(raw.strip())
        if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= len(candidates):
            winner = raw
        elif isinstance(parsed.get('scores'), list):
            totals: List[Tuple[int, int]] = []
            for item in parsed.get('scores') or []:
                if not isinstance(item, dict):
                    continue
                try:
                    idx_num = int(item.get('candidate'))
                except (TypeError, ValueError):
                    continue
                if not (1 <= idx_num <= len(candidates)):
                    continue
                total = 0
                for key in ('clarity', 'unambiguity', 'bug_quality', 'freshness'):
                    try:
                        total += max(0, int(item.get(key) or 0))
                    except (TypeError, ValueError):
                        pass
                totals.append((total, idx_num))
            if totals:
                totals.sort(key=lambda pair: (pair[0], -pair[1]), reverse=True)
                winner = totals[0][1]
    if winner is not None:
        _quality_event('critic_picks')
        reason = _verifier_text(parsed.get('reason')) if isinstance(parsed, dict) else ''
        return candidates[winner - 1], {'critic_ok': True, 'winner': winner, 'reason': reason}
    _quality_event('critic_fallbacks')
    best_i = 0
    best_score = -1
    for idx, cand in enumerate(candidates):
        b = cand['block']
        score = (2 if b.get('trace_cases') else 0) + min(3, len(b.get('checks') or [])) + (1 if b.get('hint') else 0)
        if score > best_score:
            best_score = score
            best_i = idx
    return candidates[best_i], {'critic_ok': False, 'winner': best_i + 1, 'reason': 'critic unavailable'}


def _max_live_per_session() -> int:
    try:
        return flags.number('ZIVO_VERIFY_LIVE_MAX', 12, minimum=1, maximum=100)
    except Exception:
        return 12


def _recent_card_summaries(vstate: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for entry in (vstate.get('pool') or [])[-4:]:
        if not isinstance(entry, dict):
            continue
        block = entry.get('block') if isinstance(entry.get('block'), dict) else None
        title = entry.get('title') or (block.get('title') if block else '') or ''
        prompt = entry.get('prompt') or (block.get('prompt') if block else '') or ''
        summary = {
            'title': str(title)[:90],
            'prompt': str(prompt)[:220],
        }
        if summary['prompt'] or summary['title']:
            out.append(summary)
    return out


def _norm_recent_text(value: Any) -> str:
    return re.sub(r'\s+', ' ', str(value or '')).strip().lower()


def _progress_safe(on_progress: Any, stage: str) -> None:
    if not callable(on_progress):
        return
    try:
        on_progress(stage)
    except Exception:
        pass


def generate_live_card(spec: Dict[str, Any], vstate: Dict[str, Any], allow_repair: bool = True,
                       on_progress: Any = None, cancel_event: Any = None) -> Optional[Dict[str, Any]]:
    if not flags.flag('ZIVO_VERIFY_LIVE', True):
        return None
    # The independent blind verifier is mandatory for live cards. Turning the
    # gate off falls back to the curated deck instead of shipping unverified code.
    if not flags.flag('ZIVO_VERIFY_GATE', True):
        return None
    if cancel_event is not None and cancel_event.is_set():
        return None
    sid_key = str(spec.get('session_id') or 'global')
    if _LIVE_ATTEMPTS.get(sid_key, 0) >= _max_live_per_session():
        return None
    lang = canonical_language(spec.get('language'))
    task = spec.get('task') if spec.get('task') in TASKS else 'check'
    if not lang:
        return None
    level = spec.get('level') if spec.get('level') in LEVELS else 'core'
    required = str(spec.get('required_verdict') or '').strip().lower()
    target_verdict = required if required in ('sound', 'buggy') and task != 'fix' else _target_verdict(vstate, task)
    recent_cards = _recent_card_summaries(vstate)
    recent_prompts = {_norm_recent_text(c.get('prompt')) for c in recent_cards if c.get('prompt')}
    payload: Dict[str, Any] = {
        'language': lang, 'task': task, 'level': level,
        'required_verdict': target_verdict,
        'exclude_fps': list(vstate.get('last_fps') or [])[-10:],
        'banned_scenarios': ['last_item', 'fizzbuzz', 'find_max', 'reverse_string',
                             'two_sum', 'binary_search', 'palindrome', 'factorial',
                             'fibonacci', 'count_vowels'],
        'max_lines': {'intro': 8, 'core': 12, 'stretch': 16}[level] if task == 'fix' else 20,
        'bug_family_hint': spec.get('family') or '',
        'recent_cards': recent_cards,
    }
    best_of = bool(level == BEST_OF_LEVEL and allow_repair and flags.flag('ZIVO_VERIFY_BEST_OF', True))
    wanted = 2 if best_of else 1
    max_attempts = 4 if best_of else (2 if allow_repair else 1)
    attempt = 0
    last_reason = ''
    candidates: List[Dict[str, Any]] = []
    seen_fps = set(vstate.get('last_fps') or [])
    seen_prompts = {p for p in recent_prompts if p}
    if best_of:
        _quality_event('best_of_runs')
    started = time.time()
    deadline_at = started + _verify_gen_budget()
    while attempt < max_attempts and len(candidates) < wanted:
        if cancel_event is not None and cancel_event.is_set():
            return None
        if time.time() >= deadline_at:
            last_reason = last_reason or 'generation budget exhausted'
            print('[code_verify] live generation budget exhausted session=%s lang=%s attempt=%d secs=%.1f' % (
                sid_key, lang, attempt, time.time() - started), flush=True)
            break
        attempt += 1
        request = copy.deepcopy(payload)
        if candidates:
            request['exclude_fps'] = list(payload.get('exclude_fps') or []) + [c['fp'] for c in candidates if c.get('fp')]
            extra_cards = [{'title': str(c['block'].get('title') or '')[:90],
                            'prompt': str(c['block'].get('prompt') or '')[:220]} for c in candidates]
            request['recent_cards'] = (list(payload.get('recent_cards') or []) + extra_cards)[-4:]
        if last_reason:
            request['repair_note'] = 'Previous attempt rejected: ' + last_reason[:200] + '. Fix it and return a fresh valid payload.'
        _progress_safe(on_progress, 'code_gen')
        _quality_event('author_calls')
        data = _coach_json('code_generate', request, cancel_event=cancel_event, thinking=VERIFY_THINKING,
                           deadline_at=deadline_at)
        if not isinstance(data, dict):
            last_reason = 'author unavailable or malformed'
            _quality_event('author_rejects')
            _quality_reason(last_reason)
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason[:160]), flush=True)
            continue
        if cancel_event is not None and cancel_event.is_set():
            return None
        if time.time() >= deadline_at:
            last_reason = last_reason or 'generation budget exhausted'
            break
        block, err = apply_author_payload(data, {'language': lang, 'task': task, 'level': level,
                                                 'required_verdict': target_verdict, 'family': spec.get('family') or ''})
        if err or block is None:
            last_reason = err or 'invalid payload'
            _quality_event('author_rejects')
            _quality_reason(last_reason)
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason[:160]), flush=True)
            continue
        fp_try = lb.code_review_fingerprint(block)
        if fp_try in seen_fps:
            last_reason = 'duplicate of a recent card'
            _quality_event('author_rejects')
            _quality_reason(last_reason)
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason), flush=True)
            continue
        prompt_key = _norm_recent_text(block.get('prompt'))
        if prompt_key in seen_prompts:
            last_reason = 'repeats a recent prompt'
            _quality_event('author_rejects')
            _quality_reason(last_reason)
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason), flush=True)
            continue
        _progress_safe(on_progress, 'code_verify')
        if time.time() >= deadline_at:
            last_reason = 'generation budget exhausted'
            break
        ok, reason, parsed_core = _verify_candidate(block, spec, cancel_event=cancel_event, deadline_at=deadline_at)
        if not ok:
            last_reason = reason or 'verifier rejected'
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason[:160]), flush=True)
            continue
        if cancel_event is not None and cancel_event.is_set():
            return None
        if time.time() >= deadline_at:
            last_reason = 'generation budget exhausted'
            break
        _progress_safe(on_progress, 'code_verify_meta')
        ok_meta, reason_meta, parsed_meta = _verify_metadata(block, cancel_event=cancel_event, deadline_at=deadline_at)
        if not ok_meta:
            last_reason = reason_meta or 'metadata verifier rejected'
            print('[code_verify] live attempt %d rejected session=%s lang=%s reason=%s' % (
                attempt, sid_key, lang, last_reason[:160]), flush=True)
            continue
        if cancel_event is not None and cancel_event.is_set():
            return None
        candidates.append({'block': block, 'fp': fp_try, 'core': parsed_core, 'meta': parsed_meta})
        seen_fps.add(fp_try)
        if prompt_key:
            seen_prompts.add(prompt_key)
        if best_of:
            _quality_event('best_of_candidates')
        last_reason = ''
    elapsed = time.time() - started
    if not candidates:
        print('[code_verify] live generation rejected session=%s lang=%s task=%s reason=%s' % (
            sid_key, lang, task, last_reason[:160]), flush=True)
        _quality_finish(False, level, elapsed, {'language': lang, 'task': task, 'attempts': attempt,
                                                'reason': last_reason[:160], 'best_of': best_of})
        return None
    if cancel_event is not None and cancel_event.is_set():
        return None
    if best_of and len(candidates) > 1:
        _progress_safe(on_progress, 'code_pick')
        selected, pick_meta = _pick_best_candidate(candidates, spec, cancel_event=cancel_event, deadline_at=deadline_at)
    else:
        selected = candidates[0]
        pick_meta = {'critic_ok': False, 'winner': 1,
                     'reason': 'single candidate' if not best_of else 'only one verified candidate'}
    if cancel_event is not None and cancel_event.is_set():
        return None
    block = selected['block']
    fp = selected['fp']
    task = block.get('task') or task
    meta = block.get('check_meta') if isinstance(block.get('check_meta'), dict) else {}
    core_conf = str((selected.get('core') or {}).get('confidence') or 'high').strip().lower()
    if core_conf not in ('low', 'medium', 'high'):
        core_conf = 'high'
    meta.update({'source': 'generated', 'method': 'static', 'agreed': True,
                 'confidence': core_conf, 'verifier': str((selected.get('core') or {}).get('_verifier') or 'pi'),
                 'fix_checked': task == 'fix'})
    block['check_meta'] = meta
    _LIVE_ATTEMPTS[sid_key] = _LIVE_ATTEMPTS.get(sid_key, 0) + 1
    print('[code_verify] live generation ok session=%s lang=%s task=%s level=%s attempt=%d candidates=%d best_of=%s critic=%s secs=%.1f' % (
        sid_key, lang, task, level, attempt, len(candidates), best_of, bool(pick_meta.get('critic_ok')), elapsed), flush=True)
    _quality_finish(True, level, elapsed, {'language': lang, 'task': task, 'attempts': attempt,
                                           'candidates': len(candidates), 'best_of': best_of,
                                           'critic_ok': bool(pick_meta.get('critic_ok')),
                                           'winner': pick_meta.get('winner') or 1})
    return {'block': block, 'fp': fp, 'source': 'generated'}


def supply_card(spec: Dict[str, Any], state: Any = None, prefs: Any = None,
                on_progress: Any = None, cancel_event: Any = None) -> Optional[Dict[str, Any]]:
    """Pick an unseen curated card first, then live generation, then a seen curated card."""
    state_n = chat_learning.normalize_state(state)
    vstate = state_n.get('verify') or {}
    lang = canonical_language(spec.get('language'))
    task = spec.get('task') if spec.get('task') in TASKS else 'check'
    if not lang:
        return None
    spec = dict(spec, language=lang, task=task)
    if cancel_event is not None and cancel_event.is_set():
        return None
    target = str(spec.get('required_verdict') or '').strip().lower()
    if target not in ('sound', 'buggy') or task == 'fix':
        target = _target_verdict(vstate, task)
    if not spec.get('fresh'):
        picked = pick_curated(spec, vstate, target, ignore_exclude=False)
        if picked:
            return picked
    live = generate_live_card(spec, vstate, on_progress=on_progress, cancel_event=cancel_event)
    if live:
        return live
    if cancel_event is not None and cancel_event.is_set():
        return None
    picked = pick_curated(spec, vstate, target, ignore_exclude=False)
    if picked:
        return picked
    # Deterministic fallback: reuse an eligible curated card even if seen before.
    picked = pick_curated(spec, vstate, target, ignore_exclude=True)
    if picked:
        meta = dict(picked['block'].get('check_meta') or {})
        meta['source'] = 'fallback'
        picked['block']['check_meta'] = meta
        picked['source'] = 'fallback'
        return picked
    return None


def record_family_outcome(vstate: Any, meta: Any) -> Dict[str, Any]:
    """Update lightweight family stats from one saved check/fix outcome."""
    state = chat_learning._normalize_verify_state(vstate)
    if not isinstance(meta, dict):
        return state
    family = str(meta.get('bug_family') or '').strip().lower()
    if family not in lb.CODE_FAMILIES or family in ('none', 'unclassified', 'review_only'):
        return state
    fams = dict(state.get('families') or {})
    cur = dict(fams.get(family) or {'seen': 0, 'wrong': 0, 'fixed': 0})
    if meta.get('first_attempt'):
        cur['seen'] = min(9999, int(cur.get('seen') or 0) + 1)
        if meta.get('status') == 'wrong':
            cur['wrong'] = min(9999, int(cur.get('wrong') or 0) + 1)
    if meta.get('fix_ok'):
        cur['fixed'] = min(9999, int(cur.get('fixed') or 0) + 1)
    fams[family] = cur
    state['families'] = fams
    return state


def update_verify_state_after_card(vstate: Any, block: Dict[str, Any], source: str = '') -> Dict[str, Any]:
    state = chat_learning._normalize_verify_state(vstate)
    state['pending'] = {}
    task = block.get('task') or 'check'
    verdict = block.get('verdict') or ''
    counters = dict(state.get('counters') or {})
    counters[task] = int(counters.get(task) or 0) + 1
    if task == 'check':
        counters[verdict] = int(counters.get(verdict) or 0) + 1
    state['counters'] = counters
    fp = lb.code_review_fingerprint(block)
    fps = list(state.get('last_fps') or []) + [fp]
    state['last_fps'] = fps[-10:]
    state['last_task'] = task
    state['last_language'] = block.get('language') or state.get('last_language') or ''
    last_v = list(state.get('last_verdicts') or []) + [verdict]
    state['last_verdicts'] = last_v[-4:]
    if source == 'generated':
        # Store only a safe summary in client-visible state, never the full block.
        pool = list(state.get('pool') or []) + [{
            'fp': fp,
            'language': block.get('language') or '',
            'task': task,
            'title': str(block.get('title') or '')[:90],
            'prompt': str(block.get('prompt') or '')[:220],
        }]
        state['pool'] = pool[-4:]
    return state


# ---------------------------------------------------------------------------
# Answer-key projection and solution payloads
# ---------------------------------------------------------------------------
def _public_fix_options(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for o in (block.get('fix_options') or []):
        if not isinstance(o, dict):
            continue
        out.append({'id': o.get('id'), 'line': o.get('line'), 'replacement': o.get('replacement'),
                    'say': o.get('say') or ''})
    return out


def _public_meta(block: Dict[str, Any]) -> Dict[str, Any]:
    meta = block.get('check_meta') if isinstance(block.get('check_meta'), dict) else {}
    return {'source': meta.get('source') or 'curated', 'method': meta.get('method') or 'curated'}


def _is_locked_state(state: Any) -> bool:
    if not isinstance(state, dict):
        return False
    return (state.get('stage') in (None, 'done')) and (state.get('status') in ('solved', 'revealed')) and (
        state.get('stage') == 'done' or state.get('task') in (None, 'check') and not state.get('fix_options')
    )


def _full_public(block: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(block)
    out.pop('reference_code', None)
    out.pop('mutation', None)
    if isinstance(out.get('check_meta'), dict):
        out['check_meta'] = _public_meta(out)
    if out.get('fix_options'):
        out['fix_options'] = _public_fix_options(block)
    return out


_TRACE_SPOILER_RE = re.compile(
    r"\b(?:bug|buggy|defect|wrong|error|crash|raises|exception|off[\s\-]by[\s\-]one|past the end|should be|instead of|fix|overflow)\b",
    re.I,
)


def _sanitize_prelock_traces(trace_cases: Any) -> List[Dict[str, Any]]:
    """Keep inputs and variable states for Trace-It while withholding giveaway note text pre-lock."""
    out: List[Dict[str, Any]] = []
    for tc in (trace_cases or []):
        if not isinstance(tc, dict):
            continue
        tc_c = copy.deepcopy(tc)
        steps = tc_c.get('steps') if isinstance(tc_c.get('steps'), list) else []
        for step in steps:
            if isinstance(step, dict) and step.get('note') and _TRACE_SPOILER_RE.search(str(step['note'])):
                step['note'] = 'Inspect the state at this line.'
        out.append(tc_c)
    return out


def project_block(block: Any, state: Any = None, *, include_trace: bool = True) -> Any:
    """Return a learner-safe copy of a codereview block for the given saved state.

    Answer keys stay hidden before the judge attempt, the fix answer stays hidden
    during the fix stage, and the reference solution appears once the stage is done.
    Pass include_trace=False for blind/headless surfaces that should withhold pre-lock traces.
    """
    if not isinstance(block, dict) or block.get('type') != 'codereview':
        return block
    st = state if isinstance(state, dict) else {}
    stage = st.get('stage') or ''
    status = st.get('status') or ''
    base = {
        'type': 'codereview', 'task': block.get('task') or 'check',
        'language': block.get('language') or '', 'title': block.get('title') or '',
        'prompt': block.get('prompt') or '', 'code': block.get('code') or '',
        'difficulty': block.get('difficulty') or 'core',
        'hint': block.get('hint') or '',
        'check_meta': _public_meta(block),
    }
    if block.get('checks'):
        base['checks_count'] = len(block.get('checks') or [])
    if include_trace and block.get('trace_cases'):
        if stage == 'done' and status in ('solved', 'revealed'):
            base['trace_cases'] = copy.deepcopy(block.get('trace_cases') or [])
        else:
            base['trace_cases'] = _sanitize_prelock_traces(block.get('trace_cases'))
    if not stage:
        return base
    if stage == 'done' and status in ('solved', 'revealed'):
        return _full_public(block)
    if stage == 'fix' and status == 'solved':
        # Judge answer is known; do not reveal the canonical fix before the learner tries.
        base['explanation'] = block.get('explanation') or ''
        base['key_points'] = list(block.get('key_points') or [])
        base['hint'] = block.get('hint') or ''
        base['fix_options'] = _public_fix_options(block)
        base['fix_hints'] = list(block.get('fix_hints') or [])
        base['checks'] = copy.deepcopy(block.get('checks') or [])
        return base
    # Wrong or unsolved judge stage: public prompt/code only.
    return base


def project_blocks(blocks: Any, states: Any = None) -> Any:
    if not isinstance(blocks, list):
        return blocks
    cr = states if isinstance(states, dict) else {}
    out = []
    for idx, block in enumerate(blocks):
        if isinstance(block, dict) and block.get('type') == 'codereview':
            out.append(project_block(block, cr.get(str(idx))))
        else:
            out.append(block)
    return out


def solution_payload(block: Any, state: Any) -> Optional[Dict[str, Any]]:
    """Return answer/solution fields for a /api/code_review response."""
    if not isinstance(block, dict) or block.get('type') != 'codereview':
        return None
    st = state if isinstance(state, dict) else {}
    stage = st.get('stage') or ''
    status = st.get('status') or ''
    if stage == 'done' and status in ('solved', 'revealed'):
        out = {
            'verdict': block.get('verdict'),
            'explanation': block.get('explanation') or '',
            'key_points': list(block.get('key_points') or []),
            'fix': block.get('fix') or '',
            'fix_points': list(block.get('fix_points') or []),
            'fix_hints': list(block.get('fix_hints') or []),
            'accepted_fixes': copy.deepcopy(block.get('accepted_fixes') or []),
            'checks': copy.deepcopy(block.get('checks') or []),
            'fix_options': _public_fix_options(block),
            'bug_family': block.get('bug_family') or '',
        }
        if block.get('line') is not None:
            out['line'] = block.get('line')
            out['line_end'] = block.get('line_end') or block.get('line')
        return out
    if stage == 'fix' and status == 'solved':
        return {
            'verdict': block.get('verdict'),
            'explanation': block.get('explanation') or '',
            'key_points': list(block.get('key_points') or []),
            'fix_options': _public_fix_options(block),
            'fix_hints': list(block.get('fix_hints') or []),
            'checks': copy.deepcopy(block.get('checks') or []),
            'line': block.get('line'),
            'line_end': block.get('line_end') or block.get('line'),
            'bug_family': block.get('bug_family') or '',
        }
    return None


def fix_feedback(block: Any, state: Any) -> str:
    if not isinstance(block, dict) or not isinstance(state, dict):
        return ''
    if state.get('fix_pass') is True:
        return 'That repair matches an accepted fix.'
    if state.get('fix_reason') == 'wrong_fix' and state.get('fix_mode') == 'choice':
        cid = str(state.get('fix_choice') or '').upper()
        for o in (block.get('fix_options') or []):
            if isinstance(o, dict) and str(o.get('id') or '').upper() == cid and not o.get('correct'):
                return str(o.get('why') or '')
    if state.get('fix_reason') == 'unmatched':
        return 'Not matched to a known fix. Compare with the reference or send it for review.'
    if state.get('fix_reason') == 'partial':
        return 'Close, but this repair is not one of the accepted minimal fixes. Check the changed line.'
    if state.get('fix_reason') == 'missing':
        return 'Say the fix so it names what changes and why it works.'
    if state.get('fix_reason') == 'wrong_fix':
        return 'That repair does not meet the contract.'
    if state.get('fix_reason') == 'wrong_line':
        return 'The repair must change the root-cause line.'
    return ''


def review_pasted_code(text: Any, code: Any, language: Any, spec: Dict[str, Any],
                       cancel_event: Any = None) -> Tuple[Optional[Dict[str, Any]], str]:
    """Statically review learner-pasted code with the isolated coach and blind gate."""
    lang = canonical_language(language)
    if not lang:
        return None, 'language'
    raw_code = str(code or '').strip()
    if raw_code and _SECRET_RE.search(raw_code):
        return None, 'That snippet looks like it contains a secret or API key. Remove it before sending.'
    cleaned = lb._clean_code(raw_code, lb.MAX_CODE_LINES, lb.MAX_CODE_CHARS)
    if cleaned is None:
        return None, 'Snippet is too long for one check. Share up to 20 lines and under 2400 characters.'
    payload = {
        'language': lang,
        'code': cleaned,
        'request': str(text or '')[:400],
        'level': spec.get('level') if spec.get('level') in LEVELS else 'core',
    }
    deadline_at = time.time() + _verify_gen_budget()
    data = _coach_json('code_review_paste', payload, cancel_event=cancel_event, thinking=VERIFY_THINKING,
                       deadline_at=deadline_at)
    if not isinstance(data, dict):
        return None, 'I could not review that snippet safely right now. Try again, or pick a practice check.'
    verdict = str(data.get('verdict') or '').strip().lower()
    if verdict not in ('buggy', 'sound'):
        return None, 'This snippet looks ambiguous to grade. Try a shorter, self-contained function.'
    explanation = str(data.get('explanation') or '').strip()
    key_points = data.get('key_points') if isinstance(data.get('key_points'), list) else []
    key_points = [str(p).strip() for p in key_points if str(p or '').strip()][:4]
    if len(key_points) < 2 and explanation:
        for sentence in re.split(r'(?<=[.!?])\s+', explanation):
            s = sentence.strip()
            if s and s not in key_points:
                key_points.append(s[:160])
            if len(key_points) >= 2:
                break
    if len(key_points) < 2:
        return None, 'I could not find enough clear evidence to review this snippet. Try a shorter function.'
    prompt = str(data.get('prompt') or '').strip() or (
        'This should do what the code clearly intends. Does it meet that contract?'
    )
    title = str(data.get('title') or '').strip() or ('Your pasted %s snippet' % lang)
    checks_raw = data.get('checks') if isinstance(data.get('checks'), list) else []
    checks = []
    for c in checks_raw[:4]:
        if isinstance(c, dict) and str(c.get('input') or '').strip() and str(c.get('expected') or '').strip():
            checks.append({'input': str(c.get('input')).strip()[:120], 'expected': str(c.get('expected')).strip()[:120]})
    if not checks:
        checks = [{'input': 'sample input', 'expected': 'matches the stated contract'}]
    trace_raw = data.get('trace_cases') if isinstance(data.get('trace_cases'), list) else []
    if isinstance(data.get('trace_cases'), dict):
        trace_raw = [data.get('trace_cases')]
    raw: Dict[str, Any] = {
        'type': 'codereview', 'task': 'check', 'language': lang,
        'difficulty': spec.get('level') if spec.get('level') in LEVELS else 'core',
        'title': title[:90], 'prompt': prompt[:320], 'code': cleaned, 'verdict': verdict,
        'explanation': explanation, 'key_points': key_points,
        'hint': str(data.get('hint') or '').strip()[:220],
        'bug_family': str(data.get('bug_family') or ('none' if verdict == 'sound' else 'unclassified')).strip().lower(),
        'checks': checks,
    }
    if trace_raw:
        raw['trace_cases'] = trace_raw[:2]
    if verdict == 'buggy':
        try:
            line = int(data.get('line'))
            end = int(data.get('line_end')) if data.get('line_end') not in (None, '') else line
        except (TypeError, ValueError):
            return None, 'This snippet looks ambiguous to grade. Try a shorter, self-contained function.'
        if line <= 0:
            return None, 'This snippet looks ambiguous to grade. Try a shorter, self-contained function.'
        raw['line'] = line
        raw['line_end'] = max(line, end)
        fix = str(data.get('fix') or '').strip()
        if not fix:
            return None, 'This snippet looks ambiguous to grade. Try a shorter, self-contained function.'
        raw['fix'] = fix
    block, err = lb.normalize_study_block(raw)
    if (err or block is None) and raw.get('trace_cases'):
        fallback = dict(raw)
        fallback.pop('trace_cases', None)
        block, err = lb.normalize_study_block(fallback)
    if err or block is None:
        return None, 'I could not build a fair check for that snippet. Try a smaller function.'
    spec_v = {'language': lang, 'task': 'check', 'level': raw['difficulty']}
    ok, _reason, parsed_core = _verify_candidate(block, spec_v, cancel_event=cancel_event, deadline_at=deadline_at)
    if not ok:
        return None, 'I could not confirm a single clear defect in that snippet, so I will not grade it as a check.'
    ok_meta, _reason_meta, _parsed_meta = _verify_metadata(block, cancel_event=cancel_event, deadline_at=deadline_at)
    if not ok_meta:
        return None, 'I could not confirm the explanation and trace for that snippet, so I will not grade it as a check.'
    core_conf = str((parsed_core or {}).get('confidence') or 'high').strip().lower()
    if core_conf not in ('low', 'medium', 'high'):
        core_conf = 'high'
    block['check_meta'] = {
        'method': 'static', 'source': 'pasted', 'agreed': True,
        'confidence': core_conf, 'verifier': str((parsed_core or {}).get('_verifier') or 'pi'), 'fix_checked': False,
    }
    return {'block': block, 'fp': lb.code_review_fingerprint(block), 'source': 'pasted'}, ''


def judge_feedback(block: Any, state: Any) -> Dict[str, Any]:
    """Return learner-safe explanation coverage feedback for one saved state."""
    if not isinstance(block, dict) or not isinstance(state, dict):
        return {}
    points = block.get('key_points') if isinstance(block.get('key_points'), list) else []
    gate = lb.explain_coverage(state.get('explanation') or '', points)
    out: Dict[str, Any] = {
        'score': int(gate.get('score') or 0),
        'pass': bool(gate.get('pass')),
        'covered': list(gate.get('covered') or []),
    }
    revealed = state.get('status') in ('solved', 'revealed') or state.get('stage') in ('fix', 'done')
    if revealed:
        out['missed'] = list(gate.get('missed') or [])
    else:
        out['missed_count'] = len(gate.get('missed') or [])
    return out


def witness_payload(block: Any, state: Any) -> Optional[Dict[str, str]]:
    """Offer one authored check after a wrong judge attempt, never before one."""
    if not isinstance(block, dict) or not isinstance(state, dict):
        return None
    if int(state.get('attempts') or 0) < 1 or state.get('status') != 'wrong':
        return None
    checks = block.get('checks') if isinstance(block.get('checks'), list) else []
    for check in checks[:1]:
        if isinstance(check, dict) and check.get('input') and check.get('expected'):
            return {'input': str(check.get('input'))[:120], 'expected': str(check.get('expected'))[:120]}
    return None


def verify_state_public(state: Any) -> Dict[str, Any]:
    try:
        return chat_learning._normalize_verify_state((state or {}).get('verify') if isinstance(state, dict) else {})
    except Exception:
        return {'lang_override': '', 'level_override': '', 'last_task': 'check', 'last_language': '',
                'last_verdicts': [], 'counters': {}, 'last_fps': [], 'pool': [], 'pending': {}, 'pending_twins': []}


def validate_deck() -> List[str]:
    """Pure offline validation for the curated code verification deck (no execution)."""
    errors: List[str] = []
    try:
        raw = json.loads(_DECK_PATH.read_text(encoding='utf-8'))
    except Exception as exc:
        return ['deck unreadable: %r' % (exc,)]
    items = raw.get('cards') if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return ['deck has no cards list']
    seen_fps = set()
    langs: Dict[str, int] = {}
    for idx, item in enumerate(items):
        tag = 'card %d' % (idx + 1)
        if not isinstance(item, dict):
            errors.append(tag + ': not an object')
            continue
        block, err = lb.normalize_study_block(item)
        if err or block is None:
            errors.append(tag + ': normalize failed: ' + str(err))
            continue
        if block.get('type') != 'codereview':
            errors.append(tag + ': not a codereview block')
            continue
        lines = str(block.get('code') or '').split('\n')
        lang = block.get('language') or ''
        langs[lang] = langs.get(lang, 0) + 1
        fp = lb.code_review_fingerprint(block)
        if fp in seen_fps:
            errors.append(tag + ': duplicate fingerprint')
        seen_fps.add(fp)
        if not block.get('checks'):
            errors.append(tag + ': missing witness checks')
        traces = block.get('trace_cases') or []
        if not traces:
            errors.append(tag + ': missing trace_cases')
        else:
            for ti, trace in enumerate(traces):
                steps = trace.get('steps') or []
                if not steps:
                    errors.append(tag + ': trace %d has no steps' % ti)
                step_lines = set()
                for step in steps:
                    ln = int(step.get('line') or 0)
                    step_lines.add(ln)
                    if ln < 1 or ln > len(lines):
                        errors.append(tag + ': trace %d references line %d outside code' % (ti, ln))
                    if not (step.get('vars') or step.get('note')):
                        errors.append(tag + ': trace %d step has no vars or note' % ti)
                if block.get('verdict') == 'buggy' and int(block.get('line') or 0) not in step_lines:
                    errors.append(tag + ': buggy trace never visits the buggy line')
        if block.get('verdict') == 'sound':
            if block.get('line') or block.get('line_end') or block.get('fix'):
                errors.append(tag + ': sound card has bug/fix fields')
            if block.get('task') == 'fix':
                errors.append(tag + ': sound card cannot be task fix')
        else:
            line = int(block.get('line') or 0)
            if not (1 <= line <= len(lines)):
                errors.append(tag + ': buggy line out of range')
            if not block.get('fix'):
                errors.append(tag + ': buggy card missing canonical fix')
            if block.get('task') == 'fix':
                opts = block.get('fix_options') or []
                if not (3 <= len(opts) <= 4):
                    errors.append(tag + ': fix task needs 3-4 options')
                correct = [o for o in opts if isinstance(o, dict) and o.get('correct') is True]
                if len(correct) != 1:
                    errors.append(tag + ': fix task needs exactly one correct option')
                accepted = block.get('accepted_fixes') or []
                if not accepted:
                    errors.append(tag + ': fix task missing accepted_fixes')
                if not block.get('fix_points'):
                    errors.append(tag + ': fix task missing fix_points')
        mutation = item.get('mutation')
        ref = item.get('reference_code')
        if isinstance(mutation, dict) and isinstance(ref, str) and ref.strip():
            ref_lines = ref.split('\n')
            try:
                mline = int(mutation.get('line'))
            except (TypeError, ValueError):
                mline = 0
            src = str(mutation.get('from') or '')
            dst = str(mutation.get('to') or '')
            if not (1 <= mline <= len(ref_lines)):
                errors.append(tag + ': mutation line out of range')
            elif src and ref_lines[mline - 1].count(src) == 1:
                mutant = list(ref_lines)
                mutant[mline - 1] = ref_lines[mline - 1].replace(src, dst, 1)
                if '\n'.join(mutant) != block.get('code'):
                    errors.append(tag + ': mutation replay does not match card code')
                if str(block.get('fix') or '').strip() != ref_lines[mline - 1].strip():
                    errors.append(tag + ': canonical fix is not the reference line')
            else:
                errors.append(tag + ': mutation from text must appear once on reference line')
        meta = block.get('check_meta') or {}
        if meta.get('source') != 'curated':
            errors.append(tag + ': check_meta source must be curated')
    if len(items) < 15:
        errors.append('deck too small: %d cards' % len(items))
    for lang in ('Python', 'JavaScript', 'SQL'):
        if langs.get(lang, 0) < 4:
            errors.append('deck needs at least 4 %s cards' % lang)
    return errors
