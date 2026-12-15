import requests, base64, json, time
base='http://127.0.0.1:8787'
j=requests.post(base+'/api/start',json={}).json(); sid=j['session_id']
print('START', j['reply'][:120], 'audio_b64_len', len(j.get('audio_b64','')), 'timings', j.get('timings'))
b=base64.b64encode(open('sample_answer.wav','rb').read()).decode()
t=time.time(); r=requests.post(base+'/api/answer',json={'session_id':sid,'audio_b64':b,'mime':'audio/wav'},timeout=180).json(); print('ANSWER_SECONDS',round(time.time()-t,2))
print('TRANSCRIPT', r.get('transcript')); print('REPLY', r.get('reply')); print('TIMINGS', r.get('timings')); print('DONE', r.get('done'), 'AUDIO_LEN', len(r.get('audio_b64','')))
r2=requests.post(base+'/api/answer',json={'session_id':sid,'text':'I built the ticket booking website in Python. My main job was the seat availability logic and fixing a race condition where two users could book the same seat.'},timeout=180).json()
print('TURN2 TRANSCRIPT', r2.get('transcript')); print('TURN2 REPLY', r2.get('reply')); print('TURN2 TIMINGS', r2.get('timings')); print('DONE', r2.get('done'))
fb=requests.post(base+'/api/feedback',json={'session_id':sid},timeout=180).json(); print('FEEDBACK', json.dumps(fb)[:1500])