import json, os, time, requests, statistics
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
url='https://opencode.ai/inference/go/openai/v1/chat/completions'
messages=[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'}]
def run(m,eff='none',attempt=1):
  body={'model':m,'messages':messages,'max_tokens':60,'temperature':0.5,'stream':True,'stream_options':{'include_usage':True}}
  if eff: body['reasoning_effort']=eff
  h={'Authorization':'Bearer '+auth,'Content-Type':'application/json','User-Agent':'voice-interview-test/1.0','x-opencode-session':'vi-bench2-'+m}
  t0=time.time(); first=None; text=''; usage=None
  try:
    with requests.post(url,json=body,headers=h,stream=True,timeout=60) as r:
      if r.status_code!=200: return {'m':m,'eff':eff,'err':str(r.status_code)+' '+r.text[:200]}
      for line in r.iter_lines(decode_unicode=True):
        if not line or not line.startswith('data:'): continue
        data=line[5:].strip()
        if data=='[DONE]': break
        j=json.loads(data); usage=j.get('usage') or usage
        ch=j.get('choices') or [{}]; d=ch[0].get('delta',{}) if ch else {}; c=d.get('content') or ''
        if c and first is None: first=time.time()-t0
        text+=c
      return {'m':m,'eff':eff,'first':round(first,2) if first else None,'total':round(time.time()-t0,2),'text':text[:200],'usage':usage or {}}
  except Exception as e: return {'m':m,'err':type(e).__name__+' '+str(e)[:200]}
results={}
for m in ['deepseek-v4.1-flash','hy4-flash','hy4']:
  arr=[]
  for i in range(1,4):
    x=run(m,'none',i); arr.append(x); print(json.dumps(x)[:600])
  results[m]=arr
print('SUMMARY')
for m,arr in results.items():
  ok=[a for a in arr if a.get('total')]; print(m, 'first', [a.get('first') for a in ok], 'total', [a.get('total') for a in ok], 'median_first', round(statistics.median([a['first'] for a in ok if a.get('first') is not None]),2) if ok else None,'median_total',round(statistics.median([a['total'] for a in ok]),2) if ok else None)
for m in ['beam-contributor','muse-spark-1.3-contributor']:
  x=run(m,'none',1); print('EXTRA', json.dumps(x)[:500])
  x=run(m,'minimal',2); print('MINIMAL', json.dumps(x)[:800])