#!/usr/bin/env node
/* Headless Chrome QA for the standalone Zivo tool family (/tools/ and /<slug>/). */
const { connect, sleep } = require('./qa_lib.js');

const PRODUCTS = [
  ['diagrams', 'pageDiagrams'],
  ['numbers', 'pageNumbers'],
  ['code-sense', 'codeSenseApp'],
  ['whiteboard', 'whiteboardApp'],
  ['writing', 'writing'],
  ['speaking', 'speaking'],
  ['review', 'review'],
  ['practice', 'practice'],
  ['vocabulary', 'vocabulary'],
  ['plan', 'plan'],
  ['library', 'library'],
  ['sources', 'sources'],
  ['audio-lessons', 'toolApp'],
  ['sql', 'toolApp'],
  ['sharing', 'toolApp'],
];
const EMBEDS = { writing: 'Writing', speaking: 'Speaking', review: 'Review', practice: 'Practice', vocabulary: 'Vocabulary', plan: 'Plan', library: 'Library', sources: 'Sources' };

let pass = 0, fail = 0;
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : ''));
  ok ? pass++ : fail++;
}

async function main() {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_tools_standalone_qa' });
  const { ev, send } = c;
  async function goto(path) {
    await send('Page.navigate', { url: c.APP + path });
    await c.waitFor("document.readyState === 'complete'", 10000);
    await sleep(450);
  }

  // Directory.
  await goto('/tools/');
  const dir = await ev("(() => ({ title: document.title, h1: document.querySelectorAll('h1').length, links: [...document.querySelectorAll('.tl-dir-card')].map(a => a.getAttribute('href')), cards: document.querySelectorAll('.tl-directory, .tl-dir-card').length, faqs: document.querySelectorAll('.tl-faq-grid details').length, docW: document.documentElement.scrollWidth, vw: innerWidth }))()");
  check('tools directory renders all product cards with no overflow',
    dir.title === 'Zivo Tools | Every standalone study and creation tool' && dir.h1 === 1 &&
    PRODUCTS.every(([slug]) => dir.links.includes('/' + slug + '/')) &&
    ['/notes/', '/mcq/', '/audiobooks/', '/file-share/'].every(h => dir.links.includes(h)) &&
    dir.faqs === 4 && dir.docW <= dir.vw + 1,
    JSON.stringify({ cards: dir.cards, faqs: dir.faqs, docW: dir.docW, vw: dir.vw }));

  // Landings (desktop + theme + mobile).
  for (const [slug] of PRODUCTS) {
    await goto('/' + slug + '/?preview=landing');
    const land = await ev("(() => ({ title: document.title, h1: document.querySelectorAll('h1').length, faqs: document.querySelectorAll('.tl-faq-grid details').length, cta: (document.querySelector('.tl-hero-cta a') || {}).getAttribute ? document.querySelector('.tl-hero-cta a').getAttribute('href') : '', themeToggle: !!document.querySelector('[data-tool-theme-toggle]'), docW: document.documentElement.scrollWidth, vw: innerWidth, aside: !!document.querySelector('aside') }))()");
    check('landing renders cleanly: ' + slug,
      land.h1 === 1 && land.faqs >= 4 && land.cta && land.themeToggle && land.docW <= land.vw + 1 && !land.aside,
      JSON.stringify({ title: land.title, faqs: land.faqs, docW: land.docW, vw: land.vw }));
  }

  // Theme toggle + mobile menu on one landing.
  await goto('/diagrams/?preview=landing');
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");
  await goto('/diagrams/?preview=landing');
  const theme = await ev("(() => { const btn = document.querySelector('.tl-top-actions [data-tool-theme-toggle]'); if (!btn) return null; btn.click(); const first = document.documentElement.dataset.themePref; btn.click(); const second = document.documentElement.dataset.themePref; try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {} return { first: first, second: second }; })()");
  check('landing appearance toggle cycles light to dark to auto',
    theme && theme.first === 'dark' && theme.second === 'auto', JSON.stringify(theme));

  await c.viewport(390, 844, true, 3);
  await goto('/diagrams/?preview=landing');
  const mobLand = await ev("(() => { const menu = document.querySelector('.tl-menu-btn'); if (!menu) return { missing: true }; menu.click(); const nav = document.getElementById('tlMenu'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; menu.click(); return { open: open, closed: !nav.classList.contains('is-open'), docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('landing mobile menu opens/closes with no overflow',
    !mobLand.missing && mobLand.open && mobLand.closed && mobLand.docW <= mobLand.vw + 1, JSON.stringify(mobLand));
  await c.viewport(1440, 900, false, 1);

  // App shells.
  for (const [slug, mountId] of PRODUCTS) {
    await goto('/' + slug + '/');
    if (EMBEDS[slug]) {
      const elemId = 'page' + EMBEDS[slug];
      const ok = await c.waitFor("(() => { try { const f = document.querySelector('.tool-embed-frame'); if (!f || !f.contentDocument) return false; const d = f.contentDocument; return d.readyState === 'complete' && d.body && d.body.dataset.page === '" + slug + "' && d.documentElement.getAttribute('data-tool-embed') === '1' && d.getElementById('" + elemId + "') && (d.getElementById('" + elemId + "').innerText || '').trim().length > 20; } catch (e) { return false; } })()", 12000);
      const info = await ev("(() => { try { const f = document.querySelector('.tool-embed-frame'); const d = f.contentDocument; const hidden = (sel) => { const el = d.querySelector(sel); return !el || getComputedStyle(el).display === 'none'; }; const p = d.getElementById('" + elemId + "'); return { ok: !!p, title: d.title, sidebarHidden: hidden('#historySidebar'), topbarHidden: hidden('.topbar'), mainHidden: hidden('#mainContent'), composerHidden: hidden('.composer-wrap'), pagesShown: !hidden('#workspacePages'), text: p ? (p.innerText || '').trim().slice(0, 80) : '', docW: d.documentElement.scrollWidth, vw: d.defaultView.innerWidth }; } catch (e) { return { error: String(e) }; } })()");
      check('embed app renders standalone: ' + slug + ' -> /?page=' + slug,
        ok && info.ok && info.sidebarHidden && info.topbarHidden && info.mainHidden && info.composerHidden && info.pagesShown,
        JSON.stringify({ ok: ok, title: info.title, sidebarHidden: info.sidebarHidden, pagesShown: info.pagesShown, text: info.text }));
    } else {
      const ok = await c.waitFor("!!document.getElementById('" + mountId + "')", 6000);
      const info = await ev("(() => { const m = document.getElementById('" + mountId + "'); return { title: document.title, surface: document.body.dataset.surface, mount: !!m, text: m ? (m.innerText || '').trim().slice(0, 100) : '', docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
      check('app shell renders: ' + slug,
        ok && info.surface === slug && info.mount && info.docW <= info.vw + 1,
        JSON.stringify({ title: info.title, text: info.text.slice(0, 60), docW: info.docW, vw: info.vw }));
    }
  }

  // Theme sync from the shell into embedded workspace tools.
  await goto('/writing/');
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");
  await goto('/writing/');
  await c.waitFor("(() => { try { const f = document.querySelector('.tool-embed-frame'); return !!f && !!f.contentDocument && f.contentDocument.readyState === 'complete' && f.contentDocument.documentElement.getAttribute('data-tool-embed') === '1'; } catch (e) { return false; } })()", 8000);
  await ev("document.querySelector('.tool-theme-btn').click()");
  await sleep(220);
  const innerTheme = await ev("(() => { const f = document.querySelector('.tool-embed-frame'); const d = f.contentDocument; return { outer: document.documentElement.dataset.theme, inner: d.documentElement.dataset.theme, stored: localStorage.getItem('zivo-theme') }; })()");
  check('appearance toggle syncs into embedded workspace tool',
    innerTheme && innerTheme.outer === 'dark' && innerTheme.inner === 'dark' && innerTheme.stored === 'dark', JSON.stringify(innerTheme));
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");

  // Functional checks.
  await goto('/sql/');
  await c.waitFor("document.querySelectorAll('#taSqlDataset option').length >= 1", 6000);
  const sqlBefore = await ev("(() => ({ options: document.querySelectorAll('#taSqlDataset option').length, schema: (document.querySelector('#taSqlSchema') || {}).textContent || '' }))()");
  await ev("document.getElementById('taSqlRun').click()");
  const sqlOk = await c.waitFor("document.querySelectorAll('#taSqlResult table tbody tr').length > 0", 8000);
  const sqlAfter = await ev("(() => ({ rows: document.querySelectorAll('#taSqlResult table tbody tr').length, status: (document.querySelector('#taSqlStatus') || {}).textContent || '', head: [...document.querySelectorAll('#taSqlResult thead th')].map(t => t.textContent) }))()");
  check('SQL playground loads datasets and runs a query',
    sqlBefore.options >= 1 && sqlBefore.schema.includes('CREATE TABLE') && sqlOk && sqlAfter.rows > 0 && sqlAfter.status.includes('row(s)'),
    JSON.stringify(sqlAfter));
  await ev("(() => { const ta = document.getElementById('taSqlInput'); ta.value = 'DELETE FROM students;'; document.getElementById('taSqlRun').click(); return true; })()");
  await c.waitFor("!/Running/.test(document.getElementById('taSqlStatus').textContent)", 6000);
  const sqlBad = await ev("({ status: document.getElementById('taSqlStatus').textContent, cls: document.getElementById('taSqlStatus').className })");
  check('SQL playground explains errors and rejects writes',
    /SELECT/.test(sqlBad.status) && /is-error/.test(sqlBad.cls), JSON.stringify(sqlBad));

  await goto('/whiteboard/');
  await c.waitFor("!!document.querySelector('#zsWhiteboard') && !document.querySelector('#zsWhiteboard').hidden", 6000);
  const wb = await ev("(() => { const canvas = document.querySelector('#zsWbCanvas'); const r = canvas.getBoundingClientRect(); const opts = { bubbles: true, pointerId: 1, pointerType: 'mouse', clientX: r.left + 30, clientY: r.top + 30, buttons: 1 }; function stroke(dx) { canvas.dispatchEvent(new PointerEvent('pointerdown', opts)); canvas.dispatchEvent(new PointerEvent('pointermove', Object.assign({}, opts, { clientX: opts.clientX + 30 + dx, clientY: opts.clientY + 20 }))); canvas.dispatchEvent(new PointerEvent('pointerup', Object.assign({}, opts, { clientX: opts.clientX + 30 + dx, clientY: opts.clientY + 20 }))); } try { stroke(0); stroke(40); } catch (e) {} const two = window.ZivoWhiteboard.getState().strokes; [...document.querySelectorAll('#zsWhiteboard .zs-wb-tool')].find(b => /Undo/.test(b.innerText)).click(); const one = window.ZivoWhiteboard.getState().strokes; [...document.querySelectorAll('#zsWhiteboard .zs-wb-tool')].find(b => /Clear/.test(b.innerText)).click(); const zero = window.ZivoWhiteboard.getState().strokes; return { two: two, one: one, zero: zero, pos: getComputedStyle(document.querySelector('#zsWhiteboard')).position, visible: !!document.querySelector('#zsWhiteboard').offsetParent }; })()");
  check('whiteboard opens full page, draws, undoes and clears',
    wb.visible && wb.pos === 'static' && wb.two === 2 && wb.one === 1 && wb.zero === 0, JSON.stringify(wb));
  await ev("(() => { window.ZivoWhiteboard.open({ subject: 'math', question: 'Solve 2x + 5 = 13.' }); const canvas = document.querySelector('#zsWbCanvas'); const r = canvas.getBoundingClientRect(); const opts = { bubbles: true, pointerId: 1, pointerType: 'mouse', clientX: r.left + 30, clientY: r.top + 30, buttons: 1 }; canvas.dispatchEvent(new PointerEvent('pointerdown', opts)); canvas.dispatchEvent(new PointerEvent('pointermove', Object.assign({}, opts, { clientX: r.left + 80, clientY: r.top + 70 }))); canvas.dispatchEvent(new PointerEvent('pointerup', Object.assign({}, opts, { clientX: r.left + 80, clientY: r.top + 70 }))); window.__wbReq = null; window.ZivoEta.llmTaskAsync = function (task, params) { window.__wbReq = { task: task, subject: params.subject, question: params.question, hasImage: !!(params.image_b64 && params.image_b64.length > 100) }; return Promise.resolve({ status: 'succeeded', result: { ok: true, response: { ok: true, feedback: 'Your first line is right. On line two, check the sign when 5 moves across. What do you get now?' } } }); }; document.getElementById('zsWbCheck').click(); return true; })()");
  const wbFeedbackOk = await c.waitFor("(document.getElementById('zsWbFeedbackText').textContent || '').includes('Your first line is right')", 8000);
  const wbUi = await ev("(() => ({ hidden: document.getElementById('zsWbFeedback').hidden, text: document.getElementById('zsWbFeedbackText').textContent.slice(0, 80), req: window.__wbReq, state: window.ZivoWhiteboard.getState().feedback, retryHidden: document.getElementById('zsWbFeedbackRetry').hidden }))()");
  check('whiteboard Check my work runs in standalone and shows Zivo feedback',
    wbFeedbackOk && !wbUi.hidden && wbUi.req && wbUi.req.task === 'whiteboard_check' && wbUi.req.subject === 'math' && /2x \+ 5 = 13/.test(wbUi.req.question || '') && wbUi.req.hasImage && wbUi.state.open && !wbUi.state.error && wbUi.retryHidden, JSON.stringify(wbUi));
  await ev("(() => { window.ZivoEta.llmTaskAsync = function () { return Promise.reject(new Error('Could not check your working. Try again.')); }; document.getElementById('zsWbCheck').click(); return true; })()");
  const wbErrOk = await c.waitFor("(document.getElementById('zsWbFeedbackStatus').textContent || '').includes('Could not check your working')", 6000);
  const wbErr = await ev("(() => ({ error: document.getElementById('zsWbFeedbackStatus').classList.contains('is-error'), retryHidden: document.getElementById('zsWbFeedbackRetry').hidden, status: document.getElementById('zsWbFeedbackStatus').textContent }))()");
  await ev("(() => { window.ZivoEta.llmTaskAsync = function () { return Promise.resolve({ status: 'succeeded', result: { ok: true, response: { ok: true, feedback: 'Retry reply: subtract 5 from both sides, then divide by 2.' } } }); }; document.getElementById('zsWbFeedbackRetry').click(); return true; })()");
  const wbRetryOk = await c.waitFor("(document.getElementById('zsWbFeedbackText').textContent || '').includes('Retry reply')", 6000);
  check('whiteboard Check my work shows an error and retries cleanly',
    wbErrOk && wbErr.error && !wbErr.retryHidden && wbRetryOk, JSON.stringify({ err: wbErr, retried: wbRetryOk }));

  await goto('/code-sense/');
  await c.waitFor("!!document.querySelector('#codeSenseApp .zav-panel')", 6000);
  const cs = await ev("(() => { const ov = document.querySelector('.zav-overlay'); const panel = document.querySelector('.zav-panel'); const cs = getComputedStyle(ov); return { title: (document.querySelector('.zav-title') || {}).textContent || '', pos: cs.position, display: cs.display, panelW: Math.round(panel.getBoundingClientRect().width), inMount: !!document.querySelector('#codeSenseApp .zav-overlay'), options: document.querySelectorAll('#codeSenseApp input[type=radio]').length }; })()");
  check('code sense renders embedded in the standalone app shell',
    cs.title === 'Zivo Code Sense' && cs.pos === 'static' && cs.display === 'block' && cs.inMount && cs.panelW > 300 && cs.options === 4, JSON.stringify(cs));
  await ev("(() => { const r = document.querySelectorAll('#codeSenseApp input[type=radio]'); if (r[1]) r[1].click(); const b = document.getElementById('zavCheckBtn'); if (b) b.click(); return true; })()");
  await sleep(400);
  const csCheck = await ev("(() => { const b = [...document.querySelectorAll('#codeSenseApp .zav-chip')].find(x => /Proofs/.test(x.innerText)); if (b) b.click(); return { clicked: !!b, text: (document.getElementById('codeSenseApp').innerText || '').replace(/\\s+/g, ' ').slice(0, 120) }; })()");
  check('code sense answers items and switches views',
    csCheck.clicked && /Proofs|verified/i.test(csCheck.text), JSON.stringify(csCheck));

  await goto('/numbers/');
  await c.waitFor("document.querySelectorAll('#pageNumbers .nm-tab').length === 3", 6000);
  const num = await ev("(() => ({ tabs: document.querySelectorAll('#pageNumbers .nm-tab').length, title: (document.querySelector('#pageNumbers .page-title') || {}).textContent || '', panel: document.querySelectorAll('#pageNumbers .nm-panel').length }))()");
  check('number memory app renders tabs and panels',
    num.tabs === 3 && num.title === 'Number memory' && num.panel >= 1, JSON.stringify(num));
  await ev("(() => { const i = document.getElementById('nmNumberInput'); i.value = '007031'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('nmEncodeBtn').click(); return true; })()");
  const numOk = await c.waitFor("(document.getElementById('pageNumbers').innerText || '').includes('ENCODED NUMBER')", 6000);
  const numText = await ev("(document.getElementById('pageNumbers').innerText || '').replace(/\\s+/g, ' ')");
  check('number memory encodes a leading-zero number into scenes', numOk && /007031/.test(numText) && /SCENE 1/.test(numText), JSON.stringify({ text: numText.slice(-120) }));

  await goto('/diagrams/');
  await c.waitFor("document.querySelector('#pageDiagrams .page-title')", 6000);
  await ev("(() => { const tab = document.querySelector('#pageDiagrams .dg-tab[data-dg-source-tab=\"note\"]'); if (tab) tab.click(); return true; })()");
  await sleep(200);
  const dg = await ev("(() => { const tab = document.querySelector('#pageDiagrams .dg-tab[data-dg-source-tab=\"note\"]'); return { title: (document.querySelector('#pageDiagrams .page-title') || {}).textContent || '', buttons: document.querySelectorAll('#pageDiagrams .pg-btn').length, panels: document.querySelectorAll('#pageDiagrams .dg-panel').length, noteActive: tab ? tab.classList.contains('is-active') : false }; })()");
  check('diagrams app renders its studio controls and source tabs',
    dg.title === 'Diagrams' && dg.buttons >= 3 && dg.panels >= 1 && dg.noteActive, JSON.stringify(dg));

  await goto('/audio-lessons/');
  await c.waitFor("!!document.getElementById('taLessonText')", 6000);
  await ev("document.getElementById('taCreateLessonBtn').click()");
  await sleep(120);
  const alErr = await ev("({ status: document.getElementById('taLessonStatus').textContent, refresh: (document.getElementById('taLessonRefresh') || {}).innerText || '' })");
  await ev("document.getElementById('taLessonRefresh').click()");
  await c.waitFor("!document.getElementById('taLessonStatus').textContent", 4000);
  const al = await ev("(() => ({ hasForm: !!document.getElementById('taLessonText'), hasBtn: !!document.getElementById('taCreateLessonBtn'), hasList: !!document.getElementById('taLessonList'), status: document.getElementById('taLessonStatus').textContent, refreshCard: !!document.getElementById('taLessonStatus') }))()");
  check('audio lessons validates input and has a working labeled refresh',
    /Paste/.test(alErr.status) && alErr.refresh === 'Refresh' && al.hasForm && al.hasBtn && al.hasList && al.status === '', JSON.stringify({ err: alErr, after: al }));

  await goto('/sharing/');
  await c.waitFor("!!document.getElementById('taShareKind')", 6000);
  const sh = await ev("(() => { const s = document.getElementById('taShareKind'); s.value = 'report'; s.dispatchEvent(new Event('change', { bubbles: true })); const result = document.getElementById('taShareResult'); return { kinds: [...s.options].map(o => o.value), hasList: !!document.getElementById('taShareList'), hasForm: !!document.getElementById('taShareCreate'), daysMax: document.getElementById('taShareDays').max, resultDisplay: getComputedStyle(result).display, refresh: (document.getElementById('taShareRefresh') || {}).innerText || '' }; })()");
  check('sharing app supports notes, diagrams, reports and signed proofs',
    sh.hasForm && sh.hasList && sh.refresh === 'Refresh' && ['note', 'diagram', 'report', 'proof'].every(k => sh.kinds.includes(k)) && sh.daysMax === '90' && sh.resultDisplay === 'none', JSON.stringify(sh));

  // Hidden account slot stays hidden in local single-user mode.
  await goto('/sql/');
  const acct = await ev("(() => { const s = document.querySelector('[data-tool-account]'); return s ? { hidden: s.hidden, display: getComputedStyle(s).display, w: Math.round(s.getBoundingClientRect().width) } : null; })()");
  check('account chip is not shown in local single-user mode', acct && acct.hidden && acct.display === 'none', JSON.stringify(acct));

  // Cross-page actions in embedded tools navigate at the top level instead of going blank.
  await goto('/library/');
  await c.waitFor("!!document.getElementById('libraryNewChatBtn') && !!document.querySelector('.tool-embed-frame').contentDocument.getElementById('libraryNewChatBtn')", 8000);
  await ev("document.querySelector('.tool-embed-frame').contentDocument.getElementById('libraryNewChatBtn').click()");
  const crossHomeOk = await c.waitFor("location.pathname === '/' && !!document.getElementById('thread')", 6000);
  const crossHome = await ev("({ path: location.pathname, title: document.title, hasApp: !!document.getElementById('thread') })");
  check('embedded library New chat exits cleanly to the workspace', crossHomeOk && crossHome.path === '/' && crossHome.hasApp, JSON.stringify(crossHome));
  await goto('/writing/');
  await c.waitFor("(document.querySelector('.tool-embed-frame').contentDocument.getElementById('pageWriting').innerText || '').includes('Nothing to review yet')", 8000);
  const writeTxt = await ev("(document.querySelector('.tool-embed-frame').contentDocument.getElementById('pageWriting').innerText || '').replace(/\\s+/g, ' ').slice(0, 120)");
  check('writing coach finishes loading its empty state', /Nothing to review yet/.test(writeTxt), JSON.stringify({ text: writeTxt }));
  await ev("(() => { const d = document.querySelector('.tool-embed-frame').contentDocument; const b = [...d.querySelectorAll('#pageWriting button')].find(x => /Go to Tutor/.test(x.innerText)); if (b) b.click(); return true; })()");
  const crossTutorOk = await c.waitFor("location.pathname === '/' && !!document.getElementById('thread')", 6000);
  const crossTutor = await ev("({ path: location.pathname, hasApp: !!document.getElementById('thread') })");
  check('embedded writing Go to Tutor exits cleanly to the workspace', crossTutorOk && crossTutor.path === '/' && crossTutor.hasApp, JSON.stringify(crossTutor));

  // Review overlay inside the standalone shell.
  await goto('/review/');
  await c.waitFor("!!document.querySelector('.tool-embed-frame').contentDocument.getElementById('reviewPageStartBtn')", 8000);
  await ev("document.querySelector('.tool-embed-frame').contentDocument.getElementById('reviewPageStartBtn').click()");
  await sleep(700);
  const reviewOv = await ev("(() => { const d = document.querySelector('.tool-embed-frame').contentDocument; const o = d.getElementById('reviewOverlay'); if (!o) return { missing: true }; const cs = getComputedStyle(o); const visible = !o.hidden && cs.display !== 'none' && o.getBoundingClientRect().width > 200; const c = d.getElementById('reviewClose'); if (c) c.click(); return { visible: visible, closed: o.hidden }; })()");
  check('review room overlay opens and closes inside the standalone shell', reviewOv.visible && reviewOv.closed, JSON.stringify(reviewOv));

  // Speaking lab passage picker.
  await goto('/speaking/');
  await c.waitFor("!!document.querySelector('.tool-embed-frame').contentDocument.getElementById('rcPassageSelect')", 8000);
  const speak = await ev("(() => { const d = document.querySelector('.tool-embed-frame').contentDocument; const s = d.getElementById('rcPassageSelect'); if (!s || s.options.length < 2) return { error: 'missing' }; s.value = 'science-2'; s.dispatchEvent(new Event('change', { bubbles: true })); return { value: s.value, text: (d.getElementById('rcExpected') || {}).value || '' }; })()");
  check('speaking lab picks up the chosen reading passage', speak.value === 'science-2' && /Photosynthesis/.test(speak.text), JSON.stringify({ value: speak.value }));

  // Workspace links.
  await goto('/');
  const ws = await ev("(() => { const links = {}; document.querySelectorAll('.side-nav-item[data-href]').forEach(b => { links[b.dataset.pageLink] = b.dataset.href; }); return { links: links, toolsTile: !!document.querySelector('.zs-tool-tile[data-zs-tool=diagrams]'), allToolsLink: !!document.querySelector('a[href=\"/tools/\"]') || !!document.querySelector('#zsToolsMoreBtn') }; })()");
  check('workspace routes moved tools to standalone URLs',
    ['diagrams', 'numbers', 'review', 'practice', 'vocabulary', 'plan', 'library', 'sources', 'writing', 'speaking'].every(s => ws.links[s] === '/' + s + '/') && ws.allToolsLink,
    JSON.stringify(ws.links));

  // Mobile app fit for a couple of pages.
  await c.viewport(390, 844, true, 3);
  for (const slug of ['diagrams', 'sql', 'writing']) {
    await goto('/' + slug + '/');
    await sleep(600);
    const m = await ev("(() => ({ docW: document.documentElement.scrollWidth, vw: innerWidth, top: Math.round((document.querySelector('.tool-top') || {}).getBoundingClientRect ? document.querySelector('.tool-top').getBoundingClientRect().height : 0) }))()");
    check('mobile fit 390px: ' + slug, m.docW <= m.vw + 1 && m.top <= 64, JSON.stringify(m));
  }
  await goto('/whiteboard/');
  await sleep(600);
  const wbMobile = await ev("(() => { const r = document.getElementById('zsWhiteboard').getBoundingClientRect(); return { docW: document.documentElement.scrollWidth, vw: innerWidth, panelTop: Math.round(r.top), panelBottom: Math.round(r.bottom), panelW: Math.round(r.width), parent: document.getElementById('zsWhiteboard').parentElement.id }; })()");
  check('whiteboard mounts in the main page below the header at 390px',
    wbMobile.docW <= wbMobile.vw + 1 && wbMobile.panelTop >= 60 && wbMobile.panelTop <= 140 && wbMobile.panelW >= 340 && wbMobile.parent === 'whiteboardApp',
    JSON.stringify(wbMobile));
  await c.viewport(1440, 900, false, 1);

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  console.log('Net failures: ' + JSON.stringify(c.netFail.slice(0, 8)));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA FATAL', e); process.exit(2); });
