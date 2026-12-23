#!/usr/bin/env node
/* Speech timing sync QA:
 * Deterministic synthetic WAV + server-shaped speech_timing (zivo.speech.v1) fed through
 * /api/chat. Verifies timed word reveals follow exact media-time onsets (no lead, tight lag),
 * leading silence is respected, partial reveal during speaking / full reveal + ungated
 * actions at end, live voice-speed changes keep sync without pausing, manual pause freezes
 * reveal and resume stays synced, malformed timing falls back safely, Play answer replays
 * without re-hiding, and mobile Dark stays in sync without overflow. */
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_sync_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }

const SYNC_REPLY = 'Zivo reads every word in time with the spoken voice. Listen closely: each token appears when it is actually said.';
const SYNC_STARTS = [0.35, 0.55, 0.80, 1.05, 1.25, 1.45, 1.70, 1.85, 2.05, 2.35, 2.95, 3.35, 3.75, 3.95, 4.25, 4.55, 4.75, 4.85, 5.05, 5.35];
const SYNC_DURATION = 6.0;
function makeSchedule(reply, starts, duration) {
  const toks = reply.split(/\s+/);
  if (toks.length !== starts.length) throw new Error('schedule mismatch');
  const words = toks.map((text, i) => {
    const start = starts[i], end = Math.min(duration, start + 0.12);
    return { i, text, start, end, pause_after: i + 1 < toks.length ? Math.max(0, Number((starts[i + 1] - end).toFixed(3))) : 0 };
  });
  const cut = toks.length > 10 ? 10 : toks.length;
  const segments = [{ text: toks.slice(0, cut).join(' '), start: starts[0], end: words[cut - 1].end, first_word: 0, word_count: cut,
    pause_after: cut < toks.length ? Number((starts[cut] - words[cut - 1].end).toFixed(3)) : 0 }];
  if (cut < toks.length) segments.push({ text: toks.slice(cut).join(' '), start: starts[cut], end: words[toks.length - 1].end, first_word: cut, word_count: toks.length - cut, pause_after: 0 });
  return { version: 1, schema: 'zivo.speech.v1', source: 'kokoro_duration', voice: 'af_heart', lang: 'en-us', speed: 1.0, duration, words, segments };
}
function wavB64(seconds, sampleRate = 16000, freq = 330) {
  const samples = Math.round(seconds * sampleRate);
  const buf = Buffer.alloc(44 + samples * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + samples * 2, 4); buf.write('WAVE', 8); buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34); buf.write('data', 36); buf.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) {
    const env = Math.min(1, i / 400, (samples - i) / 400);
    const v = Math.round(Math.sin(2 * Math.PI * freq * i / sampleRate) * 0.28 * 32767 * env);
    buf.writeInt16LE(v, 44 + i * 2);
  }
  return buf.toString('base64');
}

