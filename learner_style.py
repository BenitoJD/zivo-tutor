#!/usr/bin/env python3
"""Cache-safe personalization: How I learn style profile, personas and goal spaces.

Pure stdlib module imported by history_db (validation whitelists) and tutor_app
(context injection). Default/empty values emit nothing so existing prompts stay
byte-identical and the static Pi system prefix/cache stays untouched.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

STYLE_FIELDS = ('reading_level', 'explanation_style', 'tone', 'answer_length', 'diagram_style')
STYLE_CHOICES: Dict[str, tuple] = {
    'reading_level': ('simple', 'standard', 'expert'),
    'explanation_style': ('analogy', 'steps', 'direct', 'exam', 'socratic', 'zoomout'),
    'tone': ('warm', 'neutral', 'playful', 'direct'),
    'answer_length': ('brief', 'full'),
    'diagram_style': ('clean', 'cartoon'),
}
STYLE_LABELS = {
    'reading_level': {'simple': 'Simple', 'standard': 'Standard', 'expert': 'Expert'},
    'explanation_style': {'analogy': 'Analogy first', 'steps': 'Step by step', 'direct': 'Direct', 'exam': 'Exam-focused', 'socratic': 'Socratic', 'zoomout': 'Zoom out'},
    'tone': {'warm': 'Warm', 'neutral': 'Neutral', 'playful': 'Playful', 'direct': 'Direct'},
    'answer_length': {'brief': 'Brief', 'full': 'Full'},
    'diagram_style': {'clean': 'Clean', 'cartoon': 'Cartoon'},
}

PERSONAS: Dict[str, Dict[str, str]] = {
    'default': {
        'label': 'Default Zivo',
        'note': '',
    },
    'socratic': {
        'label': 'Socratic guide',
        'note': 'Teaching mode: Socratic guide. Ask one focused question at a time to draw out the learner\'s reasoning before giving the full answer; keep explanations short and let the learner do the thinking.',
    },
    'exam': {
        'label': 'Exam coach',
        'note': 'Teaching mode: Exam coach. Emphasize precise definitions, likely exam traps, concise model answers and quick checks in exam style; keep the tone calm and never add time pressure.',
    },
    'simple': {
        'label': 'Plain-language tutor',
        'note': 'Teaching mode: Plain-language tutor. Use the simplest everyday words, short sentences and one concrete example before any technical term; define each term you introduce.',
    },
    'teachback': {
        'label': 'Teach-back partner',
        'note': 'Teaching mode: Teach-back partner. After a short explanation, invite the learner to explain the idea back in their own words, then gently fill any gaps and check again.',
    },
}
PERSONA_KEYS = tuple(PERSONAS.keys())

MAX_GOAL_SPACES = 20
GOAL_NAME_LIMIT = 80
GOAL_DESC_LIMIT = 400

UI_LANGUAGES = ('en', 'hi', 'mr', 'es', 'ar')
RTL_LANGUAGES = ('ar', 'he', 'fa', 'ur', 'yi', 'ps', 'sd', 'dv')
LANGUAGE_LEVELS = ('beginner', 'intermediate', 'advanced')
VOICE_LANGUAGES = ('en', 'hi', 'mr', 'es')

# ── Personalization preferences (reading comfort, calm mode, locale/timezone) ─
READING_SIZES = ('sm', 'md', 'lg', 'xl')
READING_LINE_HEIGHTS = ('compact', 'normal', 'relaxed', 'loose')
READING_LETTER_SPACINGS = ('normal', 'wide', 'wider')
READING_WORD_SPACINGS = ('normal', 'wide')
READING_MEASURES = ('narrow', 'standard', 'wide')
READING_FONTS = ('ui', 'serif', 'legible')
REDUCE_MOTION_VALUES = ('system', 'on', 'off')
LOCALES = ('en', 'en-IN', 'en-US', 'hi-IN', 'mr-IN', 'es-ES', 'es-MX', 'ar')
_LOCALE_BY_LOWER = {loc.lower(): loc for loc in LOCALES}
PERSONALIZATION_PREF_KEYS = (
    'reading_size', 'reading_line_height', 'reading_letter_spacing', 'reading_word_spacing',
    'reading_measure', 'reading_font', 'reading_contrast', 'reduce_motion', 'timezone', 'locale',
)
_TIMEZONE_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_+\-/]{0,63}$')


def _clean_pref_choice(field: str, value: Any, choices: tuple) -> str:
    if value is None or value == '':
        return ''
    if not isinstance(value, str):
        raise ValueError('%s must be a string' % field)
    raw = value.strip().lower()
    if not raw:
        return ''
    if raw not in choices:
        raise ValueError('%s must be one of: %s' % (field, ', '.join(choices)))
    return raw


def clean_reading_size(value: Any) -> str:
    return _clean_pref_choice('reading_size', value, READING_SIZES)


def clean_reading_line_height(value: Any) -> str:
    return _clean_pref_choice('reading_line_height', value, READING_LINE_HEIGHTS)


def clean_reading_letter_spacing(value: Any) -> str:
    return _clean_pref_choice('reading_letter_spacing', value, READING_LETTER_SPACINGS)


def clean_reading_word_spacing(value: Any) -> str:
    return _clean_pref_choice('reading_word_spacing', value, READING_WORD_SPACINGS)


def clean_reading_measure(value: Any) -> str:
    return _clean_pref_choice('reading_measure', value, READING_MEASURES)


def clean_reading_font(value: Any) -> str:
    return _clean_pref_choice('reading_font', value, READING_FONTS)


def clean_reading_contrast(value: Any) -> bool:
    if value is None or value == '':
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in ('1', 'true', 'on', 'yes'):
            return True
        if raw in ('0', 'false', 'off', 'no', ''):
            return False
    raise ValueError('reading_contrast must be a boolean')


def clean_reduce_motion(value: Any) -> str:
    return _clean_pref_choice('reduce_motion', value, REDUCE_MOTION_VALUES)


def clean_timezone(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError('timezone must be an IANA timezone name')
    raw = value.strip()
    if not raw:
        raise ValueError('timezone is required')
    if len(raw) > 64:
        raise ValueError('timezone must be at most 64 characters')
    if not _TIMEZONE_RE.fullmatch(raw) or '..' in raw or '//' in raw:
        raise ValueError('timezone must be an IANA timezone name')
    try:
        ZoneInfo(raw)
    except Exception:
        raise ValueError('unknown timezone: %s' % raw[:64])
    return raw


def clean_locale(value: Any) -> str:
    if value is None or value == '':
        return ''
    if not isinstance(value, str):
        raise ValueError('locale must be a string')
    raw = value.strip()
    if not raw:
        return ''
    canon = _LOCALE_BY_LOWER.get(raw.lower())
    if not canon:
        raise ValueError('locale must be one of: %s' % ', '.join(LOCALES))
    return canon


_PERSONALIZATION_CLEANERS = {
    'reading_size': clean_reading_size,
    'reading_line_height': clean_reading_line_height,
    'reading_letter_spacing': clean_reading_letter_spacing,
    'reading_word_spacing': clean_reading_word_spacing,
    'reading_measure': clean_reading_measure,
    'reading_font': clean_reading_font,
    'reading_contrast': clean_reading_contrast,
    'reduce_motion': clean_reduce_motion,
    'timezone': clean_timezone,
    'locale': clean_locale,
}


def clean_personalization_prefs(raw: Any, current: Any = None) -> Dict[str, Any]:
    """Clean the personalization prefs, omitting invalid values instead of raising.

    Returns only valid personalization keys. Valid values from ``current`` are kept;
    a valid key in ``raw`` overrides them (an empty string clears an enum choice).
    Invalid values in ``raw`` are ignored so the existing value is never wiped.
    """
    out: Dict[str, Any] = {}
    if isinstance(current, dict):
        for key in PERSONALIZATION_PREF_KEYS:
            if key in current:
                try:
                    out[key] = _PERSONALIZATION_CLEANERS[key](current[key])
                except (ValueError, TypeError):
                    continue
    if raw is None:
        return out
    if not isinstance(raw, dict):
        raise ValueError('prefs must be an object')
    for key in PERSONALIZATION_PREF_KEYS:
        if key in raw:
            try:
                out[key] = _PERSONALIZATION_CLEANERS[key](raw[key])
            except (ValueError, TypeError):
                continue
    return out


# ── Language and timezone helpers ────────────────────────────────────────────
LANGUAGE_CODES = ('en', 'es', 'hi', 'mr', 'ar')
_LANGUAGE_NAMES = {
    'en': 'en', 'eng': 'en', 'english': 'en',
    'es': 'es', 'spa': 'es', 'spanish': 'es', 'espanol': 'es', 'español': 'es', 'castellano': 'es',
    'hi': 'hi', 'hin': 'hi', 'hindi': 'hi', 'हिंदी': 'hi', 'हिन्दी': 'hi',
    'mr': 'mr', 'mar': 'mr', 'marathi': 'mr', 'मराठी': 'mr',
    'ar': 'ar', 'ara': 'ar', 'arabic': 'ar', 'العربية': 'ar',
}


def language_code_map() -> Dict[str, str]:
    """Mapping of language codes, English names and native names to ASR/voice codes."""
    return dict(_LANGUAGE_NAMES)


def _fold_latin(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))


def target_language_code(value: Any, default: str = 'en') -> str:
    """Map a profile (or target language string/label) to one of en/es/hi/mr/ar."""
    if isinstance(value, dict):
        raw_val = value.get('target_language')
        if not raw_val:
            prefs = value.get('prefs') if isinstance(value.get('prefs'), dict) else {}
            raw_val = prefs.get('target_language')
        value = raw_val or ''
    raw = re.sub(r'\s+', ' ', str(value or '').strip().lower())
    if not raw:
        return default
    if raw in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[raw]
    folded = _fold_latin(raw)
    if folded in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[folded]
    for sep in ('-', '_', '/', ',', '(', ' '):
        head = folded.split(sep, 1)[0].strip()
        if head in _LANGUAGE_NAMES:
            return _LANGUAGE_NAMES[head]
    if raw in LANGUAGE_CODES:
        return raw
    return default


def learner_tz(prefs: Any = None):
    """Return the learner's ZoneInfo timezone from prefs, or UTC when unset/invalid."""
    raw: Any = None
    if isinstance(prefs, str):
        raw = prefs
    elif isinstance(prefs, dict):
        raw = prefs.get('timezone')
        if not raw:
            inner = prefs.get('prefs')
            if isinstance(inner, dict):
                raw = inner.get('timezone')
    if raw:
        try:
            return ZoneInfo(clean_timezone(raw))
        except Exception:
            pass
    return timezone.utc


