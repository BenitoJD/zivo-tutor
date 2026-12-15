const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{ const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);} };
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq;pend.set(id,{resolve:res,reject:rej});ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(2000);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,500)); return r.result&&r.result.value;};
 const waitState=async(targets,ms=30000)=>{ const t0=Date.now(); while(Date.now()-t0<ms){ const s=await ev('document.body.dataset.state'); if(targets.includes(s)) return s; await sleep(500); } return await ev('document.body.dataset.state'); };
 await ev("document.getElementById('startBtn').click()");
 console.log('after start:', await waitState(['ready']));
 await ev("document.getElementById('micBtn').click()"); console.log('state after mic click:', await ev('document.body.dataset.state'));
 await sleep(2000); console.log('vad after 2s:', await ev('JSON.stringify({spoke:S.spoke,noise:S.noiseFloor,state:document.body.dataset.state,chunks:S.chunks.length})'));
 await sleep(12000); console.log('state before stop:', await ev('document.body.dataset.state'));
 console.log('after stop blobs:', await ev("JSON.stringify({chunks:S.chunks.map(c=>c.size).slice(-5),mime:S.mime,recording:S.recording,toast:document.getElementById('toast').textContent,chat:document.querySelectorAll('.turn.you').length})"));
 await ev("document.getElementById('micBtn').click()");
 console.log('state after stop:', await ev('document.body.dataset.state'));
 const st=await waitState(['ready'],45000); console.log('final state:',st);
 console.log('transcript:', await ev("Array.from(document.querySelectorAll('.turn.you .turn-body')).map(e=>e.textContent).join(' | ').slice(0,800)"));
 console.log('reply:', await ev("Array.from(document.querySelectorAll('.turn.ai .turn-body')).slice(-1).map(e=>e.textContent)[0]"));
 console.log('turns','turns text:', await ev("document.getElementById('qchip').textContent"));
 console.log('player hidden:', await ev("document.getElementById('player').hidden"));
 const shot=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/ui_call_voice_fake.png',Buffer.from(shot.data,'base64')); console.log('shot saved');
 ws.close();
}
main().catch(e=>{console.error(e); process.exit(1);});