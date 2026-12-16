#!/usr/bin/env node
'use strict';

/**
 * cdp_blocks_test.js - QA for Zivo's inline MCQ + diagram learning blocks (task-8).
 *
 * Owned by blocks-qa. Writes only /tmp artifacts; never edits app files and never restarts
 * the server. App under test: http://127.0.0.1:8787.
 *
 * WHAT IT CHECKS
 *   API  POST /api/chat asking for a quiz + diagram; verifies quiz =
 *        {question, options[4], answer: 0-3, explanation} and diagram = SVG string,
 *        that reply is clean text for TTS, and that the quiz/diagram keys are present.
 *   UI   Chrome DevTools Protocol on 9222: navigate the app, put the question in #input,
 *        click #sendBtn, poll the page's top-level state variable until it returns to
 *        'idle' (up to 120s), then assert:
 *          - last assistant reply exists (.msg.ai .ai-text)
 *          - .quiz exists with 4 .quiz-option buttons
 *          - clicking a .quiz-option makes visible, non-empty .quiz-feedback appear
 *            and disables the options
 *          - .diagram-card contains an <svg> and the SVG contains no <script>
 *          - /tmp/blocks_answer.png is captured (after the quiz click)
 *
 * USAGE
 *   node cdp_blocks_test.js             # direct API check first; UI flow only if it passes
 *   node cdp_blocks_test.js --api-only  # direct /api/chat JSON contract check only (no Chrome)
 *   node cdp_blocks_test.js --ui-only   # Chrome/CDP UI flow only (skips the extra API call)
 *   node cdp_blocks_test.js --help
 *   Exit code: 0 = all selected checks PASS, 1 = any FAIL or fatal error.
 *
 * PREREQUISITES (both must already be running; this script starts neither)
 *   1. Server: cd /Users/benito/Desktop/zivo-tutor && PORT=8787 .venv/bin/python tutor_app.py
 *   2. Chrome with remote debugging on 9222. Either reuse a debug instance, or launch:
 *        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
 *          --remote-debugging-port=9222 --user-data-dir=/tmp/zivo-cdp-profile \
 *          --no-first-run --no-default-browser-check http://127.0.0.1:8787/
 *      Check: curl http://127.0.0.1:9222/json/list
 *      The script ATTACHES to an existing page target and navigates it to the app; it does
 *      not spawn Chrome. Use a throwaway profile/tab if you do not want an existing tab
 *      replaced.
 *   3. Node >= 22 (built-in fetch + WebSocket; verified on v24).
 *
 * ENV OVERRIDES
 *   ZIVO_URL (http://127.0.0.1:8787)        CDP_URL (http://127.0.0.1:9222)
 *   CDP_WAIT_MS (120000)                     API_TIMEOUT_MS (180000)
 *   DIAGRAM_WAIT_MS (330000)                 wait for async Pi illustrator SVG after idle
 *   BLOCKS_QUESTION                          BLOCKS_SHOT (/tmp/blocks_answer.png)
 *   BLOCKS_API_DUMP (/tmp/blocks_api_check.json)
 */

const fs = require('fs');
const path = require('path');

const APP_URL = (process.env.ZIVO_URL || 'http://127.0.0.1:8787').replace(/\/+$/, '');
const CDP_URL = (process.env.CDP_URL || 'http://127.0.0.1:9222').replace(/\/+$/, '');
const QUESTION = process.env.BLOCKS_QUESTION ||
  'Explain the difference between a stack and a queue. Give me a quick MCQ with four options and a simple diagram.';
const WAIT_MS = Number(process.env.CDP_WAIT_MS || 120000);
const API_TIMEOUT_MS = Number(process.env.API_TIMEOUT_MS || 180000);
const SHOT_PATH = path.resolve(process.env.BLOCKS_SHOT || '/tmp/blocks_answer.png');
const API_DUMP_PATH = path.resolve(process.env.BLOCKS_API_DUMP || '/tmp/blocks_api_check.json');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const results = [];
function check(id, ok, detail) {
  const pass = !!ok;
  results.push({ id, ok: pass, detail: detail == null ? '' : String(detail) });
  console.log((pass ? 'PASS' : 'FAIL') + '  ' + id + (detail ? '  ' + detail : ''));
  return pass;
}
function note(msg) { console.log('      ' + msg); }

