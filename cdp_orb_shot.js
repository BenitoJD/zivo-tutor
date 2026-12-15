const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(1500);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,300)); return r.result&&r.result.value;};
 const shot=async(n)=>{const r=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/'+n,Buffer.from(r.data,'base64')); console.log('shot',n);};
 const data1=await ev("document.getElementById('heroOrb').toDataURL()"); await sleep(1200); const data2=await ev("document.getElementById('heroOrb').toDataURL()"); console.log('hero orb changes:', data1!==data2, data1.length, data2.length);
 await ev("document.getElementById('waveBtn').click()");
 let t0=Date.now(), st=''; while(Date.now()-t0<10000){st=await ev('state'); if(st==='listening') break; await sleep(100);} console.log('state',st);
 await sleep(700);
 console.log('mic level while listening', await ev('micLevel'));
 const oa = await ev("document.getElementById('orbCanvas').toDataURL()");
 await sleep(500);
 const ob = await ev("document.getElementById('orbCanvas').toDataURL()");
 console.log('large orb frame different while listening:', oa !== ob);
 await shot('orb_listening.png');
 await sleep(1800); await shot('orb_listening2.png');
 await ev("document.getElementById('orbBtn').click()");
 t0=Date.now(); while(Date.now()-t0<15000){st=await ev('state'); if(st==='thinking') break; await sleep(100);} console.log('state',st); await shot('orb_thinking.png');
 t0=Date.now(); while(Date.now()-t0<60000){st=await ev('state'); if(st==='speaking') break; await sleep(200);} console.log('state',st); await sleep(700); await shot('orb_speaking.png');
 t0=Date.now(); while(Date.now()-t0<120000){st=await ev('state'); if(st==='idle') break; await sleep(300);} console.log('state',st); await shot('orb_done.png');
 console.log('overlay hidden after idle:', await ev("document.getElementById('voiceStage').hidden"));
 ws.close();
}
main().catch(e=>{console.error(e);process.exit(1);});