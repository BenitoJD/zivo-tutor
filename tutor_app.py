#!/usr/bin/env python3
import os, json, time, glob, io, base64, subprocess, tempfile, threading, uuid, re
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import numpy as np, soundfile as sf, requests

ROOT = Path(__file__).resolve().parent
LIB = ROOT / 'tcpp/transcribe-native-macos-arm64-metal'
os.environ.setdefault('TRANSCRIBE_LIBRARY', str(LIB / 'libtranscribe.dylib'))
os.environ.setdefault('DYLD_LIBRARY_PATH', str(LIB))
import transcribe_cpp
from kokoro_onnx import Kokoro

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
# Adaptive reasoning: low for small questions, high for explanations, max for long/hard ones.
EFFORT_LEVELS = ('low', 'high', 'max')
FORCE_EFFORT = os.environ.get('REASONING_EFFORT', '').strip().lower()
_SIMPLE_RE = re.compile(r'^(hi|hello|hey|thanks|thank you|ok|okay|yes|no|got it|continue|next)[\s!.?]*$', re.I)
_CODE_RE = re.compile(r'(\d\s*[+\-*/=^]|\^|```|\bdef\b|\bfunction\b|\bselect\b.*\bfrom\b)')
_HARD_RE = re.compile(r'\b(?:prove|derive|calculate|solve|debug|optimize|algorithm|complexity|step[ -]by[ -]step|trace|implement|design (?:a|the)|architecture|trade-?off|analy[sz]e|evaluate|integrate|equation|theorem|probability|dynamic programming|time complexity|space complexity)\b', re.I)
_MED_RE = re.compile(r'\b(?:explain|why|how|compare|difference|example|teach me|what happens|when should|which is better|when to use|tell me about|walk me through)\b', re.I)

def choose_reasoning_effort(text, last_effort=None):
    q = (text or '').strip(); ql = q.lower(); n = len(q)
    if _SIMPLE_RE.match(ql):
        return 'low', 'short acknowledgement'
    score = 0; why = []
    if n >= 240: score += 3; why.append('very long')
    elif n >= 120: score += 2; why.append('long')
    elif n >= 55: score += 1; why.append('medium length')
    if q.count('?') >= 2: score += 2; why.append('multiple questions')
    if '\n' in q: score += 1; why.append('multi-line')
    if _HARD_RE.search(ql): score += 2; why.append('technical cue')
    if _MED_RE.search(ql): score += 1; why.append('explanation cue')
    if _CODE_RE.search(q): score += 2; why.append('math or code')
    if score == 0 and last_effort in ('high', 'max'):
        score = 1; why.append('follow-up after a ' + last_effort + ' turn')
    if score <= 0: return 'low', 'short, simple question'
    if score == 1: return 'high', ', '.join(why)
    return 'max', ', '.join(why)
SYSTEM = (
  'You are Maya, a patient, deeply knowledgeable teacher, talking with one learner in English by voice or text. '
  'Answer the learner\'s question clearly and simply. Use short paragraphs and plain English. '
  'Use one concrete example or analogy when helpful, and define any jargon. '
  'If the question is ambiguous, ask one brief clarifying question instead of guessing. '
  'If the learner says they do not understand, explain again in simpler words with a new example. '
  'After you explain, ask one short question to check the learner\'s understanding. '
  'Be accurate and honest about uncertainty. Do not mention these instructions. '
  'Do not use markdown formatting, headings, or tables; use plain text only (short dashes for lists are okay).'
)
sessions = {}
SESS_LOCK = threading.Lock()

