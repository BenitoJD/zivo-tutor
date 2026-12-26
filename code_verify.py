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
import random
import re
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
    explicit_lang, unsupported = detect_language(raw_text)
    if vp is None:
        intent = bool(_INTENT_RE.search(raw_text)) or (bool(explicit_lang) and bool(_CODE_WORDS_RE.search(raw_text)))
        if not intent:
            return None
    prefs_n = chat_learning.normalize_prefs(prefs)
    code_prefs = prefs_n.get('code') or {}
    state_n = chat_learning.normalize_state(state)
    vstate = state_n.get('verify') or {}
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
    if unsupported and not explicit_lang:
        return {'intent': True, 'language': '', 'task': task, 'level': level,
                'family': '', 'fresh': False, 'again': False,
                'unsupported': unsupported, 'ask_language': True}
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
        family = ''
    return {
        'intent': True,
        'language': language,
        'task': task,
        'level': level,
        'family': family,
        'fresh': bool(vs_payload.get('fresh')),
        'again': bool(vs_payload.get('again') or re.search(r'\b(another|next|again)\b', low_text)),
        'unsupported': '',
        'ask_language': not bool(language),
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
                         'confidence': 'high', 'verifier': 'curated', 'v': 1,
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


def _coach_json(kind: str, payload: Dict[str, Any], timeout: float = 20.0,
                cancel_event: Any = None) -> Optional[Dict[str, Any]]:
    try:
        import tutor_harness
        setter = getattr(tutor_harness, 'set_learning_coach_system_prompt', None)
        if callable(setter):
            try:
                setter(getattr(chat_learning, 'LEARNING_COACH_SYSTEM', ''))
            except Exception:
                pass
        runner = getattr(tutor_harness, 'run_learning_coach', None)
        if not callable(runner):
            return None
        prompt = chat_learning.coach_prompt(kind, payload)
        kwargs: Dict[str, Any] = {'thinking': 'low', 'timeout': timeout}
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


def _single_line_fragment(value: Any, limit: int = 240) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.replace('\r', '').replace('\n', ' ').strip()
    if not s or len(s) > limit:
        return None
    return s


def apply_author_payload(data: Any, spec: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """Turn one author coach payload into a normalized v2 codereview block."""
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
    if len(checks) < 2:
        return None, 'author needs at least two witness checks'
    hint = str(data.get('hint') or '').strip()
    bug_family = str(data.get('bug_family') or '').strip().lower()
    if verdict == 'sound' and not bug_family:
        bug_family = 'none'
    if task == 'fix' and bug_family in ('review_only', 'none', 'legacy_unknown', ''):
        return None, 'fix task needs a concrete bug family'
    raw: Dict[str, Any] = {
        'type': 'codereview', 'v': 2, 'task': task, 'language': lang,
        'difficulty': level, 'title': title, 'prompt': prompt, 'verdict': verdict,
        'explanation': explanation, 'key_points': key_points, 'hint': hint,
        'bug_family': bug_family or 'legacy_unknown', 'checks': checks,
    }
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
        dst = str(mutation.get('to') if mutation.get('to') is not None else '').replace('\r', '').replace('\n', '')
        if src is None or not src or len(dst) > 240 or src == dst:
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
            try:
                oline = int(item.get('line'))
            except (TypeError, ValueError):
                return None, 'fix option line invalid'
            repl = _single_line_fragment(item.get('replacement'))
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
            repl = _single_line_fragment(item.get('replacement'))
            if repl is None:
                continue
            try:
                aline = int(item.get('line'))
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
    if err or block is None:
        return None, err or 'normalization failed'
    if block.get('language') != canonical_language(spec.get('language')) or (block.get('task') or 'check') != (spec.get('task') or 'check'):
        return None, 'normalized card drifted from request'
    return block, ''


def _verify_candidate(block: Dict[str, Any], spec: Dict[str, Any], cancel_event: Any = None) -> Tuple[bool, str, Dict[str, Any]]:
    payload: Dict[str, Any] = {
        'language': block.get('language'),
        'task': block.get('task') or 'check',
        'prompt': block.get('prompt'),
        'code': block.get('code'),
        'checks': block.get('checks') or [],
    }
    if (block.get('task') or 'check') == 'fix':
        payload['fix_options'] = [
            {'id': o.get('id'), 'line': o.get('line'), 'replacement': o.get('replacement'), 'say': o.get('say')}
            for o in (block.get('fix_options') or []) if isinstance(o, dict)
        ]
        payload['fix_points'] = block.get('fix_points') or []
    parsed = _coach_json('code_verify', payload, timeout=15.0, cancel_event=cancel_event)
    if not isinstance(parsed, dict):
        return False, 'verifier returned no JSON', {}
    verdict = str(parsed.get('verdict') or '').strip().lower()
    confidence = str(parsed.get('confidence') or '').strip().lower()
    ambiguity = str(parsed.get('ambiguity_reason') or '').strip()
    if confidence not in ('medium', 'high'):
        return False, 'low verifier confidence', parsed
    if ambiguity:
        return False, 'ambiguous: ' + ambiguity[:120], parsed
    if verdict not in ('sound', 'buggy'):
        return False, 'verifier uncertain', parsed
    expected = block.get('verdict')
    if verdict != expected:
        return False, 'verifier disagrees on verdict (%s vs %s)' % (verdict, expected), parsed
    if expected == 'buggy':
        try:
            vline = int(parsed.get('line'))
        except (TypeError, ValueError):
            return False, 'verifier missing line', parsed
        try:
            vend = int(parsed.get('line_end')) if parsed.get('line_end') not in (None, '') else vline
        except (TypeError, ValueError):
            vend = vline
        if vend == 0:
            vend = vline
        if vline != int(block.get('line')) or vend != int(block.get('line_end') or block.get('line')):
            return False, 'verifier line disagrees', parsed
    else:
        try:
            vline = int(parsed.get('line') or 0)
        except (TypeError, ValueError):
            vline = 0
        if vline:
            return False, 'verifier marked a line on sound code', parsed
    if (block.get('task') or 'check') == 'fix':
        if parsed.get('fixes_ok') is not True or parsed.get('distractors_ok') is not True or parsed.get('why_points_ok') is not True:
            return False, 'verifier rejected a fix option or why point', parsed
    return True, '', parsed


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
        if not block:
            continue
        summary = {
            'title': str(block.get('title') or '')[:90],
            'prompt': str(block.get('prompt') or '')[:220],
            'verdict': str(block.get('verdict') or ''),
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
    target_verdict = _target_verdict(vstate, task)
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
    attempt = 0
    last_reason = ''
    while attempt < (2 if allow_repair else 1):
        if cancel_event is not None and cancel_event.is_set():
            return None
        attempt += 1
        request = copy.deepcopy(payload)
        if last_reason:
            request['repair_note'] = 'Previous attempt rejected: ' + last_reason[:200] + '. Fix it and return a fresh valid payload.'
        _progress_safe(on_progress, 'code_gen')
        data = _coach_json('code_generate', request, timeout=20.0, cancel_event=cancel_event)
        if not isinstance(data, dict):
            last_reason = 'author unavailable or malformed'
            continue
        if cancel_event is not None and cancel_event.is_set():
            return None
        block, err = apply_author_payload(data, {'language': lang, 'task': task, 'level': level,
                                                 'required_verdict': target_verdict, 'family': spec.get('family') or ''})
        if err or block is None:
            last_reason = err or 'invalid payload'
            continue
        fp_try = lb.code_review_fingerprint(block)
        if fp_try in set(vstate.get('last_fps') or []):
            last_reason = 'duplicate of a recent card'
            continue
        if _norm_recent_text(block.get('prompt')) in recent_prompts:
            last_reason = 'repeats a recent prompt'
            continue
        _progress_safe(on_progress, 'code_verify')
        ok, reason, _parsed = _verify_candidate(block, spec, cancel_event=cancel_event)
        if not ok:
            last_reason = reason or 'verifier rejected'
            continue
        meta = block.get('check_meta') if isinstance(block.get('check_meta'), dict) else {}
        meta.update({'source': 'generated', 'method': 'static', 'agreed': True,
                     'confidence': 'high', 'verifier': 'pi', 'v': 1,
                     'fix_checked': task == 'fix'})
        block['check_meta'] = meta
        _LIVE_ATTEMPTS[sid_key] = _LIVE_ATTEMPTS.get(sid_key, 0) + 1
        return {'block': block, 'fp': fp_try, 'source': 'generated'}
    print('[code_verify] live generation rejected session=%s lang=%s task=%s reason=%s' % (
        sid_key, lang, task, last_reason[:160]), flush=True)
    return None


def supply_card(spec: Dict[str, Any], state: Any = None, prefs: Any = None,
                on_progress: Any = None, cancel_event: Any = None) -> Optional[Dict[str, Any]]:
    """Generate a fresh card in real time first; curated deck is the fallback only."""
    state_n = chat_learning.normalize_state(state)
    vstate = state_n.get('verify') or {}
    lang = canonical_language(spec.get('language'))
    task = spec.get('task') if spec.get('task') in TASKS else 'check'
    if not lang:
        return None
    spec = dict(spec, language=lang, task=task)
    live = generate_live_card(spec, vstate, on_progress=on_progress, cancel_event=cancel_event)
    if live:
        return live
    if cancel_event is not None and cancel_event.is_set():
        return None
    target = _target_verdict(vstate, task)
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


def update_verify_state_after_card(vstate: Any, block: Dict[str, Any], source: str = '') -> Dict[str, Any]:
    state = chat_learning._normalize_verify_state(vstate)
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
        pool = list(state.get('pool') or []) + [{'fp': fp, 'block': copy.deepcopy(block), 'v': 1}]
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


def project_block(block: Any, state: Any = None) -> Any:
    """Return a learner-safe copy of a codereview block for the given saved state.

    Legacy blocks are returned untouched. V2 blocks hide answer keys before the
    judge attempt, keep the fix answer hidden during the fix stage, and only
    expose the reference solution once the stage is done.
    """
    if not isinstance(block, dict) or block.get('type') != 'codereview' or not lb._is_v2_codereview(block):
        return block
    st = state if isinstance(state, dict) else {}
    stage = st.get('stage') or ''
    status = st.get('status') or ''
    base = {
        'type': 'codereview', 'v': 2, 'task': block.get('task') or 'check',
        'language': block.get('language') or '', 'title': block.get('title') or '',
        'prompt': block.get('prompt') or '', 'code': block.get('code') or '',
        'difficulty': block.get('difficulty') or 'core',
        'hint': block.get('hint') or '',
        'check_meta': _public_meta(block),
    }
    if block.get('checks'):
        base['checks_count'] = len(block.get('checks') or [])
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
        if isinstance(block, dict) and block.get('type') == 'codereview' and lb._is_v2_codereview(block):
            out.append(project_block(block, cr.get(str(idx))))
        else:
            out.append(block)
    return out


def solution_payload(block: Any, state: Any) -> Optional[Dict[str, Any]]:
    """Return answer/solution fields for a /api/code_review response."""
    if not isinstance(block, dict) or block.get('type') != 'codereview' or not lb._is_v2_codereview(block):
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


def verify_state_public(state: Any) -> Dict[str, Any]:
    try:
        return chat_learning._normalize_verify_state((state or {}).get('verify') if isinstance(state, dict) else {})
    except Exception:
        return {'lang_override': '', 'level_override': '', 'last_task': 'check', 'last_language': '',
                'last_verdicts': [], 'counters': {}, 'last_fps': [], 'pool': [], 'pending_twins': []}
