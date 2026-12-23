#!/usr/bin/env node
/* Reasoning selector + smart Auto QA:
 *  - default Auto pill in the composer (aria-label Reasoning: Auto, smart title), menu with
 *    4 radio options (Auto Smart, Low, High, Max), descriptions, alertdialog-free menu roles,
 *    roving keyboard focus, Escape close + focus return, outside click, mutual exclusion with
 *    the appearance and dictation popovers;
 *  - choosing High updates label, aria-label, title, localStorage, checkmark, toast and focus;
 *    manual High is sent as reasoning_effort:'high' and the reply shows "high reasoning" with
 *    Manual choice title + mode; preference persists across reload;
 *  - Auto omits reasoning_effort from /api/chat, shows initial "Auto thinking", then the
 *    /api/progress effort updates the live trace to Low/High/Max thinking with Auto reason
 *    title; mocked replies carry reasoning_effort/mode/why and show the matching reason tag
 *    with Auto picked title and preserved Copy/Download;
 *  - low for "thanks!", high for "Why does ice float?", max for a step-by-step algebra
 *    question; UI shows distinct smart choices for each question in the same thread;
 *  - clicking the pill or its options inside voice mode keeps voice mode open (no composer
 *    click leak); closing via performExitVoiceMode restores;
 *  - light desktop, light mobile 390, dark fold 280 (icon-only), short landscape 568x320
 *    menus fit the viewport above the composer with no horizontal overflow; fold keeps input
 *    usable and hides disabled send while empty;
 *  - zero page exceptions and zero console errors.
 * Requires Zivo on ZIVO_URL and Chrome CDP on CDP_URL. All /api/chat and /api/progress calls
 * are mocked in-page; no Postgres fixtures needed.
 */
const fs = require('fs');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_reason_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

