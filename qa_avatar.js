#!/usr/bin/env node
/* Assistant avatar QA: flat Tide-blue monogram seal (solid circle, white Z, no gradient, gloss,
 * shadow, ring or filter), light/dark consistency, header alignment, thinking-row reuse, compact
 * mobile sizing, screenshots and zero console errors.
 * Requires Zivo on :8787 and Chrome CDP :9222.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_avatar_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const reply = 'A stack and a queue are both linear collections, but they remove items from opposite ends. A stack follows last in, first out: the most recently added item leaves first, like plates on a spring-loaded pile. A queue follows first in, first out: the oldest item leaves first, like people in a checkout line.';
const quiz = { question: 'Which option correctly describes how a stack and a queue remove items?', options: ['A stack removes the newest item first; a queue removes the oldest item first.', 'A stack removes the oldest item first; a queue removes the newest item first.', 'Both remove the most recently added item first.', 'Both remove items strictly in arrival order.'], answer: 0, explanation: 'A stack is LIFO and a queue is FIFO; the other choices swap or merge those rules.' };
(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 200)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(750); };
  const injectChat = async () => ev("(() => { const q=" + JSON.stringify(quiz) + ", r=" + JSON.stringify(reply) + "; hideWelcome(); addUser('Explain stacks and queues.'); const a=addAssistant(r, null, 'max', q, null, null); a.complete(); setState('idle'); jumpDown(); return document.querySelectorAll('#thread .msg.ai').length; })()");
  const styles = async () => ev("(() => { const a=document.querySelector('#thread .msg.ai .avatar'), z=a.querySelector('.avatar-z'), nm=document.querySelector('#thread .msg.ai .ai-name'), tx=document.querySelector('#thread .msg.ai .ai-text'), b=document.querySelector('#thread .msg.ai .ai-body'), r=a.getBoundingClientRect(), nr=nm.getBoundingClientRect(), tr=tx.getBoundingClientRect(), br=b.getBoundingClientRect(); const cs=getComputedStyle(a), zs=getComputedStyle(z), ns=getComputedStyle(nm), af=getComputedStyle(a, '::after'); return {avatar:[Math.round(r.width),Math.round(r.height)], z:[Math.round(z.getBoundingClientRect().width),Math.round(z.getBoundingClientRect().height)], zBox:(() => { try { const bb=z.getBBox(); return [Math.round(bb.width*10)/10,Math.round(bb.height*10)/10]; } catch(e) { return null; } })(), gap:Math.round(br.left-r.right), nameTop:Math.round(nr.top-r.top), nameGap:Math.round(tr.top-nr.bottom), avatarTop:Math.round(r.top), bodyLeft:Math.round(br.left), avatarRight:Math.round(r.right), avatarBottom:Math.round(r.bottom), textTop:Math.round(tr.top), overflow:document.documentElement.scrollWidth>innerWidth+1, hasSvg:!!z, pathD:(z.querySelector('path')||{}).getAttribute ? z.querySelector('path').getAttribute('d') : '', directText:a.textContent.trim(), aria:a.getAttribute('aria-hidden'), bg:cs.backgroundImage, bgColor:cs.backgroundColor, color:cs.color, boxShadow:cs.boxShadow, radius:cs.borderRadius, afterContent:af.content, nameColor:ns.color, nameSize:ns.fontSize, nameWeight:ns.fontWeight, zFilter:zs.filter, theme:document.documentElement.dataset.theme}; })()");
  const clipRow = async name => { const c = await ev("(() => { const r=document.querySelector('#thread .msg.ai').getBoundingClientRect(); return {x:Math.max(0,Math.round(r.left-32)),y:Math.max(0,Math.round(r.top-28)),width:Math.min(960,Math.round(r.width+64)),height:Math.min(520,Math.round(r.height+64)),scale:1}; })()"); const img = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, clip: c }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(img.data, 'base64')); };
  await send('Page.enable'); await send('Runtime.enable'); await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await load(); await injectChat(); await sleep(500);
  const l = await styles(); await clipRow('row-light');

  check('avatar is a bespoke vector mark, not a plain letter disc', l.hasSvg && l.directText === '' && l.aria === 'true' && l.pathD === 'M6.7 7.6h10.6l-10.8 8.8h10.9' && l.z && l.z[0] >= 18 && l.z[1] >= 18, JSON.stringify({ hasSvg: l.hasSvg, directText: l.directText, pathD: l.pathD, z: l.z }));

  check('light theme wears the flat Tide-blue seal: solid #2c65e9 circle, white Z, no gradient, gloss, ring, shadow or filter', l.theme === 'light' && l.avatar[0] === 32 && l.avatar[1] === 32 && l.radius === '50%' && l.bg === 'none' && l.bgColor === 'rgb(44, 101, 233)' && l.color === 'rgb(255, 255, 255)' && l.boxShadow === 'none' && l.zFilter === 'none' && l.afterContent === 'none', JSON.stringify({ avatar: l.avatar, color: l.color, bg: l.bg, bgColor: l.bgColor, shadow: l.boxShadow, zFilter: l.zFilter, after: l.afterContent }));

  // Dark theme switch via the appearance menu (no reload) so both material and label are verified live.
  await ev("document.getElementById('themeBtn').click()"); await sleep(180); await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()"); await sleep(850);
  const d = await styles(); await clipRow('row-dark');
  check('dark theme keeps the same flat Tide-blue seal with white Z against the obsidian workspace', d.theme === 'dark' && d.bg === 'none' && d.bgColor === 'rgb(44, 101, 233)' && d.bgColor === l.bgColor && d.color === 'rgb(255, 255, 255)' && d.boxShadow === 'none' && d.zFilter === 'none' && d.afterContent === 'none' && d.nameColor !== l.nameColor && d.avatar[0] === 32, JSON.stringify({ theme: d.theme, color: d.color, bg: d.bg, bgColor: d.bgColor, nameColor: d.nameColor }));

  check('header alignment: 14 px gutter, label sits with the seal, text starts clear below it', l.gap === 14 && d.gap === 14 && l.nameTop >= -2 && l.nameTop <= 6 && l.nameGap >= 4 && l.avatarRight <= l.bodyLeft - 10 && l.avatar[0] === 32 && l.nameSize === '12.5px' && l.nameWeight === '650' && !l.overflow && !d.overflow, JSON.stringify({ gap: l.gap, nameTop: l.nameTop, nameGap: l.nameGap, nameSize: l.nameSize, nameWeight: l.nameWeight }));

  // Thinking row reuses the same avatar mark.
  const think = await ev("(() => { const row=addThinking(); const av=row.querySelector('.avatar'); const z=av&&av.querySelector('.avatar-z'); const tr=row.querySelector('.work-trace'); return {svg:!!z, path:z?z.querySelector('path').getAttribute('d'):null, avatar:[av?av.offsetWidth:0,av?av.offsetHeight:0], title:(row.querySelector('.thinking-text')||{}).textContent||'', phase:(row.querySelector('.work-phase')||{}).textContent||'', hasTrace:!!tr, stream:(row.querySelector('.work-stream')||{}).textContent||'', theme:document.documentElement.dataset.theme}; })()");
  check('thinking row reuses the same flat monogram mark and hosts the live working trace', think.svg && think.path === 'M6.7 7.6h10.6l-10.8 8.8h10.9' && think.avatar[0] === 32 && think.theme === 'dark' && think.title === 'Working through your question' && think.hasTrace && think.phase === 'Reading your question' && think.stream.length > 20, JSON.stringify(think));

  // Compact mobile layout (28 px seal, 17 px mark, no overflow) in light theme.
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 3, mobile: true });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" }); await load(); await injectChat(); await sleep(450);
  const m = await styles(); await clipRow('row-mobile-light');
  check('mobile uses a compact 28 px seal and 17 px mark without overflow', m.theme === 'light' && m.avatar[0] === 28 && m.avatar[1] === 28 && m.z[0] === 17 && m.z[1] === 17 && m.gap === 10 && !m.overflow && m.avatarRight <= m.bodyLeft - 8, JSON.stringify({ avatar: m.avatar, z: m.z, gap: m.gap, overflow: m.overflow }));

  check('no uncaught page exceptions or console errors across avatar QA', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nAVATAR SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('AVATAR QA FATAL', e); process.exit(2); });
