#!/usr/bin/env node
/* Visual-first Tutor answer QA.
 * Checks that visual learning blocks lead the answer, long prose collapses into
 * a short KEY IDEA caption, the show/hide explanation toggle works, history rows
 * hydrate visual-first with stable DOM order, short plain replies stay compact,
 * and light/dark/mobile layouts use flat surfaces without overflow.
 * Requires Zivo (ZIVO_URL) and Chrome CDP (CDP_URL). No LLM calls. */
const fs = require('fs');
const path = require('path');
const { connect } = require('./qa_lib.js');
const OUT = '/tmp/zivo_visual_first_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 260) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}
const REPLY = 'Photosynthesis is how plants turn light, water and carbon dioxide into glucose and oxygen. The light reactions happen in the thylakoid membranes and split water. The Calvin cycle then uses ATP and NADPH to build sugar in the stroma. Chlorophyll captures the light energy that starts the whole process, and the oxygen released comes from water rather than carbon dioxide.';
const BLOCKS = [
  { type: 'steps', title: 'Photosynthesis in two acts', steps: [
    { title: 'Capture light', detail: 'Chlorophyll absorbs light in the thylakoid.' },
    { title: 'Split water', detail: 'Oxygen leaves; electrons flow.' },
    { title: 'Build sugar', detail: 'The Calvin cycle fixes carbon dioxide.' }
  ] },
  { type: 'flashcards', title: 'Two places', cards: [
    { front: 'Where do light reactions happen?', back: 'Thylakoid membranes' },
    { front: 'Where is sugar built?', back: 'Stroma' }
  ] }
];
const QUIZ = { question: 'Where does the oxygen released by photosynthesis come from?', options: ['Carbon dioxide', 'Water', 'Glucose', 'ATP'], answer: 1, explanation: 'Water is split by light energy, releasing oxygen.' };
const inject = `(() => {
  hideWelcome(); addUser('Explain photosynthesis.');
  window.__vfReveal = addAssistant(${JSON.stringify(REPLY)}, null, 'high', ${JSON.stringify(QUIZ)}, null, null, { messageId: 910, sessionId: 'qa-vf', blocks: ${JSON.stringify(BLOCKS)} });
  return true;
})()`;
const SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai:last-child');
  if (!row) return null;
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height) }; };
  const tx = row.querySelector('.ai-text'), blocks = row.querySelector('.study-blocks'), quiz = row.querySelector('.quiz'), toggle = row.querySelector('.ai-text-toggle'), acts = row.querySelector('.reply-actions');
  const bodyWrap = row.querySelector('.ai-body');
  return {
    rowClass: row.className,
    order: [...bodyWrap.children].map(c => c.className.split(' ')[0]),
    tx: rr(tx), blocks: rr(blocks), quiz: rr(quiz), toggle: rr(toggle), acts: rr(acts),
    blockVisible: !!blocks && !blocks.classList.contains('reveal-gate') && getComputedStyle(blocks).visibility !== 'hidden',
    blockBeforeText: !!blocks && !!tx && blocks.getBoundingClientRect().top < tx.getBoundingClientRect().top,
    quizAfterText: !!quiz && !!tx && quiz.getBoundingClientRect().top > tx.getBoundingClientRect().bottom,
    compact: !!tx && tx.classList.contains('is-compact'),
    compactedHeight: !!tx && tx.clientHeight < tx.scrollHeight,
    textHeight: tx ? tx.clientHeight : 0,
    textScroll: tx ? tx.scrollHeight : 0,
    keyIdea: tx ? getComputedStyle(tx, '::before').content : '',
    border: tx ? getComputedStyle(tx).borderLeftWidth + ' ' + getComputedStyle(tx).borderLeftColor : '',
    toggleText: toggle ? toggle.textContent.trim() : null,
    toggleAria: toggle ? toggle.getAttribute('aria-expanded') : null,
    toggleInViewport: !!toggle && toggle.getBoundingClientRect().left >= 0 && toggle.getBoundingClientRect().right <= innerWidth,
    quizUsable: !!quiz && ![...quiz.querySelectorAll('.quiz-option')].some(o => o.disabled),
    actionsGated: !!acts && acts.classList.contains('reveal-gate'),
    actionsVisibility: acts ? getComputedStyle(acts).visibility : null,
    cardFlat: blocks ? getComputedStyle(blocks.querySelector('.lb-card')).boxShadow === 'none' && getComputedStyle(blocks.querySelector('.lb-card')).backgroundImage === 'none' : null,
    toggleFlat: toggle ? getComputedStyle(toggle).boxShadow === 'none' && getComputedStyle(toggle).backgroundImage === 'none' : null,
    sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight
  };
})()`;
(async () => {
  const c = await connect({ out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    await c.send('Network.setCacheDisabled', { cacheDisabled: true });
    await c.viewport(1440, 900, false, 1); await c.load('light'); await c.sleep(250);

    await c.ev(inject); await c.sleep(260);
    const live = await c.ev(SNAP);
    check('live visual-first answer: study cards lead, visible before caption while the reply is still being read, long caption collapses to a KEY IDEA caption with a show toggle',
      live && /visual-answer/.test(live.rowClass) && /compact-text/.test(live.rowClass) && live.blockVisible && live.blockBeforeText && live.blocks && live.tx && live.blocks.t < live.tx.t &&
      live.compact && live.compactedHeight && live.toggleText === 'Show explanation' && live.toggleAria === 'false' && live.toggleInViewport && live.keyIdea.includes('KEY IDEA') && live.border.startsWith('3px') &&
      live.quizUsable && live.actionsGated && live.actionsVisibility === 'hidden' && live.cardFlat && live.toggleFlat && live.sw <= live.vw,
      JSON.stringify(live));
    await c.shot('visual-first-live-light');

    await c.ev("window.__vfReveal.complete(); true"); await c.sleep(260);
    const done = await c.ev(SNAP);
    check('after reveal completes the caption stays visual-first and actions become visible without moving the visual lead',
      done && !done.actionsGated && done.actionsVisibility === 'visible' && done.blockBeforeText && done.compact && done.toggleInViewport, JSON.stringify(done));

    await c.ev("document.querySelector('#thread .msg.ai:last-child .ai-text-toggle').click(); true"); await c.sleep(200);
    const expanded = await c.ev(SNAP);
    const expBtn = await c.ev("(() => { const b=document.querySelector('#thread .msg.ai:last-child .ai-text-toggle'); return { label:b.textContent.trim(), aria:b.getAttribute('aria-expanded'), expandedRow:document.querySelector('#thread .msg.ai:last-child').classList.contains('is-text-expanded') }; })()");
    check('Show explanation expands the full caption and flips the flat control to Hide explanation with aria-expanded true',
      expanded && !expanded.compact && expanded.textHeight >= expanded.textScroll - 1 && expBtn.label === 'Hide explanation' && expBtn.aria === 'true' && expBtn.expandedRow, JSON.stringify({ expanded: { compact: expanded && expanded.compact, h: expanded && expanded.textHeight, sh: expanded && expanded.textScroll }, expBtn }));
    await c.shot('visual-first-expanded-light');
    await c.ev("document.querySelector('#thread .msg.ai:last-child .ai-text-toggle').click(); true"); await c.sleep(180);
    const recollapsed = await c.ev(SNAP);
    check('clicking Hide explanation collapses the caption again and restores aria-expanded false', recollapsed && recollapsed.compact && recollapsed.compactedHeight && recollapsed.toggleAria === 'false' && recollapsed.toggleText === 'Show explanation', JSON.stringify({ compact: recollapsed && recollapsed.compact, aria: recollapsed && recollapsed.toggleAria }));

    // History hydration: same visual-first layout immediately, DOM order remains stable and readable.
    await c.load('light'); await c.sleep(220);
    await c.ev("(() => { hideWelcome(); addUser('Explain photosynthesis.'); const a=addAssistant(" + JSON.stringify(REPLY) + ", null, 'high', " + JSON.stringify(QUIZ) + ", null, null, { history: true, messageId: 911, sessionId: 'qa-vf', blocks: " + JSON.stringify(BLOCKS) + " }); return true; })()");
    await c.sleep(250);
    const hist = await c.ev(SNAP);
    check('history rows hydrate visual-first immediately with stable DOM order and an untruncated accessible caption',
      hist && hist.blockVisible && hist.blockBeforeText && hist.compact && hist.toggleText === 'Show explanation' && hist.order.join(',').includes('ai-text,study-blocks,quiz,reply-actions,ai-text-toggle') && !hist.actionsGated, JSON.stringify({ order: hist && hist.order, blockBefore: hist && hist.blockBeforeText, compact: hist && hist.compact }));

    // Short plain reply stays unchanged and does not add a needless toggle.
    await c.load('light'); await c.sleep(220);
    await c.ev("(() => { hideWelcome(); addUser('Hi'); const a=addAssistant('Hello. What would you like to understand today?', null, 'low', null, null, null, { messageId: 912, sessionId: 'qa-vf' }); a.complete(); setState('idle'); return true; })()");
    await c.sleep(220);
    const short = await c.ev(SNAP);
    check('short plain greetings keep the normal compact message without a visual class, KEY IDEA label or show toggle',
      short && !/visual-answer/.test(short.rowClass) && !short.compact && short.toggleText === null && short.blockVisible === false && short.keyIdea === 'none', JSON.stringify({ rowClass: short && short.rowClass, compact: short && short.compact, toggle: short && short.toggleText, keyIdea: short && short.keyIdea }));

    // Mobile dark visual-first layout.
    await c.viewport(390, 844, true, 3); await c.load('dark'); await c.sleep(220);
    await c.ev(inject); await c.sleep(260);
    await c.ev("window.__vfReveal.complete(); true"); await c.sleep(220);
    const mob = await c.ev(SNAP);
    check('390 px dark mobile: visual cards lead the compact caption, toggle fits the viewport, quiz stays usable and there is no horizontal overflow',
      mob && mob.blockBeforeText && mob.compact && mob.quizAfterText && mob.toggleInViewport && mob.toggleFlat && mob.cardFlat && mob.quizUsable && mob.sw <= 390 && !mob.actionsGated, JSON.stringify({ tx: mob && mob.tx, blocks: mob && mob.blocks, toggle: mob && mob.toggle, sw: mob && mob.sw }));
    await c.ev("document.querySelector('#thread .msg.ai:last-child .msg, #thread .msg.ai:last-child').scrollIntoView({ block: 'start' }); true").catch(() => {}); await c.sleep(120);
    await c.shot('visual-first-mobile-dark');

    check('no uncaught runtime errors across visual-first QA', c.errors.length === 0 && c.consoleErrors.length === 0 && c.netFail.length === 0, JSON.stringify({ errors: c.errors.slice(0, 3), console: c.consoleErrors.slice(0, 3), netFail: c.netFail.slice(0, 4) }));
  } catch (e) {
    fail++; failures.push('QA crashed: ' + (e && e.stack || e)); console.log('CRASH ' + (e && e.stack || e));
  } finally { try { c.close(); } catch (e) {} }
  console.log('\nVISUAL-FIRST SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
