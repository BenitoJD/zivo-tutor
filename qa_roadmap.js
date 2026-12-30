#!/usr/bin/env node
/* Roadmap 2026 browser QA: Source Shelf + ingestion preview, Practice hub (bank, packs,
 * study plan + LMS radar + calendar, opt-in timed mock exam, Anki export), Progress
 * Today digest + 7/30/90 reports, Settings How I learn + Your data & backups, Tutor
 * math + confidence/hints + active practice blocks + teach menu + Listen queue +
 * regenerate/branch + pins/message search + palette message search, and PWA metadata.
 * Requires Zivo on ZIVO_URL (default :8787) with the test database and Chrome CDP on :9222.
 */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_roadmap_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); }
}
const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_ENV = Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test' });
function dbRun(script) {
  const r = spawnSync(PY, ['-c', script], { env: DB_ENV, encoding: 'utf8', timeout: 30000 });
  if (r.status !== 0) throw new Error('db helper failed: ' + (r.stderr || r.stdout || '').slice(0, 600));
  return (r.stdout || '').trim();
}
const TRUNCATE = `
import history_db as h
h.init_db(force=False)
tables = ["chat_sessions","documents","document_collections","goal_spaces","quiz_packs","question_bank","exam_sessions","study_plan_items","lms_feeds","calendar_feed","app_settings","review_sync_state","writing_reviews","learner_profile","learner_memories"]
with h._connect() as conn:
    conn.execute("TRUNCATE TABLE " + ", ".join(tables) + " RESTART IDENTITY CASCADE")
print("clean")
`;
const SEED = `
import hashlib, json
from datetime import datetime, timedelta, timezone
import history_db as h
h.init_db(force=False)
def sha(t): return hashlib.sha256(t.encode('utf-8')).hexdigest()
csv_text = "name,score\\nAda,10\\nLinus,9\\nAda,12\\n"
csv_meta = {"format": "csv", "rows": 3, "columns": 2, "profile": {"rows_total": 3, "columns": [{"name": "name", "type": "text", "missing": 0, "unique": 2, "examples": ["Ada", "Linus"]}, {"name": "score", "type": "integer", "missing": 0, "unique": 3, "min": 9, "max": 12, "mean": 10.33}]}}
csv_doc = h.save_document("qa-road-scores.csv", "csv", csv_text, sha256=sha(csv_text), meta=csv_meta)["document"]
col = h.create_document_collection("Biology")
notes = "Photosynthesis converts sunlight, water and carbon dioxide into glucose and oxygen inside chloroplasts."
notes_doc = h.save_document("qa-road-notes.png", "png", notes, sha256=sha(notes), meta={"format": "png", "ocr_confidence": 62.0})["document"]
h.set_document_collection(notes_doc["id"], col["id"])
h.set_document_pinned(csv_doc["id"], True)
h.update_learner_profile({"name": "Asha", "location": "Pune"})
g = h.create_goal_space("Biology final", "Cells, genetics and ecology", "2027-01-15")
quiz = {"question": "Why does ice float on water?", "options": ["Ice is warmer", "Ice is less dense than liquid water", "Ice has trapped air", "Ice is salty"], "answer": 1, "explanation": "Water expands when it freezes into an open lattice, so ice is less dense."}
cloze = {"type": "cloze", "title": "Density blanks", "items": [{"text": "Density equals {{mass|the mass}} divided by {{volume|the volume}}."}], "explanation": "Mass over volume."}
short = {"type": "shortanswer", "title": "Water density", "prompt": "What is the density of water in kg/m3?", "accepted": ["1000"], "numeric": {"value": 1000, "tolerance": 1}, "explanation": "About 1000 kg/m3.", "hint": "One litre has a mass of one kilogram."}
worked = {"type": "worked", "title": "Block density", "problem": "A 2 kg block has volume 0.004 m3. Find its density.", "steps": [{"title": "Formula", "detail": "Density is mass over volume.", "expr": "rho = m / V"}, {"title": "Substitute", "detail": "Use kg and m3.", "expr": "rho = 2 / 0.004 = 500"}, {"title": "State", "detail": "Include the unit.", "expr": "rho = 500 kg/m3"}], "answer": {"value": 500, "tolerance": 0.5, "unit": "kg/m3"}, "hints": ["Mass divided by volume.", "Unit is kg/m3."], "explanation": "The density is 500 kg/m3."}
r1 = h.save_turn("qa-road-1", "Explain density with the ice example.", "Density compares mass to volume. Ice floats because $\\\\rho_{ice} < \\\\rho_{water}$.", quiz=quiz, blocks=[cloze, short, worked], sources=[{"n": 1, "title": "Density guide", "url": "https://example.org/density", "site": "example.org"}])
h.save_quiz_hint(message_id=r1["assistant_message_id"], rung=1, hint="Think about why solid water takes up more space than liquid water.")
fc = {"type": "flashcards", "title": "Water cards", "cards": [{"front": "Why does ice float?", "back": "It is less dense than liquid water."}, {"front": "What is density?", "back": "Mass per unit volume."}]}
h.save_turn("qa-road-2", "Give me two flashcards about water.", "Here are two cards about water and density.", blocks=[fc])
pack = h.create_quiz_pack("Seeded cells pack", "Cells", "qa-road-notes", [
  {"question": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"], "answer": 1, "explanation": "Mitochondria produce most ATP."},
  {"question": "Where is DNA stored in a eukaryote?", "options": ["Cytoplasm", "Nucleus", "Membrane", "Vacuole"], "answer": 1, "explanation": "Most DNA sits in the nucleus."},
])
feed = h.add_lms_feed("Canvas Biology", "https://example.edu/feeds/class.ics?token=DEMOSECRET")
h.refresh_lms_feed(feed["id"], [{"uid": "ev-1", "summary": "Essay deadline", "start": "2026-12-20T09:00:00Z", "end": "2026-12-20T10:00:00Z", "all_day": False, "description": "Submit on Canvas", "location": "Room 4"}], etag='W/"seed"', status="ok")
print(json.dumps({"doc1": csv_doc["id"], "doc2": notes_doc["id"], "collection": col["id"], "assistant": r1["assistant_message_id"], "flash": r1["assistant_message_id"] + 2, "goal": g["id"], "pack": pack["pack_id"], "feed": feed["id"]}))
`;
dbRun(TRUNCATE);
const seeded = JSON.parse(dbRun(SEED));
const id = {};
seeded.assistant; id.doc1 = seeded.doc1; id.doc2 = seeded.doc2; id.goal = seeded.goal; id.pack = seeded.pack;

