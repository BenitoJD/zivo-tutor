/* Zivo MCQ Studio wizard: source -> scope -> exam profile -> count -> progress.
   Self-contained module that plugs into Practice packs tab through ZivoMcqStudio.mount. */
(function () {
  'use strict';
  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  var PHASES = ['source', 'map', 'profile', 'count', 'progress', 'result'];
  var S = {
    phase: 'source', docs: [], docsLoading: false, docsError: '',
    selectedDocs: {}, uploads: [], uploadBusy: false, text: '',
    analyze: null, analyzeBusy: false, analyzeError: '', analysisStale: false,
    selectedUnits: {}, focus: '', profileId: 'custom', difficulty: 'standard',
    title: '', topic: '', countMode: 'max', count: '25',
    submitting: false, actionError: '', job: null, result: null,
    savedPacks: [], savedLoading: false, savedError: '',
    pollTimer: 0, pollGen: 0, idempotencyKey: '', notice: ''
  };
  var mountedHost = null;
  var renderLegacyCb = null;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function btn(label, cls, onClick, id) {
    var b = el('button', cls || 'pg-btn is-sm', label);
    b.type = 'button';
    if (id) b.id = id;
    if (onClick) b.addEventListener('click', function (e) { try { onClick(e); } catch (err) { toastMsg(String(err && err.message || err)); } });
    return b;
  }
  function toastMsg(msg, isErr) {
    try { if (typeof toast === 'function') { toast(msg); return; } } catch (e) {}
    if (isErr) S.actionError = msg; else S.notice = msg;
  }
  function api(url, opts) {
    try {
      if (typeof apiJson === 'function') return apiJson(url, opts);
    } catch (e) {}
    return fetch(url, Object.assign({ credentials: 'same-origin' }, opts || {})).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) { return { ok: r.ok && data.ok !== false, status: r.status, data: data }; });
    });
  }
  function errText(res, fallback) {
    try { if (typeof apiErr === 'function') return apiErr(res, fallback); } catch (e) {}
    var d = (res && res.data) || {};
    return d.error || fallback;
  }
  function newKey() {
    try { if (window.crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID(); } catch (e) {}
    try {
      if (window.crypto && crypto.getRandomValues) {
        var b = new Uint8Array(16); crypto.getRandomValues(b);
        b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
        var h = Array.prototype.map.call(b, function (x) { return ('0' + x.toString(16)).slice(-2); }).join('');
        return h.slice(0, 8) + '-' + h.slice(8, 12) + '-' + h.slice(12, 16) + '-' + h.slice(16, 20) + '-' + h.slice(20);
      }
    } catch (e2) {}
    return 'mcq-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  }
  function phaseIndex(p) { return Math.max(0, PHASES.indexOf(p)); }
  function fmtWarn(w) { return typeof w === 'string' ? w : (w && (w.message || w.code)) || ''; }
  function unitSelected(docId, unitId) {
    return !!(S.selectedUnits[docId] && S.selectedUnits[docId][unitId]);
  }
  function selectedUnitIds(docId) {
    return Object.keys(S.selectedUnits[docId] || {}).filter(function (k) { return S.selectedUnits[docId][k]; });
  }
  function totalSelectedWords() {
    if (!S.analyze || !Array.isArray(S.analyze.sources)) return 0;
    var words = 0;
    S.analyze.sources.forEach(function (src) {
      var did = String(src.document_id || '');
      (src.sections || []).forEach(function (sec) {
        if (unitSelected(did, String(sec.id || ''))) words += Number(sec.words) || 0;
      });
    });
    return words;
  }
  function selectedCount() {
    if (!S.analyze || !Array.isArray(S.analyze.sources)) return 0;
    var n = 0;
    S.analyze.sources.forEach(function (src) {
      var did = String(src.document_id || '');
      n += selectedUnitIds(did).length;
    });
    return n;
  }
  function profileMeta() {
    var list = (S.analyze && Array.isArray(S.analyze.profiles)) ? S.analyze.profiles : [];
    var found = null;
    list.forEach(function (p) { if (p && p.id === S.profileId) found = p; });
    return found || { id: S.profileId, label: S.profileId, notes: '', options_count: 4 };
  }
  function estimatedMax() {
    var prof = profileMeta();
    var wpm = Number(prof.words_per_mcq) || 140;
    var w = totalSelectedWords();
    return Math.max(0, Math.min(300, Math.floor(w / wpm)));
  }
  function stopPoll() {
    if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = 0; }
    S.pollGen += 1;
  }
  function persistActive(jobId) {
    try { if (jobId) localStorage.setItem('zivo-mcq-active', JSON.stringify({ jobId: jobId })); else localStorage.removeItem('zivo-mcq-active'); } catch (e) {}
  }
  function setPhase(p) {
    if (PHASES.indexOf(p) < 0) return;
    S.phase = p; S.actionError = '';
    render();
  }
  function setSelectedDoc(docId, on) {
    if (on) S.selectedDocs[docId] = true; else delete S.selectedDocs[docId];
    S.analysisStale = !!S.analyze;
  }
  function markSourceChanged() {
    if (S.analyze) S.analysisStale = true;
  }
  function refreshDocList() {
    S.docsLoading = true; S.docsError = ''; render();
    api('/api/documents?limit=200').then(function (res) {
      S.docsLoading = false;
      if (!res.ok) { S.docsError = errText(res, 'Could not load your source shelf.'); render(); return; }
      var d = res.data || {};
      S.docs = Array.isArray(d.documents) ? d.documents : [];
      render();
    }).catch(function () { S.docsLoading = false; S.docsError = 'Could not load your source shelf.'; render(); });
  }
  function refreshSavedPacks() {
    S.savedLoading = true; S.savedError = ''; render();
    api('/api/quiz_packs?limit=50').then(function (res) {
      S.savedLoading = false;
      if (!res.ok) { S.savedError = errText(res, 'Could not load saved MCQ packs.'); render(); return; }
      S.savedPacks = (res.data && Array.isArray(res.data.packs)) ? res.data.packs : [];
      render();
    }).catch(function () { S.savedLoading = false; S.savedError = 'Could not load saved MCQ packs.'; render(); });
  }
  function uploadFiles(files) {
    if (!files || !files.length || S.uploadBusy) return;
    var arr = Array.prototype.slice.call(files);
    S.uploadBusy = true; S.actionError = ''; render();
    var idx = 0;
    function next() {
      if (idx >= arr.length) {
        S.uploadBusy = false; refreshDocList();
        return;
      }
      var f = arr[idx++];
      var mime = f.type || 'application/octet-stream';
      var url = '/api/upload?filename=' + encodeURIComponent(f.name || 'file') + '&mime=' + encodeURIComponent(mime);
      S.uploads.push({ name: f.name || 'file', state: 'Uploading…' });
      render();
      fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': mime }, body: f })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok && d.ok !== false, data: d, status: r.status }; }); })
        .then(function (res) {
          var u = S.uploads[S.uploads.length - 1];
          if (res.ok) {
            u.state = 'Ready';
            var did = (res.data && (res.data.document_id || res.data.id)) || '';
            if (did) { S.selectedDocs[String(did)] = true; markSourceChanged(); }
          } else {
            u.state = 'Failed: ' + ((res.data && res.data.error) || 'upload rejected');
          }
          render(); next();
        })
        .catch(function () { var u = S.uploads[S.uploads.length - 1]; if (u) u.state = 'Failed'; render(); next(); });
    }
    next();
  }
  function analyze() {
    if (S.analyzeBusy) return;
    var ids = Object.keys(S.selectedDocs);
    var text = String(S.text || '').trim();
    if (!ids.length && !text) { S.analyzeError = 'Choose a shelf document or paste at least a couple of sentences.'; render(); return; }
    S.analyzeBusy = true; S.analyzeError = ''; render();
    api('/api/mcq/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document_ids: ids, text: text, profile_id: S.profileId || 'custom' })
    }).then(function (res) {
      S.analyzeBusy = false;
      if (!res.ok) { S.analyzeError = errText(res, 'Could not analyze that content.'); render(); return; }
      var d = res.data || {};
      S.analyze = { sources: Array.isArray(d.sources) ? d.sources : [], profiles: Array.isArray(d.profiles) ? d.profiles : [], estimate: d.estimate || {}, quota: d.quota || {} };
      S.analysisStale = false;
      S.selectedUnits = {};
      (S.analyze.sources || []).forEach(function (src) {
        var did = String(src.document_id || '');
        S.selectedUnits[did] = {};
        (src.sections || []).forEach(function (sec) {
          if (!sec.empty) S.selectedUnits[did][String(sec.id || '')] = true;
        });
      });
      if (!S.profileId) S.profileId = 'custom';
      S.phase = 'map'; render();
    }).catch(function () { S.analyzeBusy = false; S.analyzeError = 'Could not analyze that content.'; render(); });
  }
  function submitJob() {
    if (S.submitting) return;
    if (!S.analyze || S.analysisStale) { S.actionError = 'Analyze your sources again before generating.'; render(); return; }
    var docsSel = [];
    var textIncluded = false;
    (S.analyze.sources || []).forEach(function (src) {
      var did = String(src.document_id || '');
      var ids = selectedUnitIds(did);
      if (!ids.length) return;
      docsSel.push({ document_id: did, select: [{ kind: 'unit_ids', ids: ids }] });
      if (did === 'text') textIncluded = true;
    });
    if (!docsSel.length) { S.actionError = 'Select at least one section or page.'; render(); return; }
    var countObj = S.countMode === 'max' ? { mode: 'max' } : { mode: 'fixed', n: Number(S.count) || 0 };
    if (S.countMode === 'fixed') {
      var n = Number(S.count);
      if (!isFinite(n) || Math.floor(n) !== n || n < 1 || n > 300) { S.actionError = 'Enter a whole number from 1 to 300.'; render(); return; }
    }
    var scope = { documents: docsSel, focus: S.focus || '', allow_partial: false };
    if (textIncluded) scope.text = S.text || '';
    else if (String(S.text || '').trim() && docsSel.some(function (d) { return d.document_id === 'text'; })) scope.text = S.text;
    var key = S.idempotencyKey || newKey();
    S.idempotencyKey = key;
    S.submitting = true; S.actionError = ''; render();
    api('/api/mcq/jobs', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({ scope: scope, profile_id: S.profileId, difficulty: S.difficulty, count: countObj,
                             title: String(S.title || '').trim(), topic: String(S.topic || '').trim(), client_request_id: key })
    }).then(function (res) {
      S.submitting = false;
      if (!res.ok) { S.actionError = errText(res, 'Could not start MCQ generation.'); S.idempotencyKey = ''; render(); return; }
      var d = res.data || {};
      S.job = d.job || null;
      S.result = null;
      S.phase = 'progress';
      if (S.job && S.job.id) { persistActive(S.job.id); startPoll(S.job.id); }
      render();
    }).catch(function () { S.submitting = false; S.actionError = 'Could not start MCQ generation.'; S.idempotencyKey = ''; render(); });
  }
  function startPoll(jobId) {
    stopPoll();
    var gen = S.pollGen;
    var delay = 1000;
    function tick() {
      if (gen !== S.pollGen) return;
      if (document.hidden) { S.pollTimer = setTimeout(tick, 1500); return; }
      api('/api/mcq/jobs/' + encodeURIComponent(jobId)).then(function (res) {
        if (gen !== S.pollGen) return;
        if (!res.ok) {
          if (res.status === 404) { persistActive(''); stopPoll(); S.phase = 'source'; S.actionError = 'That generation job was not found.'; render(); return; }
          S.pollTimer = setTimeout(tick, Math.min(5000, delay * 1.4)); delay = Math.min(5000, delay * 1.4); return;
        }
        var d = res.data || {};
        S.job = d.job || S.job;
        if (d.pack) S.lastPack = d.pack;
        var st = (S.job && S.job.status) || '';
        if (st === 'ready' || st === 'failed' || st === 'cancelled') {
          stopPoll(); persistActive('');
          S.result = { job: S.job, pack: d.pack || S.lastPack || null, plan: d.plan || null };
          S.phase = 'result';
          render(); refreshSavedPacks();
          return;
        }
        render();
        S.pollTimer = setTimeout(tick, 1200);
      }).catch(function () { if (gen === S.pollGen) S.pollTimer = setTimeout(tick, 2500); });
    }
    S.pollTimer = setTimeout(tick, 300);
  }
  function adoptActiveJob() {
    api('/api/mcq/jobs?active=1&limit=1').then(function (res) {
      if (!res.ok) return;
      var jobs = (res.data && Array.isArray(res.data.jobs)) ? res.data.jobs : [];
      if (!jobs.length || !jobs[0].job) return;
      S.job = jobs[0].job; S.lastPack = jobs[0].pack || null;
      S.phase = 'progress'; render(); startPoll(S.job.id);
    }).catch(function () {});
  }
  function cancelJob() {
    if (!S.job || !S.job.id) return;
    var b = document.getElementById('mcqCancelJob'); if (b) b.disabled = true;
    api('/api/mcq/jobs/' + encodeURIComponent(S.job.id) + '/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(function (res) {
      if (!res.ok) { toastMsg(errText(res, 'Could not cancel.'), true); render(); return; }
      toastMsg('Cancelling…');
    }).catch(function () { toastMsg('Could not cancel.', true); render(); });
  }
  function resumePack(pid) {
    if (!pid) return;
    S.submitting = true; S.actionError = ''; render();
    api('/api/mcq/packs/' + encodeURIComponent(String(pid)) + '/resume', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(function (res) {
      S.submitting = false;
      if (!res.ok) { S.actionError = errText(res, 'Could not resume that pack.'); render(); return; }
      var d = res.data || {}; S.job = d.job || null; S.result = null; S.phase = 'progress';
      if (S.job && S.job.id) { persistActive(S.job.id); startPoll(S.job.id); }
      render();
    }).catch(function () { S.submitting = false; S.actionError = 'Could not resume that pack.'; render(); });
  }
  function practicePack(pid, title) {
    if (!pid) return;
    api('/api/banks?kind=quiz&pack_id=' + encodeURIComponent(String(pid)) + '&limit=50').then(function (res) {
      if (!res.ok) { toastMsg(errText(res, 'Could not load pack questions.'), true); return; }
      var items = (res.data && Array.isArray(res.data.items)) ? res.data.items : [];
      var ids = items.map(function (x) { return Number(x.id); }).filter(function (n) { return isFinite(n) && n > 0; }).slice(0, 50);
      if (!ids.length) { toastMsg('This pack has no quiz questions yet.'); return; }
      var minutes = Math.max(5, Math.min(90, Math.ceil(ids.length * 45 / 60)));
      if (typeof window.examStartRequest !== 'function') { toastMsg('Practice exam is unavailable right now.'); return; }
      window.examStartRequest({ title: String(title || 'MCQ pack practice').slice(0, 100), time_limit_sec: minutes * 60, count: ids.length, source: 'bank', bank_ids: ids }).then(function (out) {
        if (!out || !out.ok) { toastMsg((out && out.error) || 'Could not start practice.'); return; }
        if (typeof window.openExam === 'function') window.openExam(out.exam.id);
      });
    }).catch(function () { toastMsg('Could not load pack questions.'); });
  }
  function openBank(pack) {
    try {
      if (typeof practiceState !== 'undefined') {
        practiceState.bank.packFilter = pack ? { id: Number(pack.id || pack.pack_id), label: String(pack.title || ('Pack #' + (pack.id || pack.pack_id))) } : null;
        practiceState.bank.kind = 'quiz'; practiceState.bank.q = '';
      }
      if (typeof prSetTab === 'function') prSetTab('bank');
    } catch (e) {}
  }

  /* ── Rendering ─────────────────────────────────────────────────────── */
  function stepNav() {
    var nav = el('ol', 'mcq-stepper');
    nav.id = 'mcqStepper'; nav.setAttribute('aria-label', 'MCQ Studio steps');
    var labels = [ ['source', 'Source'], ['map', 'Scope'], ['profile', 'Exam profile'], ['count', 'Count'], ['progress', 'Generate'] ];
    var cur = phaseIndex(S.phase === 'result' ? 'progress' : S.phase);
    labels.forEach(function (it, i) {
      var li = el('li', 'mcq-step' + (i === cur ? ' is-current' : (i < cur ? ' is-done' : '')));
      var b = el('button', 'mcq-step-btn', (i + 1) + '. ' + it[1]);
      b.type = 'button'; b.dataset.step = it[0];
      if (i === cur) b.setAttribute('aria-current', 'step');
      b.disabled = i > cur || S.job && S.phase === 'progress';
      b.addEventListener('click', function () { if ((i < cur && S.analyze) || it[0] === 'source') setPhase(it[0]); });
      li.appendChild(b); nav.appendChild(li);
    });
    return nav;
  }
  function statusLine(text, isErr) {
    var p = el('p', 'pr-status' + (isErr ? ' is-error' : (text ? ' is-ok' : '')), text || '');
    p.setAttribute('role', isErr ? 'alert' : 'status'); p.hidden = !text;
    return p;
  }
  function renderSource(host) {
    var wrap = el('div', 'mcq-step-body');
    wrap.appendChild(el('p', 'pg-card-sub', 'Pick shelf documents, upload files, or paste notes. Zivo maps pages, slides, sheets, sections and timestamps so you can choose exactly what to cover.'));
    if (S.docsError) wrap.appendChild(statusLine(S.docsError, true));
    var fieldset = el('fieldset', 'mcq-source-docs'); fieldset.id = 'mcqSourceDocs';
    fieldset.appendChild(el('legend', '', 'Shelf documents'));
    if (S.docsLoading) fieldset.appendChild(el('p', 'pr-note', 'Loading your shelf…'));
    else if (!S.docs.length) fieldset.appendChild(el('p', 'pr-note', 'Your shelf is empty. Upload a file or paste notes below.'));
    S.docs.forEach(function (doc) {
      var id = String(doc.id || doc.document_id || '');
      var row = el('label', 'mcq-doc-row');
      var cb = document.createElement('input'); cb.type = 'checkbox'; cb.dataset.docId = id; cb.checked = !!S.selectedDocs[id];
      cb.addEventListener('change', function () { setSelectedDoc(id, cb.checked); render(); });
      row.appendChild(cb);
      row.appendChild(el('span', 'mcq-doc-name', doc.filename || 'Document'));
      row.appendChild(el('span', 'pr-badge', (doc.format || 'file') + ' · ' + (Number(doc.chars) || 0) + ' chars'));
      fieldset.appendChild(row);
    });
    wrap.appendChild(fieldset);
    var upRow = el('div', 'mcq-upload-row');
    var fileInput = document.createElement('input');
    fileInput.type = 'file'; fileInput.multiple = true; fileInput.id = 'mcqFileInput'; fileInput.className = 'mcq-file-input';
    fileInput.accept = '.pdf,.docx,.pptx,.xlsx,.epub,.txt,.md,.csv,.json,.html,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tif,.tiff,.heic,.mp3,.m4a,.wav,.webm,.ogg';
    fileInput.setAttribute('aria-label', 'Upload source files');
    fileInput.addEventListener('change', function () { uploadFiles(fileInput.files); fileInput.value = ''; });
    upRow.appendChild(btn(S.uploadBusy ? 'Uploading…' : 'Upload files', 'pg-btn is-sm', function () { fileInput.click(); }, 'mcqUploadBtn'));
    upRow.appendChild(fileInput);
    upRow.appendChild(el('span', 'pr-note', S.uploadBusy ? 'Keep this tab open while files upload.' : 'Any supported format: PDF, DOCX, PPTX, XLSX, EPUB, text, images and audio.'));
    wrap.appendChild(upRow);
    if (S.uploads.length) {
      var ul = el('ul', 'mcq-upload-list');
      S.uploads.slice(-6).forEach(function (u) { var li = el('li', '', (u.name || 'file') + ' · ' + u.state); ul.appendChild(li); });
      wrap.appendChild(ul);
    }
    var ta = document.createElement('textarea'); ta.className = 'pr-textarea'; ta.id = 'mcqNotes'; ta.maxLength = 200000;
    ta.placeholder = 'Or paste study notes, a chapter, or exam material here.'; ta.value = S.text || '';
    ta.setAttribute('aria-label', 'Pasted study notes');
    ta.addEventListener('input', function () { S.text = ta.value; markSourceChanged(); });
    var f = el('label', 'pr-field'); f.appendChild(el('span', '', 'Paste notes')); f.appendChild(ta); wrap.appendChild(f);
    if (S.analysisStale) wrap.appendChild(statusLine('Sources changed. Re-analyze to update the scope.', true));
    if (S.analyzeError) wrap.appendChild(statusLine(S.analyzeError, true));
    var actions = el('div', 'pr-actions');
    actions.appendChild(btn(S.analyzeBusy ? 'Analyzing…' : 'Analyze content', 'pg-btn is-sm is-primary', analyze, 'mcqAnalyzeBtn'));
    wrap.appendChild(actions);
    return wrap;
  }
  function renderMap(host) {
    var wrap = el('div', 'mcq-step-body');
    var next = null;
    var summary = el('p', 'pr-note'); summary.id = 'mcqMapSummary'; summary.setAttribute('aria-live', 'polite');
    function updateSummary() {
      var w = totalSelectedWords(); var est = estimatedMax();
      summary.textContent = 'Selected ' + w + ' words across ' + selectedCount() + ' areas. Estimated capacity: up to ' + est + ' MCQs. Limit: 300 per job.';
      if (next) next.disabled = !!S.analysisStale || selectedCount() < 1;
    }
    updateSummary();
    wrap.appendChild(summary);
    var incoming = (S.analyze && Array.isArray(S.analyze.sources)) ? S.analyze.sources : [];
    if (!incoming.length) wrap.appendChild(el('p', 'pr-empty', 'No content sources were analyzed.'));
    incoming.forEach(function (src) {
      var did = String(src.document_id || '');
      var fs = el('fieldset', 'mcq-doc-group'); fs.dataset.docId = did;
      fs.appendChild(el('legend', '', (src.filename || 'Document') + ' · ' + (src.format || '') + ' · ' + (Number(src.words) || 0) + ' words'));
      (src.warnings || []).slice(0, 3).forEach(function (w) {
        var msg = fmtWarn(w); if (msg) fs.appendChild(el('p', 'mcq-badge is-warn', msg));
      });
      var secs = Array.isArray(src.sections) ? src.sections : [];
      if (!secs.length) fs.appendChild(el('p', 'pr-note', 'No selectable sections found.'));
      var pageSecs = secs.filter(function (s) { return s && s.kind === 'page'; });
      if (pageSecs.length) {
        var rangeRow = el('div', 'mcq-range-row');
        var fromI = document.createElement('input'); fromI.type = 'number'; fromI.min = '1'; fromI.className = 'pr-input'; fromI.id = 'mcqRangeFrom-' + did; fromI.placeholder = 'From page'; fromI.setAttribute('aria-label', 'From page');
        var toI = document.createElement('input'); toI.type = 'number'; toI.min = '1'; toI.className = 'pr-input'; toI.id = 'mcqRangeTo-' + did; toI.placeholder = 'To page'; toI.setAttribute('aria-label', 'To page');
        rangeRow.appendChild(fromI); rangeRow.appendChild(toI);
        rangeRow.appendChild(btn('Apply range', 'pg-btn is-sm', function () {
          var a = Number(fromI.value), b = Number(toI.value);
          if (!a || !b || a < 1 || b < a) { S.actionError = 'Enter a valid page range.'; render(); return; }
          S.selectedUnits[did] = {};
          pageSecs.forEach(function (s) { var n = Number((s.locator || {}).page || s.ordinal || 0); if (n >= a && n <= b) S.selectedUnits[did][String(s.id)] = true; });
          S.actionError = ''; render();
        }));
        fs.appendChild(rangeRow);
      }
      var list = el('div', 'mcq-unit-list'); list.setAttribute('role', 'group');
      secs.forEach(function (sec) {
        var sid = String(sec.id || '');
        var row = el('label', 'mcq-unit');
        var cb = document.createElement('input'); cb.type = 'checkbox'; cb.dataset.unitId = sid;
        cb.checked = unitSelected(did, sid); cb.disabled = !!sec.empty;
        cb.addEventListener('change', function () { S.selectedUnits[did] = S.selectedUnits[did] || {}; S.selectedUnits[did][sid] = cb.checked; updateSummary(); });
        row.appendChild(cb);
        row.appendChild(el('span', 'mcq-unit-label', (sec.label || sid) + ' · ' + (Number(sec.words) || 0) + ' words'));
        if (sec.kind) row.appendChild(el('span', 'pr-badge', sec.kind));
        list.appendChild(row);
      });
      fs.appendChild(list);
      wrap.appendChild(fs);
    });
    var focusLabel = el('label', 'pr-field'); focusLabel.appendChild(el('span', '', 'Focus or themes (optional)'));
    var focus = document.createElement('input'); focus.type = 'text'; focus.className = 'pr-input'; focus.id = 'mcqFocus'; focus.maxLength = 500;
    focus.placeholder = 'e.g. photosynthesis, light reactions'; focus.value = S.focus || '';
    focus.addEventListener('input', function () { S.focus = focus.value; });
    focusLabel.appendChild(focus); wrap.appendChild(focusLabel);
    if (S.actionError) wrap.appendChild(statusLine(S.actionError, true));
    if (S.analysisStale) wrap.appendChild(statusLine('Sources changed. Go back and re-analyze.', true));
    var actions = el('div', 'pr-actions');
    actions.appendChild(btn('Back', 'pg-btn is-sm', function () { setPhase('source'); }));
    next = btn('Choose exam profile', 'pg-btn is-sm is-primary', function () {
      if (!selectedCount()) { S.actionError = 'Select at least one section or page.'; render(); return; }
      if (S.analysisStale) { S.actionError = 'Re-analyze your sources first.'; render(); return; }
      setPhase('profile');
    }, 'mcqMapNext');
    next.disabled = !!S.analysisStale || selectedCount() < 1;
    actions.appendChild(next); wrap.appendChild(actions);
    return wrap;
  }
  function renderProfile(host) {
    var wrap = el('div', 'mcq-step-body');
    wrap.appendChild(el('p', 'pg-card-sub', 'Choose the exam or level you are preparing for. The profile controls question formats, reasoning depth, distractor style and explanation expectations.'));
    var list = (S.analyze && Array.isArray(S.analyze.profiles)) ? S.analyze.profiles : [];
    var cards = el('div', 'mcq-profile-list'); cards.id = 'mcqProfileList'; cards.setAttribute('role', 'radiogroup'); cards.setAttribute('aria-label', 'Exam profile');
    list.forEach(function (p) {
      var id = String(p.id || '');
      var lab = el('label', 'mcq-profile-card' + (S.profileId === id ? ' is-selected' : ''));
      var radio = document.createElement('input'); radio.type = 'radio'; radio.name = 'mcqProfile'; radio.value = id; radio.checked = S.profileId === id;
      radio.addEventListener('change', function () { if (radio.checked) { S.profileId = id; render(); } });
      lab.appendChild(radio);
      var main = el('span', 'mcq-profile-main');
      main.appendChild(el('strong', '', p.label || id));
      var bits = [];
      if (p.options_count) bits.push(p.options_count + ' options');
      if (p.words_per_mcq) bits.push('~' + p.words_per_mcq + ' words per MCQ');
      if (p.grounding) bits.push('grounding ' + p.grounding);
      main.appendChild(el('span', 'pr-row-meta', bits.join(' · ')));
      if (p.notes) main.appendChild(el('span', 'pr-note', p.notes));
      lab.appendChild(main); cards.appendChild(lab);
    });
    wrap.appendChild(cards);
    if (!list.length) wrap.appendChild(el('p', 'pr-empty', 'Exam profiles are unavailable. Re-analyze or use Custom.'));
    var inline = el('div', 'pr-field-inline');
    var diffLabel = el('label', 'pr-field'); diffLabel.appendChild(el('span', '', 'Difficulty'));
    var sel = document.createElement('select'); sel.className = 'pr-select'; sel.id = 'mcqDifficulty';
    [['easy', 'Easy'], ['standard', 'Standard'], ['hard', 'Hard']].forEach(function (o) {
      var opt = document.createElement('option'); opt.value = o[0]; opt.textContent = o[1]; if (S.difficulty === o[0]) opt.selected = true; sel.appendChild(opt);
    });
    sel.addEventListener('change', function () { S.difficulty = sel.value; });
    diffLabel.appendChild(sel); inline.appendChild(diffLabel);
    wrap.appendChild(inline);
    var titleField = el('label', 'pr-field'); titleField.appendChild(el('span', '', 'Pack title (optional)'));
    var ti = document.createElement('input'); ti.type = 'text'; ti.className = 'pr-input'; ti.id = 'mcqTitle'; ti.maxLength = 120; ti.value = S.title || ''; ti.placeholder = 'e.g. Biology chapter 3 MCQs';
    ti.addEventListener('input', function () { S.title = ti.value; }); titleField.appendChild(ti); wrap.appendChild(titleField);
    var topicField = el('label', 'pr-field'); topicField.appendChild(el('span', '', 'Topic (optional)'));
    var tp = document.createElement('input'); tp.type = 'text'; tp.className = 'pr-input'; tp.id = 'mcqTopic'; tp.maxLength = 100; tp.value = S.topic || ''; tp.placeholder = 'e.g. Cell division';
    tp.addEventListener('input', function () { S.topic = tp.value; }); topicField.appendChild(tp); wrap.appendChild(topicField);
    var actions = el('div', 'pr-actions');
    actions.appendChild(btn('Back', 'pg-btn is-sm', function () { setPhase('map'); }));
    actions.appendChild(btn('Set count', 'pg-btn is-sm is-primary', function () { setPhase('count'); }, 'mcqProfileNext'));
    wrap.appendChild(actions);
    return wrap;
  }
  function renderCount(host) {
    var wrap = el('div', 'mcq-step-body');
    var prof = profileMeta();
    var quota = (S.analyze && S.analyze.quota) || {};
    var est = estimatedMax();
    wrap.appendChild(el('p', 'pr-note', prof.label + ' · ' + (est ? ('estimated capacity up to ' + est + ' questions') : 'capacity from selected scope') + (quota.limit ? (' · today ' + quota.used + '/' + quota.limit + ' generation calls used') : '')));
    var rg = el('div', 'mcq-count-modes'); rg.setAttribute('role', 'radiogroup'); rg.setAttribute('aria-label', 'How many MCQs');
    [['max', 'Maximum possible'], ['fixed', 'Specific number']].forEach(function (it) {
      var lab = el('label', 'mcq-radio');
      var r = document.createElement('input'); r.type = 'radio'; r.name = 'mcqCountMode'; r.value = it[0]; r.checked = S.countMode === it[0];
      r.addEventListener('change', function () { S.countMode = it[0]; render(); });
      lab.appendChild(r); lab.appendChild(el('span', '', it[1])); rg.appendChild(lab);
    });
    wrap.appendChild(rg);
    if (S.countMode === 'fixed') {
      var f = el('label', 'pr-field'); f.appendChild(el('span', '', 'How many MCQs? (1 to 300)'));
      var inp = document.createElement('input'); inp.type = 'number'; inp.className = 'pr-input'; inp.id = 'mcqCount'; inp.min = '1'; inp.max = '300'; inp.inputMode = 'numeric'; inp.value = S.count || '25';
      inp.addEventListener('input', function () { S.count = inp.value; });
      f.appendChild(inp); wrap.appendChild(f);
    } else {
      var b = el('p', 'pr-note'); b.id = 'mcqBatchHint';
      b.textContent = 'Zivo will generate up to the estimated capacity for your selected scope and exam profile, capped at 300 questions.';
      wrap.appendChild(b);
    }
    if (S.actionError) wrap.appendChild(statusLine(S.actionError, true));
    var actions = el('div', 'pr-actions');
    actions.appendChild(btn('Back', 'pg-btn is-sm', function () { setPhase('profile'); }));
    var start = btn(S.submitting ? 'Starting job…' : 'Start generating', 'pg-btn is-sm is-primary', submitJob, 'mcqStartJob');
    start.disabled = !!S.submitting;
    actions.appendChild(start); wrap.appendChild(actions);
    wrap.appendChild(el('p', 'pr-note', 'Generation runs in the background. You can leave this tab, cancel anytime, and resume partial packs.'));
    return wrap;
  }
  function renderProgress(host) {
    var wrap = el('div', 'mcq-step-body');
    var job = S.job || {};
    var detail = job.detail && typeof job.detail === 'object' ? job.detail : {};
    var card = el('section', 'pg-card mcq-job-card'); card.id = 'mcqJobCard';
    card.appendChild(el('h3', 'mcq-title', job.status === 'running' ? 'Generating MCQs…' : (job.status === 'pending' ? 'Queued for generation…' : 'Generation ' + (job.status || 'running'))));
    var pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
    var bar = el('div', 'mcq-progress'); bar.id = 'mcqProgressBar'; bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-valuemin', '0'); bar.setAttribute('aria-valuemax', '100'); bar.setAttribute('aria-valuenow', String(pct));
    bar.setAttribute('aria-valuetext', 'Generating: ' + pct + ' percent');
    var fill = el('div', 'mcq-progress-fill'); fill.style.width = pct + '%'; bar.appendChild(fill); card.appendChild(bar);
    var stage = el('p', 'pr-row-meta'); stage.id = 'mcqJobStage';
    stage.textContent = (detail.message || job.stage || 'Preparing your content…') + ' · ' + pct + '%';
    card.appendChild(stage);
    var line = el('p', 'pr-note'); line.id = 'mcqJobDetail';
    line.textContent = 'Saved ' + (Number(detail.saved) || 0) + ' of ' + (Number(detail.target) || (S.result && S.result.plan && S.result.plan.target) || 'many') + ' questions · ' + (Number(detail.duplicates) || 0) + ' duplicates · ' + (Number(detail.dropped) || 0) + ' dropped';
    card.appendChild(line);
    if (S.actionError) card.appendChild(statusLine(S.actionError, true));
    var actions = el('div', 'pr-actions');
    var cancel = btn('Cancel generation', 'pg-btn is-sm is-danger', cancelJob, 'mcqCancelJob');
    cancel.disabled = job.status !== 'pending' && job.status !== 'running';
    actions.appendChild(cancel); card.appendChild(actions);
    card.appendChild(el('p', 'pr-note', 'You can switch tabs while this runs. Progress is saved after every batch and partial results are kept.'));
    wrap.appendChild(card);
    return wrap;
  }
  function renderResult(host) {
    var wrap = el('div', 'mcq-step-body');
    var res = S.result || {};
    var job = res.job || S.job || {};
    var result = job.result && typeof job.result === 'object' ? job.result : {};
    var pack = res.pack || S.lastPack || {};
    var pid = Number(pack.id || pack.pack_id || result.pack_id || 0);
    var status = job.status || pack.status || 'ready';
    var card = el('section', 'pg-card mcq-result-card'); card.id = 'mcqResultCard'; card.dataset.status = status;
    card.appendChild(el('h3', 'mcq-title', status === 'ready' ? 'MCQ pack ready' : (status === 'cancelled' ? 'Generation cancelled' : (status === 'failed' ? 'Generation failed' : 'Partial pack ready'))));
    var saved = Number(result.saved || pack.item_count || 0);
    var grid = el('div', 'mcq-counts');
    [['Questions saved', saved], ['Requested', result.requested || (res.plan && res.plan.target) || '-'], ['Duplicates skipped', result.duplicates || 0], ['Dropped', result.dropped || 0]].forEach(function (it) {
      var box = el('div', 'mcq-count-box'); box.appendChild(el('strong', '', String(it[1]))); box.appendChild(el('span', '', it[0])); grid.appendChild(box);
    });
    card.appendChild(grid);
    if (job.error) card.appendChild(statusLine(job.error, true));
    if (S.actionError) card.appendChild(statusLine(S.actionError, true));
    var actions = el('div', 'pr-actions');
    if (pid && saved > 0) {
      var practice = btn('Practice up to 50', 'pg-btn is-sm is-primary', function () { practicePack(pid, (pack.title || 'MCQ pack') + ' practice'); }, 'mcqPracticeBtn');
      actions.appendChild(practice);
      actions.appendChild(btn('Open in bank', 'pg-btn is-sm', function () { openBank({ id: pid, title: pack.title }); }, 'mcqOpenBankBtn'));
      var exp = el('a', 'pg-btn is-sm', 'Export JSON'); exp.id = 'mcqExportBtn'; exp.href = '/api/quiz_packs/' + pid + '/export'; exp.setAttribute('download', 'zivo-quizpack-' + pid + '.json');
      actions.appendChild(exp);
    }
    if (pid && status !== 'ready') {
      actions.appendChild(btn(S.submitting ? 'Resuming…' : 'Resume pack', 'pg-btn is-sm', function () { resumePack(pid); }, 'mcqResumeBtn'));
    }
    actions.appendChild(btn('Dismiss', 'pg-btn is-sm', function () { S.result = null; S.job = null; S.idempotencyKey = ''; S.actionError = ''; setPhase('source'); }, 'mcqDismissBtn'));
    card.appendChild(actions);
    wrap.appendChild(card);
    return wrap;
  }
  function renderSaved(host) {
    var sec = el('section', 'pg-card'); sec.id = 'prSavedPacksSection';
    sec.appendChild(el('h3', 'mcq-title', 'Saved MCQ packs'));
    if (S.savedError) sec.appendChild(statusLine(S.savedError, true));
    if (S.savedLoading && !S.savedPacks.length) sec.appendChild(el('p', 'pr-note', 'Loading saved packs…'));
    else if (!S.savedPacks.length) sec.appendChild(el('p', 'today-empty', 'No saved MCQ packs yet. Generate one above and it will appear here.'));
    else {
      var ul = el('ul', 'pr-list');
      S.savedPacks.forEach(function (p) {
        var pid = Number(p.id || p.pack_id || 0);
        var li = el('li', 'pr-row mcq-pack-card'); li.dataset.packId = String(pid);
        var main = el('div', 'pr-row-main');
        main.appendChild(el('p', 'pr-row-title', (p.title || 'MCQ pack') + ' · ' + (p.topic || 'General')));
        var bits = [String(p.exam_profile || 'custom'), String(p.status || ''), (Number(p.item_count) || 0) + ' questions'];
        if (p.created_at) bits.push(String(p.created_at).slice(0, 10));
        main.appendChild(el('p', 'pr-row-meta', bits.join(' · ')));
        var side = el('div', 'pr-row-side');
        if (Number(p.item_count) > 0) {
          side.appendChild(btn('Practice', 'pg-btn is-sm is-primary', function () { practicePack(pid, (p.title || 'MCQ pack') + ' practice'); }));
          side.appendChild(btn('Open bank', 'pg-btn is-sm', function () { openBank({ id: pid, title: p.title }); }));
        }
        if (p.status === 'partial' || p.status === 'cancelled' || p.status === 'failed') {
          side.appendChild(btn('Resume', 'pg-btn is-sm', function () { resumePack(pid); }));
        }
        li.appendChild(main); li.appendChild(side); ul.appendChild(li);
      });
      sec.appendChild(ul);
    }
    host.appendChild(sec);
  }
  function render() {
    if (!mountedHost) return;
    mountedHost.textContent = '';
    var root = el('div', 'mcq'); root.id = 'prMcqRoot'; root.dataset.phase = S.phase;
    root.appendChild(el('h2', 'mcq-title', 'Create MCQs from your content'));
    root.appendChild(stepNav());
    var body = el('section', 'pg-card mcq-card');
    var titleMap = { source: 'Choose sources', map: 'Choose scope', profile: 'Choose exam profile', count: 'How many MCQs?', progress: 'Generating', result: 'Result' };
    var h = el('h3', 'mcq-title', titleMap[S.phase] || 'MCQ Studio'); h.id = 'mcqStepTitle'; h.tabIndex = -1; body.appendChild(h);
    var host = el('div'); host.id = 'mcqStepHost';
    if (S.phase === 'source') host.appendChild(renderSource(host));
    else if (S.phase === 'map') host.appendChild(renderMap(host));
    else if (S.phase === 'profile') host.appendChild(renderProfile(host));
    else if (S.phase === 'count') host.appendChild(renderCount(host));
    else if (S.phase === 'progress') host.appendChild(renderProgress(host));
    else if (S.phase === 'result') host.appendChild(renderResult(host));
    body.appendChild(host);
    if (S.notice) { body.appendChild(statusLine(S.notice, false)); S.notice = ''; }
    root.appendChild(body);
    mountedHost.appendChild(root);
    renderSaved(mountedHost);
    var live = el('div', 'sr-only'); live.id = 'mcqLive'; live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite');
    live.textContent = S.phase === 'progress' && S.job ? (S.job.stage || 'Generating') : (titleMap[S.phase] || '');
    mountedHost.appendChild(live);
    if (renderLegacyCb) {
      var det = document.createElement('details'); det.id = 'prLegacyQuickPack'; det.className = 'mcq-legacy';
      var sum = document.createElement('summary', '', 'Quick pack (max 12)'); det.appendChild(sum);
      var inner = el('div', 'mcq-legacy-body'); det.appendChild(inner); mountedHost.appendChild(det);
      renderLegacyCb(inner);
    }
    // Restore focus target after step renders for keyboard users.
    try { var t = document.getElementById('mcqStepTitle'); if (t && document.activeElement && document.activeElement.id === 'mcqStepTitle') t.focus({ preventScroll: true }); } catch (e) {}
  }
  function mount(host, legacyCb) {
    mountedHost = host; renderLegacyCb = legacyCb || null;
    if (!S.docs.length && !S.docsLoading) refreshDocList(); else render();
    refreshSavedPacks();
    adoptActiveJob();
  }
  window.ZivoMcqStudio = {
    mount: mount,
    state: function () { return JSON.parse(JSON.stringify({ phase: S.phase, docs: S.docs.length, selectedDocs: Object.keys(S.selectedDocs).length, analyze: !!S.analyze, profileId: S.profileId, countMode: S.countMode, job: S.job ? { id: S.job.id, status: S.job.status, progress: S.job.progress } : null, result: !!S.result, savedPacks: S.savedPacks.length })); },
    reset: function () { stopPoll(); S.phase = 'source'; S.analyze = null; S.job = null; S.result = null; S.analysisStale = false; S.actionError = ''; persistActive(''); render(); },
    refresh: function () { refreshSavedPacks(); render(); }
  };
})();
