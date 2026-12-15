import json,os,requests
auth=json.load(open(os.path.expanduser('~/.local/share/opencode/auth.json')))['opencode-go']['key']
r=requests.get('https://opencode.ai/inference/go/v1/models',headers={'Authorization':'Bearer '+auth,'User-Agent':'voice-interview-test/1.0'},timeout=30)
items=r.json()['data']; print('KEYS',list(items[0].keys()))
targets=['deepseek-v4.1-flash','muse-spark-1.2-contributor','muse-spark-1.3-contributor','hy4-flash','hy4-preview','beam-contributor-free','beam-contributor','iceman-contributor-free','muse-ember-1.1-free','subq-savant-1.4-free']
for m in items:
  if m['id'] in targets or any(x in m['id'] for x in ['hy4','beam','iceman','ember','savant']):
    c=m.get('cost',{}); t=c.get('text',{}); i=t.get('input',{}); o=t.get('output',{})
    print('ID',m['id'],'|',m.get('name'),'| in',i.get('price'),'out',o.get('price'),'| reason',m.get('capabilities',{}).get('reasoning',{}).get('effort'),'| go',json.dumps(m.get('go') or m.get('limits') or m.get('limit'))[:500])
    extra={k:v for k,v in m.items() if k not in ['id','object','created','owned_by','name','canonical_id','type','description','family','open_weights','knowledge','release_date','last_updated','modalities','capabilities','limit','cost']}
    print('  EXTRA', json.dumps(extra)[:700])