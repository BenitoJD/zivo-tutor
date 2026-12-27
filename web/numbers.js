/* Zivo Number memory studio: 00-99 peg table, number story encoder, local drills and review seeding.
   Vanilla JS, defensive, DOM built with textContent (no inline HTML from user data). */
(function () {
  'use strict';

  var STORAGE_SET = 'zivo-numbers-set';
  var DEFAULT_LETTERS = { '0': 'O', '1': 'A', '2': 'B', '3': 'C', '4': 'D', '5': 'E', '6': 'S', '7': 'H', '8': 'G', '9': 'N' };
  var CHUNK_SIZES = [2, 4, 6, 8];
  var DRILL_MODES = [
    ['digit_to_peg', 'Number -> peg', 'See 48, type the character or its initials.'],
    ['peg_to_digit', 'Peg -> number', 'See the character and action, type the two digits.'],
    ['digit_to_letter', 'Digit -> letter', 'See one digit, type its secret-code letter.']
  ];

  var state = {
    loaded: false, loading: false, error: '',
    tab: 'pegs',
    sets: [], setId: null, defaultSetId: null, digitLetters: DEFAULT_LETTERS,
    pegs: [], pegsLoading: false,
    stories: [], storiesLoaded: false,
    capabilities: { ai_weave_available: false, tts_available: false },
    search: '',
    editingSlot: null, pegDraft: { slot: '', initials: '', character: '', action: '', note: '' },
    savingPeg: false,
    ui: {
      newSetOpen: false, newSetName: '', newSetCopy: 'default',
      renameOpen: false, renameName: '',
      confirmReset: false, confirmDelete: false,
      importStatus: '', importError: false
    },
    encode: {
      number: '', chunkSize: 4, busy: false,
      result: null, error: '', status: '', statusError: false,
      savedStoryId: null, savedTitle: '', savedSource: '', saving: false,
      weaving: false, jobId: '', editing: false, editTitle: '', editStory: ''
    },
    decode: { text: '', busy: false, result: null, error: '' },
    drill: { mode: 'digit_to_peg', current: null, answer: '', feedback: null, correct: 0, total: 0 },
    seedDirection: 'forward', seedBusy: false, seedStatus: '', seedError: false,
    review: { loaded: false, loading: false, total: 0, due: 0 },
    storyStatus: '', storyStatusError: false,
    storyConfirmId: null, storyBusyId: null, audio: null
  };

  function host() { return document.getElementById('pageNumbers'); }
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
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function toastMsg(msg) {
    try { if (typeof toast === 'function') toast(msg); } catch (e) {}
  }
  function errText(data, fallback) {
    if (data && data.error) return String(data.error);
    return fallback || 'Something went wrong.';
  }
  function requestJson(url, opts) {
    return fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, opts || {}))
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          return { ok: r.ok && d && d.ok !== false, status: r.status, data: d || {} };
        });
      })
      .catch(function (e) {
        return { ok: false, status: 0, data: { error: (e && e.message) ? String(e.message) : 'Network error' } };
      });
  }
  function cleanText(v) { return String(v == null ? '' : v).replace(/\s+/g, ' ').trim(); }
  function shortText(v, n) {
    var s = cleanText(v);
    return s.length > n ? s.slice(0, n - 3) + '...' : s;
  }
  function normWords(v) { return String(v == null ? '' : v).toLowerCase().replace(/[^0-9a-z]+/g, ''); }
  function normDigits(v) { return String(v == null ? '' : v).replace(/\D+/g, ''); }
  function currentSet() {
    for (var i = 0; i < state.sets.length; i++) if (state.sets[i].id === state.setId) return state.sets[i];
    return null;
  }
  function currentPeg(slot) {
    for (var i = 0; i < state.pegs.length; i++) if (state.pegs[i].slot === slot) return state.pegs[i];
    return null;
  }
  function initialsForSlot(slot) {
    return (state.digitLetters[String(slot).charAt(0)] || '') + (state.digitLetters[String(slot).charAt(1)] || '');
  }
  function timeLabel(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    try {
      var today = new Date();
      if (d.toDateString() === today.toDateString()) {
        return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
      }
      return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    } catch (e) { return String(iso).slice(0, 10); }
  }

  /* -- Loading ---------------------------------------------------------- */
  function load(opts) {
    opts = opts || {};
    var page = host();
    if (!page) return Promise.resolve();
    if (state.loading) return Promise.resolve();
    if (state.loaded && !opts.force) {
      state.error = '';
      renderPage();
      if (state.tab === 'practice') loadReviewStats();
      return Promise.resolve();
    }
    state.loading = true;
    state.error = '';
    renderPage();
    return requestJson('/api/mnemonics').then(function (res) {
      if (!res.ok) throw new Error(errText(res.data, 'Number memory is unavailable right now.'));
      state.sets = Array.isArray(res.data.sets) ? res.data.sets : [];
      state.defaultSetId = res.data.default_set_id || (state.sets[0] && state.sets[0].id) || null;
      state.digitLetters = (res.data.digit_letters && typeof res.data.digit_letters === 'object') ? res.data.digit_letters : DEFAULT_LETTERS;
      state.capabilities = Object.assign({ ai_weave_available: false, tts_available: false }, res.data.capabilities || {});
      var stored = null;
      try { stored = Number(localStorage.getItem(STORAGE_SET) || 0) || null; } catch (e) {}
      var exists = stored && state.sets.some(function (s) { return s.id === stored; });
      state.setId = exists ? stored : state.defaultSetId;
      return Promise.all([loadPegs(state.setId), loadStories()]);
    }).then(function () {
      state.loaded = true;
      state.loading = false;
      renderPage();
      if (state.tab === 'practice') loadReviewStats();
    }).catch(function (e) {
      state.loading = false;
      state.error = (e && e.message) ? String(e.message) : 'Number memory is unavailable right now.';
      renderPage();
    });
  }
  function loadPegs(setId) {
    state.pegsLoading = true;
    return requestJson('/api/mnemonics/pegs?set=' + encodeURIComponent(String(setId || '')))
      .then(function (res) {
        state.pegsLoading = false;
        if (!res.ok) {
          state.pegs = [];
          state.storyStatus = errText(res.data, 'Could not load that peg set.');
          state.storyStatusError = true;
          return;
        }
        state.pegs = Array.isArray(res.data.pegs) ? res.data.pegs : [];
        if (res.data.set) {
          var fresh = res.data.set;
          state.sets = state.sets.map(function (s) { return s.id === fresh.id ? Object.assign({}, s, fresh) : s; });
        }
        if (res.data.digit_letters) state.digitLetters = res.data.digit_letters;
      });
  }
  function loadStories() {
    return requestJson('/api/mnemonics/stories?limit=60').then(function (res) {
      state.storiesLoaded = true;
      if (res.ok) state.stories = Array.isArray(res.data.stories) ? res.data.stories : [];
    });
  }
  function loadReviewStats() {
    if (state.review.loading) return Promise.resolve();
    state.review.loading = true;
    return requestJson('/api/review?kind=mnemonic&mode=all&limit=100').then(function (res) {
      state.review.loading = false;
      state.review.loaded = true;
      if (res.ok && res.data) {
        var items = Array.isArray(res.data.items) ? res.data.items : [];
        state.review.total = items.length;
        state.review.due = items.filter(function (it) { return it && it.due; }).length;
      }
      var el = document.getElementById('nmReviewStats');
      if (el) fillReviewStats(el);
    });
  }
  function fillReviewStats(el) {
    if (!el) return;
    if (state.review.loading && !state.review.loaded) {
      el.textContent = 'Checking your spaced review...';
      return;
    }
    if (!state.review.loaded) {
      el.textContent = 'Add peg cards or story chunks to spaced review, then practice them in the Review room.';
      return;
    }
    el.textContent = 'Number memory in Review: ' + state.review.due + ' due now, ' + state.review.total +
      (state.review.total >= 100 ? '+' : '') + ' card' + (state.review.total === 1 ? '' : 's') + ' saved.';
  }

  /* -- Page rendering --------------------------------------------------- */
  function renderPage() {
    var page = host();
    if (!page || !document.body || document.body.dataset.page !== 'numbers') return;
    var active = document.activeElement;
    var preserveId = (active && page.contains(active) && active.id) ? active.id : '';
    page.textContent = '';

    if (!state.loaded && state.loading) {
      page.appendChild(elm('header', 'page-head'));
      var head0 = page.querySelector('.page-head');
      var main0 = elm('div', 'page-head-main');
      main0.appendChild(elm('h1', 'page-title', 'Number memory'));
      main0.appendChild(elm('p', 'page-sub', 'Remember any number with 00-99 character and action pegs.'));
      head0.appendChild(main0);
      var loadingBox = elm('div', 'nm-panel nm-loading', 'Opening Number memory...');
      loadingBox.setAttribute('role', 'status');
      page.appendChild(loadingBox);
      return;
    }
    if (!state.loaded && state.error) {
      page.appendChild(elm('header', 'page-head'));
      var headE = page.querySelector('.page-head');
      var mainE = elm('div', 'page-head-main');
      mainE.appendChild(elm('h1', 'page-title', 'Number memory'));
      mainE.appendChild(elm('p', 'page-sub', 'Remember any number with 00-99 character and action pegs.'));
      headE.appendChild(mainE);
      var errBox = elm('div', 'nm-panel');
      errBox.appendChild(elm('p', 'nm-status is-error', state.error));
      errBox.appendChild(mkBtn('Try again', 'pg-btn is-primary', function () { state.error = ''; load({ force: true }); }));
      page.appendChild(errBox);
      return;
    }

    if (typeof pageHeader === 'function') {
      page.appendChild(pageHeader('numbers', 'Number memory', 'Number memory',
        'Turn any number into your 00-99 character and action pegs, weave a story, build your own peg table and send it to spaced review.',
        [
          { label: 'Refresh', cls: 'pg-btn', id: 'nmRefreshBtn', onClick: function () { load({ force: true }); } }
        ]));
    } else {
      var head = elm('header', 'page-head');
      var main = elm('div', 'page-head-main');
      main.appendChild(elm('h1', 'page-title', 'Number memory'));
      main.appendChild(elm('p', 'page-sub', 'Your 00-99 character and action peg studio.'));
      head.appendChild(main);
      page.appendChild(head);
    }

    var cheat = elm('div', 'nm-cheat');
    cheat.setAttribute('aria-label', 'Digit to letter code');
    cheat.appendChild(elm('span', 'nm-cheat-label', 'Secret code'));
    Object.keys(DEFAULT_LETTERS).forEach(function (digit) {
      var chip = elm('span', 'nm-cheat-chip');
      chip.appendChild(elm('b', '', digit));
      chip.appendChild(elm('span', '', '=' + (state.digitLetters[digit] || DEFAULT_LETTERS[digit])));
      cheat.appendChild(chip);
    });
    cheat.appendChild(elm('span', 'nm-cheat-note', 'Any two digits become two initials, then a character and action.'));
    page.appendChild(cheat);

    var tabs = elm('div', 'nm-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Number memory sections');
    [['pegs', 'Peg table', '100 pegs'], ['encode', 'Encode a number', 'Story'], ['practice', 'Practice', 'Drills and review']].forEach(function (t) {
      var on = state.tab === t[0];
      var b = elm('button', 'nm-tab' + (on ? ' is-active' : ''));
      b.type = 'button';
      b.id = 'nmTab' + t[0].charAt(0).toUpperCase() + t[0].slice(1);
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.appendChild(elm('span', 'nm-tab-label', t[1]));
      b.appendChild(elm('span', 'nm-tab-sub', t[2]));
      b.addEventListener('click', function () {
        if (state.tab === t[0]) return;
        state.tab = t[0];
        renderPage();
        if (t[0] === 'practice') loadReviewStats();
      });
      tabs.appendChild(b);
    });
    page.appendChild(tabs);

    if (state.tab === 'pegs') page.appendChild(buildPegsTab());
    else if (state.tab === 'encode') page.appendChild(buildEncodeTab());
    else page.appendChild(buildPracticeTab());

    var again = preserveId ? document.getElementById(preserveId) : null;
    if (again) { try { again.focus({ preventScroll: true }); } catch (e) {} }
  }

  /* -- Peg table tab ---------------------------------------------------- */
  function buildPegsTab() {
    var wrap = elm('div', 'nm-stack');
    if (state.storyStatus) {
      wrap.appendChild(elm('p', 'nm-status' + (state.storyStatusError ? ' is-error' : ''), state.storyStatus));
    }
    wrap.appendChild(buildSetBar());

    if (state.ui.newSetOpen) {
      var newForm = elm('div', 'nm-panel nm-inline-form');
      newForm.appendChild(elm('label', 'nm-label', 'New peg set name'));
      var nameInput = document.createElement('input');
      nameInput.type = 'text'; nameInput.id = 'nmNewSetName'; nameInput.className = 'nm-input';
      nameInput.placeholder = 'My number pegs'; nameInput.maxLength = 80;
      nameInput.value = state.ui.newSetName || '';
      nameInput.addEventListener('input', function () { state.ui.newSetName = nameInput.value; });
      newForm.appendChild(nameInput);
      var copyRow = elm('div', 'nm-field-row');
      copyRow.appendChild(elm('label', 'nm-label', 'Start from'));
      var copySel = document.createElement('select');
      copySel.id = 'nmNewSetCopy'; copySel.className = 'nm-select';
      copySel.setAttribute('aria-label', 'Copy pegs from');
      var optDefault = document.createElement('option'); optDefault.value = 'default'; optDefault.textContent = 'Zivo default pegs'; copySel.appendChild(optDefault);
      var optBlank = document.createElement('option'); optBlank.value = 'blank'; optBlank.textContent = 'Blank table'; copySel.appendChild(optBlank);
      state.sets.forEach(function (s) {
        var o = document.createElement('option'); o.value = String(s.id);
        o.textContent = s.name + (s.is_default ? ' (default)' : '');
        copySel.appendChild(o);
      });
      copySel.value = state.ui.newSetCopy || 'default';
      copySel.addEventListener('change', function () { state.ui.newSetCopy = copySel.value; });
      copyRow.appendChild(copySel);
      newForm.appendChild(copyRow);
      var newActs = elm('div', 'nm-btn-row');
      newActs.appendChild(mkBtn('Create set', 'pg-btn is-primary', createSet, { id: 'nmCreateSetBtn' }));
      newActs.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.ui.newSetOpen = false; renderPage(); }));
      newForm.appendChild(newActs);
      wrap.appendChild(newForm);
    }
    if (state.ui.renameOpen && currentSet()) {
      var renForm = elm('div', 'nm-panel nm-inline-form');
      renForm.appendChild(elm('label', 'nm-label', 'Rename peg set'));
      var renInput = document.createElement('input');
      renInput.type = 'text'; renInput.id = 'nmRenameInput'; renInput.className = 'nm-input';
      renInput.maxLength = 80; renInput.value = state.ui.renameName || '';
      renInput.addEventListener('input', function () { state.ui.renameName = renInput.value; });
      renForm.appendChild(renInput);
      var renActs = elm('div', 'nm-btn-row');
      renActs.appendChild(mkBtn('Save name', 'pg-btn is-primary', renameSet));
      renActs.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.ui.renameOpen = false; renderPage(); }));
      renForm.appendChild(renActs);
      wrap.appendChild(renForm);
    }
    if (state.ui.confirmReset) {
      var resetBox = elm('div', 'nm-panel nm-confirm');
      resetBox.appendChild(elm('p', 'nm-confirm-text', 'Replace every peg in this set with the Zivo default 00-99 table? Your edits in this set will be lost.'));
      var rb = elm('div', 'nm-btn-row');
      rb.appendChild(mkBtn('Yes, reset pegs', 'pg-btn is-danger', resetSet, { id: 'nmConfirmResetBtn' }));
      rb.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.ui.confirmReset = false; renderPage(); }));
      resetBox.appendChild(rb);
      wrap.appendChild(resetBox);
    }
    if (state.ui.confirmDelete) {
      var delBox = elm('div', 'nm-panel nm-confirm');
      delBox.appendChild(elm('p', 'nm-confirm-text', 'Delete this peg set and its number memory review cards? Saved stories stay in your library.'));
      var db = elm('div', 'nm-btn-row');
      db.appendChild(mkBtn('Yes, delete set', 'pg-btn is-danger', deleteSet, { id: 'nmConfirmDeleteBtn' }));
      db.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.ui.confirmDelete = false; renderPage(); }));
      delBox.appendChild(db);
      wrap.appendChild(delBox);
    }
    if (state.ui.importStatus) {
      wrap.appendChild(elm('p', 'nm-status' + (state.ui.importError ? ' is-error' : ''), state.ui.importStatus));
    }

    var pegPanel = elm('div', 'nm-panel');
    var tools = elm('div', 'nm-peg-tools');
    var searchWrap = elm('div', 'nm-search-wrap');
    var searchIco = elm('span', 'nm-search-ico');
    if (typeof PAGE_ICONS !== 'undefined' && PAGE_ICONS.search) {
      try { searchIco.innerHTML = PAGE_ICONS.search; } catch (e) {}
    }
    searchIco.setAttribute('aria-hidden', 'true');
    searchWrap.appendChild(searchIco);
    var search = document.createElement('input');
    search.type = 'search'; search.id = 'nmPegSearch'; search.className = 'nm-input nm-search';
    search.placeholder = 'Search slot, initials, character or action';
    search.setAttribute('aria-label', 'Search pegs'); search.autocomplete = 'off'; search.spellcheck = false;
    search.value = state.search || '';
    search.addEventListener('input', function () { state.search = search.value || ''; renderPegGrid(); });
    searchWrap.appendChild(search);
    tools.appendChild(searchWrap);
    tools.appendChild(elm('span', 'nm-peg-count', ''));
    tools.lastChild.id = 'nmPegCount';
    pegPanel.appendChild(tools);
    var grid = elm('div', 'nm-peg-grid');
    grid.id = 'nmPegGrid';
    pegPanel.appendChild(grid);

    if (state.editingSlot !== null) pegPanel.appendChild(buildPegEditor());
    wrap.appendChild(pegPanel);

    var hint = elm('p', 'nm-hint', 'Tap any peg to change its character, action, initials or note. Character and action are your personal memory cues; keep the default spellings if they already work for you.');
    wrap.appendChild(hint);

    setTimeout(function () { renderPegGrid(); }, 0);
    return wrap;
  }

  function buildSetBar() {
    var panel = elm('div', 'nm-panel nm-setbar');
    var row = elm('div', 'nm-setbar-row');
    var label = elm('label', 'nm-label', 'Peg set');
    label.setAttribute('for', 'nmSetSelect');
    row.appendChild(label);
    var sel = document.createElement('select');
    sel.id = 'nmSetSelect'; sel.className = 'nm-select nm-set-select';
    sel.setAttribute('aria-label', 'Choose a peg set');
    state.sets.forEach(function (s) {
      var o = document.createElement('option');
      o.value = String(s.id);
      o.textContent = s.name + (s.is_default ? ' (default)' : '') + ' - ' + (s.peg_count || 0) + ' pegs';
      sel.appendChild(o);
    });
    sel.value = String(state.setId || '');
    sel.addEventListener('change', function () {
      var nextId = Number(sel.value) || null;
      if (!nextId || nextId === state.setId) return;
      state.setId = nextId;
      state.editingSlot = null;
      state.encode.result = null;
      state.encode.savedStoryId = null;
      state.encode.status = '';
      state.drill.current = null;
      try { localStorage.setItem(STORAGE_SET, String(nextId)); } catch (e) {}
      loadPegs(nextId).then(function () { renderPage(); });
    });
    row.appendChild(sel);
    var acts = elm('div', 'nm-btn-row nm-set-actions');
    acts.appendChild(mkBtn('New set', 'pg-btn is-sm', function () {
      state.ui.newSetOpen = !state.ui.newSetOpen;
      state.ui.newSetName = '';
      state.ui.newSetCopy = 'default';
      state.ui.renameOpen = false;
      renderPage();
    }, { id: 'nmNewSetBtn' }));
    acts.appendChild(mkBtn('Rename', 'pg-btn is-sm', function () {
      var cur = currentSet();
      if (!cur) return;
      state.ui.renameOpen = !state.ui.renameOpen;
      state.ui.renameName = cur.name;
      state.ui.newSetOpen = false;
      renderPage();
    }, { id: 'nmRenameSetBtn' }));
    acts.appendChild(mkBtn('Reset', 'pg-btn is-sm', function () {
      state.ui.confirmReset = true;
      state.ui.confirmDelete = false;
      renderPage();
    }, { id: 'nmResetSetBtn' }));
    var curSet = currentSet();
    acts.appendChild(mkBtn('Delete', 'pg-btn is-sm', function () {
      state.ui.confirmDelete = true;
      state.ui.confirmReset = false;
      renderPage();
    }, { id: 'nmDeleteSetBtn', disabled: !!(curSet && curSet.is_default), title: (curSet && curSet.is_default) ? 'The default peg set can only be reset, not deleted' : 'Delete this peg set' }));
    row.appendChild(acts);
    panel.appendChild(row);

    var ioRow = elm('div', 'nm-setbar-row nm-setbar-io');
    var impLabel = elm('label', 'nm-label', 'Import CSV, XLSX or JSON');
    var impId = 'nmImportInput';
    impLabel.setAttribute('for', impId);
    ioRow.appendChild(impLabel);
    var file = document.createElement('input');
    file.type = 'file'; file.id = impId; file.className = 'nm-file';
    file.accept = '.csv,.tsv,.txt,.xlsx,.xlsm,.json,text/csv,application/json,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
    file.addEventListener('change', function () {
      var f = file.files && file.files[0];
      if (f) importPegFile(f);
      file.value = '';
    });
    ioRow.appendChild(file);
    var expLabel = elm('span', 'nm-label', 'Export');
    ioRow.appendChild(expLabel);
    var expActs = elm('div', 'nm-btn-row');
    [['csv', 'CSV'], ['xlsx', 'Excel'], ['json', 'JSON']].forEach(function (fmt) {
      expActs.appendChild(mkBtn(fmt[1], 'pg-btn is-sm', function () { downloadExport(fmt[0]); }, { title: 'Download pegs as ' + fmt[1] }));
    });
    ioRow.appendChild(expActs);
    panel.appendChild(ioRow);
    return panel;
  }

  function pegMatches(peg, q) {
    if (!q) return true;
    var hay = [peg.slot, peg.initials, peg.character, peg.action, peg.note].join(' ').toLowerCase();
    return q.split(/\s+/).every(function (part) { return !part || hay.indexOf(part) !== -1; });
  }

  function renderPegGrid() {
    var grid = document.getElementById('nmPegGrid');
    var count = document.getElementById('nmPegCount');
    if (!grid) return;
    var q = (state.search || '').trim().toLowerCase();
    grid.textContent = '';
    var shown = 0;
    state.pegs.forEach(function (peg) {
      if (!pegMatches(peg, q)) return;
      shown += 1;
      var filled = !!(peg.character && peg.character.trim());
      var cell = elm('button', 'nm-peg-cell' + (filled ? '' : ' is-empty') + (state.editingSlot === peg.slot ? ' is-editing' : ''));
      cell.type = 'button';
      cell.dataset.slot = peg.slot;
      cell.setAttribute('aria-label', 'Edit peg ' + peg.slot + (peg.character ? ', ' + peg.character : ', empty'));
      var top = elm('span', 'nm-peg-top');
      top.appendChild(elm('span', 'nm-peg-slot', peg.slot));
      top.appendChild(elm('span', 'nm-peg-code', peg.initials || initialsForSlot(peg.slot)));
      cell.appendChild(top);
      cell.appendChild(elm('span', 'nm-peg-char', peg.character || 'Empty peg'));
      cell.appendChild(elm('span', 'nm-peg-action', peg.action || 'Tap to add an action'));
      cell.addEventListener('click', function () {
        state.editingSlot = peg.slot;
        state.pegDraft = {
          slot: peg.slot,
          initials: peg.initials || initialsForSlot(peg.slot),
          character: peg.character || '',
          action: peg.action || '',
          note: peg.note || ''
        };
        renderPage();
        var inp = document.getElementById('nmPegCharacter');
        if (inp) { try { inp.focus({ preventScroll: true }); } catch (e) {} }
      });
      grid.appendChild(cell);
    });
    if (!shown) {
      grid.appendChild(elm('p', 'nm-empty-grid', q ? 'No pegs match "' + state.search + '".' : 'No pegs in this set yet.'));
    }
    if (count) count.textContent = shown + ' of ' + state.pegs.length + ' pegs';

    var editorHost = document.getElementById('nmPegEditorHost');
    if (editorHost && state.editingSlot !== null) {
      editorHost.textContent = '';
      editorHost.appendChild(buildPegEditor());
    }
  }

  function buildPegEditor() {
    var peg = currentPeg(state.editingSlot) || { slot: state.editingSlot, initials: initialsForSlot(state.editingSlot), character: '', action: '', note: '' };
    var panel = elm('div', 'nm-peg-editor');
    panel.id = 'nmPegEditor';
    var head = elm('div', 'nm-peg-editor-head');
    head.appendChild(elm('span', 'nm-peg-slot', peg.slot));
    head.appendChild(elm('span', 'nm-peg-editor-title', 'Edit peg ' + peg.slot));
    head.appendChild(elm('span', 'nm-peg-code', peg.initials || initialsForSlot(peg.slot)));
    panel.appendChild(head);

    var grid = elm('div', 'nm-form-grid');
    function field(labelText, key, maxLen, inputId, placeholder, tag) {
      var f = elm('div', 'nm-field');
      var lab = elm('label', 'nm-label', labelText);
      lab.setAttribute('for', inputId);
      f.appendChild(lab);
      var inp = document.createElement(tag || 'input');
      if (!tag) inp.type = 'text';
      inp.id = inputId; inp.className = tag === 'textarea' ? 'nm-textarea' : 'nm-input';
      inp.maxLength = maxLen; inp.value = state.pegDraft[key] || '';
      if (placeholder) inp.placeholder = placeholder;
      inp.addEventListener('input', function () { state.pegDraft[key] = inp.value; });
      f.appendChild(inp);
      return f;
    }
    grid.appendChild(field('Character name', 'character', 80, 'nmPegCharacter', 'e.g. david gutta'));
    grid.appendChild(field('Action', 'action', 160, 'nmPegAction', 'e.g. Disk jockey'));
    grid.appendChild(field('Initials (optional)', 'initials', 6, 'nmPegInitials', initialsForSlot(peg.slot)));
    grid.appendChild(field('Note (optional)', 'note', 240, 'nmPegNote', 'Your own memory hook'));
    panel.appendChild(grid);

    var acts = elm('div', 'nm-btn-row');
    acts.appendChild(mkBtn(state.savingPeg ? 'Saving...' : 'Save peg', 'pg-btn is-primary', savePeg, { id: 'nmSavePegBtn', disabled: state.savingPeg }));
    acts.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.editingSlot = null; renderPage(); }));
    panel.appendChild(acts);
    return panel;
  }

  /* -- Encode tab ------------------------------------------------------- */
  function buildEncodeTab() {
    var wrap = elm('div', 'nm-stack');
    var studio = elm('div', 'nm-encode-grid');

    var panel = elm('div', 'nm-panel');
    panel.appendChild(elm('span', 'nm-kicker', 'Encode'));
    panel.appendChild(elm('h2', 'nm-h2', 'Turn a number into a story'));
    panel.appendChild(elm('p', 'nm-panel-sub', 'Type any number. Digits stay in order; leading zeros are kept and an odd last digit becomes 0X. Each pair of digits maps to a character and an action.'));
    var numLabel = elm('label', 'nm-label', 'Number to remember');
    numLabel.setAttribute('for', 'nmNumberInput');
    panel.appendChild(numLabel);
    var input = document.createElement('input');
    input.type = 'text'; input.id = 'nmNumberInput'; input.className = 'nm-input nm-number-input';
    input.inputMode = 'numeric'; input.autocomplete = 'off'; input.spellcheck = false;
    input.placeholder = 'e.g. 480129 or 12345';
    input.value = state.encode.number || '';
    input.addEventListener('input', function () { state.encode.number = input.value; });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); encodeNow(); }
    });
    panel.appendChild(input);

    var csRow = elm('div', 'nm-field');
    csRow.appendChild(elm('span', 'nm-label', 'Chunk size'));
    var seg = elm('div', 'nm-segment');
    CHUNK_SIZES.forEach(function (n) {
      var on = Number(state.encode.chunkSize) === n;
      var b = elm('button', 'nm-seg-btn' + (on ? ' is-active' : ''), n + ' digits');
      b.type = 'button';
      b.dataset.chunkSize = String(n);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.addEventListener('click', function () {
        state.encode.chunkSize = n;
        if (state.encode.result) encodeNow(); else renderPage();
      });
      seg.appendChild(b);
    });
    csRow.appendChild(seg);
    csRow.appendChild(elm('p', 'nm-hint', '4 digits gives two pegs (two characters) per scene; 2 gives one peg per scene.'));
    panel.appendChild(csRow);

    var acts = elm('div', 'nm-gen-row');
    acts.appendChild(mkBtn(state.encode.busy ? 'Encoding...' : 'Encode number', 'pg-btn is-primary nm-primary', encodeNow, { id: 'nmEncodeBtn', disabled: state.encode.busy }));
    acts.appendChild(mkBtn('Clear', 'pg-btn', function () {
      state.encode.number = ''; state.encode.result = null; state.encode.error = '';
      state.encode.status = ''; state.encode.savedStoryId = null; state.encode.savedTitle = '';
      state.encode.savedSource = ''; state.encode.editing = false; renderPage();
    }, { id: 'nmEncodeClearBtn' }));
    panel.appendChild(acts);
    if (state.encode.error) panel.appendChild(elm('p', 'nm-status is-error', state.encode.error));

    var decode = elm('div', 'nm-decode-box');
    decode.appendChild(elm('span', 'nm-kicker', 'Decode'));
    decode.appendChild(elm('label', 'nm-label', 'Paste a story, character list or initials'));
    var ta = document.createElement('textarea');
    ta.id = 'nmDecodeText'; ta.className = 'nm-textarea'; ta.rows = 3;
    ta.placeholder = 'e.g. david gutta, Orphan Annie, ben Franklin';
    ta.value = state.decode.text || '';
    ta.addEventListener('input', function () { state.decode.text = ta.value; });
    decode.appendChild(ta);
    var dActs = elm('div', 'nm-btn-row');
    dActs.appendChild(mkBtn(state.decode.busy ? 'Decoding...' : 'Decode to digits', 'pg-btn is-sm', decodeNow, { id: 'nmDecodeBtn', disabled: state.decode.busy }));
    decode.appendChild(dActs);
    if (state.decode.error) decode.appendChild(elm('p', 'nm-status is-error', state.decode.error));
    if (state.decode.result) {
      var dr = elm('div', 'nm-decode-result');
      dr.appendChild(elm('span', 'nm-label', 'Digits'));
      dr.appendChild(elm('div', 'nm-decode-digits', state.decode.result.digits || ''));
      var slotsRow = elm('div', 'nm-chip-row');
      (state.decode.result.slots || []).forEach(function (slot) {
        var p = currentPeg(slot);
        var chip = elm('span', 'nm-chip', slot + (p && p.character ? ' ' + p.character : ''));
        slotsRow.appendChild(chip);
      });
      dr.appendChild(slotsRow);
      decode.appendChild(dr);
    }
    panel.appendChild(decode);

    studio.appendChild(panel);

    var resultPanel = elm('div', 'nm-panel nm-result-panel');
    if (!state.encode.result) {
      resultPanel.appendChild(elm('div', 'nm-empty-result'));
      resultPanel.appendChild(elm('span', 'nm-empty-badge', '00-99'));
      resultPanel.appendChild(elm('b', '', 'Your encoded number appears here'));
      resultPanel.appendChild(elm('p', '', 'Enter a number and press Encode number. You will see every chunk, the pegs it uses, and a ready story you can save, play aloud, polish with Zivo and practice.'));
    } else {
      renderEncodeResult(resultPanel);
    }
    studio.appendChild(resultPanel);
    wrap.appendChild(studio);

    state.encode.status && wrap.appendChild(elm('p', 'nm-status' + (state.encode.statusError ? ' is-error' : ''), state.encode.status));
    if (state.storyStatus) wrap.appendChild(elm('p', 'nm-status' + (state.storyStatusError ? ' is-error' : ''), state.storyStatus));

    wrap.appendChild(buildStoriesSection());
    return wrap;
  }

  function renderEncodeResult(panel) {
    var result = state.encode.result;
    panel.textContent = '';
    var head = elm('div', 'nm-result-head');
    var left = elm('div', '');
    left.appendChild(elm('span', 'nm-kicker', state.encode.savedStoryId ? (state.encode.savedSource === 'ai' ? 'Saved story - polished by Zivo' : 'Saved story') : 'Encoded number'));
    left.appendChild(elm('h2', 'nm-h2', state.encode.savedTitle || ('Number ' + result.number)));
    head.appendChild(left);
    var numChip = elm('span', 'nm-big-number', result.number);
    head.appendChild(numChip);
    panel.appendChild(head);
    panel.appendChild(elm('p', 'nm-meta-line', result.number.length + ' digit' + (result.number.length === 1 ? '' : 's') +
      ' - ' + (result.chunk_count || (result.chunks || []).length) + ' scene' + ((result.chunks || []).length === 1 ? '' : 's') +
      ' - ' + (result.chunk_size || state.encode.chunkSize) + ' digits per chunk'));

    var chunks = Array.isArray(result.chunks) ? result.chunks : [];
    var list = elm('div', 'nm-chunks');
    chunks.forEach(function (chunk, idx) {
      var card = elm('article', 'nm-chunk-card');
      var chead = elm('div', 'nm-chunk-head');
      chead.appendChild(elm('span', 'nm-chunk-index', 'Scene ' + (idx + 1)));
      chead.appendChild(elm('span', 'nm-chunk-digits', chunk.digits || ''));
      card.appendChild(chead);
      var scene = elm('p', 'nm-chunk-scene', chunk.scene || '');
      card.appendChild(scene);
      var pegs = elm('div', 'nm-chunk-pegs');
      (chunk.pairs || []).forEach(function (p) {
        var item = elm('div', 'nm-peg-mini');
        var badge = elm('span', 'nm-peg-slot', p.slot || '');
        var code = elm('span', 'nm-peg-code', p.initials || '');
        var main = elm('div', 'nm-peg-mini-main');
        main.appendChild(elm('b', '', p.character || 'Empty peg'));
        if (p.action) main.appendChild(elm('span', '', p.action));
        item.appendChild(badge); item.appendChild(code); item.appendChild(main);
        pegs.appendChild(item);
      });
      card.appendChild(pegs);
      list.appendChild(card);
    });
    panel.appendChild(list);

    var storyCard = elm('div', 'nm-story-card');
    var storyHead = elm('div', 'nm-story-head');
    storyHead.appendChild(elm('span', 'nm-label', 'Story'));
    if (state.encode.savedStoryId) {
      storyHead.appendChild(elm('span', 'nm-mini-pill', state.encode.savedSource === 'ai' ? 'Zivo polished' : 'Saved'));
    }
    storyCard.appendChild(storyHead);

    if (state.encode.editing && state.encode.savedStoryId) {
      var tLabel = elm('label', 'nm-label', 'Story title');
      tLabel.setAttribute('for', 'nmEditStoryTitle');
      storyCard.appendChild(tLabel);
      var tInput = document.createElement('input');
      tInput.type = 'text'; tInput.id = 'nmEditStoryTitle'; tInput.className = 'nm-input'; tInput.maxLength = 120;
      tInput.value = state.encode.editTitle || '';
      tInput.addEventListener('input', function () { state.encode.editTitle = tInput.value; });
      storyCard.appendChild(tInput);
      var sLabel = elm('label', 'nm-label', 'Story text');
      sLabel.setAttribute('for', 'nmEditStoryText');
      storyCard.appendChild(sLabel);
      var sArea = document.createElement('textarea');
      sArea.id = 'nmEditStoryText'; sArea.className = 'nm-textarea nm-story-edit'; sArea.rows = 5;
      sArea.value = state.encode.editStory || '';
      sArea.addEventListener('input', function () { state.encode.editStory = sArea.value; });
      storyCard.appendChild(sArea);
      var eActs = elm('div', 'nm-btn-row');
      eActs.appendChild(mkBtn(state.encode.saving ? 'Saving...' : 'Save changes', 'pg-btn is-primary', saveStoryEdit, { id: 'nmSaveStoryEditBtn', disabled: state.encode.saving }));
      eActs.appendChild(mkBtn('Cancel', 'pg-btn', function () { state.encode.editing = false; renderPage(); }));
      storyCard.appendChild(eActs);
    } else {
      storyCard.appendChild(elm('p', 'nm-story-text', result.story || ''));
      var sActs = elm('div', 'nm-story-actions');
      sActs.appendChild(mkBtn('Copy story', 'pg-btn is-sm', function () { copyStory(); }, { id: 'nmCopyStoryBtn' }));
      sActs.appendChild(mkBtn('Play aloud', 'pg-btn is-sm', function () { playStory(); }, { id: 'nmPlayStoryBtn' }));
      if (!state.encode.savedStoryId) {
        sActs.appendChild(mkBtn(state.encode.saving ? 'Saving...' : 'Save story', 'pg-btn is-sm is-primary', function () { saveStory(false); }, { id: 'nmSaveStoryBtn', disabled: state.encode.saving }));
        sActs.appendChild(mkBtn('Save and practice', 'pg-btn is-sm', function () { saveStory(true); }, { id: 'nmSaveAndStudyBtn', disabled: state.encode.saving }));
      } else {
        sActs.appendChild(mkBtn('Practice this', 'pg-btn is-sm is-primary', function () { practiceStory(state.encode.savedStoryId); }, { id: 'nmPracticeStoryBtn' }));
        sActs.appendChild(mkBtn(state.encode.weaving ? 'Weaving...' : 'Polish with Zivo', 'pg-btn is-sm', function () { weaveStory(state.encode.savedStoryId); }, { id: 'nmWeaveStoryBtn', disabled: state.encode.weaving || !state.capabilities.ai_weave_available, title: state.capabilities.ai_weave_available ? 'Rewrite the story with Pi' : 'AI story polishing is unavailable right now' }));
        sActs.appendChild(mkBtn('Edit story', 'pg-btn is-sm', function () {
          state.encode.editing = true;
          state.encode.editTitle = state.encode.savedTitle || result.title || '';
          state.encode.editStory = result.story || '';
          renderPage();
        }, { id: 'nmEditStoryBtn' }));
      }
      storyCard.appendChild(sActs);
      if (state.encode.savedStoryId && !state.capabilities.ai_weave_available) {
        storyCard.appendChild(elm('p', 'nm-hint', 'AI story polishing is unavailable right now, so the deterministic story stays as written.'));
      }
    }
    panel.appendChild(storyCard);
  }

  /* -- Saved stories ---------------------------------------------------- */
  function buildStoriesSection() {
    var panel = elm('div', 'nm-panel nm-stories-panel');
    var head = elm('div', 'nm-section-head');
    var left = elm('div', '');
    left.appendChild(elm('span', 'nm-kicker', 'Library'));
    left.appendChild(elm('h2', 'nm-h2', 'Saved number stories'));
    head.appendChild(left);
    head.appendChild(elm('span', 'nm-count-pill', String((state.stories || []).length) + ' saved'));
    panel.appendChild(head);
    var list = elm('div', 'nm-story-list');
    if (!state.stories || !state.stories.length) {
      list.appendChild(elm('p', 'nm-empty-story', 'No saved stories yet. Encode a number and press Save story to keep it here and send its chunks to review.'));
    } else {
      state.stories.forEach(function (s) {
        var card = elm('article', 'nm-story-item');
        var top = elm('div', 'nm-story-item-head');
        var titleWrap = elm('div', 'nm-story-item-title');
        titleWrap.appendChild(elm('span', 'nm-story-number', s.number || ''));
        titleWrap.appendChild(elm('b', '', s.title || ('Number story ' + (s.number || ''))));
        top.appendChild(titleWrap);
        var badge = elm('span', 'nm-mini-pill', s.source === 'ai' ? 'Zivo polished' : 'Story');
        top.appendChild(badge);
        card.appendChild(top);
        var meta = elm('p', 'nm-story-meta', (s.chunk_count || 0) + ' scene' + ((s.chunk_count || 0) === 1 ? '' : 's') +
          ' - ' + (s.chunk_size || 4) + ' digits per chunk' + (s.updated_at ? ' - ' + timeLabel(s.updated_at) : ''));
        card.appendChild(meta);
        card.appendChild(elm('p', 'nm-story-preview', shortText(s.story || '', 180)));
        var acts = elm('div', 'nm-btn-row');
        acts.appendChild(mkBtn('Open', 'pg-btn is-sm is-primary', function () { openStory(s.id); }, { id: 'nmOpenStory' + s.id }));
        acts.appendChild(mkBtn(state.storyBusyId === s.id ? 'Adding...' : 'Practice', 'pg-btn is-sm', function () { practiceStory(s.id); }, { id: 'nmPracticeSaved' + s.id, disabled: state.storyBusyId === s.id }));
        acts.appendChild(mkBtn('Delete', 'pg-btn is-sm', function () {
          if (state.storyConfirmId === s.id) { deleteStory(s.id); }
          else { state.storyConfirmId = s.id; renderPage(); }
        }, { id: 'nmDeleteStory' + s.id }));
        if (state.storyConfirmId === s.id) {
          acts.appendChild(elm('span', 'nm-confirm-inline', 'Tap Delete again to confirm'));
        }
        card.appendChild(acts);
        list.appendChild(card);
      });
    }
    panel.appendChild(list);
    return panel;
  }

  /* -- Practice tab ----------------------------------------------------- */
  function buildPracticeTab() {
    var wrap = elm('div', 'nm-stack');
    var grid = elm('div', 'nm-practice-grid');

    var drillPanel = elm('div', 'nm-panel');
    drillPanel.appendChild(elm('span', 'nm-kicker', 'Quick drills'));
    drillPanel.appendChild(elm('h2', 'nm-h2', 'Practice the peg table'));
    drillPanel.appendChild(elm('p', 'nm-panel-sub', 'Fast local drills on the selected peg set. When a card is due, practice it in the Review room so the spaced schedule remembers it for you.'));
    var modeRow = elm('div', 'nm-mode-row');
    DRILL_MODES.forEach(function (m) {
      var on = state.drill.mode === m[0];
      var b = elm('button', 'nm-mode-btn' + (on ? ' is-active' : ''));
      b.type = 'button';
      b.dataset.drillMode = m[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.appendChild(elm('b', '', m[1]));
      b.appendChild(elm('small', '', m[2]));
      b.addEventListener('click', function () {
        state.drill.mode = m[0];
        state.drill.current = null;
        state.drill.feedback = null;
        state.drill.answer = '';
        renderPage();
      });
      modeRow.appendChild(b);
    });
    drillPanel.appendChild(modeRow);

    var drillBox = elm('div', 'nm-drill-box');
    if (!state.drill.current) {
      drillBox.appendChild(elm('p', 'nm-drill-start', 'Pick a mode and start a drill. Each round is one quick recall, no timer and no pressure.'));
      drillBox.appendChild(mkBtn('Start drill', 'pg-btn is-primary', function () { startDrill(); }, { id: 'nmStartDrillBtn' }));
    } else {
      var cur = state.drill.current;
      drillBox.appendChild(elm('span', 'nm-kicker', 'Recall this'));
      drillBox.appendChild(elm('div', 'nm-drill-prompt', cur.prompt));
      if (cur.subprompt) drillBox.appendChild(elm('p', 'nm-drill-sub', cur.subprompt));
      var ansInput = document.createElement('input');
      ansInput.type = 'text'; ansInput.id = 'nmDrillAnswer'; ansInput.className = 'nm-input nm-drill-input';
      ansInput.autocomplete = 'off'; ansInput.spellcheck = false;
      ansInput.placeholder = cur.placeholder || 'Type your answer';
      ansInput.value = state.drill.answer || '';
      ansInput.addEventListener('input', function () { state.drill.answer = ansInput.value; });
      ansInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') { ev.preventDefault(); if (state.drill.feedback) nextDrill(); else checkDrill(); }
      });
      drillBox.appendChild(ansInput);
      if (state.drill.feedback) {
        var fb = state.drill.feedback;
        var fbBox = elm('div', 'nm-drill-feedback ' + (fb.ok ? 'is-correct' : 'is-wrong'));
        fbBox.setAttribute('role', 'status');
        fbBox.appendChild(elm('b', '', fb.ok ? 'Correct. ' : 'Not quite. '));
        fbBox.appendChild(document.createTextNode(fb.text || ''));
        drillBox.appendChild(fbBox);
      }
      var dActs = elm('div', 'nm-btn-row');
      if (!state.drill.feedback) {
        dActs.appendChild(mkBtn('Check', 'pg-btn is-primary', checkDrill, { id: 'nmCheckDrillBtn' }));
        dActs.appendChild(mkBtn('Skip', 'pg-btn', function () { nextDrill(); }, { id: 'nmSkipDrillBtn' }));
      } else {
        dActs.appendChild(mkBtn('Next', 'pg-btn is-primary', nextDrill, { id: 'nmNextDrillBtn' }));
      }
      drillBox.appendChild(dActs);
      drillBox.appendChild(elm('p', 'nm-drill-score', 'This session: ' + state.drill.correct + ' correct out of ' + state.drill.total + '.'));
    }
    drillPanel.appendChild(drillBox);
    grid.appendChild(drillPanel);

    var reviewPanel = elm('div', 'nm-panel');
    reviewPanel.appendChild(elm('span', 'nm-kicker', 'Spaced review'));
    reviewPanel.appendChild(elm('h2', 'nm-h2', 'Send pegs to Review'));
    reviewPanel.appendChild(elm('p', 'nm-panel-sub', 'Add the 100 pegs as spaced-review cards. Forward cards ask for the character; reverse cards show the character and ask for the number.'));
    var stats = elm('p', 'nm-review-stats', '');
    stats.id = 'nmReviewStats';
    fillReviewStats(stats);
    reviewPanel.appendChild(stats);
    var dirRow = elm('div', 'nm-segment');
    [['forward', 'Number -> peg'], ['reverse', 'Peg -> number'], ['both', 'Both']].forEach(function (d) {
      var on = state.seedDirection === d[0];
      var b = elm('button', 'nm-seg-btn' + (on ? ' is-active' : ''), d[1]);
      b.type = 'button';
      b.dataset.seedDirection = d[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.addEventListener('click', function () { state.seedDirection = d[0]; renderPage(); });
      dirRow.appendChild(b);
    });
    reviewPanel.appendChild(dirRow);
    var rActs = elm('div', 'nm-gen-row');
    rActs.appendChild(mkBtn(state.seedBusy ? 'Adding...' : 'Add peg cards to Review', 'pg-btn is-primary', seedPegs, { id: 'nmSeedPegsBtn', disabled: state.seedBusy || !currentSet() }));
    rActs.appendChild(mkBtn('Open Review room', 'pg-btn', function () { if (typeof window.navigatePage === 'function') window.navigatePage('review'); }, { id: 'nmOpenReviewBtn' }));
    reviewPanel.appendChild(rActs);
    if (state.seedStatus) reviewPanel.appendChild(elm('p', 'nm-status' + (state.seedError ? ' is-error' : ''), state.seedStatus));
    reviewPanel.appendChild(elm('p', 'nm-hint', 'Settings that are already in Review keep their schedule when you edit a peg or re-add the set. Saved story chunks can be added from the Encode tab.'));
    grid.appendChild(reviewPanel);

    wrap.appendChild(grid);
    return wrap;
  }

  /* -- Actions ---------------------------------------------------------- */
  function createSet() {
    var name = cleanText(state.ui.newSetName || '');
    if (!name) { state.ui.newSetOpen = true; state.storyStatus = 'Give the new peg set a name.'; state.storyStatusError = true; renderPage(); return; }
    requestJson('/api/mnemonics/sets', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, copy_from: state.ui.newSetCopy || 'default' })
    }).then(function (res) {
      if (!res.ok) { state.storyStatus = errText(res.data, 'Could not create that set.'); state.storyStatusError = true; renderPage(); return; }
      state.sets = Array.isArray(res.data.sets) ? res.data.sets : state.sets;
      state.setId = res.data.set && res.data.set.id ? res.data.set.id : state.setId;
      state.pegs = Array.isArray(res.data.pegs) ? res.data.pegs : [];
      state.ui.newSetOpen = false; state.ui.newSetName = '';
      state.encode.result = null; state.encode.savedStoryId = null;
      try { localStorage.setItem(STORAGE_SET, String(state.setId)); } catch (e) {}
      state.storyStatus = 'Created "' + name + '". Edit any peg to make it yours.';
      state.storyStatusError = false;
      renderPage(); toastMsg('Peg set created');
    });
  }
  function renameSet() {
    var cur = currentSet();
    if (!cur) return;
    var name = cleanText(state.ui.renameName || '');
    if (!name) { state.storyStatus = 'Give the peg set a name.'; state.storyStatusError = true; renderPage(); return; }
    requestJson('/api/mnemonics/sets/' + encodeURIComponent(String(cur.id)), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name })
    }).then(function (res) {
      if (!res.ok) { state.storyStatus = errText(res.data, 'Could not rename that set.'); state.storyStatusError = true; renderPage(); return; }
      if (res.data.set) {
        state.sets = state.sets.map(function (s) { return s.id === res.data.set.id ? Object.assign({}, s, res.data.set) : s; });
      }
      state.ui.renameOpen = false;
      state.storyStatus = 'Renamed peg set to "' + name + '".'; state.storyStatusError = false;
      renderPage();
    });
  }
  function resetSet() {
    var cur = currentSet();
    if (!cur) return;
    requestJson('/api/mnemonics/sets/' + encodeURIComponent(String(cur.id)), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset: true })
    }).then(function (res) {
      if (!res.ok) { state.storyStatus = errText(res.data, 'Could not reset that set.'); state.storyStatusError = true; renderPage(); return; }
      state.pegs = Array.isArray(res.data.pegs) ? res.data.pegs : state.pegs;
      state.ui.confirmReset = false;
      state.storyStatus = 'Peg set reset to the Zivo default 00-99 table.'; state.storyStatusError = false;
      renderPage(); toastMsg('Pegs reset');
    });
  }
  function deleteSet() {
    var cur = currentSet();
    if (!cur) return;
    requestJson('/api/mnemonics/sets/' + encodeURIComponent(String(cur.id)), { method: 'DELETE' })
      .then(function (res) {
        if (!res.ok) { state.storyStatus = errText(res.data, 'Could not delete that set.'); state.storyStatusError = true; renderPage(); return; }
        state.ui.confirmDelete = false;
        state.sets = state.sets.filter(function (s) { return s.id !== cur.id; });
        state.setId = state.defaultSetId || (state.sets[0] && state.sets[0].id) || null;
        state.encode.result = null; state.encode.savedStoryId = null;
        try { if (state.setId) localStorage.setItem(STORAGE_SET, String(state.setId)); } catch (e) {}
        loadPegs(state.setId).then(function () {
          state.storyStatus = 'Deleted peg set "' + cur.name + '".'; state.storyStatusError = false;
          renderPage(); toastMsg('Peg set deleted');
        });
      });
  }
  function savePeg() {
    if (state.editingSlot === null || state.savingPeg) return;
    var draft = state.pegDraft;
    if (!cleanText(draft.character)) {
      state.storyStatus = 'A peg needs a character name.'; state.storyStatusError = true; renderPage(); return;
    }
    state.savingPeg = true;
    requestJson('/api/mnemonics/pegs/' + encodeURIComponent(String(state.setId)) + '/' + encodeURIComponent(state.editingSlot), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        character: draft.character, action: draft.action,
        initials: draft.initials, note: draft.note
      })
    }).then(function (res) {
      state.savingPeg = false;
      if (!res.ok) { state.storyStatus = errText(res.data, 'Could not save that peg.'); state.storyStatusError = true; renderPage(); return; }
      var saved = res.data.peg;
      if (saved) {
        state.pegs = state.pegs.map(function (p) { return p.slot === saved.slot ? saved : p; });
      }
      state.editingSlot = null;
      state.storyStatus = 'Saved peg ' + (saved ? saved.slot : draft.slot) + '.'; state.storyStatusError = false;
      renderPage(); toastMsg('Peg saved');
    });
  }
  function importPegFile(file) {
    if (!file || !state.setId) return;
    state.ui.importStatus = 'Importing ' + file.name + '...'; state.ui.importError = false;
    renderPage();
    fetch('/api/mnemonics/sets/' + encodeURIComponent(String(state.setId)) + '/import?filename=' + encodeURIComponent(file.name), {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      body: file
    }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d || {} }; }); })
      .then(function (res) {
        if (!res.ok || !res.data.ok) {
          state.ui.importStatus = errText(res.data, 'Could not import that file.');
          state.ui.importError = true; renderPage(); return;
        }
        if (Array.isArray(res.data.pegs)) state.pegs = res.data.pegs;
        if (res.data.set) {
          var fresh = res.data.set;
          state.sets = state.sets.map(function (s) { return s.id === fresh.id ? Object.assign({}, s, fresh) : s; });
        }
        var errs = Array.isArray(res.data.errors) ? res.data.errors : [];
        state.ui.importStatus = 'Imported ' + (res.data.imported || 0) + ' pegs (' + (res.data.added || 0) + ' new, ' + (res.data.updated || 0) + ' updated)' +
          (res.data.skipped ? ', ' + res.data.skipped + ' skipped' : '') + '.' + (errs.length ? ' ' + errs[0] : '');
        state.ui.importError = false;
        renderPage(); toastMsg('Pegs imported');
      }).catch(function (e) {
        state.ui.importStatus = (e && e.message) ? String(e.message) : 'Could not import that file.';
        state.ui.importError = true; renderPage();
      });
  }
  function downloadExport(fmt) {
    if (!state.setId) return;
    var url = '/api/mnemonics/export?set=' + encodeURIComponent(String(state.setId)) + '&format=' + encodeURIComponent(fmt);
    try {
      var a = document.createElement('a');
      a.href = url; a.download = '';
      a.style.display = 'none'; document.body.appendChild(a); a.click(); a.remove();
      toastMsg('Downloading pegs as ' + fmt.toUpperCase());
    } catch (e) {
      try { window.location.href = url; } catch (e2) {}
    }
  }
  function encodeNow() {
    if (state.encode.busy) return Promise.resolve();
    var number = String(state.encode.number || '').trim();
    if (!number) { state.encode.error = 'Enter a number to encode.'; renderPage(); return Promise.resolve(); }
    state.encode.busy = true; state.encode.error = ''; state.encode.status = ''; state.encode.statusError = false;
    renderPage();
    return requestJson('/api/mnemonics/encode', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ number: number, chunk_size: state.encode.chunkSize, set_id: state.setId })
    }).then(function (res) {
      state.encode.busy = false;
      if (!res.ok) { state.encode.error = errText(res.data, 'Could not encode that number.'); renderPage(); return; }
      state.encode.result = {
        number: res.data.number, chunk_size: res.data.chunk_size,
        chunks: res.data.chunks || [], story: res.data.story || '',
        digit_letters: res.data.digit_letters || state.digitLetters,
        chunk_count: res.data.chunk_count
      };
      state.encode.number = res.data.number;
      state.encode.savedStoryId = null; state.encode.savedTitle = ''; state.encode.savedSource = '';
      state.encode.editing = false;
      renderPage();
    }).catch(function (e) {
      state.encode.busy = false;
      state.encode.error = (e && e.message) ? String(e.message) : 'Could not encode that number.';
      renderPage();
    });
  }
  function decodeNow() {
    if (state.decode.busy) return;
    var text = String(state.decode.text || '').trim();
    if (!text) { state.decode.error = 'Paste a character list, initials or story first.'; renderPage(); return; }
    state.decode.busy = true; state.decode.error = '';
    renderPage();
    requestJson('/api/mnemonics/decode', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: text, set_id: state.setId })
    }).then(function (res) {
      state.decode.busy = false;
      if (!res.ok) { state.decode.error = errText(res.data, 'Could not decode that text.'); state.decode.result = null; renderPage(); return; }
      state.decode.result = { digits: res.data.digits || '', slots: res.data.slots || [] };
      renderPage();
    });
  }
  function applySavedStory(story) {
    state.encode.result = {
      number: story.number, chunk_size: story.chunk_size,
      chunks: story.chunks || [], story: story.story || '',
      digit_letters: state.digitLetters, chunk_count: (story.chunks || []).length
    };
    state.encode.number = story.number;
    state.encode.chunkSize = story.chunk_size || 4;
    state.encode.savedStoryId = story.id;
    state.encode.savedTitle = story.title || '';
    state.encode.savedSource = story.source || 'manual';
    state.encode.editing = false;
    state.encode.status = ''; state.encode.statusError = false;
    state.encode.error = '';
  }
  function saveStory(study) {
    if (state.encode.saving || !state.encode.result) return Promise.resolve();
    if (state.encode.savedStoryId) {
      return study ? practiceStory(state.encode.savedStoryId) : Promise.resolve();
    }
    var result = state.encode.result;
    state.encode.saving = true; state.encode.status = ''; state.encode.statusError = false;
    renderPage();
    return requestJson('/api/mnemonics/stories', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        number: result.number, chunk_size: result.chunk_size, set_id: state.setId,
        title: state.encode.savedTitle || '',
        story: result.story || '', source: 'manual', study: false
      })
    }).then(function (res) {
      state.encode.saving = false;
      if (!res.ok) { state.encode.status = errText(res.data, 'Could not save that story.'); state.encode.statusError = true; renderPage(); return; }
      var story = res.data.story || {};
      applySavedStory(story);
      state.encode.status = 'Saved "' + (story.title || 'number story') + '" to your Number memory library.';
      loadStories().then(function () {
        if (study) return practiceStory(story.id);
        renderPage();
      });
      toastMsg('Story saved');
    }).catch(function (e) {
      state.encode.saving = false; state.encode.status = (e && e.message) ? String(e.message) : 'Could not save that story.';
      state.encode.statusError = true; renderPage();
    });
  }
  function saveStoryEdit() {
    if (state.encode.saving || !state.encode.savedStoryId) return;
    var title = cleanText(state.encode.editTitle || '');
    var storyText = String(state.encode.editStory || '').trim();
    if (!title) { state.encode.status = 'Give the story a title.'; state.encode.statusError = true; renderPage(); return; }
    if (storyText.length < 12) { state.encode.status = 'The story needs at least 12 characters.'; state.encode.statusError = true; renderPage(); return; }
    state.encode.saving = true; renderPage();
    requestJson('/api/mnemonics/stories/' + encodeURIComponent(String(state.encode.savedStoryId)), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: title, story: storyText })
    }).then(function (res) {
      state.encode.saving = false;
      if (!res.ok) { state.encode.status = errText(res.data, 'Could not update that story.'); state.encode.statusError = true; renderPage(); return; }
      var story = res.data.story || {};
      applySavedStory(story);
      state.encode.status = 'Story updated.'; state.encode.statusError = false;
      loadStories().then(renderPage);
      toastMsg('Story updated');
    });
  }
  function practiceStory(storyId) {
    if (!storyId || state.storyBusyId === storyId) return Promise.resolve();
    state.storyBusyId = storyId;
    state.encode.status = ''; state.storyStatus = ''; state.storyStatusError = false;
    renderPage();
    return requestJson('/api/mnemonics/stories/' + encodeURIComponent(String(storyId)) + '/study', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function (res) {
      state.storyBusyId = null;
      if (!res.ok) {
        state.storyStatus = errText(res.data, 'Could not add those chunks to review.');
        state.storyStatusError = true;
        state.encode.status = state.storyStatus; state.encode.statusError = true;
        renderPage(); return;
      }
      var added = Number(res.data.added) || 0;
      var existing = Number(res.data.existing) || 0;
      var msg = added > 0
        ? 'Added ' + added + ' chunk card' + (added === 1 ? '' : 's') + ' to spaced review' + (existing ? ' (' + existing + ' already there)' : '') + '.'
        : 'Those ' + (existing || Number(res.data.total) || 0) + ' chunk cards are already in spaced review.';
      state.storyStatus = msg; state.storyStatusError = false;
      state.encode.status = msg; state.encode.statusError = false;
      loadReviewStats();
      renderPage(); toastMsg('Added to review');
    });
  }
  function weaveStory(storyId) {
    if (!storyId || state.encode.weaving) return Promise.resolve();
    if (!state.capabilities.ai_weave_available) {
      state.encode.status = 'AI story polishing is unavailable right now.';
      state.encode.statusError = true; renderPage(); return Promise.resolve();
    }
    state.encode.weaving = true; state.encode.status = 'Weaving your story with Zivo...'; state.encode.statusError = false;
    renderPage();
    return requestJson('/api/mnemonics/stories/' + encodeURIComponent(String(storyId)) + '/weave', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
    }).then(function (res) {
      if (!res.ok) {
        state.encode.weaving = false;
        state.encode.status = res.status === 503 ? errText(res.data, 'AI story weaving is unavailable right now.') : errText(res.data, 'Could not start the story job.');
        state.encode.statusError = true;
        if (res.status === 503) state.capabilities.ai_weave_available = false;
        renderPage(); return;
      }
      var jid = String(res.data.job_id || res.data.id || '');
      if (!jid) {
        state.encode.weaving = false;
        state.encode.status = 'The story job did not start.'; state.encode.statusError = true; renderPage(); return;
      }
      state.encode.jobId = jid;
      pollWeaveJob(jid, storyId);
    }).catch(function (e) {
      state.encode.weaving = false;
      state.encode.status = (e && e.message) ? String(e.message) : 'Could not start the story job.';
      state.encode.statusError = true; renderPage();
    });
  }
  function pollWeaveJob(jobId, storyId) {
    var delay = 900;
    var attempts = 0;
    function tick() {
      if (!state.encode.weaving || state.encode.jobId !== jobId) return;
      attempts += 1;
      requestJson('/api/jobs/' + encodeURIComponent(jobId)).then(function (res) {
        if (!state.encode.weaving || state.encode.jobId !== jobId) return;
        var job = (res.data && (res.data.job || res.data)) || {};
        var st = String(job.status || 'pending');
        if (st === 'ready') {
          state.encode.weaving = false; state.encode.jobId = '';
          var result = job.result || {};
          if (result.story && state.encode.savedStoryId === storyId) {
            state.encode.result = Object.assign({}, state.encode.result, {
              story: result.story.story || result.story,
              digit_letters: state.digitLetters
            });
            state.encode.savedTitle = result.story.title || state.encode.savedTitle;
            state.encode.savedSource = 'ai';
          }
          state.encode.status = 'Zivo polished the story. Save any edits or practice the chunks now.';
          state.encode.statusError = false;
          loadStories().then(function () { if (state.encode.editing === false) renderPage(); else { state.encode.editing = false; renderPage(); } });
          toastMsg('Story polished');
          return;
        }
        if (st === 'failed' || st === 'cancelled') {
          state.encode.weaving = false; state.encode.jobId = '';
          state.encode.status = job.error ? String(job.error) : (st === 'cancelled' ? 'Story weaving was cancelled.' : 'Story weaving failed. The saved story is unchanged.');
          state.encode.statusError = true;
          renderPage(); return;
        }
        state.encode.status = 'Weaving your story with Zivo' + (attempts > 2 ? '...' : '...');
        var stEl = document.querySelector('.nm-stack > .nm-status');
        if (stEl) stEl.textContent = state.encode.status;
        delay = Math.min(4000, Math.round(delay * 1.4));
        setTimeout(tick, delay);
      }).catch(function () {
        if (!state.encode.weaving || state.encode.jobId !== jobId) return;
        delay = Math.min(4000, Math.round(delay * 1.4));
        setTimeout(tick, delay);
      });
    }
    setTimeout(tick, delay);
  }
  function openStory(storyId) {
    requestJson('/api/mnemonics/stories/' + encodeURIComponent(String(storyId))).then(function (res) {
      if (!res.ok || !res.data.story) {
        state.storyStatus = errText(res.data, 'Could not open that story.'); state.storyStatusError = true; renderPage(); return;
      }
      applySavedStory(res.data.story);
      state.tab = 'encode';
      renderPage();
      try { window.scrollTo(0, 0); } catch (e) {}
    });
  }
  function deleteStory(storyId) {
    requestJson('/api/mnemonics/stories/' + encodeURIComponent(String(storyId)), { method: 'DELETE' }).then(function (res) {
      if (!res.ok) { state.storyStatus = errText(res.data, 'Could not delete that story.'); state.storyStatusError = true; renderPage(); return; }
      state.stories = state.stories.filter(function (s) { return s.id !== storyId; });
      state.storyConfirmId = null;
      if (state.encode.savedStoryId === storyId) {
        state.encode.result = null; state.encode.savedStoryId = null; state.encode.savedTitle = '';
        state.encode.savedSource = ''; state.encode.editing = false; state.encode.status = '';
      }
      state.storyStatus = 'Deleted the saved story and its review cards.'; state.storyStatusError = false;
      loadReviewStats();
      renderPage(); toastMsg('Story deleted');
    });
  }
  function copyStory() {
    var text = (state.encode.result && state.encode.result.story) || '';
    if (!text) return;
    var done = function () { state.encode.status = 'Story copied.'; state.encode.statusError = false; renderPage(); toastMsg('Copied'); };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(text) ? done() : null; });
        return;
      }
    } catch (e) {}
    if (fallbackCopy(text)) done();
  }
  function fallbackCopy(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      var ok = document.execCommand && document.execCommand('copy');
      ta.remove(); return !!ok;
    } catch (e) { return false; }
  }
  function playStory() {
    var text = (state.encode.result && state.encode.result.story) || '';
    if (!text) return;
    try { if (state.audio) { state.audio.pause(); state.audio = null; } } catch (e) {}
    state.encode.status = 'Preparing audio...'; state.encode.statusError = false;
    renderPage();
    var ttsPromise = (window.ZivoEta && typeof window.ZivoEta.ttsAsync === 'function')
      ? window.ZivoEta.ttsAsync({ text: text, speed: 1 })
      : Promise.resolve({ ok: false, status: 0, data: { ok: false, error: 'Read aloud is unavailable right now.' } });
    ttsPromise.then(function (res) {
      if (!res.ok || !res.data.audio_b64) {
        state.encode.status = 'Read aloud is unavailable right now.'; state.encode.statusError = true; renderPage(); return;
      }
      try {
        var audio = new Audio('data:audio/wav;base64,' + res.data.audio_b64);
        state.audio = audio;
        state.encode.status = 'Playing the story aloud.'; state.encode.statusError = false;
        renderPage();
        audio.play().catch(function () {
          state.encode.status = 'Tap Play aloud again to hear the story.'; renderPage();
        });
        audio.addEventListener('ended', function () {
          if (state.audio === audio && state.encode.result) {
            state.encode.status = ''; state.encode.statusError = false; renderPage();
          }
        });
      } catch (e) {
        state.encode.status = 'Read aloud is unavailable right now.'; state.encode.statusError = true; renderPage();
      }
    }).catch(function () {
      state.encode.status = 'Read aloud is unavailable right now.'; state.encode.statusError = true; renderPage();
    });
  }
  function seedPegs() {
    if (state.seedBusy || !state.setId) return;
    state.seedBusy = true; state.seedStatus = ''; state.seedError = false;
    renderPage();
    requestJson('/api/mnemonics/sets/' + encodeURIComponent(String(state.setId)) + '/seed', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ direction: state.seedDirection })
    }).then(function (res) {
      state.seedBusy = false;
      if (!res.ok) { state.seedStatus = errText(res.data, 'Could not add peg cards to review.'); state.seedError = true; renderPage(); return; }
      var added = Number(res.data.added) || 0;
      var existing = Number(res.data.existing) || 0;
      state.seedStatus = added > 0
        ? 'Added ' + added + ' peg card' + (added === 1 ? '' : 's') + ' to spaced review' + (existing ? ' (' + existing + ' already there)' : '') + '.'
        : 'All ' + (existing || Number(res.data.total) || 0) + ' peg cards were already in spaced review.';
      state.seedError = false;
      loadReviewStats();
      renderPage();
      try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e) {}
      toastMsg('Pegs added to review');
    });
  }
  function randomPeg() {
    var pool = state.pegs.filter(function (p) { return p && p.character && p.character.trim(); });
    if (!pool.length) return null;
    return pool[Math.floor(Math.random() * pool.length)];
  }
  function startDrill() {
    state.drill.mode = state.drill.mode || 'digit_to_peg';
    if (state.drill.mode === 'digit_to_letter') {
      var digits = '0123456789';
      var d = digits.charAt(Math.floor(Math.random() * 10));
      state.drill.current = {
        mode: 'digit_to_letter', digit: d, prompt: 'Digit ' + d,
        subprompt: 'Which letter does ' + d + ' stand for in the secret code?',
        placeholder: 'Type one letter', expected: state.digitLetters[d] || DEFAULT_LETTERS[d],
        kind: 'letter'
      };
    } else {
      var peg = randomPeg();
      if (!peg) {
        state.storyStatus = 'Add characters to your peg set first, then start a drill.';
        state.storyStatusError = true; renderPage(); return;
      }
      if (state.drill.mode === 'peg_to_digit') {
        var label = peg.character + (peg.initials ? ' (' + peg.initials + ')' : '') + (peg.action ? ' - ' + peg.action : '');
        state.drill.current = {
          mode: 'peg_to_digit', peg: peg, prompt: peg.character,
          subprompt: (peg.initials ? peg.initials + ' - ' : '') + (peg.action || 'Which two digits make this peg?'),
          placeholder: 'Type the two digits', expected: peg.slot, kind: 'digits'
        };
      } else {
        state.drill.current = {
          mode: 'digit_to_peg', peg: peg, prompt: peg.slot,
          subprompt: 'Name the character or type its two initials.',
          placeholder: 'Character or initials', expectedCharacter: peg.character,
          expectedInitials: peg.initials || initialsForSlot(peg.slot), kind: 'name'
        };
      }
    }
    state.drill.answer = ''; state.drill.feedback = null;
    renderPage();
    var inp = document.getElementById('nmDrillAnswer');
    if (inp) { try { inp.focus({ preventScroll: true }); } catch (e) {} }
  }
  function checkDrill() {
    var cur = state.drill.current;
    if (!cur || state.drill.feedback) return;
    var answer = String(state.drill.answer || '').trim();
    if (!answer) { state.drill.feedback = { ok: false, text: 'Type an answer first, or press Skip.' }; renderPage(); return; }
    var ok = false;
    var text = '';
    if (cur.kind === 'letter') {
      ok = answer.toUpperCase() === String(cur.expected || '').toUpperCase();
      text = ok ? '' : (String(cur.digit) + ' is ' + String(cur.expected) + '.');
    } else if (cur.kind === 'digits') {
      ok = normDigits(answer) === String(cur.expected || '');
      text = ok ? '' : (String(cur.expected) + ' is ' + cur.peg.character + (cur.peg.action ? ' - ' + cur.peg.action : '') + '.');
    } else {
      var given = normWords(answer);
      var charNorm = normWords(cur.expectedCharacter);
      var initNorm = normWords(cur.expectedInitials);
      ok = !!given && (given === charNorm || given === initNorm);
      text = ok ? '' : (String(cur.peg.slot) + ' is ' + cur.expectedCharacter + ' (' + cur.expectedInitials + ')' + (cur.peg.action ? ' - ' + cur.peg.action : '') + '.');
    }
    state.drill.total += 1;
    if (ok) state.drill.correct += 1;
    state.drill.feedback = { ok: ok, text: text };
    renderPage();
  }
  function nextDrill() {
    state.drill.feedback = null; state.drill.answer = '';
    startDrill();
  }

  /* -- Export / public API ---------------------------------------------- */
  window.ZivoNumbers = {
    load: load,
    refresh: function () { return load({ force: true }); },
    openStory: openStory,
    state: function () { return state; },
    renderPage: renderPage
  };
})();
