#!/usr/bin/env node
/* Edit user message QA:
 *  - seeds real Postgres chats (qa-edit-* fixtures, removed afterwards) with a typed first
 *    turn, a spoken second turn carrying dictation speed, and a latest turn with attachments;
 *  - every user bubble gets an Edit pill in its actions row (with dictation meta kept beside it);
 *  - editing opens an inline textarea card, hides the bubble/actions, focuses the text,
 *    enables Save only after a change, cancels on Escape and returns focus to Edit;
 *  - editing the latest turn offers "Save & ask again": corrected bubble text shows immediately,
 *    the old reply hides, edit buttons disable while thinking, /api/chat receives
 *    {text, edit_message_id} without voice/dictation/attachments, the new reply replaces the old
 *    reply, the dictation meta stays, and Edit re-enables;
 *  - a failed re-ask restores the old text and old reply and shows an error;
 *  - editing an older turn or a message with attachments offers "Save": real POST
 *    /api/message_edit updates Postgres, updates the auto title and keeps attachments/dictation,
 *    with no /api/chat call;
 *  - light mobile layout fits the editor without horizontal overflow (16 px input);
 *  - live voice flow through fake mic + mocked /api/chat: the spoken bubble gets dictation meta
 *    and an enabled Edit button, and its editor is prefilled with the transcript;
 *  - zero page exceptions and zero console errors.
 * Requires Zivo on ZIVO_URL, Chrome CDP on CDP_URL (fake microphone), and QA Postgres via
 * ZIVO_DATABASE_URL (default postgresql:///zivo_tutor_test).
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_edit_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, sys, os
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-edit-%'")
history_db.save_turn('qa-edit-1', 'First question about orbits', 'First answer about orbits.')
history_db.save_turn('qa-edit-1', 'I am a final year science student from Pune.', 'You are a science student from Pune. What would you like to study?',
                     dictation={'wpm': 150, 'words': 8, 'audio_sec': 3.2, 'finish_sec': 0.05})
history_db.save_turn('qa-edit-att', 'Summarize the attached notes.', 'The notes cover photosynthesis and chlorophyll.',
                     attachments=[{'filename': 'notes.pdf', 'chars': 120, 'format': 'pdf'}])
print('seeded')
`;
function dbSeed() {
  const env = Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test' });
  return execFileSync(PY, ['-c', DB_PY], { env, cwd: process.cwd(), encoding: 'utf8' });
}
function dbCleanup() {
  const code = `import os\nos.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')\nimport history_db\nwith history_db._connect() as conn:\n    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-edit-%'")\n`;
  const env = Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test' });
  execFileSync(PY, ['-c', code], { env, cwd: process.cwd(), encoding: 'utf8' });
}
const CORRECTED = 'I am a final year computer science student from Pune.';
const NEW_REPLY = 'Corrected answer about computer science at Pune.';
const VOICE_REPLY = 'Voice answer acknowledged.';

(async () => {
  let cleaned = false;
  const cleanup = () => { if (cleaned) return; cleaned = true; try { dbCleanup(); } catch (e) { console.error('cleanup failed', e.message); } };
  process.on('exit', cleanup);
  try {
    dbSeed();
    const beforeDetail = await (await fetch(APP + '/api/sessions/qa-edit-1')).json();
    const beforeAtt = await (await fetch(APP + '/api/sessions/qa-edit-att')).json();
    const u1 = beforeDetail.messages[0].id, u2 = beforeDetail.messages[2].id, a2 = beforeDetail.messages[3].id;
    const attU = beforeAtt.messages[0].id;

    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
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
    const waitFor = async (expr, ms = 7000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async (theme, w, h, dpr, mobile) => {
      await viewport(w, h, dpr, mobile);
      await send('Page.navigate', { url: APP + '/?qa=edit' }); await waitReady();
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme || 'dark') + ")}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=edit' }); await waitReady();
    };
    const openSession = async id => {
      await ev('openHistorySession(' + JSON.stringify(id) + ')');
      const ok = await waitFor("document.querySelectorAll('#thread .msg.user').length > 0 && !document.getElementById('welcome').hidden", 5000);
      await sleep(350);
      return ok;
    };
    const editSnap = (index) => ev(`(() => {
      const rows = document.querySelectorAll('#thread .msg.user'); const row = rows[${index}];
      if (!row) return null;
      const q = s => row.querySelector(s), rr = e => e ? e.getBoundingClientRect() : null;
      const ta = q('.user-edit-input'), card = q('.user-edit-card'), save = q('.user-edit-save'), cancel = q('.user-edit-cancel'), hint = q('.user-edit-hint');
      const bubble = q('.bubble'), actions = q('.user-actions'), cr = rr(card), br = rr(bubble), ar = rr(actions), tr = rr(ta);
      return {
        editing: row.classList.contains('is-editing'), hasCard: !!card, value: ta ? ta.value : '', active: document.activeElement === ta,
        saveText: save ? save.textContent : '', saveDisabled: save ? save.disabled : null, cancelText: cancel ? cancel.textContent : '', hint: hint ? hint.textContent : '',
        bubbleText: bubble ? bubble.textContent : '', bubbleDisplay: bubble ? getComputedStyle(bubble).display : '', actionsDisplay: actions ? getComputedStyle(actions).display : '',
        actionsR: ar ? Math.round(ar.right) : null, bubbleR: br ? Math.round(br.right) : null, bubbleB: br ? Math.round(br.bottom) : null,
        card: cr ? { t: Math.round(cr.top), b: Math.round(cr.bottom), l: Math.round(cr.left), r: Math.round(cr.right), w: Math.round(cr.width) } : null,
        taFont: ta ? getComputedStyle(ta).fontSize : null, vw: innerWidth, vh: innerHeight, docSw: document.documentElement.scrollWidth,
        saveBtn: save ? (() => { const r = save.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width) }; })() : null,
        activeEdit: !!document.querySelector('#thread .msg.user.is-editing')
      };
    })()`);
    const rowsSnap = () => ev(`(() => Array.from(document.querySelectorAll('#thread .msg.user')).map((row, i) => {
      const q = s => row.querySelector(s), rr = e => e ? e.getBoundingClientRect() : null;
      const bubble = q('.bubble'), actions = q('.user-actions'), btn = q('.user-edit-btn'), meta = q('.dictation-meta'), br = rr(bubble), ar = rr(actions);
      const plain = bubble ? bubble.cloneNode(true) : null; if (plain) plain.querySelectorAll('.msg-files').forEach(function (f) { f.remove(); });
      const metaText = meta ? Array.from(meta.children).filter(c => !c.hidden && c.textContent.trim()).map(c => c.textContent.trim()).join(' ') : '';
      return { i, text: bubble ? bubble.textContent : '', textNoFiles: plain ? plain.textContent : '', meta: metaText, hasEdit: !!btn, editDisabled: btn ? btn.disabled : null,
        editInActions: !!(btn && actions && btn.parentElement === actions), metaInActions: !!(meta && actions && meta.parentElement === actions), inBubbleMeta: !!(bubble && bubble.querySelector('.dictation-meta')), inBubbleBtn: !!(bubble && bubble.querySelector('.user-edit-btn')),
        id: row.dataset.messageId || '', bubbleR: br ? Math.round(br.right) : null, actionsR: ar ? Math.round(ar.right) : null, bubbleB: br ? Math.round(br.bottom) : null,
        metaT: meta ? Math.round(meta.getBoundingClientRect().top) : null, actionsChildren: actions ? actions.children.length : 0 };
    }))()`);
    const setText = async text => ev("(() => { const ta=document.querySelector('#thread .msg.user.is-editing .user-edit-input'); ta.value=" + JSON.stringify(text) + "; ta.dispatchEvent(new Event('input', { bubbles: true })); return ta.value; })()");

    await send('Page.enable'); await send('Runtime.enable');

    // ── 1. Idle history view: every user bubble has an Edit pill; dictation meta stays beside it ──
    await load('dark', 1440, 900, 2, false);
    await openSession('qa-edit-1');
    const r0 = await rowsSnap();
    check('every user bubble shows an Edit pill in its actions row, never inside the bubble text',
      r0.length === 2 && r0[0].hasEdit && r0[1].hasEdit && r0.every(r => r.editDisabled === false && r.editInActions && !r.inBubbleBtn) &&
      r0[0].text === 'First question about orbits' && r0[1].text === 'I am a final year science student from Pune.' && r0[0].meta === '' && r0[1].meta === '150 wpm · 8 words · 0:03' && r0[1].metaInActions && !r0[1].inBubbleMeta && r0[0].id === String(u1) && r0[1].id === String(u2),
      JSON.stringify(r0));
    check('actions rows align with the bubble right edge and sit below it',
      r0.every(r => Math.abs(r.actionsR - r.bubbleR) <= 8) && r0[1].metaT >= r0[1].bubbleB - 1 && r0[1].actionsChildren === 2,
      JSON.stringify(r0.map(r => ({ i: r.i, bubbleR: r.bubbleR, actionsR: r.actionsR, bubbleB: r.bubbleB, metaT: r.metaT, children: r.actionsChildren }))));

    // ── 2. Open editor on latest turn, inspect, Escape cancels with focus return ──
    await ev("document.querySelectorAll('#thread .msg.user')[1].querySelector('.user-edit-btn').click()");
    const opened = await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000);
    await sleep(180);
    const e1 = await editSnap(1);
    await shot('edit-mode-dark');
    check('Edit opens an inline card on the latest spoken turn: textarea prefilled and focused, bubble hidden, "Save & ask again" disabled until edited',
      opened && e1 && e1.editing && e1.hasCard && e1.value === 'I am a final year science student from Pune.' && e1.active === true && e1.bubbleDisplay === 'none' && e1.actionsDisplay === 'none' &&
      e1.saveText === 'Save & ask again' && e1.saveDisabled === true && e1.cancelText === 'Cancel' && e1.hint === 'Fix any misheard words, then ask again.' && e1.activeEdit === true &&
      e1.card && e1.card.l >= 0 && e1.card.r <= e1.vw - 10 && e1.card.b <= e1.vh && e1.docSw <= e1.vw + 1 && e1.card.w >= 560 && e1.card.w <= 690,
      JSON.stringify(e1));
    await ev("(() => { const ta=document.querySelector('#thread .msg.user.is-editing .user-edit-input'); ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); })()");
    const cancelled = await waitFor("!document.querySelector('#thread .msg.user.is-editing')", 2500);
    await sleep(140);
    const afterCancel = await editSnap(1);
    const cancelFocus = await ev("(() => { const rows=document.querySelectorAll('#thread .msg.user'); const row=rows[1]; const b=row.querySelector('.user-edit-btn'); return {editing:row.classList.contains('is-editing'), card:!!row.querySelector('.user-edit-card'), bubbleDisp:getComputedStyle(row.querySelector('.bubble')).display, actionsDisp:getComputedStyle(row.querySelector('.user-actions')).display, focused:document.activeElement===b, text:row.querySelector('.bubble').textContent, btnDisabled:b.disabled}; })()");
    check('Escape cancels the editor, restores the bubble/actions, changes nothing and returns focus to Edit',
      cancelled && !afterCancel.hasCard && cancelFocus.editing === false && cancelFocus.card === false && cancelFocus.bubbleDisp !== 'none' && cancelFocus.actionsDisp !== 'none' && cancelFocus.focused === true && cancelFocus.text === 'I am a final year science student from Pune.' && cancelFocus.btnDisabled === false,
      JSON.stringify(cancelFocus));

    // ── 3. Save & ask again: pending state, payload, replacement reply, preserved dictation meta ──
    await ev(`(() => {
      window.__editQA = { calls: [], mode: 'pending', resolve: null };
      window.__origFetchEdit = window.fetch;
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u === '/api/chat') {
          const body = JSON.parse((opts && opts.body) || '{}');
          window.__editQA.calls.push(body);
          if (window.__editQA.mode === 'fail') return Promise.resolve(new Response(JSON.stringify({ ok: false, error: 'Pi tutor failed' }), { status: 500, headers: { 'Content-Type': 'application/json' } }));
          return new Promise(function(resolve) {
            window.__editQA.resolve = function() {
              resolve(new Response(JSON.stringify({ ok: true, session_id: body.session_id, transcript: body.text || '', reply: ${JSON.stringify(NEW_REPLY)}, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'maximum reasoning (quality-first)', llm_runner: 'pi', timings: {}, edited: true, edited_message_id: body.edit_message_id || null, user_message_id: body.edit_message_id || 777001, assistant_message_id: 880001, session_title: 'First question about orbits', dictation: null, sources: [], blocks: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
            };
          });
        }
        return window.__origFetchEdit.apply(this, arguments);
      };
    })()`);
    await ev("document.querySelectorAll('#thread .msg.user')[1].querySelector('.user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(120);
    await setText('');
    const emptySnap = await editSnap(1);
    await setText(CORRECTED);
    const editedSnap = await editSnap(1);
    check('Save enables only when the text is non-empty and changed',
      emptySnap.saveDisabled === true && editedSnap.saveDisabled === false && editedSnap.value === CORRECTED,
      JSON.stringify({ emptyDisabled: emptySnap.saveDisabled, editedDisabled: editedSnap.saveDisabled, value: editedSnap.value }));
    await ev("document.querySelector('#thread .msg.user.is-editing .user-edit-save').click()");
    const pending = await waitFor("window.__editQA.calls.length === 1 && state === 'thinking'", 4000);
    await sleep(240);
    const pendingSnap = await ev("(() => { const rows=document.querySelectorAll('#thread .msg.user'); const row=rows[1]; const meta=row.querySelector('.dictation-meta'); const oldAi=row.nextElementSibling && row.nextElementSibling.classList.contains('ai') ? row.nextElementSibling : null; const busy=Array.from(document.querySelectorAll('.user-edit-btn')); const allAi=Array.from(document.querySelectorAll('.msg.ai .ai-text')); return {state, editorOpen: !!document.querySelector('.user-edit-input'), bubble: row.querySelector('.bubble').textContent, meta: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', oldAiHidden: !!oldAi && oldAi.style.display === 'none', oldAiText: oldAi && oldAi.querySelector('.ai-text') ? oldAi.querySelector('.ai-text').textContent : '', aiTexts: allAi.length, visibleAiTexts: allAi.filter(e => e.offsetParent !== null).length, working: !!document.querySelector('#thread .msg.ai.is-working'), buttonsDisabled: busy.length === 2 && busy.every(b=>b.disabled), metaInBubble: !!row.querySelector('.bubble .dictation-meta')}; })()");
    const call1 = pending ? await ev('window.__editQA.calls[0]') : null;
    await shot('edit-resending-dark');
    check('Save & ask again calls /api/chat with the corrected text and edit_message_id only (no voice/dictation/attachments), shows corrected bubble, hides the old reply and starts thinking',
      pending && call1 && call1.text === CORRECTED && call1.edit_message_id === u2 && call1.voice === undefined && call1.dictation === undefined && call1.attachments === undefined &&
      pendingSnap.state === 'thinking' && pendingSnap.editorOpen === false && pendingSnap.bubble === CORRECTED && pendingSnap.meta === '150 wpm · 8 words · 0:03' && pendingSnap.metaInBubble === false &&
      pendingSnap.oldAiHidden === true && /science student from Pune/.test(pendingSnap.oldAiText) && pendingSnap.visibleAiTexts === 1 && pendingSnap.aiTexts === 2 && pendingSnap.working === true && pendingSnap.buttonsDisabled === true,
      JSON.stringify({ call: call1, dom: pendingSnap }));
    await ev('window.__editQA.resolve && window.__editQA.resolve()');
    const replied = await waitFor("state === 'idle' && Array.from(document.querySelectorAll('.msg.ai .ai-text')).some(e => e.textContent === " + JSON.stringify(NEW_REPLY) + ")", 5000);
    await sleep(280);
    const finalSnap = await ev("(() => { const rows=document.querySelectorAll('#thread .msg.user'); const row=rows[1]; const btn=row.querySelector('.user-edit-btn'); const meta=row.querySelector('.dictation-meta'); const next=row.nextElementSibling; return {state, users: rows.length, aiTexts: Array.from(document.querySelectorAll('.msg.ai .ai-text')).map(e=>e.textContent), msgs: document.querySelectorAll('#thread .msg').length, replyAfterUser: next && next.querySelector('.ai-text') ? next.querySelector('.ai-text').textContent : '', oldReplyGone: !Array.from(document.querySelectorAll('.msg.ai .ai-text')).some(e=>/science student from Pune/.test(e.textContent)), bubble: row.querySelector('.bubble').textContent, meta: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', btnEnabled: !!btn && !btn.disabled, inBubbleMeta: !!row.querySelector('.bubble .dictation-meta'), error: (document.querySelector('.error')||{}).textContent||''}; })()");
    check('the corrected reply replaces the old reply in place; user text, dictation meta and Edit stay intact',
      replied && finalSnap.state === 'idle' && finalSnap.users === 2 && finalSnap.msgs === 4 && finalSnap.aiTexts.length === 2 && finalSnap.aiTexts[1] === NEW_REPLY && finalSnap.replyAfterUser === NEW_REPLY && finalSnap.oldReplyGone === true &&
      finalSnap.bubble === CORRECTED && finalSnap.meta === '150 wpm · 8 words · 0:03' && finalSnap.btnEnabled === true && finalSnap.inBubbleMeta === false && !finalSnap.error,
      JSON.stringify(finalSnap));

    // ── 4. Failed re-ask restores the previous bubble text and previous reply ──
    await ev('window.__editQA.mode = "fail"');
    await ev("document.querySelectorAll('#thread .msg.user')[1].querySelector('.user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(120);
    await setText('Another correction attempt.');
    await ev("document.querySelector('#thread .msg.user.is-editing .user-edit-save').click()");
    const failed = await waitFor("state === 'idle' && window.__editQA.calls.length === 2 && !!document.querySelector('.error')", 4000);
    await sleep(240);
    const failSnap = await ev("(() => { const rows=document.querySelectorAll('#thread .msg.user'); const row=rows[1]; const btn=row.querySelector('.user-edit-btn'); const meta=row.querySelector('.dictation-meta'); const ai=row.nextElementSibling && row.nextElementSibling.classList.contains('ai') ? row.nextElementSibling : null; return {state, bubble: row.querySelector('.bubble').textContent, meta: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', oldAiVisible: !!ai && ai.style.display !== 'none', aiText: ai && ai.querySelector('.ai-text') ? ai.querySelector('.ai-text').textContent : '', aiCount: document.querySelectorAll('.msg.ai .ai-text').length, error: (document.querySelector('.error')||{}).textContent||'', btnEnabled: !!btn && !btn.disabled, editorOpen: !!document.querySelector('.user-edit-input')}; })()");
    const call2 = await ev('window.__editQA.calls[1]');
    check('a failed re-ask restores the previous bubble text and reply, shows the error and re-enables Edit',
      failed && call2 && call2.text === 'Another correction attempt.' && call2.edit_message_id === u2 && failSnap.state === 'idle' && failSnap.bubble === CORRECTED && failSnap.meta === '150 wpm · 8 words · 0:03' &&
      failSnap.oldAiVisible === true && failSnap.aiText === NEW_REPLY && failSnap.aiCount === 2 && /Pi tutor failed/.test(failSnap.error) && failSnap.btnEnabled === true && failSnap.editorOpen === false,
      JSON.stringify({ call: call2, dom: failSnap }));

    // ── 5. Older turn: Save-only via real /api/message_edit, auto title updates, no /api/chat ──
    await load('dark', 1440, 900, 2, false);
    await ev(`(() => { window.__editSpy = { chat: 0, editCalls: [] }; window.__origFetchSpy = window.fetch; window.fetch = function(url, opts) { const u = String(url); if (u === '/api/chat') window.__editSpy.chat++; if (u === '/api/message_edit' && opts && opts.method === 'POST') { try { window.__editSpy.editCalls.push(JSON.parse(opts.body || '{}')); } catch (e) {} } return window.__origFetchSpy.apply(this, arguments); }; })()`);
    await openSession('qa-edit-1');
    await ev("document.querySelectorAll('#thread .msg.user')[0].querySelector('.user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(120);
    const olderEdit = await editSnap(0);
    check('editing an older turn offers "Save" with a save-only hint and prefilled text',
      olderEdit.editing && olderEdit.value === 'First question about orbits' && olderEdit.saveText === 'Save' && olderEdit.saveDisabled === true && olderEdit.hint === 'Fix any misheard words, then save.',
      JSON.stringify({ value: olderEdit.value, save: olderEdit.saveText, disabled: olderEdit.saveDisabled, hint: olderEdit.hint }));
    const newFirst = 'Corrected first question about orbits and moons.';
    await setText(newFirst);
    await ev("document.querySelector('#thread .msg.user.is-editing .user-edit-save').click()");
    const savedOlder = await waitFor("document.querySelectorAll('#thread .msg.user')[0].querySelector('.bubble').textContent === " + JSON.stringify(newFirst) + " && /Message updated/.test(document.getElementById('toast').textContent)", 5000);
    await sleep(280);
    const olderDom = await rowsSnap();
    const olderApi = await (await fetch(APP + '/api/sessions/qa-edit-1')).json();
    const spy1 = await ev('window.__editSpy');
    check('Save-only persists the corrected older turn in Postgres, keeps later turns, updates the auto title and never calls /api/chat',
      savedOlder && olderDom[0].text === newFirst && olderDom[1].text === 'I am a final year science student from Pune.' && olderDom[1].meta === '150 wpm · 8 words · 0:03' && olderDom.every(r => r.hasEdit && r.editDisabled === false) &&
      olderApi.ok && olderApi.messages.length === 4 && olderApi.messages[0].content === newFirst && olderApi.messages[2].content === 'I am a final year science student from Pune.' && olderApi.messages[3].content === 'You are a science student from Pune. What would you like to study?' &&
      olderApi.session.title === newFirst && (await ev("document.getElementById('topbarTitle').textContent")) === newFirst &&
      spy1.chat === 0 && spy1.editCalls.length === 1 && spy1.editCalls[0].message_id === u1 && spy1.editCalls[0].text === newFirst && /\n/.test(spy1.editCalls[0].session_id) === false,
      JSON.stringify({ dom: olderDom, title: olderApi.session && olderApi.session.title, first: olderApi.messages && olderApi.messages[0] && olderApi.messages[0].content, spy: spy1 }));

    // ── 6. Latest message with attachments: Save-only, attachments preserved, no resend ──
    await openSession('qa-edit-att');
    await ev("window.__editSpy.chat = 0; window.__editSpy.editCalls = []; true");
    await ev("document.querySelector('#thread .msg.user .user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(120);
    const attEdit = await editSnap(0);
    const attChip = await ev("document.querySelector('#thread .msg.user .msg-file') ? document.querySelector('#thread .msg.user .msg-file').textContent : ''");
    check('a latest message with attachments offers Save (not ask again) and explains attachments stay attached',
      attEdit.editing && attEdit.saveText === 'Save' && attEdit.hint === 'Attachments stay attached; only the words are saved.' && attChip === 'notes.pdf',
      JSON.stringify({ save: attEdit.saveText, hint: attEdit.hint, chip: attChip }));
    const newAtt = 'Summarize the attached photosynthesis notes.';
    await setText(newAtt);
    await ev("document.querySelector('#thread .msg.user.is-editing .user-edit-save').click()");
    const savedAtt = await waitFor("document.querySelector('#thread .msg.user .bubble').textContent.indexOf(" + JSON.stringify(newAtt) + ") === 0 && /Message updated/.test(document.getElementById('toast').textContent)", 5000);
    await sleep(260);
    const attApi = await (await fetch(APP + '/api/sessions/qa-edit-att')).json();
    const spy2 = await ev('window.__editSpy');
    const attDom = await rowsSnap();
    check('attachment Save-only updates the stored text, keeps the attachment metadata and did not resend',
      savedAtt && attApi.ok && attApi.messages.length === 2 && attApi.messages[0].content === newAtt && attApi.messages[0].attachments.some(a => a.filename === 'notes.pdf') && attApi.messages[1].content === 'The notes cover photosynthesis and chlorophyll.' && attApi.session.title === newAtt && attDom[0].textNoFiles === newAtt && (await ev("document.querySelector('#thread .msg.user .msg-file') ? document.querySelector('#thread .msg.user .msg-file').textContent : ''")) === 'notes.pdf' && spy2.chat === 0 && spy2.editCalls.length === 1 && spy2.editCalls[0].message_id === attU && spy2.editCalls[0].text === newAtt,
      JSON.stringify({ api: { title: attApi.session && attApi.session.title, user: attApi.messages && attApi.messages[0], reply: attApi.messages && attApi.messages[1] && attApi.messages[1].content }, spy: spy2, dom: attDom }));

    // ── 7. Light mobile editor fits without overflow, 16 px input ──
    await load('light', 390, 844, 2, true);
    await openSession('qa-edit-1');
    await ev("document.querySelectorAll('#thread .msg.user')[1].querySelector('.user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(200);
    const mobileEdit = await editSnap(1);
    await shot('edit-mode-light-mobile');
    check('light mobile 390 px editor fits inside the viewport with a full-width card, 16 px input, visible Save and no horizontal overflow',
      mobileEdit.editing && mobileEdit.card && mobileEdit.card.l >= 0 && mobileEdit.card.r <= mobileEdit.vw && mobileEdit.card.b <= mobileEdit.vh && Math.abs(mobileEdit.card.w - (mobileEdit.vw - 36)) <= 6 &&
      mobileEdit.taFont === '16px' && mobileEdit.docSw <= mobileEdit.vw + 1 && mobileEdit.saveText === 'Save & ask again' && mobileEdit.saveBtn && mobileEdit.saveBtn.r <= mobileEdit.vw && mobileEdit.saveBtn.l >= 0 && mobileEdit.saveBtn.b <= mobileEdit.vh,
      JSON.stringify({ card: mobileEdit.card, taFont: mobileEdit.taFont, saveBtn: mobileEdit.saveBtn, vw: mobileEdit.vw, vh: mobileEdit.vh, docSw: mobileEdit.docSw }));
    await ev("(() => { const b=document.querySelector('#thread .msg.user.is-editing .user-edit-cancel'); b.click(); })()");
    await waitFor("!document.querySelector('#thread .msg.user.is-editing')", 2000);

    // ── 8. Live voice turn gets dictation meta + enabled Edit; editor prefilled with transcript ──
    await load('dark', 1440, 900, 2, false);
    await ev(`(() => {
      window.__voiceEditQA = { chats: [], resolve: null };
      window.__origFetchVoice = window.fetch;
      window.fetch = function(url, opts) {
        const u = String(url);
        if (u === '/api/chat') {
          const body = JSON.parse((opts && opts.body) || '{}');
          window.__voiceEditQA.chats.push(body);
          return new Promise(function(resolve) {
            window.__voiceEditQA.resolve = function() {
              resolve(new Response(JSON.stringify({ ok: true, session_id: body.session_id, transcript: body.text || '', reply: ${JSON.stringify(VOICE_REPLY)}, quiz: null, diagram: null, diagram_engine: null, diagram_job: null, visual_guard: [], diagram_recovery: false, audio_b64: null, reasoning_effort: 'max', reasoning_why: 'maximum reasoning (quality-first)', llm_runner: 'pi', timings: {}, edited: false, edited_message_id: null, user_message_id: 990001, assistant_message_id: 990002, session_title: 'Spoken test', dictation: body.dictation || null, sources: [], blocks: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
            };
          });
        }
        return window.__origFetchVoice.apply(this, arguments);
      };
    })()`);
    await ev("document.getElementById('waveBtn').click()");
    await waitFor("state === 'listening' && !!document.getElementById('liveMsg') && ((document.querySelector('#liveMsg .live-committed')||{}).textContent||'').length > 8", 8000);
    await ev("document.getElementById('waveBtn').click()");
    const voiceSent = await waitFor("window.__voiceEditQA.chats.length === 1", 8000);
    await sleep(250);
    await ev('window.__voiceEditQA.resolve && window.__voiceEditQA.resolve()');
    const voiceDone = await waitFor("state === 'idle' && document.querySelectorAll('.msg.ai .ai-text').length === 1", 5000);
    await sleep(300);
    const voiceSnap = await ev("(() => { const row=document.querySelector('#thread .msg.user'); const btn=row?row.querySelector('.user-edit-btn'):null; const meta=row?row.querySelector('.dictation-meta'):null; return {text: row?row.querySelector('.bubble').textContent:'', meta: meta?Array.from(meta.children).filter(c=>!c.hidden && c.textContent.trim()).map(c=>c.textContent.trim()).join(' '):'', hasEdit: !!btn, editEnabled: !!(btn && !btn.disabled), metaInActions: !!(meta && meta.parentElement && meta.parentElement.classList.contains('user-actions')), btnInActions: !!(btn && btn.parentElement && btn.parentElement.classList.contains('user-actions'))}; })()");
    const voiceChat = await ev('window.__voiceEditQA.chats[0]');
    check('live voice turn stores dictation meta beside an enabled Edit pill once the reply arrives',
      voiceSent && voiceDone && voiceSnap.text === voiceChat.text && voiceSnap.meta === (voiceChat.dictation.wpm + ' wpm · ' + voiceChat.dictation.words + (voiceChat.dictation.words === 1 ? ' word' : ' words') + ' · ' + Math.floor(Math.round(voiceChat.dictation.audio_sec) / 60) + ':' + String(Math.round(voiceChat.dictation.audio_sec) % 60).padStart(2, '0')) && voiceSnap.hasEdit && voiceSnap.editEnabled && voiceSnap.metaInActions && voiceSnap.btnInActions,
      JSON.stringify({ snap: voiceSnap, dictation: voiceChat && voiceChat.dictation }));
    await ev("document.querySelector('#thread .msg.user .user-edit-btn').click()");
    await waitFor("!!document.querySelector('#thread .msg.user.is-editing .user-edit-input')", 3000); await sleep(150);
    const voiceEdit = await editSnap(0);
    check('the spoken bubble editor opens prefilled with the exact transcript and offers Save & ask again',
      voiceEdit.editing && voiceEdit.value === voiceChat.text && voiceEdit.saveText === 'Save & ask again' && voiceEdit.hint === 'Fix any misheard words, then ask again.' && voiceEdit.saveDisabled === true,
      JSON.stringify({ value: voiceEdit.value, save: voiceEdit.saveText, hint: voiceEdit.hint }));
    await ev("document.querySelector('#thread .msg.user.is-editing .user-edit-cancel').click()");
    await waitFor("!document.querySelector('#thread .msg.user.is-editing')", 2000);

    check('no uncaught page exceptions or console errors across edit QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nEDIT SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); cleanup(); process.exit(fail ? 1 : 0);
  } catch (e) {
    cleanup();
    console.error('EDIT QA FATAL', e);
    process.exit(2);
  }
})();