const isText = (v) => typeof v === 'string' && v.trim().length > 0;
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

function usage() {
  console.log([
    'cdp_blocks_test.js - MCQ + diagram learning-blocks QA',
    '',
    'Usage:',
    '  node cdp_blocks_test.js             direct API contract check, then Chrome/CDP UI flow',
    '  node cdp_blocks_test.js --api-only  direct POST /api/chat JSON contract check only',
    '  node cdp_blocks_test.js --ui-only   Chrome/CDP UI flow only',
    '  node cdp_blocks_test.js --help',
    '',
    'Env: ZIVO_URL=http://127.0.0.1:8787  CDP_URL=http://127.0.0.1:9222',
    '     CDP_WAIT_MS=120000  API_TIMEOUT_MS=180000  BLOCKS_QUESTION=...',
    '     BLOCKS_SHOT=/tmp/blocks_answer.png  BLOCKS_API_DUMP=/tmp/blocks_api_check.json',
    '',
    'Chrome CDP (must already be running; the script does not launch it):',
    '  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir=/tmp/zivo-cdp-profile --no-first-run --no-default-browser-check http://127.0.0.1:8787/',
    '  curl http://127.0.0.1:9222/json/list',
    '',
    'Server (must already be running; the script does not restart it):',
    '  cd /Users/benito/Desktop/zivo-tutor && PORT=8787 .venv/bin/python tutor_app.py',
  ].join('\n'));
}

function chromeHelp() {
  return [
    '',
    'Chrome DevTools Protocol endpoint not reachable at ' + CDP_URL + '.',
    'Start a dedicated Chrome with remote debugging enabled (keep it running), then rerun:',
    '  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir=/tmp/zivo-cdp-profile --no-first-run --no-default-browser-check http://127.0.0.1:8787/',
    'Verify with: curl ' + CDP_URL + '/json/list',
    'Or set CDP_URL to an already-running debug endpoint.',
    '',
  ].join('\n');
}

