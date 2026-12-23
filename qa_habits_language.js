#!/usr/bin/env node
// QA for the December 19 learning-wellbeing + language wave against real Postgres:
// Speaking lab extras (voice-only quiz, reading coach with real Parakeet scoring, spoken recap,
// dictation vocabulary), chat Save-word + transliteration + vocabulary notebook, Language settings
// + i18n + speech packs, Today's Three + focus sprint + study rhythm + weekly review,
// responsive 390px fit and flat UI audit across the new cards.
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8791';
const DB_URL = process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 3200))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); } }
function dbRaw(script) {
  const r = spawnSync(PY, ['-c', "import history_db as _h\n_h.init_db(force=False)\n" + script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: DB_URL }), encoding: 'utf8', timeout: 60000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1200));
  return r.stdout.trim();
}
async function api(path, opts) {
  const r = await fetch(APP + path, opts || {});
  let d = null; try { d = await r.json(); } catch (e) {}
  return { status: r.status, data: d };
}
async function postJson(path, body) { return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); }

const seed = JSON.parse(dbRaw("exec(open('qa_seed_habits.py').read())").split('\n').pop());
// Trim the first 3.6 s of the fixed fake-microphone fixture for deterministic coach + recap checks.
const WAV_36 = '/tmp/zivo_qa_reading_3_6.wav';
const ff = spawnSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-i', ROOT + '/sample_answer.wav', '-t', '3.6', WAV_36], { encoding: 'utf8' });
if (ff.status !== 0 || !fs.existsSync(WAV_36)) throw new Error('could not trim sample_answer.wav: ' + ff.stderr);
const WAV_B64 = fs.readFileSync(WAV_36).toString('base64');

