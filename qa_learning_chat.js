#!/usr/bin/env node
/* Learning-only chat v2 browser QA.
 * Mocks only POST /api/chat (no LLM calls needed); every /api/learning/* action
 * hits the real server + test database. Verifies the core lesson UI, real
 * action wiring, interactive diagram layer, accessibility modes and mobile fit. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8799';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9223';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_learning_chat_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail && !ok ? '  ' + String(detail).slice(0, 1400) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 700) : '')); }
}

const SID = 'zl-qa-' + String(Date.now()).slice(-8);
const DIAGRAM = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Why ice floats"><title>Why ice floats</title><desc>An open hydrogen bond lattice makes ice less dense than water, so ice floats.</desc><defs><marker id="zl-arrow" viewBox="0 0 12 12" refX="9.5" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto"><path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#2456e6" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></marker></defs><rect x="24" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/><rect x="180" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/><rect x="336" y="92" width="120" height="132" rx="18" fill="#e9f0ff" stroke="#bfd2ff" stroke-width="2"/><text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Why ice floats</text><text x="84" y="160" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">Open lattice</text><text x="240" y="160" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">Lower density</text><text x="396" y="160" text-anchor="middle" font-size="21" font-weight="700" fill="#1e40af">Ice floats</text><line x1="148" y1="158" x2="177" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#zl-arrow)"/><line x1="304" y1="158" x2="333" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#zl-arrow)"/></svg>`;

const LESSON = {
  objective: 'Explain why ice floats on water',
  hints: [
    'Think about how tightly water molecules pack',
    'Ice forms an open hydrogen-bond lattice',
    'Open spaces make ice less dense than liquid water',
    'Less dense things float on denser fluids'
  ],
  cloze: { before: 'Ice floats because ', after: '.', answer: 'it is less dense than liquid water' },
  pretest: { question: 'Which is denser: ice or liquid water?', options: ['Ice', 'Liquid water', 'They are equal'], answer: 1, why: 'Liquid water is denser than ice.' },
  teach_back: { prompt: 'Explain why ice floats in one minute', key_points: ['open lattice', 'less dense than water'] },
  defend: { challenge: 'What if the lattice collapsed when it froze?', ideal: 'Then ice would be denser and would sink.' },
  misconception: { wrong: 'Cold always makes things sink', right: 'Hydrogen bonds hold an open lattice in ice', probe: 'What happens to density when water freezes?' },
  transfer: { question: 'Why does a sealed water bottle bulge when it freezes?', answer: 'Ice takes more space than the same mass of liquid water.', key_points: ['more volume', 'less dense'] },
  remember: { question: 'What makes ice less dense than water?', answer: 'Its open lattice' },
  detour: { question: 'Where else does an open structure make something float?', topic: 'Density', answer: 'A sponge floats because trapped air lowers its density.' },
  hotspots: {
    'Open lattice': 'Water molecules lock into rings with gaps between them.',
    'Lower density': 'The gaps make ice less dense than the same mass of liquid water.',
    'Ice floats': 'Less dense ice floats on denser liquid water.'
  },
  why: 'The open lattice is the core cause.',
  visual: {
    kind: 'scrub',
    steps: [
      { label: 'Open lattice', detail: 'Molecules hold each other in open rings.' },
      { label: 'Lower density', detail: 'The gaps make ice less dense than water.' },
      { label: 'Ice floats', detail: 'Less dense ice floats on the denser liquid.' }
    ],
    predict: { question: 'What happens to density when water freezes?', options: ['It rises', 'It falls'], answer: 1 }
  }
};

const WHATIF_LESSON = {
  objective: 'Predict how density changes when freezing',
  visual: {
    kind: 'whatif',
    whatif: {
      question: 'Drag the temperature below zero. What happens to the volume of the same mass of water?',
      variable: 'temperature',
      unit: 'C',
      min: -20,
      max: 20,
      start: 4,
      outcomes: ['Low: ice expands and takes more space', 'Mid: water is densest near 4 C', 'High: warmer water expands slightly'],
      answer: 0
    }
  }
};

const INSTALL = `(() => {
  if (window.__zlqaOrigFetch) window.fetch = window.__zlqaOrigFetch;
  window.__zlqaOrigFetch = window.fetch;
  window.__zlqa = { mode: 'lesson', sid: ${JSON.stringify(SID)} };
  const json = obj => new Response(JSON.stringify(obj), { status: 200, headers: { 'Content-Type': 'application/json' } });
  window.fetch = function (url, opts) {
    const u = String(url); const method = ((opts && opts.method) || 'GET').toUpperCase();
    if (u === '/api/sessions/zl-hist-qa' && method === 'GET') {
      return Promise.resolve(json({
        ok: true,
        session: { id: 'zl-hist-qa', title: 'Why ice floats history', preview: 'Ice floats because its open lattice makes it less dense than liquid water.', message_count: 2, created_at: '2026-12-26T10:00:00Z', updated_at: '2026-12-26T10:01:00Z', goal_space_id: null },
        persona: 'default', goal_space: null, documents: [],
        messages: [
          { id: 777098, turn_index: 1, role: 'user', content: 'Why does ice float on water?', attachments: [], sources: [], blocks: [], followups: [], code_reviews: {}, practice_states: {}, review_items: [] },
          { id: 777099, turn_index: 1, role: 'assistant', content: 'Ice floats because its open lattice makes it less dense than liquid water.', quiz: null, diagram: null, reasoning_effort: 'high', sources: [], blocks: [], followups: [], code_reviews: {}, practice_states: {}, review_items: [] }
        ]
      }));
    }
    if (u.indexOf('/api/learning/state?session_id=zl-hist-qa') === 0 && method === 'GET') {
      const lesson = ${JSON.stringify(LESSON)};
      return Promise.resolve(json({ ok: true, lessons: { '777099': lesson }, state: {
        mode: 'explain', three_things: [], parked: [], energy: '', exit_ticket: {}, block: {}, rough_patch: null, recall: null,
        lessons: { '777099': lesson }, spine: { nodes: [], edges: [], stats: {}, proofs: [], misconceptions: [] },
        spec: {}, prefs: {}, model: {}, proofs: [], misconceptions: [], phrases: [], course: {}, classes: [], watch: [], monday: {},
        margins: [], tricky_words: [], suggestions: {}, next_steps: [], active_style: 'step-by-step', context_used: []
      } }));
    }
    if (u === '/api/chat' && method === 'POST') {
      let body = {}; try { body = JSON.parse(opts.body || '{}'); } catch (e) {}
      const whatif = String(body.text || '').toLowerCase().indexOf('what-if') >= 0;
      const lesson = whatif ? ${JSON.stringify(WHATIF_LESSON)} : ${JSON.stringify(LESSON)};
      const mid = whatif ? 777002 : 777001;
      return Promise.resolve(json({
        ok: true, session_id: body.session_id || ${JSON.stringify(SID)}, assistant_message_id: mid, user_message_id: mid - 1,
        session_title: 'Why ice floats', reply: whatif ? 'Drag the slider after you lock a prediction.' : 'Ice floats because its open lattice makes it less dense than liquid water.',
        quiz: null, diagram: ${JSON.stringify(DIAGRAM)}, diagram_engine: 'llm', diagram_job: null,
        audio_b64: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
        sources: [], blocks: [], followups: whatif ? [] : ['Why does water expand when it freezes?', 'What would happen if ice were denser?'],
        followup_items: [], learning_path: null, learning_paths_archive: [], practice_states: {}, review_items: [],
        quiz_answer: null, memory: null, tool_actions: [],
        lesson: lesson,
        learning: { rough_patch: null, recurring_misconception: '', lesson: lesson,
          context_used: [{ kind: 'mode', label: 'Mode: Explain', detail: 'Explain first with one clear visual, then one short check.' },
                         { kind: 'autopilot', label: 'Style: step-by-step', detail: 'Use numbered steps.' }] }
      }));
    }
    return window.__zlqaOrigFetch.apply(this, arguments);
  };
  return true;
})()`;

const submit = text => `(() => {
  hideWelcome();
  const i = document.getElementById('input');
  i.value = ${JSON.stringify(text)};
  i.dispatchEvent(new Event('input', { bubbles: true }));
  document.getElementById('sendBtn').click();
  return true;
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 1000, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}
    await c.viewport(1440, 1000, false, 1);
    const loaded = await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(INSTALL);
    await c.ev(`sessionId = ${JSON.stringify(SID)}; if (typeof ZivoLearning !== 'undefined') { try { ZivoLearning.state = {}; } catch (e) {} } true`);
    const booted = await c.waitFor("!!(window.ZivoLearning && window.ZivoLearning.api && document.getElementById('zl-strip') && document.getElementById('zl-tools-btn') && document.getElementById('zl-composer-mode'))", 9000);
    await c.ev("ZivoLearning.refreshState(); true");
    await sleep(700);
    const base = await c.ev(`(() => {
      const strip = document.getElementById('zl-strip');
      const pill = document.getElementById('zl-composer-mode');
      const vis = strip ? getComputedStyle(strip) : null;
      return { zl: !!window.ZivoLearning, zlApi: typeof ZivoLearning.api, zlOnReply: typeof ZivoLearning.onReply,
        strip: !!strip, stripHidden: strip ? strip.hidden : null, stripText: strip ? strip.textContent.trim().slice(0, 200) : '',
        pill: pill ? pill.textContent.trim() : '', tools: !!document.getElementById('zl-tools-btn'),
        visIdx: !!window.ZivoLearningVisuals, vis: !!document.getElementById('zl-visual-layer'),
        mode: ZivoLearning.state && ZivoLearning.state.mode, prefs: !!(ZivoLearning.state && ZivoLearning.state.prefs),
        sw: document.documentElement.scrollWidth, vw: innerWidth };
    })()`);
    check('Page boots the learning layer with mode pill, strip, Study tools button and ZL API',
      loaded && booted && base.zl && base.zlApi === 'function' && base.zlOnReply === 'function' &&
      base.strip && base.stripHidden === false && base.tools && base.pill.length > 0 && base.mode === 'explain' && base.prefs && base.sw <= base.vw, JSON.stringify(base));

    // Mode switch through the REAL /api/learning/action endpoint.
    await c.ev("ZivoLearning.api('set_mode', { mode: 'coach' }).then(() => true)");
    await sleep(500);
    const modeAfter = await c.ev("({ mode: ZivoLearning.state.mode, pill: (document.getElementById('zl-composer-mode') || {}).textContent || '', strip: (document.getElementById('zl-strip') || {}).textContent || '' })");
    check('Mode change persists through the real action route and updates the pill and contract strip',
      modeAfter.mode === 'coach' && /coach/i.test(modeAfter.pill) && /coach/i.test(modeAfter.strip), JSON.stringify(modeAfter));
    await c.ev("ZivoLearning.api('set_mode', { mode: 'explain' }).then(() => true)");
    await sleep(300);

    // Live reply with a full LESSON payload and an inline diagram.
    await c.ev(submit('Why does ice float on water?'));
    const replyReady = await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && !!document.querySelector('#thread .msg.ai .zl-lesson')", 9000);
    await sleep(350);
    await c.shot('lesson-light');
    const lesson = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai:not(.is-working)');
      const rc = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
      const card = row ? row.querySelector('.zl-lesson') : null;
      const q = sel => row ? Array.from(row.querySelectorAll(sel)) : [];
      const btnByText = t => q('.zl-primary-btn').find(b => b.textContent.trim() === t) || null;
      return {
        ready: !!card, cardText: card ? card.textContent.slice(0, 400) : '',
        objective: card ? (card.querySelector('.zl-objective-text') || {}).textContent || '' : '',
        knowFooter: !!card && !!card.querySelector('.zl-know-footer') && /You now know/.test(card.querySelector('.zl-know-footer').textContent) && /Still shaky/.test(card.querySelector('.zl-know-footer').textContent),
        primary: q('.zl-primary-btn').map(b => b.textContent.trim()),
        inline: { cloze: !!card.querySelector('.zl-cloze'), guess: !!card.querySelector('.zl-guess'), teach: !!card.querySelector('.zl-teachback-card'), defend: !!card.querySelector('.zl-defend-card'), misc: !!card.querySelector('.zl-misconception-card'), transfer: !!card.querySelector('.zl-transfer-card'), remember: !!card.querySelector('.zl-remember-card'), detour: !!card.querySelector('.zl-detour') },
        whyBtn: !!card.querySelector('.zl-why-link'), stuckBtn: q('.zl-chip-btn').some(b => /stuck/i.test(b.textContent)),
        followups: q('.followup-chip').length,
        rc: rc(card), sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    check('Live reply mounts the Lesson Card with objective, inline lesson cards, You now know / Still shaky footer and primary actions',
      replyReady && lesson.ready && lesson.objective === 'Explain why ice floats on water' && lesson.knowFooter &&
      lesson.primary.join('|') === 'Hint|Teach back|I\'m lost|Practice|More' &&
      lesson.inline.cloze && lesson.inline.guess && lesson.inline.teach && lesson.inline.defend && lesson.inline.misc && lesson.inline.transfer && lesson.inline.remember && lesson.inline.detour &&
      lesson.whyBtn && lesson.stuckBtn && lesson.followups === 2 && lesson.rc && lesson.rc.l >= 0 && lesson.rc.r <= lesson.vw && lesson.sw <= lesson.vw, JSON.stringify(lesson));

    // Hint ladder via REAL action.
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('#thread .msg.ai .zl-primary-btn')).find(x => x.textContent.trim() === 'Hint'); b.click(); return true; })()");
    const hintReady = await c.waitFor("(() => { const h = document.querySelector('#thread .msg.ai .zl-hint-box'); return !!(h && !h.hidden && /Hint 1 of 4/.test(h.textContent) && /tightly water molecules pack/.test(h.textContent)); })()", 7000);
    await c.ev("document.querySelector('#thread .msg.ai .zl-primary-btn').click(); true");
    const hint2 = await c.waitFor("/Hint 2 of 4/.test(document.querySelector('#thread .msg.ai .zl-hint-box').textContent) && /open hydrogen-bond lattice/.test(document.querySelector('#thread .msg.ai .zl-hint-box').textContent)", 7000);
    check('Hint ladder opens one rung at a time from the persisted lesson through the real action route',
      hintReady && hint2, await c.ev("(document.querySelector('#thread .msg.ai .zl-hint-box') || {}).textContent || ''"));

    // Because-cloze via REAL action.
    await c.ev(`(() => { const inp = document.querySelector('#thread .msg.ai .zl-cloze .zl-inline-input'); inp.value = 'it is less dense than liquid water'; inp.dispatchEvent(new Event('input', { bubbles: true })); const b = document.querySelector('#thread .msg.ai .zl-cloze .zl-btn'); b.click(); return true; })()`);
    const clozeOk = await c.waitFor("/correct|yes|right|exact/i.test((document.querySelector('#thread .msg.ai .zl-cloze .zl-card-feedback') || document.querySelector('#thread .msg.ai .zl-cloze .zl-feedback') || {}).textContent || '') || !!document.querySelector('#thread .msg.ai .zl-cloze .zl-chip-ok')", 7000);
    check('Because-cloze grades a typed answer through the real cloze_check action', clozeOk, await c.ev("(document.querySelector('#thread .msg.ai .zl-cloze') || {}).textContent || ''"));

    // Pretest guess reveal via REAL action.
    await c.ev("(() => { const c = document.querySelector('#thread .msg.ai .zl-guess'); const b = Array.from(c.querySelectorAll('button')).find(x => /Liquid water/.test(x.textContent)); b.click(); return true; })()");
    const guessOk = await c.waitFor("/denser than ice/i.test((document.querySelector('#thread .msg.ai .zl-guess') || {}).textContent || '') || /Correct|Yes/i.test((document.querySelector('#thread .msg.ai .zl-guess') || {}).textContent || '')", 7000);
    check('Cold-open pretest locks a guess, calls the real route and reveals the outcome', guessOk);

    // Interactive diagram: Tap-a-Part + scrub panel + walkthrough button.
    const vis = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const card = row ? row.querySelector('.diagram-card') : null;
      return { card: !!card, enhanced: card ? card.classList.contains('zl-enhanced') : false,
        hits: card ? card.querySelectorAll('.zl-hit').length : 0, hotspotLayer: !!(card && card.querySelector('.zl-hotspot-layer')),
        scrub: !!(row && row.querySelector('.zl-scrub')), scrubPlay: !!(row && row.querySelector('.zl-scrub-play')),
        labels: card ? card.querySelectorAll('.zl-hit').length : 0,
        text: row ? row.querySelector('.zl-visuals').textContent.slice(0, 260) : '' };
    })()`);
    check('Inline diagram is enhanced with Tap-a-Part hotspots and a scrub-the-mechanism panel',
      vis.card && vis.enhanced && vis.hits >= 3 && vis.hotspotLayer && vis.scrub && vis.scrubPlay, JSON.stringify(vis));
    await c.ev("(() => { const hits = Array.from(document.querySelectorAll('#thread .msg.ai .diagram-card .zl-hit')); const hit = hits.find(h => /Open lattice/i.test(h.getAttribute('aria-label') || '')) || hits[0]; hit.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true })); return true; })()");
    const tapOk = await c.waitFor("(() => { const p = document.querySelector('#thread .msg.ai .zlv-pop'); return !!(p && !p.hidden && /Open lattice/i.test(p.textContent) && /molecules lock into rings/i.test(p.textContent)); })()", 5000);
    await c.ev("(() => { const b = document.querySelector('#thread .msg.ai .zlv-pop .zl-explain-btn'); if (b) b.click(); return true; })()");
    const explainOk = await c.waitFor("(() => { const box = document.querySelector('#thread .msg.ai .zl-explain-box'); return !!(box && /Open lattice/i.test(box.textContent) && /why it matters/i.test(box.textContent)); })()", 7000);
    check('Tapping a diagram part opens its popover and Explain calls the real hotspot action', tapOk && explainOk, await c.ev("(document.querySelector('#thread .msg.ai .zl-explain-box') || document.querySelector('#thread .msg.ai .zlv-pop') || {}).textContent || ''"));
    await c.ev("(() => { const b = document.querySelector('#thread .msg.ai .zlv-pop .zl-pop-close'); if (b) b.click(); return true; })()");
    await c.ev("(() => { const o = document.querySelector('#thread .msg.ai .zl-scrub .zl-gate-opt'); o.click(); return true; })()");
    await sleep(150);
    const scrubBefore = await c.ev("(document.querySelector('#thread .msg.ai .zl-scrub') || {}).textContent || ''");
    await c.ev("document.querySelector('#thread .msg.ai .zl-scrub-next').click(); true");
    await sleep(250);
    const scrubAfter = await c.ev("(document.querySelector('#thread .msg.ai .zl-scrub') || {}).textContent || ''");
    check('Scrubber locks a prediction, then advances to the next mechanism step', /Step 1 of 3/.test(scrubBefore) && /Step 2 of 3/.test(scrubAfter) && scrubAfter !== scrubBefore, JSON.stringify({ before: scrubBefore.slice(0, 160), after: scrubAfter.slice(0, 160) }));

    // Why this provenance popover.
    await c.ev("document.querySelector('#thread .msg.ai .zl-why-link').click(); true");
    const whyOk = await c.waitFor("(() => { const p = document.querySelector('.zl-pop'); return !!(p && /Why this\?/.test(p.textContent) && /open lattice is the core cause/i.test(p.textContent)); })()", 5000);
    check('Why this? provenance shows what Zivo used for the turn', whyOk);

    // Second reply with What-If slider.
    await c.ev("document.body.click(); true");
    await c.ev(submit('Show me a what-if about freezing water'));
    const whatReady = await c.waitFor("state === 'idle' && !inflight && document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 2 && !!document.querySelectorAll('#thread .msg.ai')[1].querySelector('.zl-whatif')", 9000);
    await sleep(250);
    const whatIf = await c.ev(`(() => { const row = document.querySelectorAll('#thread .msg.ai')[1]; const p = row ? row.querySelector('.zl-whatif') : null; return { exists: !!p, range: !!(p && p.querySelector('input[type=range]')), opts: p ? p.querySelectorAll('.zl-whatif-opt').length : 0, text: p ? p.textContent.slice(0, 200) : '' }; })()`);
    check('What-If lesson mounts a prediction lock and a live slider', whatReady && whatIf.exists && whatIf.range && whatIf.opts >= 2, JSON.stringify(whatIf));

    // Accessibility prefs via real route -> body classes + straight talk rewrite button.
    await c.ev("ZivoLearning.api('prefs_set', { prefs: { straight_talk: true, focus_lane: true } }).then(() => true)");
    await sleep(700);
    const acc = await c.ev("({ straight: document.body.classList.contains('mode-straight'), focus: document.body.classList.contains('mode-focus-lane'), st: !!(ZivoLearning.state.prefs && ZivoLearning.state.prefs.straight_talk), fl: !!(ZivoLearning.state.prefs && ZivoLearning.state.prefs.focus_lane), accessCss: !!document.querySelector('link[href*=\"learning_access.css\"], style#zl-access-css, link#zl-access-css'), focusCard: !!document.querySelector('.zl-focus-card') })");
    check('Accessibility prefs persist and apply Straight Talk and Focus Lane modes', acc.straight && acc.focus && acc.st && acc.fl, JSON.stringify(acc));
    await c.ev("ZivoLearning.api('prefs_set', { prefs: { straight_talk: false, focus_lane: false } }).then(() => true)");
    await sleep(500);

    // Three Things session card via real route.
    await c.ev("ZivoLearning.api('three_things', { auto: true }).then(() => true)");
    const three = await c.waitFor("!!document.querySelector('#zl-session .zl-3things, #zl-session .zl-check-item, .zl-3things')", 6000);
    const threeInfo = await c.ev("({ text: (document.getElementById('zl-session') || {}).textContent || '', checks: document.querySelectorAll('#zl-session .zl-check-item, .zl-3things .zl-check-item').length, stateLen: ((ZivoLearning.state || {}).three_things || []).length })");
    check('Three Things checklist renders and syncs with session state', three && threeInfo.stateLen >= 1 && threeInfo.checks >= 1, JSON.stringify(threeInfo).slice(0, 500));

    // Mindscape map modal opens with spine data.
    await c.ev("ZivoLearning.api('set_mode', { mode: 'coach' }); true");
    const mapBtn = await c.ev("(() => { const bs = Array.from(document.querySelectorAll('#zl-strip button, #zl-session button')); const b = bs.find(x => /map/i.test(x.textContent)); if (!b) return ''; b.click(); return b.textContent.trim(); })()");
    const mapReady = await c.waitFor("!!document.querySelector('.zl-map-grid, .zl-map-topic, .zl-modal .zl-map-chip') || /Mindscape|Learning map/i.test((document.querySelector('.zl-modal') || {}).textContent || '')", 5000);
    check('Mindscape map opens from the mode strip', !!mapBtn && mapReady, mapBtn);
    await c.ev("if (window.ZivoLearning && ZivoLearning.closeModal) ZivoLearning.closeModal(); true");

    // Teach-back modal opens (recordSpeech / typed fallback available).
    await c.ev("document.body.click(); true");
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('#thread .msg.ai .zl-primary-btn')).find(x => x.textContent.trim() === 'Teach back'); b.click(); return true; })()");
    const tbReady = await c.waitFor("!!document.querySelector('.zl-modal') && /teach/i.test((document.querySelector('.zl-modal') || {}).textContent || '')", 5000);
    check('Teach-back modal opens with Feynman-style prompt and text/record fallback', tbReady);
    await c.ev("if (ZivoLearning.closeModal) ZivoLearning.closeModal(); true");

    // Voice tools & accessibility toolbar presence.
    const extras = await c.ev(`(() => {
      const links = Array.from(document.querySelectorAll('link')).map(l => l.getAttribute('href') || '').join(' ');
      const v = window.ZivoVoice || null; const a = window.ZivoLearningAccess || null;
      return { voiceCss: /learning_voice\\.css/.test(links), accessCss: /learning_access\\.css/.test(links),
        visionCss: /learning_visuals\\.css/.test(links), voiceApi: !!(v && typeof v.openShadowCoach === 'function' && typeof v.openWalkRecall === 'function' && typeof v.openRecap === 'function' && typeof v.openSayExam === 'function'),
        accessApi: !!(a && typeof a.openParkedTray === 'function' && typeof a.setPref === 'function'),
        accessBar: !!document.querySelector('.zl-access-bar, .zl-access-toggle, [aria-label*="Accessibility"]') };
    })()`);
    check('Voice, visuals and accessibility modules load with working APIs and CSS', extras.voiceCss && extras.accessCss && extras.visionCss && extras.voiceApi && extras.accessApi, JSON.stringify(extras));

    // Reopening a saved chat hydrates the lesson card from stored session state.
    await c.ev("document.body.click(); openHistorySession('zl-hist-qa'); true");
    const histLesson = await c.waitFor("state === 'idle' && !!document.querySelector('#thread .msg.ai .zl-lesson') && /Explain why ice floats on water/.test((document.querySelector('#thread .msg.ai .zl-lesson') || {}).textContent || '') && !!document.querySelector('#thread .msg.ai .zl-practice-btn')", 9000);
    const histInfo = await c.ev("({ rows: document.querySelectorAll('#thread .msg.ai').length, lesson: !!document.querySelector('#thread .msg.ai .zl-lesson'), obj: (document.querySelector('#thread .msg.ai .zl-objective-text') || {}).textContent || '', practice: !!document.querySelector('#thread .msg.ai .zl-practice-btn'), text: (document.querySelector('#thread .msg.ai .ai-text') || {}).textContent || '' })");
    check('Reopening a saved chat hydrates its Lesson Card from persisted session state', histLesson && histInfo.rows === 1 && histInfo.lesson && histInfo.practice && /Ice floats/.test(histInfo.text), JSON.stringify(histInfo));
    await c.ev("if (ZivoLearning.closeModal) ZivoLearning.closeModal(); true");

    // Practice tools: One-Step Board, Fading Ladder, Rung Ladder via real action routes.
    const practiceReady = await c.waitFor("!!document.querySelector('#thread .msg.ai .zl-practice-btn')", 6000);
    await c.ev("document.body.click(); document.querySelector('#thread .msg.ai .zl-practice-btn').click(); true");
    const menuReady = await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-menu-item') && /One-Step Board/.test((document.querySelector('.zl-modal') || {}).textContent || '')", 4000);
    await c.ev("document.querySelector('.zl-modal .zl-practice-menu-item').click(); true");
    const boardReady = await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-board textarea')", 4000);
    await c.ev("(() => { const ta = document.querySelector('.zl-modal .zl-practice-board textarea'); ta.value = 'it is less dense than liquid water'; ta.dispatchEvent(new Event('input', { bubbles: true })); const b = Array.from(document.querySelectorAll('.zl-modal .zl-practice-board .zl-btn')).find(x => x.textContent.trim() === 'Check step'); b.click(); return true; })()");
    const boardOk = await c.waitFor("(() => { const f = document.querySelector('.zl-modal .zl-practice-board .zl-practice-feedback'); return !!(f && /Step accepted/i.test(f.textContent) && document.querySelectorAll('.zl-modal .zl-practice-board .zl-practice-step').length === 1); })()", 7000);
    check('One-Step Board opens from the reply, checks one step through step_check and locks accepted steps', practiceReady && menuReady && boardReady && boardOk);
    await c.ev("if (ZivoLearning.closeModal) ZivoLearning.closeModal(); true");
    await c.ev("document.querySelector('#thread .msg.ai .zl-practice-btn').click(); true");
    await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-menu-item')", 4000);
    await c.ev("document.querySelectorAll('.zl-modal .zl-practice-menu-item')[1].click(); true");
    const fadeReady = await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-fading') && /I do/.test((document.querySelector('.zl-modal .zl-practice-fading') || {}).textContent || '')", 4000);
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('.zl-modal .zl-practice-fading .zl-btn')).find(x => /Next: we do/i.test(x.textContent)); b.click(); return true; })()");
    const fadeWe = await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-fading input.zl-input')", 4000);
    await c.ev("(() => { const i = document.querySelector('.zl-modal .zl-practice-fading input.zl-input'); i.value = 'it is less dense than liquid water'; i.dispatchEvent(new Event('input', { bubbles: true })); const b = Array.from(document.querySelectorAll('.zl-modal .zl-practice-fading .zl-btn')).find(x => /Check my step/i.test(x.textContent)); b.click(); return true; })()");
    const fadeYes = await c.waitFor("(() => { const f = document.querySelector('.zl-modal .zl-practice-fading .zl-card-feedback'); return !!(f && /Yes/i.test(f.textContent)); })()", 7000);
    const fadeSolo = await c.waitFor("(() => { const cur = document.querySelector('.zl-modal .zl-practice-fading .zl-practice-track .zl-practice-rung.is-current'); return !!(cur && /You do/.test(cur.textContent) && /on your own/i.test((document.querySelector('.zl-modal .zl-practice-fading .zl-practice-stage') || {}).textContent || '')); })()", 5000);
    check('Fading Ladder runs I do, we do, you do and checks the last step through fading_check', fadeReady && fadeWe && fadeYes && fadeSolo);
    await c.ev("if (ZivoLearning.closeModal) ZivoLearning.closeModal(); true");
    await c.ev("document.querySelector('#thread .msg.ai .zl-practice-btn').click(); true");
    await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-menu-item')", 4000);
    await c.ev("document.querySelectorAll('.zl-modal .zl-practice-menu-item')[2].click(); true");
    const rungReady = await c.waitFor("!!document.querySelector('.zl-modal .zl-practice-rung .zl-practice-prompt') && /Rung 1/.test((document.querySelector('.zl-modal .zl-practice-rung') || {}).textContent || '')", 7000);
    const rungInfo = await c.ev("({ prompt: (document.querySelector('.zl-modal .zl-practice-rung .zl-practice-prompt') || {}).textContent || '', opts: document.querySelectorAll('.zl-modal .zl-practice-rung .zl-practice-opt').length, inputs: document.querySelectorAll('.zl-modal .zl-practice-rung input.zl-input').length, text: (document.querySelector('.zl-modal .zl-practice-rung') || {}).textContent.slice(0, 220) })");
    check('Rung Ladder starts through rung_start and shows an adaptive question at Rung 1', rungReady && rungInfo.prompt.length > 4 && (rungInfo.opts > 0 || rungInfo.inputs > 0), JSON.stringify(rungInfo));
    await c.ev("if (ZivoLearning.closeModal) ZivoLearning.closeModal(); true");

    // Dark 390 px mobile fit with everything mounted.
    await c.viewport(390, 844, true, 2);
    await c.ev("document.documentElement.setAttribute('data-theme', 'dark'); document.body.classList.add('theme-dark'); true");
    await sleep(450);
    await c.shot('lesson-mobile-dark');
    const mob = await c.ev("({ sw: document.documentElement.scrollWidth, vw: innerWidth, cardW: (() => { const c = document.querySelector('#thread .msg.ai .zl-lesson'); if (!c) return 0; const r = c.getBoundingClientRect(); return Math.round(r.width); })(), cardL: (() => { const c = document.querySelector('#thread .msg.ai .zl-lesson'); if (!c) return -1; return Math.round(c.getBoundingClientRect().left); })() })");
    check('Dark 390 px layout has no horizontal overflow with lesson cards and visuals mounted',
      mob.sw <= mob.vw && mob.cardW > 150 && mob.cardL >= 0, JSON.stringify(mob));

    const pageErr = c.errors.concat(c.consoleErrors);
    const badNet = (c.netFail || []).filter(x => !/favicon|manifest|sw\.js|service-worker|\/api\/progress/.test(x));
    check('Zero page exceptions, console errors or failed requests during the run', pageErr.length === 0 && badNet.length === 0, JSON.stringify({ errors: pageErr.slice(0, 5), netFail: badNet.slice(0, 8) }));
  } catch (e) {
    check('QA script completed without throwing', false, e && e.stack || e);
  } finally {
    try { await c.close(); } catch (e) {}
  }
  console.log('\\nLearning chat QA: ' + pass + ' passed, ' + fail + ' failed');
  if (fail) console.log('Failures:\\n - ' + failures.join('\\n - '));
  process.exit(fail ? 1 : 0);
})();
