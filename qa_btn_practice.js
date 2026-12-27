#!/usr/bin/env node
// Button-by-button E2E: Practice hub (bank filters/search/select/delete/errors/start exam,
// quiz packs generate mock + tab-steal guard + double-click guard, study plan generate/manual/
// toggle/delete, LMS feeds add/refresh/remove, calendar feed, opt-in timed exams incl. resume,
// timer visibility, modal keyboard guard, failed auto-submit retry, expired-response adoption,
// active answer hiding, Anki export links/formats).
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
const APP = 'http://127.0.0.1:8791';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 6000))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1400) : '')); } }
function db(script) {
  const r = spawnSync(PY, ['-c', script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 40000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 800));
  return r.stdout.trim();
}
const seed = JSON.parse(db("exec(open('qa_seed_buttons.py').read())").split('\n').pop());

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_practice' });
  const { ev, waitFor, send, shot, errors } = c;
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length === 4", 8000);
  await ev("(() => { if (!window.__route) { window.__route = true; window.__origF = window.fetch; window.__fails = {}; window.__mocks = {}; window.__calls = []; window.__jsonResp = (o, s) => new Response(JSON.stringify(o), { status: s || 200, headers: { 'Content-Type': 'application/json' } }); window.fetch = function (u, o) { const us = String(u), m = ((o && o.method) || 'GET').toUpperCase(); let body = null; try { body = o && typeof o.body === 'string' ? JSON.parse(o.body) : null; } catch (e) {} window.__calls.push({ u: us, m, body }); for (const k of Object.keys(window.__mocks)) { if (us.indexOf(k) === 0) { const f = window.__mocks[k]; if (f && f.method && f.method !== m) continue; return Promise.resolve().then(() => f(us, m, body, o)).then(res => res instanceof Response ? res : (res && typeof res === 'object' && 'obj' in res ? window.__jsonResp(res.obj, res.status) : window.__jsonResp(res))); } } for (const k of Object.keys(window.__fails)) { if (us.indexOf(k) === 0) { const f = window.__fails[k]; if (f && f.method && f.method !== m) continue; if (f.left > 0) { f.left--; return Promise.resolve(window.__jsonResp({ ok: false, error: f.error || 'QA forced failure' }, f.status || 500)); } } } return window.__origF.apply(this, arguments); }; } return true; })()");
  await ev("document.querySelector('.side-nav-item[data-page-link=\"practice\"]').click()");
  const prReady = await waitFor("document.body.dataset.page === 'practice' && document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 5", 8000);
  await sleep(250);
  const tabs = await ev("[...document.querySelectorAll('.pr-tab')].map(t => t.id + ':' + t.textContent.replace(/\\s+/g,' ').trim())");
  const bank0 = await ev("({ rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length, kinds: [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].map(r => r.dataset.bankKind), count: document.getElementById('prBankCount').textContent, startDis: document.getElementById('prBankStart').disabled, chips: [...document.querySelectorAll('#prBody .src-col-chip')].map(c => c.textContent + ':' + c.getAttribute('aria-pressed')) })");
  check('Practice hub opens on the Question bank tab with 5 deduped items and tabs for bank, packs, plan, exams, export; Start is disabled with none selected',
    prReady && tabs.length === 5 && tabs[0].indexOf('prTab-bank:Question bank5') === 0 && tabs[1].indexOf('prTab-packs:Quiz packs') === 0 && tabs[2].indexOf('prTab-plan:Study plan') === 0 && tabs[3].indexOf('prTab-exams:Mock exams') === 0 && tabs[4].indexOf('prTab-export:Anki export') === 0 &&
    bank0.rows === 5 && bank0.kinds.filter(k => k === 'flashcard').length === 2 && bank0.count.includes('Showing 5 of 5') && bank0.startDis === true && bank0.chips.join('|') === 'All kinds:true|Quizzes:false|Flashcards:false', JSON.stringify({ tabs, bank0 }));

  // ── Bank filters + search + delete + error banner ────────────────────
  await ev("[...document.querySelectorAll('#prBody .src-col-chip')].find(c => c.dataset.bankKind === 'quiz').click()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 3 && [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].every(r => r.dataset.bankKind === 'quiz')", 6000);
  await sleep(200);
  await ev("[...document.querySelectorAll('#prBody .src-col-chip')].find(c => c.dataset.bankKind === 'flashcard').click()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 2 && [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].every(r => r.dataset.bankKind === 'flashcard')", 6000);
  await sleep(200);
  await ev("[...document.querySelectorAll('#prBody .src-col-chip')].find(c => c.dataset.bankKind === 'all').click()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 5", 6000); await sleep(250);
  const filt = await ev("({ rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length, chips: [...document.querySelectorAll('#prBody .src-col-chip')].map(c => c.textContent + ':' + c.getAttribute('aria-pressed')) })");
  // search
  await ev("(() => { const s = document.getElementById('prBankSearch'); s.focus(); s.value = 'ice float'; s.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const searchOk = await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 2 && document.querySelectorAll('#prBody .pr-bank-q').length === 2 && document.getElementById('prBankCount').textContent.indexOf('Showing 2') === 0", 6000);
  await sleep(200);
  const s1 = await ev("({ prompts: [...document.querySelectorAll('#prBody .pr-bank-q')].map(p => p.textContent), focus: document.activeElement && document.activeElement.id, val: document.getElementById('prBankSearch').value, count: document.getElementById('prBankCount').textContent })");
  await ev("(() => { const s = document.getElementById('prBankSearch'); s.value = 'zzznotfound'; s.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const noMatchOk = await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 0 && /No questions match/.test(document.getElementById('prBody').textContent) && !![...document.querySelectorAll('#prBody .pg-btn')].find(b => /Clear filters/.test(b.textContent))", 6000);
  await ev("[...document.querySelectorAll('#prBody .pg-btn')].find(b => /Clear filters/.test(b.textContent)).click()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 5 && document.getElementById('prBankSearch').value === ''", 6000); await sleep(250);
  // select 1 row and start
  await ev("document.querySelector('#prBody .pr-row[data-bank-id] .pr-bank-check').click()"); await sleep(150);
  const sel1 = await ev("({ label: document.querySelector('#prBankStart span').textContent, dis: document.getElementById('prBankStart').disabled, checks: [...document.querySelectorAll('#prBody .pr-bank-check')].map(c => c.checked) })");
  await ev("document.getElementById('prBankStart').click()");
  const examFromBank = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && !ZivoExam.state().loading && document.querySelectorAll('#examBody .exam-dot').length >= 1", 8000);
  await sleep(250);
  const bankExam = await ev("({ state: ZivoExam.state(), title: document.getElementById('examTitle').textContent, sub: document.getElementById('examSub').textContent, timerHidden: document.getElementById('examTimer').hidden, timer: document.getElementById('examTimer').textContent })");
  // active exam hides answer key
  const activeApi = await ev("(async () => { const id = ZivoExam.state().id; const d = await window.__origF('/api/exams/' + id).then(r => r.json()); const it = d.exam.items[0]; return { status: d.exam.status, keys: Object.keys(it), hasAnswer: 'answer' in it, hasExpl: 'explanation' in it, hasCorrect: 'is_correct' in it }; })()");
  await ev("document.getElementById('examClose').click()"); await sleep(500);
  // delete a flashcard row (first flashcard) with two clicks
  const delBefore = await ev("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length");
  await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].find(r => r.dataset.bankKind === 'flashcard'); row.querySelector('.pr-row-side .is-danger').click(); })()"); await sleep(180);
  const delQ = await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].find(r => r.dataset.bankKind === 'flashcard'); const b = row.querySelector('.pr-row-side .is-danger'); return { text: (b.querySelector('span')||b).textContent, cls: b.className }; })()");
  await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row[data-bank-id]')].find(r => r.dataset.bankKind === 'flashcard'); row.querySelector('.pr-row-side .is-danger').click(); })()");
  const delDone = await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 4", 6000);
  await sleep(200);
  const delAfter = await ev("({ rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length, checks: document.querySelectorAll('#prBody .pr-bank-check').length })");
  // stale error banner: fail next /api/banks call, click filter
  await ev("window.__fails['/api/banks'] = { left: 1, status: 500, error: 'Question bank offline QA' }; [...document.querySelectorAll('#prBody .src-col-chip')].find(c => c.dataset.bankKind === 'quiz').click()");
  const staleErrOk = await waitFor("!!document.querySelector('#prBody .pg-error') && /Question bank offline QA/.test(document.getElementById('prBody').textContent)", 6000);
  await sleep(200);
  const staleErr = await ev("({ err: (document.querySelector('#prBody .pg-error')||{}).textContent, rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length })");
  await ev("(() => { const b = [...document.querySelectorAll('#prBody .pg-error .pg-btn')].find(x => /Try again/.test(x.textContent)); if (b) b.click(); })()");
  const recoveredOk = await waitFor("!document.querySelector('#prBody .pg-error') && document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 3", 6000);
  await ev("[...document.querySelectorAll('#prBody .src-col-chip')].find(c => c.dataset.bankKind === 'all').click()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 4", 6000); await sleep(200);
  check('Bank: kind filters reload rows; search debounces with focus kept; no-match shows Clear filters; selecting a quiz enables Start and opens a timed bank exam with answer keys hidden; delete asks twice; a failed reload shows an error banner above stale rows and Try again recovers',
    filt.rows === 5 && filt.chips.join('|') === 'All kinds:true|Quizzes:false|Flashcards:false' && searchOk && s1.prompts.every(p => /ice float/i.test(p)) && s1.focus === 'prBankSearch' && s1.val === 'ice float' && s1.count.indexOf('Showing 2') === 0 && noMatchOk &&
    sel1.label === 'Start practice exam (1 selected)' && sel1.dis === false && sel1.checks[0] === true && sel1.checks.filter(Boolean).length === 1 && examFromBank && bankExam.state.status === 'active' && bankExam.title === 'Question bank practice' && /10 minutes/.test(bankExam.sub || '') && !bankExam.timerHidden && /^\d+:\d\d$/.test(bankExam.timer || '') &&
    activeApi.status === 'active' && activeApi.hasAnswer === false && activeApi.hasExpl === false && activeApi.hasCorrect === false &&
    delBefore === 5 && delQ.text === 'Delete?' && delDone && delAfter.rows === 4 && delAfter.checks === 3 && staleErrOk && /Question bank offline QA/.test(staleErr.err || '') && staleErr.rows === 4 && recoveredOk,
    JSON.stringify({ filt, searchOk, s1, noMatchOk, sel1, examFromBank, bankExam, activeApi, delBefore, delQ, delDone, delAfter, staleErrOk, staleErr, recoveredOk }));

  // ── Packs tab ────────────────────────────────────────────────────────
  await ev("document.getElementById('prTab-packs').click()");
  const packsOk = await waitFor("!!document.getElementById('prMcqRoot') && !!document.getElementById('prSavedPacksSection') && document.querySelectorAll('#mcqSourceDocs .mcq-doc-row').length >= 4 && /Seeded cells pack/.test(document.getElementById('prSavedPacksSection').textContent)", 7000);
  await sleep(250);
  const pk0 = await ev("({ docs: [...document.querySelectorAll('#mcqSourceDocs .mcq-doc-name')].map(o => o.textContent), groups: [...document.querySelectorAll('#prSavedPacksSection .mcq-pack-card')].map(r => r.textContent.replace(/\\s+/g, ' ').trim().slice(0, 110)), phase: document.getElementById('prMcqRoot').dataset.phase })");
  await ev("document.getElementById('mcqAnalyzeBtn').click()"); await sleep(220);
  const pkErr = await ev("({ text: (document.querySelector('#mcqStepHost .pr-status.is-error')||{}).textContent || '', calls: window.__calls.filter(c => c.u === '/api/mcq/analyze').length })");
  // mock analyze + generation with delay; while pending switch to plan tab -> must not steal tab back
  const seedQuizIds = await ev("(async () => { const d = await (await window.__origF('/api/banks?kind=quiz&limit=50')).json(); return d.items.filter(x => x.pack_id).slice(0, 2).map(x => x.id); })()");
  await ev(`(() => {
    window.__mcqReady = false;
    window.__mcqJobBody = null;
    window.__mocks['/api/mcq/analyze'] = function () {
      return { ok: true, sources: [{ document_id: 'text', filename: 'Pasted notes', format: 'md', chars: 64, words: 140, warnings: [], sections: [{ id: 'sec-1', label: 'Pasted notes', words: 140, kind: 'section', ordinal: 1, empty: false }] }], profiles: [{ id: 'custom', label: 'Custom', options_count: 4, words_per_mcq: 140, notes: '' }], estimate: { words: 140, words_per_mcq: 140, estimated_capacity: 1 }, quota: {} };
    };
    window.__mocks['/api/quiz_packs'] = function (u, m) {
      if (m === 'POST') return { ok: false, error: 'Unexpected POST' };
      const packs = [{ id: 1, title: 'Seeded cells pack', topic: 'Cells', status: 'ready', item_count: 2, exam_profile: 'custom', created_at: '2026-12-20T00:00:00Z' }];
      if (window.__mcqReady) packs.unshift({ id: 99, title: 'QA generated pack', topic: 'Cells', status: 'ready', item_count: 2, exam_profile: 'custom', created_at: '2026-12-21T00:00:00Z' });
      return { ok: true, packs: packs, total: packs.length };
    };
    window.__mocks['/api/banks?kind=quiz&pack_id=99'] = function () {
      return { ok: true, total: 2, items: [{ id: ${seedQuizIds[0]} }, { id: ${seedQuizIds[1]} }] };
    };
    window.__mocks['/api/mcq/jobs'] = function (u, m, body) {
      if (m === 'GET' && u.indexOf('/api/mcq/jobs?active=1') === 0) return { ok: true, jobs: [] };
      if (m === 'POST' && u === '/api/mcq/jobs') {
        window.__mcqJobBody = body;
        return new Promise(function (res) { setTimeout(function () { res({ ok: true, job: { id: 'qa' + Date.now().toString(36), status: 'pending', progress: 5, detail: { message: 'Queued for generation', saved: 0, target: 2 } } }); }, 500); });
      }
      if (m === 'GET' && u.indexOf('/api/mcq/jobs/') === 0) {
        if (!window.__mcqReady) return { ok: true, job: { id: 'qa', status: 'running', progress: 40, detail: { message: 'Writing MCQs', saved: 0, target: 2 } }, pack: null };
        return { ok: true, job: { id: 'qa', status: 'ready', progress: 100, result: { requested: 2, saved: 2, duplicates: 0, dropped: 0 }, detail: { message: 'Done', saved: 2, target: 2 } }, pack: { id: 99, title: 'QA generated pack', topic: 'Cells', status: 'ready', item_count: 2 } };
      }
      return { ok: false, error: 'Unexpected jobs call' };
    };
    return true;
  })()`);
  await ev("(() => { const t = document.getElementById('mcqNotes'); t.value = 'Cells are the basic units of life and mitochondria make ATP.'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('mcqAnalyzeBtn').click(); return true; })()");
  const mapReady = await waitFor("!!document.getElementById('mcqMapNext') && !document.getElementById('mcqMapNext').disabled && /Pasted notes/.test(document.getElementById('mcqStepHost').textContent)", 5000);
  await ev("document.getElementById('mcqMapNext').click()");
  const profileReady = await waitFor("!!document.getElementById('mcqProfileNext') && !!document.getElementById('mcqTitle')", 5000);
  await ev("(() => { const t = document.getElementById('mcqTitle'); t.value = 'QA generated pack'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('mcqProfileNext').click(); return true; })()");
  const countReady = await waitFor("!!document.getElementById('mcqStartJob')", 5000);
  await ev("document.getElementById('mcqStartJob').click()"); await sleep(120);
  const pkBusy = await ev("({ btn: (document.querySelector('#mcqStartJob span')||document.querySelector('#mcqStartJob')||{}).textContent || '', dis: (document.getElementById('mcqStartJob')||{}).disabled || false, submitting: !!document.querySelector('#mcqStepHost .pr-status') })");
  await waitFor("!!document.getElementById('mcqJobCard')", 4000);
  await ev("document.getElementById('prTab-plan').click()");
  await waitFor("document.body.dataset.page === 'practice' && !!document.getElementById('prPlanGenerate')", 6000);
  await waitFor("!!window.__mcqJobBody", 3000); await sleep(1300);
  const afterPack = await ev("({ tab: practiceState.tab, pageTab: (document.querySelector('.pr-tab.is-active')||{}).id, jobRunning: ZivoMcqStudio.state().phase === 'progress' && ZivoMcqStudio.state().job && ZivoMcqStudio.state().job.status === 'running', planVisible: !!document.getElementById('prPlanGenerate'), packsVisible: !!document.getElementById('mcqStartJob') || !!document.getElementById('mcqJobCard'), toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("window.__mcqReady = true");
  await sleep(1600);
  await ev("document.getElementById('prTab-packs').click()");
  const lastPackOk = await waitFor("!!document.getElementById('mcqResultCard') && /QA generated pack/.test(document.getElementById('prSavedPacksSection').textContent) && document.querySelectorAll('#prSavedPacksSection .mcq-pack-card').length >= 2", 7000);
  await sleep(250);
  // double-click Practice on the generated saved pack -> only one POST /api/exams
  const examsBefore = await ev("(async () => (await (await window.__origF('/api/exams')).json()).exams.length)()");
  const callsBefore = await ev("window.__calls.filter(c => c.u === '/api/exams' && c.m === 'POST').length");
  await ev("(() => { const row = [...document.querySelectorAll('#prSavedPacksSection .mcq-pack-card')].find(r => /QA generated pack/.test(r.textContent)); const b = [...row.querySelectorAll('.pr-row-side .pg-btn')].find(x => /^Practice$/.test(x.textContent.trim())); b.click(); b.click(); return true; })()");
  const packExamOk = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && !ZivoExam.state().loading && ZivoExam.state().itemCount === 2", 8000);
  await sleep(350);
  const packExam = await ev("({ state: ZivoExam.state(), posts: window.__calls.filter(c => c.u === '/api/exams' && c.m === 'POST').length - " + callsBefore + ", body: window.__mcqJobBody })");
  await ev("document.getElementById('examClose').click()"); await sleep(450);
  const examsAfter = await ev("(async () => (await (await window.__origF('/api/exams')).json()).exams.length)()");
  check('MCQ Studio: shelf docs + saved packs load; empty input is rejected without analyze; analyze -> scope -> profile -> count starts a generation job, does NOT steal the active tab when the learner switches away, returning shows the saved pack, and double-clicking Practice starts exactly one 2-question exam',
    packsOk && pk0.docs.some(t => /btn-notes.png/.test(t)) && pk0.docs.some(t => /btn-scores.csv/.test(t)) && pk0.groups.length === 1 && /Seeded cells pack/.test(pk0.groups[0]) && pk0.phase === 'source' &&
    /Choose a shelf document|paste/.test(pkErr.text || '') && pkErr.calls === 0 &&
    mapReady && profileReady && countReady && pkBusy.dis === true && /Starting job/.test(pkBusy.btn || '') &&
    afterPack.tab === 'plan' && afterPack.pageTab === 'prTab-plan' && afterPack.jobRunning && afterPack.planVisible === true && afterPack.packsVisible === false &&
    lastPackOk && packExamOk && packExam.posts === 1 && packExam.state.itemCount === 2 && packExam.body && packExam.body.scope && packExam.body.scope.text && /cells are the basic units/i.test(packExam.body.scope.text) && packExam.body.title === 'QA generated pack' && packExam.body.profile_id === 'custom' && examAfterDiff(examsAfter, examsBefore) === 1,
    JSON.stringify({ packsOk, pk0, pkErr, mapReady, profileReady, countReady, pkBusy, afterPack, lastPackOk, packExamOk, packExam: { posts: packExam.posts, itemCount: packExam.state.itemCount, body: packExam.body }, examsBefore, examsAfter }));
  function examAfterDiff(a, b) { return a - b; }

  // ── Study plan + LMS + calendar ──────────────────────────────────────
  await ev("document.getElementById('prTab-plan').click()");
  const planOk = await waitFor("!!document.getElementById('prPlanGenerate') && !!document.getElementById('prPlanDays') && !!document.getElementById('prFeedUrl')", 7000); await sleep(300);
  const plan0 = await ev("({ feed: document.getElementById('prFeedUrl').textContent, feeds: document.querySelectorAll('#prBody [id^=prLmsRefresh]').length, hasDeadline: /Essay deadline/.test(document.getElementById('prBody').textContent), feedMeta: [...document.querySelectorAll('#prBody .pr-row')].filter(r => r.querySelector('[id^=prLmsRefresh]')).map(r => r.textContent.replace(/\\s+/g, ' ').trim().slice(0, 160)) })");
  await ev("(() => { const s = document.getElementById('prPlanMinutes'); s.value = '15'; s.dispatchEvent(new Event('change', { bubbles: true })); const d = document.getElementById('prPlanDays'); d.value = '3'; d.dispatchEvent(new Event('change', { bubbles: true })); document.getElementById('prPlanGenerate').click(); })()");
  const planGenOk = await waitFor("/Plan ready/.test((document.getElementById('prPlanStatus')||{}).textContent || '') && document.querySelectorAll('#prBody .pr-plan-check').length >= 3", 8000);
  await sleep(300);
  const plan1 = await ev("({ status: document.getElementById('prPlanStatus').textContent, items: document.querySelectorAll('#prBody .pr-plan-check').length, titles: [...document.querySelectorAll('#prBody .pr-plan-check .pr-row-title')].map(t => t.textContent).slice(0, 8), metadatas: [...document.querySelectorAll('#prBody .pr-plan-check .pr-row-meta')].map(t => t.textContent).slice(0, 8), days: [...document.querySelectorAll('#prBody .pr-plan-day')].map(d => d.textContent) })");
  await ev("document.getElementById('prPlanItemAdd').click()"); await sleep(220);
  const itemErr = await ev("({ text: document.getElementById('prPlanItemStatus').textContent, err: /is-error/.test(document.getElementById('prPlanItemStatus').className) })");
  await ev("(() => { const i = document.getElementById('prPlanItemTitle'); i.value = 'QA manual read chapter 2'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('prPlanItemAdd').click(); })()");
  const manualOk = await waitFor("document.querySelectorAll('#prBody .pr-plan-check').length >= 4 && [...document.querySelectorAll('#prBody .pr-plan-check')].some(c => /QA manual read chapter 2/.test(c.textContent))", 7000);
  await sleep(250);
  const plan2 = await ev("(() => { const c = [...document.querySelectorAll('#prBody .pr-plan-check')].find(x => /QA manual read chapter 2/.test(x.textContent)); return { text: c.textContent.replace(/\\s+/g, ' ').slice(0, 120), meta: c.querySelector('.pr-row-meta').textContent, title: document.getElementById('prPlanItemTitle').value, status: document.getElementById('prPlanItemStatus').textContent }; })()");
  // toggle manual item done
  await ev("[...document.querySelectorAll('#prBody .pr-plan-check')].find(x => /QA manual read chapter 2/.test(x.textContent)).click()");
  const doneOk = await waitFor("[...document.querySelectorAll('#prBody .pr-plan-check')].some(x => /QA manual read chapter 2/.test(x.textContent) && x.classList.contains('is-done') && x.getAttribute('aria-pressed') === 'true')", 6000);
  await sleep(200);
  const planDb = JSON.parse(db("import json,history_db as h; items=h.list_plan_items(limit=100); m=[x for x in items if x['title']=='QA manual read chapter 2'][0]; print(json.dumps({'done': m['done'], 'count': len(items), 'sources': sorted(set(x['source'] for x in items))}))"));
  // delete manual item (two clicks)
  await ev("(() => { const c = [...document.querySelectorAll('#prBody .pr-plan-check')].find(x => /QA manual read chapter 2/.test(x.textContent)); const id = c.dataset.planId; const row = c.closest('.pr-row'); row.querySelector('.pr-row-side .is-danger').click(); return id; })()"); await sleep(180);
  const planDelQ = await ev("(() => { const c = [...document.querySelectorAll('#prBody .pr-plan-check')].find(x => /QA manual read chapter 2/.test(x.textContent)); const b = c.closest('.pr-row').querySelector('.pr-row-side .is-danger'); return { text: (b.querySelector('span')||b).textContent, cls: b.className }; })()");
  await ev("(() => { const c = [...document.querySelectorAll('#prBody .pr-plan-check')].find(x => /QA manual read chapter 2/.test(x.textContent)); c.closest('.pr-row').querySelector('.pr-row-side .is-danger').click(); })()");
  const planDelOk = await waitFor("![...document.querySelectorAll('#prBody .pr-plan-check')].some(x => /QA manual read chapter 2/.test(x.textContent))", 6000);
  await sleep(200);
  // calendar feed real: token URL, 200, ETag + 304
  const feedUrl = await ev("document.getElementById('prFeedUrl').textContent");
  const feedPath = feedUrl.replace(/^https?:\/\/[^/]+/, '');
  const calRes = await ev("(async () => { const p = " + JSON.stringify(feedPath) + "; const r1 = await fetch(p); const t1 = await r1.text(); const et = r1.headers.get('etag'); const r2 = await fetch(p, { headers: { 'If-None-Match': et || '' } }); return { s1: r1.status, ct: r1.headers.get('content-type'), etag: et, hasCal: t1.includes('BEGIN:VCALENDAR') && t1.includes('Essay deadline') && t1.includes('END:VCALENDAR'), len: t1.length, s2: r2.status }; })()");
  // copy link button
  await ev("(() => { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: (t) => { window.__copiedFeed = t; return Promise.resolve(); } } }); document.getElementById('prFeedCopy').click(); })()"); await sleep(250);
  const copyFeed = await ev("({ copied: window.__copiedFeed, toast: (document.querySelector('.toast')||{}).textContent || '', href: document.getElementById('prFeedOpen').getAttribute('href') })");
  // LMS invalid add
  await ev("(() => { const i = document.getElementById('prLmsUrl'); i.value = 'ftp://bad.example/feed'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('prLmsAdd').click(); })()"); await sleep(220);
  const lmsErr = await ev("({ text: document.getElementById('prLmsStatus').textContent, err: /is-error/.test(document.getElementById('prLmsStatus').className), calls: window.__calls.filter(c => c.u === '/api/lms/feeds' && c.m === 'POST').length })");
  // valid add mocked
  await ev("window.__mocks['/api/lms/feeds'] = { method: 'POST', fn: null }; window.__mocks['/api/lms/feeds'] = function (u, m, body) { window.__lmsBody = body; return { ok: true, feed: { id: 2, name: body.name, url_masked: 'https://example.edu/•••', event_count: 0 } }; };");
  await ev("(() => { const n = document.getElementById('prLmsName'); n.value = 'Canvas QA'; n.dispatchEvent(new Event('input', { bubbles: true })); const i = document.getElementById('prLmsUrl'); i.value = 'https://example.edu/feeds/qa.ics?token=SECRET'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('prLmsAdd').click(); })()");
  const lmsAddOk = await waitFor("/Feed added/.test((document.getElementById('prLmsStatus')||{}).textContent || '')", 6000);
  await sleep(250);
  const lmsAdd = await ev("({ body: window.__lmsBody, name: document.getElementById('prLmsName').value, url: document.getElementById('prLmsUrl').value, status: document.getElementById('prLmsStatus').textContent, feeds: document.querySelectorAll('#prBody [id^=prLmsRefresh]').length })");
  await ev("delete window.__mocks['/api/lms/feeds'];");
  // refresh seeded feed mocked
  await ev("window.__mocks['/api/lms/feeds/'] = function () { return { ok: true, feed: { id: 1, name: 'Canvas Biology' }, events: [], fetched_events: 1 }; };");
  await ev("document.querySelector('#prBody [id^=prLmsRefresh]').click()");
  const lmsRefreshOk = await waitFor("/Fetched 1 deadline/.test((document.getElementById('prLmsStatus')||{}).textContent || '')", 6000);
  const lmsRefresh = await ev("({ status: document.getElementById('prLmsStatus').textContent, toast: (document.querySelector('.toast')||{}).textContent || '', refreshBtn: (document.querySelector('#prBody [id^=prLmsRefresh] span')||{}).textContent })");
  await ev("delete window.__mocks['/api/lms/feeds/'];");
  await sleep(600);
  // remove seeded feed two clicks real
  await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row')].find(r => r.querySelector('[id^=prLmsRefresh]')); row.querySelector('.pr-row-side .is-danger').click(); })()"); await sleep(200);
  const lmsDelQ = await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row')].find(r => r.querySelector('[id^=prLmsRefresh]')); const b = row.querySelector('.pr-row-side .is-danger'); return { text: (b.querySelector('span')||b).textContent, cls: b.className }; })()");
  await ev("(() => { const row = [...document.querySelectorAll('#prBody .pr-row')].find(r => r.querySelector('[id^=prLmsRefresh]')); row.querySelector('.pr-row-side .is-danger').click(); })()");
  const lmsDelOk = await waitFor("document.querySelectorAll('#prBody [id^=prLmsRefresh]').length === 0 && /No LMS feeds yet/.test(document.getElementById('prBody').textContent)", 6000);
  await sleep(200);
  const feedDb = JSON.parse(db("import json,history_db as h; items=h.list_plan_items(limit=100); print(json.dumps({'feeds': len(h.list_lms_feeds()), 'manual': sum(1 for x in items if x['source']=='manual'), 'total': len(items)}))"));
  check('Study plan + LMS: generates a 3-day plan, rejects an empty manual item, adds/toggles/persists/deletes a manual item; calendar link copies and serves ETag/304 ICS with the seeded deadline; LMS rejects ftp, adds a feed (clearing inputs), refreshes with status/toast, and removes the feed on second click',
    planOk && plan0.feeds === 1 && plan0.hasDeadline && /Canvas Biology/.test(plan0.feedMeta[0] || '') && !/DEMOSECRET/.test(plan0.feedMeta[0] || '') && /calendar\.ics\?token=/.test(plan0.feed || '') &&
    planGenOk && /Plan ready: \d+ study blocks across 3 days/.test(plan1.status || '') && plan1.items >= 3 && plan1.days.length >= 1 && plan1.metadatas.every(m => / min · /.test(m)) &&
    /Give the plan item a title first/.test(itemErr.text || '') && itemErr.err && manualOk && /Manual/.test(plan2.meta || '') && /30 min/.test(plan2.meta || '') && plan2.title === '' && /Added to your plan/.test(plan2.status || '') && doneOk && planDb.done === true && planDb.sources.includes('manual') && planDb.sources.includes('plan') &&
    planDelQ.text === 'Delete?' && planDelOk && feedDb.manual === 0 &&
    calRes.s1 === 200 && /text\/calendar/.test(calRes.ct || '') && !!calRes.etag && calRes.hasCal && calRes.s2 === 304 &&
    copyFeed.copied === feedUrl && /Calendar link copied/.test(copyFeed.toast || '') && copyFeed.href === feedPath &&
    /http:\/\/ or https:\/\//.test(lmsErr.text || '') && lmsErr.err && lmsErr.calls === 0 && lmsAddOk && lmsAdd.body && lmsAdd.body.name === 'Canvas QA' && /token=SECRET/.test(lmsAdd.body.url || '') && lmsAdd.name === '' && lmsAdd.url === '' && lmsAdd.feeds === 1 &&
    lmsRefreshOk && /Fetched 1 deadline/.test(lmsRefresh.status || '') && /Fetched 1 events/.test(lmsRefresh.toast || '') && lmsDelQ.text === 'Remove?' && lmsDelOk && feedDb.feeds === 0,
    JSON.stringify({ planOk, plan0, planGenOk, plan1, itemErr, manualOk, plan2, doneOk, planDb, planDelQ, planDelOk, feedDb, calRes, copyFeed, lmsErr, lmsAddOk, lmsAdd, lmsRefreshOk, lmsRefresh, lmsDelQ, lmsDelOk }));

  // ── Mock exams tab ───────────────────────────────────────────────────
  await ev("document.getElementById('prTab-exams').click()");
  const exReady = await waitFor("!!document.getElementById('prExamOptIn') && !!document.getElementById('prExamStart')", 7000); await sleep(350);
  const ex0 = await ev("({ disabled: document.getElementById('prExamStart').disabled, checked: document.getElementById('prExamOptIn').checked, rows: document.querySelectorAll('#prBody .pr-row[data-exam-id]').length, badges: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-badge')].map(b => b.textContent), titles: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-row-title')].map(t => t.textContent) })");
  // tick opt-in, set title/count/time, start real exam
  await ev("document.getElementById('prExamOptIn').click()"); await sleep(160);
  const ex1 = await ev("({ disabled: document.getElementById('prExamStart').disabled, checked: document.getElementById('prExamOptIn').checked })");
  await ev("(() => { const t = document.getElementById('prExamTitle'); t.value = 'QA timed exam'; t.dispatchEvent(new Event('input', { bubbles: true })); const c = document.getElementById('prExamCount'); c.value = '5'; c.dispatchEvent(new Event('change', { bubbles: true })); const m = document.getElementById('prExamMinutes'); m.value = '5'; m.dispatchEvent(new Event('change', { bubbles: true })); document.getElementById('prExamStart').click(); })()");
  const exOpen = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && !ZivoExam.state().loading && document.querySelectorAll('#examBody .exam-dot').length >= 1", 9000);
  await sleep(200);
  const exOpenInfo = await ev("({ state: ZivoExam.state(), title: document.getElementById('examTitle').textContent, sub: document.getElementById('examSub').textContent, dots: document.querySelectorAll('#examBody .exam-dot').length, timerHidden: document.getElementById('examTimer').hidden, timer: document.getElementById('examTimer').textContent, overlayHidden: document.getElementById('examOverlay').hidden, bodyCls: document.body.classList.contains('modal-open'), optInAfterStart: document.getElementById('prExamOptIn') ? document.getElementById('prExamOptIn').checked : 'left-tab' })");
  // timer visibility while answering + navigate
  await ev("document.querySelectorAll('#examBody .exam-opt')[0].click()"); await sleep(260);
  const afterPick = await ev("({ timerHidden: document.getElementById('examTimer').hidden, timer: document.getElementById('examTimer').textContent, dotsAnswered: document.querySelectorAll('#examBody .exam-dot.is-answered').length, selected: document.querySelectorAll('#examBody .exam-opt.is-selected').length })");
  // modal guards: Cmd+K, g f, ZivoPages.go
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'k', code: 'KeyK', modifiers: 4, windowsVirtualKeyCode: 75 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'k', code: 'KeyK', modifiers: 4, windowsVirtualKeyCode: 75 });
  await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'g', code: 'KeyG', windowsVirtualKeyCode: 71 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'g', code: 'KeyG', windowsVirtualKeyCode: 71 });
  await sleep(100);
  const guard1 = await ev("({ palHidden: document.getElementById('commandPalette').hidden, chord: ZivoShortcuts.chordPending(), page: document.body.dataset.page, navResult: ZivoPages.go('sources'), pageAfter: document.body.dataset.page })");
  await sleep(120);
  // finish this exam: next question, answer, prev, submit confirm
  if (exOpenInfo.dots > 1) { await ev("document.getElementById('examNextBtn').click()"); await sleep(180); await ev("document.querySelectorAll('#examBody .exam-opt')[1].click()"); await sleep(260); }
  await ev("document.getElementById('examPrevBtn').click()"); await sleep(180);
  const navInfo = await ev("({ progress: (document.querySelector('#examBody .exam-progress')||{}).textContent, selected: document.querySelectorAll('#examBody .exam-opt.is-selected').length, timerHidden: document.getElementById('examTimer').hidden })");
  await ev("document.getElementById('examSubmitBtn').click()"); await sleep(200);
  const confirm0 = await ev("({ shown: !!document.getElementById('examConfirmBox'), text: document.getElementById('examConfirmBox') ? document.getElementById('examConfirmBox').textContent : '', timerHidden: document.getElementById('examTimer').hidden })");
  await ev("document.getElementById('examKeepWorking').click()"); await sleep(160);
  await ev("document.getElementById('examSubmitBtn').click()"); await sleep(160);
  await ev("document.getElementById('examConfirmSubmit').click()");
  const exSubmitted = await waitFor("ZivoExam.state().status === 'submitted' && document.querySelectorAll('#examBody .exam-score-cell').length === 4 && document.querySelectorAll('#examBody .exam-review-item').length === " + exOpenInfo.dots, 9000);
  await sleep(300);
  const exRes = await ev("({ state: ZivoExam.state(), cells: [...document.querySelectorAll('#examBody .exam-score-cell')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()), reviews: document.querySelectorAll('#examBody .exam-review-item').length, correctOpts: document.querySelectorAll('#examBody .exam-opt.is-review-correct').length, wrongOpts: document.querySelectorAll('#examBody .exam-opt.is-review-wrong').length, expl: [...document.querySelectorAll('#examBody .exam-review-item')].filter(x => /Why:/.test(x.textContent)).length, done: !!document.getElementById('examDoneBtn'), timerHidden: document.getElementById('examTimer').hidden })");
  await ev("document.getElementById('examDoneBtn').click()"); await sleep(650);
  const listAfter1 = await waitFor("document.querySelectorAll('#prBody .pr-row[data-exam-id]').length === 3", 7000);
  await sleep(250);
  const hist1 = await ev("({ titles: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-row-title')].map(t => t.textContent), badges: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-badge')].map(b => b.textContent), metas: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-row-meta')].map(m => m.textContent), opens: [...document.querySelectorAll('#prBody .pr-row[data-exam-id] .pr-row-side .pg-btn')].map(b => b.textContent) })");
  check('Mock exams: Start requires ticking the opt-in box; a started exam shows countdown and dots, keeps the timer visible after picking/moving, blocks palette and navigation while open, requires submit confirmation, scores and unlocks review, and lands in exam history',
    exReady && ex0.disabled === true && ex0.checked === false && ex0.rows === 2 && ex0.badges.filter(b => b === 'Active').length === 2 && ex0.titles.includes('Question bank practice') && ex0.titles.includes('QA generated pack practice') && ex1.disabled === false && ex1.checked === true &&
    exOpen && exOpenInfo.title === 'QA timed exam' && /5 minutes/.test(exOpenInfo.sub || '') && exOpenInfo.dots === 3 && exOpenInfo.timerHidden === false && /^\d+:\d\d$/.test(exOpenInfo.timer || '') && exOpenInfo.overlayHidden === false && exOpenInfo.bodyCls && exOpenInfo.optInAfterStart === false &&
    afterPick.timerHidden === false && afterPick.dotsAnswered === 1 && afterPick.selected === 1 && guard1.palHidden === true && guard1.chord === false && guard1.page === 'practice' && guard1.navResult === false && guard1.pageAfter === 'practice' &&
    navInfo.progress === 'Question 1 of 3' && navInfo.selected === 1 && navInfo.timerHidden === false && confirm0.shown && /Submit your exam now\?/.test(confirm0.text || '') && /Unanswered questions count as wrong/.test(confirm0.text || '') && confirm0.timerHidden === false &&
    exSubmitted && exRes.state.status === 'submitted' && exRes.cells.length === 4 && exRes.reviews === 3 && exRes.correctOpts >= 3 && exRes.expl === 3 && exRes.done && exRes.timerHidden === true &&
    listAfter1 && hist1.titles.includes('QA timed exam') && hist1.titles.includes('Question bank practice') && hist1.badges.includes('Submitted') && hist1.badges.includes('Active') && hist1.opens.includes('Review') && hist1.opens.includes('Resume') && hist1.metas.some(m => /% correct|Submitted/.test(m)),
    JSON.stringify({ exReady, ex0, ex1, exOpen, exOpenInfo, afterPick, guard1, navInfo, confirm0, exSubmitted, exRes: { state: exRes.state, cells: exRes.cells, reviews: exRes.reviews, correctOpts: exRes.correctOpts, expl: exRes.expl, done: exRes.done, timerHidden: exRes.timerHidden }, listAfter1, hist1 }));

  // ── Resume active exam, failed auto-submit retry, expired response adoption ──
  await ev("document.getElementById('prExamOptIn').click()"); await sleep(120);
  await ev("(() => { const t = document.getElementById('prExamTitle'); t.value = 'QA resume exam'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('prExamStart').click(); })()");
  const ex2Open = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && ZivoExam.state().title === 'QA resume exam' && !ZivoExam.state().loading", 9000);
  const ex2id = await ev("ZivoExam.state().id");
  await ev("document.querySelectorAll('#examBody .exam-opt')[0].click()"); await sleep(260);
  await ev("document.getElementById('examClose').click()"); await sleep(700);
  const listAfter2 = await waitFor("document.querySelectorAll('#prBody .pr-row[data-exam-id]').length === 4", 7000);
  await ev("(() => { const row = document.querySelector('#prBody .pr-row[data-exam-id=\"" + ex2id + "\"]'); if (!row) return false; row.querySelector('.pr-row-side .pg-btn').click(); return true; })()");
  const resumedOk = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && ZivoExam.state().id === " + ex2id + " && !ZivoExam.state().loading && document.querySelectorAll('#examBody .exam-dot.is-answered').length === 1", 8000);
  await sleep(200);
  const resumedFirst = await ev("({ state: ZivoExam.state(), index: ZivoExam.state().index, answered: document.querySelectorAll('#examBody .exam-dot.is-answered').length, selectedHere: document.querySelectorAll('#examBody .exam-opt.is-selected').length, prevEnabled: !document.getElementById('examPrevBtn').disabled })");
  await ev("document.getElementById('examPrevBtn').click()"); await sleep(220);
  const resumed = await ev("({ state: ZivoExam.state(), index: ZivoExam.state().index, selected: document.querySelectorAll('#examBody .exam-opt.is-selected').length, answered: document.querySelectorAll('#examBody .exam-dot.is-answered').length })");
  // failed auto-submit then retry after Date.now jump
  await ev(`(() => {
    window.__realNow = Date.now; window.__submitFails = 1; window.__submitCalls = 0;
    window.__mocks['/api/exams/'] = function (u, m, body, o) {
      if (m === 'POST' && /\\/submit$/.test(u)) {
        window.__submitCalls = (window.__submitCalls || 0) + 1;
        if (window.__submitFails > 0) { window.__submitFails--; return { status: 503, obj: { ok: false, error: 'Temporary submit outage QA' } }; }
        return window.__origF.call(window, u, o);
      }
      return window.__origF.call(window, u, o);
    };
    Date.now = function () { return window.__realNow() + 10 * 60 * 1000; };
    return true;
  })()`);
  const failAutoOk = await waitFor("((document.querySelector('#examBody .exam-note.is-wrong')||{}).textContent || '').indexOf('Temporary submit outage QA') >= 0 && ZivoExam.state().status === 'active' && !ZivoExam.state().submitting", 7000);
  await sleep(250);
  const failAuto = await ev("({ state: ZivoExam.state(), calls: window.__submitCalls, note: (document.querySelector('#examBody .exam-note.is-wrong')||{}).textContent || '', timer: document.getElementById('examTimer').textContent, timerClass: document.getElementById('examTimer').className, anyOptEnabled: !!document.querySelector('#examBody .exam-opt:not(:disabled)'), submitEnabled: !document.getElementById('examSubmitBtn').disabled })");
  const retryOk = await waitFor("ZivoExam.state().status === 'submitted' && document.querySelectorAll('#examBody .exam-score-cell').length === 4", 12000);
  await sleep(250);
  const retry = await ev("({ state: ZivoExam.state(), calls: window.__submitCalls, timedOut: ZivoExam.state().timedOut, note: (document.querySelector('#examBody .exam-note')||{}).textContent || '', cells: [...document.querySelectorAll('#examBody .exam-score-cell')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()) })");
  await ev("Date.now = window.__realNow; delete window.__mocks['/api/exams/'];"); await sleep(200);
  await ev("document.getElementById('examDoneBtn').click()"); await sleep(600);
  // Third exam: expired/submitted response adopted immediately on answer
  await ev("document.getElementById('prExamOptIn').click()"); await sleep(120);
  await ev("(() => { const t = document.getElementById('prExamTitle'); t.value = 'QA expired adopt'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('prExamStart').click(); })()");
  const ex3Open = await waitFor("ZivoExam.state().open && ZivoExam.state().status === 'active' && ZivoExam.state().title === 'QA expired adopt' && !ZivoExam.state().loading", 9000);
  const ex3id = await ev("ZivoExam.state().id");
  const ex3item = await ev("ZivoExam.state() && (async () => { const d = await (await window.__origF('/api/exams/' + ZivoExam.state().id)).json(); return d.exam.items[0]; })()");
  await ev(`(() => {
    window.__mocks['/api/exams/'] = function (u, m, body) {
      if (m === 'POST' && /\\/answer$/.test(u)) {
        return { ok: true, recorded: false, expired: true, submitted: true, exam: { id: ${ex3id}, title: 'QA expired adopt', status: 'submitted', time_limit_sec: 300, started_at: new Date().toISOString(), deadline_at: new Date().toISOString(), submitted_at: new Date().toISOString(), remaining_sec: 0, score: { correct: 0, total: 1, answered: 0, unanswered: 1, wrong: 0, accuracy: 0, duration_sec: 300, timed_out: true, time_limit_sec: 300, by_topic: {} }, items: [{ id: ${ex3item.id}, ord: 0, topic: 'Cells', prompt: ${JSON.stringify(ex3item.prompt)}, options: ${JSON.stringify(ex3item.options)}, response: null, elapsed_ms: null, flagged: false, answered: false, is_correct: false, answer: 1, explanation: 'Mitochondria produce most ATP.' }] } };
      }
      return window.__origF.call(window, u, o);
    };
    return true;
  })()`);
  await ev("document.querySelectorAll('#examBody .exam-opt')[0].click()");
  const adoptOk = await waitFor("ZivoExam.state().status === 'submitted' && ZivoExam.state().timedOut === true && document.querySelectorAll('#examBody .exam-score-cell').length === 4", 6000);
  await sleep(250);
  const adopt = await ev("({ state: ZivoExam.state(), note: [...document.querySelectorAll('#examBody .exam-note')].map(n => n.textContent).join(' | '), reviews: document.querySelectorAll('#examBody .exam-review-item').length, toast: (document.querySelector('.toast')||{}).textContent || '', timerHidden: document.getElementById('examTimer').hidden })");
  await ev("delete window.__mocks['/api/exams/'];"); await sleep(150);
  await ev("document.getElementById('examDoneBtn').click()"); await sleep(550);
  check('Exams: closing keeps the active attempt resumable with saved selection; when the countdown hits zero and submit fails, the error is shown, answering is disabled, and auto-submit retries and succeeds; an expired/submitted answer response is adopted into the results view immediately',
    ex2Open && listAfter2 && resumedOk && resumedFirst.state.status === 'active' && resumedFirst.index === 1 && resumedFirst.answered === 1 && resumedFirst.selectedHere === 0 && resumedFirst.prevEnabled === true && resumed.state.status === 'active' && resumed.index === 0 && resumed.selected === 1 && resumed.answered === 1 &&
    failAutoOk && failAuto.calls === 1 && /Temporary submit outage QA/.test(failAuto.note || '') && failAuto.state.status === 'active' && failAuto.state.submitting === false && failAuto.timer === '0:00' && /is-over/.test(failAuto.timerClass || '') && failAuto.anyOptEnabled === false && failAuto.submitEnabled === true &&
    retryOk && retry.calls === 2 && retry.state.status === 'submitted' && retry.timedOut === false && retry.cells.length === 4 &&
    ex3Open && adoptOk && adopt.state.status === 'submitted' && adopt.state.timedOut === true && adopt.reviews === 1 && /Time ran out, so the exam was submitted automatically/.test(adopt.note || '') && adopt.timerHidden === true,
    JSON.stringify({ ex2Open, listAfter2, resumedOk, resumedFirst, resumed, failAutoOk, failAuto: { state: { status: failAuto.state.status, submitting: failAuto.state.submitting, submitError: failAuto.state.submitError }, calls: failAuto.calls, note: failAuto.note, timer: failAuto.timer, timerClass: failAuto.timerClass, anyOptEnabled: failAuto.anyOptEnabled, submitEnabled: failAuto.submitEnabled }, retryOk, retry: { state: retry.state.status, timedOut: retry.timedOut, calls: retry.calls, note: retry.note, cells: retry.cells }, ex3Open, adoptOk, adopt: { state: adopt.state.status, timedOut: adopt.state.timedOut, note: adopt.note, reviews: adopt.reviews, toast: adopt.toast, timerHidden: adopt.timerHidden } }));

  // ── Anki export tab ──────────────────────────────────────────────────
  await ev("document.getElementById('prTab-export').click()"); await sleep(350);
  const exp0 = await ev("({ href: document.getElementById('prExportDownload').getAttribute('href'), download: document.getElementById('prExportDownload').download, summary: document.getElementById('prExportSummary').textContent, fmt: (document.querySelector('input[name=prExportFormat]:checked')||{}).value, scope: (document.querySelector('input[name=prExportScope]:checked')||{}).value })");
  await ev("document.querySelector('input[name=prExportFormat][value=tsv]').click()"); await sleep(120);
  await ev("document.querySelector('input[name=prExportScope][value=bank]').click()"); await sleep(120);
  await ev("(() => { const t = document.getElementById('prExportTopic'); t.value = 'Cells'; t.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const exp1 = await ev("({ href: document.getElementById('prExportDownload').getAttribute('href'), download: document.getElementById('prExportDownload').download, summary: document.getElementById('prExportSummary').textContent })");
  const tsv = await ev("(async () => { const r = await fetch(document.getElementById('prExportDownload').getAttribute('href')); const t = await r.text(); return { status: r.status, ct: r.headers.get('content-type'), cd: r.headers.get('content-disposition'), hasQ: t.includes('Which organelle makes ATP?'), rows: t.split('\\n').filter(l => l && !l.startsWith('#')).length, colsBad: t.split('\\n').filter(l => l && !l.startsWith('#') && l.split('\\t').length !== 2).length }; })()");
  await ev("document.querySelector('input[name=prExportFormat][value=apkg]').click()"); await sleep(120);
  await ev("document.querySelector('input[name=prExportScope][value=reviews]').click()"); await sleep(120);
  await ev("(() => { const t = document.getElementById('prExportTopic'); t.value = ''; t.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(150);
  const exp2 = await ev("({ href: document.getElementById('prExportDownload').getAttribute('href'), download: document.getElementById('prExportDownload').download, summary: document.getElementById('prExportSummary').textContent })");
  const apkg = await ev("(async () => { const r = await fetch(document.getElementById('prExportDownload').getAttribute('href')); const b = new Uint8Array(await r.arrayBuffer()); return { status: r.status, ct: r.headers.get('content-type'), cd: r.headers.get('content-disposition'), zip: b.length > 200 && b[0] === 80 && b[1] === 75, bytes: b.length }; })()");
  check('Anki export tab: links update live with format/scope/topic; TSV export for bank+Cells downloads a 2-column tab separated file with the generated question; APKG export for reviews returns a ZIP deck',
    exp0.fmt === 'apkg' && exp0.scope === 'all' && /format=apkg&scope=all/.test(exp0.href || '') && exp0.download === 'zivo-anki.apkg' && /Anki deck/.test(exp0.summary || '') &&
    exp1.href === '/api/export/anki?format=tsv&scope=bank&topic=Cells' && exp1.download === 'zivo-anki.tsv' && /tab separated/.test(exp1.summary || '') && /topic "Cells"/.test(exp1.summary || '') && exp1.summary.length > 10 &&
    tsv.status === 200 && /tab-separated-values/.test(tsv.ct || '') && /zivo-anki-Cells\.tsv/.test(tsv.cd || '') && tsv.hasQ && tsv.rows >= 1 && tsv.colsBad === 0 &&
    exp2.href === '/api/export/anki?format=apkg&scope=reviews' && exp2.download === 'zivo-anki.apkg' && /review ledger only/.test(exp2.summary || '') && apkg.status === 200 && /octet-stream/.test(apkg.ct || '') && apkg.zip,
    JSON.stringify({ exp0, exp1, exp2, tsv, tsvRows: tsv.rows, apkg }));

  await shot('practice-final');
  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|status of 503|status of 500/i.test(e));
  check('No uncaught exceptions or unexpected console errors across the Practice hub button pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nPRACTICE BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('PRACTICE QA FATAL', e && e.stack || e); process.exit(2); });
