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
MAX_TURNS = 5
DEFAULT_TOPIC = 'Software Engineer — Fresher'
FIRST_Q = "Hi, I'm Zivo, your interview coach. Let's begin — tell me a little about yourself and why you want this role."
sessions = {}
SESS_LOCK = threading.Lock()

def llm_chat(messages, session_id, max_tokens=90, temperature=0.5):
    body = {'model':'deepseek-v4.1-flash', 'reasoning_effort':'none', 'stream':True,
            'messages':messages, 'max_tokens':max_tokens, 'temperature':temperature}
    h = {'Authorization':'Bearer ' + AUTH, 'Content-Type':'application/json',
         'User-Agent':'voice-interview-web/1.0', 'x-opencode-session':'interview-'+session_id}
    t0 = time.time(); first = None; out = []; usage = None
    with requests.post(LLM_URL, json=body, headers=h, stream=True, timeout=120) as r:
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
        t = time.time()
        s = ASR.session(); res = s.run(pcm); s.close()
        return res.text.strip(), dur, time.time() - t
    finally:
        for p in (inpath, wavpath):
            try: os.remove(p)
            except OSError: pass

def parse_json_obj(txt):
    t = (txt or '').strip()
    if t.startswith('```'):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t); t = re.sub(r'\n?```\s*$', '', t)
    try:
        return json.loads(t)
    except Exception:
        pass
    m = re.search(r'\{.*\}', t, re.S)
    if m:
        try: return json.loads(m.group(0))
        except Exception: pass
    return None

def clean_feedback(txt):
    obj = parse_json_obj(txt)
    return obj if isinstance(obj, dict) else {'raw': txt}

