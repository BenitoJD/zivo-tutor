#!/usr/bin/env node
/* Explanation prominence QA.
 * Checks that the main tutor explanation is the prominent first content in a visual
 * answer: primary ink typography at reading size, full display for normal lengths,
 * new ordering above the diagram/study cards, compact disclosure only for very long
 * explanations (in primary ink, toggle directly under the text), plus Light/Dark/mobile
 * fit and zero console errors. No LLM calls. */
const fs = require('fs');
const path = require('path');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_explanation_prominence_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 340) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}

const REPLY = 'Sunlight is a mix of all colours, and tiny air molecules scatter short wavelengths in every direction far more than long red ones. Violet scatters even more, but sunlight contains less of it and our eyes detect it weakly, so the scattered mix reads as blue. Let us check that.';
const LONG_REPLY = REPLY + ' This longer explanation adds more context so the visual answer keeps the main explanation readable while still offering a quiet Show explanation control for unusually long passages. It describes how air molecules, sunlight, and the eye work together without hiding the core idea behind a small muted caption. The extra detail keeps going for another sentence so the text clearly exceeds a compact preview and the toggle is needed. One last sentence makes the long explanation comfortably larger than the compact threshold while keeping every sentence in primary ink typography.';
const BLOCKS = [
  { type: 'steps', title: 'Why the sky reads blue', steps: [
    { title: 'Sunlight arrives', detail: 'Sunlight contains every visible wavelength.' },
    { title: 'Air scatters blue', detail: 'Short wavelengths scatter far more strongly.' },
    { title: 'We see the mix', detail: 'Scattered blue reaches the eye from all directions.' }
  ] },
  { type: 'flashcards', title: 'Sky and sunset', cards: [
    { front: 'Why is the sky blue?', back: 'Air scatters short wavelengths more strongly.' },
    { front: 'Why is sunset red?', back: 'Light travels through more air and blue scatters away.' }
  ] }
];
const DIAGRAM = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Blue light scatters in the sky"><title>Blue light scatters in the sky</title><desc>Sunlight enters air and short wavelengths scatter everywhere.</desc><rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/><text x="160" y="105" text-anchor="middle" font-size="18" fill="#12224a">Blue scatters everywhere</text></svg>';

const inject = (text, withDiagram, blocks) => `(() => {
  hideWelcome();
  const existing = document.querySelectorAll('#thread .msg').length;
  const q = existing ? 'Follow-up question ' + existing : 'Why is the sky blue?';
  addUser(q);
  const row = addAssistant(${JSON.stringify(text)}, null, 'high', null, ${withDiagram ? JSON.stringify(DIAGRAM) : 'null'}, null, { history: true, messageId: ${900 + Math.floor(Math.random() * 100)}, sessionId: 'qa-explanation', blocks: ${JSON.stringify(blocks || [])}, sources: [] });
  return document.querySelectorAll('#thread .msg.ai:not(.is-working)').length;
})()`;

