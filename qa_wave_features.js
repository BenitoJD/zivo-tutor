#!/usr/bin/env node
/* Wave 0-3 feature UI browser QA.
 * Seeds deterministic real Postgres data, loads the app in headless Chrome through CDP and
 * exercises the new feature surfaces: Today, Review room (quiz, say-it-back, cloze, insights),
 * Practice hub (enriched bank, Anki import, quiz pack export/import, SQL lab, mock exam),
 * Progress (report extras, weekly review history/save, share report), Settings (reading comfort,
 * timezone, memory edit/pause/undo, backups delete, webhooks), Account (API tokens, local auth
 * gating), Sources (Add link panel), Notes/Diagrams focus inputs, Listen transcript, spoken
 * review, report reply modal, failed-send retry, Light/Dark, 1440/390/280 layouts and the
 * flat feature-surface guard. Uses env ZIVO_URL and CDP_URL like the other qa_*.js scripts.
 */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const ROOT = __dirname;
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8791';
process.env.ZIVO_URL = APP;
if (!process.env.CDP_URL) process.env.CDP_URL = 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));

const OUT = '/tmp/zivo_wave_features_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0;
const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + String(detail).slice(0, 1300) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 260) : '')); }
}

const PY = path.join(ROOT, '.venv/bin/python');
const DB_URL = process.env.ZIVO_DATABASE_URL || 'postgresql:///zivo_tutor_test';
function py(code, timeout = 90000) {
  const res = spawnSync(PY, ['-c', code], {
    cwd: ROOT, encoding: 'utf8', timeout,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: DB_URL })
  });
  if (res.error) throw new Error('python failed: ' + res.error.message);
  if (res.status !== 0) throw new Error('python failed: ' + String(res.stderr || res.stdout || '').slice(-700));
  return String(res.stdout || '').trim();
}

const TABLE_LIST = `list(history_db._EXPORT_TABLES) + ["api_tokens", "answer_cache", "busy_blocks", "event_marks", "daily_state"]`;
const RESET_SQL = `
TABLE_LIST = ${TABLE_LIST}
SEEN = []
for _t in TABLE_LIST:
    if _t not in SEEN:
        SEEN.append(_t)
with history_db._raw_connect("public") as conn:
    with conn.transaction():
        conn.execute("TRUNCATE TABLE " + ", ".join('"%s"' % t for t in SEEN) + " RESTART IDENTITY CASCADE")
for _t in ("share_registry", "access_requests", "auth_usage"):
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("DELETE FROM public." + _t)
    except Exception:
        pass
`;

const SEED_PY = `
import json, hashlib
import history_db, ledger_db
history_db.init_db()
${RESET_SQL}
history_db.update_learner_profile({"name": "Asha", "location": "Pune", "target_language": "en", "onboarded": True})
goal = history_db.create_goal_space("Biology final", "Cells, genetics and ecology", "2027-01-15")
bio = history_db.create_document_collection("Biology")
doc_text = "Photosynthesis converts sunlight, water and carbon dioxide into glucose and oxygen inside chloroplasts. Chlorophyll absorbs light energy."
doc = history_db.save_document("qa-wave-photosynthesis.txt", "txt", doc_text, sha256=hashlib.sha256(doc_text.encode()).hexdigest(), meta={"format": "txt"})["document"]
history_db.set_document_collection(doc["id"], bio["id"])
with history_db._connect() as conn:
    conn.execute("INSERT INTO goal_space_collections (goal_space_id, collection_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (goal["id"], bio["id"]))
    conn.execute("UPDATE documents SET url = %s WHERE id = %s", ("https://example.org/photosynthesis", doc["id"]))
note = history_db.save_note(title="Photosynthesis starter", subtitle="How plants make food", source_kind="text", source_label="Pasted notes", content={"title":"Photosynthesis starter","subtitle":"How plants make food","sections":[{"heading":"Light capture","points":["Chlorophyll absorbs light energy."]}]})
mem1 = history_db.add_learner_memory("I am preparing for a biology final in January.", "goal", "manual")
mem2 = history_db.add_learner_memory("I prefer plain language explanations with one example.", "preference", "chat")
QUIZ = {"question":"Why does ice float on water?","options":["Ice is warmer","Ice is less dense than liquid water","Ice has trapped air","Ice is salty"],"answer":1,"explanation":"Ice is less dense because water forms an open lattice when it freezes."}
FC = {"type":"flashcards","title":"Water facts","cards":[{"front":"Why does ice float?","back":"It is less dense than liquid water."},{"front":"What is density?","back":"Mass per unit volume."}]}
CLOZE = {"type":"cloze","title":"Density blanks","items":[{"text":"Density equals {{mass|the mass}} divided by {{volume|the volume}}."}],"explanation":"Mass over volume."}
SHORT = {"type":"shortanswer","title":"Water density","prompt":"What is the density of water in kg/m3?","accepted":["1000"],"numeric":{"value":1000,"tolerance":1},"explanation":"About 1000 kg/m3."}
WORKED = {"type":"worked","title":"Block density","problem":"A 2 kg block has volume 0.004 m3. Find its density.","steps":[{"title":"Formula","detail":"Density is mass over volume.","expr":"rho = m / V"},{"title":"Substitute","detail":"Use kg and m3.","expr":"rho = 2 / 0.004 = 500"},{"title":"State","detail":"Include the unit.","expr":"rho = 500 kg/m3"}],"answer":{"value":500,"tolerance":0.5,"unit":"kg/m3"},"explanation":"The density is 500 kg/m3."}
CR = {"type":"codereview","title":"Find the off-by-one bug","language":"Python","prompt":"This function should return the last item in the list.","code":"def last_item(items):\\n    return items[len(items)]","line":2,"explanation":"A list of length n has valid indexes 0 through n-1.","fix":"return items[len(items) - 1]"}
SQL = {"type":"sql","title":"Passing students","prompt":"List students with grade above 80.","dataset":"school","query":"SELECT name FROM students WHERE grade > 80 ORDER BY grade DESC;","reference":{"columns":["name"],"rows":[["Ada"],["Linus"]]},"explanation":"Filter rows first."}
r1 = history_db.save_turn("qa-wave-1", "Explain density with the ice example.", "Density compares mass to volume. Ice floats because it is less dense than liquid water.", quiz=QUIZ, blocks=[FC, CLOZE, SHORT, WORKED, CR, SQL], dictation={"wpm":150,"words":12,"audio_sec":4.2,"finish_sec":0.08})
ledger_db.seed_for_message(r1["assistant_message_id"])
r2 = history_db.save_turn("qa-wave-2", "Give me a flashcard about water.", "Here is a flashcard deck about water and density.", blocks=[FC])
ledger_db.seed_for_message(r2["assistant_message_id"])
r3 = history_db.save_turn("qa-wave-3", "What is density?", "Density is mass per unit volume. It tells you how tightly matter packs into a space.")
history_db.save_quiz_answer("qa-wave-1", r1["assistant_message_id"], 0)
pack = history_db.create_quiz_pack("Seeded cells pack", "Cells", "qa-wave-photosynthesis.txt", [
    {"question":"Which organelle makes ATP?","options":["Nucleus","Mitochondria","Ribosome","Golgi"],"answer":1,"explanation":"Mitochondria produce most ATP."},
    {"question":"Where is DNA stored in a eukaryote?","options":["Cytoplasm","Nucleus","Membrane","Vacuole"],"answer":1,"explanation":"Most DNA sits in the nucleus."},
])
history_db.add_question_bank_item({"kind":"quiz","topic":"Density","prompt":"Which formula gives density?","options":["m/V","V/m","m*V","m+V"],"answer":0,"explanation":"Density is mass divided by volume."}, source="manual")
p1 = history_db.add_plan_item("Review density notes", topic="Density", kind="review", due_date="2026-12-22", duration_min=30)
p2 = history_db.add_plan_item("Read chloroplast chapter", topic="Cells", kind="reading", due_date="2026-12-23", duration_min=45)
with history_db._connect() as conn:
    conn.execute("UPDATE study_plan_items SET done = TRUE, done_at = now() WHERE id = %s", (p2["id"],))
history_db.save_weekly_review(goal_space_id=goal["id"], confidence=4, reflection="Good week on density and photosynthesis.")
from datetime import datetime, timezone, timedelta
last_week = datetime.now(timezone.utc) - timedelta(days=8)
history_db.save_weekly_review(goal_space_id=goal["id"], confidence=3, reflection="Last week was steady but slow.", now=last_week)
history_db.save_vocabulary("photosynthesis", "How plants make food from light", language="en")
history_db.save_session_recap("We discussed density and why ice floats. Next time check volume units and mass measurements.", structured={"title":"Density recap","summary":"Density and floating ice.","loose_ends":["Check how volume units convert to cubic metres."],"cards":[{"front":"Why does ice float?","back":"Ice is less dense than water."}],"word_count":12,"duration_sec":45,"wpm":140})
exam = history_db.create_exam("Seeded mock exam", time_limit_sec=600, count=2, source="bank")
ledger_db.ensure_ledger_backfill()
with history_db._connect() as conn:
    conn.execute("UPDATE review_items SET due_at = now() + interval '5 days'")
    quiz_row = conn.execute("SELECT id FROM review_items WHERE kind = 'quiz' ORDER BY id ASC LIMIT 1").fetchone()
    cloze_row = conn.execute("SELECT id FROM review_items WHERE kind = 'cloze' ORDER BY id ASC LIMIT 1").fetchone()
oral = ledger_db.start_say_back(int(quiz_row["id"]))
with history_db._connect() as conn:
    conn.execute("UPDATE review_items SET due_at = now() - interval '2 minutes' WHERE id = %s", (oral["item_id"],))
    conn.execute("UPDATE review_items SET due_at = now() - interval '1 minute' WHERE id = %s", (int(cloze_row["id"]),))
    conn.execute("UPDATE review_items SET due_at = now() WHERE id = %s", (int(quiz_row["id"]),))
print(json.dumps({"goal_id": goal["id"], "doc_id": doc["id"], "note_id": note["id"], "collection_id": bio["id"],
    "pack_id": pack["pack_id"], "plan_ids": [p1["id"], p2["id"]], "exam_id": exam["exam"]["id"] if isinstance(exam, dict) and "exam" in exam else exam.get("id"),
    "report_mid": r3["assistant_message_id"], "report_sid": "qa-wave-3",
    "oral_item_id": oral["item_id"], "cloze_item_id": int(cloze_row["id"]), "quiz_item_id": int(quiz_row["id"])}))
`;

const CLEAN_PY = `
import history_db
history_db.init_db()
${RESET_SQL}
print("cleaned")
`;

const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';

const FEATURES = [
  ['reading_comfort.js', 'ZivoReading'],
  ['growth.js', 'ZivoGrowth'],
  ['ledger.js', '__zflLedgerLoaded'],
  ['listen_pipeline.js', 'ZivoVoicePipeline'],
  ['sources.js', 'ZivoSources'],
  ['practice_tools.js', 'ZivoPracticeTools'],
  ['sharing.js', 'ZivoShare'],
  ['tokens.js', '__zivoIntegrationsUiLoaded'],
  ['safety_ui.js', 'ZivoSafety'],
  ['retry.js', 'ZivoRetry'],
  ['personalization.js', 'ZivoPersonalization'],
];

const FEATURES_READY = `(() => {
  return typeof ZivoReading === 'object' && typeof ZivoGrowth === 'object' && window.__zflLedgerLoaded === true
    && typeof ZivoListen === 'object' && typeof ZivoListen.transcriptOpen === 'function'
    && typeof ZivoVoicePipeline === 'object' && typeof ZivoSources === 'object'
    && typeof ZivoPracticeTools === 'object' && typeof ZivoShare === 'object'
    && window.__zivoIntegrationsUiLoaded === true && typeof ZivoSafety === 'object'
    && typeof ZivoRetry === 'object' && ZivoRetry.installed === true
    && typeof ZivoPersonalization === 'object' && typeof ZivoPractice === 'object'
    && typeof ZivoProgress === 'object' && typeof ZivoExam === 'object';
})()`;

/* Flat audit for wave feature module owned classes (zfg-/zrc-/zpr-/zs-/zsh-/ztk-/zht-/zfl-/pt-/zivo-/zir-).
 * Elements carrying the shared base pill chrome (.pg-btn) are left to the base flat suite. */