(async () => {
  const c = await connect({ out: '/tmp/zivo_habits_qa' });
  const { ev, waitFor, send, shot, errors, consoleErrors } = c;
  const apiGet = async (p) => (await api(p)).data || {};
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length >= 10", 9000);
  await sleep(350);

  // ── 1. Speaking lab extras render real endpoints + dictation vocab delete ──
  await ev("navigatePage('speaking')");
  const labReady = await waitFor("document.body.dataset.page === 'speaking' && !!document.getElementById('voiceLabExtras') && document.querySelectorAll('#voiceLabExtras .pg-card-title').length === 4 && /Dictation vocabulary/.test(document.getElementById('voiceLabExtras').textContent)", 10000);
  await sleep(400);
  const lab0 = await ev("({ titles: [...document.querySelectorAll('#voiceLabExtras .pg-card-title')].map(t => t.textContent), vocabText: [...document.querySelectorAll('#voiceLabExtras .pr-row')].map(r => r.textContent.replace(/\\s+/g, ' ').trim()), remove: !!([...document.querySelectorAll('#voiceLabExtras .pg-btn')].find(b => b.textContent === 'Remove')) })");
  check('Speaking lab loads all four voice-lab cards and shows the learned dictation correction from Postgres',
    labReady && lab0.titles.join('|') === 'Voice-only quiz mode|Pronunciation and reading coach|Spoken session recap|Dictation vocabulary' &&
    lab0.vocabText.some(t => t.indexOf('\u201cpie torch\u201d \u2192 \u201cPyTorch\u201d') !== -1 && /learned 1/.test(t)) && lab0.remove,
    JSON.stringify(lab0));
  await ev("[...document.querySelectorAll('#voiceLabExtras .pg-btn')].find(b => b.textContent === 'Remove').click()");
  await waitFor("/No corrections learned yet/.test(document.getElementById('voiceLabExtras').textContent || '')", 5000);
  const dvAfter = await apiGet('/api/dictation/vocab');
  const lab1 = await ev("({ empty: /No corrections learned yet/.test(document.getElementById('voiceLabExtras').textContent || '') })");
  check('Dictation vocabulary Remove deletes the correction through DELETE /api/dictation/vocab/:id and shows the empty hint',
    lab1.empty && Array.isArray(dvAfter.entries) && dvAfter.entries.length === 0, JSON.stringify({ lab1, dvAfter }));

  // ── 2. Voice-only quiz: real start/answer/repeat/stop + ledger + empty due ──
  await ev("(() => { window.__calls = []; if (!window.__wrappedFetch) { window.__wrappedFetch = true; const orig = window.fetch.bind(window); window.fetch = function (u, o) { let body = null; try { body = o && typeof o.body === 'string' ? JSON.parse(o.body) : null; } catch (e) {} window.__calls.push({ u: String(u), m: ((o && o.method) || 'GET').toUpperCase(), body }); return orig(u, o); }; } return true; })()");
  await waitFor("!!document.getElementById('voiceQuizAllBtn')", 6000);
  await ev("document.getElementById('voiceQuizAllBtn').click()");
  const vqReady = await waitFor("!document.getElementById('voiceQuizOverlay').hidden && document.querySelectorAll('#vqBody [id^=vqOpt]').length === 4", 9000);
  await sleep(300);
  const vq0 = await ev("({ hidden: document.getElementById('voiceQuizOverlay').hidden, title: document.getElementById('vqTitle').textContent, sub: document.getElementById('vqSub').textContent, q: (document.querySelector('#vqBody .today-next') || {}).textContent || '', opts: [...document.querySelectorAll('#vqBody [id^=vqOpt]')].map(b => b.textContent), hideLabel: document.getElementById('vqHideBtn').textContent, mic: document.getElementById('vqMicBtn').textContent, repeat: document.getElementById('vqRepeatBtn').textContent, exit: document.getElementById('vqExitBtn').textContent, focused: document.activeElement && document.activeElement.id })");
  check('Voice-only quiz starts from the real due queue: overlay focuses close, reads Question 1 of 1, renders 4 options and speak/repeat/hide/exit controls',
    vqReady && !vq0.hidden && vq0.title === 'Question 1 of 1' && /Listen, then answer aloud/.test(vq0.sub) && vq0.q === 'Why does ice float on water?' &&
    vq0.opts.length === 4 && /^A\. Ice is warmer/.test(vq0.opts[0]) && /^B\. Ice is less dense/.test(vq0.opts[1]) && vq0.hideLabel === 'Hide text' && vq0.mic === 'Answer by voice' && vq0.repeat === 'Repeat question' && vq0.exit === 'Exit' && vq0.focused === 'vqCloseBtn',
    JSON.stringify(vq0));
  await ev("document.getElementById('vqHideBtn').click()"); await sleep(180);
  const vqHide1 = await ev("({ label: document.getElementById('vqHideBtn').textContent, filter: document.querySelector('#vqBody .today-next').style.filter })");
  await ev("document.getElementById('vqHideBtn').click()"); await sleep(180);
  const vqHide2 = await ev("({ label: document.getElementById('vqHideBtn').textContent, filter: document.querySelector('#vqBody .today-next').style.filter })");
  check('Voice quiz Hide text blurs the question, relabels Show text, and restores readable text',
    vqHide1.label === 'Show text' && /blur/.test(vqHide1.filter) && vqHide2.label === 'Hide text' && !/blur/.test(vqHide2.filter), JSON.stringify({ vqHide1, vqHide2 }));
  await ev("document.getElementById('vqRepeatBtn').click()");
  const repOk = await waitFor("window.__calls.some(c => c.u.indexOf('/api/voice_quiz/repeat') === 0 && c.m === 'POST' && c.body && c.body.quiz_id)", 5000);
  await sleep(250);
  await ev("document.getElementById('vqOpt0').click()");
  const vqDone = await waitFor("document.getElementById('vqTitle').textContent === 'Voice quiz complete' && /Not quite\\. The answer is B\\./.test(document.getElementById('vqBody').textContent || '') && !!document.getElementById('vqDoneBtn')", 9000);
  await sleep(250);
  const vq1 = await ev("({ title: document.getElementById('vqTitle').textContent, sub: document.getElementById('vqSub').textContent, body: document.getElementById('vqBody').textContent.replace(/\\s+/g, ' ').trim().slice(0, 420), calls: window.__calls.filter(c => c.u.indexOf('/api/voice_quiz') === 0).map(c => ({ u: c.u, m: c.m, body: c.body })) })");
  const sum1 = (await apiGet('/api/review/summary')).summary || {};
  const rq1 = await apiGet('/api/review?mode=all&kind=quiz&limit=5');
  const item1 = (rq1.items || [])[0] || {};
  check('Answering option A is graded wrong by the server: explanation and score appear, Repeat posted the quiz id, and the Learning Ledger records 1 again attempt (due 10 min, so due_now is 0)',
    repOk && vqDone && vq1.title === 'Voice quiz complete' && /Not quite\. The answer is B\./.test(vq1.body) && /Water expands when it freezes/.test(vq1.body) && /You finished 0 out of 1/.test(vq1.body) &&
    vq1.calls.some(c => c.u.indexOf('/api/voice_quiz/repeat') === 0 && c.body && /^[a-f0-9]{16}$/.test(c.body.quiz_id || '')) &&
    vq1.calls.some(c => c.u.indexOf('/api/voice_quiz/answer') === 0 && c.body && c.body.quiz_id && c.body.option === 0) &&
    sum1.attempts_total === 1 && sum1.due_now === 0 && item1.reps === 1 && item1.lapses === 1 && item1.last_result === 0 && item1.last_grade === 'again' && item1.due === false,
    JSON.stringify({ repOk, vqDone, vq1, sum1, item1 }));
  await ev("document.getElementById('vqDoneBtn').click()");
  await waitFor("document.getElementById('voiceQuizOverlay').hidden", 4000);
  await waitFor("!!document.getElementById('voiceQuizDueBtn') && !document.getElementById('voiceQuizDueBtn').disabled", 5000);
  await ev("document.getElementById('voiceQuizDueBtn').click()");
  const vqEmptyOk = await waitFor("!document.getElementById('voiceQuizOverlay').hidden && /No quiz items are ready right now/.test(document.getElementById('vqBody').textContent || '') && !!document.getElementById('vqDoneBtn')", 8000);
  const vqEmpty = await ev("({ title: document.getElementById('vqTitle').textContent, body: document.getElementById('vqBody').textContent.replace(/\\s+/g, ' ').trim() })");
  await ev("document.getElementById('vqDoneBtn').click()");
  await waitFor("document.getElementById('voiceQuizOverlay').hidden", 4000);
  check('Start due quiz with nothing due returns a graceful spoken empty state instead of an error',
    vqEmptyOk && /No quiz items are ready right now/.test(vqEmpty.body) && /Switch to all quizzes/.test(vqEmpty.body), JSON.stringify(vqEmpty));

  // ── 3. Reading coach + spoken recap through deterministic fake MediaRecorder → real Parakeet ──
  await ev("(() => { window.__AUDIO_B64 = " + JSON.stringify(WAV_B64) + "; window.__fakeRecInstalled = true; try { Object.defineProperty(navigator.mediaDevices, 'getUserMedia', { configurable: true, value: async function () { return { getTracks: function () { return [{ stop: function () {} }]; } }; } }); } catch (e) {} class FakeMR { constructor(stream) { this.stream = stream; this.state = 'inactive'; this.mimeType = 'audio/wav'; this.ondataavailable = null; this.onstop = null; } start() { this.state = 'recording'; const self = this; setTimeout(function () { try { const bin = atob(window.__AUDIO_B64); const u8 = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i); if (self.ondataavailable) self.ondataavailable({ data: new Blob([u8], { type: 'audio/wav' }) }); } catch (e) {} }, 260); } stop() { if (this.state !== 'recording') return; this.state = 'inactive'; const self = this; setTimeout(function () { if (self.onstop) self.onstop(); }, 160); } } window.MediaRecorder = FakeMR; return true; })()");
  await waitFor("!!document.getElementById('rcExpected') && !!document.getElementById('readingRecBtn')", 5000);
  await ev("(() => { const e = document.getElementById('rcExpected'); e.value = 'I am a final year computer science student from Pune.'; e.dispatchEvent(new Event('input', { bubbles: true })); const t = document.getElementById('rcTargetWpm'); t.value = '150'; t.dispatchEvent(new Event('change', { bubbles: true })); return { expected: voiceLabState.readingExpected, target: voiceLabState.readingTargetWpm }; })()");
  await ev("document.getElementById('readingRecBtn').click()");
  const recStarted = await waitFor("vcState && vcState.kind === 'reading' && document.getElementById('readingRecBtn').textContent === 'Stop and score'", 5000);
  await sleep(450);
  await ev("vcState.started = Date.now() - 3600; document.getElementById('readingRecBtn').click()");
  const readResultOk = await waitFor("!!document.getElementById('readingResult')", 22000);
  await sleep(300);
  const read1 = await ev("({ text: (document.getElementById('readingResult') || {}).textContent ? document.getElementById('readingResult').textContent.replace(/\\s+/g, ' ').trim().slice(0, 800) : '', chips: [...document.querySelectorAll('#readingResult .today-chip')].map(c => c.textContent), feedback: ((document.querySelector('#readingResult .today-empty') || {}).textContent || ''), coachCalled: window.__calls.some(c => c.u.indexOf('/api/reading/coach') === 0 && c.m === 'POST' && c.body && /computer science student from Pune/.test(c.body.expected || '')) })");
  check('Reading coach records through MediaRecorder, transcribes with real Parakeet, and scores the exact passage 100% at a natural pace',
    recStarted && readResultOk && read1.coachCalled && /Accuracy: 100%/.test(read1.text) && /Matched: 10 of 10/.test(read1.text) && /Pace: 1[0-9][0-9] wpm/.test(read1.text) && /natural/.test(read1.text) && /Every word matched the passage/.test(read1.feedback),
    JSON.stringify(read1));
  await shot('reading-result-light');
  await ev("document.getElementById('readingClearBtn').click()");
  await waitFor("!document.getElementById('readingResult')", 4000);
  // Voice memo recap
  await waitFor("!!document.getElementById('recapRecBtn')", 5000);
  await ev("document.getElementById('recapRecBtn').click()");
  const memoStarted = await waitFor("vcState && vcState.kind === 'recap' && /Stop memo/.test(document.getElementById('recapRecBtn').textContent || '')", 5000);
  await sleep(450);
  await ev("document.getElementById('recapRecBtn').click()");
  const memoDone = await waitFor("!vcState && /final year computer science student from Pune/.test(document.querySelector('#voiceLabExtras .reading-result') ? document.querySelector('#voiceLabExtras .reading-result').textContent : '')", 22000);
  await sleep(350);
  const recaps1 = await apiGet('/api/recaps');
  const memoUI = await ev("({ result: (document.querySelector('#voiceLabExtras .reading-result') || {}).textContent ? document.querySelector('#voiceLabExtras .reading-result').textContent.replace(/\\s+/g, ' ').trim().slice(0, 400) : '', rows: [...document.querySelectorAll('#voiceLabExtras .today-list .pr-row')].map(r => r.textContent.replace(/\\s+/g, ' ').trim().slice(0, 160)) })");
  check('Record voice memo transcribes through Parakeet, structures the recap, saves it to Postgres and lists it under Saved recaps with Show/Delete',
    memoStarted && memoDone && recaps1.recaps.length === 1 && /final year computer science student from Pune/.test(recaps1.recaps[0].title || '') && /final year computer science student from Pune/.test(memoUI.result) && memoUI.rows.length === 1 && memoUI.rows[0].indexOf('final year computer science') !== -1,
    JSON.stringify({ memoStarted, memoDone, recaps1, memoUI }));
  // Text recap + empty validation + delete
  await waitFor("!!document.getElementById('recapText') && !!document.getElementById('recapTextBtn')", 5000);
  await ev("(() => { const e = document.getElementById('recapText'); e.value = 'Today we decided to use spaced repetition. I am still confused about mitosis. Next time I need to review meiosis.'; e.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  await ev("document.getElementById('recapTextBtn').click()");
  const textRecapOk = await waitFor("/Today we decided to use spaced repetition/.test(document.querySelector('#voiceLabExtras .reading-result') ? document.querySelector('#voiceLabExtras .reading-result').textContent : '') && /I am still confused about mitosis/.test(document.querySelector('#voiceLabExtras .reading-result').textContent || '')", 9000);
  await sleep(450);
  const recaps2 = await apiGet('/api/recaps');
  const textUI = await ev("({ result: document.querySelector('#voiceLabExtras .reading-result').textContent.replace(/\\s+/g, ' ').trim().slice(0, 500), rows: [...document.querySelectorAll('#voiceLabExtras .today-list .pr-row')].length, textarea: document.getElementById('recapText').value })");
  check('Turn into notes structures decisions + loose ends, saves a second recap, clears the textarea and shows both saved rows',
    textRecapOk && recaps2.recaps.length === 2 && /decided to use spaced repetition/.test(recaps2.recaps[0].transcript || '') && Array.isArray(recaps2.recaps[0].decisions) && recaps2.recaps[0].decisions.length === 1 && recaps2.recaps[0].loose_ends.length === 2 && textUI.rows === 2 && textUI.textarea === '',
    JSON.stringify({ textRecapOk, recaps2, textUI }));
  await ev("(() => { const e = document.getElementById('recapText'); e.value = '   '; e.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('recapTextBtn').click(); return true; })()");
  const toastEmpty = await waitFor("/Say or type a few notes first/.test((document.getElementById('toast') || {}).textContent || '')", 4000);
  await ev("[...document.querySelectorAll('#voiceLabExtras .today-list .pr-row')].find(r => r.textContent.indexOf('spaced repetition') !== -1 || r.textContent.indexOf('final year computer science') !== -1).querySelectorAll('.pg-btn')[1].click()");
  await sleep(200);
  // delete both via the visible Delete buttons (first row each time)
  await waitFor("document.querySelectorAll('#voiceLabExtras .today-list .pr-row').length === 2", 4000);
  await ev("(() => { const rows = [...document.querySelectorAll('#voiceLabExtras .today-list .pr-row')]; const row = rows.find(r => [...r.querySelectorAll('.pg-btn')].some(b => b.textContent === 'Delete')); [...row.querySelectorAll('.pg-btn')].find(b => b.textContent === 'Delete').click(); return true; })()");
  await waitFor("document.querySelectorAll('#voiceLabExtras .today-list .pr-row').length === 1", 5000);
  await ev("(() => { const rows = [...document.querySelectorAll('#voiceLabExtras .today-list .pr-row')]; const row = rows.find(r => [...r.querySelectorAll('.pg-btn')].some(b => b.textContent === 'Delete')); [...row.querySelectorAll('.pg-btn')].find(b => b.textContent === 'Delete').click(); return true; })()");
  await waitFor("!document.querySelector('#voiceLabExtras .today-list .pr-row')", 5000);
  const recaps3 = await apiGet('/api/recaps');
  const noRecaps = await ev("({ saved: /Saved recaps/.test(document.getElementById('voiceLabExtras').textContent || ''), text: document.getElementById('voiceLabExtras').textContent.includes('saved recaps') })");
  check('Empty recap is rejected with a toast and saved recaps delete through DELETE /api/recaps/:id until none remain',
    toastEmpty && recaps3.recaps.length === 0 && !noRecaps.saved, JSON.stringify({ toastEmpty, recaps3, noRecaps }));

  // ── 4. Chat Save word + transliteration helper + vocabulary notebook ──
  await ev("navigatePage('tutor')");
  await waitFor("document.querySelectorAll('.history-item').length >= 10", 7000); await sleep(300);
  await ev("document.querySelector('.history-item[data-id=\"qa-habits-chat\"] .history-open').click()");
  const histChatOk = await waitFor("!!document.querySelector('#thread .reply-vocab')", 8000); await sleep(300);
  await ev("document.querySelector('#thread .reply-vocab').click()");
  const quickBarOk = await waitFor("!!document.getElementById('vocabQuickBar') && !document.getElementById('vocabQuickBar').hidden", 5000);
  await ev("(() => { const ins = document.querySelectorAll('#vocabQuickBar input.vocab-quick-input'); ins[0].value = 'osmosis'; ins[0].dispatchEvent(new Event('input', { bubbles: true })); ins[1].value = 'water moves across a membrane'; ins[1].dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  await ev("document.getElementById('vocabQuickSaveBtn').click()");
  const quickSaved = await waitFor("/Saved \"osmosis\" to vocabulary/.test((document.getElementById('toast') || {}).textContent || '') && document.getElementById('vocabQuickBar').hidden", 7000);
  await sleep(250);
  const vocab1 = await apiGet('/api/vocab');
  const e1 = (vocab1.entries || []).find(e => e.term === 'osmosis') || {};
  const rq2 = await apiGet('/api/review?mode=all&kind=flashcard&limit=5');
  check('Save word from a chat reply posts session/message linkage, opens the quick-add bar, saves a chat-sourced vocabulary entry and pushes a flashcard review item',
    histChatOk && quickBarOk && quickSaved && e1.source === 'chat' && e1.source_session_id === 'qa-habits-chat' && e1.source_message_id === seed.assistant && e1.meaning === 'water moves across a membrane' && e1.due === true && (rq2.items || []).some(it => it.prompt === 'osmosis'),
    JSON.stringify({ histChatOk, quickBarOk, quickSaved, e1, rq2 }));
  // Transliteration helper on the composer (Ctrl/Cmd+Shift+T)
  await ev("(() => { const inp = document.getElementById('input'); inp.focus(); inp.value = 'namaste'; inp.setSelectionRange(0, 7); inp.dispatchEvent(new Event('input', { bubbles: true })); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'T', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true })); return true; })()");
  const trBarOk = await waitFor("!!document.getElementById('translitBar') && !document.getElementById('translitBar').hidden && document.querySelectorAll('#translitBar .pg-btn').length >= 2", 6000);
  const tr0 = await ev("({ text: document.getElementById('translitBar').textContent.replace(/\\s+/g, ' ').trim().slice(0, 200), btns: [...document.querySelectorAll('#translitBar .pg-btn')].map(b => b.textContent) })");
  await ev("(() => { const b = [...document.querySelectorAll('#translitBar .pg-btn')].find(x => /नमस्ते/.test(x.textContent)); b.click(); return true; })()");
  const trApplied = await waitFor("document.getElementById('input').value === 'नमस्ते' && document.getElementById('translitBar').hidden", 5000);
  check('Ctrl/Cmd+Shift+T opens the transliteration bar on the composer, lists Devanagari candidates and replaces the selected text with the chosen suggestion',
    trBarOk && /नमस्ते/.test(tr0.text) && tr0.btns.length >= 2 && trApplied, JSON.stringify({ trBarOk, tr0, trApplied, value: await ev("document.getElementById('input').value") }));
  await ev("(() => { const inp = document.getElementById('input'); inp.value = ''; inp.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  // Vocabulary notebook in Study library
  await ev("navigatePage('library')");
  const libVocab = await waitFor("document.body.dataset.page === 'library' && !!document.getElementById('vocabCard') && /osmosis/.test(document.getElementById('vocabCard').textContent || '')", 9000);
  await sleep(300);
  const voc0 = await ev("({ title: (document.querySelector('#vocabCard .pg-card-title') || {}).textContent, row: [...document.querySelectorAll('#vocabCard .today-list .pr-row')].map(r => r.textContent.replace(/\\s+/g, ' ').trim()), dueBtn: document.getElementById('vocabDueToggle').textContent })");
  await ev("document.querySelector('#vocabCard button[aria-label=\"Good: osmosis\"]').click()");
  const graded = await waitFor("/reviewed 1x/.test(document.getElementById('vocabCard').textContent || '')", 7000); await sleep(250);
  const vocab2 = await apiGet('/api/vocab');
  const e2 = (vocab2.entries || []).find(e => e.term === 'osmosis') || {};
  await ev("document.getElementById('vocabDueToggle').click()");
  const dueEmpty = await waitFor("/Nothing due right now/.test(document.getElementById('vocabCard').textContent || '')", 6000);
  await ev("document.getElementById('vocabDueToggle').click()");
  await waitFor("/osmosis/.test(document.getElementById('vocabCard').textContent || '')", 6000);
  check('Vocabulary notebook lists the due chat word, Good grades it through SM-2 (reps 1, no longer due), and the Review due filter shows the empty hint',
    libVocab && voc0.title === 'Vocabulary notebook' && voc0.row.some(r => r.indexOf('osmosis') !== -1 && r.indexOf('water moves across a membrane') !== -1 && r.indexOf('chat') !== -1 && r.indexOf('due') !== -1) && graded && e2.reps === 1 && e2.last_grade === 'good' && e2.due === false && dueEmpty,
    JSON.stringify({ libVocab, voc0, graded, e2, dueEmpty }));
  // Devanagari helper + manual XSS-safe add + delete
  await waitFor("!!document.getElementById('vocabTermInput')", 5000);
  await ev("(() => { const t = document.getElementById('vocabTermInput'); t.value = 'dhanyavaad'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('vocabTranslitBtn').click(); return true; })()");
  const devaOk = await waitFor("/धन्यवाद/.test(document.getElementById('vocabTermInput').value || '')", 6000);
  const devaToast = await ev("(document.getElementById('toast') || {}).textContent || ''");
  const XSS_TERM = '<img src=x onerror="window.__xss=1"> turgor';
  await ev("(() => { const t = document.getElementById('vocabTermInput'); const m = document.getElementById('vocabMeaningInput'); t.value = " + JSON.stringify(XSS_TERM) + "; t.dispatchEvent(new Event('input', { bubbles: true })); m.value = 'pressure inside plant cells'; m.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('vocabSaveBtn').click(); return true; })()");
  const xssSaved = await waitFor("/Saved to vocabulary notebook/.test((document.getElementById('toast') || {}).textContent || '')", 7000);
  await sleep(500);
  const voc2 = await ev("({ rows: [...document.querySelectorAll('#vocabCard .today-list .pr-row')].map(r => r.textContent.replace(/\\s+/g, ' ').trim()), imgs: document.querySelectorAll('#vocabCard .today-list img').length, xss: window.__xss })");
  await ev("(() => { const row = [...document.querySelectorAll('#vocabCard .today-list .pr-row')].find(r => /turgor/.test(r.textContent)); [...row.querySelectorAll('.pg-btn')].find(b => b.textContent === 'Delete').click(); return true; })()");
  await waitFor("![...document.querySelectorAll('#vocabCard .today-list .pr-row')].some(r => /turgor/.test(r.textContent))", 6000);
  await ev("document.querySelector('#vocabCard button[aria-label=\"Delete word osmosis\"]').click()");
  const vocEmpty = await waitFor("/No saved words yet/.test(document.getElementById('vocabCard').textContent || '')", 6000);
  const vocab3 = await apiGet('/api/vocab');
  check('Devanagari helper turns romanized text into धन्यवाद, manual words render XSS-safely as text, and deleting every word empties the notebook',
    devaOk && /Suggestions:/.test(devaToast) && xssSaved && voc2.rows.some(r => r.indexOf('<img src=x') !== -1 && r.indexOf('manual') !== -1) && voc2.imgs === 0 && voc2.xss === undefined && vocEmpty && vocab3.total === 0,
    JSON.stringify({ devaOk, devaToast, xssSaved, voc2, vocEmpty, vocab3 }));

  // ── 5. Language card: UI language, persistence, manifest lang, practice prefs, voice pack ──
  await ev("navigatePage('settings')");
  const setLangReady = await waitFor("document.body.dataset.page === 'settings' && !!document.getElementById('settingUILanguage') && !!document.getElementById('settingVoiceLanguage')", 9000); await sleep(300);
  const lang0 = await ev("({ cards: [...document.querySelectorAll('#pageSettings .pg-card > .pg-card-title')].map(t => t.textContent), langs: [...document.getElementById('settingUILanguage').options].map(o => o.value), voice: [...document.getElementById('settingVoiceLanguage').options].map(o => o.value), value: document.getElementById('settingUILanguage').value, target: document.getElementById('settingTargetLanguage').value, level: document.getElementById('settingLanguageLevel').value })");
  check('Settings renders the Language card with 11 cards in order, 4 UI languages, 4 voice-language packs and beginner defaults',
    setLangReady && lang0.cards.length === 11 && lang0.cards[1] === 'Language' && lang0.cards[10] === 'About you & memory' && lang0.langs.join(',') === 'en,hi,mr,es' && lang0.voice.join(',') === 'en,hi,mr,es' && lang0.value === 'en' && lang0.target === '' && lang0.level === 'beginner',
    JSON.stringify(lang0));
  await ev("(() => { const s = document.getElementById('settingUILanguage'); s.value = 'hi'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const hiUi = await waitFor("document.querySelector('.side-nav-item[data-page-link=\"tutor\"] .side-nav-label').textContent === 'ट्यूटर' && document.getElementById('newChat').textContent === 'नई चैट' && document.getElementById('input').getAttribute('placeholder') === 'कुछ भी पूछें…' && document.documentElement.lang === 'hi'", 7000);
  const hiState = await ev("({ nav: document.querySelector('.side-nav-item[data-page-link=\"tutor\"] .side-nav-label').textContent, nc: document.getElementById('newChat').textContent, ph: document.getElementById('input').getAttribute('placeholder'), lang: document.documentElement.lang, dir: document.documentElement.dir, local: localStorage.getItem('zivo-ui-language'), i18n: window.ZivoI18n.current(), dictRtl: window.ZivoI18n.dirFor('ar') })");
  let profHi = {};
  for (let i = 0; i < 25; i++) { profHi = (await apiGet('/api/profile')).profile || {}; if (profHi.ui_language === 'hi') break; await sleep(120); }
  const manifestHi = await apiGet('/manifest.webmanifest');
  check('Choosing हिन्दी updates nav, New chat, composer placeholder and html lang live, saves ui_language to the profile, and serves the manifest with lang hi',
    hiUi && hiState.nav === 'ट्यूटर' && hiState.nc === 'नई चैट' && hiState.ph === 'कुछ भी पूछें…' && hiState.lang === 'hi' && hiState.dir === 'ltr' && hiState.local === 'hi' && hiState.i18n === 'hi' && hiState.dictRtl === 'rtl' && profHi.ui_language === 'hi' && manifestHi.lang === 'hi' && manifestHi.dir === 'ltr',
    JSON.stringify({ hiUi, hiState, profHi, manifestHi }));
  // Reload: localStorage keeps Hindi; then clear localStorage and confirm profile pref restores it
  await c.load('light');
  const hiReload = await waitFor("document.querySelector('.side-nav-item[data-page-link=\"tutor\"] .side-nav-label').textContent === 'ट्यूटर' && document.documentElement.lang === 'hi'", 7000);
  await ev("localStorage.removeItem('zivo-ui-language'); location.reload(); true");
  await c.waitReady(); await sleep(300);
  const hiFromProfile = await waitFor("document.querySelector('.side-nav-item[data-page-link=\"tutor\"] .side-nav-label').textContent === 'ट्यूटर' && localStorage.getItem('zivo-ui-language') === 'hi'", 7000);
  check('UI language persists across reload from localStorage and is restored from the saved profile when localStorage is cleared',
    hiReload && hiFromProfile, JSON.stringify({ hiReload, hiFromProfile }));
  await ev("navigatePage('settings')");
  await waitFor("document.body.dataset.page === 'settings' && !!document.getElementById('settingUILanguage')", 8000); await sleep(250);
  await ev("(() => { const s = document.getElementById('settingUILanguage'); s.value = 'en'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const enBack = await waitFor("document.querySelector('.side-nav-item[data-page-link=\"tutor\"] .side-nav-label').textContent === 'Tutor' && document.getElementById('newChat').textContent === 'New chat' && document.documentElement.lang === 'en'", 7000);
  let profEn = {};
  for (let i = 0; i < 25; i++) { profEn = (await apiGet('/api/profile')).profile || {}; if (profEn.ui_language === 'en') break; await sleep(120); }
  const enState = await ev("({ local: localStorage.getItem('zivo-ui-language'), i18n: window.ZivoI18n.current(), lang: document.documentElement.lang })");
  const manifestEn = await apiGet('/manifest.webmanifest');
  check('Switching back to English restores nav/placeholder, removes the stored locale, saves ui_language en and serves an English manifest',
    enBack && enState.local === null && enState.i18n === 'en' && enState.lang === 'en' && profEn.ui_language === 'en' && manifestEn.lang === 'en', JSON.stringify({ enBack, enState, profEn, manifestEn }));
  // Language practice + voice language prefs
  await waitFor("!!document.getElementById('settingTargetLanguage') && !!document.getElementById('settingVoiceLanguage')", 5000);
  await ev("(() => { document.getElementById('settingTargetLanguage').value = 'Spanish'; document.getElementById('settingLanguageLevel').value = 'intermediate'; document.getElementById('settingLanguagePracticeSave').click(); return true; })()");
  const practiceToast = await waitFor("/Language practice: Spanish/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let profSp = {};
  for (let i = 0; i < 25; i++) { profSp = (await apiGet('/api/profile')).profile || {}; if (profSp.target_language === 'Spanish') break; await sleep(120); }
  await ev("(() => { document.getElementById('settingTargetLanguage').value = ''; document.getElementById('settingLanguagePracticeSave').click(); return true; })()");
  const practiceOff = await waitFor("/Language practice off/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let profOff = {};
  for (let i = 0; i < 25; i++) { profOff = (await apiGet('/api/profile')).profile || {}; if (profOff.target_language === '') break; await sleep(120); }
  await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'hi'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const voiceToast = await waitFor("/Voice language: Hindi/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let profHiVoice = {};
  for (let i = 0; i < 25; i++) { profHiVoice = (await apiGet('/api/profile')).profile || {}; if (profHiVoice.voice_language === 'hi') break; await sleep(120); }
  await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'en'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  await sleep(300);
  check('Language practice saves target language + level, turns off cleanly when cleared, and the spoken voice language saves Hindi then returns to English',
    practiceToast && profSp.target_language === 'Spanish' && profSp.language_level === 'intermediate' && practiceOff && profOff.target_language === '' && voiceToast && profHiVoice.voice_language === 'hi' && profHiVoice.tts_voice === '',
    JSON.stringify({ practiceToast, profSp, practiceOff, profOff, voiceToast, profHiVoice }));
  // Spoken voice picker: choices follow the voice language pack, save tts_voice, and survive reload.
  await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'hi'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const vpHindiToast = await waitFor("/Voice language: Hindi/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let vpHi = {};
  for (let i = 0; i < 25; i++) { vpHi = (await apiGet('/api/profile')).profile || {}; if (vpHi.voice_language === 'hi' && vpHi.tts_voice === '') break; await sleep(120); }
  const vpHiUiOk = await waitFor("document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2 && [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice).join(',') === 'Chloe,Milo' && document.querySelector('#setVoiceRow [data-voice-choice=\"Chloe\"]').classList.contains('is-selected')", 6000);
  const vpHiUi = await ev("({ choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
  await ev("document.querySelector('#setVoiceRow [data-voice-choice=\"Milo\"]').click(); true");
  const vpMiloToast = await waitFor("/Voice set to Milo/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let vpMilo = {};
  for (let i = 0; i < 25; i++) { vpMilo = (await apiGet('/api/profile')).profile || {}; if (vpMilo.voice_language === 'hi' && vpMilo.tts_voice === 'Milo') break; await sleep(120); }
  const vpMiloUi = await ev("({ selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), pressed: [...document.querySelectorAll('#setVoiceRow [data-voice-choice][aria-pressed=\"true\"]')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
  await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'es'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const vpEsToast = await waitFor("/Voice language: Spanish/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let vpEs = {};
  for (let i = 0; i < 25; i++) { vpEs = (await apiGet('/api/profile')).profile || {}; if (vpEs.voice_language === 'es' && vpEs.tts_voice === '') break; await sleep(120); }
  const vpEsUiOk = await waitFor("!!document.getElementById('setVoiceFallback') && document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 0", 6000);
  const vpEsUi = await ev("({ fallback: (document.getElementById('setVoiceFallback') || {}).textContent || '', now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
  await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'en'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const vpEnToast = await waitFor("/Voice language: English/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let vpEn = {};
  for (let i = 0; i < 25; i++) { vpEn = (await apiGet('/api/profile')).profile || {}; if (vpEn.voice_language === 'en' && vpEn.tts_voice === '') break; await sleep(120); }
  const vpEnUiOk = await waitFor("document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 4 && document.querySelector('#setVoiceRow [data-voice-choice=\"Mia\"]').classList.contains('is-selected')", 6000);
  const vpEnUi = await ev("({ choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice) })");
  await ev("document.querySelector('#setVoiceRow [data-voice-choice=\"Dean\"]').click(); true");
  const vpDeanToast = await waitFor("/Voice set to Dean/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let vpDean = {};
  for (let i = 0; i < 25; i++) { vpDean = (await apiGet('/api/profile')).profile || {}; if (vpDean.voice_language === 'en' && vpDean.tts_voice === 'Dean') break; await sleep(120); }
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length >= 10", 9000); await sleep(300);
  await ev("navigatePage('settings')");
  const vpReloadOk = await waitFor("document.body.dataset.page === 'settings' && document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 4 && document.querySelector('#setVoiceRow [data-voice-choice=\"Dean\"]').classList.contains('is-selected')", 9000);
  const vpReload = await ev("({ choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
  check('Spoken voice picker follows the voice pack, saves tts_voice (Milo for Hindi, Dean for English), shows the Spanish fallback note, and restores the saved voice after reload',
    vpHindiToast && vpHi.voice_language === 'hi' && vpHi.tts_voice === '' && vpHiUiOk && vpHiUi.choices.join(',') === 'Chloe,Milo' && vpHiUi.selected.join(',') === 'Chloe' && /Chloe/.test(vpHiUi.now) &&
    vpMiloToast && vpMilo.voice_language === 'hi' && vpMilo.tts_voice === 'Milo' && vpMiloUi.selected.join(',') === 'Milo' && vpMiloUi.pressed.join(',') === 'Milo' && /Milo/.test(vpMiloUi.now) &&
    vpEsToast && vpEs.voice_language === 'es' && vpEs.tts_voice === '' && vpEsUiOk && /No Spanish voice is available yet/.test(vpEsUi.fallback) && /English voice/.test(vpEsUi.fallback) && vpEsUi.now === '' &&
    vpEnToast && vpEn.voice_language === 'en' && vpEn.tts_voice === '' && vpEnUiOk && vpEnUi.choices.join(',') === 'Mia,Chloe,Milo,Dean' && vpEnUi.selected.join(',') === 'Mia' &&
    vpDeanToast && vpDean.voice_language === 'en' && vpDean.tts_voice === 'Dean' && vpReloadOk && vpReload.selected.join(',') === 'Dean' && /Dean/.test(vpReload.now),
    JSON.stringify({ vpHindiToast, vpHi, vpHiUiOk, vpHiUi, vpMiloToast, vpMilo, vpMiloUi, vpEsToast, vpEs, vpEsUiOk, vpEsUi, vpEnToast, vpEn, vpEnUiOk, vpEnUi, vpDeanToast, vpDean, vpReloadOk, vpReload }));

  // ── 6. Progress: Today's Three, focus sprint (incl. Escape + resume), rhythm apply, weekly review ──
  await ev("navigatePage('progress')");
  const progReady = await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayCard') && !!document.getElementById('rhythmCard') && !!document.getElementById('weeklyReviewCard') && document.querySelectorAll('#rhythmCard .rhythm-bar').length === 24 && document.querySelectorAll('#todayThreeList .today-three-item').length === 3 && !!document.getElementById('weeklySaveBtn')", 12000);
  await sleep(400);
  const p0 = await ev("({ bars: document.querySelectorAll('#rhythmCard .rhythm-bar').length, barsPeak: document.querySelectorAll('#rhythmCard .rhythm-bar.is-peak').length, three: [...document.querySelectorAll('#todayThreeList .today-three-item')].map(li => ({ title: (li.querySelector('.today-three-title') || {}).textContent || '', check: !!li.querySelector('.today-three-check'), pressed: li.querySelector('.today-three-check').getAttribute('aria-pressed'), action: (li.querySelector('.pg-btn') || {}).textContent || '' })), rhythmText: document.getElementById('rhythmCard').textContent.replace(/\\s+/g, ' ').trim().slice(0, 520), apply: { disabled: document.getElementById('rhythmApplyBtn').disabled, text: document.getElementById('rhythmApplyBtn').textContent }, plist: { href: document.getElementById('rhythmPlistLink') ? document.getElementById('rhythmPlistLink').getAttribute('href') : null }, focusBtns: ['focusStart25', 'focusStart50'].filter(id => !!document.getElementById(id)), planSel: !!document.getElementById('focusPlanSelect'), weekly: { goalOpts: [...document.getElementById('weeklyGoalSelect').options].map(o => o.textContent), missed: document.getElementById('weeklyReviewCard').textContent.replace(/\\s+/g, ' ').trim().slice(0, 600), conf: document.querySelectorAll('#weeklyReviewCard .conf-chip').length } })");
  const dig1 = await apiGet('/api/digest');
  const sched1 = await apiGet('/api/schedule');
  check('Progress renders Today\'s Three (3 tickable items), reliable 21:00 rhythm suggestion after 10 seeded sessions, 25/50 min focus buttons with plan selector, and weekly review with goal option + missed wrong quiz',
    progReady && p0.bars === 24 && p0.barsPeak === 1 && p0.three.length === 3 && p0.three.every(t => t.check && t.pressed === 'false' && t.title && t.action) && p0.three.some(t => /wobbly topic|Why does ice float/i.test(t.title)) &&
    /You study most around 21:00 local time/.test(p0.rhythmText) && /Current schedule: digest 08:30/.test(p0.rhythmText) && /Suggested: digest 21:30/.test(p0.rhythmText) && p0.apply.disabled === false && p0.apply.text === 'Use suggested timing' &&
    p0.plist.href === null && !document.getElementById('rhythmPlistLink') && p0.focusBtns.length === 2 && p0.planSel && p0.weekly.goalOpts.includes('Biology final') && p0.weekly.missed.includes('Why does ice float on water?') && /1 miss/.test(p0.weekly.missed) && p0.weekly.conf === 5 &&
    dig1.todays_three.length === 3 && dig1.streak && dig1.streak.current >= 1 && sched1.rhythm.reliable === true && sched1.rhythm.peak_hour === 21,
    JSON.stringify({ progReady, p0, dig1: { three: dig1.todays_three, streak: dig1.streak }, sched: { reliable: sched1.rhythm && sched1.rhythm.reliable, peak: sched1.rhythm && sched1.rhythm.peak_hour } }));
  // tick first + persistence
  const firstKey = (dig1.todays_three || [])[0].key;
  await ev("document.querySelector('#todayThreeList .today-three-check').click()");
  const ticked = await waitFor("document.querySelector('#todayThreeList .today-three-item').classList.contains('is-done') && document.querySelector('#todayThreeList .today-three-check').getAttribute('aria-pressed') === 'true'", 5000); await sleep(300);
  const dig2 = await apiGet('/api/digest');
  const afterTick = dig2.todays_three.find(t => t.key === firstKey) || {};
  check('Ticking a Today\'s Three item marks it done, posts /api/today/task and persists the done flag in the digest',
    ticked && afterTick.done === true, JSON.stringify({ ticked, firstKey, afterTick }));
  // repick
  const keysBefore = dig2.todays_three.map(t => t.key).join(',');
  await ev("document.getElementById('todayRepickBtn').click()");
  const repickToast = await waitFor("/Fresh picks for today/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  let dig3 = {};
  for (let i = 0; i < 20; i++) { dig3 = await apiGet('/api/digest'); if (dig3.todays_three.map(t => t.key).join(',') !== keysBefore) break; await sleep(120); }
  await sleep(300);
  const p1 = await ev("({ three: document.querySelectorAll('#todayThreeList .today-three-item').length, curiosity: [...document.querySelectorAll('#todayThreeList .today-three-title')].map(x => x.textContent) })");
  check('Re-pick rotates today\'s pick, shows a toast, and the digest + UI update with a new curiosity key while keeping three items',
    repickToast && dig3.todays_three.length === 3 && dig3.todays_three.map(t => t.key).join(',') !== keysBefore && p1.three === 3 && p1.curiosity.some(t => /Curiosity/.test(t || '')),
    JSON.stringify({ repickToast, keysBefore, afterKeys: dig3.todays_three.map(t => t.key), p1 }));
  // focus sprint with plan item
  await ev("(() => { const s = document.getElementById('focusPlanSelect'); s.value = " + JSON.stringify(String(seed.plan)) + "; document.getElementById('focusStart25').click(); return true; })()");
  const fOpen = await waitFor("!document.getElementById('focusOverlay').hidden && document.getElementById('focusTitle').textContent === 'Focus: Review cell cycle' && !!document.getElementById('focusTime') && !!document.getElementById('focusFinishBtn')", 7000); await sleep(350);
  const f0 = await ev("({ title: document.getElementById('focusTitle').textContent, sub: document.getElementById('focusSub').textContent, time: document.getElementById('focusTime').textContent, hint: document.getElementById('focusTargetHint').textContent, focused: document.activeElement && document.activeElement.id, track: !!document.getElementById('focusFill') })");
  check('25 min focus sprint starts on the chosen plan item: overlay focuses close, shows count-up clock, target hint, progress track and note field',
    fOpen && /25-minute block/.test(f0.sub) && /^\d{2}:\d{2}$/.test(f0.time) && /Count-up · target 25 min/.test(f0.hint) && f0.focused === 'focusCloseBtn' && f0.track && !!await ev("!!document.getElementById('focusNote')"), JSON.stringify(f0));
  await ev("(() => { const n = document.getElementById('focusNote'); n.value = 'Finished cell cycle review'; n.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  await sleep(1100);
  await ev("document.getElementById('focusFinishBtn').click()");
  const fDebrief = await waitFor("document.getElementById('focusTitle').textContent === 'Session debrief' && !!document.querySelector('#focusBody .focus-time') && !!document.getElementById('focusDoneBtn')", 7000); await sleep(250);
  const f1 = await ev("({ body: document.getElementById('focusBody').textContent.replace(/\\s+/g, ' ').trim().slice(0, 500), done: !!document.getElementById('focusDoneBtn'), planDone: !!document.getElementById('focusPlanDoneBtn') })");
  const focCur1 = await apiGet('/api/focus/current');
  const focDb1 = JSON.parse(dbRaw("import json,history_db as h\nwith h._connect() as conn:\n  r=conn.execute('SELECT * FROM focus_sessions ORDER BY id ASC LIMIT 1').fetchone()\n  print(json.dumps({'n': conn.execute('SELECT count(*) AS c FROM focus_sessions').fetchone()['c'], 'min': r['duration_min'], 'note': r['note'], 'plan': r['plan_item_id'], 'ended': r['ended_at'] is not None}))"));
  await ev("document.getElementById('focusDoneBtn').click()");
  await waitFor("document.getElementById('focusOverlay').hidden", 4000); await sleep(350);
  check('Finish and see debrief shows a calm wrapped-up debrief, persists elapsed/minutes/note/plan link and clears the active sprint',
    fDebrief && f1.done && /Wrapped up early/.test(f1.body) && /Come back for one short review or quick check when you are ready/.test(f1.body) && /Plan item: Review cell cycle/.test(f1.body) && f1.planDone &&
    focCur1.session === null && focDb1.n === 1 && focDb1.min === 25 && focDb1.note === 'Finished cell cycle review' && focDb1.plan === seed.plan && focDb1.ended,
    JSON.stringify({ fDebrief, f1, focCur1, focDb1 }));
  // 50 min sprint → Escape keeps it active → reload shows Resume → finish
  await ev("(() => { const s = document.getElementById('focusPlanSelect'); if (s) s.value = ''; document.getElementById('focusStart50').click(); return true; })()");
  const f50 = await waitFor("!document.getElementById('focusOverlay').hidden && /50-minute block/.test(document.getElementById('focusSub').textContent || '')", 7000); await sleep(200);
  await ev("document.getElementById('focusOverlay').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))");
  await waitFor("document.getElementById('focusOverlay').hidden", 4000); await sleep(350);
  const resume1 = await ev("({ has: !!document.getElementById('focusResumeBtn'), text: (document.getElementById('focusResumeBtn') || {}).textContent || '' })");
  await c.load('light');
  await waitFor("!!document.getElementById('historyList') && document.querySelectorAll('.history-item').length >= 10", 9000); await sleep(250);
  await ev("navigatePage('progress')");
  const resume2Ok = await waitFor("!!document.getElementById('focusResumeBtn') && /Resume 50 min sprint/.test(document.getElementById('focusResumeBtn').textContent || '')", 10000); await sleep(200);
  await ev("document.getElementById('focusResumeBtn').click()");
  const fResumed = await waitFor("!document.getElementById('focusOverlay').hidden && /50-minute block/.test(document.getElementById('focusSub').textContent || '') && !!document.getElementById('focusFinishBtn')", 6000); await sleep(250);
  await ev("document.getElementById('focusFinishBtn').click()");
  const f50Done = await waitFor("document.getElementById('focusTitle').textContent === 'Session debrief' && !!document.getElementById('focusDoneBtn')", 7000);
  await ev("document.getElementById('focusDoneBtn').click()");
  await waitFor("document.getElementById('focusOverlay').hidden", 4000);
  const focCur2 = await apiGet('/api/focus/current');
  check('Escape leaves a 50 min sprint active, the card offers Resume 50 min sprint even after reload, and resuming + finishing completes the session',
    f50 && resume1.has && /Resume 50 min sprint/.test(resume1.text) && resume2Ok && fResumed && f50Done && focCur2.session === null,
    JSON.stringify({ f50, resume1, resume2Ok, fResumed, f50Done, focCur2 }));
  // Rhythm apply
  await waitFor("!!document.getElementById('rhythmApplyBtn') && !document.getElementById('rhythmApplyBtn').disabled", 9000); await sleep(300);
  await ev("document.getElementById('rhythmApplyBtn').click()");
  const applyToast = await waitFor("/Schedule updated to match your rhythm/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
  const sched2 = await apiGet('/api/schedule');
  const schedSet = sched2.settings || {};
  await waitFor("document.getElementById('rhythmApplyBtn').disabled && document.getElementById('rhythmApplyBtn').textContent === 'Already matched'", 6000); await sleep(200);
  const r1 = await ev("({ text: document.getElementById('rhythmCard').textContent.replace(/\\s+/g, ' ').trim().slice(0, 420) })");
  check('Use suggested timing saves digest 21:30 + plan blocks 21:00, re-renders as Already matched, and the schedule endpoint no longer serves a desktop scheduler file',
    applyToast && schedSet.digest_hour === 21 && schedSet.digest_minute === 30 && schedSet.plan_start_hour === 21 && /Current schedule: digest 21:30 · plan calendar blocks 21:00/.test(r1.text) &&
    (await fetch(APP + '/api/schedule/plist')).status === 404,
    JSON.stringify({ applyToast, schedSet, r1 }));
  // Weekly review (goal-specific, no plan refresh)
  await waitFor("!!document.getElementById('weeklyGoalSelect') && !!document.getElementById('weeklySaveBtn')", 8000); await sleep(300);
  await ev("(() => { const s = document.getElementById('weeklyGoalSelect'); s.value = " + JSON.stringify(String(seed.goal)) + "; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  await waitFor("document.getElementById('weeklyGoalSelect').value === " + JSON.stringify(String(seed.goal)), 6000); await sleep(500);
  const planBefore = await apiGet('/api/plan');
  await ev("(() => { const ta = document.getElementById('weeklyReflection'); ta.value = 'More active recall next week.'; ta.dispatchEvent(new Event('input', { bubbles: true })); const cb = document.getElementById('weeklyRefreshPlan'); if (cb.checked) cb.click(); const chips = document.querySelectorAll('#weeklyReviewCard .conf-chip'); chips[3].click(); return true; })()");
  await waitFor("document.querySelectorAll('#weeklyReviewCard .conf-chip')[3].classList.contains('is-active')", 4000);
  const wPre = await ev("({ conf: [...document.querySelectorAll('#weeklyReviewCard .conf-chip')].map(b => b.textContent + ':' + b.getAttribute('aria-pressed')), refl: document.getElementById('weeklyReflection').value, refresh: document.getElementById('weeklyRefreshPlan').checked, save: document.getElementById('weeklySaveBtn').disabled })");
  await ev("document.getElementById('weeklySaveBtn').click()");
  const weeklyToast = await waitFor("/Weekly review saved$/.test((document.getElementById('toast') || {}).textContent || '') || /Weekly review saved/.test((document.getElementById('toast') || {}).textContent || '')", 8000);
  const weeklyUi = await waitFor("/saved this week/.test(document.getElementById('weeklyReviewCard').textContent || '') && /Saved note: More active recall next week\\./.test(document.getElementById('weeklyReviewCard').textContent || '')", 8000); await sleep(400);
  const wApi = await apiGet('/api/weekly_review?goal_space_id=' + seed.goal);
  const planAfter = await apiGet('/api/plan');
  check('Weekly review saves confidence 4 + reflection for the chosen goal space without refreshing the plan, shows saved note + missed item, and persists after reload',
    wPre.save === false && wPre.conf[3] === '4 · Solid:true' && wPre.refl === 'More active recall next week.' && wPre.refresh === false && weeklyToast && weeklyUi &&
    wApi.review && wApi.review.confidence === 4 && wApi.review.reflection === 'More active recall next week.' && wApi.review.goal_space_id === seed.goal && wApi.review.plan_summary === null && (wApi.missed_items || []).length === 1 &&
    (planAfter.items || []).length === (planBefore.items || []).length,
    JSON.stringify({ wPre, weeklyToast, weeklyUi, wApi, planBefore: (planBefore.items || []).length, planAfter: (planAfter.items || []).length }));
  // reload → select goal → persisted chip + reflection
  await c.load('light'); await waitFor("document.querySelectorAll('.history-item').length >= 10", 9000); await ev("navigatePage('progress')");
  await waitFor("!!document.getElementById('weeklyGoalSelect') && !!document.getElementById('weeklySaveBtn')", 11000); await sleep(300);
  await ev("(() => { const s = document.getElementById('weeklyGoalSelect'); s.value = " + JSON.stringify(String(seed.goal)) + "; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
  const wPersist = await waitFor("document.getElementById('weeklyReflection').value === 'More active recall next week.' && document.querySelectorAll('#weeklyReviewCard .conf-chip')[3].classList.contains('is-active') && /saved this week/.test(document.getElementById('weeklyReviewCard').textContent || '')", 8000);
  check('After a reload, choosing the goal space reloads this week\'s saved confidence, reflection and saved-this-week state from Postgres',
    wPersist, JSON.stringify({ wPersist }));

  // ── 7. Responsive fit + flat UI audit on the new cards (Light + Dark) ──
  const overflowAudit = () => ev("(() => { const vw = innerWidth; const bad = [...document.querySelectorAll('body *')].filter(e => { if (e.closest('[hidden]')) return false; const cs = getComputedStyle(e); if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') return false; const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false; if (r.right <= vw + 2) return false; let p = e.parentElement; while (p) { const pcs = getComputedStyle(p); if (/(auto|scroll|hidden)/.test(pcs.overflowX) && p.getBoundingClientRect().right <= vw + 2) return false; p = p.parentElement; } return true; }).slice(0, 8).map(e => (e.id ? '#' + e.id : e.tagName + '.' + String(e.className || '').split(' ')[0]) + '@' + Math.round(e.getBoundingClientRect().right)); return { vw, sw: document.documentElement.scrollWidth, bad }; })()");
  const flatAudit = (selector) => ev("(() => { const roots = [...document.querySelectorAll(" + JSON.stringify(selector) + ")]; const bad = []; roots.forEach(root => { [root, ...root.querySelectorAll('*')].forEach(e => { const cs = getComputedStyle(e); const b1 = getComputedStyle(e, '::before'); const b2 = getComputedStyle(e, '::after'); if ((cs.backgroundImage && cs.backgroundImage.indexOf('gradient') !== -1) || (cs.boxShadow && cs.boxShadow !== 'none') || (cs.filter && cs.filter !== 'none') || (b1.backgroundImage && b1.backgroundImage.indexOf('gradient') !== -1) || (b2.backgroundImage && b2.backgroundImage.indexOf('gradient') !== -1)) bad.push((e.id ? '#' + e.id : e.tagName + '.' + String(e.className || '').split(' ')[0]) + ':' + cs.backgroundImage + ':' + cs.boxShadow + ':' + cs.filter); }); }); return bad.slice(0, 8); })()");
  await c.viewport(390, 844, true, 2);
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length >= 10", 9000); await sleep(300);
  const mob = {}, flatLight = {};
  await ev("navigatePage('speaking')"); await waitFor("document.querySelectorAll('#voiceLabExtras .pg-card-title').length === 4 && !/Loading voice lab/.test(document.getElementById('voiceLabExtras').textContent || '')", 10000); await sleep(400);
  mob.speaking = await overflowAudit(); flatLight.speaking = await flatAudit('#voiceLabExtras'); await shot('m-speaking-extras-light');
  await ev("navigatePage('library')"); await waitFor("!!document.getElementById('vocabCard') && /Vocabulary notebook/.test(document.getElementById('vocabCard').textContent || '') && !/Opening vocabulary/.test(document.getElementById('vocabCard').textContent || '')", 9000); await sleep(350);
  mob.library = await overflowAudit(); flatLight.library = await flatAudit('#vocabCard'); await shot('m-library-vocab-light');
  await ev("navigatePage('settings')"); await waitFor("!!document.getElementById('settingUILanguage') && !!document.getElementById('dataSummaryLine')", 9000); await sleep(350);
  mob.settings = await overflowAudit(); flatLight.settings = await flatAudit('#languageCard');
  await ev("navigatePage('progress')"); await waitFor("!!document.getElementById('todayCard') && !!document.getElementById('rhythmCard') && !!document.getElementById('weeklyReviewCard') && document.querySelectorAll('#rhythmCard .rhythm-bar').length === 24", 11000); await sleep(400);
  mob.progress = await overflowAudit(); flatLight.progress = await flatAudit('#todayCard, #reportCard, #rhythmCard, #weeklyReviewCard'); await shot('m-progress-habits-light');
  check('All four new surfaces fit a 390px phone without horizontal overflow (Speaking extras, Vocabulary notebook, Language card, Today/Rhythm/Weekly cards)',
    Object.values(mob).every(m => m.vw === 390 && m.sw <= m.vw + 2 && m.bad.length === 0), JSON.stringify(mob));
  check('Flat UI audit of the new cards in Light: no gradients, shadows or filters on Speaking extras, Vocabulary notebook, Language card, Today/Report/Rhythm/Weekly cards',
    Object.values(flatLight).every(a => a.length === 0), JSON.stringify(flatLight));
  // Dark theme audit + reload
  await c.load('dark');
  await waitFor("document.querySelectorAll('.history-item').length >= 10", 9000); await sleep(300);
  const flatDark = {};
  await ev("navigatePage('speaking')"); await waitFor("document.querySelectorAll('#voiceLabExtras .pg-card-title').length === 4 && !/Loading voice lab/.test(document.getElementById('voiceLabExtras').textContent || '')", 10000); await sleep(350);
  flatDark.speaking = await flatAudit('#voiceLabExtras');
  await ev("navigatePage('progress')"); await waitFor("!!document.getElementById('todayCard') && !!document.getElementById('rhythmCard') && !!document.getElementById('weeklyReviewCard') && document.querySelectorAll('#rhythmCard .rhythm-bar').length === 24", 11000); await sleep(350);
  flatDark.progress = await flatAudit('#todayCard, #reportCard, #rhythmCard, #weeklyReviewCard'); await shot('m-progress-habits-dark');
  await ev("navigatePage('settings')"); await waitFor("!!document.getElementById('settingUILanguage') && !!document.getElementById('dataSummaryLine')", 9000); await sleep(300);
  flatDark.settings = await flatAudit('#languageCard');
  check('Flat UI audit of the new cards in Dark: no gradients, shadows or filters', Object.values(flatDark).every(a => a.length === 0), JSON.stringify(flatDark));
  await c.viewport(1440, 900);

  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|ERR_CONNECTION|offline/i.test(e));
  const realConsole = consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|net::ERR|offline/i.test(e));
  check('No uncaught page exceptions or console errors across the habits + language QA pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nHABITS + LANGUAGE SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + c.OUT);
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close();
  process.exit(fail ? 1 : 0);
})().catch(async (e) => {
  console.error('HABITS + LANGUAGE FATAL', e && e.stack ? e.stack : e);
  process.exit(2);
});
