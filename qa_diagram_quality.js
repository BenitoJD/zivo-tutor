#!/usr/bin/env node
/* Diagram quality QA.
 * Loads a real finished house-style SVG (the worked-example Stack vs queue diagram
 * with a transparent white canvas) into a normal assistant reply and verifies the
 * diagram card keeps a white paper canvas in Light and Dark, fits the column and
 * 390 px mobile viewport, preserves the 16:10 SVG, and keeps ink labels readable
 * with high contrast. No LLM calls. */
const fs = require('fs');
const path = require('path');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_diagram_quality_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 460) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}
const WORKED = fs.readFileSync(path.join(process.cwd(), 'harness/skills/diagram/references/worked-examples.md'), 'utf8');
const MATCH = WORKED.match(/<svg[\s\S]*?<\/svg>/);
if (!MATCH) { console.error('QA FATAL: no SVG in worked-examples.md'); process.exit(2); }
const PAPER_SVG = MATCH[0];
// The worked example uses a transparent canvas (no full-bleed background rect) by design.
if (/<rect[^>]*(?:width="480"|x="0" y="0")/.test(PAPER_SVG)) console.warn('worked example unexpectedly has a full canvas rect');

const inject = `(() => {
  hideWelcome();
  try { const s=document.getElementById('starterSkipBtn'); if (s) s.click(); } catch (e) {}
  addUser('Compare a stack and a queue.');
  const row = addAssistant('A stack removes the newest item first, while a queue removes the oldest item first.', null, 'high', null, ${JSON.stringify(PAPER_SVG)}, null, { history: true, messageId: 9301, sessionId: 'qa-diagram-quality', blocks: [], sources: [] });
  window.scrollTo(0, 0);
  return true;
})()`;

