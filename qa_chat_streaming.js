#!/usr/bin/env node
/* Streamed chat reply QA.
 * Drives a controlled SSE Response through /api/chat to verify live partial
 * answer rendering, marker cleanup from the server contract, reset behavior,
 * final structured reply handoff (actions + quiz), timeout error recovery,
 * plain JSON fallback, 390 px fit and zero console/network errors. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_chat_streaming_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 1400) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 700) : '')); }
}

const QUIZ = {
  question: 'Why does air scatter blue light more than red light?',
  options: [
    'Blue light has a shorter wavelength, so it scatters more strongly.',
    'Blue light travels faster than red light.',
    'Air absorbs red light and re-emits blue light.',
    'The Sun only sends blue light toward Earth.',
  ],
  answer: 0,
  explanation: 'Shorter wavelengths scatter more strongly in air, which is why the sky looks blue.'
};
const CAPTION = 'Blue light scatters much more strongly through air than red light, so the whole sky looks blue.';
const DONE_PAYLOAD = {
  ok: true, session_id: 'stream-qa', assistant_message_id: 7101, user_message_id: 7100,
  session_title: 'Why is the sky blue?', reply: CAPTION, quiz: QUIZ, diagram: null, diagram_job: null,
  audio_b64: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
  sources: [], blocks: [], review_items: [], tools_used: [], compactions: [], memory: null,
  speech_timing: null, speech_segments: null, speech_part: null, speech_more: false,
  answer_cache: { hit: false, stored: false }, tts_error: null, voice_speed: 1.0
};
const JSON_PAYLOAD = {
  ok: true, session_id: 'stream-json-qa', assistant_message_id: 7201, user_message_id: 7200,
  session_title: 'Why is the sky blue?', reply: 'Sunlight scatters off air molecules and blue reaches your eyes from all directions.',
  quiz: null, diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'high', sources: [], blocks: [], review_items: []
};
const SSE_DONE = 'event: done\ndata: ' + JSON.stringify(DONE_PAYLOAD) + '\n\n';

const INSTALL = `(() => {
  window.__st = { ctrl: null, request: null, cancel: null, progressCalls: 0, mode: 'sse', rowRef: null, thinking: 'Reading the question and checking how air scatters light.' };
  if (window.__origFetchStream) return true;
  window.__origFetchStream = window.fetch;
  window.fetch = function(url, opts) {
    const u = String(url);
    if (u.indexOf('/api/progress') === 0) {
      const st = window.__st;
      st.progressCalls++;
      return Promise.resolve(new Response(JSON.stringify({
        ok: true, id: 'stream-qa-turn', phase: 'thinking', thinking: st.thinking, thinking_chars: st.thinking.length,
        answer_chars: 0, events: st.progressCalls, elapsed: 0.2, done: false, effort: 'high',
        reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto'
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u === '/api/chat/cancel' && opts && String(opts.method || 'GET').toUpperCase() === 'POST') {
      window.__st.cancel = JSON.parse(opts.body || '{}');
      return Promise.resolve(new Response(JSON.stringify({ ok: true, cancelled: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u === '/api/chat' && opts && String(opts.method || 'GET').toUpperCase() === 'POST') {
      window.__st.request = JSON.parse(opts.body || '{}');
      if (window.__st.mode === 'json') {
        return Promise.resolve(new Response(JSON.stringify(${JSON.stringify(JSON_PAYLOAD)}), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      const stream = new ReadableStream({ start(controller) {
        window.__st.ctrl = controller;
        if (opts.signal) opts.signal.addEventListener('abort', function () {
          try { controller.error(new DOMException('Aborted', 'AbortError')); } catch (e) {}
        }, { once: true });
      } });
      return Promise.resolve(new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-store, no-transform' } }));
    }
    return window.__origFetchStream.apply(this, arguments);
  };
  return true;
})()`;

const push = text => `(() => { window.__st.ctrl.enqueue(new TextEncoder().encode(${JSON.stringify(text)})); return true; })()`;
const closeStream = "(() => { window.__st.ctrl.close(); return true; })()";
const submit = question => `(() => {
  hideWelcome();
  const i = document.getElementById('input');
  i.value = ${JSON.stringify(question)};
  i.dispatchEvent(new Event('input', { bubbles: true }));
  document.getElementById('sendBtn').click();
  return true;
})()`;

const SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai.streaming-answer');
  const working = document.querySelector('#thread .msg.ai.is-working');
  const tx = row ? row.querySelector('.ai-text') : null;
  const after = tx ? getComputedStyle(tx, '::after') : null;
  const rr = el => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
  const threadRows = Array.from(document.querySelectorAll('#thread .msg'));
  const finalRows = Array.from(document.querySelectorAll('#thread .msg.ai:not(.is-working):not(.streaming-answer)'));
  const lastFinal = finalRows[finalRows.length - 1] || null;
  const err = document.querySelector('#thread .error');
  const stop = document.getElementById('chatStopBtn');
  const send = document.getElementById('sendBtn');
  const actionLabels = lastFinal ? Array.from(lastFinal.querySelectorAll('.reply-actions .replay')).map(b => b.textContent.trim()).filter(Boolean) : [];
  return {
    state, inflight, request: window.__st.request, progressCalls: window.__st.progressCalls,
    hasWorking: !!working, workingText: working ? (working.querySelector('.work-stream') || {}).textContent || '' : '',
    hasStreaming: !!row, streamingText: tx ? tx.textContent : '', streamingBusy: row ? row.getAttribute('aria-busy') : null,
    streamingRect: rr(row), streamingTextRect: rr(tx),
    after: after ? { content: after.content, display: after.display, width: after.width, bg: after.backgroundColor, animation: after.animationName } : null,
    sameRow: !!(row && window.__st.rowRef && row === window.__st.rowRef),
    rows: threadRows.map(r => r.className),
    lastRowStreaming: !!(threadRows.length && threadRows[threadRows.length - 1].classList.contains('streaming-answer')),
    streamingActions: row ? row.querySelectorAll('.reply-actions, .quiz, .sources, .diagram-card').length : 0,
    finalRows: finalRows.length, finalText: lastFinal ? (lastFinal.querySelector('.ai-text') || {}).textContent || '' : '',
    finalMessageId: lastFinal ? lastFinal.dataset.messageId || '' : '',
    finalActions: actionLabels, finalQuiz: !!(lastFinal && lastFinal.querySelector('.quiz')),
    finalQuizQuestion: lastFinal && lastFinal.querySelector('.quiz-question') ? lastFinal.querySelector('.quiz-question').textContent.trim() : '',
    userRows: document.querySelectorAll('#thread .msg.user').length,
    errors: document.querySelectorAll('#thread .error').length, errorText: err ? err.textContent : '',
    inputValue: document.getElementById('input').value, inputFocused: document.activeElement && document.activeElement.id === 'input',
    inputDisabled: document.getElementById('input').disabled,
    stopDisplay: getComputedStyle(stop).display, stopDisabled: stop.disabled, sendDisplay: getComputedStyle(send).display,
    activeHistoryId, activeHistoryTitle, sessionId,
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1. Main streamed turn: partial answer appears while Pi is still working.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(submit('Why is the sky blue?'));
    const waiting = await c.waitFor("!!window.__st.ctrl && state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 5000);
    const firstBatch = 'event: meta\ndata: {"session_id":"stream-qa","turn_id":"stream-qa-turn"}\n\nevent: phase\ndata: {"phase":"writing"}\n\nevent: answer\ndata: {"text":"Blue light ","chars":11}\n\n';
    const half = Math.floor(firstBatch.length / 2);
    await c.ev(push(firstBatch.slice(0, half)));
    await sleep(40);
    await c.ev(push(firstBatch.slice(half)));
    const shown = await c.waitFor("!!document.querySelector('#thread .msg.ai.streaming-answer') && (document.querySelector('#thread .msg.ai.streaming-answer .ai-text')||{}).textContent === 'Blue light '", 4000);
    await sleep(120);
    const mid = await c.ev(SNAP);
    await c.ev("window.__st.rowRef = document.querySelector('#thread .msg.ai.streaming-answer'); true");
    await c.shot('stream-mid-light');
    check('A streamed SSE answer appears in a dedicated live row beneath the thinking row while the turn is still running',
      waiting && shown && mid.state === 'thinking' && mid.request && mid.request.stream === true && mid.request.speak === false &&
      mid.hasWorking && mid.hasStreaming && mid.streamingText === 'Blue light ' && mid.streamingBusy === 'true' &&
      mid.lastRowStreaming && mid.streamingActions === 0 && mid.finalRows === 0 && mid.finalQuiz === false && mid.userRows === 1 &&
      mid.stopDisplay === 'grid' && mid.stopDisabled === false && mid.inputDisabled === false &&
      mid.progressCalls >= 1 && /air scatters light/.test(mid.workingText) &&
      mid.streamingRect && mid.streamingRect.w >= 420 && mid.streamingRect.r <= mid.vw &&
      mid.after && mid.after.display !== 'none' && mid.after.width === '2px' && mid.after.bg !== 'rgba(0, 0, 0, 0)' && mid.after.animation === 'streamCaretPulse' &&
      mid.sw <= mid.vw && mid.errors === 0,
      JSON.stringify({ waiting, shown, ...mid }));

    // 2. Snapshot updates stream in place, then a tool-loop reset clears the preview.
    const second = 'event: answer\ndata: ' + JSON.stringify({ text: 'Blue light scatters through air.', chars: 32 }) + '\n\n';
    await c.ev(push(second));
    const updated = await c.waitFor("(document.querySelector('#thread .msg.ai.streaming-answer .ai-text')||{}).textContent === 'Blue light scatters through air.'", 3000);
    await sleep(80);
    const mid2 = await c.ev(SNAP);
    check('Live answer snapshots replace the same streaming row in place with no duplicate bubbles or early action bars',
      updated && mid2.hasWorking && mid2.hasStreaming && mid2.sameRow && mid2.streamingText === 'Blue light scatters through air.' &&
      mid2.streamingActions === 0 && mid2.finalRows === 0 && mid2.userRows === 1 && mid2.errors === 0,
      JSON.stringify({ updated, hasWorking: mid2.hasWorking, hasStreaming: mid2.hasStreaming, sameRow: mid2.sameRow, text: mid2.streamingText, rows: mid2.rows }));

    const reset = 'event: answer\ndata: ' + JSON.stringify({ text: '', chars: 0, reset: true }) + '\n\n';
    await c.ev(push(reset));
    const cleared = await c.waitFor("!document.querySelector('#thread .msg.ai.streaming-answer') && !!document.querySelector('#thread .msg.ai.is-working')", 3000);
    await c.ev(push('event: answer\ndata: ' + JSON.stringify({ text: 'The sky is blue because', chars: 23 }) + '\n\n'));
    const reShown = await c.waitFor("(document.querySelector('#thread .msg.ai.streaming-answer .ai-text')||{}).textContent === 'The sky is blue because'", 3000);
    const mid3 = await c.ev(SNAP);
    check('A reset event clears a pre-tool preview and the next final answer streams into a fresh live row without stale text',
      cleared && reShown && mid3.hasWorking && mid3.hasStreaming && mid3.streamingText === 'The sky is blue because' && mid3.finalRows === 0 &&
      !/scatters through air/.test(mid3.streamingText) && mid3.userRows === 1,
      JSON.stringify({ cleared, reShown, hasWorking: mid3.hasWorking, hasStreaming: mid3.hasStreaming, text: mid3.streamingText, rows: mid3.rows }));

    // 3. Done event hands off to the full structured reply and removes live chrome.
    const doneHalf = Math.floor(SSE_DONE.length / 2);
    await c.ev(push(SSE_DONE.slice(0, doneHalf)));
    await sleep(30);
    await c.ev(push(SSE_DONE.slice(doneHalf)));
    await c.ev(closeStream);
    const finished = await c.waitFor("state === 'idle' && !inflight && !document.querySelector('.streaming-answer') && !document.querySelector('.is-working') && document.querySelectorAll('#thread .msg.ai').length === 1 && !!document.querySelector('#thread .msg.ai .reply-actions')", 6000);
    await sleep(180);
    const done = await c.ev(SNAP);
    await c.shot('stream-done-light');
    check('The done payload renders the full answer with copy/download actions and quiz, clears streaming state and persists the session link',
      finished && done.state === 'idle' && done.inflight === false && !done.hasWorking && !done.hasStreaming && done.finalRows === 1 &&
      done.finalText === CAPTION && done.finalMessageId === '7101' && done.finalQuiz === true && /air scatter blue light/i.test(done.finalQuizQuestion) &&
      done.finalActions.some(t => /Copy/.test(t)) && done.finalActions.some(t => /Download/.test(t)) &&
      done.userRows === 1 && done.errors === 0 && done.activeHistoryId === 'stream-qa' && done.sessionId === 'stream-qa' &&
      /Why is the sky blue/.test(done.activeHistoryTitle || '') && done.stopDisplay === 'none',
      JSON.stringify({ finished, state: done.state, rows: done.rows, finalText: done.finalText, finalMessageId: done.finalMessageId, quiz: done.finalQuiz, actions: done.finalActions, errors: done.errors, activeHistoryId: done.activeHistoryId, title: done.activeHistoryTitle }));

    // 4. Timeout SSE error restores the question and removes live rows cleanly.
    await c.load('dark', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(submit('Explain why the sky is blue.'));
    const waiting2 = await c.waitFor("!!window.__st.ctrl && state === 'thinking'", 5000);
    await c.ev(push('event: answer\ndata: ' + JSON.stringify({ text: 'Air scatters', chars: 12 }) + '\n\n'));
    await c.waitFor("!!document.querySelector('#thread .msg.ai.streaming-answer')", 3000);
    const errEvent = 'event: error\ndata: ' + JSON.stringify({ status: 504, payload: { ok: false, error: 'Zivo took too long to reply. Nothing was saved. Your question is back in the box, ready to send again.', error_code: 'tutor_timeout', retryable: true } }) + '\n\n';
    await c.ev(push(errEvent));
    await c.ev(closeStream);
    const recovered = await c.waitFor("state === 'idle' && !inflight && !document.querySelector('.streaming-answer') && !!document.querySelector('#thread .error')", 6000);
    await sleep(200);
    const errSnap = await c.ev(SNAP);
    await c.shot('stream-error-dark');
    check('An SSE timeout error removes the partial answer, shows the recovery message and returns the question to the composer in Dark theme',
      waiting2 && recovered && errSnap.state === 'idle' && !errSnap.hasWorking && !errSnap.hasStreaming && errSnap.finalRows === 0 &&
      errSnap.userRows === 0 && errSnap.errors === 1 && /took too long to reply/.test(errSnap.errorText) &&
      errSnap.inputValue === 'Explain why the sky is blue.' && errSnap.inputFocused === true && errSnap.inputDisabled === false &&
      errSnap.stopDisplay === 'none' && errSnap.sw <= errSnap.vw,
      JSON.stringify({ waiting2, recovered, rows: errSnap.rows, errors: errSnap.errors, errorText: errSnap.errorText, inputValue: errSnap.inputValue, focused: errSnap.inputFocused }));

    // 5. Plain JSON fallback remains compatible when a server or proxy does not open SSE.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev("window.__st.mode = 'json'; true");
    await c.ev(submit('Why is the sky blue?'));
    const jsonDone = await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length >= 1 && /Sunlight scatters/.test(document.getElementById('thread').textContent)", 6000);
    await sleep(160);
    const jsonSnap = await c.ev(SNAP);
    check('A non-streaming application/json response still fills the chat reply through the plain-JSON fallback',
      jsonDone && jsonSnap.state === 'idle' && jsonSnap.request.stream === true && jsonSnap.finalRows >= 1 &&
      /Sunlight scatters off air molecules/.test(jsonSnap.finalText) && jsonSnap.userRows === 1 && jsonSnap.errors === 0,
      JSON.stringify({ jsonDone, state: jsonSnap.state, stream: jsonSnap.request && jsonSnap.request.stream, finalText: jsonSnap.finalText, finalRows: jsonSnap.finalRows, userRows: jsonSnap.userRows, errors: jsonSnap.errors }));

    // 5b. Stop during a live partial stream cancels and clears the partial row.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(submit('Why is the sky blue?'));
    await c.waitFor("!!window.__st.ctrl && state === 'thinking'", 5000);
    await c.ev(push('event: answer\ndata: ' + JSON.stringify({ text: 'Blue light is still arriving', chars: 29 }) + '\n\n'));
    await c.waitFor("!!document.querySelector('#thread .msg.ai.streaming-answer')", 3000);
    await c.ev("document.getElementById('chatStopBtn').click(); true");
    const stopped = await c.waitFor("state === 'idle' && !inflight && !document.querySelector('.streaming-answer') && !document.querySelector('.is-working')", 5000);
    await sleep(160);
    const cancelSnap = await c.ev(SNAP + ";");
    const cancelReq = await c.ev("({ request: window.__st.request, cancel: window.__st.cancel })");
    check('Stopping during a streamed partial answer aborts the stream, cancels the server turn and removes the live row cleanly',
      stopped && cancelSnap.state === 'idle' && cancelSnap.inflight === false && !cancelSnap.hasStreaming && !cancelSnap.hasWorking &&
      cancelSnap.userRows === 1 && cancelSnap.finalRows === 0 && cancelSnap.errors === 0 &&
      cancelReq.cancel && cancelReq.request && cancelReq.cancel.turn_id === cancelReq.request.turn_id,
      JSON.stringify({ stopped, state: cancelSnap.state, hasStreaming: cancelSnap.hasStreaming, hasWorking: cancelSnap.hasWorking, userRows: cancelSnap.userRows, cancel: cancelReq.cancel, turn: cancelReq.request && cancelReq.request.turn_id }));

    // 6. 390 px Light streaming mid-turn fits inside the viewport.
    await c.viewport(390, 844, true, 2);
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(submit('Why is the sky blue?'));
    await c.waitFor("!!window.__st.ctrl && state === 'thinking'", 5000);
    await c.ev(push('event: answer\ndata: ' + JSON.stringify({ text: 'Air molecules scatter short blue light across the whole sky, so blue reaches your eyes from every direction.', chars: 110 }) + '\n\n'));
    await c.waitFor("!!document.querySelector('#thread .msg.ai.streaming-answer')", 3000);
    await sleep(140);
    const mob = await c.ev(SNAP);
    await c.shot('stream-mobile-light');
    await c.ev("window.__st.ctrl.close(); true");
    await sleep(120);
    check('390 px mobile keeps the live streamed answer inside the viewport with no horizontal overflow and a visible caret',
      mob.hasStreaming && mob.streamingText && /Air molecules scatter/.test(mob.streamingText) &&
      mob.streamingRect && mob.streamingRect.l >= 0 && mob.streamingRect.r <= 390 &&
      mob.streamingTextRect && mob.streamingTextRect.r <= 390 && mob.streamingTextRect.w >= 300 &&
      mob.after && mob.after.display !== 'none' && mob.sw <= 390 && mob.errors === 0,
      JSON.stringify({ rect: mob.streamingRect, textRect: mob.streamingTextRect, sw: mob.sw, vw: mob.vw, after: mob.after, text: mob.streamingText.slice(0, 60) }));

    check('no uncaught page exceptions across streaming chat QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 600));
    check('no console errors across streaming chat QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 600));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across streaming chat QA', badNet.length === 0, badNet.join(' | ').slice(0, 600));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
