#!/usr/bin/env node
/* Public landing sample lesson QA.
 * Covers the upgraded in-page ice-density lesson: same 14 water parts in both states with
 * an open ice lattice, readable labels, interactive follow-up chips that rewrite the
 * answer or spotlight practice cards, quick-check feedback, flashcard flip, Light/Dark
 * palette and 1440/390/280 fit. Requires Zivo (ZIVO_URL) and Chrome CDP (CDP_URL). */
const fs = require('fs');
const path = require('path');
const { connect, sleep } = require('./qa_lib.js');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const OUT = '/tmp/zivo_landing_sample_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 320) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 500) : '')); }
}

let loadSeq = 0;
async function loadSite(c, theme, w, h, mobile, dpr) {
  await c.viewport(w, h, !!mobile, dpr || 1);
  await c.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
  const setTheme = "try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");true}catch(e){false}";
  let stored = false;
  try { stored = await c.ev(setTheme); } catch (e) { stored = false; }
  if (!stored) {
    await c.send('Page.navigate', { url: APP + '/site/?qa=seed' });
    await c.waitFor("document.readyState === 'complete'", 8000);
    await c.ev(setTheme);
  }
  await c.send('Page.navigate', { url: APP + '/site/?qa=' + (++loadSeq) + '#sample' });
  const ok = await c.waitFor("document.readyState === 'complete' && document.documentElement.dataset.theme === " + JSON.stringify(theme) + " && !!document.querySelector('.zv-chip') && getComputedStyle(document.querySelector('.zv-chip')).cursor === 'pointer' && !!document.querySelector('.zv-drawing svg')", 9000);
  await sleep(520);
  return ok;
}

