#!/usr/bin/env node
/* Dictation speed + flight log QA:
 *  - seeds real dictations in Postgres (qa-dict-* fixtures, removed afterwards) and checks the
 *    topbar Dictation log: latest / average / best WPM, total count, time and words, trend chart
 *    bars and average line, recent list with previews and timestamps, CSV download content,
 *    Escape / outside click / focus return, and theme-menu mutual exclusion;
 *  - checks light desktop and mobile layouts (inside viewport, no horizontal overflow);
 *  - checks the empty state (no entries, "-" stats, hidden chart, disabled download);
 *  - checks history rehydration paints the dictation meta outside the user bubble;
 *  - checks real live dictation through /api/listening/* with the fake microphone: a live speed
 *    meta sibling on the live bubble (timer + rolling WPM, never inside bubble text), the rolling
 *    reading updates, stop sends {wpm, words, audio_sec, finish_sec} to /api/chat, the committed
 *    bubble shows the final speed meta, and the meta survives the reply;
 *  - zero page exceptions and zero console errors.
 * Requires Zivo on ZIVO_URL, Chrome CDP on CDP_URL (fake microphone), and a QA Postgres database
 * via ZIVO_DATABASE_URL (default postgresql:///zivo_tutor_test).
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_dictation_qa';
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
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-dict-%'")
if not spec.get('cleanup'):
    for s in spec['sessions']:
        history_db.save_turn(s['id'], s['user'], s['reply'], dictation=s['dictation'], llm_runner='pi')
        with history_db._connect() as conn:
            conn.execute("UPDATE messages SET created_at = now() - (%s || ' minutes')::interval WHERE session_id = %s", (str(s['minutes_ago']), s['id']))
print('seeded', len(spec.get('sessions', [])))
`;
function dbFixture(spec) {
  const env = Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test' });
  return execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { env, cwd: process.cwd(), encoding: 'utf8' });
}
const SEEDS = [
  { id: 'qa-dict-1', minutes_ago: 1500, user: 'Early morning dictation about the water cycle.', reply: 'Seed.', dictation: { wpm: 112, words: 28, audio_sec: 15.0, finish_sec: 0.08 } },
  { id: 'qa-dict-2', minutes_ago: 240, user: 'A spoken explanation of supply and demand.', reply: 'Seed.', dictation: { wpm: 128, words: 32, audio_sec: 15.0, finish_sec: 0.09 } },
  { id: 'qa-dict-3', minutes_ago: 90, user: 'Dictating my essay outline on the French Revolution.', reply: 'Seed.', dictation: { wpm: 141, words: 47, audio_sec: 20.0, finish_sec: 0.12 } },
  { id: 'qa-dict-4', minutes_ago: 30, user: 'A quick spoken summary of photosynthesis.', reply: 'Seed.', dictation: { wpm: 135, words: 27, audio_sec: 12.0, finish_sec: 0.07 } },
  { id: 'qa-dict-5', minutes_ago: 10, user: "Fast dictation practice about Newton's laws.", reply: 'Seed.', dictation: { wpm: 150, words: 30, audio_sec: 12.0, finish_sec: 0.10 } },
  { id: 'qa-dict-6', minutes_ago: 2, user: 'Latest seeded dictation, about the orbit of Mars.', reply: 'Seed.', dictation: { wpm: 124, words: 31, audio_sec: 15.0, finish_sec: 0.06 } },
];
const REPLY = 'Dictation speed noted. That spoken turn was measured from your audio time and transcript words.';

function clock(sec) { const n = Math.max(0, Math.round(Number(sec) || 0)); const m = Math.floor(n / 60), s = n % 60; return m + ':' + (s < 10 ? '0' : '') + s; }

(async () => {
  let cleanupNeeded = true;
  const cleanup = () => { if (!cleanupNeeded) return; cleanupNeeded = false; try { dbFixture({ cleanup: true }); } catch (e) { console.error('cleanup failed', e.message); } };
  process.on('exit', cleanup);
  try {
    dbFixture({ sessions: SEEDS });

    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
    const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr || 1, mobile: !!mobile });
    const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async (theme, w, h, dpr, mobile) => {
      await viewport(w, h, dpr, mobile);
      await send('Page.navigate', { url: APP + '/?qa=dictation' });
      await waitReady();
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme || 'dark') + ")}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=dictation' });
      await waitReady();
    };
    const panelSnap = () => ev(`(() => {
      const q = s => document.querySelector(s), qa = s => Array.from(document.querySelectorAll(s)), rr = e => e ? e.getBoundingClientRect() : null;
      const panel = q('#dictationPanel'), pr = rr(panel), tr = rr(q('.topbar')), btn = q('#dictationBtn');
      const list = qa('#dlList .dl-item').map(li => ({
        wpm: ((li.querySelector('.dl-item-wpm') || {}).textContent || '').trim(),
        preview: ((li.querySelector('.dl-item-preview') || {}).textContent || '').trim(),
        when: ((li.querySelector('.dl-item-when') || {}).textContent || '').trim(),
        meta: ((li.querySelector('.dl-item-meta') || {}).textContent || '').trim()
      }));
      const bars = qa('#dlChart .dl-bar').map(b => Number(b.getAttribute('data-wpm')));
      const avgLine = q('#dlChart .dl-avg-line');
      return {
        open: !panel.hidden, expanded: btn.getAttribute('aria-expanded'),
        panel: pr ? { t: Math.round(pr.top), b: Math.round(pr.bottom), l: Math.round(pr.left), r: Math.round(pr.right), w: Math.round(pr.width), sw: panel.scrollWidth, cw: panel.clientWidth, sh: panel.scrollHeight, ch: panel.clientHeight } : null,
        topbarB: tr ? Math.round(tr.bottom) : null, vw: innerWidth, vh: innerHeight, docSw: document.documentElement.scrollWidth,
        bg: getComputedStyle(panel).backgroundColor, theme: document.documentElement.dataset.theme,
        latest: q('#dlLatest').textContent, avg: q('#dlAvg').textContent, best: q('#dlBest').textContent,
        latestEmpty: q('#dlLatestWrap').classList.contains('is-empty'), avgEmpty: q('#dlAvgWrap').classList.contains('is-empty'), bestEmpty: q('#dlBestWrap').classList.contains('is-empty'),
        count: q('#dlCount').textContent, meta: q('#dlMeta').textContent,
        list, barCount: bars.length, bars, latestBarClass: (q('#dlChart .dl-bar.is-latest') || {}).getAttribute ? q('#dlChart .dl-bar.is-latest').getAttribute('data-wpm') : null,
        avgLine: !!avgLine, avgY: avgLine ? Number(avgLine.getAttribute('y1')) : null, chartHidden: q('#dlChart').hidden,
        chartLabel: q('#dlChart').getAttribute('aria-label') || '',
        downloadDisabled: q('#dlDownload').disabled,
        emptyHidden: q('#dlEmpty').hidden, emptyHeading: (q('#dlEmpty b') || {}).textContent || '', emptyText: q('#dlEmptyText').textContent,
        loadingHidden: q('#dlLoading').hidden,
        state: window.ZivoDictation ? window.ZivoDictation.state() : null
      };
    })()`);

    await send('Page.enable'); await send('Runtime.enable');

    // ── 1. Dark desktop: open the dictation flight log from the topbar ──
    await load('dark', 1440, 900, 2, false);
    const init = await ev("(() => { const b=document.getElementById('dictationBtn'), p=document.getElementById('dictationPanel'); return {hasBtn:!!b, hasPanel:!!p, panelHidden:p.hidden, expanded:b.getAttribute('aria-expanded'), label:b.getAttribute('aria-label'), panelRole:p.getAttribute('role'), hasApi:!!(window.ZivoDictation && window.ZivoDictation.open && window.ZivoDictation.refresh)}; })()");
    check('topbar exposes a Dictation log button and hidden dialog with the QA API',
      init.hasBtn && init.hasPanel && init.panelHidden === true && init.expanded === 'false' && init.label === 'Dictation speed log' && init.panelRole === 'dialog' && init.hasApi,
      JSON.stringify(init));
    await ev("document.getElementById('dictationBtn').click()");
    await waitFor("!document.getElementById('dictationPanel').hidden && window.ZivoDictation.state().loaded && !window.ZivoDictation.state().loading", 8000);
    await sleep(260);
    const d = await panelSnap();
    await shot('dictation-log-dark');
    check('panel opens under the topbar inside the viewport at 380 px with no horizontal overflow',
      d.open === true && d.expanded === 'true' && d.panel && d.panel.w <= 380 && d.panel.w >= 360 && d.panel.t >= d.topbarB - 1 && d.panel.r <= d.vw - 10 && d.panel.l >= 10 && d.panel.b <= d.vh + 1 && d.panel.sw <= d.panel.cw + 1 && d.docSw <= d.vw + 1 && d.theme === 'dark',
      JSON.stringify({ panel: d.panel, topbarB: d.topbarB, vw: d.vw, vh: d.vh }));
    check('summary shows latest 124, average 132, best 150 and 6 dictations / 1:29 spoken / 195 words',
      d.latest === '124' && d.avg === '132' && d.best === '150' && !d.latestEmpty && !d.avgEmpty && !d.bestEmpty && d.count === '6 total' && /6 dictations/.test(d.meta) && /1:29/.test(d.meta) && /195 words/.test(d.meta),
      JSON.stringify({ latest: d.latest, avg: d.avg, best: d.best, count: d.count, meta: d.meta }));
    check('trend chart draws 6 chronological bars, highlights the latest bar and marks the average line',
      d.chartHidden === false && d.barCount === 6 && JSON.stringify(d.bars) === JSON.stringify([112, 128, 141, 135, 150, 124]) && d.latestBarClass === '124' && d.avgLine === true && d.avgY != null && /Latest 124 words per minute/.test(d.chartLabel) && /average 132/.test(d.chartLabel) && /best 150/.test(d.chartLabel),
      JSON.stringify({ bars: d.bars, latestBar: d.latestBarClass, avgY: d.avgY, label: d.chartLabel }));
    check('recent list shows newest first with preview, timestamp, words and audio seconds',
      d.list.length === 6 && d.list[0].wpm === '124wpm' && d.list[0].preview.includes('Latest seeded dictation, about the orbit of Mars.') && /^Today /.test(d.list[0].when) && /31 words/.test(d.list[0].meta) && /15 s spoken/.test(d.list[0].meta) && d.list[5].wpm === '112wpm' && /^(?:Yesterday|(?:[A-Z][a-z]{2} \d|\d{1,2} [A-Z][a-z]{2}))/.test(d.list[5].when) && !/^Today /.test(d.list[5].when) && d.downloadDisabled === false && d.emptyHidden === true,
      JSON.stringify({ first: d.list[0], last: d.list[5] }));
    check('dark panel uses obsidian surfaces and Tide-blue accents',
      d.bg === 'rgb(20, 22, 29)' && d.state && d.state.entries.length === 6 && d.state.summary.count === 6,
      JSON.stringify({ bg: d.bg, summary: d.state && d.state.summary }));

    // CSV download: capture the Blob and the anchor without leaving a file behind.
    const csv = await ev("(async () => { window.__origCreate = URL.createObjectURL; window.__origClick = HTMLAnchorElement.prototype.click; let blob = null, anchor = null; URL.createObjectURL = function(b){ blob = b; return 'blob:qa-dict'; }; HTMLAnchorElement.prototype.click = function(){ anchor = { download: this.download, href: this.href }; }; document.getElementById('dlDownload').click(); const text = blob ? await blob.text() : ''; const out = { anchor, text, apiCsv: window.ZivoDictation.csv(), toast: document.getElementById('toast').textContent, type: blob ? blob.type : '' }; URL.createObjectURL = window.__origCreate; HTMLAnchorElement.prototype.click = window.__origClick; return out; })()");
    const csvLines = (csv.text || '').trim().split(/\r?\n/);
    check('Download CSV exports a dated zivo-dictation-speed file with header, 6 rows and quoted previews',
      csv.anchor && /^zivo-dictation-speed-\d{4}-\d{2}-\d{2}-\d{4}\.csv$/.test(csv.anchor.download) && csv.anchor.href === 'blob:qa-dict' && /text\/csv/.test(csv.type) && csvLines.length === 7 &&
      csvLines[0] === 'created_at,wpm,words,audio_sec,finish_sec,session_id,preview' && /124,31,15,0\.06,qa-dict-6,"Latest seeded dictation, about the orbit of Mars\."/.test(csvLines[1]) && /112,28,15,0\.08,qa-dict-1,/.test(csvLines[6]) &&
      csv.apiCsv === csv.text && /downloaded/i.test(csv.toast),
      JSON.stringify({ anchor: csv.anchor, lines: csvLines.length, firstRow: (csvLines[1] || '').slice(0, 120), type: csv.type, toast: csv.toast }));

    // Escape closes and returns focus; outside pointerdown closes; opening the theme menu closes the log.
    await ev("document.getElementById('dictationPanel').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))");
    await sleep(120);
    const esc = await ev("(() => { const p=document.getElementById('dictationPanel'), b=document.getElementById('dictationBtn'); return {hidden:p.hidden, expanded:b.getAttribute('aria-expanded'), focused:document.activeElement===b}; })()");
    check('Escape closes the dictation panel and returns focus to the topbar button',
      esc.hidden === true && esc.expanded === 'false' && esc.focused === true, JSON.stringify(esc));
    await ev("document.getElementById('dictationBtn').click()"); await sleep(150);
    await ev("document.querySelector('.thread').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))"); await sleep(120);
    const outside = await ev("document.getElementById('dictationPanel').hidden");
    check('clicking outside the dictation panel closes it', outside === true, 'hidden=' + outside);
    await ev("document.getElementById('dictationBtn').click()"); await sleep(150);
    await ev("document.getElementById('themeBtn').click()"); await sleep(160);
    const mutual = await ev("(() => ({ logHidden: document.getElementById('dictationPanel').hidden, themeOpen: !document.getElementById('themeMenu').hidden }))()");
    check('opening the appearance menu closes the dictation log (mutually exclusive popovers)', mutual.logHidden === true && mutual.themeOpen === true, JSON.stringify(mutual));

    // ── 2. Light desktop panel ──
    await ev("document.querySelector('.theme-option[data-theme-pref=\"light\"]').click()"); await sleep(650);
    await ev("document.getElementById('dictationBtn').click()");
    await waitFor("!document.getElementById('dictationPanel').hidden && window.ZivoDictation.state().loaded && !window.ZivoDictation.state().loading", 5000);
    await sleep(250);
    const l = await panelSnap();
    await shot('dictation-log-light');
    check('light theme renders the paper panel with the same stats, 6 bars and inside-viewport fit',
      l.theme === 'light' && l.bg === 'rgb(255, 255, 255)' && l.latest === '124' && l.avg === '132' && l.best === '150' && l.barCount === 6 && l.panel.t >= l.topbarB - 1 && l.panel.r <= l.vw - 10 && l.docSw <= l.vw + 1,
      JSON.stringify({ theme: l.theme, bg: l.bg, panel: l.panel, latest: l.latest }));
    await ev("document.getElementById('dictationClose').click()"); await sleep(120);

    // ── 3. Mobile panel (390 x 844, dark) ──
    await load('dark', 390, 844, 2, true);
    await ev("document.getElementById('dictationBtn').click()");
    await waitFor("!document.getElementById('dictationPanel').hidden && window.ZivoDictation.state().loaded && !window.ZivoDictation.state().loading", 6000);
    await sleep(250);
    const m = await panelSnap();
    await shot('dictation-log-mobile');
    check('mobile 390 px panel fits inside the viewport with a scrollable body, no horizontal overflow and full stats',
      m.open === true && m.panel && m.panel.l >= 0 && m.panel.r <= m.vw && m.panel.t >= m.topbarB - 1 && m.panel.b <= m.vh + 1 && m.panel.sw <= m.panel.cw + 1 && m.docSw <= m.vw + 1 && m.latest === '124' && m.list.length === 6 && m.barCount === 6 && m.downloadDisabled === false,
      JSON.stringify({ panel: m.panel, topbarB: m.topbarB, vw: m.vw, vh: m.vh, docSw: m.docSw }));
    await ev("document.getElementById('dictationClose').click()"); await sleep(100);

    // ── 4. Empty state + recovery ──
    await load('dark', 1440, 900, 2, false);
    await ev("(() => { window.__origFetchDict = window.fetch; window.fetch = function(u, o){ if (String(u).indexOf('/api/dictation') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, entries: [], summary: { count: 0, avg_wpm: 0, best_wpm: 0, latest_wpm: 0, total_words: 0, total_audio_sec: 0 } }), { status: 200, headers: { 'Content-Type': 'application/json' } })); return window.__origFetchDict.apply(this, arguments); }; })()");
    await ev("document.getElementById('dictationBtn').click()");
    await waitFor("!document.getElementById('dictationPanel').hidden && window.ZivoDictation.state().loaded && !window.ZivoDictation.state().loading", 6000);
    await sleep(200);
    const e = await panelSnap();
    check('empty log shows calm empty state, "-" stats, hidden chart and disabled download',
      e.emptyHidden === false && e.emptyHeading === 'No dictations yet' && /Tap the orb and speak/.test(e.emptyText) && e.latest === '-' && e.avg === '-' && e.best === '-' && e.latestEmpty && e.avgEmpty && e.bestEmpty && e.chartHidden === true && e.barCount === 0 && e.list.length === 0 && e.downloadDisabled === true && e.count === '' && e.meta === '',
      JSON.stringify({ latest: e.latest, emptyHidden: e.emptyHidden, heading: e.emptyHeading, emptyText: e.emptyText, avgEmpty: e.avgEmpty, bestEmpty: e.bestEmpty, chartHidden: e.chartHidden, bars: e.barCount, disabled: e.downloadDisabled, count: e.count, meta: e.meta }));
    await ev("window.fetch = window.__origFetchDict; true");
    await ev("window.ZivoDictation.refresh()");
    await waitFor("window.ZivoDictation.state().loaded && !window.ZivoDictation.state().loading && window.ZivoDictation.state().entries.length === 6", 6000);
    await sleep(200);
    const rec = await panelSnap();
    check('log recovers to 6 seeded entries after a refresh',
      rec.latest === '124' && rec.list.length === 6 && rec.barCount === 6 && rec.downloadDisabled === false && rec.emptyHidden === true,
      JSON.stringify({ latest: rec.latest, list: rec.list.length, bars: rec.barCount }));
    await ev("document.getElementById('dictationClose').click()"); await sleep(100);

    // ── 5. History rehydration paints the speed meta outside the user bubble ──
    await ev("openHistorySession('qa-dict-6')");
    const histReady = await waitFor("!!document.querySelector('#thread .msg.user .dictation-meta')", 6000);
    await sleep(250);
    const hd = await ev("(() => { const row=document.querySelector('#thread .msg.user'), bubble=row?row.querySelector('.bubble'):null, meta=row?row.querySelector('.dictation-meta'):null, actions=meta?meta.parentElement:null, br=bubble?bubble.getBoundingClientRect():null, mr=meta?meta.getBoundingClientRect():null, ar=actions?actions.getBoundingClientRect():null; return {text: bubble?bubble.textContent:'', meta: meta?meta.textContent:'', live: meta?meta.classList.contains('is-live'):null, inActions: !!(meta && actions && actions.classList.contains('user-actions') && actions.parentElement===row), hasEdit: !!row.querySelector('.user-edit-btn'), inBubble: !!(bubble && bubble.querySelector('.dictation-meta')), metaText: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', wpm: row?row.dataset.wpm:null, rects: br&&mr&&ar?{bubbleB:Math.round(br.bottom), metaT:Math.round(mr.top), bubbleR:Math.round(br.right), actionsR:Math.round(ar.right)}:null}; })()");
    check('history chat rehydrates the dictation meta under the user bubble with 124 wpm / 31 words / 0:15 and an Edit button',
      histReady && !/wpm/.test(hd.text) && hd.metaText === '124 wpm · 31 words · 0:15' && hd.live === false && hd.inActions === true && hd.hasEdit === true && hd.inBubble === false && hd.wpm === '124' && hd.rects && hd.rects.metaT >= hd.rects.bubbleB && Math.abs(hd.rects.actionsR - hd.rects.bubbleR) <= 8,
      JSON.stringify(hd));
    await ev("newChat(); true"); await sleep(250);

    // ── 6. Live dictation with the real streaming endpoints and a mocked /api/chat ──
    await ev(`(() => {
      window.__dictQA = { chats: [], resolve: null };
      window.__origFetchLive = window.fetch;
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u === '/api/chat') {
          const body = JSON.parse((opts && opts.body) || '{}');
          window.__dictQA.chats.push(body);
          return new Promise(resolve => {
            window.__dictQA.resolve = () => resolve(new Response(JSON.stringify({ ok: true, session_id: body.session_id || 'qa-dict-live', transcript: body.text || '', reply: ${JSON.stringify(REPLY)}, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'maximum reasoning (quality-first)', llm_runner: 'pi', timings: {}, dictation: body.dictation || null, user_message_id: 880001, assistant_message_id: 880002 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
          });
        }
        return window.__origFetchLive.apply(this, arguments);
      };
    })()`);
    await ev("document.getElementById('waveBtn').click()");
    const listening = await waitFor("state === 'listening' && !!document.getElementById('liveMsg') && !!document.querySelector('#liveMsg .dictation-meta.is-live')", 6000);
    await sleep(300);
    const wait0 = await ev("(() => { const row=document.getElementById('liveMsg'), meta=row?row.querySelector('.dictation-meta'):null; return {meta: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', bubble: row?row.querySelector('.bubble').textContent:''}; })()");
    check('listening opens a live speed meta sibling on the live bubble: timer starts, no WPM yet, not inside bubble text',
      listening && /^0:0[0-2]$/.test(wait0.meta) && wait0.bubble.length < 10 && !/wpm/.test(wait0.bubble),
      JSON.stringify(wait0));
    const liveReady = await waitFor("(() => { const w=document.querySelector('#liveMsg .dictation-meta .dm-wpm'); return !!(w && !w.hidden && /^[0-9]+ wpm$/.test(w.textContent.trim())); })()", 9000);
    const live1 = await ev("(() => { const row=document.getElementById('liveMsg'); const meta=row.querySelector('.dictation-meta.is-live'); const actions=meta.parentElement; const bubble=row.querySelector('.bubble'); const wpm=meta.querySelector('.dm-wpm'), time=meta.querySelector('.dm-time'), dot=meta.querySelector('.dm-dot'); const mr=meta.getBoundingClientRect(), br=bubble.getBoundingClientRect(), ar=actions.getBoundingClientRect(); return {wpm: wpm.textContent.trim(), wpmHidden: wpm.hidden, time: time.textContent, dot: getComputedStyle(dot).display, bubbleText: bubble.textContent, committed: (row.querySelector('.live-committed')||{}).textContent||'', inActions: !!(actions && actions.classList.contains('user-actions') && actions.parentElement===row), inBubble: !!(bubble.querySelector('.dictation-meta')), metaText: Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '), rects: {bubbleB:Math.round(br.bottom), metaT:Math.round(mr.top), bubbleR:Math.round(br.right), actionsR:Math.round(ar.right)}, color: getComputedStyle(wpm.querySelector('b')).color}; })()");
    await sleep(750);
    const live2 = await ev("(() => { const meta=document.querySelector('#liveMsg .dictation-meta'); const wpm=meta.querySelector('.dm-wpm'); return {wpm: wpm.hidden ? '' : wpm.textContent.trim(), time: meta.querySelector('.dm-time').textContent, bubbleText: document.querySelector('#liveMsg .bubble').textContent}; })()");
    const liveWpmNums = [live1.wpm, live2.wpm].filter(Boolean).map(s => parseInt(s, 10));
    const sec1 = live1.time.split(':').reduce((a, b) => a * 60 + Number(b), 0), sec2 = live2.time.split(':').reduce((a, b) => a * 60 + Number(b), 0);
    check('live dictation shows a rolling WPM reading and advancing audio timer under the glass bubble',
      liveReady && live1.wpmHidden === false && /^[0-9]+ wpm$/.test(live1.wpm) && live1.inActions === true && live1.inBubble === false && !/wpm/.test(live1.bubbleText) && live1.dot !== 'none' && live1.rects.metaT >= live1.rects.bubbleB && Math.abs(live1.rects.actionsR - live1.rects.bubbleR) <= 8 && sec2 > sec1 && liveWpmNums.length >= 1 && liveWpmNums.every(n => n >= 50 && n <= 300),
      JSON.stringify({ wpm1: live1.wpm, wpm2: live2.wpm, time1: live1.time, time2: live2.time, metaText: live1.metaText, rects: live1.rects, bubble: live1.bubbleText.slice(0, 60) }));
    await shot('dictation-live-dark');

    await ev("document.getElementById('waveBtn').click()");
    const sent = await waitFor("window.__dictQA.chats.length === 1", 8000);
    await sleep(300);
    const chatReq = sent ? await ev("window.__dictQA.chats[0]") : null;
    const fin = await ev("(() => { const row=document.querySelector('#thread .msg.user:not(.live-msg)'); const bubble=row?row.querySelector('.bubble'):null; const meta=row?row.querySelector('.dictation-meta'):null; const actions=meta?meta.parentElement:null; const mr=meta?meta.getBoundingClientRect():null, br=bubble?bubble.getBoundingClientRect():null, ar=actions?actions.getBoundingClientRect():null; return {state, bubbleText: bubble?bubble.textContent:'', metaText: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', live: meta?meta.classList.contains('is-live'):null, dot: meta?getComputedStyle(meta.querySelector('.dm-dot')).display:null, inBubble: !!(bubble && bubble.querySelector('.dictation-meta')), inActions: !!(meta && actions && actions.classList.contains('user-actions') && actions.parentElement===row), wpmData: row?row.dataset.wpm:null, rects: br&&mr&&ar?{bubbleB:Math.round(br.bottom), metaT:Math.round(mr.top), bubbleR:Math.round(br.right), actionsR:Math.round(ar.right)}:null}; })()");
    const dic = chatReq && chatReq.dictation;
    const expectedMeta = dic ? (dic.wpm + ' wpm · ' + dic.words + (dic.words === 1 ? ' word' : ' words') + ' · ' + clock(dic.audio_sec)) : '';
    check('stop sends {wpm, words, audio_sec, finish_sec} to /api/chat with the finalized spoken turn',
      sent && chatReq && chatReq.voice === true && typeof chatReq.text === 'string' && /final year computer science/i.test(chatReq.text) && dic && Number.isInteger(dic.wpm) && dic.wpm > 60 && dic.wpm < 260 && Number.isInteger(dic.words) && dic.words >= 5 && dic.audio_sec > 2.5 && dic.audio_sec < 60 && dic.finish_sec >= 0 && dic.finish_sec < 5,
      JSON.stringify({ dictation: dic, text: chatReq && chatReq.text && chatReq.text.slice(0, 70) }));
    check('committed user bubble shows the final speed meta (no live dot) outside the bubble text, matching the /api/chat stats',
      fin.state === 'thinking' && fin.live === false && fin.dot === 'none' && fin.inBubble === false && fin.inActions === true && fin.wpmData === String(dic.wpm) && fin.metaText === expectedMeta && fin.bubbleText === chatReq.text && !/wpm/.test(fin.bubbleText) && fin.rects && fin.rects.metaT >= fin.rects.bubbleB && Math.abs(fin.rects.actionsR - fin.rects.bubbleR) <= 8,
      JSON.stringify({ metaText: fin.metaText, expected: expectedMeta, bubble: fin.bubbleText.slice(0, 60), rects: fin.rects }));
    await shot('dictation-committed-dark');
    await ev("window.__dictQA.resolve && window.__dictQA.resolve()");
    const answered = await waitFor("state === 'idle' && document.querySelectorAll('.msg.ai .ai-text').length === 1", 5000);
    await sleep(300);
    const after = await ev("(() => { const row=document.querySelector('#thread .msg.user:not(.live-msg)'); const meta=row?row.querySelector('.dictation-meta'):null; const eb=row?row.querySelector('.user-edit-btn'):null; return {metaText: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', hasEdit: !!eb, editEnabled: !!(eb && !eb.disabled), ai: document.querySelectorAll('.msg.ai .ai-text').length, msgs: document.querySelectorAll('.msg').length, metaInside: !!document.querySelector('.msg.ai .dictation-meta')}; })()");
    check('reply renders, the dictation speed meta persists on the spoken user turn only, and Edit is enabled',
      answered && after.metaText === expectedMeta && after.hasEdit === true && after.editEnabled === true && after.ai === 1 && after.msgs === 2 && after.metaInside === false,
      JSON.stringify(after));

    check('no uncaught page exceptions or console errors across dictation QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nDICTATION SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); cleanup(); process.exit(fail ? 1 : 0);
  } catch (e) {
    cleanup();
    console.error('DICTATION QA FATAL', e);
    process.exit(2);
  }
})();
