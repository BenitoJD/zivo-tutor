#!/usr/bin/env node
/* All-device responsive QA for Zivo workspace pages, drawer, topbar and mobile strip.
 * Seeds the QA Postgres database with the same real session/content fixture as
 * qa_workspace_pages.js, then walks all 17 workspace pages across desktop,
 * laptop, tablet, phone, foldable and landscape devices.
 * Requires Zivo (ZIVO_URL), Chrome CDP (CDP_URL) and local Postgres. */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const { connect } = require('./qa_lib.js');
const OUT = '/tmp/zivo_devices_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const PAGES = ['tutor', 'today', 'explore', 'review', 'library', 'sources', 'practice', 'plan', 'progress', 'vocabulary', 'writing', 'speaking', 'profile', 'account', 'settings', 'help', 'shortcuts', 'notes', 'diagrams', 'numbers', 'audiobooks', 'jobs', 'tools'];
const SUB = PAGES.filter(p => p !== 'tutor');
const HOST = {
  today: 'pageToday', explore: 'pageExplore', review: 'pageReview', library: 'pageLibrary', sources: 'pageSources',
  practice: 'pagePractice', plan: 'pagePlan', progress: 'pageProgress', vocabulary: 'pageVocabulary', writing: 'pageWriting',
  speaking: 'pageSpeaking', profile: 'pageProfile', account: 'pageAccount', settings: 'pageSettings', help: 'pageHelp', shortcuts: 'pageShortcuts',
  notes: 'pageNotes', diagrams: 'pageDiagrams', numbers: 'pageNumbers', audiobooks: 'pageAudiobooks', jobs: 'pageJobs', tools: 'pageTools'
};
const DEVICES = [
  { n: 'desktop-1920x1080', w: 1920, h: 1080, dpr: 1, m: 0 },
  { n: 'ultrawide-3440x1440', w: 3440, h: 1440, dpr: 1, m: 0 },
  { n: 'desktop-1440x900', w: 1440, h: 900, dpr: 1, m: 0 },
  { n: 'laptop-1366x768', w: 1366, h: 768, dpr: 1, m: 0 },
  { n: 'laptop-1280x720', w: 1280, h: 720, dpr: 1, m: 0 },
  { n: 'laptop-1280x650', w: 1280, h: 650, dpr: 1, m: 0 },
  { n: 'tablet-1024x768', w: 1024, h: 768, dpr: 2, m: 1 },
  { n: 'tablet-1024x600', w: 1024, h: 600, dpr: 2, m: 1 },
  { n: 'tablet-834x1194', w: 834, h: 1194, dpr: 2, m: 1 },
  { n: 'tablet-768x1024', w: 768, h: 1024, dpr: 2, m: 1 },
  { n: 'tablet-768x600', w: 768, h: 600, dpr: 2, m: 1 },
  { n: 'tablet-600x960', w: 600, h: 960, dpr: 2, m: 1 },
  { n: 'phone-430x932', w: 430, h: 932, dpr: 3, m: 1 },
  { n: 'phone-390x844', w: 390, h: 844, dpr: 3, m: 1 },
  { n: 'phone-375x667', w: 375, h: 667, dpr: 2, m: 1 },
  { n: 'phone-360x640', w: 360, h: 640, dpr: 2, m: 1 },
  { n: 'phone-320x568', w: 320, h: 568, dpr: 2, m: 1 },
  { n: 'fold-280x653', w: 280, h: 653, dpr: 2, m: 1 },
  { n: 'landscape-932x430', w: 932, h: 430, dpr: 2, m: 1 },
  { n: 'landscape-844x390', w: 844, h: 390, dpr: 3, m: 1 },
  { n: 'landscape-568x320', w: 568, h: 320, dpr: 2, m: 1 },
  { n: 'landscape-480x320', w: 480, h: 320, dpr: 2, m: 1 },
  { n: 'zoom400-320x225', w: 320, h: 225, dpr: 1, m: 0 }
];
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { pass++; }
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 800) : '')); console.log('FAIL  ' + name + (detail ? '  ' + String(detail).slice(0, 800) : '')); }
}
function pyFromScript(name) {
  const src = fs.readFileSync(path.join(process.cwd(), 'qa_workspace_pages.js'), 'utf8');
  const re = new RegExp('const ' + name + ' = `([\\s\\S]*?)`;\\n');
  const m = src.match(re); if (!m) throw new Error('missing ' + name);
  const dbUrl = process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test';
  const res = spawnSync(path.join(process.cwd(), '.venv/bin/python'), ['-c', m[1]], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: dbUrl }) });
  if (res.status !== 0) throw new Error('python failed: ' + (res.stderr || res.stdout || '').slice(-600));
  return (res.stdout || '').trim();
}

