#!/usr/bin/env node
/* Writing coach QA: the topbar pen button opens a flat popover that shows the
 * learner's own messages and reviews grammar, clarity and phrasing.
 * Covers: topbar placement/fit, initial loading + auto-review, pending originals,
 * full review cards (mistakes, corrected, better version, tips, clean/unreviewed),
 * safe textContent rendering, cache reuse without re-analysis, empty state, GET
 * failure + retry, analyze failure + retry, Review again force refresh and failure
 * retention, truncated/has_more copy, focus trap/Escape/outside/mutual exclusion,
 * quiet-mode and real listening compatibility, Dark/light solid flat palette,
 * 390 px mobile, 280 px fold and 568x320 landscape fit, and a real Postgres/API
 * roundtrip with cached hydration + stale invalidation. Page analysis calls are
 * mocked; the backend live Pi call is proven separately.
 */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_writing_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }
const PY = path.join(process.cwd(), '.venv/bin/python');

function py(code, extraEnv) {
  const res = spawnSync(PY, ['-c', code], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }, extraEnv || {}) });
  if (res.status !== 0) throw new Error('python failed: ' + (res.stderr || '').slice(-400));
  return (res.stdout || '').trim();
}

const NOW = Date.now();
const MSGS = [
  { id: 404, session_id: 's-qa-w1', session_title: 'About me', text: 'I has went to the store and buyed apples with my friend. <img src=x onerror="window.__wcXss=1">', truncated: false, created_at: new Date(NOW - 3600e3).toISOString() },
  { id: 403, session_id: 's-qa-w2', session_title: 'Why ice floats', text: 'Why does ice floats on water?', truncated: false, created_at: new Date(NOW - 7200e3).toISOString() },
  { id: 402, session_id: 's-qa-w2', session_title: 'Why ice floats', text: 'Thanks, that makes sense!', truncated: false, created_at: new Date(NOW - 7300e3).toISOString() },
  { id: 401, session_id: 's-qa-w3', session_title: 'Old chat', text: 'This message has no notes yet.', truncated: false, created_at: new Date(NOW - 8000e3).toISOString() }
];
const REVIEW = {
  overall: 'You explain your ideas clearly. Next, practice past tense verbs in everyday sentences.',
  items: [
    { message_id: 404, original: MSGS[0].text,
      corrected: 'I went to the store and bought apples with my friend. <img src=x onerror="window.__wcXss=1">',
      improved: 'I went to the store with my friend and bought apples. <script>window.__wcXss=2</script>',
      mistakes: [
        { wrong: 'I has went', right: 'I went', why: 'Use the past tense went, not has went. <b>Rule</b>' },
        { wrong: 'buyed', right: 'bought', why: 'Buy is irregular: the past tense is bought. <img src=x onerror="window.__wcXss=3">' }
      ],
      tips: ['Keep past verbs in the simple past tense.', '<b>Read it aloud</b>'], reviewed: true },
    { message_id: 403, original: MSGS[1].text, corrected: 'Why does ice float on water?', improved: 'Why does ice float on water?',
      mistakes: [{ wrong: 'does ice floats', right: 'does ice float', why: 'After does, use the base verb float.' }], tips: [], reviewed: true },
    { message_id: 402, original: MSGS[2].text, corrected: MSGS[2].text, improved: MSGS[2].text, mistakes: [],
      tips: ['Say what you understood to help you remember.'], reviewed: true }
  ]
};
const REVIEW_FRESH = Object.assign({}, REVIEW, { overall: 'Fresh review overall: clear questions, keep practicing past tense.' });
const CACHED_AT = new Date(NOW - 600e3).toISOString();

function mockExpr(cfg) {
  return `(() => {
    window.__wc = ${JSON.stringify(cfg)};
    window.__wcXss = undefined;
    if (!window.__origFetch) window.__origFetch = window.fetch.bind(window);
    window.fetch = function(url, opts) {
      const u = String(url); const c = window.__wc; const o = opts || {};
      const delayed = (ms, res) => new Promise(resolve => setTimeout(() => resolve(res), ms || 0));
      if (u === '/api/writing') {
        c.gets = (c.gets || 0) + 1;
        if (c.getMode === 'fail') return delayed(c.getDelay, new Response(JSON.stringify({ ok: false, error: c.getError || 'History database unavailable: database is down' }), { status: 503, headers: { 'Content-Type': 'application/json' } }));
        const body = { ok: true, messages: c.messages || [], total_messages: c.total == null ? (c.messages || []).length : c.total, has_more: !!c.hasMore, fingerprint: c.fp || 'writing-qa-1', review: c.getReview || null, reviewed_at: c.reviewedAt || null, cached: !!c.cached };
        return delayed(c.getDelay, new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u === '/api/writing/analyze') {
        c.posts = c.posts || [];
        c.posts.push({ body: JSON.parse(o.body || '{}'), method: o.method || 'GET', contentType: (o.headers || {})['Content-Type'] || '' });
        if (c.analyzeMode === 'fail') return delayed(c.analyzeDelay, new Response(JSON.stringify({ ok: false, error: c.analyzeError || 'Writing coach returned an unusable review. Please try again.' }), { status: 502, headers: { 'Content-Type': 'application/json' } }));
        const body = { ok: true, messages: c.messages || [], total_messages: c.total == null ? (c.messages || []).length : c.total, has_more: !!c.hasMore, fingerprint: c.fp || 'writing-qa-1', review: c.analyzeReview || c.review || null, reviewed_at: c.analyzeReviewedAt || new Date().toISOString(), cached: false, saved: true, seconds: 1.2 };
        return delayed(c.analyzeDelay, new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return window.__origFetch.apply(this, arguments);
    };
    return true;
  })()`;
}

