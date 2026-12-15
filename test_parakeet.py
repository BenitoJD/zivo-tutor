import time, glob, os, numpy as np, soundfile as sf, transcribe_cpp
mp=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf'))[0]
print('MODEL',mp, os.path.getsize(mp)/1e6)
t0=time.time(); m=transcribe_cpp.Model(mp); print('load_seconds', round(time.time()-t0,2))
for f in ['sample_answer.wav','hard_answer.wav','hard_noisy.wav']:
    pcm,sr=sf.read(f,dtype='float32'); print(f, 'sr',sr,'len_s',round(len(pcm)/sr,2))
    for i in range(2):
        t1=time.time(); s=m.session(); r=s.run(pcm); s.close(); dt=time.time()-t1
        print('PK', f, i, 'sec',round(dt,2), 'text', repr(r.text[:300]))
m.close()