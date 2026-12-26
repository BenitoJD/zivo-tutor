#!/usr/bin/env node
/* Responsive all-device QA for Zivo (no LLM calls, no audio playback needed).
 *
 * Checks:
 *  A. 41 viewports: 280px fold → 390px phones → landscape phones → tablets/split view →
 *     laptops with browser-chrome heights → desktops → 3440 ultrawide → 200-400% zoom.
 *     For each: light home layout and dark voice-listening layout (overflow, topbar,
 *     hero/headline overlap, floating orb geometry, pill controls, hint visibility).
 *  B. Realistic transcript stress at 25 viewports: long replies, 2 MCQs, a validated
 *     diagram, long unbroken tokens, in BOTH light chat and dark voice-mode idle.
 *  C. Long multi-line composer input (6 sizes), 320px long toast, keyboard offset,
 *     live portrait↔landscape rotation without reload, and long-filename upload chips.
 *  D. Safe-area / dynamic viewport / keyboard plumbing presence.
 *
 * Chrome CDP on 9222 with fake microphone flags; server on 8787:
 *   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --no-sandbox  *     --window-size=1440,900 --remote-debugging-port=9222 --user-data-dir=/tmp/chrome-zivo-resp  *     --use-fake-device-for-media-stream --use-fake-ui-for-media-stream  *     --use-file-for-fake-audio-capture="$PWD/sample_answer_48k.wav"  *     --autoplay-policy=no-user-gesture-required about:blank &
 *   node qa_responsive.js
 */
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const SHOTS = '/tmp/zivo_responsive_qa';
fs.mkdirSync(SHOTS, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const DEVICES = [
  {n:'fold-280x653',w:280,h:653,dpr:2,m:1},
  {n:'phone-320x480',w:320,h:480,dpr:2,m:1},
  {n:'phone-320x568',w:320,h:568,dpr:2,m:1},
  {n:'phone-360x560',w:360,h:560,dpr:2,m:1},
  {n:'phone-360x640',w:360,h:640,dpr:2,m:1},
  {n:'phone-375x600',w:375,h:600,dpr:2,m:1},
  {n:'phone-375x667',w:375,h:667,dpr:2,m:1},
  {n:'phone-375x812',w:375,h:812,dpr:3,m:1},
  {n:'phone-390x844',w:390,h:844,dpr:3,m:1},
  {n:'phone-412x915',w:412,h:915,dpr:3,m:1},
  {n:'phone-430x932',w:430,h:932,dpr:3,m:1},
  {n:'land-480x320',w:480,h:320,dpr:2,m:1},
  {n:'land-568x320',w:568,h:320,dpr:2,m:1},
  {n:'land-667x375',w:667,h:375,dpr:2,m:1},
  {n:'land-736x414',w:736,h:414,dpr:3,m:1},
  {n:'land-812x375',w:812,h:375,dpr:3,m:1},
  {n:'land-844x390',w:844,h:390,dpr:3,m:1},
  {n:'land-896x414',w:896,h:414,dpr:3,m:1},
  {n:'land-932x430',w:932,h:430,dpr:3,m:1},
  {n:'tablet-600x960',w:600,h:960,dpr:2,m:1},
  {n:'tablet-768x1024',w:768,h:1024,dpr:2,m:1},
  {n:'tablet-768x600',w:768,h:600,dpr:2,m:1},
  {n:'tablet-820x1180',w:820,h:1180,dpr:2,m:1},
  {n:'tablet-834x1194',w:834,h:1194,dpr:2,m:1},
  {n:'tablet-1024x768',w:1024,h:768,dpr:2,m:1},
  {n:'tablet-1180x820',w:1180,h:820,dpr:2,m:1},
  {n:'laptop-1280x720',w:1280,h:720,dpr:2,m:0},
  {n:'laptop-1280x650',w:1280,h:650,dpr:2,m:0},
  {n:'laptop-1366x650',w:1366,h:650,dpr:1,m:0},
  {n:'laptop-1366x768',w:1366,h:768,dpr:1,m:0},
  {n:'laptop-1440x700',w:1440,h:700,dpr:1,m:0},
  {n:'desktop-1440x900',w:1440,h:900,dpr:1,m:0},
  {n:'desktop-1536x864',w:1536,h:864,dpr:1,m:0},
  {n:'desktop-1680x1050',w:1680,h:1050,dpr:1,m:0},
  {n:'desktop-1920x1080',w:1920,h:1080,dpr:1,m:0},
  {n:'desktop-2560x1440',w:2560,h:1440,dpr:1,m:0},
  {n:'ultrawide-3440',w:3440,h:1440,dpr:1,m:0},
  {n:'zoom200-720x450',w:720,h:450,dpr:1,m:0},
  {n:'zoom250-640x360',w:640,h:360,dpr:1,m:0},
  {n:'zoom300-480x270',w:480,h:270,dpr:1,m:0},
  {n:'zoom400-320x225',w:320,h:225,dpr:1,m:0},
];
const CONTENT_DEVICES = ['fold-280x653','phone-320x480','phone-320x568','phone-360x560','phone-375x667','phone-390x844','phone-430x932','land-480x320','land-568x320','land-667x375','land-844x390','land-932x430','tablet-600x960','tablet-768x1024','tablet-768x600','tablet-1024x768','tablet-1180x820','laptop-1280x650','laptop-1366x650','desktop-1440x900','desktop-1920x1080','ultrawide-3440','zoom200-720x450','zoom300-480x270','zoom400-320x225'].map(n => DEVICES.find(d => d.n === n));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; } else { fail++; failures.push(name + (detail ? ': ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const short = d => d.replace('phone-', '').replace('tablet-', 'tab-').replace('desktop-', 'dt-').replace('laptop-', 'lt-');
(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('evaluate: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(SHOTS, name), Buffer.from(r.data, 'base64')); };
  const setVp = async (w, h, dpr, m) => { await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!m }); await sleep(150); };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 60; k++) { await sleep(120); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(500); };
  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
  // Home is tested on Auto + system light. Voice and dark transcript checks choose Dark explicitly below.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });

  // ---------- A. Device matrix: home + dark voice listening ----------
  const HOME = "(() => { const q=s=>document.querySelector(s), rr=e=>e?e.getBoundingClientRect():null; const top=rr(q('.topbar')), hero=rr(q('.welcome .hero-orb-wrap')), hd=rr(q('.welcome h1')), wrap=rr(q('.composer-wrap')), comp=rr(q('.composer')), hint=rr(q('#hint')), newc=rr(q('#newChat')); return {sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,topT:Math.round(top.top),topB:Math.round(top.bottom),heroD:getComputedStyle(q('.welcome .hero-orb-wrap')).display,heroT:Math.round(hero.top),heroB:Math.round(hero.bottom),heroW:Math.round(hero.width),h1:hd?{t:Math.round(hd.top),b:Math.round(hd.bottom),l:Math.round(hd.left),r:Math.round(hd.right),w:Math.round(hd.width)}:null,wrapT:Math.round(wrap.top),compT:Math.round(comp.top),compB:Math.round(comp.bottom),compX:Math.round(comp.right),hintB:Math.round(hint.bottom),newR:Math.round(newc.right)}; })()";
  const VOICE = "(() => { const q=s=>document.querySelector(s), rr=e=>e?e.getBoundingClientRect():null; const top=rr(q('.topbar')), orb=rr(q('#waveBtn')), comp=rr(q('.composer')), inpt=rr(q('#input')), mic=rr(q('#voiceMicBtn')), end=rr(q('#voiceEndBtn')), hint=rr(q('#hint')), h1=rr(q('.welcome h1')), hd=rr(q('.welcome h1')); const hvis=hd&&hd.width>2; return {state,voiceMode,voiceOpen:document.body.classList.contains('voice-open'),sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,topT:Math.round(top.top),orb:{t:Math.round(orb.top),b:Math.round(orb.bottom),l:Math.round(orb.left),r:Math.round(orb.right),w:Math.round(orb.width)},comp:{t:Math.round(comp.top),b:Math.round(comp.bottom),l:Math.round(comp.left),r:Math.round(comp.right),sw:q('.composer').scrollWidth,cw:q('.composer').clientWidth},input:{l:Math.round(inpt.left),r:Math.round(inpt.right),w:Math.round(inpt.width)},mic:{l:Math.round(mic.left),r:Math.round(mic.right),t:Math.round(mic.top),b:Math.round(mic.bottom),d:getComputedStyle(q('#voiceMicBtn')).display},end:{l:Math.round(end.left),r:Math.round(end.right),t:Math.round(end.top),b:Math.round(end.bottom),d:getComputedStyle(q('#voiceEndBtn')).display},hint:{t:Math.round(hint.top),b:Math.round(hint.bottom)},h1:hvis?{t:Math.round(h1.top),b:Math.round(h1.bottom)}:null,heroD:getComputedStyle(q('.welcome .hero-orb-wrap')).display,welcomeHidden:q('#welcome').hidden,sendD:getComputedStyle(q('#sendBtn')).display}; })()";
  await load();
  for (const d of DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await load();
    const hm = await ev(HOME); const hf = [];
    if (hm.sw > hm.vw + 1) hf.push('scrollX'); if (hm.sh > hm.vh + 1) hf.push('scrollY'); if (hm.h1.w > 0 && hm.heroD !== 'none' && hm.heroT < hm.topB - 1) hf.push('heroUnderTopbar'); if (hm.h1.w > 0 && hm.h1.t < hm.topB - 1) hf.push('h1UnderTopbar'); if (hm.h1.w > 0 && hm.h1.b > hm.wrapT + 1) hf.push('h1BehindComposer'); if (hm.heroD !== 'none' && hm.heroB > hm.wrapT + 1) hf.push('heroBehindComposer'); if (hm.h1.w > 0 && hm.h1.b > hm.vh + 1) hf.push('h1BelowFold'); if (hm.newR > hm.vw + 1) hf.push('newChatOutside'); if (hm.hintB > hm.vh + 1) hf.push('hintCut');
    check('home '+d.n, hf.length === 0, hf.join(', ') + ' ' + JSON.stringify({h1:hm.h1,wrapT:hm.wrapT,vh:hm.vh,sh:hm.sh}));
    await shot('home-'+d.n+'.png');
    // Keep the light home above, then choose Dark explicitly for the dark voice room.
    await ev("themePref='dark'; applyTheme(false);"); await sleep(300);
    await ev("document.getElementById('waveBtn').click()"); await sleep(720);
    const vm = await ev(VOICE); const vf = [];
    if (!vm.voiceMode || !vm.voiceOpen) vf.push('notVoice'); if (vm.state !== 'listening') vf.push('notListening'); if (vm.sw > vm.vw + 1) vf.push('scrollX'); if (vm.sh > vm.vh + 1) vf.push('scrollY'); if (vm.orb.b > vm.comp.t) vf.push('orbOverPill'); if (vm.orb.t < vm.topT - 1) vf.push('orbUnderTopbar'); if (vm.h1 && vm.h1.t < vm.topT - 1) vf.push('h1UnderTopbar'); if (vm.h1 && vm.h1.b > vm.orb.t) vf.push('h1OverlapsOrb'); if (Math.abs((vm.orb.l + vm.orb.r)/2 - (vm.comp.l + vm.comp.r)/2) > 2) vf.push('orbOffCentre'); if (vm.orb.r > vm.vw + 1 || vm.orb.l < -1) vf.push('orbX'); if (vm.comp.sw > vm.comp.cw + 1) vf.push('pillOverflow'); if (vm.end.r > vm.comp.r - 1 || vm.end.b > vm.comp.b + 1) vf.push('endOut'); if (vm.mic.l < vm.input.r - 1) vf.push('micOverInput'); if (vm.hint.b > vm.vh + 1) vf.push('hintCut'); if (vm.input.w < 30) vf.push('inputTiny=' + vm.input.w); if (vm.sendD !== 'none') vf.push('sendVisible');    check('voice listening '+d.n, vf.length === 0, vf.join(', ') + ' ' + JSON.stringify({orb:vm.orb,comp:vm.comp,h1:vm.h1,kb:vm.hint}));
    if (['fold-280x653','phone-320x480','phone-320x568','phone-390x844','land-480x320','land-568x320','land-667x375','land-844x390','land-932x430','tablet-768x600','zoom200-720x450','zoom400-320x225'].includes(d.n)) await shot('voice-'+d.n+'.png');
    await ev("document.getElementById('voiceEndBtn').click()"); await sleep(180);
  }

  // ---------- B. Realistic transcript stress (light + dark voice idle) ----------
  const goodSvg = fs.readFileSync(path.join(process.cwd(), 'harness/skills/diagram/scripts/fixtures/good.svg'), 'utf8');
  const replyA = 'A stack and a queue are both linear collections, but they remove items from opposite ends. ' + 'A stack follows last in, first out: the most recently added item leaves first, like plates on a spring-loaded pile. A queue follows first in, first out: the oldest item leaves first, like people in a checkout line. '.repeat(4);
  const replyB = 'Sunlight is a mixture of wavelengths. Air molecules are much smaller than the wavelengths of visible light, so they scatter short-wavelength blue light far more strongly than long-wavelength red light. That scattered blue reaches your eyes from every direction, which is why the clear sky looks blue. '.repeat(4);
  const quizA = {question:'Which option correctly describes how a stack and a queue remove items?', options:['A stack removes the newest item first; a queue removes the oldest item first.','A stack removes the oldest item first; a queue removes the newest item first.','Both remove the most recently added item first.','Both remove items strictly in arrival order.'], answer:0, explanation:'A stack is LIFO and a queue is FIFO; the other choices swap or merge those rules.'};
  const quizB = {question:'Which statement best explains why the sky is blue?', options:['Air absorbs red light, leaving mostly blue to reach us.','The sky reflects the blue colour of the oceans.','Air molecules scatter short-wavelength blue light much more strongly than long-wavelength red light.','The Sun emits far more blue light than red light.'], answer:2, explanation:'Rayleigh scattering redirects short wavelengths from all directions of the sky toward your eyes.'};
  await setVp(1440, 900, 1, 0); await load();
  const built = await ev("(() => { const dg="+JSON.stringify(goodSvg)+", qa="+JSON.stringify(quizA)+", qb="+JSON.stringify(quizB)+", ra="+JSON.stringify(replyA)+", rb="+JSON.stringify(replyB)+"; hideWelcome(); addUser('Explain stacks and queues please. '+ 'W'.repeat(170)); const r1=addAssistant(ra, null, 'max', qa, dg, null); r1.complete(); addUser('Why is the sky blue?'); const r2=addAssistant(rb, null, 'max', qb, null, null); r2.complete(); setState('idle'); jumpDown(); return {msgs:document.querySelectorAll('#thread .msg').length,quiz:document.querySelectorAll('.quiz').length,diagrams:document.querySelectorAll('.diagram-card svg').length}; })()");
  check('stress transcript built (2 long replies, 2 MCQs, 1 Pi-format diagram, unbroken token)', built.msgs === 4 && built.quiz === 2 && built.diagrams === 1, JSON.stringify(built));
  const TEXTM = "(() => { const q=s=>document.querySelector(s), rr=e=>e?e.getBoundingClientRect():null; const over=[]; for (const el of document.querySelectorAll('#thread *')) { if (el.closest('svg')) continue; const r=el.getBoundingClientRect(); if (r.width>2 && (r.right>innerWidth+1 || r.left<-1)) { over.push((el.tagName||'')+'.'+(typeof el.className==='string'?el.className:'').slice(0,26)); if (over.length>=5) break; } } const last=[...document.querySelectorAll('#thread .msg')].pop(); const orb=rr(q('#waveBtn')), comp=rr(q('.composer')), hint=rr(q('#hint')); return {state,voiceMode,voiceOpen:document.body.classList.contains('voice-open'),bg:getComputedStyle(document.body).backgroundColor,placeholder:q('#input').placeholder,sendD:getComputedStyle(q('#sendBtn')).display,sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,over,scrollY:Math.round(window.scrollY),lastB:last?Math.round(last.getBoundingClientRect().bottom):null,orb:{t:Math.round(orb.top),b:Math.round(orb.bottom),l:Math.round(orb.left),r:Math.round(orb.right),w:Math.round(orb.width)},comp:{t:Math.round(comp.top),b:Math.round(comp.bottom),l:Math.round(comp.left),r:Math.round(comp.right),sw:q('.composer').scrollWidth,cw:q('.composer').clientWidth},hintB:Math.round(hint.bottom),hitBottom:Math.round(document.documentElement.scrollHeight - window.scrollY - innerHeight)}; })()";
  for (const d of CONTENT_DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await sleep(220); await ev('jumpDown()'); await sleep(140);
    const m = await ev(TEXTM); const f = [];
    if (m.sw > m.vw + 1) f.push('scrollX'); if (m.over.length) f.push('over[' + m.over.join('|') + ']'); if (m.lastB !== null && m.lastB > m.comp.t - 1) f.push('lastUnderPill'); if (m.scrollY < 1) f.push('notScrolled'); if (m.comp.b > m.vh + 1) f.push('pillBelow'); if (m.hintB > m.vh + 1) f.push('hintCut'); if (m.lastB !== null && m.lastB > m.vh + 1) f.push('lastBelow');
    check('light transcript '+d.n, f.length === 0, f.join(', ') + ' ' + JSON.stringify({lastB:m.lastB,comp:m.comp,vh:m.vh,sh:m.sh}));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','land-667x375','tablet-768x600','zoom400-320x225'].includes(d.n)) await shot('light-transcript-'+d.n+'.png');
  }
  await setVp(390, 844, 3, 1); await sleep(720); // let the last exit transition settle before direct transcript setup
  await ev("themePref='dark'; applyTheme(false); enterVoiceMode(); setState('idle'); hideWelcome(); jumpDown();");
  for (const d of CONTENT_DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await sleep(250); await ev('jumpDown()'); await sleep(140);
    const m = await ev(TEXTM); const f = [];
    if (!m.voiceMode || !m.voiceOpen) f.push('voiceLost'); if (m.placeholder !== 'Type') f.push('placeholder=' + m.placeholder); if (m.sendD !== 'none') f.push('sendVisible'); if (m.sw > m.vw + 1) f.push('scrollX'); if (m.over.length) f.push('over[' + m.over.join('|') + ']'); if (m.lastB !== null && m.lastB > m.orb.t + 1) f.push('lastUnderOrb'); if (m.orb.b > m.comp.t) f.push('orbOverPill'); if (m.orb.w < 58) f.push('orbTiny'); if (m.orb.r > m.vw + 1 || m.orb.l < -1) f.push('orbX'); if (m.comp.b > m.vh + 1) f.push('pillBelow'); if (m.hintB > m.vh + 1) f.push('hintCut'); if (m.lastB !== null && m.lastB > m.vh + 1) f.push('lastBelow');
    if (d.n === 'desktop-1440x900' || d.n === 'tablet-768x1024') { const rgb = String(m.bg).match(/\d+/g) || []; if (!(rgb.length >= 3 && Math.max(+rgb[0], +rgb[1], +rgb[2]) < 80)) f.push('notDark'); }
    check('dark voice transcript '+d.n, f.length === 0, f.join(', ') + ' ' + JSON.stringify({lastB:m.lastB,orb:m.orb,comp:m.comp,vh:m.vh}));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','land-667x375','tablet-768x600','zoom400-320x225'].includes(d.n)) await shot('dark-transcript-'+d.n+'.png');
  }
  await setVp(390, 844, 3, 1); await sleep(150); await ev("document.getElementById('voiceEndBtn').click()"); await sleep(250);

  // ---------- C. Composer growth, toast, keyboard offset, live rotation, upload chips ----------
  const longQ = 'Explain step by step how a hash table resolves collisions with separate chaining, including load factor, resizing, worst-case complexity, and one concrete example with keys 12, 22 and 32. '.repeat(3);
  for (const n of ['fold-280x653','phone-320x480','phone-390x844','land-568x320','zoom400-320x225','desktop-1440x900']) {
    const d = DEVICES.find(x => x.n === n); await setVp(d.w, d.h, d.dpr, d.m); await load();
    const r = await ev("(() => { const i=document.getElementById('input'); i.value="+JSON.stringify(longQ)+"; i.dispatchEvent(new Event('input',{bubbles:true})); const comp=document.querySelector('.composer').getBoundingClientRect(), wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), hd=document.querySelector('.welcome h1').getBoundingClientRect(), send=document.getElementById('sendBtn').getBoundingClientRect(), hint=document.getElementById('hint').getBoundingClientRect(); return {sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight,compT:Math.round(comp.top),compB:Math.round(comp.bottom),compL:Math.round(comp.left),compR:Math.round(comp.right),h1B:Math.round(hd.bottom),wrapT:Math.round(wrap.top),sendR:Math.round(send.right),sendB:Math.round(send.bottom),hintB:Math.round(hint.bottom),h:Math.round(i.getBoundingClientRect().height)}; })()");
    const f = []; if (r.sw > r.vw + 1) f.push('scrollX'); if (r.compT < 0) f.push('pillOffTop'); if (r.compB > r.vh + 1) f.push('pillBelow'); if (r.h1B > r.compT + 1) f.push('h1BehindPill'); if (r.sendR > r.compR || r.sendB > r.compB) f.push('sendOut'); if (r.hintB > r.vh + 1) f.push('hintBelow'); if (r.h < 32 || r.h > 151) f.push('inputH=' + r.h);
    check('long multi-line input '+n, f.length === 0, f.join(', ') + ' ' + JSON.stringify(r));
    if (n === 'fold-280x653' || n === 'land-568x320') await shot('long-input-'+n+'.png');
  }
  await setVp(320, 480, 2, 1); await load();
  const toast = await ev("(() => { toast('Microphone unavailable: this is a deliberately long device-level error toast that must wrap inside a tiny viewport without clipping or horizontal scrolling.'); const r=document.getElementById('toast').getBoundingClientRect(); return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height),sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight}; })()");
  check('320px long toast wraps inside viewport', toast.l >= -1 && toast.r <= toast.vw + 1 && toast.b <= toast.vh + 1 && toast.sw <= toast.vw + 1 && toast.w > 200 && toast.t >= 0, JSON.stringify(toast));
  await setVp(390, 844, 3, 1); await load();
  const kb = await ev("(() => { document.documentElement.style.setProperty('--kb-offset','320px'); const wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), comp=document.querySelector('.composer').getBoundingClientRect(); const out={wrapB:Math.round(wrap.bottom),compB:Math.round(comp.bottom),compT:Math.round(comp.top),vh:innerHeight}; document.documentElement.style.removeProperty('--kb-offset'); return out; })()");
  check('on-screen keyboard offset lifts fixed composer above keyboard', kb.wrapB === 844 - 320 && kb.compB <= 844 - 320 + 1 && kb.compT > 0, JSON.stringify(kb));
  await setVp(1440, 900, 1, 0); await load();
  const goodChat = { reply: replyA, quiz: quizA, diagram: goodSvg };
  await ev("(() => { themePref='dark'; applyTheme(false); const j="+JSON.stringify(goodChat)+"; hideWelcome(); addUser('Explain stack vs queue.'); const r=addAssistant(j.reply, null, 'max', j.quiz, j.diagram, null); r.complete(); enterVoiceMode(); setState('idle'); hideWelcome(); jumpDown(); })()");
  await setVp(390, 844, 3, 1); await sleep(250);
  const r1 = await ev("(() => { const o=document.getElementById('waveBtn').getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {orbW:Math.round(o.width),orbCx:Math.round(o.left+o.width/2),compCx:Math.round(c.left+c.width/2),sw:document.documentElement.scrollWidth}; })()");
  await setVp(844, 390, 3, 1); await sleep(300); await ev('jumpDown()'); await sleep(180);
  const r2 = await ev("(() => { const o=document.getElementById('waveBtn').getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {orbW:Math.round(o.width),orbT:Math.round(o.top),orbB:Math.round(o.bottom),compT:Math.round(c.top),compB:Math.round(c.bottom),compCx:Math.round(c.left+c.width/2),orbCx:Math.round(o.left+o.width/2),hintB:Math.round(document.getElementById('hint').getBoundingClientRect().bottom),lastB:Math.round([...document.querySelectorAll('#thread .msg')].pop().getBoundingClientRect().bottom),sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight}; })()");
  await shot('rotation-844x390-dark.png');
  await ev("document.getElementById('voiceEndBtn').click()"); await sleep(280);
  const r3 = await ev("(() => { const w=document.getElementById('waveBtn').getBoundingClientRect(); return {light:!document.body.classList.contains('voice-open'),orbW:Math.round(w.width),inComposer:document.querySelector('.composer').contains(document.getElementById('waveBtn')),sw:document.documentElement.scrollWidth}; })()");
  await setVp(390, 844, 3, 1); await sleep(250);
  const r4 = await ev("(() => { const w=document.getElementById('waveBtn').getBoundingClientRect(); return {orbW:Math.round(w.width),sw:document.documentElement.scrollWidth}; })()");
  check('live rotation 390×844 → 844×390 keeps dark voice layout + transcript above orb', r1.orbW === 86 && Math.abs(r1.orbCx - r1.compCx) <= 2 && r1.sw <= 391 && r2.orbW === 64 && r2.orbB <= r2.compT && r2.orbCx === r2.compCx && r2.hintB <= 391 && r2.sw <= 845 && r2.lastB <= r2.orbT + 1, JSON.stringify({r1, r2}));
  check('blue × after rotation returns light composer with orb in pill and no overflow', r3.light && r3.orbW === 36 && r3.inComposer && r3.sw <= 845, JSON.stringify(r3));
  check('rotating back to portrait restores mobile layout', r4.orbW === 34 && r4.sw <= 391, JSON.stringify(r4));
  // Upload chips with a long filename
  const uploadFile = '/tmp/Zivo_responsive_attachment_with_a_very_long_descriptive_filename_for_chip_wrapping_2026.txt';
  fs.writeFileSync(uploadFile, 'Zivo responsive upload test.\nThe orbital access code is RESPONSIVE-42.\n' + 'Long sentence for attachment context. '.repeat(8));
  for (const n of ['fold-280x653','phone-320x480','land-568x320','phone-390x844','desktop-1440x900']) {
    const d = DEVICES.find(x => x.n === n); await setVp(d.w, d.h, d.dpr, d.m); await load();
    const fo = await ev("document.querySelector('.composer input[type=file]')");
    if (!fo) throw new Error('file input missing');
    // Resolve the element objectId before attaching the file
    const obj = await send('Runtime.evaluate', { expression: "document.querySelector('.composer input[type=file]')" });
    await send('DOM.setFileInputFiles', { files: [uploadFile], objectId: obj.result.objectId });
    let ready = false; const t0 = Date.now(); while (Date.now() - t0 < 8000) { ready = await ev("window.ZivoUpload && window.ZivoUpload.hasReadyAttachments && window.ZivoUpload.hasReadyAttachments()"); if (ready) break; await sleep(150); }
    await sleep(220);
    const r = await ev("(() => { const tray=document.querySelector('.zivo-upload-tray'), chip=document.querySelector('.zivo-upload-chip'), wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), comp=document.querySelector('.composer').getBoundingClientRect(), hd=document.querySelector('.welcome h1').getBoundingClientRect(), hint=document.getElementById('hint').getBoundingClientRect(), tr=tray?tray.getBoundingClientRect():null, ch=chip?chip.getBoundingClientRect():null; return {vw:innerWidth,vh:innerHeight,sw:document.documentElement.scrollWidth,trayT:tr?Math.round(tr.top):null,wrapT:Math.round(wrap.top),compB:Math.round(comp.bottom),hintB:Math.round(hint.bottom),h1B:Math.round(hd.bottom),chipL:ch?Math.round(ch.left):null,chipR:ch?Math.round(ch.right):null,chipW:ch?Math.round(ch.width):null,trayR:tr?Math.round(tr.right):null,trayL:tr?Math.round(tr.left):null}; })()");
    const f = []; if (!ready) f.push('notReady'); if (r.sw > r.vw + 1) f.push('scrollX'); if (r.chipL === null) f.push('noChip'); if (r.trayL !== null && (r.trayL < -1 || r.trayR > r.vw + 1)) f.push('trayOut'); if (r.chipL !== null && (r.chipL < -1 || r.chipR > r.vw + 1)) f.push('chipOut'); if (r.hintB > r.vh + 1) f.push('hintBelow'); if (r.h1B > r.wrapT + 1) f.push('h1BehindTray');
    check('long-filename upload chip '+n, f.length === 0, f.join(', ') + ' ' + JSON.stringify(r));
    if (n === 'fold-280x653' || n === 'phone-320x480' || n === 'land-568x320') await shot('upload-'+n+'.png');
  }
  try { fs.unlinkSync(uploadFile); } catch (e) {}
  // Plumbing presence
  const plumb = await ev("(() => { const meta=document.querySelector('meta[name=viewport]').content; const st=document.querySelector('style').textContent; const root=getComputedStyle(document.documentElement); return {meta, safeL:st.includes('env(safe-area-inset-left)'), safeT:st.includes('env(safe-area-inset-top)'), dvh:st.includes('100dvh'), kb:st.includes('--kb-offset'), kvar:root.getPropertyValue('--kb-offset').trim(), topbarVar:root.getPropertyValue('--topbar-h').trim()}; })()");
  check('safe-area, dynamic viewport, topbar var and keyboard plumbing present', plumb.meta.includes('viewport-fit=cover') && plumb.meta.includes('interactive-widget=resizes-content') && plumb.safeL && plumb.safeT && plumb.dvh && plumb.kb && /^\d+px$/.test(plumb.topbarVar) && parseFloat(plumb.topbarVar) >= 44, JSON.stringify(plumb));
  check('no uncaught page exceptions', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nRESPONSIVE SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; devices=' + DEVICES.length + ' (home+voice), transcript sizes=' + CONTENT_DEVICES.length + '; screenshots=' + SHOTS);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('RESPONSIVE QA FATAL', e); process.exit(2); });
