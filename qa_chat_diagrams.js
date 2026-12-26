#!/usr/bin/env node
/* In-chat diagrams QA: diagrams arrive as a normal part of a tutor reply.
 * Uses a mocked /api/chat + /api/diagram_job so no LLM call is needed.
 * Covers: immediate valid draft shown in a normal chat reply while the illustrator
 * upgrades it, clean swap to the polished SVG, rough stays if the upgrade fails,
 * the server-queued auto diagram with no draft shows the sketching placeholder then
 * resolves beneath the prominent explanation, dark/mobile fit and zero console errors.
 * Requires Zivo (ZIVO_URL) and Chrome CDP (CDP_URL). */
const { connect } = require('./qa_lib.js');
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 320) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}

const ROUGH_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Draft bill steps"><title>How a bill becomes a law</title><desc>Draft, vote, sign</desc><rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/><text x="160" y="100" text-anchor="middle" font-size="18" fill="#12224a">Draft to law</text></svg>';
const FINAL_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Bills become laws"><title>Bills become laws</title><desc>A bill moves from draft to committee to both chambers to the president</desc><rect x="8" y="8" width="464" height="284" rx="16" fill="#eef5ff"/><text x="240" y="150" text-anchor="middle" font-size="24" fill="#12224a">Draft to law</text></svg>';
const REPLY = 'A bill is drafted, reviewed in committees, debated and voted on in both chambers, then signed or vetoed by the president.';
const QUESTION = 'Explain how a bill becomes a law.';

function payload(extra) {
  return Object.assign({
    ok: true, session_id: 'qa-chat-diagrams-1', transcript: QUESTION, session_title: 'How a bill becomes a law',
    reply: REPLY, quiz: null, blocks: [], diagram: null, diagram_engine: null, diagram_job: null,
    visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: 'high',
    reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto', sources: [], tools_used: [],
    review_items: [], practice_states: {}, speech_timing: null, tts_error: null,
    user_message_id: 9100, assistant_message_id: 9101
  }, extra || {});
}

const SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai:not(.is-working)');
  if (!row) return null;
  const slot = row.querySelector('.diagram-slot');
  const card = slot && slot.querySelector('.diagram-card');
  const svg = card && card.querySelector('svg');
  const text = row.querySelector('.ai-text');
  const pending = row.querySelector('.diagram-pending');
  const cr = card && card.getBoundingClientRect(), tr = text && text.getBoundingClientRect();
  return {
    rowClass: row.className,
    caption: text ? text.textContent : '',
    slot: !!slot,
    busy: slot ? slot.getAttribute('aria-busy') : null,
    pending: !!pending,
    pendingText: pending ? pending.textContent.replace(/\\s+/g, ' ').trim().slice(0, 90) : '',
    cards: row.querySelectorAll('.diagram-card').length,
    svgs: row.querySelectorAll('.diagram-card svg').length,
    label: svg ? svg.getAttribute('aria-label') : '',
    viewBox: svg ? svg.getAttribute('viewBox') : '',
    role: svg ? svg.getAttribute('role') : '',
    rawMarkers: /\\[\\[(?:DIAGRAM|QUIZ|STUDY)\\]\\]/.test(row.textContent),
    cardAfterCaption: !!(slot && text && slot.getBoundingClientRect().top >= text.getBoundingClientRect().bottom - 1),
    slotInsideBody: !!(slot && slot.closest('.ai-body')),
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

async function installMock(c, chatPayload, mode) {
  await c.ev(`(() => {
    window.__origFetch = window.fetch;
    window.__dgMode = ${JSON.stringify(mode || 'pending-first')};
    window.__dgPolls = 0;
    window.__chatPayload = ${JSON.stringify(chatPayload)};
    window.__finalSvg = ${JSON.stringify(FINAL_SVG)};
    window.fetch = function(url, opts) {
      const u = String(url);
      if (u.indexOf('/api/progress') === 0) return Promise.resolve(new Response(JSON.stringify({
        ok: true, id: 'qa-diagram-progress', phase: 'writing', thinking: '', thinking_chars: 0,
        answer_chars: 120, events: 2, elapsed: 0.2, done: false, effort: 'high',
        reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto'
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      if (u === '/api/chat') return Promise.resolve(new Response(JSON.stringify(window.__chatPayload), {
        status: 200, headers: { 'Content-Type': 'application/json' }
      }));
      if (u.indexOf('/api/diagram_job') === 0) {
        window.__dgPolls++;
        if (window.__dgMode === 'failed') return Promise.resolve(new Response(JSON.stringify({ ok: true, status: 'failed', diagram: null }), {
          status: 200, headers: { 'Content-Type': 'application/json' }
        }));
        if (window.__dgMode === 'pending-first' && window.__dgPolls < 3) return Promise.resolve(new Response(JSON.stringify({ ok: true, status: 'pending', diagram: null }), {
          status: 200, headers: { 'Content-Type': 'application/json' }
        }));
        return Promise.resolve(new Response(JSON.stringify({ ok: true, status: 'ready', diagram: window.__finalSvg }), {
          status: 200, headers: { 'Content-Type': 'application/json' }
        }));
      }
      return window.__origFetch.apply(this, arguments);
    };
    return true;
  })()`);
}

async function sendQuestion(c, question) {
  await c.ev(`(() => {
    hideWelcome();
    try { const m = document.getElementById('starterSkipBtn'); if (m) m.click(); } catch (e) {}
    const i = document.getElementById('input');
    i.value = ${JSON.stringify(question)};
    i.dispatchEvent(new Event('input', { bubbles: true }));
    document.getElementById('sendBtn').click();
    return true;
  })()`);
}

(async () => {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_chat_diagrams_qa' });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // Scenario A: tutor includes a valid draft diagram in a normal chat reply.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await installMock(c, payload({ diagram: ROUGH_SVG, diagram_engine: 'pi-pending', diagram_job: 'qa-diagram-job-pending', assistant_message_id: 9101 }), 'pending-first');
    await sendQuestion(c, QUESTION);
    const drafted = await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot .diagram-card svg')", 5000);
    await sleep(120);
    const rough = await c.ev(SNAP);
    await c.shot('chat-diagram-draft-light');
    check('Normal chat reply shows the valid diagram draft immediately as part of the answer, beneath the prominent explanation, with no raw markers or placeholder skeleton',
      drafted && rough && rough.cards === 1 && rough.svgs === 1 && rough.label === 'Interactive diagram: Draft bill steps. Tap any part to explore it.' && rough.viewBox === '0 0 320 200' && rough.role === 'group' && !rough.pending && rough.slot && rough.slotInsideBody && rough.cardAfterCaption && /\bvisual-answer\b/.test(rough.rowClass) && rough.caption === REPLY && !rough.rawMarkers,
      JSON.stringify(rough));
    check('Illustrator upgrade keeps the chat reply occupied while polling',
      rough && rough.busy === 'true' && (await c.ev("window.__dgPolls >= 0")) === true,
      JSON.stringify({ busy: rough && rough.busy }));

    await c.ev("window.__dgMode = 'ready'; true");
    const upgraded = await c.waitFor("(() => { const s=document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot svg'); return !!s && /^Interactive diagram: Bills become laws\\./.test(s.getAttribute('aria-label') || ''); })()", 7000);
    await sleep(180);
    const final = await c.ev(SNAP);
    await c.shot('chat-diagram-final-light');
    check('Polished diagram replaces the draft in place without duplicating cards, clearing aria-busy and keeping the caption intact',
      upgraded && final && final.cards === 1 && final.svgs === 1 && final.label === 'Interactive diagram: Bills become laws. Tap any part to explore it.' && final.viewBox === '0 0 480 300' && final.busy === null && !final.pending && final.caption === REPLY && final.cardAfterCaption && !final.rawMarkers,
      JSON.stringify(final));

    // Scenario B: illustrator failure keeps the valid draft instead of blanking the diagram.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await installMock(c, payload({ diagram: ROUGH_SVG, diagram_engine: 'pi-pending', diagram_job: 'qa-diagram-job-failed', assistant_message_id: 9102 }), 'failed');
    await sendQuestion(c, QUESTION);
    await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot .diagram-card svg')", 5000);
    const failedQuiet = await c.waitFor("window.__dgPolls >= 1 && (() => { const s=document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot'); return !!s && s.getAttribute('aria-busy') === null; })()", 4000);
    await sleep(140);
    const failed = await c.ev(SNAP);
    check('Failed illustrator upgrade keeps the valid draft diagram, removes the busy state and never shows a blank card',
      failedQuiet && failed && failed.cards === 1 && failed.svgs === 1 && failed.label === 'Interactive diagram: Draft bill steps. Tap any part to explore it.' && failed.busy === null && !failed.pending && failed.caption === REPLY && !failed.rawMarkers,
      JSON.stringify(failed));

    // Scenario C: server-queued automatic diagram for a text-only explanation reply.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await installMock(c, payload({ diagram: null, diagram_engine: 'pi-pending', diagram_job: 'qa-diagram-job-auto', assistant_message_id: 9103 }), 'pending-first');
    await sendQuestion(c, QUESTION);
    const autoRow = await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot .diagram-pending')", 5000);
    await sleep(120);
    const autoPending = await c.ev(SNAP);
    await c.shot('chat-diagram-auto-pending-light');
    check('Automatic text-mode diagram queues in normal chat with the sketching placeholder beneath the prominent explanation while the illustrator works',
      autoRow && autoPending && autoPending.slot && autoPending.pending && /Illustrator is sketching this diagram/.test(autoPending.pendingText) && autoPending.svgs === 0 && autoPending.cards === 1 && /\bvisual-answer\b/.test(autoPending.rowClass) && autoPending.cardAfterCaption && autoPending.caption === REPLY && !autoPending.rawMarkers,
      JSON.stringify(autoPending));
    await c.ev("window.__dgMode = 'ready'; true");
    const autoDone = await c.waitFor("(() => { const s=document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot svg'); return !!s && /^Interactive diagram: Bills become laws\\./.test(s.getAttribute('aria-label') || ''); })()", 7000);
    await sleep(160);
    const autoFinal = await c.ev(SNAP);
    check('Queued in-chat diagram resolves into one polished card in the same reply with no leftover placeholder',
      autoDone && autoFinal && autoFinal.cards === 1 && autoFinal.svgs === 1 && autoFinal.label === 'Interactive diagram: Bills become laws. Tap any part to explore it.' && !autoFinal.pending && autoFinal.caption === REPLY && autoFinal.cardAfterCaption && !autoFinal.rawMarkers,
      JSON.stringify(autoFinal));

    // Scenario D: dark mobile fit.
    await c.viewport(390, 844, true, 3);
    await c.load('dark', '', { 'zivo-voice': 'off' });
    await installMock(c, payload({ diagram: ROUGH_SVG, diagram_engine: 'pi-pending', diagram_job: 'qa-diagram-job-mobile', assistant_message_id: 9104 }), 'pending-first');
    await sendQuestion(c, QUESTION);
    await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .diagram-slot .diagram-card svg')", 5000);
    await sleep(140);
    const mobile = await c.ev(SNAP);
    await c.shot('chat-diagram-draft-mobile-dark');
    check('390 px dark mobile keeps the in-chat diagram inside the viewport beneath the prominent explanation with no horizontal overflow',
      mobile && mobile.cards === 1 && mobile.label === 'Interactive diagram: Draft bill steps. Tap any part to explore it.' && mobile.cardAfterCaption && mobile.sw <= mobile.vw + 1 && mobile.slotInsideBody,
      JSON.stringify(mobile));

    check('no uncaught page exceptions across in-chat diagram QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
    check('no console errors across in-chat diagram QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
    const badNet = c.netFail.filter(x => !/diagram_job/.test(x));
    check('no unexpected failed network requests across in-chat diagram QA', badNet.length === 0, badNet.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\\n - ' + failures.join('\\n - ')); process.exitCode = 1; }
})();
