#!/usr/bin/env node
/* Study blocks QA: UI-native flowcharts, mind maps, timelines, comparison tables,
 * key terms, steps and interactive flashcards.
 * Part A uses a deterministic mocked /api/chat (no LLM call) with a flowchart, timeline and
 * flashcard deck: reveal gating, SVG flowchart geometry and arrows, timeline, flashcard
 * flip / Again / Got it / complete / review flow, Copy text, Download HTML.
 * Part B injects the remaining block types (mind map, compare table, key terms, steps) with
 * diagram + quiz ordering, XSS escaping, malformed blocks and long-text fit.
 * Part C checks dark/light/mobile layouts. Part D seeds one qa-study-hist-* Postgres chat
 * (removed afterwards, only that prefix) and checks history hydration + deep-link reload.
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_study_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, sys, os
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db
spec = json.loads(sys.argv[1])
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-study-hist-%'")
if not spec.get('cleanup'):
    for s in spec['sessions']:
        for t in s['turns']:
            history_db.save_turn(s['id'], t['user'], t['reply'], quiz=t.get('quiz'), diagram=t.get('diagram'),
                diagram_engine=t.get('diagram_engine'), sources=t.get('sources'), blocks=t.get('blocks'),
                reasoning_effort='max', llm_runner='pi', usage={'totalTokens': 12})
`;
const dbFixture = spec => execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });

const FLOW = {
  type: 'flowchart', title: 'How a bill becomes law',
  nodes: [
    { id: 'draft', label: 'Bill is drafted', kind: 'start' },
    { id: 'review', label: 'Committees review and amend the bill', detail: 'Both houses can suggest changes.' },
    { id: 'vote', label: 'Both houses vote', detail: 'Needs a simple majority in each house.', kind: 'decision' },
    { id: 'assent', label: 'President gives assent', kind: 'end' },
  ],
  edges: [{ from: 'draft', to: 'review' }, { from: 'review', to: 'vote' }, { from: 'vote', to: 'assent', label: 'Yes' }, { from: 'vote', to: 'review', label: 'No, send back' }],
};
const TL = {
  type: 'timeline', title: 'Three key dates',
  events: [
    { when: '15 Aug 1947', title: 'Independence', detail: 'India becomes independent.' },
    { when: '26 Nov 1949', title: 'Constitution adopted', detail: 'The Constituent Assembly adopts the Constitution.' },
    { when: '26 Jan 1950', title: 'Constitution comes into force', detail: 'India becomes a republic.' },
  ],
};
const FC = {
  type: 'flashcards', title: 'Key dates',
  cards: [
    { front: 'When did India become independent?', back: '15 August 1947' },
    { front: 'When was the Constitution adopted?', back: '26 November 1949' },
    { front: 'When did the Constitution come into force?', back: '26 January 1950' },
  ],
};
const MM = {
  type: 'mindmap', title: 'Photosynthesis', center: 'Photosynthesis',
  branches: [
    { label: 'Inputs', items: ['Sunlight', 'Water', 'Carbon dioxide'] },
    { label: 'Outputs', items: ['Glucose', 'Oxygen'] },
    { label: 'Site', items: ['Chloroplasts'] },
    { label: 'Equation', items: ['6CO2 + 6H2O -> C6H12O6 + 6O2'] },
  ],
};
const CMP = {
  type: 'compare', title: 'Mitosis vs meiosis', columns: ['Mitosis', 'Meiosis'],
  rows: [
    { label: 'Purpose', cells: ['Growth and repair', 'Make gametes'] },
    { label: 'Divisions', cells: ['One', 'Two'] },
    { label: 'Daughter cells', cells: ['Two identical diploid cells', 'Four genetically varied haploid cells'] },
  ],
};
const TERMS = {
  type: 'terms', title: 'Cell division vocabulary',
  items: [
    { term: 'Mitosis', meaning: 'Cell division that makes two genetically identical diploid cells.', example: 'Skin cells replacing themselves.' },
    { term: 'Meiosis', meaning: 'Cell division that makes four genetically varied haploid gametes.' },
    { term: 'Chromatid', meaning: 'One of the two identical copies of a replicated chromosome.' },
  ],
};
const STEPS = {
  type: 'steps', title: 'Reverse a list in Python',
  steps: [
    { title: 'Use slicing', detail: 'mylist[::-1] returns a reversed copy.', tip: 'The original list stays unchanged.' },
    { title: 'Or call reversed()', detail: 'list(reversed(mylist)) returns a reversed copy as a list.' },
    { title: 'In place with .reverse()', detail: 'mylist.reverse() changes the list in place and returns None.', tip: 'Only use it when you do not need the original order.' },
  ],
};
const QUIZ = {
  question: 'Which division makes gametes?', options: ['Mitosis', 'Meiosis', 'Binary fission', 'Budding'], answer: 1,
  explanation: 'Meiosis makes four haploid gametes; mitosis makes two identical diploid cells.',
};
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Mitosis and meiosis"><title>Mitosis and meiosis</title><desc>One division versus two divisions</desc><rect x="10" y="10" width="460" height="280" rx="18" fill="#eef5ff"/><rect x="40" y="80" width="180" height="140" rx="14" fill="#ffffff" stroke="#2c65e9" stroke-width="2"/><text x="130" y="155" text-anchor="middle" font-size="22" fill="#12224a">Mitosis</text><rect x="260" y="80" width="180" height="140" rx="14" fill="#ffffff" stroke="#e09b3d" stroke-width="2"/><text x="350" y="155" text-anchor="middle" font-size="22" fill="#12224a">Meiosis</text></svg>';
const SOURCES = [
  { n: 1, title: 'Constitution of India', url: 'https://en.wikipedia.org/wiki/Constitution_of_India', site: 'en.wikipedia.org', fetched: true, chars: 5200 },
  { n: 2, title: 'Cell division', url: 'https://www.britannica.com/science/cell-division', site: 'britannica.com', fetched: true, chars: 4100 },
];
const QUESTION = 'Teach me India key dates and how a bill becomes law, with a few flashcards.';
const REPLY = 'India became independent on 15 August 1947. The Constitution was adopted on 26 November 1949 and came into force on 26 January 1950. Have a look at the study aids below to lock in the dates and the steps.';
const MOCK_CHAT = { ok: true, reply: REPLY, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, audio_b64: null, reasoning_effort: 'max', assistant_message_id: 801, user_message_id: 800, session_title: QUESTION, sources: SOURCES, blocks: [FLOW, TL, FC], tools_used: [] };

const RUN = 'qa-study-hist-' + Date.now().toString(36);
const HIST_ID = RUN + '-dates';
const HIST_Q = 'Explain photosynthesis with a mind map and key terms.';
const HIST_REPLY = 'Photosynthesis turns light energy into chemical energy. Plants take in carbon dioxide and water, and release oxygen and glucose.';
const HIST_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Photosynthesis idea"><title>Photosynthesis</title><desc>Inputs to outputs</desc><rect x="10" y="10" width="460" height="280" rx="18" fill="#eef5ff"/><text x="240" y="160" text-anchor="middle" font-size="24" fill="#12224a">Light to sugar</text></svg>';
const HIST_QUIZ = { question: 'Which gas do plants release during photosynthesis?', options: ['Carbon dioxide', 'Oxygen', 'Nitrogen', 'Methane'], answer: 1, explanation: 'Plants release oxygen as a by-product of splitting water.' };
const HIST_SOURCES = [{ n: 1, title: 'Photosynthesis', url: 'https://en.wikipedia.org/wiki/Photosynthesis', site: 'en.wikipedia.org', fetched: true, chars: 6000 }];
const HIST_BLOCKS = [MM, TERMS, FC];
dbFixture({ sessions: [{ id: HIST_ID, turns: [{ user: HIST_Q, reply: HIST_REPLY, quiz: HIST_QUIZ, diagram: HIST_SVG, diagram_engine: 'pi', sources: HIST_SOURCES, blocks: HIST_BLOCKS }] }] });

(async () => {
  let cleaned = false;
  const cleanup = () => { if (cleaned) return; cleaned = true; try { dbFixture({ cleanup: true }); } catch (e) { console.log('cleanup warning: ' + e.message); } };
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async (hash = '') => { await send('Page.navigate', { url: APP + '/' + hash }); await waitReady(); };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const setTheme = async theme => { await ev("localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")"); await load(); };
    const viewport = async (width, height, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile });

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 2);
    await load();

    const installMock = async () => ev("(() => { window.__origFetch = window.fetch; window.fetch = function(url, opts){ const u = String(url); if (u.indexOf('/api/progress') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-study', phase: 'writing', thinking: 'Planning the study aids.', thinking_chars: 24, answer_chars: 120, events: 3, elapsed: 0.4, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); if (u === '/api/chat') return Promise.resolve(new Response(JSON.stringify(" + JSON.stringify(MOCK_CHAT) + "), { status: 200, headers: { 'Content-Type': 'application/json' } })); return window.__origFetch.apply(this, arguments); }; window.__copied = null; window.__downloads = []; try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function(t) { window.__copied = t; return Promise.resolve(); } } }); } catch (e) {} if (!window.__origAnchorClick) { window.__origAnchorClick = HTMLAnchorElement.prototype.click; } HTMLAnchorElement.prototype.click = function() { if (this.download) { window.__downloads.push({ name: this.download, href: this.href }); return; } return window.__origAnchorClick.apply(this, arguments); }; })()");

    // Generic study block snapshot for the last assistant row.
    const studySnap = async () => ev(`(() => {
      const rows = [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')]; const row = rows[rows.length - 1];
      if (!row) return null;
      const wrap = row.querySelector('.study-blocks'); const cards = wrap ? [...wrap.querySelectorAll(':scope > .lb-card')] : [];
      const info = el => { const r = el.getBoundingClientRect(); return { left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top), bottom: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
      const svgInfo = stage => {
        const svg = stage ? stage.querySelector('svg') : null; if (!svg) return null;
        const vb = (svg.getAttribute('viewBox') || '').split(/\\s+/).map(Number); const W = vb[2], H = vb[3];
        const boxes = [...svg.querySelectorAll('text')].map(t => { const b = t.getBBox(); return { text: t.textContent, x: b.x, y: b.y, w: b.width, h: b.height }; });
        const bad = boxes.filter(b => !isFinite(b.x) || !isFinite(b.y) || b.x < -1 || b.y < -1 || b.x + b.w > W + 1 || b.y + b.h > H + 1);
        return { viewBox: svg.getAttribute('viewBox'), W, H, role: svg.getAttribute('role'), aria: svg.getAttribute('aria-label'), texts: boxes.map(b => b.text),
          badBoxes: bad.length, nan: /NaN|undefined|\\[object/.test(svg.innerHTML), textCount: boxes.length, textMinX: boxes.length ? Math.round(Math.min(...boxes.map(b => b.x))) : null, textMaxRight: boxes.length ? Math.round(Math.max(...boxes.map(b => b.x + b.w))) : null,
          rects: svg.querySelectorAll('rect').length, polygons: svg.querySelectorAll('polygon').length, circles: svg.querySelectorAll('circle').length,
          arrows: svg.querySelectorAll('path[marker-end]').length, curves: svg.querySelectorAll('path:not([marker-end])').length, markers: svg.querySelectorAll('marker').length };
      };
      const flow = row.querySelector('.lb-flowchart-card'), mind = row.querySelector('.lb-mindmap-card'), fc = row.querySelector('.lb-fc-card-wrap');
      const tlItems = [...row.querySelectorAll('.lb-timeline-card .lb-tl-item')].map(li => ({ when: (li.querySelector('.lb-when') || {}).textContent || '', title: (li.querySelector('.lb-tl-title') || {}).textContent || '', detail: (li.querySelector('.lb-detail') || {}).textContent || '' }));
      const table = row.querySelector('.lb-table');
      const fcSnap = fc ? (() => { const flip = fc.querySelector('.lb-fc-card'); const show = fc.querySelector('.lb-fc-show'), again = fc.querySelector('.lb-fc-again'), got = fc.querySelector('.lb-fc-got'), done = fc.querySelector('.lb-fc-done'), review = fc.querySelector('.lb-fc-review');
        return { count: (fc.querySelector('.lb-fc-count') || {}).textContent || '', side: (fc.querySelector('.lb-fc-side') || {}).textContent || '', text: (fc.querySelector('.lb-fc-text') || {}).textContent || '', hint: (fc.querySelector('.lb-fc-hint') || {}).textContent || '',
          isBack: flip.classList.contains('is-back'), expanded: flip.getAttribute('aria-expanded'), flipHidden: flip.hidden, flipTag: flip.tagName, showHidden: show.hidden, againHidden: again.hidden, gotHidden: got.hidden, doneHidden: done.hidden, doneText: (fc.querySelector('.lb-fc-done-text') || {}).textContent || '', reviewHidden: review.hidden,
          tags: [flip.tagName, show.tagName, again.tagName, got.tagName, review.tagName].join(',') }; })() : null;
      return {
        gate: wrap ? wrap.classList.contains('reveal-gate') : null, visible: wrap ? getComputedStyle(wrap).visibility : null, cards: cards.length,
        types: cards.map(c => c.className.replace('lb-card ', '').trim()), kickers: cards.map(c => (c.querySelector('.lb-kicker') || {}).textContent || ''), titles: cards.map(c => (c.querySelector('.lb-title') || {}).textContent || ''),
        flow: svgInfo(flow ? flow.querySelector('.lb-svg-wrap') : null), mind: svgInfo(mind ? mind.querySelector('.lb-svg-wrap') : null),
        flowWrapOverflow: flow ? getComputedStyle(flow.querySelector('.lb-svg-wrap')).overflowX : null,
        tlItems,
        table: table ? { head: [...table.querySelectorAll('thead th')].map(th => th.textContent), headScopes: [...table.querySelectorAll('thead th')].map(th => th.getAttribute('scope')), rows: [...table.querySelectorAll('tbody tr')].map(tr => ({ label: (tr.querySelector('th') || {}).textContent || '', scope: (tr.querySelector('th') || {}).getAttribute('scope'), cells: [...tr.querySelectorAll('td')].map(td => td.textContent) })), wrapOverflow: getComputedStyle(table.closest('.lb-table-wrap')).overflowX } : null,
        terms: [...row.querySelectorAll('.lb-term-row')].map(r => ({ term: (r.querySelector('dt') || {}).textContent || '', meaning: (r.querySelector('dd') || {}).childNodes[0].textContent || '', example: (r.querySelector('.lb-example') || {}).textContent || '' })),
        steps: [...row.querySelectorAll('.lb-step')].map(li => ({ num: (li.querySelector('.lb-step-num') || {}).textContent || '', title: (li.querySelector('.lb-step-title') || {}).textContent || '', detail: (li.querySelector('.lb-step-detail, .lb-step-body .lb-detail') || {}).textContent || '', tip: (li.querySelector('.lb-tip') || {}).textContent || '' })),
        fc: fcSnap,
        order: [...row.querySelector('.ai-body').children].map(c => c.className.split(' ')[0]),
        thread: info(document.getElementById('thread')), row: info(row), cardInfos: cards.map(info), sw: document.documentElement.scrollWidth, vw: innerWidth,
        quizCount: row.querySelectorAll('.quiz').length, diagramCount: row.querySelectorAll('.diagram-card svg').length,
        cardBg: cards.length ? getComputedStyle(cards[0]).backgroundColor : null, cardBorder: cards.length ? getComputedStyle(cards[0]).borderTopColor : null
      };
    })()`);
    const readDownload = async index => ev("(async () => { const d = window.__downloads[" + index + "]; if (!d) return null; const blob = await (await fetch(d.href)).blob(); const html = await blob.text(); return { name: d.name, type: blob.type, size: blob.size, html: html }; })()");
    const scrollReplyIntoView = async () => ev("(() => { const rows = [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')]; const row = rows[rows.length - 1]; if (row) window.scrollTo(0, row.getBoundingClientRect().top + window.scrollY - 74); return true; })()");

    // ── Part A: live mocked turn with flowchart, timeline and flashcards ─────
    await setTheme('dark');
    await installMock();
    await ev("(() => { const i=document.getElementById('input'); i.value=" + JSON.stringify(QUESTION) + "; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); })()");
    const settled = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .study-blocks') && !document.querySelector('.msg.ai.is-working')", 6000);
    const gated = await studySnap();
    check('live reply: study blocks mount immediately and are visible while the answer is still being read (visual-first)',
      settled && gated && gated.gate === false && gated.visible === 'visible' && gated.cards === 3,
      JSON.stringify({ settled, gate: gated && gated.gate, visible: gated && gated.visible, cards: gated && gated.cards }));
    await ev("(() => { if (activeReveal && activeReveal.complete) activeReveal.complete(); return true; })()");
    await sleep(320);
    const a = await studySnap();
    await scrollReplyIntoView(); await sleep(200); await shot('study-blocks-dark');
    check('study blocks render in order after reveal: flowchart, timeline, flashcards, each with kicker and title',
      a && a.gate === false && a.visible === 'visible' && a.cards === 3 && a.types.join(',') === 'lb-flowchart-card,lb-timeline-card,lb-fc-card-wrap' && a.kickers.join('|') === 'Flowchart|Timeline|Flashcards' && a.titles.join('|') === 'How a bill becomes law|Three key dates|Key dates',
      JSON.stringify({ gate: a && a.gate, types: a && a.types, kickers: a && a.kickers, titles: a && a.titles }));

    const flow = a.flow;
    const flowText = flow ? flow.texts.join(' ') : '';
    check('flowchart: responsive SVG with sensible layers, decision hexagon, arrowheads, branch labels and no overflowing or NaN text',
      !!flow && flow.role === 'img' && flow.aria === 'Flowchart: How a bill becomes law' && /^0 0 640 \d+$/.test(flow.viewBox) && flow.W === 640 && flow.H >= 260 && flow.nan === false && flow.badBoxes === 0 && flow.textCount >= 9 &&
      flow.polygons === 1 && flow.arrows === 4 && flow.markers === 1 && flow.rects >= 5 && ['Bill is drafted', 'Committees review and amend', 'Both houses vote', 'President gives assent', 'Yes', 'No, send back'].every(t => flowText.indexOf(t) !== -1),
      JSON.stringify(flow));

    const tl = a.tlItems;
    check('timeline: three chronological events with short date labels, titles and details',
      a.cards >= 2 && tl.length === 3 && tl[0].when === '15 Aug 1947' && tl[0].title === 'Independence' && tl[0].detail === 'India becomes independent.' && tl[1].when === '26 Nov 1949' && tl[1].title === 'Constitution adopted' && /Constituent Assembly/.test(tl[1].detail) && tl[2].when === '26 Jan 1950' && tl[2].title === 'Constitution comes into force' && /republic/.test(tl[2].detail),
      JSON.stringify(tl));

    const fc0 = a.fc;
    check('flashcards start face down with progress, a question card and real buttons',
      !!fc0 && fc0.count === '0 of 3 known' && fc0.side === 'Question' && fc0.text === 'When did India become independent?' && fc0.hint === 'Tap to see the answer' && fc0.isBack === false && fc0.expanded === 'false' && fc0.showHidden === false && fc0.againHidden === true && fc0.gotHidden === true && fc0.doneHidden === true && fc0.tags === 'BUTTON,BUTTON,BUTTON,BUTTON,BUTTON',
      JSON.stringify(fc0));
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.lb-fc-card').click()");
    await sleep(140);
    const fc1 = (await studySnap()).fc;
    check('tapping the flashcard flips to the answer and swaps Show answer for Again and Got it',
      fc1.isBack === true && fc1.expanded === 'true' && fc1.side === 'Answer' && fc1.text === '15 August 1947' && fc1.hint === 'Tap to see the question' && fc1.showHidden === true && fc1.againHidden === false && fc1.gotHidden === false && fc1.count === '0 of 3 known',
      JSON.stringify(fc1));
    // Again sends the card to the back of the queue (next card Q2), then Got it on Q2 and Q3, then Q1 completes the deck.
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.lb-fc-again').click()"); await sleep(120);
    const fc2 = (await studySnap()).fc;
    check('Again moves the card to the end of the deck and shows the next question face down',
      fc2.isBack === false && fc2.text === 'When was the Constitution adopted?' && fc2.count === '0 of 3 known' && fc2.showHidden === false && fc2.againHidden === true,
      JSON.stringify({ text: fc2.text, count: fc2.count, isBack: fc2.isBack }));
    const clickFc = async sel => { await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('" + sel + "').click()"); await sleep(120); };
    await clickFc('.lb-fc-show'); await clickFc('.lb-fc-got');
    const fc3 = (await studySnap()).fc;
    await clickFc('.lb-fc-show'); await clickFc('.lb-fc-got');
    const fc4 = (await studySnap()).fc;
    check('Got it advances the deck and updates the known count; cards rated Again come back at the end',
      fc3.count === '1 of 3 known' && fc3.text === 'When did the Constitution come into force?' && fc3.isBack === false && fc4.count === '2 of 3 known' && fc4.text === 'When did India become independent?' && fc4.isBack === false,
      JSON.stringify({ afterQ2: { count: fc3.count, text: fc3.text }, afterQ3: { count: fc4.count, text: fc4.text } }));
    await clickFc('.lb-fc-show'); await clickFc('.lb-fc-got');
    const doneSnap = await studySnap(); const fcd = doneSnap.fc;
    check('completing the deck shows a calm completion state with a Review all again action',
      fcd.count === '3 of 3 known' && fcd.doneHidden === false && fcd.flipHidden === true && fcd.showHidden === true && /Deck complete\. You knew all 3 cards\./.test(fcd.doneText) && fcd.reviewHidden === false,
      JSON.stringify(fcd));
    await clickFc('.lb-fc-review');
    const fcR = (await studySnap()).fc;
    check('Review all again resets the deck to the first question with zero known',
      fcR.count === '0 of 3 known' && fcR.text === 'When did India become independent?' && fcR.isBack === false && fcR.doneHidden === true && fcR.showHidden === false,
      JSON.stringify(fcR));

    // Copy includes study blocks as readable plain text.
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-copy').click()");
    const copiedOk = await waitFor("typeof window.__copied === 'string' && window.__copied.length > 200", 2500);
    const copied = await ev('window.__copied');
    check('Copy includes flowchart, timeline and flashcards as readable plain text',
      copiedOk && copied.indexOf(REPLY) === 0 && copied.indexOf('Flowchart - How a bill becomes law') !== -1 && copied.indexOf('  Bill is drafted -> Committees review and amend the bill') !== -1 && copied.indexOf('  Both houses vote -> President gives assent [Yes]') !== -1 && copied.indexOf('  Both houses vote -> Committees review and amend the bill [No, send back]') !== -1 &&
      copied.indexOf('Timeline - Three key dates\n  15 Aug 1947: Independence - India becomes independent.\n  26 Nov 1949: Constitution adopted - The Constituent Assembly adopts the Constitution.') !== -1 &&
      copied.indexOf('Flashcards - Key dates\n  When did India become independent? -> 15 August 1947\n  When was the Constitution adopted? -> 26 November 1949\n  When did the Constitution come into force? -> 26 January 1950') !== -1 &&
      copied.indexOf('Sources:\n1. en.wikipedia.org - Constitution of India') !== -1,
      JSON.stringify({ ok: copiedOk, head: (copied || '').slice(0, 100), hasFlow: copied ? copied.indexOf('Flowchart - How a bill becomes law') : -1, hasTl: copied ? copied.indexOf('Timeline - Three key dates') : -1, hasFc: copied ? copied.indexOf('Flashcards - Key dates') : -1 }));

    // Download includes static study blocks and the flowchart SVG.
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-download').click()");
    const dlOk = await waitFor("window.__downloads.length === 1", 2500);
    const dl = await readDownload(0);
    const dh = dl ? dl.html : '';
    check('Download exports the study blocks into the HTML note: flowchart SVG, timeline, flashcards, no scripts',
      dlOk && !!dl && /^zivo-teach-me-india-key-dates-how-bill-\d{4}-\d{2}-\d{2}-\d{4}\.html$/.test(dl.name) && dh.indexOf('class="blk flow-block"') !== -1 && dh.indexOf('aria-label="Flowchart: How a bill becomes law"') !== -1 && dh.indexOf('>Bill is drafted<') !== -1 &&
      dh.indexOf('<ol class="tl">') !== -1 && dh.indexOf('<div class="when">15 Aug 1947</div>') !== -1 && dh.indexOf('Constitution adopted') !== -1 &&
      dh.indexOf('class="flashcards"') !== -1 && dh.indexOf('<div class="fc-q">When did India become independent?</div><div class="fc-a">15 August 1947</div>') !== -1 &&
      (dh.match(/<section class="blk/g) || []).length === 3 && dh.indexOf('<script') === -1 && dh.indexOf('class="quiz"') === -1,
      JSON.stringify({ name: dl && dl.name, size: dl && dl.size, blocks: (dh.match(/<section class="blk/g) || []).length, hasSvg: dh.indexOf('<svg') !== -1 }));

    // ── Part B: mind map, compare table, terms, steps + ordering with diagram/quiz ──
    await setTheme('dark');
    const scrollTopOfLast = async () => ev("(() => { const rows=[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')]; const row=rows[rows.length-1]; window.scrollTo(0, row.getBoundingClientRect().top + window.scrollY - 74); return true; })()");
    await ev("(() => { hideWelcome(); addUser('Compare mitosis and meiosis, and show me how to reverse a list in Python.'); const x = addAssistant(" + JSON.stringify('Mitosis makes two identical diploid cells for growth and repair. Meiosis makes four genetically varied haploid gametes. Here is a mind map, a comparison table and the key terms.') + ", null, 'max', null, null, null, { messageId: 811, blocks: " + JSON.stringify([MM, CMP, TERMS]) + ", sources: [] }); x.complete(); setState('idle'); return true; })()");
    await sleep(260);
    const b1 = await studySnap();
    await scrollTopOfLast(); await sleep(200); await shot('study-blocks-2-dark');
    const mindText = b1 && b1.mind ? b1.mind.texts.join(' ') : '';
    check('mind map renders an SVG with center, four branches, items and connectors inside the viewBox',
      b1 && b1.cards === 3 && b1.types.join(',') === 'lb-mindmap-card,lb-compare-card,lb-terms-card' && b1.kickers.join('|') === 'Mind map|Compare|Key terms' && b1.titles.join('|') === 'Photosynthesis|Mitosis vs meiosis|Cell division vocabulary' &&
      !!b1.mind && b1.mind.role === 'img' && b1.mind.aria === 'Mind map: Photosynthesis' && b1.mind.W === 760 && b1.mind.H >= 230 && b1.mind.nan === false && b1.mind.badBoxes === 0 && b1.mind.curves === 4 && b1.mind.circles >= 10 &&
      ['Photosynthesis', 'Inputs', 'Outputs', 'Site', 'Equation', 'Sunlight', 'Carbon dioxide', 'Glucose', 'Oxygen', 'Chloroplasts', '6CO2 + 6H2O -> C6H12O6 + 6O2'].every(t => mindText.indexOf(t) !== -1),
      JSON.stringify({ cards: b1 && b1.cards, types: b1 && b1.types, mind: b1 && b1.mind }));

    const table = b1.table;
    check('compare table uses a real table with header scopes, row headers, three criteria and scrollable wrapper',
      !!table && table.head.join('|') === '|Mitosis|Meiosis' && table.headScopes.join(',') === 'col,col,col' && table.rows.length === 3 && table.rows[0].scope === 'row' && table.rows[0].label === 'Purpose' && table.rows[0].cells.join('|') === 'Growth and repair|Make gametes' && table.rows[2].label === 'Daughter cells' && table.rows[2].cells[1] === 'Four genetically varied haploid cells' && table.wrapOverflow === 'auto',
      JSON.stringify(table));

    check('key terms list renders bold terms, meanings and an optional example line',
      b1.terms.length === 3 && b1.terms[0].term === 'Mitosis' && /two genetically identical diploid cells/.test(b1.terms[0].meaning) && b1.terms[0].example === 'Example: Skin cells replacing themselves.' && b1.terms[1].term === 'Meiosis' && b1.terms[1].example === '' && b1.terms[2].term === 'Chromatid',
      JSON.stringify(b1.terms));

    await ev("(() => { addUser('How do I reverse a list in Python?'); const x = addAssistant('Use slicing, reversed(), or reverse in place. Read the steps and answer the quick check.', null, 'max', " + JSON.stringify(QUIZ) + ", " + JSON.stringify(SVG) + ", null, { messageId: 812, blocks: " + JSON.stringify([STEPS]) + ", sources: [] }); x.complete(); setState('idle'); return true; })()");
    await sleep(260);
    const b2 = await studySnap();
    await scrollTopOfLast(); await sleep(200);
    check('steps block renders numbered circles, details and tips, and sits between the diagram and the quiz',
      b2 && b2.cards === 1 && b2.types[0] === 'lb-steps-card' && b2.kickers[0] === 'Steps' && b2.titles[0] === 'Reverse a list in Python' && b2.steps.length === 3 &&
      b2.steps.map(s => s.num).join('') === '123' && b2.steps[0].title === 'Use slicing' && b2.steps[0].tip === 'Tip: The original list stays unchanged.' && b2.steps[1].detail === 'list(reversed(mylist)) returns a reversed copy as a list.' && b2.steps[2].tip.indexOf('Only use it when') !== -1 &&
      b2.order.join(',').indexOf('ai-text,diagram-card,study-blocks,quiz,reply-actions') !== -1 && b2.quizCount === 1 && b2.diagramCount === 1 && b2.gate === false,
      JSON.stringify({ cards: b2 && b2.cards, steps: b2 && b2.steps, order: b2 && b2.order }));

    // Malformed blocks are skipped client-side too; markup in block strings stays text (XSS-safe).
    const xss = await ev("(() => { window.__lbXss = 0; const evil = '<img src=x onerror=\"window.__lbXss=1\">'; const wrap = buildStudyBlocks([{type:'flowchart', title: evil, nodes:[{id:'a', label: evil, kind:'start'},{id:'b', label:'Next '+evil}], edges:[{from:'a', to:'b', label: evil}]}, {type:'timeline', title:'', events:[{when:'only one', title:'x'}]}, {type:'flashcards', cards:[{front:'one', back:'x'}]}, {type:'terms', title: evil, items:[{term: evil, meaning:'Meaning ' + evil, example: evil}]}]); document.getElementById('thread').appendChild(wrap); const out = { cards: wrap.querySelectorAll(':scope > .lb-card').length, types: [...wrap.querySelectorAll(':scope > .lb-card')].map(c => c.className.replace('lb-card ', '').trim()), img: wrap.querySelectorAll('img').length, xss: window.__lbXss, textHasLiteral: wrap.textContent.indexOf(evil) !== -1, svgHasEscaped: wrap.querySelector('.lb-svg-wrap svg').innerHTML.indexOf('&lt;img') !== -1, svgNoRaw: wrap.querySelector('.lb-svg-wrap svg').querySelectorAll('img').length === 0, svgHtmlHasRawImg: wrap.querySelector('.lb-svg-wrap svg').innerHTML.indexOf('<img') === -1, empty: buildStudyBlocks([{type:'flowchart', nodes:[], edges:[]}, {type:'unknown'}, null]) === null, onlyValid: buildStudyBlocks([{type:'timeline', events:[{when:'a', title:'b'}]}, {type:'steps', steps:[{title:'Only step'}]}]).querySelectorAll(':scope > .lb-card').length }; wrap.remove(); return out; })()");
    await sleep(180);
    check('malformed blocks are skipped and markup inside block strings stays escaped text everywhere',
      xss && xss.cards === 2 && xss.types.join(',') === 'lb-flowchart-card,lb-terms-card' && xss.img === 0 && xss.xss === 0 && xss.textHasLiteral === true && xss.svgHasEscaped === true && xss.svgNoRaw === true && xss.svgHtmlHasRawImg === true && xss.empty === true && xss.onlyValid === 1,
      JSON.stringify(xss));

    // Long labels wrap inside the flowchart and a full six-branch mind map still fits its viewBox.
    const longFit = await ev("(() => { const long = 'A deliberately long label that keeps going to test wrapping and margins inside the flowchart nodes'; const flow = {type:'flowchart', title:'Long labels', nodes:[1,2,3,4,5].map(i => ({id:'n'+i, label: long + ' ' + i, detail: long + ' detail ' + i, kind: i === 3 ? 'decision' : (i === 1 ? 'start' : (i === 5 ? 'end' : 'step'))})), edges:[{from:'n1',to:'n2'},{from:'n2',to:'n3'},{from:'n3',to:'n4',label:'Yes, continue'},{from:'n4',to:'n5'},{from:'n2',to:'n4',label:'Accelerated path'}]}; const mm = {type:'mindmap', title:'Big map', center:'A central idea with a fairly long name', branches:[0,1,2,3,4,5].map(i => ({label:'Branch number ' + i + ' with words', items:['First fairly long supporting item ' + i,'Second supporting item ' + i,'Third supporting item ' + i,'Fourth supporting item ' + i]}))}; const wrap = document.createElement('div'); wrap.className = 'study-blocks'; wrap.style.position = 'absolute'; wrap.style.left = '-9999px'; wrap.style.width = '760px'; const cardA = document.createElement('div'); cardA.className = 'lb-card lb-flowchart-card'; const stageA = document.createElement('div'); stageA.className = 'lb-svg-wrap'; stageA.innerHTML = lbFlowchartSvg(flow); cardA.appendChild(stageA); const cardB = document.createElement('div'); cardB.className = 'lb-card lb-mindmap-card'; const stageB = document.createElement('div'); stageB.className = 'lb-svg-wrap'; stageB.innerHTML = lbMindmapSvg(mm); cardB.appendChild(stageB); wrap.append(cardA, cardB); document.body.appendChild(wrap); const res = [...wrap.querySelectorAll('svg')].map(svg => { const vb = svg.getAttribute('viewBox').split(/\\s+/).map(Number); const bad = [...svg.querySelectorAll('text')].filter(t => { const b = t.getBBox(); return b.x < -1 || b.y < -1 || b.x + b.width > vb[2] + 1 || b.y + b.height > vb[3] + 1; }); return { w: vb[2], h: vb[3], bad: bad.length, nan: /NaN|undefined/.test(svg.innerHTML), texts: svg.querySelectorAll('text').length, skipLabel: svg.textContent.indexOf('Accelerated path') !== -1, arrows: svg.querySelectorAll('path[marker-end]').length }; }); wrap.remove(); return res; })()");
    check('long flowchart labels, a skip-level rail edge and a full six-branch mind map wrap inside their viewBoxes without overflow or NaN',
      longFit && longFit.length === 2 && longFit[0].w === 640 && longFit[0].h > 500 && longFit[0].bad === 0 && longFit[0].nan === false && longFit[0].skipLabel === true && longFit[0].arrows === 5 && longFit[1].w === 760 && longFit[1].h > 420 && longFit[1].bad === 0 && longFit[1].nan === false,
      JSON.stringify(longFit));

    // ── Part C: light theme + 390 px mobile layout ──────────────────────────
    await setTheme('light');
    await ev("(() => { hideWelcome(); addUser('Explain photosynthesis with a mind map.'); const x = addAssistant(" + JSON.stringify(HIST_REPLY) + ", null, 'max', null, null, null, { messageId: 821, blocks: " + JSON.stringify([MM, TERMS, FC]) + ", sources: [] }); x.complete(); setState('idle'); return true; })()");
    await sleep(240);
    const light = await studySnap();
    await scrollTopOfLast(); await sleep(200); await shot('study-blocks-light');
    check('light theme: study cards use white paper surfaces and stay inside the thread column',
      light && light.cards === 3 && light.cardBg === 'rgb(255, 255, 255)' && light.cardInfos.every(c => c.left >= light.thread.left - 1 && c.right <= light.thread.right + 1) && light.sw <= light.vw && light.sw <= 1440 && light.mind && light.mind.badBoxes === 0,
      JSON.stringify({ cards: light && light.cards, bg: light && light.cardBg, sw: light && light.sw, vw: light && light.vw, mind: light && light.mind && { h: light.mind.H, bad: light.mind.badBoxes } }));

    await viewport(390, 844, true, 2);
    await setTheme('dark');
    await ev("(() => { hideWelcome(); addUser('Teach me India key dates.'); const x = addAssistant(" + JSON.stringify(REPLY) + ", null, 'max', null, null, null, { messageId: 822, blocks: " + JSON.stringify([FLOW, TL, FC]) + ", sources: [] }); x.complete(); setState('idle'); return true; })()");
    await sleep(260);
    const mobile = await studySnap();
    await scrollTopOfLast(); await sleep(260); await shot('study-blocks-mobile-dark');
    const flowScroll = await ev("(() => { const row=[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop(); const st=row.querySelector('.lb-flowchart-card .lb-svg-wrap'); return { sw: st.scrollWidth, cw: st.clientWidth, sl: Math.round(st.scrollLeft), centered: Math.abs(st.scrollLeft - (st.scrollWidth - st.clientWidth) / 2) <= 2 && st.scrollWidth > st.clientWidth }; })()");
    check('390 px dark: study cards fit the thread, SVG stages scroll inside their card starting centered, no page-level horizontal overflow',
      mobile && mobile.cards === 3 && mobile.vw === 390 && mobile.sw <= 390 && mobile.cardInfos.every(c => c.left >= -1 && c.right <= 390 && c.left >= mobile.thread.left - 1 && c.right <= mobile.thread.right + 1) && mobile.flowWrapOverflow === 'auto' && mobile.flow && mobile.flow.badBoxes === 0 && mobile.cardBg === 'rgb(15, 17, 23)' && mobile.fc.showHidden === false && flowScroll.centered,
      JSON.stringify({ cards: mobile && mobile.cards, sw: mobile && mobile.sw, vw: mobile && mobile.vw, overflow: mobile && mobile.flowWrapOverflow, bg: mobile && mobile.cardBg, flowScroll }));

    // ── Part D: Postgres history hydration + deep-link reload ───────────────
    await viewport(1440, 900, false, 2);
    await setTheme('dark');
    await load('?qa=study#chat=' + encodeURIComponent(HIST_ID));
    const histReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .study-blocks')", 7000);
    await sleep(240);
    const h1 = await studySnap();
    const hOk = await ev("(() => { const row=[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop(); return { gate: row.querySelector('.study-blocks').classList.contains('reveal-gate'), quiz: row.querySelectorAll('.quiz').length, diagram: row.querySelectorAll('.diagram-card svg').length, fcFlip: row.querySelector('.lb-fc-card') ? row.querySelector('.lb-fc-card').textContent : '' }; })()");
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.lb-fc-card').click()"); await sleep(140);
    const hFlip = await ev("(() => { const row=[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop(); const flip=row.querySelector('.lb-fc-card'); return { back: flip.classList.contains('is-back'), text: row.querySelector('.lb-fc-text').textContent, side: row.querySelector('.lb-fc-side').textContent }; })()");
    await shot('study-history-dark');
    check('history: saved study blocks hydrate ungated with the diagram and quiz, and flashcards stay interactive',
      histReady && h1 && h1.gate === false && h1.cards === 3 && h1.types.join(',') === 'lb-mindmap-card,lb-terms-card,lb-fc-card-wrap' && hOk.quiz === 1 && hOk.diagram === 1 && h1.mind && h1.mind.aria === 'Mind map: Photosynthesis' && h1.terms.length === 3 && h1.fc.count === '0 of 3 known' && hFlip.back === true && hFlip.text === '15 August 1947' && hFlip.side === 'Answer',
      JSON.stringify({ ready: histReady, cards: h1 && h1.cards, types: h1 && h1.types, gate: h1 && h1.gate, quiz: hOk.quiz, diagram: hOk.diagram, flip: hFlip }));
    await load('?qa=study2#chat=' + encodeURIComponent(HIST_ID));
    const reloadReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .study-blocks')", 7000);
    await sleep(200);
    const h2 = await studySnap();
    check('history: reloading the deep link restores the same study blocks',
      reloadReady && h2 && h2.cards === 3 && h2.types.join(',') === 'lb-mindmap-card,lb-terms-card,lb-fc-card-wrap' && h2.gate === false && h2.mind && h2.mind.badBoxes === 0,
      JSON.stringify({ ready: reloadReady, cards: h2 && h2.cards, types: h2 && h2.types }));

    check('no uncaught page exceptions or console errors across study blocks QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nSTUDY SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close();
    cleanup();
    process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('STUDY QA FATAL', e);
    cleanup();
    process.exit(2);
  }
})();
