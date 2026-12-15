import json, os, time, requests
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
url='https://opencode.ai/inference/go/openai/v1/chat/completions'
body={'model':'deepseek-v4.1-flash','reasoning_effort':'none','stream':True,'messages':[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'}],'max_tokens':80,'temperature':0.5}
h={'Authorization':'Bearer '+auth,'Content-Type':'application/json','User-Agent':'voice-interview-test/1.0','x-opencode-session':'vi-test-003'}
t0=time.time(); first=None; text=''
with requests.post(url, json=body, headers=h, stream=True, timeout=90) as r:
    print('HTTP', r.status_code)
    for line in r.iter_lines(decode_unicode=True):
        if not line or not line.startswith('data:'): continue
        data=line[5:].strip()
        if data=='[DONE]': break
        try: j=json.loads(data)
        except: continue
        ch=j.get('choices') or [{}]
        d=ch[0].get('delta',{}) if ch else {}
        c=d.get('content') or ''
        if c and first is None: first=time.time()-t0
        text+=c
print('FIRST_CONTENT_SECONDS', round(first,2) if first else None, 'TOTAL', round(time.time()-t0,2))
print('TEXT', text[:500])