(async () => {
  let ws = null;
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
    const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr || 1, mobile: !!mobile });
    const waitFor = async (expr, ms = 7000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async (theme, w, h, dpr, mobile) => {
      await viewport(w, h, dpr, mobile);
      await send('Page.navigate', { url: APP + '/?qa=reasoning' }); await waitReady();
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme || 'dark') + ");localStorage.removeItem('zivo-reasoning');localStorage.removeItem('zivo-voice')}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=reasoning' }); await waitReady();
    };
    const installMock = async () => ev(`(() => {
      window.__rq = { calls: [], polls: 0, plan: { effort: 'low', why: 'quick chat or acknowledgement', mode: 'auto' }, reply: 'Mocked reasoning reply.', holdChat: false, holdProgress: false, resolveChat: null, resolveProgress: null, lastPlan: null };
      window.__origFetchRQ = window.fetch;
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u.indexOf('/api/progress') === 0) {
          window.__rq.polls++;
          const p = window.__rq.plan || { effort: 'low', why: 'quick chat or acknowledgement', mode: 'auto' };
          const body = { ok: true, id: 'mock-reason', phase: 'thinking', thinking: 'Working through the best explanation step by step.', thinking_chars: 54, answer_chars: 0, events: 2, elapsed: 0.3, done: false, effort: p.effort, reasoning_why: p.why, reasoning_mode: p.mode };
          if (window.__rq.holdProgress) {
            window.__rq.holdProgress = false;
            return new Promise(function(resolve) {
              window.__rq.resolveProgress = function() { resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })); };
            });
          }
          return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        if (u === '/api/chat') {
          const req = JSON.parse((opts && opts.body) || '{}');
          window.__rq.calls.push(req);
          const manual = typeof req.reasoning_effort === 'string';
          const plan = manual ? { effort: req.reasoning_effort, why: 'manual selection', mode: 'manual' } : (window.__rq.plan || { effort: 'high', why: 'balanced explanation depth', mode: 'auto' });
          window.__rq.lastPlan = plan;
          const n = window.__rq.calls.length;
          const payload = { ok: true, session_id: req.session_id || 'qa-reason', transcript: req.text || '', reply: window.__rq.reply || 'Mocked reasoning reply.', quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: plan.effort, reasoning_why: plan.why, reasoning_mode: plan.mode, llm_runner: 'pi', timings: {}, dictation: req.dictation || null, assistant_message_id: 970000 + n, user_message_id: 960000 + n, session_title: 'Reasoning test', sources: [], blocks: [], edited: false, edited_message_id: null };
          const make = () => new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } });
          if (window.__rq.holdChat) return new Promise(function(resolve) { window.__rq.resolveChat = function() { resolve(make()); }; });
          return Promise.resolve(make());
        }
        return window.__origFetchRQ.apply(this, arguments);
      };
    })()`);
    const btnSnap = () => ev(`(() => {
      const q = s => document.querySelector(s), r = e => e ? e.getBoundingClientRect() : null, cs = e => e ? getComputedStyle(e) : null;
      const b = q('#reasonBtn'), m = q('#reasonMenu');
      const opts = Array.from(document.querySelectorAll('.reason-opt')).map(o => ({ v: o.dataset.reasoning, checked: o.getAttribute('aria-checked'), tab: o.tabIndex, active: document.activeElement === o, title: (o.querySelector('b') || {}).textContent || '', small: (o.querySelector('small') || {}).textContent || '', smallDisp: o.querySelector('small') ? cs(o.querySelector('small')).display : null, icoDisp: o.querySelector('.reason-opt-ico') ? cs(o.querySelector('.reason-opt-ico')).display : null }));
      const inp = r(q('#input')), comp = r(q('.composer')), br = r(b), mr = r(m), top = r(q('.topbar'));
      return { pref: window.ZivoReasoning ? ZivoReasoning.get() : null, local: (() => { try { return localStorage.getItem('zivo-reasoning'); } catch (e) { return null; } })(),
        label: (q('#reasonLabel') || {}).textContent || '', labelDisp: q('#reasonLabel') ? cs(q('#reasonLabel')).display : null, aria: b.getAttribute('aria-label') || '', title: b.title || '', expanded: b.getAttribute('aria-expanded'), pressed: b.getAttribute('aria-pressed'), hasPopup: b.getAttribute('aria-haspopup'), controls: b.getAttribute('aria-controls'),
        btn: br ? { l: Math.round(br.left), r: Math.round(br.right), t: Math.round(br.top), b: Math.round(br.bottom), w: Math.round(br.width), h: Math.round(br.height) } : null,
        input: inp ? { w: Math.round(inp.width), l: Math.round(inp.left), r: Math.round(inp.right) } : null, comp: comp ? { l: Math.round(comp.left), r: Math.round(comp.right), t: Math.round(comp.top), b: Math.round(comp.bottom), sw: q('.composer').scrollWidth, cw: q('.composer').clientWidth } : null,
        menuHidden: m ? m.hidden : null, menuRole: m ? m.getAttribute('role') : '', menuLabel: m ? m.getAttribute('aria-label') : '', menu: mr ? { l: Math.round(mr.left), r: Math.round(mr.right), t: Math.round(mr.top), b: Math.round(mr.bottom), w: Math.round(mr.width), h: Math.round(mr.height) } : null,
        opts, activeId: document.activeElement ? document.activeElement.id : '', activeOpt: document.activeElement && document.activeElement.classList ? document.activeElement.classList.contains('reason-opt') : false,
        toast: (q('#toast') || {}).textContent || '', toastShow: q('#toast') ? q('#toast').classList.contains('show') : false,
        sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight, topbarB: top ? Math.round(top.bottom) : 0, sendDisp: q('#sendBtn') ? cs(q('#sendBtn')).display : null,
        wait: wait => wait, voiceMode: typeof voiceMode === 'boolean' ? voiceMode : null, voiceOpen: document.body.classList.contains('voice-open') };
    })()`);
    const sendText = async text => ev("(() => { const i=document.getElementById('input'); i.value=" + JSON.stringify(text) + "; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const lastReply = () => ev("(() => { const rows = Array.from(document.querySelectorAll('#thread .msg.ai:not(.is-working)')); const row = rows[rows.length - 1]; if (!row) return null; const tag = row.querySelector('.reason-tag'); const copy = row.querySelector('.reply-copy'); const dl = row.querySelector('.reply-download'); const plays = row.querySelectorAll('.reply-play').length; return { text: (row.querySelector('.ai-text') || {}).textContent || '', tag: tag ? tag.textContent : '', tagTitle: tag ? tag.title : '', tagMode: tag ? (tag.dataset.mode || '') : '', copyDisp: copy ? getComputedStyle(copy).display : '', dlDisp: dl ? getComputedStyle(dl).display : '', plays }; })()");
    const trace = () => ev("(() => { const row = document.querySelector('#thread .msg.ai.is-working'); if (!row) return null; const e = row.querySelector('.work-effort'); const t = row.querySelector('.work-trace'); return { state, effort: e ? e.textContent : '', effortTitle: e ? e.title : '', effortData: e ? (e.dataset.effort || '') : '', phase: row.dataset.phase || '', thinking: t ? t.textContent : '', polls: window.__rq ? window.__rq.polls : 0 }; })()");
    const cleanup = async () => { try { await ev("try{localStorage.removeItem('zivo-reasoning');localStorage.removeItem('zivo-voice');localStorage.setItem('zivo-theme','dark')}catch(e){}; window.fetch = window.__origFetchRQ || window.fetch; true"); } catch (e) {} };

    await send('Page.enable'); await send('Runtime.enable');

    // ── 1. Default Auto pill + menu semantics + keyboard / Escape / focus return ──
    await load('dark', 1440, 900, 2, false);
    const d0 = await btnSnap();
    check('default reasoning is Auto: sparkle pill in the composer with label Auto, aria-label Reasoning: Auto and smart title',
      d0.pref === 'auto' && d0.local === null && d0.label === 'Auto' && d0.aria === 'Reasoning: Auto' && /^Reasoning: Auto - smart choice for each question\. Click to change\.$/.test(d0.title) &&
      d0.expanded === 'false' && d0.hasPopup === 'menu' && d0.controls === 'reasonMenu' && d0.menuHidden === true && d0.btn && d0.input && d0.btn.l >= d0.input.r && d0.btn.r <= d0.comp.r && d0.sw <= d0.vw + 1 && d0.btn.w >= 86 && d0.btn.h === 38,
      JSON.stringify(d0));
    await ev("document.getElementById('reasonBtn').click()"); await sleep(230);
    const d1 = await btnSnap();
    await shot('reason-menu-dark');
    check('menu opens above the composer with 4 radio options, Auto checked + Smart tag + descriptions, focus on Auto and fits the viewport',
      d1.expanded === 'true' && d1.menuHidden === false && d1.menuRole === 'menu' && d1.menuLabel === 'Reasoning depth' && d1.opts.length === 4 &&
      d1.opts.map(o => o.v).join(',') === 'auto,low,high,max' && d1.opts[0].checked === 'true' && d1.opts.slice(1).every(o => o.checked === 'false') && d1.opts[0].tab === 0 && d1.opts.slice(1).every(o => o.tab === -1) &&
      /Auto/.test(d1.opts[0].title) && /SMART/i.test(d1.opts[0].title) && /Reads each question and picks Low, High or Max/.test(d1.opts[0].small) && /Quick replies/.test(d1.opts[1].small) && /Balanced depth/.test(d1.opts[2].small) && /Deepest reasoning/.test(d1.opts[3].small) &&
      d1.opts[0].active === true && d1.menu && d1.menu.l >= 8 && d1.menu.r <= d1.vw - 8 && d1.menu.t >= d1.topbarB && d1.menu.b <= d1.comp.t - 8 && d1.menu.w === 366 && d1.sw <= d1.vw + 1,
      JSON.stringify({ btn: d1.btn, menu: d1.menu, opts: d1.opts, comp: d1.comp, vw: d1.vw }));
    const key = async k => ev("(() => { document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: " + JSON.stringify(k) + ", bubbles: true, cancelable: true })); return document.activeElement.dataset ? (document.activeElement.dataset.reasoning || document.activeElement.id) : ''; })()");
    const k1 = await key('ArrowDown'); const k2 = await key('ArrowDown'); const k3 = await key('ArrowDown'); const k4 = await key('ArrowDown');
    const fEnd = await key('End'); const fHome = await key('Home'); const fUp = await key('ArrowUp');
    check('menu roving focus follows ArrowDown/ArrowUp/Home/End and wraps',
      k1 === 'low' && k2 === 'high' && k3 === 'max' && k4 === 'auto' && fEnd === 'max' && fHome === 'auto' && fUp === 'max',
      JSON.stringify({ k1, k2, k3, k4, fEnd, fHome, fUp }));
    await key('Escape'); await sleep(140);
    const esc = await btnSnap();
    check('Escape closes the reasoning menu and returns focus to the pill without changing selection',
      esc.menuHidden === true && esc.expanded === 'false' && esc.activeId === 'reasonBtn' && esc.pref === 'auto' && esc.local === null, JSON.stringify({ hidden: esc.menuHidden, expanded: esc.expanded, active: esc.activeId, pref: esc.pref }));
    await ev("document.getElementById('reasonBtn').click()"); await sleep(160);
    await ev("document.querySelector('#dictationPanel').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))"); await sleep(130);
    const outClose = await btnSnap();
    check('clicking outside closes the reasoning menu', outClose.menuHidden === true && outClose.expanded === 'false', JSON.stringify({ hidden: outClose.menuHidden, expanded: outClose.expanded }));

    // ── 2. Choose High manually: state, toast, persistence, manual payload + tag ──
    await ev("document.getElementById('reasonBtn').click()"); await sleep(160);
    await ev("document.getElementById('themeBtn').click()"); await sleep(180);
    const mutex1 = await ev("({reasonHidden: document.getElementById('reasonMenu').hidden, themeOpen: !document.getElementById('themeMenu').hidden})");
    await ev("document.querySelector('.theme-option[data-theme-pref=\"dark\"]').click()"); await sleep(500);
    check('opening the appearance menu closes the reasoning menu (popovers are mutually exclusive)', mutex1.reasonHidden === true && mutex1.themeOpen === true, JSON.stringify(mutex1));
    await ev("document.getElementById('reasonBtn').click()"); await sleep(160);
    await ev("document.getElementById('dictationBtn').click()"); await sleep(180);
    const mutex2 = await ev("({reasonHidden: document.getElementById('reasonMenu').hidden, dictOpen: !document.getElementById('dictationPanel').hidden})");
    await ev("document.getElementById('dictationClose').click()"); await sleep(120);
    check('opening the dictation log closes the reasoning menu', mutex2.reasonHidden === true && mutex2.dictOpen === true, JSON.stringify(mutex2));

    await ev("document.getElementById('reasonBtn').click()"); await sleep(160);
    await ev("document.querySelector('.reason-opt[data-reasoning=\"high\"]').click()"); await sleep(280);
    const hi = await btnSnap();
    check('choosing High updates all selection surfaces, closes the menu, refocuses the pill and stores the preference',
      hi.pref === 'high' && hi.local === 'high' && hi.label === 'High' && hi.aria === 'Reasoning: High' && /^Reasoning: High - balanced depth for everyday questions\. Click to change\.$/.test(hi.title) &&
      hi.menuHidden === true && hi.expanded === 'false' && hi.activeId === 'reasonBtn' && hi.toast === 'Reasoning: High - balanced depth for everyday questions.' && hi.toastShow === true &&
      hi.opts.find(o => o.v === 'high').checked === 'true' && hi.opts.find(o => o.v === 'auto').checked === 'false', JSON.stringify({ pref: hi.pref, local: hi.local, label: hi.label, aria: hi.aria, title: hi.title, toast: hi.toast, active: hi.activeId }));
    await installMock();
    await ev("window.__rq.plan = { effort: 'high', why: 'manual selection', mode: 'manual' }; window.__rq.holdChat = true; window.__rq.holdProgress = true; window.__rq.reply = 'High-depth manual reply.'; true");
    await sendText('Explain how ice floats');
    const manualPending = await waitFor("state === 'thinking' && window.__rq.calls.length === 1", 4000);
    await sleep(220);
    const manualTraceInit = await trace();
    const manualCall = await ev("window.__rq.calls[0]");
    await ev('window.__rq.resolveProgress && window.__rq.resolveProgress()');
    const manualTraceReal = await waitFor("(() => { const e=document.querySelector('.work-effort'); return !!e && e.textContent === 'High thinking' && e.dataset.effort === 'high'; })()", 3000);
    await sleep(170);
    const manualTrace = await trace();
    await ev('window.__rq.resolveChat && window.__rq.resolveChat()');
    const manualDone = await waitFor("state === 'idle' && !!document.querySelector('#thread .msg.ai:not(.is-working) .reason-tag')", 5000);
    await sleep(260);
    const manualReply = await lastReply();
    check('manual High is sent as reasoning_effort:high; trace starts High thinking and completes as manual; reply tag says high reasoning with Manual choice title and Copy/Download intact',
      manualPending && manualCall.reasoning_effort === 'high' && manualTraceInit && manualTraceInit.effort === 'High thinking' && /Manual reasoning: High thinking/.test(manualTraceInit.effortTitle) &&
      manualTraceReal && manualTrace && manualTrace.effort === 'High thinking' && /Manual choice: high reasoning/.test(manualTrace.effortTitle) && manualTrace.effortData === 'high' &&
      manualDone && manualReply && manualReply.tag === 'high reasoning' && manualReply.tagMode === 'manual' && manualReply.tagTitle === 'Manual choice: high reasoning.' && manualReply.copyDisp !== 'none' && manualReply.dlDisp !== 'none' && manualReply.plays === 0,
      JSON.stringify({ call: manualCall && { reasoning_effort: manualCall.reasoning_effort }, init: manualTraceInit, trace: manualTrace, reply: manualReply }));
    await send('Page.navigate', { url: APP + '/?qa=reasoning' }); await waitReady();
    const persisted = await btnSnap();
    check('manual High persists across reload in localStorage and on the pill + menu',
      persisted.pref === 'high' && persisted.local === 'high' && persisted.label === 'High' && persisted.aria === 'Reasoning: High' && persisted.opts.find(o => o.v === 'high').checked === 'true',
      JSON.stringify({ pref: persisted.pref, local: persisted.local, label: persisted.label, aria: persisted.aria }));
    await ev("document.getElementById('reasonBtn').click()"); await sleep(150);
    await ev("document.querySelector('.reason-opt[data-reasoning=\"auto\"]').click()"); await sleep(240);
    const autoAgain = await btnSnap();
    check('switching back to Auto clears manual behavior, stores auto and toasts the smart choice',
      autoAgain.pref === 'auto' && autoAgain.local === 'auto' && autoAgain.label === 'Auto' && autoAgain.aria === 'Reasoning: Auto' && autoAgain.toast === 'Reasoning: Auto - smart choice for each question.' && autoAgain.toastShow === true,
      JSON.stringify({ pref: autoAgain.pref, local: autoAgain.local, label: autoAgain.label, toast: autoAgain.toast }));

    // ── 3. Auto smart trace + reply: Low for thanks, High for a why question, Max for algebra ──
    await installMock();
    await ev("window.__rq.plan = { effort: 'low', why: 'quick chat or acknowledgement', mode: 'auto' }; window.__rq.holdChat = true; window.__rq.holdProgress = true; window.__rq.reply = 'You are welcome!'; true");
    await sendText('thanks!');
    const autoLowPending = await waitFor("state === 'thinking' && window.__rq.calls.length === 1", 4000);
    await sleep(120);
    const autoInit = await trace();
    const autoCall = await ev("window.__rq.calls[0]");
    check('Auto sends no reasoning_effort override; trace begins as Auto thinking then shows the server-picked low effort',
      autoLowPending && !Object.prototype.hasOwnProperty.call(autoCall, 'reasoning_effort') && autoInit && autoInit.effort === 'Auto thinking' && /^Auto picks the right reasoning depth for each question\.$/.test(autoInit.effortTitle),
      JSON.stringify({ autoCall, init: autoInit }));
    await ev('window.__rq.resolveProgress && window.__rq.resolveProgress()');
    const autoLowSeen = await waitFor("(() => { const e=document.querySelector('.work-effort'); return !!e && e.textContent === 'Low thinking' && e.dataset.effort === 'low'; })()", 3000);
    await sleep(170);
    const autoLowTrace = await trace();
    await shot('reason-auto-low-trace-dark');
    check('Auto low trace updates to Low thinking with the smart reason in its title',
      autoLowSeen && autoLowTrace && autoLowTrace.effort === 'Low thinking' && autoLowTrace.effortData === 'low' && autoLowTrace.effortTitle === 'Auto picked low reasoning: quick chat or acknowledgement.',
      JSON.stringify(autoLowTrace));
    await ev('window.__rq.resolveChat && window.__rq.resolveChat()');
    const autoLowDone = await waitFor("state === 'idle' && !!document.querySelector('#thread .msg.ai:not(.is-working) .reason-tag')", 5000);
    await sleep(240);
    const autoLowReply = await lastReply();
    check('Auto low reply shows "low reasoning" with Auto picked title and mode auto',
      autoLowDone && autoLowReply && autoLowReply.tag === 'low reasoning' && autoLowReply.tagMode === 'auto' && autoLowReply.tagTitle === 'Auto picked low reasoning: quick chat or acknowledgement.' && autoLowReply.copyDisp !== 'none' && autoLowReply.dlDisp !== 'none',
      JSON.stringify(autoLowReply));

    await ev("window.__rq.plan = { effort: 'high', why: 'balanced explanation depth', mode: 'auto' }; window.__rq.holdChat = true; window.__rq.holdProgress = false; window.__rq.resolveChat = null; window.__rq.reply = 'Ice floats because it is less dense than water.'; true");
    await sendText('Why does ice float on water?');
    const autoHighPending = await waitFor("state === 'thinking' && window.__rq.calls.length === 2", 4000);
    const autoHighCall = await ev("window.__rq.calls[1]");
    const autoHighSeen = await waitFor("(() => { const e=document.querySelector('.work-effort'); return !!e && e.textContent === 'High thinking' && e.dataset.effort === 'high'; })()", 3000);
    await ev('window.__rq.resolveChat && window.__rq.resolveChat()');
    const autoHighDone = await waitFor("state === 'idle' && Array.from(document.querySelectorAll('#thread .msg.ai .reason-tag')).length === 2", 5000);
    await sleep(240);
    const autoHighReply = await lastReply();
    check('Auto high reply: no override sent, trace shows High thinking, tag says high reasoning with Auto balanced reason',
      autoHighPending && !Object.prototype.hasOwnProperty.call(autoHighCall, 'reasoning_effort') && autoHighSeen && autoHighDone && autoHighReply && autoHighReply.tag === 'high reasoning' && autoHighReply.tagMode === 'auto' && autoHighReply.tagTitle === 'Auto picked high reasoning: balanced explanation depth.',
      JSON.stringify({ call: autoHighCall && Object.keys(autoHighCall), seen: autoHighSeen, reply: autoHighReply }));

    await ev("window.__rq.plan = { effort: 'max', why: 'math, analysis or multi-step reasoning', mode: 'auto' }; window.__rq.holdChat = true; window.__rq.holdProgress = false; window.__rq.resolveChat = null; window.__rq.reply = 'Subtract 5, divide by 2: x = 4.'; true");
    await sendText('Solve 2x + 5 = 13 step by step.');
    const autoMaxPending = await waitFor("state === 'thinking' && window.__rq.calls.length === 3", 4000);
    const autoMaxCall = await ev("window.__rq.calls[2]");
    const autoMaxSeen = await waitFor("(() => { const e=document.querySelector('.work-effort'); return !!e && e.textContent === 'Max thinking' && e.dataset.effort === 'max'; })()", 3000);
    await ev('window.__rq.resolveChat && window.__rq.resolveChat()');
    const autoMaxDone = await waitFor("state === 'idle' && Array.from(document.querySelectorAll('#thread .msg.ai .reason-tag')).length === 3", 5000);
    await sleep(240);
    const autoMaxReply = await lastReply();
    const tags = await ev("Array.from(document.querySelectorAll('#thread .msg.ai:not(.is-working) .reason-tag')).map(e => ({ text: e.textContent, mode: e.dataset.mode || '', title: e.title }))");
    check('Auto max reply: algebra question gets Max thinking and max reasoning, showing distinct smart choices across one thread',
      autoMaxPending && !Object.prototype.hasOwnProperty.call(autoMaxCall, 'reasoning_effort') && autoMaxSeen && autoMaxDone && autoMaxReply && autoMaxReply.tag === 'max reasoning' && autoMaxReply.tagMode === 'auto' && autoMaxReply.tagTitle === 'Auto picked max reasoning: math, analysis or multi-step reasoning.' &&
      tags.length === 3 && tags.map(t => t.text).join(',') === 'low reasoning,high reasoning,max reasoning',
      JSON.stringify({ tags, reply: autoMaxReply }));

    // ── 4. Voice mode: menu interactions do not leak into the composer click (voiceMode stays) ──
    await ev("enterVoiceMode(); setState('idle'); true"); await sleep(220);
    await ev("document.getElementById('reasonBtn').click()"); await sleep(180);
    const vOpen = await btnSnap();
    await ev("document.querySelector('.reason-opt[data-reasoning=\"max\"]').click()"); await sleep(220);
    const vSel = await btnSnap();
    check('in voice mode the reasoning pill and its menu options work without exiting voice mode',
      vOpen.voiceMode === true && vOpen.voiceOpen === true && vOpen.menuHidden === false && vSel.voiceMode === true && vSel.voiceOpen === true && vSel.pref === 'max' && vSel.label === 'Max' && vSel.menuHidden === true,
      JSON.stringify({ open: { voiceMode: vOpen.voiceMode, menuHidden: vOpen.menuHidden }, sel: { voiceMode: vSel.voiceMode, voiceOpen: vSel.voiceOpen, pref: vSel.pref, label: vSel.label, menuHidden: vSel.menuHidden } }));
    await ev("performExitVoiceMode(); ZivoReasoning.set('auto'); true"); await sleep(220);

    // ── 5. Quiet voice mode keeps the reasoning selector usable ──
    await ev("if (ZivoVoice.isEnabled()) document.getElementById('voiceToggleBtn').click(); true"); await sleep(350);
    await ev("document.getElementById('reasonBtn').click()"); await sleep(160);
    await ev("document.querySelector('.reason-opt[data-reasoning=\"high\"]').click()"); await sleep(220);
    const quietSel = await btnSnap();
    check('quiet voice-off mode still shows and changes the reasoning pill',
      quietSel.voiceMode === false && quietSel.label === 'High' && quietSel.pref === 'high' && quietSel.menuHidden === true && quietSel.comp.sw <= quietSel.comp.cw + 1,
      JSON.stringify({ label: quietSel.label, pref: quietSel.pref, comp: quietSel.comp }));

    // ── 6. Light desktop + mobile 390 + fold 280 + short landscape layout / menu fit ──
    await load('light', 1440, 900, 2, false);
    await ev("document.getElementById('reasonBtn').click()"); await sleep(230);
    const light = await btnSnap();
    await shot('reason-menu-light');
    check('light desktop menu uses the paper surface, 366 px and fits above the composer with no overflow',
      light.menuHidden === false && light.menu && light.menu.w === 366 && light.menu.l >= 8 && light.menu.r <= light.vw - 8 && light.menu.b <= light.comp.t - 8 && light.menu.t >= light.topbarB && light.sw <= light.vw + 1 &&
      light.optionsBg === undefined && (await ev("getComputedStyle(document.getElementById('reasonMenu')).backgroundColor")) === 'rgb(255, 255, 255)',
      JSON.stringify({ menu: light.menu, comp: light.comp, vw: light.vw }));

    await load('light', 390, 844, 2, true);
    await ev("document.getElementById('reasonBtn').click()"); await sleep(230);
    const mob = await btnSnap();
    await shot('reason-menu-light-mobile');
    check('light mobile 390: label visible, composer fits, menu 348 px sits above composer inside the viewport',
      mob.label === 'Auto' && mob.labelDisp !== 'none' && mob.btn && mob.btn.l >= mob.input.l && mob.btn.r <= mob.comp.r && mob.input.w >= 110 &&
      mob.menu && mob.menu.l >= 8 && mob.menu.r <= mob.vw - 8 && mob.menu.t >= mob.topbarB && mob.menu.b <= mob.comp.t - 8 && mob.menu.w === 348 && mob.sw <= mob.vw + 1 && mob.opts.every(o => o.smallDisp !== 'none'),
      JSON.stringify({ btn: mob.btn, input: mob.input, comp: mob.comp, menu: mob.menu, vw: mob.vw, vh: mob.vh }));

    await load('dark', 280, 653, 2, true);
    const foldIdle = await btnSnap();
    await ev("document.getElementById('reasonBtn').click()"); await sleep(230);
    const foldOpen = await btnSnap();
    await shot('reason-menu-fold-dark');
    check('dark fold 280: icon-only 32 px pill, label hidden, input keeps room and disabled send is hidden; menu fits with full option descriptions',
      foldIdle.labelDisp === 'none' && foldIdle.btn && foldIdle.btn.w === 32 && foldIdle.btn.h === 32 && foldIdle.input && foldIdle.input.w >= 100 && foldIdle.sendDisp === 'none' &&
      foldOpen.menu && foldOpen.menu.l >= 8 && foldOpen.menu.r <= foldOpen.vw - 8 && foldOpen.menu.t >= 8 && foldOpen.menu.b <= foldOpen.comp.t - 8 && foldOpen.sw <= foldOpen.vw + 1 && foldOpen.opts.every(o => o.smallDisp !== 'none') && foldOpen.opts.every(o => o.icoDisp !== 'none'),
      JSON.stringify({ idle: { btn: foldIdle.btn, input: foldIdle.input, sendDisp: foldIdle.sendDisp }, menu: foldOpen.menu, comp: foldOpen.comp, vw: foldOpen.vw, vh: foldOpen.vh }));
    await ev("document.querySelector('.reason-opt[data-reasoning=\"max\"]').click()"); await sleep(200);
    const foldMax = await btnSnap();
    await ev("(() => { const i=document.getElementById('input'); i.value='x'; i.dispatchEvent(new Event('input',{bubbles:true})); return true; })()");
    await sleep(180);
    const foldTyping = await btnSnap();
    check('fold icon-only pill still reports and stores Max; typing reveals the send button without overflow',
      foldMax.pref === 'max' && foldMax.aria === 'Reasoning: Max' && foldMax.local === 'max' && foldMax.labelDisp === 'none' && foldMax.input && foldMax.input.w >= 60 &&
      foldTyping.sendDisp !== 'none' && foldTyping.comp && foldTyping.input && foldTyping.input.w >= 60 && foldTyping.sw <= foldTyping.vw + 1,
      JSON.stringify({ max: { pref: foldMax.pref, aria: foldMax.aria, local: foldMax.local }, typing: { send: foldTyping.sendDisp, comp: foldTyping.comp, input: foldTyping.input } }));

    await load('dark', 568, 320, 2, true);
    await ev("document.getElementById('reasonBtn').click()"); await sleep(230);
    const land = await btnSnap();
    check('short landscape 568x320 compact menu (no descriptions) fits inside the viewport above the composer',
      land.menuHidden === false && land.menu && land.menu.t >= 8 && land.menu.b <= land.comp.t - 8 && land.menu.l >= 8 && land.menu.r <= land.vw - 8 && land.menu.h <= 210 && land.sw <= land.vw + 1 && land.opts.every(o => o.smallDisp === 'none'),
      JSON.stringify({ menu: land.menu, comp: land.comp, vw: land.vw, vh: land.vh, small: land.opts.map(o => o.smallDisp) }));

    await cleanup();
    check('no uncaught page exceptions or console errors across reasoning QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nREASONING SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    try { if (ws) ws.close(); } catch (e2) {}
    console.error('REASONING QA FATAL', e);
    process.exit(2);
  }
})();
