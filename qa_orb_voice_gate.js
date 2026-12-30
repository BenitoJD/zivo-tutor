#!/usr/bin/env node
/* Orb-only audio gate QA.
 * Verifies that fresh text mode is silent by default even when an old stored
 * voice opt-in exists, that replies skip speech and hide every audio control,
 * that selecting the hero orb opens a full voice session with spoken replies and
 * Listen controls, and that leaving voice mode returns to silent typed text.
 * Uses mocked /api/chat, /api/progress and /api/tts. No LLM calls. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_orb_voice_gate_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 420) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}
function makeWavBase64(seconds = 1.4, rate = 16000) {
  const n = Math.floor(seconds * rate);
  const buf = Buffer.alloc(44 + n * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVE', 8); buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34);
  buf.write('data', 36); buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(Math.sin(2 * Math.PI * 330 * i / rate) * 5000), 44 + i * 2);
  return buf.toString('base64');
}
const WAV = makeWavBase64(1.4, 16000);
const REPLY = 'Density is mass per unit volume. Ice floats because its open lattice takes more room, so the same mass is less dense than liquid water.';
const installMock = wav => `(() => {
  window.__ovg = { calls: [], ttsCalls: [], wav: ${JSON.stringify(wav)} }; window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
  window.__origFetchOVG = window.fetch;
  window.fetch = function(url, opts) {
    const u = String(url);
    if (u.indexOf('/api/chat') === 0) {
      const body = JSON.parse((opts && opts.body) || '{}');
      window.__ovg.calls.push({ body: body, url: u });
      const idx = window.__ovg.calls.length;
      const payload = { ok: true, session_id: body.session_id || 'qa-orb-gate', transcript: body.text || '', reply: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: window.__ovg.wav, tts_error: null, voice_speed: body.voice_speed || 1, reasoning_effort: 'high', reasoning_why: '', reasoning_mode: 'auto', cache: { hit: false }, llm_runner: 'pi', timings: { tts_sec: 0.2, total_sec: 0.3 }, dictation: body.dictation || null, user_message_id: null, assistant_message_id: null, session_title: 'Orb gate QA', sources: [], blocks: [], tools_used: [], review_items: [], compactions: [], memory: null, speech_timing: null, speech_segments: null, speech_part: null, speech_more: false, answer_cache: { hit: false }, tts_streamed: false, tts_chunks: 1, voice: 'Mia', voice_language: 'en-us', voice_fallback: false, edited: false, edited_message_id: null, regenerated: false, regenerated_message_id: null, attachments: [], document_ids: [], citations: [], context_refs: [], practice_states: {}, code_reviews: {}, quiz_answer: null, message_count: 2, usage: {} };
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u.indexOf('/api/progress') === 0) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true, phase: 'thinking', thinking: '', elapsed: 0.2, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u.indexOf('/api/listening/') === 0) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'qa-orb-listen', committed: '', tentative: '', text: '', raw: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u.indexOf('/api/tts') === 0) {
      window.__ovg.ttsCalls.push(u);
      const payload = { ok: true, audio_b64: window.__ovg.wav, audio_sec: 1.4, secs: 0.05, text: ${JSON.stringify(REPLY)}, speed: 1, segments: [{ text: 'Density is mass per unit volume.', start: 0, end: 0.7 }, { text: 'Ice floats because its open lattice takes more room.', start: 0.7, end: 1.4 }] };
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return window.__origFetchOVG.apply(this, arguments);
  };
})()`;
const SNAP = `(() => {
  const q = s => document.querySelector(s), cs = e => e ? getComputedStyle(e) : null;
  const vis = e => !!e && cs(e).display !== 'none' && cs(e).visibility !== 'hidden' && e.getBoundingClientRect().width > 0 && e.getBoundingClientRect().height > 0;
  const rows = [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')];
  const last = rows[rows.length - 1] || null;
  const top = q('#voiceToggleBtn'), speed = q('#voiceSpeedBtn'), hero = q('#heroOrbBtn'), wave = q('#waveBtn');
  return {
    voiceEnabled: typeof voiceEnabled === 'boolean' ? voiceEnabled : null,
    zivoVoice: window.ZivoVoice ? ZivoVoice.isEnabled() : null,
    voiceMode: typeof voiceMode === 'boolean' ? voiceMode : null,
    state, offClass: document.body.classList.contains('voice-off'), openClass: document.body.classList.contains('voice-open'),
    stored: (() => { try { return localStorage.getItem('zivo-voice'); } catch (e) { return 'err'; } })(),
    hint: (q('#hint') || {}).textContent || '', subline: (q('.welcome-sub') || {}).textContent || '',
    topDisplay: cs(top) ? cs(top).display : null, topPressed: top ? top.getAttribute('aria-pressed') : null, topTitle: top ? top.title : null,
    speedDisplay: cs(speed) ? cs(speed).display : null,
    heroVisible: vis(hero), waveVisible: vis(wave), waveInSlot: !!(q('#voiceOrbSlot') && q('#voiceOrbSlot').contains(wave)),
    micVisible: vis(q('#voiceMicBtn')), endVisible: vis(q('#voiceEndBtn')),
    replyPlay: !!(last && last.querySelector('.reply-play')), replyPlayVisible: vis(last && last.querySelector('.reply-play')),
    replyListen: !!(last && last.querySelector('.reply-listen')), replyListenVisible: vis(last && last.querySelector('.reply-listen')),
    replyQueue: !!(last && last.querySelector('.reply-queue')), replyQueueVisible: vis(last && last.querySelector('.reply-queue')),
    replyCopyVisible: vis(last && last.querySelector('.reply-copy')), replyDownloadVisible: vis(last && last.querySelector('.reply-download')),
    revealWords: last ? last.querySelectorAll('.reveal-word').length : 0, actionsGated: !!(last && last.querySelector('.reply-actions.reveal-gate')),
    listenBarHidden: !!(q('#listenBar') && q('#listenBar').hidden), listenVisible: vis(q('#listenBar')),
    listenBottom: q('#listenBar') && !q('#listenBar').hidden ? Math.round(q('#listenBar').getBoundingClientRect().bottom) : null,
    orbTop: vis(wave) ? Math.round(wave.getBoundingClientRect().top) : null,
    listenState: window.ZivoListen ? ZivoListen.state() : null,
    audioPaused: audioEl ? audioEl.paused : null, audioSrc: audioEl ? (audioEl.getAttribute('src') || '').slice(0, 30) : '',
    listenAudioPaused: listenAudio ? listenAudio.paused : null,
    isSpeaking: document.body.classList.contains('is-speaking'), stateAttr: document.body.dataset.state,
    calls: window.__ovg ? window.__ovg.calls.map(c => c.body) : [], ttsCalls: window.__ovg ? window.__ovg.ttsCalls.slice() : [],
    errCount: document.querySelectorAll('#thread .error').length,
    sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1) Fresh text mode: an old stored voice opt-in is cleared and ignored.
    await c.load('light', '', { 'zivo-voice': 'on', 'zivo-starter-dismissed-v1': '1' });
    const defaults = await c.ev(SNAP);
    await c.shot('default-silent-light');
    check('Fresh text mode clears any old voice opt-in and starts silent with the text-first hint and orb entry',
      defaults.voiceEnabled === false && defaults.zivoVoice === false && defaults.voiceMode === false && defaults.offClass === true && defaults.stored === null &&
      defaults.hint === 'Text first · tap the orb to talk' && defaults.subline === 'One calm place to learn any subject. Type a question, or tap the orb to talk.' &&
      defaults.heroVisible && defaults.waveVisible && defaults.waveInSlot === false && defaults.sw <= defaults.vw + 1,
      JSON.stringify(defaults));
    check('Text mode hides the topbar speaker, voice speed, microphone and end controls, and stays in silent idle',
      defaults.topDisplay === 'none' && defaults.topPressed === 'false' && defaults.speedDisplay === 'none' && !defaults.micVisible && !defaults.endVisible &&
      defaults.state === 'idle' && defaults.listenBarHidden && !defaults.isSpeaking,
      JSON.stringify({ top: defaults.topDisplay, pressed: defaults.topPressed, speed: defaults.speedDisplay, mic: defaults.micVisible, end: defaults.endVisible }));
    const gated = await c.ev("(async () => { const voiceItems = getCmdkItems().map(i => i.id); const before = voiceEnabled; setVoiceEnabled(true, { silent: true }); const afterSet = voiceEnabled; const lr = ZivoListen.playReply({ text: 'Should not read aloud.', title: 'Gate check' }); await Promise.resolve(lr); const sel = selectionSpeakText('Should not read aloud.', 'Gate check'); await new Promise(r => setTimeout(r, 120)); return { voiceItems, before, afterSet, afterListen: voiceEnabled, sel, listen: ZivoListen.state(), toast: document.getElementById('toast').textContent, voiceMode, offClass: document.body.classList.contains('voice-off') }; })()");
    check('Text mode refuses topbar, command-palette, listener and selection audio paths without leaving silent mode',
      !gated.voiceItems.includes('action-voice') && !gated.voiceItems.includes('action-listen-last') && !gated.voiceItems.includes('action-hands-free') &&
      gated.before === false && gated.afterSet === false && gated.afterListen === false && gated.sel === false && gated.listen.count === 0 && !gated.listen.visible &&
      gated.voiceMode === false && gated.offClass === true && /Tap the orb to start a voice session/.test(gated.toast),
      JSON.stringify(gated));

    // 2) Typed text reply stays silent even when the server response includes audio.
    await c.ev(installMock(WAV));
    const typed = await c.ev("(async () => { document.getElementById('toast').classList.remove('show'); const i = document.getElementById('input'); i.value = 'Explain density in text.'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('sendBtn').click(); return true; })()");
    const typedDone = await c.waitFor("state === 'idle' && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .ai-text')", 6000);
    await sleep(320);
    const textSnap = await c.ev(SNAP);
    await c.shot('typed-silent-light');
    check('Typed text sends speak:false with no voice_speed, ignores returned audio, never enters speaking and shows the full reply instantly with Copy/Download only',
      typed && typedDone && textSnap.calls.length === 1 && textSnap.calls[0].speak === false && textSnap.calls[0].voice_speed === undefined &&
      textSnap.state === 'idle' && !textSnap.isSpeaking && textSnap.audioPaused === true && textSnap.voiceEnabled === false &&
      !textSnap.replyPlay && !textSnap.replyPlayVisible && textSnap.replyListen && !textSnap.replyListenVisible && textSnap.replyQueue && !textSnap.replyQueueVisible &&
      textSnap.replyCopyVisible && textSnap.replyDownloadVisible && textSnap.revealWords === 0 && textSnap.actionsGated === false && textSnap.listenBarHidden && textSnap.errCount === 0 && textSnap.sw <= textSnap.vw + 1,
      JSON.stringify(textSnap));

    // 3) Selecting the orb opens the full voice session and speaks the reply.
    await c.load('light', '', { 'zivo-voice': 'on', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(installMock(WAV));
    await c.ev("document.getElementById('heroOrbBtn').click(); true");
    const entered = await c.waitFor("voiceMode === true && state === 'listening' && voiceEnabled === true && document.body.classList.contains('voice-open')", 9000);
    await sleep(260);
    const voiceOpen = await c.ev(SNAP);
    await c.shot('orb-voice-open-light');
    check('Selecting the hero orb opens a full voice session: Voice on, mic and end controls, floating orb, topbar speaker and speed controls visible',
      entered && voiceOpen.voiceEnabled === true && voiceOpen.voiceMode === true && voiceOpen.offClass === false && voiceOpen.openClass === true && voiceOpen.state === 'listening' &&
      voiceOpen.topDisplay !== 'none' && voiceOpen.topPressed === 'true' && voiceOpen.speedDisplay !== 'none' && voiceOpen.micVisible && voiceOpen.endVisible &&
      voiceOpen.waveVisible && voiceOpen.waveInSlot && !voiceOpen.heroVisible && /Listening/.test(voiceOpen.hint),
      JSON.stringify(voiceOpen));
    // Release the fake microphone cleanly, then send a voice-turn payload through the same session.
    await c.ev("(() => { try { recCancel = true; if (rec && rec.state !== 'inactive') rec.stop(); if (media) media.getTracks().forEach(t => t.stop()); } catch (e) {} cleanupAudioGraph(); cancelLiveListening(); return true; })()");
    await c.ev("doChat({ text: 'Explain density by voice.' }, {}); true");
    const speakingOk = await c.waitFor("state === 'speaking' && voiceMode === true && audioEl && !audioEl.paused", 7000);
    await sleep(220);
    const speaking = await c.ev(SNAP);
    await c.shot('orb-voice-speaking-light');
    check('An orb voice turn sends speak:true and auto-plays the spoken reply with audio active',
      speakingOk && speaking.calls.length === 1 && speaking.calls[0].speak === true && speaking.state === 'speaking' && speaking.audioPaused === false &&
      speaking.audioSrc.startsWith('data:audio/wav') && speaking.voiceEnabled === true && speaking.voiceMode === true && speaking.stateAttr === 'speaking',
      JSON.stringify({ calls: speaking.calls, state: speaking.state, paused: speaking.audioPaused, src: speaking.audioSrc, err: speaking.errCount }));
    const voiceDone = await c.waitFor("state === 'idle' && !!document.querySelector('#thread .msg.ai:not(.is-working) .ai-text')", 6000);
    await sleep(320);
    const voiceIdle = await c.ev(SNAP);
    await c.shot('orb-voice-reply-light');
    check('Voice mode keeps all audio affordances after the reply: Play answer, Listen, Queue, speed and speaker stay visible',
      voiceDone && voiceIdle.voiceMode === true && voiceIdle.offClass === false && voiceIdle.replyPlay && voiceIdle.replyPlayVisible &&
      voiceIdle.replyListenVisible && voiceIdle.replyQueueVisible && voiceIdle.replyCopyVisible && voiceIdle.replyDownloadVisible &&
      voiceIdle.topDisplay !== 'none' && voiceIdle.topPressed === 'true' && voiceIdle.speedDisplay !== 'none' && voiceIdle.sw <= voiceIdle.vw + 1,
      JSON.stringify(voiceIdle));
    // Listen works only inside the voice session and is closed when the session ends.
    await c.ev("document.querySelector('#thread .msg.ai .reply-listen').click(); true");
    const listenOk = await c.waitFor("ZivoListen.state().visible && (ZivoListen.state().playing || ZivoListen.state().loading) && !document.getElementById('listenBar').hidden", 5000);
    await sleep(260);
    const listenOn = await c.ev(SNAP);
    await c.shot('orb-voice-listen-light');
    check('Listen reads a reply aloud inside the orb voice session and records a bounded TTS request',
      listenOk && listenOn.listenVisible && !listenOn.listenBarHidden && listenOn.listenState.count === 1 && listenOn.ttsCalls.length >= 1 && /\/api\/tts/.test(listenOn.ttsCalls[0]) &&
      listenOn.listenBottom <= listenOn.orbTop - 4 && listenOn.listenBottom <= listenOn.vh,
      JSON.stringify({ listen: listenOn.listenState, tts: listenOn.ttsCalls }));

    // 4) Leaving voice mode via typed focus closes every audio source and returns to silent text.
    await c.ev("(() => { const i = document.getElementById('input'); i.focus(); i.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); return true; })()");
    const exited = await c.waitFor("voiceMode === false && voiceEnabled === false && !document.body.classList.contains('voice-open') && document.body.classList.contains('voice-off')", 5000);
    await sleep(220);
    const afterExit = await c.ev(SNAP);
    await c.shot('after-voice-exit-light');
    check('Typing or focusing after voice mode closes Listen, pauses audio and restores silent text mode with hidden audio controls and old reply buttons',
      exited && afterExit.voiceEnabled === false && afterExit.voiceMode === false && afterExit.offClass === true && afterExit.openClass === false &&
      afterExit.listenBarHidden && afterExit.listenState.count === 0 && afterExit.audioPaused === true && afterExit.listenAudioPaused === true &&
      afterExit.topDisplay === 'none' && afterExit.topPressed === 'false' && afterExit.speedDisplay === 'none' && !afterExit.micVisible && !afterExit.endVisible &&
      afterExit.waveVisible && !afterExit.waveInSlot &&
      afterExit.replyPlay && !afterExit.replyPlayVisible && afterExit.replyListen && !afterExit.replyListenVisible && afterExit.replyQueue && !afterExit.replyQueueVisible &&
      afterExit.replyCopyVisible && afterExit.replyDownloadVisible,
      JSON.stringify(afterExit));
    await c.ev("(() => { const i = document.getElementById('input'); i.value = 'Follow up in text.'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('sendBtn').click(); return true; })()");
    const followDone = await c.waitFor("window.__ovg.calls.length === 2 && state === 'idle' && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 2", 6000);
    await sleep(280);
    const follow = await c.ev(SNAP);
    check('A follow-up typed right after leaving voice mode sends speak:false, stays silent and again shows no visible audio controls',
      followDone && follow.calls.length === 2 && follow.calls[1].speak === false && follow.calls[1].voice_speed === undefined &&
      follow.state === 'idle' && afterExit.audioPaused === true && follow.audioPaused === true && follow.voiceEnabled === false &&
      !follow.replyPlayVisible && follow.replyListen && !follow.replyListenVisible && follow.replyQueue && !follow.replyQueueVisible &&
      follow.listenBarHidden && follow.errCount === 0,
      JSON.stringify({ calls: follow.calls, paused: follow.audioPaused, listen: follow.replyListenVisible, queue: follow.replyQueueVisible }));

    // 5) Reload and mobile dark both default to silent text without persisted audio.
    await c.load('dark', '', { 'zivo-voice': 'on', 'zivo-starter-dismissed-v1': '1' });
    const reloadDark = await c.ev(SNAP);
    check('Reloading even with a stored on preference still starts silent text mode and clears the key',
      reloadDark.voiceEnabled === false && reloadDark.voiceMode === false && reloadDark.offClass === true && reloadDark.stored === null && reloadDark.topDisplay === 'none' && reloadDark.hint === 'Text first · tap the orb to talk',
      JSON.stringify({ voice: reloadDark.voiceEnabled, stored: reloadDark.stored, off: reloadDark.offClass, hint: reloadDark.hint }));
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'on', 'zivo-starter-dismissed-v1': '1' });
    const mobile = await c.ev(SNAP);
    await c.shot('default-silent-mobile-dark');
    check('390 px mobile starts silent with visible orb entry, hidden audio controls and no horizontal overflow',
      mobile.voiceEnabled === false && mobile.offClass === true && mobile.heroVisible && mobile.waveVisible && mobile.topDisplay === 'none' &&
      mobile.speedDisplay === 'none' && !mobile.micVisible && !mobile.endVisible && mobile.sw <= mobile.vw + 1 && mobile.hint === 'Text first · tap the orb to talk',
      JSON.stringify(mobile));

    check('no uncaught page exceptions across orb voice gate QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 450));
    check('no console errors across orb voice gate QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 450));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across orb voice gate QA', badNet.length === 0, badNet.join(' | ').slice(0, 450));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
