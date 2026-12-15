const fs=require('fs'); const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const list=await (await fetch('http://127.0.0.1:9222/json/list')).json(); const pg=list.find(p=>p.type==='page');
 const ws=new WebSocket(pg.webSocketDebuggerUrl); let seq=0; const pend=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id&&pend.has(m.id)){const p=pend.get(m.id); pend.delete(m.id); m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j});
 const send=(method,params={})=>new Promise((res,rej)=>{const id=++seq; pend.set(id,{resolve:res,reject:rej}); ws.send(JSON.stringify({id,method,params}));});
 await send('Runtime.enable'); await send('Page.enable'); await send('Page.navigate',{url:'http://127.0.0.1:8787/'}); await sleep(2000);
 const ev=async(expression)=>{const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) console.log('EVALERR',JSON.stringify(r.exceptionDetails).slice(0,400)); return r.result&&r.result.value;};
 const shot=async(n)=>{const r=await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/'+n,Buffer.from(r.data,'base64')); console.log('shot',n);};
 await shot('tutor_home.png');
 console.log('title',await ev('document.title'),'state',await ev('document.body.dataset.state'),'welcome',await ev('!document.getElementById("welcome").hidden'));
 await ev("(()=>{const i=document.getElementById('input'); i.value='Why does ice float on water?'; i.dispatchEvent(new Event('input')); document.getElementById('sendBtn').click(); return 'sent';})()");
 let t0=Date.now(); let st=''; while(Date.now()-t0<120000){ st=await ev('document.body.dataset.state'); if(st==='idle') break; await sleep(500); } console.log('final state',st,'wait ms',Date.now()-t0);
 console.log('ai text',await ev("document.querySelector('.ai-text')?.textContent.slice(0,120)||''"));
 console.log('user bubble',await ev("document.querySelector('.msg.user .bubble')?.textContent||''"));
 await shot('tutor_answer.png');
 ws.close();
}
main().catch(e=>{console.error(e);process.exit(1);});