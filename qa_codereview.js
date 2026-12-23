#!/usr/bin/env node
/* Code review QA: interactive Spot the bug block in chat.
 * Part A mocks /api/chat and /api/code_review to verify reveal gating, rendering, tap-to-mark
 * selection, keyboard focus, explanation gating, wrong/extra/partial feedback, solved/revealed
 * states, API payloads and Copy/Download export content.
 * Part B seeds qa-codereview-* Postgres rows (cleaned afterwards) and drives the real
 * /api/code_review endpoint: wrong -> reload -> solved, multi-line missing -> solved, reveal,
 * history hydration, lock protection, flat Light/Dark surfaces and XSS safety.
 * Part C checks 280 px dark fold and 390 px light mobile layouts and interactions.
 * Requires Zivo on ZIVO_URL (default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_codereview_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }

const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, sys, os
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db
spec = json.loads(sys.argv[1])
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-codereview-%'")
if not spec.get('cleanup'):
    for s in spec['sessions']:
        for t in s['turns']:
            history_db.save_turn(s['id'], t['user'], t['reply'], blocks=t.get('blocks'), reasoning_effort='max', llm_runner='pi', usage={'totalTokens': 12})
`;
const dbFixture = spec => execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });

const SINGLE = {
  type: 'codereview', title: 'Find the off-by-one bug', language: 'Python',
  prompt: 'This function should return the last item in the list. It crashes on every call. Find the buggy line.',
  code: 'def last_item(items):\n    return items[len(items)]',
  line: 2, line_end: 2,
  explanation: 'A list of length n has valid indexes 0 through n-1, so items[len(items)] reads one slot past the end and raises IndexError.',
  hint: 'Which indexes exist for a list of length n?',
  fix: 'return items[len(items) - 1]'
};
const MULTI = {
  type: 'codereview', title: 'Two-line bug', language: 'JavaScript',
  prompt: 'This function should return the last element. Find both buggy lines.',
  code: 'function lastItem(items) {\n  const i = items.length;\n  return items[i];\n}',
  line: 2, line_end: 3,
  explanation: 'The last valid index is items.length - 1, so assigning i = items.length and reading items[i] goes one past the end.',
  hint: 'Walk through a two-element list: which indexes exist?',
  fix: 'const i = items.length - 1;'
};
const REVEAL = {
  type: 'codereview', title: 'SQL filter bug', language: 'SQL',
  prompt: 'This query should return active users older than 18 or admins. Find the buggy line.',
  code: "SELECT name\nFROM users\nWHERE active = TRUE\nAND age > 18 OR role = 'admin';",
  line: 4, line_end: 4,
  explanation: 'AND binds tighter than OR, so the role = admin branch also returns inactive or underage admins. Wrap the OR in parentheses.',
  hint: 'Check the operator precedence in the WHERE clause.',
  fix: "WHERE active = TRUE\n  AND (age > 18 OR role = 'admin');"
};
const WIDE = {
  type: 'codereview', title: 'Long-line review', language: 'JavaScript',
  prompt: 'This helper should return active item labels in their original case. Find the buggy line.',
  code: 'function activeLabels(items) {\n  return items\n    .filter(item => item.active)\n    .map(item => item.name.trim().toLowerCase());\n}',
  line: 4, line_end: 4,
  explanation: 'The function should keep the original label case, so toLowerCase changes the data. Remove toLowerCase() from the map.',
  hint: 'Compare the returned text with the original item names.',
  fix: '.map(item => item.name.trim());'
};

const RUN = 'qa-codereview-' + Date.now().toString(36);
const RUN_M = RUN + '-mobile';
const SEED_REPLY = 'Try these code reviews. Mark the lines you think are wrong, then explain why.';
dbFixture({ sessions: [
  { id: RUN, turns: [{ user: 'Can I practice reading code?', reply: SEED_REPLY, blocks: [SINGLE, MULTI, REVEAL] }] },
  { id: RUN_M, turns: [{ user: 'Give me a long-line code review.', reply: 'Try this code review.', blocks: [WIDE, REVEAL] }] }
] });

(async () => {
  let cleaned = false;
  const cleanup = () => { if (cleaned) return; cleaned = true; try { dbFixture({ cleanup: true }); } catch (e) { console.log('cleanup warning: ' + e.message); } };
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
    const waitReady = async () => { for (let k = 0; k < 110; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(600); };
    let loadSeq = 0;
    const load = async hash => { loadSeq++; await send('Page.navigate', { url: APP + '/?qa=cr' + loadSeq + (hash || '') }); await waitReady(); };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const setTheme = async theme => { await ev("localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")"); };
    const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const installCapture = async () => ev("(() => { window.__copied = null; window.__downloads = []; try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function(t) { window.__copied = t; return Promise.resolve(); } } }); } catch (e) {} if (!window.__origAnchorClick) { window.__origAnchorClick = HTMLAnchorElement.prototype.click; } HTMLAnchorElement.prototype.click = function() { if (this.download) { window.__downloads.push({ name: this.download, href: this.href }); return; } return window.__origAnchorClick.apply(this, arguments); }; return true; })()");
    const readDownload = async index => ev("(async () => { const d = window.__downloads[" + index + "]; if (!d) return null; const blob = await (await fetch(d.href)).blob(); const html = await blob.text(); return { name: d.name, type: blob.type, size: blob.size, html: html }; })()");
    const apiState = async () => (await (await fetch(APP + '/api/sessions/' + RUN)).json()).messages[1].code_reviews;

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 1);
    await send('Page.navigate', { url: APP + '/' }); await waitReady();
    await setTheme('dark');
    await load();

    // ── Part A: mocked live reply + mocked persistence ─────────────────────
    const MOCK_CHAT = { ok: true, reply: 'Try this code review. See if you can spot the bug.', blocks: [SINGLE, REVEAL], quiz: null, diagram: null, diagram_engine: null, diagram_job: null, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto', assistant_message_id: 9901, user_message_id: 9900, session_title: 'Give me a code review', sources: [], tools_used: [], timings: {} };
    await ev("(() => { window.__origFetch = window.fetch; window.__crCalls = []; window.fetch = function(url, opts) { const u = String(url); if (u.indexOf('/api/progress') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'mock-cr', phase: 'writing', thinking: 'Planning a short bug hunt.', thinking_chars: 26, answer_chars: 60, events: 2, elapsed: 0.3, done: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); if (u === '/api/chat') return Promise.resolve(new Response(JSON.stringify(" + JSON.stringify(MOCK_CHAT) + "), { status: 200, headers: { 'Content-Type': 'application/json' } })); if (u === '/api/code_review') { const b = JSON.parse(opts.body || '{}'); window.__crCalls.push(b); return Promise.resolve(new Response(JSON.stringify({ ok: true, message_id: b.message_id, block_index: b.block_index, state: { marked: b.marked, explanation: b.explanation, status: b.action === 'reveal' ? 'revealed' : (Array.isArray(b.marked) && b.marked.length === 1 && b.marked[0] === 2 && b.block_index === 0 ? 'solved' : 'wrong'), reason: b.action === 'reveal' ? 'revealed' : 'exact', attempts: 1 }, locked: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return window.__origFetch.apply(this, arguments); }; })()");
    await installCapture();
    await ev("(() => { const i=document.getElementById('input'); i.value='Can you give me a short code review?'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const rendered = await waitFor("!document.querySelector('.msg.ai.is-working') && document.querySelectorAll('.lb-codereview-card').length === 2", 5000);
    const gateBefore = await ev("(() => { const wrap=document.querySelector('.study-blocks'); return !!wrap && !wrap.classList.contains('reveal-gate') && getComputedStyle(wrap).visibility !== 'hidden'; })()");
    await ev("(() => { if (activeReveal && activeReveal.complete) activeReveal.complete(); return true; })()");
    await sleep(300);
    const gateAfter = await ev("(() => { const wrap=document.querySelector('.study-blocks'); return !!wrap && !wrap.classList.contains('reveal-gate') && getComputedStyle(wrap).visibility !== 'hidden'; })()");
    check('live reply renders two code review cards immediately and keeps them visible when the reply finishes (visual-first)',
      rendered && gateBefore && gateAfter && await ev("document.querySelectorAll('.msg.ai:not(.is-working) .lb-codereview-card').length") === 2,
      JSON.stringify({ rendered, gateBefore, gateAfter }));

    const card0 = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      const lineBtns = [...card.querySelectorAll('.cr-line')];
      const cs = s => { const el = card.querySelector(s); return el ? getComputedStyle(el) : null; };
      return {
        kicker: card.querySelector('.lb-kicker').textContent, title: card.querySelector('.lb-title').textContent, lang: card.querySelector('.cr-lang').textContent,
        prompt: card.querySelector('.cr-prompt').textContent, lines: lineBtns.length,
        lineNos: lineBtns.map(b => b.querySelector('.cr-line-no').textContent), lineCode: lineBtns.map(b => b.querySelector('.cr-code').textContent),
        lineTags: lineBtns.map(b => b.tagName), ariaPressed: lineBtns.map(b => b.getAttribute('aria-pressed')),
        kw: [...card.querySelectorAll('.cr-line .tok-kw')].map(e => e.textContent), fn: [...card.querySelectorAll('.cr-line .tok-fn')].map(e => e.textContent), bi: [...card.querySelectorAll('.cr-line .tok-bi')].map(e => e.textContent),
        status: card.querySelector('.cr-mark-status').textContent, clearHidden: card.querySelector('.cr-clear').hidden,
        checkDisabled: card.querySelector('.cr-check').disabled, checkText: card.querySelector('.cr-check').textContent, revealDisabled: card.querySelector('.cr-reveal').disabled,
        resultHidden: card.querySelector('.cr-result').hidden, solutionHidden: card.querySelector('.cr-solution').hidden, taDisabled: card.querySelector('.cr-explain').disabled,
        cardBg: getComputedStyle(card).backgroundColor, cardShadow: getComputedStyle(card).boxShadow, cardImg: getComputedStyle(card).backgroundImage,
        panelBg: cs('.cr-code-panel').backgroundColor, panelShadow: cs('.cr-code-panel').boxShadow, panelImg: cs('.cr-code-panel').backgroundImage, panelBorder: cs('.cr-code-panel').borderTopColor,
        taFont: cs('.cr-explain').fontSize, taBg: cs('.cr-explain').backgroundColor, actionDisplay: getComputedStyle(card.querySelector('.cr-actions')).display,
        taId: card.querySelector('.cr-explain').id, labelFor: card.querySelector('.cr-label').getAttribute('for'),
        replyHasMarkers: /\\[\\[STUDY\\]\\]|"type":"codereview"/.test(document.querySelector('.msg.ai:not(.is-working) .ai-text').textContent)
      };
    })()`);
    check('code review card renders flat dark code reader with language, prompt, line numbers, highlighted tokens and accessible line buttons',
      card0.kicker === 'Code review' && card0.title === 'Find the off-by-one bug' && card0.lang === 'Python' && /Find the buggy line/.test(card0.prompt) && card0.lines === 2 && card0.lineNos.join(',') === '1,2' &&
      card0.lineCode[0] === 'def last_item(items):' && card0.lineCode[1].trim() === 'return items[len(items)]' && card0.lineTags.every(t => t === 'BUTTON') && card0.ariaPressed.every(v => v === 'false') &&
      card0.kw.includes('def') && card0.kw.includes('return') && card0.fn.includes('last_item') && card0.bi.includes('len') &&
      card0.cardBg === 'rgb(15, 17, 23)' && card0.cardShadow === 'none' && card0.cardImg === 'none' && card0.panelBg === 'rgb(13, 16, 23)' && card0.panelShadow === 'none' && card0.panelImg === 'none' &&
      card0.taId && card0.labelFor === card0.taId && card0.taFont === '13.5px' && !card0.replyHasMarkers,
      JSON.stringify(card0));
    check('initial controls: Check disabled until a line and explanation are provided, Show answer enabled, result and solution hidden',
      card0.status === 'Tap a line to mark the bug.' && card0.clearHidden === true && card0.checkDisabled === true && card0.checkText === 'Check my review' && card0.revealDisabled === false && card0.resultHidden === true && card0.solutionHidden === true && card0.taDisabled === false,
      JSON.stringify({ status: card0.status, clearHidden: card0.clearHidden, checkDisabled: card0.checkDisabled, resultHidden: card0.resultHidden, solutionHidden: card0.solutionHidden }));

    const selSnap = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      const lines = [...card.querySelectorAll('.cr-line')];
      lines[0].click();
      const a = { marked: [...card.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), status: card.querySelector('.cr-mark-status').textContent, clearHidden: card.querySelector('.cr-clear').hidden, pressed: lines.map(b => b.getAttribute('aria-pressed')), disabled: card.querySelector('.cr-check').disabled };
      lines[1].click();
      const b = { marked: [...card.querySelectorAll('.cr-line.is-marked')].map(x => x.dataset.line), status: card.querySelector('.cr-mark-status').textContent };
      lines[0].click();
      const c = { marked: [...card.querySelectorAll('.cr-line.is-marked')].map(x => x.dataset.line), status: card.querySelector('.cr-mark-status').textContent };
      card.querySelector('.cr-clear').click();
      const d = { marked: [...card.querySelectorAll('.cr-line.is-marked')].length, status: card.querySelector('.cr-mark-status').textContent, clearHidden: card.querySelector('.cr-clear').hidden, checkDisabled: card.querySelector('.cr-check').disabled, focusedLine: document.activeElement && document.activeElement.classList.contains('cr-line') ? document.activeElement.dataset.line : null };
      return { a, b, c, d };
    })()`);
    check('tapping lines toggles marks, updates pressed state and status, Clear resets and returns focus to the first line',
      selSnap.a.marked.join(',') === '1' && selSnap.a.status === 'Marked: line 1.' && selSnap.a.clearHidden === false && selSnap.a.pressed.join(',') === 'true,false' && selSnap.a.disabled === true &&
      selSnap.b.marked.join(',') === '1,2' && selSnap.b.status === 'Marked: lines 1 and 2.' && selSnap.c.marked.join(',') === '2' && selSnap.c.status === 'Marked: line 2.' &&
      selSnap.d.marked === 0 && selSnap.d.status === 'Tap a line to mark the bug.' && selSnap.d.clearHidden === true && selSnap.d.checkDisabled === true && selSnap.d.focusedLine === '1',
      JSON.stringify(selSnap));

    const keys = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      const lines = [...card.querySelectorAll('.cr-line')];
      lines[0].focus(); lines[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
      const down = document.activeElement.dataset.line;
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
      const end = document.activeElement.dataset.line;
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
      const home = document.activeElement.dataset.line;
      document.activeElement.click();
      return { down, end, home, marked: [...card.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), tag: lines[0].tagName };
    })()`);
    check('line list supports ArrowDown, Home and End focus movement and Space/Enter-native button selection',
      keys.down === '2' && keys.end === '2' && keys.home === '1' && keys.marked.join(',') === '1' && keys.tag === 'BUTTON', JSON.stringify(keys));

    const disableSnap = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      const ta = card.querySelector('.cr-explain');
      ta.value = 'x'; ta.dispatchEvent(new Event('input', { bubbles: true }));
      const oneChar = card.querySelector('.cr-check').disabled;
      ta.value = 'It reads past the end of the list.'; ta.dispatchEvent(new Event('input', { bubbles: true }));
      const ready = card.querySelector('.cr-check').disabled;
      return { oneChar, ready, taHeight: ta.style.height };
    })()`);
    check('Check stays disabled for a one-character explanation and enables once the learner explains the bug', disableSnap.oneChar === true && disableSnap.ready === false, JSON.stringify(disableSnap));

    // Wrong mark + wrong feedback + API payload (line 1 is already marked from keyboard check).
    await ev("(() => { const card=document.querySelectorAll('.lb-codereview-card')[0]; card.querySelector('.cr-check').click(); return true; })()");
    await sleep(260);
    const wrong = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      return { marked: [...card.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), resultHidden: card.querySelector('.cr-result').hidden, resultClass: card.querySelector('.cr-result').className, verdict: card.querySelector('.cr-verdict').textContent, feedback: card.querySelector('.cr-feedback-text').textContent, hint: card.querySelector('.cr-hint').textContent, hintHidden: card.querySelector('.cr-hint').hidden, solutionHidden: card.querySelector('.cr-solution').hidden, checkText: card.querySelector('.cr-check').textContent, taDisabled: card.querySelector('.cr-explain').disabled, taValue: card.querySelector('.cr-explain').value, calls: window.__crCalls.slice() };
    })()`);
    const callWrong = wrong.calls[0];
    check('wrong line shows a flat Not quite hint, keeps the mark and explanation editable, and posts the attempt to /api/code_review',
      wrong.marked.join(',') === '1' && wrong.resultHidden === false && wrong.resultClass === 'cr-result' && wrong.verdict === 'Not quite.' && /not where the bug lives/.test(wrong.feedback) && /^Hint: Which indexes exist/.test(wrong.hint) && wrong.hintHidden === false && wrong.solutionHidden === true && wrong.checkText === 'Check again' && wrong.taDisabled === false &&
      callWrong && callWrong.message_id === 9901 && callWrong.block_index === 0 && callWrong.action === 'check' && callWrong.explanation === 'It reads past the end of the list.' && callWrong.marked.join(',') === '1' && typeof callWrong.session_id === 'string' && callWrong.session_id.length > 8,
      JSON.stringify({ wrong, callWrong }));
    await shot('code-review-wrong-dark');

    // Changing the selection clears the stale verdict; solve exactly.
    const solve = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      card.querySelector('.cr-line[data-line=\"1\"]').click();
      const cleared = { resultHidden: card.querySelector('.cr-result').hidden, marked: [...card.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), checkText: card.querySelector('.cr-check').textContent };
      card.querySelector('.cr-line[data-line="2"]').click();
      const ta = card.querySelector('.cr-explain'); ta.value = 'items has length 3, so index 3 is one past the last valid index.'; ta.dispatchEvent(new Event('input', { bubbles: true }));
      card.querySelector('.cr-check').click();
      return cleared;
    })()`);
    await sleep(300);
    const solved = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[0];
      return {
        resultHidden: card.querySelector('.cr-result').hidden, resultClass: card.querySelector('.cr-result').className, verdict: card.querySelector('.cr-verdict').textContent, feedback: card.querySelector('.cr-feedback-text').textContent, hintHidden: card.querySelector('.cr-hint').hidden,
        markStatus: card.querySelector('.cr-mark-status').textContent, markStatusClass: card.querySelector('.cr-mark-status').className,
        correct: [...card.querySelectorAll('.cr-line.is-correct')].map(b => b.dataset.line), marked: card.querySelectorAll('.cr-line.is-marked').length, disabled: [...card.querySelectorAll('.cr-line')].every(b => b.disabled),
        pressed: [...card.querySelectorAll('.cr-line')].map(b => b.getAttribute('aria-pressed')), actionsHidden: card.querySelector('.cr-actions').hidden, taDisabled: card.querySelector('.cr-explain').disabled,
        solutionHidden: card.querySelector('.cr-solution').hidden, your: card.querySelector('.cr-sol-you .cr-sol-text').textContent, yourHidden: card.querySelector('.cr-sol-you').hidden, why: card.querySelector('.cr-sol-why .cr-sol-text').textContent, fix: card.querySelector('.cr-fix-code').textContent, fixHidden: card.querySelector('.cr-sol-fix').hidden,
        calls: window.__crCalls.length, lastCall: window.__crCalls[window.__crCalls.length - 1],
        style: { cardShadow: getComputedStyle(card).boxShadow, resultBg: getComputedStyle(card.querySelector('.cr-result')).backgroundColor, correctBg: getComputedStyle(card.querySelector('.cr-line.is-correct')).backgroundColor, resultShadow: getComputedStyle(card.querySelector('.cr-result')).boxShadow }
      };
    })()`);
    check('changing the mark clears the stale verdict; exact line plus explanation solves with green row, reasons, fix and persistence',
      solve.resultHidden === true && solve.marked.length === 0 && solve.checkText === 'Check again' &&
      solved.resultHidden === false && solved.resultClass === 'cr-result is-good' && solved.verdict === 'Bug found on line 2.' && /Found on try 2/.test(solved.feedback) && solved.hintHidden === true && solved.markStatus === 'Review complete.' && /is-good/.test(solved.markStatusClass) &&
      solved.correct.join(',') === '2' && solved.marked === 0 && solved.disabled === true && solved.pressed.join(',') === 'false,true' && solved.actionsHidden === true && solved.taDisabled === true &&
      solved.solutionHidden === false && solved.yourHidden === false && /items has length 3/.test(solved.your) && /valid indexes 0 through n-1/.test(solved.why) && solved.fix === 'return items[len(items) - 1]' && solved.fixHidden === false &&
      solved.calls === 2 && solved.lastCall.action === 'check' && solved.lastCall.marked.join(',') === '2' && /items has length 3/.test(solved.lastCall.explanation) && solved.style.cardShadow === 'none' && solved.style.resultShadow === 'none' && solved.style.correctBg === 'rgb(19, 43, 29)',
      JSON.stringify(solved));
    await shot('code-review-solved-dark');

    const lockSnap = await ev("(() => { const card=document.querySelectorAll('.lb-codereview-card')[0]; const before=window.__crCalls.length; card.querySelector('.cr-line[data-line=\"1\"]').click(); card.querySelector('.cr-reveal').click(); return {calls: window.__crCalls.length, before, correct: [...card.querySelectorAll('.cr-line.is-correct')].map(b => b.dataset.line), markStatus: card.querySelector('.cr-mark-status').textContent, verdict: card.querySelector('.cr-verdict').textContent}; })()");
    check('solved review is locked: line, reveal and textarea interactions cannot change the verdict or send more requests',
      lockSnap.calls === lockSnap.before && lockSnap.correct.join(',') === '2' && lockSnap.markStatus === 'Review complete.' && lockSnap.verdict === 'Bug found on line 2.', JSON.stringify(lockSnap));

    // Reveal flow on second card (block_index 1).
    await ev("(() => { const card=document.querySelectorAll('.lb-codereview-card')[1]; const ta=card.querySelector('.cr-explain'); ta.value='I am not sure about the WHERE clause.'; ta.dispatchEvent(new Event('input',{bubbles:true})); card.querySelector('.cr-reveal').click(); return true; })()");
    await sleep(300);
    const revealed = await ev(`(() => {
      const card = document.querySelectorAll('.lb-codereview-card')[1];
      const answerLines = [...card.querySelectorAll('.cr-line.is-answer')].map(b => b.dataset.line);
      const res = card.querySelector('.cr-result');
      const fix = card.querySelector('.cr-fix-code');
      const last = window.__crCalls[window.__crCalls.length - 1];
      return { answerLines, marked: card.querySelectorAll('.cr-line.is-marked').length, resultClass: res.className, verdict: card.querySelector('.cr-verdict').textContent, feedback: card.querySelector('.cr-feedback-text').textContent, actionsHidden: card.querySelector('.cr-actions').hidden, taDisabled: card.querySelector('.cr-explain').disabled, disabled: [...card.querySelectorAll('.cr-line')].every(b => b.disabled), press: [...card.querySelectorAll('.cr-line')].map(b => b.getAttribute('aria-pressed')), markStatus: card.querySelector('.cr-mark-status').textContent,
        solutionHidden: card.querySelector('.cr-solution').hidden, why: card.querySelector('.cr-sol-why .cr-sol-text').textContent, fix: fix.textContent, fixHidden: card.querySelector('.cr-sol-fix').hidden, your: card.querySelector('.cr-sol-you .cr-sol-text').textContent, yourHidden: card.querySelector('.cr-sol-you').hidden,
        lastCall: last, resultBg: getComputedStyle(res).backgroundColor, answerBg: getComputedStyle(card.querySelector('.cr-line.is-answer')).backgroundColor };
    })()`);
    check('Show answer reveals the SQL card without marking lines: answer line highlighted, reference explanation and multi-line fix shown, locked and persisted with action reveal on block_index 1',
      revealed.answerLines.join(',') === '4' && revealed.marked === 0 && revealed.resultClass === 'cr-result is-revealed' && revealed.verdict === 'Answer revealed: line 4.' && /Compare the explanation/.test(revealed.feedback) && revealed.actionsHidden === true && revealed.taDisabled === true && revealed.disabled === true && revealed.press.join(',') === 'false,false,false,true' && revealed.markStatus === 'Answer shown.' &&
      revealed.solutionHidden === false && /AND binds tighter than OR/.test(revealed.why) && /WHERE active = TRUE/.test(revealed.fix) && /role = 'admin'/.test(revealed.fix) && revealed.fixHidden === false && revealed.yourHidden === false && revealed.your === 'I am not sure about the WHERE clause.' &&
      revealed.lastCall.action === 'reveal' && revealed.lastCall.block_index === 1 && revealed.lastCall.marked.length === 0 && revealed.lastCall.explanation === 'I am not sure about the WHERE clause.' && revealed.lastCall.message_id === 9901 &&
      revealed.answerBg === 'rgb(19, 43, 29)' && revealed.resultBg === 'rgb(26, 31, 43)',
      JSON.stringify(revealed));
    await shot('code-review-revealed-dark');

    // Copy + Download on the mocked reply.
    await ev("document.querySelector('.msg.ai:not(.is-working) .reply-copy').click()");
    await waitFor("typeof window.__copied === 'string' && window.__copied.length > 100", 2500);
    const copied = await ev('window.__copied');
    await ev("document.querySelector('.msg.ai:not(.is-working) .reply-download').click()");
    await waitFor("window.__downloads.length === 1", 2500);
    const dl = await readDownload(0);
    const exportOk = dl && /class="blk cr-blk"/.test(dl.html) && (dl.html.match(/class="blk cr-blk"/g) || []).length === 2 &&
      /cr-x-line is-bug/.test(dl.html) && /Bug: Line 2\./.test(dl.html) && /Bug: Line 4\./.test(dl.html) && /One fix/.test(dl.html) &&
      /WHERE active = TRUE/.test(dl.html) && !/<script/i.test(dl.html) && !/gradient|box-shadow|backdrop-filter/i.test((dl.html.match(/<style>([\s\S]*?)<\/style>/) || ['', ''])[1]) &&
      /zivo-can-you-give-me-short-code-review-/.test(dl.name) && dl.type.indexOf('text/html') === 0;
    check('Copy and Download include flat code review references: prompt, numbered code, bug line, hint, explanation and fix, with no scripts or gradients',
      copied && /Code review - Find the off-by-one bug \(Python\)/.test(copied) && /def last_item\(items\):/.test(copied) && /Bug: Line 2 - A list of length n/.test(copied) && /Hint: Which indexes exist/.test(copied) && /Fix: return items\[len\(items\) - 1\]/.test(copied) &&
      /Code review - SQL filter bug \(SQL\)/.test(copied) && /Bug: Line 4 - AND binds tighter/.test(copied) && exportOk,
      JSON.stringify({ hasFirst: copied && copied.indexOf('Code review - Find the off-by-one bug') !== -1, hasFix: copied && copied.indexOf('Fix: return items[len(items) - 1]') !== -1, dl: dl && { name: dl.name, size: dl.size, type: dl.type }, exportOk }));

    // ── Part B: real Postgres history + real /api/code_review endpoint ─────
    await setTheme('dark');
    await load('#chat=' + encodeURIComponent(RUN));
    const histReady = await waitFor("document.querySelectorAll('.lb-codereview-card').length === 3", 7000);
    const hist = await ev(`(() => {
      const cards = [...document.querySelectorAll('.lb-codereview-card')];
      return { count: cards.length, titles: cards.map(c => c.querySelector('.lb-title').textContent), langs: cards.map(c => c.querySelector('.cr-lang').textContent), lines: cards.map(c => c.querySelectorAll('.cr-line').length), gate: !!document.querySelector('.study-blocks.reveal-gate'), ids: cards.map(c => c.querySelector('.cr-explain').id), actionsHidden: cards.map(c => c.querySelector('.cr-actions').hidden) };
    })()`);
    check('Postgres history loads three interactive code review cards ungated in order with unique textarea ids',
      histReady && hist.count === 3 && hist.titles.join('|') === 'Find the off-by-one bug|Two-line bug|SQL filter bug' && hist.langs.join(',') === 'Python,JavaScript,SQL' && hist.lines.join(',') === '2,4,4' && !hist.gate && new Set(hist.ids).size === 3 && hist.actionsHidden.every(v => v === false),
      JSON.stringify(hist));

    // Single card wrong attempt persists.
    await ev("(() => { const card=document.querySelectorAll('.lb-codereview-card')[0]; card.querySelector('.cr-line[data-line=\"1\"]').click(); const ta=card.querySelector('.cr-explain'); ta.value='It starts counting at one.'; ta.dispatchEvent(new Event('input',{bubbles:true})); card.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; return !c.querySelector('.cr-result').hidden && c.querySelector('.cr-result').className === 'cr-result'; })()", 3000);
    await sleep(300);
    let dbState = await apiState();
    const wrongDb = dbState && dbState['0'];
    check('real /api/code_review persists the wrong attempt (marked line, explanation, attempts) on the assistant message',
      wrongDb && wrongDb.status === 'wrong' && wrongDb.reason === 'wrong' && wrongDb.attempts === 1 && wrongDb.marked.join(',') === '1' && wrongDb.explanation === 'It starts counting at one.',
      JSON.stringify(wrongDb));

    // Reload restores wrong state.
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.lb-codereview-card').length === 3", 7000); await sleep(200);
    const restoredWrong = await ev(`(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; return { marked: [...c.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), ta: c.querySelector('.cr-explain').value, taDisabled: c.querySelector('.cr-explain').disabled, resultHidden: c.querySelector('.cr-result').hidden, resultClass: c.querySelector('.cr-result').className, verdict: c.querySelector('.cr-verdict').textContent, hint: c.querySelector('.cr-hint').textContent, hintHidden: c.querySelector('.cr-hint').hidden, solutionHidden: c.querySelector('.cr-solution').hidden, checkDisabled: c.querySelector('.cr-check').disabled, checkText: c.querySelector('.cr-check').textContent, actionsHidden: c.querySelector('.cr-actions').hidden }; })()`);
    check('reloading history restores a wrong code review attempt: marked line, explanation, flat hint, Check again enabled and solution still hidden',
      restoredWrong.marked.join(',') === '1' && restoredWrong.ta === 'It starts counting at one.' && restoredWrong.taDisabled === false && restoredWrong.resultHidden === false && restoredWrong.resultClass === 'cr-result' && restoredWrong.verdict === 'Not quite.' && /Which indexes exist/.test(restoredWrong.hint) && restoredWrong.hintHidden === false && restoredWrong.solutionHidden === true && restoredWrong.checkDisabled === false && restoredWrong.checkText === 'Check again' && restoredWrong.actionsHidden === false,
      JSON.stringify(restoredWrong));

    // Retry solve on card 0 through real API.
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; c.querySelector('.cr-line[data-line=\"1\"]').click(); c.querySelector('.cr-line[data-line=\"2\"]').click(); const ta=c.querySelector('.cr-explain'); ta.value='len(items) is one past the last valid index, so it raises IndexError.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; return c.querySelector('.cr-result').classList.contains('is-good'); })()", 3000); await sleep(350);
    dbState = await apiState();
    const solvedDb = dbState && dbState['0'];
    check('retrying with the exact line solves through the real API and stores solved exact with attempts 2 and the corrected explanation',
      solvedDb && solvedDb.status === 'solved' && solvedDb.reason === 'exact' && solvedDb.attempts === 2 && solvedDb.marked.join(',') === '2' && /one past the last valid index/.test(solvedDb.explanation),
      JSON.stringify(solvedDb));

    // Multi-line partial then complete.
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; c.querySelector('.cr-line[data-line=\"2\"]').click(); const ta=c.querySelector('.cr-explain'); ta.value='The index variable is computed wrong.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return !c.querySelector('.cr-result').hidden; })()", 3000); await sleep(300);
    const partial = await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return { verdict: c.querySelector('.cr-verdict').textContent, feedback: c.querySelector('.cr-feedback-text').textContent, hint: c.querySelector('.cr-hint').textContent, marked: [...c.querySelectorAll('.cr-line.is-marked')].map(b => b.dataset.line), solutionHidden: c.querySelector('.cr-solution').hidden, checkText: c.querySelector('.cr-check').textContent }; })()");
    dbState = await apiState();
    const partialDb = dbState && dbState['1'];
    check('multi-line bug with only one buggy line marked gives Almost there missing feedback, hint and a persisted wrong/missing state',
      partial.verdict === 'Almost there.' && /another buggy line is missing/.test(partial.feedback) && /Walk through a two-element list/.test(partial.hint) && partial.marked.join(',') === '2' && partial.solutionHidden === true && partial.checkText === 'Check again' && partialDb && partialDb.status === 'wrong' && partialDb.reason === 'missing' && partialDb.marked.join(',') === '2' && partialDb.attempts === 1,
      JSON.stringify({ partial, partialDb }));
    await shot('code-review-partial-dark');
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; c.querySelector('.cr-line[data-line=\"3\"]').click(); c.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return c.querySelector('.cr-result').classList.contains('is-good'); })()", 3000); await sleep(350);
    dbState = await apiState();
    const multiDb = dbState && dbState['1'];
    const multiSolved = await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return { correct: [...c.querySelectorAll('.cr-line.is-correct')].map(b => b.dataset.line), verdict: c.querySelector('.cr-verdict').textContent, feedback: c.querySelector('.cr-feedback-text').textContent, fix: c.querySelector('.cr-fix-code').textContent, disabled: [...c.querySelectorAll('.cr-line')].every(b => b.disabled) }; })()");
    check('marking both buggy lines solves the multi-line review on try 2 with both lines green and persists solved exact',
      multiSolved.correct.join(',') === '2,3' && multiSolved.verdict === 'Bug found on lines 2-3.' && /Found on try 2/.test(multiSolved.feedback) && multiSolved.fix === 'const i = items.length - 1;' && multiSolved.disabled === true &&
      multiDb && multiDb.status === 'solved' && multiDb.reason === 'exact' && multiDb.attempts === 2 && multiDb.marked.join(',') === '2,3',
      JSON.stringify({ multiSolved, multiDb }));

    // Reload: two solved cards locked + third fresh.
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.lb-codereview-card').length === 3", 7000); await sleep(200);
    const hydrated = await ev(`(() => {
      const cards = [...document.querySelectorAll('.lb-codereview-card')];
      const snap = c => ({ correct: [...c.querySelectorAll('.cr-line.is-correct')].map(b => b.dataset.line), disabled: [...c.querySelectorAll('.cr-line')].every(b => b.disabled), actionsHidden: c.querySelector('.cr-actions').hidden, ta: c.querySelector('.cr-explain').value, taDisabled: c.querySelector('.cr-explain').disabled, resultClass: c.querySelector('.cr-result').className, resultHidden: c.querySelector('.cr-result').hidden, verdict: c.querySelector('.cr-verdict').textContent, solutionHidden: c.querySelector('.cr-solution').hidden, why: c.querySelector('.cr-sol-why .cr-sol-text').textContent, fix: c.querySelector('.cr-fix-code').textContent });
      return { one: snap(cards[0]), multi: snap(cards[1]), fresh: { actionsHidden: cards[2].querySelector('.cr-actions').hidden, taDisabled: cards[2].querySelector('.cr-explain').disabled, checkDisabled: cards[2].querySelector('.cr-check').disabled, disabled: [...cards[2].querySelectorAll('.cr-line')].some(b => b.disabled) } };
    })()`);
    check('deep-link reload hydrates both solved cards locked with their explanations and fixes, while the third review stays fresh',
      hydrated.one.correct.join(',') === '2' && hydrated.one.disabled && hydrated.one.actionsHidden && /one past the last valid index/.test(hydrated.one.ta) && hydrated.one.taDisabled && hydrated.one.resultClass === 'cr-result is-good' && !hydrated.one.resultHidden && hydrated.one.verdict === 'Bug found on line 2.' && !hydrated.one.solutionHidden && /valid indexes 0 through n-1/.test(hydrated.one.why) && hydrated.one.fix === 'return items[len(items) - 1]' &&
      hydrated.multi.correct.join(',') === '2,3' && hydrated.multi.disabled && hydrated.multi.verdict === 'Bug found on lines 2-3.' && /Found on try 2/.test(hydrated.multi.verdict) === false && hydrated.multi.resultClass === 'cr-result is-good' && hydrated.multi.fix === 'const i = items.length - 1;' &&
      hydrated.fresh.actionsHidden === false && hydrated.fresh.taDisabled === false && hydrated.fresh.checkDisabled === true && hydrated.fresh.disabled === false,
      JSON.stringify(hydrated));

    // Reveal third card through real API, then reload.
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[2]; const ta=c.querySelector('.cr-explain'); ta.value='Maybe the WHERE line.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-reveal').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[2]; return c.querySelector('.cr-result').classList.contains('is-revealed'); })()", 3000); await sleep(350);
    dbState = await apiState();
    const revealDb = dbState && dbState['2'];
    check('real Show answer persists revealed state with attempts unchanged, reference explanation and fix, and answer line highlighted',
      revealDb && revealDb.status === 'revealed' && revealDb.reason === 'revealed' && revealDb.attempts === 0 && revealDb.marked.length === 0 && revealDb.explanation === 'Maybe the WHERE line.' &&
      await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[2]; return [...c.querySelectorAll('.cr-line.is-answer')].map(b => b.dataset.line).join(',') === '4' && [...c.querySelectorAll('.cr-line')].every(b => b.disabled) && c.querySelector('.cr-actions').hidden && c.querySelector('.cr-result').className === 'cr-result is-revealed' && /age > 18/.test(c.querySelector('.cr-fix-code').textContent); })()").catch(() => false),
      JSON.stringify(revealDb));
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.lb-codereview-card').length === 3", 7000); await sleep(180);
    const revealReload = await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[2]; return { answer: [...c.querySelectorAll('.cr-line.is-answer')].map(b => b.dataset.line), verdict: c.querySelector('.cr-verdict').textContent, resultClass: c.querySelector('.cr-result').className, ta: c.querySelector('.cr-explain').value, taDisabled: c.querySelector('.cr-explain').disabled, actionsHidden: c.querySelector('.cr-actions').hidden, your: c.querySelector('.cr-sol-you .cr-sol-text').textContent, fix: c.querySelector('.cr-fix-code').textContent, solutionHidden: c.querySelector('.cr-solution').hidden }; })()");
    check('reload restores the revealed review locked with its answer line, explanation, reference fix and the learner note',
      revealReload.answer.join(',') === '4' && revealReload.verdict === 'Answer revealed: line 4.' && revealReload.resultClass === 'cr-result is-revealed' && revealReload.ta === 'Maybe the WHERE line.' && revealReload.taDisabled === true && revealReload.actionsHidden === true && revealReload.your === 'Maybe the WHERE line.' && /AND \(age > 18 OR role = 'admin'\)/.test(revealReload.fix) && revealReload.solutionHidden === false,
      JSON.stringify(revealReload));

    // Direct API lock check.
    const sess = await (await fetch(APP + '/api/sessions/' + RUN)).json();
    const mid = sess.messages[1].id;
    const lockResp = await (await fetch(APP + '/api/code_review', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: RUN, message_id: mid, block_index: 0, marked: [1], explanation: 'try to overwrite', action: 'check' }) })).json();
    check('locked solved state cannot be overwritten through the API (returns existing solved state unchanged)',
      lockResp.ok === true && lockResp.locked === true && lockResp.state.status === 'solved' && lockResp.state.marked.join(',') === '2' && lockResp.state.attempts === 2 && /one past the last valid index/.test(lockResp.state.explanation),
      JSON.stringify(lockResp));

    // Copy + Download from hydrated history (real clipboard capture on fresh wrapper).
    await installCapture();
    await ev("document.querySelector('.msg.ai:not(.is-working) .reply-copy').click()");
    await waitFor("typeof window.__copied === 'string' && window.__copied.length > 100", 2500);
    const hCopied = await ev('window.__copied');
    await ev("document.querySelector('.msg.ai:not(.is-working) .reply-download').click()");
    await waitFor("window.__downloads.length === 1", 2500);
    const hDl = await readDownload(0);
    check('history reply Copy and Download include all three code reviews, including multi-line bug location and SQL fix, with flat print CSS',
      hCopied && /Code review - Find the off-by-one bug \(Python\)/.test(hCopied) && /Code review - Two-line bug \(JavaScript\)/.test(hCopied) && /Bug: Lines 2-3 - The last valid index/.test(hCopied) && /Code review - SQL filter bug \(SQL\)/.test(hCopied) && /Bug: Line 4 - AND binds tighter/.test(hCopied) &&
      hDl && (hDl.html.match(/class="blk cr-blk"/g) || []).length === 3 && /Bug: Lines 2-3\./.test(hDl.html) && /\.cr-x-line\.is-bug/.test(hDl.html) && !/<script/i.test(hDl.html),
      JSON.stringify({ copiedLen: hCopied && hCopied.length, dl: hDl && { name: hDl.name, size: hDl.size }, blocks: hDl && (hDl.html.match(/class="blk cr-blk"/g) || []).length }));

    // Render the downloaded note in the tab to verify flat computed styles and answer highlight.
    if (hDl && hDl.html) {
      await ev("(function(){ document.open(); document.write(" + JSON.stringify(hDl.html) + "); document.close(); return true; })()");
      await sleep(250);
      const note = await ev("(() => { const blk=document.querySelector('.cr-blk'); const line=document.querySelector('.cr-x-line.is-bug'); const noteEl=document.querySelector('.note'); const fixes=[...document.querySelectorAll('.cr-x-fix pre')].map(e=>e.textContent).join('\\n'); return { blocks: document.querySelectorAll('.cr-blk').length, bugLines: document.querySelectorAll('.cr-x-line.is-bug').length, lineBg: line?getComputedStyle(line).backgroundColor:null, blkShadow: blk?getComputedStyle(blk).boxShadow:null, blkImg: blk?getComputedStyle(blk).backgroundImage:null, noteShadow: noteEl?getComputedStyle(noteEl).boxShadow:null, noteImg: noteEl?getComputedStyle(noteEl).backgroundImage:null, sw: document.documentElement.scrollWidth, vw: innerWidth, fixes: fixes }; })()");
      await shot('code-review-exported-note');
      check('downloaded study note renders as a flat code review reference: three sections, highlighted bug rows, solid borders and no horizontal overflow',
        note.blocks === 3 && note.bugLines === 4 && note.lineBg === 'rgb(234, 246, 238)' && note.blkShadow === 'none' && note.blkImg === 'none' && note.noteShadow === 'none' && note.noteImg === 'none' && note.sw <= note.vw && /WHERE active = TRUE/.test(note.fixes) && /return items\[len\(items\) - 1\]/.test(note.fixes),
        JSON.stringify(note));
    } else check('downloaded study note renders as a flat code review reference', false, 'download missing');

    // ── Part C: responsive + XSS on a fresh page ───────────────────────────
    await viewport(280, 653, true, 2);
    await setTheme('dark');
    await load('#chat=' + encodeURIComponent(RUN_M));
    const foldReady = await waitFor("document.querySelectorAll('.lb-codereview-card').length === 2", 7000); await sleep(220);
    const fold = await ev(`(() => {
      const cards = [...document.querySelectorAll('.lb-codereview-card')]; const c = cards[0]; const cr = c.getBoundingClientRect(); const sc = c.querySelector('.cr-code-scroll'); const ta = c.querySelector('.cr-explain'); const line = c.querySelector('.cr-line');
      const overflowEls = [...document.querySelectorAll('#thread *')].filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > innerWidth + 1 && !el.closest('.cr-code-scroll') && !el.closest('.lb-svg-wrap') && !el.closest('.lb-table-wrap'); }).slice(0, 4).map(el => el.className || el.tagName);
      return { cards: cards.length, cr: [Math.round(cr.left), Math.round(cr.right)], sw: document.documentElement.scrollWidth, vw: innerWidth, scW: sc.scrollWidth, scC: sc.clientWidth, overflowX: getComputedStyle(sc).overflowX, lineH: Math.round(line.getBoundingClientRect().height), taFont: getComputedStyle(ta).fontSize, cardBg: getComputedStyle(c).backgroundColor, panelBg: getComputedStyle(c.querySelector('.cr-code-panel')).backgroundColor, actions: { l: Math.round(c.querySelector('.cr-actions').getBoundingClientRect().left), r: Math.round(c.querySelector('.cr-actions').getBoundingClientRect().right) }, overflowEls };
    })()`);
    check('280 px dark fold: long-line review fits the viewport, scrolls code horizontally inside the card, keeps 28 px+ line targets and 16 px explanation input',
      foldReady && fold.cards === 2 && fold.cr[0] >= 0 && fold.cr[1] <= 280 && fold.sw <= fold.vw && fold.scW > fold.scC && fold.overflowX === 'auto' && fold.lineH >= 28 && fold.taFont === '16px' && fold.cardBg === 'rgb(15, 17, 23)' && fold.panelBg === 'rgb(13, 16, 23)' && fold.actions.l >= 0 && fold.actions.r <= 280 && fold.overflowEls.length === 0,
      JSON.stringify(fold));
    await shot('code-review-fold-dark');
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; c.querySelector('.cr-line[data-line=\"4\"]').click(); const ta=c.querySelector('.cr-explain'); ta.value='toLowerCase changes the labels; remove it.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; return c.querySelector('.cr-result').classList.contains('is-good'); })()", 3000); await sleep(350);
    const foldSolved = await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[0]; return { correct: [...c.querySelectorAll('.cr-line.is-correct')].map(b => b.dataset.line), verdict: c.querySelector('.cr-verdict').textContent, fix: c.querySelector('.cr-fix-code').textContent, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    check('solving a code review on the 280 px fold works by tap and stays inside the viewport with the fix visible',
      foldSolved.correct.join(',') === '4' && foldSolved.verdict === 'Bug found on line 4.' && foldSolved.fix === '.map(item => item.name.trim());' && foldSolved.sw <= foldSolved.vw,
      JSON.stringify(foldSolved));

    await viewport(390, 844, true, 2);
    await setTheme('light');
    await load('#chat=' + encodeURIComponent(RUN_M));
    const mobileReady = await waitFor("document.querySelectorAll('.lb-codereview-card').length === 2", 7000); await sleep(220);
    const mobile = await ev(`(() => {
      const cards = [...document.querySelectorAll('.lb-codereview-card')]; const c = cards[0]; const cr = c.getBoundingClientRect(); const ta = c.querySelector('.cr-explain'); const sc = c.querySelector('.cr-code-scroll'); const r = cards[1];
      return { cards: cards.length, cr: [Math.round(cr.left), Math.round(cr.right)], sw: document.documentElement.scrollWidth, vw: innerWidth, taFont: getComputedStyle(ta).fontSize, cardBg: getComputedStyle(c).backgroundColor, panelBg: getComputedStyle(c.querySelector('.cr-code-panel')).backgroundColor, solved: c.querySelector('.cr-result').classList.contains('is-good') && c.querySelector('.cr-line.is-correct') && [...c.querySelectorAll('.cr-line')].every(b => b.disabled), scW: sc.scrollWidth, scC: sc.clientWidth, freshActions: r.querySelector('.cr-actions').hidden, freshDisabled: r.querySelector('.cr-explain').disabled };
    })()`);
    check('390 px light mobile hydrates the solved result in flat light colors with 16 px explanation text, internal code scroll and no page overflow',
      mobileReady && mobile.cards === 2 && mobile.cr[0] >= 0 && mobile.cr[1] <= 390 && mobile.sw <= mobile.vw && mobile.taFont === '16px' && mobile.cardBg === 'rgb(255, 255, 255)' && mobile.panelBg === 'rgb(247, 249, 252)' && mobile.solved === true && mobile.scW > mobile.scC && mobile.freshActions === false && mobile.freshDisabled === false,
      JSON.stringify(mobile));
    await shot('code-review-mobile-light');
    await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; c.querySelector('.cr-line[data-line=\"4\"]').click(); c.querySelector('.cr-reveal').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return c.querySelector('.cr-result').classList.contains('is-revealed'); })()", 3000); await sleep(250);
    const mobileReveal = await ev("(() => { const c=document.querySelectorAll('.lb-codereview-card')[1]; return { answer: [...c.querySelectorAll('.cr-line.is-answer')].map(b => b.dataset.line), marked: c.querySelectorAll('.cr-line.is-marked').length, resultClass: c.querySelector('.cr-result').className, fixHidden: c.querySelector('.cr-sol-fix').hidden, solutionHidden: c.querySelector('.cr-solution').hidden, sw: document.documentElement.scrollWidth, vw: innerWidth, resultBg: getComputedStyle(c.querySelector('.cr-result')).backgroundColor, actionsHidden: c.querySelector('.cr-actions').hidden }; })()");
    check('mobile Show answer clears marks, highlights line 4, shows the flat light solution and stays inside 390 px',
      mobileReveal.answer.join(',') === '4' && mobileReveal.marked === 0 && mobileReveal.resultClass === 'cr-result is-revealed' && mobileReveal.fixHidden === false && mobileReveal.solutionHidden === false && mobileReveal.actionsHidden === true && mobileReveal.sw <= mobileReveal.vw && mobileReveal.resultBg === 'rgb(243, 245, 249)',
      JSON.stringify(mobileReveal));
    await shot('code-review-revealed-mobile-light');

    // XSS safety and malformed client block handling.
    const xss = await ev("(() => { window.__crXss = 0; const evil = '<img src=x onerror=\"window.__crXss=1\">'; const block = { type: 'codereview', title: evil, language: 'HTML', prompt: 'Find the bug in ' + evil, code: 'const label = ' + evil + ';\\nreturn label;', line: 2, explanation: 'It injects ' + evil, hint: evil, fix: 'return ' + evil }; hideWelcome(); addUser('Inline XSS code review check'); const a = addAssistant('Checking safe rendering.', null, 'max', null, null, null, { history: true, messageId: 9801, blocks: [block] }); a.complete(); setState('idle'); const card = document.querySelector('.lb-codereview-card:last-of-type'); const latest = [...document.querySelectorAll('.lb-codereview-card')].pop(); const ta = latest ? latest.querySelector('.cr-explain') : null; const mark = latest ? latest.querySelector('.cr-line[data-line=\"2\"]') : null; if (mark) mark.click(); if (ta) { ta.value = 'The ' + evil + ' tag is rendered as text.'; ta.dispatchEvent(new Event('input', { bubbles: true })); } if (latest && latest.querySelector('.cr-check')) latest.querySelector('.cr-check').click(); return { xss: window.__crXss, imgs: latest ? latest.querySelectorAll('img').length : -1, promptHas: latest ? latest.querySelector('.cr-prompt').textContent.indexOf(evil) !== -1 : false, whyHas: latest ? latest.querySelector('.cr-sol-why .cr-sol-text').textContent.indexOf(evil) !== -1 : false, fixHas: latest ? latest.querySelector('.cr-fix-code').textContent.indexOf(evil) !== -1 : false, solved: latest ? latest.querySelector('.cr-result').classList.contains('is-good') : false, malformedSkipped: buildStudyBlocks([{ type: 'codereview', prompt: 'bad', code: 'x', line: 9, explanation: 'bad' }]) === null }; })()");
    check('code review text is XSS-safe (no injected img or handler execution) and malformed blocks are skipped client-side',
      xss.xss === 0 && xss.imgs === 0 && xss.promptHas === true && xss.whyHas === true && xss.fixHas === true && xss.solved === true && xss.malformedSkipped === true,
      JSON.stringify(xss));

    check('no uncaught page exceptions or console errors across code review QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nCODE REVIEW SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    cleanup(); ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('CODE REVIEW QA FATAL', e); cleanup(); process.exit(2);
  }
})();
