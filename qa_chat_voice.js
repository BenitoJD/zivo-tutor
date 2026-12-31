#!/usr/bin/env node
/* On-device voice dictation QA for the Ask Zivo MCQ coach chat.
 * Covers: mic button visibility and on-device wiring, live streaming text into
 * the coach composer, Send/Enter while dictating, Escape cancel, local blob
 * fallback, microphone error notice, no server ASR calls, and Light/Dark desktop
 * plus 390px mobile sheet layout. Uses mocked TinyASR/MediaRecorder and a mocked
 * /api/prep/coach response so no LLM or Postgres fixtures are needed.
 * Requires Zivo on ZIVO_URL and Chrome CDP on CDP_URL. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_chat_voice_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + String(detail).slice(0, 220) : '')); }
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1000) : '')); console.log('FAIL  ' + name + '  ' + String(detail || '').slice(0, 1200)); }
}

function mockSource() {
  return `(() => {
    if (window.__cvOrigFetch) return true;
    window.__cvOrigFetch = window.fetch.bind(window);
    window.__cvCalls = [];
    window.__asrServerCalls = 0;
    window.fetch = function (url, opts) {
      var u = String(url || '');
      if (u.indexOf('/api/prep/coach') === 0) {
        var body = {};
        try { body = JSON.parse((opts && opts.body) || '{}'); } catch (e) {}
        window.__cvCalls.push({ u: u, msg: body.message });
        return Promise.resolve(new Response(JSON.stringify({ ok: true, reply: 'Mock coach reply for: ' + (body.message || '') }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/api/asr') === 0 || u.indexOf('/api/listening') === 0) window.__asrServerCalls++;
      return window.__cvOrigFetch.apply(this, arguments);
    };
    navigator.mediaDevices = navigator.mediaDevices || {};
    window.__tracksStopped = 0;
    navigator.mediaDevices.getUserMedia = function () {
      var track = { stop: function () { window.__tracksStopped++; } };
      return Promise.resolve({ getTracks: function () { return [track]; } });
    };
    window.ZivoTinyASR = window.ZivoTinyASR || {};
    window.__liveStarts = 0;
    window.__liveLang = '';
    window.__liveFinalText = 'What is photosynthesis?';
    window.ZivoTinyASR.startLive = function (lang, opts) {
      window.__liveStarts++;
      window.__liveLang = lang;
      var finished = false;
      var timers = [];
      function later(fn, ms) { timers.push(setTimeout(function () { if (!finished) fn(); }, ms)); }
      later(function () { if (opts.onUpdate) opts.onUpdate({ committed: 'What', tentative: 'is' }); }, 100);
      later(function () { if (opts.onUpdate) opts.onUpdate({ committed: window.__liveFinalText, tentative: '' }); }, 420);
      return Promise.resolve({
        closed: false, _ended: false,
        push: function () {},
        cancel: function () { finished = true; timers.forEach(clearTimeout); },
        finish: function () {
          finished = true; timers.forEach(clearTimeout);
          return Promise.resolve({ ok: true, text: window.__liveFinalText, audio_sec: 2.1 });
        }
      });
    };
    return true;
  })()`;
}

(async () => {
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  const { ev, waitFor } = c;
  try {
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.viewport(1440, 900, false, 1);
    await c.send('Page.navigate', { url: c.APP + '/mcq/?qa=chat_voice' });
    await waitFor("document.readyState === 'complete' && typeof ZivoMcqCoach === 'object' && !!document.getElementById('coachMicBtn')", 12000);
    await ev("localStorage.setItem('zivo-theme', 'light'); localStorage.setItem('zivo-mcq-coach', 'open'); localStorage.removeItem('zivo-mcq-coach-threads'); true");
    await c.send('Page.navigate', { url: c.APP + '/mcq/?qa=chat_voice_1' });
    const loaded = await waitFor("document.readyState === 'complete' && typeof ZivoMcqCoach === 'object' && typeof ZivoTinyASR === 'object' && !!document.getElementById('coachMicBtn') && document.body.classList.contains('mcq-chat-open')", 12000);
    await sleep(700);
    check('MCQ coach chat loads with TinyASR client and the mic button wired', loaded);

    // ── 1. Composer mic layout and defaults ─────────────────────────────
    const home = await ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const mic = document.getElementById('coachMicBtn');
      const send = document.getElementById('coachSendBtn');
      const status = document.getElementById('coachMicLive');
      const input = document.getElementById('coachInput');
      const comp = document.querySelector('.coach-compose').getBoundingClientRect();
      const mr = mic.getBoundingClientRect(), sr = send.getBoundingClientRect(), ir = input.getBoundingClientRect();
      return {
        micVis: vis(mic), sendVis: vis(send), statusHidden: status.hidden, statusVis: vis(status),
        pressed: mic.getAttribute('aria-pressed'), label: mic.getAttribute('aria-label'), title: mic.title,
        type: mic.getAttribute('type'), keyhintHidden: document.querySelector('.coach-keyhint').hidden,
        placeholder: input.placeholder, readOnly: input.readOnly,
        comp: { l: Math.round(comp.left), r: Math.round(comp.right), t: Math.round(comp.top), b: Math.round(comp.bottom) },
        mr: { l: Math.round(mr.left), r: Math.round(mr.right), t: Math.round(mr.top), b: Math.round(mr.bottom), w: Math.round(mr.width), h: Math.round(mr.height) },
        sr: { l: Math.round(sr.left), r: Math.round(sr.right), t: Math.round(sr.top), b: Math.round(sr.bottom), w: Math.round(sr.width), h: Math.round(sr.height) },
        ir: { l: Math.round(ir.left), r: Math.round(ir.right), b: Math.round(ir.bottom) },
        sendLabel: send.getAttribute('aria-label'), sendDisabled: send.disabled,
        state: ZivoMcqCoach.state().voice, sw: document.documentElement.scrollWidth, iw: innerWidth
      };
    })()`);
    check('composer shows an enabled in-style mic button beside Send and a hidden live status strip',
      home.micVis && home.sendVis && home.statusHidden && !home.statusVis && home.pressed === 'false' &&
      home.label === 'Speak your question' && /Tap to speak/.test(home.title || '') && home.type === 'button' &&
      !home.keyhintHidden && home.placeholder === 'Ask me about exams or this desk' && !home.readOnly &&
      home.mr.l >= home.comp.l && home.mr.r <= home.sr.l + 1 && home.sr.r <= home.comp.r && home.sr.r <= home.ir.r &&
      home.mr.b <= home.comp.b && home.mr.r <= home.ir.r + 24 &&
      Math.abs(home.mr.w - home.sr.w) <= 2 && home.mr.w >= 32 && home.mr.w <= 40 && home.sendDisabled &&
      home.state.available && !home.state.active && home.sw <= home.iw + 1,
      JSON.stringify(home));
    await c.shot('01_coach_mic_idle_light');

    // ── 2. Live on-device dictation streams partials into the composer ──
    await ev(mockSource());
    await ev("document.getElementById('coachMicBtn').click(); true");
    const partial = await waitFor("document.getElementById('coachInput').value === 'What is'", 3000);
    const live = await ev(`(() => {
      const mic = document.getElementById('coachMicBtn');
      const status = document.getElementById('coachMicLive');
      const input = document.getElementById('coachInput');
      const send = document.getElementById('coachSendBtn');
      return {
        value: input.value, pressed: mic.getAttribute('aria-pressed'), micLabel: mic.getAttribute('aria-label'),
        readOnly: input.readOnly, placeholder: input.placeholder, statusHidden: status.hidden,
        statusText: status.textContent.replace(/\\s+/g, ' ').trim(), statusTone: status.className,
        keyhintHidden: document.querySelector('.coach-keyhint').hidden,
        sendDisabled: send.disabled, sendLabel: send.getAttribute('aria-label'), sendTitle: send.title,
        state: ZivoMcqCoach.state().voice, lang: window.__liveLang, starts: window.__liveStarts,
        tracksStopped: window.__tracksStopped, asrCalls: window.__asrServerCalls
      };
    })()`);
    check('clicking the mic starts local live transcription, streams partial text and switches Send to finish-and-send',
      partial && live.pressed === 'true' && live.value === 'What is' && live.readOnly &&
      /Listening/.test(live.placeholder) && !live.statusHidden && /Listening on this device/.test(live.statusText) &&
      live.keyhintHidden && !live.sendDisabled && /Finish dictation and send/i.test(live.sendLabel) &&
      live.state.listening && live.lang === 'en' && live.starts === 1 && live.tracksStopped === 0 && live.asrCalls === 0,
      JSON.stringify(live));
    await c.shot('02_coach_mic_listening_light');

    const finalPartial = await waitFor("document.getElementById('coachInput').value === 'What is photosynthesis?'", 3000);
    await ev("document.getElementById('coachMicBtn').click(); true");
    const done = await waitFor("document.getElementById('coachInput').value === 'What is photosynthesis?' && document.getElementById('coachMicBtn').getAttribute('aria-pressed') === 'false' && document.getElementById('coachMicLive').hidden", 5000);
    const stopped = await ev(`(() => {
      const mic = document.getElementById('coachMicBtn');
      const input = document.getElementById('coachInput');
      const send = document.getElementById('coachSendBtn');
      return {
        value: input.value, pressed: mic.getAttribute('aria-pressed'), label: mic.getAttribute('aria-label'),
        readOnly: input.readOnly, placeholder: input.placeholder, statusHidden: document.getElementById('coachMicLive').hidden,
        keyhintHidden: document.querySelector('.coach-keyhint').hidden, runLabel: document.getElementById('coachMicLive').closest('form').className,
        sendLabel: send.getAttribute('aria-label'), sendDisabled: send.disabled, state: ZivoMcqCoach.state().voice,
        tracksStopped: window.__tracksStopped, asrCalls: window.__asrServerCalls, api: window.__cvCalls.length
      };
    })()`);
    check('tapping the mic again stops recording, keeps the final transcript in the composer and makes no server ASR call',
      finalPartial && done && stopped.value === 'What is photosynthesis?' && stopped.pressed === 'false' &&
      stopped.label === 'Speak your question' && !stopped.readOnly && stopped.placeholder === 'Ask me about exams or this desk' &&
      stopped.statusHidden && !stopped.keyhintHidden && stopped.sendLabel === 'Send message' && !stopped.sendDisabled &&
      !stopped.state.active && stopped.tracksStopped >= 1 && stopped.asrCalls === 0 && stopped.api === 0,
      JSON.stringify(stopped));

    // ── 3. Send while dictating finishes dictation and sends once ───────
    await ev("(() => { const i = document.getElementById('coachInput'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
    await ev("document.getElementById('coachMicBtn').click(); true");
    await waitFor("document.getElementById('coachInput').value === 'What is photosynthesis?' && ZivoMcqCoach.state().voice.listening", 3000);
    await ev("document.getElementById('coachSendBtn').click(); true");
    const sent = await waitFor("window.__cvCalls.length === 1 && !ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 2", 5000);
    await sleep(250);
    const afterSend = await ev(`({
      calls: window.__cvCalls.slice(), input: document.getElementById('coachInput').value,
      state: ZivoMcqCoach.state(), micPressed: document.getElementById('coachMicBtn').getAttribute('aria-pressed'),
      micDisabled: document.getElementById('coachMicBtn').disabled, statusHidden: document.getElementById('coachMicLive').hidden,
      sendLabel: document.getElementById('coachSendBtn').getAttribute('aria-label'), placeholder: document.getElementById('coachInput').placeholder,
      userBubble: (document.querySelector('#coachThread .coach-msg.is-user .coach-bubble') || {}).textContent || '',
      botBodies: document.querySelectorAll('#coachThread .coach-bot-body').length, asrCalls: window.__asrServerCalls
    })`);
    check('clicking Send while speaking finishes dictation, sends the final transcript once and gets a coach reply',
      sent && afterSend.calls.length === 1 && afterSend.calls[0].msg === 'What is photosynthesis?' &&
      afterSend.state.messages[0].content === 'What is photosynthesis?' && afterSend.userBubble === 'What is photosynthesis?' &&
      afterSend.botBodies >= 1 && afterSend.input === '' && afterSend.micPressed === 'false' && !afterSend.micDisabled &&
      afterSend.statusHidden && afterSend.sendLabel === 'Send message' && afterSend.placeholder === 'Ask me about exams or this desk' &&
      afterSend.asrCalls === 0 && !afterSend.state.voice.active,
      JSON.stringify(afterSend));

    // ── 4. Enter while speaking also finishes and sends ────────────────
    await ev("window.__liveFinalText = 'Explain option B please.'; document.getElementById('coachMicBtn').click(); true");
    await waitFor("document.getElementById('coachInput').value === 'Explain option B please.' && ZivoMcqCoach.state().voice.listening", 3000);
    await ev("(() => { const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }); document.getElementById('coachInput').dispatchEvent(e); })()");
    const sentEnter = await waitFor("window.__cvCalls.length === 2 && !ZivoMcqCoach.state().pending", 5000);
    await sleep(200);
    const enterInfo = await ev("({ calls: window.__cvCalls.map(c => c.msg), input: document.getElementById('coachInput').value, voice: ZivoMcqCoach.state().voice, tabs: window.__asrServerCalls })");
    check('pressing Enter while speaking finishes dictation and sends the transcript once',
      sentEnter && enterInfo.calls[1] === 'Explain option B please.' && enterInfo.input === '' && !enterInfo.voice.active && enterInfo.tabs === 0,
      JSON.stringify(enterInfo));

    // ── 5. Escape cancels dictation, restores the draft and keeps chat open ──
    await ev("window.__liveFinalText = 'This should be discarded.'; (() => { const i = document.getElementById('coachInput'); i.value = 'Typed draft'; i.dispatchEvent(new Event('input', { bubbles: true })); })(); true");
    await ev("document.getElementById('coachMicBtn').click(); true");
    const midCancel = await waitFor("document.getElementById('coachInput').value === 'Typed draft This should be discarded.' && ZivoMcqCoach.state().voice.listening", 3000);
    const stoppedBefore = await ev("window.__tracksStopped");
    await ev("document.getElementById('coachInput').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); true");
    await sleep(250);
    const escaped = await ev(`({
      open: ZivoMcqCoach.state().open, value: document.getElementById('coachInput').value,
      pressed: document.getElementById('coachMicBtn').getAttribute('aria-pressed'), readOnly: document.getElementById('coachInput').readOnly,
      placeholder: document.getElementById('coachInput').placeholder, statusHidden: document.getElementById('coachMicLive').hidden,
      voice: ZivoMcqCoach.state().voice, tracksStopped: window.__tracksStopped, calls: window.__cvCalls.length
    })`);
    check('Escape cancels live dictation, restores the typed draft and leaves the chat open',
      midCancel && escaped.open && escaped.value === 'Typed draft' && escaped.pressed === 'false' && !escaped.readOnly &&
      escaped.placeholder === 'Ask me about exams or this desk' && escaped.statusHidden && !escaped.voice.active &&
      escaped.tracksStopped > stoppedBefore && escaped.calls === 2,
      JSON.stringify({ midCancel, escaped, stoppedBefore }));

    // ── 6. Local blob fallback when live streaming is unavailable ───────
    await ev(`(() => {
      (() => { const i = document.getElementById('coachInput'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); })();
      delete window.ZivoTinyASR.startLive;
      window.__blobCalls = 0;
      window.ZivoTinyASR.transcribeBlob = function (blob, lang) {
        window.__blobCalls++; window.__blobLang = lang;
        return Promise.resolve({ text: 'Fallback coach text', duration_sec: 1.2 });
      };
      window.MediaRecorder = function () { this.state = 'inactive'; this.mimeType = 'audio/webm'; this.ondataavailable = null; this.onstop = null; };
      window.MediaRecorder.isTypeSupported = function () { return true; };
      window.MediaRecorder.prototype.start = function () { this.state = 'recording'; };
      window.MediaRecorder.prototype.stop = function () {
        this.state = 'inactive';
        if (this.ondataavailable) this.ondataavailable({ data: new Blob(['fake-audio'], { type: 'audio/webm' }) });
        if (this.onstop) this.onstop();
      };
      return true;
    })()`);
    await ev("document.getElementById('coachMicBtn').click(); true");
    const blobOn = await waitFor("document.getElementById('coachMicBtn').getAttribute('aria-pressed') === 'true' && !document.getElementById('coachMicLive').hidden", 3000);
    const blobStart = await ev("({ pressed: document.getElementById('coachMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('coachInput').placeholder, status: document.getElementById('coachMicLive').textContent.replace(/\\s+/g, ' ').trim() })");
    await ev("document.getElementById('coachMicBtn').click(); true");
    const blobDone = await waitFor("document.getElementById('coachInput').value === 'Fallback coach text' && document.getElementById('coachMicBtn').getAttribute('aria-pressed') === 'false' && document.getElementById('coachMicLive').hidden", 5000);
    const blobAfter = await ev("({ value: document.getElementById('coachInput').value, pressed: document.getElementById('coachMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('coachInput').placeholder, readOnly: document.getElementById('coachInput').readOnly, blob: window.__blobCalls, lang: window.__blobLang, asr: window.__asrServerCalls, calls: window.__cvCalls.length, voice: ZivoMcqCoach.state().voice, sendLabel: document.getElementById('coachSendBtn').getAttribute('aria-label') })");
    check('mic falls back to local blob transcription when live streaming is unavailable',
      blobOn && blobStart.pressed === 'true' && /Listening/.test(blobStart.ph) && /Listening on this device/.test(blobStart.status) &&
      blobDone && blobAfter.value === 'Fallback coach text' && blobAfter.pressed === 'false' &&
      blobAfter.ph === 'Ask me about exams or this desk' && !blobAfter.readOnly && blobAfter.blob === 1 && blobAfter.lang === 'en' &&
      blobAfter.asr === 0 && blobAfter.calls === 2 && !blobAfter.voice.active && blobAfter.sendLabel === 'Send message',
      JSON.stringify({ blobStart, blobAfter, blobDone }));

    // ── 7. Microphone denied shows a calm notice and recovers ───────────
    await ev("navigator.mediaDevices.getUserMedia = function () { return Promise.reject(new Error('Permission denied')); }; document.getElementById('coachMicBtn').click(); true");
    const denyShown = await waitFor("!document.getElementById('coachMicLive').hidden && /Microphone unavailable: Permission denied/.test(document.getElementById('coachMicLive').textContent)", 2000);
    const denied = await ev("({ text: document.getElementById('coachMicLive').textContent.replace(/\\s+/g, ' ').trim(), notice: document.getElementById('coachMicLive').classList.contains('is-notice'), pressed: document.getElementById('coachMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('coachInput').placeholder, voice: ZivoMcqCoach.state().voice })");
    check('a denied microphone shows an inline notice without changing the draft or locking the composer',
      denyShown && /Microphone unavailable: Permission denied/.test(denied.text) && denied.notice &&
      denied.pressed === 'false' && denied.ph === 'Ask me about exams or this desk' && !denied.voice.active,
      JSON.stringify(denied));

    // ── 8. Dark desktop layout ──────────────────────────────────────────
    await ev("document.documentElement.dataset.theme = 'dark'; true");
    await sleep(250);
    await ev("localStorage.setItem('zivo-theme', 'dark'); true");
    const dark = await ev(`(() => {
      const mic = document.getElementById('coachMicBtn'); const send = document.getElementById('coachSendBtn');
      const r = mic.getBoundingClientRect(); const sr = send.getBoundingClientRect();
      return { mic: !!mic.offsetWidth, send: !!send.offsetWidth, micBg: getComputedStyle(mic).backgroundColor, r: { l: r.left, r: r.right, b: r.bottom }, sr: { l: sr.left, r: sr.right }, sw: document.documentElement.scrollWidth, iw: innerWidth, theme: document.documentElement.dataset.theme };
    })()`);
    check('dark desktop keeps the mic button visible in bounds with no horizontal overflow',
      dark.theme === 'dark' && dark.mic && dark.send && dark.r.l >= 0 && dark.r.r <= dark.iw && dark.r.r <= dark.sr.l + 1 && dark.sw <= dark.iw + 1,
      JSON.stringify(dark));
    await c.shot('03_coach_mic_dark');

    // ── 9. Mobile 390px sheet: mic + live status fit and work ───────────
    await c.viewport(390, 844, true, 2);
    await c.send('Page.navigate', { url: c.APP + '/mcq/?qa=chat_voice_mobile' });
    await waitFor("document.readyState === 'complete' && typeof ZivoMcqCoach === 'object' && !!document.getElementById('coachMicBtn')", 12000);
    await ev("localStorage.setItem('zivo-theme', 'light'); localStorage.setItem('zivo-mcq-coach', 'open'); localStorage.removeItem('zivo-mcq-coach-threads'); true");
    await c.send('Page.reload');
    await waitFor("document.readyState === 'complete' && typeof ZivoMcqCoach === 'object' && !!document.getElementById('coachMicBtn') && document.body.classList.contains('mcq-chat-open')", 12000);
    await sleep(600);
    await ev(mockSource());
    await ev("document.getElementById('coachMicBtn').click(); true");
    await waitFor("document.getElementById('coachInput').value === 'What is photosynthesis?' && ZivoMcqCoach.state().voice.listening", 3000);
    await sleep(120);
    const mobile = await ev(`(() => {
      const mic = document.getElementById('coachMicBtn'), send = document.getElementById('coachSendBtn'), status = document.getElementById('coachMicLive');
      const mr = mic.getBoundingClientRect(), sr = send.getBoundingClientRect(), str = status.getBoundingClientRect();
      const comp = document.querySelector('.coach-compose').getBoundingClientRect();
      const input = document.getElementById('coachInput');
      return {
        open: ZivoMcqCoach.state().open, vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth,
        mic: { l: Math.round(mr.left), r: Math.round(mr.right), t: Math.round(mr.top), b: Math.round(mr.bottom), w: Math.round(mr.width), h: Math.round(mr.height) },
        send: { l: Math.round(sr.left), r: Math.round(sr.right), t: Math.round(sr.top), b: Math.round(sr.bottom), w: Math.round(sr.width), h: Math.round(sr.height) },
        status: { l: Math.round(str.left), r: Math.round(str.right), t: Math.round(str.top), b: Math.round(str.bottom), w: Math.round(str.width) },
        comp: { l: Math.round(comp.left), r: Math.round(comp.right), t: Math.round(comp.top), b: Math.round(comp.bottom) },
        value: input.value, pressed: mic.getAttribute('aria-pressed'), readOnly: input.readOnly,
        statusHidden: status.hidden, statusText: status.textContent.replace(/\\s+/g, ' ').trim(),
        sendLabel: send.getAttribute('aria-label'), voice: ZivoMcqCoach.state().voice
      };
    })()`);
    check('390px mobile sheet: dictation works and mic, status and Send fit inside the composer with no overflow',
      mobile.open && mobile.sw <= mobile.vw + 1 && mobile.pressed === 'true' && mobile.readOnly &&
      !mobile.statusHidden && /Listening on this device/.test(mobile.statusText) && mobile.value === 'What is photosynthesis?' &&
      /Finish dictation and send/.test(mobile.sendLabel || '') && mobile.voice.listening &&
      mobile.mic.l >= mobile.comp.l && mobile.mic.r <= mobile.send.l + 1 &&
      mobile.send.r <= mobile.comp.r + 1 && mobile.mic.b <= mobile.comp.b + 1 &&
      mobile.status.l >= mobile.comp.l && mobile.status.r <= mobile.mic.l + 1 &&
      mobile.mic.w >= 36 && mobile.mic.w <= 44 && mobile.mic.h >= 36 && mobile.mic.h <= 44,
      JSON.stringify(mobile));
    await c.shot('04_coach_mic_mobile_light');
    await ev("document.getElementById('coachMicBtn').click(); true");
    const mobileDone = await waitFor("document.getElementById('coachMicBtn').getAttribute('aria-pressed') === 'false' && document.getElementById('coachMicLive').hidden", 5000);
    check('390px mobile dictionary stop returns the composer to idle without overflow', mobileDone && (await ev("document.documentElement.scrollWidth <= innerWidth + 1 && document.getElementById('coachInput').value === 'What is photosynthesis?'")));

    check('no page exceptions or console errors', c.errors.length === 0 && c.consoleErrors.length === 0, JSON.stringify({ errors: c.errors, consoleErrors: c.consoleErrors }));
  } catch (err) {
    fail++;
    console.log('FAIL  unexpected exception: ' + String(err && err.stack || err).slice(0, 1600));
  }
  c.close();
  console.log('\n' + pass + ' passed, ' + fail + ' failed');
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exit(1); }
})();
