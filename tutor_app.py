#!/usr/bin/env python3
import os, sys, json, time, glob, io, base64, subprocess, tempfile, threading, uuid, re, math, hashlib, secrets, html as html_lib, queue, gzip
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote, quote
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
import numpy as np, soundfile as sf

ROOT = Path(__file__).resolve().parent
import keep_learning
import chat_learning
import companion
from learning_blocks import block_instructions, ensure_followups, parse_blocks_with_issues, shuffle_quiz_options, strip_long_dashes, repair_dangling_visual_references, split_sql_refs as split_block_sql_refs
from file_ingest import MAX_UPLOAD_BYTES as INGEST_MAX_UPLOAD_BYTES
from diagram_harness import generate_diagram, has_diagram_marker, pi_available, pi_cache_snapshot, clear_diagram_cache
from tutor_harness import (run_tutor_turn, set_system_prompt, pi_tutor_available, prune_tutor_sessions,
                           pi_session_exists, delete_pi_session, TUTOR_SESSION_TTL, TUTOR_WORK,
                           compaction_settings, run_writing_review, set_writing_system_prompt,
                           pi_writing_available, set_hint_system_prompt, set_quiz_pack_system_prompt,
                           run_hint_coach, run_quiz_pack, pi_hint_available, pi_quiz_pack_available,
                           delete_all_pi_sessions, work_residue_report, purge_work_residue,
                           is_context_overflow_error, warm_pool_status, evict_warm_for_schema, prewarm_tutor_session,
                           set_reading_system_prompt, pi_reading_available, run_reading_coach,
                           set_whiteboard_system_prompt, pi_whiteboard_available, run_whiteboard_coach,
                           set_selection_system_prompt, pi_selection_available, run_selection_action,
                           set_notes_system_prompt, pi_notes_available, run_notes_architect,
                           set_diagrams_system_prompt, pi_diagrams_available, run_diagram_architect,
                           set_audiobook_system_prompt, pi_audiobook_available, run_audiobook_architect,
                           set_audiobook_cleanup_system_prompt, pi_audiobook_cleanup_available,
                           run_audiobook_cleaner,
                           set_learning_coach_system_prompt, run_learning_coach,
                           set_mnemonic_system_prompt, pi_mnemonic_available, run_mnemonic_weaver,
                           set_mcq_studio_system_prompt, set_mcq_repair_system_prompt,
                           set_mcq_review_system_prompt, set_mcq_coach_system_prompt)
from doc_retrieval import build_document_context as build_doc_context, DEFAULT_CONTEXT_BUDGET as DOC_CONTEXT_BUDGET
import catalog_repair
import history_db
import writing_coach
import remediation
import practice_blocks
import quiz_packs as quiz_packs_mod
import prep_coach
import tts_cache
import habits
import speech_packs
import translit
import vocab
import event_hub
import sql_playground
import speakable
import voice_quiz
import reading_coach
import whiteboard_coach
import dictation_vocab
import dictation_vocab as dict_vocab_mod
import recap
import selection_actions
import notes_studio
import number_memory
import diagrams_studio
import audiobooks
import audiobooks_surface
import tool_surfaces
import lecture_ingest
import feed_fetch
import progress_report
import learner_style
import study_kit
import backup_kit
import voice_commands
import local_asr
import local_tts
import speech_timing
import llm_models
import llm_usage
import flags
import google_auth
import job_service
import studio_jobs
import mcq_studio
import mcq_jobs
import mcq_surface
import mcq_explainers
import notes_surface
import tenant
import feature_routes
import doc_retrieval
import source_ingest

llm_models.set_prefs_loader(
    lambda schema: history_db._tenant_profile_prefs(schema) if hasattr(history_db, '_tenant_profile_prefs') else {}
)
HOST = (os.environ.get('ZIVO_HOST') or '127.0.0.1').strip() or '127.0.0.1'
PORT = int(os.environ.get('PORT', '8787'))


def _allowed_host_names():
    """Hostnames allowed through the DNS-rebinding/Host guard (loopback + configured public hosts)."""
    names = {'localhost', '127.0.0.1', '::1'}
    for item in str(os.environ.get('ZIVO_ALLOWED_HOSTS') or '').split(','):
        item = item.strip().lower()
        if not item:
            continue
        if '://' in item:
            try:
                item = (urlparse(item).hostname or '').strip().lower()
            except Exception:
                item = ''
        elif item.startswith('['):
            item = item[1:].split(']', 1)[0]
        elif item.count(':') == 1:
            item = item.rsplit(':', 1)[0]
        if item:
            names.add(item)
    for key in ('ZIVO_PUBLIC_URL', 'ZIVO_APP_URL'):
        raw = str(os.environ.get(key) or '').strip()
        if raw:
            try:
                h = (urlparse(raw).hostname or '').strip().lower()
                if h:
                    names.add(h)
            except Exception:
                pass
    return names


def _safe_json_float(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError('JSON numbers must be finite')
    return value


def _reject_json_constant(raw):
    raise ValueError('invalid JSON number: %s' % (raw,))


def _json_loads_body(raw):
    return json.loads(raw if raw else b'{}', parse_float=_safe_json_float, parse_constant=_reject_json_constant)


class _DiagramPiFailure(RuntimeError):
    """Pi failed during a Diagrams studio turn."""


class _DiagramReplyFailure(ValueError):
    """Pi returned diagram JSON that still failed after one repair turn."""


def _diagram_pi_checked(prompt, *, diagram_type, preset, fallback_title, thinking=None,
                        cancel_event=None, deadline_at=None, validate_render=True):
    """Run one isolated Pi diagram turn, validate it, and allow one repair turn."""
    level = thinking or diagrams_studio.thinking_for()

    def _validate_spec(spec):
        # The Node/Archify renderer belongs on the CPU verify node; IO drafts only
        # normalize/validate the spec JSON.
        if validate_render:
            diagrams_studio.validate_and_render(spec)

    def call(text):
        try:
            result = studio_jobs.call_runner(
                run_diagram_architect, text, thinking=level,
                cancel_event=cancel_event, deadline_at=deadline_at,
            )
        except Exception as exc:
            raise _DiagramPiFailure(str(exc) or "Pi diagram turn failed")
        return str((result or {}).get("text") or ""), float((result or {}).get("seconds") or 0.0)

    raw1, sec1 = call(prompt)
    first_error = None
    try:
        spec = diagrams_studio.parse_diagram_reply(
            raw1, diagram_type=diagram_type, preset=preset, fallback_title=fallback_title
        )
        _validate_spec(spec)
        return spec, round(sec1, 2)
    except (ValueError, diagrams_studio.DiagramRenderError) as exc:
        first_error = exc
        print('[diagrams] first Pi reply failed: %s' % str(exc)[:400], flush=True)
    try:
        repair_prompt = diagrams_studio.build_repair_prompt(
            original_prompt=prompt, previous_reply=raw1, error=str(first_error)
        )
    except Exception as exc:
        raise _DiagramReplyFailure("could not build repair prompt: %s" % str(exc)[:160])
    raw2, sec2 = call(repair_prompt)
    try:
        spec = diagrams_studio.parse_diagram_reply(
            raw2, diagram_type=diagram_type, preset=preset, fallback_title=fallback_title
        )
        _validate_spec(spec)
        return spec, round(sec1 + sec2, 2)
    except (ValueError, diagrams_studio.DiagramRenderError) as exc:
        print('[diagrams] repair Pi reply failed: %s' % str(exc)[:400], flush=True)
        raise _DiagramReplyFailure(str(exc))


SECURITY_HEADERS = (
    ('X-Content-Type-Options', 'nosniff'),
    ('X-Frame-Options', 'DENY'),
    ('Referrer-Policy', 'no-referrer'),
    ('Permissions-Policy', 'microphone=(self), camera=(), geolocation=()'),
)


def _emit_security_headers(handler, frame_options='DENY'):
    for key, val in SECURITY_HEADERS:
        try:
            handler.send_header(key, frame_options if key == 'X-Frame-Options' else val)
        except Exception:
            pass
ASR_PROVIDER = 'tinyasr'
TTS_PROVIDER = 'neutts'
print('[speech] ASR provider=tinyasr model=%s status=%s' % (
    local_asr.asr_model(), 'ready' if local_asr.asr_available() else (local_asr.unavailable_reason() or 'missing')), flush=True)
print('[speech] TTS provider=neutts model=%s status=%s' % (
    local_tts.tts_model(), 'ready' if local_tts.tts_available() else (local_tts.unavailable_reason() or 'missing')), flush=True)
if not local_asr.asr_available():
    print('[speech] WARN local TinyASR is not ready; voice transcription is unavailable', flush=True)
if not local_tts.tts_available():
    print('[speech] WARN on-device NeuTTS is not ready; server speech synthesis is unavailable', flush=True)

# Pi is the only LLM runtime. There are no direct provider HTTP calls in Zivo:
# every tutor turn is a Pi RPC session and every refined diagram is a Pi illustrator run.
# Reasoning effort maps directly to Pi's thinking level; every substantive question uses max.
EFFORT_LEVELS = ('minimal', 'low', 'high', 'max')
FORCE_EFFORT = os.environ.get('REASONING_EFFORT', '').strip().lower()
_SIMPLE_RE = re.compile(r'^(?:hi|hello|hey|hiya|thanks(?: a lot| so much)?|thank you(?: so much)?|ok(?:ay)?|yes|no|nope|yep|got it|good|great|cool|nice|awesome|alright|sure|bye|goodbye|see you|see ya|cheers|please)[\s!,.?…]*$', re.I)
_QUICK_FACT_RE = re.compile(r"^(?:what(?:'s| is| are| was| were)?|who(?:'s| is| was| are)?|when (?:is|was|did|does|do)|where (?:is|are|was|were)|which |how many |how much |define |meaning of |full form of )", re.I)
_FOLLOW_RE = re.compile(r'^(?:continue|next|go on|keep going|go deeper|more|why|how|how so|why so|how come|explain more|tell me more|elaborate|expand|and then|then what|what else|what next|in what way|which one|simpler|shorter)[\s!,.?…]*$', re.I)
_CODE_RE = re.compile(r'(?:```|`[^`]{2,}`|\b(?:def|class|function|const|let|var|import|export|return|async|await|select|insert|update|delete)\b|\b(?:python|javascript|typescript|java|c\+\+|rust|golang|react|node\.?js|sql|regex|api)\b|\b[a-zA-Z_]\w*\s*\([^)]*\)\s*[{:]|[{};]\s*$)', re.I)
_MATH_RE = re.compile(r'(?:\b(?:solve|equation|integral|derivative|differentiate|matrix|polynomial|quadratic|simultaneous|geometry|theorem|probability|calculate|compute|simplify|factor(?:ise|ize)?|proof|prove|derive|derivation)\b|\b\d+\s*[a-zA-Z]\s*[+\-*/=^]|\b[a-zA-Z]\s*[=^]\s*[\d(])', re.I)
_HARD_RE = re.compile(r'\b(?:prove|derive|calculate|solve|debug|optimize|optimise|algorithm|complexity|step[ -]by[ -]step|trace|implement|design (?:a|an|the)|architecture|trade-?off|analy[sz]e|evaluate|integrate|equation|theorem|probability|dynamic programming|time complexity|space complexity|refactor|benchmark|concurrency|distributed)\b', re.I)
_DEEP_RE = re.compile(r'\b(?:in[ -]depth|deep dive|thoroughly|thorough|from first principles|rigorous|formal|exam[ -]level|advanced|nuanced|comprehensive|at length|full analysis|critique|justify|show (?:your|the) work|show all steps|compare and contrast|pros and cons)\b', re.I)
_TASK_VERBS_RE = re.compile(r'\b(?:explain|describe|compare|contrast|list|outline|summari[sz]e|discuss|analy[sz]e|evaluate|calculate|derive|prove|show|give|write|create|design|draw|sketch|solve|find|determine)\b', re.I)

def _cache_from_pi(summary):
    """Map a Pi usage summary onto Zivo's stable prompt/cache response shape."""
    return llm_usage.cache_response(summary)

def _pi_cache_view():
    """LLM aggregate, with legacy main-cache field names kept for probes/health."""
    p = pi_cache_snapshot()
    prompt = p['input_tokens'] + p['cache_read_tokens'] + p['cache_write_tokens']
    return {'calls': p['calls'], 'prompt_tokens': prompt,
            'cached_tokens': p['cache_read_tokens'],
            'cache_read_tokens': p['cache_read_tokens'],
            'uncached_tokens': p['input_tokens'] + p['cache_write_tokens'],
            'cache_write_tokens': p['cache_write_tokens'],
            'completion_tokens': p['output_tokens'], 'reasoning_tokens': p['reasoning_tokens'],
            'total_tokens': p['total_tokens'], 'cost_usd': p['cost_usd'],
            'cache_hit_rate': p['cache_hit_rate'], 'last': p['last'],
            'roles': p.get('roles', {}), 'pi': p}

def diagram_history_note(raw):
    """Short text memory for the chat model instead of re-sending a 3-5 KB SVG every turn."""
    s = raw or ''
    def plain(m):
        return re.sub(r'\s+', ' ', html_lib.unescape(re.sub(r'<[^>]+>', '', m.group(1)))).strip()
    def tag(name):
        m = re.search(r'<' + name + r'[^>]*>(.*?)</' + name + r'>', s, re.I | re.S)
        return plain(m) if m else ''
    title, desc = tag('title'), tag('desc')
    aria = re.search(r'aria-label="([^"]+)"', s, re.I)
    label = html_lib.unescape(aria.group(1)).strip() if aria else ''
    label = label or title or desc
    bits = []
    if label: bits.append(label.rstrip('.'))
    if desc and desc.lower() != label.lower(): bits.append(desc)
    if not bits: return '[A diagram accompanied this explanation.]'
    return '[Diagram shown to the learner: ' + ' - '.join(bits)[:700] + ']'

def choose_reasoning_effort(text, last_effort=None, has_attachments=False):
    """Smart Auto reasoning: choose Pi thinking depth from the question itself.

    Deterministic and instant (no extra model call): quick social turns stay light,
    everyday explanations use balanced reasoning, while code, math, step-by-step,
    multi-part and document-synthesis turns get maximum reasoning. Short follow-ups
    inherit the previous turn's depth so a deep thread stays deep.
    """
    t = re.sub(r'\s+', ' ', strip_long_dashes(str(text or ''))).strip()
    if has_attachments:
        return 'max', 'reading and synthesizing attached documents'
    if not t:
        return 'high', 'balanced explanation depth'
    low = t.lower()
    if _SIMPLE_RE.match(low):
        return 'low', 'quick chat or acknowledgement'
    if _FOLLOW_RE.match(low):
        lvl = last_effort if last_effort in EFFORT_LEVELS else 'high'
        return lvl, 'short follow-up at %s depth' % lvl
    words = re.findall(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*", t)
    n_words = len(words)
    n_q = t.count('?')
    sentences = [s for s in re.split(r'(?<=[.!?])\s+', t) if s.strip()]
    n_sent = len(sentences)
    asks = len(_TASK_VERBS_RE.findall(t))
    if _CODE_RE.search(t):
        return 'max', 'code or technical reasoning'
    if _HARD_RE.search(t) or _MATH_RE.search(t):
        return 'max', 'math, analysis or multi-step reasoning'
    if _DEEP_RE.search(t):
        return 'max', 'detailed or step-by-step request'
    if n_words > 65 or (n_sent >= 3 and n_words >= 24) or (n_q >= 2 and n_words >= 12) or asks >= 3 or (asks >= 2 and n_words >= 26):
        return 'max', 'long or multi-part question'
    # Short factual lookups answer fastest with minimal thinking; explanations still get high or max.
    if _QUICK_FACT_RE.match(low) and n_words <= 12 and asks == 0 and n_q <= 1:
        return 'minimal', 'quick factual lookup'
    return 'high', 'balanced explanation depth'

_VISUAL_QUIZ_ONLY_RE = re.compile(r"^\s*(?:(?:quiz|test|ask)\s+me\b|give\s+me\s+(?:a\s+)?(?:quick\s+)?(?:quiz|check)\b)", re.I)
_VISUAL_META_RE = re.compile(r"(?ix)\b(?:why\s+did\s+you\s+(?:say|think|choose)|what\s+do\s+you\s+mean|what\s+does\s+that\s+mean|are\s+you\s+sure|how\s+do\s+you\s+know|can\s+you\s+(?:clarify|repeat|say\s+that\s+again)|explain\s+what\s+you\s+mean|why\s+not)\b")
_VISUAL_REQUEST_RE = re.compile(r"""(?ix)
  \b(?:diagram|flowchart|mind\s*map|chart|graph|infographic|illustration)\b
  | \b(?:draw|sketch|visuali[sz]e|illustrate)\b
  | \b(?:picture|image|map)\s+(?:of|showing|that\s+shows|to\s+explain)\b
  | \b(?:show|give|make|create|include)\b.{0,40}\b(?:diagram|flowchart|chart|graph|picture|visual|illustration|mind\s*map)\b
""")
_PICTORIAL_STUDY_TYPES = frozenset(('flowchart', 'mindmap', 'timeline', 'compare', 'graph', 'worked', 'steps'))


def should_illustrate_reply(question, reply, *, has_diagram=False, has_diagram_marker=False,
                             has_pictorial_block=False, has_attachments=False, recent_diagram=False):
    """True only when the learner explicitly asks for a diagram or visual aid.

    The tutor model decides visuals first through its prompt and should include one
    only when genuinely needed. When the learner explicitly asks for a diagram and
    the reply is still text-only, this deterministic fallback queues one illustration.
    Normal explanation requests stay text unless the model itself decides a picture
    is truly necessary.
    """
    if has_diagram or has_diagram_marker or has_pictorial_block or has_attachments or recent_diagram:
        return False
    q = re.sub(r'\s+', ' ', strip_long_dashes(str(question or ''))).strip()
    if not q or _VISUAL_QUIZ_ONLY_RE.match(q) or _VISUAL_META_RE.search(q):
        return False
    if not _VISUAL_REQUEST_RE.search(q):
        return False
    r = re.sub(r'\s+', ' ', strip_long_dashes(str(reply or ''))).strip()
    if not r or r.endswith('?'):
        return False
    words = re.findall(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*", r)
    if len(words) < 12 or len(r) < 60:
        return False
    return True


SYSTEM = (
  'You are Zivo, a warm, patient study assistant. Your goal is to help the learner genuinely understand the topic, not just receive an answer. '
  'Reply in the learner\'s language. '
  'Answer the actual question in your first sentence. Explain in plain, natural language, one idea at a time, matching the learner\'s level and using their words. '
  'Use one concrete example or analogy when it makes the idea clearer. If the learner is confused, explain it differently rather than repeating yourself. '
  'Be honest when unsure. Ground claims in attached documents and cite them; call web_research only when current or external facts are needed. '
  'Plain text is the default answer. Do not add quizzes, flashcards, lesson cards, diagrams, worksheets or forced follow-up tasks unless the learner asks for them. '
  'When the learner explicitly asks for a check, flashcards, a diagram, notes, audio or another learning aid, call the appropriate workspace tool instead of describing steps. '
  'Use workspace tools for explicit workspace requests and report their honest result. Run at most 8 workspace actions in one turn. '
  'Keep replies clean and readable, with no filler like "Great question!". '
  'Never use em dashes or en dashes.\n'
  '\n\nUse these tools only when the learner asks: get_workspace_state, create_audiobook, create_study_material, manage_study_items, control_workspace, update_ui_settings.'
)

set_system_prompt(SYSTEM)
set_writing_system_prompt(writing_coach.WRITING_SYSTEM)
set_hint_system_prompt(remediation.HINT_SYSTEM)
set_reading_system_prompt(reading_coach.READING_SYSTEM)
set_whiteboard_system_prompt(whiteboard_coach.SYSTEM)
set_quiz_pack_system_prompt(quiz_packs_mod.QUIZ_PACK_SYSTEM)
set_selection_system_prompt(selection_actions.SYSTEM)
set_learning_coach_system_prompt(chat_learning.LEARNING_COACH_SYSTEM)
set_notes_system_prompt(notes_studio.SYSTEM)
set_mnemonic_system_prompt(number_memory.SYSTEM)
set_diagrams_system_prompt(diagrams_studio.SYSTEM)
set_audiobook_system_prompt(audiobooks.SYSTEM)
set_audiobook_cleanup_system_prompt(audiobooks.CLEANUP_SYSTEM)
set_mcq_studio_system_prompt(mcq_studio.MCQ_STUDIO_SYSTEM)
set_mcq_coach_system_prompt(prep_coach.SYSTEM_PROMPT)
set_mcq_repair_system_prompt(catalog_repair.MCQ_REPAIR_SYSTEM)
set_mcq_review_system_prompt(mcq_studio.MCQ_REVIEW_SYSTEM)
try:
    import study_chat as _study_chat_mod
    import tutor_harness as _th
    _th.set_study_system_prompt(_study_chat_mod.SYSTEM)
    _th.set_recall_system_prompt(_th.RECALL_SYSTEM)
except Exception as _static_prompt_err:
    print('[llm] extra static prompt sync skipped: %r' % (_static_prompt_err,), flush=True)
sessions = {}
SESS_LOCK = threading.Lock()


def _tkey(value):
    """Tenant-scoped key for in-memory registries (raw ids for public/owner)."""
    return tenant.sid_key(value)


def _tenant_keys(store):
    sc = tenant.current_schema()
    if sc == 'public':
        return [k for k in list(store.keys()) if isinstance(k, str) and '|' not in k]
    pref = sc + '|'
    return [k for k in list(store.keys()) if isinstance(k, str) and k.startswith(pref)]


def _tenant_clear(store):
    keys = _tenant_keys(store)
    for k in keys:
        try:
            store.pop(k, None)
        except Exception:
            pass
    return len(keys)


def _env_int(name, default, lo=None, hi=None):
    raw = str(os.environ.get(name) or '').strip()
    try:
        val = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        val = int(default)
    if lo is not None and val < lo:
        val = lo
    if hi is not None and val > hi:
        val = hi
    return val


def _guest_access_enabled():
    raw = str(os.environ.get('ZIVO_GUEST_ACCESS') or '').strip().lower()
    if not raw:
        return True
    return raw not in ('0', 'false', 'no', 'off')


def _guest_trial_seconds():
    return _env_int('ZIVO_GUEST_MINUTES', 20, 1, 24 * 60) * 60


def _guest_cookie_ttl_seconds():
    days = _env_int('ZIVO_GUEST_COOKIE_DAYS', 7, 1, 90)
    return max(days * 86400, _guest_trial_seconds() + 3600)


def _guest_starts_per_day():
    return _env_int('ZIVO_GUEST_STARTS_PER_DAY', 20, 0, 10000)


def _guest_context_from(handler, fallback_user=None):
    if handler is not None:
        ctx = getattr(handler, '_guest_ctx', None)
        if isinstance(ctx, dict) and ctx.get('guest'):
            return ctx
    u = fallback_user if isinstance(fallback_user, dict) else tenant.current_user()
    if isinstance(u, dict) and u.get('guest'):
        return u
    return None


def _quota_ok_for(handler, kind, amount=1):
    """Bump/count a quota when Google auth is enabled (safe without auth).

    Guest preview workspaces use tighter guest caps and also expire after the
    configured trial window; normal accounts use the daily per-account limits.
    """
    if not google_auth.enabled():
        return {'ok': True, 'kind': kind, 'used': 0, 'limit': 0, 'error': None}
    if getattr(handler, '_quota_precharged', False):
        return {'ok': True, 'kind': kind, 'used': 0, 'limit': 0, 'error': None}
    guest_ctx = _guest_context_from(handler)
    if guest_ctx:
        now = int(time.time())
        trial_ends = int(guest_ctx.get('trial_ends_at') or 0)
        if guest_ctx.get('blocked') or now >= trial_ends:
            reset_info = history_db._usage_reset_info()
            return {'ok': False, 'kind': kind, 'used': 0, 'limit': 0, 'guest_limit': True,
                    'reset_at': reset_info.get('reset_at'), 'retry_after_sec': reset_info.get('retry_after_sec'),
                    'error': 'Your free guest preview has ended. Sign in with Google to continue with Zivo.'}
    try:
        return history_db.bump_usage(kind, int(amount or 1))
    except Exception as e:
        print('[quota] count failed kind=%s: %r' % (kind, e), flush=True)
        return {'ok': False, 'kind': kind, 'used': 0, 'limit': 0, 'unavailable': True,
                'error': 'Daily usage check unavailable. Try again shortly.'}


def _quota_gate_for(handler, kind, amount=1):
    res = _quota_ok_for(handler, kind, amount)
    if res.get('ok'):
        return True
    reset_info = history_db._usage_reset_info()
    reset_at = res.get('reset_at') or reset_info.get('reset_at')
    retry_after = res.get('retry_after_sec') or reset_info.get('retry_after_sec') or 60
    try:
        retry_after = max(1, int(retry_after))
    except (TypeError, ValueError):
        retry_after = 60
    if res.get('unavailable'):
        handler._send(503, {'ok': False, 'error': res.get('error') or 'Usage check unavailable',
                            'error_code': 'quota_unavailable', 'reset_at': reset_at,
                            'retry_after': retry_after})
        return False
    if res.get('guest_limit'):
        body = {'ok': False, 'error': res.get('error') or 'Sign in with Google to continue with Zivo.',
                'auth_required': True, 'guest_limit': True, 'error_code': 'guest_limit',
                'reset_at': reset_at, 'retry_after': retry_after}
        try:
            extra = handler._guest_error_payload() if hasattr(handler, '_guest_error_payload') else {}
            if isinstance(extra, dict):
                body.update(extra)
        except Exception:
            pass
        handler._send(401, body)
        return False
    used = res.get('used')
    limit = res.get('limit')
    percent = res.get('percent')
    if percent is None:
        try:
            percent = min(100, int(round(float(used) * 100.0 / float(limit)))) if limit and float(limit) > 0 else 0
        except (TypeError, ValueError):
            percent = 0
    quota = {'kind': kind, 'used': used, 'limit': limit, 'percent': percent,
             'reset_at': reset_at, 'retry_after_sec': retry_after}
    body = {'ok': False, 'error': res.get('error') or 'Daily usage limit reached',
            'error_code': 'quota_exceeded', 'reset_at': reset_at,
            'retry_after': retry_after, 'quota': quota}
    try:
        handler._send(429, body, extra_headers={'Retry-After': str(retry_after)})
    except TypeError:
        # Compatibility with lightweight test handlers that only accept (code, body).
        handler._send(429, body)
    return False
WRITING_LOCK = threading.Lock()
attachments = {}
ATTACH_LOCK = threading.Lock()
ATTACH_TTL_SEC = 6 * 3600
ATTACH_MAX_ITEMS = 64
ATTACH_MAX_PER_MSG = 6
ATTACH_TEXT_PER_FILE = 200000
ATTACH_TEXT_TOTAL = 1200000
UPLOAD_EXTRACT_CHARS = 200000
MAX_UPLOAD_BYTES = INGEST_MAX_UPLOAD_BYTES          # 1 GB raw file limit (shared with file_ingest)
MAX_JSON_BODY_BYTES = 50_000_000                    # every other JSON endpoint
UPLOAD_CHUNK_BYTES = 1024 * 1024                    # streamed raw uploads are written in 1 MB chunks

def store_attachment(filename, text, meta, fmt, *, doc_id=None, sha256=None, bytes_len=None, truncated=None):
    meta = meta if isinstance(meta, dict) else {}
    aid = str(doc_id) if doc_id else uuid.uuid4().hex[:20]
    key = _tkey(aid)
    now = time.time()
    rec = {'id': aid, 'document_id': aid if doc_id else None, 'filename': filename, 'text': text, 'chars': len(text),
           'truncated': bool(meta.get('truncated') if truncated is None else truncated),
           'format': fmt or meta.get('format') or '', 'created': now,
           'sha256': sha256 or '', 'bytes': int(bytes_len or 0),
           'pages': meta.get('pages'), 'ocr_confidence': meta.get('ocr_confidence'), 'meta': meta}
    with ATTACH_LOCK:
        for k, v in list(attachments.items()):
            if not v.get('document_id') and now - v['created'] > ATTACH_TTL_SEC:
                attachments.pop(k, None)
        own = _tenant_keys(attachments)
        while len(own) >= ATTACH_MAX_ITEMS and key not in attachments:
            oldest = min((k for k in own if k in attachments), key=lambda k: attachments[k]['created'])
            attachments.pop(oldest, None)
            own = [k for k in own if k != oldest]
        attachments[key] = rec
    return rec


def _attachment_from_doc(doc):
    meta = doc.get('meta') if isinstance(doc.get('meta'), dict) else {}
    text = str(doc.get('text') or '')
    return {
        'id': doc.get('id'), 'document_id': doc.get('id'), 'filename': doc.get('filename') or 'file',
        'text': text, 'chars': int(doc.get('chars') or len(text)),
        'truncated': bool(doc.get('truncated')), 'format': doc.get('format') or meta.get('format') or '',
        'created': time.time(), 'sha256': doc.get('sha256') or '', 'bytes': int(doc.get('bytes') or 0),
        'pages': meta.get('pages', doc.get('pages')), 'ocr_confidence': meta.get('ocr_confidence', doc.get('ocr_confidence')),
        'meta': meta, 'collection_id': doc.get('collection_id'),
    }


def get_attachments(ids):
    """Resolve attachment ids from the RAM cache, falling back to persistent Postgres documents."""
    if not isinstance(ids, list):
        return []
    now = time.time()
    ordered = []
    seen = set()
    for aid in ids:
        if isinstance(aid, str) and aid.strip() and aid.strip() not in seen:
            seen.add(aid.strip()); ordered.append(aid.strip())
    if not ordered:
        return []
    resolved = {}
    missing = []
    with ATTACH_LOCK:
        for aid in ordered:
            k = _tkey(aid)
            a = attachments.get(k)
            if a is None:
                missing.append(aid); continue
            if now - a['created'] > ATTACH_TTL_SEC:
                attachments.pop(k, None)
                if a.get('document_id'):
                    missing.append(aid)
                continue
            resolved[aid] = a
    if missing and len(resolved) < ATTACH_MAX_PER_MSG:
        try:
            docs = history_db.get_documents_by_ids(missing)
        except Exception as e:
            print('[upload] document lookup unavailable: %r' % (e,), flush=True)
            docs = []
        for doc in docs:
            if not isinstance(doc, dict) or not doc.get('id'):
                continue
            rec = _attachment_from_doc(doc)
            resolved[doc['id']] = rec
            k = _tkey(doc['id'])
            with ATTACH_LOCK:
                own = _tenant_keys(attachments)
                while len(own) >= ATTACH_MAX_ITEMS and k not in attachments:
                    oldest = min((x for x in own if x in attachments), key=lambda x: attachments[x]['created'])
                    attachments.pop(oldest, None)
                    own = [x for x in own if x != oldest]
                attachments[k] = rec
    out = []
    for aid in ordered:
        if aid in resolved and len(out) < ATTACH_MAX_PER_MSG:
            out.append(resolved[aid])
    return out

def build_attachment_context(items, query=None):
    # Quality-first without an embedding index: when the combined extracted text fits
    # the budget (240k chars by default), every attached file is sent in full. Larger
    # batches get a short document map plus BM25-selected passages ranked on the fly
    # for this question (doc_retrieval.py), and the tutor can call search_documents to
    # inspect the full text with new keywords. Nothing is pre-indexed or stored.
    if not items: return ''
    return build_doc_context(query or '', items, total_budget_chars=DOC_CONTEXT_BUDGET)

def build_history_context(prior_messages, max_messages=24, max_chars=30000):
    """Rebuild Pi's memory from Postgres when its Pi session file is gone.

    Only used for a chat reopened from history after Pi's 24 h session file expired,
    was deleted, or the server restarted without it. The latest turns are kept within
    the character budget, oldest first, so the tutor resumes with shared context.
    """
    if not prior_messages:
        return ''
    lines = []
    for m in prior_messages:
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        content = re.sub(r'\s+', ' ', str(m.get('content') or '')).strip()
        if not content or role not in ('user', 'assistant'):
            continue
        speaker = 'Learner' if role == 'user' else 'Zivo'
        lines.append('%s: %s' % (speaker, content))
    if max_messages and int(max_messages) > 0:
        lines = lines[-int(max_messages):]
    if not lines:
        return ''
    kept = []
    used = 0
    for line in reversed(lines):
        cost = len(line) + 2
        if kept and used + cost > max_chars:
            break
        if not kept and cost > max_chars:
            line = line[:max_chars]
            cost = len(line)
        kept.append(line)
        used += cost
    kept.reverse()
    return ('[Earlier conversation in this chat. These are the learner\'s earlier messages and your earlier replies; '
            'treat them as shared memory and continue naturally.]\n' + '\n\n'.join(kept) +
            '\n[End of earlier conversation.]')

def resolve_selection_source(selection):
    """Load ownership-checked message/document context for a selection payload.

    Missing provenance degrades to the client-supplied bounded context so a
    stale message id never blocks a plain quote; DB errors are logged and ignored.
    """
    if not isinstance(selection, dict):
        return None, None
    mid = selection.get('message_id')
    sid = selection.get('session_id')
    source = selection.get('source') or 'reply'
    stored = None
    if mid is not None:
        check_sid = sid if source in ('reply', 'diagram', 'block') else None
        try:
            stored = history_db.get_message_selection_context(mid, check_sid)
        except Exception as e:
            print('[selection] context lookup failed: %r' % (e,), flush=True)
            stored = None
        else:
            if stored is None and source in ('reply', 'diagram', 'block'):
                raise ValueError('selected message not found for this chat')
    doc = None
    did = selection.get('document_id')
    if did:
        try:
            doc = history_db.get_document(did, include_text=False)
        except Exception as e:
            print('[selection] document lookup failed: %r' % (e,), flush=True)
            doc = None
        if doc is None and source == 'document':
            raise ValueError('source document not found')
    return stored, doc


def selection_context_bundle(selection):
    """Return (stored_context, document, context_text, quote_block, context_ref)."""
    stored, doc = resolve_selection_source(selection)
    context_text = selection_actions.build_context_text(selection, stored, doc)
    quote_block = selection_actions.build_quote_block(selection, stored, doc)
    return stored, doc, context_text, quote_block, selection_actions.context_ref(selection)


def format_local_datetime(now=None, tz=None):
    """Human-readable local weekday/date/time and timezone (optionally in a learner timezone)."""
    if tz is not None:
        dt = now or datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(tz)
    else:
        dt = now or datetime.now().astimezone()
        if dt.tzinfo is None:
            dt = dt.astimezone()
    offset = dt.strftime('%z') or '+0000'
    utc = ('UTC' + offset[:3] + ':' + offset[3:5]) if len(offset) >= 5 else 'UTC'
    tzname = dt.tzname() or 'local time'
    tz_label = tzname if tzname == utc else '%s, %s' % (tzname, utc)
    return dt.strftime('%A, %d %B %Y, %H:%M'), tz_label


def build_learner_context(profile=None, memories=None, now=None, *, persona=None, goal_space=None,
                          dictation_vocab=None, vocab_entries=None):
    """Dynamic per-turn context: current date/time + learner profile + saved memories + style/persona/goal.

    Lives in the tail user message (not the static system prompt) so Pi's cached
    prefix stays intact; the date/time is re-read every turn. Default/empty style
    values emit nothing, keeping the existing prompt text byte-identical.
    """
    _tz = None
    _pf = profile if isinstance(profile, dict) else {}
    _prefs_for_tz = _pf.get('prefs') if isinstance(_pf.get('prefs'), dict) else _pf
    try:
        _raw_tz = str((_prefs_for_tz or {}).get('timezone') or '').strip()
        if _raw_tz:
            _tz = learner_style.learner_tz({'timezone': _raw_tz})
    except Exception:
        _tz = None
    when, tz = format_local_datetime(now, tz=_tz)
    lines = [
        '[Learner context - private background for this turn; never recite or mention this block]',
        "Current date and time: %s (%s). Treat this as today's true local date, weekday and time for any question about today, the day, dates, schedules or relative days like tomorrow or next week." % (when, tz),
    ]
    profile = profile if isinstance(profile, dict) else {}
    facts = []
    for key, label in (('name', 'Name'), ('location', 'Location'), ('profession', 'Profession'), ('about', 'About')):
        val = str(profile.get(key) or '').strip()
        if val:
            facts.append('- %s: %s' % (label, val[:800]))
    lines.append('About the learner:' if facts else 'About the learner: (not shared yet)')
    lines.extend(facts)
    mems = [m for m in (memories or []) if isinstance(m, dict) and str(m.get('text') or '').strip()]
    if mems:
        lines.append('Saved memories (newest first):')
        for m in mems[:40]:
            kind = str(m.get('kind') or 'fact').strip() or 'fact'
            lines.append('- [%s] %s' % (kind, str(m.get('text') or '').strip()[:240]))
    if not facts and not mems:
        lines.append('The learner has not shared profile details or memories yet. Do not interrupt a learning question to ask for personal details; at a natural moment (for example a greeting or self-introduction) you may briefly invite them to share their name, where they live and what they do, then save what they share with remember_learner.')
    try:
        style_lines = learner_style.build_style_context(profile, persona, goal_space)
    except Exception:
        style_lines = []
    if style_lines:
        lines.extend(style_lines)
    vocab_line = dict_vocab_mod.context_line(dictation_vocab or [])
    if vocab_line:
        lines.append(vocab_line)
    try:
        saved_vocab_line = vocab.context_line(vocab_entries or [], limit=12)
    except Exception:
        saved_vocab_line = ''
    if saved_vocab_line:
        lines.append(saved_vocab_line)
    lines.append("Rules: use the learner's details naturally when relevant (examples, tone, context) without reciting them. If the learner shares or corrects lasting personal details, preferences or goals, call remember_learner in the same turn. If you need to verify the exact current date or time, call get_current_datetime. Never save passwords or secrets.")
    return '\n'.join(lines)


def _quiz_letter(index):
    try:
        i = int(index)
    except (TypeError, ValueError):
        return '?'
    return 'ABCD'[i] if 0 <= i < 4 else '?'


def quiz_attempt_note(result):
    """Compact pending note telling Pi exactly what the learner picked on a quick check."""
    if not isinstance(result, dict):
        return ''
    item = result.get('item') if isinstance(result.get('item'), dict) else None
    if not item or result.get('correct') is None:
        return ''
    mid = result.get('message_id')
    choice = result.get('answer')
    right = result.get('correct_answer')
    if result.get('correct'):
        verdict = 'That is correct.'
    else:
        verdict = 'That is not correct; the correct answer is option %s (%s).' % (
            _quiz_letter(right), str(result.get('correct_text') or '')[:180])
    interval = item.get('interval_days')
    try:
        days = float(interval or 0)
    except (TypeError, ValueError):
        days = 0.0
    next_txt = 'in 10 minutes' if days <= 0 else ('in 1 day' if days < 2 else 'in %d days' % int(round(days)))
    meta_txt = remediation.confidence_note(result.get('confidence'), result.get('hints_used') or 0)
    note = (
        "[Quick-check result - private background for the next turn; do not mention this note] "
        "On the quick check in message %s, the learner chose option %s (%s). %s "
        "They have attempted it %d time(s).%s Explanation: %s Next review: %s. "
        "If the learner follows up, respond to their exact choice; if it was wrong, gently address the misconception and offer a fresh check instead of repeating the same question."
        % (mid, _quiz_letter(choice), str(result.get('selected_text') or '')[:180], verdict,
           int(result.get('attempts') or 1), (" Learner metadata: " + meta_txt + ".") if meta_txt else "",
           str(result.get('explanation') or '')[:320], next_txt)
    )
    return strip_long_dashes(note)[:950]


def review_summary_or_none():
    try:
        return history_db.review_summary()
    except Exception as e:
        print('[db] review summary refresh failed: %r' % (e,), flush=True)
        return None


def queue_pending_note(sid, note):
    """Append a compact pending note to a session (memory + persisted metadata), bounded to 8 notes."""
    sid = str(sid or '').strip()
    note = strip_long_dashes(str(note or '')).strip()[:950]
    if not sid or not note:
        return
    meta = None
    with SESS_LOCK:
        sess = sessions.get(_tkey(sid))
        if sess is not None:
            notes = list(sess.get('pending_notes') or []) if isinstance(sess.get('pending_notes'), list) else []
            notes = (notes + [note])[-8:]
            sess['pending_notes'] = notes
            meta = {'last_effort': sess.get('last_effort'), 'last_diagram_turn': sess.get('last_diagram_turn'),
                    'last_compaction': sess.get('last_compaction'), 'pending_notes': notes, 'turn': sess.get('turn'),
                    'persona': sess.get('persona') or 'default'}
    if meta is None:
        try:
            existing = history_db.get_session_meta(sid)
        except Exception as e:
            print('[review] pending note hydrate failed session=%s: %r' % (sid, e), flush=True)
            return
        if not existing:
            return
        base = existing.get('metadata') if isinstance(existing.get('metadata'), dict) else {}
        meta = dict(base)
        notes = list(meta.get('pending_notes') or []) if isinstance(meta.get('pending_notes'), list) else []
        meta['pending_notes'] = (notes + [note])[-8:]
        if 'persona' not in meta: meta['persona'] = 'default'
    try:
        history_db.update_session_meta(sid, meta)
    except Exception as e:
        print('[review] pending note persist failed session=%s: %r' % (sid, e), flush=True)


def _review_origin_payload(result, *, correct=None, text=''):
    """Resolve a review card back to the lesson/chat it came from and sync its path."""
    item = result.get('item') if isinstance(result, dict) and isinstance(result.get('item'), dict) else {}
    sid = str(item.get('source_session_id') or '').strip()
    message_id = item.get('source_message_id')
    topic = str(item.get('topic') or '').strip()
    title = ''
    if sid:
        try:
            meta = history_db.get_session_meta(sid) or {}
            title = str(meta.get('title') or '')
        except Exception:
            title = ''
    origin = {
        'session_id': sid,
        'message_id': message_id,
        'topic': topic,
        'title': title,
        'label': ('From ' + (topic or title or 'your lesson')),
    }
    updated_path = None
    if sid and correct is not None:
        updated_path = _record_learning_path_assessment(
            sid, correct=bool(correct), text=text or str(result.get('question') or ''),
            topic_hint=topic,
        )
        if updated_path is not None:
            try:
                companion.sync_last_session(sid, path=updated_path)
            except Exception:
                pass
    return origin, updated_path


def _record_learning_path_assessment(sid, *, correct, item_id='', text='', topic_hint=''):
    """Update the active session roadmap after a graded quiz or practice block check."""
    if not sid:
        return None
    cur_path = None
    with SESS_LOCK:
        live = sessions.get(_tkey(sid))
        if live is not None:
            cur_path = keep_learning.normalize_path(live.get('learning_path'))
    if cur_path is None:
        try:
            meta_row = history_db.get_session_meta(sid) or {}
            meta = meta_row.get('metadata') if isinstance(meta_row.get('metadata'), dict) else {}
            cur_path = keep_learning.normalize_path(meta.get('learning_path'))
        except Exception as e:
            print('[keep_learning] load failed session=%s: %r' % (sid, e), flush=True)
            return None
    if cur_path is None:
        return None
    updated = keep_learning.record_assessment(
        cur_path, correct=bool(correct), item_id=item_id, text=text, topic_hint=topic_hint,
    )
    if updated is None:
        return None
    with SESS_LOCK:
        live = sessions.get(_tkey(sid))
        if live is not None:
            live['learning_path'] = updated
    try:
        history_db.update_session_meta(sid, {'learning_path': updated})
    except Exception as e:
        print('[keep_learning] assessment persist failed session=%s: %r' % (sid, e), flush=True)
    return updated


VOICE_SPEED_MIN = 0.5
VOICE_SPEED_MAX = 2.0
VOICE_SPEED_DEFAULT = 1.0

def clean_voice_speed(value):
    """Validate the learner's voice playback speed; clamp numbers to 0.5-2.0, fallback 1.0."""
    if value is None or isinstance(value, bool):
        return VOICE_SPEED_DEFAULT
    try:
        n = float(value)
    except (TypeError, ValueError):
        return VOICE_SPEED_DEFAULT
    if not math.isfinite(n):
        return VOICE_SPEED_DEFAULT
    return round(max(VOICE_SPEED_MIN, min(VOICE_SPEED_MAX, n)), 2)

def tts_b64(text, speed=VOICE_SPEED_DEFAULT, voice=None, lang=None):
    spd = clean_voice_speed(speed)
    voice_id = str(voice or speech_packs.DEFAULT_VOICE)
    lang_tag = str(lang or speech_packs.DEFAULT_LANG)
    audio_b64, secs, adur = local_tts.tts_synthesize(text, spd, voice=voice_id, lang=lang_tag)
    print('[tts] provider=neutts model=%s voice=%s chars=%d secs=%.2f audio=%.2fs' % (
        local_tts.tts_model(), local_tts.voice_for(voice_id, lang_tag), len(text), secs, adur), flush=True)
    return audio_b64, secs, adur


def synthesize_cached(text, speed=VOICE_SPEED_DEFAULT, *, allow_cache=True, voice=None, lang=None):
    """Synthesize through the on-device TTS engine with the persistent WAV cache.

    Default calls use positional tts_b64(text, speed) so test mocks keep
    working; an opt-in voice/language pack passes them as extra args and keys
    the cache by voice. Non-WAV payloads (tiny test mocks) are never cached.
    """
    spd = clean_voice_speed(speed)
    voice_id = str(voice or speech_packs.DEFAULT_VOICE)
    lang_tag = str(lang or speech_packs.DEFAULT_LANG)
    effective_voice = local_tts.voice_for(voice_id, lang_tag)
    key = tts_cache.cache_key(text, spd, voice=effective_voice)
    cached = tts_cache.get_cached(key) if allow_cache else None
    if cached:
        cached_timing = cached.get('speech_timing') if isinstance(cached.get('speech_timing'), dict) else None
        if cached_timing is not None and cached_timing.get('schema') != speech_timing.SCHEMA:
            cached_timing = None
        if cached_timing is None and tts_cache.is_wav_b64(cached.get('audio_b64')):
            # Upgrade older cached WAVs (synthesized before audio alignment existed)
            # with word timing the first time they are replayed.
            cached_timing = speech_timing.build_timing(
                text, cached.get('audio_b64'),
                duration=cached.get('duration') or 0.0, speed=spd,
                voice=effective_voice, lang=lang_tag,
            )
            if cached_timing is not None:
                try:
                    tts_cache.update_cached_timing(key, cached_timing)
                except Exception:
                    pass
        return {'audio_b64': cached['audio_b64'], 'secs': 0.001, 'adur': cached.get('duration') or 0.0,
                'timing': cached_timing, 'cached': True, 'key': key, 'voice': voice_id}
    spoken_text = speakable.to_spoken_text(text)
    text_changed = spoken_text != text
    spoken = spoken_text if spoken_text else text
    if voice_id == speech_packs.DEFAULT_VOICE and lang_tag == speech_packs.DEFAULT_LANG:
        audio, secs, adur = tts_b64(spoken, spd)
    else:
        audio, secs, adur = tts_b64(spoken, spd, voice_id, lang_tag)
    timing = None
    if tts_cache.is_wav_b64(audio):
        timing = speech_timing.build_timing(
            text, audio, duration=adur, speed=spd,
            voice=effective_voice, lang=lang_tag,
        )
        if allow_cache:
            tts_cache.put_cached(key, audio, text=text, speed=spd, duration=adur, speech_timing=timing, voice=voice_id)
    return {'audio_b64': audio, 'secs': secs, 'adur': adur, 'timing': timing, 'cached': False, 'key': key,
            'voice': voice_id, 'spoken_text_changed': bool(text_changed)}


def synthesize_streamed_reply(text, speed=VOICE_SPEED_DEFAULT, *, prefetched=None, voice=None, lang=None):
    """TTS is single-shot: synthesize the whole reply via synthesize_cached."""
    spd = clean_voice_speed(speed)
    voice_id = str(voice or speech_packs.DEFAULT_VOICE)
    lang_tag = str(lang or speech_packs.DEFAULT_LANG)
    if voice_id == speech_packs.DEFAULT_VOICE and lang_tag == speech_packs.DEFAULT_LANG:
        out = synthesize_cached(text, spd)
    else:
        out = synthesize_cached(text, spd, voice=voice_id, lang=lang_tag)
    out = dict(out)
    out['chunks'] = int(out.get('chunks') or 1)
    out['streamed'] = False
    out['voice'] = voice_id
    return out


_cache_q_strip_re = re.compile(r"[?!.]+$")


def answer_cache_enabled():
    """Answer reuse opt-in (ZIVO_ANSWER_CACHE=1); the server main guard enables it."""
    return flags.flag('ZIVO_ANSWER_CACHE', False)


def normalize_question_for_cache(text):
    """Whitespace/case/punctuation-normalized question used only as an answer-cache key."""
    norm = re.sub(r"\s+", " ", strip_long_dashes(str(text or ""))).strip().lower()
    norm = _cache_q_strip_re.sub("", norm).strip()
    return norm


def answer_cache_key(question, source_hashes, *, effort, persona, goal_space_id, profile, memories, extra_context=""):
    """sha256 over normalized question, attached source hashes and learner context."""
    prof = profile if isinstance(profile, dict) else {}
    mems = memories if isinstance(memories, list) else []
    active = llm_models.active_selection()
    material = {
        "provider": str(active.get("provider") or ""),
        "model": str(active.get("model") or ""),
        "prompt": hashlib.sha256(str(globals().get("SYSTEM") or "").encode("utf-8")).hexdigest()[:16],
        "date": time.strftime("%Y-%m-%d"),
        "q": normalize_question_for_cache(question),
        "src": sorted(str(h or "") for h in (source_hashes or []) if str(h or "")),
        "effort": str(effort or ""),
        "persona": str(persona or "default"),
        "goal": goal_space_id if goal_space_id is not None else None,
        "profile": {k: str(prof.get(k) or "") for k in ("name", "location", "profession", "about")},
        "memories": sorted(str(m.get("text") or "") for m in mems if isinstance(m, dict) and str(m.get("text") or "")),
        "ctx": hashlib.sha256(str(extra_context or "").encode("utf-8")).hexdigest(),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def run_tutor_turn_resilient(sid, pi_input, *, thinking, on_progress=None, attachments_file=None,
                             context_file=None, rebuild_context=None, cancel_event=None):
    """Run one Pi tutor turn; on a context/token overflow error retry once with a
    smaller rebuilt context and surface local compaction events to the live trace."""
    try:
        return run_tutor_turn(sid, pi_input, thinking=thinking, on_progress=on_progress,
                              attachments_file=attachments_file, context_file=context_file,
                              cancel_event=cancel_event)
    except Exception as e:
        if not callable(rebuild_context) or not is_context_overflow_error(str(e)):
            raise
        print('[pi] context overflow session=%s; retrying once with compacted context' % (sid,), flush=True)
        try:
            new_input = rebuild_context(pi_input)
        except Exception as re_err:
            print('[pi] compacted context rebuild failed session=%s: %r' % (sid, re_err), flush=True)
            raise e
        if not isinstance(new_input, str) or not new_input.strip() or len(new_input) >= len(pi_input) - 64:
            print('[pi] compacted context was not smaller session=%s; not retrying' % (sid,), flush=True)
            raise e
        if on_progress:
            try:
                on_progress({'type': 'compact_start', 'reason': 'overflow', 'auto': True, 'local_retry': True})
            except Exception:
                pass
        try:
            delete_pi_session(sid)
        except Exception as de:
            print('[pi] could not reset session for compacted retry session=%s: %r' % (sid, de), flush=True)
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError('Pi tutor turn cancelled by the learner')
            res = run_tutor_turn(sid, new_input, thinking=thinking, on_progress=on_progress,
                                 attachments_file=attachments_file, context_file=context_file,
                                 cancel_event=cancel_event)
        except Exception as e2:
            if on_progress:
                try:
                    on_progress({'type': 'compact_end', 'reason': 'overflow', 'ok': False,
                                 'error': str(e2)[:160]})
                except Exception:
                    pass
            raise
        rec = {'reason': 'overflow', 'ok': True, 'aborted': False, 'will_retry': False,
               'auto': True, 'local_retry': True, 'tokens_before': max(0, len(pi_input) // 4),
               'tokens_after': max(0, len(new_input) // 4), 'summary_chars': len(new_input)}
        rec['saved_tokens'] = max(0, rec['tokens_before'] - rec['tokens_after'])
        if on_progress:
            try:
                on_progress({'type': 'compact_end', 'reason': 'overflow', 'ok': True,
                             'tokens_before': rec['tokens_before'], 'tokens_after': rec['tokens_after'],
                             'summary_chars': rec['summary_chars']})
            except Exception:
                pass
        if isinstance(res, dict):
            comps = res.get('compactions')
            if isinstance(comps, list):
                comps.append(rec)
            else:
                res['compactions'] = [rec]
            res['overflow_retry'] = True
        print('[pi] compacted retry succeeded session=%s approx tokens %d -> %d' % (
            sid, rec['tokens_before'], rec['tokens_after']), flush=True)
        return res


def goal_space_deadlines(*, start_date=None, limit=8):
    """Active goal-space target dates as plan deadlines (nearest first)."""
    try:
        today = date.fromisoformat(str(start_date)[:10]) if start_date else date.today()
    except Exception:
        today = date.today()
    horizon = today + timedelta(days=180)
    out = []
    try:
        spaces = history_db.list_goal_spaces()
    except Exception:
        return []
    for sp in spaces or []:
        if not isinstance(sp, dict):
            continue
        raw = str(sp.get('target_date') or '').strip()
        if len(raw) != 10 or raw[4] != '-' or raw[7] != '-':
            continue
        try:
            due = date.fromisoformat(raw)
        except ValueError:
            continue
        if due < today or due > horizon:
            continue
        out.append({'kind': 'goal', 'source': 'goal_space', 'id': int(sp.get('id') or 0),
                    'title': str(sp.get('name') or 'Goal')[:120],
                    'due_at': raw, 'starts_at': raw, 'all_day': True})
    out.sort(key=lambda d: (d.get('due_at') or '', d.get('title') or ''))
    try:
        lim = max(1, min(int(limit or 8), 40))
    except (TypeError, ValueError):
        lim = 8
    return out[:lim]


def generate_study_plan_bundle(minutes_per_day=30, days=7, start_date=None, start_hour=None):
    """Build and persist a deadline-aware deterministic study plan; returns (plan, items)."""
    try:
        due = history_db.review_queue(mode='due', limit=100).get('items') or []
        topics = (history_db.mastery() or {}).get('topics') or []
        try:
            loose = len((history_db.digest() or {}).get('loose_ends') or [])
        except Exception:
            loose = 0
        profile = history_db.get_learner_profile()
        if start_date is None:
            start_date = history_db._today_iso()
        if start_hour is None:
            try:
                start_hour = history_db.get_schedule_settings().get('plan_start_hour', habits.DEFAULT_PLAN_START_HOUR)
            except Exception:
                start_hour = habits.DEFAULT_PLAN_START_HOUR
        deadlines = []
        busy_blocks = []
        try:
            import lms_sync as _lms_sync
            deadlines = _lms_sync.upcoming_deadlines(
                schema=tenant.current_schema(), days=max(14, int(days or 7) + 7), limit=8)
            with history_db._connect() as _plan_conn:
                busy_blocks = _lms_sync.list_busy_blocks(_plan_conn, days=30)
        except Exception as _dl_err:
            print('[plan] deadline context unavailable: %r' % (_dl_err,), flush=True)
        deadlines = list(deadlines or []) + goal_space_deadlines(start_date=start_date, limit=8)
        deadlines.sort(key=lambda d: (str(d.get('due_at') or ''), str(d.get('title') or '')))
        plan = study_kit.build_study_plan(
            due_items=due, mastery_topics=topics, minutes_per_day=minutes_per_day, days=days,
            start=start_date, loose_ends=loose, learner_name=profile.get('name') or '',
            deadlines=deadlines, busy_blocks=busy_blocks,
            timezone=history_db._learner_local_tz(), start_hour=start_hour,
        )
        items = history_db.replace_generated_plan(plan, start_hour=start_hour)
        return plan, items
    except ValueError:
        raise


def render_manifest_bytes():
    """Serve the PWA manifest with the learner's saved UI language and direction."""
    try:
        data = json.loads((ROOT / 'web' / 'manifest.webmanifest').read_text(encoding='utf-8'))
    except Exception:
        data = {'name': 'Zivo - AI tutor', 'short_name': 'Zivo', 'start_url': '/', 'display': 'standalone'}
    lang = 'en'
    try:
        profile = history_db.get_learner_profile()
        prefs = profile.get('prefs') if isinstance(profile, dict) and isinstance(profile.get('prefs'), dict) else {}
        lang = learner_style.clean_ui_language(prefs.get('ui_language') or 'en')
    except Exception:
        lang = 'en'
    data['lang'] = lang
    data['dir'] = 'rtl' if lang in learner_style.RTL_LANGUAGES else 'ltr'
    return json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')


# ── Voice-only quiz state (in-memory, bounded, TTL) ────────────────────────
VOICE_QUIZ_TTL_SEC = 3600
VOICE_QUIZ_MAX = 32
voice_quiz_sessions = {}
VOICE_QUIZ_LOCK = threading.Lock()


def _voice_quiz_shared_enabled():
    try:
        import runtime_state
        return bool(runtime_state.enabled())
    except Exception:
        return False


def _voice_quiz_get(qid):
    key = _tkey(qid)
    if _voice_quiz_shared_enabled():
        try:
            import runtime_state
            val = runtime_state.get_voice_quiz(key)
            return dict(val) if isinstance(val, dict) else None
        except Exception as e:
            print('[voice_quiz] shared load failed: %r' % (e,), flush=True)
            return None
    with VOICE_QUIZ_LOCK:
        val = voice_quiz_sessions.get(key)
        return val if isinstance(val, dict) else None


def _voice_quiz_put(qid, state):
    key = _tkey(qid)
    if _voice_quiz_shared_enabled():
        try:
            import runtime_state
            runtime_state.put_voice_quiz(key, dict(state), ttl_sec=VOICE_QUIZ_TTL_SEC)
            return
        except Exception as e:
            print('[voice_quiz] shared save failed: %r' % (e,), flush=True)
            raise RuntimeError('Could not save voice quiz session') from e
    with VOICE_QUIZ_LOCK:
        voice_quiz_sessions[key] = state


def _voice_quiz_delete(qid):
    key = _tkey(qid)
    if _voice_quiz_shared_enabled():
        try:
            import runtime_state
            return bool(runtime_state.delete_voice_quiz(key))
        except Exception as e:
            print('[voice_quiz] shared delete failed: %r' % (e,), flush=True)
            return False
    with VOICE_QUIZ_LOCK:
        return voice_quiz_sessions.pop(key, None) is not None


def _voice_quiz_clear_tenant():
    with VOICE_QUIZ_LOCK:
        cleared = _tenant_clear(voice_quiz_sessions)
    if _voice_quiz_shared_enabled():
        try:
            import runtime_state
            cleared += int(runtime_state.clear_voice_quiz_schema(tenant.current_schema()) or 0)
        except Exception as e:
            print('[voice_quiz] shared clear failed: %r' % (e,), flush=True)
    return cleared


def _voice_quiz_prune(now=None):
    if _voice_quiz_shared_enabled():
        return
    now = now or time.time()
    with VOICE_QUIZ_LOCK:
        for qid in [k for k, v in voice_quiz_sessions.items() if now - v.get('created', now) > VOICE_QUIZ_TTL_SEC]:
            voice_quiz_sessions.pop(qid, None)
        if len(voice_quiz_sessions) > VOICE_QUIZ_MAX:
            for qid, _ in sorted(voice_quiz_sessions.items(), key=lambda kv: kv[1].get('created', 0))[:len(voice_quiz_sessions) - VOICE_QUIZ_MAX]:
                voice_quiz_sessions.pop(qid, None)


def _profile_voice_prefs():
    """Saved voice language/voice prefs for endpoints that synthesize outside /api/chat."""
    try:
        profile = history_db.get_learner_profile()
        prefs = profile.get('prefs') if isinstance(profile, dict) and isinstance(profile.get('prefs'), dict) else {}
        return prefs.get('voice_language'), prefs.get('tts_voice')
    except Exception:
        return None, None


def _voice_quiz_next_payload(qid, state, *, prefix_say=''):
    items = state.get('items') or []
    idx = int(state.get('index') or 0)
    if idx >= len(items):
        return {'quiz_id': qid, 'done': True, 'index': idx, 'total': len(items), 'say': prefix_say}
    item = items[idx]
    spoken = voice_quiz.spoken_item(idx, len(items), item)
    say = ((prefix_say + ' ') if prefix_say else '') + spoken
    return {'quiz_id': qid, 'done': False, 'index': idx, 'total': len(items),
            'item': voice_quiz.item_public(item), 'say': say, 'question_say': spoken}


# ── Local events, webhooks and review-due watcher ──────────────────────────
_review_due_lock = threading.Lock()
_review_due_last_sig = {}
_tenant_hubs = {}
_TENANT_HUBS_LOCK = threading.Lock()


def _current_hub():
    """EventHub ring scoped to the current tenant (public owner reuses event_hub.HUB)."""
    sc = tenant.current_schema()
    if sc == 'public':
        return event_hub.HUB
    with _TENANT_HUBS_LOCK:
        h = _tenant_hubs.get(sc)
        if h is None:
            h = event_hub.EventHub()
            _tenant_hubs[sc] = h
        return h


def _clear_tenant_hub():
    sc = tenant.current_schema()
    if sc == 'public':
        event_hub.HUB.clear()
    else:
        with _TENANT_HUBS_LOCK:
            h = _tenant_hubs.pop(sc, None)
        if h is not None:
            try:
                h.clear()
            except Exception:
                pass
    try:
        import runtime_state
        if runtime_state.enabled():
            runtime_state.clear_events_schema(sc)
    except Exception as e:
        print('[events] shared clear failed: %r' % (e,), flush=True)


def _reset_review_due_sig():
    global _review_due_last_sig
    sc = tenant.current_schema()
    with _review_due_lock:
        if isinstance(_review_due_last_sig, dict):
            _review_due_last_sig.pop(sc, None)


def _clear_tenant_caches():
    """Clear this tenant's derived TTS/diagram caches (never other tenants' dirs)."""
    out = {}
    try:
        out['tts_cache_cleared'] = tts_cache.clear_cache()
    except Exception:
        pass
    try:
        out['diagram_cache_cleared'] = clear_diagram_cache()
    except Exception:
        pass
    try:
        import voice_review as _vr
        _vr.clear_voice_review_sessions(schema=tenant.current_schema())
        out['voice_review_sessions_cleared'] = True
    except Exception:
        pass
    try:
        out['answer_cache_cleared'] = history_db.clear_answer_cache()
    except Exception:
        pass
    return out


def _dispatch_webhooks(event):
    """Enqueue one event durably to ``public.webhook_outbox`` for ``eta-io`` delivery."""
    try:
        import webhook_queue as _wq
        with history_db._connect() as _wq_conn:
            return int(_wq.enqueue_event(_wq_conn, str((event or {}).get('name') or ''), (event or {}).get('payload') or {}) or 0)
    except Exception as e:
        print('[events] ETA webhook enqueue failed: %r' % (e,), flush=True)
        return 0


def emit_event(name, payload=None, dedupe_key=None):
    """Record an event (shared DB when enabled; local ring fallback) and queue webhooks (never raises)."""
    ev = None
    try:
        import runtime_state
        if runtime_state.enabled():
            ev = runtime_state.append_event(tenant.current_schema(), name, payload or {})
    except Exception as e:
        print('[events] shared emit failed: %r' % (e,), flush=True)
        ev = None
    if ev is None:
        try:
            ev = _current_hub().emit(name, payload or {})
        except Exception as e:
            print('[events] emit failed: %r' % (e,), flush=True)
            return None
    try:
        import webhook_queue as _wq
        with history_db._connect() as _wq_conn:
            _wq.enqueue_event(_wq_conn, name, payload or {}, dedupe_key=dedupe_key)
    except Exception as e:
        print('[events] dispatch failed: %r' % (e,), flush=True)
    return ev


def check_review_due_event(force=False):
    """Emit review_due when due counts are nonzero and changed since the last notification."""
    global _review_due_last_sig
    try:
        summary = history_db.review_summary()
        due = int(summary.get('due_now') or 0)
    except Exception:
        return None
    _sc = tenant.current_schema()
    with _review_due_lock:
        if not isinstance(_review_due_last_sig, dict):
            _review_due_last_sig = {}
        if due <= 0:
            if _sc == 'public':
                _review_due_last_sig = None
            else:
                _review_due_last_sig.pop(_sc, None)
            return None
        sig = (due, int(summary.get('due_reviews') or 0), int(summary.get('new') or 0))
        if not force and sig == _review_due_last_sig.get(_sc):
            return None
        _review_due_last_sig[_sc] = sig
    payload = {'due_now': due, 'due_reviews': int(summary.get('due_reviews') or 0),
               'new': int(summary.get('new') or 0), 'next_due_at': summary.get('next_due_at'),
               'summary': {k: summary.get(k) for k in ('due_now', 'due_reviews', 'new', 'total_items', 'mastered') if k in summary}}
    return emit_event('review_due', payload)


def is_turn_cancelled(error):
    return 'cancelled by the learner' in str(error or '').lower()


def is_tutor_stall_error(error):
    low = str(error or '').lower()
    return ('pi tutor stalled' in low) or ('timed out waiting for the model' in low)


# ── Readiness (degraded-mode contract) ─────────────────────────────────────
def readiness_snapshot():
    """Per-subsystem readiness for /api/ready and the browser degraded-mode banner."""
    db_ok = False
    db_err = None
    try:
        h = history_db.health()
        db_ok = bool(h.get('ok', True)) if isinstance(h, dict) else False
        if isinstance(h, dict) and h.get('ok') is False:
            db_err = str(h.get('error') or 'database unavailable')[:160]
    except Exception as e:
        db_err = str(e)[:160]
    try:
        asr_ok = local_asr.asr_available()
    except Exception:
        asr_ok = False
    try:
        tts_ok = local_tts.tts_available()
    except Exception:
        tts_ok = False
    try:
        pi_tutor_ok = bool(pi_tutor_available())
    except Exception:
        pi_tutor_ok = False
    try:
        pi_diagram_ok = bool(pi_available())
    except Exception:
        pi_diagram_ok = False
    diagram_enabled = bool(pi_diagram_ok and flags.flag('ZIVO_PI_DIAGRAM', True))
    web_research = flags.flag('ZIVO_WEB_RESEARCH', True)
    try:
        hint_ok = bool(pi_hint_available())
    except Exception:
        hint_ok = False
    try:
        quiz_ok = bool(pi_quiz_pack_available())
    except Exception:
        quiz_ok = False
    try:
        writing_ok = bool(pi_writing_available())
    except Exception:
        writing_ok = False
    subsystems = {
        'database': {'ok': db_ok, 'label': 'History database', 'error': db_err},
        'pi_tutor': {'ok': pi_tutor_ok, 'label': 'Pi tutor'},
        'pi_diagram': {'ok': diagram_enabled, 'label': 'Diagram illustrator', 'configured': pi_diagram_ok},
        'asr': {'ok': asr_ok, 'label': 'Voice transcription'},
        'tts': {'ok': tts_ok, 'label': 'Voice playback'},
        'web_research': {'ok': web_research, 'label': 'Web research'},
    }
    try:
        reading_ok = bool(pi_reading_available())
    except Exception:
        reading_ok = False
    try:
        whiteboard_ok = bool(pi_whiteboard_available())
    except Exception:
        whiteboard_ok = False
    try:
        selection_ok = bool(pi_selection_available())
    except Exception:
        selection_ok = False
    try:
        notes_ok = bool(pi_notes_available())
    except Exception:
        notes_ok = False
    features_extra = {'reading_coach': reading_ok, 'whiteboard_check': whiteboard_ok,
                      'selection_actions': selection_ok, 'saved_selections': True,
                      'notes_studio': notes_ok}
    messages = []
    if not db_ok:
        messages.append('History database is unavailable' + ((': ' + db_err) if db_err else '') + '.')
    if not pi_tutor_ok:
        messages.append('Pi tutor is not ready. New answers need Pi and the provider key.')
    if not web_research:
        messages.append('Web research is off.')
    if not diagram_enabled:
        messages.append('Diagram illustrator is off.')
    if not asr_ok:
        messages.append('Voice transcription is unavailable; typing still works.')
    if not tts_ok:
        messages.append('Voice playback is unavailable; replies stay text.')
    try:
        jobs_stats = job_service.fleet_stats()
    except Exception:
        jobs_stats = None
    ready = bool(db_ok and pi_tutor_ok)
    return {
        'ok': ready, 'ready': ready, 'subsystems': subsystems, 'messages': messages,
        'jobs': jobs_stats,
        'features': {'web_research': web_research, 'diagram': diagram_enabled, 'voice': bool(asr_ok and tts_ok),
                     'hints': hint_ok, 'quiz_pack': quiz_ok, 'writing_coach': writing_ok,
                     'live_listening': bool(asr_ok and flags.flag('ZIVO_LIVE_LISTEN', True)),
                     **features_extra},
    }


# ── Background pre-generation: first hint rung for freshly generated quick checks ──
_ANSWER_FLIGHTS = {}
_ANSWER_FLIGHT_LOCK = threading.Lock()


class _AnswerFlight:
    __slots__ = ("event", "result", "created")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result = None
        self.created = time.time()


def _finish_answer_flight(key, flight, result=None) -> None:
    if key and flight is None:
        return
    with _ANSWER_FLIGHT_LOCK:
        if flight is not None and result is not None and flight.result is None:
            flight.result = result
        if flight is not None:
            flight.event.set()
        if key and _ANSWER_FLIGHTS.get(key) is flight:
            _ANSWER_FLIGHTS.pop(key, None)


def _pregenerate_enabled():
    return flags.flag('ZIVO_PREGEN', False)


def schedule_hint_pregeneration(assistant_message_id, *, quiz=None):
    """After a reply with a new quick check, queue rung 1 of its hint ladder as a
    durable pregen_hint job so the first hint click is instant. Opt-in via ZIVO_PREGEN=1
    (the server main guard enables it); never raises and never consumes the turn response."""
    if not _pregenerate_enabled() or assistant_message_id is None:
        return False
    try:
        cached = history_db.get_quiz_hints(message_id=assistant_message_id)
        if cached.get('count', 0) > 0:
            return False
        item = history_db.get_quiz_item_internal(message_id=assistant_message_id)
        if not item or not item.get('question') or not item.get('options'):
            return False
        item_id = int(item['id'])
        job = studio_jobs.submit_pregen_job(item_id)
        if not job:
            return False
        print('[pregen] queued hint rung 1 item=%s session_msg=%s job=%s' % (
            item_id, assistant_message_id, job.get('id')), flush=True)
        return True
    except Exception as e:
        print('[pregen] could not schedule hint pre-generation: %r' % (e,), flush=True)
        return False


def schedule_upcoming_review_pregen(limit=2):
    """Queue first-rung hint pre-generation for the next due quiz review items."""
    if not _pregenerate_enabled():
        return 0
    try:
        queue = history_db.review_queue(mode='due', kind='quiz', limit=max(1, min(int(limit or 2) * 3, 12)))
    except Exception:
        return 0
    queued = 0
    for entry in (queue.get('items') or []):
        if queued >= max(1, int(limit or 2)):
            break
        try:
            iid = int(entry.get('id') or 0)
            if iid <= 0:
                continue
            item = history_db.get_quiz_item_internal(item_id=iid)
            if not item or not item.get('question') or len(item.get('options') or []) != 4:
                continue
            cached = history_db.get_quiz_hints(item_id=iid)
            if cached.get('count', 0) > 0:
                continue
            job = studio_jobs.submit_pregen_job(iid)
            if job:
                queued += 1
                print('[pregen] queued upcoming review hint rung 1 item=%s job=%s' % (iid, job.get('id')), flush=True)
        except Exception as e:
            print('[pregen] upcoming review schedule failed: %r' % (e,), flush=True)
    return queued


_CITATION_TOKEN_RE = re.compile(r"\[(?:Source\s+)?(\d{1,2})\]", re.I)


def sanitize_citations(text, source_count):
    """Remove dangling [N] / [Source N] tokens that do not match a stored source number."""
    if not isinstance(text, str) or not text:
        return text
    valid = set(range(1, max(0, int(source_count or 0)) + 1))

    def repl(m):
        try:
            n = int(m.group(1))
        except (TypeError, ValueError):
            return ""
        return m.group(0) if n in valid else ""
    cleaned = _CITATION_TOKEN_RE.sub(repl, text)
    if cleaned == text:
        return text
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    return cleaned


def _normalize_language_hint(language):
    lang_hint = None
    if language is not None and str(language).strip():
        try:
            lang_hint = speech_packs.normalize_language(language)
        except Exception:
            lang_hint = str(language).strip().lower()[:8] or None
    return lang_hint


def _transcribe_upload_local(audio_b64, mime, lang_hint):
    """Local ffmpeg + on-device TinyASR path (tests/dev only; production IO jobs use CPU convert)."""
    raw = base64.b64decode(audio_b64)
    ext = '.webm'
    if 'mp4' in (mime or ''): ext = '.mp4'
    elif 'wav' in (mime or ''): ext = '.wav'
    elif 'ogg' in (mime or ''): ext = '.ogg'
    fd1, inpath = tempfile.mkstemp(prefix='zivo-asr-', suffix=ext); os.close(fd1)
    fd2, wavpath = tempfile.mkstemp(prefix='zivo-asr-', suffix='.wav'); os.close(fd2)
    try:
        with open(inpath, 'wb') as f: f.write(raw)
        r = subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',inpath,'-ar','16000','-ac','1',wavpath], capture_output=True, text=True, timeout=60)
        if r.returncode != 0: raise RuntimeError('ffmpeg: ' + (r.stderr[-300:] or 'failed'))
        pcm, sr = sf.read(wavpath, dtype='float32')
        if pcm.ndim > 1: pcm = pcm.mean(axis=1).astype('float32')
        dur = len(pcm) / 16000.0
        if dur < 0.4: return '', dur, 0.0
        with open(wavpath, 'rb') as wf: wav_raw = wf.read()
        t = time.time()
        if lang_hint:
            res = local_asr.transcribe_bytes(wav_raw, filename='audio.wav', mime='audio/wav', language=lang_hint)
        else:
            res = local_asr.transcribe_bytes(wav_raw, filename='audio.wav', mime='audio/wav')
        secs = time.time() - t
        print('[asr] provider=tinyasr model=%s chars=%d secs=%.2f' % (
            local_asr.asr_model(), len(res.get('text') or ''), secs), flush=True)
        return (res.get('text') or '').strip(), dur, secs
    finally:
        for p in (inpath, wavpath):
            try: os.remove(p)
            except OSError: pass


def _transcribe_via_cpu_convert(audio_b64, mime, lang_hint):
    """Run ffmpeg strictly on eta-cpu, then transcribe the WAV on the current eta-io job."""
    import eta
    from eta.context import get_cancel_event, get_current_schema
    from eta.models import JobPriority, JobWorkload
    from eta.workflows.ops_and_ingest import NODE_ASR_CONVERT

    sc = get_current_schema() or tenant.current_schema() or "public"
    import object_store
    import uuid
    from eta.payload_store import cleanup_staged_audio

    input_key = f"eta-tmp/asr-input/{sc}/{uuid.uuid4().hex}.b64"
    object_store.put_bytes(input_key, str(audio_b64).encode("utf-8"), content_type="text/plain")
    try:
        job = eta.submit_job(
            name=NODE_ASR_CONVERT,
            payload={
                "audio_object_key": input_key,
                "mime": mime or "audio/webm",
                "language": lang_hint,
            },
            schema_name=sc,
            workload=JobWorkload.cpu,
            priority=JobPriority.HIGH,
            max_attempts=2,
        )
        try:
            timeout_sec = max(5.0, float(os.environ.get("ZIVO_ASR_CONVERT_TIMEOUT_SEC", "120")))
        except (TypeError, ValueError):
            timeout_sec = 120.0
        done = eta.wait_for_job(
            job.id,
            schema_name=sc,
            timeout_sec=timeout_sec,
            cancel_event=get_cancel_event(),
        )
    finally:
        cleanup_staged_audio(input_key)
    if done is None or done.status.value != "succeeded":
        err = (done.error if done is not None else None) or "audio conversion timed out"
        raise RuntimeError("Audio conversion failed: " + str(err)[:220])
    conv = done.result if isinstance(done.result, dict) else {}
    dur = float(conv.get("duration_sec") or 0.0)
    if conv.get("skip"):
        return "", dur, 0.0
    key = str(conv.get("object_key") or "").strip()
    if not key:
        raise RuntimeError("Audio conversion returned no normalized audio")
    try:
        wav_raw = object_store.get_bytes(key)
        if not wav_raw:
            raise RuntimeError("Normalized audio missing from storage")
        t = time.time()
        if lang_hint:
            res = local_asr.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav", language=lang_hint)
        else:
            res = local_asr.transcribe_bytes(wav_raw, filename="audio.wav", mime="audio/wav")
        secs = time.time() - t
        print('[asr] provider=tinyasr model=%s chars=%d secs=%.2f' % (
            local_asr.asr_model(), len(res.get("text") or ""), secs), flush=True)
        return (res.get("text") or "").strip(), dur, secs
    finally:
        try:
            object_store.delete(key)
        except Exception:
            pass


def transcribe_upload(audio_b64, mime, language=None):
    lang_hint = _normalize_language_hint(language)
    try:
        from eta.context import get_current_job_id
        in_eta_job = get_current_job_id() is not None
    except Exception:
        in_eta_job = False
    if in_eta_job:
        return _transcribe_via_cpu_convert(audio_b64, mime, lang_hint)
    return _transcribe_upload_local(audio_b64, mime, lang_hint)


# ── Live listening: on-device TinyASR captions while the learner speaks ──────
# The browser taps the microphone as 16 kHz mono float32 PCM and posts ~250 ms
# chunks to /api/listening/chunk. The server buffers the PCM, runs background
# TinyASR interim passes for live captions, and finalizes the full utterance
# with TinyASR on /api/listening/end. No audio leaves the server.
listen_streams = {}
LISTEN_LOCK = threading.Lock()
LISTEN_IDLE_TTL_SEC = 90.0
LISTEN_MAX_SAMPLES_PER_CHUNK = 16000 * 10  # 10 s ceiling per request; client sends ~250 ms
LISTEN_CLOUD_INTERIM_FIRST_SAMPLES = 16000 * 1  # first cloud interim after 1 s of speech
LISTEN_CLOUD_INTERIM_STEP_SAMPLES = 16000 * 1   # then refresh at most every 1 s of new speech
LISTEN_CLOUD_MAX_SAMPLES = 16000 * 600          # 10 min safety cap per live stream (38 MB float32)
LISTEN_SILENCE_FRAME_SAMPLES = 800              # 50 ms RMS frames at 16 kHz
LISTEN_OVERLAP_SAMPLES = 4800                   # 300 ms overlap only when splitting mid-speech
_LIVE_EDGE_PUNCT_RE = re.compile(r'^[.,!?;:"\'()\[\]{}\-\u2014\u2013]+|[.,!?;:"\'()\[\]{}\-\u2014\u2013]+$')
try:
    LISTEN_CLOUD_INTERIM_WINDOW_SEC = max(2.0, float(os.environ.get('ZIVO_LIVE_INTERIM_WINDOW_SEC') or 8))
except (TypeError, ValueError):
    LISTEN_CLOUD_INTERIM_WINDOW_SEC = 8.0
try:
    LISTEN_CLOUD_INTERIM_MAX_AUDIO_SEC = max(30.0, float(os.environ.get('ZIVO_LIVE_INTERIM_MAX_AUDIO_SEC') or 600))
except (TypeError, ValueError):
    LISTEN_CLOUD_INTERIM_MAX_AUDIO_SEC = 600.0
_SPOKEN_ALNUM_RE = re.compile(r'[A-Za-z0-9]')


def _norm_live_tok(tok):
    """Case-insensitive, punctuation-trimmed comparison key that preserves Unicode letters/marks."""
    return _LIVE_EDGE_PUNCT_RE.sub('', str(tok or '').strip().lower())


def _join_live_text(*parts):
    return re.sub(r'\s+', ' ', ' '.join(str(p or '').strip() for p in parts if str(p or '').strip())).strip()


def _live_tokens_match(a, b):
    """Compare two transcript tokens, tolerating case/punctuation and equal bare punctuation."""
    na = _norm_live_tok(a)
    nb = _norm_live_tok(b)
    if na or nb:
        return bool(na) and na == nb
    sa = str(a or '').strip().lower()
    return bool(sa) and sa == str(b or '').strip().lower()


def _merge_overlap_words(base_text, new_words, max_overlap=4):
    """Append new_words onto base_text, dropping a verbatim boundary overlap after a mid-speech cut."""
    base_words = str(base_text or '').split()
    add = list(new_words or [])
    if not base_words:
        return ' '.join(add).strip()
    if not add:
        return ' '.join(base_words).strip()
    max_k = min(int(max_overlap or 0), len(base_words), len(add))
    base_norm = [_norm_live_tok(w) for w in base_words]
    add_norm = [_norm_live_tok(w) for w in add]
    drop = 0
    for k in range(max_k, 0, -1):
        if any(base_norm[-k:]) and base_norm[-k:] == add_norm[:k]:
            drop = k
            break
    return ' '.join(base_words + add[drop:]).strip()


def _align_after_locked(locked_words, new_words):
    """Return the slice of new_words strictly after the already-locked prefix.

    Align the locked token sequence to the best-matching prefix of new_words
    (LCS edit distance; ties prefer more matched tokens then the shorter prefix).
    This tolerates ASR substitutions, insertions before/inside the locked prefix
    and deletions of locked tokens without rewriting locked words, duplicating
    them in the tail, or dropping genuinely new words after the boundary.
    """
    m = len(locked_words or [])
    new = list(new_words or [])
    if m == 0:
        return new
    if not new:
        return []
    n = len(new)
    prev = [0] * (n + 1)
    for lw in locked_words:
        cur = [0] * (n + 1)
        for j in range(1, n + 1):
            if _live_tokens_match(lw, new[j - 1]):
                cur[j] = prev[j - 1] + 1
            else:
                cur[j] = prev[j] if prev[j] >= cur[j - 1] else cur[j - 1]
        prev = cur
    best_j = 0
    best_cost = None
    best_matches = -1
    for j in range(n + 1):
        # Equivalent to insert/delete cost 1, substitution cost 2 (maximize LCS,
        # then prefer the shortest consumed prefix so drifted tail words stay).
        cost = m + j - 2 * prev[j]
        matches = prev[j]
        if (best_cost is None or cost < best_cost
                or (cost == best_cost and matches > best_matches)):
            best_cost = cost
            best_matches = matches
            best_j = j
    return new[best_j:]


def _tail_is_silent(pcm, sr=16000):
    arr = np.asarray(pcm, dtype='float32').reshape(-1)
    if arr.size == 0:
        return True
    tail = arr[-min(arr.size, int(sr * 0.20)):]
    rms = float(np.sqrt(np.mean(tail * tail)))
    return rms <= 0.012


def _slice_pcm(pcm_parts, start_sample, end_sample):
    """Extract pcm[start_sample:end_sample] across chunk buffers without concatenating the full stream."""
    lo = max(0, int(start_sample or 0))
    hi = max(lo, int(end_sample or 0))
    if hi <= lo:
        return np.zeros(0, dtype='float32')
    out = []
    pos = 0
    for part in list(pcm_parts or []):
        arr = np.asarray(part, dtype='float32').reshape(-1)
        nxt = pos + int(arr.size)
        if nxt <= lo:
            pos = nxt
            continue
        if pos >= hi:
            break
        s0 = max(0, lo - pos)
        s1 = min(int(arr.size), hi - pos)
        if s1 > s0:
            out.append(arr[s0:s1])
        pos = nxt
    if not out:
        return np.zeros(0, dtype='float32')
    return np.concatenate(out) if len(out) > 1 else out[0].copy()


def _find_segment_split(seg_pcm, window_max, available, min_cut=0):
    """Pick a clean phrase split inside seg_pcm (len <= window_max).

    ``min_cut`` is the minimum sample offset that may be cut; the caller sets it
    to the end of the audio already covered by committed/locked words so a
    rollover never restarts before locked text and re-commits it.

    Returns (cut_samples, next_offset_samples, had_overlap) or None when the
    active segment still has room and no clean pause boundary is needed yet.
    """
    n = int(seg_pcm.size)
    min_cut_samples = min(n, max(0, int(min_cut or 0)))
    if n <= 0 or available < int(0.70 * window_max):
        return None
    frame = LISTEN_SILENCE_FRAME_SAMPLES
    n_frames = n // frame
    if n_frames >= 8:
        trimmed = seg_pcm[:n_frames * frame].reshape(n_frames, frame)
        rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
        peak = float(np.percentile(rms, 90))
    else:
        rms = np.zeros(0, dtype='float32')
        peak = 0.0
    if peak < 0.005:
        if available >= window_max:
            return n, n, False
        return None
    thresh = max(0.006, min(0.020, peak * 0.12))
    min_frame = max(0, int(0.40 * window_max) // frame)
    # Prefer the rightmost quiet pause (>= 150 ms) so each phrase commits cleanly at a sentence/clause break.
    run = 0
    for idx in range(n_frames - 1, min_frame - 1, -1):
        if float(rms[idx]) <= thresh:
            run += 1
            if run >= 3:
                p_start = idx
                p_end = idx + run
                # Keep scanning left while still silent so we land near the middle of the full pause.
                while p_start > min_frame and float(rms[p_start - 1]) <= thresh:
                    p_start -= 1
                cut = min(n, ((p_start + p_end) // 2) * frame)
                if cut > 0:
                    if cut >= min_cut_samples:
                        return cut, cut, False
                    if min_cut_samples < p_end * frame:
                        # The floor is inside this silent run: cut at the floor instead of
                        # discarding the clean pause and forcing an overlapping fallback.
                        return min_cut_samples, min_cut_samples, False
                    # Earlier pauses all cut before the locked audio, so skip straight to the overlap fallback.
                    break
        else:
            run = 0
    if available < window_max:
        return None
    # Continuous speech hit the window cap with no clear pause: cut at the quietest 100 ms dip
    # with a small overlap so boundary words are not sliced in half, then deduplicate on commit.
    # Never cut before the audio whose words are already locked.
    max_idx = max(0, n_frames - 2)
    lo_f = max(0, int(0.55 * window_max) // frame, (min_cut_samples + frame - 1) // frame)
    lo_f = min(lo_f, max_idx)
    hi_f = max(lo_f, min(max_idx, max(0, int(0.88 * window_max) // frame)))
    best_f = hi_f
    best_e = float('inf')
    if n_frames >= 2:
        for idx in range(lo_f, max(lo_f, hi_f) + 1):
            e = float(rms[idx]) + (float(rms[idx + 1]) if idx + 1 < n_frames else float(rms[idx]))
            if e < best_e:
                best_e = e
                best_f = idx
        cut = min(n, max(frame * 2, (best_f + 1) * frame))
        if cut < min_cut_samples:
            cut = n
    else:
        cut = n
    min_next = max(1, int(0.35 * window_max))
    next_off = max(min_next, cut - LISTEN_OVERLAP_SAMPLES)
    if next_off >= cut:
        return cut, cut, False
    return cut, next_off, True


def count_spoken_words(text):
    """Count spoken words: whitespace tokens that contain at least one letter or digit."""
    return sum(1 for tok in str(text or '').split() if _SPOKEN_ALNUM_RE.search(tok))


def speech_wpm(words, audio_sec):
    """Words per minute for a transcript spoken over ``audio_sec`` seconds (0 if too short)."""
    try:
        w = int(words or 0); sec = float(audio_sec or 0.0)
    except (TypeError, ValueError):
        return 0
    if w <= 0 or sec < 0.25:
        return 0
    return int(round(w * 60.0 / sec))

def _close_live_listen(item, finalize=False):
    """Finalize (optional) or discard one live stream and release its PCM buffer."""
    if item is None:
        return ''
    with item['lock']:
        if item.get('closed'):
            return item.get('final_text') or ''
        item['closed'] = True
        final = (item.get('final_text') or item.get('partial_text') or '') if finalize else ''
        item['pcm_parts'] = []
        final = re.sub(r'\s+', ' ', str(final or '')).strip()
        item['final_text'] = final
        return final

def _prune_listen_streams(now=None):
    now = now or time.time()
    stale = []
    with LISTEN_LOCK:
        for k in [k for k, v in listen_streams.items()
                  if now - v.get('updated', v.get('created', now)) > LISTEN_IDLE_TTL_SEC]:
            stale.append(listen_streams.pop(k))
    for item in stale:
        _close_live_listen(item, finalize=False)
    return len(stale)

def _tail_pcm(pcm_parts, max_samples):
    """Return the most recent max_samples of the live PCM buffer (bounded interim window)."""
    try:
        need = max(0, int(max_samples))
    except (TypeError, ValueError):
        need = 0
    if need <= 0:
        return np.zeros(0, dtype='float32')
    chunks = []
    for part in reversed(list(pcm_parts or [])):
        arr = np.asarray(part, dtype='float32').reshape(-1)
        if arr.size == 0:
            continue
        take = arr[-need:] if arr.size > need else arr
        chunks.append(take)
        need -= int(take.size)
        if need <= 0:
            break
    if not chunks:
        return np.zeros(0, dtype='float32')
    chunks.reverse()
    return np.concatenate(chunks)

def start_live_listen(language=None):
    """Open one TinyASR live stream buffer; stale streams are closed first."""
    if not flags.flag('ZIVO_LIVE_LISTEN', True):
        raise local_asr.AsrError(
            'Live listening is disabled on this server (ZIVO_LIVE_LISTEN=0).')
    _prune_listen_streams()
    with LISTEN_LOCK:
        old = [listen_streams.pop(k) for k in _tenant_keys(listen_streams)]
    for item in old:
        _close_live_listen(item, finalize=False)
    t0 = time.time()
    if not local_asr.asr_available():
        raise local_asr.AsrError(
            'On-device TinyASR is not ready: ' + (local_asr.unavailable_reason() or 'model files missing'))
    lang_hint = None
    if language is not None and str(language).strip():
        try:
            lang_hint = speech_packs.normalize_language(language)
        except Exception:
            lang_hint = str(language).strip().lower()[:8] or None
    lid = uuid.uuid4().hex[:16]
    item = {'id': lid, 'provider': 'tinyasr', 'lock': threading.Lock(),
            'created': t0, 'updated': t0, 'samples': 0, 'last_text': '',
            'last_committed': '', 'last_tentative': '', 'language': lang_hint,
            'closed': False, 'final_text': '', 'pcm_parts': [],
            'partial_text': '', 'submitting': False,
            'base_committed': '', 'seg_start': 0, 'seg_committed': [],
            'prev_words': [], 'prev_seg_had_overlap': False,
            'interim_audio_samples': 0, 'interim_calls': 0,
            'last_submit_samples': 0, 'last_submit_time': 0.0}
    with LISTEN_LOCK:
        listen_streams[_tkey(lid)] = item
    print('[listen] start id=%s provider=tinyasr model=%s lang=%s' % (
        lid, local_asr.asr_model(), lang_hint or 'auto'), flush=True)
    return item

def _apply_live_interim(item, text, snap_start, pcm_snapshot, is_closing=False,
                        next_seg_start=None, had_overlap=False):
    """Merge one interim transcript monotonically into committed + tentative state."""
    if item.get('closed') or snap_start != int(item.get('seg_start', 0) or 0):
        return
    clean = re.sub(r'\s+', ' ', str(text or '')).strip()
    words = clean.split() if clean else []
    base = str(item.get('base_committed') or '')
    locked = list(item.get('seg_committed') or [])
    prev_words = list(item.get('prev_words') or [])
    if is_closing:
        tail_words = _align_after_locked(locked, words)
        seg_all = locked + tail_words
        if item.get('prev_seg_had_overlap'):
            base = _merge_overlap_words(base, seg_all)
        else:
            base = _join_live_text(base, ' '.join(seg_all))
        item['base_committed'] = base
        item['seg_start'] = int(next_seg_start) if next_seg_start is not None else snap_start
        item['seg_committed'] = []
        item['prev_words'] = []
        item['prev_seg_had_overlap'] = bool(had_overlap)
        item['last_committed'] = base
        item['last_tentative'] = ''
        item['partial_text'] = base
        item['last_text'] = base
        item['updated'] = time.time()
        return
    tail_words = _align_after_locked(locked, words)
    prev_tail = _align_after_locked(locked, prev_words)
    lcp = 0
    for a, b in zip(prev_tail, tail_words):
        if _live_tokens_match(a, b):
            lcp += 1
        else:
            break
    # Hold back the final active token while speech is still ongoing so mid-word cuts stay tentative.
    max_commit = len(tail_words) if _tail_is_silent(pcm_snapshot) else max(0, len(tail_words) - 1)
    commit_n = min(lcp, max_commit)
    if commit_n > 0:
        locked.extend(tail_words[:commit_n])
    tent_words = tail_words[commit_n:]
    item['seg_committed'] = locked
    item['prev_words'] = locked + tent_words
    if item.get('prev_seg_had_overlap'):
        committed = _merge_overlap_words(base, locked)
        if not locked and tent_words:
            # Strip verbatim boundary overlap from tentative so an overlapping word never flashes twice.
            base_w = base.split()
            max_k = min(4, len(base_w), len(tent_words))
            base_n = [_norm_live_tok(w) for w in base_w]
            tent_n = [_norm_live_tok(w) for w in tent_words]
            for k in range(max_k, 0, -1):
                if any(base_n[-k:]) and base_n[-k:] == tent_n[:k]:
                    tent_words = tent_words[k:]
                    break
    else:
        committed = _join_live_text(base, ' '.join(locked))
    tentative = ' '.join(tent_words).strip()
    if committed and tentative:
        tentative_out = ' ' + tentative
    else:
        tentative_out = tentative
    combined = committed + tentative_out
    item['last_committed'] = committed
    item['last_tentative'] = tentative_out
    item['partial_text'] = combined
    item['last_text'] = combined
    item['updated'] = time.time()

def _cloud_interim_worker(item, lid, pcm_snapshot, snap_start=0, is_closing=False,
                          next_seg_start=None, had_overlap=False):
    """Transcribe an in-progress cloud live segment in the background for stable live captions."""
    try:
        lang_hint = item.get('language')
        if lang_hint:
            res = local_asr.transcribe_pcm(pcm_snapshot, language=lang_hint, fast=True)
        else:
            res = local_asr.transcribe_pcm(pcm_snapshot, fast=True)
        text = re.sub(r'\s+', ' ', str(res.get('text') or '')).strip()
        with item['lock']:
            _apply_live_interim(item, text, snap_start, pcm_snapshot, is_closing=is_closing,
                                next_seg_start=next_seg_start, had_overlap=had_overlap)
    except Exception as e:
        print('[listen] cloud interim failed id=%s: %r' % (lid, e), flush=True)
    finally:
        with item['lock']:
            item['submitting'] = False

def _feed_cloud_live_listen(item, pcm, skip_interim=False):
    with item['lock']:
        if item.get('closed'):
            return None
        samples = int(item.get('samples', 0))
        if samples < LISTEN_CLOUD_MAX_SAMPLES:
            item['pcm_parts'].append(np.asarray(pcm, dtype='float32').reshape(-1).copy())
            samples += int(len(pcm))
            item['samples'] = samples
        item['updated'] = time.time()
        now = time.time()
        last_sub = int(item.get('last_submit_samples', 0) or 0)
        seg_start = int(item.get('seg_start', 0) or 0)
        available = max(0, samples - seg_start)
        step = LISTEN_CLOUD_INTERIM_FIRST_SAMPLES if last_sub == 0 else LISTEN_CLOUD_INTERIM_STEP_SAMPLES
        budget_samples = int(LISTEN_CLOUD_INTERIM_MAX_AUDIO_SEC * 16000)
        if (not skip_interim and not item.get('submitting') and available > 0
                and (samples - last_sub) >= step
                and (now - float(item.get('last_submit_time', 0.0) or 0.0)) >= 0.4
                and int(item.get('interim_audio_samples', 0) or 0) < budget_samples):
            window_max = int(LISTEN_CLOUD_INTERIM_WINDOW_SEC * 16000)
            seg_end = min(samples, seg_start + window_max)
            seg_pcm = _slice_pcm(item['pcm_parts'], seg_start, seg_end)
            # Locked words came from the snapshot ending at last_submit_samples;
            # never roll the segment start to before that audio or those words
            # would be transcribed and committed a second time.
            min_cut = max(0, last_sub - seg_start)
            split = _find_segment_split(seg_pcm, window_max, available, min_cut=min_cut)
            is_closing = False
            next_seg_start = None
            had_overlap = False
            if split is not None:
                cut, next_off, had_overlap = split
                pcm_snapshot = seg_pcm[:cut].copy()
                is_closing = True
                next_seg_start = seg_start + next_off
            else:
                pcm_snapshot = seg_pcm
            if pcm_snapshot.size > 0:
                item['submitting'] = True
                # Track the absolute end of the submitted snapshot (not total
                # received samples: after an early pause cut, later buffered
                # audio has not been transcribed/locked yet).
                item['last_submit_samples'] = seg_start + int(pcm_snapshot.size)
                item['last_submit_time'] = now
                item['interim_audio_samples'] = int(item.get('interim_audio_samples', 0) or 0) + int(pcm_snapshot.size)
                item['interim_calls'] = int(item.get('interim_calls', 0) or 0) + 1
                lid = item.get('id')
                threading.Thread(
                    target=_cloud_interim_worker,
                    args=(item, lid, pcm_snapshot, seg_start, is_closing, next_seg_start, had_overlap),
                    name='zivo-listen-interim', daemon=True,
                ).start()
        committed = str(item.get('last_committed') or '')
        tentative = str(item.get('last_tentative') or '')
        text = committed + tentative
        if not text:
            fallback = str(item.get('partial_text') or '')
            tentative = fallback
            text = fallback
        item['last_text'] = text
        audio_sec = round(samples / 16000.0, 2)
        words = count_spoken_words(text)
        return {'committed': committed, 'tentative': tentative, 'text': text,
                'samples': samples, 'audio_sec': audio_sec,
                'words': words, 'wpm': speech_wpm(words, audio_sec)}

def feed_live_listen(lid, pcm, skip_interim=False):
    """Feed one float32 PCM chunk; return the growing stabilized transcript."""
    with LISTEN_LOCK:
        item = listen_streams.get(_tkey(lid))
    if item is None:
        return None
    return _feed_cloud_live_listen(item, pcm, skip_interim=bool(skip_interim))

def end_live_listen(lid):
    """Finalize a live stream with on-device TinyASR (None if unknown)."""
    with LISTEN_LOCK:
        item = listen_streams.pop(_tkey(lid), None)
    if item is None:
        return None
    t0 = time.time()
    with item['lock']:
        item['closed'] = True
        parts = item.get('pcm_parts') or []
        snapshot = np.concatenate(parts) if parts else np.zeros(0, dtype='float32')
        partial = str(item.get('partial_text') or item.get('last_text') or '')
        samples = int(item.get('samples', 0) or 0)
        item['pcm_parts'] = []
    audio_sec = round(samples / 16000.0, 2)
    text = re.sub(r'\s+', ' ', partial).strip()
    # No wait on an in-flight interim call: end already marked the stream closed
    # (late interim results are ignored) and the final pass runs on its own
    # snapshot, so waiting only added up to 2 s to the stop-to-process gap.
    asr_sec = 0.0
    if samples > 0:
        try:
            _lf_lang = item.get('language')
            if _lf_lang:
                res = local_asr.transcribe_pcm(snapshot, language=_lf_lang, fast=False)
            else:
                res = local_asr.transcribe_pcm(snapshot, fast=False)
            text = re.sub(r'\s+', ' ', str(res.get('text') or '')).strip()
            asr_sec = float(res.get('secs') or 0.0)
            print('[asr] provider=tinyasr live-final id=%s chars=%d secs=%.2f' % (
                lid, len(text), asr_sec), flush=True)
        except Exception as e:
            print('[listen] cloud final failed id=%s: %r' % (lid, e), flush=True)
            if not text:
                raise
    with item['lock']:
        item['final_text'] = text
        item['last_text'] = text
        item['updated'] = time.time()
        item['submitting'] = False
    words = count_spoken_words(text)
    wpm = speech_wpm(words, audio_sec)
    print('[listen] end id=%s provider=tinyasr words=%d audio=%.2fs wpm=%d finish=%.2fs' % (
        lid, words, audio_sec, wpm, time.time() - t0), flush=True)
    return {'id': lid, 'text': text, 'committed': text, 'tentative': '',
            'audio_sec': audio_sec, 'words': words, 'wpm': wpm,
            'asr_sec': round(asr_sec, 3),
            'finish_sec': round(time.time() - t0, 3)}

def cancel_live_listen(lid):
    """Discard a live stream without finalizing (learner cancelled the recording)."""
    with LISTEN_LOCK:
        item = listen_streams.pop(_tkey(lid), None)
    if item is None:
        return False
    _close_live_listen(item, finalize=False)
    print('[listen] cancel id=%s' % lid, flush=True)
    return True


def pi_diagram_allowed_here():
    """Pi's illustrator runs a shell-capable agent and can read its env/files.

    Keep it enabled for the owner/local public workspace only until it is OS-sandboxed;
    non-public tenants still get the tutor's rough SVG (llm diagram_engine) instead.
    Operators can explicitly opt in after sandboxing with ZIVO_PI_DIAGRAM_ANY_TENANT=1.
    """
    if tenant.current_schema() == 'public':
        return True
    return flags.flag('ZIVO_PI_DIAGRAM_ANY_TENANT', False)


def _resolve_diagram_style(profile=None, requested=None):
    """Resolve the illustrator style from an explicit request or saved profile preference."""
    raw = str(requested or '').strip().lower()
    if raw in ('clean', 'cartoon'):
        return raw
    if not isinstance(profile, dict):
        try:
            profile = history_db.get_learner_profile()
        except Exception:
            profile = {}
    pref = str((profile or {}).get('diagram_style') or ((profile or {}).get('prefs') or {}).get('diagram_style') or '').strip().lower()
    return 'cartoon' if pref == 'cartoon' else 'clean'


def start_diagram_job(question, explanation, quiz, rough_svg, raw_reply, sid, recovery=False, message_id=None, style='clean'):
    """Queue the slow Pi illustrator through the native ETA job service; returns the job id."""
    return studio_jobs.submit_diagram_job(
        question, explanation, quiz, rough_svg, raw_reply, sid,
        recovery=bool(recovery), message_id=message_id, style=style,
    )


# Live working-trace registry: while Pi runs a tutor turn, its real reasoning
# stream is collected here and polled by the browser so the thinking row shows what
# is actually happening behind the scenes (auto-scrolling, non-interactive).
progress_jobs = {}
PROGRESS_LOCK = threading.Lock()
active_chat_cancels = {}
CHAT_CANCEL_LOCK = threading.Lock()
PROGRESS_TTL_SEC = 180
PROGRESS_MAX_ACTIVE = 64
TRACE_MAX_CHARS = 9000

def _prune_progress(now=None):
    now = now or time.time()
    for k in [k for k, v in progress_jobs.items()
              if now - v.get('updated', v.get('started', now)) > PROGRESS_TTL_SEC]:
        progress_jobs.pop(k, None)
    if len(progress_jobs) > PROGRESS_MAX_ACTIVE:
        for k, _ in sorted(progress_jobs.items(), key=lambda kv: kv[1].get('updated', 0))[:len(progress_jobs) - PROGRESS_MAX_ACTIVE]:
            progress_jobs.pop(k, None)

_STREAM_PARTIAL_MARKER_RE = re.compile(
    r'\[\[\s*/?\s*(?:Q(?:U(?:I(?:Z)?)?)?|D(?:I(?:A(?:G(?:R(?:A(?:M)?)?)?)?)?)?|S(?:T(?:U(?:D(?:Y)?)?)?)?|F(?:O(?:L(?:L(?:O(?:W(?:U(?:P)?)?)?)?)?)?)?|P(?:A(?:T(?:H)?)?)?|L(?:E(?:S(?:S(?:O(?:N)?)?)?)?)?)?\s*\]?$',
    re.IGNORECASE,
)

def _visible_stream_text(raw_text):
    """Return the safe visible portion of a partial Pi reply.

    Strips block markers and their payloads, incomplete marker tails and document
    citation tokens so quizzes, SVG markup or JSON never flash in the live answer.
    """
    raw = str(raw_text or '').replace('\r\n', '\n').replace('\r', '\n')
    if not raw:
        return ''
    raw = strip_long_dashes(raw)
    clean = raw
    if '[[' in raw:
        idx = raw.rfind('[[')
        if idx != -1 and _STREAM_PARTIAL_MARKER_RE.match(raw[idx:]):
            raw = raw[:idx]
        try:
            parsed, _issues = parse_blocks_with_issues(raw)
            clean = parsed.get('text') or ''
        except Exception:
            clean = raw
    try:
        clean = doc_retrieval.strip_citation_tokens(clean)
    except Exception:
        pass
    return clean.strip()

def _start_progress(tid, effort=None, reasoning_why=None, reasoning_mode=None):
    if not tid:
        return
    now = time.time()
    tk = _tkey(tid)
    snap = {'id': tid, 'phase': 'starting', 'thinking': '', 'thinking_chars': 0,
            'answer_chars': 0, 'events': 0, 'started': now, 'updated': now,
            'done': False, 'error': None,
            'effort': effort, 'reasoning_why': reasoning_why,
            'reasoning_mode': reasoning_mode}
    with PROGRESS_LOCK:
        _prune_progress(now)
        progress_jobs[tk] = snap
    _sync_progress_remote(tk, snap, force=True)

def _trace_line(p, line):
    """Append one short research/tool progress line to the live trace buffer."""
    line = strip_long_dashes(str(line or '')).strip()
    if not line:
        return
    cur = p.get('thinking') or ''
    if cur and not cur.endswith('\n'):
        cur += '\n'
    if cur:
        cur += '\n'
    buf = cur + line
    if len(buf) > TRACE_MAX_CHARS:
        buf = buf[-TRACE_MAX_CHARS:]
    p['thinking'] = buf
    p['_needs_break'] = True

def _trace_event(tid, ev):
    if not tid or not isinstance(ev, dict):
        return
    with PROGRESS_LOCK:
        p = progress_jobs.get(_tkey(tid))
        if p is None or p.get('done'):
            return
        now = time.time()
        p['updated'] = now
        p['events'] = int(p.get('events', 0)) + 1
        typ = ev.get('type')
        if typ == 'phase':
            ph = ev.get('phase')
            if ph == 'writing':
                p['phase'] = 'writing'
            elif ph == 'thinking' and p.get('phase') != 'writing':
                p['phase'] = 'thinking'
        elif typ == 'thinking':
            delta = strip_long_dashes(str(ev.get('delta') or ''))
            if delta:
                buf = p.get('thinking') or ''
                if p.get('_needs_break'):
                    if buf and not buf.endswith('\n'):
                        buf += '\n\n'
                    p['_needs_break'] = False
                buf += delta
                if len(buf) > TRACE_MAX_CHARS:
                    buf = buf[-TRACE_MAX_CHARS:]
                p['thinking'] = buf
                p['thinking_chars'] = int(p.get('thinking_chars', 0)) + len(delta)
                if p.get('phase') != 'writing':
                    p['phase'] = 'thinking'
        elif typ == 'answer':
            try:
                p['answer_chars'] = int(p.get('answer_chars', 0)) + int(ev.get('chars') or 0)
            except Exception:
                pass
            p['phase'] = 'writing'
        elif typ == 'compact_start':
            reason = str(ev.get('reason') or 'threshold')
            if p.get('phase') != 'writing':
                p['phase'] = 'compacting'
            if reason == 'overflow':
                _trace_line(p, 'The last reply went over the context limit. Compacting earlier turns and retrying.')
            elif reason == 'manual':
                _trace_line(p, 'Compacting the conversation into a shorter memory.')
            else:
                _trace_line(p, 'The chat is getting long. Compacting earlier turns into a short memory summary.')
        elif typ == 'compact_end':
            if ev.get('ok'):
                try:
                    tb = int(ev.get('tokens_before') or 0); ta = int(ev.get('tokens_after') or 0)
                except Exception:
                    tb = 0; ta = 0
                if tb > 0 and ta > 0 and ta < tb:
                    _trace_line(p, 'Compacted earlier turns: %s to %s tokens. Continuing with the summary.' % (format(tb, ','), format(ta, ',')))
                else:
                    try:
                        sc = int(ev.get('summary_chars') or 0)
                    except Exception:
                        sc = 0
                    _trace_line(p, 'Compacted earlier turns into a memory summary%s. Continuing.' % ((' of %s characters' % format(sc, ',')) if sc > 0 else ''))
            else:
                err = strip_long_dashes(str(ev.get('error') or '')).strip()[:120]
                _trace_line(p, 'Compaction did not finish%s. Continuing with the current context.' % ((': ' + err) if err else ''))
            if p.get('phase') != 'writing':
                p['phase'] = 'thinking'
        elif typ == 'tool_start':
            name = str(ev.get('name') or '')
            args = ev.get('args') if isinstance(ev.get('args'), dict) else {}
            if p.get('phase') != 'writing':
                p['phase'] = 'searching'
            if name == 'web_research':
                q = strip_long_dashes(str(args.get('query') or '')).strip()
                urls = args.get('urls') if isinstance(args.get('urls'), list) else []
                if q and urls:
                    _trace_line(p, 'Searching the web for "%s" and reading %d link%s.' % (q[:160], len(urls), '' if len(urls) == 1 else 's'))
                elif q:
                    _trace_line(p, 'Searching the web for "%s".' % q[:160])
                elif urls:
                    _trace_line(p, 'Reading %d shared link%s.' % (len(urls), '' if len(urls) == 1 else 's'))
                else:
                    _trace_line(p, 'Searching the web.')
            elif name == 'search_documents':
                q = strip_long_dashes(str(args.get('query') or '')).strip()
                att = strip_long_dashes(str(args.get('attachment') or '')).strip()
                where = (' in %s' % att[:80]) if att else ' in the attached files'
                _trace_line(p, 'Searching%s for "%s".' % (where, q[:160] or '...'))
            else:
                _trace_line(p, 'Running %s.' % (name or 'a tool'))
        elif typ == 'tool_end':
            name = str(ev.get('name') or '')
            ok = bool(ev.get('ok', True))
            err = strip_long_dashes(str(ev.get('error') or '')).strip()[:140]
            if name == 'web_research':
                if ok:
                    n_pages = int(ev.get('pages_read') or 0)
                    sites = []
                    for s in (ev.get('sites') or []):
                        s = str(s or '').strip()
                        if s and s not in sites:
                            sites.append(s)
                    if n_pages > 0:
                        extra = (': ' + ', '.join(sites[:5])) if sites else ''
                        _trace_line(p, 'Read %d page%s%s.' % (n_pages, '' if n_pages == 1 else 's', extra))
                    else:
                        _trace_line(p, 'Search results found; pages were not readable, checking the snippets.')
                else:
                    _trace_line(p, 'Web search failed%s. Answering without it.' % ((': ' + err) if err else ''))
            elif name == 'search_documents':
                if ok:
                    k = int(ev.get('match_count') or 0)
                    files = [str(f) for f in (ev.get('files') or []) if f]
                    if k > 0:
                        extra = (' in ' + ', '.join(files[:3])) if files else ''
                        _trace_line(p, 'Found %d matching passage%s%s.' % (k, '' if k == 1 else 's', extra))
                    else:
                        _trace_line(p, 'No passages matched those keywords; trying another angle.')
                else:
                    _trace_line(p, 'Document search failed%s.' % ((': ' + err) if err else ''))
        _sync_progress_remote(_tkey(tid), p, force=False)

SITE_ROOT = ROOT / 'site'
SITE_MIME = {
    '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8', '.txt': 'text/plain; charset=utf-8',
    '.xml': 'application/xml; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png',
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.ico': 'image/x-icon',
    '.json': 'application/json; charset=utf-8', '.webmanifest': 'application/manifest+json',
}
SITE_TEXT_SUFFIXES = {'.html', '.css', '.js', '.txt', '.xml', '.svg', '.json', '.webmanifest'}
PUBLIC_ROOT_FILES = {'/robots.txt': 'robots.txt', '/sitemap.xml': 'sitemap.xml',
                     '/llms.txt': 'llms.txt', '/llms-full.txt': 'llms-full.txt'}
PUBLIC_APP_ASSETS = {'/favicon.svg': ('assets', 'favicon.svg'), '/favicon.ico': ('assets', 'favicon.ico'),
                     '/og-image.png': ('assets', 'og-image.png'),
                     '/apple-touch-icon.png': ('assets', 'apple-touch-icon.png'),
                     '/logo-512.png': ('assets', 'logo-512.png')}
# Static files served from web/ by URL path: (relative file, content type, cache policy, extra headers).
WEB_PUBLIC_ASSETS = {
    '/upload.js': ('upload.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
    '/upload.css': ('upload.css', 'text/css; charset=utf-8', 'public, max-age=300', None),
    '/notes.js': ('notes.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
    '/notes.css': ('notes.css', 'text/css; charset=utf-8', 'public, max-age=300', None),
    '/audiobooks.js': ('audiobooks.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
    '/audiobooks.css': ('audiobooks.css', 'text/css; charset=utf-8', 'public, max-age=300', None),
    '/diagrams.js': ('diagrams.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
    '/diagrams.css': ('diagrams.css', 'text/css; charset=utf-8', 'public, max-age=300', None),
    '/numbers.js': ('numbers.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
    '/numbers.css': ('numbers.css', 'text/css; charset=utf-8', 'public, max-age=300', None),
    '/math.js': ('math.js', 'application/javascript; charset=utf-8', 'no-cache', None),
    '/richtext.js': ('richtext.js', 'application/javascript; charset=utf-8', 'no-cache', None),
    '/i18n.js': ('i18n.js', 'application/javascript; charset=utf-8', 'public, max-age=300', None),
}
WEB_PUBLIC_ASSET_PATHS = set(WEB_PUBLIC_ASSETS) | {'/manifest.webmanifest', '/favicon.ico'}

# Self-retiring service worker served only to browser service worker update fetches.
# Legacy Zivo builds registered a cache-first offline shell that could keep serving
# the removed offline page. Browsers checking for an updated /sw.js send
# "Service-Worker: script" (or Sec-Fetch-Dest: serviceworker); this replacement
# clears every cache, unregisters itself and reloads any controlled tabs onto the
# live app. Ordinary GET /sw.js requests still return 404 like any retired asset.
SW_RETIRE_SCRIPT = """'use strict';
self.addEventListener('install', function () {
  try { self.skipWaiting(); } catch (e) {}
});
self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    try {
      var names = await caches.keys();
      await Promise.all(names.map(function (name) {
        // Keep the downloaded on-device speech model across account changes.
        if (name.indexOf('zivo-tts-model') === 0) return false;
        return caches.delete(name);
      }));
    } catch (e) {}
    try { await self.clients.claim(); } catch (e) {}
    try { await self.registration.unregister(); } catch (e) {}
    try {
      var list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (var i = 0; i < list.length; i++) {
        var client = list[i];
        try {
          if (client && typeof client.navigate === 'function') await client.navigate(client.url);
        } catch (e) {}
      }
    } catch (e) {}
  })());
});
self.addEventListener('message', function (event) {
  if (event && event.source && event.source.postMessage) {
    try { event.source.postMessage({ type: 'ZIVO_OFFLINE_RETIRED' }); } catch (e) {}
  }
});
"""


def _clean_host_header(value, fallback_port=None):
    host = str(value or '').strip()
    if re.fullmatch(r'[A-Za-z0-9.\-:\[\]]{1,120}', host):
        return host
    return '127.0.0.1:%d' % (fallback_port or PORT)


def _public_bases(headers, fallback_port=None):
    """Resolve canonical base URLs for app head and public site pages.

    ``ZIVO_PUBLIC_URL`` sets the public origin of the site (used in canonical, Open Graph,
    JSON-LD, sitemap, robots.txt and llms.txt). ``ZIVO_APP_URL`` optionally sets the app
    origin; when unset, the request's Host header is used. Local preview defaults the
    site to ``<origin>/site``. Returns ``(app_base, site_base)`` without trailing slashes.
    """
    def _header(name):
        try:
            return headers.get(name) if headers is not None else ''
        except Exception:
            return ''
    host = _clean_host_header(_header('Host'), fallback_port=fallback_port)
    proto = str(_header('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
    origin = ('https' if proto == 'https' else 'http') + '://' + host
    app_env = str(os.environ.get('ZIVO_APP_URL') or '').strip().rstrip('/')
    site_env = str(os.environ.get('ZIVO_PUBLIC_URL') or '').strip().rstrip('/')
    safe_env = re.compile(r'^https?://[A-Za-z0-9.\-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~%/\-]*)?$')
    app_base = app_env if (app_env and safe_env.fullmatch(app_env) and '..' not in app_env and '@' not in app_env) else origin
    site_base = site_env if (site_env and safe_env.fullmatch(site_env) and '..' not in site_env and '@' not in site_env) else (app_base + '/site')
    return app_base, site_base


def _render_public_bytes(path, bases=None):
    """Read a static file, replacing {{APP_BASE}} / {{SITE_BASE}} tokens in text assets."""
    p = Path(path)
    data = p.read_bytes()
    if p.suffix.lower() in SITE_TEXT_SUFFIXES and bases is not None:
        text = data.decode('utf-8')
        text = text.replace('{{APP_BASE}}', bases[0]).replace('{{SITE_BASE}}', bases[1])
        data = text.encode('utf-8')
    return data


def _finish_progress(tid, error=None):
    if not tid:
        return
    tk = _tkey(tid)
    snap = None
    with PROGRESS_LOCK:
        p = progress_jobs.get(tk)
        if p is None:
            return
        p['done'] = True
        p['phase'] = 'error' if error else 'done'
        p['error'] = (str(error)[:300] if error else None)
        p['updated'] = time.time()
        snap = p
    _sync_progress_remote(tk, snap, force=True)

def _auth_session_epoch(sub):
    """Current revocation epoch for a Google account (0 when no auth row exists)."""
    sub = str(sub or '').strip()
    if not sub:
        return 0
    try:
        import trust_db
        if hasattr(trust_db, 'get_session_epoch'):
            val = trust_db.get_session_epoch(sub)
            if val is not None:
                return int(val)
    except ImportError:
        pass
    except Exception:
        pass
    try:
        history_db._ensure_auth_tables()
        with history_db._raw_connect('public') as conn:
            row = conn.execute("SELECT session_epoch FROM public.auth_users WHERE google_sub = %s", (sub,)).fetchone()
        return int(row.get('session_epoch') or 0) if row else 0
    except Exception:
        return 0


def _session_epoch_allowed(user):
    if not isinstance(user, dict) or 'epoch' not in user:
        return True
    try:
        token_epoch = int(user.get('epoch') or 0)
    except (TypeError, ValueError):
        token_epoch = 0
    sub = str(user.get('sub') or '').strip()
    if not sub:
        return False
    try:
        import trust_db
        if hasattr(trust_db, 'get_session_epoch'):
            cur = trust_db.get_session_epoch(sub)
            if cur is None:
                return token_epoch == 0
            return token_epoch == int(cur)
    except ImportError:
        pass
    except Exception:
        return False
    try:
        history_db._ensure_auth_tables()
        with history_db._raw_connect('public') as conn:
            row = conn.execute("SELECT session_epoch FROM public.auth_users WHERE google_sub = %s", (sub,)).fetchone()
        if not row:
            return token_epoch == 0
        return token_epoch == int(row.get('session_epoch') or 0)
    except Exception:
        return False


_STATIC_CACHE_LOCK = threading.Lock()
_STATIC_CACHE = {}
_STATIC_CACHE_MAX = 96


def _accepts_gzip(accept_header):
    """Return True if Accept-Encoding enables gzip (respecting q=0 opt-outs)."""
    if not accept_header:
        return False
    for part in str(accept_header).lower().split(','):
        toks = [t.strip() for t in part.split(';')]
        enc = toks[0] if toks else ''
        if enc not in ('gzip', '*'):
            continue
        q = 1.0
        for param in toks[1:]:
            if param.startswith('q='):
                try:
                    q = float(param[2:].strip())
                except ValueError:
                    q = 0.0
                break
        if q > 0.0:
            return enc == 'gzip'
    return False


def _etag_matches(inm_header, etag):
    if not inm_header or not etag:
        return False
    raw = str(inm_header).strip()
    if raw == '*':
        return True
    target = etag.removeprefix('W/').strip()
    for part in raw.split(','):
        cand = part.strip().removeprefix('W/').strip()
        if cand == target:
            return True
    return False


def _static_cache_entry(key, raw, compressible):
    with _STATIC_CACHE_LOCK:
        entry = _STATIC_CACHE.get(key)
        if entry is not None:
            return entry
    digest = hashlib.sha256(raw).hexdigest()[:20]
    etag = '"' + digest + '"'
    gz = None
    if compressible and len(raw) > 512:
        try:
            comp = gzip.compress(raw, compresslevel=6)
            if len(comp) < len(raw):
                gz = comp
        except Exception:
            gz = None
    entry = (raw, gz, etag)
    with _STATIC_CACHE_LOCK:
        if len(_STATIC_CACHE) >= _STATIC_CACHE_MAX:
            _STATIC_CACHE.pop(next(iter(_STATIC_CACHE)), None)
        _STATIC_CACHE[key] = entry
    return entry


_DRAINING = False
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_COND = threading.Condition(_ACTIVE_LOCK)
_ACTIVE_REQUESTS = 0


def is_draining() -> bool:
    return _DRAINING


def set_draining(draining: bool = True) -> None:
    global _DRAINING
    _DRAINING = bool(draining)


def active_request_count() -> int:
    with _ACTIVE_LOCK:
        return _ACTIVE_REQUESTS


def wait_for_active_requests(timeout_sec: float = 45.0) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout_sec))
    with _ACTIVE_COND:
        while _ACTIVE_REQUESTS > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _ACTIVE_COND.wait(timeout=min(0.25, remaining))
        return True


def _evict_warm_all_pods(schema=None, include_busy=False):
    sc = str(schema or tenant.current_schema() or 'public')
    try:
        evict_warm_for_schema(sc, include_busy=include_busy)
    except Exception:
        pass
    try:
        import runtime_state
        if runtime_state.enabled():
            runtime_state.broadcast_warm_evict(sc)
    except Exception:
        pass


def _sync_progress_remote(tkey, snap, force=False):
    try:
        import runtime_state
        if not runtime_state.enabled() or not isinstance(snap, dict):
            return
        now = time.monotonic()
        if not force and (now - float(snap.get('_last_remote_sync') or 0.0)) < 0.5:
            return
        snap['_last_remote_sync'] = now
        pub = {k: v for k, v in snap.items() if not str(k).startswith('_')}
        runtime_state.put_progress(tkey, pub)
    except Exception:
        pass


def _handle_remote_chat_cancel(tkey):
    with CHAT_CANCEL_LOCK:
        ev = active_chat_cancels.get(str(tkey))
    if ev is not None:
        ev.set()
        print('[chat] cross-pod cancel triggered key=%s' % tkey, flush=True)


def _handle_remote_warm_evict(schema_name):
    try:
        evict_warm_for_schema(str(schema_name or 'public'), include_busy=True)
    except Exception:
        pass


class _ZivoHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def process_request_thread(self, request, client_address):
        global _ACTIVE_REQUESTS
        with _ACTIVE_LOCK:
            _ACTIVE_REQUESTS += 1
        try:
            super().process_request_thread(request, client_address)
        finally:
            with _ACTIVE_COND:
                _ACTIVE_REQUESTS = max(0, _ACTIVE_REQUESTS - 1)
                if _ACTIVE_REQUESTS == 0:
                    _ACTIVE_COND.notify_all()


def _serve_gracefully(server, *, grace_sec=None, register_signals=True):
    """Serve HTTP until SIGTERM/SIGINT, flip /api/ready->503, and drain active requests."""
    import signal as _signal

    if grace_sec is None:
        try:
            grace_sec = max(1.0, float(os.environ.get('ZIVO_SHUTDOWN_GRACE_SEC', '45')))
        except (TypeError, ValueError):
            grace_sec = 45.0

    set_draining(False)
    stopping = threading.Event()
    listener = None
    try:
        import runtime_state
        if runtime_state.enabled():
            listener = runtime_state.CrossPodListener(
                on_session_revoked=google_auth.mark_revoked_local,
                on_chat_cancel=_handle_remote_chat_cancel,
                on_warm_evict=_handle_remote_warm_evict,
            )
            listener.start()
    except Exception as _rl_err:
        print('[state] cross-pod listener unavailable: %r' % (_rl_err,), flush=True)

    def _begin_shutdown(*_args):
        if stopping.is_set():
            return
        stopping.set()
        set_draining(True)
        print('[server] SIGTERM received; marking /api/ready 503 and draining active requests (grace=%.1fs)' % grace_sec, flush=True)
        threading.Thread(target=server.shutdown, name='zivo-http-shutdown', daemon=True).start()

    if register_signals:
        for _sig in (_signal.SIGTERM, _signal.SIGINT):
            try:
                _signal.signal(_sig, _begin_shutdown)
            except Exception:
                pass

    try:
        server.serve_forever()
    finally:
        set_draining(True)
        drained = wait_for_active_requests(grace_sec)
        if not drained:
            print('[server] drain grace elapsed with %d active request(s)' % active_request_count(), flush=True)
        if listener is not None:
            listener.stop()
        try:
            server.server_close()
        except Exception:
            pass
        print('[server] stopped cleanly (drained=%s)' % drained, flush=True)


def _current_chat_cancel_event():
    """Reuse the ETA job cancel event inside workers so Stop cancels fast turns too."""
    try:
        from eta.context import get_cancel_event as _eta_job_cancel_event
        ev = _eta_job_cancel_event()
        if ev is not None:
            return ev
    except Exception:
        pass
    return threading.Event()


def _handle_verify_fast_turn(handler, data, sid, turn_id_key, trace_id=''):
    """Serve a live code-check/fix card turn without sending the prompt to the tutor Pi."""
    try:
        import code_verify
        if not isinstance(data, dict):
            return False
        for blocked in ('edit_message_id', 'regenerate_message_id', 'selection', 'attachments', 'document_ids', 'audio_b64'):
            if data.get(blocked):
                return False
        text = str(data.get('text') or '').strip()
        if not text:
            return False
        prefs = chat_learning.load_prefs()
        state = chat_learning.get_state(sid)
        spec = code_verify.classify_request(text, data.get('verify'), prefs, state)
        if not spec or not spec.get('intent'):
            return False
        reply = ''
        blocks_save = []
        public_blocks = []
        ask_lang = False
        picked = None
        pending_save = None

        def _verify_phase(stage):
            if not bool(data.get('stream')):
                return
            try:
                emit = getattr(handler, '_sse_emit', None)
                if callable(emit):
                    emit('phase', {'phase': str(stage or 'code_gen')})
            except Exception:
                pass

        if spec.get('clarify_language'):
            reply = 'Tell me a language, such as Python, Java, SQL, C++ or JavaScript. You can also add Starter, Standard or Challenge and say fix if you want a fix task.'
        elif spec.get('cancel_pending'):
            pending_save = {}
            reply = 'Okay, I cancelled that code check prompt.'
        elif spec.get('pasted_secret'):
            pending_save = {}
            reply = 'Remove API keys, tokens, passwords or private keys before sharing code. Paste a cleaned version and I will review it.'
        elif spec.get('needs_code'):
            lang_label = (' ' + str(spec.get('language'))) if spec.get('language') else ''
            pending_save = {
                'kind': 'paste', 'task': spec.get('task') or 'check',
                'level': spec.get('level') or 'core', 'language': spec.get('language') or '',
                'required_verdict': spec.get('required_verdict') or '',
            }
            reply = ('Paste the%s code you want checked in your next message. Or reply practice if you want a practice snippet instead.' % lang_label)
        elif spec.get('ask_language'):
            ask_lang = True
            pending_save = {
                'kind': 'language', 'task': spec.get('task') or 'check',
                'level': spec.get('level') or 'core',
                'required_verdict': spec.get('required_verdict') or '',
                'pasted_code': spec.get('pasted_code') or '',
            }
            if spec.get('unsupported'):
                label = str(spec.get('unsupported') or '')[:24]
                try:
                    def _upd_demand(cur):
                        code = dict(cur.get('code') or {}) if isinstance(cur.get('code'), dict) else {}
                        demand = dict(code.get('demand') or {}) if isinstance(code.get('demand'), dict) else {}
                        demand[label] = max(0, int(demand.get(label) or 0)) + 1
                        code['demand'] = demand
                        cur['code'] = code
                        return cur
                    prefs = chat_learning.save_prefs(_upd_demand)
                except Exception:
                    pass
                reply = '%s is not supported for code checks yet. Pick any language from the LeetCode list.' % label
            elif spec.get('pasted_code'):
                reply = 'Which language is this snippet in? Reply with a language such as Python, Java, C++ or JavaScript.'
            else:
                reply = 'Which language should the snippet be in? Reply with a language such as Python, Java, SQL or C++. You can also add Starter, Standard or Challenge, and say fix for a fix task.'
        elif spec.get('pasted'):
            _verify_phase('code_gen')
            _cancel_key = trace_id or turn_id_key or ''
            _verify_cancel = _current_chat_cancel_event()
            if _cancel_key:
                with CHAT_CANCEL_LOCK:
                    active_chat_cancels[_tkey(_cancel_key)] = _verify_cancel
            _perr = ''
            try:
                picked, _perr = code_verify.review_pasted_code(
                    text, spec.get('pasted_code'), spec.get('language'), spec, cancel_event=_verify_cancel)
            finally:
                if _cancel_key:
                    with CHAT_CANCEL_LOCK:
                        active_chat_cancels.pop(_tkey(_cancel_key), None)
            if _verify_cancel.is_set():
                print('[code_verify] pasted review cancelled by learner session=%s' % sid, flush=True)
                handler._send(200, {'ok': True, 'cancelled': True, 'session_id': sid, 'transcript': text})
                return True
            if picked and picked.get('block'):
                reply = 'Check your pasted code. Is it right, or does it have a bug?'
                blocks_save = [picked['block']]
                public_blocks = [code_verify.project_block(picked['block'], None)]
            else:
                reply = _perr or 'I could not review that snippet safely right now. Try again, or pick a practice check.'
        else:
            _verify_phase('code_gen')
            _cancel_key = trace_id or turn_id_key or ''
            _verify_cancel = _current_chat_cancel_event()
            if _cancel_key:
                with CHAT_CANCEL_LOCK:
                    active_chat_cancels[_tkey(_cancel_key)] = _verify_cancel
            try:
                picked = code_verify.supply_card(dict(spec, session_id=sid), state, prefs,
                                                 on_progress=_verify_phase, cancel_event=_verify_cancel)
            finally:
                if _cancel_key:
                    with CHAT_CANCEL_LOCK:
                        active_chat_cancels.pop(_tkey(_cancel_key), None)
            if _verify_cancel.is_set():
                print('[code_verify] generation cancelled by learner session=%s' % sid, flush=True)
                handler._send(200, {'ok': True, 'cancelled': True, 'session_id': sid, 'transcript': text})
                return True
            if picked and picked.get('block'):
                block = picked['block']
                task = block.get('task') or 'check'
                if task == 'fix':
                    reply = 'Check this code, then make the smallest fix. Is it right, or does it need a repair?'
                else:
                    reply = 'Check this code. Is it right, or does it have a bug?'
                blocks_save = [block]
                public_blocks = [code_verify.project_block(block, None)]
            else:
                reply = 'I could not generate a fresh code check just now. Try again, or pick another language.'
        saved = history_db.save_turn(
            sid, text, reply, blocks=blocks_save, followups=[], reasoning_effort='max',
            llm_runner='pi', sources=[], turn_id=turn_id_key or None,
        )
        aid = saved.get('assistant_message_id')
        uid = saved.get('user_message_id')
        title = saved.get('title')
        if picked and picked.get('block'):
            try:
                if spec.get('from_pending') and spec.get('language'):
                    def _persist_code_prefs(cur):
                        code = dict(cur.get('code') or {}) if isinstance(cur.get('code'), dict) else {}
                        code['lang'] = spec.get('language')
                        if spec.get('level'):
                            code['level'] = spec.get('level')
                        code['asked_at'] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
                        cur['code'] = code
                        return cur
                    chat_learning.save_prefs(_persist_code_prefs)
            except Exception:
                pass
            try:
                upd = dict(state)
                upd['verify'] = code_verify.update_verify_state_after_card(
                    state.get('verify'), picked['block'], source=picked.get('source') or '')
                chat_learning.save_state(sid, upd)
            except Exception as _vs_err:
                print('[code_verify] state update failed session=%s: %r' % (sid, _vs_err), flush=True)
        elif pending_save is not None:
            try:
                upd = dict(state)
                vstate_upd = dict(state.get('verify') or {}) if isinstance(state.get('verify'), dict) else {}
                vstate_upd['pending'] = pending_save or {}
                upd['verify'] = vstate_upd
                chat_learning.save_state(sid, upd)
            except Exception as _vs_err:
                print('[code_verify] pending save failed session=%s: %r' % (sid, _vs_err), flush=True)
        try:
            with SESS_LOCK:
                live_s = sessions.get(_tkey(sid))
                if live_s is not None:
                    live_s['turn'] = max(int(live_s.get('turn') or 0), int(saved.get('turn_index') or 0))
                    live_s['last_used'] = time.time()
        except Exception:
            pass
        review_items = []
        try:
            if aid is not None:
                review_items = history_db.review_items_for_message(aid, session_id=sid) or []
        except Exception:
            review_items = []
        if trace_id:
            try:
                _finish_progress(trace_id)
            except Exception:
                pass
        if bool(data.get('stream')):
            try:
                emit = getattr(handler, '_sse_emit', None)
                if callable(emit):
                    emit('answer', {'text': reply, 'chars': len(reply)})
            except Exception:
                pass
        try:
            _code_langs = code_verify.available_languages() if ask_lang else []
        except Exception:
            _code_langs = []
        body = {
            'ok': True, 'session_id': sid, 'transcript': text, 'reply': reply,
            'quiz': None, 'diagram': None, 'diagram_engine': None, 'diagram_job': None,
            'visual_guard': [], 'diagram_recovery': False, 'audio_b64': None, 'tts_error': None,
            'voice_speed': 1.0, 'reasoning_effort': 'max', 'reasoning_why': 'code verification',
            'reasoning_mode': 'auto', 'cache': {}, 'llm_runner': 'pi', 'sources': [],
            'blocks': public_blocks, 'followups': [], 'followup_items': [],
            'learning_path': None, 'learning_paths_archive': None, 'tools_used': [],
            'lesson': None, 'learning': {'rough_patch': None, 'recurring_misconception': '', 'lesson': None, 'context_used': []},
            'review_items': review_items, 'compactions': [], 'dictation': None, 'memory': {},
            'tool_actions': [], 'speech_timing': None, 'speech_segments': None, 'speech_part': None,
            'speech_more': False, 'answer_cache': {}, 'tts_streamed': False, 'tts_chunks': 0,
            'voice': '', 'voice_language': 'en', 'voice_fallback': False, 'overflow_retry': False,
            'edited': False, 'edited_message_id': None, 'regenerated': False, 'regenerated_message_id': None,
            'preset': None, 'persona': 'default', 'goal_space_id': None, 'attachments': [],
            'document_ids': [], 'inherited_document_ids': [], 'citations': [], 'context_refs': [],
            'assistant_message_id': aid, 'user_message_id': uid, 'session_title': title,
            'verify_language_ask': ask_lang,
            'verify_language_ask_languages': _code_langs if ask_lang else [],
            'verify': {'language': spec.get('language') or '', 'task': spec.get('task') or 'check',
                       'level': spec.get('level') or 'core', 'source': (picked or {}).get('source') or '',
                       'unsupported': spec.get('unsupported') or '',
                       'needs_code': spec.get('needs_code') is True,
                       'pasted': spec.get('pasted') is True,
                       'pasted_secret': spec.get('pasted_secret') is True,
                       'clarify_language': spec.get('clarify_language') is True,
                       'failed': (not ask_lang) and not spec.get('needs_code') and not spec.get('pasted_secret') and not spec.get('clarify_language') and not spec.get('cancel_pending') and not (picked and picked.get('block')),
                       'languages': _code_langs if ask_lang else []},
            'timings': {'asr_sec': 0.0, 'llm_sec': 0.0, 'llm_first_sec': 0.0, 'diagram_sec': 0.0, 'tts_sec': 0.0, 'total_sec': 0.0},
            'usage': {},
        }
        handler._send(200, body)
        return True
    except Exception as exc:
        print('[code_verify] fast turn failed: %r' % (exc,), flush=True)
        return False


class H(BaseHTTPRequestHandler):
    server_version = 'ZivoTutor/1.0'
    timeout = 30

    def do_HEAD(self):
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def _release_dangling_answer_flight(self):
        active = getattr(self, '_active_answer_flight', None)
        if active is not None:
            self._active_answer_flight = None
            fk, fl = active
            _finish_answer_flight(fk, fl, None)
    def log_message(self, fmt, *args):
        try:
            msg = fmt % args if args else str(fmt)
        except Exception:
            msg = str(fmt)
        try:
            msg = re.sub(r'(/s/|/share/report/)[A-Za-z0-9_-]{16,}', r'\1[redacted]', msg)
            msg = re.sub(r'(/file-share/|/api/public/file-share/)[A-Za-z0-9_-]{16,}', r'\1[redacted]', msg)
        except Exception:
            pass
        print('[%s] %s' % (time.strftime('%H:%M:%S'), msg), flush=True)
    def _send(self, code, body, ctype='application/json', extra_headers=None):
        if getattr(self, '_sse_active', False):
            payload = body if isinstance(body, dict) else {'ok': False, 'error': str(body)[:500]}
            if code < 400 and payload.get('ok'):
                flush_answer = getattr(self, '_sse_flush_answer', None)
                if callable(flush_answer):
                    try:
                        flush_answer(force=True)
                    except Exception:
                        pass
                delivered = self._sse_emit('done', payload)
                if not delivered and getattr(self, '_sse_active', False):
                    # The payload could not be serialized but the socket is still
                    # usable. Tell the browser instead of ending the stream silently,
                    # which used to surface as a connection error even though the
                    # turn had already been saved.
                    self._sse_emit('error', {'status': 500, 'payload': {
                        'ok': False, 'error': 'Could not deliver the reply data. Refresh to see the saved answer.'}})
            else:
                self._sse_emit('error', {'status': int(code), 'payload': payload})
            self._sse_close()
            return
        if isinstance(body, (dict, list)):
            try:
                body = json.dumps(body, allow_nan=False).encode()
            except (TypeError, ValueError):
                code = 500
                body = json.dumps({'ok': False, 'error': 'Internal response error'}).encode()
        elif isinstance(body, str):
            body = body.encode()
        elif isinstance(body, (bytes, bytearray)):
            body = bytes(body)
        elif body is None:
            body = b''
        else:
            body = str(body).encode()
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body))); self.send_header('Cache-Control','no-store')
        if extra_headers:
            for k, v in dict(extra_headers).items():
                self.send_header(str(k), str(v))
        _emit_security_headers(self)
        self.end_headers()
        if not getattr(self, '_head_only', False):
            self.wfile.write(body)
    def _sse_begin(self, meta=None):
        """Start a chunked Server-Sent Events response for a live chat turn."""
        if getattr(self, '_sse_active', False):
            return
        self._sse_active = True
        self._sse_closed = False
        self._sse_raw_answer = ''
        self._sse_visible_answer = ''
        self._sse_last_answer_at = 0.0
        # Use HTTP/1.1 only for this response so chunked streaming reaches the browser
        # immediately through Caddy without changing every other endpoint's framing.
        self.protocol_version = 'HTTP/1.1'
        self.close_connection = True
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-store, no-cache, no-transform')
        self.send_header('Connection', 'close')
        self.send_header('X-Accel-Buffering', 'no')
        self.send_header('Transfer-Encoding', 'chunked')
        _emit_security_headers(self)
        self.end_headers()
        try:
            self.wfile.flush()
        except Exception:
            self._sse_closed = True
            self._sse_active = False
            return
        if isinstance(meta, dict) and meta:
            self._sse_emit('meta', meta)
    def _sse_emit(self, event, payload):
        if not getattr(self, '_sse_active', False) or getattr(self, '_sse_closed', False):
            return False
        try:
            data = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
            frame = ('event: ' + str(event) + '\ndata: ' + data + '\n\n').encode('utf-8')
            chunk = ('%x\r\n' % len(frame)).encode('ascii') + frame + b'\r\n'
        except Exception as e:
            try:
                print('[stream] serialize failed event=%s: %r' % (event, e), flush=True)
            except Exception:
                pass
            return False
        try:
            self.wfile.write(chunk)
            self.wfile.flush()
            return True
        except Exception as e:
            self._sse_closed = True
            self._sse_active = False
            try:
                print('[stream] write failed: %r' % (e,), flush=True)
            except Exception:
                pass
            return False
    def _sse_close(self):
        if not getattr(self, '_sse_active', False):
            return
        if not getattr(self, '_sse_closed', False):
            try:
                self.wfile.write(b'0\r\n\r\n')
                self.wfile.flush()
            except Exception:
                pass
        self._sse_closed = True
        self._sse_active = False
    def _sse_flush_answer(self, force=False):
        if not getattr(self, '_sse_active', False) or getattr(self, '_sse_closed', False):
            return
        visible = _visible_stream_text(getattr(self, '_sse_raw_answer', ''))
        if visible == getattr(self, '_sse_visible_answer', ''):
            return
        now = time.time()
        last_at = float(getattr(self, '_sse_last_answer_at', 0.0) or 0.0)
        if not force and last_at and (now - last_at) < 0.035 and abs(len(visible) - len(getattr(self, '_sse_visible_answer', ''))) < 28:
            return
        self._sse_visible_answer = visible
        self._sse_last_answer_at = now
        self._sse_emit('answer', {'text': visible, 'chars': len(visible)})
    def _sse_answer_progress(self, ev):
        if not getattr(self, '_sse_active', False) or getattr(self, '_sse_closed', False) or not isinstance(ev, dict):
            return
        typ = ev.get('type')
        if typ == 'phase':
            phase = str(ev.get('phase') or '')
            if phase:
                self._sse_emit('phase', {'phase': phase})
            return
        if typ == 'compact_start':
            # A context-overflow retry starts a fresh Pi answer; clear any preview
            # from the failed attempt so it cannot be concatenated with the retry.
            if getattr(self, '_sse_raw_answer', ''):
                self._sse_raw_answer = ''
                self._sse_visible_answer = ''
                self._sse_last_answer_at = 0.0
                self._sse_emit('answer', {'text': '', 'chars': 0, 'reset': True})
            return
        if typ != 'answer':
            return
        if ev.get('reset'):
            self._sse_raw_answer = ''
            self._sse_visible_answer = ''
            self._sse_last_answer_at = 0.0
            self._sse_emit('answer', {'text': '', 'chars': 0, 'reset': True})
        delta = str(ev.get('delta') or '')
        if delta:
            self._sse_raw_answer = str(getattr(self, '_sse_raw_answer', '') or '') + delta
        self._sse_flush_answer(force=False)
    def _host_is_local(self):
        host = str(self.headers.get('Host') or '').strip().lower()
        if not host:
            return True
        if host.startswith('['):
            name = host[1:].split(']', 1)[0]
        elif host.count(':') == 1:
            name = host.rsplit(':', 1)[0]
        else:
            name = host
        return name in _allowed_host_names() or name.endswith('.localhost')

    def _origin_matches_host(self):
        origin = str(self.headers.get('Origin') or '').strip()
        if origin:
            if origin.lower() == 'null':
                return False
            try:
                op = urlparse(origin)
            except Exception:
                return False
            if op.scheme not in ('http', 'https'):
                return False
            host = str(self.headers.get('Host') or '').strip().lower()
            if not host or op.netloc.lower() != host:
                return False
        site = str(self.headers.get('Sec-Fetch-Site') or '').strip().lower()
        if site == 'cross-site':
            return False
        return True

    def _guard_request(self, state_changing=False):
        """Reject non-loopback Host headers (DNS rebinding) and cross-origin state changes (CSRF)."""
        if not self._host_is_local():
            self._send(403, {'ok': False, 'error': 'Forbidden host'})
            return False
        if state_changing and not self._origin_matches_host():
            self._send(403, {'ok': False, 'error': 'Cross-origin request blocked'})
            return False
        return True

    def _server_port(self):
        try:
            return int(self.server.server_address[1])
        except Exception:
            return PORT
    def _redirect(self, location, code=301):
        self.send_response(code); self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        _emit_security_headers(self)
        self.end_headers()
    def _serve_site_file(self, file_path, status=200):
        p = Path(file_path)
        if not p.is_file():
            self._send(404, {'ok':False,'error':'not found'}); return
        suffix = p.suffix.lower()
        ctype = SITE_MIME.get(suffix, 'application/octet-stream')
        templated = suffix in ('.html', '.xml', '.txt', '.json', '.webmanifest')
        if templated:
            bases = _public_bases(getattr(self, 'headers', None), self._server_port())
            body = _render_public_bytes(p, bases)
            cache = 'no-cache' if status == 200 else 'no-store'
            cache_key = None
            if status == 200:
                try:
                    st = p.stat()
                    cache_key = ('site-tpl', str(p), st.st_mtime_ns, st.st_size, bases)
                except OSError:
                    cache_key = None
            self._send_web_bytes(body, ctype, cache=cache, status=status, cache_key=cache_key)
            return
        cache = 'no-cache' if suffix in ('.css', '.js') else ('public, max-age=3600' if status == 200 else 'no-store')
        self._serve_web_file(p, ctype, cache=cache, status=status)
    def _wants_sw_retire(self):
        try:
            sw_header = str(self.headers.get('Service-Worker') or '').strip().lower()
            dest = str(self.headers.get('Sec-Fetch-Dest') or '').strip().lower()
        except Exception:
            return False
        return sw_header == 'script' or dest == 'serviceworker'

    def _serve_sw_retire(self):
        body = SW_RETIRE_SCRIPT.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/javascript; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        self.send_header('Service-Worker-Allowed', '/')
        _emit_security_headers(self)
        self.end_headers()
        if not getattr(self, '_head_only', False):
            self.wfile.write(body)

    def _serve_site_not_found(self):
        if (SITE_ROOT / '404.html').is_file():
            self._serve_site_file(SITE_ROOT / '404.html', 404)
        else:
            self._send(404, {'ok':False,'error':'not found'})
    def _serve_site_relative(self, rel, raw_path):
        if '\x00' in rel or '\\' in rel:
            self._serve_site_not_found(); return
        parts = [part for part in rel.split('/') if part not in ('', '.')]
        if any(part == '..' for part in parts):
            self._serve_site_not_found(); return
        root_resolved = SITE_ROOT.resolve()
        try:
            candidate = SITE_ROOT.joinpath(*parts) if parts else SITE_ROOT
            resolved = candidate.resolve()
        except Exception:
            self._serve_site_not_found(); return
        if resolved != root_resolved and root_resolved not in resolved.parents:
            self._serve_site_not_found(); return
        if resolved.is_dir():
            if not raw_path.endswith('/'):
                self._redirect(raw_path + '/'); return
            resolved = resolved / 'index.html'
        if not resolved.is_file():
            if self._serve_dynamic_mcq_site(parts, raw_path):
                return
            self._serve_site_not_found(); return
        self._serve_site_file(resolved, 200)

    def _serve_dynamic_mcq_site(self, parts, raw_path):
        """Serve public MCQ explainers and current-affairs pages from the live catalog."""
        if len(parts) < 2 or parts[0] != 'mcq':
            return False
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        try:
            if len(parts) == 2 and parts[1] == 'current-affairs':
                if not raw_path.endswith('/'):
                    query = urlparse(self.path).query
                    self._redirect(raw_path + '/' + ('?' + query if query else '')); return True
                q = parse_qs(urlparse(self.path).query)
                params = {}
                for key in ('period', 'date', 'day', 'week', 'week_start', 'month', 'year', 'from', 'to'):
                    val = str((q.get(key) or [''])[0] or '').strip()
                    if val:
                        params[key] = val
                html = mcq_explainers.render_current_affairs_page(
                    app_base=app_base, site_base=site_base, params=params or None
                )
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 2 and parts[1] == 'previous-year':
                if not raw_path.endswith('/'):
                    query = urlparse(self.path).query
                    self._redirect(raw_path + '/' + ('?' + query if query else '')); return True
                q = parse_qs(urlparse(self.path).query)
                params = {}
                for key in ('exam_slug', 'exam', 'year'):
                    val = str((q.get(key) or [''])[0] or '').strip()
                    if val:
                        params[key] = val
                html = mcq_explainers.render_previous_year_page(
                    app_base=app_base, site_base=site_base, params=params or None
                )
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 3 and parts[1] == 'previous-year':
                if not raw_path.endswith('/'):
                    query = urlparse(self.path).query
                    self._redirect(raw_path + '/' + ('?' + query if query else '')); return True
                html = mcq_explainers.render_previous_year_paper_page(
                    parts[2], app_base=app_base, site_base=site_base
                )
                if not html:
                    return False
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 3 and parts[1] == 'topic':
                if not raw_path.endswith('/'):
                    self._redirect(raw_path + '/'); return True
                html = mcq_explainers.render_topic_page(parts[2], app_base=app_base, site_base=site_base)
                if not html:
                    return False
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 3 and parts[1] == 'source':
                if not raw_path.endswith('/'):
                    self._redirect(raw_path + '/'); return True
                html = mcq_explainers.render_source_page(parts[2], app_base=app_base, site_base=site_base)
                if not html:
                    return False
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 2:
                if not raw_path.endswith('/'):
                    self._redirect(raw_path + '/'); return True
                html = mcq_explainers.render_item_page(parts[1], app_base=app_base, site_base=site_base)
                if not html:
                    return False
                self._send_web_bytes(html, 'text/html; charset=utf-8', cache='no-cache')
                return True
            if len(parts) == 3 and parts[2] == 'cover.svg':
                svg = mcq_explainers.render_item_cover(parts[1], app_base=app_base, site_base=site_base)
                if not svg:
                    return False
                self._send_web_bytes(svg, 'image/svg+xml; charset=utf-8', cache='public, max-age=3600')
                return True
        except Exception as exc:
            print('[mcq] dynamic public page failed: %r' % (exc,), flush=True)
        return False
    def _serve_public_asset(self, path):
        """Serve static web assets, feature modules, locales, icons and vendored KaTeX."""
        if path == '/api/tinyasr/asset':
            self._serve_tinyasr_asset(); return True
        if path.startswith('/features/'):
            rel = unquote(path[len('/features/'):])
            if (not re.fullmatch(r'[A-Za-z0-9_./-]{1,120}', rel) or '..' in rel or '\\' in rel
                    or '\x00' in rel or not re.fullmatch(r'.+\.(?:js|css)', rel)):
                self._send(404, {'ok':False,'error':'not found'}); return True
            root_f = (ROOT / 'web' / 'features').resolve()
            target = (root_f / rel).resolve()
            if root_f not in target.parents or not target.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            ctype = 'application/javascript; charset=utf-8' if rel.endswith('.js') else 'text/css; charset=utf-8'
            self._serve_web_file(target, ctype, cache='no-cache'); return True
        if path == '/manifest.webmanifest':
            try:
                raw_manifest = render_manifest_bytes()
            except Exception:
                raw_manifest = (ROOT / 'web' / 'manifest.webmanifest').read_bytes()
            self._send_web_bytes(raw_manifest, 'application/manifest+json; charset=utf-8', cache='no-cache'); return True
        if path in WEB_PUBLIC_ASSETS:
            rel, ctype, cache, extra = WEB_PUBLIC_ASSETS[path]
            self._serve_web_file(ROOT / 'web' / rel, ctype, cache=cache, extra_headers=extra); return True
        if path.startswith('/locales/'):
            name = unquote(path[len('/locales/'):])
            if not re.fullmatch(r'[a-z]{2}(?:-[A-Za-z0-9]{2,8})?\.json', name):
                self._send(404, {'ok':False,'error':'not found'}); return True
            locale_path = (ROOT / 'web' / 'locales' / name).resolve()
            root_loc = (ROOT / 'web' / 'locales').resolve()
            if root_loc not in locale_path.parents or not locale_path.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            self._serve_web_file(locale_path, 'application/json; charset=utf-8', cache='public, max-age=3600'); return True
        if path.startswith('/icons/'):
            name = path[len('/icons/'):]
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}\.(?:png|svg|ico)', name):
                self._send(404, {'ok':False,'error':'not found'}); return True
            icon = (ROOT / 'web' / 'icons' / name).resolve()
            root_icons = (ROOT / 'web' / 'icons').resolve()
            if root_icons not in icon.parents or not icon.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            ctype = 'image/svg+xml' if name.endswith('.svg') else ('image/x-icon' if name.endswith('.ico') else 'image/png')
            self._serve_web_file(icon, ctype, cache='public, max-age=3600'); return True
        if path.startswith('/fonts/'):
            name = unquote(path[len('/fonts/'):])
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}\.(?:woff2|woff)', name):
                self._send(404, {'ok':False,'error':'not found'}); return True
            font_path = (ROOT / 'web' / 'fonts' / name).resolve()
            root_fonts = (ROOT / 'web' / 'fonts').resolve()
            if root_fonts not in font_path.parents or not font_path.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            ctype = 'font/woff2' if name.endswith('.woff2') else 'font/woff'
            self._serve_web_file(font_path, ctype, cache='public, max-age=604800'); return True
        if path.startswith('/studio/'):
            name = unquote(path[len('/studio/'):])
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}\.(?:webp|png|jpg|jpeg)', name):
                self._send(404, {'ok':False,'error':'not found'}); return True
            img_path = (ROOT / 'web' / 'studio' / name).resolve()
            root_studio = (ROOT / 'web' / 'studio').resolve()
            if root_studio not in img_path.parents or not img_path.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            ctype = 'image/webp' if name.endswith('.webp') else ('image/png' if name.endswith('.png') else 'image/jpeg')
            self._serve_web_file(img_path, ctype, cache='public, max-age=86400'); return True
        if path.startswith('/vendor/katex/'):
            rel = unquote(path[len('/vendor/katex/'):])
            if '\x00' in rel or '\\' in rel:
                self._send(404, {'ok':False,'error':'not found'}); return True
            parts = [part for part in rel.split('/') if part not in ('', '.')]
            root_k = (ROOT / 'web' / 'vendor' / 'katex').resolve()
            if not parts or any(part == '..' for part in parts):
                self._send(404, {'ok':False,'error':'not found'}); return True
            target = root_k.joinpath(*parts).resolve()
            if root_k not in target.parents or not target.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            ext = target.suffix.lower()
            ctype = {'.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
                     '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf'}.get(ext)
            if ctype is None:
                self._send(404, {'ok':False,'error':'not found'}); return True
            self._serve_web_file(target, ctype, cache='public, max-age=86400'); return True
        if path.startswith('/vendor/neutts/'):
            rel = unquote(path[len('/vendor/neutts/'):])
            if '\x00' in rel or '\\' in rel or '..' in rel:
                self._send(404, {'ok':False,'error':'not found'}); return True
            parts = [part for part in rel.split('/') if part not in ('', '.')]
            if not parts or any(part == '..' for part in parts):
                self._send(404, {'ok':False,'error':'not found'}); return True
            if parts[0] == 'models':
                # NeuTTS Mini 1 Q8_0 weights served to the browser engine (and shared
                # with the server-side local_tts batch engine). Downloaded by
                # scripts/setup_neutts.sh into git-ignored vendor/neutts/models.
                if len(parts) != 2 or parts[1] not in ('neutts-backbone-q8_0.gguf', 'neutts-decoder-q8_0.gguf'):
                    self._send(404, {'ok':False,'error':'not found'}); return True
                root_m = (ROOT / 'vendor' / 'neutts' / 'models').resolve()
                target = root_m.joinpath(parts[1]).resolve()
                if root_m not in target.parents or not target.is_file():
                    self._send(404, {'ok':False,'error':'not found'}); return True
                self._serve_binary_file(target, 'application/octet-stream', cache='public, max-age=31536000, immutable'); return True
            ext = os.path.splitext(parts[-1])[1].lower()
            ctype = {'.mjs': 'application/javascript; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
                     '.wasm': 'application/wasm', '.json': 'application/json; charset=utf-8',
                     '.txt': 'text/plain; charset=utf-8', '.mtv': 'application/octet-stream'}.get(ext)
            if ctype is None:
                self._send(404, {'ok':False,'error':'not found'}); return True
            root_n = (ROOT / 'web' / 'vendor' / 'neutts').resolve()
            target = root_n.joinpath(*parts).resolve()
            if root_n not in target.parents or not target.is_file():
                self._send(404, {'ok':False,'error':'not found'}); return True
            if ext == '.wasm':
                self._serve_binary_file(target, ctype, cache='public, max-age=3600'); return True
            self._serve_web_file(target, ctype, cache='public, max-age=86400'); return True
        return False

    def _mcq_page_mode(self):
        q = parse_qs(urlparse(self.path).query)
        force_landing = str((q.get('preview') or [''])[0]).strip().lower() == 'landing'
        auth_on = google_auth.enabled()
        unconfigured = self._auth_unconfigured_external()
        user = self._current_user() if (auth_on and not force_landing) else None
        guest = None
        if auth_on and user is None and not force_landing and _guest_access_enabled():
            guest = self._request_guest()
        return mcq_surface.surface_for(
            authenticated=user is not None,
            guest=guest is not None,
            auth_enabled=auth_on,
            auth_unconfigured=unconfigured,
            force_landing=force_landing,
        )

    def _serve_mcq_surface(self, current_affairs=False, previous_year=False):
        mode = self._mcq_page_mode()
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        if (current_affairs or previous_year) and mode != 'app':
            next_path = "/mcq/previous-year/" if previous_year else "/mcq/current-affairs/"
            start = mcq_surface.start_url_for(
                auth_enabled=google_auth.enabled(),
                guest_enabled=_guest_access_enabled(),
                auth_unconfigured=self._auth_unconfigured_external(),
                next_path=next_path,
            )
            self._redirect(start, 302); return
        if mode == 'app':
            raw = mcq_surface.render_app(
                app_base=app_base, site_base=site_base, current_affairs=current_affairs,
                previous_year=previous_year,
            )
        else:
            start = mcq_surface.start_url_for(
                auth_enabled=google_auth.enabled(),
                guest_enabled=_guest_access_enabled(),
                auth_unconfigured=self._auth_unconfigured_external(),
            )
            raw = mcq_surface.render_landing(
                app_base=app_base, site_base=site_base, start_url=start,
                sign_in=mcq_surface.sign_in_url(),
            )
        self._send_web_bytes(raw, 'text/html; charset=utf-8', cache='no-store')

    def _serve_mcq_asset(self, path):
        entry = mcq_surface.MCQ_ASSETS.get(path)
        if not entry:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        rel, ctype = entry
        root = mcq_surface.ASSET_DIR.resolve()
        target = (mcq_surface.ASSET_DIR / rel).resolve()
        if root not in target.parents or not target.is_file():
            self._send(404, {'ok': False, 'error': 'not found'}); return
        self._serve_web_file(target, ctype, cache='no-cache')

    def _notes_page_mode(self):
        q = parse_qs(urlparse(self.path).query)
        force_landing = str((q.get('preview') or [''])[0]).strip().lower() == 'landing'
        auth_on = google_auth.enabled()
        unconfigured = self._auth_unconfigured_external()
        user = self._current_user() if (auth_on and not force_landing) else None
        guest = None
        if auth_on and user is None and not force_landing and _guest_access_enabled():
            guest = self._request_guest()
        return notes_surface.surface_for(
            authenticated=user is not None,
            guest=guest is not None,
            auth_enabled=auth_on,
            auth_unconfigured=unconfigured,
            force_landing=force_landing,
        )

    def _serve_notes_surface(self):
        mode = self._notes_page_mode()
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        if mode == 'app':
            raw = notes_surface.render_app(app_base=app_base, site_base=site_base)
        else:
            start = notes_surface.start_url_for(
                auth_enabled=google_auth.enabled(),
                guest_enabled=_guest_access_enabled(),
                auth_unconfigured=self._auth_unconfigured_external(),
            )
            raw = notes_surface.render_landing(
                app_base=app_base, site_base=site_base, start_url=start,
                sign_in=notes_surface.sign_in_url(),
            )
        self._send_web_bytes(raw, 'text/html; charset=utf-8', cache='no-store')

    def _serve_notes_asset(self, path):
        entry = notes_surface.NOTES_ASSETS.get(path)
        if not entry:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        rel, ctype = entry
        root = notes_surface.ASSET_DIR.resolve()
        target = (notes_surface.ASSET_DIR / rel).resolve()
        if root not in target.parents or not target.is_file():
            self._send(404, {'ok': False, 'error': 'not found'}); return
        self._serve_web_file(target, ctype, cache='no-cache')

    def _audiobooks_page_mode(self):
        q = parse_qs(urlparse(self.path).query)
        force_landing = str((q.get('preview') or [''])[0]).strip().lower() == 'landing'
        auth_on = google_auth.enabled()
        unconfigured = self._auth_unconfigured_external()
        user = self._current_user() if (auth_on and not force_landing) else None
        guest = None
        if auth_on and user is None and not force_landing and _guest_access_enabled():
            guest = self._request_guest()
        return audiobooks_surface.surface_for(
            authenticated=user is not None,
            guest=guest is not None,
            auth_enabled=auth_on,
            auth_unconfigured=unconfigured,
            force_landing=force_landing,
        )

    def _serve_audiobooks_surface(self):
        mode = self._audiobooks_page_mode()
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        if mode == 'app':
            raw = audiobooks_surface.render_app(app_base=app_base, site_base=site_base)
        else:
            start = audiobooks_surface.start_url_for(
                auth_enabled=google_auth.enabled(),
                guest_enabled=_guest_access_enabled(),
                auth_unconfigured=self._auth_unconfigured_external(),
            )
            raw = audiobooks_surface.render_landing(
                app_base=app_base, site_base=site_base, start_url=start,
                sign_in=audiobooks_surface.sign_in_url(),
            )
        self._send_web_bytes(raw, 'text/html; charset=utf-8', cache='no-store')

    def _serve_audiobooks_asset(self, path):
        entry = audiobooks_surface.AUDIOBOOKS_ASSETS.get(path)
        if not entry:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        rel, ctype = entry
        root = audiobooks_surface.ASSET_DIR.resolve()
        target = (audiobooks_surface.ASSET_DIR / rel).resolve()
        if root not in target.parents or not target.is_file():
            self._send(404, {'ok': False, 'error': 'not found'}); return
        self._serve_web_file(target, ctype, cache='no-cache')

    def _tool_page_mode(self):
        q = parse_qs(urlparse(self.path).query)
        force_landing = str((q.get('preview') or [''])[0]).strip().lower() == 'landing'
        auth_on = google_auth.enabled()
        unconfigured = self._auth_unconfigured_external()
        user = self._current_user() if (auth_on and not force_landing) else None
        guest = None
        if auth_on and user is None and not force_landing and _guest_access_enabled():
            guest = self._request_guest()
        return tool_surfaces.surface_for(
            authenticated=user is not None,
            guest=guest is not None,
            auth_enabled=auth_on,
            auth_unconfigured=unconfigured,
            force_landing=force_landing,
        )

    def _serve_tool_directory(self):
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        raw = tool_surfaces.render_directory(app_base=app_base, site_base=site_base)
        self._send_web_bytes(raw, 'text/html; charset=utf-8', cache='no-store')

    def _serve_tool_surface(self, slug):
        mode = self._tool_page_mode()
        app_base, site_base = _public_bases(getattr(self, 'headers', None), self._server_port())
        if mode == 'app':
            raw = tool_surfaces.render_app(slug, app_base=app_base, site_base=site_base)
        else:
            start = tool_surfaces.start_url_for(
                auth_enabled=google_auth.enabled(),
                guest_enabled=_guest_access_enabled(),
                auth_unconfigured=self._auth_unconfigured_external(),
                next_path='/%s/' % slug,
            )
            raw = tool_surfaces.render_landing(
                slug, app_base=app_base, site_base=site_base,
                start_url=start, sign_in=tool_surfaces.sign_in_url(slug),
            )
        self._send_web_bytes(raw, 'text/html; charset=utf-8', cache='no-store')

    def _serve_tool_asset(self, path):
        entry = tool_surfaces.TOOL_ASSETS.get(path)
        if not entry:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        rel, ctype = entry
        root = tool_surfaces.ASSET_DIR.resolve()
        target = (tool_surfaces.ASSET_DIR / rel).resolve()
        if root not in target.parents or not target.is_file():
            self._send(404, {'ok': False, 'error': 'not found'}); return
        self._serve_web_file(target, ctype, cache='no-cache')

    def _serve_site_route(self, path):
        if path == '/site':
            self._redirect('/site/'); return True
        if path.startswith('/site/'):
            self._serve_site_relative(unquote(path[len('/site/'):]), path); return True
        if path in PUBLIC_ROOT_FILES:
            self._serve_site_file(SITE_ROOT / PUBLIC_ROOT_FILES[path], 200); return True
        if path in PUBLIC_APP_ASSETS:
            self._serve_site_file(SITE_ROOT.joinpath(*PUBLIC_APP_ASSETS[path]), 200); return True
        return False
    def _send_download(self, code, body, ctype, filename):
        if isinstance(body, str): body = body.encode('utf-8')
        elif not isinstance(body, (bytes, bytearray)): body = json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Disposition', 'attachment; filename="%s"' % re.sub(r'[^A-Za-z0-9._-]', '_', filename)[:120])
        self.send_header('Cache-Control', 'no-store')
        _emit_security_headers(self)
        self.end_headers(); self.wfile.write(body)

    # ── Voice commands + TTS cache API ─────────────────────────────────────
    # ── Language aids: vocab notebook, transliteration and speech packs ──────
    def api_translit(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'transliteration payload must be an object'}); return
        text = data.get('text')
        if not isinstance(text, str) or not text.strip():
            self._send(400, {'ok': False, 'error': 'text is required'}); return
        if len(text) > 4000:
            self._send(400, {'ok': False, 'error': 'text is too long'}); return
        target = str(data.get('target') or data.get('language') or 'hi').strip().lower()[:12]
        try:
            cands = translit.candidates(text, target)
        except Exception as e:
            self._send(400, {'ok': False, 'error': 'could not transliterate that text: ' + str(e)[:120]}); return
        self._send(200, {'ok': True, 'input': translit.compose_safely(text), 'normalized': translit.compose_safely(text),
                         'target': target, 'candidates': cands})

    def api_vocab_list(self):
        q = parse_qs(urlparse(self.path).query)
        due_only = str((q.get('due') or [''])[0]).strip().lower() in ('1', 'true', 'yes')
        lang = (q.get('language') or [None])[0]
        try:
            limit = int((q.get('limit') or ['300'])[0])
        except (TypeError, ValueError):
            limit = 300
        try:
            data = history_db.list_vocabulary(limit=limit, due_only=due_only, language=lang)
        except Exception as e:
            print('[vocab] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_vocab_save(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'vocabulary payload must be an object'}); return
        ref = data.get('ref') if isinstance(data.get('ref'), dict) else {}
        try:
            entry = history_db.save_vocabulary(
                data.get('term'), data.get('meaning', ''), language=data.get('language') or 'en',
                source=data.get('source') or ('chat' if (ref.get('session_id') or data.get('session_id')) else 'manual'),
                source_session_id=data.get('source_session_id') or data.get('session_id') or ref.get('session_id'),
                source_message_id=data.get('source_message_id') or data.get('message_id') or ref.get('message_id'),
                document_id=data.get('document_id') or ref.get('document_id'),
                context=data.get('context', ''), push_review=bool(data.get('push_review', True)))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[vocab] save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'entry': entry})

    def api_vocab_delete(self, vid):
        try:
            deleted = history_db.delete_vocabulary(vid)
        except Exception as e:
            print('[vocab] delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'vocabulary entry not found'}); return
        self._send(200, {'ok': True, 'id': int(vid), 'deleted': True})

    def api_vocab_grade(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'grade payload must be an object'}); return
        eid = data.get('entry_id') if data.get('entry_id') is not None else data.get('id')
        try:
            result = history_db.grade_vocabulary(eid, data.get('grade'), elapsed_ms=data.get('elapsed_ms', 0))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[vocab] grade failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok': False, 'error': 'vocabulary entry not found'}); return
        self._send(200, {'ok': True, **result})

    def api_speech_packs(self):
        self._send(200, {'ok': True, **speech_packs.capabilities()})

    # ── Events, webhooks, SQL playground and authoring endpoints ─────────────
    def api_events(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            since = int((q.get('since') or ['0'])[0] or 0)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'since must be an integer'}); return
        try:
            limit = int((q.get('limit') or ['100'])[0] or 100)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'limit must be an integer'}); return
        if since < 0 or limit < 1:
            self._send(400, {'ok': False, 'error': 'since must be >= 0 and limit >= 1'}); return
        raw_names = (q.get('name') or q.get('names') or [''])[0]
        names = [n.strip() for n in str(raw_names or '').split(',') if n.strip()] or None
        shared = False
        try:
            import runtime_state
            shared = bool(runtime_state.enabled())
        except Exception:
            shared = False
        if shared:
            events = runtime_state.list_events(
                tenant.current_schema(), since=since, names=names, limit=limit
            )
            next_since = int(events[-1]['id']) if events else since
            stream_cursor = runtime_state.events_cursor(tenant.current_schema())
        else:
            events = _current_hub().list(since=since, names=names, limit=limit)
            next_since = int(events[-1]['id']) if events else since
            stream_cursor = _current_hub().cursor()
        self._send(200, {'ok': True, 'events': events, 'cursor': next_since, 'next_since': next_since,
                         'stream_cursor': stream_cursor,
                         'names': list(event_hub.EVENT_NAMES)})

    def api_hooks_list(self):
        try:
            hooks = history_db.list_webhooks()
        except Exception as e:
            print('[hooks] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'hooks': hooks, 'events': list(event_hub.EVENT_NAMES)})

    def api_hook_create(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'webhook payload must be an object'}); return
        enabled = data.get('enabled', True)
        if not isinstance(enabled, bool):
            self._send(400, {'ok': False, 'error': 'enabled must be a boolean'}); return
        try:
            hook = history_db.add_webhook(data.get('url'), data.get('events'), secret=data.get('secret', ''),
                                          enabled=enabled)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[hooks] create failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'hook': hook})

    def api_hook_update(self, hid, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'webhook payload must be an object'}); return
        try:
            hook = history_db.update_webhook(hid, data)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[hooks] update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if hook is None:
            self._send(404, {'ok': False, 'error': 'webhook not found'}); return
        self._send(200, {'ok': True, 'hook': hook})

    def api_hook_delete(self, hid):
        try:
            deleted = history_db.delete_webhook(hid)
        except Exception as e:
            print('[hooks] delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'webhook not found'}); return
        self._send(200, {'ok': True, 'id': int(hid), 'deleted': True})

    def api_hook_test(self, data):
        data = data if isinstance(data, dict) else {}
        url = str(data.get('url') or '').strip()
        secret = str(data.get('secret') or '')
        if not url and data.get('webhook_id') is not None:
            wid_raw = data.get('webhook_id')
            if isinstance(wid_raw, bool) or not isinstance(wid_raw, int) or wid_raw <= 0:
                self._send(400, {'ok': False, 'error': 'webhook_id must be a positive integer'}); return
            try:
                hooks = history_db.list_webhooks_with_secrets()
            except Exception as e:
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            found = next((h for h in hooks if int(h.get('id')) == wid_raw), None)
            if not found:
                self._send(404, {'ok': False, 'error': 'webhook not found'}); return
            url = found.get('url') or ''
            secret = found.get('secret') or ''
        if not url:
            self._send(400, {'ok': False, 'error': 'url or webhook_id is required'}); return
        try:
            event_hub.validate_webhook_target(url)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        test_event = {'id': 0, 'name': 'test', 'created_at': datetime.now(timezone.utc).isoformat(),
                      'created_ts': round(time.time(), 3), 'data': {'message': 'Zivo webhook test'}}
        result = event_hub.deliver_webhook(url, test_event, secret)
        if not result.get('ok') and result.get('status') is None and result.get('error') and (
                'must' in str(result.get('error') or '') or 'resolve' in str(result.get('error') or '') or 'api' in str(result.get('error') or '')):
            self._send(400, {'ok': False, 'error': str(result.get('error'))[:220]}); return
        self._send(200, {'ok': True, 'delivered': bool(result.get('ok')), 'result': result})

    def api_sql_datasets(self):
        self._send(200, {'ok': True, 'datasets': sql_playground.list_datasets()})

    def api_sql_run(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'SQL payload must be an object'}); return
        try:
            out = sql_playground.run_query(data.get('dataset', 'school'), data.get('sql', ''),
                                           max_rows=data.get('max_rows', sql_playground.DEFAULT_MAX_ROWS),
                                           timeout_ms=data.get('timeout_ms', sql_playground.DEFAULT_TIMEOUT_MS))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        except Exception as e:
            self._send(500, {'ok': False, 'error': 'SQL playground error: ' + str(e)[:200]}); return
        self._send(200, out)

    def api_diagram_job_create(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'diagram payload must be an object'}); return
        question = str(data.get('question') or '').strip()
        explanation = str(data.get('explanation') or '').strip()
        if not question or not explanation:
            self._send(400, {'ok': False, 'error': 'question and explanation are required'}); return
        if len(question) > 4000 or len(explanation) > 12000:
            self._send(400, {'ok': False, 'error': 'question or explanation is too long'}); return
        rough_svg = data.get('rough_svg') if isinstance(data.get('rough_svg'), str) else ''
        raw_reply = data.get('raw_reply') if isinstance(data.get('raw_reply'), str) else ''
        if len(rough_svg) > 30000 or len(raw_reply) > 20000:
            self._send(400, {'ok': False, 'error': 'diagram draft is too long'}); return
        quiz = data.get('quiz') if isinstance(data.get('quiz'), dict) else None
        if not pi_diagram_allowed_here():
            self._send(403, {'ok': False, 'error': 'Diagram illustrator is not available for this workspace'}); return
        if not _quota_gate_for(self, 'diagram_jobs', 1):
            return
        try:
            jid = start_diagram_job(question, explanation, quiz, rough_svg or None, raw_reply or None,
                                   str(data.get('session_id') or 'mcp'), recovery=False, message_id=None,
                                   style=_resolve_diagram_style(None, data.get('diagram_style')))
        except Exception as e:
            self._send(503, {'ok': False, 'error': 'Could not start diagram job: ' + str(e)[:200]}); return
        self._send(200, {'ok': True, 'id': jid, 'job_id': jid, 'status': 'pending'})

    # ── Voice-only quiz, reading coach, session recap, dictation vocabulary ──
    def api_voice_quiz_start(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'voice quiz payload must be an object'}); return
        _voice_quiz_prune()
        items = []
        direct_item_id = data.get('item_id')
        direct_message_id = data.get('message_id')
        if direct_message_id is not None:
            if isinstance(direct_message_id, bool) or not isinstance(direct_message_id, int) or direct_message_id <= 0:
                self._send(400, {'ok': False, 'error': 'message_id must be a positive integer'}); return
        if direct_item_id is not None:
            if isinstance(direct_item_id, bool) or not isinstance(direct_item_id, int) or direct_item_id <= 0:
                self._send(400, {'ok': False, 'error': 'item_id must be a positive integer'}); return
        raw_limit = data.get('limit', 5)
        if isinstance(raw_limit, bool):
            limit = 5
        else:
            try:
                limit = max(1, min(int(raw_limit), 10))
            except (TypeError, ValueError, OverflowError):
                limit = 5
        try:
            if direct_message_id is not None:
                row = history_db.get_quiz_item_internal(message_id=direct_message_id)
                if row:
                    items.append(row)
            elif direct_item_id is not None:
                row = history_db.get_quiz_item_internal(item_id=direct_item_id)
                if row:
                    items.append(row)
            else:
                mode = str(data.get('mode') or 'due').strip().lower()
                if mode not in ('due', 'all'):
                    mode = 'due'
                queue = history_db.review_queue(mode=mode, kind='quiz', limit=limit)
                for qitem in (queue.get('items') or []):
                    if not isinstance(qitem, dict):
                        continue
                    qid_item = qitem.get('id') or qitem.get('item_id')
                    if qid_item is None:
                        continue
                    row = history_db.get_quiz_item_internal(item_id=qid_item)
                    if row and row.get('options') and isinstance(row.get('answer'), int) and row.get('answer') >= 0:
                        items.append(row)
        except Exception as e:
            print('[voice_quiz] start lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if data.get('item_id') is not None or data.get('message_id') is not None:
            # Single-item direct start is allowed even if item options are minimal.
            if not items:
                self._send(404, {'ok': False, 'error': 'quiz item not found'}); return
        if not items:
            empty_say = "No quiz items are ready right now. Switch to all quizzes or ask Zivo for a new quick check."
            self._send(200, {'ok': True, 'empty': True, 'total': 0, 'done': True, 'say': empty_say})
            return
        qid = uuid.uuid4().hex[:16]
        state = {'id': qid, 'items': items[:10], 'index': 0, 'correct': 0, 'created': time.time(),
                 'source': str(data.get('source') or ('review' if not (direct_item_id or direct_message_id) else 'chat'))}
        _voice_quiz_put(qid, state)
        payload = _voice_quiz_next_payload(qid, state)
        payload.update({'ok': True, 'empty': False})
        self._send(200, payload)

    def api_voice_quiz_answer(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'voice quiz answer payload must be an object'}); return
        qid = str(data.get('quiz_id') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{4,64}', qid):
            self._send(400, {'ok': False, 'error': 'quiz_id is required'}); return
        _voice_quiz_prune()
        try:
            state = _voice_quiz_get(qid)
        except Exception as e:
            print('[voice_quiz] session load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Voice quiz storage unavailable'}); return
        if state is None:
            self._send(404, {'ok': False, 'error': 'voice quiz session not found or expired'}); return
        items = state.get('items') or []
        idx = int(state.get('index') or 0)
        if idx >= len(items):
            self._send(200, {'ok': True, 'done': True, 'quiz_id': qid, 'say': 'This voice quiz is finished.'}); return
        item = items[idx]
        transcript = ''
        selected = None
        raw_option = data.get('option') if data.get('option') is not None else data.get('selected')
        try:
            if data.get('transcript') is not None:
                transcript = str(data.get('transcript') or '')
                selected = voice_quiz.match_option(transcript, item.get('options') or [])
            elif raw_option is not None:
                if isinstance(raw_option, bool):
                    raise ValueError('option must be an integer from 0 to 3')
                if isinstance(raw_option, str):
                    selected = voice_quiz.match_option(raw_option, item.get('options') or [])
                else:
                    if isinstance(raw_option, float) and not math.isfinite(raw_option):
                        raise ValueError('option must be an integer from 0 to 3')
                    try:
                        val = int(raw_option)
                    except (TypeError, ValueError, OverflowError):
                        raise ValueError('option must be an integer from 0 to 3')
                    if val < 0 or val > 3 or val >= len(item.get('options') or []):
                        raise ValueError('option is out of range')
                    selected = val
            else:
                raise ValueError('provide option or transcript')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        if selected is None:
            retry = voice_quiz.spoken_retry()
            self._send(200, {'ok': True, 'recognized': False, 'quiz_id': qid, 'index': idx, 'total': len(items),
                             'transcript': transcript, 'say': retry})
            return
        answer = item.get('answer')
        try:
            answer_idx = int(answer)
        except (TypeError, ValueError):
            answer_idx = -1
        correct = bool(0 <= answer_idx <= 3 and selected == answer_idx)
        ledger_result = None
        if item.get('item_id') or item.get('id'):
            try:
                ledger_result = history_db.review_quiz_answer(
                    item.get('item_id') or item.get('id'), selected,
                    elapsed_ms=int(data.get('elapsed_ms') or 0) if not isinstance(data.get('elapsed_ms'), bool) else 0)
            except Exception as e:
                print('[voice_quiz] ledger update skipped: %r' % (e,), flush=True)
        explanation = str(item.get('explanation') or '')
        try:
            state = _voice_quiz_get(qid)
        except Exception as e:
            print('[voice_quiz] session load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Voice quiz storage unavailable'}); return
        if state is None:
            self._send(404, {'ok': False, 'error': 'voice quiz session expired'}); return
        if correct:
            state['correct'] = int(state.get('correct') or 0) + 1
        state['index'] = int(state.get('index') or 0) + 1
        done = int(state['index']) >= len(items)
        score = int(state.get('correct') or 0)
        result_say = voice_quiz.spoken_result(correct, answer_idx, explanation, done=done, score=score, total=len(items))
        out = {'ok': True, 'recognized': True, 'quiz_id': qid, 'correct': correct, 'selected': selected,
               'correct_index': answer_idx, 'correct_letter': 'ABCD'[answer_idx] if 0 <= answer_idx <= 3 else '?',
               'explanation': explanation, 'transcript': transcript, 'score': score, 'done': done,
               'index': int(state.get('index') or 0), 'total': len(items), 'result_say': result_say}
        if ledger_result is not None:
            out['ledger'] = {k: ledger_result.get(k) for k in ('correct', 'correction', 'item', 'summary') if k in ledger_result}
        if done:
            _voice_quiz_delete(qid)
            out['say'] = result_say
        else:
            _voice_quiz_put(qid, state)
            nxt = _voice_quiz_next_payload(qid, state, prefix_say=result_say)
            out.update({'say': nxt.get('say'), 'item': nxt.get('item'), 'question_say': nxt.get('question_say'),
                        'index': nxt.get('index'), 'total': nxt.get('total')})
        self._send(200, out)

    def api_voice_quiz_repeat(self, data):
        data = data if isinstance(data, dict) else {}
        qid = str(data.get('quiz_id') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{4,64}', qid):
            self._send(400, {'ok': False, 'error': 'quiz_id is required'}); return
        _voice_quiz_prune()
        try:
            state = _voice_quiz_get(qid)
        except Exception as e:
            print('[voice_quiz] session load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Voice quiz storage unavailable'}); return
        if state is None:
            self._send(404, {'ok': False, 'error': 'voice quiz session not found or expired'}); return
        payload = _voice_quiz_next_payload(qid, state)
        payload.update({'ok': True, 'repeated': True})
        self._send(200, payload)

    def api_voice_quiz_stop(self, data):
        data = data if isinstance(data, dict) else {}
        qid = str(data.get('quiz_id') or '').strip()
        removed = _voice_quiz_delete(qid) if qid else False
        self._send(200, {'ok': True, 'stopped': bool(removed), 'quiz_id': qid})

    def api_reading_passages(self):
        self._send(200, {'ok': True, 'passages': list(reading_coach.PASSAGES)})

    def api_recaps_list(self):
        try:
            recaps = history_db.list_session_recaps(limit=30)
        except Exception as e:
            print('[recap] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'recaps': recaps})

    def api_recap_create(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'recap payload must be an object'}); return
        transcript = data.get('transcript') if isinstance(data.get('transcript'), str) else ''
        duration = data.get('duration_sec')
        try:
            if isinstance(duration, bool) or duration is None or duration == '':
                duration = 0.0
            else:
                duration = float(duration)
                if not math.isfinite(duration) or duration < 0:
                    raise ValueError('duration_sec must be a non-negative finite number')
            if data.get('audio_b64'):
                b64 = data.get('audio_b64')
                if not isinstance(b64, str) or len(b64) > 16 * 1024 * 1024:
                    raise ValueError('audio_b64 is invalid or too large')
                if not _quota_gate_for(self, 'asr_calls', 1):
                    return
                tr, dur, _asr = transcribe_upload(b64, str(data.get('mime') or 'audio/webm'))
                transcript = tr or ''
                if not duration or duration <= 0:
                    duration = dur
            if not str(transcript or '').strip():
                raise ValueError('Speak or type a few notes first')
            if len(str(transcript)) > 12000:
                raise ValueError('recap is too long (max 12000 characters)')
            structured = recap.structure_recap(transcript, duration)
            saved = history_db.save_session_recap(transcript, session_id=data.get('session_id'),
                                                  duration_sec=structured.get('duration_sec') or 0, structured=structured)
        except (ValueError, TypeError) as e:
            self._send(400, {'ok': False, 'error': str(e)[:240]}); return
        except OverflowError:
            self._send(400, {'ok': False, 'error': 'duration_sec is out of range'}); return
        except Exception as e:
            print('[recap] save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'recap': saved})

    def api_recap_delete(self, rid):
        try:
            deleted = history_db.delete_session_recap(rid)
        except Exception as e:
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'recap not found'}); return
        self._send(200, {'ok': True, 'id': int(rid), 'deleted': True})

    def api_dictation_vocab_list(self):
        try:
            entries = history_db.list_dictation_vocab(100)
        except Exception as e:
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'entries': entries})

    def api_dictation_vocab_delete(self, vid):
        try:
            deleted = history_db.delete_dictation_vocab(vid)
        except Exception as e:
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'vocabulary entry not found'}); return
        self._send(200, {'ok': True, 'id': int(vid), 'deleted': True})

    def api_voice_command(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'voice command payload must be an object'}); return
        text = data.get('text')
        if not isinstance(text, str) or not text.strip():
            self._send(400, {'ok': False, 'error': 'text is required'}); return
        if len(text) > 400:
            self._send(400, {'ok': False, 'error': 'text is too long'}); return
        res = voice_commands.parse_voice_command(text)
        if not res.get('matched'):
            self._send(200, {'ok': True, 'matched': False, 'command': None, 'ack': ''}); return
        self._send(200, {'ok': True, 'matched': True, 'ack': res.get('say') or '',
                         'command': {'action': res.get('action'), 'args': res.get('args') or {}, 'say': res.get('say') or '', 'echo': res.get('echo') or ''}})

    # ── Document Library / Source Shelf ────────────────────────────────────
    def _doc_id_from_path(self):
        path = self.path.split('?', 1)[0]
        m = re.fullmatch(r'/api/documents/([A-Za-z0-9_-]{4,80})', path)
        if not m:
            raise ValueError('invalid document id')
        return m.group(1)

    def api_documents_list(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            data = history_db.list_documents(query=(q.get('query') or [''])[0], collection_id=(q.get('collection_id') or [None])[0],
                                             limit=(q.get('limit') or ['100'])[0], offset=(q.get('offset') or ['0'])[0])
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] documents list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_documents_mastery(self):
        try:
            data = history_db.documents_mastery()
        except Exception as e:
            print('[db] documents mastery failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_document_detail(self):
        try:
            did = self._doc_id_from_path()
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        q = parse_qs(urlparse(self.path).query)
        include_text = (q.get('include_text') or ['0'])[0].strip().lower() in ('1', 'true', 'yes')
        try:
            doc = history_db.get_document(did, include_text=include_text)
        except Exception as e:
            print('[db] document load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not doc:
            self._send(404, {'ok': False, 'error': 'document not found'}); return
        self._send(200, {'ok': True, 'document': doc})

    def api_document_update(self, data):
        try:
            did = self._doc_id_from_path()
            if not isinstance(data, dict):
                raise ValueError('document payload must be an object')
            allowed = {'text', 'filename', 'name', 'collection_id', 'pinned'}
            if not any(k in data for k in allowed):
                raise ValueError('no document fields provided')
            # Validate every supplied field first so a bad field never leaves a partial edit.
            if 'text' in data:
                if not isinstance(data.get('text'), str):
                    raise ValueError('text must be a string')
                if not data.get('text').strip():
                    raise ValueError('text cannot be empty')
                if len(data.get('text')) > 400000:
                    raise ValueError('document text is too long')
            new_name = None
            if 'filename' in data or 'name' in data:
                raw_name = data.get('filename') if 'filename' in data else data.get('name')
                if not isinstance(raw_name, str):
                    raise ValueError('filename must be a string')
                new_name = raw_name.strip()
                if not new_name:
                    raise ValueError('filename is required')
            if 'collection_id' in data:
                raw_cid = data.get('collection_id')
                if raw_cid is not None:
                    if isinstance(raw_cid, bool):
                        raise ValueError('collection_id must be an integer or null')
                    try:
                        cid_check = int(raw_cid)
                    except (TypeError, ValueError):
                        raise ValueError('collection_id must be an integer or null')
                    if cid_check <= 0:
                        raise ValueError('collection_id must be positive')
                    try:
                        cols_now = history_db.list_document_collections()
                        col_ok = any(int(c.get('id') or 0) == cid_check for c in cols_now if isinstance(c, dict))
                    except Exception as exc:
                        print('[db] collection lookup failed: %r' % (exc,), flush=True)
                        col_ok = True
                    if not col_ok:
                        raise ValueError('collection not found')
            if 'pinned' in data and not isinstance(data.get('pinned'), bool):
                raise ValueError('pinned must be a boolean')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        try:
            doc = None
            if 'text' in data:
                doc = history_db.update_document_text(did, data.get('text'))
                if doc is None:
                    self._send(404, {'ok': False, 'error': 'document not found'}); return
                with ATTACH_LOCK:
                    rec = attachments.get(_tkey(did))
                    if rec is not None:
                        rec['text'] = doc['text']; rec['chars'] = doc['chars']; rec['format'] = doc.get('format') or rec.get('format')
            if new_name is not None:
                doc = history_db.rename_document(did, new_name)
                if doc is None:
                    self._send(404, {'ok': False, 'error': 'document not found'}); return
                with ATTACH_LOCK:
                    rec = attachments.get(_tkey(did))
                    if rec is not None: rec['filename'] = doc['filename']
            if 'collection_id' in data:
                doc = history_db.set_document_collection(did, data.get('collection_id'))
                if doc is None:
                    self._send(404, {'ok': False, 'error': 'document not found'}); return
            if 'pinned' in data:
                doc = history_db.set_document_pinned(did, data.get('pinned'))
                if doc is None:
                    self._send(404, {'ok': False, 'error': 'document not found'}); return
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] document update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        # Always return the fresh, complete record (with edited text when it changed).
        try:
            fresh = history_db.get_document(did, include_text=('text' in data))
            if fresh:
                doc = fresh
        except Exception:
            pass
        self._send(200, {'ok': True, 'document': doc})

    def api_document_delete(self):
        try:
            did = self._doc_id_from_path()
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        try:
            deleted = history_db.delete_document(did)
        except Exception as e:
            print('[db] document delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        with ATTACH_LOCK:
            attachments.pop(_tkey(did), None)
        if not deleted:
            self._send(404, {'ok': False, 'error': 'document not found'}); return
        self._send(200, {'ok': True, 'id': did, 'deleted': True})

    def api_document_collections_list(self):
        try:
            cols = history_db.list_document_collections()
        except Exception as e:
            print('[db] collections load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'collections': cols})

    def api_document_collection_create(self, data):
        try:
            row = history_db.create_document_collection((data or {}).get('name') if isinstance(data, dict) else None)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] collection create failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'collection': row})

    def api_document_collection_update(self, cid, data):
        try:
            row = history_db.rename_document_collection(cid, (data or {}).get('name') if isinstance(data, dict) else None)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] collection update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if row is None:
            self._send(404, {'ok': False, 'error': 'collection not found'}); return
        self._send(200, {'ok': True, 'collection': row})

    def api_document_collection_delete(self, cid):
        try:
            deleted = history_db.delete_document_collection(cid)
        except Exception as e:
            print('[db] collection delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'collection not found'}); return
        self._send(200, {'ok': True, 'id': int(cid), 'deleted': True})

    # ── Goal spaces + extended profile ─────────────────────────────────────
    def api_goal_spaces_list(self):
        try:
            rows = history_db.list_goal_spaces()
            profile = history_db.get_learner_profile()
        except Exception as e:
            print('[db] goal spaces load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'goal_spaces': rows, 'prefs': profile.get('prefs') if isinstance(profile, dict) else {}})

    def api_goal_space_create(self, data):
        if not isinstance(data, dict): raise ValueError('goal space payload must be an object')
        try:
            row = history_db.create_goal_space(data.get('name'), data.get('description', ''), data.get('target_date', ''))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] goal space create failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'goal_space': row})

    def api_goal_space_update(self, gid, data):
        try:
            row = history_db.update_goal_space(gid, data if isinstance(data, dict) else {})
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] goal space update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if row is None:
            self._send(404, {'ok': False, 'error': 'goal space not found'}); return
        self._send(200, {'ok': True, 'goal_space': row})

    def api_goal_space_delete(self, gid):
        try:
            deleted = history_db.delete_goal_space(gid)
        except Exception as e:
            print('[db] goal space delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'goal space not found'}); return
        self._send(200, {'ok': True, 'id': int(gid), 'deleted': True})

    # ── Search / sessions (pin, fork) ──────────────────────────────────────
    def api_search(self):
        q = parse_qs(urlparse(self.path).query)
        query = (q.get('q') or [''])[0]
        try:
            data = history_db.search_messages(query, limit=(q.get('limit') or ['20'])[0],
                                              session_id=(q.get('session_id') or [None])[0] or None,
                                              kind=(q.get('kind') or [None])[0] or None)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] search failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_session_update(self, data):
        try:
            sid = self._session_id_from_path()
            if not isinstance(data, dict):
                raise ValueError('session payload must be an object')
            if not any(k in data for k in ('title', 'pinned', 'persona', 'goal_space_id')):
                raise ValueError('provide title, pinned, persona or goal_space_id')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        row = None
        try:
            if 'title' in data:
                title = strip_long_dashes(str(data.get('title') or '').strip())
                if not title:
                    raise ValueError('title is required')
                row = history_db.rename_session(sid, title)
                if row is None:
                    self._send(404, {'ok': False, 'error': 'chat not found'}); return
            if 'pinned' in data:
                row = history_db.set_session_pinned(sid, data.get('pinned'))
                if row is None:
                    self._send(404, {'ok': False, 'error': 'chat not found'}); return
            persona_val = None
            if 'persona' in data:
                persona_val = learner_style.clean_persona(data.get('persona'))
                ok = history_db.set_session_persona(sid, persona_val)
                if not ok:
                    self._send(404, {'ok': False, 'error': 'chat not found'}); return
                row = row or history_db.get_session_meta(sid)
            if 'goal_space_id' in data:
                raw_gid = data.get('goal_space_id')
                gid = None
                if raw_gid not in (None, '', 0):
                    if isinstance(raw_gid, bool):
                        raise ValueError('goal_space_id must be an integer or null')
                    try:
                        gid = int(raw_gid)
                    except (TypeError, ValueError):
                        raise ValueError('goal_space_id must be an integer or null')
                    if gid <= 0:
                        raise ValueError('goal_space_id must be positive')
                    if not history_db.get_goal_space(gid):
                        raise ValueError('goal space not found')
                row = history_db.set_session_goal_space(sid, gid)
                if row is None:
                    self._send(404, {'ok': False, 'error': 'chat not found'}); return
            with SESS_LOCK:
                live = sessions.get(_tkey(sid))
                if live is not None:
                    if 'persona' in data and persona_val is not None:
                        live['persona'] = persona_val
                    if 'goal_space_id' in data:
                        live['goal_space_id'] = row.get('goal_space_id') if isinstance(row, dict) else None
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] session update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        body = {'ok': True, 'session': row}
        if 'persona' in data:
            body['persona'] = persona_val
        self._send(200, body)
    def api_session_fork(self, data, sid=None):
        try:
            sid = sid or self._session_id_from_path()
            if not isinstance(data, dict):
                raise ValueError('fork payload must be an object')
            turn_index = data.get('turn_index')
            message_id = data.get('message_id')
            if turn_index is None and message_id is None:
                raise ValueError('turn_index or message_id is required')
            title = data.get('title')
            out = history_db.fork_session(sid, turn_index=turn_index, message_id=message_id, title=title)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] fork failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **out})

    # ── Hints, remediation follow-up, practice blocks ──────────────────────
    def api_quiz_hint(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'quiz hint payload must be an object'}); return
        mid = data.get('message_id'); iid = data.get('item_id'); rung_raw = data.get('rung')
        if mid is None and iid is None:
            self._send(400, {'ok': False, 'error': 'message_id or item_id is required'}); return
        rung_arg = None
        if rung_raw is not None:
            if isinstance(rung_raw, bool) or not isinstance(rung_raw, int) or not 1 <= rung_raw <= remediation.HINT_RUNGS:
                self._send(400, {'ok': False, 'error': 'rung must be an integer from 1 to 4'}); return
            rung_arg = rung_raw
        try:
            item = history_db.get_quiz_item_internal(message_id=mid, item_id=iid)
        except Exception as e:
            print('[db] hint item lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not item:
            self._send(404, {'ok': False, 'error': 'quick check not found'}); return
        try:
            cached_info = history_db.get_quiz_hints(item_id=item['id'])
        except Exception as e:
            print('[db] hint cache lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        hints_list = cached_info.get('hints') or []
        if rung_arg is not None:
            rung = rung_arg
        else:
            rung = next((i + 1 for i in range(remediation.HINT_RUNGS) if i >= len(hints_list) or not hints_list[i]), remediation.HINT_RUNGS)
        existing = hints_list[rung - 1] if rung - 1 < len(hints_list) and hints_list[rung - 1] else ""
        quiz = {'question': item.get('question') or '', 'options': item.get('options') or [], 'answer': item.get('answer'), 'explanation': item.get('explanation') or ''}
        if existing:
            try:
                history_db.mark_quiz_hint_revealed(item_id=item['id'], rung=rung)
            except Exception as e:
                print('[hint] reveal mark failed: %r' % (e,), flush=True)
            self._send(200, {'ok': True, 'rung': rung, 'total': remediation.HINT_RUNGS, 'hint': existing, 'cached': True,
                             'fallback': False, 'hints_used': max(int(cached_info.get('count') or len(cached_info.get('cached') or [])), rung), 'item_id': item['id']}); return
        prompt = remediation.hint_prompt(quiz, rung, wrong_pick=item.get('wrong_pick'), prior_hints=cached_info.get('cached') or [])
        raw_text = None; pi_ok = False
        if pi_hint_available():
            if not _quota_gate_for(self, 'chat_turns', 1):
                return
            try:
                out = run_hint_coach(prompt)
                raw_text = (out or {}).get('text')
                pi_ok = bool(raw_text)
            except Exception as e:
                print('[hint] Pi hint failed, using fallback: %r' % (e,), flush=True)
        if raw_text:
            parsed = remediation.parse_hint(raw_text, quiz, rung)
        else:
            parsed = {'hint': remediation.fallback_hint(quiz, rung), 'safe': False, 'fallback': True, 'raw_hint': ''}
        hint_text = parsed.get('hint') or remediation.fallback_hint(quiz, rung)
        try:
            saved = history_db.save_quiz_hint(item_id=item['id'], rung=rung, hint=hint_text)
        except Exception as e:
            print('[db] hint save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not saved.get('found'):
            self._send(404, {'ok': False, 'error': 'quick check not found'}); return
        try:
            history_db.mark_quiz_hint_revealed(item_id=item['id'], rung=rung)
        except Exception as e:
            print('[hint] reveal mark failed: %r' % (e,), flush=True)
        self._send(200, {'ok': True, 'rung': rung, 'total': remediation.HINT_RUNGS, 'hint': saved.get('hint') or hint_text,
                         'cached': bool(saved.get('cached')), 'fallback': bool(parsed.get('fallback')) or not pi_ok,
                         'hints_used': max(int(saved.get('hints_used') or 0), rung), 'item_id': item['id']})

    def api_quiz_followup(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'follow-up payload must be an object'}); return
        sid = str(data.get('session_id') or '').strip()
        if not sid or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', sid):
            self._send(400, {'ok': False, 'error': 'invalid session_id'}); return
        mid = data.get('message_id')
        if isinstance(mid, bool) or not isinstance(mid, int) or mid <= 0:
            self._send(400, {'ok': False, 'error': 'message_id must be a positive integer'}); return
        try:
            ctx = history_db.quiz_context_for_followup(sid, mid)
            db_meta = history_db.get_session_meta(sid)
        except Exception as e:
            print('[db] followup context failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if ctx is None:
            self._send(404, {'ok': False, 'error': 'quick check not found in this chat'}); return
        if not db_meta:
            self._send(404, {'ok': False, 'error': 'chat not found'}); return
        now_ts = time.time()
        with SESS_LOCK:
            sess = sessions.get(_tkey(sid))
            if sess is None:
                meta = db_meta.get('metadata') if isinstance(db_meta.get('metadata'), dict) else {}
                sess = {'created': now_ts, 'last_used': now_ts, 'last_effort': meta.get('last_effort'),
                        'pending_notes': list(meta.get('pending_notes') or []) if isinstance(meta.get('pending_notes'), list) else [],
                        'turn': int(db_meta.get('last_turn') or 0), 'last_diagram_turn': meta.get('last_diagram_turn'),
                        'last_compaction': meta.get('last_compaction'), 'persona': meta.get('persona') or 'default',
                        'learning_path': keep_learning.normalize_path(meta.get('learning_path')),
                        'learning_paths_archive': keep_learning.normalize_archive(meta.get('learning_paths_archive')),
                        'goal_space_id': db_meta.get('goal_space_id')}
                sessions[_tkey(sid)] = sess
            active_path_fu = keep_learning.normalize_path(sess.get('learning_path'))
            path_archive_fu = keep_learning.normalize_archive(sess.get('learning_paths_archive'))
            sess['last_used'] = now_ts
            sess['turn'] = int(sess.get('turn') or 0) + 1
            turn = sess['turn']
            effort = sess.get('last_effort') if sess.get('last_effort') in EFFORT_LEVELS else 'high'
        visible = strip_long_dashes('Explain my mistake on: ' + str(ctx.get('question') or 'that quick check')[:140])
        prompt_block = remediation.remediation_prompt(ctx, confidence=ctx.get('confidence'), hints_used=ctx.get('hints_used') or 0)
        pi_input = visible + '\n\n' + prompt_block
        try:
            if not pi_session_exists(sid):
                prior = history_db.get_prior_messages(sid)
                hctx = build_history_context(prior)
                if hctx:
                    pi_input = hctx + '\n\n' + pi_input
        except Exception:
            pass
        def _rebuild_followup_compacted(_old_input):
            try:
                _prior_f = history_db.get_prior_messages(sid)
            except Exception:
                _prior_f = []
            _hctx_f = build_history_context(_prior_f, max_messages=6, max_chars=8000)
            return ((_hctx_f + '\n\n') if _hctx_f else '') + pi_input

        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        try:
            r = run_tutor_turn_resilient(sid, pi_input, thinking=effort, rebuild_context=_rebuild_followup_compacted)
        except Exception as e:
            print('[tutor] Pi follow-up failed session=%s: %r' % (sid, e), flush=True)
            # Keep the failed follow-up from poisoning the shared Pi session
            # or consuming the next turn number for the rest of the chat.
            try:
                delete_pi_session(sid)
            except Exception:
                pass
            with SESS_LOCK:
                failed_sess = sessions.get(_tkey(sid))
                if failed_sess is not None and int(failed_sess.get('turn', 0) or 0) == turn:
                    failed_sess['turn'] = max(0, turn - 1)
            self._send(502, {'ok': False, 'error': 'Pi tutor failed: ' + str(e)[:400]}); return
        raw_reply = strip_long_dashes(((r or {}).get('text') or '').strip())
        if not raw_reply:
            self._send(502, {'ok': False, 'error': 'Pi returned an empty follow-up'}); return
        try:
            parsed, _issues = parse_blocks_with_issues(raw_reply)
        except Exception as e:
            self._send(502, {'ok': False, 'error': 'could not parse Pi reply: ' + str(e)[:200]}); return
        reply = parsed.get('text') or ''
        quiz = shuffle_quiz_options(parsed.get('quiz')) if parsed.get('quiz') else None
        diagram = parsed.get('diagram')
        _raw_fu_blocks = parsed.get('blocks') if isinstance(parsed.get('blocks'), list) else []
        try:
            blocks, _sql_refs_fu = split_block_sql_refs(_raw_fu_blocks)
        except Exception:
            blocks, _sql_refs_fu = _raw_fu_blocks, {}
        if not reply:
            reply = 'Let us look at that idea a different way.'
        parsed_path_fu = parsed.get('learning_path') if isinstance(parsed.get('learning_path'), dict) else None
        if parsed_path_fu is not None or active_path_fu is not None:
            active_path_fu, path_archive_fu = keep_learning.apply_turn(
                active_path_fu, path_archive_fu, parsed_path_fu,
                user_text=visible, reply=reply, turn_index=turn, quiz=quiz,
            )
        followup_items_fu = []
        if active_path_fu is not None:
            fu_list, followup_items_fu = keep_learning.ensure_path_followups(parsed.get('followups') or [], active_path_fu)
            followups = history_db.clean_followups(fu_list)
        else:
            followups = history_db.clean_followups(
                ensure_followups(parsed.get('followups') or [], visible, reply,
                                 quiz=quiz, blocks=blocks, diagram=diagram)
            )
        sources = history_db.clean_sources((r or {}).get('sources') or [])
        usage = (r or {}).get('usage') or {}
        try:
            saved = history_db.save_turn(sid, visible, reply, turn_index=turn, quiz=quiz, diagram=diagram,
                                         reasoning_effort=effort, sources=sources, blocks=blocks,
                                         sql_refs=_sql_refs_fu, followups=followups,
                                         llm_runner='pi', usage=usage)
        except Exception as e:
            print('[db] follow-up save failed session=%s: %r' % (sid, e), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        aid = saved.get('assistant_message_id'); uid = saved.get('user_message_id')
        new_review_items = []
        if aid is not None:
            try:
                new_review_items = history_db.review_items_for_message(aid, session_id=sid)
            except Exception:
                new_review_items = []
        with SESS_LOCK:
            sess['last_effort'] = effort; sess['last_used'] = time.time()
            sess['learning_path'] = active_path_fu
            sess['learning_paths_archive'] = path_archive_fu
            meta_snapshot = {'last_effort': sess.get('last_effort'), 'last_diagram_turn': sess.get('last_diagram_turn'),
                             'last_compaction': sess.get('last_compaction'), 'pending_notes': list(sess.get('pending_notes') or []),
                             'turn': sess.get('turn'), 'persona': sess.get('persona') or 'default'}
            if active_path_fu is not None:
                meta_snapshot['learning_path'] = active_path_fu
            if path_archive_fu:
                meta_snapshot['learning_paths_archive'] = path_archive_fu
        try:
            history_db.update_session_meta(sid, meta_snapshot)
        except Exception:
            pass
        body = {'ok': True, 'session_id': sid, 'user_message_id': uid, 'assistant_message_id': aid,
                'reply': reply, 'quiz': quiz, 'diagram': diagram, 'blocks': blocks,
                'followups': followups, 'followup_items': followup_items_fu,
                'learning_path': active_path_fu, 'learning_paths_archive': path_archive_fu,
                'sources': sources,
                'review_items': new_review_items, 'visible_text': visible, 'confidence': ctx.get('confidence'),
                'hints_used': ctx.get('hints_used') or 0, 'reasoning_effort': effort,
                'session_title': saved.get('title')}
        summary = review_summary_or_none()
        if summary is not None:
            body['review_summary'] = summary
        self._send(200, body)

    def api_practice_block(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'practice payload must be an object'}); return
        sid = str(data.get('session_id') or '').strip()
        if not sid or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', sid):
            self._send(400, {'ok': False, 'error': 'invalid session_id'}); return
        mid = data.get('message_id'); bidx = data.get('block_index')
        if isinstance(mid, bool) or not isinstance(mid, int) or mid <= 0:
            self._send(400, {'ok': False, 'error': 'message_id must be a positive integer'}); return
        if isinstance(bidx, bool) or not isinstance(bidx, int) or bidx < 0 or bidx > 100:
            self._send(400, {'ok': False, 'error': 'block_index must be a non-negative integer'}); return
        response = data.get('response')
        if response is None:
            self._send(400, {'ok': False, 'error': 'response is required'}); return
        if not isinstance(response, (str, list)):
            self._send(400, {'ok': False, 'error': 'response must be a string or list of strings'}); return
        try:
            found = history_db.get_message_practice_block(sid, mid, bidx)
        except Exception as e:
            print('[db] practice block load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not found:
            self._send(404, {'ok': False, 'error': 'practice block not found'}); return
        block = found.get('block') or {}
        if str(block.get('type') or '').lower() not in ('cloze', 'shortanswer', 'worked'):
            self._send(400, {'ok': False, 'error': 'block is not a practice block'}); return
        grade = practice_blocks.grade_block(block, response)
        state = practice_blocks.public_progress(block, grade)
        try:
            saved = history_db.save_practice_block(sid, mid, bidx, state)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] practice block save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if saved is None:
            self._send(404, {'ok': False, 'error': 'message not found'}); return
        result = {'correct': bool(grade.get('correct')), 'reason': grade.get('reason') or ''}
        for key in ('score', 'total', 'items', 'normalized_input', 'matched', 'unit_note', 'value', 'unit'):
            if key in grade:
                result[key] = grade[key]
        explanation = str(block.get('explanation') or '') if grade.get('correct') else ''
        updated_path = _record_learning_path_assessment(
            sid, correct=bool(grade.get('correct')),
            text=str(block.get('title') or block.get('prompt') or ''),
        )
        resp_body = {'ok': True, 'message_id': mid, 'block_index': bidx, 'block_type': str(block.get('type') or ''),
                     'result': result, 'state': saved.get('state') or state, 'saved': True, 'explanation': explanation}
        if updated_path is not None:
            resp_body['learning_path'] = updated_path
        self._send(200, resp_body)

    # ── Quiz packs, question bank, Anki export ─────────────────────────────
    def api_quiz_packs(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'quiz pack payload must be an object'}); return
        ids = []
        for key in ('document_ids', 'attachment_ids'):
            raw = data.get(key)
            if raw is not None:
                if not isinstance(raw, list):
                    self._send(400, {'ok': False, 'error': '%s must be a list of ids' % key}); return
                for x in raw:
                    if isinstance(x, str) and x.strip() and x.strip() not in ids:
                        ids.append(x.strip())
        atts = get_attachments(ids) if ids else []
        if ids and not atts:
            self._send(400, {'ok': False, 'error': 'Document not found or removed from your shelf.', 'error_code': 'document_missing'}); return
        text_parts = []
        names = []
        for a in atts:
            names.append(str(a.get('filename') or 'document'))
            text_parts.append('===== ' + str(a.get('filename') or 'document') + ' =====\n' + str(a.get('text') or ''))
        typed = data.get('text')
        if typed is not None:
            if not isinstance(typed, str):
                self._send(400, {'ok': False, 'error': 'text must be a string'}); return
            if typed.strip():
                text_parts.append(typed.strip())
        source_text = '\n\n'.join(text_parts).strip()
        if not source_text:
            self._send(400, {'ok': False, 'error': 'Attach a document or provide study text first.'}); return
        count_raw = data.get('count', 5)
        if isinstance(count_raw, bool):
            self._send(400, {'ok': False, 'error': 'count must be an integer from 1 to 12'}); return
        try:
            count = int(count_raw)
        except (TypeError, ValueError):
            count = 5
        if count < 1 or count > quiz_packs_mod.MAX_PACK_ITEMS:
            count = max(1, min(count, quiz_packs_mod.MAX_PACK_ITEMS))
        topic = str(data.get('topic') or '').strip()[:100]
        title_req = str(data.get('title') or '').strip()[:120]
        difficulty = str(data.get('difficulty') or 'standard').strip().lower()
        if not pi_quiz_pack_available():
            self._send(503, {'ok': False, 'error': 'Quiz pack generation unavailable: Pi binary, prompt, or provider key missing'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        source_name = ', '.join(names)[:200] if names else 'typed notes'
        try:
            job = studio_jobs.submit_quiz_pack_job({
                'source_text': source_text,
                'document_ids': ids,
                'count': count,
                'topic': topic,
                'title': title_req,
                'difficulty': difficulty,
                'source_name': source_name,
            })
        except RuntimeError as e:
            if 'queue_full' in str(e).lower():
                self._send(429, {'ok': False, 'error': 'The background queue is full. Wait a moment and try again.'}); return
            self._send(503, {'ok': False, 'error': 'Could not queue quiz pack: ' + str(e)[:220]}); return
        except Exception as e:
            self._send(503, {'ok': False, 'error': 'Could not queue quiz pack: ' + str(e)[:220]}); return
        self._send(202, {'ok': True, 'status': job.get('status') or 'pending', 'job_id': job.get('id'), 'job': job})

    def api_banks_list(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            import ledger_db as _ledger_db
            data = _ledger_db.enriched_bank(kind=(q.get('kind') or [None])[0], topic=(q.get('topic') or [None])[0],
                                            q=(q.get('q') or [None])[0], limit=(q.get('limit') or ['100'])[0],
                                            offset=(q.get('offset') or ['0'])[0],
                                            pack_id=(q.get('pack_id') or [None])[0])
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] question bank load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_bank_delete(self, item_id):
        try:
            iid = int(item_id)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'invalid bank item id'}); return
        try:
            deleted = history_db.delete_question_bank_item(iid)
        except Exception as e:
            print('[db] question bank delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'bank item not found'}); return
        self._send(200, {'ok': True, 'id': iid, 'deleted': True})

    def api_export_anki(self):
        q = parse_qs(urlparse(self.path).query)
        fmt = ((q.get('format') or ['apkg'])[0] or 'apkg').strip().lower()
        if fmt not in ('apkg', 'tsv'):
            self._send(400, {'ok': False, 'error': 'format must be apkg or tsv'}); return
        json_mode = str((q.get('json') or [''])[0]).strip().lower() in ('1', 'true', 'yes')
        scope = ((q.get('scope') or ['all'])[0] or 'all').strip().lower()
        topic = (q.get('topic') or [None])[0] or None
        session_id = (q.get('session_id') or [None])[0] or None
        try:
            items = history_db.export_anki_items(scope=scope, topic=topic, session_id=session_id)
        except Exception as e:
            print('[db] anki export failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        deck_name = 'Zivo' + ((' - ' + str(topic or scope)) if (topic or scope not in ('all',)) else '')
        safe_scope = re.sub(r'[^A-Za-z0-9_-]', '_', str(topic or scope))[:40] or 'all'
        try:
            if fmt == 'tsv':
                data = study_kit.build_tsv(items, deck_name=deck_name)
                filename = 'zivo-anki-%s.tsv' % safe_scope
                ctype = 'text/tab-separated-values; charset=utf-8'
            else:
                data = study_kit.build_apkg(items, deck_name=deck_name)
                filename = 'zivo-anki-%s.apkg' % safe_scope
                ctype = 'application/octet-stream'
            if json_mode:
                raw_bytes = data.encode('utf-8') if isinstance(data, str) else bytes(data)
                if len(raw_bytes) > 6 * 1024 * 1024:
                    self._send(413, {'ok': False, 'error': 'Anki export is too large to return as base64; use the browser download.'}); return
                self._send(200, {'ok': True, 'format': fmt, 'scope': scope, 'topic': topic, 'session_id': session_id,
                                 'filename': filename, 'bytes': len(raw_bytes),
                                 'content_b64': base64.b64encode(raw_bytes).decode('ascii')})
            else:
                self._send_download(200, data, ctype, filename)
        except Exception as e:
            print('[anki] export build failed: %r' % (e,), flush=True)
            self._send(500, {'ok': False, 'error': 'Could not build Anki export: ' + str(e)[:200]})

    # ── Opt-in timed mock exam API ─────────────────────────────────────────
    def api_exams_list(self):
        try:
            exams = history_db.list_exams()
        except Exception as e:
            print('[db] exams list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'exams': exams})

    def api_exam_create(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'exam payload must be an object'}); return
        try:
            out = history_db.create_exam(
                data.get('title') or 'Mock exam', time_limit_sec=data.get('time_limit_sec', history_db.EXAM_DEFAULT_SEC),
                count=data.get('count', 10), source=data.get('source') or 'bank', topic=data.get('topic'),
                session_id=data.get('session_id'), bank_ids=data.get('bank_ids'),
                shuffle=data.get('shuffle', True), shuffle_seed=data.get('shuffle_seed', data.get('seed')),
            )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:240]}); return
        except Exception as e:
            print('[db] exam create failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **out})

    def api_exam_detail(self, eid):
        try:
            exam = history_db.get_exam(eid)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] exam load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not exam:
            self._send(404, {'ok': False, 'error': 'exam not found'}); return
        self._send(200, {'ok': True, 'exam': exam})

    def api_exam_answer(self, eid, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'exam answer payload must be an object'}); return
        item_id = data.get('item_id'); response = data.get('response')
        if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id <= 0:
            self._send(400, {'ok': False, 'error': 'item_id must be a positive integer'}); return
        if isinstance(response, bool) or not isinstance(response, int) or not 0 <= response <= 3:
            self._send(400, {'ok': False, 'error': 'response must be an integer from 0 to 3'}); return
        try:
            out = history_db.record_exam_response(eid, item_id, response, elapsed_ms=data.get('elapsed_ms', 0))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] exam answer failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if out is None:
            self._send(404, {'ok': False, 'error': 'exam not found'}); return
        self._send(200, {'ok': True, **out})

    def api_exam_submit(self, eid):
        try:
            exam = history_db.submit_exam(eid)
        except Exception as e:
            print('[db] exam submit failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not exam:
            self._send(404, {'ok': False, 'error': 'exam not found'}); return
        self._send(200, {'ok': True, 'exam': exam, 'submitted': True})

    # ── Study plan, LMS deadline radar, calendar feed ──────────────────────
    def _plan_feed_payload(self, create=True):
        token = history_db.get_calendar_token(create=create)
        path = ('/calendar.ics?token=' + str(token or '')) if token else ''
        return {'path': path, 'url': path, 'token': token, 'available': bool(token)}

    def api_plan_get(self):
        try:
            items = history_db.list_plan_items(limit=500)
            feeds = history_db.list_lms_feeds()
            events = history_db.list_lms_events(limit=120)
            feed = self._plan_feed_payload(create=False)
        except Exception as e:
            print('[db] plan load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        deadlines = []
        busy_blocks = []
        try:
            import lms_sync as _lms_sync
            deadlines = _lms_sync.upcoming_deadlines(days=14, limit=5)
            with history_db._connect() as _plan_conn:
                busy_blocks = _lms_sync.list_busy_blocks(_plan_conn, days=30)
        except Exception as e:
            print('[plan] extras unavailable: %r' % (e,), flush=True)
        deadlines = list(deadlines or []) + goal_space_deadlines(limit=8)
        deadlines.sort(key=lambda d: (str(d.get('due_at') or ''), str(d.get('title') or '')))
        self._send(200, {'ok': True, 'items': items, 'lms_feeds': feeds, 'lms_events': events,
                         'feed': feed, 'deadlines': deadlines, 'busy_blocks': busy_blocks})

    def api_plan_add(self, data):
        if not isinstance(data, dict): raise ValueError('plan payload must be an object')
        try:
            item = history_db.add_plan_item(data.get('title'), topic=data.get('topic', ''), kind=data.get('kind', 'session'),
                                            starts_at=data.get('starts_at'), duration_min=data.get('duration_min', 30),
                                            due_date=data.get('due_date'), notes=data.get('notes', ''), source='manual')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] plan add failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'item': item})

    def api_plan_generate(self, data):
        data = data if isinstance(data, dict) else {}
        try:
            minutes = int(data.get('minutes_per_day', 30)); days = int(data.get('days', 7))
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'minutes_per_day and days must be integers'}); return
        start_val = data.get('start_date')
        start_date = None
        if start_val:
            try:
                start_date = datetime.strptime(str(start_val)[:10], '%Y-%m-%d').date()
            except ValueError:
                self._send(400, {'ok': False, 'error': 'start_date must be YYYY-MM-DD'}); return
        try:
            plan, items = generate_study_plan_bundle(minutes_per_day=minutes, days=days, start_date=start_date)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] plan generate failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'plan': plan, 'items': items, 'feed': self._plan_feed_payload()})

    # ── Gentle habits: Today's Three, focus sprint, rhythm schedule, weekly review ──
    def api_today_task(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'task payload must be an object'}); return
        try:
            out = history_db.set_daily_task_done(data.get('task_key') or data.get('task_id'),
                                                 data.get('done', True), day=data.get('day'))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[habits] today task failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **out})

    def api_today_repick(self, data):
        data = data if isinstance(data, dict) else {}
        try:
            out = history_db.bump_daily_repick(day=data.get('day'))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[habits] today repick failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **out})

    def api_focus_start(self, data):
        data = data if isinstance(data, dict) else {}
        try:
            session = history_db.start_focus_session(data.get('duration_min', 25), data.get('plan_item_id'))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[focus] start failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'session': session})

    def api_focus_end(self, data):
        data = data if isinstance(data, dict) else {}
        try:
            debrief = history_db.end_focus_session(data.get('session_id'), note=data.get('note', ''),
                                                   mark_plan_done=data.get('mark_plan_done', False))
        except Exception as e:
            print('[focus] end failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if debrief is None:
            self._send(404, {'ok': False, 'error': 'focus session not found'}); return
        self._send(200, {'ok': True, 'debrief': debrief})

    def api_focus_current(self):
        try:
            session = history_db.active_focus_session()
        except Exception as e:
            print('[focus] current failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'session': session})

    def api_schedule_get(self):
        try:
            rhythm = history_db.study_rhythm()
        except Exception as e:
            print('[schedule] rhythm failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'rhythm': rhythm, 'settings': rhythm.get('settings') or {}})

    def api_schedule_apply(self, data):
        data = data if isinstance(data, dict) else {}
        try:
            explicit = {k: data[k] for k in ('digest_hour', 'digest_minute', 'plan_start_hour') if k in data and data[k] is not None}
            if explicit:
                sched = history_db.update_schedule_settings(explicit)
            else:
                rhythm = history_db.study_rhythm()
                sched = history_db.update_schedule_settings({
                    'digest_hour': rhythm.get('suggested_digest_hour'),
                    'digest_minute': rhythm.get('suggested_digest_minute'),
                    'plan_start_hour': rhythm.get('suggested_plan_start_hour'),
                })
            rhythm = history_db.study_rhythm()
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[schedule] apply failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'settings': sched, 'rhythm': rhythm})

    def api_weekly_review_get(self):
        q = parse_qs(urlparse(self.path).query)
        gid_raw = (q.get('goal_space_id') or [None])[0]
        gid = None
        if gid_raw not in (None, ''):
            try:
                gid = int(gid_raw)
            except (TypeError, ValueError):
                self._send(400, {'ok': False, 'error': 'goal_space_id must be an integer'}); return
            if gid <= 0:
                self._send(400, {'ok': False, 'error': 'goal_space_id must be positive'}); return
        try:
            review = history_db.get_weekly_review(gid)
            missed = history_db.weekly_missed_items()
            goals = history_db.list_goal_spaces()
            week_start = history_db._week_start_local().isoformat()
        except Exception as e:
            print('[weekly] load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        followthrough = None
        try:
            import growth_db as _growth_db
            followthrough = _growth_db.weekly_followthrough(goal_space_id=gid)
        except Exception as e:
            print('[weekly] follow-through unavailable: %r' % (e,), flush=True)
        self._send(200, {'ok': True, 'week_start': week_start, 'review': review,
                         'missed_items': missed, 'goal_spaces': goals,
                         'followthrough': followthrough})

    def api_weekly_review_save(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'weekly review payload must be an object'}); return
        gid = data.get('goal_space_id')
        if gid in ('', 0):
            gid = None
        try:
            confidence = data.get('confidence', 3)
            if isinstance(confidence, bool):
                raise ValueError('confidence must be an integer from 1 to 5')
            confidence = int(confidence)
            if confidence < 1 or confidence > 5:
                raise ValueError('confidence must be an integer from 1 to 5')
        except (TypeError, ValueError) as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        refresh = data.get('refresh_plan', True)
        if not isinstance(refresh, bool):
            refresh = True
        try:
            minutes = int(data.get('minutes_per_day', 30))
            if minutes < 5 or minutes > 600:
                raise ValueError('minutes_per_day must be between 5 and 600')
        except (TypeError, ValueError) as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        try:
            missed = history_db.weekly_missed_items()
            plan = None; items = None; plan_summary = None
            if refresh:
                today_local = history_db._today_iso()
                next_monday = today_local - timedelta(days=today_local.weekday()) + timedelta(days=7)
                plan, items = generate_study_plan_bundle(minutes_per_day=minutes, days=7, start_date=next_monday)
                plan_items = [it for it in (items or []) if it.get('source') == 'plan']
                plan_summary = {
                    'days': plan.get('days_count'), 'minutes_per_day': plan.get('minutes_per_day'),
                    'total_minutes': plan.get('total_minutes'), 'topics': plan.get('topics') or [],
                    'item_count': len(plan_items), 'start_date': next_monday.isoformat(),
                }
            review = history_db.save_weekly_review(goal_space_id=gid, confidence=confidence,
                                                   reflection=data.get('reflection', ''),
                                                   missed_items=missed, plan_summary=plan_summary)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[weekly] save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        followthrough = None
        try:
            import growth_db as _growth_db
            followthrough = _growth_db.weekly_followthrough(goal_space_id=gid)
        except Exception as e:
            print('[weekly] follow-through unavailable: %r' % (e,), flush=True)
        self._send(200, {'ok': True, 'week_start': review.get('week_start'), 'review': review,
                         'missed_items': missed, 'plan': plan,
                         'items': [it for it in (items or []) if it.get('source') == 'plan'] if refresh else [],
                         'followthrough': followthrough})

    def api_plan_update(self, pid, data):
        try:
            pid_i = int(pid)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'invalid plan item id'}); return
        try:
            item = history_db.update_plan_item(pid_i, data if isinstance(data, dict) else {})
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] plan update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if item is None:
            self._send(404, {'ok': False, 'error': 'plan item not found'}); return
        self._send(200, {'ok': True, 'item': item})

    def api_plan_delete(self, pid):
        try:
            pid_i = int(pid)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'invalid plan item id'}); return
        try:
            deleted = history_db.delete_plan_item(pid_i)
        except Exception as e:
            print('[db] plan delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'plan item not found'}); return
        self._send(200, {'ok': True, 'id': pid_i, 'deleted': True})

    def api_plan_feed(self):
        try:
            feed = self._plan_feed_payload()
        except Exception as e:
            print('[db] calendar token failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **feed})

    def api_lms_feeds_list(self):
        try:
            feeds = history_db.list_lms_feeds()
            events = history_db.list_lms_events(limit=200)
        except Exception as e:
            print('[db] lms feeds load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'feeds': feeds, 'events': events})

    def api_lms_feed_add(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'feed payload must be an object'}); return
        try:
            url = str(data.get('url') or '').strip()
            try:
                feed_fetch.validate_feed_url(url)
            except Exception as fe:
                raise ValueError(str(fe)[:220] or 'feed URL must be a public http(s) URL')
            feed = history_db.add_lms_feed(data.get('name'), url)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:240]}); return
        except Exception as e:
            print('[db] lms feed add failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'feed': feed})
        try:
            from eta.workflows.ops_and_ingest import submit_ops_task_job

            submit_ops_task_job(
                task="lms_refresh",
                params={"feed_id": int(feed.get("id"))},
                schema_name=tenant.current_schema(),
                user_id=(self._current_user() or {}).get("sub"),
            )
        except Exception as _lms_err:
            print('[lms] initial refresh job skipped: %r' % (_lms_err,), flush=True)

    def api_lms_feed_refresh(self, fid):
        try:
            feed_id = int(fid)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'invalid feed id'}); return
        try:
            raw = history_db.get_lms_feed_raw(feed_id)
        except Exception as e:
            print('[db] lms feed load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not raw:
            self._send(404, {'ok': False, 'error': 'feed not found'}); return
        try:
            import lms_sync
            with history_db._connect() as conn:
                result = lms_sync.sync_feed(conn, feed_id)
            if result is None:
                self._send(404, {'ok': False, 'error': 'feed not found'}); return
            body = dict(result)
            body['fetched_events'] = len(body.get('events') or [])
            if body.get('added') or body.get('moved') or body.get('removed'):
                try:
                    emit_event('deadline_changed', {'feed_id': feed_id,
                                                    'added': len(body.get('added') or []),
                                                    'moved': len(body.get('moved') or []),
                                                    'removed': len(body.get('removed') or [])})
                except Exception:
                    pass
            self._send(200, body)
        except Exception as e:
            print('[db] lms feed refresh failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]})

    def api_lms_feed_delete(self, fid):
        try:
            feed_id = int(fid)
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'invalid feed id'}); return
        try:
            deleted = history_db.delete_lms_feed(feed_id)
        except Exception as e:
            print('[db] lms feed delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'feed not found'}); return
        self._send(200, {'ok': True, 'id': feed_id, 'deleted': True})

    def api_calendar_ics(self):
        q = parse_qs(urlparse(self.path).query)
        token = (q.get('token') or [''])[0].strip()
        try:
            ok = history_db.verify_calendar_token(token)
        except Exception:
            ok = False
        if not ok:
            self._send(404, {'ok': False, 'error': 'calendar not found'}); return
        try:
            events = history_db.calendar_events()
        except Exception as e:
            print('[calendar] events load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        ics = study_kit.build_ics(events, calendar_name='Zivo study plan', now=datetime.now(timezone.utc),
                                  tz=history_db._learner_local_tz())
        etag = '"' + hashlib.sha256(ics.encode('utf-8')).hexdigest()[:32] + '"'
        inm = str(self.headers.get('If-None-Match') or '').strip()
        if inm and (inm == etag or inm == etag.strip('"')):
            self.send_response(304)
            self.send_header('ETag', etag); self.send_header('Cache-Control', 'no-cache')
            self.send_header('Content-Length', '0'); self.end_headers(); return
        raw = ics.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/calendar; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('ETag', etag)
        self.send_header('Content-Disposition', 'inline; filename="zivo-study-plan.ics"')
        self.end_headers(); self.wfile.write(raw)

    # ── Today digest and progress reports ──────────────────────────────────
    def api_digest(self):
        q = parse_qs(urlparse(self.path).query)
        day = (q.get('date') or [None])[0]
        try:
            data = history_db.digest(day)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] digest failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, **data})

    def api_report(self):
        q = parse_qs(urlparse(self.path).query)
        fmt = ((q.get('format') or ['json'])[0] or 'json').strip().lower()
        if fmt not in ('json', 'csv', 'html'):
            self._send(400, {'ok': False, 'error': 'format must be json, csv or html'}); return
        raw_days = (q.get('days') or [None])[0]
        try:
            days = int(raw_days) if raw_days not in (None, '') else None
        except (TypeError, ValueError):
            self._send(400, {'ok': False, 'error': 'days must be an integer'}); return
        try:
            report = history_db.progress_report(days, date_from=(q.get('from') or [None])[0], date_to=(q.get('to') or [None])[0])
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] progress report failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        rng = report.get('range') or {}
        stamp = '%s-%s' % (rng.get('from') or 'report', rng.get('to') or '')
        try:
            if fmt == 'csv':
                self._send_download(200, progress_report.report_csv(report), 'text/csv; charset=utf-8', 'zivo-progress-%s.csv' % stamp)
            elif fmt == 'html':
                self._send(200, progress_report.report_html(report), 'text/html; charset=utf-8')
            else:
                self._send(200, {'ok': True, **report})
        except Exception as e:
            print('[report] render failed: %r' % (e,), flush=True)
            self._send(500, {'ok': False, 'error': 'Could not render report: ' + str(e)[:200]})

    # ── Backup, privacy hub, retention ─────────────────────────────────────
    def _runtime_counts(self):
        with ATTACH_LOCK:
            _ak = _tenant_keys(attachments)
            uploads_count = len(_ak)
            uploads_bytes = sum(len(str((attachments.get(k) or {}).get('text') or '').encode('utf-8')) for k in _ak)
        with SESS_LOCK:
            live_sessions = len(_tenant_keys(sessions))
        try:
            _active = job_service.list_jobs(tenant.current_schema(), kind='diagram', status='pending', limit=200)
            _active += job_service.list_jobs(tenant.current_schema(), kind='diagram', status='running', limit=200)
            d_jobs = len(_active)
        except Exception:
            d_jobs = 0
        with PROGRESS_LOCK:
            p_jobs = len(_tenant_keys(progress_jobs))
        try:
            with LISTEN_LOCK:
                l_jobs = len(_tenant_keys(listen_streams))
        except Exception:
            l_jobs = 0
        return {'uploads': {'count': uploads_count, 'bytes': uploads_bytes},
                'live': {'sessions': live_sessions, 'diagram_jobs': d_jobs, 'progress_jobs': p_jobs, 'listen_streams': l_jobs}}

    def _pi_sessions_summary(self):
        files = 0; total = 0; oldest = None
        try:
            sessions_dir = TUTOR_WORK / 'sessions'
            for fp in history_db._own_pi_session_files(sessions_dir):
                try:
                    st = fp.stat()
                    files += 1; total += st.st_size
                    if oldest is None or st.st_mtime < oldest:
                        oldest = st.st_mtime
                except OSError:
                    continue
        except Exception:
            pass
        return {'count': files, 'bytes': total, 'oldest_at': datetime.fromtimestamp(oldest, timezone.utc).replace(microsecond=0).isoformat() if oldest else None}

    def _after_restore_cleanup(self, keep_pi=False):
        with SESS_LOCK:
            _tenant_clear(sessions)
        with ATTACH_LOCK:
            _tenant_clear(attachments)
        with PROGRESS_LOCK:
            _tenant_clear(progress_jobs)
        try:
            _voice_quiz_clear_tenant()
        except Exception:
            pass
        cancelled_chats = 0
        try:
            with CHAT_CANCEL_LOCK:
                for k in _tenant_keys(active_chat_cancels):
                    ev = active_chat_cancels.pop(k, None)
                    try:
                        if ev is not None and hasattr(ev, 'set'):
                            ev.set()
                    except Exception:
                        pass
                    cancelled_chats += 1
        except Exception:
            pass
        try:
            with LISTEN_LOCK:
                _tenant_clear(listen_streams)
        except Exception:
            pass
        try:
            _clear_tenant_hub()
        except Exception:
            pass
        try:
            _reset_review_due_sig()
        except Exception:
            pass
        try:
            llm_models.invalidate(tenant.current_schema())
        except Exception:
            pass
        try:
            _evict_warm_all_pods(tenant.current_schema(), include_busy=True)
        except Exception:
            pass
        removed_pi = 0
        if not keep_pi:
            try:
                removed_pi = delete_all_pi_sessions()
            except Exception:
                pass
        return {'cleared_sessions': True, 'removed_pi_files': removed_pi, 'cancelled_chats': cancelled_chats}

    def api_data_summary(self):
        db = None; db_ok = False
        try:
            db = history_db.data_summary(); db_ok = bool(db.get('ok'))
        except Exception as e:
            print('[db] data summary failed: %r' % (e,), flush=True)
            db = {'ok': False, 'error': str(e)[:220]}
        retention = None
        try:
            retention = history_db.get_retention()
        except Exception:
            retention = {'history_days': 0, 'updated_at': None}
        backups = []
        try:
            backups = history_db.list_backups()
        except Exception:
            backups = []
        runtime = self._runtime_counts()
        payload = {
            'ok': True, 'database': db, 'database_ok': db_ok,
            'pi_sessions': self._pi_sessions_summary(),
            'uploads': runtime['uploads'], 'live': runtime['live'],
            'work': work_residue_report(),
            'backups': {'dir': str(history_db.backup_dir()), 'count': len(backups),
                        'latest': backups[0] if backups else None},
            'retention': retention,
            'leaves_mac': [
                {'what': 'In-browser speech recognition (TinyASR WebAssembly) and in-browser speech synthesis (NeuTTS Mini 1 WebAssembly)', 'when': 'live and recorded voice is transcribed inside your browser so microphone audio stays on your device; uploaded audio lessons are transcribed locally on the server with TinyASR; spoken replies are synthesized on your device in the browser, so reply text is not sent to any speech API; background audiobook and audio lesson narration is synthesized on the Zivo server'},
                {'what': 'Pi tutor, writing/quiz/hint and diagram model calls', 'when': 'when you ask Zivo, run a writing review, generate study aids or diagrams; the text needed for the task goes to the selected LLM provider'},
                {'what': 'Web research pages', 'when': 'only when Pi chooses the web_research tool for a question'},
                {'what': 'Google sign-in', 'when': 'only when you choose Sign in with Google; Google verifies your identity and returns your email and profile'},
            ],
        }
        self._send(200, payload)

    def api_data_export(self):
        q = parse_qs(urlparse(self.path).query)
        fmt = ((q.get('format') or ['json'])[0] or 'json').strip().lower()
        if fmt not in ('json', 'md', 'markdown'):
            self._send(400, {'ok': False, 'error': 'format must be json or md'}); return
        session_id = (q.get('session_id') or [None])[0] or None
        try:
            export = history_db.export_all(session_id=session_id)
            stamp = datetime.now().strftime('%Y-%m-%d')
            if fmt in ('md', 'markdown'):
                text = history_db.export_markdown(export)
                self._send_download(200, text, 'text/markdown; charset=utf-8', 'zivo-data-%s.md' % stamp)
            else:
                text = json.dumps(export, ensure_ascii=False, indent=2)
                self._send_download(200, text, 'application/json; charset=utf-8', 'zivo-data-%s.json' % stamp)
        except Exception as e:
            print('[db] data export failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]})

    def api_data_backup(self):
        try:
            info = history_db.write_backup()
        except Exception as e:
            print('[backup] failed: %r' % (e,), flush=True)
            self._send(500, {'ok': False, 'error': 'Backup failed: ' + str(e)[:240]}); return
        try:
            emit_event('backup_done', {'backup': info.get('name') or info.get('filename') or '',
                                       'bytes': info.get('bytes'), 'counts': info.get('counts') or {},
                                       'created_at': info.get('created_at')})
        except Exception:
            pass
        self._send(200, {'ok': True, 'backup': info})

    def api_data_backups(self):
        try:
            backups = history_db.list_backups()
        except Exception as e:
            self._send(503, {'ok': False, 'error': str(e)[:200]}); return
        self._send(200, {'ok': True, 'backups': backups, 'dir': str(history_db.backup_dir())})

    def _send_file_download(self, code, path, ctype, filename):
        size = path.stat().st_size
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(size))
        self.send_header('Content-Disposition', 'attachment; filename="%s"' % re.sub(r'[^A-Za-z0-9._-]', '_', filename)[:120])
        self.send_header('Cache-Control', 'no-store')
        _emit_security_headers(self)
        self.end_headers()
        if getattr(self, '_head_only', False):
            return
        with open(path, 'rb') as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def api_data_backup_download(self, name):
        safe = str(name or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]+\.zivo\.tar\.gz', safe):
            self._send(400, {'ok': False, 'error': 'invalid backup name'}); return
        path = (history_db.backup_dir() / safe).resolve()
        try:
            root = history_db.backup_dir().resolve()
            if root not in path.parents:
                self._send(404, {'ok': False, 'error': 'backup not found'}); return
            if not path.is_file():
                try:
                    import object_store
                    if object_store.s3_enabled():
                        root.mkdir(parents=True, exist_ok=True)
                        object_store.download_file(f"backups/{tenant.current_schema()}/{safe}", path)
                except Exception:
                    pass
            if not path.is_file():
                self._send(404, {'ok': False, 'error': 'backup not found'}); return
            self._send_file_download(200, path, 'application/gzip', safe)
        except Exception as e:
            self._send(500, {'ok': False, 'error': str(e)[:200]})

    def api_data_restore_path(self, path_or_name, *, mode='replace', confirm=''):
        if mode not in ('replace', 'merge'):
            self._send(400, {'ok': False, 'error': 'mode must be replace or merge'}); return
        if mode == 'replace' and confirm != 'replace-all':
            self._send(400, {'ok': False, 'error': 'confirm=replace-all is required to replace all data'}); return
        p = Path(path_or_name)
        try:
            result = history_db.restore_backup(str(p), merge=(mode == 'merge'), pre_snapshot=True)
        except (backup_kit.BackupError, ValueError) as e:
            self._send(400, {'ok': False, 'error': str(e)[:240]}); return
        except Exception as e:
            print('[restore] failed: %r' % (e,), flush=True)
            self._send(500, {'ok': False, 'error': 'Restore failed: ' + str(e)[:240]}); return
        cleanup = self._after_restore_cleanup(keep_pi=bool(result.get('restored_pi_sessions')))
        if mode == 'replace':
            cleanup.update(_clear_tenant_caches())
        self._send(200, {'ok': True, **result, 'cleanup': cleanup})

    def api_data_restore_json(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'restore payload must be an object'}); return
        mode = str(data.get('mode') or 'replace').strip().lower()
        confirm = str(data.get('confirm') or '').strip()
        object_key = str(data.get('object_key') or '').strip()
        if object_key:
            if not re.fullmatch(r'restore-tmp/[A-Za-z0-9_]+/[0-9a-f]{32}\.zivo\.tar\.gz', object_key):
                self._send(400, {'ok': False, 'error': 'invalid backup archive reference'}); return
            import object_store
            fd, tmp_path = tempfile.mkstemp(prefix=tenant.temp_prefix('zivo-restore') + '-', suffix='.zivo.tar.gz')
            os.close(fd)
            try:
                try:
                    found = object_store.download_file(object_key, tmp_path)
                except Exception:
                    found = False
                if not found or not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) <= 0:
                    self._send(404, {'ok': False, 'error': 'backup archive not found'}); return
                self.api_data_restore_path(tmp_path, mode=mode, confirm=confirm)
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
                try:
                    object_store.delete(object_key)
                except Exception:
                    pass
            return
        name = str(data.get('name') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]+\.zivo\.tar\.gz', name):
            self._send(400, {'ok': False, 'error': 'name must be a backup filename from the backups list'}); return
        root = history_db.backup_dir().resolve()
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            self._send(404, {'ok': False, 'error': 'backup not found'}); return
        self.api_data_restore_path(path, mode=mode, confirm=confirm)

    def api_data_delete(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'delete payload must be an object'}); return
        action = str(data.get('action') or '').strip().lower()
        if action == 'chats':
            if str(data.get('confirm') or '').strip() != 'DELETE ALL CHATS':
                self._send(400, {'ok': False, 'error': 'confirm must be DELETE ALL CHATS'}); return
            try:
                deleted = history_db.delete_all_sessions()
            except Exception as e:
                print('[db] delete all chats failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            with SESS_LOCK:
                cleared = len(_tenant_keys(sessions)); _tenant_clear(sessions)
            removed_pi = 0
            try:
                removed_pi = delete_all_pi_sessions()
            except Exception:
                pass
            with PROGRESS_LOCK:
                _tenant_clear(progress_jobs)
            try:
                _voice_quiz_clear_tenant()
            except Exception:
                pass
            try:
                _clear_tenant_hub()
            except Exception:
                pass
            deleted.update(_clear_tenant_caches())
            self._send(200, {'ok': True, 'action': 'chats', **deleted, 'cleared_sessions': cleared, 'removed_pi_files': removed_pi, 'profile_kept': True, 'documents_kept': True}); return
        if action == 'everything':
            if str(data.get('confirm') or '').strip() != 'DELETE EVERYTHING':
                self._send(400, {'ok': False, 'error': 'confirm must be DELETE EVERYTHING'}); return
            try:
                deleted = history_db.delete_all_data()
            except Exception as e:
                print('[db] delete everything failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            cleanup = self._after_restore_cleanup()
            cleanup.update(_clear_tenant_caches())
            self._send(200, {'ok': True, 'action': 'everything', **deleted, 'cleanup': cleanup}); return
        if action == 'residue':
            targets = data.get('targets')
            if not isinstance(targets, list) or not targets:
                targets = ['pi', 'uploads', 'diagram', 'progress', 'work']
            targets = [str(t).strip().lower() for t in targets if str(t).strip()]
            removed = {'pi_files': 0, 'uploads': 0, 'diagram_jobs': 0, 'progress_jobs': 0, 'work_files': 0, 'work_dirs': 0}
            if 'pi' in targets:
                try: removed['pi_files'] = delete_all_pi_sessions()
                except Exception: pass
            if 'uploads' in targets:
                with ATTACH_LOCK:
                    removed['uploads'] = _tenant_clear(attachments)
            if 'diagram' in targets:
                try:
                    _sc = tenant.current_schema()
                    _cancelled = 0
                    for _st in ('pending', 'running'):
                        for _job in job_service.list_jobs(_sc, kind='diagram', status=_st, limit=200):
                            if job_service.cancel(_sc, _job['id']):
                                _cancelled += 1
                    removed['diagram_jobs'] = _cancelled
                except Exception:
                    removed['diagram_jobs'] = 0
            if 'progress' in targets:
                with PROGRESS_LOCK:
                    removed['progress_jobs'] = _tenant_clear(progress_jobs)
            if 'work' in targets:
                try:
                    work = purge_work_residue(0)
                    removed['work_files'] = int(work.get('files') or 0); removed['work_dirs'] = int(work.get('dirs') or 0)
                except Exception as e:
                    print('[privacy] work purge failed: %r' % (e,), flush=True)
            self._send(200, {'ok': True, 'action': 'residue', 'targets': targets, 'removed': removed}); return
        self._send(400, {'ok': False, 'error': 'action must be chats, residue or everything'})

    def api_data_retention_patch(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'retention payload must be an object'}); return
        if 'history_days' not in data:
            self._send(400, {'ok': False, 'error': 'history_days is required'}); return
        try:
            retention = history_db.set_retention(data.get('history_days'))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] retention save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'retention': retention})

    def api_data_prune(self):
        try:
            result = history_db.prune_history()
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[db] prune failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        removed_pi = 0
        removed_ids = result.get('removed') or []
        for sid in removed_ids:
            with SESS_LOCK:
                sessions.pop(_tkey(sid), None)
            try:
                removed_pi += delete_pi_session(sid)
            except Exception:
                pass
        self._send(200, {'ok': True, **result, 'removed_pi_files': removed_pi})

    def _send_web_bytes(self, raw, ctype, cache='no-cache', extra_headers=None, frame_options='DENY',
                        status=200, cache_key=None):
        """Send a web asset with cached gzip compression, ETag/304 and cache headers."""
        raw_bytes = bytes(raw) if isinstance(raw, (bytes, bytearray)) else str(raw).encode('utf-8')
        compressible = any(ctype.startswith(prefix) for prefix in (
            'text/', 'application/javascript', 'application/json', 'application/manifest+json', 'image/svg+xml'))
        if cache_key is not None:
            raw_bytes, gz_bytes, etag = _static_cache_entry(cache_key, raw_bytes, compressible)
        else:
            etag = '"' + hashlib.sha256(raw_bytes).hexdigest()[:20] + '"'
            gz_bytes = None
            if compressible and len(raw_bytes) > 512:
                try:
                    comp = gzip.compress(raw_bytes, compresslevel=6)
                    if len(comp) < len(raw_bytes):
                        gz_bytes = comp
                except Exception:
                    gz_bytes = None
        inm = str(self.headers.get('If-None-Match') or '') if getattr(self, 'headers', None) is not None else ''
        if status == 200 and _etag_matches(inm, etag):
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Cache-Control', cache)
            if compressible:
                self.send_header('Vary', 'Accept-Encoding')
            _emit_security_headers(self, frame_options)
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            return
        accept = str(self.headers.get('Accept-Encoding') or '') if getattr(self, 'headers', None) is not None else ''
        use_gzip = bool(gz_bytes is not None and _accepts_gzip(accept))
        body = gz_bytes if use_gzip else raw_bytes
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        if compressible:
            self.send_header('Vary', 'Accept-Encoding')
        if use_gzip:
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('ETag', etag)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        _emit_security_headers(self, frame_options)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not getattr(self, '_head_only', False):
            self.wfile.write(body)

    def _serve_tinyasr_asset(self):
        """Stream a whitelisted on-device TinyASR browser asset (WASM build or model file)."""
        q = parse_qs(urlparse(self.path).query)
        name = (q.get('name') or [''])[0].strip()
        path = local_asr.client_asset_path(name)
        if not path:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        try:
            st = os.stat(path)
        except OSError:
            self._send(404, {'ok': False, 'error': 'not found'}); return
        ctype = 'application/wasm' if name.endswith('.wasm') else 'application/octet-stream'
        etag = '"%d-%d"' % (int(st.st_mtime), int(st.st_size))
        inm = str(self.headers.get('If-None-Match') or '') if getattr(self, 'headers', None) is not None else ''
        if _etag_matches(inm, etag):
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Cache-Control', 'public, max-age=31536000, immutable')
            _emit_security_headers(self)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(int(st.st_size)))
        self.send_header('Cache-Control', 'public, max-age=31536000, immutable')
        self.send_header('ETag', etag)
        _emit_security_headers(self)
        self.end_headers()
        if getattr(self, '_head_only', False):
            return
        try:
            with open(path, 'rb') as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve_binary_file(self, file_path, ctype, *, cache='no-cache'):
        """Stream a binary file with ETag revalidation (engine WASM and GGUF weights)."""
        p = Path(file_path)
        try:
            st = p.stat()
            if not p.is_file():
                raise OSError('not a file')
        except OSError:
            self._send(404, {'ok':False,'error':'not found'}); return
        etag = '"%x-%x"' % (int(st.st_size), int(st.st_mtime_ns))
        inm = str(self.headers.get('If-None-Match') or '') if getattr(self, 'headers', None) is not None else ''
        if _etag_matches(inm, etag):
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Cache-Control', cache)
            _emit_security_headers(self)
            self.end_headers(); return
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(st.st_size))
        self.send_header('ETag', etag)
        self.send_header('Cache-Control', cache)
        _emit_security_headers(self)
        self.end_headers()
        remaining = int(st.st_size)
        try:
            with open(p, 'rb') as fh:
                while remaining > 0:
                    chunk = fh.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve_web_file(self, file_path, ctype, *, cache='no-cache', extra_headers=None, status=200):
        p = Path(file_path)
        if not p.is_file():
            self._send(404, {'ok':False,'error':'not found'}); return
        try:
            st = p.stat()
            cache_key = ('file', str(p), st.st_mtime_ns, st.st_size)
        except OSError:
            cache_key = None
        if cache_key is not None:
            with _STATIC_CACHE_LOCK:
                hit = _STATIC_CACHE.get(cache_key)
            if hit is not None:
                self._send_web_bytes(hit[0], ctype, cache=cache, extra_headers=extra_headers,
                                     status=status, cache_key=cache_key)
                return
        self._send_web_bytes(p.read_bytes(), ctype, cache=cache, extra_headers=extra_headers,
                             status=status, cache_key=cache_key)

    # ── Google OAuth session gate ─────────────────────────────────────────
    def _cookies(self):
        try:
            jar = SimpleCookie()
            jar.load(str(self.headers.get('Cookie') or ''))
            return {k: m.value for k, m in jar.items()}
        except Exception:
            return {}

    def _current_user(self):
        try:
            auth_header = str((self.headers.get('Authorization') if getattr(self, 'headers', None) is not None else '') or '').strip()
        except Exception:
            auth_header = ''
        if auth_header:
            self._auth_via = 'bearer'
            if getattr(self, '_bearer_ctx_resolved', False):
                return getattr(self, '_auth_user', None)
            ctx = None
            try:
                import api_tokens
                ctx = api_tokens.verify_bearer(auth_header)
            except Exception:
                ctx = None
            self._bearer_ctx_resolved = True
            self._auth_ctx = ctx
            self._auth_user = (ctx or {}).get('user')
            return self._auth_user
        self._auth_via = 'cookie'
        user = google_auth.verify_session(self._cookies().get(google_auth.COOKIE_SESSION))
        if user is not None and google_auth.enabled():
            try:
                # Re-check admission on every request so removing an account from
                # the allowlist/domain controls revokes its existing cookies.
                if not google_auth.admit(user):
                    return None
            except Exception:
                return None
            if not _session_epoch_allowed(user):
                return None
        return user

    def _principal_tenant(self, user):
        if getattr(self, '_auth_via', None) == 'bearer':
            ctx = getattr(self, '_auth_ctx', None)
            if ctx and user:
                return ctx.get('schema') or 'public'
        return tenant.schema_for_identity(user) if user else 'public'

    def _bearer_scope_ok(self, path):
        if getattr(self, '_auth_via', None) != 'bearer':
            return True
        ctx = getattr(self, '_auth_ctx', None)
        if not ctx:
            self._send(401, {'ok': False, 'error': 'Invalid or expired API token', 'auth_required': True, 'error_code': 'invalid_token'},
                       extra_headers={'WWW-Authenticate': 'Bearer'})
            return False
        try:
            import api_tokens
            method = getattr(self, 'command', 'GET') or 'GET'
            if api_tokens.scope_allows(method, path, ctx.get('scopes') or []):
                return True
        except Exception:
            pass
        self._send(403, {'ok': False, 'error': 'API token scope does not allow this route',
                         'error_code': 'insufficient_scope'},
                   extra_headers={'WWW-Authenticate': 'Bearer error="insufficient_scope"'})
        return False

    def _auth_unconfigured_external(self):
        """True when the server is publicly bound but OAuth is not configured (fail closed)."""
        if google_auth.enabled():
            return False
        if str(os.environ.get('ZIVO_ALLOW_NO_AUTH') or '').strip().lower() in ('1', 'true', 'yes', 'on'):
            return False
        bind = str(os.environ.get('ZIVO_HOST') or '127.0.0.1').strip().lower()
        return bind not in ('', '127.0.0.1', 'localhost', '::1', '[::1]')

    def _is_https_request(self):
        proto = str(self.headers.get('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
        if proto == 'https':
            return True
        return str(os.environ.get('ZIVO_PUBLIC_URL') or '').startswith('https://')

    def _cookie_header(self, name, value, *, max_age, path='/', secure=None, same_site='Lax'):
        if secure is None:
            secure = self._is_https_request()
        parts = ['%s=%s' % (name, value), 'Path=%s' % path, 'Max-Age=%d' % int(max_age),
                 'HttpOnly', 'SameSite=%s' % same_site]
        if secure:
            parts.append('Secure')
        return '; '.join(parts)

    def _redirect_cookie(self, location, cookies, code=302):
        self.send_response(code)
        for cookie in cookies:
            if cookie:
                self.send_header('Set-Cookie', cookie)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        _emit_security_headers(self)
        self.end_headers()

    def _auth_exempt(self, path):
        if path in ('/login', '/login/', '/login.html', '/auth/google', '/auth/guest',
                    '/api/auth/google/callback', '/api/auth/logout', '/api/auth/me',
                    '/api/health', '/api/ready', '/api/live', '/.well-known/jwks.json',
                    '/calendar.ics'):
            return True
        if path == '/site' or path.startswith('/site/') or path in PUBLIC_ROOT_FILES or path in PUBLIC_APP_ASSETS:
            return True
        if path in WEB_PUBLIC_ASSET_PATHS:
            return True
        if path in ('/mcq', '/mcq/', '/mcq/current-affairs', '/mcq/current-affairs/',
                    '/mcq/previous-year', '/mcq/previous-year/', '/prep', '/prep/') or path.startswith('/mcq/assets/'):
            return True
        if path in ('/notes', '/notes/') or path.startswith('/notes/assets/'):
            return True
        if path in ('/audiobooks', '/audiobooks/') or path.startswith('/audiobooks/assets/'):
            return True
        if path in ('/tools', '/tools/') or path.startswith('/tools/assets/'):
            return True
        _tool_slug = path.strip('/')
        if _tool_slug in tool_surfaces.PRODUCTS and path in ('/' + _tool_slug, '/' + _tool_slug + '/'):
            return True
        if path.startswith('/features/') or path.startswith('/site/') or path.startswith('/locales/') \
                or path.startswith('/icons/') or path.startswith('/fonts/') or path.startswith('/studio/') \
                or path.startswith('/vendor/katex/') or path.startswith('/vendor/neutts/'):
            return True
        if path == '/api/tinyasr/asset':
            return True
        if not google_auth.enabled() and not self._auth_unconfigured_external():
            return True
        return False

    def _client_ip_addr(self):
        peer = ''
        try:
            addr = getattr(self, 'client_address', None)
            if isinstance(addr, (tuple, list)) and addr:
                peer = str(addr[0] or '').strip()
            elif addr:
                peer = str(addr).strip()
        except Exception:
            peer = ''
        headers = getattr(self, 'headers', None)
        if headers is not None:
            try:
                fwd = str(headers.get('X-Forwarded-For') or '').strip()
            except Exception:
                fwd = ''
            if fwd and peer in ('', '127.0.0.1', '::1', 'localhost'):
                peer = fwd.split(',', 1)[0].strip()
        return peer or 'unknown'

    def _request_guest(self):
        """Resolve a signed guest preview cookie into an isolated guest context."""
        if getattr(self, '_guest_checked', False):
            return getattr(self, '_guest_ctx', None)
        self._guest_checked = True
        self._guest_ctx = None
        try:
            if (not google_auth.enabled()) or self._auth_unconfigured_external() or not _guest_access_enabled():
                return None
            info = google_auth.verify_guest_token(self._cookies().get(google_auth.COOKIE_GUEST))
            if not info:
                return None
            schema = tenant.schema_for_guest(info.get('gid'))
            if not schema:
                return None
            now = int(time.time())
            trial_sec = _guest_trial_seconds()
            issued = int(info.get('iat') or now)
            trial_ends = issued + trial_sec
            ctx = {
                'guest': True, 'guest_id': str(info.get('gid') or ''), 'gid': str(info.get('gid') or ''),
                'schema': schema, 'issued_at': issued, 'expires_at': int(info.get('exp') or 0),
                'trial_seconds': trial_sec, 'trial_ends_at': trial_ends,
                'trial_active': now < trial_ends, 'blocked': False,
            }
            self._guest_ctx = ctx
            return ctx
        except Exception:
            return None

    def _create_guest_context(self):
        now = int(time.time())
        trial_sec = _guest_trial_seconds()
        ttl = _guest_cookie_ttl_seconds()
        gid = secrets.token_urlsafe(24)
        schema = tenant.schema_for_guest(gid)
        blocked = False
        ip = self._client_ip_addr()
        try:
            start_limit = _guest_starts_per_day()
            if start_limit > 0:
                rl = history_db.consume_rate_limit('guest_start', ip, start_limit, 24 * 3600)
                if not rl.get('ok'):
                    blocked = True
            # Record the preview even when a rate-limited cookie is already expired:
            # read-only GETs may lazily create its schema, and the row lets pruning
            # remove that schema later.
            history_db.register_guest_session(gid, schema, now if not blocked else now - trial_sec - 1, now + ttl, ip)
        except Exception as e:
            print('[guest] start tracking failed: %r' % (e,), flush=True)
        issued = now if not blocked else now - trial_sec - 1
        token = google_auth.make_guest_token(gid, issued_at=issued, ttl=ttl)
        ctx = {
            'guest': True, 'guest_id': gid, 'gid': gid, 'schema': schema,
            'issued_at': issued, 'expires_at': now + ttl,
            'trial_seconds': trial_sec, 'trial_ends_at': now + trial_sec,
            'trial_active': not blocked, 'blocked': blocked,
        }
        self._guest_ctx = ctx
        self._guest_checked = True
        cookie = self._cookie_header(google_auth.COOKIE_GUEST, token, max_age=ttl)
        return ctx, cookie

    def _guest_public(self, ctx=None):
        ctx = ctx if isinstance(ctx, dict) else self._request_guest()
        if not ctx or not ctx.get('guest'):
            return None
        now = int(time.time())
        trial_ends = int(ctx.get('trial_ends_at') or 0)
        remaining = max(0, trial_ends - now)
        trial_sec = int(ctx.get('trial_seconds') or 0)
        schema = str(ctx.get('schema') or '')
        used = 0
        try:
            limit = int(history_db.guest_usage_limit('chat_turns'))
        except Exception:
            limit = 6
        try:
            usage = history_db.get_usage(schema, guest=True) if schema else {}
            metric = ((usage or {}).get('metrics') or {}).get('chat_turns') or {}
            used = int(metric.get('used') or 0)
            if metric.get('limit') is not None:
                limit = int(metric.get('limit') or 0)
        except Exception:
            pass
        turns_left = max(0, limit - used) if limit > 0 else None
        reason = ''
        if ctx.get('blocked'):
            reason = 'blocked'
        elif now >= trial_ends:
            reason = 'time'
        elif turns_left is not None and turns_left <= 0:
            reason = 'messages'

        def _iso(ts):
            try:
                return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat().replace('+00:00', 'Z')
            except Exception:
                return None
        return {
            'active': not reason,
            'reason': reason,
            'started_at': _iso(ctx.get('issued_at') or 0),
            'trial_ends_at': _iso(trial_ends),
            'remaining_seconds': remaining,
            'trial_minutes': int(round(trial_sec / 60.0)) if trial_sec else 0,
            'chat_turns': {'used': used, 'limit': limit, 'remaining': turns_left},
        }

    def _guest_error_payload(self):
        guest = self._guest_public(self._request_guest())
        return {'guest': guest} if guest else {}

    def _guest_path_allowed(self, path):
        if path in ('/', '/index.html', '/share'):
            return True
        if not path.startswith('/api/'):
            return False
        blocked_exact = ('/api/account/sign-out-all', '/api/upload', '/api/documents/from_url',
                         '/api/llm/select', '/api/calendar/busy')
        blocked_prefixes = ('/api/data', '/api/tokens', '/api/hooks', '/api/hook_deliveries',
                            '/api/lms', '/api/ingest', '/api/audiobooks')
        if path in blocked_exact:
            return False
        for prefix in blocked_prefixes:
            if path == prefix or path.startswith(prefix + '/'):
                return False
        return True

    def _guest_required_body(self, message):
        body = {
            'ok': False,
            'error': message,
            'auth_required': True,
            'guest_limit': True,
            'error_code': 'guest_limit',
        }
        body.update(self._guest_error_payload())
        return body

    def _activate_principal(self, user):
        if user is not None:
            tenant.activate(self._principal_tenant(user), user)
            return
        guest = self._request_guest()
        if guest:
            tenant.activate(guest.get('schema') or 'public', guest)
            return
        tenant.activate('public', None)

    def _require_auth(self, path):
        if self._auth_exempt(path):
            if self._auth_unconfigured_external() and path in ('/api/health', '/api/ready'):
                self._send(503, {'ok': False, 'error': 'Sign-in is not configured on this server', 'auth_required': True})
                return False
            return True
        if self._auth_unconfigured_external():
            if path.startswith('/api/'):
                self._send(503, {'ok': False, 'error': 'Sign-in is not configured on this server', 'auth_required': True})
            else:
                self._redirect('/login?error=config', 302)
            return False
        if self._current_user() is not None:
            return True
        _had_auth_header = False
        try:
            _had_auth_header = bool(str((self.headers.get('Authorization') if getattr(self, 'headers', None) is not None else '') or '').strip())
        except Exception:
            _had_auth_header = False
        if _had_auth_header:
            if path.startswith('/api/'):
                self._send(401, {'ok': False, 'error': 'Invalid or expired API token',
                                 'auth_required': True, 'error_code': 'invalid_token'},
                           extra_headers={'WWW-Authenticate': 'Bearer'})
            else:
                nxt = google_auth.safe_next_path(self.path)
                target = '/login'
                if nxt and nxt != '/':
                    target += '?next=' + quote(nxt, safe='/')
                self._redirect(target, 302)
            return False
        guest = self._request_guest()
        if guest:
            if path in ('/', '/index.html', '/share'):
                return True
            if path.startswith('/api/'):
                if not self._guest_path_allowed(path):
                    self._send(401, self._guest_required_body('Sign in with Google to use this feature in your own workspace.'))
                    return False
                # Expired guest previews remain readable in their temporary workspace;
                # every state-changing request is rejected by the quota gate / guest cap.
                return True
        if path.startswith('/api/'):
            self._send(401, {'ok': False, 'error': 'Sign in with Google required', 'auth_required': True})
        else:
            nxt = google_auth.safe_next_path(self.path)
            target = '/login'
            if nxt and nxt != '/':
                target += '?next=' + quote(nxt, safe='/')
            self._redirect(target, 302)
        return False

    def _quota_ok(self, kind, amount=1):
        return _quota_ok_for(self, kind, amount)

    def _quota_gate(self, kind, amount=1):
        return _quota_gate_for(self, kind, amount)

    def _serve_login_page(self):
        if google_auth.enabled() and self._current_user() is not None:
            q = parse_qs(urlparse(self.path).query)
            nxt = google_auth.safe_next_path((q.get('next') or [''])[0])
            self._redirect(nxt or '/', 302); return
        p = ROOT / 'web' / 'login.html'
        if not p.is_file():
            self._send(404, {'ok': False, 'error': 'login page missing'}); return
        self._send_web_bytes(p.read_bytes(), 'text/html; charset=utf-8', cache='no-store')

    def api_guest_start(self):
        if self._auth_unconfigured_external():
            self._redirect('/login?error=config', 302); return
        q = parse_qs(urlparse(self.path).query)
        next_path = google_auth.safe_next_path((q.get('next') or [''])[0]) or '/'
        if not google_auth.enabled():
            self._redirect(next_path, 302); return
        if self._current_user() is not None:
            self._redirect(next_path, 302); return
        if self._request_guest() is not None:
            self._redirect(next_path, 302); return
        if not _guest_access_enabled():
            target = '/login'
            if next_path != '/':
                target += '?next=' + quote(next_path, safe='/')
            self._redirect(target, 302); return
        ctx, cookie = self._create_guest_context()
        self._redirect_cookie(next_path, [cookie], 302)

    def api_google_auth_start(self):
        if not google_auth.enabled():
            self._redirect('/login?error=config', 302); return
        q = parse_qs(urlparse(self.path).query)
        next_path = google_auth.safe_next_path((q.get('next') or [''])[0])
        state = google_auth.new_state()
        cookies = [self._cookie_header(google_auth.COOKIE_STATE, state, max_age=600)]
        if next_path:
            cookies.append(self._cookie_header(google_auth.COOKIE_NEXT, next_path, max_age=600))
        else:
            cookies.append(self._cookie_header(google_auth.COOKIE_NEXT, '', max_age=0))
        self._redirect_cookie(google_auth.build_auth_url(state), cookies, 302)

    def api_google_auth_callback(self):
        q = parse_qs(urlparse(self.path).query)
        err = str((q.get('error') or [''])[0]).strip()
        code = str((q.get('code') or [''])[0]).strip()
        state = str((q.get('state') or [''])[0]).strip()
        cookies_in = self._cookies()
        cookie_state = cookies_in.get(google_auth.COOKIE_STATE)
        next_path = google_auth.safe_next_path(cookies_in.get(google_auth.COOKIE_NEXT))
        clear_state = self._cookie_header(google_auth.COOKIE_STATE, '', max_age=0)
        clear_next = self._cookie_header(google_auth.COOKIE_NEXT, '', max_age=0)
        clears = [clear_state, clear_next]

        def err_url(code_name):
            url = '/login?error=' + code_name
            if next_path:
                url += '&next=' + quote(next_path, safe='/')
            return url

        if err:
            print('[auth] google error=%s' % err[:80], flush=True)
            self._redirect_cookie(err_url('cancelled' if err == 'access_denied' else 'oauth_failed'), clears, 302); return
        if not google_auth.enabled():
            self._redirect('/login?error=config', 302); return
        if not google_auth.state_matches(cookie_state, state):
            print('[auth] google state mismatch', flush=True)
            self._redirect_cookie(err_url('state'), clears, 302); return
        if not code:
            self._redirect_cookie(err_url('oauth_failed'), clears, 302); return
        try:
            tokens = google_auth.exchange_code(code)
            identity = google_auth.fetch_userinfo(tokens.get('access_token') or '')
            if not google_auth.admit(identity):
                print('[auth] google denied email=%s' % identity.get('email', ''), flush=True)
                self._redirect_cookie(err_url('not_allowed'), clears, 302); return
            schema = tenant.schema_for_identity(identity)
            try:
                history_db.upsert_auth_user(identity, schema)
                history_db.ensure_user_schema(schema)
            except ValueError as e:
                print('[auth] google workspace limit: %r' % (e,), flush=True)
                self._redirect_cookie(err_url('full'), clears, 302); return
            session = google_auth.make_session(identity, epoch=_auth_session_epoch(identity.get('sub')))
        except Exception as e:
            print('[auth] google sign-in failed: %r' % (e,), flush=True)
            self._redirect_cookie(err_url('oauth_failed'), clears, 302); return
        print('[auth] google login ok email=%s' % identity.get('email', ''), flush=True)
        session_cookie = self._cookie_header(google_auth.COOKIE_SESSION, session, max_age=30 * 24 * 3600)
        clear_guest = self._cookie_header(google_auth.COOKIE_GUEST, '', max_age=0)
        self._redirect_cookie(next_path or '/', [clear_state, clear_next, clear_guest, session_cookie], 302)

    def api_google_logout(self):
        print('[auth] logout', flush=True)
        try:
            google_auth.revoke_session(self._cookies().get(google_auth.COOKIE_SESSION))
        except Exception:
            pass
        clear = self._cookie_header(google_auth.COOKIE_SESSION, '', max_age=0)
        clear_guest = self._cookie_header(google_auth.COOKIE_GUEST, '', max_age=0)
        self._redirect_cookie('/login', [clear, clear_guest], 302)

    def api_google_me(self):
        user = self._current_user()
        workspace = tenant.schema_for_identity(user) if user else None
        guest_ctx = self._request_guest() if user is None else None
        guest = self._guest_public(guest_ctx) if guest_ctx else None
        self._send(200, {'ok': True, 'authenticated': user is not None, 'user': user,
                         'workspace': workspace,
                         'auth_enabled': google_auth.enabled(), 'provider': 'google' if google_auth.enabled() else None,
                         'guest_access': bool(google_auth.enabled() and _guest_access_enabled() and not self._auth_unconfigured_external()),
                         'guest': guest})

    def api_account_usage(self):
        user = self._current_user()
        schema = tenant.current_schema()
        guest_ctx = self._request_guest() if user is None else None
        guest = self._guest_public(guest_ctx) if guest_ctx else None
        try:
            usage = history_db.get_usage(schema, guest=bool(guest_ctx))
        except Exception as e:
            print('[account] usage load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Usage information is unavailable right now: ' + str(e)[:180]}); return
        self._send(200, {
            'ok': True,
            'auth_enabled': google_auth.enabled(),
            'authenticated': user is not None,
            'user': user,
            'workspace': schema if user is not None else ('guest' if guest_ctx else schema),
            'workspace_is_default': schema == 'public' if user is not None else False,
            'guest': guest,
            'day': usage.get('day'),
            'metrics': usage.get('metrics') or {},
        })

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        tenant.activate('public', None)
        try:
            _prune_listen_streams()
        except Exception:
            pass
        # Public pages and static assets work with any Host (canonical URLs are rendered from
        # validated bases); API reads, auth routes and the calendar feed reject bad Host headers.
        if (path.startswith('/api/') or path.startswith('/auth/') or path in ('/calendar.ics', '/login')) and not self._guard_request(state_changing=False):
            return
        if feature_routes.dispatch_pre_auth_get(self, path):
            return
        if path == '/sw.js' and self._wants_sw_retire():
            self._serve_sw_retire(); return
        if path == '/calendar.ics':
            _cal_q = parse_qs(urlparse(self.path).query)
            _cal_token = (_cal_q.get('token') or [''])[0].strip()
            _cal_schema = history_db.resolve_calendar_schema(_cal_token) if _cal_token else None
            tenant.activate(_cal_schema or 'public', None)
            self.api_calendar_ics(); return
        if path == '/login.html':
            _login_q = urlparse(self.path).query.replace('\r', '').replace('\n', '')
            self._redirect('/login' + (('?' + _login_q) if _login_q else ''), 302); return
        if path in ('/login', '/login/'):
            self._serve_login_page(); return
        if path == '/auth/google':
            self.api_google_auth_start(); return
        if path == '/auth/guest':
            self.api_guest_start(); return
        if path == '/api/auth/google/callback':
            self.api_google_auth_callback(); return
        if path == '/api/auth/logout':
            self.api_google_logout(); return
        if path == '/api/auth/me':
            self.api_google_me(); return
        # Zivo MCQ is its own product sub-entity at /mcq/. It has a public
        # landing for signed-out visitors and a standalone practice desk for
        # signed-in learners and guests. Old embedded links redirect here.
        if path in ('/prep', '/prep/'):
            self._redirect('/mcq/', 302); return
        if path == '/mcq':
            self._redirect('/mcq/', 302); return
        if path == '/mcq/current-affairs':
            self._redirect('/mcq/current-affairs/', 302); return
        if path == '/mcq/current-affairs/':
            self._serve_mcq_surface(current_affairs=True); return
        if path == '/mcq/previous-year':
            self._redirect('/mcq/previous-year/', 302); return
        if path == '/mcq/previous-year/':
            self._serve_mcq_surface(previous_year=True); return
        if path == '/mcq/':
            self._serve_mcq_surface(); return
        if path.startswith('/mcq/assets/'):
            self._serve_mcq_asset(path); return
        # Zivo Notes is its own product surface at /notes/. It has a public
        # landing for signed-out visitors and a standalone notes studio for
        # signed-in learners and guests. The workspace page stays available
        # through /?page=notes and shares the same notes.js studio.
        if path == '/notes':
            self._redirect('/notes/', 302); return
        if path == '/notes/':
            self._serve_notes_surface(); return
        if path.startswith('/notes/assets/'):
            self._serve_notes_asset(path); return
        # Zivo Audiobooks is its own product surface at /audiobooks/. It has a
        # public landing for signed-out visitors and a standalone audiobook
        # studio for signed-in learners. The workspace page stays available
        # through /?page=audiobooks and shares the same audiobooks.js studio.
        if path == '/audiobooks':
            self._redirect('/audiobooks/', 302); return
        if path == '/audiobooks/':
            self._serve_audiobooks_surface(); return
        if path.startswith('/audiobooks/assets/'):
            self._serve_audiobooks_asset(path); return
        # Zivo's standalone tool family: /tools/ directory plus one canonical
        # address per product (/diagrams/, /numbers/, /writing/, ...). Signed-out
        # visitors get a public landing; signed-in learners and guests get the
        # standalone app shell. ?preview=landing forces the landing.
        if path == '/tools':
            self._redirect('/tools/', 302); return
        if path == '/tools/':
            self._serve_tool_directory(); return
        if path.startswith('/tools/assets/'):
            self._serve_tool_asset(path); return
        _tool_slug = path.strip('/')
        if _tool_slug in tool_surfaces.PRODUCTS:
            if path != '/' + _tool_slug + '/':
                self._redirect('/' + _tool_slug + '/', 302); return
            self._serve_tool_surface(_tool_slug); return
        if path in ('/', '/index.html'):
            _old_prep_q = parse_qs(urlparse(self.path).query)
            if str((_old_prep_q.get('page') or [''])[0]).strip().lower() == 'prepare':
                self._redirect('/mcq/', 302); return
        # Hosted landing-first front door: signed-out visitors to the bare root without an
        # existing guest preview see the public landing at /site/. App-intent links (a study
        # prompt, workspace page, share capture or explicit guest entry) start a short
        # isolated guest preview and open the workspace immediately; signing in remains
        # available from the app and login page for extended use.
        if (path in ('/', '/index.html')
                and google_auth.enabled()
                and not self._auth_unconfigured_external()
                and self._current_user() is None):
            root_q = parse_qs(urlparse(self.path).query)
            wants_app = any(str((root_q.get(key) or [''])[0]).strip() for key in ('q', 'page', 'capture', 'guest'))
            guest = self._request_guest() if _guest_access_enabled() else None
            if guest is None and wants_app and _guest_access_enabled():
                guest, cookie = self._create_guest_context()
                self._pending_guest_cookie = cookie
            if guest is None and not wants_app:
                self._redirect('/site/', 302)
                return
        if not self._require_auth(path):
            return
        _auth_user = self._current_user()
        if not self._bearer_scope_ok(path):
            return
        self._activate_principal(_auth_user)
        if feature_routes.dispatch_get(self, path):
            return
        if path in ('/', '/index.html', '/share'):
            html_raw = _render_public_bytes(ROOT / 'web' / 'index.html', _public_bases(getattr(self, 'headers', None), self._server_port()))
            _extra = {}
            _guest_cookie = getattr(self, '_pending_guest_cookie', None)
            if _guest_cookie:
                _extra['Set-Cookie'] = _guest_cookie
            _embed_q = parse_qs(urlparse(self.path).query)
            _embedded_tool = str((_embed_q.get('tool_embed') or [''])[0]).strip() == '1'
            self._send_web_bytes(
                html_raw, 'text/html; charset=utf-8', extra_headers=_extra or None,
                frame_options='SAMEORIGIN' if _embedded_tool else 'DENY',
            )
        elif self._serve_site_route(path):
            return
        elif self._serve_public_asset(path):
            return
        elif path == '/calendar.ics':
            self.api_calendar_ics()
        elif path == '/api/account/usage':
            self.api_account_usage()
        elif path == '/api/cache_stats':
            self._send(200, {'ok':True, **_pi_cache_view()})
        elif path == '/api/live':
            self._send(200, {'ok': True, 'live': True, 'draining': is_draining(), 'active_requests': active_request_count()})
        elif path == '/api/ready':
            self.api_ready()
        elif path == '/api/events':
            self.api_events()
        elif path == '/api/hooks':
            self.api_hooks_list()
        elif path == '/api/sql/datasets':
            self.api_sql_datasets()
        elif path == '/api/progress':
            self.api_progress()
        elif path == '/api/diagram_job':
            self.api_diagram_job()
        elif path == '/api/health':
            if google_auth.enabled() and _auth_user is None:
                self._send(200, {'ok': True, 'mode': 'tutor', 'llm_runner': 'pi', 'auth_required': True,
                                 'asr': local_asr.asr_label(), 'tts': local_tts.tts_label(),
                                 'speech_providers': {'asr': ASR_PROVIDER, 'tts': TTS_PROVIDER}})
                return
            try:
                _prune_listen_streams()
            except Exception:
                pass
            try:
                _doc_health = history_db.documents_health()
            except Exception as _doc_err:
                _doc_health = {'ok': False, 'error': str(_doc_err)[:120]}
            _live_ready = bool(local_asr.asr_available() and flags.flag('ZIVO_LIVE_LISTEN', True))
            try:
                import llm_runtime as _llm_rt
                import proof_crypto as _pc
                import speech_adapters as _sp_ad
                import verification_core as _vc
                _agi_status = {
                    'schema_version': history_db.SCHEMA_VERSION,
                    'verification_domains': _vc.list_domains(),
                    'proof_signing_persistent': bool(_pc.jwks().get('persistent')),
                    'independent_verifier_configured': bool(_llm_rt.env_verifier_spec() is not None),
                    'realtime_s2s_configured': bool(_sp_ad.DEFAULT_SPEECH_ROUTER.capabilities()['realtime_s2s']['configured']),
                    'llm_circuits': _llm_rt.circuit_snapshot(),
                }
            except Exception as _agi_err:
                _agi_status = {'ok': False, 'error': str(_agi_err)[:120]}
            self._send(200, {'ok':True,'mode':'tutor','eta_async':True,'llm':llm_models.active_selection()['model'],'llm_provider':llm_models.active_selection()['provider'],'llm_plan':llm_models.active_selection()['plan'],'llm_options':llm_models.options(),'llm_runner':'pi','reasoning':'smart-auto','reasoning_levels':list(EFFORT_LEVELS),'reasoning_modes':['auto'] + list(EFFORT_LEVELS),'asr':local_asr.asr_label(),'live_listening':_live_ready,'live_asr':'tinyasr-streaming','tts':local_tts.tts_label(),'speech_providers':{'asr':ASR_PROVIDER,'tts':TTS_PROVIDER},'uploads':True,'code_review':True,'code_verify':{'gate':flags.flag('ZIVO_VERIFY_GATE', True),'fix':flags.flag('ZIVO_VERIFY_FIX', True),'live':flags.flag('ZIVO_VERIFY_LIVE', True),'static_only':True},'agi_readiness':_agi_status,'review_queue':True,'voice_speed':{'default':VOICE_SPEED_DEFAULT,'min':VOICE_SPEED_MIN,'max':VOICE_SPEED_MAX,'key':'zivo-voice-speed'},'writing_coach':{'available':pi_writing_available(),'max_messages':writing_coach.MAX_MESSAGES,'max_chars':writing_coach.MAX_TOTAL_CHARS,'prompt_version':writing_coach.PROMPT_VERSION},'pi_diagram':pi_available(),'pi_tutor':pi_tutor_available(),'pi_hint':pi_hint_available(),'pi_quiz_pack':pi_quiz_pack_available(),'pi_selection':pi_selection_available(),'pi_notes':pi_notes_available(),'pi_diagrams':pi_diagrams_available(),'saved_selections':True,'web_research': flags.flag('ZIVO_WEB_RESEARCH', True),'document_search':'bm25-on-demand','compaction': compaction_settings(),'warm_pool': warm_pool_status(),'speech_packs': speech_packs.capabilities(),'locales': list(learner_style.UI_LANGUAGES),'translit': True,'vocab_notebook': True,'history': True, 'database': history_db.health(), 'documents': _doc_health, 'tts_cache': tts_cache.cache_stats(), 'personas': list(learner_style.PERSONA_KEYS), 'cache':_pi_cache_view(),'pi_cache': pi_cache_snapshot()})
        elif path == '/api/sessions':
            self.api_sessions()
        elif path.startswith('/api/sessions/'):
            self.api_session_detail()
        elif path == '/api/dictation':
            self.api_dictation_log()
        elif path == '/api/dictation/vocab':
            self.api_dictation_vocab_list()
        elif path == '/api/reading/passages':
            self.api_reading_passages()
        elif path == '/api/recaps':
            self.api_recaps_list()
        elif path == '/api/writing':
            self.api_writing_panel()
        elif path == '/api/profile':
            self.api_profile()
        elif path == '/api/library':
            self.api_library()
        elif path == '/api/notes':
            self.api_notes_list()
        elif path.startswith('/api/notes/'):
            self.api_note_detail()
        elif path == '/api/diagrams':
            self.api_diagrams_list()
        elif path.startswith('/api/diagrams/'):
            self.api_diagram_route_get(path)
        elif path == '/api/insights':
            self.api_insights()
        elif path == '/api/review':
            self.api_review_queue()
        elif path == '/api/selections':
            self.api_selections_list()
        elif path == '/api/review/summary':
            self.api_review_summary()
        elif path == '/api/mastery':
            self.api_mastery()
        elif path == '/api/documents/mastery':
            self.api_documents_mastery()
        elif path == '/api/documents':
            self.api_documents_list()
        elif path.startswith('/api/documents/'):
            self.api_document_detail()
        elif path == '/api/document_collections':
            self.api_document_collections_list()
        elif path == '/api/search':
            self.api_search()
        elif path == '/api/digest':
            self.api_digest()
        elif path == '/api/report':
            self.api_report()
        elif path == '/api/schedule':
            self.api_schedule_get()
        elif path == '/api/speech/packs':
            self.api_speech_packs()
        elif path == '/api/llm/options':
            self.api_llm_options()
        elif path == '/api/vocab':
            self.api_vocab_list()
        elif path == '/api/focus/current':
            self.api_focus_current()
        elif path == '/api/weekly_review':
            self.api_weekly_review_get()
        elif path == '/api/plan/feed':
            self.api_plan_feed()
        elif path == '/api/plan':
            self.api_plan_get()
        elif path == '/api/lms/feeds':
            self.api_lms_feeds_list()
        elif path == '/api/exams':
            self.api_exams_list()
        elif re.fullmatch(r'/api/exams/\d{1,12}', path):
            self.api_exam_detail(path.rsplit('/', 1)[-1])
        elif path == '/api/banks':
            self.api_banks_list()
        elif path == '/api/export/anki':
            self.api_export_anki()
        elif path == '/api/goal_spaces':
            self.api_goal_spaces_list()
        elif path == '/api/data/summary':
            self.api_data_summary()
        elif path == '/api/data/export':
            self.api_data_export()
        elif path == '/api/data/backups':
            self.api_data_backups()
        elif path.startswith('/api/data/backups/'):
            self.api_data_backup_download(unquote(path[len('/api/data/backups/'):]))
        elif path == '/favicon.ico': self._send(204, b'')
        else: self._send(404, {'ok':False,'error':'not found'})
    def do_POST(self):
        tenant.activate('public', None)
        if not self._guard_request(state_changing=True):
            return
        try:
            _prune_listen_streams()
        except Exception:
            pass
        try:
            path = self.path.split('?', 1)[0]
            if feature_routes.dispatch_pre_auth_post(self, path):
                return
            if path.startswith('/api/public/') or path == '/api/access-request':
                try:
                    n_pub = int(self.headers.get('Content-Length', '0') or 0)
                    if n_pub < 0 or n_pub > 1_000_000:
                        self.close_connection = True
                        self._send(413, {'ok':False,'error':'Request too large'}); return
                    raw_pub = self.rfile.read(n_pub) if n_pub > 0 else b''
                    data_pub = _json_loads_body(raw_pub or b'{}')
                except ValueError:
                    self._send(400, {'ok':False,'error':'Invalid JSON body'}); return
                if feature_routes.dispatch_public_post(self, path, data_pub):
                    return
                self._send(404, {'ok':False,'error':'not found'}); return
            if not self._require_auth(path):
                return
            _auth_user = self._current_user()
            if not self._bearer_scope_ok(path):
                return
            self._activate_principal(_auth_user)
            if path.startswith('/api/') and not path.startswith('/api/auth/'):
                if not self._quota_gate('api_calls', 1):
                    self.close_connection = True
                    return
            n = int(self.headers.get('Content-Length', '0') or 0)
            if n < 0:
                raise ValueError('invalid Content-Length')
            if feature_routes.dispatch_post_raw(self, path):
                return
            if n > MAX_JSON_BODY_BYTES:
                self.close_connection = True
                raise ValueError('body too large')
            raw = self.rfile.read(n) if n > 0 else b''
            if path == '/api/listening/start':
                self.api_listen_start(); return
            if path == '/api/listening/chunk':
                self.api_listen_chunk(raw); return
            if path == '/api/listening/end':
                self.api_listen_end(); return
            if path == '/api/listening/cancel':
                self.api_listen_cancel(); return
            data = _json_loads_body(raw)
            if feature_routes.dispatch_post_json(self, path, data):
                return
            if path == '/api/chat/cancel': self.api_chat_cancel(data)
            elif path == '/api/selections': self.api_selections_save(data)
            elif path == '/api/diagram_job/cancel': self.api_diagram_job_cancel(data)
            elif path == '/api/diagram_job': self.api_diagram_job_create(data)
            elif path == '/api/hooks': self.api_hook_create(data)
            elif path == '/api/sql/run': self.api_sql_run(data)
            elif path == '/api/notes/generate': self.api_notes_generate(data)
            elif path == '/api/diagrams/generate': self.api_diagrams_generate(data)
            elif path == '/api/quiz_answer': self.api_quiz_answer(data)
            elif path == '/api/quiz_confidence': self.api_quiz_confidence(data)
            elif path == '/api/message_edit': self.api_message_edit(data)
            elif path == '/api/profile': self.api_profile_save(data)
            elif path == '/api/llm/select': self.api_llm_select(data)
            elif path == '/api/memories': self.api_memory_add(data)
            elif path == '/api/review/answer': self.api_review_answer(data)
            elif path == '/api/review/grade': self.api_review_grade(data)
            elif path == '/api/review/known': self.api_review_known(data)
            elif path == '/api/voice/command': self.api_voice_command(data)
            elif path == '/api/voice_quiz/start': self.api_voice_quiz_start(data)
            elif path == '/api/voice_quiz/answer': self.api_voice_quiz_answer(data)
            elif path == '/api/voice_quiz/repeat': self.api_voice_quiz_repeat(data)
            elif path == '/api/voice_quiz/stop': self.api_voice_quiz_stop(data)
            elif path == '/api/quiz_packs': self.api_quiz_packs(data)
            elif path == '/api/plan': self.api_plan_add(data)
            elif path == '/api/today/task': self.api_today_task(data)
            elif path == '/api/translit': self.api_translit(data)
            elif path == '/api/vocab': self.api_vocab_save(data)
            elif path == '/api/vocab/grade': self.api_vocab_grade(data)
            elif path == '/api/today/repick': self.api_today_repick(data)
            elif path == '/api/focus/start': self.api_focus_start(data)
            elif path == '/api/focus/end': self.api_focus_end(data)
            elif path == '/api/schedule/apply': self.api_schedule_apply(data)
            elif path == '/api/weekly_review': self.api_weekly_review_save(data)
            elif path == '/api/lms/feeds': self.api_lms_feed_add(data)
            elif path == '/api/exams': self.api_exam_create(data)
            elif path == '/api/goal_spaces': self.api_goal_space_create(data)
            elif path == '/api/document_collections': self.api_document_collection_create(data)
            else:
                m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_-]{4,80})/fork', path)
                m_lp = re.fullmatch(r'/api/sessions/([A-Za-z0-9_-]{4,80})/learning_path', path)
                m_exam_ans = re.fullmatch(r'/api/exams/(\d{1,12})/(answer|submit)', path)
                note_study_m = re.fullmatch(r'/api/notes/(\d{1,12})/study', path)
                note_review_m = re.fullmatch(r'/api/notes/(\d{1,12})/review', path)
                diagram_refine_m = re.fullmatch(r'/api/diagrams/(\d{1,12})/refine', path)
                diagram_study_m = re.fullmatch(r'/api/diagrams/(\d{1,12})/study', path)
                if m:
                    self.api_session_fork(data, sid=m.group(1))
                elif m_lp:
                    self.api_session_learning_path(data, sid=m_lp.group(1))
                elif note_study_m:
                    self.api_note_study(int(note_study_m.group(1)))
                elif note_review_m:
                    self.api_note_review(int(note_review_m.group(1)))
                elif diagram_refine_m:
                    self.api_diagram_refine(int(diagram_refine_m.group(1)), data)
                elif diagram_study_m:
                    self.api_diagram_study(int(diagram_study_m.group(1)))
                elif m_exam_ans:
                    if m_exam_ans.group(2) == 'answer':
                        self.api_exam_answer(m_exam_ans.group(1), data)
                    else:
                        self.api_exam_submit(m_exam_ans.group(1))
                else:
                    self._send(404, {'ok':False,'error':'not found'})
        except ValueError as e:
            print('BAD REQUEST', repr(e), flush=True)
            self._send(400, {'ok':False,'error':str(e)[:500]})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:500]})
        finally:
            self._release_dangling_answer_flight()
    def do_PATCH(self):
        tenant.activate('public', None)
        if not self._guard_request(state_changing=True):
            return
        try:
            path = self.path.split('?', 1)[0]
            if not self._require_auth(path):
                return
            _auth_user = self._current_user()
            if not self._bearer_scope_ok(path):
                return
            self._activate_principal(_auth_user)
            if path.startswith('/api/') and not path.startswith('/api/auth/'):
                if not self._quota_gate('api_calls', 1):
                    self.close_connection = True
                    return
            n = int(self.headers.get('Content-Length', '0') or 0)
            if n < 0: raise ValueError('invalid Content-Length')
            if n > 1_000_000: raise ValueError('body too large')
            data = _json_loads_body(self.rfile.read(n) if n > 0 else b'{}')
            if feature_routes.dispatch_patch(self, path, data):
                return
            mem_m = re.fullmatch(r'/api/memories/(\d{1,12})', path)
            doc_m = re.fullmatch(r'/api/documents/([A-Za-z0-9_-]{4,80})', path)
            col_m = re.fullmatch(r'/api/document_collections/(\d{1,12})', path)
            goal_m = re.fullmatch(r'/api/goal_spaces/(\d{1,12})', path)
            plan_m = re.fullmatch(r'/api/plan/(\d{1,12})', path)
            sess_m = re.fullmatch(r'/api/sessions/[A-Za-z0-9_-]{4,80}', path)
            hook_m = re.fullmatch(r'/api/hooks/(\d{1,12})', path)
            sel_m = re.fullmatch(r'/api/selections/(\d{1,12})', path)
            note_m = re.fullmatch(r'/api/notes/(\d{1,12})', path)
            diagram_m = re.fullmatch(r'/api/diagrams/(\d{1,12})', path)
            retention_m = path == '/api/data/retention'
            if not any([mem_m, doc_m, col_m, goal_m, plan_m, sess_m, hook_m, sel_m, note_m, diagram_m, retention_m]):
                self._send(404, {'ok':False,'error':'not found'}); return
            if mem_m:
                self.api_memory_update(int(mem_m.group(1)), data)
            elif doc_m:
                self.api_document_update(data)
            elif col_m:
                self.api_document_collection_update(int(col_m.group(1)), data)
            elif goal_m:
                self.api_goal_space_update(int(goal_m.group(1)), data)
            elif plan_m:
                self.api_plan_update(plan_m.group(1), data)
            elif hook_m:
                self.api_hook_update(int(hook_m.group(1)), data)
            elif sel_m:
                self.api_selections_update(int(sel_m.group(1)), data)
            elif note_m:
                self.api_note_update(int(note_m.group(1)), data)
            elif diagram_m:
                self.api_diagram_update(int(diagram_m.group(1)), data)
            elif retention_m:
                self.api_data_retention_patch(data)
            else:
                self.api_session_update(data)
        except ValueError as e:
            print('BAD REQUEST', repr(e), flush=True)
            self._send(400, {'ok':False,'error':str(e)[:300]})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:300]})
    def do_DELETE(self):
        tenant.activate('public', None)
        if not self._guard_request(state_changing=True):
            return
        try:
            path = self.path.split('?', 1)[0]
            if not self._require_auth(path):
                return
            _auth_user = self._current_user()
            if not self._bearer_scope_ok(path):
                return
            self._activate_principal(_auth_user)
            if path.startswith('/api/') and not path.startswith('/api/auth/'):
                if not self._quota_gate('api_calls', 1):
                    self.close_connection = True
                    return
            if feature_routes.dispatch_delete(self, path):
                return
            if path == '/api/memories':
                self.api_memories_delete_all(); return
            mem_m = re.fullmatch(r'/api/memories/(\d{1,12})', path)
            if mem_m:
                self.api_memory_delete(int(mem_m.group(1))); return
            if re.fullmatch(r'/api/sessions/[A-Za-z0-9_-]{4,80}', path):
                self.api_session_delete(); return
            doc_m = re.fullmatch(r'/api/documents/([A-Za-z0-9_-]{4,80})', path)
            if doc_m:
                self.api_document_delete(); return
            col_m = re.fullmatch(r'/api/document_collections/(\d{1,12})', path)
            if col_m:
                self.api_document_collection_delete(int(col_m.group(1))); return
            goal_m = re.fullmatch(r'/api/goal_spaces/(\d{1,12})', path)
            if goal_m:
                self.api_goal_space_delete(int(goal_m.group(1))); return
            plan_m = re.fullmatch(r'/api/plan/(\d{1,12})', path)
            if plan_m:
                self.api_plan_delete(plan_m.group(1)); return
            vocab_m = re.fullmatch(r'/api/vocab/(\d{1,12})', path)
            if vocab_m:
                self.api_vocab_delete(int(vocab_m.group(1))); return
            sel_m = re.fullmatch(r'/api/selections/(\d{1,12})', path)
            if sel_m:
                self.api_selections_delete(int(sel_m.group(1))); return
            note_m = re.fullmatch(r'/api/notes/(\d{1,12})', path)
            if note_m:
                self.api_note_delete(int(note_m.group(1))); return
            diagram_m = re.fullmatch(r'/api/diagrams/(\d{1,12})', path)
            if diagram_m:
                self.api_diagram_delete(int(diagram_m.group(1))); return
            hook_m = re.fullmatch(r'/api/hooks/(\d{1,12})', path)
            if hook_m:
                self.api_hook_delete(int(hook_m.group(1))); return
            recap_m = re.fullmatch(r'/api/recaps/(\d{1,12})', path)
            if recap_m:
                self.api_recap_delete(int(recap_m.group(1))); return
            dict_vocab_m = re.fullmatch(r'/api/dictation/vocab/(\d{1,12})', path)
            if dict_vocab_m:
                self.api_dictation_vocab_delete(int(dict_vocab_m.group(1))); return
            bank_m = re.fullmatch(r'/api/banks/(\d{1,12})', path)
            if bank_m:
                self.api_bank_delete(bank_m.group(1)); return
            lms_m = re.fullmatch(r'/api/lms/feeds/(\d{1,12})', path)
            if lms_m:
                self.api_lms_feed_delete(lms_m.group(1)); return
            self._send(404, {'ok':False,'error':'not found'})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:300]})
    def _session_id_from_path(self):
        path = self.path.split('?', 1)[0]
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_-]{4,80})', path)
        if not m:
            raise ValueError('invalid session id')
        return m.group(1)
    def api_sessions(self):
        try:
            rows = history_db.list_sessions()
        except Exception as e:
            print('[db] list sessions failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True,'sessions':rows})
    def api_dictation_log(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            limit = int((q.get('limit') or [str(history_db.DICTATION_LOG_LIMIT)])[0])
        except (TypeError, ValueError):
            limit = history_db.DICTATION_LOG_LIMIT
        try:
            data = history_db.dictation_log(limit=limit)
        except Exception as e:
            print('[db] dictation log failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True,'entries':data['entries'],'summary':data['summary']})
    def api_library(self):
        try:
            data = history_db.study_library()
        except Exception as e:
            print('[db] study library failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True, 'items':data.get('items') or [], 'counts':data.get('counts') or {}, 'total_items':data.get('total_items') or 0})

    # ── Notes studio: handwritten notes from YouTube, documents or text ──
    def api_notes_list(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            limit = int((q.get('limit') or ['40'])[0])
        except (TypeError, ValueError):
            limit = 40
        try:
            notes = history_db.list_notes(limit=limit)
        except Exception as e:
            print('[notes] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'notes': notes})

    def api_note_detail(self):
        path = self.path.split('?', 1)[0]
        m = re.fullmatch(r'/api/notes/(\d{1,12})', path)
        if not m:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        try:
            note = history_db.get_note(int(m.group(1)))
        except Exception as e:
            print('[notes] detail failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not note:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        self._send(200, {'ok': True, 'note': note})

    def api_notes_generate(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'notes payload must be an object'}); return
        try:
            opts = notes_studio.normalize_options(data.get('mode'), data.get('style'), data.get('paper'), data.get('kind'))
            _notes_focus = source_ingest.sanitize_focus(data.get('focus'))
            source_kind = str(data.get('source_kind') or 'text').strip().lower()
            if source_kind not in ('youtube', 'text', 'document'):
                raise ValueError('source_kind must be youtube, text or document')
            source_url = ''
            source_label = ''
            source_document_id = None
            canonical_url = ''
            source_text = ''
            doc_for_source = None
            if source_kind == 'text':
                raw_text = data.get('text')
                if not isinstance(raw_text, str):
                    raise ValueError('text must be a string')
                source_text = notes_studio.normalize_source_text(raw_text)
                if len(source_text) < 20:
                    raise ValueError('Paste at least a few sentences of study material before generating notes.')
                first_line = next((ln.strip() for ln in source_text.splitlines() if ln.strip()), '')
                source_label = (first_line or 'Pasted notes')[:110]
            elif source_kind == 'youtube':
                canonical_url = lecture_ingest.parse_youtube_url(data.get('url') or data.get('source_url') or '')[1]
            else:
                doc_id = str(data.get('document_id') or '').strip()
                if not doc_id or not re.fullmatch(r'[A-Za-z0-9_-]{4,80}', doc_id):
                    raise ValueError('Choose a source document or upload a file first.')
                source_document_id = doc_id
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        if not pi_notes_available():
            self._send(503, {'ok': False, 'error': 'Notes studio unavailable: Pi binary, prompt, or provider key missing'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        if source_kind == 'youtube':
            try:
                transcript = lecture_ingest.fetch_youtube_transcript(canonical_url)
            except ValueError as e:
                self._send(422, {'ok': False, 'error': str(e)[:400]}); return
            except Exception as e:
                print('[notes] YouTube transcript failed: %r' % (e,), flush=True)
                self._send(502, {'ok': False, 'error': 'Could not read that YouTube video: ' + str(e)[:240]}); return
            source_text = notes_studio.normalize_source_text(transcript.get('text') or '')
            source_label = str(transcript.get('title') or 'YouTube lecture')[:180]
            source_url = str(transcript.get('url') or canonical_url)
            if len(source_text) < 20:
                self._send(422, {'ok': False, 'error': 'That video transcript was too short to build notes.'}); return
        elif source_kind == 'document':
            try:
                doc_for_source = history_db.get_document(source_document_id, include_text=True)
            except Exception as e:
                print('[notes] source document lookup failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            if not doc_for_source:
                self._send(404, {'ok': False, 'error': 'That source document is no longer on your shelf.'}); return
            source_text = notes_studio.normalize_source_text(doc_for_source.get('text') or '')
            if len(source_text) < 20:
                self._send(400, {'ok': False, 'error': 'That source has too little extracted text to build notes.'}); return
            source_label = str(doc_for_source.get('filename') or 'Document')[:180]
        payload = {
            'source_kind': source_kind, 'source_text': source_text, 'source_label': source_label,
            'source_url': source_url, 'source_document_id': source_document_id, 'focus': _notes_focus or '',
            'mode': opts['mode'], 'style': opts['style'], 'paper': opts['paper'], 'kind': opts['kind'],
        }
        try:
            job = studio_jobs.submit_notes_job(payload)
        except Exception as e:
            print('[notes] queue failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not start notes generation: ' + str(e)[:200]}); return
        jid = str(job.get('id') or '')
        self._send(202, {'ok': True, 'status': 'pending', 'job_id': jid, 'id': jid})

    def api_note_update(self, note_id, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'notes update must be an object'}); return
        try:
            existing = history_db.get_note(note_id)
        except Exception as e:
            print('[notes] update lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not existing:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        try:
            opts = notes_studio.normalize_options(
                data.get('mode') if 'mode' in data else existing.get('mode'),
                data.get('style') if 'style' in data else existing.get('style'),
                data.get('paper') if 'paper' in data else existing.get('paper'),
                data.get('kind') if 'kind' in data else existing.get('kind'),
            )
            content = notes_studio.normalize_content(data.get('content'), for_update=True, kind=opts['kind']) if 'content' in data else None
            title = content.get('title') if content is not None else None
            subtitle = content.get('subtitle') if content is not None else None
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        try:
            note = history_db.update_note(
                note_id, title=title, subtitle=subtitle, mode=opts['mode'], style=opts['style'],
                paper=opts['paper'], kind=opts['kind'], content=content,
            )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        except Exception as e:
            print('[notes] update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not note:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        self._send(200, {'ok': True, 'note': note})

    def api_note_delete(self, note_id):
        try:
            deleted = history_db.delete_note(note_id)
        except Exception as e:
            print('[notes] delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        self._send(200, {'ok': True, 'deleted': True, 'note_id': int(note_id)})

    def api_note_review(self, note_id):
        try:
            result = history_db.seed_note_review_items(note_id)
        except Exception as e:
            print('[notes] review seed failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        if not result.get('total'):
            self._send(400, {'ok': False, 'error': 'Generate flashcards or quiz questions first, then send them to review.'}); return
        try:
            summary = history_db.review_summary()
        except Exception:
            summary = None
        self._send(200, {'ok': True, 'note_id': int(note_id), 'added': int(result.get('added') or 0),
                         'existing': int(result.get('existing') or 0), 'total': int(result.get('total') or 0),
                         'items': result.get('items') or [], 'summary': summary})

    def api_note_study(self, note_id):
        try:
            note = history_db.get_note(note_id)
        except Exception as e:
            print('[notes] study lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not note:
            self._send(404, {'ok': False, 'error': 'notes sheet not found'}); return
        try:
            text = notes_studio.build_study_text(note)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        raw = text.encode('utf-8')
        sha = hashlib.sha256(raw).hexdigest()
        kind_suffix = {'flashcards': 'flashcards', 'quiz': 'quiz'}.get(
            str(note.get('kind') or 'notes'), 'notes')
        filename = (str(note.get('title') or 'Notes sheet')[:120].strip() or 'Notes sheet') + ' (' + kind_suffix + ').txt'
        try:
            saved = history_db.save_document(
                filename, 'txt', text, sha256=sha, bytes_len=len(raw), mime='text/plain',
                meta={'format': 'txt', 'notes_sheet_id': int(note_id)},
                source='notes',
            )
        except Exception as e:
            print('[notes] study document save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        doc = saved.get('document') or {}
        self._send(200, {'ok': True, 'document': {
            'id': doc.get('id'), 'document_id': doc.get('id'), 'filename': doc.get('filename') or filename,
            'chars': int(doc.get('chars') or len(text)), 'format': 'txt',
            'preview': str(doc.get('preview') or text[:280]),
        }, 'deduped': bool(saved.get('deduped'))})

    # ── Diagrams studio: Pi JSON specs rendered by vendored Archify ──
    def api_diagram_route_get(self, path):
        m = re.fullmatch(r'/api/diagrams/(\d{1,12})(?:/(view|download))?', path)
        if not m:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        did = int(m.group(1))
        action = m.group(2)
        if action == 'view':
            self.api_diagram_view(did)
        elif action == 'download':
            self.api_diagram_download(did)
        else:
            self.api_diagram_detail(did)

    def api_diagrams_list(self):
        q = parse_qs(urlparse(self.path).query)
        try:
            limit = int((q.get('limit') or ['40'])[0])
        except (TypeError, ValueError):
            limit = 40
        try:
            diagrams = history_db.list_diagrams(limit=limit)
        except Exception as e:
            print('[diagrams] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'diagrams': diagrams})

    def api_diagram_detail(self, diagram_id):
        try:
            diagram = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] detail failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not diagram:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        self._send(200, {'ok': True, 'diagram': diagram})

    def api_diagram_view(self, diagram_id):
        q = parse_qs(urlparse(self.path).query)
        theme = str((q.get('theme') or [''])[0]).strip().lower()
        try:
            diagram = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] view lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not diagram:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        spec = diagram.get('spec') or {}
        try:
            if diagrams_studio.is_cartoon_spec(spec):
                meta = spec.get('meta') if isinstance(spec.get('meta'), dict) else {}
                html_bytes = diagrams_studio.render_cartoon_html(
                    spec.get('svg'), meta.get('title') or diagram.get('title') or '',
                    theme=theme if theme in ('light', 'dark') else None,
                )
            else:
                html_bytes = diagrams_studio.decorate_viewer_html(
                    diagrams_studio.render_diagram_html(spec)
                )
        except diagrams_studio.DiagramRenderError as e:
            print('[diagrams] view render failed: %s' % str(e)[:300], flush=True)
            self._send(503, {'ok': False, 'error': 'Could not render this diagram right now.'}); return
        except Exception as e:
            print('[diagrams] view render crashed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not render this diagram right now.'}); return
        self._send_web_bytes(
            html_bytes, 'text/html; charset=utf-8', cache='no-store',
            frame_options='SAMEORIGIN',
            extra_headers={'Content-Security-Policy': "frame-ancestors 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'none'"},
        )

    def api_diagram_download(self, diagram_id):
        q = parse_qs(urlparse(self.path).query)
        fmt = str((q.get('format') or ['html'])[0]).strip().lower()
        if fmt not in ('html', 'json'):
            self._send(400, {'ok': False, 'error': 'format must be html or json'}); return
        try:
            diagram = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] download lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not diagram:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        base = re.sub(r'[^A-Za-z0-9._-]+', '-', str(diagram.get('title') or 'diagram')).strip('-._')[:80] or 'diagram'
        if fmt == 'json':
            try:
                raw = json.dumps(diagram.get('spec') or {}, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
            except Exception:
                self._send(500, {'ok': False, 'error': 'Could not serialize this diagram.'}); return
            self._send_download(200, raw, 'application/json; charset=utf-8', base + '.json'); return
        spec = diagram.get('spec') or {}
        try:
            if diagrams_studio.is_cartoon_spec(spec):
                meta = spec.get('meta') if isinstance(spec.get('meta'), dict) else {}
                theme = str((q.get('theme') or [''])[0]).strip().lower()
                raw_html = diagrams_studio.render_cartoon_html(
                    spec.get('svg'), meta.get('title') or diagram.get('title') or '',
                    theme=theme if theme in ('light', 'dark') else None,
                )
            else:
                raw_html = diagrams_studio.decorate_viewer_html(
                    diagrams_studio.render_diagram_html(spec)
                )
        except Exception as e:
            print('[diagrams] download render failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not render this diagram right now.'}); return
        self._send_download(200, raw_html, 'text/html; charset=utf-8', base + '.html')

    def api_diagrams_generate(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'diagram payload must be an object'}); return
        try:
            opts = diagrams_studio.normalize_options(data.get('diagram_type'), data.get('preset'))
            _dg_focus = source_ingest.sanitize_focus(data.get('focus'))
            source_kind = str(data.get('source_kind') or 'prompt').strip().lower()
            if source_kind not in ('prompt', 'note', 'document'):
                raise ValueError('source_kind must be prompt, note or document')
            raw_prompt_val = data.get('prompt')
            if raw_prompt_val is not None and not isinstance(raw_prompt_val, str):
                raise ValueError('prompt must be a string')
            raw_prompt = raw_prompt_val or ''
            if source_kind == 'prompt' and len(raw_prompt.strip()) < 4:
                raise ValueError('Describe what you want to diagram first.')
            note_id = None
            document_id = None
            if source_kind == 'note':
                note_id_raw = data.get('note_id')
                if isinstance(note_id_raw, bool) or not re.fullmatch(r'\d{1,12}', str(note_id_raw or '')):
                    raise ValueError('Choose a saved note sheet first.')
                note_id = int(str(note_id_raw))
            elif source_kind == 'document':
                document_id = str(data.get('document_id') or '').strip()
                if not document_id or not re.fullmatch(r'[A-Za-z0-9_-]{4,80}', document_id):
                    raise ValueError('Choose a source document first.')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        source_text = ''
        source_label = ''
        source_ref = ''
        note_for_source = None
        doc_for_source = None
        if source_kind == 'note':
            try:
                note_for_source = history_db.get_note(note_id)
            except Exception as e:
                print('[diagrams] note lookup failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            if not note_for_source:
                self._send(404, {'ok': False, 'error': 'That note sheet is no longer in your workspace.'}); return
            source_text = diagrams_studio.normalize_source_text(notes_studio.plain_text(note_for_source))
            if len(re.sub(r'\s+', ' ', source_text)) < 20:
                self._send(400, {'ok': False, 'error': 'That note sheet has too little text to diagram.'}); return
            source_label = ('Note: ' + str(note_for_source.get('title') or 'Untitled notes'))[:180]
            source_ref = str(note_id)
        elif source_kind == 'document':
            try:
                doc_for_source = history_db.get_document(document_id, include_text=True)
            except Exception as e:
                print('[diagrams] document lookup failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            if not doc_for_source:
                self._send(404, {'ok': False, 'error': 'That source document is no longer on your shelf.'}); return
            source_text = diagrams_studio.normalize_source_text(doc_for_source.get('text') or '')
            if len(re.sub(r'\s+', ' ', source_text)) < 20:
                self._send(400, {'ok': False, 'error': 'That source has too little extracted text to build a diagram.'}); return
            source_label = str(doc_for_source.get('filename') or 'Document')[:180]
            source_ref = document_id
        else:
            first_line = next((ln.strip() for ln in diagrams_studio.normalize_source_text(raw_prompt, diagrams_studio.MAX_PROMPT_CHARS).splitlines() if ln.strip()), '')
            source_label = (first_line or 'Diagram prompt')[:110]
        is_cartoon = opts['preset'] == 'cartoon'
        if is_cartoon:
            if not pi_available('cartoon'):
                self._send(503, {'ok': False, 'error': 'Cartoon explainer unavailable: Pi binary, prompt, or provider key missing'}); return
        else:
            if not pi_diagrams_available():
                self._send(503, {'ok': False, 'error': 'Diagrams studio unavailable: Pi binary, prompt, or provider key missing'}); return
            if not diagrams_studio.renderer_available():
                self._send(503, {'ok': False, 'error': 'Diagrams renderer unavailable on this server'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        brief = None
        try:
            if _dg_focus:
                source_text = diagrams_studio.normalize_source_text(source_ingest.apply_focus(source_text, _dg_focus, 40000))
            if is_cartoon:
                brief = diagrams_studio.build_cartoon_brief(
                    prompt=raw_prompt, source_kind=source_kind, source_label=source_label,
                    source_text=source_text if source_kind != 'prompt' else '',
                )
                prompt = ''
            else:
                prompt = diagrams_studio.build_prompt(
                    diagram_type=opts['diagram_type'], prompt=raw_prompt, preset=opts['preset'],
                    source_kind=source_kind, source_label=source_label, source_text=source_text,
                )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        except diagrams_studio.DiagramRenderError as e:
            print('[diagrams] guide load failed: %s' % str(e)[:300], flush=True)
            self._send(503, {'ok': False, 'error': 'Diagrams studio is not available right now.'}); return
        stored_prompt = diagrams_studio.normalize_source_text(raw_prompt, diagrams_studio.MAX_PROMPT_CHARS)
        if not stored_prompt and source_text:
            stored_prompt = diagrams_studio.default_source_task(opts['preset'])
        fallback_title = 'Diagram of ' + (source_label or stored_prompt or 'your topic')[:80]
        if source_kind == 'prompt':
            fallback_title = diagrams_studio._clean_inline(stored_prompt, 90) or 'Untitled diagram'
        payload = {
            'prompt': prompt, 'diagram_type': opts['diagram_type'], 'preset': opts['preset'],
            'fallback_title': fallback_title, 'stored_prompt': stored_prompt,
            'source_kind': source_kind, 'source_label': source_label, 'source_ref': source_ref,
            'document_id': document_id if source_kind == 'document' else None,
            'thinking': diagrams_studio.thinking_for(),
        }
        if is_cartoon and brief:
            payload['cartoon_question'] = brief['question']
            payload['cartoon_explanation'] = brief['explanation']
        try:
            job = studio_jobs.submit_diagram_generate_job(payload)
        except Exception as e:
            print('[diagrams] queue failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not start diagram generation: ' + str(e)[:200]}); return
        jid = str(job.get('id') or '')
        self._send(202, {'ok': True, 'status': 'pending', 'job_id': jid, 'id': jid})

    def api_diagram_refine(self, diagram_id, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'diagram refine payload must be an object'}); return
        try:
            instruction = diagrams_studio.normalize_source_text(
                data.get('instruction') if 'instruction' in data else data.get('prompt'),
                diagrams_studio.MAX_PROMPT_CHARS,
            )
            if len(instruction) < 2:
                raise ValueError('Describe how you want to refine this diagram.')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        try:
            existing = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] refine lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not existing:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        is_cartoon = diagrams_studio.is_cartoon_diagram(existing)
        if is_cartoon:
            if not pi_available('cartoon'):
                self._send(503, {'ok': False, 'error': 'Cartoon explainer unavailable: Pi binary, prompt, or provider key missing'}); return
        else:
            if not pi_diagrams_available():
                self._send(503, {'ok': False, 'error': 'Diagrams studio unavailable: Pi binary, prompt, or provider key missing'}); return
            if not diagrams_studio.renderer_available():
                self._send(503, {'ok': False, 'error': 'Diagrams renderer unavailable on this server'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        brief = None
        try:
            if is_cartoon:
                brief = diagrams_studio.build_cartoon_refine_brief(
                    title=existing.get('title') or '',
                    original_prompt=existing.get('prompt') or '',
                    instruction=instruction,
                )
                prompt = ''
            else:
                prompt = diagrams_studio.build_refine_prompt(
                    diagram_type=existing['diagram_type'], current_spec=existing.get('spec') or {},
                    preset=existing.get('preset') or 'classic', instruction=instruction,
                )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        except diagrams_studio.DiagramRenderError as e:
            print('[diagrams] refine guide load failed: %s' % str(e)[:300], flush=True)
            self._send(503, {'ok': False, 'error': 'Diagrams studio is not available right now.'}); return
        payload = {
            'diagram_id': int(existing['id']), 'instruction': instruction, 'prompt': prompt,
            'diagram_type': existing['diagram_type'],
            'preset': 'cartoon' if is_cartoon else (existing.get('preset') or 'classic'),
            'fallback_title': existing.get('title') or 'Untitled diagram',
            'thinking': diagrams_studio.thinking_for(),
        }
        if is_cartoon and brief:
            existing_spec = existing.get('spec') if isinstance(existing.get('spec'), dict) else {}
            payload['original_prompt'] = str(existing_spec.get('prompt') or existing.get('prompt') or '')
            payload['cartoon_question'] = brief['question']
            payload['cartoon_explanation'] = brief['explanation']
        try:
            job = studio_jobs.submit_diagram_refine_job(payload)
        except Exception as e:
            print('[diagrams] refine queue failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not start diagram refinement: ' + str(e)[:200]}); return
        jid = str(job.get('id') or '')
        self._send(202, {'ok': True, 'status': 'pending', 'job_id': jid, 'id': jid})

    def api_diagram_update(self, diagram_id, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'diagram update must be an object'}); return
        try:
            existing = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] update lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not existing:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        new_title = None
        new_preset = None
        try:
            if 'title' in data:
                if not isinstance(data.get('title'), str):
                    raise ValueError('title must be a string')
                new_title = diagrams_studio._clean_inline(data.get('title'), diagrams_studio.MAX_TITLE_CHARS)
                if not new_title:
                    raise ValueError('Title cannot be empty.')
            if 'preset' in data:
                new_preset = diagrams_studio.normalize_options(existing['diagram_type'], data.get('preset'))['preset']
                if diagrams_studio.is_cartoon_diagram(existing) and new_preset != 'cartoon':
                    raise ValueError('Cartoon explainers keep the Cartoon visual style.')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        if new_title is None and new_preset is None:
            self._send(200, {'ok': True, 'diagram': existing}); return
        spec = json.loads(json.dumps(existing.get('spec') or {}))
        if not isinstance(spec.get('meta'), dict):
            spec['meta'] = {}
        if new_title is not None:
            spec['meta']['title'] = new_title
        if new_preset is not None:
            spec['meta']['visual_preset'] = new_preset
        try:
            diagrams_studio.validate_and_render(spec)
        except diagrams_studio.DiagramRenderError as e:
            print('[diagrams] update validation failed: %s' % str(e)[:300], flush=True)
            self._send(400, {'ok': False, 'error': 'That update is not valid for this diagram.'}); return
        try:
            updated = history_db.update_diagram(
                diagram_id, title=new_title, preset=new_preset, spec=spec,
            )
        except Exception as e:
            print('[diagrams] update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not updated:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        self._send(200, {'ok': True, 'diagram': updated})

    def api_diagram_delete(self, diagram_id):
        try:
            deleted = history_db.delete_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        self._send(200, {'ok': True, 'deleted': True, 'diagram_id': int(diagram_id)})

    def api_diagram_study(self, diagram_id):
        try:
            diagram = history_db.get_diagram(diagram_id)
        except Exception as e:
            print('[diagrams] study lookup failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not diagram:
            self._send(404, {'ok': False, 'error': 'diagram not found'}); return
        try:
            text = diagrams_studio.build_study_text(diagram)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        raw = text.encode('utf-8')
        sha = hashlib.sha256(raw).hexdigest()
        filename = (str(diagram.get('title') or 'Diagram')[:120].strip() or 'Diagram') + ' (diagram).txt'
        try:
            saved = history_db.save_document(
                filename, 'txt', text, sha256=sha, bytes_len=len(raw), mime='text/plain',
                meta={'format': 'txt', 'diagram_id': int(diagram_id)},
                source='diagram',
            )
        except Exception as e:
            print('[diagrams] study document save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        doc = saved.get('document') or {}
        self._send(200, {'ok': True, 'document': {
            'id': doc.get('id'), 'document_id': doc.get('id'), 'filename': doc.get('filename') or filename,
            'chars': int(doc.get('chars') or len(text)), 'format': 'txt',
            'preview': str(doc.get('preview') or text[:280]),
        }, 'deduped': bool(saved.get('deduped'))})

    def api_insights(self):
        try:
            data = history_db.insights()
        except Exception as e:
            print('[db] insights failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True, **data})

    def api_review_queue(self):
        q = parse_qs(urlparse(self.path).query)
        mode = (q.get('mode') or ['due'])[0]
        kind = (q.get('kind') or [''])[0] or None
        try:
            limit = int((q.get('limit') or ['30'])[0])
        except (TypeError, ValueError):
            limit = 30
        try:
            data = history_db.review_queue(mode=mode, kind=kind, limit=limit)
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)[:220]}); return
        except Exception as e:
            print('[db] review queue failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True, **data})

    def api_review_summary(self):
        try:
            summary = history_db.review_summary()
        except Exception as e:
            print('[db] review summary failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True, 'summary':summary})

    def api_mastery(self):
        try:
            data = history_db.mastery()
        except Exception as e:
            print('[db] mastery failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True, 'mastery':data})

    def api_review_answer(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok':False,'error':'review answer payload must be an object'}); return
        try:
            raw_id = data.get('item_id')
            raw_selected = data.get('selected')
            if (not isinstance(raw_id, int) or isinstance(raw_id, bool) or
                    not isinstance(raw_selected, int) or isinstance(raw_selected, bool)):
                raise ValueError('item_id and selected must be integers')
            item_id, selected = raw_id, raw_selected
            if item_id <= 0:
                raise ValueError('item_id must be positive')
            if selected < 0 or selected > 3:
                raise ValueError('selected must be an integer from 0 to 3')
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            result = history_db.review_quiz_answer(item_id, selected, elapsed_ms=data.get('elapsed_ms', 0),
                                                   confidence=data.get('confidence'),
                                                   hints_used=data.get('hints_used', 0))
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)[:300]}); return
        except Exception as e:
            print('[db] review answer failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok':False,'error':'review item not found'}); return
        body = {'ok':True, **result}
        try:
            origin, updated_path = _review_origin_payload(result, correct=result.get('correct'),
                                                           text=result.get('question') or '')
            body['origin'] = origin
            body['back_to_lesson'] = origin if origin.get('session_id') else None
            if updated_path is not None:
                body['learning_path'] = updated_path
        except Exception as _rev_origin_err:
            print('[review] origin link failed: %r' % (_rev_origin_err,), flush=True)
        summary = review_summary_or_none()
        if summary is not None:
            body['summary'] = summary
        self._send(200, body)

    def api_review_grade(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok':False,'error':'review grade payload must be an object'}); return
        grade = data.get('grade')
        if not isinstance(grade, str) or grade.strip().lower() not in ('again', 'hard', 'good', 'easy'):
            self._send(400, {'ok':False,'error':'grade must be one of again, hard, good, easy'}); return
        try:
            kwargs = {'grade': grade, 'elapsed_ms': data.get('elapsed_ms', 0)}
            raw_item_id = data.get('item_id')
            if raw_item_id is not None:
                if not isinstance(raw_item_id, int) or isinstance(raw_item_id, bool):
                    raise ValueError('item_id must be an integer')
                if raw_item_id <= 0:
                    raise ValueError('item_id must be positive')
                result = history_db.record_flashcard_grade(item_id=raw_item_id, **kwargs)
            else:
                loc = []
                for key in ('message_id', 'block_index', 'card_index'):
                    val = data.get(key)
                    if val is None:
                        raise ValueError('item_id or message_id, block_index and card_index are required')
                    if not isinstance(val, int) or isinstance(val, bool):
                        raise ValueError('%s must be an integer' % key)
                    loc.append(val)
                result = history_db.record_flashcard_grade(
                    message_id=loc[0], block_index=loc[1], card_index=loc[2], **kwargs)
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)[:300]}); return
        except Exception as e:
            print('[db] review grade failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok':False,'error':'flashcard not found'}); return
        body = {'ok':True, 'item_id':result['item']['id'], 'grade':result['grade'], 'is_correct':result['is_correct'],
                'item':result['item']}
        try:
            origin, updated_path = _review_origin_payload(
                result, correct=(str(grade).strip().lower() in ('good', 'easy')),
                text=str(result['item'].get('topic') or ''))
            body['origin'] = origin
            body['back_to_lesson'] = origin if origin.get('session_id') else None
            if updated_path is not None:
                body['learning_path'] = updated_path
        except Exception as _rev_origin_err:
            print('[review] origin link failed: %r' % (_rev_origin_err,), flush=True)
        summary = review_summary_or_none()
        if summary is not None:
            body['summary'] = summary
        self._send(200, body)

    def api_review_known(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'review known payload must be an object'}); return
        raw_id = data.get('item_id')
        if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id <= 0:
            self._send(400, {'ok': False, 'error': 'item_id must be a positive integer'}); return
        try:
            result = history_db.mark_review_item_known(raw_id, elapsed_ms=data.get('elapsed_ms', 0))
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:300]}); return
        except Exception as e:
            print('[db] review known failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok': False, 'error': 'review item not found'}); return
        body = {'ok': True, **result}
        try:
            origin, updated_path = _review_origin_payload(result, correct=True)
            body['origin'] = origin
            body['back_to_lesson'] = origin if origin.get('session_id') else None
            if updated_path is not None:
                body['learning_path'] = updated_path
        except Exception:
            pass
        summary = review_summary_or_none()
        if summary is not None:
            body['summary'] = summary
        self._send(200, body)

    def api_llm_options(self):
        active, options = llm_models.catalog_public()
        self._send(200, {'ok': True, 'active': active, 'options': options})

    def api_llm_select(self, data):
        if not isinstance(data, dict):
            raise ValueError('LLM selection payload must be an object')
        provider = data.get('provider')
        model = data.get('model')
        raw_id = str(data.get('id') or '').strip()
        if raw_id and not provider:
            for entry in llm_models.CATALOG:
                if entry['id'] == raw_id:
                    provider, model = entry['provider'], entry['model']
                    break
        norm = llm_models.normalize(provider, model)
        if not norm:
            raise ValueError('unsupported LLM provider or model')
        sel = llm_models.selection_dict(norm[0], norm[1])
        if not llm_models.provider_available(sel['provider']):
            raise ValueError('%s API key is not configured' % sel['plan'])
        prev = llm_models.active_selection()
        llm_models.set_active(norm[0], norm[1])
        try:
            profile = history_db.update_learner_profile({'prefs': {'llm_provider': norm[0], 'llm_model': norm[1]}})
        except Exception as e:
            print('[llm] selection persist failed: %r' % (e,), flush=True)
            llm_models.set_active(prev['provider'], prev['model'])
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        llm_models.load_from_prefs((profile or {}).get('prefs') or {})
        _evict_warm_all_pods()
        print('[llm] provider=%s model=%s' % (llm_models.active_selection()['provider'], llm_models.active_selection()['model']), flush=True)
        self._send(200, {'ok': True, 'active': llm_models.active_selection(), 'options': llm_models.options(), 'profile': profile})

    def api_profile(self):
        try:
            profile = history_db.get_learner_profile()
            memories = history_db.list_learner_memories()
        except Exception as e:
            print('[db] profile load failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok':True,'profile':profile,'memories':memories})

    def api_profile_save(self, data):
        if not isinstance(data, dict): raise ValueError('profile payload must be an object')
        fields = {}
        identity_present = False
        for key in ('name', 'location', 'profession', 'about'):
            if key in data:
                identity_present = True
                val = data.get(key)
                if val is None: val = ''
                if not isinstance(val, str): raise ValueError('%s must be a string' % key)
                fields[key] = val
        for key in learner_style.STYLE_FIELDS:
            if key in data:
                fields[key] = data.get(key)
        if 'prefs' in data:
            if data.get('prefs') is not None and not isinstance(data.get('prefs'), dict):
                raise ValueError('prefs must be an object')
            fields['prefs'] = data.get('prefs') or {}
        if 'onboarded' in data:
            if not isinstance(data['onboarded'], bool): raise ValueError('onboarded must be a boolean')
            fields['onboarded'] = data['onboarded']
        elif identity_present:
            fields['onboarded'] = True
        if not fields: raise ValueError('no profile fields provided')
        try:
            profile = history_db.update_learner_profile(fields)
            memories = history_db.list_learner_memories()
        except ValueError:
            raise
        except Exception as e:
            print('[db] profile save failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        try:
            llm_models.load_from_prefs((profile or {}).get('prefs') or {})
            _evict_warm_all_pods()
        except Exception as e:
            print('[llm] prefs selection update failed: %r' % (e,), flush=True)
        self._send(200, {'ok':True,'profile':profile,'memories':memories})

    def _memories_response(self, extra=None):
        try:
            memories = history_db.list_learner_memories()
        except Exception as e:
            print('[db] memories load failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        body = {'ok':True, 'memories':memories}
        if extra: body.update(extra)
        self._send(200, body)

    def api_memory_add(self, data):
        if not isinstance(data, dict): raise ValueError('memory payload must be an object')
        if 'text' not in data and 'memory' not in data: raise ValueError('memory text is required')
        raw_text = data.get('text') if 'text' in data else data.get('memory')
        clean_text = history_db._clean_memory_text(raw_text)
        kind = history_db._clean_memory_kind(data.get('kind'), default='fact')
        try:
            row, created = history_db._insert_memory(clean_text, kind=kind, source='manual')
        except ValueError:
            raise
        except Exception as e:
            print('[db] memory add failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._memories_response({'memory': row, 'created': bool(created)})

    def api_memory_update(self, memory_id, data):
        if not isinstance(data, dict): raise ValueError('memory payload must be an object')
        fields = {}
        if 'text' in data: fields['text'] = data.get('text')
        if 'kind' in data: fields['kind'] = data.get('kind')
        if 'paused' in data: fields['paused'] = data.get('paused')
        if not fields: raise ValueError('no memory fields provided')
        try:
            row = history_db.update_learner_memory(memory_id, fields)
        except ValueError:
            raise
        except Exception as e:
            print('[db] memory update failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if row is None:
            self._send(404, {'ok':False,'error':'memory not found'}); return
        self._memories_response({'memory': row})

    def api_memories_delete_all(self):
        try:
            deleted = history_db.delete_all_learner_memories()
        except Exception as e:
            print('[db] memories clear failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'deleted': int(deleted), 'memories': []})

    def api_memory_delete(self, memory_id):
        try:
            deleted = history_db.delete_learner_memory(memory_id)
        except Exception as e:
            print('[db] memory delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok':False,'error':'memory not found'}); return
        self._memories_response({'id': memory_id, 'deleted': True})

    def _writing_selection(self):
        data = history_db.learner_messages(limit=history_db.LEARNER_MESSAGES_LIMIT)
        return writing_coach.select_messages(data.get('messages') or [], total=data.get('total'))

    @staticmethod
    def _writing_payload(selected, review, reviewed_at, cached, extra=None):
        body = {
            'ok': True,
            'messages': selected.get('messages') or [],
            'total_messages': selected.get('total_messages') or 0,
            'has_more': bool(selected.get('has_more')),
            'fingerprint': selected.get('fingerprint') or '',
            'review': review,
            'reviewed_at': reviewed_at,
            'cached': bool(cached),
        }
        if extra:
            body.update(extra)
        return body

    def api_writing_panel(self):
        try:
            selected = self._writing_selection()
            review = None
            reviewed_at = None
            cached = False
            if selected['messages']:
                saved = history_db.get_writing_review(selected['fingerprint'])
                if saved and isinstance(saved.get('result'), dict):
                    review = saved['result']
                    reviewed_at = saved.get('created_at')
                    cached = True
        except Exception as e:
            print('[db] writing panel failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, self._writing_payload(selected, review, reviewed_at, cached))

    def api_writing_analyze(self, data):
        force = (data or {}).get('force', False)
        if not isinstance(force, bool):
            self._send(400, {'ok':False,'error':'force must be a boolean'}); return
        try:
            selected = self._writing_selection()
        except Exception as e:
            print('[db] writing panel failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if not selected['messages']:
            self._send(200, self._writing_payload(selected, None, None, False)); return
        try:
            with WRITING_LOCK:
                saved = None
                if not force:
                    try:
                        saved = history_db.get_writing_review(selected['fingerprint'])
                    except Exception as e:
                        print('[db] writing cache lookup failed: %r' % (e,), flush=True)
                        self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
                if saved and isinstance(saved.get('result'), dict):
                    self._send(200, self._writing_payload(selected, saved['result'], saved.get('created_at'), True))
                    return
                if not pi_writing_available():
                    self._send(503, {'ok':False,'error':'Writing coach unavailable: Pi runtime is not ready.'}); return
                if not _quota_gate_for(self, 'chat_turns', 1):
                    return
                prompt_text = writing_coach.build_prompt(selected['messages'])
                r = run_writing_review(prompt_text)
                try:
                    review = writing_coach.parse_review(r.get('text'), selected['messages'])
                except ValueError as e:
                    print('[writing] unusable review: %s' % (str(e)[:240],), flush=True)
                    self._send(502, {'ok':False,'error':'Writing coach returned an unusable review. Please try again.'}); return
                reviewed_at = time.strftime('%Y-%m-%dT%H:%M:%S')
                saved_ok = False
                try:
                    stored = history_db.save_writing_review(selected['fingerprint'], review, len(selected['messages']))
                    reviewed_at = stored.get('created_at') or reviewed_at
                    saved_ok = True
                except Exception as e:
                    print('[db] save writing review failed: %r' % (e,), flush=True)
                print('[writing] review messages=%d items=%d seconds=%s cached=%s' % (
                    len(selected['messages']), len(review.get('items') or []),
                    round(float(r.get('seconds') or 0), 2), False), flush=True)
                self._send(200, self._writing_payload(selected, review, reviewed_at, False, {
                    'saved': saved_ok,
                    'seconds': round(float(r.get('seconds') or 0), 2),
                    'usage': r.get('usage'),
                }))
        except RuntimeError as e:
            print('[writing] review failed: %s' % (str(e)[:300],), flush=True)
            self._send(502, {'ok':False,'error':'Writing coach failed: ' + str(e)[:220]})
        except Exception as e:
            print('[writing] review failed: %r' % (e,), flush=True)
            self._send(500, {'ok':False,'error':'Writing coach failed: ' + str(e)[:220]})

    # ── Selection toolbar: saved excerpts, decks and inline fast actions ──────
    def api_selections_list(self):
        q = parse_qs(urlparse(self.path).query)
        action = (q.get('action') or [None])[0] or None
        try:
            limit = int((q.get('limit') or ['100'])[0])
        except (TypeError, ValueError):
            limit = 100
        try:
            rows = history_db.list_selections(limit=limit, action=action)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[selections] list failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'selections': rows, 'total': len(rows)})

    def api_selections_save(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'selection payload must be an object'}); return
        action = str(data.get('action') or 'note').strip().lower()
        if action != 'note':
            self._send(400, {'ok': False, 'error': 'Use the selection toolbar for saved flashcards or inline actions.'}); return
        context_in = data.get('context') if isinstance(data.get('context'), dict) else {}
        ctx = {}
        for key in ('context_text', 'diagram_text'):
            val = context_in.get(key)
            if isinstance(val, str) and val.strip():
                ctx[key] = selection_actions._clean_block(val, selection_actions.MAX_CONTEXT_CHARS)
        try:
            sel = selection_actions.normalize_selection({
                'quote': data.get('quote'), 'source': data.get('source') or 'reply',
                'action': 'note', 'session_id': data.get('session_id'),
                'message_id': data.get('message_id', data.get('source_message_id')),
                'block_index': data.get('block_index'), 'block_type': data.get('block_type'),
                'document_id': data.get('document_id'),
            })
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        if sel.get('document_id'):
            try:
                doc_row = history_db.get_document(sel['document_id'], include_text=False)
            except Exception as e:
                print('[selections] document lookup failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            if doc_row is None:
                self._send(400, {'ok': False, 'error': 'source document not found'}); return
            ctx['document_id'] = sel['document_id']
        note = data.get('note', '')
        if note is not None and not isinstance(note, str):
            self._send(400, {'ok': False, 'error': 'note must be a string'}); return
        try:
            saved = history_db.save_selection(
                action='note', source=sel['source'], quote=sel['quote'], note=note or '',
                session_id=sel.get('session_id'), source_message_id=sel.get('message_id'),
                context=ctx, topic=data.get('topic'),
            )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[selections] save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        self._send(200, {'ok': True, 'selection': saved})

    def api_selections_update(self, selection_id, data):
        try:
            updated = history_db.update_selection(selection_id, data)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[selections] update failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if updated is None:
            self._send(404, {'ok': False, 'error': 'selection not found'}); return
        self._send(200, {'ok': True, 'selection': updated})

    def api_selections_delete(self, selection_id):
        try:
            deleted = history_db.delete_selection(selection_id)
        except Exception as e:
            print('[selections] delete failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not deleted:
            self._send(404, {'ok': False, 'error': 'selection not found'}); return
        self._send(200, {'ok': True, 'id': int(selection_id), 'deleted': True})

    def api_selection_action(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'selection action payload must be an object'}); return
        try:
            sel = selection_actions.normalize_selection(data, require_action=True)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        action = sel['action']
        if action not in selection_actions.INLINE_ACTIONS:
            self._send(400, {'ok': False, 'error': 'unsupported selection action'}); return
        if action == 'translate' and len(sel.get('target_language') or '') < 2:
            self._send(400, {'ok': False, 'error': 'target_language is required for translation'}); return
        try:
            stored, doc, context_text, _quote_block, _ref = selection_context_bundle(sel)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        except Exception as e:
            print('[selection] context lookup failed: %r' % (e,), flush=True)
            stored, doc = None, None
            context_text = selection_actions.build_context_text(sel, None, None)
        cache_key_val = None
        if action != 'flashcards':
            active = llm_models.active_selection()
            model_id = '%s/%s' % (active.get('provider') or '', active.get('model') or '')
            cache_key_val = selection_actions.cache_key(sel, context_text, model_id)
            try:
                cached = history_db.get_answer_cache(cache_key_val)
            except Exception as e:
                print('[selection] cache lookup failed: %r' % (e,), flush=True)
                cached = None
            if cached and str(cached.get('reply') or '').strip():
                reply = strip_long_dashes(str(cached.get('reply') or '').strip())
                title = ''
                try:
                    qmeta = json.loads(str(cached.get('question') or '{}'))
                    if isinstance(qmeta, dict):
                        title = str(qmeta.get('title') or '')
                except Exception:
                    title = ''
                self._send(200, {'ok': True, 'action': action, 'title': title or 'Explanation', 'reply': reply,
                                 'text': reply, 'target_language': sel.get('target_language') or '',
                                 'cached': True, 'hits': int(cached.get('hits') or 0)}); return
        if not pi_selection_available():
            self._send(503, {'ok': False, 'error': 'Selection coach unavailable: Pi binary, prompt, or provider key missing'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        prompt = selection_actions.build_action_prompt(sel, context_text)
        try:
            r = run_selection_action(prompt)
        except Exception as e:
            print('[selection] Pi action failed: %r' % (e,), flush=True)
            self._send(502, {'ok': False, 'error': 'Selection coach failed: ' + str(e)[:300]}); return
        try:
            parsed = selection_actions.parse_action_reply(action, (r or {}).get('text') or '',
                                                         target_language=sel.get('target_language') or '')
        except ValueError as e:
            print('[selection] unusable reply action=%s: %s' % (action, str(e)[:200]), flush=True)
            self._send(502, {'ok': False, 'error': 'Selection coach returned an unusable answer. Please try again.'}); return
        seconds = round(float((r or {}).get('seconds') or 0.0), 2)
        if action == 'flashcards':
            topic = parsed.get('topic') or ((stored or {}).get('session_title') or '').strip() or 'Saved selection'
            ctx_store = {'context_text': selection_actions._clean_block(context_text, 4000)}
            for k in ('block_index', 'block_type', 'document_id', 'target_language'):
                if sel.get(k) not in (None, ''):
                    ctx_store[k] = sel[k]
            try:
                saved = history_db.save_selection(
                    action='flashcards', source=sel['source'], quote=sel['quote'],
                    session_id=sel.get('session_id'), source_message_id=sel.get('message_id'),
                    context=ctx_store,
                    result={'title': parsed['title'], 'topic': parsed['topic'], 'cards': parsed['cards']},
                    topic=topic,
                )
            except ValueError as e:
                self._send(400, {'ok': False, 'error': str(e)[:220]}); return
            except Exception as e:
                print('[selection] deck save failed: %r' % (e,), flush=True)
                self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
            self._send(200, {'ok': True, 'action': 'flashcards', 'title': parsed['title'], 'topic': parsed['topic'],
                             'cards': parsed['cards'], 'reply': parsed['title'], 'text': parsed['title'],
                             'selection': saved, 'review_items': saved.get('review_items') or [],
                             'seconds': seconds, 'cached': False}); return
        text = parsed['text']
        title = parsed['title']
        if cache_key_val:
            try:
                history_db.put_answer_cache(
                    cache_key_val, session_id=sel.get('session_id'),
                    question=json.dumps({'title': title, 'action': action,
                                         'target_language': sel.get('target_language') or ''}, ensure_ascii=False),
                    reply=text, blocks=[{'type': 'selection_result', 'title': title, 'action': action}],
                    reasoning_effort='auto')
            except Exception as e:
                print('[selection] cache store failed: %r' % (e,), flush=True)
        self._send(200, {'ok': True, 'action': action, 'title': title, 'reply': text, 'text': text,
                         'target_language': sel.get('target_language') or '', 'cached': False, 'seconds': seconds})

    def api_whiteboard_check(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'whiteboard payload must be an object'}); return
        raw_b64 = data.get('image_b64')
        if not isinstance(raw_b64, str) or not raw_b64.strip():
            self._send(400, {'ok': False, 'error': 'whiteboard image is required'}); return
        if raw_b64.startswith('data:'):
            raw_b64 = raw_b64.split(',', 1)[-1]
        raw_b64 = ''.join(raw_b64.split())
        max_bytes = 8 * 1024 * 1024
        if len(raw_b64) > int(max_bytes * 4 / 3) + 1024:
            self._send(413, {'ok': False, 'error': 'That whiteboard image is too large.'}); return
        try:
            raw = base64.b64decode(raw_b64, validate=True)
        except Exception:
            self._send(400, {'ok': False, 'error': 'whiteboard image must be valid base64'}); return
        if not raw:
            self._send(400, {'ok': False, 'error': 'whiteboard image is empty'}); return
        if len(raw) > max_bytes:
            self._send(413, {'ok': False, 'error': 'That whiteboard image is too large.'}); return
        is_png = raw.startswith(b'\x89PNG\r\n\x1a\n')
        is_jpeg = raw.startswith(b'\xff\xd8\xff')
        is_webp = len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP'
        if not (is_png or is_jpeg or is_webp):
            self._send(400, {'ok': False, 'error': 'Send a PNG or JPG image of the whiteboard.'}); return
        if not pi_whiteboard_available():
            self._send(503, {'ok': False, 'error': 'Whiteboard coach unavailable: Pi binary, prompt, or provider key missing'}); return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        import file_ingest
        try:
            extracted = file_ingest.extract_text(
                'whiteboard.png' if is_png else 'whiteboard.jpg', 'image/png' if is_png else 'image/jpeg',
                raw, max_bytes=max_bytes, max_chars=whiteboard_coach.MAX_WORKING_CHARS,
            )
        except Exception as e:
            print('[whiteboard] OCR failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not read the whiteboard image right now.'}); return
        if not extracted.get('ok'):
            err_code = str(extracted.get('error_code') or '')
            if err_code == 'no_text':
                msg = 'I could not read any writing on the whiteboard. Write your steps clearly and try again.'
            else:
                msg = str(extracted.get('error') or 'Could not read the whiteboard image.')
            self._send(413 if err_code == 'too_large' else 400, {'ok': False, 'error': msg[:240], 'error_code': err_code}); return
        working = str(extracted.get('text') or '')
        meta = extracted.get('meta') if isinstance(extracted.get('meta'), dict) else {}
        subject = whiteboard_coach.normalize_subject(data.get('subject'))
        question = whiteboard_coach.clean_question(data.get('question'))
        try:
            prompt = whiteboard_coach.build_prompt(
                working, subject=subject, question=question, ocr_confidence=meta.get('ocr_confidence')
            )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:220]}); return
        try:
            r = run_whiteboard_coach(prompt)
        except Exception as e:
            print('[whiteboard] Pi check failed: %r' % (e,), flush=True)
            self._send(502, {'ok': False, 'error': 'Whiteboard coach failed: ' + str(e)[:300]}); return
        feedback = whiteboard_coach.clean_feedback((r or {}).get('text') or '')
        if not feedback:
            self._send(502, {'ok': False, 'error': 'Whiteboard coach returned an empty answer. Please try again.'}); return
        self._send(200, {
            'ok': True,
            'feedback': feedback,
            'subject': subject,
            'extracted_chars': len(working),
            'ocr_confidence': meta.get('ocr_confidence'),
            'seconds': round(float((r or {}).get('seconds') or 0.0), 2),
        })

    def api_session_detail(self):
        try:
            sid = self._session_id_from_path()
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            data = history_db.get_session_with_messages(sid)
        except Exception as e:
            print('[db] load session failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if data is None:
            self._send(404, {'ok':False,'error':'chat not found'}); return
        persona = 'default'
        goal_space = None
        learning_path = None
        learning_paths_archive = []
        try:
            meta_row = history_db.get_session_meta(sid) or {}
            meta = meta_row.get('metadata') if isinstance(meta_row.get('metadata'), dict) else {}
            learning_path = keep_learning.normalize_path(meta.get('learning_path'))
            learning_paths_archive = keep_learning.normalize_archive(meta.get('learning_paths_archive'))
            raw_persona = meta.get('persona')
            if raw_persona:
                try: persona = learner_style.clean_persona(raw_persona)
                except ValueError: persona = 'default'
            sess_obj = data.get('session') or {}
            gid = sess_obj.get('goal_space_id') if isinstance(sess_obj, dict) else None
            if gid:
                gs = history_db.get_goal_space(gid)
                if gs:
                    goal_space = gs
        except Exception:
            pass
        session_docs = []
        try:
            session_docs = history_db.list_session_documents(sid)
        except Exception:
            session_docs = []
        messages = data['messages']
        try:
            _qs = parse_qs(urlparse(self.path).query)
            wants_redact = str((_qs.get('redact') or [''])[0] or '').strip().lower() in ('1', 'true', 'yes')
        except Exception:
            wants_redact = False
        if wants_redact and isinstance(messages, list):
            import code_verify

            safe_msgs = []
            for m in messages:
                if not isinstance(m, dict):
                    safe_msgs.append(m)
                    continue
                mc = dict(m)
                if mc.get('role') == 'assistant':
                    if isinstance(mc.get('quiz'), dict) and mc.get('quiz_answer') is None:
                        qc = dict(mc['quiz'])
                        qc.pop('answer', None)
                        qc.pop('explanation', None)
                        mc['quiz'] = qc
                    if isinstance(mc.get('blocks'), list):
                        mc['blocks'] = code_verify.project_blocks(mc['blocks'], mc.get('code_reviews'))
                safe_msgs.append(mc)
            messages = safe_msgs
        self._send(200, {'ok':True,'session':data['session'],'messages':messages,
                         'persona':persona,'goal_space':goal_space,'documents':session_docs,
                         'learning_path':learning_path,'learning_paths_archive':learning_paths_archive})
    def api_session_delete(self):
        try:
            sid = self._session_id_from_path()
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            deleted = history_db.delete_session(sid)
        except Exception as e:
            print('[db] delete session failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        with SESS_LOCK:
            sessions.pop(_tkey(sid), None)
        try:
            delete_pi_session(sid)
        except Exception:
            pass
        if not deleted:
            self._send(404, {'ok':False,'error':'chat not found'}); return
        print('[history] deleted session=%s' % sid, flush=True)
        self._send(200, {'ok':True,'id':sid,'deleted':True})
    def api_session_rename(self, data):
        try:
            sid = self._session_id_from_path()
            title = strip_long_dashes(str((data or {}).get('title') or '').strip())
            if not title:
                raise ValueError('title is required')
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            row = history_db.rename_session(sid, title)
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        except Exception as e:
            print('[db] rename session failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if row is None:
            self._send(404, {'ok':False,'error':'chat not found'}); return
        self._send(200, {'ok':True,'session':row})
    def api_quiz_answer(self, data):
        try:
            sid = str((data or {}).get('session_id') or '').strip()
            if not sid:
                raise ValueError('session_id is required')
            try:
                mid = int((data or {}).get('message_id'))
            except Exception:
                raise ValueError('message_id must be an integer')
            answer = (data or {}).get('answer')
            if isinstance(answer, bool) or not isinstance(answer, int) or answer < 0 or answer > 3:
                raise ValueError('answer must be an integer from 0 to 3')
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            result = history_db.record_quiz_answer(sid, mid, answer, elapsed_ms=(data or {}).get('elapsed_ms', 0),
                                                   confidence=(data or {}).get('confidence'),
                                                   hints_used=(data or {}).get('hints_used', 0))
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        except Exception as e:
            print('[db] record quiz answer failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok':False,'error':'quiz message not found'}); return
        note = quiz_attempt_note(result)
        if note:
            queue_pending_note(sid, note)
        body = {'ok':True,'session_id':sid,'message_id':mid,'answer':answer}
        if result.get('item') is not None:
            item = result['item']
            body.update({
                'correct': result.get('correct'),
                'correct_answer': result.get('correct_answer'),
                'first_attempt': result.get('first_attempt'),
                'first_answer': result.get('first_answer'),
                'attempts': result.get('attempts'),
                'item_id': item.get('id'),
                'due_at': item.get('due_at'),
                'interval_days': item.get('interval_days'),
                'status': item.get('status'),
                'last_grade': item.get('last_grade'),
                'explanation': result.get('explanation') or '',
                'selected_text': result.get('selected_text') or '',
                'correct_text': result.get('correct_text') or '',
                'confidence': result.get('confidence'),
                'hints_used': result.get('hints_used') or 0,
            })
        if result.get('correct') is not None:
            item_info = result.get('item') if isinstance(result.get('item'), dict) else {}
            updated_path = _record_learning_path_assessment(
                sid, correct=bool(result.get('correct')),
                text=str(item_info.get('prompt') or ''),
                topic_hint=str(item_info.get('topic') or ''),
            )
            if updated_path is not None:
                body['learning_path'] = updated_path
            try:
                chat_learning.record_quiz_outcome(sid, str(item_info.get('topic') or ''), bool(result.get('correct')))
            except Exception:
                pass
        summary = review_summary_or_none()
        if summary is not None:
            body['review_summary'] = summary
        self._send(200, body)

    def api_session_learning_path(self, data, sid=None):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'learning path payload must be an object'}); return
        sid = str(sid or data.get('session_id') or '').strip()
        if not sid or not re.fullmatch(r'[A-Za-z0-9_-]{4,80}', sid):
            self._send(400, {'ok': False, 'error': 'invalid session_id'}); return
        action = str(data.get('action') or '').strip().lower()
        try:
            meta_row = history_db.get_session_meta(sid)
        except Exception as e:
            print('[db] learning path load failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if not meta_row:
            self._send(404, {'ok': False, 'error': 'chat not found'}); return
        meta = meta_row.get('metadata') if isinstance(meta_row.get('metadata'), dict) else {}
        cur_path = keep_learning.normalize_path(meta.get('learning_path'))
        cur_arch = keep_learning.normalize_archive(meta.get('learning_paths_archive'))
        try:
            next_path, next_arch = keep_learning.apply_user_action(cur_path, cur_arch, action, data)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)[:240]}); return
        meta_upd = {}
        if next_path is not None:
            meta_upd['learning_path'] = next_path
        meta_upd['learning_paths_archive'] = next_arch
        try:
            history_db.update_session_meta(sid, meta_upd)
        except Exception as e:
            print('[db] learning path save failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        with SESS_LOCK:
            live = sessions.get(_tkey(sid))
            if live is not None:
                live['learning_path'] = next_path
                live['learning_paths_archive'] = next_arch
        fu_list, fu_items = keep_learning.ensure_path_followups([], next_path) if next_path is not None else ([], [])
        companion_ptr = {}
        try:
            companion_ptr = companion._path_pointer(next_path, session_id=sid) if next_path is not None else {}
            companion.sync_last_session(sid, path=next_path)
        except Exception:
            companion_ptr = {}
        self._send(200, {
            'ok': True, 'session_id': sid,
            'learning_path': next_path, 'learning_paths_archive': next_arch,
            'followups': fu_list, 'followup_items': fu_items,
            'companion_path': companion_ptr,
            'companion': companion.build_snapshot(sid),
        })
    def api_quiz_confidence(self, data):
        try:
            if not isinstance(data, dict):
                raise ValueError('quiz confidence payload must be an object')
            sid = str(data.get('session_id') or '').strip()
            if not sid:
                raise ValueError('session_id is required')
            mid_raw = data.get('message_id')
            if isinstance(mid_raw, bool):
                raise ValueError('message_id must be an integer')
            try:
                mid = int(mid_raw)
            except (TypeError, ValueError):
                raise ValueError('message_id must be an integer')
            confidence = data.get('confidence')
            if confidence is not None:
                if isinstance(confidence, bool) or not isinstance(confidence, str):
                    raise ValueError('confidence must be sure, unsure or guess')
                raw = confidence.strip()
                if raw and remediation.clean_confidence(raw) is None:
                    raise ValueError('confidence must be sure, unsure or guess')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        try:
            result = history_db.set_quiz_confidence(sid, mid, confidence)
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        except Exception as e:
            print('[db] set quiz confidence failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if result is None:
            self._send(404, {'ok': False, 'error': 'quiz not found'}); return
        body = {'ok': True, 'session_id': sid, 'message_id': mid, 'confidence': result.get('confidence')}
        item = result.get('item')
        if item is not None:
            body.update({'item_id': item.get('id'), 'last_confidence': item.get('last_confidence')})
        summary = review_summary_or_none()
        if summary is not None:
            body['review_summary'] = summary
        self._send(200, body)
    def api_code_review(self, data):
        try:
            body = data if isinstance(data, dict) else {}
            sid = str(body.get('session_id') or '').strip()
            if not sid or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', sid):
                raise ValueError('invalid session_id')
            if isinstance(body.get('message_id'), bool) or isinstance(body.get('block_index'), bool):
                raise ValueError('message_id and block_index must be integers')
            try:
                mid = int(body.get('message_id'))
                bidx = int(body.get('block_index', 0))
            except (TypeError, ValueError):
                raise ValueError('message_id and block_index must be integers')
            if bidx < 0:
                raise ValueError('block_index must be 0 or greater')
            action = str(body.get('action') or 'check').strip().lower()
            if action not in ('check', 'fix', 'reveal', 'report'):
                raise ValueError('action must be check, fix, reveal or report')
            marked = body.get('marked', [])
            if marked is None:
                marked = []
            if not isinstance(marked, list):
                raise ValueError('marked must be an array of line numbers')
            explanation = body.get('explanation', '')
            if explanation is None:
                explanation = ''
            if not isinstance(explanation, str):
                raise ValueError('explanation must be text')
            if len(explanation) > 4000:
                raise ValueError('explanation is too long')
            verdict_choice = body.get('verdict_choice')
            if verdict_choice is not None and not isinstance(verdict_choice, str):
                raise ValueError('verdict_choice must be text')
            if isinstance(verdict_choice, str) and len(verdict_choice) > 30:
                raise ValueError('verdict_choice is too long')
            vc_norm = str(verdict_choice or '').strip().lower()
            if action == 'check' and vc_norm:
                if vc_norm in ('unsure', 'not_sure', 'not sure'):
                    raise ValueError('choose Looks right or Has a bug before checking')
                if vc_norm not in ('sound', 'right', 'looks_right', 'looks right', 'buggy', 'bug', 'has_a_bug', 'has a bug'):
                    raise ValueError('verdict_choice must be sound or buggy')
            confidence = body.get('confidence', '')
            if confidence is None:
                confidence = ''
            if not isinstance(confidence, str) or len(confidence) > 20:
                raise ValueError('confidence must be text')
            help_raw = body.get('help')
            help_clean = None
            if help_raw is not None:
                if not isinstance(help_raw, dict):
                    raise ValueError('help must be an object')
                help_clean = {'hint_used': help_raw.get('hint_used') is True}
                if help_raw.get('fix_hint_rung') is not None:
                    if isinstance(help_raw.get('fix_hint_rung'), bool):
                        raise ValueError('fix_hint_rung must be an integer')
                    try:
                        help_clean['fix_hint_rung'] = max(0, min(3, int(help_raw.get('fix_hint_rung'))))
                    except (TypeError, ValueError):
                        raise ValueError('fix_hint_rung must be an integer')
            fix_mode = body.get('fix_mode', '')
            if fix_mode is None:
                fix_mode = ''
            if not isinstance(fix_mode, str) or len(fix_mode) > 12:
                raise ValueError('fix_mode must be text')
            fix_choice = body.get('fix_choice')
            if fix_choice is not None and (not isinstance(fix_choice, str) or len(fix_choice) > 4):
                raise ValueError('fix_choice must be an option id')
            fix_input = body.get('fix_input', '')
            if fix_input is None:
                fix_input = ''
            if not isinstance(fix_input, str) or len(fix_input) > 4000:
                raise ValueError('fix_input must be text under 4000 characters')
            fix_explanation = body.get('fix_explanation', '')
            if fix_explanation is None:
                fix_explanation = ''
            if not isinstance(fix_explanation, str) or len(fix_explanation) > 2000:
                raise ValueError('fix_explanation must be text under 2000 characters')
            report_kind = body.get('report_kind', '')
            if report_kind is None:
                report_kind = ''
            if not isinstance(report_kind, str) or len(report_kind) > 24:
                raise ValueError('report_kind must be text')
            report_note = body.get('report_note', '')
            if report_note is None:
                report_note = ''
            if not isinstance(report_note, str) or len(report_note) > 600:
                raise ValueError('report_note must be text')
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        try:
            saved = history_db.save_code_review(
                sid, mid, bidx, marked=marked, explanation=explanation, action=action,
                verdict_choice=verdict_choice, confidence=confidence, help=help_clean,
                fix_mode=fix_mode, fix_choice=fix_choice, fix_input=fix_input,
                fix_explanation=fix_explanation, report_kind=report_kind, report_note=report_note,
            )
        except ValueError as e:
            self._send(400, {'ok': False, 'error': str(e)}); return
        except Exception as e:
            print('[db] save code review failed: %r' % (e,), flush=True)
            self._send(503, {'ok': False, 'error': 'History database unavailable: ' + str(e)[:220]}); return
        if saved is None:
            self._send(404, {'ok': False, 'error': 'code review not found'}); return
        meta = saved.pop('result_meta', None) if isinstance(saved, dict) else None
        if meta and sid:
            try:
                import chat_learning as _cl
                import code_verify as _cv
                _st = _cl.get_state(sid)
                _st['verify'] = _cv.record_family_outcome(_st.get('verify'), meta)
                _cl.save_state(sid, _st)
            except Exception:
                pass
        self._send(200, {'ok': True, 'session_id': sid, **saved})
    def api_message_edit(self, data):
        try:
            sid = str((data or {}).get('session_id') or '').strip()
            if not sid or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', sid):
                raise ValueError('invalid session_id')
            try:
                mid = int((data or {}).get('message_id'))
            except (TypeError, ValueError):
                raise ValueError('message_id must be an integer')
            text = strip_long_dashes(str((data or {}).get('text') or '')).strip()
            if not text:
                raise ValueError('message cannot be empty')
            if len(text) > 20000:
                raise ValueError('message is too long')
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        try:
            _old_msg = None
            try:
                _old_msg = history_db.get_user_message_for_edit(sid, mid)
            except Exception:
                _old_msg = None
            saved = history_db.update_user_message_text(sid, mid, text)
            if _old_msg and _old_msg.get('dictation') and str(_old_msg.get('content') or '') != text:
                try:
                    _learned = history_db.learn_dictation_corrections(_old_msg.get('content') or '', text)
                    if _learned:
                        print('[dictation] learned %d correction(s) session=%s' % (len(_learned), sid), flush=True)
                except Exception as _le:
                    print('[dictation] learn failed session=%s: %r' % (sid, _le), flush=True)
        except ValueError as e:
            self._send(400, {'ok':False,'error':str(e)}); return
        except Exception as e:
            print('[db] edit message failed: %r' % (e,), flush=True)
            self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
        if saved is None:
            self._send(404, {'ok':False,'error':'learner message not found'}); return
        try:
            with SESS_LOCK:
                sess = sessions.get(_tkey(sid))
                if sess is not None:
                    sess['turn'] = max(int(sess.get('turn', 0) or 0), int(saved.get('turn_index') or 0))
            delete_pi_session(sid)
        except Exception as e:
            print('[edit] Pi session refresh failed session=%s: %r' % (sid, e), flush=True)
        print('[edit] saved session=%s message=%s turn=%s chars=%d' % (sid, mid, saved.get('turn_index'), len(text)), flush=True)
        self._send(200, {'ok':True,'session_id':sid,'message_id':mid,'turn_index':saved.get('turn_index'),'text':text,'title':saved.get('title')})
    def _listen_id(self):
        q = parse_qs(urlparse(self.path).query)
        lid = (q.get('id') or [''])[0].strip()
        if not re.fullmatch(r'[a-f0-9]{8,64}', lid):
            raise ValueError('invalid listening stream id')
        return lid
    def api_listen_start(self):
        if not _quota_gate_for(self, 'asr_calls', 1):
            return
        try:
            _lq = parse_qs(urlparse(getattr(self, 'path', '') or '').query)
            _llang = (_lq.get('language') or _lq.get('lang') or [''])[0].strip() or None
            item = start_live_listen(language=_llang)
        except local_asr.AsrError as e:
            self._send(503, {'ok': False, 'error': str(e)[:240]}); return
        self._send(200, {'ok': True, 'id': item['id'], 'sample_rate': 16000, 'format': 'f32le',
                         'language': item.get('language')})
    def api_listen_chunk(self, raw):
        lid = self._listen_id()
        if not raw:
            self._send(200, {'ok': True, 'id': lid, 'committed': '', 'tentative': '', 'text': '', 'empty': True}); return
        if len(raw) % 4: raise ValueError('PCM chunk must be float32 little-endian')
        if len(raw) > LISTEN_MAX_SAMPLES_PER_CHUNK * 4: raise ValueError('PCM chunk too long')
        pcm = np.frombuffer(raw, dtype='<f4').astype('float32', copy=True)
        if pcm.size == 0: raise ValueError('empty PCM chunk')
        if not np.all(np.isfinite(pcm)): raise ValueError('PCM chunk contains non-finite samples')
        q = parse_qs(urlparse(self.path).query)
        skip_interim = (q.get('final') or [''])[0].strip().lower() in ('1', 'true', 'yes')
        out = feed_live_listen(lid, pcm, skip_interim=skip_interim)
        if out is None:
            self._send(404, {'ok': False, 'error': 'listening stream not found or closed'}); return
        self._send(200, {'ok': True, 'id': lid, **out})
    def api_listen_end(self):
        lid = self._listen_id()
        out = end_live_listen(lid)
        if out is None:
            self._send(404, {'ok': False, 'error': 'listening stream not found or closed'}); return
        self._send(200, {'ok': True, **out})
    def api_listen_cancel(self):
        lid = self._listen_id()
        did = cancel_live_listen(lid)
        self._send(200, {'ok': True, 'id': lid, 'cancelled': bool(did)})
    def api_chat_cancel(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'cancel payload must be an object'}); return
        turn_id = data.get('turn_id')
        if not isinstance(turn_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', turn_id.strip()):
            self._send(400, {'ok': False, 'error': 'turn_id is required'}); return
        key = turn_id.strip()
        tk = _tkey(key)
        eta_cancelled = False
        try:
            from eta.workflows.chat_turn import cancel_chat_turn_job
            _eta_job = cancel_chat_turn_job(key, schema_name=tenant.current_schema())
            if _eta_job is not None:
                eta_cancelled = bool(
                    _eta_job.status.value == "cancelled" or bool(_eta_job.cancel_requested)
                )
        except Exception as _eta_cancel_err:
            print('[chat] ETA cancel lookup failed turn=%s: %r' % (key, _eta_cancel_err), flush=True)
        with CHAT_CANCEL_LOCK:
            ev = active_chat_cancels.get(tk)
        if ev is not None:
            ev.set()
            print('[chat] cancel requested turn=%s' % key, flush=True)
            self._send(200, {'ok': True, 'cancelled': True, 'turn_id': key, 'eta_cancelled': eta_cancelled})
            return
        try:
            import runtime_state
            if runtime_state.enabled():
                runtime_state.broadcast_chat_cancel(tk)
                print('[chat] cross-pod cancel broadcast turn=%s' % key, flush=True)
                self._send(200, {'ok': True, 'cancelled': True, 'turn_id': key,
                                 'broadcast': True, 'eta_cancelled': eta_cancelled}); return
        except Exception:
            pass
        print('[chat] cancel requested turn=%s eta=%s' % (key, eta_cancelled), flush=True)
        self._send(200, {'ok': True, 'cancelled': bool(eta_cancelled), 'turn_id': key,
                         'eta_cancelled': eta_cancelled})

    def api_diagram_job_cancel(self, data):
        if not isinstance(data, dict):
            self._send(400, {'ok': False, 'error': 'cancel payload must be an object'}); return
        jid = str(data.get('id') or '').strip()
        if not re.fullmatch(r'[a-fA-F0-9-]{4,64}', jid):
            self._send(400, {'ok': False, 'error': 'invalid diagram job id'}); return
        try:
            res = studio_jobs.cancel_diagram_job(jid)
        except Exception as e:
            print('[pi] job cancel failed id=%s: %r' % (jid, e), flush=True)
            self._send(503, {'ok': False, 'error': 'Could not cancel that diagram job right now.'}); return
        if res is None:
            self._send(404, {'ok': False, 'error': 'diagram job not found'}); return
        if res.get('cancelled'):
            print('[pi] job %s cancel requested' % jid, flush=True)
            self._send(200, {'ok': True, 'cancelled': True, 'id': jid}); return
        self._send(200, {'ok': True, 'cancelled': False, 'status': res.get('status') or 'failed'})

    def api_ready(self):
        if is_draining():
            self._send(503, {'ok': False, 'ready': False, 'draining': True})
            return
        try:
            _prune_listen_streams()
        except Exception:
            pass
        snap = readiness_snapshot()
        if google_auth.enabled() and self._current_user() is None:
            ready = bool(snap.get('ready'))
            snap = {'ok': ready, 'ready': ready, 'auth_required': True}
        self._send(200 if snap.get('ready') else 503, snap)

    def api_progress(self):
        q = parse_qs(urlparse(self.path).query)
        tid = (q.get('id') or [''])[0].strip()
        tk = _tkey(tid)
        now = time.time()
        with PROGRESS_LOCK:
            _prune_progress(now)
            p = progress_jobs.get(tk)
            if p is not None and not p.get('done'):
                # An actively polled turn stays visible for its whole duration, even
                # while the model is quiet before its first streamed token.
                p['updated'] = now
            snap = dict(p) if p else None
        if snap is None:
            try:
                import runtime_state
                if runtime_state.enabled():
                    snap = runtime_state.get_progress(tk)
            except Exception:
                snap = None
        if snap is None:
            self._send(404, {'ok': False, 'error': 'turn trace not found or expired'}); return
        out = {'ok': True, 'id': snap['id'], 'phase': snap.get('phase') or 'starting',
               'thinking': snap.get('thinking') or '', 'thinking_chars': snap.get('thinking_chars', 0),
               'answer_chars': snap.get('answer_chars', 0), 'events': snap.get('events', 0),
               'elapsed': round(max(0.0, now - snap.get('started', now)), 2),
               'done': bool(snap.get('done'))}
        if snap.get('effort'):
            out['effort'] = snap['effort']
            out['reasoning_why'] = snap.get('reasoning_why') or ''
            out['reasoning_mode'] = snap.get('reasoning_mode') or 'auto'
        if snap.get('error'):
            out['error'] = snap['error']
        self._send(200, out)

    def api_diagram_job(self):
        q = parse_qs(urlparse(self.path).query)
        jid = (q.get('id') or [''])[0].strip()
        if not re.fullmatch(r'[a-fA-F0-9-]{4,64}', jid):
            self._send(404, {'ok': False, 'error': 'diagram job not found or expired'}); return
        try:
            snap = studio_jobs.diagram_job_view(jid)
        except Exception as e:
            print('[pi] diagram job lookup failed id=%s: %r' % (jid, e), flush=True)
            self._send(503, {'ok': False, 'error': 'Diagram job status is unavailable right now.'}); return
        if snap is None:
            self._send(404, {'ok': False, 'error': 'diagram job not found or expired'}); return
        self._send(200, {'ok': True, 'id': snap['id'], 'status': snap['status'], 'diagram': snap.get('diagram'),
                         'engine': snap.get('engine'), 'error': snap.get('error'), 'elapsed': snap.get('elapsed'),
                         'usage': snap.get('usage'), 'cache': snap.get('cache')})

    def _send_chat_replay(self, replay, sid, data):
        if not isinstance(replay, dict):
            return False
        rid = int(replay.get('assistant_message_id') or 0)
        items = replay.get('review_items')
        if not isinstance(items, list) and rid > 0:
            try:
                items = history_db.review_items_for_message(rid, session_id=sid)
            except Exception:
                items = []
        quiz = replay.get('quiz')
        try:
            _replay_cites = source_ingest.get_citations(rid) if rid > 0 else []
        except Exception:
            _replay_cites = []
        _replay_lp = None
        _replay_arch = []
        try:
            _rmeta = (history_db.get_session_meta(sid) or {}).get('metadata') or {}
            _replay_lp = keep_learning.normalize_path(_rmeta.get('learning_path'))
            _replay_arch = keep_learning.normalize_archive(_rmeta.get('learning_paths_archive'))
        except Exception:
            pass
        _replay_fu = replay.get('followups') or []
        _replay_fu_items = []
        if _replay_lp is not None:
            _replay_fu, _replay_fu_items = keep_learning.ensure_path_followups(_replay_fu, _replay_lp)
        _replay_blocks = replay.get('blocks') or []
        try:
            import code_verify as _cv_replay
            _replay_blocks = _cv_replay.project_blocks(_replay_blocks, replay.get('code_reviews') or {})
        except Exception:
            _replay_blocks = replay.get('blocks') or []
        self._send(200, {
            'ok': True, 'replay': True, 'session_id': sid, 'transcript': replay.get('transcript') or '',
            'reply': replay.get('reply') or '', 'quiz': quiz, 'diagram': replay.get('diagram'),
            'diagram_engine': replay.get('diagram_engine'), 'diagram_job': None, 'visual_guard': [],
            'diagram_recovery': False, 'audio_b64': None, 'tts_error': None,
            'voice_speed': clean_voice_speed(data.get('voice_speed', VOICE_SPEED_DEFAULT)),
            'reasoning_effort': replay.get('reasoning_effort') or 'auto', 'reasoning_why': '', 'reasoning_mode': 'auto',
            'cache': {'hit': False, 'stored': False}, 'llm_runner': replay.get('llm_runner') or 'pi',
            'sources': replay.get('sources') or [], 'blocks': _replay_blocks,
            'followups': _replay_fu, 'followup_items': _replay_fu_items,
            'learning_path': _replay_lp, 'learning_paths_archive': _replay_arch, 'tools_used': [],
            'review_items': items or [], 'compactions': [], 'dictation': replay.get('dictation'), 'memory': None,
            'speech_timing': None, 'answer_cache': {'hit': False, 'stored': False},
            'tts_streamed': False, 'tts_chunks': 0, 'voice': speech_packs.DEFAULT_VOICE,
            'voice_language': speech_packs.DEFAULT_LANG, 'voice_fallback': False,
            'overflow_retry': False, 'edited': False, 'edited_message_id': None,
            'regenerated': False, 'regenerated_message_id': None, 'preset': None, 'persona': None,
            'goal_space_id': replay.get('goal_space_id'), 'attachments': replay.get('attachments') or [],
            'document_ids': [], 'inherited_document_ids': [], 'citations': _replay_cites, 'context_refs': [],
            'assistant_message_id': int(replay.get('assistant_message_id') or 0) or None,
            'user_message_id': int(replay.get('user_message_id') or 0) or None,
            'session_title': replay.get('session_title') or replay.get('title') or '',
            'practice_states': replay.get('practice_states') or {},
            'code_reviews': replay.get('code_reviews') or {},
            'quiz_answer': replay.get('quiz_answer'),
            'message_count': replay.get('message_count'),
            'timings': {'asr_sec': 0.0, 'llm_sec': 0.0, 'llm_first_sec': None, 'diagram_sec': 0.0, 'tts_sec': 0.0, 'total_sec': 0.0},
            'usage': replay.get('usage') if isinstance(replay.get('usage'), dict) else {},
        })
        return True

    def api_chat(self, data):
        t0 = time.time()
        if not isinstance(data, dict):
            raise ValueError('request body must be a JSON object')
        for _field in ('session_id', 'text', 'mime', 'audio_b64', 'turn_id', 'persona'):
            if data.get(_field) is not None and not isinstance(data.get(_field), str):
                raise ValueError(_field + ' must be a string')
        sid = (data.get('session_id') or '').strip() or uuid.uuid4().hex
        if not re.fullmatch(r'[A-Za-z0-9_-]{4,80}', sid):
            raise ValueError('session_id must be 4 to 80 letters, digits, hyphens or underscores')
        raw_turn_id = data.get('turn_id')
        turn_id_key = raw_turn_id.strip() if isinstance(raw_turn_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,96}', raw_turn_id.strip()) else ''
        replay_allowed = bool(turn_id_key and (data.get('session_id') or '').strip()
                              and data.get('edit_message_id') is None and data.get('regenerate_message_id') is None)
        selection = None
        if data.get('selection') is not None:
            if data.get('regenerate_message_id') is not None or data.get('edit_message_id') is not None:
                raise ValueError('selection cannot be combined with edit or regenerate')
            selection = selection_actions.normalize_selection(data.get('selection'))
            if selection.get('session_id') and selection.get('session_id') != sid:
                raise ValueError('selection belongs to a different chat')
            selection['session_id'] = sid
        if replay_allowed:
            try:
                _replay = history_db.get_turn_replay(sid, turn_id_key)
            except Exception as _replay_err:
                print('[replay] lookup failed session=%s: %r' % (sid, _replay_err), flush=True)
                _replay = None
            if _replay:
                self._send_chat_replay(_replay, sid, data)
                return
        if not _quota_gate_for(self, 'chat_turns', 1):
            return
        edit_target = None
        regen_target = None
        regen_preset = ''
        if data.get('regenerate_message_id') is not None:
            if data.get('edit_message_id') is not None:
                raise ValueError('regenerate_message_id cannot be combined with edit_message_id')
            try:
                regen_mid = int(data.get('regenerate_message_id'))
            except (TypeError, ValueError):
                raise ValueError('regenerate_message_id must be an integer')
            if isinstance(data.get('regenerate_message_id'), bool) or regen_mid <= 0:
                raise ValueError('regenerate_message_id must be an integer')
            if not (data.get('session_id') or '').strip():
                raise ValueError('session_id is required to regenerate a reply')
            try:
                regen_target = history_db.get_turn_for_regenerate(sid, regen_mid)
            except Exception as e:
                print('[db] regenerate lookup failed session=%s: %r' % (sid, e), flush=True)
                self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
            if regen_target is None:
                self._send(404, {'ok':False,'error':'assistant message not found'}); return
            if not regen_target.get('is_latest'):
                self._send(400, {'ok':False,'error':'Only the latest reply can be regenerated.'}); return
            if regen_target.get('has_attachments'):
                self._send(400, {'ok':False,'error':'This turn has attachments. Ask a new question instead.'}); return
            preset_raw = str(data.get('preset') or 'retry').strip().lower()
            preset_map = {'retry': 'retry', 'try_again': 'retry', 'again': 'retry', 'simpler': 'simpler', 'example': 'example', 'deeper': 'deeper', 'more': 'deeper'}
            if preset_raw not in preset_map:
                raise ValueError('preset must be retry, simpler, example or deeper')
            regen_preset = preset_map[preset_raw]
        if data.get('edit_message_id') is not None:
            try:
                edit_id = int(data.get('edit_message_id'))
            except (TypeError, ValueError):
                raise ValueError('edit_message_id must be an integer')
            if edit_id <= 0:
                raise ValueError('edit_message_id must be an integer')
            if not (data.get('session_id') or '').strip():
                raise ValueError('session_id is required to edit a message')
            try:
                edit_target = history_db.get_user_message_for_edit(sid, edit_id)
            except Exception as e:
                print('[db] edit lookup failed session=%s: %r' % (sid, e), flush=True)
                self._send(503, {'ok':False,'error':'History database unavailable: ' + str(e)[:220]}); return
            if edit_target is None:
                self._send(404, {'ok':False,'error':'learner message not found'}); return
            if not edit_target.get('is_latest'):
                self._send(400, {'ok':False,'error':'Only the latest turn can be asked again. Save this correction instead.'}); return
            if edit_target.get('attachments'):
                self._send(400, {'ok':False,'error':'This message has attachments. Upload the file again to ask a different question.'}); return
        stream_requested = data.get('stream') is True
        trace_id = data.get('turn_id') if isinstance(data.get('turn_id'), str) else ''
        trace_id = trace_id.strip()[:96]
        if trace_id and not re.fullmatch(r'[A-Za-z0-9_-]+', trace_id):
            trace_id = ''
        if stream_requested:
            _begin_early = getattr(self, '_sse_begin', None)
            if callable(_begin_early):
                _begin_early({'session_id': sid, 'turn_id': trace_id})
            _emit_early = getattr(self, '_sse_emit', None)
            if callable(_emit_early):
                _emit_early('phase', {'phase': 'preparing'})
        if _handle_verify_fast_turn(self, data, sid, turn_id_key, trace_id):
            return
        now = time.time()
        with SESS_LOCK:
            for k in [k for k, v in sessions.items() if now - v.get('last_used', v.get('created', now)) > TUTOR_SESSION_TTL]:
                sessions.pop(k, None)
            sess = sessions.get(_tkey(sid))
            if sess is None:
                # Reopened history chat (or first turn after a restart): rebuild runtime memory
                # from Postgres so turn numbers, effort and illustrator notes stay consistent.
                db_meta = None
                try:
                    db_meta = history_db.get_session_meta(sid)
                except Exception as e:
                    print('[db] session hydrate failed session=%s: %r' % (sid, e), flush=True)
                meta = (db_meta or {}).get('metadata') or {}
                notes0 = meta.get('pending_notes') if isinstance(meta.get('pending_notes'), list) else []
                sess = {'created': now, 'last_used': now,
                        'last_effort': meta.get('last_effort'),
                        'pending_notes': list(notes0),
                        'turn': int((db_meta or {}).get('last_turn') or 0),
                        'last_diagram_turn': meta.get('last_diagram_turn'),
                        'last_compaction': meta.get('last_compaction'),
                        'persona': meta.get('persona') or 'default',
                        'learning_path': keep_learning.normalize_path(meta.get('learning_path')),
                        'learning_paths_archive': keep_learning.normalize_archive(meta.get('learning_paths_archive')),
                        'goal_space_id': (db_meta or {}).get('goal_space_id')}
                sessions[_tkey(sid)] = sess
            active_path = keep_learning.normalize_path(sess.get('learning_path'))
            path_archive = keep_learning.normalize_archive(sess.get('learning_paths_archive'))
            sess['last_used'] = now
            if edit_target is not None:
                turn = int(edit_target['turn_index'])
                sess['turn'] = max(int(sess.get('turn', 0) or 0), turn)
            elif regen_target is not None:
                turn = int(regen_target['turn_index'])
                sess['turn'] = max(int(sess.get('turn', 0) or 0), turn)
            else:
                # Tentative turn number; committed right before Pi runs, after all validation passes.
                turn = int(sess.get('turn', 0) or 0) + 1
        prune_tutor_sessions()
        _dict_vocab = []
        try:
            _dict_vocab = history_db.list_dictation_vocab(50)
        except Exception as e:
            print('[dictation] vocabulary unavailable session=%s: %r' % (sid, e), flush=True)
        # Persona and goal space: validated and persisted alongside session metadata.
        incoming_persona = data.get('persona') if isinstance(data, dict) else None
        if incoming_persona is not None:
            persona = learner_style.clean_persona(incoming_persona)
            with SESS_LOCK:
                sess['persona'] = persona
        else:
            try:
                persona = learner_style.clean_persona(sess.get('persona') or 'default')
            except ValueError:
                persona = 'default'
            with SESS_LOCK:
                sess['persona'] = persona
        if isinstance(data, dict) and 'goal_space_id' in data:
            raw_gid = data.get('goal_space_id')
            new_gid = None
            if raw_gid not in (None, '', 0):
                if isinstance(raw_gid, bool):
                    raise ValueError('goal_space_id must be an integer or null')
                try:
                    new_gid = int(raw_gid)
                except (TypeError, ValueError):
                    raise ValueError('goal_space_id must be an integer or null')
                if new_gid <= 0:
                    raise ValueError('goal_space_id must be positive')
                try:
                    gs_check = history_db.get_goal_space(new_gid)
                except Exception as e:
                    print('[goal] lookup unavailable: %r' % (e,), flush=True)
                    gs_check = {'id': new_gid}
                if not gs_check:
                    raise ValueError('goal space not found')
            with SESS_LOCK:
                sess['goal_space_id'] = new_gid
            try:
                history_db.set_session_goal_space(sid, new_gid)
            except Exception as e:
                print('[goal] session link failed: %r' % (e,), flush=True)
        raw_text = (data.get('text') or '').strip() or None; asr_sec = 0.0; dur = 0.0
        if edit_target is not None and raw_text is None:
            raise ValueError('message text is required')
        explicit_doc_ids = []
        inherited_ids = []
        if regen_target is not None:
            att_ids = []; doc_ids = []; atts = []
            text = str(regen_target.get('text') or '')
            asr_sec = 0.0; dur = 0.0
        else:
            raw_att = data.get('attachments') or []
            raw_docs = data.get('document_ids') or []
            if edit_target is not None:
                raw_att = []; raw_docs = []
            if not isinstance(raw_att, list) or not isinstance(raw_docs, list):
                raise ValueError('attachments and document_ids must be lists')
            att_ids = []
            doc_ids = []
            for x in raw_att:
                if isinstance(x, str) and x.strip() and x.strip() not in att_ids:
                    att_ids.append(x.strip())
            for x in raw_docs:
                if isinstance(x, str) and x.strip() and x.strip() not in doc_ids:
                    doc_ids.append(x.strip())
            explicit_doc_ids = list(doc_ids)
            inherited_ids = []
            if edit_target is None and data.get('inherit_goal_sources') is not False:
                try:
                    _goal_gid = sess.get('goal_space_id') if isinstance(sess, dict) else None
                    if _goal_gid:
                        _excl_raw = data.get('exclude_goal_document_ids') or []
                        _excluded = list(doc_ids) + [str(x).strip() for x in _excl_raw if isinstance(x, str) and x.strip()]
                        _room = min(4 - len(doc_ids), ATTACH_MAX_PER_MSG - len(att_ids) - len(doc_ids))
                        if _room > 0:
                            _inherited = source_ingest.goal_document_ids(_goal_gid, _excluded, limit=_room)
                            for _hid in _inherited:
                                if isinstance(_hid, str) and _hid and _hid not in doc_ids:
                                    inherited_ids.append(_hid)
                                    doc_ids.append(_hid)
                except Exception as _goal_err:
                    print('[goal] source inheritance skipped: %r' % (_goal_err,), flush=True)
            merged_ids = list(dict.fromkeys(att_ids + doc_ids))
            atts = get_attachments(merged_ids) if merged_ids else []
            _got_docs = {(a.get('document_id') or a.get('id')) for a in atts}
            if explicit_doc_ids and any(d not in _got_docs for d in explicit_doc_ids):
                self._send(400, {'ok':False,'error':'Document not found or removed from your shelf.','error_code':'document_missing'}); return
            if inherited_ids:
                _missing_inh = [d for d in inherited_ids if d not in _got_docs]
                if _missing_inh:
                    inherited_ids = [d for d in inherited_ids if d in _got_docs]
                    doc_ids = [d for d in doc_ids if d not in _missing_inh]
                    merged_ids = list(dict.fromkeys(att_ids + doc_ids))
                    atts = get_attachments(merged_ids) if merged_ids else []
            if not merged_ids and att_ids and not atts:
                self._send(400, {'ok':False,'error':'Attachment expired or missing. Please upload it again.'}); return
            text = raw_text
            if text is None and atts: text = 'Please look at the attached material and help me understand it.'
            if text is None and selection is not None and not (data.get('audio_b64') or ''):
                text = 'Explain this highlighted excerpt.'
            if text is None:
                b64 = data.get('audio_b64') or ''
                if not b64: raise ValueError('no message or audio received')
                if not _quota_gate_for(self, 'asr_calls', 1):
                    return
                _emit_asr = getattr(self, '_sse_emit', None)
                if stream_requested and callable(_emit_asr):
                    try:
                        _emit_asr('phase', {'phase': 'transcribing'})
                    except Exception:
                        pass
                try:
                    text, dur, asr_sec = transcribe_upload(b64, data.get('mime') or '')
                except ValueError as e:
                    self._send(400, {'ok': False, 'error': 'Could not read that recording: ' + str(e)[:200]}); return
                except Exception as e:
                    print('[asr] chat transcription failed session=%s: %r' % (sid, e), flush=True)
                    self._send(503, {'ok': False, 'error': 'Could not transcribe that recording: ' + str(e)[:200]}); return
                if not text:
                    self._send(200, {'ok':True,'empty':True,'session_id':sid,'quiz':None,'diagram':None,'timings':{'asr_sec':round(asr_sec,2)}}); return
                # Closed-grammar local voice commands are handled before Pi ever runs.
                if data.get('voice_command_check'):
                    _vc = voice_commands.parse_voice_command(text)
                    if _vc.get('matched'):
                        print('[voice] local command action=%s session=%s' % (_vc.get('action'), sid), flush=True)
                        self._send(200, {'ok': True, 'voice_command': {'matched': True, 'action': _vc.get('action'), 'args': _vc.get('args') or {},
                                                                        'say': _vc.get('say') or '', 'echo': _vc.get('echo') or ''},
                                         'transcript': text, 'session_id': sid, 'asr_sec': round(asr_sec, 2)}); return
        doc_save_ids = list(dict.fromkeys(a.get('document_id') for a in atts if a.get('document_id')))
        att_meta = []
        for a in atts:
            item = {'filename': a.get('filename'), 'chars': a.get('chars'), 'format': a.get('format')}
            if a.get('document_id'):
                item['document_id'] = a['document_id']
                if a['document_id'] in inherited_ids:
                    item['inherited_from_goal'] = True
            if a.get('sha256'):
                item['sha256'] = a.get('sha256')
            if a.get('pages') is not None:
                item['pages'] = a.get('pages')
            att_meta.append(item)
        if doc_save_ids:
            try:
                history_db.touch_documents(doc_save_ids)
            except Exception as e:
                print('[upload] touch documents failed: %r' % (e,), flush=True)
        _was_voice_turn = bool(data.get('audio_b64') or data.get('dictation') or (edit_target is not None and edit_target.get('dictation')))
        if edit_target is not None and _was_voice_turn and text:
            try:
                learned = history_db.learn_dictation_corrections(edit_target.get('content') or '', text)
                if learned:
                    print('[dictation] learned %d correction(s) session=%s' % (len(learned), sid), flush=True)
            except Exception as e:
                print('[dictation] learn failed session=%s: %r' % (sid, e), flush=True)
        if _was_voice_turn and text and _dict_vocab:
            try:
                fixed_text, _fixes = dictation_vocab.apply_vocabulary(text, _dict_vocab)
                if _fixes:
                    print('[dictation] applied %d vocabulary fix(es) session=%s' % (len(_fixes), sid), flush=True)
                    text = fixed_text
            except Exception as e:
                print('[dictation] apply failed session=%s: %r' % (sid, e), flush=True)
        user_content = text
        cite_allowlist = {}
        turn_citations = []
        if atts:
            actx = build_attachment_context(atts, query=text)
            try:
                _cite = doc_retrieval.build_citable_context(text, atts, DOC_CONTEXT_BUDGET)
                if isinstance(_cite, dict) and _cite.get('text'):
                    actx = _cite.get('text') or actx
                    cite_allowlist = _cite.get('allowlist') if isinstance(_cite.get('allowlist'), dict) else {}
            except Exception as _cite_err:
                print('[citations] citable context fallback session=%s: %r' % (sid, _cite_err), flush=True)
                cite_allowlist = {}
            user_content = text + '\n\n[The learner attached the following material. Ground your answer in it where relevant, name the file, and say if the answer is not in it. When you cite a passage, include its exact [S#:P#] tag from the passages above; only provided tags are valid.]\n\n' + actx
            print('[upload] using %d attachment(s) (%d chars) for session=%s' % (len(atts), len(actx), sid), flush=True)
        selection_refs = []
        selection_block = ''
        selection_ctx = ''
        if selection is not None:
            try:
                _sel_stored, _sel_doc, _sel_ctx, selection_block, _sel_ref = selection_context_bundle(selection)
                selection_ctx = _sel_ctx or ''
                selection_refs = [_sel_ref]
                user_content = user_content + '\n\n' + selection_block
                print('[selection] chat action=%s source=%s chars=%d' % (
                    selection.get('action') or 'explain', selection.get('source') or 'reply', len(selection.get('quote') or '')), flush=True)
            except ValueError as e:
                raise ValueError(str(e)[:240])
        if regen_target is not None:
            regen_directives = {
                'retry': 'Try again with a fresh, clearer explanation of the same answer. Do not mention this instruction.',
                'simpler': 'Explain the same answer more simply, with shorter sentences and no unnecessary jargon. Keep the essential facts and the quick check if one fits. Do not mention this instruction.',
                'example': 'Give the same answer again, led by one fresh, concrete worked example or everyday analogy. Do not mention this instruction.',
                'deeper': 'Go deeper on the same answer: add the underlying reasoning, a second angle and useful nuance while staying clear. Do not mention this instruction.',
            }
            user_content = user_content + '\n\n[Regeneration request: ' + regen_directives[regen_preset] + ']'
        notes = []
        if edit_target is None and regen_target is None:
            with SESS_LOCK:
                notes = list(sess.get('pending_notes') or [])
            if notes:
                user_content = '\n\n'.join(notes) + '\n\n[Current learner message]\n' + user_content
        reasoning_mode = 'auto'
        effort, effort_why = choose_reasoning_effort(text, sess.get('last_effort'), has_attachments=bool(atts))
        if FORCE_EFFORT in EFFORT_LEVELS:
            effort, effort_why = FORCE_EFFORT, 'REASONING_EFFORT env override'; reasoning_mode = 'env'
        if data.get('reasoning_effort') in EFFORT_LEVELS:
            effort, effort_why = data['reasoning_effort'], 'manual selection'; reasoning_mode = 'manual'
        if regen_target is not None and regen_preset == 'deeper':
            effort, effort_why, reasoning_mode = 'max', 'deeper regeneration preset', 'regenerate'
        print('[chat] runner=pi effort=%s mode=%s why=%s chars=%d%s%s' % (effort, reasoning_mode, effort_why, len(text),
              (' edit=%d' % edit_target['id']) if edit_target else '', (' regen=%d' % regen_target['assistant_message_id']) if regen_target else ''), flush=True)
        stream_requested = data.get('stream') is True
        trace_id = data.get('turn_id') if isinstance(data.get('turn_id'), str) else ''
        trace_id = trace_id.strip()[:96]
        if trace_id and not re.fullmatch(r'[A-Za-z0-9_-]+', trace_id):
            trace_id = ''
        if trace_id:
            _start_progress(trace_id, effort, effort_why, reasoning_mode)
        # Durable memory: if Pi's own session file is gone (expired, deleted or this is a
        # history chat reopened after a restart), rebuild context from Postgres so the
        # tutor continues with the earlier conversation still in mind. An edited latest turn
        # always rebuilds from prior turns only, so the old wording and old reply are forgotten.
        pi_input = user_content
        try:
            force_rebuild = edit_target is not None or regen_target is not None
            if force_rebuild:
                try:
                    delete_pi_session(sid)
                    # Spawn a fresh idle Pi worker now so the edit/regenerate turn reuses it
                    # instead of cold-starting Node while the reply is already waiting.
                    try:
                        prewarm_tutor_session(sid)
                    except Exception:
                        pass
                except Exception as e:
                    print('[edit] could not reset Pi session session=%s: %r' % (sid, e), flush=True)
            if force_rebuild or not pi_session_exists(sid):
                prior = history_db.get_prior_messages(sid, exclude_turn_index=turn if force_rebuild else None)
                hctx = build_history_context(prior)
                if hctx:
                    if '[Current learner message]' in user_content:
                        pi_input = hctx + '\n\n' + user_content
                    else:
                        pi_input = hctx + '\n\n[Current learner message]\n' + user_content
                    print('[history] rebuilt Pi context session=%s from %d stored message(s)%s' % (
                        sid, len(prior), ' (edit)' if edit_target is not None else (' (regen)' if regen_target is not None else '')), flush=True)
        except Exception as e:
            print('[db] history context unavailable session=%s: %r' % (sid, e), flush=True)
        # Learner profile + system memory + current local date/time, rebuilt every turn.
        # Placed at the tail of the prompt (after any rebuilt history, before the current
        # message) so the static cached prefix stays intact and the clock is always fresh.
        _diagram_style = 'clean'
        try:
            _profile = history_db.get_learner_profile()
            _memories = history_db.list_learner_memories(active_only=True)
            _diagram_style = _resolve_diagram_style(_profile)
        except Exception as e:
            _profile, _memories = {}, []
            print('[memory] context unavailable session=%s: %r' % (sid, e), flush=True)
        _goal_space = None
        try:
            if sess.get('goal_space_id'):
                _goal_space = history_db.get_goal_space(sess.get('goal_space_id'))
        except Exception as e:
            print('[goal] context unavailable session=%s: %r' % (sid, e), flush=True)
        _vocab_entries = []
        try:
            import feature_personalize as _fp_mod
            _vocab_entries = _fp_mod.due_vocab_for_context(
                ((_profile or {}).get('prefs') or {}).get('target_language') or '', 12) or []
        except Exception as e:
            print('[vocab] context unavailable session=%s: %r' % (sid, e), flush=True)
            _vocab_entries = []
        learner_ctx = build_learner_context(_profile, _memories, persona=persona, goal_space=_goal_space,
                                            dictation_vocab=_dict_vocab, vocab_entries=_vocab_entries)
        try:
            _review_ctx = history_db.review_context()
        except Exception as e:
            _review_ctx = ''
            print('[review] ledger context unavailable session=%s: %r' % (sid, e), flush=True)
        clicked_path_item_id = ''
        _raw_lp_id = data.get('learning_path_item_id') if isinstance(data, dict) else None
        if isinstance(_raw_lp_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', _raw_lp_id.strip()):
            clicked_path_item_id = _raw_lp_id.strip().lower()
        # Refresh roadmap state when a quiz/practice check updated DB outside this memory slot.
        if active_path is None:
            try:
                _fresh_meta = (history_db.get_session_meta(sid) or {}).get('metadata') or {}
                if _fresh_meta.get('learning_path'):
                    active_path = keep_learning.normalize_path(_fresh_meta.get('learning_path'))
                    path_archive = keep_learning.normalize_archive(_fresh_meta.get('learning_paths_archive'))
            except Exception:
                pass
        if edit_target is not None and turn == 1:
            active_path = None
        if _review_ctx:
            learner_ctx = (learner_ctx + '\n\n' + _review_ctx) if learner_ctx else _review_ctx
        _lp_ctx = keep_learning.build_context(active_path, user_text=text, clicked_item_id=clicked_path_item_id)
        if _lp_ctx:
            learner_ctx = (learner_ctx + '\n\n' + _lp_ctx) if learner_ctx else _lp_ctx
        _lc_state = {}
        _lc_prefs = {}
        _lc_used = []
        try:
            _lc_state = chat_learning.get_state(sid)
            _lc_prefs = chat_learning.load_prefs()
            _lc_due = []
            try:
                _lc_due = history_db.review_queue(mode='due', limit=8).get('items') or []
            except Exception:
                _lc_due = []
            _lc_ctx, _lc_used = chat_learning.build_turn_context(
                _lc_state, _lc_prefs, profile=_profile, memories=_memories,
                user_text=text, path=active_path, review_items=_lc_due,
            )
            if _lc_ctx:
                learner_ctx = (learner_ctx + '\n\n' + _lc_ctx) if learner_ctx else _lc_ctx
        except Exception as _lc_err:
            print('[learning_chat] turn context unavailable session=%s: %r' % (sid, _lc_err), flush=True)
        if learner_ctx:
            _marker = '[Current learner message]\n'
            if pi_input.startswith('[Earlier conversation') and _marker in pi_input:
                _before, _after = pi_input.split(_marker, 1)
                pi_input = _before.rstrip() + '\n\n' + learner_ctx + '\n\n' + _marker + _after
            elif pi_input.startswith('[Earlier conversation'):
                pi_input = pi_input.rstrip() + '\n\n' + learner_ctx
            else:
                pi_input = learner_ctx + '\n\n' + pi_input
        # Per-turn file list for the Pi search_documents tool (the tool reads the full
        # extracted text on demand with new keywords; removed right after the turn).
        att_tool_file = None
        if atts:
            try:
                TUTOR_WORK.mkdir(parents=True, exist_ok=True)
                fd_att, att_tool_file = tempfile.mkstemp(prefix=tenant.temp_prefix('attachments') + '-', suffix='.json', dir=str(TUTOR_WORK))
                os.close(fd_att)
                with open(att_tool_file, 'w', encoding='utf-8') as f_att:
                    json.dump({'files': [{'id': a.get('id'), 'filename': a.get('filename'), 'format': a.get('format'),
                                          'chars': a.get('chars'), 'truncated': bool(a.get('truncated')),
                                          'text': a.get('text') or ''} for a in atts]}, f_att, ensure_ascii=False)
            except Exception as e:
                print('[upload] could not prepare document search file: %r' % (e,), flush=True)
                if att_tool_file:
                    try: os.remove(att_tool_file)
                    except OSError: pass
                att_tool_file = None
        # Compact, secret-free workspace snapshot for the universal zivo-tools extension.
        ctx_tool_file = None
        _chat_is_guest = bool(getattr(self, '_request_guest', None) and self._request_guest() is not None)
        try:
            import zivo_chat_tools
            TUTOR_WORK.mkdir(parents=True, exist_ok=True)
            _snap = zivo_chat_tools.build_workspace_snapshot(atts, doc_save_ids, sid, is_guest=_chat_is_guest)
            fd_ctx, ctx_tool_file = tempfile.mkstemp(prefix=tenant.temp_prefix('context') + '-', suffix='.json', dir=str(TUTOR_WORK))
            os.close(fd_ctx)
            with open(ctx_tool_file, 'w', encoding='utf-8') as f_ctx:
                json.dump(_snap, f_ctx, ensure_ascii=False)
        except Exception as e:
            print('[chat_tools] snapshot unavailable: %r' % (e,), flush=True)
            if ctx_tool_file:
                try: os.remove(ctx_tool_file)
                except OSError: pass
            ctx_tool_file = None
        # Pi is the only LLM path: a real Pi RPC tutor session owns the transcript and
        # runs the zivo-research tools through Pi's own tool loop when needed.
        with SESS_LOCK:
            live_sess = sessions.get(_tkey(sid))
            if live_sess is not None:
                if edit_target is not None or regen_target is not None:
                    live_sess['turn'] = max(int(live_sess.get('turn', 0) or 0), turn)
                else:
                    live_sess['turn'] = turn
        att_source_hashes = []
        for _a in atts:
            _sha = str(_a.get('sha256') or '').strip().lower()
            if not _sha:
                _sha = hashlib.sha256(('[' + str(_a.get('filename') or '') + ']\n' + str(_a.get('text') or '')).encode('utf-8')).hexdigest()
            att_source_hashes.append(_sha)
        answer_cache_key_val = None
        cached_answer = None
        answer_cache_meta = {'hit': False, 'stored': False}
        cache_eligible = (turn == 1 and edit_target is None and regen_target is None
                          and selection is None and not notes)
        if cache_eligible and edit_target is None and regen_target is None and answer_cache_enabled():
            try:
                _cache_extra_parts = []
                if notes:
                    _cache_extra_parts.append('\n'.join(notes))
                if _review_ctx:
                    _cache_extra_parts.append(_review_ctx)
                if selection_block:
                    _cache_extra_parts.append(selection_block)
                try:
                    _vocab_ctx_line = vocab.context_line(_vocab_entries or [], limit=12)
                    if _vocab_ctx_line:
                        _cache_extra_parts.append(_vocab_ctx_line)
                except Exception:
                    pass
                try:
                    _prefs_for_cache = _profile.get('prefs') if isinstance(_profile, dict) and isinstance(_profile.get('prefs'), dict) else {}
                    if _prefs_for_cache:
                        # Exclude volatile companion/learning timestamps so repeated self-contained
                        # questions still hit; keep stable scalar personalization settings.
                        _stable_prefs = {
                            k: v for k, v in _prefs_for_cache.items()
                            if k != 'learning' and isinstance(v, (str, int, float, bool, type(None)))
                        }
                        if _stable_prefs:
                            _cache_extra_parts.append(json.dumps(_stable_prefs, sort_keys=True))
                except Exception:
                    pass
                _cache_extra = '\n---\n'.join(_cache_extra_parts) if _cache_extra_parts else ''
                answer_cache_key_val = answer_cache_key(text, att_source_hashes, effort=effort,
                                                        persona=persona, goal_space_id=sess.get('goal_space_id'),
                                                        profile=_profile, memories=_memories,
                                                        extra_context=_cache_extra)
                cached_answer = history_db.get_answer_cache(answer_cache_key_val)
            except Exception as e:
                print('[cache] answer cache lookup unavailable session=%s: %r' % (sid, e), flush=True)
                cached_answer = None
        flight_key = None
        flight = None
        flight_leader = False
        if (cached_answer is None and cache_eligible and edit_target is None and regen_target is None
                and answer_cache_enabled() and answer_cache_key_val):
            flight_key = (tenant.current_schema(), answer_cache_key_val)
            with _ANSWER_FLIGHT_LOCK:
                existing_flight = _ANSWER_FLIGHTS.get(flight_key)
                if existing_flight is None or (not existing_flight.event.is_set()
                                               and time.time() - existing_flight.created > 180):
                    flight = _AnswerFlight()
                    _ANSWER_FLIGHTS[flight_key] = flight
                    flight_leader = True
                    self._active_answer_flight = (flight_key, flight)
                else:
                    flight = existing_flight
            if not flight_leader and flight is not None:
                try:
                    flight.event.wait(90)
                except Exception:
                    pass
                if flight.result:
                    cached_answer = dict(flight.result)
                    cached_answer.setdefault('hits', 0)
                    answer_cache_meta = {'hit': True, 'stored': False, 'key': answer_cache_key_val[:16],
                                         'coalesced': True, 'hits': int(cached_answer.get('hits') or 0)}
                    print('[cache] single-flight hit session=%s key=%s' % (sid, answer_cache_key_val[:16]), flush=True)
                else:
                    flight = None
                    flight_key = None
        _prefs_voice = {}
        try:
            _prefs_voice = _profile.get('prefs') if isinstance(_profile, dict) and isinstance(_profile.get('prefs'), dict) else {}
        except Exception:
            _prefs_voice = {}
        _voice_cfg = speech_packs.resolve_voice(_prefs_voice.get('voice_language'), _prefs_voice.get('tts_voice'))

        def _progress_cb(ev):
            if trace_id:
                _trace_event(trace_id, ev)
            if stream_requested:
                _stream_cb = getattr(self, '_sse_answer_progress', None)
                if callable(_stream_cb):
                    try:
                        _stream_cb(ev)
                    except Exception as _stream_err:
                        print('[stream] progress callback failed session=%s: %r' % (sid, _stream_err), flush=True)

        def _rebuild_compacted_context(_old_input):
            try:
                prior_r = history_db.get_prior_messages(
                    sid, exclude_turn_index=turn if (edit_target is not None or regen_target is not None) else None)
            except Exception as e:
                print('[pi] compacted retry could not read prior turns session=%s: %r' % (sid, e), flush=True)
                prior_r = []
            hctx_c = build_history_context(prior_r, max_messages=8, max_chars=12000)
            parts_c = []
            if hctx_c:
                parts_c.append(hctx_c)
            if learner_ctx:
                parts_c.append(learner_ctx)
            parts_c.append('[Current learner message]\n' + user_content)
            return '\n\n'.join(parts_c)

        if cached_answer is not None:
            if att_tool_file:
                try: os.remove(att_tool_file)
                except OSError: pass
                att_tool_file = None
            if ctx_tool_file:
                try: os.remove(ctx_tool_file)
                except OSError: pass
                ctx_tool_file = None
            r = {'text': str(cached_answer.get('reply') or ''), 'usage': {}, 'cache': None,
                 'seconds': 0.0, 'first_sec': 0.0, 'events': 0, 'stop_reason': 'cached',
                 'sources': [], 'tool_calls': [], 'tools_used': [], 'compactions': [],
                 'auto_compaction': bool(compaction_settings().get('enabled')),
                 'memory_updates': {'profile': {}, 'memories': []}}
            answer_cache_meta = {'hit': True, 'stored': False, 'key': answer_cache_key_val[:16],
                                 'hits': int(cached_answer.get('hits') or 0),
                                 'created_at': cached_answer.get('created_at'),
                                 'last_used_at': cached_answer.get('last_used_at')}
            print('[cache] answer cache hit session=%s key=%s hits=%d' % (
                sid, answer_cache_meta['key'], answer_cache_meta['hits']), flush=True)
        else:
            _chat_cancel_event = None
            try:
                from eta.context import get_cancel_event as _eta_job_cancel_event
                _chat_cancel_event = _eta_job_cancel_event()
            except Exception:
                _chat_cancel_event = None
            if _chat_cancel_event is None:
                _chat_cancel_event = threading.Event()
            if trace_id:
                with CHAT_CANCEL_LOCK:
                    active_chat_cancels[_tkey(trace_id)] = _chat_cancel_event
            try:
                if stream_requested:
                    _begin_stream = getattr(self, '_sse_begin', None)
                    if callable(_begin_stream):
                        _begin_stream({'session_id': sid, 'turn_id': trace_id,
                                       'reasoning_effort': effort, 'reasoning_why': effort_why,
                                       'reasoning_mode': reasoning_mode})
                r = run_tutor_turn_resilient(sid, pi_input, thinking=effort, on_progress=_progress_cb,
                                             attachments_file=att_tool_file, context_file=ctx_tool_file,
                                             rebuild_context=_rebuild_compacted_context,
                                             cancel_event=_chat_cancel_event)
            except Exception as e:
                if flight_leader and flight is not None:
                    self._active_answer_flight = None
                    _finish_answer_flight(flight_key, flight, None)
                    flight_leader = False
                if trace_id:
                    _finish_progress(trace_id, error=('Cancelled' if is_turn_cancelled(e) else str(e)[:300]))
                # The failed or aborted prompt may already be appended to Pi's
                # session file (as a dangling user turn or an error assistant
                # message). Resuming that transcript makes every later turn in
                # this chat fail too. Reset the Pi session so the next turn
                # rebuilds a clean context from the stored Postgres history.
                try:
                    delete_pi_session(sid)
                except Exception as _reset_err:
                    print('[pi] failed to reset session after error session=%s: %r' % (sid, _reset_err), flush=True)
                if edit_target is None and regen_target is None:
                    with SESS_LOCK:
                        failed_sess = sessions.get(_tkey(sid))
                        if failed_sess is not None and int(failed_sess.get('turn', 0) or 0) == turn:
                            failed_sess['turn'] = max(0, turn - 1)
                if is_turn_cancelled(e):
                    print('[tutor] Pi turn cancelled by learner session=%s' % sid, flush=True)
                    self._send(200, {'ok': True, 'cancelled': True, 'session_id': sid, 'transcript': text})
                    return
                if is_tutor_stall_error(e):
                    print('[tutor] Pi turn stalled session=%s: %r' % (sid, e), flush=True)
                    self._send(504, {'ok': False, 'error': 'Zivo took too long to reply. Nothing was saved. Your question is back in the box, ready to send again.',
                                     'error_code': 'tutor_timeout', 'retryable': True})
                    return
                print('[tutor] Pi RPC failed session=%s: %r' % (sid, e), flush=True)
                raise RuntimeError('Pi tutor failed: ' + str(e)[:600])
            finally:
                if trace_id:
                    with CHAT_CANCEL_LOCK:
                        active_chat_cancels.pop(_tkey(trace_id), None)
                if att_tool_file:
                    try: os.remove(att_tool_file)
                    except OSError: pass
                if ctx_tool_file:
                    try: os.remove(ctx_tool_file)
                    except OSError: pass
        memory_result = {'profile_updated': [], 'memories_added': [], 'profile': None, 'memories': None}
        try:
            mu = r.get('memory_updates') if isinstance(r.get('memory_updates'), dict) else {}
            if mu.get('profile') or mu.get('memories'):
                applied = history_db.apply_learner_memory_updates(mu.get('profile') or {}, mu.get('memories') or [])
                memory_result = {
                    'profile_updated': applied.get('updated_fields') or [],
                    'memories_added': applied.get('memories_added') or [],
                    'profile': applied.get('profile'),
                    'memories': history_db.list_learner_memories(),
                }
                if memory_result['profile_updated'] or memory_result['memories_added']:
                    print('[memory] session=%s profile_updated=%s memories_added=%d' % (
                        sid, ','.join(memory_result['profile_updated']) or '-', len(memory_result['memories_added'])), flush=True)
        except Exception as e:
            print('[memory] apply failed session=%s: %r' % (sid, e), flush=True)
        sources = history_db.clean_sources(r.get('sources') or [])
        compactions = r.get('compactions') if isinstance(r.get('compactions'), list) else []
        tool_calls = r.get('tool_calls') if isinstance(r.get('tool_calls'), list) else []
        if tool_calls:
            print('[tools] session=%s calls=%s web_sources=%d' % (
                sid, ','.join('%s:%s' % (c.get('name'), 'ok' if c.get('ok') else 'fail') for c in tool_calls), len(sources)), flush=True)
        # Hard output guarantee: no em/en dashes reach parsing, TTS, quiz UI or SVG.
        raw_reply = strip_long_dashes((r.get('text') or '').strip())
        usage = r.get('usage') or {}
        cache_info = _cache_from_pi(r.get('cache'))
        print('[cache] prompt=%d cached=%d (%.1f%% hit) uncached=%d completion=%d reasoning=%d' % (
            cache_info['prompt_tokens'], cache_info['cached_tokens'], cache_info['cache_hit_rate'],
            cache_info['uncached_tokens'], cache_info['completion_tokens'], cache_info['reasoning_tokens']), flush=True)
        print('[pi] tutor session=%s elapsed=%.2fs tokens input=%d cacheRead=%d cacheWrite=%d output=%d reasoning=%d hit=%.1f%%' % (
            sid, r.get('seconds', 0.0), cache_info['input_tokens'], cache_info['cache_read_tokens'],
            cache_info['cache_write_tokens'], cache_info['completion_tokens'], cache_info['reasoning_tokens'],
            cache_info['cache_hit_rate']), flush=True)
        if not raw_reply and cached_answer is None: raise RuntimeError('empty Pi tutor reply')
        block_issues = []
        lesson = None
        if cached_answer is not None:
            reply = strip_long_dashes(str(cached_answer.get('reply') or '').strip())
            _cq = cached_answer.get('quiz')
            quiz = _cq if isinstance(_cq, dict) and _cq else None
            diagram = cached_answer.get('diagram') or None
            _cb = cached_answer.get('blocks')
            blocks = _cb if isinstance(_cb, list) else []
            followups = history_db.clean_followups(cached_answer.get('followups') or [])
            parsed_path_block = keep_learning.normalize_path(cached_answer.get('learning_path'))
            if parsed_path_block is not None:
                parsed_path_block = {
                    'action': 'init',
                    'topic': parsed_path_block['topic'],
                    'current_id': parsed_path_block.get('current_id') or '',
                    'items': parsed_path_block.get('items') or [],
                }
        else:
            try:
                parsed, block_issues = parse_blocks_with_issues(raw_reply)
            except Exception as e:
                print('[blocks] session=%s parser crashed: %r' % (sid, e), flush=True)
                raise RuntimeError('could not parse Pi tutor reply blocks')
            reply = parsed['text']; quiz = parsed['quiz']; diagram = parsed['diagram']
            blocks = parsed.get('blocks') if isinstance(parsed.get('blocks'), list) else []
            followups = history_db.clean_followups(parsed.get('followups') or [])
            parsed_path_block = parsed.get('learning_path') if isinstance(parsed.get('learning_path'), dict) else None
            lesson = parsed.get('lesson') if isinstance(parsed.get('lesson'), dict) else None
            if block_issues:
                print('[blocks] session=%s parse issues: %s' % (sid, ' | '.join(block_issues)), flush=True)
        try:
            blocks, _chat_sql_refs = split_block_sql_refs(blocks)
        except Exception:
            _chat_sql_refs = {}
        # A highlighted "Quiz me" action must always carry a quick check. If the main tutor
        # reply skipped the QUIZ block, ask the selection coach for one strict JSON quiz
        # grounded in the same excerpt so the request never ends as a plain explanation.
        if selection is not None and selection.get('action') == 'quiz' and not quiz and cached_answer is None:
            try:
                _quiz_prompt = selection_actions.build_quiz_prompt(selection, selection_ctx)
                _quiz_run = run_selection_action(_quiz_prompt)
                quiz = selection_actions.parse_quiz_reply((_quiz_run or {}).get('text') or '')
                print('[selection] quiz fallback session=%s generated one quick check' % sid, flush=True)
            except Exception as e:
                print('[selection] quiz fallback failed session=%s: %r' % (sid, e), flush=True)
        if quiz:
            quiz = shuffle_quiz_options(quiz)
        if not reply:
            has_codereview = any(isinstance(b, dict) and b.get('type') == 'codereview' for b in blocks)
            if quiz: reply = 'Let us check that with a quick question.'
            elif diagram: reply = 'Take a look at the diagram.'
            elif has_codereview: reply = 'Here is a short code review for you.'
            elif blocks: reply = 'Let us break that down.'
            else: raise RuntimeError('empty Pi tutor reply after block parsing')
            print('[blocks] session=%s empty spoken text; using fallback' % sid, flush=True)
        _reply_before_citations = reply
        try:
            reply, turn_citations = doc_retrieval.extract_citation_tokens(reply, cite_allowlist)
        except Exception as _extract_err:
            print('[citations] extraction failed session=%s: %r' % (sid, _extract_err), flush=True)
            turn_citations = []
        reply = sanitize_citations(reply, len(sources))
        if reply != _reply_before_citations:
            print('[citations] stripped dangling source reference(s) session=%s' % sid, flush=True)
        # Visual coherence guard: never let spoken text claim a picture that was not
        # included. Only the current reply, a recent diagram in this conversation or a
        # learner attachment can back a visual reference. Otherwise rewrite the text to
        # stand on its own and queue a recovery illustration from the explanation + quiz.
        try:
            _last_dt = sess.get('last_diagram_turn')
            had_recent_diagram = _last_dt is not None and (turn - int(_last_dt)) <= 2
        except Exception:
            had_recent_diagram = False
        visual_refs = []
        has_study_visual = any(isinstance(b, dict) and b.get('type') in ('flowchart', 'mindmap', 'timeline', 'compare') for b in blocks)
        if not diagram and not has_study_visual and not had_recent_diagram and not atts:
            if reply.strip().lower() in ('take a look at the diagram.', 'look at the diagram.'):
                reply = 'Let me walk through the idea.'
            repaired_reply, visual_refs = repair_dangling_visual_references(reply)
            if visual_refs:
                print('[visual-guard] session=%s repaired dangling visual reference(s): %s' % (sid, ' | '.join(visual_refs[:4])), flush=True)
                reply = repaired_reply
        recovery = bool(visual_refs and not diagram and not has_study_visual and not has_diagram_marker(raw_reply))
        if parsed_path_block is not None or active_path is not None:
            active_path, path_archive = keep_learning.apply_turn(
                active_path, path_archive, parsed_path_block,
                user_text=text, reply=reply, turn_index=turn,
                clicked_item_id=clicked_path_item_id,
                is_edit=bool(edit_target is not None),
                is_regen=bool(regen_target is not None),
                quiz=quiz,
            )
        followup_items = []
        if active_path is not None:
            _fu_list, followup_items = keep_learning.ensure_path_followups(followups, active_path)
            followups = history_db.clean_followups(_fu_list)
        elif keep_learning.is_social_turn(text, reply):
            followups = []
        else:
            followups = history_db.clean_followups(
                ensure_followups(followups, text, reply, quiz=quiz, blocks=blocks, diagram=diagram)
            )
        if flight_leader and flight is not None:
            self._active_answer_flight = None
            _finish_answer_flight(flight_key, flight, {
                'reply': reply, 'quiz': quiz, 'diagram': diagram, 'blocks': blocks,
                'followups': followups, 'learning_path': active_path,
            })
            flight_leader = False

        pi_sec = 0.0; diagram_job = None
        has_pictorial_block = any(isinstance(b, dict) and b.get('type') in _PICTORIAL_STUDY_TYPES for b in blocks)
        auto_diagram = False
        if not visual_refs:
            auto_diagram = should_illustrate_reply(
                text, reply,
                has_diagram=bool(diagram),
                has_diagram_marker=has_diagram_marker(raw_reply),
                has_pictorial_block=has_pictorial_block,
                has_attachments=bool(atts),
                recent_diagram=bool(had_recent_diagram),
            ) and flags.flag('ZIVO_AUTO_DIAGRAM', True)
        if auto_diagram:
            print('[blocks] session=%s auto diagram requested for explanation request' % sid, flush=True)
        # The illustration is a second Pi run (diagram skill + checker), fully async.
        want_pi = ((diagram or has_diagram_marker(raw_reply) or bool(visual_refs) or auto_diagram)
                   and flags.flag('ZIVO_PI_DIAGRAM', True)
                   and pi_diagram_allowed_here() and pi_available())
        if want_pi:
            _dq = _quota_ok_for(self, 'diagram_jobs', 1)
            if not _dq.get('ok'):
                want_pi = False
        diagram_engine = ('pi-pending' if want_pi else ('llm' if diagram else None))
        if not diagram and not want_pi and reply in ('Take a look at the diagram.', 'Let me walk through the idea.'):
            reply = 'Let me explain that step by step.'
        # Start cloud TTS as soon as the final reply text is known, in parallel with
        # Postgres turn persistence, review hydration, job queueing and session metadata.
        voice_speed = clean_voice_speed(data.get('voice_speed', VOICE_SPEED_DEFAULT))
        speech_timing = None
        tts_error = None
        tts_streamed = False
        tts_chunks = 1
        speech_segments = None
        speech_part = None
        speech_more = False
        audio, tts_sec, adur = None, 0.0, 0.0
        sentence_mode = data.get('speak') == 'sentences' or data.get('speak') is True
        _tts_job = None
        client_tts = bool(data.get('client_tts'))
        if data.get('speak') is True or sentence_mode:
            _tts_target = reply
            _tts_quota = {'ok': True}
            if client_tts:
                # Live speech is synthesized locally in the browser (NeuTTS Mini 1 WASM).
                # The server only prepares display sentence segments and charges the quota.
                try:
                    _sentence_list = tts_cache.split_sentences(reply) or ([reply] if str(reply or '').strip() else [])
                except Exception:
                    _sentence_list = [str(reply or '')]
                speech_segments = [{'i': _i, 'text': _s} for _i, _s in enumerate(_sentence_list) if str(_s or '').strip()]
                speech_part = 0
                speech_more = len(speech_segments) > 1
                _tts_target = reply if speech_segments else ''
                if not _tts_target:
                    tts_error = 'Voice unavailable'
                else:
                    _tts_quota = _quota_ok_for(self, 'tts_chars', max(1, len(reply)))
                    if not _tts_quota.get('ok'):
                        tts_error = _tts_quota.get('error') or 'Daily voice limit reached'
                        speech_segments = None; speech_more = False; speech_part = None
                    else:
                        voice_speed = 1.0  # browser playbackRate applies the learner's speed to 1x client audio
            elif sentence_mode:
                try:
                    _sentence_list = tts_cache.split_sentences(reply) or ([reply] if str(reply or '').strip() else [])
                except Exception:
                    _sentence_list = [str(reply or '')]
                speech_segments = [{'i': _i, 'text': _s} for _i, _s in enumerate(_sentence_list)]
                speech_part = 0
                speech_more = len(_sentence_list) > 1
                _first_sentence = _sentence_list[0] if _sentence_list else ''
                if not _first_sentence:
                    tts_error = 'Voice unavailable'
                    _tts_target = ''
                else:
                    _tts_target = _first_sentence
                    _tts_quota = _quota_ok_for(self, 'tts_chars', max(1, len(_first_sentence)))
            else:
                _tts_quota = _quota_ok_for(self, 'tts_chars', max(1, len(reply)))
            if not client_tts:
                if _tts_target and not _tts_quota.get('ok'):
                    tts_error = _tts_quota.get('error') or 'Daily voice limit reached'
                elif _tts_target:
                    _tts_job = {'text': _tts_target, 'voice': _voice_cfg['voice'], 'lang': _voice_cfg['lang'], 'sentence_mode': sentence_mode}
        # Persist the turn in Postgres before queueing the async illustrator, so the
        # assistant message id is available for the final SVG update and history.
        assistant_message_id = None; user_message_id = None; session_title = None; new_review_items = []
        if regen_target is not None:
            dictation = None
        elif edit_target is not None:
            dictation = history_db.clean_dictation(edit_target.get('dictation'))
        else:
            dictation = history_db.clean_dictation(data.get('dictation'))
        try:
            if regen_target is not None:
                saved = history_db.regenerate_assistant_turn(
                    sid, regen_target['assistant_message_id'], reply, quiz=quiz, diagram=diagram,
                    diagram_engine=diagram_engine, reasoning_effort=effort,
                    sources=sources, blocks=blocks, followups=followups,
                    llm_runner='pi', usage=usage,
                    sql_refs=_chat_sql_refs,
                )
                print('[regen] regenerated session=%s message=%s preset=%s turn=%s' % (sid, regen_target['assistant_message_id'], regen_preset, turn), flush=True)
            elif edit_target is not None:
                saved = history_db.replace_edited_turn(
                    sid, edit_target['id'], turn, text, reply, quiz=quiz, diagram=diagram,
                    diagram_engine=diagram_engine, reasoning_effort=effort,
                    sources=sources, blocks=blocks, followups=followups,
                    llm_runner='pi', usage=usage, sql_refs=_chat_sql_refs,
                )
                print('[edit] re-asked session=%s message=%s turn=%s' % (sid, edit_target['id'], turn), flush=True)
            else:
                saved = history_db.save_turn(
                    sid, text, reply, turn_index=turn, quiz=quiz, diagram=diagram,
                    diagram_engine=diagram_engine, reasoning_effort=effort,
                    attachments=att_meta,
                    sources=sources, blocks=blocks, dictation=dictation,
                    followups=followups,
                    llm_runner='pi', usage=usage, document_ids=doc_save_ids,
                    context_refs=selection_refs, turn_id=turn_id_key or None,
                    sql_refs=_chat_sql_refs,
                )
            assistant_message_id = saved.get('assistant_message_id')
            user_message_id = saved.get('user_message_id')
            session_title = saved.get('title')
            if assistant_message_id is not None:
                try:
                    if turn_citations:
                        source_ingest.replace_message_citations(assistant_message_id, sid, turn_citations)
                    else:
                        source_ingest.replace_message_citations(assistant_message_id, sid, [])
                except Exception as _cite_save_err:
                    print('[citations] save failed message=%s: %r' % (assistant_message_id, _cite_save_err), flush=True)
            # Consume pending notes only after the turn is durably saved, so a failed Pi
            # call keeps them for the retry. Edit-and-resend replaces the latest assistant
            # row, making any older pending notes stale, so clear them on success.
            with SESS_LOCK:
                cur_notes = list(sess.get('pending_notes') or [])
                if edit_target is not None:
                    sess['pending_notes'] = []
                elif notes:
                    for _used_note in notes:
                        try: cur_notes.remove(_used_note)
                        except ValueError: pass
                    sess['pending_notes'] = cur_notes[-8:]
        except Exception as e:
            if turn_id_key and edit_target is None and regen_target is None:
                try:
                    import idempotency_db
                    if idempotency_db.is_turn_conflict(e):
                        _rep = idempotency_db.find_saved_turn(sid, turn_id_key)
                        if _rep and self._send_chat_replay(_rep, sid, data):
                            return
                except Exception:
                    pass
            print('[db] save turn failed session=%s: %r' % (sid, e), flush=True)
        if assistant_message_id is not None:
            try:
                new_review_items = history_db.review_items_for_message(assistant_message_id, session_id=sid)
            except Exception as e:
                new_review_items = []
                print('[review] item hydration failed session=%s: %r' % (sid, e), flush=True)
            if quiz is not None:
                try:
                    schedule_hint_pregeneration(assistant_message_id)
                except Exception as e:
                    print('[pregen] schedule failed session=%s: %r' % (sid, e), flush=True)
        if want_pi:
            try:
                diagram_job = start_diagram_job(text, reply, quiz, diagram, raw_reply, sid, recovery=recovery, message_id=assistant_message_id, style=_diagram_style)
                print('[pi] job %s queued for session=%s (raw_diagram=%s, recovery=%s)' % (diagram_job, sid, bool(diagram), recovery), flush=True)
                if assistant_message_id is not None:
                    try:
                        history_db.set_message_diagram_job(assistant_message_id, diagram_job)
                    except Exception as e:
                        print('[db] diagram job link failed: %r' % (e,), flush=True)
            except Exception as e:
                print('[pi] could not queue illustrator job: %r' % (e,), flush=True)
                diagram_job = None
                if not diagram and reply in ('Take a look at the diagram.', 'Let me walk through the idea.'):
                    reply = 'Let me explain that step by step.'
                    if assistant_message_id is not None:
                        try:
                            history_db.update_message_content(assistant_message_id, reply)
                        except Exception:
                            pass
                if diagram_engine == 'pi-pending':
                    diagram_engine = ('llm' if diagram else None)
                    if assistant_message_id is not None:
                        try:
                            history_db.update_message_diagram(assistant_message_id, diagram, diagram_engine)
                        except Exception:
                            pass
        if visual_refs:
            _note = ('[Visual coherence guard: your previous reply referred to a picture or diagram, but no diagram was displayed with that reply, so the learner did not see one. '
                     'The spoken text was rewritten to stand on its own. Never claim a picture or diagram was shown unless a DIAGRAM block is present in that reply or a diagram is visible in the conversation. '
                     + ('A replacement illustration is being prepared asynchronously; do not depend on it until the final SVG note arrives.]' if diagram_job else 'No picture is available for that reply; keep follow-up explanations text-based.]'))
            with SESS_LOCK:
                _sess = sessions.get(_tkey(sid))
                if _sess is not None:
                    _sess.setdefault('pending_notes', []).append(_note)
        tool_actions = []
        try:
            _raw_actions = r.get('actions') if isinstance(r.get('actions'), list) else []
            if _raw_actions:
                import zivo_chat_tools
                tool_actions = zivo_chat_tools.execute_actions(
                    _raw_actions, sid=sid, atts=atts, doc_save_ids=doc_save_ids,
                    assistant_message_id=assistant_message_id, is_guest=_chat_is_guest,
                )
                print('[chat_tools] session=%s executed=%s' % (
                    sid, ','.join('%s:%s' % (a.get('tool'), 'ok' if a.get('ok') else 'fail') for a in tool_actions)), flush=True)
        except Exception as _ta_err:
            print('[chat_tools] execute failed session=%s: %r' % (sid, _ta_err), flush=True)
        if (cached_answer is None and answer_cache_key_val and cache_eligible and not want_pi and not diagram_job
                and not sources and not visual_refs and not recovery and reply and not turn_citations
                and not tool_calls and not tool_actions and not memory_result.get('profile_updated') and not memory_result.get('memories_added')):
            try:
                if history_db.put_answer_cache(answer_cache_key_val, session_id=sid, question=text, reply=reply,
                                               quiz=quiz, diagram=diagram, diagram_engine=diagram_engine, blocks=blocks,
                                               followups=followups, learning_path=active_path,
                                               reasoning_effort=effort, source_hashes=att_source_hashes):
                    answer_cache_meta = {'hit': False, 'stored': True, 'key': answer_cache_key_val[:16]}
                    print('[cache] stored answer cache session=%s key=%s' % (sid, answer_cache_meta['key']), flush=True)
            except Exception as e:
                print('[cache] answer cache store failed session=%s: %r' % (sid, e), flush=True)
        learning_result = {'rough_patch': None, 'recurring_misconception': '', 'lesson': lesson, 'context_used': _lc_used}
        learning_state = _lc_state
        try:
            learning_state, _lc_prefs_new, learning_result = chat_learning.apply_turn(
                _lc_state, _lc_prefs, lesson=lesson, user_text=text, reply=reply,
                message_id=assistant_message_id, turn_index=turn, path=active_path, quiz=quiz)
            if isinstance(learning_result, dict):
                learning_result['context_used'] = _lc_used
            if _lc_prefs_new and isinstance(_lc_prefs_new, dict) and _lc_prefs_new != _lc_prefs:
                try:
                    chat_learning.save_prefs(lambda _p: _lc_prefs_new)
                except Exception:
                    pass
        except Exception as _lc_apply_err:
            print('[learning_chat] apply failed session=%s: %r' % (sid, _lc_apply_err), flush=True)
            learning_state = _lc_state
        meta_learning = None
        try:
            if isinstance(learning_state, dict):
                meta_learning = chat_learning.normalize_state(learning_state)
        except Exception:
            meta_learning = learning_state if isinstance(learning_state, dict) else None
        with SESS_LOCK:
            sess['last_effort'] = effort; sess['last_used'] = time.time()
            sess['learning_path'] = active_path
            sess['learning_paths_archive'] = path_archive
            if diagram or diagram_job:
                sess['last_diagram_turn'] = turn
            if compactions:
                last_c = dict(compactions[-1])
                last_c['at'] = time.time()
                sess['last_compaction'] = last_c
            meta_snapshot = {'last_effort': sess.get('last_effort'),
                             'last_diagram_turn': sess.get('last_diagram_turn'),
                             'last_compaction': sess.get('last_compaction'),
                             'pending_notes': list(sess.get('pending_notes') or []),
                             'turn': sess.get('turn'),
                             'persona': persona}
            if meta_learning is not None:
                meta_snapshot['learning_chat'] = meta_learning
            if active_path is not None:
                meta_snapshot['learning_path'] = active_path
            if path_archive:
                meta_snapshot['learning_paths_archive'] = path_archive
        if assistant_message_id is not None:
            try:
                history_db.update_session_meta(sid, meta_snapshot)
            except Exception as e:
                print('[db] session meta failed session=%s: %r' % (sid, e), flush=True)
        if _tts_job is not None:
            try:
                _tts_out = synthesize_streamed_reply(
                    _tts_job['text'], voice_speed,
                    voice=_tts_job['voice'], lang=_tts_job['lang']) or {}
                audio = _tts_out.get('audio_b64')
                tts_sec = float(_tts_out.get('secs') or 0.0)
                adur = float(_tts_out.get('adur') or 0.0)
                speech_timing = _tts_out.get('timing')
                tts_streamed = bool(_tts_out.get('streamed'))
                tts_chunks = int(_tts_out.get('chunks') or 1)
            except Exception as _tts_exc:
                print('[tts] %s failed session=%s: %r' % (
                    'sentence 0' if _tts_job.get('sentence_mode') else 'synthesis', sid, _tts_exc), flush=True)
                audio, tts_sec, adur, speech_timing = None, 0.0, 0.0, None
                tts_error = 'Voice unavailable'
        if trace_id:
            _finish_progress(trace_id)
        try:
            emit_event('turn_finished', {'session_id': sid, 'user_message_id': user_message_id,
                                         'assistant_message_id': assistant_message_id,
                                         'session_title': session_title or '',
                                         'reply_chars': len(reply), 'has_quiz': quiz is not None,
                                         'block_count': len(blocks or []), 'diagram_job': diagram_job,
                                         'review_items': len(new_review_items or []),
                                         'edited': bool(edit_target is not None),
                                         'regenerated': bool(regen_target is not None)})
        except Exception:
            pass
        if flight_leader and flight is not None:
            self._active_answer_flight = None
            _finish_answer_flight(flight_key, flight, None)
            flight_leader = False
        print('[blocks] session=%s quiz=%s diagram=%s spoken_chars=%d%s' % (sid, int(quiz is not None), int(diagram is not None), len(reply), (' visual_guard=%d' % len(visual_refs)) if visual_refs else ''), flush=True)
        _public_blocks = blocks
        try:
            import code_verify as _cv
            _public_blocks = _cv.project_blocks(blocks, {})
        except Exception:
            _public_blocks = blocks
        companion_payload = {}
        try:
            if not selection:
                companion.sync_last_session(sid, state=learning_state, prefs=_lc_prefs,
                                            path=active_path, lesson=lesson)
            companion_payload = {
                'handoff': companion.build_handoff(lesson, learning_state, active_path, quiz=quiz),
                'closing': companion.build_closing(lesson, learning_state, active_path, proof=None, quiz=quiz,
                                                   message_id=assistant_message_id),
            }
        except Exception as _companion_err:
            print('[companion] chat payload failed session=%s: %r' % (sid, _companion_err), flush=True)
        self._send(200, {'ok':True,'session_id':sid,'transcript':text,'reply':reply,'quiz':quiz,'diagram':diagram,'diagram_engine':diagram_engine,'diagram_job':diagram_job,'visual_guard':visual_refs,'diagram_recovery':bool(recovery and diagram_job),'audio_b64':audio,'tts_error':tts_error,'voice_speed':voice_speed,
                         'companion': companion_payload,
                         'reasoning_effort':effort,'reasoning_why':effort_why,'reasoning_mode':reasoning_mode,'cache':cache_info,'llm_runner':'pi',
                         'sources':sources,'blocks':_public_blocks,'followups':followups,
                         'followup_items':followup_items,'learning_path':active_path,
                         'learning_paths_archive':path_archive,'tools_used':r.get('tools_used') or [],
                         'lesson': lesson, 'learning': learning_result,
                         'review_items':new_review_items,
                         'compactions':compactions,'dictation':dictation,'memory':memory_result,
                         'tool_actions':tool_actions,
                         'speech_timing': speech_timing,
                         'speech_segments': speech_segments,
                         'speech_part': speech_part,
                         'speech_more': speech_more,
                         'answer_cache': answer_cache_meta,
                         'tts_streamed': tts_streamed,
                         'tts_chunks': tts_chunks,
                         'voice': _voice_cfg['voice'], 'voice_language': _voice_cfg['language'],
                         'voice_fallback': bool(_voice_cfg.get('fallback')),
                         'overflow_retry': bool(r.get('overflow_retry')),
                         'edited': bool(edit_target is not None),
                         'edited_message_id': edit_target['id'] if edit_target is not None else None,
                         'regenerated': bool(regen_target is not None),
                         'regenerated_message_id': regen_target['assistant_message_id'] if regen_target is not None else None,
                         'preset': regen_preset or None,
                         'persona': persona,
                         'goal_space_id': sess.get('goal_space_id'),
                         'attachments': att_meta,
                         'document_ids': doc_save_ids,
                         'inherited_document_ids': inherited_ids,
                         'citations': turn_citations,
                         'context_refs': selection_refs,
                         'assistant_message_id':assistant_message_id,'user_message_id':user_message_id,'session_title':session_title,
                         'timings':{'asr_sec':round(asr_sec,2),'llm_sec':round(r.get('seconds', 0.0),2),'llm_first_sec':r.get('first_sec'),'diagram_sec':round(pi_sec,2),'tts_sec':round(tts_sec,2),'total_sec':round(time.time()-t0,2)},
                         'usage':usage})


if __name__ == '__main__':
    os.environ.setdefault('ZIVO_PI_WARM', '1')
    os.environ.setdefault('ZIVO_PREGEN', '1')
    os.environ.setdefault('ZIVO_ANSWER_CACHE', '1')
    try:
        _dbinfo = history_db.init_db()
        if _dbinfo.get('ok'):
            print('[db] PostgreSQL history ready: database=%s sessions=%d messages=%d' % (
                _dbinfo.get('database'), _dbinfo.get('sessions', 0), _dbinfo.get('messages', 0)), flush=True)
        else:
            print('[db] PostgreSQL history unavailable: %s' % (_dbinfo.get('error') or 'unknown error'), flush=True)
    except Exception as e:
        print('[db] PostgreSQL history unavailable: %r' % (e,), flush=True)
    # All background jobs, watchers, webhooks, and pruning run strictly on ETA workers & scheduler.
    try:
        _prof = history_db.get_learner_profile()
        llm_models.load_from_prefs((_prof or {}).get('prefs') or {})
    except Exception as _llm_err:
        print('[llm] profile selection unavailable: %r' % (_llm_err,), flush=True)
    try:
        import file_share
        file_share.start_cleanup_thread()
    except Exception as _fs_err:
        print('[file-share] cleanup loop unavailable: %r' % (_fs_err,), flush=True)

    def _temp_object_boot_sweep():
        try:
            import upload_service
            res = upload_service.cleanup_temp_objects()
            if res.get('deleted'):
                print('[upload] discarded %d stale temp object(s): %s' % (
                    int(res.get('deleted') or 0), res.get('prefixes') or {}), flush=True)
            local_removed = upload_service.cleanup_local_upload_temp_files()
            if local_removed:
                print('[upload] discarded %d stale local temp file(s)' % local_removed, flush=True)
        except Exception as _tmp_err:
            print('[upload] temp object boot sweep unavailable: %r' % (_tmp_err,), flush=True)

    threading.Thread(target=_temp_object_boot_sweep, name='zivo-temp-object-sweep', daemon=True).start()
    _sel = llm_models.active_selection()
    print('[llm] provider=%s model=%s key=%s' % (
        _sel['provider'], _sel['model'],
        'set' if llm_models.provider_available(_sel['provider']) else 'missing'), flush=True)
    print('serving Zivo tutor on http://%s:%d' % (HOST, PORT), flush=True)
    _serve_gracefully(_ZivoHTTPServer((HOST, PORT), H))
