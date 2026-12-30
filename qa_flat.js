#!/usr/bin/env node
/* Flat UI QA: every surface, menu and state renders as solid flat color with crisp rules.
 * Verifies no gradients, blur, glows, shadows or filters on any visible element/pseudo-element
 * outside the deliberate Tide Lens / Moon-tide orb material and its aura layers, checks glass
 * orb pixels, Light/Dark/mobile/fold layouts, chat + study blocks + menus + trace + live bubble +
 * edit + upload + dictation + history states, and the exported study note CSS.
 * Requires Chrome CDP on :9222 (fake mic flags for the voice checks) and Zivo on ZIVO_URL.
 */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_flat_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); }
}

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Stack and queue"><rect x="20" y="30" width="190" height="240" rx="16" fill="#eef4ff" stroke="#2c65e9" stroke-width="2"/><rect x="270" y="30" width="190" height="240" rx="16" fill="#f2fbf5" stroke="#2f7a4c" stroke-width="2"/><text x="115" y="70" text-anchor="middle" font-size="20" font-weight="700" fill="#172033">Stack</text><text x="365" y="70" text-anchor="middle" font-size="20" font-weight="700" fill="#172033">Queue</text><rect x="55" y="96" width="120" height="36" rx="8" fill="#2c65e9"/><rect x="55" y="140" width="120" height="36" rx="8" fill="#7ba2f8"/><rect x="55" y="184" width="120" height="36" rx="8" fill="#b9ccfb"/><rect x="305" y="96" width="120" height="36" rx="8" fill="#b9e6c8"/><rect x="305" y="140" width="120" height="36" rx="8" fill="#7bc895"/><rect x="305" y="184" width="120" height="36" rx="8" fill="#3d9b63"/></svg>';
const QUIZ = { question: 'Which structure removes the most recently added item first?', options: ['Queue', 'Stack', 'Tree', 'Graph'], answer: 1, explanation: 'A stack is last in, first out, so the newest item leaves first.' };
const REPLY = 'A stack removes the most recently added item first, while a queue removes the oldest. Think of a stack of plates and a checkout line.';
const FLOW = { type: 'flowchart', title: 'How a bill becomes law', nodes: [{ id: 'a', label: 'Bill is drafted', kind: 'start' }, { id: 'b', label: 'Committees review', detail: 'Both houses can amend.' }, { id: 'c', label: 'Both houses vote', kind: 'decision' }, { id: 'd', label: 'President signs', kind: 'end' }], edges: [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }, { from: 'c', to: 'd', label: 'Yes' }, { from: 'c', to: 'b', label: 'No' }] };
const TL = { type: 'timeline', title: 'Three key dates', events: [{ when: '15 Aug 1947', title: 'Independence', detail: 'India becomes independent.' }, { when: '26 Nov 1949', title: 'Constitution adopted', detail: 'The Constituent Assembly adopts it.' }, { when: '26 Jan 1950', title: 'Republic', detail: 'The Constitution comes into force.' }] };
const FC = { type: 'flashcards', title: 'Key dates', cards: [{ front: 'When did India become independent?', back: '15 August 1947' }, { front: 'When was the Constitution adopted?', back: '26 November 1949' }, { front: 'When did India become a republic?', back: '26 January 1950' }] };
const MM = { type: 'mindmap', title: 'Photosynthesis', center: 'Photosynthesis', branches: [{ label: 'Inputs', items: ['Sunlight', 'Water', 'Carbon dioxide'] }, { label: 'Outputs', items: ['Glucose', 'Oxygen'] }, { label: 'Site', items: ['Chloroplasts'] }] };
const CMP = { type: 'compare', title: 'Mitosis vs meiosis', columns: ['Mitosis', 'Meiosis'], rows: [{ label: 'Purpose', cells: ['Growth and repair', 'Make gametes'] }, { label: 'Divisions', cells: ['One', 'Two'] }] };
const TERMS = { type: 'terms', title: 'Key terms', items: [{ term: 'Stack', meaning: 'Last in, first out.', example: 'Plate pile' }, { term: 'Queue', meaning: 'First in, first out.', example: 'Checkout line' }] };
const STEPS = { type: 'steps', title: 'Reverse a list', steps: [{ title: 'Use slicing', detail: 'mylist[::-1] returns a reversed copy.', tip: 'Original stays unchanged.' }, { title: 'Use reversed()', detail: 'list(reversed(mylist)) returns a list.' }] };
const CODEREVIEW = { type: 'codereview', title: 'Find the off-by-one bug', language: 'Python', prompt: 'This function should return the last item in the list. It crashes on every call. Find the buggy line.', code: 'def last_item(items):\n    return items[len(items)]', line: 2, line_end: 2, explanation: 'A list of length n has valid indexes 0 through n-1, so items[len(items)] reads one slot past the end and raises IndexError.', hint: 'Which indexes exist for a list of length n?', fix: 'return items[len(items) - 1]' };
const SOURCES = [{ n: 1, title: 'Stack (abstract data type)', url: 'https://en.wikipedia.org/wiki/Stack_(abstract_data_type)', site: 'en.wikipedia.org' }, { n: 2, title: 'Queue (abstract data type)', url: 'https://en.wikipedia.org/wiki/Queue_(abstract_data_type)', site: 'en.wikipedia.org' }];

const AUDIT_FN = `(() => {
  const bad = [];
  const orbClasses = ['orb-canvas', 'hero-orb-wrap', 'wave', 'voice-dock-orb'];
  const isOrbEl = el => !!(el.classList && orbClasses.some(c => el.classList.contains(c)));
  const checkEl = (el, pseudo) => {
    // The orb material (WebGL glass canvas + its aura/halo pseudo-elements) is the one
    // intentional exception; every other element and pseudo-element must stay flat.
    if (pseudo) { if (el.closest && el.closest('.hero-orb-wrap, .wave, .voice-dock-orb')) return; }
    else if (isOrbEl(el)) return;
    const cs = getComputedStyle(el, pseudo || null);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    if (pseudo && cs.content === 'none') return;
    const tag = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).join('.') : '');
    const where = (pseudo ? tag + pseudo : tag).slice(0, 90);
    const rec = {};
    if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.backgroundImage = cs.backgroundImage.slice(0, 100);
    if (cs.maskImage && cs.maskImage !== 'none') rec.maskImage = cs.maskImage.slice(0, 100);
    if (cs.webkitMaskImage && cs.webkitMaskImage !== 'none') rec.webkitMaskImage = cs.webkitMaskImage.slice(0, 100);
    if (cs.boxShadow && cs.boxShadow !== 'none') rec.boxShadow = cs.boxShadow.slice(0, 100);
    if (cs.textShadow && cs.textShadow !== 'none') rec.textShadow = cs.textShadow.slice(0, 80);
    if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 80);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdropFilter = cs.backdropFilter.slice(0, 80);
    if (cs.webkitBackdropFilter && cs.webkitBackdropFilter !== 'none') rec.webkitBackdropFilter = cs.webkitBackdropFilter.slice(0, 80);
    if (Object.keys(rec).length) bad.push(Object.assign({ where }, rec));
  };
  document.querySelectorAll('body *').forEach(el => { checkEl(el); checkEl(el, '::before'); checkEl(el, '::after'); });
  return bad;
})()`;

