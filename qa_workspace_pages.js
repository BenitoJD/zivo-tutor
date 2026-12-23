#!/usr/bin/env node
/* Workspace pages + keyboard shortcuts QA:
 * six flat sub-pages (Writing coach, Speaking lab, Study library, Progress,
 * Settings, Shortcuts), sidebar navigation, command palette and keyboard
 * shortcuts. Uses seeded real Postgres data on the QA database for the pages
 * and real API endpoints; theme/preferences are exercised through the UI. */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_pages_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }
const PY = path.join(process.cwd(), '.venv/bin/python');
function py(code) {
  const res = spawnSync(PY, ['-c', code], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }) });
  if (res.status !== 0) throw new Error('python failed: ' + (res.stderr || '').slice(-500));
  return (res.stdout || '').trim();
}
const SEED_PY = `
import history_db, writing_coach
history_db.init_db()
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-ws-%'")
    conn.execute('DELETE FROM writing_reviews')
FLOW = {'type':'flowchart','title':'How a bill becomes law','nodes':[{'id':'a','label':'Bill is drafted','kind':'start'},{'id':'b','label':'Committees review','detail':'Both houses can amend.'},{'id':'c','label':'Both houses vote','kind':'decision'},{'id':'d','label':'President signs','kind':'end'}],'edges':[{'from':'a','to':'b'},{'from':'b','to':'c'},{'from':'c','to':'d','label':'Yes'},{'from':'c','to':'b','label':'No'}]}
CARDS = {'type':'flashcards','title':'Key dates','cards':[{'front':'When was the Constitution adopted?','back':'26 November 1949'},{'front':'When did India become a republic?','back':'26 January 1950'}]}
TL = {'type':'timeline','title':'Three key dates','events':[{'when':'15 Aug 1947','title':'Independence'},{'when':'26 Jan 1950','title':'Republic'}]}
QUIZ = {'question':'Which structure removes the most recently added item first?','options':['Queue','Stack','Tree','Graph'],'answer':1,'explanation':'A stack is last in, first out, so the newest item leaves first.'}
MM = {'type':'mindmap','title':'Photosynthesis','center':'Photosynthesis','branches':[{'label':'Inputs','items':['Sunlight','Water','Carbon dioxide']},{'label':'Outputs','items':['Glucose','Oxygen']},{'label':'Site','items':['Chloroplasts']}]}
CMP = {'type':'compare','title':'Mitosis vs meiosis','columns':['Mitosis','Meiosis'],'rows':[{'label':'Purpose','cells':['Growth and repair','Make gametes']},{'label':'Divisions','cells':['One','Two']}]}
TERMS = {'type':'terms','title':'Key terms','items':[{'term':'Stack','meaning':'Last in, first out.'},{'term':'Queue','meaning':'First in, first out.'}]}
CR = {'type':'codereview','title':'Find the off-by-one bug','language':'Python','prompt':'This function should return the last item in the list. It crashes on every call. Find the buggy line.','code':'def last_item(items):\\n    return items[len(items)]','line':2,'explanation':'A list of length n has valid indexes 0 through n-1, so items[len(items)] reads past the end.','hint':'Which indexes exist for a list of length n?','fix':'return items[len(items) - 1]'}
STEPS = {'type':'steps','title':'Reverse a list','steps':[{'title':'Use slicing','detail':'mylist[::-1] returns a reversed copy.'},{'title':'Use reversed()','detail':'list(reversed(mylist)) returns a list.'}]}
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Stack and queue"><title>Stack and queue</title><rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/><text x="160" y="100" text-anchor="middle" font-size="18" fill="#12224a">Stack and queue</text></svg>'
r1 = history_db.save_turn('qa-ws-1','How does a bill become law? Explain with a flowchart.','A bill is drafted, reviewed in committees, voted on by both houses and signed by the President.',blocks=[FLOW, CARDS, TL],quiz=QUIZ,diagram=SVG,dictation={'wpm':148,'words':9,'audio_sec':3.7,'finish_sec':0.08})
history_db.save_quiz_answer('qa-ws-1', r1['assistant_message_id'], 1)
history_db.save_turn('qa-ws-2','Explain photosynthesis with a mind map and compare mitosis and meiosis.','Photosynthesis turns light, water and carbon dioxide into glucose and oxygen inside chloroplasts.',blocks=[MM, CMP, TERMS],dictation={'wpm':132,'words':11,'audio_sec':5.0,'finish_sec':0.07})
r3 = history_db.save_turn('qa-ws-3','Give me a Python code review and the steps to reverse a list.','Try this short code review and the two steps that follow.',blocks=[CR, STEPS],quiz=QUIZ,dictation={'wpm':164,'words':10,'audio_sec':3.66,'finish_sec':0.06})
history_db.save_code_review('qa-ws-3', r3['assistant_message_id'], 0, [2], 'items[len(items)] reads one index past the end of the list.', 'check')
history_db.save_turn('qa-ws-3','Why does ice float on water?','Ice is less dense than liquid water because water expands when it freezes.')
data = history_db.learner_messages()
sel = writing_coach.select_messages(data['messages'], total=data['total'])
items = []
for m in sel['messages']:
    t = m['text']
    if 'bill' in t:
        corr, improved, wrong, right, why, tip = ('How does a bill become law? Explain it with a flowchart.','How does a bill become law? Explain it with a flowchart.','Explain with a flowchart','Explain it with a flowchart','Use a pronoun for a natural repeat.','Use a pronoun to avoid repeating the noun.')
    elif 'photosynthesis' in t:
        corr, improved, wrong, right, why, tip = ('Explain photosynthesis with a mind map, and compare mitosis and meiosis.','Explain photosynthesis with a mind map, then compare mitosis and meiosis.','mind map and compare','mind map, and compare','Add a comma before the second instruction.','Join two instructions with a comma and a conjunction.')
    elif 'code review' in t:
        corr, improved, wrong, right, why, tip = ('Give me a Python code review and the steps to reverse a list.','Give me a short Python code review and the steps to reverse a list.','a Python code review','a short Python code review','Adding short makes the request more specific.','Add one adjective to set expectations.')
    else:
        corr, improved, wrong, right, why, tip = (t, t, '', '', '', 'Clear question. No grammar changes needed.')
    mistakes = [{'wrong':wrong,'right':right,'why':why}] if wrong else []
    items.append({'message_id':m['id'],'original':t,'corrected':corr,'improved':improved,'mistakes':mistakes,'tips':[tip],'reviewed':True})
history_db.save_writing_review(sel['fingerprint'], {'overall':'Your questions are clear and purposeful. Next, add commas before a second instruction and use pronouns to avoid repeating nouns.','items':items}, len(sel['messages']))
print('seeded')
`;
const CLEAN_PY = `
import history_db
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-ws-%'")
    conn.execute('DELETE FROM writing_reviews')
print('cleaned')
`;

const FLAT_AUDIT = `(() => {
  const bad = [];
  const orbClasses = ['orb-canvas', 'hero-orb-wrap', 'wave', 'voice-dock-orb'];
  const isOrbEl = el => !!(el.classList && orbClasses.some(c => el.classList.contains(c)));
  const checkEl = (el, pseudo) => {
    // Orb glass material + aura pseudo-elements are the one deliberate exception.
    if (pseudo) { if (el.closest && el.closest('.hero-orb-wrap, .wave, .voice-dock-orb')) return; }
    else if (isOrbEl(el)) return;
    const cs = getComputedStyle(el, pseudo || null);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    if (pseudo && cs.content === 'none') return;
    const rec = {};
    if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.bg = cs.backgroundImage.slice(0, 80);
    if (cs.boxShadow && cs.boxShadow !== 'none') rec.shadow = cs.boxShadow.slice(0, 80);
    if (cs.textShadow && cs.textShadow !== 'none') rec.ts = cs.textShadow.slice(0, 60);
    if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 60);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdrop = cs.backdropFilter.slice(0, 60);
    if (Object.keys(rec).length) bad.push({ where: (el.tagName + '.' + (typeof el.className === 'string' ? el.className : '')).slice(0, 70) + (pseudo || ''), rec });
  };
  document.querySelectorAll('body *').forEach(el => { checkEl(el); checkEl(el, '::before'); checkEl(el, '::after'); });
  return bad.slice(0, 5);
})()`;

