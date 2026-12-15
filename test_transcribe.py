import time
from mlx_whisper import transcribe
t0 = time.time()
r = transcribe('sample_answer.wav', path_or_hf_repo='mlx-community/whisper-small-mlx')
t1 = time.time()
print('TRANSCRIPT:', r['text'])
print('LANG:', r.get('language'))
print('WHISPER_SECONDS:', round(t1-t0,2))