async function runApiCheck() {
  console.log('\n=== API contract: POST ' + APP_URL + '/api/chat ===');
  console.log('question: ' + JSON.stringify(QUESTION));
  const startIndex = results.length;
  const sid = 'blocks-qa-api-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
  const t0 = Date.now();
  let res, raw, j;
  try {
    res = await fetch(APP_URL + '/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sid, text: QUESTION }),
      signal: AbortSignal.timeout(API_TIMEOUT_MS),
    });
    raw = await res.text();
  } catch (e) {
    check('API-01', false, 'POST failed after ' + Math.round((Date.now() - t0) / 1000) + 's: ' + (e.message || e));
    note('is the server running at ' + APP_URL + ' ?');
    return false;
  }
  try { j = JSON.parse(raw); }
  catch (e) {
    check('API-01', false, 'non-JSON response (HTTP ' + res.status + '): ' + raw.slice(0, 200));
    return false;
  }
  if (!j || typeof j !== 'object') j = {};
  check('API-01', res.status === 200 && j.ok === true,
    'HTTP ' + res.status + ', ok=' + j.ok + ', ' + ((Date.now() - t0) / 1000).toFixed(1) + 's');

  const keys = Object.keys(j);
  const quizKey = Object.prototype.hasOwnProperty.call(j, 'quiz');
  const diagramKey = Object.prototype.hasOwnProperty.call(j, 'diagram');
  console.log('API JSON keys: ' + keys.join(', '));
  console.log('API key presence: quiz=' + quizKey + ' (' + (j.quiz === null ? 'null' : typeof j.quiz) + '), diagram=' + diagramKey + ' (' + (j.diagram === null ? 'null' : typeof j.diagram) + ')');

  const q = j.quiz;
  check('API-02', quizKey && isObj(q), quizKey ? 'quiz type=' + (q === null ? 'null' : Array.isArray(q) ? 'array' : typeof q) : 'quiz key missing/null');
  if (isObj(q)) {
    check('API-03', isText(q.question), 'quiz.question=' + JSON.stringify(String(q.question || '').slice(0, 160)));
    const opts = Array.isArray(q.options) ? q.options : [];
    const allOptsText = isObj(q) && opts.length === 4 && opts.every(isText);
    check('API-04', allOptsText, 'quiz.options count=' + opts.length + ' (expected 4), all non-empty strings=' + allOptsText);
    if (opts.length) note('options: ' + JSON.stringify(opts.map((o) => String(o).slice(0, 90))));
    check('API-05', Number.isInteger(q.answer) && q.answer >= 0 && q.answer <= 3, 'quiz.answer=' + JSON.stringify(q.answer) + ' (expected integer 0-3)');
    check('API-06', isText(q.explanation), 'quiz.explanation length=' + (isText(q.explanation) ? q.explanation.trim().length : 0));
  } else {
    check('API-03', false, 'skipped: no quiz object');
    check('API-04', false, 'skipped: no quiz object');
    check('API-05', false, 'skipped: no quiz object');
    check('API-06', false, 'skipped: no quiz object');
  }

  const d = j.diagram;
  const dstr = typeof d === 'string' ? d : '';
  const dl = dstr.toLowerCase();
  const hasSvgOpen = dl.includes('<svg');
  const hasSvgClose = dl.includes('</svg>');
  const hasScriptText = dl.includes('<script');
  check('API-07', diagramKey && isText(d) && hasSvgOpen,
    'diagram: ' + (diagramKey ? (d === null ? 'null' : typeof d + ' length=' + dstr.length) : 'key missing') + ', has <svg=' + hasSvgOpen);
  check('API-08', isText(d) && hasSvgOpen && hasSvgClose && !hasScriptText,
    'diagram closes </svg>=' + hasSvgClose + ', contains <script>=' + hasScriptText);

  const reply = typeof j.reply === 'string' ? j.reply : '';
  const dirty = reply.includes('[[QUIZ]]') || reply.includes('[[DIAGRAM]]') || reply.toLowerCase().includes('<svg');
  check('API-09', isText(reply) && !dirty, 'reply length=' + reply.length + ', clean TTS text=' + (!dirty) + ', snippet=' + JSON.stringify(reply.slice(0, 100)));
  check('API-10', isText(j.audio_b64), 'audio_b64 present=' + isText(j.audio_b64) + ' (' + String(j.audio_b64 || '').length + ' chars)');

  try {
    const dump = Object.assign({}, j, {
      audio_b64: j.audio_b64 ? '[omitted ' + String(j.audio_b64).length + ' chars]' : j.audio_b64,
    });
    fs.writeFileSync(API_DUMP_PATH, JSON.stringify(dump, null, 2));
    note('contract dump saved: ' + API_DUMP_PATH + ' (audio_b64 omitted)');
  } catch (e) {
    note('could not write contract dump: ' + (e.message || e));
  }
  return results.slice(startIndex).every((r) => r.ok);
}

class Cdp {
  constructor(ws) {
    this.ws = ws;
    this.seq = 0;
    this.pending = new Map();
    this.handlers = new Map();
    ws.addEventListener('message', (event) => {
      let m;
      try { m = JSON.parse(String(event.data)); } catch (e) { return; }
      if (m.id && this.pending.has(m.id)) {
        const p = this.pending.get(m.id);
        this.pending.delete(m.id);
        if (m.error) p.reject(new Error('CDP ' + (m.error.message || JSON.stringify(m.error))));
        else p.resolve(m.result || {});
        return;
      }
      if (m.method && this.handlers.has(m.method)) {
        for (const fn of this.handlers.get(m.method)) {
          try { fn(m.params || {}); } catch (e) {}
        }
      }
    });
    ws.addEventListener('close', () => {
      for (const p of this.pending.values()) p.reject(new Error('CDP socket closed'));
      this.pending.clear();
    });
  }
  on(method, fn) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(fn);
  }
  send(method, params) {
    return new Promise((resolve, reject) => {
      const id = ++this.seq;
      const timer = setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error('CDP timeout: ' + method));
        }
      }, 30000);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this.ws.send(JSON.stringify({ id, method, params: params || {} }));
    });
  }
  close() { try { this.ws.close(); } catch (e) {} }
}

