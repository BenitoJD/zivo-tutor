import time, glob, os, numpy as np, soundfile as sf, transcribe_cpp
mp=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf'))[0]
pcm,sr=sf.read('sample_answer.wav',dtype='float32'); assert sr==16000 and pcm.ndim==1
print('TOTAL_AUDIO_S', round(len(pcm)/sr,2))
m=transcribe_cpp.Model(mp); s=m.session()
try:
  st=s.stream(language='en', family=transcribe_cpp.ParakeetBufferedStreamOptions())
except Exception as e: print('STREAM_INIT_ERR', type(e).__name__, str(e)[:500]); raise SystemExit
step=int(0.10*sr); t0=time.time(); n=0; last=''; changes=0; last_change_t=0.0; commit_t=None; all_t=[]
with st:
  for i in range(0,len(pcm),step):
    t1=time.time(); u=st.feed(pcm[i:i+step]); all_t.append(time.time()-t1)
    try:
      tx=st.text(); cur=(tx.committed or '')+'|'+(tx.tentative or '')
      if cur!=last: last=cur; changes+=1; last_change_t=time.time()-t0
    except Exception as e: pass
  t2=time.time(); u=st.finalize(); t3=time.time()
  r=st.snapshot()
print('FEED_TOTAL_SECONDS', round(t2-t0,2), 'FEED_WALL_RT_FACTOR', round((t2-t0)/(len(pcm)/sr),3))
print('FINALIZE_SECONDS', round(t3-t2,3))
print('LAST_TEXT_CHANGE_AT_S', round(last_change_t,2), 'changes', changes)
print('FINAL_TEXT', repr(r.text[:500]))
print('AFTER_LAST_AUDIO_SECONDS', round(t3-t2,3))
print('TEXT_AT_END_BEFORE_FINALIZE', repr(last[:300]))
print('MAX_FEED_MS', round(max(all_t)*1000,1), 'MEDIAN_FEED_MS', round(float(np.median(all_t))*1000,1))