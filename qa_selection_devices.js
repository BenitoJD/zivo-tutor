#!/usr/bin/env node
/* Selection toolbar, More menu, note modal, flashcard result, Notebook and
 * Review room responsive QA across desktop, tablet, phone, foldable and
 * landscape devices. Reuses the deterministic mock setup from qa_selection.js.
 * Requires Zivo (ZIVO_URL) and Chrome CDP (CDP_URL). */
const fs = require('fs');
const path = require('path');
const { connect } = require('./qa_lib.js');
const OUT = '/tmp/zivo_selection_devices_qa';
fs.mkdirSync(OUT, { recursive: true });
const QUOTE = 'Chlorophyll in thylakoid membranes absorbs light energy.';
const DEVICES = [
  { n: 'desktop-1440x900', w: 1440, h: 900, dpr: 1, m: 0 },
  { n: 'tablet-1024x768', w: 1024, h: 768, dpr: 2, m: 1 },
  { n: 'tablet-768x1024', w: 768, h: 1024, dpr: 2, m: 1 },
  { n: 'tablet-600x960', w: 600, h: 960, dpr: 2, m: 1 },
  { n: 'phone-430x932', w: 430, h: 932, dpr: 3, m: 1 },
  { n: 'phone-390x844', w: 390, h: 844, dpr: 3, m: 1 },
  { n: 'phone-375x667', w: 375, h: 667, dpr: 2, m: 1 },
  { n: 'phone-320x568', w: 320, h: 568, dpr: 2, m: 1 },
  { n: 'fold-280x653', w: 280, h: 653, dpr: 2, m: 1 },
  { n: 'landscape-932x430', w: 932, h: 430, dpr: 2, m: 1 },
  { n: 'landscape-844x390', w: 844, h: 390, dpr: 3, m: 1 },
  { n: 'landscape-568x320', w: 568, h: 320, dpr: 2, m: 1 },
  { n: 'landscape-480x320', w: 480, h: 320, dpr: 2, m: 1 },
  { n: 'zoom400-320x225', w: 320, h: 225, dpr: 1, m: 0 }
];
let pass = 0, fail = 0; const failures = [];
const SHOT_DEVICES = new Set(['phone-390x844', 'fold-280x653', 'phone-320x568', 'landscape-568x320', 'zoom400-320x225']);
function check(name, ok, detail) {
  if (ok) pass++;
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 900) : '')); console.log('FAIL  ' + name + (detail ? '  ' + String(detail).slice(0, 900) : '')); }
}
const TINY_WAV = 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAACJWAAACABAAZGF0YQAAAAA=';
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Light capture"><title>Light capture</title><desc>Chlorophyll absorbs light energy</desc><rect x="6" y="6" width="308" height="188" rx="14" fill="#eef5ff"/><text x="160" y="76" text-anchor="middle" font-size="18" font-weight="700" fill="#12224a">Sunlight captured</text><text x="160" y="116" text-anchor="middle" font-size="16" fill="#12224a">Chlorophyll in thylakoid membranes absorbs light energy.</text></svg>';
const BLOCKS = [{ type: 'steps', title: 'Light reactions', steps: [{ title: 'Capture light', detail: 'Chlorophyll absorbs light energy in the thylakoid membrane.' }, { title: 'Split water', detail: 'Water provides electrons and oxygen.' }] }];
const src = fs.readFileSync(path.join(process.cwd(), 'qa_selection.js'), 'utf8');
const mm = src.match(/const MOCK_INSTALL = `([\s\S]*?)`;\n\n\(async/);
if (!mm) throw new Error('could not extract MOCK_INSTALL');
const MOCK_INSTALL = (new Function('TINY_WAV', 'BLOCKS', 'SVG', 'return `' + mm[1].replace(/`/g, '\\`') + '`;'))(TINY_WAV, BLOCKS, SVG);

(async () => {
  const c = await connect({ out: OUT });
  let ws = null;
  try {
    const tabs = await (await fetch((process.env.CDP_URL || 'http://127.0.0.1:9222') + '/json/list')).json();
    const page = tabs.find(t => t.type === 'page') || tabs[0];
    ws = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map();
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); }
    };
    const raw = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    await raw('Page.enable'); await raw('Runtime.enable'); await raw('Network.enable');
    await raw('Network.setBypassServiceWorker', { bypass: true });
    await raw('Network.setCacheDisabled', { cacheDisabled: true });
    for (const d of DEVICES) {
      await c.viewport(d.w, d.h, !!d.m, d.dpr);
      c.errors.length = 0; c.consoleErrors.length = 0; c.netFail.length = 0;
      const loaded = await c.load('light');
      if (!loaded) { check('boot ' + d.n, false); continue; }
      await c.sleep(220);
      await c.ev(MOCK_INSTALL);
      await c.ev("(() => { input.value = 'Explain photosynthesis'; autosize(); updateSend(); document.getElementById('sendBtn').click(); return true; })()");
      const rendered = await c.waitFor("!!document.querySelector('.msg.ai[data-message-id=\"501\"] .diagram-card svg text') && !!document.querySelector('.study-blocks .lb-steps-card')", 7000);
      await c.sleep(700);
      await c.ev("(() => { try { if (typeof activeReveal !== 'undefined' && activeReveal && activeReveal.complete) activeReveal.complete(); } catch (e) {} return true; })()");
      await c.sleep(950);
      await c.ev("(() => { const t = document.querySelector('.diagram-card svg text'); if (!t) return true; const r = t.getBoundingClientRect(); const y = Math.max(0, scrollY + r.top - Math.min(innerHeight * 0.35, 180)); window.scrollTo(0, y); return true; })()");
      await c.sleep(220);
      const sel = await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + ")");
      const shown = await c.waitFor("ZivoSelection.state().toolbarOpen", 2500);
      const tb = await c.ev(`(() => {
        const el = document.getElementById('selectionToolbar'); const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
        const btns = [...el.querySelectorAll('.selection-btn')].map(b => { const br = b.getBoundingClientRect(); return { t: b.textContent.trim(), l: Math.round(br.left), r: Math.round(br.right), t0: Math.round(br.top), b: Math.round(br.bottom), sw: b.scrollWidth, cw: b.clientWidth }; });
        return { open: ZivoSelection.state().toolbarOpen, rect: { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) },
          vw: innerWidth, vh: innerHeight, display: cs.display, labels: btns.map(b => b.t), btns, clipped: btns.filter(b => b.sw > b.cw + 2).map(b => b.t),
          docSw: document.documentElement.scrollWidth, active: ZivoSelection.state().active && ZivoSelection.state().active.quote, sel: ${JSON.stringify(sel)} };
      })()`);
      const tbF = [];
      if (!rendered) tbF.push('noReply');
      if (!sel || !sel.ok) tbF.push('selectFailed=' + JSON.stringify(sel));
      if (!shown || !tb.open) tbF.push('notOpen');
      if (tb.active !== QUOTE) tbF.push('activeQuote');
      if (tb.rect.l < -1 || tb.rect.r > tb.vw + 1 || tb.rect.t < -1 || tb.rect.b > tb.vh + 1) tbF.push('toolbarOut ' + JSON.stringify(tb.rect) + ' ' + tb.vw + 'x' + tb.vh);
      if (tb.labels.join('|') !== 'Explain|Simplify|Example|Quiz me|Listen|More') tbF.push('labels=' + tb.labels.join('|'));
      if (tb.clipped.length) tbF.push('clipped=' + tb.clipped.join(','));
      if (tb.docSw > tb.vw + 1) tbF.push('docScrollX=' + tb.docSw + '/' + tb.vw);
      check('selection toolbar ' + d.n, tbF.length === 0, tbF.join(', ') + ' ' + JSON.stringify({ rect: tb.rect, vw: tb.vw, vh: tb.vh, clipped: tb.clipped, btns: tb.btns }));
      if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('toolbar-' + d.n); }

      // More menu
      await c.ev("__qaClickToolbar('more'); true");
      const moreOpen = await c.waitFor("ZivoSelection.state().moreOpen", 1800);
      const menu = await c.ev(`(() => {
        const m = document.getElementById('selectionMoreMenu'); const r = m.getBoundingClientRect();
        const items = [...m.querySelectorAll('.selection-menu-item, .selection-translate-go, .selection-lang-select')].map(b => { const br = b.getBoundingClientRect(); return { t: (b.textContent || b.value || '').trim().slice(0, 30), l: Math.round(br.left), r: Math.round(br.right), t0: Math.round(br.top), b: Math.round(br.bottom), visible: br.bottom > r.top && br.top < r.bottom }; });
        const clipped = [...m.querySelectorAll('.selection-menu-item, .selection-translate-go')].filter(b => b.clientWidth > 0 && b.scrollWidth > b.clientWidth + 2).map(b => b.textContent.trim());
        return { open: ZivoSelection.state().moreOpen, rect: { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom) }, vw: innerWidth, vh: innerHeight, scrollH: m.scrollHeight, clientH: m.clientHeight, overflowY: getComputedStyle(m).overflowY, lang: !!m.querySelector('#selectionLangSelect'), items, clipped, docSw: document.documentElement.scrollWidth };
      })()`);
      const mF = [];
      if (!moreOpen || !menu.open) mF.push('notOpen');
      if (menu.rect.l < -1 || menu.rect.r > menu.vw + 1 || menu.rect.t < -1 || menu.rect.b > menu.vh + 1) mF.push('menuOut ' + JSON.stringify(menu.rect) + ' ' + menu.vw + 'x' + menu.vh);
      if (!menu.lang) mF.push('noLang');
      if (menu.clipped.length) mF.push('clipped=' + menu.clipped.join('|'));
      if (menu.scrollH > menu.clientH + 1 && !/(auto|scroll)/.test(menu.overflowY)) mF.push('notScrollable');
      if (menu.docSw > menu.vw + 1) mF.push('docScrollX');
      // Ensure the language picker can be revealed inside the menu without moving the page.
      const langReveal = await c.ev(`(() => { const m=document.getElementById('selectionMoreMenu'), l=document.getElementById('selectionLangSelect'); if(!l) return null; l.scrollIntoView({ block: 'nearest', inline: 'nearest' }); const r=l.getBoundingClientRect(), mr=m.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), ml: Math.round(mr.left), mr: Math.round(mr.right), mt: Math.round(mr.top), mb: Math.round(mr.bottom), vw: innerWidth, vh: innerHeight }; })()`);
      if (langReveal && (langReveal.l < langReveal.ml - 1 || langReveal.r > langReveal.mr + 1 || langReveal.t < langReveal.mt - 1 || langReveal.b > langReveal.mb + 1)) mF.push('langOut ' + JSON.stringify(langReveal));
      check('more menu ' + d.n, mF.length === 0, mF.join(', ') + ' ' + JSON.stringify({ rect: menu.rect, scrollH: menu.scrollH, clientH: menu.clientH, clipped: menu.clipped, langReveal }));
      if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('more-' + d.n); }

      // Save note modal
      await c.ev("__qaClickMore('save-note'); true");
      const noteOpen = await c.waitFor("ZivoSelection.state().noteOpen", 1800);
      const note = await c.ev(`(() => {
        const p = document.querySelector('#noteOverlay .modal-panel'); const r = p.getBoundingClientRect();
        const ta = document.getElementById('noteTextInput'), save = document.getElementById('noteSaveBtn'), cancel = document.getElementById('noteCancelBtn');
        const rr = e => { if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), sw: e.scrollWidth, cw: e.clientWidth }; };
        return { open: ZivoSelection.state().noteOpen, rect: rr(p), vw: innerWidth, vh: innerHeight, ta: rr(ta), save: rr(save), cancel: rr(cancel), pSW: p.scrollWidth, pCW: p.clientWidth, pSH: p.scrollHeight, pCH: p.clientHeight, bodyOverflowY: getComputedStyle(p.querySelector('.modal-body')).overflowY, docSw: document.documentElement.scrollWidth };
      })()`);
      const nF = [];
      if (!noteOpen || !note.open) nF.push('notOpen');
      if (!note.rect || note.rect.l < -1 || note.rect.r > note.vw + 1 || note.rect.t < -1 || note.rect.b > note.vh + 1) nF.push('panelOut ' + JSON.stringify(note.rect) + ' ' + note.vw + 'x' + note.vh);
      if (note.pSW > note.pCW + 1) nF.push('panelScrollX');
      if (note.save && (note.save.r > note.vw + 1 || note.save.b > note.vh + 1 || note.save.l < -1 || note.save.t < note.rect.t - 1 || note.save.b > note.rect.b + 1)) nF.push('saveOut ' + JSON.stringify(note.save) + ' panel=' + JSON.stringify(note.rect));
      if (note.cancel && (note.cancel.r > note.vw + 1 || note.cancel.b > note.vh + 1 || note.cancel.l < -1 || note.cancel.t < note.rect.t - 1 || note.cancel.b > note.rect.b + 1)) nF.push('cancelOut ' + JSON.stringify(note.cancel) + ' panel=' + JSON.stringify(note.rect));
      if (note.docSw > note.vw + 1) nF.push('docScrollX');
      check('note modal ' + d.n, nF.length === 0, nF.join(', ') + ' ' + JSON.stringify({ rect: note.rect, save: note.save, cancel: note.cancel }));
      if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('note-' + d.n); }
      await c.ev("document.getElementById('noteCancelBtn').click(); true");
      await c.sleep(280);

      // Flashcards result card, Notebook drawer and Review room
      await c.sleep(280);
      await c.ev("(() => { const t = document.querySelector('.diagram-card svg text'); if (!t) return true; const r = t.getBoundingClientRect(); const y = Math.max(0, scrollY + r.top - Math.min(innerHeight * 0.35, 180)); window.scrollTo(0, y); return true; })()");
      await c.sleep(220);
      await c.ev("window.__qaSelectSvg(" + JSON.stringify(QUOTE) + "); true");
      await c.waitFor("ZivoSelection.state().toolbarOpen", 2200);
      await c.ev("__qaClickToolbar('more'); true"); await c.waitFor("ZivoSelection.state().moreOpen", 1200);
      await c.ev("__qaClickMore('flashcards'); true");
      const deckReady = await c.waitFor("ZivoSelection.state().resultOpen && ZivoSelection.state().resultAction === 'flashcards' && document.querySelectorAll('#selectionResult .selection-fc-item').length >= 3", 3000);
      const deck = await c.ev(`(() => {
        const el = document.getElementById('selectionResult'); const r = el.getBoundingClientRect();
        const rr = e => { if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), sw: e.scrollWidth, cw: e.clientWidth }; };
        const buttons = [...el.querySelectorAll('.selection-result-foot .pg-btn')].map(b => ({ text: b.textContent.trim(), ...rr(b) }));
        const body = el.querySelector('.selection-result-body');
        return { open: ZivoSelection.state().resultOpen, rect: rr(el), vw: innerWidth, vh: innerHeight, buttons, items: el.querySelectorAll('.selection-fc-item').length, bodyOverflowY: getComputedStyle(body).overflowY, bodySH: body.scrollHeight, bodyCH: body.clientHeight, pSW: el.scrollWidth, pCW: el.clientWidth, docSw: document.documentElement.scrollWidth };
      })()`);
      const dF = [];
      if (!deckReady || !deck.open) dF.push('notOpen');
      if (deck.rect.l < -1 || deck.rect.r > deck.vw + 1 || deck.rect.t < -1 || deck.rect.b > deck.vh + 1) dF.push('resultOut ' + JSON.stringify(deck.rect) + ' ' + deck.vw + 'x' + deck.vh);
      if (deck.pSW > deck.pCW + 1) dF.push('resultScrollX');
      if (deck.buttons.length !== 3 || deck.buttons.some(b => b.l < deck.rect.l - 1 || b.r > deck.rect.r + 1 || b.t < deck.rect.t - 1 || b.b > deck.rect.b + 1)) dF.push('buttonsOut ' + JSON.stringify(deck.buttons) + ' card=' + JSON.stringify(deck.rect));
      if (deck.bodySH > deck.bodyCH + 1 && !/(auto|scroll)/.test(deck.bodyOverflowY)) dF.push('bodyNotScrollable');
      if (deck.docSw > deck.vw + 1) dF.push('docScrollX');
      check('result card ' + d.n, dF.length === 0, dF.join(', ') + ' ' + JSON.stringify({ rect: deck.rect, buttons: deck.buttons, bodySH: deck.bodySH, bodyCH: deck.bodyCH }));
      if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('result-' + d.n); }
      if (deckReady) {
        await c.ev("document.getElementById('selectionOpenNotebook').click(); true");
        const savedReady = await c.waitFor("ZivoSelection.state().savedOpen && ZivoSelection.state().savedLoaded !== false && document.querySelectorAll('.saved-card').length >= 1", 3000);
        const nb = await c.ev(`(() => {
          const ov = document.getElementById('savedOverlay'), p = document.getElementById('savedPanel'), body = p.querySelector('.modal-body') || p;
          const rr = e => { if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), sw: e.scrollWidth, cw: e.clientWidth }; };
          const card = document.querySelector('.saved-card'); const btns = [...document.querySelectorAll('.saved-card .saved-actions .pg-btn')].map(b => ({ text: b.textContent.trim(), ...rr(b) }));
          return { open: ZivoSelection.state().savedOpen, hidden: ov.hidden, panel: rr(p), body: rr(body), card: rr(card), btns, vw: innerWidth, vh: innerHeight, pSW: p.scrollWidth, pCW: p.clientWidth, bodyOverflowY: getComputedStyle(body).overflowY, bodySH: body.scrollHeight, bodyCH: body.clientHeight, docSw: document.documentElement.scrollWidth };
        })()`);
        const sF = [];
        if (!savedReady || !nb.open || nb.hidden) sF.push('notOpen');
        if (nb.panel.l < -1 || nb.panel.r > nb.vw + 1 || nb.panel.t < -1 || nb.panel.b > nb.vh + 1) sF.push('notebookOut ' + JSON.stringify(nb.panel) + ' ' + nb.vw + 'x' + nb.vh);
        if (nb.pSW > nb.pCW + 1) sF.push('notebookScrollX');
        if (nb.card && (nb.card.l < nb.body.l - 1 || nb.card.r > nb.body.r + 1 || nb.card.sw > nb.card.cw + 1)) sF.push('cardOut ' + JSON.stringify({ card: nb.card, body: nb.body }));
        if (nb.bodySH > nb.bodyCH + 1 && !/(auto|scroll)/.test(nb.bodyOverflowY)) sF.push('bodyNotScrollable');
        if (nb.docSw > nb.vw + 1) sF.push('docScrollX');
        check('notebook drawer ' + d.n, sF.length === 0, sF.join(', ') + ' ' + JSON.stringify({ panel: nb.panel, body: nb.body, card: nb.card, btns: nb.btns }));
        if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('notebook-' + d.n); }
        // Review now from Notebook
        await c.ev("(() => { const b = [...document.querySelectorAll('.saved-card .saved-actions .pg-btn')].find(x => /Review now/i.test(x.textContent)); if (b) { try { b.scrollIntoView({ block: 'nearest' }); } catch (e) {} b.click(); } return true; })()");
        const revOpen = await c.waitFor("!document.getElementById('reviewOverlay').hidden && !ZivoSelection.state().savedOpen", 3200);
        const rev = await c.ev(`(() => {
          const ov = document.getElementById('reviewOverlay'), p = ov.querySelector('.review-panel'), body = ov.querySelector('.review-body');
          const rr = e => { if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), sw: e.scrollWidth, cw: e.clientWidth }; };
          const title = ov.querySelector('.review-title'), close = document.getElementById('reviewClose'); const card = ov.querySelector('.review-fc-card') || ov.querySelector('.review-card');
          return { open: !ov.hidden, panel: rr(p), body: rr(body), title: rr(title), close: rr(close), card: rr(card), vw: innerWidth, vh: innerHeight, pSW: p.scrollWidth, pCW: p.clientWidth, pSH: p.scrollHeight, pCH: p.clientHeight, bodyOverflowY: getComputedStyle(body).overflowY, bodySH: body.scrollHeight, bodyCH: body.clientHeight, docSw: document.documentElement.scrollWidth, text: (ov.querySelector('.review-fc-text') || {}).textContent || '' };
        })()`);
        const rF = [];
        if (!revOpen || !rev.open) rF.push('notOpen');
        if (rev.panel.l < -1 || rev.panel.r > rev.vw + 1 || rev.panel.t < -1 || rev.panel.b > rev.vh + 1) rF.push('reviewOut ' + JSON.stringify(rev.panel) + ' ' + rev.vw + 'x' + rev.vh);
        if (rev.pSW > rev.pCW + 1) rF.push('panelScrollX');
        if (rev.close && (rev.close.r > rev.vw + 1 || rev.close.b > rev.vh + 1)) rF.push('closeOut');
        if (rev.title && (rev.title.r > rev.vw + 1 || rev.title.l < -1)) rF.push('titleOut');
        if (rev.bodySH > rev.bodyCH + 1 && !/(auto|scroll)/.test(rev.bodyOverflowY)) rF.push('bodyNotScrollable');
        if (rev.docSw > rev.vw + 1) rF.push('docScrollX');
        check('review room ' + d.n, rF.length === 0, rF.join(', ') + ' ' + JSON.stringify({ panel: rev.panel, title: rev.title, close: rev.close, card: rev.card, body: rev.body }));
        if (SHOT_DEVICES.has(d.n)) { await c.sleep(180); await c.shot('review-' + d.n); }
        await c.ev("(() => { const b=document.getElementById('reviewClose'); if(b) b.click(); return true; })()");
        await c.waitFor("document.getElementById('reviewOverlay').hidden", 1800);
        await c.sleep(150);
      }
      await c.ev("(() => { const d=document.getElementById('selectionResultDone'); if(d) d.click(); const n=document.getElementById('savedCloseBtn'); if(n && !document.getElementById('savedOverlay').hidden) n.click(); return true; })()");
      await c.sleep(180);
      check('runtime errors ' + d.n, c.errors.length === 0 && c.consoleErrors.length === 0 && c.netFail.length === 0, JSON.stringify({ errors: c.errors.slice(0, 3), console: c.consoleErrors.slice(0, 3), netFail: c.netFail.slice(0, 5) }));
      if (d.w === 390 || d.w === 280 || (d.w === 568 && d.h === 320) || d.w === 1440) await c.shot('sel-' + d.n + '.png');
    }
  } catch (e) {
    fail++; failures.push('QA crashed: ' + (e && e.stack || e)); console.log('CRASH ' + (e && e.stack || e));
    try { console.log('page state', JSON.stringify({ errors: c.errors, console: c.consoleErrors, netFail: c.netFail })); } catch (err) {}
  } finally {
    try { c.close(); } catch (e) {}
    try { ws && ws.close(); } catch (e) {}
  }
  console.log('\nSELECTION DEVICES SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed across ' + DEVICES.length + ' devices; screenshots=' + OUT);
  if (fail) { console.log('Failures:\n - ' + failures.slice(0, 60).join('\n - ')); process.exitCode = 1; }
})();