def clean_ui_language(value: Any) -> str:
    if value is None or value == '':
        return 'en'
    if not isinstance(value, str):
        raise ValueError('ui_language must be a string')
    code = value.strip().lower()
    if code not in UI_LANGUAGES:
        raise ValueError('ui_language must be one of: %s' % ', '.join(UI_LANGUAGES))
    return code


def clean_target_language(value: Any) -> str:
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('target_language must be a string')
    raw = re.sub(r'[<>]', '', value)
    raw = re.sub(r'\s+', ' ', raw).strip()[:60]
    return raw


def clean_language_level(value: Any) -> str:
    if value is None or value == '':
        return 'beginner'
    if not isinstance(value, str):
        raise ValueError('language_level must be a string')
    raw = value.strip().lower()
    if raw not in LANGUAGE_LEVELS:
        raise ValueError('language_level must be one of: %s' % ', '.join(LANGUAGE_LEVELS))
    return raw


def clean_voice_language(value: Any) -> str:
    if value is None or value == '':
        return 'en'
    if not isinstance(value, str):
        raise ValueError('voice_language must be a string')
    code = value.strip().lower()
    if code not in VOICE_LANGUAGES:
        raise ValueError('voice_language must be one of: %s' % ', '.join(VOICE_LANGUAGES))
    return code


