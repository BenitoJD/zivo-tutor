#!/usr/bin/env node
/* Browser QA for Listen read-aloud speed + synchronized highlight.
 * Verifies Listen starts with a short first sentence chunk (not the whole reply),
 * prefetches the next chunk while the current audio plays, highlights the active
 * word in sync (using server zivo.speech.v1 timing when present, weighted audio-time
 * fallback otherwise), keeps rich Markdown formatting/visibility, stops and restores
 * cleanly from the Listen toggle, the Stop pill, and auto Speak replies, and recovers
 * from a failed TTS. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_listen_highlight_qa';
fs.mkdirSync(OUT, { recursive: true });
let passed = 0, failed = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 1400)));
  if (ok) passed++; else { failed++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const REPLY = 'Ice floats because **water expands** when it freezes. In most liquids, cooling lets molecules pack closer and become denser. Water is different: its molecules form an open crystal lattice held by hydrogen bonds, so ice becomes about 9 percent less dense than liquid water. That open structure also explains why ice insulates the water below it.';
const REPLY_PLAIN = 'Photosynthesis turns light energy into chemical energy. Chloroplasts capture sunlight with chlorophyll. The plant then stores that energy in glucose molecules.';
function payload(question, reply) {
  return {
    ok: true, session_id: 'qa-listen-local', assistant_message_id: null, user_message_id: null,
    session_title: question, reply, quiz: null, diagram: null, diagram_job: null,
    audio_b64: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
    sources: [], blocks: [], review_items: [], tools_used: [], compactions: [], memory: null,
    speech_timing: null, speech_segments: null, speech_part: null, speech_more: false,
    answer_cache: { hit: false, stored: false }, tts_error: null, voice_speed: 1.0
  };
}

(async () => {
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-starter-dismissed-v1': '1', 'zivo-speak-replies': '0' });
    const ready = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsBuilt === "1" && typeof window.ZivoRich === "object" && typeof window.ZivoEta === "object"', 12000);
    await sleep(600);
    check('shell and rich renderer are ready for Listen QA', ready);

    await c.ev(`(() => {
      try { readinessState.data = { ready: true, subsystems: { pi_tutor: { ok: true } } }; } catch (e) {}
      window.ZivoEta.chatAsync = function (reqBody) {
        var q = String((reqBody && reqBody.text) || 'Why does ice float?');
        return Promise.resolve({ ok: true, status: 200, j: ${JSON.stringify(payload('Why does ice float?', REPLY))} });
      };
      window.ZivoClientTTS = { available: function () { return false; }, warmup: function () { return Promise.resolve(); } };
      window.__zsAudioInstances = [];
      window.__zsAudioDur = {};
      window.__zsAudioSeq = 0;
      window.Audio = function (src) {
        var self = this;
        var raw = String(src || '');
        var b64 = raw.indexOf(',') >= 0 ? raw.split(',').pop() : raw;
        this.src = raw;
        this._key = b64;
        this.currentTime = 0;
        this.duration = Number(window.__zsAudioDur[b64] || 4);
        this.paused = true;
        this.ended = false;
        this.onended = null;
        this.onerror = null;
        this.playbackRate = 1;
        this._tracked = b64.indexOf('FAKE') === 0;
        this.play = function () {
          self.paused = false;
          self.ended = false;
          if (self._tracked) window.__zsAudioPlaying = self;
          return Promise.resolve();
        };
        this.pause = function () { self.paused = true; };
        if (this._tracked) window.__zsAudioInstances.push(this);
      };
      window.__zsAdvance = function (sec) {
        var a = window.__zsAudioInstances[window.__zsAudioInstances.length - 1];
        if (!a) return null;
        a.currentTime = sec;
        return a.currentTime;
      };
      window.__zsEndAudio = function () {
        var a = window.__zsAudioInstances[window.__zsAudioInstances.length - 1];
        if (!a) return false;
        a.currentTime = a.duration;
        a.ended = true;
        a.paused = true;
        if (typeof a.onended === 'function') a.onended();
        return true;
      };
      window.__zsTtsCalls = [];
      window.__zsTtsMode = 'timing';
      window.__zsTtsFail = false;
      window.ZivoEta.ttsAsync = function (payload) {
        var text = String((payload && payload.text) || '');
        var call = { text: text, speed: (payload && payload.speed) || 1, at: performance.now() };
        window.__zsTtsCalls.push(call);
        if (window.__zsTtsFail) return Promise.resolve({ ok: false, status: 503, data: {} });
        var tokens = text.trim().split(/\\s+/).filter(Boolean);
        var data = { audio_b64: 'FAKE' + (++window.__zsAudioSeq), audio_sec: tokens.length * 0.5, speed: 1, timing: null };
        if (window.__zsTtsMode === 'timing') {
          var dur = tokens.length * 0.5;
          var words = tokens.map(function (w, k) { return { text: w, start: k * 0.5, end: k * 0.5 + 0.45 }; });
          data.timing = { schema: 'zivo.speech.v1', version: 1, duration: dur, speed: 1, words: words };
          window.__zsAudioDur[data.audio_b64] = dur;
        } else {
          window.__zsAudioDur[data.audio_b64] = Math.max(1.2, tokens.length * 0.34);
        }
        return Promise.resolve({ ok: true, status: 200, data: data });
      };
      return true;
    })()`);

    // Seed a rich Markdown reply through the normal composer.
    await c.ev(`(() => {
      const input = document.getElementById('input');
      input.value = 'Why does ice float?';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.getElementById('sendBtn').click();
      return true;
    })()`);
    const rowReady = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]')", 8000);
    await sleep(250);
    const before = await c.ev(`(() => {
      const tx = document.querySelector('#thread .msg.ai .ai-text');
      return { text: tx ? tx.textContent : '', strong: tx ? [...tx.querySelectorAll('strong')].map(s => s.textContent) : [] };
    })()`);
    check('rich tutor reply is ready with bold Markdown before Listen', rowReady && /Ice floats because water expands/.test(before.text) && before.strong.indexOf('water expands') >= 0, JSON.stringify(before));

    // ── 1. Listen starts with a short first chunk and highlights in sync ──
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]').click(); true");
    const started = await c.waitFor("window.__zsAudioInstances.length >= 1 && !!document.querySelector('#thread .msg.ai .ai-text.zs-reading .zs-read-active')", 3000);
    const first = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const tx = row.querySelector('.ai-text');
      const active = tx ? tx.querySelector('.zs-read-active') : null;
      const words = tx ? [...tx.querySelectorAll('.reveal-word')] : [];
      const spans = tx ? [...tx.querySelectorAll('.reveal-word')].filter(n => !n.classList.contains('zs-read-active')) : [];
      const strong = tx ? tx.querySelector('strong') : null;
      const strongWord = strong ? strong.querySelector('.reveal-word') : null;
      const btn = row.querySelector('[data-zs-action="listen"]');
      const stop = document.getElementById('zsStopSpeak');
      return {
        calls: window.__zsTtsCalls.slice(), audios: window.__zsAudioInstances.length,
        reading: tx.classList.contains('zs-reading'), active: active ? active.textContent : '',
        activeCount: tx.querySelectorAll('.zs-read-active').length, wordCount: words.length,
        hiddenWords: spans.filter(n => Number(getComputedStyle(n).opacity) < 0.99 || getComputedStyle(n).filter !== 'none').length,
        strong: strong ? strong.textContent : '', strongOpacity: strongWord ? Number(getComputedStyle(strongWord).opacity) : -1,
        text: tx.textContent, listenActive: btn.classList.contains('is-speaking'), stopVisible: !!(stop && !stop.hidden),
        playing: window.__zsAudioPlaying ? !window.__zsAudioPlaying.paused : false,
      };
    })()`);
    const fullPlain = 'Ice floats because water expands when it freezes. In most liquids, cooling lets molecules pack closer and become denser. Water is different: its molecules form an open crystal lattice held by hydrogen bonds, so ice becomes about 9 percent less dense than liquid water. That open structure also explains why ice insulates the water below it.';
    check('Listen speaks the first short sentence chunk instead of waiting for the full reply',
      started && first.calls.length >= 1 && first.calls[0].text === 'Ice floats because water expands when it freezes.' && first.calls[0].text.length < fullPlain.length * 0.25 && !/\*\*/.test(first.calls[0].text),
      JSON.stringify(first.calls));
    check('reading view shows every word (including bold) and starts with the first word highlighted',
      first.reading && first.active === 'Ice' && first.activeCount === 1 && first.wordCount > 40 && first.hiddenWords === 0 && first.strong === 'water expands' && first.strongOpacity === 1 && first.playing && first.listenActive && first.stopVisible,
      JSON.stringify({ reading: first.reading, active: first.active, activeCount: first.activeCount, wordCount: first.wordCount, hiddenWords: first.hiddenWords, strong: first.strong, strongOpacity: first.strongOpacity, playing: first.playing, listenActive: first.listenActive, stopVisible: first.stopVisible }));
    check('answer text content stays intact while wrapped for highlighting', first.text === before.text, JSON.stringify({ now: first.text.slice(0, 80), before: before.text.slice(0, 80) }));

    // Next sentence chunk is prefetched while the first chunk is still playing.
    const prefetched = await c.waitFor("window.__zsTtsCalls.length >= 2", 1500);
    const prefetchedState = await c.ev("({ calls: window.__zsTtsCalls.slice(), audios: window.__zsAudioInstances.length })");
    check('next sentence chunk is prefetched while the first audio is playing',
      prefetched && prefetchedState.calls.length >= 2 && /^In most liquids/.test(prefetchedState.calls[1].text) && prefetchedState.calls[1].text.length < fullPlain.length * 0.4 && prefetchedState.audios === 1,
      JSON.stringify({ calls: prefetchedState.calls.map(x => x.text), audios: prefetchedState.audios, keys: await c.ev('window.__zsAudioInstances.map(a => ({ key: a._key, dur: a.duration, paused: a.paused, ended: a.ended, ct: a.currentTime }))') }));

    // Server zivo.speech.v1 timing drives the word highlight exactly.
    await c.ev("window.__zsAdvance(1.2); true");
    const at12 = await c.waitFor("(document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent === 'because'", 1200);
    const firstTokens = first.calls[0].text.split(/\s+/);
    await c.ev("window.__zsAdvance(1.8); true");
    const at18 = await c.waitFor("(document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent === 'water'", 1200);
    await c.ev("window.__zsAdvance(2.3); true");
    const at23 = await c.waitFor("(document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent === 'expands'", 1200);
    const midState = await c.ev("({ active: (document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent || '', activeCount: document.querySelectorAll('#thread .msg.ai .zs-read-active').length })");
    check('active word highlight advances in sync with the spoken audio time (exact timing)',
      at12 && at18 && at23 && midState.active === firstTokens[4] && midState.activeCount === 1 && firstTokens[2] === 'because' && firstTokens[3] === 'water' && firstTokens[4] === 'expands',
      JSON.stringify({ at12, at18, at23, midState, firstTokens }));
    await c.shot('01-listen-highlight-light');

    // Finish first chunk -> next prefetched chunk begins immediately at its first word.
    await c.ev("window.__zsEndAudio(); true");
    const secondStarted = await c.waitFor("window.__zsAudioInstances.length >= 2 && (document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent === 'In'", 1500);
    const secondState = await c.ev("({ audios: window.__zsAudioInstances.length, active: (document.querySelector('#thread .msg.ai .zs-read-active') || {}).textContent || '', reading: document.querySelector('#thread .msg.ai .ai-text').classList.contains('zs-reading'), calls: window.__zsTtsCalls.length })");
    check('second sentence chunk begins at its first word after the first audio ends',
      secondStarted && secondState.audios === 2 && secondState.active === 'In' && secondState.reading && secondState.calls >= 3,
      JSON.stringify({ secondState, keys: await c.ev('window.__zsAudioInstances.map(a => ({ key: a._key, dur: a.duration, paused: a.paused, ended: a.ended, ct: a.currentTime }))'), texts: await c.ev('window.__zsTtsCalls.map(x => x.text)') }));

    // ── 2. Clicking the active Listen button stops and restores normal text ──
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]').click(); true");
    await sleep(150);
    const stopped = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai'); const tx = row.querySelector('.ai-text');
      const lastAudio = window.__zsAudioInstances[window.__zsAudioInstances.length - 1];
      const btn = row.querySelector('[data-zs-action="listen"]'); const stop = document.getElementById('zsStopSpeak');
      return { reading: tx.classList.contains('zs-reading'), reveal: tx.querySelectorAll('.reveal-word').length, active: document.querySelectorAll('.zs-read-active').length, text: tx.textContent, strong: tx.querySelector('strong') ? tx.querySelector('strong').textContent : '', boldWeight: tx.querySelector('strong') ? Number(getComputedStyle(tx.querySelector('strong')).fontWeight) : 0, btnActive: btn.classList.contains('is-speaking'), stopHidden: !!stop.hidden, paused: !!(lastAudio && lastAudio.paused) };
    })()`);
    check('clicking Listen again stops speaking and restores normal rich text',
      !stopped.reading && stopped.reveal === 0 && stopped.active === 0 && stopped.text === before.text && stopped.strong === 'water expands' && stopped.boldWeight >= 600 && !stopped.btnActive && stopped.stopHidden && stopped.paused,
      JSON.stringify(stopped));

    // ── 3. Stop speaking pill stops and restores; stale async work cannot resume ──
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]').click(); true");
    const restarted = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-read-active') && document.querySelectorAll('#thread .msg.ai .zs-reading').length === 1", 2500);
    const audioBeforeStop = await c.ev("window.__zsAudioInstances.length");
    await c.ev("document.getElementById('zsStopSpeak').click(); true");
    await sleep(400);
    const stopPill = await c.ev("({ reading: document.querySelectorAll('#thread .msg.ai .zs-reading').length, active: document.querySelectorAll('.zs-read-active').length, stopHidden: document.getElementById('zsStopSpeak').hidden, btnActive: document.querySelector('#thread .msg.ai [data-zs-action=\"listen\"]').classList.contains('is-speaking'), audios: window.__zsAudioInstances.length })");
    check('Stop speaking pill cancels playback and never resumes stale chunks',
      restarted && stopPill.reading === 0 && stopPill.active === 0 && stopPill.stopHidden && !stopPill.btnActive && stopPill.audios === audioBeforeStop,
      JSON.stringify({ restarted, audioBeforeStop, stopPill }));

    // ── 4. Weighted fallback timing (no server timing) still tracks audio time ──
    await c.ev("window.__zsTtsMode = 'plain'; window.__zsAudioPlaying = null; true");
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]').click(); true");
    const plainStarted = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-read-active') && window.__zsAudioInstances.length >= 1", 2500);
    await c.ev("window.__zsAdvance(2.5); true");
    await sleep(140);
    const fallback = await c.ev(`(() => {
      const tx = document.querySelector('#thread .msg.ai .ai-text');
      const words = [...tx.querySelectorAll('.reveal-word')];
      const active = tx.querySelector('.zs-read-active');
      return { active: active ? active.textContent : '', index: active ? words.indexOf(active) : -1, total: words.length };
    })()`);
    check('without server word timing, weighted audio-time highlight still advances through the sentence',
      plainStarted && fallback.index > 0 && fallback.index < fallback.total - 1 && fallback.active !== 'Ice',
      JSON.stringify(fallback));
    await c.ev("document.getElementById('zsStopSpeak').click(); true");
    await sleep(150);

    // ── 5. Failed TTS cleans up the reading view and resets the button ──
    await c.ev("window.__zsTtsMode = 'timing'; window.__zsTtsFail = true; true");
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"listen\"]').click(); true");
    const failed = await c.waitFor("!document.querySelector('#thread .msg.ai .ai-text.zs-reading') && !document.querySelector('#thread .msg.ai [data-zs-action=\"listen\"].is-speaking') && document.getElementById('zsStopSpeak').hidden", 2500);
    const failState = await c.ev("({ reading: document.querySelectorAll('#thread .msg.ai .zs-reading').length, reveal: document.querySelectorAll('#thread .msg.ai .reveal-word').length, text: document.querySelector('#thread .msg.ai .ai-text').textContent, active: document.querySelectorAll('.zs-read-active').length })");
    check('a failed Listen request restores the answer text and hides the speaking state',
      failed && failState.reading === 0 && failState.reveal === 0 && failState.text === before.text && failState.active === 0,
      JSON.stringify(failState));
    await c.ev("window.__zsTtsFail = false; true");

    // ── 6. Auto Speak replies uses the same chunking + highlight on a plain answer ──
    await c.ev(`(() => {
      window.__zsAutoCallStart = window.__zsTtsCalls.length;
      document.getElementById('zsSpeakBtn').click();
      window.addAssistant(${JSON.stringify(REPLY_PLAIN)}, null, 'high', null, null, null, { messageId: 0, sessionId: '', question: 'Explain photosynthesis', history: false, sources: [] });
      return true;
    })()`);
    const autoStarted = await c.waitFor("!!document.querySelector('#thread .msg.ai:last-child .ai-text.zs-reading .zs-read-active') && window.__zsAudioInstances.length >= 1", 3000);
    const autoState = await c.ev(`(() => {
      const rows = [...document.querySelectorAll('#thread .msg.ai')];
      const row = rows[rows.length - 1]; const tx = row ? row.querySelector('.ai-text') : null;
      const calls = window.__zsTtsCalls.slice(window.__zsAutoCallStart || 0);
      return { reading: !!(tx && tx.classList.contains('zs-reading')), active: tx && tx.querySelector('.zs-read-active') ? tx.querySelector('.zs-read-active').textContent : '', words: tx ? tx.querySelectorAll('.reveal-word').length : 0, firstCallText: calls.length ? calls[0].text : '', prefetched: calls.length > 1 ? calls[1].text : '', stopVisible: !document.getElementById('zsStopSpeak').hidden, earlierClean: document.querySelectorAll('#thread .msg.ai:not(:last-child) .zs-reading').length };
    })()`);
    check('auto Speak replies streams a short first chunk and highlights plain text too',
      autoStarted && autoState.reading && autoState.active === 'Photosynthesis' && autoState.words >= 15 && autoState.firstCallText === 'Photosynthesis turns light energy into chemical energy.' && /^Chloroplasts capture/.test(autoState.prefetched) && autoState.stopVisible && autoState.earlierClean === 0,
      JSON.stringify({ autoStarted, autoState }));
    await c.ev("document.getElementById('zsSpeakBtn').click(); true");
    await sleep(200);
    const autoStopped = await c.ev("({ reading: document.querySelectorAll('#thread .msg.ai .zs-reading').length, active: document.querySelectorAll('.zs-read-active').length, reveal: document.querySelectorAll('#thread .msg.ai:last-child .reveal-word').length, text: document.querySelector('#thread .msg.ai:last-child .ai-text').textContent, stopHidden: document.getElementById('zsStopSpeak').hidden })");
    check('turning Speak replies off stops auto speech and restores the plain text',
      autoStopped.reading === 0 && autoStopped.active === 0 && autoStopped.reveal === 0 && autoStopped.text === REPLY_PLAIN && autoStopped.stopHidden,
      JSON.stringify(autoStopped));

    check('no runtime exceptions across Listen + highlight QA', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    try { await c.ev("try{localStorage.removeItem('zivo-speak-replies')}catch(e){}; true"); } catch (e) {}
    c.close();
  }
  console.log(`LISTEN + HIGHLIGHT QA SUMMARY: ${passed}/${passed + failed} passed; screenshots=${OUT}`);
  if (failed) { console.log('Failures:'); failures.forEach(f => console.log(' - ' + f)); process.exit(1); }
})();
