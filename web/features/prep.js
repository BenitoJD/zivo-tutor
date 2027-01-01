/* Zivo MCQ Machine (Prep): chooser, exam/subject/topic browse, search and the
   distraction-free endless quiz room with instant feedback and resume. */
(function () {
  'use strict';
  if (window.ZivoPrep && window.ZivoPrep.__prepInstalled) return;

  var API = '/api/prep';
  var STORE_KEY = 'zivo-prep-last-session';
  var LETTERS = ['A', 'B', 'C', 'D', 'E'];
  var REASONS = [
    ['wrong_answer', 'The marked answer looks wrong'],
    ['multiple_correct', 'Two options look correct / no correct option'],
    ['explanation_wrong', 'The explanation is wrong or unclear'],
    ['unclear', 'The question is unclear or has a typo'],
    ['outdated', 'Out of date / outdated fact'],
    ['duplicate', "Duplicate (I've seen this before)"],
    ['off_topic', 'Off-topic / not in my syllabus'],
    ['inappropriate', 'Inappropriate or offensive'],
    ['other', 'Something else']
  ];

  var ICONS = {
    search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="10.8" cy="10.8" r="6.4"/><path d="m15.5 15.5 4.7 4.7"/></svg>',
    refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12a7 7 0 1 1-2.1-5"/><path d="M19 4v4h-4"/></svg>',
    shuffle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7h3c4 0 6 10 10 10h4"/><path d="M3 17h3c1.6 0 2.7-1.6 3.6-3.4"/><path d="M14.4 8.4C15.3 7 16.3 7 18 7h4"/><path d="m18 4 3 3-3 3"/><path d="m18 14 3 3-3 3"/></svg>',
    spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M12 3v5M12 16v5M3 12h5M16 12h5"/><path d="m5.8 5.8 3 3M15.2 15.2l3 3M18.2 5.8l-3 3M8.8 15.2l-3 3"/></svg>',
    target: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="7.8"/><circle cx="12" cy="12" r="3.4"/><path d="M12 2.4v2.8M12 18.8v2.8M2.4 12h2.8M18.8 12h2.8"/></svg>',
    news: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.6" y="5" width="16.8" height="14" rx="2.2"/><path d="M7.2 9h5.6M7.2 12h9.6M7.2 15h6.4"/><path d="M16.6 8.6h1.2"/></svg>',
    pillar: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h16M6 20V9.5M10 20V9.5M14 20V9.5M18 20V9.5M3.5 9.5h17L12 4 3.5 9.5Z"/></svg>',
    layers: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 4 8 4-8 4-8-4 8-4Z"/><path d="m4 12 8 4 8-4M4 16l8 4 8-4"/></svg>',
    bank: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 9.5 12 4l8.5 5.5M4.5 10v8M8.5 10v8M12 10v8M15.5 10v8M19.5 10v8M3 20h18M4 10h16"/></svg>',
    rails: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="3.8" width="10" height="12" rx="2.2"/><path d="M7 10h10M9.3 3.8V10M14.7 3.8V10M7 20l1.8-4.2M17 20l-1.8-4.2M6 20h12"/></svg>',
    compass: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.4"/><path d="m15.6 8.4-2 5.2-5.2 2 2-5.2 5.2-2Z"/></svg>',
    pulse: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l2-5 4 10 2.5-5H21"/></svg>',
    key: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="12" r="4"/><path d="M12 12h9M17 12v3M20 12v2"/></svg>',
    book: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15.5H6.5A2.5 2.5 0 0 0 4 21V5.5Z"/><path d="M4 18.5A2.5 2.5 0 0 1 6.5 16H20M8 7.5h7M8 11h5"/></svg>',
    board: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.4" y="4.8" width="17.2" height="11.4" rx="2"/><path d="M8 20l2-3.8M16 20l-2-3.8M7.2 9h6M7.2 12h4"/></svg>',
    code: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m9 8-4 4 4 4M15 8l4 4-4 4M13 6l-2 12"/></svg>',
    calc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="3.5" width="14" height="17" rx="2.2"/><path d="M8.5 7.5h7M8.5 11.4h1M12 11.4h1M15.5 11.4h1M8.5 14.6h1M12 14.6h1M15.5 14.6h1M8.5 17.6h1M12 17.6h1M15.5 17.6h1"/></svg>',
    shield: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3.5 19 6v5.5c0 4.2-2.8 7.3-7 9-4.2-1.7-7-4.8-7-9V6l7-2.5Z"/><path d="m9 12 2 2 4-4.5"/></svg>',
    shelf: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h6v14H4zM11 4h5v16h-5zM17 8h3v12h-3z"/><path d="M2 20h20"/></svg>',
    asterisk: '<svg viewBox="0 0 120 120" fill="none" stroke="currentColor" stroke-width="5.5" stroke-linecap="round"><path d="M60 16v88M16 60h88M29 29l62 62M91 29l-62 62"/></svg>',
    arrow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    emptyShelf: '<svg viewBox="0 0 120 120" fill="none"><rect x="14" y="34" width="17" height="56" rx="2" fill="currentColor" opacity=".22"/><rect x="35" y="22" width="22" height="68" rx="2" fill="currentColor" opacity=".44"/><rect x="61" y="42" width="14" height="48" rx="2" fill="currentColor" opacity=".68"/><rect x="79" y="28" width="20" height="62" rx="2" fill="currentColor"/><path d="M25 42h0M46 30v48M68 50v30M89 34V76" stroke="var(--paper)" stroke-width="2.4" stroke-linecap="round" opacity=".7"/><path d="M8 92h104" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><path d="M48 18h52M60 10h28" stroke="currentColor" stroke-width="2" stroke-linecap="round" opacity=".32"/><path d="M96 96l8 8M30 100h22" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" opacity=".45"/></svg>'
  };
  function pad2(n) { return (Number(n) < 10 ? '0' : '') + Number(n); }
  function svgInto(node, icon) { node.innerHTML = icon || ''; return node; }
  function examVisual(ex) {
    var cat = String((ex && ex.category) || '').toLowerCase();
    var slug = String((ex && ex.slug) || '');
    if (slug.indexOf('software') >= 0) return { tone: 'tone-blue', icon: ICONS.code };
    if (slug === 'aptitude' || cat.indexOf('aptitude') >= 0) return { tone: 'tone-ochre', icon: ICONS.calc };
    if (cat.indexOf('civil') >= 0) return { tone: 'tone-blue', icon: ICONS.pillar };
    if (cat.indexOf('ssc') >= 0) return { tone: 'tone-ochre', icon: ICONS.layers };
    if (cat.indexOf('bank') >= 0) return { tone: 'tone-green', icon: ICONS.bank };
    if (cat.indexOf('rail') >= 0) return { tone: 'tone-coral', icon: ICONS.rails };
    if (cat.indexOf('engine') >= 0) return { tone: 'tone-ochre', icon: ICONS.compass };
    if (cat.indexOf('medic') >= 0) return { tone: 'tone-coral', icon: ICONS.pulse };
    if (cat.indexOf('entrance') >= 0) return { tone: 'tone-ink', icon: ICONS.key };
    if (cat.indexOf('school') >= 0) return { tone: 'tone-ochre', icon: ICONS.book };
    if (cat.indexOf('teach') >= 0) return { tone: 'tone-green', icon: ICONS.board };
    if (cat.indexOf('defen') >= 0) return { tone: 'tone-ink', icon: ICONS.shield };
    return { tone: 'tone-blue', icon: ICONS.spark };
  }

  var state = {
    home: null, homeLoading: false, homeError: '',
    affairs: null, affairsLoading: false, affairsError: '', affairsSeq: 0,
    affairsPeriod: 'all', affairsYear: '', affairsDate: '',
    papers: null, papersLoading: false, papersError: '', papersSeq: 0,
    papersExam: '', papersYear: '',
    view: 'home', exam: null, examLoading: false, examError: '', examToken: 0,
    breakdownOpen: false,
    searchQ: '', searchTimer: 0, searchSeq: 0, searchResults: null, searchLoading: false, searchError: '',
    roomOpen: false, roomLoading: false, session: null, queue: [], current: null,
    feedback: null, answerBusy: false, selected: null, shownAt: 0,
    inputMode: 'single', multiSubmitEl: null, numericInputEl: null, numericSubmitEl: null,
    nextPromise: null, exhaustedInfo: null, summary: null, ending: false,
    reportOpen: false, reportReason: '', reportBusy: false,
    reportedItems: {}, seenContent: {}, optEls: null, feedbackEl: null, qcard: null, qmainEl: null, qasideEl: null, checkingEl: null, answerHintEl: null,
    built: false, roomEls: null, observerBound: false, startToken: 0
  };

  function mk(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function button(label, cls, onClick, id) {
    var b = mk('button', cls, label);
    b.type = 'button';
    if (id) b.id = id;
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(API + path, init).then(function (res) {
      return res.text().then(function (raw) {
        var data = {};
        try { data = raw ? JSON.parse(raw) : {}; } catch (e) { data = {}; }
        return { ok: !!res.ok && !(data && data.ok === false), status: res.status, data: data || {} };
      });
    }).catch(function (e) {
      return { ok: false, status: 0, data: { error: (e && e.message) ? String(e.message) : 'Could not reach Zivo.' } };
    });
  }
  function apiError(res, fallback) {
    return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
  }
  function currentPage() { return (document.body && document.body.dataset && document.body.dataset.page) || 'tutor'; }
  function isStandalone() { return !!(document.body && document.body.dataset && document.body.dataset.surface === 'mcq'); }
  function isCurrentAffairsRoute() {
    try {
      if (document.body && document.body.dataset && document.body.dataset.mcqView === 'current-affairs') return true;
      return String(window.location.pathname || '').indexOf('/mcq/current-affairs') === 0;
    } catch (e) { return false; }
  }
  function isPreviousYearRoute() {
    try {
      if (document.body && document.body.dataset && document.body.dataset.mcqView === 'previous-year') return true;
      return String(window.location.pathname || '').indexOf('/mcq/previous-year') === 0;
    } catch (e) { return false; }
  }
  function notifyCoachContext() {
    // Let the Ask Zivo rail swap to the new question's own thread at once.
    try { window.dispatchEvent(new Event('zivo:coach-context')); } catch (e) {}
  }
  function clearNode(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }

  // ── Prepare page: chooser / exam / search ───────────────────────────────
  function sectionHead(no, title, note) {
    var head = mk('div', 'prep-block-head');
    head.appendChild(mk('span', 'prep-sec-no', no || ''));
    head.appendChild(mk('h2', 'prep-sec-title', title || ''));
    head.appendChild(mk('span', 'prep-rule-line'));
    if (note) head.appendChild(mk('span', 'prep-sec-note', note));
    return head;
  }

  function buildMast(home) {
    var mast = mk('section', 'prep-mast');
    if (!isStandalone()) {
      var top = mk('div', 'prep-mast-top');
      var brand = mk('div', 'prep-brandline');
      var wm = mk('span', 'prep-wordmark');
      wm.innerHTML = 'zivo<i>.</i>';
      brand.appendChild(wm);
      brand.appendChild(mk('span', 'prep-mast-rule'));
      brand.appendChild(mk('span', 'prep-mast-eyebrow', 'MCQ practice'));
      top.appendChild(brand);
      var actions = mk('div', 'prep-mast-actions');
      var rb = button('Refresh', 'prep-ghost-btn', function () { load(true); }, 'prepRefreshBtn');
      var ri = mk('span', 'prep-icon');
      svgInto(ri, ICONS.refresh);
      rb.insertBefore(ri, rb.firstChild);
      actions.appendChild(rb);
      top.appendChild(actions);
      mast.appendChild(top);
    }

    var grid = mk('div', 'prep-mast-grid');
    var copy = mk('div', 'prep-mast-copy');
    copy.appendChild(mk('span', 'prep-mast-eyebrow', 'Start here'));
    var h1 = mk('h1', 'page-title prep-title');
    h1.innerHTML = 'Prepare for <em>what\'s next.</em>';
    copy.appendChild(h1);
    var lede = mk('p', 'prep-lede');
    lede.innerHTML = 'Pick an exam, a subject, or a single half-remembered topic. Every answer comes with a clear explanation, and <b>no question comes back twice.</b>';
    copy.appendChild(lede);

    var box = mk('div', 'prep-search-box');
    var si = mk('span', 'prep-search-ico');
    svgInto(si, ICONS.search);
    box.appendChild(si);
    var input = mk('input', '');
    input.id = 'prepSearchInput';
    input.type = 'search';
    input.placeholder = 'Search a topic, subject or exam';
    input.setAttribute('aria-label', 'Search exams, subjects or topics');
    input.value = state.searchQ;
    input.addEventListener('input', function () {
      state.searchQ = input.value || '';
      if (state.searchTimer) clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(runSearch, 180);
    });
    box.appendChild(input);
    var sbtn = button('Search', 'prep-search-btn', function () {
      if (state.searchTimer) clearTimeout(state.searchTimer);
      runSearch();
    }, 'prepSearchBtn');
    box.appendChild(sbtn);
    copy.appendChild(box);
    var hint = mk('p', 'prep-search-hint');
    hint.id = 'prepSearchHint';
    hint.innerHTML = 'Try <b>Fundamental Rights</b>, <b>Percentage</b>, or <b>Python</b>';
    copy.appendChild(hint);
    var resWrap = mk('div', 'prep-search-results');
    resWrap.id = 'prepSearchResults';
    copy.appendChild(resWrap);
    grid.appendChild(copy);

    var shelf = mk('div', 'prep-shelf-card');
    if (state.breakdownOpen) shelf.classList.add('is-open');
    shelf.id = 'prepShelfCard';
    var sh = mk('div', 'prep-shelf-head');
    sh.appendChild(mk('span', 'prep-shelf-label', 'Your shelf'));
    sh.appendChild(mk('span', 'prep-shelf-mark', 'Est. today'));
    shelf.appendChild(sh);
    var hasHome = !!(home && home.pool);
    var items = hasHome ? Number(home.pool.items || 0) : null;
    var totalBtn = button('', 'prep-shelf-total', function () {
      if (!state.home || !state.home.pool) return;
      toggleBreakdown();
    }, 'prepShelfToggle');
    totalBtn.setAttribute('aria-expanded', state.breakdownOpen ? 'true' : 'false');
    totalBtn.setAttribute('aria-controls', 'prepBreakdown');
    totalBtn.disabled = !hasHome;
    var num = mk('span', 'prep-shelf-number');
    num.appendChild(mk('b', '', hasHome ? String(items) : '…'));
    num.appendChild(mk('span', '', 'questions available now'));
    totalBtn.appendChild(num);
    var totalAct = mk('span', 'prep-shelf-action');
    totalAct.appendChild(mk('span', 'prep-shelf-action-text', state.breakdownOpen ? 'Hide breakdown' : 'See breakdown'));
    var chev = mk('span', 'prep-shelf-chevron');
    svgInto(chev, '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>');
    totalAct.appendChild(chev);
    totalBtn.appendChild(totalAct);
    shelf.appendChild(totalBtn);
    var stats = mk('div', 'prep-shelf-stats');
    var s1 = mk('div', ''); s1.appendChild(mk('b', '', home && Array.isArray(home.exams) ? String(home.exams.length) : '…')); s1.appendChild(mk('span', '', 'exams and tracks')); stats.appendChild(s1);
    var s2 = mk('div', ''); s2.appendChild(mk('b', '', home && Array.isArray(home.subjects) ? String(home.subjects.length) : '…')); s2.appendChild(mk('span', '', 'subjects open')); stats.appendChild(s2);
    shelf.appendChild(stats);
    shelf.appendChild(mk('p', 'prep-shelf-foot', 'Every answer explained. No question asked twice.'));
    var aster = mk('span', 'prep-shelf-asterisk');
    svgInto(aster, ICONS.asterisk);
    shelf.appendChild(aster);
    grid.appendChild(shelf);
    mast.appendChild(grid);
    return mast;
  }

  function toggleBreakdown() {
    state.breakdownOpen = !state.breakdownOpen;
    var panel = document.getElementById('prepBreakdown');
    var btn = document.getElementById('prepShelfToggle');
    var card = document.getElementById('prepShelfCard');
    if (panel) panel.hidden = !state.breakdownOpen;
    if (btn) btn.setAttribute('aria-expanded', state.breakdownOpen ? 'true' : 'false');
    if (card) card.classList.toggle('is-open', state.breakdownOpen);
    var label = btn && btn.querySelector('.prep-shelf-action-text');
    if (label) label.textContent = state.breakdownOpen ? 'Hide breakdown' : 'See breakdown';
    if (state.breakdownOpen && panel) {
      try { panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (e) {}
    }
  }

  function breakdownRow(name, meta, onClick) {
    var b = button('', 'prep-breakdown-row', onClick);
    b.appendChild(mk('span', 'prep-breakdown-row-name', name || ''));
    if (meta) b.appendChild(mk('span', 'prep-breakdown-row-meta', meta));
    b.appendChild(mk('span', 'prep-breakdown-row-go', '→'));
    return b;
  }

  function breakdownColumn(title, kicker, rows, emptyText) {
    var col = mk('div', 'prep-breakdown-col');
    var head = mk('div', 'prep-breakdown-col-head');
    head.appendChild(mk('span', 'prep-breakdown-kicker', kicker));
    head.appendChild(mk('h3', '', title));
    col.appendChild(head);
    if (!rows.length) {
      col.appendChild(mk('p', 'prep-inline-empty', emptyText));
      return col;
    }
    var list = mk('div', 'prep-breakdown-list');
    rows.forEach(function (row) { list.appendChild(row); });
    col.appendChild(list);
    return col;
  }

  function buildBreakdown(home) {
    var sec = mk('section', 'prep-breakdown');
    sec.id = 'prepBreakdown';
    sec.setAttribute('aria-label', 'Available questions by exam, subject and topic');
    if (!state.breakdownOpen) sec.hidden = true;
    if (!home) return sec;
    var total = Number((home.pool && home.pool.items) || 0);
    var exams = Array.isArray(home.exams) ? home.exams : [];
    var subjects = Array.isArray(home.subjects) ? home.subjects : [];
    var topics = Array.isArray(home.topics) ? home.topics : [];
    var head = mk('div', 'prep-breakdown-head');
    var copy = mk('div', 'prep-breakdown-copy');
    copy.appendChild(mk('span', 'prep-kicker', total + ' available now'));
    copy.appendChild(mk('h2', 'prep-sec-title', 'Every question, broken down.'));
    copy.appendChild(mk('p', 'prep-breakdown-note', 'Tap an exam, subject or topic to go straight there. A question can sit in more than one exam.'));
    head.appendChild(copy);
    var close = button('Hide breakdown', 'prep-btn is-sm', function () { toggleBreakdown(); }, 'prepBreakdownClose');
    head.appendChild(close);
    sec.appendChild(head);
    var grid = mk('div', 'prep-breakdown-grid');
    var examRows = exams.map(function (ex) {
      var subCount = Array.isArray(ex.subjects) ? ex.subjects.length : 0;
      var meta = Number(ex.item_count || 0) + ' questions · ' + subCount + (subCount === 1 ? ' subject' : ' subjects') + ' · ' + Number(ex.topic_count || 0) + (Number(ex.topic_count || 0) === 1 ? ' topic' : ' topics');
      return breakdownRow(ex.title || ex.slug, meta, function () { openExam(ex.slug); });
    });
    var subjectRows = subjects.map(function (s) {
      var meta = Number(s.item_count || 0) + ' questions · ' + Number(s.topic_count || 0) + (Number(s.topic_count || 0) === 1 ? ' topic' : ' topics');
      return breakdownRow(s.title || s.slug, meta, function () { startScope({ kind: 'subject', subject_id: s.id }); });
    });
    var topicRows = topics.map(function (t) {
      var meta = Number(t.item_count || 0) + ' questions' + (t.subject_title ? ' · ' + t.subject_title : '');
      return breakdownRow(t.title || t.slug, meta, function () { startScope({ kind: 'topic', topic_id: t.id }); });
    });
    grid.appendChild(breakdownColumn('By exam', exams.length + ' exams and tracks', examRows, 'Exams are being added.'));
    grid.appendChild(breakdownColumn('By subject', subjects.length + ' subjects', subjectRows, 'Subjects are being added.'));
    grid.appendChild(breakdownColumn('By topic', topics.length + ' topics', topicRows, 'Topics are being added.'));
    sec.appendChild(grid);
    return sec;
  }

  function renderPage() {
    if (!document.body || currentPage() !== 'prepare') return;
    var host = document.getElementById('pagePrepare');
    if (!host) return;
    clearNode(host);
    if (state.view === 'previous_year') { renderPreviousYearView(host); return; }
    if (state.view === 'current_affairs') { renderCurrentAffairsView(host); return; }
    if (state.view === 'exam') { renderExamView(host); return; }
    renderHome(host);
  }

  function papersScope(extra) {
    var scope = { kind: 'previous_year' };
    if (extra && typeof extra === 'object') {
      if (extra.exam_slug) scope.exam_slug = extra.exam_slug;
      if (extra.year) scope.year = String(extra.year);
      if (extra.paper_slug) scope.paper_slug = extra.paper_slug;
    } else {
      if (state.papersExam) scope.exam_slug = state.papersExam;
      if (state.papersYear) scope.year = state.papersYear;
    }
    return scope;
  }

  function fetchPreviousYear() {
    state.papersLoading = true;
    state.papersError = '';
    state.papersSeq = (state.papersSeq || 0) + 1;
    var token = state.papersSeq;
    renderPage();
    var query = '';
    var bits = [];
    if (state.papersExam) bits.push('exam_slug=' + encodeURIComponent(state.papersExam));
    if (state.papersYear) bits.push('year=' + encodeURIComponent(state.papersYear));
    if (bits.length) query = '?' + bits.join('&');
    return api('/previous-year' + query).then(function (res) {
      if (token !== state.papersSeq) return res;
      state.papersLoading = false;
      if (res.ok) { state.papers = res.data; state.papersError = ''; }
      else { state.papersError = apiError(res, 'Previous year papers are unavailable right now.'); }
      if (currentPage() === 'prepare' && state.view === 'previous_year') renderPage();
      return res;
    });
  }

  function setPapersFilter(examSlug, year) {
    state.papersExam = examSlug || '';
    state.papersYear = year || '';
    fetchPreviousYear();
  }

  function renderPreviousYearView(host) {
    var wrap = mk('div', 'prep-home prep-papers-view');
    wrap.id = 'prepPreviousYear';
    host.appendChild(wrap);
    var hero = mk('section', 'prep-affairs-hero prep-papers-hero');
    hero.appendChild(mk('span', 'prep-mast-eyebrow', 'Previous year question papers'));
    var h1 = mk('h1', 'page-title prep-title');
    h1.innerHTML = 'Previous year question papers, <em>sorted by exam.</em>';
    hero.appendChild(h1);
    var lede = mk('p', 'prep-lede');
    lede.textContent = 'Real question papers collected from official exam sources and the open web, with answer keys matched question by question. Practise one exam, one year or one full paper.';
    hero.appendChild(lede);
    var actions = mk('div', 'prep-affairs-actions');
    var start = button('Start previous year practice', 'prep-btn is-primary', function () { startScope(papersScope()); }, 'prepPreviousYearStart');
    start.appendChild(mk('span', 'prep-btn-arrow', '→'));
    actions.appendChild(start);
    var back = mk('a', 'prep-btn prep-back-btn', '← All practice');
    back.href = '/mcq/';
    actions.appendChild(back);
    hero.appendChild(actions);
    wrap.appendChild(hero);

    if (state.papersLoading && !state.papers) {
      var lb = mk('div', 'prep-loading-box');
      lb.id = 'prepPreviousYearLoading';
      var dots = mk('span', 'prep-loading-dots');
      dots.appendChild(mk('i', '')); dots.appendChild(mk('i', '')); dots.appendChild(mk('i', ''));
      lb.appendChild(dots);
      lb.appendChild(mk('span', '', 'Gathering previous year papers'));
      wrap.appendChild(lb);
      return;
    }
    if (state.papersError && !state.papers) {
      var err = mk('div', 'prep-error-box');
      err.appendChild(mk('p', 'prep-inline-error', state.papersError));
      err.appendChild(button('Try again', 'prep-btn is-primary', function () { fetchPreviousYear(); }, 'prepPreviousYearRetryBtn'));
      wrap.appendChild(err);
      return;
    }
    var data = state.papers || {};
    var totals = data.totals || {};
    var exams = Array.isArray(data.exams) ? data.exams : [];
    var items = Array.isArray(data.items) ? data.items : [];
    var meta = mk('div', 'prep-affairs-window prep-papers-window');
    meta.appendChild(mk('span', 'prep-affairs-window-label', 'Previous year shelf'));
    meta.appendChild(mk('span', 'prep-affairs-window-value',
      Number(totals.exams || 0) + ' exams · ' + Number(totals.papers || 0) + ' papers · ' + Number(totals.questions || 0) + ' questions'));
    meta.appendChild(mk('span', 'prep-affairs-window-note', items.length + ' recent questions shown'));
    wrap.appendChild(meta);

    var yearsSet = {};
    exams.forEach(function (ex) {
      (ex.years || []).forEach(function (y) { if (y && y.year) yearsSet[String(y.year)] = true; });
    });
    var years = Object.keys(yearsSet).sort(function (a, b) { return Number(b) - Number(a); });
    var filters = mk('section', 'prep-affairs-filters');
    filters.id = 'prepPreviousYearFilters';
    var filterRow = mk('div', 'prep-affairs-filter-row');
    var examLabel = mk('label', 'prep-affairs-select-label', 'Exam');
    var examSel = document.createElement('select');
    examSel.className = 'prep-affairs-select';
    examSel.id = 'prepPreviousYearExam';
    examSel.setAttribute('aria-label', 'Filter previous year papers by exam');
    var allExam = document.createElement('option');
    allExam.value = ''; allExam.textContent = 'All exams';
    examSel.appendChild(allExam);
    exams.forEach(function (ex) {
      var opt = document.createElement('option');
      opt.value = ex.slug || '';
      opt.textContent = (ex.title || ex.slug || 'Exam') + ' (' + Number(ex.question_count || 0) + ')';
      if (state.papersExam === ex.slug) opt.selected = true;
      examSel.appendChild(opt);
    });
    examSel.addEventListener('change', function () {
      var keepYear = state.papersYear;
      var validYear = false;
      var chosen = null;
      exams.forEach(function (ex) { if (ex.slug === examSel.value) chosen = ex; });
      if (chosen) (chosen.years || []).forEach(function (y) { if (String(y.year) === String(keepYear)) validYear = true; });
      setPapersFilter(examSel.value, validYear ? keepYear : '');
    });
    examLabel.appendChild(examSel);
    filterRow.appendChild(examLabel);
    var yearLabel = mk('label', 'prep-affairs-select-label', 'Year');
    var yearSel = document.createElement('select');
    yearSel.className = 'prep-affairs-select';
    yearSel.id = 'prepPreviousYearYear';
    yearSel.setAttribute('aria-label', 'Filter previous year papers by year');
    var allYear = document.createElement('option');
    allYear.value = ''; allYear.textContent = 'All years';
    yearSel.appendChild(allYear);
    years.forEach(function (y) {
      var opt = document.createElement('option');
      opt.value = y; opt.textContent = y;
      if (state.papersYear === y) opt.selected = true;
      yearSel.appendChild(opt);
    });
    yearSel.addEventListener('change', function () { setPapersFilter(state.papersExam, yearSel.value); });
    yearLabel.appendChild(yearSel);
    filterRow.appendChild(yearLabel);
    filters.appendChild(filterRow);
    wrap.appendChild(filters);

    var sec = mk('section', 'prep-affairs-shelf');
    sec.appendChild(sectionHead('01', 'Question papers', 'Grouped by exam and year'));
    if (!exams.length) {
      var empty = mk('p', 'prep-inline-empty', 'No previous year papers match this filter yet. New papers and answer keys are collected continuously from official exam sources.');
      empty.id = 'prepPreviousYearEmpty';
      sec.appendChild(empty);
      wrap.appendChild(sec);
      return;
    }
    var list = mk('div', 'prep-papers-list');
    list.id = 'prepPreviousYearList';
    exams.forEach(function (ex) {
      var block = mk('article', 'prep-papers-exam');
      block.dataset.examSlug = String(ex.slug || '');
      var head = mk('div', 'prep-papers-exam-head');
      var headCopy = mk('div', 'prep-papers-exam-copy');
      headCopy.appendChild(mk('span', 'prep-card-kicker', ex.category || 'Exam'));
      headCopy.appendChild(mk('h3', 'prep-papers-exam-title', ex.title || ex.slug || 'Exam'));
      headCopy.appendChild(mk('span', 'prep-papers-exam-meta', Number(ex.paper_count || 0) + ' papers · ' + Number(ex.question_count || 0) + ' questions'));
      head.appendChild(headCopy);
      var exBtn = button('Practise ' + (ex.title || 'exam'), 'prep-btn is-primary prep-btn-sm', function () {
        startScope(papersScope({ exam_slug: ex.slug }));
      }, 'prepPreviousYearExamStart-' + (ex.slug || ''));
      head.appendChild(exBtn);
      block.appendChild(head);
      var ins = ex.insight || {};
      if (ins && (ins.has_syllabus || (ins.top_topics && ins.top_topics.length) || (ins.top_keywords && ins.top_keywords.length))) {
        var ib = mk('div', 'prep-papers-insight');
        ib.id = 'prepPapersInsight-' + (ex.slug || '');
        if (ins.readiness) {
          ib.appendChild(mk('span', 'prep-papers-insight-badge',
            'Readiness ' + Number(ins.readiness.score || 0) + '% · ' + String(ins.readiness.status || 'early')));
        }
        if (ins.has_syllabus) ib.appendChild(mk('span', 'prep-papers-insight-chip', 'Syllabus analysed (' + Number(ins.syllabus_sources || 0) + ')'));
        (ins.top_topics || []).slice(0, 4).forEach(function (t) {
          ib.appendChild(mk('span', 'prep-papers-insight-chip', (t.title || t.slug || 'Topic') + ' · ' + Number(t.questions || 0)));
        });
        (ins.top_keywords || []).slice(0, 4).forEach(function (k) {
          ib.appendChild(mk('span', 'prep-papers-insight-keyword', k.term || ''));
        });
        block.appendChild(ib);
      }
      (ex.years || []).forEach(function (yr) {
        var yHead = mk('div', 'prep-papers-year-head');
        yHead.appendChild(mk('span', 'prep-papers-year-label', String(yr.year || '')));
        yHead.appendChild(mk('span', 'prep-papers-year-meta', Number(yr.paper_count || 0) + ' paper' + (Number(yr.paper_count || 0) === 1 ? '' : 's') + ' · ' + Number(yr.question_count || 0) + ' questions'));
        var yBtn = button('Practise ' + yr.year, 'prep-btn prep-btn-sm', function () {
          startScope(papersScope({ exam_slug: ex.slug, year: yr.year }));
        }, 'prepPreviousYearYearStart-' + (ex.slug || '') + '-' + yr.year);
        yHead.appendChild(yBtn);
        block.appendChild(yHead);
        var grid = mk('div', 'prep-papers-grid');
        (yr.papers || []).forEach(function (paper) {
          var card = mk('div', 'prep-papers-card');
          card.dataset.paperSlug = String(paper.slug || '');
          card.appendChild(mk('h4', 'prep-papers-card-title', paper.title || 'Previous year paper'));
          var cmeta = mk('span', 'prep-papers-card-meta', Number(paper.question_count || 0) + ' questions' + (paper.source_site ? ' · ' + paper.source_site : ''));
          card.appendChild(cmeta);
          var cacts = mk('div', 'prep-papers-card-actions');
          var pBtn = button('Practise this paper', 'prep-btn is-primary prep-btn-sm', function () {
            startScope(papersScope({ exam_slug: ex.slug, year: yr.year, paper_slug: paper.slug }));
          }, 'prepPreviousYearPaperStart-' + (paper.slug || ''));
          cacts.appendChild(pBtn);
          var writeupHref = paper.writeup_url || (paper.slug ? ('/site/mcq/previous-year/' + encodeURIComponent(String(paper.slug)) + '/') : '');
          if (writeupHref) {
            var link = mk('a', 'prep-papers-source', 'Paper write-up ↗');
            link.href = writeupHref;
            link.target = '_blank';
            link.rel = 'noopener';
            cacts.appendChild(link);
          }
          card.appendChild(cacts);
          grid.appendChild(card);
        });
        block.appendChild(grid);
      });
      list.appendChild(block);
    });
    sec.appendChild(list);
    wrap.appendChild(sec);

    if (items.length) {
      var recent = mk('section', 'prep-papers-recent');
      recent.appendChild(sectionHead('02', 'Recent questions', 'From the latest collected papers'));
      var ilist = mk('div', 'prep-affairs-list');
      ilist.id = 'prepPreviousYearItems';
      items.slice(0, 8).forEach(function (item) {
        var card = mk('article', 'prep-affairs-card');
        var top = mk('div', 'prep-affairs-card-top');
        top.appendChild(mk('span', 'prep-card-kicker', (item.exam_title || 'Previous year') + (item.year ? ' · ' + item.year : '')));
        top.appendChild(mk('span', 'prep-affairs-diff', item.topic || ''));
        card.appendChild(top);
        card.appendChild(mk('h3', 'prep-affairs-stem', item.stem || ''));
        if (item.public_url) {
          var l = mk('a', 'prep-affairs-link', 'Read the explainer →');
          l.href = item.public_url;
          card.appendChild(l);
        }
        ilist.appendChild(card);
      });
      recent.appendChild(ilist);
      wrap.appendChild(recent);
    }
  }

  function currentAffairsScope() {
    var period = state.affairsPeriod || 'all';
    var scope = { kind: 'current_affairs', period: period };
    if (period === 'year' && state.affairsYear) scope.year = state.affairsYear;
    if (period === 'day' && state.affairsDate) scope.date = state.affairsDate;
    return scope;
  }

  function fetchCurrentAffairs() {
    state.affairsLoading = true;
    state.affairsError = '';
    var seq = ++state.affairsSeq;
    renderPage();
    var period = state.affairsPeriod || 'all';
    var query = '?period=' + encodeURIComponent(period);
    if (period === 'year' && state.affairsYear) query += '&year=' + encodeURIComponent(state.affairsYear);
    if (period === 'day' && state.affairsDate) query += '&date=' + encodeURIComponent(state.affairsDate);
    return api('/current-affairs' + query).then(function (res) {
      if (seq !== state.affairsSeq) return res;
      state.affairsLoading = false;
      if (res.ok) { state.affairs = res.data; state.affairsError = ''; }
      else { state.affairsError = apiError(res, 'Current affairs are unavailable right now.'); }
      if (currentPage() === 'prepare' && state.view === 'current_affairs') renderPage();
      return res;
    });
  }

  function affairsDateLabel(day, win, today) {
    if (!day) return 'Undated';
    try {
      var end = new Date(String(today || (win && win.end) || '') + 'T00:00:00Z').getTime();
      var d = new Date(String(day) + 'T00:00:00Z').getTime();
      var diff = Math.round((end - d) / 86400000);
      if (diff === 0) return 'Today';
      if (diff === 1) return 'Yesterday';
      if (diff === 2) return 'Day before yesterday';
      return new Date(d).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
    } catch (e) {}
    return day || 'Current affairs';
  }

  function setAffairsFilter(period, year, date) {
    state.affairsPeriod = period || 'all';
    state.affairsYear = year || '';
    state.affairsDate = date || '';
    fetchCurrentAffairs();
  }

  function renderCurrentAffairsView(host) {
    var wrap = mk('div', 'prep-home prep-affairs-view');
    wrap.id = 'prepCurrentAffairs';
    host.appendChild(wrap);
    var hero = mk('section', 'prep-affairs-hero');
    var kicker = mk('span', 'prep-mast-eyebrow', 'Current affairs');
    hero.appendChild(kicker);
    var h1 = mk('h1', 'page-title prep-title');
    h1.innerHTML = 'Daily current affairs, <em>kept fresh.</em>';
    hero.appendChild(h1);
    var lede = mk('p', 'prep-lede');
    lede.textContent = 'A separate shelf for daily news questions. Practise all current affairs here by day, week, month or year. Mixed practice still keeps only the freshest three days.';
    hero.appendChild(lede);
    var actions = mk('div', 'prep-affairs-actions');
    var start = button('Start current affairs practice', 'prep-btn is-primary', function () { startScope(currentAffairsScope()); }, 'prepCurrentAffairsStart');
    start.appendChild(mk('span', 'prep-btn-arrow', '→'));
    actions.appendChild(start);
    var back = mk('a', 'prep-btn prep-back-btn', '← All practice');
    back.href = '/mcq/';
    actions.appendChild(back);
    hero.appendChild(actions);
    wrap.appendChild(hero);

    if (state.affairsLoading && !state.affairs) {
      var lb = mk('div', 'prep-loading-box');
      lb.id = 'prepAffairsLoading';
      var dots = mk('span', 'prep-loading-dots');
      dots.appendChild(mk('i', '')); dots.appendChild(mk('i', '')); dots.appendChild(mk('i', ''));
      lb.appendChild(dots);
      lb.appendChild(mk('span', '', 'Gathering the current-affairs shelf'));
      wrap.appendChild(lb);
      return;
    }
    if (state.affairsError && !state.affairs) {
      var err = mk('div', 'prep-error-box');
      err.appendChild(mk('p', 'prep-inline-error', state.affairsError));
      err.appendChild(button('Try again', 'prep-btn is-primary', function () { fetchCurrentAffairs(); }, 'prepAffairsRetryBtn'));
      wrap.appendChild(err);
      return;
    }
    var data = state.affairs || {};
    var items = Array.isArray(data.items) ? data.items : [];
    var win = data.window || {};
    var activePeriod = state.affairsPeriod || 'all';
    var filters = mk('section', 'prep-affairs-filters');
    filters.id = 'prepAffairsFilters';
    var filterTop = mk('div', 'prep-affairs-filter-top');
    filterTop.appendChild(mk('span', 'prep-mast-eyebrow', 'Browse by time'));
    var pills = mk('div', 'prep-affairs-pills');
    [['all', 'All time'], ['recent', 'Last 3 days'], ['week', 'This week'], ['month', 'This month'], ['year', 'This year']].forEach(function (pair) {
      var active = activePeriod === pair[0] && !(pair[0] === 'year' && state.affairsYear);
      var pill = button(pair[1], 'prep-affairs-pill' + (active ? ' is-active' : ''), function () {
        setAffairsFilter(pair[0], '', '');
      }, 'prepAffairsPill-' + pair[0]);
      pill.setAttribute('aria-pressed', active ? 'true' : 'false');
      pills.appendChild(pill);
    });
    filterTop.appendChild(pills);
    filters.appendChild(filterTop);
    var filterRow = mk('div', 'prep-affairs-filter-row');
    var years = Array.isArray(data.years) ? data.years : [];
    if (years.length) {
      var yearLabel = mk('label', 'prep-affairs-select-label', 'Year');
      var yearSel = document.createElement('select');
      yearSel.className = 'prep-affairs-select';
      yearSel.id = 'prepAffairsYear';
      yearSel.setAttribute('aria-label', 'Filter current affairs by year');
      var allOpt = document.createElement('option');
      allOpt.value = ''; allOpt.textContent = 'All years';
      yearSel.appendChild(allOpt);
      years.forEach(function (y) {
        var opt = document.createElement('option');
        opt.value = y.year;
        opt.textContent = y.year + ' (' + y.count + ')';
        if (state.affairsPeriod === 'year' && state.affairsYear === y.year) opt.selected = true;
        yearSel.appendChild(opt);
      });
      yearSel.addEventListener('change', function () {
        if (yearSel.value) setAffairsFilter('year', yearSel.value, '');
        else setAffairsFilter('all', '', '');
      });
      yearLabel.appendChild(yearSel);
      filterRow.appendChild(yearLabel);
    }
    var dayLabel = mk('label', 'prep-affairs-select-label', 'Day');
    var dayInput = document.createElement('input');
    dayInput.type = 'date';
    dayInput.className = 'prep-affairs-date';
    dayInput.id = 'prepAffairsDate';
    dayInput.setAttribute('aria-label', 'Filter current affairs by day');
    dayInput.value = state.affairsPeriod === 'day' ? (state.affairsDate || '') : '';
    dayInput.addEventListener('change', function () {
      if (dayInput.value) setAffairsFilter('day', '', dayInput.value);
      else setAffairsFilter('all', '', '');
    });
    dayLabel.appendChild(dayInput);
    filterRow.appendChild(dayLabel);
    filters.appendChild(filterRow);
    wrap.appendChild(filters);

    var meta = mk('div', 'prep-affairs-window');
    meta.id = 'prepAffairsWindow';
    meta.appendChild(mk('span', 'prep-affairs-window-label', data.label || 'Current affairs'));
    var rangeText = (win.start && win.end) ? (win.start + ' to ' + win.end) : ('All ' + (data.total_count || 0) + ' archived questions');
    meta.appendChild(mk('span', 'prep-affairs-window-value', rangeText));
    meta.appendChild(mk('span', 'prep-affairs-window-note', items.length + ' shown' + (data.recent_count != null ? ' · ' + data.recent_count + ' in last 3 days' : '')));
    wrap.appendChild(meta);

    var sec = mk('section', 'prep-affairs-shelf');
    sec.appendChild(sectionHead('01', data.label || 'Current affairs', 'Grouped by day'));
    if (!items.length) {
      var empty = mk('p', 'prep-inline-empty', 'No current-affairs questions match this time filter yet. Try another day, week or year.');
      empty.id = 'prepAffairsEmpty';
      sec.appendChild(empty);
      wrap.appendChild(sec);
      return;
    }
    var list = mk('div', 'prep-affairs-list');
    list.id = 'prepAffairsList';
    var lastDay = '';
    var group = null;
    items.forEach(function (item) {
      var day = String(item.as_of_date || '');
      if (day !== lastDay) {
        lastDay = day;
        var groupHead = mk('div', 'prep-affairs-day');
        groupHead.appendChild(mk('span', 'prep-affairs-day-label', affairsDateLabel(day, win, data.today)));
        groupHead.appendChild(mk('span', 'prep-affairs-day-date', day));
        list.appendChild(groupHead);
        group = mk('div', 'prep-affairs-day-list');
        list.appendChild(group);
      }
      var card = mk('article', 'prep-affairs-card');
      card.dataset.itemId = String(item.item_id || '');
      var top = mk('div', 'prep-affairs-card-top');
      top.appendChild(mk('span', 'prep-card-kicker', item.topic || 'Current affairs'));
      top.appendChild(mk('span', 'prep-affairs-diff', item.difficulty || 'medium'));
      card.appendChild(top);
      card.appendChild(mk('h3', 'prep-affairs-stem', item.stem || ''));
      if (item.public_url) {
        var link = mk('a', 'prep-affairs-link', 'Read the explainer →');
        link.href = item.public_url;
        card.appendChild(link);
      }
      group.appendChild(card);
    });
    sec.appendChild(list);
    wrap.appendChild(sec);
  }

  function renderHome(host) {
    var wrap = mk('div', 'prep-home');
    wrap.id = 'prepHome';
    host.appendChild(wrap);
    wrap.appendChild(buildMast(state.home));
    if (state.home) wrap.appendChild(buildBreakdown(state.home));

    if (state.homeLoading && !state.home) {
      var lb = mk('div', 'prep-loading-box');
      lb.id = 'prepHomeLoading';
      var dots = mk('span', 'prep-loading-dots');
      dots.appendChild(mk('i', '')); dots.appendChild(mk('i', '')); dots.appendChild(mk('i', ''));
      lb.appendChild(dots);
      lb.appendChild(mk('span', '', 'Setting out the shelves'));
      wrap.appendChild(lb);
      return;
    }
    if (state.homeError && !state.home) {
      var err = mk('div', 'prep-error-box');
      err.appendChild(mk('p', 'prep-inline-error', state.homeError));
      err.appendChild(button('Try again', 'prep-btn is-primary', function () { fetchHome(); }, 'prepRetryBtn'));
      wrap.appendChild(err);
      return;
    }
    var home = state.home;
    if (!home) return;

    var active = Array.isArray(home.active_sessions) ? home.active_sessions : [];
    if (active.length) {
      var secR = mk('section', '');
      secR.appendChild(sectionHead('Now', 'Pick up where you left off', active.length + ' open'));
      var gridR = mk('div', 'prep-resume-grid');
      gridR.id = 'prepResumeList';
      active.forEach(function (s) {
        var card = mk('div', 'prep-session-card');
        card.id = 'prepSessionCard-' + s.id;
        var kick = mk('div', 'prep-session-kick');
        kick.appendChild(mk('span', 'prep-card-kicker', 'Open session'));
        kick.appendChild(mk('span', 'prep-session-meta', Number(s.answered || 0) + ' answered'));
        card.appendChild(kick);
        var top = mk('div', 'prep-session-head');
        top.appendChild(mk('h3', 'prep-session-title', s.title || 'Practice'));
        card.appendChild(top);
        card.appendChild(mk('p', 'prep-desc', Number(s.correct || 0) + ' right so far · ' + (s.scope_kind || 'practice')));
        var actions = mk('div', 'prep-card-actions');
        var cb = button('Continue', 'prep-btn is-primary', function () { resumeSession(s.id); }, 'prepResume-' + s.id);
        cb.appendChild(mk('span', 'prep-btn-arrow', '→'));
        actions.appendChild(cb);
        card.appendChild(actions);
        gridR.appendChild(card);
      });
      secR.appendChild(gridR);
      wrap.appendChild(secR);
    }

    var secQ = mk('section', '');
    secQ.appendChild(sectionHead('01', 'Start without overthinking', 'One tap and you are in'));
    var qgrid = mk('div', 'prep-quick-grid');
    qgrid.id = 'prepQuickGrid';
    function quickCard(id, no, title, desc, scope, icon, tone) {
      var c = button('', 'prep-quick-card ' + (tone || ''), function () {
        if (typeof scope === 'function') { scope(); return; }
        startScope(scope);
      }, id);
      c.appendChild(mk('span', 'prep-quick-no', no));
      var ic = mk('span', 'prep-quick-icon');
      svgInto(ic, icon);
      c.appendChild(ic);
      c.appendChild(mk('b', '', title));
      c.appendChild(mk('span', 'prep-quick-desc', desc));
      c.appendChild(mk('span', 'prep-quick-arrow', '→'));
      return c;
    }
    qgrid.appendChild(quickCard('prepMixedBtn', '01', 'The mixed bag', 'A little of everything, pulled across the shelves', { kind: 'mixed' }, ICONS.shuffle, 'is-ink'));
    qgrid.appendChild(quickCard('prepSurpriseBtn', '02', 'Surprise me', 'Shuffle the whole library and see what turns up', { kind: 'random' }, ICONS.spark, 'is-blue'));
    qgrid.appendChild(quickCard('prepWeakBtn', '03', 'Shaky ground', 'The topics you have missed, gathered in one place', { kind: 'weak' }, ICONS.target, 'is-coral'));
    qgrid.appendChild(quickCard('prepCurrentAffairsBtn', '04', "Today's briefing", 'Fresh current-affairs questions from today, yesterday and the day before', function () {
      if (isStandalone()) { window.location.assign('/mcq/current-affairs/?period=recent'); return; }
      startScope({ kind: 'current_affairs' });
    }, ICONS.news, 'is-ochre'));
    qgrid.appendChild(quickCard('prepPreviousYearBtn', '05', 'Previous year papers', 'Real past papers by exam and year with official answer keys', function () {
      if (isStandalone()) { window.location.assign('/mcq/previous-year/'); return; }
      startScope({ kind: 'previous_year' });
    }, ICONS.book, 'is-green'));
    secQ.appendChild(qgrid);
    wrap.appendChild(secQ);

    var exams = Array.isArray(home.exams) ? home.exams : [];
    var secE = mk('section', '');
    secE.appendChild(sectionHead('02', 'Choose your arena', exams.length + ' exams and tracks'));
    var grid = mk('div', 'prep-exam-grid');
    grid.id = 'prepExamGrid';
    exams.forEach(function (ex, idx) {
      var visual = examVisual(ex);
      var card = mk('div', 'prep-exam-card ' + visual.tone);
      card.id = 'prepExamCard-' + ex.slug;
      card.dataset.examSlug = ex.slug;
      var mark = mk('span', 'prep-exam-mark');
      mark.setAttribute('aria-hidden', 'true');
      svgInto(mark, visual.icon);
      card.appendChild(mark);
      var top = mk('div', 'prep-exam-top');
      var idBox = mk('div', 'prep-exam-id');
      var icon = mk('span', 'prep-exam-icon');
      svgInto(icon, visual.icon);
      idBox.appendChild(icon);
      idBox.appendChild(mk('span', 'prep-exam-cat', ex.category || ex.kind || 'Exam'));
      top.appendChild(idBox);
      top.appendChild(mk('span', 'prep-exam-no', 'No. ' + pad2(idx + 1)));
      card.appendChild(top);
      card.appendChild(mk('h3', 'prep-title', ex.title));
      if (ex.description) card.appendChild(mk('p', 'prep-desc', ex.description));
      var chips = mk('div', 'prep-chip-row');
      var subs = Array.isArray(ex.subjects) ? ex.subjects : [];
      subs.slice(0, 4).forEach(function (s) {
        var chip = mk('span', 'prep-exam-subject', (s.title || s.slug) + ' ');
        chip.appendChild(mk('b', '', String(Number(s.item_count || 0))));
        chips.appendChild(chip);
      });
      if (subs.length > 4) chips.appendChild(mk('span', 'prep-exam-subject', '+' + (subs.length - 4) + ' more'));
      card.appendChild(chips);
      var foot = mk('div', 'prep-exam-foot');
      var count = mk('span', 'prep-exam-count');
      count.innerHTML = '<b>' + Number(ex.item_count || 0) + '</b> questions';
      foot.appendChild(count);
      var acts = mk('div', 'prep-exam-actions');
      acts.appendChild(button('View', 'prep-btn', function (ev) { if (ev && ev.stopPropagation) ev.stopPropagation(); openExam(ex.slug); }, 'prepExamView-' + ex.slug));
      var start = button('Start', 'prep-btn is-primary', function (ev) { if (ev && ev.stopPropagation) ev.stopPropagation(); startScope({ kind: 'exam', exam_slug: ex.slug }); }, 'prepExamStart-' + ex.slug);
      start.appendChild(mk('span', 'prep-btn-arrow', '→'));
      acts.appendChild(start);
      foot.appendChild(acts);
      card.appendChild(foot);
      grid.appendChild(card);
    });
    secE.appendChild(grid);
    wrap.appendChild(secE);

    var subjects = Array.isArray(home.subjects) ? home.subjects : [];
    var secSub = mk('section', '');
    secSub.appendChild(sectionHead('03', 'Or learn anything', subjects.length + ' subjects open'));
    var subGrid = mk('div', 'prep-subject-grid');
    subGrid.id = 'prepSubjectRow';
    subjects.forEach(function (s, idx) {
      var b = button('', 'prep-subject-chip', function () { startScope({ kind: 'subject', subject_id: s.id }); }, 'prepSubject-' + s.id);
      b.appendChild(mk('span', 'prep-subject-num', pad2(idx + 1)));
      b.appendChild(mk('span', 'prep-subject-name', s.title || s.slug));
      b.appendChild(mk('span', 'prep-subject-count', Number(s.item_count || 0) + ' questions'));
      b.appendChild(mk('span', 'prep-subject-arrow prep-subject-go', '→'));
      subGrid.appendChild(b);
    });
    secSub.appendChild(subGrid);
    wrap.appendChild(secSub);

    var footNote = mk('footer', 'prep-footnote');
    var f1 = mk('span', ''); f1.innerHTML = '<b>No repeats.</b> Any question you answer leaves your fresh pool for good.';
    var f2 = mk('span', ''); f2.innerHTML = '<b>Always explained.</b> Each verdict comes with notes, a takeaway and a source.';
    footNote.append(f1, f2);
    wrap.appendChild(footNote);

    renderSearchResults();
  }

  function renderSearchResults() {
    var wrap = document.getElementById('prepSearchResults');
    var hint = document.getElementById('prepSearchHint');
    if (hint) hint.hidden = !!(state.searchQ && state.searchQ.trim());
    if (!wrap) return;
    clearNode(wrap);
    if (!state.searchQ.trim()) return;
    if (state.searchLoading && !state.searchResults) {
      wrap.appendChild(mk('div', 'prep-inline-empty', 'Searching the shelves...'));
      return;
    }
    if (state.searchError) {
      wrap.appendChild(mk('p', 'prep-inline-error', state.searchError));
      return;
    }
    var results = state.searchResults && state.searchResults.results ? state.searchResults.results : null;
    if (!results) return;
    var total = (results.exams || []).length + (results.subjects || []).length + (results.topics || []).length;
    if (!total) {
      var empty = mk('div', 'prep-search-empty');
      var eico = mk('span', 'prep-search-empty-icon');
      svgInto(eico, ICONS.search);
      empty.appendChild(eico);
      var etext = mk('span', 'prep-search-empty-text');
      etext.appendChild(mk('b', '', 'Nothing on the shelves for that yet.'));
      etext.appendChild(mk('span', '', 'Try Polity, Photosynthesis or Python, or browse the exam shelf below.'));
      empty.appendChild(etext);
      wrap.appendChild(empty);
      return;
    }
    function group(label, rows, kind) {
      if (!rows || !rows.length) return;
      var g = mk('div', 'prep-result-group');
      var glabel = mk('div', 'prep-result-label', label);
      glabel.appendChild(mk('span', 'prep-result-rule'));
      g.appendChild(glabel);
      rows.forEach(function (r, idx) {
        var title = r.title || r.slug || '';
        var meta = Number(r.item_count || 0) + ' questions';
        if (r.subject_title && kind === 'topic') meta = r.subject_title + ' · ' + meta;
        var b = button('', 'prep-result-row', function () {
          if (kind === 'exam') openExam(r.slug);
          else if (kind === 'subject') startScope({ kind: 'subject', subject_id: r.id });
          else startScope({ kind: 'topic', topic_id: r.id });
        }, 'prepSearch-' + kind + '-' + idx);
        b.dataset.kind = kind;
        if (r.id) b.dataset.id = String(r.id);
        if (r.slug) b.dataset.slug = r.slug;
        var rico = mk('span', 'prep-result-icon');
        svgInto(rico, kind === 'exam' ? ICONS.layers : (kind === 'subject' ? ICONS.book : ICONS.target));
        b.appendChild(rico);
        b.appendChild(mk('b', '', title));
        var rmeta = mk('span', 'prep-result-meta', meta);
        rmeta.appendChild(mk('span', 'prep-result-go', '→'));
        b.appendChild(rmeta);
        g.appendChild(b);
      });
      wrap.appendChild(g);
    }
    group('Exams', results.exams, 'exam');
    group('Subjects', results.subjects, 'subject');
    group('Topics', results.topics, 'topic');
  }

  function runSearch() {
    var q = (state.searchQ || '').trim();
    if (!q) { state.searchResults = null; state.searchLoading = false; state.searchError = ''; renderSearchResults(); return; }
    var seq = ++state.searchSeq;
    state.searchLoading = true;
    state.searchError = '';
    renderSearchResults();
    api('/search?q=' + encodeURIComponent(q)).then(function (res) {
      if (seq !== state.searchSeq) return;
      state.searchLoading = false;
      if (!res.ok) { state.searchError = apiError(res, 'Search is unavailable right now.'); state.searchResults = null; }
      else { state.searchResults = res.data; state.searchError = ''; }
      renderSearchResults();
    });
  }

  function openExam(slug) {
    if (!slug) return;
    state.view = 'exam';
    state.exam = null;
    state.examLoading = true;
    state.examError = '';
    var token = ++state.examToken;
    renderPage();
    api('/exams/' + encodeURIComponent(slug)).then(function (res) {
      if (token !== state.examToken) return;
      state.examLoading = false;
      if (!res.ok) { state.examError = apiError(res, 'That exam is unavailable right now.'); }
      else { state.exam = res.data.exam || null; state.examError = ''; }
      renderPage();
    });
  }

  function analysisChip(text, cls) {
    return mk('span', cls || 'prep-analysis-chip', String(text || ''));
  }

  function analysisBars(rows, labelKey, maxCount) {
    var box = mk('div', 'prep-analysis-bars');
    var top = Math.max(1, Number(maxCount || 1));
    rows.forEach(function (row) {
      var line = mk('div', 'prep-analysis-bar-row');
      line.appendChild(mk('span', 'prep-analysis-bar-label', row[labelKey] || ''));
      var track = mk('span', 'prep-analysis-bar-track');
      var fill = mk('span', 'prep-analysis-bar-fill');
      fill.style.width = Math.max(4, Math.round((Number(row.questions || 0) / top) * 100)) + '%';
      track.appendChild(fill);
      line.appendChild(track);
      line.appendChild(mk('span', 'prep-analysis-bar-count', String(Number(row.questions || 0))));
      box.appendChild(line);
    });
    return box;
  }

  function buildExamAnalysis(analysis) {
    if (!analysis || !analysis.exam) return null;
    var qp = analysis.question_paper_analysis || {};
    var sy = analysis.syllabus_analysis || {};
    var papers = analysis.papers || {};
    var readiness = analysis.readiness || {};
    var section = mk('section', 'prep-analysis');
    section.id = 'prepExamAnalysis';
    section.appendChild(sectionHead('Analysis', 'Syllabus and question papers',
      Number(papers.published || 0) + ' papers · ' + Number(papers.question_total || 0) + ' questions'));
    var scoreRow = mk('div', 'prep-analysis-stats');
    function stat(value, label) {
      var cell = mk('div', 'prep-analysis-stat');
      cell.appendChild(mk('b', '', String(value)));
      cell.appendChild(mk('span', '', label));
      return cell;
    }
    scoreRow.appendChild(stat(Number(papers.published || 0), 'published papers'));
    scoreRow.appendChild(stat(Number(papers.question_total || 0), 'answered questions'));
    scoreRow.appendChild(stat((papers.years || []).length, 'years covered'));
    scoreRow.appendChild(stat((sy.sources || []).length, 'syllabus sources'));
    scoreRow.appendChild(stat(Number(readiness.score || 0) + '%', 'readiness'));
    section.appendChild(scoreRow);
    if (readiness.status) {
      var verdict = mk('p', 'prep-analysis-verdict',
        'Preparation material is ' + String(readiness.status) + '. ' + ((readiness.suggestions || [])[0] || ''));
      section.appendChild(verdict);
    }
    if (readiness.suggestions && readiness.suggestions.length) {
      var sugg = mk('ul', 'prep-analysis-suggestions');
      readiness.suggestions.forEach(function (s) { sugg.appendChild(mk('li', '', s)); });
      section.appendChild(sugg);
    }
    var grid = mk('div', 'prep-analysis-grid');
    if ((qp.subjects || []).length || (qp.topics || []).length) {
      var qbox = mk('div', 'prep-analysis-card');
      qbox.appendChild(mk('h3', '', 'Question paper analysis'));
      if ((qp.subjects || []).length) {
        qbox.appendChild(mk('span', 'prep-analysis-label', 'Subject distribution'));
        qbox.appendChild(analysisBars(qp.subjects || [], 'title', (qp.subjects || [])[0].questions));
      }
      if ((qp.topics || []).length) {
        qbox.appendChild(mk('span', 'prep-analysis-label', 'Most asked topics'));
        qbox.appendChild(analysisBars((qp.topics || []).slice(0, 8), 'title', (qp.topics || [])[0].questions));
      }
      var chips = mk('div', 'prep-analysis-chips');
      (qp.formats || []).slice(0, 5).forEach(function (f) {
        chips.appendChild(analysisChip((f.format || 'single_best').replace(/_/g, ' ') + ' ' + Math.round(Number(f.share || 0) * 100) + '%'));
      });
      (qp.recurring_keywords || []).slice(0, 12).forEach(function (k) {
        chips.appendChild(analysisChip(k.term, 'prep-analysis-chip is-soft'));
      });
      if (chips.childNodes.length) qbox.appendChild(chips);
      grid.appendChild(qbox);
    }
    if ((sy.sections || []).length || (sy.keywords || []).length || (sy.sources || []).length) {
      var sbox = mk('div', 'prep-analysis-card');
      sbox.appendChild(mk('h3', '', 'Syllabus analysis'));
      if ((sy.keywords || []).length) {
        var skw = mk('div', 'prep-analysis-chips');
        (sy.keywords || []).slice(0, 16).forEach(function (k) {
          skw.appendChild(analysisChip(k.term, 'prep-analysis-chip is-soft'));
        });
        sbox.appendChild(mk('span', 'prep-analysis-label', 'Syllabus keywords'));
        sbox.appendChild(skw);
      }
      var match = sy.match || {};
      if ((match.missing_subjects || []).length) {
        sbox.appendChild(mk('span', 'prep-analysis-label', 'Syllabus subjects still without questions'));
        var miss = mk('div', 'prep-analysis-chips');
        (match.missing_subjects || []).slice(0, 8).forEach(function (s) { miss.appendChild(analysisChip(s.replace(/-/g, ' '), 'prep-analysis-chip is-warn')); });
        sbox.appendChild(miss);
      }
      if ((sy.sections || []).length) {
        var secList = mk('div', 'prep-analysis-sections');
        (sy.sections || []).slice(0, 8).forEach(function (sec) {
          var det = mk('details', 'prep-analysis-section');
          var sum = mk('summary', '', sec.title || 'Section');
          det.appendChild(sum);
          var ul = mk('ul', '');
          (sec.items || []).slice(0, 8).forEach(function (item) { ul.appendChild(mk('li', '', item)); });
          det.appendChild(ul);
          secList.appendChild(det);
        });
        sbox.appendChild(secList);
      }
      if ((sy.sources || []).length) {
        var srcRow = mk('div', 'prep-analysis-sources');
        (sy.sources || []).slice(0, 4).forEach(function (src) {
          if (src.source_url) {
            var a = mk('a', 'prep-analysis-source', src.title || 'Syllabus source');
            a.href = src.source_url;
            a.target = '_blank';
            a.rel = 'noopener nofollow';
            srcRow.appendChild(a);
          }
        });
        sbox.appendChild(srcRow);
      }
      grid.appendChild(sbox);
    }
    if (grid.childNodes.length) section.appendChild(grid);
    return section;
  }

  function renderExamView(host) {
    var wrap = mk('div', 'prep-exam-view');
    wrap.id = 'prepExamView';
    host.appendChild(wrap);
    var nav = mk('div', 'prep-exam-nav');
    var back = button('←  All exams', 'prep-btn prep-back-btn', function () {
      state.view = 'home'; state.exam = null; state.examError = ''; renderPage();
    }, 'prepBackBtn');
    nav.appendChild(back);
    nav.appendChild(mk('span', 'prep-exam-crumb', 'The exam shelf'));
    wrap.appendChild(nav);
    if (state.examLoading && !state.exam) {
      var lb = mk('div', 'prep-loading-box');
      var dots = mk('span', 'prep-loading-dots');
      dots.appendChild(mk('i', '')); dots.appendChild(mk('i', '')); dots.appendChild(mk('i', ''));
      lb.appendChild(dots);
      lb.appendChild(mk('span', '', 'Opening the exam shelf'));
      wrap.appendChild(lb);
      return;
    }
    if (state.examError && !state.exam) {
      var err = mk('div', 'prep-error-box');
      err.appendChild(mk('p', 'prep-inline-error', state.examError));
      wrap.appendChild(err);
      return;
    }
    var ex = state.exam;
    if (!ex) return;
    var visual = examVisual(ex);
    var hero = mk('div', 'prep-exam-hero ' + visual.tone);
    var heroMark = mk('span', 'prep-exam-hero-mark');
    heroMark.setAttribute('aria-hidden', 'true');
    svgInto(heroMark, visual.icon);
    hero.appendChild(heroMark);
    var copy = mk('div', 'prep-exam-hero-copy');
    var idRow = mk('div', 'prep-exam-id');
    var icon = mk('span', 'prep-exam-icon');
    svgInto(icon, visual.icon);
    idRow.appendChild(icon);
    idRow.appendChild(mk('span', 'prep-kicker', (ex.category || ex.kind || 'Exam') + ' · ' + Number(ex.item_count || 0) + ' questions'));
    copy.appendChild(idRow);
    copy.appendChild(mk('h2', 'prep-exam-title', ex.title || 'Exam'));
    if (ex.description) copy.appendChild(mk('p', 'prep-desc', ex.description));
    var topicsCount = 0;
    (ex.subjects || []).forEach(function (s) { topicsCount += (s.topics || []).length; });
    var metaRow = mk('div', 'prep-exam-meta');
    function metaCell(num, label) {
      var cell = mk('span', 'prep-exam-metacell');
      cell.appendChild(mk('b', '', String(num)));
      cell.appendChild(mk('em', '', label));
      return cell;
    }
    metaRow.appendChild(metaCell(Number(ex.item_count || 0), 'questions'));
    metaRow.appendChild(metaCell((ex.subjects || []).length, 'subjects'));
    metaRow.appendChild(metaCell(topicsCount, 'topics'));
    if (ex.analysis && ex.analysis.papers) {
      metaRow.appendChild(metaCell(Number(ex.analysis.papers.published || 0), 'past papers'));
    }
    if (ex.analysis && ex.analysis.syllabus_analysis && ex.analysis.syllabus_analysis.sources) {
      metaRow.appendChild(metaCell(Number((ex.analysis.syllabus_analysis.sources || []).length), 'syllabus files'));
    }
    copy.appendChild(metaRow);
    hero.appendChild(copy);
    var ha = mk('div', 'prep-exam-hero-actions');
    var startAll = button('Start full exam', 'prep-btn is-primary', function () {
      startScope({ kind: 'exam', exam_slug: ex.slug });
    }, 'prepExamFullStart');
    startAll.appendChild(mk('span', 'prep-btn-arrow', '→'));
    ha.appendChild(startAll);
    ha.appendChild(mk('span', 'prep-exam-hero-note', 'Instant notes after every question. No repeats.'));
    hero.appendChild(ha);
    wrap.appendChild(hero);
    var analysisNode = buildExamAnalysis(ex.analysis);
    if (analysisNode) wrap.appendChild(analysisNode);

    var subs = mk('div', 'prep-exam-subjects');
    subs.appendChild(sectionHead('Inside', 'Subjects and topics', (ex.subjects || []).length + ' subjects'));
    (ex.subjects || []).forEach(function (s, idx) {
      var block = mk('div', 'prep-subject-block ' + visual.tone);
      var sh = mk('div', 'prep-subject-head');
      var left = mk('div', 'prep-subject-head-main');
      left.appendChild(mk('span', 'prep-subject-no', pad2(idx + 1)));
      left.appendChild(mk('h3', 'prep-subject-name', s.title || s.slug));
      left.appendChild(mk('span', 'prep-subject-meta', Number(s.item_count || 0) + ' questions'));
      sh.appendChild(left);
      var sbtn = button('Start subject', 'prep-btn is-sm', function () {
        startScope({ kind: 'subject', subject_id: s.id, exam_slug: ex.slug });
      }, 'prepExamSubjectStart-' + s.id);
      sbtn.appendChild(mk('span', 'prep-btn-arrow', '→'));
      sh.appendChild(sbtn);
      block.appendChild(sh);
      var topics = s.topics || [];
      if (!topics.length) block.appendChild(mk('div', 'prep-inline-empty', 'Topics for this subject are being added.'));
      topics.forEach(function (t, tidx) {
        var row = mk('div', 'prep-topic-row');
        row.appendChild(mk('span', 'prep-topic-index', pad2(tidx + 1)));
        var tm = mk('div', 'prep-topic-main');
        tm.appendChild(mk('span', 'prep-topic-title', t.title || ''));
        if (t.scope_summary) tm.appendChild(mk('span', 'prep-topic-summary', t.scope_summary));
        row.appendChild(tm);
        var side = mk('div', 'prep-topic-side');
        side.appendChild(mk('span', 'prep-topic-count', Number(t.item_count || 0) + ' questions'));
        var tbtn = button('Start', 'prep-btn is-sm', function () {
          startScope({ kind: 'topic', topic_id: t.id, exam_slug: ex.slug });
        }, 'prepTopicStart-' + t.id);
        side.appendChild(tbtn);
        row.appendChild(side);
        block.appendChild(row);
      });
      subs.appendChild(block);
    });
    wrap.appendChild(subs);
    var foot = mk('footer', 'prep-footnote');
    var f1 = mk('span', ''); f1.innerHTML = '<b>One at a time.</b> Stay in the room as long as it helps. Leave whenever you like.';
    var f2 = mk('span', ''); f2.innerHTML = '<b>Come back anytime.</b> Your place is saved until you finish.';
    foot.append(f1, f2);
    wrap.appendChild(foot);
  }

  function fetchHome() {
    state.homeLoading = true;
    state.homeError = '';
    if (currentPage() === 'prepare' && state.view !== 'exam') renderPage();
    return api('/home').then(function (res) {
      state.homeLoading = false;
      if (res.ok) { state.home = res.data; state.homeError = ''; }
      else { state.homeError = apiError(res, 'Practice is unavailable right now.'); }
      syncTodayCta();
      if (currentPage() === 'prepare' && state.view !== 'exam') renderPage();
      return res;
    });
  }

  function resumeLatest() {
    state.homeLoading = true;
    state.homeError = '';
    if (currentPage() === 'prepare' && state.view !== 'exam') renderPage();
    return api('/home').then(function (res) {
      state.homeLoading = false;
      if (res.ok) { state.home = res.data; state.homeError = ''; }
      else { state.homeError = apiError(res, 'Practice is unavailable right now.'); }
      syncTodayCta();
      var active = res.ok && res.data && Array.isArray(res.data.active_sessions) ? res.data.active_sessions : [];
      if (active.length) {
        resumeSession(active[0].id);
        return true;
      }
      if (currentPage() === 'prepare' && state.view !== 'exam') renderPage();
      return false;
    });
  }

  function load(force) {
    if (!document.body || currentPage() !== 'prepare') return;
    if (state.view === 'previous_year') {
      if (force || !state.papers) {
        if (state.papersLoading) { renderPage(); return; }
        fetchPreviousYear();
        return;
      }
      renderPage();
      return;
    }
    if (state.view === 'current_affairs') {
      if (force || !state.affairs) {
        if (state.affairsLoading) { renderPage(); return; }
        fetchCurrentAffairs();
        return;
      }
      renderPage();
      return;
    }
    if (force || !state.home) {
      if (state.homeLoading) { renderPage(); return; }
      fetchHome();
    }
    renderPage();
  }

  function syncTodayCta() {
    if (!state.home) return;
    var btn = document.getElementById('todayStartSessionBtn');
    if (!btn) return;
    var span = btn.querySelector('span') || btn;
    var active = Array.isArray(state.home.active_sessions) ? state.home.active_sessions : [];
    if (active.length) {
      var s = active[0];
      var answered = Number(s.answered || 0);
      span.textContent = answered > 0 ? ('Continue · ' + answered + ' answered') : 'Continue';
    } else {
      span.textContent = 'Start MCQs';
    }
  }

  function refreshTodayCta() {
    if (!document.body || currentPage() !== 'today') return;
    if (state.home) syncTodayCta();
    api('/home').then(function (res) {
      if (res.ok) { state.home = res.data; syncTodayCta(); }
    });
  }

  function openChooser() {
    if (currentPage() !== 'prepare') {
      if (typeof window.navigatePage === 'function') window.navigatePage('prepare');
      else load();
    } else {
      load();
    }
  }

  function todayAction() {
    // Zivo MCQ is its own product at /mcq/. The Today button opens that desk
    // and asks the standalone shell to resume the newest active session in one step.
    window.location.assign('/mcq/?resume=latest');
  }

  // ── Quiz room ───────────────────────────────────────────────────────────
  function buildRoom() {
    if (state.built) return;
    state.built = true;
    var room = mk('div', 'prep-room');
    room.id = 'prepRoom';
    room.hidden = true;
    room.setAttribute('role', 'dialog');
    room.setAttribute('aria-modal', 'true');
    room.setAttribute('aria-label', 'MCQ practice');

    var top = mk('header', 'prep-room-top');
    var brand = mk('div', 'prep-room-brand');
    var word = mk('span', 'prep-room-wordmark');
    word.innerHTML = 'zivo<i>.</i>';
    brand.appendChild(word);
    top.appendChild(brand);
    top.appendChild(mk('span', 'prep-room-sep'));
    var chip = button('Practice', 'prep-chip', function () { leaveToChooser(); }, 'prepTopicChip');
    chip.title = 'Change topic';
    top.appendChild(chip);
    top.appendChild(mk('div', 'prep-room-spacer'));
    if (isStandalone()) {
      var askBtn = button('', 'prep-room-ask', function () {
        if (window.ZivoMcqCoach && typeof window.ZivoMcqCoach.open === 'function') window.ZivoMcqCoach.open();
      }, 'prepAskBtn');
      askBtn.title = 'Open Ask Zivo coach';
      askBtn.setAttribute('aria-label', 'Open Ask Zivo coach');
      askBtn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 6.2A2.7 2.7 0 0 1 7.2 3.5h9.6a2.7 2.7 0 0 1 2.7 2.7v6.4a2.7 2.7 0 0 1-2.7 2.7h-5l-4.3 3.3v-3.3h-.3a2.7 2.7 0 0 1-2.7-2.7V6.2Z"/><path d="M8.6 7.9h6.8M8.6 10.8h4.4"/></svg><span>Ask Zivo</span>';
      top.appendChild(askBtn);
    }
    var stats = mk('div', 'prep-room-stats');
    var meta = mk('span', 'prep-room-meta', '');
    meta.id = 'prepRoomMeta';
    stats.appendChild(meta);
    var score = mk('span', 'prep-room-score', '');
    score.id = 'prepRoomScore';
    score.hidden = true;
    stats.appendChild(score);
    top.appendChild(stats);
    var endBtn = button('End', 'prep-room-end', function () { endSession(); }, 'prepEndBtn');
    top.appendChild(endBtn);
    room.appendChild(top);

    var progress = mk('div', 'prep-room-progress');
    var track = mk('div', 'prep-progress-track');
    track.id = 'prepProgressTrack';
    track.setAttribute('role', 'progressbar');
    track.setAttribute('aria-label', 'Practice progress');
    track.setAttribute('aria-valuemin', '0');
    track.setAttribute('aria-valuemax', '100');
    track.setAttribute('aria-valuenow', '0');
    var fill = mk('i', '');
    fill.id = 'prepProgressFill';
    track.appendChild(fill);
    var progressLabel = mk('span', 'prep-progress-label', '');
    progressLabel.id = 'prepProgressLabel';
    progress.appendChild(track);
    progress.appendChild(progressLabel);
    top.appendChild(progress);

    var main = mk('div', 'prep-room-main');
    main.id = 'prepRoomMain';
    var stage = mk('div', 'prep-stage');
    stage.id = 'prepStage';
    main.appendChild(stage);
    room.appendChild(main);

    var sheet = mk('div', 'prep-report-sheet');
    sheet.id = 'prepReportSheet';
    sheet.hidden = true;
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');
    sheet.setAttribute('aria-label', 'Report a problem with this question');
    var panel = mk('div', 'prep-report-panel');
    panel.appendChild(mk('div', 'prep-report-handle'));
    panel.appendChild(mk('span', 'prep-report-kicker', 'Question feedback'));
    panel.appendChild(mk('h3', '', 'What feels off about this question?'));
    panel.appendChild(mk('p', 'prep-report-intro', 'Pick the closest reason. We will look at the question and its evidence.'));
    var reasons = mk('div', 'prep-report-reasons');
    reasons.id = 'prepReportReasons';
    reasons.setAttribute('role', 'radiogroup');
    reasons.setAttribute('aria-label', 'Reason');
    REASONS.forEach(function (pair) {
      var b = button('', 'prep-report-reason', function () { pickReportReason(pair[0]); }, null);
      b.dataset.reason = pair[0];
      b.setAttribute('role', 'radio');
      b.setAttribute('aria-checked', 'false');
      b.appendChild(mk('span', 'prep-radio'));
      b.appendChild(mk('span', '', pair[1]));
      reasons.appendChild(b);
    });
    panel.appendChild(reasons);
    var ta = mk('textarea', 'prep-report-note');
    ta.id = 'prepReportNote';
    ta.maxLength = 500;
    ta.placeholder = 'Anything else we should know? (optional)';
    ta.setAttribute('aria-label', 'Optional note');
    panel.appendChild(ta);
    var acts = mk('div', 'prep-report-actions');
    acts.appendChild(button('Cancel', 'prep-btn', function () { cancelReport(); }, 'prepReportCancel'));
    var send = button('Send report', 'prep-btn is-primary', function () { sendReport(); }, 'prepReportSend');
    send.disabled = true;
    acts.appendChild(send);
    panel.appendChild(acts);
    var rstatus = mk('p', 'prep-report-status', '');
    rstatus.id = 'prepReportStatus';
    rstatus.setAttribute('role', 'status');
    panel.appendChild(rstatus);
    sheet.appendChild(panel);
    room.appendChild(sheet);

    var live = mk('div', 'prep-live', '');
    live.id = 'prepLive';
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');
    room.appendChild(live);

    document.body.appendChild(room);
    state.roomEls = { room: room, chip: chip, stats: stats, meta: meta, score: score, endBtn: endBtn, stage: stage, main: main, sheet: sheet, reasons: reasons, note: ta, send: send, status: rstatus, live: live, track: track, fill: fill, progressLabel: progressLabel };
  }

  function roomProgressNumbers() {
    var s = state.session || {};
    var answered = Math.max(0, Number(s.answered || 0));
    var correct = Math.max(0, Number(s.correct || 0));
    var feedback = !!(state.feedback && state.current);
    var queueLen = Array.isArray(state.queue) ? state.queue.length : 0;
    var pending = Math.max(0, queueLen - (feedback ? 1 : 0));
    var total = answered + pending;
    var index = state.current ? Math.max(1, answered + (feedback ? 0 : 1)) : answered;
    if (total < index) total = index;
    if (!total && answered) total = answered;
    var pct = total > 0 ? Math.round((answered / total) * 100) : 0;
    if (state.summary || (!state.current && state.exhaustedInfo)) pct = total > 0 ? 100 : 0;
    return { answered: answered, correct: correct, total: total, index: index, pct: pct, feedback: feedback };
  }

  function updateRoomProgress() {
    if (!state.roomEls) return;
    var els = state.roomEls;
    var p = roomProgressNumbers();
    var loading = !!state.roomLoading || !state.session;
    var label = 'Preparing questions';
    if (!loading) {
      if (state.summary) label = 'Session complete';
      else if (!state.current && state.exhaustedInfo) label = 'Shelf complete';
      else if (p.total > 0) label = (p.feedback ? 'Question ' + p.index + ' of ' + p.total + ' answered' : 'Question ' + p.index + ' of ' + p.total);
      else label = 'Practice ready';
    }
    if (els.track) {
      els.track.classList.toggle('is-loading', loading);
      els.track.setAttribute('aria-valuenow', String(loading ? 0 : p.pct));
      els.track.setAttribute('aria-valuetext', label);
    }
    if (els.fill) els.fill.style.width = (loading ? 0 : p.pct) + '%';
    if (els.progressLabel) els.progressLabel.textContent = label;
  }

  function setRoomChrome() {
    if (!state.roomEls) return;
    var s = state.session;
    state.roomEls.chip.textContent = (s && s.title) ? s.title : 'Practice';
    var answered = s ? Math.max(0, Number(s.answered || 0)) : 0;
    var correct = s ? Math.max(0, Number(s.correct || 0)) : 0;
    state.roomEls.meta.textContent = answered > 0 ? (answered + ' answered') : '';
    if (state.roomEls.score) {
      state.roomEls.score.textContent = answered > 0 ? ('· ' + correct + ' correct') : '';
      state.roomEls.score.hidden = !(answered > 0 && !state.summary);
    }
    if (state.roomEls.stats) {
      state.roomEls.stats.hidden = !(answered > 0 && !state.summary);
    }
    updateRoomProgress();
  }

  function announce(text) {
    if (state.roomEls && state.roomEls.live) state.roomEls.live.textContent = String(text || '');
  }

  function showRoomLoading(text) {
    buildRoom();
    state.roomLoading = true;
    var stage = state.roomEls.stage;
    stage.classList.remove('is-feedback', 'is-summary', 'is-choice', 'is-error');
    stage.textContent = '';
    var note = mk('div', 'prep-loading-note', text || 'Loading…');
    note.id = 'prepRoomLoading';
    var sub = mk('span', 'prep-loading-sub', 'Pulling fresh questions from your shelf.');
    note.appendChild(sub);
    stage.appendChild(note);
    state.roomEls.meta.textContent = '';
    if (state.roomEls.score) state.roomEls.score.hidden = true;
    if (state.roomEls.stats) state.roomEls.stats.hidden = true;
    state.roomEls.endBtn.style.display = '';
    updateRoomProgress();
  }

  function roomError(message, retryFn) {
    buildRoom();
    state.roomLoading = false;
    var stage = state.roomEls.stage;
    stage.classList.remove('is-feedback', 'is-summary', 'is-choice');
    stage.classList.add('is-error');
    stage.textContent = '';
    var box = mk('div', 'prep-error-box');
    box.appendChild(mk('span', 'prep-error-mark', '!'));
    box.appendChild(mk('p', 'prep-inline-error', message || 'Something went wrong.'));
    var actions = mk('div', 'prep-error-actions');
    if (retryFn) actions.appendChild(button('Try again', 'prep-btn is-primary', retryFn, 'prepRoomRetryBtn'));
    actions.appendChild(button('Back to choose', 'prep-btn', function () { closeRoom(); openChooser(); }, 'prepRoomBackBtn'));
    box.appendChild(actions);
    stage.appendChild(box);
    updateRoomProgress();
  }

  function openRoomShell() {
    buildRoom();
    state.roomOpen = true;
    if (!state.roomEls.room.hidden) state.roomEls.room.hidden = true;
    state.roomEls.room.hidden = false;
    document.body.classList.add('prep-immersive');
  }

  function leaveToChooser() {
    if (state.session && state.exhaustedInfo && Number(state.session.answered || 0) === 0) {
      var sid = state.session.id;
      api('/sessions/' + encodeURIComponent(sid) + '/end', { method: 'POST', body: {} }).then(function () {
        if (state.roomOpen) { closeRoom(); openChooser(); }
      });
      return;
    }
    closeRoom();
    openChooser();
  }

  function closeRoom(skipReload) {
    if (!state.roomOpen && !state.built) return;
    if (state.roomEls) {
      state.roomEls.room.hidden = true;
      if (state.roomEls.sheet) state.roomEls.sheet.hidden = true;
    }
    document.body.classList.remove('prep-immersive');
    state.roomOpen = false;
    state.roomLoading = false;
    state.reportOpen = false;
    state.reportReason = '';
    state.reportBusy = false;
    state.seenContent = {};
    state.session = null;
    state.queue = [];
    state.current = null;
    state.feedback = null;
    state.answerBusy = false;
    state.selected = null;
    state.nextPromise = null;
    state.exhaustedInfo = null;
    state.summary = null;
    state.ending = false;
    state.optEls = null;
    state.feedbackEl = null;
    state.qcard = null;
    state.qmainEl = null;
    state.qasideEl = null;
    state.checkingEl = null;
    state.answerHintEl = null;
    if (state.roomEls) {
      state.roomEls.stage.classList.remove('is-feedback', 'is-summary', 'is-choice', 'is-error');
    }
    try { localStorage.removeItem(STORE_KEY); } catch (e) {}
    notifyCoachContext();
    if (!skipReload) {
      if (currentPage() === 'prepare') {
        state.view = isPreviousYearRoute() ? 'previous_year' : (isCurrentAffairsRoute() ? 'current_affairs' : 'home'); state.exam = null;
        state.home = null; state.homeLoading = false; state.homeError = '';
        state.affairs = null; state.affairsLoading = false; state.affairsError = ''; state.affairsSeq = (state.affairsSeq || 0) + 1;
        state.papers = null; state.papersLoading = false; state.papersError = ''; state.papersSeq = (state.papersSeq || 0) + 1;
        state.searchQ = ''; state.searchResults = null; state.searchError = ''; state.searchLoading = false;
        state.searchSeq = (state.searchSeq || 0) + 1;
        if (state.searchTimer) { clearTimeout(state.searchTimer); state.searchTimer = 0; }
        load(true);
      } else if (currentPage() === 'today') {
        refreshTodayCta();
      }
    }
  }

  function enterSession(data) {
    if (!data || !data.session) return;
    state.roomLoading = false;
    state.session = data.session;
    state.queue = Array.isArray(data.questions) ? data.questions.slice() : [];
    state.feedback = null;
    state.selected = null;
    state.answerBusy = false;
    state.exhaustedInfo = data.exhausted ? data : null;
    state.summary = null;
    state.nextPromise = null;
    state.ending = false;
    state.optEls = null;
    state.feedbackEl = null;
    state.reportOpen = false;
    state.roomEls.sheet.hidden = true;
    state.roomEls.endBtn.style.display = '';
    try { localStorage.setItem(STORE_KEY, state.session.id); } catch (e) {}
    setRoomChrome();
    if (state.queue.length) {
      showQuestion();
      maybePrefetch();
    } else if (data.exhausted) {
      showExhausted(data);
    } else {
      showRoomLoading('Loading questions…');
      loadAfterEmpty();
    }
  }

  function startScope(scope) {
    buildRoom();
    if (!state.roomOpen) openRoomShell();
    state.summary = null;
    state.exhaustedInfo = null;
    state.feedback = null;
    state.current = null;
    state.seenContent = {};
    state.queue = [];
    state.nextPromise = null;
    state.answerBusy = false;
    state.ending = false;
    state.reportOpen = false;
    state.roomEls.sheet.hidden = true;
    state.roomEls.endBtn.style.display = '';
    state.roomLoading = true;
    notifyCoachContext();
    var token = ++state.startToken;
    showRoomLoading('Preparing questions…');
    state.roomEls.chip.textContent = 'Preparing…';
    api('/sessions', { method: 'POST', body: { scope: scope, limit: 8 } }).then(function (res) {
      if (token !== state.startToken || !state.roomOpen) return;
      if (!res.ok) {
        state.roomLoading = false;
        roomError(apiError(res, 'Could not start practice right now.'), function () { startScope(scope); });
        return;
      }
      enterSession(res.data);
    });
  }

  function resumeSession(sid) {
    if (!sid) return;
    buildRoom();
    if (!state.roomOpen) openRoomShell();
    state.summary = null;
    state.exhaustedInfo = null;
    state.feedback = null;
    state.current = null;
    state.queue = [];
    state.nextPromise = null;
    state.answerBusy = false;
    state.ending = false;
    state.reportOpen = false;
    state.roomEls.sheet.hidden = true;
    state.roomEls.endBtn.style.display = '';
    state.roomLoading = true;
    notifyCoachContext();
    var token = ++state.startToken;
    showRoomLoading('Resuming your session…');
    api('/sessions/' + encodeURIComponent(sid) + '/current').then(function (res) {
      if (token !== state.startToken || !state.roomOpen) return;
      if (!res.ok) {
        state.roomLoading = false;
        roomError(apiError(res, 'Could not resume that session.'), function () { resumeSession(sid); });
        return;
      }
      state.roomLoading = false;
      state.session = res.data.session;
      state.queue = Array.isArray(res.data.questions) ? res.data.questions.slice() : [];
      state.feedback = null;
      state.selected = null;
      state.answerBusy = false;
      state.summary = null;
      state.ending = false;
      state.nextPromise = null;
      state.exhaustedInfo = null;
      state.optEls = null;
      state.feedbackEl = null;
      try { localStorage.setItem(STORE_KEY, state.session.id); } catch (e) {}
      setRoomChrome();
      if (state.queue.length) { showQuestion(); maybePrefetch(); }
      else { showRoomLoading('Loading questions…'); loadAfterEmpty(); }
    });
  }

  function ensureNextBatch() {
    if (state.nextPromise) return state.nextPromise;
    if (state.exhaustedInfo) return Promise.resolve({ exhausted: true, data: state.exhaustedInfo });
    if (!state.session) return Promise.resolve({ error: true });
    var sid = state.session.id;
    var p;
    p = api('/sessions/' + encodeURIComponent(sid) + '/next', { method: 'POST', body: { limit: 8 } }).then(function (res) {
      if (state.nextPromise === p) state.nextPromise = null;
      if (!state.session || state.session.id !== sid || !state.roomOpen) return { stale: true };
      if (!res.ok) return { error: true, res: res };
      if (res.data.session) state.session = res.data.session;
      setRoomChrome();
      if (res.data.exhausted) {
        state.exhaustedInfo = res.data;
        return { exhausted: true, data: res.data };
      }
      var qs = Array.isArray(res.data.questions) ? res.data.questions : [];
      if (qs.length) state.queue = state.queue.concat(qs);
      return { exhausted: false, questions: qs };
    }).catch(function () {
      if (state.nextPromise === p) state.nextPromise = null;
      return { error: true };
    });
    state.nextPromise = p;
    return p;
  }

  function maybePrefetch() {
    if (!state.session || state.session.status !== 'active' || state.exhaustedInfo || state.nextPromise) return;
    if (state.queue.length <= 2) { ensureNextBatch(); }
  }

  function loadAfterEmpty() {
    if (!state.roomOpen) return;
    if (state.exhaustedInfo) { showExhausted(state.exhaustedInfo); return; }
    if (state.queue.length) { showQuestion(); maybePrefetch(); return; }
    showRoomLoading('Loading more questions…');
    ensureNextBatch().then(function (out) {
      if (!state.roomOpen || state.summary) return;
      if (out.stale) return;
      if (out.error) {
        state.roomLoading = false;
        roomError(apiError(out.res, 'Could not load more questions.'), function () {
          showRoomLoading('Loading more questions…');
          loadAfterEmpty();
        });
        return;
      }
      if (out.exhausted) { showExhausted(out.data || state.exhaustedInfo || { session: state.session, suggestions: [] }); return; }
      if (state.queue.length) { showQuestion(); maybePrefetch(); return; }
      if (state.exhaustedInfo) { showExhausted(state.exhaustedInfo); return; }
      showExhausted({ session: state.session, suggestions: [], exhausted: true, refill_requested: false });
    });
  }

  function codeBlock(code, language) {
    var wrap = mk('div', 'prep-code-wrap');
    var head = mk('div', 'prep-code-head');
    head.appendChild(mk('span', 'prep-code-label', 'Code excerpt'));
    if (language) head.appendChild(mk('span', 'prep-code-lang', language));
    wrap.appendChild(head);
    var pre = mk('pre', 'prep-code');
    pre.id = 'prepCode';
    pre.setAttribute('aria-label', 'Code snippet');
    var lines = String(code || '').split('\n');
    lines.forEach(function (line, idx) {
      var row = mk('div', 'prep-code-line');
      var no = mk('span', 'prep-code-no', String(idx + 1));
      no.setAttribute('aria-hidden', 'true');
      row.appendChild(no);
      row.appendChild(mk('span', 'prep-code-text', line.length ? line : ' '));
      pre.appendChild(row);
    });
    wrap.appendChild(pre);
    return wrap;
  }

  function passageBlock(passage, source, itemKey) {
    var text = String(passage || '').trim();
    if (!text) return null;
    var key = 'item:' + String(itemKey || text.slice(0, 48));
    var seen = !!state.seenContent[key];
    state.seenContent[key] = true;
    var details = mk('details', 'prep-study prep-passage');
    details.id = 'prepPassage';
    details.open = !seen;
    var summary = mk('summary', 'prep-study-head');
    summary.appendChild(mk('span', 'prep-study-kicker', 'Read this first'));
    summary.appendChild(mk('span', 'prep-study-title', 'Reading passage'));
    summary.appendChild(mk('span', 'prep-study-hint', seen ? 'Tap to review' : 'Read first, then answer'));
    details.appendChild(summary);
    var body = mk('div', 'prep-study-body');
    body.appendChild(mk('p', 'prep-study-summary prep-passage-text', text));
    var src = source && typeof source === 'object' ? source : {};
    var label = String(src.title || src.label || '').trim();
    var href = String(src.url || src.external_url || '').trim();
    if (label || href) {
      var line = mk('p', 'prep-passage-source');
      line.appendChild(mk('span', '', label ? ('Based on: ' + label) : 'Source'));
      if (href && /^(https?:\/\/|\/)/i.test(href)) {
        var link = mk('a', 'prep-source-link', src.url ? 'Read the source' : 'View source');
        link.href = href;
        if (/^https?:\/\//i.test(href)) {
          link.target = '_blank';
          link.rel = 'noopener nofollow';
        }
        line.appendChild(document.createTextNode(' '));
        line.appendChild(link);
      }
      body.appendChild(line);
    }
    details.appendChild(body);
    return details;
  }

  function showQuestion() {
    if (!state.roomOpen) return;
    if (!state.queue.length) { loadAfterEmpty(); return; }
    state.roomLoading = false;
    state.current = state.queue[0];
    state.feedback = null;
    var currentMode = state.current.input_mode || (state.current.format === 'multi_select' ? 'multiple' : (state.current.format === 'numerical_entry' ? 'numeric' : 'single'));
    state.inputMode = currentMode;
    state.multiSubmitEl = null;
    state.numericInputEl = null;
    state.numericSubmitEl = null;
    state.selected = currentMode === 'multiple' ? [] : null;
    state.answerBusy = false;
    state.shownAt = Date.now();
    state.feedbackEl = null;
    state.checkingEl = null;
    notifyCoachContext();
    var q = state.current;
    var stage = state.roomEls.stage;
    stage.classList.remove('is-feedback', 'is-summary', 'is-choice', 'is-error');
    clearNode(stage);
    state.roomEls.endBtn.style.display = '';
    setRoomChrome();

    var card = mk('div', 'prep-qcard');
    card.id = 'prepQuestionCard';
    state.qcard = card;
    var qhead = mk('div', 'prep-qhead');
    var qheadLeft = mk('div', 'prep-qhead-left');
    var qno = mk('span', 'prep-qno', 'Q.' + pad2(Number(q.ord || 0) + 1));
    qno.id = 'prepQNo';
    qheadLeft.appendChild(qno);
    qheadLeft.appendChild(mk('span', 'prep-qrule'));
    qheadLeft.appendChild(mk('div', 'prep-qmeta', (q.topic && q.topic.title) ? q.topic.title : 'Practice'));
    qhead.appendChild(qheadLeft);
    var reported = !!state.reportedItems[q.item_id];
    var reportBtn = button(reported ? 'Reported' : 'Report issue', 'prep-report-link', function () {
      if (!state.reportedItems[q.item_id]) openReport();
    }, 'prepReportBtn');
    if (reported) reportBtn.disabled = true;
    reportBtn.setAttribute('aria-label', 'Report a problem with this question');
    var qheadActions = mk('div', 'prep-qhead-actions');
    if (q.public_url) {
      var explLink = mk('a', 'prep-report-link prep-explainer-link', 'Full explainer');
      explLink.id = 'prepExplainerLink';
      explLink.href = q.public_url;
      explLink.target = '_blank';
      explLink.rel = 'noopener';
      explLink.setAttribute('aria-label', 'Open the full public explainer for this question in a new tab');
      qheadActions.appendChild(explLink);
    }
    qheadActions.appendChild(reportBtn);
    qhead.appendChild(qheadActions);
    card.appendChild(qhead);

    var qmain = mk('div', 'prep-qmain');
    var qaside = mk('div', 'prep-qaside');
    qaside.id = 'prepQAside';
    qaside.setAttribute('role', 'region');
    qaside.setAttribute('aria-label', 'Answer notes');
    state.qmainEl = qmain;
    state.qasideEl = qaside;

    var passageEl = passageBlock(q.passage, q.source, q.item_id);
    if (passageEl) qmain.appendChild(passageEl);
    var stem = mk('h1', 'prep-stem', q.stem || '');
    stem.id = 'prepStem';
    stem.tabIndex = -1;
    qmain.appendChild(stem);
    if (q.payload && q.payload.code) qmain.appendChild(codeBlock(q.payload.code, q.payload.language || ''));

    var opts = mk('div', 'prep-options');
    opts.id = 'prepOptions';
    state.optEls = [];
    var options = Array.isArray(q.options) ? q.options : [];
    var optionCount = Math.max(1, Math.min(5, options.length || 4));
    var hint = mk('div', 'prep-answer-hint');
    hint.setAttribute('aria-hidden', 'true');
    if (currentMode === 'numeric') {
      var numericWrap = mk('div', 'prep-numeric');
      var numericLabel = mk('label', 'prep-numeric-label', 'Your numeric answer');
      numericLabel.htmlFor = 'prepNumericInput';
      var numericInput = mk('input', 'prep-numeric-input');
      numericInput.id = 'prepNumericInput';
      numericInput.type = 'text';
      numericInput.inputMode = 'decimal';
      numericInput.autocomplete = 'off';
      numericInput.setAttribute('aria-label', 'Your numeric answer');
      var numericSubmit = button('Check answer', 'prep-multi-submit', function () { submitNumeric(); }, 'prepNumericSubmit');
      numericSubmit.disabled = true;
      numericInput.addEventListener('input', function () {
        state.selected = numericInput.value;
        numericSubmit.disabled = !String(numericInput.value || '').trim();
      });
      numericInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') { ev.preventDefault(); ev.stopPropagation(); submitNumeric(); }
      });
      numericWrap.appendChild(numericLabel);
      numericWrap.appendChild(numericInput);
      numericWrap.appendChild(numericSubmit);
      qmain.appendChild(numericWrap);
      state.numericInputEl = numericInput;
      state.numericSubmitEl = numericSubmit;
      var numericHint = mk('span', '', 'Type the numeric answer, then press Check answer.');
      hint.appendChild(numericHint);
      state.answerHintEl = hint;
      qmain.appendChild(hint);
    } else {
      for (var i = 0; i < optionCount; i++) {
        var handler = currentMode === 'multiple'
          ? (function (idx) { return function () { toggleOption(idx); }; })(i)
          : (function (idx) { return function () { selectOption(idx); }; })(i);
        var b = button('', currentMode === 'multiple' ? 'prep-opt is-multi' : 'prep-opt', handler, 'prepOpt-' + i);
        b.dataset.optionIndex = String(i);
        b.style.setProperty('--opt-i', String(i));
        b.setAttribute('aria-pressed', 'false');
        b.appendChild(mk('span', 'prep-opt-letter', LETTERS[i] || '?'));
        b.appendChild(mk('span', 'prep-opt-text', options[i] !== undefined ? options[i] : ''));
        var mark = mk('span', 'prep-opt-mark', '');
        b.appendChild(mark);
        state.optEls.push(b);
        opts.appendChild(b);
      }
      qmain.appendChild(opts);
      if (currentMode === 'multiple') {
        var multiSubmit = button('Check answer', 'prep-multi-submit', function () {
          if (state.selected && state.selected.length) submitAnswer(state.selected.slice().sort(function (a, b) { return a - b; }));
        }, 'prepMultiSubmit');
        multiSubmit.disabled = true;
        state.multiSubmitEl = multiSubmit;
        qmain.appendChild(multiSubmit);
      }
      var keys = mk('span', 'prep-answer-keys');
      ['1', '2', '3', '4', '5'].slice(0, optionCount).forEach(function (k) { keys.appendChild(mk('kbd', '', k)); });
      hint.appendChild(keys);
      hint.appendChild(mk('span', '', currentMode === 'multiple'
        ? 'Select one or more options, then press Check answer.'
        : 'Number keys or A-E to answer. Take your time.'));
      state.answerHintEl = hint;
      qmain.appendChild(hint);
    }
    card.appendChild(qmain);
    card.appendChild(qaside);
    stage.appendChild(card);
    state.roomEls.main.scrollTop = 0;
    try { stem.focus({ preventScroll: true }); } catch (e) { try { stem.focus(); } catch (err) {} }
    maybePrefetch();
  }

  function removeChecking() {
    if (state.checkingEl && state.checkingEl.parentNode) state.checkingEl.parentNode.removeChild(state.checkingEl);
    state.checkingEl = null;
  }

  function resetAnswerUi() {
    var els = state.optEls || [];
    for (var j = 0; j < els.length; j++) {
      els[j].disabled = false;
      els[j].classList.remove('is-selected', 'is-correct', 'is-wrong', 'is-muted');
      els[j].setAttribute('aria-pressed', 'false');
    }
    if (state.inputMode === 'multiple') {
      state.selected = [];
      if (state.multiSubmitEl) state.multiSubmitEl.disabled = true;
    } else if (state.inputMode === 'numeric') {
      state.selected = state.numericInputEl ? state.numericInputEl.value : null;
      if (state.numericInputEl) state.numericInputEl.disabled = false;
      if (state.numericSubmitEl) state.numericSubmitEl.disabled = !String(state.selected || '').trim();
    } else {
      state.selected = null;
    }
  }

  function toggleOption(idx) {
    if (!state.current || state.feedback || state.answerBusy || state.inputMode !== 'multiple') return;
    var currentOptions = Array.isArray(state.current.options) ? state.current.options : [];
    if (idx < 0 || idx >= currentOptions.length) return;
    var selected = Array.isArray(state.selected) ? state.selected.slice() : [];
    var at = selected.indexOf(idx);
    if (at >= 0) selected.splice(at, 1); else selected.push(idx);
    selected.sort(function (a, b) { return a - b; });
    state.selected = selected;
    var els = state.optEls || [];
    for (var i = 0; i < els.length; i++) {
      var on = selected.indexOf(i) >= 0;
      els[i].classList.toggle('is-selected', on);
      els[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    if (state.multiSubmitEl) state.multiSubmitEl.disabled = selected.length < 1;
  }

  function submitNumeric() {
    if (!state.current || state.feedback || state.answerBusy || state.inputMode !== 'numeric') return;
    var input = state.numericInputEl;
    var raw = input ? String(input.value || '').trim() : '';
    if (!raw) {
      var oldEmpty = document.getElementById('prepAnswerError');
      if (oldEmpty && oldEmpty.parentNode) oldEmpty.parentNode.removeChild(oldEmpty);
      var peEmpty = mk('p', 'prep-inline-error', 'Type a numeric answer first.');
      peEmpty.id = 'prepAnswerError';
      if (state.qmainEl || state.qcard) (state.qmainEl || state.qcard).appendChild(peEmpty);
      return;
    }
    var value = Number(raw);
    if (!isFinite(value)) {
      var oldBad = document.getElementById('prepAnswerError');
      if (oldBad && oldBad.parentNode) oldBad.parentNode.removeChild(oldBad);
      var peBad = mk('p', 'prep-inline-error', 'Enter a valid number.');
      peBad.id = 'prepAnswerError';
      if (state.qmainEl || state.qcard) (state.qmainEl || state.qcard).appendChild(peBad);
      return;
    }
    submitAnswer(value);
  }

  function selectOption(idx) {
    if (!state.current || state.feedback || state.answerBusy) return;
    if (state.inputMode === 'multiple') { toggleOption(idx); return; }
    if (state.inputMode === 'numeric') return;
    var currentOptions = Array.isArray(state.current.options) ? state.current.options : [];
    if (idx < 0 || idx >= currentOptions.length) return;
    submitAnswer(idx);
  }

  function submitAnswer(choice) {
    if (!state.current || state.feedback || state.answerBusy) return;
    state.answerBusy = true;
    state.selected = choice;
    var els = state.optEls || [];
    for (var i = 0; i < els.length; i++) {
      els[i].disabled = true;
      if (state.inputMode === 'single') els[i].classList.toggle('is-selected', i === choice);
    }
    if (state.inputMode === 'multiple' && state.multiSubmitEl) state.multiSubmitEl.disabled = true;
    if (state.inputMode === 'numeric') {
      if (state.numericInputEl) state.numericInputEl.disabled = true;
      if (state.numericSubmitEl) state.numericSubmitEl.disabled = true;
    }
    if (!state.checkingEl && (state.qmainEl || state.qcard)) {
      state.checkingEl = mk('div', 'prep-checking', 'Checking…');
      state.checkingEl.id = 'prepChecking';
      (state.qmainEl || state.qcard).appendChild(state.checkingEl);
    }
    var ord = state.current.ord;
    var sessionId = state.session.id;
    var elapsed = Math.max(0, Date.now() - state.shownAt);
    api('/sessions/' + encodeURIComponent(sessionId) + '/answer', {
      method: 'POST', body: { ord: ord, choice: choice, elapsed_ms: elapsed }
    }).then(function (res) {
      if (!state.roomOpen || !state.current || state.current.ord !== ord) return;
      state.answerBusy = false;
      removeChecking();
      if (!res.ok) {
        resetAnswerUi();
        var oldErr = document.getElementById('prepAnswerError');
        if (oldErr && oldErr.parentNode) oldErr.parentNode.removeChild(oldErr);
        var pe = mk('p', 'prep-inline-error', apiError(res, 'Could not save your answer. Try again.'));
        pe.id = 'prepAnswerError';
        if (state.qmainEl || state.qcard) (state.qmainEl || state.qcard).appendChild(pe);
        return;
      }
      state.session = res.data.session || state.session;
      state.feedback = res.data;
      setRoomChrome();
      applyFeedback(res.data);
    });
  }

  function formatNumericValue(value) {
    var n = Number(value);
    if (!isFinite(n)) return String(value === null || value === undefined ? '' : value);
    if (Math.abs(n - Math.round(n)) < 1e-9) return String(Math.round(n));
    return String(n);
  }

  function applyFeedback(data) {
    notifyCoachContext();
    if (state.roomEls && state.roomEls.stage) state.roomEls.stage.classList.add('is-feedback');
    if (state.qcard) state.qcard.classList.add('has-feedback');
    var kind = data.input_mode || (data.format === 'multi_select' ? 'multiple' : (data.format === 'numerical_entry' ? 'numeric' : 'single'));
    var correctIndices = Array.isArray(data.correct_indices) ? data.correct_indices.slice() : (data.correct_index !== null && data.correct_index !== undefined ? [data.correct_index] : []);
    var chosenIndices = Array.isArray(data.chosen_indices) ? data.chosen_indices.slice() : (data.chosen_index !== null && data.chosen_index !== undefined ? [data.chosen_index] : []);
    var els = state.optEls || [];
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      el.disabled = true;
      el.classList.remove('is-selected');
      var mark = el.querySelector('.prep-opt-mark');
      if (correctIndices.indexOf(i) >= 0) {
        el.classList.add('is-correct');
        if (mark) mark.textContent = '✓ Correct answer';
      } else if (chosenIndices.indexOf(i) >= 0 && !data.correct) {
        el.classList.add('is-wrong');
        if (mark) mark.textContent = '✗ Your answer';
      } else {
        el.classList.add('is-muted');
        if (mark) mark.textContent = '';
      }
    }
    if (state.multiSubmitEl) state.multiSubmitEl.disabled = true;
    if (state.numericInputEl) state.numericInputEl.disabled = true;
    if (state.numericSubmitEl) state.numericSubmitEl.disabled = true;
    if (state.answerHintEl && state.answerHintEl.parentNode) state.answerHintEl.parentNode.removeChild(state.answerHintEl);
    state.answerHintEl = null;
    var explanation = data.explanation || {};
    var fb = mk('div', 'prep-feedback ' + (data.correct ? 'is-correct' : 'is-wrong'));
    fb.id = 'prepFeedback';
    var head = mk('div', 'prep-feedback-head');
    var letter = LETTERS[data.correct_index] || '?';
    var correctSummary;
    if (kind === 'numeric') {
      correctSummary = formatNumericValue(data.correct_value);
    } else if (kind === 'multiple') {
      correctSummary = correctIndices.map(function (idx) { return LETTERS[idx] || '?'; }).join(', ');
    } else {
      correctSummary = letter;
    }
    var verdictText = data.correct ? '✓ Correct' : (
      kind === 'multiple'
        ? ('✗ Not quite. The correct answers are ' + correctSummary + '.')
        : ('✗ Not quite. The correct answer is ' + correctSummary + '.')
    );
    var top = mk('div', 'prep-feedback-top');
    var stamp = mk('span', 'prep-feedback-stamp', '');
    stamp.setAttribute('aria-hidden', 'true');
    stamp.innerHTML = data.correct
      ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.6 4.5 4.4L19 7.4"/></svg>'
      : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/></svg>';
    top.appendChild(stamp);
    var verdict = mk('div', 'prep-feedback-verdict');
    verdict.appendChild(mk('span', 'prep-feedback-kicker', 'Answer notes'));
    verdict.appendChild(mk('p', 'prep-feedback-result', verdictText));
    top.appendChild(verdict);
    head.appendChild(top);
    if (explanation.core) head.appendChild(mk('p', 'prep-feedback-core', explanation.core));
    fb.appendChild(head);
    var notes = Array.isArray(explanation.option_notes) ? explanation.option_notes : [];
    if (notes.length) {
      var ul = mk('ul', 'prep-feedback-notes');
      for (var n = 0; n < notes.length && n < 5; n++) {
        var note = notes[n];
        if (!note) continue;
        var liCls = correctIndices.indexOf(n) >= 0 ? 'is-correct' : (chosenIndices.indexOf(n) >= 0 && !data.correct ? 'is-wrong' : '');
        var li = mk('li', liCls);
        li.appendChild(mk('b', '', LETTERS[n] || '?'));
        li.appendChild(mk('span', '', note));
        ul.appendChild(li);
      }
      if (ul.childNodes.length) fb.appendChild(ul);
    }
    if (explanation.takeaway) {
      var take = mk('div', 'prep-takeaway');
      take.appendChild(mk('span', 'prep-takeaway-label', 'Takeaway'));
      take.appendChild(mk('span', 'prep-takeaway-text', explanation.takeaway));
      fb.appendChild(take);
    }
    if (data.citation || data.source) {
      var src = data.source || {};
      var cite = mk('p', 'prep-citation', 'Source: ' + (data.citation || src.label || ''));
      if (src.credit && src.credit !== data.citation) {
        cite.appendChild(mk('span', 'prep-citation-credit', ' · ' + src.credit));
      }
      var sourceHref = src.url || src.external_url || '';
      if (sourceHref && /^(\/|https?:\/\/)/.test(sourceHref)) {
        var sourceLink = mk('a', 'prep-source-link', src.url ? 'Read the source' : 'View the source');
        sourceLink.href = sourceHref;
        sourceLink.target = '_blank';
        sourceLink.rel = 'noopener nofollow';
        cite.appendChild(mk('span', 'prep-citation-sep', ' · '));
        cite.appendChild(sourceLink);
      }
      fb.appendChild(cite);
    }
    if (state.qcard && state.reportedItems[state.current && state.current.item_id]) {
      fb.appendChild(mk('p', 'prep-report-thanks', "Thanks. We're checking this question."));
    }
    var row = mk('div', 'prep-next-row');
    var nextBtn = button('Next question →', 'prep-next-btn', function () { advance(); }, 'prepNextBtn');
    row.appendChild(nextBtn);
    var hint = mk('span', 'prep-kbd-hint');
    hint.appendChild(mk('kbd', '', 'Enter'));
    hint.appendChild(mk('span', '', 'for the next one'));
    row.appendChild(hint);
    fb.appendChild(row);
    state.feedbackEl = fb;
    var host = state.qasideEl || state.qcard;
    if (host) host.appendChild(fb);
    state.roomEls.endBtn.style.display = '';
    var announceLead = data.correct ? 'Correct. ' : (
      kind === 'multiple' ? ('Not quite. The correct answers are ' + correctSummary + '. ')
      : ('Not quite. The correct answer is ' + correctSummary + '. ')
    );
    announce(announceLead + (explanation.core || ''));
    try { nextBtn.focus({ preventScroll: true }); } catch (e) { try { nextBtn.focus(); } catch (err) {} }
    var sideBySide = false;
    if (state.qmainEl && state.qasideEl) {
      var mainRect = state.qmainEl.getBoundingClientRect();
      var asideRect = state.qasideEl.getBoundingClientRect();
      sideBySide = asideRect.width > 0 && asideRect.left >= mainRect.right - 8;
    }
    if (!sideBySide) {
      try { fb.scrollIntoView({ block: 'nearest' }); } catch (e) {}
    }
  }

  function advance() {
    if (!state.feedback || !state.roomOpen) return;
    state.queue.shift();
    state.feedback = null;
    state.selected = null;
    state.optEls = null;
    state.feedbackEl = null;
    if (state.queue.length) { showQuestion(); maybePrefetch(); return; }
    if (state.exhaustedInfo) { showExhausted(state.exhaustedInfo); return; }
    showRoomLoading('Loading more questions…');
    ensureNextBatch().then(function (out) {
      if (!state.roomOpen || state.summary) return;
      if (out.stale) return;
      if (out.error) {
        roomError(apiError(out.res, 'Could not load more questions.'), function () {
          showRoomLoading('Loading more questions…'); loadAfterEmpty();
        });
        return;
      }
      if (out.exhausted) { showExhausted(out.data || state.exhaustedInfo || { session: state.session, suggestions: [] }); return; }
      if (state.queue.length) { showQuestion(); maybePrefetch(); return; }
      if (state.exhaustedInfo) { showExhausted(state.exhaustedInfo); return; }
      showExhausted({ session: state.session, suggestions: [], exhausted: true, refill_requested: false });
    });
  }

  function suggestionScope(s) {
    var examSlug = state.session && state.session.exam_slug ? state.session.exam_slug : '';
    if (s.kind === 'topic') {
      var sc = { kind: 'topic', topic_id: s.topic_id };
      if (examSlug) sc.exam_slug = examSlug;
      return sc;
    }
    if (s.kind === 'subject') return { kind: 'subject', subject_id: s.subject_id };
    if (s.kind === 'exam') return { kind: 'exam', exam_slug: s.exam_slug };
    if (s.kind === 'weak') return { kind: 'weak' };
    return { kind: 'mixed' };
  }

  function continueWithSuggestion(s) {
    var oldSid = state.session && state.session.id;
    if (oldSid) {
      api('/sessions/' + encodeURIComponent(oldSid) + '/end', { method: 'POST', body: {} });
    }
    startScope(suggestionScope(s));
  }

  function showExhausted(data) {
    if (!state.roomOpen) return;
    data = data || {};
    if (data.session) state.session = data.session;
    state.roomLoading = false;
    state.feedback = null;
    state.current = null;
    state.optEls = null;
    state.feedbackEl = null;
    state.answerHintEl = null;
    state.qmainEl = null;
    state.qasideEl = null;
    setRoomChrome();
    if (state.roomEls.score) state.roomEls.score.hidden = true;
    state.roomEls.endBtn.style.display = '';
    notifyCoachContext();
    var stage = state.roomEls.stage;
    stage.classList.remove('is-feedback', 'is-summary', 'is-error');
    stage.classList.add('is-choice');
    clearNode(stage);
    var card = mk('div', 'prep-choice-card');
    card.id = 'prepExhausted';
    var head = mk('div', 'prep-choice-head');
    var copy = mk('div', 'prep-choice-copy');
    copy.appendChild(mk('span', 'prep-choice-kicker', 'Shelf emptied'));
    copy.appendChild(mk('h2', 'prep-choice-title', "That's the whole shelf for now."));
    var scopeTitle = (state.session && state.session.title) || 'this scope';
    var msg = "You've answered every unseen question in " + scopeTitle + '. ' +
      (data.refill_requested ? 'More are being written in the background. ' : '') + 'Where would you like to go next?';
    copy.appendChild(mk('p', 'prep-choice-text', msg));
    head.appendChild(copy);
    var art = mk('div', 'prep-choice-art');
    art.setAttribute('aria-hidden', 'true');
    var artSvg = mk('span', 'prep-choice-art-svg');
    svgInto(artSvg, ICONS.emptyShelf);
    art.appendChild(artSvg);
    head.appendChild(art);
    card.appendChild(head);

    var listHead = mk('div', 'prep-choice-list-head');
    listHead.appendChild(mk('span', 'prep-choice-list-label', 'Continue nearby'));
    var suggestions = Array.isArray(data.suggestions) ? data.suggestions : [];
    listHead.appendChild(mk('span', 'prep-choice-list-note', suggestions.length === 1 ? '1 suggestion' : suggestions.length + ' suggestions'));
    card.appendChild(listHead);
    var list = mk('div', 'prep-suggestions');
    suggestions.forEach(function (s, idx) {
      var b = button('', 'prep-suggestion', function () { continueWithSuggestion(s); }, 'prepSuggestion-' + idx);
      var main = mk('span', 'prep-suggestion-main');
      main.appendChild(mk('span', 'prep-suggestion-no', pad2(idx + 1)));
      var text = mk('span', '');
      text.appendChild(mk('span', 'prep-suggestion-title', s.title || ('Option ' + (idx + 1))));
      if (s.reason) text.appendChild(mk('span', 'prep-suggestion-reason', s.reason));
      main.appendChild(text);
      b.appendChild(main);
      if (s.item_count !== undefined) b.appendChild(mk('span', 'prep-suggestion-meta', Number(s.item_count || 0) + ' questions'));
      var go = mk('span', 'prep-suggestion-go');
      svgInto(go, ICONS.arrow);
      b.appendChild(go);
      list.appendChild(b);
    });
    card.appendChild(list);
    var acts = mk('div', 'prep-choice-foot');
    acts.appendChild(button('Pick another topic', 'prep-btn', function () { leaveToChooser(); }, 'prepExhaustedBackBtn'));
    acts.appendChild(mk('span', 'prep-choice-foot-note', 'Nothing is lost. Your progress stays on the shelf.'));
    card.appendChild(acts);
    stage.appendChild(card);
    announce("You've answered all unseen questions here for now. Choose what to continue with.");
  }

  function fmtDuration(ms) {
    var sec = Math.max(0, Math.round(Number(ms || 0) / 1000));
    if (sec < 60) return sec + 's';
    var m = Math.floor(sec / 60);
    var s = sec % 60;
    return m + 'm' + (s ? ' ' + s + 's' : '');
  }

  function showSummary(data) {
    if (!state.roomOpen) return;
    var summary = (data && data.summary) || {};
    state.summary = summary;
    state.roomLoading = false;
    state.feedback = null;
    state.current = null;
    state.optEls = null;
    state.feedbackEl = null;
    state.answerHintEl = null;
    state.qmainEl = null;
    state.qasideEl = null;
    state.roomEls.endBtn.style.display = 'none';
    state.roomEls.meta.textContent = '';
    if (state.roomEls.score) state.roomEls.score.hidden = true;
    if (state.roomEls.stats) state.roomEls.stats.hidden = true;
    notifyCoachContext();
    var stage = state.roomEls.stage;
    stage.classList.remove('is-feedback', 'is-choice', 'is-error');
    stage.classList.add('is-summary');
    updateRoomProgress();
    clearNode(stage);
    var wrap = mk('div', 'prep-summary');
    wrap.id = 'prepSummary';
    var answered = Number(summary.answered || 0);
    var acc = Number(summary.accuracy || 0);
    var pct = answered ? Math.max(0, Math.min(100, acc)) : 0;
    var top = mk('div', 'prep-summary-top');
    var copy = mk('div', 'prep-summary-copy');
    var kickRow = mk('div', 'prep-summary-kickrow');
    kickRow.appendChild(mk('p', 'prep-summary-title', 'Session debrief'));
    var scopeLabel = (state.session && state.session.title) ? state.session.title : '';
    if (scopeLabel) kickRow.appendChild(mk('span', 'prep-summary-scope', scopeLabel));
    copy.appendChild(kickRow);
    copy.appendChild(mk('p', 'prep-summary-score', answered + ' answered · ' + (answered ? (acc + '% correct') : 'no answers yet')));
    copy.appendChild(mk('p', 'prep-summary-sub', fmtDuration(summary.elapsed_ms) + ' spent practising'));
    var quip = !answered ? 'The next question is waiting when you are ready.'
      : (pct >= 80 ? 'Sharp work. Keep that rhythm.'
        : (pct >= 50 ? 'Solid session. Worth revisiting the few that slipped.'
          : 'A useful map of what to review. Start with the weak spots below.'));
    copy.appendChild(mk('p', 'prep-summary-quip', quip));
    top.appendChild(copy);
    var ringCls = pct >= 80 ? ' is-high' : (pct < 50 ? ' is-low' : '');
    var ring = mk('div', 'prep-score-ring' + ringCls);
    var circ = 2 * Math.PI * 50;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 120 120');
    svg.setAttribute('aria-hidden', 'true');
    var c1 = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c1.setAttribute('cx', '60'); c1.setAttribute('cy', '60'); c1.setAttribute('r', '50');
    c1.setAttribute('class', 'ring-track');
    var c2 = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c2.setAttribute('cx', '60'); c2.setAttribute('cy', '60'); c2.setAttribute('r', '50');
    c2.setAttribute('class', 'ring-arc');
    c2.setAttribute('stroke-dasharray', (pct / 100 * circ) + ' ' + circ);
    svg.appendChild(c1); svg.appendChild(c2);
    ring.appendChild(svg);
    var ringCopy = mk('div', 'prep-ring-copy');
    ringCopy.appendChild(mk('b', '', Math.round(pct) + '%'));
    ringCopy.appendChild(mk('span', '', 'accuracy'));
    ring.appendChild(ringCopy);
    top.appendChild(ring);
    wrap.appendChild(top);

    var grid = mk('div', 'prep-summary-grid');
    var topics = Array.isArray(summary.topics) ? summary.topics : [];
    var weak = Array.isArray(summary.weak_topics) ? summary.weak_topics : [];
    var missed = Array.isArray(summary.missed) ? summary.missed : [];
    if (topics.length) {
      var tc = mk('div', 'prep-summary-card' + (!weak.length && !missed.length ? ' is-wide' : ''));
      var tchead = mk('div', 'prep-summary-card-head');
      tchead.appendChild(mk('h3', '', 'By topic'));
      tchead.appendChild(mk('span', 'prep-card-sub', 'Where the marks landed'));
      tc.appendChild(tchead);
      var tb = mk('div', 'prep-topic-break');
      topics.forEach(function (t) {
        var tAcc = Number(t.accuracy || 0);
        var row = mk('div', 'prep-topic-break-row');
        var main = mk('div', 'prep-topic-break-main');
        main.appendChild(mk('span', 'prep-topic-title', t.title || 'Topic'));
        var bar = mk('span', 'prep-topic-bar');
        var fill = mk('i', '');
        fill.style.width = Math.max(tAcc > 0 ? 5 : 0, Math.min(100, tAcc)) + '%';
        if (tAcc >= 80) fill.className = 'is-high';
        else if (tAcc < 50) fill.className = 'is-low';
        bar.appendChild(fill);
        main.appendChild(bar);
        row.appendChild(main);
        row.appendChild(mk('span', 'prep-topic-metric', Number(t.correct || 0) + '/' + Number(t.answered || 0) + ' · ' + tAcc + '%'));
        tb.appendChild(row);
      });
      tc.appendChild(tb);
      grid.appendChild(tc);
    }
    if (weak.length) {
      var wc = mk('div', 'prep-summary-card');
      var wchead = mk('div', 'prep-summary-card-head');
      wchead.appendChild(mk('h3', '', 'Worth another look'));
      wchead.appendChild(mk('span', 'prep-card-sub', 'Under 70% this sitting'));
      wc.appendChild(wchead);
      var rowW = mk('div', 'prep-weak-list');
      weak.forEach(function (t) {
        rowW.appendChild(mk('span', 'prep-weak-chip', (t.title || 'Topic') + ' · ' + Number(t.accuracy || 0) + '%'));
      });
      wc.appendChild(rowW);
      grid.appendChild(wc);
    }
    if (missed.length) {
      var mc = mk('div', 'prep-summary-card is-wide');
      mc.id = 'prepMissedCard';
      var mchead = mk('div', 'prep-summary-card-head');
      mchead.appendChild(mk('h3', '', 'Missed questions'));
      mchead.appendChild(mk('span', 'prep-card-sub', 'Read the note, then try the idea again'));
      mc.appendChild(mchead);
      missed.slice(0, 6).forEach(function (m, midx) {
        var row = mk('div', 'prep-missed-row');
        row.appendChild(mk('span', 'prep-missed-no', pad2(midx + 1)));
        var body = mk('div', 'prep-missed-body');
        body.appendChild(mk('b', '', m.topic_title || 'Question'));
        body.appendChild(mk('span', '', m.stem || ''));
        row.appendChild(body);
        mc.appendChild(row);
      });
      grid.appendChild(mc);
    }
    if (grid.childNodes.length) wrap.appendChild(grid);

    var actions = mk('div', 'prep-summary-actions');
    var cont = button('Continue practising', 'prep-next-btn', function () { continueFromSummary(); }, 'prepContinueBtn');
    actions.appendChild(cont);
    if (missed.length && typeof window.openReviewOverlay === 'function') {
      actions.appendChild(button('Review mistakes', 'prep-btn', function () {
        closeRoom(true);
        try { window.openReviewOverlay('review'); } catch (e) {}
      }, 'prepReviewMissesBtn'));
    }
    actions.appendChild(button('Done', 'prep-btn', function () { closeRoom(); }, 'prepDoneBtn'));
    wrap.appendChild(actions);
    var err = mk('p', 'prep-inline-error', '');
    err.id = 'prepSummaryError';
    err.hidden = true;
    wrap.appendChild(err);
    stage.appendChild(wrap);
    try { cont.focus({ preventScroll: true }); } catch (e) {}
  }

  function continueFromSummary() {
    if (!state.session) return;
    var sid = state.session.id;
    api('/sessions/' + encodeURIComponent(sid) + '/continue', { method: 'POST', body: {} }).then(function (res) {
      if (!state.roomOpen) return;
      if (!res.ok) {
        var err = document.getElementById('prepSummaryError');
        if (err) { err.textContent = apiError(res, 'Could not continue this session.'); err.hidden = false; }
        return;
      }
      state.summary = null;
      state.session = res.data.session || state.session;
      state.queue = Array.isArray(res.data.questions) ? res.data.questions.slice() : [];
      state.feedback = null;
      state.optEls = null;
      state.feedbackEl = null;
      state.exhaustedInfo = null;
      state.nextPromise = null;
      state.ending = false;
      state.roomEls.endBtn.style.display = '';
      state.roomEls.endBtn.disabled = false;
      setRoomChrome();
      if (state.queue.length) { showQuestion(); maybePrefetch(); }
      else { showRoomLoading('Loading questions…'); loadAfterEmpty(); }
    });
  }

  function endSession() {
    if (!state.session || state.ending || state.summary) return;
    state.ending = true;
    if (state.roomEls && state.roomEls.endBtn) state.roomEls.endBtn.disabled = true;
    var sid = state.session.id;
    api('/sessions/' + encodeURIComponent(sid) + '/end', { method: 'POST', body: {} }).then(function (res) {
      state.ending = false;
      if (state.roomEls && state.roomEls.endBtn) state.roomEls.endBtn.disabled = false;
      if (!state.roomOpen) return;
      if (!res.ok) {
        if (state.roomEls && state.roomEls.endBtn) state.roomEls.endBtn.textContent = 'End';
        var old = document.getElementById('prepEndError');
        if (old && old.parentNode) old.parentNode.removeChild(old);
        if (state.roomEls) {
          var p = mk('p', 'prep-inline-error', apiError(res, 'Could not end the session. Try End again.'));
          p.id = 'prepEndError';
          state.roomEls.stage.appendChild(p);
        }
        return;
      }
      if (res.data.session) state.session = res.data.session;
      showSummary(res.data);
    });
  }

  // ── Report sheet ───────────────────────────────────────────────────────
  function openReport() {
    if (!state.current || !state.roomEls) return;
    state.reportReason = '';
    state.reportBusy = false;
    state.reportOpen = true;
    state.roomEls.note.value = '';
    state.roomEls.status.textContent = '';
    state.roomEls.send.disabled = true;
    var buttons = state.roomEls.reasons.querySelectorAll('.prep-report-reason');
    for (var i = 0; i < buttons.length; i++) buttons[i].setAttribute('aria-checked', 'false');
    state.roomEls.sheet.hidden = false;
    try { buttons[0] && buttons[0].focus({ preventScroll: true }); } catch (e) {}
  }
  function pickReportReason(code) {
    state.reportReason = code;
    var buttons = state.roomEls.reasons.querySelectorAll('.prep-report-reason');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute('aria-checked', buttons[i].dataset.reason === code ? 'true' : 'false');
    }
    state.roomEls.send.disabled = !state.reportReason || state.reportBusy;
  }
  function cancelReport() {
    state.reportOpen = false;
    state.reportReason = '';
    state.reportBusy = false;
    if (state.roomEls) {
      state.roomEls.sheet.hidden = true;
      state.roomEls.status.textContent = '';
    }
  }
  function sendReport() {
    if (!state.reportReason || state.reportBusy || !state.current || !state.session) return;
    state.reportBusy = true;
    state.roomEls.send.disabled = true;
    state.roomEls.status.textContent = 'Sending…';
    var itemId = state.current.item_id;
    var sessId = state.session.id;
    api('/items/' + encodeURIComponent(String(itemId)) + '/report', {
      method: 'POST',
      body: { reason_code: state.reportReason, note: state.roomEls.note.value || '', session_id: sessId }
    }).then(function (res) {
      state.reportBusy = false;
      if (!res.ok) {
        state.roomEls.status.textContent = apiError(res, 'Could not send your report. Try again.');
        state.roomEls.send.disabled = false;
        return;
      }
      state.reportedItems[itemId] = true;
      state.roomEls.sheet.hidden = true;
      state.reportOpen = false;
      var rb = document.getElementById('prepReportBtn');
      if (rb && state.current && state.current.item_id === itemId) { rb.textContent = 'Reported'; rb.disabled = true; }
      if (state.feedbackEl && state.current && state.current.item_id === itemId && !state.feedbackEl.querySelector('.prep-report-thanks')) {
        state.feedbackEl.appendChild(mk('p', 'prep-report-thanks', "Thanks. We're checking this question."));
      }
      announce(res.data && res.data.quarantined ? "Thanks. We've hidden this question while we check it." : 'Report sent. Thank you.');
    });
  }

  // ── Navigation + lifecycle hooks ───────────────────────────────────────
  function onNavigate(page) {
    if (state.roomOpen) closeRoom(true);
    if (page === 'prepare') {
      load(false);
    } else if (page === 'today') {
      setTimeout(refreshTodayCta, 140);
    }
  }

  function onKeydown(e) {
    if (!state.roomOpen || !state.roomEls) return;
    if (state.reportOpen) {
      if (e.key === 'Escape') {
        e.preventDefault(); e.stopPropagation();
        cancelReport();
      }
      return;
    }
    var target = e.target || {};
    var tag = String(target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable) return;
    if (state.summary) return;
    if (state.current && !state.feedback && !state.roomLoading) {
      var map = { '1': 0, '2': 1, '3': 2, '4': 3, '5': 4, 'a': 0, 'b': 1, 'c': 2, 'd': 3, 'e': 4 };
      var k = String(e.key || '').toLowerCase();
      var mode = state.inputMode || 'single';
      if (mode === 'multiple' && e.key === 'Enter') {
        if (state.selected && state.selected.length) {
          e.preventDefault(); e.stopPropagation();
          if (e.stopImmediatePropagation) e.stopImmediatePropagation();
          submitAnswer(state.selected.slice().sort(function (a, b) { return a - b; }));
        }
        return;
      }
      if (mode !== 'numeric' && map[k] !== undefined) {
        e.preventDefault(); e.stopPropagation();
        if (e.stopImmediatePropagation) e.stopImmediatePropagation();
        if (mode === 'multiple') toggleOption(map[k]); else selectOption(map[k]);
        return;
      }
    }
    if (state.feedback && (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowRight')) {
      if (target.tagName === 'BUTTON' && (e.key === 'Enter' || e.key === ' ')) return;
      e.preventDefault(); e.stopPropagation();
      if (e.stopImmediatePropagation) e.stopImmediatePropagation();
      advance();
    }
  }

  function stateSnapshot() {
    return {
      roomOpen: !!state.roomOpen,
      view: state.view,
      homeLoaded: !!state.home,
      session: state.session ? { id: state.session.id, title: state.session.title, status: state.session.status,
        scope_kind: state.session.scope_kind, answered: state.session.answered, correct: state.session.correct } : null,
      current: state.current ? { ord: state.current.ord, item_id: state.current.item_id, stem: state.current.stem,
        passage: !!state.current.passage, item_id: state.current.item_id } : null,
      queueLength: state.queue.length,
      feedback: state.feedback ? { correct: state.feedback.correct, correct_index: state.feedback.correct_index,
        chosen_index: state.feedback.chosen_index, format: state.feedback.format,
        input_mode: state.feedback.input_mode, citation: state.feedback.citation } : null,
      exhausted: !!state.exhaustedInfo,
      summary: state.summary ? { answered: state.summary.answered, correct: state.summary.correct,
        accuracy: state.summary.accuracy } : null,
      reportOpen: !!state.reportOpen,
      reportReason: state.reportReason || '',
      ending: !!state.ending,
      reportedCount: Object.keys(state.reportedItems).length
    };
  }

  function coachContext() {
    var q = state.current;
    var s = state.session;
    var fb = state.feedback;
    if (state.roomOpen && q && s) {
      var ord = Number(q.ord || 0);
      var topic = (q.topic && q.topic.title) ? String(q.topic.title) : 'Practice';
      var qno = pad2(ord + 1);
      return {
        active: true,
        session_id: String(s.id || ''),
        ord: ord,
        item_id: Number(q.item_id || 0),
        qno: qno,
        topic: topic,
        subject: (q.subject && q.subject.title) ? String(q.subject.title) : '',
        label: 'Q.' + qno + ' \u00b7 ' + topic,
        solved: !!fb,
        correct: fb ? !!fb.correct : null,
        chosen_index: fb ? Number(fb.chosen_index) : null,
        room_open: true
      };
    }
    var label = 'Practice shelf';
    if (state.summary) label = 'Session debrief';
    else if (state.exhaustedInfo) label = 'End of shelf';
    else if (state.view === 'exam' && state.exam && state.exam.title) label = String(state.exam.title);
    return { active: false, view: state.view, label: label, room_open: !!state.roomOpen };
  }

  window.addEventListener('keydown', onKeydown, true);
  document.addEventListener('visibilitychange', function () {});

  window.ZivoPrep = {
    __prepInstalled: true,
    load: load,
    start: function (scope) { startScope(scope || { kind: 'mixed' }); },
    openChooser: openChooser,
    todayAction: todayAction,
    resume: resumeSession,
    resumeLatest: resumeLatest,
    surface: function () { return isStandalone() ? 'mcq' : 'workspace'; },
    closeRoom: function () { closeRoom(); },
    onNavigate: onNavigate,
    roomOpen: function () { return !!state.roomOpen; },
    state: stateSnapshot,
    affairs: function () { return state.affairs; },
    papers: function () { return state.papers; },
    coachContext: coachContext,
    _reasonCodes: REASONS.map(function (r) { return r[0]; })
  };

  // Boot the practice desk on its standalone product page (/mcq/), or refresh
  // the Today shortcut while the script rides along in the workspace.
  if (document.body && currentPage() === 'prepare') {
    var resumeParam = '';
    try { resumeParam = new URLSearchParams(window.location.search).get('resume') || ''; } catch (e) {}
    if (isPreviousYearRoute()) {
      state.view = 'previous_year';
      try {
        var papersQs = new URLSearchParams(window.location.search);
        var examParam = String(papersQs.get('exam_slug') || papersQs.get('exam') || '').trim();
        if (examParam) state.papersExam = examParam;
        var paperYearParam = String(papersQs.get('year') || '').trim();
        if (paperYearParam) state.papersYear = paperYearParam;
      } catch (e) {}
      load(false);
    } else if (isCurrentAffairsRoute()) {
      state.view = 'current_affairs';
      try {
        var affairsQs = new URLSearchParams(window.location.search);
        var periodAliases = { today: 'recent', '3d': 'recent', last_3_days: 'recent', archive: 'all' };
        var periodParam = String(affairsQs.get('period') || '').trim().toLowerCase();
        if (periodParam) state.affairsPeriod = periodAliases[periodParam] || periodParam;
        var yearParam = String(affairsQs.get('year') || '').trim();
        if (yearParam) { state.affairsYear = yearParam; if (!periodParam) state.affairsPeriod = 'year'; }
        var dateParam = String(affairsQs.get('date') || affairsQs.get('day') || '').trim();
        if (dateParam) { state.affairsDate = dateParam; if (!periodParam) state.affairsPeriod = 'day'; }
      } catch (e) {}
      load(false);
    } else if (resumeParam === 'latest' && isStandalone()) {
      try { window.history.replaceState(null, '', '/mcq/'); } catch (e) {}
      resumeLatest();
    } else {
      load(false);
    }
  } else if (document.body && currentPage() === 'today') {
    setTimeout(refreshTodayCta, 600);
  }
})();
