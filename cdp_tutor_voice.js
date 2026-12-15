const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(2000);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,400)); return r.result&&r.result.value;};
 console.log('initial state', await ev('state'));
 await ev("document.getElementById('waveBtn').click()");
 let t0=Date.now(); let st=''; while(Date.now()-t0<15000){st=await ev('state'); if(st==='listening') break; await sleep(300);} console.log('after click state',st,'ms',Date.now()-t0);
 await sleep(14000);
 await ev("document.getElementById('waveBtn').click()");
 t0=Date.now(); st=''; let seen=new Set(); while(Date.now()-t0<180000){st=await ev('state'); if(!seen.has(st)){seen.add(st); console.log('state ->',st,'at',Math.round((Date.now()-t0)/100)/10+'s');} if(st==='idle' && await ev("document.querySelectorAll('.msg.user').length")>0) break; await sleep(500);} 
 console.log('final state',st,'secs',Math.round((Date.now()-t0)/1000));
 console.log('YOU:',await ev("document.querySelector('.msg.user .bubble')?.textContent||''"));
 console.log('MAYA:',await ev("document.querySelector('.ai-text')?.textContent.slice(0,200)||''"));
 const shot=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/tutor_voice_answer.png',Buffer.from(shot.data,'base64')); console.log('shot');
 ws.close();
}
main().catch(e=>{console.error(e);process.exit(1);});