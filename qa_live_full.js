#!/usr/bin/env node
'use strict';
/* Lead QA: orb glow + bottom dock + gradual reveal + upload in the live app. Requires Chrome CDP 9222 and 8787. */
const fs = require('fs');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const UPLOAD = process.env.ZIVO_UPLOAD_FILE || '/tmp/zivo_upload_note.txt';
const UPLOAD_TEXT = 'The secret word for the orbital test is ORBITAL-42. A stack is last-in first-out.\n';
// QA is self-contained: create the attachment fixture if the machine has never run this script.
try { if (!fs.existsSync(UPLOAD) || fs.statSync(UPLOAD).size === 0) fs.writeFileSync(UPLOAD, UPLOAD_TEXT); } catch (e) { console.warn('fixture write failed:', e.message); }
const results = [];
function check(name, ok, detail) { results.push(!!ok); console.log((ok ? 'PASS' : 'FAIL') + '  ' + name + (detail !== undefined ? '  ' + String(detail).slice(0, 500) : '')); }

(async () => {
  const list = await (await fetch(CDP + '/json/list')).json();
  const pg = list.find(p => p.type === 'page');
  if (!pg) throw new Error('no page target');
  const ws = new WebSocket(pg.webSocketDebuggerUrl);
  let seq = 0; const pend = new Map(); const exceptions = []; const consoleErrors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') exceptions.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 300));
  };
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { resolve: res, reject: rej }); ws.send(JSON.stringify({ id, method, params })); });
  await send('Runtime.enable'); await send('Page.enable'); await send('DOM.enable');
  const ev = async (expression, awaitPromise = true) => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync('/tmp/' + name, Buffer.from(r.data, 'base64')); console.log('      shot /tmp/' + name); };
  const waitState = async (want, ms) => { const t0 = Date.now(); let s = ''; while (Date.now() - t0 < ms) { s = await ev('state'); if (s === want) return { ok: true, s, ms: Date.now() - t0 }; await sleep(150); } return { ok: false, s, ms: Date.now() - t0 }; };

  await send('Page.navigate', { url: APP + '/' }); await sleep(1800);
  check('page loaded idle', (await ev('state')) === 'idle' && (await ev('document.title')).includes('Zivo'));
  check('WebGL ocean orb initialized (home)', await ev("!!document.getElementById('heroOrb')._orbGL"));
  await shot('qa_orb_home.png');

  // ---- 1. Inline voice flow: listening -> thinking -> speaking with bottom dock + gradual reveal ----
  // Tapping the composer orb records in place; there is no full-screen voice stage.
  await ev("document.getElementById('waveBtn').click()");
  let w = await waitState('listening', 10000);
  await sleep(900);
  const listen = await ev("(() => { const b=document.getElementById('waveBtn'); return {stage:!!document.getElementById('voiceStage'), halo:getComputedStyle(b,'::before').opacity, energy:document.documentElement.style.getPropertyValue('--orb-energy'), placeholder:document.getElementById('input').placeholder, aria:b.getAttribute('aria-label'), waveDisplay:getComputedStyle(b).display, docH:document.documentElement.scrollHeight, vh:innerHeight}; })()");
  check('voice enters inline listening (no full-screen takeover)', w.ok && !listen.stage && listen.placeholder === 'Listening…' && listen.aria === 'Finish recording' && listen.waveDisplay !== 'none' && listen.docH <= listen.vh + 1, 'after ' + w.ms + 'ms; ' + JSON.stringify(listen));
  check('listening halo raised on the composer orb', parseFloat(listen.halo) > 0.45, 'opacity=' + listen.halo + ' energy=' + listen.energy);
  await shot('qa_orb_listening.png');
  await sleep(12500);
  await ev("document.getElementById('waveBtn').click()");
  w = await waitState('thinking', 15000);
  const think = await ev("(() => { const b=document.getElementById('waveBtn'); return {stage:!!document.getElementById('voiceStage'), placeholder:document.getElementById('input').placeholder, aria:b.getAttribute('aria-label'), waveDisplay:getComputedStyle(b).display, disabled:b.disabled}; })()");
  check('after stop -> inline thinking', w.ok && !think.stage && think.placeholder === 'Zivo is thinking…' && think.aria === 'Zivo is thinking' && think.waveDisplay !== 'none' && think.disabled === true, 'after ' + w.ms + 'ms; ' + JSON.stringify(think));
  await sleep(250);
  await shot('qa_orb_thinking.png');
  w = await waitState('speaking', 180000);
  check('assistant starts speaking', w.ok, 'after ' + w.ms + 'ms');
  await sleep(1200);
  const sp = await ev("(() => { const o=document.getElementById('voiceDock').querySelector('.voice-dock-orb').getBoundingClientRect(); const c=document.querySelector('.composer').getBoundingClientRect(); const all=[...document.querySelectorAll('.msg.ai:last-child .reveal-word')]; return {stage:!!document.getElementById('voiceStage'), dockHidden:document.getElementById('voiceDock').hidden, waveDisplay:getComputedStyle(document.getElementById('waveBtn')).display, placeholder:document.getElementById('input').placeholder, cx:Math.round(o.left+o.width/2), ocy:Math.round(o.top+o.height/2), orbBottom:Math.round(o.bottom), compTop:Math.round(c.top), compCenter:Math.round(c.left+c.width/2), words:all.length, revealed:all.filter(x=>x.classList.contains('is-revealed')).length, blocksGated:document.querySelectorAll('.msg.ai:last-child .reveal-gate').length, headerTop:Math.round(document.querySelector('.topbar').getBoundingClientRect().top), actionsGated:document.querySelectorAll('.msg.ai:last-child .reply-actions.reveal-gate').length, actionsVis:getComputedStyle(document.querySelector('.msg.ai:last-child .reply-actions')||document.body).visibility, state:state}; })()");
  check('inline voice hands off to the dock while speaking', sp.stage === false && sp.dockHidden === false && sp.waveDisplay === 'none' && sp.placeholder === 'Zivo is speaking…', JSON.stringify({stage: sp.stage, dockHidden: sp.dockHidden, waveDisplay: sp.waveDisplay, placeholder: sp.placeholder}));
  check('orb dock is bottom-centre above composer', Math.abs(sp.cx - sp.compCenter) <= 4 && sp.orbBottom <= sp.compTop - 6, JSON.stringify(sp));
  check('reply text reveals gradually (partial at ~1.2s)', sp.words > 20 && sp.revealed > 0 && sp.revealed < sp.words, 'revealed ' + sp.revealed + '/' + sp.words);
  check('topbar stays visible while scrolled to answer', sp.headerTop === 0, 'headerTop=' + sp.headerTop);
  check('reply actions stay hidden until reveal ends', sp.actionsGated === 1 && sp.actionsVis === 'hidden', JSON.stringify({gated: sp.actionsGated, vis: sp.actionsVis}));
  await shot('qa_orb_speaking.png');
  w = await waitState('idle', 260000);
  check('returns to idle after speech', w.ok, 'after ' + w.ms + 'ms');
  await sleep(600);
  const done = await ev("(() => { const all=[...document.querySelectorAll('.msg.ai:last-child .reveal-word')]; const b=document.getElementById('waveBtn'); return {words:all.length, revealed:all.filter(x=>x.classList.contains('is-revealed')).length, dockHidden:document.getElementById('voiceDock').hidden, waveDisplay:getComputedStyle(b).display, placeholder:document.getElementById('input').placeholder, aria:b.getAttribute('aria-label'), quiz:document.querySelectorAll('.msg.ai:last-child .quiz').length, diagram:document.querySelectorAll('.msg.ai:last-child .diagram-card').length, visibleGates:document.querySelectorAll('.msg.ai:last-child .reveal-gate').length, actionsVis:getComputedStyle(document.querySelector('.msg.ai:last-child .reply-actions')||document.body).visibility, reply:(document.querySelector('.msg.ai:last-child .ai-text')||{}).textContent||''}; })()");
  check('all reply words revealed at end', done.words > 0 && done.revealed === done.words, done.revealed + '/' + done.words);
  check('dock hidden on idle and composer orb returns', done.dockHidden === true && done.waveDisplay !== 'none' && done.aria === 'Tap to speak', JSON.stringify({dockHidden: done.dockHidden, waveDisplay: done.waveDisplay, aria: done.aria}));
  check('no blocks or actions left gated after reveal', done.visibleGates === 0 && done.actionsVis === 'visible', 'quiz=' + done.quiz + ' diagram=' + done.diagram + ' actions=' + done.actionsVis);
  await shot('qa_orb_done.png');

  // ---- 2. Upload UI flow on a new chat ----
  await ev("document.getElementById('newChat').click()"); await sleep(2200);
  check('new chat reloaded idle', (await ev('state')) === 'idle');
  check('new chat reloads at top with visible topbar', Math.round(await ev("document.querySelector('.topbar').getBoundingClientRect().top")) === 0, 'scrollY=' + Math.round(await ev('scrollY')));
  const fileObj = await send('Runtime.evaluate', { expression: "document.querySelector('.composer input[type=file]') || document.querySelector('input[type=file]')" });
  if (!fileObj.result || !fileObj.result.objectId) throw new Error('file input not found');
  await send('DOM.setFileInputFiles', { files: [UPLOAD], objectId: fileObj.result.objectId });
  let ready = false; let upT0 = Date.now();
  while (Date.now() - upT0 < 30000) { ready = await ev("window.ZivoUpload.hasReadyAttachments()"); if (ready) break; await sleep(200); }
  check('upload reached ready state', ready, 'after ' + (Date.now() - upT0) + 'ms');
  const chip = await ev("document.querySelector('.zivo-upload-chip')?.textContent||''");
  check('attachment chip shows uploaded file', chip.includes('zivo_upload_note'), chip.replace(/\\s+/g, ' ').slice(0, 90));
  await shot('qa_upload_ready.png');
  await ev("(() => { const i=document.getElementById('input'); i.value='What is the secret word in the attached file?'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); })()");
  await sleep(400);
  const idleUp = await waitState('idle', 180000);
  check('attachment question answered', idleUp.ok && (await ev("document.querySelectorAll('.msg.ai').length")) > 0, 'after ' + idleUp.ms + 'ms');
  await sleep(400);
  const upReply = await ev("[...document.querySelectorAll('.msg.ai .ai-text')].pop()?.textContent || ''");
  check('attachment content reached model', upReply.includes('ORBITAL-42'), upReply.slice(0, 180).replace(/\\s+/g, ' '));
  const chipsAfter = await ev("document.querySelectorAll('.zivo-upload-chip').length");
  check('attachment chips cleared after send', chipsAfter === 0, 'chips=' + chipsAfter);
  await shot('qa_upload_answer.png');

  check('no uncaught page exceptions', exceptions.length === 0, exceptions.join(' | '));
  check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | '));
  const passed = results.filter(Boolean).length;
  console.log('\nSUMMARY: ' + passed + '/' + results.length + ' checks passed');
  ws.close();
  process.exit(passed === results.length ? 0 : 1);
})().catch(e => { console.error('QA FATAL', e); process.exit(2); });