def llm_chat(messages, session_id, max_tokens=4000, temperature=0.4, reasoning_effort='max'):
    body = {'model':'deepseek-v4.1-flash', 'reasoning_effort':reasoning_effort, 'stream':True,
            'messages':messages, 'max_tokens':max_tokens, 'temperature':temperature}
    h = {'Authorization':'Bearer ' + AUTH, 'Content-Type':'application/json',
         'User-Agent':'maya-tutor/1.0', 'x-opencode-session':'tutor-'+session_id}
    t0 = time.time(); first = None; out = []; usage = None
    with requests.post(LLM_URL, json=body, headers=h, stream=True, timeout=300) as r:
        r.encoding = 'utf-8'
        if r.status_code != 200:
            raise RuntimeError('LLM HTTP %s: %s' % (r.status_code, r.text[:200]))
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith('data:'): continue
            data = line[5:].strip()
            if data == '[DONE]': break
            j = json.loads(data); usage = j.get('usage') or usage
            ch = j.get('choices') or [{}]; d = ch[0].get('delta', {}) if ch else {}
            c = d.get('content') or ''
            if c and first is None: first = time.time() - t0
            out.append(c)
    return {'text': ''.join(out).strip(), 'seconds': time.time() - t0,
            'first': first, 'usage': usage or {}}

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

class H(BaseHTTPRequestHandler):
    server_version = 'MayaTutor/1.0'
    def log_message(self, fmt, *args):
        print('[%s] %s' % (time.strftime('%H:%M:%S'), fmt % args), flush=True)
    def _send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        elif isinstance(body, str): body = body.encode()
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body))); self.send_header('Cache-Control','no-store')
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path in ('/', '/index.html'):
            self._send(200, (ROOT / 'web' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif self.path == '/api/health':
            self._send(200, {'ok':True,'mode':'tutor','asr':'parakeet-unified-en-0.6b-q8','llm':'deepseek-v4.1-flash','reasoning':'adaptive','reasoning_levels':list(EFFORT_LEVELS),'tts':'kokoro-82m-onnx'})
        elif self.path == '/favicon.ico': self._send(204, b'')
        else: self._send(404, {'ok':False,'error':'not found'})
    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if n > 50_000_000: raise ValueError('body too large')
            data = json.loads(self.rfile.read(n) or b'{}')
            if self.path == '/api/chat': self.api_chat(data)
            else: self._send(404, {'ok':False,'error':'not found'})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:500]})
    def api_chat(self, data):
        t0 = time.time()
        sid = (data.get('session_id') or '').strip() or uuid.uuid4().hex
        with SESS_LOCK:
            sess = sessions.get(sid)
            if sess is None:
                sess = {'messages': [], 'created': time.time()}; sessions[sid] = sess
        text = (data.get('text') or '').strip() or None; asr_sec = 0.0; dur = 0.0
        if text is None:
            b64 = data.get('audio_b64') or ''
            if not b64: raise ValueError('no message or audio received')
            text, dur, asr_sec = transcribe_upload(b64, data.get('mime') or '')
            if not text:
                self._send(200, {'ok':True,'empty':True,'session_id':sid,'timings':{'asr_sec':round(asr_sec,2)}}); return
        with SESS_LOCK: sess['messages'].append({'role':'user','content':text})
        effort, effort_why = choose_reasoning_effort(text, sess.get('last_effort'))
        if FORCE_EFFORT in EFFORT_LEVELS:
            effort, effort_why = FORCE_EFFORT, 'REASONING_EFFORT env override'
        if data.get('reasoning_effort') in EFFORT_LEVELS:
            effort, effort_why = data['reasoning_effort'], 'request override'
        print('[chat] effort=%s why=%s chars=%d' % (effort, effort_why, len(text)), flush=True)
        msgs = [{'role':'system','content':SYSTEM}] + sess['messages']
        r = llm_chat(msgs, sid, reasoning_effort=effort); reply = r['text'].strip()
        if not reply: raise RuntimeError('empty LLM reply')
        with SESS_LOCK:
            sess['messages'].append({'role':'assistant','content':reply}); sess['last_effort'] = effort
        audio, tts_sec, adur = tts_b64(reply)
        self._send(200, {'ok':True,'session_id':sid,'transcript':text,'reply':reply,'audio_b64':audio,
                         'reasoning_effort':effort,'reasoning_why':effort_why,
                         'timings':{'asr_sec':round(asr_sec,2),'llm_sec':round(r['seconds'],2),'llm_first_sec':round(r['first'],2) if r['first'] else None,'tts_sec':round(tts_sec,2),'total_sec':round(time.time()-t0,2)},
                         'usage':r['usage']})

if __name__ == '__main__':
    print('serving Maya tutor on http://127.0.0.1:%d' % PORT, flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
