const fs = require('fs');
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function main(){
  const list = await (await fetch('http://127.0.0.1:9222/json/list')).json();
  const page = list.find(p => p.type === 'page'); if (!page) throw new Error('no page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); let seq = 0; const pending = new Map();
  const events = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.reject(new Error(JSON.stringify(m.error))); else p.resolve(m.result); } else if (m.method === 'Runtime.exceptionThrown') events.push('EXC '+JSON.stringify(m.params).slice(0,500)); };
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  const send = (method, params={}) => new Promise((resolve,reject)=>{ const id=++seq; pending.set(id,{resolve,reject}); ws.send(JSON.stringify({id,method,params})); });
  await send('Runtime.enable'); await send('Page.enable');
  await send('Page.navigate', {url:'http://127.0.0.1:8787/'}); await sleep(2000);
  const evalJS = async (expression, awaitPromise=false) => { const r = await send('Runtime.evaluate',{expression, returnByValue:true, awaitPromise}); if (r.exceptionDetails) events.push('EVAL_ERR '+JSON.stringify(r.exceptionDetails).slice(0,300)); return r.result && r.result.value; };
  const shot = async name => { const r = await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync('/tmp/'+name, Buffer.from(r.data,'base64')); console.log('shot',name); };
  await shot('ui_home2.png');
  await evalJS("document.getElementById('startBtn').click()"); await sleep(6000); console.log('state after start', await evalJS('document.body.dataset.state'), 'sid', await evalJS('!!S.sid')); await shot('ui_call_ready.png');
  await evalJS("document.getElementById('typeToggle').click(); document.getElementById('textInput').value='I am a final year computer science student from Pune. I have built three projects in Python, including a ticket booking website.'; document.getElementById('textSend').click()"); await sleep(8000); console.log('state after answer', await evalJS('document.body.dataset.state')); await shot('ui_call_after.png');
  await evalJS("document.getElementById('endBtn').click()"); await sleep(7000); console.log('summary visible', await evalJS("!document.getElementById('summaryScreen').classList.contains('hidden')")); await shot('ui_feedback.png');
  console.log('EVENTS', events.join(' | ').slice(0,1000));
  ws.close();
}
main().catch(e=>{ console.error(e); process.exit(1); });