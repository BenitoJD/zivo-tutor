import time
from mlx_lm import load, stream_generate
MODEL='mlx-community/Qwen3-1.7B-4bit'
t0=time.time(); model,tokenizer=load(MODEL); print('load_seconds', round(time.time()-t0,2))
messages=[{'role':'system','content':'You are a concise interview coach for Indian freshers. Reply with ONE short follow-up question, max 15 words. No preamble.'},{'role':'user','content':'Candidate answer: I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website. I am good at problem solving and I want to start my career as a software developer.'}]
try:
    prompt=tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False, enable_thinking=False)
except TypeError:
    prompt=tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
t1=time.time(); first=None; text=''
for r in stream_generate(model, tokenizer, prompt=prompt, max_tokens=60):
    if first is None: first=time.time()-t1
    text += r.text
t2=time.time()
print('FIRST_TOKEN_SECONDS', round(first,2)); print('TOTAL_SECONDS', round(t2-t1,2)); print('OUTPUT>>>', text[:500])