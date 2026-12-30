#!/usr/bin/env node
// Zivo MCQ standalone product browser E2E:
// /mcq/ landing, live sample question, standalone app shell, Today handoff,
// chooser, search, immersive room, instant feedback, report sheet, resume,
// summary/end, exhaustion, mobile fit, flat UI and zero errors.
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 3000)));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); }
}
function db(script) {
  const r = spawnSync(PY, ['-c', script], {
    cwd: ROOT, encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test' })
  });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1500));
  return r.stdout.trim();
}
const seed = JSON.parse(db(`
import json, os
os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db, tenant, catalog_seed
tenant.activate('public', None)
history_db.init_db()
catalog_seed.ensure_catalog(force=True)
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("UPDATE catalog.items SET status = 'approved' WHERE status <> 'retired'")
        conn.execute("DELETE FROM catalog.agent_tasks")
        conn.execute("DELETE FROM catalog.item_reports")
        conn.execute("DELETE FROM catalog.item_events")
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
        row = conn.execute("INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                           "VALUES ('qa-ui-empty-topic', 'QA Empty Topic', (SELECT id FROM catalog.subjects WHERE slug = 'polity' LIMIT 1), "
                           "'A topic waiting for generated questions.', 'active', 999) "
                           "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title RETURNING id").fetchone()
print(json.dumps({'empty_topic_id': int(row['id'])}))
`.trim()));

const CLEANUP = `
import os
os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db, tenant
tenant.activate('public', None)
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("DELETE FROM catalog.agent_tasks")
        conn.execute("DELETE FROM catalog.item_reports")
        conn.execute("DELETE FROM catalog.item_events")
        conn.execute("DELETE FROM catalog.item_stats")
        conn.execute("DELETE FROM catalog.topics WHERE slug = 'qa-ui-empty-topic'")
        conn.execute("UPDATE catalog.items SET status = 'approved' WHERE status = 'quarantined'")
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
print('{"clean":true}')
`.trim();