(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json();
  const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = []; const consoleErrors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.exception && (m.params.exceptionDetails.exception.description || m.params.exceptionDetails.exception.value) || m.params.exceptionDetails.text)) || 'exception');
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 260));
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result.value; };
  const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
  const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
  const waitReady = async () => { for (let k = 0; k < 100; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string' && (await ev('typeof ZivoDocs')) === 'object') return true; } catch (e) {} } return false; };
  const load = async (theme = 'light', hash = '') => {
    await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-voice','on');localStorage.removeItem('zivo-voice-speed');localStorage.setItem('zivo-hands-free','off');localStorage.removeItem('zivo-reading-prefs');}catch(e){}");
    await send('Page.navigate', { url: APP + '/?qa=roadmap' + hash });
    await waitReady(); await sleep(450);
  };
  const openSession = async sid => { await ev("openHistorySession(" + JSON.stringify(sid) + ")"); await sleep(900); };
  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable'); await send('Network.enable');
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await viewport(1440, 900);
  await load();

  // ── 1. Shell + navigation + PWA assets ───────────────────────────────
  const nav = await ev("[...document.querySelectorAll('.side-nav-item')].map(b => [b.dataset.pageLink, (b.querySelector('.side-nav-key')||{}).textContent])");
  check('sidebar exposes 17 workspace pages including Sources (F) and Practice (R)',
    nav.length === 17 && nav.some(x => x[0] === 'sources' && x[1] === 'F') && nav.some(x => x[0] === 'practice' && x[1] === 'R'), JSON.stringify(nav));
  const pwaInfo = await ev(`(async () => {
    const man = await (await fetch('/manifest.webmanifest')).json();
    const icon = await fetch('/icons/icon-192.png'); const sw = await fetch('/sw.js', { cache: 'no-store' }); const off = await fetch('/offline.html', { cache: 'no-store' });
    let reg = null;
    try { reg = navigator.serviceWorker ? await navigator.serviceWorker.getRegistration() : null; } catch (e) {}
    return { name: man.name, icons: (man.icons || []).map(i => i.sizes + ':' + i.purpose), start: man.start_url, display: man.display, iconType: icon.headers.get('content-type'), iconStatus: icon.status, shareTarget: !!man.share_target, swStatus: sw.status, offStatus: off.status, hasManifest: !!document.querySelector('link[rel=manifest]'), reg: !!reg, katex: !!(window.katex && ZivoMath.available()) };
  })()`);
  check('PWA manifest and icons are served, the offline shell and share target are retired, and local KaTeX is available',
    /Zivo/.test(pwaInfo.name) && pwaInfo.icons.length === 3 && pwaInfo.start === '/' && pwaInfo.display === 'standalone' && pwaInfo.iconStatus === 200 && /image\/png/.test(pwaInfo.iconType) &&
    !pwaInfo.shareTarget && pwaInfo.swStatus === 404 && pwaInfo.offStatus === 404 && !pwaInfo.reg && pwaInfo.hasManifest && pwaInfo.katex, JSON.stringify(pwaInfo));

  // ── 2. Source Shelf: cards, search, collections, preview, edit, attach ─
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()");
  const srcReady = await waitFor("document.body.dataset.page === 'sources' && document.querySelectorAll('#pageSources .src-card').length === 2", 6000);
  const src0 = await ev("({ title: (document.querySelector('#pageSources .page-title')||{}).textContent, cards: [...document.querySelectorAll('#pageSources .src-card')].map(c => ({ name: (c.querySelector('.src-name')||{}).textContent, sub: (c.querySelector('.src-sub')||{}).textContent, pill: (c.querySelector('.src-pill')||{}).textContent, pinned: c.classList.contains('is-pinned'), tags: [...c.querySelectorAll('.src-tag')].map(t => t.textContent), actions: [...c.querySelectorAll('.src-actions .pg-btn')].map(b => b.textContent) })), cols: [...document.querySelectorAll('.src-col-chip')].map(c => c.textContent), quota: (document.querySelector('.src-quota')||{}).textContent })");
  check('Source Shelf lists persistent documents newest shelf order with pinned first, collection chips, format/OCR tags and quota',
    srcReady && src0.cards.length === 2 && src0.cards[0].name === 'qa-road-scores.csv' && src0.cards[0].pinned && src0.cards[0].pill === 'CSV' &&
    src0.cards[1].name === 'qa-road-notes.png' && src0.cards[1].tags.some(t => /OCR 62%/.test(t)) && /Biology/.test(src0.cards[1].sub || '') && /Added|Used/.test(src0.cards[1].sub || '') &&
    src0.cols.some(t => /Biology/.test(t)) && /2 of/.test(src0.quota) && /created|Used|Added|chars/.test(src0.cards[0].tags.join(' ')), JSON.stringify(src0));

  // search filters source cards and keeps focus
  await ev("(() => { const s = document.getElementById('srcSearch'); s.focus(); s.value = 'scores'; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await sleep(900);
  const srcSearch = await ev("({ cards: [...document.querySelectorAll('#pageSources .src-name')].map(n => n.textContent), focus: document.activeElement && document.activeElement.id, value: (document.getElementById('srcSearch')||{}).value })");
  check('Source Shelf search filters to matching documents and keeps keyboard focus in the field',
    srcSearch.cards.length === 1 && srcSearch.cards[0] === 'qa-road-scores.csv' && srcSearch.focus === 'srcSearch' && srcSearch.value === 'scores', JSON.stringify(srcSearch));
  await ev("(() => { const s = document.getElementById('srcSearch'); s.value = ''; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await sleep(900);

  // collections manage + create
  await ev("document.getElementById('srcManageBtn').click()"); await sleep(200);
  await ev("(() => { const i = document.getElementById('srcNewColName'); i.value = 'Physics'; i.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('srcColCreateBtn').click(); })()");
  const colOk = await waitFor("[...document.querySelectorAll('.src-col-chip')].some(c => /Physics/.test(c.textContent))", 5000);
  const colInfo = await ev("({ chips: [...document.querySelectorAll('.src-col-chip')].map(c => c.textContent), manageRows: document.querySelectorAll('#srcColManager .src-col-row').length })");
  check('collections panel creates a new collection and updates filter chips and manager rows',
    colOk && colInfo.chips.some(t => /Physics/.test(t)) && colInfo.chips.some(t => /Biology/.test(t)) && colInfo.manageRows === 2, JSON.stringify(colInfo));
  await ev("document.getElementById('srcManageBtn').click()"); await sleep(200);

  // preview CSV shows dataset profile; edit + save text
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + id.doc1 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  const docOpen = await waitFor("!document.getElementById('docOverlay').hidden && document.querySelectorAll('#docPanel .doc-profile-row').length >= 2", 5000);
  const doc1Info = await ev("({ title: (document.querySelector('#docPanel .modal-title')||{}).textContent, meta: [...document.querySelectorAll('#docPanel .doc-meta')].map(m => m.textContent), profileRows: document.querySelectorAll('#docPanel .doc-profile-row').length, text: (document.querySelector('#docPanel .doc-preview-text')||{}).textContent, overlayOpen: !document.getElementById('docOverlay').hidden, bodyLocked: document.body.classList.contains('modal-open') })");
  check('CSV document preview shows metadata grid, extracted text and the dataset profile columns',
    docOpen && doc1Info.title === 'qa-road-scores.csv' && doc1Info.meta.length === 4 && doc1Info.profileRows === 2 && /Ada,10/.test(doc1Info.text) && doc1Info.overlayOpen && doc1Info.bodyLocked, JSON.stringify(doc1Info));
  await ev("document.getElementById('docEditBtn').click()"); await sleep(180);
  await ev("(() => { const t = document.getElementById('docEditor'); t.value = t.value + 'Linus,11\\n'; t.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('docSaveTextBtn').click(); })()");
  const editOk = await waitFor("/Text saved/.test((document.querySelector('#docPanel .pr-status')||{}).textContent||'')", 5000);
  const editInfo = await ev("({ status: (document.querySelector('#docPanel .pr-status')||{}).textContent, preview: (document.querySelector('#docPanel .doc-preview-text')||{}).textContent, editBtn: !!document.getElementById('docEditBtn') })");
  check('Edit text saves the corrected extracted text in PostgreSQL and updates the preview',
    editOk && /Linus,11/.test(editInfo.preview) && /Text saved/.test(editInfo.status) && editInfo.editBtn, JSON.stringify(editInfo));
  await shot('sources-preview-light');
  await ev("document.querySelector('#docPanel .modal-x').click()"); await sleep(150);
  const closedOk = await ev("document.getElementById('docOverlay').hidden && !document.body.classList.contains('modal-open')");
  check('closing the document preview removes the modal and unlocks page scroll', closedOk === true, JSON.stringify({ closedOk }));

  // preview OCR doc shows low OCR banner; Ask Zivo attaches chip to composer
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + id.doc2 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  const ocrOpen = await waitFor("!document.getElementById('docOverlay').hidden && !!document.querySelector('#docPanel .doc-banner')", 5000);
  const ocrInfo = await ev("({ banner: (document.querySelector('#docPanel .doc-banner')||{}).textContent, cls: (document.querySelector('#docPanel .doc-banner')||{}).className, title: (document.querySelector('#docPanel .modal-title')||{}).textContent })");
  await ev("document.getElementById('docAskBtn').click()");
  await sleep(350);
  const attach = await ev("({ page: document.body.dataset.page, hidden: document.getElementById('composerDocs').hidden, chips: [...document.querySelectorAll('#composerDocs .composer-doc-chip')].map(c => c.textContent), pending: ZivoDocs.state().pending.length, sendDisabled: document.getElementById('sendBtn').disabled, overlayHidden: document.getElementById('docOverlay').hidden, docChipInComposer: !!document.querySelector('#composerDocs .composer-doc-chip') })");
  check('low-confidence OCR preview shows a review banner; Ask Zivo closes preview and attaches a shelf chip that enables Send with empty text',
    ocrOpen && /OCR confidence 62%/.test(ocrInfo.banner) && /Low|low|image/i.test(ocrInfo.banner) && /doc-banner/.test(ocrInfo.cls) && !/is-ok/.test(ocrInfo.cls) &&
    attach.page === 'tutor' && attach.hidden === false && attach.pending === 1 && /qa-road-notes.png/.test(attach.chips.join(' ')) && attach.sendDisabled === false && attach.overlayHidden, JSON.stringify({ ocrInfo, attach }));
  await ev("document.querySelector('#composerDocs .cdc-x').click()"); await sleep(120);
  const attachGone = await ev("document.getElementById('composerDocs').hidden && ZivoDocs.state().pending.length === 0 && document.getElementById('sendBtn').disabled === true");
  check('removing the shelf chip hides the composer tray and disables Send again', attachGone === true, JSON.stringify({ attachGone }));

  // ── 3. Practice hub: bank ────────────────────────────────────────────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"practice\"]').click()");
  const bankReady = await waitFor("document.body.dataset.page === 'practice' && document.querySelectorAll('#prBody .pr-row[data-bank-id]').length >= 4", 6000);
  const bank0 = await ev("({ tabs: [...document.querySelectorAll('.pr-tab')].map(t => t.textContent.trim()), rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length, checks: document.querySelectorAll('#prBody .pr-bank-check').length, startsDisabled: document.getElementById('prBankStart').disabled, details: [...document.querySelectorAll('#prBody .pr-bank-details')].slice(0,2).map(d => d.textContent.slice(0, 110)) })");
  await ev("document.querySelector('#prBody .pr-bank-check').click()"); await sleep(120);
  const bankSel = await ev("({ label: (document.querySelector('#prBankStart span')||{}).textContent, disabled: document.getElementById('prBankStart').disabled })");
  await ev("(() => { const s = document.getElementById('prBankSearch'); s.focus(); s.value = 'ice float'; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const bankSearchOk = await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === 2 && document.querySelectorAll('#prBody .pr-bank-q').length === 2", 5000);
  const bankSearch = await ev("({ rows: document.querySelectorAll('#prBody .pr-row[data-bank-id]').length, prompts: [...document.querySelectorAll('#prBody .pr-bank-q')].map(p => p.textContent), focus: document.activeElement && document.activeElement.id, count: (document.getElementById('prBankCount')||{}).textContent })");
  check('Practice hub question bank lists deduped questions with filters, selection enables the timed practice button and search filters with focus kept',
    bankReady && bank0.tabs.length === 5 && bank0.rows === 5 && bank0.checks === 3 && bank0.startsDisabled && bank0.details.some(t => /Mitochondria/.test(t)) &&
    bankSel.disabled === false && /1 selected/.test(bankSel.label) && bankSearchOk && bankSearch.rows === 2 && bankSearch.prompts.every(t => /ice float/i.test(t)) && /Showing 2 of/.test(bankSearch.count || '') && bankSearch.focus === 'prBankSearch', JSON.stringify({ bank0: { tabs: bank0.tabs, rows: bank0.rows, checks: bank0.checks }, bankSel, bankSearch }));
  // clear search
  await ev("(() => { const s = document.getElementById('prBankSearch'); s.value = ''; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length >= 4", 5000);
  // delete a question with two clicks (delete the seeded pack second question? choose first row's delete)
  const delBefore = await ev("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length");
  await ev("document.querySelector('#prBody .pr-row[data-bank-id] .pr-row-side .is-danger').click()"); await sleep(160);
  const delPrompt = await ev("(document.querySelector('#prBody .pr-row[data-bank-id] .pr-row-side .is-danger span')||{}).textContent");
  await ev("document.querySelector('#prBody .pr-row[data-bank-id] .pr-row-side .is-danger').click()");
  const delOk = await waitFor("document.querySelectorAll('#prBody .pr-row[data-bank-id]').length === " + (delBefore - 1), 5000);
  check('bank item delete asks for a second click then removes the question from the list',
    delPrompt === 'Delete?' && delOk, JSON.stringify({ delPrompt, delOk, delBefore }));

  // ── 4. Practice packs tab ───────────────────────────────────────────
  await ev("document.getElementById('prTab-packs').click()");
  const packsReady = await waitFor("!!document.getElementById('mcqSourceDocs') && document.querySelectorAll('#mcqSourceDocs .mcq-doc-row').length >= 2 && /Seeded cells pack/.test((document.getElementById('prSavedPacksSection')||{}).textContent||'')", 6000);
  const packs0 = await ev("({ docOpts: [...document.querySelectorAll('#mcqSourceDocs .mcq-doc-name')].map(o => o.textContent), groups: [...document.querySelectorAll('#prSavedPacksSection .mcq-pack-card')].map(r => r.textContent.replace(/\\s+/g, ' ').trim()), startDisabled: false })");
  // validation: empty source -> status error without calling analyze
  await ev("document.getElementById('mcqAnalyzeBtn').click()"); await sleep(200);
  const packErr = await ev("({ text: (document.querySelector('#mcqStepHost .pr-status.is-error')||{}).textContent || '', calls: window.__calls ? 0 : 0 })");
  const packPractice = await ev("(async () => { const row = [...document.querySelectorAll('#prSavedPacksSection .mcq-pack-card')].find(r => /Seeded cells pack/.test(r.textContent)); const b = row ? [...row.querySelectorAll('.pr-row-side .pg-btn')].find(x => /^Practice$/.test(x.textContent.trim())) : null; if (!b) return { ok: false }; b.click(); for (let i = 0; i < 30; i++) { await new Promise(r => setTimeout(r, 100)); const s = ZivoExam.state(); if (s.open && s.status === 'active' && !s.loading) return { ok: true, state: s, title: document.getElementById('examTitle').textContent }; } return { ok: false }; })()");
  await ev("document.getElementById('examClose').click()"); await sleep(500);
  check('Quiz packs tab loads shelf documents, validates empty input, lists saved packs and starts a practice exam from a pack',
    packsReady && packs0.docOpts.some(t => /qa-road-notes.png/.test(t)) && packs0.docOpts.some(t => /qa-road-scores.csv/.test(t)) && packs0.groups.some(t => /Seeded cells pack/.test(t)) &&
    /Choose a shelf document|paste/.test(packErr.text) && packPractice.ok && /practice/i.test(packPractice.title || ''), JSON.stringify({ packs0: { docs: packs0.docOpts, groups: packs0.groups }, packErr, packPractice }));

  // ── 5. Study plan + LMS radar + calendar tab ────────────────────────
  await ev("document.getElementById('prTab-plan').click()");
  await waitFor("!!document.getElementById('prPlanGenerate') && !!document.getElementById('prPlanDays')", 6000); await sleep(400);
  await ev("document.getElementById('prPlanGenerate').click()");
  const planGen = await waitFor("document.querySelectorAll('#prBody .pr-plan-check').length > 0 && /Plan ready/.test((document.getElementById('prPlanStatus')||{}).textContent || '')", 8000);
  const plan0 = await ev("({ items: document.querySelectorAll('#prBody .pr-plan-check').length, status: (document.getElementById('prPlanStatus')||{}).textContent, feed: (document.getElementById('prFeedUrl')||{}).textContent, feedEvents: [...document.querySelectorAll('#prBody .pr-row-title')].map(x => x.textContent).slice(0, 12) })");
  await ev("(() => { const i = document.getElementById('prPlanItemTitle'); i.value = 'QA manual study block'; i.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('prPlanItemAdd').click(); })()");
  const manualOk = await waitFor("[...document.querySelectorAll('#prBody .pr-plan-check')].some(c => /QA manual study block/.test(c.textContent))", 6000);
  const plan1 = await ev("({ items: document.querySelectorAll('#prBody .pr-plan-check').length, manual: [...document.querySelectorAll('#prBody .pr-plan-check')].filter(c => /QA manual study block/.test(c.textContent)).length, itemStatus: (document.getElementById('prPlanItemStatus')||{}).textContent, order: [...document.querySelectorAll('#prBody .pr-plan-check')].map(c => c.textContent.slice(0, 24)).slice(-2) })");
  await ev("document.querySelector('#prBody .pr-plan-check').click()"); await sleep(900);
  const planToggle = await ev("({ done: document.querySelectorAll('#prBody .pr-plan-check.is-done').length, text: (document.querySelector('#prBody .pr-plan-check.is-done')||{}).textContent, meta: (document.querySelector('#prBody .pr-plan-check.is-done .pr-row-meta')||{}).textContent, manualMeta: [...document.querySelectorAll('#prBody .pr-plan-check')].filter(c => /QA manual study block/.test(c.textContent)).map(c => (c.querySelector('.pr-row-meta')||{}).textContent || '') })");
  const feedToken = (await ev("(document.getElementById('prFeedUrl')||{}).textContent || ''")).split('token=')[1] || '';
  const calCheck = await ev("(async () => { const r = await fetch('/calendar.ics?token=' + encodeURIComponent(" + JSON.stringify(feedToken) + ")); const t = await r.text(); return { status: r.status, ct: r.headers.get('content-type'), etag: r.headers.get('etag'), ics: t.includes('BEGIN:VCALENDAR') && t.includes('QA manual study block') && t.includes('Essay deadline') }; })()");
  // LMS invalid add + valid? seeded feed refresh button & upcoming event visible
  await ev("(() => { const i = document.getElementById('prLmsUrl'); i.value = 'ftp://bad.example/feed'; i.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('prLmsAdd').click(); })()");
  await sleep(300);
  const lmsErr = await ev("(document.getElementById('prLmsStatus')||{}).textContent");
  const lmsState = await ev("({ feeds: document.querySelectorAll('#prBody [id^=prLmsRefresh]').length, refreshLabel: (document.querySelector('#prBody [id^=prLmsRefresh] span')||{}).textContent, deadlines: [...document.querySelectorAll('#prBody .pr-card-title, #prBody .pg-card-title')].map(x => x.textContent), upcoming: [...document.querySelectorAll('#prBody .pr-row-title')].some(x => /Essay deadline/.test(x.textContent)), masked: /DEMOSECRET/.test(document.body.textContent) })");
  check('Study plan generates blocks, adds a manual item without a due date, persists done toggles and exposes a private calendar .ics feed',
    planGen && plan0.items >= 1 && /Plan ready/.test(plan0.status) && /calendar\.ics\?token=/.test(plan0.feed) && plan1.manual === 1 && manualOk &&
    planToggle.done >= 1 && /Manual/.test((planToggle.manualMeta || []).join(' ')) && /min|Review|Planned/i.test(planToggle.meta || ''), JSON.stringify({ plan0: { items: plan0.items, status: plan0.status, feed: plan0.feed }, plan1, planToggle }));
  check('calendar feed serves VCALENDAR with the generated plan and seeded LMS deadline',
    calCheck.status === 200 && /text\/calendar/.test(calCheck.ct || '') && !!calCheck.etag && calCheck.ics, JSON.stringify(calCheck));
  check('LMS radar validates bad URLs, lists the seeded feed with Refresh and shows the upcoming deadline while masking the secret token',
    /http:\/\/ or https:\/\//.test(lmsErr || '') && lmsState.feeds === 1 && /Refresh/.test(lmsState.refreshLabel || '') && lmsState.upcoming && lmsState.masked === false, JSON.stringify({ lmsErr, lmsState }));

  // ── 6. Opt-in timed mock exam ───────────────────────────────────────
  await ev("document.getElementById('prTab-exams').click()");
  await waitFor("!!document.getElementById('prExamOptIn')", 6000); await sleep(600);
  const exam0 = await ev("({ disabled: document.getElementById('prExamStart').disabled, checked: document.getElementById('prExamOptIn').checked, count: document.getElementById('prExamCount').value, minutes: document.getElementById('prExamMinutes').value, source: document.getElementById('prExamSource').value, historyText: (document.querySelector('#prBody .pg-card:last-child')||{}).textContent.slice(0, 120) })");
  await ev("document.getElementById('prExamOptIn').click()"); await sleep(150);
  const examEnabled = await ev("({ disabled: document.getElementById('prExamStart').disabled, label: (document.querySelector('#prExamStart span')||{}).textContent })");
  await ev("(() => { const t = document.getElementById('prExamTitle'); t.value = 'QA timed exam'; t.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await ev("document.getElementById('prExamStart').click()");
  const examOpen = await waitFor("!document.getElementById('examOverlay').hidden && document.querySelectorAll('#examBody .exam-opt').length === 4 && !document.getElementById('examTimer').hidden", 8000);
  const exam1 = await ev("({ title: document.getElementById('examTitle').textContent, sub: document.getElementById('examSub').textContent, timer: document.getElementById('examTimer').textContent, dots: document.querySelectorAll('#examBody .exam-dot').length, progress: (document.querySelector('#examBody .exam-progress')||{}).textContent, active: document.activeElement && (document.activeElement.id || document.activeElement.getAttribute('role')), bodyLocked: document.body.classList.contains('modal-open') })");
  await ev("document.querySelectorAll('#examBody .exam-opt')[1].click()"); await sleep(600);
  const examAns = await ev("({ selected: document.querySelectorAll('#examBody .exam-opt.is-selected').length, dots: document.querySelectorAll('#examBody .exam-dot.is-answered').length, state: ZivoExam.state() })");
  await ev("document.getElementById('examSubmitBtn').click()"); await sleep(200);
  const examConfirm = await ev("({ shown: !!document.getElementById('examConfirmBox'), text: (document.getElementById('examConfirmBox')||{}).textContent, keep: !!document.getElementById('examKeepWorking'), submit: !!document.getElementById('examConfirmSubmit') })");
  await ev("document.getElementById('examKeepWorking').click()"); await sleep(150);
  const examKept = await ev("!document.getElementById('examConfirmBox') && ZivoExam.state().status === 'active'");
  await ev("document.getElementById('examSubmitBtn').click()"); await sleep(150);
  await ev("document.getElementById('examConfirmSubmit').click()");
  const examDone = await waitFor("document.querySelectorAll('#examBody .exam-score-cell').length === 4 && document.querySelectorAll('#examBody .exam-review-item').length >= 1 && ZivoExam.state().status === 'submitted'", 8000);
  const examRes = await ev("({ cells: [...document.querySelectorAll('#examBody .exam-score-cell')].map(c => c.textContent), reviews: document.querySelectorAll('#examBody .exam-review-item').length, correctOpts: document.querySelectorAll('#examBody .exam-opt.is-review-correct').length, wrongOpts: document.querySelectorAll('#examBody .exam-opt.is-review-wrong').length, expl: [...document.querySelectorAll('#examBody .exam-review-line')].filter(l => /Why:/.test(l.textContent)).length, state: ZivoExam.state() })");
  await shot('exam-results-light');
  await ev("document.getElementById('examDoneBtn').click()"); await sleep(700);
  const examHist = await waitFor("document.querySelectorAll('#prBody .pr-row[data-exam-id]').length >= 1", 6000);
  const examHistInfo = await ev("({ rows: [...document.querySelectorAll('#prBody .pr-row[data-exam-id]')].map(r => r.textContent), badge: (document.querySelector('#prBody .pr-row[data-exam-id] .pr-badge')||{}).textContent })");
  check('Opt-in exam starts only after ticking the checkbox, runs timed, confirms before submit, unlocks answers, scores and appears in history',
    exam0.disabled === true && exam0.checked === false && examEnabled.disabled === false && examOpen && exam1.title === 'QA timed exam' && /minute/.test(exam1.sub) && exam1.dots >= 2 && exam1.progress === 'Question 1 of ' + exam1.dots && exam1.bodyLocked &&
    examAns.selected === 1 && examAns.dots === 1 && examAns.state.status === 'active' && examConfirm.shown && /Submit your exam now\?/.test(examConfirm.text) && examConfirm.keep && examConfirm.submit && examKept &&
    examDone && examRes.cells.length === 4 && /%/.test(examRes.cells[0]) && examRes.reviews === exam1.dots && examRes.correctOpts === examRes.reviews && examRes.wrongOpts === 0 && examRes.expl >= examRes.reviews && examRes.state.status === 'submitted' && examHist && /Submitted/.test(examHistInfo.badge || ''), JSON.stringify({ exam0, examEnabled, exam1, examAns: { selected: examAns.selected, dots: examAns.dots, status: examAns.state.status }, examConfirm, examRes: { reviews: examRes.reviews, correctOpts: examRes.correctOpts, wrongOpts: examRes.wrongOpts, expl: examRes.expl }, examHistInfo }));

  // ── 7. Anki export tab ──────────────────────────────────────────────
  await ev("document.getElementById('prTab-export').click()"); await sleep(300);
  const exp0 = await ev("({ href: document.getElementById('prExportDownload').href, download: document.getElementById('prExportDownload').download, summary: document.getElementById('prExportSummary').textContent })");
  await ev("document.querySelector('input[name=prExportFormat][value=tsv]').click()"); await sleep(100);
  await ev("document.querySelector('input[name=prExportScope][value=bank]').click()"); await sleep(100);
  await ev("(() => { const t = document.getElementById('prExportTopic'); t.value = 'Cells'; t.dispatchEvent(new Event('input', {bubbles:true})); })()"); await sleep(100);
  const exp1 = await ev("({ href: document.getElementById('prExportDownload').href, download: document.getElementById('prExportDownload').download, summary: document.getElementById('prExportSummary').textContent })");
  const expFetch = await ev("(async () => { const r = await fetch(document.getElementById('prExportDownload').href); const txt = await r.text(); return { status: r.status, cd: r.headers.get('content-disposition'), hasAlt: txt.includes('Which organelle makes ATP?'), rows: txt.split('\\n').length }; })()");
  const apkgFetch = await ev("(async () => { const r = await fetch('/api/export/anki?format=apkg&scope=all'); const b = new Uint8Array(await r.arrayBuffer()); return { status: r.status, ct: r.headers.get('content-type'), zip: b.length > 100 && b[0] === 80 && b[1] === 75, bytes: b.length }; })()");
  check('Anki export updates scope/format/topic links, serves TSV rows and builds a valid APKG zip',
    /format=apkg&scope=all/.test(exp0.href) && exp1.href.includes('format=tsv') && exp1.href.includes('scope=bank') && exp1.href.includes('topic=Cells') && exp1.download === 'zivo-anki.tsv' && /Cells/.test(exp1.summary) &&
    expFetch.status === 200 && /zivo-anki-Cells\.tsv/.test(expFetch.cd || '') && expFetch.hasAlt && apkgFetch.status === 200 && apkgFetch.zip && /octet-stream/.test(apkgFetch.ct || ''), JSON.stringify({ exp0, exp1, expFetch, apkgFetch }));

  // ── 8. Progress: Today digest + report ──────────────────────────────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"progress\"]').click()");
  const progOk = await waitFor("!!document.getElementById('todayCard') && document.querySelectorAll('#reportCard .rpt-cell').length === 6 && document.querySelectorAll('#reportCard .rpt-bar').length === 7", 9000);
  const prog0 = await ev("({ stats: document.querySelectorAll('#pageProgress .pg-stats .pg-stat').length, days: document.querySelectorAll('#pageProgress .wk-day').length, practice: document.querySelectorAll('#pageProgress .pg-practice').length, mix: document.querySelectorAll('#pageProgress .mix-row').length, recent: document.querySelectorAll('#pageProgress .recent-row').length, todayNext: (document.querySelector('#todayCard .today-next')||{}).textContent, chips: [...document.querySelectorAll('#todayCard .today-chip')].map(c => c.textContent), loose: document.querySelectorAll('#todayCard .today-list li').length, cells: [...document.querySelectorAll('#reportCard .rpt-cell')].map(c => c.textContent), win: (document.querySelector('#reportCard .rpt-window.is-active')||{}).textContent, bars: document.querySelectorAll('#reportCard .rpt-bar').length, csv: document.getElementById('rptCsvLink').getAttribute('href'), htmlHref: document.getElementById('rptHtmlLink').getAttribute('href') })");
  await ev("document.querySelector('#reportCard .rpt-window[data-rpt-days=\"30\"]').click()");
  const sw30 = await waitFor("document.querySelector('#reportCard .rpt-window.is-active')?.textContent === '30 days' && document.querySelectorAll('#reportCard .rpt-bar').length === 30", 6000);
  const prog30 = await ev("({ bars: document.querySelectorAll('#reportCard .rpt-bar').length, activeDays: [...document.querySelectorAll('#reportCard .rpt-cell')].find(c => /Active days/.test(c.textContent))?.textContent, sub: (document.querySelector('#reportCard .pg-card-sub')||{}).textContent })");
  await ev("document.querySelector('#reportCard .rpt-window[data-rpt-days=\"90\"]').click()");
  const sw90 = await waitFor("document.querySelector('#reportCard .rpt-window.is-active')?.textContent === '90 days' && document.querySelectorAll('#reportCard .rpt-bar').length === 90", 6000);
  const repFetch = await ev("(async () => { const c = await fetch('/api/report?days=7&format=csv'); const ct = await c.text(); const h = await fetch('/api/report?days=7&format=html'); const ht = await h.text(); return { csvStatus: c.status, csvHead: ct.split('\\n')[0], csvRows: ct.split('\\n').length, htmlStatus: h.status, htmlTitle: /Zivo progress report/.test(ht), htmlFlat: !/(linear-gradient|box-shadow)/.test(ht) }; })()");
  check('Progress keeps the original pulse layout and adds Today digest chips/loose ends plus a 7/30/90 report card with charts and export links',
    progOk && prog0.stats === 4 && prog0.days === 7 && prog0.practice === 3 && prog0.mix >= 1 && prog0.recent >= 1 && !/NaN/.test(prog0.chips.join(' ')) && /Review|Ask|loose/i.test(prog0.todayNext || '') && prog0.chips.length >= 4 && prog0.loose >= 1 &&
    prog0.cells.length === 6 && prog0.win === '7 days' && prog0.bars === 7 && /days=7&format=csv/.test(prog0.csv) && /days=7&format=html/.test(prog0.htmlHref) &&
    sw30 && prog30.bars === 30 && sw90 && repFetch.csvStatus === 200 && /^section,key,label/.test(repFetch.csvHead) && repFetch.csvRows > 20 && repFetch.htmlStatus === 200 && repFetch.htmlTitle && repFetch.htmlFlat, JSON.stringify({ progOk, prog0, sw30, prog30, sw90, repFetch }));

  // ── 9. Settings: How I learn + Your data & backups ──────────────────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"settings\"]').click()");
  const setOk = await waitFor("!!document.getElementById('howILearnCard') && !!document.getElementById('zrcReadingCard') && document.querySelectorAll('#dataCardBody .data-block').length >= 5 && document.querySelectorAll('#howILearnCard .style-chip').length >= 15", 8000);
  const set0 = await ev("({ cards: [...document.querySelectorAll('#pageSettings .pg-card .pg-card-title')].map(t => t.textContent), chips: document.querySelectorAll('#howILearnCard .style-chip').length, goals: [...document.querySelectorAll('#goalList .goal-name')].map(g => g.textContent), note: document.getElementById('styleNote').textContent, dataBlocks: [...document.querySelectorAll('#dataCardBody .data-block h3')].map(h => h.textContent), summary: (document.getElementById('dataSummaryLine')||{}).textContent, backupRows: document.querySelectorAll('#dataBackupList .backup-row').length, retention: document.getElementById('dataRetentionSelect').value, handsfreeStatus: document.getElementById('setHandsFreeStatus').textContent, readingCard: !!document.getElementById('zrcReadingCard'), readChoices: document.querySelectorAll('#zrcReadingCard .zrc-opt').length, profileCard: !!document.getElementById('profileCard') })");
  // style chip click
  await ev("document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=simple]').click()");
  const styleOk = await waitFor("document.querySelector('.style-chip[data-style-field=reading_level][data-style-value=simple]').classList.contains('is-on') && /simple/i.test(document.getElementById('styleNote').textContent)", 5000);
  let styleDb = { reading_level: '' };
  for (let k = 0; k < 25 && styleDb.reading_level !== 'simple'; k++) { await sleep(120); styleDb = await ev("(async () => { const d = await (await fetch('/api/profile')).json(); return { reading_level: d.profile.reading_level, explanation_style: d.profile.explanation_style }; })()"); }
  // goal add in settings
  await ev("(() => { const n = document.getElementById('goalNameInput'); n.value = 'QA chemistry goal'; n.dispatchEvent(new Event('input', {bubbles:true})); const d = document.getElementById('goalDescInput'); d.value = 'Bonding basics'; d.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('goalAddBtn').click(); })()");
  const goalAddOk = await waitFor("[...document.querySelectorAll('#goalList .goal-name')].some(g => g.textContent === 'QA chemistry goal')", 5000);
  // create backup + inspect rows
  await ev("document.getElementById('dataBackupBtn').click()");
  const bkOk = await waitFor("/Backup created/.test((document.getElementById('dataPanelStatus')||{}).textContent || '') && document.querySelectorAll('#dataBackupList .backup-row').length >= 1", 9000);
  const bkInfo = await ev("({ status: document.getElementById('dataPanelStatus').textContent, rows: document.querySelectorAll('#dataBackupList .backup-row').length, first: (document.querySelector('#dataBackupList .backup-row')||{}).textContent, links: [...document.querySelectorAll('#dataCardBody a')].map(a => a.getAttribute('href')), summary: document.getElementById('dataSummaryLine').textContent })");
  // restore dialog two-step: open merge confirm then cancel
  await ev("document.querySelector('#dataBackupList .backup-row .backup-actions .pg-btn:nth-child(2)').click()"); await sleep(180);
  const restorePanel = await ev("({ shown: !!document.getElementById('dataRestoreConfirm'), text: (document.getElementById('dataRestoreConfirm')||{}).textContent })");
  await ev("document.getElementById('dataRestoreCancelBtn').click()"); await sleep(150);
  const restoreCancel = await ev("!document.getElementById('dataRestoreConfirm')");
  // replace confirmation requires typed RESTORE
  await ev("document.querySelector('#dataBackupList .backup-row .backup-actions .pg-btn:nth-child(3)').click()"); await sleep(180);
  const rep0 = await ev("({ disabled: document.getElementById('dataRestoreConfirmBtn').disabled, input: !!document.getElementById('dataRestoreConfirmInput') })");
  await ev("(() => { const i = document.getElementById('dataRestoreConfirmInput'); i.value = 'RESTORE'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const rep1 = await ev("document.getElementById('dataRestoreConfirmBtn').disabled");
  await ev("document.getElementById('dataRestoreCancelBtn').click()"); await sleep(120);
  // residue clean
  await ev("document.getElementById('dataCleanBtn').click()");
  const cleanOk = await waitFor("/Cleaned temporary files/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 6000);
  // retention save 0 default? set to 30 then back to 0
  await ev("(() => { const s = document.getElementById('dataRetentionSelect'); s.value = '30'; s.dispatchEvent(new Event('change', {bubbles:true})); document.getElementById('dataRetentionSave').click(); })()");
  const retOk = await waitFor("/older than 30 days/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 6000);
  const retDb = await ev("(async () => (await (await fetch('/api/data/summary')).json()).retention.history_days)()");
  await ev("(() => { const s = document.getElementById('dataRetentionSelect'); s.value = '0'; s.dispatchEvent(new Event('change', {bubbles:true})); document.getElementById('dataRetentionSave').click(); })()");
  await waitFor("/every chat is kept/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 5000);
  const expLinks = await ev("(async () => { const md = await fetch('/api/data/export?format=md'); const js = await fetch('/api/data/export?format=json'); const m = await md.text(); const j = await js.json(); return { mdStatus: md.status, mdHasTitle: /# Zivo data export/.test(m), mdHasNotes: /qa-road-notes/.test(m), jsonStatus: js.status, tables: Object.keys(j.tables || {}).length }; })()");
  check('How I learn card saves style chips to the profile and adds goal spaces; settings keeps 11 cards in order',
    setOk && set0.cards.length === 11 && set0.chips >= 18 && set0.goals.includes('Biology final') && set0.handsfreeStatus.length > 10 && set0.readingCard && set0.readChoices === 22 && set0.profileCard &&
    styleOk && styleDb.reading_level === 'simple' && goalAddOk, JSON.stringify({ set0, styleOk, styleDb, goalAddOk }));
  check('Your data & backups creates a verified backup listed with download/merge/replace actions, asks typed RESTORE for replace, cleans temporary files, saves retention and exports JSON/Markdown',
    set0.dataBlocks.length >= 6 && /Local PostgreSQL/.test(set0.summary || '') && bkOk && bkInfo.rows >= 1 && /Download|Merge|Replace all/.test(bkInfo.first || '') && bkInfo.links.some(h => /\/api\/data\/export\?format=json/.test(h || '')) && bkInfo.links.some(h => /format=md/.test(h || '')) &&
    restorePanel.shown && /Merge adds rows/.test(restorePanel.text) && restoreCancel && rep0.disabled && rep0.input && rep1 === false && cleanOk && retOk && retDb === 30 && expLinks.mdStatus === 200 && expLinks.mdHasTitle && expLinks.mdHasNotes && expLinks.jsonStatus === 200 && expLinks.tables > 10, JSON.stringify({ dataBlocks: set0.dataBlocks, bkOk, bkInfo: { status: bkInfo.status, rows: bkInfo.rows }, restorePanel, rep0, rep1, cleanOk, retOk, retDb, expLinks }));

  // ── 10. Tutor history: math, confidence, hints, practice blocks, teach ─
  await openSession('qa-road-1');
  const tutorOk = await waitFor("document.querySelectorAll('#thread .lb-practice').length === 3 && document.querySelectorAll('#thread .quiz .conf-chip').length === 3", 8000); await sleep(300);
  const tut0 = await ev("({ katex: document.querySelectorAll('#thread .ai-text .katex').length, blocks: [...document.querySelectorAll('#thread .lb-practice')].map(b => b.className), quizOpts: document.querySelectorAll('#thread .quiz-option').length, conf: [...document.querySelectorAll('#thread .quiz .conf-chip')].map(c => c.dataset.confidence + ':' + c.textContent), answers: [...document.querySelectorAll('#thread .quiz .conf-chip')].every(c => !c.disabled), replyBtns: [...document.querySelectorAll('#thread .msg.ai .reply-actions > button')].map(b => b.textContent.trim()), sources: document.querySelectorAll('#thread .sources .source-chip').length, sessionDocs: document.querySelectorAll('.session-docs').length, title: document.getElementById('topbarTitle').textContent, activeNav: (document.querySelector('.side-nav-item.is-active')||{}).dataset.pageLink, teachBtn: document.getElementById('teachBtn').textContent })");
  check('Tutor hydrates the chat with rendered KaTeX math, three active practice blocks, confidence chips, source pills and reply tools',
    tutorOk && tut0.katex >= 1 && tut0.blocks.length === 3 && /lb-cloze-card/.test(tut0.blocks[0]) && /lb-shortanswer-card/.test(tut0.blocks[1]) && /lb-worked-card/.test(tut0.blocks[2]) &&
    tut0.quizOpts === 4 && tut0.conf.length === 3 && tut0.conf.join(',') === 'sure:Sure,unsure:Unsure,guess:Guessed' && tut0.answers && tut0.replyBtns.length === 7 && tut0.replyBtns.join(',') === 'Copy,Download,Listen,Queue,Regenerate,Branch,Save word' && tut0.sources >= 1 && tut0.teachBtn === 'Style', JSON.stringify(tut0));

  // confidence + wrong answer + cached hint + mocked explain-my-mistake
  await ev(`(() => {
    window.__qaOrigFetch = window.fetch; window.__hintReq = null; window.__followupBody = null;
    window.fetch = function(url, opts) {
      const u = String(url);
      if (u.indexOf('/api/quiz_followup') === 0) {
        window.__followupBody = JSON.parse((opts && opts.body) || '{}');
        return Promise.resolve(new Response(JSON.stringify({ ok: true, session_id: window.__followupBody.session_id, user_message_id: 701, assistant_message_id: 702, visible_text: 'Explain my mistake on: Why does ice float on water?', message_id: window.__followupBody.message_id, reasoning_effort: 'high', reply: 'Ice floats because hydrogen bonds lock water into an open lattice that takes more space than liquid water.', quiz: null, blocks: [], sources: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/api/quiz_hint') === 0) { window.__hintReq = JSON.parse((opts && opts.body) || '{}'); }
      return window.__qaOrigFetch.apply(this, arguments);
    };
    return true;
  })()`);
  await ev("document.querySelector('#thread .quiz .conf-chip[data-confidence=guess]').click()");
  await ev("document.querySelectorAll('#thread .quiz-option')[0].click()"); await sleep(450);
  const wrong = await ev("({ chosen: document.querySelector('#thread .quiz').dataset.chosen, answered: document.querySelector('#thread .quiz').classList.contains('answered'), feedback: document.querySelector('#thread .quiz-feedback').textContent, remedyHidden: document.querySelector('#thread .quiz-remedy').hidden, hintBtn: (document.querySelector('#thread .quiz-remedy .remedy-btn')||{}).textContent, followBtn: (document.querySelectorAll('#thread .quiz-remedy .remedy-btn')[1]||{}).textContent, confLocked: [...document.querySelectorAll('#thread .quiz .conf-chip')].every(c => c.disabled), confOn: (document.querySelector('#thread .quiz .conf-chip.is-on')||{}).dataset.confidence, katex: document.querySelectorAll('#thread .quiz-feedback .katex').length })");
  await ev("document.querySelector('#thread .quiz-remedy .remedy-btn').click()");
  const hintOk = await waitFor("document.querySelectorAll('#thread .quiz-remedy .remedy-hint').length === 1 && !document.querySelector('#thread .quiz-remedy .remedy-hint').hidden", 8000);
  const hintInfo = await ev("({ hint: (document.querySelector('#thread .quiz-remedy .remedy-hint')||{}).textContent, btn: document.querySelector('#thread .quiz-remedy .remedy-btn').textContent, req: window.__hintReq })");
  const aiBeforeRoadFu = await ev("document.querySelectorAll('#thread .msg.ai').length");
  await ev("document.querySelectorAll('#thread .quiz-remedy .remedy-btn')[1].click()");
  const followOk = await waitFor("document.querySelectorAll('#thread .msg.ai').length === " + (aiBeforeRoadFu + 1) + " && (() => { const rows=document.querySelectorAll('#thread .msg.ai'); const last=rows[rows.length-1]; return /hydrogen bonds lock water/.test((last.querySelector('.ai-text')||{}).textContent || ''); })()", 5000);
  const followInfo = await ev(`(() => { const rows=[...document.querySelectorAll('#thread .msg.ai')]; const last=rows[rows.length-1]; const users=[...document.querySelectorAll('#thread .msg.user')]; return { follow: (last.querySelector('.ai-text')||{}).textContent, body: window.__followupBody, btn: (document.querySelectorAll('#thread .quiz-remedy .remedy-btn')[1]||{}).textContent, aiCount: rows.length, userText: (users[users.length-1].querySelector('.bubble')||{}).textContent, oldInline: !!document.querySelector('#thread .remedy-followup') }; })()`);
  await sleep(350);
  const savedAns = await ev("(async () => { const d = await (await fetch('/api/sessions/qa-road-1')).json(); const m = d.messages.find(x => x.quiz); return m ? m.quiz_answer : null; })()");
  await ev("window.fetch = window.__qaOrigFetch;");
  const dbQuiz = dbRun("import json,history_db as h; d=h.get_session_with_messages('qa-road-1'); m=[x for x in d['messages'] if x.get('quiz')][0]; print(json.dumps({'answer': m['quiz_answer']}))");
  check('Wrong quiz answer locks the chosen Guessed confidence, shows the remediation panel, uses the cached hint ladder and a mocked explain-my-mistake follow-up',
    wrong.chosen === '0' && wrong.answered && /Not quite\. The correct answer is B\./.test(wrong.feedback) && wrong.remedyHidden === false && wrong.confLocked && wrong.confOn === 'guess' && /Get a hint/.test(wrong.hintBtn || '') && /Explain my mistake/.test(wrong.followBtn || '') &&
    hintOk && /Hint 1 of 4/.test(hintInfo.hint || '') && /takes up more space|solid water/.test(hintInfo.hint || '') && hintInfo.btn === 'Another hint (1 of 4)' && hintInfo.req && hintInfo.req.rung === 1 &&
    followOk && /hydrogen bonds lock water/.test(followInfo.follow || '') && followInfo.body && followInfo.body.session_id === 'qa-road-1' && followInfo.body.message_id === seeded.assistant && followInfo.btn === 'Explain it another way' && followInfo.aiCount === aiBeforeRoadFu + 1 && /^Explain my mistake on:/.test(followInfo.userText || '') && followInfo.oldInline === false,
    JSON.stringify({ wrong: { chosen: wrong.chosen, feedback: wrong.feedback.slice(0, 80), katex: wrong.katex, remedyHidden: wrong.remedyHidden, confLocked: wrong.confLocked, confOn: wrong.confOn, hintBtn: wrong.hintBtn, followBtn: wrong.followBtn }, hintOk, hintInfo, followOk, followBody: followInfo.body, followText: (followInfo.follow || '').slice(0, 80) }));
  check('answered quiz state is saved in PostgreSQL (wrong answer 0) and hydrates back from the session API',
    savedAns === 0 && /"answer": 0/.test(dbQuiz), JSON.stringify({ savedAns, dbQuiz }));

  // practice blocks: cloze check, shortanswer check, worked step reveal + check
  await ev("(() => { const ins = document.querySelectorAll('#thread .lb-cloze-card .pr-blank'); ins[0].value = 'mass'; ins[1].value = 'volume'; ins.forEach(i => i.dispatchEvent(new Event('input', {bubbles:true}))); document.querySelector('#thread .lb-cloze-card .pr-cloze-check').click(); })()");
  const clozeOk = await waitFor("/Correct/.test((document.querySelector('#thread .lb-cloze-card .pr-result')||{}).textContent || '')", 6000);
  const clozeInfo = await ev("({ res: (document.querySelector('#thread .lb-cloze-card .pr-result')||{}).textContent, inputs: [...document.querySelectorAll('#thread .lb-cloze-card .pr-blank')].map(i => ({ v: i.value, c: i.className, d: i.disabled })), exp: (document.querySelector('#thread .lb-cloze-card .pr-explanation')||{}).textContent })");
  await ev("(() => { const i = document.querySelector('#thread .lb-shortanswer-card .pr-short-input'); i.value = '1000 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); document.querySelector('#thread .lb-shortanswer-card .pr-short-check').click(); })()");
  const shortOk = await waitFor("/Correct/.test((document.querySelector('#thread .lb-shortanswer-card .pr-result')||{}).textContent || '')", 6000);
  const shortInfo = await ev("({ res: (document.querySelector('#thread .lb-shortanswer-card .pr-result')||{}).textContent, disabled: document.querySelector('#thread .lb-shortanswer-card .pr-short-input').disabled && document.querySelector('#thread .lb-shortanswer-card .pr-short-check').disabled, exp: (document.querySelector('#thread .lb-shortanswer-card .pr-explanation')||{}).textContent, hintBtn: !!document.getElementById('prShortHint') })");
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-step').click()"); await sleep(130);
  const workStep1 = await ev("({ steps: document.querySelectorAll('#thread .lb-worked-card .pr-step').length, btn: document.querySelector('#thread .lb-worked-card .pr-worked-step').textContent })");
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-hint').click()"); await sleep(100);
  await ev("document.querySelector('#thread .lb-worked-card .pr-worked-hint').click()"); await sleep(120);
  const workHint = await ev("({ hints: document.querySelectorAll('#thread .lb-worked-card .pr-hint-line').length, btn: document.querySelector('#thread .lb-worked-card .pr-worked-hint').textContent, disabled: document.querySelector('#thread .lb-worked-card .pr-worked-hint').disabled })");
  await ev("(() => { const i = document.querySelector('#thread .lb-worked-card .pr-worked-input'); i.value = '2 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); document.querySelector('#thread .lb-worked-card .pr-worked-check').click(); })()");
  const workWrong = await waitFor("document.querySelector('#thread .lb-worked-card .pr-result') && /Not quite/.test(document.querySelector('#thread .lb-worked-card .pr-result').textContent) && !document.querySelector('#thread .lb-worked-card .pr-worked-input').disabled", 5000);
  await ev("(() => { const i = document.querySelector('#thread .lb-worked-card .pr-worked-input'); i.value = '500 kg/m3'; i.dispatchEvent(new Event('input', {bubbles:true})); document.querySelector('#thread .lb-worked-card .pr-worked-check').click(); })()");
  const workedOk = await waitFor("/Correct/.test((document.querySelector('#thread .lb-worked-card .pr-result')||{}).textContent || '') && document.querySelectorAll('#thread .lb-worked-card .pr-step').length === 3", 6000);
  const workInfo = await ev("({ res: (document.querySelector('#thread .lb-worked-card .pr-result')||{}).textContent, steps: document.querySelectorAll('#thread .lb-worked-card .pr-step').length, disabled: document.querySelector('#thread .lb-worked-card .pr-worked-input').disabled && document.querySelector('#thread .lb-worked-card .pr-worked-check').disabled, stepBtn: document.querySelector('#thread .lb-worked-card .pr-worked-step').textContent, exp: (document.querySelector('#thread .lb-worked-card .pr-explanation')||{}).textContent, hints: document.querySelectorAll('#thread .lb-worked-card .pr-hint-line').length })");
  // reopen to check hydration of practice states
  await ev("newChat()"); await sleep(250);
  await openSession('qa-road-1'); await sleep(700);
  const hydrated = await ev("({ clozeRes: (document.querySelector('#thread .lb-cloze-card .pr-result')||{}).textContent, clozeDisabled: [...document.querySelectorAll('#thread .lb-cloze-card .pr-blank')].every(i => i.disabled), clozeVals: [...document.querySelectorAll('#thread .lb-cloze-card .pr-blank')].map(i => i.value), shortDisabled: document.querySelector('#thread .lb-shortanswer-card .pr-short-input').disabled, shortRes: (document.querySelector('#thread .lb-shortanswer-card .pr-result')||{}).textContent, workedDisabled: document.querySelector('#thread .lb-worked-card .pr-worked-input').disabled, workedSteps: document.querySelectorAll('#thread .lb-worked-card .pr-step').length, workedVals: document.querySelector('#thread .lb-worked-card .pr-worked-input').value, quizAnswered: document.querySelector('#thread .quiz').classList.contains('answered'), quizChosen: document.querySelector('#thread .quiz').dataset.chosen, remedyHidden: document.querySelector('#thread .quiz-remedy').hidden, remedyHints: document.querySelectorAll('#thread .quiz-remedy .remedy-hint').length })");
  check('Active practice blocks grade server side: cloze fills all blanks, short answer accepts units, worked solution reveals steps progressively and retries wrong answers',
    clozeOk && /Correct\. All 2 blanks are right\./.test(clozeInfo.res || '') && clozeInfo.inputs.every(i => /is-correct/.test(i.c) && i.d) && shortOk && shortInfo.disabled && /Correct\./.test(shortInfo.res || '') && /1000 kg\/m3/.test(shortInfo.exp || '') &&
    workStep1.steps === 1 && /Reveal next step \(1 of 3\)/.test(workStep1.btn || '') && workHint.hints === 2 && workHint.btn === 'All hints shown' && workHint.disabled && workWrong && workedOk && workInfo.steps === 3 && workInfo.disabled && workInfo.exp && workInfo.hints === 2, JSON.stringify({ clozeInfo, shortInfo, workStep1, workHint, workWrong, workedOk, workInfo }));
  check('Practice progress persists per message and hydrates on reopen: solved blocks stay disabled with results and quiz stays answered with remedy shown',
    hydrated.clozeDisabled && hydrated.clozeVals.join('|') === 'mass|volume' && /Correct/.test(hydrated.clozeRes || '') && hydrated.shortDisabled && /Correct/.test(hydrated.shortRes || '') && hydrated.workedDisabled && hydrated.workedSteps === 3 && hydrated.workedVals === '500 kg/m3' &&
    hydrated.quizAnswered && hydrated.quizChosen === '0' && hydrated.remedyHidden === false, JSON.stringify(hydrated));

  // ── 11. Listen queue (mocked /api/tts for deterministic playback) ────
  await ev(`(() => {
    window.__qaRealFetch = window.fetch;
    window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
    const wav = (() => { const n = 64000; const buf = new ArrayBuffer(44 + n); const dv = new DataView(buf); const w = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
      w(0, 'RIFF'); dv.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt '); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, 16000, true); dv.setUint32(28, 32000, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true); w(36, 'data'); dv.setUint32(40, n, true); let bin = ''; const u8 = new Uint8Array(buf); for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]); return btoa(bin); })();
    window.__ttsCalls = [];
    window.fetch = function(url, opts) { const u = String(url); if (u.indexOf('/api/tts') === 0) { window.__ttsCalls.push(u); const segs = [{ i: 0, text: 'Density compares mass to volume.', start: 0.0, end: 0.6 }, { i: 1, text: 'Ice floats because it is less dense.', start: 0.6, end: 1.2 }]; return Promise.resolve(new Response(JSON.stringify({ ok: true, audio_b64: wav, audio_sec: 1.2, tts_sec: 0.01, cached: false, speed: 1, segments: segs, text: 'Density compares mass to volume. Ice floats because it is less dense.' }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return window.__qaRealFetch.apply(this, arguments); };
    return true;
  })()`);
  await ev("document.querySelector('#thread .msg.ai .reply-listen').click()");
  const listenPlaying = await waitFor("ZivoListen.state().playing === true", 5000);
  const listen0 = await ev("({ state: ZivoListen.state(), barHidden: document.getElementById('listenBar').hidden, title: document.getElementById('listenTitle').textContent, count: document.getElementById('listenCount').textContent, caption: document.getElementById('listenCaption').textContent, play: document.getElementById('listenPlay').textContent, calls: window.__ttsCalls.slice(), paused: (() => { const b = document.getElementById('listenPlay'); b.click(); const s = ZivoListen.state(); return { playing: s.playing, paused: s.paused, label: b.textContent }; })() })");
  await ev("document.getElementById('listenPlay').click()"); await sleep(180);
  const listenResumed = await ev("({ s: ZivoListen.state(), label: document.getElementById('listenPlay').textContent })");
  await ev("openHistorySession('qa-road-2')"); await sleep(900);
  await ev("document.querySelector('#thread .msg.ai .reply-queue').click()"); await sleep(200);
  const listenQueue = await ev("({ state: ZivoListen.state(), count: document.getElementById('listenCount').textContent })");
  await ev("document.getElementById('listenNext').click()"); await sleep(500);
  const listenNext = await ev("({ state: ZivoListen.state(), count: document.getElementById('listenCount').textContent })");
  await ev("document.getElementById('listenClose').click()"); await sleep(160);
  const listenClosed = await ev("({ hidden: document.getElementById('listenBar').hidden, cls: document.body.classList.contains('has-listen-bar'), count: ZivoListen.state().count, playing: ZivoListen.state().playing })");
  await ev("window.fetch = window.__qaRealFetch; window.__ZIVO_DISABLE_CLIENT_TTS__ = false;");
  check('Listen plays a reply through the cached TTS endpoint, shows a read-along caption and queue bar, supports pause/resume, queue add, next item and close',
    listenPlaying && listen0.barHidden === false && /density/i.test(listen0.title || '') && listen0.count === '1 of 1' && /Density compares mass to volume/.test(listen0.caption || '') && listen0.play === 'Pause' && listen0.calls.length >= 1 && /message_id=/.test(listen0.calls[0]) &&
    listen0.paused.playing === false && listen0.paused.paused === true && listen0.paused.label === 'Resume' && listenResumed.s.playing === true && listenResumed.label === 'Pause' && listenQueue.state.count === 2 && listenQueue.count === '1 of 2' && listenNext.state.count === 2 && listenNext.count === '2 of 2' && listenNext.state.index === 1 &&
    listenClosed.hidden && !listenClosed.cls && listenClosed.count === 0 && !listenClosed.playing, JSON.stringify({ listen0: { title: listen0.title, count: listen0.count, caption: listen0.caption, play: listen0.play, calls: listen0.calls, paused: listen0.paused }, listenResumed, listenQueue: { count: listenQueue.count, playing: listenQueue.state.playing }, listenNext: { count: listenNext.count, playing: listenNext.state.playing }, listenClosed }));

  // ── 12. Regenerate (mocked /api/chat) + Branch (real fork) ───────────
  await openSession('qa-road-1'); await sleep(500);
  await ev("document.querySelector('#thread .msg.ai .reply-regen').click()"); await sleep(180);
  const regenRow = await ev("({ rows: document.querySelectorAll('#thread .regen-row').length, presets: [...document.querySelectorAll('#thread .regen-row .regen-btn')].map(b => b.textContent) })");
  await ev("document.querySelector('#thread .regen-row .regen-btn.is-cancel').click()"); await sleep(120);
  const regenCancel = await ev("document.querySelectorAll('#thread .regen-row').length === 0");
  await ev(`(() => {
    window.__regenFetch = window.fetch; window.__regenBody = null;
    window.fetch = function(url, opts) { const u = String(url); if (u.indexOf('/api/chat') === 0) { window.__regenBody = JSON.parse((opts && opts.body) || '{}'); return new Promise(function(resolve) { setTimeout(function() { resolve(new Response(JSON.stringify({ ok: true, session_id: 'qa-road-1', transcript: window.__regenBody.text || '', reply: 'Short version: density is mass divided by volume.', quiz: null, diagram: null, blocks: [], sources: [], review_items: [], assistant_message_id: window.__regenBody.regenerate_message_id, user_message_id: 11, session_title: 'Explain density with the ice example.', reasoning_effort: 'high', reasoning_why: 'regenerate', reasoning_mode: 'regenerate', regenerated: true, regenerated_message_id: window.__regenBody.regenerate_message_id, preset: window.__regenBody.preset, speech_timing: null }), { status: 200, headers: { 'Content-Type': 'application/json' } })); }, 120); }); } return window.__regenFetch.apply(this, arguments); };
    return true;
  })()`);
  await ev("document.querySelector('#thread .msg.ai .reply-regen').click()"); await sleep(150);
  await ev("[...document.querySelectorAll('#thread .regen-row .regen-btn')].find(b => b.textContent === 'Simpler').click()");
  const regenDone = await waitFor("!document.querySelector('#thread .msg.ai.is-regenerating') && /Short version: density is mass divided by volume\./.test(document.querySelector('#thread .msg.ai:last-child .ai-text').textContent) && document.querySelectorAll('#thread .msg.ai').length === 1", 6000);
  const regenInfo = await ev("({ body: window.__regenBody, text: (document.querySelector('#thread .msg.ai:last-child .ai-text')||{}).textContent, rows: document.querySelectorAll('#thread .msg.ai').length, regenRows: document.querySelectorAll('.regen-row').length, hasRegenBtn: !!document.querySelector('#thread .msg.ai:last-child .reply-regen'), quiz: !!document.querySelector('#thread .msg.ai:last-child .quiz') })");
  await ev("window.fetch = window.__regenFetch;");
  check('Regenerate shows preset buttons, cancels cleanly and with a mocked /api/chat replaces the latest reply in place with preset Simpler and the same message id',
    regenRow.rows === 1 && regenRow.presets.length === 5 && regenRow.presets.slice(0, 4).join(',') === 'Retry,Simpler,With an example,Go deeper' && regenCancel &&
    regenDone && regenInfo.body && regenInfo.body.regenerate_message_id === seeded.assistant && regenInfo.body.preset === 'simpler' && /Short version: density/.test(regenInfo.text || '') && regenInfo.rows === 1 && regenInfo.regenRows === 0 && regenInfo.hasRegenBtn && regenInfo.quiz === false, JSON.stringify({ regenRow, regenCancel, regenInfo: { body: regenInfo.body, text: (regenInfo.text || '').slice(0, 70), rows: regenInfo.rows, regenRows: regenInfo.regenRows, hasRegenBtn: regenInfo.hasRegenBtn, quiz: regenInfo.quiz } }));

  // Branch from the reply (real fork); note our mocked /api/chat replaced the reply, still 1 turn fork copies turn 1
  const sessionsBefore = await ev("(async () => (await (await fetch('/api/sessions')).json()).sessions.length)()");
  await ev("document.querySelector('#thread .msg.ai:last-child .reply-fork').click()");
  const forkOk = await waitFor("location.hash.indexOf('#chat=') === 0 && /branch/.test(document.getElementById('topbarTitle').textContent || '')", 6000);
  await sleep(700);
  const forkInfo = await ev("(async () => { const d = await (await fetch('/api/sessions')).json(); const cur = d.sessions.find(s => s.id === sessionId); return { hash: location.hash, title: document.getElementById('topbarTitle').textContent, msgs: document.querySelectorAll('#thread .msg').length, parent: cur ? cur.parent_session_id : null, forkTurn: cur ? cur.fork_turn_index : null, sessions: d.sessions.length, active: activeHistoryId === sessionId }; })()");
  check('Branch creates a new forked chat from the answer turn and opens it with copied messages',
    forkOk && forkInfo.parent === 'qa-road-1' && forkInfo.forkTurn === 1 && forkInfo.msgs === 2 && forkInfo.sessions === sessionsBefore + 1 && forkInfo.active && /branch/i.test(forkInfo.title || ''), JSON.stringify({ sessionsBefore, forkInfo }));

  // ── 13. Teach menu (persona + goal) persists on the chat ────────────
  await ev("document.getElementById('teachBtn').click()"); await sleep(300);
  const teachOpen = await ev("({ hidden: document.getElementById('teachMenu').hidden, expanded: document.getElementById('teachBtn').getAttribute('aria-expanded'), opts: [...document.querySelectorAll('#teachMenu .teach-opt')].map(o => o.dataset.persona + ':' + o.querySelector('b').textContent), goals: [...document.querySelectorAll('#goalSpaceSelect option')].map(o => o.textContent), checked: (document.querySelector('#teachMenu .teach-opt[aria-checked=true]')||{}).getAttribute ? document.querySelector('#teachMenu .teach-opt[aria-checked=true]').dataset.persona : '', styleBtn: document.getElementById('teachBtn').textContent })");
  await ev("document.querySelector('#teachMenu .teach-opt[data-persona=exam]').click()"); await sleep(350);
  await ev("(() => { const s = document.getElementById('goalSpaceSelect'); s.value = String(" + id.goal + "); s.dispatchEvent(new Event('change', {bubbles:true})); })()"); await sleep(450);
  const teachState = await ev("ZivoTeach.state()");
  const teachPersist = await ev("(async () => { const d = await (await fetch('/api/sessions/' + encodeURIComponent(sessionId))).json(); return { persona: d.persona, goal: d.goal_space ? d.goal_space.name : null }; })()");
  const teachBtnAfter = await ev("({ text: document.getElementById('teachBtn').textContent, cls: document.getElementById('teachBtn').className, aria: document.getElementById('teachBtn').getAttribute('aria-label') })");
  await ev("document.getElementById('teachClose').click()"); await sleep(150);
  const teachClosed = await ev("document.getElementById('teachMenu').hidden");
  check('Teaching style menu lists five personas and goal spaces; choosing Exam coach + a goal persists on the chat via PATCH and updates the Style pill',
    !teachOpen.hidden && teachOpen.expanded === 'true' && teachOpen.opts.length === 5 && teachOpen.opts[2] === 'exam:Exam coach' && teachOpen.goals.includes('No goal space') && teachOpen.goals.includes('Biology final') && teachOpen.goals.includes('QA chemistry goal') &&
    teachState.persona === 'exam' && teachState.goalSpaceId === id.goal && teachPersist.persona === 'exam' && teachPersist.goal === 'Biology final' && teachBtnAfter.cls.includes('is-custom') && /Exam/.test(teachBtnAfter.text || '') && teachClosed, JSON.stringify({ teachOpen, teachState, teachPersist, teachBtnAfter, teachClosed }));

  // ── 14. Pins + sidebar message search + highlight ────────────────────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"tutor\"]').click()"); await sleep(500);
  const pinRows = await ev("[...document.querySelectorAll('.history-item')].map(h => ({ id: h.dataset.id, pinned: h.classList.contains('is-pinned'), title: (h.querySelector('.history-title')||{}).textContent, pin: !!h.querySelector('.history-pin') }))");
  await ev("(() => { const row = [...document.querySelectorAll('.history-item')].find(h => h.dataset.id === 'qa-road-2'); const b = row && row.querySelector('.history-pin'); if (b) b.click(); })()");
  const pinOk = await waitFor("(() => { const first = document.querySelector('.history-item'); return first && first.dataset.id === 'qa-road-2' && first.classList.contains('is-pinned'); })()", 5000);
  const pinState = await ev("({ first: (() => { const h = document.querySelector('.history-item'); return { id: h.dataset.id, pinned: h.classList.contains('is-pinned'), pressed: h.querySelector('.history-pin').getAttribute('aria-pressed'), label: h.querySelector('.history-pin').getAttribute('aria-label') }; })(), pinnedCount: document.querySelectorAll('.history-item.is-pinned').length })");
  // message search in sidebar: term only inside message content
  await ev("(() => { const s = document.getElementById('historySearch'); s.focus(); s.value = 'floats because'; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const hitOk = await waitFor("document.querySelectorAll('#historyList .history-hit').length >= 1", 6000);
  const hitInfo = await ev("({ hits: [...document.querySelectorAll('#historyList .history-hit')].map(h => ({ session: h.dataset.hitSession, msg: h.dataset.hitMessage, kind: h.dataset.kind, text: h.textContent })), groups: [...document.querySelectorAll('#historyList .history-group-title')].map(g => g.textContent) })");
  await ev("document.querySelector('#historyList .history-hit[data-hit-session=\"qa-road-1\"]').click()");
  const hitOpen = await waitFor("document.body.dataset.page === 'tutor' && document.querySelector('#thread .msg.is-flash-hit') !== null", 6000);
  const hitOpenInfo = await ev("({ page: document.body.dataset.page, highlight: !!document.querySelector('#thread .msg.is-flash-hit'), flashId: (document.querySelector('#thread .msg.is-flash-hit')||{}).dataset ? document.querySelector('#thread .msg.is-flash-hit').dataset.messageId : '', activeId: activeHistoryId, search: document.getElementById('historySearch').value })");
  await ev("(() => { const s = document.getElementById('historySearch'); s.value = ''; s.dispatchEvent(new Event('input', {bubbles:true})); })()"); await sleep(250);
  check('Sidebar pins persist and reorder chats (pinned first with pressed state); sidebar message search lists content hits and opening one deep-links and highlights the matching message',
    pinRows.every(r => r.pin) && pinOk && pinState.first.id === 'qa-road-2' && pinState.first.pinned && pinState.first.pressed === 'true' && /Unpin/.test(pinState.first.label || '') &&
    hitOk && hitInfo.hits.some(h => h.session === 'qa-road-1' && h.kind === 'chat' && /floats because|ice floats/i.test(h.text)) && hitOpen && hitOpenInfo.highlight && /^[0-9]+$/.test(hitOpenInfo.flashId || ''), JSON.stringify({ pinState, hitInfo, hitOpenInfo }));

  // ── 15. Palette: new commands + ?message search ─────────────────────
  await ev("openCmdk()"); await sleep(250);
  const pal0 = await ev("({ items: getCmdkItems().length, rows: document.querySelectorAll('#cmdkList .cmdk-item').length, titles: [...document.querySelectorAll('#cmdkList .cmdk-item b')].map(b => b.textContent), hasSources: getCmdkItems().some(i => i.title === 'Sources'), hasPractice: getCmdkItems().some(i => i.title === 'Practice hub'), hasReview: getCmdkItems().some(i => i.title === 'Open review room'), hasBackup: getCmdkItems().some(i => i.title === 'Create a backup now') })");
  await ev("(() => { const i = document.getElementById('cmdkInput'); i.focus(); i.value = '?floats'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const palSearch = await waitFor("document.querySelectorAll('#cmdkList .cmdk-item').length >= 1 && /Messages/.test(document.getElementById('cmdkList').textContent)", 6000);
  const pal1 = await ev("({ group: (document.querySelector('#cmdkList .cmdk-group')||{}).textContent, rows: [...document.querySelectorAll('#cmdkList .cmdk-item')].map(r => r.textContent.slice(0, 90)), activeDesc: document.getElementById('cmdkInput').getAttribute('aria-activedescendant'), inputVal: document.getElementById('cmdkInput').value })");
  await ev("(() => { const i = document.getElementById('cmdkInput'); i.value = '?zzzznotfound'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const palEmpty = await waitFor("/No messages match/.test(document.getElementById('cmdkList').textContent || '')", 5000);
  await ev("closeCmdk(false)");
  check('Command palette adds Sources, Practice hub, review/listen/hands-free/backup/search actions and ?query searches message contents with Enter opening the hit',
    pal0.items === 34 && pal0.rows === 34 && pal0.hasSources && pal0.hasPractice && pal0.hasReview && pal0.hasBackup && palSearch && pal1.group === 'Messages' && pal1.rows.some(t => /floats because|ice floats/i.test(t)) && pal1.activeDesc === 'cmdk-opt-0' && pal1.inputVal === '?floats' && palEmpty, JSON.stringify({ pal0: { items: pal0.items, rows: pal0.rows, hasSources: pal0.hasSources, hasPractice: pal0.hasPractice, hasReview: pal0.hasReview, hasBackup: pal0.hasBackup }, pal1, palEmpty }));

  // ── 16. Settings: delete confirmations (typed) + delete chats ───────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"settings\"]').click()"); await sleep(1100);
  const del0 = await ev("({ chatsDisabled: document.getElementById('dataDeleteChatsBtn').disabled, allDisabled: document.getElementById('dataDeleteAllBtn').disabled, pruneDisabled: document.getElementById('dataPruneBtn').disabled })");
  await ev("(() => { const i = document.getElementById('dataDeleteChatsConfirm'); i.value = 'delete all'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const del1 = await ev("document.getElementById('dataDeleteChatsBtn').disabled");
  await ev("(() => { const i = document.getElementById('dataDeleteChatsConfirm'); i.value = 'DELETE ALL CHATS'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const del2 = await ev("({ chatsDisabled: document.getElementById('dataDeleteChatsBtn').disabled, allDisabled: document.getElementById('dataDeleteAllBtn').disabled, pruneDisabled: document.getElementById('dataPruneBtn').disabled })");
  await ev("(() => { const i = document.getElementById('dataDeleteAllConfirm'); i.value = 'DELETE EVERYTHING'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const del3 = await ev("document.getElementById('dataDeleteAllBtn').disabled");
  await ev("document.getElementById('dataDeleteChatsBtn').click()");
  const delChatsOk = await waitFor("/All chats deleted/.test((document.getElementById('dataPanelStatus')||{}).textContent || '')", 9000);
  await sleep(500);
  const afterDel = await ev("(async () => { const s = await (await fetch('/api/data/summary')).json(); const p = await (await fetch('/api/profile')).json(); return { status: (document.getElementById('dataPanelStatus')||{}).textContent, sessions: s.database.counts.sessions, documents: s.database.counts.documents, profile: p.profile.name, goals: document.querySelectorAll('#goalList .goal-row').length }; })()");
  check('Delete buttons require exact typed confirmations; Delete all chats removes chats, packs, exams and plan while keeping documents, profile and goal spaces',
    del0.chatsDisabled && del0.allDisabled && del1 === true && del2.chatsDisabled === false && del2.allDisabled === true && del3 === false && delChatsOk && afterDel.sessions === 0 && afterDel.documents === 2 && afterDel.profile === 'Asha' && afterDel.goals >= 2 && /documents were kept/i.test(afterDel.status || ''), JSON.stringify({ del0, del1, del2, del3, afterDel }));

  // ── 17. Retired offline shell ───────────────────────────────────────
  await load('light');
  await sleep(250);
  const retired = await ev("(async () => { const sw = await fetch('/sw.js', { cache: 'no-store' }); const off = await fetch('/offline.html', { cache: 'no-store' }); let reg = null; try { reg = navigator.serviceWorker ? await navigator.serviceWorker.getRegistration() : null; } catch (e) {} return { sw: sw.status, off: off.status, reg: !!reg, banner: !!document.getElementById('offlineBanner'), text: document.body.textContent.indexOf('Zivo is offline') >= 0 }; })()");
  check('Offline shell is removed: offline assets return 404, no service worker is registered and no offline UI is rendered',
    retired.sw === 404 && retired.off === 404 && !retired.reg && !retired.banner && !retired.text, JSON.stringify(retired));

  // ── Cleanup: reset test DB seed rows (leave DB clean for other suites) ──
  try { await ev("(async () => { localStorage.clear(); return true; })()"); } catch (e) {}
  dbRun(TRUNCATE);
  const realErrors = errors.filter(e => !/ERR_INTERNET_DISCONNECTED|Failed to fetch|NetworkError|Load failed|offline/i.test(String(e)));
  const realConsole = consoleErrors.filter(e => !/ERR_INTERNET_DISCONNECTED|Failed to fetch|NetworkError|Load failed|net::ERR/i.test(String(e)));
  check('no uncaught page exceptions or console errors across the roadmap QA', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), consoleErrors: realConsole.slice(0, 4), ignoredOffline: consoleErrors.length - realConsole.length }));
  console.log('\nROADMAP SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  ws.close();
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('ROADMAP QA FATAL', e); process.exit(2); });
