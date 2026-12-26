#!/usr/bin/env node
/* Keep learning topic mastery roadmap browser QA.
 * Verifies:
 *  1) Starting "photosynthesis" shows the Keep learning mastery tracker with topic,
 *     progress bar, 3 prioritized next-step chips with role badges, and collapsible map.
 *  2) Expanding the roadmap displays every subtopic, statuses, Got it/Revisit buttons,
 *     and the inline Add subtopic form.
 *  3) Answering a quiz wrong marks the subtopic "Needs review" live and puts it first;
 *     clicking Got it / adding a subtopic updates the bar & counts live via API.
 *  4) Reopening history hydrates the live roadmap on the latest reply only (older replies
 *     show plain chips with no duplicate progress tracker).
 *  5) A greeting ("Hi, how are you?") with a >100 char reply renders NO Keep learning group.
 *  6) Dark 390 px mobile renders the tracker, expanded map, and wrapped chips cleanly
 *     with zero horizontal overflow and flat neutral chip styling. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_keep_learning_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 1200) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const makePath = (items, currentId) => {
  const mastered = items.filter(x => x.status === 'mastered').length;
  const needs_review = items.filter(x => x.status === 'needs_review').length;
  const in_progress = items.filter(x => x.status === 'in_progress').length;
  const coveredOnly = items.filter(x => x.status === 'covered').length;
  const remaining = items.filter(x => x.status === 'todo').length;
  const covered = coveredOnly + mastered;
  const total = items.length;
  const next_steps = [];
  items.filter(x => x.status === 'needs_review').forEach(x => {
    if (next_steps.length < 3) next_steps.push({ id: x.id, title: x.title, role: 'review', status: x.status, prompt: 'Let us revisit ' + x.title + ' with a fresh example and check it again.' });
  });
  items.filter(x => x.status === 'todo' || x.status === 'in_progress').forEach(x => {
    if (next_steps.length < 3) next_steps.push({ id: x.id, title: x.title, role: 'next', status: x.status, prompt: x.prompt });
  });
  items.filter(x => x.status === 'covered').forEach(x => {
    if (next_steps.length < 3) next_steps.push({ id: x.id, title: x.title, role: 'check', status: x.status, prompt: 'Quiz me on ' + x.title + ' to make sure I really know it.' });
  });
  if (next_steps.length < 3 && mastered === total) {
    next_steps.push({ id: '', title: 'Final check', role: 'recap', status: 'mastered', prompt: 'Give me a mixed final quiz covering all parts of Photosynthesis.' });
    next_steps.push({ id: '', title: 'Cheat sheet', role: 'recap', status: 'mastered', prompt: 'Make a compact summary sheet and flashcards for all of Photosynthesis.' });
    next_steps.push({ id: '', title: 'What next', role: 'connect', status: 'mastered', prompt: 'What related topic should I learn next after mastering Photosynthesis?' });
  }
  return {
    topic: 'Photosynthesis',
    status: mastered === total ? 'complete' : (remaining === 0 && in_progress === 0 && needs_review === 0 ? 'covered' : 'learning'),
    current_id: currentId || '',
    items: items.map(x => Object.assign({}, x)),
    summary: {
      total, covered, mastered, needs_review, in_progress, remaining,
      unchecked: total - mastered,
      coverage_pct: Math.round(100 * covered / total),
      mastery_pct: Math.round(100 * mastered / total),
      all_covered: remaining === 0 && in_progress === 0 && needs_review === 0,
      all_mastered: mastered === total
    },
    next_steps
  };
};

const INSTALL = `(() => {
  if (window.__klOrigFetch) window.fetch = window.__klOrigFetch;
  window.__klOrigFetch = window.fetch;
  const makePath = ${makePath.toString()};
  const baseItems = () => ([
    { id: 'overview', title: 'Purpose and overall equation', status: 'covered', kind: 'core', prompt: 'Walk me through what photosynthesis does and its overall equation.' },
    { id: 'structure', title: 'Leaf and chloroplast structure', status: 'todo', kind: 'core', prompt: 'Explain the parts of a leaf and chloroplast where photosynthesis happens.' },
    { id: 'light-reactions', title: 'Light-dependent reactions', status: 'todo', kind: 'core', prompt: 'How do the light-dependent reactions make ATP and NADPH?' },
    { id: 'calvin-cycle', title: 'Calvin cycle', status: 'todo', kind: 'core', prompt: 'Walk me through the steps of the Calvin cycle.' },
    { id: 'limiting-factors', title: 'Limiting factors and rate', status: 'todo', kind: 'detail', prompt: 'What factors limit the rate of photosynthesis and why?' },
    { id: 'misconceptions', title: 'Common misconceptions', status: 'todo', kind: 'misconception', prompt: 'What misconceptions do people have about photosynthesis?' }
  ]);
  window.__kl = { mode: 'topic', items: baseItems(), chatBodies: [], lpActions: [] };
  const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
  window.fetch = function (url, opts) {
    const u = String(url);
    const method = ((opts && opts.method) || 'GET').toUpperCase();
    let body = null; try { body = opts && typeof opts.body === 'string' ? JSON.parse(opts.body) : null; } catch (e) {}
    if (u === '/api/chat' && method === 'POST') {
      window.__kl.chatBodies.push(body);
      const sid = body.session_id || 'kl-session';
      if (window.__kl.mode === 'greeting') {
        // Deliberately omit followups so the client fallback runs on a >100 char greeting reply.
        return Promise.resolve(json({
          ok: true, session_id: sid, assistant_message_id: 8101, user_message_id: 8100,
          session_title: 'Hello',
          reply: "I'm doing well! Anything on your mind today, Terraform, a work problem, or a new topic you want to learn about?",
          quiz: null, diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'low',
          sources: [], blocks: [], review_items: []
        }));
      }
      if (body.learning_path_item_id) {
        const hit = window.__kl.items.find(x => x.id === body.learning_path_item_id);
        if (hit && hit.status === 'todo') hit.status = 'covered';
      }
      const lp = makePath(window.__kl.items, body.learning_path_item_id || 'overview');
      return Promise.resolve(json({
        ok: true, session_id: sid,
        assistant_message_id: 8000 + window.__kl.chatBodies.length * 2,
        user_message_id: 7999 + window.__kl.chatBodies.length * 2,
        session_title: 'Photosynthesis',
        reply: 'Photosynthesis lets plants convert light energy into chemical energy inside chloroplasts using water and carbon dioxide.',
        quiz: {
          question: 'Which products leave photosynthesis as stored energy and gas?',
          options: ['Glucose and oxygen', 'Water and ATP', 'Carbon dioxide and oxygen', 'Nitrogen and glucose'],
          answer: 0,
          explanation: 'Plants store energy in glucose and release oxygen as a byproduct.'
        },
        diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'high',
        sources: [], blocks: [], review_items: [],
        learning_path: lp,
        learning_paths_archive: [],
        followups: lp.next_steps.map(x => x.prompt),
        followup_items: lp.next_steps.map(x => ({ text: x.prompt, item_id: x.id, title: x.title, role: x.role, status: x.status }))
      }));
    }
    if (u === '/api/quiz_answer' && method === 'POST') {
      const target = window.__kl.items.find(x => x.id === 'overview');
      if (target) target.status = body.answer === 0 ? 'mastered' : 'needs_review';
      const lp = makePath(window.__kl.items, target ? target.id : 'overview');
      return Promise.resolve(json({
        ok: true, session_id: body.session_id, message_id: body.message_id, answer: body.answer,
        correct: body.answer === 0, correct_answer: 0, learning_path: lp,
        explanation: 'Plants store energy in glucose and release oxygen.'
      }));
    }
    const lpMatch = u.match(/^\\/api\\/sessions\\/([^/]+)\\/learning_path$/);
    if (lpMatch && method === 'POST') {
      window.__kl.lpActions.push(body);
      if (body.action === 'set_status') {
        const it = window.__kl.items.find(x => x.id === body.item_id);
        if (it) it.status = body.status;
      } else if (body.action === 'add_item') {
        window.__kl.items.push({ id: 'photorespiration', title: body.title, status: 'todo', kind: 'detail', prompt: 'Teach me ' + body.title + ' in Photosynthesis.' });
      } else if (body.action === 'reset') {
        window.__kl.items.forEach(x => { x.status = 'todo'; });
      }
      const lp = makePath(window.__kl.items, '');
      return Promise.resolve(json({
        ok: true, session_id: decodeURIComponent(lpMatch[1]),
        learning_path: lp, learning_paths_archive: [],
        followups: lp.next_steps.map(x => x.prompt),
        followup_items: lp.next_steps.map(x => ({ text: x.prompt, item_id: x.id, title: x.title, role: x.role, status: x.status }))
      }));
    }
    if (u === '/api/sessions' && method === 'GET') return Promise.resolve(json({ ok: true, sessions: [] }));
    if (u === '/api/sessions/kl-hist' && method === 'GET') {
      const histItems = baseItems();
      histItems[0].status = 'mastered';
      histItems[1].status = 'covered';
      const lp = makePath(histItems, 'light-reactions');
      return Promise.resolve(json({
        ok: true,
        session: { id: 'kl-hist', title: 'Photosynthesis', preview: 'Photosynthesis', message_count: 4, created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:05:00Z', goal_space_id: null },
        persona: 'default', goal_space: null, documents: [],
        learning_path: lp, learning_paths_archive: [],
        messages: [
          { id: 7000, turn_index: 1, role: 'user', content: 'photosynthesis', attachments: [], sources: [], blocks: [], followups: [], code_reviews: {}, practice_states: {}, review_items: [] },
          { id: 7001, turn_index: 1, role: 'assistant', content: 'Overview of photosynthesis.', quiz: null, diagram: null, reasoning_effort: 'high', sources: [], blocks: [], followups: ['Explain leaf and chloroplast structure.'], code_reviews: {}, practice_states: {}, review_items: [] },
          { id: 7002, turn_index: 2, role: 'user', content: 'Explain leaf and chloroplast structure.', attachments: [], sources: [], blocks: [], followups: [], code_reviews: {}, practice_states: {}, review_items: [] },
          { id: 7003, turn_index: 2, role: 'assistant', content: 'Chloroplasts contain thylakoids where light reactions happen.', quiz: null, diagram: null, reasoning_effort: 'high', sources: [], blocks: [], followups: ['Stale saved question'], code_reviews: {}, practice_states: {}, review_items: [] }
        ]
      }));
    }
    return window.__klOrigFetch.apply(this, arguments);
  };
  return true;
})()`;

const submit = q => `(() => {
  hideWelcome();
  const i = document.getElementById('input');
  i.value = ${JSON.stringify(q)};
  i.dispatchEvent(new Event('input', { bubbles: true }));
  document.getElementById('sendBtn').click();
  return true;
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 1000, out: OUT });
  try {
    await c.viewport(1440, 1000, false, 1);
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);

    // 1) Start photosynthesis -> roadmap tracker + 3 prioritized chips appear.
    await c.ev(submit('photosynthesis'));
    const ready = await c.waitFor("state === 'idle' && !inflight && !!document.querySelector('#thread .lp-tracker')", 9000);
    await sleep(220);
    const snap1 = await c.ev(`(() => {
      const box = document.querySelector('#thread .reply-followups.has-roadmap');
      const tr = box ? box.querySelector('.lp-tracker') : null;
      const chips = box ? Array.from(box.querySelectorAll('.followup-chip')) : [];
      return {
        hasTracker: !!tr,
        topic: tr ? (tr.querySelector('.lp-topic') || {}).textContent : '',
        meta: tr ? (tr.querySelector('.lp-meta') || {}).textContent : '',
        toggle: tr ? (tr.querySelector('.lp-toggle') || {}).textContent : '',
        expanded: tr ? tr.querySelector('.lp-toggle').getAttribute('aria-expanded') : null,
        chips: chips.map(ch => ({ role: (ch.querySelector('.followup-chip-role') || {}).textContent || '', text: (ch.querySelector('.followup-chip-text') || {}).textContent || '', shadow: getComputedStyle(ch).boxShadow })),
        sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    await c.shot('kl-live-collapsed-light');
    check('Starting photosynthesis renders Keep learning tracker with topic, progress, and 3 prioritized role-badged chips',
      ready && snap1.hasTracker && snap1.topic === 'Photosynthesis' && snap1.meta.includes('1 of 6 covered') &&
      snap1.expanded === 'false' && snap1.chips.length === 3 && snap1.chips.every(ch => ch.role === 'Up next' && ch.shadow === 'none') &&
      snap1.sw <= snap1.vw,
      JSON.stringify(snap1));

    // 2) Expand roadmap -> see all 6 subtopics; add one subtopic; mark structure Got it.
    await c.ev("document.querySelector('#thread .lp-toggle').click(); true");
    await sleep(140);
    await c.ev("(() => { const inp = document.querySelector('#thread .lp-add-input'); inp.value = 'Photorespiration'; document.querySelector('#thread .lp-add-btn').click(); return true; })()");
    await c.waitFor("document.querySelectorAll('#thread .lp-item').length === 7", 4000);
    await sleep(140);
    await c.ev("document.querySelectorAll('#thread .lp-item')[1].querySelector('.lp-item-mark').click(); true");
    await c.waitFor("(document.querySelector('#thread .lp-meta') || {}).textContent.includes('2 of 7 covered')", 4000);
    await sleep(150);
    const snap2 = await c.ev(`(() => {
      const tr = document.querySelector('#thread .lp-tracker');
      return {
        meta: tr.querySelector('.lp-meta').textContent,
        itemCount: tr.querySelectorAll('.lp-item').length,
        mapHidden: tr.querySelector('.lp-map').hidden,
        actions: window.__kl.lpActions,
        sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    await c.shot('kl-expanded-light');
    check('Expanding roadmap, adding a subtopic and marking Got it update live counts and keep the map open',
      !snap2.mapHidden && snap2.itemCount === 7 && snap2.meta.includes('2 of 7 covered') && snap2.meta.includes('1 mastered') &&
      snap2.actions.length === 2 && snap2.sw <= snap2.vw,
      JSON.stringify(snap2));

    // 3) Answer quiz WRONG -> overview becomes needs_review and jumps to chip #1 with Review badge!
    await c.ev("document.querySelectorAll('#thread .quiz .quiz-option')[1].click(); true");
    await c.waitFor("(document.querySelector('#thread .lp-meta') || {}).textContent.includes('1 to review')", 5000);
    await sleep(150);
    const snap3 = await c.ev(`(() => {
      const tr = document.querySelector('#thread .lp-tracker');
      const firstChip = document.querySelector('#thread .followup-chip');
      return {
        meta: tr.querySelector('.lp-meta').textContent,
        firstRole: (firstChip.querySelector('.followup-chip-role') || {}).textContent || '',
        firstText: (firstChip.querySelector('.followup-chip-text') || {}).textContent || ''
      };
    })()`);
    check('Wrong quiz answer immediately marks subtopic for review and prioritizes it first in Keep learning',
      snap3.meta.includes('1 to review') && snap3.firstRole === 'Review' && snap3.firstText.toLowerCase().includes('purpose and overall equation'),
      JSON.stringify(snap3));

    // 4) Click chip #1 -> sends learning_path_item_id and keeps only ONE live tracker on the newest reply.
    await c.ev("document.querySelector('#thread .followup-chip').click(); true");
    await c.waitFor("state === 'idle' && !inflight && window.__kl.chatBodies.length === 2", 9000);
    await sleep(200);
    const snap4 = await c.ev(`({
      sentId: window.__kl.chatBodies[1].learning_path_item_id,
      trackerCount: document.querySelectorAll('#thread .lp-tracker').length,
      aiRows: document.querySelectorAll('#thread .msg.ai:not(.is-working)').length
    })`);
    check('Clicking a roadmap chip passes learning_path_item_id and moves the single live tracker to the newest reply',
      snap4.sentId === 'overview' && snap4.trackerCount === 1 && snap4.aiRows === 2,
      JSON.stringify(snap4));

    // 5) Reopen history -> single live tracker on latest message using fresh next_steps, not stale saved chip text.
    await c.ev("openHistorySession('kl-hist')");
    await c.waitFor("state === 'idle' && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 2 && !!document.querySelector('#thread .lp-tracker')", 8000);
    await sleep(180);
    const snap5 = await c.ev(`({
      trackerCount: document.querySelectorAll('#thread .lp-tracker').length,
      meta: document.querySelector('#thread .lp-meta').textContent,
      chips: Array.from(document.querySelectorAll('#thread .msg.ai:last-child .followup-chip-text')).map(el => el.textContent)
    })`);
    check('Reopening history mounts one live tracker on the latest reply with current next_steps instead of stale chip text',
      snap5.trackerCount === 1 && snap5.meta.includes('2 of 6 covered') && snap5.meta.includes('1 mastered') &&
      !snap5.chips.includes('Stale saved question') && snap5.chips.some(t => t.toLowerCase().includes('light-dependent')),
      JSON.stringify(snap5));

    // 6) Greeting with >100 char reply and omitted followups -> NO Keep learning block!
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev("window.__kl.mode = 'greeting'; true");
    await c.ev(submit('Hi, how are you?'));
    await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1", 9000);
    await sleep(180);
    const snap6 = await c.ev(`({
      hasFollowups: !!document.querySelector('#thread .reply-followups'),
      aiText: (document.querySelector('#thread .ai-text') || {}).textContent || ''
    })`);
    await c.shot('kl-greeting-clean-light');
    check('Long greeting reply ("Hi, how are you?") renders zero Keep learning chips',
      !snap6.hasFollowups && snap6.aiText.includes('Anything on your mind today'),
      JSON.stringify(snap6));

    // 7) Dark 390 px mobile with expanded map -> fits cleanly, zero overflow.
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(submit('photosynthesis'));
    await c.waitFor("state === 'idle' && !inflight && !!document.querySelector('#thread .lp-tracker')", 9000);
    await c.ev("document.querySelector('#thread .lp-toggle').click(); true");
    await sleep(200);
    const snap7 = await c.ev(`(() => {
      const tr = document.querySelector('#thread .lp-tracker');
      const r = tr.getBoundingClientRect();
      const chips = Array.from(document.querySelectorAll('#thread .followup-chip')).map(ch => ch.getBoundingClientRect());
      return {
        theme: document.documentElement.dataset.theme,
        trRight: Math.round(r.right), trLeft: Math.round(r.left),
        chipsIn: chips.every(cr => cr.left >= 0 && cr.right <= innerWidth),
        sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    await c.shot('kl-dark-390');
    check('Dark 390 px mobile fits expanded Keep learning tracker and chips inside viewport with zero horizontal overflow',
      snap7.theme === 'dark' && snap7.trLeft >= 0 && snap7.trRight <= snap7.vw && snap7.chipsIn && snap7.sw <= snap7.vw,
      JSON.stringify(snap7));

    check('No uncaught browser errors during Keep learning QA', c.errors.length === 0 && c.consoleErrors.length === 0,
      JSON.stringify({ errors: c.errors, consoleErrors: c.consoleErrors }));
  } catch (e) {
    fail++;
    failures.push('exception: ' + (e && e.stack || e));
    console.log('FAIL  exception  ' + (e && e.stack || e));
  } finally {
    try { c.close(); } catch (e) {}
  }
  console.log('\n' + pass + ' passed, ' + fail + ' failed');
  if (fail) { console.log('FAILURES:\n' + failures.join('\n')); process.exit(1); }
  process.exit(0);
})();