function pngSize(buf) {
  if (!buf || buf.length < 24) return 'unknown';
  const sig = [0x89, 0x50, 0x4e, 0x47];
  for (let i = 0; i < 4; i++) if (buf[i] !== sig[i]) return 'unknown';
  return buf.readUInt32BE(16) + 'x' + buf.readUInt32BE(20);
}

const SHOT_CLIP_EXPR = [
  '(() => {',
  '  const rows = Array.from(document.querySelectorAll(".msg.ai"));',
  '  const last = rows.length ? rows[rows.length - 1] : null;',
  '  const anchors = [last, document.querySelector(".quiz"), document.querySelector(".diagram-card")].filter(Boolean);',
  '  let top = Infinity, bottom = 0;',
  '  for (const el of anchors) {',
  '    const r = el.getBoundingClientRect();',
  '    top = Math.min(top, r.top + window.scrollY);',
  '    bottom = Math.max(bottom, r.bottom + window.scrollY);',
  '  }',
  '  if (!isFinite(top) || bottom <= top) { top = 0; bottom = document.documentElement.scrollHeight; }',
  '  const pad = 24;',
  '  top = Math.max(0, Math.floor(top - pad));',
  '  bottom = Math.min(document.documentElement.scrollHeight, Math.ceil(bottom + pad));',
  '  return { x: 0, y: top, width: Math.max(1, document.documentElement.clientWidth), height: Math.min(4000, Math.max(240, bottom - top)), scale: 1 };',
  '})()',
].join('\n');

async function captureAnswerShot(cdp, ev) {
  let shot = null;
  try {
    const clip = await ev(SHOT_CLIP_EXPR);
    shot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: true, clip });
  } catch (e) {
    note('clipped screenshot failed (' + (e.message || e) + '); falling back to viewport screenshot');
    try { await ev('(() => { const q = document.querySelector(".quiz"); if (q) q.scrollIntoView({ block: "center" }); })()'); } catch (e2) {}
    await sleep(300);
    shot = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  }
  const buf = Buffer.from(shot.data, 'base64');
  fs.writeFileSync(SHOT_PATH, buf);
  return { ok: fs.existsSync(SHOT_PATH) && fs.statSync(SHOT_PATH).size > 500, bytes: buf.length, dims: pngSize(buf) };
}

