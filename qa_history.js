#!/usr/bin/env node
/* Chat history sidebar QA (PostgreSQL-backed sessions, ChatGPT/Claude-style).
 * Seeds real rows in Postgres (qa-hist-* fixtures, removed afterwards), then checks:
 * - desktop persistent sidebar: clean grouped list, active highlight, title/preview, layout shift, no technical status footer
 * - opening a history chat renders user bubbles, attachments, assistant text, quiz (saved answer) and diagram
 * - answering a quiz in history persists to Postgres and survives reload
 * - rename inline (Enter saves, Escape cancels), delete two-step confirm, deleting active chat resets to welcome
 * - New chat resets thread/welcome/hash without reload and keeps the history list
 * - sidebar collapse/expand persists across reload; mobile slide-over drawer, backdrop, Escape, session select
 * - light theme materials, deep-link reload (#chat=<id>), offline/error state, zero console errors
 * Requires Zivo on :8787 with Postgres, and headless Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_history_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, sys, os
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db
spec = json.loads(sys.argv[1])
if spec.get('cleanup'):
    with history_db._connect() as conn:
        conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-hist-%'")
else:
    with history_db._connect() as conn:
        conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-hist-%'")
    for s in spec['sessions']:
        for t in s['turns']:
            saved = history_db.save_turn(s['id'], t['user'], t['reply'], quiz=t.get('quiz'),
                diagram=t.get('diagram'), diagram_engine=t.get('diagram_engine'),
                reasoning_effort=t.get('reasoning_effort'), attachments=t.get('attachments'),
                llm_runner='pi', usage={'totalTokens': 12})
            if t.get('quiz_answer') is not None:
                history_db.save_quiz_answer(s['id'], saved['assistant_message_id'], t['quiz_answer'])
        if s.get('title'):
            history_db.rename_session(s['id'], s['title'])
        if s.get('age_days'):
            with history_db._connect() as conn:
                conn.execute("UPDATE chat_sessions SET created_at = now() - (%s || ' days')::interval, updated_at = now() - (%s || ' days')::interval WHERE id = %s", (str(s['age_days']), str(s['age_days']), s['id']))
`;
function dbFixture(spec) {
  return execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });
}

const QUIZ = {
  question: 'Why does ice float on water?',
  options: ['Ice is warmer than liquid water', 'Water expands when it freezes, so ice is less dense', 'Ice is full of trapped air', 'Ice has a lower melting point'],
  answer: 1,
  explanation: 'Water molecules form an open lattice when freezing, so ice is less dense than liquid water.',
};
const QUIZ2 = {
  question: 'Which gas do plants absorb for photosynthesis?',
  options: ['Oxygen', 'Nitrogen', 'Carbon dioxide', 'Hydrogen'],
  answer: 2,
  explanation: 'Plants take in carbon dioxide and water, then use light energy to make glucose and release oxygen.',
};
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Ice density diagram"><title>Ice density</title><desc>Ice is less dense than liquid water</desc><rect x="10" y="10" width="460" height="280" rx="18" fill="#eef5ff"/><rect x="40" y="180" width="400" height="80" rx="12" fill="#bcd9ff"/><text x="240" y="230" text-anchor="middle" font-size="22" fill="#12224a">Liquid water</text><rect x="150" y="78" width="180" height="82" rx="12" fill="#ffffff" stroke="#2c65e9" stroke-width="2"/><text x="240" y="128" text-anchor="middle" font-size="22" fill="#12224a">Ice floats</text></svg>';

const RUN = 'qa-hist-' + Date.now().toString(36);
const ID_A = RUN + '-ice';
const ID_B = RUN + '-plants';
const ID_C = RUN + '-newton';

(async () => {
  const fixtures = {
    sessions: [
      { id: ID_A, age_days: 0, turns: [
        { user: 'Why does ice float on water?', reply: 'Ice floats because water expands when it freezes and becomes less dense than liquid water.', quiz: QUIZ, reasoning_effort: 'max', quiz_answer: 1 },
        { user: 'Show me with a picture', reply: 'Here is the density diagram.', diagram: SVG, diagram_engine: 'pi', reasoning_effort: 'max', attachments: [{ filename: 'density-notes.pdf', chars: 1200, format: 'pdf' }] },
      ] },
      { id: ID_B, age_days: 1, turns: [
        { user: 'Explain photosynthesis for a ten year old', reply: 'Plants use sunlight to turn water and carbon dioxide into sugar and oxygen.', quiz: QUIZ2, reasoning_effort: 'max' },
      ] },
      { id: ID_C, age_days: 5, title: 'Newton laws with examples', turns: [
        { user: 'Explain Newton laws with simple examples', reply: 'First law: an object stays at rest or in motion unless a force acts on it. Second law: force equals mass times acceleration. Third law: every action has an equal and opposite reaction.', reasoning_effort: 'max' },
      ] },
    ],
  };
  dbFixture(fixtures);

  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [], consoleErrors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 260));
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
  const viewport = (w, h, dpr, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
  const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
  const nav = async (hash, theme) => {
    const url = APP + '/' + (hash ? '#chat=' + hash : '');
    await send('Page.navigate', { url });
    for (let k = 0; k < 100; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} }
    if (theme) {
      await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-sidebar-collapsed','0')}catch(e){}");
      await send('Page.reload', { ignoreCache: true });
      for (let k = 0; k < 100; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} }
    }
    await sleep(650);
  };
  const apiDetail = async id => { const r = await fetch(APP + '/api/sessions/' + encodeURIComponent(id)); return { status: r.status, body: await r.json().catch(() => ({})) }; };
  const snap = async () => ev(`(() => {
    const q = s => document.querySelector(s), qa = s => Array.from(document.querySelectorAll(s)), rr = e => e ? e.getBoundingClientRect() : null;
    const side = q('#historySidebar'), sr = rr(side), bodyCs = getComputedStyle(document.body), cs = getComputedStyle(side);
    const items = qa('.history-item').map(it => ({ id: it.dataset.id, active: it.classList.contains('is-active'), title: (it.querySelector('.history-title') || {}).textContent || '', preview: (it.querySelector('.history-preview') || {}).textContent || '', rect: (() => { const r = rr(it); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right) }; })() }));
    return {
      state, theme: document.documentElement.dataset.theme, hash: location.hash,
      sidebarRect: sr ? { l: Math.round(sr.left), r: Math.round(sr.right), w: Math.round(sr.width), t: Math.round(sr.top), b: Math.round(sr.bottom) } : null,
      sidebarBg: cs.backgroundColor, sidebarTransform: cs.transform, sidebarDisplay: cs.display,
      bodyMarginLeft: bodyCs.marginLeft, sidebarCollapsed: document.body.classList.contains('sidebar-collapsed'),
      drawerOpen: document.body.classList.contains('sidebar-drawer-open'),
      backdropOpacity: q('#historyBackdrop') ? getComputedStyle(q('#historyBackdrop')).opacity : null,
      backdropPointer: q('#historyBackdrop') ? getComputedStyle(q('#historyBackdrop')).pointerEvents : null,
      toggleDisplay: q('#historyToggle') ? getComputedStyle(q('#historyToggle')).display : null,
      toggleExpanded: q('#historyToggle') ? q('#historyToggle').getAttribute('aria-expanded') : null,
      brandDisplay: q('.topbar .brand') ? getComputedStyle(q('.topbar .brand')).display : null,
      titleDisplay: q('#topbarTitle') ? getComputedStyle(q('#topbarTitle')).display : null,
      titleText: q('#topbarTitle') ? q('#topbarTitle').textContent : null,
      hasFoot: !!q('#historyFoot'),
      groups: qa('.history-group-title').map(e => e.textContent),
      items,
      listText: q('#historyList') ? q('#historyList').textContent : '',
      welcomeHidden: q('#welcome') ? q('#welcome').hidden : null,
      threadChildren: q('#thread') ? q('#thread').children.length : 0,
      userBubbles: qa('#thread .msg.user .bubble').map(b => b.textContent),
      aiTexts: qa('#thread .msg.ai .ai-text').map(b => b.textContent),
      quizzes: qa('#thread .quiz').map(z => ({ answered: z.classList.contains('answered'), chosen: z.dataset.chosen || null, feedback: (z.querySelector('.quiz-feedback') || {}).textContent || '', correct: z.querySelectorAll('.quiz-option.correct').length, incorrect: z.querySelectorAll('.quiz-option.incorrect').length, disabled: Array.from(z.querySelectorAll('.quiz-option')).every(o => o.disabled) })),
      diagrams: qa('#thread .diagram-card svg').length,
      files: qa('#thread .msg-file').map(e => e.textContent),
      activeId: qa('.history-item.is-active').map(e => e.dataset.id),
      vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, scrollY: Math.round(scrollY),
      compLeft: q('.composer-wrap') ? Math.round(rr(q('.composer-wrap')).left) : null,
      welcomeCenter: q('.welcome h1') ? Math.round(rr(q('.welcome h1')).left + rr(q('.welcome h1')).width / 2) : null,
      activeEl: document.activeElement ? document.activeElement.className : ''
    };
  })()`);

  const finish = code => { try { dbFixture({ cleanup: true }); } catch (e) { console.error('fixture cleanup failed', e.message); } ws.close(); process.exit(code); };
  try {
    await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
    await viewport(1440, 900, 1, false);

    // ── 1. Desktop dark: persistent sidebar, clean list without a status footer, centered main layout ──
    await nav('', 'dark');
    await waitFor("document.querySelectorAll('.history-item').length >= 3", 5000);
    const s0 = await snap();
    const ids0 = s0.items.map(i => i.id);
    check('desktop shows the persistent history sidebar with brand, New chat, and a clean list without a status footer',
      s0.sidebarRect && s0.sidebarRect.l === 0 && s0.sidebarRect.w === 272 && s0.sidebarCollapsed === false && s0.bodyMarginLeft === '272px' &&
      s0.sidebarBg === 'rgb(10, 11, 16)' && s0.hasFoot === false && !/History saved|Postgres unavailable/.test(await ev("document.getElementById('historySidebar').textContent")) &&
      s0.brandDisplay === 'none' && s0.titleDisplay === 'block' && s0.titleText === 'New chat' && s0.toggleDisplay === 'none' &&
      (await ev("!!document.getElementById('sidebarNewChat') && !!document.getElementById('historySidebar')")),
      JSON.stringify({ rect: s0.sidebarRect, bg: s0.sidebarBg, hasFoot: s0.hasFoot, margin: s0.bodyMarginLeft, title: s0.titleText }));
    check('history list is grouped by date, newest first, with title + preview and no empty placeholder',
      ids0.indexOf(ID_A) >= 0 && ids0.indexOf(ID_B) > ids0.indexOf(ID_A) && ids0.indexOf(ID_C) > ids0.indexOf(ID_B) &&
      s0.groups.includes('Today') && s0.groups.includes('Yesterday') && (s0.groups.includes('Previous 7 days') || s0.groups.includes('Previous 30 days')) &&
      s0.items.find(i => i.id === ID_A).title === 'Why does ice float on water?' && /Here is the density diagram/.test(s0.items.find(i => i.id === ID_A).preview) &&
      s0.items.find(i => i.id === ID_C).title === 'Newton laws with examples' && s0.items.every(i => i.title.length > 0) &&
      s0.items.find(i => i.id === ID_B).preview.length > 10,
      JSON.stringify({ groups: s0.groups, order: ids0.filter(id => id.startsWith(RUN)).map(id => id.slice(RUN.length)), titles: s0.items.filter(i => i.id.startsWith(RUN)).map(i => i.title) }));
    check('main content shifts beside the sidebar and stays centered without overflow',
      s0.welcomeHidden === false && s0.threadChildren === 0 && s0.compLeft === 272 && s0.welcomeCenter === 856 && s0.sw <= s0.vw + 1 && s0.sh <= s0.vh + 1,
      JSON.stringify({ compLeft: s0.compLeft, welcomeCenter: s0.welcomeCenter, sw: s0.sw, vw: s0.vw, sh: s0.sh }));
    await shot('history-desktop-dark');
    const chrome = await ev("(() => { const i=document.getElementById('historySearch'); const n=document.querySelector('#sidebarNewChat .history-new-ico'); return {search:!!i, placeholder:i?i.placeholder:'', clearHidden:document.getElementById('historySearchClear').hidden, newIco:!!n, hasFoot:!!document.getElementById('historyFoot'), footRules:[...document.styleSheets].reduce((acc, sh) => { try { return acc + [...sh.cssRules].filter(r => /\\.history-foot|\\.history-db-dot/.test(r.cssText)).length; } catch (e) { return acc; } }, 0)}; })()");
    check('desktop sidebar chrome: icon-tile New chat and inline search field, with no Postgres status footer in markup, CSS or text',
      chrome.search && chrome.placeholder === 'Search chats' && chrome.clearHidden === true && chrome.newIco && chrome.hasFoot === false && chrome.footRules === 0,
      JSON.stringify(chrome));

    // ── 1b. Inline search filters instantly, clear button resets, and no-results gets its own empty state ──
    await ev("(() => { const i=document.getElementById('historySearch'); i.value='photosynthesis'; i.dispatchEvent(new Event('input',{bubbles:true})); })()");
    await sleep(250);
    const searchFiltered = await ev("(() => ({ items:Array.from(document.querySelectorAll('.history-item')).map(e=>e.dataset.id), clearHidden:document.getElementById('historySearchClear').hidden, groups:Array.from(document.querySelectorAll('.history-group-title')).map(e=>e.textContent) }))()");
    await shot('history-search-filtered-dark');
    check('typing in Search chats filters conversations instantly by title/preview and reveals the clear button',
      searchFiltered.items.length === 1 && searchFiltered.items[0] === ID_B && searchFiltered.clearHidden === false && searchFiltered.groups.length >= 1,
      JSON.stringify(searchFiltered));
    await ev("(() => { const i=document.getElementById('historySearch'); i.value='zzzz-no-such-chat'; i.dispatchEvent(new Event('input',{bubbles:true})); })()");
    await waitFor("(() => { const c=document.querySelector('.history-empty-copy'); return !!c && /Try a different search/.test(c.textContent); })()", 4000);
    const noResults = await ev("(() => { const em=document.querySelector('.history-empty'); return {state:em?em.dataset.state:null, title:em?(em.querySelector('b')||{}).textContent:'', copy:em?(em.querySelector('.history-empty-copy')||{}).textContent:'', art:!!(em&&em.querySelector('.history-empty-art svg')), items:document.querySelectorAll('.history-item').length}; })()");
    await shot('history-search-empty-dark');
    check('a search with no matches shows the centered No chats found emblem state instead of an empty list',
      noResults.state === 'search' && noResults.title === 'No chats found' && /Try a different search/.test(noResults.copy) && noResults.art === true && noResults.items === 0,
      JSON.stringify(noResults));
    await ev("document.getElementById('historySearchClear').click()");
    await sleep(250);
    const cleared = await ev("(() => ({ count:document.querySelectorAll('.history-item').length, val:document.getElementById('historySearch').value, clearHidden:document.getElementById('historySearchClear').hidden, active:document.activeElement && document.activeElement.id }))()");
    check('the clear button empties search, restores every conversation and returns focus to the field',
      cleared.count >= 3 && cleared.val === '' && cleared.clearHidden === true && cleared.active === 'historySearch',
      JSON.stringify(cleared));

    // ── 1c. Empty history state: glass emblem, title + caption, vertically centered in the panel ──
    await ev("(() => { window.__savedHist = historySessions; historySessions = []; renderHistoryList(); })()");
    await sleep(200);
    const emptyState = await ev("(() => { const sc=document.getElementById('historyScroll').getBoundingClientRect(); const em=document.querySelector('.history-empty'); const er=em?em.getBoundingClientRect():null; const art=em?em.querySelector('.history-empty-art'):null; return {state:em?em.dataset.state:null, title:em?(em.querySelector('b')||{}).textContent:'', copy:em?(em.querySelector('.history-empty-copy')||{}).textContent:'', art:!!(art&&art.querySelector('svg')), centered: er ? Math.abs((er.top+er.bottom)/2 - (sc.top+sc.bottom)/2) <= 24 : false, gap: er ? Math.round((er.top+er.bottom)/2 - (sc.top+sc.bottom)/2) : null, scrollH:Math.round(sc.height), emptyH:er?Math.round(er.height):0}; })()");
    await shot('history-empty-dark');
    await ev("historySessions = window.__savedHist; renderHistoryList();");
    await sleep(120);
    check('empty history shows a centered glass emblem with No conversations yet and a short caption',
      emptyState.state === 'empty' && emptyState.art === true && emptyState.title === 'No conversations yet' && /Ask Zivo anything/.test(emptyState.copy) && emptyState.centered === true,
      JSON.stringify(emptyState));

    // ── 2. Open a history chat: bubbles, attachment chip, assistant text, saved quiz answer, diagram ──
    await ev("document.querySelector('.history-item[data-id=\"" + ID_A + "\"] .history-open').click()");
    const opened = await waitFor("document.querySelectorAll('#thread .msg').length === 4 && document.querySelectorAll('#thread .quiz').length === 1", 5000);
    await sleep(300);
    const s1 = await snap();
    check('clicking a chat loads its full transcript: two user bubbles, attachment chip, two replies, diagram and quiz',
      opened && s1.welcomeHidden === true && s1.userBubbles.length === 2 && s1.aiTexts.length === 2 &&
      s1.userBubbles[0].includes('Why does ice float on water?') && s1.userBubbles[1].includes('Show me with a picture') &&
      s1.files.length === 1 && s1.files[0] === 'density-notes.pdf' &&
      s1.aiTexts[0].startsWith('Ice floats because water expands') && s1.aiTexts[1] === 'Here is the density diagram.' &&
      s1.diagrams === 1 && s1.quizzes.length === 1 && s1.hash === '#chat=' + ID_A &&
      s1.activeId.length === 1 && s1.activeId[0] === ID_A && s1.titleText === 'Why does ice float on water?' && s1.scrollY > 0,
      JSON.stringify({ bubbles: s1.userBubbles.length, ai: s1.aiTexts.length, files: s1.files, diagrams: s1.diagrams, hash: s1.hash, active: s1.activeId, scrollY: s1.scrollY }));
    check('saved quiz answer renders answered from history (correct option, verdict, explanation, disabled options)',
      s1.quizzes[0].answered === true && s1.quizzes[0].chosen === '1' && s1.quizzes[0].correct === 1 && s1.quizzes[0].incorrect === 0 && s1.quizzes[0].disabled === true &&
      /Correct\./.test(s1.quizzes[0].feedback) && /open lattice/.test(s1.quizzes[0].feedback),
      JSON.stringify(s1.quizzes[0]));
    await shot('history-loaded-dark');

    // ── 3. Answering an unanswered quiz in a history chat persists to Postgres and survives reload ──
    await ev("document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-open').click()");
    await waitFor("!!document.querySelector('#thread .quiz') && document.querySelectorAll('#thread .msg').length === 2", 5000);
    const beforeAnswer = await apiDetail(ID_B);
    const bQuizBefore = beforeAnswer.body.messages.find(m => m.role === 'assistant').quiz_answer;
    await ev("document.querySelectorAll('#thread .quiz .quiz-option')[0].click()"); // wrong answer; correct is index 2
    const quizUi = await waitFor("document.querySelector('#thread .quiz').classList.contains('answered')", 2000);
    await sleep(450);
    const afterAnswer = await apiDetail(ID_B);
    const mB = afterAnswer.body.messages.find(m => m.role === 'assistant');
    const s2 = await snap();
    check('answering a history quiz saves the chosen option in Postgres via /api/quiz_answer',
      quizUi && bQuizBefore === null && mB.quiz_answer === 0 && s2.quizzes[0].answered === true && s2.quizzes[0].chosen === '0' && s2.quizzes[0].incorrect === 1 && s2.quizzes[0].correct === 1 && /Not quite\. The correct answer is C\./.test(s2.quizzes[0].feedback),
      JSON.stringify({ before: bQuizBefore, after: mB.quiz_answer, ui: s2.quizzes[0] }));
    await nav(ID_B, 'dark');
    await waitFor("document.querySelectorAll('#thread .msg').length === 2 && !!document.querySelector('#thread .quiz.answered')", 6000);
    const s2b = await snap();
    check('reloading the deep link (#chat=...) restores that chat with the saved wrong answer and sidebar selection',
      s2b.hash === '#chat=' + ID_B && s2b.activeId.length === 1 && s2b.activeId[0] === ID_B && s2b.titleText === 'Explain photosynthesis for a ten year old' &&
      s2b.quizzes.length === 1 && s2b.quizzes[0].answered === true && s2b.quizzes[0].chosen === '0' && s2b.quizzes[0].incorrect === 1 && s2b.userBubbles.length === 1 && s2b.aiTexts.length === 1,
      JSON.stringify({ hash: s2b.hash, active: s2b.activeId, quiz: s2b.quizzes[0], title: s2b.titleText }));

    // ── 4. Rename inline: Escape cancels, Enter saves through PATCH and survives reload ──
    await ev("document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-edit').click()");
    await waitFor("!!document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-rename')", 2000);
    await ev("(() => { const i=document.querySelector('.history-rename'); i.value='SHOULD NOT SAVE'; i.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); })()");
    await sleep(250);
    const afterEsc = await apiDetail(ID_B);
    const titleAfterEsc = await ev("(document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-title')||{}).textContent||''");
    check('Escape cancels an inline rename without touching Postgres', titleAfterEsc === 'Explain photosynthesis for a ten year old' && afterEsc.body.session.title === 'Explain photosynthesis for a ten year old',
      JSON.stringify({ ui: titleAfterEsc, db: afterEsc.body.session.title }));
    await ev("document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-edit').click()");
    await waitFor("!!document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-rename')", 2000);
    await ev("(() => { const i=document.querySelector('.history-rename'); i.value='Photosynthesis, simply explained'; i.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true})); })()");
    const renamed = await waitFor("(document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-title')||{}).textContent === 'Photosynthesis, simply explained'", 4000);
    await sleep(250);
    const afterRename = await apiDetail(ID_B);
    const s3 = await snap();
    check('Enter saves the new title via PATCH, updates sidebar + topbar title, and persists in Postgres',
      renamed && afterRename.body.session.title === 'Photosynthesis, simply explained' && s3.titleText === 'Photosynthesis, simply explained' && s3.activeId[0] === ID_B,
      JSON.stringify({ ui: s3.titleText, db: afterRename.body.session.title }));
    await nav(ID_B, 'dark');
    await waitFor("(document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-title')||{}).textContent === 'Photosynthesis, simply explained'", 6000);
    const titleReload = await ev("(document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-title')||{}).textContent||''");
    check('renamed title survives a reload and is no longer auto-overwritten', titleReload === 'Photosynthesis, simply explained', titleReload);

    // ── 5. Delete two-step confirm on a non-active chat removes it from Postgres + list ──
    await ev("(() => { const it=document.querySelector('.history-item[data-id=\"" + ID_C + "\"]'); it.querySelector('.history-del').click(); })()");
    await sleep(150);
    const confirmState = await ev("(() => { const it=document.querySelector('.history-item[data-id=\"" + ID_C + "\"]'); const d=it.querySelector('.history-del'); return {confirming:d.classList.contains('is-confirming'), text:d.textContent, itemClass:it.className}; })()");
    const stillThere = await apiDetail(ID_C);
    check('first delete click asks for confirmation inline (Delete?) and does not delete yet',
      confirmState.confirming === true && /Delete\?/.test(confirmState.text) && stillThere.status === 200,
      JSON.stringify({ confirm: confirmState, api: stillThere.status }));
    await ev("document.querySelector('.history-item[data-id=\"" + ID_C + "\"] .history-del').click()");
    const goneUi = await waitFor("!document.querySelector('.history-item[data-id=\"" + ID_C + "\"]')", 4000);
    await sleep(250);
    const goneApi = await apiDetail(ID_C);
    const s4 = await snap();
    check('second delete click removes the chat from Postgres and the sidebar list while the active chat stays open',
      goneUi && goneApi.status === 404 && s4.activeId[0] === ID_B && s4.hash === '#chat=' + ID_B && s4.userBubbles.length === 1,
      JSON.stringify({ goneUi, api: goneApi.status, active: s4.activeId, hash: s4.hash }));

    // ── 6. Delete the active chat: app resets to a fresh welcome/new chat ──
    await ev("(() => { const it=document.querySelector('.history-item[data-id=\"" + ID_B + "\"]'); it.querySelector('.history-del').click(); })()");
    await sleep(120);
    await ev("document.querySelector('.history-item[data-id=\"" + ID_B + "\"] .history-del').click()");
    const resetOnDelete = await waitFor("!document.querySelector('.history-item[data-id=\"" + ID_B + "\"]') && document.getElementById('thread').children.length === 0", 5000);
    await sleep(300);
    const s5 = await snap();
    check('deleting the active chat resets to a clean new chat (welcome, empty thread, no hash, no active item, title New chat)',
      resetOnDelete && (await apiDetail(ID_B)).status === 404 && s5.welcomeHidden === false && s5.threadChildren === 0 && s5.hash === '' &&
      s5.activeId.length === 0 && s5.titleText === 'New chat' && s5.state === 'idle' && s5.sw <= s5.vw + 1,
      JSON.stringify({ welcomeHidden: s5.welcomeHidden, thread: s5.threadChildren, hash: s5.hash, title: s5.titleText, items: s5.items.length }));

    // ── 7. New chat button (sidebar + topbar) opens a fresh session without reload; opening history still works ──
    await ev("document.querySelector('.history-item[data-id=\"" + ID_A + "\"] .history-open').click()");
    await waitFor("document.querySelectorAll('#thread .msg').length === 4", 5000);
    await ev("document.getElementById('sidebarNewChat').click()");
    const fresh = await waitFor("document.getElementById('thread').children.length === 0 && location.hash === ''", 3000);
    await sleep(200);
    const s6 = await snap();
    check('New chat clears the thread back to the welcome screen, drops the hash/active selection, and keeps the history list',
      fresh && s6.welcomeHidden === false && s6.threadChildren === 0 && s6.hash === '' && s6.activeId.length === 0 && s6.titleText === 'New chat' &&
      s6.state === 'idle' && await ev("document.getElementById('input').value === '' && getComputedStyle(document.getElementById('thread')).display === 'none'") &&
      s6.items.some(i => i.id === ID_A),
      JSON.stringify({ thread: s6.threadChildren, hash: s6.hash, active: s6.activeId, items: s6.items.filter(i => i.id.startsWith(RUN)).length }));
    await ev("document.getElementById('newChat').click()");
    await sleep(150);
    const s6b = await snap();
    check('topbar New chat also resets without a page reload', s6b.threadChildren === 0 && s6b.welcomeHidden === false && s6b.hash === '', JSON.stringify({ thread: s6b.threadChildren }));

    // ── 8. Collapse / expand persists across reload and restores full-width layout ──
    await ev("document.getElementById('sidebarCloseBtn').click()");
    await sleep(400);
    const s7 = await snap();
    check('collapsing the sidebar slides it away, restores full-width content, brand and history toggle',
      s7.sidebarCollapsed === true && s7.bodyMarginLeft === '0px' && s7.compLeft === 0 && s7.sidebarRect.r <= 1 && s7.toggleDisplay !== 'none' && s7.brandDisplay !== 'none' && s7.titleDisplay === 'none' &&
      (await ev("localStorage.getItem('zivo-sidebar-collapsed') === '1'")),
      JSON.stringify({ collapsed: s7.sidebarCollapsed, margin: s7.bodyMarginLeft, compLeft: s7.compLeft, sideR: s7.sidebarRect.r, toggle: s7.toggleDisplay, brand: s7.brandDisplay }));
    await nav('');
    const s7b = await snap();
    check('collapsed state persists across reload; the topbar history toggle re-expands the sidebar',
      s7b.sidebarCollapsed === true && s7b.bodyMarginLeft === '0px' && s7b.toggleDisplay !== 'none',
      JSON.stringify({ collapsed: s7b.sidebarCollapsed, margin: s7b.bodyMarginLeft, toggle: s7b.toggleDisplay }));
    await ev("document.getElementById('historyToggle').click()");
    await sleep(400);
    const s7c = await snap();
    check('re-expanding restores the 272px sidebar, title bar and persisted state',
      s7c.sidebarCollapsed === false && s7c.bodyMarginLeft === '272px' && s7c.compLeft === 272 && s7c.toggleDisplay === 'none' && s7c.titleDisplay === 'block' &&
      (await ev("localStorage.getItem('zivo-sidebar-collapsed') === '0'")),
      JSON.stringify({ collapsed: s7c.sidebarCollapsed, margin: s7c.bodyMarginLeft, title: s7c.titleText }));

    // ── 9. Light theme loaded chat deep link + materials ──
    await nav(ID_A, 'light');
    await waitFor("document.querySelectorAll('#thread .msg').length === 4 && !!document.querySelector('#thread .quiz.answered')", 6000);
    const s8 = await snap();
    check('light theme: deep link loads the chat with paper sidebar material, active highlight and saved quiz/diagram',
      s8.theme === 'light' && s8.sidebarBg === 'rgb(246, 246, 243)' && s8.activeId[0] === ID_A && s8.hash === '#chat=' + ID_A &&
      s8.userBubbles.length === 2 && s8.aiTexts.length === 2 && s8.diagrams === 1 && s8.quizzes.length === 1 && s8.quizzes[0].answered === true && s8.quizzes[0].chosen === '1' &&
      s8.hasFoot === false && s8.sw <= s8.vw + 1,
      JSON.stringify({ theme: s8.theme, bg: s8.sidebarBg, active: s8.activeId, quiz: s8.quizzes[0], diagrams: s8.diagrams }));
    await shot('history-loaded-light');

    // ── 10. Offline/error state in the sidebar (simulated 503 from /api/sessions) ──
    await ev("window.__realFetchSessions = window.fetch; window.__savedHist = historySessions; window.fetch = function(url, opts){ if (String(url) === '/api/sessions') return Promise.resolve(new Response(JSON.stringify({ok:false,error:'History database unavailable'}), {status:503, headers:{'Content-Type':'application/json'}})); return window.__realFetchSessions.apply(this, arguments); }; historySessions = []; loadHistorySessions();");
    await waitFor("!!document.querySelector('.history-empty[data-state=\"offline\"]')", 3000);
    const s9 = await snap();
    const offlineArt = await ev("(() => { const em=document.querySelector('.history-empty[data-state=\"offline\"]'); return {state:em?em.dataset.state:null, title:em?(em.querySelector('b')||{}).textContent:'', copy:em?(em.querySelector('.history-empty-copy')||{}).textContent:'', art:!!(em&&em.querySelector('.history-empty-art.is-offline svg'))}; })()");
    await ev("window.fetch = window.__realFetchSessions; loadHistorySessions();");
    await waitFor("(() => { const em=document.querySelector('.history-empty[data-state=\"offline\"]'); return !em && document.querySelectorAll('.history-item').length >= 2; })()", 4000);
    const s9b = await snap();
    check('Postgres failure shows the History unavailable empty state (still no footer) and recovers when reachable',
      s9.hasFoot === false && offlineArt.state === 'offline' && offlineArt.title === 'History unavailable' && /Postgres is not reachable/.test(offlineArt.copy) && offlineArt.art === true && !/History saved|Postgres unavailable/.test(s9.listText) &&
      s9b.hasFoot === false && s9b.items.some(i => i.id === ID_A) && !/History unavailable/.test(s9b.listText),
      JSON.stringify({ offline: offlineArt, online: { hasFoot: s9b.hasFoot, items: s9b.items.length } }));

    // ── 11. Mobile drawer: hidden by default, opens from topbar, backdrop + Escape close, selecting a chat closes ──
    await viewport(390, 844, 2, true);
    await nav('', 'light');
    await waitFor("document.querySelectorAll('.history-item').length >= 2", 5000);
    const m0 = await snap();
    check('mobile: sidebar is off-canvas, content is full width, topbar shows history toggle + brand without overflow',
      m0.drawerOpen === false && m0.bodyMarginLeft === '0px' && m0.compLeft === 0 && m0.sidebarRect.r <= 1 && m0.toggleDisplay !== 'none' && m0.brandDisplay !== 'none' &&
      m0.toggleExpanded === 'false' && m0.sw <= m0.vw + 1 && m0.welcomeHidden === false,
      JSON.stringify({ sideRect: m0.sidebarRect, margin: m0.bodyMarginLeft, toggle: m0.toggleDisplay, brand: m0.brandDisplay, sw: m0.sw, vw: m0.vw }));
    await ev("document.getElementById('historyToggle').click()");
    await sleep(380);
    const m1 = await snap();
    check('mobile drawer slides in with backdrop, expanded toggle and grouped history list',
      m1.drawerOpen === true && m1.sidebarRect.l === 0 && m1.sidebarRect.w >= 290 && m1.backdropOpacity === '1' && m1.backdropPointer === 'auto' &&
      m1.toggleExpanded === 'true' && m1.items.length >= 1 && m1.sidebarRect.r <= m1.vw,
      JSON.stringify({ rect: m1.sidebarRect, backdrop: m1.backdropOpacity, expanded: m1.toggleExpanded }));
    await shot('history-mobile-drawer');
    await ev("document.getElementById('historyBackdrop').click()");
    await sleep(350);
    const m2 = await snap();
    check('tapping the backdrop closes the mobile drawer', m2.drawerOpen === false && m2.toggleExpanded === 'false', JSON.stringify({ open: m2.drawerOpen }));
    await ev("document.getElementById('historyToggle').click()"); await sleep(300);
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))");
    await sleep(350);
    const m3 = await snap();
    check('Escape closes the mobile drawer', m3.drawerOpen === false && m3.toggleExpanded === 'false', JSON.stringify({ open: m3.drawerOpen }));
    await ev("document.getElementById('historyToggle').click()"); await sleep(300);
    await ev("document.querySelector('.history-item[data-id=\"" + ID_A + "\"] .history-open').click()");
    const mobileLoaded = await waitFor("document.querySelectorAll('#thread .msg').length === 4 && !document.body.classList.contains('sidebar-drawer-open')", 5000);
    await sleep(300);
    const m4 = await snap();
    check('selecting a chat in the mobile drawer loads it, closes the drawer, updates hash + title, no horizontal overflow',
      mobileLoaded && m4.drawerOpen === false && m4.hash === '#chat=' + ID_A && m4.activeId[0] === ID_A && m4.titleText === 'Why does ice float on water?' &&
      m4.userBubbles.length === 2 && m4.aiTexts.length === 2 && m4.diagrams === 1 && m4.quizzes.length === 1 && m4.sw <= m4.vw + 1,
      JSON.stringify({ hash: m4.hash, active: m4.activeId, bubbles: m4.userBubbles.length, sw: m4.sw, vw: m4.vw, title: m4.titleText }));
    await shot('history-loaded-light-mobile');

    // ── 12. Light theme empty sidebar: pearl glass emblem + calm copy (the everyday empty surface) ──
    await viewport(1440, 900, 1, false);
    await nav('', 'light');
    await waitFor("document.querySelectorAll('.history-item').length >= 1", 5000);
    await ev("(() => { window.__savedHist2 = historySessions; historySessions = []; renderHistoryList(); })()");
    await sleep(200);
    const lightEmpty = await ev("(() => { const em=document.querySelector('.history-empty'); const art=em?em.querySelector('.history-empty-art'):null; const side=document.getElementById('historySidebar'); const inp=document.getElementById('historySearch'); return {state:em?em.dataset.state:null, title:em?(em.querySelector('b')||{}).textContent:'', copy:em?(em.querySelector('.history-empty-copy')||{}).textContent:'', artBorder:art?getComputedStyle(art).borderTopColor:'', searchVisible:!!inp && inp.getBoundingClientRect().width > 100, sidebarBg:getComputedStyle(side).backgroundColor}; })()");
    await shot('history-empty-light');
    await ev("historySessions = window.__savedHist2; renderHistoryList();");
    check('light theme empty sidebar: pearl glass emblem, centered copy, search field and paper sidebar material',
      lightEmpty.state === 'empty' && lightEmpty.title === 'No conversations yet' && /Ask Zivo anything/.test(lightEmpty.copy) && lightEmpty.searchVisible === true && lightEmpty.sidebarBg === 'rgb(246, 246, 243)',
      JSON.stringify(lightEmpty));

    check('no uncaught page exceptions', errors.length === 0, errors.join(' | ').slice(0, 400));
    check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    finish(fail ? 1 : 0);
  } catch (e) {
    console.error('QA FATAL', e);
    finish(2);
  }
})();
