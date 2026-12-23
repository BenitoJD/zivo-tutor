#!/usr/bin/env node
/* Copy + Download QA for assistant replies.
 * Part A uses a deterministic mocked /api/chat transport (no LLM call):
 *   - Copy and Download pills appear with Play answer/reasoning as appropriate; history rows
 *     get Copy and Download without a reveal gate;
 *   - Copy writes the answer, diagram label, quick check with the correct option, and sources;
 *     the fallback path (clipboard rejected) still copies via execCommand and toasts feedback;
 *   - Download produces a self-contained HTML study note with the learner question, escaped
 *     answer text, inline diagram SVG, quick check (correct option and the learner's pick when
 *     answered) and linked sources; verified by reading the blob and rendering it in the tab;
 *   - markup in text is escaped.
 * Part B seeds one qa-export-hist-* chat in Postgres (removed afterwards, only that prefix) and
 * checks history hydration actions, copy/download content, dark and 390 px light layouts.
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_export_qa';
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
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-export-hist-%'")
if not spec.get('cleanup'):
    for s in spec['sessions']:
        for t in s['turns']:
            history_db.save_turn(s['id'], t['user'], t['reply'], quiz=t.get('quiz'), diagram=t.get('diagram'),
                diagram_engine=t.get('diagram_engine'), sources=t.get('sources'), reasoning_effort='max', llm_runner='pi', usage={'totalTokens': 12})
`;
function dbFixture(spec) {
  return execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });
}

const QUESTION = "Arrange India's key dates in order.";
const REPLY = "India became independent on 15 August 1947. The Constitution was adopted on 26 November 1949 & came into force on 26 January 1950. Pick the order below to check your understanding.";
const QUIZ = {
  question: 'Which is the correct order, earliest event first?',
  options: [
    'Independence, then the Constitution is adopted, then it comes into force',
    'Constitution adopted, then Independence, then it comes into force',
    'Independence, then it comes into force, then the Constitution is adopted',
    'Constitution comes into force, then adopted, then Independence',
  ],
  answer: 0,
  explanation: 'Independence came on 15 August 1947, the Constitution was adopted on 26 November 1949 and it came into force on 26 January 1950.',
};
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" role="img" aria-label="Three key dates"><title>Three key dates</title><desc>Independence, Constitution adopted, comes into force</desc><rect x="8" y="8" width="624" height="344" rx="18" fill="#ffffff" stroke="#e5e7eb"/><line x1="150" y1="90" x2="150" y2="280" stroke="#94a3b8" stroke-width="6" stroke-linecap="round"/><circle cx="150" cy="100" r="14" fill="#9a4f36"/><circle cx="150" cy="185" r="14" fill="#9a4f36"/><circle cx="150" cy="270" r="14" fill="#9a4f36"/><text x="190" y="108" font-family="Arial" font-size="27" font-weight="700" fill="#1e293b">15 Aug 1947</text><text x="190" y="140" font-family="Arial" font-size="24" fill="#334155">Independence</text><text x="190" y="193" font-family="Arial" font-size="27" font-weight="700" fill="#1e293b">26 Nov 1949</text><text x="190" y="225" font-family="Arial" font-size="24" fill="#334155">Constitution adopted</text><text x="190" y="278" font-family="Arial" font-size="27" font-weight="700" fill="#1e293b">26 Jan 1950</text><text x="190" y="310" font-family="Arial" font-size="24" fill="#334155">Comes into force</text></svg>';
const SOURCES = [
  { n: 1, title: 'Constitution of India', url: 'https://en.wikipedia.org/wiki/Constitution_of_India', site: 'en.wikipedia.org', fetched: true, chars: 5200 },
  { n: 2, title: 'Indian Independence Act 1947', url: 'https://www.britannica.com/event/Indian-Independence-Act-1947', site: 'britannica.com', fetched: true, chars: 4100 },
];
const MOCK_CHAT = { ok: true, reply: REPLY, quiz: QUIZ, diagram: SVG, diagram_engine: 'llm', diagram_job: null, audio_b64: null, reasoning_effort: 'max', assistant_message_id: 701, user_message_id: 700, session_title: "Arrange India's key dates in order.", sources: SOURCES, tools_used: [] };

const RUN = 'qa-export-hist-' + Date.now().toString(36);
const HIST_ID = RUN + '-ice';
const HIST_QUESTION = 'Why does ice float on water?';
const HIST_REPLY = 'Ice floats because water expands when it freezes, so ice is less dense than liquid water. According to BBC Science Focus and Live Science, hydrogen bonds hold water molecules in an open lattice that takes up more space than liquid water.';
const HIST_QUIZ = {
  question: 'Why is ice less dense than liquid water?',
  options: ['Ice is warmer than liquid water', 'Water molecules form an open lattice when freezing', 'Ice contains trapped air only', 'Ice has a lower melting point'],
  answer: 1,
  explanation: 'Water molecules form an open hexagonal lattice when freezing, so the same mass takes up more volume and ice floats.',
};
const HIST_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Ice density diagram"><title>Ice density</title><desc>Ice is less dense than liquid water</desc><rect x="10" y="10" width="460" height="280" rx="18" fill="#eef5ff"/><rect x="40" y="180" width="400" height="80" rx="12" fill="#bcd9ff"/><text x="240" y="230" text-anchor="middle" font-size="22" fill="#12224a">Liquid water</text><rect x="150" y="78" width="180" height="82" rx="12" fill="#ffffff" stroke="#2c65e9" stroke-width="2"/><text x="240" y="128" text-anchor="middle" font-size="22" fill="#12224a">Ice floats</text></svg>';
const HIST_SOURCES = [
  { n: 1, title: 'Why does ice float on water?', url: 'https://www.sciencefocus.com/science/why-does-ice-float-on-water', site: 'sciencefocus.com', fetched: true, chars: 6522 },
  { n: 2, title: 'Why does ice float?', url: 'https://www.livescience.com/chemistry/why-does-ice-float', site: 'livescience.com', fetched: true, chars: 3432 },
];
dbFixture({ sessions: [{ id: HIST_ID, turns: [{ user: HIST_QUESTION, reply: HIST_REPLY, quiz: HIST_QUIZ, diagram: HIST_SVG, diagram_engine: 'pi', sources: HIST_SOURCES }] }] });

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

    const installMock = async () => ev("(() => { window.__origFetch = window.fetch; window.__chatReq = null; window.fetch = function(url, opts){ const u = String(url); if (u.indexOf('/api/progress') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-export', phase: 'writing', thinking: 'Preparing the answer.', thinking_chars: 21, answer_chars: 120, events: 3, elapsed: 0.4, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); if (u === '/api/chat') { window.__chatReq = JSON.parse(opts.body || '{}'); return Promise.resolve(new Response(JSON.stringify(" + JSON.stringify(MOCK_CHAT) + "), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return window.__origFetch.apply(this, arguments); }; })()");
    const installCapture = async () => ev("(() => { window.__copied = null; window.__execCmd = null; window.__downloads = []; try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function(t) { window.__copied = t; return Promise.resolve(); } } }); } catch (e) {} if (!window.__origExec) { window.__origExec = document.execCommand; } document.execCommand = function(cmd) { window.__execCmd = cmd; return true; }; if (!window.__origAnchorClick) { window.__origAnchorClick = HTMLAnchorElement.prototype.click; } HTMLAnchorElement.prototype.click = function() { if (this.download) { window.__downloads.push({ name: this.download, href: this.href }); return; } return window.__origAnchorClick.apply(this, arguments); }; })()");
    const lastRow = async () => ev("(() => { const rows = [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')]; const row = rows[rows.length - 1]; if (!row) return null; const acts = row.querySelector('.reply-actions'); const thread = document.getElementById('thread').getBoundingClientRect(); const btns = acts ? [...acts.querySelectorAll('button')] : []; return { rowClass: row.className, gate: acts ? acts.classList.contains('reveal-gate') : null, histActions: acts ? acts.classList.contains('reply-actions-history') : null, threadLeft: Math.round(thread.left), threadRight: Math.round(thread.right), vw: innerWidth, sw: document.documentElement.scrollWidth, btns: btns.map(b => ({ cls: b.className, text: b.textContent.trim(), aria: b.getAttribute('aria-label') || '', title: b.title || '', ico: !!b.querySelector('.reply-ico svg'), bg: getComputedStyle(b).backgroundColor, border: getComputedStyle(b).borderTopColor, radius: getComputedStyle(b).borderRadius, right: Math.round(b.getBoundingClientRect().right), h: Math.round(b.getBoundingClientRect().height) })), tags: acts ? [...acts.querySelectorAll('.reason-tag')].map(t => t.textContent) : [], toast: (document.getElementById('toast') || {}).textContent || '' }; })()");
    const readDownload = async index => ev("(async () => { const d = window.__downloads[" + index + "]; if (!d) return null; const blob = await (await fetch(d.href)).blob(); const html = await blob.text(); return { name: d.name, type: blob.type, size: blob.size, html: html }; })()");

    // ── 1. Live-path reply with Copy + Download ──────────────────────────────
    await setTheme('dark');
    await installMock();
    await installCapture();
    await ev("(() => { const i=document.getElementById('input'); i.value=" + JSON.stringify(QUESTION) + "; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); })()");
    const settled = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .ai-text') && !document.querySelector('.msg.ai.is-working')", 6000);
    await ev("(() => { if (activeReveal && activeReveal.complete) activeReveal.complete(); return true; })()");
    await sleep(260);
    const a1 = await lastRow(); await shot('export-actions-dark');
    check('live reply shows Copy and Download pills beside the reasoning tag once the answer is revealed',
      settled && a1 && a1.gate === false && a1.histActions === false && a1.btns.length === 7 && a1.btns[0].cls.indexOf('reply-copy') !== -1 && a1.btns[0].text === 'Copy' && a1.btns[1].cls.indexOf('reply-download') !== -1 && a1.btns[1].text === 'Download' && a1.btns.slice(2, 6).map(b => b.text).join(',') === 'Listen,Queue,Regenerate,Branch' && a1.btns[6].cls.indexOf('reply-vocab') !== -1 && a1.btns[6].text === 'Save word' &&
      a1.btns.slice(0, 6).every(b => b.ico === true && b.aria.length > 0 && b.title.length > 0 && b.radius === '999px') && a1.btns[6].ico === false && a1.btns[6].aria === 'Save a word or phrase from this reply to the vocabulary notebook' && a1.btns[6].radius === '999px' && a1.btns[0].aria === 'Copy answer' && a1.btns[1].aria === 'Download answer' && a1.tags.length === 1 && a1.tags[0] === 'max reasoning',
      JSON.stringify(a1));

    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-copy').click()");
    const copiedOk = await waitFor("typeof window.__copied === 'string' && window.__copied.length > 80", 2500);
    const copied = await ev('window.__copied');
    const a2 = await lastRow();
    check('Copy writes the answer, diagram label, quick check with the correct option, explanation and sources',
      copiedOk && copied.indexOf(REPLY) === 0 && copied.indexOf('Diagram: Three key dates') !== -1 && copied.indexOf('Quick check: ' + QUIZ.question) !== -1 &&
      copied.indexOf('  A. ' + QUIZ.options[0] + '  (correct answer)') !== -1 && copied.indexOf('  B. ' + QUIZ.options[1]) !== -1 && copied.indexOf('(correct answer)') === copied.lastIndexOf('(correct answer)') &&
      copied.indexOf('Why: ' + QUIZ.explanation) !== -1 && copied.indexOf('Sources:\n1. en.wikipedia.org - Constitution of India\n   https://en.wikipedia.org/wiki/Constitution_of_India\n2. britannica.com - Indian Independence Act 1947\n   https://www.britannica.com/event/Indian-Independence-Act-1947') !== -1,
      JSON.stringify({ head: (copied || '').slice(0, 90), tail: (copied || '').slice(-150) }));
    check('Copy shows a calm confirmation: button flips to Copied with a success pill and toast',
      a2.btns[0].text === 'Copied' && /is-done/.test(a2.btns[0].cls) && a2.toast === 'Copied to clipboard',
      JSON.stringify({ btn: a2.btns[0], toast: a2.toast }));

    // Fallback when the async clipboard API is unavailable or rejected.
    await ev("(() => { window.__copied = null; window.__execCmd = null; Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function() { return Promise.reject(new Error('denied')); } } }); [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-copy').click(); })()");
    const fallbackOk = await waitFor("window.__execCmd === 'copy'", 2500);
    check('Copy falls back to execCommand when the Clipboard API is rejected', fallbackOk, JSON.stringify({ exec: await ev('window.__execCmd') }));

    // Download before answering the quiz.
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-download').click()");
    const d1Ok = await waitFor("window.__downloads.length === 1", 2500);
    const d1 = await readDownload(0);
    const stampRe = new RegExp('^zivo-arrange-india-key-dates-order-\\d{4}-\\d{2}-\\d{2}-\\d{4}\\.html$');
    check('Download saves a self-contained HTML study note named from the question',
      d1Ok && !!d1 && stampRe.test(d1.name) && d1.type === 'text/html;charset=utf-8' && d1.size > 3800 && d1.html.indexOf('<!DOCTYPE html>') === 0 && d1.html.indexOf('<title>Zivo - Arrange India&#39;s key dates in order.</title>') !== -1,
      JSON.stringify(d1 ? { name: d1.name, type: d1.type, size: d1.size, title: (d1.html.match(/<title>.*?<\/title>/) || [''])[0] } : null));
    const h1 = d1 ? d1.html : '';
    check('downloaded note contains the question, escaped answer, inline diagram SVG, quick check and linked sources',
      h1.indexOf('You asked') !== -1 && h1.indexOf('Arrange India&#39;s key dates in order.') !== -1 && h1.indexOf('India became independent on 15 August 1947. The Constitution was adopted on 26 November 1949 &amp; came into force on 26 January 1950.') !== -1 &&
      h1.indexOf('<svg') !== -1 && h1.indexOf('aria-label="Three key dates"') !== -1 && h1.indexOf('>15 Aug 1947<') !== -1 &&
      h1.indexOf('<section class="quiz">') !== -1 && h1.indexOf('<p class="quiz-q">' + QUIZ.question + '</p>') !== -1 && h1.indexOf('class="option is-correct"') !== -1 && h1.indexOf('<span class="opt-tag">Correct answer</span>') !== -1 &&
      (h1.match(/class="option is-correct"/g) || []).length === 1 && h1.indexOf('class="option is-chosen"') === -1 && h1.indexOf('>Your answer<') === -1 &&
      h1.indexOf('Why:</strong> ' + QUIZ.explanation) !== -1 && h1.indexOf('href="https://en.wikipedia.org/wiki/Constitution_of_India" target="_blank" rel="noopener noreferrer"') !== -1 && h1.indexOf('href="https://www.britannica.com/event/Indian-Independence-Act-1947"') !== -1 &&
      h1.indexOf('@media print') !== -1 && h1.indexOf('<script') === -1 && h1.indexOf('href="http://') === -1,
      JSON.stringify({ svg: h1.indexOf('<svg'), correct: (h1.match(/class="option is-correct"/g) || []).length, sources: (h1.match(/rel="noopener noreferrer"/g) || []).length, len: h1.length }));

    // Answer the quiz wrong, then download again: the learner's choice is marked too.
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelectorAll('.quiz-option')[1].click()");
    await waitFor("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.quiz-feedback').textContent.length > 20", 2500);
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-download').click()");
    const d2Ok = await waitFor("window.__downloads.length === 2", 2500);
    const d2 = await readDownload(1);
    const h2 = d2 ? d2.html : '';
    const a3 = await lastRow();
    check('answered download keeps one correct option, marks the wrong pick as Your answer and keeps the explanation',
      d2Ok && !!d2 && (h2.match(/class="option is-correct"/g) || []).length === 1 && (h2.match(/class="option is-chosen"/g) || []).length === 1 && h2.indexOf('<span class="opt-tag is-you">Your answer</span>') !== -1 && h2.indexOf('class="option is-chosen"') < h2.indexOf('<span class="opt-tag is-you">Your answer</span>') && h2.indexOf(QUIZ.options[1]) < h2.indexOf('<span class="opt-tag is-you">Your answer</span>') && h2.indexOf('Why:</strong> ' + QUIZ.explanation) !== -1,
      JSON.stringify({ correct: (h2.match(/class="option is-correct"/g) || []).length, chosen: (h2.match(/class="option is-chosen"/g) || []).length }));
    check('Download shows a confirmation toast', a3 && a3.toast === 'Answer downloaded', JSON.stringify({ toast: a3 && a3.toast }));

    // Markup in reply content is escaped in the export and never executes.
    const escapeCheck = await ev("(() => { const html = buildReplyExportHtml({ question: '<img src=x onerror=\"window.__exportXss=1\">', text: '<script>window.__exportXss=1</script> & done', diagram: null, quiz: null, chosen: null, sources: [{ site: 'evil', title: '<b>x</b>', url: 'https://example.com/?a=1&b=2' }], when: new Date() }); return { html, xss: !!window.__exportXss, rawScript: /<script/i.test(html), rawImg: /<img/i.test(html), hasEntities: html.indexOf('&lt;script&gt;window.__exportXss=1&lt;/script&gt; &amp; done') !== -1, hasHref: html.indexOf('href=\"https://example.com/?a=1&amp;b=2\"') !== -1 }; })()");
    check('markup in a question, answer or source title is escaped in exported HTML',
      escapeCheck && escapeCheck.xss === false && escapeCheck.rawScript === false && escapeCheck.rawImg === false && escapeCheck.hasEntities === true && escapeCheck.hasHref === true,
      JSON.stringify({ xss: escapeCheck && escapeCheck.xss, rawScript: escapeCheck && escapeCheck.rawScript, rawImg: escapeCheck && escapeCheck.rawImg, hasEntities: escapeCheck && escapeCheck.hasEntities }));

    // Render the downloaded note itself to verify the visual document and keep a screenshot.
    await send('Page.navigate', { url: 'data:text/html;charset=utf-8,' + encodeURIComponent(h2) });
    await sleep(700);
    const note = await ev("(() => { const q = s => document.querySelector(s), qa = s => [...document.querySelectorAll(s)]; const noteEl = q('.note'); const nr = noteEl ? noteEl.getBoundingClientRect() : null; const ans = q('.answer-text'); return { title: document.title, brand: (q('.brand') || {}).textContent || '', meta: (q('.meta') || {}).textContent || '', answer: ans ? ans.textContent : '', noteW: nr ? Math.round(nr.width) : 0, svg: qa('.diagram svg').length, svgView: q('.diagram svg') ? q('.diagram svg').getAttribute('viewBox') : '', quizQ: (q('.quiz-q') || {}).textContent || '', correct: qa('.option.is-correct').length, chosen: qa('.option.is-chosen').length, tags: qa('.opt-tag').map(e => e.textContent), why: (q('.why') || {}).textContent || '', sources: qa('.sources a').map(a => ({ href: a.getAttribute('href'), rel: a.getAttribute('rel'), text: a.textContent })), question: (q('.question p') || {}).textContent || '', bg: getComputedStyle(document.body).backgroundColor, noteBg: noteEl ? getComputedStyle(noteEl).backgroundColor : '', sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    await shot('exported-note-light');
    check('downloaded HTML renders as a clean study note: header, question, answer, diagram, marked quiz and sources',
      note && note.title === 'Zivo - Arrange India\'s key dates in order.' && note.brand === 'zivo.' && /^Study note/.test(note.meta) && note.question === QUESTION && note.answer === REPLY &&
      note.noteW === 780 && note.svg === 1 && note.svgView === '0 0 640 360' && note.quizQ === QUIZ.question && note.correct === 1 && note.chosen === 1 && note.tags.join('|') === 'Correct answer|Your answer' && /^Why: Independence came/.test(note.why) &&
      note.sources.length === 2 && note.sources[0].href === SOURCES[0].url && note.sources[0].rel === 'noopener noreferrer' && note.sources[0].text === 'en.wikipedia.org - Constitution of India' && note.sw <= note.vw + 1 && note.bg === 'rgb(244, 244, 240)' && note.noteBg === 'rgb(255, 255, 255)',
      JSON.stringify({ note: { title: note && note.title, brand: note && note.brand, noteW: note && note.noteW, svg: note && note.svg, correct: note && note.correct, chosen: note && note.chosen, tags: note && note.tags, sources: note && note.sources.length } }));

    // ── 2. Audio reply keeps Play answer first, then Copy and Download ────────
    await send('Page.navigate', { url: APP + '/?qa=back' }); await waitReady();
    await setTheme('dark');
    await ev("(() => { hideWelcome(); addUser('Explain density in one line.'); const a = addAssistant('Density is mass per unit volume.', 'AAAA', 'max', null, null, null, { messageId: 77, sources: [] }); a.complete(); setState('idle'); return true; })()");
    await sleep(220);
    const a4 = await lastRow();
    check('a spoken reply keeps Play answer first and adds Copy and Download beside the reasoning tag',
      a4 && a4.gate === false && a4.btns.length === 8 && a4.btns[0].text.indexOf('Play answer') !== -1 && a4.btns[1].text === 'Copy' && a4.btns[2].text === 'Download' && a4.btns.slice(3, 7).map(b => b.text).join(',') === 'Listen,Queue,Regenerate,Branch' && a4.btns[7].text === 'Save word' && a4.tags[0] === 'max reasoning' && a4.btns[1].ico === true && a4.btns[2].ico === true && a4.btns[7].ico === false,
      JSON.stringify(a4 && a4.btns.map(b => b.text)));

    // ── 3. History hydration: actions, copy and download from Postgres rows ──
    await load('?qa=export#chat=' + encodeURIComponent(HIST_ID));
    const histReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .reply-actions .reply-copy')", 7000);
    await installCapture();
    await sleep(220);
    const hSnap = await lastRow(); await shot('export-history-dark');
    check('history chats show ungated Copy and Download actions (plus Listen, Queue, Regenerate and Branch) without a Play answer button',
      histReady && hSnap && hSnap.gate === false && hSnap.histActions === true && hSnap.btns.length === 7 && hSnap.btns[0].text === 'Copy' && hSnap.btns[1].text === 'Download' && hSnap.btns.slice(2, 6).map(b => b.text).join(',') === 'Listen,Queue,Regenerate,Branch' && hSnap.btns[6].text === 'Save word' && hSnap.tags.length === 0,
      JSON.stringify(hSnap && hSnap.btns.map(b => b.text)));
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-copy').click()");
    const histCopiedOk = await waitFor("typeof window.__copied === 'string' && window.__copied.length > 80", 2500);
    const histCopied = await ev('window.__copied');
    check('history Copy writes the stored reply, diagram label, quick check and sources',
      histCopiedOk && histCopied.indexOf(HIST_REPLY) === 0 && histCopied.indexOf('Diagram: Ice density diagram') !== -1 && histCopied.indexOf('Quick check: ' + HIST_QUIZ.question) !== -1 &&
      histCopied.indexOf('  B. ' + HIST_QUIZ.options[1] + '  (correct answer)') !== -1 && histCopied.indexOf('Why: ' + HIST_QUIZ.explanation) !== -1 &&
      histCopied.indexOf('Sources:\n1. sciencefocus.com - Why does ice float on water?\n   ' + HIST_SOURCES[0].url) !== -1 && histCopied.indexOf('2. livescience.com - Why does ice float?\n   ' + HIST_SOURCES[1].url) !== -1,
      JSON.stringify({ head: (histCopied || '').slice(0, 80), tail: (histCopied || '').slice(-110) }));
    await ev("[...document.querySelectorAll('#thread .msg.ai:not(.is-working)')].pop().querySelector('.reply-download').click()");
    const hdOk = await waitFor("window.__downloads.length === 1", 2500);
    const hd = await readDownload(0);
    const hh = hd ? hd.html : '';
    check('history Download exports the stored diagram SVG, quiz and sources with a question-based filename',
      hdOk && !!hd && /^zivo-why-does-ice-float-water-\d{4}-\d{2}-\d{2}-\d{4}\.html$/.test(hd.name) && hh.indexOf('Why does ice float on water?') !== -1 && hh.indexOf(HIST_REPLY.replace(/&/g, '&amp;')) !== -1 &&
      hh.indexOf('aria-label="Ice density diagram"') !== -1 && hh.indexOf('>Ice floats<') !== -1 && hh.indexOf('class="option is-correct"') !== -1 && hh.indexOf('Water molecules form an open lattice when freezing') !== -1 && hh.indexOf('Correct answer') !== -1 && hh.indexOf('Your answer') === -1 &&
      hh.indexOf('href="' + HIST_SOURCES[0].url + '"') !== -1 && hh.indexOf('href="' + HIST_SOURCES[1].url + '"') !== -1 && hh.indexOf('<script') === -1,
      JSON.stringify({ name: hd && hd.name, size: hd && hd.size, svg: hh.indexOf('<svg'), correct: (hh.match(/class="option is-correct"/g) || []).length }));

    // Mobile light: actions wrap inside the thread without overflow.
    await viewport(390, 844, true, 2);
    await setTheme('light');
    await load('?qa=export2#chat=' + encodeURIComponent(HIST_ID));
    await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .reply-actions .reply-copy')", 7000);
    await sleep(220);
    const m1 = await lastRow(); await shot('export-history-mobile-light');
    check('390 px light: reply pills (Copy, Download, Listen, Queue, Regenerate, Branch, Save word) stay inside the reply column without horizontal overflow',
      m1 && m1.btns.length === 7 && m1.btns.every(b => b.right <= m1.threadRight + 1 && b.h >= 24 && b.h <= 40) && m1.sw <= m1.vw && m1.vw === 390 && /^rgb\(/.test(m1.btns[0].border),
      JSON.stringify({ btns: m1 && m1.btns.map(b => ({ text: b.text, right: b.right, h: b.h, border: b.border })), threadRight: m1 && m1.threadRight, sw: m1 && m1.sw, vw: m1 && m1.vw }));

    check('no uncaught page exceptions or console errors across copy/download QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nEXPORT SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close();
    cleanup();
    process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('EXPORT QA FATAL', e);
    cleanup();
    process.exit(2);
  }
})();
