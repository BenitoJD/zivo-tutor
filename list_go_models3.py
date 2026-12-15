import json,os,requests
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
items=requests.get('https://opencode.ai/inference/go/v1/models',headers={'Authorization':'Bearer '+auth,'User-Agent':'voice-interview-test/1.0'},timeout=30).json()['data']
for m in items:
  if ('contributor' in m['id']) or ('free' in m['id']) or ('ember' in m['id']) or ('savant' in m['id']) or ('hy4' in m['id']):
    g=m.get('go',{}); print(m['id'],'|',m['name'],'| $',m.get('cost',{}).get('text',{}).get('input',{}).get('price'), '/', m.get('cost',{}).get('text',{}).get('output',{}).get('price'), '| reason', m.get('capabilities',{}).get('reasoning',{}).get('effort'), '| usage', g.get('monthly_usage'), '| training',g.get('training'),'| regions',g.get('limited_regions'))