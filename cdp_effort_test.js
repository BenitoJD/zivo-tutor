const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(1500);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,500)); return r.result&&r.result.value;};
 await ev("(()=>{const i=document.getElementById('input'); i.value='What is the capital of France?'; i.dispatchEvent(new Event('input')); document.getElementById('sendBtn').click();})()");
 let t0=Date.now(),st=''; while(Date.now()-t0<60000){st=await ev('state'); if(st==='idle' && await ev("document.querySelectorAll('.ai-text').length")>0) break; await sleep(300);} console.log('state',st,'seconds',Math.round((Date.now()-t0)/1000));
 console.log('reason tag:',await ev("document.querySelector('.reason-tag')?.textContent||'NONE'"));
 console.log('reply:',await ev("document.querySelector('.ai-text')?.textContent.slice(0,200)||''"));
 await ev("document.querySelector('.msg.user') && window.scrollTo(0,document.documentElement.scrollHeight)");
 const shot=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/tutor_effort_low.png',Buffer.from(shot.data,'base64')); console.log('shot');
 ws.close();
})().catch(e=>{console.error(e);process.exit(1)});