(async () => {
  let ws = null; let closeTarget = async () => {};
  try {
    const SYNC_TIMING = makeSchedule(SYNC_REPLY, SYNC_STARTS, SYNC_DURATION);
    const SYNC_WAV = wavB64(SYNC_DURATION);
    const shortReply = 'One two three four five six seven eight.';
    const shortStarts = [0.25, 0.5, 0.85, 1.1, 1.5, 1.75, 2.15, 2.65];
    const SHORT_TIMING = makeSchedule(shortReply, shortStarts, 3.2);
    const SHORT_WAV = wavB64(3.2, 16000, 392);
    const page = await (await fetch(CDP + '/json/new?' + encodeURIComponent(APP + '/?qa=sync0'), { method: 'PUT' })).json();
    if (!page || !page.webSocketDebuggerUrl) throw new Error('no CDP page');
    const targetId = page.id;
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    closeTarget = async () => { try { await fetch(CDP + '/json/close/' + targetId); } catch (e) {} };
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description || m.params.exceptionDetails.text)) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const viewport = async (w, h, dpr = 1, mobile = false) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(600); };
    const load = async (theme, w = 1440, h = 900, dpr = 1, mobile = false) => {
      await viewport(w, h, dpr, mobile);
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-voice','on');localStorage.setItem('zivo-reasoning','auto');localStorage.removeItem('zivo-voice-speed');localStorage.removeItem('zivo-sidebar-collapsed');}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=sync' + Date.now() }); await waitReady(); await send('Page.bringToFront'); await sleep(200);
    };
    const installMock = async (payload, malformed) => {
      await ev(`(() => {
        window.__syncEvents = [];
        window.__realFetchSync = window.fetch;
        window.fetch = function(url, opts) {
          if (String(url).indexOf('/api/chat') !== -1) {
            // Small server-like delay so the Thinking state and early speech window are observable.
            return new Promise(function (resolve) { setTimeout(function () { resolve(new Response(JSON.stringify(${JSON.stringify(payload)}), { status: 200, headers: { 'Content-Type': 'application/json' } })); }, 90); });
          }
          return window.__realFetchSync.apply(this, arguments);
        };
        window.addEventListener('zivo:word-revealed', function(e) {
          const d = e.detail || {};
          window.__syncEvents.push({ index: d.index, mediaTime: d.mediaTime, start: d.start, wall: performance.now(), paused: audioEl.paused, rate: audioEl.playbackRate });
        }, true);
        return true;
      })()`);
    };
    const submitText = async text => {
      await ev("(() => { const i = document.getElementById('input'); i.focus(); i.value = " + JSON.stringify(text) + "; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    };
    const payloadFor = (reply, b64, timing) => ({ ok: true, session_id: 'qa-sync', reply: reply, audio_b64: b64, voice_speed: 1.0, quiz: null, diagram: null, diagram_engine: null, diagram_job: null,
      assistant_message_id: null, user_message_id: null, session_title: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
      sources: [], blocks: [], tools_used: [], speech_timing: timing, memory: null, timings: { tts_sec: 0.2 }, usage: null });
    const analyzeEvents = (events, starts, label) => {
      const idxs = events.map(e => e.index);
      const ordered = idxs.length === starts.length && idxs.every((v, i) => v === i);
      const diffs = events.map(e => Number((e.mediaTime - e.start).toFixed(3)));
      const maxLag = diffs.length ? Math.max.apply(null, diffs) : 999;
      const minLead = diffs.length ? Math.min.apply(null, diffs) : 999;
      const maxAbs = diffs.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
      const notEarly = minLead >= -0.02;
      const tightLag = maxLag <= 0.085;
      return { ordered: ordered, count: events.length, maxAbs: maxAbs, maxLag: maxLag, minLead: minLead, ok: ordered && notEarly && tightLag, label: label };
    };

    await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable'); await send('Page.bringToFront');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });

    // ── 1. Timed reveal at 1x: exact onsets, leading silence, partial/full, gates, replay ──
    await load('light');
    await installMock(payloadFor(SYNC_REPLY, SYNC_WAV, SYNC_TIMING));
    await submitText('Explain how timed speech reveal works.');
    await waitFor("state === 'thinking'", 2000);
    const thinkInfo = await ev("({ thinkingRevealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, rows: document.querySelectorAll('.msg.ai').length })");
    await waitFor("state === 'speaking' && audioEl && !audioEl.paused && Number(audioEl.currentTime) > 0.04", 4000);
    const early = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), gates: document.querySelectorAll('.msg.ai .reveal-gate').length, gateVis: (() => { const g=document.querySelector('.msg.ai .reply-actions'); return g ? getComputedStyle(g).visibility : null; })() })");
    await waitFor("Number(audioEl.currentTime) >= 2.25", 5000);
    const mid = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), total: document.querySelectorAll('.msg.ai .reveal-word').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, starts: [...document.querySelectorAll('.msg.ai .reveal-word')].slice(0,3).map(w => w.dataset.start), timingOk: !!(activeReveal && activeReveal.timing && activeReveal.timing.starts.length === 20) })");
    await shot('speaking-timed-light');
    const idle1 = await waitFor("state === 'idle' && audioEl.ended && document.querySelectorAll('.msg.ai .reveal-gate').length === 0", 8000);
    await sleep(250);
    const done1 = await ev("({ state: state, revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, total: document.querySelectorAll('.msg.ai .reveal-word').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, actionsVis: getComputedStyle(document.querySelector('.msg.ai .reply-actions')).visibility, events: window.__syncEvents.slice(), hasPlay: !!document.querySelector('.msg.ai .reply-play'), revealedText: [...document.querySelectorAll('.msg.ai .reveal-word')].map(w => w.textContent).join(' ') })");
    const ev1 = analyzeEvents(done1.events, SYNC_STARTS, '1x');
    check('Timed speech_timing drives word reveals from media-time onsets: 0 words while thinking, leading silence respected before 0.35 s, partial reveal + hidden gates mid-speech, all 20 words revealed in order with no lead and <= 85 ms lag, and actions ungated at the end',
      thinkInfo.thinkingRevealed === 0 && early.revealed === 0 && early.t < 0.35 && early.gates >= 1 && early.gateVis === 'hidden' &&
      mid.revealed > 4 && mid.revealed < 20 && mid.gates >= 1 && mid.starts.join(',') === '0.350,0.550,0.800' && mid.timingOk &&
      idle1 && done1.revealed === 20 && done1.total === 20 && done1.gates === 0 && done1.actionsVis === 'visible' && ev1.ok && done1.revealedText === SYNC_REPLY,
      JSON.stringify({ thinkInfo, early, mid, ev1 }));

    // Replay: Play answer plays again with static revealed text and no re-hide/gates
    const eventsBeforeReplay = done1.events.length;
    await ev("document.querySelector('.msg.ai .reply-play').click()");
    await waitFor("state === 'speaking' && !audioEl.paused", 3000); await sleep(450);
    const replayMid = await ev("({ state: state, revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, events: window.__syncEvents.length, paused: audioEl.paused, t: Number(audioEl.currentTime.toFixed(3)) })");
    const replayDone = await waitFor("state === 'idle' && audioEl.ended", 9000); await sleep(200);
    const replayEnd = await ev("({ state: state, revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, events: window.__syncEvents.length })");
    check('Play answer replays the WAV without re-hiding text or re-gating actions and returns to idle with all words still revealed',
      replayMid.state === 'speaking' && replayMid.revealed === 20 && replayMid.gates === 0 && replayMid.events === eventsBeforeReplay && !replayMid.paused && replayMid.t > 0.2 && replayDone && replayEnd.state === 'idle' && replayEnd.revealed === 20 && replayEnd.events === eventsBeforeReplay,
      JSON.stringify({ replayMid, replayDone, replayEnd, eventsBeforeReplay }));

    // ── 2. Live voice speed changes mid-speech keep timed reveals synced ──
    await load('light');
    await installMock(payloadFor(SYNC_REPLY, SYNC_WAV, SYNC_TIMING));
    await submitText('Test speed changes during speech.');
    await waitFor("state === 'speaking' && !audioEl.paused && Number(audioEl.currentTime) > 0.6", 5000);
    await ev("ZivoSpeed.set(0.75);"); await sleep(280);
    const rateA = await ev("({ rate: audioEl.playbackRate, base: ZivoSpeed.baseSpeed(), paused: audioEl.paused, state: state, speed: ZivoSpeed.get() })");
    await ev("ZivoSpeed.set(1.5);"); await sleep(280);
    const rateB = await ev("({ rate: audioEl.playbackRate, paused: audioEl.paused, state: state, speed: ZivoSpeed.get() })");
    await ev("ZivoSpeed.set(2.0);"); await sleep(220);
    const rateC = await ev("({ rate: audioEl.playbackRate, paused: audioEl.paused, state: state, speed: ZivoSpeed.get() })");
    await waitFor("Number(audioEl.currentTime) > 3.2", 4000);
    const speedMid = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(2)) })");
    const speedIdle = await waitFor("state === 'idle' && audioEl.ended && document.querySelectorAll('.msg.ai .reveal-gate').length === 0", 8000); await sleep(200);
    const speedEvents = await ev("window.__syncEvents.slice()");
    const evSpeed = analyzeEvents(speedEvents, SYNC_STARTS, 'rate-changes');
    const speedEnd = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, state: state })");
    await ev("ZivoSpeed.set(1.0);");
    check('Changing voice speed live (0.75x, 1.5x, 2x) updates playbackRate immediately without pausing and every timed reveal still lands within 85 ms after its media-time onset',
      Math.abs(rateA.rate - 0.825) < 1e-6 && rateA.base === 1 && !rateA.paused && rateA.state === 'speaking' && rateA.speed === 0.75 &&
      Math.abs(rateB.rate - 1.65) < 1e-6 && !rateB.paused && rateB.state === 'speaking' && rateB.speed === 1.5 &&
      Math.abs(rateC.rate - 2.2) < 1e-6 && !rateC.paused && rateC.state === 'speaking' && rateC.speed === 2 &&
      speedMid.revealed > 8 && speedMid.revealed < 20 && speedIdle && speedEnd.revealed === 20 && speedEnd.gates === 0 && speedEnd.state === 'idle' && evSpeed.ok,
      JSON.stringify({ rateA, rateB, rateC, speedMid, evSpeed, speedEnd }));

    // ── 3. Manual pause freezes reveal; resume stays synced ──
    await load('light');
    await installMock(payloadFor(SYNC_REPLY, SYNC_WAV, SYNC_TIMING));
    await submitText('Test pause and resume.');
    await waitFor("state === 'speaking' && !audioEl.paused && Number(audioEl.currentTime) > 1.5", 5000);
    await ev("audioEl.pause();");
    await sleep(180);
    const p1 = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), events: window.__syncEvents.length, paused: audioEl.paused, state: state })");
    await sleep(650);
    const p2 = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), events: window.__syncEvents.length, paused: audioEl.paused, state: state })");
    await ev("audioEl.play();");
    await waitFor("state === 'speaking' && !audioEl.paused && Number(audioEl.currentTime) > 2.6", 4000);
    const p3 = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), paused: audioEl.paused })");
    const pauseIdle = await waitFor("state === 'idle' && audioEl.ended && document.querySelectorAll('.msg.ai .reveal-gate').length === 0", 8000); await sleep(180);
    const pEvents = await ev("window.__syncEvents.slice()");
    const evPause = analyzeEvents(pEvents, SYNC_STARTS, 'pause-resume');
    const pEnd = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length })");
    check('Pausing audio mid-speech freezes word reveal (same word count and media time while paused) and resuming continues synced with all words revealed and actions ungated by the end',
      p1.paused && p1.revealed > 2 && p1.revealed < 20 && p2.revealed === p1.revealed && Math.abs(p2.t - p1.t) < 0.01 && p2.events === p1.events && p2.state === 'speaking' &&
      !p3.paused && p3.revealed > p1.revealed && pauseIdle && evPause.ok && pEnd.revealed === 20 && pEnd.gates === 0,
      JSON.stringify({ p1, p2, p3, evPause, pEnd }));

    // ── 4. Malformed speech_timing falls back safely ──
    await load('light');
    const badTiming = JSON.parse(JSON.stringify(SHORT_TIMING));
    badTiming.words[1].text = 'WRONG';
    badTiming.words[2].start = 0.1;
    await installMock(payloadFor(shortReply, SHORT_WAV, badTiming));
    await submitText('Test fallback timing.');
    await waitFor("state === 'speaking' && !audioEl.paused", 4000); await sleep(700);
    const badMid = await ev("({ state: state, revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, total: document.querySelectorAll('.msg.ai .reveal-word').length, events: window.__syncEvents.length, noStart: [...document.querySelectorAll('.msg.ai .reveal-word')].every(w => !w.dataset.start), gates: document.querySelectorAll('.msg.ai .reveal-gate').length, timing: activeReveal && activeReveal.timing })");
    const badIdle = await waitFor("state === 'idle' && audioEl.ended && document.querySelectorAll('.msg.ai .reveal-gate').length === 0", 6000); await sleep(180);
    const badEnd = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, total: document.querySelectorAll('.msg.ai .reveal-word').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, events: window.__syncEvents.length, actionsVis: getComputedStyle(document.querySelector('.msg.ai .reply-actions')).visibility })");
    check('Malformed speech_timing (wrong word text, non-monotonic onset) is rejected as a whole: no timed attributes/events, fallback audio-clock reveal still partial mid-speech and complete with ungated actions at the end',
      badMid.state === 'speaking' && badMid.revealed > 0 && badMid.revealed < 8 && badMid.noStart && badMid.events === 0 && badMid.timing === null && badMid.gates >= 1 &&
      badIdle && badEnd.revealed === 8 && badEnd.gates === 0 && badEnd.events === 0 && badEnd.actionsVis === 'visible',
      JSON.stringify({ badMid, badEnd }));

    // ── 5. Mobile Dark 390 timed sync + fit ──
    await load('dark', 390, 844, 2, true);
    await installMock(payloadFor(shortReply, SHORT_WAV, SHORT_TIMING));
    await submitText('Mobile timed sync.');
    await waitFor("state === 'speaking' && !audioEl.paused && Number(audioEl.currentTime) > 1.0", 5000); await sleep(120);
    await shot('speaking-timed-mobile-dark');
    const mobMid = await ev("({ state: state, revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, t: Number(audioEl.currentTime.toFixed(3)), sw: document.documentElement.scrollWidth, vw: innerWidth })");
    const mobIdle = await waitFor("state === 'idle' && audioEl.ended && document.querySelectorAll('.msg.ai .reveal-gate').length === 0", 6000); await sleep(160);
    const mobEvents = await ev("window.__syncEvents.slice()");
    const evMob = analyzeEvents(mobEvents, shortStarts, 'mobile');
    const mobEnd = await ev("({ revealed: document.querySelectorAll('.msg.ai .reveal-word.is-revealed').length, total: document.querySelectorAll('.msg.ai .reveal-word').length, gates: document.querySelectorAll('.msg.ai .reveal-gate').length, sw: document.documentElement.scrollWidth, vw: innerWidth })");
    check('390 px Dark mobile: timed reveal stays in sync (all 8 words within 85 ms of onset), partial mid-speech, complete with ungated actions and zero horizontal overflow',
      mobMid.state === 'speaking' && mobMid.revealed > 1 && mobMid.revealed < 8 && mobMid.sw <= mobMid.vw && mobIdle && evMob.ok && mobEnd.revealed === 8 && mobEnd.gates === 0 && mobEnd.sw <= mobEnd.vw,
      JSON.stringify({ mobMid, evMob, mobEnd }));

    check('no uncaught page exceptions or console errors across speech timing sync QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nSPEECH SYNC SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    await closeTarget(); ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('SPEECH SYNC QA FATAL', e);
    try { await closeTarget(); } catch (err) {}
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