const SNAP = `(() => {
  const row = document.querySelector('#thread .msg.ai:last-child');
  if (!row) return null;
  const tx = row.querySelector('.ai-text');
  const toggle = row.querySelector('.ai-text-toggle');
  const blocks = row.querySelector('.study-blocks');
  const diagram = row.querySelector('.diagram-card, .diagram-slot');
  const thought = row.querySelector('.thought-summary');
  const optsEl = row.querySelector('.quiz');
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height), w: Math.round(r.width) }; };
  const cs = tx ? getComputedStyle(tx) : null;
  const tcs = toggle ? getComputedStyle(toggle) : null;
  return {
    rowClass: row.className,
    hasText: !!tx, hasToggle: !!toggle, hasBlocks: !!blocks, hasDiagram: !!diagram,
    compact: !!tx && tx.classList.contains('is-compact'),
    text: tx ? tx.textContent : '',
    textLen: tx ? tx.textContent.replace(/\\s+/g, ' ').trim().length : 0,
    tx: rr(tx), toggleBox: rr(toggle), blocks: rr(blocks), diagram: rr(diagram), thought: rr(thought), quiz: rr(optsEl),
    color: cs ? cs.color : '', fontSize: cs ? cs.fontSize : '', lineHeight: cs ? cs.lineHeight : '', fontWeight: cs ? cs.fontWeight : '', opacity: cs ? cs.opacity : '', visibility: cs ? cs.visibility : '', textAlign: cs ? cs.textAlign : '',
    textHeight: tx ? tx.clientHeight : 0, textScroll: tx ? tx.scrollHeight : 0,
    toggleText: toggle ? toggle.textContent.trim() : null, toggleAria: toggle ? toggle.getAttribute('aria-expanded') : null,
    toggleColor: tcs ? tcs.color : '', toggleBorder: tcs ? tcs.borderTopColor : '', toggleRadius: tcs ? tcs.borderRadius : '',
    toggleShadow: tcs ? tcs.boxShadow : '', toggleImg: tcs ? tcs.backgroundImage : '',
    textBeforeBlocks: !!(tx && blocks && tx.getBoundingClientRect().bottom <= blocks.getBoundingClientRect().top + 1),
    textBeforeDiagram: !!(tx && diagram && tx.getBoundingClientRect().bottom <= diagram.getBoundingClientRect().top + 1),
    diagramBeforeBlocks: !!(diagram && blocks && diagram.getBoundingClientRect().bottom <= blocks.getBoundingClientRect().top + 1),
    thoughtBeforeText: !!(thought && tx && thought.getBoundingClientRect().bottom <= tx.getBoundingClientRect().top + 1),
    toggleBeforeBlocks: !!(toggle && blocks && toggle.getBoundingClientRect().bottom <= blocks.getBoundingClientRect().top + 1),
    toggleBeforeDiagram: !!(toggle && diagram && toggle.getBoundingClientRect().bottom <= diagram.getBoundingClientRect().top + 1),
    toggleAfterText: !!(toggle && tx && toggle.getBoundingClientRect().top >= tx.getBoundingClientRect().top - 1),
    blocksCol: sx => sx ? getComputedStyle(sx).color : '',
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

const scrollLast = async c => c.ev("(() => { const rows=document.querySelectorAll('#thread .msg.ai'); const r=rows[rows.length-1]; if(!r) return false; const root=document.documentElement, prev=root.style.scrollBehavior; root.style.scrollBehavior='auto'; window.scrollTo(0, Math.max(0, r.getBoundingClientRect().top + window.scrollY - 88)); root.style.scrollBehavior=prev; return true; })()");

(async () => {
  const c = await connect({ w: 1440, h: 1000, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}
    await c.viewport(1440, 1000, false, 1);
    await c.load('light');
    await sleep(200);

    // 1) Normal explanation Light: primary ink, full display, above support aids.
    await c.ev(inject(REPLY, true, BLOCKS));
    await sleep(180);
    const normal = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-normal-light');
    check('Normal visual answer shows the explanation first and in full: primary ink, 17 px reading type, no muted caption and no Show/Hide toggle',
      normal && normal.rowClass.includes('visual-answer') && !normal.rowClass.includes('compact-text') && normal.hasText && normal.textLen > 250 && normal.textLen <= 420 &&
      normal.hasToggle === false && normal.compact === false && normal.tx.h >= normal.textScroll - 1 && normal.textScroll > 0 &&
      normal.color === 'rgb(13, 13, 13)' && normal.fontSize === '17px' && normal.lineHeight === '28.56px' && normal.fontWeight === '450' &&
      normal.opacity === '1' && normal.visibility === 'visible' && normal.hasBlocks && normal.hasDiagram,
      JSON.stringify(normal));

    check('Explanation leads the visual answer before its diagram and study cards; the visual aids follow underneath in order',
      normal && normal.textBeforeDiagram && normal.textBeforeBlocks && normal.diagramBeforeBlocks && normal.tx.t < normal.diagram.t && normal.diagram.t >= normal.tx.b - 1 && normal.blocks.t >= normal.diagram.b - 1 &&
      normal.tx.l >= 0 && normal.tx.r <= normal.vw &&
      normal.tx.w >= 600 && normal.tx.h >= 85,
      JSON.stringify({ tx: normal && normal.tx, diagram: normal && normal.diagram, blocks: normal && normal.blocks, order: [normal && normal.textBeforeDiagram, normal && normal.diagramBeforeBlocks] }));

    // 2) Long explanation Light: compact preview with primary ink, toggle directly below text.
    await c.ev(inject(LONG_REPLY, false, BLOCKS));
    await sleep(180);
    const longInitial = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-long-compact-light');
    check('A genuinely long explanation stays primary ink at 17 px, shows a substantial compact preview and places Show explanation directly under the text before the study cards',
      longInitial && longInitial.rowClass.includes('visual-answer') && longInitial.rowClass.includes('compact-text') && longInitial.hasToggle && longInitial.compact &&
      longInitial.textHeight < longInitial.textScroll - 10 && longInitial.color === 'rgb(13, 13, 13)' && longInitial.fontSize === '17px' && longInitial.fontWeight === '450' &&
      longInitial.toggleText === 'Show explanation' && longInitial.toggleAria === 'false' && longInitial.toggleAfterText && longInitial.toggleBeforeBlocks &&
      longInitial.toggleColor === 'rgb(107, 107, 107)' && longInitial.toggleShadow === 'none' && longInitial.toggleImg === 'none' &&
      longInitial.tx.b <= longInitial.toggleBox.t + 2,
      JSON.stringify(longInitial));

    await c.ev("document.querySelector('#thread .msg.ai:last-child .ai-text-toggle').click(); true");
    await sleep(180);
    const longOpen = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-long-expanded-light');
    check('Show explanation expands the full long explanation in primary ink and flips to Hide explanation with aria-expanded true',
      longOpen && !longOpen.compact && longOpen.hasToggle && longOpen.toggleText === 'Hide explanation' && longOpen.toggleAria === 'true' &&
      longOpen.textHeight >= longOpen.textScroll - 1 && longOpen.color === 'rgb(13, 13, 13)' && longOpen.fontSize === '17px' && longOpen.textBeforeBlocks &&
      longOpen.sw <= longOpen.vw + 1,
      JSON.stringify({ compact: longOpen && longOpen.compact, toggle: longOpen && longOpen.toggleText, aria: longOpen && longOpen.toggleAria, h: longOpen && longOpen.textHeight, sh: longOpen && longOpen.textScroll }));

    await c.ev("document.querySelector('#thread .msg.ai:last-child .ai-text-toggle').click(); true");
    await sleep(160);
    const longClosed = await c.ev(SNAP);
    check('Hide explanation returns to the compact preview while keeping the explanation in primary ink',
      longClosed && longClosed.compact && longClosed.toggleText === 'Show explanation' && longClosed.toggleAria === 'false' &&
      longClosed.textHeight < longClosed.textScroll - 10 && longClosed.color === 'rgb(13, 13, 13)',
      JSON.stringify({ compact: longClosed && longClosed.compact, color: longClosed && longClosed.color }));

    // 3) Dark: same hierarchy and primary ink contrast.
    await c.load('dark');
    await sleep(200);
    await c.ev(inject(REPLY, true, BLOCKS));
    await sleep(180);
    const dark = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-normal-dark');
    check('Dark visual answer keeps the explanation first, primary bright ink, 17 px reading type, before the diagram and study cards',
      dark && dark.rowClass.includes('visual-answer') && !dark.hasToggle && dark.color === 'rgb(236, 236, 236)' && dark.fontSize === '17px' && dark.fontWeight === '450' &&
      dark.textBeforeDiagram && dark.textBeforeBlocks && dark.textHeight >= dark.textScroll - 1 && dark.sw <= dark.vw + 1,
      JSON.stringify(dark));

    // 4) Mobile 390: readable explanation first, no overflow, long toggle fits.
    await c.viewport(390, 844, true, 2);
    await c.load('dark');
    await sleep(200);
    await c.ev(inject(REPLY, false, BLOCKS));
    await sleep(160);
    const mobile = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-normal-mobile-dark');
    check('390 px mobile shows the explanation first in 16 px primary ink with no horizontal overflow and no redundant toggle for a normal explanation',
      mobile && mobile.rowClass.includes('visual-answer') && !mobile.hasToggle && mobile.color === 'rgb(236, 236, 236)' && mobile.fontSize === '16px' &&
      mobile.textBeforeBlocks && mobile.tx.h >= mobile.textScroll - 1 && mobile.tx.l >= 0 && mobile.tx.r <= 390 && mobile.sw <= mobile.vw + 1,
      JSON.stringify(mobile));
    await c.ev(inject(LONG_REPLY, false, BLOCKS));
    await sleep(160);
    const mobileLong = await c.ev(SNAP);
    await scrollLast(c); await sleep(80); await c.shot('explanation-long-mobile-dark');
    check('390 px mobile long explanation keeps a readable compact preview and places the Show explanation control between explanation and study cards without overflow',
      mobileLong && mobileLong.compact && mobileLong.hasToggle && mobileLong.toggleText === 'Show explanation' && mobileLong.color === 'rgb(236, 236, 236)' &&
      mobileLong.fontSize === '16px' && mobileLong.toggleAfterText && mobileLong.toggleBeforeBlocks && mobileLong.toggleBox.r <= 390 && mobileLong.sw <= mobileLong.vw + 1,
      JSON.stringify(mobileLong));

    // 5) Links/actions remain below the visual blocks.
    const layout = await c.ev("(() => { const row=document.querySelector('#thread .msg.ai:last-child'); const blocks=row.querySelector('.study-blocks').getBoundingClientRect(); const acts=row.querySelector('.reply-actions').getBoundingClientRect(); return { blocksBottom:Math.round(blocks.bottom), actsTop:Math.round(acts.top), actsBelow: acts.top >= blocks.bottom - 1 }; })()");
    check('Visual aids stay grouped after the prominent explanation and before the reply actions', layout && layout.actsBelow, JSON.stringify(layout));

    check('no uncaught page exceptions across explanation prominence QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
    check('no console errors across explanation prominence QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across explanation prominence QA', badNet.length === 0, badNet.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
