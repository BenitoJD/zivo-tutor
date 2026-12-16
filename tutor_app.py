#!/usr/bin/env python3
import os, json, time, glob, io, base64, subprocess, tempfile, threading, uuid, re, html as html_lib
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import numpy as np, soundfile as sf, requests

ROOT = Path(__file__).resolve().parent
LIB = ROOT / 'tcpp/transcribe-native-macos-arm64-metal'
os.environ.setdefault('TRANSCRIBE_LIBRARY', str(LIB / 'libtranscribe.dylib'))
os.environ.setdefault('DYLD_LIBRARY_PATH', str(LIB))
import transcribe_cpp
from kokoro_onnx import Kokoro
from learning_blocks import block_instructions, history_content, parse_blocks_with_issues
from file_ingest import extract_text as ingest_extract_text
from diagram_harness import generate_diagram, has_diagram_marker, pi_available, pi_cache_snapshot

PORT = int(os.environ.get('PORT', '8787'))
MP = glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf'))[0]
KS = glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*'))[0]
print('loading Parakeet...', flush=True)
ASR = transcribe_cpp.Model(MP)
print('loading Kokoro...', flush=True)
KOKORO = Kokoro(KS + '/onnx/model_quantized.onnx', str(ROOT / 'voices-small.npz'))
KOKORO_LOCK = threading.Lock()

AUTH = json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
LLM_URL = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
# OpenCode Go scopes its automatic prompt cache to x-opencode-session. One learner,
# one stable cache scope: even a brand-new chat hits the cached system prefix.
LLM_CACHE_SCOPE = os.environ.get('ZIVO_LLM_CACHE_KEY', 'zivo-tutor-main-cache')
# Quality-first: no output-token budget. 384k is DeepSeek V4.1 Flash's model maximum output.
# Every substantive question gets maximum reasoning effort; only pure greetings skip it.
LLM_MAX_OUTPUT = int(os.environ.get('ZIVO_MAX_OUTPUT', '384000'))
EFFORT_LEVELS = ('low', 'high', 'max')
FORCE_EFFORT = os.environ.get('REASONING_EFFORT', '').strip().lower()
_SIMPLE_RE = re.compile(r'^(hi|hello|hey|thanks|thank you|ok|okay|yes|no|got it|continue|next)[\s!.?]*$', re.I)
_CODE_RE = re.compile(r'(\d\s*[+\-*/=^]|\^|```|\bdef\b|\bfunction\b|\bselect\b.*\bfrom\b)')
_HARD_RE = re.compile(r'\b(?:prove|derive|calculate|solve|debug|optimize|algorithm|complexity|step[ -]by[ -]step|trace|implement|design (?:a|the)|architecture|trade-?off|analy[sz]e|evaluate|integrate|equation|theorem|probability|dynamic programming|time complexity|space complexity)\b', re.I)
_MED_RE = re.compile(r'\b(?:explain|why|how|compare|difference|example|teach me|what happens|when should|which is better|when to use|tell me about|walk me through)\b', re.I)
_WHYHOW_RE = re.compile(r'\b(?:why|how|what happens|when (?:should|would|do|does)|which (?:is|one is) better|when to use|pros and cons|trade-?offs?)\b', re.I)

CACHE_LOCK = threading.Lock()
CACHE_STATS = {'calls': 0, 'prompt_tokens': 0, 'cached_tokens': 0, 'uncached_tokens': 0, 'completion_tokens': 0, 'reasoning_tokens': 0, 'last': None}

def _cache_from_usage(usage):
    """Normalise DeepSeek/OpenCode prompt-cache accounting from one LLM response."""
    usage = usage or {}
    prompt = int(usage.get('prompt_tokens') or 0)
    details = usage.get('prompt_tokens_details') or {}
    cached = details.get('cached_tokens')
    if cached is None:
        cached = (((usage.get('opencode') or {}).get('tokens') or {}).get('cache_read'))
    cached = max(0, min(prompt, int(cached or 0)))
    comp = int(usage.get('completion_tokens') or 0)
    reasoning = int(((usage.get('completion_tokens_details') or {}).get('reasoning_tokens')) or 0)
    info = {'prompt_tokens': prompt, 'cached_tokens': cached, 'uncached_tokens': prompt - cached,
            'cache_hit_rate': round(100.0 * cached / prompt, 1) if prompt else 0.0,
            'completion_tokens': comp, 'reasoning_tokens': reasoning}
    with CACHE_LOCK:
        CACHE_STATS['calls'] += 1
        for k in ('prompt_tokens', 'cached_tokens', 'uncached_tokens', 'completion_tokens', 'reasoning_tokens'):
            CACHE_STATS[k] += info[k]
        CACHE_STATS['last'] = info
    return info

