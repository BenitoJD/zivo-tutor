#!/usr/bin/env node
/* Smooth transition QA: View Transition lifecycle for appearance switches and voice-room enter/exit.
 * Verifies the shared-element choreography wiring, theme/voice transition kinds, persisted results,
 * live switching while listening, rapid Auto system changes, reduced-motion bypass and zero errors.
 * Requires Zivo on :8787 and Chrome CDP :9222 with fake media flags.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_transitions_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name, Buffer.from(r.data, 'base64')); };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(850); };
  const waitFor = async (expr, ms = 4000, step = 12) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(step); } return false; };
  const waitDone = async () => { await waitFor("!document.documentElement.classList.contains('vt-active')", 3000, 20); await sleep(90); };
  const ensureLightHome = async () => { await load(); if (await ev("document.documentElement.dataset.theme") !== 'light') { await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"light\"]').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 1000, 8); await waitDone(); } };
  const installProbe = async () => ev("(() => { window.__vtCalls=[]; if (!window.__vtWrapped) { window.__vtWrapped=true; const orig=document.startViewTransition.bind(document); document.startViewTransition=function(cb,opts){ window.__vtCalls.push({cls:document.documentElement.className}); return orig(cb,opts); }; } })()");
  const clearCalls = async () => ev("window.__vtCalls=[]");
  const openMenu = async () => { await ev("document.getElementById('themeBtn').click()"); await sleep(160); };
  const menuChoose = async pref => { await openMenu(); await clearCalls(); await ev("document.querySelector('.theme-option[data-theme-pref=\"" + pref + "\"]').click()"); const active = await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); return active; };
  const snapshot = async () => ev("(() => { const r=document.documentElement, b=document.getElementById('waveBtn'), w=document.getElementById('waveOrb'); return {vt:r.classList.contains('vt-active'), cls:r.className, theme:r.dataset.theme, pref:r.dataset.themePref, orb:r.dataset.orb, state, voiceMode, voiceOpen:document.body.classList.contains('voice-open'), orbW:Math.round(b.getBoundingClientRect().width), orbInSlot:b.parentElement && b.parentElement.id==='voiceOrbSlot', orbInComposer:!!b.closest('.composer'), menuHidden:document.getElementById('themeMenu').hidden, expanded:document.getElementById('themeBtn').getAttribute('aria-expanded'), active:(document.activeElement||{}).id||'', calls:window.__vtCalls||[], btnAnim:getComputedStyle(b).animationName, orbAnim:w?getComputedStyle(w).animationName:null, bg:getComputedStyle(document.body).backgroundColor, orbAttr:r.dataset.orb}; })()");
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await load();

  // 1. Wiring: shared names, API, keyframes, menu named.
  const wired = await ev("(() => { const g=s=>getComputedStyle(document.querySelector(s)).viewTransitionName; const css=document.querySelector('style').textContent; return {api:typeof document.startViewTransition==='function', orb:g('#waveBtn'), hero:g('#heroOrbBtn'), composer:g('.composer'), title:g('.welcome h1'), menu:g('#themeMenu'), keyframes:['vtHeroOut','vtHeroIn','vtComposerOut','vtComposerIn','vtMenuOut'].every(k=>css.includes('@keyframes '+k)), rootHide:css.includes('vt-kind-voice::view-transition-old(root)'), seq:css.includes('html.vt-kind-voice::view-transition-new(zivo-composer)')}; })()");
  check('View Transitions wired: orb, hero, composer, title and menu share one choreography', wired.api && wired.orb === 'zivo-orb' && wired.hero === 'zivo-hero' && wired.composer === 'zivo-composer' && wired.title === 'zivo-title' && wired.menu === 'zivo-menu' && wired.keyframes && wired.rootHide && wired.seq, JSON.stringify(wired));

  // 2. Theme switch via menu runs kind theme and completes with persisted dark state, closed menu and focus returned.
  await installProbe(); const activeTheme = await menuChoose('dark');
  if (activeTheme) await shot('theme-switch-mid.png');
  await waitDone();
  const darkDone = await snapshot();
  check('theme switch runs a theme-kind transition and lands dark with persisted state', activeTheme && darkDone.theme === 'dark' && darkDone.pref === 'dark' && darkDone.orb === 'moon-tide' && darkDone.bg === 'rgb(5, 5, 8)' && darkDone.menuHidden && darkDone.expanded === 'false' && darkDone.active === 'themeBtn' && darkDone.calls.length === 1 && darkDone.calls[0].cls.includes('vt-kind-theme') && !darkDone.vt && !darkDone.cls.includes('vt-kind-'), JSON.stringify({ activeTheme, theme: darkDone.theme, pref: darkDone.pref, orb: darkDone.orb, calls: darkDone.calls, cls: darkDone.cls }));

  // 3. Light return + voice entry runs a voice-kind transition: orb morphs from composer to slot, light stays light.
  await openMenu(); await clearCalls(); await ev("document.querySelector('.theme-option[data-theme-pref=\"light\"]').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); await waitDone();
  await clearCalls();
  await ev("document.getElementById('heroOrbBtn').click()");
  const activeEnter = await waitFor("document.documentElement.classList.contains('vt-active') && document.documentElement.classList.contains('vt-kind-voice')", 5000, 8);
  const midEnter = await snapshot(); if (activeEnter) await shot('voice-enter-mid.png');
  await waitDone(); await waitFor("state==='listening'", 2000, 20);
  const enterDone = await snapshot();
  check('voice entry runs a voice-kind transition and glides the orb into the floating slot', activeEnter && midEnter.theme === 'light' && midEnter.calls.length === 1 && midEnter.calls[0].cls.includes('vt-kind-voice') && enterDone.state === 'listening' && enterDone.voiceMode && enterDone.voiceOpen && enterDone.theme === 'light' && enterDone.orb === 'tide' && enterDone.orbW === 96 && enterDone.orbInSlot && !enterDone.vt && !enterDone.cls.includes('vt-kind-') && enterDone.btnAnim === 'none', JSON.stringify({ activeEnter, mid: { theme: midEnter.theme, calls: midEnter.calls }, enter: { state: enterDone.state, orbW: enterDone.orbW, orbInSlot: enterDone.orbInSlot, theme: enterDone.theme, btnAnim: enterDone.btnAnim } }));

  // 4. Voice exit runs a voice-kind transition and returns the orb to the composer with idle theme intact.
  await clearCalls(); await ev("document.getElementById('voiceEndBtn').click()");
  const activeExit = await waitFor("document.documentElement.classList.contains('vt-active') && document.documentElement.classList.contains('vt-kind-voice')", 1200, 8);
  const midExit = await snapshot(); if (activeExit) await shot('voice-exit-mid.png');
  await waitDone(); await waitFor("state==='idle'", 2000, 20);
  const exitDone = await snapshot();
  check('voice exit runs a voice-kind transition and returns the orb to the composer in the same theme', activeExit && midExit.calls.length === 1 && midExit.calls[0].cls.includes('vt-kind-voice') && exitDone.state === 'idle' && !exitDone.voiceMode && !exitDone.voiceOpen && exitDone.orbW === 52 && exitDone.orbInComposer && exitDone.theme === 'light' && exitDone.orb === 'tide' && exitDone.calls.length === 1 && exitDone.calls[0].cls.includes('vt-kind-voice') && !exitDone.vt && !exitDone.cls.includes('vt-kind-'), JSON.stringify({ activeExit, midCalls: midExit.calls, state: exitDone.state, orbW: exitDone.orbW, orbInComposer: exitDone.orbInComposer, theme: exitDone.theme, calls: exitDone.calls }));

  // 5. Theme switch while listening: kind theme, voice stays open, orb material swaps live.
  await ev("document.getElementById('waveBtn').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 4000, 8); await waitDone(); await waitFor("state==='listening'", 1500, 20);
  await openMenu(); await clearCalls(); await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()");
  const activeInVoice = await waitFor("document.documentElement.classList.contains('vt-active') && document.documentElement.classList.contains('vt-kind-theme')", 1200, 8);
  const midVoiceTheme = await snapshot(); if (activeInVoice) await shot('in-voice-theme-mid.png');
  await waitDone();
  const inVoiceDark = await snapshot();
  await openMenu(); await ev("document.querySelector('.theme-option[data-theme-pref=\"light\"]').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); await waitDone();
  const inVoiceLight = await snapshot();
  check('theme switch inside voice stays listening and swaps Moon-tide to Tide Lens live', activeInVoice && midVoiceTheme.state === 'listening' && inVoiceDark.state === 'listening' && inVoiceDark.voiceMode && inVoiceDark.voiceOpen && inVoiceDark.theme === 'dark' && inVoiceDark.orb === 'moon-tide' && inVoiceDark.orbW === 96 && inVoiceDark.orbInSlot && inVoiceLight.state === 'listening' && inVoiceLight.voiceMode && inVoiceLight.theme === 'light' && inVoiceLight.orb === 'tide' && !inVoiceLight.vt && !inVoiceLight.cls.includes('vt-kind-'), JSON.stringify({ mid: { theme: midVoiceTheme.theme, state: midVoiceTheme.state }, dark: { state: inVoiceDark.state, orb: inVoiceDark.orb, theme: inVoiceDark.theme }, light: { state: inVoiceLight.state, orb: inVoiceLight.orb, theme: inVoiceLight.theme } }));
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); await waitDone(); await waitFor("state==='idle'", 2000, 20);

  // 6. Rapid Auto system changes settle cleanly with no stuck overlay.
  await openMenu(); await clearCalls(); await ev("document.querySelector('.theme-option[data-theme-pref=\"auto\"]').click()"); await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); await waitDone();
  await clearCalls(); await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] }); await sleep(90);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await waitFor("document.documentElement.classList.contains('vt-active')", 1200, 8); await sleep(140); await waitDone(); await sleep(250);
  const rapid = await snapshot();
  check('rapid Auto system changes settle to the final light theme with no stale transition overlay', rapid.pref === 'auto' && rapid.theme === 'light' && rapid.orb === 'tide' && !rapid.vt && !rapid.cls.includes('vt-kind-') && rapid.calls.length >= 1, JSON.stringify({ pref: rapid.pref, theme: rapid.theme, orb: rapid.orb, calls: rapid.calls.length, cls: rapid.cls }));

  // 7. Reduced motion bypasses every View Transition and applies changes immediately.
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }, { name: 'prefers-color-scheme', value: 'light' }] });
  await load(); await installProbe();
  await openMenu(); await clearCalls(); await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()"); await sleep(250);
  const rmTheme = await snapshot();
  await ev("document.getElementById('heroOrbBtn').click()"); const rmListen = await waitFor("state==='listening'", 6000, 20); await sleep(260);
  const rmVoice = await snapshot();
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state==='idle'", 3000, 20); await sleep(220);
  const rmExit = await snapshot();
  check('reduced motion skips View Transitions for theme and voice while applying state immediately', rmTheme.theme === 'dark' && rmTheme.pref === 'dark' && rmTheme.calls.length === 0 && !rmTheme.vt && !rmTheme.cls.includes('vt-') && rmListen && rmVoice.state === 'listening' && rmVoice.voiceMode && rmVoice.voiceOpen && rmVoice.theme === 'dark' && rmVoice.calls.length === 0 && !rmVoice.vt && rmExit.state === 'idle' && !rmExit.voiceMode && rmExit.theme === 'dark' && rmExit.calls.length === 0 && !rmExit.vt, JSON.stringify({ rmTheme: { theme: rmTheme.theme, calls: rmTheme.calls.length, cls: rmTheme.cls }, rmVoice: { state: rmVoice.state, calls: rmVoice.calls.length, cls: rmVoice.cls }, rmExit: { state: rmExit.state, calls: rmExit.calls.length } }));

  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await ev("try{localStorage.removeItem('zivo-theme')}catch(e){}");
  check('no uncaught page exceptions or console errors across transition QA', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nTRANSITIONS SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; frames=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('TRANSITIONS QA FATAL', e); process.exit(2); });
