#!/usr/bin/env node
/* Browser QA for real-time streaming Markdown and Send-while-dictating.
 * 1. Streams partial Markdown through the real doChat/onAnswer path and checks
 *    bold (including an unclosed trailing **bold) renders live before completion.
 * 2. Checks pressing Send (or Enter) while the composer mic/orb is streaming
 *    finishes the transcript and sends it once, resets the mic, and a second
 *    mic click can start the next spoken turn. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_stream_send_qa';
fs.mkdirSync(OUT, { recursive: true });
let passed = 0, failed = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 1400)));
  if (ok) passed++; else { failed++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const FINAL_REPLY = 'Sunlight scatters as **blue light** more strongly than red, so the sky looks **blue** during the day.';
const FINAL_PAYLOAD = {
  ok: true, session_id: 'qa-stream-local', assistant_message_id: null, user_message_id: null,
  session_title: 'Why is the sky blue?', reply: FINAL_REPLY, quiz: null, diagram: null, diagram_job: null,
  audio_b64: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
  sources: [], blocks: [], review_items: [], tools_used: [], compactions: [], memory: null,
  speech_timing: null, speech_segments: null, speech_part: null, speech_more: false,
  answer_cache: { hit: false, stored: false }, tts_error: null, voice_speed: 1.0
};

(async () => {
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-starter-dismissed-v1': '1', 'zivo-speak-replies': '0' });
    const ready = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsBuilt === "1" && typeof window.ZivoRich === "object" && typeof window.ZivoEta === "object"', 12000);
    await sleep(600);
    check('shell and rich renderer are ready', ready);

    // ── 1. Streaming Markdown renders bold live ───────────────────────
    await c.ev(`(() => {
      window.__zsStream = { handlers: null, resolve: null, req: null };
      try { readinessState.data = { ready: true, subsystems: { pi_tutor: { ok: true } } }; } catch (e) {}
      window.__zsOrigChatAsync = window.ZivoEta.chatAsync;
      window.ZivoEta.chatAsync = function (reqBody, handlers) {
        window.__zsStream.handlers = handlers; window.__zsStream.req = reqBody;
        return new Promise(function (resolve) { window.__zsStream.resolve = resolve; });
      };
      const input = document.getElementById('input');
      input.value = 'Explain why the sky is blue in simple terms.';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.getElementById('sendBtn').click();
      return true;
    })()`);
    const streamStarted = await c.waitFor('!!(window.__zsStream && window.__zsStream.handlers && window.__zsStream.resolve)', 4000);
    check('composer send enters the live streaming chat path', streamStarted, JSON.stringify(await c.ev('({ req: !!(window.__zsStream && window.__zsStream.req), input: document.getElementById("input").value })')));

    // First partial: an intentionally unclosed bold marker should already render bold.
    await c.ev("window.__zsStream.handlers.onAnswer({ text: 'Sunlight scatters as **blue' }); true");
    await sleep(120);
    const s1 = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai.streaming-answer');
      const tx = row ? row.querySelector('.ai-text') : null;
      const strongs = tx ? [...tx.querySelectorAll('strong')].map(s => ({ text: s.textContent, weight: Number(getComputedStyle(s).fontWeight) || 0 })) : [];
      return { row: !!row, text: tx ? tx.textContent : '', strongs, rawStars: tx ? tx.textContent.indexOf('**') >= 0 : true, streamingAttr: row ? row.dataset.streaming : '' };
    })()`);
    check('unclosed streaming **bold becomes bold immediately in the live row',
      s1.row && s1.text.indexOf('Sunlight scatters as blue') >= 0 && s1.rawStars === false && s1.strongs.length === 1 && s1.strongs[0].text === 'blue' && s1.strongs[0].weight >= 600 && s1.streamingAttr === 'true', JSON.stringify(s1));

    // Second partial: multiple closed bold spans plus normal prose.
    await c.ev("window.__zsStream.handlers.onAnswer({ text: 'Sunlight scatters as **blue light** more strongly than red, so the sky looks **blue**' }); true");
    await sleep(120);
    const s2 = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai.streaming-answer');
      const tx = row ? row.querySelector('.ai-text') : null;
      const strongs = tx ? [...tx.querySelectorAll('strong')].map(s => ({ text: s.textContent, weight: Number(getComputedStyle(s).fontWeight) || 0 })) : [];
      return { row: !!row, text: tx ? tx.textContent : '', strongs, rawStars: tx ? tx.textContent.indexOf('**') >= 0 : true };
    })()`);
    check('multiple**bold** phrases stay bold while the reply is still streaming',
      s2.row && s2.rawStars === false && s2.strongs.length === 2 && s2.strongs[0].text === 'blue light' && s2.strongs[1].text === 'blue' && s2.strongs.every(s => s.weight >= 600) && /more strongly than red/.test(s2.text), JSON.stringify(s2));
    await c.shot('01-streaming-bold-light');

    // Final reply removes the streaming row and renders final rich Markdown.
    await c.ev(`window.__zsStream.resolve({ ok: true, status: 200, j: ${JSON.stringify(FINAL_PAYLOAD)} }); true`);
    const streamFinished = await c.waitFor("!document.querySelector('#thread .msg.ai.streaming-answer') && !!document.querySelector('#thread .msg.ai:not(.streaming-answer)')", 6000);
    await sleep(250);
    const s3 = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai:not(.streaming-answer)');
      const tx = row ? row.querySelector('.ai-text') : null;
      const strongs = tx ? [...tx.querySelectorAll('strong')].map(s => s.textContent) : [];
      return { row: !!row, text: tx ? tx.textContent : '', strongs, streaming: !!document.querySelector('#thread .msg.ai.streaming-answer') };
    })()`);
    check('final answer keeps the same bold Markdown and replaces the streaming row',
      streamFinished && s3.row && !s3.streaming && s3.strongs.join('|') === 'blue light|blue' && /Sunlight scatters as blue light more strongly than red/.test(s3.text), JSON.stringify(s3));

    // Reload page for clean Send-while-speaking checks.
    await c.load('light', '', { 'zivo-starter-dismissed-v1': '1', 'zivo-speak-replies': '0' });
    const ready2 = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsBuilt === "1"', 10000);
    await sleep(500);

    // ── 2. Pressing Send while dictating finishes + sends once ────────
    await c.ev(`(() => {
      navigator.mediaDevices = navigator.mediaDevices || {};
      navigator.mediaDevices.getUserMedia = function () { return Promise.resolve({ getTracks: function () { return [{ stop: function () {} }]; } }); };
      window.ZivoTinyASR = window.ZivoTinyASR || {};
      window.__zsLiveStarts = 0;
      window.ZivoTinyASR.startLive = function (lang, opts) {
        window.__zsLiveStarts++;
        var finished = false, timers = [];
        var pid = window.__zsLiveStarts;
        timers.push(setTimeout(function () { if (!finished && opts.onUpdate) opts.onUpdate({ committed: 'Explain', tentative: 'photo' }); }, 100));
        timers.push(setTimeout(function () { if (!finished && opts.onUpdate) opts.onUpdate({ committed: 'Explain photosynthesis simply', tentative: '' }); }, 520));
        return Promise.resolve({
          closed: false, _ended: false,
          push: function () {}, cancel: function () { finished = true; timers.forEach(clearTimeout); },
          finish: function () { finished = true; timers.forEach(clearTimeout); return Promise.resolve({ ok: true, text: 'Explain photosynthesis simply', audio_sec: 2.1 }); }
        });
      };
      window.__zsCaptured = [];
      window.__zsOrigSubmit = window.submitFromInput;
      window.submitFromInput = function () {
        var i = document.getElementById('input');
        window.__zsCaptured.push(String(i.value || ''));
        i.value = '';
        i.dispatchEvent(new Event('input', { bubbles: true }));
      };
      return true;
    })()`);

    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const partial = await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3000);
    const micBeforeSend = await c.ev("({ pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), sendEnabled: !document.getElementById('sendBtn').disabled, sendLabel: document.getElementById('sendBtn').getAttribute('aria-label'), sendTitle: document.getElementById('sendBtn').title, live: window.ZivoStudyChat.state().micLive })");
    check('while dictating the Send button is enabled and announces it finishes dictation',
      partial && micBeforeSend.pressed === 'true' && micBeforeSend.sendEnabled && /Finish dictation and send/i.test(micBeforeSend.sendLabel) && /Finish dictation and send/i.test(micBeforeSend.sendTitle) && micBeforeSend.live, JSON.stringify(micBeforeSend));

    await c.ev("document.getElementById('sendBtn').click(); true");
    const sent1 = await c.waitFor("window.__zsCaptured.length === 1", 5000);
    await sleep(250);
    const after1 = await c.ev("({ captured: window.__zsCaptured.slice(), input: document.getElementById('input').value, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), sendLabel: document.getElementById('sendBtn').getAttribute('aria-label'), livebar: !document.getElementById('zsMicLive').hidden, body: document.body.classList.contains('zs-mic-live'), state: window.ZivoStudyChat.state(), reads: document.getElementById('input').readOnly })");
    check('clicking Send while speaking finishes dictation and sends the final transcript once',
      sent1 && after1.captured.length === 1 && after1.captured[0] === 'Explain photosynthesis simply' && after1.input === '' && after1.pressed === 'false' && after1.sendLabel === 'Send message' && !after1.livebar && !after1.body && !after1.live && !after1.micBusy && after1.reads === false,
      JSON.stringify(after1));

    // ── 3. A second mic click starts a fresh spoken turn ──────────────
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const secondLive = await c.waitFor("window.ZivoStudyChat.state().micLive === true && document.getElementById('zsMicBtn').getAttribute('aria-pressed') === 'true'", 3000);
    await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3000);
    const secondStart = await c.ev("({ live: window.ZivoStudyChat.state().micLive, starts: window.__zsLiveStarts, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed') })");
    check('after sending, clicking the mic again starts a fresh live dictation turn',
      secondLive && secondStart.live && secondStart.starts === 2 && secondStart.pressed === 'true', JSON.stringify(secondStart));
    await c.ev("document.getElementById('sendBtn').click(); true");
    const sent2 = await c.waitFor("window.__zsCaptured.length === 2", 4000);
    check('the second spoken turn sends cleanly too', sent2 && (await c.ev("window.__zsCaptured[1] === 'Explain photosynthesis simply' && !window.ZivoStudyChat.state().micLive")), 'second turn');

    // ── 4. Enter while speaking also finishes + sends ─────────────────
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3500);
    await c.ev("(() => { const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }); document.getElementById('input').dispatchEvent(e); return true; })()");
    const sent3 = await c.waitFor("window.__zsCaptured.length === 3", 4000);
    await sleep(200);
    const enterAfter = await c.ev("({ captured: window.__zsCaptured.slice(), live: window.ZivoStudyChat.state().micLive, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), input: document.getElementById('input').value })");
    check('pressing Enter while speaking also finishes dictation and sends once',
      sent3 && enterAfter.captured.length === 3 && enterAfter.captured[2] === 'Explain photosynthesis simply' && !enterAfter.live && enterAfter.pressed === 'false' && enterAfter.input === '',
      JSON.stringify(enterAfter));

    // ── 5. Orb click + Send works the same way without old voice mode ──
    await c.ev("window.newChat(); true");
    await c.waitFor("document.getElementById('welcome').hidden === false", 3000);
    await c.ev("document.getElementById('heroOrbBtn').click(); true");
    await c.waitFor("window.ZivoStudyChat.state().micLive === true && document.getElementById('input').value.indexOf('Explain photo') === 0", 3500);
    const orbMid = await c.ev("({ live: window.ZivoStudyChat.state().micLive, orb: document.getElementById('heroOrbBtn').classList.contains('is-listening'), voiceOpen: document.body.classList.contains('voice-open'), pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed') })");
    await c.ev("document.getElementById('sendBtn').click(); true");
    const sent4 = await c.waitFor("window.__zsCaptured.length === 4", 4000);
    await sleep(200);
    const orbAfter = await c.ev("({ captured: window.__zsCaptured.slice(), live: window.ZivoStudyChat.state().micLive, orb: document.getElementById('heroOrbBtn').classList.contains('is-listening'), voiceOpen: document.body.classList.contains('voice-open'), pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), input: document.getElementById('input').value })");
    check('orb dictation + Send finishes and sends once without entering the old voice mode',
      orbMid.live && orbMid.orb && !orbMid.voiceOpen && orbMid.pressed === 'true' && sent4 && orbAfter.captured.length === 4 && orbAfter.captured[3] === 'Explain photosynthesis simply' && !orbAfter.live && !orbAfter.orb && !orbAfter.voiceOpen && orbAfter.pressed === 'false' && orbAfter.input === '',
      JSON.stringify({ orbMid, orbAfter }));

    // ── 6. Real submitFromInput integration (no override) sends once ──
    await c.ev(`(() => {
      try { window.submitFromInput = window.__zsOrigSubmit; } catch (e) {}
      window.__zsRealSent = [];
      try { readinessState.data = { ready: true, subsystems: { pi_tutor: { ok: true } } }; } catch (e) {}
      window.ZivoEta.chatAsync = function (reqBody, handlers) {
        window.__zsRealSent.push(String(reqBody.text || ''));
        return Promise.resolve({ ok: true, status: 200, j: ${JSON.stringify(FINAL_PAYLOAD)} });
      };
      window.newChat();
      return true;
    })()`);
    await c.waitFor("document.getElementById('welcome').hidden === false", 3000);
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3500);
    await c.ev("document.getElementById('sendBtn').click(); true");
    const realSent = await c.waitFor("window.__zsRealSent.length >= 1", 5000);
    await sleep(500);
    const realInfo = await c.ev(`(() => {
      const users = [...document.querySelectorAll('#thread .msg.user')].map(r => (r.querySelector('.bubble') || {}).textContent || '');
      return { sent: window.__zsRealSent.slice(), users, captured: window.__zsCaptured.length, input: document.getElementById('input').value, live: window.ZivoStudyChat.state().micLive, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), state: typeof state === 'string' ? state : '', ai: document.querySelectorAll('#thread .msg.ai').length };
    })()`);
    check('real composer submit fires exactly once with the final spoken transcript after Send',
      realSent && realInfo.sent.length === 1 && realInfo.sent[0] === 'Explain photosynthesis simply' && realInfo.users.length === 1 && realInfo.users[0] === 'Explain photosynthesis simply' && realInfo.captured === 4 && realInfo.input === '' && !realInfo.live && realInfo.pressed === 'false' && realInfo.ai >= 1,
      JSON.stringify(realInfo));

    // Restore globals and make sure nothing threw while doing all of that.
    await c.ev("try { window.submitFromInput = window.__zsOrigSubmit; } catch (e) {} try { window.ZivoEta.chatAsync = window.__zsOrigChatAsync; } catch (e) {} true");
    check('no runtime exceptions across streaming + send QA', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    try { await c.ev("try{localStorage.removeItem('zivo-speak-replies')}catch(e){}; true"); } catch (e) {}
    c.close();
  }
  console.log(`STREAM + SEND QA SUMMARY: ${passed}/${passed + failed} passed; screenshots=${OUT}`);
  if (failed) { console.log('Failures:'); failures.forEach(f => console.log(' - ' + f)); process.exit(1); }
})();
