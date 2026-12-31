#!/usr/bin/env node
// Regression QA: Listen stops at the end of a queue, and segmented voice playback
// never restarts or duplicates audio after skip, exit, pause or hands-free overlap.
const { connect, sleep } = require('./qa_lib.js');
let pass = 0, fail = 0;
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 1800)));
  ok ? pass++ : fail++;
}
(async () => {
  const c = await connect({ out: '/tmp/zivo_audio_repeat_qa' });
  const { ev, waitFor } = c;
  const loaded = await c.load('light');
  await sleep(700);
  const injected = await ev(`(() => {
    voiceEnabled = true;
    voiceMode = true;
    document.body.classList.remove('voice-off');
    const wav = (() => {
      const n = 8000; const buf = new ArrayBuffer(44 + n); const dv = new DataView(buf);
      const w = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
      w(0, 'RIFF'); dv.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt '); dv.setUint32(16, 16, true);
      dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, 8000, true); dv.setUint32(28, 8000, true);
      dv.setUint16(32, 1, true); dv.setUint16(34, 8, true); w(36, 'data'); dv.setUint32(40, n, true);
      const u8 = new Uint8Array(buf); for (let i = 44; i < u8.length; i++) u8[i] = 128;
      let bin = ''; for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]); return btoa(bin);
    })();
    window.__qaWav = wav;
    window.__listenCalls = [];
    window.__segCalls = [];
    window.__slowListenResolved = false;
    const ttsJson = (extra) => Object.assign({ ok: true, audio_b64: wav, audio_sec: 1, speed: 1, segments: [{ i: 0, text: 'Queued answer.', start: 0, end: 1 }] }, extra || {});
    const ttsResponse = (extra) => new Response(JSON.stringify(ttsJson(extra)), { status: 200, headers: { 'Content-Type': 'application/json' } });
    const isSegText = (body) => /First part\.|Second part\.|Third part\.|Alpha one\.|Beta two\.|Gamma three\.|One idea\.|Two ideas\.|Three ideas\./.test(body);
    window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
    const orig = window.fetch.bind(window);
    window.fetch = function (url, opts) {
      const u = String(url || '');
      const reqBody = String((opts && opts.body) || '');
      if (u.indexOf('/api/tts/async') === 0) {
        if (isSegText(reqBody)) {
          window.__segCalls.push(u + ' ' + reqBody);
          return new Promise(function (resolve) {
            setTimeout(function () {
              resolve(ttsResponse({ timing: null }));
            }, 550);
          });
        }
        window.__listenCalls.push({ u: u, body: reqBody });
        if (reqBody.indexOf('Slow pending answer.') >= 0) {
          return new Promise(function (resolve) {
            setTimeout(function () {
              window.__slowListenResolved = true;
              resolve(ttsResponse({ text: 'Slow pending answer.' }));
            }, 650);
          });
        }
        return Promise.resolve(ttsResponse({ text: 'Queued answer.' }));
      }
      if (u.indexOf('/api/tts') === 0) {
        if (u.indexOf('seg=') >= 0) {
          window.__segCalls.push(u);
          const seg = Number((u.match(/seg=(\\d+)/) || [])[1] || 0);
          return new Promise(function (resolve) {
            setTimeout(function () {
              resolve(ttsResponse({ seg: seg, timing: null }));
            }, 550);
          });
        }
        window.__listenCalls.push({ u: u, body: reqBody });
        if (reqBody.indexOf('Slow pending answer.') >= 0) {
          return new Promise(function (resolve) {
            setTimeout(function () {
              window.__slowListenResolved = true;
              resolve(ttsResponse({ text: 'Slow pending answer.' }));
            }, 650);
          });
        }
        return Promise.resolve(ttsResponse({ text: 'Queued answer.' }));
      }
      return orig.apply(this, arguments);
    };
    return true;
  })()`);

  // ── 1. Listen queue stops at the last item instead of wrapping ──────────
  await ev("(() => { ZivoListen.playReply({ messageId: 701, text: 'First queued answer.', title: 'First' }); ZivoListen.enqueue({ messageId: 702, text: 'Second queued answer.', title: 'Second' }, { play: false }); return true; })()");
  const listenStarted = await waitFor("ZivoListen.state().playing && ZivoListen.state().index === 0", 4000);
  const listenAdvanced = await waitFor("ZivoListen.state().index === 1 && !ZivoListen.state().playing && !ZivoListen.state().loading", 6000);
  await sleep(700);
  const listenEnd = await ev("({ state: ZivoListen.state(), calls: window.__listenCalls.slice().map(function (c) { return c.u + ' ' + c.body; }), paused: listenAudio.paused })");
  const firstHit = listenEnd.calls[0] && (listenEnd.calls[0].indexOf('First queued answer.') >= 0 || listenEnd.calls[0].indexOf('message_id=701') >= 0);
  const secondHit = listenEnd.calls[1] && (listenEnd.calls[1].indexOf('Second queued answer.') >= 0 || listenEnd.calls[1].indexOf('message_id=702') >= 0);
  check('Listen plays each queued answer once, advances to the last item and stops at the end instead of wrapping',
    listenStarted && listenAdvanced && listenEnd.calls.length === 2 && firstHit && secondHit &&
    listenEnd.state.index === 1 && listenEnd.state.count === 2 && listenEnd.state.visible === true && !listenEnd.state.playing && !listenEnd.state.loading && listenEnd.paused,
    JSON.stringify({ listenStarted, listenAdvanced, state: listenEnd.state, calls: listenEnd.calls, paused: listenEnd.paused }));
  await ev("ZivoListen.close(); true"); await sleep(100);

  // ── 2. Skip during the between-segment fetch must not resume the chain ──
  await ev("(() => { window.__segCalls = []; hideWelcome(); setState('thinking'); const reveal = addAssistant('First part. Second part. Third part.', window.__qaWav, 'auto', null, null, null, {}); window.__qaReveal = reveal; window.__qaPlay = playAnswer(window.__qaWav, reveal, 1, { speech_more: true, speech_segments: [{ i: 0, text: 'First part.' }, { i: 1, text: 'Second part.' }, { i: 2, text: 'Third part.' }], assistant_message_id: 811, voice: '', voice_language: 'en' }); return true; })()");
  const segStarted = await waitFor("window.__segCalls.length === 1 && state === 'speaking'", 4000, 25);
  const inGap = await ev("({ state: state, paused: audioEl.paused, ended: audioEl.ended, calls: window.__segCalls.slice() })");
  await ev("skipOngoingVoice(); true");
  await sleep(140);
  const skipped = await ev("(() => { const row = document.querySelector('#thread .msg.ai:last-child'); return { state: state, paused: audioEl.paused, actionsReady: !!(row && row.querySelector('.reply-actions') && !row.querySelector('.reply-actions').classList.contains('reveal-gate')) }; })()");
  await sleep(900);
  const afterSkip = await ev("({ state: state, calls: window.__segCalls.slice(), paused: audioEl.paused, voicePlaying: document.body.classList.contains('voice-playing') })");
  check('Skip during a between-sentence fetch cancels the chain without a duplicate request and never resumes audio after idle',
    segStarted && inGap.state === 'speaking' && inGap.ended === true && inGap.calls.length === 1 &&
    skipped.state === 'idle' && skipped.paused === true && skipped.actionsReady &&
    afterSkip.state === 'idle' && afterSkip.calls.length === 1 && afterSkip.paused === true && afterSkip.voicePlaying === false,
    JSON.stringify({ segStarted, inGap, skipped, afterSkip: { state: afterSkip.state, calls: afterSkip.calls, paused: afterSkip.paused, voicePlaying: afterSkip.voicePlaying } }));

  // ── 3. Pause during the gap holds the next segment until Resume ─────────
  await ev("(() => { window.__segCalls = []; hideWelcome(); setState('thinking'); const reveal = addAssistant('Alpha one. Beta two. Gamma three.', window.__qaWav, 'auto', null, null, null, {}); window.__qaPlay2 = playAnswer(window.__qaWav, reveal, 1, { speech_more: true, speech_segments: [{ i: 0, text: 'Alpha one.' }, { i: 1, text: 'Beta two.' }, { i: 2, text: 'Gamma three.' }], assistant_message_id: 812, voice: '', voice_language: 'en' }); return true; })()");
  await waitFor("window.__segCalls.length === 1 && state === 'speaking'", 4000, 25);
  await ev("ZivoVoiceCmd.run({ matched: true, action: 'pause', args: {}, say: '' }); true");
  await sleep(850);
  const pausedGap = await ev("({ state: state, paused: audioEl.paused, ended: audioEl.ended, calls: window.__segCalls.length, voicePlaying: document.body.classList.contains('voice-playing') })");
  await ev("ZivoVoiceCmd.run({ matched: true, action: 'resume', args: {}, say: '' }); true");
  const resumed = await waitFor("state === 'speaking' && !audioEl.paused", 3000, 25);
  const continued = await waitFor("window.__segCalls.length === 2", 3000, 25);
  const afterResume = await ev("({ state: state, calls: window.__segCalls.length, paused: audioEl.paused })");
  await ev("skipOngoingVoice(); true"); await sleep(150);
  const pauseClean = await ev("({ state: state, calls: window.__segCalls.length, paused: audioEl.paused })");
  check('Pause during a between-sentence fetch holds the next segment unplayed until Resume, then continues once and stops cleanly',
    pausedGap.state === 'speaking' && pausedGap.paused === true && pausedGap.ended === true && pausedGap.calls === 1 && pausedGap.voicePlaying === true &&
    resumed && continued && afterResume.state === 'speaking' && afterResume.calls === 2 &&
    pauseClean.state === 'idle' && pauseClean.paused === true && pauseClean.calls === 2,
    JSON.stringify({ pausedGap, resumed, continued, afterResume, pauseClean }));

  // ── 4. Leaving voice mode during the gap must not play the next segment ──
  await ev("(() => { window.__segCalls = []; voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off'); hideWelcome(); setState('thinking'); const reveal = addAssistant('One idea. Two ideas. Three ideas.', window.__qaWav, 'auto', null, null, null, {}); window.__qaPlay3 = playAnswer(window.__qaWav, reveal, 1, { speech_more: true, speech_segments: [{ i: 0, text: 'One idea.' }, { i: 1, text: 'Two ideas.' }, { i: 2, text: 'Three ideas.' }], assistant_message_id: 813, voice: '', voice_language: 'en' }); return true; })()");
  const exitGap = await waitFor("window.__segCalls.length === 1 && state === 'speaking'", 4000, 25);
  await ev("performExitVoiceMode({ silent: true }); true");
  const exited = await ev("({ voiceMode: voiceMode, voiceEnabled: voiceEnabled, state: state, paused: audioEl.paused })");
  await sleep(900);
  const afterExit = await ev("({ state: state, calls: window.__segCalls.length, paused: audioEl.paused, voicePlaying: document.body.classList.contains('voice-playing') })");
  check('Exiting voice mode during a between-sentence fetch cancels playback so no segment starts after returning to silent idle',
    exitGap && exited.voiceMode === false && exited.voiceEnabled === false && exited.state === 'idle' && exited.paused === true &&
    afterExit.state === 'idle' && afterExit.calls === 1 && afterExit.paused === true && afterExit.voicePlaying === false,
    JSON.stringify({ exitGap, exited, afterExit }));

  // ── 5. Hands-free auto-listen waits until Listen playback is done ───────
  await ev("(() => { voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off'); setState('idle'); window.__qaStarted = 0; window.__qaOrigStartRecording = window.startRecording; window.startRecording = function () { window.__qaStarted++; }; handsFree = true; handsFreeHold = false; ZivoListen.playReply({ messageId: 703, text: 'Hands-free overlap check answer.', title: 'HF' }); return true; })()");
  await waitFor("ZivoListen.state().playing", 4000);
  await ev("maybeHandsFreeListen(40); true");
  await sleep(220);
  const hfBlocked = await ev("({ started: window.__qaStarted, listening: state === 'listening', listenPlaying: ZivoListen.state().playing })");
  await ev("(() => { handsFree = false; clearHandsFreeTimer(); ZivoListen.close(); window.startRecording = window.__qaOrigStartRecording; return true; })()");
  await sleep(150);
  check('Hands-free does not open the microphone while Listen audio is still playing',
    hfBlocked.started === 0 && hfBlocked.listening === false && hfBlocked.listenPlaying === true,
    JSON.stringify(hfBlocked));

  // ── 6. Pausing Listen while the TTS request is loading cancels it ──────
  await ev("(() => { window.__listenCalls = []; window.__slowListenResolved = false; ZivoListen.playReply({ messageId: 704, text: 'Slow pending answer.', title: 'Slow pending' }); return true; })()");
  const loadingStarted = await waitFor("ZivoListen.state().loading && window.__listenCalls.length === 1", 3000, 25);
  const loadBefore = await ev("({ token: listenState.token, loading: ZivoListen.state().loading, playing: ZivoListen.state().playing })");
  await ev("ZivoListen.pause(); true");
  const pausedLoad = await ev("({ state: ZivoListen.state(), token: listenState.token, paused: listenAudio.paused, src: listenAudio.getAttribute('src') || '' })");
  await sleep(900);
  const staleAfter = await ev("({ state: ZivoListen.state(), resolved: window.__slowListenResolved, calls: window.__listenCalls.length, paused: listenAudio.paused, src: listenAudio.getAttribute('src') || '', voicePlaying: document.body.classList.contains('voice-playing') })");
  check('Pausing Listen while TTS is loading invalidates the pending token, clears loading and keeps the stale response from auto-playing',
    loadingStarted && loadBefore.loading === true && loadBefore.playing === false &&
    pausedLoad.state.loading === false && pausedLoad.state.playing === false && pausedLoad.state.paused === true && pausedLoad.token > loadBefore.token &&
    pausedLoad.paused === true && pausedLoad.src === '' &&
    staleAfter.resolved === true && staleAfter.state.loading === false && staleAfter.state.playing === false && staleAfter.state.paused === true &&
    staleAfter.calls === 1 && staleAfter.paused === true && staleAfter.src === '' && staleAfter.voicePlaying === false,
    JSON.stringify({ loadingStarted, loadBefore, pausedLoad, staleAfter }));

  await ev("ZivoListen.toggle(); true");
  const listenReloaded = await waitFor("window.__listenCalls.length === 2 && ZivoListen.state().loading", 3000, 25);
  const listenResumedPlay = await waitFor("ZivoListen.state().playing && !listenAudio.paused && ZivoListen.state().index === 0", 3000, 25);
  const resumedLoad = await ev("({ state: ZivoListen.state(), calls: window.__listenCalls.length, paused: listenAudio.paused })");
  check('Resuming a paused unloaded Listen item reloads and plays the current item',
    listenReloaded && listenResumedPlay && resumedLoad.calls === 2 && resumedLoad.state.playing === true && resumedLoad.state.paused === false && resumedLoad.paused === false,
    JSON.stringify({ listenReloaded, listenResumedPlay, resumedLoad }));
  await ev("ZivoListen.close(); true"); await sleep(120);

  // ── 7. Microphone failure never becomes a hands-free retry loop ────────
  await ev(`(() => {
    voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off');
    handsFree = true; handsFreeHold = false; clearHandsFreeTimer(); setState('idle');
    window.__qaGumCalls = 0; window.__qaMD = navigator.mediaDevices; window.__qaMDDefined = false;
    try {
      Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: function () { window.__qaGumCalls++; return Promise.reject(new Error('qa mic denied')); } } });
      window.__qaMDDefined = true;
    } catch (e) {}
    return true;
  })()`);
  await ev("maybeHandsFreeListen(30); true");
  const micFailed = await waitFor("window.__qaGumCalls >= 1 && handsFreeHold === true && !recStarting && state === 'idle'", 2000, 25);
  await sleep(1000);
  const micNoLoop = await ev("({ calls: window.__qaGumCalls, hold: handsFreeHold, state: state, listening: state === 'listening' })");
  await ev("maybeHandsFreeListen(30); true");
  await sleep(300);
  const micStillHeld = await ev("({ calls: window.__qaGumCalls, hold: handsFreeHold, timer: handsFreeTimer })");
  await ev("startRecording(); true");
  const micManualRetry = await waitFor("window.__qaGumCalls >= 2 && handsFreeHold === true && !recStarting && state === 'idle'", 2000, 25);
  await sleep(900);
  const micManualOnly = await ev("({ calls: window.__qaGumCalls, hold: handsFreeHold, state: state })");
  const sameStateCalls = await ev("(() => { const orig = onVoiceStateChanged; let n = 0; onVoiceStateChanged = function () { n++; return orig.apply(this, arguments); }; setState('idle'); setState('idle'); onVoiceStateChanged = orig; return n; })()");
  check('A microphone failure holds hands-free off (no automatic retry loop or duplicate same-state schedule) until a manual attempt',
    micFailed && micNoLoop.calls === 1 && micNoLoop.hold === true && micNoLoop.state === 'idle' && !micNoLoop.listening &&
    micStillHeld.calls === 1 && micStillHeld.hold === true && micStillHeld.timer === 0 &&
    micManualRetry && micManualOnly.calls === 2 && micManualOnly.hold === true && micManualOnly.state === 'idle' &&
    sameStateCalls === 0,
    JSON.stringify({ micFailed, micNoLoop, micStillHeld, micManualRetry, micManualOnly, sameStateCalls }));
  await ev("(() => { clearHandsFreeTimer(); handsFree = false; handsFreeHold = false; if (window.__qaMDDefined) { try { Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: window.__qaMD }); } catch (e) {} } return true; })()");

  // ── 8. Reply outcomes + local commands gate hands-free re-arm ──────────
  await ev("(() => { voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off'); handsFree = true; handsFreeHold = false; clearHandsFreeTimer(); setState('thinking'); setState('idle'); window.__qaStarted = 0; window.__qaOrigStartRecording2 = window.startRecording; window.startRecording = function () { window.__qaStarted++; }; return true; })()");
  const rearmCases = await ev(`(() => {
    const out = [
      rearmHandsFreeAfterReply({ ok: false, timeout: true, error: 'timeout' }),
      rearmHandsFreeAfterReply({ ok: false, aborted: true }),
      rearmHandsFreeAfterReply({ ok: true, aborted: true }),
      rearmHandsFreeAfterReply({ ok: true, voice_command: true }),
      rearmHandsFreeAfterReply(null),
      rearmHandsFreeAfterLocalCommand('repeat'),
      rearmHandsFreeAfterLocalCommand('pause'),
      rearmHandsFreeAfterLocalCommand('stop'),
      rearmHandsFreeAfterLocalCommand('open_library')
    ];
    return { out: out, timer: handsFreeTimer, started: window.__qaStarted, hold: handsFreeHold };
  })()`);
  await sleep(1100);
  const failedRearm = await ev("({ started: window.__qaStarted, timer: handsFreeTimer, state: state })");
  check('Failed/timed-out/aborted/voice-command replies and repeat/pause/stop/navigation commands do not schedule hands-free re-recording',
    rearmCases.out.every(function (v) { return v === false; }) && rearmCases.timer === 0 && rearmCases.started === 0 &&
    failedRearm.started === 0 && failedRearm.timer === 0 && failedRearm.state === 'idle',
    JSON.stringify({ rearmCases, failedRearm }));
  const okRearm = await ev("rearmHandsFreeAfterReply({ ok: true })");
  const okRearmStarted = await waitFor("window.__qaStarted === 1", 2200, 25);
  await ev("clearHandsFreeTimer(); true");
  const localRearm = await ev("rearmHandsFreeAfterLocalCommand('handsfree_on')");
  const localRearmStarted = await waitFor("window.__qaStarted === 2", 2200, 25);
  await ev("clearHandsFreeTimer(); true");
  check('Only a successful normal reply or an explicit handsfree_on/voice_on local command re-arms hands-free listening',
    okRearm === true && okRearmStarted && localRearm === true && localRearmStarted,
    JSON.stringify({ okRearm, okRearmStarted, localRearm, localRearmStarted }));

  // ── 9. Hands-free waits for the spoken ack before opening the mic ──────
  await ev("(() => { handsFree = false; handsFreeHold = false; clearHandsFreeTimer(); stopAck(); setState('idle'); window.__qaStarted = 0; window.__qaCmdDone = false; return true; })()");
  await ev("(() => { window.__qaCmd = ZivoVoiceCmd.run({ matched: true, action: 'handsfree_on', args: {}, say: 'Hands-free on.' }); window.__qaCmd.then(function () { window.__qaCmdDone = true; }); return true; })()");
  const ackStarted = await waitFor("!!ackAudio && !ackAudio.paused && !ackAudio.ended", 1500, 25);
  await ev("maybeHandsFreeListen(40); true");
  await sleep(180);
  const duringAck = await ev("({ started: window.__qaStarted, ackPlaying: !!(ackAudio && !ackAudio.paused && !ackAudio.ended), pending: ackPending, handsFree: handsFree, cmdDone: window.__qaCmdDone, timer: handsFreeTimer })");
  const cmdFinished = await waitFor("window.__qaCmdDone === true", 4000, 25);
  const afterAckStarted = await waitFor("window.__qaStarted >= 1", 3000, 25);
  const afterAck = await ev("({ started: window.__qaStarted, ackPlaying: !!(ackAudio && !ackAudio.paused && !ackAudio.ended), pending: ackPending, handsFree: handsFree, cmdDone: window.__qaCmdDone })");
  await ev("(() => { clearHandsFreeTimer(); handsFree = false; handsFreeHold = false; document.body.classList.remove('hands-free'); stopAck(); window.startRecording = window.__qaOrigStartRecording2 || window.startRecording; return true; })()");
  await sleep(100);
  check('Hands-free waits for any spoken ack (pending or playing) to finish before opening the microphone',
    ackStarted && duringAck.started === 0 && duringAck.ackPlaying === true && duringAck.pending > 0 && duringAck.cmdDone === false &&
    cmdFinished && afterAckStarted && afterAck.started >= 1 && afterAck.ackPlaying === false && afterAck.pending === 0 && afterAck.cmdDone === true,
    JSON.stringify({ ackStarted, duringAck, cmdFinished, afterAckStarted, afterAck }));

  // ── 10. Async TTS rejection settles acks and clears Listen loading ─────
  const rejectInfo = await ev(`(async () => {
    const origTts = window.ZivoEta && window.ZivoEta.ttsAsync;
    const origFetch = window.fetch;
    window.ZivoEta = window.ZivoEta || {};
    window.ZivoEta.ttsAsync = function () { return Promise.reject(new Error('qa async tts reject')); };
    voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off');
    stopAck();
    let resolved = null;
    const ackPromise = ZivoVoiceCmd.speakAck('Reject ack check.');
    ackPromise.then(function (v) { resolved = v; });
    for (let i = 0; i < 60 && resolved === null; i++) await new Promise(function (r) { setTimeout(r, 25); });
    const ackState = { resolved: resolved, pending: ackPending, finish: !!ackFinish };
    ZivoListen.playReply({ messageId: 705, text: 'Reject listen check.', title: 'Reject listen' });
    for (let i = 0; i < 80 && ZivoListen.state().loading; i++) await new Promise(function (r) { setTimeout(r, 25); });
    const listenStateAfter = ZivoListen.state();
    const listenPlayLabel = document.getElementById('listenPlay') ? document.getElementById('listenPlay').textContent : '';
    ZivoListen.close();
    window.ZivoEta.ttsAsync = origTts;
    window.fetch = origFetch;
    return { ackState: ackState, listenState: listenStateAfter, listenPlayLabel: listenPlayLabel };
  })()`);
  check('Rejected async TTS settles speakAck (pending cleared, promise resolves false) and clears Listen loading/error state',
    rejectInfo.ackState.resolved === false && rejectInfo.ackState.pending === 0 && rejectInfo.ackState.finish === false &&
    rejectInfo.listenState.loading === false && rejectInfo.listenState.playing === false && rejectInfo.listenState.visible === true &&
    /Unavailable|reject|could not/i.test(rejectInfo.listenState.error || '') && rejectInfo.listenPlayLabel !== 'Loading…',
    JSON.stringify(rejectInfo));

  // ── 11. On-device replies queue upcoming sentences while playing ────────
  await ev(`(() => {
    window.__pcCalls = [];
    voiceEnabled = true; voiceMode = true; document.body.classList.remove('voice-off'); setState('idle'); window.startRecording = window.__qaOrigStartRecording2 || window.startRecording;
    window.__qaOrigClientTTS = window.ZivoClientTTS;
    window.ZivoClientTTS = {
      available: function () { return true; },
      warmup: function () { return Promise.resolve(); },
      status: function () { return { state: 'ready' }; },
      speak: function (opts) {
        const text = String((opts && opts.text) || '');
        window.__pcCalls.push(text);
        return new Promise(function (resolve) {
          setTimeout(function () {
            resolve({ ok: true, client: true, audio_b64: window.__qaWav, audio_sec: 1, speed: 1, timing: null, text: text, cached: false });
          }, 260);
        });
      }
    };
    return true;
  })()`);
  await ev("(() => { hideWelcome(); setState('thinking'); const reveal = addAssistant('First part. Second part. Third part. Fourth part.', null, 'auto', null, null, null, {}); window.__pcReveal = reveal; window.__pcPlay = playAnswer(null, reveal, 1, { speech_more: true, speech_segments: [{ i: 0, text: 'First part.' }, { i: 1, text: 'Second part.' }, { i: 2, text: 'Third part.' }, { i: 3, text: 'Fourth part.' }], assistant_message_id: 814, reply_text: 'First part. Second part. Third part. Fourth part.', voice: '', voice_language: 'en' }); return true; })()");
  const queued = await waitFor("window.__pcCalls.length === 3 && window.__pcCalls[0] === 'First part.' && window.__pcCalls[1] === 'Second part.' && window.__pcCalls[2] === 'Third part.'", 1200, 20);
  const pcPlaying = await waitFor("state === 'speaking' && !audioEl.paused && audioEl.src.indexOf('data:audio/wav') === 0", 3000);
  await ev("(() => { audioEl.currentTime = audioEl.duration || 1; audioEl.dispatchEvent(new Event('ended')); return true; })()");
  const nextQueued = await waitFor("window.__pcCalls.length >= 4 && window.__pcCalls[3] === 'Fourth part.'", 1500, 20);
  await sleep(90);
  const secondPlaying = await ev("({ state: state, paused: audioEl.paused, calls: window.__pcCalls.slice() })");
  await ev("skipOngoingVoice(); true");
  await sleep(750);
  const prefetchStopped = await ev("({ state: state, paused: audioEl.paused, voicePlaying: document.body.classList.contains('voice-playing'), calls: window.__pcCalls.slice() })");
  await ev("window.ZivoClientTTS = window.__qaOrigClientTTS; true");
  check('On-device replies queue the next two sentences ahead, start the next from cache without a wait, and skip still stops cleanly',
    queued && pcPlaying && nextQueued && secondPlaying.state === 'speaking' && secondPlaying.paused === false && secondPlaying.calls.length >= 4 &&
    prefetchStopped.state === 'idle' && prefetchStopped.paused === true && prefetchStopped.voicePlaying === false,
    JSON.stringify({ queued, pcPlaying, nextQueued, secondPlaying, prefetchStopped }));

  console.log('\nAUDIO REPEAT SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('AUDIO REPEAT QA FATAL', e); process.exit(2); });