const SNAP = `(() => {
  const q = s => document.querySelector(s);
  const cs = e => e ? getComputedStyle(e) : null;
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
  const card = q('#thread .msg.ai .diagram-card:not(.diagram-pending)');
  if (!card) return { missing: true };
  const svg = card.querySelector('svg');
  const ccs = cs(card), scs = cs(svg), bcs = cs(document.body);
  const r = card.getBoundingClientRect(), sr = svg ? svg.getBoundingClientRect() : null;
  const padL = parseFloat(ccs.paddingLeft) || 0, padR = parseFloat(ccs.paddingRight) || 0;
  const parseRgb = s => { const m = /rgba?\\(\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)/.exec(s || ''); return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null; };
  const lum = rgb => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]); };
  const contrast = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  const white = [255, 255, 255];
  const cardBg = parseRgb(ccs.backgroundColor);
  const svgBg = parseRgb(scs.backgroundColor);
  const texts = svg ? Array.from(svg.querySelectorAll('text')).map(el => {
    const fill = getComputedStyle(el).fill;
    const rgb = parseRgb(fill);
    return { text: el.textContent.trim(), fill: fill, rgb: rgb, fontAttr: parseFloat(el.getAttribute('font-size')) || 0, contrastWhite: rgb ? +contrast(rgb, white).toFixed(2) : 0 };
  }) : [];
  const nonWhite = texts.filter(t => !(t.rgb && t.rgb[0] === 255 && t.rgb[1] === 255 && t.rgb[2] === 255));
  const scale = svg && svg.getScreenCTM ? Math.sqrt(Math.abs(svg.getScreenCTM().a * svg.getScreenCTM().d - svg.getScreenCTM().b * svg.getScreenCTM().c)) : 0;
  const minFs = texts.length ? Math.min.apply(null, texts.map(t => t.fontAttr)) : 0;
  return {
    theme: document.documentElement.dataset.theme,
    bodyBg: bcs.backgroundColor, bodyLum: lum(parseRgb(bcs.backgroundColor) || [255, 255, 255]),
    cardBg: ccs.backgroundColor, cardBgRgb: cardBg, cardBorder: ccs.borderTopColor,
    cardRadius: ccs.borderRadius, cardBoxShadow: ccs.boxShadow, cardPadL: padL, cardPadR: padR,
    hasAlt: !!card.querySelector('.lb-alt'),
    readAsText: /Read as text/.test(card.textContent || ''),
    copyBtns: document.querySelectorAll('#thread .msg.ai .reply-copy').length,
    downloadBtns: document.querySelectorAll('#thread .msg.ai .reply-download').length,
    card: rr(card), svg: rr(svg), svgBg: scs.backgroundColor, svgBgRgb: svgBg,
    viewBox: svg ? svg.getAttribute('viewBox') : null, svgRole: svg ? svg.getAttribute('role') : null,
    title: svg && svg.querySelector('title') ? svg.querySelector('title').textContent : '',
    desc: svg && svg.querySelector('desc') ? svg.querySelector('desc').textContent : '',
    texts: texts, nonWhite: nonWhite, minInkContrast: nonWhite.length ? Math.min.apply(null, nonWhite.map(t => t.contrastWhite).concat([99])) : 0,
    titleText: texts.filter(t => t.text === 'Stack vs queue')[0] || null,
    minFontCss: +(minFs * scale).toFixed(2),
    cards: document.querySelectorAll('#thread .msg.ai .diagram-card').length,
    svgs: document.querySelectorAll('#thread .msg.ai .diagram-card svg').length,
    cardOverflow: card.scrollWidth > card.clientWidth + 1,
    svgInsideCard: !!(sr && sr.left >= r.left - 1 && sr.right <= r.right + 1 && sr.top >= r.top - 1 && sr.bottom <= r.bottom + 1),
    svgFillsCard: !!(sr && Math.abs(sr.width - (r.width - padL - padR)) <= 2),
    aspect: sr ? +(sr.width / sr.height).toFixed(3) : 0,
    sw: document.documentElement.scrollWidth, vw: innerWidth
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1. Light desktop: white paper, house geometry, readable ink.
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(inject);
    await c.waitFor("!!document.querySelector('#thread .msg.ai .diagram-card:not(.diagram-pending) svg')", 5000);
    await sleep(180);
    const light = await c.ev(SNAP);
    await c.shot('diagram-paper-light');
    check('Light desktop renders the finished house-style diagram in one clean card: 0 0 480 300 viewBox, 16:10 fit, title and desc intact, no overflow',
      light && !light.missing && light.theme === 'light' && light.cards === 1 && light.svgs === 1 && light.viewBox === '0 0 480 300' && light.svgRole === 'group' &&
      /^Stack vs queue/.test(light.title) && light.desc.length > 20 && light.aspect >= 1.58 && light.aspect <= 1.62 &&
      light.svgFillsCard && light.svgInsideCard && !light.cardOverflow && light.sw <= light.vw + 1,
      JSON.stringify(light));
    check('Light diagram card and SVG keep a pure white paper canvas with high-contrast ink labels and no decorative shadow',
      light && light.cardBgRgb && light.cardBgRgb[0] === 255 && light.cardBgRgb[1] === 255 && light.cardBgRgb[2] === 255 &&
      light.svgBgRgb && light.svgBgRgb[0] === 255 && light.svgBgRgb[1] === 255 && light.svgBgRgb[2] === 255 &&
      light.cardBoxShadow === 'none' && light.nonWhite.length >= 8 && light.minInkContrast >= 4.5 &&
      light.titleText && light.titleText.fontAttr === 28 && light.titleText.fill === 'rgb(15, 23, 42)' && light.titleText.contrastWhite >= 12,
      JSON.stringify({ cardBg: light && light.cardBg, svgBg: light && light.svgBg, minContrast: light && light.minInkContrast, labels: light && light.nonWhite.length, title: light && light.titleText }));

    // 2. Dark desktop: paper must stay white so the transparent-canvas SVG stays readable.
    await c.load('dark', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(inject);
    await c.waitFor("!!document.querySelector('#thread .msg.ai .diagram-card:not(.diagram-pending) svg')", 5000);
    await sleep(180);
    const dark = await c.ev(SNAP);
    await c.shot('diagram-paper-dark');
    check('Dark desktop keeps the diagram card and transparent SVG on a white paper canvas instead of darkening the house palette',
      dark && !dark.missing && dark.theme === 'dark' && dark.bodyLum < 0.08 && dark.cards === 1 && dark.svgs === 1 &&
      dark.cardBg === 'rgb(255, 255, 255)' && dark.svgBg === 'rgb(255, 255, 255)' &&
      dark.cardBorder === 'rgba(255, 255, 255, 0.16)' && parseFloat(dark.cardRadius) >= 12 && dark.cardBoxShadow === 'none' &&
      dark.viewBox === '0 0 480 300' && dark.svgFillsCard && dark.svgInsideCard && !dark.cardOverflow && dark.sw <= dark.vw + 1,
      JSON.stringify({ theme: dark && dark.theme, bodyLum: dark && dark.bodyLum, cardBg: dark && dark.cardBg, svgBg: dark && dark.svgBg, border: dark && dark.cardBorder, radius: dark && dark.cardRadius, card: dark && dark.card, svg: dark && dark.svg }));
    check('Dark diagram ink stays readable on the white paper with strong contrast (no dark text on a dark card)',
      dark && dark.nonWhite.length >= 8 && dark.minInkContrast >= 4.5 && dark.titleText && dark.titleText.fill === 'rgb(15, 23, 42)' &&
      dark.titleText.contrastWhite >= 12 && dark.minFontCss >= 12.5,
      JSON.stringify({ minContrast: dark && dark.minInkContrast, title: dark && dark.titleText, minFontCss: dark && dark.minFontCss }));

    // 3. Dark 390 px mobile: paper, scale and fit.
    await c.viewport(390, 844, true, 2);
    await c.load('dark', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.ev(inject);
    await c.waitFor("!!document.querySelector('#thread .msg.ai .diagram-card:not(.diagram-pending) svg')", 5000);
    await sleep(180);
    const mobile = await c.ev(SNAP);
    await c.shot('diagram-paper-mobile-dark');
    check('390 px dark mobile keeps the white diagram paper, scales the 480x300 SVG to the card and keeps every label readable with no horizontal overflow',
      mobile && !mobile.missing && mobile.theme === 'dark' && mobile.cardBg === 'rgb(255, 255, 255)' && mobile.svgBg === 'rgb(255, 255, 255)' &&
      mobile.viewBox === '0 0 480 300' && mobile.cards === 1 && mobile.svgs === 1 && mobile.svgFillsCard && mobile.svgInsideCard && !mobile.cardOverflow &&
      mobile.card.l >= 0 && mobile.card.r <= 390 && mobile.sw <= mobile.vw + 1 && mobile.minInkContrast >= 4.5 && mobile.minFontCss >= 12.5 && mobile.aspect >= 1.58 && mobile.aspect <= 1.62,
      JSON.stringify({ card: mobile && mobile.card, svg: mobile && mobile.svg, minFontCss: mobile && mobile.minFontCss, contrast: mobile && mobile.minInkContrast, sw: mobile && mobile.sw, vw: mobile && mobile.vw }));

    check('Diagram cards omit the Read as text disclosure and the image Download action while keeping Copy in Light, Dark and mobile',
      [light, dark, mobile].every(s => s && s.hasAlt === false && s.readAsText === false && s.downloadBtns === 0 && s.copyBtns === 1),
      JSON.stringify({ light: light && { alt: light.hasAlt, download: light.downloadBtns, copy: light.copyBtns }, dark: dark && { alt: dark.hasAlt, download: dark.downloadBtns }, mobile: mobile && { alt: mobile.hasAlt, download: mobile.downloadBtns } }));

    check('no uncaught page exceptions across diagram quality QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 450));
    check('no console errors across diagram quality QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 450));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across diagram quality QA', badNet.length === 0, badNet.join(' | ').slice(0, 450));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