function pixelAudit(items) {
  const py = process.env.ZIVO_PYTHON || path.join(process.cwd(), '.venv/bin/python');
  const script = [
    'import json,sys',
    'from collections import Counter',
    'from PIL import Image',
    'items=json.loads(sys.argv[1]); out={}',
    'for it in items:',
    '    im=Image.open(it["path"]).convert("RGB").crop(tuple(it["box"]))',
    '    data=list(im.getdata()); total=len(data)',
    '    exact=Counter(data); top=exact.most_common(3); top_cov=sum(n for _,n in top)/float(total)',
    '    q=Counter((r//8,g//8,b//8) for r,g,b in data); qtop=q.most_common(8); q_cov=sum(n for _,n in qtop)/float(total)',
    '    blue=sum(1 for r,g,b in data if abs(r-44)<=14 and abs(g-101)<=14 and abs(b-233)<=14)',
    '    rose=sum(1 for r,g,b in data if r-g>24 and r-b>6 and r>95)',
    '    white=sum(1 for r,g,b in data if r>=246 and g>=246 and b>=246)',
    '    bg=it.get("bg",[252,252,250]); bgok=sum(1 for r,g,b in data if abs(r-bg[0])<=2 and abs(g-bg[1])<=2 and abs(b-bg[2])<=2)',
    '    lum=sum(0.2126*r+0.7152*g+0.0722*b for r,g,b in data)/float(total)/255',
    '    out[it["key"]]={"top":[[list(c),n] for c,n in top],"topCoverage":round(top_cov,4),"quantTopCoverage":round(q_cov,4),"quantColors":len(q),"blue":round(blue/float(total),4),"rose":round(rose/float(total),4),"white":round(white/float(total),4),"meanLum":round(lum,4),"bg":round(bgok/float(total),4),"size":list(im.size)}',
    'print(json.dumps(out))'
  ].join('\n');
  const r = spawnSync(py, ['-c', script, JSON.stringify(items)], { encoding: 'utf8', timeout: 30000 });
  if (r.status !== 0) throw new Error('pixel audit failed: ' + ((r.stderr || '') + (r.stdout || '')).slice(0, 400));
  return JSON.parse(r.stdout.trim());
}

