#!/usr/bin/env node
/* Skip ongoing voice + quiz confidence QA: chat Skip pill, voice dock orb, Listen bar, hands-free, mobile/dark fit, and editable persisted confidence chips. */
const { connect, sleep } = require('./qa_lib.js');
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
function testWavB64(seconds, rate) {
  rate = rate || 8000;
  const n = Math.floor(seconds * rate);
  const buf = Buffer.alloc(44 + n * 2);
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVE', 8);
  buf.write('fmt ', 12); buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22);
  buf.writeUInt32LE(rate, 24); buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34);
  buf.write('data', 36); buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(Math.sin(i / 9) * 1500), 44 + i * 2);
  return buf.toString('base64');
}
function mockListeningFetch() {
  window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
  window.__qaOrigFetch = window.fetch.bind(window);
  window.fetch = function (url, opts) {
    const u = String(url || '');
    if (u.indexOf('/api/listening/') === 0) {
      const body = u.indexOf('/api/listening/start') === 0 ? '{"ok":true,"id":"qa-live"}' : '{"ok":true}';
      return Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return window.__qaOrigFetch(url, opts);
  };
}
async function main() {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_skip_qa' });
  const { ev } = c;
  const wav = testWavB64(6);
  const loaded = await c.load('light');
  check('page loaded with voice on', loaded);
  const before = await ev("(() => ({ state, skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, reasonDisplay: getComputedStyle(document.getElementById('reasonBtn')).display, dockHidden: document.getElementById('voiceDock').hidden }))()");
  check('before speaking Skip is hidden and Reason is shown', before.state === 'idle' && before.skipDisplay === 'none' && before.reasonDisplay !== 'none' && before.dockHidden === true, JSON.stringify(before));
  await ev(`(() => {
    const reveal = addAssistant('A long spoken answer for skip testing.', null, 'auto', null, null, null, {});
    setState('thinking');
    window.__skipPlay = playAnswer('${wav}', reveal, 1);
  })()`);
  await c.waitFor("state === 'speaking'", 3000);
  await sleep(300);
  const speak = await ev("(() => ({ state, skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, skipVisible: !!(document.getElementById('voiceSkipBtn').offsetWidth), reasonDisplay: getComputedStyle(document.getElementById('reasonBtn')).display, dockHidden: document.getElementById('voiceDock').hidden, audioPaused: audioEl.paused, dur: audioEl.duration }))()");
  check('while speaking Skip is visible, Reason hidden, dock shown', speak.state === 'speaking' && speak.skipDisplay !== 'none' && speak.skipVisible && speak.reasonDisplay === 'none' && speak.dockHidden === false && speak.audioPaused === false && speak.dur > 5, JSON.stringify(speak));
  await ev("document.getElementById('voiceSkipBtn').click()");
  await c.waitFor("state === 'idle'", 2000);
  await sleep(200);
  const after = await ev("(() => { const row = document.querySelector('#thread .msg.ai:last-child'); return { state, skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, reasonDisplay: getComputedStyle(document.getElementById('reasonBtn')).display, dockHidden: document.getElementById('voiceDock').hidden, audioPaused: audioEl.paused, revealDone: !!(row && row.querySelector('.ai-text') && row.querySelector('.ai-text').textContent.includes('skip testing')), actionsReady: !!(row && row.querySelector('.reply-actions') && !row.querySelector('.reply-actions').classList.contains('reveal-gate')), playing: !!(window.ZivoListen && ZivoListen.state().playing), errors: document.querySelectorAll('.error').length }; })()");
  check('chat Skip stops audio and returns to idle with full text and actions', after.state === 'idle' && after.skipDisplay === 'none' && after.reasonDisplay !== 'none' && after.dockHidden === true && after.audioPaused === true && after.revealDone && after.actionsReady && !after.playing && after.errors === 0, JSON.stringify(after));
  // Voice mode: Skip sits in the pill, dock orb skip keeps the voice workspace open.
  await ev(`(() => {
    enterVoiceMode(); setState('thinking');
    const reveal = addAssistant('Voice mode answer for skip testing.', null, 'auto', null, null, null, {});
    window.__skipPlay2 = playAnswer('${wav}', reveal, 1);
  })()`);
  await c.waitFor("state === 'speaking' && voiceMode", 3000);
  await sleep(250);
  const vspeak = await ev("(() => ({ state, voiceMode, voiceOpen: document.body.classList.contains('voice-open'), skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, skipVisible: !!(document.getElementById('voiceSkipBtn').offsetWidth), reasonDisplay: getComputedStyle(document.getElementById('reasonBtn')).display, sendDisplay: getComputedStyle(document.getElementById('sendBtn')).display, micDisplay: getComputedStyle(document.getElementById('voiceMicBtn')).display, endDisplay: getComputedStyle(document.getElementById('voiceEndBtn')).display, orbSlotHidden: document.getElementById('voiceOrbSlot').hidden, audioPaused: audioEl.paused, docW: document.documentElement.scrollWidth, vw: innerWidth }))()");
  check('voice mode speaking shows Skip and mic/end, no overflow', vspeak.state === 'speaking' && vspeak.voiceOpen && vspeak.skipDisplay !== 'none' && vspeak.skipVisible && vspeak.reasonDisplay === 'none' && vspeak.sendDisplay === 'none' && vspeak.micDisplay !== 'none' && vspeak.endDisplay !== 'none' && vspeak.orbSlotHidden === false && vspeak.audioPaused === false && vspeak.docW <= vspeak.vw + 1, JSON.stringify(vspeak));
  await ev("document.getElementById('dockOrbBtn').click()");
  await c.waitFor("state === 'idle'", 2000);
  await sleep(200);
  const vafter = await ev("(() => ({ state, voiceMode, voiceOpen: document.body.classList.contains('voice-open'), skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, audioPaused: audioEl.paused, hint: document.getElementById('hint').textContent, orbInSlot: document.getElementById('voiceOrbSlot').contains(document.getElementById('waveBtn')), errors: document.querySelectorAll('.error').length }))()");
  check('voice dock orb Skip stops audio, stays in voice mode idle', vafter.state === 'idle' && vafter.voiceMode && vafter.voiceOpen && vafter.skipDisplay === 'none' && vafter.audioPaused === true && vafter.orbInSlot && vafter.errors === 0, JSON.stringify(vafter));
  // Hands-free: skipping starts listening again automatically.
  await ev("(() => { performExitVoiceMode({ silent: true }); setHandsFree(true, { silent: true }); enterVoiceMode(); setState('thinking'); const reveal = addAssistant('Hands-free skip answer.', null, 'auto', null, null, null, {}); window.__skipPlay3 = playAnswer('" + wav + "', reveal, 1); })()");
  await ev("(" + mockListeningFetch.toString() + ")()");
  await c.waitFor("state === 'speaking' && voiceMode", 3000);
  await sleep(200);
  await ev("document.getElementById('voiceSkipBtn').click()");
  const reListen = await c.waitFor("state === 'listening' && voiceMode", 2500);
  check('hands-free Skip resumes listening automatically', reListen);
  const hf = await ev("(() => ({ state, voiceMode, mediaActive: !!(media && media.getAudioTracks && media.getAudioTracks().length), audioPaused: audioEl.paused }))()");
  check('hands-free state listening with mic live', hf.state === 'listening' && hf.voiceMode && hf.mediaActive && hf.audioPaused === true, JSON.stringify(hf));
  await ev("(() => { const b = document.getElementById('voiceEndBtn'); if (b) b.click(); setHandsFree(false, { silent: true }); })()");
  await c.waitFor("state === 'idle'", 3000);
  // Mobile 390 px: Skip fits inside the composer with no horizontal overflow.
  await c.viewport(390, 844, true, 3);
  await c.load('light');
  await ev(`(() => {
    const reveal = addAssistant('Mobile skip answer for testing.', null, 'auto', null, null, null, {});
    setState('thinking');
    window.__skipPlay4 = playAnswer('${wav}', reveal, 1);
  })()`);
  await c.waitFor("state === 'speaking'", 3000);
  await sleep(200);
  const mob = await ev("(() => { const r = document.getElementById('voiceSkipBtn').getBoundingClientRect(); const box = document.querySelector('.composer').getBoundingClientRect(); return { skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, skipW: Math.round(r.width), skipRight: Math.round(r.right), compRight: Math.round(box.right), docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('mobile Skip fits the composer without overflow', mob.skipDisplay !== 'none' && mob.skipW > 40 && mob.skipRight <= mob.compRight + 1 && mob.docW <= mob.vw + 1, JSON.stringify(mob));
  await ev("document.getElementById('voiceSkipBtn').click()");
  await c.waitFor("state === 'idle'", 2000);
  // Dark appearance: theme-aware Skip pill.
  await c.viewport(1440, 900, false, 1);
  await c.load('dark');
  await ev(`(() => {
    const reveal = addAssistant('Dark mode skip answer.', null, 'auto', null, null, null, {});
    setState('thinking');
    window.__skipPlay5 = playAnswer('${wav}', reveal, 1);
  })()`);
  await c.waitFor("state === 'speaking'", 3000);
  await sleep(200);
  const dark = await ev("(() => { const el = document.getElementById('voiceSkipBtn'); const cs = getComputedStyle(el); return { display: cs.display, bg: cs.backgroundColor, color: cs.color, border: cs.borderTopColor, visible: !!el.offsetWidth }; })()");
  check('dark Skip uses tuned dark colors', dark.display !== 'none' && dark.visible && dark.bg === 'rgb(23, 43, 73)' && dark.color === 'rgb(215, 232, 255)' && dark.border === 'rgb(51, 87, 143)', JSON.stringify(dark));
  await ev("document.getElementById('voiceSkipBtn').click()");
  await c.waitFor("state === 'idle'", 2000);
  // Listen bar playback: the same composer Skip pill stops voice replies read via Listen.
  await c.load('light');
  await ev(`(() => {
    window.__qaTtsCalls = 0;
    const prev = window.fetch.bind(window);
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/tts') === 0) {
        window.__qaTtsCalls++;
        const body = { ok: true, audio_b64: '${wav}', segments: [{ text: 'Listen skip test.', start: 0, end: 6 }], audio_sec: 6, text: 'Listen skip test.', speed: 1 };
        return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return prev(url, opts);
    };
  })()`);
  await ev("(() => { ZivoListen.playReply({ messageId: null, text: 'Listen skip test answer.', title: 'QA Listen' }); })()");
  await c.waitFor("ZivoListen.state().playing", 4000);
  await sleep(200);
  const listenPlay = await ev("(() => { const el = document.getElementById('voiceSkipBtn'); const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); const st = ZivoListen.state(); return { voicePlaying: document.body.classList.contains('voice-playing'), skipDisplay: getComputedStyle(el).display, skipVisible: !!el.offsetWidth, reasonDisplay: getComputedStyle(document.getElementById('reasonBtn')).display, barVisible: st.visible, playing: st.playing, hit: hit ? (hit.className || hit.id || hit.tagName) : '', x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()");
  check('Listen playback shows the composer Skip pill and hides Reason', listenPlay.voicePlaying && listenPlay.skipDisplay !== 'none' && listenPlay.skipVisible && listenPlay.reasonDisplay === 'none' && listenPlay.barVisible && listenPlay.playing, JSON.stringify(listenPlay));
  await c.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: listenPlay.x, y: listenPlay.y, button: 'left', buttons: 1, clickCount: 1 });
  await c.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: listenPlay.x, y: listenPlay.y, button: 'left', buttons: 0, clickCount: 1 });
  await c.waitFor("!ZivoListen.state().visible && !document.body.classList.contains('voice-playing')", 3000);
  await sleep(150);
  const listenAfter = await ev("(() => ({ voicePlaying: document.body.classList.contains('voice-playing'), skipDisplay: getComputedStyle(document.getElementById('voiceSkipBtn')).display, barVisible: ZivoListen.state().visible, playing: ZivoListen.state().playing, ttsCalls: window.__qaTtsCalls, listenPaused: listenAudio.paused }))()");
  check('Skip stops Listen playback and hides the bar', !listenAfter.voicePlaying && listenAfter.skipDisplay === 'none' && !listenAfter.barVisible && !listenAfter.playing && listenAfter.ttsCalls === 1 && listenAfter.listenPaused, JSON.stringify(listenAfter));
  // Listen queue: Skip stops the whole ongoing voice rather than hiding in the queue.
  await ev("(() => { window.__qaTtsCalls = 0; ZivoListen.playReply({ messageId: null, text: 'First queued answer.', title: 'QA' }); ZivoListen.enqueue({ messageId: null, text: 'Second queued answer.', title: 'QA' }, { play: false }); })()");
  await c.waitFor("ZivoListen.state().playing && ZivoListen.state().count === 2", 4000);
  await sleep(150);
  await ev("document.getElementById('voiceSkipBtn').click()");
  await c.waitFor("!ZivoListen.state().visible && !document.body.classList.contains('voice-playing')", 3000);
  const queueAfter = await ev("({ visible: ZivoListen.state().visible, count: ZivoListen.state().count, playing: ZivoListen.state().playing, ttsCalls: window.__qaTtsCalls, voicePlaying: document.body.classList.contains('voice-playing') })");
  check('Skip closes a multi-item Listen queue without auto-playing the next answer', !queueAfter.visible && queueAfter.count === 0 && !queueAfter.playing && queueAfter.ttsCalls === 1 && !queueAfter.voicePlaying, JSON.stringify(queueAfter));

  // Confidence chips stay editable after a quiz has been answered (history and live) and persist.
  const saturnQuiz = JSON.stringify({ question: 'Which statement about Saturn is correct?', options: ['It is the largest planet in the Solar System', 'It is the second largest planet, a gas giant whose average density is less than water', 'Saturns rings are solid sheets of rock', 'Saturn has no moons'], answer: 1, explanation: 'Saturn is the second largest planet and a gas giant.' });
  await c.load('light');
  await ev(`(() => {
    window.__qaConfReqs = [];
    window.__qaConfFail = false;
    const prev = window.fetch.bind(window);
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/quiz_answer') === 0) {
        window.__qaConfReqs.push(Object.assign({ path: 'answer' }, JSON.parse(opts.body)));
        return Promise.resolve(new Response('{"ok":true}', { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/api/quiz_confidence') === 0) {
        window.__qaConfReqs.push(Object.assign({ path: 'confidence' }, JSON.parse(opts.body)));
        if (window.__qaConfFail) return Promise.resolve(new Response('{"ok":false,"error":"nope"}', { status: 500, headers: { 'Content-Type': 'application/json' } }));
        return Promise.resolve(new Response('{"ok":true}', { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return prev(url, opts);
    };
  })()`);
  await ev(`(() => {
    addAssistant('Saturn is the second largest planet.', null, 'auto', ${saturnQuiz}, null, null, { history: true, messageId: 4321, sessionId: 'qa-conf-sess', quizAnswer: 1, quizConfidence: null });
    setState('idle');
  })()`);
  await sleep(150);
  const hq0 = await ev("(() => { const q = document.querySelector('#thread .quiz'); const chips = [...q.querySelectorAll('.conf-chip')]; return { answered: q.classList.contains('answered'), chosen: q.dataset.chosen, disabled: chips.some(c => c.disabled), pressed: chips.filter(c => c.getAttribute('aria-pressed') === 'true').length, optionsDisabled: [...q.querySelectorAll('.quiz-option')].every(b => b.disabled) }; })()");
  check('answered history quiz keeps confidence chips interactive', hq0.answered && hq0.chosen === '1' && !hq0.disabled && hq0.pressed === 0 && hq0.optionsDisabled, JSON.stringify(hq0));
  await ev("document.querySelector('#thread .quiz .conf-chip[data-confidence=sure]').click()");
  await sleep(300);
  const hq1 = await ev("(() => { const q = document.querySelector('#thread .quiz'); const sure = q.querySelector('.conf-chip[data-confidence=sure]'); return { on: sure.classList.contains('is-on'), pressed: sure.getAttribute('aria-pressed'), disabled: sure.disabled, reqs: window.__qaConfReqs.slice(), toast: document.getElementById('toast').textContent }; })()");
  check('Sure after answering selects and persists confidence via /api/quiz_confidence', hq1.on && hq1.pressed === 'true' && !hq1.disabled && hq1.reqs.length === 1 && hq1.reqs[0].path === 'confidence' && hq1.reqs[0].confidence === 'sure' && hq1.reqs[0].message_id === 4321 && hq1.reqs[0].session_id === 'qa-conf-sess' && hq1.toast === 'Confidence saved.', JSON.stringify(hq1));
  await ev("document.querySelector('#thread .quiz .conf-chip[data-confidence=sure]').click()");
  await sleep(300);
  const hq2 = await ev("(() => { const sure = document.querySelector('#thread .quiz .conf-chip[data-confidence=sure]'); return { on: sure.classList.contains('is-on'), req: window.__qaConfReqs[window.__qaConfReqs.length - 1], toast: document.getElementById('toast').textContent }; })()");
  check('toggling confidence off clears it via /api/quiz_confidence', !hq2.on && hq2.req.path === 'confidence' && hq2.req.confidence === null && hq2.toast === 'Confidence cleared.', JSON.stringify(hq2));
  await ev("window.__qaConfFail = true");
  await ev("document.querySelector('#thread .quiz .conf-chip[data-confidence=unsure]').click()");
  await sleep(300);
  const hq3 = await ev("(() => { const unsure = document.querySelector('#thread .quiz .conf-chip[data-confidence=unsure]'); return { on: unsure.classList.contains('is-on'), pressed: unsure.getAttribute('aria-pressed'), toast: document.getElementById('toast').textContent }; })()");
  await ev("window.__qaConfFail = false");
  check('failed confidence save reverts the chip and explains the error', !hq3.on && hq3.pressed === 'false' && hq3.toast === 'Could not save confidence. Try again.', JSON.stringify(hq3));
  // Live quiz: confidence chosen before answering rides with /api/quiz_answer; changes after answering persist.
  await ev("window.__qaConfReqs = []");
  await ev(`(() => {
    addAssistant('Live Saturn check.', null, 'auto', ${saturnQuiz}, null, null, { messageId: 4322, sessionId: 'qa-conf-sess' });
    setState('idle');
    document.querySelector('#thread .msg.ai:last-child .conf-chip[data-confidence=sure]').click();
  })()`);
  await sleep(120);
  const live0 = await ev("({ reqs: window.__qaConfReqs.length, on: document.querySelector('#thread .msg.ai:last-child .conf-chip[data-confidence=sure]').classList.contains('is-on') })");
  check('pre-answer confidence is selected locally without a network save', live0.reqs === 0 && live0.on, JSON.stringify(live0));
  await ev("document.querySelectorAll('#thread .msg.ai:last-child .quiz-option')[1].click()");
  await sleep(250);
  await ev("document.querySelector('#thread .msg.ai:last-child .conf-chip[data-confidence=unsure]').click()");
  await sleep(300);
  const live1 = await ev("(() => { const reqs = window.__qaConfReqs.slice(); const unsure = document.querySelector('#thread .msg.ai:last-child .conf-chip[data-confidence=unsure]'); return { reqs, on: unsure.classList.contains('is-on'), answered: document.querySelector('#thread .msg.ai:last-child .quiz').classList.contains('answered'), anyDisabled: [...document.querySelectorAll('#thread .msg.ai:last-child .conf-chip')].some(c => c.disabled) }; })()");
  check('live quiz sends confidence with the answer and saves later changes', live1.answered && live1.on && !live1.anyDisabled && live1.reqs.length === 2 && live1.reqs[0].path === 'answer' && live1.reqs[0].confidence === 'sure' && live1.reqs[0].answer === 1 && live1.reqs[1].path === 'confidence' && live1.reqs[1].confidence === 'unsure', JSON.stringify(live1));
  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  check('no failed network requests', c.netFail.length === 0, c.netFail.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA FATAL', e); process.exit(2); });
