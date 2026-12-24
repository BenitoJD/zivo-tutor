#!/usr/bin/env node
/* Stalled-turn recovery QA.
 * Covers the composer Stop control while a reply is in flight and the friendly timeout
 * recovery that puts the learner's question back in the box. Uses mocked /api/chat,
 * /api/progress and /api/chat/cancel so no LLM call is needed. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_chat_stall_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 320) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}

const INSTALL = mode => `(() => {
  window.__stallMode = ${JSON.stringify(mode)};
  window.__cancelBodies = [];
  window.__abortObserved = false;
  window.__lastChatBody = null;
  if (window.__origFetch) return true;
  window.__origFetch = window.fetch;
  window.fetch = function(url, opts) {
    const u = String(url);
    if (u === '/api/chat/cancel') {
      try { window.__cancelBodies.push(JSON.parse((opts && opts.body) || '{}')); } catch (e) {}
      return Promise.resolve(new Response(JSON.stringify({ ok: true, cancelled: true, turn_id: 'qa' }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u.indexOf('/api/progress') === 0) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'qa-stall-trace', phase: 'starting', thinking: '', thinking_chars: 0, answer_chars: 0, events: 1, elapsed: 1.4, done: false, effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto' }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u === '/api/chat') {
      window.__lastChatBody = JSON.parse((opts && opts.body) || '{}');
      if (window.__stallMode === 'timeout') {
        return new Promise(resolve => {
          window.setTimeout(() => resolve(new Response(JSON.stringify({ ok: false, error: 'Zivo took too long to reply. Nothing was saved. Your question is back in the box, ready to send again.', error_code: 'tutor_timeout', retryable: true }), { status: 504, headers: { 'Content-Type': 'application/json' } })), 220);
        });
      }
      return new Promise((resolve, reject) => {
        window.__resolveStuckChat = resolve;
        const signal = opts && opts.signal;
        if (signal) signal.addEventListener('abort', () => {
          window.__abortObserved = true;
          const err = new Error('Aborted'); err.name = 'AbortError'; reject(err);
        });
      });
    }
    return window.__origFetch.apply(this, arguments);
  };
  return true;
})()`;

const submit = question => `(() => {
  hideWelcome();
  const i = document.getElementById('input');
  i.value = ${JSON.stringify(question)};
  i.dispatchEvent(new Event('input', { bubbles: true }));
  document.getElementById('sendBtn').click();
  return true;
})()`;

const SNAP = `(() => {
  const stop = document.getElementById('chatStopBtn');
  const send = document.getElementById('sendBtn');
  const working = document.querySelector('#thread .msg.ai.is-working');
  const user = document.querySelector('#thread .msg.user .bubble');
  const err = document.querySelector('#thread .error');
  const comp = document.querySelector('.composer').getBoundingClientRect();
  const sr = stop.getBoundingClientRect();
  return {
    state, inflight, voiceMode,
    working: !!working,
    workingPhase: working ? working.dataset.phase : '',
    turnId: working ? working.dataset.turnId : '',
    stopDisplay: getComputedStyle(stop).display,
    stopDisabled: stop.disabled,
    stopLabel: stop.getAttribute('aria-label'),
    stopInComposer: sr.width > 0 && sr.left >= comp.left - 1 && sr.right <= comp.right + 1,
    stopW: Math.round(sr.width),
    sendDisabled: send.disabled,
    sendDisplay: getComputedStyle(send).display,
    inputDisabled: document.getElementById('input').disabled,
    inputValue: document.getElementById('input').value,
    inputFocused: document.activeElement && document.activeElement.id === 'input',
    welcomeHidden: document.getElementById('welcome').hidden,
    userRows: document.querySelectorAll('#thread .msg.user').length,
    userText: user ? user.textContent : '',
    errorText: err ? err.textContent : '',
    errors: document.querySelectorAll('#thread .error').length,
    cancelBodies: (window.__cancelBodies || []).slice(),
    abortObserved: !!window.__abortObserved,
    lastChat: window.__lastChatBody,
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1) Text mode: Stop replaces Send while thinking and cancels a stuck turn cleanly.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await c.ev(INSTALL('stuck'));
    await c.ev(submit('Explain why ice floats.'));
    const started = await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(180);
    const spinning = await c.ev(SNAP);
    await c.shot('stall-stop-visible-light');
    check('While a reply is stuck in text mode, the composer swaps Send for an enabled Stop button in place',
      started && spinning.state === 'thinking' && spinning.working && spinning.stopDisplay === 'grid' && !spinning.stopDisabled &&
      spinning.stopLabel === 'Stop replying' && spinning.stopInComposer && spinning.stopW >= 30 && spinning.stopW <= 42 &&
      spinning.sendDisabled === true && spinning.sendDisplay === 'none' && spinning.inputDisabled === false &&
      spinning.lastChat && spinning.lastChat.turn_id === spinning.turnId && spinning.lastChat.speak === false,
      JSON.stringify(spinning));

    await c.ev("document.getElementById('chatStopBtn').click(); true");
    const stopped = await c.waitFor("state === 'idle' && !document.querySelector('#thread .msg.ai.is-working') && !inflight", 4000);
    await sleep(260);
    const afterStop = await c.ev(SNAP);
    await c.shot('stall-stopped-light');
    check('Clicking Stop aborts the stuck request, sends /api/chat/cancel with the turn id, removes the working row and keeps the user bubble without an error',
      stopped && afterStop.state === 'idle' && !afterStop.working && afterStop.errors === 0 && afterStop.userRows === 1 &&
      afterStop.userText === 'Explain why ice floats.' && afterStop.cancelBodies.length === 1 &&
      afterStop.cancelBodies[0].turn_id === spinning.turnId && afterStop.abortObserved &&
      afterStop.stopDisplay === 'none' && afterStop.sendDisplay !== 'none' && afterStop.inputDisabled === false && afterStop.inflight === false,
      JSON.stringify({ stopped, afterStop, turnId: spinning.turnId }));

    // 2) Timeout: server 504 restores the question to the input and removes the unsaved bubble.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await c.ev(INSTALL('timeout'));
    await c.ev(submit('Explain how a bill becomes a law.'));
    const timedOut = await c.waitFor("state === 'idle' && !!document.querySelector('#thread .error')", 4000);
    await sleep(180);
    const afterTimeout = await c.ev(SNAP);
    await c.shot('stall-timeout-light');
    check('A tutor_timeout response shows a friendly error, puts the question back in the input box and clears the unsaved user row',
      timedOut && afterTimeout.state === 'idle' && !afterTimeout.working && afterTimeout.errors === 1 &&
      /took too long to reply/.test(afterTimeout.errorText) && /back in the box/.test(afterTimeout.errorText) &&
      afterTimeout.userRows === 0 && afterTimeout.inputValue === 'Explain how a bill becomes a law.' &&
      afterTimeout.inputFocused === true && afterTimeout.welcomeHidden === false && afterTimeout.sendDisabled === false &&
      afterTimeout.sendDisplay !== 'none' && afterTimeout.stopDisplay === 'none',
      JSON.stringify(afterTimeout));

    // 3) Mobile fit of the Stop control.
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'off' });
    await c.ev(INSTALL('stuck'));
    await c.ev(submit('Explain how plants make food.'));
    await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(160);
    const mobile = await c.ev(SNAP);
    await c.shot('stall-stop-mobile-dark');
    check('390 px dark mobile keeps the Stop button inside the composer with no horizontal overflow',
      mobile.state === 'thinking' && mobile.working && mobile.stopDisplay === 'grid' && !mobile.stopDisabled && mobile.stopInComposer &&
      mobile.stopW >= 30 && mobile.stopW <= 38 && mobile.sendDisplay === 'none' && mobile.sw <= mobile.vw + 1,
      JSON.stringify(mobile));
    await c.ev("document.getElementById('chatStopBtn').click(); true");
    const mobileStopped = await c.waitFor("state === 'idle' && !document.querySelector('#thread .msg.ai.is-working')", 4000);
    check('mobile Stop also cancels cleanly and restores the composer', mobileStopped && await c.ev("inflight === false && document.querySelectorAll('#thread .error').length === 0 && document.getElementById('input').disabled === false && getComputedStyle(document.getElementById('chatStopBtn')).display === 'none' && getComputedStyle(document.getElementById('sendBtn')).display !== 'none'"), '');
    await c.ev("document.getElementById('input').value = 'next'; document.getElementById('input').dispatchEvent(new Event('input',{bubbles:true})); true");
    check('after cancel the composer accepts the next message', await c.ev("state === 'idle' && inflight === false && document.getElementById('sendBtn').disabled === false"), '');

    check('no uncaught page exceptions across stall recovery QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
    check('no console errors across stall recovery QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across stall recovery QA', badNet.length === 0, badNet.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
