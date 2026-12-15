import numpy as np, glob, time, os
from kokoro_onnx import Kokoro
base=os.path.expanduser('~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots')
snap=glob.glob(base+'/*')[0]
model=snap+'/onnx/model_quantized.onnx'
print('model exists', os.path.exists(model), os.path.getsize(model)/1e6)
names=['af_heart','hf_alpha','hm_omega']
voices={n: np.fromfile(snap+'/voices/'+n+'.bin', dtype=np.float32).reshape(510,256) for n in names}
np.savez('voices-small.npz', **voices)
t0=time.time(); k=Kokoro(model, 'voices-small.npz'); print('tts_load_seconds', round(time.time()-t0,2))
txt='What area of software development are you most interested in?'
t1=time.time(); audio,sr=k.create(txt, voice='af_heart', speed=1.0, lang='en-us'); t2=time.time()
print('TTS_SECONDS', round(t2-t1,2), 'AUDIO_SECONDS', round(len(audio)/sr,2), 'SR', sr)
import soundfile as sf; sf.write('reply_en.wav', audio, sr)
t3=time.time(); a2,sr2=k.create('आपको कौन सा काम सबसे ज़्यादा पसंद है?', voice='hf_alpha', speed=1.0, lang='hi'); t4=time.time()
print('HINDI_TTS_SECONDS', round(t4-t3,2), 'AUDIO_SECONDS', round(len(a2)/sr2,2))
sf.write('reply_hi.wav', a2, sr2)