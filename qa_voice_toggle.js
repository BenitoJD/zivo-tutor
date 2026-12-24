#!/usr/bin/env node
/* Voice toggle (quiet / text-only mode) QA:
 *  - default voice on: topbar speaker toggle pressed, orb + composer orb visible, hint invites speech;
 *  - click off: persistent body.voice-off, localStorage zivo-voice=off, aria-pressed false + state title,
 *    slashed speaker icon and tinted button, hero orb + composer orb + dock + voice buttons hidden,
 *    hint "Voice is off · type below", concise toast, welcome headline + text composer remain,
 *    startRecording() refuses without calling getUserMedia;
 *  - typed chat while off sends speak:false, ignores any audio in the response, never enters speaking,
 *    creates no Play answer button, reveals text and keeps Edit available;
 *  - turning voice on restores the wave/orb, hint and toast; a reply with audio auto-plays;
 *  - toggling off while speaking stops audio immediately, settles reveal, hides Play answer;
 *  - toggling off while thinking keeps the in-flight turn alive, finishes silently (never speaking),
 *    and still renders the reply with Edit enabled;
 *  - toggling off while listening cancels the live stream, stops microphone tracks, removes the live
 *    bubble, restores the welcome and leaves the composer inside text mode;
 *  - toggling off while thinking in the voice workspace exits to text chat (keepChat) and the answer
 *    finishes silently with dictation meta + Edit;
 *  - preference persists across reload (off and on);
 *  - light desktop, light mobile 390 and fold 280 voice-off layouts fit with no overflow/overlap;
 *  - zero page exceptions and zero console errors.
 * Requires Zivo on ZIVO_URL, Chrome CDP on CDP_URL (fake microphone for listening check). No Postgres
 * fixtures are needed; every /api/chat is mocked in-page, while /api/listening/* is real.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_voice_toggle_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

function makeWavBase64(seconds = 3, rate = 16000) {
  const n = Math.floor(seconds * rate);
  const buf = Buffer.alloc(44 + n * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVE', 8); buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34);
  buf.write('data', 36); buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(Math.sin(2 * Math.PI * 330 * i / rate) * 5000), 44 + i * 2);
  return buf.toString('base64');
}
const WAV = makeWavBase64(3, 16000);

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
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
    const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr || 1, mobile: !!mobile });
    const waitFor = async (expr, ms = 7000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async (theme, w, h, dpr, mobile, voicePref) => {
      await viewport(w, h, dpr, mobile);
      await send('Page.navigate', { url: APP + '/?qa=voicetoggle' }); await waitReady();
      const voiceJs = voicePref === 'off' ? "localStorage.setItem('zivo-voice','off')" : (voicePref === 'on' ? "localStorage.setItem('zivo-voice','on')" : "localStorage.removeItem('zivo-voice')");
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme || 'dark') + ");" + voiceJs + "}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=voicetoggle' }); await waitReady();
    };
    const snap = () => ev(`(() => {
      const q = s => document.querySelector(s), rr = e => e ? e.getBoundingClientRect() : null, cs = e => e ? getComputedStyle(e) : null;
      const btn = q('#voiceToggleBtn'), onIcon = q('#voiceToggleBtn .voice-icon-on'), offIcon = q('#voiceToggleBtn .voice-icon-off');
      const h1 = q('.welcome h1'), br = rr(btn), nr = rr(q('#newChat')), brand = rr(q('.topbar .brand')), tr = rr(q('.topbar .top-right')), hint = rr(q('#hint')), hdr = rr(h1), comp = rr(q('.composer')), wl = rr(q('.welcome'));
      return {
        voice: window.ZivoVoice ? ZivoVoice.isEnabled() : null, offClass: document.body.classList.contains('voice-off'), voiceOpen: document.body.classList.contains('voice-open'),
        local: (() => { try { return localStorage.getItem('zivo-voice'); } catch (e) { return null; } })(),
        pressed: btn ? btn.getAttribute('aria-pressed') : null, label: btn ? btn.getAttribute('aria-label') : null, title: btn ? btn.title : null,
        iconOn: cs(onIcon) ? cs(onIcon).display : null, iconOff: cs(offIcon) ? cs(offIcon).display : null,
        btnBg: cs(btn) ? cs(btn).backgroundColor : null, btnColor: cs(btn) ? cs(btn).color : null,
        hero: cs(q('#heroOrbBtn')) ? cs(q('#heroOrbBtn')).display : null, wave: cs(q('#waveBtn')) ? cs(q('#waveBtn')).display : null,
        dock: cs(q('#voiceDock')) ? cs(q('#voiceDock')).display : null, slot: cs(q('#voiceOrbSlot')) ? cs(q('#voiceOrbSlot')).display : null,
        mic: cs(q('#voiceMicBtn')) ? cs(q('#voiceMicBtn')).display : null, end: cs(q('#voiceEndBtn')) ? cs(q('#voiceEndBtn')).display : null,
        hint: q('#hint').textContent, toast: q('#toast').textContent, toastShow: q('#toast').classList.contains('show'),
        h1Vis: !!(hdr && hdr.width > 2 && !q('#welcome').hidden), h1Center: hdr && wl ? ((hdr.left + hdr.right) / 2 - (wl.left + wl.right) / 2) : null,
        sendDisplay: cs(q('#sendBtn')) ? cs(q('#sendBtn')).display : null, compW: comp ? Math.round(comp.width) : null, compB: comp ? Math.round(comp.bottom) : null,
        hintB: hint ? Math.round(hint.bottom) : null, sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight,
        topRightR: tr ? Math.round(tr.right) : null, btn: br ? { l: Math.round(br.left), r: Math.round(br.right), w: Math.round(br.width), h: Math.round(br.height) } : null,
        newR: nr ? Math.round(nr.right) : null, newH: nr ? Math.round(nr.height) : null, brandR: brand ? Math.round(brand.right) : null, topRightL: tr ? Math.round(tr.left) : null,
        state, voiceMode, isSpeaking: document.body.classList.contains('is-speaking'),
        bg: cs(document.body).backgroundColor, h1Color: cs(h1) ? cs(h1).color : null
      };
    })()`);
    const installMock = async mode => ev(`(() => {
      window.__vq = { calls: [], http: [], mode: ${JSON.stringify(mode)}, resolve: null };
      window.__origFetchVQ = window.fetch;
      window.__vqWav = ${JSON.stringify(WAV)};
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u.indexOf('/api/listening/') === 0) window.__vq.http.push({ url: u, method: (opts && opts.method) || 'GET' });
        if (u === '/api/chat') {
          const body = JSON.parse((opts && opts.body) || '{}');
          const rec = { body: body, signal: opts && opts.signal };
          window.__vq.calls.push(rec);
          const idx = window.__vq.calls.length;
          const mode = window.__vq.mode;
          const reply = mode === 'speak' ? 'Spoken reply coming through.' : (mode === 'pending' ? 'Silent in-flight answer.' : 'Silent reply. This answer stays text only.');
          const payload = { ok: true, session_id: body.session_id || 'qa-vq', transcript: body.text || '', reply: reply, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: window.__vqWav, reasoning_effort: 'max', reasoning_why: 'maximum reasoning (quality-first)', llm_runner: 'pi', timings: {}, dictation: body.dictation || null, user_message_id: 920000 + idx, assistant_message_id: 930000 + idx, session_title: 'Quiet chat', sources: [], blocks: [], edited: false, edited_message_id: null };
          const make = () => new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } });
          if (mode === 'pending') return new Promise(function(resolve) { window.__vq.resolve = function() { resolve(make()); }; });
          return Promise.resolve(make());
        }
        return window.__origFetchVQ.apply(this, arguments);
      };
    })()`);
    const sendText = async text => ev("(() => { const i=document.getElementById('input'); i.value=" + JSON.stringify(text) + "; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const cleanup = async () => { try { await ev("try{localStorage.removeItem('zivo-voice');localStorage.setItem('zivo-theme','dark')}catch(e){}; window.fetch=window.__origFetchVQ||window.__origFetchSpy||window.__origFetchVoice||window.fetch; true"); } catch (e) {} };

    await send('Page.enable'); await send('Runtime.enable');

    // ── 1. Default on ──
    await load('dark', 1440, 900, 2, false, null);
    const on = await snap();
    check('default is voice on: topbar speaker toggle pressed, orb + composer orb visible, hint "Tap the orb to speak"',
      on.voice === true && on.offClass === false && on.pressed === 'true' && on.label === 'Voice' && on.title === 'Voice on. Click to turn voice off.' && on.iconOn !== 'none' && on.iconOff === 'none' &&
      on.hero !== 'none' && on.wave !== 'none' && on.mic === 'none' && on.hint === 'Tap the orb to speak' && on.local !== 'off' && on.sw <= on.vw + 1,
      JSON.stringify(on));

    // ── 2. Toggle off: quiet text-only mode ──
    await ev("document.getElementById('voiceToggleBtn').click()");
    await sleep(420);
    const off = await snap();
    await shot('voice-off-dark');
    check('turning voice off switches to quiet mode: speaker slashed/tinted, pressed=false, localStorage off, concise toast',
      off.voice === false && off.offClass === true && off.local === 'off' && off.pressed === 'false' && off.label === 'Voice' && off.title === 'Voice off. Click to turn voice on.' &&
      off.iconOn === 'none' && off.iconOff !== 'none' && off.btnBg !== on.btnBg && off.btnColor !== on.btnColor && off.toast === 'Voice off. Zivo stays silent.' && off.toastShow === true,
      JSON.stringify({ voice: off.voice, local: off.local, pressed: off.pressed, title: off.title, icons: [off.iconOn, off.iconOff], bg: [on.btnBg, off.btnBg], toast: off.toast }));
    check('quiet mode hides the hero orb, composer orb, voice dock/mic controls, and shows text-only hint + composer',
      off.hero === 'none' && off.wave === 'none' && off.dock === 'none' && off.slot === 'none' && off.mic === 'none' && off.end === 'none' && off.hint === 'Voice is off · type below' &&
      off.h1Vis === true && off.h1Center != null && Math.abs(off.h1Center) <= 2 && off.sendDisplay !== 'none' && off.compW > 400 && off.compB <= off.vh && off.hintB <= off.vh && off.sw <= off.vw + 1 && off.voiceMode === false && off.state === 'idle',
      JSON.stringify({ hero: off.hero, wave: off.wave, dock: off.dock, slot: off.slot, hint: off.hint, h1Center: off.h1Center, send: off.sendDisplay, comp: off.compW, hintB: off.hintB, vh: off.vh }));
    const guard = await ev("(async () => { let gum = 0; const md = navigator.mediaDevices; const orig = md.getUserMedia.bind(md); md.getUserMedia = function(){ gum++; return orig.apply(md, arguments); }; await startRecording(); await new Promise(r => setTimeout(r, 260)); md.getUserMedia = orig; return {gum, state, voiceMode, liveRow: !!document.getElementById('liveMsg'), toast: document.getElementById('toast').textContent}; })()");
    check('with voice off, startRecording() refuses before touching getUserMedia and stays idle',
      guard.gum === 0 && guard.state === 'idle' && guard.voiceMode === false && guard.liveRow === false && guard.toast === 'Voice is off. Tap the speaker in the topbar to turn it on.',
      JSON.stringify(guard));

    // ── 3. Typed chat while off: speak:false, no audio, no Play answer, text reveal + Edit ──
    await installMock('reply');
    await sendText('Hello in a quiet place');
    const answered = await waitFor("window.__vq.calls.length === 1 && Array.from(document.querySelectorAll('.msg.ai .ai-text')).some(e => /Silent reply/.test(e.textContent))", 5000);
    const wordsDone = await waitFor("(() => { const w = Array.from(document.querySelectorAll('.msg.ai:last-child .reveal-word')); return w.length > 0 && w.every(x => x.classList.contains('is-revealed')); })()", 4000);
    await sleep(260);
    const replyState = await ev("(() => { const last = document.querySelector('.msg.ai:last-child'); const acts = last ? last.querySelector('.reply-actions') : null; const cp = acts ? acts.querySelector('.reply-copy') : null; const dl = acts ? acts.querySelector('.reply-download') : null; const user = document.querySelector('#thread .msg.user'); const eb = user ? user.querySelector('.user-edit-btn') : null; return {state, bodySpeaking: document.body.classList.contains('is-speaking'), audioPaused: audioEl.paused, audioSrc: audioEl.getAttribute('src') || '', replayCount: document.querySelectorAll('.msg.ai .reply-play').length, actionsVisible: acts ? getComputedStyle(acts).visibility : '', actionText: acts ? acts.textContent : '', hasCopy: !!(acts && /Copy/.test(acts.textContent)), hasDownload: !!(acts && /Download/.test(acts.textContent)), copyDisplay: cp ? getComputedStyle(cp).display : '', downloadDisplay: dl ? getComputedStyle(dl).display : '', words: last ? last.querySelectorAll('.reveal-word').length : 0, revealed: last ? last.querySelectorAll('.reveal-word.is-revealed').length : 0, hint: document.getElementById('hint').textContent, hasEdit: !!eb, editEnabled: !!(eb && !eb.disabled), inflight, errors: document.querySelectorAll('.error').length}; })()");
    const call1 = await ev("(() => { const c = window.__vq.calls[0]; return {speak: c.body.speak, text: c.body.text, voice: c.body.voice, hasAudio: !!(c.signal && c.signal.aborted)}; })()");
    await shot('voice-off-chat-dark');
    check('quiet typed chat sends speak:false, stays silent even when audio is present, creates no Play answer, reveals text, and keeps Edit enabled',
      answered && wordsDone && call1.speak === false && call1.text === 'Hello in a quiet place' && replyState.state === 'idle' && replyState.bodySpeaking === false && replyState.audioPaused === true && replyState.audioSrc === '' &&
      replyState.replayCount === 0 && replyState.actionsVisible === 'visible' && replyState.hasCopy === true && replyState.hasDownload === true && replyState.copyDisplay !== 'none' && replyState.downloadDisplay !== 'none' && replyState.words > 0 && replyState.revealed === replyState.words &&
      replyState.hint === 'Voice is off · type below' && replyState.hasEdit === true && replyState.editEnabled === true && replyState.inflight === false && replyState.errors === 0,
      JSON.stringify({ call: call1, reply: replyState }));

    // ── 4. Toggle back on + reply with audio auto-plays ──
    await ev("document.getElementById('voiceToggleBtn').click()");
    await sleep(320);
    const back = await snap();
    check('turning voice on restores the toggle state, wave orb, hint and toast',
      back.voice === true && back.offClass === false && back.local === 'on' && back.pressed === 'true' && back.title === 'Voice on. Click to turn voice off.' && back.iconOn !== 'none' && back.iconOff === 'none' &&
      back.wave !== 'none' && back.hint === 'Tap the orb to speak' && back.toast === 'Voice on. Zivo can speak again.' && back.toastShow === true && back.state === 'idle',
      JSON.stringify({ voice: back.voice, local: back.local, wave: back.wave, hint: back.hint, toast: back.toast }));
    await ev("window.__vq.mode = 'speak'");
    await sendText('Speak this reply');
    const speaking = await waitFor("state === 'speaking' && !audioEl.paused", 5000);
    await sleep(160);
    const spSnap = await ev("(() => { const last = document.querySelector('.msg.ai:last-child'); return {state, isSpeaking: document.body.classList.contains('is-speaking'), paused: audioEl.paused, hasAudioSrc: (audioEl.getAttribute('src') || '').indexOf('data:audio/wav;base64,') === 0, dockHidden: document.getElementById('voiceDock').hidden, replayInLast: !!last.querySelector('.reply-play')}; })()");
    check('with voice on, a reply with audio auto-plays (speaking state, audio playing, play-answer pill present, dock visible)',
      speaking && spSnap.state === 'speaking' && spSnap.isSpeaking === true && spSnap.paused === false && spSnap.hasAudioSrc === true && spSnap.dockHidden === false && spSnap.replayInLast === true,
      JSON.stringify(spSnap));

    // ── 5. Toggle off while speaking: immediate silence ──
    await ev("document.getElementById('voiceToggleBtn').click()");
    const stopped = await waitFor("state === 'idle' && !ZivoVoice.isEnabled() && !inflight", 4000);
    await sleep(300);
    const stopSnap = await ev("(() => { const last = document.querySelector('.msg.ai:last-child'); const rp = last.querySelector('.reply-play'); const cp = last.querySelector('.reply-copy'); const dl = last.querySelector('.reply-download'); const w = Array.from(last.querySelectorAll('.reveal-word')); const user = document.querySelector('#thread .msg.user'); const eb = user ? user.querySelector('.user-edit-btn') : null; return {state, voice: ZivoVoice.isEnabled(), offClass: document.body.classList.contains('voice-off'), paused: audioEl.paused, isSpeaking: document.body.classList.contains('is-speaking'), dockHidden: document.getElementById('voiceDock').hidden, replayExists: !!rp, replayDisplay: rp ? getComputedStyle(rp).display : '', copyDisplay: cp ? getComputedStyle(cp).display : '', downloadDisplay: dl ? getComputedStyle(dl).display : '', words: w.length, revealed: w.filter(x => x.classList.contains('is-revealed')).length, hint: document.getElementById('hint').textContent, inputDisabled: document.getElementById('input').disabled, editEnabled: !!(eb && !eb.disabled), toast: document.getElementById('toast').textContent, inflight}; })()");
    check('turning voice off while Zivo is speaking stops audio immediately, completes the reveal, hides Play answer and returns idle',
      stopped && stopSnap.state === 'idle' && stopSnap.voice === false && stopSnap.offClass === true && stopSnap.paused === true && stopSnap.isSpeaking === false && stopSnap.dockHidden === true &&
      stopSnap.replayExists === true && stopSnap.replayDisplay === 'none' && stopSnap.copyDisplay !== 'none' && stopSnap.downloadDisplay !== 'none' && stopSnap.words > 0 && stopSnap.revealed === stopSnap.words && stopSnap.hint === 'Voice is off · type below' && stopSnap.inputDisabled === false && stopSnap.editEnabled === true && stopSnap.toast === 'Voice off. Zivo stays silent.' && stopSnap.inflight === false,
      JSON.stringify(stopSnap));

    // ── 6. Toggle off while thinking (in-flight request finishes silently, never speaking) ──
    await load('dark', 1440, 900, 2, false, 'on');
    await installMock('pending');
    await sendText('In flight question');
    const thinking = await waitFor("state === 'thinking' && window.__vq.calls.length === 1", 4000);
    const callThinking = await ev("(() => { const c = window.__vq.calls[0]; return {speak: c.body.speak, aborted: !!(c.signal && c.signal.aborted)}; })()");
    await ev("document.getElementById('voiceToggleBtn').click()");
    await sleep(260);
    const midThink = await ev("(() => ({state, voice: ZivoVoice.isEnabled(), offClass: document.body.classList.contains('voice-off'), hint: document.getElementById('hint').textContent, inputDisabled: document.getElementById('input').disabled, aborted: !!(window.__vq.calls[0].signal && window.__vq.calls[0].signal.aborted), working: !!document.querySelector('#thread .msg.ai.is-working'), inflight}))()");
    await ev("window.__vqStateLog = []; window.__vqStateTimer = setInterval(function(){ if (!window.__vqStateLog.length || window.__vqStateLog[window.__vqStateLog.length-1] !== state) window.__vqStateLog.push(state); }, 25); true");
    await ev('window.__vq.resolve && window.__vq.resolve()');
    const inflightDone = await waitFor("state === 'idle' && Array.from(document.querySelectorAll('.msg.ai .ai-text')).some(e => /Silent in-flight answer/.test(e.textContent)) && !inflight", 5000);
    await sleep(280);
    const afterThink = await ev("(() => { clearInterval(window.__vqStateTimer); const last = document.querySelector('.msg.ai:last-child'); const user = document.querySelector('#thread .msg.user'); const eb = user ? user.querySelector('.user-edit-btn') : null; return {state, log: window.__vqStateLog.slice(), paused: audioEl.paused, isSpeaking: document.body.classList.contains('is-speaking'), replayCount: document.querySelectorAll('.msg.ai .reply-play').length, hint: document.getElementById('hint').textContent, editEnabled: !!(eb && !eb.disabled), inflight, inputDisabled: document.getElementById('input').disabled, words: last ? last.querySelectorAll('.reveal-word').length : 0}; })()");
    check('turning voice off while thinking keeps the turn alive (speak:true, not aborted), finishes silently without entering speaking, and renders the reply with Edit',
      thinking && callThinking.speak === true && callThinking.aborted === false && midThink.state === 'thinking' && midThink.voice === false && midThink.offClass === true && midThink.hint === 'Zivo is thinking…' && midThink.inputDisabled === false && midThink.aborted === false && midThink.working === true && midThink.inflight === true &&
      inflightDone && afterThink.state === 'idle' && afterThink.log.indexOf('speaking') < 0 && afterThink.paused === true && afterThink.isSpeaking === false && afterThink.replayCount === 0 && afterThink.hint === 'Voice is off · type below' && afterThink.editEnabled === true && afterThink.inflight === false && afterThink.inputDisabled === false && afterThink.words > 0,
      JSON.stringify({ call: callThinking, mid: midThink, after: afterThink }));

    // ── 7. Toggle off while listening: cancel, stop mic, restore welcome ──
    await load('dark', 1440, 900, 2, false, 'on');
    await installMock('reply');
    await ev("document.getElementById('waveBtn').click()");
    const listening = await waitFor("state === 'listening' && !!document.getElementById('liveMsg') && !!media", 6000);
    await waitFor("((document.querySelector('#liveMsg .live-committed')||{}).textContent||'').length > 0", 6000);
    const beforeCancel = await ev("(() => ({state, voiceMode, activeMic: !!media, liveRow: !!document.getElementById('liveMsg'), http: window.__vq.http.map(x => x.url)}))()");
    await ev("document.getElementById('voiceToggleBtn').click()");
    const exited = await waitFor("state === 'idle' && !voiceMode && !ZivoVoice.isEnabled()", 4000);
    await sleep(650);
    const cancelSnap = await ev("(() => { const b = document.getElementById('voiceToggleBtn'); return {state, voice: ZivoVoice.isEnabled(), voiceMode, offClass: document.body.classList.contains('voice-off'), voiceOpen: document.body.classList.contains('voice-open'), liveRow: !!document.getElementById('liveMsg'), mediaNull: media === null, audioCtxNull: audioCtx === null, recInactive: !rec || rec.state === 'inactive', welcomeHidden: document.getElementById('welcome').hidden, hero: getComputedStyle(document.getElementById('heroOrbBtn')).display, waveInComposer: document.querySelector('.composer').contains(document.getElementById('waveBtn')), waveDisplay: getComputedStyle(document.getElementById('waveBtn')).display, hint: document.getElementById('hint').textContent, http: window.__vq.http.map(x => x.url), calls: window.__vq.calls.length, toast: document.getElementById('toast').textContent}; })()");
    check('turning voice off while listening cancels the live stream, stops the microphone, removes the bubble and restores the welcome in quiet mode',
      listening && beforeCancel.state === 'listening' && beforeCancel.voiceMode === true && beforeCancel.activeMic === true && beforeCancel.liveRow === true &&
      exited && cancelSnap.state === 'idle' && cancelSnap.voice === false && cancelSnap.voiceMode === false && cancelSnap.offClass === true && cancelSnap.voiceOpen === false && cancelSnap.liveRow === false &&
      cancelSnap.mediaNull === true && cancelSnap.audioCtxNull === true && cancelSnap.recInactive === true && cancelSnap.welcomeHidden === false && cancelSnap.hero === 'none' &&
      cancelSnap.waveInComposer === true && cancelSnap.waveDisplay === 'none' && cancelSnap.hint === 'Voice is off · type below' && cancelSnap.calls === 0 && cancelSnap.toast === 'Voice off. Zivo stays silent.' &&
      cancelSnap.http.some(u => /\/api\/listening\/start/.test(u)) && cancelSnap.http.some(u => /\/api\/listening\/cancel/.test(u)) && !cancelSnap.http.some(u => /\/api\/listening\/end/.test(u)),
      JSON.stringify({ before: beforeCancel, after: cancelSnap }));

    // ── 8. Toggle off while thinking in the voice workspace (keepChat) ──
    await load('dark', 1440, 900, 2, false, 'on');
    await installMock('pending');
    await ev("document.getElementById('waveBtn').click()");
    await waitFor("state === 'listening' && !!document.getElementById('liveMsg') && ((document.querySelector('#liveMsg .live-committed')||{}).textContent||'').length > 8", 8000);
    await ev("document.getElementById('waveBtn').click()");
    const voiceThink = await waitFor("state === 'thinking' && window.__vq.calls.length === 1", 8000);
    const beforeKeep = await ev("(() => ({state, voiceMode, voiceOpen: document.body.classList.contains('voice-open'), speak: window.__vq.calls[0].body.speak, speechInComposer: document.querySelector('.composer').contains(document.getElementById('waveBtn')), working: !!document.querySelector('#thread .msg.ai.is-working')}))()");
    await ev("document.getElementById('voiceToggleBtn').click()");
    await sleep(280);
    const keepMid = await ev("(() => ({state, voice: ZivoVoice.isEnabled(), offClass: document.body.classList.contains('voice-off'), voiceMode, voiceOpen: document.body.classList.contains('voice-open'), waveInComposer: document.querySelector('.composer').contains(document.getElementById('waveBtn')), waveDisplay: getComputedStyle(document.getElementById('waveBtn')).display, placeholder: document.getElementById('input').placeholder, hint: document.getElementById('hint').textContent, inputDisabled: document.getElementById('input').disabled, aborted: !!(window.__vq.calls[0].signal && window.__vq.calls[0].signal.aborted), working: !!document.querySelector('#thread .msg.ai.is-working')}))()");
    await ev("window.__vqStateLog = []; window.__vqStateTimer = setInterval(function(){ if (!window.__vqStateLog.length || window.__vqStateLog[window.__vqStateLog.length-1] !== state) window.__vqStateLog.push(state); }, 25); true");
    await ev('window.__vq.resolve && window.__vq.resolve()');
    const keepDone = await waitFor("state === 'idle' && Array.from(document.querySelectorAll('.msg.ai .ai-text')).some(e => /Silent in-flight answer/.test(e.textContent)) && !inflight", 5000);
    await sleep(300);
    const keepAfter = await ev("(() => { clearInterval(window.__vqStateTimer); const row = document.querySelector('#thread .msg.user'); const meta = row ? row.querySelector('.dictation-meta') : null; const eb = row ? row.querySelector('.user-edit-btn') : null; return {state, log: window.__vqStateLog.slice(), paused: audioEl.paused, isSpeaking: document.body.classList.contains('is-speaking'), replayCount: document.querySelectorAll('.msg.ai .reply-play').length, hint: document.getElementById('hint').textContent, placeholder: document.getElementById('input').placeholder, inputDisabled: document.getElementById('input').disabled, voiceMode, meta: meta ? Array.from(meta.children).filter(c => !c.hidden && c.textContent.trim()).map(c => c.textContent.trim()).join(' ') : '', hasEdit: !!eb, editEnabled: !!(eb && !eb.disabled), working: !!document.querySelector('#thread .msg.ai.is-working')}; })()");
    check('turning voice off while thinking in voice mode exits to text chat without aborting; the answer finishes silently with dictation meta + Edit',
      voiceThink && beforeKeep.state === 'thinking' && beforeKeep.voiceMode === true && beforeKeep.voiceOpen === true && beforeKeep.speak === true && beforeKeep.speechInComposer === false && beforeKeep.working === true &&
      keepMid.state === 'thinking' && keepMid.voice === false && keepMid.offClass === true && keepMid.voiceMode === false && keepMid.voiceOpen === false && keepMid.waveInComposer === true && keepMid.waveDisplay === 'none' && keepMid.placeholder === 'Zivo is thinking…' && keepMid.hint === 'Zivo is thinking…' && keepMid.inputDisabled === false && keepMid.aborted === false && keepMid.working === true &&
      keepDone && keepAfter.state === 'idle' && keepAfter.log.indexOf('speaking') < 0 && keepAfter.paused === true && keepAfter.isSpeaking === false && keepAfter.replayCount === 0 && keepAfter.hint === 'Voice is off · type below' && keepAfter.placeholder === 'Ask anything…' && keepAfter.inputDisabled === false && keepAfter.voiceMode === false && keepAfter.working === false && /wpm/.test(keepAfter.meta) && keepAfter.hasEdit === true && keepAfter.editEnabled === true,
      JSON.stringify({ before: beforeKeep, mid: keepMid, after: keepAfter }));

    // ── 9. Persistence across reload (off then on) ──
    await send('Page.navigate', { url: APP + '/?qa=voicetoggle' }); await waitReady();
    const persistedOff = await snap();
    check('voice off persists across reload with the quiet text-only home',
      persistedOff.voice === false && persistedOff.offClass === true && persistedOff.local === 'off' && persistedOff.pressed === 'false' && persistedOff.hero === 'none' && persistedOff.wave === 'none' && persistedOff.hint === 'Voice is off · type below' && persistedOff.h1Vis === true,
      JSON.stringify({ voice: persistedOff.voice, offClass: persistedOff.offClass, local: persistedOff.local, pressed: persistedOff.pressed, hero: persistedOff.hero, hint: persistedOff.hint }));
    await ev("document.getElementById('voiceToggleBtn').click()"); await sleep(220);
    await send('Page.navigate', { url: APP + '/?qa=voicetoggle' }); await waitReady();
    const persistedOn = await snap();
    check('voice on persists across reload and restores the orb home',
      persistedOn.voice === true && persistedOn.offClass === false && persistedOn.local === 'on' && persistedOn.pressed === 'true' && persistedOn.hero !== 'none' && persistedOn.wave !== 'none' && persistedOn.hint === 'Tap the orb to speak',
      JSON.stringify({ voice: persistedOn.voice, local: persistedOn.local, pressed: persistedOn.pressed, hero: persistedOn.hero, wave: persistedOn.wave, hint: persistedOn.hint }));

    // ── 10. Light desktop / light mobile 390 / dark fold 280 quiet layouts ──
    await load('light', 1440, 900, 2, false, 'off');
    await sleep(4300);
    const light = await snap();
    await shot('voice-off-light');
    check('light desktop quiet mode: paper surfaces, centered headline without orb, text composer, no overflow',
      light.voice === false && light.offClass === true && light.bg === 'rgb(252, 252, 250)' && light.hero === 'none' && light.wave === 'none' && light.h1Vis === true && Math.abs(light.h1Center) <= 2 && light.hint === 'Voice is off · type below' && light.sw <= light.vw + 1 && light.toastShow === false,
      JSON.stringify({ voice: light.voice, bg: light.bg, hero: light.hero, h1Center: light.h1Center, hint: light.hint, sw: light.sw, vw: light.vw, toastShow: light.toastShow }));
    await load('light', 390, 844, 2, true, 'off');
    await sleep(4300);
    const mob = await snap();
    await shot('voice-off-light-mobile');
    check('light mobile 390 quiet mode: topbar controls fit without overlap, headline + compact composer + hint inside viewport',
      mob.voice === false && mob.offClass === true && mob.hero === 'none' && mob.wave === 'none' && mob.sw <= mob.vw + 1 && mob.topRightR <= mob.vw - 8 && mob.newR <= mob.vw - 8 && mob.brandR <= mob.btn.l - 4 && mob.btn.w >= 30 && mob.newH <= 38 &&
      mob.h1Vis === true && Math.abs(mob.h1Center) <= 2 && mob.compW <= mob.vw - 20 && mob.compW >= mob.vw - 40 && mob.compB <= mob.vh && mob.hintB <= mob.vh && mob.hint === 'Voice is off · type below' && mob.toastShow === false,
      JSON.stringify({ sw: mob.sw, vw: mob.vw, brandR: mob.brandR, topRightL: mob.topRightL, topRightR: mob.topRightR, btn: mob.btn, newR: mob.newR, newH: mob.newH, h1Center: mob.h1Center, compW: mob.compW, hintB: mob.hintB, vh: mob.vh, toastShow: mob.toastShow }));
    await load('dark', 280, 653, 2, true, 'off');
    await sleep(4300);
    const fold = await snap();
    await shot('voice-off-fold-dark');
    check('fold 280 quiet mode: no horizontal overflow, topbar icons + one-line New chat fit with a gap after the brand',
      fold.voice === false && fold.offClass === true && fold.hero === 'none' && fold.wave === 'none' && fold.sw <= fold.vw + 1 && fold.topRightR <= fold.vw - 4 && fold.newR <= fold.vw - 4 && fold.brandR <= fold.btn.l - 2 && fold.newH <= 36 && fold.btn.w >= 26 && fold.btn.w <= 30 && fold.h1Vis === true && fold.compB <= fold.vh && fold.hintB <= fold.vh && fold.hint === 'Voice is off · type below' && fold.toastShow === false,
      JSON.stringify({ sw: fold.sw, vw: fold.vw, brandR: fold.brandR, topRightL: fold.topRightL, topRightR: fold.topRightR, btn: fold.btn, newR: fold.newR, newH: fold.newH, compB: fold.compB, hintB: fold.hintB, vh: fold.vh, toastShow: fold.toastShow }));

    await cleanup();
    check('no uncaught page exceptions or console errors across voice toggle QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nVOICE TOGGLE SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    try { if (ws) ws.close(); } catch (e2) {}
    console.error('VOICE TOGGLE QA FATAL', e);
    process.exit(2);
  }
})();