def language_mode_note(profile: Any) -> str:
    """Cache-safe per-turn note for optional language-practice mode (empty when off)."""
    if not isinstance(profile, dict):
        return ''
    target = str(profile.get('target_language') or '').strip()[:60]
    if not target:
        return ''
    level = str(profile.get('language_level') or 'beginner').strip().lower()
    if level not in LANGUAGE_LEVELS:
        level = 'beginner'
    return (
        'Language practice mode: help the learner practise %(t)s at %(l)s level. Use short %(t)s prompts, '
        'examples and one grammar drill when it fits; gently correct mistakes and add a brief grammar note and '
        'an English gloss. Keep spoken replies English-friendly for English TTS (put short %(t)s phrases in quotes), '
        'and still follow the study-block format when useful.'
    ) % {'t': target, 'l': level}


def clean_style_value(field: str, value: Any) -> str:
    """Validate one style choice. Empty string clears the preference."""
    if field not in STYLE_CHOICES:
        raise ValueError('unknown learning style field')
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('%s must be a string' % field)
    raw = value.strip().lower()
    if not raw:
        return ''
    if raw not in STYLE_CHOICES[field]:
        raise ValueError('%s must be one of: %s' % (field, ', '.join(STYLE_CHOICES[field])))
    return raw


def clean_persona(value: Any) -> str:
    if value is None:
        return 'default'
    if not isinstance(value, str):
        raise ValueError('persona must be a string')
    raw = value.strip().lower()
    if not raw:
        return 'default'
    if raw not in PERSONAS:
        raise ValueError('persona must be one of: %s' % ', '.join(PERSONA_KEYS))
    return raw


def persona_label(key: Any) -> str:
    try:
        p = clean_persona(key)
    except ValueError:
        p = 'default'
    return PERSONAS[p]['label']


def persona_note(key: Any) -> str:
    try:
        p = clean_persona(key)
    except ValueError:
        p = 'default'
    return PERSONAS[p]['note']


