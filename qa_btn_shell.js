#!/usr/bin/env node
// Shell / PWA / responsive button pass: manifest shortcut deep links (?page=), retired offline
// shell assets, and mobile overflow/screens at 390px for Sources, Practice tabs, Progress,
// Settings, Shortcuts, Teach menu, Listen bar and Exam overlay.
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 2600))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); } }
function db(script) {
  const r = spawnSync(PY, ['-c', script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 60000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1200));
  return r.stdout.trim();
}
function httpJson(method, path, body) {
  const args = ['-sS', '-X', method, 'http://127.0.0.1:8791' + path, '-H', 'Content-Type: application/json'];
  if (body !== undefined) args.push('-d', JSON.stringify(body));
  const r = spawnSync('curl', args, { encoding: 'utf8', timeout: 20000 });
  try { return JSON.parse(r.stdout || '{}'); } catch (e) { return { raw: r.stdout }; }
}
const seed = JSON.parse(db("exec(open('qa_seed_buttons.py').read())").split('\n').pop());

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_shell' });
  const { ev, waitFor, send, shot, errors } = c;
  const goto = async (url, waitReady = true) => { await send('Page.navigate', { url: url.indexOf('http') === 0 ? url : c.APP + url }); if (waitReady) { const ok = await c.waitReady(); await sleep(450); return ok; } await sleep(500); return true; };

  // ── 1. Manifest shortcut deep links (?page=) ─────────────────────────
  await c.load('light');
  await sleep(500);
  await goto('/?page=progress&qa=shell1');
  const deepP = await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayCard')", 8000);
  await sleep(250);
  const deepPInfo = await ev("({ page: document.body.dataset.page, kicker: (document.querySelector('#pageProgress .page-kicker')||{}).textContent, today: !!document.getElementById('todayCard'), hash: location.hash })");
  await goto('/?page=library&qa=shell2');
  const deepL = await waitFor("document.body.dataset.page === 'library' && document.getElementById('pageLibrary').children.length > 0", 8000);
  const deepLInfo = await ev("({ page: document.body.dataset.page, kicker: (document.querySelector('#pageLibrary .page-kicker')||{}).textContent, children: document.getElementById('pageLibrary').children.length })");
  await goto('/?page=not-a-page&qa=shell3');
  const deepBad = await waitFor("document.body.dataset.page === 'tutor' && !!document.getElementById('thread')", 6000);
  check('PWA manifest shortcuts land on their pages: ?page=progress opens Progress (Today card), ?page=library opens Study library, unknown ?page falls back to Tutor',
    deepP && deepPInfo.page === 'progress' && /progress/i.test(deepPInfo.kicker || '') && deepPInfo.today && deepL && deepLInfo.page === 'library' && /library/i.test(deepLInfo.kicker || '') && deepLInfo.children > 0 && deepBad, JSON.stringify({ deepP, deepPInfo, deepL, deepLInfo, deepBad }));

  // ── 2. Retired offline shell stays gone ──────────────────────────────
  await sleep(300);
  const offlineGone = await ev(`(async () => {
    const sw = await fetch('/sw.js', { cache: 'no-store' });
    const off = await fetch('/offline.html', { cache: 'no-store' });
    let reg = null;
    try { reg = navigator.serviceWorker ? await navigator.serviceWorker.getRegistration() : null; } catch (e) {}
    return { swStatus: sw.status, offStatus: off.status, reg: !!reg, offlineBanner: !!document.getElementById('offlineBanner'), offlineShell: !!document.querySelector('.sys-banner.is-offline') };
  })()`);
  check('Offline shell is retired: /sw.js and /offline.html return 404, no service worker is registered and no offline banner is rendered',
    offlineGone.swStatus === 404 && offlineGone.offStatus === 404 && !offlineGone.reg && !offlineGone.offlineBanner && !offlineGone.offlineShell, JSON.stringify(offlineGone));

  // ── 3. Mobile layout audit at 390px and 320px ────────────────────────
  await c.viewport(390, 844, true, 2);
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length >= 4", 8000); await sleep(500);
  const audit = async (name) => ev("(() => { const vw = window.innerWidth; const bad = [...document.querySelectorAll('body *')].filter(e => { if (e.closest('[hidden]')) return false; const cs = getComputedStyle(e); if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') return false; const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false; if (r.right <= vw + 2) return false; let p = e.parentElement; while (p) { const pcs = getComputedStyle(p); if (/(auto|scroll|hidden)/.test(pcs.overflowX) && p.getBoundingClientRect().right <= vw + 2) return false; p = p.parentElement; } return true; }).slice(0, 6).map(e => (e.id ? '#' + e.id : e.tagName + '.' + String(e.className || '').split(' ')[0]) + '@' + Math.round(e.getBoundingClientRect().right)); return { name: " + JSON.stringify(name) + ", vw, sw: document.documentElement.scrollWidth, bw: document.body.scrollWidth, bad }; })()");
  const mob = {};
  await ev("navigatePage('sources')"); await waitFor("document.body.dataset.page === 'sources' && document.querySelectorAll('#pageSources .src-card').length === 4", 7000); await sleep(350);
  mob.sources = await audit('sources'); await shot('m-sources');
  await ev("navigatePage('practice')"); await waitFor("document.body.dataset.page === 'practice' && document.querySelectorAll('#prBody .pr-row[data-bank-id]').length >= 4", 8000); await sleep(350);
  mob.bank = await audit('practice-bank'); await shot('m-practice-bank');
  for (const t of ['packs', 'plan', 'exams', 'export']) {
    await ev("document.getElementById('prTab-" + t + "').click()");
    await sleep(t === 'export' ? 450 : 900);
    mob[t] = await audit('practice-' + t);
    if (t === 'plan' || t === 'exams') await shot('m-practice-' + t);
  }
  await ev("navigatePage('progress')"); await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('reportCard') && document.querySelectorAll('#reportCard .rpt-cell').length === 6", 9000); await sleep(350);
  mob.progress = await audit('progress'); await shot('m-progress');
  await ev("navigatePage('settings')"); await waitFor("document.body.dataset.page === 'settings' && !!document.getElementById('dataSummaryLine') && document.querySelectorAll('#pageSettings .pg-card').length === 11", 9000); await sleep(450);
  mob.settings = await audit('settings'); await shot('m-settings');
  await ev("navigatePage('shortcuts')"); await waitFor("document.body.dataset.page === 'shortcuts' && document.querySelectorAll('#pageShortcuts .sc-row').length === 27", 6000); await sleep(300);
  mob.shortcuts = await audit('shortcuts');
  const mobAll = Object.values(mob);
  check('Every new page fits a 390px phone viewport without horizontal overflow (Sources, Practice bank/packs/plan/exams/export, Progress, Settings, Shortcuts)',
    mobAll.every(m => m.sw <= m.vw + 2 && m.bad.length === 0), JSON.stringify(mobAll.filter(m => m.sw > m.vw + 2 || m.bad.length)));

  // 320px narrow: sources + settings + progress
  await c.viewport(320, 720, true, 2); await sleep(350);
  const narrow = {};
  for (const pg of ['settings', 'progress', 'sources']) {
    await ev("navigatePage('" + pg + "')");
    await sleep(1000);
    narrow[pg] = await audit(pg + '-320'); await shot('m320-' + pg);
  }
  check('Sources, Progress and Settings also fit a 320px narrow phone viewport with all controls reachable',
    Object.values(narrow).every(m => m.sw <= m.vw + 2 && m.bad.length === 0), JSON.stringify(narrow));

  // Mobile overlays: Style menu + Listen bar + Exam overlay
  await c.viewport(390, 844, true, 2);
  await ev("navigatePage('tutor')"); await sleep(500);
  await ev("openHistorySession('btn-1')");
  await waitFor("activeHistoryId === 'btn-1' && document.querySelectorAll('#thread .lb-practice').length === 3", 8000); await sleep(400);
  await ev("document.getElementById('teachBtn').click()"); await sleep(450);
  const teachMob = await ev("(() => { const m = document.getElementById('teachMenu'); const r = m.getBoundingClientRect(); return { hidden: m.hidden, left: Math.round(r.left), right: Math.round(r.right), vw: window.innerWidth, sw: document.documentElement.scrollWidth, opts: document.querySelectorAll('#teachMenu .teach-opt').length, closeVisible: (() => { const x = document.getElementById('teachClose').getBoundingClientRect(); return x.width > 0 && x.right <= window.innerWidth; })() }; })()");
  await shot('m-teach-menu');
  await ev("document.getElementById('teachClose').click()"); await sleep(200);
  // Mock TTS for Listen bar on mobile
  await ev("(() => { window.__ZIVO_DISABLE_CLIENT_TTS__ = true; window.__origShellF = window.fetch; const n = 8000; const buf = new ArrayBuffer(44 + n); const dv = new DataView(buf); const w = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); }; w(0,'RIFF'); dv.setUint32(4,36+n,true); w(8,'WAVE'); w(12,'fmt '); dv.setUint32(16,16,true); dv.setUint16(20,1,true); dv.setUint16(22,1,true); dv.setUint32(24,8000,true); dv.setUint32(28,8000,true); dv.setUint16(32,1,true); dv.setUint16(34,8,true); w(36,'data'); dv.setUint32(40,n,true); const u8 = new Uint8Array(buf); for (let i=44;i<u8.length;i++) u8[i]=128; let bin=''; for (let i=0;i<u8.length;i++) bin += String.fromCharCode(u8[i]); const wav = btoa(bin); window.fetch = function (u, o) { if (String(u).indexOf('/api/tts') === 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, audio_b64: wav, audio_sec: 0.25, text: 'Read aloud.', segments: [{ i: 0, text: 'Mobile read-along caption sentence.', start: 0, end: 0.12 }, { i: 1, text: 'Second mobile caption.', start: 0.12, end: 0.25 }] }), { status: 200, headers: { 'Content-Type': 'application/json' } })); return window.__origShellF.apply(this, arguments); }; return true; })()");
  await ev("document.querySelector('#thread .msg.ai .reply-listen').click()");
  const lMobOk = await waitFor("ZivoListen.state().playing === true && ZivoListen.state().visible", 6000); await sleep(250);
  const listenMob = await ev("(() => { const b = document.getElementById('listenBar'); const r = b.getBoundingClientRect(); const ids = ['listenPlay','listenPrev','listenNext','listenClose','listenCaption','listenTitle']; const rs = ids.map(id => { const x = document.getElementById(id).getBoundingClientRect(); return { id, l: Math.round(x.left), r: Math.round(x.right), t: Math.round(x.top), w: Math.round(x.width), h: Math.round(x.height) }; }); return { hidden: b.hidden, left: Math.round(r.left), right: Math.round(r.right), vw: window.innerWidth, sw: document.documentElement.scrollWidth, caption: document.getElementById('listenCaption').textContent, rects: rs }; })()");
  await shot('m-listen-bar');
  await ev("document.getElementById('listenClose').click(); window.fetch = window.__origShellF; window.__ZIVO_DISABLE_CLIENT_TTS__ = false;"); await sleep(220);
  await c.viewport(1440, 900); await send('Emulation.clearDeviceMetricsOverride', {}).catch(() => {});
  // Reload desktop-size page before creating exam (avoid stale viewport override)
  await c.load('light'); await waitFor("document.querySelectorAll('.history-item').length >= 4", 8000); await sleep(350);
  const ex = httpJson('POST', '/api/exams', { title: 'Mobile overlay exam', count: 5, time_limit_sec: 300, source: 'bank' });
  await c.viewport(390, 844, true, 2); await sleep(200);
  await ev("openExam(" + ex.exam.id + ")");
  const exMobOk = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && !ZivoExam.state().loading && document.querySelectorAll('#examBody .exam-opt').length === 4", 8000); await sleep(350);
  const examMob = await ev("(() => { const p = document.getElementById('examPanel').getBoundingClientRect(); const opts = [...document.querySelectorAll('#examBody .exam-opt')].map(b => { const r = b.getBoundingClientRect(); const t = b.querySelector('span:last-child').getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right), textFits: t.right <= r.right + 1 }; }); const timer = document.getElementById('examTimer').getBoundingClientRect(); return { open: ZivoExam.state().open, panelLeft: Math.round(p.left), panelRight: Math.round(p.right), vw: window.innerWidth, sw: document.documentElement.scrollWidth, timerVisible: timer.width > 0 && timer.height > 0 && !document.getElementById('examTimer').hidden, opts, dots: document.querySelectorAll('#examBody .exam-dot').length, submit: !!document.getElementById('examSubmitBtn') }; })()");
  await shot('m-exam-overlay');
  await ev("document.getElementById('examClose').click()"); await sleep(250);
  check('Phone overlays fit 390px: Style menu stays inside the viewport with a visible close button, the Listen bar shows caption/controls within the width, and the exam overlay keeps options, timer and submit usable without horizontal scroll',
    !teachMob.hidden && teachMob.left >= -1 && teachMob.right <= teachMob.vw + 1 && teachMob.opts === 5 && teachMob.closeVisible && teachMob.sw <= teachMob.vw + 2 &&
    lMobOk && !listenMob.hidden && listenMob.left >= -1 && listenMob.right <= listenMob.vw + 1 && /mobile/i.test(listenMob.caption || '') && listenMob.rects.every(r => r.l >= listenMob.left - 1 && r.r <= listenMob.right + 1) && listenMob.rects.every(r => r.w >= 16 && r.h >= 16) && listenMob.sw <= listenMob.vw + 2 &&
    exMobOk && examMob.open && examMob.panelLeft >= -1 && examMob.panelRight <= examMob.vw + 1 && examMob.sw <= examMob.vw + 2 && examMob.timerVisible && examMob.opts.length === 4 && examMob.opts.every(o => o.w > 100 && o.h >= 30 && o.textFits && o.right <= examMob.vw) && examMob.dots >= 1 && examMob.submit,
    JSON.stringify({ teachMob, lMobOk, listenMob, exMobOk, examMob }));

  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|ERR_CONNECTION|offline/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|net::ERR|offline/i.test(e));
  check('No uncaught exceptions or console errors across the shell / PWA / mobile pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nSHELL BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('SHELL QA FATAL', e && e.stack || e); process.exit(2); });