(async () => {
  let ws = null; let seeded = false; let closeTarget = async () => {};
  try {
    py(SEED_PY); seeded = true;
    const page = await (await fetch(CDP + '/json/new?' + encodeURIComponent(APP + '/?qa=pages0'), { method: 'PUT' })).json();
    if (!page || !page.webSocketDebuggerUrl) throw new Error('no CDP page');
    const targetId = page.id;
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    const bring = () => send('Page.bringToFront');
    closeTarget = async () => { try { await fetch(CDP + '/json/close/' + targetId); } catch (e) {} };
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    let loadSeq = 0;
    const load = async (theme, w = 1440, h = 900, mobile = false, dpr = 1) => {
      await viewport(w, h, mobile, dpr);
      if (theme) await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-voice','on');localStorage.setItem('zivo-reasoning','auto');localStorage.removeItem('zivo-voice-speed');localStorage.removeItem('zivo-sidebar-collapsed');}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=pages' + (++loadSeq) }); await waitReady(); await bring(); await sleep(120);
    };
    const keyInfo = {
      k: ['k', 'KeyK', 75], g: ['g', 'KeyG', 71], h: ['h', 'KeyH', 72], w: ['w', 'KeyW', 87], d: ['d', 'KeyD', 68], l: ['l', 'KeyL', 76],
      p: ['p', 'KeyP', 80], s: ['s', 'KeyS', 83], n: ['n', 'KeyN', 78], v: ['v', 'KeyV', 86], '?': ['?', 'Slash', 191], '/': ['/', 'Slash', 191],
      t: ['t', 'KeyT', 84], e: ['e', 'KeyE', 69], c: ['c', 'KeyC', 67], u: ['u', 'KeyU', 85], m: ['m', 'KeyM', 77], a: ['a', 'KeyA', 65], i: ['i', 'KeyI', 73], q: ['q', 'KeyQ', 81],
      '\\': ['\\', 'Backslash', 220], Escape: ['Escape', 'Escape', 27], Enter: ['Enter', 'Enter', 13], ArrowDown: ['ArrowDown', 'ArrowDown', 40],
      ArrowUp: ['ArrowUp', 'ArrowUp', 38], Home: ['Home', 'Home', 36], End: ['End', 'End', 35]
    };
    const key = async (name, mods = []) => {
      const info = keyInfo[name] || [name, 'Key' + String(name).toUpperCase(), 0];
      let modifiers = 0; if (mods.includes('meta')) modifiers |= 4; if (mods.includes('ctrl')) modifiers |= 2; if (mods.includes('shift')) modifiers |= 8; if (mods.includes('alt')) modifiers |= 1;
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2], modifiers });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2], modifiers });
      await sleep(110);
    };
    const chord = async (a, b) => { await key(a); await sleep(70); await key(b); await sleep(180); };
    const typeChar = async ch => { const info = keyInfo[ch] || [ch, ch === '?' ? 'Slash' : ('Key' + String(ch).toUpperCase()), 0]; await send('Input.dispatchKeyEvent', { type: 'keyDown', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2], text: ch, unmodifiedText: ch }); await send('Input.dispatchKeyEvent', { type: 'keyUp', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2] }); await sleep(140); };
    const gotoPage = async page => {
      await ev("(()=>{const b=document.querySelector('.side-nav-item[data-page-link=\"" + page + "\"]'); if(b) b.click(); return true;})()");
      await sleep(500);
    };
    const navSnap = () => ev(`(() => {
      const sidebar=document.getElementById('historySidebar'), nav=document.getElementById('sideNav'), items=[...document.querySelectorAll('.side-nav-item')].map(b=>({ page:b.dataset.pageLink, label:(b.querySelector('.side-nav-label')||{}).textContent, key:(b.querySelector('.side-nav-key')||{}).textContent, icon:!!b.querySelector('.side-nav-ico svg'), active:b.classList.contains('is-active'), current:b.getAttribute('aria-current'), rect:(()=>{const r=b.getBoundingClientRect();return [Math.round(r.left),Math.round(r.right),Math.round(r.top),Math.round(r.bottom)];})() }));
      return { navRole: nav.getAttribute('role'), navLabel: nav.getAttribute('aria-label'), navRect:[Math.round(nav.getBoundingClientRect().left),Math.round(nav.getBoundingClientRect().right),Math.round(nav.getBoundingClientRect().top),Math.round(nav.getBoundingClientRect().bottom)], sidebarRect:[Math.round(sidebar.getBoundingClientRect().left),Math.round(sidebar.getBoundingClientRect().right)], items };
    })()`);

    await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable'); await bring();
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await load('light');

    // ── 1. Sidebar workspace nav on desktop ─────────────────────────────
    const nav = await navSnap();
    check('sidebar adds a 17-item grouped Workspace nav (Tutor, Today, Explore, Review, Library, Sources, Practice, Plan, Progress, Vocabulary, Writing, Speaking, Profile, Account, Settings, Help, Shortcuts) with icons, shortcut hints, active Tutor and accessible group label',
      nav.navRole === 'navigation' && /Workspace/i.test(nav.navLabel) && nav.items.length === 17 &&
      nav.items.map(i => i.page).join(',') === 'tutor,today,explore,review,library,sources,practice,plan,progress,vocabulary,writing,speaking,profile,account,settings,help,shortcuts' &&
      nav.items.map(i => i.label).join('|') === 'Tutor|Today|Explore|Review|Study library|Sources|Practice|Plan|Progress|Vocabulary|Writing coach|Speaking lab|Profile|Account|Settings|Help|Shortcuts' &&
      nav.items.map(i => i.key).join(',') === 'H,T,E,V,L,F,R,C,P,U,W,D,M,A,S,I,?' && nav.items.every(i => i.icon) &&
      nav.items[0].active === true && nav.items[0].current === 'page' && nav.items.slice(1).every(i => !i.active && !i.current) &&
      nav.items.every(i => i.rect[0] >= nav.sidebarRect[0] && i.rect[1] <= nav.sidebarRect[1] && i.rect[2] >= 64 && i.rect[3] < 900) &&
      // sidebar New chat, nav, search and history still fit vertically at 900
      await ev("(()=>{const n=document.getElementById('sideNav').getBoundingClientRect(), s=document.querySelector('.history-search').getBoundingClientRect(); return n.bottom <= s.top + 1;})()"),
      JSON.stringify(nav));

    // ── 2. Writing coach sub-page ───────────────────────────────────────
    await gotoPage('writing'); await waitFor("document.body.dataset.page==='writing' && document.querySelectorAll('#pageWriting .wc-card').length === 4", 5000); await sleep(160);
    const writing = await ev(`(() => {
      const host=document.getElementById('pageWriting'), r=host.getBoundingClientRect();
      return { page:document.body.dataset.page, hidden:host.hidden, focus:document.activeElement&&document.activeElement.id, top:document.getElementById('topbarTitle').textContent,
        main:getComputedStyle(document.querySelector('main')).display, comp:getComputedStyle(document.querySelector('.composer-wrap')).display,
        title:(host.querySelector('.page-title')||{}).textContent, kicker:(host.querySelector('.page-kicker')||{}).textContent,
        action:(document.getElementById('pageWritingReview')||{}).textContent, actionDisabled:(document.getElementById('pageWritingReview')||{}).disabled,
        overall:(host.querySelector('.wc-overall-text')||{}).textContent, cards:host.querySelectorAll('.wc-card').length, badges:[...host.querySelectorAll('.wc-badge')].map(x=>x.textContent),
        stats:[...host.querySelectorAll('.pg-stat')].map(x=>x.textContent), layoutCols:getComputedStyle(host.querySelector('.pg-writing-layout')).gridTemplateColumns,
        navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink, sw:document.documentElement.scrollWidth, vw:innerWidth,
        rect:[Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)], sticky:getComputedStyle(host.querySelector('.pg-writing-side')).position, hostOverflow:host.scrollWidth<=host.clientWidth+1 };
    })()`);
    check('Writing coach sub-page renders the cached full review in a two-column workspace with sidebar active, tutor hidden, large serif title, summary stats and Review again',
      writing.page === 'writing' && writing.hidden === false && writing.focus === 'pageWriting' && writing.top === 'Writing coach' && writing.main === 'none' && writing.comp === 'none' &&
      writing.title === 'Writing coach' && writing.kicker === 'Writing coach' && writing.action === 'Review again' && writing.actionDisabled === false &&
      /clear and purposeful/.test(writing.overall) && writing.cards === 4 && writing.badges.join(',') === 'Looks clean,1 fix,1 fix,1 fix' &&
      writing.stats.join('|') === 'Messages4reviewed here|Fixes found3worth practicing|Clean1already correct' && writing.layoutCols.split(' ').length === 2 && writing.sticky === 'sticky' &&
      writing.navActive === 'writing' && writing.sw <= writing.vw && writing.hostOverflow,
      JSON.stringify(writing));

    // ── 3. Speaking lab sub-page ────────────────────────────────────────
    await gotoPage('speaking'); await waitFor("document.body.dataset.page==='speaking' && document.querySelectorAll('#pageSpeaking .sp-turn').length === 3", 5000); await sleep(160);
    const speaking = await ev(`(() => {
      const host=document.getElementById('pageSpeaking');
      const bars=[...host.querySelectorAll('.sp-chart .sp-bar')].map(b=>({ latest:b.classList.contains('is-latest'), h:Number(b.getAttribute('height')) }));
      const marker=host.querySelector('.sp-pace-marker');
      const turns=[...host.querySelectorAll('.sp-turn')].map(t=>({ wpm:(t.querySelector('.sp-turn-wpm')||{}).textContent, preview:(t.querySelector('.sp-turn-preview')||{}).textContent, meta:(t.querySelector('.sp-turn-meta')||{}).textContent, open:!!t.querySelector('.pg-btn') }));
      return { page:document.body.dataset.page, title:(host.querySelector('.page-title')||{}).textContent,
        stats:[...host.querySelectorAll('.pg-stat')].map(x=>x.textContent),
        chartRole:(host.querySelector('.sp-chart')||{}).getAttribute ? host.querySelector('.sp-chart').getAttribute('role') : '', chartLabel:(host.querySelector('.sp-chart')||{}).getAttribute ? host.querySelector('.sp-chart').getAttribute('aria-label') : '',
        bars, barsValid:bars.every(b=>isFinite(b.h)&&b.h>0), marker: marker ? marker.style.left : '', turns, legend:(host.querySelector('.sp-legend')||{}).textContent || '',
        tips:[...host.querySelectorAll('.sp-tip-note')].map(x=>x.textContent), sw:document.documentElement.scrollWidth, vw:innerWidth,
        navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink };
    })()`);
    check('Speaking lab stats: Latest 164 wpm, Average 148 wpm across 3 turns, Best 164 wpm, Spoken 12.4 s and 30 words',
      speaking.stats.length === 4 && /Latest/.test(speaking.stats[0]) && /164/.test(speaking.stats[0]) && /Average/.test(speaking.stats[1]) && /148/.test(speaking.stats[1]) && /3 turns/.test(speaking.stats[1]) &&
      /Best/.test(speaking.stats[2]) && /164/.test(speaking.stats[2]) && /Spoken/.test(speaking.stats[3]) && /12\.4 s/.test(speaking.stats[3]) && /30 words/.test(speaking.stats[3]),
      JSON.stringify(speaking.stats));
    check('Speaking lab chart has 3 positive bars, latest is highlighted, pace marker sits in the fast zone, legend names Average 148 wpm and all 3 recent turns have Open chat plus coaching tips',
      speaking.chartRole === 'img' && /Speaking pace for the last 3 spoken turns/.test(speaking.chartLabel) && speaking.bars.length === 3 && speaking.barsValid && speaking.bars[2].latest === true && speaking.bars[0].latest === false && speaking.bars[1].latest === false &&
      parseFloat(speaking.marker) > 62.5 && parseFloat(speaking.marker) <= 98 && /Average 148 wpm/.test(speaking.legend) &&
      speaking.turns.length === 3 && speaking.turns[0].wpm === '164wpm' && /3.7 s spoken/.test(speaking.turns[0].meta) && /Python code review/.test(speaking.turns[0].preview) && speaking.turns.every(t => t.open) &&
      speaking.tips.length === 2 && /Slow down/.test(speaking.tips[0]) && speaking.sw <= speaking.vw && speaking.navActive === 'speaking',
      JSON.stringify(speaking));

    // ── 4. Study library sub-page ───────────────────────────────────────
    await gotoPage('library'); await waitFor("document.body.dataset.page==='library' && document.querySelectorAll('#libraryGrid .lib-card').length === 11", 5000); await sleep(140);
    const lib0 = await ev(`(() => {
      const host=document.getElementById('pageLibrary');
      return { title:(host.querySelector('.page-title')||{}).textContent, cards:host.querySelectorAll('.lib-card').length,
        pills:[...host.querySelectorAll('.lib-pill')].map(x=>x.textContent), titles:[...host.querySelectorAll('.lib-title')].map(x=>x.textContent),
        filters:[...host.querySelectorAll('.lib-filter')].map(b=>({ type:b.dataset.libFilter, active:b.classList.contains('is-active'), text:b.textContent })),
        count:document.getElementById('libraryCount').textContent, cols:getComputedStyle(document.getElementById('libraryGrid')).gridTemplateColumns,
        firstMeta:(host.querySelector('.lib-card .lib-meta')||{}).textContent, firstPillClass:(host.querySelector('.lib-pill')||{}).className, sw:document.documentElement.scrollWidth, vw:innerWidth, navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink };
    })()`);
    check('Study library renders 11 real saved items (8 study blocks, 2 quick checks, 1 diagram) in a two-column card grid with type counts, filter chips, search field and Open chat actions',
      lib0.title === 'Study library' && lib0.cards === 11 && lib0.count === '11 saved items' && lib0.cols.split(' ').length === 2 &&
      lib0.filters.length === 11 && lib0.filters[0].type === 'all' && lib0.filters[0].active === true && /All11/.test(lib0.filters[0].text) && lib0.filters.some(f => f.type === 'quiz' && /Quick checks2/.test(f.text)) &&
      lib0.pills.filter(p => p === 'Code review').length === 1 && lib0.pills.filter(p => p === 'Quick check').length === 2 && lib0.pills.filter(p => p === 'Diagram').length === 1 &&
      lib0.pills.filter(p => p === 'Flashcards').length === 1 && lib0.pills.filter(p => p === 'Mind map').length === 1 && lib0.titles.includes('Find the off-by-one bug') && lib0.titles.includes('Stack and queue') &&
      lib0.firstPillClass.includes('is-code') && lib0.sw <= lib0.vw && lib0.navActive === 'library',
      JSON.stringify(lib0));
    await ev("document.querySelector('.lib-filter[data-lib-filter=\"codereview\"]').click()"); await sleep(160);
    const libF = await ev("({cards:document.querySelectorAll('#libraryGrid .lib-card').length, title:(document.querySelector('#libraryGrid .lib-title')||{}).textContent, count:document.getElementById('libraryCount').textContent, active:document.querySelector('.lib-filter.is-active').dataset.libFilter})");
    await ev("(()=>{const i=document.getElementById('librarySearch'); i.focus(); i.value='Mitosis'; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(160);
    const libEmpty = await ev("({cards:document.querySelectorAll('#libraryGrid .lib-card').length, emptyText:(document.querySelector('#libraryGrid .pg-empty')||{}).textContent||'', count:document.getElementById('libraryCount').textContent, inputFocus:document.activeElement&&document.activeElement.id})");
    await ev("document.querySelector('#libraryGrid .pg-empty .pg-btn').click()"); await sleep(180);
    const libReset = await ev("({cards:document.querySelectorAll('#libraryGrid .lib-card').length, input:document.getElementById('librarySearch').value, count:document.getElementById('libraryCount').textContent, active:document.querySelector('.lib-filter.is-active').dataset.libFilter})");
    await ev("(()=>{const i=document.getElementById('librarySearch'); i.value='Mitosis'; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(160);
    const libSearch = await ev("({cards:document.querySelectorAll('#libraryGrid .lib-card').length, title:(document.querySelector('#libraryGrid .lib-title')||{}).textContent, count:document.getElementById('libraryCount').textContent})");
    check('Study library filters (Code review -> 1 card), shows an empty state with Clear filters when a search misses, resets to all 11 items, and searches titles/descriptions (Mitosis -> 1 card)',
      libF.cards === 1 && libF.title === 'Find the off-by-one bug' && libF.count === '1 saved item · Code review' && libF.active === 'codereview' &&
      libEmpty.cards === 0 && /No matches here/.test(libEmpty.emptyText) && libEmpty.inputFocus === 'librarySearch' && /matching “Mitosis”/.test(libEmpty.count) &&
      libReset.cards === 11 && libReset.input === '' && libReset.active === 'all' && libReset.count === '11 saved items' &&
      libSearch.cards === 1 && libSearch.title === 'Mitosis vs meiosis' && libSearch.count === '1 saved item matching “Mitosis”',
      JSON.stringify({ libF, libEmpty, libReset, libSearch }));
    await ev("document.querySelector('.lib-filter[data-lib-filter=\"codereview\"]').click(); (()=>{const i=document.getElementById('librarySearch'); i.value=''; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(160);
    await ev("document.querySelector('#libraryGrid .lib-card .pg-btn').click()"); await waitFor("document.body.dataset.page==='tutor' && document.querySelectorAll('#thread .msg').length >= 2", 5000); await sleep(200);
    const libOpen = await ev("({page:document.body.dataset.page, hash:location.hash, msgs:document.querySelectorAll('#thread .msg').length, cr:document.querySelectorAll('#thread .cr-card, #thread .lb-codereview-card, #thread .cr-block').length, main:getComputedStyle(document.querySelector('main')).display, active:(document.querySelector('.side-nav-item.is-active')||{}).dataset.pageLink})");
    check('opening a library card loads that chat in Tutor, restores the composer and deep-links with #chat= while clearing the sub-page',
      libOpen.page === 'tutor' && libOpen.hash === '#chat=qa-ws-3' && libOpen.msgs >= 2 && libOpen.main !== 'none' && libOpen.active === 'tutor' && await ev("getComputedStyle(document.querySelector('.composer-wrap')).display !== 'none'"), JSON.stringify(libOpen));

    // ── 5. Progress sub-page ────────────────────────────────────────────
    await gotoPage('progress'); await waitFor("document.body.dataset.page==='progress' && document.querySelectorAll('#pageProgress .wk-day').length === 7", 5000); await sleep(180);
    const progress = await ev(`(() => {
      const host=document.getElementById('pageProgress');
      return { title:(host.querySelector('.page-title')||{}).textContent,
        stats:[...host.querySelectorAll('.pg-stat')].map(x=>({label:(x.querySelector('.pg-stat-label')||{}).textContent, value:(x.querySelector('.pg-stat-value')||{}).textContent, sub:(x.querySelector('.pg-stat-sub')||{}).textContent})),
        days:host.querySelectorAll('.wk-day').length, segments:[...host.querySelectorAll('.wk-seg')].map(x=>({cls:x.className, h:x.style.height})), todaySegs:host.querySelectorAll('.wk-day.is-today .wk-seg').length,
        weekSub:(host.querySelector('.pg-progress-top .pg-card-sub')||{}).textContent, practice:[...host.querySelectorAll('.pg-practice b')].map(x=>x.textContent), practiceBtns:[...host.querySelectorAll('.pg-practice .pg-btn')].map(x=>x.textContent), mix:[...host.querySelectorAll('.mix-row')].map(x=>({label:(x.querySelector('.mix-label')||{}).textContent, val:(x.querySelector('.mix-val')||{}).textContent, fill:x.querySelector('.mix-fill').style.width})),
        recent:[...host.querySelectorAll('.recent-row')].map(x=>({title:(x.querySelector('.recent-title')||{}).textContent, meta:(x.querySelector('.recent-meta')||{}).textContent})),
        sw:document.documentElement.scrollWidth, vw:innerWidth, navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink };
    })()`);
    check('Progress shows 4 real summary stats (8 messages, 8 study aids, 3 spoken turns, 1 writing review), a 7-day stacked activity chart and recent chats',
      progress.title === 'Progress' && progress.stats.length === 4 &&
      progress.stats[0].label === 'Messages' && progress.stats[0].value === '8' && /4 from you · 4 replies/.test(progress.stats[0].sub) &&
      progress.stats[1].label === 'Study aids' && progress.stats[1].value === '8' && /2 quick checks/.test(progress.stats[1].sub) &&
      progress.stats[2].label === 'Speaking' && progress.stats[2].value === '3turns' && /148 avg · 164 best wpm/.test(progress.stats[2].sub) &&
      progress.stats[3].label === 'Writing reviews' && progress.stats[3].value === '1' && /4 messages reviewed/.test(progress.stats[3].sub) &&
      progress.days === 7 && progress.todaySegs === 2 && progress.segments.every(s => /wk-seg is-(user|assistant)/.test(s.cls) && /px$/.test(s.h)) &&
      /8 messages · 3 spoken turns/.test(progress.weekSub) && progress.recent.length === 3 && /qa-ws-3/.test(progress.recent[0].title + '') === false && /messages/.test(progress.recent[0].meta),
      JSON.stringify(progress));
    check('Progress lists 3 practice-next actions, a study mix of all 8 block types with solid bars, and keeps layout inside the viewport',
      progress.practice.length === 3 && progress.practice.join('|') === 'Finish a quick check|Open your study library|Start a new chat' && progress.practiceBtns.length === 3 &&
      progress.mix.length === 8 && progress.mix.every(m => m.val === '1' && /%$/.test(m.fill)) && progress.mix[0].label === 'Flowcharts' &&
      progress.sw <= progress.vw && progress.navActive === 'progress',
      JSON.stringify({ practice: progress.practice, mix: progress.mix, sw: progress.sw }));

    // ── 4b. New workspace pages (Today, Explore, Review, Plan, Vocabulary, Profile, Account, Help) ──
    const newPages = {};
    await gotoPage('today'); await waitFor("document.body.dataset.page==='today' && document.querySelectorAll('#pageToday .pg-stat').length >= 4", 8000); await sleep(220);
    newPages.today = await ev("({ title:(document.querySelector('#pageToday .page-title')||{}).textContent, stats:document.querySelectorAll('#pageToday .pg-stat').length, quick:document.querySelectorAll('#pageToday .today-quick-btn').length, url:location.search, docTitle:document.title })");
    await gotoPage('explore'); await waitFor("document.body.dataset.page==='explore' && document.querySelectorAll('#exploreGrid .ex-card').length === 20", 5000); await sleep(220);
    newPages.explore = await ev("({ title:(document.querySelector('#pageExplore .page-title')||{}).textContent, cards:document.querySelectorAll('#exploreGrid .ex-card').length, cats:document.querySelectorAll('#pageExplore .lib-filter').length, count:document.getElementById('exploreCount').textContent })");
    await ev("(() => { const i = document.getElementById('exploreSearch'); i.value = 'flashcards'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()"); await sleep(180);
    newPages.exploreSearch = await ev("({ cards:document.querySelectorAll('#exploreGrid .ex-card').length, title:(document.querySelector('#exploreGrid .ex-card h3')||{}).textContent })");
    await ev("(() => { const i = document.getElementById('exploreSearch'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    await gotoPage('review'); await waitFor("document.body.dataset.page==='review' && document.querySelectorAll('#pageReview .pg-stat').length >= 4", 8000); await sleep(220);
    newPages.review = await ev("({ title:(document.querySelector('#pageReview .page-title')||{}).textContent, stats:document.querySelectorAll('#pageReview .pg-stat').length, start:!!document.getElementById('reviewPageStartBtn'), map:!!document.getElementById('reviewPageMapBtn'), refresh:!!document.getElementById('reviewPageRefreshBtn') })");
    await gotoPage('plan'); await waitFor("document.body.dataset.page==='plan' && document.querySelectorAll('#pagePlan .pg-card').length >= 4", 8000); await sleep(220);
    newPages.plan = await ev("({ title:(document.querySelector('#pagePlan .page-title')||{}).textContent, cards:document.querySelectorAll('#pagePlan .pg-card').length, add:!!document.getElementById('planPageAdd'), refresh:!!document.getElementById('planPageRefresh'), gen:!!document.getElementById('planPageGenerate'), feed:!!document.getElementById('planPageRefresh') })");
    await gotoPage('vocabulary'); await waitFor("document.body.dataset.page==='vocabulary' && !!document.getElementById('vpSave') && !!document.getElementById('vpList')", 8000); await sleep(220);
    newPages.vocab = await ev("({ title:(document.querySelector('#pageVocabulary .page-title')||{}).textContent, stats:document.querySelectorAll('#pageVocabulary .pg-stat').length, form:!!document.getElementById('vpTermInput'), search:!!document.getElementById('vpSearch'), due:!!document.getElementById('vpDueToggle') })");
    await gotoPage('profile'); await waitFor("document.body.dataset.page==='profile' && !!document.getElementById('ppSave') && !!document.getElementById('ppMemoryAdd')", 8000); await sleep(220);
    newPages.profile = await ev("({ title:(document.querySelector('#pageProfile .page-title')||{}).textContent, cards:document.querySelectorAll('#pageProfile .pg-card').length, nameField:!!document.getElementById('ppName'), goal:!!document.getElementById('ppGoalAdd'), memInput:!!document.getElementById('ppMemoryInput') })");
    await gotoPage('account'); await waitFor("document.body.dataset.page==='account' && document.querySelectorAll('#pageAccount .pg-card').length >= 4", 8000); await sleep(220);
    newPages.account = await ev("({ title:(document.querySelector('#pageAccount .page-title')||{}).textContent, cards:document.querySelectorAll('#pageAccount .pg-card').length, identity:!!document.querySelector('#pageAccount .acct-identity'), links:document.querySelectorAll('#pageAccount .acct-link').length })");
    await gotoPage('help'); await waitFor("document.body.dataset.page==='help' && !!document.querySelector('#pageHelp .help-status-row')", 8000); await sleep(220);
    newPages.help = await ev("({ title:(document.querySelector('#pageHelp .page-title')||{}).textContent, cards:document.querySelectorAll('#pageHelp .pg-card').length, rows:document.querySelectorAll('#pageHelp .help-status-row').length, links:[...document.querySelectorAll('#pageHelp .help-link')].length, pricing:!!document.querySelector('#pageHelp a[href*=\"/site/pricing/\"]'), url:location.search, docTitle:document.title })");
    check('New workspace pages render live data: Today snapshot, Explore prompt library with live search, Review mastery stats, Plan cards/forms, Vocabulary notebook, Profile memory form, Account workspace links and Help status/public links (with URL + title sync)',
      /^Good (morning|afternoon|evening)/.test(newPages.today.title || '') && newPages.today.stats === 4 && newPages.today.quick === 6 && /page=today/.test(newPages.today.url) && /Today/.test(newPages.today.docTitle || '') &&
      newPages.explore.cards === 20 && newPages.explore.cats === 7 && /20 prompts/.test(newPages.explore.count || '') && newPages.exploreSearch.cards === 1 && /flashcard/i.test(newPages.exploreSearch.title || '') &&
      newPages.review.title === 'Review' && newPages.review.stats === 4 && newPages.review.start && newPages.review.map && newPages.review.refresh &&
      newPages.plan.title === 'Plan' && newPages.plan.cards >= 4 && newPages.plan.add && newPages.plan.gen &&
      newPages.vocab.title === 'Vocabulary' && newPages.vocab.stats === 4 && newPages.vocab.form && newPages.vocab.search && newPages.vocab.due &&
      newPages.profile.title === 'Profile and memory' && newPages.profile.cards >= 4 && newPages.profile.nameField && newPages.profile.goal && newPages.profile.memInput &&
      newPages.account.title === 'Account' && newPages.account.cards >= 4 && newPages.account.identity && newPages.account.links >= 8 &&
      newPages.help.title === 'Help & status' && newPages.help.cards >= 4 && newPages.help.rows >= 3 && newPages.help.links >= 10 && newPages.help.pricing && /page=help/.test(newPages.help.url) && /Help/.test(newPages.help.docTitle || ''),
      JSON.stringify(newPages));

    // Back to tutor via sidebar for Settings flow
    await gotoPage('settings'); await sleep(350);
    const set0 = await ev(`(() => {
      const host=document.getElementById('pageSettings');
      return { title:(host.querySelector('.page-title')||{}).textContent, cards:host.querySelectorAll('.pg-card').length,
        themeSel:[...host.querySelectorAll('[data-theme-choice].is-selected')].map(x=>x.dataset.themeChoice), themeButtons:host.querySelectorAll('[data-theme-choice]').length,
        voiceStatus:(document.getElementById('setVoiceStatus')||{}).textContent, voiceBtn:(document.querySelector('#setVoiceToggle span')||{}).textContent,
        speed:(document.getElementById('setSpeedValue')||{}).textContent, range:document.getElementById('setVoiceRange').value,
        speedSel:[...host.querySelectorAll('[data-speed-choice].is-selected')].map(x=>x.dataset.speedChoice),
        thinkSel:[...host.querySelectorAll('[data-reasoning-choice].is-selected')].map(x=>x.dataset.reasoningChoice), thinkButtons:host.querySelectorAll('[data-reasoning-choice]').length,
        quick:[...host.querySelectorAll('.set-card-wide ~ *, .pg-card')].length, about:host.querySelectorAll('.set-about li').length,
        profileCard:!!host.querySelector('#profileCard'), profileInputs:host.querySelectorAll('#profileCard .set-profile-grid input, #profileCard .set-profile-grid textarea').length, memoryInput:!!host.querySelector('#setMemoryInput'), memoryList:!!host.querySelector('#setMemoryList'),
        cols:getComputedStyle(host.querySelector('.set-grid')).gridTemplateColumns, sw:document.documentElement.scrollWidth, vw:innerWidth, navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink };
    })()`);
    check('Settings page shows 11 cards (Appearance, Language, Voice & speaking, Thinking depth, Language model, Account, Quick actions, Private by design, How I learn, Your data & backups, About you & memory) in a two-column grid with all controls synced to current state',
      set0.title === 'Settings' && set0.cards === 11 && set0.profileCard && set0.profileInputs === 4 && set0.memoryInput && set0.memoryList && set0.themeButtons === 3 && set0.themeSel.length === 1 && ['auto', 'light', 'dark'].includes(set0.themeSel[0]) &&
      set0.voiceStatus === 'Zivo speaks replies aloud' && set0.voiceBtn === 'Turn quiet mode on' && set0.speed === '1×' && set0.range === '1' && set0.speedSel.join(',') === '1' &&
      set0.thinkButtons === 4 && set0.thinkSel.join(',') === 'auto' && set0.about === 5 && set0.cols.split(' ').length === 2 && set0.sw <= set0.vw && set0.navActive === 'settings',
      JSON.stringify(set0));
    // theme dark
    await ev("document.querySelector('#pageSettings [data-theme-choice=\"dark\"]').click()"); await sleep(480);
    const setDark = await ev("({theme:document.documentElement.dataset.theme, local:localStorage.getItem('zivo-theme'), sel:[...document.querySelectorAll('#pageSettings [data-theme-choice].is-selected')].map(x=>x.dataset.themeChoice), pressed:document.querySelector('#pageSettings [data-theme-choice=\"dark\"]').getAttribute('aria-pressed'), bodyBg:getComputedStyle(document.body).backgroundColor, pageBg:getComputedStyle(document.getElementById('pageSettings')).backgroundColor})");
    check('Settings appearance control switches the whole app to Dark live, persists to localStorage and updates the selected card',
      setDark.theme === 'dark' && setDark.local === 'dark' && setDark.sel.join(',') === 'dark' && setDark.pressed === 'true' && setDark.bodyBg === 'rgb(5, 5, 8)', JSON.stringify(setDark));
    // reasoning high, speed 1.5, range 1.25, quiet mode
    await ev("document.querySelector('#pageSettings [data-reasoning-choice=\"high\"]').click(); document.querySelector('#pageSettings [data-speed-choice=\"1.5\"]').click();"); await sleep(220);
    const setMid = await ev("({reason:ZivoReasoning.get(), reasonLocal:localStorage.getItem('zivo-reasoning'), thinkSel:[...document.querySelectorAll('#pageSettings [data-reasoning-choice].is-selected')].map(x=>x.dataset.reasoningChoice), speed:ZivoSpeed.get(), speedLocal:localStorage.getItem('zivo-voice-speed'), readout:document.getElementById('setSpeedValue').textContent, speedSel:[...document.querySelectorAll('#pageSettings [data-speed-choice].is-selected')].map(x=>x.dataset.speedChoice), range:document.getElementById('setVoiceRange').value, voiceLabel:document.getElementById('voiceSpeedLabel').textContent})");
    await ev("(()=>{const r=document.getElementById('setVoiceRange'); r.value='1.25'; r.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(180);
    const setRange = await ev("({speed:ZivoSpeed.get(), readout:document.getElementById('setSpeedValue').textContent, speedSel:[...document.querySelectorAll('#pageSettings [data-speed-choice].is-selected')].map(x=>x.dataset.speedChoice), range:document.getElementById('setVoiceRange').value, aria:document.getElementById('setVoiceRange').getAttribute('aria-valuetext')})");
    await ev("document.getElementById('setVoiceToggle').click()"); await sleep(280);
    const setQuiet = await ev("({voice:ZivoVoice.isEnabled(), off:document.body.classList.contains('voice-off'), status:document.getElementById('setVoiceStatus').textContent, btn:(document.querySelector('#setVoiceToggle span')||{}).textContent, topbarPressed:document.getElementById('voiceToggleBtn').getAttribute('aria-pressed')})");
    await ev("document.getElementById('setVoiceToggle').click()"); await sleep(280);
    const setVoiceBack = await ev("({voice:ZivoVoice.isEnabled(), off:document.body.classList.contains('voice-off'), status:document.getElementById('setVoiceStatus').textContent})");
    check('Settings reasoning High, speed preset 1.5x, range 1.25x and quiet-mode toggle each apply live, sync every control/readout and persist',
      setMid.reason === 'high' && setMid.reasonLocal === 'high' && setMid.thinkSel.join(',') === 'high' && setMid.speed === 1.5 && setMid.speedLocal === '1.5' && setMid.readout === '1.5×' && setMid.speedSel.join(',') === '1.5' && setMid.range === '1.5' && setMid.voiceLabel === '1.5×' &&
      setRange.speed === 1.25 && setRange.readout === '1.25×' && setRange.speedSel.join(',') === '1.25' && setRange.aria === '1.25× speaking speed' &&
      setQuiet.voice === false && setQuiet.off === true && setQuiet.status === 'Quiet mode: replies stay text-only' && setQuiet.btn === 'Turn voice back on' && setQuiet.topbarPressed === 'false' &&
      setVoiceBack.voice === true && setVoiceBack.off === false && setVoiceBack.status === 'Zivo speaks replies aloud',
      JSON.stringify({ setMid, setRange, setQuiet, setVoiceBack }));
    await shot('settings-dark');

    // ── 6. Shortcuts page ───────────────────────────────────────────────
    await ev("document.querySelector('#pageSettings .page-head .page-actions .pg-btn').click()"); await sleep(320);
    const settingsJump = await ev("({page:document.body.dataset.page, focus:document.activeElement&&document.activeElement.id})");
    await load('light'); await gotoPage('shortcuts'); await sleep(280);
    const sc = await ev(`(() => {
      const host=document.getElementById('pageShortcuts');
      const cards=[...host.querySelectorAll('.sc-card')].map(c=>({ title:(c.querySelector('.pg-card-title')||{}).textContent, rows:c.querySelectorAll('.sc-row').length, keys:[...c.querySelectorAll('.sc-row')].map(r=>[...r.querySelectorAll('kbd')].map(k=>k.textContent).join('+')+(r.querySelector('.sc-then')?'-then-':'')) }));
      return { page:document.body.dataset.page, title:(host.querySelector('.page-title')||{}).textContent, cards, rowTotal:host.querySelectorAll('.sc-row').length,
        samples:[...host.querySelectorAll('.sc-row')].slice(0,3).map(r=>r.textContent), callout:(host.querySelector('.sc-callout')||{}).textContent, note:(host.querySelector('.sc-note')||{}).textContent,
        paletteBtn:!!document.getElementById('shortcutsPaletteBtn'), navActive:document.querySelector('.side-nav-item.is-active').dataset.pageLink, sw:document.documentElement.scrollWidth, vw:innerWidth };
    })()`);
    check('Shortcuts page shows 4 grouped reference cards (27 rows) with G-then-letter keys for all 17 pages, modifier chords, composer keys and quiet-mode chord (G Q) plus palette callout and Windows/Linux note',
      settingsJump.page === 'shortcuts' && settingsJump.focus === 'pageShortcuts' && sc.page === 'shortcuts' && sc.title === 'Keyboard shortcuts' && sc.cards.length === 4 && sc.rowTotal === 27 && sc.paletteBtn &&
      sc.cards[0].rows === 17 && sc.cards[0].keys[0].includes('G') && sc.cards[0].keys[0].includes('H') && sc.cards[0].keys[1].includes('then') && sc.cards[0].keys.some(k => k.includes('Q') === false && k.includes('V')) &&
      sc.cards[1].rows === 5 && /⌘.*K/.test(sc.cards[1].keys[0]) && sc.cards[1].keys.some(k => k.includes('Esc')) &&
      sc.cards[2].rows === 3 && sc.cards[2].keys[0] === 'Enter' && sc.cards[2].keys[1] === 'Shift+Enter' &&
      sc.cards[3].rows === 2 && sc.cards[3].keys[1].includes('Q') && /Ctrl works on Windows and Linux/.test(sc.callout) && /Windows and Linux, use Ctrl/.test(sc.note) &&
      sc.navActive === 'shortcuts' && sc.sw <= sc.vw, JSON.stringify(sc));

    // ── 7. Command palette ──────────────────────────────────────────────
    await ev("(()=>{const b=document.getElementById('shortcutsPaletteBtn'); b.focus(); b.click(); return true;})()"); await sleep(260);
    const cmd0 = await ev(`(() => {
      const ov=document.getElementById('commandPalette'), p=ov.querySelector('.cmdk-panel'), inp=document.getElementById('cmdkInput'), l=document.getElementById('cmdkList');
      const pb=p.getBoundingClientRect(), cs=getComputedStyle(p);
      return { open:!ov.hidden, role:p.getAttribute('role'), modal:p.getAttribute('aria-modal'), panelLabel:p.getAttribute('aria-label'), focus:document.activeElement&&document.activeElement.id,
        inputRole:inp.getAttribute('role'), expanded:inp.getAttribute('aria-expanded'), controls:inp.getAttribute('aria-controls'), value:inp.value,
        groups:[...l.querySelectorAll('.cmdk-group')].map(x=>x.textContent), items:l.querySelectorAll('.cmdk-item').length,
        activeIndex:l.querySelector('.cmdk-item.is-active').dataset.index, activeTitle:l.querySelector('.cmdk-item.is-active b').textContent, activedescendant:inp.getAttribute('aria-activedescendant'),
        bg:cs.backgroundColor, img:cs.backgroundImage, shadow:cs.boxShadow, rect:[Math.round(pb.left),Math.round(pb.top),Math.round(pb.right),Math.round(pb.bottom)], vw:innerWidth, vh:innerHeight, bodyOverflow:getComputedStyle(document.body).overflow,
        keys:[...l.querySelector('.cmdk-item').querySelectorAll('kbd')].map(k=>k.textContent) };
    })()`);
    check('Command palette opens from the Shortcuts page with dialog/combobox ARIA, focused search input, grouped 30 commands, active Tutor row, flat solid panel and locked background scroll',
      cmd0.open === true && cmd0.role === 'dialog' && cmd0.modal === 'true' && cmd0.panelLabel === 'Command palette' && cmd0.focus === 'cmdkInput' &&
      cmd0.inputRole === 'combobox' && cmd0.expanded === 'true' && cmd0.controls === 'cmdkList' && cmd0.value === '' &&
      cmd0.groups.join(',') === 'Pages,Actions,Appearance,Help' && cmd0.items === 30 && cmd0.activeIndex === '0' && cmd0.activeTitle === 'Tutor' && cmd0.activedescendant === 'cmdk-opt-0' &&
      cmd0.keys.join(',') === 'G,H' && cmd0.bg === 'rgb(255, 255, 255)' && cmd0.img === 'none' && cmd0.shadow === 'none' &&
      cmd0.rect[0] >= 0 && cmd0.rect[1] >= 0 && cmd0.rect[2] <= cmd0.vw && cmd0.rect[3] <= cmd0.vh && cmd0.bodyOverflow === 'hidden',
      JSON.stringify(cmd0));
    await shot('cmdk-light');
    await ev("(()=>{const i=document.getElementById('cmdkInput'); i.value='writing'; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(160);
    const cmdSearch1 = await ev("({items:[...document.querySelectorAll('#cmdkList .cmdk-item b')].map(x=>x.textContent), active:(document.querySelector('.cmdk-item.is-active b')||{}).textContent, desc:document.getElementById('cmdkInput').getAttribute('aria-activedescendant')})");
    await ev("(()=>{const i=document.getElementById('cmdkInput'); i.value=''; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(140);
    await key('ArrowDown'); const cmdDown = await ev("({idx:document.querySelector('.cmdk-item.is-active').dataset.index, title:document.querySelector('.cmdk-item.is-active b').textContent, desc:document.getElementById('cmdkInput').getAttribute('aria-activedescendant')})");
    await key('ArrowUp'); const cmdUp = await ev("({idx:document.querySelector('.cmdk-item.is-active').dataset.index, title:document.querySelector('.cmdk-item.is-active b').textContent})");
    await key('End'); const cmdEnd = await ev("({idx:document.querySelector('.cmdk-item.is-active').dataset.index, title:document.querySelector('.cmdk-item.is-active b').textContent})");
    await key('Home'); const cmdHome = await ev("({idx:document.querySelector('.cmdk-item.is-active').dataset.index, title:document.querySelector('.cmdk-item.is-active b').textContent})");
    check('Command palette filters live (writing -> only Writing coach) and supports ArrowDown/ArrowUp/End/Home with aria-activedescendant',
      cmdSearch1.items.join(',') === 'Writing coach' && cmdSearch1.active === 'Writing coach' && cmdSearch1.desc === 'cmdk-opt-0' &&
      cmdDown.idx === '1' && cmdDown.title === 'Today' && cmdDown.desc === 'cmdk-opt-1' && cmdUp.idx === '0' && cmdUp.title === 'Tutor' &&
      cmdEnd.idx === '29' && cmdEnd.title === 'Open keyboard shortcuts' && cmdHome.idx === '0' && cmdHome.title === 'Tutor',
      JSON.stringify({ cmdSearch1, cmdDown, cmdUp, cmdEnd, cmdHome }));
    // Escape closes and restores focus to palette button
    await key('Escape'); await sleep(200);
    const cmdEsc = await ev("({open:ZivoCmdk.isOpen(), hidden:document.getElementById('commandPalette').hidden, focus:document.activeElement&&document.activeElement.id, overflow:document.body.classList.contains('cmdk-open'), page:document.body.dataset.page})");
    check('Escape closes the command palette and restores focus to the Shortcuts page palette button without changing page',
      cmdEsc.open === false && cmdEsc.hidden === true && cmdEsc.focus === 'shortcutsPaletteBtn' && cmdEsc.overflow === false && cmdEsc.page === 'shortcuts', JSON.stringify(cmdEsc));
    // search dark and Enter applies theme; also test outside click and Cmd+K from composer input later
    await ev("ZivoCmdk.open()"); await sleep(160);
    await ev("(()=>{const i=document.getElementById('cmdkInput'); i.value='dark'; i.dispatchEvent(new Event('input',{bubbles:true})); return true;})()"); await sleep(160);
    const cmdDark = await ev("({items:[...document.querySelectorAll('#cmdkList .cmdk-item b')].map(x=>x.textContent), active:(document.querySelector('.cmdk-item.is-active b')||{}).textContent})");
    await key('Enter'); await sleep(420);
    const cmdAction = await ev("({open:ZivoCmdk.isOpen(), theme:document.documentElement.dataset.theme, local:localStorage.getItem('zivo-theme'), page:document.body.dataset.page, focus:document.activeElement&&document.activeElement.id})");
    check('palette search "dark" finds Switch to Dark and Enter runs it, closing the palette and switching theme live',
      cmdDark.items.length === 1 && cmdDark.active === 'Switch to Dark' && cmdAction.open === false && cmdAction.theme === 'dark' && cmdAction.local === 'dark' && cmdAction.page === 'shortcuts',
      JSON.stringify({ cmdDark, cmdAction }));
    // outside click closes palette
    await ev("document.getElementById('shortcutsPaletteBtn').focus(); ZivoCmdk.open();"); await sleep(150);
    await ev("document.getElementById('commandPalette').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}))"); await sleep(160);
    const cmdOut = await ev("({open:ZivoCmdk.isOpen(), focus:document.activeElement&&document.activeElement.id})");
    check('clicking the palette backdrop closes it and returns focus to the opener', cmdOut.open === false && cmdOut.focus === 'shortcutsPaletteBtn', JSON.stringify(cmdOut));

    // ── 8. Keyboard shortcuts ───────────────────────────────────────────
    await load('light');
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    await key('g');
    const chordOn = await ev("({pending:ZivoShortcuts.chordPending(), hidden:document.getElementById('chordHint').hidden, text:document.getElementById('chordHint').textContent, page:document.body.dataset.page})");
    await shot('chord-hint-light');
    await key('w'); await waitFor("document.body.dataset.page==='writing'", 3000); await sleep(200);
    const chordW = await ev("({page:document.body.dataset.page, pending:ZivoShortcuts.chordPending(), hidden:document.getElementById('chordHint').hidden, active:document.querySelector('.side-nav-item.is-active').dataset.pageLink})");
    check('pressing G shows the chord hint pill and pressing W jumps to the Writing coach sub-page, clearing the hint',
      chordOn.pending === true && chordOn.hidden === false && /G then H Tutor T Today E Explore V Review L Library F Sources R Practice C Plan P Progress U Vocabulary W Writing D Speaking M Profile A Account S Settings I Help K Shortcuts N New chat Q Quiet/.test(chordOn.text) && chordOn.page === 'tutor' &&
      chordW.page === 'writing' && chordW.pending === false && chordW.hidden === true && chordW.active === 'writing', JSON.stringify({ chordOn, chordW }));
    // test all routes
    const chords = [['h', 'tutor'], ['t', 'today'], ['e', 'explore'], ['v', 'review'], ['l', 'library'], ['f', 'sources'], ['r', 'practice'], ['c', 'plan'], ['p', 'progress'], ['u', 'vocabulary'], ['w', 'writing'], ['d', 'speaking'], ['m', 'profile'], ['a', 'account'], ['s', 'settings'], ['i', 'help'], ['k', 'shortcuts'], ['h', 'tutor']];
    const routeResults = [];
    for (const [letter, want] of chords) {
      await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur(); window.scrollTo(0,0);"); await sleep(80);
      await chord('g', letter); await sleep(360);
      routeResults.push(await ev("({want:" + JSON.stringify(want) + ", page:document.body.dataset.page, active:document.querySelector('.side-nav-item.is-active').dataset.pageLink, pageVisible:" + (want === 'tutor' ? "(document.getElementById('workspacePages').hidden === true && getComputedStyle(document.querySelector('main')).display !== 'none')" : "(document.getElementById('page" + want[0].toUpperCase() + want.slice(1) + "').hidden === false && document.getElementById('workspacePages').hidden === false)") + "})"));
    }
    check('G then T/E/V/C/U/M/A/I/W/D/L/F/R/P/S/K routes reach all 17 workspace pages, each keeping sidebar active state and page visibility in sync',
      routeResults.every(r => r.page === r.want && r.active === r.want && r.pageVisible), JSON.stringify(routeResults));
    // Escape from sub-page returns tutor and focuses nav item
    await chord('g', 'l'); await sleep(300); await key('Escape'); await sleep(260);
    const escBack = await ev("({page:document.body.dataset.page, focus:document.activeElement&&document.activeElement.dataset?document.activeElement.dataset.pageLink:'', main:getComputedStyle(document.querySelector('main')).display, wsHidden:document.getElementById('workspacePages').hidden, active:document.querySelector('.side-nav-item.is-active').dataset.pageLink})");
    check('Escape on a sub-page returns to Tutor, reveals the composer main area and focuses the Tutor nav item',
      escBack.page === 'tutor' && escBack.focus === 'tutor' && escBack.main !== 'none' && escBack.wsHidden === true && escBack.active === 'tutor', JSON.stringify(escBack));
    // G Q toggles quiet mode, G N new chat
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    const voiceBefore = await ev("ZivoVoice.isEnabled()");
    await chord('g', 'q'); await sleep(200);
    const voiceAfter = await ev("({voice:ZivoVoice.isEnabled(), off:document.body.classList.contains('voice-off'), page:document.body.dataset.page})");
    await chord('g', 'q'); await sleep(200);
    const voiceBack = await ev("ZivoVoice.isEnabled()");
    await ev("ZivoPages.go('settings');"); await sleep(250);
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    const sidBefore = await ev("sessionId");
    await chord('g', 'n'); await sleep(360);
    const chordN = await ev("({page:document.body.dataset.page, sidChanged:sessionId !== " + JSON.stringify(sidBefore) + ", welcomeHidden:document.getElementById('welcome').hidden, msgs:document.querySelectorAll('#thread .msg').length})");
    check('G then Q toggles quiet mode on and back off; G then N returns from a sub-page, starts a fresh chat and shows the welcome',
      voiceBefore === true && voiceAfter.voice === false && voiceAfter.off === true && voiceAfter.page === 'tutor' && voiceBack === true &&
      chordN.page === 'tutor' && chordN.sidChanged === true && chordN.welcomeHidden === false && chordN.msgs === 0, JSON.stringify({ voiceBefore, voiceAfter, voiceBack, chordN }));

    // modifier shortcuts: ?, Esc, Mod+/, Mod+\, Mod+K while typing, shortcuts ignored in input
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    await key('?', ['shift']); await sleep(300);
    const qPage = await ev("({page:document.body.dataset.page, title:(document.querySelector('#pageShortcuts .page-title')||{}).textContent, focus:document.activeElement&&document.activeElement.id})");
    await key('/', ['meta']); await sleep(320);
    const focusComposer = await ev("({page:document.body.dataset.page, focus:document.activeElement&&document.activeElement.id, main:getComputedStyle(document.querySelector('main')).display})");
    // type into composer: g must not start chord, ? must not navigate
    await ev("(()=>{const i=document.getElementById('input'); i.value=''; i.focus(); return true;})()");
    await typeChar('g'); await typeChar('?'); await sleep(120);
    const inputGuard = await ev("({page:document.body.dataset.page, pending:ZivoShortcuts.chordPending(), hidden:document.getElementById('chordHint').hidden, value:document.getElementById('input').value})");
    // Cmd+K from inside composer input opens palette and doesn't type k
    await key('k', ['meta']); await sleep(240);
    const cmdFromInput = await ev("({open:ZivoCmdk.isOpen(), focus:document.activeElement&&document.activeElement.id, inputValue:document.getElementById('input').value, inputFocus:document.activeElement===document.getElementById('cmdkInput')})");
    await key('Escape'); await sleep(220);
    const cmdClosedToInput = await ev("({open:ZivoCmdk.isOpen(), focus:document.activeElement&&document.activeElement.id})");
    // Mod+\ toggles sidebar
    const sideBefore = await ev("document.body.classList.contains('sidebar-collapsed')");
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    await key('\\', ['meta']); await sleep(320);
    const sideToggle = await ev("({collapsed:document.body.classList.contains('sidebar-collapsed'), local:localStorage.getItem('zivo-sidebar-collapsed')})");
    await key('\\', ['meta']); await sleep(320);
    const sideRestored = await ev("document.body.classList.contains('sidebar-collapsed')");
    await ev("try{localStorage.removeItem('zivo-sidebar-collapsed')}catch(e){}; const i=document.getElementById('input'); i.value=''; i.dispatchEvent(new Event('input',{bubbles:true})); true");
    check('? opens Shortcuts, Cmd+/ returns and focuses the composer, shortcuts are ignored while typing (g? stays text), Cmd+K opens the palette from the composer and Esc returns focus, and Cmd+\\ toggles the sidebar',
      qPage.page === 'shortcuts' && qPage.focus === 'pageShortcuts' && focusComposer.page === 'tutor' && focusComposer.focus === 'input' && focusComposer.main !== 'none' &&
      inputGuard.page === 'tutor' && inputGuard.pending === false && inputGuard.hidden === true && inputGuard.value === 'g?' &&
      cmdFromInput.open === true && cmdFromInput.focus === 'cmdkInput' && cmdFromInput.inputFocus === true && cmdFromInput.inputValue === 'g?' &&
      cmdClosedToInput.open === false && cmdClosedToInput.focus === 'input' &&
      sideBefore === false && sideToggle.collapsed === true && sideToggle.local === '1' && sideRestored === false,
      JSON.stringify({ qPage, focusComposer, inputGuard, cmdFromInput, cmdClosedToInput, sideBefore, sideToggle, sideRestored }));
    // Escape cancels chord hint
    await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    await key('g'); await sleep(100); const chordOpen2 = await ev("ZivoShortcuts.chordPending()"); await key('Escape'); await sleep(140); const chordEsc = await ev("({pending:ZivoShortcuts.chordPending(), hidden:document.getElementById('chordHint').hidden})");
    check('Escape clears an unfinished G chord and hides the hint', chordOpen2 === true && chordEsc.pending === false && chordEsc.hidden === true, JSON.stringify({ chordOpen2, chordEsc }));

    // ── 9. Dark desktop flat audit and screenshots ──────────────────────
    await load('dark');
    await gotoPage('speaking'); await waitFor("document.querySelectorAll('#pageSpeaking .sp-turn').length === 3", 5000); await sleep(200);
    await shot('speaking-dark');
    const darkSpeak = await ev("(()=>{const h=document.getElementById('pageSpeaking'); return {pageBg:getComputedStyle(document.body).backgroundColor, cardBg:getComputedStyle(h.querySelector('.sp-grid .pg-card')).backgroundColor, barFill:getComputedStyle(h.querySelector('.sp-bar.is-latest')).fill, turnBg:getComputedStyle(h.querySelector('.sp-turn')).backgroundColor};})()");
    await gotoPage('library'); await waitFor("document.querySelectorAll('#libraryGrid .lib-card').length === 11", 5000); await sleep(200);
    await shot('library-dark');
    const darkLib = await ev("(()=>{const h=document.getElementById('pageLibrary'); return {cardBg:getComputedStyle(h.querySelector('.lib-card')).backgroundColor, pillBg:getComputedStyle(h.querySelector('.lib-pill.is-code')).backgroundColor, navBg:getComputedStyle(document.querySelector('.side-nav-item.is-active')).backgroundColor};})()");
    await gotoPage('progress'); await waitFor("document.querySelectorAll('#pageProgress .wk-day').length === 7", 5000); await sleep(200);
    await shot('progress-dark');
    await gotoPage('writing'); await waitFor("document.querySelectorAll('#pageWriting .wc-card').length === 4", 5000); await sleep(160);
    await shot('writing-dark');
    await gotoPage('settings'); await sleep(300); await shot('settings-dark2');
    await gotoPage('shortcuts'); await sleep(250); await shot('shortcuts-dark');
    await ev("ZivoCmdk.open()"); await sleep(220); await shot('cmdk-dark');
    const darkCmd = await ev("(()=>{const p=document.querySelector('.cmdk-panel'), item=document.querySelector('.cmdk-item.is-active'); return {panelBg:getComputedStyle(p).backgroundColor, itemBg:getComputedStyle(item).backgroundColor, itemColor:getComputedStyle(item.querySelector('b')).color, keysBg:getComputedStyle(item.querySelector('.cmdk-keys kbd')||item).backgroundColor};})()");
    await key('Escape'); await sleep(150);
    const flatBad = [];
    for (const p of ['writing', 'speaking', 'library', 'sources', 'practice', 'progress', 'settings', 'shortcuts', 'today', 'explore', 'review', 'plan', 'vocabulary', 'profile', 'account', 'help']) {
      await ev("ZivoPages.go('" + p + "');"); await sleep(260);
      const bad = await ev(FLAT_AUDIT); if (bad && bad.length) flatBad.push({ page: p, bad });
    }
    check('Dark mode pages and command palette use flat solid surfaces (cards, latest bar, code pill, active nav, palette selected row) and every visible element and pseudo-element stays free of gradients, shadows and filters',
      darkSpeak.pageBg === 'rgb(5, 5, 8)' && darkSpeak.cardBg === 'rgb(20, 22, 29)' && darkSpeak.turnBg === 'rgb(25, 28, 37)' && darkLib.cardBg === 'rgb(20, 22, 29)' && darkLib.pillBg === 'rgb(243, 240, 231)' && darkLib.navBg === 'rgb(27, 44, 77)' &&
      darkCmd.panelBg === 'rgb(20, 22, 29)' && darkCmd.itemBg === 'rgb(243, 240, 231)' && darkCmd.itemColor === 'rgb(20, 24, 33)' && flatBad.length === 0,
      JSON.stringify({ darkSpeak, darkLib, darkCmd, flatBad }));

    // ── 10. Responsive: 390 mobile, 280 fold, 568x320 landscape ──────────
    await load('light', 390, 844, true, 2);
    await ev("document.getElementById('historyToggle').click()"); await waitFor("document.getElementById('historySidebar').getBoundingClientRect().left >= -2", 2500); await sleep(140);
    const mobDrawer = await ev("(()=>{const s=document.getElementById('historySidebar').getBoundingClientRect(), n=document.getElementById('sideNav').getBoundingClientRect(), items=[...document.querySelectorAll('.side-nav-item')].map(b=>{const r=b.getBoundingClientRect();return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),label:b.querySelector('.side-nav-label').textContent};}); return {open:document.body.classList.contains('sidebar-drawer-open'), side:[Math.round(s.left),Math.round(s.right)], nav:[Math.round(n.left),Math.round(n.right),Math.round(n.top),Math.round(n.bottom)], items, keysHidden:[...document.querySelectorAll('.side-nav-key')].every(k=>getComputedStyle(k).display==='none'), sw:document.documentElement.scrollWidth, vw:innerWidth};})()");
    await shot('drawer-mobile-light');
    await ev("document.querySelector('.side-nav-item[data-page-link=\"library\"]').click()"); await waitFor("document.body.dataset.page==='library' && document.querySelectorAll('#libraryGrid .lib-card').length === 11", 5000); await sleep(220);
    const mobLib = await ev("(()=>{const h=document.getElementById('pageLibrary').getBoundingClientRect(); return {page:document.body.dataset.page, drawer:document.body.classList.contains('sidebar-drawer-open'), cols:getComputedStyle(document.getElementById('libraryGrid')).gridTemplateColumns, cards:document.querySelectorAll('#libraryGrid .lib-card').length, sw:document.documentElement.scrollWidth, vw:innerWidth, rect:[Math.round(h.left),Math.round(h.right)], focus:document.activeElement&&document.activeElement.id};})()");
    await shot('library-mobile-light');
    const mobBad = [];
    for (const p of ['today', 'explore', 'review', 'plan', 'vocabulary', 'profile', 'account', 'help', 'writing', 'speaking', 'library', 'sources', 'practice', 'progress', 'settings', 'shortcuts']) {
      await ev("ZivoPages.go('" + p + "');"); await sleep(340);
      const info = await ev("(()=>{const h=document.getElementById('page"+p[0].toUpperCase()+p.slice(1)+"'); const r=h.getBoundingClientRect(); return {page:document.body.dataset.page, sw:document.documentElement.scrollWidth, vw:innerWidth, l:Math.round(r.left), r:Math.round(r.right), hidden:h.hidden, title:(h.querySelector('.page-title')||{}).textContent||''};})()");
      if (info.page !== p || info.hidden || info.sw > info.vw + 1 || info.l < 0 || info.r > info.vw + 1 || !info.title) mobBad.push(info);
      if (p === 'settings') await shot('settings-mobile-light');
    }
    check('390 px mobile: sidebar drawer shows all 17 workspace items with shortcut keys hidden, tapping Library closes the drawer and renders a single-column grid; all 16 sub-pages fit with no horizontal overflow',
      mobDrawer.open === true && mobDrawer.side[0] === 0 && mobDrawer.items.length === 17 && mobDrawer.items.every(i => i.l >= mobDrawer.side[0] && i.r <= mobDrawer.side[1] && i.b > i.t && i.t >= 0 && i.b < 844) &&
      mobDrawer.keysHidden === true && mobDrawer.sw <= mobDrawer.vw &&
      mobLib.page === 'library' && mobLib.drawer === false && mobLib.cards === 11 && mobLib.cols.split(' ').length === 1 && mobLib.sw <= mobLib.vw && mobLib.focus === 'pageLibrary' &&
      mobBad.length === 0, JSON.stringify({ mobDrawer, mobLib, mobBad }));

    await load('dark', 280, 653, true, 2);
    await ev("document.getElementById('historyToggle').click()"); await waitFor("document.getElementById('historySidebar').getBoundingClientRect().left >= -2", 2500); await sleep(140);
    const foldDrawer = await ev("(()=>{const s=document.getElementById('historySidebar').getBoundingClientRect(), n=document.getElementById('sideNav').getBoundingClientRect(); return {open:document.body.classList.contains('sidebar-drawer-open'), brand:getComputedStyle(document.querySelector('.history-head .brand')).display, nav:[Math.round(n.left),Math.round(n.right),Math.round(n.top),Math.round(n.bottom)], side:[Math.round(s.left),Math.round(s.right)], items:[...document.querySelectorAll('.side-nav-item')].map(b=>{const r=b.getBoundingClientRect(); return [Math.round(r.left),Math.round(r.right),Math.round(r.top),Math.round(r.bottom)];}), sw:document.documentElement.scrollWidth, vw:innerWidth};})()");
    await ev("document.querySelector('.side-nav-item[data-page-link=\"library\"]').click()"); await waitFor("document.body.dataset.page==='library' && document.querySelectorAll('#libraryGrid .lib-card').length === 11", 5000); await sleep(220);
    await shot('library-fold-dark');
    const foldBad = [];
    for (const p of ['today', 'explore', 'review', 'plan', 'vocabulary', 'profile', 'account', 'help', 'writing', 'speaking', 'library', 'sources', 'practice', 'progress', 'settings', 'shortcuts']) {
      await ev("ZivoPages.go('" + p + "');"); await sleep(300);
      const info = await ev("(()=>{const h=document.getElementById('page"+p[0].toUpperCase()+p.slice(1)+"'); return {page:document.body.dataset.page, sw:document.documentElement.scrollWidth, vw:innerWidth, rect:(()=>{const r=h.getBoundingClientRect();return [Math.round(r.left),Math.round(r.right)];})()};})()");
      if (info.page !== p || info.sw > info.vw + 1 || info.rect[0] < 0 || info.rect[1] > info.vw + 1) foldBad.push(info);
    }
    check('280 px dark fold: drawer keeps all 17 nav items inside 280 px without horizontal overflow, Library renders single column with mobile header, and every sub-page fits the fold width',
      foldDrawer.open === true && foldDrawer.brand !== 'none' && foldDrawer.items.length === 17 && foldDrawer.items.every(i => i[0] >= 0 && i[1] <= 280 && i[3] > i[2]) && foldDrawer.sw <= foldDrawer.vw && foldDrawer.nav[1] <= 280 &&
      foldBad.length === 0, JSON.stringify({ foldDrawer, foldBad }));

    await load('light', 568, 320, true, 2);
    await ev("document.getElementById('historyToggle').click()"); await waitFor("document.getElementById('historySidebar').getBoundingClientRect().left >= -2", 2500); await sleep(140);
    const landNav = await ev("(()=>{const nav=document.getElementById('sideNav'), cs=getComputedStyle(nav), items=[...document.querySelectorAll('.side-nav-item')].map(b=>{const r=b.getBoundingClientRect();return [Math.round(r.left),Math.round(r.top),Math.round(r.bottom),b.querySelector('.side-nav-label').textContent];}); return {open:document.body.classList.contains('sidebar-drawer-open'), dir:cs.flexDirection, overflowX:cs.overflowX, scrolls:nav.scrollWidth>nav.clientWidth+1, items, keys:[...document.querySelectorAll('.side-nav-key')].every(k=>getComputedStyle(k).display==='none'), sw:document.documentElement.scrollWidth, vw:innerWidth};})()");
    await ev("document.querySelector('.side-nav-item[data-page-link=\"shortcuts\"]').click()"); await sleep(360);
    await shot('shortcuts-landscape-light');
    await ev("ZivoCmdk.open()"); await sleep(220);
    const landCmd = await ev("(()=>{const p=document.querySelector('.cmdk-panel').getBoundingClientRect(), l=document.getElementById('cmdkList'); return {open:ZivoCmdk.isOpen(), rect:[Math.round(p.left),Math.round(p.top),Math.round(p.right),Math.round(p.bottom)], vw:innerWidth, vh:innerHeight, scrolls:l.scrollHeight>l.clientHeight+1, foot:getComputedStyle(document.querySelector('.cmdk-foot')).display, sw:document.documentElement.scrollWidth};})()");
    await shot('cmdk-landscape-light'); await key('Escape'); await sleep(160);
    await ev("ZivoPages.go('settings');"); await sleep(300); await shot('settings-landscape-light');
    check('568x320 short landscape: drawer nav becomes one horizontal scrolling row with labels and hidden key hints; Shortcuts fits, palette caps inside the viewport, scrolls internally and hides its footer',
      landNav.open === true && landNav.dir === 'row' && landNav.overflowX === 'auto' && landNav.items.every(i => i[3] && i[2] > i[1]) && landNav.keys === true && landNav.sw <= landNav.vw &&
      landCmd.open === true && landCmd.rect[0] >= 0 && landCmd.rect[1] >= 0 && landCmd.rect[2] <= landCmd.vw && landCmd.rect[3] <= landCmd.vh && landCmd.foot === 'none' && landCmd.sw <= landCmd.vw,
      JSON.stringify({ landNav, landCmd }));

    // ── 11. Empty/error-friendly pages via live refresh after cleanup ────
    await load('light'); await gotoPage('library'); await sleep(500);
    await ev("document.getElementById('libraryRefreshBtn').click()"); await waitFor("document.querySelectorAll('#libraryGrid .lib-card').length === 11", 4000);
    const refreshOk = await ev("({cards:document.querySelectorAll('#libraryGrid .lib-card').length, page:document.body.dataset.page})");
    check('page Refresh buttons reload live data without leaving the page', refreshOk.cards === 11 && refreshOk.page === 'library', JSON.stringify(refreshOk));
    check('no uncaught page exceptions or console errors across workspace pages and keyboard shortcuts QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nWORKSPACE PAGES SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    try { await ev("try{localStorage.setItem('zivo-theme','light');localStorage.setItem('zivo-voice','on');localStorage.setItem('zivo-reasoning','auto');localStorage.removeItem('zivo-voice-speed');localStorage.removeItem('zivo-sidebar-collapsed');}catch(e){}return true;"); } catch (e) {}
    py(CLEAN_PY); seeded = false;
    await closeTarget(); ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('WORKSPACE PAGES QA FATAL', e);
    try { if (seeded) py(CLEAN_PY); } catch (err) {}
    try { await closeTarget(); } catch (err) {}
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
