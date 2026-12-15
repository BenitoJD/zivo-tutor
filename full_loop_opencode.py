import json, os, time, glob, requests, soundfile as sf
from mlx_whisper import transcribe
from kokoro_onnx import Kokoro
t0=time.time(); r=transcribe('sample_answer.wav', path_or_hf_repo='mlx-community/whisper-small-mlx'); answer=r['text'].strip(); t1=time.time()
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
url='https://opencode.ai/inference/go/openai/v1/chat/completions'
body={'model':'deepseek-v4.1-flash','reasoning_effort':'none','stream':True,'messages':[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: '+answer}],'max_tokens':80,'temperature':0.5}
h={'Authorization':'Bearer '+auth,'Content-Type':'application/json','User-Agent':'voice-interview-test/1.0','x-opencode-session':'vi-full-loop-001'}
t2=time.time(); first=None; q=''; usage=None
with requests.post(url, json=body, headers=h, stream=True, timeout=90) as rr:
    for line in rr.iter_lines(decode_unicode=True):
        if not line or not line.startswith('data:'): continue
        data=line[5:].strip()
        if data=='[DONE]': break
        j=json.loads(data); usage=j.get('usage') or usage
        ch=j.get('choices') or [{}]; d=ch[0].get('delta',{}) if ch else {}; c=d.get('content') or ''
        if c and first is None: first=time.time()-t2
        q+=c
t3=time.time()
snap=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*'))[0]
k=Kokoro(snap+'/onnx/model_quantized.onnx', 'voices-small.npz')
t4=time.time(); audio,sr=k.create(q.strip(), voice='af_heart', speed=1.0, lang='en-us'); t5=time.time(); sf.write('followup_oc.wav', audio, sr)
print('--- OPENCODE GO FULL TURN ---')
print('whisper_seconds', round(t1-t0,2))
print('llm_first_content_seconds', round(first,2) if first else None, 'llm_total_seconds', round(t3-t2,2))
print('tts_seconds', round(t5-t4,2), 'reply_audio_seconds', round(len(audio)/sr,2))
print('total_after_answer_seconds', round((t1-t0)+(t3-t2)+(t5-t4),2))
print('QUESTION:', q.strip())
print('USAGE:', usage)