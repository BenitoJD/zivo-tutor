#!/usr/bin/env node
'use strict';
/* Full live QA on the Dark theme: obsidian home, dark voice mode + Moon-tide orb + reveal + typed upload. Requires Chrome CDP 9222, Zivo on 8787 and fake mic. */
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
  // Full live suite runs on explicit Dark: home, voice, chat and uploads all stay obsidian.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.setItem('zivo-theme','dark')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  const ev = async (expression, awaitPromise = true) => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync('/tmp/' + name, Buffer.from(r.data, 'base64')); console.log('      shot /tmp/' + name); };
  const waitState = async (want, ms) => { const t0 = Date.now(); let s = ''; while (Date.now() - t0 < ms) { s = await ev('state'); if (s === want) return { ok: true, s, ms: Date.now() - t0 }; await sleep(150); } return { ok: false, s, ms: Date.now() - t0 }; };

  await send('Page.navigate', { url: APP + '/' }); await sleep(1800);
  check('page loaded idle', (await ev('state')) === 'idle' && (await ev('document.title')).includes('Zivo'));
  check('WebGL ocean orb initialized (home)', await ev("!!document.getElementById('heroOrb')._orbGL"));
  await shot('qa_orb_home.png');

  // ---- 1. Voice mode: dark, transcript-visible workspace with a luminous floating orb ----
  // Tap the orb -> dark voice workspace with a floating Moon-tide orb, transcript, dark pill (+ / Type / mic / stop).
  await ev("document.getElementById('waveBtn').click()");
  let w = await waitState('listening', 10000);
  await sleep(900);
  const listen = await ev("(() => { const b=document.getElementById('waveBtn'), r=b.getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(), bs=getComputedStyle(document.body); return {stage:!!document.getElementById('voiceStage'), voiceMode, bodyClass:document.body.className, bg:bs.backgroundColor, welcomeHidden:document.getElementById('welcome').hidden, heroDisplay:getComputedStyle(document.querySelector('.welcome .hero-orb-wrap')).display, orbW:Math.round(r.width), orbCx:Math.round(r.left+r.width/2), orbBottom:Math.round(r.bottom), compTop:Math.round(c.top), compCx:Math.round(c.left+c.width/2), orbDisplay:getComputedStyle(b).display, placeholder:document.getElementById('input').placeholder, hint:document.getElementById('hint').textContent, sendDisplay:getComputedStyle(document.getElementById('sendBtn')).display, micDisplay:getComputedStyle(document.getElementById('voiceMicBtn')).display, endDisplay:getComputedStyle(document.getElementById('voiceEndBtn')).display, endLabel:document.getElementById('voiceEndBtn').getAttribute('aria-label'), halo:getComputedStyle(b,'::before').opacity, energy:document.documentElement.style.getPropertyValue('--orb-energy'), docH:document.documentElement.scrollHeight, vh:innerHeight}; })()");
  check('voice opens a dark transcript-visible workspace (no detached Listening screen)', w.ok && !listen.stage && listen.voiceMode && listen.bodyClass.includes('voice-open') && listen.bg === 'rgb(5, 5, 8)' && listen.placeholder === 'Type' && listen.sendDisplay === 'none' && listen.micDisplay !== 'none' && listen.endDisplay !== 'none' && listen.endLabel.includes('end voice mode') && listen.hint.includes('Listening') && !listen.welcomeHidden && listen.heroDisplay === 'none' && listen.docH <= listen.vh + 1, JSON.stringify(Object.assign({ms:w.ms}, listen)));
  check('luminous voice orb floats bottom-centre above the dark pill', listen.orbDisplay !== 'none' && listen.orbW >= 92 && Math.abs(listen.orbCx - listen.compCx) <= 4 && listen.orbBottom <= listen.compTop - 8, JSON.stringify({orbW:listen.orbW, orbCx:listen.orbCx, orbBottom:listen.orbBottom, compTop:listen.compTop, compCx:listen.compCx}));
  check('listening halo raised on the floating orb', parseFloat(listen.halo) > 0.45, 'opacity=' + listen.halo + ' energy=' + listen.energy);
  await shot('qa_voice_listening.png');
  await ev("document.getElementById('voiceMicBtn').click()"); await sleep(220);
  const muted = await ev("(() => { const b=document.getElementById('voiceMicBtn'); return {micMuted, pressed:b.getAttribute('aria-pressed'), aria:b.getAttribute('aria-label'), live:b.classList.contains('is-live'), tracks:(media && media.getAudioTracks ? media.getAudioTracks().map(t=>t.enabled) : [])}; })()");
  check('mic control mutes the recording track', muted.micMuted === true && muted.pressed === 'true' && muted.aria === 'Unmute microphone' && muted.live === false && muted.tracks.length > 0 && muted.tracks.every(x => x === false), JSON.stringify(muted));
  await ev("document.getElementById('voiceMicBtn').click()"); await sleep(250);
  const unmuted = await ev("(() => { const b=document.getElementById('voiceMicBtn'); return {micMuted, pressed:b.getAttribute('aria-pressed'), aria:b.getAttribute('aria-label'), live:b.classList.contains('is-live'), tracks:(media && media.getAudioTracks ? media.getAudioTracks().map(t=>t.enabled) : [])}; })()");
  check('mic control unmutes and restores live input', unmuted.micMuted === false && unmuted.pressed === 'false' && unmuted.aria === 'Mute microphone' && unmuted.live === true && unmuted.tracks.length > 0 && unmuted.tracks.every(x => x === true), JSON.stringify(unmuted));
  await sleep(11500);
  await ev("document.getElementById('waveBtn').click()");
  w = await waitState('thinking', 15000);
  await sleep(300);
  const think = await ev("(() => { const b=document.getElementById('waveBtn'); return {stage:!!document.getElementById('voiceStage'), voiceMode, bodyClass:document.body.className, placeholder:document.getElementById('input').placeholder, hint:document.getElementById('hint').textContent, orbDisplay:getComputedStyle(b).display, orbOpacity:getComputedStyle(b).opacity, orbDisabled:b.disabled, micDisabled:document.getElementById('voiceMicBtn').disabled, endDisabled:document.getElementById('voiceEndBtn').disabled, inputDisabled:document.getElementById('input').disabled}; })()");
  check('stop -> dark inline thinking; luminous orb stays put and lit', w.ok && !think.stage && think.voiceMode && think.bodyClass.includes('voice-open') && think.placeholder === 'Type' && think.hint.includes('thinking') && think.orbDisplay !== 'none' && parseFloat(think.orbOpacity) >= 0.99 && think.orbDisabled === true && think.micDisabled === true && think.endDisabled === false && think.inputDisabled === true, JSON.stringify(Object.assign({ms:w.ms}, think)));
  await shot('qa_voice_thinking.png');
  w = await waitState('speaking', 180000);
  check('assistant starts speaking', w.ok, 'after ' + w.ms + 'ms');
  await sleep(1300);
  const sp = await ev("(() => { const b=document.getElementById('waveBtn'), r=b.getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(), all=[...document.querySelectorAll('.msg.ai:last-child .reveal-word')]; return {stage:!!document.getElementById('voiceStage'), voiceMode, bodyClass:document.body.className, orbDisplay:getComputedStyle(b).display, orbW:Math.round(r.width), orbCx:Math.round(r.left+r.width/2), orbBottom:Math.round(r.bottom), compTop:Math.round(c.top), compCx:Math.round(c.left+c.width/2), dockHidden:document.getElementById('voiceDock').hidden, placeholder:document.getElementById('input').placeholder, hint:document.getElementById('hint').textContent, words:all.length, revealed:all.filter(x=>x.classList.contains('is-revealed')).length, blocksGated:document.querySelectorAll('.msg.ai:last-child .reveal-gate').length, headerTop:Math.round(document.querySelector('.topbar').getBoundingClientRect().top), actionsGated:document.querySelectorAll('.msg.ai:last-child .reply-actions.reveal-gate').length, actionsVis:getComputedStyle(document.querySelector('.msg.ai:last-child .reply-actions')||document.body).visibility}; })()");
  check('luminous voice orb stays floating above the pill while Zivo speaks', sp.stage === false && sp.voiceMode && sp.bodyClass.includes('voice-open') && sp.orbDisplay !== 'none' && sp.orbW >= 92 && Math.abs(sp.orbCx - sp.compCx) <= 4 && sp.orbBottom <= sp.compTop - 8 && sp.dockHidden === true && sp.placeholder === 'Type' && sp.hint.includes('speaking'), JSON.stringify(sp));
  check('reply text reveals gradually (partial at ~1.3s)', sp.words > 20 && sp.revealed > 0 && sp.revealed < sp.words, 'revealed ' + sp.revealed + '/' + sp.words);
  check('topbar stays visible while scrolled to answer', sp.headerTop === 0, 'headerTop=' + sp.headerTop);
  check('reply actions stay hidden until reveal ends', sp.actionsGated === 1 && sp.actionsVis === 'hidden', JSON.stringify({gated: sp.actionsGated, vis: sp.actionsVis}));
  await shot('qa_voice_speaking.png');
  w = await waitState('idle', 260000);
  check('returns to idle after speech', w.ok, 'after ' + w.ms + 'ms');
  await sleep(700);
  const done = await ev("(() => { const all=[...document.querySelectorAll('.msg.ai:last-child .reveal-word')]; const b=document.getElementById('waveBtn'), r=b.getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {voiceMode, bodyClass:document.body.className, placeholder:document.getElementById('input').placeholder, inputDisabled:document.getElementById('input').disabled, orbDisplay:getComputedStyle(b).display, orbDisabled:b.disabled, orbW:Math.round(r.width), orbCx:Math.round(r.left+r.width/2), orbBottom:Math.round(r.bottom), compTop:Math.round(c.top), compCx:Math.round(c.left+c.width/2), micDisabled:document.getElementById('voiceMicBtn').disabled, endDisabled:document.getElementById('voiceEndBtn').disabled, hint:document.getElementById('hint').textContent, welcomeHidden:document.getElementById('welcome').hidden, dockHidden:document.getElementById('voiceDock').hidden, words:all.length, revealed:all.filter(x=>x.classList.contains('is-revealed')).length, visibleGates:document.querySelectorAll('.msg.ai:last-child .reveal-gate').length, actionsVis:getComputedStyle(document.querySelector('.msg.ai:last-child .reply-actions')||document.body).visibility, msgs:document.querySelectorAll('.msg').length}; })()");
  check('voice mode persists after speech, ready for a follow-up', done.voiceMode === true && done.bodyClass.includes('voice-open') && done.placeholder === 'Type' && done.inputDisabled === false && done.orbDisplay !== 'none' && done.orbDisabled === false && done.orbW >= 92 && Math.abs(done.orbCx - done.compCx) <= 4 && done.orbBottom <= done.compTop - 8 && done.micDisabled === false && done.endDisabled === false && done.hint.includes('Tap the orb to speak') && done.welcomeHidden === true && done.dockHidden === true, JSON.stringify(done));
  check('all reply words revealed at end', done.words > 0 && done.revealed === done.words, done.revealed + '/' + done.words);
  check('no blocks or actions left gated after reveal', done.visibleGates === 0 && done.actionsVis === 'visible', 'gates=' + done.visibleGates + ' actions=' + done.actionsVis);
  await shot('qa_voice_idle.png');
  await ev("(() => { const i=document.getElementById('input'); i.blur(); i.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true})); i.focus(); return document.activeElement.id; })()"); await sleep(500);
  const ex = await ev("(() => { const b=document.getElementById('waveBtn'), r=b.getBoundingClientRect(); return {state, voiceMode, bodyClass:document.body.className, bg:getComputedStyle(document.body).backgroundColor, active:document.activeElement && document.activeElement.id, placeholder:document.getElementById('input').placeholder, inputDisabled:document.getElementById('input').disabled, waveW:Math.round(r.width), waveInsideComposer:document.querySelector('.composer').contains(b), slotHidden:document.getElementById('voiceOrbSlot').hidden, sendDisplay:getComputedStyle(document.getElementById('sendBtn')).display, micDisplay:getComputedStyle(document.getElementById('voiceMicBtn')).display, endDisplay:getComputedStyle(document.getElementById('voiceEndBtn')).display, welcomeHidden:document.getElementById('welcome').hidden, msgs:document.querySelectorAll('.msg').length}; })()");
  check('Type/focus exits to the dark chat with transcript intact', ex.state === 'idle' && ex.voiceMode === false && !ex.bodyClass.includes('voice-open') && ex.bg === 'rgb(5, 5, 8)' && ex.active === 'input' && ex.placeholder === 'Ask anything…' && ex.inputDisabled === false && ex.waveW >= 44 && ex.waveInsideComposer === true && ex.slotHidden === true && ex.sendDisplay !== 'none' && ex.micDisplay === 'none' && ex.endDisplay === 'none' && ex.welcomeHidden === true && ex.msgs >= 2, JSON.stringify(ex));
  await shot('qa_voice_exited.png');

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
