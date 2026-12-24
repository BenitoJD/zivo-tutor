#!/usr/bin/env node
/* Live working-trace QA: while a tutor turn cooks, the thinking row shows a non-interactive,
 * auto-scrolling stream of real reasoning text with phase + timer, then gives way to the answer.
 * Uses a deterministic mocked /api/chat + /api/progress transport so no LLM call is needed.
 * Requires Zivo on :8787 and Chrome CDP :9222.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_trace_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const CHUNKS = [
  'The learner wants a clear explanation of why the sky is blue, then one quick check to test the idea.',
  'Plan: start with sunlight containing all visible colours, then explain that air molecules scatter shorter wavelengths much more strongly.',
  'Rayleigh scattering goes roughly as one over wavelength to the fourth power, so blue and violet scatter far more than red or orange.',
  'Violet scatters even more than blue, but sunlight carries less violet and human eyes are less sensitive to it, so the sky reads blue.',
  'Away from the sun the scattered blue arrives from every direction, which is why the whole dome glows blue rather than just a spot near the sun.',
  'At sunset light travels through more atmosphere, so most blue is scattered out along the way and the remaining direct light looks orange or red.',
  'Keep the spoken explanation complete on its own, with short paragraphs and plain English. Do not mention any picture or diagram.',
  'Quick check: four options, three misconception-based distractors, answer index 2, concise explanation naming the tempting wrong idea.',
  'Draft check: sunlight looks white, air scatters blue more than red, violet is scattered too but less visible, sunset light passes through more air.',
  'Check consistency: no separate question in spoken text, no markdown headings, no long dashes. End with a short lead-in.',
  'One more review of the misconception: the sky is not blue because it reflects the ocean, and it is not blue because air absorbs red.',
  'Make sure the explanation names Rayleigh scattering as the short-wavelength scattering by air molecules.',
  'The reflection distractor should sound plausible to a learner, but the explanation must clearly say it is wrong.',
  'Final pass on wording: simple, direct, warm, patient. Four sentences for the explanation, then the quiz block.',
  'Ensure the quiz answer is unambiguous and the distractors are clearly incorrect once the explanation is understood.',
  'Done thinking; now compose the answer cleanly and append the quiz JSON only at the end as required.',
];
(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(750); };
  const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(50); } return false; };
  const setTheme = async theme => { await ev("localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")"); await load(); };
  const installMock = async () => ev("(() => { window.__origFetch=window.fetch; window.__traceMock={polls:0, chunks:" + JSON.stringify(CHUNKS) + "}; window.__resolveChat=null; window.__chatReq=null; window.fetch=function(url, opts){ const u=String(url); if(u.indexOf('/api/progress')===0){ const m=window.__traceMock; m.polls++; const p=m.polls; let phase='starting', thinking='', answer=0; if(p>=3){ phase='thinking'; const n=Math.min(m.chunks.length, p-2); thinking=m.chunks.slice(0,n).join(' '); if(p>=16){ phase='writing'; answer=680; } } return Promise.resolve(new Response(JSON.stringify({ok:true,id:'mock-trace',phase,thinking:thinking.slice(-9000),thinking_chars:thinking.length,answer_chars:answer,events:p,elapsed:p*0.15,done:false,effort:'max',reasoning_why:'math, analysis or multi-step reasoning',reasoning_mode:'auto'}),{status:200,headers:{'Content-Type':'application/json'}})); } if(u==='/api/chat'){ window.__chatReq=JSON.parse(opts.body||'{}'); return new Promise(resolve => { window.__resolveChat=()=>resolve(new Response(JSON.stringify({ok:true,reply:'Sunlight contains all colours. Air molecules scatter short-wavelength blue light far more strongly than red light, so blue light reaches your eyes from every direction of the sky. At sunset, light travels through more air, so more blue is scattered away and the direct light looks orange or red. Let us check that.',quiz:null,diagram:null,diagram_job:null,audio_b64:null,reasoning_effort:'max'}),{status:200,headers:{'Content-Type':'application/json'}})); }); } return window.__origFetch.apply(this, arguments); }; })()");
  const submit = async text => { await ev("(() => { const i=document.getElementById('input'); i.value=" + JSON.stringify(text) + "; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); })()"); return waitFor("!!document.querySelector('.msg.ai.is-working')", 2000); };
  const snap = async () => ev("(() => { const row=document.querySelector('.msg.ai.is-working'); if(!row) return {gone:true,state,aiRows:document.querySelectorAll('.msg.ai:not(.is-working)').length,error:(document.querySelector('.error')||{}).textContent||null}; const trace=row.querySelector('.work-trace'), stream=row.querySelector('.work-stream'), panel=row.querySelector('.work-panel'), cs=getComputedStyle(panel), ts=getComputedStyle(trace); const progressCalls=window.__traceMock?window.__traceMock.polls:0; return {state, theme:document.documentElement.dataset.theme, phase:row.dataset.phase, title:row.querySelector('.work-title')?.textContent, time:row.querySelector('.work-time')?.textContent, phaseText:row.querySelector('.work-phase')?.textContent, effort:row.querySelector('.work-effort')?.textContent, streamLen:stream.textContent.length, streamTail:stream.textContent.slice(-90), panelH:Math.round(panel.getBoundingClientRect().height), traceH:trace.clientHeight, scrollH:trace.scrollHeight, scrollTop:Math.round(trace.scrollTop), atBottom:trace.scrollTop+trace.clientHeight>=trace.scrollHeight-2, overflow:ts.overflowY, tracePointer:ts.pointerEvents, scrolledClass:trace.classList.contains('is-scrolled'), mask:ts.maskImage||ts.webkitMaskImage||'none', buttons:row.querySelectorAll('button,a,input,select,textarea').length, visibleButtons:Array.from(row.querySelectorAll('button,a,input,select,textarea')).filter(el=>!el.hidden && el.offsetParent!==null).length, pointer:cs.pointerEvents, userSelect:ts.userSelect, panelUserSelect:cs.userSelect, tabIndex:trace.tabIndex, role:trace.getAttribute('role'), ariaLabel:trace.getAttribute('aria-label')||'', ariaHidden:panel.getAttribute('aria-hidden'), latestExists:!!row.querySelector('.work-latest'), latestHidden:row.querySelector('.work-latest')?row.querySelector('.work-latest').hidden:null, unpinned:row.classList.contains('is-unpinned'), turnId:row.dataset.turnId, chatReq:window.__chatReq, progressCalls, panelBgImage:cs.backgroundImage, panelShadow:cs.boxShadow, panelBg:cs.backgroundColor, sw:document.documentElement.scrollWidth, vw:innerWidth}; })()");

  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await load(); await setTheme('dark'); await installMock();
  const started = await submit('Explain in a few clear sentences why the sky is blue, then give me a quick check.');
  await ev("document.querySelector('.msg.ai.is-working .work-head').click(); true");
  await sleep(30);
  const initial = await snap(); await shot('trace-initial-dark');
  check('submitting shows a calm collapsed Thinking row and an empty expanded disclosure before any reasoning arrives', started && initial.state === 'thinking' && initial.title === 'Thinking' && initial.phase === 'starting' && initial.time === '0:00' && /planning the best way/.test(initial.streamTail) && initial.visibleButtons === 0 && initial.buttons === 1 && initial.latestExists === true && initial.latestHidden === true && initial.traceH <= 56 && initial.panelH <= 76 && initial.chatReq && !!initial.chatReq.turn_id && initial.chatReq.turn_id === initial.turnId, JSON.stringify({ state: initial.state, title: initial.title, phase: initial.phase, stream: initial.streamTail, traceH: initial.traceH, panelH: initial.panelH, latestHidden: initial.latestHidden, buttons: initial.buttons, visibleButtons: initial.visibleButtons, turnId: initial.turnId, reqTurn: initial.chatReq && initial.chatReq.turn_id }));

  const thinkingReady = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const t=r.querySelector('.work-trace'); return r.dataset.phase==='thinking' && r.querySelector('.work-stream').textContent.length>700 && t.classList.contains('is-scrolled') && r.querySelector('.work-time').textContent!=='0:00'; })()", 5000);
  const think1 = await snap(); await shot('trace-thinking-dark');

  // Manual scrolling: the reader can wheel back through earlier thoughts; auto-follow pauses,
  // keeps their position while new reasoning arrives, and the glass Latest control resumes.
  const trCenter = await ev("(() => { const r=document.querySelector('.msg.ai.is-working .work-trace').getBoundingClientRect(); return {x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2)}; })()");
  for (let i = 0; i < 3; i++) { await send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: trCenter.x, y: trCenter.y, deltaX: 0, deltaY: -120 }); await sleep(70); }
  await sleep(180);
  const scrolledUp = await snap(); await shot('trace-scrolled-up-dark');
  const pausedTop = scrolledUp.scrollTop;
  const grewWhilePaused = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.length > " + (think1.streamLen + 60) + " && r.querySelector('.work-latest') && !r.querySelector('.work-latest').hidden; })()", 3000);
  await sleep(140);
  const paused = await snap(); await shot('trace-paused-dark');
  const wheelWorks = scrolledUp.scrollTop < think1.scrollTop - 12 && scrolledUp.atBottom === false && scrolledUp.unpinned === true && scrolledUp.latestExists === true && scrolledUp.latestHidden === false && scrolledUp.visibleButtons === 1;
  const pauseHolds = grewWhilePaused && paused.streamLen > think1.streamLen + 60 && Math.abs(paused.scrollTop - pausedTop) <= 2 && paused.atBottom === false && paused.unpinned === true && paused.latestHidden === false && paused.visibleButtons === 1;
  check('reader can wheel-scroll the reasoning; auto-follow pauses, keeps position while new thoughts stream in, and shows the flat Latest button',
    wheelWorks && pauseHolds,
    JSON.stringify({ thinkTop: think1.scrollTop, wheelTop: scrolledUp.scrollTop, pausedTop: paused.scrollTop, pausedAtBottom: paused.atBottom, streamAtThink: think1.streamLen, streamWhilePaused: paused.streamLen, latestHidden: paused.latestHidden, visibleButtons: paused.visibleButtons }));
  await ev("document.querySelector('.msg.ai.is-working .work-latest').click()");
  const resumedOk = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const t=r.querySelector('.work-trace'); return !r.classList.contains('is-unpinned') && t.scrollTop+t.clientHeight >= t.scrollHeight-3 && r.querySelector('.work-latest').hidden; })()", 3000);
  const resumed = await snap();
  check('clicking the flat Latest control glides back to the newest line and resumes auto-follow',
    resumedOk && resumed.unpinned === false && resumed.atBottom === true && resumed.latestHidden === true && resumed.visibleButtons === 0,
    JSON.stringify({ scrollTop: resumed.scrollTop, scrollH: resumed.scrollH, traceH: resumed.traceH, unpinned: resumed.unpinned, latestHidden: resumed.latestHidden }));
  await sleep(430);
  const think2 = await snap();
  check('real reasoning text streams into the expanded surface and the clock runs', thinkingReady && think1.phase === 'thinking' && think1.phaseText === 'Thinking it through' && think1.effort === 'Max thinking' && think1.streamLen > 700 && think1.traceH >= 100 && think1.panelH >= 140 && think1.panelH > initial.panelH + 50 && /Rayleigh|scatter|sunlight|sky/i.test(think1.streamTail + think1.streamTail) && /^0:0[1-9]$/.test(think1.time) && think2.time !== '0:00' && think1.theme === 'dark', JSON.stringify({ theme: think1.theme, phase: think1.phase, time: think1.time, nextTime: think2.time, streamLen: think1.streamLen, tail: think1.streamTail.slice(-60), traceH: [initial.traceH, think1.traceH], panelH: [initial.panelH, think1.panelH] }));

  check('the trace is a focusable flat scroll region that auto-follows newest lines with a solid card and no fade mask', think1.overflow === 'auto' && think1.tracePointer === 'auto' && think1.userSelect !== 'none' && think1.tabIndex === 0 && think1.role === 'region' && /reasoning/i.test(think1.ariaLabel) && think1.ariaHidden === null && think1.scrolledClass && think1.mask === 'none' && think1.panelBgImage === 'none' && think1.panelShadow === 'none' && think1.panelBg === 'rgb(42, 42, 42)' && think1.scrollH > think1.traceH && think1.atBottom && think2.atBottom && think2.scrollTop > think1.scrollTop && think2.scrollH >= think1.scrollH && think1.latestExists === true && think1.latestHidden === true && think1.visibleButtons === 0, JSON.stringify({ scrollTop: [think1.scrollTop, think2.scrollTop], scrollH: [think1.scrollH, think2.scrollH], traceH: think1.traceH, overflow: think1.overflow, pointer: think1.tracePointer, userSelect: think1.userSelect, tabIndex: think1.tabIndex, role: think1.role, latestHidden: think1.latestHidden, mask: think1.mask, panelBg: think1.panelBg, panelBgImage: think1.panelBgImage, panelShadow: think1.panelShadow }));

  const writing = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase==='writing'; })()", 5000);
  const writeSnap = await snap(); await shot('trace-writing-dark');
  check('writing phase keeps the thought stream while announcing the answer is being drafted', writing && writeSnap.phaseText === 'Writing the answer' && writeSnap.streamLen > 1200 && writeSnap.atBottom, JSON.stringify({ phase: writeSnap.phase, phaseText: writeSnap.phaseText, foot: writeSnap.streamTail.slice(-40), len: writeSnap.streamLen }));

  // Finish the turn: working row gives way to the answer and polling stops.
  const before = await ev('window.__traceMock.polls');
  await ev('window.__resolveChat()');
  const finished = await waitFor("!document.querySelector('.msg.ai.is-working') && !!document.querySelector('.msg.ai:not(.is-working) .ai-text')", 4000); await sleep(520);
  const after = await ev('window.__traceMock.polls');
  const done = await snap(); const reply = await ev("(() => ({text:document.querySelector('.msg.ai:not(.is-working) .ai-text').textContent, state, rows:document.querySelectorAll('.msg.ai').length, working:document.querySelectorAll('.is-working').length, pile:(document.querySelector('.msg.ai:not(.is-working) .ai-text')||{}).textContent||''}))()");
  check('finished answer replaces the working row and progress polling stops cleanly', finished && done.gone && done.aiRows === 1 && !done.error && done.state === 'idle' && reply.working === 0 && reply.text.length > 80 && after === before, JSON.stringify({ state: done.state, aiRows: done.aiRows, pollsBefore: before, pollsAfter: after, replyHead: reply.pile.slice(0, 46) }));

  // Light + compact phone: same trace fits, follows and stays non-interactive.
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await setTheme('light'); await installMock();
  await submit('Explain why the sky is blue, then give me a quick check.');
  await ev("document.querySelector('.msg.ai.is-working .work-head').click(); true");
  const mobileReady = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const t=r.querySelector('.work-trace'); return r.dataset.phase==='thinking' && t.classList.contains('is-scrolled') && r.querySelector('.work-stream').textContent.length>500 && t.scrollTop>0 && t.scrollTop+t.clientHeight>=t.scrollHeight-2; })()", 5000);
  const mobile = await snap(); await shot('trace-thinking-light-mobile');
  check('light theme and 390 px phone fit the expanded live reasoning panel with auto-follow, hidden Latest control and no overflow', mobileReady && mobile.theme === 'light' && mobile.phase === 'thinking' && mobile.streamLen > 500 && mobile.traceH >= 100 && mobile.panelH >= 120 && mobile.overflow === 'auto' && mobile.tracePointer === 'auto' && mobile.userSelect !== 'none' && mobile.tabIndex === 0 && mobile.scrolledClass && mobile.atBottom && mobile.latestHidden === true && mobile.visibleButtons === 0 && mobile.sw <= mobile.vw + 1 && mobile.scrollH > mobile.traceH, JSON.stringify({ theme: mobile.theme, phase: mobile.phase, streamLen: mobile.streamLen, atBottom: mobile.atBottom, scrollH: mobile.scrollH, traceH: mobile.traceH, overflow: mobile.overflow, latestHidden: mobile.latestHidden, sw: mobile.sw, vw: mobile.vw }));
  await ev('window.__resolveChat()'); await waitFor("!document.querySelector('.msg.ai.is-working') && !!document.querySelector('.msg.ai:not(.is-working) .ai-text')", 4000); await sleep(250);
  check('no uncaught page exceptions or console errors across live trace QA', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nLIVE TRACE SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('LIVE TRACE QA FATAL', e); process.exit(2); });
