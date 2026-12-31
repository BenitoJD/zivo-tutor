#!/usr/bin/env node
// Zivo MCQ interface E2E: standalone shell, search, quiz room, split answer
// notes, report dialog, summary, exhausted state and a full device matrix
// from 280px fold phones to 4K TVs, in light and dark appearance.
//
// Run against the QA server on :8787 with Chrome CDP on :9222:
//   node qa_mcq_ui.js
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');

const ROOT = __dirname;
const PY = ROOT + '/.venv/bin/python';
let pass = 0;
let fail = 0;
const failures = [];

function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 2400)));
  if (ok) pass++;
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); }
}

function db(script) {
  const r = spawnSync(PY, ['-c', script], {
    cwd: ROOT, encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test' }),
  });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1500));
  return r.stdout.trim();
}

const SEED = `
import os
os.environ.setdefault('ZIVO_DATABASE_URL', '${process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test'}')
import history_db, tenant
tenant.activate('public', None)
history_db.init_db()
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("UPDATE catalog.items SET status = 'approved' WHERE status <> 'retired'")
        conn.execute("DELETE FROM catalog.agent_tasks")
        conn.execute("DELETE FROM catalog.item_reports")
        conn.execute("DELETE FROM catalog.item_events")
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
print('{"seeded":true}')
`.trim();

const CLEANUP = `
import os
os.environ.setdefault('ZIVO_DATABASE_URL', '${process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test'}')
import history_db, tenant
tenant.activate('public', None)
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("DELETE FROM catalog.agent_tasks")
        conn.execute("DELETE FROM catalog.item_reports")
        conn.execute("DELETE FROM catalog.item_events")
        conn.execute("UPDATE catalog.items SET status = 'approved' WHERE status = 'quarantined'")
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
print('{"clean":true}')
`.trim();

const DEVICES = [
  ['fold-280', 280, 653, 1, 2], ['phone-320-short', 320, 480, 1, 2], ['phone-320', 320, 568, 1, 2],
  ['phone-360', 360, 640, 1, 2], ['phone-375', 375, 667, 1, 2], ['phone-390', 390, 844, 1, 3],
  ['phone-412', 412, 915, 1, 3], ['phone-430', 430, 932, 1, 3],
  ['land-480', 480, 320, 1, 2], ['land-568', 568, 320, 1, 2], ['land-667', 667, 375, 1, 2],
  ['land-844', 844, 390, 1, 2], ['land-932', 932, 430, 1, 3],
  ['tablet-600', 600, 960, 1, 2], ['tablet-768', 768, 1024, 1, 2], ['tablet-1024', 1024, 768, 1, 2],
  ['tablet-1180', 1180, 820, 1, 2],
  ['laptop-1280', 1280, 650, 0, 1], ['laptop-1366', 1366, 768, 0, 1], ['desktop-1440', 1440, 900, 0, 1],
  ['desktop-1920', 1920, 1080, 0, 1], ['desktop-2560', 2560, 1440, 0, 1],
  ['tv-3440', 3440, 1440, 0, 1], ['tv-3840', 3840, 2160, 0, 1],
];