const PAGE_MEASURE = `(function (page, hostId) {
  const q = s => document.querySelector(s);
  const host = document.getElementById(hostId);
  if (!host) return { missing: true };
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; };
  const csHost = getComputedStyle(host);
  const topbar = q('.topbar'), strip = q('#mobilePageStrip'), title = host.querySelector('.page-title,.tools-page-title'), head = host.querySelector('.page-head');
  const scrollableAncestor = el => { let a = el.parentElement; while (a && a !== document.body && a !== document.documentElement) { const cs = getComputedStyle(a); if (/(auto|scroll|hidden|clip)/.test(cs.overflowX) && a.scrollWidth > a.clientWidth + 1) return true; a = a.parentElement; } return false; };
  const outside = [];
  const clipped = [];
  const visible = [];
  for (const el of host.querySelectorAll('*')) {
    if (el.closest('[hidden],.sr-only,[aria-hidden="true"]')) continue;
    if (['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(el.tagName)) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    visible.push(el);
    if ((r.right > innerWidth + 1 || r.left < -1) && cs.position !== 'fixed' && !scrollableAncestor(el)) {
      if (outside.length < 8) outside.push({ tag: el.tagName, cls: String(el.className || '').slice(0, 60), id: el.id || '', r: rr(el) });
    }
    if (['BUTTON', 'A', 'H1', 'H2', 'H3'].includes(el.tagName) || el.matches('.pg-btn,.lib-filter,.ui-chip,.page-title,.pg-card-title,.lib-title,.pg-stat-value,.pg-stat-label,.lib-pill,.review-tab,.saved-pill')) {
      if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 3) {
        const c = String(el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60);
        if (clipped.length < 8 && c) clipped.push(c);
      }
    }
  }
  const titleR = rr(title), topR = rr(topbar), stripR = strip && getComputedStyle(strip).display !== 'none' ? rr(strip) : null;
  const banner = q('#degradedBanner');
  const bannerR = banner && !banner.hidden && getComputedStyle(banner).display !== 'none' ? rr(banner) : null;
  const activeStrip = strip ? strip.querySelector('button.is-active') : null;
  const stripActiveR = rr(activeStrip);
  const stripRect = stripR;
  const activeInside = !activeStrip || !stripRect || (stripActiveR.l >= stripRect.l - 1 && stripActiveR.r <= stripRect.r + 1);
  const firstCard = host.querySelector('.pg-card,.lib-card,.wc-card,.sp-turn,.today-three,.tl-row,.src-card,.vocab-page-row');
  const firstCardR = rr(firstCard);
  const comp = q('.composer-wrap');
  const compDisp = comp ? getComputedStyle(comp).display : 'none';
  return {
    page: document.body.dataset.page, hostHidden: host.hidden, hostDisplay: csHost.display, hostR: rr(host),
    hostSw: host.scrollWidth, hostCw: host.clientWidth, docSw: document.documentElement.scrollWidth, docSh: document.documentElement.scrollHeight,
    vw: innerWidth, vh: innerHeight, title: title ? title.textContent : '', titleR, topR, stripR, bannerR, stripActiveR, stripActiveInside: activeInside,
    stripText: activeStrip ? activeStrip.textContent : '', compDisp, mainDisp: getComputedStyle(q('main')).display,
    outside, clipped, firstCardR, visibleCount: visible.length, links: host.querySelectorAll('button,a').length,
    topbarSw: topbar.scrollWidth, topbarCw: topbar.clientWidth,
    topbarOverChildren: [...topbar.querySelectorAll('button,a,.brand,.topbar-title')].filter(el => { const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden') return false; const r = el.getBoundingClientRect(); return r.width > 1 && (r.right > innerWidth + 1 || r.left < -1); }).map(el => el.id || String(el.className || '').slice(0, 30)).slice(0, 6),
    topbarClipped: [...topbar.querySelectorAll('button,.new-chat,.topbar-title')].filter(el => { const cs = getComputedStyle(el); if (cs.display === 'none') return false; return el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 2 && cs.overflowX !== 'visible'; }).map(el => (el.id || String(el.className || '').slice(0, 24)) + ':' + String(el.textContent || '').trim().slice(0, 24)).slice(0, 5)
  };
})`;

