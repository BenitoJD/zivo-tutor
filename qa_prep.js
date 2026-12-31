#!/usr/bin/env node
// Zivo MCQ standalone product browser E2E:
// /mcq/ landing, live sample question, standalone app shell, Today handoff,
// chooser, search, immersive room, instant feedback, report sheet, resume,
// summary/end, exhaustion, mobile fit, studio theme and zero errors.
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
    await ev("localStorage.setItem('zivo-theme', 'light'); Object.keys(localStorage).forEach(function(k){ if (k.indexOf('zivo-mcq-coach') === 0) localStorage.removeItem(k); })");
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

    // ── Ask Zivo rail on the home shelf: open by default, hide, new, ask ──
    const chatHome = await ev(`(() => {
      const c = document.getElementById('mcqCoach');
      const rect = c.getBoundingClientRect();
      const main = document.getElementById('mcqMain').getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, cls: document.body.className,
        coachDisplay: getComputedStyle(c).display, width: Math.round(rect.width), left: Math.round(rect.left), right: Math.round(rect.right),
        mainW: Math.round(main.width), iw: window.innerWidth, cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth,
        ctxText: document.getElementById('coachContextText').textContent,
        tagHidden: document.getElementById('coachContextTag').hidden,
        welcome: !!document.getElementById('coachWelcome'),
        starters: [...document.querySelectorAll('#coachStarters .coach-chip')].map(b => b.textContent),
        compat: [...document.querySelectorAll('.mcq-coach-launcher')].length,
        title: (document.querySelector('.coach-welcome h2') || {}).textContent,
        body: document.querySelector('.coach-welcome-text') ? document.querySelector('.coach-welcome-text').textContent : ''
      };
    })()`);
    check('The standalone /mcq/ shelf opens with the Ask Zivo coach rail always open on desktop, a grounded-context strip, welcome and starter prompts',
      chatHome.open && chatHome.cls.indexOf('mcq-chat-open') >= 0 && chatHome.coachDisplay === 'flex' &&
      chatHome.width >= 320 && chatHome.right <= chatHome.cw + 1 && Math.abs(chatHome.right - chatHome.cw) <= 1 &&
      chatHome.mainW < chatHome.cw && chatHome.sw <= chatHome.cw + 1 && chatHome.ctxText === 'Ask about the shelf or how this desk works' &&
      chatHome.tagHidden && chatHome.welcome && chatHome.starters.length === 4 && chatHome.compat >= 1 &&
      /Ask me anything about/.test(chatHome.title || '') && /stem, every option, the correct answer/.test(chatHome.body || '') && /your prep/.test(chatHome.title || ''),
      JSON.stringify(chatHome));
    await shot('11_mcq_chat_home');

    await ev("document.querySelector('#coachStarters .coach-chip').click()");
    const chatPending = await waitFor("ZivoMcqCoach.state().pending && !!document.querySelector('#coachThread .coach-typing')", 3000);
    await pause(180);
    await shot('12_mcq_chat_pending');
    const chatDone = await waitFor("!ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 2 && !!document.querySelector('#coachThread .coach-bot-body')", 45000);
    await pause(300);
    const chatReply = await ev(`(() => {
      const s = ZivoMcqCoach.state();
      const bots = document.querySelectorAll('#coachThread .coach-msg.is-bot');
      const lastRow = bots[bots.length - 1];
      const body = lastRow ? lastRow.querySelector('.coach-bot-body') : null;
      return {
        count: s.messages.length, last: s.messages[s.messages.length - 1],
        userBubble: (document.querySelector('#coachThread .coach-msg.is-user .coach-bubble') || {}).textContent || '',
        bodyLen: body ? body.textContent.length : 0,
        bodyHtmlHasStrong: !!(body && body.querySelector('strong')),
        notice: !!document.querySelector('.coach-notice'),
        copyBtn: !!(lastRow && lastRow.querySelector('.coach-copy')),
        suggestVisible: !document.getElementById('coachSuggest').hidden,
        chips: [...document.querySelectorAll('#coachSuggest .coach-chip')].map(b => b.textContent),
        welcomeGone: !document.getElementById('coachWelcome'),
        threadSW: document.getElementById('coachThread').scrollWidth, threadCW: document.getElementById('coachThread').clientWidth
      };
    })()`);
    check('Ask Zivo sends from a starter, shows its working state, streams a grounded reply with a Copy control and keeps the rail in bounds',
      chatPending && chatDone && chatReply.count === 2 && chatReply.last.role === 'assistant' && !chatReply.last.error &&
      chatReply.last.content.length > 25 && chatReply.userBubble.length > 10 && chatReply.bodyLen > 25 && chatReply.bodyHtmlHasStrong &&
      !chatReply.notice && chatReply.copyBtn && chatReply.suggestVisible && chatReply.chips.length === 4 && chatReply.welcomeGone &&
      chatReply.threadSW <= chatReply.threadCW + 1,
      JSON.stringify({ chatPending, chatDone, chatReply }));
    await shot('13_mcq_chat_reply_home');

    await ev("document.getElementById('coachNewBtn').click()");
    await pause(250);
    const clearedInfo = await ev("({ count: ZivoMcqCoach.state().messages.length, welcome: !!document.getElementById('coachWelcome'), starters: document.querySelectorAll('#coachStarters .coach-chip').length })");
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(300);
    const chatHidden = await ev("({ open: ZivoMcqCoach.state().open, cls: document.body.className, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, launcherBox: document.getElementById('coachLauncher').getBoundingClientRect().toJSON(), mainW: Math.round(document.getElementById('mcqMain').getBoundingClientRect().width), iw: innerWidth, sw: document.documentElement.scrollWidth })");
    await shot('14_mcq_chat_hidden_home');
    await ev("document.getElementById('coachLauncher').click()");
    await pause(300);
    const chatShownAgain = await ev("({ open: ZivoMcqCoach.state().open, cls: document.body.className, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, mainW: Math.round(document.getElementById('mcqMain').getBoundingClientRect().width) })");
    check('New clears the thread to the welcome state; Hide collapses Ask Zivo to the floating Ask Zivo pill and restores the full-width desk, and the pill reopens it',
      clearedInfo.count === 0 && clearedInfo.welcome && clearedInfo.starters === 4 &&
      !chatHidden.open && chatHidden.cls.indexOf('mcq-chat-closed') >= 0 && chatHidden.coach === 'none' && /flex/.test(chatHidden.launcher || '') &&
      chatHidden.launcherBox.right <= chatHidden.iw && chatHidden.launcherBox.left > 0 && chatHidden.mainW >= chatHidden.iw - 16 && chatHidden.sw <= chatHidden.iw + 1 &&
      chatShownAgain.open && chatShownAgain.cls.indexOf('mcq-chat-open') >= 0 && chatShownAgain.coach === 'flex' && chatShownAgain.launcher === 'none' && chatShownAgain.mainW < chatHidden.mainW,
      JSON.stringify({ clearedInfo, chatHidden, chatShownAgain }));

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
                var reqText = (o && o.body !== undefined && o.body !== null) ? String(o.body).slice(0, 6000) : '';
                r.clone().text().then(function (t) { window.__prepAjax.push({ u: String(u), status: r.status, body: t, req: reqText }); });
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
    const chatRoomCtx = await ev(`(() => {
      const coach = document.getElementById('mcqCoach').getBoundingClientRect();
      const room = document.getElementById('prepRoom').getBoundingClientRect();
      const qcard = document.querySelector('.prep-qcard').getBoundingClientRect();
      const askBtn = document.getElementById('prepAskBtn');
      return {
        open: ZivoMcqCoach.state().open, coachDisplay: getComputedStyle(document.getElementById('mcqCoach')).display,
        coachLeft: Math.round(coach.left), coachW: Math.round(coach.width), roomRight: Math.round(room.right), roomW: Math.round(room.width), qcardW: Math.round(qcard.width),
        ctxText: document.getElementById('coachContextText').textContent, ctxTag: document.getElementById('coachContextTag').textContent,
        tagHidden: document.getElementById('coachContextTag').hidden, tagCls: document.getElementById('coachContextTag').className,
        chips: [...document.querySelectorAll('#coachSuggest .coach-chip')].map(b => b.textContent),
        placeholder: document.getElementById('coachInput').placeholder,
        askDisplay: askBtn ? getComputedStyle(askBtn).display : 'missing',
        session_id: ZivoPrep.state().session && ZivoPrep.state().session.id, ord: ZivoPrep.state().current && ZivoPrep.state().current.ord,
        sw: document.documentElement.scrollWidth, iw: window.innerWidth
      };
    })()`);
    check('While a question is open Ask Zivo remains beside the room, shifts it without overflow, and grounds the strip on Q.01 with Unanswered state and question-aware prompts',
      chatRoomCtx.open && chatRoomCtx.coachDisplay === 'flex' && Math.abs(chatRoomCtx.coachLeft - chatRoomCtx.roomRight) <= 1 &&
      chatRoomCtx.coachW >= 320 && chatRoomCtx.roomW > 650 && chatRoomCtx.qcardW >= 500 &&
      /^Grounded in Q\.01 · /.test(chatRoomCtx.ctxText || '') && chatRoomCtx.ctxTag === 'Unanswered' && !chatRoomCtx.tagHidden && /is-open/.test(chatRoomCtx.tagCls || '') &&
      chatRoomCtx.chips.indexOf('Give me a hint') >= 0 && /Q\.01/.test(chatRoomCtx.placeholder || '') &&
      chatRoomCtx.askDisplay === 'none' && chatRoomCtx.sw <= chatRoomCtx.iw + 1,
      JSON.stringify(chatRoomCtx));
    const coachRoomOrd = chatRoomCtx.ord;
    const stem0 = await ev("document.getElementById('prepStem').textContent");
    // Ask via the composer with the live question context. A fast local stream
    // can finish between polls, so watch the pending flag closely while it runs.
    await ev("(() => { window.__coachSawPending = false; if (window.__coachPendingWatch) clearInterval(window.__coachPendingWatch); window.__coachPendingWatch = setInterval(function () { if (window.ZivoMcqCoach && ZivoMcqCoach.state().pending) window.__coachSawPending = true; }, 5); const i = document.getElementById('coachInput'); i.value = 'Give me a hint, not the answer yet.'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('coachForm').requestSubmit(); return true; })()");
    const coachAskPending = await waitFor("ZivoMcqCoach.state().pending || window.__coachSawPending", 3000);
    const coachAskDone = await waitFor("!ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 2 && !!document.querySelector('#coachThread .coach-bot-body')", 45000);
    await ev("if (window.__coachPendingWatch) { clearInterval(window.__coachPendingWatch); window.__coachPendingWatch = null; }");
    await pause(350);
    const coachAsked = await ev(`(() => {
      const s = ZivoMcqCoach.state();
      const st = ZivoPrep.state();
      const all = window.__prepAjax || [];
      const hits = all.filter(x => /\\/api\\/prep\\/coach$/.test(x.u));
      const lastHit = hits[hits.length - 1] || {};
      let req = {}; try { req = JSON.parse(lastHit.req || '{}'); } catch (e) {}
      const last = s.messages[s.messages.length - 1] || {};
      const bubbles = document.querySelectorAll('#coachThread .coach-msg.is-user');
      const lastUser = bubbles[bubbles.length - 1];
      return {
        count: s.messages.length, last, status: lastHit.status, req,
        hasDoneEvent: String(lastHit.body || '').indexOf('event: done') >= 0,
        sid: st.session.id, ord: st.current.ord, itemId: st.current.item_id,
        userCtx: (lastUser && lastUser.querySelector('.coach-msg-ctx') || {}).textContent || '',
        ctxText: document.getElementById('coachContextText').textContent,
        notice: !!document.querySelector('.coach-notice')
      };
    })()`);
    check('Ask Zivo sends the open question context (session, ord, item id) with the message, streams the answer into the thread and marks the user turn with its question',
      coachAskPending && coachAskDone && coachAsked.count === 2 && coachAsked.last.role === 'assistant' && !coachAsked.last.error &&
      coachAsked.last.content.length > 20 && coachAsked.status === 200 && coachAsked.hasDoneEvent &&
      coachAsked.req.context && coachAsked.req.context.session_id === coachAsked.sid && coachAsked.req.context.ord === coachAsked.ord && coachAsked.req.context.item_id === coachAsked.itemId && coachAsked.req.stream === true && /Give me a hint/.test(coachAsked.req.message || '') && /^Q\.01 · /.test(coachAsked.userCtx || '') && !coachAsked.notice,
      JSON.stringify({ coachAskPending, coachAskDone, coachAsked }));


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
    await pause(320);
    const coachAfterAnswer = await ev("({ text: document.getElementById('coachContextText').textContent, tag: document.getElementById('coachContextTag').textContent, cls: document.getElementById('coachContextTag').className, hidden: document.getElementById('coachContextTag').hidden, chips: [...document.querySelectorAll('#coachSuggest .coach-chip')].map(b => b.textContent), solved: ZivoMcqCoach.state().context && ZivoMcqCoach.state().context.solved, correct: ZivoMcqCoach.state().context && ZivoMcqCoach.state().context.correct })");
    check('Answering the question updates the Ask Zivo ground strip to its result (Correct or Review) and swaps the starter prompts to answer-aware follow-ups',
      /^Grounded in Q\.01 · /.test(coachAfterAnswer.text || '') && /^(Correct|Review)$/.test(coachAfterAnswer.tag || '') && !coachAfterAnswer.hidden &&
      /is-(correct|review)/.test(coachAfterAnswer.cls || '') && coachAfterAnswer.solved === true && typeof coachAfterAnswer.correct === 'boolean' &&
      coachAfterAnswer.chips.length === 4 && /Why (is this the right answer|was my answer wrong)\?/.test(coachAfterAnswer.chips[0] || '') &&
      coachAfterAnswer.chips.indexOf('Give me a memory hook') >= 0,
      JSON.stringify(coachAfterAnswer));
    await ev("document.querySelector('#coachSuggest .coach-chip').click()");
    const coachFollowPending = await waitFor("ZivoMcqCoach.state().pending", 3000);
    const coachFollowDone = await waitFor("!ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 4", 45000);
    await pause(350);
    const coachFollow = await ev(`(() => {
      const s = ZivoMcqCoach.state(); const last = s.messages[s.messages.length - 1] || {};
      const all = window.__prepAjax || []; const hits = all.filter(x => /\\/api\\/prep\\/coach$/.test(x.u));
      const lastHit = hits[hits.length - 1] || {}; let req = {}; try { req = JSON.parse(lastHit.req || '{}'); } catch (e) {}
      return { count: s.messages.length, last, status: lastHit.status, req, hasDone: String(lastHit.body || '').indexOf('event: done') >= 0, historyLen: Array.isArray(req.history) ? req.history.length : -1 };
    })()`);
    check('The answer-aware follow-up sends the prior turn as history, keeps the same grounded question context and returns a useful reply',
      coachFollowPending && coachFollowDone && coachFollow.count >= 4 && coachFollow.last.role === 'assistant' && !coachFollow.last.error &&
      coachFollow.last.content.length > 20 && coachFollow.status === 200 && coachFollow.hasDone &&
      coachFollow.req.context && coachFollow.req.context.session_id === chatRoomCtx.session_id && coachFollow.req.context.ord === coachRoomOrd &&
      coachFollow.req.stream === true && coachFollow.historyLen >= 2,
      JSON.stringify({ coachFollowPending, coachFollowDone, coachFollow }));
    await shot('15_mcq_chat_answered');
    // Hide from inside the room: room expands and the topbar Ask Zivo button reopens the rail.
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(320);
    const roomHidden = await ev("({ open: ZivoMcqCoach.state().open, cls: document.body.className, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, ask: getComputedStyle(document.getElementById('prepAskBtn')).display, roomR: getComputedStyle(document.getElementById('prepRoom')).right, roomW: Math.round(document.getElementById('prepRoom').getBoundingClientRect().width), iw: innerWidth, sw: document.documentElement.scrollWidth })");
    await shot('16_mcq_chat_hidden_room');
    await ev("document.getElementById('prepAskBtn').click()");
    await pause(320);
    const roomShown = await ev("({ open: ZivoMcqCoach.state().open, cls: document.body.className, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, ask: getComputedStyle(document.getElementById('prepAskBtn')).display, roomW: Math.round(document.getElementById('prepRoom').getBoundingClientRect().width) })");
    check('Hide works inside the room too: the question desk expands to the full viewport, the floating pill stays out of the way and the topbar Ask Zivo control reopens the grounded rail',
      !roomHidden.open && roomHidden.coach === 'none' && roomHidden.launcher === 'none' && roomHidden.ask !== 'none' &&
      roomHidden.roomR === '0px' && roomHidden.roomW >= roomHidden.iw - 16 && roomHidden.sw <= roomHidden.iw + 1 &&
      roomShown.open && roomShown.cls.indexOf('mcq-chat-open') >= 0 && roomShown.coach === 'flex' && roomShown.launcher === 'none' &&
      roomShown.ask === 'none' && roomShown.roomW < roomHidden.roomW,
      JSON.stringify({ roomHidden, roomShown }));

    // ── 5. Next via Enter + answer with keyboard 2 ────────────────────────
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))");
    const nextQ = await waitFor("!document.getElementById('prepFeedback') && !!document.getElementById('prepStem') && document.getElementById('prepStem').textContent !== " + JSON.stringify(stem0) + " && ZivoPrep.state().feedback === null", 7000);
    await pause(150);
    const stem1 = await ev("document.getElementById('prepStem').textContent");
    const nextThread = await ev("({ key: ZivoMcqCoach.state().threadKey, msgs: ZivoMcqCoach.state().messages.length, rows: document.querySelectorAll('#coachThread .coach-msg').length, welcome: !!document.getElementById('coachWelcome'), ctxText: document.getElementById('coachContextText').textContent, threadText: document.getElementById('coachThread').textContent, stored: Object.keys((JSON.parse(localStorage.getItem('zivo-mcq-coach-threads') || '{}').threads) || {}) })");
    check('Advancing to Q.02 opens a fresh Ask Zivo thread with no Q.01 messages while Q.01 history stays stored for when that question returns',
      nextQ && nextThread.msgs === 0 && nextThread.rows === 0 && nextThread.welcome && /^Grounded in Q\.02 · /.test(nextThread.ctxText || '') &&
      !/Give me a hint, not the answer yet/i.test(nextThread.threadText || '') && nextThread.key && nextThread.stored.length >= 1 && nextThread.stored.indexOf(nextThread.key) < 0,
      JSON.stringify(nextThread));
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
    const coachPersist = await ev("({ msgs: ZivoMcqCoach.state().messages.length, rows: document.querySelectorAll('#coachThread .coach-msg').length, welcome: !!document.getElementById('coachWelcome'), key: ZivoMcqCoach.state().threadKey, open: ZivoMcqCoach.state().open, ctxText: document.getElementById('coachContextText').textContent, coachDisplay: getComputedStyle(document.getElementById('mcqCoach')).display, stored: Object.keys((JSON.parse(localStorage.getItem('zivo-mcq-coach-threads') || '{}').threads) || {}), sw: document.documentElement.scrollWidth, iw: innerWidth })");
    check('After a full page reload the shelf keeps its own empty Ask Zivo thread, separate from the stored question chats beside the resume card',
      afterReload && coachPersist.msgs === 0 && coachPersist.rows === 0 && coachPersist.welcome && coachPersist.key === 'desk' &&
      coachPersist.open && coachPersist.coachDisplay === 'flex' && coachPersist.ctxText === 'Ask about the shelf or how this desk works' &&
      coachPersist.stored.length >= 1 && coachPersist.stored.indexOf('desk') < 0 && coachPersist.sw <= coachPersist.iw + 1,
      JSON.stringify(coachPersist));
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
    await ev("localStorage.setItem('zivo-mcq-coach', 'closed')");
    await goto('/mcq/?qa=mobile_home');
    await appReady();
    await waitFor("document.querySelectorAll('#prepExamGrid .prep-exam-card').length >= 12", 8000);
    await c.viewport(390, 844, true, 2);
    await pause(350);
    const mobileHome = await ev("({ sw: document.documentElement.scrollWidth, iw: window.innerWidth, cols: getComputedStyle(document.getElementById('prepExamGrid')).gridTemplateColumns.split(' ').length, exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length, topShown: getComputedStyle(document.querySelector('.mcq-top')).display, footShown: getComputedStyle(document.querySelector('.mcq-foot')).display, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, hOverflow: document.documentElement.scrollWidth > window.innerWidth + 1 })");
    const mobileChatClosed = await ev("({ open: ZivoMcqCoach.state().open, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, box: document.getElementById('coachLauncher').getBoundingClientRect().toJSON(), label: document.getElementById('coachLauncher').textContent.replace(/\\s+/g, ' ').trim(), iw: innerWidth })");
    check('Mobile 390px: Ask Zivo starts collapsed to a floating Ask Zivo pill on the shelf, sized inside the viewport',
      mobileChatClosed.open === false && mobileChatClosed.coach === 'none' && /flex/.test(mobileChatClosed.launcher || '') &&
      mobileChatClosed.box.right <= mobileChatClosed.iw && mobileChatClosed.box.left > 0 && mobileChatClosed.box.height >= 44 &&
      /Ask Zivo/.test(mobileChatClosed.label || ''),
      JSON.stringify({ mobileChatClosed, mobileHome }));
    await ev("document.getElementById('coachLauncher').click()");
    await pause(350);
    const mobileChatOpen = await ev(`(() => {
      const coach = document.getElementById('mcqCoach');
      const cs = getComputedStyle(coach);
      const cr = coach.getBoundingClientRect();
      const comp = coach.querySelector('.coach-compose').getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, cls: document.body.className, coach: cs.display, rect: cr.toJSON(),
        scrim: getComputedStyle(document.getElementById('coachScrim')).display, hide: !!document.getElementById('coachHideBtn'),
        grab: getComputedStyle(document.getElementById('coachGrab')).display, size: getComputedStyle(document.getElementById('coachSizeBtn')).display,
        radius: parseFloat(cs.borderTopLeftRadius), shadow: cs.boxShadow,
        compL: Math.round(comp.left), compR: Math.round(comp.right), compT: Math.round(comp.top),
        msgs: ZivoMcqCoach.state().messages.length, rows: document.querySelectorAll('#coachThread .coach-msg').length,
        sw: document.documentElement.scrollWidth, iw: innerWidth, ih: innerHeight,
        launcher: getComputedStyle(document.getElementById('coachLauncher')).display
      };
    })()`);
    check('Mobile 390px: the Ask Zivo pill opens a rounded floating popup sheet over the lower screen, leaving the shelf visible above it, with the thread area, scrim, drag grab, expand and Hide controls and no horizontal overflow',
      mobileChatOpen.open && mobileChatOpen.cls.indexOf('mcq-chat-open') >= 0 && mobileChatOpen.coach === 'flex' &&
      Math.round(mobileChatOpen.rect.left) === 8 && Math.round(mobileChatOpen.rect.right) === mobileChatOpen.iw - 8 &&
      Math.round(mobileChatOpen.rect.width) === mobileChatOpen.iw - 16 &&
      mobileChatOpen.rect.height >= 300 && mobileChatOpen.rect.height <= mobileChatOpen.ih * 0.7 &&
      mobileChatOpen.rect.top >= 200 && mobileChatOpen.rect.bottom <= mobileChatOpen.ih - 4 &&
      mobileChatOpen.scrim === 'block' && mobileChatOpen.hide && mobileChatOpen.grab === 'flex' && mobileChatOpen.size === 'flex' &&
      mobileChatOpen.radius >= 20 && mobileChatOpen.shadow !== 'none' &&
      mobileChatOpen.compL >= mobileChatOpen.rect.left + 8 && mobileChatOpen.compR <= mobileChatOpen.rect.right - 8 && mobileChatOpen.compT < mobileChatOpen.rect.bottom &&
      mobileChatOpen.msgs === 0 && mobileChatOpen.rows === 0 &&
      mobileChatOpen.sw <= mobileChatOpen.iw + 1 && mobileChatOpen.launcher === 'none',
      JSON.stringify(mobileChatOpen));
    await shot('17_mcq_chat_mobile');
    await ev("document.getElementById('coachSizeBtn').click()");
    await pause(420);
    const mobileChatTall = await ev(`(() => {
      const r = document.getElementById('mcqCoach').getBoundingClientRect();
      const btn = document.getElementById('coachSizeBtn');
      return { expanded: ZivoMcqCoach.state().expanded, cls: document.body.className, top: Math.round(r.top), bottom: Math.round(r.bottom), h: Math.round(r.height), ih: innerHeight, aria: btn.getAttribute('aria-label'), ariaExpanded: btn.getAttribute('aria-expanded') };
    })()`);
    await ev("document.getElementById('coachSizeBtn').click()");
    await pause(420);
    const mobileChatBack = await ev("(() => { const r = document.getElementById('mcqCoach').getBoundingClientRect(); return { expanded: ZivoMcqCoach.state().expanded, h: Math.round(r.height), cls: document.body.className }; })()");
    check('Mobile 390px: the popup expand control grows the sheet to a tall view while keeping a slim rim of the page visible, then shrinks it back to the split view',
      mobileChatTall.expanded && mobileChatTall.cls.indexOf('mcq-chat-tall') >= 0 &&
      mobileChatTall.top >= 8 && mobileChatTall.top < mobileChatOpen.rect.top - 80 && mobileChatTall.h > mobileChatOpen.rect.height + 120 &&
      mobileChatTall.aria === 'Collapse chat' && mobileChatTall.ariaExpanded === 'true' &&
      !mobileChatBack.expanded && mobileChatBack.cls.indexOf('mcq-chat-tall') < 0 && Math.abs(mobileChatBack.h - mobileChatOpen.rect.height) <= 8,
      JSON.stringify({ mobileChatTall, mobileChatBack }));
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(300);
    const mobileChatClosed2 = await ev("({ open: ZivoMcqCoach.state().open, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, scrim: getComputedStyle(document.getElementById('coachScrim')).display })");
    check('Mobile Hide collapses the popup back to the floating Ask Zivo pill',
      !mobileChatClosed2.open && mobileChatClosed2.coach === 'none' && /flex/.test(mobileChatClosed2.launcher || '') && mobileChatClosed2.scrim === 'none',
      JSON.stringify(mobileChatClosed2));
    await ev("document.getElementById('coachLauncher').click()");
    await pause(420);
    await ev(`(() => {
      const grab = document.getElementById('coachGrab');
      const r = grab.getBoundingClientRect();
      const x = r.left + r.width / 2, y = r.top + r.height / 2;
      function fire(type, cy, buttons) {
        grab.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, pointerId: 9, pointerType: 'touch', isPrimary: true, clientX: x, clientY: cy, button: 0, buttons: buttons }));
      }
      fire('pointerdown', y, 1);
      fire('pointermove', y + 40, 1);
      fire('pointermove', y + 130, 1);
      fire('pointerup', y + 130, 0);
      return true;
    })()`);
    await pause(360);
    const mobileChatDragged = await ev("({ open: ZivoMcqCoach.state().open, coach: getComputedStyle(document.getElementById('mcqCoach')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display, scrim: getComputedStyle(document.getElementById('coachScrim')).display, cls: document.body.className })");
    check('Mobile 390px: dragging the popup grab handle down dismisses the sheet and restores the floating Ask Zivo pill',
      !mobileChatDragged.open && mobileChatDragged.coach === 'none' && /flex/.test(mobileChatDragged.launcher || '') &&
      mobileChatDragged.scrim === 'none' && mobileChatDragged.cls.indexOf('mcq-chat-closed') >= 0,
      JSON.stringify(mobileChatDragged));
    // Studio theme audit while the home surface and product chrome are visible.
    const themeHome = await ev(`(() => {
      const pick = (sel) => document.querySelector(sel);
      const cs = (sel, pseudo) => { const el = pick(sel); return el ? getComputedStyle(el, pseudo || null) : null; };
      const body = getComputedStyle(document.body);
      const mast = cs('#pagePrepare .prep-mast');
      const shelf = cs('#pagePrepare .prep-shelf-card');
      const quick = cs('#pagePrepare .prep-quick-card');
      const exam = cs('#pagePrepare .prep-exam-card');
      const examBefore = cs('#pagePrepare .prep-exam-card', '::before');
      const top = cs('.mcq-top');
      const foot = cs('.mcq-foot-in');
      const px = (v) => parseFloat(v) || 0;
      return {
        bodyBg: body.backgroundColor, font: body.fontFamily,
        mastBg: mast && mast.backgroundColor, mastRadius: mast && px(mast.borderTopLeftRadius), mastShadow: mast && mast.boxShadow,
        shelfBg: shelf && shelf.backgroundImage, shelfRadius: shelf && px(shelf.borderTopLeftRadius),
        quickRadius: quick && px(quick.borderTopLeftRadius), quickShadow: quick && quick.boxShadow,
        examRadius: exam && px(exam.borderTopLeftRadius),
        examStripe: examBefore ? { content: examBefore.content, height: examBefore.height, width: examBefore.width } : null,
        topBlur: top && (top.backdropFilter || top.webkitBackdropFilter), footBg: foot && foot.backgroundColor,
        footRadius: foot && px(foot.borderTopLeftRadius),
        sw: document.documentElement.scrollWidth, iw: window.innerWidth
      };
    })()`);
    await waitFor("!!document.getElementById('prepMixedBtn')", 5000);
    await ev("document.getElementById('prepMixedBtn').click()");
    const mobileRoom = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length === 4", 9000);
    await pause(250);
    const mobileInfo = await ev(`(() => {
      const opts = [...document.querySelectorAll('#prepOptions .prep-opt')].map(b => { const r = b.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), left: Math.round(r.left), right: Math.round(r.right) }; });
      return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, roomSw: document.getElementById('prepRoom').scrollWidth, opts, endH: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().height), endTop: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().top), ask: getComputedStyle(document.getElementById('prepAskBtn')).display, launcher: getComputedStyle(document.getElementById('coachLauncher')).display };
    })()`);
    await ev("document.getElementById('prepAskBtn').click(); true");
    await waitFor("ZivoMcqCoach.state().open && document.body.classList.contains('mcq-chat-open')", 4000);
    await pause(250);
    const mobileQuestionScroll = await ev(`(() => {
      const main = document.getElementById('prepRoomMain');
      const room = document.getElementById('prepRoom');
      const sheet = document.getElementById('mcqCoach').getBoundingClientRect();
      const scrim = document.getElementById('coachScrim');
      const hit = document.elementFromPoint(Math.round(innerWidth / 2), Math.max(20, Math.round((sheet.top + 64) / 2)));
      const before = main.scrollTop;
      main.scrollTop = main.scrollHeight;
      const after = main.scrollTop;
      const opts = document.getElementById('prepOptions').getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open,
        inert: !!(room && room.hasAttribute('inert')) || !!(document.getElementById('mcqMain') && document.getElementById('mcqMain').hasAttribute('inert')),
        htmlOverflow: getComputedStyle(document.documentElement).overflow,
        lockClass: document.documentElement.classList.contains('mcq-chat-lock') || document.body.classList.contains('mcq-chat-lock'),
        scrimEvents: scrim ? getComputedStyle(scrim).pointerEvents : '',
        hitInRoom: !!(hit && room && room.contains(hit)),
        hitNotSheet: !!(hit && !hit.closest('#coachScrim, #mcqCoach')),
        mainOverflow: getComputedStyle(main).overflowY,
        scrollable: main.scrollHeight > main.clientHeight,
        before, after, sheetH: Math.round(sheet.height), sheetTop: Math.round(sheet.top),
        optsBottom: Math.round(opts.bottom)
      };
    })()`);
    check('Mobile 390px: with Ask Zivo open over a question, the question stays unlocked, scrollable and tappable above the sheet and its options scroll fully clear above the sheet',
      mobileQuestionScroll.open && !mobileQuestionScroll.inert &&
      mobileQuestionScroll.htmlOverflow !== 'hidden' && !mobileQuestionScroll.lockClass &&
      mobileQuestionScroll.scrimEvents === 'none' && mobileQuestionScroll.hitInRoom && mobileQuestionScroll.hitNotSheet &&
      mobileQuestionScroll.mainOverflow === 'auto' && mobileQuestionScroll.scrollable &&
      mobileQuestionScroll.after > mobileQuestionScroll.before &&
      mobileQuestionScroll.optsBottom <= mobileQuestionScroll.sheetTop + 1,
      JSON.stringify(mobileQuestionScroll));
    await ev("document.getElementById('coachHideBtn').click(); true");
    await waitFor("!ZivoMcqCoach.state().open && !document.body.classList.contains('mcq-chat-open')", 4000);
    await ev("document.getElementById('prepRoomMain').scrollTop = 0; true");
    await ev("document.getElementById('prepOpt-0').click()");
    await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 7000);
    const mobileFb = await ev("(() => { const r = document.getElementById('prepNextBtn').getBoundingClientRect(); return { h: Math.round(r.height), bottom: Math.round(r.bottom), ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth }; })()");
    check('Mobile 390px: standalone header/footer fit, exam grid stacks to one column, the room fits without horizontal overflow, the topbar Ask control replaces any overlapping pill, options are at least 44px tall and Next is reachable',
      mobileHome.sw <= mobileHome.iw + 1 && mobileHome.cols === 1 && mobileHome.exams >= 12 && mobileHome.topShown !== 'none' && mobileHome.footShown !== 'none' &&
      mobileRoom && mobileInfo.sw <= mobileInfo.iw + 1 && mobileInfo.roomSw <= mobileInfo.iw + 1 &&
      mobileInfo.opts.length === 4 && mobileInfo.opts.every(o => o.w > 200 && o.h >= 44 && o.left >= 0 && o.right <= mobileInfo.iw + 1) &&
      mobileInfo.endH >= 36 && mobileInfo.endTop >= 0 && mobileInfo.ask !== 'none' && mobileInfo.launcher === 'none' &&
      mobileFb.h >= 44 && mobileFb.bottom <= mobileFb.ih + 2 && mobileFb.sw <= mobileFb.iw + 1,
      JSON.stringify({ mobileHome, mobileRoom, mobileInfo, mobileFb }));
    await shot('10_mcq_mobile_feedback');
    const themeRoom = await ev(`(() => {
      const pick = (sel) => document.querySelector(sel);
      const cs = (sel) => { const el = pick(sel); return el ? getComputedStyle(el) : null; };
      const px = (v) => parseFloat(v) || 0;
      const room = cs('#prepRoom');
      const qcard = cs('.prep-qcard');
      const opt = cs('.prep-opt');
      const fb = cs('.prep-feedback');
      const next = cs('#prepNextBtn');
      const topbar = cs('.prep-room-top');
      return {
        roomBg: room && room.backgroundColor, roomFont: room && room.fontFamily,
        qcardBg: qcard && qcard.backgroundColor, qcardRadius: qcard && px(qcard.borderTopLeftRadius), qcardShadow: qcard && qcard.boxShadow,
        optRadius: opt && px(opt.borderTopLeftRadius), optMinH: opt && px(opt.minHeight),
        fbRadius: fb && px(fb.borderTopLeftRadius), fbBg: fb && fb.backgroundColor,
        nextRadius: next && px(next.borderTopLeftRadius), nextBg: next && next.backgroundColor,
        topBlur: topbar && (topbar.backdropFilter || topbar.webkitBackdropFilter),
        sw: document.documentElement.scrollWidth, iw: window.innerWidth
      };
    })()`);
    check('Studio theme: soft grey canvas, rounded white panels, clay feature cards, glass chrome and pill controls render on both the shelf and the quiz room without thick card top stripes or overflow',
      themeHome.bodyBg === 'rgb(243, 243, 243)' && /Inter|SF Pro|system-ui|-apple-system/.test(themeHome.font || '') &&
      themeHome.mastBg === 'rgb(255, 255, 255)' && themeHome.mastRadius >= 24 && themeHome.mastShadow !== 'none' &&
      /gradient/.test(themeHome.shelfBg || '') && themeHome.shelfRadius >= 20 &&
      themeHome.quickRadius >= 18 && themeHome.examRadius >= 20 &&
      themeHome.examStripe && themeHome.examStripe.content === 'none' &&
      /blur/.test(themeHome.topBlur || '') && themeHome.footBg === 'rgb(22, 21, 15)' && themeHome.footRadius >= 20 &&
      themeHome.sw <= themeHome.iw + 1 &&
      themeRoom.roomBg === 'rgb(243, 243, 243)' && /Inter|SF Pro|system-ui|-apple-system/.test(themeRoom.roomFont || '') &&
      themeRoom.qcardBg === 'rgb(255, 255, 255)' && themeRoom.qcardRadius >= 22 && themeRoom.qcardShadow !== 'none' &&
      themeRoom.optRadius >= 12 && themeRoom.optMinH >= 44 && themeRoom.fbRadius >= 14 && themeRoom.nextRadius >= 20 &&
      /blur/.test(themeRoom.topBlur || '') && themeRoom.sw <= themeRoom.iw + 1,
      JSON.stringify({ themeHome, themeRoom }));
    await ev("document.getElementById('prepEndBtn').click(); true");
    await waitFor("!!document.getElementById('prepSummary')", 7000);
    await ev("document.getElementById('prepDoneBtn').click()");
    await waitFor("!ZivoPrep.state().roomOpen", 6000);
    // ── 13. Responsive spot checks: breakpoint switching, footer rail, 320px phone, landscape phone, 280px ──
    db(`
import os
os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db, tenant
tenant.activate('public', None)
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
print('responsive reset')
`.trim());
    await ev("try { Object.keys(localStorage).forEach(function(k){ if (k.indexOf('zivo-mcq-coach') === 0) localStorage.removeItem(k); }); } catch (e) {}");
    await c.viewport(1440, 900, false, 1);
    await goto('/mcq/?qa=responsive');
    const respReady = await waitFor("document.readyState === 'complete' && typeof ZivoPrep === 'object' && document.body.dataset.page === 'prepare' && !!document.getElementById('prepHome') && typeof ZivoMcqCoach === 'object'", 10000);
    await pause(350);
    const respBp0 = await ev(`(() => {
      const c = document.getElementById('mcqCoach');
      const r = c.getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, pos: getComputedStyle(c).position,
        top: Math.round(r.top), bottom: Math.round(r.bottom), ih: window.innerHeight,
        stored: localStorage.getItem('zivo-mcq-coach'), sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    })()`);
    await c.viewport(1024, 768, false, 1);
    await pause(350);
    const respBpNarrow = await ev(`({
      open: ZivoMcqCoach.state().open, coach: getComputedStyle(document.getElementById('mcqCoach')).display,
      launcher: getComputedStyle(document.getElementById('coachLauncher')).display,
      stored: localStorage.getItem('zivo-mcq-coach'), sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
    })`);
    await c.viewport(1440, 900, false, 1);
    await pause(350);
    const respBpWide = await ev(`({
      open: ZivoMcqCoach.state().open, coach: getComputedStyle(document.getElementById('mcqCoach')).display,
      launcher: getComputedStyle(document.getElementById('coachLauncher')).display,
      stored: localStorage.getItem('zivo-mcq-coach'), sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
    })`);
    await ev("window.scrollTo(0, document.documentElement.scrollHeight)");
    await pause(320);
    const respFooter = await ev(`(() => {
      const cr = document.getElementById('mcqCoach').getBoundingClientRect();
      const hr = document.querySelector('.coach-head').getBoundingClientRect();
      const ftr = document.querySelector('.mcq-foot-in').getBoundingClientRect();
      const mainR = document.getElementById('mcqMain').getBoundingClientRect().right;
      return {
        coachT: Math.round(cr.top), coachB: Math.round(cr.bottom), ih: window.innerHeight,
        headT: Math.round(hr.top), footInnerR: Math.round(ftr.right), mainR: Math.round(mainR),
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    })()`);
    check('Responsive width: with no stored preference, crossing 1100px collapses the Ask Zivo rail to the pill and restores it when widened again; at the page footer the rail stays fixed to the viewport with its header visible while footer content stays in the main column',
      respReady && respBp0.open && respBp0.pos === 'fixed' && respBp0.top === 64 && respBp0.bottom === respBp0.ih && respBp0.stored === null &&
      !respBpNarrow.open && respBpNarrow.coach === 'none' && respBpNarrow.launcher !== 'none' && respBpNarrow.stored === null && respBpNarrow.sw <= respBpNarrow.cw + 1 &&
      respBpWide.open && respBpWide.coach === 'flex' && respBpWide.launcher === 'none' && respBpWide.stored === null && respBpWide.sw <= respBpWide.cw + 1 &&
      respFooter.coachT === 64 && respFooter.coachB === respFooter.ih && respFooter.headT === 64 &&
      respFooter.footInnerR <= respFooter.mainR + 1 && respFooter.sw <= respFooter.cw + 1,
      JSON.stringify({ respReady, respBp0, respBpNarrow, respBpWide, respFooter }));
    await ev("window.scrollTo(0, 0)");
    await pause(180);

    // 320px phone: shelf launcher, full-width overlay, room topbar and stacked question head.
    await c.viewport(320, 568, true, 2);
    await pause(420);
    const respShelf320 = await ev(`(() => {
      const c = document.getElementById('mcqCoach');
      const l = document.getElementById('coachLauncher');
      const lr = l.getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, coach: getComputedStyle(c).display, launcher: getComputedStyle(l).display,
        lr: { l: Math.round(lr.left), r: Math.round(lr.right), t: Math.round(lr.top), b: Math.round(lr.bottom), h: Math.round(lr.height) },
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, iw: window.innerWidth,
        stored: localStorage.getItem('zivo-mcq-coach'), exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length
      };
    })()`);
    await ev("document.getElementById('coachLauncher').click()");
    await pause(320);
    const respOverlay320 = await ev(`(() => {
      const coach = document.getElementById('mcqCoach');
      const cr = coach.getBoundingClientRect();
      const comp = coach.querySelector('.coach-compose').getBoundingClientRect();
      const send = document.getElementById('coachSendBtn').getBoundingClientRect();
      const inp = document.getElementById('coachInput');
      return {
        open: ZivoMcqCoach.state().open, display: getComputedStyle(coach).display,
        cr: { l: Math.round(cr.left), r: Math.round(cr.right), t: Math.round(cr.top), b: Math.round(cr.bottom), w: Math.round(cr.width) },
        compL: Math.round(comp.left), compR: Math.round(comp.right), sendR: Math.round(send.right), compMid: Math.round(comp.left + comp.width / 2),
        scrim: getComputedStyle(document.getElementById('coachScrim')).display, font: parseFloat(getComputedStyle(inp).fontSize),
        grab: getComputedStyle(document.getElementById('coachGrab')).display, size: getComputedStyle(document.getElementById('coachSizeBtn')).display,
        overflow: getComputedStyle(document.body).overflow, sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, ih: window.innerHeight
      };
    })()`);
    check('Responsive 320px shelf: the rail auto-collapses to one floating Ask Zivo pill inside the viewport, and opening it shows a rounded popup sheet that leaves the shelf visible above, with a symmetric composer, 16px input and the send control on the right',
      respShelf320.open === false && respShelf320.coach === 'none' && respShelf320.launcher !== 'none' &&
      respShelf320.lr.l >= 0 && respShelf320.lr.r <= respShelf320.iw && respShelf320.lr.b <= 568 && respShelf320.lr.h >= 44 &&
      respShelf320.sw <= respShelf320.cw + 1 && respShelf320.stored === null && respShelf320.exams >= 12 &&
      respOverlay320.open && respOverlay320.display === 'flex' && respOverlay320.cr.l === 8 && respOverlay320.cr.r === 312 &&
      respOverlay320.cr.w === 304 && respOverlay320.cr.t >= 140 && respOverlay320.cr.b <= respOverlay320.ih - 4 &&
      respOverlay320.scrim === 'block' && respOverlay320.grab === 'flex' && respOverlay320.size === 'flex' &&
      respOverlay320.compL === 18 && respOverlay320.cr.r - respOverlay320.compR === 10 && respOverlay320.sendR > respOverlay320.compMid &&
      respOverlay320.font >= 16 && respOverlay320.overflow === 'hidden' && respOverlay320.sw <= respOverlay320.cw + 1,
      JSON.stringify({ respShelf320, respOverlay320 }));
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(240);

    await waitFor("!!document.getElementById('prepMixedBtn')", 5000);
    await ev("document.getElementById('prepMixedBtn').click()");
    const respRoomReady = await waitFor("ZivoPrep.state().roomOpen && !document.getElementById('prepRoom').hidden && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length >= 4", 12000);
    await pause(350);
    const respRoom320 = await ev(`(() => {
      const cw = document.documentElement.clientWidth;
      const room = document.getElementById('prepRoom');
      const chip = room.querySelector('.prep-chip');
      const brand = room.querySelector('.prep-room-brand');
      const ask = document.getElementById('prepAskBtn');
      const end = document.getElementById('prepEndBtn');
      const ar = ask.getBoundingClientRect();
      const er = end.getBoundingClientRect();
      const qhead = room.querySelector('.prep-qhead');
      const ql = room.querySelector('.prep-qhead-left').getBoundingClientRect();
      const qa = room.querySelector('.prep-qhead-actions').getBoundingClientRect();
      const qm = room.querySelector('.prep-qmeta');
      const qmr = qm.getBoundingClientRect();
      const opts = [...document.querySelectorAll('#prepOptions .prep-opt')].map(o => {
        const r = o.getBoundingClientRect();
        return { l: Math.round(r.left), r: Math.round(r.right), h: Math.round(r.height) };
      });
      return {
        cw, sw: document.documentElement.scrollWidth, brand: getComputedStyle(brand).display,
        chipW: Math.round(chip.getBoundingClientRect().width), chipOver: chip.scrollWidth > chip.clientWidth + 1,
        askW: Math.round(ar.width), askH: Math.round(ar.height), endH: Math.round(er.height), askDisp: getComputedStyle(ask).display,
        wrap: getComputedStyle(qhead).flexWrap, stacked: ql.bottom <= qa.top + 1,
        qmetaW: Math.round(qmr.width), qmetaOver: qm.scrollWidth > qm.clientWidth + 1,
        optsOk: opts.length === 4 && opts.every(o => o.h >= 44 && o.l >= 0 && o.r <= cw), roomSw: room.scrollWidth
      };
    })()`);
    await ev("document.querySelector('#prepOptions .prep-opt').click()");
    const respFbReady = await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn') && ZivoPrep.state().feedback !== null", 10000);
    await pause(420);
    const respFb320 = await ev(`(() => {
      const n = document.getElementById('prepNextBtn').getBoundingClientRect();
      const main = document.getElementById('prepRoomMain');
      return {
        nextT: Math.round(n.top), nextB: Math.round(n.bottom), nextH: Math.round(n.height), nextW: Math.round(n.width),
        ih: window.innerHeight, sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
        mainOver: main.scrollWidth > main.clientWidth + 1
      };
    })()`);
    check('Responsive 320px room: the 44px topbar Ask Zivo and End controls fit with a full topic chip; the question header stacks with the full topic visible; options fit and after answering Next is pinned on screen without overflow',
      respRoomReady && respRoom320.brand !== 'none' && respRoom320.chipW >= 110 && !respRoom320.chipOver &&
      respRoom320.askW >= 44 && respRoom320.askH >= 44 && respRoom320.endH >= 44 && respRoom320.askDisp !== 'none' &&
      respRoom320.wrap === 'wrap' && respRoom320.stacked && respRoom320.qmetaW > 0 && !respRoom320.qmetaOver &&
      respRoom320.optsOk && respRoom320.sw <= respRoom320.cw + 1 && respRoom320.roomSw <= respRoom320.cw + 1 &&
      respFbReady && respFb320.nextH >= 44 && respFb320.nextW >= 200 && respFb320.nextB <= respFb320.ih + 2 && respFb320.nextT >= 0 &&
      !respFb320.mainOver && respFb320.sw <= respFb320.cw + 1,
      JSON.stringify({ respRoomReady, respRoom320, respFbReady, respFb320 }));
    await shot('18_responsive_320_feedback');

    // 844x390 phone landscape: compact topbar, sticky full-width Next and a right-aligned 430px chat sheet.
    await c.viewport(844, 390, true, 2);
    await pause(420);
    const respFb844 = await ev(`(() => {
      const n = document.getElementById('prepNextBtn').getBoundingClientRect();
      const row = document.querySelector('#prepFeedback .prep-next-row').getBoundingClientRect();
      const meta = document.querySelector('#prepRoom .prep-room-meta');
      return {
        nextB: Math.round(n.bottom), nextW: Math.round(n.width), rowW: Math.round(row.width), rowT: Math.round(row.top),
        ih: window.innerHeight, meta: getComputedStyle(meta).display,
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    })()`);
    await ev("document.getElementById('prepAskBtn').click()");
    await pause(350);
    const respOverlay844 = await ev(`(() => {
      const coach = document.getElementById('mcqCoach');
      const cr = coach.getBoundingClientRect();
      const comp = coach.querySelector('.coach-compose').getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, display: getComputedStyle(coach).display,
        l: Math.round(cr.left), r: Math.round(cr.right), w: Math.round(cr.width), t: Math.round(cr.top), b: Math.round(cr.bottom), ih: window.innerHeight,
        scrim: getComputedStyle(document.getElementById('coachScrim')).display, compR: Math.round(comp.right),
        grab: getComputedStyle(document.getElementById('coachGrab')).display, size: getComputedStyle(document.getElementById('coachSizeBtn')).display,
        radius: parseFloat(getComputedStyle(coach).borderTopLeftRadius),
        ctx: document.getElementById('coachContextText').textContent, tag: document.getElementById('coachContextTag').textContent,
        font: parseFloat(getComputedStyle(document.getElementById('coachInput')).fontSize),
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    })()`);
    check('Responsive 844x390 landscape phone: the answer-notes Next button is a pinned full-width bar inside the viewport, the topbar drops the answered meta line, and Ask Zivo opens a right-docked 430px floating popup card with an 8px rim so the question stays visible on the left',
      respFb844.nextB <= respFb844.ih + 2 && Math.abs(respFb844.nextW - respFb844.rowW) <= 8 && respFb844.meta === 'none' &&
      respFb844.sw <= respFb844.cw + 1 &&
      respOverlay844.open && respOverlay844.display === 'flex' && respOverlay844.w === 430 &&
      respOverlay844.l === respOverlay844.cw - 438 && respOverlay844.r === respOverlay844.cw - 8 &&
      respOverlay844.t === 8 && respOverlay844.b === respOverlay844.ih - 8 && respOverlay844.scrim === 'block' &&
      respOverlay844.grab === 'none' && respOverlay844.size === 'none' && respOverlay844.radius >= 20 &&
      respOverlay844.compR <= respOverlay844.r - 8 && /^Grounded in Q\./.test(respOverlay844.ctx || '') && /^(Correct|Review)$/.test(respOverlay844.tag || '') &&
      respOverlay844.font >= 16 && respOverlay844.sw <= respOverlay844.cw + 1,
      JSON.stringify({ respFb844, respOverlay844 }));
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(260);

    // 280px ultra-narrow phone: brand yields to the topic chip, the topic stays whole and the chat remains full width.
    await c.viewport(280, 653, true, 2);
    await pause(420);
    const respRoom280 = await ev(`(() => {
      const cw = document.documentElement.clientWidth;
      const room = document.getElementById('prepRoom');
      const chip = room.querySelector('.prep-chip');
      const brand = room.querySelector('.prep-room-brand');
      const ask = document.getElementById('prepAskBtn');
      const end = document.getElementById('prepEndBtn');
      const ql = room.querySelector('.prep-qhead-left').getBoundingClientRect();
      const qa = room.querySelector('.prep-qhead-actions').getBoundingClientRect();
      const qm = room.querySelector('.prep-qmeta');
      const n = document.getElementById('prepNextBtn').getBoundingClientRect();
      const main = document.getElementById('prepRoomMain');
      return {
        cw, sw: document.documentElement.scrollWidth, brand: getComputedStyle(brand).display,
        chipW: Math.round(chip.getBoundingClientRect().width), chipOver: chip.scrollWidth > chip.clientWidth + 1,
        askH: Math.round(ask.getBoundingClientRect().height), endH: Math.round(end.getBoundingClientRect().height),
        stacked: ql.bottom <= qa.top + 1, qmetaW: Math.round(qm.getBoundingClientRect().width), qmetaOver: qm.scrollWidth > qm.clientWidth + 1,
        nextB: Math.round(n.bottom), ih: window.innerHeight, nextH: Math.round(n.height),
        mainOver: main.scrollWidth > main.clientWidth + 1, roomSw: room.scrollWidth
      };
    })()`);
    await ev("document.getElementById('prepAskBtn').click()");
    await pause(350);
    const respOverlay280 = await ev(`(() => {
      const coach = document.getElementById('mcqCoach');
      const cr = coach.getBoundingClientRect();
      const comp = coach.querySelector('.coach-compose').getBoundingClientRect();
      const send = document.getElementById('coachSendBtn').getBoundingClientRect();
      return {
        open: ZivoMcqCoach.state().open, display: getComputedStyle(coach).display,
        l: Math.round(cr.left), r: Math.round(cr.right), w: Math.round(cr.width), t: Math.round(cr.top), b: Math.round(cr.bottom), ih: innerHeight,
        compL: Math.round(comp.left), compR: Math.round(comp.right), sendR: Math.round(send.right), compMid: Math.round(comp.left + comp.width / 2),
        font: parseFloat(getComputedStyle(document.getElementById('coachInput')).fontSize),
        ctx: document.getElementById('coachContextText').textContent, tag: document.getElementById('coachContextTag').textContent,
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    })()`);
    check('Responsive 280px phone: the room brand yields so the topic chip stays unclipped, Ask Zivo and End remain 44px controls, the stacked question head keeps the full topic and Next reachable, and the popup sheet stays inside an 8px side rim with symmetric composer margins and the send control on the right',
      respRoom280.brand === 'none' && respRoom280.chipW >= 110 && !respRoom280.chipOver &&
      respRoom280.askH >= 44 && respRoom280.endH >= 44 && respRoom280.stacked && respRoom280.qmetaW > 0 && !respRoom280.qmetaOver &&
      respRoom280.nextB <= respRoom280.ih + 2 && respRoom280.nextH >= 44 && !respRoom280.mainOver &&
      respRoom280.sw <= respRoom280.cw + 1 && respRoom280.roomSw <= respRoom280.cw + 1 &&
      respOverlay280.open && respOverlay280.display === 'flex' && respOverlay280.l === 8 && respOverlay280.r === 272 && respOverlay280.w === 264 &&
      respOverlay280.t >= 150 && respOverlay280.b <= respOverlay280.ih - 4 &&
      respOverlay280.compL === 18 && respOverlay280.r - respOverlay280.compR === 10 && respOverlay280.sendR > respOverlay280.compMid &&
      respOverlay280.font >= 16 && /^Grounded in Q\./.test(respOverlay280.ctx || '') && /^(Correct|Review)$/.test(respOverlay280.tag || '') &&
      respOverlay280.sw <= respOverlay280.cw + 1,
      JSON.stringify({ respRoom280, respOverlay280 }));
    await shot('19_responsive_280_room');
    await shot('20_responsive_280_overlay');
    await ev("document.getElementById('coachHideBtn').click()");
    await pause(220);

    await c.viewport(1440, 900, false, 1);
    await pause(250);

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
