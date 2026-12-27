#!/usr/bin/env node
/* Browser QA for v2 Check-the-AI cards: verdict-first check, sound card, fix stage,
   real /api/code_review + Postgres hydration, live fast-path card, responsive. */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8792';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_verify_v2_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail && !ok ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }

const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, os, sys
os.environ['ZIVO_DATABASE_URL'] = os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test'
import history_db, learning_blocks as lb
spec = json.loads(sys.argv[1])
with history_db._connect() as conn:
    conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-verify-%'")
    conn.execute("DELETE FROM learner_profile")
for s in spec.get('sessions', []):
    for t in s['turns']:
        blocks = []
        for raw in t['blocks']:
            b, err = lb.normalize_study_block(raw)
            if err or b is None:
                raise SystemExit('bad fixture block: ' + str(err))
            blocks.append(b)
        history_db.save_turn(s['id'], t['user'], t['reply'], blocks=blocks, reasoning_effort='max', llm_runner='pi')
`;
const dbFixture = spec => execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8' });

const deck = JSON.parse(fs.readFileSync(path.join(process.cwd(), 'qa_fixtures', 'codereview_deck.json'), 'utf8')).cards;
const SOUND = deck.find(c => c.language === 'Python' && c.task === 'check' && c.verdict === 'sound');
const BUGGY = deck.find(c => c.language === 'Python' && c.task === 'check' && c.verdict === 'buggy' && c.difficulty === 'intro');
const FIX = deck.find(c => c.language === 'Python' && c.task === 'fix' && c.title === 'Fix this Python function' && c.prompt.includes('add every number'));
const RUN = 'qa-verify-' + Date.now().toString(36);
dbFixture({ sessions: [{ id: RUN, turns: [{ user: 'Check this Python code.', reply: 'Check this code. Is it right or wrong?', blocks: [SOUND, BUGGY, FIX] }] }] });

(async () => {
  let cleaned = false; let qaPage = null;
  const cleanup = () => { if (cleaned) return; cleaned = true; try { dbFixture({ cleanup: true }); } catch (e) { console.log('cleanup warning: ' + e.message); } };
  try {
    const created = await (await fetch(CDP + '/json/new?about:blank', { method: 'PUT' })).json();
    const page = created && created.webSocketDebuggerUrl ? created : null;
    qaPage = page;
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(80); } return false; };
    const waitReady = async () => { for (let k = 0; k < 120; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(650); };
    const load = async hash => { await send('Page.navigate', { url: APP + '/?qa=verify' + Date.now() + (hash || '') }); await waitReady(); };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const setTheme = async theme => { await ev("localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ")"); };
    const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const apiState = async () => (await (await fetch(APP + '/api/sessions/' + RUN)).json()).messages[1].code_reviews;

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 1);
    await send('Page.navigate', { url: APP + '/' }); await waitReady();
    await setTheme('dark');
    await load('#chat=' + encodeURIComponent(RUN));
    const ready = await waitFor("document.querySelectorAll('.cr2-card').length === 3", 9000);
    check('history loads three v2 cards', ready, await ev("document.querySelectorAll('.cr2-card').length"));
    const init = await ev(`(() => {
      const cards = [...document.querySelectorAll('.cr2-card')];
      const html = document.getElementById('thread').textContent;
      const c0 = cards[0];
      return {
        count: cards.length,
        verdicts: [...c0.querySelectorAll('.cr2-verdict, .cr2-not-sure')].map(b => b.textContent),
        lines: [...c0.querySelectorAll('.cr-line')].map(b => b.querySelector('.cr-code').textContent),
        leakExplanation: /A list of length n has valid indexes|reads one slot past the end/.test(html),
        leakAnswerLineClass: document.querySelectorAll('.cr2-card .cr-line.is-correct').length,
        checkDisabled: c0.querySelector('.cr-check').disabled,
        revealText: c0.querySelector('.cr-reveal').textContent,
        lang: c0.querySelector('.cr-lang').textContent,
        provenance: (c0.querySelector('.cr2-provenance') || {}).textContent || '',
        footerHidden: c0.querySelector('.cr2-footer').hidden
      };
    })()`);
    check('v2 cards show verdict-first controls, provenance, code lines and hide answer keys before an attempt',
      init.count === 3 && init.verdicts.join('|') === 'Looks right|Has a bug|Not sure' && init.lines.length === 4 &&
      !init.leakExplanation && init.leakAnswerLineClass === 0 && init.checkDisabled === true && init.revealText === 'Show answer' && init.lang === 'Python' && init.provenance === 'From the vetted set' && init.footerHidden === true,
      JSON.stringify(init));

    // Trace It stepper on the sound card before solving it.
    await ev(`(() => {
      const c = document.querySelectorAll('.cr2-card')[0];
      c.querySelector('.cr2-not-sure').click();
      const tb = [...c.querySelectorAll('.cr2-mini-btn')].find(b => b.textContent === 'Trace it');
      if (tb) tb.click();
      return true;
    })()`);
    const traceReady = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[0]; const t=c.querySelector('.cr2-trace'); return !!(t && !t.hidden && /Step 1 of/.test(t.textContent) && t.querySelectorAll('.cr2-trace-var').length >= 1); })()", 4000);
    const traceStep1 = await ev("(() => { const t=document.querySelectorAll('.cr2-card')[0].querySelector('.cr2-trace'); return { text: t.textContent, highlighted: document.querySelectorAll('.cr2-card')[0].querySelectorAll('.cr-line.is-trace-line').length }; })()");
    await ev("(() => { const t=document.querySelectorAll('.cr2-card')[0].querySelector('.cr2-trace'); const b=[...t.querySelectorAll('.cr2-mini-btn')].find(x => x.textContent === 'Next step'); if (b) b.click(); return true; })()");
    await sleep(150);
    const traceStep2 = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[0]; const t=c.querySelector('.cr2-trace'); return { text: t.textContent, highlighted: c.querySelectorAll('.cr-line.is-trace-line').length }; })()");
    check('Trace It opens an authored stepper, shows variable values and highlights lines across steps',
      traceReady && /line 1/.test(traceStep1.text) && traceStep1.highlighted >= 1 && traceStep2.text !== traceStep1.text && traceStep2.highlighted >= 1,
      JSON.stringify({ traceReady, traceStep1, traceStep2 }));
    await ev("document.querySelectorAll('.cr2-card')[0].querySelector('.cr2-trace .cr2-link-btn').click(); true");

    // Card 0: sound card.
    const sound1 = await ev(`(() => {
      const c = document.querySelectorAll('.cr2-card')[0];
      [...c.querySelectorAll('.cr2-verdict')].find(b => b.textContent === 'Looks right').click();
      const ta = c.querySelector('.cr-explain');
      ta.value = 'The empty list is handled by the early return and len(items) - 1 is the last valid index.';
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      const enabled = !c.querySelector('.cr-check').disabled;
      c.querySelector('.cr-check').click();
      return { enabled };
    })()`);
    const soundOk = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[0]; return !c.querySelector('.cr-result').hidden && /Correct - the code is sound/.test(c.querySelector('.cr-verdict').textContent); })()", 5000);
    const soundView = await ev(`(() => {
      const c = document.querySelectorAll('.cr2-card')[0];
      return {
        verdict: c.querySelector('.cr-verdict').textContent,
        solutionHidden: c.querySelector('.cr-solution').hidden,
        why: c.querySelector('.cr2-sol-why .cr-sol-text').textContent,
        locked: [...c.querySelectorAll('.cr2-verdict')].every(b => b.disabled),
        footerHidden: c.querySelector('.cr2-footer').hidden,
        reportVisible: !c.querySelector('.cr2-report-row').hidden
      };
    })()`);
    check('sound card accepts Looks right with a reason, solves, shows why and locks with footer/report controls',
      sound1.enabled && soundOk && soundView.verdict === 'Correct - the code is sound.' && !soundView.solutionHidden && /The guard handles the empty list/.test(soundView.why) && soundView.locked && !soundView.footerHidden && soundView.reportVisible,
      JSON.stringify({ sound1, soundOk, soundView }));

    // Report action on solved card.
    await ev("document.querySelectorAll('.cr2-card')[0].querySelector('.cr2-report-link').click()");
    await sleep(400);
    const reported = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[0]; return { text: c.querySelector('.cr2-report-link').textContent, disabled: c.querySelector('.cr2-report-link').disabled }; })()");
    const st1 = await apiState();
    check('report action on a solved v2 card persists and updates the link',
      reported.disabled && /Reported/.test(reported.text) && st1['0'] && st1['0'].reported === true && st1['0'].report_kind === 'wrong_snippet',
      JSON.stringify({ reported, st: st1['0'] }));

    // Card 1: buggy card, wrong verdict first then exact.
    await ev(`(() => { const c=document.querySelectorAll('.cr2-card')[1]; [...c.querySelectorAll('.cr2-verdict')].find(b => b.textContent === 'Has a bug').click(); c.querySelector('.cr-line[data-line="2"]').click(); const ta=c.querySelector('.cr-explain'); ta.value='wrong because bad code'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()`);
    const weakReason = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[1]; return !c.querySelector('.cr-result').hidden && /explain why/i.test(c.querySelector('.cr-verdict').textContent); })()", 5000);
    const weakState = (await apiState())['1'];
    check('buggy card rejects a filler reason with missing_reason and stays retryable',
      weakReason && weakState && weakState.status === 'wrong' && weakState.reason === 'missing_reason' && weakState.stage === 'judge',
      JSON.stringify(weakState));
    const witnessInfo = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[1]; const w=c.querySelector('.cr2-witness'); const detail=c.querySelector('.cr2-feedback-detail'); return { visible: !!(w && !w.hidden), detail: detail ? detail.textContent : '' }; })()");
    await ev("(() => { const c=document.querySelectorAll('.cr2-card')[1]; const b=c.querySelector('.cr2-witness .cr2-mini-btn'); if (b) b.click(); return true; })()");
    const witnessShown = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[1]; const t=c.querySelector('.cr2-witness-text'); return !!(t && !t.hidden && /expected/.test(t.textContent)); })()", 3000);
    check('wrong attempt shows missing-idea feedback and an opt-in witness input',
      witnessInfo.visible && /missing/.test(witnessInfo.detail) && witnessShown, JSON.stringify({ witnessInfo, witnessShown }));
    await ev(`(() => { const c=document.querySelectorAll('.cr2-card')[1]; const ta=c.querySelector('.cr-explain'); ta.value='len(items) is one past the last valid index, so it raises IndexError instead of returning the item.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()`);
    const buggyOk = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[1]; return !c.querySelector('.cr2-fix-section').hidden && /now fix it/i.test(c.querySelector('.cr-verdict').textContent); })()", 5000);
    const buggyView = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[1]; return { correct: [...c.querySelectorAll('.cr-line.is-correct')].map(b=>b.dataset.line), fixSectionHidden: c.querySelector('.cr2-fix-section').hidden, editVisible: !c.querySelector('.cr2-edit-wrap').hidden, solHidden: c.querySelector('.cr-solution').hidden, witnessAvailable: !c.querySelector('.cr2-witness').hidden }; })()");
    check('buggy check enters the fix stage, shows the marked line, with edit input and no reference fix yet',
      buggyOk && buggyView.correct.join(',') === '2' && !buggyView.fixSectionHidden && buggyView.editVisible && buggyView.solHidden,
      JSON.stringify(buggyView));
    await ev("(() => { const c=document.querySelectorAll('.cr2-card')[1]; const s=c.querySelector('.cr2-fix-section'); s.querySelector('.cr2-line-input').value='return items[len(items) - 1]'; s.querySelector('.cr2-line-input').dispatchEvent(new Event('input',{bubbles:true})); s.querySelector('.cr-check').click(); return true; })()");
    const buggyFixed = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[1]; return /Fix accepted/.test(c.querySelector('.cr-verdict').textContent); })()", 5000);
    const buggyDoneView = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[1]; return { solHidden: c.querySelector('.cr-solution').hidden, fix: c.querySelector('.cr2-sol-fix .cr-fix-code').textContent, locked: [...c.querySelectorAll('.cr2-verdict')].every(b=>b.disabled) }; })()");
    check('fixing the buggy check line locks the card and reveals the reference fix',
      buggyFixed && !buggyDoneView.solHidden && buggyDoneView.fix === 'return items[len(items) - 1]' && buggyDoneView.locked,
      JSON.stringify(buggyDoneView));
    const twinVisible = await ev("(() => [...document.querySelectorAll('.cr2-card')[1].querySelectorAll('.cr2-footer-btn')].some(b => /Try a twin/.test(b.textContent)))()");
    check('solved card offers a twin action in the footer', twinVisible);

    // Card 2: fix task staged flow.
    await ev(`(() => { const c=document.querySelectorAll('.cr2-card')[2]; [...c.querySelectorAll('.cr2-verdict')].find(b => b.textContent === 'Has a bug').click(); c.querySelector('.cr-line[data-line="4"]').click(); const ta=c.querySelector('.cr-explain'); ta.value='total is overwritten on each loop and returns only the last number; use += to accumulate the sum.'; ta.dispatchEvent(new Event('input',{bubbles:true})); c.querySelector('.cr-check').click(); return true; })()`);
    const fixStage = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[2]; return !c.querySelector('.cr2-fix-section').hidden; })()", 5000);
    const fixStageView = await ev(`(() => { const c=document.querySelectorAll('.cr2-card')[2]; const s=c.querySelector('.cr2-fix-section'); return {
      heading: s.querySelector('.cr2-fix-heading').textContent,
      options: s.querySelectorAll('.cr2-fix-option').length,
      optionTexts: [...s.querySelectorAll('.cr2-fix-option')].map(b => b.textContent),
      canonicalShown: /total \\+= n/.test(s.textContent),
      judgeLocked: [...c.querySelectorAll('.cr2-verdict')].every(b => b.disabled),
      fixDisabled: [...s.querySelectorAll('.cr2-fix-option')].every(b => b.disabled),
      result: c.querySelector('.cr-result .cr-verdict').textContent
    }; })()`);
    const st2 = (await apiState())['2'];
    check('fix card keeps judge result solved but unlocks the fix stage with 3-4 options and no canonical fix shown',
      fixStage && /Right call - now fix it/.test(fixStageView.result) && fixStageView.options === 4 && !fixStageView.canonicalShown && fixStageView.judgeLocked && !fixStageView.fixDisabled && st2 && st2.stage === 'fix' && st2.status === 'solved',
      JSON.stringify({ fixStageView, st2 }));
    // Wrong option B then correct option A.
    await ev("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const s=c.querySelector('.cr2-fix-section'); const b=[...s.querySelectorAll('.cr2-fix-option')].find(x => x.dataset.fixId === 'B'); b.click(); s.querySelector('.cr-check').click(); return true; })()");
    await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const r=c.querySelector('.cr2-fix-section .cr-result'); return !r.hidden && /Not quite/.test(r.querySelector('.cr-verdict').textContent); })()", 5000);
    const stWrong = (await apiState())['2'];
    const wrongCopy = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const r=c.querySelector('.cr2-fix-section .cr-result'); return r.querySelector('.cr-feedback-text').textContent; })()");
    check('wrong fix option stays retryable with misconception feedback and unlocks nothing else',
      stWrong && stWrong.fix_pass === false && stWrong.fix_reason === 'wrong_fix' && stWrong.stage === 'fix' && /ignores the earlier sum|negative running total/.test(wrongCopy) || /earlier|sum/.test(wrongCopy || ''),
      JSON.stringify({ stWrong, wrongCopy }));
    await ev("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const s=c.querySelector('.cr2-fix-section'); const a=[...s.querySelectorAll('.cr2-fix-option')].find(x => x.dataset.fixId === 'A'); a.click(); s.querySelector('.cr2-why-wrap input').value='each pass adds n to the running total and the final total sums all numbers'; s.querySelector('.cr-check').click(); return true; })()");
    const fixDone = await waitFor("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const r=c.querySelector('.cr2-fix-section .cr-result'); return !r.hidden && /Fix accepted/.test(r.querySelector('.cr-verdict').textContent); })()", 5000);
    const stFix = (await apiState())['2'];
    const fixDoneView = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[2]; return { locked: [...c.querySelectorAll('.cr2-fix-option')].every(b=>b.disabled), fix: c.querySelector('.cr2-sol-fix .cr-fix-code').textContent, whyOk: /explains why it works/.test(c.querySelector('.cr2-fix-section .cr-feedback-text').textContent) }; })()");
    check('correct fix option accepts, records why, locks and reveals the canonical fix',
      fixDone && stFix && stFix.fix_ok === true && stFix.stage === 'done' && stFix.fix_why_ok === true && fixDoneView.locked && fixDoneView.fix === 'total += n',
      JSON.stringify({ stFix, fixDoneView }));

    // Edit mode: unmatched does not lock as wrong on a fresh card? Use reload test; test single-line edit on a fresh seeded fix card via new turn? We'll verify API later; UI edit available.
    // Reload and confirm persistence + projection.
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.cr2-card').length === 3", 9000);
    const reloadView = await ev(`(() => {
      const cards = [...document.querySelectorAll('.cr2-card')];
      const snap = c => ({
        verdict: c.querySelector('.cr-verdict').textContent,
        solHidden: c.querySelector('.cr-solution').hidden,
        locked: [...c.querySelectorAll('.cr2-verdict')].every(b => b.disabled)
      });
      return { one: snap(cards[0]), two: snap(cards[1]), three: snap(cards[2]), fix: cards[2].querySelector('.cr2-sol-fix .cr-fix-code').textContent };
    })()`);
    check('reload restores all three card states: sound solved, buggy fixed and fix completed with canonical fix',
      /Correct - the code is sound/.test(reloadView.one.verdict) && reloadView.one.locked && !reloadView.one.solHidden &&
      /Fix accepted/.test(reloadView.two.verdict) && reloadView.two.locked && !reloadView.two.solHidden &&
      /Fix accepted/.test(reloadView.three.verdict) && reloadView.three.locked && !reloadView.three.solHidden && reloadView.fix === 'total += n',
      JSON.stringify(reloadView));

    // Live fast-path card from the composer.
    await setTheme('light');
    await send('Page.navigate', { url: APP + '/?qa=verifylive' + Date.now() }); await waitReady();
    const live = await ev(`(() => {
      const btn = document.getElementById('zl-verify-btn');
      if (btn) { btn.click(); return { via: 'button', chooser: !!document.getElementById('zl-verify-chooser') }; }
      return { via: 'none' };
    })()`);
    await sleep(150);
    const chooserInfo = await ev(`(() => { const p=document.getElementById('zl-verify-chooser'); if (!p) return null; return { text: p.textContent, chips: [...p.querySelectorAll('.cr2-chooser-chip')].map(b=>b.textContent), actions: [...p.querySelectorAll('.cr2-chooser-go')].map(b=>b.textContent) }; })()`);
    check('Check code composer button opens the language/level chooser with all LeetCode languages, check and fix actions',
      live.via === 'button' && chooserInfo && /Python/.test(chooserInfo.text) && /JavaScript/.test(chooserInfo.text) && /SQL/.test(chooserInfo.text) &&
      /C\+\+/.test(chooserInfo.text) && /Java/.test(chooserInfo.text) && /Rust/.test(chooserInfo.text) && /TypeScript/.test(chooserInfo.text) &&
      /Surprise me/.test(chooserInfo.text) && !/Other language/.test(chooserInfo.text) && /Starter/.test(chooserInfo.text) &&
      chooserInfo.actions.join('|') === 'Check code|Fix the code',
      JSON.stringify({ live, chooserInfo }));
    // Trigger live card by choosing Python and Check code.
    await ev("(() => { const p=document.getElementById('zl-verify-chooser'); if (p) [...p.querySelectorAll('.cr2-chooser-chip')].find(b=>b.textContent==='Python').click(); return true; })()");
    await ev("(() => { const p=document.getElementById('zl-verify-chooser'); if (p) [...p.querySelectorAll('.cr2-chooser-go')].find(b=>/Check code/.test(b.textContent)).click(); return true; })()");
    const liveCard = await waitFor("document.querySelectorAll('.cr2-card').length === 1 && document.querySelector('.msg.ai[data-message-id]')", 9000);
    const liveInfo = await ev(`(() => { const c=document.querySelector('.cr2-card'); if (!c) return null; const txt=document.getElementById('thread').textContent; return {
      verdicts: [...c.querySelectorAll('.cr2-verdict, .cr2-not-sure')].map(b=>b.textContent),
      lang: c.querySelector('.cr-lang').textContent,
      leak: /reads one slot past the end|A list of length n has valid indexes/.test(txt),
      lines: c.querySelectorAll('.cr-line').length,
      msgId: (c.closest('.msg.ai') || {}).dataset ? c.closest('.msg.ai').dataset.messageId : ''
    }; })()`);
    check('composer flow creates a real live fast-path Python card with hidden answers and message id',
      liveCard && liveInfo && liveInfo.verdicts.length === 3 && liveInfo.lang === 'Python' && !liveInfo.leak && liveInfo.lines >= 2 && !!liveInfo.msgId,
      JSON.stringify({ liveCard, liveInfo }));
    await shot('live-card-light');

    // Typed code intent without a language pref opens the client chooser, then flows to a live card.
    await ev("fetch('/api/learning/action', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'verify_set', reset:true, persist:true})})");
    await send('Page.navigate', { url: APP + '/?qa=verifyask' + Date.now() }); await waitReady();
    await ev("(() => { const i=document.getElementById('input'); i.value='Give me a practice code check.'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    const askChooser = await waitFor("!!document.getElementById('zl-verify-chooser')", 4000);
    const askText = await ev("(() => { const p=document.getElementById('zl-verify-chooser'); return p ? p.textContent : ''; })()");
    const beforeSend = await ev("document.querySelectorAll('.msg.ai').length");
    check('typed code intent with no saved language opens the inline chooser instead of sending',
      askChooser && /Which language should the snippet be in/.test(askText) && beforeSend === 0, JSON.stringify({ askChooser, askText, beforeSend }));
    await ev("(() => { const p=document.getElementById('zl-verify-chooser'); [...p.querySelectorAll('.cr2-chooser-chip')].find(b=>b.textContent==='JavaScript').click(); [...p.querySelectorAll('.cr2-chooser-go')].find(b=>/Use this language/.test(b.textContent)).click(); return true; })()");
    const jsCard = await waitFor("document.querySelectorAll('.cr2-card').length === 1", 9000);
    const jsInfo = await ev("(() => { const c=document.querySelector('.cr2-card'); if (!c) return null; return { lang: c.querySelector('.cr-lang').textContent, chooser: !!document.getElementById('zl-verify-chooser') }; })()");
    const prefsAfter = await (await fetch(APP + '/api/learning/prefs')).json();
    check('choosing JavaScript in the typed chooser persists prefs and creates a JavaScript card',
      jsCard && jsInfo && jsInfo.lang === 'JavaScript' && !jsInfo.chooser && prefsAfter.prefs && prefsAfter.prefs.code && prefsAfter.prefs.code.lang === 'JavaScript',
      JSON.stringify({ jsCard, jsInfo, code: prefsAfter.prefs && prefsAfter.prefs.code }));
    await shot('typed-chooser-js');

    // Needs-code flow: "Fix this Java code." asks for the pasted code instead of inventing one.
    const cardsBefore = await ev("document.querySelectorAll('.cr2-card').length");
    await ev("document.getElementById('input').value='Fix this Java code.'; document.getElementById('input').dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); true");
    const needsCode = await waitFor("!!document.querySelector('.cr2-needs-code') && /Paste the Java code/.test(document.getElementById('thread').textContent)", 5000);
    const needsInfo = await ev("(() => { const n=document.querySelector('.cr2-needs-code'); return { text: n ? n.textContent : '', blocks: document.querySelectorAll('.cr2-needs-code').length, card: document.querySelectorAll('.cr2-card').length }; })()");
    check('Fix this Java code. with no code asks for a paste and does not generate a random card',
      needsCode && /Paste code/.test(needsInfo.text) && /Try a practice snippet/.test(needsInfo.text) && needsInfo.card === cardsBefore,
      JSON.stringify({ needsInfo, cardsBefore }));

    // Code Sense daily session starts from the Tools menu/API and offers the next card.
    await ev("ZivoVerify.verifySet({lang:'Python', level:'core', persist:true}).then(() => true)");
    await sleep(250);
    await ev("ZivoVerify.startCodeSense(); true");
    const senseOne = await waitFor("document.querySelectorAll('.cr2-card').length === 2 && document.querySelectorAll('.cr2-sense-next').length === 1 && /Code Sense 1 of 4/.test(document.getElementById('thread').textContent) && state === 'idle' && !inflight", 12000);
    const senseInfo = await ev("(() => { const user=[...document.querySelectorAll('#thread .msg.user')].map(r => r.textContent.trim()); const btn=document.querySelector('.cr2-sense-next'); return { users: user, btn: btn ? btn.textContent : '', cardCount: document.querySelectorAll('.cr2-card').length }; })()");
    await ev("(() => { const b=document.querySelector('.cr2-sense-next'); if (b) b.click(); return true; })()");
    const senseTwo = await waitFor("document.querySelectorAll('.cr2-card').length === 3 && /Code Sense 2 of 4/.test(document.getElementById('thread').textContent) && document.querySelectorAll('.cr2-sense-next').length === 1", 12000);
    check('Code Sense starts a guided 4-step session and advances to the next card',
      senseOne && senseTwo && /Code Sense 1 of 4/.test(senseInfo.users[senseInfo.users.length - 1] || '') && senseInfo.cardCount === 2,
      JSON.stringify({ senseOne, senseTwo, senseInfo }));

    // Responsive 390 light and 280 fold dark.
    await viewport(390, 844, true, 2);
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.cr2-card').length === 3", 9000);
    await sleep(250);
    const mobile = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[2]; const r=c.getBoundingClientRect(); const btn=c.querySelector('.cr2-verdict'); return { sw: document.documentElement.scrollWidth, vw: innerWidth, l: Math.round(r.left), r: Math.round(r.right), btnH: Math.round(btn.getBoundingClientRect().height), chooser: !!document.getElementById('zl-verify-btn') }; })()");
    check('390 px mobile light fits the v2 card without horizontal page overflow and keeps code button',
      mobile.sw <= mobile.vw && mobile.l >= 0 && mobile.r <= 390 && mobile.btnH >= 36 && mobile.chooser, JSON.stringify(mobile));
    await shot('card-mobile-light');
    await viewport(280, 653, true, 2);
    await setTheme('dark');
    await load('#chat=' + encodeURIComponent(RUN));
    await waitFor("document.querySelectorAll('.cr2-card').length === 3", 9000);
    await sleep(250);
    const fold = await ev("(() => { const c=document.querySelectorAll('.cr2-card')[0]; const r=c.getBoundingClientRect(); return { sw: document.documentElement.scrollWidth, vw: innerWidth, l: Math.round(r.left), r: Math.round(r.right), bg: getComputedStyle(c).backgroundColor, shadow: getComputedStyle(c).boxShadow }; })()");
    check('280 px fold dark fits flat v2 card with no overflow and no shadow',
      fold.sw <= fold.vw && fold.l >= 0 && fold.r <= 280 && fold.shadow === 'none', JSON.stringify(fold));
    await shot('card-fold-dark');
    await viewport(1440, 900, false, 1);

    check('zero console errors during v2 QA', errors.length === 0, JSON.stringify(errors.slice(0, 6)));
  } catch (e) {
    console.log('FAIL  QA crashed: ' + (e && e.stack || e));
    fail++;
  } finally {
    cleanup();
  }
  console.log('SUMMARY pass=' + pass + ' fail=' + fail);
  if (fail) console.log('FAILURES: ' + failures.join(' | '));
  try { if (qaPage && qaPage.id) await fetch(CDP + '/json/close/' + page.id); } catch (e) {}
  process.exit(fail ? 1 : 0);
})();
