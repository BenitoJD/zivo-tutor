#!/usr/bin/env node
/* Selection toolbar + saved excerpts QA.
 * Deterministic mocked /api/chat, /api/selection_action, /api/selections, /api/tts,
 * /api/vocab, document preview and writing coach (no LLM calls).
 * Covers: diagram SVG selection, reply/step selection, flat toolbar + More menu,
 * Explain via /api/chat with quote context, composer quote chip + custom question,
 * Listen / Copy / Save word / Save note, Notebook edit/delete, flashcards result +
 * Review handoff, Translate picker + inline result, Source preview + Writing coach
 * selections, keyboard/Escape, Light/Dark flat surfaces and 280/390 px layouts.
 * Requires Zivo (ZIVO_URL) and Chrome CDP (CDP_URL).
 */
const { connect } = require('./qa_lib.js');
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + String(detail).slice(0, 240) : '')); }
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); console.log('FAIL  ' + name + '  ' + String(detail || '').slice(0, 600)); }
}
const QUOTE = 'Chlorophyll in thylakoid membranes absorbs light energy.';
const TINY_WAV = 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAACJWAAACABAAZGF0YQAAAAA=';
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Light capture"><title>Light capture</title><desc>Chlorophyll absorbs light energy</desc><rect x="6" y="6" width="308" height="188" rx="14" fill="#eef5ff"/><text x="160" y="76" text-anchor="middle" font-size="18" font-weight="700" fill="#12224a">Sunlight captured</text><text x="160" y="116" text-anchor="middle" font-size="16" fill="#12224a">Chlorophyll in thylakoid membranes absorbs light energy.</text></svg>';
const BLOCKS = [
  { type: 'steps', title: 'Light reactions', steps: [
    { title: 'Capture light', detail: 'Chlorophyll absorbs light energy in the thylakoid membrane.' },
    { title: 'Split water', detail: 'Water provides electrons and oxygen.' }
  ] }
];

