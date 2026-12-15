import time, re, statistics
from mlx_whisper import transcribe
REF='I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'
def norm(s):
    s=s.lower().replace('pune','pune')
    s=re.sub(r'[^a-z0-9 ]',' ',s)
    return ' '.join(s.split())
def wer(ref,hyp):
    r=norm(ref).split(); h=norm(hyp).split(); n=len(r); m=len(h)
    dp=list(range(m+1))
    for i in range(1,n+1):
        prev=dp[0]; dp[0]=i
        for j in range(1,m+1):
            old=dp[j]; dp[j]=min(dp[j]+1, dp[j-1]+1, prev+(r[i-1]!=h[j-1])); prev=old
    return dp[m]/max(1,n)
models={'tiny':'mlx-community/whisper-tiny-mlx','base':'mlx-community/whisper-base-mlx','small':'mlx-community/whisper-small-mlx','large-v3-turbo-q4':'mlx-community/whisper-large-v3-turbo-q4','large-v3-turbo':'mlx-community/whisper-large-v3-turbo'}
for name,repo in models.items():
    ts=[]; r=None
    for i in range(3):
        t0=time.time(); r=transcribe('sample_answer.wav', path_or_hf_repo=repo, language='en', verbose=False); ts.append(round(time.time()-t0,2))
    txt=r['text'].strip()
    print('WHISPER_RESULT', name, 'times', ts, 'median_warm', statistics.median(ts[1:]), 'WER', round(wer(REF,txt),4), 'TEXT', repr(txt))