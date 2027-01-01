#!/usr/bin/env node
/* Standalone Zivo Audiobooks QA at /audiobooks/: public landing, standalone app
   shell, appearance control, mobile fit and cross-links. The app API is mocked
   in-page so the check runs without seeding Postgres or synthesizing audio. */
const { connect, sleep } = require('./qa_lib.js');

let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }

const MOCK_FETCH = `
(function () {
  var realFetch = window.fetch.bind(window);
  var book = {
    id: 101, title: 'How Weather Works', author: 'Zivo QA', source_kind: 'text',
    source_label: 'Pasted text', mode: 'verbatim', language: 'en', voice: 'arthur',
    status: 'ready', cleanup: 'ai', total_chapters: 2, ready_chapters: 2,
    duration_sec: 1520, estimated_duration_sec: 1520, progress: 100,
    chapter_index: 0, position_sec: 0, error: '',
    chapters: [
      { idx: 0, title: 'Rain', status: 'ready', duration_sec: 860, audio_url: '/api/audiobooks/101/chapters/0/audio', has_study: false, skipped: false, cleanup: {} },
      { idx: 1, title: 'Snow', status: 'ready', duration_sec: 660, audio_url: '/api/audiobooks/101/chapters/1/audio', has_study: false, skipped: false, cleanup: {} }
    ]
  };
  var caps = {
    available: true, ai_cleanup_available: true, upload_max_bytes: 314572800,
    modes: [
      { id: 'verbatim', label: 'Read as written', description: 'Faithful narration of the cleaned text.' },
      { id: 'study', label: 'Study edition', description: 'Adds a short intro, spoken recap, key terms and one quick check per chapter.' }
    ],
    languages: [{ code: 'en', label: 'English', default_voice: 'arthur', voices: [{ id: 'arthur', label: 'Arthur' }] }],
    voices: [{ id: 'arthur', label: 'Arthur' }],
    limits: { max_chars: 1200000, chars_per_second: 15, upload_max_bytes: 314572800 }
  };
  function response(data) {
    return Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  }
  window.fetch = function (url, opts) {
    var u = String(url || '');
    if (u.indexOf('/api/audiobooks?limit=') === 0) return response({ ok: true, books: [book], capabilities: caps });
    if (u.indexOf('/api/audiobooks/capabilities') === 0) return response(Object.assign({ ok: true }, caps));
    if (u.indexOf('/api/audiobooks/101') === 0 && (!opts || !opts.method || String(opts.method).toUpperCase() === 'GET')) return response({ ok: true, book: book });
    if (u.indexOf('/api/documents') === 0) return response({ ok: true, documents: [] });
    if (u.indexOf('/api/auth/me') === 0) return response({ ok: true, auth_enabled: true, authenticated: true, user: { name: 'QA Learner', email: 'qa@example.com' } });
    return realFetch(url, opts);
  };
})();
`;