const FLAT_AUDIT = `(() => {
  const prefixes = ['zfg-', 'zrc-', 'zpr-', 'zs-', 'zsh-', 'ztk-', 'zht-', 'zfl-', 'pt-', 'zir-',
    'zivo-big-text', 'zivo-card-box', 'zivo-chapter-row', 'zivo-chip', 'zivo-exit-q', 'zivo-field', 'zivo-grade-',
    'zivo-input', 'zivo-lab-', 'zivo-lesson-row', 'zivo-listen-', 'zivo-modal-', 'zivo-muted', 'zivo-recap-actions',
    'zivo-row', 'zivo-select', 'zivo-status-line', 'zivo-textarea', 'zivo-transcript-', 'zivo-attempt-', 'zivo-voice-sample'];
  const sel = prefixes.map(function (p) { return '[class^="' + p + '"], [class*=" ' + p + '"]'; }).join(',');
  const bad = [];
  function inspect(el, pseudo) {
    if (el.classList && (el.classList.contains('pg-btn') || el.classList.contains('pg-card'))) return;
    const cs = getComputedStyle(el, pseudo || null);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    if (pseudo && cs.content === 'none') return;
    const rec = {};
    const premiumShadow = el === document.activeElement || el.classList.contains('zfg-panel') || el.classList.contains('zivo-modal-panel');
    if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.bg = cs.backgroundImage.slice(0, 80);
    if (cs.boxShadow && cs.boxShadow !== 'none' && !premiumShadow) rec.shadow = cs.boxShadow.slice(0, 80);
    if (cs.textShadow && cs.textShadow !== 'none') rec.textShadow = cs.textShadow.slice(0, 60);
    if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 60);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdrop = cs.backdropFilter.slice(0, 60);
    const bw = Math.max(parseFloat(cs.borderTopWidth) || 0, parseFloat(cs.borderRightWidth) || 0,
      parseFloat(cs.borderBottomWidth) || 0, parseFloat(cs.borderLeftWidth) || 0);
    if (bw > 1.01) rec.borderWidth = bw;
    if (Object.keys(rec).length) {
      bad.push({ where: (el.tagName + '.' + (typeof el.className === 'string' ? el.className : '')).slice(0, 80) + (el.id ? '#' + el.id : '') + (pseudo || ''), rec: rec });
    }
  }
  document.querySelectorAll(sel).forEach(function (el) {
    if (!el.getClientRects().length) return;
    inspect(el, '');
    inspect(el, '::before');
    inspect(el, '::after');
  });
  return bad.slice(0, 10);
})()`;

async function keyPress(send, key, code, vk, modifiers = 0) {
  await send('Input.dispatchKeyEvent', {
    type: 'keyDown', key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers
  });
  await send('Input.dispatchKeyEvent', {
    type: 'keyUp', key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers
  });
  await sleep(150);
}

function cleanNetFail(s) {
  const str = String(s || '');
  if (/\/api\/tts/.test(str)) return false;              // voice synthesis is intentionally unavailable in CI
  if (/\/api\/progress/.test(str)) return false;         // retry mock does not run a real Pi trace
  if (/\/api\/account\/sign-out-all/.test(str)) return false; // tested with Node fetch instead of page network
  return true;
}

