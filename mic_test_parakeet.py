#!/usr/bin/env python3
import os, sys, time, glob, subprocess, argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parent; LIB=ROOT/'tcpp/transcribe-native-macos-arm64-metal'
os.environ.setdefault('TRANSCRIBE_LIBRARY', str(LIB/'libtranscribe.dylib'))
os.environ.setdefault('DYLD_LIBRARY_PATH', str(LIB))
import numpy as np, soundfile as sf, transcribe_cpp
MODEL=glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf'))[0]
def record(seconds, out):
    cmd=['ffmpeg','-hide_banner','-loglevel','error','-y','-f','avfoundation','-i',':0','-t',str(seconds),'-ar','16000','-ac','1',str(out)]
    print(f'RECORDING {seconds}s ... speak now', flush=True); subprocess.run(cmd, check=True, timeout=seconds+30)
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--seconds',type=int,default=10); ap.add_argument('--file'); ap.add_argument('--loop',action='store_true'); a=ap.parse_args()
    m=transcribe_cpp.Model(MODEL); print('Parakeet Unified English loaded.')
    while True:
        if a.file: wav=a.file
        else:
            input('Press Enter to start recording, or Ctrl+C to quit... ')
            wav=str(ROOT/'mic_test_live.wav'); record(a.seconds, wav)
        pcm,sr=sf.read(wav,dtype='float32')
        t=time.time(); s=m.session(); r=s.run(pcm); s.close(); dt=time.time()-t
        print(f'\nPARAKEET ({len(pcm)/sr:.2f}s audio, {dt:.2f}s compute):'); print(r.text.strip()); print()
        if a.file or not a.loop: break
    m.close()
if __name__=='__main__': main()