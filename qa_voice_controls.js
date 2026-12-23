#!/usr/bin/env node
/* Voice-mode controls QA: Escape cancel, blue-X cancel, abort thinking, mobile layout and welcome restore. */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
async function main() {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pending = new Map(); const exceptions = []; const consoleErrors = [];
  ws.onmessage = ev => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; } if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') exceptions.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 300)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('evaluate: ' + JSON.stringify(r.exceptionDetails).slice(0, 300)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false }); fs.writeFileSync('/tmp/' + name, Buffer.from(r.data, 'base64')); };
  const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(150); try { const s = await ev('({ready:document.readyState, st:typeof state})'); if (s.ready === 'complete' && s.st === 'string') break; } catch (e) {} } await sleep(800); };
  const waitState = async (want, ms) => { const t0 = Date.now(); let s = ''; while (Date.now() - t0 < ms) { try { s = await ev('state'); } catch (e) {} if (s === want) return { ok: true, s, ms: Date.now() - t0 }; await sleep(100); } return { ok: false, s, ms: Date.now() - t0 }; };
  const stateExpr = "(() => { const b=document.getElementById('waveBtn'), r=b.getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {state, voiceMode, bodyClass:document.body.className, bg:getComputedStyle(document.body).backgroundColor, welcomeHidden:document.getElementById('welcome').hidden, heroDisplay:getComputedStyle(document.querySelector('.welcome .hero-orb-wrap')).display, waveInComposer:document.querySelector('.composer').contains(b), waveW:Math.round(r.width), waveCx:Math.round(r.left+r.width/2), waveBottom:Math.round(r.bottom), compTop:Math.round(c.top), compCx:Math.round(c.left+c.width/2), placeholder:document.getElementById('input').placeholder, sendDisplay:getComputedStyle(document.getElementById('sendBtn')).display, micDisplay:getComputedStyle(document.getElementById('voiceMicBtn')).display, endDisplay:getComputedStyle(document.getElementById('voiceEndBtn')).display, micDisabled:document.getElementById('voiceMicBtn').disabled, endDisabled:document.getElementById('voiceEndBtn').disabled, msgs:document.querySelectorAll('.msg').length, errors:document.querySelectorAll('.error').length, docW:document.documentElement.scrollWidth, vw:innerWidth, docH:document.documentElement.scrollHeight, vh:innerHeight, mediaActive:!!(media && media.getAudioTracks && media.getAudioTracks().length), recState:rec ? rec.state : null, inflight, voiceOpen:document.body.classList.contains('voice-open')}; })()";
  await send('Page.enable'); await send('Runtime.enable');
  // Dark voice controls suite: pin explicit Dark so home, voice and exit stay obsidian.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.setItem('zivo-theme','dark')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await viewport(1440, 900, 1, false);
  // 1) Escape cancels recording and restores the dark welcome intact.
  await load(); await ev("document.getElementById('waveBtn').click()"); let w = await waitState('listening', 10000); await sleep(700);
  const listenHome = await ev(stateExpr);
  check('dark voice mode opens from welcome into the live bubble workspace (welcome yields, hero hidden, floating orb, pill controls)', w.ok && listenHome.voiceMode && listenHome.voiceOpen && listenHome.welcomeHidden === true && listenHome.heroDisplay === 'none' && listenHome.waveW >= 92 && listenHome.micDisplay !== 'none' && listenHome.endDisplay !== 'none' && listenHome.docH <= listenHome.vh + 1, JSON.stringify({state:listenHome.state, orb:listenHome.waveW, docH:listenHome.docH, vh:listenHome.vh}));
  await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))"); let idle = await waitState('idle', 4000); await sleep(650);
  const esc = await ev(stateExpr);
  check('Escape cancels listening and restores the dark welcome', idle.ok && !esc.voiceMode && !esc.voiceOpen && esc.bg === 'rgb(5, 5, 8)' && !esc.welcomeHidden && esc.heroDisplay !== 'none' && esc.waveInComposer && esc.waveW >= 44 && esc.placeholder === 'Ask anything…' && esc.sendDisplay !== 'none' && esc.micDisplay === 'none' && esc.endDisplay === 'none' && esc.msgs === 0 && esc.errors === 0 && !esc.mediaActive, JSON.stringify(esc));
  // 2) Blue X cancels listening and restores the dark welcome.
  await load(); await ev("document.getElementById('waveBtn').click()"); w = await waitState('listening', 10000); await sleep(700);
  await ev("document.getElementById('voiceEndBtn').click()"); idle = await waitState('idle', 4000); await sleep(650);
  const xcancel = await ev(stateExpr);
  check('blue stop cancels listening and restores the dark welcome', w.ok && idle.ok && !xcancel.voiceMode && !xcancel.voiceOpen && xcancel.bg === 'rgb(5, 5, 8)' && !xcancel.welcomeHidden && xcancel.heroDisplay !== 'none' && xcancel.waveInComposer && xcancel.placeholder === 'Ask anything…' && xcancel.sendDisplay !== 'none' && xcancel.micDisplay === 'none' && xcancel.endDisplay === 'none' && xcancel.msgs === 0 && xcancel.errors === 0 && !xcancel.mediaActive, JSON.stringify(xcancel));
  await shot('qa_voice_cancel.png');
  // 3) Blue stop during thinking aborts the request and removes the thinking row; the spoken
  // transcript stays as the user bubble (same as a typed message), with no AI reply or error.
  await load(); await ev("document.getElementById('waveBtn').click()"); w = await waitState('listening', 10000); await sleep(2500);
  await ev("document.getElementById('waveBtn').click()");
  let turnReady = false; for (let k = 0; k < 80; k++) { await sleep(100); try { if (await ev("state === 'thinking' && !!document.querySelector('.msg.user .bubble')")) { turnReady = true; break; } } catch (e) {} }
  const beforeAbort = await ev(stateExpr);
  check('thinking is dark and cancelable', turnReady && beforeAbort.state === 'thinking' && beforeAbort.voiceMode && beforeAbort.voiceOpen && beforeAbort.micDisabled === true && beforeAbort.endDisabled === false, JSON.stringify({state:beforeAbort.state, turnReady, micDisabled:beforeAbort.micDisabled, endDisabled:beforeAbort.endDisabled}));
  await ev("document.getElementById('voiceEndBtn').click()"); idle = await waitState('idle', 5000); await sleep(900);
  const aborted = await ev(stateExpr);
  const abortExtra = await ev("({working:document.querySelectorAll('.msg.ai.is-working').length, bubble:(document.querySelector('.msg.user .bubble')||{}).textContent||'', ai:document.querySelectorAll('.msg.ai .ai-text').length})");
  check('blue stop during thinking aborts quietly, clears the working row and keeps the spoken user bubble', idle.ok && !aborted.voiceMode && !aborted.voiceOpen && aborted.welcomeHidden === true && aborted.msgs === 1 && abortExtra.working === 0 && abortExtra.ai === 0 && abortExtra.bubble.length > 6 && aborted.errors === 0 && aborted.placeholder === 'Ask anything…' && aborted.inflight === false, JSON.stringify({state:aborted.state, msgs:aborted.msgs, bubble:abortExtra.bubble.slice(0,60), working:abortExtra.working, errors:aborted.errors}));
  // 4) Mobile 390x844 @3x dark voice layout fits, then X cancels cleanly.
  await viewport(390, 844, 3, true); await load();
  const homeM = await ev(stateExpr);
  check('mobile dark home layout has no overflow', homeM.bg === 'rgb(5, 5, 8)' && homeM.docW <= 391 && homeM.vw === 390 && homeM.docH <= homeM.vh + 1, JSON.stringify({docW:homeM.docW, vw:homeM.vw, docH:homeM.docH, vh:homeM.vh}));
  await ev("document.getElementById('waveBtn').click()"); w = await waitState('listening', 10000); await sleep(800);
  const mobile = await ev(stateExpr);
  check('mobile dark voice mode: orb floats above pill, no horizontal overflow', w.ok && mobile.voiceMode && mobile.voiceOpen && mobile.docW <= 391 && mobile.waveW >= 80 && mobile.waveW <= 92 && Math.abs(mobile.waveCx - mobile.compCx) <= 4 && mobile.waveBottom <= mobile.compTop - 8 && mobile.micDisplay !== 'none' && mobile.endDisplay !== 'none' && mobile.sendDisplay === 'none' && mobile.placeholder === 'Type', JSON.stringify({docW:mobile.docW, orbW:mobile.waveW, orbCx:mobile.waveCx, compCx:mobile.compCx, orbBottom:mobile.waveBottom, compTop:mobile.compTop, bg:mobile.bg}));
  await shot('qa_voice_mobile.png');
  await ev("document.getElementById('voiceEndBtn').click()"); idle = await waitState('idle', 4000); await sleep(600);
  const mobileExit = await ev(stateExpr);
  check('mobile blue stop restores dark welcome with no overflow', idle.ok && !mobileExit.voiceMode && !mobileExit.voiceOpen && !mobileExit.welcomeHidden && mobileExit.bg === 'rgb(5, 5, 8)' && mobileExit.docW <= 391 && mobileExit.waveInComposer && mobileExit.heroDisplay !== 'none', JSON.stringify({docW:mobileExit.docW, heroDisplay:mobileExit.heroDisplay}));
  check('no uncaught page exceptions', exceptions.length === 0, exceptions.join(' | ').slice(0, 400));
  check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  ws.close(); process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA FATAL', e); process.exit(2); });