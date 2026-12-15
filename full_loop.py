import time, glob, os, numpy as np, soundfile as sf
from mlx_whisper import transcribe
from mlx_lm import load, stream_generate
from kokoro_onnx import Kokoro
t0=time.time()
r=transcribe('sample_answer.wav', path_or_hf_repo='mlx-community/whisper-small-mlx')
answer=r['text'].strip()
t1=time.time()
model, tok=load('mlx-community/Qwen3-1.7B-4bit')
messages=[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: '+answer}]
prompt=tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=False, enable_thinking=False)
t2=time.time(); first=None; q=''
for x in stream_generate(model, tok, prompt=prompt, max_tokens=60):
    if first is None: first=time.time()-t2
    q+=x.text
t3=time.time()
snap=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*'))[0]
k=Kokoro(snap+'/onnx/model_quantized.onnx', 'voices-small.npz')
t4=time.time(); audio,sr=k.create(q.strip(), voice='af_heart', speed=1.0, lang='en-us'); t5=time.time()
sf.write('followup_en.wav', audio, sr)
print('--- FULL TURN ---')
print('answer_wav_seconds', 12.26)
print('whisper_seconds', round(t1-t0,2))
print('llm_seconds', round(t3-t2,2), 'first_token', round(first,2))
print('tts_seconds', round(t5-t4,2), 'reply_audio_seconds', round(len(audio)/sr,2))
print('total_after_answer_seconds', round((t1-t0)+(t3-t2)+(t5-t4),2))
print('QUESTION:', q.strip())
print('TRANSCRIPT:', answer)