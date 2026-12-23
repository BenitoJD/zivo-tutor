#!/usr/bin/env node
/* Voice speed QA: learner control over how fast Zivo speaks.
 * Checks the hint-row speed pill, flat popover presets and slider, clamping, persistence,
 * keyboard focus/Escape/outside/mutual exclusion, voice-off hiding, setting changes while
 * Zivo is speaking (live playbackRate + reveal stays in sync), Play answer base-speed replay,
 * real listening workspace compatibility, real Kokoro speed duration proof, and Light/Dark/
 * mobile/fold/short-landscape layouts. All /api/chat playback is mocked; listening is real.
 * Requires Zivo on ZIVO_URL, Chrome CDP on :9222 with fake mic flags.
 */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_voicespeed_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }

function makeWavBase64(seconds = 5, rate = 16000) {
  const n = Math.floor(seconds * rate);
  const buf = Buffer.alloc(44 + n * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVE', 8); buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34);
  buf.write('data', 36); buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(Math.sin(2 * Math.PI * 330 * i / rate) * 5000), 44 + i * 2);
  return buf.toString('base64');
}
const WAV = makeWavBase64(5, 16000);
const PY = path.join(process.cwd(), '.venv/bin/python');

(async () => {
  let ws = null;
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 650)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(600); };
    let loadSeq = 0;
    const load = async (theme) => { if (theme) await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")}catch(e){}"); await send('Page.navigate', { url: APP + '/?qa=speed' + (++loadSeq) }); await waitReady(); };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const flatStyle = "(() => { const panel=document.getElementById('voiceSpeedPanel'), btn=document.getElementById('voiceSpeedBtn'); const ps=panel?getComputedStyle(panel):null, bs=btn?getComputedStyle(btn):null; return { panelBg: ps?ps.backgroundColor:null, panelImg: ps?ps.backgroundImage:null, panelShadow: ps?ps.boxShadow:null, btnBg: bs?bs.backgroundColor:null, btnImg: bs?bs.backgroundImage:null, btnShadow: bs?bs.boxShadow:null, btnRadius: bs?bs.borderRadius:null }; })()";

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 1);
    await send('Page.navigate', { url: APP + '/' }); await waitReady();
    await ev("(() => { try { localStorage.setItem('zivo-theme','light'); localStorage.removeItem('zivo-voice-speed'); localStorage.setItem('zivo-voice','on'); } catch(e) {} return true; })()");
    await load('light');

    // ── 1. Pill placement, flat style and default state ────────────────────
    const initial = await ev(`(() => {
      const btn=document.getElementById('voiceSpeedBtn'), hint=document.getElementById('hint'), meta=document.querySelector('.composer-meta'), wrap=document.querySelector('.composer-wrap'), comp=document.querySelector('.composer');
      const br=btn.getBoundingClientRect(), hr=hint.getBoundingClientRect(), mr=meta.getBoundingClientRect(), wr=wrap.getBoundingClientRect(), cr=comp.getBoundingClientRect();
      const bs=getComputedStyle(btn), ms=getComputedStyle(meta);
      return { speed: ZivoSpeed.get(), label: document.getElementById('voiceSpeedLabel').textContent, aria: btn.getAttribute('aria-label'), title: btn.title, expanded: btn.getAttribute('aria-expanded'), panelHidden: document.getElementById('voiceSpeedPanel').hidden,
        btn: {l:Math.round(br.left), r:Math.round(br.right), t:Math.round(br.top), b:Math.round(br.bottom), w:Math.round(br.width), h:Math.round(br.height)}, hint: {l:Math.round(hr.left), r:Math.round(hr.right), t:Math.round(hr.top), b:Math.round(hr.bottom), text:hint.textContent},
        gap: Math.round(br.left - hr.right), metaCentered: Math.abs((mr.left+mr.right)/2 - (wr.left+wr.right)/2) <= 2, compTop: Math.round(cr.top), metaTop: Math.round(mr.top), metaBottom: Math.round(mr.bottom), wrapBottom: Math.round(wr.bottom), vh: innerHeight,
        bg: bs.backgroundColor, border: bs.borderTopColor, shadow: bs.boxShadow, img: bs.backgroundImage, radius: bs.borderRadius, color: bs.color, sw: document.documentElement.scrollWidth, vw: innerWidth, hintDisplay: getComputedStyle(hint).display, metaDisplay: getComputedStyle(meta).display };
    })()`);
    check('voice speed pill sits beside the hint under the composer with default 1x and flat light styling',
      initial.speed === 1 && initial.label === '1×' && initial.aria === 'Voice speed: 1x' && /Voice speed: 1×\. Click to change\./.test(initial.title) && initial.expanded === 'false' && initial.panelHidden === true &&
      initial.btn.w >= 36 && initial.btn.h >= 22 && initial.gap >= 4 && initial.hint.text === 'Tap the orb to speak' && initial.hintDisplay === 'flex' && initial.metaDisplay === 'flex' && initial.metaCentered && initial.metaBottom <= initial.wrapBottom && initial.metaBottom <= initial.vh &&
      initial.bg === 'rgb(255, 255, 255)' && initial.border !== 'rgba(0, 0, 0, 0)' && initial.shadow === 'none' && initial.img === 'none' && initial.radius === '999px' && initial.sw <= initial.vw,
      JSON.stringify(initial));

    // ── 2. Popover opens above the composer, flat, accessible, focused ─────
    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(180);
    const opened = await ev(`(() => {
      const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), b=document.getElementById('voiceSpeedBtn'), wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), cr=document.querySelector('.composer').getBoundingClientRect();
      const presets=[...p.querySelectorAll('.vs-preset')].map(x=>({ speed:x.dataset.speed, text:x.textContent, pressed:x.getAttribute('aria-pressed') }));
      const range=document.getElementById('voiceSpeedRange'); const cs=getComputedStyle(p); const active=document.activeElement;
      return { hidden:p.hidden, role:p.getAttribute('role'), label:p.getAttribute('aria-label'), expanded:b.getAttribute('aria-expanded'), focused: active && active.classList.contains('vs-preset') ? active.dataset.speed : (active && active.id),
        presets, range: { min:range.min, max:range.max, step:range.step, value:range.value, aria:range.getAttribute('aria-label'), valuetext:range.getAttribute('aria-valuetext') }, value:document.getElementById('vsValue').textContent,
        rect:{l:Math.round(r.left), t:Math.round(r.top), r:Math.round(r.right), b:Math.round(r.bottom), w:Math.round(r.width), h:Math.round(r.height)}, vw:innerWidth, vh:innerHeight, compTop:Math.round(cr.top), wrapTop:Math.round(wrap.top), topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom),
        bg:cs.backgroundColor, img:cs.backgroundImage, shadow:cs.boxShadow, close:!!document.getElementById('voiceSpeedClose') };
    })()`);
    check('speed popover opens above the composer as a flat dialog with five presets, focused current preset and 0.5-2.0 slider',
      opened.hidden === false && opened.role === 'dialog' && opened.label === 'Voice speed' && opened.expanded === 'true' && opened.focused === '1' && opened.presets.length === 5 &&
      opened.presets.map(p => p.text).join('|') === '0.75×|1×|1.25×|1.5×|2×' && opened.presets.filter(p => p.pressed === 'true').map(p => p.speed).join(',') === '1' &&
      opened.range.min === '0.5' && opened.range.max === '2' && opened.range.step === '0.05' && opened.range.value === '1' && opened.range.aria === 'Voice speed multiplier' && /^1× normal speed$/.test(opened.range.valuetext) && opened.value === '1×' &&
      opened.rect.l >= 8 && opened.rect.r <= opened.vw - 8 && opened.rect.t >= opened.topbarB && opened.rect.b <= opened.wrapTop && opened.rect.w <= 332 && opened.close === true &&
      opened.bg === 'rgb(255, 255, 255)' && opened.img === 'none' && opened.shadow === 'none',
      JSON.stringify(opened));
    await shot('speed-panel-light');

    // ── 3. Presets, slider, clamping, keyboard, Escape and outside ─────────
    const change = await ev(`(() => {
      const p=document.getElementById('voiceSpeedPanel'), range=document.getElementById('voiceSpeedRange');
      const take = () => ({ speed:ZivoSpeed.get(), label:document.getElementById('voiceSpeedLabel').textContent, vs:document.getElementById('vsValue').textContent, range:range.value, local:localStorage.getItem('zivo-voice-speed'), pressed:[...p.querySelectorAll('.vs-preset')].filter(x=>x.getAttribute('aria-pressed')==='true').map(x=>x.dataset.speed), hidden:p.hidden, valuetext:range.getAttribute('aria-valuetext'), aria:document.getElementById('voiceSpeedBtn').getAttribute('aria-label') });
      p.querySelector('.vs-preset[data-speed="1.5"]').click();
      const preset = take();
      range.value='1.25'; range.dispatchEvent(new Event('input',{bubbles:true})); const fine = take();
      range.value='0.1'; range.dispatchEvent(new Event('input',{bubbles:true})); const slowClamp = take();
      range.value='9'; range.dispatchEvent(new Event('input',{bubbles:true})); const fastClamp = take();
      range.value='1.25'; range.dispatchEvent(new Event('input',{bubbles:true}));
      ZivoSpeed.set('loud'); const bad = take();
      ZivoSpeed.set(1.25); const reset = take();
      return { preset, fine, slowClamp, fastClamp, bad, reset };
    })()`);
    check('preset, slider, clamping to 0.5x-2.0x, invalid fallback and localStorage update all surfaces live',
      change.preset.speed === 1.5 && change.preset.label === '1.5×' && change.preset.vs === '1.5×' && change.preset.range === '1.5' && change.preset.local === '1.5' && change.preset.pressed.join(',') === '1.5' && change.preset.hidden === false && change.preset.valuetext === '1.5×' && change.preset.aria === 'Voice speed: 1.5x' &&
      change.fine.speed === 1.25 && change.fine.label === '1.25×' && change.fine.local === '1.25' && change.fine.pressed.join(',') === '1.25' && change.fine.valuetext === '1.25×' &&
      change.slowClamp.speed === 0.5 && change.slowClamp.range === '0.5' && change.slowClamp.label === '0.5×' && change.fastClamp.speed === 2 && change.fastClamp.range === '2' && change.fastClamp.label === '2×' &&
      change.bad.speed === 1 && change.bad.label === '1×' && change.reset.speed === 1.25 && change.reset.pressed.join(',') === '1.25',
      JSON.stringify(change));

    const keys = await ev(`(() => {
      const p=document.getElementById('voiceSpeedPanel'); const all=[...p.querySelectorAll('.vs-preset')];
      const focusSpeed=()=>document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.speed : null;
      all.find(b=>b.dataset.speed==='1.25').focus();
      all.find(b=>b.dataset.speed==='1.25').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true})); const right=focusSpeed();
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'End',bubbles:true})); const end=focusSpeed();
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true})); const home=focusSpeed();
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true})); const leftWrap=focusSpeed();
      document.activeElement.click(); const picked=ZivoSpeed.get();
      p.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return { right, end, home, leftWrap, picked, hidden:p.hidden, expanded:document.getElementById('voiceSpeedBtn').getAttribute('aria-expanded'), focus:document.activeElement && document.activeElement.id };
    })()`);
    check('preset roving focus works with ArrowLeft/ArrowRight/Home/End, activates by click, and Escape closes back to the speed pill',
      keys.right === '1.5' && keys.end === '2' && keys.home === '0.75' && keys.leftWrap === '2' && keys.picked === 2 && keys.hidden === true && keys.expanded === 'false' && keys.focus === 'voiceSpeedBtn',
      JSON.stringify(keys));

    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(120);
    const outside = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'); const before=p.hidden; document.querySelector('.welcome h1').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true})); return { before, after:p.hidden, expanded:document.getElementById('voiceSpeedBtn').getAttribute('aria-expanded') }; })()");
    check('clicking outside the speed popover closes it', outside.before === false && outside.after === true && outside.expanded === 'false', JSON.stringify(outside));

    const mutex = await ev(`(() => {
      const p=document.getElementById('voiceSpeedPanel'), t=document.getElementById('themeBtn'), tm=document.getElementById('themeMenu');
      ZivoSpeed.open(); const openA=!p.hidden; t.click(); const themeOpen=!tm.hidden, speedClosed=!!p.hidden; t.click();
      document.getElementById('reasonBtn').click(); ZivoSpeed.open(); const reasonClosed=document.getElementById('reasonMenu').hidden, speedOpen2=!p.hidden; document.getElementById('reasonBtn').click();
      document.getElementById('dictationBtn').click(); const dictOpenBefore=!document.getElementById('dictationPanel').hidden; ZivoSpeed.open(); const dictClosed=document.getElementById('dictationPanel').hidden, speedOpen3=!p.hidden; document.getElementById('dictationBtn').click();
      return { openA, themeOpen, speedClosed, reasonClosed, speedOpen2, dictOpenBefore, dictClosed, speedOpen3 };
    })()`);
    check('speed popover is mutually exclusive with the appearance, reasoning and dictation popovers',
      mutex.openA && mutex.themeOpen && mutex.speedClosed && mutex.reasonClosed && mutex.speedOpen2 && mutex.dictOpenBefore && mutex.dictClosed && mutex.speedOpen3, JSON.stringify(mutex));

    // ── 4. Persistence, normalization on load and voice-off hiding ─────────
    await ev("ZivoSpeed.set(1.25)"); await load('light');
    const persisted = await ev("({ speed:ZivoSpeed.get(), label:document.getElementById('voiceSpeedLabel').textContent, local:localStorage.getItem('zivo-voice-speed'), aria:document.getElementById('voiceSpeedBtn').getAttribute('aria-label') })");
    const badStored = [];
    for (const raw of ['loud', '9', '0.1', '1.234']) {
      await ev("try{localStorage.setItem('zivo-voice-speed'," + JSON.stringify(raw) + ")}catch(e){}");
      await load('light');
      badStored.push(await ev("({ raw:" + JSON.stringify(raw) + ", speed:ZivoSpeed.get(), label:document.getElementById('voiceSpeedLabel').textContent })"));
    }
    check('voice speed persists across reload; invalid stored values fall back to 1x and out-of-range values clamp, snapping to 0.05 steps',
      persisted.speed === 1.25 && persisted.label === '1.25×' && persisted.local === '1.25' && persisted.aria === 'Voice speed: 1.25x' &&
      badStored[0].speed === 1 && badStored[0].label === '1×' && badStored[1].speed === 2 && badStored[1].label === '2×' && badStored[2].speed === 0.5 && badStored[2].label === '0.5×' && badStored[3].speed === 1.25 && badStored[3].label === '1.25×',
      JSON.stringify({ persisted, badStored }));

    await ev("ZivoSpeed.set(1.5); document.getElementById('voiceSpeedBtn').click();"); await sleep(120);
    await ev("document.getElementById('voiceToggleBtn').click()"); await sleep(160);
    const offSnap = await ev("(() => { const b=document.getElementById('voiceSpeedBtn'), p=document.getElementById('voiceSpeedPanel'); return { off:document.body.classList.contains('voice-off'), display:getComputedStyle(b).display, panelHidden:p.hidden, expanded:b.getAttribute('aria-expanded'), hint:document.getElementById('hint').textContent, speed:ZivoSpeed.get(), sw:document.documentElement.scrollWidth, vw:innerWidth }; })()");
    check('turning voice off closes the speed panel and hides the speed pill while keeping the saved speed',
      offSnap.off === true && offSnap.display === 'none' && offSnap.panelHidden === true && offSnap.expanded === 'false' && offSnap.hint === 'Voice is off · type below' && offSnap.speed === 1.5 && offSnap.sw <= offSnap.vw,
      JSON.stringify(offSnap));
    await ev("document.getElementById('voiceToggleBtn').click()"); await sleep(140);
    const onSnap = await ev("(() => ({ display:getComputedStyle(document.getElementById('voiceSpeedBtn')).display, label:document.getElementById('voiceSpeedLabel').textContent, speed:ZivoSpeed.get(), off:document.body.classList.contains('voice-off') }))()");
    check('turning voice back on restores the speed pill with its saved setting', onSnap.off === false && onSnap.display !== 'none' && onSnap.label === '1.5×' && onSnap.speed === 1.5, JSON.stringify(onSnap));

    // ── 5. Real listening workspace compatibility (fake mic) ───────────────
    await load('dark');
    await ev("document.getElementById('waveBtn').click()");
    const listening = await waitFor("state === 'listening' && document.body.classList.contains('voice-open')", 8000); await sleep(250);
    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(150);
    const listenSnap = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), b=document.getElementById('voiceSpeedBtn').getBoundingClientRect(); return { listening:state==='listening', voiceMode, open:document.body.classList.contains('voice-open'), panelHidden:p.hidden, panel:{l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom)}, btn:{l:Math.round(b.left),r:Math.round(b.right),b:Math.round(b.bottom)}, vw:innerWidth, vh:innerHeight, bg:getComputedStyle(p).backgroundColor, focus:document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.speed : '' }; })()");
    await ev("document.querySelector('.vs-preset[data-speed=\"1.25\"]').click(); document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));"); await sleep(160);
    const listenAfter = await ev("(() => ({ state, voiceMode, voiceOpen:document.body.classList.contains('voice-open'), speed:ZivoSpeed.get(), panelHidden:document.getElementById('voiceSpeedPanel').hidden, focus:document.activeElement && document.activeElement.id, hint:document.getElementById('hint').textContent }))()");
    await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 5000); await sleep(200);
    check('in the real listening voice workspace the speed pill sits inside the viewport, its popover opens flat without interrupting listening, and a preset applies live',
      listening && listenSnap.listening && listenSnap.voiceMode && listenSnap.open && listenSnap.panelHidden === false && listenSnap.panel.l >= 8 && listenSnap.panel.r <= listenSnap.vw - 8 && listenSnap.panel.t >= 0 && listenSnap.panel.b <= listenSnap.vh &&
      listenSnap.bg === 'rgb(20, 22, 29)' && listenSnap.focus === '1.5' &&
      listenAfter.state === 'listening' && listenAfter.voiceMode && listenAfter.voiceOpen && listenAfter.speed === 1.25 && listenAfter.panelHidden === true && listenAfter.focus === 'voiceSpeedBtn' && /Listening/.test(listenAfter.hint),
      JSON.stringify({ listening, listenSnap, listenAfter }));

    // ── 6. Spoken playback: request payload, live playbackRate, sync, Play answer ──
    await load('dark');
    await ev("(() => { window.__spWav=" + JSON.stringify(WAV) + "; window.__spCalls=[]; window.__origFetch=window.fetch; window.fetch=function(url, opts){ const u=String(url); if (u === '/api/chat') { const b=JSON.parse(opts.body||'{}'); window.__spCalls.push(b); const speed = (typeof b.voice_speed === 'number' ? b.voice_speed : 1); return Promise.resolve(new Response(JSON.stringify({ ok:true, reply:'This is a spoken speed test with several words to reveal while the voice plays.', audio_b64:window.__spWav, voice_speed:speed, quiz:null, diagram:null, blocks:[], reasoning_effort:'high', reasoning_mode:'auto', reasoning_why:'balanced explanation depth', assistant_message_id:9600+window.__spCalls.length, user_message_id:9500+window.__spCalls.length, session_title:'Voice speed test', sources:[], tools_used:[] }),{status:200,headers:{'Content-Type':'application/json'}})); } if (u.indexOf('/api/progress') === 0) return Promise.resolve(new Response(JSON.stringify({ok:true,id:'sp',phase:'done',done:true,thinking:'',thinking_chars:0,answer_chars:10,events:1,elapsed:0.1}),{status:200,headers:{'Content-Type':'application/json'}})); return window.__origFetch.apply(this,arguments); }; ZivoSpeed.set(1.5); return true; })()");
    await ev("(() => { const i=document.getElementById('input'); i.value='Test my speaking speed.'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const speaking = await waitFor("state === 'speaking' && window.__spCalls.length === 1 && !!document.querySelector('.msg.ai .reply-play')", 5000); await sleep(220);
    const playA = await ev("(() => { return { state, speaking:document.body.classList.contains('is-speaking'), call:window.__spCalls[0], base:ZivoSpeed.baseSpeed(), speed:ZivoSpeed.get(), rate:audioEl.playbackRate, paused:audioEl.paused, current:audioEl.currentTime, dur:audioEl.duration, revealWords:document.querySelectorAll('.msg.ai .reveal-word').length, revealed:document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, theme:document.documentElement.dataset.theme }; })()");
    check('a spoken turn sends voice_speed when not at default and starts playback at the requested speed (base 1.5, rate 1.1 baseline pace)',
      speaking && playA.state === 'speaking' && playA.call.voice_speed === 1.5 && playA.call.speak === true && playA.call.text === 'Test my speaking speed.' && playA.base === 1.5 && playA.speed === 1.5 && Math.abs(playA.rate - 1.1) < 0.01 && playA.paused === false && playA.revealWords > 5 && playA.theme === 'dark',
      JSON.stringify(playA));
    // Change speed while Zivo is still speaking.
    await ev("document.getElementById('voiceSpeedBtn').click(); document.querySelector('.vs-preset[data-speed=\"0.75\"]').click();"); await sleep(180);
    const liveSlow = await ev("(() => ({ state, paused:audioEl.paused, rate:audioEl.playbackRate, speed:ZivoSpeed.get(), base:ZivoSpeed.baseSpeed(), panelOpen:!document.getElementById('voiceSpeedPanel').hidden, speaking:document.body.classList.contains('is-speaking'), theme:document.documentElement.dataset.theme, revealed:document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length }))()");
    await ev("document.querySelector('.vs-preset[data-speed=\"2\"]').click();"); await sleep(180);
    const liveFast = await ev("(() => ({ state, paused:audioEl.paused, rate:audioEl.playbackRate, speed:ZivoSpeed.get(), base:ZivoSpeed.baseSpeed(), panelOpen:!document.getElementById('voiceSpeedPanel').hidden, revealed:document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length }))()");
    check('changing speed while Zivo is speaking applies immediately through playbackRate without pausing, restarting or changing theme',
      liveSlow.state === 'speaking' && liveSlow.paused === false && liveSlow.speed === 0.75 && Math.abs(liveSlow.rate - 0.55) < 0.01 && liveSlow.base === 1.5 && liveSlow.panelOpen === true && liveSlow.speaking === true && liveSlow.theme === 'dark' &&
      liveFast.state === 'speaking' && liveFast.paused === false && liveFast.speed === 2 && Math.abs(liveFast.rate - ((2 / 1.5) * 1.1)) < 0.01 && liveFast.base === 1.5 && liveFast.panelOpen === true,
      JSON.stringify({ liveSlow, liveFast }));
    await shot('speed-speaking-live-dark');
    // Close panel and stop the speech via the dock orb.
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); document.getElementById('dockOrbBtn').click();"); await waitFor("state === 'idle'", 4000); await sleep(180);
    const ended = await ev("({ state, paused:audioEl.paused, isSpeaking:document.body.classList.contains('is-speaking'), dockHidden:document.getElementById('voiceDock').hidden, playBtn:!!document.querySelector('.msg.ai .reply-play') })");
    check('closing the speed popover leaves speech running and the dock stop settles the turn cleanly', ended.state === 'idle' && ended.paused === true && ended.isSpeaking === false && ended.dockHidden === true && ended.playBtn === true, JSON.stringify(ended));

    // Play answer on that reply at a different speed uses the reply base speed.
    await ev("ZivoSpeed.set(2); document.querySelector('.msg.ai .reply-play').click();"); await sleep(240);
    const replay = await ev("(() => ({ state, rate:audioEl.playbackRate, base:ZivoSpeed.baseSpeed(), speed:ZivoSpeed.get(), paused:audioEl.paused }))()");
    await ev("document.getElementById('dockOrbBtn').click();"); await waitFor("state === 'idle'", 4000); await sleep(160);
    check('Play answer replays the stored reply at its own base speed, compensated to the current setting',
      replay.state === 'speaking' && replay.base === 1.5 && replay.speed === 2 && Math.abs(replay.rate - ((2 / 1.5) * 1.1)) < 0.01 && replay.paused === false, JSON.stringify(replay));

    // Default 1x keeps the legacy /api/chat payload (no voice_speed key).
    await ev("ZivoSpeed.set(1); (() => { const i=document.getElementById('input'); i.value='Default speed request'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    await waitFor("state === 'speaking' && window.__spCalls.length === 2", 5000); await sleep(180);
    const defaultCall = await ev("(() => { const c=window.__spCalls[1]; return { keys:Object.keys(c), hasSpeed:Object.prototype.hasOwnProperty.call(c,'voice_speed'), speed:ZivoSpeed.get(), rate:audioEl.playbackRate, base:ZivoSpeed.baseSpeed(), state, paused:audioEl.paused }; })()");
    await ev("document.getElementById('dockOrbBtn').click();"); await waitFor("state === 'idle'", 4000); await sleep(160);
    check('at the default 1x setting the chat payload omits voice_speed (legacy shape) and plays at the slightly brisk 1.1 baseline rate',
      defaultCall.hasSpeed === false && defaultCall.keys.indexOf('voice_speed') === -1 && defaultCall.speed === 1 && Math.abs(defaultCall.rate - 1.1) < 0.01 && defaultCall.base === 1 && defaultCall.state === 'speaking' && defaultCall.paused === false,
      JSON.stringify(defaultCall));

    // ── 7. Real Kokoro proof: synthesis speed changes audio duration ────────
    const ttsScript = [
      'import json, base64, io, soundfile as sf',
      'import tutor_app',
      'text = "This is a natural voice speed check for Zivo."',
      'out = {}',
      'for spd in (1.0, 1.5):',
      '    b64, secs, dur = tutor_app.tts_b64(text, spd)',
      '    data, sr = sf.read(io.BytesIO(base64.b64decode(b64)), dtype="float32")',
      '    out[str(spd)] = {"dur": round(float(len(data) / sr), 3), "adur": round(float(dur), 3), "b64": len(b64)}',
      'print(json.dumps(out))'
    ].join('\n');
    const ttsRes = spawnSync(PY, ['-c', ttsScript], { cwd: process.cwd(), encoding: 'utf8', timeout: 120000 });
    let ttsOk = false, ttsInfo = null;
    if (ttsRes.status === 0) {
      try { ttsInfo = JSON.parse((ttsRes.stdout || '').trim().split('\n').pop()); } catch (e) { ttsInfo = { error: String(e), out: (ttsRes.stdout || '').slice(-200) }; }
      if (ttsInfo && ttsInfo['1.0'] && ttsInfo['1.5']) {
        const ratio = ttsInfo['1.0'].dur / ttsInfo['1.5'].dur;
        ttsOk = ratio >= 1.15 && ratio <= 1.75 && ttsInfo['1.5'].dur < ttsInfo['1.0'].dur && ttsInfo['1.0'].dur > 0.5;
        ttsInfo.ratio = Math.round(ratio * 100) / 100;
      }
    } else ttsInfo = { status: ttsRes.status, err: (ttsRes.stderr || '').slice(-300) };
    check('real Kokoro synthesis at 1.5x produces a shorter WAV than 1.0x (duration ratio near 1.5)', ttsOk, JSON.stringify(ttsInfo));

    // ── 8. Dark desktop, mobile 390 and fold 280 flat layouts ───────────────
    await viewport(1440, 900, false, 1); await load('dark');
    await ev("ZivoSpeed.set(1.5); document.getElementById('voiceSpeedBtn').click();"); await sleep(180);
    const dark = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), active=document.querySelector('.vs-preset[aria-pressed=\"true\"]'); const ps=getComputedStyle(p), as=getComputedStyle(active), bs=getComputedStyle(document.getElementById('voiceSpeedBtn')); return { bg:ps.backgroundColor, img:ps.backgroundImage, shadow:ps.boxShadow, activeBg:as.backgroundColor, activeColor:as.color, btnBg:bs.backgroundColor, btnExpanded:document.getElementById('voiceSpeedBtn').getAttribute('aria-expanded'), rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), wrapTop:Math.round(document.querySelector('.composer-wrap').getBoundingClientRect().top), sw:document.documentElement.scrollWidth }; })()");
    await shot('speed-panel-dark');
    check('dark desktop speed popover uses flat obsidian fills: solid panel, solid blue active preset and expanded pill',
      dark.bg === 'rgb(20, 22, 29)' && dark.img === 'none' && dark.shadow === 'none' && dark.activeBg === 'rgb(61, 118, 242)' && dark.activeColor === 'rgb(255, 255, 255)' && dark.btnBg === 'rgb(27, 44, 77)' && dark.btnExpanded === 'true' && dark.rect[0] >= 8 && dark.rect[2] <= dark.vw - 8 && dark.rect[1] >= dark.topbarB && dark.rect[3] <= dark.wrapTop && dark.sw <= dark.vw,
      JSON.stringify(dark));

    await viewport(390, 844, true, 2); await load('light'); await ev("ZivoSpeed.set(1.25)");
    const mobile0 = await ev("(() => { const b=document.getElementById('voiceSpeedBtn'), r=b.getBoundingClientRect(), h=document.getElementById('hint').getBoundingClientRect(), meta=document.querySelector('.composer-meta').getBoundingClientRect(); return { label:document.getElementById('voiceSpeedLabel').textContent, btn:[Math.round(r.left),Math.round(r.right),Math.round(r.width),Math.round(r.height)], hint:[Math.round(h.left),Math.round(h.right)], gap:Math.round(r.left-h.right), meta:[Math.round(meta.left),Math.round(meta.right),Math.round(meta.bottom)], sw:document.documentElement.scrollWidth, vw:innerWidth, vh:innerHeight }; })()");
    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(180);
    const mobile = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), presets=[...p.querySelectorAll('.vs-preset')].map(x=>x.getBoundingClientRect()), range=document.getElementById('voiceSpeedRange').getBoundingClientRect(); return { hidden:p.hidden, rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom),Math.round(r.width)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), wrapTop:Math.round(document.querySelector('.composer-wrap').getBoundingClientRect().top), presetsInside: presets.every(x=>x.left>=r.left && x.right<=r.right && x.top>=r.top && x.bottom<=r.bottom), rangeInside: range.left>=r.left && range.right<=r.right, sw:document.documentElement.scrollWidth, bg:getComputedStyle(p).backgroundColor, shadow:getComputedStyle(p).boxShadow, focus:document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.speed : '' }; })()");
    await shot('speed-panel-mobile-light');
    // Open in listening voice mode at 390 to verify the longer hint still fits with the pill.
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); document.getElementById('waveBtn').click();"); await waitFor("state === 'listening' && document.body.classList.contains('voice-open')", 8000); await sleep(240);
    const mobVoice = await ev("(() => { const b=document.getElementById('voiceSpeedBtn'), r=b.getBoundingClientRect(), h=document.getElementById('hint').getBoundingClientRect(), meta=document.querySelector('.composer-meta').getBoundingClientRect(); return { state, btn:[Math.round(r.left),Math.round(r.right),Math.round(r.width),Math.round(r.height)], hint:[Math.round(h.left),Math.round(h.right)], gap:Math.round(r.left-h.right), metaR:Math.round(meta.right), sw:document.documentElement.scrollWidth, vw:innerWidth, hintText:document.getElementById('hint').textContent, btnDisplay:getComputedStyle(b).display }; })()");
    await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 5000); await sleep(200);
    check('390 px light: speed pill fits beside the hint, popover fits inside the viewport above the composer, and the longer listening hint still fits with the pill',
      mobile0.btn[0] >= 0 && mobile0.btn[1] <= 390 - 8 && mobile0.gap >= 3 && mobile0.meta[2] <= mobile0.vh && mobile0.sw <= mobile0.vw && mobile0.label === '1.25×' &&
      mobile.hidden === false && mobile.rect[0] >= 8 && mobile.rect[2] <= mobile.vw - 8 && mobile.rect[1] >= mobile.topbarB && mobile.rect[3] <= mobile.wrapTop && mobile.rect[4] <= 314 && mobile.presetsInside && mobile.rangeInside && mobile.sw <= mobile.vw && mobile.bg === 'rgb(255, 255, 255)' && mobile.shadow === 'none' &&
      mobVoice.state === 'listening' && mobVoice.btnDisplay !== 'none' && mobVoice.btn[0] >= 0 && mobVoice.btn[1] <= 390 - 8 && mobVoice.gap >= 3 && mobVoice.metaR <= 390 && mobVoice.sw <= mobVoice.vw && /Listening/.test(mobVoice.hintText),
      JSON.stringify({ mobile0, mobile, mobVoice }));

    await viewport(280, 653, true, 2); await load('dark'); await ev("ZivoSpeed.set(1.25)"); await sleep(150);
    const fold0 = await ev("(() => { const b=document.getElementById('voiceSpeedBtn'), r=b.getBoundingClientRect(), h=document.getElementById('hint').getBoundingClientRect(); return { label:document.getElementById('voiceSpeedLabel').textContent, iconDisplay:getComputedStyle(document.querySelector('.voice-speed-ico')).display, btn:[Math.round(r.left),Math.round(r.right),Math.round(r.width),Math.round(r.height)], hint:[Math.round(h.left),Math.round(h.right)], gap:Math.round(r.left-h.right), sw:document.documentElement.scrollWidth, vw:innerWidth }; })()");
    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(180);
    const fold = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), presets=[...p.querySelectorAll('.vs-preset')].map(x=>x.getBoundingClientRect()), range=document.getElementById('voiceSpeedRange').getBoundingClientRect(), note=document.querySelector('.vs-note'); return { hidden:p.hidden, rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom),Math.round(r.width)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), wrapTop:Math.round(document.querySelector('.composer-wrap').getBoundingClientRect().top), presetsInside:presets.every(x=>x.left>=r.left && x.right<=r.right), rangeInside:range.left>=r.left && range.right<=r.right, noteDisplay:getComputedStyle(note).display, sw:document.documentElement.scrollWidth, bg:getComputedStyle(p).backgroundColor }; })()");
    await shot('speed-panel-fold-dark');
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));");
    // Short landscape panel fit.
    await viewport(568, 320, true, 2); await load('dark'); await ev("ZivoSpeed.set(1.5); document.getElementById('voiceSpeedBtn').click();"); await sleep(180);
    const short = await ev("(() => { const p=document.getElementById('voiceSpeedPanel'), r=p.getBoundingClientRect(), note=document.querySelector('.vs-note'), presets=[...p.querySelectorAll('.vs-preset')].map(x=>x.getBoundingClientRect()); return { rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom),Math.round(r.width)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), wrapTop:Math.round(document.querySelector('.composer-wrap').getBoundingClientRect().top), noteDisplay:getComputedStyle(note).display, presetsInside:presets.every(x=>x.left>=r.left && x.right<=r.right), overflowY:getComputedStyle(p).overflowY, sw:document.documentElement.scrollWidth }; })()");
    check('280 px dark fold and 568x320 short landscape fit the speed pill and flat popover inside the viewport with compact presets and no page overflow',
      fold0.label === '1.25×' && fold0.iconDisplay === 'none' && fold0.btn[0] >= 0 && fold0.btn[1] <= 280 - 8 && fold0.gap >= 3 && fold0.sw <= fold0.vw &&
      fold.hidden === false && fold.rect[0] >= 8 && fold.rect[2] <= fold.vw - 8 && fold.rect[1] >= fold.topbarB && fold.rect[3] <= fold.wrapTop && fold.presetsInside && fold.rangeInside && fold.noteDisplay === 'none' && fold.sw <= fold.vw && fold.bg === 'rgb(20, 22, 29)' &&
      short.rect[0] >= 8 && short.rect[2] <= short.vw - 8 && short.rect[1] >= short.topbarB && short.rect[3] <= short.wrapTop && short.rect[4] <= 320 && short.presetsInside && short.noteDisplay === 'none' && short.sw <= short.vw,
      JSON.stringify({ fold0, fold, short }));

    check('no uncaught page exceptions or console errors across voice speed QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nVOICE SPEED SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    try { await ev("try { localStorage.removeItem('zivo-voice-speed'); localStorage.setItem('zivo-theme','light'); localStorage.setItem('zivo-voice','on'); } catch(e) {} return true;"); } catch (e) {}
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('VOICE SPEED QA FATAL', e);
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