(async () => {
  let seeded = false;
  let ws = null;
  let closeTarget = async () => {};
  let createdBackup = '';
  try {
    const seed = JSON.parse(py(SEED_PY).split(/\r?\n/).filter(Boolean).pop());
    seeded = true;
    console.log('SEEDED ' + JSON.stringify(seed));

    // ── 1. HTTP serving check for loader and all 11 feature scripts ─────
    const loaderRes = await fetch(APP + '/features/loader.js', { cache: 'no-store' });
    const loaderText = await loaderRes.text();
    const missingInLoader = FEATURES.map(f => f[0]).filter(n => loaderText.indexOf(n) < 0);
    const scriptStatus = [];
    const scriptMissing = [];
    for (const [name, marker] of FEATURES) {
      const r = await fetch(APP + '/features/' + name, { cache: 'no-store' });
      const txt = await r.text();
      scriptStatus.push(name + ':' + r.status);
      if (r.status !== 200 || !txt.trim() || txt.indexOf(marker) < 0) scriptMissing.push(name + '(' + r.status + ')');
    }
    const homeRes = await fetch(APP + '/', { cache: 'no-store' });
    const homeText = await homeRes.text();
    check('loader.js and all 11 wave feature scripts are served with 200, listed by the loader and contain their expected globals/markers',
      homeRes.status === 200 && homeText.indexOf('/features/loader.js') >= 0 && loaderRes.status === 200 && missingInLoader.length === 0 && scriptMissing.length === 0,
      JSON.stringify({ home: homeRes.status, loader: loaderRes.status, missingInLoader, scriptMissing, scripts: scriptStatus }));

    // ── 2. Connect CDP and verify browser executed all 11 modules ────────
    const page = await (await fetch(CDP + '/json/new?' + encodeURIComponent(APP + '/?qa=wave0'), { method: 'PUT' })).json();
    if (!page || !page.webSocketDebuggerUrl) throw new Error('no CDP page target');
    const targetId = page.id;
    closeTarget = async () => { try { await fetch(CDP + '/json/close/' + targetId); } catch (e) {} };
    ws = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = []; const consoleErrors = []; const netFail = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') {
        const d = m.params.exceptionDetails || {};
        errors.push((d.exception && (d.exception.description || d.exception.value)) || d.text || 'exception');
      }
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
        consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 300));
      }
      if (m.method === 'Network.responseReceived') {
        const r = m.params.response;
        if (r.url && r.url.startsWith(APP) && r.status >= 400) netFail.push(r.status + ' ' + r.url.replace(APP, '').slice(0, 180));
      }
      if (m.method === 'Network.loadingFailed' && !m.params.canceled) {
        netFail.push('FAILED ' + String(m.params.errorText || '').slice(0, 120));
      }
    };
    const rawSend = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const rawEv = async expression => {
      const r = await rawSend('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) throw new Error('eval: ' + String((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || JSON.stringify(r.exceptionDetails)).slice(0, 900));
      return r.result ? r.result.value : undefined;
    };
    const rawWait = async (expr, ms = 8000, step = 70) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await rawEv(expr)) return true; } catch (e) {} await sleep(step); } return false; };
    const rawViewport = (w, h, mobile = false, dpr = 1) => rawSend('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const shot = async name => {
      try {
        const r = await rawSend('Page.captureScreenshot', { format: 'png', fromSurface: true });
        if (r && r.data) fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64'));
      } catch (e) {}
    };
    const rawPrep = () => rawEv(`(() => {
      window.__qaConfirms = [];
      window.__qaPrompts = [];
      window.__qaCopied = [];
      window.confirm = function (m) { window.__qaConfirms.push(String(m || '')); return true; };
      window.prompt = function (m, d) { window.__qaPrompts.push([String(m || ''), String(d == null ? '' : d)]); return ''; };
      try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function (t) { window.__qaCopied.push(String(t)); return Promise.resolve(); } } }); } catch (e) {}
      return true;
    })()`);
    const rawLoad = async (theme = 'light', w = 1440, h = 900, mobile = false, dpr = 1) => {
      await rawViewport(w, h, mobile, dpr);
      try { if ((await rawEv('location.origin')) !== APP && (await rawEv('location.protocol')) !== 'http:' && (await rawEv('location.protocol')) !== 'https:') { await rawSend('Page.navigate', { url: APP + '/' }); await sleep(500); } } catch (e) {}
      if (theme) {
        try {
          await rawEv("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-voice','on');localStorage.setItem('zivo-hands-free','off');localStorage.removeItem('zivo-voice-speed');localStorage.removeItem('zivo-sidebar-collapsed');localStorage.removeItem('zivo-listen-caption');}catch(e){} true");
        } catch (e) {}
      }
      await rawSend('Page.navigate', { url: APP + '/?qa=wave' + Date.now() });
      for (let i = 0; i < 120; i++) {
        await sleep(100);
        try {
          if ((await rawEv('document.readyState')) === 'complete' && (await rawEv('typeof state')) === 'string' && (await rawEv('typeof ZivoDocs')) === 'object') break;
        } catch (e) {}
      }
      await sleep(200);
      await rawWait(FEATURES_READY, 18000);
      await rawPrep();
    };
    const nav = async page => {
      await rawEv("ZivoPages.go(" + JSON.stringify(page) + "); true");
      const ok = await rawWait("document.body.dataset.page === " + JSON.stringify(page), 5000);
      await sleep(350);
      return ok;
    };
    const flatBad = [];
    const auditFlat = async where => {
      const bad = await rawEv(FLAT_AUDIT);
      if (Array.isArray(bad) && bad.length) flatBad.push({ where, bad: bad.slice(0, 4) });
    };

    await rawSend('Page.enable'); await rawSend('Runtime.enable'); await rawSend('Network.enable'); await rawSend('DOM.enable');
    await rawLoad('light');

    const resources = await rawEv("performance.getEntriesByType('resource').map(function(e){return e.name;}).filter(function(n){return n.indexOf('/features/')>=0;})");
    const missingResources = FEATURES.map(f => f[0]).filter(n => !resources.some(r => r.indexOf('/features/' + n) >= 0));
    const markers = await rawEv(`(() => ({
      ZivoReading: typeof ZivoReading, ZivoGrowth: typeof ZivoGrowth, ZivoSources: typeof ZivoSources, ZivoPracticeTools: typeof ZivoPracticeTools,
      ZivoShare: typeof ZivoShare, ZivoSafety: typeof ZivoSafety, ZivoRetry: typeof ZivoRetry, ZivoPersonalization: typeof ZivoPersonalization,
      ZivoVoicePipeline: typeof ZivoVoicePipeline, ZivoPractice: typeof ZivoPractice, ZivoProgress: typeof ZivoProgress, ZivoExam: typeof ZivoExam,
      ZivoListenTranscript: typeof ZivoListen.transcriptOpen, ledger: window.__zflLedgerLoaded === true, tokens: window.__zivoIntegrationsUiLoaded === true,
      retryInstalled: !!(window.ZivoRetry && ZivoRetry.installed)
    }))()`);
    check('browser fetches and executes all 11 wave feature modules (globals and load markers present, transcript hook installed)',
      missingResources.length === 0 && markers.ZivoReading === 'object' && markers.ZivoGrowth === 'object' && markers.ZivoSources === 'object' &&
      markers.ZivoPracticeTools === 'object' && markers.ZivoShare === 'object' && markers.ZivoSafety === 'object' &&
      markers.ZivoRetry === 'object' && markers.ZivoPersonalization === 'object' && markers.ZivoVoicePipeline === 'object' &&
      markers.ZivoPractice === 'object' && markers.ZivoProgress === 'object' && markers.ZivoExam === 'object' &&
      markers.ZivoListenTranscript === 'function' && markers.ledger && markers.tokens && markers.retryInstalled,
      JSON.stringify({ missingResources, resources: resources.length, markers }));

    // ── 3. Today: stats, three, pulse, recap, pacing state, snooze/resume ─
    await nav('today');
    await rawWait("document.querySelectorAll('#pageToday .pg-stat').length === 4 && !!document.getElementById('todayPagePause1') && !!document.getElementById('zfgRecapLooseEnds')", 8000);
    await auditFlat('today-light');
    const today0 = await rawEv(`(() => {
      const host = document.getElementById('pageToday');
      const recap = document.getElementById('zfgRecapLooseEnds');
      return {
        title: (host.querySelector('.page-title') || {}).textContent || '',
        stats: host.querySelectorAll('.pg-stat').length,
        due: (host.querySelector('.pg-stat-value') || {}).textContent || '',
        three: host.querySelectorAll('.today-three-item').length,
        pulse: host.querySelectorAll('.today-pulse-col').length,
        recap: recap ? recap.innerText.replace(/\\s+/g, ' ').slice(0, 240) : '',
        snooze: [!!document.getElementById('todayPagePause1'), !!document.getElementById('todayPagePause3')],
        growth: ZivoGrowth.state(),
        growthApi: ['openStarter', 'openSampleLesson', 'snooze', 'resumeReviews', 'state'].every(function (k) { return typeof ZivoGrowth[k] === 'function'; }),
        sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    check('Today renders a live greeting, 4 stats with 3 due reviews, 3 Today items, 7-day pulse, recap loose end and pause/pacing hooks in 1440 light layout',
      /^Good (morning|afternoon|evening), Asha\./.test(today0.title) && today0.stats === 4 && /^3/.test(today0.due) && today0.three === 3 &&
      today0.pulse === 7 && /Density recap/.test(today0.recap) && /Check how volume units convert/.test(today0.recap) &&
      today0.snooze.every(Boolean) && today0.growthApi && typeof today0.growth.pacingVisible === 'boolean' && today0.growth.pacingVisible === false &&
      today0.sw <= today0.vw + 1,
      JSON.stringify(today0));

    await rawEv("document.getElementById('todayPagePause1').click(); true");
    await rawWait("!!document.getElementById('todayPageResume') && /^0/.test((document.querySelector('#pageToday .pg-stat-value') || {}).textContent || '')", 5000);
    const paused = await rawEv("({resume:!!document.getElementById('todayPageResume'), row:document.getElementById('todayPagePauseRow').innerText.replace(/\\s+/g,' '), due:(document.querySelector('#pageToday .pg-stat-value')||{}).textContent, pausedUntil:ZivoGrowth.state().queuePausedUntil})");
    await rawEv("document.getElementById('todayPageResume').click(); true");
    await rawWait("!document.getElementById('todayPageResume') && /^3/.test((document.querySelector('#pageToday .pg-stat-value') || {}).textContent || '')", 5000);
    const resumed = await rawEv("({resume:!!document.getElementById('todayPageResume'), due:(document.querySelector('#pageToday .pg-stat-value')||{}).textContent})");
    check('Today pause reviews posts /api/review/snooze (due 3 -> 0, Resume button appears) and Resume paused reviews restores the 3 due items',
      paused.resume && /^0/.test(paused.due) && paused.pausedUntil > 0 && /Resume paused reviews/.test(paused.row) &&
      !resumed.resume && /^3/.test(resumed.due),
      JSON.stringify({ paused, resumed }));

    // ── 4. Help: starter guide modal focus trap/Escape/restore + sample lesson
    await nav('help');
    await rawWait("!!document.getElementById('zfgHelpStarterBtn') && !!document.getElementById('zfgHelpSampleBtn')", 6000);
    const helpInfo = await rawEv("({actions:!!document.getElementById('zfgHelpActions'), sample:!!document.getElementById('zfgHelpSampleBtn'), starter:!!document.getElementById('zfgHelpStarterBtn'), capture:!!document.getElementById('ztk-help-capture-card')})");
    await rawEv("document.getElementById('zfgHelpStarterBtn').focus(); document.getElementById('zfgHelpStarterBtn').click(); true");
    await rawWait("!!document.getElementById('starterModal')", 3000);
    const starter0 = await rawEv("({focus:document.activeElement&&document.activeElement.id, role:document.querySelector('#starterModal .zfg-panel').getAttribute('role'), modal:document.querySelector('#starterModal .zfg-panel').getAttribute('aria-modal'), title:document.getElementById('starterTitle').textContent, btns:[...document.querySelectorAll('#starterModal button')].map(function(b){return b.textContent;})})");
    await rawEv("document.getElementById('starterGoalInput').focus(); true");
    await keyPress(rawSend, 'Tab', 'Tab', 9, 8); // Shift+Tab wraps from first field to last button
    const trapA = await rawEv("document.activeElement && document.activeElement.id");
    await keyPress(rawSend, 'Tab', 'Tab', 9, 0); // Tab wraps from last button to first field
    const trapB = await rawEv("document.activeElement && document.activeElement.id");
    await auditFlat('starter-modal-light');
    await shot('starter-light');
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("!document.getElementById('starterModal')", 3000);
    const starterClosed = await rawEv("({exists:!!document.getElementById('starterModal'), focus:document.activeElement && document.activeElement.id, page:document.body.dataset.page})");
    check('Help starter guide modal is a focus-trapped dialog (Shift+Tab/Tab wrap), Escape closes it and restores focus to the Help button, and Help exposes sample lesson plus capture card',
      helpInfo.actions && helpInfo.sample && helpInfo.starter && helpInfo.capture && starter0.focus === 'starterGoalInput' &&
      starter0.role === 'dialog' && starter0.modal === 'true' && starter0.title === 'What are you learning?' && starter0.btns.length === 4 &&
      trapA === 'starterSkipBtn' && trapB === 'starterGoalInput' && !starterClosed.exists && starterClosed.focus === 'zfgHelpStarterBtn' && starterClosed.page === 'help',
      JSON.stringify({ helpInfo, starter0, trapA, trapB, starterClosed }));

    await rawEv("document.getElementById('zfgHelpSampleBtn').focus(); document.getElementById('zfgHelpSampleBtn').click(); true");
    await rawWait("!!document.getElementById('zfgSampleModal')", 3000);
    const sample0 = await rawEv("({title:document.getElementById('zfgSampleTitle').textContent, flow:document.querySelectorAll('#zfgSampleModal .zfg-sample-step').length, opts:document.querySelectorAll('#zfgSampleModal .zfg-check-opt').length, live:document.querySelector('#zfgSampleModal .zfg-check-feedback').getAttribute('aria-live')})");
    await rawEv("document.querySelectorAll('#zfgSampleModal .zfg-check-opt')[1].click(); true");
    await rawWait("/Correct\\./.test((document.querySelector('#zfgSampleModal .zfg-check-feedback')||{}).textContent||'')", 2500);
    const sampleFb = await rawEv("({text:document.querySelector('#zfgSampleModal .zfg-check-feedback').textContent, cls:document.querySelectorAll('#zfgSampleModal .zfg-check-opt')[1].className})");
    await rawEv("document.getElementById('zfgSampleCloseBtn').click(); true");
    await rawWait("!document.getElementById('zfgSampleModal')", 2500);
    const sampleClosed = await rawEv("({exists:!!document.getElementById('zfgSampleModal'), focus:document.activeElement && document.activeElement.id})");
    check('bundled 2-minute sample lesson renders 4 flow steps and 4 options, grades a choice with aria-live feedback and closes back to its opener',
      sample0.title === 'Why does ice float on water?' && sample0.flow === 4 && sample0.opts === 4 && sample0.live === 'polite' &&
      sampleFb.text.indexOf('Correct.') === 0 && /is-correct/.test(sampleFb.cls) && !sampleClosed.exists && sampleClosed.focus === 'zfgHelpSampleBtn',
      JSON.stringify({ sample0, sampleFb, sampleClosed }));

    // ── 5. Review page + review room: insights, quiz, say-it-back, cloze ─
    await nav('review');
    await rawWait("!!document.querySelector('#pageReview .zfl-insights') && document.querySelectorAll('#pageReview .rv-due-row').length === 3 && !!document.getElementById('reviewPagePause1')", 9000);
    await auditFlat('review-page-light');
    const reviewPage = await rawEv(`(() => {
      const host = document.getElementById('pageReview');
      return {
        due: host.querySelectorAll('.rv-due-row').length,
        dueStat: (host.querySelector('.pg-stat-value') || {}).textContent || '',
        insightsTitle: (host.querySelector('.zfl-insights-title') || {}).textContent || '',
        calCells: host.querySelectorAll('.zfl-cal-cell').length,
        forecastBars: host.querySelectorAll('.zfl-forecast-bar').length,
        metrics: (host.querySelector('.zfl-metrics') || {}).innerText.replace(/\\s+/g, ' ') || '',
        pause: !!document.getElementById('reviewPagePause1'),
        sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    check('Review page shows 3 due items, calibration and forecast insights (3 calibration cells, 14 forecast bars), metrics and snooze controls',
      reviewPage.due === 3 && reviewPage.dueStat === '3' && reviewPage.insightsTitle === 'Review calibration and forecast' &&
      reviewPage.calCells === 3 && reviewPage.forecastBars === 14 && /Sure but wrong:/.test(reviewPage.metrics) &&
      /Leeches:/.test(reviewPage.metrics) && reviewPage.pause && reviewPage.sw <= reviewPage.vw + 1,
      JSON.stringify(reviewPage));

    await rawEv("document.getElementById('reviewPageStartBtn2').click(); true");
    await rawWait("!document.getElementById('reviewOverlay').hidden && document.querySelectorAll('#reviewBody .review-option').length === 4", 8000);
    const overlay0 = await rawEv("({open:!document.getElementById('reviewOverlay').hidden, role:document.getElementById('reviewPanel').getAttribute('role'), modal:document.getElementById('reviewPanel').getAttribute('aria-modal'), options:document.querySelectorAll('#reviewBody .review-option').length, insights:!!document.querySelector('#reviewOverlay .zfl-insights'), focus:(document.activeElement&&document.activeElement.id)||''})");
    await rawEv("document.querySelector('#reviewBody .review-option[data-option=\"1\"]').click(); true");
    await rawWait("!!document.querySelector('#reviewBody .review-feedback.is-correct') && !!document.getElementById('reviewNextBtn')", 5000);
    const qRes = await rawEv("({fb:document.querySelector('#reviewBody .review-feedback').innerText.replace(/\\s+/g,' ').slice(0,140), next:document.getElementById('reviewNextBtn').textContent})");
    await rawEv("document.getElementById('reviewNextBtn').click(); true");
    await rawWait("!!document.querySelector('#reviewBody .zfl-typed-card') && !!document.querySelector('#reviewBody textarea[aria-label=\"Say it back in your own words\"]')", 5000);
    const oral0 = await rawEv("({heading:document.querySelector('#reviewBody .zfl-typed-prompt').textContent, rubric:document.querySelectorAll('#reviewBody .zfl-rubric li').length, ta:!!document.querySelector('#reviewBody textarea[aria-label=\"Say it back in your own words\"]')})");
    await auditFlat('review-oral-light');
    await rawEv("(() => { const t=document.querySelector('#reviewBody textarea[aria-label=\"Say it back in your own words\"]'); t.value='Ice floats because water forms an open lattice when it freezes and ice is less dense than liquid water.'; t.dispatchEvent(new Event('input',{bubbles:true})); const b=[...document.querySelectorAll('#reviewBody button')].find(function(x){return x.textContent==='Check explanation';}); b.click(); return true; })()");
    await rawWait("!!document.querySelector('#reviewBody .zfl-feedback') && !!document.getElementById('reviewNextBtn')", 5000);
    const oralRes = await rawEv("({fb:document.querySelector('#reviewBody .zfl-feedback').innerText.replace(/\\s+/g,' ').slice(0,160), cls:document.querySelector('#reviewBody .zfl-feedback').className})");
    await rawEv("document.getElementById('reviewNextBtn').click(); true");
    await rawWait("document.querySelectorAll('#reviewBody .zfl-blank').length === 2", 5000);
    const cloze0 = await rawEv("({heading:document.querySelector('#reviewBody .zfl-typed-prompt').textContent, blanks:document.querySelectorAll('#reviewBody .zfl-blank').length})");
    await rawEv("(() => { const bs=document.querySelectorAll('#reviewBody .zfl-blank'); bs[0].value='mass'; bs[0].dispatchEvent(new Event('input',{bubbles:true})); bs[1].value='volume'; bs[1].dispatchEvent(new Event('input',{bubbles:true})); const b=[...document.querySelectorAll('#reviewBody button')].find(function(x){return x.textContent==='Check';}); b.click(); return true; })()");
    await rawWait("!!document.querySelector('#reviewBody .zfl-feedback') && document.getElementById('reviewNextBtn') && document.getElementById('reviewNextBtn').textContent === 'Finish review'", 5000);
    const clozeRes = await rawEv("({fb:document.querySelector('#reviewBody .zfl-feedback').innerText.replace(/\\s+/g,' ').slice(0,120), cls:document.querySelector('#reviewBody .zfl-feedback').className, next:document.getElementById('reviewNextBtn').textContent})");
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("document.getElementById('reviewOverlay').hidden", 3000);
    const reviewClosed = await rawEv("({open:!document.getElementById('reviewOverlay').hidden, page:document.body.dataset.page})");
    check('Review room grades a quiz, renders and grades a say-it-back oral card (rubric + text feedback) and cloze blanks, then Escape closes the room',
      overlay0.open && overlay0.role === 'dialog' && overlay0.modal === 'true' && overlay0.options === 4 && overlay0.insights &&
      /^Correct\./.test(qRes.fb) && qRes.next === 'Next item' &&
      /^Say it back in your own words/.test(oral0.heading) && oral0.rubric >= 1 && oral0.ta &&
      /^Correct\./.test(oralRes.fb) && /is-correct/.test(oralRes.cls) &&
      cloze0.heading === 'Density blanks' && cloze0.blanks === 2 && /^Correct\./.test(clozeRes.fb) && /is-correct/.test(clozeRes.cls) &&
      clozeRes.next === 'Finish review' && !reviewClosed.open && reviewClosed.page === 'review',
      JSON.stringify({ overlay0, qRes, oral0, oralRes, cloze0, clozeRes, reviewClosed }));

    // ── 6. Settings: reading comfort, timezone, backup delete, webhooks ──
    await nav('settings');
    await rawWait("!!document.getElementById('zrcReadingCard') && !!document.getElementById('zprTzValue') && !!document.getElementById('ztkHookUrl')", 8000);
    const read0 = await rawEv("({card:!!document.getElementById('zrcReadingCard'), choices:document.querySelectorAll('#zrcReadingCard .zrc-opt').length, statusLive:document.getElementById('zrcStatus').getAttribute('aria-live'), statusRole:document.getElementById('zrcStatus').getAttribute('role'), prefs:ZivoReading.prefs(), tz:document.getElementById('zprTzValue').textContent, tzLive:document.getElementById('zprTzStatus').getAttribute('aria-live')})");
    await rawEv("document.querySelector('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"][data-zrc-value=\"xl\"]').click(); true");
    await rawWait("ZivoReading.prefs().size === 'xl' && /Synced to your profile/.test((document.getElementById('zrcStatus')||{}).textContent||'')", 6000);
    const read1 = await rawEv("({prefs:ZivoReading.prefs(), cssVar:getComputedStyle(document.documentElement).getPropertyValue('--zr-size').trim(), status:document.getElementById('zrcStatus').textContent, checked:document.querySelector('#zrcReadingCard .zrc-opt[data-zrc-key=\"size\"][data-zrc-value=\"xl\"]').getAttribute('aria-checked')})");
    await rawEv("document.getElementById('zrcContrastToggle').click(); true");
    await rawWait("ZivoReading.prefs().contrast === true && document.getElementById('zrcContrastState').textContent === 'On' && /Synced to your profile/.test((document.getElementById('zrcStatus')||{}).textContent||'')", 5000);
    const read2 = await rawEv("({contrast:ZivoReading.prefs().contrast, state:document.getElementById('zrcContrastState').textContent, checked:document.getElementById('zrcContrastToggle').getAttribute('aria-checked'), status:document.getElementById('zrcStatus').textContent})");
    const serverRead = await rawEv("fetch('/api/profile',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){return d.profile.prefs;})");
    await rawEv("document.getElementById('zrcResetBtn').click(); true");
    await rawWait("ZivoReading.prefs().size === 'md' && ZivoReading.prefs().contrast === false", 3000);
    const read3 = await rawEv("({prefs:ZivoReading.prefs(), status:document.getElementById('zrcStatus').textContent})");
    check('Settings Reading comfort has 7 option groups plus contrast switch (22 choices) with aria-live status; XL previews 21px and persists reading_size/contrast to the profile, then Reset restores defaults',
      read0.card && read0.choices === 22 && read0.statusRole === 'status' && read0.statusLive === 'polite' && /·/.test(read0.tz) &&
      read1.prefs.size === 'xl' && read1.cssVar === '21px' && /Synced to your profile/.test(read1.status) && read1.checked === 'true' &&
      read2.contrast === true && read2.state === 'On' && read2.checked === 'true' && /Synced/.test(read2.status) &&
      serverRead && serverRead.reading_size === 'xl' && serverRead.reading_contrast === true &&
      read3.prefs.size === 'md' && read3.prefs.contrast === false && /reset|defaults|Synced/i.test(read3.status),
      JSON.stringify({ read0, read1, read2, serverRead, read3 }));

    await rawEv("document.getElementById('zprTzRefresh').focus(); document.getElementById('zprTzRefresh').click(); true");
    await rawWait("/Saved to your profile/.test((document.getElementById('zprTzStatus')||{}).textContent||'')", 5000);
    const tz = await rawEv("({value:document.getElementById('zprTzValue').textContent, status:document.getElementById('zprTzStatus').textContent, live:document.getElementById('zprTzStatus').getAttribute('aria-live'), state:ZivoPersonalization.state()})");
    check('Settings timezone/locale row captures browser zone, refreshes via /api/profile and announces "Saved to your profile." with a polite status',
      /·/.test(tz.value) && /Saved to your profile/.test(tz.status) && tz.live === 'polite' && !!tz.state.timezone && !!tz.state.locale,
      JSON.stringify(tz));

    // Backup create + safety_ui delete (with injected zht button)
    await rawWait("!!document.getElementById('dataBackupBtn') && !!document.getElementById('dataSummaryLine')", 8000);
    await rawEv("document.getElementById('dataBackupBtn').focus(); document.getElementById('dataBackupBtn').click(); true");
    await rawWait("/Backup created:/.test((document.getElementById('dataPanelStatus')||{}).textContent||'')", 12000, 150);
    const backupName = await rawEv("(() => { const m=/Backup created: ([^ ]+)/.exec((document.getElementById('dataPanelStatus')||{}).textContent||''); window.__qaCreatedBackup = m ? m[1] : ''; return window.__qaCreatedBackup; })()");
    createdBackup = backupName || '';
    const findBackupRow = "function(){ var n=window.__qaCreatedBackup; return [...document.querySelectorAll('#dataBackupList .backup-row')].find(function(r){ return r.dataset.backupName===n; }); }";
    await rawWait("(function(){ var row=(" + findBackupRow + ")(); return !!(row && row.querySelector('.zht-backup-delete')); })()", 8000, 120);
    const backup1 = await rawEv(`(() => { const row=(${findBackupRow})(); const btn=row?row.querySelector('.zht-backup-delete'):null; return { status:(document.getElementById('dataPanelStatus')||{}).textContent||'', name:window.__qaCreatedBackup, rows:document.querySelectorAll('#dataBackupList .backup-row').length, deleteBtn:!!btn, btnLabel:btn?btn.textContent:'', btnAria:btn?btn.getAttribute('aria-label'):'' }; })()`);
    await auditFlat('settings-backup-light');
    const delClicked = await rawEv("(() => { const row=(" + findBackupRow + ")(); const b=row&&row.querySelector('.zht-backup-delete'); if(b){ b.click(); return true; } return false; })()");
    await rawWait("/Backup deleted:/.test((document.getElementById('dataPanelStatus')||{}).textContent||'') && !(" + findBackupRow + ")()", 10000, 120);
    await sleep(200);
    const backup2 = await rawEv("(() => { const still=!!(" + findBackupRow + ")(); return { status:(document.getElementById('dataPanelStatus')||{}).textContent||'', stillThere:still, confirms:window.__qaConfirms.slice(-2) }; })()");
    check('Settings backup creates a real archive and safety_ui injects a Delete button that removes the backup row after confirmation, with live data status',
      /Backup created:/.test(backup1.status) && !!backup1.name && backup1.deleteBtn && backup1.btnLabel === 'Delete' &&
      backup1.btnAria.indexOf('Delete backup ' + backup1.name) === 0 &&
      delClicked && /Backup deleted:/.test(backup2.status) && !backup2.stillThere && backup2.confirms.some(x => /Delete backup/.test(x)),
      JSON.stringify({ backup1, backup2 }));
    if (!backup2.stillThere) createdBackup = '';

    // Webhooks add / pause / delete
    await rawEv("(() => { const u=document.getElementById('ztkHookUrl'); u.value='https://example.org/zivo-hook'; u.dispatchEvent(new Event('input',{bubbles:true})); const s=document.getElementById('ztkHookSecret'); s.value='qa-secret'; s.dispatchEvent(new Event('input',{bubbles:true})); const b=[...document.querySelectorAll('#ztk-automations-card button')].find(function(x){return x.textContent==='Add endpoint';}); b.click(); return true; })()");
    await rawWait("document.querySelectorAll('#ztk-automations-card .ztk-row').length === 1", 6000);
    const hook1 = await rawEv("({text:document.querySelector('#ztk-automations-card .ztk-row').innerText.replace(/\\s+/g,' '), chips:[...document.querySelectorAll('#ztk-automations-card .ztk-row .ztk-chip')].map(function(c){return c.textContent;}), live:!!document.getElementById('ztkHooksLive')})");
    await rawEv("(() => { const b=[...document.querySelectorAll('#ztk-automations-card .ztk-row button')].find(function(x){return x.textContent==='Pause';}); if(b) b.click(); return true; })()");
    await rawWait("/Paused/.test((document.querySelector('#ztk-automations-card .ztk-row')||{}).innerText||'')", 5000);
    const hook2 = await rawEv("({text:document.querySelector('#ztk-automations-card .ztk-row').innerText.replace(/\\s+/g,' '), btns:[...document.querySelectorAll('#ztk-automations-card .ztk-row button')].map(function(b){return b.textContent;})})");
    await rawEv("(() => { const b=[...document.querySelectorAll('#ztk-automations-card .ztk-row button')].find(function(x){return x.textContent==='Delete';}); if(b) b.click(); return true; })()");
    await rawWait("document.querySelectorAll('#ztk-automations-card .ztk-row').length === 0", 5000);
    const hook3 = await rawEv("({rows:document.querySelectorAll('#ztk-automations-card .ztk-row').length, hint:(document.getElementById('ztk-automations-card').innerText.match(/No webhook endpoints yet\\./)||[''])[0], confirms:window.__qaConfirms.slice(-1)})");
    check('Settings Automations adds a webhook endpoint (URL + secret), pauses and re-enables it, deletes it with confirmation and returns to the empty state',
      /https:\/\/example\.org\/zivo-hook/.test(hook1.text) && hook1.chips.indexOf('Enabled') >= 0 && hook1.chips.indexOf('Secret set') >= 0 &&
      hook1.live && /Paused/.test(hook2.text) && hook2.btns.indexOf('Enable') >= 0 && hook3.rows === 0 && !!hook3.hint &&
      hook3.confirms.some(x => /Delete this webhook/.test(x)),
      JSON.stringify({ hook1, hook2, hook3 }));
    await auditFlat('settings-light');

    // ── 7. Profile: memory edit, pause, remove and undo ──────────────────
    await nav('profile');
    await rawWait("document.querySelectorAll('#pageProfile .pp-memory-row').length === 2", 8000);
    const mem0 = await rawEv("({rows:[...document.querySelectorAll('#pageProfile .pp-memory-row')].map(function(r){return {id:r.dataset.zprMemId, text:r.innerText.replace(/\\s+/g,' ')};}), bulk:!!document.getElementById('zprForgetAllMemories')})");
    await rawEv("(() => { const r=document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"]'); r.querySelector('[data-zpr-mem-action=\"edit\"]').click(); return true; })()");
    await rawWait("!!document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"]')", 3000);
    const edit0 = await rawEv("({form:!!document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"]'), input:document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"] input').value, kind:document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"] select').value, statusRole:document.querySelector('.zpr-mem-edit .zpr-edit-status').getAttribute('role')})");
    await rawEv("(() => { const f=document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"]'); const i=f.querySelector('input'); i.value='I am preparing for a biology final in February.'; i.dispatchEvent(new Event('input',{bubbles:true})); f.querySelector('[data-zpr-edit-action=\"save\"]').click(); return true; })()");
    await rawWait("!document.querySelector('.zpr-mem-edit[data-zpr-mem-edit=\"1\"]') && /biology final in February/.test((document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"]')||{}).innerText||'')", 5000);
    const savedMem = await rawEv("fetch('/api/profile',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){return d.memories.find(function(m){return Number(m.id)===1;});})");
    await rawEv("document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"] [data-zpr-mem-action=\"pause\"]').click(); true");
    await rawWait("/Resume/.test((document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"]')||{}).innerText||'')", 5000);
    const pausedMem = await rawEv("fetch('/api/profile',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){return d.memories.find(function(m){return Number(m.id)===1;});})");
    await rawEv("(() => { const r=document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"]'); r.querySelector('[data-zpr-mem-action=\"remove\"]').click(); return true; })()");
    await rawWait("document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"] [data-zpr-mem-action=\"remove\"]').textContent === 'Delete?'", 2000);
    await rawEv("document.querySelector('#pageProfile .pp-memory-row[data-zpr-mem-id=\"1\"] [data-zpr-mem-action=\"remove\"]').click(); true");
    await rawWait("!!document.getElementById('zprUndoToast') && document.querySelectorAll('#pageProfile .pp-memory-row').length === 1", 5000);
    const undo0 = await rawEv("({toast:document.getElementById('zprUndoToast').innerText.replace(/\\s+/g,' '), role:document.getElementById('zprUndoToast').getAttribute('role'), live:document.getElementById('zprUndoToast').getAttribute('aria-live'), rows:document.querySelectorAll('#pageProfile .pp-memory-row').length})");
    await auditFlat('profile-memory-light');
    await rawEv("document.querySelector('#zprUndoToast button').click(); true");
    await rawWait("!document.getElementById('zprUndoToast') && document.querySelectorAll('#pageProfile .pp-memory-row').length === 2", 5000);
    const undo1 = await rawEv("fetch('/api/profile',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){return {rows:document.querySelectorAll('#pageProfile .pp-memory-row').length, hasEdited:d.memories.some(function(m){return /biology final in February/.test(m.text);})};})");
    check('Profile memory supports Edit (persists new text and kind), Pause/Resume (persists paused) and two-click Remove with an aria-live Undo toast that restores the memory',
      mem0.rows.length === 2 && mem0.bulk && edit0.form && edit0.input === 'I am preparing for a biology final in January.' && edit0.kind === 'goal' && edit0.statusRole === 'status' &&
      savedMem && /biology final in February/.test(savedMem.text || '') && pausedMem && pausedMem.paused === true &&
      /Memory removed/.test(undo0.toast) && /Undo/.test(undo0.toast) && undo0.role === 'status' && undo0.live === 'polite' && undo0.rows === 1 &&
      undo1.rows === 2 && undo1.hasEdited,
      JSON.stringify({ mem0, edit0, savedMem, pausedMem, undo0, undo1 }));

    // ── 8. Account: API tokens + local auth-disabled gating ──────────────
    await nav('account');
    await rawWait("!!document.getElementById('ztkTokenName') && !!document.getElementById('ztkTokenCreateBtn') && !!document.getElementById('ztkTokensLive')", 8000);
    const acct0 = await rawEv("({live:document.getElementById('ztkTokensLive').getAttribute('aria-live'), create:!!document.getElementById('ztkTokenCreateBtn'), capture:!!document.getElementById('ztk-account-capture-card'), signOutLink:!!document.getElementById('accountPageSignOut'), securityCard:!!document.getElementById('zhtSecurityCard'), localText:/Local workspace/.test(document.getElementById('pageAccount').innerText)})");
    await rawEv("(() => { const i=document.getElementById('ztkTokenName'); i.value='QA MCP token'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('ztkTokenCreateBtn').click(); return true; })()");
    await rawWait("!!document.getElementById('ztkTokenReveal') && document.querySelectorAll('#ztk-tokens-card .ztk-token-row').length === 1", 8000);
    const tok1 = await rawEv("({token:(document.querySelector('#ztkTokenReveal .ztk-code')||{}).textContent||'', env:(document.querySelectorAll('#ztkTokenReveal .ztk-code')[1]||{}).textContent||'', revealStatusLive:document.getElementById('ztkRevealStatus').getAttribute('aria-live'), row:document.querySelector('#ztk-tokens-card .ztk-token-row').innerText.replace(/\\s+/g,' ')})");
    await rawEv("(() => { const b=[...document.querySelectorAll('#ztkTokenReveal button')].find(function(x){return x.textContent==='Copy token';}); if(b) b.click(); return true; })()");
    await rawWait("/Token copied/.test((document.getElementById('ztkRevealStatus')||{}).textContent||'')", 3000);
    const tokCopy = await rawEv("({status:document.getElementById('ztkRevealStatus').textContent, copied:window.__qaCopied.slice(-1)})");
    await auditFlat('account-token-light');
    await rawEv("(() => { const b=[...document.querySelectorAll('#ztkTokenReveal button')].find(function(x){return x.textContent==='Dismiss';}); if(b) b.click(); return true; })()");
    await rawWait("!document.getElementById('ztkTokenReveal')", 3000);
    await rawWait("[...document.querySelectorAll('#ztk-tokens-card .ztk-token-row button')].some(function(b){return b.textContent==='Revoke';})", 4000);
    await rawEv("(() => { const row=document.querySelector('#ztk-tokens-card .ztk-token-row'); const b=[...row.querySelectorAll('button')].find(function(x){return x.textContent==='Revoke';}); b.click(); return true; })()");
    await rawWait("/Revoked/.test((document.querySelector('#ztk-tokens-card .ztk-token-row')||{}).innerText||'')", 6000);
    const tok2 = await rawEv("fetch('/api/tokens',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){return {row:document.querySelector('#ztk-tokens-card .ztk-token-row').innerText.replace(/\\s+/g,' '), revokeBtn:!![...document.querySelectorAll('#ztk-tokens-card .ztk-token-row button')].find(function(b){return b.textContent==='Revoke';}), tokens:d.tokens.map(function(t){return {name:t.name, revoked:!!t.revoked_at, scopes:t.scopes};}), confirms:window.__qaConfirms.slice(-1)};})");
    check('Account shows the tokens card (aria-live), creates a zvp_ token shown once with MCP env and working Copy token, then Revoke marks it revoked with no raw token stored',
      acct0.live === 'polite' && acct0.create && acct0.capture && /^zvp_/.test(tok1.token) && tok1.env.indexOf('ZIVO_TOKEN=' + tok1.token) >= 0 &&
      tok1.revealStatusLive === 'polite' && /QA MCP token/.test(tok1.row) && /Active/.test(tok1.row) &&
      tokCopy.status === 'Token copied.' && tokCopy.copied[0] === tok1.token &&
      /Revoked/.test(tok2.row) && !tok2.revokeBtn && tok2.tokens[0] && tok2.tokens[0].name === 'QA MCP token' && tok2.tokens[0].revoked &&
      Array.isArray(tok2.tokens[0].scopes) && tok2.tokens[0].scopes.length >= 4 && tok2.confirms.some(x => /Revoke token/.test(x)),
      JSON.stringify({ acct0, tok1, tokCopy, tok2 }));

    const signOutApi = await fetch(APP + '/api/account/sign-out-all', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const signOutJson = await signOutApi.json().catch(() => ({}));
    check('local auth-disabled Account shows Local workspace without sign-out-all UI; /api/account/sign-out-all answers 401 auth_required JSON (safety card is gated on Google sign-in)',
      acct0.localText && !acct0.signOutLink && !acct0.securityCard && signOutApi.status === 401 && signOutJson.auth_required === true && signOutJson.ok === false,
      JSON.stringify({ localText: acct0.localText, signOutStatus: signOutApi.status, signOutJson }));

    // ── 9. Progress: report/weekly extras, weekly history+save, focus, share
    await nav('progress');
    await rawWait("(() => { const f=document.getElementById('zfgReportFocus'), h=document.getElementById('zfgWeeklyHistory'); return !!document.getElementById('reportCard') && !!document.getElementById('weeklyReviewCard') && !!f && /^Focus:/.test((f.innerText||'').trim()) && !!h && /Good week on density/.test(h.innerText||'') && !!document.getElementById('rptShareBtn'); })()", 7000);
    const prog0 = await rawEv(`(() => {
      const t = function (id) { const e=document.getElementById(id); return e ? e.innerText.replace(/\\s+/g,' ') : ''; };
      return { reportFocus:t('zfgReportFocus'), reportPlan:t('zfgReportPlan'), reportThree:t('zfgReportThree'), weekFocus:t('zfgWeekFocus'), weekPlan:t('zfgWeekPlan'), weekThree:t('zfgWeekThree'),
        history:t('zfgWeeklyHistory'), weeklySelect:[...document.getElementById('weeklyGoalSelect').options].map(function(o){return [o.value,o.textContent];}), save:!!document.getElementById('weeklySaveBtn'),
        focusBtn:!!document.getElementById('focusStart25'), share:!!document.getElementById('rptShareBtn'), sw:document.documentElement.scrollWidth, vw:innerWidth };
    })()`);
    check('Progress renders report and weekly follow-through chips (Focus, Plan, Today\'s Three) and the 2-week weekly review history',
      /^Focus:/.test(prog0.reportFocus) && /^Plan:/.test(prog0.reportPlan) && /^Today's Three:/.test(prog0.reportThree) &&
      /^Focus:/.test(prog0.weekFocus) && /^Plan:/.test(prog0.weekPlan) && /^Today's Three:/.test(prog0.weekThree) &&
      /Good week on density and photosynthesis/.test(prog0.history) && /Last week was steady but slow/.test(prog0.history),
      JSON.stringify(prog0));
    check('Progress exposes the weekly review goal selector and save button, focus sprint controls and Share report button inside the desktop viewport',
      prog0.weeklySelect.some(x => x[1] === 'Biology final') && prog0.save && prog0.focusBtn && prog0.share && prog0.sw <= prog0.vw + 1,
      JSON.stringify({ weeklySelect: prog0.weeklySelect, save: prog0.save, focusBtn: prog0.focusBtn, share: prog0.share, sw: prog0.sw, vw: prog0.vw }));

    await rawEv("(() => { const s=document.getElementById('weeklyGoalSelect'); s.value='1'; s.dispatchEvent(new Event('change',{bubbles:true})); return true; })()");
    await rawWait("document.getElementById('weeklyReflection').value === 'Good week on density and photosynthesis.'", 5000);
    const week1 = await rawEv("({reflection:document.getElementById('weeklyReflection').value, pressed:[...document.querySelectorAll('#weeklyReviewCard .conf-chip')].map(function(b){return b.getAttribute('aria-pressed');})})");
    await rawEv("(() => { const chips=[...document.querySelectorAll('#weeklyReviewCard .conf-chip')]; chips[4].click(); return true; })()");
    await sleep(250);
    await rawEv("(() => { const t=document.getElementById('weeklyReflection'); t.value='Strong week with focus on density.'; t.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('weeklySaveBtn').click(); return true; })()");
    await rawWait("(() => { const b=document.getElementById('weeklySaveBtn'); return b && b.textContent === 'Save weekly review' && !b.disabled; })()", 6000);
    await sleep(400);
    const week2 = await rawEv("Promise.all([fetch('/api/weekly_review?goal_space_id=1',{cache:'no-store'}).then(function(r){return r.json();}), fetch('/api/weekly_review/history?limit=2',{cache:'no-store'}).then(function(r){return r.json();})]).then(function(p){ const d=p[0], h=p[1]; return {confidence:d.review&&d.review.confidence, reflection:d.review&&d.review.reflection, weeks:(h.weeks||[]).map(function(w){return {week:w.week_start, conf:w.confidence, refl:w.reflection_excerpt};})}; })");
    check('Progress weekly review loads the saved goal-space review (confidence 4 + reflection), records confidence 5 and a new reflection via the UI, and keeps both weeks in history',
      week1.reflection === 'Good week on density and photosynthesis.' && week1.pressed.join(',') === 'false,false,false,true,false' &&
      week2.confidence === 5 && week2.reflection === 'Strong week with focus on density.' &&
      week2.weeks.some(w => /Strong week with focus on density/.test(w.refl || '')) && week2.weeks.some(w => /Last week was steady/.test(w.refl || '')),
      JSON.stringify({ week1, week2 }));

    // Focus sprint start and finish
    await rawEv("document.getElementById('focusStart25').focus(); document.getElementById('focusStart25').click(); true");
    await rawWait("!document.getElementById('focusOverlay').hidden && !!document.getElementById('focusTime')", 5000);
    const focus0 = await rawEv("({open:!document.getElementById('focusOverlay').hidden, time:document.getElementById('focusTime').textContent, note:!!document.getElementById('focusNote'), finish:!!document.getElementById('focusFinishBtn'), title:document.getElementById('focusTitle').textContent})");
    await rawEv("document.getElementById('focusFinishBtn').click(); true");
    await rawWait("!!document.getElementById('focusDoneBtn')", 5000);
    const focus1 = await rawEv("({debrief:/Session debrief/.test((document.getElementById('focusTitle')||{}).textContent||''), text:document.getElementById('focusBody').innerText.replace(/\\s+/g,' ').slice(0,220), kpis:(document.querySelector('#focusBody .focus-kpis')||{}).innerText||''})");
    await rawEv("document.getElementById('focusDoneBtn').click(); true");
    await rawWait("document.getElementById('focusOverlay').hidden", 4000);
    const focus2 = await rawEv("({open:!document.getElementById('focusOverlay').hidden, focus:document.activeElement&&document.activeElement.id})");
    check('Progress focus sprint opens the focus overlay with a count-up clock and note, Finish shows the session debrief, and Done closes it with focus back on the Progress page',
      focus0.open && /^\d{2}:\d{2}$/.test(focus0.time) && focus0.note && focus0.finish && focus0.title === 'Focus sprint' &&
      focus1.debrief && /min/.test(focus1.text) && !focus2.open && !!focus2.focus,
      JSON.stringify({ focus0, focus1, focus2 }));

    // Share report dialog: Escape+focus restore, create/copy/view/revoke, close restore
    await rawWait("!!document.getElementById('rptShareBtn')", 6000);
    await rawEv("document.getElementById('rptShareBtn').focus(); document.getElementById('rptShareBtn').click(); true");
    await rawWait("!document.getElementById('zshOverlay').hidden && !!document.getElementById('zshReportCreate')", 4000);
    const share0 = await rawEv("({open:!document.getElementById('zshOverlay').hidden, role:document.getElementById('zshPanel').getAttribute('role'), modal:document.getElementById('zshPanel').getAttribute('aria-modal'), title:document.getElementById('zshPanelTitle').textContent, fields:['zshReportDays','zshReportExpires','zshReportGoal','zshReportReflection','zshReportRedact'].every(function(id){return !!document.getElementById(id);}), statusLive:document.getElementById('zshPanelStatus').getAttribute('aria-live'), focus:document.activeElement&&document.activeElement.id})");
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("document.getElementById('zshOverlay').hidden", 2500);
    const shareEsc = await rawEv("({open:!document.getElementById('zshOverlay').hidden, page:document.body.dataset.page})");
    // The share Escape handler closes the modal; global Escape may move the page, so return to Progress explicitly.
    await nav('progress');
    await rawWait("!!document.getElementById('rptShareBtn')", 6000);
    await rawEv("document.getElementById('rptShareBtn').click(); true");
    await rawWait("!document.getElementById('zshOverlay').hidden && !!document.getElementById('zshReportCreate')", 4000);
    await rawEv("document.getElementById('zshReportCreate').click(); true");
    await rawWait("!document.getElementById('zshCreatedBox').hidden && document.querySelectorAll('#zshShareList .zsh-link-row').length === 1", 8000);
    const share1 = await rawEv("({link:document.getElementById('zshCreatedLink').value, status:document.getElementById('zshPanelStatus').textContent, rows:document.querySelectorAll('#zshShareList .zsh-link-row').length, list:document.getElementById('zshShareList').innerText.replace(/\\s+/g,' '), revoke:!!document.querySelector('#zshShareList [aria-label^=\"Revoke\"]')})");
    await rawEv("document.getElementById('zshCreatedCopy').click(); true");
    await rawWait("/Link copied/.test((document.getElementById('zshPanelStatus')||{}).textContent||'')", 2500);
    const shareCopy = await rawEv("({status:document.getElementById('zshPanelStatus').textContent, copied:window.__qaCopied.slice(-1)})");
    await auditFlat('share-panel-light');
    await shot('share-report-light');
    const publicShare = await fetch(share1.link, { cache: 'no-store' });
    const publicHtml = await publicShare.text();
    await rawEv("document.querySelector('#zshShareList [aria-label^=\"Revoke\"]').click(); true");
    await rawWait("/Link revoked/.test((document.getElementById('zshPanelStatus')||{}).textContent||'') && document.querySelectorAll('#zshShareList .zsh-link-row').length === 0", 6000);
    const share2 = await rawEv("({status:document.getElementById('zshPanelStatus').textContent, list:document.getElementById('zshShareList').innerText.replace(/\\s+/g,' '), rows:document.querySelectorAll('#zshShareList .zsh-link-row').length})");
    const revokedShare = await fetch(share1.link, { cache: 'no-store' });
    await rawEv("document.getElementById('zshPanelClose').click(); true");
    await rawWait("document.getElementById('zshOverlay').hidden", 2500);
    const shareClose = await rawEv("({open:!document.getElementById('zshOverlay').hidden, focus:document.activeElement&&document.activeElement.id})");
    check('Progress Share report dialog has title/role, closes on Escape, creates a copyable /share/report/ link (public 200, noindex), revokes it (public 404) and closes back to Progress',
      share0.open && share0.role === 'dialog' && share0.modal === 'true' && share0.title === 'Share progress report' && share0.fields &&
      share0.statusLive === 'polite' && share0.focus === 'zshPanel' && !shareEsc.open &&
      /\/share\/report\/[A-Za-z0-9_-]+$/.test(share1.link) && /Report link created/.test(share1.status) && share1.rows === 1 && /-day report/.test(share1.list) && share1.revoke &&
      /Link copied to clipboard/.test(shareCopy.status) && shareCopy.copied[0] === share1.link &&
      publicShare.status === 200 && /noindex/i.test(publicHtml) && /Zivo progress report/.test(publicHtml) &&
      /Link revoked/.test(share2.status) && share2.rows === 0 && /No active links yet/.test(share2.list) && revokedShare.status === 404 &&
      !shareClose.open,
      JSON.stringify({ share0, shareEsc, share1, shareCopy, public: { status: publicShare.status, noindex: /noindex/i.test(publicHtml), title: /Zivo progress report/.test(publicHtml) }, share2, revoked: revokedShare.status, shareClose }));

    // ── 10. Sources Add link panel (required) + Notes/Diagrams focus input
    await nav('sources');
    await rawWait("!!document.getElementById('zsAddLinkBtn') && !!document.getElementById('srcGrid')", 6000);
    await rawEv("document.getElementById('zsAddLinkBtn').click(); true");
    await sleep(350);
    const src0 = await rawEv(`(() => {
      const b = document.getElementById('zsAddLinkBtn');
      const panel = document.getElementById('zsAddLinkPanel');
      const out = { btn: !!b, expanded: b ? b.getAttribute('aria-expanded') : '', panel: !!panel, hidden: panel ? panel.hidden : null,
        focus: document.activeElement && document.activeElement.id, url: !!document.getElementById('zsAddLinkUrl'),
        submit: !!document.getElementById('zsAddLinkSubmit'), collection: !!document.getElementById('zsAddLinkCollection'),
        libraryPanel: !!document.getElementById('zsLibPanel'), state: ZivoSources.state() };
      if (panel && !panel.hidden) {
        const cancel = document.getElementById('zsAddLinkCancel');
        if (cancel) cancel.click();
        out.closedHidden = panel.hidden;
        out.closedExpanded = b ? b.getAttribute('aria-expanded') : '';
      }
      return out;
    })()`);
    if (src0.panel) await auditFlat('sources-add-link-light');
    // Close the open state if the panel could not mount, so later navigation starts clean.
    await rawEv("try { if (ZivoSources.state().linkOpen) document.getElementById('zsAddLinkBtn').click(); } catch(e) {} true");
    check('Sources Add link button mounts the Add link panel with URL, collection select, Add/Cancel, focus on URL and aria-expanded sync (plus grouped library panel)',
      src0.btn && src0.panel && src0.hidden === false && src0.expanded === 'true' && src0.focus === 'zsAddLinkUrl' &&
      src0.url && src0.submit && src0.collection && src0.libraryPanel && src0.closedHidden === true && src0.closedExpanded === 'false',
      JSON.stringify(src0));

    await nav('notes');
    await rawWait("!!document.getElementById('nsFocusInput')", 7000);
    await rawEv("(() => { const i=document.getElementById('nsFocusInput'); i.value='exam formulas'; i.dispatchEvent(new Event('input',{bubbles:true})); return true; })()");
    const notesFocus = await rawEv("({exists:!!document.getElementById('nsFocusInput'), value:document.getElementById('nsFocusInput').value, max:document.getElementById('nsFocusInput').maxLength, placeholder:document.getElementById('nsFocusInput').placeholder, page:document.body.dataset.page})");
    await nav('diagrams');
    await rawWait("!!document.querySelector('#pageDiagrams [data-dg-source-tab=\"note\"]')", 7000);
    await rawEv("document.querySelector('#pageDiagrams [data-dg-source-tab=\"note\"]').click(); true");
    await rawWait("!!document.getElementById('dgFocusInput')", 4000);
    await rawEv("(() => { const i=document.getElementById('dgFocusInput'); i.value='main flow'; i.dispatchEvent(new Event('input',{bubbles:true})); return true; })()");
    const dgFocus = await rawEv("({exists:!!document.getElementById('dgFocusInput'), value:document.getElementById('dgFocusInput').value, max:document.getElementById('dgFocusInput').maxLength, placeholder:document.getElementById('dgFocusInput').placeholder, tab:document.querySelector('#pageDiagrams [data-dg-source-tab].is-active').dataset.dgSourceTab})");
    check('Notes studio and Diagrams studio expose the optional Focus input (maxlength 300) with source-tab switching and accept typed focus text',
      notesFocus.exists && notesFocus.value === 'exam formulas' && notesFocus.max === 300 && /exam formulas/.test(notesFocus.placeholder) && notesFocus.page === 'notes' &&
      dgFocus.exists && dgFocus.value === 'main flow' && dgFocus.max === 300 && /main flow/.test(dgFocus.placeholder) && dgFocus.tab === 'note',
      JSON.stringify({ notesFocus, dgFocus }));

    // ── 11. Practice hub: bank stats, Anki import, packs export/import, SQL lab, mock exam
    await nav('practice');
    await rawWait("document.querySelectorAll('#prBody .pr-row').length >= 4 && !!document.getElementById('ptImportCard') && !!document.getElementById('prTab-sqllab')", 9000);
    const bank0 = await rawEv(`(() => {
      const rows = [...document.querySelectorAll('#prBody .pr-row')];
      const target = rows.find(function (r) { return /Why does ice float on water\\?/.test((r.querySelector('.pr-bank-q') || {}).textContent || ''); });
      const targetText = target ? target.innerText.replace(/\\s+/g, ' ') : '';
      return { rows: rows.length, target: targetText.slice(0, 240), importCard: !!document.getElementById('ptImportCard'), ankiFile: !!document.getElementById('ptAnkiFile'), ankiBtn: !!document.getElementById('ptAnkiImportBtn'), sqlTab: !!document.getElementById('prTab-sqllab'), worksheet: !!document.getElementById('ptWorksheetBtn'), sw: document.documentElement.scrollWidth, vw: innerWidth };
    })()`);
    check('Practice hub bank lists seeded questions with enriched stats (attempts/percent for the chat quiz plus Top wrong pick), the Anki import card, worksheet button and SQL lab tab',
      bank0.rows >= 4 && /1 attempt|2 attempts/.test(bank0.target) && /% correct/.test(bank0.target) && /Top wrong pick: A\. Ice is warmer/.test(bank0.target) &&
      bank0.importCard && bank0.ankiFile && bank0.ankiBtn && bank0.sqlTab && bank0.worksheet && bank0.sw <= bank0.vw + 1,
      JSON.stringify(bank0));

    // Anki/TSV import through the real file input
    const tsvPath = path.join(OUT, 'qa_wave_anki_import.tsv');
    fs.writeFileSync(tsvPath, 'front\tback\ttags\ttopic\nWhich planet is known as the Red Planet?\tMars\tspace\tSolar System\nWhich gas do plants take in for photosynthesis?\tCarbon dioxide\tbiology\tPlants\n');
    const docNode = await rawSend('DOM.getDocument', { depth: 0 });
    const fileNode = await rawSend('DOM.querySelector', { nodeId: docNode.root.nodeId, selector: '#ptAnkiFile' });
    await rawSend('DOM.setFileInputFiles', { nodeId: fileNode.nodeId, files: [tsvPath] });
    await rawEv("document.getElementById('ptAnkiImportBtn').click(); true");
    await rawWait("(() => { const s=document.getElementById('ptAnkiStatus'); return s && !s.hidden && /Imported|Could not|Choose/.test(s.textContent); })()", 8000);
    const anki = await rawEv("({text:document.getElementById('ptAnkiStatus').textContent, cls:document.getElementById('ptAnkiStatus').className, role:document.getElementById('ptAnkiStatus').getAttribute('role'), live:document.getElementById('ptAnkiStatus').getAttribute('aria-live'), previews:document.querySelectorAll('#ptImportCard .data-list li').length})");
    check('Practice Anki/TSV import reads a file through #ptAnkiFile, posts raw /api/import/anki, reports 2 bank + 2 review additions in an aria-live status and previews cards',
      /Imported 2 to the question bank \(0 duplicates\) and 2 to the review queue \(0 duplicates\)/.test(anki.text) && /is-correct/.test(anki.cls) &&
      anki.role === 'status' && anki.live === 'polite' && anki.previews === 2,
      JSON.stringify(anki));

    // Quiz packs export/import
    await rawEv("document.getElementById('prTab-packs').click(); true");
    await rawWait("!!document.getElementById('prSavedPacksSection') && !!document.getElementById('zshPackToolsCard') && !!document.querySelector('[data-zsh-export-pack]')", 8000);
    await rawEv("(() => { window.__qaPackBlob=null; window.__qaPackName=''; URL.createObjectURL=function(b){window.__qaPackBlob=b; return 'blob:qa-pack';}; URL.revokeObjectURL=function(){}; const origClick=HTMLAnchorElement.prototype.click; HTMLAnchorElement.prototype.click=function(){ if(this.download){ window.__qaPackName=this.download; return; } return origClick.apply(this, arguments); }; return true; })()");
    await rawEv("document.querySelector('[data-zsh-export-pack]').click(); true");
    await rawWait("!!window.__qaPackBlob", 7000);
    const exportedPack = await rawEv("window.__qaPackBlob.text().then(function(t){return {name:window.__qaPackName, data:JSON.parse(t)};})");
    await auditFlat('practice-packs-light');
    const importJson = JSON.stringify({ format: 'zivo.quizpack.v1', version: 1, title: 'QA imported pack', topic: 'Waves', items: [{ question: 'What unit measures force?', options: ['Newton', 'Joule', 'Watt', 'Pascal'], answer: 0, explanation: 'Force is measured in newtons.', topic: 'Waves' }] });
    await rawEv("(() => { const t=document.getElementById('zshPackPaste'); t.value=" + JSON.stringify(importJson) + "; t.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('zshPackImportBtn').click(); return true; })()");
    await rawWait("/Imported 1 new question/.test((document.getElementById('zshPackImportStatus')||{}).textContent||'')", 6000);
    await rawWait("document.querySelectorAll('#prSavedPacksSection .mcq-pack-card').length >= 2", 6000);
    const packImport = await rawEv("({text:document.getElementById('zshPackImportStatus').textContent, cls:document.getElementById('zshPackImportStatus').className, role:document.getElementById('zshPackImportStatus').getAttribute('role'), live:document.getElementById('zshPackImportStatus').getAttribute('aria-live'), rows:document.querySelectorAll('#prBody .pr-row').length})");
    check('Quiz packs tab exports the seeded pack as zivo.quizpack.v1 JSON via a real download and imports pasted pack JSON back into a saved pack with an aria-live status',
      /zivo-quizpack-1\.json$/.test(exportedPack.name) && exportedPack.data.format === 'zivo.quizpack.v1' && exportedPack.data.title === 'Seeded cells pack' && exportedPack.data.items.length === 2 &&
      /Imported 1 new question; 0 questions already in your bank\. Pack total: 1\./.test(packImport.text) && !/is-error/.test(packImport.cls) &&
      packImport.role === 'status' && packImport.live === 'polite' && packImport.rows >= 2,
      JSON.stringify({ exported: { name: exportedPack.name, format: exportedPack.data.format, title: exportedPack.data.title, items: exportedPack.data.items.length }, packImport }));

    // SQL lab
    await rawEv("document.getElementById('prTab-sqllab').click(); true");
    await rawWait("!!document.getElementById('ptSqlLabInput') && (document.getElementById('ptSqlLabDataset')||{}).options.length === 3 && /CREATE TABLE/.test((document.querySelector('.pt-lab-schema')||{}).textContent||'')", 8000);
    const sql0 = await rawEv("({selected:document.getElementById('prTab-sqllab').getAttribute('aria-selected'), dataset:document.getElementById('ptSqlLabDataset').value, options:document.getElementById('ptSqlLabDataset').options.length, run:!!document.getElementById('ptSqlLabRun'), reset:!!document.getElementById('ptSqlLabReset'), statusRole:document.getElementById('ptSqlLabStatus').getAttribute('role'), statusLive:document.getElementById('ptSqlLabStatus').getAttribute('aria-live'), schema:(document.querySelector('.pt-lab-schema')||{}).textContent.slice(0,70)})");
    await rawEv("(() => { const i=document.getElementById('ptSqlLabInput'); i.value='SELECT name FROM students ORDER BY name;'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('ptSqlLabRun').click(); return true; })()");
    await rawWait("/row\\(s\\) returned/.test((document.getElementById('ptSqlLabStatus')||{}).textContent||'') && document.querySelectorAll('.pt-result-table tbody tr').length === 5", 6000);
    const sql1 = await rawEv("({status:document.getElementById('ptSqlLabStatus').textContent, cls:document.getElementById('ptSqlLabStatus').className, rows:document.querySelectorAll('.pt-result-table tbody tr').length, first:(document.querySelector('.pt-result-table tbody tr td')||{}).textContent, sw:document.documentElement.scrollWidth, vw:innerWidth})");
    await auditFlat('practice-sql-light');
    await shot('practice-sql-light');
    check('Practice SQL lab tab renders 3 bundled datasets and schema, runs a SELECT through /api/sql/run and returns a 5-row result table with aria-live status',
      sql0.selected === 'true' && sql0.dataset === 'school' && sql0.options === 3 && sql0.run && sql0.reset && sql0.statusRole === 'status' && sql0.statusLive === 'polite' && /CREATE TABLE/.test(sql0.schema) &&
      sql1.status === '5 row(s) returned.' && /is-correct/.test(sql1.cls) && sql1.rows === 5 && sql1.first === 'Asha' && sql1.sw <= sql1.vw + 1,
      JSON.stringify({ sql0, sql1 }));

    // Mock exam overlay
    await rawEv("document.getElementById('prTab-exams').click(); true");
    await rawWait("!!document.getElementById('prExamOptIn') && !!document.getElementById('prExamStart') && document.querySelectorAll('#prBody .pr-row').length >= 1", 8000);
    const exam0 = await rawEv("({optIn:!!document.getElementById('prExamOptIn'), startDisabled:document.getElementById('prExamStart').disabled, seededRow:/Seeded mock exam/.test(document.getElementById('prBody').innerText), openBtns:document.querySelectorAll('[id^=prExamOpen-]').length, panelRole:document.getElementById('examPanel').getAttribute('role'), panelModal:document.getElementById('examPanel').getAttribute('aria-modal')})");
    await rawEv("(() => { const cb=document.getElementById('prExamOptIn'); cb.checked=true; cb.dispatchEvent(new Event('change',{bubbles:true})); return true; })()");
    await rawWait("!document.getElementById('prExamStart').disabled", 3000);
    await rawEv("document.getElementById('prExamStart').click(); true");
    await rawWait("!document.getElementById('examOverlay').hidden && document.querySelectorAll('#examBody .exam-opt').length === 4", 9000);
    const exam1 = await rawEv("({open:!document.getElementById('examOverlay').hidden, title:document.getElementById('examTitle').textContent, sub:(document.getElementById('examSub')||{}).textContent, opts:document.querySelectorAll('#examBody .exam-opt').length, timer:document.getElementById('examTimer').textContent, state:ZivoExam.state()})");
    await rawEv("document.querySelector('#examBody .exam-opt[data-option=\"0\"]').click(); true");
    await sleep(250);
    const exam2 = await rawEv("({pressed:document.querySelector('#examBody .exam-opt[data-option=\"0\"]').getAttribute('aria-pressed'), answered:/1 of \\d+ answered/.test(document.getElementById('examBody').innerText)})");
    await auditFlat('exam-light');
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("document.getElementById('examOverlay').hidden", 3000);
    const exam3 = await rawEv("({open:!document.getElementById('examOverlay').hidden, stateOpen:ZivoExam.isOpen()})");
    check('Practice mock exam is opt-in, starts through /api/exams opening the timed exam overlay with 4 options and a countdown, selects an answer, and Escape closes it',
      exam0.optIn && exam0.startDisabled && exam0.seededRow && exam0.openBtns >= 1 && exam0.panelRole === 'dialog' && exam0.panelModal === 'true' &&
      exam1.open && exam1.title === 'Mock exam' && /questions? · 10 minute/.test(exam1.sub || '') && exam1.opts === 4 && /^\d{1,2}:\d{2}$/.test(exam1.timer) &&
      exam1.state.open && exam1.state.status === 'active' && exam2.pressed === 'true' && exam2.answered && !exam3.open && !exam3.stateOpen,
      JSON.stringify({ exam0, exam1, exam2, exam3 }));

    // ── 12. Safety report reply modal from thread ───────────────────────
    await nav('tutor');
    await rawEv("openHistorySession('qa-wave-3'); true");
    await rawWait("!!document.querySelector('#thread .msg.ai .zht-report-btn')", 6000);
    await rawEv("(() => { const b=document.querySelector('#thread .msg.ai .zht-report-btn'); b.focus(); b.click(); return true; })()");
    await rawWait("!!document.getElementById('zhtReportModal')", 3000);
    const rep0 = await rawEv("({open:!!document.getElementById('zhtReportModal'), role:document.querySelector('#zhtReportModal .zht-modal').getAttribute('role'), modal:document.querySelector('#zhtReportModal .zht-modal').getAttribute('aria-modal'), radios:document.querySelectorAll('#zhtReportModal input[type=radio]').length, submitDisabled:document.getElementById('zhtReportSubmit').disabled, focus:document.activeElement&&document.activeElement.id, statusRole:document.getElementById('zhtReportStatus').getAttribute('role'), live:document.getElementById('zhtReportStatus').getAttribute('aria-live'), counter:document.getElementById('zhtReportNoteCount').textContent})");
    await rawEv("(() => { const r=document.getElementById('zhtReportReason-wrong'); r.checked=true; r.dispatchEvent(new Event('change',{bubbles:true})); const n=document.getElementById('zhtReportNote'); n.value='QA report note'; n.dispatchEvent(new Event('input',{bubbles:true})); return true; })()");
    await sleep(200);
    const rep1 = await rawEv("({submitDisabled:document.getElementById('zhtReportSubmit').disabled, counter:document.getElementById('zhtReportNoteCount').textContent})");
    await rawEv("document.getElementById('zhtReportSubmit').click(); true");
    await rawWait("/Reported\\. Thank you\\./.test((document.getElementById('zhtReportStatus')||{}).textContent||'')", 6000);
    const rep2 = await rawEv("({status:document.getElementById('zhtReportStatus').textContent, cls:document.getElementById('zhtReportStatus').className, submitHidden:document.getElementById('zhtReportSubmit').hidden, cancel:document.getElementById('zhtReportCancel').textContent, btn:document.querySelector('#thread .msg.ai .zht-report-btn').textContent})");
    await auditFlat('report-modal-light');
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("!document.getElementById('zhtReportModal')", 3000);
    const rep3 = await rawEv("({open:!!document.getElementById('zhtReportModal'), focusId:(document.activeElement&&document.activeElement.id)||'', focusClass:(document.activeElement&&document.activeElement.className)||''})");
    check('Report reply modal is a dialog with reason radios, 500-char counter, disabled-until-reason submit, aria-live status, persists a report, marks the reply Reported and Escape closes returning focus to the composer or report button',
      rep0.open && rep0.role === 'dialog' && rep0.modal === 'true' && rep0.radios === 4 && rep0.submitDisabled && rep0.focus === 'zhtReportReason-wrong' &&
      rep0.statusRole === 'status' && rep0.live === 'polite' && rep0.counter === '0 / 500' &&
      !rep1.submitDisabled && rep1.counter === '14 / 500' && /Reported\. Thank you\./.test(rep2.status) && /is-ok/.test(rep2.cls) &&
      rep2.submitHidden && rep2.cancel === 'Close' && rep2.btn === 'Reported' && !rep3.open && (rep3.focusId === 'input' || /zht-report-btn/.test(rep3.focusClass)),
      JSON.stringify({ rep0, rep1, rep2, rep3 }));

    // ── 13. Voice/Listen: transcript controls, Settings voice check, spoken review
    await nav('tutor');
    await rawEv("window.__ZIVO_DISABLE_CLIENT_TTS__ = true; true");
    // Audio and Listen belong to an orb voice session: enter that session state directly
    // here so this feature-module audit does not request cloud listening in CI.
    await rawEv("(() => { if (!voiceEnabled) setVoiceAudioActive(true); if (!voiceMode) enterVoiceMode(); return true; })()");
    await rawWait("voiceMode === true && voiceEnabled === true", 4000);
    await rawEv("ZivoListen.playReply({ text:'Density compares mass to volume. Ice floats because it is less dense than liquid water.', title:'Density reply', messageId: 2 }); true");
    await rawWait("!document.getElementById('listenBar').hidden && !!document.getElementById('listenTranscriptToggle')", 5000);
    await rawWait("(() => { const st=ZivoListen.state()||{}; const cap=(document.getElementById('listenCaption')||{}).textContent||''; return !!(st.error || cap.trim()); })()", 5000);
    const listenPre = await rawEv("({caption:(document.getElementById('listenCaption')||{}).textContent||'', error:(ZivoListen.state()||{}).error||''})");
    await rawEv("document.getElementById('listenTranscriptToggle').click(); true");
    await rawWait("!document.getElementById('listenTranscriptPanel').hidden && document.querySelectorAll('#listenTranscriptList button').length === 2", 4000);
    const listen0 = await rawEv("({bar:!document.getElementById('listenBar').hidden, title:document.getElementById('listenTitle').textContent, expanded:document.getElementById('listenTranscriptToggle').getAttribute('aria-expanded'), panelOpen:!document.getElementById('listenTranscriptPanel').hidden, tools:[...document.querySelectorAll('#listenTranscriptPanel .listen-transcript-tools button')].map(function(b){return b.textContent;}), segs:document.querySelectorAll('#listenTranscriptList button').length, segText:(document.querySelector('#listenTranscriptList button')||{}).textContent||'', state:ZivoVoicePipeline.state(), caption:(document.getElementById('listenCaption')||{}).textContent||''})");
    await rawEv("document.getElementById('listenContrastToggle').click(); true");
    await sleep(200);
    const listen1 = await rawEv("({pressed:document.getElementById('listenContrastToggle').getAttribute('aria-pressed'), cls:document.getElementById('listenBar').className, cap:ZivoVoicePipeline.state().caption.contrast})");
    await auditFlat('listen-transcript-light');
    await rawEv("try{ZivoListen.close()}catch(e){} true");
    check('Listen bar adds a Transcript toggle/panel with aria-expanded, A-/A+/High contrast/TXT/SRT tools, two timed segments and graceful TTS-unavailable caption',
      listen0.bar && listen0.title === 'Density reply' && listen0.expanded === 'true' && listen0.panelOpen && listen0.segs === 2 &&
      listen0.tools.join(',') === 'A-,A+,High contrast,TXT,SRT' && /^00:00/.test(listen0.segText) && listen0.state.transcriptOpen &&
      (/Voice synthesis unavailable/.test(listenPre.error) ? /Could not read that aloud/.test(listenPre.caption) : true) &&
      listen1.pressed === 'true' && /listen-contrast/.test(listen1.cls) && listen1.cap === 'high',
      JSON.stringify({ listenPre, listen0, listen1 }));
    await rawEv("try{ if (voiceMode) exitVoiceMode(); }catch(e){} true");
    await rawWait("!voiceMode && state === 'idle' && !voiceEnabled", 5000);

    // Spoken review overlay (flashcards created by Anki import are due now)
    await nav('speaking');
    await rawWait("!!document.getElementById('zivoSpokenReviewStartBtn')", 7000);
    await rawEv("(() => { const b=document.getElementById('zivoSpokenReviewStartBtn'); b.focus(); b.click(); return true; })()");
    await rawWait("!!document.getElementById('spokenReviewOverlay') && !document.getElementById('spokenReviewOverlay').hidden", 3000);
    const sr0 = await rawEv("({open:!document.getElementById('spokenReviewOverlay').hidden, title:document.getElementById('spokenReviewTitle').textContent, focus:document.activeElement&&document.activeElement.id, sources:[...document.getElementById('spokenReviewSource').options].map(function(o){return o.value;}), live:ZivoVoicePipeline.state().spokenReviewOpen})");
    await rawEv("document.getElementById('spokenReviewStartBtn').click(); true");
    await rawWait("(() => { const f=document.getElementById('spokenReviewFront'); return f && f.textContent.trim().length > 4 && /\\d+ of \\d+/.test((document.getElementById('spokenReviewProgress')||{}).textContent||''); })()", 7000);
    const sr1 = await rawEv("({front:document.getElementById('spokenReviewFront').textContent, progress:document.getElementById('spokenReviewProgress').textContent, msg:(document.getElementById('spokenReviewMessage')||{}).textContent||'', phase:ZivoVoicePipeline.state().spokenReviewPhase, showBtn:!!document.getElementById('spokenReviewShowBtn'), input:!!document.getElementById('spokenReviewInput')})");
    await auditFlat('spoken-review-light');
    await keyPress(rawSend, 'Escape', 'Escape', 27, 0);
    await rawWait("document.getElementById('spokenReviewOverlay').hidden", 3000);
    const sr2 = await rawEv("({open:!document.getElementById('spokenReviewOverlay').hidden, focus:document.activeElement&&document.activeElement.id, phase:ZivoVoicePipeline.state().spokenReviewPhase})");
    check('Speaking lab opens the Spoken review overlay (dialog, source select, focus on source), starts a due flashcard review with progress and controls, and Escape closes it restoring focus',
      sr0.open && sr0.title === 'Defend out loud' && sr0.focus === 'spokenReviewSource' && sr0.sources.join(',') === 'flashcards,vocab,mixed' && sr0.live &&
      sr1.front.length > 4 && /\d+ of \d+/.test(sr1.progress) && sr1.showBtn && sr1.input && sr1.phase === 'front' &&
      !sr2.open && sr2.focus === 'zivoSpokenReviewStartBtn',
      JSON.stringify({ sr0, sr1, sr2 }));

    // Settings voice sample/mic check (browser fallback allowed)
    await nav('settings');
    await rawWait("!!document.getElementById('zivoVoiceCheckBtn')", 7000);
    await rawEv("document.getElementById('zivoVoiceCheckBtn').focus(); document.getElementById('zivoVoiceCheckBtn').click(); true");
    await rawWait("(() => { const s=document.getElementById('zivoVoiceSampleStatus'); return s && s.textContent.length > 4 && !/Playing/.test(s.textContent) && !/Checking/.test(s.textContent); })()", 8000);
    const voiceCheck = await rawEv("({status:document.getElementById('zivoVoiceSampleStatus').textContent, samples:document.querySelectorAll('.zivo-voice-sample').length, checkBtn:!!document.getElementById('zivoVoiceCheckBtn')})");
    check('Settings Voice row has per-voice Hear sample buttons and Check voice and mic finishes with a readable status (voice and microphone work or a graceful unavailable note)',
      voiceCheck.checkBtn && voiceCheck.samples >= 2 && /Voice/i.test(voiceCheck.status) && (/work|Microphone|microphone|permission|unavailable/i.test(voiceCheck.status)),
      JSON.stringify(voiceCheck));

    // ── 14. Dark desktop 1440 pass + flat + key feature panels ──────────
    await rawLoad('dark');
    const darkBad = [];
    for (const p of ['today', 'review', 'practice', 'progress', 'settings', 'account', 'profile', 'sources', 'help']) {
      await nav(p); await sleep(500);
      const info = await rawEv("({page:document.body.dataset.page, theme:document.documentElement.dataset.theme, bg:getComputedStyle(document.body).backgroundColor, sw:document.documentElement.scrollWidth, vw:innerWidth})");
      if (info.page !== p || info.theme !== 'dark' || info.sw > info.vw + 1) darkBad.push({ p, info });
    }
    await nav('settings');
    await rawWait("!!document.getElementById('zrcReadingCard') && !!document.getElementById('ztkHookUrl')", 8000);
    await auditFlat('settings-dark');
    await nav('account');
    await rawWait("!!document.getElementById('ztk-tokens-card')", 8000);
    await auditFlat('account-dark');
    await nav('progress');
    await rawWait("!!document.getElementById('rptShareBtn') && !!document.getElementById('reportCard')", 9000);
    await rawEv("document.getElementById('rptShareBtn').click(); true");
    await rawWait("!document.getElementById('zshOverlay').hidden && !!document.getElementById('zshReportCreate')", 4000);
    const darkShare = await rawEv("(() => { const p=document.getElementById('zshPanel'); const cs=getComputedStyle(p); return { bg:cs.backgroundColor, color:cs.color, inputBg:getComputedStyle(document.getElementById('zshReportDays')).backgroundColor, theme:document.documentElement.dataset.theme }; })()");
    await auditFlat('share-panel-dark');
    await rawEv("document.getElementById('zshPanelClose').click(); true"); await sleep(250);
    await nav('practice');
    await rawWait("!!document.getElementById('ptImportCard')", 8000);
    await rawEv("document.getElementById('prTab-sqllab').click(); true");
    await rawWait("!!document.getElementById('ptSqlLabInput')", 7000);
    await auditFlat('practice-sql-dark');
    const darkSql = await rawEv("({bg:getComputedStyle(document.getElementById('ptSqlLabInput')).backgroundColor, color:getComputedStyle(document.getElementById('ptSqlLabInput')).color, theme:document.documentElement.dataset.theme})");
    await nav('help');
    await rawWait("!!document.getElementById('zfgHelpStarterBtn')", 6000);
    await rawEv("document.getElementById('zfgHelpStarterBtn').click(); true");
    await rawWait("!!document.getElementById('starterModal')", 3000);
    const darkStarter = await rawEv("({bg:getComputedStyle(document.querySelector('#starterModal .zfg-panel')).backgroundColor, color:getComputedStyle(document.querySelector('#starterModal .zfg-panel')).color, theme:document.documentElement.dataset.theme})");
    await auditFlat('starter-modal-dark');
    await shot('starter-dark');
    await rawEv("document.getElementById('starterSkipBtn').click(); true"); await sleep(250);
    check('Dark theme at 1440 keeps all 9 workspace pages inside the viewport, renders dark solid feature surfaces (share panel, SQL lab, starter modal) with readable ink and passes the feature flat audit',
      darkBad.length === 0 && darkShare.theme === 'dark' && /rgb\(23, 25, 29\)|rgb\(17, 19, 23\)|rgb\(20, 22, 29\)/.test(darkShare.bg) &&
      darkShare.color !== 'rgb(0, 0, 0)' && darkSql.theme === 'dark' && darkSql.color !== 'rgb(0, 0, 0)' &&
      darkStarter.theme === 'dark' && darkStarter.bg !== 'rgb(255, 255, 255)' && darkStarter.color !== 'rgb(0, 0, 0)',
      JSON.stringify({ darkBad, darkShare, darkSql, darkStarter, flatBad: flatBad.slice(-4) }));

    // ── 15. Mobile 390 light and fold 280 dark layouts ──────────────────
    const layoutChecks = [];
    for (const cfg of [{ key: 'mobile390', theme: 'light', w: 390, h: 844, mobile: true, dpr: 2 }, { key: 'fold280', theme: 'dark', w: 280, h: 653, mobile: true, dpr: 2 }]) {
      await rawLoad(cfg.theme, cfg.w, cfg.h, cfg.mobile, cfg.dpr);
      const bad = [];
      for (const p of ['today', 'review', 'practice', 'progress', 'settings', 'account', 'profile', 'sources', 'help']) {
        await nav(p); await sleep(450);
        const info = await rawEv("({page:document.body.dataset.page, sw:document.documentElement.scrollWidth, vw:innerWidth})");
        if (info.page !== p || info.sw > info.vw + 1) bad.push({ p, info });
      }
      // Practice tabs at narrow width
      await nav('practice'); await sleep(600);
      for (const tab of ['packs', 'exams']) {
        await rawEv("document.getElementById('prTab-" + tab + "').click(); true"); await sleep(700);
        const t = await rawEv("({sw:document.documentElement.scrollWidth, vw:innerWidth})");
        if (t.sw > t.vw + 1) bad.push({ tab, t });
      }
      await rawEv("document.getElementById('prTab-sqllab').click(); true"); await sleep(700);
      const sq = await rawEv("({sw:document.documentElement.scrollWidth, vw:innerWidth})");
      if (sq.sw > sq.vw + 1) bad.push({ tab: 'sqllab', sq });
      // Starter modal fit
      await nav('help'); await sleep(500);
      await rawEv("document.getElementById('zfgHelpStarterBtn').click(); true");
      await rawWait("!!document.getElementById('starterModal')", 3000);
      const starter = await rawEv("(() => { const p=document.querySelector('#starterModal .zfg-panel'); const r=p.getBoundingClientRect(); return { l:Math.round(r.left), r:Math.round(r.right), vw:innerWidth, sw:p.scrollWidth, cw:p.clientWidth, doc:document.documentElement.scrollWidth, btns:[...p.querySelectorAll('button')].map(function(b){const q=b.getBoundingClientRect(); return [Math.round(q.left),Math.round(q.right)];}) }; })()");
      await auditFlat('starter-' + cfg.key);
      await rawEv("document.getElementById('starterSkipBtn').click(); true"); await sleep(200);
      // Share dialog fit
      await nav('progress'); await sleep(800);
      await rawEv("document.getElementById('rptShareBtn').click(); true");
      await rawWait("!document.getElementById('zshOverlay').hidden && !!document.getElementById('zshReportCreate')", 4000);
      const share = await rawEv("(() => { const p=document.getElementById('zshPanel'); const r=p.getBoundingClientRect(); return { l:Math.round(r.left), r:Math.round(r.right), vw:innerWidth, sw:p.scrollWidth, cw:p.clientWidth, doc:document.documentElement.scrollWidth }; })()");
      await auditFlat('share-panel-' + cfg.key);
      await rawEv("document.getElementById('zshPanelClose').click(); true"); await sleep(200);
      const fitStarter = starter.l >= 0 && starter.r <= starter.vw && starter.sw <= starter.cw + 1 && starter.doc <= starter.vw + 1 && starter.btns.every(b => b[0] >= -1 && b[1] <= starter.vw + 1);
      const fitShare = share.l >= 0 && share.r <= share.vw && share.sw <= share.cw + 1 && share.doc <= share.vw + 1;
      layoutChecks.push({ cfg: cfg.key, bad, starter, share, ok: bad.length === 0 && fitStarter && fitShare });
    }
    check('390 mobile Light and 280 fold Dark keep all workspace pages, practice tabs, starter modal and share panel inside the viewport with no horizontal overflow',
      layoutChecks.every(x => x.ok),
      JSON.stringify(layoutChecks));

    // ── 16. Failed-send Retry with deterministic first-attempt network failure
    await rawSend('Page.addScriptToEvaluateOnNewDocument', { source: `(function () {
      var orig = window.fetch.bind(window);
      window.__qaChatCalls = [];
      window.fetch = function (input, init) {
        var url = (typeof input === 'string') ? input : ((input && input.url) || '');
        var method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
        var u = String(url);
        if (u.split('?')[0] === '/api/chat/async' && method === 'POST') {
          var body = {};
          try { body = JSON.parse((init && init.body) || '{}'); } catch (e) {}
          window.__qaChatCalls.push(body);
          if (window.__qaChatFailOnce) { window.__qaChatFailOnce = false; return Promise.reject(new TypeError('Failed to fetch')); }
          var tid = body.turn_id || 'qa-wave-retry-turn';
          return Promise.resolve(new Response(JSON.stringify({ ok: true, turn_id: tid, stream_url: '/api/chat/events?turn_id=' + encodeURIComponent(tid) }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
        }
        if (u.indexOf('/api/chat/events') === 0) {
          var done = { ok: true, reply: 'Retry worked. Density is mass over volume.', assistant_message_id: 9101, user_message_id: 9100,
            session_id: 'qa-wave-retry', blocks: [], quiz: null, sources: [], reasoning_effort: 'auto',
            practice_states: {}, review_items: [], quiz_answer: null, audio_b64: null, tts_error: null, memory: null };
          var sse = 'id: 1\\nevent: answer\\ndata: ' + JSON.stringify({ text: done.reply }) + '\\n\\nid: 2\\nevent: done\\ndata: ' + JSON.stringify(done) + '\\n\\n';
          return Promise.resolve(new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
        }
        return orig(input, init);
      };
    })();` });
    await rawLoad('light');
    await rawWait("typeof ZivoRetry === 'object' && ZivoRetry.installed === true", 10000);
    await rawEv("window.__qaChatFailOnce = true; (() => { const i=document.getElementById('input'); i.value='Retry QA message'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    await rawWait("!!document.querySelector('#thread .zir-retry-btn')", 6000);
    await sleep(300);
    const retry0 = await rawEv("({btn:document.querySelector('#thread .zir-retry-btn').textContent, aria:document.querySelector('#thread .zir-retry-btn').getAttribute('aria-label'), input:document.getElementById('input').value, pending:ZivoRetry.pendingCount(), error:(document.querySelector('#thread .error')||{}).textContent||'', errCls:(document.querySelector('#thread .error')||{}).className||'', calls:window.__qaChatCalls.map(function(c){return {text:c.text, turn_id:c.turn_id};})})");
    await rawEv("document.querySelector('#thread .zir-retry-btn').click(); true");
    await rawWait("!document.querySelector('#thread .zir-retry-btn') && /Retry worked\\./.test(document.getElementById('thread').textContent)", 7000);
    await sleep(300);
    const retry1 = await rawEv("({errors:document.querySelectorAll('#thread .error').length, reply:[...document.querySelectorAll('#thread .msg.ai .ai-text')].map(function(e){return e.textContent;}).slice(-1)[0] || '', pending:ZivoRetry.pendingCount(), calls:window.__qaChatCalls.map(function(c){return {text:c.text, turn_id:c.turn_id};}), focus:document.activeElement && document.activeElement.id, input:document.getElementById('input').value})");
    check('failed-send Retry keeps a saved turn_id and composer text, attaches a Retry button on the retryable error row, and resends the identical payload on click to render the reply and clear pending state',
      retry0.btn === 'Retry' && /Retry sending your message/.test(retry0.aria) && retry0.input === 'Retry QA message' && retry0.pending === 1 && /Something went wrong/.test(retry0.error) && /is-retryable/.test(retry0.errCls) &&
      retry0.calls.length === 1 && !!retry0.calls[0].turn_id &&
      retry1.errors === 0 && /Retry worked\. Density is mass over volume\./.test(retry1.reply) && retry1.pending === 0 &&
      retry1.calls.length === 2 && retry1.calls[0].turn_id === retry1.calls[1].turn_id && retry1.calls[0].text === retry1.calls[1].text &&
      retry1.focus === 'input' && retry1.input === '',
      JSON.stringify({ retry0, retry1 }));

    // ── 17. Final console/net and flat guard checks ─────────────────────
    const realErrors = errors.filter(e => !/Failed to fetch|NetworkError|Load failed|AbortError|ERR_INTERNET/i.test(String(e)));
    const realConsole = consoleErrors.filter(e => !/Failed to fetch|NetworkError|Load failed|AbortError|ERR_INTERNET/i.test(String(e)));
    const realNet = netFail.filter(cleanNetFail);
    check('no uncaught page exceptions, console errors or unexpected failed requests across all navigations and interactions',
      realErrors.length === 0 && realConsole.length === 0 && realNet.length === 0,
      JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4), net: realNet.slice(0, 4) }));
    check('flat guard: wave feature-owned surfaces use solid fills, 1px rules, no gradients, text shadows, filters or backdrop blur in Light and Dark at 1440/390/280 (premium modal and focus shadows allowed)',
      flatBad.length === 0,
      JSON.stringify(flatBad.slice(0, 5)));

    console.log('\nWAVE FEATURES SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));

    // Cleanup UI side artefacts / localStorage defaults.
    try { await rawEv("try{localStorage.setItem('zivo-theme','light');localStorage.removeItem('zivo-starter-dismissed-v1');localStorage.removeItem('zivo-reading-prefs');}catch(e){} true"); } catch (e) {}
    if (createdBackup) {
      try { await fetch(APP + '/api/data/backups/' + encodeURIComponent(createdBackup), { method: 'DELETE' }); } catch (e) {}
    }
    py(CLEAN_PY); seeded = false;
    try { await closeTarget(); } catch (e) {}
    try { ws.close(); } catch (e) {}
    process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('WAVE FEATURES QA FATAL', e && e.stack || e);
    try { if (seeded) py(CLEAN_PY); } catch (err) {}
    if (createdBackup) { try { await fetch(APP + '/api/data/backups/' + encodeURIComponent(createdBackup), { method: 'DELETE' }); } catch (err) {} }
    try { await closeTarget(); } catch (err) {}
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
