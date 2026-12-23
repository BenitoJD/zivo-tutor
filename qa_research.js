#!/usr/bin/env node
/* Web research + document search frontend QA.
 * Part A uses a deterministic mocked /api/chat + /api/progress transport (no LLM call):
 *   - the live working trace enters a Searching the web phase, shows its placeholder before
 *     the first research line, streams real search/page lines, then returns to thinking;
 *   - the finished reply renders clean clickable source chips (deduped, safe links, no raw
 *     URLs in speech, XSS-safe titles), in dark, light and 390 px mobile layouts.
 * Part B seeds one qa-research-hist-* chat in Postgres (removed afterwards, only that prefix)
 * and checks source chips hydrate from history and survive a deep-link reload.
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_research_qa';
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
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-research-hist-%'")
if not spec.get('cleanup'):
    for s in spec['sessions']:
        for t in s['turns']:
            history_db.save_turn(s['id'], t['user'], t['reply'], sources=t.get('sources'),
                reasoning_effort=t.get('reasoning_effort'), llm_runner='pi', usage={'totalTokens': 12})
`;
function dbFixture(spec) {
  return execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });
}

const RUN = 'qa-research-hist-' + Date.now().toString(36);
const SEED_ID = RUN + '-ice';
const SEED_SOURCES = [
  { n: 1, title: 'Why does ice float on water?', url: 'https://www.sciencefocus.com/science/why-does-ice-float-on-water', site: 'sciencefocus.com', published: '2025-03-10', fetched: true, chars: 6522, excerpted: true },
  { n: 2, title: 'Why does ice float?', url: 'https://www.livescience.com/chemistry/why-does-ice-float', site: 'livescience.com', published: '', fetched: true, chars: 3432 },
  { n: 3, title: 'Why Does Ice Float?', url: 'https://www.worldatlas.com/science/why-does-ice-float-2026.html', site: 'worldatlas.com', published: '', fetched: true, chars: 9623, excerpted: true },
];
const SEED_REPLY = 'Ice floats because water expands when it freezes, so ice is less dense than liquid water. According to Science Focus and Live Science, the open hydrogen-bonded lattice takes up more space than the same mass of liquid water.';
dbFixture({ sessions: [{ id: SEED_ID, turns: [{ user: 'Why does ice float on water?', reply: SEED_REPLY, sources: SEED_SOURCES, reasoning_effort: 'max' }] }] });

const MOCK_SOURCES = [
  { n: 1, title: 'Node.js Releases', url: 'https://nodejs.org/en/about/previous-releases', site: 'nodejs.org', published: '2026-10-29', fetched: true, chars: 2734 },
  { n: 2, title: 'Node.js 26.15.0 (LTS) release blog', url: 'https://nodejs.org/en/blog/release/v26.15.0', site: 'nodejs.org', published: '2026-12-09', fetched: true, chars: 1900 },
  { n: 3, title: 'Node.js end-of-life and support schedule', url: 'https://endoflife.date/nodejs', site: 'endoflife.date', published: '', fetched: true, chars: 4200 },
  { n: 4, title: 'Duplicate release blog', url: 'https://nodejs.org/en/blog/release/v26.15.0#top', site: 'nodejs.org' },
  { n: 5, title: 'OpenJS Foundation LTS upgrade program', url: 'https://openjsf.org/blog/nodejs-lts-upgrade-program', site: 'openjsf.org', fetched: true, chars: 3100 },
  { n: 6, title: 'Node.js release working group', url: 'https://github.com/nodejs/Release', site: 'github.com', fetched: true, chars: 5000 },
  { n: 7, title: 'Bad link', url: 'javascript:alert(1)', site: 'evil.example' },
  { n: 8, title: '<img src=x onerror="window.__sourceXss=1">', url: 'https://example.com/xss-safe-title', site: 'example.com', fetched: true, chars: 10 },
];
const LONG_SOURCES = MOCK_SOURCES.concat([
  { n: 9, title: 'A very long page title about Node.js long term support schedules, release cadence and upgrade guidance for production teams', url: 'https://docs.example.org/node-long-term-support-guide', site: 'docs.example.org', fetched: true, chars: 8000 },
]);
const MOCK_REPLY = 'I checked the live web. Right now the latest LTS line is Node.js 26, and the newest patch is 26.15.0, according to the official nodejs.org release blog. Node 26 moved to Active LTS on 28 October 2026.';
const THOUGHT = 'The learner wants the latest LTS version, so I should check the live web first.';
const LINES = 'Searching the web for "latest Node.js LTS version".\n\nRead 3 pages: nodejs.org, endoflife.date, github.com.';
const AFTER = 'I have the official release data now, so I will write a short answer and name the sources.';

(async () => {
  let cleaned = false;
  const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    try { dbFixture({ cleanup: true }); } catch (e) { console.log('cleanup warning: ' + e.message); }
  };
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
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

    const installMock = async () => ev("(() => { window.__origFetch = window.fetch; window.__trace = { phase: 'starting', thinking: '' }; window.__resolveChat = null; window.__chatReq = null; window.__sourceXss = undefined; window.fetch = function(url, opts){ const u = String(url); if (u.indexOf('/api/progress') === 0) { const t = window.__trace; return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-research-trace', phase: t.phase, thinking: t.thinking, thinking_chars: t.thinking.length, answer_chars: t.phase === 'writing' ? 320 : 0, events: 5, elapsed: 1.2, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } if (u === '/api/chat') { window.__chatReq = JSON.parse(opts.body || '{}'); return new Promise(resolve => { window.__resolveChat = () => resolve(new Response(JSON.stringify({ ok: true, reply: " + JSON.stringify(MOCK_REPLY) + ", quiz: null, diagram: null, diagram_job: null, audio_b64: null, reasoning_effort: 'max', assistant_message_id: 51, user_message_id: 50, session_title: 'Latest Node.js LTS version', sources: " + JSON.stringify(MOCK_SOURCES) + ", tools_used: ['web_research'] }), { status: 200, headers: { 'Content-Type': 'application/json' } })); }); } return window.__origFetch.apply(this, arguments); }; })()");
    const setTrace = async (phase, thinking) => ev("(() => { window.__trace = { phase: " + JSON.stringify(phase) + ", thinking: " + JSON.stringify(thinking) + " }; return true; })()");
    const submit = async text => { await ev("(() => { const i = document.getElementById('input'); i.value = " + JSON.stringify(text) + "; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('sendBtn').click(); })()"); return waitFor("!!document.querySelector('.msg.ai.is-working')", 2500); };
    const traceSnap = async () => ev("(() => { const row = document.querySelector('.msg.ai.is-working'); if (!row) return { gone: true, state }; const trace = row.querySelector('.work-trace'); const stream = row.querySelector('.work-stream'); const panel = row.querySelector('.work-panel'); const cs = getComputedStyle(stream); return { phase: row.dataset.phase, phaseText: (row.querySelector('.work-phase') || {}).textContent || '', title: (row.querySelector('.work-title') || {}).textContent || '', stream: stream.textContent || '', empty: panel.classList.contains('is-empty'), whiteSpace: cs.whiteSpace, scrollH: trace.scrollHeight, clientH: trace.clientHeight, state }; })()");
    const rowSnap = async () => ev("(() => { const rows = [...document.querySelectorAll('#thread .msg.ai:not(.is-working)')]; const row = rows[rows.length - 1]; if (!row) return { missing: true, working: !!document.querySelector('.msg.ai.is-working'), state }; const src = row.querySelector('.sources'); const toggle = src ? src.querySelector('.sources-toggle') : null; const list = src ? src.querySelector('.source-list') : null; const tcs = toggle ? getComputedStyle(toggle) : null; const chips = src ? [...src.querySelectorAll('.source-chip')] : []; const thread = document.getElementById('thread').getBoundingClientRect(); const textEl = row.querySelector('.ai-text'); return { state, theme: document.documentElement.dataset.theme, working: !!document.querySelector('.msg.ai.is-working'), reply: textEl ? textEl.textContent : '', rawUrlInText: /https?:\\/\\//i.test(textEl ? textEl.textContent : ''), hasSources: !!src, gate: src ? src.classList.contains('reveal-gate') : null, headText: toggle && toggle.querySelector('.sources-label') ? toggle.querySelector('.sources-label').textContent.trim() : '', toggleCount: toggle && toggle.querySelector('.sources-count') ? toggle.querySelector('.sources-count').textContent : '', toggleExpanded: toggle ? toggle.getAttribute('aria-expanded') : null, toggleControls: toggle ? toggle.getAttribute('aria-controls') : null, listHidden: list ? list.hidden : null, listId: list ? list.id : '', toggleBg: tcs ? tcs.backgroundColor : '', toggleImg: tcs ? tcs.backgroundImage : '', toggleShadow: tcs ? tcs.boxShadow : '', toggleRadius: tcs ? tcs.borderRadius : '', toggleH: toggle ? Math.round(toggle.getBoundingClientRect().height) : 0, toggleRight: toggle ? Math.round(toggle.getBoundingClientRect().right) : 0, aria: src ? src.getAttribute('aria-label') : null, role: src ? src.getAttribute('role') : null, imgCount: src ? src.querySelectorAll('img,script,iframe,object,embed').length : 0, xss: !!window.__sourceXss, jsLinks: [...document.querySelectorAll('.sources a')].filter(a => /^javascript:/i.test(a.getAttribute('href') || '')).length, chips: chips.map(a => { const cs = getComputedStyle(a); const badge = a.querySelector('.source-num'); const t = a.querySelector('.source-title'); const r = a.getBoundingClientRect(); return { tag: a.tagName, href: a.getAttribute('href') || '', target: a.getAttribute('target') || '', rel: a.getAttribute('rel') || '', site: (a.querySelector('.source-site') || {}).textContent || '', title: t ? t.textContent : '', num: badge ? badge.textContent : '', arrow: !!a.querySelector('.source-arrow svg'), w: Math.round(r.width), h: Math.round(r.height), left: Math.round(r.left), right: Math.round(r.right), bgColor: cs.backgroundColor, bgImage: cs.backgroundImage, border: cs.borderTopColor, radius: cs.borderRadius, shadow: cs.boxShadow, titleOverflow: t ? getComputedStyle(t).textOverflow : '', titleMax: t ? getComputedStyle(t).maxWidth : '', titleClip: t ? (t.scrollWidth > t.clientWidth + 1) : false, badgeW: badge ? Math.round(badge.getBoundingClientRect().width) : 0 }; }), threadLeft: Math.round(thread.left), threadRight: Math.round(thread.right), vw: innerWidth, sw: document.documentElement.scrollWidth }; })()");
    const renderMockAnswer = async (sources, text, messageId) => ev("(() => { hideWelcome(); addUser('What is the latest Node.js LTS version right now?'); const a = addAssistant(" + JSON.stringify(text) + ", null, 'max', null, null, null, { messageId: " + JSON.stringify(messageId) + ", sources: " + JSON.stringify(sources) + " }); a.complete(); setState('idle'); return true; })()");
    const expandSources = async () => { await ev("(() => { const b = document.querySelector('#thread .msg.ai:not(.is-working) .sources-toggle'); if (b && b.getAttribute('aria-expanded') !== 'true') b.click(); return true; })()"); await sleep(150); };
    const collapseSources = async () => { await ev("(() => { const b = document.querySelector('#thread .msg.ai:not(.is-working) .sources-toggle'); if (b && b.getAttribute('aria-expanded') === 'true') b.click(); return true; })()"); await sleep(150); };

    // ── 1. Live working trace: searching phase + research lines ─────────────
    await setTheme('dark');
    await installMock();
    const started = await submit('What is the latest Node.js LTS version right now? Please check the web.');
    await setTrace('searching', '');
    const sawSearchingEmpty = await waitFor("(() => { const r = document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase === 'searching' && r.querySelector('.work-stream').textContent.indexOf('Searching the web and reading the best pages') !== -1; })()", 3000);
    const s1 = await traceSnap(); await shot('research-trace-searching-empty-dark');
    check('live trace: searching phase shows its own label and placeholder before research lines arrive',
      started && sawSearchingEmpty && s1.phase === 'searching' && s1.phaseText === 'Searching the web' && s1.empty === true && /Searching the web and reading the best pages/.test(s1.stream) && s1.title === 'Working through your question' && s1.state === 'thinking',
      JSON.stringify({ phase: s1.phase, phaseText: s1.phaseText, empty: s1.empty, stream: s1.stream, state: s1.state }));

    await setTrace('searching', THOUGHT + '\n\n' + LINES);
    const sawLines = await waitFor("(() => { const r = document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.indexOf('Read 3 pages: nodejs.org') !== -1; })()", 3000);
    await sleep(160);
    const s2 = await traceSnap(); await shot('research-trace-searching-dark');
    check('live trace: research lines stream in during the searching phase and keep their line breaks',
      sawLines && s2.phase === 'searching' && s2.phaseText === 'Searching the web' && s2.empty === false && s2.whiteSpace === 'pre-wrap' && s2.stream.indexOf('Searching the web for "latest Node.js LTS version".') !== -1 && s2.stream.indexOf('\n\nRead 3 pages: nodejs.org, endoflife.date, github.com.') !== -1 && s2.stream.indexOf(THOUGHT) !== -1,
      JSON.stringify({ phase: s2.phase, phaseText: s2.phaseText, empty: s2.empty, whiteSpace: s2.whiteSpace, tail: s2.stream.slice(-150) }));

    await setTrace('thinking', THOUGHT + '\n\n' + LINES + '\n\n' + AFTER);
    const backToThinking = await waitFor("(() => { const r = document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase === 'thinking' && r.querySelector('.work-stream').textContent.indexOf('I have the official release data now') !== -1; })()", 3000);
    const s3 = await traceSnap();
    check('live trace: the phase returns to thinking after the tool ends without losing the research lines',
      backToThinking && s3.phase === 'thinking' && s3.phaseText === 'Thinking it through' && s3.stream.indexOf('Read 3 pages: nodejs.org, endoflife.date, github.com.') !== -1 && s3.stream.indexOf(AFTER) !== -1 && s3.empty === false,
      JSON.stringify({ phase: s3.phase, phaseText: s3.phaseText, tail: s3.stream.slice(-120) }));

    await setTrace('writing', THOUGHT + '\n\n' + LINES + '\n\n' + AFTER);
    await sleep(200);
    const writingPhase = await traceSnap();
    await ev('window.__resolveChat && window.__resolveChat()');
    const finalReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 5000);
    await sleep(260);
    // Sources are already readable while the reply is still being read aloud; finish the
    // word reveal only so the screenshot shows the settled answer.
    await ev("(() => { if (activeReveal && activeReveal.complete) activeReveal.complete(); return true; })()");
    await sleep(260); await shot('research-sources-collapsed-dark');
    const r1 = await rowSnap();
    check('final reply replaces the trace and renders a collapsed flat Sources toggle (Sources 6, aria-expanded=false, aria-controls list hidden, chips in DOM but not shown)',
      finalReady && writingPhase.phase === 'writing' && r1.working === false && r1.hasSources === true && r1.headText === 'Sources' && r1.toggleCount === '6' && r1.toggleExpanded === 'false' && r1.toggleControls === r1.listId && /^sourceList\d+$/.test(r1.listId) && r1.listHidden === true && r1.role === 'group' && r1.aria === 'Sources used in this answer' && r1.gate === false && r1.chips.length === 6 && r1.chips.every(c => c.w === 0 && c.h === 0) &&
      r1.toggleBg === 'rgb(21, 25, 36)' && r1.toggleImg === 'none' && r1.toggleShadow === 'none' && r1.toggleRadius === '999px' && r1.toggleH >= 28 && r1.toggleH <= 34 && /latest LTS line is Node\.js 26/.test(r1.reply),
      JSON.stringify({ working: r1.working, hasSources: r1.hasSources, head: r1.headText, count: r1.toggleCount, expanded: r1.toggleExpanded, controls: r1.toggleControls, listId: r1.listId, listHidden: r1.listHidden, gate: r1.gate, toggle: [r1.toggleBg, r1.toggleH, r1.toggleRadius], reply: (r1.reply || '').slice(0, 80) }));

    await expandSources(); const r1o = await rowSnap(); await shot('research-sources-dark');
    check('clicking the Sources toggle expands the list (aria-expanded=true, list shown) with all 6 chips visible; clicking again collapses them back',
      r1o.toggleExpanded === 'true' && r1o.listHidden === false && r1o.chips.length === 6 && r1o.chips.every(c => c.w > 0 && c.h > 0 && c.h >= 24 && c.h <= 40) && r1o.chips[0].left >= r1o.threadLeft - 1 && r1o.chips[0].right <= r1o.threadRight + 1,
      JSON.stringify({ expanded: r1o.toggleExpanded, listHidden: r1o.listHidden, chips: r1o.chips.map(c => ({ site: c.site, w: c.w, h: c.h })) }));

    const expectedSites = ['nodejs.org', 'nodejs.org', 'endoflife.date', 'openjsf.org', 'github.com', 'example.com'];
    const hrefs = r1o.chips.map(c => c.href);
    check('source chips: deduped, public links only, safe new-tab linking and sequential numbers',
      r1o.chips.length === 6 && new Set(hrefs).size === 6 && hrefs.every(h => /^https:\/\//.test(h)) && r1o.jsLinks === 0 &&
      r1o.chips.every(c => c.tag === 'A' && c.target === '_blank' && /noopener/.test(c.rel) && c.arrow === true) &&
      JSON.stringify(r1o.chips.map(c => c.site)) === JSON.stringify(expectedSites) && r1o.chips.map(c => c.num).join('') === '123456' &&
      r1o.chips[3].title === 'OpenJS Foundation LTS upgrade program' && r1o.chips[4].href === 'https://github.com/nodejs/Release' && r1o.chips[5].href === 'https://example.com/xss-safe-title',
      JSON.stringify(r1o.chips.map(c => ({ site: c.site, href: c.href, n: c.num, rel: c.rel, target: c.target }))));

    check('source chips are XSS-safe: markup in titles stays text and no extra elements appear',
      r1o.xss === false && r1o.imgCount === 0 && r1o.chips[5].title === '<img src=x onerror="window.__sourceXss=1">' && r1o.chips[5].site === 'example.com',
      JSON.stringify({ xss: r1o.xss, imgCount: r1o.imgCount, lastTitle: r1o.chips[5] && r1o.chips[5].title }));

    check('speech stays clean: the reply names the source without reading raw URLs, which live in the chips',
      r1o.rawUrlInText === false && /nodejs\.org/.test(r1o.reply) && r1o.chips.some(c => /nodejs\.org/.test(c.site)),
      JSON.stringify({ rawUrlInText: r1o.rawUrlInText }));

    const firstChip = r1o.chips[0], badgeCell = r1o.chips[2];
    check('source chips are flat solid pills: no gradient or shadow, crisp border, round numbered badge, ellipsis title',
      r1o.theme === 'dark' && firstChip.radius === '999px' && firstChip.bgImage === 'none' && firstChip.bgColor === 'rgb(21, 25, 36)' && firstChip.shadow === 'none' && firstChip.border !== 'rgba(0, 0, 0, 0)' && firstChip.border !== 'transparent' && /^rgba?\(/.test(firstChip.border) &&
      firstChip.h >= 24 && firstChip.h <= 40 && badgeCell.badgeW === 20 && r1o.chips[1].bgImage === 'none' && firstChip.titleOverflow === 'ellipsis',
      JSON.stringify({ theme: r1o.theme, radius: firstChip.radius, h: firstChip.h, border: firstChip.border, badgeW: badgeCell.badgeW, overflow: firstChip.titleOverflow, bg: firstChip.bgColor, img: firstChip.bgImage, shadow: firstChip.shadow }));

    const focusOk = await ev("(() => { const a = document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip'); if (!a) return false; a.focus(); return document.activeElement === a; })()");
    const fitsDesktop = r1o.chips.every(c => c.left >= r1o.threadLeft - 1 && c.right <= r1o.threadRight + 1) && r1o.sw <= r1o.vw;
    check('source chips are keyboard-focusable and fit inside the dark desktop thread without overflow', focusOk && fitsDesktop, JSON.stringify({ focusOk, thread: [r1o.threadLeft, r1o.threadRight], sw: r1o.sw, vw: r1o.vw }));

    await collapseSources(); const r1c = await rowSnap();
    check('clicking the Sources toggle again collapses the chips (aria-expanded=false, list hidden, chips have zero layout size)',
      r1c.toggleExpanded === 'false' && r1c.listHidden === true && r1c.chips.length === 6 && r1c.chips.every(c => c.w === 0 && c.h === 0),
      JSON.stringify({ expanded: r1c.toggleExpanded, listHidden: r1c.listHidden, sizes: r1c.chips.map(c => [c.w, c.h]) }));

    // ── 2. Light theme source chips ───────────────────────────────────────────
    await setTheme('light');
    await renderMockAnswer(MOCK_SOURCES, MOCK_REPLY, 901);
    const lightReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 3000);
    await sleep(200);
    const l0 = await rowSnap();
    await expandSources(); const l1 = await rowSnap(); await shot('research-sources-light');
    const lFits = l1.chips.every(c => c.left >= l1.threadLeft - 1 && c.right <= l1.threadRight + 1) && l1.sw <= l1.vw;
    check('light theme: Sources starts collapsed with a flat white toggle, then expands to flat white chip pills with the same safe links and layout',
      lightReady && l0.theme === 'light' && l0.toggleExpanded === 'false' && l0.listHidden === true && l0.chips.length === 6 && l0.chips.every(c => c.w === 0 && c.h === 0) && l0.toggleBg === 'rgb(255, 255, 255)' && l0.toggleImg === 'none' && l0.toggleShadow === 'none' && l0.toggleCount === '6' &&
      l1.toggleExpanded === 'true' && l1.listHidden === false && l1.theme === 'light' && l1.chips.length === 6 && lFits && l1.chips[0].bgImage === 'none' && l1.chips[0].bgColor === 'rgb(255, 255, 255)' && l1.chips[0].shadow === 'none' && l1.chips[0].bgColor !== firstChip.bgColor && l1.gate === false && l1.xss === false && l1.imgCount === 0,
      JSON.stringify({ collapsed: { expanded: l0.toggleExpanded, listHidden: l0.listHidden, bg: l0.toggleBg, count: l0.toggleCount }, theme: l1.theme, chips: l1.chips.length, fits: lFits, bg: l1.chips[0] && l1.chips[0].bgColor, img: l1.chips[0] && l1.chips[0].bgImage, shadow: l1.chips[0] && l1.chips[0].shadow, gate: l1.gate }));

    // ── 2b. Cited-site ordering: chips named in the reply move to the front ──
    const citedText = 'The official schedule is on endoflife.date and the release working group lives on github.com.';
    await renderMockAnswer(MOCK_SOURCES, citedText, 903);
    const citedReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 3000);
    await sleep(160);
    await expandSources(); const c1 = await rowSnap();
    check('source chips: sources named in the reply move to the front and are renumbered',
      citedReady && c1.chips.length === 6 && c1.chips[0].site === 'endoflife.date' && c1.chips[1].site === 'github.com' && c1.chips[2].site === 'nodejs.org' &&
      c1.chips[0].href === 'https://endoflife.date/nodejs' && c1.chips[1].href === 'https://github.com/nodejs/Release' && c1.chips.map(c => c.num).join('') === '123456',
      JSON.stringify(c1.chips.map(c => ({ site: c.site, n: c.num }))));

    // ── 3. Mobile 390 px dark with a very long source title ──────────────────
    await setTheme('dark');
    await viewport(390, 844, true, 2);
    await load(); await sleep(250);
    await renderMockAnswer(LONG_SOURCES, MOCK_REPLY, 902);
    const mobileReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 4000);
    await sleep(220);
    const m0 = await rowSnap(); await shot('research-sources-collapsed-mobile-dark');
    await expandSources(); const m1 = await rowSnap(); await shot('research-sources-mobile-dark');
    const longChip = m1.chips.find(c => c.site === 'docs.example.org');
    const mFits = m1.chips.length === 7 && m1.chips.every(c => c.left >= m1.threadLeft - 1 && c.right <= m1.threadRight + 1 && c.w <= 390) && m1.sw <= m1.vw && m1.vw === 390;
    check('mobile 390 px: Sources starts as a collapsed flat toggle fitting the thread, then expands to seven chips that wrap, truncate the long title and never overflow horizontally',
      mobileReady && m0.toggleExpanded === 'false' && m0.listHidden === true && m0.toggleCount === '7' && m0.toggleRight <= m0.threadRight + 1 && m0.chips.length === 7 && m0.chips.every(c => c.w === 0 && c.h === 0) &&
      m1.toggleExpanded === 'true' && m1.listHidden === false && mFits && !!longChip && longChip.titleClip === true && longChip.titleOverflow === 'ellipsis' && ['128px', '128.4px', '130px'].indexOf(longChip.titleMax) !== -1,
      JSON.stringify({ collapsed: { expanded: m0.toggleExpanded, listHidden: m0.listHidden, count: m0.toggleCount, toggleRight: m0.toggleRight, threadRight: m0.threadRight }, chips: m1.chips.length, fits: mFits, sw: m1.sw, vw: m1.vw, long: longChip ? { w: longChip.w, clip: longChip.titleClip, max: longChip.titleMax, right: longChip.right, threadRight: m1.threadRight } : null }));

    // ── 4. History hydration from Postgres (seeded fixture) ──────────────────
    await viewport(1440, 900, false, 2);
    await setTheme('dark');
    await load('?qa=hist#chat=' + encodeURIComponent(SEED_ID));
    const histReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 7000);
    await sleep(220);
    const h0 = await rowSnap(); await shot('research-history-sources-collapsed-dark');
    await expandSources(); const h1 = await rowSnap(); await shot('research-history-sources-dark');
    const hHash = await ev('location.hash');
    check('history: a reopened chat hydrates its saved web sources collapsed (Sources 3, list hidden), and expanding shows three clickable chips',
      histReady && h0.hasSources === true && h0.toggleExpanded === 'false' && h0.listHidden === true && h0.toggleCount === '3' && h0.chips.length === 3 && h0.chips.every(c => c.w === 0 && c.h === 0) &&
      h1.toggleExpanded === 'true' && h1.listHidden === false && h1.chips.length === 3 && h1.chips.map(c => c.href).join('|') === SEED_SOURCES.map(s => s.url).join('|') &&
      h1.chips.map(c => c.site).join(',') === 'sciencefocus.com,livescience.com,worldatlas.com' && h1.chips.every(c => c.target === '_blank' && /noopener/.test(c.rel) && c.arrow === true) &&
      h1.reply === SEED_REPLY && h1.rawUrlInText === false && hHash === '#chat=' + SEED_ID,
      JSON.stringify({ ready: histReady, collapsed: { expanded: h0.toggleExpanded, listHidden: h0.listHidden, count: h0.toggleCount }, chips: h1.chips.map(c => ({ site: c.site, href: c.href })), hash: hHash, reply: (h1.reply || '').slice(0, 60) }));

    await load('?qa=hist2#chat=' + encodeURIComponent(SEED_ID));
    const reloadReady = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .sources .source-chip')", 7000);
    await sleep(200);
    const h2c = await rowSnap();
    await expandSources(); const h2 = await rowSnap();
    check('history: reloading the deep link restores collapsed Sources and expanding returns the same reply and source chips',
      reloadReady && h2c.toggleExpanded === 'false' && h2c.listHidden === true && h2c.toggleCount === '3' && h2.toggleExpanded === 'true' && h2.listHidden === false && h2.chips.length === 3 && h2.chips[1].href === SEED_SOURCES[1].url && h2.reply === SEED_REPLY && h2.gate === false,
      JSON.stringify({ collapsed: { expanded: h2c.toggleExpanded, listHidden: h2c.listHidden }, chips: h2.chips.length, reply: (h2.reply || '').slice(0, 50) }));

    check('no uncaught page exceptions or console errors across research QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nRESEARCH SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close();
    cleanup();
    process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('RESEARCH QA FATAL', e);
    cleanup();
    process.exit(2);
  }
})();