async function main() {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_audiobooks_standalone_qa' });
  const { ev, send } = c;
  await send('Page.addScriptToEvaluateOnNewDocument', { source: MOCK_FETCH });
  async function goto(urlPath) {
    await send('Page.navigate', { url: c.APP + urlPath });
    await c.waitFor("document.readyState === 'complete'", 10000);
    await sleep(360);
  }

  // Public landing.
  await goto('/audiobooks/?preview=landing');
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");
  await goto('/audiobooks/?preview=landing');
  const landingOk = await c.waitFor("document.querySelector('.ab-land') && document.querySelector('.ab-hero h1')", 6000);
  const landing = await ev("(() => { const start = document.querySelector('.ab-hero-cta a'); return { title: document.title, brand: (document.querySelector('.ab-brand-prod') || {}).textContent || '', h1: document.querySelectorAll('h1').length, h1Text: (document.querySelector('.ab-hero h1') || {}).textContent || '', faqs: document.querySelectorAll('.ab-faq details').length, art: !!document.querySelector('.ab-player-art'), startHref: start ? start.getAttribute('href') : '', notes: !!document.querySelector('a[href=\"/notes/\"]'), mcq: !!document.querySelector('a[href=\"/mcq/\"]'), fileShare: !!document.querySelector('a[href=\"/file-share/\"]'), theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, sidebar: !!document.getElementById('historySidebar') }; })()");
  check('public landing renders the standalone audiobooks product page at /audiobooks/',
    landingOk && landing.title === 'Zivo Audiobooks | Any book or text to a narrated audiobook' &&
    landing.brand === 'AUDIOBOOKS' && landing.h1 === 1 && landing.h1Text.includes('narrated audiobook out') &&
    landing.faqs === 6 && landing.art && landing.startHref === '/login?next=%2Faudiobooks%2F' &&
    landing.notes && landing.mcq && landing.fileShare && landing.theme === 'light' &&
    landing.docW <= landing.vw + 1 && !landing.sidebar, JSON.stringify(landing));
  await c.shot('standalone_landing_light');

  const landingTheme = await ev("(() => { const btn = document.querySelector('.ab-top-actions [data-audiobooks-theme-toggle]'); btn.click(); const dark = document.documentElement.dataset.themePref; btn.click(); const auto = document.documentElement.dataset.themePref; try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {} return { dark: dark, auto: auto }; })()");
  check('landing appearance toggle cycles light to dark to auto', landingTheme.dark === 'dark' && landingTheme.auto === 'auto', JSON.stringify(landingTheme));

  await c.viewport(390, 844, true, 3);
  await goto('/audiobooks/?preview=landing');
  await c.waitFor("!!document.querySelector('.ab-land')", 4000);
  const landMobile = await ev("(() => { const menu = document.querySelector('.ab-menu-btn'); menu.click(); const nav = document.getElementById('abMenu'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; const docW = document.documentElement.scrollWidth; const vw = innerWidth; menu.click(); return { open: open, closed: !nav.classList.contains('is-open'), docW: docW, vw: vw }; })()");
  check('landing mobile menu opens and closes with no horizontal overflow', landMobile.open && landMobile.closed && landMobile.docW <= landMobile.vw + 1, JSON.stringify(landMobile));
  await c.shot('standalone_landing_mobile_light');

  // Standalone app shell.
  await c.viewport(1440, 900, false, 1);
  await goto('/audiobooks/');
  const appOk = await c.waitFor("document.body.dataset.surface === 'audiobooks' && window.ZivoAudiobooks && ZivoAudiobooks.state().loaded && !!document.querySelector('.ab-studio')", 10000);
  await sleep(280);
  const shell = await ev("(() => { const st = ZivoAudiobooks.state(); const acc = document.querySelector('[data-audiobooks-account]'); return { surface: document.body.dataset.surface, title: document.title, brand: (document.querySelector('.ab-brand-prod') || {}).textContent || '', navCurrent: (document.querySelector('.ab-nav a.is-current') || {}).textContent || '', tabs: document.querySelectorAll('.ab-tab').length, modes: document.querySelectorAll('.ab-mode').length, cards: document.querySelectorAll('#abBookList .ab-book').length, bookTitle: (document.querySelector('.ab-book-title') || {}).textContent || '', refresh: !!document.getElementById('abRefreshTopBtn'), standaloneBtn: !!document.getElementById('abStandaloneBtn'), themeToggle: !!document.querySelector('[data-audiobooks-theme-toggle]'), account: acc ? acc.textContent : '', notes: !!document.querySelector('.ab-nav a[href=\"/notes/\"]'), mcq: !!document.querySelector('.ab-nav a[href=\"/mcq/\"]'), fileShare: !!document.querySelector('.ab-nav a[href=\"/file-share/\"]'), sidebar: !!document.getElementById('historySidebar'), composer: !!document.querySelector('.composer-wrap'), toast: !!document.getElementById('toast'), docW: document.documentElement.scrollWidth, vw: innerWidth, bodyBg: getComputedStyle(document.body).backgroundColor }; })()");
  check('standalone app mounts the audiobook studio without workspace chrome',
    appOk && shell.surface === 'audiobooks' && shell.title === 'Audiobooks | Zivo Audiobooks' &&
    shell.brand === 'AUDIOBOOKS' && shell.navCurrent === 'Audiobooks' && shell.tabs === 3 &&
    shell.modes === 2 && shell.cards === 1 && shell.bookTitle === 'How Weather Works' &&
    shell.refresh && !shell.standaloneBtn && shell.themeToggle && shell.account.indexOf('QA') >= 0 &&
    shell.notes && shell.mcq && shell.fileShare && !shell.sidebar && !shell.composer &&
    shell.toast && shell.docW <= shell.vw + 1 && shell.bodyBg === 'rgb(246, 245, 240)',
    JSON.stringify(shell));
  await c.shot('standalone_app_light');

  // Dark theme persists on the app shell.
  await ev("try { localStorage.setItem('zivo-theme', 'dark'); } catch (e) {}");
  await goto('/audiobooks/');
  const darkReady = await c.waitFor("document.body.dataset.surface === 'audiobooks' && window.ZivoAudiobooks && ZivoAudiobooks.state().loaded && !!document.querySelector('.ab-studio')", 9000);
  await sleep(260);
  const dark = await ev("(() => ({ theme: document.documentElement.dataset.theme, bodyBg: getComputedStyle(document.body).backgroundColor, panelBg: getComputedStyle(document.querySelector('.ab-panel')).backgroundColor, docW: document.documentElement.scrollWidth, vw: innerWidth }))()");
  check('standalone app dark theme styles the panel and fits the viewport', darkReady && dark.theme === 'dark' && dark.bodyBg === 'rgb(17, 19, 16)' && dark.panelBg !== dark.bodyBg && dark.docW <= dark.vw + 1, JSON.stringify(dark));
  await c.shot('standalone_app_dark');

  // Mobile dark fit and menu.
  await c.viewport(390, 844, true, 3);
  await goto('/audiobooks/');
  const mobOk = await c.waitFor("document.body.dataset.surface === 'audiobooks' && window.ZivoAudiobooks && ZivoAudiobooks.state().loaded && !!document.querySelector('.ab-studio')", 9000);
  await sleep(280);
  const mobile = await ev("(() => { const menu = document.querySelector('.ab-menu-btn'); menu.click(); const nav = document.getElementById('audiobooksNav'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; menu.click(); const panel = document.querySelector('.ab-panel').getBoundingClientRect(); const card = document.querySelector('#abBookList .ab-book').getBoundingClientRect(); return { open: open, closed: !nav.classList.contains('is-open'), theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, panelW: Math.round(panel.width), panelLeft: Math.round(panel.left), cardW: Math.round(card.width), cardLeft: Math.round(card.left), topH: Math.round(document.querySelector('.ab-top').getBoundingClientRect().height) }; })()");
  check('standalone app fits at 390 px in dark mode with a working menu',
    mobOk && mobile.open && mobile.closed && mobile.theme === 'dark' && mobile.docW <= mobile.vw + 1 &&
    mobile.panelW <= mobile.vw && mobile.panelLeft >= 0 && mobile.cardW <= mobile.vw && mobile.cardLeft >= 0 && mobile.topH <= 58,
    JSON.stringify(mobile));
  await c.shot('standalone_app_mobile_dark');

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  const badNet = c.netFail.filter(x => !/\/api\/audiobooks\/\d+$/.test(x));
  check('no failed network requests', badNet.length === 0, badNet.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA FATAL', e); process.exit(2); });
