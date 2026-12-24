#!/usr/bin/env node
/* Login page UI QA.
 * Verifies the rebuilt neutral sign-in page in Light, Dark and 390 px mobile:
 * centered split shell, showcase orb and feature icons, neutral primary Google
 * action, guest preview action, access request disclosure/submit states,
 * error + next preservation, contrast and zero console/network errors.
 * Requires Zivo on ZIVO_URL and Chrome CDP on CDP_URL. No LLM calls. */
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
  await c.viewport(w, h, mobile, dpr, 3);
  await c.send('Page.navigate', { url: c.APP + '/login' });
  const ready1 = await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.shell h1')", 8000);
  await c.ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")}catch(e){} true");
  await c.send('Page.navigate', { url: c.APP + '/login' + search });
  const ready2 = await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.shell h1') && document.documentElement.dataset.theme === " + JSON.stringify(theme), 8000);
  await sleep(160);
  return ready1 && ready2;
};

const SNAP = `(() => {
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const cs = (e, p) => e ? getComputedStyle(e, p || null) : null;
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
  const parseRgb = s => { const m = /rgba?\\(\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)\\s*,\\s*(\\d+(?:\\.\\d+)?)/.exec(s || ''); return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null; };
  const lum = rgb => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]); };
  const contrast = (a, b) => { if (!a || !b) return 0; const l1 = lum(a), l2 = lum(b); return +((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)).toFixed(2); };
  const shell = q('.shell'), stage = q('.stage'), show = q('.showcase'), pane = q('.auth-pane'), card = q('.auth-card');
  const brand = q('.showcase .brand'), orb = q('.orb-stage'), orbVis = q('.orb-visual'), kicker = q('.showcase-kicker');
  const h2 = q('.showcase h2'), sub = q('.showcase-sub'), points = qa('.showcase-points li'), foot = q('.showcase-foot');
  const google = q('.google-btn'), googleMark = q('.google-mark'), guest = q('#guestContinue'), h1 = q('h1'), lead = q('.lead');
  const kickerMain = q('.kicker'), micro = qa('.micro'), divider = q('.divider'), toggle = q('#accessToggle'), form = q('#accessForm'), err = q('#authError');
  const homeLink = q('.home-link'), mobileBrand = q('.mobile-brand'), footer = q('.auth-footer'), footLinks = qa('.foot-links a'), legal = q('.legal');
  const ccs = cs(card), shcs = cs(shell), pcs = cs(pane), bcs = cs(document.body), showcs = cs(show);
  const cardBg = parseRgb(ccs.backgroundColor), paneBg = parseRgb(pcs.backgroundColor), pageBg = parseRgb(bcs.backgroundColor);
  const activeCards = [google, guest, toggle, q('.access-submit')].filter(Boolean);
  const overflows = activeCards.filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.left < -1 || r.right > innerWidth + 1); }).length;
  return {
    theme: document.documentElement.dataset.theme || '',
    vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight,
    shell: rr(shell), shellBorder: shcs.borderTopColor, shellRadius: shcs.borderTopLeftRadius, shellShadow: shcs.boxShadow, shellBg: shcs.backgroundColor,
    stageBg: cs(stage).backgroundColor, pageBg: bcs.backgroundColor,
    show: rr(show), showDisplay: showcs.display, showBg: showcs.backgroundColor, showRadius: showcs.borderTopLeftRadius,
    brandText: brand ? brand.textContent.replace(/\\s+/g, ' ').trim() : '', brandHref: brand ? brand.getAttribute('href') : null,
    orb: rr(orb), orbRadius: cs(orbVis).borderTopLeftRadius, orbBgImg: cs(orbVis).backgroundImage, orbGlowAnim: orb ? cs(orb, '::before').animationName : null,
    kicker: kicker ? kicker.textContent.trim() : '', h2: h2 ? h2.textContent.replace(/\\s+/g, ' ').trim() : '', h2Size: h2 ? cs(h2).fontSize : '',
    h2Weight: h2 ? cs(h2).fontWeight : '', h2Color: h2 ? cs(h2).color : '', h2Family: h2 ? cs(h2).fontFamily : '', h2Line: h2 ? cs(h2).lineHeight : '',
    sub: sub ? sub.textContent.trim() : '', subColor: sub ? cs(sub).color : '', subBg: show ? showcs.backgroundColor : '',
    points: points.map(li => ({ text: li.textContent.trim(), icon: !!li.querySelector('.point-ico svg'), iconBg: cs(li.querySelector('.point-ico')).backgroundColor, iconBorder: cs(li.querySelector('.point-ico')).borderTopColor, iconColor: cs(li.querySelector('.point-ico')).color })),
    foot: foot ? foot.textContent.replace(/\\s+/g, ' ').trim() : '', footColor: foot ? cs(foot).color : '',
    pane: rr(pane), paneBg: pcs.backgroundColor, paneRadius: pcs.borderTopRightRadius,
    card: rr(card), cardBg: ccs.backgroundColor, cardBorder: ccs.borderTopColor, cardRadius: ccs.borderTopLeftRadius, cardShadow: ccs.boxShadow, cardPad: ccs.paddingTop + ' ' + ccs.paddingRight,
    kickerMain: kickerMain ? kickerMain.textContent.trim() : '', kickerMainColor: kickerMain ? cs(kickerMain).color : '', kickerBeforeBg: kickerMain ? cs(kickerMain, '::before').backgroundColor : '',
    h1: h1 ? h1.textContent.trim() : '', h1Size: h1 ? cs(h1).fontSize : '', h1Weight: h1 ? cs(h1).fontWeight : '', h1Color: h1 ? cs(h1).color : '', h1Family: h1 ? cs(h1).fontFamily : '',
    h1Contrast: h1 ? contrast(parseRgb(cs(h1).color), cardBg) : 0,
    paneH1Contrast: h1 ? contrast(parseRgb(cs(h1).color), paneBg) : 0,
    lead: lead ? lead.textContent.trim() : '', leadColor: lead ? cs(lead).color : '', leadContrast: lead ? contrast(parseRgb(cs(lead).color), cardBg) : 0,
    paneLeadContrast: lead ? contrast(parseRgb(cs(lead).color), paneBg) : 0,
    errorOn: err ? err.classList.contains('is-on') : false, errorDisplay: err ? cs(err).display : null, errorText: err ? err.textContent.trim() : '', errorColor: err ? cs(err).color : '', errorBg: err ? cs(err).backgroundColor : '',
    googleText: google ? google.textContent.replace(/\\s+/g, ' ').trim() : '', googleHref: google ? google.getAttribute('href') : null, googleBg: cs(google).backgroundColor, googleColor: cs(google).color, googleBorder: cs(google).borderTopColor, googleRadius: cs(google).borderTopLeftRadius, googleShadow: cs(google).boxShadow,
    googleContrast: google ? contrast(parseRgb(cs(google).backgroundColor), parseRgb(cs(google).color)) : 0,
    googleBox: rr(google),
    googleMark: rr(googleMark), googleMarkBg: cs(googleMark).backgroundColor, googleMarkSvg: rr(q('.google-mark svg')),
    microCount: micro.length, microColors: micro.map(m => cs(m).color), microText: micro.map(m => m.textContent.trim()),
    divider: divider ? divider.textContent.trim() : '', dividerColor: divider ? cs(divider).color : '',
    guestText: guest ? guest.textContent.replace(/\\s+/g, ' ').trim() : '', guestHref: guest ? guest.getAttribute('href') : null, guestBg: cs(guest).backgroundColor, guestBorder: cs(guest).borderTopColor, guestColor: cs(guest).color, guestRadius: cs(guest).borderTopLeftRadius, guestSvg: rr(q('#guestContinue svg')), guestContrast: contrast(parseRgb(cs(guest).color), cardBg), guestBox: rr(guest),
    toggleText: toggle ? toggle.textContent.trim() : '', toggleAria: toggle ? toggle.getAttribute('aria-expanded') : null, toggleControls: toggle ? toggle.getAttribute('aria-controls') : null, toggleDisplay: toggle ? cs(toggle).display : null, toggleBg: toggle ? cs(toggle).backgroundColor : null, toggleBorder: toggle ? cs(toggle).borderTopColor : null, toggleRadius: toggle ? cs(toggle).borderTopLeftRadius : null,
    formHidden: form ? form.hidden : null, formDisplay: form ? cs(form).display : null, formFields: qa('#accessForm input, #accessForm select, #accessForm textarea').map(el => el.id), submitText: q('#accessSubmit') ? q('#accessSubmit').textContent.trim() : '', submitDisabled: q('#accessSubmit') ? q('#accessSubmit').disabled : null,
    statusText: q('#accessStatus') ? q('#accessStatus').textContent.trim() : '', statusClass: q('#accessStatus') ? q('#accessStatus').className : '', kindValue: q('#accessKind') ? q('#accessKind').value : '', active: document.activeElement ? document.activeElement.id : '',
    homeText: homeLink ? homeLink.textContent.trim() : '', homeHref: homeLink ? homeLink.getAttribute('href') : null, homeDisplay: homeLink ? cs(homeLink).display : null,
    mobileBrandDisplay: mobileBrand ? cs(mobileBrand).display : null,
    footer: rr(footer), footLinks: footLinks.map(a => ({ text: a.textContent.trim(), href: a.getAttribute('href') })), footerInsidePane: !!(footer && pane && footer.getBoundingClientRect().bottom <= pane.getBoundingClientRect().bottom + 1),
    legal: legal ? legal.textContent.replace(/\\s+/g, ' ').trim() : '', legalColor: legal ? cs(legal).color : '',
    overflows: overflows, shellOverflow: shell ? shell.scrollWidth > shell.clientWidth + 1 : true, docs: document.documentElement.scrollWidth <= innerWidth + 1,
    cardInsidePane: !!(card && pane && card.getBoundingClientRect().left >= pane.getBoundingClientRect().left - 1 && card.getBoundingClientRect().right <= pane.getBoundingClientRect().right + 1),
    cardInsideShell: !!(card && shell && card.getBoundingClientRect().top >= shell.getBoundingClientRect().top - 1 && card.getBoundingClientRect().bottom <= shell.getBoundingClientRect().bottom + 1)
  };
})()`;

