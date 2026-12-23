#!/usr/bin/env node
/* Theme QA: Auto / Light / Dark appearance, system following, persistence, menu keyboard,
 * theme-aware orbs, dark chat/quiz/upload surfaces, light voice workspace, live switching in voice,
 * 280px menu fit and theme-color/meta coherence.
 * Requires Zivo on :8787 and Chrome CDP :9222 with fake media flags.
 */
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_themes_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const reply = 'A stack and a queue are both linear collections, but they remove items from opposite ends. A stack follows last in, first out: the most recently added item leaves first, like plates on a spring-loaded pile. A queue follows first in, first out: the oldest item leaves first, like people in a checkout line.';
const quiz = { question: 'Which option correctly describes how a stack and a queue remove items?', options: ['A stack removes the newest item first; a queue removes the oldest item first.', 'A stack removes the oldest item first; a queue removes the newest item first.', 'Both remove the most recently added item first.', 'Both remove items strictly in arrival order.'], answer: 0, explanation: 'A stack is LIFO and a queue is FIFO; the other choices swap or merge those rules.' };
(async () => {
  const goodSvg = fs.readFileSync(path.join(process.cwd(), 'harness/skills/diagram/scripts/fixtures/good.svg'), 'utf8');
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name), Buffer.from(r.data, 'base64')); };
  const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(120); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(700); };
  const setSystem = async mode => { await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: mode }] }); await sleep(660); };
  const storePref = async pref => ev("(() => { try { if (" + JSON.stringify(pref) + " === 'auto') localStorage.removeItem('zivo-theme'); else localStorage.setItem('zivo-theme', " + JSON.stringify(pref) + "); return localStorage.getItem('zivo-theme'); } catch(e) { return 'ERR:' + e.message; } })()");
  const setPref = async pref => { await storePref(pref); await load(); };
  const key = async (k, code) => { const vk = k === 'Escape' ? 27 : k === 'ArrowDown' ? 40 : k === 'ArrowUp' ? 38 : 0; await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code: code || k, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }); await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code: code || k, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }); await sleep(140); };
  const openMenu = async () => { await ev("document.getElementById('themeBtn').click()"); await sleep(180); };
  const choose = async pref => { await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"" + pref + "\"]').click()"); await sleep(420); };
  const waitState = async (want, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if ((await ev('state')) === want) return true; } catch (e) {} await sleep(100); } return false; };
  const env = async () => ev("(() => { const r=document.documentElement, b=getComputedStyle(document.body), h1=document.querySelector('.welcome h1'), hd=document.getElementById('heroOrbBtn'), meta=document.querySelector('meta[name=\"theme-color\"]'); return {theme:r.dataset.theme, pref:r.dataset.themePref, orb:r.dataset.orb, local:(() => { try { return localStorage.getItem('zivo-theme'); } catch(e) { return null; } })(), bg:b.backgroundColor, color:b.color, h1:h1?getComputedStyle(h1).color:null, heroDisplay:hd?getComputedStyle(hd).display:null, label:document.getElementById('themeBtn').getAttribute('aria-label'), expanded:document.getElementById('themeBtn').getAttribute('aria-expanded'), menuHidden:document.getElementById('themeMenu').hidden, checked:(document.querySelector('.theme-option[aria-checked=\"true\"]')||{}).dataset ? document.querySelector('.theme-option[aria-checked=\"true\"]').dataset.themePref : null, meta:meta?meta.getAttribute('content'):null, state, voiceMode, voiceOpen:document.body.classList.contains('voice-open'), sw:document.documentElement.scrollWidth, vw:innerWidth}; })()");
  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
  await viewport(1440, 900, 1, false); await setSystem('light'); await load(); await storePref('auto'); await load();

  // 1. Auto + light system baseline.
  let a = await env();
  check('Auto + light system: light home, deep Tide Lens, Auto checked', a.theme === 'light' && a.pref === 'auto' && a.orb === 'tide' && a.bg === 'rgb(252, 252, 250)' && a.h1 === 'rgb(18, 18, 18)' && a.label === 'Appearance: Auto' && a.checked === 'auto' && a.menuHidden === true && a.meta === '#fcfcfa' && a.heroDisplay !== 'none', JSON.stringify(a));

  // 2. Menu ARIA, focus, arrow keys, Escape return focus.
  await openMenu();
  const m0 = await ev("(() => { const m=document.getElementById('themeMenu'), b=document.getElementById('themeBtn'), r=m.getBoundingClientRect(), br=b.getBoundingClientRect(); return {hidden:m.hidden, expanded:b.getAttribute('aria-expanded'), role:m.getAttribute('role'), options:m.querySelectorAll('[role=menuitemradio]').length, checked:(m.querySelector('[aria-checked=\"true\"]')||{dataset:{}}).dataset.themePref, focused:document.activeElement && document.activeElement.dataset.themePref, rect:[Math.round(r.left),Math.round(r.right),Math.round(r.top),Math.round(r.bottom)], btn:[Math.round(br.left),Math.round(br.right)]}; })()");
  await key('ArrowDown'); const f1 = await ev("document.activeElement && document.activeElement.dataset.themePref");
  await key('ArrowDown'); const f2 = await ev("document.activeElement && document.activeElement.dataset.themePref");
  await key('Escape'); const esc = await ev("({hidden:document.getElementById('themeMenu').hidden, expanded:document.getElementById('themeBtn').getAttribute('aria-expanded'), focus:document.activeElement && document.activeElement.id})");
  check('appearance menu exposes menu roles, roving focus, arrows and Escape', !m0.hidden && m0.expanded === 'true' && m0.role === 'menu' && m0.options === 3 && m0.checked === 'auto' && m0.focused === 'auto' && m0.rect[0] >= 0 && m0.rect[1] <= 1440 && f1 === 'light' && f2 === 'dark' && esc.hidden && esc.expanded === 'false' && esc.focus === 'themeBtn', JSON.stringify({ m0, f1, f2, esc }));

  // 3. Auto + light system: tapping the orb opens a light voice room and never flips the theme.
  await ev("document.getElementById('heroOrbBtn').click()"); const listenA = await waitState('listening', 8000); await sleep(680);
  const av = await env();
  const av2 = await ev("(() => { const m=document.getElementById('voiceMicBtn'), e=document.getElementById('voiceEndBtn'), o=document.getElementById('waveBtn'); return {mic:getComputedStyle(m).backgroundColor, micColor:getComputedStyle(m).color, stop:getComputedStyle(e).backgroundImage.slice(0,55), orbW:Math.round(o.getBoundingClientRect().width), hint:document.getElementById('hint').textContent}; })()");
  await ev("document.getElementById('voiceEndBtn').click()"); const idleA = await waitState('idle', 5000); await sleep(680);
  const ab = await env();
  check('Auto light: tapping the orb opens light voice with the deep Tide Lens and never switches theme', listenA && av.theme === 'light' && av.pref === 'auto' && av.orb === 'tide' && av.bg === 'rgb(252, 252, 250)' && av.label === 'Appearance: Auto' && av.meta === '#fcfcfa' && av2.orbW >= 92 && av2.mic === 'rgb(255, 255, 255)' && av2.micColor === 'rgb(42, 45, 53)' && av2.hint.includes('Listening') && idleA && ab.theme === 'light' && ab.orb === 'tide' && ab.bg === 'rgb(252, 252, 250)' && ab.heroDisplay !== 'none' && ab.meta === '#fcfcfa' && !ab.voiceOpen, JSON.stringify({ av: {theme:av.theme, orb:av.orb, bg:av.bg, voice:av.voiceMode}, av2, ab: {theme:ab.theme, orb:ab.orb, bg:ab.bg} }));

  // 4. Auto follows live system appearance changes.
  await setSystem('dark'); const sysD = await env();
  await setSystem('light'); const sysL = await env();
  check('Auto follows live system dark/light changes without reload', sysD.theme === 'dark' && sysD.bg === 'rgb(5, 5, 8)' && sysD.orb === 'moon-tide' && sysD.h1 === 'rgb(244, 246, 251)' && sysD.pref === 'auto' && sysD.meta === '#050508' && sysL.theme === 'light' && sysL.bg === 'rgb(252, 252, 250)' && sysL.orb === 'tide' && sysL.pref === 'auto', JSON.stringify({ dark: { t: sysD.theme, bg: sysD.bg, orb: sysD.orb, h1: sysD.h1 }, light: { t: sysL.theme, bg: sysL.bg, orb: sysL.orb } }));

  // 5. Dark selection: immediate, persisted, Moon-tide everywhere, icon and meta coherent.
  await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()"); await sleep(700);
  const d1 = await env(); const iconD = await ev("({sun:getComputedStyle(document.querySelector('.theme-icon-sun')).display, moon:getComputedStyle(document.querySelector('.theme-icon-moon')).display})");
  await shot('dark-home-desktop.png'); await load(); const d2 = await env();
  check('Dark applies immediately, persists across reload and shows the Moon-tide orb', d1.theme === 'dark' && d1.pref === 'dark' && d1.local === 'dark' && d1.orb === 'moon-tide' && d1.label === 'Appearance: Dark' && d1.expanded === 'false' && d1.menuHidden && d1.bg === 'rgb(5, 5, 8)' && d1.h1 === 'rgb(244, 246, 251)' && d1.meta === '#050508' && iconD.sun === 'none' && iconD.moon === 'block' && d2.theme === 'dark' && d2.pref === 'dark' && d2.orb === 'moon-tide' && d2.local === 'dark', JSON.stringify({ d1, iconD, d2: { theme: d2.theme, pref: d2.pref, local: d2.local } }));

  // 5b. Dark mode never flips to white when the orb is tapped or the blue stop is used.
  await ev("document.getElementById('heroOrbBtn').click()"); const dListen = await waitState('listening', 8000); await sleep(680);
  const dv = await env();
  await ev("document.getElementById('voiceEndBtn').click()"); const dIdle = await waitState('idle', 5000); await sleep(680);
  const db = await env();
  check('Dark: tapping the orb stays dark Moon-tide; blue stop returns to dark home', dListen && dv.theme === 'dark' && dv.pref === 'dark' && dv.voiceMode && dv.voiceOpen && dv.orb === 'moon-tide' && dv.bg === 'rgb(5, 5, 8)' && dv.h1 === 'rgb(244, 246, 251)' && dv.meta === '#050508' && dv.label === 'Appearance: Dark' && dIdle && db.theme === 'dark' && db.pref === 'dark' && db.bg === 'rgb(5, 5, 8)' && db.orb === 'moon-tide' && db.h1 === 'rgb(244, 246, 251)' && db.heroDisplay !== 'none' && db.meta === '#050508' && !db.voiceOpen && db.label === 'Appearance: Dark', JSON.stringify({ dv: {theme:dv.theme, orb:dv.orb, bg:dv.bg, voice:dv.voiceMode}, db:{theme:db.theme, orb:db.orb, bg:db.bg, hero:db.heroDisplay} }));

  // 6. Dark upload chip surfaces.
  const upFile = '/tmp/Zivo_theme_upload_note.txt';
  fs.writeFileSync(upFile, 'Zivo dark theme upload test.\nThe theme code is OBSIDIAN-7.\n' + 'Dark surface chip content. '.repeat(4));
  const inp = await send('Runtime.evaluate', { expression: "document.querySelector('.composer input[type=file]')" });
  if (!inp.result || !inp.result.objectId) throw new Error('file input missing');
  await send('DOM.setFileInputFiles', { files: [upFile], objectId: inp.result.objectId });
  let upReady = false; const upT0 = Date.now(); while (Date.now() - upT0 < 8000) { upReady = await ev("window.ZivoUpload && window.ZivoUpload.hasReadyAttachments && window.ZivoUpload.hasReadyAttachments()"); if (upReady) break; await sleep(150); }
  await sleep(260);
  const up = await ev("(() => { const chip=document.querySelector('.zivo-upload-chip'), name=document.querySelector('.zivo-upload-chip-name'), meta=document.querySelector('.zivo-upload-chip-meta'); return {ready:!!(window.ZivoUpload&&window.ZivoUpload.hasReadyAttachments&&window.ZivoUpload.hasReadyAttachments()), bg:chip?getComputedStyle(chip).backgroundColor:null, name:name?getComputedStyle(name).color:null, meta:meta?getComputedStyle(meta).color:null, sw:document.documentElement.scrollWidth, vw:innerWidth}; })()");
  await shot('dark-upload-desktop.png');
  check('dark attachment tray uses dark chip, light filename and readable meta', upReady && up.bg === 'rgb(21, 24, 33)' && up.name === 'rgb(241, 244, 250)' && up.meta === 'rgb(147, 166, 201)' && up.sw <= up.vw + 1, JSON.stringify(up));
  await ev("document.querySelector('.zivo-upload-chip-remove').click()"); await sleep(220);

  // 7. Dark transcript, quiz, diagram, feedback and active send.
  await ev("(() => { const dg=" + JSON.stringify(goodSvg) + ", q=" + JSON.stringify(quiz) + ", r=" + JSON.stringify(reply) + "; hideWelcome(); addUser('Explain stacks and queues.'); const a=addAssistant(r, null, 'max', q, dg, null); a.complete(); setState('idle'); jumpDown(); })()");
  await sleep(650);
  const chat0 = await ev("(() => { const q=document.querySelector('.quiz'), qt=document.querySelector('.quiz-question'), opt=document.querySelector('.quiz-option'), text=document.querySelector('.ai-text'), bubble=document.querySelector('.msg.user .bubble'), card=document.querySelector('.diagram-card'); return {quizBg:getComputedStyle(q).backgroundColor, quizColor:getComputedStyle(q).color, qtColor:getComputedStyle(qt).color, optBg:getComputedStyle(opt).backgroundColor, optColor:getComputedStyle(opt).color, aiColor:getComputedStyle(text).color, bubbleBg:getComputedStyle(bubble).backgroundColor, bubbleColor:getComputedStyle(bubble).color, cardBg:getComputedStyle(card).backgroundColor, svg:!!card.querySelector('svg'), bodyBg:getComputedStyle(document.body).backgroundColor}; })()");
  await shot('dark-chat-desktop.png');
  await ev("(() => { document.querySelectorAll('.quiz-option')[1].click(); const inp=document.getElementById('input'); inp.value='Follow up question'; inp.dispatchEvent(new Event('input',{bubbles:true})); })()"); await sleep(340);
  const chat1 = await ev("(() => { const cor=document.querySelector('.quiz-option.correct'), inc=document.querySelector('.quiz-option.incorrect'), fb=document.querySelector('.quiz-feedback'), send=document.getElementById('sendBtn'), cs=getComputedStyle(send); return {correctBg:cor?getComputedStyle(cor).backgroundColor:null, incorrectBg:inc?getComputedStyle(inc).backgroundColor:null, fbBg:fb?getComputedStyle(fb).backgroundColor:null, fbColor:fb?getComputedStyle(fb).color:null, fbText:fb?fb.textContent.slice(0,55):null, sendDisabled:send.disabled, sendImg:cs.backgroundImage, sendBgColor:cs.backgroundColor, sendShadow:cs.boxShadow, sendColor:cs.color}; })()");
  await shot('dark-chat-feedback-desktop.png');
  check('dark transcript, quiz, diagram card and user bubble use the obsidian palette', chat0.quizBg === 'rgb(15, 17, 23)' && chat0.quizColor === 'rgb(233, 237, 246)' && chat0.qtColor === 'rgb(238, 241, 248)' && chat0.optBg === 'rgb(21, 24, 33)' && chat0.optColor === 'rgb(232, 236, 245)' && chat0.aiColor === 'rgb(238, 241, 248)' && chat0.bubbleBg === 'rgb(26, 63, 125)' && chat0.bubbleColor === 'rgb(238, 244, 255)' && chat0.cardBg === 'rgb(15, 17, 23)' && chat0.svg && chat0.bodyBg === 'rgb(5, 5, 8)', JSON.stringify(chat0));
  check('dark quiz feedback and active send keep clear contrast on flat solid fills', !!chat1.correctBg && chat1.correctBg.indexOf('rgba(52, 122, 77') === 0 && !!chat1.incorrectBg && chat1.incorrectBg.indexOf('rgba(154, 63, 49') === 0 && chat1.fbBg === 'rgb(23, 35, 59)' && chat1.fbColor === 'rgb(214, 224, 242)' && chat1.fbText.includes('Not quite') && chat1.sendDisabled === false && chat1.sendImg === 'none' && chat1.sendShadow === 'none' && chat1.sendBgColor === 'rgb(238, 241, 248)' && chat1.sendColor === 'rgb(10, 13, 19)', JSON.stringify(chat1));

  // 8. Choose Light, move to phone, start light voice with the deep Tide Lens.
  await choose('light'); await viewport(390, 844, 2, true); await load();
  const lh = await env();
  await ev("document.getElementById('heroOrbBtn').click()"); const listenL = await waitState('listening', 8000); await sleep(700);
  const lv = await env(); const lv2 = await ev("(() => { const m=document.getElementById('voiceMicBtn'), e=document.getElementById('voiceEndBtn'), s=document.querySelector('.composer'), orb=document.getElementById('waveBtn'); const vs=getComputedStyle(e), cs=getComputedStyle(s), ms=getComputedStyle(m); return {mic:ms.backgroundColor, micColor:ms.color, border:ms.borderColor, micShadow:ms.boxShadow, stopImg:vs.backgroundImage, stopBg:vs.backgroundColor, stopShadow:vs.boxShadow, orbW:Math.round(orb.getBoundingClientRect().width), compImg:cs.backgroundImage, compBg:cs.backgroundColor, compShadow:cs.boxShadow, hintColor:getComputedStyle(document.getElementById('hint')).color, placeholder:document.getElementById('input').placeholder, def:!!(document.getElementById('waveOrb')._orbGL)}; })()");
  await shot('light-voice-phone.png');
  check('Light theme persists and light voice workspace uses flat paper surfaces with a solid blue stop', lh.theme === 'light' && lh.pref === 'light' && lh.local === 'light' && lh.orb === 'tide' && lh.checked === 'light' && lh.meta === '#fcfcfa' && listenL && lv.theme === 'light' && lv.pref === 'light' && lv.orb === 'tide' && lv.voiceMode && lv.voiceOpen && lv.bg === 'rgb(252, 252, 250)' && lv.h1 === 'rgb(18, 18, 18)' && lv2.mic === 'rgb(255, 255, 255)' && lv2.micColor === 'rgb(42, 45, 53)' && lv2.micShadow === 'none' && lv2.stopImg === 'none' && lv2.stopBg === 'rgb(44, 101, 233)' && lv2.stopShadow === 'none' && lv2.compImg === 'none' && lv2.compBg === 'rgb(255, 255, 255)' && lv2.compShadow === 'none' && lv2.orbW >= 80 && lv2.placeholder === 'Type' && lv2.hintColor === 'rgb(111, 117, 132)' && lv2.def, JSON.stringify({ lh, lv, lv2 }));

  // 9. Live switching inside voice: Dark -> Moon-tide dark; back to Light -> deep orb light; voice stays listening.
  await choose('dark'); const lvDark = await env(); await shot('dark-voice-phone.png');
  const lvDark2 = await ev("(() => ({mic:getComputedStyle(document.getElementById('voiceMicBtn')).backgroundColor, hint:document.getElementById('hint').textContent, orbW:Math.round(document.getElementById('waveBtn').getBoundingClientRect().width)}))()");
  await choose('light'); const lvLight2 = await env();
  check('theme switch inside voice stays in listening and swaps dark Moon-tide to light Tide Lens live', lvDark.state === 'listening' && lvDark.voiceMode && lvDark.theme === 'dark' && lvDark.pref === 'dark' && lvDark.orb === 'moon-tide' && lvDark.bg === 'rgb(5, 5, 8)' && lvDark.h1 === 'rgb(244, 246, 251)' && lvDark2.mic === 'rgb(27, 28, 34)' && lvDark2.hint.includes('Listening') && lvDark2.orbW >= 80 && lvLight2.state === 'listening' && lvLight2.theme === 'light' && lvLight2.orb === 'tide' && lvLight2.bg === 'rgb(252, 252, 250)' && lvLight2.h1 === 'rgb(18, 18, 18)', JSON.stringify({ d: { state: lvDark.state, theme: lvDark.theme, pref: lvDark.pref, orb: lvDark.orb, bg: lvDark.bg }, l: { state: lvLight2.state, theme: lvLight2.theme, orb: lvLight2.orb, bg: lvLight2.bg } }));

  // 10. Stop returns to light phone home; reload keeps Light.
  await ev("document.getElementById('voiceEndBtn').click()"); const idleL = await waitState('idle', 5000); await sleep(680);
  const lb = await env(); await shot('light-home-phone.png'); await load(); const lr = await env();
  check('blue stop exits voice to light phone home and Light survives reload', idleL && lb.theme === 'light' && lb.orb === 'tide' && !lb.voiceOpen && lb.heroDisplay !== 'none' && lb.bg === 'rgb(252, 252, 250)' && lr.theme === 'light' && lr.pref === 'light' && lr.local === 'light' && lr.meta === '#fcfcfa', JSON.stringify({ lb: { theme: lb.theme, hero: lb.heroDisplay, voice: lb.voiceOpen }, lr: { theme: lr.theme, pref: lr.pref, local: lr.local } }));

  // 11. Auto choice clears saved preference; resolves from system (light -> dark -> light).
  await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"auto\"]').click()"); await sleep(660);
  const au = await env();
  await setSystem('dark'); const aud = await env(); await setSystem('light'); const aul = await env();
  check('choosing Auto clears storage and follows the live system again', au.pref === 'auto' && au.local === null && au.checked === 'auto' && au.theme === 'light' && aud.theme === 'dark' && aud.orb === 'moon-tide' && aul.theme === 'light' && aul.orb === 'tide', JSON.stringify({ au: { pref: au.pref, local: au.local, theme: au.theme }, dark: aud.theme, light: aul.theme }));

  // 12. 280px fold: both menus fit inside the viewport with no scroll.
  await viewport(280, 653, 2, true); await setPref('auto'); await openMenu(); await shot('light-menu-280.png');
  const m280 = await ev("(() => { const m=document.getElementById('themeMenu').getBoundingClientRect(), opts=Array.from(document.querySelectorAll('.theme-option')).map(o=>{const r=o.getBoundingClientRect(); return [Math.round(r.left),Math.round(r.right),Math.round(r.bottom)];}); return {vw:innerWidth, sw:document.documentElement.scrollWidth, left:Math.round(m.left), right:Math.round(m.right), top:Math.round(m.top), bottom:Math.round(m.bottom), opts}; })()");
  await key('Escape'); await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()"); await sleep(700); await openMenu(); await shot('dark-menu-280.png');
  const m280d = await ev("(() => { const m=document.getElementById('themeMenu').getBoundingClientRect(); return {theme:document.documentElement.dataset.theme, vw:innerWidth, sw:document.documentElement.scrollWidth, left:Math.round(m.left), right:Math.round(m.right), bottom:Math.round(m.bottom)}; })()");
  await key('Escape');
  check('280px fold: appearance menu fits inside the viewport in light and dark with no overflow', m280.sw <= 281 && m280.left >= 6 && m280.right <= 274 && m280.top >= 40 && m280.bottom <= 653 && m280.opts.every(o => o[0] >= 6 && o[1] <= 274 && o[2] <= 653) && m280d.theme === 'dark' && m280d.sw <= 281 && m280d.left >= 6 && m280d.right <= 274 && m280d.bottom <= 653, JSON.stringify({ light: m280, dark: m280d }));

  // 13. Clean console and storage restoration.
  await setSystem('light'); await storePref('auto');
  check('no uncaught page exceptions or console errors across theme QA', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nTHEMES SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('THEMES QA FATAL', e); process.exit(2); });
