#!/usr/bin/env node
/* Live listening message-bubble QA: while the learner speaks, the growing transcript
 * streams into a real right-aligned user bubble in the thread (no floating card):
 * - tap orb from welcome: the thread takes over, the live bubble waits with "Listening..."
 *   dots, then words stream in with a blinking caret and a soft live ring
 * - stop: the same bubble is committed as the sent turn and the thinking row follows
 * - cancel (Escape / blue X): the live bubble is removed and the welcome returns
 * - mute: explicit "Microphone muted" bubble state + muted hint
 * - light mobile, short landscape and a long existing conversation (auto-follow)
 * Uses real /api/listening/* endpoints with Chrome's fake microphone (sample_answer.wav)
 * and a deterministic mocked /api/chat so no LLM call is needed.
 * Requires Zivo on :8787 and Chrome CDP :9222 launched with:
 *   --use-fake-ui-for-media-stream --use-fake-device-for-media-stream
 *   --use-file-for-fake-audio-capture=<repo>/sample_answer.wav
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_live_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const REPLY = 'Live captions are working. That sentence came from streaming speech recognition while you spoke.';

(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [], consoleErrors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 260));
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
  const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
  const load = async theme => {
    await send('Page.navigate', { url: APP + '/' });
    for (let k = 0; k < 80; k++) { await sleep(120); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} }
    await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme || 'dark') + ")}catch(e){}");
    await send('Page.navigate', { url: APP + '/' });
    for (let k = 0; k < 80; k++) { await sleep(120); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} }
    await sleep(700);
    await installMock();
  };
  const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(80); } return false; };
  const installMock = async () => ev(`(() => {
    window.__liveQA = { calls: [], chat: null, resolveChat: null };
    if (window.__origFetch && window.__liveMocked) { return; }
    window.__origFetch = window.fetch; window.__liveMocked = true;
    window.fetch = function(url, opts) {
      const u = String(url);
      if (u.indexOf('/api/listening/') === 0) {
        const rec = { url: u, method: (opts && opts.method) || 'GET' };
        window.__liveQA.calls.push(rec);
        const p = window.__origFetch.apply(this, arguments);
        if (u.indexOf('/api/listening/end') === 0) p.then(r => r.clone().json().then(j => { rec.final = j; }).catch(() => {}), () => {});
        return p;
      }
      if (u === '/api/chat') {
        window.__liveQA.chat = JSON.parse((opts && opts.body) || '{}');
        return new Promise(resolve => {
          window.__liveQA.resolveChat = () => resolve(new Response(JSON.stringify({ ok: true, session_id: 'qa-live', transcript: window.__liveQA.chat.text || '', reply: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'maximum reasoning (quality-first)', llm_runner: 'pi', timings: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        });
      }
      return window.__origFetch.apply(this, arguments);
    };
  })()`);
  const snap = async () => ev(`(() => {
    const q = s => document.querySelector(s), qa = s => Array.from(document.querySelectorAll(s)), rr = e => e ? e.getBoundingClientRect() : null;
    const row = document.getElementById('liveMsg');
    const bubble = row ? row.querySelector('.bubble') : null;
    const br = rr(bubble), wr = rr(document.querySelector('.composer-wrap')), comp = rr(document.querySelector('.composer')), hr = rr(q('.welcome h1'));
    const ph = row ? row.querySelector('.live-ph') : null;
    const thread = document.getElementById('thread'), tr = rr(thread);
    return {
      state, voiceMode, theme: document.documentElement.dataset.theme,
      welcomeHidden: document.getElementById('welcome').hidden,
      heroDisplay: getComputedStyle(q('.welcome .hero-orb-wrap')).display,
      h1Visible: !!(hr && hr.width > 2 && !document.getElementById('welcome').hidden),
      liveRow: !!row,
      liveClass: row ? row.className : null,
      liveRect: br ? { t: Math.round(br.top), b: Math.round(br.bottom), l: Math.round(br.left), r: Math.round(br.right), w: Math.round(br.width), h: Math.round(br.height) } : null,
      threadRect: tr ? { t: Math.round(tr.top), l: Math.round(tr.left), r: Math.round(tr.right) } : null,
      bubbleClass: bubble ? bubble.className : null,
      bubbleShadow: bubble ? getComputedStyle(bubble).boxShadow : null,
      bubbleBg: bubble ? getComputedStyle(bubble).backgroundColor : null,
      bubbleBgImage: bubble ? getComputedStyle(bubble).backgroundImage : null,
      bubbleBorder: bubble ? getComputedStyle(bubble).borderTopColor : null,
      bubbleBorderW: bubble ? getComputedStyle(bubble).borderTopWidth : null,
      ringBg: bubble ? getComputedStyle(bubble, '::before').backgroundImage : null,
      ringContent: bubble ? getComputedStyle(bubble, '::before').content : null,
      waveCount: row ? row.querySelectorAll('.live-wave i').length : 0,
      waveHidden: row ? row.querySelector('.live-wave').hidden : null,
      bars: row ? Array.from(row.querySelectorAll('.live-wave i')).map(b => b.style.transform || getComputedStyle(b).transform || '') : [],
      firstUserBg: (q('#thread .msg.user:not(.live-msg) .bubble') ? getComputedStyle(q('#thread .msg.user:not(.live-msg) .bubble')).backgroundColor : ''),
      firstUserShadow: (q('#thread .msg.user:not(.live-msg) .bubble') ? getComputedStyle(q('#thread .msg.user:not(.live-msg) .bubble')).boxShadow : ''),
      firstUserBefore: (q('#thread .msg.user:not(.live-msg) .bubble') ? getComputedStyle(q('#thread .msg.user:not(.live-msg) .bubble'), '::before').content : ''),
      committed: row ? row.querySelector('.live-committed').textContent : '',
      tentative: row ? row.querySelector('.live-tentative').textContent : '',
      phHidden: ph ? ph.hidden : null,
      phText: row ? row.querySelector('.live-ph-text').textContent : '',
      caretHidden: row ? row.querySelector('.live-caret').hidden : null,
      isMuted: row ? row.classList.contains('is-muted') : false,
      isSettling: row ? row.classList.contains('is-settling') : false,
      userBubbles: qa('#thread .msg.user:not(.live-msg) .bubble').map(b => b.textContent),
      allUserBubbles: qa('#thread .msg.user .bubble').map(b => b.textContent),
      aiTexts: qa('#thread .msg.ai .ai-text').map(b => b.textContent),
      msgCount: qa('#thread .msg').length,
      working: !!q('#thread .msg.ai.is-working'),
      threadChildren: thread ? thread.children.length : 0,
      threadDisplay: thread ? getComputedStyle(thread).display : null,
      hint: document.getElementById('hint').textContent,
      wrap: wr ? { t: Math.round(wr.top), b: Math.round(wr.bottom) } : null,
      comp: comp ? { t: Math.round(comp.top), b: Math.round(comp.bottom) } : null,
      vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, scrollY: Math.round(scrollY),
      chatReq: window.__liveQA ? window.__liveQA.chat : null,
      calls: window.__liveQA ? window.__liveQA.calls.slice() : [],
      errors: document.querySelectorAll('.error').length
    };
  })()`);
  const clickOrb = async () => ev("document.getElementById('waveBtn').click()");
  const rightAligned = s => s.liveRect && s.threadRect && (s.threadRect.r - s.liveRect.r) >= 8 && (s.threadRect.r - s.liveRect.r) <= 44 && s.liveRect.l >= s.threadRect.l;

  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{if(!localStorage.getItem('zivo-theme'))localStorage.setItem('zivo-theme','dark')}catch(e){}" });
  await viewport(1440, 900, 1, false);

  // ── 1. Dark desktop: tapping the orb from welcome opens a live user bubble in the thread ──
  await load('dark');
  await clickOrb();
  const listening = await waitFor("state === 'listening' && !!document.getElementById('liveMsg')", 5000);
  await sleep(380);
  const s0 = await snap();
  check('listening opens a live right-aligned user bubble in the thread (welcome yields, no floating card)',
    listening && s0.voiceMode && s0.welcomeHidden === true && s0.liveRow && /msg user live-msg/.test(s0.liveClass) && /bubble live-bubble/.test(s0.bubbleClass) &&
    s0.phHidden === false && s0.phText === 'Listening' && s0.waveHidden === false && s0.waveCount === 5 && s0.caretHidden === true && s0.committed === '' &&
    s0.userBubbles.length === 0 && s0.msgCount === 1 && s0.threadChildren === 1 && s0.threadDisplay === 'block' &&
    rightAligned(s0) && s0.liveRect.t >= 64 && s0.liveRect.b <= s0.wrap.t && s0.sh <= s0.vh + 1 && s0.sw <= s0.vw + 1 &&
    (await ev("!document.getElementById('liveCaption') && !document.querySelector('.live-caption')")),
    JSON.stringify({ liveRect: s0.liveRect, threadRect: s0.threadRect, wrap: s0.wrap, ph: s0.phText, text: s0.allUserBubbles }));
  check('waiting bubble wears flat deep-blue fill and crisp blue border with no ring, shadow or gradient, plus a five-bar waveform',
    s0.bubbleBg === 'rgb(28, 59, 115)' && s0.bubbleBgImage === 'none' && s0.bubbleShadow === 'none' && s0.bubbleBorder === 'rgb(111, 155, 255)' && parseFloat(s0.bubbleBorderW) >= 1 &&
    s0.ringContent === 'none' && s0.ringBg === 'none' && s0.waveCount === 5 && s0.waveHidden === false && s0.hint.includes('Listening'),
    JSON.stringify({ bg: s0.bubbleBg, bgImage: s0.bubbleBgImage, border: s0.bubbleBorder, shadow: s0.bubbleShadow, ring: s0.ringBg, waveCount: s0.waveCount, hint: s0.hint }));
  const barsA = s0.bars.slice();
  await sleep(240);
  const barsB = await ev("Array.from(document.querySelectorAll('#liveMsg .live-wave i')).map(b => b.style.transform || '')");
  const movedBars = barsA.filter((v, i) => v && barsB[i] && v !== barsB[i]).length;
  const validBars = barsB.length === 5 && barsB.every(v => /^scaleY\((0?\.\d+|1(?:\.0+)?)\)$/.test(v));
  check('the waveform bars breathe continuously (and follow the mic) at real-time frame cadence', validBars && movedBars >= 2, JSON.stringify({ barsA, barsB, movedBars }));
  await shot('live-bubble-waiting-dark');

  // ── 2. Words stream into the same bubble while the learner is still speaking ──
  const texts = []; const tStart = Date.now();
  while (Date.now() - tStart < 9000) {
    const st = await ev("({state, txt:(document.querySelector('#liveMsg .live-committed')||{}).textContent||''})");
    if (st.state !== 'listening') break;
    if (st.txt && texts[texts.length - 1] !== st.txt) texts.push(st.txt);
    if (texts.length >= 3 && /final[-\s]?year computer/i.test(texts[texts.length - 1])) break;
    await sleep(140);
  }
  await sleep(120);
  const s1 = await snap();
  await shot('live-bubble-streaming-dark');
  const grew = texts.length >= 3 && texts[0].length < texts[texts.length - 1].length;
  check('Parakeet streams growing words into the flat live bubble (solid blue border + caret stay, no ring or gradient) while the user is still speaking',
    grew && /I am a final[-\s]?year/i.test(s1.committed) && s1.state === 'listening' && s1.caretHidden === false && s1.phHidden === true &&
    /bubble live-bubble/.test(s1.bubbleClass) && s1.bubbleShadow === 'none' && s1.bubbleBgImage === 'none' && s1.ringBg === 'none' && s1.ringContent === 'none' &&
    s1.bubbleBorder === 'rgb(111, 155, 255)' && s1.msgCount === 1 && s1.threadChildren === 1 && s1.errors === 0,
    JSON.stringify({ updates: texts.length, first: texts[0], last: s1.committed.slice(-64), caretHidden: s1.caretHidden, shadow: s1.bubbleShadow, ring: s1.ringBg, border: s1.bubbleBorder }));
  check('live bubble stays right-aligned, grows in place, and remains visible above the orb/composer',
    rightAligned(s1) && s1.liveRect.w >= s0.liveRect.w && s1.liveRect.h >= s0.liveRect.h - 2 && s1.liveRect.t >= 64 &&
    s1.liveRect.b <= s1.comp.t && s1.sh <= s1.vh + 1 && s1.sw <= s1.vw + 1,
    JSON.stringify({ liveRect: s1.liveRect, before: s0.liveRect, comp: s1.comp, wrap: s1.wrap, sh: s1.sh, scrollY: s1.scrollY }));

  // ── 3. Stop: finalize the stream and turn the same bubble into the sent user turn ──
  await clickOrb();
  const stopped = await waitFor("state === 'thinking' && !!window.__liveQA.chat", 6000);
  await sleep(380);
  const s2 = await snap();
  check('stopping finalizes /api/listening/end and sends the final bubble text to /api/chat (no audio blob)',
    stopped && s2.chatReq && typeof s2.chatReq.text === 'string' && /I am a final[-\s]?year computer science student/i.test(s2.chatReq.text) &&
    s2.chatReq.audio_b64 === undefined && s2.chatReq.voice === true &&
    s2.calls.some(c => /\/api\/listening\/start/.test(c.url)) && s2.calls.filter(c => /\/api\/listening\/chunk/.test(c.url)).length >= 3 &&
    s2.calls.some(c => /\/api\/listening\/end/.test(c.url) && c.final && c.final.ok && !!s2.chatReq && c.final.text === s2.chatReq.text) &&
    !s2.calls.some(c => /\/api\/listening\/cancel/.test(c.url)),
    JSON.stringify({ chat: s2.chatReq ? s2.chatReq.text.slice(0, 80) : null, calls: s2.calls.map(c => c.url.replace(/\?.*/, '')).filter((v, i, a) => a.indexOf(v) === i) }));
  check('the same bubble is committed as the sent user message with no duplicate and the thinking row follows',
    s2.state === 'thinking' && s2.liveRow === false && s2.userBubbles.length === 1 && s2.allUserBubbles.length === 1 && !!s2.chatReq && s2.userBubbles[0] === s2.chatReq.text &&
    s2.msgCount === 2 && s2.working === true && s2.aiTexts.length === 0 && s2.errors === 0 &&
    s2.firstUserBg === 'rgb(26, 63, 125)' && s2.firstUserShadow === 'none' && s2.firstUserBefore === 'none',
    JSON.stringify({ liveRow: s2.liveRow, userBubbles: s2.userBubbles, msgCount: s2.msgCount, working: s2.working, ai: s2.aiTexts.length, settledBg: s2.firstUserBg, settledRing: s2.firstUserBefore }));
  await shot('live-bubble-thinking-dark');

  // ── 4. Mock reply completes the turn cleanly ──
  await ev('window.__liveQA.resolveChat && window.__liveQA.resolveChat()');
  const done = await waitFor("state === 'idle' && document.querySelectorAll('.msg.ai .ai-text').length === 1", 4000);
  await sleep(450);
  const s3 = await snap();
  check('reply renders and returns to idle with one user bubble and one answer (no duplicate user turn)',
    done && s3.state === 'idle' && s3.userBubbles.length === 1 && s3.aiTexts.length === 1 && s3.aiTexts[0] === REPLY && s3.msgCount === 2 && s3.threadChildren === 2 && s3.errors === 0,
    JSON.stringify({ state: s3.state, bubbles: s3.userBubbles.length, ai: s3.aiTexts.length, msgs: s3.msgCount }));

  // ── 5. Escape cancels listening: live bubble removed, welcome restored, stream cancelled ──
  await load('dark');
  await clickOrb();
  await waitFor("state === 'listening' && (document.querySelector('#liveMsg .live-committed')||{}).textContent.length > 8", 7000);
  await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))");
  const cancelled = await waitFor("state === 'idle' && !voiceMode", 4000);
  await sleep(350);
  const s4 = await snap();
  check('Escape cancels listening: live bubble is removed, welcome returns, /api/listening/cancel is sent, no messages remain',
    cancelled && s4.welcomeHidden === false && s4.h1Visible === true && s4.heroDisplay !== 'none' && s4.liveRow === false &&
    s4.msgCount === 0 && s4.threadChildren === 0 && s4.threadDisplay === 'none' && s4.userBubbles.length === 0 && s4.chatReq === null &&
    s4.calls.some(c => /\/api\/listening\/cancel/.test(c.url)) && s4.sh <= s4.vh + 1 && s4.scrollY === 0 && s4.errors === 0,
    JSON.stringify({ welcomeHidden: s4.welcomeHidden, h1Visible: s4.h1Visible, liveRow: s4.liveRow, msgs: s4.msgCount, threadChildren: s4.threadChildren, calls: s4.calls.map(c => c.url.replace(/\?.*/, '')).filter((v, i, a) => a.indexOf(v) === i) }));
  // Restart right away: a fresh live bubble must stream (model lease released by cancel), then blue X cancels.
  await clickOrb();
  const restarted = await waitFor("state === 'listening' && (document.querySelector('#liveMsg .live-committed')||{}).textContent.length > 8", 7000);
  const s4b = await snap();
  await ev("document.getElementById('voiceEndBtn').click()");
  const cancel2 = await waitFor("state === 'idle' && !voiceMode", 4000); await sleep(300);
  const s4c = await snap();
  check('a fresh recording streams into a new bubble right after cancel, and blue stop clears it and restores welcome',
    restarted && s4b.liveRow && s4b.committed.length > 8 && rightAligned(s4b) && cancel2 && s4c.welcomeHidden === false && s4c.h1Visible === true &&
    s4c.liveRow === false && s4c.msgCount === 0 && s4c.userBubbles.length === 0 && s4c.calls.filter(c => /\/api\/listening\/cancel/.test(c.url)).length >= 2 && s4c.errors === 0,
    JSON.stringify({ restarted: s4b.committed.slice(0, 46), after: { welcomeHidden: s4c.welcomeHidden, msgs: s4c.msgCount, cancels: s4c.calls.filter(c => /cancel/.test(c.url)).length } }));

  // ── 6. Mute state is explicit in the live bubble and hint ──
  await load('dark');
  await clickOrb();
  await waitFor("state === 'listening' && !!document.getElementById('liveMsg')", 5000);
  await sleep(220);
  await ev("document.getElementById('voiceMicBtn').click()"); await sleep(180);
  const sm = await snap();
  check('muting shows Microphone muted in a flat neutral bubble (waveform hidden, caret paused, no ring/glow) and muted hint',
    sm.isMuted === true && sm.phText === 'Microphone muted. Tap the mic to resume.' && sm.waveHidden === true && sm.caretHidden === true && sm.hint.includes('Microphone muted') &&
    sm.bubbleBg === 'rgb(21, 26, 36)' && sm.bubbleBorder === 'rgb(70, 81, 105)' && sm.bubbleShadow === 'none' && sm.bubbleBgImage === 'none' && sm.ringContent === 'none',
    JSON.stringify({ ph: sm.phText, waveHidden: sm.waveHidden, caretHidden: sm.caretHidden, hint: sm.hint, bg: sm.bubbleBg, border: sm.bubbleBorder, ring: sm.ringContent }));
  await shot('live-bubble-muted-dark');
  await ev("document.getElementById('voiceMicBtn').click()"); await sleep(180);
  const su = await snap();
  check('unmuting restores the Listening waveform/placeholder and listening hint',
    su.isMuted === false && su.hint.includes('Listening') && (su.committed ? su.caretHidden === false : (su.phText === 'Listening' && su.waveHidden === false && su.waveCount === 5)),
    JSON.stringify({ ph: su.phText, committed: su.committed, waveHidden: su.waveHidden, caretHidden: su.caretHidden, hint: su.hint }));
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 4000); await sleep(250);

  // ── 7. Light mobile portrait: bubble wraps inside the thread, no overflow, stays above composer ──
  await viewport(390, 844, 2, true);
  await load('light');
  await clickOrb();
  await waitFor("state === 'listening' && !!document.getElementById('liveMsg')", 5000);
  const tMob = Date.now(); let gotLong = false, s5 = null;
  while (Date.now() - tMob < 10000) {
    s5 = await snap();
    if (s5.state !== 'listening') break;
    if (s5.committed.length > 100) { gotLong = true; break; }
    await sleep(180);
  }
  await sleep(120); s5 = await snap();
  await shot('live-bubble-light-mobile');
  check('light mobile: live bubble wears flat pale-blue fill and crisp blue border with caret, no gradient/ring/glow, wraps speech inside the thread with no horizontal overflow',
    gotLong && s5.theme === 'light' && s5.welcomeHidden === true && s5.liveRow === true && s5.bubbleBg === 'rgb(234, 242, 255)' && s5.bubbleBgImage === 'none' && s5.bubbleShadow === 'none' &&
    s5.bubbleBorder === 'rgb(44, 101, 233)' && parseFloat(s5.bubbleBorderW) >= 1 && s5.ringBg === 'none' && s5.ringContent === 'none' && s5.caretHidden === false && s5.committed.length > 100 &&
    s5.liveRect && s5.liveRect.l >= 14 && s5.liveRect.r <= s5.vw - 14 && rightAligned(s5) && s5.liveRect.b <= s5.comp.t && s5.sw <= s5.vw + 1 && s5.errors === 0,
    JSON.stringify({ bg: s5.bubbleBg, border: s5.bubbleBorder, bgImage: s5.bubbleBgImage, shadow: s5.bubbleShadow, liveRect: s5.liveRect, threadRect: s5.threadRect, comp: s5.comp, sw: s5.sw, vw: s5.vw, len: s5.committed.length }));
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 4000); await sleep(250);

  // ── 8. Long existing conversation: live bubble appends at the end and the page follows it above the orb ──
  await viewport(1440, 900, 1, false);
  await load('dark');
  await ev("(() => { const th=document.getElementById('thread'); document.getElementById('welcome').hidden=true; for (let k=0;k<8;k++){ const u=document.createElement('div'); u.className='msg user'; const b=document.createElement('div'); b.className='bubble'; b.textContent='Earlier question number '+(k+1)+' about the topic we were studying.'; u.appendChild(b); th.appendChild(u); const a=document.createElement('div'); a.className='msg ai'; const body=document.createElement('div'); body.className='ai-body'; const tx=document.createElement('div'); tx.className='ai-text'; tx.textContent='Here is the earlier explanation for question '+(k+1)+' so the thread overflows the viewport and genuinely needs scrolling.'; body.appendChild(tx); a.appendChild(body); th.appendChild(a);} window.scrollTo(0, document.documentElement.scrollHeight); return true; })()");
  await sleep(200);
  await clickOrb();
  const followOk = await waitFor("state === 'listening' && (document.querySelector('#liveMsg .live-committed')||{}).textContent.length > 20", 7000);
  await sleep(300);
  const s6 = await snap();
  await shot('live-bubble-conversation-dark');
  check('in an existing conversation the live bubble appends after prior messages and auto-follows above the orb',
    followOk && s6.liveRow === true && s6.userBubbles.length === 8 && s6.msgCount === 17 && s6.threadChildren === 17 &&
    s6.userBubbles.slice(0, 8).every(t => /^Earlier question/.test(t)) && rightAligned(s6) &&
    s6.scrollY > 0 && (s6.sh - s6.scrollY - s6.vh) <= 4 && s6.liveRect.b <= s6.comp.t && s6.scrollY + s6.vh <= s6.sh + 1,
    JSON.stringify({ bubbles: s6.userBubbles.length, msgs: s6.msgCount, scrollY: s6.scrollY, gap: s6.sh - s6.scrollY - s6.vh, liveRect: s6.liveRect, comp: s6.comp }));
  await clickOrb();
  const stop2 = await waitFor("state === 'thinking' && !!window.__liveQA.chat && document.querySelectorAll('#thread .msg.user:not(.live-msg)').length === 9", 6000);
  const s6b = await snap();
  await ev('window.__liveQA.resolveChat && window.__liveQA.resolveChat()');
  const done2 = await waitFor("state === 'idle' && document.querySelectorAll('#thread .msg.ai .ai-text').length === 9", 4000); await sleep(300);
  const s6c = await snap();
  check('follow-up turn commits as the 9th user bubble and the reply adds the 9th answer',
    stop2 && s6b.userBubbles.length === 9 && s6b.allUserBubbles[8] === s6b.chatReq.text && s6b.working === true && done2 && s6c.aiTexts.length === 9 && s6c.userBubbles.length === 9 && s6c.errors === 0,
    JSON.stringify({ users: s6b.userBubbles.length, lastUser: s6b.allUserBubbles[8] && s6b.allUserBubbles[8].slice(0, 46), aiAfter: s6c.aiTexts.length }));

  // ── 9. Short landscape: live bubble fits without scrolling or touching the composer ──
  await viewport(844, 390, 2, true);
  await load('dark');
  await clickOrb();
  await waitFor("state === 'listening' && (document.querySelector('#liveMsg .live-committed')||{}).textContent.length > 20", 7000);
  await sleep(150);
  const s7 = await snap();
  await shot('live-bubble-landscape-dark');
  check('short landscape keeps the live bubble inside the thread above the composer with no overflow or scroll',
    s7.liveRow === true && s7.welcomeHidden === true && s7.liveRect && s7.liveRect.t >= 48 && s7.liveRect.b <= s7.comp.t && rightAligned(s7) &&
    s7.sw <= s7.vw + 1 && s7.sh <= s7.vh + 1 && s7.errors === 0,
    JSON.stringify({ liveRect: s7.liveRect, comp: s7.comp, wrap: s7.wrap, sh: s7.sh, vh: s7.vh, sw: s7.sw }));
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 4000); await sleep(250);

  check('no uncaught page exceptions', errors.length === 0, errors.join(' | ').slice(0, 400));
  check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('QA FATAL', e); process.exit(2); });
