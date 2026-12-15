import time, re, glob, os, numpy as np, soundfile as sf
import transcribe_cpp
from mlx_whisper import transcribe as wtranscribe
REF="Hi, I'm Atharv Deshmukh. I completed my B.Tech in electronics from VNIT Nagpur in 2024. At Persistent Systems, I built a loan default prediction model that improved recall by seventeen percent, and cut inference latency from one hundred forty milliseconds to ninety-two milliseconds."
def norm(s):
    s=s.lower(); s=re.sub(r'[^a-z0-9 ]',' ',s); s=' '.join(s.split()); s=s.replace('b tech','btech'); return s
def wer(r,h):
    r=norm(r).split(); h=norm(h).split(); dp=list(range(len(h)+1))
    for i,x in enumerate(r,1):
        prev=dp[0]; dp[0]=i
        for j,y in enumerate(h,1):
            old=dp[j]; dp[j]=min(dp[j]+1,dp[j-1]+1,prev+(x!=y)); prev=old
    return round(dp[-1]/max(1,len(r)),3), dp[-1], len(r)
mp=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf'))[0]
m=transcribe_cpp.Model(mp)
for f in ['sample_answer.wav','hard_answer.wav','hard_noisy.wav']:
    pcm,sr=sf.read(f,dtype='float32'); s=m.session(); r=s.run(pcm); s.close()
    print('PARA', f, wer(REF if 'sample' not in f else 'I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.', r.text), repr(r.text[:300]))
m.close()
for f in ['hard_answer.wav','hard_noisy.wav']:
    for model in ['mlx-community/whisper-small-mlx','mlx-community/whisper-large-v3-turbo']:
        r=wtranscribe(f,path_or_hf_repo=model,language='en',verbose=False)
        print('WHIS', f, model.split('/')[-1], wer(REF,r['text']), repr(r['text'][:250]))