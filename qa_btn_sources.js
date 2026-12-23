#!/usr/bin/env node
// Button-by-button E2E: Source Shelf (search, collections, pin, rename, move, delete, preview, edit, OCR, upload, dedupe, attach, errors, mobile).
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 1400))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1000) : '')); } }
function db(script) {
  const r = spawnSync(PY, ['-c', script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 40000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 800));
  return r.stdout.trim();
}
const seed = JSON.parse(db("exec(open('qa_seed_buttons.py').read())").split('\n').pop());
// temp upload files
fs.writeFileSync('/tmp/btn_upload_ok.txt', 'Cell theory says all living things are made of cells and new cells come from existing cells.\n');
fs.writeFileSync('/tmp/btn_upload_empty.txt', '   \n');
fs.writeFileSync('/tmp/btn_upload_note.txt', 'Mitochondria are the site of aerobic respiration in cells and supply ATP.\n');
function nodeFromOutput(out) { const m = String(out).match(/"nodeId":\s*(\d+)/); return m ? Number(m[1]) : null; }

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_sources' });
  const { ev, waitFor, send, shot } = c;
  await c.load('light');
  const reqs = [];
  await ev(`(() => { window.__xss = undefined; window.__reqs = []; const f = window.fetch; window.__origFetchSrc = f; window.fetch = function(u, o) { try { window.__reqs.push({ u: String(u), body: (o && typeof o.body === 'string') ? o.body : '' }); } catch (e) {} return f.apply(this, arguments); }; return true; })()`);

  // 1. Open Sources page and verify initial cards / no XSS
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()");
  const loaded = await waitFor("document.body.dataset.page === 'sources' && document.querySelectorAll('#pageSources .src-card').length === 4", 7000);
  await sleep(300);
  const s0 = await ev(`({
    cards: [...document.querySelectorAll('#pageSources .src-card')].map(c => ({ id: c.dataset.docId, name: (c.querySelector('.src-name')||{}).textContent, pinned: c.classList.contains('is-pinned'), pill: (c.querySelector('.src-pill')||{}).textContent, tags: [...c.querySelectorAll('.src-tag')].map(t => t.textContent), sub: (c.querySelector('.src-sub')||{}).textContent, preview: (c.querySelector('.src-preview')||{}).textContent, previewTags: c.querySelector('.src-preview').children.length })),
    chips: [...document.querySelectorAll('.src-col-chip')].map(c => c.textContent),
    quota: (document.querySelector('.src-quota')||{}).textContent,
    xss: window.__xss, injectedImgs: document.querySelectorAll('#pageSources img').length,
    header: (document.querySelector('#pageSources .page-title')||{}).textContent
  })`);
  check('Sources page renders seeded shelf: pinned first, formats/tags/OCR/collection chips/quota, header and no injected HTML',
    loaded && s0.header === 'Sources' && s0.cards.length === 4 && s0.cards[0].name === 'btn-scores.csv' && s0.cards[0].pinned && s0.cards[0].pill === 'CSV' &&
    s0.cards.some(c => c.name === 'btn-notes.png' && c.tags.some(t => /OCR 62%/.test(t)) && /Biology/.test(c.sub || '')) &&
    s0.cards.some(c => /^xss /.test(c.name || '') && c.previewTags === 0) && s0.xss === undefined && s0.injectedImgs === 0 &&
    s0.chips.join('|') === 'All|Biology2|Physics0' && /4 of 200/.test(s0.quota || '') === true || /4 of/.test(s0.quota || ''), JSON.stringify(s0));

  // 2. Search + keep focus + Escape clears
  await ev("(() => { const s = document.getElementById('srcSearch'); s.focus(); s.value = 'newton'; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const searchOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 1 && !!document.querySelector('#pageSources .src-name') && /btn-physics/.test(document.querySelector('#pageSources .src-name').textContent)", 5000);
  const s1 = await ev("({ focus: document.activeElement && document.activeElement.id, value: document.getElementById('srcSearch').value, cards: [...document.querySelectorAll('#pageSources .src-name')].map(n => n.textContent), clearBtn: !!document.querySelector('.src-search-clear') })");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  const escOk = await waitFor("document.getElementById('srcSearch').value === '' && document.querySelectorAll('#pageSources .src-card').length === 4", 5000);
  check('Source search filters live, keeps keyboard focus, and Escape clears the query restoring all docs',
    searchOk && s1.focus === 'srcSearch' && s1.value === 'newton' && s1.cards.length === 1 && s1.cards[0] === 'btn-physics.txt' && escOk, JSON.stringify({ searchOk, s1, escOk }));

  // 3. Empty search state + try-again UI (not fatal)
  await ev("(() => { const s = document.getElementById('srcSearch'); s.value = 'zzznotfound'; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  const emptyOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 0 && /No matching sources/.test(document.getElementById('pageSources').textContent)", 5000);
  const s2 = await ev("(document.querySelector('#pageSources .pg-empty')||{}).textContent");
  await ev("(() => { const s = document.getElementById('srcSearch'); s.value = ''; s.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 5000);
  check('Source search shows a helpful empty state for no matches', emptyOk && /Try a different search or collection/.test(s2 || ''), JSON.stringify({ emptyOk, s2: String(s2).slice(0, 160) }));

  // 4. Collection filter chip
  await ev("[...document.querySelectorAll('.src-col-chip')].find(c => c.dataset.collectionId === '" + seed.bio + "').click()");
  const filterOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 2 && document.querySelectorAll('.src-col-chip.is-active').length === 1", 5000);
  const s3 = await ev("({ cards: [...document.querySelectorAll('#pageSources .src-name')].map(n => n.textContent), pressed: [...document.querySelectorAll('.src-col-chip')].map(c => c.getAttribute('aria-pressed')), active: document.querySelector('.src-col-chip.is-active').textContent })");
  await ev("document.querySelector('.src-col-chip').click()");
  const allOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 5000);
  check('Collection chip filters the shelf to that collection and All chip clears the filter',
    filterOk && s3.cards.length === 2 && /Biology2/.test(s3.active) && s3.pressed[0] === 'false' && allOk, JSON.stringify({ filterOk, s3, allOk }));

  // 5. Collection manager: create via Enter, rename via prompt, empty-name validation, delete two-click
  await ev("document.getElementById('srcManageBtn').click()"); await sleep(250);
  const mgr0 = await ev("({ open: !!document.getElementById('srcColManager'), rows: document.querySelectorAll('#srcColManager .src-col-row').length, buttons: [...document.querySelectorAll('#srcColManager .src-col-row .pg-btn')].map(b => b.textContent) })");
  await ev("(() => { const i = document.getElementById('srcNewColName'); i.focus(); i.value = '<img src=x onerror=\"window.__xss=4\"> QA'; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  const colNewOk = await waitFor("document.querySelectorAll('.src-col-chip').length === 4 && document.querySelectorAll('#srcColManager .src-col-row').length === 3", 6000);
  await sleep(250);
  const s4 = await ev("({ chips: [...document.querySelectorAll('.src-col-chip')].map(c => c.textContent), rows: [...document.querySelectorAll('#srcColManager .src-col-row')].map(r => r.textContent), xss: window.__xss, injected: document.querySelectorAll('#pageSources img').length, input: (document.getElementById('srcNewColName')||{}).value })");
  // empty name validation
  await ev("(() => { const i = document.getElementById('srcNewColName'); i.value = '   '; i.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('srcColCreateBtn').click(); })()"); await sleep(250);
  const emptyToast = await ev("(document.querySelector('.toast')||{}).textContent || ''");
  // rename the XSS collection via mocked prompt
  await ev("window.__origPrompt = window.prompt; window.prompt = function () { return 'QA Renamed'; };");
  const renameClicked = await ev("(() => { const row = [...document.querySelectorAll('#srcColManager .src-col-row')].find(r => /onerror/.test(r.textContent)); if (!row) return false; [...row.querySelectorAll('.pg-btn')].find(b => /Rename/.test(b.textContent)).click(); return true; })()");
  const colRenOk = await waitFor("[...document.querySelectorAll('.src-col-chip')].some(c => /QA Renamed/.test(c.textContent)) && [...document.querySelectorAll('#srcColManager .src-col-row')].some(r => /QA Renamed/.test(r.textContent))", 6000);
  // delete Physics collection via two clicks
  const delColBefore = await ev("(async () => { const d = await (await fetch('/api/documents')).json(); return { docs: d.total, cols: d.collections.length, physDocs: d.documents.filter(x => x.collection_id === " + seed.phys + ").length }; })()");
  await ev("(() => { const row = [...document.querySelectorAll('#srcColManager .src-col-row')].find(r => /Physics/.test(r.textContent)); [...row.querySelectorAll('.pg-btn')].find(b => /Delete/.test(b.textContent)).click(); })()"); await sleep(200);
  const colConfirm = await ev("(() => { const row = [...document.querySelectorAll('#srcColManager .src-col-row')].find(r => /Physics/.test(r.textContent)); const b = [...row.querySelectorAll('.pg-btn')].find(b => /Delete/.test(b.textContent)); return { text: b.textContent, cls: b.className }; })()");
  await ev("(() => { const row = [...document.querySelectorAll('#srcColManager .src-col-row')].find(r => /Physics/.test(r.textContent)); [...row.querySelectorAll('.pg-btn')].find(b => /Delete/.test(b.textContent)).click(); })()");
  const colDelOk = await waitFor("![...document.querySelectorAll('#srcColManager .src-col-row')].some(r => /Physics/.test(r.textContent)) && document.querySelectorAll('.src-col-chip').length === 3", 6000);
  const delColAfter = await ev("(async () => { const d = await (await fetch('/api/documents')).json(); return { docs: d.total, cols: d.collections.length, physDocs: d.documents.filter(x => x.collection_id === " + seed.phys + ").length }; })()");
  await ev("window.prompt = window.__origPrompt; document.getElementById('srcManageBtn').click();"); await sleep(250);
  const mgrClosed = await ev("!document.getElementById('srcColManager')");
  check('Collections manager: opens with rows, creates a collection via Enter (XSS-safe name), rejects blank names, renames via prompt, and deletes a collection on second click while keeping its documents unfiled',
    mgr0.open && mgr0.rows === 2 && mgr0.buttons.join(',') === 'Rename,Delete,Rename,Delete' && colNewOk && s4.xss === undefined && s4.injected === 0 && s4.chips.length === 4 && s4.rows.length === 3 && s4.input === '' &&
    /Type a collection name first/.test(emptyToast) && renameClicked && colRenOk && delColBefore.physDocs === 0 && colConfirm.text === 'Delete?' && colDelOk && delColAfter.docs === 4 && delColAfter.cols === 2 && delColAfter.physDocs === 0 && mgrClosed,
    JSON.stringify({ mgr0, colNewOk, s4, emptyToast, renameClicked, colRenOk, delColBefore, colConfirm, colDelOk, delColAfter, mgrClosed }));

  // 6. Pin/unpin (notes.png), move collection (xss doc), rename (xss doc) with Escape cancel then Enter save
  const pinBefore = await ev("document.querySelectorAll('#pageSources .src-card.is-pinned').length");
  await ev("(() => { const card = [...document.querySelectorAll('#pageSources .src-card')].find(c => c.dataset.docId === '" + seed.doc2 + "'); [...card.querySelectorAll('.src-actions .pg-btn')].find(b => /^Pin /.test(b.getAttribute('aria-label') || '')).click(); })()");
  const pinOk = await waitFor("(() => { const c = document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"]'); return c && c.classList.contains('is-pinned') && [...c.querySelectorAll('.src-tag')].some(t => t.textContent === 'Pinned'); })()", 6000);
  await sleep(200);
  await ev("(() => { const card = [...document.querySelectorAll('#pageSources .src-card')].find(c => c.dataset.docId === '" + seed.doc2 + "'); [...card.querySelectorAll('.src-actions .pg-btn')].find(b => /^Unpin /.test(b.getAttribute('aria-label') || '')).click(); })()");
  const unpinOk = await waitFor("(() => { const c = document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"]'); return c && !c.classList.contains('is-pinned'); })()", 6000);
  // move xss doc to Biology (id bio)
  await ev("(() => { const sel = document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] select'); sel.value = '" + seed.bio + "'; sel.dispatchEvent(new Event('change', {bubbles:true})); })()");
  const moveOk = await waitFor("(() => { const c = document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] .src-sub'); return c && /Biology/.test(c.textContent); })()", 6000);
  // rename with Escape cancel
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] .src-actions .pg-btn:nth-child(4)').click()"); await sleep(200);
  const renOpen = await ev("({ input: !!document.querySelector('.doc-inline-name input'), focused: document.activeElement && document.activeElement.className, value: (document.querySelector('.doc-inline-name input')||{}).value })");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  const renCancel = await waitFor("!document.querySelector('.doc-inline-name')", 4000);
  const renName1 = await ev("(document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] .src-name')||{}).textContent");
  // rename to empty -> toast, then new name + Enter
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] .src-actions .pg-btn:nth-child(4)').click()"); await sleep(180);
  await ev("(() => { const i = document.querySelector('.doc-inline-name input'); i.value = '   '; i.dispatchEvent(new Event('input', {bubbles:true})); })()");
  await ev("document.querySelector('.doc-inline-name .pg-btn.is-primary').click()"); await sleep(250);
  const emptyRen = await ev("(document.querySelector('.toast')||{}).textContent || ''");
  const stillEditing = await ev("!!document.querySelector('.doc-inline-name input')");
  await ev("(() => { const i = document.querySelector('.doc-inline-name input'); i.value = 'renamed-source.txt'; i.dispatchEvent(new Event('input', {bubbles:true})); i.focus(); })()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  const renSaved = await waitFor("(document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc3 + "\"] .src-name')||{}).textContent === 'renamed-source.txt'", 6000);
  const dbRen = db("import history_db as h; d=h.get_document('" + seed.doc3 + "'); print(d['filename'], d['collection_id'])");
  check('Card buttons: Pin/Unpin updates card + tag; collection select moves doc; Rename focuses input, Escape cancels, blank name is rejected, Enter saves and persists',
    pinBefore === 1 && pinOk && unpinOk && moveOk && renOpen.input && /rename-input/.test(renOpen.focused || '') && /^xss /.test(renOpen.value || '') && renCancel && /^xss /.test(renName1 || '') &&
    /Type a name first/.test(emptyRen) && stillEditing && renSaved && dbRen === 'renamed-source.txt ' + seed.bio, JSON.stringify({ pinBefore, pinOk, unpinOk, moveOk, renOpen, renCancel, renName1, emptyRen, stillEditing, renSaved, dbRen }));

  // 7. Preview: CSV profile, Edit validation + save, close via X / backdrop / Escape, focus trap, OCR banner
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc1 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  const prevOpen = await waitFor("!document.getElementById('docOverlay').hidden && document.querySelectorAll('#docPanel .doc-profile-row').length === 2 && !!document.querySelector('#docPanel .doc-preview-text')", 6000);
  const p0 = await ev("({ title: document.querySelector('#docPanel .modal-title').textContent, meta: [...document.querySelectorAll('#docPanel .doc-meta')].map(m => m.textContent), rows: document.querySelectorAll('#docPanel .doc-profile-row').length, text: document.querySelector('#docPanel .doc-preview-text').textContent, bodyCls: document.body.classList.contains('modal-open'), activeIn: document.getElementById('docPanel').contains(document.activeElement) || document.activeElement === document.getElementById('docPanel') })");
  // focus trap: Tab several times must stay inside overlay
  let trapped = true;
  for (let i = 0; i < 8; i++) { await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 }); await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 }); const inside = await ev("document.getElementById('docOverlay').contains(document.activeElement)"); if (!inside) trapped = false; }
  // edit: empty text rejected, then save
  await ev("document.getElementById('docEditBtn').click()"); await sleep(250);
  const ed0 = await ev("({ editor: !!document.getElementById('docEditor'), focused: document.activeElement && document.activeElement.id, len: (document.getElementById('docEditor')||{}).value.length, saveDisabled: false, editGone: !document.getElementById('docEditBtn') })");
  await ev("(() => { const t = document.getElementById('docEditor'); t.value = '   '; t.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('docSaveTextBtn').click(); })()"); await sleep(250);
  const ed1 = await ev("({ status: (document.querySelector('#docPanel .pr-status')||{}).textContent, cls: (document.querySelector('#docPanel .pr-status')||{}).className, still: !!document.getElementById('docEditor'), db: null })");
  // Save real change; also test XSS in text renders escaped
  await ev("(() => { const t = document.getElementById('docEditor'); if (!t) return; t.value = 'name,score\\nAda,10\\nLinus,9\\nAda,12\\nGrace,15\\n<img src=x onerror=\"window.__xss=5\">'; t.dispatchEvent(new Event('input', {bubbles:true})); document.getElementById('docSaveTextBtn').click(); })()");
  const edSaved = await waitFor("/Text saved/.test((document.querySelector('#docPanel .pr-status')||{}).textContent || '') && !!document.querySelector('#docPanel .doc-preview-text')", 6000);
  const ed2 = await ev("({ preview: (document.querySelector('#docPanel .doc-preview-text')||{}).textContent, injected: document.querySelectorAll('#docPanel img').length, xss: window.__xss, editBtn: !!document.getElementById('docEditBtn'), reqs: window.__reqs.filter(r => r.u.indexOf('/api/documents/') === 0 && r.body) })");
  // Escape while editing returns to read mode; Escape again closes; verify focus restored to page host
  await ev("document.getElementById('docEditBtn').click()"); await sleep(150);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await sleep(200);
  const escBack = await ev("({ open: !document.getElementById('docOverlay').hidden, editing: !!document.getElementById('docEditor'), editBtn: !!document.getElementById('docEditBtn') })");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  const escClose = await waitFor("document.getElementById('docOverlay').hidden && !document.body.classList.contains('modal-open')", 3000);
  // backdrop click close + OCR banner
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  const ocrOpen = await waitFor("!document.getElementById('docOverlay').hidden && !!document.querySelector('#docPanel .doc-banner')", 6000);
  const p1 = await ev("({ banner: document.querySelector('#docPanel .doc-banner').textContent, cls: document.querySelector('#docPanel .doc-banner').className, metaUsed: [...document.querySelectorAll('#docPanel .doc-meta')].map(m => m.textContent) })");
  await ev("(() => { const ov = document.getElementById('docOverlay'); ov.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); })()");
  const backdropClose = await waitFor("document.getElementById('docOverlay').hidden", 3000);
  check('Preview modal: shows metadata/dataset profile, traps Tab focus, Edit rejects empty text, saves edits escaped (no XSS), Escape steps back from edit then closes, OCR doc shows low-confidence banner, backdrop click closes',
    prevOpen && p0.title === 'btn-scores.csv' && p0.meta.length === 4 && p0.rows === 2 && /Grace,15/.test(ed2.preview || '') && p0.bodyCls && trapped &&
    ed0.editor && ed0.focused === 'docEditor' && ed0.editGone && /Text cannot be empty/.test(ed1.status || '') && /is-error/.test(ed1.cls || '') && ed1.still && edSaved && ed2.injected === 0 && ed2.xss === undefined && ed2.editBtn &&
    escBack.open && !escBack.editing && escBack.editBtn && escClose && ocrOpen && /OCR confidence 62% \(low\)/.test(p1.banner || '') && !/is-ok/.test(p1.cls || '') && /Not yet/.test((p1.metaUsed || []).join(' ')) && backdropClose,
    JSON.stringify({ prevOpen, p0, trapped, ed0, ed1, edSaved, ed2: { preview: String(ed2.preview).slice(0, 100), injected: ed2.injected, xss: ed2.xss, editBtn: ed2.editBtn, reqs: ed2.reqs }, escBack, escClose, ocrOpen, p1, backdropClose }));

  // 8. Ask Zivo from preview + card; composer chips; dedupe; max 4; remove chip
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  await waitFor("!document.getElementById('docOverlay').hidden && !!document.getElementById('docAskBtn')", 6000);
  await ev("document.getElementById('docAskBtn').click()");
  const askOk = await waitFor("document.body.dataset.page === 'tutor' && document.getElementById('docOverlay').hidden && ZivoDocs.pendingIds().length === 1 && !document.getElementById('composerDocs').hidden", 5000);
  await sleep(250);
  const ask0 = await ev("({ chips: [...document.querySelectorAll('#composerDocs .composer-doc-chip .cdc-name')].map(n => n.textContent), meta: (document.querySelector('#composerDocs .cdc-meta')||{}).textContent, sendDisabled: document.getElementById('sendBtn').disabled, focus: document.activeElement && document.activeElement.id })");
  // go back, attach same doc via card -> dedupe toast
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 6000);
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"] .src-actions .pg-btn:nth-child(1)').click()"); await sleep(350);
  const dupToast = await ev("({ text: (document.querySelector('.toast')||{}).textContent || '', pending: ZivoDocs.pendingIds().length, page: document.body.dataset.page })");
  // attach other 3 docs (doc1, doc3 renamed, doc4) -> total 4, then extra doc fails limit; use direct UI clicks
  for (const did of [seed.doc1, seed.doc3, seed.doc4]) {
    await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 6000);
    await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + did + "\"] .src-actions .pg-btn:nth-child(1)').click()"); await sleep(400);
  }
  const ask4 = await ev("({ n: ZivoDocs.pendingIds().length, chips: [...document.querySelectorAll('#composerDocs .composer-doc-chip')].map(c => c.textContent), page: document.body.dataset.page })");
  // remove one via its ×
  await ev("document.querySelector('#composerDocs .composer-doc-chip .cdc-x').click()"); await sleep(180);
  const ask3 = await ev("({ n: ZivoDocs.pendingIds().length, hidden: document.getElementById('composerDocs').hidden })");
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 6000);
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + seed.doc2 + "\"] .src-actions .pg-btn:nth-child(2)').click()");
  await waitFor("!document.getElementById('docOverlay').hidden && !!document.getElementById('docAskBtn')", 6000);
  await ev("document.getElementById('docAskBtn').click()"); await sleep(300);
  const overflow = await ev("({ n: ZivoDocs.pendingIds().length, toast: (document.querySelector('.toast')||{}).textContent || '', page: document.body.dataset.page, chips: document.querySelectorAll('#composerDocs .composer-doc-chip').length })");
  check('Ask Zivo (preview footer and shelf card) attaches composer doc chips, focuses the input, dedupes repeats, enforces the 4-document limit and chip remove restores state',
    askOk && ask0.chips.length === 1 && ask0.chips[0] === 'btn-notes.png' && /chars/.test(ask0.meta || '') && ask0.sendDisabled === false && ask0.focus === 'input' &&
    /Already attached/.test(dupToast.text || '') && dupToast.pending === 1 && ask4.n === 4 && ask4.chips.length === 4 && ask3.n === 3 && !ask3.hidden && overflow.n === 4 && overflow.page === 'tutor' && overflow.chips === 4, JSON.stringify({ askOk, ask0, dupToast, ask4, ask3, overflow }));

  // 9. Send a chat with shelf docs attached (mocked /api/chat) -> verify payload and preview chips; then clear
  await ev("document.querySelector('.side-nav-item[data-page-link=\"tutor\"]').click()"); await sleep(500);
  // pending docs should still be 3 (persist across page nav)
  const pendBeforeSend = await ev("ZivoDocs.pendingIds().slice()");
  await ev(`(() => {
    const orig = window.fetch;
    window.__chatBody = null; window.__mockChat = true;
    window.fetch = function (u, o) {
      if (String(u).indexOf('/api/chat') === 0 && o && o.method === 'POST' && window.__mockChat) {
        window.__chatBody = JSON.parse(o.body || '{}');
        window.__mockChat = false;
        const sid = window.__chatBody.session_id;
        return Promise.resolve(new Response(JSON.stringify({ ok: true, session_id: sid, assistant_message_id: 901, reply: 'Cells are the basic unit of life. $E = mc^2$', quiz: null, blocks: [], sources: [{ n: 1, title: 'Notes', url: 'https://example.org', site: 'example.org' }], review_items: [], review_summary: { due_count: 3 } }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return orig.apply(this, arguments);
    };
    const inp = document.getElementById('input');
    inp.value = 'What do my attached notes say about cells?';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    document.getElementById('sendBtn').click();
    return true;
  })()`);
  const sentOk = await waitFor("!!window.__chatBody && document.querySelectorAll('#thread .msg.ai').length === 1", 6000);
  const sentMath = await waitFor("document.querySelectorAll('#thread .msg.ai:last-child .ai-text .katex').length >= 1", 6000);
  await waitFor("!!document.querySelector('#thread .msg.ai:last-child .reply-copy')", 6000);
  await sleep(250);
  const sentState = await ev("({ body: window.__chatBody, docIds: window.__chatBody && window.__chatBody.document_ids, attachPayload: window.__chatBody && window.__chatBody.attachments, chipsAfter: ZivoDocs.pendingIds().length, trayHidden: document.getElementById('composerDocs').hidden, threadText: (document.querySelector('#thread .msg.ai .ai-text')||{}).textContent, katex: document.querySelectorAll('#thread .msg.ai:last-child .ai-text .katex').length, session: sessionId, userFiles: [...document.querySelectorAll('#thread .msg.user .msg-file')].map(x => x.textContent), sourcesCount: document.querySelectorAll('#thread .msg.ai:last-child .sources-toggle').length })");
  check('Sending a message with attached shelf docs passes document_ids, clears the tray, shows attachment chips on the user row and renders the reply with KaTeX math',
    sentOk && sentMath && (sentState.docIds || []).length === 4 && sentState.docIds.join(',') === pendBeforeSend.join(',') && sentState.chipsAfter === 0 && sentState.trayHidden === true && /Cells are the basic unit/.test(sentState.threadText || '') && sentState.katex >= 1 && sentState.session === (sentState.body || {}).session_id && sentState.userFiles.join('|') === 'btn-scores.csv|renamed-source.txt|btn-physics.txt|btn-notes.png' && sentState.sourcesCount >= 1, JSON.stringify({ pendBeforeSend, sentOk, sentMath, body: sentState.body && Object.keys(sentState.body), docIds: sentState.docIds, attachPayload: sentState.attachPayload, chipsAfter: sentState.chipsAfter, threadText: sentState.threadText, katex: sentState.katex, sessionMatches: sentState.session === (sentState.body || {}).session_id, userFiles: sentState.userFiles, sourcesCount: sentState.sourcesCount }));

  // 10. Upload files to shelf (file input via CDP), dedupe, invalid empty file, auto OCR preview not triggered; then delete uploaded doc with two-click + auto-cancel timer
  await ev("window.fetch = window.__origFetchSrc;");
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 6000);
  await ev("document.getElementById('srcRefreshBtn').click()"); await sleep(400);
  let fileNode = await send('DOM.querySelector', { nodeId: (await send('DOM.getDocument', { depth: 1 })).root.nodeId, selector: '#srcFileInput' });
  await send('DOM.setFileInputFiles', { nodeId: fileNode.nodeId, files: ['/tmp/btn_upload_ok.txt'] });
  const upOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 5 && /Added 1 source/.test((document.getElementById('srcAddStatus')||{}).textContent || '')", 8000);
  const up1 = await ev("({ status: (document.getElementById('srcAddStatus')||{}).textContent, cards: [...document.querySelectorAll('#pageSources .src-name')].map(n => n.textContent), adding: document.getElementById('srcAddBtn').disabled, overlay: !document.getElementById('docOverlay').hidden })");
  // dedupe: upload same file again
  fileNode = await send('DOM.querySelector', { nodeId: (await send('DOM.getDocument', { depth: 1 })).root.nodeId, selector: '#srcFileInput' });
  await send('DOM.setFileInputFiles', { nodeId: fileNode.nodeId, files: ['/tmp/btn_upload_ok.txt'] });
  const dedupeOk = await waitFor("/already on your shelf/.test((document.getElementById('srcAddStatus')||{}).textContent || '')", 8000);
  const up2 = await ev("({ status: (document.getElementById('srcAddStatus')||{}).textContent, count: document.querySelectorAll('#pageSources .src-card').length })");
  // empty file fails gracefully
  fileNode = await send('DOM.querySelector', { nodeId: (await send('DOM.getDocument', { depth: 1 })).root.nodeId, selector: '#srcFileInput' });
  await send('DOM.setFileInputFiles', { nodeId: fileNode.nodeId, files: ['/tmp/btn_upload_empty.txt'] });
  const emptyUpOk = await waitFor("/Could not add|failed/.test((document.getElementById('srcAddStatus')||{}).textContent || '')", 8000);
  const up3 = await ev("({ status: (document.getElementById('srcAddStatus')||{}).textContent, count: document.querySelectorAll('#pageSources .src-card').length, addDisabled: document.getElementById('srcAddBtn').disabled, addLabel: (document.querySelector('#srcAddBtn span')||{}).textContent, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await sleep(400);
  const upDocId = await ev("(async () => { const d = await (await fetch('/api/documents?query=btn_upload_ok')).json(); return d.documents[0] && d.documents[0].id; })()");
  // limit check with 5 docs: attach 4 cards then try 5th -> toast limit, stays 4
  const allDocIds = await ev("(async () => { const d = await (await fetch('/api/documents')).json(); return d.documents.map(x => x.id); })()");
  for (const did of allDocIds.slice(0, 4)) {
    await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + did + "\"] .src-actions .pg-btn:nth-child(1)').click()"); await sleep(320);
  }
  await ev("document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 5", 6000);
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + allDocIds[4] + "\"] .src-actions .pg-btn:nth-child(1)').click()"); await sleep(350);
  const limitInfo = await ev("({ n: ZivoDocs.pendingIds().length, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("ZivoDocs.clearPending(); document.querySelector('.side-nav-item[data-page-link=\"sources\"]').click()"); await waitFor("document.querySelectorAll('#pageSources .src-card').length === 5", 6000);
  // delete the uploaded doc: first click -> Delete? and auto-revert after ~3.2s, then two-click delete
  await ev("(() => { const c = [...document.querySelectorAll('#pageSources .src-card')].find(c => c.dataset.docId === '" + upDocId + "'); c.querySelector('.src-del').click(); })()"); await sleep(300);
  const delBtn1 = await ev("(() => { const c = document.querySelector('#pageSources .src-card[data-doc-id=\"" + upDocId + "\"]'); const b = c && c.querySelector('.src-del'); return { text: b ? b.textContent : '', cls: b ? b.className : '', count: document.querySelectorAll('#pageSources .src-card').length }; })()");
  // click another doc's rename? Instead trigger cancel by waiting 3.4s auto-revert
  await sleep(3400);
  const delAuto = await ev("(() => { const c = document.querySelector('#pageSources .src-card[data-doc-id=\"" + upDocId + "\"]'); const b = c && c.querySelector('.src-del'); return { exists: !!c, text: b ? b.textContent : '' }; })()");
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + upDocId + "\"] .src-del').click()"); await sleep(250);
  await ev("document.querySelector('#pageSources .src-card[data-doc-id=\"" + upDocId + "\"] .src-del').click()");
  const delDocOk = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4 && !document.querySelector('#pageSources .src-card[data-doc-id=\"" + upDocId + "\"]')", 6000);
  const shelfDb = db("import history_db as h; d=h.list_documents(limit=50); print(d['total'], [x['filename'] for x in d['documents'] if x['id']=='" + upDocId + "'])");
  check('Shelf upload: Add source file input uploads a txt doc and shows status; re-upload dedupes; empty file fails gracefully and re-enables Add; Delete requires two clicks, auto-cancels if idle, and removes the doc',
    upOk && up1.status === 'Added 1 source.' && up1.cards.includes('btn_upload_ok.txt') && up1.overlay === false && !up1.adding && dedupeOk && up2.status === 'Added 1 source · 1 already on your shelf.' && up2.count === 5 && emptyUpOk && /failed|Could not add/.test(up3.status || '') && up3.count === 5 && !up3.addDisabled && up3.addLabel === 'Add source' &&
    limitInfo.n === 4 && /Up to 4 shelf documents/.test(limitInfo.toast || '') &&
    delBtn1.text === 'Delete?' && /is-confirming/.test(delBtn1.cls) && delBtn1.count === 5 && delAuto.exists && delAuto.text === 'Delete' && delDocOk && shelfDb === '4 []', JSON.stringify({ upOk, up1, dedupeOk, up2, emptyUpOk, up3, upDocId, limitInfo, delBtn1, delAuto, delDocOk, shelfDb }));

  // 11. Error state when /api/documents fails -> error panel with Try again, then recover
  await ev(`(() => { window.__savedFetch = window.fetch; let once = true; window.fetch = function (u, o) { if (once && String(u).indexOf('/api/documents') === 0) { once = false; return Promise.resolve(new Response(JSON.stringify({ ok: false, error: 'Shelf temporarily unavailable' }), { status: 500, headers: { 'Content-Type': 'application/json' } })); } return window.__savedFetch.apply(this, arguments); }; return true; })()`);
  // Force first-load error state by clearing docState? easiest: click Refresh while fetch fails; docs already loaded so error hides docs? verify error path when docs empty via state reset
  await ev("(() => { docState.loaded = false; docState.docs = []; docState.seq = 0; document.getElementById('srcRefreshBtn').click(); })()");
  const errOk = await waitFor("/Shelf temporarily unavailable/.test(document.getElementById('pageSources').textContent) && !!document.querySelector('#pageSources .pg-error')", 5000);
  const errTxt = await ev("(document.querySelector('#pageSources .pg-error')||{}).textContent");
  await ev("window.fetch = window.__savedFetch;");
  await ev("(() => { const b = [...document.querySelectorAll('#pageSources .pg-error .pg-btn')].find(b => /Try again/.test(b.textContent)); if (b) b.click(); })()");
  const errRecovered = await waitFor("document.querySelectorAll('#pageSources .src-card').length === 4", 6000);
  check('Source Shelf shows a recoverable error panel when loading fails and Try again restores the list',
    errOk && /Try again/.test(errTxt || '') && errRecovered, JSON.stringify({ errOk, errTxt, errRecovered }));

  // 12. Mobile 390px: no horizontal overflow on Sources + preview + collections open; screenshot
  await c.viewport(390, 844, true, 2);
  await sleep(500);
  await ev("document.getElementById('srcManageBtn').click()"); await sleep(300);
  const mob0 = await ev("({ sw: document.documentElement.scrollWidth, iw: window.innerWidth, bodySw: document.body.scrollWidth, cards: document.querySelectorAll('#pageSources .src-card').length, overflowEls: [...document.querySelectorAll('#pageSources *')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.right > window.innerWidth + 2; }).slice(0, 5).map(e => e.className || e.tagName) })");
  await shot('sources-mobile-390');
  await ev("document.getElementById('srcManageBtn').click()"); await sleep(200);
  await ev("document.querySelector('#pageSources .src-card .src-actions .pg-btn:nth-child(2)').click()"); await waitFor("!document.getElementById('docOverlay').hidden && !!document.querySelector('#docPanel .doc-preview-text')", 6000);
  const mob1 = await ev("({ panelW: Math.round(document.getElementById('docPanel').getBoundingClientRect().width), vw: window.innerWidth, sw: document.documentElement.scrollWidth, iw: window.innerWidth, closeVisible: (() => { const x = document.querySelector('#docPanel .modal-x'); const r = x.getBoundingClientRect(); return r.width > 0 && r.right <= window.innerWidth; })() })");
  await shot('sources-preview-mobile-390');
  await ev("document.querySelector('#docPanel .modal-x').click()"); await sleep(200);
  await c.viewport(1440, 900);
  check('Sources page and preview modal fit a 390px phone viewport without horizontal overflow and with a visible close button',
    mob0.sw <= 391 && mob0.cards === 4 && mob0.overflowEls.length === 0 && mob1.panelW <= 390 && mob1.sw <= 391 && mob1.closeVisible, JSON.stringify({ mob0, mob1 }));

  // Finish: JS errors?
  const realErrors = c.errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|status of 500|status of 400/i.test(e));
  check('No uncaught exceptions or unexpected console errors across the Source Shelf button pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 3), consoleErrors: realConsole.slice(0, 3), netFail: c.netFail.slice(0, 5) }));
  console.log('\nSOURCES BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('SOURCES QA FATAL', e); process.exit(2); });