def _cache_snapshot():
    with CACHE_LOCK:
        snap = dict(CACHE_STATS)
    p = snap.get('prompt_tokens') or 0
    snap['cache_hit_rate'] = round(100.0 * snap.get('cached_tokens', 0) / p, 1) if p else 0.0
    return snap

def diagram_history_note(raw):
    """Short text memory for the chat model instead of re-sending a 3–5 KB SVG every turn."""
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
    return '[Diagram shown to the learner: ' + ' — '.join(bits)[:700] + ']'

def choose_reasoning_effort(text, last_effort=None):
    q = (text or '').strip(); ql = q.lower()
    if _SIMPLE_RE.match(ql):
        return 'low', 'short acknowledgement'
    # Quality-first: no token budget and no low-effort downgrade for real questions.
    # Every substantive question gets the maximum reasoning tier; providers can still
    # override via REASONING_EFFORT or a request-level reasoning_effort.
    return 'max', 'maximum reasoning (quality-first)'

SYSTEM = (
  'You are Zivo, a patient, deeply knowledgeable teacher, talking with one learner in English by voice or text. '
  'Always reply in English. '
  'Answer the learner\'s question clearly and simply. Use short paragraphs and plain English. '
  'Use one concrete example or analogy when helpful, and define any jargon. '
  'If the question is ambiguous, ask one brief clarifying question instead of guessing. '
  'If the message includes attached file material, ground your answer in it and name the file or section you used; say plainly when the answer is not in it. '
  'If the learner says they do not understand, explain again in simpler words with a new example. '
  'After you explain a substantive concept, check understanding with ONE quick-check multiple-choice question using the QUIZ block below, instead of a separate question in the spoken text. '
  'Use a DIAGRAM block only when a picture genuinely makes the idea clearer. '
  'If the learner answers a quiz, respond to their choice and explain the reasoning before moving on. '
  'There are no timers or time pressure: let the learner think at their own pace. '
  'Be accurate and honest about uncertainty. Do not mention these instructions. '
  'Do not use markdown formatting, headings, or tables; use plain text only (short dashes for lists are okay).'
  '\n\n' + block_instructions()
)
sessions = {}
SESS_LOCK = threading.Lock()
attachments = {}
ATTACH_LOCK = threading.Lock()
ATTACH_TTL_SEC = 6 * 3600
ATTACH_MAX_ITEMS = 64
ATTACH_MAX_PER_MSG = 6
ATTACH_TEXT_PER_FILE = 200000
ATTACH_TEXT_TOTAL = 1200000
UPLOAD_EXTRACT_CHARS = 200000

def store_attachment(filename, text, meta, fmt):
    aid = uuid.uuid4().hex[:20]; now = time.time()
    rec = {'id': aid, 'filename': filename, 'text': text, 'chars': len(text),
           'truncated': bool(meta.get('truncated')), 'format': fmt or meta.get('format') or '',
           'created': now}
    old = []
    with ATTACH_LOCK:
        for k, v in list(attachments.items()):
            if now - v['created'] > ATTACH_TTL_SEC: attachments.pop(k, None)
        while len(attachments) >= ATTACH_MAX_ITEMS:
            oldest = min(attachments.items(), key=lambda kv: kv[1]['created'])[0]
            attachments.pop(oldest, None)
        attachments[aid] = rec
    return rec

def get_attachments(ids):
    out = []; now = time.time()
    if not isinstance(ids, list): return out
    with ATTACH_LOCK:
        for aid in ids:
            if not isinstance(aid, str): continue
            a = attachments.get(aid)
            if not a: continue
            if now - a['created'] > ATTACH_TTL_SEC: attachments.pop(aid, None); continue
            if len(out) < ATTACH_MAX_PER_MSG: out.append(a)
    return out

def build_attachment_context(items):
    # Quality-first: send the full extracted text (up to 200k chars/file, 1.2M total = six full files).
    if not items: return ''
    parts = []; remaining = ATTACH_TEXT_TOTAL
    for a in items:
        if remaining <= 0: break
        take = a['text'][:min(len(a['text']), ATTACH_TEXT_PER_FILE, remaining)]
        remaining -= len(take)
        more = ''
        if len(take) < len(a['text']): more = ' [excerpt: %d of %d extracted characters shown]' % (len(take), len(a['text']))
        trunc = ' (extraction truncated)' if a.get('truncated') else ''
        parts.append('===== ATTACHED FILE: %s (format %s, %d chars%s)%s =====\n%s' % (a['filename'], a.get('format') or 'file', a['chars'], trunc, more, take))
    return '\n\n'.join(parts)

