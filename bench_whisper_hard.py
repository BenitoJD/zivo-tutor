import time, re, statistics
from mlx_whisper import transcribe
REF="Hi, I'm Atharv Deshmukh. I completed my B.Tech in electronics from VNIT Nagpur in 2024. At Persistent Systems, I built a loan default prediction model that improved recall by seventeen percent, and cut inference latency from one hundred forty milliseconds to ninety-two milliseconds."
def norm(s): return ' '.join(re.sub(r'[^a-z0-9 ]',' ',s.lower()).split())
def wer(r,h):
    r=norm(r).split(); h=norm(h).split(); dp=list(range(len(h)+1))
    for i,x in enumerate(r,1):
        prev=dp[0]; dp[0]=i
        for j,y in enumerate(h,1):
            old=dp[j]; dp[j]=min(dp[j]+1,dp[j-1]+1,prev+(x!=y)); prev=old
    return round(dp[-1]/max(1,len(r)),3)
models={'tiny':'mlx-community/whisper-tiny-mlx','base':'mlx-community/whisper-base-mlx','small':'mlx-community/whisper-small-mlx','large-v3-turbo-q4':'mlx-community/whisper-large-v3-turbo-q4','large-v3-turbo':'mlx-community/whisper-large-v3-turbo'}
for name,repo in models.items():
    for f in ['hard_answer.wav','hard_noisy.wav']:
        t0=time.time(); r=transcribe(f,path_or_hf_repo=repo,language='en',verbose=False); dt=time.time()-t0
        txt=r['text'].strip(); print('HARD',name,f,'sec',round(dt,2),'WER',wer(REF,txt),'TEXT',repr(txt))