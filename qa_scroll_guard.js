#!/usr/bin/env node
/* No-phantom-scroll guard for Zivo. Requires Chrome with --remote-debugging-port=9222 and Zivo on :8787.
 * Welcome + short chats must fit the viewport; only genuinely long conversations may scroll. */
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
async function main() {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pending = new Map();
  ws.onmessage = ev => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; } if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); } };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('evaluate: ' + JSON.stringify(r.exceptionDetails).slice(0, 300)); return r.result ? r.result.value : undefined; };
  const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(150); try { const s = await ev('({ready:document.readyState, st:typeof state})'); if (s.ready === 'complete' && s.st === 'string') break; } catch (e) {} } await sleep(800); };
  const metrics = () => ev('(() => { const t=document.getElementById("thread"); return {vw:innerWidth,vh:innerHeight,docH:document.documentElement.scrollHeight,maxScroll:document.documentElement.scrollHeight-innerHeight,scrollY:Math.round(scrollY),threadDisplay:getComputedStyle(t).display,msgs:t.children.length,welcomeHidden:document.getElementById("welcome").hidden}; })()');
  const injectShort = () => ev('(() => { document.getElementById("welcome").hidden=true; const th=document.getElementById("thread"); const u=document.createElement("div"); u.className="msg user"; const b=document.createElement("div"); b.className="bubble"; b.textContent="hi"; u.appendChild(b); th.appendChild(u); const a=document.createElement("div"); a.className="msg ai"; const av=document.createElement("div"); av.className="avatar"; av.textContent="Z"; const body=document.createElement("div"); body.className="ai-body"; const nm=document.createElement("div"); nm.className="ai-name"; nm.textContent="Zivo"; const tx=document.createElement("div"); tx.className="ai-text"; tx.textContent="Hi! What would you like to understand today?"; body.append(nm,tx); a.append(av,body); th.appendChild(a); return true; })()');
  const injectLong = () => ev('(() => { const th=document.getElementById("thread"); for(let k=0;k<8;k++){ const u=document.createElement("div"); u.className="msg user"; const b=document.createElement("div"); b.className="bubble"; b.textContent="A longer follow-up question that takes up real room in the conversation."; u.appendChild(b); th.appendChild(u); const a=document.createElement("div"); a.className="msg ai"; const body=document.createElement("div"); body.className="ai-body"; const tx=document.createElement("div"); tx.className="ai-text"; tx.textContent="Here is a helpful explanation that occupies a few lines in the thread so the page can begin to scroll naturally once there is real content on screen."; body.appendChild(tx); a.appendChild(body); th.appendChild(a);} return true; })()');
  await send('Page.enable'); await send('Runtime.enable');
  // Legacy suites pin Auto + system light: light home, dark signature voice.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  // 1) Home at desktop: exact fit, zero scroll, empty thread reserves nothing.
  await viewport(1440, 900, 1, false); await load();
  let m = await metrics();
  check('welcome 1440x900 has zero scroll', m.docH <= m.vh + 1 && m.maxScroll === 0 && m.scrollY === 0, JSON.stringify({ docH: m.docH, vh: m.vh, maxScroll: m.maxScroll }));
  check('empty thread is hidden on welcome (no phantom padding)', m.threadDisplay === 'none' && m.msgs === 0, 'display=' + m.threadDisplay);
  // 2) A short exchange fits without scrolling.
  await injectShort(); await sleep(200); m = await metrics();
  check('short exchange 1440x900 does not scroll yet', m.threadDisplay === 'block' && m.msgs === 2 && m.docH <= m.vh + 1 && m.maxScroll === 0, JSON.stringify({ docH: m.docH, vh: m.vh, threadDisplay: m.threadDisplay }));
  // 3) Real content eventually scrolls.
  await injectLong(); await sleep(200); m = await metrics();
  check('long exchange scrolls only when content truly overflows', m.docH > m.vh + 100 && m.maxScroll === m.docH - m.vh, JSON.stringify({ docH: m.docH, vh: m.vh, maxScroll: m.maxScroll }));
  // 4) Home at the QA viewport 1440x757 also fits exactly.
  await viewport(1440, 757, 1, false); await load(); m = await metrics();
  check('welcome 1440x757 has zero scroll', m.docH <= m.vh + 1 && m.maxScroll === 0 && m.threadDisplay === 'none', JSON.stringify({ docH: m.docH, vh: m.vh }));
  // 5) Mobile 390x844: home and a short exchange fit.
  await viewport(390, 844, 3, true); await load(); m = await metrics();
  check('welcome 390x844 has zero scroll', m.docH <= m.vh + 1 && m.maxScroll === 0 && m.threadDisplay === 'none', JSON.stringify({ docH: m.docH, vh: m.vh }));
  await injectShort(); await sleep(200); m = await metrics();
  check('short exchange 390x844 does not scroll yet', m.docH <= m.vh + 1 && m.maxScroll === 0 && m.msgs === 2, JSON.stringify({ docH: m.docH, vh: m.vh }));
  // 6) New chat: reload returns to a non-scrolling welcome.
  await viewport(1440, 900, 1, false); await load(); m = await metrics();
  check('new chat returns to a non-scrolling welcome', m.docH <= m.vh + 1 && m.scrollY === 0 && m.threadDisplay === 'none', JSON.stringify({ docH: m.docH, vh: m.vh }));
  console.log('SUMMARY: ' + pass + ' passed, ' + fail + ' failed');
  ws.close(); process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA error:', e && e.message || e); process.exit(2); });