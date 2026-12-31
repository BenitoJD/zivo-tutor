#!/usr/bin/env node
/* Browser QA for the simple study chatbot surface.
 * Verifies the calm shell, bottom Make it stick / What next? rails, real
 * /api/study endpoints, focused Quick check and Flashcards views, mic dictation
 * into the composer, opt-in Speak replies, Tools area, and Light/Dark desktop
 * plus 390px responsive layout. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const fs = require('fs');
const { execFileSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_simple_study_qa';
fs.mkdirSync(OUT, { recursive: true });

let passed = 0, failed = 0;
const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 1400)));
  if (ok) passed++; else { failed++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const REPLY = 'Ice floats because water expands when it freezes. In most liquids, cooling lets molecules pack closer together and become denser. Water is different: its molecules form an open crystal lattice held by hydrogen bonds, so the same mass takes up more volume and ice becomes about 9 percent less dense than liquid water. A useful picture is a crowded room where everyone holds hands in a rigid grid. They end up taking more space than when they stand loosely. That open structure also explains why ice insulates the water below it, helping fish survive under a frozen lake.';

function seedTurn() {
  const py = `
import json, time, history_db
sid = 'qa-simple-' + str(int(time.time() * 1000))
saved = history_db.save_turn(sid, 'Why does ice float?', ${JSON.stringify(REPLY)})
print(json.dumps({'sid': sid, 'user_id': saved.get('user_message_id'), 'assistant_id': saved.get('assistant_message_id')}))
`;
  const out = execFileSync('.venv/bin/python', ['-c', py], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000 });
  return JSON.parse(out.trim().split('\n').pop());
}

(async () => {
  const seeded = seedTurn();
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-starter-dismissed-v1': '1', 'zivo-speak-replies': '0' });
    const ready = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsSimple === "1" && !!document.getElementById("zsSpeakBtn")', 12000);
    await sleep(800);
    check('simple study shell boots', ready);

    // ── 1. Shell: minimal sidebar and topbar ─────────────────────────
    const shell = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const ids = ['sidebarNewChat','reviewOpenBtn','sideNavToolsBtn','zsSettingsBtn','zsSpeakBtn','dictationBtn','writingBtn','jobsBtn','themeBtn','newChat','voiceToggleBtn','mobilePageStrip','zavDailyLoop','heroOrbBtn','profilePrompt','degradedBanner','waveBtn','reasonBtn','teachBtn','voiceSpeedBtn','cmdkQuickBtn'];
      const seen = {}; ids.forEach(id => { seen[id] = vis(document.getElementById(id)); });
      const rows = ['sidebarNewChat','reviewOpenBtn','sideNavToolsBtn','zsSettingsBtn'].map(id => { const r = document.getElementById(id).getBoundingClientRect(); return { id, t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height), text: String(document.getElementById(id).textContent || '').replace(/\\s+/g,' ').trim() }; });
      const speak = document.getElementById('zsSpeakBtn');
      const sr = speak.getBoundingClientRect();
      const swEl = speak.querySelector('.zs-speak-switch');
      return { seen, rows, speakPressed: speak.getAttribute('aria-pressed'), speakText: speak.textContent.trim(), speakRect: { l: sr.left, r: sr.right, t: sr.top, b: sr.bottom }, speakSwitch: !!swEl, speakSwitchBox: swEl ? { w: Math.round(swEl.getBoundingClientRect().width), h: Math.round(swEl.getBoundingClientRect().height) } : null, speakKnob: !!speak.querySelector('.zs-speak-knob'), speakSlash: !!speak.querySelector('.zs-off-slash'), vw: innerWidth, sw: document.documentElement.scrollWidth };
    })()`);
    check('sidebar shows only New chat, Review, Tools, Settings rows',
      shell.seen.sidebarNewChat && shell.seen.reviewOpenBtn && shell.seen.sideNavToolsBtn && shell.seen.zsSettingsBtn &&
      !shell.seen.dictationBtn && !shell.seen.writingBtn && !shell.seen.jobsBtn && !shell.seen.themeBtn && !shell.seen.newChat && !shell.seen.voiceToggleBtn &&
      !shell.seen.mobilePageStrip && !shell.seen.zavDailyLoop && !shell.seen.profilePrompt && !shell.seen.cmdkQuickBtn,
      JSON.stringify(shell.seen));
    check('sidebar rows are stacked, aligned, unclipped and compact',
      shell.rows.every(x => x.h >= 30 && x.h <= 46 && x.l >= 0 && x.r <= 280) &&
      shell.rows[0].b <= shell.rows[1].t + 2 && shell.rows[1].b <= shell.rows[2].t + 2 && shell.rows[2].b <= shell.rows[3].t + 2 &&
      /New chat/.test(shell.rows[0].text) && /Review/.test(shell.rows[1].text) && /Tools/.test(shell.rows[2].text) && /Settings/.test(shell.rows[3].text),
      JSON.stringify(shell.rows));
    const sideIco = await c.ev(`(() => {
      const info = (id, sel, labelSel) => {
        const btn = document.getElementById(id); const el = btn ? btn.querySelector(sel) : null; const lbl = btn ? btn.querySelector(labelSel) : null;
        if (!el || !lbl) return null;
        const img = el.querySelector('img'); const r = el.getBoundingClientRect(); const lr = lbl.getBoundingClientRect(); const cs = getComputedStyle(el); const cy = x => (x.top + x.bottom) / 2;
        return { src: img ? img.getAttribute('src') : '', loaded: !!(img && img.complete && img.naturalWidth > 0), vis: cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2, l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height, dy: Math.abs(cy(r) - cy(lr)) };
      };
      return { review: info('reviewOpenBtn', '.sidebar-mini-art', '.review-open-label'), tools: info('sideNavToolsBtn', '.side-nav-launcher-thumb', '.side-nav-launcher-label'), settings: info('zsSettingsBtn', '.zs-side-art', '.zs-side-label') };
    })()`);
    check('sidebar Review, Tools and Settings rows show the old illustrated thumbnails aligned with their labels',
      ['review','tools','settings'].every(k => sideIco[k] && sideIco[k].vis && sideIco[k].loaded && sideIco[k].w >= 24 && sideIco[k].w <= 34 && sideIco[k].h >= 18 && sideIco[k].h <= 26 && sideIco[k].dy <= 2 && /\/site\/assets\/tools\//.test(sideIco[k].src)) &&
      Math.abs(sideIco.review.l - sideIco.tools.l) <= 1 && Math.abs(sideIco.review.l - sideIco.settings.l) <= 1 &&
      /review\.webp/.test(sideIco.review.src) && /explore\.webp/.test(sideIco.tools.src) && /settings\.svg/.test(sideIco.settings.src),
      JSON.stringify(sideIco));
    check('topbar shows opt-in Speak replies off by default and no side-quest buttons',
      shell.seen.zsSpeakBtn && shell.speakPressed === 'false' && /Speak replies/.test(shell.speakText) &&
      shell.speakRect.l >= 0 && shell.speakRect.r <= shell.vw && shell.sw <= shell.vw + 1 &&
      shell.speakSwitch && shell.speakKnob && !shell.speakSlash && shell.speakSwitchBox && shell.speakSwitchBox.w >= 24 && shell.speakSwitchBox.h >= 14 && (shell.speakRect.b - shell.speakRect.t) >= 30 && (shell.speakRect.b - shell.speakRect.t) <= 38,
      JSON.stringify({ speak: shell.speakRect, vw: shell.vw, sw: shell.sw, pressed: shell.speakPressed, sw: shell.speakSwitchBox, knob: shell.speakKnob, slash: shell.speakSlash }));

    // ── 2. Home and composer ─────────────────────────────────────────
    const home = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const sug = [...document.querySelectorAll('#welcome .suggestion')].map(b => {
        const r = b.getBoundingClientRect(); const artEl = b.querySelector('.sug-art'); const img = artEl ? artEl.querySelector('img') : null; const ar = artEl ? artEl.getBoundingClientRect() : null;
        return { text: b.textContent.trim(), art: vis(artEl), imgLoaded: !!(img && img.complete && img.naturalWidth > 0), imgSrc: img ? img.getAttribute('src') : '', artRect: ar ? { l: ar.left, r: ar.right, t: ar.top, b: ar.bottom, w: ar.width, h: ar.height } : null, r: { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height } };
      });
      const orb = document.getElementById('heroOrbBtn'); const canvas = document.getElementById('heroOrb');
      const orbR = orb ? orb.getBoundingClientRect() : null; const h1El = document.querySelector('#welcome h1'); const h1R = h1El ? h1El.getBoundingClientRect() : null;
      const orbInfo = orb && orbR ? { vis: vis(orb), l: orbR.left, r: orbR.right, t: orbR.top, b: orbR.bottom, w: orbR.width, h: orbR.height, canvasW: canvas ? canvas.width : 0, canvasH: canvas ? canvas.height : 0, aboveHeadline: h1R ? orbR.bottom <= h1R.top + 1 : false, cursor: getComputedStyle(orb).cursor } : null;
      const comp = document.querySelector('.composer').getBoundingClientRect();
      const parts = ['plus: .zivo-upload-btn', 'input: #input', 'mic: #zsMicBtn', 'send: #sendBtn'].map(x => { const [n, s] = x.split(': '); const el = document.querySelector(s); const r = el ? el.getBoundingClientRect() : null; return { n, vis: vis(el), r: r ? { l: r.left, r: r.right, t: r.top, b: r.bottom } : null }; });
      return { welcome: vis(document.getElementById('welcome')), h1: (h1El || {}).textContent || '', sub: (document.querySelector('#welcome .welcome-sub') || {}).textContent || '', sug, orb: orbInfo, comp: { l: comp.left, r: comp.right, t: comp.top, b: comp.bottom }, parts, starter: !!document.getElementById('starterModal') && vis(document.getElementById('starterModal')), wrongControls: ['reasonBtn','teachBtn','voiceSpeedBtn','waveBtn','voiceMicBtn'].filter(id => vis(document.getElementById(id))) };
    })()`);
    check('welcome is clean: orb, headline, subline and four illustrated suggestion cards, no starter modal',
      home.welcome && /Learn/.test(home.h1) && /make it stick/i.test(home.sub) && home.sug.length === 4 && home.sug.every(x => x.text && !/Why is the sky blue\?Teach/.test(x.text)) && !home.starter,
      JSON.stringify(home));
    check('welcome suggestions restore the old artwork in a four-up illustrated card grid',
      home.sug.length === 4 && home.sug.every(x => x.art && x.imgLoaded && /\/site\/assets\/tools\//.test(x.imgSrc) && x.artRect && x.artRect.w >= 100 && x.artRect.h >= 75 && x.r.w >= 125 && x.r.h >= 145 && x.r.h <= 230) &&
      new Set(home.sug.map(x => Math.round(x.r.l))).size === 4 && new Set(home.sug.map(x => Math.round(x.r.t))).size === 1 &&
      home.sug.every(x => x.r.l >= 0 && x.r.r <= shell.vw + 1) &&
      /explore\.webp/.test(home.sug[0].imgSrc) && /speaking\.svg/.test(home.sug[1].imgSrc) && /diagrams\.webp/.test(home.sug[2].imgSrc) && /practice\.webp/.test(home.sug[3].imgSrc),
      JSON.stringify(home.sug.map(x => ({ text: x.text, art: x.art, img: x.imgSrc, ar: x.artRect, r: x.r }))));
    check('hero orb is back, animated, above the headline and taps like a voice button',
      home.orb && home.orb.vis && home.orb.w >= 120 && home.orb.h >= 120 && home.orb.w === home.orb.h && home.orb.canvasW >= 200 && home.orb.aboveHeadline && home.orb.l >= 0 && home.orb.r <= shell.vw && home.orb.cursor === 'pointer' && home.sug.every(x => x.r.t >= home.orb.b - 80),
      JSON.stringify({ orb: home.orb, sug: home.sug.map(x => x.r) }));
    await c.shot('00-home-light');
    check('composer shows only plus, input, mic and send, all inside the composer',
      home.parts.every(x => x.vis && x.r.l >= home.comp.l - 1 && x.r.r <= home.comp.r + 1 && x.r.t >= home.comp.t - 2 && x.r.b <= home.comp.b + 2) &&
      home.parts[0].r.l < home.parts[1].r.l && home.parts[1].r.l < home.parts[2].r.l && home.parts[2].r.r <= home.parts[3].r.l + 3 &&
      home.wrongControls.length === 0,
      JSON.stringify(home));

    // ── 3. Composer plus menu ────────────────────────────────────────
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    const plusOk = await c.waitFor("!!document.querySelector('.zl-pop.zl-plus-menu') && document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 7", 3000);
    const plus = await c.ev(`(() => {
      const pop = document.querySelector('.zl-pop.zl-plus-menu'); const r = pop ? pop.getBoundingClientRect() : null;
      return { labels: pop ? [...pop.querySelectorAll('.zl-plus-row .zl-plus-label')].map(n => n.textContent) : [], r: r ? { l: r.left, r: r.right, t: r.top, b: r.bottom } : null, sw: document.documentElement.scrollWidth, vw: innerWidth };
    })()`);
    check('composer plus opens the quiet seven-row study menu inside the viewport',
      plusOk && plus.labels.join('|') === 'Add photos & files|Quick check|Flashcards|Diagram|Study notes|More tools|Tools' &&
      plus.r && plus.r.l >= 0 && plus.r.r <= plus.vw && plus.r.t >= 0 && plus.r.b <= 900 && plus.sw <= plus.vw + 1,
      JSON.stringify(plus));
    await c.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await c.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await sleep(200);

    // ── 4. Render a real assistant reply and bottom rails ────────────
    const sid = seeded.sid, mid = seeded.assistant_id;
    await c.ev(`document.getElementById('welcome').hidden = true; window.addAssistant(${JSON.stringify(REPLY)}, null, 'high', null, null, null, { messageId: ${mid}, sessionId: ${JSON.stringify(sid)}, question: 'Why does ice float?', history: false, sources: [] }); window.scrollTo(0, document.documentElement.scrollHeight); true`);
    const railReady = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-bottom') && document.querySelectorAll('#thread .msg.ai .zs-bottom .zs-next-item').length >= 3", 8000);
    await sleep(200);
    await c.ev("window.scrollTo(0, document.documentElement.scrollHeight); true");
    const rail = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const b = row ? row.querySelector('.zs-bottom') : null;
      const zr = el => { const x = el.getBoundingClientRect(); return { l: x.left, r: x.right, t: x.top, b: x.bottom }; };
      const actions = b ? [...b.querySelectorAll('.zs-action')].map(x => ({ text: x.textContent.trim(), r: zr(x) })) : [];
      const nxt = b ? [...b.querySelectorAll('.zs-next-item')].map(x => x.textContent.trim()) : [];
      const oldHidden = ['.reply-practice','.reply-followups','.zl-lesson-wrap','.study-blocks','.quiz'].every(s => { const e = row ? row.querySelector(s) : null; return !e || getComputedStyle(e).display === 'none'; });
      const replyText = row ? row.querySelector('.ai-text').getBoundingClientRect() : null;
      return { labels: actions.map(a => a.text), actions, nxt, nextLabel: b ? (b.querySelector('.zs-next .zs-block-label') || {}).textContent : '', stickLabel: b ? (b.querySelector('.zs-stick .zs-block-label') || {}).textContent : '', oldHidden, r: b ? zr(b) : null, reply: replyText ? { t: replyText.top, b: replyText.bottom } : null, sw: document.documentElement.scrollWidth, vw: innerWidth };
    })()`);
    check('answer renders clean with Make it stick rail and What next questions below it',
      railReady && rail.labels.join('|') === 'Quick check|Flashcards|Diagram|Notes|Listen|More' &&
      rail.stickLabel === 'Make it stick' && rail.nextLabel === 'What next?' && rail.nxt.length >= 3 && rail.nxt.every(q => q.length > 8) &&
      new Set(rail.nxt.map(q => q.toLowerCase())).size === rail.nxt.length && rail.oldHidden &&
      rail.reply && rail.r && rail.r.t >= rail.reply.b - 2 && rail.actions.every(a => a.r.l >= rail.r.l - 2 && a.r.r <= rail.vw + 1) && rail.sw <= rail.vw + 1,
      JSON.stringify(rail));
    await c.shot('01-chat-light');

    const stored = await c.ev(`fetch('/api/sessions/${encodeURIComponent(sid)}').then(r => r.json()).then(d => { const m = (d.messages || []).find(x => x.id === ${Number(mid)}); return { ok: !!(d && d.ok), q: m && m.next_questions }; })`);
    check('next questions persist on the assistant message for history',
      stored.ok && Array.isArray(stored.q) && stored.q.length >= 3,
      JSON.stringify(stored));

    // More questions refresh stays populated and distinct
    const beforeQs = rail.nxt;
    await c.ev("[...document.querySelectorAll('#thread .msg.ai .zs-next-more')].pop().click(); true");
    const moreReady = await c.waitFor(`(() => { const qs = [...document.querySelectorAll('#thread .msg.ai .zs-next-item')].map(x => x.textContent.trim()); return qs.length >= 3 && qs.join('|') !== ${JSON.stringify(beforeQs.join('|'))}; })()`, 8000);
    const moreQs = await c.ev("[...document.querySelectorAll('#thread .msg.ai .zs-next-item')].map(x => x.textContent.trim())");
    check('More questions returns a fresh set of three valid questions',
      moreReady && moreQs.length >= 3 && new Set(moreQs.map(q => q.toLowerCase())).size === moreQs.length,
      JSON.stringify({ beforeQs, moreQs }));

    // Suggestion selection puts the question in the composer path
    await c.ev("window.__zsAsk = null; window.__zsOrigSubmit = window.submitFromInput; window.submitFromInput = function () { window.__zsAsk = document.getElementById('input').value; }; true");
    await c.ev("document.querySelector('#thread .msg.ai .zs-next-item').click(); true");
    await sleep(150);
    const asked = await c.ev("({ asked: window.__zsAsk, input: document.getElementById('input').value })");
    await c.ev("window.submitFromInput = window.__zsOrigSubmit; document.getElementById('input').value = ''; document.getElementById('input').dispatchEvent(new Event('input', { bubbles: true })); true");
    check('tapping a What next? question asks that question',
      asked.asked && asked.asked === moreQs[0] && asked.input === moreQs[0], JSON.stringify(asked));

    // ── 5. Quick check focused overlay ───────────────────────────────
    await c.ev("document.querySelector('#thread .msg.ai [data-zs-action=\"quick\"]').click(); true");
    const qcOpen = await c.waitFor("!!document.getElementById('zsToolOverlay') && !document.getElementById('zsToolOverlay').hidden && document.querySelectorAll('#zsToolOverlay .zs-option').length === 4", 10000);
    const qc = await c.ev(`(() => { const ov = document.getElementById('zsToolOverlay'); const p = ov.querySelector('.zs-panel'); const r = p.getBoundingClientRect(); const isVis = b => { const br = b.getBoundingClientRect(); const cs = getComputedStyle(b); return br.width > 2 && br.height > 2 && cs.display !== 'none' && cs.visibility !== 'hidden'; }; return { q: (ov.querySelector('.zs-question') || {}).textContent || '', opts: [...ov.querySelectorAll('.zs-option')].map(x => x.textContent.trim()), r: { l: r.left, r: r.right, t: r.top, b: r.bottom }, vw: innerWidth, vh: innerHeight, overflow: document.documentElement.scrollWidth > innerWidth + 1, closes: [...ov.querySelectorAll('button')].filter(b => isVis(b) && /^Close$/.test(b.textContent.trim())).length, actions: [...ov.querySelectorAll('.zs-panel-actions button')].map(b => b.textContent.trim()) }; })()`);
    check('Quick check opens a focused overlay with one valid four-option MCQ',
      qcOpen && qc.q.length > 8 && qc.opts.length === 4 && new Set(qc.opts.map(o => o.replace(/^[A-D]\s*/, ''))).size === 4 &&
      qc.r.l >= 0 && qc.r.r <= qc.vw && qc.r.t >= 0 && qc.r.b <= qc.vh && !qc.overflow, JSON.stringify(qc));
    check('Quick check has one Close control and one primary action',
      qc.closes === 1 && qc.actions.join('|') === 'Another check', JSON.stringify({ closes: qc.closes, actions: qc.actions }));
    await c.shot('02-quick-check-light');
    await c.ev("document.querySelectorAll('#zsToolOverlay .zs-option')[0].click(); true");
    const qcFb = await c.waitFor("!!document.querySelector('#zsToolOverlay .zs-feedback') && !document.querySelector('#zsToolOverlay .zs-feedback').hidden", 8000);
    const qcAfter = await c.ev("({ fb: (document.querySelector('#zsToolOverlay .zs-feedback') || {}).textContent || '', cls: (document.querySelector('#zsToolOverlay .zs-feedback') || {}).className || '', disabled: [...document.querySelectorAll('#zsToolOverlay .zs-option')].every(x => x.disabled) })");
    check('answering Quick check shows graded feedback and an explanation',
      qcFb && /Correct\.|Not quite\./.test(qcAfter.fb) && qcAfter.fb.length > 20 && qcAfter.disabled &&
      /is-correct|is-wrong/.test(qcAfter.cls), JSON.stringify(qcAfter));
    await c.ev("document.querySelector('#zsToolOverlay .zs-close').click(); true");
    await sleep(150);

    // ── 6. Flashcards focused overlay ────────────────────────────────
    await c.ev("document.querySelector('#thread .msg.ai [data-zs-action=\"flashcards\"]').click(); true");
    const fcOpen = await c.waitFor("!!document.getElementById('zsToolOverlay') && !document.getElementById('zsToolOverlay').hidden && !!document.querySelector('#zsToolOverlay .zs-flashcard')", 10000);
    const fc0 = await c.ev("(() => { const ov = document.getElementById('zsToolOverlay'); const card = ov.querySelector('.zs-flashcard'); const r = card.getBoundingClientRect(); const isVis = b => { const br = b.getBoundingClientRect(); const cs = getComputedStyle(b); return br.width > 2 && br.height > 2 && cs.display !== 'none' && cs.visibility !== 'hidden'; }; return { text: card.textContent.trim(), r: { l: r.left, r: r.right, t: r.top, b: r.bottom }, vw: innerWidth, vh: innerHeight, sub: (ov.querySelector('.zs-panel-sub') || {}).textContent || '', closes: [...ov.querySelectorAll('button')].filter(b => isVis(b) && /^Close$/.test(b.textContent.trim())).length }; })()");
    check('Flashcards opens a focused deck with the first card visible',
      fcOpen && fc0.text.length > 8 && fc0.r.l >= 0 && fc0.r.r <= fc0.vw && fc0.r.b <= fc0.vh, JSON.stringify(fc0));
    check('Flashcards has one Close control and a useful non-duplicate subtitle',
      fc0.closes === 1 && fc0.sub.length > 8 && fc0.sub.trim().toLowerCase() !== 'why does ice float' && fc0.sub.trim().toLowerCase() !== 'why does ice float?', JSON.stringify({ closes: fc0.closes, sub: fc0.sub }));
    await c.ev("document.querySelector('#zsToolOverlay .zs-flashcard').click(); true");
    const fcFlip = await c.waitFor("!!document.querySelector('#zsToolOverlay .zs-grade-row')", 3000);
    const fc1 = await c.ev("({ text: document.querySelector('#zsToolOverlay .zs-flashcard').textContent.trim(), grades: [...document.querySelectorAll('#zsToolOverlay .zs-grade-row button')].map(b => b.textContent.trim()) })");
    check('Flashcard flips to the answer with Again and Got it only',
      fcFlip && fc1.text.length > 8 && fc1.grades.join('|') === 'Again|Got it', JSON.stringify(fc1));
    await c.shot('03-flashcards-light');
    // Grade through all cards.
    for (let i = 0; i < 12; i++) {
      const done = await c.ev("!!document.querySelector('#zsToolOverlay .zs-question') && /Deck complete/.test((document.querySelector('#zsToolOverlay .zs-question') || {}).textContent || '')");
      if (done) break;
      const hasGrade = await c.ev("!!document.querySelector('#zsToolOverlay .zs-grade-row .zs-btn-primary')");
      if (!hasGrade) {
        await c.ev("(() => { const c = document.querySelector('#zsToolOverlay .zs-flashcard'); if (c) c.click(); return true; })()");
        await c.waitFor("!!document.querySelector('#zsToolOverlay .zs-grade-row .zs-btn-primary')", 3000);
      }
      await c.ev("document.querySelector('#zsToolOverlay .zs-grade-row .zs-btn-primary').click(); true");
      await sleep(450);
    }
    const fcDone = await c.waitFor("/Deck complete/.test((document.querySelector('#zsToolOverlay .zs-question') || {}).textContent || '')", 8000);
    check('flashcard deck completes after grading cards', fcDone);
    await c.ev("document.querySelector('#zsToolOverlay .zs-close').click(); true");
    await sleep(150);

    // ── 7. Mic live dictation streams into the composer, client-side ──
    await c.ev(`(() => {
      window.__zsTtsCalls = (window.__zsOrigTtsAsync ? window.__zsTtsCalls : 0);
      window.__zsOrigTtsAsync = window.ZivoEta.ttsAsync;
      window.ZivoEta.ttsAsync = function (payload) { window.__zsTtsCalls = (window.__zsTtsCalls || 0) + 1; return Promise.resolve({ ok: false, status: 503, data: {} }); };
      if (!window.__zsOrigClientTTS) window.__zsOrigClientTTS = window.ZivoClientTTS;
      if (window.__zsOrigClientTTS) {
        window.ZivoClientTTS = Object.assign({}, window.__zsOrigClientTTS, {
          available: function () { return true; },
          stream: function () {
            window.__zsTtsCalls = (window.__zsTtsCalls || 0) + 1;
            const fakeClock = { currentTime: 0, duration: NaN, paused: false, ended: true };
            return {
              ok: true, error: null, parts: 1, id: 999999,
              done: new Promise(function (resolve) { setTimeout(function () { resolve(true); }, 30); }),
              stop: function () {}, pause: function () {}, resume: function () {}, setRate: function () {},
              currentTime: function () { return 0; }, duration: function () { return NaN; },
              paused: function () { return false; }, ended: function () { return true; },
              partInfo: function () { return { start: 0, end: 0, duration: 0, done: true }; },
              partClock: function () { return fakeClock; },
              clock: function () { return fakeClock; }
            };
          }
        });
      }
      navigator.mediaDevices = navigator.mediaDevices || {};
      navigator.mediaDevices.getUserMedia = function () { return Promise.resolve({ getTracks: function () { return [{ stop: function () {} }]; } }); };
      window.__zsListenApi = 0;
      if (!window.__zsOrigFetch) {
        window.__zsOrigFetch = window.fetch;
        window.fetch = function (u) { if (String(u).indexOf('/api/listening') === 0) window.__zsListenApi++; return window.__zsOrigFetch.apply(this, arguments); };
      }
      window.ZivoTinyASR = window.ZivoTinyASR || {};
      window.__zsLiveStartCount = 0;
      window.ZivoTinyASR.startLive = function (lang, opts) {
        window.__zsLiveStartCount++;
        window.__zsLiveLang = lang;
        var finished = false;
        var timer = setTimeout(function () {
          if (finished) return;
          if (opts.onUpdate) opts.onUpdate({ committed: 'Explain', tentative: 'photo' });
        }, 180);
        var timer2 = setTimeout(function () {
          if (finished) return;
          if (opts.onUpdate) opts.onUpdate({ committed: 'Explain photosynthesis simply', tentative: '' });
        }, 800);
        return Promise.resolve({
          closed: false, _ended: false,
          push: function () {},
          cancel: function () { finished = true; clearTimeout(timer); clearTimeout(timer2); },
          finish: function () { finished = true; clearTimeout(timer); clearTimeout(timer2); return Promise.resolve({ ok: true, text: 'Explain photosynthesis simply', audio_sec: 2.1 }); }
        });
      };
      return true;
    })()`);
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const livePartial = await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3000);
    const micLive = await c.ev("(() => { const b=document.getElementById('zsMicBtn'); const bar=document.getElementById('zsMicLive'); const i=document.getElementById('input'); return { val:i.value, pressed:b.getAttribute('aria-pressed'), ph:i.placeholder, readonly:i.readOnly, livebar: !bar.hidden, barText: bar.textContent, body: document.body.classList.contains('zs-mic-live'), orb: document.getElementById('heroOrbBtn').classList.contains('is-listening'), state: ZivoStudyChat.state(), lang: window.__zsLiveLang, starts: window.__zsLiveStartCount }; })()");
    check('mic starts client-side live transcription and streams partial text into the composer in real time',
      livePartial && micLive.pressed === 'true' && /Explain photo/.test(micLive.val) && /Listening on this device/.test(micLive.barText) && micLive.livebar && micLive.readonly && micLive.body && micLive.orb && micLive.state.micLive && micLive.starts === 1,
      JSON.stringify(micLive));
    await c.shot('04-mic-live-light');
    await c.waitFor("document.getElementById('input').value === 'Explain photosynthesis simply'", 3000);
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const micDone = await c.waitFor("document.getElementById('input').value === 'Explain photosynthesis simply' && document.getElementById('zsMicBtn').getAttribute('aria-pressed') === 'false' && document.getElementById('zsMicLive').hidden", 5000);
    const micState = await c.ev("({ value: document.getElementById('input').value, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('input').placeholder, readonly: document.getElementById('input').readOnly, livebar: !document.getElementById('zsMicLive').hidden, body: document.body.classList.contains('zs-mic-live'), orb: document.getElementById('heroOrbBtn').classList.contains('is-listening'), tts: window.__zsTtsCalls || 0, api: window.__zsListenApi || 0, live: !!ZivoStudyChat.state().micLive })");
    check('stopping live mic keeps the final transcript in the composer without auto speech or server calls',
      micDone && micState.value === 'Explain photosynthesis simply' && micState.pressed === 'false' && micState.ph === 'Ask anything…' && !micState.readonly && !micState.livebar && !micState.body && !micState.orb && micState.tts === 0 && micState.api === 0 && !micState.live,
      JSON.stringify(micState));
    await c.ev("document.getElementById('input').value = ''; document.getElementById('input').dispatchEvent(new Event('input', { bubbles: true })); true");

    // Orb click starts the same live dictation without opening the old voice mode
    await c.ev("document.getElementById('heroOrbBtn').click(); true");
    const orbLive = await c.waitFor("!!ZivoStudyChat.state().micLive && document.getElementById('zsMicBtn').getAttribute('aria-pressed') === 'true'", 3000);
    const orbMid = await c.ev("({ live: !!ZivoStudyChat.state().micLive, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), orb: document.getElementById('heroOrbBtn').classList.contains('is-listening'), voiceOpen: document.body.classList.contains('voice-open'), bar: !document.getElementById('zsMicLive').hidden })");
    await c.waitFor("document.getElementById('input').value.indexOf('Explain photo') === 0", 3000);
    await c.shot('04b-mic-live-orb');
    await c.ev("document.getElementById('heroOrbBtn').click(); true");
    const orbDone = await c.waitFor("document.getElementById('input').value === 'Explain photosynthesis simply' && document.getElementById('zsMicBtn').getAttribute('aria-pressed') === 'false'", 4000);
    check('tapping the hero orb starts the same client-side live dictation',
      orbLive && orbMid.live && orbMid.pressed === 'true' && orbMid.orb && !orbMid.voiceOpen && orbMid.bar && orbDone,
      JSON.stringify({ orbLive, orbMid, orbDone }));
    await c.ev("document.getElementById('input').value = ''; document.getElementById('input').dispatchEvent(new Event('input', { bubbles: true })); true");

    // Fallback when startLive is unavailable: local blob transcription still works
    await c.ev(`(() => {
      delete window.ZivoTinyASR.startLive;
      window.__zsBlobCalls = 0;
      window.ZivoTinyASR.transcribeBlob = function () { window.__zsBlobCalls++; return Promise.resolve({ text: 'Fallback blob text', duration_sec: 1.2 }); };
      window.MediaRecorder = function () { this.state = 'inactive'; this.mimeType = 'audio/webm'; this.ondataavailable = null; this.onstop = null; };
      window.MediaRecorder.isTypeSupported = function () { return true; };
      window.MediaRecorder.prototype.start = function () { this.state = 'recording'; };
      window.MediaRecorder.prototype.stop = function () { this.state = 'inactive'; if (this.ondataavailable) this.ondataavailable({ data: new Blob(['fake-audio'], { type: 'audio/webm' }) }); if (this.onstop) this.onstop(); };
      return true;
    })()`);
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    await sleep(150);
    const fbOn = await c.ev("({ pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('input').placeholder, bar: !document.getElementById('zsMicLive').hidden })");
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const fbDone = await c.waitFor("document.getElementById('input').value === 'Fallback blob text'", 4000);
    const fbAfter = await c.ev("({ val: document.getElementById('input').value, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('input').placeholder, blob: window.__zsBlobCalls, api: window.__zsListenApi || 0 })");
    check('mic falls back to local blob transcription when live streaming is unavailable',
      fbOn.pressed === 'true' && /Listening/.test(fbOn.ph) && fbDone && fbAfter.val === 'Fallback blob text' && fbAfter.pressed === 'false' && fbAfter.ph === 'Ask anything…' && fbAfter.blob === 1 && fbAfter.api === 0,
      JSON.stringify({ fbOn, fbAfter, fbDone }));
    await c.ev("document.getElementById('input').value = ''; document.getElementById('input').dispatchEvent(new Event('input', { bubbles: true })); true");

    // ── 8. Top Speak replies toggle is opt-in ────────────────────────
    await c.ev("window.__zsTtsCalls = 0; document.getElementById('zsSpeakBtn').click(); true");
    await sleep(150);
    const spOn = await c.ev("({ pressed: document.getElementById('zsSpeakBtn').getAttribute('aria-pressed'), stored: localStorage.getItem('zivo-speak-replies') })");
    await c.ev("window.addAssistant('A separate new answer that should be spoken because the top Speak replies option is switched on. This paragraph is intentionally long enough to be treated as a substantive study explanation.', null, 'high', null, null, null, { messageId: 0, sessionId: '', question: 'Test voice reply', history: false, sources: [] }); true");
    await sleep(500);
    const spokeOn = await c.ev("window.__zsTtsCalls || 0");
    await c.ev("document.getElementById('zsSpeakBtn').click(); true");
    await sleep(150);
    const spOff = await c.ev("({ pressed: document.getElementById('zsSpeakBtn').getAttribute('aria-pressed'), stored: localStorage.getItem('zivo-speak-replies') })");
    await c.ev("window.addAssistant('Another separate answer after turning speech back off. It should stay text only and never call speech synthesis at all. This paragraph is also long enough for the study rail to appear as a substantive explanation of a topic.', null, 'high', null, null, null, { messageId: 0, sessionId: '', question: 'Test silent reply', history: false, sources: [] }); true");
    await sleep(500);
    const spokeOff = await c.ev("window.__zsTtsCalls || 0");
    await c.ev("window.ZivoEta.ttsAsync = window.__zsOrigTtsAsync; if (window.__zsOrigClientTTS) window.ZivoClientTTS = window.__zsOrigClientTTS; true");
    check('top Speak replies toggle is off by default, persists, and only speaks new replies when on',
      shell.speakPressed === 'false' && spOn.pressed === 'true' && spOn.stored === '1' && spokeOn === 1 && spOff.pressed === 'false' && spOff.stored === '0' && spokeOff === 1,
      JSON.stringify({ initial: shell.speakPressed, spOn, spokeOn, spOff, spokeOff }));

    // ── 9. Tools area stays separate and complete ───────────────────
    await c.ev("document.getElementById('sideNavToolsBtn').click(); true");
    const toolPageOk = await c.waitFor("document.body.dataset.page === 'tools' && !document.getElementById('pageTools').hidden && document.querySelector('#pageTools .tools-page-title') && document.querySelector('#pageTools .tools-page-title').textContent === 'Tools'", 4000);
    const toolsSnap = await c.ev(`(() => {
      const host = document.getElementById('pageTools');
      return { title: (host.querySelector('.tools-page-title') || {}).textContent || '', cards: host.querySelectorAll('.tools-grid .side-nav-item').length, extras: [...host.querySelectorAll('.zs-tools-extra-btn')].map(b => b.textContent), filters: !!host.querySelector('.tools-filters'), sw: document.documentElement.scrollWidth, vw: innerWidth, body: document.body.dataset.page };
    })()`);
    check('Tools area opens with all 23 tools and quick access actions, without filter pills',
      toolPageOk && toolsSnap.cards === 23 && toolsSnap.extras.join('|') === 'Saved excerpts|Files & uploads|Check the AI|Signed proofs|Dictation speed log' && !toolsSnap.filters && toolsSnap.sw <= toolsSnap.vw + 1,
      JSON.stringify(toolsSnap));
    await c.shot('04-tools-light');
    await c.ev("document.getElementById('toolsBackBtn').click(); true");
    await c.waitFor("document.body.dataset.page === 'tutor'", 3000);
    await sleep(300);

    // ── 10. Review room: focused modal with calm card flow ───────────
    // Seed a fresh turn and fresh due review items through the real study endpoints.
    const seededReview = seedTurn();
    const revSeed = await c.ev(`Promise.all([
      fetch('/api/study/quick_check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: ${JSON.stringify(seededReview.sid)}, message_id: ${Number(seededReview.assistant_id)}, question: 'Why does ice float?', reply: ${JSON.stringify(REPLY)} }) }).then(r => r.json()),
      fetch('/api/study/flashcards', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: ${JSON.stringify(seededReview.sid)}, message_id: ${Number(seededReview.assistant_id)}, question: 'Why does ice float?', reply: ${JSON.stringify(REPLY)}, count: 3 }) }).then(r => r.json())
    ]).then(([q, f]) => ({ ok: !!(q && q.check_id && q.review_item_id), qid: q && q.review_item_id, cards: f && f.cards ? f.cards.length : 0 }))`);
    if (!revSeed.ok || !revSeed.cards) console.log('review seed warning', JSON.stringify(revSeed));
    await c.ev("document.getElementById('reviewOpenBtn').click(); true");
    const revOpen = await c.waitFor("!document.getElementById('reviewOverlay').hidden && !!document.querySelector('#reviewBody .review-card, #reviewBody .review-empty, #reviewBody .review-complete')", 8000);
    await sleep(400);
    const rev = await c.ev(`(() => {
      const ov = document.getElementById('reviewOverlay'), p = document.getElementById('reviewPanel'), body = document.getElementById('reviewBody');
      const isVis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const pr = p.getBoundingClientRect(), or = ov.getBoundingClientRect();
      const map = document.getElementById('reviewTabMap'), art = document.querySelector('#reviewOverlay .ov-head-art'), kicker = document.querySelector('#reviewOverlay .review-kicker'), insights = document.querySelector('#reviewOverlay .zfl-insights');
      const card = body.querySelector('.review-card'); const cardR = card ? card.getBoundingClientRect() : null;
      const title = document.getElementById('reviewTitle'), counts = document.getElementById('reviewCounts'), sub = document.getElementById('reviewSub');
      const progress = body.querySelector('.review-progress-row');
      const opts = [...body.querySelectorAll('.review-option')];
      return {
        open: !ov.hidden, title: title ? title.textContent : '', sub: sub ? sub.textContent : '', counts: counts ? counts.textContent : '',
        panel: { l: pr.left, r: pr.right, t: pr.top, b: pr.bottom, w: pr.width, h: pr.height }, ov: { l: or.left, r: or.right, t: or.top, b: or.bottom, w: or.width, h: or.height },
        vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth,
        mapDisplay: map ? getComputedStyle(map).display : 'none', artDisplay: art ? getComputedStyle(art).display : 'none', kickerDisplay: kicker ? getComputedStyle(kicker).display : 'none', insightsDisplay: insights ? getComputedStyle(insights).display : 'none',
        backdrop: getComputedStyle(ov).backdropFilter || getComputedStyle(ov).webkitBackdropFilter || '', bg: getComputedStyle(ov).backgroundColor,
        card: cardR ? { l: cardR.left, r: cardR.right, t: cardR.top, b: cardR.bottom, w: cardR.width } : null,
        progress: !!progress && isVis(progress), options: opts.length, optsFit: opts.every(b => { const r = b.getBoundingClientRect(); return r.left >= pr.left - 1 && r.right <= pr.right + 1 && r.width > 200; }),
        activeTab: document.getElementById('reviewTabReview') ? document.getElementById('reviewTabReview').getAttribute('aria-selected') : '',
        noBodyOverflow: body.scrollWidth <= body.clientWidth + 2, hasFc: !!body.querySelector('.review-fc-card')
      };
    })()`);
    check('Review opens as a centered, focused modal with the calm card flow',
      revOpen && rev.open && rev.title === 'Review' && /one card at a time/i.test(rev.sub) &&
      rev.panel.l >= 0 && rev.panel.r <= rev.vw && rev.panel.t >= 16 && rev.panel.b <= rev.vh - 16 && rev.panel.w <= 880 && rev.panel.w >= 760 &&
      rev.ov.l <= 0 && rev.ov.r >= rev.vw && rev.ov.w >= rev.vw && rev.ov.h >= rev.vh && /blur/.test(rev.backdrop) && rev.bg !== 'rgb(255, 255, 255)' &&
      rev.mapDisplay === 'none' && rev.artDisplay === 'none' && rev.kickerDisplay === 'none' && rev.insightsDisplay === 'none' &&
      rev.sw <= rev.vw + 1 && rev.noBodyOverflow,
      JSON.stringify(rev));
    check('Review card shows progress, counts and a readable question or flashcard',
      rev.card && rev.card.w >= 560 && rev.card.w <= 700 && rev.card.l >= rev.panel.l + 20 && rev.card.r <= rev.panel.r - 20 &&
      rev.progress && (rev.options === 4 || rev.hasFc) && rev.optsFit && /due/.test(rev.counts) && rev.activeTab === 'true',
      JSON.stringify({ card: rev.card, progress: rev.progress, options: rev.options, optsFit: rev.optsFit, counts: rev.counts, activeTab: rev.activeTab }));
    await c.shot('05-review-light');
    if (rev.options === 4) {
      await c.ev("document.querySelector('#reviewBody .review-option').click(); true");
      const revFb = await c.waitFor("!!document.querySelector('#reviewBody .review-feedback') && /Correct\\.|Not quite\\./.test((document.querySelector('#reviewBody .review-feedback') || {}).textContent || '')", 8000);
      const revFbInfo = await c.ev("({ fb: (document.querySelector('#reviewBody .review-feedback') || {}).textContent || '', cls: (document.querySelector('#reviewBody .review-feedback') || {}).className || '', next: !!document.getElementById('reviewNextBtn') })");
      check('answering a review quick check shows feedback and the next action',
        revFb && /is-correct|is-wrong/.test(revFbInfo.cls) && revFbInfo.fb.length > 12 && revFbInfo.next, JSON.stringify(revFbInfo));
      await c.ev("document.getElementById('reviewNextBtn').click(); true");
    } else {
      await c.ev("document.getElementById('reviewFcShow').click(); true");
      const revGrades = await c.waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 3000);
      const gradeInfo = await c.ev("({ n: document.querySelectorAll('#reviewBody .review-grade-btn').length, labels: [...document.querySelectorAll('#reviewBody .review-grade-btn')].map(b => b.textContent.replace(/\\s+/g, ' ').trim()) })");
      check('revealing a review flashcard shows four calm grades',
        revGrades && gradeInfo.n === 4 && /Again/.test(gradeInfo.labels[0]) && /Easy/.test(gradeInfo.labels[3]), JSON.stringify(gradeInfo));
      await c.ev("document.querySelector('#reviewBody .review-grade-btn').click(); true");
    }
    const revNext = await c.waitFor("!!document.querySelector('#reviewBody .review-progress-label') && /Item 2 of/.test((document.querySelector('#reviewBody .review-progress-label') || {}).textContent || '')", 8000);
    check('review advances to the next item after grading', revNext);
    await c.ev("document.getElementById('reviewClose').click(); true");
    await sleep(200);

    // ── 11. Settings: calm layout with sticky section navigation ─────
    await c.ev("document.getElementById('zsSettingsBtn').click(); true");
    const setOpen = await c.waitFor("document.body.dataset.page === 'settings' && !!document.querySelector('#pageSettings .zs-set-layout') && document.querySelectorAll('#pageSettings .zs-set-nav-btn').length >= 10 && !!document.getElementById('zsSetSpeakToggle')", 6000);
    await sleep(500);
    const settings = await c.ev(`(() => {
      const host = document.getElementById('pageSettings');
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const nav = host.querySelector('.zs-set-nav'), navR = nav.getBoundingClientRect();
      const navBtns = [...host.querySelectorAll('.zs-set-nav-btn')];
      const cards = [...host.querySelectorAll('.pg-card')];
      const cardInfo = cards.map(c => { const t = c.querySelector('.pg-card-title'); const r = c.getBoundingClientRect(); return { title: t ? t.textContent.trim() : '', w: Math.round(r.width), l: Math.round(r.left), id: c.id }; });
      const title = host.querySelector('.page-title'), art = host.querySelector('.page-head-art'), kicker = host.querySelector('.page-kicker'), sub = host.querySelector('.page-sub');
      const voiceCard = cards.find(c => { const t = c.querySelector('.pg-card-title'); return t && /^Voice$/.test(t.textContent.trim()); });
      const langCard = host.querySelector('#languageCard');
      const fields = langCard ? [...langCard.querySelectorAll('.weekly-field')] : [];
      const tops = fields.map(f => Math.round(f.getBoundingClientRect().top));
      const pref = host.querySelector('#zsSetVoicePrefs'), sw = document.getElementById('zsSetSpeakToggle');
      const legacy = [...host.querySelectorAll('.set-voice-line')];
      const layout = getComputedStyle(host.querySelector('.zs-set-layout')).gridTemplateColumns;
      return {
        page: document.body.dataset.page, title: title ? title.textContent : '', sub: sub ? sub.textContent : '', artDisplay: art ? getComputedStyle(art).display : 'none', kickerDisplay: kicker ? getComputedStyle(kicker).display : 'none',
        nav: navBtns.map(b => b.textContent), navW: Math.round(navR.width), navSticky: getComputedStyle(nav).position, navOverflow: getComputedStyle(nav).overflowY,
        cardCount: cards.length, singleColumn: new Set(cardInfo.map(c => c.l)).size === 1, allWideSame: cardInfo.every(c => Math.abs(c.w - cardInfo[0].w) <= 2),
        cardL: cardInfo[0] ? cardInfo[0].l : 0, cardW: cardInfo[0] ? cardInfo[0].w : 0,
        sw: document.documentElement.scrollWidth, vw: innerWidth,
        langFields: fields.length, langPairRow: tops.length === 4 && tops[0] === tops[1] && tops[2] === tops[3],
        controls: ['settingUILanguage','settingTargetLanguage','settingLanguageLevel','settingVoiceLanguage','setVoiceRange','dataCardBody'].every(id => !!document.getElementById(id)),
        pref: !!pref && vis(pref), prefText: pref ? pref.textContent.replace(/\\s+/g, ' ').trim() : '', legacyHidden: legacy.every(r => !vis(r)),
        switch: sw ? { checked: sw.getAttribute('aria-checked'), vis: vis(sw), w: Math.round(sw.getBoundingClientRect().width), h: Math.round(sw.getBoundingClientRect().height) } : null,
        vsub: voiceCard ? ((voiceCard.querySelector('.pg-card-sub') || {}).textContent || '') : '', layout, layoutCols: layout.trim().split(' ').filter(Boolean).length
      };
    })()`);
    check('Settings opens with a polished single-column card layout and sticky section navigation',
      setOpen && settings.page === 'settings' && settings.title === 'Settings' && /Tune appearance/.test(settings.sub) &&
      settings.artDisplay === 'none' && settings.kickerDisplay === 'none' && settings.navSticky === 'sticky' && settings.navOverflow === 'auto' &&
      settings.nav.join('|') === 'Appearance|Language|Reading comfort|How I learn|Voice|Thinking depth|Language model|Account|Quick actions|Automations|About you & memory|Your data & backups|Privacy' &&
      settings.cardCount >= 12 && settings.singleColumn && settings.allWideSame && settings.cardW >= 600 && settings.sw <= settings.vw + 1 && settings.layoutCols === 2,
      JSON.stringify(settings));
    check('Settings language fields and core controls stay intact',
      settings.langFields === 4 && settings.langPairRow && settings.controls, JSON.stringify({ langFields: settings.langFields, langPairRow: settings.langPairRow, controls: settings.controls }));
    check('Settings Voice card shows the new Speak replies switch and live-dictation notes',
      settings.pref && settings.switch && settings.switch.vis && settings.switch.checked === 'false' && settings.switch.w >= 34 && settings.switch.h >= 20 && settings.legacyHidden &&
      /Speak replies/.test(settings.prefText) && /Live dictation/.test(settings.prefText) && /On-device/.test(settings.prefText) &&
      /orb or mic/i.test(settings.vsub) && /composer on this device/i.test(settings.vsub),
      JSON.stringify({ pref: settings.pref, prefText: settings.prefText, sw: settings.switch, legacyHidden: settings.legacyHidden, vsub: settings.vsub }));
    await c.shot('06-settings-light');
    // Section nav scrolls to Voice
    await c.ev("[...document.querySelectorAll('#pageSettings .zs-set-nav-btn')].find(b => b.textContent === 'Voice').click(); true");
    await sleep(700);
    const navVoice = await c.ev("(() => { const v = [...document.querySelectorAll('#pageSettings .pg-card-title')].find(t => t.textContent === 'Voice'); const card = v ? v.closest('.pg-card') : null; const r = card ? card.getBoundingClientRect() : null; const active = document.querySelector('#pageSettings .zs-set-nav-btn.is-active'); return { top: r ? Math.round(r.top) : -1, active: active ? active.textContent : '', sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    check('Settings section navigation jumps to the Voice card', navVoice.active === 'Voice' && navVoice.top >= 44 && navVoice.top <= 200 && navVoice.sw <= navVoice.vw + 1, JSON.stringify(navVoice));
    await c.shot('07-settings-voice-light');
    // Speak replies stays in sync between Settings switch and topbar toggle
    await c.ev("document.getElementById('zsSetSpeakToggle').click(); true");
    await sleep(200);
    const setSpeakOn = await c.ev("({ top: document.getElementById('zsSpeakBtn').getAttribute('aria-pressed'), stored: localStorage.getItem('zivo-speak-replies'), sw: document.getElementById('zsSetSpeakToggle').getAttribute('aria-checked'), cls: document.getElementById('zsSetSpeakToggle').closest('.zs-set-pref').className })");
    await c.ev("document.getElementById('zsSpeakBtn').click(); true");
    await sleep(200);
    const setSpeakOff = await c.ev("({ top: document.getElementById('zsSpeakBtn').getAttribute('aria-pressed'), stored: localStorage.getItem('zivo-speak-replies'), sw: document.getElementById('zsSetSpeakToggle').getAttribute('aria-checked'), cls: document.getElementById('zsSetSpeakToggle').closest('.zs-set-pref').className })");
    check('Settings Speak replies switch and topbar toggle stay in sync',
      setSpeakOn.top === 'true' && setSpeakOn.stored === '1' && setSpeakOn.sw === 'true' && /is-on/.test(setSpeakOn.cls) &&
      setSpeakOff.top === 'false' && setSpeakOff.stored === '0' && setSpeakOff.sw === 'false' && !/is-on/.test(setSpeakOff.cls),
      JSON.stringify({ setSpeakOn, setSpeakOff }));
    await c.ev("window.ZivoEta.ttsAsync = window.__zsOrigTtsAsync; if (window.__zsOrigClientTTS) window.ZivoClientTTS = window.__zsOrigClientTTS; true");
    await c.ev("window.navigatePage('tutor', { noFocus: true, keepScroll: true }); true");
    const backTutor = await c.waitFor("document.body.dataset.page === 'tutor' && document.getElementById('welcome').hidden", 4000);
    await c.ev("window.scrollTo(0, document.documentElement.scrollHeight); true");
    await sleep(350);

    // ── 11. Light/Dark and mobile layout ─────────────────────────────
    await c.viewport(390, 844, true, 2);
    await c.ev("document.documentElement.dataset.theme = 'dark'; true");
    await sleep(300);
    await c.shot('09-mobile-dark');
    const mob = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const bar = document.querySelector('.topbar').getBoundingClientRect();
      const comp = document.querySelector('.composer').getBoundingClientRect();
      const inputRect = document.getElementById('input').getBoundingClientRect();
      const titleEl = document.getElementById('topbarTitle');
      const titleRect = titleEl ? titleEl.getBoundingClientRect() : null;
      const parts = ['#zsMicBtn','#sendBtn','.zivo-upload-btn','#input'].map(s => { const e = document.querySelector(s); const r = e ? e.getBoundingClientRect() : null; return { s, vis: vis(e), l: r ? r.left : -1, r: r ? r.right : -1 }; });
      const row = document.querySelector('#thread .msg.ai');
      const rb = row ? row.querySelector('.zs-bottom').getBoundingClientRect() : null;
      return { sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight, topbar: { l: bar.left, r: bar.right, t: bar.top, b: bar.bottom }, speak: vis(document.getElementById('zsSpeakBtn')), comp: { l: comp.left, r: comp.right, t: comp.top, b: comp.bottom, h: comp.bottom - comp.top }, inputW: inputRect.width, title: { vis: vis(titleEl), text: titleEl ? titleEl.textContent : '', l: titleRect ? titleRect.left : -1, r: titleRect ? titleRect.right : -1 }, parts, rail: rb ? { l: rb.left, r: rb.right, b: rb.bottom } : null, micVis: vis(document.getElementById('zsMicBtn')) };
    })()`);
    check('390px dark: no horizontal overflow, topbar and composer fit, mic and rails stay usable',
      mob.sw <= mob.vw + 1 && mob.topbar.r <= mob.vw + 1 && mob.speak && mob.comp.l >= 0 && mob.comp.r <= mob.vw + 1 && mob.micVis &&
      mob.parts.every(p => p.vis && p.l >= 0 && p.r <= mob.vw + 1) && mob.rail && mob.rail.l >= 0 && mob.rail.r <= mob.vw + 1,
      JSON.stringify(mob));
    check('390px dark: composer is a single slim row with a usable input width',
      mob.comp.h >= 44 && mob.comp.h <= 80 && mob.inputW >= 160 && mob.parts[2].r <= mob.parts[3].l + 1 && mob.parts[3].r <= mob.parts[0].l + 1 && mob.parts[0].r <= mob.parts[1].l + 1,
      JSON.stringify({ comp: mob.comp, inputW: mob.inputW, parts: mob.parts }));
    check('390px dark: topbar title stays visible beside the menu control',
      mob.title.vis && /Tutor|Tools|Zivo/i.test(mob.title.text) && mob.title.l >= 40 && mob.title.r <= mob.vw, JSON.stringify(mob.title));

    // Drawer on mobile has the same minimal sidebar rows
    await c.ev("document.getElementById('historyToggle').click(); true");
    await c.sleep(400);
    const dsb = await c.ev(`(() => { const sb = document.getElementById('historySidebar'); const r = sb.getBoundingClientRect(); const ids = ['sidebarNewChat','reviewOpenBtn','sideNavToolsBtn','zsSettingsBtn']; const rows = ids.map(id => { const e = document.getElementById(id); const rr = e.getBoundingClientRect(); return { id, l: rr.left, r: rr.right, t: rr.top, b: rr.bottom, h: rr.height }; }); return { open: document.body.classList.contains('sidebar-drawer-open'), r: { l: r.left, r: r.right, t: r.top, b: r.bottom }, vw: innerWidth, vh: innerHeight, rows }; })()`);
    check('390px drawer opens with the same four simple rows inside the screen',
      dsb.open && dsb.r.l >= -1 && dsb.r.r <= dsb.vw + 1 && dsb.r.t >= -1 && dsb.r.b <= dsb.vh + 1 && dsb.rows.every(x => x.h >= 30 && x.l >= dsb.r.l - 1 && x.r <= dsb.r.r + 1),
      JSON.stringify(dsb));
    await c.ev("if (document.body.classList.contains('sidebar-drawer-open')) document.getElementById('historyToggle').click(); true");

    // 390px dark: Review, Settings and the welcome orb/hero all stay usable
    await c.ev("document.getElementById('reviewOpenBtn').click(); true");
    const mRevOpen = await c.waitFor("!document.getElementById('reviewOverlay').hidden && !!document.querySelector('#reviewBody .review-card')", 7000);
    await sleep(400);
    await c.shot('10-review-mobile-dark');
    const mRev = await c.ev(`(() => {
      const p = document.getElementById('reviewPanel').getBoundingClientRect();
      const body = document.getElementById('reviewBody');
      const card = body.querySelector('.review-card'); const cr = card ? card.getBoundingClientRect() : null;
      const opts = [...body.querySelectorAll('.review-option')]; const first = opts[0] ? opts[0].getBoundingClientRect() : null;
      const head = document.querySelector('#reviewOverlay .review-head').getBoundingClientRect();
      const title = document.getElementById('reviewTitle').getBoundingClientRect();
      return { p: { l: p.left, r: p.right, t: p.top, b: p.bottom, w: p.width, h: p.height }, cr: cr ? { l: cr.left, r: cr.right, t: cr.top, b: cr.bottom, w: cr.width } : null, opts: opts.length, first: first ? { l: first.left, r: first.right, w: first.width, h: first.height } : null, titleFit: title.left >= p.left && title.right <= p.right, headFit: head.left >= p.left - 1 && head.right <= p.right + 1, sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight, bodySW: body.scrollWidth, bodyCW: body.clientWidth };
    })()`);
    check('390px dark: Review modal fits the screen with a readable card and options',
      mRevOpen && mRev.p.l >= 0 && mRev.p.r <= mRev.vw + 1 && mRev.p.t >= 0 && mRev.p.b <= mRev.vh + 1 && mRev.p.w >= 340 &&
      mRev.cr && mRev.cr.l >= mRev.p.l && mRev.cr.r <= mRev.p.r + 1 && mRev.cr.w >= 300 &&
      (mRev.opts === 4 ? (mRev.first && mRev.first.w >= 260 && mRev.first.h >= 40) : true) &&
      mRev.titleFit && mRev.headFit && mRev.sw <= mRev.vw + 1 && mRev.bodySW <= mRev.bodyCW + 1,
      JSON.stringify(mRev));
    await c.ev("document.getElementById('reviewClose').click(); true");
    await sleep(250);

    await c.ev("window.navigatePage('settings', { noFocus: true }); true");
    const mSetOpen = await c.waitFor("document.body.dataset.page === 'settings' && !!document.querySelector('#pageSettings .zs-set-layout') && !!document.getElementById('zsSetSpeakToggle')", 6000);
    await sleep(500);
    await c.shot('11-settings-mobile-dark');
    const mSet = await c.ev(`(() => {
      const host = document.getElementById('pageSettings');
      const nav = host.querySelector('.zs-set-nav'); const navR = nav.getBoundingClientRect();
      const cards = [...host.querySelectorAll('.pg-card')];
      const first = cards[0] ? cards[0].getBoundingClientRect() : null;
      const pref = document.getElementById('zsSetVoicePrefs'); const prefR = pref ? pref.getBoundingClientRect() : null;
      return { page: document.body.dataset.page, sw: document.documentElement.scrollWidth, vw: innerWidth, cards: cards.length, first: first ? { l: first.left, r: first.right, w: first.width } : null, nav: { l: navR.left, r: navR.right, w: Math.round(navR.width), h: Math.round(navR.height), scrollW: nav.scrollWidth, clientW: nav.clientWidth }, pref: pref ? { l: prefR.left, r: prefR.right, w: prefR.width } : null, navBtns: host.querySelectorAll('.zs-set-nav-btn').length };
    })()`);
    check('390px dark: Settings uses one clean column with a horizontally scrollable section nav',
      mSetOpen && mSet.page === 'settings' && mSet.sw <= mSet.vw + 1 && mSet.cards >= 12 && mSet.first && mSet.first.l >= 0 && mSet.first.r <= mSet.vw + 1 && mSet.first.w >= 330 &&
      mSet.nav && mSet.nav.l >= 0 && mSet.nav.r <= mSet.vw + 1 && mSet.nav.h >= 30 && mSet.nav.scrollW > mSet.nav.clientW + 20 && mSet.navBtns >= 10 &&
      mSet.pref && mSet.pref.w >= 300 && mSet.pref.l >= mSet.first.l && mSet.pref.r <= mSet.first.r + 1,
      JSON.stringify(mSet));

    await c.ev("window.navigatePage('tutor', { noFocus: true, keepScroll: true }); true");
    await sleep(400);
    await c.ev("window.newChat(); true");
    const mWOpen = await c.waitFor("document.getElementById('welcome').hidden === false && document.getElementById('heroOrbBtn').getBoundingClientRect().width > 20", 5000);
    await sleep(500);
    await c.shot('12-welcome-mobile-dark');
    const mW = await c.ev(`(() => {
      const orb = document.getElementById('heroOrbBtn'); const r = orb.getBoundingClientRect();
      const h1 = document.querySelector('#welcome h1').getBoundingClientRect();
      const canvas = document.getElementById('heroOrb');
      const sug = [...document.querySelectorAll('#welcome .suggestion')].map(b => { const x = b.getBoundingClientRect(); const img = b.querySelector('.sug-art img'); return { l: x.left, r: x.right, t: x.top, b: x.bottom, w: x.width, h: x.height, art: !!b.querySelector('.sug-art') && getComputedStyle(b.querySelector('.sug-art')).display !== 'none', loaded: !!(img && img.complete && img.naturalWidth > 0) }; });
      const comp = document.querySelector('.composer').getBoundingClientRect();
      return { vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, orb: { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height, cw: canvas ? canvas.width : 0 }, h1Top: h1.top, h1Text: (document.querySelector('#welcome h1') || {}).textContent || '', sug, comp: { l: comp.left, r: comp.right, b: comp.bottom } };
    })()`);
    check('390px dark: welcome shows the orb above the headline with illustrated suggestion cards fitting the screen',
      mWOpen && mW.sw <= mW.vw + 1 && mW.orb.l >= 0 && mW.orb.r <= mW.vw + 1 && mW.orb.t >= 52 && mW.orb.b <= mW.vh && mW.orb.w >= 100 && mW.orb.w === mW.orb.h && mW.orb.cw >= 200 && mW.orb.b <= mW.h1Top + 1 &&
      /Learn/.test(mW.h1Text) && mW.sug.length === 4 && mW.sug.every(x => x.l >= 0 && x.r <= mW.vw + 1 && x.w >= 150 && x.h >= 130 && x.art && x.loaded) &&
      new Set(mW.sug.map(x => Math.round(x.l))).size === 2 && new Set(mW.sug.map(x => Math.round(x.t))).size === 2 &&
      mW.comp.l >= 0 && mW.comp.r <= mW.vw + 1 && mW.comp.b <= mW.vh + 1,
      JSON.stringify(mW));

    check('no runtime exceptions across simple study QA', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    try { await c.ev("try{localStorage.removeItem('zivo-speak-replies')}catch(e){}; true"); } catch (e) {}
    c.close();
  }
  console.log(`SIMPLE STUDY QA SUMMARY: ${passed}/${passed + failed} passed; screenshots=${OUT}`);
  if (failed) { console.log('Failures:'); failures.forEach(f => console.log(' - ' + f)); process.exit(1); }
})();
