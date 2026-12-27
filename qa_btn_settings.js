#!/usr/bin/env node
// Button-by-button E2E: Progress (Today digest actions, loose ends, report windows/exports/print/retry)
// + Settings (appearance/reading, voice/speed/hands-free, thinking, install prompt, How I learn style
// chips rollback + goal CRUD, Your data: backups, exports, residue, retention+prune, merge/replace
// restore with goal-linked chats, restore from file + corrupt file, delete chats, delete everything).
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
const APP = 'http://127.0.0.1:8791';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 5200))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1500) : '')); } }
function db(script) {
  const full = "import history_db as _init_h\n_init_h.init_db(force=False)\n" + script;
  const r = spawnSync(PY, ['-c', full], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 60000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1200));
  return r.stdout.trim();
}
fs.rmSync('/tmp/zivo_smoke_backups', { recursive: true, force: true });
fs.mkdirSync('/tmp/zivo_smoke_backups', { recursive: true });
const seed = JSON.parse(db("exec(open('qa_seed_settings.py').read())").split('\n').pop());

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_settings' });
  const { ev, waitFor, send, shot, errors } = c;
  await c.load('light');
  await waitFor("document.querySelectorAll('.history-item').length === 5", 8000);
  await sleep(300);
  await ev("(() => { if (window.__route2) return true; window.__route2 = true; window.__origF = window.fetch; window.__fails = {}; window.__mocks = {}; window.__calls = []; window.__xss = undefined; window.__jsonResp = (o, s) => new Response(JSON.stringify(o), { status: s || 200, headers: { 'Content-Type': 'application/json' } }); window.fetch = function (u, o) { const us = String(u), m = ((o && o.method) || 'GET').toUpperCase(); let body = null; try { body = o && typeof o.body === 'string' ? JSON.parse(o.body) : null; } catch (e) {} window.__calls.push({ u: us, m, body }); for (const k of Object.keys(window.__mocks)) { if (us.indexOf(k) === 0) { const f = window.__mocks[k]; if (f && f.method && f.method !== m) continue; return Promise.resolve().then(() => f(us, m, body, o)).then(res => res instanceof Response ? res : (res && typeof res === 'object' && 'obj' in res ? window.__jsonResp(res.obj, res.status) : window.__jsonResp(res))); } } for (const k of Object.keys(window.__fails)) { if (us.indexOf(k) === 0) { const f = window.__fails[k]; if (f && f.method && f.method !== m) continue; if (f.left > 0) { f.left--; return Promise.resolve(window.__jsonResp({ ok: false, error: f.error || 'QA forced failure' }, f.status || 500)); } } } return window.__origF.apply(this, arguments); }; return true; })()");

  // ════════════ Progress page ════════════
  await ev("document.querySelector('.side-nav-item[data-page-link=\"progress\"]').click()");
  const progReady = await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayCard') && document.querySelectorAll('#reportCard .rpt-cell').length === 6 && document.querySelectorAll('#reportCard .rpt-bar').length === 7", 9000);
  await sleep(300);
  const prog0 = await ev(`(() => {
    const card = document.getElementById('todayCard'), rep = document.getElementById('reportCard');
    return { todayText: card.textContent.replace(/\\s+/g, ' ').slice(0, 300), chips: [...card.querySelectorAll('.today-chip')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()), loose: card.querySelectorAll('.today-list .pr-row').length, actions: [...card.querySelectorAll('.today-actions .pg-btn')].map(b => b.textContent),
      cells: [...rep.querySelectorAll('.rpt-cell')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()), bars: rep.querySelectorAll('.rpt-bar').length, win: (rep.querySelector('.rpt-window.is-active')||{}).textContent, pref: [...rep.querySelectorAll('.rpt-window')].map(w => w.getAttribute('aria-pressed')), csv: document.getElementById('rptCsvLink').getAttribute('href'), html: document.getElementById('rptHtmlLink').getAttribute('href'), dlCsv: document.getElementById('rptCsvLink').download, dlHtml: document.getElementById('rptHtmlLink').download, xss: window.__xss };
  })()`);
  await ev("document.getElementById('todayReviewBtn').click()");
  const revOpen = await waitFor("!document.getElementById('reviewOverlay').hidden", 5000);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(350);
  const revClosed = await ev("({ hidden: document.getElementById('reviewOverlay').hidden, page: document.body.dataset.page })");
  const looseBefore = await ev("(() => { const row = document.querySelector('#todayCard .today-list .pr-row'); return row ? { text: row.textContent.replace(/\\s+/g, ' ').slice(0, 120), hasOpen: !!row.querySelector('.pg-btn') } : null; })()");
  await ev("document.querySelector('#todayCard .today-list .pr-row .pg-btn').click()");
  const looseOpenOk = await waitFor("document.body.dataset.page === 'tutor' && activeHistoryId === 'btn-1' && !!document.querySelector('#thread .quiz')", 8000);
  await sleep(350);
  const looseOpen = await ev("({ page: document.body.dataset.page, active: activeHistoryId, quiz: !!document.querySelector('#thread .quiz'), answered: document.querySelector('#thread .quiz').classList.contains('answered') })");
  await ev("document.querySelector('.side-nav-item[data-page-link=\"progress\"]').click()");
  await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayPracticeBtn') && document.querySelectorAll('#reportCard .rpt-bar').length === 7", 9000); await sleep(250);
  await ev("document.getElementById('todayPracticeBtn').click()");
  const pracNav = await waitFor("document.body.dataset.page === 'practice'", 4000);
  await ev("document.querySelector('.side-nav-item[data-page-link=\"progress\"]').click()");
  await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayRefreshBtn') && document.querySelectorAll('#reportCard .rpt-cell').length === 6", 9000); await sleep(250);
  await ev("document.getElementById('todayRefreshBtn').click()");
  const refreshOk = await waitFor("document.body.dataset.page === 'progress' && !!document.getElementById('todayCard') && document.querySelectorAll('#reportCard .rpt-bar').length === 7", 9000);
  await sleep(200);
  check('Progress: Today card shows next step, chips and loose ends; Open review room/Escape, loose-end Open (loads the chat) and Open Practice hub navigate correctly; Refresh re-renders; report card starts on 7 days with 6 metric cells, 7 bars and export links',
    progReady && prog0.todayText.length > 40 && prog0.chips.length === 5 && prog0.chips.some(c => /Due reviews/.test(c)) && prog0.loose >= 1 && prog0.actions.join('|') === 'Open review room|Open Practice hub|Refresh' &&
    revOpen && revClosed.hidden && revClosed.page === 'progress' && looseBefore && looseBefore.hasOpen && looseOpenOk && looseOpen.page === 'tutor' && looseOpen.active === 'btn-1' && looseOpen.quiz && !looseOpen.answered && pracNav && refreshOk &&
    prog0.cells.length === 6 && prog0.cells.every(c => !/NaN|undefined/.test(c)) && prog0.bars === 7 && prog0.win === '7 days' && prog0.pref.join(',') === 'true,false,false' && /days=7&format=csv/.test(prog0.csv || '') && /days=7&format=html/.test(prog0.html || '') && /\.csv$/.test(prog0.dlCsv || '') && /\.html$/.test(prog0.dlHtml || '') && prog0.xss === undefined,
    JSON.stringify({ progReady, prog0, revOpen, revClosed, looseBefore, looseOpenOk, looseOpen, pracNav, refreshOk }));

  // Report windows, print, retry, exports
  await ev("document.querySelector('#reportCard .rpt-window[data-rpt-days=\"30\"]').click()");
  const win30Ok = await waitFor("document.querySelector('#reportCard .rpt-window.is-active') && document.querySelector('#reportCard .rpt-window.is-active').textContent === '30 days' && document.querySelectorAll('#reportCard .rpt-bar').length === 30", 7000);
  await sleep(250);
  const w30 = await ev("({ active: document.querySelector('#reportCard .rpt-window.is-active').textContent, bars: document.querySelectorAll('#reportCard .rpt-bar').length, csv: document.getElementById('rptCsvLink').getAttribute('href'), html: document.getElementById('rptHtmlLink').getAttribute('href'), cells: [...document.querySelectorAll('#reportCard .rpt-cell')].map(c => c.textContent.replace(/\\s+/g, ' ').trim()) })");
  const printOk = await ev("(() => { window.__realOpen = window.open; window.__openCalls = []; window.open = function (u, t, f) { window.__openCalls.push({ u: u, t: t, f: f || '' }); const w = { opener: 'x' }; window.__lastWin = w; return w; }; document.getElementById('rptPrintBtn').click(); return { calls: window.__openCalls.slice(), opener: window.__lastWin.opener, toast: (document.querySelector('.toast')||{}).textContent || '' }; })()");
  const printBlocked = await ev("(() => { window.__openCalls = []; window.open = function (u, t, f) { window.__openCalls.push({ u: u, t: t, f: f || '' }); return null; }; document.getElementById('rptPrintBtn').click(); const t = (document.querySelector('.toast')||{}).textContent || ''; window.open = window.__realOpen; return { calls: window.__openCalls.slice(), toast: t }; })()");
  await sleep(150);
  await ev("window.__fails['/api/report'] = { left: 1, status: 500, error: 'Report failed QA' }; document.querySelector('#reportCard .rpt-window[data-rpt-days=\"7\"]').click()");
  const repErrOk = await waitFor("!!document.querySelector('#reportCard .pg-error') && /Report failed QA/.test(document.getElementById('reportCard').textContent) && !!document.querySelector('#reportCard .pg-error .pg-btn')", 6000);
  await sleep(250);
  const repErr = await ev("({ err: document.querySelector('#reportCard .pg-error').textContent, bars: document.querySelectorAll('#reportCard .rpt-bar').length, active: document.querySelector('#reportCard .rpt-window.is-active').textContent, btn: document.querySelector('#reportCard .pg-error .pg-btn').textContent })");
  const repCallsBefore = await ev("window.__calls.filter(c => c.u.indexOf('/api/report') === 0).length");
  await ev("document.querySelector('#reportCard .pg-error .pg-btn').click()");
  const repRetryOk = await waitFor("!document.querySelector('#reportCard .pg-error') && document.querySelector('#reportCard .rpt-window.is-active') && document.querySelector('#reportCard .rpt-window.is-active').textContent === '7 days' && document.querySelectorAll('#reportCard .rpt-bar').length === 7", 7000);
  await sleep(250);
  const repRetry = await ev("({ err: !!document.querySelector('#reportCard .pg-error'), bars: document.querySelectorAll('#reportCard .rpt-bar').length, active: document.querySelector('#reportCard .rpt-window.is-active').textContent, calls: window.__calls.filter(c => c.u.indexOf('/api/report') === 0).length, body: document.getElementById('reportCard').textContent.replace(/\\s+/g, ' ').slice(0, 120) })");
  await ev("document.querySelector('#reportCard .rpt-window[data-rpt-days=\"90\"]').click()");
  const win90Ok = await waitFor("document.querySelector('#reportCard .rpt-window.is-active') && document.querySelector('#reportCard .rpt-window.is-active').textContent === '90 days' && document.querySelectorAll('#reportCard .rpt-bar').length === 90", 7000);
  const exp = await ev("(async () => { const c = await fetch('/api/report?days=30&format=csv'); const ct = await c.text(); const h = await fetch('/api/report?days=30&format=html'); const ht = await h.text(); const j = await (await fetch('/api/report?days=30')).json(); return { csvStatus: c.status, csvLines: ct.split('\\n').length, csvHead: ct.split('\\n')[0], csvHasWindow: ct.includes('window,quiz_accuracy') && ct.includes(',30,'), htmlStatus: h.status, htmlTitle: /Zivo progress report/.test(ht), htmlFlat: !/(linear-gradient|box-shadow|text-shadow)/.test(ht), htmlEsc: !/<script>alert/.test(ht), jsonWindows: Object.keys((j.report && j.report.windows) || j.windows || {}) }; })()");
  check('Progress report: 30/90 day windows reload their bars and links; Print opens the HTML report without noopener, severs opener, and only warns when popups are blocked; a failed window switch shows an error over the report and Try again recovers; CSV/HTML/JSON report endpoints are healthy',
    win30Ok && w30.active === '30 days' && w30.bars === 30 && /days=30&format=csv/.test(w30.csv) && /days=30&format=html/.test(w30.html) && w30.cells.length === 6 && w30.cells.every(c => !/NaN|undefined/.test(c)) &&
    printOk.calls.length === 1 && /days=30&format=html/.test(printOk.calls[0].u || '') && printOk.calls[0].f === '' && printOk.opener === null && !/pop-ups|popups/i.test(printOk.toast || '') &&
    printBlocked.calls.length === 1 && printBlocked.toast === 'Allow pop-ups to open the printable report.' &&
    repErrOk && /Report failed QA/.test(repErr.err || '') && repErr.btn === 'Try again' && repErr.active === '7 days' && repErr.bars === 30 &&
    repRetryOk && !repRetry.err && repRetry.bars === 7 && repRetry.active === '7 days' && repRetry.calls === repCallsBefore + 1 && repRetry.body.length > 20 && win90Ok &&
    exp.csvStatus === 200 && exp.csvLines > 20 && exp.csvHead === 'section,key,label,window,from,to,value,numerator,denominator,unit' && exp.csvHasWindow && exp.htmlStatus === 200 && exp.htmlTitle && exp.htmlFlat && exp.htmlEsc,
    JSON.stringify({ win30Ok, w30, printOk, printBlocked, repErrOk, repErr, repCallsBefore, repRetryOk, repRetry, win90Ok, exp }));

  // ════════════ Settings page ════════════
  await ev("document.querySelector('.side-nav-item[data-page-link=\"settings\"]').click()");
  const setReady = await waitFor("document.body.dataset.page === 'settings' && !!document.getElementById('howILearnCard') && !!document.getElementById('dataSummaryLine') && document.querySelectorAll('#pageSettings .pg-card').length === 11", 9000);
  await sleep(350);
  const set0 = await ev("({ cards: [...document.querySelectorAll('#pageSettings .pg-card > .pg-card-title')].map(t => t.textContent), themeBtns: [...document.querySelectorAll('[data-theme-choice]')].map(b => b.dataset.themeChoice + ':' + b.getAttribute('aria-pressed')), readCard: !!document.getElementById('zrcReadingCard'), readChoices: document.querySelectorAll('#zrcReadingCard .zrc-opt').length, voices: [...document.querySelectorAll('[data-speed-choice]')].map(b => b.dataset.speedChoice + ':' + b.getAttribute('aria-pressed')), think: [...document.querySelectorAll('[data-reasoning-choice]')].map(b => b.dataset.reasoningChoice + ':' + b.getAttribute('aria-pressed')), styleChips: document.querySelectorAll('#howILearnCard .style-chip').length, goals: [...document.querySelectorAll('#goalList .goal-name')].map(g => g.textContent), dataBlocks: [...document.querySelectorAll('#dataCardBody .data-block h3')].map(h => h.textContent), noBackups: /No backups yet/.test(document.getElementById('dataCardBody').textContent) })");
  check('Settings page renders 11 cards in order, Appearance/Voice/Thinking controls reflect current state, How I learn shows style chips + seeded goal, and Your data starts with no backups and its data blocks',
    setReady && set0.cards.length === 11 && set0.cards[0] === 'Appearance' && set0.cards[1] === 'Language' && set0.cards[4] === 'Language model' && set0.cards[5] === 'Account' && set0.cards.includes('How I learn') && set0.cards.includes('Your data & backups') && set0.cards[10] === 'About you & memory' &&
    set0.themeBtns.join(',') === 'auto:false,light:true,dark:false' && set0.readCard && set0.readChoices === 22 && set0.voices.length === 5 && set0.voices.includes('1:true') && set0.think.join(',') === 'auto:true,low:false,high:false,max:false' &&
    set0.styleChips >= 18 && set0.goals.join(',') === 'Biology final' && set0.dataBlocks.length >= 6 && set0.dataBlocks.includes('Backup & restore') && set0.dataBlocks.includes('Chat retention') && set0.dataBlocks.includes('Delete your data') && set0.noBackups,
    JSON.stringify(set0));

  // Appearance + voice + thinking + install
  await ev("(() => { const p = document.createElement('div'); p.id = 'qaReadProbe'; p.className = 'ai-text'; p.textContent = 'probe'; p.style.position = 'absolute'; p.style.left = '-9999px'; document.body.appendChild(p); return true; })()");
  const fsMd = await ev("getComputedStyle(document.getElementById('qaReadProbe')).fontSize");
  await ev("document.querySelector('[data-theme-choice=\"dark\"]').click()"); await sleep(420);
  const darkState = await ev("({ theme: document.documentElement.dataset.theme, stored: localStorage.getItem('zivo-theme'), pressed: [...document.querySelectorAll('[data-theme-choice]')].map(b => b.dataset.themeChoice + ':' + b.getAttribute('aria-pressed')) })");
  await ev("document.querySelector('[data-theme-choice=\"light\"]').click()"); await sleep(420);
  const lightState = await ev("document.documentElement.dataset.theme");
  await ev("document.querySelector('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"][data-zrc-value=\"sm\"]').click()"); await sleep(220);
  const readSm = await ev("({ prefs: ZivoReading.prefs().size, stored: (JSON.parse(localStorage.getItem('zivo-reading-prefs')||'{}')||{}).size, checked: [...document.querySelectorAll('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"]')].filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.zrcValue), fs: getComputedStyle(document.getElementById('qaReadProbe')).fontSize })");
  await ev("document.querySelector('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"][data-zrc-value=\"lg\"]').click()"); await sleep(220);
  const readLg = await ev("({ prefs: ZivoReading.prefs().size, stored: (JSON.parse(localStorage.getItem('zivo-reading-prefs')||'{}')||{}).size, checked: [...document.querySelectorAll('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"]')].filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.zrcValue), fs: getComputedStyle(document.getElementById('qaReadProbe')).fontSize })");
  await ev("document.querySelector('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"][data-zrc-value=\"md\"]').click()"); await sleep(220);
  const readMd = await ev("({ prefs: ZivoReading.prefs().size, stored: (JSON.parse(localStorage.getItem('zivo-reading-prefs')||'{}')||{}).size, checked: [...document.querySelectorAll('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"]')].filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.zrcValue), fs: getComputedStyle(document.getElementById('qaReadProbe')).fontSize })");
  await ev("document.getElementById('qaReadProbe').remove(); true");
  const appear0 = { dark: darkState, light: lightState };
  await ev("document.getElementById('setVoiceToggle').click()"); await sleep(220);
  const vOff = await ev("({ voice: voiceEnabled, pressed: document.getElementById('voiceToggleBtn').getAttribute('aria-pressed'), status: document.getElementById('setVoiceStatus').textContent, btn: document.querySelector('#setVoiceToggle span').textContent, bodyCls: document.body.classList.contains('voice-off') })");
  await ev("document.getElementById('setVoiceToggle').click()"); await sleep(220);
  const vOn = await ev("({ voice: voiceEnabled, pressed: document.getElementById('voiceToggleBtn').getAttribute('aria-pressed'), status: document.getElementById('setVoiceStatus').textContent, btn: document.querySelector('#setVoiceToggle span').textContent })");
  await ev("document.querySelector('[data-speed-choice=\"1.5\"]').click()"); await sleep(240);
  const spd1 = await ev("({ speed: voiceSpeed, label: document.getElementById('setSpeedValue').textContent, stored: localStorage.getItem('zivo-voice-speed'), pressed: [...document.querySelectorAll('[data-speed-choice]')].filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.speedChoice), range: document.getElementById('setVoiceRange').value, topLabel: document.getElementById('voiceSpeedLabel').textContent })");
  await ev("(() => { const r = document.getElementById('setVoiceRange'); r.value = '0.75'; r.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(240);
  const spd2 = await ev("({ speed: voiceSpeed, label: document.getElementById('setSpeedValue').textContent, pressed: [...document.querySelectorAll('[data-speed-choice]')].filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.speedChoice) })");
  await ev("document.querySelector('[data-speed-choice=\"1\"]').click()"); await sleep(220);
  await ev("document.getElementById('setHandsFreeToggle').click()"); await sleep(260);
  const hf1 = await ev("({ state: ZivoVoiceCmd.state().handsFree, stored: localStorage.getItem('zivo-hands-free'), cls: document.body.classList.contains('hands-free'), status: document.getElementById('setHandsFreeStatus').textContent, btn: document.querySelector('#setHandsFreeToggle span').textContent, pressed: document.getElementById('setHandsFreeToggle').getAttribute('aria-pressed') })");
  await ev("document.getElementById('setHandsFreeToggle').click()"); await sleep(260);
  const hf2 = await ev("({ state: ZivoVoiceCmd.state().handsFree, stored: localStorage.getItem('zivo-hands-free'), cls: document.body.classList.contains('hands-free'), status: document.getElementById('setHandsFreeStatus').textContent })");
  await ev("document.querySelector('[data-reasoning-choice=\"high\"]').click()"); await sleep(240);
  const th1 = await ev("({ reason: reasoningPref, pressed: [...document.querySelectorAll('[data-reasoning-choice]')].filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.reasoningChoice), btn: document.getElementById('reasonBtn').getAttribute('aria-label') || document.getElementById('reasonBtn').title })");
  await ev("document.querySelector('[data-reasoning-choice=\"auto\"]').click()"); await sleep(200);
  const th2 = await ev("reasoningPref");
  const inst0 = await ev("({ hidden: document.getElementById('setInstallBtn').hidden, hasPWA: typeof pwaState === 'object' })");
  await ev("(() => { const e = new Event('beforeinstallprompt'); e.preventDefault = function () {}; e.prompt = function () { window.__installPrompted = true; }; e.userChoice = Promise.resolve({ outcome: 'accepted' }); window.dispatchEvent(e); })()"); await sleep(220);
  const inst1 = await ev("({ hidden: document.getElementById('setInstallBtn').hidden })");
  await ev("document.getElementById('setInstallBtn').click()"); await sleep(380);
  const inst2 = await ev("({ hidden: document.getElementById('setInstallBtn').hidden, prompted: !!window.__installPrompted, toast: (document.querySelector('.toast')||{}).textContent || '', storedPrompt: !!pwaState.installPrompt })");
  check('Appearance + Voice + Thinking + Install: theme selector and Reading comfort size controls update CSS variables/localStorage and computed font size; quiet mode, speed presets + slider, hands-free toggle, thinking depth and the PWA install button all update UI + persistence; install prompt consumes the deferred event',
    appear0.dark.theme === 'dark' && appear0.dark.stored === 'dark' && appear0.dark.pressed.join(',') === 'auto:false,light:false,dark:true' && appear0.light === 'light' &&
    readSm.prefs === 'sm' && readSm.stored === 'sm' && readSm.checked.join(',') === 'sm' && readLg.prefs === 'lg' && readLg.stored === 'lg' && readLg.checked.join(',') === 'lg' && readMd.prefs === 'md' && readMd.stored === 'md' && readMd.checked.join(',') === 'md' && readSm.fs !== readMd.fs && readLg.fs !== readMd.fs && readMd.fs === fsMd && readLg.fs !== readSm.fs && fsMd === '16.5px' && readSm.fs === '15px' && readLg.fs === '18.5px' && readMd.fs === fsMd &&
    vOff.voice === false && vOff.pressed === 'false' && /Quiet mode/.test(vOff.status || '') && /Turn voice back on/.test(vOff.btn || '') && vOff.bodyCls && vOn.voice === true && vOn.pressed === 'true' && /speaks replies aloud/.test(vOn.status || '') && /Turn quiet mode on/.test(vOn.btn || '') &&
    spd1.speed === 1.5 && spd1.label === '1.5×' && spd1.stored === '1.5' && spd1.pressed.join(',') === '1.5' && spd1.range === '1.5' && spd1.topLabel === '1.5×' && spd2.speed === 0.75 && spd2.label === '0.75×' && spd2.pressed.join(',') === '0.75' &&
    hf1.state === true && hf1.stored === 'on' && hf1.cls && /Hands-free is on/.test(hf1.status || '') && /Turn hands-free off/.test(hf1.btn || '') && hf1.pressed === 'true' && hf2.state === false && hf2.stored === 'off' && !hf2.cls && /Hands-free is off/.test(hf2.status || '') &&
    th1.reason === 'high' && th1.pressed.join(',') === 'high' && /High/.test(th1.btn || '') && th2 === 'auto' &&
    inst1.hidden === false && inst2.prompted === true && inst2.hidden === true && inst2.toast === 'Installing Zivo…' && inst2.storedPrompt === false,
    JSON.stringify({ appear0, fsMd, readSm, readLg, readMd, vOff, vOn, spd1, spd2, hf1, hf2, th1, th2, inst0, inst1, inst2 }));

  // How I learn: style chips + rollback + goals CRUD + XSS
  await ev("document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=simple]').click()"); await sleep(300);
  await ev("document.querySelector('.style-chip[data-style-field=explanation_style][data-style-value=analogy]').click()"); await sleep(300);
  await ev("document.querySelector('.style-chip[data-style-field=tone][data-style-value=warm]').click()"); await sleep(300);
  await ev("document.querySelector('.style-chip[data-style-field=answer_length][data-style-value=brief]').click()"); await sleep(300);
  await ev("document.querySelector('.style-chip[data-style-field=diagram_style][data-style-value=cartoon]').click()"); await sleep(420);
  const prof1 = await ev("(async () => { const p = (await (await fetch('/api/profile')).json()).profile; return { rl: p.reading_level, es: p.explanation_style, tone: p.tone, len: p.answer_length, ds: p.diagram_style, note: document.getElementById('styleNote').textContent, status: document.getElementById('styleStatus').textContent, on: [...document.querySelectorAll('.style-chip.is-on')].map(b => b.dataset.styleField + '=' + b.dataset.styleValue) }; })()");
  await ev("window.__fails['/api/profile'] = { left: 1, status: 500, error: 'Style save failed QA' }; document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=standard]').click()"); await sleep(500);
  const styleFail = await ev("({ status: document.getElementById('styleStatus').textContent, err: /is-error/.test(document.getElementById('styleStatus').className), onSimple: document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=simple]').classList.contains('is-on'), onStandard: document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=standard]').classList.contains('is-on') })");
  await ev("document.querySelector('.style-chip[data-style-field=tone][data-style-value=\"\"]').click()"); await sleep(380);
  const toneDef = await ev("(async () => ({ tone: (await (await fetch('/api/profile')).json()).profile.tone, note: document.getElementById('styleNote').textContent }))()");
  await ev("document.getElementById('goalAddBtn').click()"); await sleep(240);
  const goalErr = await ev("({ text: document.getElementById('goalStatus').textContent, err: /is-error/.test(document.getElementById('goalStatus').className) })");
  const goalXssName = '<img src=x onerror="window.__xss=11"> QA goal';
  await ev("(() => { const n = document.getElementById('goalNameInput'); n.value = " + JSON.stringify(goalXssName) + "; n.dispatchEvent(new Event('input', { bubbles: true })); const d = document.getElementById('goalDescInput'); d.value = 'Bonding basics'; d.dispatchEvent(new Event('input', { bubbles: true })); const t = document.getElementById('goalDateInput'); t.value = '2027-03-01'; t.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('goalAddBtn').click(); })()");
  const goalAddOk = await waitFor("[...document.querySelectorAll('#goalList .goal-name')].some(g => /QA goal/.test(g.textContent)) && document.getElementById('goalNameInput').value === ''", 6000);
  await sleep(250);
  const goal1 = await ev("({ names: [...document.querySelectorAll('#goalList .goal-name')].map(g => g.textContent), metas: [...document.querySelectorAll('#goalList .goal-meta')].map(g => g.textContent), xss: window.__xss, imgs: document.querySelectorAll('#goalList img').length, status: document.getElementById('goalStatus').textContent })");
  await ev("[...document.querySelectorAll('#goalList .goal-row')].find(r => /QA goal/.test(r.textContent)).querySelector('.set-inline-actions .pg-btn').click()"); await sleep(240);
  const edit0 = await ev("({ open: !!document.getElementById('goalEditName'), name: (document.getElementById('goalEditName')||{}).value, desc: (document.getElementById('goalEditDesc')||{}).value, date: (document.getElementById('goalEditDate')||{}).value, focus: document.activeElement && document.activeElement.id })");
  await ev("(() => { const n = document.getElementById('goalEditName'); n.value = '   '; document.getElementById('goalEditSave').click(); })()"); await sleep(240);
  const editBlank = await ev("({ status: document.getElementById('goalStatus').textContent, err: /is-error/.test(document.getElementById('goalStatus').className), stillOpen: !!document.getElementById('goalEditName') })");
  await ev("(() => { const n = document.getElementById('goalEditName'); n.value = 'QA renamed goal'; n.dispatchEvent(new Event('input', { bubbles: true })); const d = document.getElementById('goalEditDesc'); d.value = 'Updated focus'; n.focus(); })()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  const editOk = await waitFor("[...document.querySelectorAll('#goalList .goal-name')].some(g => g.textContent === 'QA renamed goal') && !document.getElementById('goalEditName')", 6000);
  await sleep(250);
  const goal2 = await ev("({ names: [...document.querySelectorAll('#goalList .goal-name')].map(g => g.textContent), metas: [...document.querySelectorAll('#goalList .goal-meta')].map(g => g.textContent), status: document.getElementById('goalStatus').textContent })");
  await ev("[...document.querySelectorAll('#goalList .goal-row')].find(r => /QA renamed goal/.test(r.textContent)).querySelectorAll('.set-inline-actions .pg-btn')[1].click()"); await sleep(220);
  const delG0 = await ev("(() => { const row = [...document.querySelectorAll('#goalList .goal-row')].find(r => /QA renamed goal/.test(r.textContent)); const b = row.querySelectorAll('.set-inline-actions .pg-btn')[1]; return { text: b.textContent, id: b.id }; })()");
  await sleep(3200);
  const delGAuto = await ev("(() => { const row = [...document.querySelectorAll('#goalList .goal-row')].find(r => /QA renamed goal/.test(r.textContent)); return { exists: !!row, text: row ? row.querySelectorAll('.set-inline-actions .pg-btn')[1].textContent : '' }; })()");
  await ev("[...document.querySelectorAll('#goalList .goal-row')].find(r => /QA renamed goal/.test(r.textContent)).querySelectorAll('.set-inline-actions .pg-btn')[1].click()"); await sleep(180);
  await ev("[...document.querySelectorAll('#goalList .goal-row')].find(r => /QA renamed goal/.test(r.textContent)).querySelectorAll('.set-inline-actions .pg-btn')[1].click()");
  const delGOk = await waitFor("![...document.querySelectorAll('#goalList .goal-name')].some(g => /QA renamed goal/.test(g.textContent)) && /Goal space deleted/.test((document.getElementById('goalStatus')||{}).textContent || '')", 6000);
  await sleep(250);
  const goalsDb = JSON.parse(db("import json,history_db as h; print(json.dumps([g['name'] for g in h.list_goal_spaces()]))"));
  check('How I learn: style chips save reading level, explanation style, tone, answer length and diagram style to the profile and update the note; a failed save rolls back with an inline error; tone Default unselects; goal validation, XSS-safe add, inline edit (blank rejected, Enter saves), two-click delete with auto-cancel persist to PostgreSQL',
    prof1.rl === 'simple' && prof1.es === 'analogy' && prof1.tone === 'warm' && prof1.len === 'brief' && prof1.ds === 'cartoon' && prof1.on.length === 5 && /Simple|simple/.test(prof1.note) && /analogy first/i.test(prof1.note) && /warm/.test(prof1.note) && /brief/.test(prof1.note) && /cartoon/.test(prof1.note) && /Saved/.test(prof1.status || '') &&
    /Style save failed QA/.test(styleFail.status || '') && styleFail.err && styleFail.onSimple === true && styleFail.onStandard === false && toneDef.tone === '' && !/warm/i.test(toneDef.note) &&
    /Give the goal a short name first/.test(goalErr.text || '') && goalErr.err && goalAddOk && goal1.names.length === 2 && goal1.names.some(n => /<img src=x/.test(n)) && goal1.xss === undefined && goal1.imgs === 0 && goal1.metas.some(m => /Bonding basics/.test(m) && /Target 2027-03-01/.test(m)) && /Goal space created/.test(goal1.status || '') &&
    edit0.open && edit0.name === goalXssName && edit0.desc === 'Bonding basics' && edit0.date === '2027-03-01' && edit0.focus === 'goalEditName' && /Goal name cannot be empty/.test(editBlank.status || '') && editBlank.err && editBlank.stillOpen &&
    editOk && goal2.names.includes('QA renamed goal') && goal2.metas.some(m => /Updated focus/.test(m)) && /Goal space updated/.test(goal2.status || '') &&
    delG0.text === 'Delete?' && /goalDeleteConfirm/.test(delG0.id) && delGAuto.exists && delGAuto.text === 'Delete' && delGOk && goalsDb.length === 1 && goalsDb[0] === 'Biology final',
    JSON.stringify({ prof1, styleFail, toneDef, goalErr, goalAddOk, goal1, edit0, editBlank, editOk, goal2, delG0, delGAuto, delGOk, goalsDb }));

  // Your data & backups: backup, download, exports, clean, retention + prune
  await ev("document.getElementById('dataBackupBtn').click()");
  const bk1Ok = await waitFor("/Backup created:/.test((document.getElementById('dataPanelStatus')||{}).textContent || '') && document.querySelectorAll('#dataBackupList .backup-row').length === 1", 12000);
  await sleep(350);
  const bk1 = await ev("({ status: document.getElementById('dataPanelStatus').textContent, rows: document.querySelectorAll('#dataBackupList .backup-row').length, name: document.querySelector('#dataBackupList .backup-row').dataset.backupName, meta: (document.querySelector('#dataBackupList .backup-row .backup-meta')||{}).textContent, links: [...document.querySelectorAll('#dataBackupList .backup-row a')].map(a => a.getAttribute('href')), toast: (document.querySelector('.toast')||{}).textContent || '' })");
  const backupName = bk1.name;
  const backupBuf = Buffer.from(await (await fetch(APP + '/api/data/backups/' + encodeURIComponent(backupName))).arrayBuffer());
  fs.writeFileSync('/tmp/qa_restore_upload.zivo.tar.gz', backupBuf);
  const expJson = await (await fetch(APP + '/api/data/export?format=json')).json();
  const expMd = await (await fetch(APP + '/api/data/export?format=md')).text();
  const expInfo = await ev("({ jsonHref: document.getElementById('dataExportJson').getAttribute('href'), mdHref: document.getElementById('dataExportMd').getAttribute('href'), dlJson: document.getElementById('dataExportJson').download, dlMd: document.getElementById('dataExportMd').download })");
  await ev("document.getElementById('dataCleanBtn').click()");
  const cleanOk = await waitFor("/Cleaned temporary files/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 8000);
  await sleep(300);
  const clean = await ev("({ status: document.getElementById('dataPanelStatus').textContent, summary: document.getElementById('dataSummaryLine').textContent })");
  await ev("(() => { const s = document.getElementById('dataRetentionSelect'); s.value = '30'; s.dispatchEvent(new Event('change', { bubbles: true })); document.getElementById('dataRetentionSave').click(); })()");
  const ret30Ok = await waitFor("/older than 30 days/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 6000);
  await waitFor("!document.getElementById('dataBackupBtn').disabled && document.getElementById('dataPruneBtn') && !document.getElementById('dataPruneBtn').disabled", 6000);
  await sleep(250);
  const ret1 = await ev("(async () => ({ status: document.getElementById('dataPanelStatus').textContent, pruneDisabled: document.getElementById('dataPruneBtn').disabled, pruneTitle: document.getElementById('dataPruneBtn').title, db: (await (await fetch('/api/data/summary')).json()).retention.history_days }))()");
  await ev("document.getElementById('dataPruneBtn').click()"); await sleep(220);
  const pruneConfirm = await ev("({ text: document.querySelector('#dataPruneBtn span').textContent })");
  await ev("document.getElementById('dataPruneBtn').click()");
  const pruneOk = await waitFor("(document.getElementById('dataPanelStatus')||{}).textContent ? document.getElementById('dataPanelStatus').textContent.indexOf('Removed 1 old chat') >= 0 : false", 8000);
  await sleep(350);
  const prune = await ev("({ status: document.getElementById('dataPanelStatus').textContent, hasOld: !!document.querySelector('.history-item[data-id=\"old-chat\"]') })");
  const pruneDb = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'old': bool(conn.execute(\"SELECT 1 FROM chat_sessions WHERE id='old-chat'\").fetchone()), 'n': conn.execute('SELECT count(*) AS c FROM chat_sessions').fetchone()['c']}))"));
  await ev("(() => { const s = document.getElementById('dataRetentionSelect'); s.value = '0'; s.dispatchEvent(new Event('change', { bubbles: true })); document.getElementById('dataRetentionSave').click(); })()");
  const ret0Ok = await waitFor("/every chat is kept/.test((document.getElementById('dataPanelStatus')||{}).textContent || '') && document.getElementById('dataPruneBtn').disabled", 6000);
  check('Your data: creates and verifies a backup (gzip tar download), exports JSON/Markdown links work, residue clean succeeds without touching chats, retention 30 saves and Prune asks twice then removes the 60-day-old chat from PostgreSQL + history list, retention 0 disables Prune',
    bk1Ok && /Backup created: .*verified/.test(bk1.status || '') && bk1.rows === 1 && /^zivo-backup-.*\.zivo\.tar\.gz$/.test(backupName || '') && /KB|B/.test(bk1.meta || '') && bk1.links[0] === '/api/data/backups/' + encodeURIComponent(backupName) && /Backup created/.test(bk1.toast || '') &&
    backupBuf[0] === 0x1f && backupBuf[1] === 0x8b && backupBuf.length > 2000 && expJson.tables && expJson.tables.chat_sessions && expJson.tables.chat_sessions.length === 5 && expMd.indexOf('# Zivo data export') === 0 && /Asha/.test(expMd) && /Biology final/.test(expMd) && /btn-scores\.csv/.test(expMd) && expInfo.jsonHref === '/api/data/export?format=json' && /format=md/.test(expInfo.mdHref) && expInfo.dlJson === 'zivo-data.json' && expInfo.dlMd === 'zivo-data.md' &&
    cleanOk && /Cleaned temporary files/.test(clean.status || '') && /chats|messages/.test(clean.summary || '') &&
    ret30Ok && ret1.db === 30 && ret1.pruneDisabled === false && /selected window/.test(ret1.pruneTitle || '') && pruneConfirm.text === 'Prune now?' && pruneOk && /Removed 1 old chat/.test(prune.status || '') && !prune.hasOld && pruneDb.old === false && pruneDb.n === 4 && ret0Ok,
    JSON.stringify({ bk1Ok, bk1, backupLen: backupBuf.length, expTables: expJson.tables && Object.keys(expJson.tables).length, expMdLen: expMd.length, expInfo, cleanOk, clean, ret30Ok, ret1, pruneConfirm, pruneOk, prune, pruneDb, ret0Ok }));

  // Merge restore
  await ev("(async () => { await window.__origF('/api/documents/" + seed.doc4 + "', { method: 'DELETE' }); await window.__origF('/api/sessions/btn-4', { method: 'DELETE' }); return true; })()");
  db("import history_db as h; h.save_turn('extra-chat', 'Extra chat after backup', 'Only in current data.')");
  await ev("document.getElementById('dataRescanBtn').click()");
  await waitFor("!document.getElementById('dataBackupBtn').disabled && document.querySelectorAll('#dataBackupList .backup-row').length === 1", 7000); await sleep(450);
  const beforeMerge = JSON.parse(db("import json,history_db as h; print(json.dumps({'sessions': [r['id'] for r in h.list_sessions(limit=50)], 'docs': h.list_documents(limit=50)['total']}))"));
  await ev("(() => { const row = document.querySelector('#dataBackupList .backup-row'); const b = [...row.querySelectorAll('.backup-actions .pg-btn')].find(x => x.textContent === 'Merge'); b.click(); })()");
  const mergeConfirmOk = await waitFor("!!document.getElementById('dataRestoreConfirm') && !!document.getElementById('dataRestoreConfirmBtn')", 5000);
  await sleep(200);
  const mergeConfirm = await ev("({ text: document.getElementById('dataRestoreConfirm').textContent, btn: document.querySelector('#dataRestoreConfirmBtn span').textContent, cancel: !!document.getElementById('dataRestoreCancelBtn') })");
  await ev("document.getElementById('dataRestoreConfirmBtn').click()");
  const mergeDoneOk = await waitFor("/Backup restored \\(merged\\)/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 15000);
  await sleep(550);
  const mergeRes = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), rows: document.querySelectorAll('#dataBackupList .backup-row').length, summary: document.getElementById('dataSummaryLine').textContent, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  const afterMerge = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'sessions': sorted([r['id'] for r in conn.execute('SELECT id FROM chat_sessions').fetchall()]), 'docs': h.list_documents(limit=50)['total'], 'btn1_goal': conn.execute(\"SELECT goal_space_id FROM chat_sessions WHERE id='btn-1'\").fetchone()['goal_space_id']}))"));
  check('Merge restore from the listed backup: shows the merge confirmation, restores missing chat btn-4 and deleted document, keeps extra-chat and existing rows (idempotent, FK-safe), reports the merged status + safety snapshot',
    mergeConfirmOk && /Merge adds rows/.test(mergeConfirm.text || '') && mergeConfirm.btn === 'Restore merged' && mergeConfirm.cancel &&
    beforeMerge.sessions.includes('extra-chat') && !beforeMerge.sessions.includes('btn-4') && beforeMerge.docs === 3 && mergeDoneOk && !mergeRes.err && /Local data reloaded/.test(mergeRes.status || '') &&
    afterMerge.sessions.includes('btn-4') && afterMerge.sessions.includes('extra-chat') && afterMerge.sessions.includes('old-chat') && afterMerge.sessions.length === 6 && afterMerge.docs === 4 && afterMerge.btn1_goal === seed.goal && /Backup restored/.test(mergeRes.toast || '') && mergeRes.rows >= 1,
    JSON.stringify({ beforeMerge, mergeConfirmOk, mergeConfirm, mergeDoneOk, mergeRes, afterMerge }));

  // Replace restore
  await ev("(() => { const row = [...document.querySelectorAll('#dataBackupList .backup-row')].find(r => r.dataset.backupName === " + JSON.stringify(backupName) + "); const b = [...row.querySelectorAll('.backup-actions .pg-btn')].find(x => x.textContent === 'Replace all'); b.click(); })()");
  const replacePanelOk = await waitFor("!!document.getElementById('dataRestoreConfirmInput') && !!document.getElementById('dataRestoreConfirmBtn')", 5000);
  await sleep(200);
  const rep0 = await ev("({ text: document.getElementById('dataRestoreConfirm').textContent, disabled: document.getElementById('dataRestoreConfirmBtn').disabled, btn: document.querySelector('#dataRestoreConfirmBtn span').textContent, input: !!document.getElementById('dataRestoreConfirmInput') })");
  await ev("(() => { const i = document.getElementById('dataRestoreConfirmInput'); i.value = 'restore'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const rep1 = await ev("document.getElementById('dataRestoreConfirmBtn').disabled");
  await ev("(() => { const i = document.getElementById('dataRestoreConfirmInput'); i.value = 'RESTORE'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const rep2 = await ev("document.getElementById('dataRestoreConfirmBtn').disabled");
  await ev("document.getElementById('dataRestoreConfirmBtn').click()");
  const replaceDoneOk = await waitFor("/Backup restored \\(replaced\\)/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 15000);
  await sleep(550);
  const replaceRes = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), rows: document.querySelectorAll('#dataBackupList .backup-row').length, names: [...document.querySelectorAll('#dataBackupList .backup-row')].map(r => r.dataset.backupName), summary: document.getElementById('dataSummaryLine').textContent, styleNote: document.getElementById('styleNote').textContent })");
  const afterReplace = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'sessions': sorted([r['id'] for r in conn.execute('SELECT id FROM chat_sessions').fetchall()]), 'docs': h.list_documents(limit=50)['total'], 'btn1_goal': conn.execute(\"SELECT goal_space_id FROM chat_sessions WHERE id='btn-1'\").fetchone()['goal_space_id'], 'profile': h.get_learner_profile().get('name'), 'retention': h.get_retention()['history_days'], 'goals': [g['name'] for g in h.list_goal_spaces()], 'rl': h.get_learner_profile().get('reading_level', '')}))"));
  check('Replace restore from backup #1: requires exact typed RESTORE, restores chats linked to goal spaces (FK order fixed), removes extra-chat, keeps profile/goal/style data and resets retention to the backed-up 0, saving a safety snapshot and clearing the TTS cache',
    replacePanelOk && /Replace erases your current data/.test(rep0.text || '') && /Type RESTORE/.test(rep0.text || '') && rep0.disabled === true && rep0.input && rep0.btn === 'Restore backup (replace all)' && rep1 === true && rep2 === false &&
    replaceDoneOk && !replaceRes.err && /safety snapshot/.test(replaceRes.status || '') && replaceRes.rows >= 2 && replaceRes.names.includes(backupName) &&
    afterReplace.sessions.length === 5 && !afterReplace.sessions.includes('extra-chat') && afterReplace.sessions.includes('old-chat') && afterReplace.docs === 4 && afterReplace.btn1_goal === seed.goal && afterReplace.profile === 'Asha' && afterReplace.retention === 0 && afterReplace.goals.join(',') === 'Biology final' && afterReplace.rl === 'simple' && replaceRes.styleNote.length > 10,
    JSON.stringify({ replacePanelOk, rep0, rep1, rep2, replaceDoneOk, replaceRes: Object.assign({}, replaceRes, { names: replaceRes.names && replaceRes.names.slice(0, 3) }), afterReplace }));

  // Restore from file
  db("import history_db as h; h.save_turn('extra-file-chat', 'Added before file restore', 'Should disappear after restore from backup #1.')");
  async function setFile(path) {
    const root = (await send('DOM.getDocument', { depth: 1 })).root.nodeId;
    const q = await send('DOM.querySelector', { nodeId: root, selector: '#dataRestoreFile' });
    if (!q || !q.nodeId) throw new Error('dataRestoreFile not found');
    await send('DOM.setFileInputFiles', { nodeId: q.nodeId, files: [path] });
    await sleep(180);
  }
  await setFile('/tmp/qa_restore_upload.zivo.tar.gz');
  await ev("(() => { const m = document.getElementById('dataRestoreFileMode'); m.value = 'replace'; m.dispatchEvent(new Event('change', { bubbles: true })); })()"); await sleep(180);
  const fileMode = await ev("({ confirmHidden: document.getElementById('dataRestoreFileConfirm').hidden, focus: document.activeElement && document.activeElement.id })");
  await ev("document.getElementById('dataRestoreFileBtn').click()"); await sleep(260);
  const fileNoConfirm = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), disabled: document.getElementById('dataRestoreFileBtn').disabled })");
  await ev("(() => { const i = document.getElementById('dataRestoreFileConfirm'); i.value = 'NOPE'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('dataRestoreFileBtn').click(); })()"); await sleep(260);
  const fileBadConfirm = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className) })");
  await ev("(() => { const i = document.getElementById('dataRestoreFileConfirm'); i.value = 'RESTORE'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('dataRestoreFileBtn').click(); })()");
  const fileDoneOk = await waitFor("/Backup restored from qa_restore_upload\\.zivo\\.tar\\.gz/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 15000);
  await sleep(600);
  const fileRes = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), btnDisabled: document.getElementById('dataRestoreFileBtn').disabled, summary: document.getElementById('dataSummaryLine').textContent })");
  const afterFile = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'sessions': sorted([r['id'] for r in conn.execute('SELECT id FROM chat_sessions').fetchall()]), 'docs': h.list_documents(limit=50)['total'], 'btn1_goal': conn.execute(\"SELECT goal_space_id FROM chat_sessions WHERE id='btn-1'\").fetchone()['goal_space_id']}))"));
  fs.writeFileSync('/tmp/qa_corrupt.zivo.tar.gz', 'this is definitely not a gzip backup archive');
  await setFile('/tmp/qa_corrupt.zivo.tar.gz');
  await ev("(() => { const m = document.getElementById('dataRestoreFileMode'); m.value = 'merge'; m.dispatchEvent(new Event('change', { bubbles: true })); })()"); await sleep(180);
  const fileMergeMode = await ev("document.getElementById('dataRestoreFileConfirm').hidden");
  await ev("document.getElementById('dataRestoreFileBtn').click()");
  const corruptOk = await waitFor("(document.getElementById('dataPanelStatus')||{}).textContent && /is-error/.test((document.getElementById('dataPanelStatus')||{}).className || '')", 8000);
  await sleep(300);
  const corrupt = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), btnDisabled: document.getElementById('dataRestoreFileBtn').disabled, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  const afterCorrupt = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'n': conn.execute('SELECT count(*) AS c FROM chat_sessions').fetchone()['c'], 'docs': h.list_documents(limit=50)['total']}))"));
  check('Restore from a file: choosing Replace reveals a typed RESTORE input; missing/wrong confirmation is rejected; the valid backup file restores with replace (extra-file-chat gone, goal-linked btn-1 intact, status names the file); a corrupt archive is rejected with an error, re-enables the button and leaves data untouched',
    fileMode.confirmHidden === false && /Type RESTORE to replace all current data/.test(fileNoConfirm.status || '') && fileNoConfirm.err && !fileNoConfirm.disabled && /Type RESTORE to replace all current data/.test(fileBadConfirm.status || '') && fileBadConfirm.err &&
    fileDoneOk && !fileRes.err && /Local data reloaded/.test(fileRes.status || '') && !fileRes.btnDisabled && afterFile.sessions.length === 5 && !afterFile.sessions.includes('extra-file-chat') && afterFile.docs === 4 && afterFile.btn1_goal === seed.goal &&
    fileMergeMode && corruptOk && corrupt.err && /not a valid Zivo backup|corrupt|gzip|readable|invalid/i.test(corrupt.status || '') && !corrupt.btnDisabled && afterCorrupt.n === 5 && afterCorrupt.docs === 4,
    JSON.stringify({ fileMode, fileNoConfirm, fileBadConfirm, fileDoneOk, fileRes, afterFile, fileMergeMode, corruptOk, corrupt, afterCorrupt }));

  // Delete all chats
  await ev("(() => { const i = document.getElementById('dataDeleteChatsConfirm'); i.value = 'delete all chats'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const dc0 = await ev("document.getElementById('dataDeleteChatsBtn').disabled");
  await ev("(() => { const i = document.getElementById('dataDeleteChatsConfirm'); i.value = 'DELETE ALL CHATS'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const dc1 = await ev("document.getElementById('dataDeleteChatsBtn').disabled");
  await ev("document.getElementById('dataDeleteChatsBtn').click()");
  const delChatsOk = await waitFor("/All chats deleted/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 10000);
  await sleep(500);
  const delChats = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), input: document.getElementById('dataDeleteChatsConfirm').value, summary: document.getElementById('dataSummaryLine').textContent, historyEmpty: /No conversations yet/.test(document.getElementById('historyList').textContent), goals: document.querySelectorAll('#goalList .goal-row').length, backups: document.querySelectorAll('#dataBackupList .backup-row').length })");
  const afterChats = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'sessions': conn.execute('SELECT count(*) AS c FROM chat_sessions').fetchone()['c'], 'docs': h.list_documents(limit=50)['total'], 'profile': h.get_learner_profile().get('name'), 'goals': len(h.list_goal_spaces()), 'review_items': conn.execute('SELECT count(*) AS c FROM review_items').fetchone()['c'], 'bank': conn.execute('SELECT count(*) AS c FROM question_bank').fetchone()['c'], 'packs': conn.execute('SELECT count(*) AS c FROM quiz_packs').fetchone()['c'], 'exams': conn.execute('SELECT count(*) AS c FROM exam_sessions').fetchone()['c'], 'plan': conn.execute('SELECT count(*) AS c FROM study_plan_items').fetchone()['c'], 'feeds': conn.execute('SELECT count(*) AS c FROM lms_feeds').fetchone()['c']}))"));
  check('Delete all chats: exact typed confirmation required; removes chats, review items, bank, packs, exams, plan and LMS feeds while keeping documents, profile, goal spaces and backups',
    dc0 === true && dc1 === false && delChatsOk && !delChats.err && /documents were kept|Profile, goal spaces and documents were kept/.test(delChats.status || '') && delChats.input === '' && delChats.historyEmpty && delChats.goals === 1 && delChats.backups >= 3 &&
    afterChats.sessions === 0 && afterChats.docs === 4 && afterChats.profile === 'Asha' && afterChats.goals === 1 && afterChats.review_items === 0 && afterChats.bank === 0 && afterChats.packs === 0 && afterChats.exams === 0 && afterChats.plan === 0 && afterChats.feeds === 0,
    JSON.stringify({ dc0, dc1, delChatsOk, delChats, afterChats }));

  // Delete everything
  await ev("(() => { const i = document.getElementById('dataDeleteAllConfirm'); i.value = 'delete everything'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const da0 = await ev("document.getElementById('dataDeleteAllBtn').disabled");
  await ev("(() => { const i = document.getElementById('dataDeleteAllConfirm'); i.value = 'DELETE EVERYTHING'; i.dispatchEvent(new Event('input', { bubbles: true })); })()"); await sleep(160);
  const da1 = await ev("document.getElementById('dataDeleteAllBtn').disabled");
  await ev("document.getElementById('dataDeleteAllBtn').click()");
  const delAllOk = await waitFor("/Everything (in this workspace|local) was deleted/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 10000);
  await sleep(550);
  const delAll = await ev("({ status: document.getElementById('dataPanelStatus').textContent, err: /is-error/.test(document.getElementById('dataPanelStatus').className), summary: document.getElementById('dataSummaryLine').textContent, goalsText: document.getElementById('goalList').textContent, goals: document.querySelectorAll('#goalList .goal-row').length, backups: document.querySelectorAll('#dataBackupList .backup-row').length, styleNote: document.getElementById('styleNote').textContent, profileName: document.getElementById('setProfileName').value, xss: window.__xss })");
  const afterAll = JSON.parse(db("import json,history_db as h\nwith h._connect() as conn:\n    print(json.dumps({'sessions': conn.execute('SELECT count(*) AS c FROM chat_sessions').fetchone()['c'], 'docs': h.list_documents(limit=50)['total'], 'profile': h.get_learner_profile().get('name'), 'goals': len(h.list_goal_spaces()), 'memories': len(h.list_learner_memories()), 'collections': len(h.list_document_collections()), 'review_items': conn.execute('SELECT count(*) AS c FROM review_items').fetchone()['c']}))"));
  const backupsOnDisk = fs.readdirSync('/tmp/zivo_smoke_backups').filter(f => f.endsWith('.zivo.tar.gz')).length;
  check('Delete everything: exact typed confirmation required; wipes chats, documents, collections, goals, profile, memories and review history; resets the How I learn note/profile form; keeps backup archives on disk and listed; clears pending UI state',
    da0 === true && da1 === false && delAllOk && !delAll.err && /Saved backup archives are untouched/.test(delAll.status || '') && delAll.goals === 0 && /No goal spaces yet/.test(delAll.goalsText || '') && delAll.backups >= 3 && delAll.profileName === '' &&
    /default style/i.test(delAll.styleNote || '') && /No chats|0 chats/.test(delAll.summary || '') && delAll.xss === undefined &&
    afterAll.sessions === 0 && afterAll.docs === 0 && afterAll.profile === '' && afterAll.goals === 0 && afterAll.memories === 0 && afterAll.collections === 0 && afterAll.review_items === 0 && backupsOnDisk >= 3,
    JSON.stringify({ da0, da1, delAllOk, delAll, afterAll, backupsOnDisk }));

  // Quick actions after reset
  await sleep(450);
  await ev("(() => { const card = [...document.querySelectorAll('#pageSettings .pg-card')].find(c => /Quick actions/.test(c.textContent)); const b = [...card.querySelectorAll('.pg-btn')].find(x => /Command palette/.test(x.textContent)); b.click(); return true; })()");
  const qaPal = await waitFor("!document.getElementById('commandPalette').hidden", 4000);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(280);
  const qaPalClosed = await ev("({ hidden: document.getElementById('commandPalette').hidden, page: document.body.dataset.page })");
  await ev("(() => { const card = [...document.querySelectorAll('#pageSettings .pg-card')].find(c => /Quick actions/.test(c.textContent)); [...card.querySelectorAll('.pg-btn')].find(x => /Keyboard shortcuts/.test(x.textContent)).click(); return true; })()");
  const qaShort = await waitFor("document.body.dataset.page === 'shortcuts'", 4000); await sleep(300);
  const shortInfo = await ev("({ rows: document.querySelectorAll('#pageShortcuts .sc-row').length, text: document.getElementById('pageShortcuts').textContent })");
  await ev("document.querySelector('.side-nav-item[data-page-link=\"settings\"]').click()");
  await waitFor("document.body.dataset.page === 'settings' && !!document.getElementById('setInstallBtn')", 7000); await sleep(350);
  await ev("(() => { const card = [...document.querySelectorAll('#pageSettings .pg-card')].find(c => /Quick actions/.test(c.textContent)); [...card.querySelectorAll('.pg-btn')].find(x => /Focus message box/.test(x.textContent)).click(); return true; })()");
  const qaFocus = await waitFor("document.body.dataset.page === 'tutor' && document.activeElement && document.activeElement.id === 'input'", 5000);
  await shot('settings-after-reset');
  check('Settings Quick actions: Command palette opens from Settings and Escape closes it in place; Keyboard shortcuts opens the shortcuts page (all groups and 27 rows incl. Sources, Practice hub, Hands-free); Focus message box returns to Tutor with the composer focused',
    qaPal && qaPalClosed.hidden && qaPalClosed.page === 'settings' && qaShort && shortInfo.rows === 27 && /Sources/.test(shortInfo.text) && /Practice hub/.test(shortInfo.text) && /Quiet mode/.test(shortInfo.text) && shortInfo.text.length > 500 && qaFocus,
    JSON.stringify({ qaPal, qaPalClosed, qaShort, shortInfo: { rows: shortInfo.rows, len: shortInfo.text.length }, qaFocus }));

  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|status of 500/i.test(e));
  check('No uncaught exceptions or unexpected console errors across the Progress + Settings + data button pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nSETTINGS BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('SETTINGS QA FATAL', e && e.stack || e); process.exit(2); });
