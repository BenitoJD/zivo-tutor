#!/usr/bin/env node
/* Login page UI QA for the full-bleed editorial sign-in page.
 * Verifies gallery carousel, theme toggle, access request states, error + next
 * preservation, 1440 desktop and 390/280 mobile fit, readable contrast and zero
 * console/network errors. Requires Zivo on ZIVO_URL and Chrome CDP on CDP_URL. */
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_login_ui_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 500) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 650) : '')); }
}

const go = async (c, theme, w, h, mobile, dpr, search = '') => {
  await c.viewport(w, h, mobile, dpr);
  await c.send('Page.navigate', { url: c.APP + '/login' });
  await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.canvas h1')", 8000);
  await c.ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")}catch(e){} true");
  await c.send('Page.navigate', { url: c.APP + '/login' + search });
  const ok = await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.canvas h1') && document.documentElement.dataset.theme === " + JSON.stringify(theme), 8000);
  await sleep(220);
  return ok;
};

const SNAP = `(() => {
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const cs = (e, p) => e ? getComputedStyle(e, p || null) : null;
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
  const parseRgb = s => { const m = /rgba?\\(\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)(?:\\s*,\\s*(\\d+(?:\\.\\d+)?))?/.exec(s || ''); return m ? [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])] : null; };
  const lum = rgb => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]); };
  const contrast = (a, b) => { if (!a || !b) return 0; const l1 = lum(a), l2 = lum(b); return +((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)).toFixed(2); };
  const canvas = q('.canvas'), gallery = q('.gallery'), auth = q('.auth'), main = q('.auth-main'), h1 = q('h1'), lead = q('.lead');
  const google = q('.google-btn'), guest = q('#guestContinue'), toggle = q('#accessToggle'), form = q('#accessForm'), err = q('#authError');
  const home = q('.home-link'), themeBtn = q('#themeToggle'), footer = q('.auth-footer'), legal = q('.legal');
  const imgs = qa('[data-scene-img]'), caps = qa('[data-scene-caption]'), tabs = qa('[data-scene-btn]');
  const footLinks = qa('.foot-links a');
  const bodyCs = cs(document.body), h1Cs = cs(h1), leadCs = cs(lead), googleCs = cs(google), guestCs = cs(guest), authCs = cs(auth), galleryCs = cs(gallery), errCs = cs(err);
  const bodyBg = parseRgb(bodyCs.backgroundColor), h1Color = parseRgb(h1Cs && h1Cs.color), leadColor = parseRgb(leadCs && leadCs.color);
  const activeImgs = imgs.map(i => i.classList.contains('is-active'));
  const activeCaps = caps.map(i => i.classList.contains('is-active'));
  const activeTabs = tabs.map(i => i.classList.contains('is-active'));
  return {
    theme: document.documentElement.dataset.theme || '',
    vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight,
    canvas: rr(canvas), gallery: rr(gallery), auth: rr(auth), main: rr(main), galleryDisplay: galleryCs.display,
    sideBySide: !!(gallery && auth && gallery.getBoundingClientRect().right <= auth.getBoundingClientRect().left + 1 && Math.abs(gallery.getBoundingClientRect().top - auth.getBoundingClientRect().top) <= 2),
    bodyBg: bodyCs.backgroundColor,
    h1: h1 ? h1.textContent.replace(/\\s+/g, ' ').trim() : '', h1Color: h1Cs ? h1Cs.color : '', h1Size: h1Cs ? h1Cs.fontSize : '',
    h1Contrast: contrast(h1Color, bodyBg), lead: lead ? lead.textContent.trim() : '', leadColor: leadCs ? leadCs.color : '',
    leadContrast: contrast(leadColor, bodyBg),
    imgCount: imgs.length, tabCount: tabs.length, capCount: caps.length, activeImgs, activeCaps, activeTabs,
    counter: (q('#sceneCounter') || {}).textContent || '', sceneLabel: (q('#sceneLabel') || {}).textContent || '',
    brand: (q('.brand') || {}).textContent || '', brandHref: (q('.brand') || {}).getAttribute ? q('.brand').getAttribute('href') : null,
    googleText: google ? google.textContent.replace(/\\s+/g, ' ').trim() : '', googleHref: google ? google.getAttribute('href') : null,
    googleBox: rr(google), googleBg: googleCs ? googleCs.backgroundColor : '', googleColor: googleCs ? googleCs.color : '',
    googleVisible: !!(google && google.getBoundingClientRect().width > 0 && google.getBoundingClientRect().height >= 40),
    guestText: guest ? guest.textContent.replace(/\\s+/g, ' ').trim() : '', guestHref: guest ? guest.getAttribute('href') : null,
    guestBox: rr(guest), guestVisible: !!(guest && guest.getBoundingClientRect().width > 0 && guest.getBoundingClientRect().height >= 40),
    guestColor: guestCs ? guestCs.color : '',
    toggleText: toggle ? toggle.textContent.trim() : '', toggleAria: toggle ? toggle.getAttribute('aria-expanded') : null,
    formHidden: form ? form.hidden : null, formDisplay: form ? cs(form).display : null,
    accessBox: rr(q('.access-box')), activeId: document.activeElement ? document.activeElement.id : '',
    errorOn: err ? err.classList.contains('is-on') : false, errorDisplay: errCs ? errCs.display : null,
    errorText: err ? err.textContent.trim() : '', errorColor: errCs ? errCs.color : '',
    statusText: q('#accessStatus') ? q('#accessStatus').textContent.trim() : '', statusClass: q('#accessStatus') ? q('#accessStatus').className : '',
    submitText: q('#accessSubmit') ? q('#accessSubmit').textContent.trim() : '', submitDisabled: q('#accessSubmit') ? q('#accessSubmit').disabled : null,
    kindValue: q('#accessKind') ? q('#accessKind').value : '', formFields: qa('#accessForm input, #accessForm select, #accessForm textarea').map(el => el.id),
    homeText: home ? home.textContent.trim() : '', homeBox: rr(home), themeBtn: rr(themeBtn),
    footer: rr(footer), footLinks: footLinks.map(a => ({ text: a.textContent.trim(), href: a.getAttribute('href') })),
    legal: legal ? legal.textContent.replace(/\\s+/g, ' ').trim() : '',
    overflows: [google, guest, toggle, home, themeBtn].filter(el => { if (!el) return false; const r = el.getBoundingClientRect(); return r.width > 0 && (r.left < -1 || r.right > innerWidth + 1); }).length,
    docs: document.documentElement.scrollWidth <= innerWidth + 1
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1. Light desktop structure and layout.
    const okLight = await go(c, 'light', 1440, 900, false, 2);
    const light = await c.ev(SNAP);
    check('Light desktop renders the full-bleed gallery + auth split without overflow',
      okLight && light.theme === 'light' && light.sideBySide && light.gallery.w >= 600 && light.auth.w >= 380 &&
      light.gallery.h >= 700 && light.auth.h >= 700 && light.main.w >= 300 && light.main.w <= 420 &&
      light.overflows === 0 && light.docs && light.sw <= light.vw + 1,
      JSON.stringify({ gallery: light.gallery, auth: light.auth, main: light.main, overflows: light.overflows, docs: light.docs }));

    check('Sign-in heading and actions are present with readable light contrast',
      light.h1 === 'Sign in to Zivo.' && /Voice chats/.test(light.lead) && light.h1Contrast >= 7 && light.leadContrast >= 4.5 &&
      /Continue with Google/.test(light.googleText) && light.googleHref === '/auth/google' && light.googleVisible &&
      /Continue without signing in/.test(light.guestText) && light.guestHref === '/auth/guest' && light.guestVisible &&
      light.toggleText === 'Request access' && light.toggleAria === 'false' && light.formHidden === true &&
      light.footLinks.length === 5 && light.footLinks.every(a => a.href && a.href.startsWith('/site/')) && /By continuing you agree/.test(light.legal),
      JSON.stringify({ h1: light.h1, h1Contrast: light.h1Contrast, leadContrast: light.leadContrast, google: light.googleText, guest: light.guestText, footLinks: light.footLinks.length }));

    // 2. Gallery carousel has three real scenes and switches scenes.
    check('Gallery showcase renders three artwork scenes and three filmstrip controls',
      light.imgCount === 3 && light.tabCount === 3 && light.capCount === 3 && light.activeImgs.join(',') === 'true,false,false' &&
      light.activeCaps.join(',') === 'true,false,false' && light.counter === '01 / 03' && light.sceneLabel === 'Voice' &&
      light.brand === 'zivo' && light.brandHref === '/site/',
      JSON.stringify({ imgs: light.imgCount, tabs: light.tabCount, counter: light.counter, label: light.sceneLabel, brand: light.brand }));
    await c.ev("document.querySelector('[data-scene-btn=\"1\"]').click(); true");
    await sleep(120);
    const scene2 = await c.ev(SNAP);
    check('Filmstrip switches artwork, caption, counter and aria state to Notes',
      scene2.counter === '02 / 03' && scene2.sceneLabel === 'Notes' && scene2.activeImgs.join(',') === 'false,true,false' &&
      scene2.activeCaps.join(',') === 'false,true,false' && scene2.activeTabs.join(',') === 'false,true,false' &&
      (scene2.activeTabs[1] ? true : false) === true && await c.ev("document.querySelector('[data-scene-btn=\"1\"]').getAttribute('aria-pressed') === 'true'"),
      JSON.stringify({ counter: scene2.counter, label: scene2.sceneLabel, imgs: scene2.activeImgs, caps: scene2.activeCaps }));

    // 3. Theme toggle and dark desktop readability.
    await c.ev("document.getElementById('themeToggle').click(); true");
    await sleep(160);
    const dark = await c.ev(SNAP);
    const savedTheme = await c.ev("localStorage.getItem('zivo-theme')");
    check('Theme toggle switches to dark, persists the choice and keeps dark text readable',
      dark.theme === 'dark' && savedTheme === 'dark' && dark.bodyBg !== light.bodyBg && dark.h1Contrast >= 7 && dark.leadContrast >= 4.5 &&
      dark.googleVisible && dark.guestVisible && dark.overflows === 0 && dark.docs && dark.sw <= dark.vw + 1,
      JSON.stringify({ theme: dark.theme, saved: savedTheme, bodyBg: dark.bodyBg, h1Contrast: dark.h1Contrast, leadContrast: dark.leadContrast, googleBg: dark.googleBg, googleColor: dark.googleColor }));

    // 4. Access request disclosure, validation and submit states.
    await c.ev("document.getElementById('accessToggle').click(); true");
    await sleep(140);
    const openForm = await c.ev(SNAP);
    check('Request access opens the compact form and focuses the email field',
      openForm.toggleAria === 'true' && openForm.formHidden === false && openForm.formDisplay !== 'none' &&
      openForm.activeId === 'accessEmail' && openForm.formFields.join(',') === 'accessKind,accessEmail,accessName,accessNote,accessWebsite' &&
      openForm.submitText === 'Send request' && openForm.submitDisabled === false && openForm.overflows === 0,
      JSON.stringify({ aria: openForm.toggleAria, hidden: openForm.formHidden, active: openForm.activeId, fields: openForm.formFields }));

    await c.ev("document.getElementById('accessSubmit').click(); true");
    await sleep(160);
    const invalidForm = await c.ev(SNAP);
    check('Submitting without an email shows an inline error and returns focus to email',
      invalidForm.statusText === 'Enter a valid email address.' && invalidForm.statusClass.includes('is-error') &&
      invalidForm.activeId === 'accessEmail' && invalidForm.submitDisabled === false,
      JSON.stringify({ status: invalidForm.statusText, cls: invalidForm.statusClass, active: invalidForm.activeId }));

    await c.ev(`(() => {
      window.__loginPost = null;
      if (!window.__origFetchLogin) window.__origFetchLogin = window.fetch;
      window.fetch = function(url, opts) {
        if (String(url) === '/api/access-request') {
          try { window.__loginPost = JSON.parse((opts && opts.body) || '{}'); } catch (e) {}
          return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        return window.__origFetchLogin.apply(this, arguments);
      };
      document.getElementById('accessKind').value = 'higher_limits';
      document.getElementById('accessEmail').value = 'learner@example.com';
      document.getElementById('accessName').value = 'Asha';
      document.getElementById('accessNote').value = 'I study physics and want a higher daily limit.';
      document.getElementById('accessSubmit').click();
      return true;
    })()`);
    await c.waitFor("document.getElementById('accessSubmit').disabled === true && /Request received/.test(document.getElementById('accessStatus').textContent)", 3000);
    await sleep(100);
    const sentForm = await c.ev("({ status: document.getElementById('accessStatus').textContent, cls: document.getElementById('accessStatus').className, disabled: document.getElementById('accessSubmit').disabled, btn: document.getElementById('accessSubmit').textContent, post: window.__loginPost, note: document.getElementById('accessNote').value })");
    check('Sending an access request posts kind, email, name, note and confirms success in place',
      sentForm.status === 'Request received. We will only use this email to reply about access.' && sentForm.cls.includes('is-ok') &&
      sentForm.disabled === true && sentForm.btn === 'Request sent' && sentForm.post &&
      sentForm.post.kind === 'higher_limits' && sentForm.post.email === 'learner@example.com' && sentForm.post.name === 'Asha' &&
      sentForm.post.note === 'I study physics and want a higher daily limit.' && sentForm.post.source === 'login' && sentForm.note === '',
      JSON.stringify(sentForm));
    await c.ev("window.fetch = window.__origFetchLogin; true");

    // 5. Error + next preservation.
    const okErr = await go(c, 'light', 1440, 900, false, 2, '?error=not_allowed&next=%2Fsettings');
    const errSnap = await c.ev(SNAP);
    check('A denied sign-in shows an inline error, carries next through Google and guest links and opens the access form with waitlist kind',
      okErr && errSnap.errorOn === true && errSnap.errorDisplay !== 'none' && /not authorized for this Zivo workspace/.test(errSnap.errorText) &&
      errSnap.googleHref === '/auth/google?next=%2Fsettings' && errSnap.guestHref === '/auth/guest?next=%2Fsettings' &&
      errSnap.toggleAria === 'true' && errSnap.formHidden === false && errSnap.kindValue === 'waitlist' &&
      errSnap.overflows === 0 && errSnap.docs && errSnap.sw <= errSnap.vw + 1,
      JSON.stringify({ error: errSnap.errorText, google: errSnap.googleHref, guest: errSnap.guestHref, form: errSnap.formHidden, kind: errSnap.kindValue }));

    // 6. 390 px mobile Dark and Light fit.
    const okMobD = await go(c, 'dark', 390, 844, true, 2);
    const mobD = await c.ev(SNAP);
    check('390 px mobile Dark stacks the gallery above the sign-in panel with no overflow',
      okMobD && mobD.theme === 'dark' && !mobD.sideBySide && mobD.galleryDisplay !== 'none' && mobD.gallery.h >= 240 && mobD.gallery.w <= 391 &&
      mobD.auth.w <= 391 && mobD.h1 === 'Sign in to Zivo.' && mobD.googleVisible && mobD.guestVisible &&
      mobD.googleBox && mobD.googleBox.l >= 8 && mobD.googleBox.r <= 382 && mobD.guestBox && mobD.guestBox.l >= 8 && mobD.guestBox.r <= 382 &&
      mobD.overflows === 0 && mobD.docs && mobD.sw <= 390,
      JSON.stringify({ gallery: mobD.gallery, auth: mobD.auth, google: mobD.googleBox, guest: mobD.guestBox, overflows: mobD.overflows, docs: mobD.docs }));

    const okMobL = await go(c, 'light', 390, 844, true, 2);
    const mobL = await c.ev(SNAP);
    check('390 px mobile Light keeps the actions, access form and footer readable without overflow',
      okMobL && mobL.theme === 'light' && !mobL.sideBySide && mobL.galleryDisplay !== 'none' &&
      mobL.googleVisible && mobL.guestVisible && mobL.h1Contrast >= 7 && mobL.leadContrast >= 4.5 &&
      mobL.googleBox && mobL.googleBox.l >= 8 && mobL.googleBox.r <= 382 && mobL.guestBox && mobL.guestBox.l >= 8 && mobL.guestBox.r <= 382 &&
      mobL.footLinks.length === 5 && mobL.overflows === 0 && mobL.docs && mobL.sw <= 390,
      JSON.stringify({ theme: mobL.theme, google: mobL.googleBox, guest: mobL.guestBox, h1Contrast: mobL.h1Contrast, leadContrast: mobL.leadContrast, overflows: mobL.overflows, docs: mobL.docs }));

    // 7. 280 px fold fit.
    const okFold = await go(c, 'dark', 280, 653, true, 2);
    const fold = await c.ev(SNAP);
    check('280 px fold keeps controls and footer inside the viewport with no horizontal overflow',
      okFold && !fold.sideBySide && fold.galleryDisplay !== 'none' && fold.overflows === 0 && fold.docs && fold.sw <= 280 &&
      fold.googleBox && fold.googleBox.l >= 8 && fold.googleBox.r <= 272 &&
      fold.guestBox && fold.guestBox.l >= 8 && fold.guestBox.r <= 272 && fold.footLinks.length === 5,
      JSON.stringify({ gallery: fold.gallery, google: fold.googleBox, guest: fold.guestBox, footLinks: fold.footLinks.length, overflows: fold.overflows, docs: fold.docs }));

    check('no uncaught page exceptions across login UI QA', c.errors.length === 0, c.errors.join(' | ').slice(0, 450));
    check('no console errors across login UI QA', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 450));
    const badNet = c.netFail.filter(x => !/^FAILED /.test(x));
    check('no same-origin failed requests across login UI QA', badNet.length === 0, badNet.join(' | ').slice(0, 450));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  } catch (e) {
    console.error('QA FATAL', e);
    process.exitCode = 2;
  } finally {
    try { c.close(); } catch (e) {}
  }
  if (fail) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exitCode = 1; }
})();