def llm_chat(messages, session_id, max_tokens=None, temperature=0.4, reasoning_effort='max'):
    # No practical completion budget: use the model's 384k output ceiling unless an explicit
    # ceiling is supplied via ZIVO_MAX_OUTPUT. Prompt caching stays (it never lowers quality).
    max_tokens = int(max_tokens or LLM_MAX_OUTPUT)
    body = {'model':'deepseek-v4.1-flash', 'reasoning_effort':reasoning_effort, 'stream':True,
            'messages':messages, 'max_tokens':max_tokens, 'temperature':temperature}
    h = {'Authorization':'Bearer ' + AUTH, 'Content-Type':'application/json',
         'User-Agent':'zivo-tutor/1.0', 'x-opencode-session':LLM_CACHE_SCOPE}
    t0 = time.time(); first = None; out = []; usage = None; finish = None
    with requests.post(LLM_URL, json=body, headers=h, stream=True, timeout=(15, 1800)) as r:
        r.encoding = 'utf-8'
        if r.status_code != 200:
            raise RuntimeError('LLM HTTP %s: %s' % (r.status_code, r.text[:200]))
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith('data:'): continue
            data = line[5:].strip()
            if data == '[DONE]': break
            j = json.loads(data); usage = j.get('usage') or usage
            ch = j.get('choices') or [{}]; choice = ch[0] if ch else {}; d = choice.get('delta', {})
            finish = choice.get('finish_reason') or finish
            c = d.get('content') or ''
            if c and first is None: first = time.time() - t0
            out.append(c)
    return {'text': ''.join(out).strip(), 'seconds': time.time() - t0,
            'first': first, 'usage': usage or {}, 'finish_reason': finish}

def tts_b64(text):
    t = time.time()
    with KOKORO_LOCK:
        audio, sr = KOKORO.create(text, voice='af_heart', speed=1.0, lang='en-us')
    buf = io.BytesIO(); sf.write(buf, audio, sr, format='WAV', subtype='PCM_16')
    secs = time.time() - t
    return base64.b64encode(buf.getvalue()).decode(), secs, len(audio) / sr

def transcribe_upload(audio_b64, mime):
    raw = base64.b64decode(audio_b64)
    ext = '.webm'
    if 'mp4' in (mime or ''): ext = '.mp4'
    elif 'wav' in (mime or ''): ext = '.wav'
    elif 'ogg' in (mime or ''): ext = '.ogg'
    fd1, inpath = tempfile.mkstemp(suffix=ext, dir=str(ROOT)); os.close(fd1)
    fd2, wavpath = tempfile.mkstemp(suffix='.wav', dir=str(ROOT)); os.close(fd2)
    try:
        with open(inpath, 'wb') as f: f.write(raw)
        r = subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',inpath,'-ar','16000','-ac','1',wavpath], capture_output=True, text=True, timeout=60)
        if r.returncode != 0: raise RuntimeError('ffmpeg: ' + (r.stderr[-300:] or 'failed'))
        pcm, sr = sf.read(wavpath, dtype='float32')
        if pcm.ndim > 1: pcm = pcm.mean(axis=1).astype('float32')
        dur = len(pcm) / 16000.0
        if dur < 0.4: return '', dur, 0.0
        t = time.time(); s = ASR.session(); res = s.run(pcm); s.close()
        return res.text.strip(), dur, time.time() - t
    finally:
        for p in (inpath, wavpath):
            try: os.remove(p)
            except OSError: pass


diagram_jobs = {}
DIAGRAM_LOCK = threading.Lock()
DIAGRAM_TTL_SEC = 86400  # long Pi runs allowed; jobs remain pollable for 24h

def _prune_diagram_jobs(now=None):
    now = now or time.time()
    for jid in [k for k, v in diagram_jobs.items() if now - v['created'] > DIAGRAM_TTL_SEC]:
        diagram_jobs.pop(jid, None)