(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}

    // 1. Light desktop structure and visual hierarchy.
    const okLight = await go(c, 'light', 1440, 900, false, 2);
    const light = await c.ev(SNAP);
    await c.shot('login-light');
    check('Light desktop renders a centered, contained split sign-in shell that fits 1440x900 without overflow',
      okLight && light.theme === 'light' && light.shell && Math.abs((light.shell.l + light.shell.r) / 2 - light.vw / 2) <= 1 && light.shell.w >= 1120 && light.shell.w <= 1185 &&
      light.shell.h >= 740 && light.shell.h <= 770 && light.shell.t >= 30 && light.shell.b <= light.vh - 30 &&
      light.shellRadius === '30px' && light.shellBorder !== 'rgba(0, 0, 0, 0)' && light.shellShadow !== 'none' && light.show.w >= 480 && light.show.w <= 540 &&
      light.showDisplay !== 'none' && light.showBg === 'rgb(17, 17, 17)' && light.paneBg === 'rgb(247, 247, 245)' && light.cardBg === 'rgb(255, 255, 255)' &&
      light.card && light.card.r - light.card.l >= 420 && light.card.r - light.card.l <= 440 && light.cardInsidePane && light.cardInsideShell && light.footerInsidePane &&
      light.overflows === 0 && light.docs && light.sw <= light.vw + 1,
      JSON.stringify(light));

    check('Showcase has the neutral dark stage, orb material, system sans headline and three real icon feature rows (no empty marker boxes)',
      light.brandText === 'zivo' && light.brandHref === '/site/' && light.orb.w >= 120 && light.orb.h >= 120 && light.orb.h <= 140 && light.orbRadius === '50%' &&
      /radial-gradient/.test(light.orbBgImg) && light.orbGlowAnim === 'orbBreath' && light.kicker === 'Voice-first AI tutor' &&
      light.h2 === 'Learn anything, out loud.' && parseFloat(light.h2Size) >= 55 && light.h2Weight === '650' && light.h2Color === 'rgb(247, 247, 244)' &&
      !/Georgia|New York|Iowan|Palatino|Times/i.test(light.h2Family) && light.sub.length > 50 &&
      light.points.length === 3 && light.points.every(p => p.icon && p.iconBg !== 'rgba(0, 0, 0, 0)' && p.iconColor === 'rgb(220, 220, 214)') &&
      light.points[0].text === 'Grounded in your own notes' && light.points[1].text === 'Quizzes, diagrams and study blocks' && light.points[2].text === 'Spaced review that brings ideas back' &&
      /Free early access/.test(light.foot) && /No card needed/.test(light.foot),
      JSON.stringify({ orb: light.orb, h2: light.h2, size: light.h2Size, weight: light.h2Weight, pointCount: light.points.length, points: light.points }));

    check('Auth card has clear hierarchy, system sans type, readable contrast and a neutral dark primary Google action',
      light.cardRadius === '26px' && light.cardBorder === 'rgb(232, 232, 229)' && light.cardShadow !== 'none' && light.cardPad === '34px 34px' &&
      light.kickerMain === 'Welcome back' && light.kickerBeforeBg === 'rgb(13, 13, 13)' && light.h1 === 'Sign in to Zivo' && light.h1Weight === '650' &&
      !/Georgia|New York|Iowan|Palatino|Times/i.test(light.h1Family) && light.h1Contrast >= 12 && light.leadContrast >= 4.5 &&
      light.googleText === 'Continue with Google' && light.googleHref === '/auth/google' && light.googleBg === 'rgb(13, 13, 13)' && light.googleColor === 'rgb(255, 255, 255)' &&
      light.googleRadius === '14px' && light.googleShadow === 'none' && light.googleContrast >= 12 &&
      light.googleMark && light.googleMark.w === 26 && light.googleMark.h === 26 && light.googleMarkBg === 'rgb(255, 255, 255)' && light.googleMarkSvg && light.googleMarkSvg.w === 15 &&
      light.microCount === 2 && light.microColors.every(col => col === 'rgb(100, 100, 97)') &&
      light.guestText === 'Continue without signing in' && light.guestHref === '/auth/guest' && light.guestColor === 'rgb(13, 13, 13)' && light.guestRadius === '14px' && light.guestContrast >= 12 && light.guestSvg && light.guestSvg.w === 14 &&
      light.divider === 'or' && light.toggleText === 'Request access' && light.toggleAria === 'false' && light.toggleControls === 'accessForm' &&
      light.toggleRadius === '999px' && light.toggleBg === 'rgb(255, 255, 255)' && light.formHidden === true && light.formDisplay === 'none' &&
      light.footLinks.length === 5 && light.footLinks.every(a => a.href && a.href.startsWith('/site/')) && /By continuing you agree/.test(light.legal),
      JSON.stringify({ card: light.card, h1: light.h1, h1Contrast: light.h1Contrast, leadContrast: light.leadContrast, google: [light.googleBg, light.googleColor, light.googleRadius, light.googleShadow], guest: [light.guestBorder, light.guestRadius], micro: light.microColors, footer: light.footLinks }));

    // 1b. Keyboard focus rings on the primary and secondary actions.
    await c.ev("document.activeElement && document.activeElement.blur(); true");
    let focusSnap = null;
    for (let i = 0; i < 10; i++) {
      await c.send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
      await c.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
      const f = await c.ev("(() => { const el = document.activeElement; if (!el || !el.classList || !el.classList.contains('google-btn')) return null; const cs = getComputedStyle(el); return { tag: el.tagName, cls: el.className, outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor, outlineOffset: cs.outlineOffset }; })()");
      if (f) { focusSnap = f; break; }
    }
    await sleep(60);
    let guestFocus = null;
    await c.send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
    await c.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 });
    guestFocus = await c.ev("(() => { const el = document.activeElement; if (!el || el.id !== 'guestContinue') return null; const cs = getComputedStyle(el); return { id: el.id, outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor, outlineOffset: cs.outlineOffset }; })()");
    check('Keyboard tabbing reaches Google then guest with crisp 2 px ink focus rings', 
      focusSnap && focusSnap.tag === 'A' && focusSnap.outlineStyle === 'solid' && focusSnap.outlineWidth === '2px' && focusSnap.outlineColor === 'rgb(13, 13, 13)' && focusSnap.outlineOffset === '3px' &&
      guestFocus && guestFocus.outlineStyle === 'solid' && guestFocus.outlineWidth === '2px' && guestFocus.outlineColor === 'rgb(13, 13, 13)' && guestFocus.outlineOffset === '3px',
      JSON.stringify({ focusSnap, guestFocus }));

    // 2. Access request disclosure and submit states.
    await c.ev("document.getElementById('accessToggle').click(); true");
    await sleep(160);
    const openForm = await c.ev(SNAP);
    check('Request access opens an accessible compact form under the toggle and moves focus to the email field',
      openForm.toggleAria === 'true' && openForm.formHidden === false && openForm.formDisplay === 'grid' && openForm.active === 'accessEmail' &&
      openForm.formFields.join(',') === 'accessKind,accessEmail,accessName,accessNote,accessWebsite' && openForm.submitText === 'Send request' && openForm.submitDisabled === false &&
      openForm.cardInsideShell && openForm.docs && openForm.overflows === 0,
      JSON.stringify({ aria: openForm.toggleAria, hidden: openForm.formHidden, display: openForm.formDisplay, active: openForm.active, fields: openForm.formFields, cardInside: openForm.cardInsideShell, sh: openForm.sh, vh: openForm.vh }));
    await c.shot('login-light-access-form');

    await c.ev("document.getElementById('accessSubmit').click(); true");
    await sleep(180);
    const invalidForm = await c.ev(SNAP);
    check('Submitting the access form without an email shows an inline error and returns focus to the email field',
      invalidForm.statusText === 'Enter a valid email address.' && invalidForm.statusClass.includes('is-error') && invalidForm.active === 'accessEmail' && invalidForm.submitDisabled === false,
      JSON.stringify({ status: invalidForm.statusText, cls: invalidForm.statusClass, active: invalidForm.active }));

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
    check('Sending an access request posts the chosen kind, email, name and note and confirms success in place',
      sentForm.status === 'Request received. We will only use this email to reply about access.' && sentForm.cls.includes('is-ok') && sentForm.disabled === true && sentForm.btn === 'Request sent' &&
      sentForm.post && sentForm.post.kind === 'higher_limits' && sentForm.post.email === 'learner@example.com' && sentForm.post.name === 'Asha' && sentForm.post.note === 'I study physics and want a higher daily limit.' && sentForm.post.source === 'login' && sentForm.note === '',
      JSON.stringify(sentForm));

    // 3. Error + next preservation.
    const okErr = await go(c, 'light', 1440, 900, false, 2, '?error=not_allowed&next=%2Fsettings');
    const errSnap = await c.ev(SNAP);
    await c.shot('login-light-error');
    check('A denied sign-in shows a clear inline error, carries next through Google and guest links and opens the access form with the waitlist kind',
      okErr && errSnap.errorOn === true && errSnap.errorDisplay === 'block' && /not authorized for this Zivo workspace/.test(errSnap.errorText) && errSnap.errorColor === 'rgb(159, 47, 36)' && errSnap.errorBg === 'rgb(255, 244, 242)' &&
      errSnap.googleHref === '/auth/google?next=%2Fsettings' && errSnap.guestHref === '/auth/guest?next=%2Fsettings' &&
      errSnap.toggleAria === 'true' && errSnap.formHidden === false && errSnap.kindValue === 'waitlist' && errSnap.errorOn &&
      errSnap.docs && errSnap.overflows === 0,
      JSON.stringify({ error: errSnap.errorText, color: errSnap.errorColor, bg: errSnap.errorBg, google: errSnap.googleHref, guest: errSnap.guestHref, form: errSnap.formHidden, kind: errSnap.kindValue }));

    // 4. Dark desktop.
    const okDark = await go(c, 'dark', 1440, 900, false, 2);
    const dark = await c.ev(SNAP);
    await c.shot('login-dark');
    check('Dark desktop uses the obsidian neutral palette, keeps the orb showcase and swaps the primary action to a light surface with dark text',
      okDark && dark.theme === 'dark' && dark.stageBg === 'rgb(11, 11, 11)' && dark.shellBg === 'rgb(23, 23, 23)' && dark.shellBorder === 'rgb(48, 48, 48)' &&
      dark.paneBg === 'rgb(23, 23, 23)' && dark.cardBg === 'rgb(33, 33, 33)' && dark.cardBorder === 'rgb(48, 48, 48)' && dark.cardShadow !== 'none' &&
      dark.h1Color === 'rgb(236, 236, 236)' && dark.h1Contrast >= 12 && dark.leadContrast >= 4.5 && dark.paneH1Contrast >= 12 && dark.paneLeadContrast >= 4.5 &&
      dark.showBg === 'rgb(17, 17, 17)' && dark.orb && dark.orb.w >= 120 &&
      dark.googleBg === 'rgb(236, 236, 236)' && dark.googleColor === 'rgb(23, 23, 23)' && dark.googleContrast >= 12 && dark.googleBorder === 'rgb(236, 236, 236)' &&
      dark.guestColor === 'rgb(236, 236, 236)' && dark.guestBorder === 'rgb(69, 69, 69)' && dark.guestBg === 'rgba(0, 0, 0, 0)' && dark.guestRadius === '14px' &&
      dark.toggleBg === 'rgb(33, 33, 33)' && dark.toggleBorder === 'rgb(69, 69, 69)' && dark.microColors.every(col => col === 'rgb(177, 177, 173)') &&
      dark.shell.h >= 740 && dark.shell.h <= 770 && dark.cardInsidePane && dark.footerInsidePane && dark.overflows === 0 && dark.docs && dark.sw <= dark.vw + 1,
      JSON.stringify({ stage: dark.stageBg, shell: dark.shellBg, pane: dark.paneBg, card: dark.cardBg, h1: [dark.h1Color, dark.h1Contrast], lead: dark.leadContrast, google: [dark.googleBg, dark.googleColor, dark.googleContrast], guest: [dark.guestBorder, dark.guestColor], micro: dark.microColors, shellRect: dark.shell }));

    // 5. 390 px mobile Dark and Light fit.
    const okMobD = await go(c, 'dark', 390, 844, true, 2);
    const mobD = await c.ev(SNAP);
    await c.shot('login-mobile-dark');
    check('390 px mobile Dark replaces the split showcase with a mobile brand row, flat card and full-width stacked actions with no overflow',
      okMobD && mobD.theme === 'dark' && mobD.showDisplay === 'none' && mobD.mobileBrandDisplay !== 'none' && mobD.homeDisplay !== 'none' &&
      mobD.shell.l === 0 && mobD.shell.r === 390 && mobD.shellRadius === '0px' && mobD.shellShadow === 'none' && mobD.shellBg === 'rgb(23, 23, 23)' &&
      mobD.paneBg === 'rgb(23, 23, 23)' && mobD.cardBg === 'rgba(0, 0, 0, 0)' && mobD.cardRadius === '0px' && mobD.cardShadow === 'none' &&
      mobD.card.l >= 14 && mobD.card.r <= 376 && mobD.googleBg === 'rgb(236, 236, 236)' && mobD.googleColor === 'rgb(23, 23, 23)' &&
      mobD.googleBox && Math.abs((mobD.googleBox.l + mobD.googleBox.r) / 2 - 195) <= 2 && mobD.guestBox && mobD.guestBox.w >= 320 && mobD.guestBox.w <= 360 &&
      mobD.footLinks.length === 5 && mobD.footerInsidePane && mobD.overflows === 0 && mobD.docs && mobD.sw <= 390,
      JSON.stringify({ show: mobD.showDisplay, mobileBrand: mobD.mobileBrandDisplay, home: mobD.homeDisplay, shell: mobD.shell, shellRadius: mobD.shellRadius, shellShadow: mobD.shellShadow, shellBg: mobD.shellBg, paneBg: mobD.paneBg, card: mobD.card, cardBg: mobD.cardBg, cardRadius: mobD.cardRadius, cardShadow: mobD.cardShadow, google: mobD.googleBox, googleBg: mobD.googleBg, googleColor: mobD.googleColor, guest: mobD.guestBox, footLinks: mobD.footLinks.length, overflows: mobD.overflows, docs: mobD.docs, sw: mobD.sw, footerInside: mobD.footerInsidePane }));

    const okMobL = await go(c, 'light', 390, 844, true, 2);
    const mobL = await c.ev(SNAP);
    await c.shot('login-mobile-light');
    check('390 px mobile Light uses the white panel, ink primary action and readable card typography without overflow',
      okMobL && mobL.theme === 'light' && mobL.paneBg === 'rgb(255, 255, 255)' && mobL.cardBg === 'rgba(0, 0, 0, 0)' && mobL.googleBg === 'rgb(13, 13, 13)' && mobL.googleColor === 'rgb(255, 255, 255)' &&
      mobL.h1 === 'Sign in to Zivo' && mobL.paneH1Contrast >= 12 && mobL.paneLeadContrast >= 4.5 && mobL.card.l >= 14 && mobL.card.r <= 376 &&
      mobL.footerInsidePane && mobL.overflows === 0 && mobL.docs && mobL.sw <= 390,
      JSON.stringify({ show: mobL.showDisplay, mobileBrand: mobL.mobileBrandDisplay, pane: mobL.paneBg, card: mobL.card, cardBg: mobL.cardBg, google: [mobL.googleBg, mobL.googleColor], h1: mobL.h1, h1Contrast: mobL.paneH1Contrast, leadContrast: mobL.paneLeadContrast, overflows: mobL.overflows, docs: mobL.docs, sw: mobL.sw, footerInside: mobL.footerInsidePane }));

    // 5b. Auto theme follows the system color scheme when no saved preference exists.
    await c.viewport(1440, 900, false, 2);
    await c.send('Page.navigate', { url: c.APP + '/login' });
    await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.shell h1')", 8000);
    await c.ev("try{localStorage.removeItem('zivo-theme')}catch(e){} true");
    await c.send('Emulation.setEmulatedMedia', { media: '', features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
    await c.send('Page.navigate', { url: c.APP + '/login' });
    const autoDarkOk = await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.shell h1') && !document.documentElement.dataset.theme", 8000);
    await sleep(150);
    const autoDark = await c.ev(SNAP);
    await c.send('Emulation.setEmulatedMedia', { media: '', features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await c.send('Page.navigate', { url: c.APP + '/login' });
    const autoLightOk = await c.waitFor("document.readyState === 'complete' && !!document.querySelector('.shell h1') && !document.documentElement.dataset.theme", 8000);
    await sleep(150);
    const autoLight = await c.ev(SNAP);
    await c.send('Emulation.setEmulatedMedia', { media: '', features: [] });
    check('Auto theme with no saved choice follows system Dark and Light palettes',
      autoDarkOk && autoLightOk && autoDark.theme === '' && autoLight.theme === '' &&
      autoDark.stageBg === 'rgb(11, 11, 11)' && autoDark.cardBg === 'rgb(33, 33, 33)' && autoDark.googleBg === 'rgb(236, 236, 236)' && autoDark.googleColor === 'rgb(23, 23, 23)' &&
      autoLight.stageBg === 'rgb(239, 239, 237)' && autoLight.cardBg === 'rgb(255, 255, 255)' && autoLight.googleBg === 'rgb(13, 13, 13)' && autoLight.googleColor === 'rgb(255, 255, 255)',
      JSON.stringify({ autoDark: [autoDark.theme, autoDark.stageBg, autoDark.cardBg, autoDark.googleBg, autoDark.googleColor], autoLight: [autoLight.theme, autoLight.stageBg, autoLight.cardBg, autoLight.googleBg, autoLight.googleColor] }));

    // 6. Narrow fold fit.
    const okFold = await go(c, 'dark', 280, 653, true, 2);
    const fold = await c.ev(SNAP);
    await c.shot('login-fold-dark');
    check('280 px fold keeps the mobile brand, actions, access toggle and footer links inside the viewport with no horizontal overflow',
      okFold && fold.showDisplay === 'none' && fold.mobileBrandDisplay !== 'none' && fold.overflows === 0 && fold.docs && fold.sw <= 280 &&
      fold.googleBox && fold.googleBox.l >= 13 && fold.googleBox.r <= 267 && fold.card && fold.card.l >= 10 && fold.card.r <= 270 && fold.guestBox && fold.guestBox.l >= 13 && fold.guestBox.r <= 267 && fold.footerInsidePane && fold.footLinks.length === 5,
      JSON.stringify({ show: fold.showDisplay, mobileBrand: fold.mobileBrandDisplay, shell: fold.shell, card: fold.card, google: fold.googleBox, guest: fold.guestBox, footLinks: fold.footLinks.length, overflows: fold.overflows, docs: fold.docs, sw: fold.sw, vw: fold.vw, footerInside: fold.footerInsidePane }));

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
