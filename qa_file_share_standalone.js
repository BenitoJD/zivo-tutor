#!/usr/bin/env node
/* Standalone Zivo File share QA at /file-share/: public landing, uploader app
   shell, appearance control, mobile fit and cross-links. */
const { connect, sleep } = require('./qa_lib.js');

let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }

async function main() {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_file_share_standalone_qa' });
  const { ev } = c;
  async function goto(urlPath) {
    await c.send('Page.navigate', { url: c.APP + urlPath });
    await c.waitFor("document.readyState === 'complete'", 10000);
    await sleep(320);
  }

  // Public landing.
  await goto('/file-share/');
  await ev("try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {}");
  await goto('/file-share/');
  const landingOk = await c.waitFor("document.querySelector('.fh-land') && document.querySelector('.fh-hero h1')", 6000);
  const landing = await ev("(() => { const ctas = [...document.querySelectorAll('.fh-hero-cta a')]; return { title: document.title, brand: (document.querySelector('.fh-brand-prod') || {}).textContent || '', h1: document.querySelectorAll('h1').length, h1Text: (document.querySelector('.fh-hero h1') || {}).textContent || '', faqs: document.querySelectorAll('.fh-faq details').length, ctaHref: ctas[0] ? ctas[0].getAttribute('href') : '', notes: !!document.querySelector('a[href=\"/notes/\"]'), mcq: !!document.querySelector('a[href=\"/mcq/\"]'), theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, sidebar: !!document.getElementById('historySidebar') }; })()");
  check('public landing renders the standalone file share product page at /file-share/',
    landingOk && landing.title === 'Zivo File share | Send files with a link that expires' &&
    landing.brand === 'FILE SHARE' && landing.h1 === 1 && landing.h1Text.includes('cleans up after itself') &&
    landing.faqs === 6 && landing.ctaHref === '/file-share/app/' && landing.notes && landing.mcq &&
    landing.theme === 'light' && landing.docW <= landing.vw + 1 && !landing.sidebar,
    JSON.stringify(landing));
  await c.shot('standalone_landing_light');

  const landingTheme = await ev("(() => { const btn = document.querySelector('.fh-top-actions [data-file-share-theme-toggle]'); btn.click(); const dark = document.documentElement.dataset.themePref; btn.click(); const auto = document.documentElement.dataset.themePref; try { localStorage.setItem('zivo-theme', 'light'); } catch (e) {} return { dark: dark, auto: auto }; })()");
  check('landing appearance toggle cycles light to dark to auto', landingTheme.dark === 'dark' && landingTheme.auto === 'auto', JSON.stringify(landingTheme));

  await c.viewport(390, 844, true, 3);
  await goto('/file-share/');
  await c.waitFor("!!document.querySelector('.fh-land')", 4000);
  const landMobile = await ev("(() => { const menu = document.querySelector('.fh-menu-btn'); menu.click(); const nav = document.getElementById('fhMenu'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; const docW = document.documentElement.scrollWidth; const vw = innerWidth; menu.click(); return { open: open, closed: !nav.classList.contains('is-open'), docW: docW, vw: vw }; })()");
  check('landing mobile menu opens and closes with no horizontal overflow', landMobile.open && landMobile.closed && landMobile.docW <= landMobile.vw + 1, JSON.stringify(landMobile));
  await c.shot('standalone_landing_mobile_light');

  // Standalone uploader app shell.
  await c.viewport(1440, 900, false, 1);
  await goto('/file-share/app/');
  const appOk = await c.waitFor("document.body.getAttribute('data-zivo-file-share') === 'upload' && !!document.getElementById('fsUploadCard')", 8000);
  const shell = await ev("(() => { return { surface: document.body.dataset.surface, title: document.title, brand: (document.querySelector('.fs-product-brand-prod') || {}).textContent || '', drop: !!document.getElementById('fsDrop'), input: !!document.getElementById('fsFileInput'), shareBtn: !!document.getElementById('fsShareBtn'), navCurrent: (document.querySelector('.fs-product-nav a.is-current') || {}).textContent || '', notes: !!document.querySelector('.fs-product-nav a[href=\"/notes/\"]'), mcq: !!document.querySelector('.fs-product-nav a[href=\"/mcq/\"]'), themeToggle: !!document.querySelector('[data-file-share-theme-toggle]'), sidebar: !!document.getElementById('historySidebar'), composer: !!document.querySelector('.composer-wrap'), docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('standalone app shell mounts the uploader without workspace chrome',
    appOk && shell.surface === 'file-share' && shell.title === 'File share | Zivo File share' &&
    shell.brand === 'FILE SHARE' && shell.drop && shell.input && shell.shareBtn &&
    shell.navCurrent === 'Upload files' && shell.notes && shell.mcq && shell.themeToggle &&
    !shell.sidebar && !shell.composer && shell.docW <= shell.vw + 1,
    JSON.stringify(shell));
  await c.shot('standalone_app_light');

  // Dark theme persists on the app shell.
  await ev("try { localStorage.setItem('zivo-theme', 'dark'); } catch (e) {}");
  await goto('/file-share/app/');
  await c.waitFor("document.body.getAttribute('data-zivo-file-share') === 'upload'", 6000);
  const dark = await ev("(() => ({ theme: document.documentElement.dataset.theme, docW: document.documentElement.scrollWidth, vw: innerWidth, cardBg: getComputedStyle(document.getElementById('fsUploadCard')).backgroundColor }))()");
  check('app shell dark theme fits the viewport and styles the upload card', dark.theme === 'dark' && dark.docW <= dark.vw + 1 && dark.cardBg !== 'rgba(0, 0, 0, 0)', JSON.stringify(dark));
  await c.shot('standalone_app_dark');

  // Mobile app shell.
  await c.viewport(390, 844, true, 3);
  await goto('/file-share/app/');
  const mobOk = await c.waitFor("document.body.getAttribute('data-zivo-file-share') === 'upload'", 6000);
  await sleep(250);
  const mobile = await ev("(() => { const menu = document.querySelector('.fs-menu-btn'); menu.click(); const nav = document.getElementById('fileShareNav'); const open = nav.classList.contains('is-open') && menu.getAttribute('aria-expanded') === 'true'; menu.click(); const card = document.getElementById('fsUploadCard').getBoundingClientRect(); return { open: open, closed: !nav.classList.contains('is-open'), docW: document.documentElement.scrollWidth, vw: innerWidth, cardW: Math.round(card.width), cardLeft: Math.round(card.left) }; })()");
  check('app shell fits at 390 px with a working menu', mobOk && mobile.open && mobile.closed && mobile.docW <= mobile.vw + 1 && mobile.cardW <= 370 && mobile.cardLeft >= 0, JSON.stringify(mobile));
  await c.shot('standalone_app_mobile_dark');

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA FATAL', e); process.exit(2); });
