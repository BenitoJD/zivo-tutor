/* Zivo Audiobooks: upload or paste any text, create a narrated audiobook, listen chapter by chapter and download. */
(function () {
  'use strict';

  var LETTERS = 'ABCD';
  var ICON_PLAY = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.2v13.6l11-6.8L8 5.2Z"/></svg>';
  var ICON_PAUSE = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="7" y="5" width="3.6" height="14" rx="1.2"/><rect x="13.4" y="5" width="3.6" height="14" rx="1.2"/></svg>';
  var ICON_BACK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.5 5.5 8 12l6.5 6.5"/></svg>';

  var state = {
    loaded: false, loading: false, error: '', loadSeq: 0,
    books: [], docs: [], docsLoaded: false, docsLoading: false,
    caps: null,
    view: 'library',
    draft: { tab: 'file', file: null, fileName: '', text: '', docId: '', title: '', mode: 'verbatim', language: 'en', voice: '' },
    createBusy: false, createStatus: '', createError: '',
    pollTimers: {}, pollFails: {},
    detail: null, chapterDetail: null, chapterDetailIdx: null, chapterDetailLoading: false, detailSeq: 0,
    openSeq: 0,
    audioChapter: null, audioTime: 0, audioDuration: 0, playing: false, speed: 1, sleepMinutes: 0,
    seeking: false, pendingStart: 0, lastSavedAt: 0, audioTouched: false,
    audioPreparedBook: null, audioPreparedIndex: null,
    sleepTimer: null,
    checkPicks: {}, deleteConfirmId: null
  };
  var audioEl = null;

  function host() { return document.getElementById('pageAudiobooks'); }
  function elm(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function svgSpan(svg, cls) {
    var s = elm('span', cls || '');
    s.setAttribute('aria-hidden', 'true');
    s.innerHTML = svg;
    return s;
  }
  function mkBtn(label, cls, onClick, opts) {
    opts = opts || {};
    var b = elm('button', cls || 'pg-btn');
    b.type = 'button';
    if (opts.id) b.id = opts.id;
    if (opts.title) b.title = opts.title;
    b.setAttribute('aria-label', opts.ariaLabel || label);
    if (opts.disabled) b.disabled = true;
    b.appendChild(elm('span', '', label));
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
  function safeText(value) {
    return String(value == null ? '' : value).replace(/\u2012|\u2013|\u2014|\u2015|\u2212/g, '-').replace(/\s+/g, ' ').trim();
  }
  function apiJson(url, opts) {
    opts = opts || {};
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d || {} }; });
    }).catch(function () { return { ok: false, status: 0, data: {} }; });
  }

  /* ── Formatting helpers ─────────────────────────────────────────────── */
  function fmtLong(sec) {
    var s = Number(sec);
    if (!isFinite(s) || s <= 0) return '0 min';
    var mins = Math.round(s / 60);
    if (mins < 1) return 'Under 1 min';
    if (mins < 60) return mins + ' min';
    var h = Math.floor(mins / 60), m = mins % 60;
    return h + 'h' + (m ? ' ' + m + 'm' : '');
  }
  function fmtClock(sec) {
    var s = Number(sec);
    if (!isFinite(s) || s < 0) s = 0;
    s = Math.floor(s);
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    var p = function (n) { return String(n).padStart(2, '0'); };
    return h > 0 ? (h + ':' + p(m) + ':' + p(r)) : (m + ':' + p(r));
  }
  function fmtCount(n) { return Number(n || 0).toLocaleString(); }
  function modeLabel(mode) { return String(mode || '') === 'study' ? 'Study edition' : 'Read as written'; }
  function statusLabel(status) {
    return ({ queued: 'Starting', preparing: 'Preparing chapters', synthesizing: 'Narrating', ready: 'Ready', failed: 'Failed', cancelled: 'Cancelled' })[status] || String(status || '');
  }
  function chapterStatusLabel(ch) {
    var st = String(ch && ch.status || '');
    if (st === 'ready') return fmtLong(ch.duration_sec);
    if (st === 'adapting') return 'Shaping study edition';
    if (st === 'synthesizing') return 'Narrating';
    if (st === 'failed') return 'Needs retry';
    return 'Waiting';
  }
  function initials(title) {
    var words = safeText(title).split(/\s+/).filter(function (w) { return /[A-Za-z0-9\u00C0-\uFFFF]/.test(w); });
    if (!words.length) return 'A';
    return words.slice(0, 2).map(function (w) { return w.charAt(0).toUpperCase(); }).join('');
  }
  function isActiveBook(book) { return !!book && ['queued', 'preparing', 'synthesizing'].indexOf(String(book.status)) >= 0; }
  function chapterByIdx(book, idx) {
    var list = (book && Array.isArray(book.chapters)) ? book.chapters : [];
    for (var i = 0; i < list.length; i++) if (Number(list[i].idx) === Number(idx)) return list[i];
    return null;
  }
  function readyChapters(book) {
    return ((book && Array.isArray(book.chapters)) ? book.chapters : []).filter(function (c) { return c.status === 'ready' && c.audio_url; });
  }
  function firstReadyIndex(book) { var r = readyChapters(book); return r.length ? Number(r[0].idx) : null; }
  function nextReadyIndex(book, idx) {
    var r = readyChapters(book);
    for (var i = 0; i < r.length; i++) if (Number(r[i].idx) > Number(idx)) return Number(r[i].idx);
    return null;
  }
  function languageLabel(code) {
    var list = (state.caps && Array.isArray(state.caps.languages)) ? state.caps.languages : [];
    for (var i = 0; i < list.length; i++) if (list[i].code === code) return list[i].label || code;
    return String(code || 'English');
  }
  function voiceLabel(book) {
    var id = String(book && book.voice || '');
    if (!id) return '';
    var list = (state.caps && Array.isArray(state.caps.voices)) ? state.caps.voices : [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i].label || id;
    return id;
  }
  function languagePacks() {
    var list = (state.caps && Array.isArray(state.caps.languages)) ? state.caps.languages : [];
    var usable = list.filter(function (l) { return l && l.code && Array.isArray(l.voices) && l.voices.length; });
    if (usable.length) return usable;
    return [{ code: 'en', label: 'English', default_voice: 'Mia', voices: [{ id: 'Mia', label: 'Mia' }] }];
  }
  function currentPack() {
    var packs = languagePacks();
    for (var i = 0; i < packs.length; i++) if (packs[i].code === state.draft.language) return packs[i];
    return packs[0];
  }
  function ensureVoiceDefault() {
    var packs = languagePacks();
    var found = false;
    for (var i = 0; i < packs.length; i++) if (packs[i].code === state.draft.language) { found = true; break; }
    if (!found) state.draft.language = packs[0].code;
    var pack = currentPack();
    var voices = Array.isArray(pack.voices) ? pack.voices : [];
    var valid = false;
    for (var j = 0; j < voices.length; j++) if (voices[j].id === state.draft.voice) { valid = true; break; }
    if (!valid) state.draft.voice = String(pack.default_voice || (voices[0] && voices[0].id) || '');
  }

  /* ── Loading and polling ────────────────────────────────────────────── */
  function loadAudiobooksPage() {
    if (state.loading) return;
    state.loading = true;
    state.error = '';
    if (!state.loaded) renderPage();
    var seq = ++state.loadSeq;
    Promise.all([
      apiJson('/api/audiobooks?limit=60', { cache: 'no-store' }),
      apiJson('/api/documents?limit=100', { cache: 'no-store' })
    ]).then(function (pair) {
      if (seq !== state.loadSeq) return;
      var res = pair[0], docsRes = pair[1];
      if (!res.ok || !res.data || !res.data.ok) {
        throw new Error(apiError(res.data, 'Could not load your audiobooks.'));
      }
      state.books = Array.isArray(res.data.books) ? res.data.books : [];
      if (res.data.capabilities) state.caps = res.data.capabilities;
      ensureVoiceDefault();
      if (docsRes.ok && docsRes.data && docsRes.data.ok && Array.isArray(docsRes.data.documents)) {
        state.docs = docsRes.data.documents.map(function (d) {
          return { id: d.id, filename: d.filename || 'Document', chars: Number(d.chars) || 0, format: d.format || '' };
        });
      }
      state.docsLoaded = true;
      state.loaded = true;
      state.loading = false;
      scheduleAllActive();
      if (state.view === 'player' && state.detail) {
        var match = null;
        for (var i = 0; i < state.books.length; i++) if (state.books[i].id === state.detail.id) { match = state.books[i]; break; }
        if (!match) { stopAudioAndClear(); state.detail = null; state.view = 'library'; }
      }
    }).catch(function (e) {
      if (seq !== state.loadSeq) return;
      state.loading = false;
      state.error = (e && e.message) ? String(e.message) : 'Could not load your audiobooks.';
    }).then(function () {
      if (seq !== state.loadSeq) return;
      if (document.body && document.body.dataset.page === 'audiobooks') renderPage();
    });
  }

  function scheduleAllActive() {
    state.books.forEach(function (b) { if (isActiveBook(b)) schedulePoll(b.id); });
  }
  function schedulePoll(bookId) {
    if (bookId == null || state.pollTimers[bookId]) return;
    state.pollTimers[bookId] = setTimeout(function () {
      state.pollTimers[bookId] = null;
      // Poll only while the Audiobooks page is open; returning to the page reloads and reschedules.
      if (!document.body || document.body.dataset.page !== 'audiobooks') return;
      apiJson('/api/audiobooks/' + encodeURIComponent(String(bookId)), { cache: 'no-store' }).then(function (res) {
        if (!res.ok || !res.data || !res.data.ok || !res.data.book) {
          state.pollFails[bookId] = (state.pollFails[bookId] || 0) + 1;
          if (state.pollFails[bookId] < 20) schedulePoll(bookId);
          return;
        }
        state.pollFails[bookId] = 0;
        var book = res.data.book;
        upsertBook(book);
        onBookUpdate(book);
        if (isActiveBook(book)) schedulePoll(bookId);
      }).catch(function () {
        state.pollFails[bookId] = (state.pollFails[bookId] || 0) + 1;
        if (state.pollFails[bookId] < 20) schedulePoll(bookId);
      });
    }, 1500);
  }
  function upsertBook(book) {
    if (!book || book.id == null) return;
    var found = false;
    for (var i = 0; i < state.books.length; i++) {
      if (state.books[i].id === book.id) {
        var merged = book;
        if (!Array.isArray(merged.chapters) && Array.isArray(state.books[i].chapters)) merged = Object.assign({}, book, { chapters: state.books[i].chapters });
        state.books[i] = merged;
        found = true;
        break;
      }
    }
    if (!found && !state.detail) state.books.unshift(book);
    else if (!found) {
      // Keep a newly created open book in the library list too.
      var exists = state.books.some(function (b) { return b.id === book.id; });
      if (!exists) state.books.unshift(book);
    }
  }
  function onBookUpdate(book) {
    if (!book) return;
    if (state.detail && state.detail.id === book.id) {
      var wasWaiting = state.audioChapter == null || !state.audioPreparedIndex && state.audioPreparedBook !== book.id;
      state.detail = book;
      if (state.audioChapter == null || !chapterByIdx(book, state.audioChapter) || chapterByIdx(book, state.audioChapter).status !== 'ready') {
        var first = firstReadyIndex(book);
        if (first != null && state.audioPreparedBook !== book.id + ':' + first) {
          state.audioChapter = first;
          state.audioTime = 0;
          state.audioDuration = Number((chapterByIdx(book, first) || {}).duration_sec) || 0;
          if (state.view === 'player' && document.body && document.body.dataset.page === 'audiobooks') {
            prepareChapterAudio(first, 0, false);
            if (isActiveBook(book)) schedulePoll(book.id);
            return;
          }
        }
      } else if (state.audioChapter != null && state.audioPreparedBook !== book.id + ':' + state.audioChapter) {
        var cur = chapterByIdx(book, state.audioChapter);
        if (cur && cur.status === 'ready' && cur.audio_url && state.view === 'player') {
          prepareChapterAudio(state.audioChapter, state.audioTime, false);
          if (isActiveBook(book)) schedulePoll(book.id);
          return;
        }
      }
      if (state.view === 'player' && document.body && document.body.dataset.page === 'audiobooks') {
        refreshPlayerSections();
        var dc = chapterByIdx(book, state.chapterDetailIdx);
        if (dc && dc.status === 'ready' && (!state.chapterDetail || !state.chapterDetail.narration_text) && !state.chapterDetailLoading) {
          fetchChapterDetail(state.chapterDetailIdx, true);
        }
      }
      if (wasWaiting && false) return;
    } else {
      renderBookList();
    }
  }

  /* ── Render: page shell ─────────────────────────────────────────────── */
  function renderPage() {
    var page = host();
    if (!page || !document.body || document.body.dataset.page !== 'audiobooks') return;
    var active = document.activeElement;
    var preserveId = (active && page.contains(active) && active.id) ? active.id : '';
    page.textContent = '';
    if (!state.loaded && (state.loading || !state.error)) {
      var hd0 = elm('header', 'page-head');
      var hm0 = elm('div', 'page-head-main');
      hm0.appendChild(elm('h1', 'page-title', 'Audiobooks'));
      hm0.appendChild(elm('p', 'page-sub', 'Turn a PDF, Word file or any text into a narrated audiobook. Listen chapter by chapter or download it.'));
      hd0.appendChild(hm0);
      page.appendChild(hd0);
      var box0 = elm('div', 'ab-loading', 'Opening Audiobooks...');
      box0.setAttribute('role', 'status');
      page.appendChild(box0);
      return;
    }
    if (!state.loaded && state.error) {
      var hdE = elm('header', 'page-head');
      var hmE = elm('div', 'page-head-main');
      hmE.appendChild(elm('h1', 'page-title', 'Audiobooks'));
      hdE.appendChild(hmE);
      page.appendChild(hdE);
      var errBox = elm('div', 'ab-panel');
      errBox.appendChild(elm('p', 'ab-status is-error', state.error));
      errBox.appendChild(mkBtn('Try again', 'pg-btn is-primary', function () { state.error = ''; loadAudiobooksPage(); }));
      page.appendChild(errBox);
      return;
    }
    var sub = 'Turn a PDF, Word file or any text into a narrated audiobook. Listen chapter by chapter or download it.';
    if (typeof pageHeader === 'function') {
      page.appendChild(pageHeader('audiobooks', 'Audiobooks', 'Audiobooks', sub, [
        { label: 'Refresh', cls: 'pg-btn', id: 'abRefreshBtn', onClick: function () { loadAudiobooksPage(); } }
      ]));
    } else {
      var head = elm('header', 'page-head');
      var hm = elm('div', 'page-head-main');
      hm.appendChild(elm('h1', 'page-title', 'Audiobooks'));
      hm.appendChild(elm('p', 'page-sub', sub));
      head.appendChild(hm);
      page.appendChild(head);
    }
    if (state.view === 'player' && state.detail) {
      page.appendChild(buildPlayer());
      refreshPlayerSections({ rebuildTransport: true });
    } else {
      page.appendChild(buildStudio());
      renderBookList();
      updateEstimate();
    }
    var again = preserveId ? document.getElementById(preserveId) : null;
    if (again) { try { again.focus({ preventScroll: true }); } catch (e) {} }
  }

  /* ── Render: create panel and library ───────────────────────────────── */
  function buildStudio() {
    var studio = elm('div', 'ab-studio');
    studio.appendChild(buildCreatePanel());
    var col = elm('section', 'ab-library-col');
    var lh = elm('div', 'ab-library-head');
    var lhMain = elm('div', '');
    lhMain.appendChild(elm('h2', '', 'Your audiobooks'));
    var sub = elm('p', 'ab-library-sub', '');
    sub.id = 'abLibSub';
    lhMain.appendChild(sub);
    lh.appendChild(lhMain);
    col.appendChild(lh);
    var list = elm('div', 'ab-books');
    list.id = 'abBookList';
    col.appendChild(list);
    studio.appendChild(col);
    return studio;
  }

  function updateEstimate() {
    var el = document.getElementById('abEstimate');
    if (!el) return;
    var chars = 0, note = '';
    if (state.draft.tab === 'text') {
      chars = state.draft.text.length;
      note = 'About ' + fmtLong(chars / 15) + ' of listening.';
    } else if (state.draft.tab === 'document') {
      var doc = null;
      for (var i = 0; i < state.docs.length; i++) if (state.docs[i].id === state.draft.docId) { doc = state.docs[i]; break; }
      chars = doc ? Number(doc.chars) || 0 : 0;
      note = doc ? ('About ' + fmtLong(chars / 15) + ' of listening from ' + fmtCount(chars) + ' shelf characters.') : 'Choose a saved source to see its estimated listening time.';
    } else {
      note = state.draft.file ? 'Extracts the full text and splits it into chapters automatically.' : 'PDF, Word, EPUB, slides, spreadsheets, HTML or plain text.';
    }
    el.textContent = note;
    var count = document.getElementById('abTextCount');
    if (count) {
      var c = state.draft.text.length;
      count.textContent = c ? (fmtCount(c) + ' characters') : '';
    }
  }

  function buildCreatePanel() {
    var d = state.draft;
    var panel = elm('aside', 'ab-panel');
    panel.appendChild(elm('span', 'ab-kicker', 'Create'));
    panel.appendChild(elm('h2', '', 'Turn a source into an audiobook'));
    panel.appendChild(elm('p', 'ab-panel-sub', 'Upload a document, paste any text or pick a saved source. Zivo narrates it chapter by chapter in a natural voice.'));
    var tabs = elm('div', 'ab-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Audiobook source');
    [['file', 'Upload file'], ['text', 'Paste text'], ['document', 'From Sources']].forEach(function (item) {
      var on = d.tab === item[0];
      var b = elm('button', 'ab-tab' + (on ? ' is-active' : ''), item[1]);
      b.type = 'button';
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.onclick = function () {
        if (state.createBusy) return;
        state.draft.tab = item[0];
        state.createError = '';
        renderPage();
      };
      tabs.appendChild(b);
    });
    panel.appendChild(tabs);

    if (d.tab === 'file') {
      var fileWrap = elm('div', 'ab-group');
      fileWrap.style.marginTop = '0';
      fileWrap.style.paddingTop = '0';
      fileWrap.style.borderTop = '0';
      var input = elm('input');
      input.type = 'file';
      input.id = 'abFileInput';
      input.accept = '.pdf,.docx,.txt,.md,.epub,.pptx,.xlsx,.xls,.html,.htm,.csv,.json,image/*';
      input.style.position = 'absolute';
      input.style.width = '1px';
      input.style.height = '1px';
      input.style.opacity = '0';
      input.setAttribute('aria-label', 'Choose a file to narrate');
      input.onchange = function () {
        var f = (input.files && input.files[0]) || null;
        state.draft.file = f;
        state.draft.fileName = f ? f.name : '';
        state.createError = '';
        renderPage();
      };
      fileWrap.appendChild(input);
      var row = elm('div', 'ab-file-row');
      row.appendChild(mkBtn(d.fileName ? 'Choose another file' : 'Choose a file', 'pg-btn', function () { input.click(); }, { id: 'abChooseFileBtn' }));
      fileWrap.appendChild(row);
      var fname = elm('p', 'ab-file-name', d.fileName ? ('Selected: ' + d.fileName) : 'No file selected yet.');
      fname.id = 'abFileName';
      fileWrap.appendChild(fname);
      var ups = state.caps && Number(state.caps.upload_max_bytes);
      var maxMb = ups ? Math.round(ups / (1024 * 1024)) : 300;
      fileWrap.appendChild(elm('p', 'ab-hint', 'PDF, Word, EPUB, slides, spreadsheets, HTML, plain text or a clear scan. Up to ' + maxMb + ' MB.'));
      panel.appendChild(fileWrap);
    } else if (d.tab === 'text') {
      var textField = elm('div', 'ab-field');
      var tl = elm('label', '', 'Text to narrate');
      tl.setAttribute('for', 'abTextInput');
      textField.appendChild(tl);
      var ta = elm('textarea', 'ab-textarea');
      ta.id = 'abTextInput';
      ta.value = d.text;
      ta.placeholder = 'Paste an article, lecture notes, a chapter or a whole book.';
      ta.oninput = function () { state.draft.text = ta.value; state.createError = ''; updateEstimate(); };
      textField.appendChild(ta);
      var tcount = elm('p', 'ab-hint', '');
      tcount.id = 'abTextCount';
      textField.appendChild(tcount);
      panel.appendChild(textField);
    } else {
      var docField = elm('div', 'ab-field');
      var dl = elm('label', '', 'Saved source');
      dl.setAttribute('for', 'abDocSelect');
      docField.appendChild(dl);
      var sel = elm('select', 'ab-select');
      sel.id = 'abDocSelect';
      var opt0 = elm('option', '', state.docs.length ? 'Choose a source...' : 'No saved sources yet');
      opt0.value = '';
      sel.appendChild(opt0);
      state.docs.forEach(function (doc) {
        var o = elm('option', '', (doc.filename || 'Document') + ' (' + fmtCount(doc.chars) + ' characters)');
        o.value = doc.id;
        if (String(doc.id) === String(d.docId)) o.selected = true;
        sel.appendChild(o);
      });
      sel.onchange = function () { state.draft.docId = sel.value; state.createError = ''; updateEstimate(); };
      docField.appendChild(sel);
      panel.appendChild(docField);
      panel.appendChild(elm('p', 'ab-hint', 'Shelf documents keep up to 200,000 characters. For a full-length book, upload the file on the Upload file tab.'));
    }

    var titleField = elm('div', 'ab-field');
    var titleLabel = elm('label', '', 'Audiobook title (optional)');
    titleLabel.setAttribute('for', 'abTitleInput');
    titleField.appendChild(titleLabel);
    var ti = elm('input', 'ab-input');
    ti.id = 'abTitleInput';
    ti.type = 'text';
    ti.maxLength = 120;
    ti.value = d.title;
    ti.placeholder = 'Defaults to the document title';
    ti.oninput = function () { state.draft.title = ti.value; state.createError = ''; };
    titleField.appendChild(ti);
    panel.appendChild(titleField);

    var modeGroup = elm('div', 'ab-group');
    var mgHead = elm('div', 'ab-group-head');
    mgHead.appendChild(elm('span', 'ab-group-title', 'Narration style'));
    mgHead.appendChild(elm('span', 'ab-group-note', 'How Zivo reads it'));
    modeGroup.appendChild(mgHead);
    var modeGrid = elm('div', 'ab-mode-grid');
    var modes = (state.caps && Array.isArray(state.caps.modes) && state.caps.modes.length) ? state.caps.modes : [
      { id: 'verbatim', label: 'Read as written', description: 'Faithful narration of the cleaned text.' },
      { id: 'study', label: 'Study edition', description: 'Adds a short intro, spoken recap, key terms and one quick check per chapter.' }
    ];
    modes.forEach(function (m) {
      var on = String(d.mode) === String(m.id);
      var b = elm('button', 'ab-mode' + (on ? ' is-active' : ''));
      b.type = 'button';
      b.id = 'abMode_' + m.id;
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.appendChild(elm('b', '', m.label || modeLabel(m.id)));
      b.appendChild(elm('small', '', m.description || ''));
      b.onclick = function () {
        if (state.createBusy) return;
        state.draft.mode = String(m.id);
        state.createError = '';
        renderPage();
      };
      modeGrid.appendChild(b);
    });
    modeGroup.appendChild(modeGrid);

    var voiceRow = elm('div', 'ab-voice-row');
    voiceRow.style.marginTop = '10px';
    var langField = elm('div', 'ab-field');
    langField.style.marginBottom = '0';
    var ll = elm('label', '', 'Language');
    ll.setAttribute('for', 'abLangSelect');
    langField.appendChild(ll);
    var langSel = elm('select', 'ab-select');
    langSel.id = 'abLangSelect';
    languagePacks().forEach(function (p) {
      var o = elm('option', '', p.label || p.code);
      o.value = p.code;
      if (p.code === d.language) o.selected = true;
      langSel.appendChild(o);
    });
    langSel.onchange = function () {
      state.draft.language = langSel.value;
      state.draft.voice = '';
      ensureVoiceDefault();
      state.createError = '';
      renderPage();
    };
    langField.appendChild(langSel);
    voiceRow.appendChild(langField);
    var voiceField = elm('div', 'ab-field');
    voiceField.style.marginBottom = '0';
    var vl = elm('label', '', 'Voice');
    vl.setAttribute('for', 'abVoiceSelect');
    voiceField.appendChild(vl);
    var voiceSel = elm('select', 'ab-select');
    voiceSel.id = 'abVoiceSelect';
    var pack = currentPack();
    (pack.voices || []).forEach(function (v) {
      var o = elm('option', '', v.label || v.id);
      o.value = v.id;
      if (v.id === d.voice) o.selected = true;
      voiceSel.appendChild(o);
    });
    voiceSel.onchange = function () { state.draft.voice = voiceSel.value; state.createError = ''; };
    voiceField.appendChild(voiceSel);
    voiceRow.appendChild(voiceField);
    modeGroup.appendChild(voiceRow);
    panel.appendChild(modeGroup);

    var est = elm('p', 'ab-estimate', '');
    est.id = 'abEstimate';
    panel.appendChild(est);

    var createRow = elm('div', 'ab-create-row');
    var createBtn = elm('button', 'pg-btn is-primary', '');
    createBtn.type = 'button';
    createBtn.id = 'abCreateBtn';
    createBtn.disabled = !!state.createBusy;
    createBtn.appendChild(elm('span', '', state.createBusy ? 'Preparing your audiobook...' : 'Create audiobook'));
    createBtn.onclick = createFromDraft;
    createRow.appendChild(createBtn);
    panel.appendChild(createRow);

    var status = elm('p', 'ab-status' + (state.createError ? ' is-error' : ''), state.createError || state.createStatus || '');
    status.id = 'abCreateStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    panel.appendChild(status);
    if (state.caps && state.caps.available === false) {
      var un = elm('p', 'ab-status is-error', 'Audiobook narration is unavailable right now. Check back soon.');
      un.id = 'abUnavailableNote';
      panel.appendChild(un);
    }
    updateEstimate();
    return panel;
  }

  function createFromDraft() {
    if (state.createBusy) return;
    var d = state.draft;
    var title = String(d.title || '').trim();
    var mode = d.mode || 'verbatim';
    var language = d.language || 'en';
    var voice = d.voice || '';
    state.createError = '';
    if (d.tab === 'text' && String(d.text || '').trim().length < 40) {
      state.createError = 'Add a few sentences of text to narrate.';
      renderPage();
      return;
    }
    if (d.tab === 'file' && !d.file) {
      state.createError = 'Choose a file to narrate first.';
      renderPage();
      return;
    }
    if (d.tab === 'document' && !d.docId) {
      state.createError = 'Choose a saved source first.';
      renderPage();
      return;
    }
    state.createBusy = true;
    state.createError = '';
    state.createStatus = d.tab === 'file' ? 'Uploading and reading your file...' : 'Preparing your chapters...';
    renderPage();
    var req;
    if (d.tab === 'file') {
      var qs = new URLSearchParams();
      qs.set('filename', d.file.name || 'file');
      qs.set('mime', d.file.type || '');
      qs.set('mode', mode);
      qs.set('language', language);
      if (voice) qs.set('voice', voice);
      if (title) qs.set('title', title);
      req = apiJson('/api/audiobooks/upload?' + qs.toString(), {
        method: 'POST',
        headers: { 'Content-Type': d.file.type || 'application/octet-stream' },
        body: d.file
      });
    } else {
      var payload = { source_kind: d.tab === 'text' ? 'text' : 'document', mode: mode, language: language, title: title };
      if (voice) payload.voice = voice;
      if (d.tab === 'text') payload.text = d.text;
      else payload.document_id = d.docId;
      req = apiJson('/api/audiobooks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }
    req.then(function (res) {
      state.createBusy = false;
      state.createStatus = '';
      if (!res.ok || !res.data || !res.data.ok) {
        state.createError = apiError(res.data, 'Could not create that audiobook.');
        toastMsg(state.createError);
        renderPage();
        return;
      }
      var book = res.data.book || null;
      if (book) { upsertBook(book); schedulePoll(book.id); }
      state.draft.text = '';
      state.draft.file = null;
      state.draft.fileName = '';
      state.draft.title = '';
      state.createError = '';
      toastMsg('Audiobook started. You can listen as chapters finish.');
      if (book && book.id != null) openBook(book.id);
      else renderPage();
    }).catch(function () {
      state.createBusy = false;
      state.createStatus = '';
      state.createError = 'Could not create that audiobook. Check your connection and try again.';
      toastMsg(state.createError);
      renderPage();
    });
  }

  function renderBookList() {
    var list = document.getElementById('abBookList');
    if (!list) return;
    var sub = document.getElementById('abLibSub');
    if (sub) {
      var active = state.books.filter(isActiveBook).length;
      sub.textContent = state.books.length
        ? (state.books.length + (state.books.length === 1 ? ' audiobook' : ' audiobooks') + (active ? ' - ' + active + ' in progress' : ''))
        : 'Nothing narrated yet. Start with the first one.';
    }
    list.textContent = '';
    list.className = state.books.length ? 'ab-books' : '';
    if (!state.books.length) {
      var empty = elm('div', 'ab-empty');
      var artFrame = elm('div', 'zivo-empty-art-frame');
      artFrame.setAttribute('aria-hidden', 'true');
      var artImg = document.createElement('img');
      artImg.src = '/site/assets/tools/audiobooks.svg';
      artImg.alt = '';
      artImg.decoding = 'async';
      artFrame.appendChild(artImg);
      empty.appendChild(artFrame);
      empty.appendChild(elm('b', '', 'No audiobooks yet'));
      empty.appendChild(elm('p', '', 'Upload a PDF or Word file, paste any text or pick a source, then press Create audiobook. Your chapters appear here as they are narrated.'));
      list.appendChild(empty);
      return;
    }
    state.books.forEach(function (book) { list.appendChild(buildBookCard(book)); });
  }

  function buildBookCard(book) {
    var card = elm('article', 'ab-book');
    card.dataset.bookId = String(book.id);
    var top = elm('div', 'ab-book-top');
    top.appendChild(elm('div', 'ab-cover' + (book.mode === 'study' ? ' is-study' : ''), initials(book.title)));
    var main = elm('div', 'ab-book-main');
    main.appendChild(elm('h3', 'ab-book-title', safeText(book.title || 'Audiobook')));
    var meta = elm('p', 'ab-book-meta', '');
    var metaParts = [modeLabel(book.mode)];
    if (book.author) metaParts.push(book.author);
    else if (book.source_label) metaParts.push(book.source_label);
    meta.textContent = metaParts.join(' - ');
    main.appendChild(meta);
    var badges = elm('div', 'ab-badges');
    var stCls = book.status === 'ready' ? 'is-ready' : (book.status === 'failed' || book.status === 'cancelled' ? 'is-failed' : (isActiveBook(book) ? 'is-active' : ''));
    badges.appendChild(elm('span', 'ab-badge' + (stCls ? ' ' + stCls : ''), statusLabel(book.status)));
    if (book.mode === 'study') badges.appendChild(elm('span', 'ab-badge is-study', 'Study edition'));
    main.appendChild(badges);
    top.appendChild(main);
    card.appendChild(top);
    var metaRow = elm('div', 'ab-book-meta-row');
    var readyCount = Number(book.ready_chapters) || 0;
    var totalCount = Number(book.total_chapters) || 0;
    var dur = Number(book.duration_sec) > 0 ? Number(book.duration_sec) : Number(book.estimated_duration_sec) || 0;
    metaRow.appendChild(elm('span', '', fmtLong(dur) + (totalCount ? ' - ' + readyCount + ' of ' + totalCount + (totalCount === 1 ? ' chapter' : ' chapters') : '')));
    metaRow.appendChild(elm('span', '', isActiveBook(book) ? (Number(book.progress) || 0) + '%' : (book.status === 'ready' ? 'Ready' : '')));
    card.appendChild(metaRow);
    if (isActiveBook(book) || book.status === 'failed') {
      var bar = elm('div', 'ab-bar');
      var fill = elm('div', 'ab-bar-fill');
      fill.style.width = Math.max(0, Math.min(100, Number(book.progress) || 0)) + '%';
      bar.appendChild(fill);
      card.appendChild(bar);
    }
    if (book.status === 'failed' && book.error) card.appendChild(elm('p', 'ab-book-error', safeText(book.error)));
    var acts = elm('div', 'ab-book-actions');
    var openLabel = book.status === 'ready' ? 'Listen' : 'Open';
    acts.appendChild(mkBtn(openLabel, 'pg-btn is-primary is-sm', function () { openBook(book.id); }, { ariaLabel: openLabel + ' ' + (book.title || 'audiobook') }));
    if (book.status === 'failed' || book.status === 'cancelled') {
      acts.appendChild(mkBtn('Retry', 'pg-btn is-sm', function () { retryBook(book.id); }, { ariaLabel: 'Retry ' + (book.title || 'audiobook') }));
    }
    if (state.deleteConfirmId === book.id) {
      acts.appendChild(mkBtn('Confirm delete', 'ab-btn-danger', function () { deleteBookNow(book.id); }, { ariaLabel: 'Confirm delete ' + (book.title || 'audiobook') }));
      acts.appendChild(mkBtn('Cancel', 'pg-btn is-sm', function () { state.deleteConfirmId = null; renderBookList(); if (state.view === 'player') refreshPlayerSections(); }));
    } else {
      acts.appendChild(mkBtn('Delete', 'pg-btn is-sm', function () { state.deleteConfirmId = book.id; renderBookList(); if (state.view === 'player') refreshPlayerSections(); }, { ariaLabel: 'Delete ' + (book.title || 'audiobook') }));
    }
    card.appendChild(acts);
    return card;
  }

  function retryBook(id) {
    apiJson('/api/audiobooks/' + encodeURIComponent(String(id)) + '/retry', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) { toastMsg(apiError(res.data, 'Could not continue that audiobook.')); return; }
      var book = res.data.book || null;
      if (book) {
        upsertBook(book);
        if (state.detail && state.detail.id === book.id) {
          state.detail = book;
          refreshPlayerSections();
        } else {
          renderBookList();
        }
        if (isActiveBook(book)) schedulePoll(book.id);
      }
      state.deleteConfirmId = null;
      toastMsg('Continuing narration from the next unfinished chapter.');
    }).catch(function () { toastMsg('Could not continue that audiobook.'); });
  }

  function stopAudioAndClear() {
    if (state.sleepTimer) { try { clearTimeout(state.sleepTimer); } catch (e) {} state.sleepTimer = null; }
    if (audioEl) {
      try { audioEl.pause(); } catch (e) {}
      try { audioEl.removeAttribute('src'); audioEl.load(); } catch (e) {}
    }
    state.playing = false;
    state.audioChapter = null;
    state.audioTime = 0;
    state.audioDuration = 0;
    state.audioTouched = false;
    state.audioPreparedBook = null;
    state.audioPreparedIndex = null;
    state.pendingStart = 0;
  }

  function deleteBookNow(id) {
    apiJson('/api/audiobooks/' + encodeURIComponent(String(id)), { method: 'DELETE' }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) { toastMsg(apiError(res.data, 'Could not delete that audiobook.')); return; }
      state.books = state.books.filter(function (b) { return b.id !== id; });
      if (state.pollTimers[id]) { try { clearTimeout(state.pollTimers[id]); } catch (e) {} delete state.pollTimers[id]; }
      state.deleteConfirmId = null;
      if (state.detail && state.detail.id === id) {
        stopAudioAndClear();
        state.detail = null;
        state.chapterDetail = null;
        state.chapterDetailIdx = null;
        state.view = 'library';
      }
      toastMsg('Audiobook deleted.');
      renderPage();
    }).catch(function () { toastMsg('Could not delete that audiobook.'); });
  }

  /* ── Render: player ─────────────────────────────────────────────────── */
  function openBook(id) {
    if (state.detail && state.view === 'player' && state.detail.id !== id) savePosition(true);
    var seq = ++state.openSeq;
    apiJson('/api/audiobooks/' + encodeURIComponent(String(id)), { cache: 'no-store' }).then(function (res) {
      if (seq !== state.openSeq) return;
      if (!res.ok || !res.data || !res.data.ok || !res.data.book) {
        toastMsg(apiError(res.data, 'Could not open that audiobook.'));
        return;
      }
      var book = res.data.book;
      stopAudioAndClear();
      state.detail = book;
      state.view = 'player';
      state.chapterDetail = null;
      state.chapterDetailIdx = null;
      state.chapterDetailLoading = false;
      state.checkPicks = {};
      state.deleteConfirmId = null;
      state.detailSeq++;
      upsertBook(book);
      var savedIdx = Number(book.chapter_index) || 0;
      var savedPos = Number(book.position_sec) || 0;
      var savedCh = chapterByIdx(book, savedIdx);
      var active = savedCh && savedCh.status === 'ready' ? savedCh : (readyChapters(book)[0] || null);
      state.audioChapter = active ? Number(active.idx) : null;
      state.audioTime = active ? (Number(active.idx) === savedIdx ? savedPos : 0) : 0;
      state.audioDuration = active ? Number(active.duration_sec) || 0 : 0;
      renderPage();
      if (active) prepareChapterAudio(Number(active.idx), state.audioTime, false);
      if (isActiveBook(book)) schedulePoll(book.id);
      if (typeof window !== 'undefined' && window.scrollTo) { try { window.scrollTo(0, 0); } catch (e) {} }
    }).catch(function () { toastMsg('Could not open that audiobook.'); });
  }

  function buildPlayer() {
    var wrap = elm('div', 'ab-player');
    var main = elm('section', 'ab-player-main');
    var top = elm('div', '');
    top.id = 'abPlayerTop';
    main.appendChild(top);
    var transport = elm('section', 'ab-transport');
    transport.id = 'abTransport';
    main.appendChild(transport);
    var chCard = elm('section', 'ab-section-card');
    var chHead = elm('div', 'ab-section-title');
    chHead.appendChild(elm('h3', '', 'Chapters'));
    var chCount = elm('span', '');
    chCount.id = 'abChapterCount';
    chHead.appendChild(chCount);
    chCard.appendChild(chHead);
    var chHost = elm('div', 'ab-chapters');
    chHost.id = 'abChapters';
    chCard.appendChild(chHost);
    main.appendChild(chCard);
    wrap.appendChild(main);
    var side = elm('aside', 'ab-player-side');
    var detailCard = elm('section', 'ab-section-card');
    var detailHost = elm('div', '');
    detailHost.id = 'abChapterDetailHost';
    detailCard.appendChild(detailHost);
    side.appendChild(detailCard);
    var dlCard = elm('section', 'ab-section-card');
    dlCard.id = 'abDownloadsCard';
    side.appendChild(dlCard);
    var danger = elm('div', 'ab-danger-zone');
    danger.id = 'abDangerZone';
    side.appendChild(danger);
    wrap.appendChild(side);
    return wrap;
  }

  function refreshPlayerSections(opts) {
    opts = opts || {};
    var book = state.detail;
    if (!book) return;
    renderPlayerTopInto(document.getElementById('abPlayerTop'));
    if (opts.rebuildTransport) buildTransport(document.getElementById('abTransport'));
    renderChaptersInto(document.getElementById('abChapters'));
    renderDownloadsInto(document.getElementById('abDownloadsCard'));
    renderDangerInto(document.getElementById('abDangerZone'));
    renderDetailInto(document.getElementById('abChapterDetailHost'));
    updateTransportUI();
  }

  function bookMetaLine(book) {
    var parts = [modeLabel(book.mode), languageLabel(book.language)];
    var v = voiceLabel(book);
    if (v) parts.push('Voice: ' + v);
    var dur = Number(book.duration_sec) > 0 ? Number(book.duration_sec) : Number(book.estimated_duration_sec) || 0;
    if (dur > 0) parts.push((Number(book.duration_sec) > 0 ? '' : 'About ') + fmtLong(dur));
    if (Number(book.total_chapters) > 0) parts.push(Number(book.total_chapters) + (Number(book.total_chapters) === 1 ? ' chapter' : ' chapters'));
    return parts.join(' - ');
  }

  function renderPlayerTopInto(hostEl) {
    if (!hostEl) return;
    var book = state.detail;
    if (!book) return;
    hostEl.textContent = '';
    var backRow = elm('div', '');
    backRow.style.marginBottom = '12px';
    var backBtn = elm('button', 'ab-back-btn', '');
    backBtn.type = 'button';
    backBtn.id = 'abBackBtn';
    backBtn.appendChild(svgSpan(ICON_BACK, 'ab-back-ico'));
    backBtn.lastChild.style.display = 'inline-flex';
    backBtn.lastChild.style.width = '16px';
    backBtn.lastChild.style.height = '16px';
    backBtn.appendChild(elm('span', '', 'All audiobooks'));
    backBtn.setAttribute('aria-label', 'Back to all audiobooks');
    backBtn.onclick = backToLibrary;
    backRow.appendChild(backBtn);
    hostEl.appendChild(backRow);

    var hero = elm('div', 'ab-player-hero');
    hero.appendChild(elm('div', 'ab-cover is-large' + (book.mode === 'study' ? ' is-study' : ''), initials(book.title)));
    var info = elm('div', 'ab-player-info');
    info.appendChild(elm('h2', 'ab-player-title', safeText(book.title || 'Audiobook')));
    info.appendChild(elm('p', 'ab-player-meta', bookMetaLine(book)));
    var badges = elm('div', 'ab-badges');
    var stCls = book.status === 'ready' ? 'is-ready' : (book.status === 'failed' || book.status === 'cancelled' ? 'is-failed' : 'is-active');
    badges.appendChild(elm('span', 'ab-badge ' + stCls, statusLabel(book.status)));
    if (book.mode === 'study') badges.appendChild(elm('span', 'ab-badge is-study', 'Study edition'));
    info.appendChild(badges);
    var ready = Number(book.ready_chapters) || 0;
    var total = Number(book.total_chapters) || 0;
    if (isActiveBook(book)) {
      var noteText = book.status === 'preparing'
        ? ('Shaping chapter ' + Math.min(total, ready + 1) + ' of ' + total + ' into a study edition...')
        : (book.status === 'queued' ? 'Waiting to start narration...' : ('Narrating chapter ' + Math.min(total, ready + 1) + ' of ' + total + '. Chapters play as soon as they finish.'));
      info.appendChild(elm('p', 'ab-player-note', noteText));
    } else if (book.status === 'ready') {
      info.appendChild(elm('p', 'ab-player-note', 'Every chapter is ready. Press play, pick any chapter or download the whole book.'));
    } else if (book.error) {
      info.appendChild(elm('p', 'ab-book-error', safeText(book.error)));
    }
    var prog = elm('div', 'ab-player-progress');
    var copy = elm('div', 'ab-progress-copy');
    copy.appendChild(elm('span', '', total ? (ready + ' of ' + total + (total === 1 ? ' chapter ready' : ' chapters ready')) : 'Preparing chapters'));
    copy.appendChild(elm('span', '', (Number(book.progress) || 0) + '%'));
    prog.appendChild(copy);
    var bar = elm('div', 'ab-bar');
    var fill = elm('div', 'ab-bar-fill');
    fill.id = 'abPlayerProgressFill';
    fill.style.width = Math.max(0, Math.min(100, Number(book.progress) || 0)) + '%';
    bar.appendChild(fill);
    prog.appendChild(bar);
    info.appendChild(prog);
    if (book.status === 'failed' || book.status === 'cancelled') {
      var retryRow = elm('div', '');
      retryRow.style.marginTop = '12px';
      retryRow.appendChild(mkBtn('Retry narration', 'pg-btn is-primary', function () { retryBook(book.id); }, { id: 'abRetryBtn' }));
      info.appendChild(retryRow);
    }
    hero.appendChild(info);
    hostEl.appendChild(hero);
  }

  function buildTransport(hostEl) {
    if (!hostEl) return;
    hostEl.textContent = '';
    var top = elm('div', 'ab-transport-top');
    var playBtn = elm('button', 'ab-play-btn');
    playBtn.type = 'button';
    playBtn.id = 'abPlayBtn';
    playBtn.setAttribute('aria-label', 'Play');
    playBtn.appendChild(svgSpan(ICON_PLAY));
    playBtn.onclick = togglePlay;
    top.appendChild(playBtn);
    var back15 = elm('button', 'ab-skip-btn', '-15s');
    back15.type = 'button';
    back15.id = 'abBack15';
    back15.setAttribute('aria-label', 'Skip back 15 seconds');
    back15.onclick = function () { seekBy(-15); };
    top.appendChild(back15);
    var fwd15 = elm('button', 'ab-skip-btn', '+15s');
    fwd15.type = 'button';
    fwd15.id = 'abFwd15';
    fwd15.setAttribute('aria-label', 'Skip forward 15 seconds');
    fwd15.onclick = function () { seekBy(15); };
    top.appendChild(fwd15);
    var now = elm('div', 'ab-transport-chapter');
    var nowTitle = elm('b', '', '');
    nowTitle.id = 'abNowTitle';
    now.appendChild(nowTitle);
    var nowSub = elm('span', '', '');
    nowSub.id = 'abNowSub';
    now.appendChild(nowSub);
    top.appendChild(now);
    hostEl.appendChild(top);

    var seekRow = elm('div', 'ab-seek-row');
    var cur = elm('span', 'ab-time', '0:00');
    cur.id = 'abCurTime';
    seekRow.appendChild(cur);
    var seek = elm('input', 'ab-seek');
    seek.type = 'range';
    seek.id = 'abSeek';
    seek.min = '0';
    seek.max = '1';
    seek.step = '0.1';
    seek.value = '0';
    seek.setAttribute('aria-label', 'Chapter position');
    seek.oninput = function () {
      state.seeking = true;
      var val = parseFloat(seek.value);
      if (!isFinite(val)) val = 0;
      if (audioEl && audioEl.getAttribute('src') && state.audioPreparedIndex === state.audioChapter) {
        try { audioEl.currentTime = val; } catch (e) {}
      }
      state.audioTime = val;
      var c = document.getElementById('abCurTime');
      if (c) c.textContent = fmtClock(val);
    };
    seek.onchange = function () {
      state.seeking = false;
      savePosition(true);
    };
    seekRow.appendChild(seek);
    var dur = elm('span', 'ab-time is-end', '0:00');
    dur.id = 'abDurTime';
    seekRow.appendChild(dur);
    hostEl.appendChild(seekRow);

    var opts = elm('div', 'ab-transport-options');
    var speedLabel = elm('label', 'ab-option', 'Speed');
    var speedSel = elm('select');
    speedSel.id = 'abSpeedSel';
    speedSel.setAttribute('aria-label', 'Playback speed');
    [['0.75', '0.75x'], ['1', '1x'], ['1.25', '1.25x'], ['1.5', '1.5x'], ['1.75', '1.75x'], ['2', '2x']].forEach(function (item) {
      var o = elm('option', '', item[1]);
      o.value = item[0];
      if (String(state.speed) === item[0]) o.selected = true;
      speedSel.appendChild(o);
    });
    speedSel.onchange = function () {
      var v = parseFloat(speedSel.value);
      state.speed = isFinite(v) && v > 0 ? v : 1;
      if (audioEl) audioEl.playbackRate = state.speed;
    };
    speedLabel.appendChild(speedSel);
    opts.appendChild(speedLabel);
    var sleepLabel = elm('label', 'ab-option', 'Sleep timer');
    var sleepSel = elm('select');
    sleepSel.id = 'abSleepSel';
    sleepSel.setAttribute('aria-label', 'Sleep timer');
    [['0', 'Off'], ['5', '5 min'], ['15', '15 min'], ['30', '30 min'], ['45', '45 min'], ['60', '60 min']].forEach(function (item) {
      var o = elm('option', '', item[1]);
      o.value = item[0];
      if (String(state.sleepMinutes) === item[0]) o.selected = true;
      sleepSel.appendChild(o);
    });
    sleepSel.onchange = function () {
      var mins = parseInt(sleepSel.value, 10) || 0;
      state.sleepMinutes = mins;
      if (state.sleepTimer) { try { clearTimeout(state.sleepTimer); } catch (e) {} state.sleepTimer = null; }
      if (mins > 0) {
        state.sleepTimer = setTimeout(function () {
          state.sleepTimer = null;
          if (audioEl) { try { audioEl.pause(); } catch (e) {} }
          state.sleepMinutes = 0;
          updateTransportUI();
          toastMsg('Sleep timer paused playback.');
        }, mins * 60000);
        toastMsg('Sleep timer set for ' + mins + ' minutes.');
      }
    };
    sleepLabel.appendChild(sleepSel);
    opts.appendChild(sleepLabel);
    hostEl.appendChild(opts);
  }

  function updateTransportUI() {
    var book = state.detail;
    if (!book) return;
    var playBtn = document.getElementById('abPlayBtn');
    var idx = state.audioChapter;
    var chapter = idx != null ? chapterByIdx(book, idx) : null;
    var ready = !!(chapter && chapter.status === 'ready' && chapter.audio_url);
    var hasAnyReady = readyChapters(book).length > 0;
    if (playBtn) {
      playBtn.disabled = !hasAnyReady;
      playBtn.setAttribute('aria-label', state.playing ? 'Pause' : 'Play');
      playBtn.title = state.playing ? 'Pause' : 'Play';
      playBtn.textContent = '';
      playBtn.appendChild(svgSpan(state.playing ? ICON_PAUSE : ICON_PLAY));
    }
    var b15 = document.getElementById('abBack15'); if (b15) b15.disabled = !ready;
    var f15 = document.getElementById('abFwd15'); if (f15) f15.disabled = !ready;
    var nowTitle = document.getElementById('abNowTitle');
    var nowSub = document.getElementById('abNowSub');
    if (nowTitle) nowTitle.textContent = ready ? (chapter.title || ('Chapter ' + (Number(idx) + 1))) : (hasAnyReady ? 'Choose a chapter' : 'Waiting for the first chapter');
    if (nowSub) {
      var subText = ready
        ? ('Chapter ' + (Number(idx) + 1) + ' of ' + (Number(book.total_chapters) || ((book.chapters || []).length || 1)) + (state.playing ? ' - Playing' : ' - Ready'))
        : (isActiveBook(book) ? (statusLabel(book.status) + '...') : 'No ready chapters yet');
      nowSub.textContent = subText;
    }
    var dur = Number(state.audioDuration) || (ready ? Number(chapter.duration_sec) || 0 : 0);
    if (audioEl && audioEl.getAttribute('src') && isFinite(audioEl.duration) && audioEl.duration > 0 && state.audioPreparedIndex === idx) dur = audioEl.duration;
    var cur = Math.max(0, Number(state.audioTime) || 0);
    if (cur > dur && dur > 0) cur = dur;
    var curEl = document.getElementById('abCurTime');
    var durEl = document.getElementById('abDurTime');
    var seekEl = document.getElementById('abSeek');
    if (curEl) curEl.textContent = fmtClock(cur);
    if (durEl) durEl.textContent = fmtClock(dur);
    if (seekEl) {
      seekEl.disabled = !ready;
      seekEl.max = String(dur > 0 ? dur : 1);
      if (!state.seeking) seekEl.value = String(Math.min(cur, dur > 0 ? dur : 1));
    }
    var speedSel = document.getElementById('abSpeedSel');
    if (speedSel) speedSel.value = String(state.speed);
    var sleepSel = document.getElementById('abSleepSel');
    if (sleepSel) sleepSel.value = String(state.sleepMinutes);
  }

  function updateTimeUI() {
    var curEl = document.getElementById('abCurTime');
    var durEl = document.getElementById('abDurTime');
    var seekEl = document.getElementById('abSeek');
    var t = state.audioTime;
    var d = state.audioDuration;
    if (curEl) curEl.textContent = fmtClock(t);
    if (durEl) durEl.textContent = fmtClock(d);
    if (seekEl && !state.seeking) {
      seekEl.max = String(d > 0 ? d : 1);
      seekEl.value = String(Math.min(t, d > 0 ? d : 1));
    }
  }

  function renderChaptersInto(hostEl) {
    if (!hostEl) return;
    var book = state.detail;
    hostEl.textContent = '';
    if (!book) return;
    var list = Array.isArray(book.chapters) ? book.chapters : [];
    var ready = readyChapters(book).length;
    var countEl = document.getElementById('abChapterCount');
    if (countEl) countEl.textContent = list.length ? (ready + ' of ' + list.length + ' ready') : '';
    if (!list.length) {
      hostEl.appendChild(elm('p', 'ab-detail-empty', 'Chapters appear here as soon as the source is split.'));
      return;
    }
    list.forEach(function (ch, pos) {
      var idx = Number(ch.idx) != null ? Number(ch.idx) : pos;
      var isReady = ch.status === 'ready' && ch.audio_url;
      var isCurrent = isReady && Number(state.audioChapter) === idx;
      var row = elm(isReady ? 'button' : 'div', 'ab-chapter-row' + (isCurrent ? ' is-current' : '') + (isReady ? '' : ' is-waiting'));
      if (isReady) {
        row.type = 'button';
        row.setAttribute('aria-label', (isCurrent ? 'Play or pause chapter ' : 'Play chapter ') + (idx + 1) + ' ' + (ch.title || ''));
        row.setAttribute('aria-current', isCurrent ? 'true' : 'false');
        row.onclick = function () {
          if (Number(state.audioChapter) === idx && state.audioPreparedIndex === idx && audioEl && audioEl.getAttribute('src')) togglePlay();
          else playChapter(idx, 0);
        };
      }
      row.appendChild(elm('span', 'ab-chapter-num', String(idx + 1)));
      var copy = elm('span', 'ab-chapter-copy');
      copy.appendChild(elm('b', '', safeText(ch.title || ('Chapter ' + (idx + 1)))));
      var small = chapterStatusLabel(ch);
      if (ch.has_study) small += ' - Study edition';
      copy.appendChild(elm('small', '', small));
      row.appendChild(copy);
      var st = elm('span', 'ab-chapter-state', isCurrent ? (state.playing ? 'Playing' : 'Selected') : (isReady ? 'Ready' : (ch.status === 'failed' ? 'Retry' : 'Narrating')));
      if (isReady && !isCurrent) st.textContent = '';
      row.appendChild(st);
      hostEl.appendChild(row);
    });
  }

  function renderDownloadsInto(hostEl) {
    if (!hostEl) return;
    var book = state.detail;
    hostEl.textContent = '';
    if (!book) return;
    var head = elm('div', 'ab-section-title');
    head.appendChild(elm('h3', '', 'Download'));
    var ready = readyChapters(book).length;
    var total = Number(book.total_chapters) || (book.chapters || []).length;
    head.appendChild(elm('span', '', (total && ready >= total) ? 'Whole book' : 'Not ready yet'));
    hostEl.appendChild(head);
    if (!(total > 0 && ready >= total)) {
      hostEl.appendChild(elm('p', 'ab-detail-empty', isActiveBook(book)
        ? 'Downloads unlock when every chapter is ready. You can already listen to the finished chapters above.'
        : 'Downloads are available once every chapter has been narrated.'));
      return;
    }
    var box = elm('div', 'ab-downloads');
    var m4b = elm('a', 'ab-download-link');
    m4b.href = '/api/audiobooks/' + encodeURIComponent(String(book.id)) + '/download?format=m4b';
    m4b.setAttribute('download', '');
    var lm = elm('span', '');
    lm.appendChild(elm('b', '', 'Audiobook file (.m4b)'));
    lm.appendChild(elm('small', '', 'One file with chapter markers for audiobook apps'));
    m4b.appendChild(lm);
    m4b.appendChild(elm('span', '', 'Download'));
    box.appendChild(m4b);
    var z = elm('a', 'ab-download-link');
    z.href = '/api/audiobooks/' + encodeURIComponent(String(book.id)) + '/download?format=zip';
    z.setAttribute('download', '');
    var lz = elm('span', '');
    lz.appendChild(elm('b', '', 'Chapter files (.zip)'));
    lz.appendChild(elm('small', '', 'One audio file per chapter'));
    z.appendChild(lz);
    z.appendChild(elm('span', '', 'Download'));
    box.appendChild(z);
    box.appendChild(elm('p', 'ab-hint', 'The file is assembled the first time you download. A long book can take a few minutes.'));
    hostEl.appendChild(box);
  }

  function renderDangerInto(hostEl) {
    if (!hostEl) return;
    var book = state.detail;
    hostEl.textContent = '';
    if (!book) return;
    if (state.deleteConfirmId === book.id) {
      hostEl.appendChild(mkBtn('Cancel', 'pg-btn is-sm', function () { state.deleteConfirmId = null; refreshPlayerSections(); }));
      hostEl.appendChild(mkBtn('Confirm delete', 'ab-btn-danger', function () { deleteBookNow(book.id); }));
      hostEl.style.gap = '8px';
    } else {
      hostEl.appendChild(mkBtn('Delete audiobook', 'ab-btn-danger', function () { state.deleteConfirmId = book.id; refreshPlayerSections(); }, { id: 'abDeleteBtn' }));
    }
  }

  function fetchChapterDetail(idx, silent) {
    var book = state.detail;
    if (!book) return;
    if (state.chapterDetailIdx === idx && state.chapterDetail && state.chapterDetail.narration_text && !silent) return;
    state.chapterDetailIdx = idx;
    state.chapterDetailLoading = true;
    if (!silent) {
      state.chapterDetail = null;
      renderDetailInto(document.getElementById('abChapterDetailHost'));
    }
    var seq = ++state.detailSeq;
    apiJson('/api/audiobooks/' + encodeURIComponent(String(book.id)) + '/chapters/' + encodeURIComponent(String(idx)), { cache: 'no-store' }).then(function (res) {
      if (seq !== state.detailSeq) return;
      if (Number(state.chapterDetailIdx) !== Number(idx)) return;
      state.chapterDetailLoading = false;
      if (res.ok && res.data && res.data.ok && res.data.chapter) state.chapterDetail = res.data.chapter;
      renderDetailInto(document.getElementById('abChapterDetailHost'));
    }).catch(function () {
      if (seq !== state.detailSeq) return;
      state.chapterDetailLoading = false;
      renderDetailInto(document.getElementById('abChapterDetailHost'));
    });
  }

  function renderDetailInto(hostEl) {
    if (!hostEl) return;
    hostEl.textContent = '';
    var book = state.detail;
    if (!book) return;
    var idx = state.chapterDetailIdx;
    var ch = idx != null ? chapterByIdx(book, idx) : null;
    if (state.chapterDetailLoading && !(state.chapterDetail && Number(state.chapterDetail.idx) === Number(idx))) {
      hostEl.appendChild(elm('p', 'ab-detail-empty', 'Loading chapter details...'));
      return;
    }
    if (!ch) {
      hostEl.appendChild(elm('p', 'ab-detail-empty', 'Choose a chapter to see its study guide and transcript.'));
      return;
    }
    var head = elm('div', 'ab-section-title');
    head.appendChild(elm('h3', '', 'Chapter ' + (Number(idx) + 1)));
    head.appendChild(elm('span', '', ch.status === 'ready' ? fmtLong(ch.duration_sec) : chapterStatusLabel(ch)));
    hostEl.appendChild(head);
    var detail = (state.chapterDetail && Number(state.chapterDetail.idx) === Number(idx)) ? state.chapterDetail : null;
    if (!detail) {
      if (ch.status !== 'ready') {
        hostEl.appendChild(elm('p', 'ab-detail-empty', ch.status === 'failed'
          ? 'This chapter needs a retry before its transcript appears.'
          : 'This chapter is still being narrated. Its transcript and study guide appear here when it is ready.'));
      } else {
        hostEl.appendChild(elm('p', 'ab-detail-empty', 'Could not load this chapter. Pick it again to retry.'));
      }
      return;
    }
    var study = (detail.study && typeof detail.study === 'object' && !Array.isArray(detail.study)) ? detail.study : {};
    if (study.fallback) {
      hostEl.appendChild(elm('p', 'ab-detail-empty', 'The study add-ons were not available for this chapter, so it was narrated as written.'));
    }
    if (safeText(study.intro)) {
      var introBlock = elm('div', 'ab-study-block');
      introBlock.appendChild(elm('h4', '', 'Chapter intro'));
      introBlock.appendChild(elm('p', '', study.intro));
      hostEl.appendChild(introBlock);
    }
    if (Array.isArray(study.key_terms) && study.key_terms.length) {
      var termsBlock = elm('div', 'ab-study-block');
      termsBlock.appendChild(elm('h4', '', 'Key terms'));
      var ul = elm('ul', 'ab-terms');
      study.key_terms.forEach(function (t) {
        if (!t || !t.term) return;
        var li = elm('li', '');
        li.appendChild(elm('b', '', t.term));
        li.appendChild(elm('span', '', t.definition || ''));
        ul.appendChild(li);
      });
      termsBlock.appendChild(ul);
      hostEl.appendChild(termsBlock);
    }
    if (safeText(study.recap)) {
      var recapBlock = elm('div', 'ab-study-block');
      recapBlock.appendChild(elm('h4', '', 'Recap'));
      recapBlock.appendChild(elm('p', '', study.recap));
      hostEl.appendChild(recapBlock);
    }
    if (study.check && typeof study.check === 'object' && Array.isArray(study.check.options) && study.check.options.length === 4) {
      var check = study.check;
      var key = String(book.id) + ':' + String(idx);
      var picked = Object.prototype.hasOwnProperty.call(state.checkPicks, key) ? state.checkPicks[key] : null;
      var answered = picked != null && picked >= 0 && picked < 4;
      var checkBlock = elm('div', 'ab-study-block');
      checkBlock.appendChild(elm('h4', '', 'Quick check'));
      checkBlock.appendChild(elm('p', 'ab-question', check.question || ''));
      var optWrap = elm('div', 'ab-check-opts');
      check.options.forEach(function (opt, oi) {
        var cls = 'ab-check-opt';
        if (answered && oi === Number(check.answer)) cls += ' is-correct';
        else if (answered && oi === Number(picked) && Number(picked) !== Number(check.answer)) cls += ' is-wrong';
        var b = elm('button', cls);
        b.type = 'button';
        b.disabled = answered;
        b.dataset.checkOpt = String(oi);
        b.appendChild(elm('span', 'ab-check-letter', LETTERS.charAt(oi)));
        b.appendChild(elm('span', '', opt));
        b.onclick = function () {
          state.checkPicks[key] = oi;
          renderDetailInto(hostEl);
        };
        optWrap.appendChild(b);
      });
      checkBlock.appendChild(optWrap);
      if (answered) {
        var correct = Number(check.answer) >= 0 && Number(check.answer) < 4;
        var feedback = picked === Number(check.answer) ? 'Correct. ' : 'Not quite. The answer is ' + LETTERS.charAt(correct ? Number(check.answer) : 0) + '. ';
        var why = elm('p', 'ab-check-why', feedback + safeText(check.explanation || ''));
        checkBlock.appendChild(why);
        var again = elm('button', 'ab-skip-btn', 'Try again');
        again.type = 'button';
        again.style.marginTop = '8px';
        again.setAttribute('aria-label', 'Reset quick check');
        again.onclick = function () { delete state.checkPicks[key]; renderDetailInto(hostEl); };
        checkBlock.appendChild(again);
      }
      hostEl.appendChild(checkBlock);
    }
    var narration = String(detail.narration_text || '').trim();
    if (narration) {
      var det = elm('details', 'ab-transcript');
      det.appendChild(elm('summary', '', 'Read the chapter transcript'));
      det.appendChild(elm('div', 'ab-transcript-body', narration));
      hostEl.appendChild(det);
    } else {
      hostEl.appendChild(elm('p', 'ab-detail-empty', 'This chapter is still being narrated. Its transcript will appear when it is ready.'));
    }
  }

  /* ── Audio playback ─────────────────────────────────────────────────── */
  function ensureAudio() {
    if (audioEl) return audioEl;
    audioEl = new Audio();
    audioEl.preload = 'metadata';
    audioEl.addEventListener('loadedmetadata', function () {
      var book = state.detail;
      if (!book) return;
      var dur = (isFinite(audioEl.duration) && audioEl.duration > 0) ? audioEl.duration : state.audioDuration;
      state.audioDuration = dur;
      if (state.pendingStart > 0) {
        var target = Math.min(state.pendingStart, Math.max(0, dur - 0.25));
        try { audioEl.currentTime = target; } catch (e) {}
        state.audioTime = target;
        state.pendingStart = 0;
      }
      audioEl.playbackRate = state.speed;
      updateTimeUI();
      updateTransportUI();
    });
    audioEl.addEventListener('timeupdate', function () {
      if (state.seeking) return;
      state.audioTime = audioEl.currentTime;
      if (isFinite(audioEl.duration) && audioEl.duration > 0) state.audioDuration = audioEl.duration;
      updateTimeUI();
      savePosition(false);
    });
    audioEl.addEventListener('play', function () {
      state.playing = true;
      state.audioTouched = true;
      updateTransportUI();
      renderChaptersInto(document.getElementById('abChapters'));
    });
    audioEl.addEventListener('pause', function () {
      // A pause event queued by the previous source can arrive after a new chapter
      // has already started playing; ignore it when the element is actually playing.
      if (!audioEl.paused) return;
      var was = state.playing;
      state.playing = false;
      updateTransportUI();
      renderChaptersInto(document.getElementById('abChapters'));
      if (was) savePosition(true);
    });
    audioEl.addEventListener('ended', function () {
      state.playing = false;
      var book = state.detail;
      savePosition(true, null);
      if (!book) return;
      var next = nextReadyIndex(book, state.audioChapter);
      if (next != null) {
        state.audioChapter = next;
        state.audioTime = 0;
        prepareChapterAudio(next, 0, true);
      } else {
        updateTransportUI();
        refreshPlayerSections();
      }
    });
    audioEl.addEventListener('error', function () {
      if (!audioEl || !audioEl.getAttribute('src')) return;
      state.playing = false;
      updateTransportUI();
      toastMsg('Could not play this chapter audio. Try pausing and pressing play again.');
    });
    return audioEl;
  }

  function prepareChapterAudio(idx, startAt, autoplay) {
    var book = state.detail;
    if (!book) return false;
    var ch = chapterByIdx(book, idx);
    if (!ch || ch.status !== 'ready' || !ch.audio_url) return false;
    var audio = ensureAudio();
    try { audio.pause(); } catch (e) {}
    state.playing = false;
    state.audioChapter = Number(idx);
    state.audioTime = Math.max(0, Number(startAt) || 0);
    state.audioDuration = Number(ch.duration_sec) || 0;
    state.pendingStart = state.audioTime;
    state.audioTouched = false;
    state.audioPreparedBook = book.id;
    state.audioPreparedIndex = Number(idx);
    audio.src = ch.audio_url;
    audio.load();
    audio.playbackRate = state.speed;
    fetchChapterDetail(Number(idx), true);
    refreshPlayerSections();
    savePosition(true);
    if (autoplay) {
      audio.play().catch(function () {
        state.playing = false;
        updateTransportUI();
      });
    }
    return true;
  }

  function playChapter(idx, startAt) {
    var book = state.detail;
    if (!book) return;
    var ch = chapterByIdx(book, idx);
    if (!ch || ch.status !== 'ready') {
      toastMsg('That chapter is still being narrated.');
      return;
    }
    prepareChapterAudio(Number(idx), Number(startAt) || 0, true);
  }

  function togglePlay() {
    var book = state.detail;
    if (!book) return;
    var idx = state.audioChapter;
    var ch = idx != null ? chapterByIdx(book, idx) : null;
    if (!ch || ch.status !== 'ready') {
      var first = firstReadyIndex(book);
      if (first == null) {
        toastMsg('Chapter 1 is still being narrated. It will appear here the moment it is ready.');
        return;
      }
      state.audioChapter = first;
      state.audioTime = 0;
      prepareChapterAudio(first, 0, true);
      return;
    }
    var audio = ensureAudio();
    var prepared = state.audioPreparedBook === book.id && Number(state.audioPreparedIndex) === Number(idx) && audio.getAttribute('src');
    if (!prepared) {
      prepareChapterAudio(Number(idx), state.audioTime, true);
      return;
    }
    if (audio.paused) {
      audio.playbackRate = state.speed;
      audio.play().catch(function () {
        state.playing = false;
        updateTransportUI();
        toastMsg('Could not start playback. Tap play once more.');
      });
    } else {
      savePosition(true);
      audio.pause();
    }
  }

  function seekBy(delta) {
    if (!audioEl || !audioEl.getAttribute('src') || state.audioPreparedBook !== (state.detail && state.detail.id)) return;
    var dur = (isFinite(audioEl.duration) && audioEl.duration > 0) ? audioEl.duration : state.audioDuration;
    var next = Math.max(0, Math.min(Math.max(0, dur), (audioEl.currentTime || 0) + Number(delta || 0)));
    try { audioEl.currentTime = next; } catch (e) {}
    state.audioTime = next;
    updateTimeUI();
  }

  function savePosition(force, opts) {
    var book = state.detail;
    if (!book || state.view !== 'player') return;
    if (state.audioChapter == null) return;
    var now = Date.now();
    if (!force && now - state.lastSavedAt < 5000) return;
    var audioReady = state.audioPreparedBook === book.id && state.audioPreparedIndex === state.audioChapter && audioEl && audioEl.getAttribute('src');
    if (!audioReady && !state.audioTouched) return;
    var pos = Math.max(0, Number(state.audioTime) || 0);
    var idx = Number(state.audioChapter) || 0;
    var minDelta = force ? 0.2 : 0.5;
    if (Number(book.chapter_index) === idx && Math.abs((Number(book.position_sec) || 0) - pos) < minDelta) return;
    state.lastSavedAt = now;
    book.chapter_index = idx;
    book.position_sec = Math.round(pos * 10) / 10;
    var body = JSON.stringify({ chapter_index: idx, position_sec: book.position_sec });
    try {
      apiJson('/api/audiobooks/' + encodeURIComponent(String(book.id)), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: body,
        keepalive: !!(opts && opts.keepalive)
      });
    } catch (e) {}
  }

  function backToLibrary() {
    savePosition(true);
    if (audioEl) { try { audioEl.pause(); } catch (e) {} }
    stopAudioAndClear();
    state.detail = null;
    state.chapterDetail = null;
    state.chapterDetailIdx = null;
    state.view = 'library';
    state.deleteConfirmId = null;
    state.detailSeq++;
    renderPage();
  }

  /* ── Global listeners and public hooks ──────────────────────────────── */
  window.addEventListener('pagehide', function () {
    if (state.detail && state.view === 'player' && state.audioTouched) savePosition(true, { keepalive: true });
  });
  window.addEventListener('beforeunload', function () {
    if (state.detail && state.view === 'player' && state.audioTouched) savePosition(true, { keepalive: true });
  });
  document.addEventListener('keydown', function (ev) {
    if (!document.body || document.body.dataset.page !== 'audiobooks') return;
    if (ev.key === ' ' && state.view === 'player' && state.detail) {
      var tag = (ev.target && ev.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button' || tag === 'a') return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
      ev.preventDefault();
      togglePlay();
    }
  });

  window.ZivoAudiobooks = {
    load: loadAudiobooksPage,
    open: openBook,
    back: backToLibrary,
    play: togglePlay,
    retry: retryBook,
    refresh: function () { return loadAudiobooksPage(); },
    state: function () {
      var d = state.detail;
      return {
        loaded: state.loaded, loading: state.loading, error: state.error, view: state.view,
        books: state.books.map(function (b) {
          return { id: b.id, title: b.title, mode: b.mode, status: b.status, total_chapters: b.total_chapters, ready_chapters: b.ready_chapters, duration_sec: b.duration_sec, estimated_duration_sec: b.estimated_duration_sec, progress: b.progress };
        }),
        draft: {
          tab: state.draft.tab, fileName: state.draft.fileName, hasFile: !!state.draft.file, text: state.draft.text,
          docId: state.draft.docId, title: state.draft.title, mode: state.draft.mode,
          language: state.draft.language, voice: state.draft.voice
        },
        caps: state.caps ? { available: state.caps.available, modes: state.caps.modes, languages: state.caps.languages } : null,
        docs: state.docs.slice(),
        createBusy: state.createBusy, createError: state.createError, createStatus: state.createStatus,
        book: d ? {
          id: d.id, title: d.title, mode: d.mode, status: d.status, error: d.error,
          total_chapters: d.total_chapters, ready_chapters: d.ready_chapters, duration_sec: d.duration_sec,
          progress: d.progress, chapters: (d.chapters || []).map(function (c) {
            return { idx: c.idx, title: c.title, status: c.status, duration_sec: c.duration_sec, audio_url: c.audio_url, has_study: c.has_study };
          })
        } : null,
        chapterDetailIdx: state.chapterDetailIdx,
        chapterDetail: state.chapterDetail ? { idx: state.chapterDetail.idx, title: state.chapterDetail.title, has_text: !!state.chapterDetail.narration_text, study: state.chapterDetail.study || {} } : null,
        audioChapter: state.audioChapter, audioTime: state.audioTime, audioDuration: state.audioDuration,
        playing: state.playing, speed: state.speed, sleepMinutes: state.sleepMinutes,
        preparedIndex: state.audioPreparedIndex, checkPicks: Object.assign({}, state.checkPicks),
        deleteConfirmId: state.deleteConfirmId
      };
    }
  };

  window.addEventListener('zivo-i18n-changed', function () {
    if (document.body && document.body.dataset.page === 'audiobooks') renderPage();
  });
  if (document.body && document.body.dataset.page === 'audiobooks') loadAudiobooksPage();
  document.addEventListener('DOMContentLoaded', function () {
    if (document.body && document.body.dataset.page === 'audiobooks' && !state.loaded && !state.loading) loadAudiobooksPage();
  });
})();