def start_diagram_job(question, explanation, quiz, rough_svg, raw_reply, sid):
    """Kick off the slow Pi illustrator in the background; the chat replies immediately."""
    jid = uuid.uuid4().hex[:16]
    job = {'id': jid, 'status': 'pending', 'created': time.time(), 'diagram': None, 'engine': None, 'error': None, 'elapsed': None, 'usage': None, 'cache': None}
    with DIAGRAM_LOCK:
        _prune_diagram_jobs()
        diagram_jobs[jid] = job
    def run():
        t = time.time()
        try:
            res = generate_diagram(question=question, explanation=explanation, quiz=quiz, rough_svg=rough_svg, raw_reply=raw_reply)
        except Exception as e:
            res = {'ok': False, 'error': repr(e)[:400]}
        elapsed = round(time.time() - t, 2)
        usage = res.get('usage') or (res.get('run') or {}).get('usage')
        cache = res.get('cache') or (res.get('run') or {}).get('cache')
        with DIAGRAM_LOCK:
            if res.get('ok'):
                job.update(status='ready', diagram=res['svg'], engine='pi', error=None, elapsed=elapsed, usage=usage, cache=cache)
            else:
                job.update(status='failed', diagram=rough_svg, engine=('llm' if rough_svg else None), error=str(res.get('error') or 'diagram failed')[:500], elapsed=elapsed, usage=usage, cache=cache)
            job['finished'] = time.time()
        ok = bool(res.get('ok'))
        toks = ''
        if cache:
            toks = ' | tokens input=%d cacheRead=%d cacheWrite=%d output=%d reasoning=%d hit=%.1f%%' % (
                cache.get('input_tokens', 0), cache.get('cache_read_tokens', 0), cache.get('cache_write_tokens', 0),
                cache.get('output_tokens', 0), cache.get('reasoning_tokens', 0), cache.get('cache_hit_rate', 0.0))
        print('[pi] job %s %s in %.1fs%s%s' % (jid, ('ready' if ok else 'failed -> fallback'), elapsed, toks, ('' if ok else ' (' + str(res.get('error'))[:200] + ')')), flush=True)
    threading.Thread(target=run, name='pi-diagram-' + jid, daemon=True).start()
    return jid