const SNAP_DIAGRAM = `(() => {
  const svg = document.querySelector('.zv-drawing svg');
  if (!svg) return null;
  const liquid = svg.querySelector('.zv-d-dots-liquid');
  const ice = svg.querySelector('.zv-d-dots-ice');
  const bonds = svg.querySelector('.zv-d-bond');
  const iceBox = svg.querySelector('.zv-d-box-ice');
  const lc = liquid ? [...liquid.querySelectorAll('circle')] : [];
  const ic = ice ? [...ice.querySelectorAll('circle')] : [];
  const spanX = arr => { const xs = arr.map(e => Number(e.getAttribute('cx'))); return Math.round((Math.max(...xs) - Math.min(...xs)) * 10) / 10; };
  const rect = svg.getBoundingClientRect();
  const style = e => getComputedStyle(e);
  return {
    labelled: svg.getAttribute('aria-labelledby'),
    title: svg.querySelector('title') ? svg.querySelector('title').textContent : '',
    desc: svg.querySelector('desc') ? svg.querySelector('desc').textContent : '',
    liquidCount: lc.length, iceCount: ic.length,
    liquidSpan: spanX(lc), iceSpan: spanX(ic),
    bonds: !!bonds && bonds.getAttribute('d').split('M').length > 10,
    bondStroke: bonds ? style(bonds).stroke : '',
    iceDash: iceBox ? style(iceBox).strokeDasharray : '',
    iceFill: iceBox ? style(iceBox).fill : '',
    nodeFill: ic.length ? style(ic[0]).fill : '',
    noteFill: svg.querySelector('.zv-d-note') ? style(svg.querySelector('.zv-d-note')).fill : '',
    labels: [...svg.querySelectorAll('text')].map(t => t.textContent.trim()),
    width: Math.round(rect.width), height: Math.round(rect.height),
    answerWidth: Math.round(document.querySelector('.zv-answer').getBoundingClientRect().width)
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 1000, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // Light desktop: diagram, chips and interactions.
    const loaded = await loadSite(c, 'light', 1440, 1000, false, 1);
    const diagram = await c.ev(SNAP_DIAGRAM);
    await c.shot('landing-sample-light');
    check('Light landing sample loads the upgraded ice diagram with matching 14-particle states, open lattice bonds and clear labels',
      loaded && diagram && diagram.labelled === 'zvDTitle zvDDesc' && diagram.title === 'Why ice floats' && /same 14 parts/.test(diagram.desc) &&
      diagram.liquidCount === 14 && diagram.iceCount === 14 && diagram.iceSpan > diagram.liquidSpan * 1.4 && diagram.bonds &&
      diagram.iceDash === 'none' && diagram.nodeFill === 'rgb(251, 91, 52)' && ['rgb(99, 105, 117)', 'rgb(104, 102, 97)', 'rgb(154, 163, 175)'].includes(diagram.noteFill) &&
      diagram.labels.includes('LIQUID WATER') && diagram.labels.includes('ICE') && diagram.labels.includes('FREEZES') &&
      diagram.labels.includes('tightly packed') && diagram.labels.includes('open pattern, more room') &&
      diagram.width <= diagram.answerWidth && diagram.height > 100,
      JSON.stringify(diagram));

    const chipInfo = await c.ev("(() => [...document.querySelectorAll('.zv-chip')].map(b => ({ tag:b.tagName, type:b.getAttribute('type'), text:b.textContent.trim(), pressed:b.getAttribute('aria-pressed'), chip:b.getAttribute('data-zv-chip') })))()");
    check('Follow-up chips are real buttons with accessible pressed state for the two answer views',
      chipInfo.length === 4 && chipInfo.every(x => x.tag === 'BUTTON' && x.type === 'button') &&
      chipInfo.map(x => x.chip).join(',') === 'simple,example,quiz,cards' &&
      chipInfo[0].pressed === 'false' && chipInfo[1].pressed === 'false' &&
      chipInfo.map(x => x.text).join('|') === 'Keep it simple|Give me an example|Quiz me|Make flashcards',
      JSON.stringify(chipInfo));

    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"simple\"]').click(); true");
    await sleep(160);
    const simple = await c.ev("(() => { const copy=document.getElementById('zvAnswerCopy'); const badge=document.getElementById('zvAnswerBadge'); const chip=document.querySelector('.zv-chip[data-zv-chip=\"simple\"]'); return { view:document.getElementById('zvSampleAnswer').getAttribute('data-view'), badge:badge.textContent, copy:copy.textContent, live:copy.getAttribute('aria-live'), pressed:chip.getAttribute('aria-pressed'), active:chip.classList.contains('is-active'), otherPressed:document.querySelector('.zv-chip[data-zv-chip=\"example\"]').getAttribute('aria-pressed') }; })()");
    await c.shot('landing-sample-simple-light');
    check('Keep it simple rewrites the answer in plain words and shows a pressed active chip',
      simple.view === 'simple' && simple.badge === 'In plain words' && /spreads out/.test(simple.copy) && /less dense/.test(simple.copy) &&
      simple.live === 'polite' && simple.pressed === 'true' && simple.active && simple.otherPressed === 'false',
      JSON.stringify(simple));

    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"example\"]').click(); true");
    await sleep(160);
    const example = await c.ev("(() => { const copy=document.getElementById('zvAnswerCopy'); const badge=document.getElementById('zvAnswerBadge'); return { view:document.getElementById('zvSampleAnswer').getAttribute('data-view'), badge:badge.textContent, copy:copy.textContent, simplePressed:document.querySelector('.zv-chip[data-zv-chip=\"simple\"]').getAttribute('aria-pressed'), examplePressed:document.querySelector('.zv-chip[data-zv-chip=\"example\"]').getAttribute('aria-pressed') }; })()");
    check('Give me an example swaps in the everyday crowded-room example and moves pressed state',
      example.view === 'example' && example.badge === 'Everyday example' && /crowded room/.test(example.copy) && /much more space/.test(example.copy) &&
      example.simplePressed === 'false' && example.examplePressed === 'true',
      JSON.stringify(example));

    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"example\"]').click(); true");
    await sleep(160);
    const back = await c.ev("(() => { const copy=document.getElementById('zvAnswerCopy'); return { view:document.getElementById('zvSampleAnswer').getAttribute('data-view'), badge:document.getElementById('zvAnswerBadge').textContent, copy:copy.textContent, simplePressed:document.querySelector('.zv-chip[data-zv-chip=\"simple\"]').getAttribute('aria-pressed'), examplePressed:document.querySelector('.zv-chip[data-zv-chip=\"example\"]').getAttribute('aria-pressed') }; })()");
    check('Clicking the active view chip restores The big idea answer and clears pressed state',
      back.view === 'idea' && back.badge === 'The big idea' && /less dense than water/.test(back.copy) && back.simplePressed === 'false' && back.examplePressed === 'false',
      JSON.stringify(back));

    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"quiz\"]').click(); true");
    await sleep(120);
    const quizFocus = await c.ev("(() => { const quiz=document.querySelector('.zv-quiz'); const active=document.activeElement; const r=quiz.getBoundingClientRect(); return { spotlight:quiz.classList.contains('is-spotlight'), focused:active ? active.className : '', focusedText:active ? active.textContent.trim() : '', visible:r.top >= 0 && r.bottom <= innerHeight }; })()");
    check('Quiz me spotlights the quick check and moves focus to its first option',
      quizFocus.spotlight && /zv-opt/.test(quizFocus.focused) && /It is less dense than water/.test(quizFocus.focusedText) && quizFocus.visible,
      JSON.stringify(quizFocus));

    await c.ev("document.querySelectorAll('.zv-opt')[1].click(); true");
    await sleep(100);
    const wrong = await c.ev("(() => { const opts=[...document.querySelectorAll('.zv-opt')]; const fb=document.getElementById('zvQuizFeedback'); return { wrong:opts[1].classList.contains('is-wrong'), correct:opts[0].classList.contains('is-correct'), text:fb.textContent, hidden:fb.hidden, wrongClass:fb.classList.contains('is-wrong') }; })()");
    await c.ev("document.querySelectorAll('.zv-opt')[0].click(); true");
    await sleep(100);
    const right = await c.ev("(() => { const opts=[...document.querySelectorAll('.zv-opt')]; const fb=document.getElementById('zvQuizFeedback'); return { correct:opts[0].classList.contains('is-correct'), wrong:opts[1].classList.contains('is-wrong'), text:fb.textContent, hidden:fb.hidden, wrongClass:fb.classList.contains('is-wrong') }; })()");
    check('Quick check still gives friendly wrong feedback and switches to the correct answer cleanly',
      wrong.wrong && !wrong.correct && /Not quite/.test(wrong.text) && wrong.wrongClass && !wrong.hidden &&
      right.correct && !right.wrong && /That's it/.test(right.text) && !right.wrongClass && !right.hidden,
      JSON.stringify({ wrong, right }));

    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"cards\"]').click(); true");
    await sleep(160);
    const cards = await c.ev("(() => { const flip=document.getElementById('zvFlip'); const r=flip.getBoundingClientRect(); return { spotlight:flip.classList.contains('is-spotlight'), focused:document.activeElement === flip, expanded:flip.getAttribute('aria-expanded'), text:document.getElementById('zvFlipText').textContent, hint:document.getElementById('zvFlipHint').textContent, visible:r.top >= 0 && r.bottom <= innerHeight }; })()");
    await c.ev("document.getElementById('zvFlip').click(); true");
    await sleep(100);
    const flippedBack = await c.ev("(() => ({ expanded:document.getElementById('zvFlip').getAttribute('aria-expanded'), text:document.getElementById('zvFlipText').textContent, hint:document.getElementById('zvFlipHint').textContent }))()");
    check('Make flashcards spotlights the card and reveals its answer, and the card still flips back',
      cards.spotlight && cards.focused && cards.expanded === 'true' && /extra space/.test(cards.text) && cards.hint === 'Tap to flip back' && cards.visible &&
      flippedBack.expanded === 'false' && /What happens to water/.test(flippedBack.text) && flippedBack.hint === 'Tap to flip',
      JSON.stringify({ cards, flippedBack }));

    // Dark desktop: palette and contrast.
    const darkLoaded = await loadSite(c, 'dark', 1440, 1000, false, 1);
    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"simple\"]').click(); true");
    await sleep(280);
    const dark = await c.ev(`(() => {
      const body = getComputedStyle(document.body).backgroundColor;
      const stage = getComputedStyle(document.getElementById('sample')).backgroundColor;
      const answer = document.querySelector('.zv-answer');
      const iceBox = document.querySelector('.zv-d-box-ice');
      const iceNode = document.querySelector('.zv-d-dots-ice circle');
      const note = document.querySelector('.zv-d-note');
      const chip = document.querySelector('.zv-chip[data-zv-chip="simple"]');
      const orb = document.querySelector('.zv-mini-orb');
      const blue = [];
      const els = [answer, ...answer.querySelectorAll('*')].filter(el => !orb || !el.classList.contains('zv-mini-orb'));
      for (const el of els) {
        const cs = getComputedStyle(el);
        for (const val of [cs.color, cs.backgroundColor, cs.borderTopColor]) {
          const m = val.match(/rgba?\\((\\d+), (\\d+), (\\d+)(?:, ([\\d.]+))?\\)/);
          if (!m) continue;
          const r = +m[1], g = +m[2], b = +m[3], a = m[4] === undefined ? 1 : +m[4];
          if (a > 0.2 && b > 120 && b - Math.max(r, g) > 40) blue.push(val);
        }
      }
      return { body, stage, iceFill:getComputedStyle(iceBox).fill, iceNodeFill:getComputedStyle(iceNode).fill, noteFill:getComputedStyle(note).fill,
        chipBg:getComputedStyle(chip).backgroundColor, chipColor:getComputedStyle(chip).color, blue:blue.slice(0, 4) };
    })()`);
    await c.shot('landing-sample-dark');
    check('Dark sample keeps the editorial dark palette, readable diagram fills and an inverted coral active chip with no stray blue accents',
      darkLoaded && dark.body === 'rgb(17, 20, 25)' && dark.stage === 'rgba(0, 0, 0, 0)' && dark.iceFill === 'rgba(251, 91, 52, 0.08)' &&
      dark.iceNodeFill === 'rgb(251, 91, 52)' && dark.noteFill === 'rgb(154, 163, 175)' &&
      dark.chipBg === 'rgb(251, 91, 52)' && dark.chipColor === 'rgb(20, 24, 31)' && dark.blue.length === 0,
      JSON.stringify(dark));

    // Mobile 390: fit and chip interactions.
    const mobileLoaded = await loadSite(c, 'dark', 390, 844, true, 2);
    await c.ev("document.querySelector('.zv-chip[data-zv-chip=\"example\"]').click(); true");
    await sleep(150);
    const mobile = await c.ev("(() => { const doc=document.documentElement; const ans=document.querySelector('.zv-answer').getBoundingClientRect(); const svg=document.querySelector('.zv-drawing svg').getBoundingClientRect(); const chips=[...document.querySelectorAll('.zv-chip')].map(b=>b.getBoundingClientRect()); return { sw:doc.scrollWidth, vw:innerWidth, ansL:Math.round(ans.left), ansR:Math.round(ans.right), svgL:Math.round(svg.left), svgR:Math.round(svg.right), chipsIn:chips.every(r=>r.left >= ans.left - 1 && r.right <= ans.right + 1), badge:document.getElementById('zvAnswerBadge').textContent, copy:document.getElementById('zvAnswerCopy').textContent }; })()");
    await c.shot('landing-sample-mobile-dark');
    check('390 px mobile keeps the diagram and chips inside the answer card with no horizontal overflow and working chip copy',
      mobileLoaded && mobile.sw <= mobile.vw + 1 && mobile.svgL >= mobile.ansL - 1 && mobile.svgR <= mobile.ansR + 1 && mobile.chipsIn &&
      mobile.badge === 'Everyday example' && /crowded room/.test(mobile.copy),
      JSON.stringify(mobile));

    // 280 px fold: fit.
    const foldLoaded = await loadSite(c, 'light', 280, 653, true, 2);
    const fold = await c.ev("(() => { const doc=document.documentElement; const ans=document.querySelector('.zv-answer').getBoundingClientRect(); const svg=document.querySelector('.zv-drawing svg').getBoundingClientRect(); const chips=[...document.querySelectorAll('.zv-chip')].map(b=>b.getBoundingClientRect()); return { sw:doc.scrollWidth, vw:innerWidth, svgL:Math.round(svg.left), svgR:Math.round(svg.right), ansL:Math.round(ans.left), ansR:Math.round(ans.right), chipsIn:chips.every(r=>r.left >= ans.left - 1 && r.right <= ans.right + 1), labels:document.querySelector('.zv-drawing svg').getAttribute('viewBox') }; })()");
    check('280 px fold keeps the upgraded diagram and chip row inside the card with no horizontal overflow',
      foldLoaded && fold.sw <= fold.vw + 1 && fold.svgL >= fold.ansL - 1 && fold.svgR <= fold.ansR + 1 && fold.chipsIn && fold.labels === '0 0 440 148',
      JSON.stringify(fold));

    check('no uncaught page exceptions across landing sample QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
    check('no console errors across landing sample QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
    const localFails = c.netFail.filter(x => !/^FAILED /.test(x) || /\/site\/|\/assets\//.test(x));
    check('no same-origin failed requests across landing sample QA', localFails.length === 0, localFails.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
