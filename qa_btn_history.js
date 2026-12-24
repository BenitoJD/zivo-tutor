#!/usr/bin/env node
// Button-by-button E2E against the real backend (seeded history): practice block edge cases
// (partial/wrong/clear/Enter/reveal/hints), two identical blocks, real quiz remediation +
// cached hint + persistence, Style persistence, Branch fork, real TTS Listen, voice
// commands + hands-free, sidebar search loading/hits, palette ?message search.
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
const APP = 'http://127.0.0.1:8791';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 2000))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); } }
function db(script) {
  const r = spawnSync(PY, ['-c', script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 40000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 800));
  return r.stdout.trim();
}
function httpJson(method, path, body) {
  const args = ['-sS', '-X', method, APP + path, '-H', 'Content-Type: application/json'];
  if (body !== undefined) args.push('-d', JSON.stringify(body));
  const r = spawnSync('curl', args, { encoding: 'utf8', timeout: 20000 });
  try { return JSON.parse(r.stdout || '{}'); } catch (e) { return { raw: r.stdout }; }
}
const seed = JSON.parse(db("exec(open('qa_seed_buttons.py').read())").split('\n').pop());

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_history' });
  const { ev, waitFor, send, shot, errors } = c;
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length === 4", 8000);
  await sleep(400);

  // ── 1. Open the two-shortanswer session from the sidebar list ─────────
  const hist0 = await ev("({ ids: [...document.querySelectorAll('.history-item')].map(h => h.dataset.id), pins: document.querySelectorAll('.history-item .history-pin').length, first: (document.querySelector('.history-item .history-title')||{}).textContent })");
  await ev("document.querySelector('.history-item[data-id=\"btn-4\"] .history-open').click()");
  const twoOk = await waitFor("activeHistoryId === 'btn-4' && document.querySelectorAll('#thread .lb-shortanswer-card').length === 2", 7000);
  await sleep(300);
  const two0 = await ev(`(() => {
    const cards = [...document.querySelectorAll('#thread .lb-shortanswer-card')];
    const ids = [...document.querySelectorAll('#thread [id]')].map(e => e.id);
    const dupIds = ids.filter((id, i) => ids.indexOf(id) !== i);
    return { cards: cards.length, prompts: cards.map(c => c.querySelector('.pr-prompt').textContent), fixedIds: ['prShortInput','prShortCheck','prShortHint','prClozeCheck','prWorkedInput','prWorkedCheck','prWorkedStep','prWorkedHint'].filter(id => document.getElementById(id)), dupIds: [...new Set(dupIds)], title: document.getElementById('topbarTitle').textContent, activeRow: (document.querySelector('.history-item.is-active')||{}).dataset ? document.querySelector('.history-item.is-active').dataset.id : '' };
  })()`);
  await ev("(() => { const c = document.querySelectorAll('#thread .lb-shortanswer-card')[0]; const i = c.querySelector('.pr-short-input'); i.value = '4'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-short-check').click(); })()");
  const firstOk = await waitFor("document.querySelectorAll('#thread .lb-shortanswer-card')[0].querySelector('.pr-result').textContent === 'Correct.' && document.querySelectorAll('#thread .lb-shortanswer-card')[0].querySelector('.pr-short-input').disabled", 5000);
  const two1 = await ev("(() => { const cards = [...document.querySelectorAll('#thread .lb-shortanswer-card')]; return { firstDisabled: cards[0].querySelector('.pr-short-input').disabled, secondDisabled: cards[1].querySelector('.pr-short-input').disabled, secondVal: cards[1].querySelector('.pr-short-input').value, secondRes: cards[1].querySelector('.pr-result').hidden }; })()");
  await ev("(() => { const c = document.querySelectorAll('#thread .lb-shortanswer-card')[1]; const i = c.querySelector('.pr-short-input'); i.value = '6'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-short-check').click(); })()");
  const secondOk = await waitFor("document.querySelectorAll('#thread .lb-shortanswer-card')[1].querySelector('.pr-result').textContent === 'Correct.' && document.querySelectorAll('#thread .lb-shortanswer-card')[1].querySelector('.pr-short-input').disabled", 5000);
  check('Sidebar row opens the seeded chat; two short-answer blocks in one reply render with unique markup (no repeated ids) and grade independently',
    hist0.ids.length === 4 && hist0.pins === 4 && twoOk && two0.cards === 2 && two0.prompts.join('|') === 'What is 2 + 2?|What is 3 + 3?' && two0.fixedIds.length === 0 && two0.dupIds.length === 0 && two0.activeRow === 'btn-4' && firstOk && !two1.firstDisabled === false && two1.secondDisabled === false && two1.secondVal === '' && two1.secondRes === true && secondOk,
    JSON.stringify({ hist0, twoOk, two0, firstOk, two1, secondOk }));

  // ── 2. btn-1 real practice blocks ────────────────────────────────────
  await ev("openHistorySession('btn-1')");
  const b1ok = await waitFor("activeHistoryId === 'btn-1' && document.querySelectorAll('#thread .lb-practice').length === 3 && document.querySelectorAll('#thread .quiz .conf-chip').length === 3", 8000);
  await sleep(350);
  // wrap fetch to count practice_block posts
  await ev("(() => { if (!window.__histFetch) { window.__histFetch = window.fetch; window.__pbCalls = []; window.fetch = function (u, o) { if (String(u) === '/api/practice_block') window.__pbCalls.push(JSON.parse((o && o.body) || '{}')); return window.__histFetch.apply(this, arguments); }; } return true; })()");
  // cloze: empty check, partial wrong, clear, variant + Enter
  await ev("document.querySelector('#thread .lb-cloze-card .pr-cloze-check').click()"); await sleep(180);
  const cl0 = await ev("({ res: document.querySelector('#thread .lb-cloze-card .pr-result').textContent, calls: window.__pbCalls.length, focus: document.activeElement && document.activeElement.className })");
  await ev("(() => { const c = document.querySelector('#thread .lb-cloze-card'); const ins = c.querySelectorAll('.pr-blank'); ins[0].value = 'mass'; ins[1].value = 'area'; ins.forEach(i => i.dispatchEvent(new Event('input', {bubbles:true}))); c.querySelector('.pr-cloze-check').click(); })()");
  const clPartialOk = await waitFor("/1 of 2 blanks? correct/.test(document.querySelector('#thread .lb-cloze-card .pr-result').textContent) && !document.querySelector('#thread .lb-cloze-card .pr-result').hidden", 5000);
  await sleep(200);
  const cl1 = await ev("(() => { const c = document.querySelector('#thread .lb-cloze-card'); const ins = [...c.querySelectorAll('.pr-blank')]; return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, ins: ins.map(i => ({ v: i.value, cls: i.className, d: i.disabled })), itemStatus: [...c.querySelectorAll('.pr-item-status')].map(s => s.textContent), checkDisabled: c.querySelector('.pr-cloze-check').disabled, clearHidden: c.querySelector('.pr-btn, .pg-btn:not(.pr-cloze-check)') ? false : false, expHidden: c.querySelector('.pr-explanation').hidden, calls: window.__pbCalls.slice(-1)[0] }; })()");
  await ev("[...document.querySelectorAll('#thread .lb-cloze-card .pr-actions .pg-btn')].find(b => b.textContent === 'Clear').click()"); await sleep(200);
  const clClear = await ev("(() => { const c = document.querySelector('#thread .lb-cloze-card'); return { vals: [...c.querySelectorAll('.pr-blank')].map(i => i.value), cls: [...c.querySelectorAll('.pr-blank')].map(i => i.className), resHidden: c.querySelector('.pr-result').hidden, focusBlank: document.activeElement && document.activeElement.className }; })()");
  await ev("(() => { const c = document.querySelector('#thread .lb-cloze-card'); const ins = c.querySelectorAll('.pr-blank'); ins[0].value = 'the mass'; ins[1].value = 'Volume'; ins.forEach(i => i.dispatchEvent(new Event('input', {bubbles:true}))); ins[1].focus(); })()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  const clDoneOk = await waitFor("document.querySelector('#thread .lb-cloze-card .pr-result').textContent === 'Correct. All 2 blanks are right.' && [...document.querySelectorAll('#thread .lb-cloze-card .pr-blank')].every(i => i.disabled)", 5000);
  await sleep(180);
  const cl2 = await ev("(() => { const c = document.querySelector('#thread .lb-cloze-card'); const btns = [...c.querySelectorAll('.pr-actions .pg-btn')]; return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, ins: [...c.querySelectorAll('.pr-blank')].map(i => ({ v: i.value, cls: i.className, d: i.disabled })), itemStatus: [...c.querySelectorAll('.pr-item-status')].map(s => s.textContent), checkDisabled: c.querySelector('.pr-cloze-check').disabled, clearHidden: btns.find(b => b.textContent === 'Clear').hidden, exp: c.querySelector('.pr-explanation').textContent, expHidden: c.querySelector('.pr-explanation').hidden, calls: window.__pbCalls.slice(-1)[0] }; })()");
  // short answer
  await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); c.querySelector('.pr-short-hint').click(); })()"); await sleep(150);
  const shHintShow = await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); return { hidden: c.querySelector('.pr-hint-line').hidden, text: c.querySelector('.pr-hint-line').textContent, btn: c.querySelector('.pr-short-hint').textContent }; })()");
  await ev("document.querySelector('#thread .lb-shortanswer-card .pr-short-hint').click()"); await sleep(120);
  const shHintHide = await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); return { hidden: c.querySelector('.pr-hint-line').hidden, btn: c.querySelector('.pr-short-hint').textContent }; })()");
  await ev("document.querySelector('#thread .lb-shortanswer-card .pr-short-check').click()"); await sleep(180);
  const sh0 = await ev("({ res: document.querySelector('#thread .lb-shortanswer-card .pr-result').textContent, calls: window.__pbCalls.length })");
  await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); const i = c.querySelector('.pr-short-input'); i.value = '900'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-short-check').click(); })()");
  const shWrongOk = await waitFor("/Not quite/.test(document.querySelector('#thread .lb-shortanswer-card .pr-result').textContent) && !document.querySelector('#thread .lb-shortanswer-card .pr-result').hidden", 5000);
  await sleep(200);
  const sh1 = await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); const i = c.querySelector('.pr-short-input'); return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, inCls: i.className, inDisabled: i.disabled, checkDisabled: c.querySelector('.pr-short-check').disabled, expHidden: c.querySelector('.pr-explanation').hidden, calls: window.__pbCalls.slice(-1)[0] }; })()");
  await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); const i = c.querySelector('.pr-short-input'); i.value = '1000 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-short-check').click(); })()");
  const shDoneOk = await waitFor("document.querySelector('#thread .lb-shortanswer-card .pr-result').textContent === 'Correct.' && document.querySelector('#thread .lb-shortanswer-card .pr-short-input').disabled", 5000);
  await sleep(180);
  const sh2 = await ev("(() => { const c = document.querySelector('#thread .lb-shortanswer-card'); return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, inCls: c.querySelector('.pr-short-input').className, checkDisabled: c.querySelector('.pr-short-check').disabled, exp: c.querySelector('.pr-explanation').textContent, expHidden: c.querySelector('.pr-explanation').hidden, hintBtn: !!c.querySelector('.pr-short-hint'), calls: window.__pbCalls.slice(-1)[0] }; })()");
  // worked solution
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-step').click()"); await sleep(150);
  const wkStep1 = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); return { steps: c.querySelectorAll('.pr-step').length, titles: [...c.querySelectorAll('.pr-step-title')].map(t => t.textContent), btn: c.querySelector('.pr-worked-step').textContent, disabled: c.querySelector('.pr-worked-step').disabled }; })()");
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-step').click()"); await sleep(150);
  const wkStep2 = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); return { steps: c.querySelectorAll('.pr-step').length, btn: c.querySelector('.pr-worked-step').textContent }; })()");
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-hint').click()"); await sleep(120);
  const wkHint1 = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); return { hints: [...c.querySelectorAll('.pr-hint-line')].map(h => h.textContent), btn: c.querySelector('.pr-worked-hint').textContent, disabled: c.querySelector('.pr-worked-hint').disabled }; })()");
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-hint').click()"); await sleep(120);
  const wkHint2 = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); return { n: c.querySelectorAll('.pr-hint-line').length, btn: c.querySelector('.pr-worked-hint').textContent, disabled: c.querySelector('.pr-worked-hint').disabled }; })()");
  await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); const i = c.querySelector('.pr-worked-input'); i.value = '2 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-worked-check').click(); })()");
  const wkWrongOk = await waitFor("/Not quite/.test(document.querySelector('#thread .lb-worked-card .pr-result').textContent) && !document.querySelector('#thread .lb-worked-card .pr-result').hidden", 5000);
  await sleep(200);
  const wkWrong = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); const i = c.querySelector('.pr-worked-input'); return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, inDisabled: i.disabled, inCls: i.className, checkDisabled: c.querySelector('.pr-worked-check').disabled, steps: c.querySelectorAll('.pr-step').length }; })()");
  await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); const i = c.querySelector('.pr-worked-input'); i.value = '500 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); c.querySelector('.pr-worked-check').click(); })()");
  const wkDoneOk = await waitFor("document.querySelector('#thread .lb-worked-card .pr-result').textContent === 'Correct. The final answer matches the worked solution.' && document.querySelector('#thread .lb-worked-card .pr-worked-input').disabled", 5000);
  await sleep(200);
  const wkDone = await ev("(() => { const c = document.querySelector('#thread .lb-worked-card'); return { res: c.querySelector('.pr-result').textContent, cls: c.querySelector('.pr-result').className, inCls: c.querySelector('.pr-worked-input').className, checkDisabled: c.querySelector('.pr-worked-check').disabled, stepBtn: c.querySelector('.pr-worked-step').textContent, stepDisabled: c.querySelector('.pr-worked-step').disabled, steps: c.querySelectorAll('.pr-step').length, exp: c.querySelector('.pr-explanation').textContent, expHidden: c.querySelector('.pr-explanation').hidden, hintBtn: c.querySelector('.pr-worked-hint').textContent, calls: window.__pbCalls.slice(-1)[0] }; })()");
  check('Active practice blocks grade on the server with retries: cloze validates empty/partial/clear/variant+Enter and locks on success; short answer hint toggle/empty/wrong/unit-correct locks with explanation; worked solution reveals steps+hints, retries wrong unit, then locks with all steps and explanation',
    b1ok && cl0.res === 'Fill in the blanks first.' && cl0.calls === 0 && clPartialOk && /^1 of 2 blanks? correct\./.test(cl1.res) && /is-wrong/.test(cl1.cls) && cl1.ins[0].cls.includes('is-correct') && cl1.ins[0].d === false && cl1.ins[1].cls.includes('is-wrong') && cl1.itemStatus[0] === 'Check the highlighted blanks' && cl1.checkDisabled === false && cl1.expHidden && cl1.calls.block_index === 0 && cl1.calls.response.join(',') === 'mass,area' &&
    clClear.vals.join(',') === ',' && clClear.cls.join(',') === 'pr-blank,pr-blank' && clClear.resHidden && /pr-blank/.test(clClear.focusBlank || '') && clDoneOk && cl2.res === 'Correct. All 2 blanks are right.' && /is-correct/.test(cl2.cls) && cl2.ins.every(i => i.d && i.cls.includes('is-correct')) && cl2.itemStatus[0] === 'All blanks right' && cl2.checkDisabled && cl2.clearHidden && cl2.exp === 'Mass over volume.' && cl2.calls.block_index === 0 && cl2.calls.response.join(',') === 'the mass,Volume' &&
    !shHintShow.hidden && /One litre has a mass/.test(shHintShow.text) && shHintShow.btn === 'Hide hint' && shHintHide.hidden && shHintHide.btn === 'Show hint' && sh0.res === 'Type an answer first.' && !/Not quite/.test(sh0.res) &&
    shWrongOk && /Not quite\./.test(sh1.res) && /is-wrong/.test(sh1.cls) && sh1.inCls.includes('is-wrong') && !sh1.inDisabled && !sh1.checkDisabled && sh1.expHidden && sh1.calls.block_index === 1 && sh1.calls.response === '900' &&
    shDoneOk && sh2.res === 'Correct.' && /is-correct/.test(sh2.cls) && sh2.inCls.includes('is-correct') && sh2.checkDisabled && !sh2.expHidden && sh2.exp === 'About 1000 kg/m3.' && sh2.hintBtn && sh2.calls.response === '1000 kg/m3' &&
    wkStep1.steps === 1 && wkStep1.titles.join(',') === 'Formula' && wkStep1.btn === 'Reveal next step (1 of 3)' && wkStep2.steps === 2 && wkStep2.btn === 'Reveal next step (2 of 3)' && wkHint1.hints.length === 1 && /Mass divided by volume/.test(wkHint1.hints[0]) && wkHint1.btn === 'Another hint (1 of 2)' && wkHint2.n === 2 && wkHint2.btn === 'All hints shown' && wkHint2.disabled &&
    wkWrongOk && /Not quite\./.test(wkWrong.res) && !wkWrong.inDisabled && !wkWrong.checkDisabled && wkWrong.steps === 2 && wkDoneOk && wkDone.res === 'Correct. The final answer matches the worked solution.' && /is-correct/.test(wkDone.cls) && wkDone.checkDisabled && wkDone.stepDisabled && wkDone.steps === 3 && wkDone.stepBtn === 'All steps shown' && wkDone.exp === 'The density is 500 kg/m3.' && !wkDone.expHidden && wkDone.calls.block_index === 2 && wkDone.calls.response === '500 kg/m3',
    JSON.stringify({ b1ok, cl0, clPartialOk, cl1, clClear, clDoneOk, cl2, shHintShow, shHintHide, sh0, shWrongOk, sh1, shDoneOk, sh2, wkStep1, wkStep2, wkHint1, wkHint2, wkWrongOk, wkWrong, wkDoneOk, wkDone: Object.assign({}, wkDone, { calls: wkDone.calls }) }));

  // DB check of practice_states
  const psDb = JSON.parse(db("import json,history_db as h; d=h.get_session_with_messages('btn-1'); m=[x for x in d['messages'] if x['role']=='assistant'][0]; ps=m.get('practice_states') or {}; print(json.dumps({k:{'correct':v.get('correct'),'checked':v.get('checked'),'response':v.get('response'),'blanks':v.get('blanks'),'score':v.get('score'),'total':v.get('total')} for k,v in ps.items()}))"));

  // ── 3. Hydration after reopen ────────────────────────────────────────
  await ev("newChat()"); await sleep(300);
  await ev("openHistorySession('btn-1')");
  const hydOk = await waitFor("activeHistoryId === 'btn-1' && document.querySelectorAll('#thread .lb-practice').length === 3 && document.querySelector('#thread .lb-cloze-card .pr-result') && !document.querySelector('#thread .lb-cloze-card .pr-result').hidden", 8000);
  await sleep(350);
  const hyd = await ev(`(() => {
    const cz = document.querySelector('#thread .lb-cloze-card'), sh = document.querySelector('#thread .lb-shortanswer-card'), wk = document.querySelector('#thread .lb-worked-card');
    return { cl: { vals: [...cz.querySelectorAll('.pr-blank')].map(i => i.value), dis: [...cz.querySelectorAll('.pr-blank')].every(i => i.disabled), cls: [...cz.querySelectorAll('.pr-blank')].map(i => i.className), res: cz.querySelector('.pr-result').textContent, expHidden: cz.querySelector('.pr-explanation').hidden, checkDis: cz.querySelector('.pr-cloze-check').disabled },
      sh: { val: sh.querySelector('.pr-short-input').value, dis: sh.querySelector('.pr-short-input').disabled, res: sh.querySelector('.pr-result').textContent, expHidden: sh.querySelector('.pr-explanation').hidden },
      wk: { val: wk.querySelector('.pr-worked-input').value, dis: wk.querySelector('.pr-worked-input').disabled, res: wk.querySelector('.pr-result').textContent, steps: wk.querySelectorAll('.pr-step').length, expHidden: wk.querySelector('.pr-explanation').hidden, stepDis: wk.querySelector('.pr-worked-step').disabled },
      quizConfEnabled: [...document.querySelectorAll('#thread .quiz .conf-chip')].every(c => !c.disabled), quizAnswered: document.querySelector('#thread .quiz').classList.contains('answered') };
  })()`);
  check('Practice progress persists in PostgreSQL and hydrates on reopen: cloze/short/worked stay solved and disabled with saved answers, explanations and revealed steps',
    hydOk && psDb['0'] && psDb['0'].correct === true && psDb['0'].blanks[0].map(b => b.response).join(',') === 'the mass,Volume' && psDb['1'].correct === true && psDb['1'].response === '1000 kg/m3' && psDb['2'].correct === true && psDb['2'].response === '500 kg/m3' &&
    hyd.cl.vals.join(',') === 'the mass,Volume' && hyd.cl.dis && hyd.cl.cls.every(c => c.includes('is-correct')) && hyd.cl.res === 'Correct. All 2 blanks are right.' && hyd.cl.checkDis && !hyd.cl.expHidden &&
    hyd.sh.val === '1000 kg/m3' && hyd.sh.dis && hyd.sh.res === 'Correct.' && !hyd.sh.expHidden &&
    hyd.wk.val === '500 kg/m3' && hyd.wk.dis && /^Correct\. The final answer/.test(hyd.wk.res) && hyd.wk.steps === 3 && hyd.wk.stepDis && !hyd.wk.expHidden && hyd.quizConfEnabled && !hyd.quizAnswered,
    JSON.stringify({ hydOk, psDb, hyd }));

  // ── 4. Real quiz remediation on btn-1 (cached hint rung 1, mocked rung 2+/follow-up) ──
  await ev("document.querySelector('#thread .quiz .conf-chip[data-confidence=unsure]').click()"); await sleep(120);
  await ev("document.querySelectorAll('#thread .quiz-option')[0].click()");
  const wrongDone = await waitFor("document.querySelector('#thread .quiz').classList.contains('answered') && !document.querySelector('#thread .quiz-remedy').hidden && !!document.querySelector('#thread .quiz-remedy .remedy-btn')", 6000);
  await sleep(250);
  const rq = await ev(`(() => {
    const q = document.querySelector('#thread .quiz'); const opts = [...q.querySelectorAll('.quiz-option')]; const conf = [...q.querySelectorAll('.conf-chip')]; const rem = q.querySelector('.quiz-remedy');
    return { chosen: q.dataset.chosen, fb: q.querySelector('.quiz-feedback').textContent, fbKatex: q.querySelectorAll('.quiz-feedback .katex').length, correctIdx: opts.findIndex(o => o.classList.contains('correct')), allOptDisabled: opts.every(o => o.disabled), confDis: conf.every(c => c.disabled), confOn: conf.filter(c => c.getAttribute('aria-pressed') === 'true').map(c => c.dataset.confidence), remHidden: rem.hidden, btns: [...rem.querySelectorAll('.remedy-btn')].map(b => b.textContent) };
  })()`);
  const t0 = Date.now();
  await ev("document.querySelector('#thread .quiz-remedy .remedy-btn').click()");
  const hint1Ok = await waitFor("document.querySelectorAll('#thread .quiz-remedy .remedy-hint').length === 1", 6000);
  const hint1Ms = Date.now() - t0;
  await waitFor("document.querySelector('#thread .quiz-remedy .remedy-btn').textContent === 'Another hint (1 of 4)'", 4000);
  await sleep(180);
  const rh1 = await ev("({ hint: (document.querySelector('#thread .quiz-remedy .remedy-hint')||{}).textContent, btn: document.querySelector('#thread .quiz-remedy .remedy-btn').textContent, hintsUsed: (ZivoRemedy && document.querySelectorAll('#thread .quiz-remedy .remedy-hint').length) })");
  // mock rung 2+ and follow-up
  await ev(`(() => {
    window.__h2Reqs = []; window.__fuReqs = [];
    window.__realFetchHist = window.__histFetch || window.fetch;
    window.fetch = function (u, o) {
      const us = String(u);
      if (us === '/api/quiz_hint') { const b = JSON.parse((o && o.body) || '{}'); window.__h2Reqs.push(b); return Promise.resolve(window.__jsonResp ? window.__jsonResp({ ok: true, rung: b.rung, total: 4, hint: 'Mock hint ' + b.rung + ' with $y^2$.', hints_used: b.rung, cached: false }) : new Response(JSON.stringify({ ok: true, rung: b.rung, total: 4, hint: 'Mock hint ' + b.rung + ' with $y^2$.', hints_used: b.rung, cached: false }), { status: 200, headers: { 'Content-Type': 'application/json' } })); }
      if (us === '/api/quiz_followup') { const b = JSON.parse((o && o.body) || '{}'); window.__fuReqs.push(b); return Promise.resolve(window.__jsonResp ? window.__jsonResp({ ok: true, session_id: b.session_id, message_id: b.message_id, reply: 'Open lattice keeps ice less dense than water: $\\\\rho_{ice} < \\\\rho_{water}$.', quiz: null, blocks: [], sources: [] }) : new Response(JSON.stringify({ ok: true, session_id: b.session_id, message_id: b.message_id, reply: 'Open lattice keeps ice less dense than water: $\\\\rho_{ice} < \\\\rho_{water}$.', quiz: null, blocks: [], sources: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } })); }
      return window.__realFetchHist.apply(this, arguments);
    };
    return true;
  })()`);
  await ev("document.querySelector('#thread .quiz-remedy .remedy-btn').click()");
  const hint2Ok = await waitFor("document.querySelectorAll('#thread .quiz-remedy .remedy-hint').length === 2", 5000);
  await sleep(250);
  const rh2 = await ev("({ hints: [...document.querySelectorAll('#thread .quiz-remedy .remedy-hint')].map(h => h.textContent), katex: document.querySelectorAll('#thread .quiz-remedy .remedy-hints .katex').length, btn: document.querySelector('#thread .quiz-remedy .remedy-btn').textContent, reqs: window.__h2Reqs })");
  const aiBeforeFu = await ev("document.querySelectorAll('#thread .msg.ai').length");
  await ev("document.querySelectorAll('#thread .quiz-remedy .remedy-btn')[1].click()");
  const fuOk = await waitFor("document.querySelectorAll('#thread .msg.ai').length === " + (aiBeforeFu + 1) + " && (() => { const rows=document.querySelectorAll('#thread .msg.ai'); const last=rows[rows.length-1]; return /Open lattice keeps ice less dense/.test((last.querySelector('.ai-text')||{}).textContent || '') && last.querySelectorAll('.ai-text .katex').length >= 1; })()", 5000);
  await sleep(200);
  const rfu = await ev(`(() => { const rows=[...document.querySelectorAll('#thread .msg.ai')]; const last=rows[rows.length-1]; const users=[...document.querySelectorAll('#thread .msg.user')]; return { text: (last.querySelector('.ai-text')||{}).textContent, katex: last.querySelectorAll('.ai-text .katex').length, btn: document.querySelectorAll('#thread .quiz-remedy .remedy-btn')[1].textContent, reqs: window.__fuReqs, aiCount: rows.length, userText: (users[users.length-1].querySelector('.bubble')||{}).textContent, oldInline: !!document.querySelector('#thread .remedy-followup') }; })()`);
  await ev("window.fetch = window.__histFetch || window.__realFetchHist;");
  const dbQuiz1 = JSON.parse(db(`
import json, history_db as h
d = h.get_session_with_messages('btn-1')
m = [x for x in d['messages'] if x['role'] == 'assistant'][0]
ri = h.review_items_for_message(m['id'])
it = [x for x in ri if x['kind'] == 'quiz'][0]
with h._connect() as conn:
    raw = conn.execute('SELECT hints, hints_revealed, last_confidence FROM review_items WHERE id=%s', (it['id'],)).fetchone()
print(json.dumps({'quiz_answer': m['quiz_answer'], 'last_confidence': raw['last_confidence'], 'hints': raw['hints'], 'hints_revealed': raw['hints_revealed']}))
`));
  const dbAtt = JSON.parse(db(`
import json, history_db as h
d = h.get_session_with_messages('btn-1')
m = [x for x in d['messages'] if x['role'] == 'assistant'][0]
ri = h.review_items_for_message(m['id'])
it = [x for x in ri if x['kind'] == 'quiz'][0]
with h._connect() as conn:
    a = conn.execute('SELECT ra.confidence, ra.hints_used, ri.hints_revealed FROM review_attempts ra JOIN review_items ri ON ri.id = ra.item_id WHERE ra.item_id=%s ORDER BY ra.id DESC LIMIT 1', (it['id'],)).fetchone()
print(json.dumps(dict(a) if a else {}))
`));
  check('Real quiz answer: wrong pick persists confidence unsure, locks chips, shows math feedback + remediation; the seeded cached hint rung 1 loads instantly without a Pi call, mocked rung 2 renders with KaTeX, and the mocked follow-up renders with KaTeX; DB stores quiz_answer 0, confidence, hints and hints_used',
    wrongDone && rq.chosen === '0' && /^Not quite\. The correct answer is B\./.test(rq.fb || '') && rq.correctIdx === 1 && rq.allOptDisabled && rq.confDis && rq.confOn.join(',') === 'unsure' && !rq.remHidden && rq.btns.join('|') === 'Get a hint|Explain my mistake' &&
    hint1Ok && hint1Ms < 2500 && /Hint 1 of 4/.test(rh1.hint || '') && /takes up more space/.test(rh1.hint || '') && rh1.btn === 'Another hint (1 of 4)' &&
    hint2Ok && /Hint 2 of 4/.test(rh2.hints[1] || '') && /Mock hint 2/.test(rh2.hints[1] || '') && rh2.katex >= 1 && rh2.btn === 'Another hint (2 of 4)' && rh2.reqs.length === 1 && rh2.reqs[0].rung === 2 && rh2.reqs[0].message_id === seed.assistant &&
    fuOk && /Open lattice keeps ice less dense/.test(rfu.text || '') && rfu.katex >= 1 && rfu.btn === 'Explain it another way' && rfu.reqs.length === 1 && rfu.reqs[0].message_id === seed.assistant && rfu.reqs[0].session_id === 'btn-1' && rfu.aiCount === aiBeforeFu + 1 && /^Explain my mistake on:/.test(rfu.userText || '') && rfu.oldInline === false &&
    dbQuiz1.quiz_answer === 0 && dbQuiz1.last_confidence === 'unsure' && Array.isArray(dbQuiz1.hints) && dbQuiz1.hints.length === 4 && /takes up more space/.test(dbQuiz1.hints[0]) && dbQuiz1.hints_revealed === 1 && dbAtt.confidence === 'unsure' && dbAtt.hints_used === 0 && dbAtt.hints_revealed === 1,
    JSON.stringify({ wrongDone, rq, hint1Ok, hint1Ms, rh1, hint2Ok, rh2, fuOk, rfu, dbQuiz1, dbAtt }));

  // ── 5. Reopen hydration of quiz remediation ──────────────────────────
  await ev("newChat()"); await sleep(300);
  await ev("openHistorySession('btn-1')");
  const hydQuizOk = await waitFor("activeHistoryId === 'btn-1' && document.querySelector('#thread .quiz').classList.contains('answered') && !document.querySelector('#thread .quiz-remedy').hidden", 8000);
  await sleep(350);
  const hydQuiz = await ev(`(() => { const q = document.querySelector('#thread .quiz'); const conf = [...q.querySelectorAll('.conf-chip')]; const opts = [...q.querySelectorAll('.quiz-option')]; return { chosen: q.dataset.chosen, fb: q.querySelector('.quiz-feedback').textContent, confDis: conf.every(c => c.disabled), confOn: conf.filter(c => c.getAttribute('aria-pressed') === 'true').map(c => c.dataset.confidence), remHidden: q.querySelector('.quiz-remedy').hidden, hints: [...q.querySelectorAll('.quiz-remedy .remedy-hint')].map(h => h.textContent), hintBtn: (q.querySelector('.quiz-remedy .remedy-btn')||{}).textContent, allOptsDis: opts.every(o => o.disabled), katex: q.querySelectorAll('.katex').length }; })()`);
  check('Reopening the chat hydrates the answered quick check: wrong choice, locked unsure confidence, remediation with the saved hint, and rendered math',
    hydQuizOk && hydQuiz.chosen === '0' && /^Not quite\./.test(hydQuiz.fb || '') && hydQuiz.confDis && hydQuiz.confOn.join(',') === 'unsure' && !hydQuiz.remHidden && hydQuiz.hints.length === 1 && /takes up more space/.test(hydQuiz.hints[0]) && hydQuiz.hintBtn === 'Another hint (1 of 4)' && hydQuiz.allOptsDis,
    JSON.stringify({ hydQuizOk, hydQuiz }));

  // ── 6. Style persistence on existing session + survives quiz pending note ──
  await ev("document.getElementById('teachBtn').click()");
  await waitFor("!document.getElementById('teachMenu').hidden && [...document.querySelectorAll('#goalSpaceSelect option')].some(o => o.value === '" + seed.goal + "')", 5000);
  await sleep(150);
  await ev("document.querySelector('#teachMenu .teach-opt[data-persona=exam]').click()");
  const pokeOk = await waitFor("ZivoTeach.state().persona === 'exam'", 2000);
  await ev("(() => { const s = document.getElementById('goalSpaceSelect'); s.value = '" + seed.goal + "'; s.dispatchEvent(new Event('change', { bubbles: true })); })()");
  await sleep(500);
  const sess1 = httpJson('GET', '/api/sessions/btn-1');
  await ev("document.getElementById('teachClose').click()"); await sleep(150);
  // Reload full page and reopen btn-1 → style hydrated from DB
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length >= 3", 8000); await sleep(300);
  await ev("openHistorySession('btn-1')");
  const styleHydOk = await waitFor("activeHistoryId === 'btn-1' && ZivoTeach.state().persona === 'exam' && ZivoTeach.state().goalSpaceId === " + seed.goal, 8000);
  await sleep(300);
  const styleHyd = await ev("({ persona: ZivoTeach.state().persona, goal: ZivoTeach.state().goalSpaceId, btn: document.getElementById('teachBtn').textContent, aria: document.getElementById('teachBtn').getAttribute('aria-label'), goalOptions: [...document.querySelectorAll('#goalSpaceSelect option')].map(o => o.textContent) })");
  check('Style menu PATCH persists persona + goal space on the existing chat, survives quiz pending-note writes, and hydrates after a full reload with the custom Style pill',
    pokeOk && sess1.persona === 'exam' && sess1.goal_space && sess1.goal_space.id === seed.goal && styleHydOk && /Style · Exam/.test(styleHyd.btn || '') && /Exam coach, goal Biology final/.test(styleHyd.aria || '') && styleHyd.goalOptions.includes('Biology final'),
    JSON.stringify({ pokeOk, sessPersona: sess1.persona, sessGoal: sess1.goal_space && sess1.goal_space.id, styleHydOk, styleHyd }));

  // ── 7. Branch (real fork) from this answer ───────────────────────────
  const beforeSessions = httpJson('GET', '/api/sessions').sessions.length;
  await ev("document.querySelector('#thread .msg.ai .reply-fork').click()");
  const forkOk = await waitFor("location.hash.indexOf('#chat=') === 0 && activeHistoryId && activeHistoryId !== 'btn-1' && document.querySelectorAll('#thread .msg').length === 2", 7000);
  await sleep(500);
  const forkInfo = await ev("({ hash: location.hash, sid: activeHistoryId, msgs: document.querySelectorAll('#thread .msg').length, title: document.getElementById('topbarTitle').textContent, aria: document.getElementById('teachBtn').textContent, toast: (document.querySelector('.toast')||{}).textContent || '', blocks: document.querySelectorAll('#thread .lb-practice').length, quiz: !!document.querySelector('#thread .quiz') })");
  const forkApi = httpJson('GET', '/api/sessions/' + forkInfo.sid);
  const afterSessions = httpJson('GET', '/api/sessions').sessions.length;
  check('Branch forks the chat through the answer turn into a new chat: copied messages/blocks hydrate, parent + fork turn recorded, sessions list grows by one',
    forkOk && /branch/i.test(forkInfo.title || '') && forkInfo.msgs === 2 && forkInfo.blocks === 3 && forkInfo.quiz === true && forkApi.session && forkApi.session.parent_session_id === 'btn-1' && forkApi.session.fork_turn_index === 1 &&
    (forkApi.messages || []).length === 2 && forkApi.messages[1].practice_states && Object.keys(forkApi.messages[1].practice_states).length === 3 && forkApi.session.goal_space_id === seed.goal && afterSessions === beforeSessions + 1,
    JSON.stringify({ beforeSessions, forkOk, forkInfo, forkSession: forkApi.session, forkMsgs: (forkApi.messages || []).length, forkPs: forkApi.messages && forkApi.messages[1] && Object.keys(forkApi.messages[1].practice_states || {}), afterSessions }));

  // ── 8. Real TTS Listen on btn-1 (cached) ────────────────────────────
  await ev("openHistorySession('btn-1')");
  await waitFor("activeHistoryId === 'btn-1' && document.querySelectorAll('#thread .lb-practice').length === 3", 8000);
  await sleep(300);
  // call the TTS endpoint twice to confirm disk caching
  const tts1 = await c.ev("(async () => { const r = await fetch('/api/tts?message_id=" + seed.assistant + "&speed=1'); const d = await r.json(); return { status: r.status, ok: d.ok, cached: d.cached, audio: (d.audio_b64 || '').length, sec: d.audio_sec, text: (d.text || '').slice(0, 40) }; })()");
  const spd = (1.31 + ((Date.now() % 29) / 100)).toFixed(2);
  const tts2 = await c.ev("(async () => { const r = await fetch('/api/tts?message_id=" + seed.assistant + "&speed=" + spd + "'); const d = await r.json(); return { status: r.status, ok: d.ok, cached: d.cached, speed: d.speed, audio: (d.audio_b64 || '').length, sent: " + JSON.stringify(spd) + " }; })()");
  const tts3 = await c.ev("(async () => { const r = await fetch('/api/tts?message_id=" + seed.assistant + "&speed=" + spd + "'); const d = await r.json(); return { cached: d.cached }; })()");
  await c.ev("document.querySelector('#thread .msg.ai .reply-listen').click()");
  const listenPlayOk = await waitFor("ZivoListen.state().playing === true && ZivoListen.state().visible", 15000);
  await sleep(220);
  const listen0 = await ev("({ s: ZivoListen.state(), count: document.getElementById('listenCount').textContent, caption: document.getElementById('listenCaption').textContent, play: document.getElementById('listenPlay').textContent, barHidden: document.getElementById('listenBar').hidden, title: document.getElementById('listenTitle').textContent, prevDis: document.getElementById('listenPrev').disabled })");
  await ev("document.getElementById('listenPlay').click()"); await sleep(220);
  const lPaused = await ev("({ s: ZivoListen.state(), label: document.getElementById('listenPlay').textContent })");
  await ev("document.getElementById('listenPlay').click()"); await sleep(260);
  const lResumed = await ev("({ s: ZivoListen.state(), label: document.getElementById('listenPlay').textContent })");
  await ev("document.getElementById('listenClose').click()"); await sleep(200);
  const lClosed = await ev("({ hidden: document.getElementById('listenBar').hidden, count: ZivoListen.state().count, cls: document.body.classList.contains('has-listen-bar') })");
  check('Real cached TTS: first synthesis returns WAV audio, repeat at same speed hits cache, another speed re-synthesizes; Listen plays the reply with count/caption/Pause, pauses/resumes, and Close clears the bar',
    tts1.status === 200 && tts1.ok && tts1.audio > 1000 && tts1.sec > 0.5 && tts2.ok && tts2.cached === false && String(tts2.speed) === String(tts2.sent) && tts2.audio > 1000 && tts3.cached === true &&
    listenPlayOk && !listen0.barHidden && listen0.count === '1 of 1' && /density|mass|ice/i.test(listen0.caption || '') && listen0.play === 'Pause' && listen0.prevDis === true &&
    lPaused.s.playing === false && lPaused.s.paused === true && lPaused.label === 'Resume' && lResumed.s.playing === true && lResumed.label === 'Pause' && lClosed.hidden && lClosed.count === 0 && !lClosed.cls,
    JSON.stringify({ tts1, tts2, tts3, listenPlayOk, listen0: { state: { visible: listen0.s.visible, playing: listen0.s.playing, index: listen0.s.index, count: listen0.s.count, error: listen0.s.error }, count: listen0.count, caption: listen0.caption, play: listen0.play, title: listen0.title }, lPaused: { playing: lPaused.s.playing, paused: lPaused.s.paused, label: lPaused.label }, lResumed: { playing: lResumed.s.playing, label: lResumed.label }, lClosed }));

  // ── 9. Voice commands + hands-free + local command routing ───────────
  const vcApi = {
    dark: httpJson('POST', '/api/voice/command', { text: 'dark mode' }),
    textOff: httpJson('POST', '/api/voice/command', { text: 'turn off text only' }),
    quietOn: httpJson('POST', '/api/voice/command', { text: 'turn on quiet mode' }),
    question: httpJson('POST', '/api/voice/command', { text: 'why does ice float on water' }),
    next: httpJson('POST', '/api/voice/command', { text: 'flip the card' }),
    speedUp: httpJson('POST', '/api/voice/command', { text: 'speed up' }),
  };
  // use UI actions via ZivoVoiceCmd.run (no ack network when voice disabled? keep voice on; ack triggers real TTS ~1s; stub nothing)
  const vc0 = await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'theme_dark', args: {}, say: '' }); const dark = document.documentElement.dataset.theme; await ZivoVoiceCmd.run({ matched: true, action: 'theme_light', args: {}, say: '' }); const light = document.documentElement.dataset.theme; return { dark, light }; })()");
  // speed
  const sp0 = await ev("({ speed: voiceSpeed, label: document.getElementById('voiceSpeedLabel').textContent })").catch(() => ({}));
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'speed_up', args: {}, say: '' }); return true; })()"); await sleep(200);
  const sp1 = await ev("({ speed: voiceSpeed, label: document.getElementById('voiceSpeedLabel').textContent, stored: localStorage.getItem('zivo-voice-speed') })");
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'speed_reset', args: {}, say: '' }); return true; })()"); await sleep(200);
  const sp2 = await ev("({ speed: voiceSpeed, label: document.getElementById('voiceSpeedLabel').textContent })");
  // hands-free toggle via voice + palette action (palette tested elsewhere; use run handsfree_on/off and settings sync)
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'handsfree_on', args: {}, say: '' }); return true; })()"); await sleep(250);
  const hfOn = await ev("({ state: ZivoVoiceCmd.state().handsFree, stored: localStorage.getItem('zivo-hands-free'), cls: document.body.classList.contains('hands-free'), toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'handsfree_off', args: {}, say: '' }); return true; })()"); await sleep(250);
  const hfOff = await ev("({ state: ZivoVoiceCmd.state().handsFree, stored: localStorage.getItem('zivo-hands-free'), cls: document.body.classList.contains('hands-free') })");
  // navigation action
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'open_library', args: {}, say: '' }); return true; })()"); await sleep(650);
  const vcLib = await ev("({ page: document.body.dataset.page, title: (document.querySelector('#pageLibrary .page-title')||{}).textContent })");
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'open_tutor', args: {}, say: '' }); return true; })()"); await sleep(500);
  // local voice command server round-trip: 'dark mode' should match server + apply theme (ack speaks via TTS; wait for request)
  const localDark = await ev("(async () => { const ok = await ZivoVoiceCmd.tryLocal('dark mode'); return { ok, theme: document.documentElement.dataset.theme, toast: (document.querySelector('.toast')||{}).textContent || '' }; })()");
  await sleep(300);
  const localQ = await ev("(async () => { const ok = await ZivoVoiceCmd.tryLocal('why does ice float on water'); return { ok, theme: document.documentElement.dataset.theme }; })()");
  await ev("(async () => { await ZivoVoiceCmd.run({ matched: true, action: 'theme_light', args: {}, say: '' }); return true; })()"); await sleep(200);
  check('Voice commands API/parser and UI actions: API matches dark mode, restores voice for "turn off text only", silences for quiet mode, ignores questions, parses flashcard/speed; UI actions change theme, speed, hands-free (localStorage + body class), navigation, and tryLocal routes real commands while leaving questions to Pi',
    vcApi.dark.matched && vcApi.dark.command.action === 'theme_dark' && vcApi.textOff.matched && vcApi.textOff.command.action === 'voice_on' && vcApi.quietOn.matched && vcApi.quietOn.command.action === 'voice_off' && vcApi.question.matched === false && vcApi.next.matched && vcApi.next.command.action === 'reveal_card' && vcApi.speedUp.matched && vcApi.speedUp.command.action === 'speed_up' &&
    vc0.dark === 'dark' && vc0.light === 'light' && sp1.speed > 1 && sp1.label !== sp0.label && sp1.stored !== null && sp2.speed === 1 && sp2.label === '1×' &&
    hfOn.state === true && hfOn.stored === 'on' && hfOn.cls === true && hfOff.state === false && hfOff.stored === 'off' && hfOff.cls === false &&
    vcLib.page === 'library' && (vcLib.title || '').length > 5 && localDark.ok === true && localDark.theme === 'dark' && localQ.ok === false && localQ.theme === 'dark',
    JSON.stringify({ vcApi: { dark: vcApi.dark.command, textOff: vcApi.textOff.command, quietOn: vcApi.quietOn.command, question: vcApi.question.matched, next: vcApi.next.command, speedUp: vcApi.speedUp.command }, vc0, sp0, sp1, sp2, hfOn, hfOff, vcLib, localDark, localQ }));

  // ── 10. Sidebar message search: loading state, hits, open + highlight ──
  await waitFor("document.body.dataset.page === 'tutor'", 3000); await sleep(400);
  await ev("(() => { const s = document.getElementById('historySearch'); s.focus(); s.value = 'open lattice'; s.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(60);
  const loadingSnap = await ev("({ text: (document.getElementById('historyList')||{}).textContent || '', hits: document.querySelectorAll('#historyList .history-hit').length, focus: document.activeElement && document.activeElement.id })");
  const hitsOk = await waitFor("document.querySelectorAll('#historyList .history-hit').length >= 1 && /Matching messages/.test(document.getElementById('historyList').textContent)", 6000);
  await sleep(200);
  const hits = await ev("({ hits: [...document.querySelectorAll('#historyList .history-hit')].map(h => ({ session: h.dataset.hitSession, msg: h.dataset.hitMessage, kind: h.dataset.kind, title: (h.querySelector('.history-hit-title')||{}).textContent, snippet: (h.querySelector('.history-hit-snippet')||{}).textContent })), focus: document.activeElement && document.activeElement.id })");
  await ev("document.querySelector('#historyList .history-hit[data-hit-session=\"btn-1\"]').click()");
  const hitOpenOk = await waitFor("activeHistoryId === 'btn-1' && document.querySelector('#thread .msg.is-flash-hit') !== null", 7000);
  const hitOpen = await ev("({ page: document.body.dataset.page, flashId: (document.querySelector('#thread .msg.is-flash-hit')||{}).dataset ? document.querySelector('#thread .msg.is-flash-hit').dataset.messageId : '', active: activeHistoryId, searchVal: document.getElementById('historySearch').value, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("(() => { const s = document.getElementById('historySearch'); s.value = ''; s.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(250);
  check('Sidebar search shows a searching state immediately (no false "No chats found"), lists message hits with kinds, and opening a hit loads the chat and highlights the matching message',
    loadingSnap.text.includes('Searching messages and study aids') && loadingSnap.hits === 0 && loadingSnap.focus === 'historySearch' && hitsOk && hits.hits.some(h => h.session === 'btn-1' && /open lattice/i.test(h.snippet || '')) && hits.focus === 'historySearch' &&
    hitOpenOk && hitOpen.page === 'tutor' && hitOpen.active === 'btn-1' && /^[0-9]+$/.test(hitOpen.flashId || '') && /^btn-1$/.test(hitOpen.active),
    JSON.stringify({ loadingSnap: { text: String(loadingSnap.text).slice(0, 160), hits: loadingSnap.hits, focus: loadingSnap.focus }, hitsOk, hits, hitOpenOk, hitOpen }));

  // ── 11. Palette ?message search opens hit ────────────────────────────
  await ev("openCmdk()"); await sleep(220);
  await ev("(() => { const i = document.getElementById('cmdkInput'); i.focus(); i.value = '?compares mass'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const palSearchOk = await waitFor("document.querySelectorAll('#cmdkList .cmdk-item').length >= 1 && /Messages/.test(document.getElementById('cmdkList').textContent)", 6000);
  await sleep(180);
  const palS = await ev("({ groups: [...document.querySelectorAll('#cmdkList .cmdk-group')].map(g => g.textContent), rows: [...document.querySelectorAll('#cmdkList .cmdk-item')].map(r => r.textContent.slice(0, 90)), active: document.getElementById('cmdkInput').getAttribute('aria-activedescendant'), inputVal: document.getElementById('cmdkInput').value })");
  await ev("(() => { const i = document.getElementById('cmdkInput'); i.value = '?zzzznotfound'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const palEmpty = await waitFor("/No messages match/.test(document.getElementById('cmdkList').textContent || '')", 5000);
  await ev("(() => { const i = document.getElementById('cmdkInput'); i.value = '?compares mass'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await waitFor("document.querySelectorAll('#cmdkList .cmdk-item').length >= 1 && /Messages/.test(document.getElementById('cmdkList').textContent)", 6000);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  const palOpenHit = await waitFor("document.getElementById('commandPalette').hidden && activeHistoryId === 'btn-1' && document.querySelector('#thread .msg.is-flash-hit') !== null", 7000);
  const palHitInfo = await ev("({ paletteHidden: document.getElementById('commandPalette').hidden, active: activeHistoryId, flash: !!document.querySelector('#thread .msg.is-flash-hit'), page: document.body.dataset.page })");
  check('Palette ?query searches every message, shows Messages hits, an empty-state hint, and Enter opens the hit chat with the matched message highlighted',
    palSearchOk && palS.groups.includes('Messages') && palS.rows.some(t => /btn-1|density/i.test(t)) && palS.active === 'cmdk-opt-0' && palS.inputVal === '?compares mass' && palEmpty && palOpenHit && palHitInfo.paletteHidden && palHitInfo.active === 'btn-1' && palHitInfo.flash && palHitInfo.page === 'tutor',
    JSON.stringify({ palSearchOk, palS, palEmpty, palOpenHit, palHitInfo }));

  await shot('history-final');
  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError/i.test(e));
  check('No uncaught exceptions or console errors across the history/real-backend button pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nHISTORY BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('HISTORY QA FATAL', e && e.stack || e); process.exit(2); });
