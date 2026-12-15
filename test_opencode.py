import json, os, time, urllib.request
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
url='https://opencode.ai/inference/go/openai/v1/chat/completions'
body={
 'model':'deepseek-v4.1-flash',
 'messages':[
   {'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},
   {'role':'user','content':'Candidate answer: I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'}
 ],
 'max_tokens':80,
 'temperature':0.5
}
req=urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Authorization':'Bearer '+auth,'Content-Type':'application/json','User-Agent':'voice-interview-test/1.0','x-opencode-session':'vi-test-001'})
t0=time.time()
try:
    r=json.load(urllib.request.urlopen(req, timeout=90)); dt=time.time()-t0
    print('SECONDS', round(dt,2)); print('TOPKEYS', list(r.keys())); print('USAGE', r.get('usage')); print('MODEL', r.get('model'))
    c=r['choices'][0]['message']; print('MESSAGE_KEYS', list(c.keys())); print('CONTENT', repr(c.get('content'))[:1000]); print('REASONING', repr(c.get('reasoning_content'))[:500])
except Exception as e:
    print('ERR', type(e).__name__, str(e)[:1000])