(async () => {
  const c = await connect({ out: '/tmp/zivo_prep_qa' });
  const { ev, waitFor, send, shot, errors, consoleErrors, netFail } = c;
  const pause = ms => sleep(ms);
  const goto = async (url) => { await send('Page.navigate', { url: c.APP + url }); await pause(650); };
  const appReady = () => waitFor("document.readyState === 'complete' && typeof ZivoPrep === 'object' && document.body && document.body.dataset.page === 'prepare' && !!document.getElementById('prepHome')", 12000);
  let ok = true;
  try {
    // ── 0. Today CTA: the workspace no longer embeds the practice tool ────
    await goto('/?page=today&qa=prep0');
    ok = await waitFor("document.body.dataset.page === 'today' && !!document.getElementById('todayStartSessionBtn')", 9000) && ok;
    await pause(900);
    await ev("localStorage.setItem('zivo-theme', 'light')");
    const todayInfo = await ev("({ label: (document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent, page: document.body.dataset.page, prep: typeof window.ZivoPrep, hasPreparePage: !!document.getElementById('pagePrepare'), navPrepare: !!document.querySelector('[data-page-link=\"prepare\"]'), pages: (window.ZivoPages && ZivoPages.pages) || [] })");
    check('Today keeps the MCQ CTA while the workspace no longer embeds or loads MCQ prep as a tool (no ZivoPrep, no page, no nav entry, no prep code)',
      ok && todayInfo.page === 'today' && todayInfo.prep === 'undefined' && /Start MCQs/.test(todayInfo.label) &&
      !todayInfo.hasPreparePage && !todayInfo.navPrepare && todayInfo.pages.indexOf('prepare') < 0,
      JSON.stringify(todayInfo));
    await ev("document.getElementById('todayStartSessionBtn').click()");
    const entered = await waitFor("location.pathname === '/mcq/' && location.search === '' && document.body.dataset.surface === 'mcq' && document.body.dataset.page === 'prepare' && !!document.getElementById('prepHome') && document.querySelectorAll('#prepExamGrid .prep-exam-card').length >= 12", 14000);
    await ev("localStorage.setItem('zivo-theme', 'light')");
    await pause(400);
    const shellInfo = await ev(`({
      path: location.pathname, search: location.search, title: document.title,
      surface: document.body.dataset.surface, page: document.body.dataset.page,
      top: !!document.querySelector('header.mcq-top'), foot: !!document.querySelector('footer.mcq-foot'),
      sidebar: !!document.getElementById('historySidebar'), workspaceTop: !!document.querySelector('.topbar'),
      mastTop: !!document.querySelector('.prep-mast-top'),
      refresh: !!document.getElementById('mcqRefreshBtn'), themeToggle: !!document.querySelector('[data-mcq-theme-toggle]'),
      exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length,
      quick: document.querySelectorAll('#prepQuickGrid .prep-quick-card').length,
      subjects: document.querySelectorAll('#prepSubjectRow .prep-subject-chip').length,
      activeCards: document.querySelectorAll('#prepResumeList .prep-session-card').length,
      hasSearch: !!document.getElementById('prepSearchInput'),
      heading: (document.querySelector('#pagePrepare .page-title') || {}).textContent,
      firstExam: (document.querySelector('#prepExamGrid .prep-exam-card .prep-title') || {}).textContent,
      sw: document.documentElement.scrollWidth, iw: window.innerWidth
    })`);
    check('Today sends the learner to the standalone /mcq/ product shell (own header and footer, no workspace sidebar/topbar, 12 exams, 4 quick starts, subject shelf and search)',
      entered && shellInfo.path === '/mcq/' && shellInfo.search === '' && /Zivo MCQ/.test(shellInfo.title || '') &&
      shellInfo.surface === 'mcq' && shellInfo.page === 'prepare' && shellInfo.top && shellInfo.foot &&
      !shellInfo.sidebar && !shellInfo.workspaceTop && !shellInfo.mastTop && shellInfo.refresh && shellInfo.themeToggle &&
      /Prepare/.test(shellInfo.heading || '') && /UPSC/.test(shellInfo.firstExam || '') &&
      shellInfo.exams >= 12 && shellInfo.quick === 4 && shellInfo.subjects >= 8 && shellInfo.hasSearch && shellInfo.activeCards === 0 &&
      shellInfo.sw <= shellInfo.iw + 1,
      JSON.stringify(shellInfo));
    await shot('01_mcq_home');

    // ── 1. Public landing at the same URL for signed-out visitors ─────────
    await goto('/mcq/?preview=landing&qa=prep_landing');
    const landReady = await waitFor("document.body.classList.contains('m-land') && typeof ZivoMcqDemo === 'object' && !!document.querySelector('[data-mcq-demo]')", 9000);
    await pause(550);
    const landInfo = await ev(`({
      title: document.title, path: location.pathname,
      canonical: (document.querySelector('link[rel=canonical]') || {}).href,
      h1: (document.querySelector('.m-hero h1') || {}).textContent,
      demo: !!document.querySelector('[data-mcq-demo]'),
      demoOpts: document.querySelectorAll('.m-demo-opt').length,
      examRows: document.querySelectorAll('.m-exam-row').length,
      howSteps: document.querySelectorAll('.m-how-step').length,
      faqs: document.querySelectorAll('.m-faq-list details').length,
      starts: [...document.querySelectorAll('[data-mcq-start]')].map(a => a.getAttribute('href')),
      signIn: (document.querySelector('.m-signin') || {}).getAttribute('href'),
      unresolved: document.body.innerHTML.indexOf('{{'),
      sidebar: !!document.getElementById('historySidebar'),
      sw: document.documentElement.scrollWidth, iw: window.innerWidth
    })`);
    const startsValid = landInfo.starts.length >= 4 && landInfo.starts.every(h => /^\/(?:auth\/guest|login)\?next=%2Fmcq%2F$/.test(h || ''));
    check('The public /mcq/ landing has the live sample question, real exam shelf, how-it-works loop, FAQ, answer-library tie-in and account-aware start links',
      landReady && landInfo.path === '/mcq/' && /Zivo MCQ/.test(landInfo.title || '') &&
      /\/mcq\/$/.test(landInfo.canonical || '') && /Prepare for/.test(landInfo.h1 || '') &&
      landInfo.demo && landInfo.demoOpts === 4 && landInfo.examRows >= 12 && landInfo.howSteps === 4 && landInfo.faqs >= 5 &&
      startsValid && /^\/login\?next=%2Fmcq%2F$/.test(landInfo.signIn || '') && landInfo.unresolved < 0 &&
      !landInfo.sidebar && landInfo.sw <= landInfo.iw + 1,
      JSON.stringify({ landReady, landInfo, startsValid }));
    await shot('02_mcq_landing');

    // Sample question: try a wrong option, read notes, reset, answer correctly.
    await ev("document.querySelectorAll('.m-demo-opt')[1].click()");
    const demoWrong = await waitFor("ZivoMcqDemo.state() && ZivoMcqDemo.state().answered && ZivoMcqDemo.state().feedbackVisible", 3000);
    await pause(250);
    const wrongInfo = await ev("(() => { const s = ZivoMcqDemo.state(); const fb = document.querySelector('.m-demo-fb'); const link = document.querySelector('[data-fb-explainer]'); return { s, cls: fb.className, core: (document.querySelector('[data-fb-core]') || {}).textContent, note: (document.querySelector('[data-fb-note]') || {}).textContent, take: (document.querySelector('[data-fb-takeaway]') || {}).textContent, cite: (document.querySelector('[data-fb-citation]') || {}).textContent, href: link && link.getAttribute('href') }; })()");
    check('The landing sample question grades a wrong option instantly and opens real answer notes with a full-explainer link',
      demoWrong && wrongInfo.s.verdict.indexOf('✗ Not quite. The correct answer is A.') === 0 &&
      wrongInfo.cls.indexOf('is-wrong') >= 0 &&
      wrongInfo.s.options.every(o => o.disabled) &&
      wrongInfo.s.options[0].cls.indexOf('is-correct') >= 0 && /Correct/.test(wrongInfo.s.options[0].mark || '') &&
      wrongInfo.s.options[1].cls.indexOf('is-wrong') >= 0 && /Your answer/.test(wrongInfo.s.options[1].mark || '') &&
      /Article 14/.test(wrongInfo.core || '') && /Incorrect/.test(wrongInfo.note || '') &&
      /equality/.test(wrongInfo.take || '') && !!wrongInfo.cite && /^\/site\/mcq\/[a-z0-9-]+\/$/.test(wrongInfo.href || ''),
      JSON.stringify(wrongInfo));
    await shot('03_mcq_landing_demo');
    await ev("document.querySelector('[data-demo-reset]').click()");
    const resetOk = await waitFor("ZivoMcqDemo.state() && !ZivoMcqDemo.state().answered && ZivoMcqDemo.state().options.every(o => !o.disabled)", 2500);
    await ev("document.querySelectorAll('.m-demo-opt')[0].click()");
    await pause(250);
    const rightInfo = await ev("ZivoMcqDemo.state()");
    check('The sample question resets and grades the correct option positively',
      resetOk && rightInfo.answered && rightInfo.feedbackVisible && rightInfo.correct && rightInfo.verdict.indexOf('✓ Correct') === 0,
      JSON.stringify({ resetOk, rightInfo }));
    // Appearance toggle cycles Light -> Dark -> Auto and persists to localStorage.
    const themeBefore = await ev("({ t: document.documentElement.dataset.theme, p: document.documentElement.dataset.themePref })");
    await ev("document.querySelector('[data-mcq-theme-toggle]').click()");
    await pause(150);
    const themeAfter = await ev("({ t: document.documentElement.dataset.theme, p: document.documentElement.dataset.themePref, stored: localStorage.getItem('zivo-theme') })");
    check('The landing appearance control switches the product between Light, Dark and Auto and persists the choice',
      themeBefore.p === 'light' && themeBefore.t === 'light' && themeAfter.p === 'dark' && themeAfter.t === 'dark' && themeAfter.stored === 'dark',
      JSON.stringify({ themeBefore, themeAfter }));
    await ev("localStorage.setItem('zivo-theme', 'light')");
    // Mobile landing fit.
    await c.viewport(390, 844, true, 2);
    await send('Page.reload'); await pause(950);
    await waitFor("document.body.classList.contains('m-land') && typeof ZivoMcqDemo === 'object'", 8000);
    const mobileLand = await ev("({ sw: document.documentElement.scrollWidth, iw: window.innerWidth, h1: document.querySelector('.m-hero h1').getBoundingClientRect().width, demo: document.querySelector('[data-mcq-demo]').getBoundingClientRect().width })");
    check('The public landing fits a 390px phone with no horizontal overflow',
      mobileLand.sw <= mobileLand.iw + 1 && mobileLand.h1 > 200 && mobileLand.demo > 250 && mobileLand.demo < mobileLand.iw,
      JSON.stringify(mobileLand));
    await shot('04_mcq_landing_mobile');
    await c.viewport(1440, 900, false, 1);
    await pause(200);

    // ── 2. Standalone app: exam page + search ─────────────────────────────
    await goto('/mcq/?qa=prep_app');
    const appHome = await appReady();
    ok = appHome && ok;
    await ev("window.scrollTo(0, 0)");
    await ev("document.getElementById('prepExamView-upsc-cse-prelims').click()");
    const examShown = await waitFor("!!document.getElementById('prepExamView') && document.querySelectorAll('#prepExamView .prep-topic-row').length > 0 && !!document.getElementById('prepExamFullStart') && !!document.getElementById('prepBackBtn')", 8000);
    const examInfo = await ev("({ path: location.pathname, surface: document.body.dataset.surface, title: (document.querySelector('#prepExamView h2') || {}).textContent, subjects: document.querySelectorAll('#prepExamView .prep-subject-block').length, topics: document.querySelectorAll('#prepExamView .prep-topic-row').length, hasFR: /Fundamental Rights/.test(document.getElementById('prepExamView').textContent), full: !!document.getElementById('prepExamFullStart'), crumb: (document.querySelector('.prep-exam-crumb') || {}).textContent })");
    check('Exam card View opens the editorial exam cover inside /mcq/ with subject blocks, numbered topic rows and a Start full exam action',
      examShown && examInfo.path === '/mcq/' && examInfo.surface === 'mcq' && examInfo.subjects >= 5 && examInfo.topics >= 7 && examInfo.hasFR && examInfo.full && /UPSC/.test(examInfo.title || '') && /exam shelf/i.test(examInfo.crumb || ''),
      JSON.stringify({ examShown, examInfo }));
    await ev("document.getElementById('prepBackBtn').click()");
    const backHome = await waitFor("!!document.getElementById('prepExamGrid') && !document.getElementById('prepExamView')", 5000);
    check('Back returns from the exam page to the standalone chooser', backHome, JSON.stringify(await ev("({ page: document.body.dataset.page, grid: !!document.getElementById('prepExamGrid') })")));

    // ── 3. Search + start a topic session with no answer key in payload ───
    const installFetchSpy = async () => {
      await ev(`(() => {
        if (window.__prepFetchSpy) return true;
        window.__prepFetchSpy = true;
        window.__prepAjax = [];
        if (!window.__prepOrigFetch) window.__prepOrigFetch = window.fetch;
        window.fetch = function (u, o) {
          var p = window.__prepOrigFetch.apply(this, arguments);
          p.then(function (r) {
            try {
              if (String(u).indexOf('/api/prep') >= 0) {
                r.clone().text().then(function (t) { window.__prepAjax.push({ u: String(u), status: r.status, body: t }); });
              }
            } catch (e) {}
          });
          return p;
        };
        return true;
      })()`);
    };
    await installFetchSpy();
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = 'fundamental'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const searchOk = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && /Fundamental Rights/.test(document.getElementById('prepSearchResults').textContent)", 6000);
    const searchInfo = await ev("({ rows: document.querySelectorAll('#prepSearchResults .prep-result-row').length, kinds: [...document.querySelectorAll('#prepSearchResults .prep-result-row')].map(b => b.dataset.kind + ':' + b.textContent.replace(/\\s+/g, ' ').trim()) })");
    check('Searching "fundamental" shows the Fundamental Rights topic result with meta and an arrow',
      searchOk && searchInfo.kinds.some(x => /^topic:/.test(x) && /Fundamental Rights/.test(x) && /Indian Polity/.test(x) && /6 questions/.test(x)), JSON.stringify(searchInfo));
    await ev("(() => { const t = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(b => b.dataset.kind === 'topic' && /Fundamental Rights/.test(b.textContent)); t.click(); return true; })()");
    const room1 = await waitFor("ZivoPrep.state().roomOpen && !document.getElementById('prepRoom').hidden && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length === 4", 10000);
    await pause(250);
    const roomInfo = await ev(`({
      title: (document.querySelector('#prepTopicChip') || {}).textContent,
      qno: (document.getElementById('prepQNo') || {}).textContent,
      immersive: document.body.classList.contains('prep-immersive'),
      productTop: getComputedStyle(document.querySelector('.mcq-top')).display,
      productFoot: getComputedStyle(document.querySelector('.mcq-foot')).display,
      workspaceTop: !!document.querySelector('.topbar'),
      sidebar: !!document.getElementById('historySidebar'),
      opts: document.querySelectorAll('#prepOptions .prep-opt').length,
      hasFeedback: !!document.getElementById('prepFeedback'),
      hint: !!document.querySelector('.prep-answer-hint'),
      explainer: (document.getElementById('prepExplainerLink') || {}).getAttribute ? document.getElementById('prepExplainerLink').getAttribute('href') : '',
      state: ZivoPrep.state()
    })`);
    const startCalls = await ev("window.__prepAjax.filter(x => x.u.indexOf('/api/prep/sessions') >= 0 && x.u.indexOf('/next') < 0 && x.u.indexOf('/answer') < 0).map(x => { let b = {}; try { b = JSON.parse(x.body); } catch (e) {} return { status: x.status, keys: Object.keys(b), qkeys: (b.questions && b.questions[0]) ? Object.keys(b.questions[0]) : [], raw: x.body }; })");
    const startCall = startCalls[startCalls.length - 1] || { raw: '' };
    const leakTerms = ['answer_idx', 'correct_index', 'correct_display_idx', 'explanation', 'source_ref', 'takeaway'];
    const startLeak = leakTerms.some(t => startCall.raw.indexOf('"' + t + '"') >= 0 || startCall.raw.indexOf(t) >= 0);
    check('Starting a topic opens the immersive room inside /mcq/: product header/footer hidden, 4 options, question number, answer-key hint and no answer key in the start payload',
      room1 && roomInfo.immersive && roomInfo.productTop === 'none' && roomInfo.productFoot === 'none' &&
      !roomInfo.workspaceTop && !roomInfo.sidebar && roomInfo.opts === 4 && !roomInfo.hasFeedback && roomInfo.hint &&
      roomInfo.title === 'Fundamental Rights' && /^Q\.01$/.test(roomInfo.qno || '') && roomInfo.state.feedback === null &&
      /^\/site\/mcq\/[a-z0-9-]+\/$/.test(roomInfo.explainer || '') && startCall.status === 200 && startCall.qkeys.length > 0 && !startLeak,
      JSON.stringify({ room1, roomInfo, startCall: { status: startCall.status, keys: startCall.keys, qkeys: startCall.qkeys, leak: startLeak } }));
    await shot('05_mcq_room_question');
    const stem0 = await ev("document.getElementById('prepStem').textContent");

    // ── 4. Select an option -> inline verdict + explanation ───────────────
    await ev("document.getElementById('prepOpt-0').click()");
    const fb1 = await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 8000);
    await pause(200);
    const fbInfo = await ev(`(() => {
      const st = ZivoPrep.state();
      const correctEls = document.querySelectorAll('#prepOptions .prep-opt.is-correct');
      const wrongEls = document.querySelectorAll('#prepOptions .prep-opt.is-wrong');
      const marks = [...document.querySelectorAll('#prepOptions .prep-opt-mark')].map(m => m.textContent);
      return {
        st, correctCount: correctEls.length, wrongCount: wrongEls.length, marks,
        result: (document.querySelector('.prep-feedback-result') || {}).textContent,
        kicker: (document.querySelector('.prep-feedback-kicker') || {}).textContent,
        core: (document.querySelector('.prep-feedback-core') || {}).textContent,
        notes: document.querySelectorAll('.prep-feedback-notes li').length,
        takeaway: (document.querySelector('.prep-takeaway') || {}).textContent,
        citation: (document.querySelector('.prep-citation') || {}).textContent,
        nextLabel: (document.getElementById('prepNextBtn') || {}).textContent,
        hintGone: !document.querySelector('.prep-answer-hint'),
        disabled: [...document.querySelectorAll('#prepOptions .prep-opt')].every(b => b.disabled),
        selectedRemoved: document.querySelectorAll('#prepOptions .prep-opt.is-selected').length === 0,
        checkingGone: !document.getElementById('prepChecking'),
        focus: document.activeElement && document.activeElement.id
      };
    })()`);
    const answerCalls = await ev("window.__prepAjax.filter(x => /\\/answer$/.test(x.u)).map(x => { let b = {}; try { b = JSON.parse(x.body); } catch (e) {} return b; })");
    const answerCall = answerCalls[answerCalls.length - 1] || {};
    const fbExpectedText = fbInfo.st.feedback.correct ? '✓ Correct' : '✗ Not quite';
    check('Selecting an option immediately shows verdict, correct option, option notes, takeaway and citation inline; options lock, hint clears and Next appears',
      fb1 && fbInfo.st.feedback && fbInfo.correctCount === 1 && (fbInfo.st.feedback.correct ? fbInfo.wrongCount === 0 : fbInfo.wrongCount === 1) &&
      fbInfo.marks.filter(m => /Correct answer/.test(m)).length === 1 &&
      (fbInfo.st.feedback.correct ? true : fbInfo.marks.filter(m => /Your answer/.test(m)).length === 1) &&
      (fbInfo.result || '').indexOf(fbExpectedText) === 0 && fbInfo.kicker === 'Answer notes' && !!fbInfo.core &&
      fbInfo.notes === 4 && /Takeaway/.test(fbInfo.takeaway || '') && /^Source: /.test(fbInfo.citation || '') &&
      fbInfo.nextLabel === 'Next question →' && fbInfo.hintGone && fbInfo.disabled && fbInfo.selectedRemoved && fbInfo.checkingGone &&
      answerCall.ok === true && answerCall.correct === fbInfo.st.feedback.correct && Array.isArray((answerCall.explanation || {}).option_notes) && answerCall.explanation.option_notes.length === 4,
      JSON.stringify({ fb1, fbInfo, answerCall: { ok: answerCall.ok, correct: answerCall.correct, hasExplanation: !!answerCall.explanation } }));
    await shot('06_mcq_feedback');

    // ── 5. Next via Enter + answer with keyboard 2 ────────────────────────
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))");
    const nextQ = await waitFor("!document.getElementById('prepFeedback') && !!document.getElementById('prepStem') && document.getElementById('prepStem').textContent !== " + JSON.stringify(stem0) + " && ZivoPrep.state().feedback === null", 7000);
    await pause(150);
    const stem1 = await ev("document.getElementById('prepStem').textContent");
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: '2', bubbles: true }))");
    const fb2 = await waitFor("!!document.getElementById('prepFeedback') && ZivoPrep.state().feedback !== null", 7000);
    const kbInfo = await ev("({ chosen: ZivoPrep.state().feedback.chosen_index, correct: ZivoPrep.state().feedback.correct, next: !!document.getElementById('prepNextBtn'), queue: ZivoPrep.state().queueLength })");
    check('Enter advances to the next unseen question and keyboard "2" answers the second option with instant feedback',
      nextQ && !!stem1 && stem1 !== stem0 && fb2 && kbInfo.chosen === 1 && typeof kbInfo.correct === 'boolean' && kbInfo.next, JSON.stringify({ nextQ, stemChanged: stem1 !== stem0, kbInfo }));

    // ── 6. Report sheet ───────────────────────────────────────────────────
    const reportItem = await ev("ZivoPrep.state().current.item_id");
    await ev("document.getElementById('prepReportBtn').click()");
    const sheetOpen = await waitFor("!document.getElementById('prepReportSheet').hidden && document.querySelectorAll('#prepReportReasons .prep-report-reason').length >= 8", 4000);
    const sheetInfo = await ev("({ reasons: document.querySelectorAll('#prepReportReasons .prep-report-reason').length, sendDisabled: document.getElementById('prepReportSend').disabled, label: document.getElementById('prepReportSheet').querySelector('h3').textContent, kicker: (document.querySelector('.prep-report-kicker') || {}).textContent })");
    await ev("document.querySelector('#prepReportReasons .prep-report-reason[data-reason=\"unclear\"]').click()");
    await pause(80);
    const picked = await ev("({ checked: document.querySelector('#prepReportReasons .prep-report-reason[data-reason=\"unclear\"]').getAttribute('aria-checked'), sendDisabled: document.getElementById('prepReportSend').disabled })");
    await ev("document.getElementById('prepReportNote').value = 'browser qa note';");
    await ev("document.getElementById('prepReportSend').click()");
    const reported = await waitFor("document.getElementById('prepReportSheet').hidden && document.getElementById('prepReportBtn').textContent === 'Reported' && ZivoPrep.state().reportedCount === 1", 7000);
    const reportInfo = await ev("({ reportBtn: document.getElementById('prepReportBtn').textContent, disabled: document.getElementById('prepReportBtn').disabled, thanks: !!document.querySelector('.prep-report-thanks'), state: ZivoPrep.state(), ajax: window.__prepAjax.filter(x => /\\/report$/.test(x.u)).map(x => x.status) })");
    const reportAjaxLast = await ev("(() => { const a = window.__prepAjax.filter(x => /\\/report$/.test(x.u)); if (!a.length) return {}; try { return JSON.parse(a[a.length - 1].body); } catch (e) { return {}; } })()");
    check('Report issue opens the bottom sheet (9 reasons), Send enables after choosing a reason, sends and confirms inline without leaving the room',
      sheetOpen && sheetInfo.reasons === 9 && sheetInfo.sendDisabled && sheetInfo.kicker === 'Question feedback' &&
      picked.checked === 'true' && picked.sendDisabled === false && reported && reportInfo.reportBtn === 'Reported' &&
      reportInfo.disabled && reportInfo.thanks && reportInfo.state.reportOpen === false &&
      reportAjaxLast.ok === true && Number(reportAjaxLast.report_id) > 0,
      JSON.stringify({ sheetOpen, sheetInfo, picked, reported, reportInfo, reportAjaxLast }));
    await shot('07_mcq_reported');
    check('Report was sent for the current question', Number(reportItem) > 0 && reportAjaxLast.ok === true, JSON.stringify({ reportItem, reportAjaxLast }));

    // ── 7. Leave via topic chip, resume card, reload and continue ──────────
    await ev("document.getElementById('prepTopicChip').click()");
    const closed = await waitFor("!ZivoPrep.state().roomOpen && document.getElementById('prepRoom').hidden && !document.body.classList.contains('prep-immersive')", 5000);
    const resumeShown = await waitFor("!!document.getElementById('prepResumeList') && document.querySelectorAll('#prepResumeList .prep-session-card').length >= 1", 7000);
    const resumeInfo = await ev("({ cards: [...document.querySelectorAll('#prepResumeList .prep-session-card')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), state: ZivoPrep.state(), search: document.getElementById('prepSearchInput').value, topShown: getComputedStyle(document.querySelector('.mcq-top')).display })");
    check('Leaving the room via the topic chip returns to the standalone shelf with a clean search, visible product chrome and a Continue card showing 2 answered',
      closed && resumeShown && resumeInfo.cards.some(t => /Fundamental Rights/.test(t) && /2 answered/.test(t)) && resumeInfo.search === '' && resumeInfo.topShown !== 'none',
      JSON.stringify({ closed, resumeShown, resumeInfo }));
    await goto('/mcq/?qa=prep_resume');
    const afterReload = await appReady() && await waitFor("!!document.getElementById('prepResumeList') && document.querySelectorAll('#prepResumeList .prep-session-card').length >= 1", 8000);
    const resumeMeta = await ev("({ cards: [...document.querySelectorAll('#prepResumeList .prep-session-card')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), hasContinue: !!document.querySelector('#prepResumeList .prep-session-card button') })");
    check('After a full page reload at /mcq/ the active session is still there as a resume card with 2 answered',
      afterReload && resumeMeta.hasContinue && resumeMeta.cards.some(t => /2 answered/.test(t)), JSON.stringify({ afterReload, resumeMeta }));
    await ev("document.querySelector('#prepResumeList .prep-session-card button').click()");
    const resumed = await waitFor("ZivoPrep.state().roomOpen && !document.getElementById('prepRoom').hidden && !!document.getElementById('prepStem') && ZivoPrep.state().session && ZivoPrep.state().session.answered === 2", 9000);
    const resumedInfo = await ev("({ st: ZivoPrep.state(), stem: (document.getElementById('prepStem') || {}).textContent, chip: (document.getElementById('prepTopicChip') || {}).textContent, feedback: !!document.getElementById('prepFeedback'), meta: (document.getElementById('prepRoomMeta') || {}).textContent, stemCount: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Continue resumes the exact session at the next unanswered question with the 2 answered count preserved and no stale feedback',
      resumed && resumedInfo.st.session.answered === 2 && resumedInfo.st.session.title === 'Fundamental Rights' && !!resumedInfo.stem && !resumedInfo.feedback && resumedInfo.meta === '2 answered' && resumedInfo.st.queueLength === 4,
      JSON.stringify({ resumed, resumedInfo }));

    // ── 8. Answer one more, End summary, Continue, End -> Done ───────────
    await ev("document.getElementById('prepOpt-1').click()");
    const fb3 = await waitFor("!!document.getElementById('prepFeedback') && ZivoPrep.state().session.answered === 3", 7000);
    await ev("document.getElementById('prepEndBtn').click()");
    const summaryShown = await waitFor("!!document.getElementById('prepSummary') && ZivoPrep.state().summary && ZivoPrep.state().summary.answered === 3", 7000);
    await pause(200);
    const summaryInfo = await ev("({ st: ZivoPrep.state(), score: (document.querySelector('.prep-summary-score') || {}).textContent, sub: (document.querySelector('.prep-summary-sub') || {}).textContent, quip: (document.querySelector('.prep-summary-quip') || {}).textContent, topics: [...document.querySelectorAll('.prep-topic-break-row')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), bars: document.querySelectorAll('.prep-topic-bar i').length, ring: (document.querySelector('.prep-ring-copy b') || {}).textContent, continueBtn: !!document.getElementById('prepContinueBtn'), doneBtn: !!document.getElementById('prepDoneBtn'), weak: [...document.querySelectorAll('.prep-weak-chip')].map(x => x.textContent), missed: document.querySelectorAll('.prep-missed-row').length, endHidden: document.getElementById('prepEndBtn').style.display === 'none' })");
    check('End opens the debrief: 3 answered, accuracy ring, quip, time, topic bar, weak spot, missed questions, Continue and Done; End button hidden',
      fb3 && summaryShown && /3 answered/.test(summaryInfo.score || '') && / spent practising/.test(summaryInfo.sub || '') &&
      !!summaryInfo.quip && summaryInfo.topics.length === 1 && /Fundamental Rights/.test(summaryInfo.topics[0]) &&
      summaryInfo.bars === 1 && /%$/.test(summaryInfo.ring || '') && summaryInfo.continueBtn && summaryInfo.doneBtn &&
      summaryInfo.endHidden && summaryInfo.st.summary.answered === 3,
      JSON.stringify({ fb3, summaryShown, summaryInfo }));
    await shot('08_mcq_summary');
    await ev("document.getElementById('prepContinueBtn').click()");
    const contShown = await waitFor("!!document.getElementById('prepStem') && !document.getElementById('prepSummary') && ZivoPrep.state().session.status === 'active' && ZivoPrep.state().summary === null", 7000);
    const contInfo = await ev("({ st: ZivoPrep.state(), endVisible: document.getElementById('prepEndBtn').style.display !== 'none', options: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Continue practising closes the summary and returns to the same active session at an unanswered question',
      contShown && contInfo.st.roomOpen && contInfo.st.session.answered === 3 && contInfo.endVisible && contInfo.options === 4, JSON.stringify({ contShown, contInfo }));
    await ev("document.getElementById('prepEndBtn').click()");
    const summary2 = await waitFor("!!document.getElementById('prepSummary') && ZivoPrep.state().summary && ZivoPrep.state().summary.answered === 3", 7000);
    await ev("document.getElementById('prepDoneBtn').click()");
    const doneClosed = await waitFor("!ZivoPrep.state().roomOpen && document.getElementById('prepRoom').hidden && !!document.getElementById('prepExamGrid') && document.querySelectorAll('#prepResumeList .prep-session-card').length === 0", 9000);
    const doneInfo = await ev("({ st: ZivoPrep.state(), page: document.body.dataset.page, surface: document.body.dataset.surface, path: location.pathname, home: !!document.getElementById('prepExamGrid'), resumeCards: document.querySelectorAll('#prepResumeList .prep-session-card').length, immersive: document.body.classList.contains('prep-immersive'), topShown: getComputedStyle(document.querySelector('.mcq-top')).display })");
    check('Done closes the room, restores the /mcq/ shelf and leaves no active resume card for the ended session',
      summary2 && doneClosed && doneInfo.page === 'prepare' && doneInfo.surface === 'mcq' && doneInfo.path === '/mcq/' && doneInfo.home &&
      !doneInfo.immersive && doneInfo.resumeCards === 0 && doneInfo.st.roomOpen === false && doneInfo.topShown !== 'none',
      JSON.stringify({ summary2, doneClosed, doneInfo }));

    // ── 9. Exhaustion choice card on an empty topic ───────────────────────
    await waitFor("!!document.getElementById('prepSearchInput')", 5000);
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = 'QA Empty Topic'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const emptyRes = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && /QA Empty Topic/.test(document.getElementById('prepSearchResults').textContent)", 6000);
    await ev("(() => { const t = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(b => /QA Empty Topic/.test(b.textContent)); if (t) t.click(); return !!t; })()");
    const exhShown = await waitFor("!!document.getElementById('prepExhausted') && ZivoPrep.state().exhausted === true", 9000);
    await pause(150);
    const exhInfo = await ev("({ st: ZivoPrep.state(), title: (document.querySelector('.prep-choice-title') || {}).textContent, text: (document.querySelector('.prep-choice-text') || {}).textContent, kicker: (document.querySelector('.prep-choice-kicker') || {}).textContent, art: !!document.querySelector('.prep-choice-art svg'), suggestions: [...document.querySelectorAll('.prep-suggestion')].map(b => b.textContent.replace(/\\s+/g, ' ').trim()), chip: (document.getElementById('prepTopicChip') || {}).textContent })");
    check('A topic with no questions shows the calm exhaustion shelf card with its illustration, nearby suggestions and a clear next step',
      emptyRes && exhShown && /whole shelf for now/.test(exhInfo.title || '') && /being written in the background/.test(exhInfo.text || '') &&
      exhInfo.kicker === 'Shelf emptied' && exhInfo.art && exhInfo.suggestions.length >= 1 && /Where would you like to go next/.test(exhInfo.text || ''),
      JSON.stringify({ emptyRes, exhShown, exhInfo }));
    await shot('09_mcq_exhausted');
    await ev("document.querySelector('.prep-suggestion').click()");
    const afterSuggestion = await waitFor("!!document.getElementById('prepStem') && ZivoPrep.state().current && ZivoPrep.state().exhausted === false", 9000);
    const suggInfo = await ev("({ st: ZivoPrep.state(), chip: (document.getElementById('prepTopicChip') || {}).textContent, options: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Choosing a suggested continuation starts an unseen pool and shows a question immediately',
      afterSuggestion && suggInfo.st.roomOpen && suggInfo.options === 4 && !!suggInfo.chip && suggInfo.st.session && suggInfo.st.session.status === 'active',
      JSON.stringify({ afterSuggestion, suggInfo }));

    // ── 10. Workspace globals never hijack the standalone room ────────────
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true })); window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', bubbles: true })); window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true }));");
    await pause(300);
    const shortcutInfo = await ev("({ path: location.pathname, surface: document.body.dataset.surface, page: document.body.dataset.page, cmdk: !!document.getElementById('commandPalette'), sidebar: !!document.getElementById('historySidebar'), roomOpen: ZivoPrep.state().roomOpen, immersive: document.body.classList.contains('prep-immersive') })");
    check('The standalone room is not tied to the workspace shell: G-chords and Cmd/Ctrl+K have nothing to hijack and the URL stays at /mcq/',
      shortcutInfo.roomOpen && shortcutInfo.path === '/mcq/' && shortcutInfo.surface === 'mcq' && shortcutInfo.page === 'prepare' &&
      !shortcutInfo.cmdk && !shortcutInfo.sidebar && shortcutInfo.immersive,
      JSON.stringify(shortcutInfo));
    await ev("document.getElementById('prepTopicChip').click()");
    await waitFor("!ZivoPrep.state().roomOpen && !!document.getElementById('prepHome')", 8000);

    // ── 11. Today primary CTA opens the standalone product and resumes ─────
    await goto('/?page=today&qa=prep_today2');
    const todayContinue = await waitFor("document.body.dataset.page === 'today' && !!document.getElementById('todayStartSessionBtn') && /Continue/.test((document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent)", 9000);
    const today2Info = await ev("({ label: (document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent, page: document.body.dataset.page })");
    check('Returning to Today shows Continue on the primary button for the active Zivo MCQ session',
      todayContinue && /Continue(?: · \d+ answered)?/.test(today2Info.label), JSON.stringify(today2Info));
    await ev("document.getElementById('todayStartSessionBtn').click()");
    const todayResume = await waitFor("location.pathname === '/mcq/' && location.search === '' && ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && !document.getElementById('prepRoom').hidden", 10000);
    const todayResumeInfo = await ev("({ path: location.pathname, search: location.search, st: ZivoPrep.state(), chip: (document.getElementById('prepTopicChip') || {}).textContent, topHidden: getComputedStyle(document.querySelector('.mcq-top')).display === 'none' })");
    check('Today primary CTA opens /mcq/?resume=latest, cleans the URL to /mcq/ and resumes the active session straight into the room',
      todayResume && todayResumeInfo.path === '/mcq/' && todayResumeInfo.search === '' && todayResumeInfo.st.roomOpen &&
      !!todayResumeInfo.chip && todayResumeInfo.topHidden,
      JSON.stringify({ todayResume, todayResumeInfo }));
    await ev("document.getElementById('prepTopicChip').click()");
    await waitFor("!ZivoPrep.state().roomOpen && document.body.dataset.page === 'prepare'", 8000);

    // ── 12. Mobile 390px + flat UI audit on the standalone product ────────
    await goto('/mcq/?qa=mobile_home');
    await appReady();
    await waitFor("document.querySelectorAll('#prepExamGrid .prep-exam-card').length >= 12", 8000);
    await c.viewport(390, 844, true, 2);
    await pause(350);
    const mobileHome = await ev("({ sw: document.documentElement.scrollWidth, iw: window.innerWidth, cols: getComputedStyle(document.getElementById('prepExamGrid')).gridTemplateColumns.split(' ').length, exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length, topShown: getComputedStyle(document.querySelector('.mcq-top')).display, footShown: getComputedStyle(document.querySelector('.mcq-foot')).display, hOverflow: document.documentElement.scrollWidth > window.innerWidth + 1 })");
    // Flat audit while the home surface and product chrome are visible.
    const flatHome = await ev(`(() => {
      const bad = [];
      const checkOne = (el) => {
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        if (el.classList && el.classList.contains('page-head-art')) return;
        const rec = {};
        if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.bg = cs.backgroundImage.slice(0, 80);
        if (cs.boxShadow && cs.boxShadow !== 'none') rec.shadow = cs.boxShadow.slice(0, 80);
        if (cs.textShadow && cs.textShadow !== 'none') rec.textShadow = cs.textShadow.slice(0, 80);
        if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 80);
        if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdrop = cs.backdropFilter.slice(0, 80);
        if (Object.keys(rec).length) bad.push({ el: (el.id ? '#' + el.id : el.tagName) + '.' + String(el.className || '').split(' ')[0], rec });
      };
      document.querySelectorAll('#pagePrepare *, .mcq-top *, .mcq-foot *').forEach(checkOne);
      return bad.slice(0, 10);
    })()`);
    await waitFor("!!document.getElementById('prepMixedBtn')", 5000);
    await ev("document.getElementById('prepMixedBtn').click()");
    const mobileRoom = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length === 4", 9000);
    await pause(250);
    const mobileInfo = await ev(`(() => {
      const opts = [...document.querySelectorAll('#prepOptions .prep-opt')].map(b => { const r = b.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), left: Math.round(r.left), right: Math.round(r.right) }; });
      return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, roomSw: document.getElementById('prepRoom').scrollWidth, opts, endH: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().height), endTop: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().top) };
    })()`);
    await ev("document.getElementById('prepOpt-0').click()");
    await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 7000);
    const mobileFb = await ev("(() => { const r = document.getElementById('prepNextBtn').getBoundingClientRect(); return { h: Math.round(r.height), bottom: Math.round(r.bottom), ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth }; })()");
    check('Mobile 390px: standalone header/footer fit, exam grid stacks to one column, the room fits without horizontal overflow, options are at least 44px tall and Next is reachable',
      mobileHome.sw <= mobileHome.iw + 1 && mobileHome.cols === 1 && mobileHome.exams >= 12 && mobileHome.topShown !== 'none' && mobileHome.footShown !== 'none' &&
      mobileRoom && mobileInfo.sw <= mobileInfo.iw + 1 && mobileInfo.roomSw <= mobileInfo.iw + 1 &&
      mobileInfo.opts.length === 4 && mobileInfo.opts.every(o => o.w > 200 && o.h >= 44 && o.left >= 0 && o.right <= mobileInfo.iw + 1) &&
      mobileInfo.endH >= 36 && mobileInfo.endTop >= 0 && mobileFb.h >= 44 && mobileFb.bottom <= mobileFb.ih + 2 && mobileFb.sw <= mobileFb.iw + 1,
      JSON.stringify({ mobileHome, mobileRoom, mobileInfo, mobileFb }));
    await shot('10_mcq_mobile_feedback');
    const flatRoom = await ev(`(() => {
      const bad = [];
      const checkOne = (el) => {
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        if (el.classList && el.classList.contains('page-head-art')) return;
        const rec = {};
        if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.bg = cs.backgroundImage.slice(0, 80);
        if (cs.boxShadow && cs.boxShadow !== 'none') rec.shadow = cs.boxShadow.slice(0, 80);
        if (cs.textShadow && cs.textShadow !== 'none') rec.textShadow = cs.textShadow.slice(0, 80);
        if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 80);
        if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdrop = cs.backdropFilter.slice(0, 80);
        if (Object.keys(rec).length) bad.push({ el: (el.id ? '#' + el.id : el.tagName) + '.' + String(el.className || '').split(' ')[0], rec });
      };
      document.querySelectorAll('#prepRoom *, .mcq-top *, .mcq-foot *').forEach(checkOne);
      return bad.slice(0, 10);
    })()`);
    check('Flat UI: no gradients, shadows, blur or filters on any visible standalone home, room, product header or footer element',
      Array.isArray(flatHome) && flatHome.length === 0 && Array.isArray(flatRoom) && flatRoom.length === 0,
      JSON.stringify({ flatHome, flatRoom }));
    await ev("document.getElementById('prepEndBtn').click(); true");
    await waitFor("!!document.getElementById('prepSummary')", 7000);
    await ev("document.getElementById('prepDoneBtn').click()");
    await waitFor("!ZivoPrep.state().roomOpen", 6000);
    await c.viewport(1440, 900, false, 1);

    const errInfo = { errors: errors.slice(0, 5), consoleErrors: consoleErrors.slice(0, 5), netFail: netFail.slice(0, 8) };
    check('No uncaught page errors, console errors or failed network calls across the landing and standalone product flow',
      errors.length === 0 && consoleErrors.length === 0 && netFail.length === 0, JSON.stringify(errInfo));
  } catch (e) {
    check('QA script completed without an exception', false, (e && e.stack) || String(e));
  } finally {
    try { await c.close(); } catch (e) {}
    try { db(CLEANUP); } catch (e) { console.log('cleanup warning', String(e).slice(0, 400)); }
    console.log('\n' + pass + ' passed, ' + fail + ' failed');
    if (fail) { console.log('FAILURES:\n' + failures.join('\n')); process.exit(1); }
  }
})();