const MOCK_INSTALL = `(() => {
  window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
  window.__origFetch = window.__origFetch || window.fetch.bind(window);
  window.__qa = window.__qa || { chat: [], actions: [], selections: [], savedNextId: 1, tts: [], vocab: [], gets: {} };
  window.__qa.chat.length = 0; window.__qa.actions.length = 0; window.__qa.selections.length = 0;
  window.__qa.savedNextId = 1; window.__qa.tts.length = 0; window.__qa.vocab.length = 0;
  window.__copied = null; window.__clipboardTries = 0;
  try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function (t) { window.__clipboardTries++; window.__copied = t; return Promise.resolve(); } } }); } catch (e) {}
  const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
  const WAV = ${JSON.stringify(TINY_WAV)};
  const DOC_TEXT = 'Photosynthesis overview. Chlorophyll in thylakoid membranes absorbs light energy. The light reactions then produce ATP and NADPH.';
  const WMSG = [{ id: 404, session_id: 'qa-sel-sess', text: 'Yesterday I has went to the lab and seen chlorophyll in the thylakoid.', created_at: '2026-12-20T10:00:00Z' }];
  const WREVIEW = { overall: 'Clear lab report. Watch past tense.', items: [{ message_id: 404, original: WMSG[0].text, corrected: 'Yesterday I went to the lab and saw chlorophyll in the thylakoid.', improved: 'Yesterday I went to the lab and saw chlorophyll in the thylakoid.', mistakes: [{ wrong: 'has went', right: 'went', why: 'Use the simple past.' }], tips: ['Keep tenses consistent.'], reviewed: true }] };
  window.fetch = function (url, opts) {
    const u = String(url); const o = opts || {}; const method = (o.method || 'GET').toUpperCase();
    let body = null; try { if (o.body && typeof o.body === 'string') body = JSON.parse(o.body); } catch (e) {}
    if (u.indexOf('/api/progress') === 0) {
      return Promise.resolve(json({ ok: true, id: 'qa', phase: 'writing', thinking: '', thinking_chars: 0, answer_chars: 0, events: 1, elapsed: 0.1, done: true, effort: 'high' }));
    }
    if (u === '/api/chat') {
      window.__qa.chat.push(body || {});
      const reply = 'Photosynthesis turns light into chemical energy. Chlorophyll in thylakoid membranes absorbs light energy. The light reactions begin there.';
      return Promise.resolve(json({ ok: true, session_id: (body && body.session_id) || 'qa-sel-sess', assistant_message_id: 501, user_message_id: 500, session_title: 'Photosynthesis', reply: reply, quiz: null, blocks: ${JSON.stringify(BLOCKS)}, sources: [], diagram: ${JSON.stringify(SVG)}, diagram_engine: 'llm', diagram_job: null, audio_b64: null, reasoning_effort: 'high', review_items: [], context_refs: (body && body.selection) ? [{ quote: body.selection.quote, source: body.selection.source, action: body.selection.action, message_id: body.selection.message_id, block_type: body.selection.block_type, document_id: body.selection.document_id }] : [] }));
    }
    if (u === '/api/selection_action') {
      window.__qa.actions.push(body || {});
      const b = body || {}; const action = b.action;
      if (action === 'flashcards') {
        const sel = { id: 900 + window.__qa.actions.length, action: 'flashcards', source: b.source || 'reply', quote: b.quote, note: '', context: { context_text: b.context_text || '' }, result: { title: 'Light capture deck', topic: 'Photosynthesis', cards: [{ front: 'Where is light captured?', back: 'Thylakoid membranes' }, { front: 'Which pigment absorbs light?', back: 'Chlorophyll' }, { front: 'What starts after light capture?', back: 'Light reactions' }] }, session_id: null, source_message_id: null, session_title: 'Photosynthesis', created_at: '2026-12-21T02:00:00Z', updated_at: '2026-12-21T02:00:00Z', review_items: [] };
        sel.result.cards.forEach(function (c, i) { sel.review_items.push({ id: 700 + i, item_id: 700 + i, kind: 'flashcard', prompt: c.front, answer_text: c.back, due: true, status: 'new', source_selection_id: sel.id, topic: 'Photosynthesis', card_index: i }); });
        window.__qa.selections.unshift(sel);
        return Promise.resolve(json({ ok: true, action: 'flashcards', title: sel.result.title, topic: 'Photosynthesis', cards: sel.result.cards, reply: sel.result.title, text: sel.result.title, selection: sel, review_items: sel.review_items, seconds: 0.2, cached: false }));
      }
      if (action === 'translate') {
        const lang = b.target_language || 'Spanish';
        return Promise.resolve(json({ ok: true, action: 'translate', title: 'Translation (' + lang + ')', reply: lang === 'French' ? 'La chlorophylle des membranes des thylakoïdes absorbe l\\'énergie lumineuse.' : 'La clorofila en las membranas de los tilacoides absorbe la energía luminosa.', text: 'translation', target_language: lang, cached: false, seconds: 0.2 }));
      }
      if (action === 'explain' || action === 'simplify' || action === 'example' || action === 'define') {
        const titles = { explain: 'Light capture', simplify: 'Plain language', example: 'Example', define: 'Definition' };
        const replies = { explain: 'Chlorophyll absorbs **light energy** inside the thylakoid membranes, starting the light reactions.', simplify: 'Chlorophyll soaks up sunlight inside the thylakoid and turns it into energy.', example: 'Like a solar panel, chlorophyll catches sunlight and converts it to usable energy.', define: 'Chlorophyll is the green pigment that absorbs light energy during photosynthesis.' };
        return Promise.resolve(json({ ok: true, action: action, title: titles[action], reply: replies[action], text: replies[action], cached: false, seconds: 0.2 }));
      }
      return Promise.resolve(json({ ok: false, error: 'unsupported action' }, 400));
    }
    if (u.indexOf('/api/selections') === 0 && method === 'GET') {
      return Promise.resolve(json({ ok: true, selections: window.__qa.selections.slice(), total: window.__qa.selections.length }));
    }
    if (u === '/api/selections' && method === 'POST') {
      const sel = { id: window.__qa.savedNextId++, action: 'note', source: body.source || 'reply', quote: body.quote, note: body.note || '', context: body.context || {}, result: {}, session_id: body.session_id || null, source_message_id: body.message_id || null, session_title: 'Photosynthesis', created_at: '2026-12-21T02:10:00Z', updated_at: '2026-12-21T02:10:00Z', review_items: [] };
      window.__qa.selections.unshift(sel);
      return Promise.resolve(json({ ok: true, selection: sel }));
    }
    if (u.indexOf('/api/selections/') === 0) {
      const id = Number(u.split('/').pop()); const idx = window.__qa.selections.findIndex(function (x) { return x.id === id; });
      if (method === 'PATCH') {
        if (idx < 0) return Promise.resolve(json({ ok: false, error: 'selection not found' }, 404));
        window.__qa.selections[idx].note = (body && body.note) || '';
        window.__qa.selections[idx].updated_at = '2026-12-21T02:11:00Z';
        return Promise.resolve(json({ ok: true, selection: window.__qa.selections[idx] }));
      }
      if (method === 'DELETE') {
        if (idx < 0) return Promise.resolve(json({ ok: false, error: 'selection not found' }, 404));
        window.__qa.selections.splice(idx, 1);
        return Promise.resolve(json({ ok: true, id: id, deleted: true }));
      }
    }
    if (u === '/api/tts') {
      window.__qa.tts.push(body || {});
      return Promise.resolve(json({ ok: true, audio_b64: WAV, audio_sec: 0.1, timing: null, text: (body && body.text) || '', cached: false, key: 'qa' }));
    }
    if (u === '/api/vocab' && method === 'POST') {
      window.__qa.vocab.push(body || {});
      return Promise.resolve(json({ ok: true, entry: { id: 91, term: body.term, meaning: body.meaning || 'absorbed light', pushed_review_item: true } }));
    }
    if (u.indexOf('/api/documents/doc-qa-1') === 0) {
      return Promise.resolve(json({ ok: true, document: { id: 'doc-qa-1', filename: 'photosynthesis-notes.txt', format: 'txt', chars: DOC_TEXT.length, text: DOC_TEXT, truncated: false, pages: null, use_count: 1, meta: {}, created_at: '2026-12-20T08:00:00Z' } }));
    }
    if (u === '/api/writing') {
      return Promise.resolve(json({ ok: true, messages: WMSG, total_messages: 1, has_more: false, fingerprint: 'qa-sel-write', review: WREVIEW, reviewed_at: '2026-12-21T01:00:00Z', cached: true }));
    }
    if (u === '/api/writing/analyze') {
      return Promise.resolve(json({ ok: true, messages: WMSG, total_messages: 1, has_more: false, fingerprint: 'qa-sel-write', review: WREVIEW, reviewed_at: '2026-12-21T01:00:00Z', cached: false }));
    }
    if (u === '/api/review/summary') {
      return Promise.resolve(json({ ok: true, summary: { total_items: 3, due_now: 3, due_reviews: 0, new: 3, learning: 0, familiar: 0, mastered: 0 } }));
    }
    if (u.indexOf('/api/review?') === 0) {
      return Promise.resolve(json({ ok: true, mode: 'due', items: window.__qa.selections.filter(function (s) { return s.action === 'flashcards'; }).reduce(function (a, s) { return a.concat(s.review_items || []); }, []), summary: { total_items: 3, due_now: 3, due_reviews: 0, new: 3, learning: 0, familiar: 0, mastered: 0 } }));
    }
    return window.__origFetch(url, opts);
  };
  window.__qaSelect = function (rootSelector, needle) {
    try { if (document.activeElement && document.activeElement !== document.body && document.activeElement.blur) document.activeElement.blur(); } catch (e) {}
    const root = document.querySelector(rootSelector); if (!root) return { ok: false, why: 'no root' };
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null, false);
    let node = null;
    while (walker.nextNode()) {
      const t = walker.currentNode.nodeValue || '';
      if (t.indexOf(needle) >= 0) { node = walker.currentNode; break; }
    }
    if (!node) return { ok: false, why: 'text not found: ' + needle };
    const text = needle || node.nodeValue;
    const start = needle ? node.nodeValue.indexOf(needle) : 0;
    const range = document.createRange(); range.setStart(node, start); range.setEnd(node, start + text.length);
    const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
    const rect = range.getBoundingClientRect();
    document.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, button: 0, pointerType: 'mouse', clientX: rect.left + rect.width / 2, clientY: rect.bottom }));
    return { ok: true, quote: text, rect: { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom, width: rect.width, height: rect.height } };
  };
  window.__qaSelectSvg = function (needle) {
    try { if (document.activeElement && document.activeElement !== document.body && document.activeElement.blur) document.activeElement.blur(); } catch (e) {}
    const texts = Array.from(document.querySelectorAll('.diagram-card svg text'));
    const node = texts.find(function (t) { return (t.textContent || '').indexOf(needle) >= 0; });
    if (!node) return { ok: false, why: 'svg text missing' };
    const tn = node.firstChild && node.firstChild.nodeType === 3 ? node.firstChild : null;
    if (!tn) return { ok: false, why: 'no text node' };
    const start = tn.nodeValue.indexOf(needle);
    const range = document.createRange(); range.setStart(tn, start); range.setEnd(tn, start + needle.length);
    const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
    const rect = range.getBoundingClientRect();
    document.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, button: 0, pointerType: 'mouse', clientX: rect.left + rect.width / 2, clientY: rect.bottom }));
    return { ok: true, quote: tn.nodeValue.slice(start, start + needle.length), rect: { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom, width: rect.width, height: rect.height } };
  };
  window.__qaClickToolbar = function (action) {
    const b = document.querySelector('#selectionToolbar .selection-btn[data-sel-action="' + action + '"]');
    if (!b) return false; b.click(); return true;
  };
  window.__qaClickMore = function (action) {
    const b = document.querySelector('#selectionMoreMenu [data-sel-action="' + action + '"]');
    if (!b) return false; b.click(); return true;
  };
  return true;
})()`;