(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json();
  const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220));
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
  const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
  const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(700); };
  const viewport = async (w, h, dpr = 1, mobile = false) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
  const load = async (theme, hash = '') => { await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")}catch(e){}"); await send('Page.navigate', { url: APP + '/' + hash }); await waitReady(); };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); const buf = Buffer.from(r.data, 'base64'); const file = path.join(OUT, name + '.png'); fs.writeFileSync(file, buf); return file; };
  const audit = async () => ev(AUDIT_FN);
  const flat = async (label, list) => { const bad = await audit(); if (bad.length) list.push({ state: label, bad: bad.slice(0, 5), count: bad.length }); return bad; };

  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await viewport(1440, 900, 1, false);
  await send('Page.navigate', { url: APP + '/' }); await waitReady();

  // ── 1. Home Light + Dark: flat audit, solid surfaces, flat orb pixels ──
  const allBad = [];
  await load('light'); await sleep(450);
  await flat('home-light', allBad);
  const homeLight = await ev(`(() => {
    const cs = s => { const el = document.querySelector(s); return el ? getComputedStyle(el) : null; };
    const hero = document.getElementById('heroOrbBtn').getBoundingClientRect();
    const wave = document.getElementById('waveBtn').getBoundingClientRect();
    const wrapBefore = getComputedStyle(document.querySelector('.welcome .hero-orb-wrap'), '::before');
    const waveBefore = getComputedStyle(document.getElementById('waveBtn'), '::before');
    const brand = getComputedStyle(document.querySelector('.topbar .brand span'));
    return {
      body: cs('body').backgroundColor, topbar: cs('.topbar').backgroundColor, sidebar: cs('.history-sidebar').backgroundColor,
      wrap: cs('.composer-wrap').backgroundColor, composer: cs('.composer').backgroundColor,
      brandBg: brand.backgroundColor, brandImg: brand.backgroundImage, brandShadow: brand.boxShadow,
      wrapBeforeDisplay: wrapBefore.display, waveBeforeDisplay: waveBefore.display,
      wrapBeforeImg: wrapBefore.backgroundImage.slice(0, 60), wrapBeforeFilter: wrapBefore.filter,
      waveBeforeFilter: waveBefore.filter,
      heroAnim: getComputedStyle(document.getElementById('heroOrb')).animationName,
      orbGl: !!document.getElementById('heroOrb')._orbGL && !!document.getElementById('waveOrb')._orbGL,
      orbShadow: getComputedStyle(document.getElementById('waveOrb')).boxShadow,
      orbFilter: getComputedStyle(document.getElementById('heroOrb')).filter,
      speedBtnBg: cs('.voice-speed-btn').backgroundColor, speedBtnShadow: cs('.voice-speed-btn').boxShadow, speedBtnImg: cs('.voice-speed-btn').backgroundImage, metaDisplay: cs('.composer-meta').display,
      heroBox: [Math.round(hero.left), Math.round(hero.top), Math.round(hero.width), Math.round(hero.height)],
      waveBox: [Math.round(wave.left), Math.round(wave.top), Math.round(wave.width), Math.round(wave.height)],
      sw: document.documentElement.scrollWidth, vw: innerWidth
    };
  })()`);
  const homeLightFile = await shot('home-light');
  await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(120); await flat('speed-panel-light', allBad); await shot('speed-panel-light'); await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(80);
  check('Light home keeps solid paper surfaces, a flat brand dot and topbar controls, while the rose ink-cloud orb keeps its blurred rose aura and plum drop-shadow layers',
    homeLight.body === 'rgb(252, 252, 250)' && homeLight.topbar === 'rgb(252, 252, 250)' && homeLight.sidebar === 'rgb(246, 246, 243)' && homeLight.wrap === 'rgb(252, 252, 250)' &&
    homeLight.composer === 'rgb(255, 255, 255)' && homeLight.brandBg === 'rgb(44, 101, 233)' && homeLight.brandImg === 'none' && homeLight.brandShadow === 'none' &&
    homeLight.wrapBeforeDisplay === 'block' && homeLight.waveBeforeDisplay === 'block' && homeLight.wrapBeforeImg.startsWith('radial-gradient') && /blur\(16px\)/.test(homeLight.wrapBeforeFilter) && homeLight.waveBeforeFilter === 'blur(13px)' &&
    homeLight.orbGl && homeLight.heroAnim.includes('heroOrbFloat') && homeLight.orbShadow === 'none' && /drop-shadow/.test(homeLight.orbFilter) &&
    homeLight.speedBtnBg === 'rgb(255, 255, 255)' && homeLight.speedBtnShadow === 'none' && homeLight.speedBtnImg === 'none' && homeLight.metaDisplay === 'flex' && homeLight.sw <= homeLight.vw,
    JSON.stringify(homeLight));

  await load('dark'); await sleep(450);
  await flat('home-dark', allBad);
  const homeDark = await ev(`(() => {
    const cs = s => { const el = document.querySelector(s); return el ? getComputedStyle(el) : null; };
    const h = document.getElementById('heroOrbBtn').getBoundingClientRect(), w = document.getElementById('waveBtn').getBoundingClientRect();
    const speedBtn = cs('.voice-speed-btn');
    const wrapBefore = getComputedStyle(document.querySelector('.welcome .hero-orb-wrap'), '::before');
    return { heroFilter: cs('#heroOrb').filter, wrapBeforeImg: wrapBefore.backgroundImage.slice(0, 60), body: cs('body').backgroundColor, topbar: cs('.topbar').backgroundColor, sidebar: cs('.history-sidebar').backgroundColor, wrap: cs('.composer-wrap').backgroundColor, composer: cs('.composer').backgroundColor, h1: cs('.welcome h1').color, heroBox: [Math.round(h.left), Math.round(h.top), Math.round(h.width), Math.round(h.height)], waveBox: [Math.round(w.left), Math.round(w.top), Math.round(w.width), Math.round(w.height)], speedBtnBg: speedBtn.backgroundColor, speedBtnShadow: speedBtn.boxShadow, speedBtnImg: speedBtn.backgroundImage };
  })()`);
  const homeDarkFile = await shot('home-dark');
  await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(120); await flat('speed-panel-dark', allBad); await shot('speed-panel-dark'); await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(80);
  check('Dark home uses solid obsidian surfaces with the same solid brand fills and the luminous Midnight-rose ink-cloud orb with its rose aura',
    homeDark.body === 'rgb(5, 5, 8)' && homeDark.topbar === 'rgb(5, 5, 8)' && homeDark.sidebar === 'rgb(10, 11, 16)' && homeDark.wrap === 'rgb(5, 5, 8)' && homeDark.composer === 'rgb(20, 22, 29)' &&
    homeDark.h1 === 'rgb(244, 246, 251)' && homeDark.speedBtnBg === 'rgb(18, 21, 29)' && homeDark.speedBtnShadow === 'none' && homeDark.speedBtnImg === 'none' &&
    homeDark.wrapBeforeImg.startsWith('radial-gradient') && /drop-shadow\(rgba\(214, 92, 160/.test(homeDark.heroFilter),
    JSON.stringify(homeDark));

  const heroBox = h => [h[0] + 30, h[1] + 30, h[0] + h[2] - 30, h[1] + h[3] - 30];
  const waveBox = h => [h[0] + 5, h[1] + 5, h[0] + h[2] - 5, h[1] + h[3] - 5];
  const orbPixels = pixelAudit([
    { key: 'hero-light', path: homeLightFile, box: heroBox(homeLight.heroBox), bg: [252, 252, 250] },
    { key: 'wave-light', path: homeLightFile, box: waveBox(homeLight.waveBox), bg: [255, 255, 255] },
    { key: 'hero-dark', path: homeDarkFile, box: heroBox(homeDark.heroBox), bg: [5, 5, 8] }
  ]);
  // Ink-cloud orb: pastel cream/blush wash with rose-magenta plumes on Light; luminous magenta/rose clouds on plum in Dark.
  const roseInkHero = p => p && p.quantColors >= 20 && p.topCoverage <= 0.15 && p.quantTopCoverage <= 0.78 && p.rose >= 0.04 && p.blue <= 0.02 && p.meanLum >= 0.55 && p.meanLum <= 0.86;
  const roseInkWave = p => p && p.quantColors >= 25 && p.topCoverage <= 0.15 && p.rose >= 0.04 && p.blue <= 0.02 && p.meanLum >= 0.52 && p.meanLum <= 0.86;
  const roseInkDark = p => p && p.quantColors >= 25 && p.topCoverage <= 0.15 && p.rose >= 0.15 && p.meanLum >= 0.18 && p.meanLum <= 0.58;
  check('hero and composer orbs render the rose ink-cloud orb on Light paper and the luminous Midnight-rose ink-cloud orb on Dark obsidian instead of flat single-color discs',
    roseInkHero(orbPixels['hero-light']) && roseInkWave(orbPixels['wave-light']) && roseInkDark(orbPixels['hero-dark']),
    JSON.stringify(orbPixels));

  // ── 2. Sidebar states (loaded, active, rename, delete confirm, empty, search empty, offline, drawer) ──
  await load('light'); await sleep(180);
  const sidebarSnap = await ev(`(() => {
    historyLoaded = true; historyError = false; historyQuery = ''; activeHistoryId = 'qa-flat-1'; activeHistoryTitle = 'Flat surfaces';
    const now = Date.now();
    historySessions = [{ id: 'qa-flat-1', title: 'Flat surfaces', preview: 'Solid cards and crisp borders.', updated_at: new Date(now).toISOString() }, { id: 'qa-flat-2', title: 'Earlier chat', preview: 'A quiet paper sidebar.', updated_at: new Date(now - 86400000).toISOString() }];
    renderHistoryList(); updateTopbarTitle(); return true;
  })()`);
  await sleep(160); await flat('sidebar-loaded', allBad); await shot('sidebar-loaded');
  const sideStyles = await ev(`(() => { const cs = s => getComputedStyle(document.querySelector(s)); return { side: cs('.history-sidebar').backgroundColor, active: cs('.history-item.is-active .history-open').backgroundColor, bar: getComputedStyle(document.querySelector('.history-item.is-active'), '::before').backgroundColor, newBg: cs('.history-new').backgroundColor, newIco: cs('.history-new-ico').backgroundColor, search: cs('.history-search-input').backgroundColor, itemTitle: cs('.history-title').color }; })()`);
  await ev("document.querySelector('.history-item .history-edit').click()"); await sleep(120); await flat('sidebar-rename', allBad);
  const rename = await ev("(() => { const i=document.querySelector('.history-rename'); if(!i) return null; const cs=getComputedStyle(i); return { bg: cs.backgroundColor, outline: cs.outlineStyle, shadow: cs.boxShadow }; })()");
  await ev("document.querySelector('.history-rename').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); await sleep(120);
  await ev("document.querySelector('.history-item .history-del').click()"); await sleep(420); await flat('sidebar-confirming', allBad);
  const confirming = await ev("(() => { const d=document.querySelector('.history-del.is-confirming'); if(!d) return null; const cs=getComputedStyle(d); return { bg: cs.backgroundColor, color: cs.color }; })()");
  await ev("document.getElementById('historySearch').value='zzzz'; historyQuery='zzzz'; renderHistoryList();"); await sleep(120); await flat('sidebar-search-empty', allBad);
  const searchEmpty = await ev("(() => { const a=document.querySelector('.history-empty-art'); const em=document.querySelector('.history-empty'); return { state: em?em.dataset.state:null, artBg: a?getComputedStyle(a).backgroundColor:null, artImg: a?getComputedStyle(a).backgroundImage:null, artShadow: a?getComputedStyle(a).boxShadow:null }; })()");
  await ev("document.getElementById('historySearch').value=''; historyQuery=''; historySessions=[]; renderHistoryList();"); await sleep(120); await flat('sidebar-empty', allBad);
  const emptyArt = await ev("(() => { const a=document.querySelector('.history-empty-art'); const em=document.querySelector('.history-empty'); return { state: em?em.dataset.state:null, artBg: a?getComputedStyle(a).backgroundColor:null, artImg: a?getComputedStyle(a).backgroundImage:null, artShadow: a?getComputedStyle(a).boxShadow:null }; })()");
  await ev("historyError=true; renderHistoryList();"); await sleep(120); await flat('sidebar-offline', allBad);
  check('sidebar states are flat solid surfaces: loaded list, active row, rename, delete confirm, search empty, empty and offline',
    sidebarSnap && sideStyles.side === 'rgb(246, 246, 243)' && sideStyles.active === 'rgb(230, 238, 252)' && sideStyles.bar === 'rgb(44, 101, 233)' && sideStyles.newBg === 'rgb(255, 255, 255)' && sideStyles.newIco === 'rgb(237, 243, 255)' &&
    rename && rename.bg === 'rgb(255, 255, 255)' && rename.outline === 'solid' && rename.shadow === 'none' && confirming && confirming.bg === 'rgb(248, 233, 230)' &&
    searchEmpty.state === 'search' && searchEmpty.artBg === 'rgb(240, 240, 237)' && searchEmpty.artImg === 'none' && searchEmpty.artShadow === 'none' &&
    emptyArt.state === 'empty' && emptyArt.artBg === 'rgb(237, 243, 255)' && emptyArt.artImg === 'none' && emptyArt.artShadow === 'none',
    JSON.stringify({ sideStyles, rename, confirming, searchEmpty, emptyArt }));

  // ── 3. Rich chat Light + Dark: flat audit, solid surfaces, feedback, send, all study blocks ──
  async function richChat(theme) {
    await load(theme); await sleep(200);
    await ev(`(() => {
      window.__origFetchFlat = window.fetch;
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u === '/api/quiz_answer' || u === '/api/code_review') return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (u.indexOf('/api/upload') === 0) return new Promise(resolve => { window.__flatUploadDone = () => resolve(new Response(JSON.stringify({ ok: true, id: 'flat-att-1', filename: 'flat-notes.txt', chars: 420, preview: 'Flat paper notes', truncated: false, format: 'txt' }), { status: 200, headers: { 'Content-Type': 'application/json' } })); });
        if (u.indexOf('/api/dictation') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, entries: [{ id: 1, created_at: new Date().toISOString(), wpm: 132, words: 24, audio_sec: 10.9, finish_sec: 0.08, preview: 'Explain stacks and queues with a diagram.' }], summary: { count: 1, avg_wpm: 132, best_wpm: 132, latest_wpm: 132, total_words: 24, total_audio_sec: 10.9 } }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (u === '/api/writing' || u === '/api/writing/analyze') {
          const msgs = [{ id: 901, session_id: 'flat-writing', session_title: 'Flat chat', text: 'I has went to the store and buyed apples.', truncated: false, created_at: new Date().toISOString() }];
          const review = { overall: 'Clear sentence. Practice past tense verbs next.', items: [{ message_id: 901, original: msgs[0].text, corrected: 'I went to the store and bought apples.', improved: 'I went to the store and bought apples.', mistakes: [{ wrong: 'I has went', right: 'I went', why: 'Use the simple past tense went.' }, { wrong: 'buyed', right: 'bought', why: 'Buy is irregular: bought.' }], tips: ['Keep past verbs in the simple past tense.'], reviewed: true }] };
          return Promise.resolve(new Response(JSON.stringify({ ok: true, messages: msgs, total_messages: 1, has_more: false, fingerprint: 'flat-writing-fp', review: u === '/api/writing' ? null : review, reviewed_at: new Date().toISOString(), cached: false }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        return window.__origFetchFlat.apply(this, arguments);
      };
      hideWelcome();
      addUser('Explain stacks and queues with a diagram.', { messageId: 7000, dictation: { wpm: 148, words: 27, audio_sec: 11, finish_sec: 0.08 }, attachments: [{ filename: 'notes.pdf', chars: 120, format: 'pdf' }] });
      const x = addAssistant(${JSON.stringify(REPLY)}, 'AAAA', 'max', ${JSON.stringify(QUIZ)}, ${JSON.stringify(SVG)}, null, { messageId: 7001, blocks: ${JSON.stringify([FLOW, TL, FC])}, sources: ${JSON.stringify(SOURCES)}, reasoningMode: 'auto', reasoningWhy: 'balanced explanation depth' });
      x.complete();
      const x2 = addAssistant('Here is a mind map, a comparison table and the key terms for the same idea.', null, 'high', null, null, null, { messageId: 7002, blocks: ${JSON.stringify([MM, CMP, TERMS])}, sources: [] });
      x2.complete();
      const x3 = addAssistant('Use slicing or reversed() to copy a list in reverse order.', null, 'low', null, null, null, { messageId: 7003, blocks: ${JSON.stringify([STEPS, CODEREVIEW])}, sources: [] });
      x3.complete();
      const crCard = document.querySelector('.lb-codereview-card'); if (crCard) { crCard.querySelector('.cr-line[data-line="2"]').click(); const crTa = crCard.querySelector('.cr-explain'); crTa.value = 'len(items) is one past the last valid index.'; crTa.dispatchEvent(new Event('input', { bubbles: true })); crCard.querySelector('.cr-check').click(); }
      const firstCard = document.querySelector('.lb-fc-card'); if (firstCard) firstCard.click();
      setState('idle'); scrollTo(0, 0);
      const inp = document.getElementById('input'); inp.value = 'Follow up'; inp.dispatchEvent(new Event('input', { bubbles: true }));
      return true;
    })()`);
    await sleep(360);
    await ev("document.querySelectorAll('.quiz-option')[0].click()"); await sleep(220);
    const chat = await ev(`(() => {
      const el = s => document.querySelector(s);
      const cs = s => { const e = el(s); return e ? getComputedStyle(e) : null; };
      const bg = s => { const c = cs(s); return c ? c.backgroundColor : null; };
      const pseudoBg = (s, p) => { const e = el(s); return e ? getComputedStyle(e, p).backgroundColor : null; };
      const send = document.getElementById('sendBtn');
      return {
        theme: document.documentElement.dataset.theme,
        bubble: bg('.msg.user .bubble'), bubbleImg: cs('.msg.user .bubble') ? cs('.msg.user .bubble').backgroundImage : null,
        quiz: bg('.quiz'), option: bg('.quiz-option:not(.correct):not(.incorrect)'), correct: bg('.quiz-option.correct'), incorrect: bg('.quiz-option.incorrect'), feedback: bg('.quiz-feedback'), feedbackColor: cs('.quiz-feedback') ? cs('.quiz-feedback').color : null,
        diagram: bg('.diagram-card'), lbcard: bg('.lb-card'), timelineLine: pseudoBg('.lb-timeline', '::before'), timelineDot: pseudoBg('.lb-tl-item', '::before'),
        stepNum: bg('.lb-step-num'), fc: bg('.lb-fc-card'), fcBack: bg('.lb-fc-card.is-back'),
        footerNote: bg('.lb-fc-done'), source: bg('.source-chip'), sourceNum: bg('.source-num'),
        sendDisabled: send.disabled, sendBg: getComputedStyle(send).backgroundColor, sendImg: getComputedStyle(send).backgroundImage, sendColor: getComputedStyle(send).color,
        replyBg: bg('.reply-copy'), replyImg: cs('.reply-copy') ? cs('.reply-copy').backgroundImage : null,
        fileChip: bg('.msg-file'), dictationDot: cs('.dictation-meta .dm-dot') ? cs('.dictation-meta .dm-dot').boxShadow : null,
        editBtn: bg('.user-edit-btn'), rowCount: document.querySelectorAll('#thread .msg').length,
        crPanel: bg('.cr-code-panel'), crLine: bg('.cr-line.is-correct'), crResult: bg('.cr-result'), crTextarea: bg('.cr-explain'), crFix: bg('.cr-fix-code'), hasBlocks: document.querySelectorAll('.study-blocks > .lb-card').length, hasSources: document.querySelectorAll('.source-chip').length
      };
    })()`);
    await flat('chat-' + theme, allBad); await shot('chat-' + theme);
    // Edit card open
    await ev("document.querySelector('.user-edit-btn').click()"); await sleep(150);
    await flat('edit-' + theme, allBad);
    const edit = await ev("(() => { const c=document.querySelector('.user-edit-card'); const cs=getComputedStyle(c); const ta=getComputedStyle(c.querySelector('.user-edit-input')); const sv=getComputedStyle(c.querySelector('.user-edit-save')); return { cardBg: cs.backgroundColor, cardBorder: cs.borderTopColor, cardImg: cs.backgroundImage, cardShadow: cs.boxShadow, inputBg: ta.backgroundColor, saveBg: sv.backgroundColor, saveImg: sv.backgroundImage, saveShadow: sv.boxShadow }; })()");
    await shot('edit-card-' + theme);
    await ev("document.querySelector('.user-edit-cancel').click()"); await sleep(100);
    // Menus
    await ev("document.getElementById('reasonBtn').click()"); await sleep(120); await flat('reason-menu-' + theme, allBad);
    const reasonMenu = await ev("(() => { const m=getComputedStyle(document.getElementById('reasonMenu')); const o=getComputedStyle(document.querySelector('.reason-opt[aria-checked=\"true\"]')); const ico=getComputedStyle(document.querySelector('.reason-opt[aria-checked=\"true\"] .reason-opt-ico')); return { bg: m.backgroundColor, img: m.backgroundImage, shadow: m.boxShadow, optBg: o.backgroundColor, icoBg: ico.backgroundColor, check: document.getElementById('reasonBtn').getAttribute('aria-expanded') }; })()");
    await ev("document.getElementById('reasonBtn').click()");
    await ev("document.getElementById('themeBtn').click()"); await sleep(120); await flat('theme-menu-' + theme, allBad);
    const themeMenu = await ev("(() => { const m=getComputedStyle(document.getElementById('themeMenu')); return { bg: m.backgroundColor, img: m.backgroundImage, shadow: m.boxShadow, open: !document.getElementById('themeMenu').hidden }; })()");
    await ev("document.getElementById('themeBtn').click()");
    // Dictation log
    await ev("window.ZivoDictation.open()"); await sleep(300);
    await flat('dictation-' + theme, allBad); await shot('dictation-' + theme);
    const dictation = await ev("(() => { const cs=s=>getComputedStyle(document.querySelector(s)); return { panel: cs('#dictationPanel').backgroundColor, panelImg: cs('#dictationPanel').backgroundImage, stat: cs('.dl-stat:not(.is-main)').backgroundColor, main: cs('.dl-stat.is-main').backgroundColor, chart: cs('.dl-chart').backgroundColor, item: cs('.dl-item').backgroundColor, bars: [...document.querySelectorAll('.dl-bar')].length, fill: cs('.dl-bar.is-latest').fill, download: cs('#dlDownload').backgroundColor }; })()");
    await ev("document.getElementById('dictationClose').click()");
    // Writing coach panel
    await ev("window.ZivoWriting.open()");
    await waitFor("window.ZivoWriting && ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(260);
    await flat('writing-' + theme, allBad); await shot('writing-' + theme);
    const writing = await ev("(() => { const cs = s => { const e = document.querySelector(s); return e ? getComputedStyle(e) : null; }; return { panel: cs('#writingPanel').backgroundColor, panelImg: cs('#writingPanel').backgroundImage, panelShadow: cs('#writingPanel').boxShadow, btn: cs('#writingBtn').backgroundColor, btnBorder: cs('#writingBtn').borderTopColor, btnImg: cs('#writingBtn').backgroundImage, overall: cs('.wc-overall').backgroundColor, card: cs('.wc-card').backgroundColor, wrong: cs('.wc-wrong').backgroundColor, right: cs('.wc-right').backgroundColor, analyze: cs('#wcAnalyzeBtn').backgroundColor, analyzeImg: cs('#wcAnalyzeBtn').backgroundImage, cards: document.querySelectorAll('.wc-card').length }; })()");
    await ev("document.getElementById('writingClose').click()"); await sleep(140);
    // Upload chip: uploading + ready states
    await ev("(() => { const f = new File(['alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega '.repeat(4)], 'flat-notes.txt', { type: 'text/plain' }); window.__flatUp = window.ZivoUpload.addFiles([f]); return true; })()");
    await sleep(220); await flat('upload-uploading-' + theme, allBad);
    const uploading = await ev("(() => { const c=document.querySelector('.zivo-upload-chip'); const cs=c?getComputedStyle(c):null; return { status: c?c.dataset.status:null, bg: cs?cs.backgroundColor:null, img: cs?cs.backgroundImage:null, shadow: cs?cs.boxShadow:null }; })()");
    await ev("window.__flatUploadDone()"); await sleep(260); await flat('upload-ready-' + theme, allBad); await shot('upload-' + theme);
    const ready = await ev("(() => { const c=document.querySelector('.zivo-upload-chip'); const cs=c?getComputedStyle(c):null; return { status: c?c.dataset.status:null, bg: cs?cs.backgroundColor:null, img: cs?cs.backgroundImage:null, shadow: cs?cs.boxShadow:null, border: cs?cs.borderTopColor:null }; })()");
    await ev("window.ZivoUpload.clearAttachments(); toast('Flat toast check');"); await sleep(160); await flat('toast-' + theme, allBad);
    const toast = await ev("(() => { const t=getComputedStyle(document.getElementById('toast')); return { bg: t.backgroundColor, color: t.color, img: t.backgroundImage, shadow: t.boxShadow }; })()");
    await ev("document.getElementById('toast').classList.remove('show')");
    return { chat, edit, reasonMenu, themeMenu, dictation, writing, uploading, ready, toast };
  }
  const light = await richChat('light');
  const dark = await richChat('dark');
  const lightSurfaces = light.chat.theme === 'light' && light.chat.bubble === 'rgb(236, 242, 252)' && light.chat.bubbleImg === 'none' && light.chat.quiz === 'rgb(255, 255, 255)' && light.chat.option === 'rgb(255, 255, 255)' &&
    light.chat.feedback === 'rgb(237, 243, 255)' && light.chat.diagram === 'rgb(255, 255, 255)' && light.chat.lbcard === 'rgb(255, 255, 255)' && light.chat.source === 'rgb(255, 255, 255)' && light.chat.sourceNum === 'rgb(237, 243, 255)' &&
    light.chat.timelineLine === 'rgb(44, 101, 233)' && light.chat.timelineDot === 'rgb(255, 255, 255)' && light.chat.stepNum === 'rgb(44, 101, 233)' && light.chat.fc === 'rgb(237, 243, 255)' && light.chat.fcBack === 'rgb(237, 243, 255)' && light.chat.crPanel === 'rgb(247, 249, 252)' && light.chat.crLine === 'rgb(234, 246, 238)' && light.chat.crResult === 'rgb(238, 249, 242)' && light.chat.crFix === 'rgb(241, 245, 251)' && light.chat.crTextarea === 'rgb(245, 247, 250)' && light.chat.hasBlocks === 8 &&
    light.chat.sendDisabled === false && light.chat.sendBg === 'rgb(18, 18, 18)' && light.chat.sendImg === 'none' && light.chat.sendColor === 'rgb(255, 255, 255)' && light.chat.replyImg === 'none' && light.chat.fileChip === 'rgb(255, 255, 255)';
  const darkSurfaces = dark.chat.theme === 'dark' && dark.chat.bubble === 'rgb(26, 63, 125)' && dark.chat.bubbleImg === 'none' && dark.chat.quiz === 'rgb(15, 17, 23)' && dark.chat.option === 'rgb(21, 24, 33)' &&
    dark.chat.feedback === 'rgb(23, 35, 59)' && dark.chat.diagram === 'rgb(15, 17, 23)' && dark.chat.lbcard === 'rgb(15, 17, 23)' && dark.chat.source === 'rgb(21, 25, 36)' && dark.chat.sourceNum === 'rgb(27, 44, 79)' &&
    dark.chat.timelineLine === 'rgb(126, 163, 255)' && dark.chat.timelineDot === 'rgb(15, 17, 23)' && dark.chat.stepNum === 'rgb(61, 118, 242)' && dark.chat.fc === 'rgb(27, 44, 77)' && dark.chat.fcBack === 'rgb(27, 44, 77)' && dark.chat.crPanel === 'rgb(13, 16, 23)' && dark.chat.crLine === 'rgb(19, 43, 29)' && dark.chat.crResult === 'rgb(19, 43, 29)' && dark.chat.crFix === 'rgb(13, 16, 23)' && dark.chat.crTextarea === 'rgb(21, 25, 34)' && dark.chat.hasBlocks === 8 &&
    dark.chat.sendDisabled === false && dark.chat.sendBg === 'rgb(238, 241, 248)' && dark.chat.sendImg === 'none' && dark.chat.sendColor === 'rgb(10, 13, 19)' && dark.chat.replyImg === 'none' && dark.chat.fileChip === 'rgb(19, 33, 61)';
  check('Light chat surfaces are flat solid fills across bubbles, diagram, quiz, study blocks, sources and actions',
    lightSurfaces, JSON.stringify(light.chat));
  check('Dark chat surfaces are flat solid fills across bubbles, diagram, quiz, study blocks, sources and actions',
    darkSurfaces, JSON.stringify(dark.chat));
  const editFlat = c => c && c.cardBg === (c === light.edit ? 'rgb(255, 255, 255)' : 'rgb(18, 22, 32)') && c.cardShadow === 'none' && c.cardImg === 'none' && c.saveImg === 'none' && c.saveShadow === 'none' && /solid/.test(c.cardBorder) === false && c.cardBorder !== 'rgba(0, 0, 0, 0)';
  check('Inline edit card is a solid bordered card with flat buttons in Light and Dark',
    editFlat(light.edit) && editFlat(dark.edit) && light.edit.inputBg === 'rgba(0, 0, 0, 0)' && dark.edit.inputBg === 'rgba(0, 0, 0, 0)' && light.edit.saveBg === 'rgb(44, 101, 233)' && dark.edit.saveBg === 'rgb(61, 118, 242)',
    JSON.stringify({ light: light.edit, dark: dark.edit }));
  check('Reasoning and Appearance popovers are flat solid menus in Light and Dark',
    light.reasonMenu.bg === 'rgb(255, 255, 255)' && light.reasonMenu.img === 'none' && light.reasonMenu.shadow === 'none' && light.reasonMenu.optBg === 'rgb(23, 28, 38)' && light.reasonMenu.icoBg === 'rgb(44, 101, 233)' &&
    dark.reasonMenu.bg === 'rgb(20, 22, 29)' && dark.reasonMenu.img === 'none' && dark.reasonMenu.shadow === 'none' && dark.reasonMenu.optBg === 'rgb(243, 240, 231)' && dark.reasonMenu.icoBg === 'rgb(44, 101, 233)' &&
    light.themeMenu.bg === 'rgb(255, 255, 255)' && light.themeMenu.img === 'none' && light.themeMenu.shadow === 'none' && dark.themeMenu.bg === 'rgb(20, 22, 29)' && dark.themeMenu.img === 'none' && dark.themeMenu.shadow === 'none',
    JSON.stringify({ lr: light.reasonMenu, dr: dark.reasonMenu, lt: light.themeMenu, dt: dark.themeMenu }));
  check('Dictation log is a flat solid panel with flat stats, chart, rows and CSV button in Light and Dark',
    light.dictation.panel === 'rgb(255, 255, 255)' && light.dictation.panelImg === 'none' && light.dictation.stat === 'rgb(246, 247, 250)' && light.dictation.main === 'rgb(237, 243, 255)' && light.dictation.chart === 'rgb(251, 252, 254)' && light.dictation.item === 'rgb(255, 255, 255)' && light.dictation.fill === 'rgb(44, 101, 233)' &&
    dark.dictation.panel === 'rgb(20, 22, 29)' && dark.dictation.panelImg === 'none' && dark.dictation.stat === 'rgb(25, 28, 37)' && dark.dictation.main === 'rgb(23, 35, 59)' && dark.dictation.chart === 'rgb(17, 20, 27)' && dark.dictation.item === 'rgb(25, 28, 37)' && dark.dictation.fill === 'rgb(157, 189, 255)',
    JSON.stringify({ light: light.dictation, dark: dark.dictation }));
  const writingFlat = w => w && w.cards === 1 && w.panelImg === 'none' && w.panelShadow === 'none' && w.btnImg === 'none' && w.analyzeImg === 'none';
  check('Writing coach panel is a flat solid review surface in Light and Dark (panel, cards, mistakes, rewrites, actions)',
    writingFlat(light.writing) && writingFlat(dark.writing) &&
    light.writing.panel === 'rgb(255, 255, 255)' && light.writing.btn === 'rgb(237, 243, 255)' && light.writing.overall === 'rgb(237, 243, 255)' && light.writing.card === 'rgb(255, 255, 255)' && light.writing.wrong === 'rgb(253, 236, 235)' && light.writing.right === 'rgb(234, 247, 239)' && light.writing.analyze === 'rgb(255, 255, 255)' &&
    dark.writing.panel === 'rgb(20, 22, 29)' && dark.writing.btn === 'rgb(27, 44, 77)' && dark.writing.overall === 'rgb(23, 35, 59)' && dark.writing.card === 'rgb(25, 28, 37)' && dark.writing.wrong === 'rgb(58, 29, 31)' && dark.writing.right === 'rgb(21, 43, 32)' && dark.writing.analyze === 'rgb(23, 34, 58)',
    JSON.stringify({ light: light.writing, dark: dark.writing }));
  check('Upload chips (uploading and ready) and toasts are flat solid surfaces in Light and Dark',
    light.uploading.status === 'uploading' && light.uploading.shadow === 'none' && light.uploading.img === 'none' && light.ready.status === 'ready' && light.ready.bg === 'rgb(255, 255, 255)' && light.ready.shadow === 'none' && light.ready.img === 'none' &&
    dark.uploading.status === 'uploading' && dark.uploading.shadow === 'none' && dark.uploading.img === 'none' && dark.ready.status === 'ready' && dark.ready.bg === 'rgb(21, 24, 33)' && dark.ready.shadow === 'none' && dark.ready.img === 'none' &&
    light.toast.bg === 'rgb(18, 21, 28)' && light.toast.color === 'rgb(255, 255, 255)' && light.toast.shadow === 'none' && dark.toast.bg === 'rgb(32, 36, 47)' && dark.toast.color === 'rgb(255, 255, 255)' && dark.toast.shadow === 'none',
    JSON.stringify({ lu: light.uploading, lr: light.ready, du: dark.uploading, dr: dark.ready, lt: light.toast, dt: dark.toast }));

  // ── 4. Live bubble, working trace, voice mode: flat audit + solid states ──
  await load('dark'); await sleep(200);
  await ev(`(() => {
    hideWelcome();
    ensureLiveBubble();
    live = { lastCommitted: '', lastTentative: '' };
    micMuted = false; renderLiveBubble();
    return true;
  })()`);
  await sleep(180); await flat('live-waiting-dark', allBad);
  const liveWaiting = await ev("(() => { const b=document.querySelector('.live-bubble'); const cs=getComputedStyle(b); const ph=getComputedStyle(b,'::before'); const bar=getComputedStyle(document.querySelector('.live-wave i')); return { bg: cs.backgroundColor, img: cs.backgroundImage, border: cs.borderTopColor, shadow: cs.boxShadow, before: ph.content, beforeImg: ph.backgroundImage, barBg: bar.backgroundColor, barImg: bar.backgroundImage, barShadow: bar.boxShadow }; })()");
  await ev("live = { lastCommitted: 'I am a final year computer science student from Pune.', lastTentative: '' }; renderLiveBubble();"); await sleep(420); await flat('live-streaming-dark', allBad);
  const liveStreaming = await ev("(() => { const c=document.querySelector('.live-caret'); const cs=getComputedStyle(c); const cm=getComputedStyle(document.querySelector('.live-committed')); return { caretBg: cs.backgroundColor, caretImg: cs.backgroundImage, caretShadow: cs.boxShadow, caretHidden: c.hidden, textColor: cm.color }; })()");
  await ev("micMuted = true; live = { lastCommitted: '', lastTentative: '' }; renderLiveBubble();"); await sleep(480); await flat('live-muted-dark', allBad);
  const liveMuted = await ev("(() => { const cs=getComputedStyle(document.querySelector('.live-bubble')); return { bg: cs.backgroundColor, border: cs.borderTopColor, shadow: cs.boxShadow, img: cs.backgroundImage, phColor: getComputedStyle(document.querySelector('.live-ph-text')).color }; })()");
  await ev("micMuted = false; live = { failed: true, lastCommitted: '', lastTentative: '' }; renderLiveBubble();"); await sleep(480); await flat('live-degraded-dark', allBad);
  const liveDegraded = await ev("(() => { const cs=getComputedStyle(document.querySelector('.live-bubble')); return { bg: cs.backgroundColor, border: cs.borderTopColor, shadow: cs.boxShadow }; })()");
  await ev("live = { lastCommitted: '', lastTentative: '' }; renderLiveBubble(); settleLiveBubble();"); await sleep(420); await flat('live-settling-dark', allBad);
  await ev("removeLiveBubble(); live = null; setState('idle');"); await sleep(120);
  check('Dark live bubble states (waiting, streaming, muted, degraded, settling) are flat fills and borders with no ring, gradient, glow or shadow',
    liveWaiting.bg === 'rgb(28, 59, 115)' && liveWaiting.img === 'none' && liveWaiting.border === 'rgb(111, 155, 255)' && liveWaiting.shadow === 'none' && liveWaiting.before === 'none' && liveWaiting.beforeImg === 'none' &&
    liveWaiting.barBg === 'rgb(207, 224, 255)' && liveWaiting.barImg === 'none' && liveWaiting.barShadow === 'none' &&
    liveStreaming.caretBg === 'rgb(220, 233, 255)' && liveStreaming.caretImg === 'none' && liveStreaming.caretShadow === 'none' && liveStreaming.caretHidden === false && liveStreaming.textColor === 'rgb(242, 246, 255)' &&
    liveMuted.bg === 'rgb(21, 26, 36)' && liveMuted.border === 'rgb(70, 81, 105)' && liveMuted.shadow === 'none' && liveMuted.img === 'none' && liveMuted.phColor === 'rgb(152, 164, 186)' &&
    liveDegraded.bg === 'rgb(18, 21, 29)' && liveDegraded.border === 'rgb(63, 72, 91)' && liveDegraded.shadow === 'none',
    JSON.stringify({ liveWaiting, liveStreaming, liveMuted, liveDegraded }));

  // Working trace with a mocked pending progress poll so the panel holds our text.
  await ev(`(() => {
    window.__origFetchTrace = window.fetch;
    window.fetch = function(url, opts) { if (String(url).indexOf('/api/progress') === 0) return new Promise(() => {}); return window.__origFetchTrace.apply(this, arguments); };
    setState('thinking');
    const row = addThinking('qa-flat-turn');
    const panel = row.querySelector('.work-panel'); panel.classList.remove('is-empty');
    const trace = row.querySelector('.work-trace'); const stream = row.querySelector('.work-stream');
    stream.textContent = Array.from({ length: 8 }, (_, i) => 'Step ' + (i + 1) + ': comparing stacks and queues, checking order of removal, spacing and edge cases for the learner.').join(' ');
    row.querySelector('.work-phase').textContent = 'Thinking it through';
    trace.classList.add('is-scrolled');
    return true;
  })()`);
  await sleep(160);
  await ev("(() => { const trace=document.querySelector('.msg.ai.is-working .work-trace'); const max=Math.max(0, trace.scrollHeight-trace.clientHeight); trace.scrollTop=Math.max(0, max-56); trace.dispatchEvent(new Event('scroll')); return true; })()");
  await sleep(220); await flat('working-trace-dark', allBad); await shot('working-trace-dark');
  const traceSnap = await ev(`(() => {
    const row = document.querySelector('.msg.ai.is-working'); const panel = row.querySelector('.work-panel'); const glyph = getComputedStyle(row.querySelector('.work-glyph')); const glyphB = getComputedStyle(row.querySelector('.work-glyph'), '::before'); const glyphA = getComputedStyle(row.querySelector('.work-glyph'), '::after');
    const pcs = getComputedStyle(panel); const prog = getComputedStyle(row.querySelector('.work-progress')); const progA = getComputedStyle(row.querySelector('.work-progress'), '::after'); const latest = row.querySelector('.work-latest'); const lcs = getComputedStyle(latest); const trace = row.querySelector('.work-trace'); const tcs = getComputedStyle(trace);
    return { panelBg: pcs.backgroundColor, panelImg: pcs.backgroundImage, panelShadow: pcs.boxShadow, glyphBg: glyph.backgroundColor, glyphImg: glyph.backgroundImage, glyphShadow: glyph.boxShadow, glyphBefore: glyphB.display, glyphAfter: glyphA.display, progressBg: prog.backgroundColor, sweepBg: progA.backgroundColor, sweepImg: progA.backgroundImage, latestHidden: latest.hidden, latestBg: lcs.backgroundColor, latestShadow: lcs.boxShadow, mask: tcs.maskImage || 'none', wmask: tcs.webkitMaskImage || 'none' };
  })()`);
  check('Working trace is a flat solid card: flat dot, flat progress beam, solid Latest button and no top fade mask',
    traceSnap.panelBg === 'rgb(20, 22, 29)' && traceSnap.panelImg === 'none' && traceSnap.panelShadow === 'none' && traceSnap.glyphBg === 'rgb(111, 155, 255)' && traceSnap.glyphImg === 'none' && traceSnap.glyphShadow === 'none' &&
    traceSnap.glyphBefore === 'none' && traceSnap.glyphAfter === 'none' && traceSnap.progressBg === 'rgb(37, 43, 58)' && traceSnap.sweepBg === 'rgb(111, 155, 255)' && traceSnap.sweepImg === 'none' &&
    traceSnap.latestHidden === false && traceSnap.latestBg === 'rgb(26, 30, 41)' && traceSnap.latestShadow === 'none' && traceSnap.mask === 'none' && traceSnap.wmask === 'none',
    JSON.stringify(traceSnap));

  // Voice mode dark desktop (real fake-mic stream) + Light mobile.
  await load('dark'); await sleep(200);
  await ev("document.getElementById('waveBtn').click()");
  const voiceOpenDark = await waitFor("state === 'listening' && document.body.classList.contains('voice-open')", 8000); await sleep(300);
  await flat('voice-dark', allBad); await shot('voice-dark');
  const voiceDark = await ev("(() => { const cs=s=>getComputedStyle(document.querySelector(s)); return { mic: cs('#voiceMicBtn').backgroundColor, micBorder: cs('#voiceMicBtn').borderTopColor, micShadow: cs('#voiceMicBtn').boxShadow, end: cs('#voiceEndBtn').backgroundColor, endImg: cs('#voiceEndBtn').backgroundImage, endShadow: cs('#voiceEndBtn').boxShadow, composer: cs('.composer').backgroundColor, wrap: cs('.composer-wrap').backgroundColor, liveBg: cs('.live-bubble').backgroundColor, liveBorder: cs('.live-bubble').borderTopColor, orbShadow: cs('#waveOrb').boxShadow, orbFilter: cs('#waveOrb').filter }; })()");
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 5000); await sleep(300);
  await viewport(390, 844, 2, true); await load('light'); await sleep(200);
  await ev("document.getElementById('heroOrbBtn').click()");
  const voiceOpenLight = await waitFor("state === 'listening' && document.body.classList.contains('voice-open')", 8000); await sleep(300);
  await flat('voice-light-mobile', allBad); await shot('voice-light-mobile');
  const voiceLight = await ev("(() => { const cs=s=>getComputedStyle(document.querySelector(s)); return { bg: cs('body').backgroundColor, mic: cs('#voiceMicBtn').backgroundColor, micColor: cs('#voiceMicBtn').color, end: cs('#voiceEndBtn').backgroundColor, composer: cs('.composer').backgroundColor, liveBg: cs('.live-bubble').backgroundColor, liveBorder: cs('.live-bubble').borderTopColor, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 5000); await sleep(250);
  check('Dark voice workspace: solid flat mic, blue stop, composer and live bubble with no shadows, while the floating Midnight-rose orb keeps its rose drop-shadow glow',
    voiceOpenDark && voiceDark.mic === 'rgb(27, 28, 34)' && voiceDark.micShadow === 'none' && voiceDark.end === 'rgb(61, 118, 242)' && voiceDark.endImg === 'none' && voiceDark.endShadow === 'none' && voiceDark.composer === 'rgb(20, 22, 29)' && voiceDark.wrap === 'rgb(5, 5, 8)' && voiceDark.liveBg === 'rgb(28, 59, 115)' && voiceDark.liveBorder === 'rgb(111, 155, 255)' && voiceDark.orbShadow === 'none' && /drop-shadow/.test(voiceDark.orbFilter) && /214, 92, 160/.test(voiceDark.orbFilter),
    JSON.stringify({ voiceOpenDark, voiceDark }));
  check('Light 390 px voice workspace: paper surfaces, solid white mic, solid blue stop and flat live bubble with no overflow',
    voiceOpenLight && voiceLight.bg === 'rgb(252, 252, 250)' && voiceLight.mic === 'rgb(255, 255, 255)' && voiceLight.micColor === 'rgb(42, 45, 53)' && voiceLight.end === 'rgb(44, 101, 233)' && voiceLight.composer === 'rgb(255, 255, 255)' && voiceLight.liveBg === 'rgb(234, 242, 255)' && voiceLight.liveBorder === 'rgb(44, 101, 233)' && voiceLight.sw <= voiceLight.vw,
    JSON.stringify({ voiceOpenLight, voiceLight }));

  // ── 5. Mobile 390 Light + fold 280 Dark: flat audit, drawer, theme menu fit ──
  await viewport(390, 844, 2, true); await load('light'); await sleep(350);
  await flat('home-mobile-light', allBad); await shot('home-mobile-light');
  await ev("document.getElementById('historyToggle').click()"); await sleep(320); await flat('drawer-mobile-light', allBad); await shot('drawer-mobile-light');
  const drawer = await ev("(() => { const cs=s=>getComputedStyle(document.querySelector(s)); return { open: document.body.classList.contains('sidebar-drawer-open'), sideBg: cs('.history-sidebar').backgroundColor, sideImg: cs('.history-sidebar').backgroundImage, sideShadow: cs('.history-sidebar').boxShadow, backdropImg: cs('.history-backdrop').backgroundImage, backdropFilter: cs('.history-backdrop').backdropFilter, backdropBg: cs('.history-backdrop').backgroundColor, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  await ev("document.getElementById('historyBackdrop').click()"); await sleep(250);
  await viewport(280, 653, 2, true); await load('dark'); await sleep(350); await flat('home-fold-dark', allBad); await shot('home-fold-dark');
  await ev("document.getElementById('themeBtn').click()"); await sleep(150); await flat('theme-menu-fold-dark', allBad);
  const fold = await ev("(() => { const m=document.getElementById('themeMenu').getBoundingClientRect(); return { left: Math.round(m.left), right: Math.round(m.right), top: Math.round(m.top), bottom: Math.round(m.bottom), sw: document.documentElement.scrollWidth, vw: innerWidth, hidden: document.getElementById('themeMenu').hidden }; })()");
  await ev("document.getElementById('themeBtn').click()");
  check('390 px Light drawer and 280 px Dark fold are flat with solid sidebar/backdrop and an in-viewport flat menu',
    drawer.open && drawer.sideBg === 'rgb(246, 246, 243)' && drawer.sideImg === 'none' && drawer.sideShadow === 'none' && drawer.backdropImg === 'none' && drawer.backdropFilter === 'none' && /^rgba\(8, 10, 16/.test(drawer.backdropBg) && drawer.sw <= drawer.vw &&
    fold.hidden === false && fold.left >= 6 && fold.right <= fold.vw - 6 && fold.top >= 40 && fold.bottom <= 653 && fold.sw <= fold.vw,
    JSON.stringify({ drawer, fold }));

  // ── 6. Exported study note CSS is flat too ──
  const exported = await ev(`(() => {
    const html = buildReplyExportHtml({ question: 'Why is the sky blue?', text: 'Shorter blue wavelengths scatter more.', diagram: { svg: ${JSON.stringify(SVG)}, label: 'Stack and queue' }, blocks: ${JSON.stringify([TL, FC])}, quiz: ${JSON.stringify(QUIZ)}, chosen: 0, sources: ${JSON.stringify(SOURCES)}, when: new Date() });
    const css = (html.match(/<style>([\\s\\S]*?)<\\/style>/) || ['', ''])[1];
    const noteRule = (css.match(/\\.note\\{[^}]*\\}/) || [''])[0];
    return { hasGradient: /gradient/i.test(css), hasShadow: /box-shadow/i.test(css), hasFilter: /(?:^|[;{])\\s*(?:-webkit-)?filter\\s*:/i.test(css) || /drop-shadow/i.test(css), hasBackdrop: /backdrop-filter/i.test(css), noteRule: noteRule.slice(0, 140), hasTimelineRule: /\\.tl::before\\{[^}]*background:#2c65e9/.test(css), hasInlineSvg: html.indexOf('<svg') !== -1 };
  })()`);
  check('Exported study note uses flat CSS: solid note border, solid timeline, no gradient, shadow, filter or backdrop blur',
    exported.hasGradient === false && exported.hasShadow === false && exported.hasFilter === false && exported.hasBackdrop === false && /border:1px solid #d9dde4/.test(exported.noteRule) && exported.hasTimelineRule === true && exported.hasInlineSvg === true,
    JSON.stringify(exported));

  // ── 7. Cumulative flat audit + console cleanliness ──
  check('Every audited visible element and pseudo-element across home, chat, menus, live, trace, voice, drawer and mobile states is flat outside the exempt Tide Lens / Moon-tide orb material',
    allBad.length === 0, JSON.stringify(allBad.slice(0, 6)));
  check('no uncaught page exceptions or console errors across flat UI QA', errors.length === 0, errors.slice(0, 4).join(' | '));

  console.log('\nFLAT SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('FLAT QA FATAL', e); process.exit(2); });
