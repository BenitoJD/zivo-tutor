#!/usr/bin/env node
/* Auto-compaction trace QA. Uses a deterministic mocked /api/chat + /api/progress transport:
 *   - the live trace shows a Compacting chat history phase with its own placeholder before lines;
 *   - compaction progress lines stream in, then the phase returns to Thinking it through;
 *   - the finished reply replaces the trace; the answer stays free of compaction chatter;
 *   - light 390 px layout fits the compacting phase label without overflow; zero console errors.
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_compaction_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

const LINE_START = 'The chat is getting long. Compacting earlier turns into a short memory summary.';
const LINE_END = 'Compacted earlier turns: 150,000 to 32,000 tokens. Continuing with the summary.';
const LINE_THINK = 'Now I can answer with the earlier facts in mind.';
const REPLY = 'Earlier you asked me to remember PLATYPUS-8842, and I still have it. Here is the short answer you wanted.';
const MOCK_CHAT = { ok: true, reply: REPLY, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, audio_b64: null, reasoning_effort: 'max', assistant_message_id: 901, user_message_id: 900, session_title: 'Continue our long chat', sources: [], blocks: [], tools_used: [], compactions: [{ reason: 'threshold', ok: true, aborted: false, will_retry: false, tokens_before: 150000, tokens_after: 32000, saved_tokens: 118000, summary_chars: 2400, elapsed: 4.2 }] };

(async () => {
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async () => { await send('Page.navigate', { url: APP + '/?qa=compact' }); await waitReady(); };
    const waitFor = async (expr, ms = 5000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const viewport = (width, height, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile });

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 2);
    await load();
    await ev("localStorage.setItem('zivo-theme','dark')");
    await load();

    await ev("(() => { window.__origFetch = window.fetch; window.__trace = { phase: 'starting', thinking: '' }; window.__resolveChat = null; window.fetch = function(url, opts){ const u = String(url); if (u.indexOf('/api/progress') === 0) { const t = window.__trace; return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-compact', phase: t.phase, thinking: t.thinking, thinking_chars: t.thinking.length, answer_chars: t.phase === 'writing' ? 240 : 0, events: 6, elapsed: 2.4, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } if (u === '/api/chat') { return new Promise(resolve => { window.__resolveChat = () => resolve(new Response(JSON.stringify(" + JSON.stringify(MOCK_CHAT) + "), { status: 200, headers: { 'Content-Type': 'application/json' } })); }); } return window.__origFetch.apply(this, arguments); }; })()");
    const setTrace = (phase, thinking) => ev("(() => { window.__trace = { phase: " + JSON.stringify(phase) + ", thinking: " + JSON.stringify(thinking) + " }; return true; })()");
    const snap = async () => ev("(() => { const row = document.querySelector('.msg.ai.is-working'); if (!row) return { gone: true, state, ai: [...document.querySelectorAll('#thread .msg.ai:not(.is-working) .ai-text')].map(e => e.textContent) }; const stream = row.querySelector('.work-stream'), trace = row.querySelector('.work-trace'), panel = row.querySelector('.work-panel'), ph = row.querySelector('.work-phase'); return { phase: row.dataset.phase, phaseText: ph.textContent, phaseW: Math.round(ph.getBoundingClientRect().width), phaseClipped: ph.scrollWidth > ph.clientWidth + 1, stream: stream.textContent, empty: panel.classList.contains('is-empty'), title: row.querySelector('.work-title').textContent, traceH: trace.clientHeight, panelH: Math.round(panel.getBoundingClientRect().height), whiteSpace: getComputedStyle(stream).whiteSpace, mask: getComputedStyle(trace).maskImage || getComputedStyle(trace).webkitMaskImage || 'none', state, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");

    await ev("(() => { const i=document.getElementById('input'); i.value='Continue our long chat and remind me of the code word.'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const started = await waitFor("!!document.querySelector('.msg.ai.is-working')", 2500);
    await setTrace('compacting', '');
    const sawEmpty = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase==='compacting' && r.querySelector('.work-stream').textContent.indexOf('Summarizing earlier turns so the conversation fits the model context') !== -1; })()", 3000);
    const c0 = await snap(); await shot('compaction-waiting-dark');
    check('compacting phase shows its own label and placeholder before the first compaction line arrives',
      started && sawEmpty && c0.phase === 'compacting' && c0.phaseText === 'Compacting chat history' && c0.empty === true && /Summarizing earlier turns so the conversation fits the model context/.test(c0.stream) && c0.title === 'Thinking' && c0.state === 'thinking',
      JSON.stringify({ phase: c0.phase, phaseText: c0.phaseText, empty: c0.empty, stream: c0.stream }));
    await ev("document.querySelector('.msg.ai.is-working .work-head').click(); true"); await sleep(80);

    await setTrace('compacting', LINE_START);
    const sawStart = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.querySelector('.work-stream').textContent.indexOf('Compacting earlier turns into a short memory summary') !== -1; })()", 3000);
    await sleep(620);
    const c1 = await snap(); await shot('compaction-trace-dark');
    check('compaction progress lines stream into the same glass trace while the phase stays Compacting chat history',
      sawStart && c1.phase === 'compacting' && c1.phaseText === 'Compacting chat history' && c1.empty === false && c1.whiteSpace === 'pre-wrap' && c1.stream === LINE_START && c1.traceH >= 100 && c1.panelH >= 140,
      JSON.stringify({ phase: c1.phase, phaseText: c1.phaseText, empty: c1.empty, whiteSpace: c1.whiteSpace, traceH: c1.traceH, panelH: c1.panelH }));

    await setTrace('thinking', LINE_START + '\n\n' + LINE_END + '\n\n' + LINE_THINK);
    const back = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase==='thinking' && r.querySelector('.work-stream').textContent.indexOf('Continuing with the summary') !== -1; })()", 3000);
    const c2 = await snap();
    check('after compaction finishes the phase returns to Thinking it through and keeps both compaction lines in order',
      back && c2.phase === 'thinking' && c2.phaseText === 'Thinking it through' && c2.stream.indexOf(LINE_START) === 0 && c2.stream.indexOf(LINE_START + '\n\n' + LINE_END + '\n\n' + LINE_THINK) !== -1 && c2.empty === false,
      JSON.stringify({ phase: c2.phase, phaseText: c2.phaseText, tail: c2.stream.slice(-120) }));

    await setTrace('writing', LINE_START + '\n\n' + LINE_END + '\n\n' + LINE_THINK);
    await sleep(160);
    const writing = await snap();
    await ev('window.__resolveChat && window.__resolveChat()');
    const done = await waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working) .ai-text') && !document.querySelector('.msg.ai.is-working')", 5000);
    await sleep(220);
    const final = await snap();
    check('the finished reply replaces the compaction trace and the answer stays free of compaction chatter',
      done && writing.phase === 'writing' && final.gone === true && final.state === 'idle' && final.ai.length === 1 && final.ai[0] === REPLY && !/compact|summary|tokens/i.test(final.ai[0]),
      JSON.stringify({ ai: final.ai, state: final.state }));

    // Light 390 px: the compacting phase label and placeholder fit without overflow.
    await viewport(390, 844, true, 2);
    await send('Page.navigate', { url: APP + '/?qa=compact-mobile' }); await waitReady();
    await ev("localStorage.setItem('zivo-theme','light')");
    await send('Page.navigate', { url: APP + '/?qa=compact-mobile2' }); await waitReady();
    await ev("(() => { window.__origFetch = window.fetch; window.__trace = { phase: 'compacting', thinking: '' }; window.fetch = function(url, opts){ const u = String(url); if (u.indexOf('/api/progress') === 0) { const t = window.__trace; return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-compact-m', phase: t.phase, thinking: t.thinking, thinking_chars: 0, answer_chars: 0, events: 2, elapsed: 0.6, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } if (u === '/api/chat') { return new Promise(() => {}); } return window.__origFetch.apply(this, arguments); }; })()");
    await ev("(() => { const i=document.getElementById('input'); i.value='Continue our long chat.'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const mobileOk = await waitFor("(() => { const r=document.querySelector('.msg.ai.is-working'); return !!r && r.dataset.phase==='compacting' && r.querySelector('.work-phase').textContent==='Compacting chat history'; })()", 3000);
    await sleep(180);
    const m = await snap(); await shot('compaction-light-mobile');
    check('light 390 px: the compacting phase label and placeholder fit inside the trace card without overflow',
      mobileOk && m && m.phase === 'compacting' && m.phaseText === 'Compacting chat history' && m.empty === true && m.sw <= 390 && m.vw === 390 && m.phaseClipped === false && m.traceH <= 60 && /Summarizing earlier turns/.test(m.stream),
      JSON.stringify({ phase: m && m.phase, phaseText: m && m.phaseText, clipped: m && m.phaseClipped, sw: m && m.sw, vw: m && m.vw, empty: m && m.empty }));

    check('no uncaught page exceptions or console errors across compaction QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nCOMPACTION SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('COMPACTION QA FATAL', e);
    process.exit(2);
  }
})();
