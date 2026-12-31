#!/usr/bin/env node
/* All-device responsive QA for the Zivo study surface (no LLM calls, no audio playback needed).
 *
 * Checks:
 *  A. 41 viewports: 280px fold -> 390px phones -> landscape phones -> tablets/split view ->
 *     laptops with browser-chrome heights -> desktops -> 3440 ultrawide -> 200-400% zoom.
 *     For each device: light home, sidebar/drawer, composer plus menu, Review overlay,
 *     Settings page, Tools page and Dark home. No scroll/overflow, orb/headline/cards
 *     never cross the topbar or composer, controls stay inside the viewport.
 *  B. Realistic transcript stress at 25 viewports: long replies, 2 MCQs, a validated
 *     diagram, long unbroken tokens in light chat and in Dark chat.
 *  C. Long multi-line composer input (6 sizes), 320px long toast, keyboard offset,
 *     live portrait<->landscape rotation without reload (home + chat), and long-filename
 *     upload chips.
 *  D. Safe-area / dynamic viewport / keyboard plumbing presence.
 *
 * Chrome CDP on 9222 with fake microphone flags; server on 8787:
 *   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --no-sandbox  *     --window-size=1440,900 --remote-debugging-port=9222 --user-data-dir=/tmp/chrome-zivo-resp  *     --use-fake-device-for-media-stream --use-fake-ui-for-media-stream  *     --use-file-for-fake-audio-capture="$PWD/sample_answer_48k.wav"  *     --autoplay-policy=no-user-gesture-required about:blank &
 *   node qa_responsive.js
 */
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const SHOTS = '/tmp/zivo_responsive_qa';
fs.mkdirSync(SHOTS, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const DEVICES = [
  {n:'fold-280x653',w:280,h:653,dpr:2,m:1},
  {n:'phone-320x480',w:320,h:480,dpr:2,m:1},
  {n:'phone-320x568',w:320,h:568,dpr:2,m:1},
  {n:'phone-360x560',w:360,h:560,dpr:2,m:1},
  {n:'phone-360x640',w:360,h:640,dpr:2,m:1},
  {n:'phone-375x600',w:375,h:600,dpr:2,m:1},
  {n:'phone-375x667',w:375,h:667,dpr:2,m:1},
  {n:'phone-375x812',w:375,h:812,dpr:3,m:1},
  {n:'phone-390x844',w:390,h:844,dpr:3,m:1},
  {n:'phone-412x915',w:412,h:915,dpr:3,m:1},
  {n:'phone-430x932',w:430,h:932,dpr:3,m:1},
  {n:'land-480x320',w:480,h:320,dpr:2,m:1},
  {n:'land-568x320',w:568,h:320,dpr:2,m:1},
  {n:'land-667x375',w:667,h:375,dpr:2,m:1},
  {n:'land-736x414',w:736,h:414,dpr:3,m:1},
  {n:'land-812x375',w:812,h:375,dpr:3,m:1},
  {n:'land-844x390',w:844,h:390,dpr:3,m:1},
  {n:'land-896x414',w:896,h:414,dpr:3,m:1},
  {n:'land-932x430',w:932,h:430,dpr:3,m:1},
  {n:'tablet-600x960',w:600,h:960,dpr:2,m:1},
  {n:'tablet-768x1024',w:768,h:1024,dpr:2,m:1},
  {n:'tablet-768x600',w:768,h:600,dpr:2,m:1},
  {n:'tablet-820x1180',w:820,h:1180,dpr:2,m:1},
  {n:'tablet-834x1194',w:834,h:1194,dpr:2,m:1},
  {n:'tablet-1024x768',w:1024,h:768,dpr:2,m:1},
  {n:'tablet-1180x820',w:1180,h:820,dpr:2,m:1},
  {n:'laptop-1280x720',w:1280,h:720,dpr:2,m:0},
  {n:'laptop-1280x650',w:1280,h:650,dpr:2,m:0},
  {n:'laptop-1366x650',w:1366,h:650,dpr:1,m:0},
  {n:'laptop-1366x768',w:1366,h:768,dpr:1,m:0},
  {n:'laptop-1440x700',w:1440,h:700,dpr:1,m:0},
  {n:'desktop-1440x900',w:1440,h:900,dpr:1,m:0},
  {n:'desktop-1536x864',w:1536,h:864,dpr:1,m:0},
  {n:'desktop-1680x1050',w:1680,h:1050,dpr:1,m:0},
  {n:'desktop-1920x1080',w:1920,h:1080,dpr:1,m:0},
  {n:'desktop-2560x1440',w:2560,h:1440,dpr:1,m:0},
  {n:'ultrawide-3440',w:3440,h:1440,dpr:1,m:0},
  {n:'zoom200-720x450',w:720,h:450,dpr:1,m:0},
  {n:'zoom250-640x360',w:640,h:360,dpr:1,m:0},
  {n:'zoom300-480x270',w:480,h:270,dpr:1,m:0},
  {n:'zoom400-320x225',w:320,h:225,dpr:1,m:0},
];
const CONTENT_DEVICES = ['fold-280x653','phone-320x480','phone-320x568','phone-360x560','phone-375x667','phone-390x844','phone-430x932','land-480x320','land-568x320','land-667x375','land-844x390','land-932x430','tablet-600x960','tablet-768x1024','tablet-768x600','tablet-1024x768','tablet-1180x820','laptop-1280x650','laptop-1366x650','desktop-1440x900','desktop-1920x1080','ultrawide-3440','zoom200-720x450','zoom300-480x270','zoom400-320x225'].map(n => DEVICES.find(d => d.n === n));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; } else { fail++; failures.push(name + (detail ? ': ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }

(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('evaluate: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const waitFor = async (expr, ms = 6000, step = 90) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(step); } return false; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(SHOTS, name), Buffer.from(r.data, 'base64')); };
  const setVp = async (w, h, dpr, m) => { await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!m }); await sleep(140); };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(120); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string' && (await ev("document.body.dataset.zsSimple")) === '1' && (await ev("!!document.getElementById('heroOrbBtn')"))) break; } catch (e) {} } await sleep(420); };
  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable');
  // Home is tested on Auto + system light. Dark checks choose Dark explicitly below.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });

  // ---------- Shared measurement helpers ----------
  const HOME = "(() => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const style=s=>{const e=q(s);return e?getComputedStyle(e).display:'none'}; const top=rr(q('.topbar')), wrap=rr(q('.composer-wrap')), comp=rr(q('.composer')); const cardInfo=b=>{const x=rr(b), art=b.querySelector('.sug-art'), img=art?art.querySelector('img'):null, ar=rr(art), acs=art?getComputedStyle(art):null; return {...x, art: ar, artVis: !!(acs&&acs.display!=='none'&&acs.visibility!=='hidden'&&ar&&ar.w>8&&ar.h>8), imgOk: !!(img&&img.complete&&img.naturalWidth>0), text: String(b.textContent||'').trim().slice(0,40)};}; const kids=sel=>[...document.querySelectorAll(sel)].map(e=>{const r=rr(e), cs=getComputedStyle(e); return {sel:e.id?('#'+e.id):('.'+String(e.className||'').split(' ')[0]), d:cs.display, v:cs.visibility, ...r};}); return {sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,top,wrap,comp,h1:rr(q('#welcome h1')),orb:rr(q('#heroOrbBtn')),sub:{...rr(q('#welcome .welcome-sub')),d:style('#welcome .welcome-sub')},sugg:{...rr(q('#welcome .welcome-suggestions')),d:style('#welcome .welcome-suggestions')},cards:[...document.querySelectorAll('#welcome .suggestion')].map(cardInfo),topKids:kids('.topbar #historyToggle, .topbar #topbarTitle, .topbar #zsMcqLink, .topbar #zsSpeakBtn'),compKids:kids('.composer > .zivo-upload-btn, .composer > #input, .composer > #zsMicBtn, .composer > #sendBtn'),theme:document.documentElement.dataset.theme,bodyBg:getComputedStyle(document.body).backgroundColor}; })()";
  function homeFails(m, dark) {
    const f = [];
    if (m.sw > m.vw + 1) f.push('scrollX ' + m.sw + '/' + m.vw);
    if (m.sh > m.vh + 1) f.push('scrollY ' + m.sh + '/' + m.vh);
    if (!m.top || m.top.h < 40) f.push('topbar');
    if (m.h1 && m.h1.w > 1) {
      if (m.h1.l < -1 || m.h1.r > m.vw + 1) f.push('h1X');
      if (m.h1.t < m.top.b - 1) f.push('h1UnderTopbar');
      if (m.h1.b > m.wrap.t + 1) f.push('h1BehindComposer');
      if (m.h1.b > m.vh + 1) f.push('h1BelowFold');
      if (m.orb && m.orb.w > 1 && m.orb.b > m.h1.t + 1) f.push('orbOverH1');
    } else f.push('noH1');
    if (!m.orb || m.orb.w < 16 || m.orb.h < 16) f.push('orbMissing');
    else {
      if (m.orb.l < -1 || m.orb.r > m.vw + 1) f.push('orbX');
      if (m.orb.t < m.top.b - 1) f.push('orbUnderTopbar');
      if (m.orb.b > m.wrap.t + 1) f.push('orbBehindComposer');
      if (m.orb.b > m.vh + 1) f.push('orbBelowFold');
    }
    if (m.sugg.d !== 'none' && m.sugg.w > 2) {
      if (m.cards.length !== 4) f.push('cards=' + m.cards.length);
      if (m.cards.some(c => c.l < -1 || c.r > m.vw + 1)) f.push('cardX');
      if (m.cards.some(c => c.b > m.wrap.t + 1)) f.push('cardBehindComposer');
      if (m.cards.some(c => c.t < m.top.b - 1)) f.push('cardUnderTopbar');
      if (m.cards.some(c => !c.artVis || !c.imgOk)) f.push('cardArt');
      if (m.sugg.b > m.wrap.t + 1) f.push('suggestionsBehindComposer');
    } else {
      // Tiny/landscape screens intentionally hide the suggestion cards.
      if (m.cards.some(c => c.w > 1 || c.h > 1)) f.push('cardsShown');
    }
    if (!m.comp || m.comp.t < 0 || m.comp.b > m.vh + 1 || m.comp.l < -1 || m.comp.r > m.vw + 1) f.push('composerOut');
    for (const k of m.compKids) {
      if (k.d === 'none' || k.v === 'hidden' || k.w < 8 || k.h < 8) { f.push('compPartMissing ' + k.sel); continue; }
      if (k.l < m.comp.l - 1 || k.r > m.comp.r + 1 || k.t < m.comp.t - 2 || k.b > m.comp.b + 2) f.push('compPartOut ' + k.sel);
    }
    const visTop = m.topKids.filter(k => k.d !== 'none' && k.v !== 'hidden' && k.w > 1 && k.h > 1);
    for (const k of visTop) {
      if (k.l < -1 || k.r > m.vw + 1 || k.t < m.top.t - 1 || k.b > m.top.b + 1) f.push('topbarChildOut ' + k.sel);
    }
    for (let i = 0; i < visTop.length; i++) for (let j = i + 1; j < visTop.length; j++) {
      const a = visTop[i], b = visTop[j];
      if (a.l < b.r - 1 && b.l < a.r - 1 && a.t < b.b - 1 && b.t < a.b - 1) f.push('topbarOverlap ' + a.sel + '/' + b.sel);
    }
    if (dark) {
      const rgb = String(m.bodyBg).match(/\d+/g) || [];
      if (!(rgb.length >= 3 && Math.max(+rgb[0], +rgb[1], +rgb[2]) < 100)) f.push('notDark ' + m.bodyBg);
      if (m.theme !== 'dark') f.push('theme=' + m.theme);
    }
    return f;
  }
  async function navigate(page, opts) { await ev("(()=>{ if (typeof window.navigatePage === 'function') { window.navigatePage(" + JSON.stringify(page) + ", " + JSON.stringify(opts || { noFocus: true, noHistory: true }) + "); return true; } const b=document.querySelector('.side-nav-item[data-page-link=\"" + page + "\"]'); if (b) b.click(); return true; })()"); }

  // ---------- A. Device matrix: home, drawer, plus menu, review, settings, tools, dark home ----------
  await load();
  for (const d of DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await load();
    // Light home
    const hm = await ev(HOME); let hf = homeFails(hm, false);
    check('home light ' + d.n, hf.length === 0, hf.join(', ') + ' ' + JSON.stringify({h1:hm.h1,orb:hm.orb,sugg:hm.sugg,cards:hm.cards.map(c=>({t:c.t,b:c.b,l:c.l,r:c.r,w:c.w,h:c.h,art:c.artVis})),wrap:hm.wrap,vh:hm.vh,sh:hm.sh}));
    await shot('home-light-' + d.n + '.png');

    // Sidebar (static on desktop, drawer on tablet/phone)
    const isDrawer = await ev("(()=>{const b=document.getElementById('historyToggle'); return !!(b && getComputedStyle(b).display!=='none' && b.getBoundingClientRect().width>1);})()");
    if (isDrawer) { await ev("document.getElementById('historyToggle').click(); true"); await sleep(320); }
    const dr = await ev("(() => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const sb=q('#historySidebar'); if(!sb) return {missing:true}; const cs=getComputedStyle(sb); const rows=['sidebarNewChat','reviewOpenBtn','sideNavToolsBtn','zsSettingsBtn'].map(id=>{const e=document.getElementById(id); const r=rr(e); const lbl=e?e.querySelector('.history-new-label,.review-open-label,.side-nav-launcher-label,.zs-side-label'):null; return {id, r, vis:!!(e&&getComputedStyle(e).display!=='none'&&cs.visibility!=='hidden'&&r&&r.w>2&&r.h>2), clip:!!(lbl&&lbl.clientWidth>0&&lbl.scrollWidth>lbl.clientWidth+2)};}); const hs=q('#historyScroll'); return {open:document.body.classList.contains('sidebar-drawer-open'), sb:rr(sb), sw:sb.scrollWidth, cw:sb.clientWidth, sh:sb.scrollHeight, ch:sb.clientHeight, ovY:cs.overflowY, vis:cs.display!=='none'&&cs.visibility!=='hidden', rows, history: rr(hs)}; })()");
    const df = [];
    if (dr.missing) df.push('sidebarMissing');
    else {
      if (isDrawer && !dr.open) df.push('drawerNotOpen');
      if (!dr.vis) df.push('sidebarHidden');
      if (dr.sw > dr.cw + 1) df.push('sidebarScrollX');
      if (dr.sb.l < -1 || dr.sb.r > d.w + 1 || dr.sb.t < -1 || dr.sb.b > d.h + 1) df.push('sidebarOut');
      if (dr.sh > dr.ch + 1 && !/(auto|scroll)/.test(dr.ovY)) df.push('sidebarCut');
      if (dr.rows.some(r => !r.vis)) df.push('rowsMissing');
      if (dr.rows.some(r => r.r && (r.r.l < dr.sb.l - 1 || r.r.r > dr.sb.r + 1 || r.r.t < dr.sb.t - 1 || r.r.b > dr.sb.b + 1))) df.push('rowOut');
      if (dr.rows.some(r => r.r && (r.r.h < 28 || r.r.w < 120))) df.push('rowTiny');
      if (dr.rows.some(r => r.clip)) df.push('rowClipped');
      if (dr.history && dr.history.w > 2 && dr.history.h < 40) df.push('historyTiny');
    }
    check('sidebar/drawer ' + d.n, df.length === 0, df.join(', ') + ' ' + JSON.stringify(dr));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','tablet-768x600','desktop-1440x900'].includes(d.n)) await shot('drawer-' + d.n + '.png');
    if (isDrawer) { await ev("if(document.body.classList.contains('sidebar-drawer-open')) document.getElementById('historyToggle').click(); true"); await sleep(180); }

    // Composer plus menu
    await ev("(()=>{const b=document.querySelector('.composer > .zivo-upload-btn'); if(b) b.click(); return true;})()");
    let opened = await waitFor("!!document.querySelector('.zl-pop.zl-plus-menu')", 1400);
    if (!opened) { await ev("(()=>{const b=document.querySelector('.composer > .zivo-upload-btn'); if(b) b.dispatchEvent(new CustomEvent('zivo-upload-plus',{bubbles:true})); return true;})()"); opened = await waitFor("!!document.querySelector('.zl-pop.zl-plus-menu')", 900); }
    const pm = await ev("(() => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const m=q('.zl-pop.zl-plus-menu'); if(!m) return {missing:true}; const cs=getComputedStyle(m); const rows=[...m.querySelectorAll('.zl-plus-row')]; return {r:rr(m), sw:m.scrollWidth, cw:m.clientWidth, sh:m.scrollHeight, ch:m.clientHeight, ovY:cs.overflowY, rows:rows.length, rowOut:rows.filter(e=>{const x=e.getBoundingClientRect(); const mr=m.getBoundingClientRect(); return x.left<mr.left-1 || x.right>mr.right+1;}).length, vw:innerWidth, vh:innerHeight}; })()");
    const pf = [];
    if (pm.missing) pf.push('plusMenuMissing');
    else {
      if (pm.r.l < -1 || pm.r.r > pm.vw + 1 || pm.r.t < -1 || pm.r.b > pm.vh + 1) pf.push('plusMenuOut');
      if (pm.sw > pm.cw + 1) pf.push('plusMenuScrollX');
      if (pm.sh > pm.ch + 1 && !/(auto|scroll)/.test(pm.ovY)) pf.push('plusMenuCut');
      if (pm.rows < 7 || pm.rowOut) pf.push('plusRows');
    }
    check('plus menu ' + d.n, pf.length === 0, pf.join(', ') + ' ' + JSON.stringify(pm));
    if (['phone-320x480','phone-390x844','land-568x320'].includes(d.n)) await shot('plus-menu-' + d.n + '.png');
    await ev("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); true"); await sleep(140);
    if (await ev("!!document.querySelector('.zl-pop.zl-plus-menu')")) { await ev("document.querySelectorAll('.zl-pop').forEach(e=>e.remove()); true"); }

    // Review overlay
    await ev("(()=>{const b=document.getElementById('reviewOpenBtn'); if(b) b.click(); return true;})()");
    const revOpen = await waitFor("(()=>{const o=document.getElementById('reviewOverlay'); return !!(o && !o.hidden && getComputedStyle(o).display!=='none' && document.getElementById('reviewPanel'));})()", 5000);
    await sleep(260);
    const rv = await ev("(() => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const ov=q('#reviewOverlay'), p=q('#reviewPanel'), body=q('#reviewBody'); if(!ov||!p) return {missing:true}; const cs=getComputedStyle(p), bcs=body?getComputedStyle(body):null; return {vis:!ov.hidden&&getComputedStyle(ov).display!=='none', p:rr(p), pSw:p.scrollWidth, pCw:p.clientWidth, pSh:p.scrollHeight, pCh:p.clientHeight, ovY:cs.overflowY, body:rr(body), bodySh:body?body.scrollHeight:0, bodyCh:body?body.clientHeight:0, bodyOvY:bcs?bcs.overflowY:'', close:rr(q('#reviewClose')), sw:document.documentElement.scrollWidth, vw:innerWidth, vh:innerHeight}; })()");
    const rf = [];
    if (!revOpen || rv.missing || !rv.vis) rf.push('reviewNotOpen');
    else {
      if (rv.p.l < -1 || rv.p.r > rv.vw + 1 || rv.p.t < -1 || rv.p.b > rv.vh + 1) rf.push('panelOut');
      if (rv.pSw > rv.pCw + 1) rf.push('panelScrollX');
      const scrollable = /(auto|scroll)/.test(rv.ovY) || (rv.body && /(auto|scroll)/.test(rv.bodyOvY));
      if ((rv.pSh > rv.pCh + 1 || (rv.body && rv.bodySh > rv.bodyCh + 1)) && !scrollable) rf.push('panelCut');
      if (rv.sw > rv.vw + 1) rf.push('docScrollX');
      if (rv.close && (rv.close.l < rv.p.l - 1 || rv.close.r > rv.p.r + 1 || rv.close.t < rv.p.t - 1 || rv.close.b > rv.p.b + 1)) rf.push('closeOut');
    }
    check('review overlay ' + d.n, rf.length === 0, rf.join(', ') + ' ' + JSON.stringify({p:rv.p, body:rv.body, pSh:rv.pSh, pCh:rv.pCh, ovY:rv.ovY, bodyOv:rv.bodyOvY}));
    if (['phone-320x480','phone-390x844','land-568x320','tablet-768x1024'].includes(d.n)) await shot('review-' + d.n + '.png');
    await ev("(()=>{const b=document.getElementById('reviewClose'); const o=document.getElementById('reviewOverlay'); if(b && o && !o.hidden) b.click(); return true;})()"); await sleep(180);

    // Settings + Tools pages
    const PAGE_MEASURE = "((page, hostId) => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const host=document.getElementById(hostId); if(!host) return {missing:true}; const csHost=getComputedStyle(host); const title=host.querySelector('.page-title,.tools-page-title'); const scrollableAncestor=el=>{let a=el.parentElement; while(a&&a!==document.body&&a!==document.documentElement){const cs=getComputedStyle(a); if(/(auto|scroll|hidden|clip)/.test(cs.overflowX)&&a.scrollWidth>a.clientWidth+1) return true; a=a.parentElement;} return false;}; const outside=[]; for(const el of host.querySelectorAll('*')){ if(el.closest('[hidden],.sr-only,[aria-hidden=\"true\"]')) continue; if(['SCRIPT','STYLE','NOSCRIPT'].includes(el.tagName)) continue; const cs=getComputedStyle(el); if(cs.display==='none'||cs.visibility==='hidden'||Number(cs.opacity)===0) continue; const r=el.getBoundingClientRect(); if(r.width<2||r.height<2) continue; if((r.right>innerWidth+1||r.left<-1)&&cs.position!=='fixed'&&!scrollableAncestor(el)){ if(outside.length<5) outside.push({tag:el.tagName,cls:String(el.className||'').slice(0,40),r:rr(el)}); } } const tab=q('#zsMobileTabBar'); const tr=tab&&getComputedStyle(tab).display!=='none'?rr(tab):null; const top=rr(q('.topbar')); return {page:document.body.dataset.page, hostHidden:host.hidden, hostDisplay:csHost.display, host:rr(host), hostSw:host.scrollWidth, hostCw:host.clientWidth, sw:document.documentElement.scrollWidth, vw:innerWidth, vh:innerHeight, title:title?title.textContent:'' , titleR:rr(title), top, tab:tr, outside}; })";
    for (const [page, hostId] of [['settings','pageSettings'],['tools','pageTools']]) {
      await navigate(page); const ready = await waitFor("document.body.dataset.page === " + JSON.stringify(page) + " && !document.getElementById(" + JSON.stringify(hostId) + ").hidden", 4000);
      await sleep(360);
      const m = await ev(PAGE_MEASURE + "(" + JSON.stringify(page) + "," + JSON.stringify(hostId) + ")");
      const f = [];
      if (!ready) f.push('notReady');
      if (m.missing) f.push('hostMissing');
      else {
        if (m.page !== page) f.push('page=' + m.page);
        if (m.hostHidden) f.push('hostHidden');
        if (m.hostDisplay === 'none') f.push('hostNone');
        if (m.sw > m.vw + 1) f.push('docScrollX ' + m.sw + '/' + m.vw);
        if (m.hostSw > m.hostCw + 1) f.push('hostScrollX ' + m.hostSw + '/' + m.hostCw);
        if (!m.titleR || m.titleR.h < 10 || m.titleR.w < 20) f.push('noTitle');
        if (m.titleR && (m.titleR.l < -1 || m.titleR.r > m.vw + 1 || m.titleR.t < m.top.b - 1)) f.push('titleBad');
        if (m.outside.length) f.push('outside=' + JSON.stringify(m.outside.slice(0, 2)));
        if (m.tab && (m.tab.l < -1 || m.tab.r > m.vw + 1 || m.tab.b > m.vh + 1)) f.push('tabbarOut');
      }
      check(page + ' page ' + d.n, f.length === 0, f.join(', ') + ' ' + JSON.stringify({title:m.title, titleR:m.titleR, hostSw:m.hostSw, hostCw:m.hostCw, sw:m.sw, outside:m.outside}));
      if (['phone-320x480','phone-390x844','land-568x320','tablet-768x1024'].includes(d.n)) await shot(page + '-' + d.n + '.png');
    }
    // Return to tutor/home for the dark home pass
    await navigate('tutor'); await waitFor("document.body.dataset.page === 'tutor' && !document.getElementById('welcome').hidden", 3000); await sleep(260);
    await ev("(()=>{ if (typeof themePref !== 'undefined' && typeof applyTheme === 'function') { themePref='dark'; applyTheme(false); } else { document.documentElement.dataset.theme='dark'; } return true; })()"); await sleep(260);
    const dm = await ev(HOME); const df2 = homeFails(dm, true);
    check('home dark ' + d.n, df2.length === 0, df2.join(', ') + ' ' + JSON.stringify({h1:dm.h1,orb:dm.orb,wrap:dm.wrap,vh:dm.vh,theme:dm.theme,bg:dm.bodyBg}));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','tablet-768x1024','desktop-1440x900'].includes(d.n)) await shot('home-dark-' + d.n + '.png');
  }

  // ---------- B. Realistic transcript stress (light + dark chat) ----------
  const goodSvg = fs.readFileSync(path.join(process.cwd(), 'harness/skills/diagram/scripts/fixtures/good.svg'), 'utf8');
  const replyA = 'A stack and a queue are both linear collections, but they remove items from opposite ends. ' + 'A stack follows last in, first out: the most recently added item leaves first, like plates on a spring-loaded pile. A queue follows first in, first out: the oldest item leaves first, like people in a checkout line. '.repeat(4);
  const replyB = 'Sunlight is a mixture of wavelengths. Air molecules are much smaller than the wavelengths of visible light, so they scatter short-wavelength blue light far more strongly than long-wavelength red light. That scattered blue reaches your eyes from every direction, which is why the clear sky looks blue. '.repeat(4);
  const quizA = {question:'Which option correctly describes how a stack and a queue remove items?', options:['A stack removes the newest item first; a queue removes the oldest item first.','A stack removes the oldest item first; a queue removes the newest item first.','Both remove the most recently added item first.','Both remove items strictly in arrival order.'], answer:0, explanation:'A stack is LIFO and a queue is FIFO; the other choices swap or merge those rules.'};
  const quizB = {question:'Which statement best explains why the sky is blue?', options:['Air absorbs red light, leaving mostly blue to reach us.','The sky reflects the blue colour of the oceans.','Air molecules scatter short-wavelength blue light much more strongly than long-wavelength red light.','The Sun emits far more blue light than red light.'], answer:2, explanation:'Rayleigh scattering redirects short wavelengths from all directions of the sky toward your eyes.'};
  await setVp(1440, 900, 1, 0); await load();
  const built = await ev("(() => { const dg="+JSON.stringify(goodSvg)+", qa="+JSON.stringify(quizA)+", qb="+JSON.stringify(quizB)+", ra="+JSON.stringify(replyA)+", rb="+JSON.stringify(replyB)+"; hideWelcome(); addUser('Explain stacks and queues please. '+ 'W'.repeat(170)); const r1=addAssistant(ra, null, 'max', qa, dg, null); r1.complete(); addUser('Why is the sky blue?'); const r2=addAssistant(rb, null, 'max', qb, null, null); r2.complete(); setState('idle'); jumpDown(); return {msgs:document.querySelectorAll('#thread .msg').length,quiz:document.querySelectorAll('.quiz').length,diagrams:document.querySelectorAll('.diagram-card svg').length}; })()");
  check('stress transcript built (2 long replies, 2 MCQs, 1 Pi-format diagram, unbroken token)', built.msgs === 4 && built.quiz === 2 && built.diagrams === 1, JSON.stringify(built));
  const TEXTM = "(() => { const q=s=>document.querySelector(s), rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),l:Math.round(r.left),r:Math.round(r.right),w:Math.round(r.width),h:Math.round(r.height)}}; const over=[]; for (const el of document.querySelectorAll('#thread *')) { if (el.closest('svg')) continue; const r=el.getBoundingClientRect(); if (r.width>2 && (r.right>innerWidth+1 || r.left<-1)) { over.push((el.tagName||'')+'.'+(typeof el.className==='string'?el.className:'').slice(0,26)); if (over.length>=5) break; } } const last=[...document.querySelectorAll('#thread .msg')].pop(); const comp=rr(q('.composer')), input=rr(q('#input')), strip=q('#zl-state-strip'); return {state,voiceOpen:document.body.classList.contains('voice-open'),bg:getComputedStyle(document.body).backgroundColor,placeholder:q('#input').placeholder,sendD:getComputedStyle(q('#sendBtn')).display,sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight,over,scrollY:Math.round(window.scrollY),lastB:last?Math.round(last.getBoundingClientRect().bottom):null,comp:{t:comp.t,b:comp.b,l:comp.l,r:comp.r,sw:q('.composer').scrollWidth,cw:q('.composer').clientWidth},input:{l:input.l,r:input.r,w:input.w},strip: !!(strip && !strip.hidden && getComputedStyle(strip).display!=='none')}; })()";
  for (const d of CONTENT_DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await sleep(220); await ev('jumpDown()'); await sleep(140);
    const m = await ev(TEXTM); const f = [];
    if (m.sw > m.vw + 1) f.push('scrollX'); if (m.over.length) f.push('over[' + m.over.join('|') + ']'); if (m.lastB !== null && m.lastB > m.comp.t - 1) f.push('lastUnderPill'); if (m.scrollY < 1) f.push('notScrolled'); if (m.comp.b > m.vh + 1) f.push('pillBelow'); if (m.comp.l < 0 || m.comp.r > m.vw + 1) f.push('pillX'); if (m.input.w < 28) f.push('inputTiny=' + m.input.w); if (m.lastB !== null && m.lastB > m.vh + 1) f.push('lastBelow'); if (m.strip) f.push('statePillShown');
    check('light transcript ' + d.n, f.length === 0, f.join(', ') + ' ' + JSON.stringify({lastB:m.lastB,comp:m.comp,input:m.input,vh:m.vh,sw:m.sw}));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','land-667x375','tablet-768x600','zoom400-320x225'].includes(d.n)) await shot('light-transcript-' + d.n + '.png');
  }
  await setVp(390, 844, 3, 1); await sleep(400);
  await ev("(()=>{ if (typeof themePref !== 'undefined' && typeof applyTheme === 'function') { themePref='dark'; applyTheme(false); } else { document.documentElement.dataset.theme='dark'; } hideWelcome(); jumpDown(); return true; })()");
  for (const d of CONTENT_DEVICES) {
    await setVp(d.w, d.h, d.dpr, d.m); await sleep(230); await ev('jumpDown()'); await sleep(130);
    const m = await ev(TEXTM); const f = [];
    if (m.voiceOpen) f.push('voiceOpen'); if (m.placeholder.indexOf('Ask anything') !== 0) f.push('placeholder=' + m.placeholder); if (m.sendD === 'none') f.push('sendHidden'); if (m.sw > m.vw + 1) f.push('scrollX'); if (m.over.length) f.push('over[' + m.over.join('|') + ']'); if (m.lastB !== null && m.lastB > m.comp.t - 1) f.push('lastUnderPill'); if (m.comp.b > m.vh + 1) f.push('pillBelow'); if (m.comp.l < 0 || m.comp.r > m.vw + 1) f.push('pillX'); if (m.input.w < 28) f.push('inputTiny=' + m.input.w); if (m.lastB !== null && m.lastB > m.vh + 1) f.push('lastBelow'); if (m.strip) f.push('statePillShown');
    if (d.n === 'desktop-1440x900' || d.n === 'tablet-768x1024' || d.n === 'phone-390x844') { const rgb = String(m.bg).match(/\d+/g) || []; if (!(rgb.length >= 3 && Math.max(+rgb[0], +rgb[1], +rgb[2]) < 80)) f.push('notDark'); }
    check('dark transcript ' + d.n, f.length === 0, f.join(', ') + ' ' + JSON.stringify({lastB:m.lastB,comp:m.comp,vh:m.vh,placeholder:m.placeholder}));
    if (['fold-280x653','phone-320x480','phone-390x844','land-568x320','land-667x375','tablet-768x600','zoom400-320x225'].includes(d.n)) await shot('dark-transcript-' + d.n + '.png');
  }

  // ---------- C. Composer growth, toast, keyboard offset, live rotation, upload chips ----------
  const longQ = 'Explain step by step how a hash table resolves collisions with separate chaining, including load factor, resizing, worst-case complexity, and one concrete example with keys 12, 22 and 32. '.repeat(3);
  for (const n of ['fold-280x653','phone-320x480','phone-390x844','land-568x320','zoom400-320x225','desktop-1440x900']) {
    const d = DEVICES.find(x => x.n === n); await setVp(d.w, d.h, d.dpr, d.m); await load();
    const r = await ev("(() => { const i=document.getElementById('input'); i.value="+JSON.stringify(longQ)+"; i.dispatchEvent(new Event('input',{bubbles:true})); const comp=document.querySelector('.composer').getBoundingClientRect(), wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), h1=document.querySelector('#welcome h1'), hd=h1?h1.getBoundingClientRect():null, send=document.getElementById('sendBtn').getBoundingClientRect(); return {sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,compT:Math.round(comp.top),compB:Math.round(comp.bottom),compL:Math.round(comp.left),compR:Math.round(comp.right),h1B:hd&&hd.width>1?Math.round(hd.bottom):0,wrapT:Math.round(wrap.top),sendR:Math.round(send.right),sendB:Math.round(send.bottom),h:Math.round(i.getBoundingClientRect().height),inputIn: i.getBoundingClientRect().left>=comp.left-1 && i.getBoundingClientRect().right<=comp.right+1}; })()");
    const f = []; if (r.sw > r.vw + 1) f.push('scrollX'); if (r.sh > r.vh + 1) f.push('scrollY'); if (r.compT < 0) f.push('pillOffTop'); if (r.compB > r.vh + 1) f.push('pillBelow'); if (r.h1B > r.compT + 1) f.push('h1BehindPill'); if (r.sendR > r.compR + 1 || r.sendB > r.compB + 1) f.push('sendOut'); if (!r.inputIn) f.push('inputOut'); if (r.h < 32 || r.h > 185) f.push('inputH=' + r.h);
    check('long multi-line input ' + n, f.length === 0, f.join(', ') + ' ' + JSON.stringify(r));
    if (n === 'fold-280x653' || n === 'land-568x320') await shot('long-input-' + n + '.png');
  }
  await setVp(320, 480, 2, 1); await load();
  const toast = await ev("(() => { toast('Microphone unavailable: this is a deliberately long device-level error toast that must wrap inside a tiny viewport without clipping or horizontal scrolling.'); const r=document.getElementById('toast').getBoundingClientRect(); return {l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height),sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight}; })()");
  check('320px long toast wraps inside viewport', toast.l >= -1 && toast.r <= toast.vw + 1 && toast.b <= toast.vh + 1 && toast.sw <= toast.vw + 1 && toast.w > 200 && toast.t >= 0, JSON.stringify(toast));
  await setVp(390, 844, 3, 1); await load();
  const kb = await ev("(() => { document.documentElement.style.setProperty('--kb-offset','320px'); const wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), comp=document.querySelector('.composer').getBoundingClientRect(); const out={wrapB:Math.round(wrap.bottom),compB:Math.round(comp.bottom),compT:Math.round(comp.top),vh:innerHeight}; document.documentElement.style.removeProperty('--kb-offset'); return out; })()");
  check('on-screen keyboard offset lifts fixed composer above keyboard', kb.wrapB === 844 - 320 && kb.compB <= 844 - 320 + 1 && kb.compT > 0, JSON.stringify(kb));

  // Live rotation without reload (home + chat)
  await setVp(390, 844, 3, 1); await load();
  await ev("themePref='dark'; applyTheme(false);"); await sleep(200);
  const rotA = await ev("(()=>{const o=document.getElementById('heroOrbBtn').getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(), cards=[...document.querySelectorAll('#welcome .suggestion')].map(e=>e.getBoundingClientRect().height); return {orbW:Math.round(o.width),cards:cards.filter(x=>x>10).length,sw:document.documentElement.scrollWidth,vw:innerWidth,compCx:Math.round(c.left+c.width/2),orbCx:Math.round(o.left+o.width/2)};})()");
  await setVp(844, 390, 3, 1); await sleep(320);
  const rotB = await ev("(()=>{const o=document.getElementById('heroOrbBtn').getBoundingClientRect(), h=document.querySelector('#welcome h1').getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {orbW:Math.round(o.width),orbT:Math.round(o.top),orbB:Math.round(o.bottom),h1T:Math.round(h.top),h1B:Math.round(h.bottom),compT:Math.round(c.top),compB:Math.round(c.bottom),sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,vw:innerWidth,vh:innerHeight,theme:document.documentElement.dataset.theme};})()");
  await shot('rotation-landscape-dark.png');
  await setVp(390, 844, 3, 1); await sleep(320);
  const rotC = await ev("(()=>{const o=document.getElementById('heroOrbBtn').getBoundingClientRect(), cards=[...document.querySelectorAll('#welcome .suggestion')].filter(e=>e.getBoundingClientRect().height>10).length; return {orbW:Math.round(o.width),cards,sw:document.documentElement.scrollWidth,vw:innerWidth,theme:document.documentElement.dataset.theme};})()");
  check('live rotation 390×844 → 844×390 → 390×844 keeps Dark home fitted and balanced', rotA.orbW >= 100 && rotA.cards === 4 && rotA.orbCx === rotA.compCx && rotA.sw <= 391 && rotB.orbW >= 28 && rotB.h1T >= 52 && rotB.orbB <= rotB.h1T + 1 && rotB.h1B <= rotB.compT + 1 && rotB.compB <= 391 && rotB.sw <= 845 && rotB.sh <= 391 && rotB.theme === 'dark' && rotC.orbW >= 100 && rotC.cards === 4 && rotC.sw <= 391 && rotC.theme === 'dark', JSON.stringify({rotA, rotB, rotC}));
  // Chat rotation without reload
  await load();
  await ev("(()=>{ hideWelcome(); addUser('Explain stacks and queues please.'); const r=addAssistant("+JSON.stringify(replyA)+", null, 'max', "+JSON.stringify(quizA)+", null, null); r.complete(); setState('idle'); jumpDown(); return true; })()"); await sleep(350); await ev("jumpDown(); true"); await sleep(220);
  const cr1 = await ev("(()=>{const last=[...document.querySelectorAll('#thread .msg')].pop().getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(); return {lastB:Math.round(last.bottom),compT:Math.round(c.top),sw:document.documentElement.scrollWidth,vw:innerWidth};})()");
  await setVp(844, 390, 3, 1); await sleep(260); await ev('jumpDown()'); await sleep(160);
  const cr2 = await ev("(()=>{const last=[...document.querySelectorAll('#thread .msg')].pop().getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(), i=document.getElementById('input').getBoundingClientRect(); return {lastB:Math.round(last.bottom),compT:Math.round(c.top),compB:Math.round(c.bottom),inputW:Math.round(i.width),sw:document.documentElement.scrollWidth,vw:innerWidth,vh:innerHeight};})()");
  await setVp(390, 844, 3, 1); await sleep(260); await ev('jumpDown()'); await sleep(160);
  const cr3 = await ev("(()=>{const last=[...document.querySelectorAll('#thread .msg')].pop().getBoundingClientRect(), c=document.querySelector('.composer').getBoundingClientRect(), i=document.getElementById('input').getBoundingClientRect(); return {lastB:Math.round(last.bottom),compT:Math.round(c.top),inputW:Math.round(i.width),sw:document.documentElement.scrollWidth,vw:innerWidth};})()");
  check('live rotation keeps the chat transcript above the composer in portrait and landscape', cr1.lastB <= cr1.compT + 1 && cr1.sw <= 391 && cr2.lastB <= cr2.compT + 1 && cr2.compB <= 391 && cr2.inputW >= 28 && cr2.sw <= 845 && cr2.vh === 390 && cr3.lastB <= cr3.compT + 1 && cr3.inputW >= 28 && cr3.sw <= 391, JSON.stringify({cr1, cr2, cr3}));

  // Upload chips with a long filename
  const uploadFile = '/tmp/Zivo_responsive_attachment_with_a_very_long_descriptive_filename_for_chip_wrapping_2026.txt';
  fs.writeFileSync(uploadFile, 'Zivo responsive upload test.\nThe orbital access code is RESPONSIVE-42.\n' + 'Long sentence for attachment context. '.repeat(8));
  for (const n of ['fold-280x653','phone-320x480','land-568x320','phone-390x844','desktop-1440x900']) {
    const d = DEVICES.find(x => x.n === n); await setVp(d.w, d.h, d.dpr, d.m); await load();
    const obj = await send('Runtime.evaluate', { expression: "document.querySelector('.composer input[type=file]')" });
    if (!obj.result || !obj.result.objectId) throw new Error('file input missing');
    await send('DOM.setFileInputFiles', { files: [uploadFile], objectId: obj.result.objectId });
    let seen = false; const t0 = Date.now(); while (Date.now() - t0 < 4000) { seen = await ev("!!(document.querySelector('.zivo-upload-chip') && document.querySelector('.zivo-upload-tray'))"); if (seen) break; await sleep(120); }
    await sleep(300);
    const r = await ev("(() => { const tray=document.querySelector('.zivo-upload-tray'), chip=document.querySelector('.zivo-upload-chip'), wrap=document.querySelector('.composer-wrap').getBoundingClientRect(), comp=document.querySelector('.composer').getBoundingClientRect(), h1=document.querySelector('#welcome h1'), hd=h1?h1.getBoundingClientRect():null, tr=tray?tray.getBoundingClientRect():null, ch=chip?chip.getBoundingClientRect():null; const z=window.ZivoUpload; let st=null; try{st=z&&z.getState?z.getState():null;}catch(e){} return {vw:innerWidth,vh:innerHeight,sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,trayT:tr?Math.round(tr.top):null,trayB:tr?Math.round(tr.bottom):null,wrapT:Math.round(wrap.top),compB:Math.round(comp.bottom),h1B:hd&&hd.width>1?Math.round(hd.bottom):0,chipL:ch?Math.round(ch.left):null,chipR:ch?Math.round(ch.right):null,chipW:ch?Math.round(ch.width):null,trayR:tr?Math.round(tr.right):null,trayL:tr?Math.round(tr.left):null,status: st && st.items && st.items[0] ? st.items[0].status : null}; })()");
    const f = []; if (!seen) f.push('chipMissing'); if (r.sw > r.vw + 1) f.push('scrollX'); if (r.sh > r.vh + 1) f.push('scrollY'); if (r.chipL === null) f.push('noChip'); if (r.trayL !== null && (r.trayL < -1 || r.trayR > r.vw + 1)) f.push('trayOut'); if (r.chipL !== null && (r.chipL < -1 || r.chipR > r.vw + 1)) f.push('chipOut'); if (r.trayT !== null && r.trayT < 0) f.push('trayTop'); if (r.h1B > r.wrapT + 1 && r.h1B > (r.trayT === null ? r.wrapT : r.trayT) + 1) f.push('h1BehindTray');
    check('long-filename upload chip ' + n, f.length === 0, f.join(', ') + ' ' + JSON.stringify(r));
    if (n === 'fold-280x653' || n === 'phone-320x480' || n === 'land-568x320') await shot('upload-' + n + '.png');
  }
  try { fs.unlinkSync(uploadFile); } catch (e) {}
  // Plumbing presence
  const plumb = await ev("(() => { const meta=document.querySelector('meta[name=viewport]').content; const st=[...document.querySelectorAll('style')].map(s=>s.textContent).join('\\n'); const root=getComputedStyle(document.documentElement); return {meta, safeL:st.includes('env(safe-area-inset-left)'), safeT:st.includes('env(safe-area-inset-top)'), dvh:st.includes('100dvh'), kb:st.includes('--kb-offset'), kvar:root.getPropertyValue('--kb-offset').trim(), topbarVar:root.getPropertyValue('--topbar-h').trim()}; })()");
  check('safe-area, dynamic viewport, topbar var and keyboard plumbing present', plumb.meta.includes('viewport-fit=cover') && plumb.meta.includes('interactive-widget=resizes-content') && plumb.safeL && plumb.safeT && plumb.dvh && plumb.kb && parseFloat(plumb.topbarVar) >= 44, JSON.stringify(plumb));
  check('no uncaught page exceptions', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nRESPONSIVE SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; devices=' + DEVICES.length + ' (home/drawer/plus/review/settings/tools/dark), transcript sizes=' + CONTENT_DEVICES.length + ' (light+dark); screenshots=' + SHOTS);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('RESPONSIVE QA FATAL', e); process.exit(2); });
