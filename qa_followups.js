#!/usr/bin/env node
/* Pi-generated follow-up questions QA.
 * Mocked /api/chat and session detail verify the Keep learning group in live
 * replies, clicking a suggestion starts a new chat turn, reopened history
 * shows stored followups, omitted followups get generic fallback prompts,
 * empty followups hide the group, and Dark 390 px fits cleanly. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_followups_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 1400) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 700) : '')); }
}

const QUESTIONS = [
  'How does chlorophyll absorb light?',
  'What limits the rate of photosynthesis?',
  'How is photosynthesis linked to respiration?'
];
const HIST_QUESTIONS = [
  'Why do plants look green?',
  'How do light reactions make ATP?',
  'What happens during the Calvin cycle?'
];
const REPLY = 'Photosynthesis lets plants turn light energy into chemical energy with chlorophyll, water and carbon dioxide.';
const SECOND_REPLY = 'Chlorophyll absorbs mostly red and blue light and reflects green light, which is why leaves look green.';
const MOBILE_QUESTIONS = [
  'How do chlorophyll molecules absorb red and blue light and reflect green light?',
  'What limits the rate of photosynthesis in a plant on a hot bright day?'
];
const FALLBACK = [
  'Can you give me a concrete example of this?',
  'If this idea scaled up, what bigger system would work the same way?',
  'What is the part people most often get wrong?'
];

const INSTALL = `(() => {
  if (window.__fuOrigFetch) { window.fetch = window.__fuOrigFetch; }
  window.__fuOrigFetch = window.fetch;
  window.__fu = { mode: 'followups', chatBodies: [], chatCalls: 0 };
  const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
  window.fetch = function (url, opts) {
    const u = String(url);
    const method = ((opts && opts.method) || 'GET').toUpperCase();
    let body = null; try { body = opts && typeof opts.body === 'string' ? JSON.parse(opts.body) : null; } catch (e) {}
    if (u === '/api/chat' && method === 'POST') {
      window.__fu.chatBodies.push(body);
      window.__fu.chatCalls++;
      const sid = body.session_id || 'fu-session';
      if (window.__fu.mode === 'empty') {
        return Promise.resolve(json({
          ok: true, session_id: sid, assistant_message_id: 9401, user_message_id: 9400,
          session_title: 'Hello', reply: 'Hi there! How can I help you today?', quiz: null, diagram: null, diagram_job: null,
          audio_b64: null, reasoning_effort: 'low', sources: [], blocks: [], followups: [], review_items: []
        }));
      }
      if (window.__fu.mode === 'mobile') {
        return Promise.resolve(json({
          ok: true, session_id: 'fu-mobile', assistant_message_id: 9601, user_message_id: 9600,
          session_title: 'Photosynthesis', reply: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, diagram_job: null,
          audio_b64: null, reasoning_effort: 'high', sources: [], blocks: [], review_items: [],
          followups: ${JSON.stringify(MOBILE_QUESTIONS)}
        }));
      }
      if (window.__fu.mode === 'missing' || window.__fu.chatCalls > 1) {
        const payload = {
          ok: true, session_id: sid, assistant_message_id: 9401 + window.__fu.chatCalls, user_message_id: 9400 + window.__fu.chatCalls,
          session_title: 'Photosynthesis', reply: window.__fu.chatCalls > 1 ? ${JSON.stringify(SECOND_REPLY)} : ${JSON.stringify(REPLY)},
          quiz: null, diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'high',
          sources: [], blocks: window.__fu.chatCalls > 1 ? [] : [{ type: 'steps', title: 'Photosynthesis', steps: [
            { title: 'Capture light', detail: 'Chlorophyll absorbs light energy.' },
            { title: 'Build sugar', detail: 'Carbon dioxide and water become glucose.' }
          ] }], review_items: []
        };
        if (window.__fu.mode === 'followups' && window.__fu.chatCalls > 1) payload.followups = ['What pigment absorbs red light?', 'Why do plants need water?'];
        return Promise.resolve(json(payload));
      }
      return Promise.resolve(json({
        ok: true, session_id: sid, assistant_message_id: 9401, user_message_id: 9400,
        session_title: 'Photosynthesis', reply: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, diagram_job: null,
        audio_b64: null, reasoning_effort: 'high', sources: [], blocks: [{ type: 'steps', title: 'Photosynthesis', steps: [
          { title: 'Capture light', detail: 'Chlorophyll absorbs light energy.' },
          { title: 'Build sugar', detail: 'Carbon dioxide and water become glucose.' }
        ] }], followups: ${JSON.stringify(QUESTIONS)}, review_items: []
      }));
    }
    if (u === '/api/sessions' && method === 'GET') {
      return Promise.resolve(json({ ok: true, sessions: [] }));
    }
    if (u === '/api/sessions/fu-hist' && method === 'GET') {
      return Promise.resolve(json({
        ok: true,
        session: { id: 'fu-hist', title: 'Photosynthesis chat', preview: ${JSON.stringify(REPLY)}, message_count: 2, created_at: '2026-12-25T10:00:00Z', updated_at: '2026-12-25T10:01:00Z', goal_space_id: null },
        persona: 'default', goal_space: null, documents: [],
        messages: [
          { id: 9500, turn_index: 1, role: 'user', content: 'How does photosynthesis work?', attachments: [], sources: [], blocks: [], followups: [], code_reviews: {}, practice_states: {}, review_items: [] },
          { id: 9501, turn_index: 1, role: 'assistant', content: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, reasoning_effort: 'high', sources: [], blocks: [], followups: ${JSON.stringify(HIST_QUESTIONS)}, code_reviews: {}, practice_states: {}, review_items: [] }
        ]
      }));
    }
    return window.__fuOrigFetch.apply(this, arguments);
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
  const rows = Array.from(document.querySelectorAll('#thread .msg.ai:not(.is-working):not(.streaming-answer)'));
  const row = rows[rows.length - 1] || null;
  const box = row ? row.querySelector('.reply-followups') : null;
  const chips = box ? Array.from(box.querySelectorAll('.followup-chip')) : [];
  const actions = row ? row.querySelector('.reply-actions') : null;
  const practice = row ? row.querySelector('.reply-practice') : null;
  const quiz = row ? row.querySelector('.quiz') : null;
  const blocks = row ? row.querySelector('.study-blocks') : null;
  const rr = el => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
  const chipStyle = chips[0] ? getComputedStyle(chips[0]) : null;
  const boxStyle = box ? getComputedStyle(box) : null;
  return {
    state, inflight, rows: rows.length,
    aiText: row ? (row.querySelector('.ai-text') || {}).textContent || '' : '',
    rowClass: row ? row.className : '',
    boxClass: box ? box.className : '',
    boxVisible: box ? boxStyle.visibility !== 'hidden' && boxStyle.opacity !== '0' && boxStyle.display !== 'none' : false,
    boxAria: box ? box.getAttribute('aria-label') : null,
    kicker: box ? (box.querySelector('.reply-followups-kicker') || {}).textContent || '' : '',
    chips: chips.map(c => c.textContent.trim()),
    chipTitles: chips.map(c => c.getAttribute('title') || c.getAttribute('aria-label') || ''),
    chipAria: chips.map(c => c.getAttribute('aria-label') || ''),
    chipStyle: chipStyle ? { bg: chipStyle.backgroundColor, border: chipStyle.borderTopColor, color: chipStyle.color, shadow: chipStyle.boxShadow, radius: chipStyle.borderRadius, fontSize: chipStyle.fontSize } : null,
    boxRect: rr(box), chipRects: chips.map(rr), actionsRect: rr(actions), practiceRect: rr(practice), quizRect: rr(quiz), blocksRect: rr(blocks),
    order: {
      beforeActions: !!(box && actions && box.getBoundingClientRect().top < actions.getBoundingClientRect().top),
      beforePractice: !!(box && practice && box.getBoundingClientRect().top < practice.getBoundingClientRect().top),
      actionsBeforePractice: !!(actions && practice && actions.getBoundingClientRect().top <= practice.getBoundingClientRect().top),
      quizBeforeFollowups: !!(quiz && box && quiz.getBoundingClientRect().bottom <= box.getBoundingClientRect().top + 2),
      blocksBeforeFollowups: !!(blocks && box && blocks.getBoundingClientRect().bottom <= box.getBoundingClientRect().top + 2)
    },
    chatBodies: window.__fu.chatBodies,
    userTexts: Array.from(document.querySelectorAll('#thread .msg.user .bubble')).map(b => b.textContent.trim()),
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 1000, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}
    await c.viewport(1440, 1000, false, 1);
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);

    // 1) Live Light reply: Pi followups render as Keep learning chips in order.
    await c.ev(submit('How does photosynthesis work?'));
    const ready = await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .reply-followups') && !document.querySelector('#thread .msg.ai .reply-followups').classList.contains('reveal-gate')", 9000);
    await sleep(200);
    const live = await c.ev(SNAP);
    await c.shot('followups-live-light');
    check('Live substantive reply shows 2-3 Pi-generated Keep learning suggestions as visible clickable chips directly after the explanation content and before reply actions',
      ready && live.state === 'idle' && live.chatBodies.length === 1 && live.chatBodies[0].text === 'How does photosynthesis work?' &&
      live.boxVisible && live.boxAria === 'Keep learning' && live.kicker === 'Keep learning' && live.boxClass.includes('reply-followups') &&
      live.chips.length === 3 && JSON.stringify(live.chips) === JSON.stringify(QUESTIONS) &&
      live.order.blocksBeforeFollowups && live.order.beforeActions && live.order.actionsBeforePractice && live.order.beforePractice &&
      live.chipStyle && live.chipStyle.shadow === 'none' && live.chipStyle.bg !== 'rgba(0, 0, 0, 0)' && live.chipStyle.border !== 'rgba(0, 0, 0, 0)' &&
      live.chipStyle.radius === '12px' && /^rgb\(/.test(live.chipStyle.bg) && /^rgb\(/.test(live.chipStyle.border) &&
      live.chipRects.length === 3 && live.chipRects.every(r => r.l >= 0 && r.r <= live.vw) && live.sw <= live.vw,
      JSON.stringify(live));

    // 2) Clicking a suggestion starts a normal new chat turn with that question.
    await c.ev("document.querySelector('#thread .msg.ai .reply-followups .followup-chip').click(); true");
    const second = await c.waitFor("state === 'idle' && !inflight && window.__fu.chatBodies.length === 2 && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 2", 9000);
    await sleep(180);
    const clicked = await c.ev(SNAP);
    await c.shot('followups-clicked-light');
    check('Clicking a suggestion sends its text as the next learner turn and renders the next reply with its own followups',
      second && clicked.chatBodies.length === 2 && clicked.chatBodies[1].text === QUESTIONS[0] &&
      clicked.userTexts.length === 2 && clicked.userTexts[1] === QUESTIONS[0] &&
      clicked.rows === 2 && clicked.aiText.includes('Chlorophyll absorbs mostly red and blue') &&
      JSON.stringify(clicked.chips) === JSON.stringify(['What pigment absorbs red light?', 'Why do plants need water?']) &&
      clicked.boxVisible && clicked.sw <= clicked.vw && clicked.state === 'idle',
      JSON.stringify({ second, bodies: clicked.chatBodies, users: clicked.userTexts, rows: clicked.rows, text: clicked.aiText, chips: clicked.chips, state: clicked.state }));

    // 3) Reopening history renders the saved suggestions, not generic fallback text.
    await c.ev("openHistorySession('fu-hist')");
    const histReady = await c.waitFor("state === 'idle' && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .reply-followups')", 8000);
    await sleep(180);
    const hist = await c.ev(SNAP);
    await c.shot('followups-history-light');
    check('Reopening a saved chat hydrates its stored follow-up questions as visible Keep learning chips with no reveal gate',
      histReady && hist.boxVisible && !hist.boxClass.includes('reveal-gate') && JSON.stringify(hist.chips) === JSON.stringify(HIST_QUESTIONS) &&
      hist.aiText.includes('Photosynthesis lets plants') && hist.order.beforeActions && hist.chips.length === 3 &&
      hist.chipStyle && hist.chipStyle.shadow === 'none' && hist.sw <= hist.vw,
      JSON.stringify(hist));

    // 4) Omitted followups on a substantive live reply fall back to three useful generic prompts.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev("window.__fu.mode = 'missing'; true");
    await c.ev(submit('How does photosynthesis work?'));
    await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .reply-followups')", 9000);
    await sleep(150);
    const fb = await c.ev(SNAP);
    check('When Pi omits followups on a substantive explanation the client shows three clean generic fallback questions',
      fb.boxVisible && fb.chips.length === 3 && JSON.stringify(fb.chips) === JSON.stringify(FALLBACK) &&
      fb.chips.every(q => q.length <= 150 && !/[\u2014\u2013]/.test(q)) && fb.sw <= fb.vw,
      JSON.stringify({ chips: fb.chips, visible: fb.boxVisible }));

    // 5) Empty followups on a greeting hide the Keep learning group.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev("window.__fu.mode = 'empty'; true");
    await c.ev(submit('Hi'));
    await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1", 9000);
    await sleep(150);
    const greeting = await c.ev(SNAP);
    check('A greeting with empty followups renders no Keep learning group',
      greeting.rows === 1 && !greeting.boxClass && greeting.chips.length === 0 && greeting.aiText.includes('Hi there'),
      JSON.stringify({ rows: greeting.rows, boxClass: greeting.boxClass, chips: greeting.chips }));

    // 6) Dark 390 px mobile fits long follow-up questions in a flat neutral palette.
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev("window.__fu.mode = 'mobile'; true");
    await c.ev(submit('How does photosynthesis work?'));
    const darkReady = await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .reply-followups')", 9000);
    await sleep(200);
    const dark = await c.ev(SNAP);
    const darkExtra = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai:not(.is-working)');
      const bodyBg = getComputedStyle(document.body).backgroundColor;
      const boxStyle = getComputedStyle(row.querySelector('.reply-followups'));
      const chipStyle = getComputedStyle(row.querySelector('.followup-chip'));
      return { theme: document.documentElement.dataset.theme, bodyBg, boxShadow: boxStyle.boxShadow, chipBg: chipStyle.backgroundColor, chipColor: chipStyle.color, chipBorder: chipStyle.borderTopColor, chipShadow: chipStyle.boxShadow };
    })()`);
    Object.assign(dark, darkExtra);
    await c.shot('followups-dark-390');
    check('Dark 390 px mobile wraps long follow-up questions inside the viewport with flat neutral chip styling and no horizontal overflow',
      darkReady && dark.theme === 'dark' && dark.boxVisible && dark.chips.length === 2 &&
      dark.chipRects.every(r => r.l >= 0 && r.r <= dark.vw) && dark.boxRect && dark.boxRect.l >= 0 && dark.boxRect.r <= dark.vw &&
      dark.chipStyle && dark.chipStyle.shadow === 'none' && dark.chipStyle.bg !== 'rgba(0, 0, 0, 0)' && dark.chipStyle.color !== 'rgb(0, 0, 0)' &&
      dark.boxShadow === 'none' && dark.chipShadow === 'none' && dark.sw <= dark.vw && dark.state === 'idle',
      JSON.stringify({ darkReady, theme: dark.theme, bodyBg: dark.bodyBg, chips: dark.chips, chipRects: dark.chipRects, boxRect: dark.boxRect, chipStyle: dark.chipStyle, boxShadow: dark.boxShadow, chipShadow: dark.chipShadow, sw: dark.sw, vw: dark.vw }));

    check('No uncaught browser errors during follow-up QA', c.errors.length === 0 && c.consoleErrors.length === 0, JSON.stringify({ errors: c.errors, consoleErrors: c.consoleErrors }));
  } catch (e) {
    fail++;
    failures.push('exception: ' + (e && e.stack || e));
    console.log('FAIL  exception  ' + (e && e.stack || e));
  } finally {
    try { c.close(); } catch (e) {}
  }
  console.log('\\n' + pass + ' passed, ' + fail + ' failed');
  if (fail) { console.log('FAILURES:\\n' + failures.join('\\n')); process.exit(1); }
  process.exit(0);
})();