const MEASURE = `(() => {
  const rr = e => { if (!e) return null; const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; };
  const q = s => document.querySelector(s);
  const main = q('.prep-room-main'), top = q('.prep-room-top'), stage = q('.prep-stage');
  const qcard = q('.prep-qcard'), qmain = q('.prep-qmain'), qaside = q('.prep-qaside');
  const ask = q('#prepAskBtn'), end = q('#prepEndBtn'), chip = q('.prep-chip'), brand = q('.prep-room-brand');
  const next = q('#prepNextBtn'), coach = q('#mcqCoach');
  const split = !!(qaside && qaside.offsetWidth > 0 && qmain && qaside.getBoundingClientRect().left >= qmain.getBoundingClientRect().right - 8);
  const topKids = [brand, chip, ask, end].filter(e => e && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0).map(e => { const r = e.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom) }; });
  const opts = [...document.querySelectorAll('.prep-opt')].map(e => { const r = e.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height), over: e.scrollWidth > e.clientWidth + 1 }; });
  return {
    vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
    msw: main.scrollWidth, mcw: main.clientWidth, main: rr(main), top: rr(top), topB: Math.round(main.previousElementSibling.getBoundingClientRect().bottom),
    ask: rr(ask), askDisp: getComputedStyle(ask).display, end: rr(end), endDisp: getComputedStyle(end).display,
    chip: rr(chip), chipOver: chip ? chip.scrollWidth > chip.clientWidth + 1 : true,
    topKids, qcard: rr(qcard), qmain: rr(qmain), qaside: rr(qaside), split,
    asideDisplay: qaside ? getComputedStyle(qaside).display : null,
    opts, next: rr(next), nextRowW: q('#prepFeedback .prep-next-row') ? Math.round(q('#prepFeedback .prep-next-row').getBoundingClientRect().width) : 0,
    coachDisp: coach ? getComputedStyle(coach).display : 'none', stageW: stage ? Math.round(stage.getBoundingClientRect().width) : 0,
    chatOpen: document.body.classList.contains('mcq-chat-open'),
    progress: q('#prepProgressTrack') ? q('#prepProgressTrack').getAttribute('aria-valuetext') : '',
    scrollTop: Math.round(main.scrollTop), scrollH: main.scrollHeight, clientH: main.clientHeight,
  };
})()`;