class H(BaseHTTPRequestHandler):
    server_version = 'VoiceInterviewLab/1.0'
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
            self._send(200, {'ok':True,'asr':'parakeet-unified-en-0.6b-q8','llm':'deepseek-v4.1-flash (OpenCode Go)','tts':'kokoro-82m-onnx'})
        elif self.path == '/favicon.ico': self._send(204, b'')
        else: self._send(404, {'ok':False,'error':'not found'})
    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if n > 30_000_000: raise ValueError('body too large')
            data = json.loads(self.rfile.read(n) or b'{}')
            if self.path == '/api/start': self.api_start(data)
            elif self.path == '/api/answer': self.api_answer(data)
            elif self.path == '/api/feedback': self.api_feedback(data)
            else: self._send(404, {'ok':False,'error':'not found'})
        except Exception as e:
            print('ERROR', repr(e), flush=True)
            self._send(500, {'ok':False,'error':str(e)[:500]})
    def api_start(self, data):
        topic = (data.get('topic') or DEFAULT_TOPIC).strip()[:80] or DEFAULT_TOPIC
        sid = uuid.uuid4().hex
        start_sys = ("You are Zivo, a warm, direct interview coach. The candidate wants to practise: %s. "
                     "Greet them in one short sentence, then ask ONE interview question to begin. "
                     "Under 30 words. Speak directly to the candidate. Plain English, no preamble, no markdown.") % topic
        t0 = time.time(); llm_sec = 0.0; first = None; usage = {}
        try:
            r = llm_chat([{'role':'system','content':start_sys},{'role':'user','content':'Start the session.'}], sid, 80, 0.5)
            first_q = r['text'].strip() or FIRST_Q
            llm_sec = r['seconds']; first = r['first']; usage = r['usage']
        except Exception:
            first_q = FIRST_Q
        with SESS_LOCK: sessions[sid] = {'messages':[{'role':'assistant','content':first_q}],'turn':0,'created':time.time(),'topic':topic}
        audio, tt, adur = tts_b64(first_q)
        self._send(200, {'ok':True,'session_id':sid,'topic':topic,'reply':first_q,'audio_b64':audio,
                         'reply_audio_seconds':round(adur,2),'done':False,
                         'timings':{'llm_sec':round(llm_sec,2),'llm_first_sec':round(first,2) if first else None,'tts_sec':round(tt,2),'total_sec':round(time.time()-t0,2)},
                         'usage':usage})
    def api_answer(self, data):
        sid = data.get('session_id','')
        with SESS_LOCK: sess = sessions.get(sid)
        if not sess: raise ValueError('unknown session — press Start again')
        if sess['turn'] >= MAX_TURNS: raise ValueError('practice session already complete')
        t0 = time.time(); text = (data.get('text') or '').strip() or None; asr_sec = 0.0; dur = 0.0
        if text is None:
            b64 = data.get('audio_b64') or ''
            if not b64: raise ValueError('no audio received')
            text, dur, asr_sec = transcribe_upload(b64, data.get('mime') or '')
            if not text:
                self._send(200, {'ok':True,'empty':True,'transcript':'','timings':{'asr_sec':round(asr_sec,2)}}); return
        sess['messages'].append({'role':'user','content':text})
        sess['turn'] += 1
        turn = sess['turn']; final = turn >= MAX_TURNS
        topic = sess.get('topic', DEFAULT_TOPIC)
        instr = ('You are Zivo, a sharp, supportive interview coach. Topic: %s. '
                 'Evaluate ONLY the candidate’s last answer, then give the next question. '
                 'Return ONLY valid JSON with exactly these keys: '
                 '"verdict" ("strong", "almost" or "needs work"), "score" (0-10), '
                 '"strength" (one sentence, max 12 words), "improvement" (one sentence, max 14 words), '
                 '"model_answer" (a 2-3 sentence first-person model answer), '
                 '"next_question" (%s). '
                 'Be specific to what the candidate said; never invent facts; no markdown; no text outside JSON.') % (topic, 'empty string' if final else 'one short interview question on this topic, max 20 words')
        r = llm_chat([{'role':'system','content':instr}] + sess['messages'], sid, 460, 0.4)
        obj = parse_json_obj(r['text'])
        if not isinstance(obj, dict): obj = {}
        coach = {k: obj.get(k) for k in ('verdict','score','strength','improvement','model_answer')}
        if not coach.get('model_answer') and not coach.get('strength'): coach = {'raw': r['text'][:1200]}
        if final:
            reply = 'That was the last question. Let me pull together your practice report.'
        else:
            reply = (obj.get('next_question') or '').strip() or 'Can you give another example and walk me through it step by step?'
        sess['messages'].append({'role':'assistant','content':reply})
        audio, tts_sec, adur = tts_b64(reply)
        self._send(200, {'ok':True,'turn':turn,'transcript':text,'reply':reply,'coach':coach,'audio_b64':audio,'done':final,
                         'reply_audio_seconds':round(adur,2),
                         'timings':{'asr_sec':round(asr_sec,2),'llm_sec':round(r['seconds'],2),'llm_first_sec':round(r['first'],2) if r['first'] else None,'tts_sec':round(tts_sec,2),'total_sec':round(time.time()-t0,2)},
                         'usage':r['usage']})
    def api_feedback(self, data):
        sid = data.get('session_id','')
        with SESS_LOCK: sess = sessions.get(sid)
        if not sess: raise ValueError('unknown session')
        instruction = ('The practice session is over. You are Zivo, an interview coach for this topic: ' + sess.get('topic', DEFAULT_TOPIC) + '. '
                       'Return ONLY a JSON object with keys: score (integer 0-10), summary (one sentence), '
                       'strengths (array of 3 short strings), improvements (array of 3 short strings), next_steps (array of 2 short strings). '
                       'Judge only the candidate answers above and make it an interview readiness report. No markdown.')
        msgs = [{'role':'system','content':'You are Zivo, a sharp but encouraging interview coach.'}] + sess['messages'] + [{'role':'user','content':instruction}]
        r = llm_chat(msgs, sid, 400, 0.3); fb = clean_feedback(r['text'])
        self._send(200, {'ok':True,'feedback':fb,'raw':r['text'],'timings':{'llm_sec':round(r['seconds'],2)}})

if __name__ == '__main__':
    print('serving on http://127.0.0.1:%d' % PORT, flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()