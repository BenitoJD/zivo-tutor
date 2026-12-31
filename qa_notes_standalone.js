#!/usr/bin/env node
/* Standalone Zivo Notes QA at /notes/: public landing, standalone app shell,
   generation, autosave, real PDF/PNG export, dark and mobile fit. */
const path = require('path');
const cp = require('child_process');
const { connect, sleep } = require('./qa_lib.js');

const ROOT = __dirname;
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
function seedDb(script) {
  return cp.execFileSync(path.join(ROOT, '.venv/bin/python'), ['-c', script], {
    cwd: ROOT,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }),
    encoding: 'utf8'
  }).trim();
}
const CLEAN_SQL = "import history_db\nhistory_db.init_db()\nwith history_db._connect() as c:\n    c.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')\n";

async function main() {
  seedDb("import history_db, json\nhistory_db.init_db()\nwith history_db._connect() as c:\n    c.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')\nn = history_db.save_note(title='Photosynthesis starter', subtitle='How plants make food', source_kind='text', source_label='Pasted notes', mode='detailed', style='student', paper='ruled', kind='notes', content={'title':'Photosynthesis starter','subtitle':'How plants make food','sections':[{'heading':'Light capture','points':['Chlorophyll absorbs light energy.','Water is split into oxygen and hydrogen.']},{'heading':'Sugar building','points':['Carbon dioxide is fixed into glucose.']}]})\nprint(json.dumps({'id': n['id']}))");
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_notes_standalone_qa' });
  const { ev } = c;
  async function goto(urlPath) {
    await c.send('Page.navigate', { url: c.APP + urlPath });
    await c.waitFor("document.readyState === 'complete'", 10000);
    await sleep(320);
  }

  // ── Public landing ───────────────────────────────────────────────────
  await goto('/notes/?preview=landing');
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");
  await goto('/notes/?preview=landing');
  const landingOk = await c.waitFor("document.querySelector('.n-land') && document.querySelector('.n-hero h1')", 6000);
  const landing = await ev("(() => { const startLinks = [...document.querySelectorAll('[data-notes-start]')]; return { title: document.title, brand: (document.querySelector('.n-brand-prod') || {}).textContent || '', h1: document.querySelectorAll('h1').length, h1Text: (document.querySelector('.n-hero h1') || {}).textContent || '', faqs: document.querySelectorAll('.n-faq details').length, paper: !!document.querySelector('.n-paper'), startCount: startLinks.length, startHref: startLinks[0] ? startLinks[0].getAttribute('href') : '', signin: (document.querySelector('.n-signin') || {}).getAttribute('href') || '', theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, sidebar: !!document.getElementById('historySidebar') }; })()");
  check('public landing renders the standalone notes product page at /notes/', landingOk && landing.title === 'Zivo Notes | Any source to handwritten notes and PDF' && landing.brand === 'NOTES' && landing.h1 === 1 && landing.h1Text.includes('Handwritten notes out') && landing.faqs === 6 && landing.paper && landing.startCount >= 3 && landing.startHref === '/login?next=%2Fnotes%2F' && landing.signin === '/login?next=%2Fnotes%2F' && landing.theme === 'light' && landing.docW <= landing.vw + 1 && !landing.sidebar, JSON.stringify(landing));
  await c.shot('standalone_landing_light');

  const landingTheme = await ev("(() => { const btn = document.querySelector('.n-top-actions [data-notes-theme-toggle]'); btn.click(); const dark = document.documentElement.dataset.themePref; btn.click(); const auto = document.documentElement.dataset.themePref; try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {} return { dark: dark, auto: auto }; })()");
  check('landing appearance toggle cycles light to dark to auto', landingTheme.dark === 'dark' && landingTheme.auto === 'auto', JSON.stringify(landingTheme));

  await c.viewport(390, 844, true, 3);
  await goto('/notes/?preview=landing');
  await c.waitFor("!!document.querySelector('.n-land')", 4000);
  const landMobile = await ev("(() => { const menu = document.querySelector('.n-menu-btn'); menu.click(); const nav = document.getElementById('nMenu'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; const r = document.querySelector('.n-paper').getBoundingClientRect(); const docW = document.documentElement.scrollWidth; const vw = innerWidth; menu.click(); return { open: open, closed: !nav.classList.contains('is-open'), paperW: Math.round(r.width), paperLeft: Math.round(r.left), docW: docW, vw: vw, title: document.title }; })()");
  check('landing mobile menu opens and closes with no horizontal overflow', landMobile.open && landMobile.closed && landMobile.paperW <= 390 && landMobile.paperLeft >= 0 && landMobile.docW <= landMobile.vw + 1, JSON.stringify(landMobile));
  await ev("document.querySelector('.n-menu-btn').click()");
  await sleep(120);
  await c.shot('standalone_landing_mobile_light');
  await ev("document.querySelector('.n-menu-btn').click()");

  // ── Standalone app shell ─────────────────────────────────────────────
  await c.viewport(1440, 900, false, 1);
  await goto('/notes/');
  const booted = await c.waitFor("document.body.dataset.surface === 'notes' && document.body.dataset.page === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 10000);
  await sleep(300);
  const shell = await ev("(() => { const st = ZivoNotes.state(); const pdf = document.getElementById('nsPdfBtn'); return { surface: document.body.dataset.surface, title: document.title, brand: (document.querySelector('.notes-brand-prod') || {}).textContent || '', navCurrent: (document.querySelector('.notes-nav a.is-current') || {}).textContent || '', tabs: document.querySelectorAll('.ns-tab').length, kinds: document.querySelectorAll('.ns-seg-btn').length, modes: document.querySelectorAll('.ns-mode').length, styles: document.querySelectorAll('.ns-style-opt').length, papers: document.querySelectorAll('.ns-paper-opt').length, saved: document.querySelectorAll('.ns-note-card').length, currentTitle: st.current && st.current.title, editables: document.querySelectorAll('#nsPaper [contenteditable=true]').length, newSheet: !!document.getElementById('nsNewSheetBtn'), refresh: !!document.getElementById('nsRefreshBtn'), pdfText: pdf && pdf.textContent.trim(), pdfPrimary: pdf && pdf.classList.contains('is-primary'), png: !!document.getElementById('nsPngBtn'), copy: !!document.getElementById('nsCopyBtn'), addSection: !!document.getElementById('nsAddSectionBtn'), quizBtn: !!document.getElementById('nsQuizBtn'), flashcardsBtn: !!document.getElementById('nsFlashcardsBtn'), accountHidden: !!document.querySelector('[data-notes-account]') && document.querySelector('[data-notes-account]').hidden, sidebar: !!document.getElementById('historySidebar'), composer: !!document.querySelector('.composer-wrap'), toast: !!document.getElementById('toast'), docW: document.documentElement.scrollWidth, vw: innerWidth, bodyBg: getComputedStyle(document.body).backgroundColor }; })()");
  check('standalone app mounts the notes studio without workspace chrome', booted && shell.surface === 'notes' && shell.title === 'Notes studio | Zivo Notes' && shell.brand === 'NOTES' && shell.navCurrent === 'Notes studio' && shell.tabs === 3 && shell.kinds === 4 && shell.modes === 3 && shell.styles === 16 && shell.papers === 8 && shell.saved === 1 && shell.currentTitle === 'Photosynthesis starter' && shell.editables >= 7 && shell.newSheet && shell.refresh && shell.pdfText === 'Download PDF' && shell.pdfPrimary && shell.png && shell.copy && shell.addSection && !shell.quizBtn && !shell.flashcardsBtn && shell.accountHidden && !shell.sidebar && !shell.composer && shell.toast && shell.docW <= shell.vw + 1 && shell.bodyBg === 'rgb(246, 245, 240)', JSON.stringify(shell));
  await c.shot('standalone_app_light');

  // Restyle and autosave through the real API.
  await ev("document.querySelector('.ns-style-opt[data-ns-style=formal]').click()");
  await sleep(160);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=cornell]').click()");
  await sleep(160);
  await ev("document.querySelector('.ns-mode[data-ns-mode=exam]').click()");
  await sleep(160);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=revision]').click()");
  const savedStyles = await c.waitFor("(() => { const st = ZivoNotes.state(); const p = document.querySelector('.ns-paper'); return !st.saving && !st.dirty && p.classList.contains('ns-style-formal') && p.classList.contains('ns-paper-cornell') && p.classList.contains('ns-kind-revision') && st.options.mode === 'exam'; })()", 5000);
  const styleSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => ({ style: d.notes[0].style, paper: d.notes[0].paper, mode: d.notes[0].mode, kind: d.notes[0].kind }))");
  check('style, paper, mode and kind update the paper and persist from the standalone shell', savedStyles && styleSaved.style === 'formal' && styleSaved.paper === 'cornell' && styleSaved.mode === 'exam' && styleSaved.kind === 'revision', JSON.stringify(styleSaved));

  await ev("(() => { const t = document.getElementById('nsTitleEdit'); t.focus(); t.textContent = 'Photosynthesis: light to sugar'; t.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const savedTitle = await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  const editSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => ({ title: d.notes[0].content.title, preview: document.getElementById('nsPreviewTitle').textContent }))");
  check('inline edits on the paper autosave from the standalone shell', savedTitle && editSaved.title === 'Photosynthesis: light to sugar' && editSaved.preview === 'Photosynthesis: light to sugar', JSON.stringify(editSaved));

  // Generate notes from pasted text (mocked Pi response) and verify the PDF export.
  await ev(`(() => {
    window.__nsOrigFetch = window.fetch.bind(window);
    window.__nsGenPayloads = [];
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/notes/generate') === 0) {
        const payload = JSON.parse(opts.body || '{}');
        window.__nsGenPayloads.push(payload);
        const content = { title: 'Saturn handwritten notes', subtitle: 'Gas giant study sheet', sections: [
          { heading: 'Size and place', points: ['Saturn is the second largest planet.', 'It is a gas giant with bright rings.'] },
          { heading: 'Density', points: ['Saturn is less dense than water.'] }
        ] };
        const note = { id: 9901, title: content.title, subtitle: content.subtitle, source_kind: payload.source_kind, source_label: 'Pasted notes', source_url: '', source_document_id: null, mode: payload.mode, style: payload.style, paper: payload.paper, kind: payload.kind, content: content, updated_at: new Date().toISOString() };
        return Promise.resolve(new Response(JSON.stringify({ ok: true, note: note, seconds: 1.2 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return window.__nsOrigFetch(url, opts);
    };
  })()`);
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await sleep(220);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=text]').click()");
  await sleep(120);
  await ev("(() => { const ta = document.getElementById('nsTextInput'); ta.value = 'Saturn is the second largest planet and a gas giant. Its rings are made of ice and rock, and its average density is less than water.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.querySelector('.ns-style-opt[data-ns-style=student]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=ruled]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-mode[data-ns-mode=detailed]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=notes]').click()");
  await sleep(100);
  await ev("document.getElementById('nsGenerateBtn').click()");
  const genDone = await c.waitFor("(() => { const st = ZivoNotes.state(); return !st.busy && st.current && st.current.title === 'Saturn handwritten notes' && document.querySelector('#nsPaper').classList.contains('ns-style-student') && document.querySelector('#nsPaper').classList.contains('ns-paper-ruled'); })()", 5000);
  const genState = await ev("(() => ({ payload: window.__nsGenPayloads[0], status: document.getElementById('nsStatus').textContent, sections: document.querySelectorAll('#nsPaper .ns-section').length, points: document.querySelectorAll('#nsPaper .ns-point-row').length, pdfText: document.getElementById('nsPdfBtn').textContent.trim(), pdfPrimary: document.getElementById('nsPdfBtn').classList.contains('is-primary') }))()");
  check('pasted text generates notes in the standalone studio', genDone && genState.payload && genState.payload.source_kind === 'text' && genState.payload.kind === 'notes' && genState.payload.style === 'student' && genState.payload.paper === 'ruled' && genState.payload.text.includes('Saturn is the second largest') && genState.sections === 2 && genState.points === 3 && /ready/i.test(genState.status) && genState.pdfText === 'Download PDF' && genState.pdfPrimary, JSON.stringify(genState));

  const pdf = await ev(`(async () => {
    const origCreate = URL.createObjectURL, origRevoke = URL.revokeObjectURL, origClick = HTMLAnchorElement.prototype.click;
    let blob = null, anchor = null;
    URL.createObjectURL = function (b) { blob = b; return 'blob:qa-notes'; };
    URL.revokeObjectURL = function () {};
    HTMLAnchorElement.prototype.click = function () { anchor = { download: this.download }; };
    const ok = await ZivoNotes.exportPdf();
    URL.createObjectURL = origCreate; URL.revokeObjectURL = origRevoke; HTMLAnchorElement.prototype.click = origClick;
    const headText = blob ? await blob.slice(0, 8).text() : '';
    const full = blob ? await blob.text() : '';
    return { ok: ok, type: blob ? blob.type : '', size: blob ? blob.size : 0, headText: headText, pagesInPdf: full.split(' /Type /Page ').length - 1, download: anchor ? anchor.download : '', toast: document.getElementById('toast').textContent, pages: ZivoNotes.pageCount() };
  })()`);
  check('Download PDF produces a real written-format PDF file', pdf.ok && pdf.type === 'application/pdf' && pdf.size > 15000 && pdf.headText.indexOf('%PDF-1.4') === 0 && pdf.pages >= 1 && pdf.pagesInPdf >= 1 && /\.pdf$/.test(pdf.download) && /^zivo-notes-/.test(pdf.download) && pdf.toast === 'PDF downloaded', JSON.stringify(pdf));

  const png = await ev(`(async () => {
    const origCreate = URL.createObjectURL, origRevoke = URL.revokeObjectURL, origClick = HTMLAnchorElement.prototype.click;
    let blob = null, anchor = null;
    URL.createObjectURL = function (b) { blob = b; return 'blob:qa-notes'; };
    URL.revokeObjectURL = function () {};
    HTMLAnchorElement.prototype.click = function () { anchor = { download: this.download }; };
    const ok = await ZivoNotes.exportPng();
    URL.createObjectURL = origCreate; URL.revokeObjectURL = origRevoke; HTMLAnchorElement.prototype.click = origClick;
    const head = blob ? Array.from(new Uint8Array(await blob.slice(0, 8).arrayBuffer())) : [];
    return { ok: ok, type: blob ? blob.type : '', size: blob ? blob.size : 0, head: head, download: anchor ? anchor.download : '', toast: document.getElementById('toast').textContent };
  })()`);
  check('PNG export still produces a real PNG image', png.ok && png.type === 'image/png' && png.size > 20000 && png.head.slice(0, 4).join(',') === '137,80,78,71' && /\.png$/.test(png.download) && png.toast === 'PNG downloaded', JSON.stringify(png));

  // Dark theme on desktop.
  await ev("try { localStorage.setItem('zivo-theme', 'dark'); } catch (e) {}");
  await goto('/notes/');
  const darkReady = await c.waitFor("document.body.dataset.surface === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 9000);
  await sleep(260);
  const dark = await ev("(() => ({ ready: !!document.querySelector('.ns-paper'), theme: document.documentElement.dataset.theme, bodyBg: getComputedStyle(document.body).backgroundColor, panelBg: getComputedStyle(document.querySelector('.ns-panel')).backgroundColor, paperBg: getComputedStyle(document.querySelector('.ns-paper')).backgroundColor, docW: document.documentElement.scrollWidth, vw: innerWidth }))()");
  check('standalone app dark theme keeps the paper readable and fits the viewport', darkReady && dark.ready && dark.theme === 'dark' && dark.bodyBg === 'rgb(17, 19, 16)' && dark.panelBg !== dark.paperBg && dark.docW <= dark.vw + 1, JSON.stringify(dark));
  await c.shot('standalone_app_dark');

  // Mobile dark fit and menu.
  await c.viewport(390, 844, true, 3);
  await goto('/notes/');
  const mobReady = await c.waitFor("document.body.dataset.surface === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 9000);
  await sleep(300);
  const mobile = await ev("(() => { const paper = document.querySelector('.ns-paper'); const r = paper.getBoundingClientRect(); const toolbar = [...document.querySelectorAll('.ns-toolbar .pg-btn')].map(b => b.getBoundingClientRect()); const menu = document.querySelector('.notes-menu-btn'); menu.click(); const nav = document.getElementById('notesNav'); const navOpen = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; menu.click(); return { ready: !!paper, theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, paperW: Math.round(r.width), paperLeft: Math.round(r.left), panelW: Math.round(document.querySelector('.ns-panel').getBoundingClientRect().width), toolbarFits: toolbar.every(b => b.right <= innerWidth + 1 && b.left >= -1), navOpen: navOpen, navClosed: !nav.classList.contains('is-open'), topH: Math.round(document.querySelector('.notes-top').getBoundingClientRect().height) }; })()");
  check('standalone app fits at 390 px in dark mode with a working menu', mobReady && mobile.ready && mobile.theme === 'dark' && mobile.docW <= mobile.vw + 1 && mobile.paperW <= 370 && mobile.paperLeft >= 0 && mobile.panelW <= mobile.vw && mobile.toolbarFits && mobile.navOpen && mobile.navClosed && mobile.topH <= 62, JSON.stringify(mobile));
  await ev("document.querySelector('.notes-menu-btn').click()");
  await sleep(150);
  await c.shot('standalone_app_mobile_dark');
  await ev("document.querySelector('.notes-menu-btn').click()");

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  check('no failed network requests', c.netFail.filter(x => !/progress\?/.test(x)).length === 0, c.netFail.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  try { seedDb(CLEAN_SQL); } catch (e) { console.log('cleanup warning', e.message); }
  process.exit(fail ? 1 : 0);
}
main().catch(async e => { console.error('QA FATAL', e); try { seedDb(CLEAN_SQL); } catch (err) {} process.exit(2); });