class H(BaseHTTPRequestHandler):
    server_version = 'ZivoTutor/1.0'
    def log_message(self, fmt, *args):
        print('[%s] %s' % (time.strftime('%H:%M:%S'), fmt % args), flush=True)
    def _send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        elif isinstance(body, str): body = body.encode()
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body))); self.send_header('Cache-Control','no-store')
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path in ('/', '/index.html'):
            self._send(200, (ROOT / 'web' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path == '/upload.js':
            self._send(200, (ROOT / 'web' / 'upload.js').read_bytes(), 'application/javascript; charset=utf-8')
        elif path == '/upload.css':
            self._send(200, (ROOT / 'web' / 'upload.css').read_bytes(), 'text/css; charset=utf-8')
        elif path == '/api/cache_stats':
            self._send(200, {'ok':True, **_cache_snapshot(), 'pi': pi_cache_snapshot()})
        elif path == '/api/diagram_job':
            self.api_diagram_job()
        elif path == '/api/health':
            self._send(200, {'ok':True,'mode':'tutor','asr':'parakeet-unified-en-0.6b-q8','llm':'deepseek-v4.1-flash','reasoning':'quality-first','reasoning_levels':list(EFFORT_LEVELS),'tts':'kokoro-82m-onnx','uploads':True,'pi_diagram':pi_available(),'cache':_cache_snapshot(),'pi_cache': pi_cache_snapshot()})
        elif path == '/favicon.ico': self._send(204, b'')
        else: self._send(404, {'ok':False,'error':'not found'})
    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if n > 50_000_000: raise ValueError('body too large')
            data = json.loads(self.rfile.read(n) or b'{}')
            path = self.path.split('?', 1)[0]
            if path == '/api/chat': self.api_chat(data)
            elif path == '/api/upload': self.api_upload(data)
            else: self._send(404, {'ok':False,'error':'not found'})
        except ValueError as e:
            print('BAD REQUEST', repr(e), flush=True)
            self._send(400, {'ok':False,'error':str(e)[:500]})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:500]})
    def api_diagram_job(self):
        q = parse_qs(urlparse(self.path).query)
        jid = (q.get('id') or [''])[0].strip()
        now = time.time()
        with DIAGRAM_LOCK:
            _prune_diagram_jobs(now)
            job = diagram_jobs.get(jid)
            snap = dict(job) if job else None
        if snap is None:
            self._send(404, {'ok': False, 'error': 'diagram job not found or expired'}); return
        self._send(200, {'ok': True, 'id': snap['id'], 'status': snap['status'], 'diagram': snap.get('diagram'),
                         'engine': snap.get('engine'), 'error': snap.get('error'), 'elapsed': snap.get('elapsed'),
                         'usage': snap.get('usage'), 'cache': snap.get('cache')})
    def api_upload(self, data):
        t0 = time.time()
        filename = os.path.basename(str(data.get('filename') or 'file').strip().replace('\\', '/'))[:200] or 'file'
        mime = str(data.get('mime') or '')
        raw_b64 = data.get('b64') or ''
        if not isinstance(raw_b64, str) or not raw_b64.strip(): raise ValueError('missing file data')
        if raw_b64.startswith('data:'): raw_b64 = raw_b64.split(',', 1)[-1]
        try: raw = base64.b64decode(raw_b64, validate=False)
        except Exception: raise ValueError('invalid base64 file data')
        r = ingest_extract_text(filename, mime, raw, max_chars=UPLOAD_EXTRACT_CHARS)
        if not r.get('ok'):
            print('[upload] rejected %s: %s' % (filename, r.get('error_code')), flush=True)
            self._send(400, {'ok':False,'error':r.get('error') or 'Could not read that file', 'error_code':r.get('error_code')}); return
        rec = store_attachment(filename, r['text'], r.get('meta') or {}, r.get('meta',{}).get('format'))
        preview = r['text'][:280] + ('…' if len(r['text']) > 280 else '')
        print('[upload] session-file %s id=%s chars=%d truncated=%s in %.2fs' % (filename, rec['id'], rec['chars'], rec['truncated'], time.time()-t0), flush=True)
        self._send(200, {'ok':True, 'id':rec['id'], 'filename':filename, 'chars':rec['chars'], 'preview':preview, 'truncated':rec['truncated'], 'format':rec['format']})

    def api_chat(self, data):
        t0 = time.time()
        sid = (data.get('session_id') or '').strip() or uuid.uuid4().hex
        with SESS_LOCK:
            sess = sessions.get(sid)
            if sess is None:
                sess = {'messages': [], 'created': time.time()}; sessions[sid] = sess
        raw_text = (data.get('text') or '').strip() or None; asr_sec = 0.0; dur = 0.0
        att_ids = data.get('attachments') or []
        if not isinstance(att_ids, list): att_ids = []
        atts = get_attachments(att_ids)
        if att_ids and not atts:
            self._send(400, {'ok':False,'error':'Attachment expired or missing — please upload it again.'}); return
        text = raw_text
        if text is None and atts: text = 'Please look at the attached material and help me understand it.'
        if text is None:
            b64 = data.get('audio_b64') or ''
            if not b64: raise ValueError('no message or audio received')
            text, dur, asr_sec = transcribe_upload(b64, data.get('mime') or '')
            if not text:
                self._send(200, {'ok':True,'empty':True,'session_id':sid,'quiz':None,'diagram':None,'timings':{'asr_sec':round(asr_sec,2)}}); return
        user_content = text
        if atts:
            actx = build_attachment_context(atts)
            user_content = text + '\n\n[The learner attached the following material. Ground your answer in it where relevant, name the file, and say if the answer is not in it.]\n\n' + actx
            print('[upload] using %d attachment(s) (%d chars) for session=%s' % (len(atts), len(actx), sid), flush=True)
        with SESS_LOCK: sess['messages'].append({'role':'user','content':user_content})
        effort, effort_why = choose_reasoning_effort(text, sess.get('last_effort'))
        if FORCE_EFFORT in EFFORT_LEVELS:
            effort, effort_why = FORCE_EFFORT, 'REASONING_EFFORT env override'
        if data.get('reasoning_effort') in EFFORT_LEVELS:
            effort, effort_why = data['reasoning_effort'], 'request override'
        print('[chat] effort=%s why=%s chars=%d' % (effort, effort_why, len(text)), flush=True)
        msgs = [{'role':'system','content':SYSTEM}] + sess['messages']
        # Quality-first: no completion budget; every substantive turn runs at max reasoning (or an explicit override).
        r = llm_chat(msgs, sid, reasoning_effort=effort, max_tokens=LLM_MAX_OUTPUT); raw_reply = r['text'].strip()
        cache_info = _cache_from_usage(r.get('usage'))
        print('[cache] prompt=%d cached=%d (%.1f%% hit) uncached=%d completion=%d reasoning=%d' % (cache_info['prompt_tokens'], cache_info['cached_tokens'], cache_info['cache_hit_rate'], cache_info['uncached_tokens'], cache_info['completion_tokens'], cache_info['reasoning_tokens']), flush=True)
        if not raw_reply and r.get('finish_reason') == 'length':
            print('[chat] effort=%s returned no text at the %d-token model ceiling; retrying once' % (effort, LLM_MAX_OUTPUT), flush=True)
            r = llm_chat(msgs, sid, reasoning_effort=effort, max_tokens=LLM_MAX_OUTPUT); raw_reply = r['text'].strip()
            cache_info = _cache_from_usage(r.get('usage'))
            print('[cache] retry prompt=%d cached=%d (%.1f%% hit) uncached=%d' % (cache_info['prompt_tokens'], cache_info['cached_tokens'], cache_info['cache_hit_rate'], cache_info['uncached_tokens']), flush=True)
        if not raw_reply: raise RuntimeError('empty LLM reply (finish_reason=%s, max_tokens=%d)' % (r.get('finish_reason'), LLM_MAX_OUTPUT))
        try:
            parsed, block_issues = parse_blocks_with_issues(raw_reply)
        except Exception as e:
            print('[blocks] session=%s parser crashed: %r' % (sid, e), flush=True)
            raise RuntimeError('could not parse LLM reply blocks')
        if block_issues:
            print('[blocks] session=%s parse issues: %s' % (sid, ' | '.join(block_issues)), flush=True)
        reply = parsed['text']; quiz = parsed['quiz']; diagram = parsed['diagram']
        if not reply:
            # A reply made only of blocks (or whose blocks failed validation) has
            # no spoken text. Give TTS a short safe lead-in, never raw markup.
            if quiz: reply = 'Let us check that with a quick question.'
            elif diagram: reply = 'Take a look at the diagram.'
            else: raise RuntimeError('empty LLM reply after block parsing')
            print('[blocks] session=%s empty spoken text; using fallback' % sid, flush=True)
        pi_sec = 0.0; diagram_job = None; diagram_engine = 'llm' if diagram else None
        # Pi coding-agent harness: Zivo's rough diagram is redrawn by a real illustrator agent.
        # It can take a minute or two, so the chat reply + voice return immediately; the
        # frontend polls /api/diagram_job?id=... and swaps in the premium SVG when ready.
        want_pi = (diagram or has_diagram_marker(raw_reply)) and os.environ.get('ZIVO_PI_DIAGRAM', '1') != '0' and pi_available()
        if want_pi:
            try:
                diagram_job = start_diagram_job(text, reply, quiz, diagram, raw_reply, sid)
                diagram_engine = 'pi-pending'
                print('[pi] job %s queued for session=%s (raw_diagram=%s)' % (diagram_job, sid, bool(diagram)), flush=True)
            except Exception as e:
                print('[pi] could not queue illustrator job: %r' % (e,), flush=True)
                diagram_job = None
        if not diagram and not diagram_job and reply == 'Take a look at the diagram.':
            reply = 'Let me explain that step by step.'
        hist_reply = reply; hist_diagram = diagram
        if diagram or diagram_job:
            # Quality-first: keep the full validated diagram plus its short description in
            # history so follow-up questions can see exactly what was drawn. Prompt caching
            # makes the extra context cheap; no tokens are deliberately withheld.
            hist_reply = (reply + '\n\n' + diagram_history_note(diagram or raw_reply)).strip()
        with SESS_LOCK:
            sess['messages'].append({'role':'assistant','content':history_content(hist_reply, quiz, hist_diagram)}); sess['last_effort'] = effort
        audio, tts_sec, adur = tts_b64(reply)
        if quiz or diagram:
            print('[blocks] session=%s quiz=%s diagram=%s spoken_chars=%d' % (sid, int(quiz is not None), int(diagram is not None), len(reply)), flush=True)
        self._send(200, {'ok':True,'session_id':sid,'transcript':text,'reply':reply,'quiz':quiz,'diagram':diagram,'diagram_engine':diagram_engine,'diagram_job':diagram_job,'audio_b64':audio,
                         'reasoning_effort':effort,'reasoning_why':effort_why,'cache':cache_info,
                         'timings':{'asr_sec':round(asr_sec,2),'llm_sec':round(r['seconds'],2),'llm_first_sec':round(r['first'],2) if r['first'] else None,'diagram_sec':round(pi_sec,2),'tts_sec':round(tts_sec,2),'total_sec':round(time.time()-t0,2)},
                         'usage':r['usage']})

if __name__ == '__main__':
    print('serving Zivo tutor on http://127.0.0.1:%d' % PORT, flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
