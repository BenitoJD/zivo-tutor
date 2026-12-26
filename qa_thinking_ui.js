#!/usr/bin/env node
/* ChatGPT-style thinking UI QA.
 * Covers the collapsed Thinking row, on-demand live reasoning panel, keyboard/click
 * disclosure, phase/effort updates, scroll/Latest behavior, final Thought for Xs summary
 * inside the reply, Light/Dark flat surfaces, mobile fit and reduced-motion safety.
 * Uses mocked /api/progress + /api/chat so no LLM call is needed. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_thinking_ui_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 1200) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}

const CHUNKS = [
  'Reading the question and checking the ideas that explain ice density.',
  'Plan: start with the open water lattice, then connect it to the same mass taking more room.',
  'Check the labels and spacing so the diagram stays readable and never overlaps.',
  'Pick one quick check with three tempting misconceptions as wrong options.',
  'Keep the caption short and clear for a voice-only learner as well.',
  'Final pass: warm, plain wording and no long dashes anywhere in the answer.',
];
const REPLY = 'Ice floats because water expands when it freezes into an open lattice, so the same mass takes up more volume and ice is less dense than liquid water.';

const install = mode => `(() => {
  window.__thMode = ${JSON.stringify(mode || 'grow')};
  window.__th = { polls: 0, phase: 'starting', thinking: '', chunks: ${JSON.stringify(CHUNKS)}, reply: ${JSON.stringify(REPLY)}, resolveChat: null, chatBodies: [] };
  if (window.__origFetch) return true;
  window.__origFetch = window.fetch;
  window.fetch = function(url, opts) {
    const u = String(url);
    if (u.indexOf('/api/progress') === 0) {
      const st = window.__th;
      st.polls++;
      if (window.__thMode === 'grow') {
        if (st.polls >= 4) {
          st.phase = st.polls >= 60 ? 'writing' : 'thinking';
          const n = Math.max(1, st.polls - 3);
          const parts = [];
          for (let i = 0; i < n; i++) parts.push(st.chunks[i % st.chunks.length]);
          st.thinking = parts.join(' ');
        }
      }
      const payload = { ok: true, id: 'thinking-qa', phase: st.phase, thinking: st.thinking, thinking_chars: st.thinking.length, answer_chars: st.phase === 'writing' ? 220 : 0, events: st.polls, elapsed: st.polls * 0.4, done: false };
      if (st.polls >= 4) {
        payload.effort = st.polls >= 8 ? 'max' : 'high';
        payload.reasoning_why = 'math, analysis or multi-step reasoning';
        payload.reasoning_mode = 'auto';
      }
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u === '/api/chat') {
      let body = {};
      try { body = JSON.parse((opts && opts.body) || '{}'); } catch (e) {}
      window.__th.chatBodies.push(body);
      return new Promise(resolve => {
        window.__th.resolveChat = () => resolve(new Response(JSON.stringify({ ok: true, session_id: body.session_id || 'thinking-qa-sess', assistant_message_id: 8201, user_message_id: 8200, session_title: 'Why ice floats', reply: window.__th.reply, quiz: null, diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'math, analysis or multi-step reasoning', reasoning_mode: 'auto', sources: [], blocks: [], review_items: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      });
    }
    return window.__origFetch.apply(this, arguments);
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

const SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai.is-working');
  if (!row) return null;
  const head = row.querySelector('.work-head');
  const title = row.querySelector('.work-title');
  const panel = row.querySelector('.work-panel');
  const trace = row.querySelector('.work-trace');
  const stream = row.querySelector('.work-stream');
  const glyph = row.querySelector('.work-glyph');
  const chev = row.querySelector('.work-chevron svg');
  const hcs = getComputedStyle(head), tcs = getComputedStyle(title), pcs = getComputedStyle(panel), stcs = getComputedStyle(stream), gcs = getComputedStyle(glyph);
  const hr = head.getBoundingClientRect(), rr = row.getBoundingClientRect();
  const av = row.querySelector('.avatar');
  const glyphEl = row.querySelector('.work-glyph'), timeEl = row.querySelector('.work-time'), subEl = row.querySelector('.work-sub');
  const chevEl = row.querySelector('.work-chevron');
  return {
    state, mode: voiceMode,
    title: title ? title.textContent : '', phase: row.dataset.phase, open: row.dataset.open, rowClass: row.className,
    phaseText: (row.querySelector('.work-phase') || {}).textContent || '', effort: (row.querySelector('.work-effort') || {}).textContent || '',
    time: (row.querySelector('.work-time') || {}).textContent || '',
    role: head.getAttribute('role'), tabIndex: head.tabIndex, expanded: head.getAttribute('aria-expanded'), controls: head.getAttribute('aria-controls'), titleAttr: head.title,
    panelHidden: panel.hidden, panelId: panel.id, phaseClipped: (() => { const e = row.querySelector('.work-phase'); return e ? e.scrollWidth > e.clientWidth + 1 : false; })(),
    panelVisibleH: Math.round(panel.getBoundingClientRect().height), panelDisplay: pcs.display,
    traceH: Math.round(trace.getBoundingClientRect().height), traceLabel: trace.getAttribute('aria-label'), traceRole: trace.getAttribute('role'), traceTab: trace.tabIndex,
    traceScrollH: trace.scrollHeight, traceScrollTop: Math.round(trace.scrollTop), traceAtBottom: trace.scrollTop + trace.clientHeight >= trace.scrollHeight - 2,
    stream: stream.textContent, streamLen: stream.textContent.length, empty: panel.classList.contains('is-empty'), whiteSpace: stcs.whiteSpace,
    latestHidden: (() => { const l = row.querySelector('.work-latest'); return l ? l.hidden : null; })(),
    unpinned: row.classList.contains('is-unpinned'),
    headH: Math.round(hr.height), rowH: Math.round(rr.height), rowW: Math.round(rr.width),
    glyphBg: gcs.backgroundColor, glyphImg: gcs.backgroundImage, glyphShadow: gcs.boxShadow, glyphAnim: gcs.animationName,
    avatarDisplay: av ? getComputedStyle(av).display : 'none',
    glyphDisplay: glyphEl ? getComputedStyle(glyphEl).display : 'none',
    timeDisplay: timeEl ? getComputedStyle(timeEl).display : 'none',
    subDisplay: subEl ? getComputedStyle(subEl).display : 'none',
    chevDisplay: chevEl ? getComputedStyle(chevEl).display : 'none',
    headLeft: Math.round(hr.left), bodyLeft: Math.round((row.querySelector('.ai-body') || row).getBoundingClientRect().left),
    titleColor: tcs.color, titleAnim: tcs.animationName, titleBg: tcs.backgroundImage, titleFill: tcs.webkitTextFillColor || tcs.color,
    panelBg: pcs.backgroundColor, panelImg: pcs.backgroundImage, panelShadow: pcs.boxShadow, panelFilter: pcs.filter, panelBackdrop: pcs.backdropFilter, panelRadius: pcs.borderRadius,
    streamColor: stcs.color, streamFont: stcs.fontSize, streamShadow: stcs.textShadow,
    chevTransform: chev ? getComputedStyle(chev).transform : '',
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

const THOUGHT_SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai:not(.is-working)');
  if (!row) return null;
  const thought = row.querySelector('.thought-summary');
  const text = row.querySelector('.ai-text');
  if (!thought) return { hasThought: false, reply: text ? text.textContent : '' };
  const head = thought.querySelector('.thought-head');
  const label = thought.querySelector('.thought-label');
  const panel = thought.querySelector('.work-panel');
  const trace = thought.querySelector('.work-trace');
  const stream = thought.querySelector('.work-stream');
  const pcs = getComputedStyle(panel), tcs = getComputedStyle(head), lcs = getComputedStyle(label), scs = getComputedStyle(stream);
  const tr = thought.getBoundingClientRect(), xr = text ? text.getBoundingClientRect() : null;
  return {
    hasThought: true, rowClass: row.className,
    reply: text ? text.textContent : '',
    thoughtBeforeText: !!(xr && tr.top <= xr.top + 2), thoughtTop: Math.round(tr.top), textTop: xr ? Math.round(xr.top) : null,
    role: head.getAttribute('role'), tabIndex: head.tabIndex, expanded: head.getAttribute('aria-expanded'), aria: head.getAttribute('aria-label'), titleAttr: head.title || '',
    label: label.textContent, seconds: thought.dataset.thoughtSeconds, open: thought.classList.contains('is-open'),
    panelHidden: panel.hidden, panelDisplay: pcs.display, panelBg: pcs.backgroundColor, panelImg: pcs.backgroundImage, panelShadow: pcs.boxShadow, panelFilter: pcs.filter, panelBackdrop: pcs.backdropFilter, panelRadius: pcs.radius || pcs.borderRadius,
    traceH: Math.round(trace.getBoundingClientRect().height), traceScrollH: trace.scrollHeight, traceScrollTop: Math.round(trace.scrollTop),
    traceLabel: trace.getAttribute('aria-label'), traceRole: trace.getAttribute('role'), traceTab: trace.tabIndex,
    stream: stream.textContent, streamColor: scs.color, streamFont: scs.fontSize,
    headColor: tcs.color, labelColor: lcs.color,
    hasProgress: !!thought.querySelector('.work-progress'), hasLatest: !!thought.querySelector('.work-latest'),
    msgAiCount: document.querySelectorAll('#thread .msg.ai:not(.is-working)').length,
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // Desktop Light: collapsed Thinking row, disclosure, live trace, summary.
    await c.load('light', '', { 'zivo-voice': 'off' });
    await c.ev(install('grow'));
    await c.ev(submit('Why does ice float on water?'));
    const started = await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(160);
    const initial = await c.ev(SNAP);
    await c.shot('thinking-collapsed-light');
    check('Working row matches ChatGPT: no avatar, dot, timer, phase clutter or collapsed chevron; just a compact Thinking disclosure aligned with the answer column',
      started && initial && initial.title === 'Thinking' && initial.role === 'button' && initial.tabIndex === 0 && initial.expanded === 'false' && initial.open === 'false' &&
      initial.panelHidden === true && initial.panelVisibleH === 0 && initial.panelDisplay === 'none' && initial.controls && initial.panelId === initial.controls &&
      initial.phaseText === 'Reading your question' && initial.effort === 'Auto thinking' && /^0:0[0-9]$/.test(initial.time) &&
      initial.avatarDisplay === 'none' && initial.glyphDisplay === 'none' && initial.timeDisplay === 'none' && initial.subDisplay === 'none' && initial.chevDisplay === 'none' &&
      initial.rowH <= 40 && initial.headH >= 24 && initial.headH <= 32 && initial.rowW <= 720 && initial.headLeft === initial.bodyLeft &&
      initial.titleColor === 'rgb(107, 107, 107)' && initial.titleFill === 'rgba(0, 0, 0, 0)' && /linear-gradient/.test(initial.titleBg) && initial.titleAnim === 'workThinkShimmer' &&
      initial.panelBg === 'rgb(249, 249, 249)' && initial.panelImg === 'none' && initial.panelShadow === 'none' &&
      initial.streamColor === 'rgb(143, 143, 143)' && initial.streamShadow === 'none',
      JSON.stringify(initial));
    check('Collapsed working row uses the ChatGPT-style muted text shimmer instead of a dot, avatar or timer',
      /workThinkShimmer/.test(initial.titleAnim) && /linear-gradient/.test(initial.titleBg) && initial.avatarDisplay === 'none' &&
      initial.glyphDisplay === 'none' && initial.timeDisplay === 'none' && initial.subDisplay === 'none' && initial.titleColor === 'rgb(107, 107, 107)',
      JSON.stringify({ titleAnim: initial.titleAnim, avatar: initial.avatarDisplay, glyph: initial.glyphDisplay, time: initial.timeDisplay, sub: initial.subDisplay }));

    // Expand by click: trace visible, placeholder text inside quiet flat panel.
    await c.ev("document.querySelector('.msg.ai.is-working .work-head').click(); true");
    await sleep(160);
    const opened = await c.ev(SNAP);
    await c.shot('thinking-open-light');
    check('Clicking the Thinking row expands one flat reasoning panel with a scrollable live trace and chevron flipped down',
      opened && opened.expanded === 'true' && opened.open === 'true' && opened.panelHidden === false && opened.panelDisplay === 'block' &&
      opened.panelVisibleH >= 40 && opened.panelBg === 'rgb(249, 249, 249)' && opened.panelImg === 'none' && opened.panelShadow === 'none' &&
      opened.panelFilter === 'none' && opened.panelBackdrop === 'none' && opened.traceRole === 'region' && opened.traceTab === 0 &&
      /reasoning details/.test(opened.traceLabel) && opened.headH <= 32 && !/matrix\(1, 0, 0, 1/.test(opened.chevTransform),
      JSON.stringify({ opened, initialChev: initial.chevTransform }));

    // Wait for streamed reasoning chunks and phase/effort changes.
    const grew = await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const s=r.querySelector('.work-stream'); return r.dataset.phase==='thinking' && s.textContent.length > 950 && r.querySelector('.work-time').textContent !== '0:00'; })()", 8000);
    await sleep(220);
    const live = await c.ev(SNAP);
    await c.shot('thinking-streaming-light');
    check('Live reasoning streams into the open panel while the row stays a calm Thinking disclosure with live phase, effort and clock',
      grew && live.phase === 'thinking' && live.phaseText === 'Thinking it through' && live.title === 'Thinking' && live.streamLen > 950 &&
      live.stream.indexOf('open water lattice') !== -1 && live.empty === false && live.whiteSpace === 'pre-wrap' && live.traceH >= 100 &&
      live.traceScrollH > live.traceH && live.traceAtBottom === true && live.effort !== 'Auto thinking' && live.time !== '0:00' &&
      live.chevTransform !== 'none' && live.panelVisibleH > 120,
      JSON.stringify({ phase: live.phase, phaseText: live.phaseText, effort: live.effort, time: live.time, streamLen: live.streamLen, traceH: live.traceH, traceScrollH: live.traceScrollH, traceAtBottom: live.traceAtBottom, chev: live.chevTransform }));

    // Wheel-scroll up pauses follow and reveals Latest; click Latest returns to newest.
    const trCenter = await c.ev("(() => { const tr=document.querySelector('.msg.ai.is-working .work-trace'); tr.scrollIntoView({ block: 'center', behavior: 'instant' }); const r=tr.getBoundingClientRect(); const cw=document.querySelector('.composer-wrap'); const maxY=cw ? cw.getBoundingClientRect().top - 24 : innerHeight - 24; return {x:Math.round(r.left+r.width/2), y:Math.round(Math.min(r.top+r.height/2, maxY))}; })()");
    for (let i = 0; i < 3; i++) { await c.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: trCenter.x, y: trCenter.y, deltaX: 0, deltaY: -120 }); await sleep(70); }
    await sleep(180);
    const scrolled = await c.ev(SNAP);
    const grewWhilePaused = await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.length > " + (live.streamLen + 30) + " && r.querySelector('.work-latest') && !r.querySelector('.work-latest').hidden; })()", 3500);
    await sleep(150);
    const paused = await c.ev(SNAP);
    await c.shot('thinking-paused-light');
    check('Reader can scroll the reasoning; auto-follow pauses, keeps position while new thoughts stream in, and shows the flat Latest button',
      scrolled.traceScrollTop < live.traceScrollTop - 10 && paused.unpinned === true && grewWhilePaused && paused.latestHidden === false &&
      Math.abs(paused.traceScrollTop - scrolled.traceScrollTop) <= 3 && paused.traceAtBottom === false,
      JSON.stringify({ before: live.traceScrollTop, scrolled: scrolled.traceScrollTop, paused: paused.traceScrollTop, latestHidden: paused.latestHidden, unpinned: paused.unpinned }));
    await c.ev("document.querySelector('.msg.ai.is-working .work-latest').click()");
    const resumedOk = await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const t=r.querySelector('.work-trace'); return !r.classList.contains('is-unpinned') && t.scrollTop + t.clientHeight >= t.scrollHeight - 3 && r.querySelector('.work-latest').hidden; })()", 3500);
    const resumed = await c.ev(SNAP);
    check('Clicking Latest glides back to the newest reasoning line and resumes auto-follow',
      resumedOk && resumed.unpinned === false && resumed.traceAtBottom === true && resumed.latestHidden === true,
      JSON.stringify({ atBottom: resumed.traceAtBottom, latestHidden: resumed.latestHidden, top: resumed.traceScrollTop }));

    // Collapse via keyboard (Space), stream continues hidden, reopen clears.
    await c.ev("(() => { const h=document.querySelector('.msg.ai.is-working .work-head'); h.focus(); h.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true })); return true; })()");
    await sleep(150);
    const collapsedAgain = await c.ev(SNAP);
    const lenClosed = collapsedAgain.streamLen;
    const grewClosed = await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.length > " + (lenClosed + 20) + "; })()", 3500);
    const hiddenUpdate = await c.ev(SNAP);
    check('Space collapses the panel again, the trace keeps receiving thinking while hidden, and no raw text is visible by default',
      collapsedAgain.expanded === 'false' && collapsedAgain.panelHidden === true && collapsedAgain.panelDisplay === 'none' && collapsedAgain.open === 'false' &&
      grewClosed && hiddenUpdate.streamLen > collapsedAgain.streamLen && hiddenUpdate.panelHidden === true && hiddenUpdate.rowH <= 78,
      JSON.stringify({ expanded: collapsedAgain.expanded, len: collapsedAgain.streamLen, hiddenLen: hiddenUpdate.streamLen, rowH: hiddenUpdate.rowH }));
    await c.ev("(() => { const h=document.querySelector('.msg.ai.is-working .work-head'); h.focus(); h.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); return true; })()");
    await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); if(!r) return false; const t=r.querySelector('.work-trace'); return r.querySelector('.work-head').getAttribute('aria-expanded')==='true' && t.scrollTop + t.clientHeight >= t.scrollHeight - 3; })()", 1500);
    await sleep(80);
    const reopened = await c.ev(SNAP);
    check('Enter reopens the panel for keyboard users with the latest stream intact',
      reopened.expanded === 'true' && reopened.panelHidden === false && reopened.streamLen >= hiddenUpdate.streamLen && reopened.traceAtBottom === true,
      JSON.stringify({ expanded: reopened.expanded, len: reopened.streamLen }));

    // Finish the turn: Thought for Xs summary appears above the reply in the same assistant row.
    await c.ev("window.__th.resolveChat()");
    const done = await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .ai-text') && !document.querySelector('.msg.ai.is-working')", 5000);
    await sleep(300);
    const thought = await c.ev(THOUGHT_SNAP);
    await c.ev("try { if (activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} true");
    await sleep(180);
    await c.shot('thinking-summary-light');
    check('Finished turn drops the working row into a compact Thought for Xs summary above the reply, with no extra message row',
      done && thought && thought.hasThought && thought.msgAiCount === 1 && /^Thought for (\d+s|\d+m( \d+s)?|a moment)$/.test(thought.label) &&
      thought.thoughtBeforeText && thought.role === 'button' && thought.tabIndex === 0 && thought.expanded === 'false' && thought.panelHidden === true &&
      thought.open === false && thought.hasProgress === false && thought.hasLatest === false && Number(thought.seconds) >= 1 &&
      thought.headColor === 'rgb(107, 107, 107)' && thought.labelColor === 'rgb(107, 107, 107)' && thought.reply === REPLY,
      JSON.stringify(thought));

    await c.ev("document.querySelector('#thread .msg.ai:not(.is-working) .thought-head').click(); true");
    await sleep(160);
    const thoughtOpen = await c.ev(THOUGHT_SNAP);
    await c.shot('thinking-summary-open-light');
    check('Clicking Thought for Xs expands the saved reasoning details in a flat readable panel that starts at the top',
      thoughtOpen && thoughtOpen.expanded === 'true' && thoughtOpen.panelHidden === false && thoughtOpen.open === true && thoughtOpen.panelDisplay === 'block' &&
      thoughtOpen.panelBg === 'rgb(249, 249, 249)' && thoughtOpen.panelImg === 'none' && thoughtOpen.panelShadow === 'none' && thoughtOpen.panelFilter === 'none' &&
      thoughtOpen.panelBackdrop === 'none' && thoughtOpen.traceH >= 40 && thoughtOpen.traceH <= 282 && thoughtOpen.stream.indexOf('open water lattice') !== -1 &&
      thoughtOpen.traceRole === 'region' && thoughtOpen.traceTab === 0 && /reasoning details/.test(thoughtOpen.traceLabel) && thoughtOpen.streamColor === 'rgb(107, 107, 107)' &&
      thoughtOpen.traceScrollTop === 0 && thoughtOpen.sw <= thoughtOpen.vw + 1,
      JSON.stringify(thoughtOpen));
    await c.ev("(() => { const h=document.querySelector('#thread .msg.ai:not(.is-working) .thought-head'); h.focus(); h.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); return true; })()");
    await sleep(140);
    const thoughtClosed = await c.ev(THOUGHT_SNAP);
    check('Enter closes the thought details and restores the compact Thought for Xs row',
      thoughtClosed && thoughtClosed.expanded === 'false' && thoughtClosed.panelHidden === true && thoughtClosed.open === false &&
      thoughtClosed.reply === REPLY && thoughtClosed.msgAiCount === 1,
      JSON.stringify({ expanded: thoughtClosed.expanded, hidden: thoughtClosed.panelHidden }));

    // Desktop Dark: flat palette and thought summary.
    await c.load('dark', '', { 'zivo-voice': 'off' });
    await c.ev(install('grow'));
    await c.ev(submit('Explain density with the ice example.'));
    await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(120);
    const darkInitial = await c.ev(SNAP);
    await c.ev("document.querySelector('.msg.ai.is-working .work-head').click(); true");
    await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.length > 950; })()", 8000);
    await sleep(160);
    const darkOpen = await c.ev(SNAP);
    await c.shot('thinking-open-dark');
    check('Dark working row uses muted shimmering Thinking text with no avatar or dot, and the expanded panel keeps a solid neutral surface with readable reasoning text',
      darkInitial.title === 'Thinking' && darkInitial.avatarDisplay === 'none' && darkInitial.glyphDisplay === 'none' && darkInitial.titleColor === 'rgb(180, 180, 180)' &&
      /linear-gradient/.test(darkInitial.titleBg) && darkInitial.titleAnim === 'workThinkShimmer' &&
      darkOpen.panelBg === 'rgb(42, 42, 42)' && darkOpen.panelImg === 'none' && darkOpen.panelShadow === 'none' && darkOpen.panelFilter === 'none' && darkOpen.panelBackdrop === 'none' &&
      darkOpen.streamColor === 'rgb(180, 180, 180)' && darkOpen.streamShadow === 'none' && darkOpen.traceScrollH > darkOpen.traceH && darkOpen.sw <= darkOpen.vw + 1,
      JSON.stringify({ initial: { title: darkInitial.title, avatar: darkInitial.avatarDisplay, glyph: darkInitial.glyphDisplay, titleColor: darkInitial.titleColor }, open: { panelBg: darkOpen.panelBg, streamColor: darkOpen.streamColor, panelImg: darkOpen.panelImg, shadow: darkOpen.panelShadow, filter: darkOpen.panelFilter, backdrop: darkOpen.panelBackdrop } }));
    await c.ev("window.__th.resolveChat()");
    await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .thought-summary')", 5000);
    await sleep(250);
    const darkThought = await c.ev(THOUGHT_SNAP);
    await c.ev("document.querySelector('#thread .msg.ai:not(.is-working) .thought-head').click(); true");
    await sleep(150);
    const darkThoughtOpen = await c.ev(THOUGHT_SNAP);
    check('Dark finished reply uses the same compact Thought for Xs row and flat dark reasoning panel',
      darkThought.hasThought && darkThoughtOpen.expanded === 'true' && darkThoughtOpen.panelBg === 'rgb(42, 42, 42)' &&
      darkThoughtOpen.panelShadow === 'none' && darkThoughtOpen.panelImg === 'none' && darkThoughtOpen.streamColor === 'rgb(180, 180, 180)' &&
      darkThoughtOpen.reply === REPLY && darkThoughtOpen.sw <= darkThoughtOpen.vw + 1,
      JSON.stringify({ thought: darkThought, open: { bg: darkThoughtOpen.panelBg, color: darkThoughtOpen.streamColor, shadow: darkThoughtOpen.panelShadow } }));

    // Mobile 390: collapsed row and expanded panel fit.
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'off' });
    await c.ev(install('grow'));
    await c.ev(submit('Explain how plants make food.'));
    await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(180);
    const mobile = await c.ev(SNAP);
    await c.ev("document.querySelector('.msg.ai.is-working .work-head').click(); true");
    await c.waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.length > 200; })()", 5000);
    await sleep(160);
    const mobileOpen = await c.ev(SNAP);
    await c.shot('thinking-mobile-dark');
    check('390 px dark mobile keeps the Thinking row and expanded reasoning panel inside the thread with no horizontal overflow',
      mobile.title === 'Thinking' && mobile.rowH <= 78 && mobile.sw <= mobile.vw + 1 && mobile.phaseClipped === false &&
      mobileOpen.expanded === 'true' && mobileOpen.panelHidden === false && mobileOpen.traceH >= 100 && mobileOpen.sw <= mobileOpen.vw + 1 &&
      mobileOpen.panelBg === 'rgb(42, 42, 42)',
      JSON.stringify({ closed: { h: mobile.rowH, sw: mobile.sw, phaseClipped: mobile.phaseClipped }, open: { traceH: mobileOpen.traceH, sw: mobileOpen.sw, panelBg: mobileOpen.panelBg, panelVisibleH: mobileOpen.panelVisibleH } }));
    await c.ev("window.__th.resolveChat()");
    await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .thought-summary')", 5000);
    await sleep(220);
    const mobileThought = await c.ev(THOUGHT_SNAP);
    await c.shot('thinking-summary-mobile-dark');
    check('390 px mobile keeps the final Thought for Xs row and reply in view without overflow',
      mobileThought.hasThought && mobileThought.thoughtBeforeText && mobileThought.sw <= mobileThought.vw + 1 && mobileThought.reply === REPLY,
      JSON.stringify({ hasThought: mobileThought.hasThought, before: mobileThought.thoughtBeforeText, sw: mobileThought.sw, vw: mobileThought.vw }));

    // Reduced motion: animations off.
    await c.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-voice': 'off' });
    await c.ev(install('grow'));
    await c.ev(submit('Explain why the sky is blue.'));
    await c.waitFor("state === 'thinking' && !!document.querySelector('#thread .msg.ai.is-working')", 4000);
    await sleep(120);
    const reduced = await c.ev(SNAP);
    check('Reduced-motion mode turns off the Thinking shimmer and leaves a plain muted label',
      /^none$/.test(reduced.glyphAnim) && /^none$/.test(reduced.titleAnim) && reduced.titleBg === 'none' && reduced.titleColor === 'rgb(107, 107, 107)',
      JSON.stringify({ glyph: reduced.glyphAnim, title: reduced.titleAnim, bg: reduced.titleBg, color: reduced.titleColor }));
    await c.ev("window.__th.resolveChat()");

    check('no uncaught page exceptions across thinking UI QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 420));
    check('no console errors across thinking UI QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 420));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across thinking UI QA', badNet.length === 0, badNet.join(' | ').slice(0, 420));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