const DRAWER_MEASURE = `(function () {
  const q = s => document.querySelector(s);
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; };
  const sb = q('#historySidebar'), nav = q('#sideNav'), hs = q('#historyScroll'), launcher = q('#sideNavToolsBtn');
  if (!sb || !nav) return { missing: true };
  const cs = getComputedStyle(sb);
  const items = [...sb.querySelectorAll('.side-nav-item')];
  const clippedItems = launcher ? (() => { const l = launcher.querySelector('.side-nav-launcher-label'); return l && l.clientWidth > 0 && l.scrollWidth > l.clientWidth + 1 ? ['all-tools'] : []; })() : [];
  const labelsBlank = 0;
  const navCS = getComputedStyle(nav), hsCS = getComputedStyle(hs);
  const savedEl = q('#savedOpenBtn');
  const saved = savedEl && !savedEl.closest('[hidden]') && getComputedStyle(savedEl).display !== 'none' && savedEl.getBoundingClientRect().width > 1 ? rr(savedEl) : null;
  const newChat = rr(q('#sidebarNewChat')), review = rr(q('#reviewOpenBtn'));
  const launcherR = rr(launcher), launcherLabel = launcher ? rr(launcher.querySelector('.side-nav-launcher-label')) : null;
  const btnOverlap = newChat && saved && review ? !(newChat.b <= saved.t + 1 || saved.b <= newChat.t + 1 || newChat.r <= saved.l + 1 || saved.r <= newChat.l + 1) : false;
  const children = [...sb.children].filter(e => getComputedStyle(e).display !== 'none').map(e => ({ cls: e.className || e.id, ...rr(e) }));
  const outside = [];
  const scrollableAncestor = el => { let a = el.parentElement; while (a && a !== sb && a !== document.body) { const c = getComputedStyle(a); if (/(auto|scroll)/.test(c.overflowX) && a.scrollWidth > a.clientWidth + 1) return true; a = a.parentElement; } return false; };
  for (const el of sb.querySelectorAll('button, input, .side-nav-item, .history-open, .history-empty, .profile-prompt-btn')) {
    if (el.closest('[hidden]')) continue;
    const c = getComputedStyle(el); if (c.display === 'none' || c.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) continue;
    if ((r.left < -1 || r.right > innerWidth + 1 || r.right > sb.getBoundingClientRect().right + 1) && !scrollableAncestor(el)) outside.push({ tag: el.tagName, id: el.id || '', cls: String(el.className || '').slice(0, 40), r: rr(el) });
  }
  return {
    open: document.body.classList.contains('sidebar-drawer-open'),
    sb: rr(sb), sbSw: sb.scrollWidth, sbCw: sb.clientWidth, sbSh: sb.scrollHeight, sbCh: sb.clientHeight, sbOverflowY: cs.overflowY,
    head: rr(q('.history-head')), wrap: rr(q('.history-new-wrap')), newChat, saved, review, btnOverlap,
    nav: rr(nav), navSh: nav.scrollHeight, navCh: nav.clientHeight, navOverflowY: navCS.overflowY, navOverflowX: navCS.overflowX, navDir: navCS.flexDirection,
    items: items.length, launcher: launcherR, launcherLabel, launcherText: launcher ? String(launcher.textContent || '').trim() : '',
    firstItem: rr(items[0]), lastItem: rr(items[items.length - 1]),
    clippedItems, labelsBlank, search: rr(q('.history-search')), history: rr(hs), historySh: hs.scrollHeight, historyCh: hs.clientHeight, historyOverflowY: hsCS.overflowY,
    historyCount: document.querySelectorAll('.history-open').length, profile: rr(q('#profilePrompt')), profileDisplay: q('#profilePrompt') ? getComputedStyle(q('#profilePrompt')).display : 'none',
    children, outside: outside.slice(0, 6),
    sbCut: sb.scrollHeight > sb.clientHeight + 1,
    profileCut: q('#profilePrompt') && getComputedStyle(q('#profilePrompt')).display !== 'none' ? (q('#profilePrompt').getBoundingClientRect().bottom > innerHeight + 1) : false
  };
})()`;