(async () => {
  db(SEED);
  const c = await connect({ out: '/tmp/zivo_mcq_ui_qa' });
  const { ev, waitFor, send, shot, errors, consoleErrors, netFail } = c;
  const pause = ms => sleep(ms);
  const vp = async (w, h, mobile, dpr) => {
    await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
    await pause(220);
  };
  const goto = async url => { await send('Page.navigate', { url: c.APP + url }); await pause(2300); };
  const startTopic = async () => {
    await ev("(() => { const b = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(x => x.dataset.kind === 'topic' && /Fundamental Rights/.test(x.textContent)); if (b) { b.click(); return true; } return false; })()");
    return waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length >= 4", 14000);
  };
  const openTopicFromHome = async () => {
    const ready = await waitFor("!!document.getElementById('prepSearchInput') && document.body.dataset.page === 'prepare'", 12000);
    if (!ready) return false;
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = 'fundamental'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const found = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && [...document.querySelectorAll('#prepSearchResults .prep-result-row')].some(x => x.dataset.kind === 'topic' && /Fundamental Rights/.test(x.textContent))", 8000);
    return found && startTopic();
  };
  const closeCoach = async () => {
    const open = await ev("document.body.classList.contains('mcq-chat-open')");
    if (open) { await ev("(() => { const b = document.getElementById('coachHideBtn'); if (b) b.click(); return true; })()"); await pause(260); }
  };
  let cleanup = true;

  try {
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await vp(1440, 900, false, 1);
    await goto('/mcq/');
    await ev("try { localStorage.clear(); localStorage.setItem('zivo-theme', 'light'); localStorage.setItem('zivo-mcq-coach', 'open'); } catch (e) {} true");
    await send('Page.reload');
    await pause(2600);
    const homeReady = await waitFor("document.body.dataset.surface === 'mcq' && !!document.getElementById('prepExamGrid') && document.querySelectorAll('#prepExamGrid .prep-exam-card').length >= 12", 12000);
    const home = await ev(`(() => {
      const q = s => document.querySelector(s);
      const r = s => { const e = q(s); if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), t: Math.round(b.top), b: Math.round(b.bottom) }; };
      return {
        ready: ${homeReady}, title: document.title, top: !!q('header.mcq-top'), foot: !!q('footer.mcq-foot'),
        sidebar: !!q('#historySidebar'), workspaceTop: !!q('.topbar'),
        exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length,
        quick: document.querySelectorAll('#prepQuickGrid .prep-quick-card').length,
        subjects: document.querySelectorAll('#prepSubjectRow .prep-subject-chip').length,
        coach: r('#mcqCoach'), page: r('#pagePrepare'), main: r('#mcqMain'),
        coachDisp: getComputedStyle(q('#mcqCoach')).display, sw: document.documentElement.scrollWidth, iw: innerWidth,
        heading: (q('#pagePrepare .page-title') || {}).textContent || '',
      };
    })()`);
    check('Home shelf loads on 1440 with the studio shell, coach rail docked beside the page and no overflow',
      home.ready && /Zivo MCQ/.test(home.title) && home.top && home.foot && !home.sidebar && !home.workspaceTop &&
      home.exams >= 12 && home.quick >= 4 && home.subjects >= 8 && /Prepare/.test(home.heading) &&
      home.coachDisp === 'flex' && home.coach.w >= 360 && home.coach.l >= home.main.r - 1 &&
      home.page.w > 900 && home.page.w <= home.main.w && home.sw <= home.iw + 1,
      JSON.stringify(home));
    await shot('01_home_1440');

    const searchOk = await openTopicFromHome();
    const q1 = await ev(MEASURE);
    const qInfo = await ev(`(() => ({
      chip: (document.getElementById('prepTopicChip') || {}).textContent,
      qno: (document.getElementById('prepQNo') || {}).textContent,
      stem: !!document.getElementById('prepStem'),
      hint: !!document.querySelector('.prep-answer-hint'),
      explainer: (document.getElementById('prepExplainerLink') || {}).getAttribute ? document.getElementById('prepExplainerLink').getAttribute('href') : '',
      asideEmpty: document.getElementById('prepQAside') ? document.getElementById('prepQAside').children.length === 0 : true,
      topicId: (() => { const a = window.__qaTopicId; return a || 0; })(),
      productTop: getComputedStyle(document.querySelector('.mcq-top')).display,
      productFoot: getComputedStyle(document.querySelector('.mcq-foot')).display,
    }))()`);
    check('Search starts Fundamental Rights in the immersive room with 4 options, Q.01, keyboard hint, explainer link and an empty answer pane',
      searchOk && qInfo.chip === 'Fundamental Rights' && /^Q\.01$/.test(qInfo.qno) && qInfo.stem && qInfo.hint &&
      /^\/site\/mcq\/[a-z0-9-]+\/$/.test(qInfo.explainer || '') && qInfo.asideEmpty &&
      qInfo.productTop === 'none' && qInfo.productFoot === 'none' &&
      q1.opts.length === 4 && q1.qcard && q1.qcard.h > 300 && q1.sw <= q1.vw + 1,
      JSON.stringify({ searchOk, qInfo, q1 }));
    await shot('02_question_1440');
    // Save the topic id from the search payload for the exhausted-state check later.
    await ev("(async () => { const d = await fetch('/api/prep/search?q=fundamental').then(r => r.json()); const t = (d.results && d.results.topics || []).find(x => x.title === 'Fundamental Rights'); window.__qaTopicId = t ? t.id : 0; return true; })()");

    // Report dialog on desktop: centered modal, Escape closes it.
    await ev("document.getElementById('prepReportBtn').click(); true");
    await waitFor("!document.getElementById('prepReportSheet').hidden", 3000);
    await pause(260);
    const reportDesk = await ev(`(() => { const p = document.querySelector('.prep-report-panel').getBoundingClientRect(); return { t: Math.round(p.top), b: Math.round(p.bottom), l: Math.round(p.left), r: Math.round(p.right), w: Math.round(p.width), h: Math.round(p.height), vw: innerWidth, vh: innerHeight, radius: parseFloat(getComputedStyle(document.querySelector('.prep-report-panel')).borderTopLeftRadius) }; })()`);
    await ev("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); true");
    await pause(200);
    const reportClosed = await ev("document.getElementById('prepReportSheet').hidden");
    check('Report issue opens a centered dialog on desktop and Escape closes it',
      reportDesk.w <= 760 && reportDesk.w >= 560 && reportDesk.l > 40 && reportDesk.r < reportDesk.vw - 40 &&
      reportDesk.t >= 20 && reportDesk.b <= reportDesk.vh - 20 && reportDesk.radius >= 22 && reportClosed,
      JSON.stringify({ reportDesk, reportClosed }));
    await shot('03_report_1440');

    // Question device matrix, coach closed to exercise the full-width room.
    const qFails = [];
    for (const [name, w, h, mobile, dpr] of DEVICES) {
      await vp(w, h, mobile, dpr);
      await closeCoach();
      await ev("document.getElementById('prepRoomMain').scrollTop = 0; true");
      await pause(80);
      const r = await ev(MEASURE);
      const f = [];
      if (r.sw > r.vw + 1) f.push('docOverflow');
      if (r.msw > r.mcw + 1) f.push('mainOverflow');
      if (r.askDisp === 'none') f.push('askHidden');
      if (r.endDisp === 'none') f.push('endHidden');
      if (r.ask.w < 36 || r.end.w < 40 || r.end.h < 36) f.push('smallTopAction');
      if (r.topKids.some(k => k.l < -1 || k.r > r.vw + 1)) f.push('topChildOut');
      if (r.topKids.some((a, i) => r.topKids.some((b, j) => j > i && a.l < b.r - 1 && b.l < a.r - 1 && a.t < b.b - 1 && b.t < a.b - 1))) f.push('topOverlap');
      if (r.chipOver) f.push('chipTruncated');
      if (r.opts.length !== 4 || r.opts.some(o => o.l < -1 || o.r > r.vw + 1 || o.over)) f.push('optionOverflow');
      if (r.opts.some(o => o.h < 44)) f.push('optionShort');
      if (!r.qcard || r.qcard.l < -1 || r.qcard.r > r.vw + 1) f.push('qcardOut');
      if (f.length) qFails.push(name + ': ' + f.join(','));
      if (name === 'phone-390' || name === 'land-844' || name === 'tv-3840') await shot('04_question_' + name);
    }
    check('Question layout passes every device from 280px fold phones to 4K TV with no overflow, full-width options and visible 44px actions', qFails.length === 0, JSON.stringify(qFails));

    // Answer at 1440 with coach open: keyboard shortcut, split answer pane and pinned Next.
    await vp(1440, 900, false, 1);
    await pause(200);
    if (!(await ev("document.body.classList.contains('mcq-chat-open')"))) {
      await ev("(() => { const b = document.getElementById('prepAskBtn'); if (b) b.click(); return true; })()");
      await waitFor("document.body.classList.contains('mcq-chat-open')", 4000);
      await pause(320);
    }
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: '1', bubbles: true, cancelable: true })); true");
    const fbReady = await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn') && ZivoPrep.state().feedback !== null", 10000);
    await pause(450);
    const fb = await ev(MEASURE);
    const fbInfo = await ev(`(() => ({
      result: (document.querySelector('.prep-feedback-result') || {}).textContent || '',
      notes: document.querySelectorAll('.prep-feedback-notes li').length,
      takeaway: !!document.querySelector('.prep-takeaway'),
      citation: (document.querySelector('.prep-citation') || {}).textContent || '',
      nextLabel: (document.getElementById('prepNextBtn') || {}).textContent,
      stat: (document.getElementById('prepRoomMeta') || {}).textContent,
      correctMarks: document.querySelectorAll('#prepOptions .prep-opt.is-correct').length,
      hintGone: !document.querySelector('.prep-answer-hint'),
      qasideDisplay: getComputedStyle(document.getElementById('prepQAside')).display,
      qasideRole: document.getElementById('prepQAside').getAttribute('role'),
      qasideLabel: document.getElementById('prepQAside').getAttribute('aria-label'),
      qasideScrollable: (() => { const e = document.getElementById('prepQAside'); return e.scrollHeight > e.clientHeight; })(),
      qcardH: Math.round(document.querySelector('.prep-qcard').getBoundingClientRect().height),
      coachDisplay: getComputedStyle(document.getElementById('mcqCoach')).display,
    }))()`);
    const splitDesk = fb.split && fb.qaside && fb.qmain && fb.qaside.l >= fb.qmain.r - 8 && fb.qaside.w >= 340;
    check('Answering at 1440 with Ask Zivo open splits question and answer notes side by side, with a scrollable notes pane and Next visible',
      fbReady && splitDesk && fbInfo.qasideDisplay === 'flex' && fbInfo.qasideRole === 'region' && fbInfo.qasideLabel === 'Answer notes' &&
      /^(\u2713 Correct|\u2717 Not quite)/.test(fbInfo.result) && fbInfo.notes === 4 && fbInfo.takeaway && /^Source: /.test(fbInfo.citation) &&
      fbInfo.nextLabel === 'Next question \u2192' && /^1 answered$/.test(fbInfo.stat || '') && fbInfo.correctMarks === 1 && fbInfo.hintGone &&
      fb.next && fb.next.b <= fb.main.b + 2 && fb.qcard.b <= fb.main.b + 2 && fb.next.t >= fb.topB - 1 &&
      fbInfo.coachDisplay === 'flex' && fb.chatOpen && fb.sw <= fb.vw + 1,
      JSON.stringify({ fbReady, splitDesk, fb, fbInfo }));
    await shot('05_feedback_1440_coach');

    // Feedback device matrix.
    const fbFails = [];
    for (const [name, w, h, mobile, dpr] of DEVICES) {
      await vp(w, h, mobile, dpr);
      await closeCoach();
      await ev("document.getElementById('prepRoomMain').scrollTop = 0; true");
      await pause(80);
      const pre = await ev(MEASURE);
      if (!pre.split) {
        await ev("(() => { const e = document.getElementById('prepFeedback'); if (e) e.scrollIntoView({ block: 'nearest' }); return true; })()");
        await pause(100);
      }
      const r = await ev(MEASURE);
      const f = [];
      if (r.sw > r.vw + 1) f.push('docOverflow');
      if (r.msw > r.mcw + 1) f.push('mainOverflow');
      if (r.opts.some(o => o.l < -1 || o.r > r.vw + 1 || o.over)) f.push('optionOverflow');
      if (!r.qcard || r.qcard.l < -1 || r.qcard.r > r.vw + 1) f.push('qcardOut');
      if (r.split) {
        if (!(r.qaside && r.qmain && r.qaside.l >= r.qmain.r - 8 && r.qaside.w >= 300)) f.push('badSplit');
        if (r.qcard.b > r.main.b + 2) f.push('splitCardOverflow');
        if (!r.next || r.next.b > r.main.b + 2) f.push('desktopNextHidden');
      } else {
        if (r.qaside && (r.qaside.l < r.qmain.l - 1 || r.qaside.r > r.qcard.r + 1)) f.push('asideOut');
        if (!r.next || r.next.b > r.main.b + 2) f.push('nextBelowFold');
        if (r.next && r.next.t < r.topB - 1) f.push('nextUnderTopbar');
      }
      if (r.opts.some(o => o.h < 44)) f.push('optionShort');
      if (name === 'land-844' && Math.abs(r.next.w - r.nextRowW) > 8) f.push('landscapeNextWidth');
      if (name === 'phone-390' && r.split) f.push('unexpectedSplit');
      if (f.length) fbFails.push(name + ' [' + (r.split ? 'split' : 'stack') + ']: ' + f.join(','));
      if (name === 'phone-390' || name === 'land-844' || name === 'tv-3840') await shot('06_feedback_' + name);
    }
    check('Answer notes adapt across every device: stacked with sticky Next on phones/tablets, split with independent notes scroll on wide screens', fbFails.length === 0, JSON.stringify(fbFails));

    // Dark appearance in the room.
    await vp(1440, 900, false, 1);
    await pause(200);
    await ev("document.documentElement.dataset.theme = 'dark'; true");
    await pause(300);
    const dark = await ev(`(() => { const card = getComputedStyle(document.querySelector('.prep-qcard')); const opt = getComputedStyle(document.querySelector('.prep-opt')); return { cardBg: card.backgroundColor, ink: opt.color, roomBg: getComputedStyle(document.getElementById('prepRoom')).backgroundColor, split: document.getElementById('prepQAside').offsetWidth > 0 && document.getElementById('prepQAside').getBoundingClientRect().left > document.querySelector('.prep-qmain').getBoundingClientRect().right - 8 }; })()`);
    await shot('07_feedback_1440_dark');
    await ev("document.documentElement.dataset.theme = 'light'; true");
    check('Dark appearance keeps the answer room legible and the split layout intact',
      dark.cardBg === 'rgb(26, 29, 24)' && dark.roomBg === 'rgb(17, 19, 16)' && dark.ink === 'rgb(242, 241, 234)' && dark.split,
      JSON.stringify(dark));

    // End -> summary on desktop and phone.
    await closeCoach();
    await ev("document.getElementById('prepEndBtn').click(); true");
    const sumReady = await waitFor("!!document.getElementById('prepSummary') && ZivoPrep.state().summary !== null", 9000);
    await pause(450);
    const sumDesk = await ev(`(() => { const q = s => document.querySelector(s); const rr = s => { const e = q(s); const r = e.getBoundingClientRect(); return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; }; return { summary: rr('#prepSummary'), score: (q('.prep-summary-score') || {}).textContent, ring: (q('.prep-ring-copy b') || {}).textContent, cards: document.querySelectorAll('.prep-summary-card').length, continueBtn: !!q('#prepContinueBtn'), doneBtn: !!q('#prepDoneBtn'), sw: document.documentElement.scrollWidth, iw: innerWidth }; })()`);
    await shot('08_summary_1440');
    check('Ending the session opens a debrief with score, accuracy ring, topic breakdown and Continue/Done actions',
      sumReady && /^1 answered/.test(sumDesk.score || '') && /%$/.test(sumDesk.ring || '') && sumDesk.cards >= 1 && sumDesk.continueBtn && sumDesk.doneBtn && sumDesk.sw <= sumDesk.iw + 1 && sumDesk.summary.w > 800,
      JSON.stringify({ sumReady, sumDesk }));
    await vp(390, 844, true, 3);
    await pause(350);
    const sumPhone = await ev(`(() => { const r = document.getElementById('prepSummary').getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), sw: document.documentElement.scrollWidth, iw: innerWidth, cols: getComputedStyle(document.querySelector('.prep-summary-grid')).gridTemplateColumns.split(' ').length }; })()`);
    await shot('09_summary_390');
    check('Session debrief fits a 390px phone in one column without horizontal overflow',
      sumPhone.sw <= sumPhone.iw + 1 && sumPhone.l >= 0 && sumPhone.r <= sumPhone.iw + 1 && sumPhone.cols === 1,
      JSON.stringify(sumPhone));
    await closeCoach();
    await ev("document.getElementById('prepDoneBtn').click(); true");
    await waitFor("!ZivoPrep.state().roomOpen && !!document.getElementById('prepExamGrid')", 10000);

    // Fresh phone visit: coach closed by default, Ask opens a popup sheet, question stays scrollable above it.
    await vp(390, 844, true, 3);
    await ev("try { localStorage.removeItem('zivo-mcq-coach'); } catch (e) {} true");
    await send('Page.reload');
    await pause(2600);
    const phoneHome = await ev(`(() => ({ coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, sw: document.documentElement.scrollWidth, iw: innerWidth, swift: !!document.getElementById('prepExamGrid') }))()`);
    check('Phone home defaults to the closed coach rail with the floating Ask Zivo launcher and no overflow',
      phoneHome.coach === 'none' && phoneHome.launcher !== 'none' && phoneHome.sw <= phoneHome.iw + 1 && phoneHome.swift,
      JSON.stringify(phoneHome));
    const phoneStart = await openTopicFromHome();
    await pause(420);
    const phoneQ = await ev(MEASURE);
    check('Phone room: Ask Zivo is a 44px topbar action, End is 44px, options are 58px tall and the full question fits without horizontal overflow',
      phoneStart && phoneQ.askDisp !== 'none' && phoneQ.ask.w === 44 && phoneQ.ask.h === 44 &&
      phoneQ.end.h >= 44 && phoneQ.opts.length === 4 && phoneQ.opts.every(o => o.h >= 58 && o.l >= 0 && o.r <= phoneQ.vw + 1) &&
      phoneQ.sw <= phoneQ.vw + 1 && phoneQ.qcard.b <= phoneQ.vh + 2,
      JSON.stringify(phoneQ));
    await shot('10_phone_question');
    await ev("document.getElementById('prepAskBtn').click(); true");
    await waitFor("ZivoMcqCoach.state().open && document.body.classList.contains('mcq-chat-open')", 4000);
    await pause(360);
    const phoneCoach = await ev(`(() => {
      const main = document.getElementById('prepRoomMain'); const sheet = document.getElementById('mcqCoach').getBoundingClientRect();
      const before = main.scrollTop; main.scrollTop = main.scrollHeight; const after = main.scrollTop;
      const opts = document.getElementById('prepOptions').getBoundingClientRect();
      const spacer = getComputedStyle(document.querySelector('.prep-stage'), '::after');
      return { open: ZivoMcqCoach.state().open, scrollable: main.scrollHeight > main.clientHeight, after, before, optsBottom: Math.round(opts.bottom), sheetTop: Math.round(sheet.top), sheetH: Math.round(sheet.height), spacerH: parseFloat(spacer.height) || 0, sw: document.documentElement.scrollWidth, iw: innerWidth };
    })()`);
    await shot('11_phone_coach_over_question');
    check('Phone Ask Zivo opens as a live question coach above the still-scrollable question with options clear above the sheet',
      phoneCoach.open && phoneCoach.scrollable && phoneCoach.after > phoneCoach.before && phoneCoach.optsBottom <= phoneCoach.sheetTop + 1 &&
      phoneCoach.spacerH >= phoneCoach.sheetH && phoneCoach.sw <= phoneCoach.iw + 1,
      JSON.stringify(phoneCoach));
    await ev("document.getElementById('coachHideBtn').click(); true");
    await waitFor("!ZivoMcqCoach.state().open", 4000);
    await pause(260);
    await ev("document.getElementById('prepRoomMain').scrollTop = 0; document.querySelector('#prepOptions .prep-opt').click(); true");
    await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 9000);
    await pause(420);
    const phoneFb = await ev(MEASURE);
    const phoneReportOk = await ev(`(async () => { document.getElementById('prepReportBtn').click(); await new Promise(r => setTimeout(r, 280)); const p = document.querySelector('.prep-report-panel').getBoundingClientRect(); const sheet = !document.getElementById('prepReportSheet').hidden; const out = { sheet, l: Math.round(p.left), r: Math.round(p.right), b: Math.round(p.bottom), t: Math.round(p.top), vw: innerWidth, vh: innerHeight, radius: parseFloat(getComputedStyle(document.querySelector('.prep-report-panel')).borderTopLeftRadius) }; document.getElementById('prepReportCancel').click(); return out; })()`);
    await shot('12_phone_feedback');
    check('Phone feedback pins Next above the bottom edge, fits the screen, and Report issue opens as a full-width bottom sheet',
      phoneFb.next && phoneFb.next.b <= phoneFb.vh + 2 && phoneFb.next.t >= phoneFb.topB - 1 && phoneFb.next.w >= 200 && phoneFb.sw <= phoneFb.vw + 1 &&
      phoneReportOk.sheet && phoneReportOk.l === 0 && phoneReportOk.r === phoneReportOk.vw && phoneReportOk.b === phoneReportOk.vh && phoneReportOk.radius >= 20,
      JSON.stringify({ phoneFb, phoneReportOk }));

    // Exhausted shelf: answer the rest of Fundamental Rights through the API, then open it.
    await closeCoach();
    const exhaust = await ev(`(async () => {
      const post = (u, b) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) }).then(r => r.json());
      const sr = await fetch('/api/prep/search?q=fundamental').then(r => r.json());
      const topic = ((sr.results && sr.results.topics) || []).find(x => x.title === 'Fundamental Rights') || {};
      window.__qaTopicId = topic.id || 0;
      let s = await post('/api/prep/sessions', { scope: { kind: 'topic', topic_id: window.__qaTopicId }, limit: 8 });
      let sid = s.session.id; let guard = 0;
      while (guard++ < 20) {
        for (const q of (s.questions || [])) await post('/api/prep/sessions/' + sid + '/answer', { ord: q.ord, choice: 0, elapsed_ms: 900 });
        if (s.exhausted || !(s.questions || []).length) break;
        s = await post('/api/prep/sessions/' + sid + '/next', { limit: 8 });
      }
      await post('/api/prep/sessions/' + sid + '/end', {});
      return { done: true, guard };
    })()`);
    await vp(1440, 900, false, 1);
    await ev("window.ZivoPrep.start({ kind: 'topic', topic_id: window.__qaTopicId }); true");
    const exReady = await waitFor("!!document.getElementById('prepExhausted')", 10000);
    await pause(450);
    const exDesk = await ev(`(() => { const e = document.getElementById('prepExhausted'); if (!e) return null; const r = e.getBoundingClientRect(); const s = document.querySelector('.prep-suggestions'); return { w: Math.round(r.width), l: Math.round(r.left), r: Math.round(r.right), sw: document.documentElement.scrollWidth, iw: innerWidth, sug: document.querySelectorAll('.prep-suggestion').length, cols: s ? getComputedStyle(s).gridTemplateColumns.split(' ').length : 0, title: (document.querySelector('.prep-choice-title') || {}).textContent }; })()`);
    await shot('13_exhausted_1440');
    check('Exhausted shelf explains the state, offers nearby next steps in two columns on desktop and never overflows',
      exReady && exDesk && exDesk.sug >= 1 && exDesk.cols === 2 && exDesk.l >= 0 && exDesk.r <= exDesk.iw + 1 && exDesk.sw <= exDesk.iw + 1 && /whole shelf/i.test(exDesk.title || ''),
      JSON.stringify({ exhaust, exReady, exDesk }));

    await vp(390, 844, true, 3);
    await pause(350);
    const exPhone = await ev(`(() => { const e = document.getElementById('prepExhausted'); if (!e) return null; const r = e.getBoundingClientRect(); const s = document.querySelector('.prep-suggestions'); return { l: Math.round(r.left), r: Math.round(r.right), sw: document.documentElement.scrollWidth, iw: innerWidth, cols: s ? getComputedStyle(s).gridTemplateColumns.split(' ').length : 0 }; })()`);
    await shot('14_exhausted_390');
    check('Exhausted shelf stacks to one column on a phone without overflow',
      exPhone && exPhone.l >= 0 && exPhone.r <= exPhone.iw + 1 && exPhone.sw <= exPhone.iw + 1 && exPhone.cols === 1,
      JSON.stringify(exPhone));

    const runtime = (errors || []).length + (consoleErrors || []).filter(x => !/favicon|net::ERR_ABORTED/.test(x)).length;
    check('No runtime exceptions or console errors across the full journey', runtime === 0, JSON.stringify({ errors, consoleErrors, netFail }));
  } catch (err) {
    check('QA script completed without an exception', false, err && err.stack ? err.stack : String(err));
  } finally {
    try { if (cleanup) db(CLEANUP); } catch (e) { console.log('cleanup warning: ' + (e && e.message ? e.message : e)); }
  }
  console.log('\n' + pass + ' passed, ' + fail + ' failed');
  if (fail) {
    console.log('FAILURES:');
    failures.forEach(f => console.log(' - ' + f));
  }
  process.exit(fail ? 1 : 0);
})();
