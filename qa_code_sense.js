#!/usr/bin/env node
// Headless Chrome QA for Code Sense inside Check the AI.
// Usage: ZIVO_URL=http://127.0.0.1:8787 CDP_URL=http://127.0.0.1:9222 node qa_code_sense.js
const path = require('path');
const { execFileSync } = require('child_process');
const { connect, APP } = require('./qa_lib');

function loadFixture() {
  const py = process.env.ZIVO_PYTHON || path.join(__dirname, '.venv', 'bin', 'python');
  const code = [
    'import json',
    'from verification_core import drill',
    'out = {}',
    'for c in drill.load_cards():',
    '    out[c["fp"]] = {',
    '        "answer": c["answer"], "verdict": c["verdict"], "title": c["title"],',
    '        "question_type": c["question_type"], "explanation": c["explanation"],',
    '        "options": [{"id": o["id"], "text": o["text"], "why": o["why"]} for o in c["options"]],',
    '    }',
    'print(json.dumps(out))',
  ].join('\n');
  return JSON.parse(execFileSync(py, ['-c', code], { cwd: __dirname, encoding: 'utf8' }));
}

(async () => {
  const FIX = loadFixture();
  const c = await connect({ out: '/tmp/zivo_code_sense_qa', w: 1440, h: 900 });
  const results = [];
  const check = (name, ok, detail) => {
    results.push({ name, ok: !!ok, detail: detail || '' });
    if (!ok) console.log('FAIL:', name, detail || '');
  };
  const currentFp = () => c.ev('(() => { const n = document.querySelector(".zav-drill-top"); return n ? n.getAttribute("data-fp") : ""; })()');
  const currentCard = async () => {
    const fp = await currentFp();
    const card = FIX[fp];
    if (!card) throw new Error('unknown card fingerprint: ' + fp);
    return Object.assign({ fp: fp }, card);
  };
  const choose = (id) => c.ev(`(() => {
    const labels = Array.from(document.querySelectorAll('.zav-option'));
    const label = labels.find(function (x) { const i = x.querySelector('input'); return i && i.value === ${JSON.stringify(id)} && !i.disabled; });
    if (!label) return false;
    label.querySelector('input').click();
    return true;
  })()`);
  const wrongId = (card) => { const o = card.options.find(x => x.id !== card.answer); return o ? o.id : ''; };
  const clickNext = () => c.ev('(() => { const b = document.getElementById("zavNextBtn"); if (!b) return false; b.click(); return true; })()');
  const clickCheck = () => c.ev('(() => { const b = document.getElementById("zavCheckBtn"); if (!b || b.disabled) return false; b.click(); return true; })()');
  const waitTitle = (text) => c.waitFor(`(document.querySelector("#zavFeedbackTitle") || {}).textContent === ${JSON.stringify(text)}`, 8000);

  try {
    const ready = await c.load('light');
    check('app loaded', ready);
    const mod = await c.waitFor('typeof window.ZivoAgiVerify === "object" && typeof window.ZivoVerify === "object"', 9000);
    check('verification modules loaded', mod);

    // Open through the composer/Study tools entry point and wait for the Code Sense drill.
    await c.ev('window.ZivoVerify.startCodeSense(); true');
    const firstLoaded = await c.waitFor('document.querySelectorAll(".zav-domains .zav-chip").length === 6 && !!document.querySelector(".zav-code-panel") && document.querySelectorAll(".zav-option").length === 4', 12000);
    check('Code Sense opens from startCodeSense with six domain chips and a four-option card', firstLoaded);

    const card1 = await currentCard();
    const init = await c.ev(`(() => {
      const panel = document.querySelector('.zav-panel');
      const input = document.querySelector('.zav-option-input');
      const checkBtn = document.getElementById('zavCheckBtn');
      return {
        title: document.querySelector('.zav-title').textContent,
        heading: document.getElementById('zavQuestionTitle').textContent,
        step: document.querySelector('.zav-drill-step').textContent,
        codeLines: document.querySelectorAll('.zav-code-line').length,
        options: document.querySelectorAll('.zav-option').length,
        radios: document.querySelectorAll('input[type="radio"][name="zavOption"]').length,
        whyCount: document.querySelectorAll('.zav-option-why').length,
        checkDisabled: !!(checkBtn && checkBtn.disabled),
        codePressed: Array.from(document.querySelectorAll('.zav-domains .zav-chip')).some(b => b.getAttribute('aria-pressed') === 'true' && /Code Sense/.test(b.textContent)),
        selects: document.querySelectorAll('.zav-select').length,
        progressMax: document.querySelector('.zav-progress').getAttribute('aria-valuemax'),
        text: panel.textContent,
        firstRadioLabelled: !!(input && input.closest('label') && /^[A-D]/.test(input.closest('label').textContent.trim())),
        focusRole: document.querySelector('.zav-options').getAttribute('role'),
      };
    })()`);
    const correctWhy = (card1.options.find(o => o.id === card1.answer) || {}).why || '';
    check('first card shows title, contract, line-numbered code, four labelled radios and progress',
      init.title === 'Check the AI' && init.heading.length > 2 && init.codeLines >= 2 && init.options === 4 && init.radios === 4 && init.focusRole === 'radiogroup' && init.firstRadioLabelled && init.step === 'Item 1 of 5' && init.progressMax === '5' && init.selects === 2,
      JSON.stringify({ heading: init.heading, codeLines: init.codeLines, step: init.step, selects: init.selects }));
    check('Code Sense is the pressed default domain and Check starts disabled',
      init.codePressed && init.checkDisabled && init.whyCount === 0, JSON.stringify({ codePressed: init.codePressed, checkDisabled: init.checkDisabled }));
    check('pre-answer DOM hides correct rationale and explanation',
      init.text.indexOf(correctWhy) < 0 && init.text.indexOf(card1.explanation) < 0);

    // Wrong option -> targeted misconception, no reveal, retry.
    const wrong1 = wrongId(card1);
    const picked = await choose(wrong1);
    const enabled = await c.ev('!document.getElementById("zavCheckBtn").disabled');
    await clickCheck();
    const wrongTitle = await waitTitle('Not quite');
    const wrongState = await c.ev(`(() => {
      const panel = document.querySelector('.zav-panel');
      const wrong = document.querySelector('.zav-option.is-wrong');
      const inp = wrong ? wrong.querySelector('input') : null;
      return {
        text: panel.textContent,
        wrongCount: document.querySelectorAll('.zav-option.is-wrong').length,
        correctCount: document.querySelectorAll('.zav-option.is-correct').length,
        whyCount: document.querySelectorAll('.zav-option-why').length,
        mark: wrong ? (wrong.querySelector('.zav-option-mark') || {}).textContent : '',
        disabled: !!(inp && inp.disabled),
        checkText: (document.getElementById('zavCheckBtn') || {}).textContent,
        checkDisabled: !!(document.getElementById('zavCheckBtn') || {}).disabled,
        hasReveal: Array.from(document.querySelectorAll('.zav-drill-actions button')).some(b => b.textContent === 'Show answer'),
      };
    })()`);
    const wrongWhy = (card1.options.find(o => o.id === wrong1) || {}).why || '';
    check('wrong option shows its own misconception, disables that option and does not reveal the answer',
      picked && enabled && wrongTitle && wrongState.wrongCount === 1 && wrongState.correctCount === 0 && wrongState.whyCount === 0 && wrongState.disabled && wrongState.mark === 'Not this' && wrongState.text.indexOf(wrongWhy) >= 0 && wrongState.text.indexOf(correctWhy) < 0 && wrongState.text.indexOf(card1.explanation) < 0 && wrongState.checkText === 'Check again' && wrongState.checkDisabled && wrongState.hasReveal,
      JSON.stringify({ wrongTitle, wrongState: { wrongCount: wrongState.wrongCount, correctCount: wrongState.correctCount, whyCount: wrongState.whyCount, mark: wrongState.mark, disabled: wrongState.disabled, checkText: wrongState.checkText } }));

    // Retry with the correct option on the same card -> solved on retry, full unlock.
    await choose(card1.answer);
    await clickCheck();
    const solvedRetry = await waitTitle('Correct on retry');
    const solvedRetryState = await c.ev(`(() => {
      const panel = document.querySelector('.zav-panel');
      const correct = document.querySelector('.zav-option.is-correct');
      return {
        correctCount: document.querySelectorAll('.zav-option.is-correct').length,
        wrongCount: document.querySelectorAll('.zav-option.is-wrong').length,
        whyCount: document.querySelectorAll('.zav-option-why').length,
        mark: correct ? (correct.querySelector('.zav-option-mark') || {}).textContent : '',
        nextText: (document.getElementById('zavNextBtn') || {}).textContent,
        text: panel.textContent,
        fixCount: document.querySelectorAll('.zav-fix').length,
        checksCount: document.querySelectorAll('.zav-checks li').length,
        keyPoints: document.querySelectorAll('.zav-key-points li').length,
      };
    })()`);
    check('retry correct unlocks the card with all rationales, explanation, key points, witness checks and Next',
      solvedRetry && solvedRetryState.correctCount === 1 && solvedRetryState.wrongCount === 1 && solvedRetryState.whyCount === 4 && solvedRetryState.mark === 'Correct' && solvedRetryState.nextText === 'Next snippet' && solvedRetryState.text.indexOf(card1.explanation) >= 0 && solvedRetryState.text.indexOf(correctWhy) >= 0 && solvedRetryState.keyPoints >= 2 && solvedRetryState.checksCount >= 1,
      JSON.stringify({ solvedRetry, correctCount: solvedRetryState.correctCount, whyCount: solvedRetryState.whyCount, nextText: solvedRetryState.nextText, keyPoints: solvedRetryState.keyPoints, checksCount: solvedRetryState.checksCount, fixCount: solvedRetryState.fixCount }));

    // Card 2: first-try correct.
    await clickNext();
    const card2Wait = await c.waitFor(`document.querySelector(".zav-drill-top") && document.querySelector(".zav-drill-top").getAttribute("data-fp") !== ${JSON.stringify(card1.fp)} && document.getElementById("zavCheckBtn")`, 6000);
    const card2 = await currentCard();
    await choose(card2.answer);
    await clickCheck();
    const solvedFirst = await waitTitle('Correct');
    const firstState = await c.ev(`(() => ({ step: document.querySelector('.zav-drill-step').textContent, nextText: (document.getElementById('zavNextBtn') || {}).textContent, wrong: document.querySelectorAll('.zav-option.is-wrong').length }))()`);
    check('second card solves on the first try and is not marked as a false alarm',
      card2Wait && solvedFirst && firstState.step === 'Item 2 of 5' && firstState.nextText === 'Next snippet' && firstState.wrong === 0, JSON.stringify(firstState));

    // Card 3: hint then correct.
    await clickNext();
    await c.waitFor('document.getElementById("zavCheckBtn") && document.querySelectorAll(".zav-option").length === 4', 6000);
    const card3 = await currentCard();
    await c.ev('(() => { const b = Array.from(document.querySelectorAll(".zav-drill-utility .zav-link")).find(x => x.textContent === "Hint"); if (b) b.click(); return !!b; })()');
    const hintOk = await c.waitFor('!!document.querySelector(".zav-hint") && /^Hint: /.test(document.querySelector(".zav-hint").textContent)', 4000);
    await choose(card3.answer);
    await clickCheck();
    const card3Solved = await waitTitle('Correct');
    check('hint opens without locking the card and the card can still be solved', hintOk && card3Solved);

    // Card 4: reveal.
    await clickNext();
    await c.waitFor('document.getElementById("zavCheckBtn") && document.querySelectorAll(".zav-option").length === 4', 6000);
    const card4 = await currentCard();
    await c.ev('(() => { const b = Array.from(document.querySelectorAll(".zav-drill-actions button")).find(x => x.textContent === "Show answer"); if (b) b.click(); return !!b; })()');
    const revealOk = await waitTitle('Answer revealed');
    const revealState = await c.ev(`(() => ({ correct: document.querySelectorAll('.zav-option.is-correct').length, why: document.querySelectorAll('.zav-option-why').length, checkGone: !document.getElementById('zavCheckBtn'), nextText: (document.getElementById('zavNextBtn') || {}).textContent }))()`);
    check('Show answer locks the card, highlights the correct option and unlocks rationales',
      revealOk && revealState.correct === 1 && revealState.why === 4 && revealState.checkGone && revealState.nextText === 'Next snippet', JSON.stringify(revealState));

    // Card 5: report works without locking the card, then solve first try and see results.
    await clickNext();
    await c.waitFor('document.getElementById("zavCheckBtn") && document.querySelectorAll(".zav-option").length === 4', 6000);
    const card5 = await currentCard();
    const reportClicked = await c.ev('(() => { const b = Array.from(document.querySelectorAll(".zav-drill-utility .zav-link")).find(x => x.textContent === "Report this item"); if (!b) return false; b.click(); return true; })()');
    const reportNote = await c.waitFor('!!document.getElementById("zavReportNote") && /Reported/.test(document.getElementById("zavReportNote").textContent) && !!document.getElementById("zavCheckBtn")', 6000);
    const reportStored = await (await fetch(APP + '/api/learning/prefs')).json().then(d => !!(d.prefs && d.prefs.verify_drill && d.prefs.verify_drill.reported && d.prefs.verify_drill.reported.indexOf(card5.fp) >= 0)).catch(() => false);
    check('Report this item records the card for review without locking the current card',
      reportClicked && reportNote && reportStored,
      JSON.stringify({ reportClicked, reportNote, reportStored }));
    await choose(card5.answer);
    await clickCheck();
    const card5Solved = await waitTitle('Correct');
    const lastNext = await c.ev('(document.getElementById("zavNextBtn") || {}).textContent');
    await clickNext();
    const summaryOk = await c.waitFor('!!document.getElementById("zavSummaryTitle") && /You checked 5 snippets/.test(document.querySelector(".zav-panel").textContent)', 6000);
    const summary = await c.ev(`(() => {
      const panel = document.querySelector('.zav-panel');
      return {
        text: panel.textContent,
        stats: Array.from(document.querySelectorAll('.zav-stat')).map(x => x.textContent),
        missed: document.querySelectorAll('.zav-missed-item').length,
        buttons: Array.from(document.querySelectorAll('.zav-drill-actions button')).map(b => b.textContent),
      };
    })()`);
    const expectedFalseAlarms = card1.verdict === 'sound' ? 1 : 0;
    const falseAlarmOk = summary.stats.some(s => s.indexOf('False alarms' + expectedFalseAlarms) === 0);
    check('five-card session ends in a summary with first-try, sound catches, false alarms, missed items and all-time progress',
      card5Solved && lastNext === 'See results' && summaryOk && summary.missed === 2 && summary.buttons.some(b => /Review misses \(2\)/.test(b)) && summary.buttons.some(b => /5 more snippets/.test(b)) && /First-try calls/.test(summary.text) && summary.text.indexOf('3 of 5') >= 0 && /Sound code caught/.test(summary.text) && /1 of 2/.test(summary.text) && falseAlarmOk && /All-time:/.test(summary.text),
      JSON.stringify({ lastNext, summaryOk, stats: summary.stats, missed: summary.missed, buttons: summary.buttons, expectedFalseAlarms }));

    // Review misses: two cards, then solve both and return to summary.
    await c.ev('(() => { const b = Array.from(document.querySelectorAll(".zav-drill-actions button")).find(x => /Review misses/.test(x.textContent)); if (b) b.click(); return !!b; })()');
    const reviewWait = await c.waitFor('document.getElementById("zavCheckBtn") && document.querySelectorAll(".zav-option").length === 4 && document.querySelector(".zav-drill-step") && /Item 1 of 2/.test(document.querySelector(".zav-drill-step").textContent)', 6000);
    const reviewKicker = await c.ev('(document.querySelector(".zav-kicker") || {}).textContent');
    for (let i = 0; i < 2; i++) {
      const rc = await currentCard();
      await choose(rc.answer);
      await clickCheck();
      await waitTitle('Correct');
      await clickNext();
    }
    const reviewSummary = await c.waitFor('!!document.getElementById("zavSummaryTitle") && /You checked 2 snippets/.test(document.querySelector(".zav-panel").textContent)', 6000);
    const reviewHasMore = await c.ev('Array.from(document.querySelectorAll(".zav-drill-actions button")).some(b => /5 more snippets/.test(b.textContent))');
    check('Review misses replays exactly the missed cards and returns to a clean two-card summary',
      reviewWait && reviewKicker === 'Code Sense review' && reviewSummary && reviewHasMore, JSON.stringify({ reviewWait, reviewKicker, reviewSummary, reviewHasMore }));

    // Five more snippets starts a fresh five-card session.
    await c.ev('(() => { const b = Array.from(document.querySelectorAll(".zav-drill-actions button")).find(x => /5 more snippets/.test(x.textContent)); if (b) b.click(); return !!b; })()');
    const moreWait = await c.waitFor('!!document.querySelector(".zav-code-panel") && document.querySelectorAll(".zav-option").length === 4 && /Item 1 of 5/.test((document.querySelector(".zav-drill-step") || {}).textContent || "")', 9000);
    check('5 more snippets loads a fresh five-card session', moreWait);

    // Language filter: Python only.
    const langChanged = await c.ev(`(() => {
      const sel = document.querySelector('.zav-select[aria-label="Language"]');
      if (!sel) return false;
      sel.value = 'Python';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`);
    const langWait = await c.waitFor('!!document.querySelector(".zav-code-panel") && Array.from(document.querySelectorAll(".zav-badges .zav-badge")).some(b => b.textContent === "Python") && /Item 1 of 5/.test((document.querySelector(".zav-drill-step") || {}).textContent || "")', 9000);
    const langStored = await c.ev('localStorage.getItem("zivo-code-sense-lang")');
    check('language selector reloads a Python-only session and persists the choice', langChanged && langWait && langStored === 'Python', JSON.stringify({ langChanged, langWait, langStored }));

    // Mobile 390 and 280 dark layout.
    await c.viewport(390, 844, true, 2);
    await c.ev('document.documentElement.dataset.theme = "dark"; true');
    await c.sleep(250);
    const mobile390 = await c.ev(`(() => { const p = document.querySelector('.zav-panel'); const r = p.getBoundingClientRect(); const opt = document.querySelector('.zav-option'); const o = opt.getBoundingClientRect(); return { sw: document.documentElement.scrollWidth, vw: innerWidth, l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), optionH: Math.round(o.height), panelScroll: p.scrollWidth <= p.clientWidth + 1, codeScrollable: !!document.querySelector('.zav-code-panel') }; })()`);
    check('390 px dark mobile keeps the drill inside the viewport with tall options',
      mobile390.sw <= mobile390.vw + 2 && mobile390.l >= 0 && mobile390.r <= 390 && mobile390.w <= 390 && mobile390.optionH >= 44 && mobile390.panelScroll && mobile390.codeScrollable, JSON.stringify(mobile390));
    await c.shot('code-sense-mobile-dark');
    await c.viewport(280, 653, true, 2);
    await c.sleep(200);
    const mobile280 = await c.ev(`(() => { const p = document.querySelector('.zav-panel'); const r = p.getBoundingClientRect(); return { sw: document.documentElement.scrollWidth, vw: innerWidth, l: Math.round(r.left), r: Math.round(r.right), panelScroll: p.scrollWidth <= p.clientWidth + 1, headerClose: !!document.getElementById('zavCloseBtn') }; })()`);
    check('280 px fold dark keeps the drill usable without page overflow',
      mobile280.sw <= mobile280.vw + 2 && mobile280.l >= 0 && mobile280.r <= 280 && mobile280.panelScroll && mobile280.headerClose, JSON.stringify(mobile280));
    await c.shot('code-sense-fold-dark');

    // Escape closes and Alt+V reopens.
    await c.ev('document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); true');
    await c.sleep(150);
    const closed = !(await c.ev('window.ZivoAgiVerify.isOpen()'));
    await c.ev('document.dispatchEvent(new KeyboardEvent("keydown", { key: "v", altKey: true, bubbles: true })); true');
    const reopened = await c.waitFor('window.ZivoAgiVerify.isOpen() && !!document.querySelector(".zav-code-panel") && document.querySelectorAll(".zav-option").length === 4', 9000);
    check('Escape closes the panel and Alt+V reopens a working Code Sense card', closed && reopened, JSON.stringify({ closed, reopened }));
    await c.ev('window.ZivoAgiVerify.close(); true');

    check('zero runtime exceptions', c.errors.length === 0, c.errors.join(' | '));
    check('zero console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | '));
  } catch (err) {
    check('qa script completed without throwing', false, String(err && err.stack || err));
  } finally {
    c.close();
  }
  const passed = results.filter(r => r.ok).length;
  console.log(`QA SUMMARY: ${passed}/${results.length} passed`);
  if (passed !== results.length) process.exit(1);
})();