(async () => {
  let ws = null; let realSeeded = false;
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 650)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(50); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(600); };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    let loadSeq = 0;
    const load = async (theme, w = 1440, h = 900, mobile = false, dpr = 1) => {
      await viewport(w, h, mobile, dpr);
      if (theme) await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=writing' + (++loadSeq) }); await waitReady();
    };
    const install = async cfg => { await ev(mockExpr(cfg)); };
    const openPanel = async () => { await ev("document.getElementById('writingBtn').click()"); };

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await load('light');
    await ev("try{localStorage.removeItem('zivo-voice-speed'); localStorage.setItem('zivo-voice','on');}catch(e){}");
    await load('light');

    // ── 1. Topbar writing button ──────────────────────────────────────────
    const top = await ev(`(() => {
      const q=s=>document.querySelector(s), rr=e=>{const r=e.getBoundingClientRect();return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height)};};
      const b=q('#writingBtn'), p=q('#writingPanel'), cs=getComputedStyle(b);
      const ids=['voiceToggleBtn','dictationBtn','writingBtn','themeBtn','newChat'].map(id=>{const r=rr(document.getElementById(id));return {id,l:r.l,r:r.r,w:r.w,h:r.h};});
      let ordered=true, overlap=false; for(let i=1;i<ids.length;i++) if(ids[i].l <= ids[i-1].r) ordered=false;
      for(let i=0;i<ids.length;i++) for(let j=i+1;j<ids.length;j++) if(ids[i].r>ids[j].l+0.5 && ids[j].r>ids[i].l+0.5) overlap=true;
      return { exists:!!b, parent:b&&b.parentElement?b.parentElement.className:'', aria:b&&b.getAttribute('aria-label'), popup:b&&b.getAttribute('aria-haspopup'), expanded:b&&b.getAttribute('aria-expanded'), controls:b&&b.getAttribute('aria-controls'), title:b&&b.title, panelHidden:!!(p&&p.hidden), rect:rr(b), ids, ordered, overlap,
        bg:cs.backgroundColor, border:cs.borderTopColor, radius:cs.borderRadius, shadow:cs.boxShadow, img:cs.backgroundImage, color:cs.color, sw:document.documentElement.scrollWidth, vw:innerWidth, icon:!!b.querySelector('svg.writing-icon') };
    })()`);
    check('topbar adds a flat circular Writing coach pen button between Dictation and Appearance with dialog ARIA, on-screen ordering and no overlap',
      top.exists && top.aria === 'Writing coach' && top.popup === 'dialog' && top.expanded === 'false' && top.controls === 'writingPanel' && top.title === 'Writing coach' && top.panelHidden === true && top.icon &&
      top.rect.w === 38 && top.rect.h === 38 && top.ordered && !top.overlap && top.ids.map(x => x.id).join(',') === 'voiceToggleBtn,dictationBtn,writingBtn,themeBtn,newChat' &&
      top.bg === 'rgb(255, 255, 255)' && top.border !== 'rgba(0, 0, 0, 0)' && top.radius === '50%' && top.shadow === 'none' && top.img === 'none' && top.sw <= top.vw,
      JSON.stringify(top));

    // ── 2. Open, pending originals and auto-review ────────────────────────
    await install({ messages: MSGS, review: REVIEW, fp: 'writing-qa-1', getDelay: 40, analyzeDelay: 620 });
    await openPanel();
    const pendingShown = await waitFor("ZivoWriting.state().loaded && ZivoWriting.state().analyzing && document.querySelectorAll('.wc-card').length === 4", 2500);
    const during = await ev(`(() => {
      const p=document.getElementById('writingPanel'), b=document.getElementById('writingBtn'), r=p.getBoundingClientRect(), cs=getComputedStyle(p);
      const body=document.getElementById('writingBody'), btn=document.getElementById('wcAnalyzeBtn');
      return { hidden:p.hidden, expanded:b.getAttribute('aria-expanded'), role:p.getAttribute('role'), label:p.getAttribute('aria-label'), focus:document.activeElement&&document.activeElement.id,
        rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom),Math.round(r.width),Math.round(r.height)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom),
        meta:document.getElementById('wcMeta').textContent, btnLabel:document.getElementById('wcAnalyzeLabel').textContent, btnDisabled:btn.disabled, btnBusy:btn.getAttribute('aria-busy'), toolbarHidden:document.getElementById('wcToolbar').hidden,
        originals:[...body.querySelectorAll('.wc-original .wc-text')].map(x=>x.textContent), badges:[...body.querySelectorAll('.wc-badge')].map(x=>x.textContent), banner:!!body.querySelector('.wc-banner'), foot:document.getElementById('wcFoot').textContent,
        bg:cs.backgroundColor, img:cs.backgroundImage, shadow:cs.boxShadow, border:cs.borderTopColor, loadingCards:body.querySelectorAll('.wc-card').length };
    })()`);
    const done = await waitFor("ZivoWriting.state().loaded && !ZivoWriting.state().analyzing && !!ZivoWriting.state().review", 5000); await sleep(120);
    const loaded = await ev(`(() => {
      const body=document.getElementById('writingBody'), post=window.__wc.posts ? window.__wc.posts[0] : null, st=ZivoWriting.state();
      const cards=[...body.querySelectorAll('.wc-card')].map(c=>({ id:c.dataset.messageId, badge:(c.querySelector('.wc-badge')||{}).textContent, orig:(c.querySelector('.wc-original .wc-text')||{}).textContent,
        mistakes:[...c.querySelectorAll('.wc-mistake')].map(m=>({wrong:(m.querySelector('.wc-wrong')||{}).textContent, right:(m.querySelector('.wc-right')||{}).textContent, why:(m.querySelector('.wc-why')||{}).textContent, arrow:(m.querySelector('.wc-arrow')||{}).textContent})),
        rewrites:[...c.querySelectorAll('.wc-rewrite')].map(r=>({label:(r.querySelector('.wc-block-label')||{}).textContent, text:(r.querySelector('.wc-text')||{}).textContent, cls:r.className})),
        tips:[...c.querySelectorAll('.wc-tips li')].map(x=>x.textContent), note:(c.querySelector('.wc-clean-note')||{}).textContent||'', noterev:(c.querySelector('.wc-notereviewed')||{}).textContent||'' }));
      return { st, meta:document.getElementById('wcMeta').textContent, foot:document.getElementById('wcFoot').textContent, footHidden:document.getElementById('wcFoot').hidden, btnLabel:document.getElementById('wcAnalyzeLabel').textContent, btnDisabled:document.getElementById('wcAnalyzeBtn').disabled,
        overall:(document.querySelector('.wc-overall-text')||{}).textContent, overallLabel:(document.querySelector('.wc-overall-label')||{}).textContent, cards, gets:window.__wc.gets, posts:window.__wc.posts, post, banner:!!body.querySelector('.wc-banner') };
    })()`);
    check('opening the panel shows pending originals immediately, focuses Close and auto-calls /api/writing/analyze with {force:false}',
      during.hidden === false && during.expanded === 'true' && during.role === 'dialog' && during.label === 'Writing coach' && during.focus === 'writingClose' &&
      during.rect[0] >= 8 && during.rect[2] <= during.vw - 8 && during.rect[1] >= during.topbarB && during.rect[3] <= during.vh &&
      during.loadingCards === 4 && /Reviewing 4 messages/.test(during.meta) && during.btnLabel === 'Reviewing…' && during.btnDisabled === true && during.btnBusy === 'true' && during.toolbarHidden === false && during.banner === true &&
      during.originals.every((t, i) => t === MSGS[i].text) && during.badges.every(b => b === 'Reviewing…') && during.bg === 'rgb(255, 255, 255)' && during.img === 'none' && during.shadow === 'none' && during.foot === 'Based on all 4 messages you have sent across all chats.' &&
      pendingShown && done && loaded.gets === 1 && loaded.posts && loaded.posts.length === 1 && loaded.post.body && loaded.post.body.force === false && loaded.post.method === 'POST' && /application\/json/.test(loaded.post.contentType) && loaded.banner === false,
      JSON.stringify({ during: Object.assign({}, during, { originals: during.originals.length }), loaded: { gets: loaded.gets, post: loaded.post } }));

    // ── 3. Review cards + XSS safety ──────────────────────────────────────
    const cards = loaded.cards;
    const c0 = cards[0] || {}, c1 = cards[1] || {}, c2 = cards[2] || {}, c3 = cards[3] || {};
    check('review renders overall feedback, fix/clean/unreviewed badges, wrong -> right rows with why, corrected + better versions and tips',
      loaded.overall === REVIEW.overall && loaded.overallLabel === 'Overall feedback' && cards.length === 4 &&
      c0.id === '404' && c0.badge === '2 fixes' && c0.mistakes.length === 2 && c0.mistakes[0].wrong === 'I has went' && c0.mistakes[0].right === 'I went' && c0.mistakes[0].arrow === '→' && /past tense went/.test(c0.mistakes[0].why) &&
      c0.rewrites.length === 2 && c0.rewrites[0].label === 'Corrected' && /I went to the store and bought apples/.test(c0.rewrites[0].text) && c0.rewrites[1].label === 'Better version' && /with my friend and bought apples/.test(c0.rewrites[1].text) && c0.tips.length === 2 &&
      c1.badge === '1 fix' && c1.mistakes.length === 1 && c1.mistakes[0].wrong === 'does ice floats' && c1.mistakes[0].right === 'does ice float' && c1.rewrites.length === 1 && c1.rewrites[0].label === 'Corrected' && c1.rewrites[0].text === 'Why does ice float on water?' && c1.tips.length === 0 &&
      c2.badge === 'Looks clean' && c2.mistakes.length === 0 && c2.rewrites.length === 0 && /No grammar changes needed/.test(c2.note) && c2.tips.length === 1 &&
      c3.badge === 'Not reviewed' && /No specific notes came back/.test(c3.noterev) && c3.orig === MSGS[3].text &&
      loaded.btnLabel === 'Review again' && loaded.btnDisabled === false && /^4 messages · 3 fixes · reviewed /.test(loaded.meta) && loaded.foot === 'Based on all 4 messages you have sent across all chats.' && loaded.footHidden === false,
      JSON.stringify({ meta: loaded.meta, foot: loaded.foot, cards: cards.map(c => ({ id: c.id, badge: c.badge, m: c.mistakes.length, r: c.rewrites.map(x => x.label), tips: c.tips.length })) }));
    const xss = await ev(`(() => { const p=document.getElementById('writingPanel'); return { flag: window.__wcXss, imgs: p.querySelectorAll('img').length, scripts: p.querySelectorAll('script').length, bold: p.querySelectorAll('b').length, text: p.textContent }; })()`);
    check('Pi text renders with textContent only: HTML-like snippets stay visible and no img/script/b elements are injected',
      xss.flag === undefined && xss.imgs === 0 && xss.scripts === 0 && xss.bold === 0 && xss.text.includes('<img src=x onerror="window.__wcXss=1">') && xss.text.includes('<b>Rule</b>') && xss.text.includes('<script>window.__wcXss=2</script>'),
      JSON.stringify({ flag: xss.flag, imgs: xss.imgs, scripts: xss.scripts, bold: xss.bold }));
    await shot('writing-light');

    // ── 4. Escape/focus return, cached reopen, review again force ─────────
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); await sleep(160);
    const closed = await ev("(() => ({ hidden:document.getElementById('writingPanel').hidden, expanded:document.getElementById('writingBtn').getAttribute('aria-expanded'), focus:document.activeElement&&document.activeElement.id }))()");
    const cachedCfg = { messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT };
    await install(cachedCfg);
    await openPanel(); const cachedReady = await waitFor("ZivoWriting.state().loaded && ZivoWriting.state().review !== null", 4000); await sleep(150);
    const cached = await ev("({ state: ZivoWriting.state(), gets:window.__wc.gets, posts:(window.__wc.posts||[]).length, meta:document.getElementById('wcMeta').textContent, btn:document.getElementById('wcAnalyzeLabel').textContent, expanded:document.getElementById('writingBtn').getAttribute('aria-expanded') })");
    // Fresh Review again with a new review.
    await ev("Object.assign(window.__wc, { analyzeDelay: 420, analyzeReview: " + JSON.stringify(REVIEW_FRESH) + " }); document.getElementById('wcAnalyzeBtn').click()"); await sleep(100);
    const busyAgain = await ev("({ label:document.getElementById('wcAnalyzeLabel').textContent, disabled:document.getElementById('wcAnalyzeBtn').disabled, busy:document.getElementById('wcAnalyzeBtn').getAttribute('aria-busy'), banner:(document.querySelector('.wc-banner-txt')||{}).textContent||'', meta:document.getElementById('wcMeta').textContent, oldOverallStillVisible:(document.querySelector('.wc-overall-text')||{}).textContent || '' })");
    const freshDone = await waitFor("!ZivoWriting.state().analyzing && ZivoWriting.state().review && /Fresh review overall/.test(ZivoWriting.state().review.overall)", 5000); await sleep(120);
    const fresh = await ev("({ overall:(document.querySelector('.wc-overall-text')||{}).textContent, posts:window.__wc.posts, label:document.getElementById('wcAnalyzeLabel').textContent, banner:!!document.querySelector('.wc-banner') })");
    check('Escape closes and restores focus to the pen button; reopening a cached review makes no POST; Review again sends force:true, shows busy state and replaces the review',
      closed.hidden === true && closed.expanded === 'false' && closed.focus === 'writingBtn' &&
      cachedReady && cached.expanded === 'true' && cached.gets === 1 && cached.posts === 0 && cached.btn === 'Review again' && /reviewed /.test(cached.meta) && cached.state.cached === true &&
      busyAgain.label === 'Reviewing…' && busyAgain.disabled === true && busyAgain.busy === 'true' && /Reviewing again/.test(busyAgain.banner) && busyAgain.oldOverallStillVisible === REVIEW.overall &&
      freshDone && fresh.overall === REVIEW_FRESH.overall && fresh.posts.length === 1 && fresh.posts[0].body.force === true && fresh.label === 'Review again' && fresh.banner === false,
      JSON.stringify({ closed, cached: { gets: cached.gets, posts: cached.posts, meta: cached.meta }, busyAgain, fresh: { overall: fresh.overall, force: fresh.posts && fresh.posts[0] && fresh.posts[0].body } }));

    // ── 5. Analyze failure retains existing review; retry works ───────────
    await ev("Object.assign(window.__wc, { analyzeMode: 'fail', analyzeError: 'Writing coach returned an unusable review. Please try again.', analyzeDelay: 160, analyzeReview: null }); document.getElementById('wcAnalyzeBtn').click()"); await sleep(60);
    const failing = await ev("({ label:document.getElementById('wcAnalyzeLabel').textContent, disabled:document.getElementById('wcAnalyzeBtn').disabled })");
    const failedDone = await waitFor("!ZivoWriting.state().analyzing && !!ZivoWriting.state().analyzeError", 4000); await sleep(120);
    const failedReview = await ev(`(() => { const b=document.querySelector('.wc-banner.is-error'); return { role:b&&b.getAttribute('role'), text:b?b.textContent:'', overall:(document.querySelector('.wc-overall-text')||{}).textContent, cards:document.querySelectorAll('.wc-card').length, label:document.getElementById('wcAnalyzeLabel').textContent, disabled:document.getElementById('wcAnalyzeBtn').disabled, postCount:window.__wc.posts.length }; })()`);
    await ev("Object.assign(window.__wc, { analyzeMode: 'ok', analyzeError: null, analyzeDelay: 80, analyzeReview: " + JSON.stringify(REVIEW) + " }); document.getElementById('wcAnalyzeBtn').click()");
    const recoverDone = await waitFor("!ZivoWriting.state().analyzing && !ZivoWriting.state().analyzeError && window.__wc.posts.length >= 3", 4000); await sleep(100);
    const recovered = await ev("({ overall:(document.querySelector('.wc-overall-text')||{}).textContent, banner:!!document.querySelector('.wc-banner'), label:document.getElementById('wcAnalyzeLabel').textContent, cards:document.querySelectorAll('.wc-card').length })");
    check('a failed Review again shows an alert with the server message, keeps the last saved review visible and re-enables the button; retry replaces it',
      failing.label === 'Reviewing…' && failing.disabled === true && failedDone && failedReview.role === 'alert' && /unusable review/.test(failedReview.text) && /Showing your last saved review/.test(failedReview.text) &&
      failedReview.overall === REVIEW_FRESH.overall && failedReview.cards === 4 && failedReview.label === 'Review again' && failedReview.disabled === false && failedReview.postCount === 2 &&
      recoverDone && recovered.overall === REVIEW.overall && recovered.banner === false && recovered.cards === 4 && recovered.label === 'Review again',
      JSON.stringify({ failedReview, recovered }));

    // ── 6. Initial analyze failure (no review) -> originals + Try again ───
    await load('light');
    await install({ messages: MSGS, review: REVIEW, fp: 'writing-qa-1', analyzeMode: 'fail', analyzeError: 'Writing coach failed: Pi runtime unavailable.', analyzeDelay: 120 });
    await openPanel();
    const failReady = await waitFor("ZivoWriting.state().loaded && !ZivoWriting.state().analyzing && !!ZivoWriting.state().analyzeError", 4000); await sleep(100);
    const initialFail = await ev(`(() => { const b=document.querySelector('.wc-banner.is-error'); return { role:b&&b.getAttribute('role'), text:b?b.textContent:'', cards:document.querySelectorAll('.wc-card').length, badges:[...document.querySelectorAll('.wc-badge')].map(x=>x.textContent), label:document.getElementById('wcAnalyzeLabel').textContent, disabled:document.getElementById('wcAnalyzeBtn').disabled, foot:document.getElementById('wcFoot').textContent, posts:window.__wc.posts }; })()`);
    await ev("Object.assign(window.__wc, { analyzeMode: 'ok', analyzeError: null, analyzeDelay: 80, analyzeReview: " + JSON.stringify(REVIEW) + " }); document.getElementById('wcAnalyzeBtn').click()");
    const retryDone = await waitFor("!ZivoWriting.state().analyzing && !!ZivoWriting.state().review", 4000); await sleep(100);
    const retrySnap = await ev("({ overall:!!document.querySelector('.wc-overall-text'), cards:document.querySelectorAll('.wc-card').length, badges:[...document.querySelectorAll('.wc-badge')].map(x=>x.textContent), posts:window.__wc.posts.map(p=>p.body), banner:!!document.querySelector('.wc-banner') })");
    check('when the first analysis fails, all original messages stay visible as Not reviewed with Try again; retry sends force:false and fills the review',
      failReady && initialFail.role === 'alert' && /Pi runtime unavailable/.test(initialFail.text) && initialFail.cards === 4 && initialFail.badges.every(b => b === 'Not reviewed') &&
      initialFail.label === 'Try again' && initialFail.disabled === false && /Based on all 4 messages/.test(initialFail.foot) && initialFail.posts.length === 1 && initialFail.posts[0].body.force === false &&
      retryDone && retrySnap.overall === true && retrySnap.cards === 4 && retrySnap.badges.join(',') === '2 fixes,1 fix,Looks clean,Not reviewed' && retrySnap.posts.length === 2 && retrySnap.posts[1].force === false && retrySnap.banner === false,
      JSON.stringify({ initialFail: { text: initialFail.text, badges: initialFail.badges, label: initialFail.label }, retrySnap }));

    // ── 7. Truncated/has_more copy and long unbroken text ─────────────────
    await load('light');
    const longToken = 'Supercalifragilistic'.repeat(18);
    const longMsgs = MSGS.map((m, i) => i === 0 ? Object.assign({}, m, { text: longToken + ' I has went to the store.', truncated: true }) : m);
    const longReview = JSON.parse(JSON.stringify(REVIEW));
    longReview.items[0].original = longMsgs[0].text;
    longReview.items[0].corrected = longToken + ' I went to the store.';
    longReview.items[0].improved = longToken + ' I went to the store.';
    longReview.items[0].mistakes = [{ wrong: 'I has went', right: 'I went', why: 'Use the simple past tense went.' }];
    await install({ messages: longMsgs, review: longReview, getReview: longReview, fp: 'writing-qa-long', total: 45, hasMore: true, cached: true, reviewedAt: CACHED_AT, analyzeReview: longReview });
    await openPanel(); const longReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(150);
    const longSnap = await ev(`(() => {
      const p=document.getElementById('writingPanel'), body=document.getElementById('writingBody'), foot=document.getElementById('wcFoot'), c=document.querySelector('.wc-card'), orig=document.querySelector('.wc-original');
      const pr=p.getBoundingClientRect(), cr=c.getBoundingClientRect(), or=orig.getBoundingClientRect();
      return { foot:foot.textContent, trunc:(document.querySelector('.wc-trunc-note')||{}).textContent||'', cards:document.querySelectorAll('.wc-card').length, badges:[...document.querySelectorAll('.wc-badge')].map(x=>x.textContent),
        panelW:Math.round(pr.width), cardInside:cr.left>=pr.left-1 && cr.right<=pr.right+1, origInside:or.left>=cr.left-1 && or.right<=cr.right+1, bodyOverflow:body.scrollWidth<=body.clientWidth+1, panelOverflow:p.scrollWidth<=p.clientWidth+1, sw:document.documentElement.scrollWidth, vw:innerWidth,
        origHeight:Math.round(or.height), text:(document.querySelector('.wc-original .wc-text')||{}).textContent.length };
    })()`);
    check('truncated long messages and older-history caps are explained in the card and footer, and long unbroken text wraps without horizontal overflow',
      longReady && /Reviewing your latest 4 of 45 messages across all chats\./.test(longSnap.foot) && /Long messages are reviewed from their first 4,000 characters\./.test(longSnap.foot) &&
      longSnap.trunc === 'Long message: the first 4,000 characters are shown and reviewed.' && longSnap.badges.join(',') === '1 fix,1 fix,Looks clean,Not reviewed' &&
      longSnap.cardInside && longSnap.origInside && longSnap.bodyOverflow && longSnap.panelOverflow && longSnap.sw <= longSnap.vw && longSnap.text > 300 && longSnap.origHeight > 40,
      JSON.stringify(longSnap));

    // ── 8. Empty state ────────────────────────────────────────────────────
    await load('light');
    await install({ messages: [], review: null, fp: '' });
    await openPanel(); const emptyReady = await waitFor("ZivoWriting.state().loaded && ZivoWriting.state().messages.length === 0", 4000); await sleep(120);
    const empty = await ev(`(() => { const p=document.getElementById('writingPanel'), r=p.getBoundingClientRect(), body=document.getElementById('writingBody'); const e=body.querySelector('.wc-empty'); return { hidden:p.hidden, text:e?e.textContent:'', hasIcon:!!(e&&e.querySelector('.wc-empty-ico svg')), toolbarHidden:document.getElementById('wcToolbar').hidden, footHidden:document.getElementById('wcFoot').hidden, posts:(window.__wc.posts||[]).length, gets:window.__wc.gets, h:Math.round(r.height), w:Math.round(r.width), inside:r.left>=8 && r.right<=innerWidth-8 && r.top>=Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), focus:document.activeElement&&document.activeElement.id }; })()`);
    check('with no messages yet the panel shows a flat empty state with guidance, hides toolbar/footer and never calls analyze',
      empty.hidden === false && /Nothing to review yet/.test(empty.text) && /Send Zivo a message and it will appear here with grammar fixes, a clearer version and practice tips\./.test(empty.text) && empty.hasIcon &&
      empty.toolbarHidden === true && empty.footHidden === true && empty.posts === 0 && empty.gets === 1 && empty.inside && empty.focus === 'writingClose' && empty.h > 120,
      JSON.stringify(empty));
    await shot('writing-empty-light');

    // ── 9. GET failure + retry ────────────────────────────────────────────
    await load('light');
    await install({ messages: MSGS, review: REVIEW, fp: 'writing-qa-1', getMode: 'fail', getError: 'History database unavailable: database is down' });
    await openPanel(); const getFailReady = await waitFor("!ZivoWriting.state().loading && !!ZivoWriting.state().error", 4000); await sleep(120);
    const getFail = await ev(`(() => { const body=document.getElementById('writingBody'), btn=body.querySelector('.wc-analyze'); const e=body.querySelector('.wc-empty'); return { text:body.textContent, hasRetry:!!btn, retryText:btn?btn.textContent:'', toolbarHidden:document.getElementById('wcToolbar').hidden, footHidden:document.getElementById('wcFoot').hidden, posts:(window.__wc.posts||[]).length, gets:window.__wc.gets, error:ZivoWriting.state().error }; })()`);
    await ev("Object.assign(window.__wc, { getMode: 'ok', getReview: " + JSON.stringify(REVIEW) + ", cached: true, reviewedAt: " + JSON.stringify(CACHED_AT) + " }); document.querySelector('#writingBody .wc-analyze').click()");
    const getRetryDone = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(120);
    const getRetry = await ev("({ cards:document.querySelectorAll('.wc-card').length, overall:!!document.querySelector('.wc-overall-text'), toolbarHidden:document.getElementById('wcToolbar').hidden, gets:window.__wc.gets, posts:(window.__wc.posts||[]).length, error:ZivoWriting.state().error })");
    check('when /api/writing fails the panel explains the error with Try again; retry reloads the review and clears the error',
      getFailReady && /Could not load your writing/.test(getFail.text) && /History database unavailable/.test(getFail.text) && getFail.hasRetry && getFail.retryText === 'Try again' && getFail.toolbarHidden === true && getFail.footHidden === true && getFail.posts === 0 &&
      getRetryDone && getRetry.cards === 4 && getRetry.overall === true && getRetry.toolbarHidden === false && getRetry.gets === 2 && getRetry.posts === 0 && getRetry.error === '',
      JSON.stringify({ getFail: { gets: getFail.gets, error: getFail.error }, getRetry }));

    // ── 10. Focus trap, outside close, mutual exclusion, toggle ───────────
    await load('light');
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await openPanel(); await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(120);
    const focusTrap = await ev(`(() => {
      const p=document.getElementById('writingPanel'), close=document.getElementById('writingClose'), run=document.getElementById('wcAnalyzeBtn');
      close.focus(); close.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',shiftKey:true,bubbles:true})); const back = document.activeElement && document.activeElement.id;
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true})); const fwd = document.activeElement && document.activeElement.id;
      return { back, fwd, runHidden:run.hidden, closeVisible:close.getClientRects().length > 0 };
    })()`);
    await ev("document.querySelector('.welcome h1').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}))"); await sleep(120);
    const outsideClosed = await ev("({ hidden:document.getElementById('writingPanel').hidden, expanded:document.getElementById('writingBtn').getAttribute('aria-expanded') })");
    const mutex = [];
    await ev("document.getElementById('writingBtn').click()"); await waitFor("ZivoWriting.state().loaded", 3000); await sleep(80);
    await ev("document.getElementById('themeBtn').click()"); await sleep(80);
    mutex.push(await ev("({ w:document.getElementById('writingPanel').hidden, other:!document.getElementById('themeMenu').hidden, exp:document.getElementById('writingBtn').getAttribute('aria-expanded') })"));
    await ev("document.getElementById('writingBtn').click()"); await sleep(90);
    mutex.push(await ev("({ t:document.getElementById('themeMenu').hidden, w:!document.getElementById('writingPanel').hidden })"));
    await ev("document.getElementById('reasonBtn').click()"); await sleep(80);
    mutex.push(await ev("({ w:document.getElementById('writingPanel').hidden, other:!document.getElementById('reasonMenu').hidden })"));
    await ev("document.getElementById('writingBtn').click()"); await sleep(80);
    await ev("document.getElementById('dictationBtn').click()"); await sleep(80);
    mutex.push(await ev("({ w:document.getElementById('writingPanel').hidden, other:!document.getElementById('dictationPanel').hidden })"));
    await ev("document.getElementById('writingBtn').click()"); await sleep(80);
    await ev("document.getElementById('voiceSpeedBtn').click()"); await sleep(80);
    mutex.push(await ev("({ w:document.getElementById('writingPanel').hidden, other:!document.getElementById('voiceSpeedPanel').hidden })"));
    await ev("document.getElementById('voiceSpeedBtn').click(); document.getElementById('writingBtn').click();"); await sleep(90);
    await ev("document.getElementById('writingBtn').click()"); await sleep(80);
    const toggled = await ev("({ hidden:document.getElementById('writingPanel').hidden, expanded:document.getElementById('writingBtn').getAttribute('aria-expanded') })");
    check('panel traps Tab/Shift+Tab between its controls, closes on outside pointerdown, is mutually exclusive with Appearance/Reasoning/Dictation/Voice speed and toggles from the pen button',
      focusTrap.back === 'wcAnalyzeBtn' && focusTrap.fwd === 'writingClose' && focusTrap.closeVisible &&
      outsideClosed.hidden === true && outsideClosed.expanded === 'false' &&
      mutex[0].w === true && mutex[0].other === true && mutex[0].exp === 'false' && mutex[1].t === true && mutex[1].w === true &&
      mutex[2].w === true && mutex[2].other === true && mutex[3].w === true && mutex[3].other === true && mutex[4].w === true && mutex[4].other === true &&
      toggled.hidden === true && toggled.expanded === 'false',
      JSON.stringify({ focusTrap, outsideClosed, mutex, toggled }));

    // ── 11. Quiet mode compatibility ──────────────────────────────────────
    await load('light');
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await ev("document.getElementById('voiceToggleBtn').click()"); await sleep(140);
    await openPanel(); const quietReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(100);
    const quiet = await ev("({ off:document.body.classList.contains('voice-off'), btnDisplay:getComputedStyle(document.getElementById('writingBtn')).display, panelHidden:document.getElementById('writingPanel').hidden, cards:document.querySelectorAll('.wc-card').length, hint:document.getElementById('hint').textContent, posts:(window.__wc.posts||[]).length })");
    await ev("document.getElementById('writingClose').click()"); await sleep(80);
    await ev("document.getElementById('voiceToggleBtn').click()"); await sleep(140);
    const backOn = await ev("({ off:document.body.classList.contains('voice-off'), focus:document.activeElement&&document.activeElement.id, hidden:document.getElementById('writingPanel').hidden })");
    check('quiet mode keeps the pen button and full writing review available; closing returns focus and turning voice back on leaves the panel closed',
      quiet.off === true && quiet.btnDisplay !== 'none' && quiet.panelHidden === false && quiet.cards === 4 && /Voice is off/.test(quiet.hint) && quiet.posts === 0 &&
      backOn.off === false && backOn.focus === 'writingBtn' && backOn.hidden === true,
      JSON.stringify({ quiet, backOn }));

    // ── 12. Real listening voice workspace compatibility ──────────────────
    await load('dark');
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await ev("document.getElementById('waveBtn').click()");
    const listening = await waitFor("state === 'listening' && document.body.classList.contains('voice-open')", 9000); await sleep(220);
    await openPanel(); const liveReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(120);
    const listeningSnap = await ev("(() => { const p=document.getElementById('writingPanel'), r=p.getBoundingClientRect(); return { state, voiceMode, open:document.body.classList.contains('voice-open'), hidden:p.hidden, cards:document.querySelectorAll('.wc-card').length, rect:[Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom), focus:document.activeElement&&document.activeElement.id, posts:(window.__wc.posts||[]).length }; })()");
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))"); await sleep(150);
    const listeningAfter = await ev("({ state, voiceMode, hidden:document.getElementById('writingPanel').hidden, focus:document.activeElement&&document.activeElement.id, hint:document.getElementById('hint').textContent })");
    await ev("document.getElementById('voiceEndBtn').click()"); await waitFor("state === 'idle' && !voiceMode", 5000); await sleep(200);
    check('inside the real Parakeet listening workspace the writing panel opens in-viewport with the cached review, does not interrupt listening, and Escape returns focus to the pen button',
      listening && listeningSnap.state === 'listening' && listeningSnap.voiceMode && listeningSnap.open && listeningSnap.hidden === false && listeningSnap.cards === 4 &&
      listeningSnap.rect[0] >= 8 && listeningSnap.rect[2] <= listeningSnap.vw - 8 && listeningSnap.rect[1] >= listeningSnap.topbarB && listeningSnap.rect[3] <= listeningSnap.vh && listeningSnap.focus === 'writingClose' && listeningSnap.posts === 0 &&
      listeningAfter.state === 'listening' && listeningAfter.voiceMode && listeningAfter.hidden === true && listeningAfter.focus === 'writingBtn' && /Listening/.test(listeningAfter.hint),
      JSON.stringify({ listening, listeningSnap, listeningAfter }));

    // ── 13. Dark desktop flat palette ────────────────────────────────────
    await load('dark');
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await openPanel(); const darkReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(360);
    const dark = await ev(`(() => {
      const cs=s=>{const e=document.querySelector(s);return e?getComputedStyle(e):null;};
      const p=cs('#writingPanel'), b=cs('#writingBtn'), o=cs('.wc-overall'), c=cs('.wc-card'), bd=cs('.wc-badge.is-fixes'), bc=cs('.wc-badge.is-clean'), wr=cs('.wc-wrong'), rt=cs('.wc-right'), rw=cs('.wc-rewrite.is-better'), an=cs('#wcAnalyzeBtn'), cl=cs('.wc-close'), orig=cs('.wc-original'), f=cs('#wcFoot');
      const pr=document.getElementById('writingPanel').getBoundingClientRect();
      return { panelBg:p.backgroundColor, panelBorder:p.borderTopColor, panelImg:p.backgroundImage, panelShadow:p.boxShadow, btnBg:b.backgroundColor, btnColor:b.color, btnBorder:b.borderTopColor,
        overallBg:o.backgroundColor, overallText:cs('.wc-overall-text').color, cardBg:c.backgroundColor, cardBorder:c.borderTopColor, origBg:orig.backgroundColor, origText:cs('.wc-original .wc-text').color,
        fixesBg:bd.backgroundColor, fixesColor:bd.color, cleanBg:bc.backgroundColor, cleanColor:bc.color, wrongBg:wr.backgroundColor, wrongColor:wr.color, rightBg:rt.backgroundColor, rightColor:rt.color,
        betterBg:rw.backgroundColor, betterBorder:rw.borderTopColor, analyzeBg:an.backgroundColor, analyzeColor:an.color, closeBg:cl.backgroundColor, footBorder:f.borderTopColor, footColor:f.color,
        imgAny:[...document.querySelectorAll('#writingPanel *')].some(e=>getComputedStyle(e).backgroundImage!=='none'), shadowAny:[...document.querySelectorAll('#writingPanel *')].some(e=>getComputedStyle(e).boxShadow!=='none'),
        rect:[Math.round(pr.left),Math.round(pr.top),Math.round(pr.right),Math.round(pr.bottom)], vw:innerWidth, vh:innerHeight, topbarB:Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom) };
    })()`);
    await shot('writing-dark');
    check('Dark desktop uses flat solid obsidian fills: panel #14161d, cards #191c25, overall #17233b, solid badge/mistake/rewrite/button colors and zero images or shadows anywhere in the panel',
      dark.panelBg === 'rgb(20, 22, 29)' && dark.panelBorder === 'rgba(255, 255, 255, 0.18)' && dark.panelImg === 'none' && dark.panelShadow === 'none' &&
      dark.btnBg === 'rgb(27, 44, 77)' && dark.btnColor === 'rgb(220, 233, 255)' && dark.overallBg === 'rgb(23, 35, 59)' && dark.overallText === 'rgb(219, 230, 248)' &&
      dark.cardBg === 'rgb(25, 28, 37)' && dark.origBg === 'rgb(17, 20, 27)' && dark.origText === 'rgb(215, 223, 237)' &&
      dark.fixesBg === 'rgb(51, 38, 21)' && dark.fixesColor === 'rgb(255, 208, 138)' && dark.cleanBg === 'rgb(21, 43, 32)' && dark.cleanColor === 'rgb(141, 224, 174)' &&
      dark.wrongBg === 'rgb(58, 29, 31)' && dark.wrongColor === 'rgb(255, 180, 180)' && dark.rightBg === 'rgb(21, 43, 32)' && dark.rightColor === 'rgb(141, 224, 174)' &&
      dark.betterBg === 'rgb(23, 43, 77)' && dark.betterBorder === 'rgb(52, 92, 154)' && dark.analyzeBg === 'rgb(23, 34, 58)' && dark.analyzeColor === 'rgb(184, 208, 255)' && dark.closeBg === 'rgb(34, 39, 53)' &&
      !dark.imgAny && !dark.shadowAny && dark.rect[0] >= 8 && dark.rect[2] <= dark.vw - 8 && dark.rect[1] >= dark.topbarB && dark.rect[3] <= dark.vh,
      JSON.stringify(dark));

    // ── 14. 390 px mobile light fit ──────────────────────────────────────
    await load('light', 390, 844, true, 2);
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await openPanel(); const mobReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(160);
    const mobile = await ev(`(() => {
      const q=s=>document.querySelector(s), rr=e=>{const r=e.getBoundingClientRect();return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height)};};
      const p=q('#writingPanel'), body=q('#writingBody'), foot=q('#wcFoot'), pr=rr(p), bodyCs=getComputedStyle(body);
      const ids=['historyToggle','voiceToggleBtn','dictationBtn','writingBtn','themeBtn','newChat'].filter(id=>document.getElementById(id)&&getComputedStyle(document.getElementById(id)).display!=='none');
      const rects=ids.map(id=>({id,r:rr(document.getElementById(id))})); let overlap=false; for(let i=0;i<rects.length;i++) for(let j=i+1;j<rects.length;j++){const a=rects[i].r,b=rects[j].r; if(a.l<b.r-0.5&&b.l<a.r-0.5) overlap=true;}
      return { pr, bodyH:rr(body), foot:rr(foot), footText:foot.textContent, footHidden:foot.hidden, bodyScrolls:body.scrollHeight>body.clientHeight+2, bodyOverflowY:bodyCs.overflowY,
        vw:innerWidth, vh:innerHeight, sw:document.documentElement.scrollWidth, cards:document.querySelectorAll('.wc-card').length, cardsInside:[...document.querySelectorAll('.wc-card')].every(c=>{const r=c.getBoundingClientRect();return r.left>=pr.l-1&&r.right<=pr.r+1;}),
        btnInside:rr(q('#wcAnalyzeBtn')).r<=pr.r+1 && rr(q('#writingClose')).r<=pr.r+1, overlap, topbarInside:rects.every(x=>x.r.l>=0 && x.r.r<=innerWidth), ids:ids.join(','), panelOverflow:p.scrollWidth<=p.clientWidth+1 };
    })()`);
    await shot('writing-mobile-light');
    check('390 px light mobile: all five topbar controls fit without overlap; the panel fills the width below the topbar, scrolls internally and keeps the footer visible',
      mobile.pr.l === 12 && mobile.pr.r === 378 && mobile.pr.t >= 56 && mobile.pr.b <= mobile.vh - 4 && mobile.pr.w === 366 && mobile.sw <= mobile.vw &&
      mobile.topbarInside && !mobile.overlap && mobile.ids === 'historyToggle,voiceToggleBtn,dictationBtn,writingBtn,themeBtn,newChat' &&
      mobile.cardsInside && mobile.btnInside && mobile.bodyScrolls && mobile.bodyOverflowY === 'auto' && !mobile.footHidden && /Based on all 4 messages/.test(mobile.footText) && mobile.foot.b <= mobile.pr.b && mobile.panelOverflow,
      JSON.stringify(mobile));

    // ── 15. 280 px dark fold fit ─────────────────────────────────────────
    await load('dark', 280, 653, true, 2);
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await openPanel(); const foldReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(160);
    const fold = await ev(`(() => {
      const q=s=>document.querySelector(s), rr=e=>{const r=e.getBoundingClientRect();return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height)};};
      const p=q('#writingPanel'), pr=rr(p), wb=rr(q('#writingBtn')), body=q('#writingBody');
      const ids=['historyToggle','voiceToggleBtn','dictationBtn','writingBtn','themeBtn','newChat'].filter(id=>getComputedStyle(document.getElementById(id)).display!=='none');
      const rects=ids.map(id=>rr(document.getElementById(id))); let overlap=false; for(let i=0;i<rects.length;i++) for(let j=i+1;j<rects.length;j++){const a=rects[i],b=rects[j]; if(a.l<b.r-0.5&&b.l<a.r-0.5) overlap=true;}
      return { pr, wb, brandDisplay:getComputedStyle(q('.topbar .brand')).display, topbarInside:rects.every(r=>r.l>=0&&r.r<=innerWidth), overlap,
        bodyScrolls:body.scrollHeight>body.clientHeight+2, footHidden:q('#wcFoot').hidden, foot:rr(q('#wcFoot')), sw:document.documentElement.scrollWidth, vw:innerWidth, vh:innerHeight,
        cardsInside:[...document.querySelectorAll('.wc-card')].every(c=>{const r=c.getBoundingClientRect();return r.left>=pr.l-1&&r.right<=pr.r+1;}), titleSize:getComputedStyle(q('.wc-title')).fontSize, subDisplay:getComputedStyle(q('.wc-sub')).display, bg:getComputedStyle(p).backgroundColor };
    })()`);
    await shot('writing-fold-dark');
    check('280 px dark fold: brand hides so four 28 px icons plus New chat still fit; the writing panel spans 8 px margins, scrolls internally and keeps cards/footer inside',
      fold.brandDisplay === 'none' && fold.topbarInside && !fold.overlap && fold.wb.w === 28 && fold.wb.h === 28 &&
      fold.pr.l === 8 && fold.pr.r === 272 && fold.pr.w === 264 && fold.pr.t >= 56 && fold.pr.b <= fold.vh - 2 && fold.sw <= fold.vw &&
      fold.cardsInside && fold.bodyScrolls && !fold.footHidden && fold.foot.b <= fold.pr.b && fold.bg === 'rgb(20, 22, 29)' && fold.titleSize === '17px',
      JSON.stringify(fold));

    // ── 16. 568x320 short landscape fit ──────────────────────────────────
    await load('dark', 568, 320, true, 2);
    await install({ messages: MSGS, review: REVIEW, getReview: REVIEW, fp: 'writing-qa-1', cached: true, reviewedAt: CACHED_AT });
    await openPanel(); const landReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 4000); await sleep(160);
    const land = await ev(`(() => {
      const q=s=>document.querySelector(s), rr=e=>{const r=e.getBoundingClientRect();return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height)};};
      const p=q('#writingPanel'), pr=rr(p), body=q('#writingBody'), top=rr(q('.topbar'));
      return { pr, topB:top.b, topH:top.h, subDisplay:getComputedStyle(q('.wc-sub')).display, titleSize:getComputedStyle(q('.wc-title')).fontSize, wb:rr(q('#writingBtn')),
        bodyScrolls:body.scrollHeight>body.clientHeight+2, bodyH:rr(body).h, foot:rr(q('#wcFoot')), footHidden:q('#wcFoot').hidden, sw:document.documentElement.scrollWidth, vw:innerWidth, vh:innerHeight,
        cardsInside:[...document.querySelectorAll('.wc-card')].every(c=>{const r=c.getBoundingClientRect();return r.left>=pr.l-1&&r.right<=pr.r+1;}), analyzeVisible:rr(q('#wcAnalyzeBtn')).r<=pr.r+1&&rr(q('#wcAnalyzeBtn')).t>=pr.t, bg:getComputedStyle(p).backgroundColor };
    })()`);
    await shot('writing-landscape-dark');
    check('568x320 landscape: compact topbar and 30 px pen button fit; the panel sits below it, hides the subtitle, caps height, scrolls the body and keeps the footer inside',
      land.pr.r <= land.vw - 8 && land.pr.l >= 0 && land.pr.w <= 480 && land.pr.t >= land.topB && land.pr.b <= land.vh - 2 && land.wb.w === 30 && land.wb.h === 30 &&
      land.subDisplay === 'none' && land.titleSize === '17px' && land.bodyScrolls && land.bodyH > 40 && !land.footHidden && land.foot.b <= land.pr.b && land.cardsInside && land.analyzeVisible && land.sw <= land.vw && land.bg === 'rgb(20, 22, 29)',
      JSON.stringify(land));

    // ── 17. Real Postgres + API cached hydration and stale invalidation ───
    py(`
import history_db
history_db.init_db()
with history_db._connect() as conn:
    conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
    conn.execute('TRUNCATE TABLE writing_reviews RESTART IDENTITY')
history_db.save_turn('qa-writing-real-1', 'I has went to the market and buyed mangoes.', 'Noted.')
history_db.save_turn('qa-writing-real-2', 'Why does the moon look bigger near the horizon?', 'Perspective and atmosphere.')
print('seeded')
`);
    realSeeded = true;
    const realApi = await (await fetch(APP + '/api/writing')).json();
    const realGet = { ok: realApi.ok, total: realApi.total_messages, count: (realApi.messages || []).length, review: realApi.review, fp: realApi.fingerprint, first: (realApi.messages || [])[0], second: (realApi.messages || [])[1], titles: (realApi.messages || []).map(m => m.session_title), hasMore: realApi.has_more };
    const realReview = { overall: 'Real cached review: clear questions; practice past tense verbs.', items: realApi.messages.map(m => ({ message_id: m.id, original: m.text, corrected: m.text + ' (fixed)', improved: m.text + ' (clearer)', mistakes: [{ wrong: 'I has went', right: 'I went', why: 'Use the past tense went.' }], tips: ['Check irregular verbs.'], reviewed: true })) };
    py(`
import json, history_db, writing_coach
data = history_db.learner_messages()
sel = writing_coach.select_messages(data['messages'], total=data['total'])
review = json.loads(${JSON.stringify(JSON.stringify(realReview))})
saved = history_db.save_writing_review(sel['fingerprint'], review, len(sel['messages']))
print(saved['fingerprint'])
`);
    await load('light', 1440, 900, false, 1);
    await ev("(() => { window.__realCalls=[]; const orig=window.fetch.bind(window); window.fetch=function(u,o){ window.__realCalls.push(String(u)); return orig(u,o); }; return true; })()");
    await openPanel(); const realUiReady = await waitFor("ZivoWriting.state().loaded && !!ZivoWriting.state().review", 5000); await sleep(160);
    const realUi = await ev("({ review:ZivoWriting.state().review, cards:document.querySelectorAll('.wc-card').length, overall:(document.querySelector('.wc-overall-text')||{}).textContent, calls:window.__realCalls.slice(), badges:[...document.querySelectorAll('.wc-badge')].map(x=>x.textContent), meta:document.getElementById('wcMeta').textContent })");
    await ev("document.getElementById('writingClose').click()"); await sleep(80);
    // New message makes the cached review stale; API must not return it for the new fingerprint.
    py(`
import history_db
history_db.save_turn('qa-writing-real-1', 'A new message changes the review fingerprint.', 'Okay.')
print('added')
`);
    const stale = await (await fetch(APP + '/api/writing')).json();
    py(`
import history_db
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-writing-%'")
    conn.execute('DELETE FROM writing_reviews')
print('cleaned')
`);
    realSeeded = false;
    check('real Postgres/API: GET returns only learner messages newest-first with chat titles, a saved review hydrates the panel without calling analyze, and a new message invalidates the fingerprint',
      realApi.ok === true && realApi.total_messages === 2 && realGet.count === 2 && realGet.review === null && realGet.fp.startsWith('writing-') &&
      /Why does the moon look bigger/.test(realGet.first.text) && /I has went to the market/.test(realGet.second.text) && realGet.titles.join('|').indexOf('Why does the moon') === 0 && realGet.hasMore === false &&
      realUiReady && realUi.cards === 2 && realUi.overall === realReview.overall && realUi.badges.join(',') === '1 fix,1 fix' && !realUi.calls.some(u => u.indexOf('/api/writing/analyze') === 0) && realUi.calls.some(u => u === '/api/writing') && /reviewed /.test(realUi.meta) &&
      stale.ok === true && stale.review === null && stale.cached === false && stale.fingerprint !== realApi.fingerprint && (stale.messages || []).length === 3 && stale.messages[0].text === 'A new message changes the review fingerprint.',
      JSON.stringify({ realGet: { total: realApi.total_messages, titles: realGet.titles, fp: realApi.fingerprint }, realUi: { cards: realUi.cards, overall: realUi.overall, calls: realUi.calls, badges: realUi.badges }, stale: { fp: stale.fingerprint, review: stale.review, count: (stale.messages || []).length } }));

    // ── 18. Zero console errors ───────────────────────────────────────────
    check('no uncaught page exceptions or console errors across the writing coach QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nWRITING COACH SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    try { await ev("try { localStorage.setItem('zivo-theme','light'); localStorage.setItem('zivo-voice','on'); } catch(e) {} return true;"); } catch (e) {}
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('WRITING COACH QA FATAL', e);
    try { if (realSeeded) py("import history_db\nwith history_db._connect() as conn:\n    conn.execute(\"DELETE FROM chat_sessions WHERE id LIKE 'qa-writing-%'\")\n    conn.execute('DELETE FROM writing_reviews')\nprint('cleaned')"); } catch (err) {}
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