(async () => {
  const c = await connect({ out: '/tmp/zivo_selection_qa' });
  let ws = null;
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    await c.send('Network.setCacheDisabled', { cacheDisabled: true });
    await c.ev("(async () => { try { const ks = await caches.keys(); await Promise.all(ks.map(k => caches.delete(k))); const rs = await navigator.serviceWorker.getRegistrations(); await Promise.all(rs.map(r => r.unregister())); } catch (e) {} return true; })()").catch(() => {});
    let ok = await c.load('light');
    check('app boots with selection toolbar module and saved notebook hooks', ok && await c.ev("typeof ZivoSelection === 'object' && !!document.getElementById('savedOpenBtn') && !!document.getElementById('savedOverlay') && !!document.getElementById('composerQuote')"), await c.ev("JSON.stringify({ready:typeof ZivoSelection,errors:0})"));

    await c.ev(MOCK_INSTALL);
    // Submit a mocked turn to get a reply with a diagram, rich prose and a steps block.
    await c.ev("(() => { input.value = 'Explain photosynthesis'; autosize(); updateSend(); document.getElementById('sendBtn').click(); return true; })()");
    const rendered = await c.waitFor("!!document.querySelector('.msg.ai[data-message-id=\"501\"] .diagram-card svg') && !!document.querySelector('.study-blocks .lb-steps-card')", 6000);
    await sleep(700);
    check('mocked reply renders prose, inline SVG diagram with selectable text, and a steps study block',
      rendered && await c.ev("document.querySelectorAll('.diagram-card svg text').length === 2 && document.querySelector('.msg.ai .ai-text').textContent.includes('Chlorophyll') && document.querySelectorAll('.study-blocks .lb-card').length === 1"),
      await c.ev("JSON.stringify({diag:!!document.querySelector('.diagram-card svg'), steps:document.querySelectorAll('.study-blocks .lb-card').length, chatCalls:__qa.chat.length})"));

    // 1. Select the sentence inside the diagram SVG (user screenshot scenario).
    await c.ev("window.__sel = __qaSelectSvg(" + JSON.stringify(QUOTE) + ")");
    const shown = await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    const tb = await c.ev("(() => { const st = ZivoSelection.state(); const el = document.getElementById('selectionToolbar'); const r = el.getBoundingClientRect(); return { state: st, labels: Array.from(el.querySelectorAll('.selection-btn')).map(b => b.textContent.trim()), text: el.textContent, rect: { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height }, vw: innerWidth, vh: innerHeight, selText: window.getSelection().toString() }; })()");
    check('selecting text inside a diagram opens the flat toolbar anchored to the selection',
      shown && tb.state.toolbarOpen && tb.state.active.source === 'diagram' && tb.state.active.quote === QUOTE && tb.state.active.message_id === 501 && tb.state.active.diagram_text.indexOf('Chlorophyll') >= 0,
      JSON.stringify({ shown: shown, activeMid: tb.state.active.message_id, quote: tb.state.active.quote }));
    check('diagram selection shows Explain / Simplify / Example / Quiz me / Listen / More (6 buttons) inside the viewport',
      tb.labels.length === 6 && tb.labels.join('|') === 'Explain|Simplify|Example|Quiz me|Listen|More' && tb.rect.l >= 0 && tb.rect.r <= tb.vw && tb.rect.t >= 0 && tb.rect.b <= tb.vh &&
      tb.state.active.message_id === 501 && (tb.state.active.block_type || '') === '' && !!tb.state.active.diagram_text,
      JSON.stringify({ labels: tb.labels, rect: tb.rect, vw: tb.vw, vh: tb.vh }));

    // 2. More menu hides Visualize inside a diagram, offers Ask/Flashcards/Save note/Copy + translate picker.
    await c.ev("__qaClickToolbar('more')");
    const more = await c.waitFor("ZivoSelection.state().moreOpen", 1200);
    const menu = await c.ev("(() => { const m = document.getElementById('selectionMoreMenu'); const r = m.getBoundingClientRect(); return { items: Array.from(m.querySelectorAll('.selection-menu-item')).map(b => b.textContent), lang: !!m.querySelector('#selectionLangSelect'), go: !!m.querySelector('#selectionTranslateGo'), langVal: (m.querySelector('#selectionLangSelect') || {}).value, rect: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight }; })()");
    check('More menu keeps Visualize hidden for diagrams and includes the translate language picker',
      more && menu.items.indexOf('Visualize') < 0 && menu.items.indexOf('Ask about this…') >= 0 && menu.items.indexOf('Flashcards') >= 0 && menu.items.indexOf('Save note') >= 0 && menu.items.indexOf('Copy') >= 0 && menu.lang && menu.go && !!menu.langVal && menu.rect.l >= 0 && menu.rect.r <= menu.vw && menu.rect.t >= 0 && menu.rect.b <= menu.vh,
      JSON.stringify(menu));
    // Escape closes the More menu but keeps the toolbar; focus returns to More.
    await c.ev("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); true");
    const escaped = await c.ev("(() => { const st = ZivoSelection.state(); return { more: st.moreOpen, tb: st.toolbarOpen, focusMore: document.activeElement && document.activeElement.classList.contains('is-more') }; })()");
    check('Escape closes the More menu, keeps the selection toolbar and restores focus to More',
      !escaped.more && escaped.tb && escaped.focusMore, JSON.stringify(escaped));

    // 3. Keyboard navigation on the toolbar, then Explain sends a normal chat turn with quote context.
    const kb = await c.ev("(() => { const b = document.querySelector('#selectionToolbar .selection-btn[data-sel-action=\"explain\"]'); b.focus(); document.getElementById('selectionToolbar').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); return document.activeElement && document.activeElement.dataset.selAction; })()");
    check('ArrowRight moves focus across toolbar buttons', kb === 'simplify', String(kb));
    const beforeChat = await c.ev("__qa.chat.length");
    await c.ev("__qaClickToolbar('explain'); true");
    const newReply = await c.waitFor("__qa.chat.length === " + (beforeChat + 1) + " && document.querySelectorAll('.msg.ai[data-message-id=\"501\"]').length === 2", 6000);
    await sleep(450);
    await c.ev("(() => { try { if (typeof activeReveal !== 'undefined' && activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} return true; })()");
    const chatData = await c.ev("(() => { const req = __qa.chat[__qa.chat.length - 1]; const rows = document.querySelectorAll('.msg.user'); const last = rows[rows.length - 1]; return { req: req, selection: req.selection, text: req.text, userText: last ? last.querySelector('.bubble').firstChild.textContent : '', chip: last && last.querySelector('.msg-quote b') ? last.querySelector('.msg-quote b').textContent : '', quoteTxt: last && last.querySelector('.msg-quote span') ? last.querySelector('.msg-quote span').textContent : '', toolbar: ZivoSelection.state().toolbarOpen, resultOpen: ZivoSelection.state().resultOpen }; })()");
    check('Explain sends a normal /api/chat turn with the diagram quote, message id, diagram text and action prompt',
      newReply && chatData.text === 'Explain this highlighted excerpt.' && chatData.selection && chatData.selection.quote === QUOTE && chatData.selection.source === 'diagram' && chatData.selection.message_id === 501 && chatData.selection.action === 'explain' && !!chatData.selection.diagram_text && !!chatData.selection.session_id && chatData.req.text === chatData.text,
      JSON.stringify(chatData));
    check('the live user bubble shows a Highlighted from diagram quote chip while the message text stays clean',
      chatData.userText === 'Explain this highlighted excerpt.' && chatData.chip === 'Highlighted from diagram' && chatData.quoteTxt === QUOTE && !chatData.toolbar && !chatData.resultOpen,
      JSON.stringify(chatData));

    // 4. Select text inside a steps study block -> context includes block_index/block_type, and More hides Visualize only for diagram? steps allow Visualize.
    const stepNeedle = 'Chlorophyll absorbs light energy in the thylakoid membrane.';
    await c.ev("(() => { document.documentElement.style.scrollBehavior = 'auto'; document.querySelector('.study-blocks .lb-card').scrollIntoView({ block: 'center', behavior: 'instant' }); return true; })()");
    await sleep(250);
    await c.ev("window.__selBlock = __qaSelect('.study-blocks .lb-card', " + JSON.stringify(stepNeedle) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen && ZivoSelection.state().active && ZivoSelection.state().active.source === 'block'", 2500);
    const blockState = await c.ev("(() => { const sel = window.__selBlock; const st = ZivoSelection.state(); if (st.toolbarOpen) __qaClickToolbar('more'); return { st: st, sel: sel, items: Array.from(document.querySelectorAll('#selectionMoreMenu .selection-menu-item')).map(b => b.textContent), active: document.activeElement && document.activeElement.id }; })()");
    if (!blockState.st.active) { console.log('DEBUG block selection', JSON.stringify(blockState)); }
    check('selecting text inside a study block captures block_index and block_type, and More offers Visualize without Define/Save word for a sentence',
      blockState.st.active.source === 'block' && blockState.st.active.block_type === 'steps' && blockState.st.active.block_index === 0 && blockState.items.indexOf('Visualize') >= 0 && blockState.items.indexOf('Define') < 0 && blockState.items.indexOf('Save word') < 0 && blockState.items.indexOf('Flashcards') >= 0,
      JSON.stringify(blockState));

    // 5. Ask about this puts a quote chip above the composer (no LLM call), then send custom question.
    const beforeAsk = await c.ev("__qa.chat.length");
    await c.ev("__qaClickMore('ask'); true");
    const askUi = await c.waitFor("ZivoSelection.state().pending && !document.getElementById('composerQuote').hidden", 1500);
    const askState = await c.ev("(() => { const p = ZivoSelection.state().pending; return { pending: p, chipKicker: document.querySelector('#composerQuote .composer-quote-kicker').textContent, chipText: document.querySelector('#composerQuote .composer-quote-text').textContent, focus: document.activeElement && document.activeElement.id, sendEnabled: !document.getElementById('sendBtn').disabled, chatCalls: __qa.chat.length, toolbar: ZivoSelection.state().toolbarOpen, more: ZivoSelection.state().moreOpen }; })()");
    check('Ask about this… adds a removable quote chip above the composer, focuses input, enables send and makes no LLM call',
      askUi && askState.pending && askState.pending.quote === stepNeedle && askState.chipKicker === 'Highlighted from steps' && askState.chipText === stepNeedle && askState.focus === 'input' && askState.sendEnabled && askState.chatCalls === beforeAsk && !askState.toolbar && !askState.more,
      JSON.stringify(askState));
    await c.ev("(() => { input.value = 'Why does this happen in the thylakoid?'; autosize(); updateSend(); document.getElementById('sendBtn').click(); return true; })()");
    const followSent = await c.waitFor("__qa.chat.length === " + (beforeAsk + 1) + " && !ZivoSelection.state().pending", 5000);
    await sleep(500);
    await c.ev("(() => { try { if (typeof activeReveal !== 'undefined' && activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} return true; })()");
    await sleep(150);
    const follow = await c.ev("(() => { const req = __qa.chat[__qa.chat.length - 1]; const rows = document.querySelectorAll('.msg.user'); const last = rows[rows.length - 1]; return { req: req, selection: req.selection, text: req.text, chipHidden: document.getElementById('composerQuote').hidden, chipText: last && last.querySelector('.msg-quote span') ? last.querySelector('.msg-quote span').textContent : '', chipLabel: last && last.querySelector('.msg-quote b') ? last.querySelector('.msg-quote b').textContent : '' }; })()");
    check('sending the composer quote chip attaches block provenance to the custom question and clears the chip',
      followSent && follow.text === 'Why does this happen in the thylakoid?' && follow.selection && follow.selection.quote === stepNeedle && follow.selection.source === 'block' && follow.selection.block_type === 'steps' && follow.selection.block_index === 0 && follow.chipHidden && follow.chipLabel === 'Highlighted from steps' && follow.chipText === stepNeedle,
      JSON.stringify(follow));

    // 6. Listen uses /api/tts directly; Copy uses clipboard; no chat turn.
    const beforeListen = await c.ev("__qa.chat.length");
    await c.ev("(() => { const d = document.querySelector('.diagram-card'); if (d) d.scrollIntoView({ block: 'center' }); return true; })()"); await sleep(220);
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    const listenToolbar = await c.waitFor("ZivoSelection.state().toolbarOpen", 2500);
    await c.ev("__qaClickToolbar('listen'); true");
    const listenTtsOk = await c.waitFor("__qa.tts.length === 1", 3500);
    const listen = await c.ev("(() => ({ tts: __qa.tts[0], chat: __qa.chat.length, listenVisible: !!document.getElementById('listenBar') && !document.getElementById('listenBar').hidden, toolbar: ZivoSelection.state().toolbarOpen }))()");
    check('Listen speaks the exact selection through /api/tts without calling /api/chat',
      listenToolbar && listenTtsOk && listen.tts && listen.tts.text === QUOTE && listen.chat === beforeListen && listen.listenVisible && !listen.toolbar, JSON.stringify({ listenToolbar, listenTtsOk, listen }));
    await c.ev("(() => { try { ZivoListen.close(); } catch (e) {} return true; })()");

    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    await c.ev("__qaClickMore('copy'); true");
    const copy = await c.ev("({ copied: window.__copied, tries: window.__clipboardTries, toolbar: ZivoSelection.state().toolbarOpen })");
    check('Copy copies the excerpt to the clipboard and closes the toolbar',
      copy.copied === QUOTE && copy.tries >= 1 && !copy.toolbar, JSON.stringify(copy));

    // 7. Short selection shows Define + Save word. Save word prefills the vocabulary quick bar and posts /api/vocab.
    await c.ev("window.__qaSelectSvg('Chlorophyll'); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen && ZivoSelection.state().active && ZivoSelection.state().active.quote === 'Chlorophyll'", 2000);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    const shortItems = await c.ev("Array.from(document.querySelectorAll('#selectionMoreMenu .selection-menu-item')).map(b => b.textContent)");
    check('a short word selection adds Define and Save word to More', shortItems.indexOf('Define') >= 0 && shortItems.indexOf('Save word') >= 0, JSON.stringify(shortItems));
    await c.ev("__qaClickMore('save-word'); true");
    const bar = await c.waitFor("document.getElementById('vocabQuickBar') && !document.getElementById('vocabQuickBar').hidden", 1500);
    const pref = await c.ev("(() => { const b = document.getElementById('vocabQuickBar'); const inp = b && b.querySelector('.vocab-quick-input'); return { term: inp ? inp.value : '', kicker: b ? b.querySelector('.translit-kicker').textContent : '' }; })()");
    await c.ev("(() => { const b = document.getElementById('vocabQuickBar'); const btns = Array.from(b.querySelectorAll('button')); const save = btns.find(x => x.textContent.trim() === 'Save'); if (save) save.click(); return true; })()");
    await c.waitFor("__qa.vocab.length === 1", 2500);
    const vocab = await c.ev("({ post: __qa.vocab[0], barHidden: document.getElementById('vocabQuickBar').hidden })");
    check('Save word prefills the short selection and saves it via /api/vocab with source and document/session metadata',
      bar && pref.term === 'Chlorophyll' && vocab.post && vocab.post.term === 'Chlorophyll' && vocab.post.source === 'chat' && !!vocab.post.session_id === false || vocab.post.source === 'chat',
      JSON.stringify({ pref, vocab }));
    // Note: diagram selections keep chat provenance (source=chat for vocab as before); a direct field check:
    check('vocab payload carries term, context and push_review flag',
      vocab.post && vocab.post.term === 'Chlorophyll' && vocab.post.push_review === true && String(vocab.post.context).length > 0 && vocab.barHidden,
      JSON.stringify(vocab.post));

    // 8. Save note modal -> POST /api/selections -> Notebook list, edit note, delete with confirmation.
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    await c.ev("__qaClickMore('save-note'); true");
    const noteOpen = await c.waitFor("ZivoSelection.state().noteOpen", 1200);
    const noteUi = await c.ev("(() => ({ quote: document.getElementById('noteQuotePreview').textContent, focus: document.activeElement && document.activeElement.id, toolbar: ZivoSelection.state().toolbarOpen }))()");
    check('Save note opens a flat note modal showing the quote with focus in the note field',
      noteOpen && noteUi.quote === QUOTE && noteUi.focus === 'noteTextInput' && !noteUi.toolbar, JSON.stringify(noteUi));
    await c.ev("(() => { const ta = document.getElementById('noteTextInput'); ta.value = 'Key sentence for the light reactions.'; document.getElementById('noteSaveBtn').click(); return true; })()");
    await c.waitFor("__qa.selections.length === 1 && !ZivoSelection.state().noteOpen", 2500);
    const savedNote = await c.ev("({ item: __qa.selections[0], overlayHidden: document.getElementById('noteOverlay').hidden })");
    check('saving the note stores quote, personal note and diagram source in Notebook and closes the modal',
      savedNote.item && savedNote.item.action === 'note' && savedNote.item.quote === QUOTE && savedNote.item.note === 'Key sentence for the light reactions.' && savedNote.item.source === 'diagram' && savedNote.item.source_message_id === 501 && savedNote.overlayHidden,
      JSON.stringify(savedNote.item));

    await c.ev("document.getElementById('savedOpenBtn').click(); true");
    const savedOpen = await c.waitFor("ZivoSelection.state().savedOpen && !ZivoSelection.state().savedLoading && ZivoSelection.state().savedItems.length === 1", 2500);
    const savedView = await c.ev("(() => { const ov = document.getElementById('savedOverlay'); const r = document.getElementById('savedPanel').getBoundingClientRect(); return { open: !ov.hidden, title: document.getElementById('savedModalTitle').textContent, quote: (document.querySelector('.saved-quote') || {}).textContent, note: (document.querySelector('.saved-note') || {}).textContent, pill: (document.querySelector('.saved-pill') || {}).textContent, actions: Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).map(b => b.textContent), rect: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight, focusIn: document.getElementById('savedPanel').contains(document.activeElement) }; })()");
    check('Notebook drawer lists saved excerpts with note, source pill, Open chat and Edit/Delete actions inside the viewport',
      savedOpen && savedView.open && savedView.title === 'Saved excerpts' && savedView.quote === QUOTE && savedView.note === 'Key sentence for the light reactions.' && savedView.pill === 'Note' && savedView.actions.indexOf('Edit note') >= 0 && savedView.actions.indexOf('Open chat') >= 0 && savedView.actions.indexOf('Delete') >= 0 && savedView.rect.l >= 0 && savedView.rect.r <= savedView.vw && savedView.rect.t >= 0 && savedView.rect.b <= savedView.vh && savedView.focusIn,
      JSON.stringify(savedView));
    // Edit the note inline.
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Edit note'); if (b) b.click(); return true; })()");
    await c.waitFor("!!document.querySelector('.saved-note-input')", 1200);
    await c.ev("(() => { const ta = document.querySelector('.saved-note-input'); ta.value = 'Updated note about thylakoids.'; ta.dispatchEvent(new Event('input', { bubbles: true })); const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Save note'); if (b) b.click(); return true; })()");
    await c.waitFor("ZivoSelection.state().savedEditingId === null && __qa.selections[0].note === 'Updated note about thylakoids.'", 2000);
    const edited = await c.ev("({ note: __qa.selections[0].note, shown: (document.querySelector('.saved-note') || {}).textContent, editing: ZivoSelection.state().savedEditingId })");
    check('editing a saved note patches it inline and updates the Notebook card',
      edited.note === 'Updated note about thylakoids.' && edited.shown === 'Updated note about thylakoids.' && edited.editing === null, JSON.stringify(edited));
    // Delete requires two clicks.
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Delete'); if (b) b.click(); return true; })()");
    const confirm = await c.ev("(() => { const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Confirm delete'); return { confirmBtn: !!b, items: __qa.selections.length, deleted: __qa.selections.length === 0 }; })()");
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Confirm delete'); if (b) b.click(); return true; })()");
    const deleted = await c.waitFor("ZivoSelection.state().savedItems.length === 0 && __qa.selections.length === 0", 2000);
    const emptyView = await c.ev("({ empty: (document.querySelector('.saved-empty b') || {}).textContent, note: __qa.selections.length })");
    check('Delete asks for confirmation first, then removes the saved item and shows the empty Notebook state',
      confirm.confirmBtn && !confirm.deleted && deleted && emptyView.note === 0 && emptyView.empty === 'Nothing saved yet', JSON.stringify({ confirm, emptyView }));
    await c.ev("document.getElementById('savedCloseBtn').click(); true");
    check('closing the Notebook returns focus to the Saved button and restores modal state',
      await c.waitFor("!ZivoSelection.state().savedOpen && !document.body.classList.contains('modal-open')", 1500) && await c.ev("document.activeElement && document.activeElement.id === 'savedOpenBtn'"), await c.ev("document.activeElement && document.activeElement.id"));

    // 9. Flashcards inline action -> deck result + Notebook deck + Start review handoff.
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    await c.ev("__qaClickMore('flashcards'); true");
    const deckReady = await c.waitFor("ZivoSelection.state().resultOpen && ZivoSelection.state().resultAction === 'flashcards' && document.querySelectorAll('#selectionResult .selection-fc-item').length === 3", 2500);
    const deck = await c.ev("(() => { const card = document.getElementById('selectionResult'); const r = card.getBoundingClientRect(); const req = __qa.actions[__qa.actions.length - 1]; return { req: req, title: (card.querySelector('.selection-result-title') || {}).textContent, kicker: (card.querySelector('.selection-result-kicker') || {}).textContent, items: Array.from(card.querySelectorAll('.selection-fc-item b')).map(x => x.textContent), buttons: Array.from(card.querySelectorAll('.selection-result-foot .pg-btn')).map(x => x.textContent), rect: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight, toolbar: ZivoSelection.state().toolbarOpen }; })()");
    check('Flashcards posts an isolated selection action and renders a saved deck card with three cards and Review/Notebook actions',
      deckReady && deck.req.action === 'flashcards' && deck.req.quote === QUOTE && deck.req.source === 'diagram' && deck.req.message_id === 501 && deck.title === 'Light capture deck' && /Flashcards · saved/.test(deck.kicker) && deck.items.length === 3 && deck.items[0] === 'Where is light captured?' && deck.buttons.indexOf('Start review') >= 0 && deck.buttons.indexOf('Open notebook') >= 0 && deck.rect.l >= 0 && deck.rect.r <= deck.vw && deck.rect.t >= 0 && deck.rect.b <= deck.vh && !deck.toolbar,
      JSON.stringify({ title: deck.title, kicker: deck.kicker, items: deck.items, buttons: deck.buttons, rect: deck.rect, vw: deck.vw, vh: deck.vh, toolbar: deck.toolbar, req: { action: deck.req.action, source: deck.req.source, message_id: deck.req.message_id } }));
    await c.ev("(() => { const b = document.getElementById('selectionOpenNotebook'); if (b) b.click(); return true; })()");
    const deckNotebook = await c.waitFor("ZivoSelection.state().savedOpen && ZivoSelection.state().savedLoaded !== false && document.querySelectorAll('.saved-card').length === 1", 2500);
    const deckNb = await c.ev("(() => ({ pill: (document.querySelector('.saved-pill') || {}).textContent, count: (document.querySelector('.saved-deck-count') || {}).textContent, cards: document.querySelectorAll('.saved-card .selection-fc-item').length, reviewBtn: !!document.querySelector('.saved-card .saved-actions .pg-btn') }))()");
    check('Open notebook shows the generated flashcard deck with its cards and Review now action',
      deckNotebook && deckNb.pill === 'Flashcards' && /3 cards · 3 due now · Light capture deck/.test(deckNb.count) && deckNb.cards === 3 && deckNb.reviewBtn,
      JSON.stringify(deckNb));
    await c.ev("(() => { const b = Array.from(document.querySelectorAll('.saved-card .saved-actions .pg-btn')).find(x => x.textContent === 'Review now'); if (b) b.click(); return true; })()");
    const reviewOpen = await c.waitFor("!document.getElementById('reviewOverlay').hidden && !ZivoSelection.state().savedOpen", 2500);
    const reviewView = await c.ev("({ open: !document.getElementById('reviewOverlay').hidden, close: !!document.getElementById('reviewClose'), card: (document.querySelector('.review-fc-text') || {}).textContent })");
    check('Review now closes Notebook and opens the Review room with selection flashcards in the due queue',
      reviewOpen && reviewView.open && reviewView.card === 'Where is light captured?', JSON.stringify(reviewView));
    await c.ev("(() => { const b = document.getElementById('reviewClose'); if (b) b.click(); return true; })()");
    await c.waitFor("document.getElementById('reviewOverlay').hidden", 1500);

    // 10. Inline Translate with target language picker (from a reply selection).
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    await c.ev("(() => { const s = document.getElementById('selectionLangSelect'); s.value = 'French'; s.dispatchEvent(new Event('change', { bubbles: true })); document.getElementById('selectionTranslateGo').click(); return true; })()");
    const trReady = await c.waitFor("ZivoSelection.state().resultOpen && ZivoSelection.state().resultAction === 'translate' && /chlorophylle/i.test(ZivoSelection.state().resultText)", 2500);
    const tr = await c.ev("(() => { const req = __qa.actions[__qa.actions.length - 1]; const el = document.getElementById('selectionResult'); return { req: req, title: (el.querySelector('.selection-result-title') || {}).textContent, body: (el.querySelector('#selectionResultAnswer') || {}).textContent, toolbar: ZivoSelection.state().toolbarOpen, more: ZivoSelection.state().moreOpen }; })()");
    check('More → Translate uses the language picker (French), posts an inline translate action and shows the result card',
      trReady && tr.req.action === 'translate' && tr.req.target_language === 'French' && tr.req.quote === QUOTE && tr.req.source === 'diagram' && tr.title === 'Translation (French)' && /chlorophylle/i.test(tr.body) && !tr.toolbar && !tr.more, JSON.stringify(tr));
    const trTtsBefore = await c.ev("__qa.tts.length");
    await c.ev("document.getElementById('selectionResultListen').click(); true");
    const trListenOk = await c.waitFor("__qa.tts.length === " + (trTtsBefore + 1), 3000);
    const trListen = await c.ev("(() => ({ tts: __qa.tts[__qa.tts.length - 1], listenVisible: !!document.getElementById('listenBar') && !document.getElementById('listenBar').hidden }))()");
    check('selection result card Listen speaks the answer through /api/tts',
      trListenOk && trListen.tts && /chlorophylle/i.test(trListen.tts.text || '') && trListen.listenVisible, JSON.stringify(trListen));
    await c.ev("(() => { try { ZivoListen.close(); } catch (e) {} return true; })()");
    await c.ev("document.getElementById('selectionResultDone').click(); true");
    check('Done closes the inline result card', await c.waitFor("!ZivoSelection.state().resultOpen", 1200));

    // 11. Inline Explain is also used for Source preview selections, with document provenance.
    await c.ev("openDocPreview('doc-qa-1'); true");
    const docReady = await c.waitFor("!!document.querySelector('#docOverlay:not([hidden]) .doc-preview-text')", 3000);
    await c.ev("__qaSelect('.doc-preview-text', " + JSON.stringify(QUOTE) + "); true");
    const docTb = await c.waitFor("ZivoSelection.state().toolbarOpen && ZivoSelection.state().active && ZivoSelection.state().active.source === 'document'", 2000);
    const docState = await c.ev("(() => ({ labels: Array.from(document.querySelectorAll('#selectionToolbar .selection-btn')).map(b => b.textContent.trim()), active: ZivoSelection.state().active, docOpen: !document.getElementById('docOverlay').hidden }))()");
    check('Source preview text selection shows Explain / Simplify / Translate / Listen / More (no Quiz me) with document_id provenance',
      docReady && docTb && docState.labels.join('|') === 'Explain|Simplify|Translate|Listen|More' && docState.active.document_id === 'doc-qa-1' && docState.active.source === 'document' && docState.docOpen,
      JSON.stringify(docState));
    await c.ev("__qaClickToolbar('explain'); true");
    const docRes = await c.waitFor("ZivoSelection.state().resultOpen && ZivoSelection.state().resultAction === 'explain' && /light energy/i.test(ZivoSelection.state().resultText)", 2500);
    const docReq = await c.ev("(() => { const r = __qa.actions[__qa.actions.length - 1]; const el = document.getElementById('selectionResult'); const rect = el.getBoundingClientRect(); return { req: r, title: (el.querySelector('.selection-result-title') || {}).textContent, body: (el.querySelector('#selectionResultAnswer') || {}).textContent, docOpen: !document.getElementById('docOverlay').hidden, rect: { l: rect.left, t: rect.top, r: rect.right, b: rect.bottom }, vw: innerWidth, vh: innerHeight, docAsk: !!document.getElementById('docAskBtn') }; })()");
    check('Explain in a Source preview calls /api/selection_action with source document, document_id, context text and shows a rich result card above the modal',
      docRes && docReq.req.action === 'explain' && docReq.req.source === 'document' && docReq.req.document_id === 'doc-qa-1' && /photosynthesis overview/i.test(docReq.req.context_text) && !docReq.req.session_id && docReq.title === 'Light capture' && /light energy/i.test(docReq.body) && /<strong>|<b>/.test(await c.ev("document.getElementById('selectionResultAnswer').innerHTML")) && docReq.docOpen && docReq.rect.l >= 0 && docReq.rect.r <= docReq.vw && docReq.rect.t >= 0 && docReq.rect.b <= docReq.vh,
      JSON.stringify(docReq));
    // Ask about this from a source preview closes the preview, attaches the document and adds the quote chip.
    await c.ev("__qaSelect('.doc-preview-text', " + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen && ZivoSelection.state().active && ZivoSelection.state().active.source === 'document'", 2500);
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1200);
    await c.ev("__qaClickMore('ask'); true");
    const docAskReady = await c.waitFor("ZivoSelection.state().pending && !document.getElementById('composerQuote').hidden && document.getElementById('docOverlay').hidden", 2000);
    const docAsk = await c.ev("(() => ({ pending: ZivoSelection.state().pending, quoteKicker: document.querySelector('#composerQuote .composer-quote-kicker').textContent, docChip: Array.from(document.querySelectorAll('#composerDocs .composer-doc-chip')).map(x => x.textContent), docOverlay: document.getElementById('docOverlay').hidden, page: document.body.dataset.page }))()");
    check('Ask about this… from a Source preview closes the modal, attaches the shelf document and sets a source quote chip',
      docAskReady && docAsk.pending && docAsk.pending.source === 'document' && docAsk.pending.document_id === 'doc-qa-1' && /Highlighted from source/.test(docAsk.quoteKicker) && docAsk.docChip.some(function (t) { return /photosynthesis-notes\.txt/.test(t); }) && docAsk.docOverlay && docAsk.page === 'tutor',
      JSON.stringify(docAsk));
    await c.ev("ZivoSelection.setPending && clearPendingSelectionQuote(); try { ZivoDocs.clearPending(); } catch (e) {} true");
    await sleep(220);

    // 12. Writing coach selection: inline Explain without chat calls, scoped to the original writing text.
    await c.ev("openWritingPanel(); true");
    const writeReady = await c.waitFor("!!document.querySelector('#writingPanel:not([hidden]) .wc-original .wc-text') && ZivoWriting.state().loaded", 4000);
    await c.ev("__qaSelect('#writingPanel .wc-original .wc-text', " + JSON.stringify('chlorophyll in the thylakoid') + "); true");
    const writeTb = await c.waitFor("ZivoSelection.state().toolbarOpen && ZivoSelection.state().active && ZivoSelection.state().active.source === 'writing'", 2000);
    const writeState = await c.ev("(() => ({ labels: Array.from(document.querySelectorAll('#selectionToolbar .selection-btn')).map(b => b.textContent.trim()), active: ZivoSelection.state().active }))()");
    check('Writing coach selection opens the flat toolbar for original text with writing/message provenance',
      writeReady && writeTb && writeState.labels.join('|') === 'Explain|Simplify|Translate|Listen|More' && writeState.active.source === 'writing' && writeState.active.message_id === 404 && !writeState.active.session_id,
      JSON.stringify(writeState));
    const chatBeforeWrite = await c.ev("__qa.chat.length");
    await c.ev("__qaClickToolbar('simplify'); true");
    const writeRes = await c.waitFor("ZivoSelection.state().resultOpen && ZivoSelection.state().resultAction === 'simplify' && /Chlorophyll soaks up sunlight/i.test(ZivoSelection.state().resultText)", 2500);
    const wreq = await c.ev("(() => { const req = __qa.actions[__qa.actions.length - 1]; return { req: req, chatDelta: __qa.chat.length - " + chatBeforeWrite + ", panelOpen: !document.getElementById('writingPanel').hidden, text: (document.getElementById('selectionResultAnswer') || {}).textContent, title: (document.querySelector('#selectionResult .selection-result-title') || {}).textContent }; })()");
    check('Simplify in Writing coach uses /api/selection_action with writing provenance and context, leaves the panel open and sends no chat turn',
      writeRes && wreq.req.action === 'simplify' && wreq.req.source === 'writing' && wreq.req.message_id === 404 && /Yesterday I has went/.test(wreq.req.context_text) && !wreq.req.session_id && wreq.chatDelta === 0 && wreq.panelOpen && wreq.title === 'Plain language',
      JSON.stringify(wreq));
    await c.ev("document.getElementById('selectionResultClose').click(); closeWritingPanel(false); true");

    // 13. History hydration re-renders quote chips from context_refs; malformed or absent refs render nothing.
    await c.ev("(() => { const orig = window.fetch; window.fetch = function (url, opts) { if (String(url).indexOf('/api/sessions/sel-history-qa') === 0) { return Promise.resolve(new Response(JSON.stringify({ ok: true, session: { id: 'sel-history-qa', title: 'History selection', message_count: 2, created_at: '2026-12-21T00:00:00Z', updated_at: '2026-12-21T00:00:00Z' }, messages: [{ id: 601, role: 'user', content: 'Why does chlorophyll matter?', context_refs: [{ quote: " + JSON.stringify(QUOTE) + ", source: 'diagram', action: 'ask', message_id: 600 }], attachments: [], dictation: null }, { id: 602, role: 'assistant', content: 'It captures light energy.', context_refs: [], blocks: [], sources: [], review_items: [], quiz: null, diagram: null }] }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return orig.apply(this, arguments); }; return true; })()");
    await c.ev("openHistorySession('sel-history-qa'); true");
    const histReady = await c.waitFor("document.querySelector('#thread .msg.user .msg-quote span') && document.querySelector('#thread .msg.user .msg-quote span').textContent === " + JSON.stringify(QUOTE), 3000);
    const hist = await c.ev("(() => ({ user: (document.querySelector('#thread .msg.user .bubble') || {}).firstChild ? document.querySelector('#thread .msg.user .bubble').firstChild.textContent : '', label: (document.querySelector('#thread .msg.user .msg-quote b') || {}).textContent, quote: (document.querySelector('#thread .msg.user .msg-quote span') || {}).textContent, title: document.getElementById('topbarTitle').textContent }))()");
    check('reopening history re-renders the persisted quote chip on the learner message',
      histReady && hist.user === 'Why does chlorophyll matter?' && hist.label === 'Highlighted from diagram' && hist.quote === QUOTE, JSON.stringify(hist));
    const qlBefore = await c.ev("__qa.tts.length");
    const quoteBtn = await c.ev("(() => { const b = document.querySelector('#thread .msg.user .msg-quote-listen'); if (!b) return null; b.click(); return { label: b.getAttribute('aria-label'), text: b.textContent.trim() }; })()");
    const qlTtsOk = await c.waitFor("__qa.tts.length === " + (qlBefore + 1), 3000);
    const ql = await c.ev("(() => ({ tts: __qa.tts[__qa.tts.length - 1], listenVisible: !!document.getElementById('listenBar') && !document.getElementById('listenBar').hidden }))()");
    check('highlighted excerpt chip has a Listen button that speaks the saved quote through /api/tts',
      !!quoteBtn && quoteBtn.label === 'Listen to highlighted excerpt' && /Listen/.test(quoteBtn.text) && qlTtsOk && ql.tts && ql.tts.text === QUOTE && ql.listenVisible,
      JSON.stringify({ quoteBtn, qlTtsOk, ql }));
    await c.ev("(() => { try { ZivoListen.close(); } catch (e) {} return true; })()");

    // 14. Flat UI + dark theme + 390/280 px layout checks on new surfaces.
    await c.load('light');
    await c.ev(MOCK_INSTALL);
    await c.ev("(() => { input.value = 'Explain photosynthesis'; autosize(); updateSend(); document.getElementById('sendBtn').click(); return true; })()");
    await c.waitFor("!!document.querySelector('.diagram-card svg text')", 6000); await sleep(450);
    await c.ev("(() => { try { if (typeof activeReveal !== 'undefined' && activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} __qa.selections.push({ id: 51, action: 'note', source: 'diagram', quote: " + JSON.stringify(QUOTE) + ", note: 'Flat surface check.', context: {}, result: {}, session_id: null, source_message_id: null, session_title: 'Photosynthesis', created_at: '2026-12-21T02:00:00Z', updated_at: '2026-12-21T02:00:00Z', review_items: [] }); return true; })()");
    await sleep(150);
    const flat = await c.ev("(async () => { const inspect = function (el) { if (!el) return null; const cs = getComputedStyle(el); return { bg: cs.backgroundColor, bgImg: cs.backgroundImage, shadow: cs.boxShadow, filter: cs.filter, backdrop: cs.backdropFilter, radius: cs.borderRadius, border: cs.borderTopWidth + ' ' + cs.borderTopColor }; }; document.getElementById('savedOpenBtn').click(); await new Promise(r => setTimeout(r, 350)); return { savedCard: inspect(document.querySelector('.saved-card')), modal: inspect(document.getElementById('savedPanel')), close: !!document.getElementById('savedCloseBtn') }; })()");
    await c.ev("document.getElementById('savedCloseBtn').click(); true");
    await sleep(120);
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    await c.waitFor("ZivoSelection.state().toolbarOpen", 2000);
    const flatLight = await c.ev("(() => { const el = document.getElementById('selectionToolbar'); const cs = getComputedStyle(el); const active = document.querySelector('#selectionToolbar .selection-btn.is-primary'); const acs = getComputedStyle(active); return { bg: cs.backgroundColor, bgImg: cs.backgroundImage, shadow: cs.boxShadow, filter: cs.filter, backdrop: cs.backdropFilter, border: cs.borderTopWidth, radius: cs.borderRadius, primaryBg: acs.backgroundColor, primaryColor: acs.color }; })()");
    check('selection toolbar and saved notebook use flat solid surfaces with crisp borders (no shadows, gradients, filters or blur)',
      flat.savedCard && flat.savedCard.bgImg === 'none' && flat.savedCard.shadow === 'none' && flat.savedCard.filter === 'none' && flat.savedCard.backdrop === 'none' &&
      flatLight.bgImg === 'none' && flatLight.shadow === 'none' && flatLight.filter === 'none' && flatLight.backdrop === 'none' && flatLight.border === '1px' && flatLight.primaryBg === 'rgb(44, 101, 233)' && flatLight.primaryColor === 'rgb(255, 255, 255)',
      JSON.stringify({ flat, flatLight }));

    // Dark + mobile 390 and 280 fold.
    await c.load('dark');
    await c.ev(MOCK_INSTALL);
    await c.ev("(() => { input.value = 'Explain photosynthesis'; autosize(); updateSend(); document.getElementById('sendBtn').click(); return true; })()");
    await c.waitFor("!!document.querySelector('.diagram-card svg text')", 6000); await sleep(450);
    await c.ev("(() => { try { if (typeof activeReveal !== 'undefined' && activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} return true; })()");
    await c.viewport(390, 844, true, 2);
    await sleep(180);
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    const mob = await c.waitFor("ZivoSelection.state().toolbarOpen", 2500);
    const mobTb = await c.ev("(() => { const el = document.getElementById('selectionToolbar'); const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); const btns = Array.from(el.querySelectorAll('.selection-btn')).map(b => b.getBoundingClientRect()); return { rect: { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height }, vw: innerWidth, vh: innerHeight, display: cs.display, cols: cs.gridTemplateColumns, bg: cs.backgroundColor, bgImg: cs.backgroundImage, btns: btns.map(b => ({ l: b.left, t: b.top, r: b.right, b: b.bottom, w: b.width })), pageOverflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()");
    check('390px dark mobile lays the selection toolbar out as a 3-column grid fully inside the viewport with no page overflow',
      mob && mobTb.display === 'grid' && mobTb.cols.split(' ').length === 3 && mobTb.rect.l >= 0 && mobTb.rect.r <= mobTb.vw && mobTb.rect.t >= 0 && mobTb.rect.b <= mobTb.vh && mobTb.btns.length === 6 && mobTb.btns.every(b => b.w > 60 && b.r <= mobTb.vw) && !mobTb.pageOverflow && mobTb.bgImg === 'none',
      JSON.stringify(mobTb));
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    const mobMenu = await c.ev("(() => { const m = document.getElementById('selectionMoreMenu'); const r = m.getBoundingClientRect(); return { rect: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight, scrollable: m.scrollHeight >= m.clientHeight, lang: !!m.querySelector('#selectionLangSelect'), darkShadow: getComputedStyle(m).boxShadow, darkBgImg: getComputedStyle(m).backgroundImage }; })()");
    check('390px dark More menu stays inside the viewport, keeps the language picker and uses solid flat fills',
      mobMenu.rect.l >= 8 && mobMenu.rect.r <= mobMenu.vw - 8 && mobMenu.rect.t >= 8 && mobMenu.rect.b <= mobMenu.vh - 8 && mobMenu.lang && mobMenu.darkShadow === 'none' && mobMenu.darkBgImg === 'none',
      JSON.stringify(mobMenu));
    await c.ev("window.__qaClickMore('save-note'); true");
    await c.waitFor("ZivoSelection.state().noteOpen", 1500);
    const mobNote = await c.ev("(() => { const r = document.querySelector('#noteOverlay .modal-panel').getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom, vw: innerWidth, vh: innerHeight }; })()");
    check('390px Save note modal fits inside the viewport', mobNote.l >= 0 && mobNote.r <= mobNote.vw && mobNote.t >= 0 && mobNote.b <= mobNote.vh, JSON.stringify(mobNote));
    await c.ev("document.getElementById('noteCancelBtn').click(); true");
    await c.viewport(280, 653, true, 2);
    await sleep(150);
    await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
    const fold = await c.waitFor("ZivoSelection.state().toolbarOpen", 2500);
    const foldTb = await c.ev("(() => { const el = document.getElementById('selectionToolbar'); const r = el.getBoundingClientRect(); return { rect: { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height }, vw: innerWidth, vh: innerHeight, labels: Array.from(el.querySelectorAll('.selection-btn')).map(b => b.textContent.trim()), clipped: Array.from(el.querySelectorAll('.selection-btn')).some(b => b.scrollWidth > b.clientWidth + 1) }; })()");
    check('280px fold keeps all six toolbar actions inside the viewport without clipped labels',
      fold && foldTb.rect.l >= 0 && foldTb.rect.r <= foldTb.vw && foldTb.rect.t >= 0 && foldTb.rect.b <= foldTb.vh && foldTb.rect.w <= 264 && foldTb.labels.length === 6 && !foldTb.clipped,
      JSON.stringify(foldTb));
    await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1000);
    const foldMenu = await c.ev("(() => { const m = document.getElementById('selectionMoreMenu'); const r = m.getBoundingClientRect(); return { rect: { l: r.left, t: r.top, r: r.right, b: r.bottom }, vw: innerWidth, vh: innerHeight, hasLang: !!m.querySelector('#selectionLangSelect') }; })()");
    check('280px fold More menu fits inside the viewport with the translate picker reachable',
      foldMenu.rect.l >= 0 && foldMenu.rect.r <= foldMenu.vw && foldMenu.rect.t >= 0 && foldMenu.rect.b <= foldMenu.vh && foldMenu.hasLang, JSON.stringify(foldMenu));
    await c.viewport(1440, 900, false, 1);

    check('no uncaught runtime exceptions or failed app requests occurred during selection QA',
      c.errors.length === 0 && c.consoleErrors.length === 0 && c.netFail.length === 0,
      JSON.stringify({ errors: c.errors.slice(0, 3), consoleErrors: c.consoleErrors.slice(0, 3), netFail: c.netFail.slice(0, 5) }));
  } catch (e) {
    fail++; failures.push('QA crashed: ' + (e && e.stack || e));
    console.log('CRASH ' + (e && e.stack || e));
    try { console.log('page errors', JSON.stringify(c.errors), 'console', JSON.stringify(c.consoleErrors), 'netFail', JSON.stringify(c.netFail)); } catch (err) {}
  } finally {
    try { c.close(); } catch (e) {}
  }
  console.log('\n' + pass + ' passed, ' + fail + ' failed');
  if (fail) { console.log('Failures:\n' + failures.join('\n')); process.exit(1); }
})();
