#!/usr/bin/env node
/* Notes studio QA: page shell, editable handwriting sheet, style/paper switching, autosave, source tabs, upload, export PNG/PDF, quiz handoff, mobile and dark fit. */
const fs = require('fs');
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
const CLEAN_SQL = "import history_db\nhistory_db.init_db()\nwith history_db._connect() as c:\n    c.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')\n";

async function main() {
  seedDb("import history_db, json\nhistory_db.init_db()\nwith history_db._connect() as c:\n    c.execute('TRUNCATE TABLE notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')\nn = history_db.save_note(title='Photosynthesis starter', subtitle='How plants make food', source_kind='text', source_label='Pasted notes', mode='detailed', style='student', paper='ruled', kind='notes', content={'title':'Photosynthesis starter','subtitle':'How plants make food','sections':[{'heading':'Light capture','points':['Chlorophyll absorbs light energy.','Water is split into oxygen and hydrogen.']},{'heading':'Sugar building','points':['Carbon dioxide is fixed into glucose.']}]})\nprint(json.dumps({'id': n['id']}))");
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_notes_qa' });
  const { ev, send } = c;
  await c.load('light');
  await ev("navigatePage('notes')");
  const booted = await c.waitFor("document.body.dataset.page === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 10000);
  check('Notes studio page opens from navigation and loads saved sheets', booted);
  await sleep(300);

  const shell = await ev("(() => { const st = ZivoNotes.state(); return { navActive: document.querySelector('.side-nav-item[data-page-link=notes]').classList.contains('is-active'), tabs: document.querySelectorAll('.ns-tab').length, kinds: document.querySelectorAll('.ns-seg-btn').length, modes: document.querySelectorAll('.ns-mode').length, styles: document.querySelectorAll('.ns-style-opt').length, papers: document.querySelectorAll('.ns-paper-opt').length, saved: document.querySelectorAll('.ns-note-card').length, currentId: st.current && st.current.id, title: document.getElementById('nsTitleEdit') && document.getElementById('nsTitleEdit').textContent, paper: document.querySelector('.ns-paper') && document.querySelector('.ns-paper').className, editables: document.querySelectorAll('#nsPaper [contenteditable=true]').length, toolbar: ['nsCopyBtn','nsPngBtn','nsPdfBtn','nsAddSectionBtn','nsQuizBtn','nsFlashcardsBtn'].every(id => !!document.getElementById(id)), gen: !!document.getElementById('nsGenerateBtn'), docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('shell has 3 sources, 4 outputs, 3 modes, 16 styles, 8 papers and an editable paper sheet', shell.navActive && shell.tabs === 3 && shell.kinds === 4 && shell.modes === 3 && shell.styles === 16 && shell.papers === 8 && shell.saved === 1 && shell.currentId === 1 && shell.title === 'Photosynthesis starter' && shell.paper.includes('ns-style-student') && shell.paper.includes('ns-paper-ruled') && shell.editables >= 7 && shell.toolbar && shell.gen && shell.docW <= shell.vw + 1, JSON.stringify(shell));
  await c.shot('notes_desktop_light');

  // Switch style, paper, mode and kind with instant save.
  await ev("document.querySelector('.ns-style-opt[data-ns-style=formal]').click()");
  await sleep(180);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=cornell]').click()");
  await sleep(180);
  await ev("document.querySelector('.ns-mode[data-ns-mode=exam]').click()");
  await sleep(180);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=revision]').click()");
  const savedStyles = await c.waitFor("(() => { const st = ZivoNotes.state(); const p = document.querySelector('.ns-paper'); return !st.saving && !st.dirty && p.classList.contains('ns-style-formal') && p.classList.contains('ns-paper-cornell') && p.classList.contains('ns-kind-revision') && st.options.mode === 'exam'; })()", 5000);
  const styleState = await ev("(() => { const st = ZivoNotes.state(); const p = document.querySelector('.ns-paper'); const api = fetch('/api/notes').then(r => r.json()); return api.then(d => ({ paper: p.className, options: st.options, saved: { style: d.notes[0].style, paper: d.notes[0].paper, mode: d.notes[0].mode, kind: d.notes[0].kind }, saveState: document.getElementById('nsSaveState').textContent })); })()");
  check('style, paper, mode and output kind update the preview and persist', savedStyles && styleState.saved.style === 'formal' && styleState.saved.paper === 'cornell' && styleState.saved.mode === 'exam' && styleState.saved.kind === 'revision' && styleState.options.kind === 'revision' && !/failed|unsaved/i.test(styleState.saveState || ''), JSON.stringify(styleState));

  // Edit title and point, then autosave.
  await ev("(() => { const t = document.getElementById('nsTitleEdit'); t.focus(); t.textContent = 'Photosynthesis: light to sugar'; t.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await c.waitFor("ZivoNotes.state().dirty === true", 1000);
  await ev("(() => { const p = document.querySelector('#nsPaper .ns-point-text'); p.focus(); p.textContent = 'Plants convert light energy into glucose.'; p.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const savedTitle = await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  const editSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => ({ title: d.notes[0].content.title, subtitle: d.notes[0].content.subtitle, point: d.notes[0].content.sections[0].points[0], previewTitle: document.getElementById('nsPreviewTitle').textContent, previewChip: document.querySelector('.ns-preview-title').textContent }))");
  check('editing title and a point on the paper autosaves to Postgres', savedTitle && editSaved.title === 'Photosynthesis: light to sugar' && editSaved.point === 'Plants convert light energy into glucose.' && editSaved.previewChip === 'Photosynthesis: light to sugar', JSON.stringify(editSaved));

  // Add a point, add a section, edit it, remove it.
  await ev("document.querySelector('#nsPaper .ns-add-point').click()");
  await sleep(150);
  const pointFocus = await ev("(() => { const sec = document.querySelectorAll('#nsPaper .ns-section')[0]; const rows = sec.querySelectorAll('.ns-point-row'); const active = document.activeElement; return { rows: rows.length, focused: active && active.dataset.nsField === 'point', si: active && active.dataset.nsSection, pi: active && active.dataset.nsPoint }; })()");
  check('Add point appends a new editable point and focuses it', pointFocus.rows === 3 && pointFocus.focused && pointFocus.pi === '2', JSON.stringify(pointFocus));
  await ev("(() => { const a = document.activeElement; a.textContent = 'Chlorophyll is the green pigment.'; a.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nsAddSectionBtn').click()");
  await sleep(180);
  const newSec = await ev("(() => { const secs = document.querySelectorAll('#nsPaper .ns-section'); const last = secs[secs.length - 1]; return { count: secs.length, heading: last.querySelector('.ns-heading').textContent, points: last.querySelectorAll('.ns-point-row').length, headingFocused: document.activeElement === last.querySelector('.ns-heading') }; })()");
  check('Add section appends an editable section and focuses its heading', newSec.count === 3 && newSec.heading === 'New section' && newSec.points === 1 && newSec.headingFocused, JSON.stringify(newSec));
  await ev("(() => { const h = document.activeElement; h.textContent = 'Exam traps'; h.dispatchEvent(new Event('input', { bubbles: true })); const last = document.querySelectorAll('#nsPaper .ns-section')[2]; const p = last.querySelector('.ns-point-text'); p.focus(); p.textContent = 'Respiration is not the same as photosynthesis.'; p.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  await ev("document.querySelectorAll('#nsPaper .ns-section')[2].querySelector('[data-ns-remove-section]').click()");
  await sleep(180);
  const removed = await ev("(() => { const secs = document.querySelectorAll('#nsPaper .ns-section'); const lastPrev = secs[secs.length - 1]; return { count: secs.length, lastHeading: lastPrev.querySelector('.ns-heading').textContent, points: secs[0].querySelectorAll('.ns-point-row').length }; })()");
  check('Remove section deletes it and leaves the other points intact', removed.count === 2 && removed.lastHeading === 'Sugar building' && removed.points === 3, JSON.stringify(removed));

  // Generate with pasted text (mocked Pi endpoint), verify request payload and new sheet rendering.
  const seededId = 1;
  await ev(`(() => {
    window.__nsOrigFetch = window.fetch.bind(window);
    window.__nsGenPayloads = [];
    window.__nsChatPayloads = [];
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/notes/generate') === 0) {
        const payload = JSON.parse(opts.body || '{}');
        window.__nsGenPayloads.push(payload);
        const kind = payload.kind || 'notes';
        let content;
        let title;
        if (kind === 'flashcards') {
          title = 'Saturn flashcard deck';
          content = { title: title, subtitle: 'Active recall deck', cards: [
            { front: 'Saturn is the _____ largest planet.', back: 'second', type: 'cloze' },
            { front: 'What are Saturn rings made of?', back: 'Ice and rock', type: 'qa' },
            { front: 'Saturns density is less than _____.', back: 'water', type: 'cloze' }
          ] };
        } else if (kind === 'quiz') {
          title = 'Saturn quiz';
          content = { title: title, subtitle: 'Check the gas giant', questions: [
            { question: 'Which planet is second largest?', options: ['Mars', 'Saturn', 'Venus', 'Earth'], answer: 1, explanation: 'Saturn is second largest after Jupiter.' },
            { question: 'Saturns density is best described as?', options: ['Greater than iron', 'Equal to water', 'Less than water', 'Greater than Earth'], answer: 2, explanation: 'Saturn is less dense than water.' }
          ] };
        } else {
          title = 'Saturn handwritten notes';
          content = { title: title, subtitle: 'Gas giant study sheet', sections: [
            { heading: 'Size and place', points: ['Saturn is the second largest planet.', 'It is a gas giant with bright rings.'] },
            { heading: 'Density', points: ['Saturn is less dense than water.'] }
          ] };
        }
        const note = {
          id: ${seededId}, title: title, subtitle: content.subtitle,
          source_kind: payload.source_kind, source_label: payload.source_kind === 'youtube' ? 'Saturn lecture' : (payload.source_kind === 'document' ? 'Uploaded PDF' : 'Pasted notes'),
          source_url: payload.url || '', source_document_id: payload.document_id || null,
          mode: payload.mode, style: payload.style, paper: payload.paper, kind: kind,
          content: content,
          updated_at: new Date().toISOString()
        };
        return Promise.resolve(new Response(JSON.stringify({ ok: true, note: note, seconds: 1.4 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u === '/api/chat/async' && opts && String(opts.method || '').toUpperCase() === 'POST') {
        window.__nsChatPayloads.push(JSON.parse(opts.body || '{}'));
        return Promise.resolve(new Response(JSON.stringify({ ok: true, turn_id: 'qa-ns-turn', stream_url: '/api/chat/events?turn_id=qa-ns-turn' }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/api/chat/events') === 0) {
        const chatReply = { ok: true, reply: 'Here is one quick check on your handwritten notes.', audio_b64: null, reasoning_effort: 'quick', quiz: { question: 'Which planet has bright rings?', options: ['Mars', 'Saturn', 'Venus', 'Earth'], answer: 1, explanation: 'Saturn is famous for its bright rings.' }, diagram: null, diagram_job: null, blocks: [], sources: [], practice_states: {}, review_items: [], assistant_message_id: 777, user_message_id: 776, session_id: 'qa-notes-chat', session_title: 'Notes quiz', tts_error: null, timings: {} };
        const sse = 'id: 1\\nevent: answer\\ndata: ' + JSON.stringify({ text: chatReply.reply }) + '\\n\\nid: 2\\nevent: done\\ndata: ' + JSON.stringify(chatReply) + '\\n\\n';
        return Promise.resolve(new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
      }
      return window.__nsOrigFetch(url, opts);
    };
  })()`);
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await sleep(200);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=text]').click()");
  await sleep(120);
  await ev("(() => { const ta = document.getElementById('nsTextInput'); ta.value = 'Saturn is the second largest planet and a gas giant. Its rings are made of ice and rock, and its average density is less than water.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.querySelector('.ns-style-opt[data-ns-style=bubbly]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=two-column]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-mode[data-ns-mode=quick]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=notes]').click()");
  await sleep(100);
  await ev("document.getElementById('nsGenerateBtn').click()");
  const genDone = await c.waitFor("(() => { const st = ZivoNotes.state(); return !st.busy && st.current && st.current.title === 'Saturn handwritten notes' && document.querySelector('#nsPaper').classList.contains('ns-style-bubbly') && document.querySelector('#nsPaper').classList.contains('ns-paper-two-column'); })()", 5000);
  const genState = await ev("(() => ({ payloads: window.__nsGenPayloads.slice(), st: ZivoNotes.state(), paper: document.querySelector('#nsPaper').className, status: document.getElementById('nsStatus').textContent, sections: document.querySelectorAll('#nsPaper .ns-section').length, points: document.querySelectorAll('#nsPaper .ns-point-row').length }))()");
  check('pasted text generates notes with the chosen style, paper, mode and kind', genDone && genState.payloads.length === 1 && genState.payloads[0].source_kind === 'text' && genState.payloads[0].style === 'bubbly' && genState.payloads[0].paper === 'two-column' && genState.payloads[0].mode === 'quick' && genState.payloads[0].kind === 'notes' && genState.payloads[0].text.includes('Saturn is the second largest') && genState.sections === 2 && genState.points === 3 && /ready/i.test(genState.status), JSON.stringify(genState));

  // Editing the generated note still PATCHes the saved record.
  await ev("(() => { const t = document.getElementById('nsTitleEdit'); t.textContent = 'Saturn mastered'; t.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  const genSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => ({ title: d.notes[0].content.title, sectionCount: d.notes[0].content.sections.length, style: d.notes[0].style, paper: d.notes[0].paper }))");
  check('editing a freshly generated sheet autosaves its full content', genSaved.title === 'Saturn mastered' && genSaved.sectionCount === 2 && genSaved.style === 'bubbly' && genSaved.paper === 'two-column', JSON.stringify(genSaved));

  // Export PNG and PDF from the generated sheet.
  const png = await ev(`(async () => {
    const origCreate = URL.createObjectURL, origRevoke = URL.revokeObjectURL, origClick = HTMLAnchorElement.prototype.click;
    let blob = null, anchor = null;
    URL.createObjectURL = function (b) { blob = b; return 'blob:qa-notes'; };
    URL.revokeObjectURL = function () {};
    HTMLAnchorElement.prototype.click = function () { anchor = { download: this.download }; };
    const ok = await ZivoNotes.exportPng();
    URL.createObjectURL = origCreate; URL.revokeObjectURL = origRevoke; HTMLAnchorElement.prototype.click = origClick;
    const head = blob ? Array.from(new Uint8Array(await blob.slice(0, 8).arrayBuffer())) : [];
    return { ok: ok, type: blob ? blob.type : '', size: blob ? blob.size : 0, head: head, download: anchor ? anchor.download : '', toast: document.getElementById('toast').textContent };
  })()`);
  check('PNG export produces a real PNG download', png.ok && png.type === 'image/png' && png.size > 20000 && png.head.slice(0, 4).join(',') === '137,80,78,71' && /\.png$/.test(png.download) && /^zivo-notes-/.test(png.download) && png.toast === 'PNG downloaded', JSON.stringify(png));
  const pdf = await ev(`(async () => {
    const origCreate = URL.createObjectURL, origRevoke = URL.revokeObjectURL, origClick = HTMLAnchorElement.prototype.click;
    let blob = null, anchor = null;
    URL.createObjectURL = function (b) { blob = b; return 'blob:qa-notes'; };
    URL.revokeObjectURL = function () {};
    HTMLAnchorElement.prototype.click = function () { anchor = { download: this.download }; };
    const ok = await ZivoNotes.exportPdf();
    URL.createObjectURL = origCreate; URL.revokeObjectURL = origRevoke; HTMLAnchorElement.prototype.click = origClick;
    const headText = blob ? await blob.slice(0, 8).text() : '';
    return { ok: ok, type: blob ? blob.type : '', size: blob ? blob.size : 0, headText: headText, download: anchor ? anchor.download : '', toast: document.getElementById('toast').textContent, pages: ZivoNotes.pageCount() };
  })()`);
  check('PDF export produces a real PDF download', pdf.ok && pdf.type === 'application/pdf' && pdf.size > 15000 && pdf.headText.indexOf('%PDF-1.4') === 0 && /\.pdf$/.test(pdf.download) && pdf.toast === 'PDF downloaded' && pdf.pages >= 1, JSON.stringify(pdf));

  // YouTube source payload.
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await sleep(160);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=youtube]').click()");
  await sleep(100);
  await ev("(() => { const i = document.getElementById('nsYoutubeUrl'); i.value = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('nsGenerateBtn').click()");
  await c.waitFor("ZivoNotes.state().current && ZivoNotes.state().current.title === 'Saturn handwritten notes' && window.__nsGenPayloads.length === 2", 5000);
  const ytPayload = await ev("window.__nsGenPayloads[1]");
  check('YouTube tab sends the link as source_kind youtube', ytPayload.source_kind === 'youtube' && ytPayload.url === 'https://www.youtube.com/watch?v=dQw4w9WgXcQ', JSON.stringify(ytPayload));

  // Document upload and document source payload.
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await sleep(160);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=document]').click()");
  await sleep(120);
  const uploadWait = (async () => {
    await c.waitFor("!!document.getElementById('nsFileInput')", 2000);
    await ev("(() => { const input = document.getElementById('nsFileInput'); const dt = new DataTransfer(); dt.items.add(new File(['Saturn PDF text about the second largest planet, its rings of ice and its low density compared with water.'], 'saturn-notes.txt', { type: 'text/plain' })); input.files = dt.files; input.dispatchEvent(new Event('change', { bubbles: true })); })()");
    return c.waitFor("(() => { const st = ZivoNotes.state(); const sel = document.getElementById('nsDocSelect'); return !st.uploadBusy && st.docs.length === 1 && st.source.docId === st.docs[0].id && sel && sel.value === st.docs[0].id && /ready/i.test(st.fileStatus); })()", 6000);
  })();
  const uploadOk = await uploadWait;
  const docId = await ev("ZivoNotes.state().docs.length ? ZivoNotes.state().docs[0].id : ''");
  const uploadState = await ev("(() => ({ docs: ZivoNotes.state().docs, fileStatus: ZivoNotes.state().fileStatus, docId: ZivoNotes.state().source.docId }))()");
  check('uploading a PDF/text file reads it and selects it as the notes source', uploadOk && docId && uploadState.docId === docId && uploadState.fileStatus.includes('saturn-notes.txt'), JSON.stringify(uploadState));
  await ev("document.getElementById('nsGenerateBtn').click()");
  await c.waitFor("ZivoNotes.state().current && ZivoNotes.state().current.title === 'Saturn handwritten notes' && window.__nsGenPayloads.length === 3", 5000);
  const docPayload = await ev("window.__nsGenPayloads[2]");
  check('document tab sends the uploaded source document id', docPayload.source_kind === 'document' && docPayload.document_id === docId, JSON.stringify(docPayload));

  // Handoff to Tutor: Quiz me sends a real study document to /api/chat.
  await ev("(() => { if (window.ZivoVoice) ZivoVoice.set(false, { silent: true }); })()");
  await ev("document.getElementById('nsQuizBtn').click()");
  const taught = await c.waitFor("document.body.dataset.page === 'tutor' && window.__nsChatPayloads.length === 1 && !!document.querySelector('#thread .msg.user .msg-file') && !!document.querySelector('#thread .quiz')", 8000);
  await sleep(300);
  const handoff = await ev("(() => { const p = window.__nsChatPayloads[0]; return { page: document.body.dataset.page, attachments: p.attachments, text: p.text, userBubble: (document.querySelector('#thread .msg.user .bubble') || {}).textContent || '', fileChip: (document.querySelector('#thread .msg.user .msg-file') || {}).textContent || '', quiz: !!document.querySelector('#thread .quiz'), errors: document.querySelectorAll('.error').length }; })()");
  check('Quiz me hands the generated notes to Zivo as a source and renders the quiz turn', taught && handoff.page === 'tutor' && Array.isArray(handoff.attachments) && handoff.attachments.length === 1 && handoff.text.includes('Quiz me on this handwritten note') && handoff.userBubble.includes('Quiz me on this handwritten note') && handoff.fileChip.includes('Saturn mastered (notes).txt') && handoff.quiz && handoff.errors === 0, JSON.stringify(handoff));

  // Clean the temporary study document before checking the new study formats.
  if (docId) {
    await ev(`fetch('/api/documents/${encodeURIComponent(docId)}', { method: 'DELETE' }).catch(function(){})`);
  }

  // New output kind: flashcards with editing and flip-card study mode.
  await ev("navigatePage('notes')");
  await c.waitFor("document.body.dataset.page === 'notes' && ZivoNotes.state().loaded && !ZivoNotes.state().loading && !!document.getElementById('nsNewSheetBtn')", 8000);
  await sleep(300);
  await ev("ZivoNotes.saveNow()");
  await sleep(120);
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await c.waitFor("ZivoNotes.state().current === null && !!document.querySelector('.ns-seg-btn[data-ns-kind=flashcards]')", 4000);
  await sleep(160);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=flashcards]').click()");
  await c.waitFor("!!document.querySelector('.ns-style-opt[data-ns-style=student-pro]')", 3000);
  await sleep(120);
  await ev("document.querySelector('.ns-style-opt[data-ns-style=student-pro]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=kraft]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-mode[data-ns-mode=exam]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=text]').click()");
  await sleep(100);
  await ev("(() => { const ta = document.getElementById('nsTextInput'); ta.value = 'Saturn is the second largest planet in the Solar System and a gas giant with bright rings of ice and rock.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const genCountBeforeFc = await ev("window.__nsGenPayloads.length");
  await ev("document.getElementById('nsGenerateBtn').click()");
  const fcReady = await c.waitFor(`(() => { const st = ZivoNotes.state(); return !st.busy && st.current && st.current.kind === 'flashcards' && window.__nsGenPayloads.length === ${genCountBeforeFc + 1} && document.querySelectorAll('#nsPaper .ns-card').length === 3; })()`, 6000);
  const fcState = await ev("(() => { const p = window.__nsGenPayloads[window.__nsGenPayloads.length - 1]; const st = ZivoNotes.state(); const paper = document.getElementById('nsPaper'); const cards = [...document.querySelectorAll('#nsPaper .ns-card')]; return { payload: p, kind: st.current && st.current.kind, style: st.current && st.current.style, paper: paper && paper.className, cards: cards.length, editables: document.querySelectorAll('#nsPaper [contenteditable=true]').length, firstType: cards[0] && cards[0].querySelector('.ns-card-type').textContent, toolbar: ['nsStudyToggleBtn','nsAddCardBtn','nsQuizBtn','nsPngBtn','nsPdfBtn'].every(id => !!document.getElementById(id)), genLabel: document.getElementById('nsGenerateBtn').textContent }; })()");
  check('flashcards generate from pasted text with new style, paper and editable deck', fcReady && fcState.payload.kind === 'flashcards' && fcState.payload.style === 'student-pro' && fcState.payload.paper === 'kraft' && fcState.payload.mode === 'exam' && fcState.kind === 'flashcards' && fcState.paper.includes('ns-style-student-pro') && fcState.paper.includes('ns-paper-kraft') && fcState.paper.includes('ns-kind-flashcards') && fcState.cards === 3 && fcState.editables >= 8 && fcState.firstType === 'Fill in the blank' && fcState.toolbar && /generate flashcards/i.test(fcState.genLabel), JSON.stringify(fcState));

  await ev("(() => { const fronts = document.querySelectorAll('#nsPaper .ns-card-front'); const backs = document.querySelectorAll('#nsPaper .ns-card-back'); fronts[0].focus(); fronts[0].textContent = 'Saturn is the second largest planet in the Solar System.'; fronts[0].dispatchEvent(new Event('input', { bubbles: true })); backs[1].textContent = 'Ice, rock and dust'; backs[1].dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(140);
  await ev("document.querySelectorAll('#nsPaper .ns-card-type')[1].click()");
  await sleep(180);
  await ev("document.getElementById('nsAddCardBtn').click()");
  await sleep(200);
  const fcAdded = await ev("(() => ({ cards: document.querySelectorAll('#nsPaper .ns-card').length, focused: document.activeElement && document.activeElement.dataset.nsField === 'card-front', ci: document.activeElement && document.activeElement.dataset.nsCard }))()");
  check('Add card appends a new editable flashcard and focuses its front', fcAdded.cards === 4 && fcAdded.focused && fcAdded.ci === '3', JSON.stringify(fcAdded));
  await ev("(() => { const a = document.activeElement; a.textContent = 'Who proposed the nebular hypothesis?'; a.dispatchEvent(new Event('input', { bubbles: true })); const back = document.querySelectorAll('#nsPaper .ns-card')[3].querySelector('.ns-card-back'); back.textContent = 'Kant and Laplace'; back.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(120);
  await ev("document.querySelectorAll('#nsPaper .ns-card')[3].querySelector('[data-ns-remove-card]').click()");
  await sleep(200);
  const fcRemoved = await ev("(() => { const cards = [...document.querySelectorAll('#nsPaper .ns-card')]; return { cards: cards.length, firstFront: cards[0].querySelector('.ns-card-front').textContent, secondBack: cards[1].querySelector('.ns-card-back').textContent, secondType: cards[1].querySelector('.ns-card-type').textContent }; })()");
  check('editing, type switching and removing a flashcard updates the deck', fcRemoved.cards === 3 && fcRemoved.firstFront.includes('second largest planet') && fcRemoved.secondBack === 'Ice, rock and dust' && fcRemoved.secondType === 'Fill in the blank', JSON.stringify(fcRemoved));
  await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  const fcSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => { const n = d.notes[0]; const c = n.content; return { kind: n.kind, style: n.style, paper: n.paper, mode: n.mode, cards: c.cards || [], sections: (c.sections || []).length, title: c.title }; })");
  check('flashcards autosave to Postgres with cards, style, paper and mode', fcSaved.kind === 'flashcards' && fcSaved.style === 'student-pro' && fcSaved.paper === 'kraft' && fcSaved.mode === 'exam' && fcSaved.cards.length === 3 && fcSaved.cards[0].front.includes('Saturn is the second largest planet in the Solar System.') && fcSaved.cards[0].type === 'cloze' && fcSaved.cards[1].back === 'Ice, rock and dust' && fcSaved.cards[1].type === 'cloze' && fcSaved.cards[2].type === 'cloze', JSON.stringify(fcSaved));
  const fcPages = await ev("ZivoNotes.pageCount()");
  check('flashcard decks render exportable paper pages', fcPages >= 1, String(fcPages));

  await ev("document.getElementById('nsStudyToggleBtn').click()");
  await sleep(220);
  const study1 = await ev("(() => { const st = ZivoNotes.state(); const sc = document.querySelector('.ns-flashcard-study'); return { active: st.studyActive, index: st.studyIndex, flipped: st.studyFlipped, text: sc && sc.querySelector('.ns-flash-face-text').textContent, label: sc && sc.querySelector('.ns-flash-face-label').textContent, controls: ['data-ns-study-step','data-ns-flip-card','data-ns-study-shuffle','data-ns-study-exit'].every(a => !!document.querySelector('[' + a + ']')), toolbarLabel: document.getElementById('nsStudyToggleBtn').textContent }; })()");
  check('Study cards mode opens on the first card with flip, shuffle and navigation controls', study1.active && study1.index === 0 && !study1.flipped && study1.text.includes('Saturn is the second largest planet') && study1.label === 'Fill in the blank' && study1.controls && /edit cards/i.test(study1.toolbarLabel), JSON.stringify(study1));
  await ev("document.querySelector('.ns-flashcard-study').click()");
  await sleep(220);
  const study2 = await ev("(() => { const st = ZivoNotes.state(); const sc = document.querySelector('.ns-flashcard-study'); return { flipped: st.studyFlipped, cls: sc && sc.className, text: sc && sc.querySelector('.ns-flash-face-text').textContent, label: sc && sc.querySelector('.ns-flash-face-label').textContent }; })()");
  check('clicking the study card flips to the answer side', study2.flipped && /is-flipped/.test(study2.cls) && study2.text === 'second' && study2.label === 'Answer', JSON.stringify(study2));
  await ev("document.querySelectorAll('.ns-study-controls .ns-paper-btn')[2].click()");
  await sleep(220);
  const study3 = await ev("(() => { const st = ZivoNotes.state(); const sc = document.querySelector('.ns-flashcard-study'); return { index: st.studyIndex, flipped: st.studyFlipped, text: sc && sc.querySelector('.ns-flash-face-text').textContent, label: sc && sc.querySelector('.ns-flash-face-label').textContent }; })()");
  check('Next moves to the second card and resets the flip', study3.index === 1 && !study3.flipped && study3.text.includes('What are Saturn rings made of?') && study3.label === 'Fill in the blank', JSON.stringify(study3));
  await ev("document.querySelector('[data-ns-study-shuffle]').click()");
  await sleep(180);
  const study4 = await ev("(() => { const st = ZivoNotes.state(); return { order: st.studyOrder, sorted: st.studyOrder.slice().sort().join(','), index: st.studyIndex, flipped: st.studyFlipped }; })()");
  check('Shuffle keeps a valid deck permutation and restarts at the first card', study4.order.length === 3 && study4.sorted === '0,1,2' && study4.index === 0 && !study4.flipped, JSON.stringify(study4));
  await ev("document.querySelector('[data-ns-study-exit]').click()");
  await sleep(200);
  const studyExit = await ev("(() => ({ active: ZivoNotes.state().studyActive, cards: document.querySelectorAll('#nsPaper .ns-card').length, studyBtn: document.getElementById('nsStudyToggleBtn').textContent }))()");
  check('exiting study mode returns to the editable flashcard deck', !studyExit.active && studyExit.cards === 3 && /study cards/i.test(studyExit.studyBtn), JSON.stringify(studyExit));

  // New output kind: multiple-choice quiz with editing and Try quiz mode.
  await ev("ZivoNotes.saveNow()");
  await sleep(120);
  await ev("document.getElementById('nsNewSheetBtn').click()");
  await c.waitFor("ZivoNotes.state().current === null && !!document.querySelector('.ns-seg-btn[data-ns-kind=quiz]')", 4000);
  await sleep(160);
  await ev("document.querySelector('.ns-seg-btn[data-ns-kind=quiz]').click()");
  await c.waitFor("!!document.querySelector('.ns-style-opt[data-ns-style=typewriter]')", 3000);
  await sleep(120);
  await ev("document.querySelector('.ns-style-opt[data-ns-style=typewriter]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-paper-opt[data-ns-paper=grid]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-mode[data-ns-mode=detailed]').click()");
  await sleep(100);
  await ev("document.querySelector('.ns-tab[data-ns-source-tab=text]').click()");
  await sleep(100);
  await ev("(() => { const ta = document.getElementById('nsTextInput'); ta.value = 'Saturn is the second largest planet in the Solar System and a gas giant with bright rings of ice and rock, and its density is less than water.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const genCountBeforeQz = await ev("window.__nsGenPayloads.length");
  await ev("document.getElementById('nsGenerateBtn').click()");
  const qzReady = await c.waitFor(`(() => { const st = ZivoNotes.state(); return !st.busy && st.current && st.current.kind === 'quiz' && window.__nsGenPayloads.length === ${genCountBeforeQz + 1} && document.querySelectorAll('#nsPaper .ns-question').length === 2; })()`, 6000);
  const qzState = await ev("(() => { const p = window.__nsGenPayloads[window.__nsGenPayloads.length - 1]; const st = ZivoNotes.state(); const paper = document.getElementById('nsPaper'); const q0 = document.querySelectorAll('#nsPaper .ns-question')[0]; return { payload: p, kind: st.current && st.current.kind, paper: paper && paper.className, questions: document.querySelectorAll('#nsPaper .ns-question').length, options: document.querySelectorAll('#nsPaper .ns-option-text').length, correctMarks: q0 ? [...q0.querySelectorAll('.ns-correct-btn')].map(b => b.classList.contains('is-correct')) : [], toolbar: ['nsTryQuizBtn','nsAddQuestionBtn','nsQuizBtn','nsPngBtn','nsPdfBtn'].every(id => !!document.getElementById(id)), genLabel: document.getElementById('nsGenerateBtn').textContent }; })()");
  check('quiz generates from pasted text with new style, paper and editable questions', qzReady && qzState.payload.kind === 'quiz' && qzState.payload.style === 'typewriter' && qzState.payload.paper === 'grid' && qzState.kind === 'quiz' && qzState.paper.includes('ns-style-typewriter') && qzState.paper.includes('ns-paper-grid') && qzState.paper.includes('ns-kind-quiz') && qzState.questions === 2 && qzState.options === 8 && qzState.correctMarks[1] === true && qzState.correctMarks.filter(Boolean).length === 1 && qzState.toolbar && /generate quiz/i.test(qzState.genLabel), JSON.stringify(qzState));

  await ev("(() => { const qs = document.querySelectorAll('#nsPaper .ns-question'); const q0 = qs[0]; const stem = q0.querySelector('.ns-question-text'); stem.focus(); stem.textContent = 'Which planet is second largest in the Solar System?'; stem.dispatchEvent(new Event('input', { bubbles: true })); const opt = q0.querySelectorAll('.ns-option-text')[1]; opt.textContent = 'Saturn (ringed giant)'; opt.dispatchEvent(new Event('input', { bubbles: true })); const exp = q0.querySelector('.ns-explanation'); exp.textContent = 'Saturn is second largest after Jupiter.'; exp.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(140);
  await ev("document.querySelectorAll('#nsPaper .ns-question')[0].querySelectorAll('.ns-correct-btn')[2].click()");
  await sleep(220);
  const qzEdited = await ev("(() => { const q0 = document.querySelectorAll('#nsPaper .ns-question')[0]; return { stem: q0.querySelector('.ns-question-text').textContent, option: q0.querySelectorAll('.ns-option-text')[1].textContent, explanation: q0.querySelector('.ns-explanation').textContent, marks: [...q0.querySelectorAll('.ns-correct-btn')].map(b => b.classList.contains('is-correct')) }; })()");
  check('editing quiz text and marking a different correct option updates the paper', qzEdited.stem === 'Which planet is second largest in the Solar System?' && qzEdited.option === 'Saturn (ringed giant)' && qzEdited.explanation === 'Saturn is second largest after Jupiter.' && qzEdited.marks[2] === true && qzEdited.marks.filter(Boolean).length === 1, JSON.stringify(qzEdited));
  await ev("document.getElementById('nsAddQuestionBtn').click()");
  await sleep(220);
  const qAdded = await ev("(() => ({ count: document.querySelectorAll('#nsPaper .ns-question').length, focused: document.activeElement && document.activeElement.dataset.nsField === 'question-text', qi: document.activeElement && document.activeElement.dataset.nsQuestion, options: document.querySelectorAll('#nsPaper .ns-question')[2].querySelectorAll('.ns-option-text').length }))()");
  check('Add question appends a blank four-option question and focuses its stem', qAdded.count === 3 && qAdded.focused && qAdded.qi === '2' && qAdded.options === 4, JSON.stringify(qAdded));
  await ev("(() => { const a = document.activeElement; a.textContent = 'Temporary question?'; a.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await sleep(100);
  await ev("document.querySelectorAll('#nsPaper .ns-question')[2].querySelector('[data-ns-remove-question]').click()");
  await sleep(220);
  const qRemoved = await ev("(() => ({ count: document.querySelectorAll('#nsPaper .ns-question').length, first: document.querySelectorAll('#nsPaper .ns-question')[0].querySelector('.ns-question-text').textContent }))()");
  check('removing a quiz question leaves the other questions intact', qRemoved.count === 2 && qRemoved.first === 'Which planet is second largest in the Solar System?', JSON.stringify(qRemoved));
  await c.waitFor("!ZivoNotes.state().saving && !ZivoNotes.state().dirty", 5000);
  const qzSaved = await ev("fetch('/api/notes').then(r => r.json()).then(d => { const n = d.notes[0]; const c = n.content; return { kind: n.kind, style: n.style, paper: n.paper, mode: n.mode, questions: c.questions || [] }; })");
  check('quiz edits autosave to Postgres with normalized options and answer index', qzSaved.kind === 'quiz' && qzSaved.style === 'typewriter' && qzSaved.paper === 'grid' && qzSaved.mode === 'detailed' && qzSaved.questions.length === 2 && qzSaved.questions[0].question === 'Which planet is second largest in the Solar System?' && qzSaved.questions[0].options[1] === 'Saturn (ringed giant)' && qzSaved.questions[0].answer === 2 && qzSaved.questions[0].explanation === 'Saturn is second largest after Jupiter.', JSON.stringify(qzSaved));

  const qzPng = await ev(`(async () => {
    const origCreate = URL.createObjectURL, origRevoke = URL.revokeObjectURL, origClick = HTMLAnchorElement.prototype.click;
    let blob = null;
    URL.createObjectURL = function (b) { blob = b; return 'blob:qa-quiz'; };
    URL.revokeObjectURL = function () {};
    HTMLAnchorElement.prototype.click = function () {};
    const ok = await ZivoNotes.exportPng();
    URL.createObjectURL = origCreate; URL.revokeObjectURL = origRevoke; HTMLAnchorElement.prototype.click = origClick;
    const head = blob ? Array.from(new Uint8Array(await blob.slice(0, 8).arrayBuffer())) : [];
    return { ok: ok, size: blob ? blob.size : 0, head: head };
  })()`);
  check('quiz sheets render and export as real PNG images', qzPng.ok && qzPng.size > 18000 && qzPng.head.slice(0, 4).join(',') === '137,80,78,71', JSON.stringify(qzPng));

  await ev("document.getElementById('nsTryQuizBtn').click()");
  await sleep(220);
  const try1 = await ev("(() => { const st = ZivoNotes.state(); return { active: st.quizActive, questions: document.querySelectorAll('#nsPaper .ns-question-try').length, score: document.querySelector('.ns-quiz-score') && document.querySelector('.ns-quiz-score').textContent, reset: !!document.querySelector('[data-ns-quiz-reset]'), exit: !!document.querySelector('[data-ns-quiz-exit]') }; })()");
  check('Try quiz mode renders answer buttons with score, reset and exit controls', try1.active && try1.questions === 2 && try1.score === '0 correct · 0 of 2 answered' && try1.reset && try1.exit, JSON.stringify(try1));
  await ev("document.querySelectorAll('#nsPaper .ns-question-try')[0].querySelectorAll('.ns-try-option')[0].click()");
  await sleep(240);
  const try2 = await ev("(() => { const q0 = document.querySelectorAll('#nsPaper .ns-question-try')[0]; const opts = [...q0.querySelectorAll('.ns-try-option')]; const fb = q0.querySelector('.ns-quiz-feedback'); const q1 = document.querySelectorAll('#nsPaper .ns-question-try')[1]; return { wrong: opts.filter(o => o.classList.contains('is-wrong')).length, correct: opts.filter(o => o.classList.contains('is-correct')).length, chosen: opts.filter(o => o.classList.contains('is-chosen')).length, feedback: fb ? fb.textContent : '', feedbackCls: fb ? fb.className : '', score: document.querySelector('.ns-quiz-score').textContent, answers: ZivoNotes.state().quizAnswers, secondHasFeedback: !!q1.querySelector('.ns-quiz-feedback') }; })()");
  check('choosing a wrong option shows misconception feedback and marks the correct answer', try2.wrong === 1 && try2.correct === 1 && try2.chosen === 1 && /Not quite\. The correct answer is C\./.test(try2.feedback) && try2.feedback.includes('Saturn is second largest after Jupiter.') && /is-wrong/.test(try2.feedbackCls) && try2.score === '0 correct · 1 of 2 answered' && try2.answers['0'] === 0 && !try2.secondHasFeedback, JSON.stringify(try2));
  await ev("document.querySelectorAll('#nsPaper .ns-question-try')[1].querySelectorAll('.ns-try-option')[2].click()");
  await sleep(240);
  const try3 = await ev("(() => { const q1 = document.querySelectorAll('#nsPaper .ns-question-try')[1]; const fb = q1.querySelector('.ns-quiz-feedback'); return { feedback: fb ? fb.textContent : '', feedbackCls: fb ? fb.className : '', score: document.querySelector('.ns-quiz-score').textContent, correctOpts: q1.querySelectorAll('.ns-try-option.is-correct').length, chosen: q1.querySelectorAll('.ns-try-option.is-chosen').length }; })()");
  check('choosing the correct option confirms the answer and updates the score', /Correct!/.test(try3.feedback) && try3.feedback.includes('Saturn is less dense than water.') && /is-correct/.test(try3.feedbackCls) && try3.score === '1 correct · 2 of 2 answered' && try3.correctOpts === 1 && try3.chosen === 1, JSON.stringify(try3));
  await ev("document.querySelector('[data-ns-quiz-reset]').click()");
  await sleep(200);
  const tryReset = await ev("(() => ({ score: document.querySelector('.ns-quiz-score').textContent, feedback: document.querySelectorAll('.ns-quiz-feedback').length, answers: Object.keys(ZivoNotes.state().quizAnswers).length }))()");
  check('Reset clears quiz answers and feedback', tryReset.score === '0 correct · 0 of 2 answered' && tryReset.feedback === 0 && tryReset.answers === 0, JSON.stringify(tryReset));
  await ev("document.querySelector('[data-ns-quiz-exit]').click()");
  await sleep(220);
  const tryExit = await ev("(() => { const st = ZivoNotes.state(); return { active: st.quizActive, editQ: document.querySelectorAll('#nsPaper .ns-question').length, addBtn: !!document.getElementById('nsAddQuestionBtn'), copy: ZivoNotes.copyText() }; })()");
  check('exiting Try quiz restores editing and structured copy text includes answers', !tryExit.active && tryExit.editQ === 2 && tryExit.addBtn && tryExit.copy.includes('Which planet is second largest') && tryExit.copy.includes('Answer: C') && tryExit.copy.includes('1. Which planet'), JSON.stringify({ active: tryExit.active, editQ: tryExit.editQ, addBtn: tryExit.addBtn, copyHead: tryExit.copy.slice(0, 120) }));

  // Mobile dark layout.
  await c.viewport(390, 844, true, 3);
  await c.load('dark');
  await ev("navigatePage('notes')");
  const mobReady = await c.waitFor("document.body.dataset.page === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 8000);
  await sleep(300);
  const mobile = await ev("(() => { const paper = document.querySelector('.ns-paper'); const r = paper.getBoundingClientRect(); const toolbar = [...document.querySelectorAll('.ns-toolbar .pg-btn')].map(b => b.getBoundingClientRect()); return { ready: !!paper, theme: document.documentElement.dataset.theme, bodyDark: getComputedStyle(document.body).backgroundColor, docW: document.documentElement.scrollWidth, vw: innerWidth, paperW: Math.round(r.width), paperLeft: Math.round(r.left), panelW: Math.round(document.querySelector('.ns-panel').getBoundingClientRect().width), previewTop: Math.round(document.querySelector('.ns-preview-card').getBoundingClientRect().top), panelTop: Math.round(document.querySelector('.ns-panel').getBoundingClientRect().top), toolbarFits: toolbar.every(b => b.right <= innerWidth + 1 && b.left >= -1), saveVisible: !!document.getElementById('nsSaveState').offsetWidth }; })()");
  check('mobile dark Notes studio fits at 390 px with readable paper and controls', mobReady && mobile.ready && mobile.theme === 'dark' && mobile.docW <= mobile.vw + 1 && mobile.paperW <= 370 && mobile.paperLeft >= 0 && mobile.panelW <= mobile.vw && mobile.previewTop > mobile.panelTop && mobile.toolbarFits && mobile.saveVisible, JSON.stringify(mobile));
  await c.shot('notes_mobile_dark');

  // Desktop dark fit.
  await c.viewport(1440, 900, false, 1);
  await c.load('dark');
  await ev("navigatePage('notes')");
  await c.waitFor("document.body.dataset.page === 'notes' && window.ZivoNotes && ZivoNotes.state().loaded && !!document.querySelector('.ns-paper')", 8000);
  await sleep(250);
  const dark = await ev("(() => ({ theme: document.documentElement.dataset.theme, panelBg: getComputedStyle(document.querySelector('.ns-panel')).backgroundColor, paperBg: getComputedStyle(document.querySelector('.ns-paper')).backgroundColor, docW: document.documentElement.scrollWidth, vw: innerWidth }))()");
  check('desktop dark theme keeps the paper surface readable and the shell overflow-free', dark.theme === 'dark' && dark.panelBg === 'rgb(42, 42, 42)' && dark.paperBg !== dark.panelBg && dark.docW <= dark.vw + 1, JSON.stringify(dark));
  await c.shot('notes_desktop_dark');

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  check('no failed network requests', c.netFail.filter(x => !/progress\?/.test(x)).length === 0, c.netFail.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  try { seedDb(CLEAN_SQL); } catch (e) { console.log('cleanup warning', e.message); }
  process.exit(fail ? 1 : 0);
}
main().catch(async e => { console.error('QA FATAL', e); try { seedDb(CLEAN_SQL); } catch (err) {} process.exit(2); });
