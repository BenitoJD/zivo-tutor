#!/usr/bin/env node
/* Number memory QA: page shell, peg table edit/reset, set CRUD, encode/decode, stories, weave polling, drills,
   review seeding, dark 390 px layouts and zero console errors. */
const path = require('path');
const cp = require('child_process');
const { connect, sleep } = require('./qa_lib.js');

const ROOT = __dirname;
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
function seedDb(script) {
  return cp.execFileSync(path.join(ROOT, '.venv/bin/python'), ['-c', script], {
    cwd: ROOT,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }),
    encoding: 'utf8'
  }).trim();
}
const CLEAN_SQL = [
  "import history_db",
  "history_db.init_db()",
  "with history_db._connect() as c:",
  "    c.execute('TRUNCATE TABLE mnemonic_sets, mnemonic_stories, review_items, review_attempts RESTART IDENTITY CASCADE')"
].join("\n");

async function main() {
  seedDb(CLEAN_SQL);
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_numbers_qa' });
  const { ev } = c;
  await c.load('light');
  await ev("navigatePage('numbers')");
  const booted = await c.waitFor("document.body.dataset.page === 'numbers' && window.ZivoNumbers && ZivoNumbers.state().loaded && document.querySelectorAll('.nm-peg-cell').length === 100", 12000);
  check('Number memory page opens from navigation and loads 100 pegs', booted);
  await sleep(250);

  const shell = await ev("(() => { const st = ZivoNumbers.state(); const cell = document.querySelector('.nm-peg-cell[data-slot=\"48\"]'); return { navActive: !!document.querySelector('.side-nav-item[data-page-link=\"numbers\"].is-active'), tabs: document.querySelectorAll('.nm-tab').length, cheat: document.querySelectorAll('.nm-cheat-chip').length, cells: document.querySelectorAll('.nm-peg-cell').length, search: !!document.getElementById('nmPegSearch'), setSelect: !!document.getElementById('nmSetSelect'), sets: st.sets.length, slot48: cell ? cell.textContent : '', storyCount: st.stories.length, docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('shell has tabs, secret-code strip, 100 peg cells, set selector and 48 = david gutta (DG)', shell.navActive && shell.tabs === 3 && shell.cheat === 10 && shell.cells === 100 && shell.search && shell.setSelect && shell.sets === 1 && /48/.test(shell.slot48) && /DG/.test(shell.slot48) && /david gutta/i.test(shell.slot48) && /Disk jockey/i.test(shell.slot48) && shell.storyCount === 0 && shell.docW <= shell.vw + 1, JSON.stringify(shell));
  await c.shot('numbers_pegs_light');

  // Search filters the grid without a full rerender.
  await ev("(() => { const inp = document.getElementById('nmPegSearch'); inp.value = '48'; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(150);
  const filtered = await ev("(() => ({ count: document.querySelectorAll('.nm-peg-cell').length, has48: !!document.querySelector('.nm-peg-cell[data-slot=\"48\"]'), text: document.getElementById('nmPegCount').textContent }))()");
  check('search filters the peg grid and updates the count', filtered.count >= 1 && filtered.count < 100 && filtered.has48 && /of 100/.test(filtered.text), JSON.stringify(filtered));
  await ev("(() => { const inp = document.getElementById('nmPegSearch'); inp.value = ''; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(120);

  // Edit peg 48, check API persistence, then reset restores the default table.
  await ev("document.querySelector('.nm-peg-cell[data-slot=\"48\"]').click()");
  const editorOpen = await c.waitFor("!!document.getElementById('nmPegCharacter')", 2000);
  await ev("(() => { const ch = document.getElementById('nmPegCharacter'); ch.value = 'QA Jockey'; ch.dispatchEvent(new Event('input', { bubbles: true })); const ac = document.getElementById('nmPegAction'); ac.value = 'spinning records'; ac.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmSavePegBtn').click()");
  const pegSaved = await c.waitFor("ZivoNumbers.state().editingSlot === null && ZivoNumbers.state().pegs.some(p => p.slot === '48' && p.character === 'QA Jockey')", 5000);
  const apiPeg = await ev("fetch('/api/mnemonics/pegs', { cache: 'no-store' }).then(r => r.json()).then(d => d.pegs.find(p => p.slot === '48'))");
  check('editing a peg saves through PATCH and persists to Postgres', pegSaved && apiPeg.character === 'QA Jockey' && apiPeg.action === 'spinning records', JSON.stringify(apiPeg));
  await ev("document.getElementById('nmTabEncode').click()");
  await ev("document.getElementById('nmTabPegs').click()");
  await ev("document.getElementById('nmResetSetBtn').click()");
  await c.waitFor("!!document.getElementById('nmConfirmResetBtn')", 2000);
  await ev("document.getElementById('nmConfirmResetBtn').click()");
  const pegReset = await c.waitFor("ZivoNumbers.state().pegs.some(p => p.slot === '48' && p.character === 'david gutta')", 5000);
  check('reset set restores the default 00-99 table', pegReset);

  // New set, switch, then delete it.
  await ev("document.getElementById('nmNewSetBtn').click()");
  await c.waitFor("!!document.getElementById('nmNewSetName')", 2000);
  await ev("(() => { const inp = document.getElementById('nmNewSetName'); inp.value = 'QA set'; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmCreateSetBtn').click()");
  const createdSet = await c.waitFor("ZivoNumbers.state().sets.length === 2 && ZivoNumbers.state().sets.some(s => s.name === 'QA set') && document.getElementById('nmSetSelect').options.length === 2", 5000);
  check('new peg set copies the default table and becomes selectable', createdSet, String(await ev("ZivoNumbers.state().setId")));
  await ev("document.getElementById('nmDeleteSetBtn').click()");
  await c.waitFor("!!document.getElementById('nmConfirmDeleteBtn')", 2000);
  await ev("document.getElementById('nmConfirmDeleteBtn').click()");
  const deletedSet = await c.waitFor("ZivoNumbers.state().sets.length === 1 && ZivoNumbers.state().pegs.length === 100", 5000);
  check('custom peg set deletes with two-step confirmation and returns to default', deletedSet);

  // Encode 480129 (chunk size 4 -> 2 scenes), then chunk size 2 -> 3 scenes.
  await ev("document.getElementById('nmTabEncode').click()");
  await c.waitFor("!!document.getElementById('nmNumberInput')", 2000);
  await ev("(() => { const inp = document.getElementById('nmNumberInput'); inp.value = '480129'; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmEncodeBtn').click()");
  const encoded = await c.waitFor("ZivoNumbers.state().encode.result && document.querySelectorAll('.nm-chunks .nm-chunk-card').length === 2", 6000);
  const encText = await ev("(() => ({ cards: document.querySelectorAll('.nm-chunks .nm-chunk-card').length, firstDigits: document.querySelector('.nm-chunk-digits').textContent, story: document.querySelector('.nm-story-text').textContent, buttons: ['nmCopyStoryBtn','nmPlayStoryBtn','nmSaveStoryBtn','nmSaveAndStudyBtn','nmDecodeBtn'].every(id => !!document.getElementById(id)) }))()");
  check('encode shows chunks, pegs and a story for 480129', encoded && encText.cards === 2 && encText.firstDigits === '4801' && /david gutta/i.test(encText.story) && encText.buttons, JSON.stringify(encText));
  await c.shot('numbers_encode_light');

  // Decode characters back to digits.
  await ev("(() => { const ta = document.getElementById('nmDecodeText'); ta.value = 'david gutta, Orphan Annie'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmDecodeBtn').click()");
  const decoded = await c.waitFor("ZivoNumbers.state().decode.result && document.querySelector('.nm-decode-digits') && document.querySelector('.nm-decode-digits').textContent === '4801'", 5000);
  check('decode panel turns character names back into digits 4801', decoded);

  // Save story and add its chunks to review.
  await ev("document.getElementById('nmSaveStoryBtn').click()");
  const storySaved = await c.waitFor("ZivoNumbers.state().encode.savedStoryId && ZivoNumbers.state().stories.length === 1 && !!document.getElementById('nmPracticeStoryBtn')", 6000);
  const savedMeta = await ev("(() => { const st = ZivoNumbers.state(); return { id: st.encode.savedStoryId, title: st.encode.savedTitle, stories: st.stories.length, status: st.encode.status }; })()");
  check('Save story creates a saved story and updates the library', storySaved && savedMeta.stories === 1 && savedMeta.id > 0, JSON.stringify(savedMeta));

  await ev("document.getElementById('nmPracticeStoryBtn').click()");
  const studied = await c.waitFor("ZivoNumbers.state().storyStatus && /review|Added/i.test(ZivoNumbers.state().storyStatus)", 6000);
  const reviewCount = await ev("fetch('/api/review?kind=mnemonic&mode=all&limit=100', { cache: 'no-store' }).then(r => r.json()).then(d => (d.items || []).length)");
  check('Practice this seeds one mnemonic review card per chunk', studied && reviewCount === 2, 'cards=' + reviewCount);

  // Open saved story back from the library.
  await ev("document.querySelector('[id^=\"nmOpenStory\"]').click()");
  const opened = await c.waitFor("ZivoNumbers.state().encode.savedStoryId > 0 && ZivoNumbers.state().encode.result && ZivoNumbers.state().encode.result.number === '480129'", 5000);
  check('saved story opens back into the encoder', opened);

  // Mock AI story weave: force capability on, stub weave + job polling.
  await ev("(() => { window.__nmOrigFetch = window.fetch.bind(window); window.__nmWeavePayloads = []; window.fetch = function (url, opts) { const u = String(url || ''); if (u.indexOf('/weave') !== -1) { window.__nmWeavePayloads.push(u); return Promise.resolve(new Response(JSON.stringify({ ok: true, job_id: 'job_mn_1', status: 'pending' }), { status: 202, headers: { 'Content-Type': 'application/json' } })); } if (u.indexOf('/api/jobs/job_mn_1') === 0) { return Promise.resolve(new Response(JSON.stringify({ ok: true, job: { id: 'job_mn_1', status: 'ready', result: { ok: true, story: { id: ZivoNumbers.state().encode.savedStoryId, number: '480129', title: 'Polished number story', story: 'Picture QA Jockey spinning records with Orphan Annie playing with doll. Then ben Franklin flies a kite.', source: 'ai', chunk_size: 4, chunks: ZivoNumbers.state().encode.result.chunks, chunk_count: 2 } } } }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return window.__nmOrigFetch(url, opts); }; ZivoNumbers.state().capabilities.ai_weave_available = true; ZivoNumbers.renderPage(); })()");
  await ev("document.getElementById('nmWeaveStoryBtn').click()");
  const woven = await c.waitFor("ZivoNumbers.state().encode.weaving === false && /polished/i.test(ZivoNumbers.state().encode.status || '') && /QA Jockey spinning records/.test(document.querySelector('.nm-story-text') ? document.querySelector('.nm-story-text').textContent : '')", 8000);
  const weaveInfo = await ev("({ payloads: window.__nmWeavePayloads, title: ZivoNumbers.state().encode.savedTitle, source: ZivoNumbers.state().encode.savedSource })");
  check('Polish with Zivo queues a weave job, polls it and updates the story', woven && weaveInfo.payloads.length === 1 && weaveInfo.source === 'ai' && weaveInfo.title === 'Polished number story', JSON.stringify(weaveInfo));
  await ev("window.fetch = window.__nmOrigFetch;");

  // Story edit PATCH then delete story with two-step confirm.
  await ev("document.getElementById('nmEditStoryBtn').click()");
  await c.waitFor("!!document.getElementById('nmEditStoryTitle')", 2000);
  await ev("(() => { const t = document.getElementById('nmEditStoryTitle'); t.value = 'Edited number story'; t.dispatchEvent(new Event('input', { bubbles: true })); const s = document.getElementById('nmEditStoryText'); s.value = 'Picture QA Jockey spinning records with Orphan Annie playing with doll and ben Franklin flying a kite.'; s.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmSaveStoryEditBtn').click()");
  const editSaved = await c.waitFor("ZivoNumbers.state().encode.savedTitle === 'Edited number story' && ZivoNumbers.state().encode.editing === false", 6000);
  check('editing the saved story title and text persists', editSaved);
  await ev("document.querySelector('[id^=\"nmDeleteStory\"]').click()");
  await sleep(120);
  await ev("document.querySelector('[id^=\"nmDeleteStory\"]').click()");
  const storyDeleted = await c.waitFor("ZivoNumbers.state().stories.length === 0 && ZivoNumbers.state().encode.result === null", 5000);
  const reviewAfterDelete = await ev("fetch('/api/review?kind=mnemonic&mode=all&limit=100', { cache: 'no-store' }).then(r => r.json()).then(d => (d.items || []).length)");
  check('deleting a saved story removes it and its review cards', storyDeleted && reviewAfterDelete === 0, 'cards=' + reviewAfterDelete);

  // Practice tab drills.
  await ev("document.getElementById('nmTabPractice').click()");
  await c.waitFor("!!document.getElementById('nmStartDrillBtn')", 2000);
  await ev("document.querySelector('.nm-mode-btn[data-drill-mode=\"digit_to_peg\"]').click()");
  await ev("document.getElementById('nmStartDrillBtn').click()");
  await c.waitFor("!!document.getElementById('nmDrillAnswer')", 2000);
  await ev("(() => { const cur = ZivoNumbers.state().drill.current; const inp = document.getElementById('nmDrillAnswer'); inp.value = cur.expectedInitials; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmCheckDrillBtn').click()");
  const drillOk = await c.waitFor("ZivoNumbers.state().drill.feedback && ZivoNumbers.state().drill.feedback.ok === true && ZivoNumbers.state().drill.total === 1", 2000);
  await ev("document.getElementById('nmNextDrillBtn').click()");
  await sleep(120);
  await ev("document.querySelector('.nm-mode-btn[data-drill-mode=\"digit_to_letter\"]').click()");
  await ev("document.getElementById('nmStartDrillBtn').click()");
  await c.waitFor("!!document.getElementById('nmDrillAnswer')", 2000);
  await ev("(() => { const cur = ZivoNumbers.state().drill.current; const inp = document.getElementById('nmDrillAnswer'); inp.value = cur.expected; inp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nmCheckDrillBtn').click()");
  const drillLetter = await c.waitFor("ZivoNumbers.state().drill.feedback && ZivoNumbers.state().drill.feedback.ok === true && ZivoNumbers.state().drill.total === 2", 2000);
  check('practice drills accept correct answers for number -> peg and digit -> letter', drillOk && drillLetter);

  // Seed pegs into spaced review.
  await ev("document.querySelector('.nm-seg-btn[data-seed-direction=\"forward\"]').click()");
  await ev("document.getElementById('nmSeedPegsBtn').click()");
  const seeded = await c.waitFor("ZivoNumbers.state().seedBusy === false && /Added 100 peg cards/i.test(ZivoNumbers.state().seedStatus || '')", 8000);
  const seededCount = await ev("fetch('/api/review?kind=mnemonic&mode=all&limit=100', { cache: 'no-store' }).then(r => r.json()).then(d => (d.items || []).length)");
  const statsText = await ev("document.getElementById('nmReviewStats').textContent");
  check('Add peg cards to Review seeds 100 forward cards and updates stats', seeded && seededCount === 100 && /100/.test(statsText), 'cards=' + seededCount + ' stats=' + statsText);
  await c.shot('numbers_practice_light');

  // Mobile 390 dark layout across all tabs.
  await c.viewport(390, 844, true, 2);
  await ev("document.documentElement.setAttribute('data-theme', 'dark')");
  await ev("document.getElementById('nmTabPegs').click()");
  const mobileReady = await c.waitFor("document.querySelectorAll('.nm-peg-cell').length === 100", 4000);
  await sleep(150);
  const mobilePegs = await ev("(() => ({ docW: document.documentElement.scrollWidth, vw: innerWidth, cells: document.querySelectorAll('.nm-peg-cell').length, tabsVisible: Array.from(document.querySelectorAll('.nm-tab')).every(b => b.getBoundingClientRect().width > 0) }))()");
  check('390 px dark pegs tab fits without horizontal overflow', mobileReady && mobilePegs.docW <= mobilePegs.vw + 1 && mobilePegs.cells === 100 && mobilePegs.tabsVisible, JSON.stringify(mobilePegs));
  await ev("document.getElementById('nmTabEncode').click()");
  await sleep(150);
  const mobileEncode = await ev("(() => ({ docW: document.documentElement.scrollWidth, vw: innerWidth, input: !!document.getElementById('nmNumberInput'), stories: !!document.querySelector('.nm-stories-panel') }))()");
  check('390 px dark encode tab fits without horizontal overflow', mobileEncode.docW <= mobileEncode.vw + 1 && mobileEncode.input && mobileEncode.stories, JSON.stringify(mobileEncode));
  await ev("document.getElementById('nmTabPractice').click()");
  await sleep(200);
  const mobilePractice = await ev("(() => ({ docW: document.documentElement.scrollWidth, vw: innerWidth, panel: document.querySelectorAll('.nm-practice-grid .nm-panel').length, modes: document.querySelectorAll('.nm-mode-btn').length }))()");
  check('390 px dark practice tab fits without horizontal overflow', mobilePractice.docW <= mobilePractice.vw + 1 && mobilePractice.panel === 2 && mobilePractice.modes === 3, JSON.stringify(mobilePractice));
  await c.shot('numbers_mobile_dark');

  await c.viewport(1440, 900, false, 1);
  await ev("document.documentElement.setAttribute('data-theme', 'dark')");
  await sleep(150);
  await ev("document.getElementById('nmTabPegs').click()");
  await sleep(150);
  await c.shot('numbers_pegs_dark');

  const cleanErrors = c.errors.filter(e => !/ResizeObserver/.test(String(e)));
  check('no page exceptions or console errors during the number memory flow', cleanErrors.length === 0 && c.consoleErrors.length === 0, JSON.stringify({ errors: cleanErrors.slice(0, 2), console: c.consoleErrors.slice(0, 2) }));
  const badNet = c.netFail.filter(x => !/favicon/.test(x));
  check('no failed network requests during the number memory flow', badNet.length === 0, JSON.stringify(badNet.slice(0, 3)));

  c.close();
  try { seedDb(CLEAN_SQL); } catch (e) {}
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  process.exit(fail ? 1 : 0);
}

main().catch(function (e) {
  console.error('QA ERROR:', e && e.stack || e);
  process.exit(1);
});