def style_note(profile: Any) -> str:
    """One compact imperative sentence for the How I learn settings, or empty when all defaults."""
    if not isinstance(profile, dict):
        return ''
    parts: List[str] = []
    rl = str(profile.get('reading_level') or '').strip().lower()
    if rl == 'simple':
        parts.append('use simple everyday words and short sentences')
    elif rl == 'expert':
        parts.append('use precise expert terminology without over-explaining basics')
    elif rl == 'standard':
        parts.append('use clear standard explanations')
    es = str(profile.get('explanation_style') or '').strip().lower()
    if es == 'analogy':
        parts.append('lead with a concrete analogy')
    elif es == 'steps':
        parts.append('break ideas into numbered steps')
    elif es == 'direct':
        parts.append('get to the point directly')
    elif es == 'exam':
        parts.append('highlight definitions, likely exam traps and concise model answers')
    elif es == 'socratic':
        parts.append('ask a guiding question before giving the full answer')
    elif es == 'zoomout':
        parts.append('close answers with a zoom-out bridge: small unit rule, explicit analogy to a larger system (even cosmic) in the short caption or compare/mindmap block, where it breaks, then one brainstorm question in the caption, not a quiz')
    tone = str(profile.get('tone') or '').strip().lower()
    if tone == 'warm':
        parts.append('keep a warm encouraging tone')
    elif tone == 'neutral':
        parts.append('keep a calm neutral tone')
    elif tone == 'playful':
        parts.append('keep a light playful tone')
    elif tone == 'direct':
        parts.append('keep a direct concise tone')
    al = str(profile.get('answer_length') or '').strip().lower()
    if al == 'brief':
        parts.append('keep answers brief (a few short paragraphs)')
    elif al == 'full':
        parts.append('give full explanations with a worked example when useful')
    if not parts:
        return ''
    note = 'How I learn: ' + '; '.join(parts) + '. These preferences shape style only and never override accuracy, attached documents, citations or the learning block format.'
    return note[:520]


def goal_space_note(space: Any) -> str:
    if not isinstance(space, dict):
        return ''
    name = str(space.get('name') or '').strip().replace('\n', ' ')[:GOAL_NAME_LIMIT]
    if not name:
        return ''
    desc = str(space.get('description') or '').strip().replace('\n', ' ')[:200]
    target = str(space.get('target_date') or '').strip()[:20]
    bits = ['Goal space: ' + name]
    if desc:
        bits.append(desc)
    if target:
        bits.append('target date ' + target)
    note = ' - '.join([bits[0], ', '.join(bits[1:])]) if len(bits) > 1 else bits[0]
    current_txt = ''
    next_txt = ''
    cov = space.get('coverage') if isinstance(space.get('coverage'), dict) else None
    if cov:
        cur = cov.get('current')
        nxt = cov.get('next')
        current_txt = str((cur or {}).get('title') if isinstance(cur, dict) else (cur or '')).strip()
        next_txt = str((nxt or {}).get('title') if isinstance(nxt, dict) else (nxt or '')).strip()
    if not current_txt:
        current_txt = str(space.get('current_topic') or '').strip()
    if not next_txt:
        next_txt = str(space.get('next_topic') or '').strip()
    if current_txt or next_txt:
        focus_bits = []
        if current_txt:
            focus_bits.append('current focus ' + re.sub(r'\s+', ' ', current_txt)[:100])
        if next_txt:
            focus_bits.append('next uncovered topic ' + re.sub(r'\s+', ' ', next_txt)[:100])
        return (note + '. ' + '; '.join(focus_bits) + '. Tie examples and practice back to this goal when relevant.')[:560]
    return (note + '. Tie examples and practice back to this goal when relevant.')[:420]


def diagram_style_note(profile: Any) -> str:
    """Cache-safe note when the learner wants cartoon diagrams in Tutor replies."""
    if not isinstance(profile, dict):
        return ''
    style = str(profile.get('diagram_style') or '').strip().lower()
    if style != 'cartoon':
        return ''
    return (
        'Diagram style: cartoon. When a picture or diagram would help, include a DIAGRAM block '
        'in the same reply with a simple rough idea; the illustrator turns it into a friendly, '
        'kid-friendly cartoon storybook illustration with short everyday labels. Keep the spoken '
        'caption simple and self-contained, and never mention the diagram or picture in speech.'
    )


def build_style_context(profile: Any, persona: Any = None, goal_space: Any = None) -> List[str]:
    """Lines to append inside the per-turn Learner context block (empty when defaults)."""
    out: List[str] = []
    sn = style_note(profile)
    if sn:
        out.append(sn)
    dn = diagram_style_note(profile)
    if dn:
        out.append(dn)
    pn = persona_note(persona)
    if pn:
        out.append(pn)
    gn = goal_space_note(goal_space)
    if gn:
        out.append(gn)
    ln = language_mode_note(profile)
    if ln:
        out.append(ln)
    return out
