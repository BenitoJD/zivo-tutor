/* Zivo Diagrams studio: Archify-powered interactive diagrams and cartoon explainers from prompts, notes or shelf sources. */
(function () {
  'use strict';

  var TYPES = [
    ['architecture', 'Architecture', 'Components and connections'],
    ['workflow', 'Workflow', 'Steps, lanes and branches'],
    ['sequence', 'Sequence', 'Messages over time'],
    ['dataflow', 'Dataflow', 'Stages that transform data'],
    ['lifecycle', 'Lifecycle', 'States and transitions'],
    ['erd', 'ERD', 'Entities, keys and links'],
    ['tree', 'Tree', 'Hierarchies and outlines'],
    ['class', 'Class', 'Types, fields and methods'],
    ['timeline', 'Timeline', 'Events on one clock'],
    ['waterfall', 'Waterfall', 'Nested timing spans']
  ];
  var TYPE_MAP = {};
  TYPES.forEach(function (t) { TYPE_MAP[t[0]] = { id: t[0], label: t[1], blurb: t[2] }; });
  var PRESETS = [
    ['classic', 'Classic'], ['signal-flow', 'Signal flow'], ['blueprint', 'Blueprint'], ['editorial', 'Editorial'],
    ['sketch', 'Sketch'], ['pastel', 'Pastel'], ['playbook', 'Playbook'], ['notebook', 'Notebook'],
    ['cartoon', 'Cartoon']
  ];
  var PRESET_MAP = {};
  PRESETS.forEach(function (p) { PRESET_MAP[p[0]] = { id: p[0], label: p[1] }; });
  var NOTE_KIND_LABELS = { notes: 'Study notes', revision: 'Revision sheet', flashcards: 'Flashcards', quiz: 'Quiz' };

  var state = {
    loaded: false, loading: false, error: '', loadSeq: 0,
    diagrams: [], notes: [], docs: [], sourcesLoaded: false,
    current: null, blankMode: false,
    options: { type: 'architecture', preset: 'classic' },
    draft: { tab: 'prompt', prompt: '', noteId: '', docId: '', focus: '' },
    busy: false, busyKind: '', status: '', statusErr: false, jobId: '', jobCancelBusy: false,
    refine: { text: '', busy: false },
    studyBusy: '',
    deleteConfirmId: null, deleteTimer: 0,
    frameLoaded: false, themeObserver: null
  };

  function host() { return document.getElementById('pageDiagrams'); }
  function elm(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function mkBtn(label, cls, onClick, opts) {
    opts = opts || {};
    var b = document.createElement('button');
    b.type = 'button';
    b.className = cls || 'pg-btn';
    if (opts.id) b.id = opts.id;
    if (opts.title) b.title = opts.title;
    b.setAttribute('aria-label', opts.ariaLabel || label);
    if (opts.disabled) b.disabled = true;
    b.appendChild(elm('span', '', label));
    if (opts.keys && opts.keys.length) opts.keys.forEach(function (k) { b.appendChild(elm('kbd', '', k)); });
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function toastMsg(msg) {
    try { if (typeof toast === 'function') toast(msg); } catch (e) {}
  }
  function apiError(data, fallback) {
    try { if (typeof apiErr === 'function') return apiErr({ data: data || {} }, fallback); } catch (e) {}
    return (data && data.error) ? String(data.error) : (fallback || 'Something went wrong.');
  }
  function typeInfo(id) { return TYPE_MAP[id] || TYPE_MAP.architecture; }
  function presetInfo(id) { return PRESET_MAP[id] || PRESET_MAP.classic; }
  function isCartoonDiagram(d) {
    if (!d) return false;
    if (String(d.preset || '').toLowerCase() === 'cartoon') return true;
    var spec = d.spec || {};
    var meta = spec.meta || {};
    return String(spec.kind || '').toLowerCase() === 'cartoon' || String(meta.visual_preset || '').toLowerCase() === 'cartoon';
  }
  function diagramTitle(d) {
    return String((d && d.title) || (d && d.spec && d.spec.meta && d.spec.meta.title) || 'Untitled diagram');
  }
  function safeText(value) { return String(value == null ? '' : value).replace(/\s+/g, ' ').trim(); }
  function timeLabel(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    try {
      var today = new Date();
      var sameDay = d.toDateString() === today.toDateString();
      return sameDay ? d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    } catch (e) { return String(iso).slice(0, 16); }
  }
  function cloneDiagram(d) {
    if (!d) return null;
    var copy = Object.assign({}, d);
    try { copy.spec = JSON.parse(JSON.stringify(d.spec || {})); } catch (e) { copy.spec = {}; }
    return copy;
  }
  function syncOptionsFromDiagram(d) {
    if (!d) return;
    var t = d.diagram_type || (d.spec && d.spec.diagram_type) || state.options.type;
    var p = d.preset || (d.spec && d.spec.meta && d.spec.meta.visual_preset) || state.options.preset;
    state.options.type = TYPE_MAP[t] ? t : 'architecture';
    state.options.preset = PRESET_MAP[p] ? p : 'classic';
  }
  function currentTheme() {
    return (document.documentElement && document.documentElement.dataset && document.documentElement.dataset.theme === 'dark') ? 'dark' : 'light';
  }
  function frameUrl(id) {
    return '/api/diagrams/' + encodeURIComponent(String(id)) + '/view?theme=' + currentTheme();
  }
  function jfetch(url) {
    return fetch(url, { cache: 'no-store' }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; });
    }).catch(function () { return { ok: false, data: {} }; });
  }

  /* ── Page loading and persistence ───────────────────────────────────── */
  function loadDiagramsPage() {
    if (state.loading) return;
    state.loading = true;
    if (!state.loaded) { state.error = ''; renderPage(); }
    var seq = ++state.loadSeq;
    Promise.all([
      jfetch('/api/diagrams?limit=60'),
      jfetch('/api/notes?limit=60'),
      jfetch('/api/documents?limit=100')
    ]).then(function (res) {
      if (seq !== state.loadSeq) return;
      var listRes = res[0], notesRes = res[1], docsRes = res[2];
      if (!listRes.ok || !listRes.data || !listRes.data.ok) throw new Error(apiError(listRes.data, 'Could not load saved diagrams.'));
      state.diagrams = Array.isArray(listRes.data.diagrams) ? listRes.data.diagrams : [];
      state.notes = (notesRes.ok && notesRes.data && notesRes.data.ok && Array.isArray(notesRes.data.notes)) ? notesRes.data.notes : [];
      state.docs = (docsRes.ok && docsRes.data && docsRes.data.ok && Array.isArray(docsRes.data.documents)) ? docsRes.data.documents.map(function (d) {
        return { id: String(d.id || ''), filename: d.filename || 'Document', chars: Number(d.chars) || 0, format: d.format || '' };
      }) : [];
      state.sourcesLoaded = true;
      if (state.draft.noteId && !state.notes.some(function (n) { return String(n.id) === String(state.draft.noteId); })) state.draft.noteId = '';
      if (state.draft.docId && !state.docs.some(function (d) { return String(d.id) === String(state.draft.docId); })) state.draft.docId = '';
      if (!state.current && !state.blankMode && state.diagrams.length && !state.busy && !state.refine.busy) {
        state.current = cloneDiagram(state.diagrams[0]);
        syncOptionsFromDiagram(state.current);
      } else if (state.current && !state.busy && !state.refine.busy) {
        var fresh = null;
        for (var i = 0; i < state.diagrams.length; i++) if (state.diagrams[i].id === state.current.id) { fresh = state.diagrams[i]; break; }
        if (fresh && fresh.updated_at && fresh.updated_at !== state.current.updated_at) {
          state.current = cloneDiagram(fresh);
          syncOptionsFromDiagram(state.current);
        }
      }
      state.loaded = true;
      state.loading = false;
      state.error = '';
    }).catch(function (e) {
      if (seq !== state.loadSeq) return;
      state.loading = false;
      state.error = (e && e.message) ? String(e.message) : 'Could not open Diagrams studio.';
      if (!state.loaded) renderPage();
      else toastMsg(state.error);
      return;
    }).then(function () {
      if (seq !== state.loadSeq) return;
      if (document.body && document.body.dataset.page === 'diagrams') {
        if (state.loaded) renderPage();
      }
    });
  }

  function newBlankDiagram() {
    state.current = null;
    state.blankMode = true;
    state.status = '';
    state.statusErr = false;
    state.refine.text = '';
    state.frameLoaded = false;
    renderPanelSlot();
    renderPreviewSlot();
    renderSavedSlot();
    syncPreviewToolbar();
    var target = document.getElementById('dgPromptInput');
    if (target) { try { target.focus({ preventScroll: true }); } catch (e) {} }
  }

  function openDiagramById(id) {
    var found = null;
    for (var i = 0; i < state.diagrams.length; i++) if (String(state.diagrams[i].id) === String(id)) { found = state.diagrams[i]; break; }
    if (!found) return;
    state.current = cloneDiagram(found);
    state.blankMode = false;
    state.status = 'Opened ' + diagramTitle(state.current) + '.';
    state.statusErr = false;
    state.refine.text = '';
    state.frameLoaded = false;
    syncOptionsFromDiagram(state.current);
    renderPanelSlot();
    renderPreviewSlot();
    renderSavedSlot();
    syncPreviewToolbar();
    try { window.scrollTo({ top: 0, behavior: 'instant' }); } catch (e) { try { window.scrollTo(0, 0); } catch (err) {} }
  }

  function deleteDiagramById(diagram, btn) {
    if (!diagram) return;
    if (state.deleteConfirmId !== diagram.id) {
      state.deleteConfirmId = diagram.id;
      if (state.deleteTimer) clearTimeout(state.deleteTimer);
      if (btn) { btn.classList.add('is-danger'); var sp0 = btn.querySelector('span'); if (sp0) sp0.textContent = 'Delete?'; }
      state.deleteTimer = setTimeout(function () {
        state.deleteConfirmId = null;
        var b = document.querySelector('.dg-card [data-dg-delete-diagram="' + String(diagram.id) + '"]');
        if (b) { b.classList.remove('is-danger'); var sp = b.querySelector('span'); if (sp) sp.textContent = 'Delete'; }
      }, 2800);
      return;
    }
    state.deleteConfirmId = null;
    fetch('/api/diagrams/' + encodeURIComponent(String(diagram.id)), { method: 'DELETE' })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not delete that diagram.'));
        state.diagrams = state.diagrams.filter(function (d) { return d.id !== diagram.id; });
        var wasCurrent = state.current && state.current.id === diagram.id;
        if (wasCurrent) {
          state.current = null;
          state.blankMode = true;
          state.status = 'Diagram deleted. Create or open another one.';
          state.statusErr = false;
          state.refine.text = '';
          state.frameLoaded = false;
        }
        renderSavedSlot();
        if (wasCurrent) { renderPanelSlot(); renderPreviewSlot(); syncPreviewToolbar(); }
        toastMsg('Diagram deleted');
      }).catch(function (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not delete that diagram.'); });
  }

  /* ── Generate and refine ────────────────────────────────────────────── */
  function pollDiagramStudioJob(jobId) {
    return new Promise(function (resolve, reject) {
      var delay = 700, timer = 0, stopped = false;
      function finish(ok, value) {
        if (stopped) return;
        stopped = true;
        if (timer) { try { clearTimeout(timer); } catch (e) {} }
        timer = 0;
        if (state.jobId === jobId) state.jobId = '';
        if (ok) resolve(value); else reject(value);
      }
      function schedule() {
        if (stopped || state.jobId !== jobId) return;
        if (document.hidden) {
          var onVis = function () {
            if (document.hidden) return;
            document.removeEventListener('visibilitychange', onVis);
            schedule();
          };
          document.addEventListener('visibilitychange', onVis);
          return;
        }
        timer = setTimeout(tick, delay);
        delay = Math.min(5000, Math.round(delay * 1.5));
      }
      function tick() {
        timer = 0;
        if (stopped || state.jobId !== jobId) return;
        fetch('/api/jobs/' + encodeURIComponent(jobId), { cache: 'no-store', credentials: 'same-origin' })
          .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); })
          .then(function (res) {
            if (stopped || state.jobId !== jobId) return;
            if (!res.ok || !res.data || !res.data.ok) { schedule(); return; }
            var job = res.data.job || res.data;
            var st = String(job.status || 'pending');
            var pct = Number(job.progress || 0);
            if (st === 'ready') {
              var result = job.result || {};
              if (!result.diagram) { finish(false, new Error('Diagrams studio returned no diagram.')); return; }
              finish(true, { ok: true, diagram: result.diagram, seconds: result.seconds });
              return;
            }
            if (st === 'failed' || st === 'cancelled') {
              finish(false, new Error(job.error || (st === 'cancelled' ? 'Diagram generation cancelled.' : 'Could not generate a diagram.')));
              return;
            }
            var base = state.busyKind === 'refine' ? 'Refining your diagram' : 'Zivo is shaping your visual';
            state.status = base + (pct > 0 ? ' (' + pct + '%)' : '') + '...';
            try { var stEl = document.getElementById('dgStatus'); if (stEl) stEl.textContent = state.status; } catch (e) {}
            schedule();
          })
          .catch(function () { schedule(); });
      }
      schedule();
    });
  }
  function cancelDiagramStudioJob() {
    if (!state.jobId || state.jobCancelBusy) return;
    state.jobCancelBusy = true;
    fetch('/api/jobs/' + encodeURIComponent(state.jobId) + '/cancel', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', credentials: 'same-origin'
    }).then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) { if (!d || !d.ok) toastMsg(apiError(d, 'Could not cancel.')); })
      .catch(function () { toastMsg('Could not cancel right now.'); })
      .then(function () { state.jobCancelBusy = false; });
  }
  function generateNow() {
    if (state.busy || state.refine.busy) return Promise.resolve(false);
    var tab = state.draft.tab;
    var payload = {
      diagram_type: state.options.type,
      preset: state.options.preset,
      source_kind: tab === 'prompt' ? 'prompt' : (tab === 'note' ? 'note' : 'document')
    };
    var focusEl = document.getElementById('dgFocusInput');
    var focusText = String((focusEl && focusEl.value) || state.draft.focus || '').trim();
    if (focusEl) state.draft.focus = focusEl.value || '';
    if (focusText && (tab === 'note' || tab === 'document')) payload.focus = focusText.slice(0, 300);
    if (tab === 'prompt') {
      var promptText = String(state.draft.prompt || '').trim();
      if (promptText.length < 4) {
        toastMsg('Describe what you want to diagram first.');
        var ta = document.getElementById('dgPromptInput');
        if (ta) { try { ta.focus({ preventScroll: true }); } catch (e) {} }
        return Promise.resolve(false);
      }
      payload.prompt = state.draft.prompt;
    } else if (tab === 'note') {
      if (!state.draft.noteId) {
        toastMsg('Choose a saved note sheet first.');
        var ns = document.getElementById('dgNoteSelect');
        if (ns) { try { ns.focus({ preventScroll: true }); } catch (e) {} }
        return Promise.resolve(false);
      }
      payload.note_id = String(state.draft.noteId);
      payload.prompt = state.draft.prompt || '';
    } else {
      if (!state.draft.docId) {
        toastMsg('Choose a source document first.');
        var ds = document.getElementById('dgDocSelect');
        if (ds) { try { ds.focus({ preventScroll: true }); } catch (e) {} }
        return Promise.resolve(false);
      }
      payload.document_id = String(state.draft.docId);
      payload.prompt = state.draft.prompt || '';
    }
    state.busy = true;
    state.busyKind = 'generate';
    var cartoonPick = state.options.preset === 'cartoon';
    state.status = tab === 'prompt'
      ? (cartoonPick ? 'Zivo is drawing a friendly cartoon explainer...' : 'Zivo is planning your diagram and drawing the canvas...')
      : (cartoonPick ? 'Zivo is reading your source and drawing a cartoon explainer...' : 'Zivo is reading your source and shaping your diagram...');
    state.statusErr = false;
    renderPanelSlot();
    if (!state.current) renderPreviewSlot();
    syncPreviewToolbar();
    return fetch('/api/diagrams/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d }; });
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not generate a diagram.'));
      if (res.data.diagram) return res.data;
      var jid = res.data.job_id || res.data.id;
      if (res.status === 202 || jid) {
        state.jobId = String(jid || '');
        if (!state.jobId) throw new Error(apiError(res.data, 'Could not generate a diagram.'));
        renderPanelSlot();
        return pollDiagramStudioJob(state.jobId);
      }
      throw new Error(apiError(res.data, 'Could not generate a diagram.'));
    }).then(function (data) {
      var diagram = data.diagram;
      state.busy = false;
      state.busyKind = '';
      state.jobId = '';
      var cartoonReady = isCartoonDiagram(diagram);
      state.status = (data.seconds ? (cartoonReady ? 'Cartoon explainer ready in ' : 'Diagram ready in ') + String(data.seconds) + 's. ' : (cartoonReady ? 'Cartoon explainer ready. ' : 'Diagram ready. '))
        + (cartoonReady ? 'Refine it or ask Zivo about it.' : 'Open it full screen, ask Zivo or take a quick quiz.');
      state.statusErr = false;
      state.current = diagram;
      state.blankMode = false;
      state.refine.text = '';
      state.frameLoaded = false;
      syncOptionsFromDiagram(diagram);
      state.diagrams = [diagram].concat(state.diagrams.filter(function (d) { return d.id !== diagram.id; }));
      renderPanelSlot();
      renderPreviewSlot();
      renderSavedSlot();
      syncPreviewToolbar();
      toastMsg(cartoonReady ? 'Cartoon explainer ready' : 'Interactive diagram ready');
      return true;
    }).catch(function (e) {
      state.busy = false;
      state.busyKind = '';
      state.jobId = '';
      state.status = (e && e.message) ? String(e.message) : 'Could not generate a diagram.';
      state.statusErr = !/cancelled/i.test(state.status);
      renderPanelSlot();
      if (!state.current) renderPreviewSlot();
      syncPreviewToolbar();
      return false;
    });
  }

  function refineNow() {
    if (!state.current || state.busy || state.refine.busy) return Promise.resolve(false);
    var text = String(state.refine.text || '').trim();
    if (text.length < 2) {
      toastMsg('Describe how you want to refine this diagram.');
      var inp = document.getElementById('dgRefineInput');
      if (inp) { try { inp.focus({ preventScroll: true }); } catch (e) {} }
      return Promise.resolve(false);
    }
    var diagram = state.current;
    state.refine.busy = true;
    state.busyKind = 'refine';
    state.status = 'Refining your diagram...';
    state.statusErr = false;
    renderPanelSlot();
    syncPreviewToolbar();
    return fetch('/api/diagrams/' + encodeURIComponent(String(diagram.id)) + '/refine', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instruction: text })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d }; });
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not refine this diagram.'));
      if (res.data.diagram) return res.data;
      var jid = res.data.job_id || res.data.id;
      if (res.status === 202 || jid) {
        state.jobId = String(jid || '');
        if (!state.jobId) throw new Error(apiError(res.data, 'Could not refine this diagram.'));
        renderPanelSlot();
        return pollDiagramStudioJob(state.jobId);
      }
      throw new Error(apiError(res.data, 'Could not refine this diagram.'));
    }).then(function (data) {
      var updated = data.diagram;
      state.refine.busy = false;
      state.busyKind = '';
      state.jobId = '';
      state.refine.text = '';
      state.status = (data.seconds ? 'Diagram refined in ' + String(data.seconds) + 's. ' : 'Diagram refined. ') + 'Saved with your changes.';
      state.statusErr = false;
      state.current = updated;
      state.frameLoaded = false;
      syncOptionsFromDiagram(updated);
      state.diagrams = [updated].concat(state.diagrams.filter(function (d) { return d.id !== updated.id; }));
      renderPanelSlot();
      renderPreviewSlot();
      renderSavedSlot();
      syncPreviewToolbar();
      toastMsg('Diagram refined');
      return true;
    }).catch(function (e) {
      state.refine.busy = false;
      state.busyKind = '';
      state.jobId = '';
      state.status = (e && e.message) ? String(e.message) : 'Could not refine this diagram.';
      state.statusErr = !/cancelled/i.test(state.status);
      renderPanelSlot();
      syncPreviewToolbar();
      return false;
    });
  }

  /* ── Toolbar actions, export and study handoff ──────────────────────── */
  function triggerDownload(url) {
    try {
      var a = document.createElement('a');
      a.href = url;
      a.download = '';
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { try { document.body.removeChild(a); } catch (e) {} }, 400);
      return true;
    } catch (e) { toastMsg('Could not start the download.'); return false; }
  }
  function exportHtml() {
    if (!state.current) return false;
    var ok = triggerDownload('/api/diagrams/' + encodeURIComponent(String(state.current.id)) + '/download?format=html');
    if (ok) toastMsg('HTML download started');
    return ok;
  }
  function exportJson() {
    if (!state.current) return false;
    var ok = triggerDownload('/api/diagrams/' + encodeURIComponent(String(state.current.id)) + '/download?format=json');
    if (ok) toastMsg('JSON download started');
    return ok;
  }
  function openFullView() {
    if (!state.current) return false;
    var url = frameUrl(state.current.id);
    try {
      var win = window.open(url, '_blank', 'noopener');
      if (!win) { try { toastMsg('Allow pop-ups to open the full view, or use the preview below.'); } catch (e) {} }
    } catch (e) { toastMsg('Could not open the full view.'); }
    return true;
  }
  function syncPreviewToolbar() {
    var has = !!state.current;
    var blocked = state.busy || state.refine.busy;
    var disableMap = {
      dgOpenFullBtn: !has || blocked,
      dgDownloadHtmlBtn: !has || blocked,
      dgDownloadJsonBtn: !has || blocked,
      dgExplainBtn: !has || blocked || !!state.studyBusy,
      dgQuizBtn: !has || blocked || !!state.studyBusy
    };
    Object.keys(disableMap).forEach(function (id) {
      var b = document.getElementById(id);
      if (b) b.disabled = disableMap[id];
    });
    var ex = document.getElementById('dgExplainBtn');
    if (ex) { var sp = ex.querySelector('span'); if (sp) sp.textContent = state.studyBusy === 'explain' ? 'Sending...' : 'Ask Zivo'; }
    var qz = document.getElementById('dgQuizBtn');
    if (qz) { var sp2 = qz.querySelector('span'); if (sp2) sp2.textContent = state.studyBusy === 'quiz' ? 'Sending...' : 'Quiz me'; }
    var badge = document.getElementById('dgSaveState');
    if (badge) badge.textContent = state.studyBusy ? 'Preparing...' : (has ? 'Saved' : 'Ready');
  }
  function handoffToTutor(kind) {
    if (!state.current || state.studyBusy) return;
    var diagram = state.current;
    state.studyBusy = kind;
    syncPreviewToolbar();
    fetch('/api/diagrams/' + encodeURIComponent(String(diagram.id)) + '/study', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; });
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not prepare your diagram for Zivo.'));
      var doc = res.data.document || {};
      var prompts = {
        explain: 'Explain this diagram step by step, starting with the big picture and then the main path.',
        quiz: 'Quiz me on this diagram with one quick check.'
      };
      var prompt = prompts[kind] || prompts.explain;
      state.studyBusy = '';
      syncPreviewToolbar();
      if (typeof navigatePage === 'function') navigatePage('tutor', { noFocus: true });
      try { if (window.ZivoListen && ZivoListen.state().playing) ZivoListen.pause(); } catch (e) {}
      try { hideWelcome(); } catch (e) {}
      try {
        addUser(prompt, { attachments: [{ document_id: doc.document_id || doc.id, filename: doc.filename, chars: doc.chars, format: 'txt', preview: doc.preview || '' }] });
        scrollDown();
      } catch (e) {}
      try { doChat({ text: prompt, attachments: [doc.document_id || doc.id] }, { noAttachments: true }); } catch (e) {}
    }).catch(function (e) {
      state.studyBusy = '';
      syncPreviewToolbar();
      toastMsg((e && e.message) ? String(e.message) : 'Could not prepare your diagram for Zivo.');
    });
  }

  /* ── Page rendering slots ───────────────────────────────────────────── */
  function appendHeader(page, actions) {
    if (typeof pageHeader === 'function') {
      page.appendChild(pageHeader('diagrams', 'Diagrams studio', 'Diagrams',
        'Turn an idea, a note or a source into a clear visual. Choose an interactive diagram or a friendly cartoon explainer.', actions));
      return;
    }
    var head = elm('header', 'page-head');
    var main = elm('div', 'page-head-main');
    main.appendChild(elm('div', 'page-kicker', 'Diagrams studio'));
    main.appendChild(elm('h1', 'page-title', 'Diagrams'));
    main.appendChild(elm('p', 'page-sub', 'Turn an idea, a note or a source into a clear visual. Choose an interactive diagram or a friendly cartoon explainer.'));
    head.appendChild(main);
    if (actions && actions.length) {
      var row = elm('div', 'page-actions');
      actions.forEach(function (a) { if (a) row.appendChild(mkBtn(a.label, a.cls || 'pg-btn', a.onClick, a)); });
      head.appendChild(row);
    }
    page.appendChild(head);
  }

  function renderPage() {
    var page = host();
    if (!page || !document.body || document.body.dataset.page !== 'diagrams') return;
    page.textContent = '';
    if (!state.loaded && state.loading) {
      appendHeader(page, []);
      var loadBox = elm('div', 'dg-panel dg-loading-box', 'Opening Diagrams studio...');
      loadBox.setAttribute('role', 'status');
      page.appendChild(loadBox);
      return;
    }
    if (!state.loaded && state.error) {
      appendHeader(page, []);
      var errBox = elm('div', 'dg-panel');
      var errText = elm('p', 'dg-err-line', state.error);
      errBox.appendChild(errText);
      errBox.appendChild(mkBtn('Try again', 'pg-btn is-primary', function () { state.error = ''; state.loading = false; loadDiagramsPage(); }));
      page.appendChild(errBox);
      return;
    }
    appendHeader(page, [
      { label: 'New diagram', cls: 'pg-btn is-primary', id: 'dgNewDiagramBtn', onClick: newBlankDiagram },
      { label: 'Refresh', cls: 'pg-btn', id: 'dgRefreshBtn', onClick: function () { if (!state.busy && !state.refine.busy) { state.error = ''; loadDiagramsPage(); } } }
    ]);
    var studio = elm('div', 'dg-studio');
    var panel = elm('aside', 'dg-panel');
    panel.id = 'dgPanelSlot';
    var preview = elm('section', 'dg-preview-card');
    preview.id = 'dgPreviewSlot';
    studio.appendChild(panel);
    studio.appendChild(preview);
    page.appendChild(studio);
    var saved = elm('div', '');
    saved.id = 'dgSavedSlot';
    page.appendChild(saved);
    renderPanelSlot();
    renderPreviewSlot();
    renderSavedSlot();
  }

  function renderPanelSlot() {
    var panel = document.getElementById('dgPanelSlot');
    if (!panel) return;
    panel.textContent = '';
    var busy = state.busy || state.refine.busy;
    panel.appendChild(elm('span', 'dg-kicker', 'Create'));
    panel.appendChild(elm('h2', '', 'Describe your idea'));
    panel.appendChild(elm('p', 'dg-panel-sub', 'Start with a sentence, a saved note or a source. Zivo turns it into a clear visual you can explore.'));

    var tabs = elm('div', 'dg-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'What are you starting from?');
    [['prompt', 'Describe'], ['note', 'Note'], ['document', 'Source']].forEach(function (tab) {
      var on = state.draft.tab === tab[0];
      var b = elm('button', 'dg-tab' + (on ? ' is-active' : ''), tab[1]);
      b.type = 'button';
      b.dataset.dgSourceTab = tab[0];
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.addEventListener('click', function () {
        if (state.draft.tab === tab[0]) return;
        state.draft.tab = tab[0];
        renderPanelSlot();
        var focusMap = { prompt: 'dgPromptInput', note: 'dgNoteSelect', document: 'dgDocSelect' };
        var target = document.getElementById(focusMap[tab[0]]);
        if (target) { try { target.focus({ preventScroll: true }); } catch (e) {} }
      });
      tabs.appendChild(b);
    });
    panel.appendChild(tabs);

    if (state.draft.tab === 'note') {
      var noteField = elm('div', 'dg-field');
      noteField.appendChild(elm('label', '', 'Saved note'));
      if (state.notes.length) {
        var sel = document.createElement('select');
        sel.id = 'dgNoteSelect'; sel.className = 'dg-select';
        var opt0 = document.createElement('option'); opt0.value = ''; opt0.textContent = 'Choose a saved note sheet...';
        sel.appendChild(opt0);
        state.notes.forEach(function (n) {
          var o = document.createElement('option');
          o.value = String(n.id);
          var title = safeText((n.content && n.content.title) || n.title || 'Untitled notes');
          o.textContent = title + ' (' + (NOTE_KIND_LABELS[n.kind] || 'Study notes') + ')';
          if (String(state.draft.noteId) === String(n.id)) o.selected = true;
          sel.appendChild(o);
        });
        sel.addEventListener('change', function () { state.draft.noteId = sel.value; });
        noteField.appendChild(sel);
      } else {
        var noNotes = elm('div', 'dg-source-empty');
        noNotes.appendChild(document.createTextNode('No saved notes yet. Create one in Notes studio, then come back.'));
        noNotes.appendChild(document.createElement('br'));
        noNotes.appendChild(mkBtn('Open Notes studio', 'pg-btn is-sm', function () { if (typeof navigatePage === 'function') navigatePage('notes'); }, { id: 'dgOpenNotesBtn' }));
        noteField.appendChild(noNotes);
      }
      noteField.appendChild(elm('p', 'dg-hint', 'Zivo uses the text from the saved note.'));
      panel.appendChild(noteField);
    } else if (state.draft.tab === 'document') {
      var docField = elm('div', 'dg-field');
      docField.appendChild(elm('label', '', 'Source document'));
      if (state.docs.length) {
        var dsel = document.createElement('select');
        dsel.id = 'dgDocSelect'; dsel.className = 'dg-select';
        var dopt0 = document.createElement('option'); dopt0.value = ''; dopt0.textContent = 'Choose a source document...';
        dsel.appendChild(dopt0);
        state.docs.forEach(function (d) {
          var o = document.createElement('option');
          o.value = String(d.id);
          o.textContent = (d.filename || 'Document') + ' (' + Number(d.chars || 0).toLocaleString() + ' chars)';
          if (String(state.draft.docId) === String(d.id)) o.selected = true;
          dsel.appendChild(o);
        });
        dsel.addEventListener('change', function () { state.draft.docId = dsel.value; });
        docField.appendChild(dsel);
      } else {
        var noDocs = elm('div', 'dg-source-empty');
        noDocs.appendChild(document.createTextNode('No sources on your shelf yet. Add a PDF, text file or web page first.'));
        noDocs.appendChild(document.createElement('br'));
        noDocs.appendChild(mkBtn('Open Sources', 'pg-btn is-sm', function () { if (typeof navigatePage === 'function') navigatePage('sources'); }, { id: 'dgOpenSourcesBtn' }));
        docField.appendChild(noDocs);
      }
      docField.appendChild(elm('p', 'dg-hint', 'Zivo uses the text already on your shelf. Your file stays where it is.'));
      panel.appendChild(docField);
    }

    if (state.draft.tab === 'note' || state.draft.tab === 'document') {
      var focusField = elm('div', 'dg-field');
      focusField.appendChild(elm('label', '', 'Focus (optional)'));
      var focusInput = document.createElement('input');
      focusInput.type = 'text'; focusInput.id = 'dgFocusInput'; focusInput.className = 'dg-input';
      focusInput.maxLength = 300; focusInput.placeholder = 'e.g. main flow, key components, one failure branch';
      focusInput.value = state.draft.focus || '';
      focusInput.autocomplete = 'off'; focusInput.spellcheck = false;
      focusInput.setAttribute('aria-label', 'Optional focus for the diagram');
      focusInput.addEventListener('input', function () { state.draft.focus = focusInput.value; });
      focusInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); if (!state.busy && !state.refine.busy) generateNow(); }
      });
      focusField.appendChild(focusInput);
      focusField.appendChild(elm('p', 'dg-hint', 'Optional. Focus on one part of a longer source.'));
      panel.appendChild(focusField);
    }

    var promptField = elm('div', 'dg-field');
    var promptLabel = state.draft.tab === 'prompt' ? 'What should it show?' : 'Optional focus or question';
    promptField.appendChild(elm('label', '', promptLabel));
    var ta = document.createElement('textarea');
    ta.id = 'dgPromptInput'; ta.className = 'dg-textarea' + (state.draft.tab === 'prompt' ? '' : ' is-compact');
    ta.rows = state.draft.tab === 'prompt' ? 5 : 3;
    ta.placeholder = state.draft.tab === 'prompt'
      ? 'Try: the water cycle, how a bill becomes law, or how HTTPS keeps a login secure.'
      : 'Optional: what should the visual emphasize?';
    ta.value = state.draft.prompt || '';
    ta.spellcheck = false;
    ta.addEventListener('input', function () { state.draft.prompt = ta.value; });
    ta.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); if (!state.busy && !state.refine.busy) generateNow(); }
    });
    promptField.appendChild(ta);
    promptField.appendChild(elm('p', 'dg-hint', state.draft.tab === 'prompt'
      ? 'One clear idea works best. Cmd/Ctrl + Enter creates it.'
      : 'Leave blank and Zivo chooses the main structure. Cmd/Ctrl + Enter creates it.'));
    panel.appendChild(promptField);

    var typeGroup = document.createElement('details');
    typeGroup.className = 'dg-group dg-option-fold';
    var typeHead = document.createElement('summary');
    typeHead.className = 'dg-fold-head';
    typeHead.appendChild(elm('span', 'dg-group-title', 'Structure'));
    typeHead.appendChild(elm('span', 'dg-fold-value', typeInfo(state.options.type).label));
    typeGroup.appendChild(typeHead);
    var typeBody = elm('div', 'dg-fold-body');
    var tgrid = elm('div', 'dg-type-grid');
    tgrid.setAttribute('role', 'group'); tgrid.setAttribute('aria-label', 'Diagram type');
    TYPES.forEach(function (t) {
      var on = state.options.type === t[0];
      var b = elm('button', 'dg-type-btn' + (on ? ' is-active' : ''));
      b.type = 'button'; b.dataset.dgType = t[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.setAttribute('aria-label', t[1] + ': ' + t[2]);
      b.title = t[2];
      if (busy) b.disabled = true;
      b.appendChild(elm('b', '', t[1]));
      b.addEventListener('click', function () {
        if (busy || state.options.type === t[0]) return;
        state.options.type = t[0];
        var grid = b.parentNode;
        if (grid) grid.querySelectorAll('.dg-type-btn').forEach(function (x) {
          var active = x.dataset.dgType === t[0];
          x.classList.toggle('is-active', active);
          x.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        var tv = typeGroup.querySelector('.dg-fold-value'); if (tv) tv.textContent = t[1];
        typeGroup.open = false;
      });
      tgrid.appendChild(b);
    });
    typeBody.appendChild(tgrid);
    typeGroup.appendChild(typeBody);
    panel.appendChild(typeGroup);

    var presetGroup = document.createElement('details');
    presetGroup.className = 'dg-group dg-option-fold';
    var presetHead = document.createElement('summary');
    presetHead.className = 'dg-fold-head';
    presetHead.appendChild(elm('span', 'dg-group-title', 'Style'));
    presetHead.appendChild(elm('span', 'dg-fold-value', presetInfo(state.options.preset).label));
    presetGroup.appendChild(presetHead);
    var presetBody = elm('div', 'dg-fold-body');
    var pgrid = elm('div', 'dg-preset-grid');
    pgrid.setAttribute('role', 'group'); pgrid.setAttribute('aria-label', 'Visual style');
    PRESETS.forEach(function (p) {
      var on = state.options.preset === p[0];
      var b = elm('button', 'dg-preset-opt' + (on ? ' is-active' : ''));
      b.type = 'button'; b.dataset.dgPreset = p[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.setAttribute('aria-label', p[1] + ' visual style');
      if (busy) b.disabled = true;
      b.appendChild(elm('span', 'dg-swatch sw-' + p[0]));
      b.appendChild(elm('span', 'dg-preset-name', p[1]));
      b.addEventListener('click', function () {
        if (busy || state.options.preset === p[0]) return;
        state.options.preset = p[0];
        var grid = b.parentNode;
        if (grid) grid.querySelectorAll('.dg-preset-opt').forEach(function (x) {
          var active = x.dataset.dgPreset === p[0];
          x.classList.toggle('is-active', active);
          x.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        var note = document.getElementById('dgCartoonNote');
        if (note) note.hidden = p[0] !== 'cartoon';
        var sv = presetGroup.querySelector('.dg-fold-value'); if (sv) sv.textContent = p[1];
        var genBtn = document.getElementById('dgGenerateBtn');
        if (genBtn && !state.busy) {
          var genSpan = genBtn.querySelector('span');
          if (genSpan) genSpan.textContent = p[0] === 'cartoon' ? 'Create cartoon' : 'Create diagram';
          genBtn.title = p[0] === 'cartoon' ? 'Create a friendly cartoon explainer with Zivo' : 'Create an interactive diagram with Zivo';
        }
        if (!state.current) renderPreviewSlot();
        presetGroup.open = false;
      });
      pgrid.appendChild(b);
    });
    presetBody.appendChild(pgrid);
    var cartoonNote = elm('p', 'dg-cartoon-note', 'Cartoon draws a warm, kid-friendly illustrated scene with short labels instead of an interactive chart.');
    cartoonNote.id = 'dgCartoonNote';
    cartoonNote.hidden = state.options.preset !== 'cartoon';
    presetBody.appendChild(cartoonNote);
    presetGroup.appendChild(presetBody);
    panel.appendChild(presetGroup);

    var genRow = elm('div', 'dg-gen-row');
    var cartoonMode = state.options.preset === 'cartoon';
    var genLabel = state.busy ? (cartoonMode ? 'Creating cartoon...' : 'Creating diagram...') : (cartoonMode ? 'Create cartoon' : 'Create diagram');
    genRow.appendChild(mkBtn(genLabel, 'pg-btn is-primary dg-gen-btn', function () { if (!state.busy && !state.refine.busy) generateNow(); }, {
      id: 'dgGenerateBtn', disabled: state.busy || state.refine.busy, title: cartoonMode ? 'Create a friendly cartoon explainer with Zivo' : 'Create an interactive diagram with Zivo'
    }));
    if (state.jobId) {
      genRow.appendChild(mkBtn(state.jobCancelBusy ? 'Cancelling...' : 'Cancel', 'pg-btn is-sm', cancelDiagramStudioJob, {
        id: 'dgCancelJobBtn', disabled: state.jobCancelBusy, title: 'Cancel this visual'
      }));
    }
    panel.appendChild(genRow);

    var status = elm('p', 'dg-status' + (state.statusErr ? ' is-error' : ''), state.status || 'Describe one idea, or choose a note or source.');
    status.id = 'dgStatus'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    panel.appendChild(status);

    var refineGroup = elm('div', 'dg-group dg-refine-group');
    refineGroup.hidden = !state.current;
    var refineHead = elm('div', 'dg-group-head');
    refineHead.appendChild(elm('span', 'dg-group-title', 'Refine'));
    refineGroup.appendChild(refineHead);
    var refineRow = elm('div', 'dg-refine-row');
    var refineInput = document.createElement('input');
    refineInput.type = 'text'; refineInput.id = 'dgRefineInput'; refineInput.className = 'dg-input';
    refineInput.placeholder = state.current
      ? (isCartoonDiagram(state.current) ? 'e.g. Add a smiling sun and make the labels shorter' : 'e.g. Add a cache between the API and database')
      : 'Open or generate a diagram to refine it';
    refineInput.value = state.refine.text || '';
    refineInput.autocomplete = 'off'; refineInput.spellcheck = false;
    refineInput.disabled = !state.current || busy;
    refineInput.addEventListener('input', function () { state.refine.text = refineInput.value; });
    refineInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); if (state.current && !busy) refineNow(); }
    });
    refineRow.appendChild(refineInput);
    refineRow.appendChild(mkBtn(state.refine.busy ? 'Refining...' : 'Refine', 'pg-btn', function () { if (!state.refine.busy) refineNow(); }, {
      id: 'dgRefineBtn', disabled: !state.current || busy, title: 'Ask Zivo to update this visual'
    }));
    refineGroup.appendChild(refineRow);
    refineGroup.appendChild(elm('p', 'dg-refine-hint', state.current
      ? 'Describe a change and Zivo updates this visual in place.'
      : 'Create or open a diagram to refine it.'));
    panel.appendChild(refineGroup);
  }

  function emptyCanvasEl() {
    var empty = elm('div', 'dg-empty-canvas');
    empty.id = 'dgEmptyState';
    var cartoonPick = state.options.preset === 'cartoon';
    var art = elm('div', 'dg-empty-art');
    art.innerHTML = '<svg class="dg-empty-art" viewBox="0 0 360 140" role="img" aria-label="Diagram and cartoon preview">'
      + '<rect class="ea-soft" x="18" y="24" width="134" height="94" rx="20"/>'
      + '<rect class="ea-box" x="30" y="36" width="110" height="70" rx="14"/>'
      + '<rect class="ea-accent" x="42" y="54" width="36" height="20" rx="6"/>'
      + '<rect class="ea-accent" x="92" y="54" width="36" height="20" rx="6"/>'
      + '<rect class="ea-accent" x="67" y="82" width="36" height="20" rx="6"/>'
      + '<path class="ea-line" d="M78 64h14M60 74l12 8M111 74l-12 8"/>'
      + '<rect class="ea-box" x="186" y="16" width="156" height="106" rx="20"/>'
      + '<circle class="ea-sun" cx="216" cy="46" r="11"/>'
      + '<path class="ea-line" d="M216 27v-5M197 46h-5M235 46h5M202 32l-4-4M230 32l4-4"/>'
      + '<path class="ea-cloud" d="M236 64c1-7 7-12 14-12 4-7 12-10 20-8 6-7 17-6 21 1 8 0 14 6 15 13 5 1 8 5 8 10v5h-77c-1-4-1-7-1-9z"/>'
      + '<path class="ea-drop" d="M308 86c0 0-11 15-11 21 0 7 5 12 11 12s11-5 11-12c0-6-11-21-11-21z"/>'
      + '<circle class="ea-dot" cx="304" cy="105" r="1.8"/><circle class="ea-dot" cx="312" cy="105" r="1.8"/>'
      + '<path class="ea-line" d="M305 112q3 3 6 0"/>'
      + '</svg>';
    empty.appendChild(art);
    empty.appendChild(elm('b', '', cartoonPick ? 'Your cartoon explainer will appear here' : 'Your diagram will appear here'));
    empty.appendChild(elm('p', '', cartoonPick
      ? 'Describe one idea for a young learner. Zivo draws a friendly illustrated scene with big, simple labels.'
      : 'Describe one idea, pick a structure and style, then create it. You can refine the visual or bring it to Zivo to study.'));
    var chips = elm('div', 'dg-empty-chips');
    (cartoonPick ? ['Friendly characters', 'Short labels', 'Light and dark themes'] : ['Interactive diagrams', 'Cartoon explainers', 'Light and dark themes']).forEach(function (t) { chips.appendChild(elm('span', 'dg-chip', t)); });
    empty.appendChild(chips);
    return empty;
  }

  function renderPreviewSlot() {
    var card = document.getElementById('dgPreviewSlot');
    if (!card) return;
    var activeId = (document.activeElement && card.contains(document.activeElement) && document.activeElement.id) ? document.activeElement.id : '';
    card.textContent = '';
    state.frameLoaded = false;
    var studio = document.querySelector('.dg-studio');
    if (studio) studio.classList.toggle('has-current', !!state.current);
    var head = elm('div', 'dg-preview-head');
    var txtWrap = elm('div', '');
    var cartoonContext = state.current ? isCartoonDiagram(state.current) : state.options.preset === 'cartoon';
    txtWrap.appendChild(elm('span', 'dg-kicker', cartoonContext ? 'Cartoon explainer' : 'Interactive diagram'));
    var titleEl = elm('p', 'dg-preview-title', state.current ? diagramTitle(state.current) : 'Start a new visual');
    titleEl.id = 'dgPreviewTitle';
    txtWrap.appendChild(titleEl);
    head.appendChild(txtWrap);
    var badge = elm('span', 'dg-save-state', state.studyBusy ? 'Preparing...' : (state.current ? 'Saved' : 'Ready'));
    badge.id = 'dgSaveState';
    badge.setAttribute('aria-live', 'polite');
    head.appendChild(badge);
    card.appendChild(head);

    var toolbar = elm('div', 'dg-toolbar');
    var has = !!state.current;
    var blocked = state.busy || state.refine.busy;
    var fileTools = elm('div', 'dg-toolbar-group');
    fileTools.appendChild(mkBtn('Open', 'pg-btn is-sm', openFullView, { id: 'dgOpenFullBtn', disabled: !has || blocked, title: 'Open this visual in a new tab' }));
    fileTools.appendChild(mkBtn('Save page', 'pg-btn is-sm', exportHtml, { id: 'dgDownloadHtmlBtn', disabled: !has || blocked, title: 'Save this diagram as a standalone HTML page' }));
    fileTools.appendChild(mkBtn('Save data', 'pg-btn is-sm', exportJson, { id: 'dgDownloadJsonBtn', disabled: !has || blocked, title: 'Save the diagram specification as JSON' }));
    toolbar.appendChild(fileTools);
    toolbar.appendChild(elm('span', 'dg-toolbar-spacer'));
    var learnTools = elm('div', 'dg-toolbar-group dg-toolbar-learn');
    learnTools.appendChild(mkBtn(state.studyBusy === 'explain' ? 'Sending...' : 'Ask Zivo', 'pg-btn is-sm dg-ask-btn', function () { handoffToTutor('explain'); }, {
      id: 'dgExplainBtn', disabled: !has || blocked || !!state.studyBusy, title: 'Ask Zivo to explain this diagram step by step'
    }));
    learnTools.appendChild(mkBtn(state.studyBusy === 'quiz' ? 'Sending...' : 'Quiz me', 'pg-btn is-sm', function () { handoffToTutor('quiz'); }, {
      id: 'dgQuizBtn', disabled: !has || blocked || !!state.studyBusy, title: 'Ask Zivo to quiz you on this diagram'
    }));
    toolbar.appendChild(learnTools);
    card.appendChild(toolbar);

    var stage = elm('div', 'dg-stage');
    stage.id = 'dgStage';
    if (state.current) {
      var wrap = elm('div', 'dg-frame-wrap');
      wrap.id = 'dgFrameWrap';
      var iframe = document.createElement('iframe');
      iframe.className = 'dg-frame';
      iframe.id = 'dgFrame';
      iframe.title = diagramTitle(state.current) + (isCartoonDiagram(state.current) ? ' cartoon explainer' : ' interactive diagram');
      iframe.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-downloads allow-popups allow-popups-to-escape-sandbox allow-presentation');
      iframe.setAttribute('allowfullscreen', '');
      iframe.setAttribute('referrerpolicy', 'no-referrer');
      iframe.setAttribute('src', frameUrl(state.current.id));
      iframe.addEventListener('load', function () {
        state.frameLoaded = true;
        var loader = document.getElementById('dgFrameLoading');
        if (loader) loader.hidden = true;
      });
      wrap.appendChild(iframe);
      var loader = elm('div', 'dg-frame-loading');
      loader.id = 'dgFrameLoading';
      loader.appendChild(elm('span', 'dg-load-dot'));
      loader.appendChild(document.createTextNode(isCartoonDiagram(state.current) ? 'Opening your cartoon...' : 'Opening your diagram...'));
      wrap.appendChild(loader);
      stage.appendChild(wrap);
    } else if (blocked) {
      var loading = elm('div', 'dg-empty-canvas dg-loading-canvas');
      loading.id = 'dgLoadingCanvas';
      loading.setAttribute('role', 'status');
      loading.appendChild(elm('span', 'dg-load-dot'));
      loading.appendChild(elm('b', '', state.refine.busy ? 'Refining your diagram...' : (state.options.preset === 'cartoon' ? 'Building your cartoon...' : 'Building your diagram...')));
      loading.appendChild(elm('p', '', state.status || 'Zivo is creating a clear visual from your request.'));
      stage.appendChild(loading);
    } else {
      stage.appendChild(emptyCanvasEl());
    }
    card.appendChild(stage);

    var foot = elm('div', 'dg-preview-foot');
    if (state.current) {
      var d = state.current;
      var tinfo = typeInfo(d.diagram_type);
      var pinfo = presetInfo(d.preset);
      foot.appendChild(elm('span', 'dg-chip', tinfo.label));
      foot.appendChild(elm('span', 'dg-chip', pinfo.label));
      if (d.source_label) foot.appendChild(elm('span', 'dg-chip', 'Source: ' + String(d.source_label).slice(0, 48)));
      if (d.updated_at) foot.appendChild(elm('span', '', 'Updated ' + timeLabel(d.updated_at)));
      foot.appendChild(elm('span', 'dg-powered', 'Made with Zivo'));
    } else {
      foot.appendChild(elm('span', 'dg-chip', 'Interactive diagrams'));
      foot.appendChild(elm('span', 'dg-chip', 'Cartoon explainers'));
      foot.appendChild(elm('span', 'dg-chip', 'Saved to your workspace'));
      foot.appendChild(elm('span', 'dg-powered', 'Made with Zivo'));
    }
    card.appendChild(foot);
    if (activeId) {
      var again = document.getElementById(activeId);
      if (again) { try { again.focus({ preventScroll: true }); } catch (e) {} }
    }
    syncPreviewToolbar();
  }

  function renderSavedSlot() {
    var slot = document.getElementById('dgSavedSlot');
    if (!slot) return;
    slot.textContent = '';
    var sec = elm('section', 'dg-saved');
    var head = elm('div', 'dg-saved-head');
    var left = elm('div', '');
    left.appendChild(elm('span', 'dg-kicker', 'Library'));
    left.appendChild(elm('h2', '', 'Saved diagrams'));
    head.appendChild(left);
    head.appendChild(elm('span', 'dg-saved-count', state.diagrams.length + (state.diagrams.length === 1 ? ' diagram' : ' diagrams')));
    sec.appendChild(head);
    if (!state.diagrams.length) {
      sec.appendChild(elm('div', 'dg-saved-empty', 'Nothing saved yet. Diagrams and cartoon explainers you create will appear here.'));
      slot.appendChild(sec);
      return;
    }
    var grid = elm('div', 'dg-saved-grid');
    state.diagrams.forEach(function (d) {
      var card = elm('article', 'dg-card' + (state.current && state.current.id === d.id ? ' is-current' : ''));
      card.dataset.diagramId = String(d.id);
      var top = elm('div', 'dg-card-top');
      top.appendChild(elm('span', 'dg-chip', typeInfo(d.diagram_type).label));
      top.appendChild(elm('span', 'dg-chip', presetInfo(d.preset).label));
      card.appendChild(top);
      card.appendChild(elm('h3', 'dg-card-title', diagramTitle(d)));
      var metaBits = [];
      if (d.source_kind === 'note') metaBits.push('From note sheet');
      else if (d.source_kind === 'document') metaBits.push('From source shelf');
      else metaBits.push('From prompt');
      if (d.source_label) metaBits.push(String(d.source_label).slice(0, 36));
      if (d.updated_at) metaBits.push(timeLabel(d.updated_at));
      card.appendChild(elm('p', 'dg-card-meta', metaBits.join(' · ')));
      var actions = elm('div', 'dg-card-actions');
      actions.appendChild(mkBtn('Open', 'pg-btn is-sm is-primary', function () { openDiagramById(d.id); }, { id: 'dgOpenDiagram' + String(d.id), ariaLabel: 'Open diagram ' + diagramTitle(d) }));
      var del = mkBtn('Delete', 'pg-btn is-sm', function (e) { deleteDiagramById(d, e.currentTarget); }, { ariaLabel: 'Delete diagram ' + diagramTitle(d) });
      del.dataset.dgDeleteDiagram = String(d.id);
      actions.appendChild(del);
      card.appendChild(actions);
      grid.appendChild(card);
    });
    sec.appendChild(grid);
    slot.appendChild(sec);
  }

  /* ── Theme sync and lifecycle ───────────────────────────────────────── */
  function syncFrameTheme() {
    var frame = document.getElementById('dgFrame');
    if (!frame || !state.current) return;
    var url = frameUrl(state.current.id);
    if (frame.getAttribute('src') === url) return;
    var loader = document.getElementById('dgFrameLoading');
    if (loader) loader.hidden = false;
    state.frameLoaded = false;
    frame.setAttribute('src', url);
  }
  function ensureThemeObserver() {
    if (state.themeObserver || typeof MutationObserver === 'undefined') return;
    state.themeObserver = new MutationObserver(function () {
      if (document.body && document.body.dataset.page === 'diagrams') syncFrameTheme();
    });
    state.themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
  ensureThemeObserver();

  window.ZivoDiagrams = {
    load: loadDiagramsPage,
    generate: generateNow,
    refine: refineNow,
    cancel: cancelDiagramStudioJob,
    open: openDiagramById,
    newDiagram: newBlankDiagram,
    exportHtml: exportHtml,
    exportJson: exportJson,
    openFull: openFullView,
    handoff: handoffToTutor,
    state: function () {
      return {
        loaded: state.loaded, loading: state.loading, error: state.error,
        busy: state.busy, busyKind: state.busyKind, status: state.status, statusErr: state.statusErr, jobId: state.jobId,
        options: Object.assign({}, state.options),
        sourceTab: state.draft.tab,
        source: Object.assign({}, state.draft),
        refineText: state.refine.text, refineBusy: state.refine.busy,
        studyBusy: state.studyBusy,
        frameLoaded: state.frameLoaded,
        frameSrc: (document.getElementById('dgFrame') || {}).getAttribute ? (document.getElementById('dgFrame') || {}).getAttribute('src') : '',
        notes: state.notes.map(function (n) { return { id: n.id, title: safeText((n.content && n.content.title) || n.title || 'Untitled notes') }; }),
        docs: state.docs.slice(),
        diagrams: state.diagrams.map(function (d) {
          return { id: d.id, title: diagramTitle(d), diagram_type: d.diagram_type, preset: d.preset, source_kind: d.source_kind, source_label: d.source_label, updated_at: d.updated_at };
        }),
        current: state.current ? {
          id: state.current.id, title: diagramTitle(state.current), diagram_type: state.current.diagram_type,
          preset: state.current.preset, source_kind: state.current.source_kind,
          source_label: state.current.source_label, prompt: state.current.prompt, updated_at: state.current.updated_at,
          nodes: (function () {
            var spec = state.current.spec || {};
            var out = {};
            ['components', 'nodes', 'participants', 'flows', 'connections', 'messages', 'edges', 'transitions', 'states', 'entities', 'types', 'events', 'spans', 'relationships'].forEach(function (k) {
              if (Array.isArray(spec[k])) out[k] = spec[k].length;
            });
            return out;
          })()
        } : null
      };
    }
  };

  window.addEventListener('zivo-i18n-changed', function () {
    if (document.body && document.body.dataset.page === 'diagrams') { renderPanelSlot(); renderSavedSlot(); }
  });

  if (document.body && document.body.dataset.page === 'diagrams') loadDiagramsPage();
  document.addEventListener('DOMContentLoaded', function () {
    if (document.body && document.body.dataset.page === 'diagrams' && !state.loaded && !state.loading) loadDiagramsPage();
  });
})();
