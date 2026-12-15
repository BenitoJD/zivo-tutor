const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(2000);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,300)); return r.result&&r.result.value;};
 await ev("document.getElementById('startBtn').click()"); let w0=Date.now(); while(Date.now()-w0<30000){ if((await ev('document.body.dataset.state'))==='ready') break; await sleep(500); }
 console.log('before handsfree', await ev('document.body.dataset.state'), await ev('document.getElementById("qchip").textContent'));
 await ev("document.getElementById('handsBtn').click()");
 let seen=new Set(); let t0=Date.now(); while(Date.now()-t0<45000){ const s=await ev('document.body.dataset.state'); if(!seen.has(s)){seen.add(s); console.log('state ->',s, 'at', Math.round((Date.now()-t0)/100)/10+'s');} if(seen.has('listening') && (await ev('document.querySelectorAll(".turn.you").length'))>=1 && s==='listening') break; await sleep(500); }
 console.log('SEEN',Array.from(seen).join(','));
 console.log('turn count',await ev('document.querySelectorAll(".turn.you").length'),'qchip',await ev('document.getElementById("qchip").textContent'));
 console.log('transcript',await ev('document.querySelector(".turn.you .turn-body") && document.querySelector(".turn.you .turn-body").textContent.slice(0,200)'));
 if (await ev('S.recording')===true) await ev("document.getElementById('micBtn').click()");
 const shot=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/ui_handsfree.png',Buffer.from(shot.data,'base64')); console.log('shot');
 ws.close();
}
main().catch(e=>{console.error(e); process.exit(1);});