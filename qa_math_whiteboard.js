#!/usr/bin/env node
/* Browser QA for the automatic working whiteboard.
 * Checks subject detection, auto-open for Math / Physics / Chemistry, the
 * desktop docked split layout, drawing tools, Check my work upload wiring,
 * the answer rail entry, New chat reset, translations, dark paper, medium
 * overlay drawer and the 390 px bottom sheet.
 * Usage: ZIVO_URL=http://127.0.0.1:8792 CDP_URL=http://127.0.0.1:9334 node qa_math_whiteboard.js
 */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_math_whiteboard_qa';
fs.mkdirSync(OUT, { recursive: true });

let passed = 0, failed = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 1400)));
  if (ok) passed++; else { failed++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const INIT_SCRIPT = `(() => {
  try {
    const n = (Number(sessionStorage.getItem('wbPageToken')) || 0) + 1;
    sessionStorage.setItem('wbPageToken', String(n));
    window.__wbPageToken = n;
  } catch (e) { window.__wbPageToken = 1; }
  const orig = window.fetch;
  window.fetch = function (input, init) {
    const u = String(input && input.url || input);
    if (/\\/api\\/sessions(?:\\?.*)?$/.test(u)) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true, sessions: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (/\\/api\\/study\\/next_questions$/.test(u)) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true, questions: ['What is the next step?', 'How would you check it?', 'Where could a sign slip happen?'] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return orig.apply(this, arguments);
  };
})();`;

const SETUP_MOCK = `(() => {
  try { readinessState.data = { ready: true, subsystems: { pi_tutor: { ok: true } } }; } catch (e) {}
  window.__wbQa = { calls: [], mode: 'pending', resolve: null, handlers: null, seq: 100 };
  window.__wbQaPayload = function (reply, id) {
    return {
      ok: true, session_id: 'qa-whiteboard', assistant_message_id: id, user_message_id: id - 100,
      session_title: 'Working whiteboard QA', reply: reply, quiz: null, diagram: null, diagram_job: null,
      audio_b64: null, reasoning_effort: 'max', reasoning_why: 'math problem', reasoning_mode: 'auto',
      sources: [], blocks: [], review_items: [], tools_used: [], compactions: [], memory: null,
      speech_timing: null, speech_segments: null, speech_part: null, speech_more: false,
      answer_cache: { hit: false, stored: false }, tts_error: null, voice_speed: 1.0
    };
  };
  window.ZivoEta.chatAsync = function (reqBody, handlers) {
    window.__wbQa.calls.push(JSON.parse(JSON.stringify(reqBody || {})));
    window.__wbQa.handlers = handlers;
    if (window.__wbQa.mode === 'auto') {
      const id = ++window.__wbQa.seq;
      const text = String(reqBody && reqBody.text || '');
      let reply = 'Here is a clear worked answer with each step shown, so you can check your own method and finish the final line.';
      if (/whiteboard working/.test(text)) reply = 'Your first line is right. On line two, check the sign when you move the 5 across the equals sign. What do you get now?';
      else if (/sky.*blue/.test(text)) reply = 'Sunlight scatters off tiny air molecules, and blue light scatters more strongly than red light, so the sky looks blue.';
      else if (/force/.test(text)) reply = 'Using Newton second law, force equals mass times acceleration, so multiply 5 kg by 2 m/s^2.';
      else if (/H2 \\+ O2/.test(text)) reply = 'Count each kind of atom on both sides, then adjust coefficients until hydrogen and oxygen balance.';
      return Promise.resolve({ ok: true, status: 200, j: window.__wbQaPayload(reply, id) });
    }
    return new Promise(function (resolve) {
      window.__wbQa.resolve = function (reply) {
        const id = ++window.__wbQa.seq;
        resolve({ ok: true, status: 200, j: window.__wbQaPayload(reply || 'Here is the answer with every step explained clearly.', id) });
      };
    });
  };
  return true;
})();`;

async function loadPage(c, theme, extra) {
  const APP = process.env.ZIVO_URL;
  const origin = await c.ev('location.origin').catch(() => '');
  if (origin !== APP) {
    await c.send('Page.navigate', { url: APP + '/' });
    await c.waitFor(`location.origin === ${JSON.stringify(APP)} && document.readyState === "complete"`, 15000);
    await sleep(350);
  }
  let prev = 0;
  try { prev = await c.ev(`Number(sessionStorage.getItem('wbPageToken')) || 0`); } catch (e) { prev = 0; }
  await c.load(theme || 'light', '', Object.assign({ 'zivo-starter-dismissed': '1', 'zivo-speak-replies': '0' }, extra || {}));
  const ready = await c.waitFor(`location.origin === ${JSON.stringify(APP)} && Number(sessionStorage.getItem('wbPageToken')) > ${Number(prev)} && typeof window.ZivoStudyChat === "object" && typeof window.ZivoWhiteboard === "object" && !!document.getElementById("zsWhiteboard")`, 15000);
  await sleep(450);
  await c.ev(SETUP_MOCK);
  return ready;
}
async function setComposer(c, text) {
  await c.ev(`(() => {
    const i = document.getElementById('input');
    i.value = ${JSON.stringify(text)};
    i.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  await sleep(80);
}
async function clickSend(c) { await c.ev(`document.getElementById('sendBtn').click(); true`); }
async function pressEnter(c) {
  await c.ev(`(() => {
    const i = document.getElementById('input');
    i.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }));
    return true;
  })()`);
}
async function sendForTest(c, text, how) {
  await setComposer(c, text);
  if (how === 'enter') await pressEnter(c); else await clickSend(c);
}
async function boardState(c) { return c.ev('window.ZivoWhiteboard.getState()'); }

(async () => {
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.send('Page.addScriptToEvaluateOnNewDocument', { source: INIT_SCRIPT });
    await c.viewport(1440, 900, false, 1);

    /* ── 1. Boot + detection ─────────────────────────────────────────── */
    const ready = await loadPage(c, 'light');
    check('shell and the one shared whiteboard module boot cleanly', ready);

    const cases = [
      ['Solve 2x + 5 = 13.', 'math'],
      ['What is 15% of 200?', 'math'],
      ['Factorise x^2 - 5x + 6.', 'math'],
      ['Find the area of a circle with radius 7 cm.', 'math'],
      ['Differentiate y = 3x^2 + 2x.', 'math'],
      ['2x - 3 > 7', 'math'],
      ['Resuelve la ecuación 3x - 4 = 11.', 'math'],
      ['¿Cuál es el área de un círculo de radio 7?', 'math'],
      ['A 5 kg box accelerates at 2 m/s^2. Find the net force.', 'physics'],
      ['A train travels 80 km/h for 2 hours. How far does it go?', 'physics'],
      ['Calculate the kinetic energy of a 4 kg ball moving at 3 m/s.', 'physics'],
      ['A 10 ohm resistor has 5 V across it. Find the current.', 'physics'],
      ['A ball is dropped from 45 m. How long does it take to reach the ground?', 'physics'],
      ['An object has mass 10 kg and acceleration 3 m/s2. Calculate the force.', 'physics'],
      ['Balance the equation: H2 + O2 -> H2O', 'chemistry'],
      ['How many moles are in 36 g of water?', 'chemistry'],
      ['Calculate the molarity of 0.5 mol NaCl in 2 L of solution.', 'chemistry'],
      ['Find the pH of a 0.01 M HCl solution.', 'chemistry'],
      ['What is the limiting reagent when 4 mol H2 reacts with 2 mol O2?', 'chemistry'],
      ['Calculate the molar mass of NaCl.', 'chemistry'],
      ['Calculate the number of moles in 18 g of water.', 'chemistry'],
      ['Why is the sky blue?', null],
      ['Teach me basic Spanish', null],
      ['Quiz me on animals', null],
      ['Who invented calculus?', null],
      ['What is the history of algebra?', null],
      ['Explain photosynthesis.', null],
      ['What is the speed of light?', null],
      ['What is a derivative?', null],
      ['What is the area of India?', null],
      ['Why does a moving object keep moving?', null],
      ['Write a Python function to calculate the area of a circle.', null]
    ];
    const detected = await c.ev(`(() => {
      const d = window.ZivoWhiteboard.detectSubject;
      return ${JSON.stringify(cases.map(x => x[0]))}.map(q => d(q));
    })()`);
    const badDetect = cases.map((x, i) => ({ q: x[0], expected: x[1], got: detected[i] })).filter(x => x.expected !== x.got);
    check('subject detection covers Math, Physics and Chemistry and ignores ordinary questions', badDetect.length === 0, JSON.stringify(badDetect));

    /* ── 2. A Math question auto-opens the docked board while Zivo thinks ── */
    await sendForTest(c, 'Solve 2x + 5 = 13.', 'click');
    const autoOpened = await c.waitFor(`window.ZivoWhiteboard.isOpen() && window.__wbQa.calls.length === 1 && !document.getElementById('zsWhiteboard').hidden`, 5000);
    await sleep(360);
    const desktop = await c.ev(`(() => {
      const p = document.getElementById('zsWhiteboard');
      const s = document.getElementById('zsWbStage');
      const cv = document.getElementById('zsWbCanvas');
      const main = document.getElementById('mainContent').getBoundingClientRect();
      const comp = document.querySelector('.composer').getBoundingClientRect();
      const pr = p.getBoundingClientRect();
      const sr = s.getBoundingClientRect();
      const bd = document.getElementById('zsWbBackdrop');
      return {
        state: window.ZivoWhiteboard.getState(),
        title: document.getElementById('zsWbTitle').textContent,
        qText: document.getElementById('zsWbQuestion').textContent.replace(/\\s+/g, ' ').trim(),
        qHidden: document.getElementById('zsWbQuestion').hidden,
        ariaModal: p.getAttribute('aria-modal'),
        role: p.getAttribute('role'),
        bodyClass: document.body.className,
        panel: { left: Math.round(pr.left), right: Math.round(pr.right), top: Math.round(pr.top), bottom: Math.round(pr.bottom), width: Math.round(pr.width) },
        main: { left: Math.round(main.left), right: Math.round(main.right), width: Math.round(main.width) },
        composer: { left: Math.round(comp.left), right: Math.round(comp.right), width: Math.round(comp.width) },
        stage: { w: Math.round(sr.width), h: Math.round(sr.height) },
        canvas: { w: cv.width, h: cv.height },
        backdropDisplay: getComputedStyle(bd).display,
        emptyHidden: document.querySelector('.zs-wb-empty').hidden,
        checkDisabled: document.getElementById('zsWbCheck').disabled,
        userRows: document.querySelectorAll('#thread .msg.user').length,
        aiRows: document.querySelectorAll('#thread .msg.ai:not(.streaming-answer):not(.is-working)').length,
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('a Math question opens the Math whiteboard before the reply finishes',
      autoOpened && desktop.state.open && desktop.state.auto && desktop.state.subject === 'math' && desktop.title === 'Math whiteboard' &&
      /Solve 2x \+ 5 = 13\./.test(desktop.qText) && !desktop.qHidden && desktop.state.question === 'Solve 2x + 5 = 13.' &&
      desktop.userRows === 1 && desktop.aiRows === 0, JSON.stringify(desktop));
    check('desktop board docks beside chat and shifts the thread and composer without covering them',
      desktop.state.docked && desktop.role === 'dialog' && desktop.ariaModal === 'false' && desktop.backdropDisplay === 'none' &&
      desktop.panel.right === 1428 && desktop.panel.top === 12 && desktop.panel.bottom === 888 &&
      desktop.panel.left >= desktop.main.right - 1 && desktop.panel.left >= desktop.composer.right + 8 &&
      desktop.main.width > 520 && desktop.composer.width > 480 && !desktop.overflow, JSON.stringify(desktop));
    check('paper canvas is sized to the panel and starts empty with Check gated until a stroke',
      desktop.stage.w > 300 && desktop.stage.h > 350 && desktop.canvas.w === desktop.stage.w && desktop.canvas.h === desktop.stage.h &&
      desktop.emptyHidden === false && desktop.checkDisabled === true && /zs-wb-open/.test(desktop.bodyClass), JSON.stringify(desktop));
    await c.shot('01-math-desktop');

    const beforePixels = await c.ev(`document.getElementById('zsWbCanvas').toDataURL('image/png').length`);
    await c.ev(`window.__wbQa.resolve('To solve 2x + 5 = 13, subtract 5 from both sides to get 2x = 8, then divide by 2 so x = 4. Substitute 4 back into the original equation to confirm both sides match.'); true`);
    const firstReply = await c.waitFor(`!!document.querySelector('#thread .msg.ai[data-message-id]') && !!document.querySelector('#thread .zs-action[data-zs-action="whiteboard"]')`, 6000);
    const rail = await c.ev(`(() => {
      const labels = [...document.querySelectorAll('#thread .zs-action')].filter(b => !b.closest('.zs-stick-more-menu')).map(b => b.textContent.trim());
      const active = [...document.querySelectorAll('#thread .msg.ai')].filter(r => !r.classList.contains('is-working') && !r.classList.contains('streaming-answer')).length;
      return { labels, active, boardOpen: window.ZivoWhiteboard.isOpen(), reply: (document.querySelector('#thread .msg.ai .ai-text') || {}).textContent || '' };
    })()`);
    check('the answer keeps the docked board open and adds a Whiteboard action to Make it stick',
      firstReply && rail.labels.join('|') === 'Quick check|Flashcards|Diagram|Whiteboard|Listen|More' && rail.active === 1 && rail.boardOpen && /x = 4/.test(rail.reply), JSON.stringify(rail));

    /* ── 3. Drawing tools ─────────────────────────────────────────────── */
    const drawResult = await c.ev(`(() => {
      const cv = document.getElementById('zsWbCanvas');
      const r = cv.getBoundingClientRect();
      const ev = (type, x, y) => new PointerEvent(type, { pointerId: 7, pointerType: 'mouse', button: 0, buttons: type === 'pointerup' ? 0 : 1, clientX: r.left + r.width * x, clientY: r.top + r.height * y, bubbles: true, cancelable: true });
      const stroke = pts => {
        cv.dispatchEvent(ev('pointerdown', pts[0][0], pts[0][1]));
        pts.slice(1, -1).forEach(p => cv.dispatchEvent(ev('pointermove', p[0], p[1])));
        const last = pts[pts.length - 1];
        cv.dispatchEvent(ev('pointerup', last[0], last[1]));
      };
      stroke([[0.18, 0.2], [0.28, 0.24], [0.36, 0.34], [0.42, 0.48]]);
      return { state: window.ZivoWhiteboard.getState(), checkDisabled: document.getElementById('zsWbCheck').disabled, emptyHidden: document.querySelector('.zs-wb-empty').hidden, undoDisabled: document.querySelector('.zs-wb-tool[aria-label="Undo"]').disabled, clearDisabled: document.querySelector('.zs-wb-tool[aria-label="Clear"]').disabled };
    })()`);
    const afterPixels = await c.ev(`document.getElementById('zsWbCanvas').toDataURL('image/png').length`);
    check('pointer drawing paints ink, hides the empty hint and enables Check, Undo and Clear',
      drawResult.state.strokes === 1 && drawResult.checkDisabled === false && drawResult.emptyHidden === true && drawResult.undoDisabled === false && drawResult.clearDisabled === false &&
      drawResult.state.color === '#172317' && afterPixels > beforePixels + 200, JSON.stringify({ drawResult, beforePixels, afterPixels }));

    const tools = await c.ev(`(() => {
      const cv = document.getElementById('zsWbCanvas');
      const r = cv.getBoundingClientRect();
      const ev = (type, x, y) => new PointerEvent(type, { pointerId: 8, pointerType: 'mouse', button: 0, buttons: type === 'pointerup' ? 0 : 1, clientX: r.left + r.width * x, clientY: r.top + r.height * y, bubbles: true, cancelable: true });
      const stroke = pts => {
        cv.dispatchEvent(ev('pointerdown', pts[0][0], pts[0][1]));
        pts.slice(1, -1).forEach(p => cv.dispatchEvent(ev('pointermove', p[0], p[1])));
        const last = pts[pts.length - 1];
        cv.dispatchEvent(ev('pointerup', last[0], last[1]));
      };
      const q = s => document.querySelector(s);
      q('button[aria-label="Blue pen"]').click();
      const blue = { color: window.ZivoWhiteboard.getState().color, eraser: window.ZivoWhiteboard.getState().eraser };
      stroke([[0.2, 0.55], [0.4, 0.6], [0.55, 0.52]]);
      q('button[aria-label="Eraser"]').click();
      const eraserOn = { eraser: window.ZivoWhiteboard.getState().eraser, pressed: q('button[aria-label="Eraser"]').getAttribute('aria-pressed') };
      stroke([[0.25, 0.3], [0.3, 0.4], [0.35, 0.5]]);
      const withEraser = window.ZivoWhiteboard.getState().strokes;
      q('button[aria-label="Undo"]').click();
      const afterUndo = window.ZivoWhiteboard.getState().strokes;
      q('button[aria-label="Clear"]').click();
      const afterClear = { strokes: window.ZivoWhiteboard.getState().strokes, emptyHidden: document.querySelector('.zs-wb-empty').hidden, checkDisabled: document.getElementById('zsWbCheck').disabled, undoDisabled: q('button[aria-label="Undo"]').disabled, clearDisabled: q('button[aria-label="Clear"]').disabled };
      q('button[aria-label="Undo"]').click();
      const afterClearUndo = { strokes: window.ZivoWhiteboard.getState().strokes, emptyHidden: document.querySelector('.zs-wb-empty').hidden, checkDisabled: document.getElementById('zsWbCheck').disabled, eraserStillOn: window.ZivoWhiteboard.getState().eraser };
      q('button[aria-label="Ink pen"]').click();
      stroke([[0.55, 0.25], [0.65, 0.28], [0.72, 0.36]]);
      return { blue, eraserOn, withEraser, afterUndo, afterClear, afterClearUndo, final: window.ZivoWhiteboard.getState(), checkText: q('#zsWbCheck .zs-wb-check-label').textContent };
    })()`);
    check('pen colours, eraser, undo and clear (with undo restore) work as real controls',
      tools.blue.color === '#245be0' && tools.blue.eraser === false && tools.eraserOn.eraser === true && tools.eraserOn.pressed === 'true' &&
      tools.withEraser === 3 && tools.afterUndo === 2 && tools.afterClear.strokes === 0 && tools.afterClear.emptyHidden === false &&
      tools.afterClear.checkDisabled === true && tools.afterClear.undoDisabled === false && tools.afterClear.clearDisabled === true &&
      tools.afterClearUndo.strokes === 2 && tools.afterClearUndo.emptyHidden === true && tools.afterClearUndo.checkDisabled === false &&
      tools.final.strokes === 3 && tools.final.color === '#172317' && tools.final.eraser === false && tools.checkText === 'Check my work', JSON.stringify(tools));
    await c.shot('02-tools-drawn');

    /* ── 4. Check my work sends a real PNG through the upload tray ───── */
    await c.ev(`(() => {
      window.__wbUpload = { files: [], items: [], calls: 0 };
      window.ZivoUpload.addFiles = function (files) {
        window.__wbUpload.calls++;
        window.__wbUpload.files = files.map(f => ({ name: f.name, type: f.type, size: f.size }));
        window.__wbUpload.items = [{ name: files[0].name, status: 'ready', id: 'wb-attach-1' }];
        return Promise.resolve([{ status: 'ready' }]);
      };
      window.ZivoUpload.getState = function () { return { items: window.__wbUpload.items.slice(), readyCount: window.__wbUpload.items.length, uploading: false }; };
      window.ZivoUpload.consumeAttachmentIds = function () { const ids = window.__wbUpload.items.map(i => i.id); window.__wbUpload.items = []; return ids; };
      window.ZivoUpload.isUploading = function () { return false; };
      window.__wbQa.mode = 'pending';
      document.getElementById('zsWbCheck').click();
      return true;
    })()`);
    const checkSent = await c.waitFor('window.__wbQa.calls.length === 2', 5000);
    await sleep(250);
    const checkState = await c.ev(`(() => {
      const req = window.__wbQa.calls[1] || {};
      return {
        req, files: window.__wbUpload.files, uploadCalls: window.__wbUpload.calls,
        state: window.ZivoWhiteboard.getState(), bodyOpen: window.ZivoWhiteboard.isOpen(),
        checkLabel: document.querySelector('#zsWbCheck .zs-wb-check-label').textContent,
        checkDisabled: document.getElementById('zsWbCheck').disabled,
        userBubbles: [...document.querySelectorAll('#thread .msg.user .bubble')].map(n => n.textContent)
      };
    })()`);
    check('Check my work exports whiteboard.png, attaches it and asks Zivo for a hint instead of the final answer',
      checkSent && checkState.uploadCalls === 1 && checkState.files.length === 1 && checkState.files[0].name === 'whiteboard.png' &&
      checkState.files[0].type === 'image/png' && checkState.files[0].size > 1000 &&
      Array.isArray(checkState.req.attachments) && checkState.req.attachments[0] === 'wb-attach-1' &&
      /Check my whiteboard working/.test(checkState.req.text) && /Solve 2x \+ 5 = 13\./.test(checkState.req.text) &&
      /first slip/.test(checkState.req.text) && /next-step question/.test(checkState.req.text) && /not give the final answer yet/.test(checkState.req.text) &&
      checkState.bodyOpen && checkState.state.busy === false && checkState.checkLabel === 'Check my work' && checkState.checkDisabled === false &&
      checkState.userBubbles.length === 2 && /Check my whiteboard working/.test(checkState.userBubbles[1]), JSON.stringify(checkState));
    await c.shot('03-check-sent');
    await c.ev(`window.__wbQa.resolve('Your first line is right. On line two, check the sign when you move the 5 across the equals sign. What do you get now?'); true`);
    const secondReply = await c.waitFor(`document.querySelectorAll('#thread .msg.ai').length === 2 && !window.__wbQa.pending`, 6000);
    check('the whiteboard coaching reply lands in the chat while the board stays available',
      secondReply && await c.ev(`window.ZivoWhiteboard.isOpen() && /first line is right/.test(document.querySelectorAll('#thread .msg.ai .ai-text')[1].textContent)`));

    /* ── 5. Close, layout restore, rail re-open, New chat reset ──────── */
    await c.ev(`document.querySelector('.zs-wb-close').click(); true`);
    await sleep(380);
    const closed = await c.ev(`(() => {
      const main = document.getElementById('mainContent').getBoundingClientRect();
      const comp = document.querySelector('.composer-wrap').getBoundingClientRect();
      return { open: window.ZivoWhiteboard.isOpen(), hidden: document.getElementById('zsWhiteboard').hidden, body: document.body.className, mainW: Math.round(main.width), compW: Math.round(comp.width), strokes: window.ZivoWhiteboard.getState().strokes, overflow: document.documentElement.scrollWidth > innerWidth + 1 };
    })()`);
    check('closing the board restores the full-width chat and keeps the drawing for later',
      closed.open === false && closed.hidden === true && !/zs-wb-open/.test(closed.body) && !/zs-wb-modal/.test(closed.body) &&
      closed.mainW > 900 && closed.compW > 700 && closed.strokes === 3 && !closed.overflow, JSON.stringify(closed));
    await c.ev(`document.querySelector('#thread .zs-action[data-zs-action="whiteboard"]').click(); true`);
    await sleep(280);
    const reopened = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), state: window.ZivoWhiteboard.getState(), title: document.getElementById('zsWbTitle').textContent, focused: document.activeElement && document.activeElement.id })`);
    check('the Whiteboard rail action reopens the same board with its drawing and math label intact',
      reopened.open && reopened.state.subject === 'math' && reopened.state.strokes === 3 && reopened.title === 'Math whiteboard' && reopened.state.question === 'Solve 2x + 5 = 13.', JSON.stringify(reopened));

    await c.ev(`window.newChat(); true`);
    await sleep(350);
    const fresh = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), hidden: document.getElementById('zsWhiteboard').hidden, strokes: window.ZivoWhiteboard.getState().strokes, subject: window.ZivoWhiteboard.getState().subject, body: document.body.className, thread: document.querySelectorAll('#thread .msg').length })`);
    check('New chat closes the board and clears its strokes and subject',
      fresh.open === false && fresh.hidden === true && fresh.strokes === 0 && fresh.subject === 'general' && !/zs-wb-open|zs-wb-modal/.test(fresh.body) && fresh.thread === 0, JSON.stringify(fresh));

    /* ── 6. Non-math stays quiet; Physics + Chemistry auto-open via Enter ── */
    await c.ev(`window.__wbQa.mode = 'auto'; window.__wbQa.calls = []; true`);
    await sendForTest(c, 'Why is the sky blue?', 'enter');
    const ordinaryDone = await c.waitFor(`window.__wbQa.calls.length === 1 && document.querySelectorAll('#thread .msg.ai').length === 1`, 5000);
    await sleep(120);
    const ordinary = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), strokes: window.ZivoWhiteboard.getState().strokes, hidden: document.getElementById('zsWhiteboard').hidden, reply: document.querySelector('#thread .msg.ai .ai-text').textContent })`);
    check('an ordinary question never opens the whiteboard and still answers normally',
      ordinaryDone && ordinary.open === false && ordinary.hidden === true && ordinary.strokes === 0 && /blue light scatters/.test(ordinary.reply), JSON.stringify(ordinary));

    await sendForTest(c, 'A 5 kg box accelerates at 2 m/s^2. Find the net force.', 'enter');
    const physicsOpen = await c.waitFor(`window.ZivoWhiteboard.isOpen() && window.ZivoWhiteboard.getState().subject === 'physics' && window.__wbQa.calls.length === 2 && document.querySelectorAll('#thread .msg.ai').length === 2`, 5000);
    await sleep(200);
    const physics = await c.ev(`({ state: window.ZivoWhiteboard.getState(), title: document.getElementById('zsWbTitle').textContent, qLabel: document.querySelector('.zs-wb-question-label').textContent, qText: document.querySelector('.zs-wb-question-text').textContent })`);
    check('a Physics problem opens the Physics whiteboard automatically',
      physicsOpen && physics.state.subject === 'physics' && physics.title === 'Physics whiteboard' && /A 5 kg box accelerates/.test(physics.qText) && physics.qLabel === 'Question for your physics', JSON.stringify(physics));

    await c.ev(`(() => {
      const cv = document.getElementById('zsWbCanvas');
      const r = cv.getBoundingClientRect();
      const ev = (type, x, y) => new PointerEvent(type, { pointerId: 11, pointerType: 'pen', button: 0, buttons: type === 'pointerup' ? 0 : 1, clientX: r.left + r.width * x, clientY: r.top + r.height * y, bubbles: true, cancelable: true });
      cv.dispatchEvent(ev('pointerdown', 0.2, 0.2));
      cv.dispatchEvent(ev('pointermove', 0.35, 0.3));
      cv.dispatchEvent(ev('pointerup', 0.4, 0.4));
      return true;
    })()`);
    await sendForTest(c, 'Balance the equation: H2 + O2 -> H2O', 'enter');
    const chemistryOpen = await c.waitFor(`window.ZivoWhiteboard.isOpen() && window.ZivoWhiteboard.getState().subject === 'chemistry' && window.__wbQa.calls.length === 3 && document.querySelectorAll('#thread .msg.ai').length === 3`, 5000);
    await sleep(220);
    const chemistry = await c.ev(`({ state: window.ZivoWhiteboard.getState(), title: document.getElementById('zsWbTitle').textContent, qLabel: document.querySelector('.zs-wb-question-label').textContent, qText: document.querySelector('.zs-wb-question-text').textContent })`);
    check('a Chemistry equation switches the open board to Chemistry and preserves the working',
      chemistryOpen && chemistry.state.subject === 'chemistry' && chemistry.title === 'Chemistry whiteboard' &&
      chemistry.qLabel === 'Question for your chemistry' && /H2 \+ O2/.test(chemistry.qText) && chemistry.state.strokes === 1, JSON.stringify(chemistry));
    await c.shot('03b-chemistry-desktop');

    /* ── 7. Translation ───────────────────────────────────────────────── */
    await c.ev(`window.newChat(); true`);
    await sleep(250);
    const es = await c.ev(`(async () => {
      await window.ZivoI18n.setLang('es');
      await new Promise(r => setTimeout(r, 80));
      window.ZivoWhiteboard.open({ subject: 'math', question: 'Resuelve 2x + 5 = 13.' });
      const out = {
        title: document.getElementById('zsWbTitle').textContent,
        check: document.querySelector('#zsWbCheck .zs-wb-check-label').textContent,
        eraser: document.querySelector('button[aria-label="Borrador"]') ? true : false,
        close: document.querySelector('.zs-wb-close').getAttribute('aria-label'),
        hint: document.querySelector('.zs-wb-hint').textContent
      };
      window.ZivoWhiteboard.close();
      await window.ZivoI18n.setLang('en');
      await new Promise(r => setTimeout(r, 80));
      return out;
    })()`);
    check('whiteboard chrome follows the chosen UI language',
      es.title === 'Pizarra de matemáticas' && es.check === 'Revisar mi trabajo' && es.eraser && es.close === 'Cerrar pizarra' && /Zivo revisa tu trabajo/.test(es.hint), JSON.stringify(es));

    /* ── 8. Dark desktop paper ────────────────────────────────────────── */
    await c.viewport(1440, 900, false, 1);
    const darkReady = await loadPage(c, 'dark');
    await sleep(200);
    await c.ev(`window.ZivoWhiteboard.open({ subject: 'math', question: 'Solve 2x + 5 = 13.' }); true`);
    await sleep(360);
    const dark = await c.ev(`(() => {
      const panel = document.getElementById('zsWhiteboard');
      const stage = document.getElementById('zsWbStage');
      const cv = document.getElementById('zsWbCanvas');
      const main = document.getElementById('mainContent').getBoundingClientRect();
      const comp = document.querySelector('.composer-wrap').getBoundingClientRect();
      const pr = panel.getBoundingClientRect();
      const pcs = getComputedStyle(panel);
      const scs = getComputedStyle(stage);
      const ccs = getComputedStyle(cv);
      return {
        theme: document.documentElement.getAttribute('data-theme'),
        panelBg: pcs.backgroundColor, panelColor: pcs.color,
        stageBg: scs.backgroundColor, canvasBg: ccs.backgroundColor,
        stageW: Math.round(stage.getBoundingClientRect().width), canvasW: cv.width, canvasH: cv.height,
        docked: window.ZivoWhiteboard.getState().docked, gap: Math.round(pr.left - Math.max(main.right, comp.right)),
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('dark mode keeps the shell dark while the whiteboard paper and canvas stay pure white',
      darkReady && dark.theme === 'dark' && dark.stageBg === 'rgb(255, 255, 255)' && dark.canvasBg === 'rgb(255, 255, 255)' &&
      dark.panelBg !== 'rgb(255, 255, 255)' && dark.panelColor !== 'rgb(23, 35, 23)' && dark.docked && dark.gap >= 0 && dark.canvasW === dark.stageW && !dark.overflow, JSON.stringify(dark));
    await c.shot('04-dark-desktop');
    await c.ev(`document.querySelector('.zs-wb-close').click(); true`);

    /* ── 9. Medium desktop overlay drawer at 1024 ────────────────────── */
    await c.viewport(1024, 768, false, 1);
    const midReady = await loadPage(c, 'light');
    await sendForTest(c, 'Solve 2x + 5 = 13.', 'click');
    const midOpened = await c.waitFor(`window.ZivoWhiteboard.isOpen() && window.__wbQa.calls.length === 1`, 5000);
    await sleep(300);
    const mid = await c.ev(`(() => {
      const p = document.getElementById('zsWhiteboard');
      const pr = p.getBoundingClientRect();
      const bd = document.getElementById('zsWbBackdrop');
      return { state: window.ZivoWhiteboard.getState(), panel: { left: Math.round(pr.left), right: Math.round(pr.right), top: Math.round(pr.top), bottom: Math.round(pr.bottom), width: Math.round(pr.width) }, ariaModal: p.getAttribute('aria-modal'), backdrop: getComputedStyle(bd).display, body: document.body.className, overflow: document.documentElement.scrollWidth > innerWidth + 1 };
    })()`);
    check('medium screens use a right-side drawer with backdrop and modal semantics',
      midReady && midOpened && mid.state.open && mid.state.docked === false && mid.ariaModal === 'true' && mid.backdrop !== 'none' &&
      /zs-wb-modal/.test(mid.body) && mid.panel.top === 10 && mid.panel.bottom === 758 && mid.panel.width >= 360 && mid.panel.width <= 470 && !mid.overflow, JSON.stringify(mid));
    await c.shot('04b-medium-drawer');
    await c.ev(`document.getElementById('zsWbBackdrop').click(); true`);
    await sleep(160);
    check('tapping the medium backdrop closes the drawer', await c.ev(`!window.ZivoWhiteboard.isOpen() && !/zs-wb-open|zs-wb-modal/.test(document.body.className)`));
    await c.ev(`window.__wbQa.resolve('Here is the step-by-step solution and check.'); true`);
    await sleep(250);

    /* ── 10. Phone bottom sheet: auto-open, close, rail, Check closes ── */
    await c.viewport(390, 844, true, 2);
    const phoneReady = await loadPage(c, 'light');
    await sendForTest(c, 'A 5 kg box accelerates at 2 m/s^2. Find the net force.', 'click');
    const phoneOpened = await c.waitFor(`window.ZivoWhiteboard.isOpen() && window.__wbQa.calls.length === 1`, 5000);
    await sleep(320);
    const phone = await c.ev(`(() => {
      const p = document.getElementById('zsWhiteboard');
      const s = document.getElementById('zsWbStage');
      const cv = document.getElementById('zsWbCanvas');
      const pr = p.getBoundingClientRect();
      const sr = s.getBoundingClientRect();
      const bd = document.getElementById('zsWbBackdrop');
      return {
        state: window.ZivoWhiteboard.getState(), title: document.getElementById('zsWbTitle').textContent,
        panel: { left: Math.round(pr.left), right: Math.round(pr.right), top: Math.round(pr.top), bottom: Math.round(pr.bottom), width: Math.round(pr.width), height: Math.round(pr.height) },
        stage: { w: Math.round(sr.width), h: Math.round(sr.height) }, canvas: { w: cv.width, h: cv.height },
        ariaModal: p.getAttribute('aria-modal'), backdrop: getComputedStyle(bd).display, body: document.body.className,
        active: document.activeElement && document.activeElement.id, overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('phone uses a bottom sheet with a large paper canvas and modal semantics',
      phoneReady && phoneOpened && phone.state.open && phone.state.docked === false && phone.title === 'Physics whiteboard' &&
      phone.panel.left === 0 && phone.panel.width === 390 && phone.panel.bottom === 844 && phone.panel.top > 100 &&
      phone.stage.w > 320 && phone.stage.h > 350 && phone.canvas.w === phone.stage.w * 2 && phone.canvas.h === phone.stage.h * 2 &&
      phone.ariaModal === 'true' && phone.backdrop !== 'none' && /zs-wb-modal/.test(phone.body) && phone.active === 'zsWbCanvas' && !phone.overflow, JSON.stringify(phone));
    await c.shot('05-mobile-physics-sheet');

    await c.ev(`(() => {
      const cv = document.getElementById('zsWbCanvas');
      const r = cv.getBoundingClientRect();
      const ev = (type, x, y) => new PointerEvent(type, { pointerId: 21, pointerType: 'touch', button: 0, buttons: type === 'pointerup' ? 0 : 1, clientX: r.left + r.width * x, clientY: r.top + r.height * y, bubbles: true, cancelable: true });
      cv.dispatchEvent(ev('pointerdown', 0.22, 0.25));
      cv.dispatchEvent(ev('pointermove', 0.38, 0.34));
      cv.dispatchEvent(ev('pointermove', 0.5, 0.48));
      cv.dispatchEvent(ev('pointerup', 0.55, 0.58));
      return true;
    })()`);
    await sleep(100);
    await c.shot('05b-mobile-drawn');
    await c.ev(`window.__wbQa.resolve('Newton second law says force equals mass times acceleration, so 5 kg times 2 m/s^2 gives 10 N. Draw the free-body diagram with the applied force, weight and normal force, then check the direction of each arrow.'); true`);
    const phoneAnswered = await c.waitFor(`document.querySelectorAll('#thread .msg.ai[data-message-id]').length === 1 && !!document.querySelector('#thread .zs-action[data-zs-action="whiteboard"]')`, 6000);
    await c.ev(`document.querySelector('.zs-wb-close').click(); true`);
    await sleep(220);
    const phoneClosed = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), hidden: document.getElementById('zsWhiteboard').hidden, body: document.body.className, strokes: window.ZivoWhiteboard.getState().strokes, overflow: document.documentElement.scrollWidth > innerWidth + 1, replyVisible: !!document.querySelector('#thread .msg.ai .ai-text') && document.querySelector('#thread .msg.ai .ai-text').getBoundingClientRect().height > 10 })`);
    check('closing the phone sheet reveals the answer and keeps the drawing for the rail action',
      phoneAnswered && phoneClosed.open === false && phoneClosed.hidden === true && !/zs-wb-open|zs-wb-modal/.test(phoneClosed.body) && phoneClosed.strokes === 1 && phoneClosed.replyVisible && !phoneClosed.overflow, JSON.stringify(phoneClosed));

    await c.ev(`(() => { const b = document.querySelector('#thread .zs-action[data-zs-action="whiteboard"]'); if (b) b.click(); return true; })()`);
    await sleep(260);
    const phoneReopen = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), state: window.ZivoWhiteboard.getState(), title: document.getElementById('zsWbTitle').textContent, active: document.activeElement && document.activeElement.id })`);
    check('the phone rail Whiteboard button reopens the sheet with the Physics drawing intact',
      phoneReopen.open && phoneReopen.state.subject === 'physics' && phoneReopen.state.strokes === 1 && phoneReopen.title === 'Physics whiteboard' && phoneReopen.active === 'zsWbCanvas', JSON.stringify(phoneReopen));

    // On the phone, Check my work sends and then closes the sheet so feedback is visible.
    await c.ev(`(() => {
      window.__wbUpload = { files: [], items: [], calls: 0 };
      window.ZivoUpload.addFiles = function (files) {
        window.__wbUpload.calls++;
        window.__wbUpload.files = files.map(f => ({ name: f.name, type: f.type, size: f.size }));
        window.__wbUpload.items = [{ name: files[0].name, status: 'ready', id: 'wb-phone-1' }];
        return Promise.resolve([{ status: 'ready' }]);
      };
      window.ZivoUpload.getState = function () { return { items: window.__wbUpload.items.slice(), readyCount: window.__wbUpload.items.length, uploading: false }; };
      window.ZivoUpload.consumeAttachmentIds = function () { const ids = window.__wbUpload.items.map(i => i.id); window.__wbUpload.items = []; return ids; };
      window.ZivoUpload.isUploading = function () { return false; };
      window.__wbQa.mode = 'pending';
      document.getElementById('zsWbCheck').click();
      return true;
    })()`);
    const phoneCheckSent = await c.waitFor('window.__wbQa.calls.length === 2', 5000);
    await sleep(260);
    const phoneCheck = await c.ev(`({ open: window.ZivoWhiteboard.isOpen(), hidden: document.getElementById('zsWhiteboard').hidden, body: document.body.className, req: window.__wbQa.calls[1] || {}, files: window.__wbUpload.files, overflow: document.documentElement.scrollWidth > innerWidth + 1 })`);
    check('phone Check my work sends the whiteboard image and closes the sheet to show feedback',
      phoneCheckSent && phoneCheck.open === false && phoneCheck.hidden === true && !/zs-wb-open|zs-wb-modal/.test(phoneCheck.body) &&
      phoneCheck.files[0] && phoneCheck.files[0].name === 'whiteboard.png' && Array.isArray(phoneCheck.req.attachments) && phoneCheck.req.attachments[0] === 'wb-phone-1' &&
      /for this physics question/.test(phoneCheck.req.text || '') && !phoneCheck.overflow, JSON.stringify(phoneCheck));
    await c.ev(`window.__wbQa.resolve('Your free-body diagram is right. Next, check the direction of the friction arrow.'); true`);
    await sleep(400);
    await c.shot('06-mobile-answered');

    check('no runtime exceptions or console errors during the whiteboard QA', c.errors.length === 0 && c.consoleErrors.length === 0, JSON.stringify(c.errors.concat(c.consoleErrors)).slice(0, 800));
  } catch (e) {
    failed++; failures.push('script error: ' + (e && e.stack || e));
    console.log('FAIL  script error: ' + (e && e.stack || e));
  } finally {
    await c.close();
  }
  console.log('\n' + passed + ' passed, ' + failed + ' failed');
  if (failed) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exit(1); }
})();
