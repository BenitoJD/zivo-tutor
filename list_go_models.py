import json,os,requests
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
h={'Authorization':'Bearer '+auth,'User-Agent':'voice-interview-test/1.0'}
r=requests.get('https://opencode.ai/inference/go/v1/models',headers=h,timeout=30)
print('HTTP',r.status_code); d=r.json(); print(list(d)); items=d.get('data', d if isinstance(d,list) else [])
print('NMODELS',len(items)); print(json.dumps(items[0], indent=1)[:1500])
for m in items:
  s=json.dumps(m).lower()
  if any(x in s for x in ['muse','hy4','beam','iceman','ember','subq','deepseek-v4.1-flash','deepseek-flash']):
    print(json.dumps(m)[:800])