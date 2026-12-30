/* Zivo MCQ Machine (Prep): chooser, exam/subject/topic browse, search and the
   distraction-free endless quiz room with instant feedback and resume. */
(function () {
  'use strict';
  if (window.ZivoPrep && window.ZivoPrep.__prepInstalled) return;

  var API = '/api/prep';
  var STORE_KEY = 'zivo-prep-last-session';
  var LETTERS = ['A', 'B', 'C', 'D'];
  var REASONS = [
    ['wrong_answer', 'The marked answer looks wrong'],
    ['multiple_correct', 'Two options look correct / no correct option'],
    ['explanation_wrong', 'The explanation is wrong or unclear'],
    ['unclear', 'The question is unclear or has a typo'],
    ['outdated', 'Out of date / outdated fact'],
    ['duplicate', "Duplicate — I've seen this before"],
    ['off_topic', 'Off-topic / not in my syllabus'],
    ['inappropriate', 'Inappropriate or offensive'],
    ['other', 'Something else']
  ];

  var state = {
    home: null, homeLoading: false, homeError: '',
    view: 'home', exam: null, examLoading: false, examError: '', examToken: 0,
    searchQ: '', searchTimer: 0, searchSeq: 0, searchResults: null, searchLoading: false, searchError: '',
    roomOpen: false, roomLoading: false, session: null, queue: [], current: null,
    feedback: null, answerBusy: false, selected: null, shownAt: 0,
    nextPromise: null, exhaustedInfo: null, summary: null, ending: false,
    reportOpen: false, reportReason: '', reportBusy: false,
    reportedItems: {}, optEls: null, feedbackEl: null, qcard: null, checkingEl: null,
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
  function clearNode(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }

  // ── Prepare page: chooser / exam / search ───────────────────────────────
  function renderPage() {
    if (!document.body || currentPage() !== 'prepare') return;
    var host = document.getElementById('pagePrepare');
    if (!host) return;
    clearNode(host);
    if (typeof window.pageHeader === 'function') {
      host.appendChild(window.pageHeader('prepare', 'MCQ prep', 'Prepare',
        'Pick an exam, subject or topic — then keep answering with instant explanations.', [
          { label: 'Refresh', cls: 'pg-btn', id: 'prepRefreshBtn', onClick: function () { load(true); } }
        ]));
    } else {
      var h1 = mk('h1', 'page-title', 'Prepare');
      host.appendChild(h1);
    }
    if (state.view === 'exam') { renderExamView(host); return; }
    renderHome(host);
  }

  function renderHome(host) {
    var wrap = mk('div', 'prep-home');
    wrap.id = 'prepHome';
    host.appendChild(wrap);

    if (state.homeLoading && !state.home) {
      var lb = mk('div', 'prep-loading-box', 'Loading exams and topics…');
      lb.id = 'prepHomeLoading';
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

    // Resume cards first: the fastest path back into an active session.
    var active = Array.isArray(home.active_sessions) ? home.active_sessions : [];
    if (active.length) {
      var secR = mk('section', 'prep-section');
      secR.appendChild(mk('h2', 'prep-section-title', 'Pick up where you left off'));
      var gridR = mk('div', 'prep-resume-grid');
      gridR.id = 'prepResumeList';
      active.forEach(function (s) {
        var card = mk('div', 'prep-session-card');
        card.id = 'prepSessionCard-' + s.id;
        var top = mk('div', 'prep-session-head');
        var title = mk('h3', 'prep-session-title', s.title || 'Practice');
        top.appendChild(title);
        var meta = mk('span', 'prep-session-meta', Number(s.answered || 0) + ' answered');
        top.appendChild(meta);
        card.appendChild(top);
        card.appendChild(mk('p', 'prep-desc', Number(s.correct || 0) + ' correct · ' + (s.scope_kind || 'practice')));
        var actions = mk('div', 'prep-card-actions');
        actions.appendChild(button('Continue', 'prep-btn is-primary', function () { resumeSession(s.id); }, 'prepResume-' + s.id));
        card.appendChild(actions);
        gridR.appendChild(card);
      });
      secR.appendChild(gridR);
      wrap.appendChild(secR);
    }

    // Search anything.
    var secS = mk('section', 'prep-section');
    secS.appendChild(mk('h2', 'prep-section-title', 'Search an exam, subject or topic'));
    var box = mk('div', 'prep-search-box');
    var input = mk('input', '');
    input.id = 'prepSearchInput';
    input.type = 'search';
    input.placeholder = 'Try "Fundamental Rights", "Percentage", "Python"…';
    input.setAttribute('aria-label', 'Search exams, subjects or topics');
    input.value = state.searchQ;
    input.addEventListener('input', function () {
      state.searchQ = input.value || '';
      if (state.searchTimer) clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(runSearch, 180);
    });
    box.appendChild(input);
    var sbtn = button('Search', 'prep-btn', function () { if (state.searchTimer) clearTimeout(state.searchTimer); runSearch(); }, 'prepSearchBtn');
    box.appendChild(sbtn);
    secS.appendChild(box);
    var resWrap = mk('div', 'prep-search-results');
    resWrap.id = 'prepSearchResults';
    secS.appendChild(resWrap);
    wrap.appendChild(secS);

    // Quick actions.
    var secQ = mk('section', 'prep-section');
    secQ.appendChild(mk('h2', 'prep-section-title', 'One tap practice'));
    var qgrid = mk('div', 'prep-quick-grid');
    qgrid.id = 'prepQuickGrid';
    function quickCard(id, title, desc, scope) {
      var c = button('', 'prep-quick-card', function () { startScope(scope); }, id);
      c.appendChild(mk('b', '', title));
      c.appendChild(mk('span', '', desc));
      return c;
    }
    qgrid.appendChild(quickCard('prepMixedBtn', 'Mixed practice', 'All exams and topics together', { kind: 'mixed' }));
    qgrid.appendChild(quickCard('prepSurpriseBtn', 'Surprise me', 'Random unseen questions across the catalog', { kind: 'random' }));
    qgrid.appendChild(quickCard('prepWeakBtn', 'My weak areas', 'Topics where you have missed questions', { kind: 'weak' }));
    qgrid.appendChild(quickCard('prepCurrentAffairsBtn', "Today's current affairs", 'Daily news-based practice', { kind: 'current_affairs' }));
    secQ.appendChild(qgrid);
    wrap.appendChild(secQ);

    // Exams grid.
    var secE = mk('section', 'prep-section');
    secE.appendChild(mk('h2', 'prep-section-title', 'Choose your exam or track'));
    var grid = mk('div', 'prep-exam-grid');
    grid.id = 'prepExamGrid';
    (home.exams || []).forEach(function (ex) {
      var card = mk('div', 'prep-exam-card');
      card.id = 'prepExamCard-' + ex.slug;
      card.dataset.examSlug = ex.slug;
      card.appendChild(mk('span', 'prep-kicker', (ex.category || ex.kind || 'Exam') + ' · ' + Number(ex.item_count || 0) + ' MCQs'));
      card.appendChild(mk('h3', 'prep-title', ex.title));
      if (ex.description) card.appendChild(mk('p', 'prep-desc', ex.description));
      var chips = mk('div', 'prep-chip-row');
      (ex.subjects || []).slice(0, 5).forEach(function (s) {
        chips.appendChild(mk('span', 'prep-subject-chip', (s.title || s.slug) + ' ' + Number(s.item_count || 0)));
      });
      card.appendChild(chips);
      var acts = mk('div', 'prep-card-actions');
      acts.appendChild(button('View', 'prep-btn is-sm', function () { openExam(ex.slug); }, 'prepExamView-' + ex.slug));
      acts.appendChild(button('Start', 'prep-btn is-sm is-primary', function () { startScope({ kind: 'exam', exam_slug: ex.slug }); }, 'prepExamStart-' + ex.slug));
      card.appendChild(acts);
      grid.appendChild(card);
    });
    secE.appendChild(grid);
    wrap.appendChild(secE);

    // Subjects: learn anything.
    var secSub = mk('section', 'prep-section');
    secSub.appendChild(mk('h2', 'prep-section-title', 'Learn any subject'));
    var subRow = mk('div', 'prep-chip-row');
    subRow.id = 'prepSubjectRow';
    (home.subjects || []).forEach(function (s) {
      var b = button('', 'prep-subject-chip', function () { startScope({ kind: 'subject', subject_id: s.id }); }, 'prepSubject-' + s.id);
      b.appendChild(document.createTextNode(s.title));
      var small = mk('small', '', String(Number(s.item_count || 0)));
      b.appendChild(small);
      subRow.appendChild(b);
    });
    secSub.appendChild(subRow);
    wrap.appendChild(secSub);

    renderSearchResults();
  }

  function renderSearchResults() {
    if (!document.body || currentPage() !== 'prepare') return;
    var wrap = document.getElementById('prepSearchResults');
    if (!wrap) return;
    clearNode(wrap);
    if (!state.searchQ.trim()) return;
    if (state.searchLoading && !state.searchResults) {
      wrap.appendChild(mk('div', 'prep-inline-empty', 'Searching…'));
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
      wrap.appendChild(mk('div', 'prep-inline-empty', 'No matches yet. Try "Polity", "Photosynthesis" or "Python".'));
      return;
    }
    function group(label, rows, kind) {
      if (!rows || !rows.length) return;
      var g = mk('div', 'prep-result-group');
      g.appendChild(mk('div', 'prep-result-label', label));
      rows.forEach(function (r, idx) {
        var title = r.title || r.slug || '';
        var meta = Number(r.item_count || 0) + ' MCQs';
        if (r.subject_title && kind === 'topic') meta = r.subject_title + ' · ' + meta;
        var b = button('', 'prep-result-row', function () {
          if (kind === 'exam') openExam(r.slug);
          else if (kind === 'subject') startScope({ kind: 'subject', subject_id: r.id });
          else startScope({ kind: 'topic', topic_id: r.id });
        }, 'prepSearch-' + kind + '-' + idx);
        b.dataset.kind = kind;
        if (r.id) b.dataset.id = String(r.id);
        if (r.slug) b.dataset.slug = r.slug;
        var left = mk('b', '', title);
        b.appendChild(left);
        b.appendChild(mk('span', 'prep-result-meta', meta));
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

  function renderExamView(host) {
    var wrap = mk('div', 'prep-exam-view');
    wrap.id = 'prepExamView';
    host.appendChild(wrap);
    var back = button('← All exams', 'prep-btn is-sm prep-back-btn', function () {
      state.view = 'home'; state.exam = null; state.examError = ''; renderPage();
    }, 'prepBackBtn');
    wrap.appendChild(back);
    if (state.examLoading && !state.exam) {
      wrap.appendChild(mk('div', 'prep-loading-box', 'Loading exam…'));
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
    var head = mk('div', 'prep-exam-head');
    var main = mk('div', '');
    main.appendChild(mk('div', 'prep-kicker', (ex.category || ex.kind || 'Exam') + ' · ' + Number(ex.item_count || 0) + ' MCQs'));
    main.appendChild(mk('h2', '', ex.title || 'Exam'));
    main.style.fontSize = '22px';
    main.style.fontWeight = '750';
    main.style.letterSpacing = '-.02em';
    if (ex.description) {
      var desc = mk('p', 'prep-desc', ex.description);
      main.appendChild(desc);
    }
    head.appendChild(main);
    var headActs = mk('div', 'prep-card-actions');
    headActs.appendChild(button('Start full exam', 'prep-btn is-primary', function () {
      startScope({ kind: 'exam', exam_slug: ex.slug });
    }, 'prepExamFullStart'));
    head.appendChild(headActs);
    wrap.appendChild(head);
    var subs = mk('div', 'prep-exam-subjects');
    (ex.subjects || []).forEach(function (s) {
      var block = mk('div', 'prep-subject-block');
      var sh = mk('div', 'prep-subject-head');
      var left = mk('div', '');
      left.appendChild(mk('h3', 'prep-subject-name', (s.title || s.slug) + ' · ' + Number(s.item_count || 0) + ' MCQs'));
      sh.appendChild(left);
      sh.appendChild(button('Start subject', 'prep-btn is-sm is-primary', function () {
        startScope({ kind: 'subject', subject_id: s.id, exam_slug: ex.slug });
      }, 'prepExamSubjectStart-' + s.id));
      block.appendChild(sh);
      var topics = s.topics || [];
      if (!topics.length) block.appendChild(mk('div', 'prep-inline-empty', 'Topics for this subject are being added.'));
      topics.forEach(function (t) {
        var row = mk('div', 'prep-topic-row');
        var tm = mk('div', 'prep-topic-main');
        tm.appendChild(mk('span', 'prep-topic-title', t.title || ''));
        if (t.scope_summary) tm.appendChild(mk('span', 'prep-topic-summary', t.scope_summary));
        row.appendChild(tm);
        var right = mk('div', 'prep-card-actions');
        right.appendChild(mk('span', 'prep-topic-summary', Number(t.item_count || 0) + ' MCQs'));
        right.appendChild(button('Start', 'prep-btn is-sm', function () {
          startScope({ kind: 'topic', topic_id: t.id, exam_slug: ex.slug });
        }, 'prepTopicStart-' + t.id));
        row.appendChild(right);
        block.appendChild(row);
      });
      subs.appendChild(block);
    });
    wrap.appendChild(subs);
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

  function load(force) {
    if (!document.body || currentPage() !== 'prepare') return;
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
    if (state.home) {
      var active = Array.isArray(state.home.active_sessions) ? state.home.active_sessions : [];
      if (active.length) { resumeSession(active[0].id); return; }
      openChooser();
      return;
    }
    api('/home').then(function (res) {
      if (res.ok) {
        state.home = res.data;
        syncTodayCta();
        var active = Array.isArray(res.data.active_sessions) ? res.data.active_sessions : [];
        if (active.length) { resumeSession(active[0].id); return; }
      }
      openChooser();
    }).catch(function () { openChooser(); });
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
    var chip = button('Practice', 'prep-chip', function () { closeRoom(); openChooser(); }, 'prepTopicChip');
    chip.title = 'Change topic';
    top.appendChild(chip);
    top.appendChild(mk('div', 'prep-room-spacer'));
    var meta = mk('span', 'prep-room-meta', '');
    meta.id = 'prepRoomMeta';
    top.appendChild(meta);
    var endBtn = button('End', 'prep-room-end', function () { endSession(); }, 'prepEndBtn');
    top.appendChild(endBtn);
    room.appendChild(top);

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
    panel.appendChild(mk('h3', '', "What's wrong with this question?"));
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
    ta.placeholder = 'Tell us more (optional)';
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
    state.roomEls = { room: room, chip: chip, meta: meta, endBtn: endBtn, stage: stage, main: main, sheet: sheet, reasons: reasons, note: ta, send: send, status: rstatus, live: live };
  }

  function setRoomChrome() {
    if (!state.roomEls) return;
    var s = state.session;
    state.roomEls.chip.textContent = (s && s.title) ? s.title : 'Practice';
    state.roomEls.meta.textContent = (s && Number(s.answered || 0) > 0) ? (Number(s.answered) + ' answered') : '';
  }

  function announce(text) {
    if (state.roomEls && state.roomEls.live) state.roomEls.live.textContent = String(text || '');
  }

  function showRoomLoading(text) {
    buildRoom();
    state.roomEls.stage.textContent = '';
    var note = mk('div', 'prep-loading-note', text || 'Loading…');
    note.id = 'prepRoomLoading';
    state.roomEls.stage.appendChild(note);
    state.roomEls.meta.textContent = '';
    state.roomEls.endBtn.style.display = '';
  }

  function roomError(message, retryFn) {
    buildRoom();
    state.roomEls.stage.textContent = '';
    var box = mk('div', 'prep-error-box');
    box.appendChild(mk('p', 'prep-inline-error', message || 'Something went wrong.'));
    if (retryFn) box.appendChild(button('Try again', 'prep-btn is-primary', retryFn, 'prepRoomRetryBtn'));
    box.appendChild(button('Back to choose', 'prep-btn', function () { closeRoom(); openChooser(); }, 'prepRoomBackBtn'));
    state.roomEls.stage.appendChild(box);
    state.roomLoading = false;
  }

  function openRoomShell() {
    buildRoom();
    state.roomOpen = true;
    if (!state.roomEls.room.hidden) state.roomEls.room.hidden = true;
    state.roomEls.room.hidden = false;
    document.body.classList.add('prep-immersive');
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
    state.checkingEl = null;
    try { localStorage.removeItem(STORE_KEY); } catch (e) {}
    if (!skipReload) {
      if (currentPage() === 'prepare') {
        state.view = 'home'; state.exam = null;
        state.home = null; state.homeLoading = false; state.homeError = '';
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
    state.queue = [];
    state.nextPromise = null;
    state.answerBusy = false;
    state.ending = false;
    state.reportOpen = false;
    state.roomEls.sheet.hidden = true;
    state.roomEls.endBtn.style.display = '';
    state.roomLoading = true;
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
    if (language) {
      var wrap = mk('div', '');
      wrap.appendChild(pre);
      var lang = mk('span', 'prep-code-lang', language);
      wrap.appendChild(lang);
      return wrap;
    }
    return pre;
  }

  function showQuestion() {
    if (!state.roomOpen) return;
    if (!state.queue.length) { loadAfterEmpty(); return; }
    state.current = state.queue[0];
    state.feedback = null;
    state.selected = null;
    state.answerBusy = false;
    state.shownAt = Date.now();
    state.feedbackEl = null;
    state.checkingEl = null;
    var q = state.current;
    var stage = state.roomEls.stage;
    clearNode(stage);
    state.roomEls.endBtn.style.display = '';
    setRoomChrome();

    var card = mk('div', 'prep-qcard');
    card.id = 'prepQuestionCard';
    state.qcard = card;
    var qhead = mk('div', 'prep-qhead');
    var qmeta = mk('div', 'prep-qmeta', (q.topic && q.topic.title) ? q.topic.title : 'Practice');
    qhead.appendChild(qmeta);
    var reported = !!state.reportedItems[q.item_id];
    var reportBtn = button(reported ? 'Reported' : 'Report issue', 'prep-report-link', function () {
      if (!state.reportedItems[q.item_id]) openReport();
    }, 'prepReportBtn');
    if (reported) reportBtn.disabled = true;
    reportBtn.setAttribute('aria-label', 'Report a problem with this question');
    qhead.appendChild(reportBtn);
    card.appendChild(qhead);

    var stem = mk('h1', 'prep-stem', q.stem || '');
    stem.id = 'prepStem';
    stem.tabIndex = -1;
    card.appendChild(stem);
    if (q.payload && q.payload.code) card.appendChild(codeBlock(q.payload.code, q.payload.language || ''));

    var opts = mk('div', 'prep-options');
    opts.id = 'prepOptions';
    state.optEls = [];
    var options = Array.isArray(q.options) ? q.options : [];
    for (var i = 0; i < 4; i++) {
      var b = button('', 'prep-opt', (function (idx) { return function () { selectOption(idx); }; })(i), 'prepOpt-' + i);
      b.dataset.optionIndex = String(i);
      b.appendChild(mk('span', 'prep-opt-letter', LETTERS[i] || '?'));
      b.appendChild(mk('span', 'prep-opt-text', options[i] !== undefined ? options[i] : ''));
      var mark = mk('span', 'prep-opt-mark', '');
      b.appendChild(mark);
      state.optEls.push(b);
      opts.appendChild(b);
    }
    card.appendChild(opts);
    stage.appendChild(card);
    state.roomEls.main.scrollTop = 0;
    try { stem.focus({ preventScroll: true }); } catch (e) { try { stem.focus(); } catch (err) {} }
    maybePrefetch();
  }

  function removeChecking() {
    if (state.checkingEl && state.checkingEl.parentNode) state.checkingEl.parentNode.removeChild(state.checkingEl);
    state.checkingEl = null;
  }

  function selectOption(idx) {
    if (!state.current || state.feedback || state.answerBusy) return;
    state.answerBusy = true;
    state.selected = idx;
    var els = state.optEls || [];
    for (var i = 0; i < els.length; i++) {
      els[i].disabled = true;
      els[i].classList.toggle('is-selected', i === idx);
    }
    if (!state.checkingEl && state.qcard) {
      state.checkingEl = mk('div', 'prep-checking', 'Checking…');
      state.checkingEl.id = 'prepChecking';
      state.qcard.appendChild(state.checkingEl);
    }
    var ord = state.current.ord;
    var sessionId = state.session.id;
    var elapsed = Math.max(0, Date.now() - state.shownAt);
    api('/sessions/' + encodeURIComponent(sessionId) + '/answer', {
      method: 'POST', body: { ord: ord, choice: idx, elapsed_ms: elapsed }
    }).then(function (res) {
      if (!state.roomOpen || !state.current || state.current.ord !== ord) return;
      state.answerBusy = false;
      removeChecking();
      if (!res.ok) {
        state.selected = null;
        for (var j = 0; j < els.length; j++) { els[j].disabled = false; els[j].classList.remove('is-selected'); }
        var oldErr = document.getElementById('prepAnswerError');
        if (oldErr && oldErr.parentNode) oldErr.parentNode.removeChild(oldErr);
        var pe = mk('p', 'prep-inline-error', apiError(res, 'Could not save your answer. Tap an option to try again.'));
        pe.id = 'prepAnswerError';
        if (state.qcard) state.qcard.appendChild(pe);
        return;
      }
      state.session = res.data.session || state.session;
      state.feedback = res.data;
      setRoomChrome();
      applyFeedback(res.data);
    });
  }

  function applyFeedback(data) {
    var els = state.optEls || [];
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      el.disabled = true;
      el.classList.remove('is-selected');
      var mark = el.querySelector('.prep-opt-mark');
      if (i === data.correct_index) {
        el.classList.add('is-correct');
        if (mark) mark.textContent = '✓ Correct answer';
      } else if (i === data.chosen_index) {
        el.classList.add('is-wrong');
        if (mark) mark.textContent = '✗ Your answer';
      } else {
        el.classList.add('is-muted');
        if (mark) mark.textContent = '';
      }
    }
    var explanation = data.explanation || {};
    var fb = mk('div', 'prep-feedback ' + (data.correct ? 'is-correct' : 'is-wrong'));
    fb.id = 'prepFeedback';
    var letter = LETTERS[data.correct_index] || '?';
    fb.appendChild(mk('p', 'prep-feedback-result', data.correct ? '✓ Correct' : ('✗ Not quite — the correct answer is ' + letter + '.')));
    if (explanation.core) fb.appendChild(mk('p', 'prep-feedback-core', explanation.core));
    var notes = Array.isArray(explanation.option_notes) ? explanation.option_notes : [];
    if (notes.length) {
      var ul = mk('ul', 'prep-feedback-notes');
      for (var n = 0; n < notes.length && n < 4; n++) {
        var note = notes[n];
        if (!note) continue;
        var li = mk('li', n === data.correct_index ? 'is-correct' : '');
        li.appendChild(mk('b', '', LETTERS[n] || '?'));
        li.appendChild(mk('span', '', note));
        ul.appendChild(li);
      }
      if (ul.childNodes.length) fb.appendChild(ul);
    }
    if (explanation.takeaway) fb.appendChild(mk('p', 'prep-takeaway', 'Takeaway · ' + explanation.takeaway));
    if (data.citation) fb.appendChild(mk('p', 'prep-citation', 'Source: ' + data.citation));
    if (state.qcard && state.reportedItems[state.current && state.current.item_id]) {
      fb.appendChild(mk('p', 'prep-report-thanks', "Thanks — we're checking this question."));
    }
    var row = mk('div', 'prep-next-row');
    var nextBtn = button('Next question →', 'prep-next-btn', function () { advance(); }, 'prepNextBtn');
    row.appendChild(nextBtn);
    row.appendChild(mk('span', 'prep-kbd-hint', 'Press Enter'));
    fb.appendChild(row);
    state.feedbackEl = fb;
    if (state.qcard) state.qcard.appendChild(fb);
    state.roomEls.endBtn.style.display = '';
    announce((data.correct ? 'Correct. ' : ('Not quite. The correct answer is ' + letter + '. ')) + (explanation.core || ''));
    try { nextBtn.focus({ preventScroll: true }); } catch (e) { try { nextBtn.focus(); } catch (err) {} }
    try { fb.scrollIntoView({ block: 'nearest' }); } catch (e) {}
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
    setRoomChrome();
    state.feedback = null;
    state.current = null;
    state.optEls = null;
    state.feedbackEl = null;
    state.roomEls.endBtn.style.display = '';
    var stage = state.roomEls.stage;
    clearNode(stage);
    var card = mk('div', 'prep-choice-card');
    card.id = 'prepExhausted';
    card.appendChild(mk('h2', 'prep-choice-title', "You've answered all unseen questions here for now."));
    var msg = "That's everything we have on " + ((state.session && state.session.title) || 'this scope') + '. ' +
      (data.refill_requested ? 'More questions are being added in the background. ' : '') + 'Where next?';
    card.appendChild(mk('p', 'prep-choice-text', msg));
    var list = mk('div', 'prep-suggestions');
    var suggestions = Array.isArray(data.suggestions) ? data.suggestions : [];
    suggestions.forEach(function (s, idx) {
      var b = button('', 'prep-suggestion', function () { continueWithSuggestion(s); }, 'prepSuggestion-' + idx);
      var left = mk('span', '');
      left.appendChild(document.createTextNode(s.title || ('Option ' + (idx + 1))));
      if (s.reason) left.appendChild(mk('span', 'prep-suggestion-reason', s.reason));
      b.appendChild(left);
      if (s.item_count !== undefined) b.appendChild(mk('span', 'prep-suggestion-meta', Number(s.item_count || 0) + ' MCQs'));
      list.appendChild(b);
    });
    card.appendChild(list);
    var acts = mk('div', 'prep-next-row');
    acts.appendChild(button('Pick another topic', 'prep-btn', function () { closeRoom(); openChooser(); }, 'prepExhaustedBackBtn'));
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
    state.feedback = null;
    state.current = null;
    state.optEls = null;
    state.feedbackEl = null;
    state.roomEls.endBtn.style.display = 'none';
    state.roomEls.meta.textContent = '';
    var stage = state.roomEls.stage;
    clearNode(stage);
    var wrap = mk('div', 'prep-summary');
    wrap.id = 'prepSummary';
    wrap.appendChild(mk('h2', 'prep-summary-title', 'Session ended'));
    var answered = Number(summary.answered || 0);
    var acc = Number(summary.accuracy || 0);
    wrap.appendChild(mk('p', 'prep-summary-score', answered + ' answered · ' + (answered ? (acc + '% correct') : 'no answers yet')));
    wrap.appendChild(mk('p', 'prep-summary-sub', fmtDuration(summary.elapsed_ms) + ' spent practising'));

    var topics = Array.isArray(summary.topics) ? summary.topics : [];
    if (topics.length) {
      var tc = mk('div', 'prep-summary-card');
      tc.appendChild(mk('h3', '', 'By topic'));
      var tb = mk('div', 'prep-topic-break');
      topics.forEach(function (t) {
        var row = mk('div', 'prep-topic-break-row');
        row.appendChild(mk('span', 'prep-topic-title', t.title || 'Topic'));
        row.appendChild(mk('span', '', Number(t.correct || 0) + '/' + Number(t.answered || 0) + ' · ' + Number(t.accuracy || 0) + '%'));
        tb.appendChild(row);
      });
      tc.appendChild(tb);
      wrap.appendChild(tc);
    }
    var weak = Array.isArray(summary.weak_topics) ? summary.weak_topics : [];
    if (weak.length) {
      var wc = mk('div', 'prep-summary-card');
      wc.appendChild(mk('h3', '', 'Look again'));
      var rowW = mk('div', 'prep-weak-list');
      weak.forEach(function (t) {
        rowW.appendChild(mk('span', 'prep-weak-chip', (t.title || 'Topic') + ' · ' + Number(t.accuracy || 0) + '%'));
      });
      wc.appendChild(rowW);
      wrap.appendChild(wc);
    }
    var missed = Array.isArray(summary.missed) ? summary.missed : [];
    if (missed.length) {
      var mc = mk('div', 'prep-summary-card');
      mc.id = 'prepMissedCard';
      mc.appendChild(mk('h3', '', 'Missed questions'));
      missed.slice(0, 6).forEach(function (m) {
        var row = mk('div', 'prep-missed-row');
        row.appendChild(mk('b', '', m.topic_title || 'Question'));
        row.appendChild(mk('span', '', m.stem || ''));
        mc.appendChild(row);
      });
      wrap.appendChild(mc);
    }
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
        state.feedbackEl.appendChild(mk('p', 'prep-report-thanks', "Thanks — we're checking this question."));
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
      var map = { '1': 0, '2': 1, '3': 2, '4': 3, 'a': 0, 'b': 1, 'c': 2, 'd': 3 };
      var k = String(e.key || '').toLowerCase();
      if (map[k] !== undefined) {
        e.preventDefault(); e.stopPropagation();
        if (e.stopImmediatePropagation) e.stopImmediatePropagation();
        selectOption(map[k]);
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
      current: state.current ? { ord: state.current.ord, item_id: state.current.item_id, stem: state.current.stem } : null,
      queueLength: state.queue.length,
      feedback: state.feedback ? { correct: state.feedback.correct, correct_index: state.feedback.correct_index,
        chosen_index: state.feedback.chosen_index, citation: state.feedback.citation } : null,
      exhausted: !!state.exhaustedInfo,
      summary: state.summary ? { answered: state.summary.answered, correct: state.summary.correct,
        accuracy: state.summary.accuracy } : null,
      reportOpen: !!state.reportOpen,
      reportReason: state.reportReason || '',
      ending: !!state.ending,
      reportedCount: Object.keys(state.reportedItems).length
    };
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
    closeRoom: function () { closeRoom(); },
    onNavigate: onNavigate,
    roomOpen: function () { return !!state.roomOpen; },
    state: stateSnapshot,
    _reasonCodes: REASONS.map(function (r) { return r[0]; })
  };

  // Handle deep links (/?page=prepare) that run before this module loads.
  if (document.body && currentPage() === 'prepare') {
    load(false);
  } else if (document.body && currentPage() === 'today') {
    setTimeout(refreshTodayCta, 600);
  }
})();
