import json, os, time, requests
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
url='https://opencode.ai/inference/go/openai/v1/chat/completions'
models=['deepseek-v4.1-flash','hy4-flash','hy4','muse-spark-1.3-contributor','muse-spark-1.2-contributor','muse-ember-1.1-free','subq-savant-1.4-free','iceman-contributor-free','beam-contributor']
messages=[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'}]
for m in models:
  for attempt in (1,2):
    body={'model':m,'messages':messages,'max_tokens':60,'temperature':0.5,'stream':True,'stream_options':{'include_usage':True}}
    if m!='iceman-contributor-free': body['reasoning_effort']='none'
    h={'Authorization':'Bearer '+auth,'Content-Type':'application/json','User-Agent':'voice-interview-test/1.0','x-opencode-session':'vi-bench-'+m}
    t0=time.time(); first=None; text=''; usage=None; err=None
    try:
      with requests.post(url,json=body,headers=h,stream=True,timeout=60) as r:
        if r.status_code!=200: print('RESULT',m,attempt,'HTTP',r.status_code,r.text[:200].replace('\n',' ')); continue
        for line in r.iter_lines(decode_unicode=True):
          if not line or not line.startswith('data:'): continue
          data=line[5:].strip()
          if data=='[DONE]': break
          j=json.loads(data); usage=j.get('usage') or usage
          ch=j.get('choices') or [{}]; d=ch[0].get('delta',{}) if ch else {}; c=d.get('content') or ''
          if c and first is None: first=time.time()-t0
          text+=c
        print('RESULT',m,attempt,'first',round(first,2) if first is not None else None,'total',round(time.time()-t0,2),'usage',json.dumps(usage)[:300] if usage else None,'text',repr(text[:220]))
    except Exception as e: print('RESULT',m,attempt,'ERR',type(e).__name__,str(e)[:200])