const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map(); const events=[];
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);} else if(m.method==='Runtime.exceptionThrown') events.push(JSON.stringify(m.params).slice(0,300));};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(2000);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,400)); return r.result&&r.result.value;};
 const shot=async(n)=>{const r=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/'+n,Buffer.from(r.data,'base64')); console.log('shot',n);};
 await shot('coach_home.png');
 console.log('home title',await ev('document.title'),'topic value',await ev("document.getElementById('topicInput').value"));
 await ev("document.getElementById('startBtn').click()");
 let t0=Date.now(); let st=''; while(Date.now()-t0<60000){st=await ev('document.body.dataset.state'); if(st==='ready') break; await sleep(500);} console.log('start state',st,'ms',Date.now()-t0);
 console.log('topicLabel',await ev("document.getElementById('topicLabel').textContent"));
 await shot('coach_call_ready.png');
 await ev("document.getElementById('typeToggle').click(); document.getElementById('textInput').value='I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website.'; document.getElementById('textSend').click()");
 t0=Date.now(); while(Date.now()-t0<60000){st=await ev('document.body.dataset.state'); if(st==='ready') break; await sleep(500);} console.log('answer state',st,'ms',Date.now()-t0);
 console.log('coach text',await ev("(document.querySelector('.coach')||{}).innerText"));
 await shot('coach_call_feedback.png');
 await ev("document.getElementById('endBtn').click()");
 t0=Date.now(); while(Date.now()-t0<60000){ if(await ev("!document.getElementById('summaryScreen').classList.contains('hidden')")) break; await sleep(500); }
 console.log('summary visible',await ev("!document.getElementById('summaryScreen').classList.contains('hidden')"));
 await shot('coach_summary.png');
 console.log('events',events.join('|').slice(0,500));
 ws.close();
}
main().catch(e=>{console.error(e);process.exit(1);});