const IMG_PAGES = new Set(['today', 'library', 'writing', 'speaking', 'progress', 'sources', 'settings', 'shortcuts']);
(async () => {
  const seeded = pyFromScript('SEED_PY');
  if (!/seeded/.test(seeded)) throw new Error('seed failed: ' + seeded);
  const c = await connect({ out: OUT });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    await c.send('Network.setCacheDisabled', { cacheDisabled: true });
    await c.ev("(async () => { try { const ks = await caches.keys(); await Promise.all(ks.map(k => caches.delete(k))); const rs = await navigator.serviceWorker.getRegistrations(); await Promise.all(rs.map(r => r.unregister())); } catch (e) {} return true; })()").catch(() => {});
    for (const d of DEVICES) {
      await c.viewport(d.w, d.h, !!d.m, d.dpr);
      c.errors.length = 0; c.consoleErrors.length = 0; c.netFail.length = 0;
      const loaded = await c.load('light');
      check('boot ' + d.n, loaded && await c.ev("typeof state === 'string' && !!document.getElementById('historySidebar')"), JSON.stringify({ loaded }));
      // Home / tutor topbar and strip checks
      const home = await c.ev(`(() => {
        const q = s => document.querySelector(s), rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; };
        const w = q('#welcome'), h1 = w.querySelector('h1'), comp = q('.composer'), wrap = q('.composer-wrap'), strip = q('#mobilePageStrip'), top = q('.topbar');
        const banner = q('#degradedBanner');
        const bannerR = banner && !banner.hidden && getComputedStyle(banner).display !== 'none' ? rr(banner) : null;
        const sb = q('#mobilePageStrip'); const stripVisible = getComputedStyle(sb).display !== 'none' && sb.getBoundingClientRect().height > 0;
        const stripBtns = [...sb.querySelectorAll('button')];
        const mainR = rr(q('main'));
        return { sw: document.documentElement.scrollWidth, vw: innerWidth, sh: document.documentElement.scrollHeight, vh: innerHeight,
          welcomeHidden: w.hidden, h1: rr(h1), wrap: rr(wrap), comp: rr(comp), top: rr(top), strip: rr(sb), bannerR, mainR, stripVisible,
          stripOverflow: sb.scrollWidth > sb.clientWidth + 1, stripActive: !!sb.querySelector('button.is-active'),
          stripCount: stripBtns.length, topSw: top.scrollWidth, topCw: top.clientWidth };
      })()`);
      const homeF = [];
      if (home.sw > home.vw + 1) homeF.push('scrollX ' + home.sw + '/' + home.vw);
      if (home.sh > home.vh + 1 && !home.bannerR) homeF.push('scrollY ' + home.sh + '/' + home.vh);
      if (home.h1.w > 0 && (home.h1.t < home.top.b - 1 || home.h1.b > home.wrap.t + 1)) homeF.push('h1Overlap');
      if (home.bannerR && home.mainR.t < home.bannerR.b - 1) homeF.push('mainUnderBanner');
      if (home.bannerR && home.h1.w > 0 && home.h1.t < home.bannerR.b - 1) homeF.push('h1UnderBanner');
      if (home.bannerR && home.stripVisible && home.bannerR.t < home.strip.b - 1) homeF.push('bannerOverStrip');
      if (home.bannerR && home.bannerR.t < home.top.b - 1) homeF.push('bannerOverTopbar');
      if (home.wrap.t < home.vh - 260) homeF.push('wrapLow');
      if (home.stripVisible && d.w < 1200 && d.h >= 421) { if (!home.stripActive) homeF.push('stripActive'); if (home.stripCount !== 9) homeF.push('stripCount=' + home.stripCount); }
      if (home.topSw > home.topCw + 1) homeF.push('topbarOverflow');
      check('home layout ' + d.n, homeF.length === 0, homeF.join(', ') + ' ' + JSON.stringify(home));

      // Drawer on mobile/tablet, static sidebar on desktop
      if (d.w < 1200) {
        await c.ev("document.getElementById('historyToggle').click(); true");
        await c.sleep(380);
      }
      const dr = await c.ev(DRAWER_MEASURE);
      const df = [];
      if (d.w < 1200 && !dr.open) df.push('notOpen');
      if (dr.sb && (dr.sb.l < -1 || dr.sb.r > dr.vw + 1 || dr.sb.t < -1 || dr.sb.b > dr.vh + 1)) df.push('sidebarOutside');
      if (dr.sbSw > dr.sbCw + 1) df.push('sidebarScrollX');
      if (dr.sbCut && !['auto', 'scroll'].includes(dr.sbOverflowY)) df.push('sidebarCut');
      if (dr.btnOverlap) df.push('quickBtnOverlap');
      if (dr.newChat && (dr.newChat.l < dr.sb.l || dr.newChat.r > dr.sb.r + 1)) df.push('newChatOutside');
      if (dr.saved && (dr.saved.l < dr.sb.l || dr.saved.r > dr.sb.r + 1)) df.push('savedOutside');
      if (dr.review && (dr.review.l < dr.sb.l || dr.review.r > dr.sb.r + 1)) df.push('reviewOutside');
      if (!dr.launcher || dr.launcher.h < 30) df.push('launcherMissing');
      else if (dr.launcher.l < dr.sb.l - 1 || dr.launcher.r > dr.sb.r + 1) df.push('launcherOutside');
      if (dr.launcherText && !/^(All tools|Tools)$/.test(dr.launcherText)) df.push('launcherText=' + dr.launcherText.slice(0, 20));
      if (dr.clippedItems.length) df.push('navClipped=' + dr.clippedItems.join(','));
      const navScrollable = dr.navSh <= dr.navCh + 1 || /(auto|scroll)/.test(dr.navOverflowY) || /(auto|scroll)/.test(dr.navOverflowX);
      if (!navScrollable) df.push('navNotScrollable');
      if (dr.historyCount > 0 && dr.historyCh < 60) df.push('historyTiny=' + dr.historyCh);
      if (dr.profileCut) df.push('profileCut');
      if (dr.outside.length) df.push('outside=' + JSON.stringify(dr.outside.slice(0, 2)));
      check('drawer/sidebar ' + d.n, df.length === 0, df.join(', ') + ' ' + JSON.stringify({ sb: dr.sb, sbSh: dr.sbSh, sbCh: dr.sbCh, nav: dr.nav, navSh: dr.navSh, history: dr.history, profile: dr.profile, profileDisplay: dr.profileDisplay, service: dr.sbOverflowY }));
      if (d.w < 1200) {
        await c.ev("if (document.body.classList.contains('sidebar-drawer-open')) document.getElementById('historyToggle').click(); true");
        await c.sleep(180);
      }
      for (const page of SUB) {
        await c.ev("(()=>{ if (" + JSON.stringify(page) + " === 'tools') { const b = document.getElementById('sideNavToolsBtn'); if (b) b.click(); } else if (typeof navigatePage === 'function') { navigatePage(" + JSON.stringify(page) + ", { noFocus: true, noHistory: true }); } else { const b=document.querySelector('.side-nav-item[data-page-link=\"" + page + "\"]'); if(b) b.click(); } return true; })()");
        const ready = await c.waitFor("document.body.dataset.page === " + JSON.stringify(page) + " && !document.getElementById(" + JSON.stringify(HOST[page]) + ").hidden", 3000);
        await c.sleep(420);
        await c.ev("window.scrollTo(0, 0); true");
        await c.sleep(60);
        const m = await c.ev(PAGE_MEASURE + "(" + JSON.stringify(page) + "," + JSON.stringify(HOST[page]) + ")");
        const f = [];
        if (!ready) f.push('notReady');
        if (m.missing) f.push('hostMissing');
        else {
          if (m.page !== page) f.push('page=' + m.page);
          if (m.hostHidden) f.push('hostHidden');
          if (m.hostDisplay === 'none') f.push('hostNone');
          if (m.docSw > m.vw + 1) f.push('docScrollX ' + m.docSw + '/' + m.vw);
          if (m.hostSw > m.hostCw + 1) f.push('hostScrollX ' + m.hostSw + '/' + m.hostCw);
          if (!m.title || !m.titleR || m.titleR.h < 10 || m.titleR.w < 20) f.push('noTitle');
          if (m.titleR && (m.titleR.l < -1 || m.titleR.r > m.vw + 1 || m.titleR.t < m.topR.b - 1)) f.push('titleBad ' + JSON.stringify(m.titleR) + ' topB=' + m.topR.b);
          if (m.bannerR) {
            if (m.bannerR.t < m.topR.b - 1) f.push('bannerOverTopbar');
            if (m.stripR && m.bannerR.t < m.stripR.b - 1) f.push('bannerOverStrip');
            if (m.titleR && m.titleR.t < m.bannerR.b - 1) f.push('titleUnderBanner ' + JSON.stringify({ titleT: m.titleR.t, bannerB: m.bannerR.b }));
            if (m.hostR.t < m.bannerR.b - 1) f.push('hostUnderBanner');
          }
          if (!m.stripActiveInside && m.stripR) f.push('stripActiveOffscreen');
          if (m.compDisp !== 'none' && m.visibleCount > 0) f.push('composerVisible=' + m.compDisp);
          if (m.outside.length) f.push('outside=' + JSON.stringify(m.outside.slice(0, 3)));
          if (m.clipped.length) f.push('clipped=' + m.clipped.join('|'));
          if (m.topbarSw > m.topbarCw + 1) f.push('topbarOverflow');
          if (m.topbarOverChildren.length) f.push('topbarChildren=' + m.topbarOverChildren.join(','));
          if (m.topbarClipped.length) f.push('topbarClipped=' + m.topbarClipped.join(','));
          if (m.visibleCount < 2) f.push('noContent');
        }
        check('page ' + page + ' ' + d.n, f.length === 0, f.join(', ') + (m.missing ? '' : ' ' + JSON.stringify({ title: m.title, titleR: m.titleR, hostR: m.hostR, strip: m.stripR, active: m.stripActiveR, hostSw: m.hostSw, hostCw: m.hostCw, outside: m.outside })));
        if ([390, 280, 768, 568, 844].includes(d.w) && IMG_PAGES.has(page) && ((d.w === 390 && d.h === 844) || (d.w === 280 && d.h === 653) || (d.w === 768 && d.h === 1024) || (d.w === 568 && d.h === 320) || (d.w === 844 && d.h === 390))) {
          await c.shot('page-' + page + '-' + d.n + '.png');
        }
      }
      // Return to tutor for clean state
      await c.ev("(()=>{ if (typeof navigatePage === 'function') navigatePage('tutor', { noFocus: true, noHistory: true }); else { const b=document.querySelector('.side-nav-item[data-page-link=\"tutor\"]'); if(b) b.click(); } return true; })()");
      await c.sleep(420);
      check('runtime errors ' + d.n, c.errors.length === 0 && c.consoleErrors.length === 0 && c.netFail.length === 0, JSON.stringify({ errors: c.errors.slice(0, 3), console: c.consoleErrors.slice(0, 3), netFail: c.netFail.slice(0, 4) }));
    }
  } catch (e) {
    fail++; failures.push('QA crashed: ' + (e && e.stack || e)); console.log('CRASH ' + (e && e.stack || e));
    try { console.log('page state', JSON.stringify({ errors: c.errors, console: c.consoleErrors, netFail: c.netFail })); } catch (err) {}
  } finally {
    try { c.close(); } catch (e) {}
    try { pyFromScript('CLEAN_PY'); } catch (e) { console.log('cleanup warn', e.message); }
  }
  console.log('\nDEVICES SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed across ' + DEVICES.length + ' devices and ' + PAGES.length + ' pages; screenshots=' + OUT);
  if (fail) { console.log('Failures:\n - ' + failures.slice(0, 80).join('\n - ')); process.exitCode = 1; }
})();