async function runUiCheck() {
  console.log('\n=== UI flow: Chrome CDP ' + CDP_URL + ' -> ' + APP_URL + '/ ===');
  console.log('question: ' + JSON.stringify(QUESTION));
  const startIndex = results.length;

  let targets;
  try {
    const res = await fetch(CDP_URL + '/json/list');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    targets = await res.json();
  } catch (e) {
    console.error(chromeHelp());
    check('UI-01', false, 'cannot reach Chrome CDP ' + CDP_URL + '/json/list: ' + (e.message || e));
    return false;
  }
  const pages = (Array.isArray(targets) ? targets : []).filter((t) => t.type === 'page');
  if (!pages.length) {
    console.error(chromeHelp());
    check('UI-01', false, 'Chrome is reachable but has no page target; open a tab first');
    return false;
  }
  const page = pages.find((p) => /127\.0\.0\.1:8787|localhost:8787/.test(p.url || '')) || pages[0];
  let ws;
  try {
    ws = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('WebSocket open timeout after 10s')), 10000);
      ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
      ws.addEventListener('error', () => { clearTimeout(timer); reject(new Error('WebSocket connect error')); }, { once: true });
    });
  } catch (e) {
    check('UI-01', false, 'could not attach to page target websocket: ' + (e.message || e));
    return false;
  }
  const cdp = new Cdp(ws);
  try {
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    try { await cdp.send('Network.enable'); await cdp.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}
    try { await cdp.send('Page.bringToFront'); } catch (e) {}

    const pageErrors = [];
    cdp.on('Runtime.exceptionThrown', (p) => {
      const d = p && p.exceptionDetails;
      pageErrors.push(String((d && d.exception && d.exception.description) || (d && d.text) || 'exception').slice(0, 300));
    });
    cdp.on('Runtime.consoleAPICalled', (p) => {
      if (p && p.type === 'error') {
        const args = (p.args || []).map((a) => (a.value !== undefined ? a.value : (a.description || ''))).join(' ');
        pageErrors.push('console.error: ' + String(args).slice(0, 300));
      }
    });

    const ev = async (expression) => {
      const r = await cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) {
        const d = r.exceptionDetails;
        throw new Error('evaluate exception: ' + String((d.exception && d.exception.description) || d.text || 'unknown').slice(0, 400));
      }
      return r.result ? r.result.value : undefined;
    };

    console.log('page target: ' + (page.url || '(blank)') + ' -> navigating to ' + APP_URL + '/');
    await cdp.send('Page.navigate', { url: APP_URL + '/' });

    let loaded = false;
    let lastLoadErr = '';
    const loadT0 = Date.now();
    while (Date.now() - loadT0 < 20000) {
      try {
        const info = await ev('({ ready: document.readyState, type: typeof state, href: location.href })');
        if (info && info.ready === 'complete' && info.type === 'string' && String(info.href).indexOf(APP_URL) === 0) { loaded = true; break; }
      } catch (e) { lastLoadErr = e.message; }
      await sleep(250);
    }
    if (!loaded) {
      check('UI-01', false, 'app did not finish loading at ' + APP_URL + '/' + (lastLoadErr ? ' (' + lastLoadErr + ')' : ''));
      return false;
    }
    const init = await ev('({ state: state, input: !!document.getElementById("input"), sendBtn: !!document.getElementById("sendBtn"), msgs: document.querySelectorAll(".msg").length })');
    const initOk = init.state === 'idle' && init.input && init.sendBtn;
    check('UI-01', initOk, 'loaded ' + APP_URL + '/; state=' + init.state + ', #input=' + init.input + ', #sendBtn=' + init.sendBtn + ', pre-existing .msg=' + init.msgs);
    if (!initOk) return false;

    const t0 = Date.now();
    const sendExpr = [
      '(() => {',
      '  const i = document.getElementById("input");',
      '  const b = document.getElementById("sendBtn");',
      '  if (!i || !b) return { ok: false, why: "missing #input or #sendBtn" };',
      '  i.focus();',
      '  i.value = ' + JSON.stringify(QUESTION) + ';',
      '  i.dispatchEvent(new Event("input", { bubbles: true }));',
      '  if (b.disabled) return { ok: false, why: "#sendBtn stayed disabled after input event" };',
      '  b.click();',
      '  return { ok: true };',
      '})()',
    ].join('\n');
    const sent = await ev(sendExpr);
    if (!sent || !sent.ok) {
      check('UI-02', false, 'could not send question via DOM: ' + ((sent && sent.why) || 'unknown'));
      return false;
    }

    let st = null;
    let sawBusy = false;
    let idleAgain = false;
    let exitReason = '';
    let pollErrors = 0;
    const transitions = [];
    while (Date.now() - t0 < WAIT_MS) {
      let s;
      try { s = await ev('state'); } catch (e) { pollErrors++; await sleep(300); continue; }
      if (s !== st) {
        transitions.push(String(s) + '@' + ((Date.now() - t0) / 1000).toFixed(1) + 's');
        st = s;
      }
      if (s !== 'idle') sawBusy = true;
      if (sawBusy && s === 'idle') { idleAgain = true; break; }
      if (!sawBusy && Date.now() - t0 > 8000) { exitReason = 'state never left idle in first 8s after send'; break; }
      await sleep(400);
    }
    const elapsed = ((Date.now() - t0) / 1000).toFixed(1);
    console.log('state transitions: ' + (transitions.length ? transitions.join(' -> ') : '(none)') + '  [' + elapsed + 's]');
    if (pollErrors) note('state poll evaluate errors ignored: ' + pollErrors);
    check('UI-02', idleAgain, idleAgain
      ? 'state returned to idle after ' + elapsed + 's (' + transitions.join(' -> ') + ')'
      : (exitReason || ('timed out after ' + Math.round(WAIT_MS / 1000) + 's waiting for state idle; last state=' + st)));
    if (idleAgain) {
      // Pi illustrates asynchronously after the chat reply: the .diagram-card starts as a
      // shimmer placeholder and is swapped for the final SVG when the background job lands.
      const dWait = Number(process.env.DIAGRAM_WAIT_MS || 330000);
      const dT0 = Date.now(); let dResolved = false; let dPending = false;
      while (Date.now() - dT0 < dWait) {
        let info = null;
        try { info = await ev('({ hasSvg: !!document.querySelector(".diagram-card svg"), pending: !!document.querySelector(".diagram-pending") })'); } catch (e) {}
        if (info && info.hasSvg) { dResolved = true; dPending = false; break; }
        if (info && !info.pending) { dPending = false; break; }
        if (info && info.pending) dPending = true;
        await sleep(500);
      }
      console.log('diagram job wait: ' + (dResolved ? 'SVG arrived' : (dPending ? 'STILL SKETCHING at timeout' : 'ended without SVG')) + ' after ' + ((Date.now() - dT0) / 1000).toFixed(1) + 's');
      await sleep(300);
    }

    const snap = await ev([
      '(() => {',
      '  const all = (sel) => Array.from(document.querySelectorAll(sel));',
      '  const aiRows = all(".msg.ai");',
      '  const lastAi = aiRows.length ? aiRows[aiRows.length - 1] : null;',
      '  const aiTextEl = lastAi ? lastAi.querySelector(".ai-text") : null;',
      '  const reply = aiTextEl ? aiTextEl.textContent.trim() : "";',
      '  const userBubbles = all(".msg.user .bubble");',
      '  const userText = userBubbles.length ? userBubbles[userBubbles.length - 1].textContent.trim() : "";',
      '  const quizEls = all(".quiz");',
      '  const quiz = quizEls.length ? quizEls[quizEls.length - 1] : null;',
      '  const opts = quiz ? Array.from(quiz.querySelectorAll(".quiz-option")) : [];',
      '  const fb = quiz ? quiz.querySelector(".quiz-feedback") : null;',
      '  const diagCards = all(".diagram-card");',
      '  const dcard = diagCards.length ? diagCards[diagCards.length - 1] : null;',
      '  const svgs = dcard ? Array.from(dcard.querySelectorAll("svg")) : [];',
      '  const svg = svgs.length ? svgs[0] : null;',
      '  const rectOf = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height) }; };',
      '  const errs = all(".error").map((e) => e.textContent.trim()).slice(-2);',
      '  const toastEl = document.getElementById("toast");',
      '  const svgText = svg ? String(svg.outerHTML || "") : "";',
      '  const qq = quiz ? quiz.querySelector(".quiz-question") : null;',
      '  let svgOnAttrs = 0;',
      '  let svgJsUrls = 0;',
      '  if (svg) {',
      '    for (const el of Array.from(svg.querySelectorAll("*"))) {',
      '      for (const a of Array.from(el.attributes || [])) {',
      '        if (a.name.toLowerCase().indexOf("on") === 0) svgOnAttrs++;',
      '        if (String(a.value || "").toLowerCase().indexOf("javascript:") !== -1) svgJsUrls++;',
      '      }',
      '    }',
      '  }',
      '  return {',
      '    state: (typeof state !== "undefined" ? state : null),',
      '    aiCount: aiRows.length,',
      '    replyLen: reply.length,',
      '    replySnippet: reply.slice(0, 200),',
      '    userCount: userBubbles.length,',
      '    userText: userText.slice(0, 500),',
      '    quizCount: quizEls.length,',
      '    quizNestedInLastAi: !!(lastAi && quiz && lastAi.contains(quiz)),',
      '    quizQuestion: qq ? qq.textContent.trim().slice(0, 240) : "",',
      '    optionCount: opts.length,',
      '    optionTexts: opts.map((o) => (o.textContent || "").trim().slice(0, 110)),',
      '    optionTags: opts.map((o) => o.tagName),',
      '    optionDisabled: opts.map((o) => !!(o.disabled || o.getAttribute("aria-disabled") === "true")),',
      '    feedbackPresent: !!fb,',
      '    feedbackText: fb ? (fb.textContent || "").trim().slice(0, 320) : "",',
      '    feedbackRect: rectOf(fb),',
      '    diagramCount: diagCards.length,',
      '    svgCount: svgs.length,',
      '    svgOuterLen: svgText.length,',
      '    svgHasScriptEl: svg ? svg.querySelectorAll("script").length : 0,',
      '    svgHasScriptText: svgText.toLowerCase().indexOf("<script") !== -1,',
      '    dcardHasScriptEl: dcard ? dcard.querySelectorAll("script").length : 0,',
      '    svgOnAttrs: svgOnAttrs,',
      '    svgJsUrls: svgJsUrls,',
      '    svgRect: rectOf(svg),',
      '    svgViewBox: svg ? (svg.getAttribute("viewBox") || "") : "",',
      '    errorTexts: errs,',
      '    toast: toastEl ? (toastEl.textContent || "").slice(0, 200) : ""',
      '  };',
      '})()',
    ].join('\n'));

    note('reply (' + snap.replyLen + ' chars): ' + JSON.stringify(snap.replySnippet));
    note('user bubble role=user: ' + (snap.userCount > 0) + ', echoes question: ' + (snap.userText === QUESTION));
    if (snap.errorTexts.length || (snap.toast && snap.toast.trim())) note('error/toast: ' + JSON.stringify({ errors: snap.errorTexts, toast: snap.toast }));

    check('UI-03', snap.replyLen > 0, 'last assistant .ai-text length=' + snap.replyLen + (snap.replyLen ? '' : ' (no reply text rendered)'));
    check('UI-04', snap.quizCount >= 1, '.quiz count=' + snap.quizCount + (snap.quizNestedInLastAi ? ' (inside last .msg.ai)' : ''));
    if (snap.quizCount) {
      note('quiz question: ' + JSON.stringify(snap.quizQuestion));
      note('options: ' + JSON.stringify(snap.optionTexts));
    }
    const optionsOk = snap.optionCount === 4 && snap.optionTexts.every((t) => t.length > 0);
    check('UI-05', optionsOk, '.quiz-option count=' + snap.optionCount + ' (expected 4); all labels non-empty=' + snap.optionTexts.every((t) => t.length > 0) + '; tags=' + JSON.stringify(snap.optionTags));

    let clicked;
    try {
      clicked = await ev([
        '(() => {',
        '  const quizzes = document.querySelectorAll(".quiz");',
        '  const quiz = quizzes.length ? quizzes[quizzes.length - 1] : null;',
        '  if (!quiz) return { ok: false, why: "no .quiz element" };',
        '  const opts = Array.from(quiz.querySelectorAll(".quiz-option"));',
        '  if (opts.length !== 4) return { ok: false, why: "expected 4 .quiz-option, got " + opts.length };',
        '  const before = opts.map((o) => !!(o.disabled || o.getAttribute("aria-disabled") === "true"));',
        '  const first = opts[0];',
        '  first.click();',
        '  return { ok: true, clickedIndex: 0, clickedText: (first.textContent || "").trim().slice(0, 140), beforeDisabled: before };',
        '})()',
      ].join('\n'));
    } catch (e) { clicked = { ok: false, why: e.message || String(e) }; }

    if (!clicked || !clicked.ok) {
      check('UI-06', false, 'could not click a .quiz-option: ' + ((clicked && clicked.why) || 'unknown'));
      check('UI-07', false, 'skipped: no .quiz-option was clicked');
    } else {
      note('clicked .quiz-option[0]: ' + JSON.stringify(clicked.clickedText) + ' (disabledBefore=' + JSON.stringify(clicked.beforeDisabled) + ')');
      let post = null;
      const feedbackDeadline = Date.now() + 5000;
      while (Date.now() < feedbackDeadline) {
        post = await ev([
          '(() => {',
          '  const quizzes = document.querySelectorAll(".quiz");',
          '  const quiz = quizzes.length ? quizzes[quizzes.length - 1] : null;',
          '  const fb = quiz ? quiz.querySelector(".quiz-feedback") : null;',
          '  const opts = quiz ? Array.from(quiz.querySelectorAll(".quiz-option")) : [];',
          '  const r = fb ? fb.getBoundingClientRect() : null;',
          '  return {',
          '    present: !!fb,',
          '    text: fb ? (fb.textContent || "").trim() : "",',
          '    visible: !!(r && r.width > 0 && r.height > 0),',
          '    count: opts.length,',
          '    disabled: opts.map((o) => !!(o.disabled || o.getAttribute("aria-disabled") === "true")),',
          '    classes: opts.map((o) => o.className)',
          '  };',
          '})()',
        ].join('\n'));
        if (post && post.present && post.text.length > 0) break;
        await sleep(200);
      }
      const feedbackOk = !!(post && post.present && post.text.length > 0 && post.visible);
      check('UI-06', feedbackOk, feedbackOk
        ? '.quiz-feedback visible, text=' + JSON.stringify(post.text.slice(0, 180))
        : 'no visible non-empty .quiz-feedback after click (present=' + !!(post && post.present) + ', visible=' + !!(post && post.visible) + ', textLen=' + (post ? post.text.length : 0) + ')');
      const disabledCount = post ? post.disabled.filter(Boolean).length : 0;
      const disabledOk = !!(post && post.count === 4 && post.disabled.every(Boolean));
      check('UI-07', disabledOk, 'after click .quiz-option disabled ' + disabledCount + '/' + (post ? post.count : 0) + ' via disabled or aria-disabled' + (post ? '; classes=' + JSON.stringify(post.classes) : ''));
    }

    check('UI-08', snap.diagramCount >= 1 && snap.svgCount >= 1 && snap.svgOuterLen > 34,
      '.diagram-card count=' + snap.diagramCount + ', svg count=' + snap.svgCount + ', svg chars=' + snap.svgOuterLen + ', viewBox=' + JSON.stringify(snap.svgViewBox) + ', size=' + JSON.stringify(snap.svgRect));
    const noScript = snap.svgCount >= 1 && snap.svgHasScriptEl === 0 && snap.svgHasScriptText === false && snap.dcardHasScriptEl === 0;
    check('UI-09', noScript,
      'svg <script> elements=' + snap.svgHasScriptEl + ', svg has script text=' + snap.svgHasScriptText + ', .diagram-card script elements=' + snap.dcardHasScriptEl + ', svg on* attrs=' + snap.svgOnAttrs + ', javascript: urls=' + snap.svgJsUrls);
    if (snap.svgOnAttrs || snap.svgJsUrls) note('WARNING: SVG has inline event handlers or javascript: URLs (not failed by this test, review sanitizer)');

    let shotInfo;
    try { shotInfo = await captureAnswerShot(cdp, ev); }
    catch (e) { shotInfo = { ok: false, why: e.message || String(e) }; }
    check('UI-10', !!(shotInfo && shotInfo.ok), shotInfo && shotInfo.ok
      ? 'saved ' + SHOT_PATH + ' (' + shotInfo.bytes + ' bytes, ' + shotInfo.dims + ')'
      : 'screenshot failed: ' + ((shotInfo && shotInfo.why) || 'unknown'));

    if (pageErrors.length) note('page console errors/exceptions: ' + JSON.stringify(pageErrors.slice(0, 6)));
    else note('page console errors/exceptions: none');
    return results.slice(startIndex).every((r) => r.ok);
  } catch (e) {
    check('UI-ERR', false, 'unexpected UI flow error: ' + (e && e.stack ? String(e.stack).split('\n')[0] : String(e)));
    return false;
  } finally {
    cdp.close();
  }
}

async function main() {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) { usage(); return 0; }
  const apiOnly = args.includes('--api-only');
  const uiOnly = args.includes('--ui-only');
  if (apiOnly && uiOnly) { console.error('Use either --api-only or --ui-only, not both.'); return 2; }
  let apiOk = true;
  if (!uiOnly) {
    apiOk = await runApiCheck();
    if (!apiOk && !apiOnly) {
      console.log('\nAPI contract check failed - skipping UI flow (use --ui-only to force UI-only).');
    }
  }
  if (!apiOnly && (uiOnly || apiOk)) await runUiCheck();
  const failed = results.filter((r) => !r.ok);
  console.log('\n================ SUMMARY ================');
  for (const f of failed) console.log('FAILED ' + f.id + ': ' + f.detail);
  console.log('RESULT: ' + (failed.length ? 'FAIL' : 'PASS') + ' (' + (results.length - failed.length) + '/' + results.length + ' checks passed)');
  return failed.length ? 1 : 0;
}

if (require.main === module) {
  main().then((code) => { process.exitCode = code; }).catch((e) => {
    console.error('FATAL ' + (e && e.stack ? e.stack : e));
    process.exitCode = 1;
  });
}
