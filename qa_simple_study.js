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
      return { seen, rows, speakPressed: speak.getAttribute('aria-pressed'), speakText: speak.textContent.trim(), speakRect: { l: sr.left, r: sr.right, t: sr.top, b: sr.bottom }, vw: innerWidth, sw: document.documentElement.scrollWidth };
    })()`);
    check('sidebar shows only New chat, Review, Tools, Settings rows',
      shell.seen.sidebarNewChat && shell.seen.reviewOpenBtn && shell.seen.sideNavToolsBtn && shell.seen.zsSettingsBtn &&
      !shell.seen.dictationBtn && !shell.seen.writingBtn && !shell.seen.jobsBtn && !shell.seen.themeBtn && !shell.seen.newChat && !shell.seen.voiceToggleBtn &&
      !shell.seen.mobilePageStrip && !shell.seen.zavDailyLoop && !shell.seen.profilePrompt && !shell.seen.cmdkQuickBtn && !shell.seen.heroOrbBtn,
      JSON.stringify(shell.seen));
    check('sidebar rows are stacked, aligned, unclipped and compact',
      shell.rows.every(x => x.h >= 30 && x.h <= 46 && x.l >= 0 && x.r <= 280) &&
      shell.rows[0].b <= shell.rows[1].t + 2 && shell.rows[1].b <= shell.rows[2].t + 2 && shell.rows[2].b <= shell.rows[3].t + 2 &&
      /New chat/.test(shell.rows[0].text) && /Review/.test(shell.rows[1].text) && /Tools/.test(shell.rows[2].text) && /Settings/.test(shell.rows[3].text),
      JSON.stringify(shell.rows));
    const sideIco = await c.ev(`(() => {
      const visSvgs = id => { const btn = document.getElementById(id); if (!btn) return 0; return [...btn.querySelectorAll('svg')].filter(s => { const r = s.getBoundingClientRect(); const cs = getComputedStyle(s); return r.width > 2 && r.height > 2 && cs.display !== 'none' && cs.visibility !== 'hidden'; }).length; };
      const rv = document.getElementById('reviewOpenBtn').querySelector('.zs-side-ico').getBoundingClientRect();
      const rl = document.getElementById('reviewOpenBtn').querySelector('.review-open-label').getBoundingClientRect();
      const tl = document.getElementById('sideNavToolsBtn').querySelector('.zs-side-ico').getBoundingClientRect();
      const tlab = document.getElementById('sideNavToolsBtn').querySelector('.side-nav-launcher-label').getBoundingClientRect();
      const cy = r => (r.top + r.bottom) / 2;
      return { review: visSvgs('reviewOpenBtn'), tools: visSvgs('sideNavToolsBtn'), settings: visSvgs('zsSettingsBtn'), dx: Math.abs(rv.left - tl.left), dyReview: Math.abs(cy(rv) - cy(rl)), dyTools: Math.abs(cy(tl) - cy(tlab)) };
    })()`);
    check('sidebar rows show exactly one aligned icon each',
      sideIco.review === 1 && sideIco.tools === 1 && sideIco.settings === 1 && sideIco.dx <= 1 && sideIco.dyReview <= 2 && sideIco.dyTools <= 2, JSON.stringify(sideIco));
    check('topbar shows opt-in Speak replies off by default and no side-quest buttons',
      shell.seen.zsSpeakBtn && shell.speakPressed === 'false' && /Speak replies/.test(shell.speakText) &&
      shell.speakRect.l >= 0 && shell.speakRect.r <= shell.vw && shell.sw <= shell.vw + 1,
      JSON.stringify({ speak: shell.speakRect, vw: shell.vw, sw: shell.sw, pressed: shell.speakPressed }));

    // ── 2. Home and composer ─────────────────────────────────────────
    const home = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const sug = [...document.querySelectorAll('#welcome .suggestion')].map(b => ({ text: b.textContent.trim(), art: vis(b.querySelector('.sug-art')), r: b.getBoundingClientRect().toJSON() }));
      const comp = document.querySelector('.composer').getBoundingClientRect();
      const parts = ['plus: .zivo-upload-btn', 'input: #input', 'mic: #zsMicBtn', 'send: #sendBtn'].map(x => { const [n, s] = x.split(': '); const el = document.querySelector(s); const r = el ? el.getBoundingClientRect() : null; return { n, vis: vis(el), r: r ? { l: r.left, r: r.right, t: r.top, b: r.bottom } : null }; });
      return { welcome: vis(document.getElementById('welcome')), h1: (document.querySelector('#welcome h1') || {}).textContent || '', sub: (document.querySelector('#welcome .welcome-sub') || {}).textContent || '', sug, comp: { l: comp.left, r: comp.right, t: comp.top, b: comp.bottom }, parts, starter: !!document.getElementById('starterModal') && vis(document.getElementById('starterModal')), wrongControls: ['reasonBtn','teachBtn','voiceSpeedBtn','waveBtn','voiceMicBtn'].filter(id => vis(document.getElementById(id))) };
    })()`);
    check('welcome is clean: headline, subline, four plain text suggestions, no starter modal',
      home.welcome && /Learn/.test(home.h1) && /make it stick/i.test(home.sub) && home.sug.length === 4 && home.sug.every(x => x.text && !x.art) && !home.starter,
      JSON.stringify(home));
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

    // ── 7. Mic dictation -> composer text, no auto speech ────────────
    await c.ev(`(() => {
      window.__zsTtsCalls = (window.__zsOrigTtsAsync ? window.__zsTtsCalls : 0);
      window.__zsOrigTtsAsync = window.ZivoEta.ttsAsync;
      window.ZivoEta.ttsAsync = function (payload) { window.__zsTtsCalls = (window.__zsTtsCalls || 0) + 1; return Promise.resolve({ ok: false, status: 503, data: {} }); };
      navigator.mediaDevices = navigator.mediaDevices || {};
      navigator.mediaDevices.getUserMedia = function () { return Promise.resolve({ getTracks: function () { return [{ stop: function () {} }]; } }); };
      window.MediaRecorder = function () { this.state = 'inactive'; this.mimeType = 'audio/webm'; this.ondataavailable = null; this.onstop = null; };
      window.MediaRecorder.isTypeSupported = function () { return true; };
      window.MediaRecorder.prototype.start = function () { this.state = 'recording'; };
      window.MediaRecorder.prototype.stop = function () { this.state = 'inactive'; if (this.ondataavailable) this.ondataavailable({ data: new Blob(['fake-audio'], { type: 'audio/webm' }) }); if (this.onstop) this.onstop(); };
      window.ZivoTinyASR = window.ZivoTinyASR || {};
      window.ZivoTinyASR.transcribeBlob = function () { return Promise.resolve({ text: 'Explain photosynthesis simply', duration_sec: 2.1 }); };
      return true;
    })()`);
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    await sleep(200);
    const micOn = await c.ev("({ pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('input').placeholder })");
    await c.ev("document.getElementById('zsMicBtn').click(); true");
    const micDone = await c.waitFor("document.getElementById('input').value === 'Explain photosynthesis simply'", 5000);
    const micState = await c.ev("({ value: document.getElementById('input').value, pressed: document.getElementById('zsMicBtn').getAttribute('aria-pressed'), ph: document.getElementById('input').placeholder, tts: window.__zsTtsCalls || 0 })");
    check('mic icon turns speech into text in the composer without speaking',
      micOn.pressed === 'true' && /Listening/.test(micOn.ph) && micDone && micState.pressed === 'false' && micState.ph === 'Ask anything…' && micState.tts === 0,
      JSON.stringify({ micOn, micState, micDone }));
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
    await c.ev("window.ZivoEta.ttsAsync = window.__zsOrigTtsAsync; true");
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

    // ── 10. Review overlay simplified ────────────────────────────────
    await c.ev("document.getElementById('reviewOpenBtn').click(); true");
    const revOpen = await c.waitFor("!document.getElementById('reviewOverlay').hidden", 4000);
    const rev = await c.ev("(() => { const t = document.getElementById('reviewTitle'); const map = document.getElementById('reviewTabMap'); const art = document.querySelector('#reviewOverlay .ov-head-art'); return { open: !document.getElementById('reviewOverlay').hidden, title: t ? t.textContent : '', mapDisplay: map ? getComputedStyle(map).display : 'none', artDisplay: art ? getComputedStyle(art).display : 'none', sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    check('Review opens as a single calm card flow',
      revOpen && rev.open && rev.title === 'Review' && rev.mapDisplay === 'none' && rev.artDisplay === 'none' && rev.sw <= rev.vw + 1,
      JSON.stringify(rev));
    await c.ev("document.getElementById('reviewClose').click(); true");
    await sleep(150);

    // ── 11. Light/Dark and mobile layout ─────────────────────────────
    await c.viewport(390, 844, true, 2);
    await c.ev("document.documentElement.dataset.theme = 'dark'; true");
    await sleep(300);
    await c.shot('05-mobile-dark');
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

    check('no runtime exceptions across simple study QA', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    try { await c.ev("try{localStorage.removeItem('zivo-speak-replies')}catch(e){}; true"); } catch (e) {}
    c.close();
  }
  console.log(`SIMPLE STUDY QA SUMMARY: ${passed}/${passed + failed} passed; screenshots=${OUT}`);
  if (failed) { console.log('Failures:'); failures.forEach(f => console.log(' - ' + f)); process.exit(1); }
})();
