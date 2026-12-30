#!/usr/bin/env node
// Zivo MCQ Machine (Prep) browser E2E: Today hook, chooser, search, endless room,
// instant feedback, keyboard, report sheet, resume across reload, summary/continue,
// exhaustion choice card, mobile fit and flat-UI audit.
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8791';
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
import json, os, uuid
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

const PREVIEW_CLEANUP = `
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
  let ok = true;
  try {
    const goto = async (url) => {
      await send('Page.navigate', { url: c.APP + url });
      const ready = await c.waitReady();
      await sleep(500);
      return ready;
    };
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

    // ── 0. Today CTA entry ────────────────────────────────────────────────
    await goto('/?page=today&qa=prep0');
    ok = await waitFor("document.body.dataset.page === 'today' && !!document.getElementById('todayStartSessionBtn')", 9000) && ok;
    await sleep(900);
    const todayInfo = await ev("({ label: (document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent, page: document.body.dataset.page, prep: typeof window.ZivoPrep })");
    check('Today page shows the MCQ prep primary button (Start MCQs) and ZivoPrep is loaded',
      ok && todayInfo.page === 'today' && todayInfo.prep === 'object' && /Start MCQs/.test(todayInfo.label), JSON.stringify(todayInfo));
    await ev("document.getElementById('todayStartSessionBtn').click()");
    const entered = await waitFor("document.body.dataset.page === 'prepare' && !!document.getElementById('prepHome') && !!document.getElementById('prepExamGrid')", 9000);
    await sleep(400);
    const homeInfo = await ev("({ page: document.body.dataset.page, title: (document.querySelector('#pagePrepare .page-title') || {}).textContent, exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length, quick: document.querySelectorAll('#prepQuickGrid .prep-quick-card').length, subjects: document.querySelectorAll('#prepSubjectRow .prep-subject-chip').length, hasSearch: !!document.getElementById('prepSearchInput'), activeCards: document.querySelectorAll('#prepResumeList .prep-session-card').length })");
    check('Today CTA opens the Prepare chooser with the 12 exam cards, quick actions, subject chips and search (no resume cards yet)',
      entered && homeInfo.page === 'prepare' && /Prepare/.test(homeInfo.title || '') && homeInfo.exams >= 12 && homeInfo.quick === 4 && homeInfo.subjects >= 8 && homeInfo.hasSearch && homeInfo.activeCards === 0, JSON.stringify(homeInfo) + ' entered=' + entered);
    await shot('01_prepare_home');

    // Exam card -> exam view -> topic start.
    await ev("document.getElementById('prepExamView-upsc-cse-prelims').click()");
    const examShown = await waitFor("!!document.getElementById('prepExamView') && document.querySelectorAll('#prepExamView .prep-topic-row').length > 0 && !!document.getElementById('prepExamFullStart') && !!document.getElementById('prepBackBtn')", 8000);
    const examInfo = await ev("({ title: (document.querySelector('#prepExamView h2') || {}).textContent, subjects: document.querySelectorAll('#prepExamView .prep-subject-block').length, topics: document.querySelectorAll('#prepExamView .prep-topic-row').length, hasFR: /Fundamental Rights/.test(document.getElementById('prepExamView').textContent), full: !!document.getElementById('prepExamFullStart') })");
    check('Exam card View opens the exam page with subject blocks, topic rows and a Start full exam action',
      examShown && examInfo.subjects >= 5 && examInfo.topics >= 7 && examInfo.hasFR && examInfo.full && /UPSC/.test(examInfo.title || ''), JSON.stringify({ examShown, examInfo }));
    await ev("document.getElementById('prepBackBtn').click()");
    const backHome = await waitFor("!!document.getElementById('prepExamGrid') && !document.getElementById('prepExamView')", 5000);
    check('Back returns from the exam page to the Prepare chooser', backHome, JSON.stringify(await ev("({ page: document.body.dataset.page, grid: !!document.getElementById('prepExamGrid') })")));

    // ── 1. Search + start a topic session with no answer key in payload ───
    await installFetchSpy();
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = 'fundamental'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const searchOk = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && /Fundamental Rights/.test(document.getElementById('prepSearchResults').textContent)", 6000);
    const searchInfo = await ev("({ rows: document.querySelectorAll('#prepSearchResults .prep-result-row').length, kinds: [...document.querySelectorAll('#prepSearchResults .prep-result-row')].map(b => b.dataset.kind + ':' + b.textContent.replace(/\\s+/g, ' ').trim()) })");
    check('Searching "fundamental" shows the Fundamental Rights topic result',
      searchOk && searchInfo.kinds.some(x => /^topic:/.test(x) && /Fundamental Rights/.test(x)), JSON.stringify(searchInfo));
    await ev("(() => { const t = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(b => b.dataset.kind === 'topic' && /Fundamental Rights/.test(b.textContent)); t.click(); return true; })()");
    const room1 = await waitFor("ZivoPrep.state().roomOpen && !document.getElementById('prepRoom').hidden && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length === 4", 10000);
    await sleep(250);
    const roomInfo = await ev(`({
      title: (document.querySelector('#prepTopicChip') || {}).textContent,
      immersive: document.body.classList.contains('prep-immersive'),
      topbar: getComputedStyle(document.querySelector('.topbar')).display,
      sidebar: getComputedStyle(document.getElementById('historySidebar')).display,
      strip: getComputedStyle(document.querySelector('.mobile-page-strip')).display,
      composer: getComputedStyle(document.querySelector('.composer-wrap')).display,
      opts: document.querySelectorAll('#prepOptions .prep-opt').length,
      hasFeedback: !!document.getElementById('prepFeedback'),
      state: ZivoPrep.state()
    })`);
    const startCalls = await ev("window.__prepAjax.filter(x => x.u.indexOf('/api/prep/sessions') >= 0 && x.u.indexOf('/next') < 0 && x.u.indexOf('/answer') < 0).map(x => { let b = {}; try { b = JSON.parse(x.body); } catch (e) {} return { status: x.status, keys: Object.keys(b), qkeys: (b.questions && b.questions[0]) ? Object.keys(b.questions[0]) : [], raw: x.body }; })");
    const startCall = startCalls[startCalls.length - 1] || { raw: '' };
    const leakTerms = ['answer_idx', 'correct_index', 'correct_display_idx', 'explanation', 'source_ref', 'takeaway'];
    const startLeak = leakTerms.some(t => startCall.raw.indexOf('"' + t + '"') >= 0 || startCall.raw.indexOf(t) >= 0);
    check('Starting a topic opens the immersive room: topbar/sidebar/strip/composer hidden, 4 options, no feedback and no answer key in the start payload',
      room1 && roomInfo.immersive && roomInfo.topbar === 'none' && roomInfo.sidebar === 'none' && roomInfo.strip === 'none' && roomInfo.composer === 'none' && roomInfo.opts === 4 && !roomInfo.hasFeedback && roomInfo.title === 'Fundamental Rights' && roomInfo.state.feedback === null && startCall.status === 200 && startCall.qkeys.length > 0 && !startLeak,
      JSON.stringify({ room1, roomInfo, startCall: { status: startCall.status, keys: startCall.keys, qkeys: startCall.qkeys, leak: startLeak } }));
    await shot('02_room_question');
    const stem0 = await ev("document.getElementById('prepStem').textContent");

    // ── 2. Select an option -> inline verdict + explanation ───────────────
    await ev("document.getElementById('prepOpt-0').click()");
    const fb1 = await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 8000);
    await sleep(200);
    const fbInfo = await ev(`(() => {
      const st = ZivoPrep.state();
      const correctEls = document.querySelectorAll('#prepOptions .prep-opt.is-correct');
      const wrongEls = document.querySelectorAll('#prepOptions .prep-opt.is-wrong');
      const marks = [...document.querySelectorAll('#prepOptions .prep-opt-mark')].map(m => m.textContent);
      return {
        st, correctCount: correctEls.length, wrongCount: wrongEls.length, marks,
        result: (document.querySelector('.prep-feedback-result') || {}).textContent,
        core: (document.querySelector('.prep-feedback-core') || {}).textContent,
        notes: document.querySelectorAll('.prep-feedback-notes li').length,
        takeaway: (document.querySelector('.prep-takeaway') || {}).textContent,
        citation: (document.querySelector('.prep-citation') || {}).textContent,
        nextLabel: (document.getElementById('prepNextBtn') || {}).textContent,
        disabled: [...document.querySelectorAll('#prepOptions .prep-opt')].every(b => b.disabled),
        selectedRemoved: document.querySelectorAll('#prepOptions .prep-opt.is-selected').length === 0,
        checkingGone: !document.getElementById('prepChecking'),
        focus: document.activeElement && document.activeElement.id
      };
    })()`);
    const answerCalls = await ev("window.__prepAjax.filter(x => /\\/answer$/.test(x.u)).map(x => { let b = {}; try { b = JSON.parse(x.body); } catch (e) {} return b; })");
    const answerCall = answerCalls[answerCalls.length - 1] || {};
    const fbExpectedText = fbInfo.st.feedback.correct ? '✓ Correct' : '✗ Not quite';
    check('Selecting an option immediately shows verdict, correct option, option notes, takeaway and citation inline; options lock and Next appears',
      fb1 && fbInfo.st.feedback && fbInfo.correctCount === 1 && (fbInfo.st.feedback.correct ? fbInfo.wrongCount === 0 : fbInfo.wrongCount === 1) &&
      fbInfo.marks.filter(m => /Correct answer/.test(m)).length === 1 &&
      (fbInfo.st.feedback.correct ? true : fbInfo.marks.filter(m => /Your answer/.test(m)).length === 1) &&
      (fbInfo.result || '').indexOf(fbExpectedText) === 0 && !!fbInfo.core && fbInfo.notes === 4 && /Takeaway/.test(fbInfo.takeaway || '') &&
      /^Source: /.test(fbInfo.citation || '') && fbInfo.nextLabel === 'Next question →' && fbInfo.disabled && fbInfo.selectedRemoved && fbInfo.checkingGone &&
      answerCall.ok === true && answerCall.correct === fbInfo.st.feedback.correct && Array.isArray((answerCall.explanation || {}).option_notes) && answerCall.explanation.option_notes.length === 4,
      JSON.stringify({ fb1, fbInfo, answerCall: { ok: answerCall.ok, correct: answerCall.correct, hasExplanation: !!answerCall.explanation } }));
    await shot('03_feedback');

    // ── 3. Next via Enter + answer with keyboard 2 ────────────────────────
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))");
    const nextQ = await waitFor("!document.getElementById('prepFeedback') && !!document.getElementById('prepStem') && document.getElementById('prepStem').textContent !== " + JSON.stringify(stem0) + " && ZivoPrep.state().feedback === null", 7000);
    await sleep(150);
    const stem1 = await ev("document.getElementById('prepStem').textContent");
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: '2', bubbles: true }))");
    const fb2 = await waitFor("!!document.getElementById('prepFeedback') && ZivoPrep.state().feedback !== null", 7000);
    const kbInfo = await ev("({ chosen: ZivoPrep.state().feedback.chosen_index, correct: ZivoPrep.state().feedback.correct, next: !!document.getElementById('prepNextBtn'), queue: ZivoPrep.state().queueLength })");
    check('Enter advances to the next unseen question and keyboard "2" answers the second option with instant feedback',
      nextQ && !!stem1 && stem1 !== stem0 && fb2 && kbInfo.chosen === 1 && typeof kbInfo.correct === 'boolean' && kbInfo.next, JSON.stringify({ nextQ, stemChanged: stem1 !== stem0, kbInfo }));

    // ── 4. Report sheet ───────────────────────────────────────────────────
    const reportItem = await ev("ZivoPrep.state().current.item_id");
    await ev("document.getElementById('prepReportBtn').click()");
    const sheetOpen = await waitFor("!document.getElementById('prepReportSheet').hidden && document.querySelectorAll('#prepReportReasons .prep-report-reason').length >= 8", 4000);
    const sheetInfo = await ev("({ reasons: document.querySelectorAll('#prepReportReasons .prep-report-reason').length, sendDisabled: document.getElementById('prepReportSend').disabled, label: document.getElementById('prepReportSheet').querySelector('h3').textContent })");
    await ev("document.querySelector('#prepReportReasons .prep-report-reason[data-reason=\"unclear\"]').click()");
    await sleep(80);
    const picked = await ev("({ checked: document.querySelector('#prepReportReasons .prep-report-reason[data-reason=\"unclear\"]').getAttribute('aria-checked'), sendDisabled: document.getElementById('prepReportSend').disabled })");
    await ev("document.getElementById('prepReportNote').value = 'browser qa note';");
    await ev("document.getElementById('prepReportSend').click()");
    const reported = await waitFor("document.getElementById('prepReportSheet').hidden && document.getElementById('prepReportBtn').textContent === 'Reported' && ZivoPrep.state().reportedCount === 1", 7000);
    const reportInfo = await ev("({ reportBtn: document.getElementById('prepReportBtn').textContent, disabled: document.getElementById('prepReportBtn').disabled, thanks: !!document.querySelector('.prep-report-thanks'), state: ZivoPrep.state(), ajax: window.__prepAjax.filter(x => /\\/report$/.test(x.u)).map(x => x.status) })");
    const reportAjaxLast = await ev("(() => { const a = window.__prepAjax.filter(x => /\\/report$/.test(x.u)); if (!a.length) return {}; try { return JSON.parse(a[a.length - 1].body); } catch (e) { return {}; } })()");
    check('Report issue opens the bottom sheet (9 reasons), Send enables after choosing a reason, sends and confirms inline without leaving the room',
      sheetOpen && sheetInfo.reasons === 9 && sheetInfo.sendDisabled && picked.checked === 'true' && picked.sendDisabled === false && reported && reportInfo.reportBtn === 'Reported' && reportInfo.disabled && reportInfo.thanks && reportInfo.state.reportOpen === false && reportAjaxLast.ok === true && Number(reportAjaxLast.report_id) > 0,
      JSON.stringify({ sheetOpen, sheetInfo, picked, reported, reportInfo, reportAjaxLast }));
    await shot('04_reported');
    check('Report was sent for the current question', Number(reportItem) > 0 && reportAjaxLast.ok === true, JSON.stringify({ reportItem, reportAjaxLast }));

    // ── 5. Close room via topic chip (keeps session active) + reload/resume ──
    await ev("document.getElementById('prepTopicChip').click()");
    const closed = await waitFor("!ZivoPrep.state().roomOpen && document.getElementById('prepRoom').hidden && !document.body.classList.contains('prep-immersive')", 5000);
    const resumeShown = await waitFor("!!document.getElementById('prepResumeList') && document.querySelectorAll('#prepResumeList .prep-session-card').length >= 1", 7000);
    const resumeInfo = await ev("({ cards: [...document.querySelectorAll('#prepResumeList .prep-session-card')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), state: ZivoPrep.state() })");
    check('Leaving the room via the topic chip closes it cleanly and shows a Continue card with 2 answered',
      closed && resumeShown && resumeInfo.cards.some(t => /Fundamental Rights/.test(t) && /2 answered/.test(t)), JSON.stringify({ closed, resumeShown, resumeInfo }));
    await goto('/?page=prepare&qa=prep_resume');
    const afterReload = await waitFor("document.body.dataset.page === 'prepare' && !!document.getElementById('prepResumeList') && document.querySelectorAll('#prepResumeList .prep-session-card').length >= 1", 10000);
    const resumeMeta = await ev("({ cards: [...document.querySelectorAll('#prepResumeList .prep-session-card')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), hasContinue: !!document.querySelector('#prepResumeList .prep-session-card button') })");
    check('After a full page reload the active session is still there as a resume card with 2 answered',
      afterReload && resumeMeta.hasContinue && resumeMeta.cards.some(t => /2 answered/.test(t)), JSON.stringify({ afterReload, resumeMeta }));
    await ev("document.querySelector('#prepResumeList .prep-session-card button').click()");
    const resumed = await waitFor("ZivoPrep.state().roomOpen && !document.getElementById('prepRoom').hidden && !!document.getElementById('prepStem') && ZivoPrep.state().session && ZivoPrep.state().session.answered === 2", 9000);
    const resumedInfo = await ev("({ st: ZivoPrep.state(), stem: (document.getElementById('prepStem') || {}).textContent, chip: (document.getElementById('prepTopicChip') || {}).textContent, feedback: !!document.getElementById('prepFeedback'), meta: (document.getElementById('prepRoomMeta') || {}).textContent, stemCount: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Continue resumes the exact session at the next unanswered question with the 2 answered count preserved and no stale feedback',
      resumed && resumedInfo.st.session.answered === 2 && resumedInfo.st.session.title === 'Fundamental Rights' && !!resumedInfo.stem && !resumedInfo.feedback && resumedInfo.meta === '2 answered' && resumedInfo.st.queueLength === 4,
      JSON.stringify({ resumed, resumedInfo }));

    // ── 6. Answer one more, End summary, Continue, End -> Done ───────────
    await ev("document.getElementById('prepOpt-1').click()");
    const fb3 = await waitFor("!!document.getElementById('prepFeedback') && ZivoPrep.state().session.answered === 3", 7000);
    await ev("document.getElementById('prepEndBtn').click()");
    const summaryShown = await waitFor("!!document.getElementById('prepSummary') && ZivoPrep.state().summary && ZivoPrep.state().summary.answered === 3", 7000);
    await sleep(200);
    const summaryInfo = await ev("({ st: ZivoPrep.state(), score: (document.querySelector('.prep-summary-score') || {}).textContent, sub: (document.querySelector('.prep-summary-sub') || {}).textContent, topics: [...document.querySelectorAll('.prep-topic-break-row')].map(x => x.textContent.replace(/\\s+/g, ' ').trim()), continueBtn: !!document.getElementById('prepContinueBtn'), doneBtn: !!document.getElementById('prepDoneBtn'), weak: [...document.querySelectorAll('.prep-weak-chip')].map(x => x.textContent), missed: document.querySelectorAll('.prep-missed-row').length, endHidden: document.getElementById('prepEndBtn').style.display === 'none' })");
    check('End opens the summary: 3 answered, score, time, topic breakdown, Continue and Done; End button hidden',
      fb3 && summaryShown && /3 answered/.test(summaryInfo.score || '') && / spent practising/.test(summaryInfo.sub || '') && summaryInfo.topics.length === 1 && /Fundamental Rights/.test(summaryInfo.topics[0]) && summaryInfo.continueBtn && summaryInfo.doneBtn && summaryInfo.endHidden && summaryInfo.st.summary.answered === 3,
      JSON.stringify({ fb3, summaryShown, summaryInfo }));
    await shot('05_summary');
    await ev("document.getElementById('prepContinueBtn').click()");
    const contShown = await waitFor("!!document.getElementById('prepStem') && !document.getElementById('prepSummary') && ZivoPrep.state().session.status === 'active' && ZivoPrep.state().summary === null", 7000);
    const contInfo = await ev("({ st: ZivoPrep.state(), endVisible: document.getElementById('prepEndBtn').style.display !== 'none', options: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Continue practising closes the summary and returns to the same active session at an unanswered question',
      contShown && contInfo.st.roomOpen && contInfo.st.session.answered === 3 && contInfo.endVisible && contInfo.options === 4, JSON.stringify({ contShown, contInfo }));
    await ev("document.getElementById('prepEndBtn').click()");
    const summary2 = await waitFor("!!document.getElementById('prepSummary') && ZivoPrep.state().summary && ZivoPrep.state().summary.answered === 3", 7000);
    await ev("document.getElementById('prepDoneBtn').click()");
    const doneClosed = await waitFor("!ZivoPrep.state().roomOpen && document.getElementById('prepRoom').hidden && !!document.getElementById('prepExamGrid') && document.querySelectorAll('#prepResumeList .prep-session-card').length === 0", 8000);
    const doneInfo = await ev("({ st: ZivoPrep.state(), page: document.body.dataset.page, home: !!document.getElementById('prepExamGrid'), resumeCards: document.querySelectorAll('#prepResumeList .prep-session-card').length, immersive: document.body.classList.contains('prep-immersive') })");
    check('Done closes the room, restores the Prepare page and leaves no active resume card for the ended session',
      summary2 && doneClosed && doneInfo.page === 'prepare' && doneInfo.home && !doneInfo.immersive && doneInfo.resumeCards === 0 && doneInfo.st.roomOpen === false,
      JSON.stringify({ summary2, doneClosed, doneInfo }));

    // ── 7. Exhaustion choice card on an empty topic ───────────────────────
    await waitFor("!!document.getElementById('prepSearchInput')", 5000);
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = 'QA Empty Topic'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const emptyRes = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && /QA Empty Topic/.test(document.getElementById('prepSearchResults').textContent)", 6000);
    await ev("(() => { const t = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(b => /QA Empty Topic/.test(b.textContent)); if (t) t.click(); return !!t; })()");
    const exhShown = await waitFor("!!document.getElementById('prepExhausted') && ZivoPrep.state().exhausted === true", 9000);
    await sleep(150);
    const exhInfo = await ev("({ st: ZivoPrep.state(), title: (document.querySelector('.prep-choice-title') || {}).textContent, text: (document.querySelector('.prep-choice-text') || {}).textContent, suggestions: [...document.querySelectorAll('.prep-suggestion')].map(b => b.textContent.replace(/\\s+/g, ' ').trim()), chip: (document.getElementById('prepTopicChip') || {}).textContent })");
    check('A topic with no questions shows the calm exhaustion choice card with relevant suggestions (no silent switch, no dead end)',
      emptyRes && exhShown && /whole shelf for now/.test(exhInfo.title || '') && /being written in the background/.test(exhInfo.text || '') && exhInfo.suggestions.length >= 1 && /Where would you like to go next/.test(exhInfo.text || ''),
      JSON.stringify({ emptyRes, exhShown, exhInfo }));
    await shot('06_exhausted');
    await ev("document.querySelector('.prep-suggestion').click()");
    const afterSuggestion = await waitFor("!!document.getElementById('prepStem') && ZivoPrep.state().current && ZivoPrep.state().exhausted === false", 9000);
    const suggInfo = await ev("({ st: ZivoPrep.state(), chip: (document.getElementById('prepTopicChip') || {}).textContent, options: document.querySelectorAll('#prepOptions .prep-opt').length })");
    check('Choosing a suggested continuation starts an unseen pool and shows a question immediately',
      afterSuggestion && suggInfo.st.roomOpen && suggInfo.options === 4 && !!suggInfo.chip && suggInfo.st.session && suggInfo.st.session.status === 'active',
      JSON.stringify({ afterSuggestion, suggInfo }));

    // ── 8. Shortcut isolation while the room is open ──────────────────────
    const pageBefore = await ev("document.body.dataset.page");
    await ev("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', bubbles: true })); window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', bubbles: true })); window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, bubbles: true }));");
    await sleep(300);
    const shortcutInfo = await ev("({ page: document.body.dataset.page, cmdkHidden: document.getElementById('commandPalette').hidden, roomOpen: ZivoPrep.state().roomOpen })");
    check('Global G-chords and Cmd/Ctrl+K are suppressed while the quiz room is open',
      shortcutInfo.roomOpen === true && shortcutInfo.page === pageBefore && shortcutInfo.cmdkHidden === true, JSON.stringify(shortcutInfo));
    await ev("document.getElementById('prepTopicChip').click()");
    await waitFor("!ZivoPrep.state().roomOpen && !!document.getElementById('prepHome')", 7000);

    // ── 9. Today CTA now offers Continue for the active session ──────────
    await goto('/?page=today&qa=prep_today2');
    const todayContinue = await waitFor("document.body.dataset.page === 'today' && !!document.getElementById('todayStartSessionBtn') && /Continue/.test((document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent)", 9000);
    const today2Info = await ev("({ label: (document.getElementById('todayStartSessionBtn').querySelector('span') || document.getElementById('todayStartSessionBtn')).textContent, page: document.body.dataset.page })");
    check('Returning to Today shows Continue · N answered on the primary button for an active session',
      todayContinue && /Continue(?: · \d+ answered)?/.test(today2Info.label), JSON.stringify(today2Info));
    await ev("document.getElementById('todayStartSessionBtn').click()");
    const todayResume = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem')", 9000);
    check('Today primary button resumes the active session directly in one tap', todayResume, JSON.stringify(await ev("ZivoPrep.state()")));
    await ev("document.getElementById('prepTopicChip').click()");
    await waitFor("!ZivoPrep.state().roomOpen && document.body.dataset.page === 'prepare'", 8000);

    // ── 10. Mobile 390px + flat UI audit ───────────────────────────────────
    await c.viewport(390, 844, true, 2);
    await sleep(300);
    const mobileHome = await ev("({ sw: document.documentElement.scrollWidth, iw: window.innerWidth, exams: document.querySelectorAll('#prepExamGrid .prep-exam-card').length })");
    await waitFor("!!document.getElementById('prepMixedBtn')", 5000);
    await ev("document.getElementById('prepMixedBtn').click()");
    const mobileRoom = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && document.querySelectorAll('#prepOptions .prep-opt').length === 4", 9000);
    await sleep(200);
    const mobileInfo = await ev(`(() => {
      const opts = [...document.querySelectorAll('#prepOptions .prep-opt')].map(b => { const r = b.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), left: Math.round(r.left), right: Math.round(r.right) }; });
      return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, roomSw: document.getElementById('prepRoom').scrollWidth, opts, endH: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().height), endTop: Math.round(document.getElementById('prepEndBtn').getBoundingClientRect().top) };
    })()`);
    await ev("document.getElementById('prepOpt-0').click()");
    await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 7000);
    const mobileFb = await ev("(() => { const r = document.getElementById('prepNextBtn').getBoundingClientRect(); return { h: Math.round(r.height), bottom: Math.round(r.bottom), ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth }; })()");
    check('Mobile 390px: Prepare grid stacks, quiz room fits without horizontal overflow, options are at least 44px tall and Next is reachable',
      mobileHome.sw <= mobileHome.iw + 1 && mobileRoom && mobileInfo.sw <= mobileInfo.iw + 1 && mobileInfo.roomSw <= mobileInfo.iw + 1 &&
      mobileInfo.opts.length === 4 && mobileInfo.opts.every(o => o.w > 200 && o.h >= 44 && o.left >= 0 && o.right <= mobileInfo.iw + 1) &&
      mobileInfo.endH >= 36 && mobileInfo.endTop >= 0 && mobileFb.h >= 44 && mobileFb.bottom <= mobileFb.ih + 2 && mobileFb.sw <= mobileFb.iw + 1,
      JSON.stringify({ mobileHome, mobileRoom, mobileInfo, mobileFb }));
    await shot('07_mobile_feedback');
    // Flat UI audit on our visible prep surfaces.
    const flat = await ev(`(() => {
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
      document.querySelectorAll('#pagePrepare *, #prepRoom *').forEach(el => { checkOne(el); });
      return bad.slice(0, 10);
    })()`);
    check('Flat UI: no gradients, shadows, blur or filters on any visible Prepare/quiz-room element', Array.isArray(flat) && flat.length === 0, JSON.stringify(flat));
    const mobileEnd = await ev("document.getElementById('prepEndBtn').click(); true");
    await waitFor("!!document.getElementById('prepSummary')", 7000);
    await ev("document.getElementById('prepDoneBtn').click()");
    await waitFor("!ZivoPrep.state().roomOpen", 6000);
    await c.viewport(1440, 900, false, 1);

    const errInfo = { errors: errors.slice(0, 5), consoleErrors: consoleErrors.slice(0, 5), netFail: netFail.slice(0, 8) };
    check('No uncaught page errors, console errors or failed network calls during the whole flow',
      errors.length === 0 && consoleErrors.length === 0 && netFail.length === 0, JSON.stringify(errInfo));
  } catch (e) {
    check('QA script completed without an exception', false, (e && e.stack) || String(e));
  } finally {
    try { await c.close(); } catch (e) {}
    try { db(PREVIEW_CLEANUP); } catch (e) { console.log('cleanup warning', String(e).slice(0, 400)); }
    console.log('\n' + pass + ' passed, ' + fail + ' failed');
    if (fail) { console.log('FAILURES:\n' + failures.join('\n')); process.exit(1); }
  }
})();
