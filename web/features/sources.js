/* Zivo Sources feature module: Add link, source badges, searchable preview, library search,
   goal sources in the composer and audio upload progress. Attaches to existing globals and DOM. */
(function () {
  'use strict';

  var EXTENDED_ACCEPT = '.pdf,.docx,.pptx,.xlsx,.epub,.txt,.md,.csv,.tsv,.json,.html,.htm,.mp3,.m4a,.wav,.webm,.ogg,image/*';
  var AUDIO_EXT_RE = /\.(mp3|m4a|wav|webm|ogg)$/i;
  var AUDIO_MIME_RE = /^audio\//i;
  var MAX_PREVIEW_MARKS = 200;
  var PAGE_CHARS = 9000;

  var state = {
    linkOpen: false,
    linkBusy: false,
    linkUrl: '',
    linkCollection: '',
    statusText: '',
    statusError: false,
    collectionsCache: null,
    collectionsLoading: false,
    libQuery: '',
    libLoading: false,
    libError: '',
    libGroups: null,
    libSeq: 0,
    libTimer: 0,
    palTerm: '',
    palLoading: false,
    palError: '',
    palGroups: null,
    palSeq: 0,
    palTimer: 0,
    goal: { gid: null, docs: [], loading: false, loaded: false, excluded: {}, seq: 0, promise: null },
    audio: { busy: false, jobId: '', cancelRequested: false, controller: null },
    preview: { docId: null, page: 0, query: '', currentMatch: 0, jump: null }
  };

  function byId(id) { return document.getElementById(id); }

  function mk(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function safeToast(msg) {
    try { if (typeof window.toast === 'function') window.toast(String(msg || '')); } catch (e) {}
  }

  function getDocState() {
    try { return (typeof docState !== 'undefined') ? docState : null; } catch (e) { return null; }
  }

  function getPreviewState() {
    try { return (typeof docPreview !== 'undefined') ? docPreview : null; } catch (e) { return null; }
  }

  function currentGoalGid() {
    try {
      if (typeof currentGoalSpaceId !== 'undefined' && currentGoalSpaceId !== null && currentGoalSpaceId !== undefined && isFinite(Number(currentGoalSpaceId)) && Number(currentGoalSpaceId) > 0) {
        return Number(currentGoalSpaceId);
      }
    } catch (e) {}
    return null;
  }

  function docSource(doc) {
    if (!doc || typeof doc !== 'object') return '';
    var meta = (doc.meta && typeof doc.meta === 'object') ? doc.meta : {};
    var src = String(doc.source || meta.source || meta.kind || '').toLowerCase();
    if (src === 'web' || src === 'lecture' || src === 'audio') return src;
    if (meta.video_id || /youtube\.com|youtu\.be/i.test(String(doc.url || doc.canonical_url || meta.url || ''))) return 'lecture';
    return '';
  }

  function sourceLabel(src) {
    if (src === 'web') return 'Web';
    if (src === 'lecture') return 'Lecture';
    if (src === 'audio') return 'Audio';
    return '';
  }

  function validHttpUrl(value) {
    var url = String(value || '').trim();
    if (!url || !/^https?:\/\//i.test(url)) return '';
    if (/[\s\x00-\x1f\x7f]/.test(url)) return '';
    return url;
  }

  function readJsonResponse(res) {
    return res.json().catch(function () { return {}; }).then(function (data) {
      return { ok: !!res.ok, status: res.status, data: data || {} };
    });
  }

  function injectStyles() {
    if (byId('zs-style')) return;
    var style = document.createElement('style');
    style.id = 'zs-style';
    style.textContent = [
      '.zs-panel{margin:10px 0 2px;padding:12px;border:1px solid var(--line,#e2e4ea);border-radius:12px;background:var(--surface,#fff);display:flex;flex-direction:column;gap:9px}',
      '.zs-row{display:flex;gap:8px;align-items:flex-end;flex-wrap:wrap}',
      '.zs-field{display:flex;flex-direction:column;gap:4px;flex:1 1 240px;min-width:0}',
      '.zs-field.is-narrow{flex:0 1 200px}',
      '.zs-label{font-size:11.5px;font-weight:700;color:var(--ink-soft,#4a5568)}',
      '.zs-input,.zs-select{height:38px;width:100%;min-width:0;border:1px solid var(--line-strong,#d5d6db);border-radius:10px;background:var(--surface-2,#f7f8fa);color:var(--ink,#151b27);padding:0 10px;font:inherit;font-size:13px;outline:none}',
      '.zs-input:focus,.zs-select:focus{border-color:var(--ink,#17181a);box-shadow:0 0 0 3px rgba(15,23,42,.08)}',
      '.zs-actions{display:flex;gap:6px;align-items:center;flex-wrap:wrap}',
      '.zs-hint{margin:0;font-size:11.5px;line-height:1.45;color:#6b7487}',
      '.zs-status-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0}',
      '.zs-status{margin:0;font-size:12px;line-height:1.45;color:#4a5568}',
      '.zs-status.is-error{color:#b42318}',
      '.zs-status.is-ok{color:#166534}',
      '.zs-source-badge{display:inline-flex;align-items:center;height:20px;padding:0 7px;border:1px solid var(--line,#dfe2ea);border-radius:999px;background:var(--surface-3,#f1f3f8);color:#334155;font-size:10.5px;font-weight:800;letter-spacing:.03em;line-height:1;vertical-align:middle}',
      '.zs-preview-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0 0;font-size:12px}',
      '.zs-open-original{color:var(--ink,#17181a);font-weight:700;text-decoration:underline;overflow-wrap:anywhere}',
      '.zs-doc-note{margin:6px 0;padding:8px 10px;border:1px solid #f0c36d;border-radius:10px;background:#fff8e6;color:#6b4e00;font-size:12px;line-height:1.45}',
      '.zs-doc-toolbar{display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin:8px 0}',
      '.zs-doc-search{height:34px;flex:1 1 160px;min-width:0;max-width:260px;border:1px solid var(--line-strong,#d5d6db);border-radius:10px;background:var(--surface-2,#f7f8fa);color:var(--ink,#151b27);padding:0 10px;font:inherit;font-size:12.5px;outline:none}',
      '.zs-doc-search:focus{border-color:var(--ink,#17181a);box-shadow:0 0 0 3px rgba(15,23,42,.08)}',
      '.zs-preview-state{font-size:11.5px;color:#5c6678;white-space:nowrap}',
      'pre.doc-preview-text mark.zs-hit{background:#ffe58a;color:#1b1b1b;border-radius:2px;padding:0 1px}',
      'pre.doc-preview-text mark.zs-hit.zs-hit-current{outline:2px solid var(--ink,#17181a);outline-offset:1px}',
      '.zs-lib-panel{margin:10px 0 2px;padding:10px 12px;border:1px solid var(--line,#e2e4ea);border-radius:12px;background:var(--surface,#fff)}',
      '.zs-lib-group-title{margin:7px 0 4px;font-size:10px;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#7d8799}',
      '.zs-lib-hit{display:flex;flex-direction:column;gap:2px;width:100%;padding:7px 9px;border:1px solid transparent;border-radius:9px;background:transparent;color:inherit;text-align:left;font:inherit;cursor:pointer}',
      '.zs-lib-hit:hover,.zs-lib-hit:focus-visible{border-color:var(--line,#dfe2ea);background:var(--surface-3,#f2f4f8);outline:none}',
      '.zs-lib-hit b{font-size:13px;line-height:1.3;overflow-wrap:anywhere}',
      '.zs-lib-hit small{font-size:11.5px;line-height:1.4;color:#727a8b;overflow-wrap:anywhere}',
      '.zs-lib-empty{margin:2px 0;font-size:12px;color:#6b7487}',
      '.zs-goal-chip .cdc-meta{color:#1d4ed8;font-weight:700}',
      '.zs-goal-chip{border-style:dashed}',
      'html[data-theme="dark"] .zs-panel,html[data-theme="dark"] .zs-lib-panel{background:#141822;border-color:rgba(255,255,255,.12)}',
      'html[data-theme="dark"] .zs-label,html[data-theme="dark"] .zs-status{color:#b8c2d6}',
      'html[data-theme="dark"] .zs-status.is-error{color:#ff9b91}',
      'html[data-theme="dark"] .zs-input,html[data-theme="dark"] .zs-select,html[data-theme="dark"] .zs-doc-search{background:#0f131c;border-color:rgba(255,255,255,.14);color:#e8eef8}',
      'html[data-theme="dark"] .zs-source-badge{background:#1c2433;border-color:rgba(255,255,255,.14);color:#cbd5e6}',
      'html[data-theme="dark"] .zs-doc-note{background:#2a2312;border-color:#6d5a20;color:#f1d58a}',
      'html[data-theme="dark"] .zs-lib-group-title{color:#8d99ae}',
      'html[data-theme="dark"] .zs-lib-hit:hover,html[data-theme="dark"] .zs-lib-hit:focus-visible{background:#1b2230;border-color:rgba(255,255,255,.1)}',
      'html[data-theme="dark"] .zs-lib-hit small,html[data-theme="dark"] .zs-lib-empty,html[data-theme="dark"] .zs-hint{color:#95a1b6}',
      'html[data-theme="dark"] .zs-preview-state{color:#9aa6bb}',
      'html[data-theme="dark"] .zs-goal-chip .cdc-meta{color:#9db8ff}',
      '@media(max-width:640px){.zs-row{flex-direction:column;align-items:stretch}.zs-field,.zs-field.is-narrow{flex:1 1 auto}.zs-doc-search{max-width:none}}'
    ].join('\n');
    document.head.appendChild(style);
  }

  /* ── Status helpers ──────────────────────────────────────────────── */
  function syncStatusDom() {
    var targets = [byId('zsSourceStatus'), byId('zsAddLinkStatus')];
    targets.forEach(function (el) {
      if (!el) return;
      el.textContent = state.statusText || '';
      el.className = 'zs-status' + (state.statusError ? ' is-error' : (state.statusText ? ' is-ok' : ''));
    });
    var cancel = byId('zsAudioCancelBtn');
    if (cancel) cancel.hidden = !state.audio.jobId;
  }

  function setStatus(text, isError) {
    state.statusText = String(text || '');
    state.statusError = !!isError;
    syncStatusDom();
  }

  /* ── Sources page: Add link panel ────────────────────────────────── */
  function getCollections() {
    var ds = getDocState();
    if (ds && Array.isArray(ds.collections) && ds.collections.length) return ds.collections;
    if (Array.isArray(state.collectionsCache)) return state.collectionsCache;
    return [];
  }

  function loadCollectionsIfNeeded() {
    var ds = getDocState();
    if (ds && Array.isArray(ds.collections) && ds.collections.length) return;
    if (state.collectionsLoading || Array.isArray(state.collectionsCache)) return;
    state.collectionsLoading = true;
    if (typeof window.fetch !== 'function') { state.collectionsLoading = false; return; }
    window.fetch('/api/document_collections', { cache: 'no-store', credentials: 'same-origin' })
      .then(readJsonResponse)
      .then(function (res) {
        state.collectionsLoading = false;
        if (res.ok && res.data && res.data.ok && Array.isArray(res.data.collections)) {
          state.collectionsCache = res.data.collections;
          populateCollectionSelect();
        } else if (!Array.isArray(state.collectionsCache)) {
          state.collectionsCache = [];
        }
      })
      .catch(function () {
        state.collectionsLoading = false;
        if (!Array.isArray(state.collectionsCache)) state.collectionsCache = [];
      });
  }

  function populateCollectionSelect() {
    var sel = byId('zsAddLinkCollection');
    if (!sel) return;
    var cols = getCollections();
    var current = String(state.linkCollection || '');
    sel.textContent = '';
    var none = document.createElement('option');
    none.value = ''; none.textContent = 'No collection';
    sel.appendChild(none);
    var found = false;
    cols.forEach(function (c) {
      if (!c || c.id === undefined) return;
      var o = document.createElement('option');
      o.value = String(c.id);
      o.textContent = String(c.name || 'Collection');
      if (o.value === current) { o.selected = true; found = true; }
      sel.appendChild(o);
    });
    if (current && !found) state.linkCollection = '';
    sel.value = state.linkCollection ? String(state.linkCollection) : '';
  }

  function setLinkPanelOpen(open) {
    state.linkOpen = !!open;
    var panel = byId('zsAddLinkPanel');
    if (panel) panel.hidden = !state.linkOpen;
    var btn = byId('zsAddLinkBtn');
    if (btn) btn.setAttribute('aria-expanded', state.linkOpen ? 'true' : 'false');
    if (state.linkOpen) {
      populateCollectionSelect();
      var input = byId('zsAddLinkUrl');
      if (input) { try { input.focus({ preventScroll: true }); } catch (e) { try { input.focus(); } catch (err) {} } }
    }
  }

  function updateLinkControls() {
    var submit = byId('zsAddLinkSubmit');
    if (submit) { submit.disabled = !!state.linkBusy; submit.textContent = state.linkBusy ? 'Adding...' : 'Add link'; }
    var input = byId('zsAddLinkUrl');
    if (input && input.value !== state.linkUrl && document.activeElement !== input) input.value = state.linkUrl;
  }

  function submitLink() {
    if (state.linkBusy) return;
    var inputEl = byId('zsAddLinkUrl');
    var url = String((inputEl && inputEl.value) || state.linkUrl || '').trim();
    var colEl = byId('zsAddLinkCollection');
    var colVal = colEl ? String(colEl.value || '') : String(state.linkCollection || '');
    state.linkCollection = colVal;
    if (!url) {
      setStatus('Paste a link first.', true);
      var input = byId('zsAddLinkUrl');
      if (input) { try { input.focus(); } catch (e) {} }
      return;
    }
    var payload = { url: url };
    if (colVal && /^\d+$/.test(colVal)) payload.collection_id = Number(colVal);
    state.linkBusy = true;
    updateLinkControls();
    setStatus('Reading that link...', false);
    window.ZivoEta.documentsFromUrlAsync(payload).then(function (res) {
      var d = res.data || {};
      if (!res.ok || !d.ok) {
        var msg = String(d.error || '');
        if (res.status === 429) {
          var wait = Number(d.retry_after || 0);
          msg = wait > 0 ? ('Too many link imports. Try again in ' + Math.ceil(wait) + ' seconds.') : (msg || 'Too many link imports. Try again later.');
        } else if (res.status === 422) {
          msg = msg || 'No readable text was found at that link.';
        } else if (res.status === 502 || res.status === 503) {
          msg = msg || 'That site could not be reached right now.';
        } else if (!msg) {
          msg = 'Could not add that link.';
        }
        var err = new Error(msg);
        err.status = res.status;
        throw err;
      }
      var doc = d.document || {};
      var title = String(doc.filename || 'source');
      state.linkUrl = '';
      state.linkBusy = false;
      state.linkOpen = false;
      updateLinkControls();
      setStatus((d.deduped ? ('Already on your shelf: ' + title) : ('Added ' + title)) + '.', false);
      safeToast(d.deduped ? 'Already on your shelf' : 'Source added');
      if (typeof window.loadSourcesPage === 'function') window.loadSourcesPage();
      else if (typeof window.renderSourcesPage === 'function') window.renderSourcesPage();
    }).catch(function (err) {
      state.linkBusy = false;
      updateLinkControls();
      setStatus((err && err.message) ? err.message : 'Could not add that link.', true);
    });
  }

  function buildLinkPanel() {
    var panel = mk('div', 'zs-panel');
    panel.id = 'zsAddLinkPanel';
    panel.hidden = !state.linkOpen;
    panel.setAttribute('aria-label', 'Add a link source');
    var row = mk('div', 'zs-row');

    var urlField = mk('div', 'zs-field');
    var urlLabel = mk('label', 'zs-label', 'Link or YouTube URL');
    urlLabel.setAttribute('for', 'zsAddLinkUrl');
    var urlInput = document.createElement('input');
    urlInput.type = 'url'; urlInput.id = 'zsAddLinkUrl'; urlInput.className = 'zs-input';
    urlInput.placeholder = 'https://example.com/article or https://youtu.be/...';
    urlInput.value = state.linkUrl || '';
    urlInput.autocomplete = 'off'; urlInput.spellcheck = false;
    urlInput.setAttribute('aria-label', 'Link or YouTube URL');
    urlInput.addEventListener('input', function () { state.linkUrl = urlInput.value; });
    urlInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); submitLink(); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setLinkPanelOpen(false); }
    });
    urlField.appendChild(urlLabel); urlField.appendChild(urlInput);

    var colField = mk('div', 'zs-field is-narrow');
    var colLabel = mk('label', 'zs-label', 'Collection (optional)');
    colLabel.setAttribute('for', 'zsAddLinkCollection');
    var select = document.createElement('select');
    select.id = 'zsAddLinkCollection'; select.className = 'zs-select';
    select.setAttribute('aria-label', 'Collection (optional)');
    select.addEventListener('change', function () { state.linkCollection = select.value || ''; });
    colField.appendChild(colLabel); colField.appendChild(select);

    row.appendChild(urlField); row.appendChild(colField);
    panel.appendChild(row);

    var actions = mk('div', 'zs-actions');
    var addBtn = document.createElement('button');
    addBtn.type = 'button'; addBtn.id = 'zsAddLinkSubmit'; addBtn.className = 'pg-btn is-sm is-primary';
    addBtn.textContent = state.linkBusy ? 'Adding...' : 'Add link';
    addBtn.disabled = !!state.linkBusy;
    addBtn.addEventListener('click', submitLink);
    var cancelBtn = document.createElement('button');
    cancelBtn.type = 'button'; cancelBtn.id = 'zsAddLinkCancel'; cancelBtn.className = 'pg-btn is-sm';
    cancelBtn.textContent = 'Cancel';
    cancelBtn.addEventListener('click', function () { setLinkPanelOpen(false); });
    actions.appendChild(addBtn); actions.appendChild(cancelBtn);
    panel.appendChild(actions);

    var hint = mk('p', 'zs-hint', 'Zivo reads the page text or YouTube captions and saves a searchable source. Links are limited to public web pages and 20 imports per hour.');
    panel.appendChild(hint);
    var status = mk('p', 'zs-status', state.statusText || '');
    status.id = 'zsAddLinkStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    panel.appendChild(status);

    populateCollectionSelect();
    return panel;
  }

  function statusRow() {
    var row = mk('div', 'zs-status-row');
    var status = mk('span', 'zs-status', state.statusText || '');
    status.id = 'zsSourceStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    var cancel = document.createElement('button');
    cancel.type = 'button'; cancel.id = 'zsAudioCancelBtn'; cancel.className = 'pg-btn is-sm';
    cancel.textContent = 'Cancel transcription';
    cancel.hidden = !state.audio.jobId;
    cancel.addEventListener('click', cancelAudioJob);
    row.appendChild(status); row.appendChild(cancel);
    return row;
  }

  function makeAddLinkActionButton(extraCls) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'pg-btn is-sm' + (extraCls ? (' ' + extraCls) : '');
    b.textContent = 'Add link';
    b.dataset.zsAddLink = '1';
    b.addEventListener('click', function () { setLinkPanelOpen(true); });
    return b;
  }

  function enhanceSourcesPage() {
    var host = byId('pageSources');
    if (!host || !document.body || document.body.dataset.page !== 'sources') return;
    var head = host.querySelector('.page-head');
    if (head) {
      var actions = head.querySelector('.page-actions');
      if (actions && !byId('zsAddLinkBtn')) {
        var btn = document.createElement('button');
        btn.type = 'button'; btn.id = 'zsAddLinkBtn'; btn.className = 'pg-btn';
        btn.textContent = 'Add link';
        btn.setAttribute('aria-label', 'Add link source');
        btn.setAttribute('aria-expanded', state.linkOpen ? 'true' : 'false');
        btn.addEventListener('click', function () { setLinkPanelOpen(!state.linkOpen); });
        actions.insertBefore(btn, actions.firstChild);
      }
      var anchor = head.nextSibling;
      if (!byId('zsSourceStatus')) {
        var row = statusRow();
        host.insertBefore(row, anchor);
      }
      if (!byId('zsAddLinkPanel')) {
        var statusRowEl = host.querySelector('.zs-status-row');
        var panelRef = (statusRowEl && statusRowEl.parentNode === host) ? statusRowEl.nextSibling : anchor;
        if (panelRef && panelRef.parentNode !== host) panelRef = anchor;
        host.insertBefore(buildLinkPanel(), panelRef || null);
      }
    }
    var stateRows = host.querySelectorAll('.pg-error .page-actions, .pg-empty .page-actions');
    Array.prototype.forEach.call(stateRows, function (row) {
      if (!row.querySelector('[data-zs-add-link]')) row.appendChild(makeAddLinkActionButton(''));
    });

    var fileInput = byId('srcFileInput');
    if (fileInput) {
      try { fileInput.setAttribute('accept', EXTENDED_ACCEPT); } catch (e) {}
    }

    // Source badges on cards.
    var ds = getDocState();
    var docs = (ds && Array.isArray(ds.docs)) ? ds.docs : [];
    var byDocId = {};
    docs.forEach(function (d) { if (d && d.id !== undefined) byDocId[String(d.id)] = d; });
    var cards = host.querySelectorAll('.src-card[data-doc-id]');
    Array.prototype.forEach.call(cards, function (card) {
      var doc = byDocId[String(card.dataset.docId || '')];
      var src = docSource(doc);
      if (!src) return;
      var tags = card.querySelector('.src-tags');
      if (tags && !tags.querySelector('.zs-source-badge')) tags.insertBefore(mk('span', 'zs-source-badge zs-src-' + src, sourceLabel(src)), tags.firstChild);
    });

    // Library search panel near the search box.
    ensureLibraryPanel(host);
    var search = byId('srcSearch');
    if (search) {
      search.addEventListener('input', function () { scheduleLibrarySearch(search.value); });
      if (String(search.value || '').trim().length >= 2 && state.libQuery !== String(search.value || '').trim() && !state.libTimer) {
        scheduleLibrarySearch(search.value);
      }
    }
    renderLibraryPanel();
    loadCollectionsIfNeeded();
    populateCollectionSelect();
    syncStatusDom();
  }

  /* ── Sources page: library search ────────────────────────────────── */
  function ensureLibraryPanel(host) {
    if (byId('zsLibPanel')) return;
    var toolbar = host.querySelector('.src-toolbar');
    var panel = mk('div', 'zs-lib-panel');
    panel.id = 'zsLibPanel';
    panel.hidden = true;
    panel.setAttribute('aria-label', 'Library search results');
    if (toolbar && toolbar.parentNode) toolbar.parentNode.insertBefore(panel, toolbar.nextSibling);
    else {
      var head = host.querySelector('.page-head');
      if (head) host.insertBefore(panel, head.nextSibling);
      else host.appendChild(panel);
    }
  }

  function scheduleLibrarySearch(raw) {
    var term = String(raw || '').trim();
    if (state.libTimer) { clearTimeout(state.libTimer); state.libTimer = 0; }
    if (term.length < 2) {
      state.libSeq++;
      state.libQuery = '';
      state.libLoading = false;
      state.libError = '';
      state.libGroups = null;
      renderLibraryPanel();
      return;
    }
    if (term === state.libQuery && (state.libLoading || state.libGroups || state.libError)) {
      renderLibraryPanel();
      return;
    }
    state.libQuery = term;
    state.libLoading = true;
    state.libError = '';
    state.libGroups = null;
    renderLibraryPanel();
    var seq = ++state.libSeq;
    state.libTimer = setTimeout(function () {
      state.libTimer = 0;
      runLibrarySearch(term, seq, false);
    }, 260);
  }

  function runLibrarySearch(term, seq, palette) {
    if (typeof window.fetch !== 'function') return;
    window.fetch('/api/library/search?q=' + encodeURIComponent(term) + '&limit=' + (palette ? '4' : '5'), { cache: 'no-store', credentials: 'same-origin' })
      .then(readJsonResponse)
      .then(function (res) {
        if (palette) {
          if (seq !== state.palSeq) return;
          state.palLoading = false;
          if (!res.ok || !res.data || !res.data.ok) {
            state.palError = String((res.data && res.data.error) || 'Library search is unavailable right now.');
            state.palGroups = null;
          } else {
            state.palError = '';
            state.palGroups = res.data.groups || {};
          }
          if (paletteIsOpen()) appendPaletteLibrary();
        } else {
          if (seq !== state.libSeq) return;
          state.libLoading = false;
          if (!res.ok || !res.data || !res.data.ok) {
            state.libError = String((res.data && res.data.error) || 'Library search is unavailable right now.');
            state.libGroups = null;
          } else {
            state.libError = '';
            state.libGroups = res.data.groups || {};
          }
          renderLibraryPanel();
        }
      })
      .catch(function () {
        if (palette) {
          if (seq !== state.palSeq) return;
          state.palLoading = false;
          state.palError = 'Library search is unavailable right now.';
          state.palGroups = null;
          if (paletteIsOpen()) appendPaletteLibrary();
        } else {
          if (seq !== state.libSeq) return;
          state.libLoading = false;
          state.libError = 'Library search is unavailable right now.';
          state.libGroups = null;
          renderLibraryPanel();
        }
      });
  }

  function libraryHitButton(hit, small) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'zs-lib-hit';
    btn.dataset.hitType = String(hit.type || '');
    btn.dataset.hitId = String(hit.id !== undefined && hit.id !== null ? hit.id : '');
    if (hit.session_id) btn.dataset.sessionId = String(hit.session_id);
    if (hit.message_id) btn.dataset.messageId = String(hit.message_id);
    var title = mk('b', '', String(hit.title || (hit.type === 'document' ? 'Document' : hit.type === 'note' ? 'Notes' : hit.type === 'diagram' ? 'Diagram' : 'Chat')));
    var snippet = mk('small', '', String(hit.snippet || ''));
    btn.appendChild(title); btn.appendChild(snippet);
    btn.setAttribute('aria-label', 'Open ' + String(hit.type || 'item') + ': ' + String(hit.title || ''));
    btn.addEventListener('click', function () { openLibraryHit(hit); });
    return btn;
  }

  function renderLibraryPanel() {
    var panel = byId('zsLibPanel');
    if (!panel) return;
    var term = state.libQuery || '';
    if (term.length < 2) { panel.hidden = true; panel.textContent = ''; return; }
    panel.hidden = false;
    panel.textContent = '';
    if (state.libLoading) {
      panel.appendChild(mk('p', 'zs-lib-empty', 'Searching your library...'));
      return;
    }
    if (state.libError) {
      panel.appendChild(mk('p', 'zs-lib-empty', state.libError));
      return;
    }
    var groups = state.libGroups || {};
    var defs = [['documents', 'Documents'], ['notes', 'Notes'], ['diagrams', 'Diagrams'], ['chats', 'Chats']];
    var total = 0;
    defs.forEach(function (def) {
      var grp = groups[def[0]] || {};
      var hits = Array.isArray(grp.hits) ? grp.hits : [];
      if (!hits.length) return;
      total += hits.length;
      panel.appendChild(mk('div', 'zs-lib-group-title', def[1]));
      hits.forEach(function (hit) { panel.appendChild(libraryHitButton(hit, false)); });
    });
    if (!total) panel.appendChild(mk('p', 'zs-lib-empty', 'No library matches for "' + term + '".'));
  }

  /* ── Open library hits (sources, notes, diagrams, chats) ─────────── */
  function openNoteHit(id) {
    if (typeof window.navigatePage === 'function') window.navigatePage('notes');
    var tries = 0;
    function attempt() {
      var loaded = false, found = false, notes = [];
      try {
        if (window.ZivoNotes && typeof window.ZivoNotes.state === 'function') {
          var st = window.ZivoNotes.state();
          loaded = !!st.loaded;
          notes = Array.isArray(st.notes) ? st.notes : [];
          found = notes.some(function (n) { return String(n.id) === String(id); });
        }
      } catch (e) {}
      if (loaded && (found || tries >= 14)) {
        try { if (window.ZivoNotes && typeof window.ZivoNotes.open === 'function') window.ZivoNotes.open(id); } catch (e) {}
        return;
      }
      tries++;
      if (tries === 1 || tries % 4 === 0) {
        try { if (window.ZivoNotes && typeof window.ZivoNotes.load === 'function') window.ZivoNotes.load(); } catch (e) {}
      }
      if (tries < 24) setTimeout(attempt, 240);
    }
    setTimeout(attempt, 140);
  }

  function openDiagramHit(id) {
    if (typeof window.navigatePage === 'function') window.navigatePage('diagrams');
    var tries = 0;
    function attempt() {
      var loaded = false, found = false, list = [];
      try {
        if (window.ZivoDiagrams && typeof window.ZivoDiagrams.state === 'function') {
          var st = window.ZivoDiagrams.state();
          loaded = !!st.loaded;
          list = Array.isArray(st.diagrams) ? st.diagrams : [];
          found = list.some(function (d) { return String(d.id) === String(id); });
        }
      } catch (e) {}
      if (loaded && (found || tries >= 14)) {
        try { if (window.ZivoDiagrams && typeof window.ZivoDiagrams.open === 'function') window.ZivoDiagrams.open(id); } catch (e) {}
        return;
      }
      tries++;
      if (tries === 1 || tries % 4 === 0) {
        try { if (window.ZivoDiagrams && typeof window.ZivoDiagrams.load === 'function') window.ZivoDiagrams.load(); } catch (e) {}
      }
      if (tries < 24) setTimeout(attempt, 240);
    }
    setTimeout(attempt, 140);
  }

  function openLibraryHit(hit) {
    if (!hit || typeof hit !== 'object') return false;
    var type = String(hit.type || '').toLowerCase();
    try {
      if (type === 'document') {
        if (typeof window.openDocPreview === 'function') { window.openDocPreview(String(hit.id || '')); return true; }
      } else if (type === 'note') {
        openNoteHit(hit.id); return true;
      } else if (type === 'diagram') {
        openDiagramHit(hit.id); return true;
      } else if (type === 'chat') {
        if (typeof window.openHistorySession === 'function') {
          var sid = String(hit.session_id || '');
          if (sid) {
            var opts = hit.message_id ? { highlightMessageId: Number(hit.message_id) } : {};
            window.openHistorySession(sid, opts);
            return true;
          }
        }
      }
    } catch (e) {}
    return false;
  }

  window.openLibraryHit = openLibraryHit;

  /* ── Document preview: source badge, Open original, paged + search ─ */
  function buildPages(text) {
    var raw = String(text || '');
    var pages = [];
    var re = /\[(Page|Slide)\s+(\d{1,4})\]/g;
    var matches = [];
    var m;
    while ((m = re.exec(raw)) !== null) {
      matches.push({ start: m.index, end: re.lastIndex, kind: m[1], num: m[2] });
    }
    if (matches.length) {
      if (matches[0].start > 0 && raw.slice(0, matches[0].start).trim()) {
        pages.push({ label: 'Start', text: raw.slice(0, matches[0].start).trim(), kind: '', num: 0 });
      }
      for (var i = 0; i < matches.length; i++) {
        var start = matches[i].start;
        var end = i + 1 < matches.length ? matches[i + 1].start : raw.length;
        var body = raw.slice(start, end).trim();
        if (body) pages.push({ label: matches[i].kind + ' ' + matches[i].num, text: body, kind: matches[i].kind, num: Number(matches[i].num) });
      }
      if (pages.length) return pages;
    }
    if (raw.length <= PAGE_CHARS) return [{ label: 'Page 1', text: raw, kind: '', num: 1 }];
    var pos = 0, n = 1;
    while (pos < raw.length) {
      var limit = Math.min(raw.length, pos + PAGE_CHARS);
      var cut = limit;
      if (limit < raw.length) {
        var nl = raw.lastIndexOf('\n', limit);
        if (nl > pos + Math.floor(PAGE_CHARS / 2)) cut = nl;
      }
      pages.push({ label: 'Page ' + n, text: raw.slice(pos, cut), kind: '', num: n });
      pos = cut;
      if (pos < raw.length && raw.charAt(pos) === '\n') pos++;
      n++;
    }
    return pages.length ? pages : [{ label: 'Page 1', text: '', kind: '', num: 1 }];
  }

  function normSpace(s) {
    return String(s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  }
  function buildNormMap(text) {
    var out = [], map = [];
    var i = 0;
    while (i < text.length) {
      var ch = text.charAt(i);
      if (/\s/.test(ch)) {
        var start = i;
        while (i < text.length && /\s/.test(text.charAt(i))) i++;
        out.push(' ');
        map.push(start);
      } else {
        out.push(ch.toLowerCase());
        map.push(i);
        i++;
      }
    }
    return { text: out.join(''), map: map };
  }
  function highlightPage(pre, text, query, currentMatch) {
    pre.textContent = '';
    var q = String(query || '');
    var ql = normSpace(q);
    if (!ql) {
      pre.textContent = text;
      return { total: 0, more: false, marks: [] };
    }
    var norm = buildNormMap(text);
    var lower = norm.text;
    var idx = 0;
    var rawCursor = 0;
    var marks = [];
    var more = false;
    var frag = document.createDocumentFragment();
    var qlen = ql.length;
    while (idx < lower.length) {
      var found = lower.indexOf(ql, idx);
      if (found < 0) break;
      if (rawCursor < found) {
        var gapStart = norm.map[rawCursor] || 0;
        var gapEnd = norm.map[found] !== undefined ? norm.map[found] : text.length;
        if (gapEnd > gapStart) frag.appendChild(document.createTextNode(text.slice(gapStart, gapEnd)));
      }
      if (marks.length >= MAX_PREVIEW_MARKS) {
        more = true;
        var restStart = norm.map[found] !== undefined ? norm.map[found] : text.length;
        if (restStart < text.length) frag.appendChild(document.createTextNode(text.slice(restStart)));
        break;
      }
      var rawStart = norm.map[found] !== undefined ? norm.map[found] : text.length;
      var lastIdx = Math.min(norm.map.length - 1, found + qlen - 1);
      var rawEnd = norm.map[lastIdx] !== undefined ? norm.map[lastIdx] + 1 : text.length;
      if (rawEnd <= rawStart) rawEnd = Math.min(text.length, rawStart + qlen);
      var mark = document.createElement('mark');
      mark.className = 'zs-hit' + (marks.length === currentMatch ? ' zs-hit-current' : '');
      mark.textContent = text.slice(rawStart, rawEnd);
      frag.appendChild(mark);
      marks.push(mark);
      idx = found + qlen;
      rawCursor = found + qlen;
    }
    if (!more && rawCursor < norm.map.length) {
      var tailStart = norm.map[rawCursor] !== undefined ? norm.map[rawCursor] : text.length;
      if (tailStart < text.length) frag.appendChild(document.createTextNode(text.slice(tailStart)));
    } else if (!more && rawCursor >= norm.map.length) {
      // all matches reached end of text; nothing left to append
    }
    pre.appendChild(frag);
    return { total: marks.length + (more ? 1 : 0), more: more, marks: marks };
  }

  function enhancePreviewViewer(panel, pre, doc, ps) {
    var pages = buildPages(doc.text || '');
    if (ps.page < 0) ps.page = 0;
    if (ps.page >= pages.length) ps.page = pages.length - 1;
    var jumpApplied = false;
    // Apply a queued jump from openDocPreview opts or citation click.
    if (ps.jump && typeof ps.jump === 'object') {
      var jump = ps.jump;
      ps.jump = null;
      var jq = String(jump.quote || jump.section || '').replace(/\s+/g, ' ').trim();
      if (jump.page !== undefined && jump.page !== null && isFinite(Number(jump.page))) {
        var targetPage = Number(jump.page);
        var foundIdx = -1;
        for (var pi = 0; pi < pages.length; pi++) {
          if (pages[pi].kind && pages[pi].num === targetPage) { foundIdx = pi; break; }
        }
        if (foundIdx < 0 && !pages.some(function (p) { return p.kind; })) foundIdx = Math.max(0, Math.min(pages.length - 1, targetPage - 1));
        if (foundIdx >= 0) { ps.page = foundIdx; jumpApplied = true; }
      }
      if (jq) {
        var candidates = [jq.slice(0, 240)];
        var words = jq.split(' ');
        if (words.length > 8) candidates.push(words.slice(0, 8).join(' '));
        if (words.length > 4) candidates.push(words.slice(0, 4).join(' '));
        var qLower = '';
        for (var ci = 0; ci < candidates.length && !qLower; ci++) {
          var cand = candidates[ci];
          var candNorm = normSpace(cand);
          if (!candNorm) continue;
          for (var pj = 0; pj < pages.length; pj++) {
            if (normSpace(pages[pj].text).indexOf(candNorm) >= 0) {
              qLower = cand;
              ps.page = pj;
              ps.currentMatch = 0;
              break;
            }
          }
        }
        if (qLower) {
          ps.query = qLower;
          jumpApplied = true;
          var si = panel.querySelector('#zsDocSearchInput');
          if (si) si.value = qLower;
        }
      }
    }
    var page = pages[Math.min(ps.page, pages.length - 1)];
    pre.textContent = '';
    var existing = panel.querySelector('.zs-doc-toolbar');
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    var toolbar = mk('div', 'zs-doc-toolbar');
    toolbar.id = 'zsDocToolbar';

    var pageInfo = mk('span', 'zs-preview-state', pages.length > 1 ? ('Page ' + (ps.page + 1) + ' of ' + pages.length + (page.kind ? (' (' + page.label + ')') : '')) : '');
    pageInfo.id = 'zsDocPageInfo';
    var prevBtn = document.createElement('button');
    prevBtn.type = 'button'; prevBtn.className = 'pg-btn is-sm'; prevBtn.textContent = 'Previous page';
    prevBtn.disabled = ps.page <= 0;
    var nextBtn = document.createElement('button');
    nextBtn.type = 'button'; nextBtn.className = 'pg-btn is-sm'; nextBtn.textContent = 'Next page';
    nextBtn.disabled = ps.page >= pages.length - 1;
    var searchInput = document.createElement('input');
    searchInput.type = 'search'; searchInput.id = 'zsDocSearchInput'; searchInput.className = 'zs-doc-search';
    searchInput.placeholder = 'Find in source'; searchInput.value = ps.query || '';
    searchInput.setAttribute('aria-label', 'Find in this source'); searchInput.autocomplete = 'off'; searchInput.spellcheck = false;
    var matchInfo = mk('span', 'zs-preview-state', '');
    matchInfo.id = 'zsDocMatchInfo';
    var prevMatch = document.createElement('button');
    prevMatch.type = 'button'; prevMatch.className = 'pg-btn is-sm'; prevMatch.textContent = 'Prev match';
    var nextMatch = document.createElement('button');
    nextMatch.type = 'button'; nextMatch.className = 'pg-btn is-sm'; nextMatch.textContent = 'Next match';

    var currentMarks = [];
    var currentMore = false;

    function refreshToolbar() {
      var active = pages[Math.min(ps.page, pages.length - 1)];
      pageInfo.textContent = pages.length > 1 ? ('Page ' + (ps.page + 1) + ' of ' + pages.length + (active.kind ? (' (' + active.label + ')') : '')) : '';
      prevBtn.disabled = ps.page <= 0;
      nextBtn.disabled = ps.page >= pages.length - 1;
      prevMatch.disabled = !currentMarks.length;
      nextMatch.disabled = !currentMarks.length;
      if (!String(ps.query || '').trim()) {
        matchInfo.textContent = '';
        return;
      }
      if (!currentMarks.length) matchInfo.textContent = '0 matches';
      else {
        var idx = Math.max(0, Math.min(ps.currentMatch, currentMarks.length - 1));
        matchInfo.textContent = 'Match ' + (idx + 1) + ' of ' + currentMarks.length + (currentMore ? '+' : '');
      }
    }

    function draw(scrollToActive) {
      var activePage = pages[Math.min(ps.page, pages.length - 1)];
      var result = highlightPage(pre, activePage.text, ps.query, ps.currentMatch);
      currentMarks = result.marks;
      currentMore = result.more;
      if (currentMarks.length && ps.currentMatch >= currentMarks.length) {
        ps.currentMatch = 0;
        draw(false);
        return;
      }
      refreshToolbar();
      if (scrollToActive && currentMarks.length) {
        var el = currentMarks[Math.max(0, Math.min(ps.currentMatch, currentMarks.length - 1))];
        if (el && el.scrollIntoView) { try { el.scrollIntoView({ block: 'center' }); } catch (e) {} }
      }
    }

    prevBtn.addEventListener('click', function () { if (ps.page > 0) { ps.page--; ps.currentMatch = 0; draw(true); } });
    nextBtn.addEventListener('click', function () { if (ps.page < pages.length - 1) { ps.page++; ps.currentMatch = 0; draw(true); } });
    searchInput.addEventListener('input', function () { ps.query = searchInput.value; ps.currentMatch = 0; draw(false); });
    searchInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); moveMatch(e.shiftKey ? -1 : 1); }
    });
    function moveMatch(delta) {
      if (!currentMarks.length) return;
      ps.currentMatch = (ps.currentMatch + delta + currentMarks.length) % currentMarks.length;
      draw(true);
      try { searchInput.focus({ preventScroll: true }); } catch (e) {}
    }
    prevMatch.addEventListener('click', function () { moveMatch(-1); });
    nextMatch.addEventListener('click', function () { moveMatch(1); });

    toolbar.appendChild(pageInfo);
    if (pages.length > 1) { toolbar.appendChild(prevBtn); toolbar.appendChild(nextBtn); }
    toolbar.appendChild(searchInput);
    toolbar.appendChild(matchInfo);
    toolbar.appendChild(prevMatch);
    toolbar.appendChild(nextMatch);
    pre.parentNode.insertBefore(toolbar, pre);
    draw(jumpApplied);
  }

  function enhanceDocPreview() {
    var panel = byId('docPanel');
    if (!panel) return;
    var dp = getPreviewState();
    var doc = dp && dp.doc;
    if (!doc) return;
    var headMain = panel.querySelector('.modal-head > div');
    if (headMain && !headMain.querySelector('.zs-preview-meta')) {
      var metaRow = mk('p', 'zs-preview-meta');
      var src = docSource(doc);
      if (src) metaRow.appendChild(mk('span', 'zs-source-badge zs-src-' + src, sourceLabel(src)));
      var url = validHttpUrl(doc.url || doc.canonical_url || (doc.meta && (doc.meta.url || doc.meta.canonical_url)) || '');
      if (url) {
        var link = document.createElement('a');
        link.className = 'zs-open-original';
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'Open original';
        link.setAttribute('aria-label', 'Open original source in a new tab');
        metaRow.appendChild(link);
      }
      if (metaRow.childNodes.length) {
        var sub = headMain.querySelector('.modal-sub');
        if (sub && sub.nextSibling) headMain.insertBefore(metaRow, sub.nextSibling);
        else headMain.appendChild(metaRow);
      }
    }
    var body = panel.querySelector('.modal-body');
    if (body && !dp.loading && !dp.error && !dp.editing && doc.meta && (doc.meta.text_edited || doc.meta.edited_at)) {
      if (!body.querySelector('.zs-doc-note')) {
        var note = mk('div', 'zs-doc-note', 'The stored text was edited. Citation quotes saved before the edit may no longer match this version.');
        var banner = body.querySelector('.doc-banner');
        if (banner && banner.nextSibling) body.insertBefore(note, banner.nextSibling);
        else body.insertBefore(note, body.firstChild);
      }
    }
    if (dp.loading || dp.error || dp.editing) return;
    var pre = panel.querySelector('.doc-preview-text');
    if (!pre) return;
    var ps = state.preview;
    var docId = String(doc.id || '');
    if (ps.docId !== docId) {
      ps.docId = docId;
      ps.page = 0;
      ps.query = '';
      ps.currentMatch = 0;
    }
    enhancePreviewViewer(panel, pre, doc, ps);
  }

  /* ── Composer: goal-space inherited document chips and chat merge ── */
  function syncGoalSources(gid, force) {
    if (gid === undefined) gid = currentGoalGid();
    var clean = (gid !== null && gid !== undefined && isFinite(Number(gid)) && Number(gid) > 0) ? Number(gid) : null;
    if (clean === null) {
      state.goal = { gid: null, docs: [], loading: false, loaded: true, excluded: {}, seq: state.goal.seq + 1, promise: null };
      renderComposerDocsSafe();
      return Promise.resolve([]);
    }
    if (state.goal.gid !== clean) {
      state.goal = { gid: clean, docs: [], loading: false, loaded: false, excluded: {}, seq: state.goal.seq + 1, promise: null };
      renderComposerDocsSafe();
    }
    if (!force && state.goal.loaded) return Promise.resolve(state.goal.docs.slice());
    if (state.goal.loading && state.goal.promise) return state.goal.promise;
    state.goal.loading = true;
    var seq = ++state.goal.seq;
    var targetGid = clean;
    var p = window.fetch('/api/goal_spaces/' + encodeURIComponent(String(targetGid)) + '/sources', { cache: 'no-store', credentials: 'same-origin' })
      .then(readJsonResponse)
      .then(function (res) {
        if (seq !== state.goal.seq) return state.goal.docs.slice();
        state.goal.loading = false;
        state.goal.loaded = true;
        var docs = [];
        if (res.ok && res.data && res.data.ok) {
          if (Array.isArray(res.data.documents)) docs = res.data.documents;
          else if (Array.isArray(res.data.document_ids)) docs = res.data.document_ids.map(function (id) { return { id: id, filename: 'Document' }; });
        }
        state.goal.docs = docs.filter(function (d) { return d && d.id !== undefined && d.id !== null; }).map(function (d) {
          return { id: String(d.id), filename: String(d.filename || 'Document'), chars: Number(d.chars || 0), source: String(d.source || '') };
        });
        renderComposerDocsSafe();
        return state.goal.docs.slice();
      })
      .catch(function () {
        if (seq !== state.goal.seq) return state.goal.docs.slice();
        state.goal.loading = false;
        state.goal.loaded = true;
        state.goal.docs = [];
        renderComposerDocsSafe();
        return [];
      });
    state.goal.promise = p;
    return p;
  }

  function renderComposerDocsSafe() {
    try { if (typeof window.renderComposerDocs === 'function') window.renderComposerDocs(); } catch (e) {}
  }

  function appendGoalChips() {
    var host = byId('composerDocs');
    if (!host) return;
    Array.prototype.forEach.call(host.querySelectorAll('.zs-goal-chip'), function (el) {
      if (el.parentNode) el.parentNode.removeChild(el);
    });
    var docs = (state.goal && Array.isArray(state.goal.docs)) ? state.goal.docs : [];
    if (!docs.length) {
      if (!host.children.length) host.hidden = true;
      return;
    }
    var explicit = [];
    Array.prototype.forEach.call(host.querySelectorAll('.composer-doc-chip:not(.zs-goal-chip)'), function (chip) {
      var id = String(chip.dataset.docId || '');
      if (id && explicit.indexOf(id) < 0) explicit.push(id);
    });
    var excluded = state.goal.excluded || {};
    var room = Math.max(0, 4 - explicit.length);
    var chosen = [];
    docs.forEach(function (d) {
      if (chosen.length >= room) return;
      var id = String(d.id || '');
      if (!id || excluded[id] || explicit.indexOf(id) >= 0) return;
      chosen.push(d);
    });
    if (!chosen.length) {
      if (!host.children.length) host.hidden = true;
      return;
    }
    host.hidden = false;
    chosen.forEach(function (doc) {
      var chip = mk('span', 'composer-doc-chip zs-goal-chip');
      var id = String(doc.id || '');
      chip.dataset.docId = id;
      var nm = mk('span', 'cdc-name', String(doc.filename || 'Document'));
      nm.title = String(doc.filename || 'Document');
      var meta = mk('span', 'cdc-meta', 'From goal');
      var x = document.createElement('button');
      x.type = 'button'; x.className = 'cdc-x'; x.textContent = '×';
      x.setAttribute('aria-label', 'Remove ' + String(doc.filename || 'document') + ' from this message');
      x.title = 'Remove from this message';
      x.addEventListener('click', function () {
        if (!state.goal.excluded) state.goal.excluded = {};
        state.goal.excluded[id] = true;
        renderComposerDocsSafe();
        try { if (typeof window.updateSend === 'function') window.updateSend(); } catch (e) {}
      });
      chip.appendChild(nm); chip.appendChild(meta); chip.appendChild(x);
      host.appendChild(chip);
    });
  }

  function goalRoomForSend(gid, body) {
    var explicit = [];
    (Array.isArray(body.document_ids) ? body.document_ids : []).forEach(function (x) {
      if (typeof x === 'string' && x.trim() && explicit.indexOf(x.trim()) < 0) explicit.push(x.trim());
    });
    var g = (state.goal && state.goal.gid === gid) ? state.goal : null;
    var excluded = [];
    if (g && g.excluded) Object.keys(g.excluded).forEach(function (k) { if (g.excluded[k]) excluded.push(k); });
    if (excluded.length) body.exclude_goal_document_ids = excluded;
    // Goal-space sources are inherited by the server from the chat's goal
    // space on every turn. Do not also send cached copies as explicit
    // document_ids: a source deleted or evicted mid-conversation would then
    // fail every later message with document_missing until a page refresh.
    return body.document_ids ? body.document_ids.slice() : explicit;
  }

  /* ── Audio uploads from the Sources page ─────────────────────────── */
  function isAudioFile(file) {
    if (!file) return false;
    var name = String(file.name || '');
    var mime = String(file.type || '');
    return AUDIO_EXT_RE.test(name) || AUDIO_MIME_RE.test(mime);
  }

  function cancelAudioJob() {
    var jobId = state.audio.jobId;
    if (!jobId) return;
    state.audio.cancelRequested = true;
    var btn = byId('zsAudioCancelBtn');
    if (btn) btn.disabled = true;
    window.fetch('/api/ingest/jobs/' + encodeURIComponent(jobId) + '/cancel', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(readJsonResponse).catch(function () {});
  }

  function pollAudioJobSources(jobId, onProgress) {
    state.audio.jobId = jobId;
    state.audio.cancelRequested = false;
    var btn = byId('zsAudioCancelBtn');
    if (btn) { btn.hidden = false; btn.disabled = false; }
    var delay = 700;
    return new Promise(function (resolve, reject) {
      function tick() {
        window.fetch('/api/ingest/jobs/' + encodeURIComponent(jobId), { cache: 'no-store', credentials: 'same-origin' })
          .then(readJsonResponse)
          .then(function (res) {
            var d = res.data || {};
            if (!res.ok || !d.ok) throw new Error(String(d.error || ('Could not check transcription job (HTTP ' + res.status + ').')));
            var job = d.job || d;
            var st = String(job.status || '');
            var pct = Math.max(0, Math.min(100, Number(job.progress || 0)));
            if (onProgress) onProgress(pct, st);
            if (st === 'ready') { resolve(job); return; }
            if (st === 'failed') { reject(new Error(String(job.error || 'Audio transcription failed.'))); return; }
            if (st === 'cancelled') { var ce = new Error('Audio transcription cancelled.'); ce.cancelled = true; reject(ce); return; }
            delay = Math.min(5000, Math.round(delay * 1.5));
            setTimeout(tick, delay);
          })
          .catch(function (err) {
            if (state.audio.cancelRequested) { var ce = new Error('Audio transcription cancelled.'); ce.cancelled = true; reject(ce); return; }
            reject(err);
          });
      }
      setTimeout(tick, 700);
    });
  }

  function uploadAudioFiles(files, fileInput) {
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) return Promise.resolve();
    if (state.audio.busy) {
      setStatus('Wait for the current audio transcription to finish.', true);
      return Promise.resolve();
    }
    state.audio.busy = true;
    var idx = 0;
    function finishAll() {
      state.audio.busy = false;
      state.audio.jobId = '';
      state.audio.cancelRequested = false;
      var btn = byId('zsAudioCancelBtn'); if (btn) btn.hidden = true;
      if (fileInput) { try { fileInput.value = ''; } catch (e) {} }
      if (typeof window.loadSourcesPage === 'function') window.loadSourcesPage();
    }
    function next() {
      if (idx >= list.length) { finishAll(); return; }
      var file = list[idx++];
      var name = String(file.name || 'audio');
      var mime = String(file.type || 'application/octet-stream');
      setStatus('Uploading ' + name + '...', false);
      var url = '/api/upload?filename=' + encodeURIComponent(name) + '&mime=' + encodeURIComponent(mime);
      window.fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': mime }, body: file })
        .then(readJsonResponse)
        .then(function (res) {
          var d = res.data || {};
          if (!res.ok || !d.ok) {
            var msg = String(d.error || ('Upload failed (HTTP ' + res.status + ').'));
            var err = new Error(msg); err.status = res.status;
            throw err;
          }
          if (d.job_id && d.status !== 'ready' && !d.document_id) {
            state.audio.cancelRequested = false;
            return pollAudioJobSources(d.job_id, function (pct, st) {
              setStatus((st === 'running' ? 'Transcribing ' : 'Queued for transcription: ') + name + (pct ? (' ' + pct + '%') : '') + '...', false);
            }).then(function (job) {
              var r = job.result || {};
              var doc = job.document || r.document || {};
              state.audio.jobId = '';
              setStatus('Added transcript for ' + String(doc.filename || name) + '.', false);
            });
          }
          state.audio.jobId = '';
          setStatus(d.deduped ? ('Already on your shelf: ' + String(d.filename || name) + '.') : ('Added transcript for ' + String(d.filename || name) + '.'), false);
        })
        .catch(function (err) {
          state.audio.jobId = '';
          if (err && err.cancelled) setStatus('Audio transcription cancelled.', false);
          else setStatus((err && err.message) ? err.message : 'Could not upload that audio file.', true);
        })
        .then(function () { next(); });
    }
    next();
    return Promise.resolve();
  }

  /* ── Command palette: append grouped library hits ────────────────── */
  function paletteIsOpen() {
    try { return !!(typeof cmdkOpen === 'function' && cmdkOpen()); } catch (e) {
      var p = byId('commandPalette'); return !!(p && !p.hidden);
    }
  }

  function paletteTermFromInput() {
    var input = byId('cmdkInput');
    if (!input) return '';
    var raw = String(input.value || '').trim();
    return raw.charAt(0) === '?' ? raw.slice(1).trim() : raw;
  }

  function clearPaletteTimer() {
    if (state.palTimer) { clearTimeout(state.palTimer); state.palTimer = 0; }
  }

  function appendPaletteLibrary() {
    var list = byId('cmdkList');
    var input = byId('cmdkInput');
    if (!list || !input) return;
    Array.prototype.forEach.call(list.querySelectorAll('[data-zs-lib]'), function (el) {
      if (el.parentNode) el.parentNode.removeChild(el);
    });
    if (!paletteIsOpen()) return;
    var term = paletteTermFromInput();
    if (term.length < 2 || state.palTerm !== term) return;
    if (!state.palGroups) return;
    var groups = state.palGroups;
    var defs = [['documents', 'Documents'], ['notes', 'Notes'], ['diagrams', 'Diagrams'], ['chats', 'Chats']];
    var added = 0;
    defs.forEach(function (def) {
      var grp = groups[def[0]] || {};
      var hits = Array.isArray(grp.hits) ? grp.hits : [];
      if (!hits.length) return;
      var head = mk('div', 'cmdk-group', def[1]);
      head.dataset.zsLib = '1';
      list.appendChild(head);
      hits.slice(0, 4).forEach(function (hit) {
        var row = mk('div', 'cmdk-item zs-cmdk-lib-item');
        row.dataset.zsLib = '1';
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        var ico = mk('span', 'cmdk-ico');
        ico.setAttribute('aria-hidden', 'true');
        ico.textContent = hit.type === 'document' ? 'D' : hit.type === 'note' ? 'N' : hit.type === 'diagram' ? 'G' : 'C';
        var main = mk('span', 'cmdk-main');
        main.appendChild(mk('b', '', String(hit.title || 'Untitled')));
        var sub = mk('small', '', String(hit.snippet || ''));
        main.appendChild(sub);
        row.appendChild(ico); row.appendChild(main);
        row.addEventListener('click', function (e) {
          if (e) { e.preventDefault(); e.stopPropagation(); }
          try { if (typeof closeCmdk === 'function') closeCmdk(false); } catch (err) {}
          openLibraryHit(hit);
        });
        list.appendChild(row);
        added++;
      });
    });
  }

  function enhancePalette() {
    var list = byId('cmdkList');
    var input = byId('cmdkInput');
    if (!list || !input) return;
    if (!paletteIsOpen()) {
      clearPaletteTimer();
      state.palTerm = '';
      state.palLoading = false;
      state.palGroups = null;
      state.palError = '';
      state.palSeq++;
      return;
    }
    var term = paletteTermFromInput();
    if (term.length < 2) {
      clearPaletteTimer();
      state.palTerm = '';
      state.palLoading = false;
      state.palGroups = null;
      state.palError = '';
      state.palSeq++;
      return;
    }
    if (state.palTerm !== term) {
      clearPaletteTimer();
      state.palTerm = term;
      state.palLoading = true;
      state.palGroups = null;
      state.palError = '';
      var seq = ++state.palSeq;
      state.palTimer = setTimeout(function () {
        state.palTimer = 0;
        runLibrarySearch(term, seq, true);
      }, 260);
      return;
    }
    if (state.palGroups) appendPaletteLibrary();
  }

  /* ── Global wrappers ─────────────────────────────────────────────── */
  function init() {
    injectStyles();

    // Wrap fetch for /api/chat/async goal source injection; keep other requests untouched.
    if (typeof window.fetch === 'function' && !window.__zsFetchWrapped) {
      var nativeFetch = window.fetch.bind(window);
      window.fetch = function (input, init) {
        try {
          var url = (typeof input === 'string') ? input : ((input && typeof input.url === 'string') ? input.url : '');
          var path = url.split('?')[0];
          if (path === '/api/chat/async' && init && typeof init.body === 'string' && String(init.method || 'GET').toUpperCase() === 'POST') {
            var body = JSON.parse(init.body);
            if (body && typeof body === 'object' && body.regenerate_message_id === undefined && body.edit_message_id === undefined && body.inherit_goal_sources !== false) {
              var gid = null;
              if (body.goal_space_id !== undefined && body.goal_space_id !== null && isFinite(Number(body.goal_space_id)) && Number(body.goal_space_id) > 0) gid = Number(body.goal_space_id);
              else if (currentGoalGid()) gid = currentGoalGid();
              else if (state.goal && state.goal.gid) gid = state.goal.gid;
              if (gid && (!state.goal || state.goal.gid !== gid)) syncGoalSources(gid);
              goalRoomForSend(gid, body);
              var nextInit = {};
              for (var k in init) { if (Object.prototype.hasOwnProperty.call(init, k)) nextInit[k] = init[k]; }
              nextInit.body = JSON.stringify(body);
              init = nextInit;
            }
          }
        } catch (e) {}
        return nativeFetch(input, init);
      };
      window.__zsFetchWrapped = true;
    }

    // Wrap renderSourcesPage to inject Add link, badges, library search.
    if (typeof window.renderSourcesPage === 'function' && !window.renderSourcesPage.__zsWrapped) {
      var origRenderSourcesPage = window.renderSourcesPage;
      window.renderSourcesPage = function () {
        var out = origRenderSourcesPage.apply(this, arguments);
        try { enhanceSourcesPage(); } catch (e) { if (window.console && console.warn) console.warn('[sources] page enhancement failed', e); }
        return out;
      };
      window.renderSourcesPage.__zsWrapped = true;
    }

    // Wrap uploadFilesToShelf so audio files go through the transcription job path.
    if (typeof window.uploadFilesToShelf === 'function' && !window.uploadFilesToShelf.__zsWrapped) {
      var origUploadFilesToShelf = window.uploadFilesToShelf;
      window.uploadFilesToShelf = function (files, fileInput) {
        var list = Array.prototype.slice.call(files || []);
        var audio = list.filter(isAudioFile);
        var rest = list.filter(function (f) { return !isAudioFile(f); });
        if (audio.length) uploadAudioFiles(audio, rest.length ? null : fileInput);
        if (rest.length) return origUploadFilesToShelf(rest, fileInput);
        if (audio.length && fileInput) { try { fileInput.value = ''; } catch (e) {} }
        return Promise.resolve();
      };
      window.uploadFilesToShelf.__zsWrapped = true;
    }

    // Wrap renderDocPreview for source badge, Open original, paged searchable preview.
    if (typeof window.renderDocPreview === 'function' && !window.renderDocPreview.__zsWrapped) {
      var origRenderDocPreview = window.renderDocPreview;
      window.renderDocPreview = function () {
        var out = origRenderDocPreview.apply(this, arguments);
        try { enhanceDocPreview(); } catch (e) { if (window.console && console.warn) console.warn('[sources] preview enhancement failed', e); }
        return out;
      };
      window.renderDocPreview.__zsWrapped = true;
    }

    // Wrap openDocPreview to carry optional jump target (page, section or quote).
    if (typeof window.openDocPreview === 'function' && !window.openDocPreview.__zsWrapped) {
      var origOpenDocPreview = window.openDocPreview;
      window.openDocPreview = function (id, opts) {
        if (opts && typeof opts === 'object') state.preview.jump = opts;
        else if (!opts) state.preview.jump = null;
        return origOpenDocPreview.apply(this, arguments);
      };
      window.openDocPreview.__zsWrapped = true;
    }

    // Wrap renderComposerDocs to include goal inherited chips.
    if (typeof window.renderComposerDocs === 'function' && !window.renderComposerDocs.__zsWrapped) {
      var origRenderComposerDocs = window.renderComposerDocs;
      window.renderComposerDocs = function () {
        var out = origRenderComposerDocs.apply(this, arguments);
        try { appendGoalChips(); } catch (e) {}
        return out;
      };
      window.renderComposerDocs.__zsWrapped = true;
    }

    // Wrap updateTeachUI so goal changes load bound sources.
    if (typeof window.updateTeachUI === 'function' && !window.updateTeachUI.__zsWrapped) {
      var origUpdateTeachUI = window.updateTeachUI;
      window.updateTeachUI = function () {
        var out = origUpdateTeachUI.apply(this, arguments);
        try { syncGoalSources(currentGoalGid()); } catch (e) {}
        return out;
      };
      window.updateTeachUI.__zsWrapped = true;
    }

    // Wrap renderCmdk for library palette hits.
    if (typeof window.renderCmdk === 'function' && !window.renderCmdk.__zsWrapped) {
      var origRenderCmdk = window.renderCmdk;
      window.renderCmdk = function () {
        var out = origRenderCmdk.apply(this, arguments);
        try { enhancePalette(); } catch (e) {}
        return out;
      };
      window.renderCmdk.__zsWrapped = true;
    }

    try {
      if (window.ZivoDocs && typeof window.ZivoDocs === 'object') {
        window.ZivoDocs.syncGoalSources = function (gid, force) { return syncGoalSources(gid, force); };
        window.ZivoDocs.uploadAudio = function (files) { return uploadAudioFiles(files, null); };
        window.ZivoDocs.openPreview = function (id, opts) {
          if (typeof window.openDocPreview === 'function') return window.openDocPreview(id, opts);
          return null;
        };
        if (typeof window.ZivoDocs.state === 'function') {
          var origZivoDocsState = window.ZivoDocs.state;
          window.ZivoDocs.state = function () {
            var st = origZivoDocsState.apply(this, arguments) || {};
            st.goal = { gid: state.goal.gid, loading: state.goal.loading, loaded: state.goal.loaded, docs: state.goal.docs.slice(), excluded: Object.keys(state.goal.excluded || {}) };
            return st;
          };
        }
      }
    } catch (e) {}

    window.ZivoSources = {
      state: function () {
        return {
          linkOpen: state.linkOpen, linkBusy: state.linkBusy, status: state.statusText,
          libraryQuery: state.libQuery, libraryLoading: state.libLoading, libraryError: state.libError,
          goal: { gid: state.goal.gid, loading: state.goal.loading, loaded: state.goal.loaded, docs: state.goal.docs.slice(), excluded: Object.keys(state.goal.excluded || {}) },
          audio: { busy: state.audio.busy, jobId: state.audio.jobId }
        };
      },
      searchLibrary: function (term) { scheduleLibrarySearch(term); },
      syncGoalSources: syncGoalSources,
      openHit: openLibraryHit,
      openPreviewAt: function (id, opts) { if (typeof window.openDocPreview === 'function') return window.openDocPreview(id, opts || {}); }
    };

    // Initial paint if the Sources page is already mounted.
    try { if (document.body && document.body.dataset.page === 'sources') enhanceSourcesPage(); } catch (e) {}
    try { syncGoalSources(currentGoalGid()); } catch (e) {}
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
